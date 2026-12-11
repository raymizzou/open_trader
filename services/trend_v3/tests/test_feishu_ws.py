"""Feishu wire and approval contracts using fake HTTP and local transports."""

import base64
import gzip
import hashlib
import json
import socket
from dataclasses import replace
from datetime import timedelta
from threading import Event, Thread

import pytest
from test_interactive_notify import CardHTTP, decision_buttons, make_notifier
from test_interactive_web import grant_cookie, running_server
from test_paper_approval import approval_case, request_for
from test_paper_crypto_exec import binance_writes, fill_orders
from test_paper_crypto_plan import NOW
from test_paper_entry import DAY


def test_frame_wire_fields_unknown_tags_and_bounded_gzip():
    from trend_v3.feishu_ws import RESPONSE_LIMIT, Frame, payload_bytes

    frame = Frame(270, 23, 5, 1, [("type", "event")], "gzip", "json", b"abc", "new")
    wire = bytes.fromhex(
        "088e021017180520012a0d0a047479706512056576656e74"
        "3204677a69703a046a736f6e42036162634a036e6577"
    )
    assert frame.encode() == wire
    unknown = bytes.fromhex("5064590102030405060708620278786d01020304")
    assert Frame.decode(wire + unknown) == frame
    for corrupt in (wire[:-1], b"\x50\x80", b"\x53", b"\x61\x00", b"\x00"):
        with pytest.raises(ValueError):
            Frame.decode(corrupt)
    assert payload_bytes("gzip", gzip.compress(b"fixture JSON")) == b"fixture JSON"
    with pytest.raises(ValueError):
        payload_bytes("gzip", gzip.compress(b"\0" * (RESPONSE_LIMIT + 1)))
    with pytest.raises(ValueError):
        payload_bytes("gzip", gzip.compress(b"truncated")[:-1])


def test_fragments_reassemble_in_order_and_expire_under_monotonic_clock():
    from trend_v3.feishu_ws import FragmentBuffer, Frame

    def fragment(index, payload):
        return Frame(
            1,
            2,
            3,
            1,
            [
                ("sum", "2"),
                ("seq", str(index)),
                ("message_id", "fixture"),
            ],
            payload=payload,
        )

    buffer = FragmentBuffer()
    assert buffer.add(fragment(1, b"second"), now=0) is None
    assert buffer.add(fragment(0, b"first-"), now=1) == b"first-second"
    assert buffer.add(fragment(0, b"expired"), now=2) is None
    assert buffer.add(fragment(1, b"new"), now=32) is None
    assert buffer.add(fragment(0, b"fresh-"), now=33) == b"fresh-new"
    with pytest.raises(ValueError):
        buffer.add(fragment(2, b"invalid"), now=34)


def test_websocket_checks_upgrade_preserves_leftover_and_masks_pong_and_binary():
    from trend_v3.feishu_ws import FeishuWebSocket

    client, peer = socket.socketpair()
    peer.settimeout(5)
    replies = []

    def received_masked(stream):
        first, length = stream.read(2)
        assert length & 128
        mask = stream.read(4)
        payload = stream.read(length & 127)
        return first, bytes(
            byte ^ mask[index % 4] for index, byte in enumerate(payload)
        )

    def server():
        with peer, peer.makefile("rb") as stream:
            assert stream.readline() == b"GET /callback?service_id=7 HTTP/1.1\r\n"
            headers = {}
            while (line := stream.readline()) != b"\r\n":
                key, _, value = line.strip().partition(b": ")
                headers[key.lower()] = value
            accept = base64.b64encode(
                hashlib.sha1(
                    headers[b"sec-websocket-key"]
                    + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                ).digest()
            )
            peer.sendall(
                b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n"
                b"Upgrade: websocket\r\nSec-WebSocket-Accept: "
                + accept
                + b"\r\n\r\n\x89\x02ok\x82\x03abc"
            )
            replies.extend([received_masked(stream), received_masked(stream)])

    thread = Thread(target=server, daemon=True)
    thread.start()
    with FeishuWebSocket(
        "wss://fixture.invalid/callback?service_id=7",
        socket_factory=lambda *_args: client,
    ) as connection:
        assert connection.receive() == b"abc"
        connection.send(b"ack")
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert replies == [(0x8A, b"ok"), (0x82, b"ack")]
    with pytest.raises(ValueError):
        FeishuWebSocket("ws://fixture.invalid/callback")


def action_frame(value, *, operator="ou_Fixture", version=2):
    from trend_v3.feishu_ws import Frame

    action = {"value": value}
    if version == 2:
        payload = {
            "header": {"event_type": "card.action.trigger"},
            "event": {
                "operator": {"open_id": operator},
                "context": {"open_message_id": "om_1"},
                "action": action,
            },
        }
    else:
        payload = {"open_id": operator, "open_message_id": "om_1", "action": action}
    return Frame(
        270,
        99,
        7,
        1,
        [("type", "event" if version == 2 else "card")],
        payload=json.dumps(payload).encode(),
    )


