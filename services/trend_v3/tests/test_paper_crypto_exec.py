"""Offline execution contracts for Trend V3 Binance Demo entries."""

import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from multiprocessing import get_context
from pathlib import Path
from threading import Event, get_ident
from types import SimpleNamespace

import pytest
from test_paper_binance import order_receipt
from test_paper_broker import FakeReader, fake_routes
from test_paper_crypto_plan import (
    DAY,
    NATIVE_SESSION,
    NOW,
    composite,
    crypto_bridge,
    demo_http,
    demo_settings,
    filled_futu_position,
    frozen_position,
    market_rules,
    offline_demo_transport,
    produced_bridge,
    saturday_btc_facts,
)
from test_paper_entry import (
    RELEASE,
    PlanningOpenD,
    approval,
    exercise_paper_fixture,
    offline_reply,
    paper_settings,
    private_input,
    run_daily_plan,
    session,
    show_plan,
    tab_record,
)
from test_paper_entry import (
    report as paper_report_fixture,
)

from trend_v3 import paper_binance, paper_cli
from trend_v3.paper_authority import scheduled_scope
from trend_v3.paper_broker import CompositePaperBroker
from trend_v3.paper_entry import PaperEntry, late_deadline
from trend_v3.paper_facts import late_execution_terms
from trend_v3.paper_futu import BrokerUnavailable
from trend_v3.paper_public import render_holdings
from trend_v3.paper_report import (
    DECOUPLED_PRESENTATION,
    refresh_report,
    verified_display,
)
from trend_v3.paper_store import transaction


@pytest.mark.parametrize(
    "finish",
    ["withdraw", "opening", "expire", "expire-during-setup", "revision", "restart"],
)
def test_feishu_service_defers_crypto_without_blocking_withdraw_and_preserves_one_time_late_auth(  # noqa: E501
    tmp_path, monkeypatch, finish,
):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace

    from test_feishu_ws import ack_toast, action_frame
    from test_interactive_notify import CardHTTP, decision_buttons, make_notifier
    from test_paper_approval import approval_case
    from test_paper_crypto_exit import prepare_exits, publish_fixture

    from trend_v3 import paper_cli
    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.interactive_web import Supervisor
    from trend_v3.paper_approval import ApprovalService
    from trend_v3.paper_store import readonly_store

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(seconds=30))
    sdk = FilledOpenD()
    service, _, broker = approval_case(tmp_path, stock=True, sdk=sdk, cutoff=clock.now,
                                       clock=lambda: clock.now)
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    fill_orders(broker, {"BTCUSDT": (62101, "0.0022", "198")})
    patch_started, release_patch, withdrawn = Event(), Event(), Event()

    class SlowPatch(CardHTTP):
        hold = False

        def request(self, url, body, headers, timeout, *, method="POST"):
            if method == "PATCH" and self.hold:
                patch_started.set()
                assert release_patch.wait(15), "blocked PATCH watchdog"
            return super().request(url, body, headers, timeout, method=method)

    http = SlowPatch()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    supervisor = Supervisor(service, startup_pin="test", notifier=notifier)
    supervisor.maintenance_wake.wait = lambda _: supervisor.stop()
    adoption = PaperEntry.adopt_late_authorization
    adopted = []

    def adopt(entry, token):
        adopted.append((entry, token))
        return adoption(entry, token)

    monkeypatch.setattr(PaperEntry, "adopt_late_authorization", adopt)
    decide = service.decide
    crypto_results = []

    def observe(**request):
        result = decide(**request)
        if request["action"] == "withdraw":
            assert result["item"]["state"] == "withdrawn"
            withdrawn.set()
        elif result["item"]["code"] == "CC.BTCUSDT":
            crypto_results.append(result)
        return result

    monkeypatch.setattr(service, "decide", observe)
    inspection = service.inspect_report(DAY)
    assert notifier.notify_if_needed(inspection, now=clock.now) == "om_1"

    def action(card, code, verb):
        item = next(item for item in service.inspect_report(DAY)["items"]
                    if item["code"] == code)
        [button] = [button for button in decision_buttons(card)
                    if (button["value"]["item_id"], button["value"]["action"])
                    == (item["item_id"], verb)]
        return button["value"]

    responses = []
    with (
        FeishuCardActionHandler(service, notifier) as handler,
        ThreadPoolExecutor() as pool,
    ):
        initial = json.loads(http.messages[0]["content"])
        stock = action(initial, "US.ABC", "approve")
        handler.handle(action_frame(stock), responses.append)
        assert handler.wait_idle()
        _, current = http.patches[-1]
        crypto = action(current, "CC.BTCUSDT", "approve")
        deny_crypto = action(current, "CC.BTCUSDT", "deny")
        withdraw = action(current, "US.ABC", "withdraw")
        clock.now = opens - timedelta(seconds=20)
        http.hold = True
        try:
            handler.handle(action_frame(crypto), responses.append)
            assert ack_toast(responses[-1])["type"] == "info"
            assert handler.wait_idle(timeout=1)
            assert crypto_results[-1]["deferred_late"] is True
            assert binance_writes(broker) == []
            if finish == "withdraw":
                maintenance = pool.submit(supervisor._maintain)
                assert patch_started.wait(5)
                clock.now = opens - timedelta(seconds=10)
                handler.handle(action_frame(crypto), responses.append)
                assert ack_toast(responses[-1])["type"] == "info"
                handler.handle(action_frame(deny_crypto), responses.append)
                assert ack_toast(responses[-1])["type"] == "info"
                handler.handle(action_frame(withdraw), responses.append)
                assert ack_toast(responses[-1])["type"] == "info"
                assert withdrawn.wait(5)
                duplicate, denied = crypto_results[-2:]
                assert duplicate["status"] == "ok"
                assert denied["status"] == "already_decided"
                assert all(
                    result["idempotent"] and result["deferred_late"]
                    for result in (duplicate, denied)
                )
                assert sdk.writes == [] and binance_writes(broker) == []
        finally:
            release_patch.set()
        if finish == "withdraw":
            maintenance.result(timeout=5)
        assert handler.wait_idle()

    [pending] = service._late_for_day(DAY)
    if finish == "opening":
        assert supervisor._dispatch(clock.now) == opens
        assert binance_writes(broker) == []
        reserved, release_opening = Event(), Event()
        send = PaperEntry.send

        def await_receipt(entry, plan_id, line, *args, **kwargs):
            if line["code"] == "US.ABC":
                reserved.set()
                assert release_opening.wait(10), "opening receipt watchdog"
            return send(entry, plan_id, line, *args, **kwargs)

        monkeypatch.setattr(PaperEntry, "send", await_receipt)
        clock.now = opens
        with ThreadPoolExecutor(max_workers=1) as dispatch:
            future = dispatch.submit(supervisor._dispatch, clock.now)
            try:
                assert reserved.wait(5)
                clock.now = opens + timedelta(seconds=3)
                assert service.next_deferred_late_wake(DAY, now=clock.now) == (
                    opens + timedelta(seconds=30)
                )
                assert binance_writes(broker) == [] and sdk.writes == []
            finally:
                release_opening.set()
            future.result(timeout=5)
    elif finish == "expire":
        clock.now += timedelta(seconds=120)
    elif finish == "expire-during-setup":
        clock.now = pending.deadline - timedelta(microseconds=1)
        connect = service.broker_factory

        def slow_connect():
            assert clock.now < pending.deadline
            clock.now = pending.deadline
            return connect()

        monkeypatch.setattr(service, "broker_factory", slow_connect)
    elif finish == "revision":
        clock.now += timedelta(seconds=1)
        publish_fixture(tmp_path, prepare_exits(
            service.config.data_root, clock.now, "v03", [],
        ))
    elif finish == "restart":
        restarted = ApprovalService(service.config, service.signer,
                                    broker_factory=service.broker_factory,
                                    clock=service.clock)
        supervisor = Supervisor(restarted, startup_pin="test", notifier=notifier)

    if finish == "expire":
        guard_wake = service._late_wake(
            pending, opens, opens + timedelta(seconds=3),
        )
    service.take_card_syncs()
    supervisor._dispatch(clock.now)
    supervisor._dispatch(clock.now)
    if finish == "opening":
        [order] = sdk.writes
        assert order["code"] == "US.ABC"
    else:
        assert sdk.writes == []
    if finish in {"expire", "expire-during-setup", "revision", "restart"}:
        assert binance_writes(broker) == []
        if finish == "expire-during-setup":
            assert clock.now == pending.deadline
            [(entry, token)] = adopted
            assert not adoption(entry, token)
        else:
            assert adopted == []
        if finish == "revision":
            assert pending.authorization.consumed is True
            with readonly_store(service.database) as db:
                assert db.execute(
                    "SELECT 1 FROM decisions WHERE item=?", (pending.item_id,),
                ).fetchall() == []
        if finish in {"expire", "expire-during-setup"}:
            assert pending.authorization.consumed is True
            if finish == "expire":
                assert guard_wake == opens + timedelta(seconds=30)
            with readonly_store(service.database) as db:
                assert db.execute(
                    "SELECT state, reason FROM decisions WHERE plan=? AND item=?",
                    (pending.plan_id, pending.item_id),
                ).fetchall() == [("skipped", "late_dispatch_deadline")]
            monkeypatch.setattr(Path, "home", classmethod(lambda _: tmp_path))
            monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.now)
            receipt = next(item for item in paper_cli.read_cli_status(DAY)["results"]
                           if item["code"] == "CC.BTCUSDT")
            assert (receipt["state"], receipt["reason"]) == (
                "skipped", "late_dispatch_deadline",
            )
            inspection = service.inspect_report(DAY)
            [crypto] = [item for item in inspection["items"]
                        if item["item_id"] == pending.item_id]
            assert crypto["reason"] == "late_dispatch_deadline"
            supervisor._flush_dispatch_updates()
            assert http.patches[-1][0] == "om_1"
            assert crypto["reason_text"] in json.dumps(
                http.patches[-1][1], ensure_ascii=False,
            )
        return
    assert [path for path, _ in binance_writes(broker)] == [
        "/fapi/v1/leverage", "/fapi/v1/order",
    ]
    [(entry, token)] = adopted
    assert not adoption(entry, token)
    assert not entry.late_authorizations


