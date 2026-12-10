"""Offline Binance Demo receipt and Kelly reporting contracts."""

import json
import sqlite3
from contextlib import closing
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from stat import S_IMODE
from types import SimpleNamespace

import pytest
import test_held_exit as stock_exit
import test_paper_crypto_exit as crypto_exit
from test_kelly_paper import deal
from test_kelly_paper import order as futu_order
from test_paper_binance import DemoHTTP, order_receipt
from test_paper_crypto_exec import (
    FilledOpenD,
    advance_to_us_open,
    binance_writes,
    configure_tab,
    demo_execution_http,
    fill_orders,
    positions_on_fill,
    tab_command,
)
from test_paper_crypto_plan import NOW, crypto_bridge, save_crypto_bridge
from test_paper_entry import DAY, NATIVE_SESSION, RELEASE, private_input, tab_record

from trend_v3 import kelly_paper, paper_cli
from trend_v3.kelly_paper_source import frozen_report
from trend_v3.kelly_report import report_kelly, standalone_completed_exits
from trend_v3.paper_binance import _FuturesDemoTransport
from trend_v3.paper_evidence import TAIPEI
from trend_v3.paper_futu import FutuPaperBroker
from trend_v3.paper_public import render_exits, render_kelly
from trend_v3.paper_report import display_bytes, with_exit_results

delivery_host = stock_exit.delivery_host


def audit(opened, capsys, command, *extra, revision="v02", date=None):
    kelly_paper.main(
        [
            command,
            "--execution-db",
            str(opened.database),
            "--root",
            str(opened.root),
            "--date",
            date or NOW.date().isoformat(),
            "--revision",
            revision,
            "--release",
            RELEASE,
            *map(str, extra),
        ]
    )
    return json.loads(capsys.readouterr().out)


def sql(ledger, query):
    with closing(sqlite3.connect(ledger)) as db:
        return db.execute(query).fetchall()


def btc_observation(opened, *, short=False):
    return {
        "code": "CC.BTCUSDT",
        "instrument_id": opened.instruments["BTC-USD"],
        "labels": ["上天台" if short else "开香槟"],
        "temperature": "寒" if short else "热",
    }


def exit_at_price(
    home,
    opened,
    monkeypatch,
    capsys,
    revision,
    observation,
    *,
    order_id,
    remaining,
    price,
    session=crypto_exit.NATIVE_SESSION,
):
    plan, info, cli = crypto_exit.plan_exit_edition(
        home,
        opened,
        capsys,
        revision,
        [observation],
        session=session,
    )
    original = crypto_exit.fill_reduction

    def priced_reduction(http, **kwargs):
        original(http, **kwargs)
        submit = http.responses["POST", "/fapi/v1/order"]

        def priced_submit(params):
            fill = submit(params)
            fill.update(
                avgPrice=price,
                cumQuote=str(Decimal(price) * Decimal(fill["executedQty"])),
            )
            return fill

        http.responses["POST", "/fapi/v1/order"] = priced_submit

    with monkeypatch.context() as patch:
        patch.setattr(crypto_exit, "fill_reduction", priced_reduction)
        crypto_exit.approve_exit_edition(
            home,
            opened,
            capsys,
            plan,
            cli,
            order_id=order_id,
            remaining=remaining,
        )
    [(_, request)] = binance_writes(opened.http)
    lookup = opened.http.responses["GET", "/fapi/v1/order"]
    receipt = lookup({"origClientOrderId": request["newClientOrderId"]})
    return receipt, info