def ack_toast(ack):
    response = json.loads(ack.payload)
    assert (ack.seq_id, ack.log_id, ack.service, ack.method) == (270, 99, 7, 1)
    assert int(dict(ack.headers)["biz_rt"]) >= 0
    assert response["code"] == 200 and response["headers"] == {}
    return json.loads(base64.b64decode(response["data"]))["toast"]


@pytest.mark.parametrize("version", [1, 2])
def test_card_ack_precedes_order_and_syncs_web_without_duplicate(tmp_path, version):
    from trend_v3.feishu_ws import FeishuCardActionHandler

    def fills(http):
        fill_orders(http, {"BTCUSDT": (62101, "0.0022", "198")})

    service, _, broker = approval_case(tmp_path, prepare=fills)
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    inspection = service.inspect_report(DAY, now=NOW)
    assert notifier.notify_if_needed(inspection, now=NOW) == "om_1"
    [item] = inspection["items"]
    value = request_for(item, inspection)
    accepted = []

    def send_ack(ack):
        assert not binance_writes(broker)
        assert http.patches == []
        accepted.append(ack_toast(ack))

    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(value, version=version), send_ack)
        assert accepted == [{"type": "info", "content": "已受理，正在执行并更新卡片…"}]
        assert handler.wait_idle(timeout=5)
        [(message_id, updated)] = http.patches
        assert message_id == "om_1" and not decision_buttons(updated)
        assert "全部成交" in json.dumps(updated, ensure_ascii=False)
        with running_server(service) as request:
            auth = grant_cookie(request, service, f"/reports/{DAY}")
            code, _, raw = request("GET", f"/api/reports/{DAY}/state", headers=auth)
            assert code == 200 and json.loads(raw)["items"][0]["order_id"] == "62101"
            _, _, raw = request(
                "POST",
                "/api/approvals/decide",
                json.dumps(value),
                auth
                | {
                    "Content-Type": "application/json",
                },
            )
            assert json.loads(raw)["idempotent"] is True
        assert sum(path == "/fapi/v1/order" for path, _ in binance_writes(broker)) == 1


@pytest.mark.parametrize(
    "case", ["empty", "case-sensitive", "forged", "night", "stale"]
)
def test_callback_rejects_unauthorized_forged_early_and_stale_decisions(tmp_path, case):
    from trend_v3.feishu_ws import FeishuCardActionHandler

    service, _, broker = approval_case(tmp_path)
    if case != "empty":
        service.config = replace(
            service.config, allowed_feishu_open_ids=("ou_Fixture",)
        )
    inspection = service.inspect_report(DAY, now=NOW)
    [item] = inspection["items"]
    value = request_for(item, inspection)
    operator = "ou_fixture" if case == "case-sensitive" else "ou_Fixture"
    if case == "forged":
        value["signature"] = "invalid"
    elif case in {"night", "stale"}:
        now = NOW - timedelta(days=1) if case == "night" else NOW
        service.clock = lambda: now
        signed = {
            key: value[key]
            for key in (
                "report_date",
                "revision",
                "plan_id",
                "item_id",
                "action",
            )
        }
        if case == "stale":
            signed["revision"] = "v01"
        expires = now + timedelta(days=1)
        value = signed | {
            "issued_at": now.isoformat(),
            "expires_at": expires.isoformat(),
            "signature": service.signer.sign_decision(
                **signed, issued_at=now, expires_at=expires
            ),
        }
    acked = []
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(value, operator=operator), acked.append)
        assert handler.wait_idle(timeout=5)
    [ack] = acked
    toast = ack_toast(ack)
    assert toast["type"] == ("info" if case == "stale" else "error")
    assert not http.patches and not binance_writes(broker)
    assert service.inspect_report(DAY, now=NOW)["items"][0]["state"] == "actionable"


def test_worker_reconnects_and_stops_with_configured_endpoint(tmp_path):
    from trend_v3.feishu_ws import FeishuWSWorker, Frame

    service, _, _ = approval_case(tmp_path)
    http = CardHTTP()
    connected = Event()
    calls = []

    def endpoint(url, body, headers, timeout):
        assert url == "https://feishu.example.invalid/callback/ws/endpoint"
        assert body == {"AppID": "fixture-app", "AppSecret": "fixture-secret"}
        if not calls:
            calls.append("offline")
            raise OSError("fixture temporarily offline")
        return {
            "code": 0,
            "data": {
                "URL": "wss://fixture.invalid?service_id=7",
                "ClientConfig": {"ReconnectInterval": 0, "PingInterval": 10},
            },
        }

    class Connection:
        def __enter__(self):
            return self

        def send(self, raw):
            assert Frame.decode(raw) == Frame(0, 0, 7, 0, [("type", "ping")])
            connected.set()

        def __exit__(self, *_args):
            self.close()

        def receive(self):
            assert stopped.wait(5)
            raise OSError("fixture disconnected")

        def close(self):
            stopped.set()

    stopped = Event()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    worker = FeishuWSWorker(
        service,
        notifier,
        request_json=endpoint,
        websocket_factory=lambda url: Connection(),
        reconnect_delay=0,
    )
    worker.start()
    try:
        assert connected.wait(5)
    finally:
        worker.stop()
    assert stopped.is_set() and not worker.is_alive()


