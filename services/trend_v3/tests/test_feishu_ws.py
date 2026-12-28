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


def action_frame(value, *, operator="ou_Fixture", version=2, message_id="om_1"):
    from trend_v3.feishu_ws import Frame

    action = {"value": value}
    if version == 2:
        payload = {
            "header": {"event_type": "card.action.trigger"},
            "event": {
                "operator": {"open_id": operator},
                "context": {"open_message_id": message_id},
                "action": action,
            },
        }
    else:
        payload = {"open_id": operator, "open_message_id": message_id, "action": action}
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


@pytest.mark.parametrize("mode", ["wave-expansion", "legacy-v01", "unknown-withdraw"])
def test_feishu_posts_withdraw_for_prequeued_stock(
    tmp_path, monkeypatch, capsys, mode,
):
    from test_paper_approval import (
        seed_legacy_v01,
        seed_scheduled_preopen,
        service_wave_case,
    )
    from test_paper_entry import OPEN

    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.interactive_notify import NotificationError
    from trend_v3.paper_store import readonly_store

    legacy = mode == "legacy-v01"
    unknown = mode == "unknown-withdraw"
    case = service_wave_case(tmp_path, monkeypatch, capsys, make_plan=not legacy)
    service = case.service
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    if legacy:
        reader = service.config.data_root / "reports" / f"{DAY}.html"
        seed_legacy_v01(tmp_path, service, reader, case.clock.now)
    class LostSecondReceipt(CardHTTP):
        def post(self, url, body, headers, timeout):
            response = super().post(url, body, headers, timeout)
            if response.get("data", {}).get("message_id") == "om_2":
                raise TimeoutError("fixture dropped the withdrawal card receipt")
            return response

    http = LostSecondReceipt() if unknown else CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    original = service.inspect_report(DAY)
    replies = []
    with FeishuCardActionHandler(service, notifier) as handler:
        approve = case.decision("US.ABC")
        if legacy:
            assert (
                seed_scheduled_preopen(service, approve)["item"]["state"]
                == "queued_preopen"
            )
            inspection = service.inspect_report(DAY)
        else:
            assert notifier.notify_if_needed(original, now=case.clock.now) == "om_1"
            seed_scheduled_preopen(service, approve)
            assert notifier.sync_latest_card(
                service.inspect_report(DAY), now=case.clock.now
            )
            old_withdraw = case.decision("US.ABC", "withdraw")
            case.wave.classes.append("Short crypto")
            inspection = service.inspect_report(DAY)
            assert inspection["revision"] == original["revision"]
            assert inspection["plan_id"] != original["plan_id"]
        message_id = "om_1" if legacy else "om_2"
        if unknown:
            with pytest.raises(NotificationError):
                notifier.notify_if_needed(inspection, now=case.clock.now)
            with readonly_store(notifier.store.path) as db:
                assert db.execute(
                    "SELECT status, feishu_message_id FROM feishu_interactive_cards "
                    "WHERE plan_id=?", (inspection["plan_id"],),
                ).fetchall() == [("unknown", None)]
        else:
            assert (
                notifier.notify_if_needed(inspection, now=case.clock.now) == message_id
            )
        if mode == "wave-expansion":
            retired = [card for mid, card in http.patches if mid == "om_1"][-1]
            assert "本卡已被" in json.dumps(retired, ensure_ascii=False)
            assert not decision_buttons(retired)
            before = service.database.read_bytes()
            handler.handle(action_frame(old_withdraw), replies.append)
            assert ack_toast(replies[-1])["type"] == "info"
            assert handler.wait_idle()
            assert service.database.read_bytes() == before
            unchanged = next(
                item for item in service.inspect_report(DAY)["items"]
                if item["code"] == "US.ABC"
            )
            assert unchanged["state"] == "queued_preopen"
        [withdraw] = [
            button["value"]
            for button in decision_buttons(json.loads(http.messages[-1]["content"]))
            if button["value"]["action"] == "withdraw"
        ]
        assert withdraw["plan_id"] == inspection["plan_id"]
        delivery_before = notifier.store.path.read_bytes()
        handler.handle(action_frame(withdraw, message_id=message_id), replies.append)
        assert ack_toast(replies[-1])["type"] == "info" and handler.wait_idle()
        stock = next(
            item for item in service.inspect_report(DAY)["items"]
            if item["code"] == "US.ABC"
        )
        assert stock["state"] == "withdrawn"
        if unknown:
            key = (withdraw["plan_id"], withdraw["item_id"])
            with readonly_store(service.database) as db:
                assert db.execute(
                    "SELECT quantity FROM approvals WHERE plan=? AND item=?", key,
                ).fetchall() == [("0",)]
                assert db.execute(
                    "SELECT reason FROM decisions WHERE plan=? AND item=?", key,
                ).fetchall() == [("ray_withdrawn",)]
            assert notifier.store.path.read_bytes() == delivery_before
            assert len(http.messages) == 2
    case.clock.now = OPEN
    assert service.dispatch_due_openings(DAY) == [] and not case.sdk.writes