def binance_writes(http):
    return [
        (path, params) for method, path, params, _ in http.calls if method == "POST"
    ]


def demo_execution_http(*, eth=False):
    http = demo_http()
    [btc] = http.responses["GET", "/fapi/v2/positionRisk"]
    risks = {"BTCUSDT": btc | {"leverage": "20", "markPrice": "90000"}}
    if eth:
        risks["ETHUSDT"] = btc | {
            "symbol": "ETHUSDT",
            "leverage": "20",
            "markPrice": "3000",
        }
    http.responses["GET", "/fapi/v2/positionRisk"] = lambda params: [
        risks[params["symbol"]]
    ]

    def set_leverage(params):
        symbol = params["symbol"]
        risks[symbol]["leverage"] = params["leverage"]
        return {"symbol": symbol, "leverage": int(params["leverage"])}

    http.responses["POST", "/fapi/v1/leverage"] = set_leverage
    return http


def configure_tab(home, fixture, http, monkeypatch, capsys, *, sdk=None, now=NOW):
    root, live, *_ = fixture
    private_input(
        home / ".config/trend-v3/paper-entry",
        "settings.json",
        paper_settings() | {"binance": demo_settings(home)},
    )
    offline_demo_transport(monkeypatch, http)
    assert run_daily_plan(home, sdk or PlanningOpenD(), now, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    show_plan(home, plan, now + timedelta(seconds=1))
    clock = SimpleNamespace(at=now + timedelta(seconds=2))
    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    return plan, database, clock


def tab_command(command, plan_id, *options):
    return exercise_paper_fixture(
        ["--session", NATIVE_SESSION, "--report-date", DAY, command, plan_id, *options]
    )


def tab_results(capsys):
    return [
        result
        for line in capsys.readouterr().out.splitlines()
        for result in json.loads(line).get("results", ())
    ]


def cycle_after_process_restart(home, live, at, plan_id, result):
    with result, pytest.MonkeyPatch.context() as monkeypatch:
        http = demo_execution_http(eth=True)
        offline_demo_transport(monkeypatch, http)
        status = run_daily_plan(
            home,
            PlanningOpenD(),
            at,
            live,
            monkeypatch,
            command=("cycle", plan_id),
        )
        result.send((status, binance_writes(http)))


def fill_orders(http, fills):
    known = {}

    def submit(params):
        symbol = params["symbol"]
        order_id, filled, cost = fills[symbol]
        token = params["newClientOrderId"]
        receipt = order_receipt(
            symbol=symbol,
            side=params["side"],
            orderId=order_id,
            clientOrderId=token,
            origQty=params["quantity"],
            executedQty=filled,
            cumQuote=cost,
            avgPrice=str(Decimal(cost) / Decimal(filled)),
        )
        known[token] = receipt
        return receipt

    http.responses["POST", "/fapi/v1/order"] = submit
    http.responses["GET", "/fapi/v1/order"] = lambda params: known[
        params["origClientOrderId"]
    ]


def positions_on_fill(http, positions):
    submit = http.responses["POST", "/fapi/v1/order"]
    account = http.responses["GET", "/fapi/v2/account"]
    position_risk = http.responses["GET", "/fapi/v2/positionRisk"]

    def update(params):
        receipt = submit(params)
        symbol = params["symbol"]
        amount, average, pnl = positions[symbol]
        [risk] = position_risk({"symbol": symbol})
        risk.update(positionAmt=amount, notional="0")
        account["positions"].append(
            {
                "symbol": symbol,
                "positionSide": "BOTH",
                "positionAmt": amount,
                "entryPrice": average,
                "unrealizedProfit": pnl,
            }
        )
        return receipt

    http.responses["POST", "/fapi/v1/order"] = update


class FilledOpenD(PlanningOpenD):
    def __init__(self, on_order=None):
        super().__init__()
        self.on_order = on_order

    def place_order(self, **params):
        if self.on_order is not None:
            self.on_order(params)
        self.writes.append(params)
        self.history = [
            params
            | {
                "order_id": "paper-a",
                "order_status": "FILLED_ALL",
                "dealt_qty": params["qty"],
                "dealt_avg_price": "20",
            }
        ]
        self.positions = [
            {
                "acc_id": 42,
                "code": params["code"],
                "qty": params["qty"],
                "market_val": "2013",
                "currency": "USD",
                "cost_price_valid": True,
                "cost_price": "20",
                "unrealized_pl": "13",
            }
        ]
        return self.query("write", params, self.history)


def advance_to_us_open(monkeypatch, clock):
    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    closes = opens.replace(hour=16, minute=0)
    monkeypatch.setattr(
        paper_cli,
        "sleep_open",
        lambda _: setattr(clock, "at", opens if clock.at < opens else closes),
    )


def position_bodies(database):
    with transaction(database) as store:
        bodies = [
            json.loads(body) for (body,) in store.execute("SELECT body FROM positions")
        ]
    return {row["code"]: row for row in bodies}


@pytest.mark.parametrize("case", ["unapproved", "withdrawn", "slack", "closed"])
def test_unapproved_denied_and_expired_crypto_never_write_leverage_or_order(
    tmp_path, monkeypatch, capsys, case
):
    fixture = crypto_bridge(tmp_path)
    http = demo_execution_http()
    if case in {"unapproved", "withdrawn"}:
        plan, database, clock = configure_tab(
            tmp_path, fixture, http, monkeypatch, capsys
        )
        if case == "withdrawn":
            tab_record(tmp_path, "user", f"模拟撤回 {plan['id']} 全部", clock.at)
        assert tab_command("cycle", plan["id"]) == (0 if case == "withdrawn" else 2)
        outputs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        if case == "withdrawn":
            assert outputs[0]["decision"] == "deny"
            [row] = next(
                output["status"]["results"] for output in outputs if "status" in output
            )
            assert (row["state"], row["reason"]) == ("denied", "ray_denied")
        else:
            assert outputs[0]["recorded"] is False
    else:
        database = tmp_path / "paper.sqlite"
        broker = composite(PlanningOpenD(), http)
        service = PaperEntry(database, broker, session(), verify_reply=offline_reply)
        report, facts = produced_bridge(fixture, broker)
        plan = service.plan(report, facts, now=NOW)
        [line] = plan["lines"]
        closes = datetime.fromisoformat(line["closes_at"])
        if case == "slack":
            reply_at = NOW + timedelta(seconds=2)
            expires = reply_at + timedelta(seconds=120)
        else:
            reply_at = closes + timedelta(seconds=1)
            expires = reply_at
            assert late_deadline(line, closes - timedelta(seconds=60)) == closes
        reply = approval(
            plan, reply_at, delivered_at=NOW.isoformat(), late_timing_disclosed=True
        )
        assert not service.approve(plan["id"], reply, now=expires)
        [outcome] = service.submit(plan["id"], now=expires, late_reply=reply)
        assert outcome["state"] == "skipped"
        if case == "slack":
            assert late_deadline(line, reply_at) == expires
    assert binance_writes(http) == []
    with transaction(database) as store:
        assert store.execute("SELECT 1 FROM attempts").fetchall() == []


def test_tab_approved_crypto_long_and_short_configure_1x_and_execute_immediately(
    tmp_path, monkeypatch, capsys
):
    http = demo_execution_http(eth=True)
    fills = {
        "BTCUSDT": (62001, "0.0022", "198.00034"),
        "ETHUSDT": (62002, "0.066", "198.010"),
    }
    fill_orders(http, fills)
    fixture = crypto_bridge(tmp_path, eth=True)
    plan, database, clock = configure_tab(tmp_path, fixture, http, monkeypatch, capsys)
    assert binance_writes(http) == []
    tab_record(tmp_path, "user", "确认全部", clock.at)
    clock.at += timedelta(seconds=45)
    assert tab_command("cycle", plan["id"]) == 0
    writes = binance_writes(http)
    assert len(writes) == 4
    orders = {}
    for symbol, side in {"BTCUSDT": "BUY", "ETHUSDT": "SELL"}.items():
        symbol_writes = [(path, p) for path, p in writes if p["symbol"] == symbol]
        assert [path for path, _ in symbol_writes] == [
            "/fapi/v1/leverage",
            "/fapi/v1/order",
        ]
        (_, leverage), (_, order) = symbol_writes
        assert leverage["leverage"] == "1"
        assert order["side"] == side
        assert order["newOrderRespType"] == "RESULT"
        assert re.fullmatch(r"TV3[0-9a-f]{25}", order["newClientOrderId"])
        orders[symbol] = order["newClientOrderId"]
    assert len(set(orders.values())) == 2
    assert {
        params["symbol"]: params["origClientOrderId"]
        for method, path, params, _ in http.calls
        if (method, path) == ("GET", "/fapi/v1/order")
    } == orders
    with transaction(database) as store:
        rows = store.execute(
            "SELECT token, state, order_id, quantity, filled, filled_notional, "
            "reconciled, typeof(order_id), typeof(quantity), typeof(filled), "
            "typeof(filled_notional) FROM attempts"
        ).fetchall()
        assert len(rows) == 2
        by_token = {row["token"]: row for row in rows}
        for symbol, (order_id, quantity, cost) in fills.items():
            row = by_token[orders[symbol]]
            assert tuple(row)[1:5] == ("filled", str(order_id), quantity, quantity)
            assert Decimal(row["filled_notional"]) == Decimal(cost)
            assert row["reconciled"] is not None
            assert tuple(row)[7:] == ("text", "text", "text", "text")
    assert tab_command("cycle", plan["id"]) == 0
    assert binance_writes(http) == writes

    context = get_context("spawn")
    read, write = context.Pipe(duplex=False)
    with read, write:
        process = context.Process(
            target=cycle_after_process_restart,
            args=(tmp_path, fixture[1], clock.at, plan["id"], write),
        )
        process.start()
        write.close()
        try:
            assert read.poll(10), "fresh cycle did not return within the watchdog"
            assert read.recv() == (0, [])
            process.join(10)
            assert process.exitcode == 0
        finally:
            if process.is_alive():
                process.terminate()
                process.join()
            process.close()

    futu, crypto, routes = fake_routes()
    broker = CompositePaperBroker(routes)
    futu.receipt_reader = lambda: FakeReader(futu)
    crypto.receipt_reader = lambda: FakeReader(crypto)
    reader = broker.receipt_reader()
    assert not hasattr(reader, "configure_leverage_1x")
    assert not hasattr(reader, "prepare_order")
    reader.close()
    for method in ("configure_leverage_1x", "prepare_order"):
        bad_reader = FakeReader(crypto)
        setattr(bad_reader, method, lambda *_: None)
        crypto.receipt_reader = lambda: bad_reader
        with pytest.raises(BrokerUnavailable, match="read-only"):
            broker.receipt_reader()
        assert bad_reader.closed


@pytest.mark.parametrize(
    "failure",
    [(503, {"code": -1000}), TimeoutError(), {"leverage": 5}],
    ids=["http-503", "timeout", "incorrect-leverage"],
)
def test_crypto_leverage_preparation_failure_skips_cleanly_without_unknown_attempt(
    tmp_path, monkeypatch, capsys, failure
):
    http = demo_execution_http()
    http.responses["POST", "/fapi/v1/leverage"] = failure
    plan, database, clock = configure_tab(
        tmp_path, crypto_bridge(tmp_path), http, monkeypatch, capsys
    )
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("approve", plan["id"]) == 0
    outputs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    [outcome] = next(output["results"] for output in outputs if "results" in output)
    assert (outcome["state"], outcome["reason"]) == (
        "skipped",
        "execution_conditions_unverified",
    )
    assert [path for path, _ in binance_writes(http)] == ["/fapi/v1/leverage"]
    with transaction(database) as store:
        assert store.execute("SELECT 1 FROM attempts").fetchall() == []


def test_crypto_leverage_preparation_rechecks_deadline_before_writing(
    tmp_path, monkeypatch, capsys
):
    http = demo_execution_http()
    plan, database, clock = configure_tab(
        tmp_path, crypto_bridge(tmp_path), http, monkeypatch, capsys
    )
    risk_path = ("GET", "/fapi/v2/positionRisk")
    position_risk = http.responses[risk_path]
    reply_at = clock.at

    def delayed_risk(params):
        clock.at = reply_at + timedelta(seconds=121)
        return position_risk(params)

    http.responses[risk_path] = delayed_risk
    tab_record(tmp_path, "user", "确认全部", reply_at)
    assert tab_command("approve", plan["id"]) == 0
    [outcome] = tab_results(capsys)
    assert (outcome["state"], outcome["reason"]) == (
        "skipped",
        "late_dispatch_deadline",
    )
    assert binance_writes(http) == []
    with transaction(database) as store:
        assert store.execute("SELECT 1 FROM attempts").fetchall() == []


@pytest.mark.parametrize(
    "failure", ["changed-step", "halt", "hedge-mode", "order-timeout"]
)
def test_crypto_order_admission_distinguishes_step_change_from_post_timeout(
    tmp_path, monkeypatch, capsys, failure
):
    http = demo_execution_http()
    plan, database, clock = configure_tab(
        tmp_path, crypto_bridge(tmp_path), http, monkeypatch, capsys
    )
    prepare_path = ("POST", "/fapi/v1/leverage")
    prepare = http.responses[prepare_path]

    def prepare_before_rule_change(params):
        result = prepare(params)
        if failure == "hedge-mode":
            http.responses["GET", "/fapi/v1/positionSide/dual"] = {
                "dualSidePosition": True,
            }
        else:
            rules = (
                market_rules("BTC", "0.0002", "0.0002", "50")
                if failure == "changed-step"
                else market_rules("BTC", "0.0001", "0.0001", "50") | {"status": "BREAK"}
            )
            http.responses["GET", "/fapi/v1/exchangeInfo"] = {"symbols": [rules]}
        return result

    if failure != "order-timeout":
        http.responses[prepare_path] = prepare_before_rule_change
    http.responses["POST", "/fapi/v1/order"] = TimeoutError()
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("approve", plan["id"]) == 0
    [outcome] = tab_results(capsys)
    writes = [path for path, _ in binance_writes(http)]
    with transaction(database) as store:
        attempts = store.execute(
            "SELECT state, reason, reconciled FROM attempts"
        ).fetchall()
    if failure != "order-timeout":
        reason = {
            "changed-step": "approved_size_unavailable",
            "halt": "market_not_open",
            "hedge-mode": "execution_conditions_unverified",
        }[failure]
        assert (outcome["state"], outcome["reason"]) == ("skipped", reason)
        assert writes == ["/fapi/v1/leverage"]
        assert attempts == []
    else:
        assert (outcome["state"], outcome["reason"]) == ("unknown", "broker_timeout")
        assert writes == ["/fapi/v1/leverage", "/fapi/v1/order"]
        [attempt] = attempts
        assert tuple(attempt) == ("unknown", "broker_timeout", None)


def test_cycle_retries_transient_lookup_of_synchronous_crypto_fill(
    tmp_path, monkeypatch, capsys
):
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198")})
    positions_on_fill(http, {"BTCUSDT": ("0.0022", "90000", "1.25")})
    receipt_path = ("GET", "/fapi/v1/order")
    lookup = http.responses[receipt_path]
    lookups = []

    def transient_lookup(params):
        lookups.append(params["origClientOrderId"])
        if len(lookups) == 1:
            raise TimeoutError
        return lookup(params)

    http.responses[receipt_path] = transient_lookup
    fixture = crypto_bridge(tmp_path)
    root, _, revision, *_ = fixture
    plan, database, clock = configure_tab(tmp_path, fixture, http, monkeypatch, capsys)
    pauses = []

    def wait(seconds):
        assert pauses == []
        pauses.append(seconds)
        clock.at += timedelta(seconds=seconds)

    monkeypatch.setattr(paper_cli, "sleep_open", wait)
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("cycle", plan["id"]) == 0
    [order] = [p for path, p in binance_writes(http) if path == "/fapi/v1/order"]
    assert lookups == [order["newClientOrderId"], order["newClientOrderId"]]
    assert pauses == [30]
    with transaction(database) as store:
        [attempt] = store.execute(
            "SELECT state, filled_notional, reconciled FROM attempts"
        )
    assert (attempt["state"], Decimal(attempt["filled_notional"])) == ("filled", 198)
    assert attempt["reconciled"] is not None
    info = json.loads((revision / "report-verification.json").read_bytes())
    assert "BTCUSDT</td><td>0.0022 BTC".encode() in verified_display(root, info)


def test_reconciling_empty_plan_refreshes_preexisting_crypto_holdings(
    tmp_path, monkeypatch, capsys
):
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198")})
    positions_on_fill(http, {"BTCUSDT": ("0.0022", "90000", "1.25")})
    plan, database, clock = configure_tab(
        tmp_path, crypto_bridge(tmp_path), http, monkeypatch, capsys
    )
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("cycle", plan["id"]) == 0
    prior = frozen_position(database)
    assert (prior["quantity"], prior["attribution_verified"]) == ("0.0022", True)

    tomorrow = NOW + timedelta(days=1)
    date = tomorrow.date().isoformat()
    broker = paper_cli.build_broker(tmp_path, paper_cli.settings(tmp_path))
    service = PaperEntry(database, broker, session() | {"date": date})
    report, facts = paper_report_fixture()
    empty = service.plan(report | {"date": date}, facts, now=tomorrow)
    assert empty["lines"] == []
    overnight = frozen_position(database)
    assert (overnight["quantity"], overnight["attribution_verified"]) == (
        "0.0022",
        True,
    )

    http.responses["GET", "/fapi/v2/account"]["positions"].clear()
    http.calls.clear()
    check_at = tomorrow + timedelta(seconds=1)
    assert service.reconcile(empty["id"], now=check_at, items=set()) == []
    assert http.calls == []
    assert service.reconcile(empty["id"], now=check_at) == []
    assert any(
        (method, path) == ("GET", "/fapi/v2/account") for method, path, *_ in http.calls
    )
    flat = frozen_position(database)
    assert (flat["quantity"], flat["attribution_verified"]) == ("0", True)


def test_delayed_crypto_position_remains_attributable_until_its_verified_close(
    tmp_path, monkeypatch, capsys
):
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198")})
    plan, database, clock = configure_tab(
        tmp_path, crypto_bridge(tmp_path), http, monkeypatch, capsys
    )
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("cycle", plan["id"]) == 0
    [order] = [p for path, p in binance_writes(http) if path == "/fapi/v1/order"]
    token = order["newClientOrderId"]
    delayed = frozen_position(database)
    assert (delayed["quantity"], delayed["attribution_verified"]) == (None, False)
    assert delayed["flat_attempts"] == {}

    account = http.responses["GET", "/fapi/v2/account"]
    position = {
        "symbol": "BTCUSDT",
        "positionSide": "BOTH",
        "positionAmt": "0.0022",
        "entryPrice": "90000",
        "unrealizedProfit": "1.25",
    }
    [risk] = http.responses["GET", "/fapi/v2/positionRisk"]({"symbol": "BTCUSDT"})
    risk["positionAmt"] = "0.0022"
    account["positions"] = [position]
    clock.at += timedelta(seconds=1)
    assert tab_command("reconcile", plan["id"]) == 0
    observed = frozen_position(database)
    assert (observed["quantity"], observed["attribution_verified"]) == ("0.0022", True)
    assert observed["observed_attempts"] == {token: "0.0022"}
    assert observed["flat_attempts"] == {}

    account["positions"] = []
    clock.at += timedelta(seconds=1)
    assert tab_command("reconcile", plan["id"]) == 0
    flat = frozen_position(database)
    assert (flat["quantity"], flat["attribution_verified"]) == ("0", True)
    assert flat["flat_attempts"] == {token: "0.0022"}

    account["positions"] = [position]
    clock.at += timedelta(seconds=1)
    assert tab_command("reconcile", plan["id"]) == 0
    unrelated = frozen_position(database)
    assert (unrelated["quantity"], unrelated["attribution_verified"]) == (None, False)
    assert unrelated["flat_attempts"] == {token: "0.0022"}


@pytest.mark.parametrize("seam", ["service", "broker"])
def test_crypto_preparation_does_not_change_leverage_for_short_exit(tmp_path, seam):
    http = demo_execution_http()
    broker = composite(PlanningOpenD(), http)
    service = PaperEntry(tmp_path / "state.sqlite3", broker, session())
    report, facts = produced_bridge(crypto_bridge(tmp_path), broker)
    plan = service.plan(report, facts, now=NOW)
    [line] = plan["lines"]
    preparation_owner = service if seam == "service" else broker
    preparation_owner.prepare_order(line | {"action": "exit-short"})
    assert binance_writes(http) == []


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("price", "approved_size_exceeds_entry_budget"),
        ("funds", "approved_size_exceeds_available_funds"),
        ("step", "reference_price_or_lot_unverified"),
        ("halt", "market_not_open"),
    ],
)
def test_crypto_late_recheck_blocks_budget_funds_step_or_halt_before_writes(
    tmp_path, monkeypatch, capsys, change, reason
):
    http = demo_execution_http()
    plan, database, clock = configure_tab(
        tmp_path, crypto_bridge(tmp_path), http, monkeypatch, capsys
    )
    [line] = plan["lines"]
    assert line["quantity"] == "0.0022"
    if change == "price":
        http.responses["GET", "/fapi/v1/ticker/price"] = {
            "symbol": "BTCUSDT",
            "price": "94000",
        }
    elif change == "funds":
        http.responses["GET", "/fapi/v2/account"]["assets"][0]["availableBalance"] = (
            "175"
        )
    else:
        row = (
            market_rules("BTC", "0.0002", "0.0002", "50")
            if change == "step"
            else (market_rules("BTC", "0.0001", "0.0001", "50") | {"status": "BREAK"})
        )
        http.responses["GET", "/fapi/v1/exchangeInfo"] = {"symbols": [row]}
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("approve", plan["id"]) == 0
    outputs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    [outcome] = next(output["results"] for output in outputs if "results" in output)
    assert (outcome["state"], outcome["reason"]) == ("skipped", reason)
    assert binance_writes(http) == []
    with transaction(database) as store:
        assert store.execute("SELECT 1 FROM attempts").fetchall() == []


