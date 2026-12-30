"""Private HTTP and in-card behavior through the real localhost server."""

from http.client import IncompleteRead

import pytest


def test_readonly_http_two_step_grant_serves_exact_static_html_with_readonly_csp_and_no_side_effects(  # noqa: E501
    tmp_path, monkeypatch,
):
    from datetime import timedelta
    from urllib.parse import urlencode

    from test_paper_approval import approval_case
    from test_paper_crypto_plan import DAY, NOW

    from trend_v3 import interactive_web

    service, reader, http = approval_case(tmp_path)
    body = reader.read_bytes()
    date = f"/reports/{DAY}"
    grant = service.signer.sign_grant(
        report_date=DAY, issued_at=NOW, expires_at=NOW + timedelta(minutes=15),
    )
    with running_server(service) as request:
        assert request("GET", date)[0] == 403
        assert request("GET", date + "?grant=invalid")[0] == 403
        code, headers, raw = request("GET", date + "?" + urlencode({"grant": grant}))
        assert (code, headers["Location"], raw) == (303, date, b"")
        cookie = headers["Set-Cookie"]
        assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
        auth = {"Cookie": cookie.split(";", 1)[0]}
        code, headers, raw = request("GET", date, headers=auth)
        assert (code, raw) == (200, body)
        assert headers["Cache-Control"] == "no-store"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert headers["X-Frame-Options"] == "DENY"
        policy = headers["Content-Security-Policy"]
        assert all(f"{rule} 'none'" in policy for rule in (
            "default-src", "form-action", "base-uri", "frame-ancestors",
        ))
        assert "nonce-" not in policy and "connect-src 'self'" not in policy
        assert request("GET", f"/api/reports/{DAY}/state", headers=auth)[0] == 404
        code, headers, _ = request("POST", "/api/approvals/decide", b"{}", auth)
        assert (code, headers["Allow"]) == (405, "GET")
        reader.write_bytes(body + b"tampered")
        assert request("GET", date, headers=auth)[0] == 404
        reader.write_bytes(body)
        monkeypatch.setattr(interactive_web, "is_allowed_client_ip", lambda _: False)
        assert request("GET", date, headers=auth)[0] == 403
    assert not service.database.parent.exists()
    assert http.calls == [] and reader.read_bytes() == body