@pytest.mark.parametrize("delivery", ["unknown", "other-item"])
def test_unconfirmed_card_cannot_commit_a_signed_preopen_approval(tmp_path, delivery):
    from datetime import datetime
    from types import SimpleNamespace

    from test_paper_crypto_exec import FilledOpenD

    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.interactive_notify import NotificationError

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(seconds=10))
    sdk = FilledOpenD()
    service, _, broker = approval_case(
        tmp_path, stock=True, sdk=sdk, cutoff=clock.now, clock=lambda: clock.now,
    )
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))

    class LostReceipt(CardHTTP):
        def post(self, url, body, headers, timeout):
            response = super().post(url, body, headers, timeout)
            if response.get("data"):
                raise TimeoutError("fixture dropped the send confirmation")
            return response

    http = LostReceipt() if delivery == "unknown" else CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    inspection = service.inspect_report(DAY)
    stock = next(item for item in inspection["items"] if item["code"] == "US.ABC")
    if delivery == "unknown":
        sent = inspection
        with pytest.raises(NotificationError):
            notifier.notify_if_needed(sent, now=clock.now)
        assert notifier.store.sent_parts(DAY) == []
    else:
        [crypto] = [item for item in inspection["items"] if item is not stock]
        sent = inspection | {"items": [crypto]}
        assert notifier.notify_if_needed(sent, now=clock.now) == "om_1"
        assert notifier.store.confirms_action(
            DAY, sent["revision"], sent["plan_id"], "om_1", crypto["item_id"],
        )
    before = service.database.read_bytes(), notifier.store.path.read_bytes()
    replies = []
    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(request_for(stock, inspection)), replies.append)
        assert handler.wait_idle()
    assert ack_toast(replies[-1]) == {
        "type": "error",
        "content": "当前卡片送达状态未确认，无法保障撤回与回执同步，请待状态核实",
    }
    assert (service.database.read_bytes(), notifier.store.path.read_bytes()) == before
    assert notifier.notify_if_needed(sent, now=clock.now) is None
    assert len(http.messages) == 1 and http.patches == []
    clock.now = opens
    assert service.dispatch_due_openings(DAY) == []
    assert not sdk.writes and not binance_writes(broker)


def test_callback_rejects_minimum_timestamp_and_keeps_processing(tmp_path):
    from trend_v3.feishu_ws import FeishuCardActionHandler

    service, _, broker = approval_case(tmp_path)
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    inspection = service.inspect_report(DAY)
    [item] = inspection["items"]
    value = request_for(item, inspection, "deny")
    malformed = value | {
        "expires_at": "0001-01-01T00:00:00+00:00",
        "signature": "invalid",
    }
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    assert notifier.notify_if_needed(inspection, now=NOW) == "om_1"
    before = service.database.read_bytes()
    replies = []
    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(malformed), replies.append)
        assert ack_toast(replies[-1]) == {
            "type": "error", "content": "互动审批授权无效或已过期",
        }
        assert handler.wait_idle() and service.database.read_bytes() == before
        assert not http.patches and not binance_writes(broker)
        handler.handle(action_frame(value), replies.append)
        assert ack_toast(replies[-1])["type"] == "info"
        assert handler.wait_idle()
    assert service.inspect_report(DAY)["items"][0]["state"] == "denied"