@pytest.mark.parametrize(
    "case",
    [
        "below-minimum",
        "mark-race",
        "valid",
        "order-timeout",
        "price-rise",
        "budget-drop",
    ],
)
def test_partial_fill_retry_preflights_remaining_quantity_and_separates_preflight_from_unknown(  # noqa: E501
    tmp_path, monkeypatch, capsys, case
):
    http = demo_execution_http()
    partial, remainder, cost = (
        ("0.0020", "0.0002", "180")
        if case == "below-minimum"
        else ("0.0010", "0.0012", "90")
    )
    known = {}
    retry_price = {"price-rise": "100000", "budget-drop": "88000"}.get(case, "90000")
    retry_cost = {"price-rise": "120", "budget-drop": "105.60"}.get(case, "108")

    def order(params):
        token = params["newClientOrderId"]
        assert params["symbol"] == "BTCUSDT"
        assert params["side"] == "BUY"
        if not known:
            assert Decimal(params["quantity"]) == Decimal("0.0022")
            known[token] = order_receipt(
                orderId=62001,
                clientOrderId=token,
                status="CANCELED",
                origQty="0.0022",
                executedQty=partial,
                cumQuote=cost,
                avgPrice="90000",
            )
        else:
            assert Decimal(params["quantity"]) == Decimal("0.0012")
            assert token not in known
            known[token] = order_receipt(
                orderId=62002,
                clientOrderId=token,
                origQty="0.0012",
                executedQty="0.0012",
                cumQuote=retry_cost,
                avgPrice=retry_price,
            )
            if case == "order-timeout":
                raise TimeoutError
        return known[token]

    http.responses["POST", "/fapi/v1/order"] = order
    http.responses["GET", "/fapi/v1/order"] = lambda params: known[
        params["origClientOrderId"]
    ]
    plan, database, clock = configure_tab(
        tmp_path, crypto_bridge(tmp_path), http, monkeypatch, capsys
    )
    [line] = plan["lines"]
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("approve", plan["id"]) == 0
    [submitted] = tab_results(capsys)
    assert submitted["state"] == "cancelled"
    assert Decimal(submitted["filled"]) == Decimal(partial)
    assert "retry_reply" not in submitted
    clock.at += timedelta(seconds=1)
    assert tab_command("reconcile", plan["id"]) == 0
    [reconciled] = tab_results(capsys)
    [original_token] = known
    retry_message = f"模拟重试 {plan['id']} {line['item']} {remainder} {original_token}"
    assert reconciled["reconciled"] and "retry_reply" not in reconciled
    assert Decimal(reconciled["remaining"]) == Decimal(remainder)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", retry_message, clock.at)
    if case == "budget-drop":
        http.responses["GET", "/fapi/v2/account"]["assets"][0]["marginBalance"] = "9700"
    if case in {"price-rise", "budget-drop"}:
        http.responses["GET", "/fapi/v1/ticker/price"] = {
            "symbol": "BTCUSDT",
            "price": retry_price,
        }
    marks = iter(
        [
            retry_price,  # Refresh the quote before testing capacity.
            retry_price,
            "30000" if case == "mark-race" else retry_price,
        ]
    )
    http.responses["GET", "/fapi/v1/premiumIndex"] = lambda params: {
        "symbol": params["symbol"],
        "markPrice": next(marks),
    }
    first_retry_call = len(http.calls)
    assert tab_command("submit", plan["id"], "--retry-item", line["item"]) == 0
    [retry] = tab_results(capsys)
    if case in {"price-rise", "budget-drop"}:
        assert (retry["state"], retry["reason"]) == (
            "skipped",
            "approved_size_exceeds_entry_budget",
        )
        assert [path for path, _ in binance_writes(http)] == [
            "/fapi/v1/leverage",
            "/fapi/v1/order",
        ]
    elif case in {"below-minimum", "mark-race"}:
        assert (retry["state"], retry["reason"]) == (
            "skipped",
            "approved_size_unavailable",
        )
        assert len(known) == 1
        assert [path for path, _ in binance_writes(http)] == [
            "/fapi/v1/leverage",
            "/fapi/v1/order",
        ]
        assert sum(
            path == "/fapi/v1/premiumIndex"
            for _, path, *_ in http.calls[first_retry_call:]
        ) == (2 if case == "below-minimum" else 3)
    elif case == "order-timeout":
        assert (retry["state"], retry["reason"]) == ("unknown", "broker_timeout")
        with transaction(database) as store:
            [attempt] = store.execute(
                "SELECT state, reason, reconciled FROM attempts WHERE number = 2"
            )
            assert tuple(attempt) == ("unknown", "broker_timeout", None)
        writes = binance_writes(http)
        # Even a new user message cannot authorize replay of an ambiguous order.
        clock.at += timedelta(seconds=1)
        tab_record(tmp_path, "user", retry_message, clock.at)
        assert tab_command("submit", plan["id"], "--retry-item", line["item"]) == 2
        assert binance_writes(http) == writes
        assert tab_command("reconcile", plan["id"]) == 0
        [observed] = tab_results(capsys)
        assert observed["state"] == "filled"
    else:
        assert retry["state"] == "filled"
    with transaction(database) as store:
        stored_plan = json.loads(store.execute("SELECT body FROM plans").fetchone()[0])
        assert stored_plan["lines"][0]["quantity"] == "0.0022"
        attempts = store.execute(
            "SELECT number, token, state, filled FROM attempts ORDER BY number"
        ).fetchall()
        first, *rest = attempts
        assert tuple(first)[:3] == (1, original_token, "cancelled")
        assert Decimal(first["filled"]) == Decimal(partial)
        if case in {"below-minimum", "mark-race", "price-rise", "budget-drop"}:
            assert rest == []
        else:
            [second] = rest
            assert (second["number"], second["state"]) == (2, "filled")
            assert second["token"] in known and second["token"] != original_token
            assert re.fullmatch(r"TV3[0-9a-f]{25}", second["token"])
            assert Decimal(first["filled"]) + Decimal(second["filled"]) == Decimal(
                "0.0022"
            )


