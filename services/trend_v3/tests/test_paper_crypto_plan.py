"""Offline daily report contracts for Binance Demo perpetual plans."""

import json
from datetime import datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest
from test_paper_binance import account_http, demo_broker, symbol_info
from test_paper_entry import (
    DATA_DAY,
    DAY,
    NATIVE_SESSION,
    PlanningOpenD,
    approval,
    frozen_bridge,
    offline_reply,
    paper_settings,
    private_input,
    run_daily_plan,
    save_bridge_fixture,
    session,
    show_plan,
    tab_record,
)

from trend_v3 import paper_cli
from trend_v3.paper_binance import BinanceDemoBroker, binance_route
from trend_v3.paper_broker import CompositePaperBroker, futu_route
from trend_v3.paper_cli import public_plan
from trend_v3.paper_entry import PaperEntry
from trend_v3.paper_facts import late_execution_terms, produce
from trend_v3.paper_futu import BrokerUnavailable, FutuPaperBroker
from trend_v3.paper_store import transaction

NOW = datetime.fromisoformat(f"{DAY}T01:30:00+08:00")
OPENS = f"{DAY}T00:00:00+08:00"
CLOSES = (datetime.fromisoformat(OPENS) + timedelta(days=1)).isoformat()
FOOTER = (
    "加密永续：7×24 计划窗口内有效；当前版本仅生成计划卡片，"
    "暂未启用自动下单（#620 接入后开放）。"
)


def crypto_bridge(home, *, btc=True, eth=False, stock=False, cutoff=NOW):
    specs = []
    if stock:
        specs.append(("ABC", "US", "qualified"))
    if btc:
        specs.append(("BTC-USD", "CRYPTO", "qualified"))
    if eth:
        specs.append(("ETH", "CRYPTO", "qualified"))
    root, live, _, revision, selection = frozen_bridge(home, specs, cutoff_at=cutoff)
    report = json.loads((revision / "reader-projection.json").read_bytes())
    collection = report["collection"]
    if btc or eth:
        collection["target_evidence"]["CRYPTO"]["kind"] = "continuous"
    native_path = revision / "bridge-fixture-native.json"
    native = json.loads(native_path.read_bytes())
    group = report["long"][0]
    if eth:
        asset = group["direct"].pop()
        report["short"] = [group | {"direct": [asset]}]
    for row, record in zip(
        selection["daily_bridge"]["observations"], native["data"], strict=True
    ):
        if row["code"] == "ETH":
            asset.update(market="加密币", instrument_type="crypto spot", currency=None)
            row.update(
                market="加密币",
                instrument_type="crypto spot",
                currency=None,
                direction="short",
                projection_path="/short/0/direct/0",
            )
            record.update(
                asset="加密币",
                trendTemperaturePrev="凉",
                trendTemperatureCurr="寒",
                tickerLabels=["凉转寒"],
            )
            row["facts"]["current"]["value"] = "寒"
            row["facts"]["labels"]["value"] = ["凉转寒"]
        elif row["code"] == "BTC-USD":
            btc_asset = next(
                item for item in group["direct"] if item["code"] == "BTC-USD"
            )
            btc_asset["instrument_type"] = row["instrument_type"] = "spot"
            record["trendTemperaturePrev"] = "温"
        else:
            continue
        location, _ = row["facts"]["current"]["source"].rsplit("#", 1)
        row["facts"]["previous"] = {
            "value": record["trendTemperaturePrev"],
            "source": f"{location}#trendTemperaturePrev",
        }
    save_crypto_bridge(revision, report, selection, native)
    return root, live, revision, report, selection, native


def save_crypto_bridge(revision, report, selection, native):
    path = private_input(revision, "bridge-fixture-native.json", native)
    digest = sha256(path.read_bytes()).hexdigest()
    for row in selection["daily_bridge"]["observations"]:
        row["sources"][0]["sha256"] = digest
    save_bridge_fixture(revision, report, selection)


def market_rules(base, step, minimum, notional, maximum="120"):
    row = symbol_info(symbol=f"{base}USDT", baseAsset=base)
    row["quantityPrecision"] = len(step.partition(".")[2])
    for rule in row["filters"]:
        if rule["filterType"] in {"LOT_SIZE", "MARKET_LOT_SIZE"}:
            rule.update(stepSize=step, minQty=minimum, maxQty=maximum)
        elif rule["filterType"] == "MIN_NOTIONAL":
            rule["notional"] = notional
    return row