class ReceiptTransport(DemoHTTP):
    def __init__(self, fills):
        super().__init__()
        self.orders = {}
        self.trades = {}
        for order, at, commission in fills:
            order_id = str(order["orderId"])
            self.orders[order_id] = order
            self.trades[order_id] = {
                "id": order["orderId"] + 10000,
                "orderId": order["orderId"],
                "symbol": order["symbol"],
                "side": order["side"],
                "price": order["avgPrice"],
                "qty": order["executedQty"],
                "commission": commission,
                "commissionAsset": "USDT",
                "time": int(at.timestamp() * 1000),
                "fixture_echo": ["offline-key", "offline-secret"],
            }
        self.income = {"COMMISSION": [], "FUNDING_FEE": []}
        self.responses.update(
            {
                ("GET", "/fapi/v1/time"): {"serverTime": 1796000000000},
                ("GET", "/fapi/v1/order"): lambda p: self.orders[p["orderId"]],
                ("GET", "/fapi/v1/userTrades"): lambda p: [self.trades[p["orderId"]]],
                ("GET", "/fapi/v1/income"): self.income_response,
            }
        )

    def income_response(self, params):
        return [
            row
            for row in self.income[params["incomeType"]]
            if int(params["startTime"]) <= row["time"] <= int(params["endTime"])
        ]

    def confirm_commissions(self):
        self.income["COMMISSION"] = [
            {
                "symbol": fill["symbol"],
                "asset": "USDT",
                "incomeType": "COMMISSION",
                "tradeId": str(fill["id"]),
                "tranId": fill["id"] + 10000,
                "time": fill["time"] // 1000 * 1000,
                "income": str(-Decimal(fill["commission"])),
            }
            for fill in self.trades.values()
        ]

    def install(self, monkeypatch):
        def request(_transport, method, url, *, headers, body):
            return self.request(method, url, headers=headers, body=body)

        monkeypatch.setattr(_FuturesDemoTransport, "_open", request)


def test_collect_binance_builds_verified_package_and_distinguishes_unknown_vs_zero_costs(  # noqa: E501
    tmp_path,
    monkeypatch,
    capsys,
):
    now = NOW.replace(microsecond=120000)
    opened = crypto_exit.open_crypto(
        tmp_path,
        monkeypatch,
        capsys,
        eth=False,
        start_at=now,
        partial=("BTCUSDT", "0.0019", "96.24659"),
    )
    # The fake paper broker may round its display average. The trade export
    # carries the executed price and the exact cumulative quote.
    opening = order_receipt(
        clientOrderId=opened.orders["BTCUSDT"],
        orderId=62101,
        origQty="0.0019",
        executedQty="0.0019",
        avgPrice="50656.10",
        cumQuote="96.24659",
    )
    opened_at = opened.clock.at
    observation = btc_observation(opened)
    opened.clock.at = now + timedelta(minutes=3)
    trim, _ = exit_at_price(
        tmp_path,
        opened,
        monkeypatch,
        capsys,
        "v03",
        observation,
        order_id=62105,
        remaining="0.0013",
        price="50758",
    )
    trim_at = opened.clock.at
    opened.clock.at += timedelta(minutes=3)
    close, close_info = exit_at_price(
        tmp_path,
        opened,
        monkeypatch,
        capsys,
        "v04",
        observation | {"labels": ["危险信号"]},
        order_id=62107,
        remaining="0",
        price="50760",
    )
    fills = [
        (opening, opened_at, "0.03849863"),
        (trim, trim_at, "0.01218192"),
        (close, opened.clock.at, "0.02639520"),
    ]
    fake = ReceiptTransport(fills)
    fake.install(monkeypatch)
    package = tmp_path / "receipts"
    package.mkdir(mode=0o700)
    ledger = opened.root / "kelly-paper/paper-kelly.sqlite"
    ledger.parent.mkdir(mode=0o700)
    manifest = package / "binance-manifest.json"
    credentials = tmp_path / ".config/trend-v3/paper-entry/binance-demo.json"

    def collect(output):
        return audit(
            opened,
            capsys,
            "collect-binance",
            "--output-dir",
            output,
            "--credentials",
            credentials,
        )

    execution_bytes = opened.database.read_bytes()
    audit(opened, capsys, "init", "--ledger", ledger)
    summary = collect(package)
    assert summary == {
        "manifest": str(manifest),
        "orders": 3,
        "deals": 3,
        "settlements": 0,
        "funding_events": 0,
        "rounds_pending_costs": 1,
    }
    result = audit(opened, capsys, "sync", "--ledger", ledger, "--receipts", manifest)
    assert result["kelly"]["closed_pending_costs"] == 1
    assert result["kelly"]["confirmed_samples"] == 0
    assert sql(ledger, "SELECT net_pnl FROM rounds") == [(None,)]

    fake.confirm_commissions()
    fake.income["FUNDING_FEE"] = [
        {
            "symbol": "BTCUSDT",
            "asset": "USDT",
            "incomeType": "FUNDING_FEE",
            "tranId": 10,
            "income": "+0.01550861",
            "time": int((trim_at + timedelta(seconds=1)).timestamp() * 1000),
        }
    ]
    summary = collect(package)
    assert (summary["settlements"], summary["funding_events"]) == (1, 1)
    assert summary["rounds_pending_costs"] == 0
    audit(opened, capsys, "sync", "--ledger", ledger, "--receipts", manifest)
    assert sql(ledger, "SELECT net_pnl, return_base FROM rounds") == [
        ("0.13464286", "96.24659"),
    ]
    rows = list(
        standalone_completed_exits(
            opened.root,
            close_info["report_date"],
            opened.clock.at,
        ).values()
    )
    with_exit_results(opened.root, close_info, rows, opened.clock.at)
    assert "已结算 盈利 0.13464286 USDT" in render_exits(rows)
    assert sql(
        ledger,
        """
        SELECT occurring.occurred_at = opening.occurred_at
        FROM trade_events AS occurring JOIN trade_events AS opening USING (round_id)
        WHERE occurring.event_key LIKE 'binance-commission/%'
          AND opening.event_type = 'buy'
          AND occurring.cash_adjustment = '-0.03849863'
    """,
    ) == [(1,)]

    zero = tmp_path / "zero"
    zero.mkdir(mode=0o700)
    zero_ledger = zero / "kelly.sqlite"
    zero_fake = ReceiptTransport([(order, at, "0") for order, at, _ in fills])
    zero_fake.install(monkeypatch)
    assert collect(zero)["settlements"] == 1
    [settlement] = json.loads((zero / "binance-normalized.json").read_bytes())[
        "settlements"
    ]
    assert settlement["fees"] == {"62101": "0", "62105": "0", "62107": "0"}
    assert settlement["funding_fees"] == []
    audit(opened, capsys, "init", "--ledger", zero_ledger)
    result = audit(
        opened,
        capsys,
        "sync",
        "--ledger",
        zero_ledger,
        "--receipts",
        zero / "binance-manifest.json",
    )
    assert result["kelly"]["confirmed_samples"] == 1
    assert sql(zero_ledger, "SELECT net_pnl FROM rounds") == [("0.19621",)]

    for target in (package, zero):
        for kind in ("raw", "normalized", "manifest"):
            path = target / f"binance-{kind}.json"
            assert S_IMODE(path.stat().st_mode) == 0o600
            assert all(
                value not in path.read_bytes()
                for value in (
                    b"offline-key",
                    b"offline-secret",
                )
            )
    for http in (fake, zero_fake):
        assert http.calls and all(method == "GET" for method, *_ in http.calls)
    assert opened.database.read_bytes() == execution_bytes