def test_supervisor_refreshes_positions_daily_without_blocking_maintenance(
    tmp_path, monkeypatch,
):
    from datetime import timedelta
    from threading import Event, Thread

    from test_interactive_notify import CardHTTP, make_notifier
    from test_paper_approval import (
        new_hk_wave_edition,
        proportional_stock_case,
        request_for,
    )
    from test_paper_crypto_plan import DAY, NOW
    from test_paper_entry import PlanningOpenD

    from trend_v3 import interactive_web
    from trend_v3.paper_entry import PaperEntry

    sdk = PlanningOpenD()
    service, _, _ = proportional_stock_case(tmp_path, sdk, ("ABC", "XYZ"))
    http = CardHTTP()
    supervisor = interactive_web.Supervisor(
        service, startup_pin="test",
        notifier=make_notifier(tmp_path, http, request_json=http.request),
    )
    supervisor.maintenance_wake.wait = lambda _: supervisor.stopping.set()
    monkeypatch.setattr(interactive_web, "read_release_pin", lambda _: "test")
    entered, release = Event(), Event()
    reads = []
    clock = NOW.replace(hour=15, minute=59)
    service.clock = service.live_clock = lambda: clock
    freeze = PaperEntry.freeze_positions

    def read(entry, now, **kwargs):
        if kwargs.get("side") == "binance":
            return True
        if kwargs.get("side") == "futu":
            reads.append(now)
            entered.set()
            if len(reads) == 1:
                assert release.wait(5)
        return freeze(entry, now, **kwargs)

    monkeypatch.setattr(PaperEntry, "freeze_positions", read)

    def tick():
        supervisor.stopping.clear()
        supervisor._maintain()

    try:
        tick()
        assert entered.wait(2)
        worker = supervisor.position_workers["futu"]
        supervisor.position_workers["binance"].join(2)
        assert worker.is_alive() and supervisor.position_refresh["binance"][1] is None
        report = service.inspect_report(DAY)
        stock = next(i for i in report["items"] if i["report_code"] == "ABC")
        assert service.decide(**request_for(stock, report))["item"]["state"] == "active"
        sdk.history = [sdk.writes[0] | {
            "order_id": "paper-a", "order_status": "FILLED_ALL",
            "dealt_qty": 100, "dealt_avg_price": "20",
        }]
        new_hk_wave_edition(tmp_path, service, clock)
        tick()
        assert any("HK.00005" in msg["content"] for msg in http.messages)
        assert not service.pending_receipt_days()
        assert supervisor.position_workers["futu"] is worker and reads == [clock]
        supervisor.stopping.clear()
        running = Thread(target=supervisor.run)
        running.start()
        supervisor.stop()
        running.join(2)
        assert not running.is_alive() and worker.is_alive() and worker.daemon
    finally:
        release.set()
    worker.join(2)
    tick()
    assert supervisor.position_workers["futu"] is worker and reads == [clock]
    boundary = clock + timedelta(minutes=1)

    def cross_boundary(*_, **__):
        nonlocal clock
        clock = boundary

    monkeypatch.setattr(service, "reconcile_active_orders", cross_boundary)
    tick()
    worker = supervisor.position_workers["futu"]
    worker.join(2)
    tick()
    assert supervisor.position_workers["futu"] is worker
    assert reads == [clock - timedelta(minutes=1), clock]


def test_supervisor_plans_without_feishu_and_reconciles_cross_day_post_close_unknown_orders(  # noqa: E501
    tmp_path, monkeypatch,
):
    from datetime import timedelta
    from types import SimpleNamespace

    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_exec import binance_writes, fill_orders
    from test_paper_crypto_exit import prepare_exits, publish_fixture
    from test_paper_crypto_plan import DAY, NOW

    from trend_v3.interactive_web import Supervisor
    from trend_v3.paper_store import readonly_store

    clock = SimpleNamespace(now=NOW)
    service, _, http = approval_case(tmp_path, clock=lambda: clock.now)
    plan = service.inspect_report(DAY)
    [item] = plan["items"]
    fill_orders(http, {"BTCUSDT": (62101, "0.0022", "198")})
    order = "/fapi/v1/order"
    transmit, query = ("POST", order), ("GET", order)
    submit, find = http.responses[transmit], http.responses[query]

    def lost_response(params):
        submit(params)
        raise TimeoutError("lost original response")

    http.responses[transmit] = lost_response
    http.responses[query] = TimeoutError()
    assert service.decide(**request_for(item, plan))["item"]["state"] == "unknown"
    publish_fixture(tmp_path, prepare_exits(service.config.data_root, NOW, "v03", []))
    clock.now += timedelta(days=3)
    today = clock.now.date().isoformat()
    assert today != DAY
    publish_fixture(tmp_path, prepare_exits(
        service.config.data_root, clock.now, "v01", [],
    ))
    http.responses[query] = find
    old, _ = service._current(DAY)
    scope = {"date": DAY, "owner": old["owner"], "id": old["session"],
             "kind": "scheduled"}
    before = len(http.calls)
    with service._live(scope, DAY) as entry:
        entry.reconcile(old["id"], pending_only=True, now=clock.now)
    assert len(http.calls) == before

    def tick():
        supervisor = Supervisor(service, startup_pin="test", notifier=None)
        supervisor.maintenance_wake.wait = lambda _: supervisor.stop()
        supervisor._maintain()

    calls = []
    refresh = service.refresh_report

    def intermittent_refresh(date, *, now):
        calls.append(date)
        if len(calls) == 1:
            raise OSError("display unavailable")
        return refresh(date, now=now)

    monkeypatch.setattr(service, "refresh_report", intermittent_refresh)
    assert service.pending_receipt_days() == {DAY}
    tick()
    assert service._current(today)[0]["owner"] == f"interactive-{today}"
    assert DAY in service.pending_display_refreshes
    with readonly_store(service.database) as db:
        assert db.execute("SELECT state, order_id, plan FROM attempts").fetchall() == [
            ("filled", "62101", old["id"]),
        ]
    assert [path for path, _ in binance_writes(http)].count(order) == 1
    assert service.pending_receipt_days() == set()
    tick()
    assert DAY not in service.pending_display_refreshes and calls.count(DAY) == 2