@pytest.mark.parametrize("mode", ["withdraw-first", "submitted", "legacy-v01"])
def test_preopen_withdraw_persists_consistently_is_mutually_exclusive_and_surfaces_rejection_on_card(  # noqa: E501
    tmp_path, monkeypatch, capsys, mode,
):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime
    from pathlib import Path
    from types import SimpleNamespace

    from test_paper_approval import seed_legacy_v01, seed_scheduled_preopen
    from test_paper_crypto_exec import FilledOpenD

    from trend_v3 import paper_cli
    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.paper_approval import ApprovalService
    from trend_v3.paper_entry import PaperEntry
    from trend_v3.paper_store import readonly_store

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(seconds=20))
    sdk = FilledOpenD()
    service, reader, _ = approval_case(
        tmp_path, stock=True, sdk=sdk, cutoff=clock.now, clock=lambda: clock.now,
    )
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    if mode == "legacy-v01":
        old, _, _, _ = seed_legacy_v01(tmp_path, service, reader, clock.now)
    reject_patch = Event()

    class Transport(CardHTTP):
        def request(self, url, body, headers, timeout, *, method="POST"):
            if method == "PATCH" and reject_patch.is_set():
                return {"code": 503}
            return super().request(url, body, headers, timeout, method=method)

    http = Transport()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    plan = service.inspect_report(DAY)
    if mode == "legacy-v01":
        assert plan["revision"] == "v01" and plan["plan_id"] == old["id"]
        assert not old["owner"].startswith("interactive-")
    stock = next(item for item in plan["items"] if item["code"] == "US.ABC")
    assert notifier.notify_if_needed(plan, now=clock.now) == "om_1"
    ack = []
    with FeishuCardActionHandler(service, notifier) as handler:
        seed_scheduled_preopen(service, request_for(stock, plan))
        assert notifier.sync_latest_card(service.inspect_report(DAY), now=clock.now)
        [button] = [
            button for button in decision_buttons(http.patches[-1][1])
            if button["value"]["action"] == "withdraw"
        ]
        withdraw = button["value"]
        handler.handle(action_frame(withdraw | {"action": "approve"}), ack.append)
        assert ack_toast(ack[-1])["type"] == "error"
        if mode == "submitted":
            clock.now = opens
            [filled] = service.dispatch_due_openings(DAY)
            assert filled["state"] == "filled"
            settled = service.inspect_report(DAY)
            [prior] = [row for row in settled["items"]
                       if row["item_id"] == stock["item_id"]]
            assert notifier.sync_latest_card(settled, now=clock.now)
            reject_patch.set()
            handler.handle(action_frame(withdraw), ack.append)
            assert ack_toast(ack[-1])["type"] == "error"
            assert handler.wait_idle()
            previous_card = json.dumps(http.patches[-1][1], ensure_ascii=False)
            assert "撤回未生效" not in previous_card
            reject_patch.clear()
            assert notifier.sync_latest_card(service.inspect_report(DAY), now=clock.now)
        else:
            started, opening_started, release = Event(), Event(), Event()
            original = PaperEntry.record_reply

            def pause(entry, plan_id, reply, *, now):
                result = original(entry, plan_id, reply, now=now)
                if reply["decision"] == "withdraw":
                    assert result["recorded"]
                    started.set()
                    assert release.wait(5)
                return result

            def dispatch():
                opening_started.set()
                return service.dispatch_due_openings(DAY)

            monkeypatch.setattr(PaperEntry, "record_reply", pause)
            with ThreadPoolExecutor(max_workers=1) as pool:
                handler.handle(action_frame(withdraw), ack.append)
                assert ack_toast(ack[-1])["type"] == "info"
                try:
                    assert started.wait(5)
                    clock.now = opens
                    dispatched = pool.submit(dispatch)
                    assert opening_started.wait(5)
                finally:
                    release.set()
                assert dispatched.result(timeout=5) == []
                assert handler.wait_idle()

    restarted = ApprovalService(
        service.config, service.signer, broker_factory=service.broker_factory,
        clock=service.clock,
    )
    if mode == "submitted":
        assert len(sdk.writes) == 1
        patch = json.dumps(http.patches[-1][1], ensure_ascii=False)
        assert "撤回未生效" in patch and "全部成交" in patch
        [item] = [row for row in restarted.inspect_report(DAY)["items"]
                  if row["item_id"] == stock["item_id"]]
        assert (item["order_id"], item["filled"]) == (
            prior["order_id"], prior["filled"],
        )
        assert item["order_id"] and item["state"] == "filled"
    else:
        with readonly_store(service.database) as db:
            assert db.execute(
                "SELECT state, reason FROM decisions WHERE plan=? AND item=?",
                (plan["plan_id"], stock["item_id"]),
            ).fetchone() == ("withdrawn", "ray_withdrawn")
            assert db.execute(
                "SELECT quantity FROM approvals WHERE plan=? AND item=?",
                (plan["plan_id"], stock["item_id"]),
            ).fetchone() == ("0",)
        [item] = [row for row in restarted.inspect_report(DAY)["items"]
                  if row["item_id"] == stock["item_id"]]
        assert (item["state"], item["reason"]) == ("withdrawn", "ray_withdrawn")
        assert restarted.dispatch_due_openings(DAY) == [] and sdk.writes == []
        assert "已撤回" in json.dumps(http.patches[-1][1], ensure_ascii=False)
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.now)
        assert paper_cli.main(["--report-date", DAY, "status"]) == 0
        status = json.loads(capsys.readouterr().out)
        assert status["report_version"] == plan["revision"]
        assert (stock["code"], "withdrawn", "ray_withdrawn") in {
            (row["code"], row["state"], row.get("reason"))
            for row in status["results"]
        }