def open_btc(
    home,
    monkeypatch,
    capsys,
    *,
    now,
    order_id,
    quantity,
    short=False,
    sdk=None,
):
    fixture = crypto_bridge(home, cutoff=now, stock=sdk is not None)
    root, live, directory, projection, selection, native = fixture
    [group] = projection["long"]
    observation = selection["daily_bridge"]["observations"][-1]
    source = native["data"][-1]
    group["name"] = observation["group"] = "BTC"
    board = projection["collection"]["parent_board"]
    [parent] = board["groups"]
    strength = 15 if short else 87
    parent.update(name="BTC", strength=strength)
    board.update(complete=True, row_count=1)
    projection["board_date"] = board["data_date"]
    if sdk is not None:
        stock, btc = group["direct"]
        group.update(direct=[btc])
        stock_group = group | {"name": "US stocks", "direct": [stock]}
        projection["long"] = [stock_group, group]
        board["groups"] = [parent | {"name": "US stocks"}, parent]
        board["row_count"] = 2
        observations = selection["daily_bridge"]["observations"]
        observations[0].update(group="US stocks")
        observation.update(projection_path="/long/1/direct/0")
    if short:
        group["board_strength"] = strength
        projection["short"] = [group]
        projection["long"] = []
        observation.update(direction="short", projection_path="/short/0/direct/0")
        source.update(
            trendTemperaturePrev="凉",
            trendTemperatureCurr="寒",
            tickerLabels=["凉转寒"],
        )
        for field, key in (
            ("previous", "trendTemperaturePrev"),
            ("current", "trendTemperatureCurr"),
            ("labels", "tickerLabels"),
        ):
            observation["facts"][field]["value"] = source[key]

    selection["held_exit_kelly"] = {
        "schema": "trend-v3-held-exit-kelly/v1",
        "discipline": {"release": RELEASE, "sha256": "a" * 64, "version": "v3.3"},
    }
    save_crypto_bridge(directory, projection, selection, native)
    discipline = home / ".config/trend-animals/skill-releases" / RELEASE / "纪律.md"
    discipline.parent.mkdir(parents=True, exist_ok=True)
    discipline.write_text("# 趋势交易纪律 v3.3（测试）\n")
    discipline.chmod(0o600)

    http = demo_execution_http()
    notional = Decimal(quantity) * 50000
    balance = str(notional * 50)
    [asset] = [
        row
        for row in http.responses["GET", "/fapi/v2/account"]["assets"]
        if row["asset"] == "USDT"
    ]
    asset.update(marginBalance=balance, availableBalance=balance)
    for endpoint, key in (
        ("/fapi/v1/ticker/price", "price"),
        ("/fapi/v1/premiumIndex", "markPrice"),
    ):
        http.responses["GET", endpoint] = {"symbol": "BTCUSDT", key: "50000"}
    fill_orders(http, {"BTCUSDT": (order_id, quantity, str(notional))})
    positions_on_fill(
        http, {"BTCUSDT": (("-" if short else "") + quantity, "50000", "0")}
    )
    plan, database, clock = configure_tab(
        home,
        fixture,
        http,
        monkeypatch,
        capsys,
        now=now,
        sdk=sdk,
    )
    [line] = [item for item in plan["lines"] if item["code"] == "CC.BTCUSDT"]
    assert (line["code"], line["direction"], Decimal(line["quantity"])) == (
        "CC.BTCUSDT",
        "short" if short else "long",
        Decimal(quantity),
    )
    tab_record(home, "user", "确认全部", clock.at)
    if sdk is not None:
        advance_to_us_open(monkeypatch, clock)
    assert tab_command("cycle", plan["id"]) == 0
    capsys.readouterr()
    [risk] = http.responses["GET", "/fapi/v2/positionRisk"]({"symbol": "BTCUSDT"})
    risk.update(entryPrice="50000", markPrice="50000")
    [(_, request)] = [
        pair for pair in binance_writes(http) if pair[0] == "/fapi/v1/order"
    ]
    order = http.responses["GET", "/fapi/v1/order"](
        {"origClientOrderId": request["newClientOrderId"]},
    )
    opened = SimpleNamespace(
        root=root,
        clock=clock,
        database=database,
        http=http,
        instruments={"BTC-USD": observation["identity"]},
        home=home,
        live=live,
    )
    return opened, order