def demo_http(*, net="10000", btc_mark="90000", btc_min_notional="50"):
    http = account_http()
    usdt = http.responses["GET", "/fapi/v2/account"]["assets"][0]
    usdt.update(marginBalance=net, availableBalance=net)
    http.responses["GET", "/fapi/v1/exchangeInfo"] = {
        "symbols": [
            market_rules("BTC", "0.0001", "0.0001", btc_min_notional),
            market_rules("ETH", "0.001", "0.001", "20"),
        ],
    }
    http.responses["GET", "/fapi/v1/ticker/price"] = lambda params: {
        "symbol": params["symbol"],
        "price": {"BTCUSDT": "90000", "ETHUSDT": "3000"}[params["symbol"]],
    }
    http.responses["GET", "/fapi/v1/premiumIndex"] = lambda params: {
        "symbol": params["symbol"],
        "markPrice": {"BTCUSDT": btc_mark, "ETHUSDT": "3000"}[params["symbol"]],
    }
    return http


def composite(sdk, http):
    return CompositePaperBroker(
        [
            futu_route(FutuPaperBroker(paper_settings(), sdk=sdk)),
            binance_route(demo_broker(http)),
        ]
    )


def produced_bridge(fixture, broker, *, now=NOW):
    root, _, revision, report, _, _ = fixture
    selection = json.loads((revision / "selection-evidence.json").read_bytes())
    info = json.loads((revision / "report-verification.json").read_bytes())
    return produce(report, selection, info, root / "reports/_evidence", broker, now)


def bridge_plan(fixture, broker, database, *, now=NOW):
    report, facts = produced_bridge(fixture, broker, now=now)
    return PaperEntry(database, broker, session()).plan(report, facts, now=now)


def test_t1_crypto_long_and_short_produce_formal_perpetual_plan_lines(tmp_path):
    fixture = crypto_bridge(tmp_path, eth=True)
    sdk, http = PlanningOpenD(), demo_http()
    plan = public_plan(
        bridge_plan(fixture, composite(sdk, http), tmp_path / "paper.sqlite")
    )
    assert [
        (
            line["code"],
            line["direction"],
            line["quantity"],
            line["notional"],
            line["currency"],
        )
        for line in plan["lines"]
    ] == [
        ("CC.BTCUSDT", "long", "0.0022", "198.0000", "USDT"),
        ("CC.ETHUSDT", "short", "0.066", "198.000", "USDT"),
    ]
    assert not plan["manual"] and not plan["skipped"]
    for line, step in zip(plan["lines"], ("0.0001", "0.001"), strict=True):
        assert {
            key: line[key]
            for key in (
                "product",
                "contract_type",
                "leverage",
                "opens_at",
                "closes_at",
                "timezone",
                "step_size",
            )
        } == {
            "product": "crypto",
            "contract_type": "PERPETUAL",
            "leverage": 1,
            "opens_at": OPENS,
            "closes_at": CLOSES,
            "timezone": "Asia/Taipei",
            "step_size": step,
        }
    assert f"市价 7×24 窗口 {OPENS} 至 {CLOSES} Asia/Taipei" in plan["display"]
    assert plan["display"].count("U本位1x永续合约") == 2
    assert FOOTER in plan["display"]
    assert all(method == "GET" for method, *_ in http.calls)
    assert sdk.quote_calls == sdk.writes == []
    assert sdk.calls == []