@pytest.mark.parametrize("case", ["mixed", "weekend", "weekend-deadline"])
def test_mixed_plan_dispatches_crypto_immediately_without_waiting_for_us_open_and_isolates_opend(  # noqa: E501
    tmp_path, monkeypatch, capsys, case
):
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198.0000")})
    if case == "mixed":
        started = datetime.fromisoformat(f"{DAY}T08:29:58+08:00")
        open_us = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
        writes = []

        sdk = FilledOpenD(lambda params: writes.append((params["code"], clock.at)))
        plan, _, clock = configure_tab(
            tmp_path,
            crypto_bridge(tmp_path, stock=True, cutoff=started),
            http,
            monkeypatch,
            capsys,
            sdk=sdk,
            now=started,
        )
        assert {line["code"] for line in plan["lines"]} == {"US.ABC", "CC.BTCUSDT"}
        submit = http.responses["POST", "/fapi/v1/order"]

        def timed_crypto_order(params):
            writes.append((params["symbol"], clock.at))
            return submit(params)

        http.responses["POST", "/fapi/v1/order"] = timed_crypto_order
        advance_to_us_open(monkeypatch, clock)
        assert clock.at == datetime.fromisoformat(f"{DAY}T08:30:00+08:00")
        tab_record(tmp_path, "user", "确认全部", clock.at)
        assert tab_command("cycle", plan["id"]) == 0
        assert writes == [
            ("BTCUSDT", datetime.fromisoformat(f"{DAY}T08:30:00+08:00")),
            ("US.ABC", open_us),
        ]
        return

    database = tmp_path / "state.sqlite3"
    sdk = PlanningOpenD()
    prior_broker = composite(sdk, http)
    prior = PaperEntry(database, prior_broker, session(), verify_reply=offline_reply)
    try:
        filled_futu_position(prior, sdk)
    finally:
        prior_broker.close()
    original = frozen_position(database)
    assert (
        original["code"],
        original["attribution_verified"],
        original["unrealized_pnl"],
    ) == (
        "US.ABC",
        True,
        "13",
    )

    class OfflineOpenD:
        connections = 0

        def OpenSecTradeContext(self, **_):
            self.connections += 1
            raise OSError("OpenD offline")

        OpenQuoteContext = OpenSecTradeContext

    sdk = OfflineOpenD()
    positions_on_fill(http, {"BTCUSDT": ("0.0022", "90000", "1.25")})
    saturday = NOW.replace(month=12, day=12)
    clock = SimpleNamespace(at=saturday)
    broker = composite(sdk, http, clock=lambda: clock.at)
    projection, facts = saturday_btc_facts(tmp_path, broker, saturday)
    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)
    # A fallback to wall time must see an expired window on any test date.
    wall_at = saturday + timedelta(days=1)
    monkeypatch.setattr(
        paper_binance,
        "datetime",
        SimpleNamespace(now=lambda tz: wall_at.astimezone(tz)),
    )
    service = PaperEntry(
        database,
        broker,
        session() | {"date": projection["date"]},
        verify_reply=offline_reply,
        clock=lambda: clock.at,
        recheck_late=lambda line, at: late_execution_terms(broker, line, at),
    )
    plan = service.plan(projection, facts, now=saturday)
    assert [line["code"] for line in plan["lines"]] == ["CC.BTCUSDT"]
    clock.at += timedelta(seconds=1)
    reply = approval(
        plan,
        clock.at,
        delivered_at=saturday.isoformat(),
        late_timing_disclosed=True,
        event_id="weekend-approval",
    )
    if case == "weekend-deadline":
        [line] = plan["lines"]
        deadline = late_deadline(line, clock.at)
        risk_path = ("GET", "/fapi/v2/positionRisk")
        position_risk = http.responses[risk_path]

        def delayed_preparation_risk(params):
            clock.at = deadline
            return position_risk(params)

        http.responses[risk_path] = delayed_preparation_risk

    assert (
        paper_cli.run_action(
            SimpleNamespace(command="cycle", retry_item=None),
            service,
            plan,
            lambda: [reply],
            lambda proof: service.record_reply(plan["id"], proof, now=clock.at),
        )
        == 0
    )
    if case == "weekend-deadline":
        [outcome] = tab_results(capsys)
        assert (outcome["code"], outcome["state"], outcome["reason"]) == (
            "CC.BTCUSDT",
            "skipped",
            "late_dispatch_deadline",
        )
        assert clock.at == deadline
        assert binance_writes(http) == []
        assert sdk.connections == 0
        return

    [btc] = service.reconcile(plan["id"], now=clock.at)
    assert (btc["state"], btc["reconciled"]) == ("filled", True)
    assert sdk.connections == 0
    positions = position_bodies(database)
    assert positions["US.ABC"] == original
    btc = positions["CC.BTCUSDT"]
    assert (btc["attribution_verified"], btc["quantity"], btc["unrealized_pnl"]) == (
        True,
        "0.0022",
        "1.25",
    )