def test_bind_guard_allows_loopback_and_tailscale_ips_and_rejects_wildcard_or_lan():
    from types import SimpleNamespace

    from trend_v3.interactive_web import build_server
    from trend_v3.paper_approval import is_allowed_client_ip, validate_bind_host

    for host in ("127.0.0.1", "::1", "100.64.0.1", "fd7a:115c:a1e0::1"):
        assert validate_bind_host(host) == host
        assert is_allowed_client_ip(host)
    for host in (
        "0.0.0.0",
        "::",
        "localhost",
        "192.168.1.1",
        "10.1.2.3",
        "172.16.1.1",
        "203.0.113.9",
    ):
        assert not is_allowed_client_ip(host)
        with pytest.raises(ValueError):
            build_server(
                SimpleNamespace(config=SimpleNamespace(bind_host=host, bind_port=0))
            )


def test_http_auth_requires_valid_grant_or_tailscale_login(tmp_path):
    from dataclasses import replace

    from test_paper_approval import approval_case
    from test_paper_crypto_plan import DAY

    service, reader, _ = approval_case(tmp_path)
    service.config = replace(
        service.config,
        external_base_url="https://report.example.invalid",
        trust_tailscale_serve_headers=True,
        allowed_tailscale_users=("operator@example.invalid",),
    )
    report = f"/reports/{DAY}"
    with running_server(service) as request:
        assert request("GET", report)[0] == 403
        assert request("GET", report + "?grant=forged")[0] == 403
        assert request("GET", report, headers={
            "Tailscale-User-Login": "someone@example.invalid",
        })[0] == 403
        status, _, body = request("GET", report, headers={
            "Tailscale-User-Login": "Operator@Example.Invalid",
        })
        assert (status, body) == (200, reader.read_bytes())
        cookie = grant_cookie(request, service, report, secure=True)
        assert request("GET", report, headers=cookie)[0] == 200
        assert request("GET", f"/api/reports/{DAY}/state", headers=cookie)[0] == 404
        for origin in (
            "https://other.example.invalid", "https://report.example.invalid",
        ):
            status, headers, _ = request(
                "POST", "/api/approvals/decide", b"{}",
                cookie | {"Origin": origin},
            )
            assert (status, headers["Allow"]) == (405, "GET")
            assert not any(key.lower().startswith("access-control-") for key in headers)


def running_server(service):
    from contextlib import contextmanager
    from http.client import HTTPConnection
    from threading import Thread

    from trend_v3.interactive_web import build_server

    def request(method, target, body=None, headers=None):
        client = HTTPConnection("127.0.0.1", request.port, timeout=5)
        try:
            client.request(method, target, body, headers or {})
            response = client.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            client.close()

    @contextmanager
    def bound_request():
        with build_server(service, port=0) as server:
            request.port = server.server_port
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
            thread.start()
            try:
                yield request
            finally:
                server.shutdown()
                thread.join(timeout=5)

    return bound_request()