@pytest.mark.parametrize("version", [1, 2])
def test_card_ack_precedes_order_and_updates_receipt_without_duplicate(
    tmp_path, version,
):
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
        handler.handle(action_frame(value, version=version), accepted.append)
        assert ack_toast(accepted[-1])["type"] == "info"
        assert handler.wait_idle(timeout=5)
        receipt = service.inspect_report(DAY)["items"][0]
        assert (receipt["state"], receipt["order_id"]) == ("filled", "62101")
        assert sum(path == "/fapi/v1/order" for path, _ in binance_writes(broker)) == 1


@pytest.mark.parametrize("already_submitted", [False, True])
def test_accepted_click_reports_card_retired_while_queued(tmp_path, already_submitted):
    from types import SimpleNamespace

    from test_paper_crypto_exit import prepare_exits, publish_fixture

    from trend_v3.feishu_ws import FeishuCardActionHandler

    clock = SimpleNamespace(now=NOW)
    service, _, broker = approval_case(tmp_path, clock=lambda: clock.now)
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    http = CardHTTP()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=service.inspect_report,
    )
    inspection = service.inspect_report(DAY)
    assert notifier.notify_if_needed(inspection, now=NOW) == "om_1"
    [item] = inspection["items"]
    value = request_for(item, inspection)

    def retire_after_acceptance(ack):
        assert ack_toast(ack)["type"] == "info"
        clock.now += timedelta(seconds=1)
        publish_fixture(
            tmp_path, prepare_exits(service.config.data_root, clock.now, "v03", []),
        )
        newer = service.inspect_report(DAY)
        assert newer["revision"] == "v03"
        assert all(row.get("item_id") != item["item_id"] for row in newer["items"])
        assert not any(row["code"] == item["code"] for row in newer["items"])
        notifier.retire_superseded_cards(DAY, newer["revision"], now=clock.now)
        assert not notifier.store.confirms_action(
            DAY, inspection["revision"], inspection["plan_id"], "om_1", item["item_id"],
        )

    with FeishuCardActionHandler(service, notifier) as handler:
        if already_submitted:
            fill_orders(broker, {"BTCUSDT": (62101, item["quantity"], "198")})
            accepted = []
            handler.handle(action_frame(value), accepted.append)
            assert handler.wait_idle()
            assert ack_toast(accepted[0])["type"] == "info"
            [receipt] = service.inspect_report(DAY)["items"]
            assert receipt["order_id"] == "62101" and receipt["submitted_at"]
        handler.handle(action_frame(value), retire_after_acceptance)
        assert handler.wait_idle()
    if already_submitted:
        assert sum(path == "/fapi/v1/order" for path, _ in binance_writes(broker)) == 1
        assert len(http.messages) == 1
        return
    assert binance_writes(broker) == []
    _, notice = http.messages
    assert all(text in notice["content"] for text in (
        "没有下单成功", "卡片已更新", "请在新卡上操作",
    ))