@pytest.mark.parametrize(
    ("lead_seconds", "http_latency"),
    [(40, 3), (180, 3), (121, 7)],
    ids=["imminent", "later", "slow-before-cap"],
)
def test_slow_crypto_dispatch_preserves_the_scheduled_stock_open(
    tmp_path, monkeypatch, capsys, lead_seconds, http_latency
):
    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    start = opens - timedelta(seconds=lead_seconds + 2)
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198")})
    writes = {}
    sdk = FilledOpenD(lambda params: writes.update({params["code"]: clock.at}))
    plan, _, clock = configure_tab(
        tmp_path,
        crypto_bridge(tmp_path, stock=True, cutoff=start),
        http,
        monkeypatch,
        capsys,
        sdk=sdk,
        now=start,
    )
    request = http.request
    placement_thread = get_ident()

    def slow_request(*args, **kwargs):
        if get_ident() == placement_thread:
            clock.at += timedelta(seconds=http_latency)
        return request(*args, **kwargs)

    http.request = slow_request
    submit = http.responses["POST", "/fapi/v1/order"]

    def timed_crypto_order(params):
        writes["CC.BTCUSDT"] = clock.at
        return submit(params)

    http.responses["POST", "/fapi/v1/order"] = timed_crypto_order
    advance_to_us_open(monkeypatch, clock)
    reply_at = clock.at
    tab_record(tmp_path, "user", "确认全部", reply_at)
    assert tab_command("cycle", plan["id"]) == 0
    outcomes = tab_results(capsys)
    assert not any(
        row["code"] == "US.ABC" and row["reason"] == "missed_open" for row in outcomes
    )
    assert writes["US.ABC"] == opens
    if lead_seconds == 121:
        assert writes == {"US.ABC": opens}
        assert binance_writes(http) == []
        assert any(
            (row["code"], row["state"], row["reason"])
            == ("CC.BTCUSDT", "skipped", "late_dispatch_deadline")
            for row in outcomes
        )
        return
    crypto_at = writes["CC.BTCUSDT"]
    assert any(
        row["code"] == "CC.BTCUSDT" and row["state"] == "filled" for row in outcomes
    )
    if lead_seconds == 40:
        assert opens < crypto_at < reply_at + timedelta(seconds=120)
    else:
        assert reply_at < crypto_at < opens