def collect_and_sync(opened, monkeypatch, capsys, package, ledger, fills, funding=None):
    fake = ReceiptTransport(fills)
    fake.confirm_commissions()
    if funding is not None:
        fake.income["FUNDING_FEE"] = [
            {
                "symbol": "BTCUSDT",
                "asset": "USDT",
                "incomeType": "FUNDING_FEE",
                "tranId": fake.orders[next(iter(fake.orders))]["orderId"],
                "income": funding,
                "time": int(fills[1][1].timestamp() * 1000),
            }
        ]
    fake.install(monkeypatch)
    summary = audit(
        opened,
        capsys,
        "collect-binance",
        "--output-dir",
        package,
        "--credentials",
        opened.home / ".config/trend-v3/paper-entry/binance-demo.json",
    )
    result = audit(
        opened,
        capsys,
        "sync",
        "--ledger",
        ledger,
        "--receipts",
        summary["manifest"],
    )
    return result["kelly"]


def kelly_for(opened, at, *, gross=True):
    day = NOW.date().isoformat()
    report = frozen_report(opened.root, day, "v02", RELEASE)
    directory = opened.root / "reports/_evidence" / day / "v02"
    return report_kelly(opened.root, directory, report, at, gross=gross)


def test_hand_calculated_long_and_short_rounds_with_trim_commissions_and_funding(
    tmp_path,
    monkeypatch,
    capsys,
):
    full_fixtures = []
    for short, prices, adjustment, order_id in (
        (False, ("53000", "51500"), ("0.0212", "0.0412", "-0.0276"), 62201),
        (True, ("48500", "51500"), ("0.0194", "0.0412", "0.0306"), 62211),
    ):
        now = (NOW + timedelta(hours=int(short))).replace(microsecond=120000)
        home = tmp_path / ("short" if short else "long")
        home.mkdir()
        opened, entry = open_btc(
            home,
            monkeypatch,
            capsys,
            now=now,
            order_id=order_id,
            quantity="0.003",
            short=short,
        )
        if not short:
            first = opened
            ledger = opened.root / "kelly-paper/paper-kelly.sqlite"
            ledger.parent.mkdir(mode=0o700)
            audit(opened, capsys, "init", "--ledger", ledger)
        package = home / "receipts"
        package.mkdir(mode=0o700)
        fills = [(entry, opened.clock.at, "0.06")]
        observation = btc_observation(opened, short=short)
        opened.clock.at += timedelta(minutes=3)
        trim, _ = exit_at_price(
            home,
            opened,
            monkeypatch,
            capsys,
            "v03",
            observation,
            order_id=order_id + 1,
            remaining="-0.002" if short else "0.002",
            price=prices[0],
        )
        fills.append((trim, opened.clock.at, adjustment[0]))
        trim_result = collect_and_sync(
            opened,
            monkeypatch,
            capsys,
            package,
            ledger,
            fills,
        )
        assert trim_result["open_rounds"] == 1
        assert sql(ledger, "SELECT COUNT(*) FROM rounds WHERE closed_at IS NULL") == [
            (1,)
        ]
        if not short:
            assert sql(
                ledger,
                """
                SELECT COUNT(*) FROM sqlite_schema WHERE name='held_exit_rounds'
            """,
            ) == [(0,)]
            current = kelly_for(opened, opened.clock.at)
            assert [row["quantity"] for row in current["trades"]] == ["0.002"]
            assert "0.002 BTC" in render_kelly(
                current, NOW.date().isoformat(), "v02", table_version=7
            )

        opened.clock.at += timedelta(minutes=3)
        closing, close_info = exit_at_price(
            home,
            opened,
            monkeypatch,
            capsys,
            "v04",
            observation | {"labels": ["左侧结束" if short else "危险信号"]},
            order_id=order_id + 2,
            remaining="0",
            price=prices[1],
        )
        fills.append((closing, opened.clock.at, adjustment[1]))
        close_result = collect_and_sync(
            opened,
            monkeypatch,
            capsys,
            package,
            ledger,
            fills,
            adjustment[2],
        )
        assert close_result["open_rounds"] == 0
        assert close_result["confirmed_samples"] == 1
        full_fixtures.append((opened, package, close_info))
        if not short:
            opened.clock.at += timedelta(minutes=1)
            _, later, _ = crypto_exit.plan_exit_edition(
                home,
                opened,
                capsys,
                "v05",
                [],
            )
            rows = list(
                standalone_completed_exits(
                    opened.root,
                    later["report_date"],
                    opened.clock.at,
                ).values()
            )
            with_exit_results(opened.root, later, rows, opened.clock.at)
            assert "已结算 盈利 5.85 USDT" in render_exits(rows)

    assert sql(
        ledger,
        """
        SELECT direction, return_base, net_pnl, source_group, currency
        FROM rounds ORDER BY opened_at
    """,
    ) == [
        ("long", "150", "5.85", "BTC", "USDT"),
        ("short", "150", "-1.59", "BTC", "USDT"),
    ]
    assert sql(
        ledger,
        """
        SELECT direction, event_type, quantity, notional, cash_adjustment
        FROM rounds JOIN trade_events USING (round_id) ORDER BY trade_events.rowid
    """,
    ) == [
        ("long", "buy", "0.003", "150", None),
        ("long", "sell", "0.001", "53", None),
        ("long", "sell", "0.002", "103", None),
        ("long", "adjustment", None, None, "-0.06"),
        ("long", "adjustment", None, None, "-0.0212"),
        ("long", "adjustment", None, None, "-0.0412"),
        ("long", "adjustment", None, None, "-0.0276"),
        ("long", "settle", None, None, None),
        ("short", "sell", "0.003", "150", None),
        ("short", "buy", "0.001", "48.5", None),
        ("short", "buy", "0.002", "103", None),
        ("short", "adjustment", None, None, "-0.06"),
        ("short", "adjustment", None, None, "-0.0194"),
        ("short", "adjustment", None, None, "-0.0412"),
        ("short", "adjustment", None, None, "0.0306"),
        ("short", "settle", None, None, None),
    ]
    assert sql(
        ledger,
        """
        SELECT direction, discipline_version, substr(exit_report_ref, 12, 3)
        FROM rounds JOIN held_exit_rounds USING (round_id) ORDER BY opened_at
    """,
    ) == [("long", "v3.3", "v04"), ("short", "v3.3", "v04")]

    tables = ("rounds", "trade_events", "held_exit_rounds")
    before = {table: sql(ledger, f"SELECT * FROM {table}") for table in tables}
    for _ in range(3):
        for fixture, package, _ in full_fixtures:
            audit(
                fixture,
                capsys,
                "sync",
                "--ledger",
                ledger,
                "--receipts",
                package / "binance-manifest.json",
            )
        assert {
            table: sql(ledger, f"SELECT * FROM {table}") for table in tables
        } == before

    kelly = kelly_for(first, opened.clock.at)
    assert kelly["metrics"]["BTC"] == (2, 2, "50.00%", "1.42%", "3.67925", "0.3641")
    [cohort] = kelly["held_exit_cohorts"]["BTC"]
    assert [
        (row["direction"], row["return"], row["buy_average"], row["sell_average"])
        for row in cohort["trades"]
    ] == [
        ("long", "3.90%", "50000", "52000"),
        ("short", "-1.06%", "50500", "50000"),
    ]
    next_day = opened.clock.at + timedelta(days=1)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "home", classmethod(lambda _: first.home))
        later_projection, _, later_info = stock_exit.later_edition(
            first.home, first.root, next_day, "4" * 40, "v3.3",
        )
        later_report = frozen_report(
            first.root, later_info["report_date"], "v01", "4" * 40,
        )
        next_kelly = report_kelly(
            first.root, later_projection.parent, later_report, next_day,
        )
    assert next_kelly["metrics"]["BTC"] == kelly["metrics"]["BTC"]
    reader = (
        '<section id="kelly"><h2>Kelly</h2>'
        '<p class="positions-note">未接入</p></section>'
    ).encode()
    for presentation in ("kelly-table-v7", "kelly-table-v10"):
        rendered = display_bytes(
            reader,
            None,
            NOW.date().isoformat(),
            "v02",
            kelly=kelly,
            presentation=presentation,
        ).decode()
        for word in (
            "纪律 v3.3 · 已结算",
            "0.003 BTC",
            "已结算盈利 5.85 USDT",
            "已结算亏损 1.59 USDT",
        ):
            assert word in rendered

    for fixture, _, info in full_fixtures:
        rows = list(
            standalone_completed_exits(
                fixture.root,
                NOW.date().isoformat(),
                fixture.clock.at,
            ).values()
        )
        # Use the shared ledger and each actual closing revision's reference.
        with_exit_results(first.root, info, rows, opened.clock.at)
        expected = (
            "已结算 亏损 -1.59 USDT" if fixture is opened else "已结算 盈利 5.85 USDT"
        )
        assert expected in render_exits(rows)