@pytest.mark.parametrize(
    ("gap", "reason"),
    [
        ("stale-contradictory-row", None),
        ("stale-t2-target", "market_calendar_unverified"),
        ("missing-proof", "market_calendar_unverified"),
        ("equity-proof", "market_calendar_unverified"),
        ("conflicting-alias", "market_calendar_unverified"),
        ("evening-observation", "platform_close_unverified"),
        ("intraday-update", "platform_close_unverified"),
        ("stale-parent", "parent_market_data_unverified"),
        ("parent-updating", "parent_market_data_unverified"),
        ("forged-qualified-short-without-previous", None),
        ("unknown-missing-short-previous", "observation_unverified"),
        ("unknown", "observation_unverified"),
        ("currency", "currency_unverified"),
        ("lumped-usd", "crypto_route_unverified"),
        ("tradfi", "route_unverified"),
        ("expired", "missed_open"),
    ],
)
def test_crypto_freshness_currency_and_field_gaps_fail_closed(tmp_path, gap, reason):
    short = "short" in gap
    fixture = crypto_bridge(tmp_path, btc=not short, eth=short)
    _, _, revision, report, selection, native = fixture
    collection = report["collection"]
    proof = collection["target_evidence"]["CRYPTO"]
    parent = collection["parent_board"]["groups"][0]
    [row] = selection["daily_bridge"]["observations"]
    [record] = native["data"]
    asset = report[row["direction"]][0]["direct"][0]
    stale = (datetime.fromisoformat(DATA_DAY) - timedelta(days=1)).date().isoformat()
    if gap in {"stale-contradictory-row", "stale-t2-target"}:
        row.update(target_day=stale, actual_day=stale)
        record["asOfDate"] = asset["data_date"] = stale
        if gap == "stale-t2-target":
            collection["targets"]["CRYPTO"] = stale
    elif gap == "missing-proof":
        del collection["target_evidence"]["CRYPTO"]
    elif gap == "equity-proof":
        proof["kind"] = "equity"
    elif gap == "conflicting-alias":
        collection["targets"]["加密币"] = stale
        collection["target_evidence"]["加密币"] = proof | {
            "kind": "equity",
            "sessions": [stale],
        }
    elif gap == "evening-observation":
        record["observed_at"] = f"{DATA_DAY}T23:30:00+08:00"
    elif gap == "intraday-update":
        record["updated_at"] = f"{DATA_DAY}T22:00:00+08:00"
    elif gap == "stale-parent":
        parent["row_date"] = stale
    elif gap == "parent-updating":
        parent["indicator"] = "flashing_yellow"
    elif short:
        del row["facts"]["previous"]
        del record["trendTemperaturePrev"]
        if gap == "unknown-missing-short-previous":
            row.update(
                state="unknown", report_action="none", missing_fields=["previous"]
            )
    elif gap == "unknown":
        row.update(state="unknown", report_action="none", missing_fields=["labels"])
    elif gap == "currency":
        row["currency"] = asset["currency"] = "EUR"
    elif gap == "lumped-usd":
        row["code"] = record["tickerSymbol"] = asset["code"] = "BTCUSD"
    elif gap == "tradfi":
        row["instrument_type"] = asset["instrument_type"] = "crypto_tradfi"
    save_crypto_bridge(revision, report, selection, native)
    sdk, http = PlanningOpenD(), demo_http()
    broker = composite(sdk, http)
    if reason is None:
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            produced_bridge(fixture, broker)
    elif gap == "expired":
        _, facts = produced_bridge(fixture, broker, now=datetime.fromisoformat(CLOSES))
        [route] = facts["daily_bridge_routes"].values()
        assert route["reason"] == reason
        assert "route" not in route
    else:
        plan = bridge_plan(fixture, broker, tmp_path / "paper.sqlite")
        assert plan["lines"] == []
        assert [item["reason"] for item in plan["skipped"]] == [reason]
    assert http.calls == []
    assert sdk.writes == []


@pytest.mark.parametrize(
    ("case", "reason", "label"),
    [
        ("reference", "order_below_minimum_notional", "计划金额低于交易所最小名义额"),
        ("quantity", "order_below_minimum_size", "计划数量低于交易所最小下单量"),
        ("mark", "order_below_minimum_notional", "计划金额低于交易所最小名义额"),
    ],
)
def test_crypto_min_qty_and_min_notional_block_undersized_orders(
    tmp_path,
    case,
    reason,
    label,
):
    eth = case == "quantity"
    fixture = crypto_bridge(tmp_path, btc=not eth, eth=eth)
    http = demo_http(
        net="750" if eth else "1000",
        btc_mark="50000" if case == "mark" else "90000",
        btc_min_notional="15" if case == "mark" else "50",
    )
    if eth:
        http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"][1] = market_rules(
            "ETH", "0.001", "0.01", "0"
        )
    plan = public_plan(
        bridge_plan(
            fixture, composite(PlanningOpenD(), http), tmp_path / "paper.sqlite"
        )
    )
    assert plan["lines"] == []
    assert [row["reason"] for row in plan["skipped"]] == [reason]
    assert label in plan["display"]
    assert all(method == "GET" for method, *_ in http.calls)