def test_unapproved_stock_opening_does_not_delay_crypto(tmp_path, monkeypatch, capsys):
    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    start = opens - timedelta(seconds=132)
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198")})
    sdk = PlanningOpenD()
    plan, _, clock = configure_tab(
        tmp_path,
        crypto_bridge(tmp_path, stock=True, cutoff=start),
        http,
        monkeypatch,
        capsys,
        sdk=sdk,
        now=start,
    )
    btc_number = next(
        number
        for number, line in enumerate(plan["lines"], start=1)
        if line["code"] == "CC.BTCUSDT"
    )
    writes = []
    submit = http.responses["POST", "/fapi/v1/order"]

    def timed_crypto_order(params):
        writes.append(clock.at)
        return submit(params)

    http.responses["POST", "/fapi/v1/order"] = timed_crypto_order
    tab_record(tmp_path, "user", f"只确认第{btc_number}项", clock.at)
    clock.at += timedelta(seconds=30)
    advance_to_us_open(monkeypatch, clock)
    assert tab_command("cycle", plan["id"]) == 0
    assert writes == [opens - timedelta(seconds=100)]
    assert sdk.writes == []
    assert any(
        row["code"] == "CC.BTCUSDT" and row["state"] == "filled"
        for row in tab_results(capsys)
    )


def slow_foreground_crypto(http, clock, writes):
    http_request = http.request
    order_path = ("POST", "/fapi/v1/order")
    place_order = http.responses[order_path]
    foreground = get_ident()
    requests = []

    def request(*args, **kwargs):
        if get_ident() == foreground:
            requests.append(clock.at)
            clock.at += timedelta(seconds=3)
        return http_request(*args, **kwargs)

    def order(params):
        writes.append(("CC.BTCUSDT", clock.at))
        return place_order(params)

    http.request = request
    http.responses[order_path] = order
    return requests


def open_scheduled_entry(home, root, database, clock, *, verify_reply=None):
    scope = scheduled_scope(home, root, DAY, NATIVE_SESSION)
    broker = paper_cli.build_broker(
        home, paper_cli.settings(home), clock=lambda: clock.at
    )
    return PaperEntry(
        database,
        broker,
        scope,
        clock=lambda: clock.at,
        verify_reply=verify_reply,
        recheck_late=lambda line, at: late_execution_terms(broker, line, at),
    )


def test_cycle_dispatches_stock_that_becomes_due_while_reading_late_reply(
    tmp_path, monkeypatch, capsys
):
    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    started = opens - timedelta(seconds=3)
    fixture = crypto_bridge(tmp_path, stock=True, cutoff=started)
    root, *_ = fixture
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198")})
    writes = []
    sdk = FilledOpenD(lambda params: writes.append((params["code"], clock.at)))
    public, database, clock = configure_tab(
        tmp_path,
        fixture,
        http,
        monkeypatch,
        capsys,
        sdk=sdk,
        now=started,
    )
    service = open_scheduled_entry(
        tmp_path,
        root,
        database,
        clock,
        verify_reply=offline_reply,
    )
    plan, created = service.current_plan(public["id"])
    reply_at = opens - timedelta(seconds=1)
    assert clock.at == reply_at
    reply = approval(
        plan,
        reply_at,
        owner=plan["owner"],
        session=plan["session"],
        author=service.session["author"],
        delivered_at=(created + timedelta(seconds=1)).isoformat(),
        late_timing_disclosed=True,
    )
    requests = slow_foreground_crypto(http, clock, writes)

    def replies():
        # Only the pre-opening read crosses the scheduled boundary.
        if clock.at < opens:
            clock.at += timedelta(seconds=1)
        return [reply]

    paper_cli.wait_for_open(
        service,
        plan,
        replies,
        lambda proof: service.record_reply(plan["id"], proof, now=clock.at),
    )
    outcomes = tab_results(capsys)
    assert not any(row["reason"] == "missed_open" for row in outcomes)
    [stock, crypto] = writes
    assert stock == ("US.ABC", opens)
    assert crypto[0] == "CC.BTCUSDT" and opens < crypto[1] < reply_at + timedelta(
        seconds=120
    )
    assert requests[0] == opens
    assert {row["code"] for row in outcomes if row["state"] == "filled"} == {
        "US.ABC",
        "CC.BTCUSDT",
    }


def test_standalone_approve_yields_to_stock_open_and_keeps_crypto_authorization(
    tmp_path, monkeypatch, capsys
):
    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    started = opens - timedelta(seconds=12)
    fixture = crypto_bridge(tmp_path, stock=True, cutoff=started)
    root, *_ = fixture
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198")})
    writes = []
    sdk = FilledOpenD(lambda params: writes.append((params["code"], clock.at)))
    plan, database, clock = configure_tab(
        tmp_path,
        fixture,
        http,
        monkeypatch,
        capsys,
        sdk=sdk,
        now=started,
    )
    item_numbers = {
        line["code"]: number for number, line in enumerate(plan["lines"], start=1)
    }
    stock_number, crypto_number = item_numbers["US.ABC"], item_numbers["CC.BTCUSDT"]
    tab_record(tmp_path, "user", f"只确认第{stock_number}项", clock.at)
    assert tab_command("approve", plan["id"]) == 0
    assert tab_results(capsys) == []
    assert writes == []

    cycle = open_scheduled_entry(tmp_path, root, database, clock)
    requests = slow_foreground_crypto(http, clock, writes)
    clock.at = opens - timedelta(seconds=6)
    reply_at = clock.at
    tab_record(tmp_path, "user", f"只确认第{crypto_number}项", reply_at)

    def wait_for_cycle(seconds):
        assert requests == []
        with closing(sqlite3.connect(database, timeout=0)) as probe:
            probe.execute("BEGIN IMMEDIATE")
            [approvals] = probe.execute("SELECT count(*) FROM approvals").fetchone()
            assert approvals == 2
        clock.at += timedelta(seconds=seconds)
        if clock.at == opens:
            [outcome] = cycle.submit(plan["id"], now=clock.at, opening=opens)
            assert (outcome["code"], outcome["state"]) == ("US.ABC", "filled")

    monkeypatch.setattr(paper_cli, "sleep_open", wait_for_cycle)
    assert tab_command("approve", plan["id"]) == 0
    assert requests[0] == opens
    [stock, crypto] = writes
    assert stock == ("US.ABC", opens)
    assert crypto[0] == "CC.BTCUSDT" and opens < crypto[1] < reply_at + timedelta(
        seconds=120
    )
    [outcome] = tab_results(capsys)
    assert (outcome["code"], outcome["state"]) == ("CC.BTCUSDT", "filled")