def private_proof(path):
    return {"file": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}


def settle_futu_stock(
    home,
    opened,
    sdk,
    monkeypatch,
    capsys,
    delivery_host,
    package,
    ledger,
):
    [buy] = sdk.writes
    [position] = sdk.positions
    position["can_sell_qty"] = buy["qty"]
    sdk.snapshot_time = f"{DAY} 09:30:00"
    bought_at = opened.clock.at
    opened.clock.at = opened.clock.at.astimezone(TAIPEI) + timedelta(seconds=5)
    token, _ = stock_exit.publish_exit_edition(
        home,
        opened.root,
        opened.live,
        opened.clock.at,
        ["危险信号"],
        delivery_host,
        monkeypatch,
    )
    cli = ["--session", NATIVE_SESSION, "--report-date", DAY]
    assert paper_cli.main([*cli, "plan", "--handoff", token]) == 0
    plan = json.loads(capsys.readouterr().out)
    [line] = plan["lines"]
    assert line["code"] == "US.ABC"

    opening = sdk.history[0]

    def sell_at_21(**params):
        sdk.writes.append(params)
        closed = params | {
            "order_id": "paper-b",
            "order_status": "FILLED_ALL",
            "dealt_qty": params["qty"],
            "dealt_avg_price": "21",
        }
        sdk.history = [opening, closed]
        sdk.positions = []
        return sdk.query("write", params, [closed])

    monkeypatch.setattr(sdk, "place_order", sell_at_21)
    opened.clock.at += timedelta(seconds=1)
    tab_record(
        home, "assistant", plan["display"], opened.clock.at, phase="final_answer"
    )
    opened.clock.at += timedelta(seconds=1)
    tab_record(home, "user", "只确认第1项", opened.clock.at)
    assert paper_cli.main([*cli, "approve", plan["id"]]) == 0
    capsys.readouterr()
    sold_at = opened.clock.at
    opened.clock.at += timedelta(seconds=1)
    assert paper_cli.main([*cli, "reconcile", plan["id"]]) == 0
    capsys.readouterr()
    _, sell = sdk.writes
    identity = dict(code="US.ABC", account_id="42", account_market="US")
    assert buy["qty"] == 100
    qty = 100
    raw = private_input(package, "futu-raw.json", {"fixture": "offline Futu export"})
    document = private_input(
        package,
        "futu-normalized.json",
        {
            "schema": "trend-v3-kelly-document-v1",
            "source": "broker_export",
            "original": private_proof(raw),
            "orders": [
                futu_order(
                    "paper-a",
                    "buy",
                    qty,
                    qty,
                    2000,
                    [
                        deal("futu-entry", bought_at.isoformat(), qty, 20),
                    ],
                    **identity,
                ),
                futu_order(
                    "paper-b",
                    "sell",
                    qty,
                    qty,
                    2100,
                    [
                        deal("futu-close", sold_at.isoformat(), qty, 21),
                    ],
                    **identity,
                ),
            ],
            "settlements": [
                {
                    "opening_order_id": "paper-a",
                    "broker": "Futu",
                    "environment": "SIMULATE",
                    "account_id": "42",
                    "account_market": "US",
                    "currency": "USD",
                    "confirmed_at": opened.clock.at.isoformat(),
                    "fees": {"paper-a": "1", "paper-b": "2"},
                }
            ],
        },
    )
    proof = private_proof(document)
    manifest = private_input(
        package,
        "futu-manifest.json",
        {
            "schema": "trend-v3-kelly-receipts-v1",
            "orders": [
                {"order_id": "paper-a", "proof": proof, "attempt": buy["remark"]},
                {
                    "order_id": "paper-b",
                    "proof": proof,
                    "attempt": sell["remark"],
                    "opening_order_id": "paper-a",
                },
            ],
            "settlements": [{"opening_order_id": "paper-a", "proof": proof}],
        },
    )
    return audit(opened, capsys, "sync", "--ledger", ledger, "--receipts", manifest)