@pytest.mark.parametrize(
    "case", ["mixed", "binance-outage", "stock-only", "opend-outage"]
)
def test_mixed_futu_and_binance_plan_and_per_route_fault_isolation(tmp_path, case):
    class OfflineOpenD(PlanningOpenD):
        connections = 0

        def OpenSecTradeContext(self, **address):
            self.connections += 1
            raise OSError("synthetic OpenD outage")

        OpenQuoteContext = OpenSecTradeContext

    sdk = OfflineOpenD() if case == "opend-outage" else PlanningOpenD()
    http = demo_http()
    if case == "binance-outage":
        http.responses["GET", "/fapi/v2/account"] = TimeoutError("offline Demo account")
    now = NOW if case == "opend-outage" else NOW.replace(hour=8)
    fixture = crypto_bridge(
        tmp_path, btc=case != "stock-only", stock=case != "opend-outage", cutoff=now
    )
    plan = public_plan(
        bridge_plan(fixture, composite(sdk, http), tmp_path / "paper.sqlite", now=now)
    )
    assert {
        row["code"]: (row["currency"], row["quantity"]) for row in plan["lines"]
    } == {
        "mixed": {"US.ABC": ("USD", 100), "CC.BTCUSDT": ("USDT", "0.0022")},
        "binance-outage": {"US.ABC": ("USD", 100)},
        "stock-only": {"US.ABC": ("USD", 100)},
        "opend-outage": {"CC.BTCUSDT": ("USDT", "0.0022")},
    }[case], plan["skipped"]
    assert plan["skipped"] == (
        [{"code": "CC.BTCUSDT", "reason": "paper_account_unavailable"}]
        if case == "binance-outage"
        else []
    )
    if case == "mixed":
        stock = next(row for row in plan["lines"] if row["code"] == "US.ABC")
        number = plan["lines"].index(stock) + 1
        assert (
            f"第{number}项 | {stock['item']} | US.ABC | 温转热 做多 | 数量 100 | "
            f"参考价 20 | 估算 2000 USD | 市价 {DAY}T09:30:00-05:00 America/New_York"
        ) in plan["display"]
        assert (
            "开盘前确认，等开盘提交。开盘后在同一市场交易日内确认，通过即时复核后提交。"
        ) in plan["display"]
        assert "U本位1x永续合约" in plan["display"]
        assert FOOTER in plan["display"]
    elif case == "stock-only":
        assert http.calls == []
    elif case == "opend-outage":
        assert sdk.connections == 0
    assert all(method == "GET" for method, *_ in http.calls)
    assert sdk.writes == []


def offline_demo_transport(monkeypatch, http):
    def broker(config, **options):
        return BinanceDemoBroker(config, transport=http, **options)

    monkeypatch.setattr(paper_cli, "BinanceDemoBroker", broker, raising=False)


def demo_settings(home, *, mode=0o600):
    directory = home / ".config/trend-v3/paper-entry"
    directory.mkdir(parents=True, exist_ok=True)
    credentials = private_input(
        directory,
        "binance-demo.json",
        {
            "environment": "SIMULATE",
            "api_key": "offline-key",
            "api_secret": "offline-secret",
        },
    )
    credentials.chmod(mode)
    return {"environment": "SIMULATE", "proxy_url": "http://127.0.0.1:1082"}