def scheduled_mixed_tab(
    home, monkeypatch, capsys, *, setup_lead=12, approve_stock=True
):
    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    started = opens - timedelta(seconds=setup_lead)
    fixture = crypto_bridge(home, stock=True, cutoff=started)
    root, *_ = fixture
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198")})
    writes = []
    sdk = FilledOpenD(lambda params: writes.append((params["code"], clock.at)))
    plan, database, clock = configure_tab(
        home,
        fixture,
        http,
        monkeypatch,
        capsys,
        sdk=sdk,
        now=started,
    )
    numbers = {
        line["code"]: number for number, line in enumerate(plan["lines"], start=1)
    }
    if approve_stock:
        tab_record(home, "user", f"只确认第{numbers['US.ABC']}项", clock.at)
        assert tab_command("approve", plan["id"]) == 0
        assert tab_results(capsys) == []
    assert writes == []
    return SimpleNamespace(
        opens=opens,
        root=root,
        http=http,
        writes=writes,
        plan=plan,
        database=database,
        clock=clock,
        crypto_number=numbers["CC.BTCUSDT"],
    )


def test_standalone_approve_records_withdrawal_during_opening_wait(
    tmp_path, monkeypatch, capsys
):
    tab = scheduled_mixed_tab(tmp_path, monkeypatch, capsys)
    plan_id = tab.plan["id"]
    crypto = next(line for line in tab.plan["lines"] if line["code"] == "CC.BTCUSDT")
    cycle = open_scheduled_entry(tmp_path, tab.root, tab.database, tab.clock)
    tab.clock.at = tab.opens - timedelta(seconds=6)
    tab_record(tmp_path, "user", f"只确认第{tab.crypto_number}项", tab.clock.at)

    def stock_opens(seconds):
        tab.clock.at += timedelta(seconds=seconds)
        if tab.clock.at == tab.opens:
            [stock] = cycle.submit(plan_id, now=tab.clock.at, opening=tab.opens)
            assert (stock["code"], stock["state"]) == ("US.ABC", "filled")
            tab_record(
                tmp_path,
                "user",
                f"模拟撤回 {plan_id} {crypto['item']}",
                tab.clock.at,
            )

    monkeypatch.setattr(paper_cli, "sleep_open", stock_opens)
    assert tab_command("approve", plan_id) == 0
    assert binance_writes(tab.http) == []
    assert tab.writes == [("US.ABC", tab.opens)]
    outputs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert any(
        output.get("decision") == "deny" and output.get("items") == [crypto["item"]]
        for output in outputs
    )
    [outcome] = [row for output in outputs for row in output.get("results", ())]
    assert (outcome["code"], outcome["state"], outcome["reason"]) == (
        "CC.BTCUSDT",
        "denied",
        "ray_denied",
    )
    with transaction(tab.database) as store:
        [row] = store.execute(
            "SELECT quantity FROM approvals WHERE plan=? AND item=?",
            (plan_id, crypto["item"]),
        )
        assert row["quantity"] == "0"


@pytest.mark.parametrize("command", ["approve", "cycle"])
def test_reserved_stock_opening_remains_protected_until_send(
    tmp_path, monkeypatch, capsys, command
):
    tab = scheduled_mixed_tab(tmp_path, monkeypatch, capsys)
    plan_id = tab.plan["id"]
    cycle = open_scheduled_entry(tmp_path, tab.root, tab.database, tab.clock)
    send_reserved = cycle.send
    reserved, send_allowed = Event(), Event()

    def pause_after_reservation(*args, **kwargs):
        reserved.set()
        assert send_allowed.wait(5), "scheduled sender was not released"
        return send_reserved(*args, **kwargs)

    monkeypatch.setattr(cycle, "send", pause_after_reservation)
    tab.clock.at = tab.opens - timedelta(seconds=6)
    tab_record(tmp_path, "user", f"只确认第{tab.crypto_number}项", tab.clock.at)
    tab.clock.at = tab.opens
    requests = slow_foreground_crypto(tab.http, tab.clock, tab.writes)

    with ThreadPoolExecutor(max_workers=1) as worker:
        pending_stock = worker.submit(
            cycle.submit, plan_id, now=tab.opens, opening=tab.opens
        )
        try:
            assert reserved.wait(5), "scheduled reservation did not commit"
            with transaction(tab.database) as store:
                [attempt] = store.execute("SELECT reason FROM attempts")
                assert attempt["reason"] == "awaiting_broker_receipt"
            if command == "cycle":
                tab.clock.at = tab.opens + timedelta(seconds=5)
            started = tab.clock.at

            def let_stock_send(seconds):
                assert requests == []
                assert cycle.approved_openings(plan_id, now=tab.clock.at) == [tab.opens]
                with closing(sqlite3.connect(tab.database, timeout=0)) as probe:
                    probe.execute("BEGIN IMMEDIATE")
                send_allowed.set()
                [stock] = pending_stock.result(timeout=5)
                assert (stock["code"], stock["state"]) == ("US.ABC", "filled")
                tab.clock.at += timedelta(seconds=seconds)

            monkeypatch.setattr(paper_cli, "sleep_open", let_stock_send)
            assert tab_command(command, plan_id) == 0
            assert tab.writes[0] == ("US.ABC", started)
            assert requests[0] > started
            assert [code for code, _ in tab.writes] == ["US.ABC", "CC.BTCUSDT"]
            assert any(
                row["code"] == "CC.BTCUSDT" and row["state"] == "filled"
                for row in tab_results(capsys)
            )
        finally:
            send_allowed.set()


def test_standalone_approve_does_not_wait_for_unreserved_stock_past_wake_window(
    tmp_path, monkeypatch, capsys
):
    tab = scheduled_mixed_tab(tmp_path, monkeypatch, capsys)
    at = tab.opens + timedelta(seconds=5)
    tab.clock.at = at
    tab_record(tmp_path, "user", f"只确认第{tab.crypto_number}项", at)

    def unexpected_wait(_):
        pytest.fail("An unreserved stock opening past its wake window delayed crypto")

    monkeypatch.setattr(paper_cli, "sleep_open", unexpected_wait)
    assert tab_command("approve", tab.plan["id"]) == 0
    [outcome] = tab_results(capsys)
    assert (outcome["code"], outcome["state"]) == ("CC.BTCUSDT", "filled")
    assert binance_writes(tab.http)[-1][0] == "/fapi/v1/order"
    assert tab.clock.at == at
    assert tab.writes == []


@pytest.mark.parametrize("seconds_after_open", [1, 5])
def test_cycle_starting_after_open_services_eligible_stock_and_late_crypto(
    tmp_path, monkeypatch, capsys, seconds_after_open
):
    tab = scheduled_mixed_tab(tmp_path, monkeypatch, capsys, approve_stock=False)
    reply_at = tab.opens - timedelta(seconds=1)
    tab_record(tmp_path, "user", "确认全部", reply_at)
    at = tab.opens + timedelta(seconds=seconds_after_open)
    tab.clock.at = at
    requests = slow_foreground_crypto(tab.http, tab.clock, tab.writes)
    assert tab_command("cycle", tab.plan["id"]) == 0
    expected = ["US.ABC", "CC.BTCUSDT"] if seconds_after_open == 1 else ["CC.BTCUSDT"]
    assert [code for code, _ in tab.writes] == expected
    assert requests[0] == at
    if seconds_after_open == 1:
        assert tab.writes[0] == ("US.ABC", at)
    assert {
        row["code"] for row in tab_results(capsys) if row["state"] == "filled"
    } == set(expected)


def test_standalone_approve_reports_crypto_expiry_while_stock_opening_is_protected(
    tmp_path, monkeypatch, capsys
):
    tab = scheduled_mixed_tab(tmp_path, monkeypatch, capsys, setup_lead=132)
    reply_at = tab.opens - timedelta(seconds=125)
    expires = reply_at + timedelta(seconds=120)
    tab_record(tmp_path, "user", f"只确认第{tab.crypto_number}项", reply_at)
    tab.clock.at = tab.opens - timedelta(seconds=10)
    tab.http.calls.clear()

    def wait(seconds):
        assert tab.http.calls == []
        tab.clock.at += timedelta(seconds=seconds)

    monkeypatch.setattr(paper_cli, "sleep_open", wait)
    assert tab_command("approve", tab.plan["id"]) == 0
    assert tab.clock.at == expires
    assert tab.http.calls == []
    [outcome] = tab_results(capsys)
    assert (outcome["code"], outcome["state"]) == ("CC.BTCUSDT", "skipped")
    assert outcome["reason"] in {"late_not_authorized", "late_dispatch_deadline"}


