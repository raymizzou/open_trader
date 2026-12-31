"""#764 checks using recorded board text and isolated simulation brokers."""

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_held_exit
from test_held_exit import delivery_host  # noqa: F401
from test_interactive_notify import CardHTTP, FeishuHTTP, make_notifier
from test_paper_approval import approval_case, request_for, service_wave_case
from test_paper_crypto_exec import FilledOpenD, binance_writes, fill_orders
from test_paper_entry import DAY, OPEN

SERVICE = Path(__file__).resolve().parents[1]
REPLAY_DAY = "2026-12-28"
STOCKS = [
    "603233.SH", "300979.SZ", "000568.SZ", "600066.SH",
    "600000.SH", "000333.SZ", "000429.SZ", "001872.SZ",
]


def items(report):
    return {item["code"]: item for item in report["items"]}


@pytest.fixture(scope="module")
def december_28_replay(tmp_path_factory):
    """Use #754's publisher and click path with later synthetic board reads."""
    work = tmp_path_factory.mktemp("unified-class-replay")
    home = work / "home"
    config = home / ".config/trend-animals"
    pin = "a" * 40
    service = config / "skill-releases" / pin / "services/trend_v3"
    for directory in ("src", "report_entry", ".agents/skills"):
        shutil.copytree(SERVICE / directory, service / directory)
    shutil.copyfile(SERVICE.parents[1] / "纪律.md", service.parents[1] / "纪律.md")
    (config / "daily-state").mkdir(mode=0o700)
    config.chmod(0o700)
    for script in (SERVICE / "host").glob("daily_*.py"):
        shutil.copyfile(script, config / script.name)
    (config / "daily_release.py").write_text(
        f"from pathlib import Path\nPIN = {pin!r}\nPRIVATE_ENTRY_PIN = None\n"
        f"SPACE_ID = 'sp0'\nSERVICE_ROOT = Path({str(service)!r})\n"
    )
    (config / "daily_release.py").chmod(0o600)

    raw = json.loads((SERVICE / "host/replay_days/2026-12-28.json").read_text())
    board = [e for e in raw["submissions"] if e["kind"] == "board_observations"][-1]
    classes = {"老登资产代表", "BTC"}
    for hour in (11, 12):
        at = f"{REPLAY_DAY}T{hour}:02:10+08:00"
        header = "11:00" if hour == 11 else "11:05"
        payload = board["payload"] | {
            "observed_at": at,
            "page_timestamp": f"12/28 {header}",
            "page_time_iso": f"{REPLAY_DAY}T{header}:00+08:00",
        }
        if hour == 11:
            payload.update(page_indicator="flashing_yellow")
            payload["rows"] = [
                row | {"indicator": "flashing_yellow"}
                if row["name"] in classes else row for row in payload["rows"]
            ]
        else:
            payload["rows"] = [
                row for row in payload["rows"] if row["name"] not in classes
            ]
            payload["header_count"] = len(payload["rows"])
        raw["submissions"].append(board | {"observed_at": at, "payload": payload})
    saved = work / f"{REPLAY_DAY}.json"
    saved.write_text(json.dumps(raw, ensure_ascii=False))
    output = work / "points.jsonl"
    case = {"id": "E1", "trade": {
        "at": f"{REPLAY_DAY}T12:04+08:00", "codes": [*STOCKS, "0300.HK"],
        "deny": ["600000.SH"], "quantity": 2000,
        "fraction": "0.02", "observe_only": ["0300.HK"],
        "pending_exit_codes": ["CC.SOLUSDT"],
    }}
    script = SERVICE / "host/replay.py"
    boot = """
import os, runpy, sys
from pathlib import Path

os.umask(0o077)
script, saved, pin, day, cases, output = sys.argv[1:]
host = Path(script).parent
sys.path.insert(0, str(host))
from replay_held import play

play(host / 'replay_held.json', pin, Path(output).with_name('held.jsonl'),
     opening_only=True)
runpy.run_path(script)['replay_worker'](saved, pin, day, cases, output)
"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", boot, script, saved, pin, REPLAY_DAY,
         json.dumps([case]), output],
        env={"HOME": str(home), "PATH": os.defpath, "TZ": "Asia/Taipei",
             "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True, text=True, timeout=90, check=False,
    )
    assert result.returncode == 0, result.stderr
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert rows[-1] == {"complete": True}
    return {row["at"]: row for row in rows[1:-1]}, case


def test_e1_recorded_stock_class_keeps_plan_and_feishu_cards(december_28_replay):
    from runpy import run_path

    points, case = december_28_replay
    for checkpoint in ("10:06", "11:04", "12:04"):
        point = points[f"{REPLAY_DAY}T{checkpoint}+08:00"]
        assert not point["errors"], point
        assert all(s["accepted"] for s in point["submissions"]), point["submissions"]
        assert set(STOCKS) <= set(point["openable"]["老登资产代表"])
    trade = points[case["trade"]["at"]]["trades"]["E1"]
    check_trade = run_path(str(SERVICE / "host/replay.py"))["check_trade"]
    assert check_trade(case["trade"], trade) is None


def test_e2_recorded_btc_retains_its_completed_reading(december_28_replay):
    points, _ = december_28_replay
    for checkpoint in ("10:06", "11:04", "12:04"):
        point = points[f"{REPLAY_DAY}T{checkpoint}+08:00"]
        assert not point["errors"], point
        assert all(s["accepted"] for s in point["submissions"]), point["submissions"]
        assert "BTC" in point["completed"], point["submissions"]


@pytest.mark.parametrize("stock_class_ready", [True, False])
def test_e3_btc_orders_while_futu_is_down_and_stock_joins_after_recovery(
    tmp_path, monkeypatch, stock_class_ready,
):
    from trend_v3 import paper_approval

    now = SimpleNamespace(at=OPEN - timedelta(minutes=10))
    sdk = FilledOpenD()
    service, _, http = approval_case(
        tmp_path, stock=True, eth=True, sdk=sdk, cutoff=now.at, clock=lambda: now.at,
    )
    readiness = {
        "wave_ready": True, "openings_ready": True,
        "ready_classes": ["Verified board group"], "waiting_classes": [],
        "pending_drill_classes": ["Short crypto"],
    }
    monkeypatch.setattr(paper_approval, "wave_readiness", lambda *_: readiness.copy())
    snapshot = sdk.get_market_snapshot
    outages = []

    def unavailable(**params):
        outages.append(params)
        return -1, "synthetic broker disconnected"

    monkeypatch.setattr(sdk, "get_market_snapshot", unavailable)
    first = service.inspect_report(DAY)
    feishu = CardHTTP()
    notifier = make_notifier(tmp_path, feishu, request_json=feishu.request)
    assert notifier.notify_if_needed(first, now=now.at) == "om_1"
    btc = items(first)["CC.BTCUSDT"]
    assert btc["state"] == "actionable"
    stock = items(first)["US.ABC"]
    assert stock["state"] == "actionable" and stock["approve_token"]
    assert outages == []
    fill_orders(http, {"BTCUSDT": (62101, btc["quantity"], "198")})
    decision = service.decide(**request_for(btc, first))
    assert decision["item"]["state"] == "filled"
    assert [p for p, _ in binance_writes(http)].count("/fapi/v1/order") == 1
    requests = len(outages)
    now.at += timedelta(seconds=10)
    waiting = service.inspect_report(DAY)
    assert waiting["plan_id"] == first["plan_id"]
    notifier.notify_if_needed(waiting, now=now.at)
    assert len(feishu.messages) == 1
    assert len(outages) == requests
    now.at += timedelta(seconds=50)
    if not stock_class_ready:
        readiness.update(
            openings_ready=False, ready_classes=[],
            pending_drill_classes=["Short crypto", "Verified board group"],
        )
        assert service.inspect_report(DAY)["plan_id"] == first["plan_id"]
        assert len(outages) == requests
        return
    unchanged = service.inspect_report(DAY)
    assert len(outages) == requests == 0
    assert unchanged["plan_id"] == first["plan_id"]
    notifier.notify_if_needed(unchanged, now=now.at)
    assert len(feishu.messages) == 1
    request = request_for(items(unchanged)["US.ABC"], unchanged)
    failed = service.decide(**request)["item"]
    assert failed["state"] == "actionable" and failed["reason"] == (
        "reference_price_unverified"
    )
    assert failed["approve_token"] != request["signature"]
    assert len(outages) == 1 and sdk.writes == []
    monkeypatch.setattr(sdk, "get_market_snapshot", snapshot)
    now.at += timedelta(minutes=1)
    recovered = service.inspect_report(DAY)
    assert items(recovered)["US.ABC"]["state"] == "actionable"
    assert items(recovered)["CC.BTCUSDT"]["order_id"] == "62101"
    notifier.notify_if_needed(recovered, now=now.at)
    assert len(feishu.messages) == 1 and feishu.patches
    decision = service.decide(**request_for(items(recovered)["US.ABC"], recovered))
    assert decision["item"]["state"] in {"active", "filled"}
    assert [row["code"] for row in sdk.writes] == ["US.ABC"]
    assert [p for p, _ in binance_writes(http)].count("/fapi/v1/order") == 1


def test_e4_first_binance_order_does_not_read_live_mark_price(tmp_path):
    from trend_v3.paper_futu import BrokerUnavailable

    service, _, http = approval_case(tmp_path)
    inspection = service.inspect_report(DAY)
    bitcoin = items(inspection)["CC.BTCUSDT"]
    fill_orders(http, {"BTCUSDT": (62101, bitcoin["quantity"], "198")})

    def no_mark(_params):
        raise BrokerUnavailable("synthetic mark price outage")

    http.responses["GET", "/fapi/v1/premiumIndex"] = no_mark
    markets = http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"]
    market = next(row for row in markets if row["symbol"] == "BTCUSDT")
    minimum = next(
        row for row in market["filters"] if row["filterType"] == "MIN_NOTIONAL"
    )
    minimum["notional"] = "unavailable"
    before = len(http.calls)
    request = request_for(bitcoin, inspection)
    assert service.decide(**request)["item"]["state"] == "filled"
    assert service.decide(**request)["idempotent"]
    assert [path for path, _ in binance_writes(http)].count("/fapi/v1/order") == 1
    assert not any(row[1] == "/fapi/v1/premiumIndex" for row in http.calls[before:])


def test_e3_recovering_stock_keeps_frozen_btc_during_its_own_quote_outage(
    tmp_path, monkeypatch,
):
    from trend_v3.paper_futu import BrokerUnavailable

    now = SimpleNamespace(at=OPEN - timedelta(minutes=5))
    sdk = FilledOpenD()
    service, _, http = approval_case(
        tmp_path, stock=True, sdk=sdk, cutoff=now.at, clock=lambda: now.at,
    )
    with monkeypatch.context() as outage:
        outage.setattr(sdk, "get_market_snapshot", lambda **_: (-1, "unavailable"))
        first = service.inspect_report(DAY)
    bitcoin = items(first)["CC.BTCUSDT"]
    assert bitcoin["state"] == "actionable" and not sdk.writes

    def no_mark(_params):
        raise BrokerUnavailable("synthetic mark price outage")

    http.responses["GET", "/fapi/v1/premiumIndex"] = no_mark
    now.at += timedelta(minutes=1)
    second = service.inspect_report(DAY)
    assert items(second)["US.ABC"]["state"] == "actionable"
    retained = items(second)["CC.BTCUSDT"]
    assert (retained["item_id"], retained["quantity"], retained["state"]) == (
        bitcoin["item_id"], bitcoin["quantity"], "actionable",
    )
    fill_orders(http, {"BTCUSDT": (62101, retained["quantity"], "198")})
    assert service.decide(**request_for(retained, second))["item"]["state"] == "filled"
    assert [path for path, _ in binance_writes(http)].count("/fapi/v1/order") == 1


def test_e3_hk_source_accepts_one_prefix_and_missing_hkd(tmp_path, monkeypatch, capsys):
    from test_paper_approval import new_hk_wave_edition
    from test_paper_entry import paper_settings

    from trend_v3.kelly_paper_source import FrozenReport
    from trend_v3.kelly_report import _opening_label
    from trend_v3.paper_futu import FutuPaperBroker

    now = datetime.fromisoformat(f"{DAY}T10:00:00+08:00")
    case = service_wave_case(tmp_path, monkeypatch, capsys, at=now, make_plan=False)
    service = case.service
    case.wave.classes.append("港股")
    new_hk_wave_edition(tmp_path, service, now, code="0005.HK", currency=None)
    sdk = FilledOpenD(market="HK", lot=100)

    def broker():
        settings = paper_settings()
        settings["accounts"]["paper-us"].update(trade_market="HK", currency="HKD")
        return FutuPaperBroker(settings, sdk=sdk,
                               clock=lambda: case.clock.now)

    monkeypatch.setattr(service, "broker_factory", broker)
    report_view = service.inspect_report(DAY)
    [item] = report_view["items"]
    assert (item["code"], item["state"]) == ("HK.00005", "actionable")
    assert item.get("quantity") is None and item["approved_fraction"] == "0.02"
    filled = service.decide(**request_for(item, report_view))["item"]
    assert (filled["state"], filled["quantity"]) == ("filled", 100)
    [order] = sdk.writes
    assert (order["code"], order["qty"], order["order_type"]) == (
        "HK.00005", 100, "MARKET",
    )
    [line] = service._current(DAY)[0]["lines"]
    directory = service.evidence / DAY / "v03"
    report = FrozenReport(*(json.loads((directory / name).read_bytes()) for name in (
        "reader-projection.json", "selection-evidence.json", "report-verification.json",
    )))
    assert _opening_label(report, line, service.evidence)[2] == "0005.HK"


@pytest.mark.parametrize(("action", "side"), [("entry", "BUY"), ("exit-long", "SELL")])
@pytest.mark.parametrize("reply", ["explicit-refusal", "timeout", "expired"])
def test_e4_market_rejection_never_places_a_second_order(action, side, reply):
    from trend_v3.paper_futu import BrokerUnavailable, FutuPaperBroker

    clock = SimpleNamespace(at=OPEN)
    deadline = OPEN + timedelta(minutes=10)
    calls, quotes = [], []

    def place(**params):
        calls.append(params)
        if reply == "timeout":
            raise TimeoutError
        if reply == "expired":
            clock.at = deadline
        return -1, "该账户不支持市价单"

    broker = FutuPaperBroker(
        {"port": 11111}, sdk=SimpleNamespace(), clock=lambda: clock.at,
    )
    broker.route = lambda line, **_: (SimpleNamespace(place_order=place), {}, None)
    broker.parameters = lambda account: {}
    broker.planning_quote = lambda *args, **kwargs: quotes.append((args, kwargs))
    line = {"code": "US.ABC", "direction": "long", "action": action}
    if action == "entry":
        line["approved_fraction"] = "0.02"
    if reply == "timeout":
        with pytest.raises(TimeoutError):
            broker.place_market(line, 100, "synthetic-order", deadline=deadline)
    elif action == "entry":
        assert broker.place_market(line, 100, "synthetic-order", deadline=deadline) == {
            "state": "unknown", "reason": "market_order_unsupported",
        }
    else:
        with pytest.raises(BrokerUnavailable, match="OpenD request failed"):
            broker.place_market(line, 100, "synthetic-order", deadline=deadline)
    assert quotes == []
    assert [(o["order_type"], o["trd_side"], o["price"]) for o in calls] == [
        ("MARKET", side, 0),
    ]


@pytest.fixture
def preopen_buy(tmp_path, monkeypatch):
    now = SimpleNamespace(at=OPEN - timedelta(minutes=10))
    sdk = FilledOpenD()
    service, _, _ = approval_case(
        tmp_path, stock=True, sdk=sdk, cutoff=now.at, clock=lambda: now.at,
    )
    report = service.inspect_report(DAY)
    request = request_for(items(report)["US.ABC"], report)
    monkeypatch.setattr(
        sdk, "get_market_state",
        lambda **_: (0, [{"code": "US.ABC", "market_state": "WAITING_OPEN"}]),
    )
    return now, sdk, service, request


def test_e4_preopen_buy_survives_new_service_and_broken_funds(
    preopen_buy, monkeypatch,
):
    from trend_v3.paper_approval import ApprovalService

    now, sdk, previous, request = preopen_buy
    service = ApprovalService(
        previous.config, previous.signer,
        broker_factory=previous.broker_factory, clock=lambda: now.at,
    )
    monkeypatch.setattr(sdk, "accinfo_query", lambda **_: (-1, "unavailable"))
    monkeypatch.setattr(sdk, "acctradinginfo_query", lambda **_: (-1, "unavailable"))
    monkeypatch.setattr(sdk, "get_market_snapshot", lambda **_: (-1, "unavailable"))
    item = service.decide(**request)["item"]
    assert item["state"] == "actionable" and item["reason_text"]
    assert item["approve_token"] != request["signature"]
    assert not sdk.writes
    assert service.decide(**request)["idempotent"] is True
    now.at = OPEN
    assert service.dispatch_due_openings(DAY) == []
    assert not sdk.writes


def test_e4_expiry_after_futu_market_refusal_closes_the_old_card(
    preopen_buy, monkeypatch,
):
    now, sdk, service, request = preopen_buy

    def refuse(**order):
        sdk.writes.append(order)
        now.at += timedelta(minutes=10)
        return -1, "该账户不支持市价单"

    monkeypatch.setattr(sdk, "place_order", refuse)
    item = service.decide(**request)["item"]
    [order] = sdk.writes
    assert order["order_type"] == "MARKET"
    assert item["state"] == "unknown" and item["reason_text"] == "富途不支持市价单"
    assert "approve_token" not in item and item["submitted_at"]
    replayed = service.decide(**request)
    assert replayed["idempotent"] is True
    current = replayed["item"]
    assert current["state"] == "unknown"
    assert "approve_token" not in current and "deny_token" not in current
    assert service.dispatch_due_openings(DAY) == [] and len(sdk.writes) == 1


def test_e4_expiry_before_binance_transport_does_not_report_submission(
    tmp_path, monkeypatch,
):
    from trend_v3.paper_binance import BinanceDemoBroker

    now = SimpleNamespace(at=OPEN)
    service, _, http = approval_case(tmp_path, clock=lambda: now.at)
    inspection = service.inspect_report(DAY)
    bitcoin = items(inspection)["CC.BTCUSDT"]
    place = BinanceDemoBroker.place_market

    def expire_before_transport(broker, line, quantity, token, *, deadline, on_submit):
        def stamp(at):
            on_submit(at)
            now.at = deadline

        return place(broker, line, quantity, token, deadline=deadline, on_submit=stamp)

    monkeypatch.setattr(BinanceDemoBroker, "place_market", expire_before_transport)
    item = service.decide(**request_for(bitcoin, inspection))["item"]
    assert item["state"] == "blocked" and not item.get("submitted_at")
    assert all(path != "/fapi/v1/order" for path, _ in binance_writes(http))


@pytest.mark.parametrize("unsupported", [False, True])
def test_e4_preopen_exit_checks_inventory_and_sends_once(
    tmp_path, monkeypatch, capsys, unsupported, delivery_host,  # noqa: F811
):
    from contextlib import closing
    from sqlite3 import connect

    from test_paper_crypto_exit import prepare_exits, publish_fixture

    from trend_v3.interactive_web import Supervisor
    from trend_v3.paper_approval import ApprovalStaleError

    root, live, sdk = test_held_exit.next_day_held_launch(tmp_path, monkeypatch, capsys)
    day = test_held_exit.DAY
    clock = SimpleNamespace(at=datetime.fromisoformat(f"{day}T08:05:00+08:00"))
    sdk.positions[0]["can_sell_qty"] = 100
    sdk.snapshot_time = f"{test_held_exit.DATA_DAY} 15:00:00"
    test_held_exit.use_calendar_response(sdk, monkeypatch)
    publish_fixture(tmp_path, prepare_exits(root, clock.at, "v03", []))
    service = test_held_exit.held_approval_service(tmp_path, root, clock)
    supervisor = Supervisor(service, startup_pin="fixture")
    funds = sdk.accinfo_query
    sdk.accinfo_query = lambda **_: (-1, "fixture disconnected")
    supervisor._start_position_refresh(clock.at)
    failed = supervisor.position_workers["futu"]
    failed.join(2)
    clock.at += timedelta(minutes=10) - timedelta(seconds=1)
    supervisor._start_position_refresh(clock.at)
    assert supervisor.position_workers["futu"] is failed
    sdk.accinfo_query = funds
    clock.at += timedelta(seconds=1)
    supervisor._start_position_refresh(clock.at)
    assert supervisor.position_workers["futu"] is not failed
    supervisor.position_workers["futu"].join(2)
    with closing(connect(service.database)) as ledger:
        assert ledger.execute("SELECT MAX(as_of) FROM position_history").fetchone() == (
            clock.at.isoformat(),
        )
    clock.at += timedelta(seconds=1)
    test_held_exit.publish_exit_edition(
        tmp_path, root, live, clock.at, [], delivery_host, monkeypatch, revision="v04",
        formal_calendar_required=True, cn_calendar=test_held_exit.cn_builtin_calendar(),
        code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH", temperature="平",
    )
    report = service.inspect_report(day)
    [item] = report["items"]
    assert item["is_exit"] and item["is_preopen"]
    monkeypatch.setattr(
        sdk, "get_market_state",
        lambda **_: (0, [{"code": "SH.699998", "market_state": "WAITING_OPEN"}]),
    )
    monkeypatch.setattr(sdk, "get_market_snapshot", lambda **_: (-1, "unavailable"))
    if unsupported:
        def refuse(**order):
            sdk.writes.append(order)
            return -1, "不支持市价单"

        monkeypatch.setattr(sdk, "place_order", refuse)
    request = request_for(item, report)
    result = service.decide(**request)["item"]
    assert [(o["trd_side"], o["qty"]) for o in sdk.writes] == [
        ("BUY", 100), ("SELL", 100),
    ], result.get("reason")
    assert sdk.writes[-1]["order_type"] == "MARKET"
    if unsupported:
        assert result["state"] == "unknown" and "approve_token" not in result
        assert result["reason"] == "broker_receipt_unverified"
        assert result["reason_text"] == "未核实券商回执"
    else:
        assert result["state"] in {"active", "filled"}
    try:
        duplicate = service.decide(**request)
    except ApprovalStaleError:
        # A completed position may retire the plan before the repeated click.
        assert not service.inspect_report(day)["items"] or not any(
            item.get("approve_token") for item in service.inspect_report(day)["items"]
        )
    else:
        assert duplicate["idempotent"] is True
    clock.at = clock.at.replace(hour=9, minute=30)
    assert service.dispatch_due_openings(day) == []
    assert len(sdk.writes) == 2


def test_e4_order_notification_reports_known_unsent_once(
    tmp_path, preopen_buy, monkeypatch,
):
    now, sdk, service, request = preopen_buy
    feishu = FeishuHTTP()
    notifier = make_notifier(tmp_path, feishu)
    notifier.notify_orders(service.inspect_report(DAY), now=now.at)
    monkeypatch.setattr(sdk, "get_acc_list", lambda **_: (-1, "unavailable"))
    approved = service.decide(**request)
    assert approved["item"]["state"] == "actionable"
    assert approved["item"]["approve_token"] != request["signature"]
    assert not sdk.writes
    inspection = service.inspect_report(DAY)
    stock = items(inspection)["US.ABC"]
    for _ in range(2):
        notifier.notify_orders(inspection, now=now.at)
    [message] = feishu.messages
    assert "没有下单成功" in message["content"]
    assert all(field in message["content"] for field in (
        stock["name"], "US.ABC", "做多",
        stock["reason_text"],
    ))
    assert "数量" not in message["content"]
    assert "已发送委托" not in message["content"]

    now.at = datetime.fromisoformat(stock["closes_at"])
    closed_inspection = service.inspect_report(DAY)
    closed_stock = items(closed_inspection)["US.ABC"]
    assert closed_stock["state"] == "blocked" and "approve_token" not in closed_stock
    assert closed_stock["reason"] == stock["reason"]
    late_feishu = FeishuHTTP()
    late_notifier = make_notifier(tmp_path, late_feishu)
    for _ in range(2):
        late_notifier.notify_orders(closed_inspection, now=now.at)
    [late_message] = late_feishu.messages
    assert late_message["uuid"] == message["uuid"]
    assert "没有下单成功" in late_message["content"]
    assert stock["reason_text"] in late_message["content"]
    assert sdk.writes == []


def test_e4_order_notification_reports_sent_then_filled_once(tmp_path, preopen_buy):
    now, sdk, service, request = preopen_buy
    from test_paper_entry import OpenD

    # Use the retained fake SDK's pending order response until the market opens.
    sdk.place_order = OpenD.place_order.__get__(sdk)
    feishu = FeishuHTTP()
    notifier = make_notifier(
        tmp_path, feishu, post_json=feishu.post, inspect_report=service.inspect_report,
    )
    assert service.decide(**request)["item"]["state"] == "active"
    stock = items(service.inspect_report(DAY))["US.ABC"]
    for _ in range(2):
        notifier.notify_orders(service.inspect_report(DAY), now=now.at)
    [sent] = feishu.messages
    assert "已发送委托" in sent["content"] and "已成交" not in sent["content"]
    assert all(field in sent["content"] for field in (
        stock["name"], "US.ABC", "做多", f"数量 {stock['quantity']}",
    ))
    [order] = sdk.writes
    assert order["code"] == "US.ABC"
    now.at = OPEN + timedelta(seconds=1)
    sdk.history = [order | {
        "order_id": "paper-a", "order_status": "FILLED_ALL",
        "dealt_qty": order["qty"], "dealt_avg_price": "20",
    }]
    assert service.reconcile_active_orders(DAY)
    for _ in range(2):
        notifier.notify_orders(service.inspect_report(DAY), now=now.at)
    _, filled = feishu.messages
    assert "已成交" in filled["content"] and "已发送委托" not in filled["content"]
    assert all(field in filled["content"] for field in (
        stock["name"], "US.ABC", "做多", f"数量 {stock['quantity']}", "成交均价 20",
    ))
    make_notifier(
        tmp_path, feishu, post_json=feishu.post, inspect_report=service.inspect_report,
    ).notify_orders(
        service.inspect_report(DAY), now=now.at
    )
    assert [row["uuid"] for row in feishu.messages] == [
        sent["uuid"], filled["uuid"],
    ] * 2
    assert service.dispatch_due_openings(DAY) == [] and len(sdk.writes) == 1



@pytest.mark.parametrize("fill_after_midnight", [False, True])
def test_order_notices_survive_report_revision(
    tmp_path, preopen_buy, fill_after_midnight,
):
    from test_interactive_notify import decision_buttons
    from test_paper_crypto_exit import prepare_exits, publish_fixture
    from test_paper_entry import OpenD

    from trend_v3.interactive_web import Supervisor, report_days

    now, sdk, service, request = preopen_buy
    sdk.place_order = OpenD.place_order.__get__(sdk)
    original = service.inspect_report(DAY)
    stock = items(original)["US.ABC"]
    assert stock.get("quantity") is None
    feishu = CardHTTP()
    notifier = make_notifier(
        tmp_path, feishu, request_json=feishu.request,
        inspect_report=service.inspect_report,
    )

    def maintain():
        supervisor = Supervisor(service, startup_pin="fixture", notifier=notifier)
        supervisor.maintenance_wake.wait = lambda _: supervisor.stop()
        supervisor._maintain()

    if fill_after_midnight:
        assert notifier.notify_if_needed(original, now=now.at) == "om_1"
    assert service.decide(**request)["item"]["state"] == "active"
    [order] = sdk.writes
    if fill_after_midnight:
        maintain()
        assert sum("已发送委托" in row["content"] for row in feishu.messages) == 1

    now.at += timedelta(minutes=1)
    publish_fixture(
        tmp_path, prepare_exits(service.config.data_root, now.at, "v03", []),
    )
    newer = service.inspect_report(DAY)
    assert newer["revision"] == "v03"
    assert stock["item_id"] not in {item.get("item_id") for item in newer["items"]}
    assert not any(item["code"] == "US.ABC" for item in newer["items"])

    if fill_after_midnight:
        maintain()
        [retained] = notifier.store.sent_parts(DAY)
        assert (retained["feishu_message_id"], retained["revision"]) == ("om_1", "v03")
        [card] = [
            card for message, card in feishu.patches
            if message == "om_1" and "v03" in card["header"]["title"]["content"]
        ]
        [receipt] = [
            row["content"]
            for row in card["elements"] if "US.ABC" in row.get("content", "")
        ]
        assert "已提交" in receipt
        assert not decision_buttons(card)
        now.at = OPEN + timedelta(hours=3)
        assert DAY not in report_days(service, now.at)
    else:
        now.at = OPEN + timedelta(seconds=1)
    sdk.history = [order | {
        "order_id": "paper-a", "order_status": "FILLED_ALL",
        "dealt_qty": order["qty"], "dealt_avg_price": "20",
    }]
    maintain()
    posted = len(feishu.messages)
    maintain()
    assert len(feishu.messages) == posted
    notices = [
        row["content"] for row in feishu.messages
        if "已发送委托" in row["content"] or "已成交" in row["content"]
    ]
    sent, filled = notices
    assert "已发送委托" in sent and "已成交" in filled
    assert stock["name"] != stock["code"]
    for notice in notices:
        assert all(value in notice for value in (
            stock["name"], "US.ABC", "做多", f"数量 {int(order['qty'])}",
        ))
    assert "成交均价 20" in filled
    assert sdk.writes == [order]


@pytest.mark.parametrize("delay", [timedelta(minutes=9), timedelta(minutes=10)])
def test_e4_click_expires_in_feishu_worker_and_sends_failure_notice(
    tmp_path, preopen_buy, delay,
):
    from dataclasses import replace

    from test_feishu_ws import ack_toast, action_frame
    from test_interactive_notify import CardHTTP

    from trend_v3.feishu_ws import FeishuCardActionHandler

    now, sdk, service, request = preopen_buy
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    feishu = CardHTTP()
    notifier = make_notifier(
        tmp_path,
        feishu,
        request_json=feishu.request,
        inspect_report=service.inspect_report,
    )
    assert notifier.notify_if_needed(service.inspect_report(DAY), now=now.at) == "om_1"
    initial = len(feishu.messages)
    stock = items(service.inspect_report(DAY))["US.ABC"]

    def advance(ack):
        assert ack_toast(ack)["type"] == "info"
        now.at += delay

    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(request), advance)
        assert handler.wait_idle()
    if delay == timedelta(minutes=10):
        assert sdk.writes == []
        [note] = feishu.messages[initial:]
        assert all(field in note["content"] for field in (
            "没有下单成功", stock["name"], "US.ABC", "做多",
            "过期",
        ))
        assert "数量" not in note["content"]
    else:
        assert len(sdk.writes) == 1
        assert len(feishu.messages) == initial


def test_e3_futu_connection_has_a_bounded_wait_and_closes_a_late_context(monkeypatch):
    from threading import Event

    from trend_v3 import paper_futu

    entered, release, closed = Event(), Event(), Event()

    def connect(**_):
        entered.set()
        assert release.wait(5)
        return SimpleNamespace(close=closed.set)

    def unexpected_connect(**_):
        pytest.fail("a second constructor was attempted after the timeout")

    monkeypatch.setattr(paper_futu, "CONNECT_TIMEOUT", 0.2)
    broker = paper_futu.FutuPaperBroker(
        {"port": 11111}, sdk=SimpleNamespace(
            OpenQuoteContext=connect, OpenSecTradeContext=unexpected_connect,
        ),
    )
    try:
        with pytest.raises(paper_futu.BrokerUnavailable, match="connection timed out"):
            broker.planning_quote("get_market_snapshot", code_list=["US.ABC"])
        assert entered.is_set()
        with pytest.raises(paper_futu.BrokerUnavailable, match="connection timed out"):
            broker.context({"category": "securities", "trade_market": "US"})
    finally:
        release.set()
    assert closed.wait(5)


def test_e3_futu_connection_deadline_starts_with_each_constructor(monkeypatch):
    from trend_v3 import paper_futu

    clock = SimpleNamespace(at=0)
    monkeypatch.setattr(paper_futu, "monotonic", lambda: clock.at)
    quote = SimpleNamespace(get_market_snapshot=lambda **_: (0, [{"code": "US.ABC"}]))
    trade = object()
    broker = paper_futu.FutuPaperBroker(
        {"port": 11111}, sdk=SimpleNamespace(
            OpenQuoteContext=lambda **_: quote, OpenSecTradeContext=lambda **_: trade,
        ),
    )
    assert broker.planning_quote("get_market_snapshot", code_list=["US.ABC"]) == [
        {"code": "US.ABC"},
    ]
    clock.at += 21
    assert broker.context({"category": "securities", "trade_market": "US"}) is trade