@pytest.mark.parametrize("case", ["absent", "disabled", "missing", "insecure", "valid"])
def test_paper_cli_settings_assembly_security_and_unconfigured_fallback(
    tmp_path,
    monkeypatch,
    capsys,
    case,
):
    _, live, _, _, _, _ = crypto_bridge(
        tmp_path, stock=True, cutoff=NOW.replace(hour=8)
    )
    directory = tmp_path / ".config/trend-v3/paper-entry"
    directory.mkdir(parents=True)
    config, http = paper_settings(), demo_http()
    offline_demo_transport(monkeypatch, http)
    for unsafe in (
        {"environment": "REAL"},
        {"base_url": "https://fapi.binance.com"},
        {"proxy_url": "https://127.0.0.1:1082"},
        {"api_key": "inline"},
        {"api_secret": "inline"},
    ):
        with pytest.raises(ValueError):
            paper_cli.build_broker(
                tmp_path,
                config
                | {
                    "binance": {"environment": "SIMULATE", **unsafe},
                },
            )
    if case == "disabled":
        config["binance"] = {"enabled": False}
    elif case == "missing":
        config["binance"] = {"environment": "SIMULATE"}
    elif case in {"insecure", "valid"}:
        config["binance"] = demo_settings(
            tmp_path, mode=0o644 if case == "insecure" else 0o600
        )
    broker = paper_cli.build_broker(tmp_path, config)
    try:
        if case == "valid":
            assert isinstance(broker, CompositePaperBroker)
            assert set(broker.account_scope()) == {"paper-us", "paper-binance-usdm"}
        else:
            assert isinstance(broker, FutuPaperBroker)
    finally:
        broker.close()
    private_input(directory, "settings.json", config)
    assert (
        run_daily_plan(
            tmp_path, PlanningOpenD(), NOW.replace(hour=8), live, monkeypatch
        )
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert {row["code"] for row in plan["lines"]} == (
        {"US.ABC", "CC.BTCUSDT"} if case == "valid" else {"US.ABC"}
    )
    if case == "valid":
        assert plan["manual"] == []
        assert http.calls and all(method == "GET" for method, *_ in http.calls)
    else:
        assert [row["code"] for row in plan["manual"]] == ["BTC-USD"]
        assert http.calls == []


@pytest.mark.parametrize("command", ["direct", "approve", "cycle", "submit"])
def test_zero_order_execution_guard_blocks_crypto_submit_and_cycle_in_619(
    tmp_path,
    monkeypatch,
    capsys,
    command,
):
    now = NOW.replace(hour=8)
    fixture = crypto_bridge(tmp_path, stock=True, cutoff=now)
    root, live, _, _, _, _ = fixture
    sdk, http = PlanningOpenD(), demo_http()
    expected = "crypto_execution_not_enabled"
    sim_only = paper_cli.PlanningOnlyBinanceBroker(demo_broker(http))
    with pytest.raises(BrokerUnavailable, match=expected):
        sim_only.place_market({}, "synthetic", "1")
    with pytest.raises(BrokerUnavailable, match=expected):
        sim_only.configure_leverage_1x("CC.BTCUSDT")

    if command == "direct":
        broker = composite(sdk, http)
        database = tmp_path / "paper.sqlite"
        service = PaperEntry(
            database,
            broker,
            session(),
            verify_reply=offline_reply,
            recheck_late=lambda line, at: late_execution_terms(broker, line, at),
        )
        report, facts = produced_bridge(fixture, broker, now=now)
        plan = service.plan(report, facts, now=now)
        by_code = {line["code"]: line for line in plan["lines"]}
        crypto, stock = by_code["CC.BTCUSDT"], by_code["US.ABC"]
        reply_at = now + timedelta(seconds=2)
        reply = approval(
            plan, reply_at, delivered_at=now.isoformat(), late_timing_disclosed=True
        )
        assert service.approve(plan["id"], reply, now=reply_at)
        [outcome] = service.submit(
            plan["id"], now=reply_at, item=crypto["item"], late_reply=reply
        )
        assert (outcome["state"], outcome["reason"]) == ("skipped", expected)
        [ordinary] = service.submit(plan["id"], now=reply_at, item=crypto["item"])
        assert (ordinary["state"], ordinary["reason"]) == ("skipped", expected)
        assert late_execution_terms(broker, crypto, reply_at) == (None, expected)
        denied = service.send(
            plan["id"],
            crypto,
            "synthetic",
            crypto["quantity"],
            reply_at + timedelta(seconds=10),
            now=reply_at,
            mode="late",
            late_reply=reply,
        )
        assert (denied["state"], denied["reason"]) == ("skipped", expected)
        stock_open = datetime.fromisoformat(stock["opens_at"])
        [stock_outcome] = service.submit(plan["id"], now=stock_open, item=stock["item"])
        assert stock_outcome["state"] == "active"
        assert [row["code"] for row in sdk.writes] == ["US.ABC"]
    else:
        directory = tmp_path / ".config/trend-v3/paper-entry"
        config = paper_settings() | {"binance": demo_settings(tmp_path)}
        private_input(directory, "settings.json", config)
        offline_demo_transport(monkeypatch, http)
        assert run_daily_plan(tmp_path, sdk, now, live, monkeypatch) == 0
        plan = json.loads(capsys.readouterr().out)
        assert {line["code"] for line in plan["lines"]} == {"CC.BTCUSDT", "US.ABC"}
        number, crypto = next(
            (number, line)
            for number, line in enumerate(plan["lines"], 1)
            if line["code"] == "CC.BTCUSDT"
        )
        show_plan(tmp_path, plan, now + timedelta(seconds=1))
        clock = SimpleNamespace(at=now + timedelta(seconds=2))
        tab_record(tmp_path, "user", f"只确认第{number}项", clock.at)
        stock = next(line for line in plan["lines"] if line["code"] == "US.ABC")
        monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)
        monkeypatch.setattr(
            paper_cli,
            "sleep_open",
            lambda _: setattr(
                clock,
                "at",
                datetime.fromisoformat(stock["opens_at"]),
            ),
        )
        assert paper_cli.main(["--session", NATIVE_SESSION, command, plan["id"]]) == 0
        outputs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        outcomes = [
            row
            for output in outputs
            for row in output.get("results", ())
            if row["code"] == "CC.BTCUSDT"
        ]
        assert [(row["state"], row["reason"]) for row in outcomes] == [
            ("skipped", expected)
        ]
        database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with transaction(database) as store:
        assert (
            store.execute(
                "SELECT 1 FROM attempts WHERE item = ?", (crypto["item"],)
            ).fetchall()
            == []
        )
    assert all(method == "GET" for method, *_ in http.calls)