@pytest.mark.parametrize("delay", [1, 89])
def test_preopen_click_keeps_receipt_time_when_ack_is_followed_by_open(tmp_path, delay):
    import sqlite3
    from datetime import datetime
    from types import SimpleNamespace

    from test_paper_crypto_exec import FilledOpenD

    from trend_v3.feishu_ws import FeishuCardActionHandler

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clicked = opens - timedelta(seconds=1)
    clock = SimpleNamespace(now=clicked)
    sdk = FilledOpenD()
    service, _, _ = approval_case(
        tmp_path,
        stock=True,
        sdk=sdk,
        cutoff=clicked,
        clock=lambda: clock.now,
    )
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    inspection = service.inspect_report(DAY)
    item = next(row for row in inspection["items"] if row["code"] == "US.ABC")
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)

    def advance(ack):
        assert ack_toast(ack)["type"] == "info"
        clock.now = opens + timedelta(seconds=delay)

    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(request_for(item, inspection)), advance)
        assert handler.wait_idle()
    with sqlite3.connect(service.database) as database:
        approval = database.execute(
            "SELECT at FROM approvals WHERE plan=? AND item=?",
            (inspection["plan_id"], item["item_id"]),
        ).fetchone()
    if delay == 1:
        assert approval and datetime.fromisoformat(approval[0]) == clicked
        assert len(sdk.writes) == 1
    else:
        assert approval is None and sdk.writes == []


def test_decision_worker_survives_an_unexpected_job_error(tmp_path):
    from trend_v3.feishu_ws import FeishuCardActionHandler

    service, _, broker = approval_case(
        tmp_path,
        prepare=lambda http: fill_orders(http, {"BTCUSDT": (62101, "0.0022", "198")}),
    )
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    inspection = service.inspect_report(DAY)
    [item] = inspection["items"]
    action = action_frame(request_for(item, inspection))
    factory = service.broker_factory

    def interrupted():
        raise RuntimeError("fixture transport adapter failed unexpectedly")

    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    with FeishuCardActionHandler(service, notifier) as handler:
        service.broker_factory = interrupted
        handler.handle(action, lambda ack: ack_toast(ack))
        assert handler.wait_idle()
        assert not binance_writes(broker)
        service.broker_factory = factory
        handler.handle(action, lambda ack: ack_toast(ack))
        assert handler.wait_idle()
    assert sum(path == "/fapi/v1/order" for path, _ in binance_writes(broker)) == 1


def test_callback_without_running_consumer_rejects_acceptance(tmp_path):
    from trend_v3.feishu_ws import FeishuCardActionHandler

    service, _, broker = approval_case(tmp_path)
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    inspection = service.inspect_report(DAY)
    [item] = inspection["items"]
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    handler = FeishuCardActionHandler(service, notifier)
    replies = []
    handler.handle(action_frame(request_for(item, inspection)), replies.append)
    assert ack_toast(replies[0]) == {
        "type": "error",
        "content": "审批后台未就绪，请稍后重试",
    }
    assert handler.wait_idle(timeout=0) and not binance_writes(broker)


def test_unauthorized_operator_writes_bounded_private_diagnostic(tmp_path):
    from trend_v3.feishu_ws import FeishuCardActionHandler

    service, _, broker = approval_case(tmp_path)
    inspection = service.inspect_report(DAY)
    [item] = inspection["items"]
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    directory = service.config.hmac_secret_path.parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    log = directory / "feishu-auth.log"
    replies = []
    with FeishuCardActionHandler(service, notifier) as handler:
        action = action_frame(request_for(item, inspection), operator="ou_NewFixture")
        handler.handle(action, replies.append)
        assert ack_toast(replies[-1])["type"] == "error"
        first = log.read_text()
        assert first.endswith(" unauthorized_open_id=ou_NewFixture\n")
        assert first.count("\n") == 1 and log.stat().st_mode & 0o777 == 0o600
        log.write_text("x" * (64 * 1024))
        handler.handle(action, replies.append)
        assert log.stat().st_size <= 64 * 1024
        assert log.read_text().endswith(" unauthorized_open_id=ou_NewFixture\n")
    assert not binance_writes(broker)


def test_websocket_bootstrap_classifies_truncated_protocol_response(tmp_path):
    from http.client import IncompleteRead

    from trend_v3.feishu_ws import bootstrap_endpoint
    from trend_v3.interactive_notify import NotificationError

    notifier = make_notifier(tmp_path, CardHTTP())

    def truncated(*args):
        raise IncompleteRead(b"fixture partial endpoint response")

    with pytest.raises(NotificationError):
        bootstrap_endpoint(notifier, request_json=truncated)
