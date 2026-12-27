import json
from datetime import timedelta
from queue import Queue
from threading import Event, Thread

from test_interactive_notify import CardHTTP, decision_buttons, make_notifier
from test_kelly_binance import (
    NOW,
    ReceiptTransport,
    btc_observation,
    exit_at_price,
    new_ledger,
    open_btc,
    sql,
)
from test_paper_approval import request_for
from test_paper_crypto_exec import binance_writes
from test_paper_crypto_exit import (
    fill_reduction,
    next_day_tab,
    prepare_exits,
    publish_fixture,
)
from test_paper_entry import RELEASE

from trend_v3.interactive_web import Supervisor
from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
from trend_v3.paper_binance import BinanceDemoBroker, binance_route
from trend_v3.paper_broker import CompositePaperBroker
from trend_v3.paper_store import transaction


def test_sync_uses_opening_revision_and_retries_a_flat_round_with_missing_costs(
    tmp_path, monkeypatch, capsys,
):
    from trend_v3.kelly_sync import sync_once

    start = NOW.replace(microsecond=120000)
    opened, order = open_btc(tmp_path, monkeypatch, capsys, now=start,
                            order_id=62121, quantity="0.002", short=True)
    opened_at = opened.clock.at
    ledger = new_ledger(opened, capsys)
    config = ApprovalConfig(tmp_path, release_pin="e" * 40)
    opened.clock.at += timedelta(minutes=2)
    opening_day = opened.clock.at.date().isoformat()
    newer = prepare_exits(opened.root, opened.clock.at, "v03", [])
    publish_fixture(tmp_path, newer)
    fills = [(order, opened_at, "0.05")]
    broker = ReceiptTransport(fills)
    broker.install(monkeypatch, clock=opened.clock)

    def sync():
        return sync_once(config, opened.database, opened.clock.at)

    def rounds():
        return sql(ledger, "SELECT report_ref, closed_at, net_pnl FROM rounds")

    assert sync() == (True, False)
    [(report_ref, closed, pnl)] = rounds()
    assert report_ref.startswith(f"{opening_day}/v02/")
    assert (closed, pnl) == (None, None)
    inbox = ledger.parent / "receipts-inbox" / f"{opening_day}-v02"
    assert inbox.stat().st_mode & 0o777 == 0o700
    count = len(broker.calls)
    assert sync() == (False, False)
    assert len(broker.calls) == count

    opened.clock.at += timedelta(days=1)
    session = next_day_tab(tmp_path, opened, monkeypatch)
    exit_order, _ = exit_at_price(
        tmp_path, opened, monkeypatch, capsys, "v01",
        btc_observation(opened, short=True) | {"labels": ["左侧结束"]},
        order_id=62122, remaining="0", price="45000", session=session,
    )
    broker = ReceiptTransport(fills + [(exit_order, opened.clock.at, "0.045")])
    broker.install(monkeypatch, clock=opened.clock)
    assert sync() == (True, True)
    [(same_ref, closed, pnl)] = rounds()
    assert same_ref == report_ref and closed is not None and pnl is None

    opened.clock.at += timedelta(minutes=10)
    broker.confirm_commissions()
    assert sync() == (True, False)
    assert rounds() == [(report_ref, closed, "9.905")]
    count = len(broker.calls)
    assert sync() == (False, False)
    assert len(broker.calls) == count


def test_sync_continues_after_an_earlier_opening_report_is_missing(
    tmp_path, monkeypatch, capsys, caplog,
):
    from trend_v3.kelly_sync import sync_once

    opened, order = open_btc(
        tmp_path, monkeypatch, capsys, now=NOW.replace(microsecond=120000),
        order_id=62141, quantity="0.002",
    )
    ledger = new_ledger(opened, capsys)
    broker = ReceiptTransport([(order, opened.clock.at, "0.05")])
    broker.install(monkeypatch, clock=opened.clock)
    previous = (opened.clock.at.date() - timedelta(days=1)).isoformat()
    with transaction(opened.database) as db:
        [opening] = db.execute("SELECT * FROM plans")
        missing = json.loads(opening["body"]) | {"id": "unavailable", "date": previous}
        db.execute("INSERT INTO plans VALUES (?, ?, ?, ?)", (
            missing["id"], previous, json.dumps(missing), opening["created"],
        ))
        db.execute("""INSERT INTO attempts (
            rowid, token, economic_key, plan, item, quantity, number, state, order_id,
            filled
        ) SELECT -1, 'fixture-earlier', 'earlier', 'unavailable', item, quantity, 1,
                 'filled', '62140', filled FROM attempts WHERE state = 'filled'""")

    assert sync_once(ApprovalConfig(tmp_path), opened.database, opened.clock.at) == (
        True, True,
    )
    assert sql(ledger, "SELECT instrument_key, source_group FROM rounds") == [
        ("CC.BTCUSDT", "BTC"),
    ]
    [warning] = [record.message for record in caplog.records
                 if record.name == "trend_v3.kelly_sync"]
    assert warning.endswith("(FileNotFoundError)") and str(tmp_path) not in warning


