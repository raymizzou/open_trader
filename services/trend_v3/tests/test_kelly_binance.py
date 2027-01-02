"""Offline Binance Demo receipt and Kelly reporting contracts."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from stat import S_IMODE
from threading import Event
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
    position_bodies,
    positions_on_fill,
    tab_command,
)
from test_paper_crypto_plan import NOW, crypto_bridge, market_rules, save_crypto_bridge
from test_paper_entry import (
    DAY,
    NATIVE_SESSION,
    OPEN,
    RELEASE,
    approve_fixture_security,
    exercise_paper_fixture,
    fixture_card_service,
    private_input,
    tab_record,
)

from trend_v3 import (
    kelly_binance_receipts,
    kelly_paper,
    kelly_paper_receipts,
    paper_cli,
)
from trend_v3.kelly_paper_source import frozen_report
from trend_v3.kelly_report import report_kelly, standalone_completed_exits
from trend_v3.paper_authority import latest_report
from trend_v3.paper_binance import _FuturesDemoTransport
from trend_v3.paper_evidence import TAIPEI
from trend_v3.paper_futu import FutuPaperBroker
from trend_v3.paper_public import render_exits, render_kelly
from trend_v3.paper_report import (
    display_bytes,
    refresh_report,
    stored_status,
    verified_display,
    with_exit_results,
)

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
    def __init__(self, fills, *, now=None):
        super().__init__()
        self.orders = {}
        self.trades = {}
        self.now_ms = int((now or max(at for _, at, _ in fills)).timestamp() * 1000)
        for order, at, commission in fills:
            order_id = str(order["orderId"])
            timestamp = int(at.timestamp() * 1000)
            self.orders[order_id] = {"time": timestamp, "updateTime": timestamp} | order
            if not Decimal(order["executedQty"]):
                continue
            self.trades[order_id] = {
                "id": order["orderId"] + 10000,
                "orderId": order["orderId"],
                "symbol": order["symbol"],
                "side": order["side"],
                "positionSide": "BOTH",
                "quoteQty": order["cumQuote"],
                "price": order["avgPrice"],
                "qty": order["executedQty"],
                "commission": commission,
                "commissionAsset": "USDT",
                "time": timestamp,
                "fixture_echo": ["offline-key", "offline-secret"],
            }
        self.income = {"COMMISSION": [], "FUNDING_FEE": []}
        self.responses.update(
            {
                ("GET", "/fapi/v1/time"): {"serverTime": self.now_ms},
                ("GET", "/fapi/v1/order"): lambda p: self.orders[p["orderId"]],
                ("GET", "/fapi/v1/userTrades"): self.trade_response,
                ("GET", "/fapi/v1/income"): self.income_response,
            }
        )

    def trade_response(self, params):
        if "startTime" in params or "endTime" in params:
            assert "fromId" not in params
            first, last = int(params["startTime"]), int(params["endTime"])
            assert 0 <= last - first < 7 * 86400000
        else:
            first, last = self.now_ms - 7 * 86400000, self.now_ms
        trade = self.trades.get(params["orderId"])
        return [trade] if trade and first <= trade["time"] <= last else []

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

    def install(self, monkeypatch, *, clock):
        monkeypatch.setattr(kelly_binance_receipts, "_utc_now", lambda: clock.at)
        monkeypatch.setattr(kelly_paper_receipts, "_utc_now", lambda: clock.at)

        def request(_transport, method, url, *, headers, body):
            return self.request(method, url, headers=headers, body=body)

        monkeypatch.setattr(_FuturesDemoTransport, "_open", request)


def test_collect_binance_and_sync_import_cross_plan_fills_in_one_round(
    tmp_path, monkeypatch, capsys,
):
    opened, _, retry = crypto_exit.open_split_crypto(tmp_path, monkeypatch, capsys)
    lookup = opened.http.responses["GET", "/fapi/v1/order"]
    anchor = lookup({"origClientOrderId": opened.orders["BTCUSDT"]})
    supplement = lookup({"origClientOrderId": retry["token"]})
    assert anchor["status"] == "CANCELED"
    fake = ReceiptTransport([
        (anchor, NOW + timedelta(seconds=2), "0.03"),
        (supplement, opened.clock.at - timedelta(seconds=1), "0.04"),
    ])
    fake.install(monkeypatch, clock=opened.clock)
    package = tmp_path / "receipts"
    package.mkdir(mode=0o700)
    ledger = package / "kelly.sqlite"
    audit(opened, capsys, "init", "--ledger", ledger)
    summary = audit(
        opened, capsys, "collect-binance", "--output-dir", package, "--credentials",
        tmp_path / ".config/trend-v3/paper-entry/binance-demo.json",
    )
    assert (summary["orders"], summary["deals"]) == (2, 2)
    manifest = Path(summary["manifest"])
    for _ in range(2):
        result = audit(
            opened, capsys, "sync", "--ledger", ledger, "--receipts", manifest,
        )
        assert result["kelly"]["open_rounds"] == result["kelly"]["rounds"] == 1
        entries = sql(ledger, "SELECT quantity FROM trade_events ORDER BY occurred_at")
        assert entries == [("0.0008",), ("0.0011",)]
        assert sum(Decimal(quantity) for (quantity,) in entries) == Decimal("0.0019")
    [_, later] = json.loads(manifest.read_bytes())["orders"]
    assert later["opening_order_id"] == str(anchor["orderId"])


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
    fake.install(monkeypatch, clock=opened.clock)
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
    zero_fake.install(monkeypatch, clock=opened.clock)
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
    legacy_stock=False,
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
            strength=15,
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
        legacy_stock=legacy_stock,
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
    observer_threads = set()
    poll = paper_cli.ReceiptObserver.poll

    def track_observer_thread(observer):
        try:
            poll(observer)
        finally:
            if observer.thread is not None:
                observer_threads.add(observer.thread)

    # The CLI leaves receipt I/O in flight across openings. This in-process
    # fixture must finish that work before the test publishes another edition.
    with monkeypatch.context() as cycle_patch:
        cycle_patch.setattr(paper_cli.ReceiptObserver, "poll", track_observer_thread)
        try:
            assert tab_command("cycle", plan["id"]) == 0
        finally:
            for thread in observer_threads:
                thread.join(timeout=5)
            assert not any(thread.is_alive() for thread in observer_threads), (
                "cycle receipt observer did not stop"
            )
    capsys.readouterr()
    if sdk is not None and not legacy_stock:
        clock.at = OPEN + timedelta(seconds=1)
        approve_fixture_security(fixture_card_service(home, lambda: clock.at), DAY,
                                 "US.ABC", 100)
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
    fake.install(monkeypatch, clock=opened.clock)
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


@pytest.mark.parametrize(
    ("direction", "price", "close_fee", "net_pnl"),
    [
        pytest.param("long", "51000", "0.0408", "1.9192", id="long"),
        pytest.param("short", "49000", "0.0392", "1.9208", id="short"),
    ],
)
def test_two_step_take_profit_settles_one_kelly_round(
    tmp_path, monkeypatch, capsys, direction, price, close_fee, net_pnl,
):
    short = direction == "short"
    http = demo_execution_http()
    http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"][0] = market_rules(
        "BTC", "0.001", "0.001", "50",
    )
    with monkeypatch.context() as patch:
        patch.setitem(globals(), "demo_execution_http", lambda: http)
        opened, entry = open_btc(
            tmp_path, monkeypatch, capsys, now=NOW.replace(microsecond=120000),
            order_id=62231, quantity="0.002", short=short,
        )
    assert entry["avgPrice"] == "50000"
    ledger = opened.root / "kelly-paper/paper-kelly.sqlite"
    ledger.parent.mkdir(mode=0o700)
    audit(opened, capsys, "init", "--ledger", ledger)
    package = tmp_path / "receipts"
    package.mkdir(mode=0o700)
    fills = [(entry, opened.clock.at, "0.04")]
    opening = collect_and_sync(opened, monkeypatch, capsys, package, ledger, fills)
    assert (opening["open_rounds"], opening["confirmed_samples"]) == (1, 0)

    opened.clock.at += timedelta(minutes=3)
    close, _ = exit_at_price(
        tmp_path, opened, monkeypatch, capsys, "v03",
        btc_observation(opened, short=short),
        order_id=62232, remaining="0", price=price,
    )
    assert close["side"] == ("BUY" if short else "SELL")
    assert (close["origQty"], close["executedQty"]) == ("0.002", "0.002")
    assert position_bodies(opened.database)["CC.BTCUSDT"]["quantity"] == "0"

    fills.append((close, opened.clock.at, close_fee))
    settled = collect_and_sync(opened, monkeypatch, capsys, package, ledger, fills)
    assert (settled["open_rounds"], settled["confirmed_samples"]) == (0, 1)
    # Each close grosses 2 USDT on 100 USDT before the two commissions.
    assert sql(ledger, "SELECT direction, return_base, net_pnl FROM rounds") == [
        (direction, "100", net_pnl),
    ]
    rounds = sql(ledger, "SELECT * FROM rounds")
    held = sql(ledger, "SELECT * FROM held_exit_rounds")
    assert len(held) == 1

    repeated = sync_package(opened, capsys, ledger, package)
    assert (repeated["open_rounds"], repeated["confirmed_samples"]) == (0, 1)
    assert sql(ledger, "SELECT * FROM rounds") == rounds
    assert sql(ledger, "SELECT * FROM held_exit_rounds") == held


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
            first.home,
            first.root,
            next_day,
            "4" * 40,
            "v3.3",
        )
        later_report = frozen_report(
            first.root,
            later_info["report_date"],
            "v01",
            "4" * 40,
        )
        next_kelly = report_kelly(
            first.root,
            later_projection.parent,
            later_report,
            next_day,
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
    assert exercise_paper_fixture([*cli, "plan", "--handoff", token]) == 0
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
    assert exercise_paper_fixture([*cli, "approve", plan["id"]]) == 0
    capsys.readouterr()
    sold_at = opened.clock.at
    opened.clock.at += timedelta(seconds=1)
    assert exercise_paper_fixture([*cli, "reconcile", plan["id"]]) == 0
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


def test_open_btc_reclaims_receipt_observer_before_next_edition(
    tmp_path, monkeypatch, capsys, delivery_host
):
    cli_returned = Event()
    release_refresh = Event()
    observer_finished = Event()
    threads = []
    run_cycle = paper_cli.run_action
    poll = paper_cli.ReceiptObserver.poll

    def mark_cycle_return(args, *positional, **options):
        try:
            return run_cycle(args, *positional, **options)
        finally:
            if args.command == "cycle":
                cli_returned.set()

    def delay_observer_refresh(observer):
        refresh = observer.refresh

        def refresh_after_cycle():
            assert cli_returned.wait(2), "cycle did not return"
            assert release_refresh.wait(5), "observer refresh was not released"
            try:
                refresh()
            finally:
                observer_finished.set()

        observer.refresh = refresh_after_cycle
        poll(observer)
        thread = observer.thread
        if thread is not None:
            threads.append(thread)
            join = thread.join

            def release_and_join(timeout=None):
                release_refresh.set()
                join(timeout)

            # Hold the refresh until fixture teardown attempts to reclaim it.
            observer_patch.setattr(thread, "join", release_and_join)

    sdk = FilledOpenD()
    with monkeypatch.context() as observer_patch:
        observer_patch.setattr(paper_cli, "run_action", mark_cycle_return)
        observer_patch.setattr(
            paper_cli.ReceiptObserver, "poll", delay_observer_refresh
        )
        try:
            opened, _entry = open_btc(
                tmp_path,
                monkeypatch,
                capsys,
                now=NOW.replace(hour=8, minute=29, second=58, microsecond=120000),
                order_id=62291,
                quantity="0.002",
                sdk=sdk,
                legacy_stock=True,
            )
            assert len(threads) == 1
            assert observer_finished.is_set()
            assert not threads[0].is_alive()
        finally:
            release_refresh.set()
            for thread in threads:
                thread.join(timeout=5)
                assert not thread.is_alive(), "test receipt observer did not stop"

    ledger = new_ledger(opened, capsys)
    package = tmp_path / "receipts"
    package.mkdir(mode=0o700)
    stock = settle_futu_stock(
        tmp_path, opened, sdk, monkeypatch, capsys, delivery_host, package, ledger
    )
    assert stock["kelly"]["confirmed_samples"] == 1
    # Ledger sync adds the sample after the exit command last refreshed the reader.
    refresh_report(opened.root, DAY, RELEASE, opened.clock.at)
    _, _, info = latest_report(opened.root, DAY, RELEASE, source_only=True)
    assert info["revision"] == "v03"
    display = verified_display(opened.root, info)
    assert display == (opened.root / "reports" / f"{DAY}.html").read_bytes()
    assert kelly_for(opened, opened.clock.at)["metrics"]["US stocks"] == (
        1, 1, "100.00%", "5.00%", "—", "—"
    )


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
    fake.install(monkeypatch, clock=opened.clock)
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

    opened.clock.at = late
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


def new_ledger(opened, capsys):
    ledger = opened.root / "kelly-paper/paper-kelly.sqlite"
    ledger.parent.mkdir(mode=0o700)
    audit(opened, capsys, "init", "--ledger", ledger)
    return ledger


def collect_receipts(opened, monkeypatch, capsys, package, transport):
    package.mkdir(mode=0o700, exist_ok=True)
    transport.install(monkeypatch, clock=opened.clock)
    return audit(
        opened,
        capsys,
        "collect-binance",
        "--output-dir",
        package,
        "--credentials",
        opened.home / ".config/trend-v3/paper-entry/binance-demo.json",
    )


def sync_package(opened, capsys, ledger, package):
    return audit(
        opened,
        capsys,
        "sync",
        "--ledger",
        ledger,
        "--receipts",
        package / "binance-manifest.json",
    )["kelly"]


def round_fixture(
    home,
    monkeypatch,
    capsys,
    *,
    short=False,
    order_id=62300,
    days=0,
    close_price="50050",
):
    now = NOW.replace(microsecond=120000) + timedelta(hours=int(short))
    opened, entry = open_btc(
        home,
        monkeypatch,
        capsys,
        now=now,
        order_id=order_id,
        quantity="0.002",
        short=short,
    )
    start = opened.clock.at
    opened.clock.at += timedelta(days=days, minutes=3)
    session = (
        crypto_exit.next_day_tab(home, opened, monkeypatch) if days else NATIVE_SESSION
    )
    close, info = exit_at_price(
        home,
        opened,
        monkeypatch,
        capsys,
        "v01" if days else "v03",
        btc_observation(opened, short=short)
        | {"labels": ["左侧结束" if short else "危险信号"]},
        order_id=order_id + 1,
        remaining="0",
        price=close_price,
        session=session,
    )
    return opened, [(entry, start, "0.05"), (close, opened.clock.at, "0.05")], info


def install_kelly_reader(monkeypatch):
    publish = crypto_exit.publish_fixture

    def publish_reader(home, evidence):
        info = publish(home, evidence)
        directory = evidence[3]
        original = directory / "reader-original.html"
        body = (
            original.read_text()
            .replace(
                "</html>",
                '<section id="kelly"><h2>当前凯利胜率</h2>'
                '<p class="positions-note">未接入</p></section></html>',
            )
            .encode()
        )
        original.write_bytes(body)
        (directory.parents[2] / f"{info['report_date']}.html").write_bytes(body)
        digest = sha256(body).hexdigest()
        upload_file = (
            home
            / ".config/trend-animals/daily-state"
            / f"{info['report_date']}.upload.json"
        )
        private_input(
            upload_file.parent,
            upload_file.name,
            json.loads(upload_file.read_bytes()) | {"sha256": digest},
        )
        info["report_sha256"] = digest
        private_input(directory, "report-verification.json", info)
        return info

    monkeypatch.setattr(crypto_exit, "publish_fixture", publish_reader)


def test_collection_observation_preserves_frozen_kelly_displays(
    tmp_path, monkeypatch, capsys
):
    install_kelly_reader(monkeypatch)
    opened, entry = open_btc(
        tmp_path,
        monkeypatch,
        capsys,
        now=NOW.replace(microsecond=120000),
        order_id=62310,
        quantity="0.003",
    )
    ledger = new_ledger(opened, capsys)
    package = tmp_path / "receipt"
    fills = [(entry, opened.clock.at, "0.06")]
    previous = []
    for revision, order_id, price, remaining, label, fee, wording in (
        ("v03", 62311, "53000", "0.002", "开香槟", "0.0212", "已止盈 1/3"),
        ("v04", 62312, "51500", "0", "危险信号", "0.0412", "费用及净结果待结算"),
    ):
        opened.clock.at += timedelta(minutes=3)
        result, info = exit_at_price(
            tmp_path,
            opened,
            monkeypatch,
            capsys,
            revision,
            btc_observation(opened) | {"labels": [label]},
            order_id=order_id,
            remaining=remaining,
            price=price,
        )
        fills.append((result, opened.clock.at, fee))
        refresh_report(opened.root, DAY, RELEASE, opened.clock.at)
        directory = opened.root / "reports/_evidence" / DAY / revision
        manifest = json.loads((directory / "paper-display.json").read_bytes())
        display = verified_display(opened.root, info, manifest=manifest)
        assert (
            manifest["presentation"] == "kelly-table-v7" and manifest["kelly"] is True
        )
        assert wording in display.decode()
        previous.append((info, manifest, display))

    opened.clock.at += timedelta(minutes=5)
    fake = ReceiptTransport(fills)
    fake.confirm_commissions()
    assert (
        collect_receipts(opened, monkeypatch, capsys, package, fake)["settlements"] == 1
    )
    assert sync_package(opened, capsys, ledger, package)["confirmed_samples"] == 1
    for info, manifest, display in previous:
        assert verified_display(opened.root, info, manifest=manifest) == display
    assert sql(
        ledger, "SELECT occurred_at FROM trade_events WHERE event_type='settle'"
    ) == [
        (opened.clock.at.astimezone(UTC).isoformat(timespec="microseconds"),),
    ]

    opened.clock.at += timedelta(minutes=1)
    evidence = crypto_exit.prepare_exits(opened.root, opened.clock.at, "v05", [])
    current = crypto_exit.publish_fixture(tmp_path, evidence)
    refresh_report(opened.root, DAY, RELEASE, opened.clock.at)
    display = verified_display(opened.root, current)
    assert "已结算 盈利 5.8776 USDT" in display.decode()
    assert display == (opened.root / "reports" / f"{DAY}.html").read_bytes()


def test_same_day_exit_results_require_the_verified_attempt(
    tmp_path, monkeypatch, capsys
):
    long_home, short_home = tmp_path / "long", tmp_path / "short"
    long_home.mkdir()
    short_home.mkdir()
    long, long_fills, long_info = round_fixture(
        long_home,
        monkeypatch,
        capsys,
        order_id=62320,
        close_price="52975",
    )
    long_fake = ReceiptTransport(long_fills)
    long_fake.confirm_commissions()
    package = long_home / "receipt"
    assert (
        collect_receipts(long, monkeypatch, capsys, package, long_fake)["settlements"]
        == 1
    )
    [long_row] = standalone_completed_exits(long.root, DAY, long.clock.at).values()
    short, short_fills, _ = round_fixture(
        short_home,
        monkeypatch,
        capsys,
        short=True,
        order_id=62330,
    )
    ledger = new_ledger(short, capsys)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "home", classmethod(lambda _: long_home))
        assert sync_package(long, capsys, ledger, package)["confirmed_samples"] == 1

    short_package = short_home / "receipt"
    short_fake = ReceiptTransport(short_fills)
    short.clock.at += timedelta(minutes=1)
    evidence = crypto_exit.prepare_exits(short.root, short.clock.at, "v04", [])
    later = crypto_exit.publish_fixture(short_home, evidence)
    report = frozen_report(short.root, DAY, "v04", RELEASE)
    directory = short.root / "reports/_evidence" / DAY / "v04"
    for already_imported in (False, True):
        if already_imported:
            result = collect_receipts(
                short, monkeypatch, capsys, short_package, short_fake
            )
            assert result["rounds_pending_costs"] == 1
            assert (
                sync_package(short, capsys, ledger, short_package)[
                    "closed_pending_costs"
                ]
                == 1
            )
        [short_row] = standalone_completed_exits(
            short.root, DAY, short.clock.at
        ).values()
        rows = [dict(long_row), dict(short_row)]
        with_exit_results(short.root, later, rows, short.clock.at)
        assert rows[1].get("net_pnl") is None
        assert Decimal(rows[0]["net_pnl"]) == Decimal("5.85")
        no_attempt = {
            key: value for key, value in long_row.items() if key != "exit_attempt"
        }
        with_exit_results(short.root, later, [no_attempt], short.clock.at)
        assert "net_pnl" not in no_attempt
        assert rows[0]["exit_attempt"] == long_fills[1][0]["clientOrderId"]
        assert rows[1]["exit_attempt"] == short_fills[1][0]["clientOrderId"]
        for status in (
            stored_status(
                short.root,
                DAY,
                short.clock.at,
                later,
                selection=report.selection,
                standalone_holdings=True,
            ),
            report_kelly(short.root, directory, report, short.clock.at)[
                "standalone_paper"
            ],
        ):
            [row] = status["held_exits"]
            assert row.get("net_pnl") is None and "exit_attempt" not in row
            assert "费用及净结果待结算" in render_exits([row])
    assert long_info["report_date"] == later["report_date"]
    stock_ledger = new_ledger(long, capsys)
    with (
        closing(sqlite3.connect(ledger)) as source,
        closing(sqlite3.connect(stock_ledger)) as dest,
    ):
        source.backup(dest)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "home", classmethod(lambda _: long_home))
        long.clock.at = short.clock.at
        evidence = crypto_exit.prepare_exits(long.root, long.clock.at, "v04", [])
        long_later = crypto_exit.publish_fixture(long_home, evidence)
        selection = frozen_report(long.root, DAY, "v04", RELEASE).selection
        status = stored_status(
            long.root,
            DAY,
            long.clock.at,
            long_later,
            selection=selection,
            standalone_holdings=True,
        )
    [row] = status["held_exits"]
    assert "exit_attempt" not in row
    assert "已结算 盈利 5.85 USDT" in render_exits([row])


@pytest.mark.parametrize(
    ("filled", "remaining"), [("0.0006", "0.0014"), ("0", "0.002")]
)
def test_cancelled_full_close_recovery_settles_terminal_attempt(
    tmp_path,
    monkeypatch,
    capsys,
    filled,
    remaining,
):
    opened, entry = open_btc(
        tmp_path,
        monkeypatch,
        capsys,
        now=NOW.replace(microsecond=120000),
        order_id=62340,
        quantity="0.002",
    )
    fills = [(entry, opened.clock.at, "0.06")]
    opened.clock.at += timedelta(minutes=3)
    signal = btc_observation(opened) | {"labels": ["危险信号"]}
    first, _, cli = crypto_exit.plan_exit_edition(
        tmp_path, opened, capsys, "v03", [signal]
    )
    crypto_exit.fill_reduction(
        opened.http,
        order_id=62341,
        remaining=remaining,
        status="EXPIRED",
        filled=filled,
    )
    crypto_exit.confirm_exit(tmp_path, opened, first)
    opened.http.calls.clear()
    assert exercise_paper_fixture([*cli, "approve", first["id"]]) == 0
    [result] = crypto_exit.tab_results(capsys)
    assert result["state"] == "cancelled"
    [(_, order)] = binance_writes(opened.http)
    cancelled = opened.http.responses["GET", "/fapi/v1/order"](
        {"origClientOrderId": order["newClientOrderId"]},
    )
    fills.append((cancelled, opened.clock.at, "0.01" if Decimal(filled) else "0"))
    opened.clock.at += timedelta(seconds=1)
    assert exercise_paper_fixture([*cli, "reconcile", first["id"]]) == 0
    capsys.readouterr()
    opened.clock.at += timedelta(minutes=1)
    terminal, _ = exit_at_price(
        tmp_path,
        opened,
        monkeypatch,
        capsys,
        "v04",
        signal,
        order_id=62342,
        remaining="0",
        price="50050",
    )
    fills.append((terminal, opened.clock.at, "0.02"))
    fake = ReceiptTransport(fills)
    fake.confirm_commissions()
    ledger = new_ledger(opened, capsys)
    package = tmp_path / "receipt"
    summary = collect_receipts(opened, monkeypatch, capsys, package, fake)
    assert summary["orders"] == 3 and summary["deals"] == (3 if Decimal(filled) else 2)
    assert sync_package(opened, capsys, ledger, package)["confirmed_samples"] == 1
    assert sql(ledger, "SELECT exit_attempt FROM held_exit_rounds") == [
        (terminal["clientOrderId"],),
    ]
    assert sql(ledger, "SELECT net_pnl FROM rounds") == [
        ("-0.02" if Decimal(filled) else "0.02",),
    ]


def test_recollection_retains_funding_observation_and_historical_metrics(
    tmp_path,
    monkeypatch,
    capsys,
):
    opened, fills, _ = round_fixture(tmp_path, monkeypatch, capsys)
    ledger = new_ledger(opened, capsys)
    package = tmp_path / "receipt"
    fake = ReceiptTransport(fills)
    fake.confirm_commissions()
    opened.clock.at += timedelta(minutes=1)
    t1 = opened.clock.at
    collect_receipts(opened, monkeypatch, capsys, package, fake)
    assert sync_package(opened, capsys, ledger, package)["confirmed_samples"] == 1
    before = kelly_for(opened, t1)
    assert before["metrics"]["BTC"] == (1, 1, "0.00%", "0.00%", "—", "—")
    exchange_at = fills[0][1] + timedelta(seconds=5)
    fake.income["FUNDING_FEE"] = [
        {
            "symbol": "BTCUSDT",
            "asset": "USDT",
            "incomeType": "FUNDING_FEE",
            "tranId": 62400,
            "income": "-0.20",
            "time": int(exchange_at.timestamp() * 1000),
        }
    ]
    opened.clock.at += timedelta(minutes=1)
    t2 = opened.clock.at
    collect_receipts(opened, monkeypatch, capsys, package, fake)
    assert sync_package(opened, capsys, ledger, package)["confirmed_samples"] == 1
    assert kelly_for(opened, t1)["metrics"] == before["metrics"]
    assert kelly_for(opened, t2)["metrics"]["BTC"][3] == "-0.20%"
    document = package / "binance-normalized.json"
    [settlement] = json.loads(document.read_bytes())["settlements"]
    assert settlement["confirmed_at"] == t1.astimezone(UTC).isoformat(
        timespec="microseconds"
    )
    assert settlement["funding_fees"] == [
        {
            "tran_id": "62400",
            "amount": "-0.2",
            "exchange_at": exchange_at.astimezone(UTC).isoformat(
                timespec="microseconds"
            ),
            "occurred_at": t2.astimezone(UTC).isoformat(timespec="microseconds"),
        }
    ]
    original_events = sql(ledger, "SELECT * FROM trade_events ORDER BY rowid")
    opened.clock.at += timedelta(minutes=1)
    collect_receipts(opened, monkeypatch, capsys, package, fake)
    sync_package(opened, capsys, ledger, package)
    assert sql(ledger, "SELECT * FROM trade_events ORDER BY rowid") == original_events
    assert json.loads(document.read_bytes())["settlements"] == [settlement]

    original = document.read_bytes()
    [funding] = fake.income["FUNDING_FEE"]
    for changes in (
        [],
        [funding | {"income": "-0.21"}],
        [funding | {"time": funding["time"] + 1}],
    ):
        fake.income["FUNDING_FEE"] = changes
        with pytest.raises(SystemExit) as exc:
            collect_receipts(opened, monkeypatch, capsys, package, fake)
        assert exc.value.code == 1 and document.read_bytes() == original
        capsys.readouterr()


def test_commissions_deduplicate_only_identical_transactions(
    tmp_path, monkeypatch, capsys
):
    opened, fills, _ = round_fixture(tmp_path, monkeypatch, capsys)
    fake = ReceiptTransport(fills)
    fake.confirm_commissions()
    original = list(fake.income["COMMISSION"])
    first = original[0]
    for index, (extra, expected) in enumerate(
        (
            (first, 1),
            (first | {"tranId": first["tranId"] + 1_000_000}, 0),
            (first | {"time": first["time"] + 1}, 0),
        )
    ):
        fake.income["COMMISSION"] = [*original, extra]
        summary = collect_receipts(
            opened, monkeypatch, capsys, tmp_path / str(index), fake
        )
        assert summary["settlements"] == expected
        assert summary["rounds_pending_costs"] == 1 - expected


@pytest.mark.parametrize(
    ("record", "field", "value"),
    [
        ("order", "positionSide", "SHORT"),
        ("order", "reduceOnly", False),
        ("order", "type", "LIMIT"),
        ("fill", "side", "BUY"),
        ("fill", "side", None),
        ("fill", "positionSide", "SHORT"),
        ("fill", "positionSide", None),
        ("fill", "quoteQty", "123"),
        ("fill", "quoteQty", None),
    ],
)
def test_collection_rejects_unverified_one_way_market_execution(
    tmp_path,
    monkeypatch,
    capsys,
    record,
    field,
    value,
):
    opened, fills, _ = round_fixture(tmp_path, monkeypatch, capsys)
    fake = ReceiptTransport(fills)
    close_id = str(fills[1][0]["orderId"])
    changed = (fake.orders if record == "order" else fake.trades)[close_id]
    if value is None:
        del changed[field]
    else:
        changed[field] = value
    package = tmp_path / "receipt"
    with pytest.raises(SystemExit) as exc:
        collect_receipts(opened, monkeypatch, capsys, package, fake)
    assert exc.value.code == 1
    assert not (package / "binance-manifest.json").exists()


def test_collection_reconciles_a_round_open_for_eight_days(
    tmp_path, monkeypatch, capsys
):
    opened, fills, _ = round_fixture(tmp_path, monkeypatch, capsys, days=8)
    assert fills[1][1] - fills[0][1] > timedelta(days=8)
    fake = ReceiptTransport(fills, now=opened.clock.at)
    fake.confirm_commissions()
    package = tmp_path / "receipt"
    ledger = new_ledger(opened, capsys)
    assert collect_receipts(opened, monkeypatch, capsys, package, fake)["deals"] == 2
    assert sync_package(opened, capsys, ledger, package)["confirmed_samples"] == 1
    assert sql(ledger, "SELECT net_pnl FROM rounds") == [("0",)]


def test_kelly_preserves_usdt_average_precision():
    trades = [
        {
            "code": code,
            "currency": currency,
            "buy_average": buy,
            "sell_average": sell,
            "closed_at": DAY,
            "date": DAY,
            "revision": "v02",
            "net_pnl": "0",
        }
        for code, currency, buy, sell in (
            ("CC.XUSDT", "USDT", "0.0031", "0.0049"),
            ("CC.BTCUSDT", "USDT", "50656.10", "50700"),
            ("US.ABC", "USD", "12.345", "12.351"),
        )
    ]
    metrics = (3, 3, "0.00%", "0.00%", "—", "—")
    markup = render_kelly(
        {
            "date": DAY,
            "revision": "v02",
            "groups": ["Class"],
            "trades": [],
            "metrics": {"Class": metrics},
            "held_exit_cohorts": {
                "Class": [{"discipline": "v3.3", "metrics": metrics, "trades": trades}],
            },
        },
        DAY,
        "v02",
        table_version=7,
    )
    assert "买入均价 0.0031 USDT · 卖出均价 0.0049 USDT" in markup
    assert "买入均价 50656.10 USDT · 卖出均价 50700.00 USDT" in markup
    assert "买入均价 12.34 USD · 卖出均价 12.35 USD" in markup


def write_pre_crypto_display(root, info, at, body):
    day, revision = info["report_date"], info["revision"]
    manifest = {
        "report_date": day,
        "revision": revision,
        "source": info["source"],
        "source_sha256": info["report_sha256"],
        "as_of": at.isoformat(),
        "presentation": "kelly-table-v7",
        "kelly": True,
        "display_sha256": sha256(body).hexdigest(),
    }
    directory = root / "reports/_evidence" / day / revision
    path = private_input(directory, "paper-display.json", manifest)
    (root / "reports" / f"{day}.html").write_bytes(body)
    return path, manifest


@pytest.mark.parametrize("quantity", ["1", "0.003"])
def test_pre_crypto_display_manifest_authenticates_open_btc(
    tmp_path, monkeypatch, capsys, quantity,
):
    opened, _ = open_btc(
        tmp_path,
        monkeypatch,
        capsys,
        now=NOW,
        order_id=62410,
        quantity=quantity,
    )
    directory = opened.root / "reports/_evidence" / DAY / "v02"
    info_path = directory / "report-verification.json"
    info = json.loads(info_path.read_bytes())
    source_reader = directory / "reader-original.html"
    reader = opened.root / "reports" / f"{DAY}.html"
    original = (
        source_reader.read_text()
        .replace(
            "</html>",
            '<section id="kelly"><h2>当前凯利胜率</h2>'
            '<p class="positions-note">未接入</p></section></html>',
        )
        .encode()
    )
    source_reader.write_bytes(original)
    info["report_sha256"] = sha256(original).hexdigest()
    private_input(directory, info_path.name, info)
    report = frozen_report(opened.root, DAY, "v02", RELEASE)
    paper = stored_status(
        opened.root,
        DAY,
        opened.clock.at,
        info,
        selection=report.selection,
        standalone_holdings=True,
    )
    kelly = kelly_for(opened, opened.clock.at)
    assert [(trade["code"], trade["quantity"]) for trade in kelly["trades"]] == [
        ("CC.BTCUSDT", quantity),
    ]
    # The old table only rendered integer fills, with the opening alias and no unit.
    base = display_bytes(
        original,
        paper,
        DAY,
        "v02",
        kelly=kelly if quantity == "1" else kelly | {"trades": []},
        presentation="kelly-table-v7",
    )
    if quantity == "1":
        code = "（CC.BTCUSDT）".encode()
        assert base.count(code) == base.count(b"<span>1 BTC</span>") == 1
        base = base.replace(code, "（BTC-USD）".encode()).replace(
            b"<span>1 BTC</span>", b"<span>1 </span>",
        )
    manifest_path, manifest = write_pre_crypto_display(
        opened.root, info, opened.clock.at, base,
    )
    assert verified_display(opened.root, info) == base

    refresh_report(opened.root, DAY, RELEASE, opened.clock.at)
    refreshed = json.loads(manifest_path.read_bytes())
    assert refreshed["presentation"] == "kelly-table-v7"
    assert refreshed["crypto_kelly"] is True
    display = verified_display(opened.root, info)
    assert display == reader.read_bytes()
    assert display != base and f"<span>{quantity} BTC</span>" in display.decode()
    assert "（CC.BTCUSDT）" in display.decode()
    assert verified_display(opened.root, info, manifest=manifest) == base
    with pytest.raises(ValueError, match="daily display presentation is unavailable"):
        verified_display(opened.root, info, manifest=refreshed | {"crypto_kelly": 1})


def test_pre_crypto_display_keeps_later_futu_exit_pending(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    root, settled_at = stock_exit.settle_stock_exit(
        tmp_path, monkeypatch, capsys, delivery_host,
    )
    at = settled_at.astimezone(TAIPEI) + timedelta(minutes=1)
    release = "4" * 40
    _, reader, info = stock_exit.later_edition(
        tmp_path, root, at, release, "v3.3", revision="v09",
    )
    day = info["report_date"]
    assert day == DAY
    private_input(
        root / "reports/_evidence" / day,
        "latest-revision.json",
        {"report_date": day, "revision": "v09"},
    )
    assert refresh_report(root, day, release, at)
    display = reader.read_bytes()
    settled = "已结算 亏损 -143 USD".encode()
    pending = "费用及净结果待结算".encode()
    assert display.count(settled) == 1
    base = display.replace(settled, pending)
    path, manifest = write_pre_crypto_display(root, info, at, base)
    assert verified_display(root, info) == base

    refresh_report(root, day, release, at)
    refreshed = json.loads(path.read_bytes())
    assert refreshed["crypto_kelly"] is True
    assert refreshed["presentation"] == "kelly-table-v7"
    assert verified_display(root, info) == reader.read_bytes() == display
    assert verified_display(root, info, manifest=manifest) == base


def freeze_kelly_display(opened, info):
    day, revision = info["report_date"], info["revision"]
    refresh_report(opened.root, day, RELEASE, opened.clock.at)
    directory = opened.root / "reports/_evidence" / day / revision
    manifest = json.loads((directory / "paper-display.json").read_bytes())
    assert manifest["as_of"] == opened.clock.at.isoformat()
    return manifest, verified_display(opened.root, info, manifest=manifest)


def funding_record(at, tran_id, amount):
    return {
        "symbol": "BTCUSDT",
        "asset": "USDT",
        "incomeType": "FUNDING_FEE",
        "tranId": tran_id,
        "income": amount,
        "time": int(at.timestamp() * 1000),
    }


def test_binance_settlement_and_funding_first_import_preserve_intervening_displays(
    tmp_path,
    monkeypatch,
    capsys,
):
    install_kelly_reader(monkeypatch)
    opened, fills, _ = round_fixture(
        tmp_path,
        monkeypatch,
        capsys,
        close_price="50100",
    )
    ledger = new_ledger(opened, capsys)
    package = tmp_path / "receipt"
    fake = ReceiptTransport(fills)
    collect_receipts(opened, monkeypatch, capsys, package, fake)
    assert sync_package(opened, capsys, ledger, package)["closed_pending_costs"] == 1

    opened.clock.at += timedelta(seconds=10)
    fake.confirm_commissions()
    collect_receipts(opened, monkeypatch, capsys, package, fake)
    opened.clock.at += timedelta(seconds=10)
    pending_edition = crypto_exit.prepare_exits(opened.root, opened.clock.at, "v04", [])
    info = crypto_exit.publish_fixture(tmp_path, pending_edition)
    pending_manifest, pending_display = freeze_kelly_display(opened, info)
    assert "费用及净结果待结算" in pending_display.decode()
    opened.clock.at += timedelta(seconds=10)
    t3 = opened.clock.at
    assert sync_package(opened, capsys, ledger, package)["confirmed_samples"] == 1
    assert (
        verified_display(opened.root, info, manifest=pending_manifest)
        == pending_display
    )
    _, settled = freeze_kelly_display(opened, info)
    assert "已结算 盈利 0.10 USDT" in settled.decode()

    opened.clock.at += timedelta(seconds=10)
    fake.income["FUNDING_FEE"] = [
        funding_record(fills[0][1] + timedelta(seconds=3), 62420, "-0.20"),
    ]
    collect_receipts(opened, monkeypatch, capsys, package, fake)
    opened.clock.at += timedelta(seconds=10)
    evidence = crypto_exit.prepare_exits(opened.root, opened.clock.at, "v05", [])
    later = crypto_exit.publish_fixture(tmp_path, evidence)
    old_funding_manifest, old_funding_display = freeze_kelly_display(opened, later)
    assert "已结算 盈利 0.10 USDT" in old_funding_display.decode()

    opened.clock.at += timedelta(seconds=10)
    t6 = opened.clock.at
    assert sync_package(opened, capsys, ledger, package)["confirmed_samples"] == 1
    assert (
        verified_display(
            opened.root,
            later,
            manifest=old_funding_manifest,
        )
        == old_funding_display
    )
    _, adjusted = freeze_kelly_display(opened, later)
    assert "已结算 亏损 -0.10 USDT" in adjusted.decode()
    assert sql(
        ledger,
        """
        SELECT occurred_at FROM trade_events
        WHERE event_type='settle' OR event_key LIKE 'binance-funding/%'
        ORDER BY occurred_at
    """,
    ) == [
        (t3.astimezone(UTC).isoformat(timespec="microseconds"),),
        (t6.astimezone(UTC).isoformat(timespec="microseconds"),),
    ]


def test_binance_fresh_collection_directory_replays_existing_ledger(
    tmp_path,
    monkeypatch,
    capsys,
):
    opened, fills, _ = round_fixture(tmp_path, monkeypatch, capsys)
    ledger = new_ledger(opened, capsys)
    fake = ReceiptTransport(fills)
    fake.confirm_commissions()
    event = funding_record(fills[0][1] + timedelta(seconds=3), 62430, "-0.20")
    fake.income["FUNDING_FEE"] = [event]
    first = tmp_path / "dir1"
    collect_receipts(opened, monkeypatch, capsys, first, fake)
    assert sync_package(opened, capsys, ledger, first)["confirmed_samples"] == 1
    tables = ("rounds", "trade_events", "held_exit_rounds")
    original = {table: sql(ledger, f"SELECT * FROM {table}") for table in tables}

    opened.clock.at += timedelta(seconds=10)
    second = tmp_path / "dir2"
    collect_receipts(opened, monkeypatch, capsys, second, fake)
    assert sync_package(opened, capsys, ledger, second)["confirmed_samples"] == 1
    assert {
        table: sql(ledger, f"SELECT * FROM {table}") for table in tables
    } == original

    for name, funding in (
        ("mutated", [event | {"income": "-0.21"}]),
        ("omitted", []),
    ):
        opened.clock.at += timedelta(seconds=10)
        rejected = tmp_path / name
        fake.income["FUNDING_FEE"] = funding
        collect_receipts(opened, monkeypatch, capsys, rejected, fake)
        with pytest.raises(SystemExit) as exc:
            sync_package(opened, capsys, ledger, rejected)
        assert exc.value.code == 1
        capsys.readouterr()
        assert {
            table: sql(ledger, f"SELECT * FROM {table}") for table in tables
        } == original

    extended = tmp_path / "superset"
    fake.income["FUNDING_FEE"] = [
        event,
        funding_record(fills[0][1] + timedelta(seconds=5), 62431, "+0.05"),
    ]
    collect_receipts(opened, monkeypatch, capsys, extended, fake)
    opened.clock.at += timedelta(seconds=10)
    assert sync_package(opened, capsys, ledger, extended)["confirmed_samples"] == 1
    events = sql(ledger, "SELECT * FROM trade_events")
    assert events[:-1] == original["trade_events"]
    assert len(events) == len(original["trade_events"]) + 1
    assert sql(ledger, "SELECT net_pnl FROM rounds") == [("-0.15",)]


def test_exit_settlement_follows_verified_attempt_across_taipei_midnight(
    tmp_path,
    monkeypatch,
    capsys,
):
    install_kelly_reader(monkeypatch)
    opened, entry = open_btc(
        tmp_path,
        monkeypatch,
        capsys,
        now=NOW,
        order_id=62440,
        quantity="0.002",
    )
    entry_at = opened.clock.at
    opened.clock.at = opened.clock.at.replace(hour=23, minute=59, second=57)
    signal = btc_observation(opened) | {"labels": ["危险信号"]}
    close_plan, _, cli = crypto_exit.plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v03",
        [signal],
    )
    crypto_exit.fill_reduction(opened.http, order_id=62441, remaining="0.002")
    submit = opened.http.responses["POST", "/fapi/v1/order"]

    def profitable_close(params):
        receipt = submit(params)
        receipt.update(avgPrice="50100", cumQuote="100.2")
        return receipt

    opened.http.responses["POST", "/fapi/v1/order"] = profitable_close
    crypto_exit.confirm_exit(tmp_path, opened, close_plan)
    opened.http.calls.clear()
    assert exercise_paper_fixture([*cli, "approve", close_plan["id"]]) == 0
    capsys.readouterr()
    final_fill_at = opened.clock.at
    assert final_fill_at.strftime("%H:%M:%S%z") == "23:59:59+0800"
    [(_, sent)] = binance_writes(opened.http)
    order = opened.http.responses["GET", "/fapi/v1/order"](
        {"origClientOrderId": sent["newClientOrderId"]},
    )
    assert standalone_completed_exits(opened.root, DAY, final_fill_at) == {}

    opened.clock.at += timedelta(seconds=6)
    [risk] = opened.http.responses["GET", "/fapi/v2/positionRisk"](
        {"symbol": "BTCUSDT"}
    )
    risk["positionAmt"] = "0"
    opened.http.responses["GET", "/fapi/v2/account"]["positions"].clear()
    assert exercise_paper_fixture([*cli, "reconcile", close_plan["id"]]) == 0
    capsys.readouterr()
    new_day = opened.clock.at.date().isoformat()
    [closed] = standalone_completed_exits(
        opened.root, new_day, opened.clock.at
    ).values()
    assert (
        closed["closed_at"] == new_day
        and closed["exit_attempt"] == order["clientOrderId"]
    )

    ledger = new_ledger(opened, capsys)
    fake = ReceiptTransport([(entry, entry_at, "0.05"), (order, final_fill_at, "0.05")])
    fake.confirm_commissions()
    package = tmp_path / "receipt"
    opened.clock.at += timedelta(seconds=5)
    collect_receipts(opened, monkeypatch, capsys, package, fake)
    assert sync_package(opened, capsys, ledger, package)["confirmed_samples"] == 1
    assert sql(ledger, "SELECT closed_at FROM rounds") == [
        (final_fill_at.astimezone(UTC).isoformat(timespec="microseconds"),),
    ]
    evidence = crypto_exit.prepare_exits(opened.root, opened.clock.at, "v01", [])
    next_info = crypto_exit.publish_fixture(tmp_path, evidence)
    _, display = freeze_kelly_display(opened, next_info)
    assert "已结算 盈利 0.10 USDT" in display.decode()
    assert "费用及净结果待结算" not in display.decode()