def set_funding(package, funding):
    document = package / "binance-normalized.json"
    payload = json.loads(document.read_bytes())
    [settlement] = payload["settlements"]
    settlement["funding_fees"] = funding
    private_input(package, document.name, payload)
    manifest = package / "binance-manifest.json"
    bindings = json.loads(manifest.read_bytes())
    for binding in [*bindings["orders"], *bindings["settlements"]]:
        binding["proof"] = private_proof(document)
    private_input(package, manifest.name, bindings)


def test_breakeven_sample_late_funding_recalculation_and_futu_isolation(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
):
    sdk = FilledOpenD()
    now = NOW.replace(hour=8, minute=29, second=58, microsecond=120000)
    opened, entry = open_btc(
        tmp_path,
        monkeypatch,
        capsys,
        now=now,
        order_id=62221,
        quantity="0.002",
        sdk=sdk,
    )
    entry_at = opened.clock.at
    ledger = opened.root / "kelly-paper/paper-kelly.sqlite"
    ledger.parent.mkdir(mode=0o700)
    audit(opened, capsys, "init", "--ledger", ledger)
    package = tmp_path / "receipts"
    package.mkdir(mode=0o700)
    stock = settle_futu_stock(
        tmp_path,
        opened,
        sdk,
        monkeypatch,
        capsys,
        delivery_host,
        package,
        ledger,
    )
    assert stock["kelly"]["confirmed_samples"] == 1
    before = kelly_for(opened, opened.clock.at)
    assert before["metrics"]["US stocks"] == (1, 1, "100.00%", "5.00%", "—", "—")

    opened.clock.at += timedelta(minutes=3)
    close, _ = exit_at_price(
        tmp_path,
        opened,
        monkeypatch,
        capsys,
        "v04",
        btc_observation(opened) | {"labels": ["危险信号"]},
        order_id=62222,
        remaining="0",
        price="50050",
    )
    settled = opened.clock.at
    late = settled + timedelta(hours=1)
    fake = ReceiptTransport([(entry, entry_at, "0.05"), (close, settled, "0.05")])
    fake.confirm_commissions()
    fake.install(monkeypatch)
    summary = audit(
        opened,
        capsys,
        "collect-binance",
        "--output-dir",
        package,
        "--credentials",
        opened.home / ".config/trend-v3/paper-entry/binance-demo.json",
    )
    assert summary["settlements"] == 1
    late_funding = [
        {"tran_id": "late-fund-1", "occurred_at": late.isoformat(), "amount": "-0.20"}
    ]
    manifest = package / "binance-manifest.json"
    # A post-confirmation event can amend a settled round. An initial receipt
    # cannot assert an earlier confirmation when it already includes that event.
    set_funding(package, late_funding)
    with pytest.raises(SystemExit) as exc:
        audit(opened, capsys, "sync", "--ledger", ledger, "--receipts", manifest)
    assert exc.value.code == 1
    assert sql(ledger, "SELECT currency FROM rounds") == [("USD",)]
    capsys.readouterr()

    set_funding(package, [])
    audit(opened, capsys, "sync", "--ledger", ledger, "--receipts", manifest)
    [(round_id, net)] = sql(
        ledger, "SELECT round_id, net_pnl FROM rounds WHERE currency='USDT'"
    )
    assert net == "0"
    historical = kelly_for(opened, settled)
    assert historical["metrics"]["BTC"] == (1, 1, "0.00%", "0.00%", "—", "—")

    set_funding(package, late_funding)
    audit(opened, capsys, "sync", "--ledger", ledger, "--receipts", manifest)
    [(late_id, late_net)] = sql(
        ledger,
        "SELECT round_id, net_pnl FROM rounds WHERE currency='USDT'",
    )
    assert (late_id, Decimal(late_net)) == (round_id, Decimal("-0.20"))
    assert sql(
        ledger,
        """
        SELECT account_key, instrument_key, net_pnl FROM rounds WHERE currency='USD'
    """,
    ) == [
        (
            FutuPaperBroker.account_identity({"id": 42, "trade_market": "US"}),
            "US.ABC",
            "97",
        )
    ]
    assert kelly_for(opened, settled)["metrics"] == historical["metrics"]
    current = kelly_for(opened, late)
    assert current["metrics"]["BTC"] == (1, 1, "0.00%", "-0.20%", "—", "—")
    assert current["metrics"]["US stocks"] == before["metrics"]["US stocks"]
    assert kelly_for(opened, late, gross=False)["metrics"]["US stocks"] == (
        1,
        1,
        "100.00%",
        "4.85%",
        "—",
        "—",
    )
    set_funding(package, [])
    with pytest.raises(SystemExit) as exc:
        audit(opened, capsys, "sync", "--ledger", ledger, "--receipts", manifest)
    assert exc.value.code == 1
    assert kelly_for(opened, late)["metrics"] == current["metrics"]