def verified_reader(service, reader, *, equity=False):
    from hashlib import sha256

    from test_paper_entry import DAY, private_input

    from trend_v3.paper_authority import read_json

    body = """<!doctype html><html><head><title>Report</title></head><body>
    <header><h1>Daily report</h1></header><main id="report">
      <section id="long"><details class="class-row">
        <summary><span class="class-name">Verified board group</span></summary>
        <div class="entry-positive"><ul>
          <li class="asset reader-card"><article class="reader-surface fresh">
            <h4 class="reader-name">BTC-USD <span>· BTC</span></h4>
          </article></li>
        </ul></div>
        <details class="entry-watch"><ul>
          <li class="asset reader-card"><article class="reader-surface fresh">
            <h4 class="reader-name">BTC-USD</h4>
            <p class="reader-classification">可开仓</p>
          </article></li>
        </ul></details>
      </details></section>
      <section id="short"><details class="class-row">
        <summary><span class="class-name">Short crypto</span></summary>
        <ul><li class="asset reader-card"><article class="reader-surface fresh">
          <h4 class="reader-name">ETH <span>· Ethereum</span></h4>
          <p class="reader-markers">
            <span class="reader-marker">直属</span> ·
            <span class="reader-marker">应建观察仓</span> ·
            <span class="reader-marker">趋势动物可查</span>
          </p>
        </article></li></ul>
      </details></section>
      <section id="simulation"><h2>模拟盘持仓情况</h2><p>未接入</p></section>
    </main></body></html>"""
    if equity:
        body = body.replace(
            "</ul></div>",
            """</ul></div><ul><li class="asset reader-card">
            <article class="reader-surface fresh">
              <h4 class="reader-name">ABC <span>· Equity</span></h4>
              <span class="reader-marker">应建观察仓</span>
            </article></li></ul>""",
            1,
        )
    raw = body.encode()
    reader.write_bytes(raw)
    directory = service.evidence / DAY / "v02"
    name = "report-verification.json"
    info = read_json(directory / name)
    private_input(directory, name, info | {"report_sha256": sha256(raw).hexdigest()})
    return raw


def grant_cookie(request, service, report, *, secure=False):
    from datetime import timedelta

    from test_paper_entry import DAY

    now = service.clock()
    grant = service.signer.sign_grant(
        report_date=DAY, issued_at=now, expires_at=now + timedelta(hours=1)
    )
    status, headers, _ = request("GET", f"{report}?grant={grant}")
    assert status == 303
    if secure:
        assert "; Secure" in headers["Set-Cookie"]
    return {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}


def test_get_report_preserves_existing_v1_cards_without_controls_or_disk_mutation(
    tmp_path,
):
    from test_paper_approval import approval_case
    from test_paper_entry import DAY

    service, reader, _ = approval_case(tmp_path, eth=True)
    original = verified_reader(service, reader)
    target = f"/reports/{DAY}"
    with running_server(service) as request:
        auth = grant_cookie(request, service, target)
        status, _, raw = request("GET", target, headers=auth)
    assert (status, raw) == (200, original)
    assert reader.read_bytes() == original
    assert not service.database.exists()
    for section in (b'entry-positive', b'entry-watch', b'id="short"'):
        assert section in raw
    assert b"interactive-order-box" not in raw and b"fetch(" not in raw


def test_http_post_rejects_valid_decision_without_placing_order(tmp_path):
    import json

    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_exec import binance_writes
    from test_paper_entry import DAY

    service, _, http = approval_case(tmp_path)
    plan = service.inspect_report(DAY)
    [item] = plan["items"]
    report = f"/reports/{DAY}"
    with running_server(service) as request:
        auth = grant_cookie(request, service, report)
        payload = json.dumps(request_for(item, plan)).encode()
        status, headers, _ = request("POST", "/api/approvals/decide", payload, auth)
        assert (status, headers["Allow"]) == (405, "GET")
    assert not binance_writes(http)
    assert service.inspect_report(DAY)["items"][0]["state"] == "actionable"


