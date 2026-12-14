"""Private HTTP and in-card behavior through the real localhost server."""

from http.client import IncompleteRead

import pytest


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


def test_http_auth_requires_valid_grant_or_tailscale_login_and_blocks_cross_site_post(
    tmp_path,
):
    from dataclasses import replace
    from datetime import timedelta
    from urllib.parse import urlencode

    from test_paper_approval import approval_case
    from test_paper_crypto_plan import DAY, NOW

    service, _, _ = approval_case(tmp_path)
    service.config = replace(
        service.config,
        external_base_url="https://report.example.invalid",
        trust_tailscale_serve_headers=True,
        allowed_tailscale_users=("operator@example.invalid",),
    )
    report = f"/reports/{DAY}"
    state = f"/api/reports/{DAY}/state"
    with running_server(service) as request:
        assert request("GET", report)[0] == 403
        assert request("GET", report + "?grant=forged")[0] == 403
        assert (
            request(
                "GET",
                state,
                headers={"Tailscale-User-Login": "someone@example.invalid"},
            )[0]
            == 403
        )
        status, _, _ = request(
            "GET",
            state,
            headers={"Tailscale-User-Login": "Operator@Example.Invalid"},
        )
        assert status == 200
        grant = service.signer.sign_grant(
            report_date=DAY,
            issued_at=NOW,
            expires_at=NOW + timedelta(hours=1),
        )
        status, headers, _ = request("GET", report + "?" + urlencode({"grant": grant}))
        assert (status, headers["Location"]) == (303, report)
        cookie = headers["Set-Cookie"]
        assert all(
            value in cookie
            for value in ("trend_v3_grant=", "HttpOnly", "SameSite=Lax", "Secure")
        )
        auth = {"Cookie": cookie.split(";", 1)[0]}
        assert request("GET", state, headers=auth)[0] == 200
        route = "/api/approvals/decide"
        for extra in (
            {"Content-Type": "text/plain"},
            {"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"},
            {
                "Content-Type": "application/json",
                "Origin": "https://other.example.invalid",
            },
        ):
            status, headers, _ = request("POST", route, b"{}", auth | extra)
            assert status in {403, 415}
            assert not any(key.lower().startswith("access-control-") for key in headers)
        assert (
            request(
                "POST",
                route,
                b" " * 16385,
                auth | {"Content-Type": "application/json"},
            )[0]
            == 413
        )


def running_server(service, *, notifier=None):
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
        options = {} if notifier is None else {"notifier": notifier}
        with build_server(service, port=0, **options) as server:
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


def grant_cookie(request, service, report):
    from datetime import timedelta

    from test_paper_entry import DAY

    now = service.clock()
    grant = service.signer.sign_grant(
        report_date=DAY, issued_at=now, expires_at=now + timedelta(hours=1)
    )
    status, headers, _ = request("GET", f"{report}?grant={grant}")
    assert status == 303
    return {"Cookie": headers["Set-Cookie"].split(";", 1)[0]}


def test_get_report_embeds_controls_inside_entry_positive_and_v1_cards_without_top_banner_or_disk_mutation(  # noqa: E501
    tmp_path,
):
    import re

    from test_paper_approval import approval_case
    from test_paper_entry import DAY

    service, reader, _ = approval_case(tmp_path, eth=True)
    original = verified_reader(service, reader)
    target = f"/reports/{DAY}"
    with running_server(service) as request:
        auth = grant_cookie(request, service, target)
        status, headers, raw = request("GET", target, headers=auth)
    assert status == 200
    rendered = raw.decode()
    assert reader.read_bytes() == original
    positive = re.search(r'<div class="entry-positive">.*?</ul>', rendered, re.S)[0]
    watch = re.search(r'<details class="entry-watch">.*?</details>', rendered, re.S)[0]
    v1 = re.search(r'<section id="short">.*?</section>', rendered, re.S)[0]
    surfaces = [
        re.search(r"<article[^>]*>.*?interactive-order-box.*?</article>", card, re.S)
        for card in (positive, v1)
    ]
    assert all(surface is not None for surface in surfaces), surfaces
    for card, surface in zip((positive, v1), surfaces, strict=True):
        assert re.search(
            r'<li class="asset reader-card">.*?interactive-order-box.*?</li>',
            card,
            re.S,
        )
        assert "【同意】" in surface[0] and "【拒绝】" in surface[0]
    assert rendered.count('<details class="class-row" open>') == 2
    assert "interactive-order-box" not in watch
    assert (
        "interactive-order-box"
        not in rendered.split('<main id="report"')[0].split("<body>")[1]
    )
    assert rendered.count('class="interactive-order-box"') == 2
    nonce = re.search(r'<script nonce="([^"]+)">', rendered)[1]
    assert f"'nonce-{nonce}'" in headers["Content-Security-Policy"]
    assert "fetch(" in rendered