@pytest.mark.parametrize("status", ["submitted", "attempt-only", "unavailable"])
def test_reconcile_error_after_submission_does_not_announce_failure(
    tmp_path, monkeypatch, status,
):
    import sqlite3

    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.paper_entry import PaperEntry

    service, _, broker = approval_case(tmp_path)
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    http = CardHTTP()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=service.inspect_report,
    )
    inspection = service.inspect_report(DAY)
    assert notifier.notify_if_needed(inspection, now=NOW) == "om_1"
    [item] = inspection["items"]
    fill_orders(broker, {"BTCUSDT": (62101, item["quantity"], "198")})
    order_writes = []

    def unavailable(*_args, **_kwargs):
        raise sqlite3.OperationalError("fixture receipt ledger unavailable")

    def fail_after_order(*_args, **_kwargs):
        order_writes.extend(path for path, _ in binance_writes(broker)
                            if path == "/fapi/v1/order")
        unavailable()

    def attempt_without_stamp(date, **item_filter):
        [row] = service.order_receipts(date, **item_filter)
        assert row["attempt_token"]
        return [row | {"submitted_at": None, "state": "failed"}]

    with monkeypatch.context() as scoped:
        scoped.setattr(PaperEntry, "reconcile", fail_after_order)
        if status == "unavailable":
            scoped.setattr(notifier, "order_receipts", unavailable)
        elif status == "attempt-only":
            scoped.setattr(notifier, "order_receipts", attempt_without_stamp)
        with FeishuCardActionHandler(service, notifier) as handler:
            handler.handle(action_frame(request_for(item, inspection)), lambda _: None)
            assert handler.wait_idle()
    assert order_writes == ["/fapi/v1/order"]
    assert not any("没有下单成功" in row["content"] for row in http.messages)
    if status != "unavailable":
        assert len(http.messages) == 1
        if status == "attempt-only":
            with monkeypatch.context() as scoped:
                scoped.setattr(notifier, "order_receipts", attempt_without_stamp)
                notifier.notify_orders(service.inspect_report(DAY), now=NOW)
            assert len(http.messages) == 1
    else:
        _, pending = http.messages
        assert "委托状态待核" in pending["content"]
    notifier.notify_orders(service.inspect_report(DAY), now=NOW)
    _, *_, sent, filled = http.messages
    assert "已发送委托" in sent["content"] and "已成交" in filled["content"]