def test_supervisor_dispatches_preopen_order_at_open_and_drains_on_pin_change(tmp_path):
    import json
    from datetime import datetime, timedelta
    from threading import Event, Thread
    from types import SimpleNamespace

    from test_interactive_notify import CardHTTP, make_notifier
    from test_paper_approval import approval_case, request_for, seed_scheduled_preopen
    from test_paper_crypto_exec import FilledOpenD
    from test_paper_entry import DAY, RELEASE

    from trend_v3.interactive_notify import (
        _item_key,
        _part_rendered_state,
        _ready_classes,
        report_url,
    )
    from trend_v3.interactive_web import Supervisor

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(seconds=20))
    sent = Event()
    sdk = FilledOpenD(on_order=lambda _: sent.set())
    service, _, _ = approval_case(
        tmp_path,
        stock=True,
        sdk=sdk,
        cutoff=clock.now,
        clock=lambda: clock.now,
    )
    pin_file = tmp_path / ".config/trend-animals/daily_release.py"
    pin_file.write_text(f"PIN = {RELEASE!r}\n")
    inspection = service.inspect_report(DAY)
    item = next(row for row in inspection["items"] if row["code"] == "US.ABC")
    assert (
        seed_scheduled_preopen(service, request_for(item, inspection))["item"]["state"]
        == "queued_preopen"
    )

    patched = Event()
    message_id = "om_1"

    class ObservedCardHTTP(CardHTTP):
        def request(self, url, body, headers, timeout, *, method="POST"):
            result = super().request(url, body, headers, timeout, method=method)
            if method == "PATCH" and url.endswith(f"/{message_id}"):
                card = json.loads(body["content"])
                if any(
                    "US.ABC" in element["content"] and "全部成交" in element["content"]
                    for element in card["elements"] if element["tag"] == "markdown"
                ):
                    patched.set()
            return result

    http = ObservedCardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    # Restore the card previously sent by the release that included preopen rows.
    stage = "execution"
    key = (DAY, inspection["revision"], inspection["plan_id"], stage)
    keys = [_item_key(row) for row in inspection["items"]]
    rows = [row for row in inspection["items"] if row["state"] == "actionable"]
    ready_classes = _ready_classes(inspection)
    url = report_url(notifier.config, notifier.signer, DAY, now=clock.now)
    assert notifier.store.begin(
        key, rows, url, ready_classes, [keys], clock.now, first=0, count=1,
    )
    notifier.store.confirm(
        key, 0, message_id, clock.now,
        _part_rendered_state(inspection, keys, stage, 0, 1),
        ready_classes=ready_classes,
    )
    supervisor = Supervisor(service, startup_pin=RELEASE, notifier=notifier)
    results = []
    thread = Thread(target=lambda: results.append(supervisor.run()), daemon=True)
    thread.start()
    try:
        assert sdk.writes == []
        clock.now = opens
        service.wake_event.set()
        assert sent.wait(5)
        assert patched.wait(5)
        pin_file.write_text("PIN = " + repr("4" * 40) + "\n")
        service.wake_event.set()
        thread.join(timeout=5)
        assert not thread.is_alive() and results == [0]
        assert len(sdk.writes) == 1
        [notice] = [
            row
            for row in service.inspect_report(DAY)["items"]
            if row["code"] == "US.ABC"
        ]
        assert notice["state"] == "filled"
    finally:
        supervisor.stop()
        thread.join(timeout=5)


def test_served_verified_reader_preserves_inline_readonly_csp(tmp_path):
    from hashlib import sha256

    from test_daily_report_layout import render
    from test_paper_approval import approval_case
    from test_paper_entry import DAY, private_input

    service, reader, _ = approval_case(tmp_path)
    projection, _, verification = service.latest_report(DAY)
    original = render(tmp_path, projection, "csp-reader").encode()
    assert b"form-action 'none'" in original
    reader.write_bytes(original)
    private_input(
        service.evidence / DAY / verification["revision"],
        "report-verification.json",
        verification | {"report_sha256": sha256(original).hexdigest()},
    )
    target = f"/reports/{DAY}"
    with running_server(service) as request:
        auth = grant_cookie(request, service, target)
        status, headers, raw = request("GET", target, headers=auth)
    assert status == 200
    assert reader.read_bytes() == original
    assert raw == original
    assert b"form-action 'none'" in raw
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert "nonce" not in headers["Content-Security-Policy"]