def test_kelly_refresh_enqueues_both_existing_report_days_after_1600(tmp_path):
    config = ApprovalConfig(tmp_path)
    at = NOW.replace(hour=16)
    service = ApprovalService(config, ActionSigner(b"t" * 32), clock=lambda: at)
    today = at.date()
    tomorrow = today + timedelta(days=1)
    for report_day in (today, tomorrow):
        (service.evidence / report_day.isoformat()).mkdir(parents=True)
    supervisor = Supervisor(service, startup_pin=RELEASE)
    supervisor._kelly_report_update()
    assert supervisor.report_updates.get_nowait() == tomorrow.isoformat()
    assert supervisor.report_updates.get_nowait() == today.isoformat()
    assert supervisor.report_updates.empty() and supervisor.maintenance_wake.is_set()


def test_supervisor_sends_and_reconciles_an_exit_card_while_kelly_http_waits(
    tmp_path, monkeypatch, capsys,
):
    start = NOW.replace(microsecond=120000)
    opened, opening = open_btc(tmp_path, monkeypatch, capsys, now=start,
                               order_id=62131, quantity="0.002", short=True)
    ledger = new_ledger(opened, capsys)
    entered, release_response = Event(), Event()
    broker = ReceiptTransport([(opening, opened.clock.at, "0.05")])
    server_time = broker.responses["GET", "/fapi/v1/time"]

    def blocked_time(_params):
        entered.set()
        assert release_response.wait(5), "Kelly test response was never released"
        return server_time

    broker.responses["GET", "/fapi/v1/time"] = blocked_time
    broker.install(monkeypatch, clock=opened.clock)
    opened.clock.at += timedelta(days=1)
    next_day_tab(tmp_path, opened, monkeypatch)
    opened.clock.at += timedelta(seconds=5)
    date = opened.clock.at.date().isoformat()
    evidence = prepare_exits(opened.root, opened.clock.at, "v01", [
        btc_observation(opened, short=True) | {"labels": ["左侧结束"]},
    ])
    publish_fixture(tmp_path, evidence)
    config = ApprovalConfig(tmp_path, release_pin=RELEASE)

    def clock():
        return opened.clock.at

    def execution_broker():
        credentials = tmp_path / ".config/trend-v3/paper-entry/binance-demo.json"
        broker = BinanceDemoBroker(credentials, transport=opened.http, clock=clock)
        return CompositePaperBroker([binance_route(broker)])

    service = ApprovalService(
        config, ActionSigner(b"test-approval-key" * 2), clock=clock,
        broker_factory=execution_broker,
    )
    cards, patches = Queue(), Queue()

    class ObservedFeishu(CardHTTP):
        def post(self, url, body, headers, timeout):
            receipt = super().post(url, body, headers, timeout)
            if "content" in body:
                card = json.loads(body["content"])
                if decision_buttons(card):
                    cards.put(card)
            return receipt

        def request(self, url, body, headers, timeout, *, method="POST"):
            receipt = super().request(url, body, headers, timeout, method=method)
            if method == "PATCH" and "全部成交" in body["content"]:
                patches.put(body["content"])
            return receipt

    feishu = ObservedFeishu()
    notifier = make_notifier(tmp_path, feishu, request_json=feishu.request)
    preflight = service.inspect_report(date)
    assert [(item["state"], item.get("reason")) for item in preflight["items"]] == [
        ("actionable", None),
    ]
    supervisor = Supervisor(service, startup_pin=RELEASE, notifier=notifier)
    maintenance = Thread(target=supervisor._maintain, daemon=True)
    maintenance.start()
    try:
        assert entered.wait(5), "Kelly did not start its read request"
        worker = supervisor.kelly_sync.worker
        assert "平空" in json.dumps(cards.get(timeout=5), ensure_ascii=False)
        assert not release_response.is_set()
        assert sql(ledger, "SELECT COUNT(*) FROM rounds") == [(0,)]

        fill_reduction(opened.http, order_id=62132, remaining="-0.002",
                       status="NEW", filled="0")
        inspection = service.inspect_report(date)
        [item] = inspection["items"]
        active = service.decide(**request_for(item, inspection))["item"]
        assert active["state"] == "active" and active["order_id"] == "62132"
        [order] = [
            params for path, params in binance_writes(opened.http)
            if path == "/fapi/v1/order" and params.get("reduceOnly") == "true"
        ]
        token = order["newClientOrderId"]
        receipt = opened.http.responses["GET", "/fapi/v1/order"](
            {"origClientOrderId": token},
        )
        receipt.update(status="FILLED", executedQty="0.002",
                       cumQuote="100", avgPrice="50000")
        supervisor.maintenance_wake.set()
        assert "62132" in patches.get(timeout=5)
        assert not release_response.is_set()
        assert service.inspect_report(date)["items"][0]["state"] == "filled"
        assert supervisor.kelly_sync.worker is worker and worker.is_alive()
    finally:
        supervisor.stop()
        maintenance.join(5)
        release_response.set()
        if supervisor.kelly_sync.worker is not None:
            supervisor.kelly_sync.worker.join(5)
    assert not maintenance.is_alive()
    assert not worker.is_alive()
    assert supervisor.report_updates.get_nowait() == date