@pytest.mark.parametrize(
    "case",
    ["empty", "case-sensitive", "forged", "tampered", "expired", "night", "stale"],
)
def test_callback_rejects_unauthorized_forged_early_and_stale_decisions(
    tmp_path, caplog, case,
):
    from datetime import datetime

    from test_paper_crypto_exit import prepare_exits, publish_fixture

    from trend_v3.feishu_ws import FeishuCardActionHandler

    service, _, broker = approval_case(tmp_path)
    if case != "empty":
        service.config = replace(
            service.config, allowed_feishu_open_ids=("ou_Fixture",)
        )
    inspection = service.inspect_report(DAY, now=NOW)
    [item] = inspection["items"]
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    assert notifier.notify_if_needed(inspection, now=NOW) == "om_1"
    assert notifier.store.confirms_action(
        DAY, inspection["revision"], inspection["plan_id"], "om_1", item["item_id"],
    )
    value = request_for(item, inspection)
    service.validate_decision(**value, now=NOW)
    operator = "ou_fixture" if case == "case-sensitive" else "ou_Fixture"
    error = "互动审批授权无效或已过期"
    if case in {"empty", "case-sensitive"}:
        error = "未授权飞书操作者，已拒绝执行"
    if case == "forged":
        value["signature"] = "invalid"
    elif case == "tampered":
        value["issued_at"] = (NOW - timedelta(seconds=1)).isoformat()
    elif case == "expired":
        expires = datetime.fromisoformat(value["expires_at"])
        service.clock = lambda: expires
    elif case == "night":
        now = NOW - timedelta(days=1)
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
        expires = now + timedelta(days=1)
        value = signed | {
            "issued_at": now.isoformat(),
            "expires_at": expires.isoformat(),
            "signature": service.signer.sign_decision(
                **signed, issued_at=now, expires_at=expires
            ),
        }
        error = "T−1 晚间仅预检，审批于台北时间 00:00 解锁"
    elif case == "stale":
        now = NOW + timedelta(seconds=1)
        service.clock = lambda: now
        newer_evidence = prepare_exits(service.config.data_root, now, "v03", [])
        publish_fixture(tmp_path, newer_evidence)
        newer = service.inspect_report(DAY)
        assert newer["revision"] == "v03" and newer["plan_id"] != value["plan_id"]

    before = service.database.read_bytes()
    acked = []
    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(value, operator=operator), acked.append)
        assert handler.wait_idle(timeout=5)
    [ack] = acked
    toast = ack_toast(ack)
    if case == "stale":
        assert toast["type"] == "info"
        assert f"Feishu card decision could not complete ({DAY})" in caplog.messages
    else:
        assert toast == {"type": "error", "content": error}
    assert service.database.read_bytes() == before and not binance_writes(broker)
    if case == "expired":
        assert [message_id for message_id, _ in http.patches] == ["om_1"]
    else:
        assert not http.patches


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


@pytest.mark.parametrize("delay", [1, 89, 600])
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
    assert notifier.notify_if_needed(inspection, now=clock.now) == "om_1"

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
    if delay < 600:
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
    assert notifier.notify_if_needed(inspection, now=NOW) == "om_1"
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
    assert notifier.notify_if_needed(inspection, now=NOW) == "om_1"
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
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    inspection = service.inspect_report(DAY)
    [item] = inspection["items"]
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    assert notifier.notify_if_needed(inspection, now=NOW) == "om_1"
    assert notifier.store.confirms_action(
        DAY, inspection["revision"], inspection["plan_id"], "om_1", item["item_id"],
    )
    before = service.database.read_bytes()
    directory = service.config.hmac_secret_path.parent
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    log = directory / "feishu-auth.log"
    replies = []
    with FeishuCardActionHandler(service, notifier) as handler:
        action = action_frame(request_for(item, inspection), operator="ou_NewFixture")
        handler.handle(action, replies.append)
        assert ack_toast(replies[-1]) == {
            "type": "error", "content": "未授权飞书操作者，已拒绝执行",
        }
        first = log.read_text()
        assert first.endswith(" unauthorized_open_id=ou_NewFixture\n")
        assert first.count("\n") == 1 and log.stat().st_mode & 0o777 == 0o600
        log.write_text("x" * (64 * 1024))
        handler.handle(action, replies.append)
        assert log.stat().st_size <= 64 * 1024
        assert log.read_text().endswith(" unauthorized_open_id=ou_NewFixture\n")
    assert service.database.read_bytes() == before
    assert not http.patches and not binance_writes(broker)


def test_websocket_bootstrap_classifies_truncated_protocol_response(tmp_path):
    from http.client import IncompleteRead

    from trend_v3.feishu_ws import bootstrap_endpoint
    from trend_v3.interactive_notify import NotificationError

    notifier = make_notifier(tmp_path, CardHTTP())

    def truncated(*args):
        raise IncompleteRead(b"fixture partial endpoint response")

    with pytest.raises(NotificationError):
        bootstrap_endpoint(notifier, request_json=truncated)