def test_reconciled_reader_card_uses_one_order_for_both_observation_paths(tmp_path):
    from copy import deepcopy

    from test_interactive_notify import CardHTTP, decision_buttons, make_notifier
    from test_paper_approval import approval_case
    from test_paper_entry import DAY, save_bridge_fixture

    service, reader, _ = approval_case(tmp_path)
    projection, selection, info = service.latest_report(DAY)
    group = projection["long"][0]
    group["searchable"] = [deepcopy(group["direct"][0])]
    observations = selection["daily_bridge"]["observations"]
    observations.append(
        deepcopy(observations[0])
        | {
            "projection_path": "/long/0/searchable/0",
            "section": "趋势动物里面能够查到",
        }
    )
    save_bridge_fixture(
        service.evidence / DAY / info["revision"], projection, selection
    )
    original = verified_reader(service, reader)
    inspection = service.inspect_report(DAY)
    [item] = inspection["items"]
    assert item["state"] == "actionable"
    assert set(item["observation_paths"]) == {
        "/long/0/direct/0",
        "/long/0/searchable/0",
    }

    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    assert notifier.notify_if_needed(inspection, now=service.clock()) == "om_1"
    import json

    approve, deny = decision_buttons(json.loads(http.messages[0]["content"]))
    assert approve["value"]["item_id"] == deny["value"]["item_id"] == item["item_id"]
    assert reader.read_bytes() == original


@pytest.mark.parametrize("failure", [OSError, IncompleteRead])
def test_feishu_decision_updates_card_and_keeps_receipt_on_patch_failure(
    tmp_path, failure
):
    import json

    from test_interactive_notify import CardHTTP, decision_buttons, make_notifier
    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_exec import binance_writes, fill_orders
    from test_paper_entry import DAY

    class UnavailablePatch(CardHTTP):
        fail = False

        def request(self, url, body, headers, timeout, *, method="POST"):
            if method == "PATCH" and self.fail:
                raise failure(b"fixture unavailable")
            return super().request(url, body, headers, timeout, method=method)

    service, _, broker = approval_case(
        tmp_path,
        prepare=lambda http: fill_orders(http, {"BTCUSDT": (62101, "0.0022", "198")}),
    )
    http = UnavailablePatch()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    inspection = service.inspect_report(DAY)
    assert notifier.notify_if_needed(inspection, now=service.clock()) == "om_1"
    [item] = inspection["items"]
    from dataclasses import replace

    from test_feishu_ws import action_frame

    from trend_v3.feishu_ws import FeishuCardActionHandler

    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    payload = request_for(item, inspection)
    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(payload), lambda _: None)
        assert handler.wait_idle()
        [(message_id, card)] = http.patches
        assert message_id == "om_1" and not decision_buttons(card)
        body = json.dumps(card, ensure_ascii=False)
        assert "全部成交" in body and "无触发开仓或平仓/止盈信号" not in body
        http.fail = True
        handler.handle(action_frame(payload), lambda _: None)
        assert handler.wait_idle()
    receipt = service.inspect_report(DAY)["items"][0]
    assert receipt["order_id"] == "62101" and receipt["state"] == "filled"
    assert sum(path == "/fapi/v1/order" for path, _ in binance_writes(broker)) == 1