def test_cycle_records_late_withdrawal_during_stock_execution(
    tmp_path, monkeypatch, capsys
):
    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    started = opens - timedelta(seconds=12)
    http = demo_execution_http()
    fill_orders(http, {"BTCUSDT": (62001, "0.0022", "198")})
    fixture = crypto_bridge(tmp_path, stock=True, cutoff=started)

    def withdraw_during_stock_order(params):
        assert params["code"] == "US.ABC"
        assert clock.at == opens
        tab_record(tmp_path, "user", f"模拟撤回 {plan_id} {btc}", clock.at)

    sdk = FilledOpenD(withdraw_during_stock_order)
    plan, _, clock = configure_tab(
        tmp_path, fixture, http, monkeypatch, capsys, sdk=sdk, now=started
    )
    plan_id = plan["id"]
    btc = next(line["item"] for line in plan["lines"] if line["code"] == "CC.BTCUSDT")
    clock.at = opens - timedelta(seconds=6)
    tab_record(tmp_path, "user", "确认全部", clock.at)
    advance_to_us_open(monkeypatch, clock)

    assert tab_command("cycle", plan_id) == 0
    assert [order["code"] for order in sdk.writes] == ["US.ABC"]
    assert binance_writes(http) == []
    results = tab_results(capsys)
    assert any(row["code"] == "US.ABC" and row["state"] == "filled" for row in results)
    assert any(
        (row["code"], row["state"], row["reason"])
        == ("CC.BTCUSDT", "denied", "ray_denied")
        for row in results
    )


def test_standalone_approve_records_eth_withdrawal_during_btc_execution(
    tmp_path, monkeypatch, capsys
):
    http = demo_execution_http(eth=True)
    fill_orders(
        http,
        {"BTCUSDT": (62001, "0.0022", "198"), "ETHUSDT": (62002, "0.066", "198")},
    )
    fixture = crypto_bridge(tmp_path, eth=True)
    plan, _, clock = configure_tab(tmp_path, fixture, http, monkeypatch, capsys)
    plan_id = plan["id"]
    eth = next(line["item"] for line in plan["lines"] if line["code"] == "CC.ETHUSDT")
    tab_record(tmp_path, "user", "确认全部", clock.at)
    place_order = http.responses["POST", "/fapi/v1/order"]

    def withdraw_during_btc_order(params):
        if params["symbol"] == "BTCUSDT":
            clock.at += timedelta(seconds=20)
            tab_record(tmp_path, "user", f"模拟撤回 {plan_id} {eth}", clock.at)
            clock.at += timedelta(seconds=20)
        return place_order(params)

    http.responses["POST", "/fapi/v1/order"] = withdraw_during_btc_order

    assert tab_command("approve", plan_id) == 0
    assert [(path, params["symbol"]) for path, params in binance_writes(http)] == [
        ("/fapi/v1/leverage", "BTCUSDT"),
        ("/fapi/v1/order", "BTCUSDT"),
    ]
    results = {row["code"]: row for row in tab_results(capsys)}
    assert results["CC.BTCUSDT"]["state"] == "filled"
    assert (results["CC.ETHUSDT"]["state"], results["CC.ETHUSDT"]["reason"]) == (
        "denied",
        "ray_denied",
    )


def test_standalone_approve_reports_expiry_with_sqlite_writer_lock(
    tmp_path, monkeypatch, capsys
):
    tab = scheduled_mixed_tab(tmp_path, monkeypatch, capsys, setup_lead=132)
    reply_at = tab.opens - timedelta(seconds=125)
    expires = tab.opens - timedelta(seconds=5)
    tab_record(tmp_path, "user", f"只确认第{tab.crypto_number}项", reply_at)
    tab.clock.at = tab.opens - timedelta(seconds=10)
    tab.http.calls.clear()

    services = []

    class TrackingEntry(PaperEntry):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            services.append(self)

    connect = sqlite3.connect

    def connect_without_busy_wait(*args, **kwargs):
        return connect(*args, **(kwargs | {"timeout": 0}))

    from trend_v3 import paper_approval

    monkeypatch.setattr(paper_approval, "PaperEntry", TrackingEntry)
    monkeypatch.setattr(sqlite3, "connect", connect_without_busy_wait)

    with closing(connect(tab.database, timeout=0)) as writer:

        def wait(seconds):
            if not writer.in_transaction:
                assert services[0].late_authorizations
                writer.execute("BEGIN IMMEDIATE")
            tab.clock.at += timedelta(seconds=seconds)
            assert tab.clock.at <= expires

        monkeypatch.setattr(paper_cli, "sleep_open", wait)

        assert tab_command("approve", tab.plan["id"]) == 0
        assert writer.in_transaction
        with closing(connect(tab.database, timeout=0)) as probe:
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                probe.execute("BEGIN IMMEDIATE")

    assert tab.clock.at == expires
    assert tab.http.calls == []
    assert not services[0].late_authorizations
    outputs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    [result] = [output for output in outputs if output.get("results")]
    assert result["ledger_unverified"] is True
    [outcome] = result["results"]
    assert (outcome["code"], outcome["state"], outcome["reason"]) == (
        "CC.BTCUSDT",
        "skipped",
        "late_dispatch_deadline",
    )


@pytest.mark.parametrize("btc_entry", ["90000.15454545", "80000"])
def test_crypto_holdings_projection_report_html_rounding_and_restart_readback(
    tmp_path, monkeypatch, capsys, btc_entry
):
    started = NOW.replace(hour=8, minute=29, second=58)
    fixture = crypto_bridge(tmp_path, eth=True, stock=True, cutoff=started)
    root, _, revision, *_ = fixture
    http = demo_execution_http(eth=True)
    fill_orders(
        http,
        {
            "BTCUSDT": (62001, "0.0022", "198.00034"),
            "ETHUSDT": (62002, "0.066", "198.000"),
        },
    )
    positions_on_fill(
        http,
        {
            "BTCUSDT": ("0.0022", btc_entry, "1.25"),
            "ETHUSDT": ("-0.066", "3000", "-2.50"),
        },
    )
    plan, database, clock = configure_tab(
        tmp_path,
        fixture,
        http,
        monkeypatch,
        capsys,
        sdk=FilledOpenD(),
        now=started,
    )
    advance_to_us_open(monkeypatch, clock)
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("cycle", plan["id"]) == 0
    positions = position_bodies(database)
    rounded = btc_entry == "90000.15454545"
    btc = positions["CC.BTCUSDT"]
    assert btc["attribution_verified"] is rounded
    if rounded:
        assert btc["quantity"] == "0.0022"
        assert btc["unrealized_pnl"] == "1.25"
    else:
        assert btc["quantity"] is btc["average_entry"] is btc["unrealized_pnl"] is None
    eth = positions["CC.ETHUSDT"]
    assert (eth["attribution_verified"], eth["quantity"], eth["unrealized_pnl"]) == (
        True,
        "-0.066",
        "-2.5",
    )

    scope = scheduled_scope(tmp_path, root, DAY, NATIVE_SESSION)
    reopened = PaperEntry(database, paper_cli.OfflineBroker(), scope)
    with transaction(database) as store:
        holdings = reopened.read_status(store, clock.at, verified_holdings=True)[
            "holdings"
        ]
    assert {row["code"] for row in holdings["positions"]} == (
        {"CC.BTCUSDT", "CC.ETHUSDT", "US.ABC"} if rounded else {"CC.ETHUSDT", "US.ABC"}
    )

    manifest = refresh_report(root, DAY, RELEASE, clock.at)
    assert manifest["presentation"] == DECOUPLED_PRESENTATION
    assert "manual_snapshot" not in manifest
    info = json.loads((revision / "report-verification.json").read_bytes())
    reader = root / "reports" / f"{DAY}.html"
    display = reader.read_bytes()
    assert verified_display(root, info, manifest=manifest) == display
    universal = render_holdings(holdings, date.fromisoformat(DAY), info["revision"])
    for html in (display.decode(), universal):
        crypto = re.search(r"<h3>加密货币</h3><table>.*?</table>", html, re.DOTALL)
        stocks = re.search(r"<h3>美股</h3><table>.*?</table>", html, re.DOTALL)
        assert crypto and stocks and crypto.start() < stocks.start()
        assert "ETHUSDT</td><td>−0.066 ETH</td><td>3,000.00 USDT" in crypto[0]
        assert "−2.50 USDT" in crypto[0]
        assert "ABC</td><td>100 股" in stocks[0]
        if rounded:
            assert "BTCUSDT</td><td>0.0022 BTC</td><td>90,000.15 USDT" in crypto[0]
            assert "+1.25 USDT" in crypto[0]
        else:
            assert "BTCUSDT" not in crypto[0]
    assert (
        refresh_report(root, DAY, RELEASE, clock.at + timedelta(seconds=1)) == manifest
    )
    assert verified_display(root, info) == reader.read_bytes() == display