def test_post_decide_returns_live_receipt_and_updates_subsequent_get_in_place(tmp_path):
    import json

    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_exec import binance_writes, fill_orders
    from test_paper_entry import DAY

    def fills(http):
        fill_orders(http, {"BTCUSDT": (62101, "0.0022", "198")})

    service, _, http = approval_case(tmp_path, prepare=fills)
    report = f"/reports/{DAY}"
    state = f"/api/reports/{DAY}/state"
    with running_server(service) as request:
        auth = grant_cookie(request, service, report)
        status, _, raw = request("GET", state, headers=auth)
        assert status == 200
        inspection = json.loads(raw)
        [item] = inspection["items"]
        payload = json.dumps(request_for(item, inspection)).encode()
        route = "/api/approvals/decide"
        headers = auth | {
            "Content-Type": "application/json",
            "Sec-Fetch-Site": "same-origin",
        }
        status, _, raw = request("POST", route, payload, headers)
        assert status == 200
        result = json.loads(raw)
        assert result["item"]["order_id"] == "62101"
        assert 'class="interactive-order-box"' in result["box_html"]
        assert "全部成交" in result["box_html"]
        assert "data-action=" not in result["box_html"]
        status, _, raw = request("GET", state, headers=auth)
        assert status == 200
        [current] = json.loads(raw)["items"]
        assert current == result["item"]
        assert request("POST", route, payload, headers)[0] == 200
    assert sum(path == "/fapi/v1/order" for path, _ in binance_writes(http)) == 1


def test_supervisor_dispatches_preopen_order_at_open_and_drains_on_pin_change(tmp_path):
    import json
    from datetime import datetime, timedelta
    from threading import Event, Thread
    from types import SimpleNamespace

    from test_interactive_notify import CardHTTP, make_notifier
    from test_paper_approval import approval_case, request_for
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
        service.decide(**request_for(item, inspection))["item"]["state"]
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


def test_served_verified_reader_csp_allows_nonce_and_same_origin_fetch(tmp_path):
    import re
    from hashlib import sha256
    from html import unescape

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
    document = raw.decode()
    nonce = re.search(r'<script nonce="([^"]+)">', document)[1]
    metas = re.findall(
        r'<meta http-equiv="Content-Security-Policy" content="([^"]+)"\s*/?>',
        document,
        re.I,
    )
    assert metas
    for policy in [headers["Content-Security-Policy"], *map(unescape, metas)]:
        assert f"script-src 'nonce-{nonce}'" in policy
        assert "connect-src 'self'" in policy
        assert "form-action 'none'" not in policy
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert all("frame-ancestors" not in policy for policy in metas)


def test_actionable_equity_and_crypto_cards_disclose_submit_timing(tmp_path):
    import re
    from datetime import datetime

    from test_paper_approval import approval_case
    from test_paper_entry import DAY

    cutoff = datetime.fromisoformat(f"{DAY}T09:29:00-05:00")
    service, reader, _ = approval_case(tmp_path, eth=True, stock=True, cutoff=cutoff)
    verified_reader(service, reader, equity=True)
    target = f"/reports/{DAY}"
    with running_server(service) as request:
        auth = grant_cookie(request, service, target)
        status, _, raw = request("GET", target, headers=auth)
    assert status == 200
    cards = re.findall(r"<article[^>]*>.*?</article>", raw.decode(), re.S)
    for code, disclosure in (
        (
            "ABC",
            "开盘前点【同意】入盘前队列待开盘自动报单；"
            "开盘后在同一交易日窗口内点【同意】将即时复核并提交模拟市价单。",
        ),
        (
            "BTC-USD",
            "7×24 窗口内点【同意】将即时核验 1x 杠杆并提交 "
            "U 本位模拟市价单；窗口截止后确认失效。",
        ),
    ):
        [card] = [
            card
            for card in cards
            if f'class="reader-name">{code} ' in card
            and 'data-action="approve"' in card
        ]
        note = f'<p class="interactive-timing-note">{disclosure}</p>'
        assert note in card
        assert card.index(note) < card.index('data-action="approve"')


def test_reconciled_reader_card_uses_one_order_for_both_observation_paths(tmp_path):
    import re
    from copy import deepcopy

    from test_paper_approval import approval_case
    from test_paper_entry import DAY, save_bridge_fixture

    from trend_v3.interactive_web import augment_report_html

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

    def positive(state):
        document = augment_report_html(original, state, nonce="test-nonce").decode()
        return re.search(r'<div class="entry-positive">.*?</ul>', document, re.S)[0]

    rendered = positive(inspection)
    assert rendered.count('class="interactive-order-box"') == 1
    assert (
        rendered.count('data-action="approve"')
        == rendered.count('data-action="deny"')
        == 1
    )
    same_order = [
        item | {"observation_paths": [path]} for path in item["observation_paths"]
    ]
    assert 'data-action="approve"' in positive(inspection | {"items": same_order})
    conflicting = [same_order[0], same_order[1] | {"item_id": "different-order"}]
    assert 'data-action="approve"' not in positive(inspection | {"items": conflicting})


@pytest.mark.parametrize("failure", [OSError, IncompleteRead])
def test_web_decision_patches_feishu_and_keeps_receipt_on_patch_failure(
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
    with running_server(service, notifier=notifier) as request:
        headers = grant_cookie(request, service, f"/reports/{DAY}") | {
            "Content-Type": "application/json",
        }
        route = "/api/approvals/decide"
        payload = json.dumps(request_for(item, inspection))
        status, _, raw = request("POST", route, payload, headers)
        assert status == 200 and json.loads(raw)["item"]["order_id"] == "62101"
        [(message_id, card)] = http.patches
        assert message_id == "om_1" and not decision_buttons(card)
        body = json.dumps(card, ensure_ascii=False)
        assert "全部成交" in body and "无触发开仓或平仓/止盈信号" not in body
        http.fail = True
        status, _, raw = request("POST", route, payload, headers)
        assert status == 200 and json.loads(raw)["idempotent"] is True
    assert sum(path == "/fapi/v1/order" for path, _ in binance_writes(broker)) == 1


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