def test_supervisor_notifies_filled_us_order_on_previous_taipei_report_day(tmp_path):
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    from test_interactive_notify import CardHTTP, make_notifier
    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_exec import FilledOpenD
    from test_paper_entry import DAY, OPEN

    from trend_v3.interactive_web import Supervisor, report_days

    clock = SimpleNamespace(now=OPEN - timedelta(minutes=10))
    sdk = FilledOpenD()
    service, _, _ = approval_case(
        tmp_path, stock=True, sdk=sdk, cutoff=clock.now, clock=lambda: clock.now,
    )
    http = CardHTTP()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=service.inspect_report,
    )
    plan = service.inspect_report(DAY)
    assert notifier.notify_if_needed(plan, now=clock.now) == "om_1"
    next_day = (datetime.fromisoformat(DAY) + timedelta(days=1)).date()
    clock.now = datetime.fromisoformat(f"{next_day}T00:30+08:00")
    assert DAY not in report_days(service, clock.now)
    plan = service.inspect_report(DAY)
    [stock] = [item for item in plan["items"] if item["code"] == "US.ABC"]
    assert service.decide(**request_for(stock, plan))["item"]["state"] == "filled"
    for _ in range(2):
        supervisor = Supervisor(service, startup_pin="fixture", notifier=notifier)
        supervisor.maintenance_wake.wait = lambda _: supervisor.stop()
        supervisor._maintain()
    _, sent, filled = http.messages
    assert "已发送委托" in sent["content"] and "US.ABC" in sent["content"]
    assert "已成交" in filled["content"] and "US.ABC" in filled["content"]
    assert len(sdk.writes) == 1


def test_supervisor_patches_active_order_when_broker_reconciles_fill(tmp_path):
    import json
    from queue import Queue
    from threading import Thread

    from test_interactive_notify import CardHTTP, make_notifier
    from test_paper_approval import approval_case, request_for
    from test_paper_binance import order_receipt
    from test_paper_crypto_exec import binance_writes
    from test_paper_entry import DAY, RELEASE

    from trend_v3.interactive_web import Supervisor

    receipts = {}

    def prepare(broker):
        def submit(params):
            token = params["newClientOrderId"]
            receipts[token] = order_receipt(
                symbol="BTCUSDT",
                orderId=62101,
                clientOrderId=token,
                status="NEW",
                origQty=params["quantity"],
                executedQty="0",
                cumQuote="0",
                avgPrice="0",
            )
            return receipts[token]

        broker.responses["POST", "/fapi/v1/order"] = submit
        broker.responses["GET", "/fapi/v1/order"] = lambda params: receipts[
            params["origClientOrderId"]
        ]

    patches = Queue()

    class ObservedCardHTTP(CardHTTP):
        def request(self, url, body, headers, timeout, *, method="POST"):
            response = super().request(url, body, headers, timeout, method=method)
            if method == "PATCH":
                patches.put(self.patches[-1])
            return response

    service, _, broker = approval_case(tmp_path, prepare=prepare)
    pin_file = tmp_path / ".config/trend-animals/daily_release.py"
    pin_file.write_text(f"PIN = {RELEASE!r}\n")
    http = ObservedCardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    inspection = service.inspect_report(DAY)
    assert notifier.notify_if_needed(inspection, now=service.clock()) == "om_1"
    [item] = inspection["items"]
    active = service.decide(**request_for(item, inspection))["item"]
    assert active["state"] == "active" and active["order_id"] == "62101"
    [token] = receipts
    receipts[token] |= {
        "status": "FILLED",
        "executedQty": "0.0022",
        "cumQuote": "198",
        "avgPrice": "90000",
    }

    supervisor = Supervisor(service, startup_pin=RELEASE, notifier=notifier)
    thread = Thread(target=supervisor.run, daemon=True)
    thread.start()
    try:
        message_id, card = patches.get(timeout=5)
        assert message_id == "om_1"
        receipt = json.dumps(card, ensure_ascii=False)
        assert (
            "全部成交" in receipt and "成交均价 90000" in receipt and "62101" in receipt
        )
        assert sum(path == "/fapi/v1/order" for path, _ in binance_writes(broker)) == 1
    finally:
        supervisor.stop()
        thread.join(timeout=5)
    assert not thread.is_alive()
