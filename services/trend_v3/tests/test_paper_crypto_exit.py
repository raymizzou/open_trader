"""Offline report-to-execution contracts for Binance Demo perpetual exits."""

import json
import os
import re
from datetime import timedelta
from decimal import Decimal
from hashlib import sha256
from multiprocessing import get_context
from types import SimpleNamespace

import pytest
from test_held_exit import use_calendar_response
from test_paper_binance import order_receipt
from test_paper_crypto_exec import (
    FilledOpenD,
    advance_to_us_open,
    binance_writes,
    configure_tab,
    demo_execution_http,
    fill_orders,
    position_bodies,
    tab_command,
    tab_results,
)
from test_paper_crypto_plan import NOW, crypto_bridge, market_rules
from test_paper_entry import (
    DAY,
    NATIVE_LAUNCH,
    NATIVE_SESSION,
    OPEN,
    RELEASE,
    PlanningOpenD,
    approve_fixture_security,
    exercise_paper_fixture,
    fixture_card_service,
    private_input,
    run_daily_plan,
    show_plan,
    tab_record,
)

from trend_v3 import paper_authority, paper_cli
from trend_v3.kelly_paper_source import (
    frozen_report,
    held_exit_attempts,
    read_execution,
)
from trend_v3.kelly_report import (
    _gross_held_exits,
    completed_held_exits,
    standalone_completed_exits,
)
from trend_v3.market_calendars import target_dates
from trend_v3.paper_calendar import (
    CALENDAR_FILE,
    acquire_calendar,
    market_for_code,
    verified_calendars,
)
from trend_v3.paper_entry import PaperEntry, fingerprint
from trend_v3.paper_evidence import BRIDGE_SCHEMA, BRIDGE_SCOPE
from trend_v3.paper_exit import (
    OBSERVATION_SCHEMA,
    OBSERVATIONS,
    _observations,
    exit_reasons,
    placed_exit_codes,
    retained_exits,
    same_round_available,
    scheduled_policy,
    stock_origins,
)
from trend_v3.paper_futu import (
    BrokerUnavailable,
    FutuPaperBroker,
    OrderPreflightRejected,
)
from trend_v3.paper_held_window import WINDOW_FILE
from trend_v3.paper_public import render_simulation
from trend_v3.paper_report import (
    prepare_report_evidence,
    refresh_report,
    verified_display,
)
from trend_v3.paper_risk import Portfolio, existing_reservations
from trend_v3.paper_store import transaction


def open_crypto(
    home,
    monkeypatch,
    capsys,
    *,
    btc=True,
    eth=True,
    partial=None,
    eth_partial_rules=True,
    sdk=None,
    start_at=None,
):
    http = demo_execution_http(eth=eth)
    start = start_at or (
        NOW if sdk is None else NOW.replace(hour=8, minute=29, second=58)
    )
    fixture = crypto_bridge(home, btc=btc, eth=eth, stock=sdk is not None, cutoff=start)
    root, _, _, _, selection, _ = fixture
    fills = {}
    if btc:
        for path, field in (
            ("/fapi/v1/ticker/price", "price"),
            ("/fapi/v1/premiumIndex", "markPrice"),
        ):
            response = http.responses["GET", path]
            http.responses["GET", path] = (
                lambda params, response=response, field=field: (
                    response(params) | {field: "102000"}
                    if params["symbol"] == "BTCUSDT"
                    else response(params)
                )
            )
        fills["BTCUSDT"] = (62101, "0.0019", "193.8")
    if eth:
        fills["ETHUSDT"] = (62102, "0.066", "198")
    if partial is not None:
        symbol, quantity, cost = partial
        fills[symbol] = (fills[symbol][0], quantity, cost)
        if symbol == "ETHUSDT" and eth_partial_rules:
            http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"][1] = market_rules(
                "ETH",
                "0.0001",
                "0.001",
                "20",
            )
    fill_orders(http, fills)
    submit = http.responses["POST", "/fapi/v1/order"]
    position_risk = http.responses["GET", "/fapi/v2/positionRisk"]
    account = http.responses["GET", "/fapi/v2/account"]

    def fill_and_update_inventory(params):
        receipt = submit(params)
        symbol = params["symbol"]
        quantity = receipt["executedQty"]
        if quantity != params["quantity"]:
            receipt["status"] = "CANCELED"
        if params["side"] == "SELL":
            quantity = "-" + quantity
        [risk] = position_risk({"symbol": symbol})
        position = {
            "symbol": symbol,
            "positionSide": "BOTH",
            "positionAmt": quantity,
            "entryPrice": receipt["avgPrice"],
            "unrealizedProfit": "1.25",
        }
        risk.update(position)
        account["positions"].append(position)
        return receipt

    http.responses["POST", "/fapi/v1/order"] = fill_and_update_inventory
    plan, database, clock = configure_tab(
        home, fixture, http, monkeypatch, capsys, sdk=sdk, now=start
    )
    if partial is None:
        assert {
            line["code"]: line["quantity"]
            for line in plan["lines"]
            if line["code"].startswith("CC.")
        } == {f"CC.{symbol}": fill[1] for symbol, fill in fills.items()}
    tab_record(home, "user", "确认全部", clock.at)
    if sdk is not None:
        advance_to_us_open(monkeypatch, clock)
    assert tab_command("cycle", plan["id"]) == 0
    if sdk is not None:
        clock.at = OPEN + timedelta(seconds=1)
        approve_fixture_security(fixture_card_service(home, lambda: clock.at), DAY,
                                 "US.ABC", 100)
    if partial is not None:
        assert tab_command("reconcile", plan["id"]) == 0
    capsys.readouterr()
    positions = position_bodies(database)
    assert all(p["attribution_verified"] is True for p in positions.values())
    assert set(positions) == {f"CC.{symbol}" for symbol in fills} | (
        {"US.ABC"} if sdk else set()
    )
    discipline = home / ".config/trend-animals/skill-releases" / RELEASE / "纪律.md"
    discipline.parent.mkdir(parents=True, exist_ok=True)
    discipline.write_text("# 趋势交易纪律 v3.3（测试）\n")
    discipline.chmod(0o600)
    orders = {
        params["symbol"]: params["newClientOrderId"]
        for path, params in binance_writes(http)
        if path == "/fapi/v1/order"
    }
    instruments = {
        row["code"]: row["identity"]
        for row in selection["daily_bridge"]["observations"]
    }
    return SimpleNamespace(
        root=root,
        instruments=instruments,
        orders=orders,
        positions=positions,
        http=http,
        database=database,
        clock=clock,
        live=fixture[1],
    )


def prepare_exits(
    root,
    now,
    revision,
    observations,
    *,
    continuous=True,
    calendar_sdk=None,
    calendar_capture=None,
    omit_instrument_type=(),
):
    report_day = now.date().isoformat()
    data_day = (now.date() - timedelta(days=1)).isoformat()
    directory = root / "reports/_evidence" / report_day / revision
    directory.parent.mkdir(mode=0o700, exist_ok=True)
    directory.mkdir(mode=0o700)
    target = {
        "state": "verified",
        "source": "continuous calendar",
        "kind": "continuous",
        "report_date": report_day,
        "basis_date": data_day,
    }
    projection = {
        "date": report_day,
        "cutoff": now.isoformat(),
        "long": [],
        "short": [],
        "selection_mode": "threshold-v1",
        "board_date": data_day,
        "board_version": "fixture-board",
        "collection": {
            "targets": {"BOARD": data_day}
            | ({"CRYPTO": data_day} if continuous else {}),
            "target_evidence": {"BOARD": target}
            | ({"CRYPTO": target} if continuous else {}),
            "parent_board": {
                "state": "verified",
                "complete": True,
                "source": "offline board fixture",
                "data_date": data_day,
                "version": "fixture-board",
                "row_count": 1,
                "observed_at": now.isoformat(),
                "groups": [{"name": "Neutral asset class", "strength": 50}],
            },
        },
    }
    info = {
        "report_date": report_day,
        "revision": revision,
        "cutoff": now.isoformat(),
        "source": {"commit": RELEASE},
    }
    if calendar_capture is not None:
        calendar, start = calendar_capture
        window = private_input(
            directory,
            WINDOW_FILE,
            {
                "schema": "trend-v3-held-window/v1",
                "report_date": report_day,
                "source_revision": revision,
                "source_release": RELEASE,
                "launch": {
                    "day": report_day,
                    "name": f"trend507-{report_day}",
                    "created_ms": int(start.timestamp() * 1000),
                },
            },
        )
        path = private_input(directory, CALENDAR_FILE, calendar)
        collection = projection["collection"]
        for name, file in (("held_window", window), ("held_market_calendar", path)):
            collection[name] = {
                "sha256": sha256(file.read_bytes()).hexdigest(),
                "source_revision": revision,
                "source_release": RELEASE,
            }
        calendars = verified_calendars(
            calendar, report_day, revision, RELEASE, now, window_start=start
        )
        collection["target_evidence"].update(calendars)
        collection["targets"].update(
            target_dates(
                report_day,
                {key: value for key, value in calendars.items() if value is not None},
            )
        )
    if calendar_sdk is not None:
        broker = FutuPaperBroker({"port": 11111}, sdk=calendar_sdk)
        try:
            calendar = acquire_calendar(
                broker,
                report_day,
                revision,
                RELEASE,
                [{"code": "US.ABC", "market": "US"}],
                clock=lambda: now - timedelta(seconds=2),
            )
        finally:
            broker.close()
        path = private_input(directory, CALENDAR_FILE, calendar)
        collection = projection["collection"]
        collection["held_market_calendar"] = {
            "sha256": sha256(path.read_bytes()).hexdigest(),
            "source_revision": revision,
            "source_release": RELEASE,
        }
        calendars = verified_calendars(calendar, report_day, revision, RELEASE, now)
        collection["target_evidence"].update(calendars)
        collection["targets"].update(
            {market: max(proof["sessions"]) for market, proof in calendars.items()}
        )
    private_input(directory, "reader-projection.json", projection)
    private_input(directory, "selection-draft.json", info)
    records = []
    for number, fields in enumerate(observations):
        image = directory / f"held-exit-{number}.png"
        image.write_bytes(b"offline official surface fixture")
        image.chmod(0o600)
        row = {
            "market": "CRYPTO",
            "instrument_type": "spot",
            "data_date": data_day,
            "observed_at": (now - timedelta(seconds=1)).isoformat(),
            "updated_at": now.replace(hour=0, minute=0, second=0).isoformat(),
            "surface": "official-detail",
            "labels": [],
            "frame": {
                "path": image.name,
                "sha256": sha256(image.read_bytes()).hexdigest(),
            },
        } | fields
        if number in omit_instrument_type:
            del row["instrument_type"]
        record = private_input(directory, f"held-exit-{number}.json", row)
        records.append(
            {"path": record.name, "sha256": sha256(record.read_bytes()).hexdigest()}
        )
    private_input(
        directory,
        OBSERVATIONS,
        info
        | {
            "schema": OBSERVATION_SCHEMA,
            "source_release": RELEASE,
            "records": records,
        },
    )

    def empty_bridge(_directory, _report, selection):
        return {
            **{key: selection[key] for key in BRIDGE_SCOPE},
            "schema": BRIDGE_SCHEMA,
            "private_version": "f" * 64,
            "observations": [],
        }

    prepare_report_evidence(
        root, report_day, revision, RELEASE, observation_builder=empty_bridge
    )
    selection = json.loads((directory / "selection-evidence.json").read_bytes())
    return projection, selection, info, directory


def test_scheduled_capture_derives_crypto_calendar_without_opend(
    tmp_path, monkeypatch, capsys
):
    class OfflineOpenD:
        def __init__(self):
            self.calls = []

        def planning_quote(self, method, **query):
            self.calls.append((method, query["code"]))
            raise BrokerUnavailable("OpenD is offline")

    opened = open_crypto(
        tmp_path, monkeypatch, capsys, eth=False, start_at=NOW.replace(hour=0, minute=1)
    )
    now = NOW.replace(hour=0, minute=5, second=1)
    date = now.date().isoformat()
    start = now.replace(hour=21, minute=0) - timedelta(days=1)
    origins = stock_origins(opened.root, now)
    assert [row["code"] for row in origins] == ["CC.BTCUSDT"]
    broker = OfflineOpenD()
    calendar = acquire_calendar(
        broker, date, "v03", RELEASE, origins, clock=lambda: start
    )
    assert broker.calls == []
    evidence = prepare_exits(
        opened.root,
        now,
        "v03",
        [btc_exit_observation(opened, "危险信号")],
        continuous=False,
        calendar_capture=(calendar, start),
    )
    [frozen] = evidence[1]["held_exits"]["rows"]
    assert frozen["state"] == "due"
    projection, _, _, directory = evidence
    document = json.loads((directory / OBSERVATIONS).read_bytes())
    checked, complete, unverified = _observations(
        directory, document, projection, now, capture_temperature=True
    )
    assert complete is True and unverified == set()
    assert checked[("CC.BTCUSDT", "CRYPTO", opened.instruments["BTC-USD"])] == [
        frozen["proof"]
    ]
    [retained] = retained_exits(*evidence)
    assert retained["state"] == "due"
    assert retained["proof"]["data_date"] == start.date().isoformat()
    assert market_for_code("CC.BTCUSDT") == "CRYPTO"

    def verify(document):
        return verified_calendars(
            document, date, "v03", RELEASE, now, window_start=start
        )

    [receipt] = calendar["receipts"]
    regular = acquire_calendar(broker, date, "v03", RELEASE, origins, clock=lambda: now)
    assert verify(regular)["CRYPTO"]["basis_date"] == start.date().isoformat()
    early = acquire_calendar(
        broker, date, "v03", RELEASE, origins, clock=lambda: start - timedelta(days=1)
    )
    assert verify(early) == {"CRYPTO": None}
    assert verify(calendar | {"receipts": [receipt, receipt]}) == {"CRYPTO": None}
    assert verify(calendar | {"receipts": [receipt | {"kind": "equity"}]}) == {
        "CRYPTO": None
    }
    mixed = acquire_calendar(
        broker,
        date,
        "v03",
        RELEASE,
        [
            *origins,
            {
                "code": "US.ABC",
                "market": "US",
            },
        ],
        clock=lambda: start,
    )
    assert broker.calls == [("request_trading_days", "US.ABC")]
    assert verify(mixed) == {"US": None, "CRYPTO": verify(calendar)["CRYPTO"]}


def test_malformed_duplicate_held_evidence_cannot_authorize_exit(
    tmp_path, monkeypatch, capsys
):
    sdk = FilledOpenD()
    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False, sdk=sdk)
    use_calendar_response(sdk, monkeypatch)
    now = opened.clock.at + timedelta(minutes=1)
    stock = {
        "code": "US.ABC",
        "market": "US",
        "instrument_type": "stock",
        "instrument_id": opened.instruments["ABC"],
        "labels": ["危险信号"],
    }
    crypto = btc_exit_observation(opened, "危险信号")
    projection, selection, info, directory = prepare_exits(
        opened.root,
        now,
        "v03",
        [stock, stock, crypto, crypto],
        calendar_sdk=sdk,
        omit_instrument_type=(1, 3),
    )
    frozen = {row["code"]: row["state"] for row in selection["held_exits"]["rows"]}
    assert frozen == {"US.ABC": "pending", "CC.BTCUSDT": "pending"}
    document = json.loads((directory / OBSERVATIONS).read_bytes())
    _, complete, unverified = _observations(directory, document, projection, now)
    assert complete is True
    assert unverified == {
        ("US.ABC", "US", opened.instruments["ABC"]),
        ("CC.BTCUSDT", "CRYPTO", opened.instruments["BTC-USD"]),
    }
    retained = retained_exits(projection, selection, info, directory)
    assert {row["code"]: row["state"] for row in retained} == frozen


def test_final_binance_read_rechecks_attributed_exit_inventory(
    tmp_path, monkeypatch, capsys
):
    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False)
    opened.clock.at = NOW + timedelta(minutes=3)
    plan, _, cli = plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v03",
        [btc_exit_observation(opened, "危险信号")],
    )
    with transaction(opened.database) as store:
        (body,) = store.execute(
            "SELECT body FROM plans WHERE id=?", (plan["id"],)
        ).fetchone()
    [line] = json.loads(body)["lines"]
    risk_at = opened.http.responses["GET", "/fapi/v2/positionRisk"]
    [opening_risk] = risk_at({"symbol": "BTCUSDT"})
    probe = line | {"origin": line["origin"] | {"average_entry": "50000"}}
    good_risk = opening_risk | {"entryPrice": "50000"}
    broker = paper_cli.build_broker(tmp_path, paper_cli.settings(tmp_path))
    try:
        for changed in (
            {"positionAmt": "0.0050", "entryPrice": "52000"},
            {"entryPrice": "52000"},
            {"positionAmt": "0.0010"},
        ):
            opened.http.calls.clear()
            reads = iter([good_risk, good_risk | changed])
            opened.http.responses["GET", "/fapi/v2/positionRisk"] = lambda _: [
                next(reads)
            ]
            assert broker.exit_inventory(probe) == (Decimal("0.0019"), None)
            stamps = []
            with pytest.raises(OrderPreflightRejected) as rejected:
                broker.place_market(
                    probe, "0.0019", "TV3" + "f" * 25, on_submit=stamps.append
                )
            assert rejected.value.reason == "exit_inventory_unverified"
            assert stamps == []
            assert binance_writes(opened.http) == []
    finally:
        broker.close()

    opened.http.calls.clear()
    reads = iter([opening_risk, opening_risk | {"entryPrice": "103000"}])
    opened.http.responses["GET", "/fapi/v2/positionRisk"] = lambda _: [next(reads)]
    confirm_exit(tmp_path, opened, plan)
    assert exercise_paper_fixture([*cli, "cycle", plan["id"]]) == 0
    [result] = tab_results(capsys)
    assert (result["state"], result["reason"]) == (
        "skipped",
        "exit_inventory_unverified",
    )
    assert binance_writes(opened.http) == []
    with transaction(opened.database) as store:
        assert (
            store.execute(
                "SELECT 1 FROM attempts WHERE plan=?", (plan["id"],)
            ).fetchone()
            is None
        )


def test_crypto_origin_discovery_and_observations_for_long_and_short(
    tmp_path,
    monkeypatch,
    capsys,
):
    opened = open_crypto(tmp_path, monkeypatch, capsys)
    root, instruments, orders, positions = (
        opened.root,
        opened.instruments,
        opened.orders,
        opened.positions,
    )
    now = NOW + timedelta(minutes=3)
    btc = {
        "code": "CC.BTCUSDT",
        "instrument_id": instruments["BTC-USD"],
        "temperature": "热",
    }
    eth = {
        "code": "CC.ETHUSDT",
        "instrument_id": instruments["ETH"],
        "market": "CC",
        "temperature": "寒",
    }
    frozen = prepare_exits(root, now, "v03", [btc, eth])
    origins = {row["code"]: row for row in retained_exits(*frozen)}
    assert set(origins) == {"CC.BTCUSDT", "CC.ETHUSDT"}
    for symbol, direction, quantity, step in (
        ("BTCUSDT", "long", "0.0019", "0.0001"),
        ("ETHUSDT", "short", "0.066", "0.001"),
    ):
        code = f"CC.{symbol}"
        row = origins[code]
        assert row == next(
            r for r in frozen[1]["held_exits"]["rows"] if r["code"] == code
        )
        assert (row["product"], row["direction"], row["quantity"], row["state"]) == (
            "crypto",
            direction,
            quantity,
            "clear",
        )
        origin = row["origin"]
        assert (origin["product"], origin["direction"], origin["contract_type"]) == (
            "crypto",
            direction,
            "PERPETUAL",
        )
        assert (origin["currency"], origin["leverage"], origin["step_size"]) == (
            "USDT",
            1,
            step,
        )
        assert origin["attempt"] == orders[symbol]
        assert set(origin["open_fills"]) == {orders[symbol]}
        assert origin["average_entry"] == positions[code]["average_entry"]
        assert row["proof"]["data_date"] == (now.date() - timedelta(days=1)).isoformat()

    midnight = now.replace(hour=0, minute=0, second=0)
    invalid = (
        ([btc | {"data_date": (now.date() - timedelta(days=2)).isoformat()}], True),
        ([btc | {"observed_at": (now + timedelta(seconds=1)).isoformat()}], True),
        ([btc | {"updated_at": (midnight - timedelta(seconds=1)).isoformat()}], True),
        ([btc | {"updated_at": None}], True),
        ([btc | {"instrument_type": "stock"}], True),
        ([btc | {"observed_at": (NOW - timedelta(seconds=1)).isoformat()}], True),
        ([btc, btc | {"temperature": "温"}], True),
        ([btc | {"frame": {"path": "held-exit-0.png", "sha256": "0" * 64}}], True),
        ([btc], False),
    )
    for index, (records, continuous) in enumerate(invalid, start=4):
        frozen = prepare_exits(
            root, now, f"v{index:02}", records, continuous=continuous
        )
        for rows in (frozen[1]["held_exits"]["rows"], retained_exits(*frozen)):
            row = next(row for row in rows if row["code"] == btc["code"])
            assert row["state"] == "pending"
            assert "proof" not in row
            if not continuous:
                assert row["reason"] == "exit_market_calendar_unverified"


def publish_fixture(home, evidence):
    _, _, info, directory = evidence
    date, revision = info["report_date"], info["revision"]
    reader = directory.parents[2] / f"{date}.html"
    body = (
        '<html><title>Offline reader</title><section id="simulation">'
        "<h2>模拟盘持仓情况</h2><p>未接入</p></section></html>"
    ).encode()
    reader.write_bytes(body)
    reader.chmod(0o600)
    archive = directory / "reader-original.html"
    archive.write_bytes(body)
    archive.chmod(0o600)
    private_input(directory, "fees.json", {})
    info = info | {
        "status": "reader_verified",
        "report_sha256": sha256(body).hexdigest(),
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"), True
        ),
        **{
            f"{key}_sha256": sha256((directory / name).read_bytes()).hexdigest()
            for key, name in (
                ("projection", "reader-projection.json"),
                ("selection", "selection-evidence.json"),
                ("fees", "fees.json"),
            )
        },
    }
    private_input(directory, "report-verification.json", info)
    private_input(
        directory.parent,
        "latest-revision.json",
        {"report_date": date, "revision": revision},
    )
    basename = (
        f"{date}.html" if revision == "v01" else f"{date}-v{int(revision[1:])}.html"
    )
    private_input(
        home / ".config/trend-animals/daily-state",
        f"{date}.upload.json",
        {
            "day": date,
            "launch": NATIVE_LAUNCH,
            "revision": revision,
            "uploaded": True,
            "basename": basename,
            "sha256": info["report_sha256"],
            "path": str(
                home
                / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
                / basename
            ),
        },
    )
    return info


def fill_reduction(http, *, order_id, remaining, status="FILLED", filled=None):
    account = http.responses["GET", "/fapi/v2/account"]
    risk_at = http.responses["GET", "/fapi/v2/positionRisk"]
    prior_lookup = http.responses["GET", "/fapi/v1/order"]
    receipts = {}

    def submit(params):
        symbol, quantity, token = (
            params[key] for key in ("symbol", "quantity", "newClientOrderId")
        )
        [risk] = risk_at({"symbol": symbol})
        average = risk["entryPrice"]
        execution = quantity if filled is None else filled
        receipt = order_receipt(
            symbol=symbol,
            side=params["side"],
            reduceOnly=True,
            orderId=order_id,
            clientOrderId=token,
            origQty=quantity,
            executedQty=execution,
            cumQuote=str(Decimal(average) * Decimal(execution)),
            avgPrice=average if Decimal(execution) else "0",
            status=status,
        )
        receipts[token] = receipt
        risk["positionAmt"] = remaining
        for position in account["positions"]:
            if position["symbol"] == symbol:
                position["positionAmt"] = remaining
        return receipt

    def lookup(params):
        token = params["origClientOrderId"]
        return receipts[token] if token in receipts else prior_lookup(params)

    http.responses["POST", "/fapi/v1/order"] = submit
    http.responses["GET", "/fapi/v1/order"] = lookup


@pytest.mark.parametrize("failure", ["crypto-only", "mixed", "http-timeout"])
def test_long_one_third_take_profit_executes_reduce_only_and_keeps_round_open(
    tmp_path,
    monkeypatch,
    capsys,
    failure,
):
    from trend_v3.interactive_web import Supervisor

    sdk = None if failure == "crypto-only" else FilledOpenD()
    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False, sdk=sdk)
    code = "CC.BTCUSDT"
    clock = opened.clock
    clock.at = clock.at.astimezone(NOW.tzinfo) + timedelta(seconds=1)
    service = fixture_card_service(tmp_path, lambda: clock.at)
    supervisor = Supervisor(service, startup_pin=RELEASE)
    credentials = tmp_path / ".config/trend-v3/paper-entry/binance-demo.json"
    account = ("GET", "/fapi/v2/account")
    inventory = opened.http.responses[account]
    if failure == "http-timeout":
        opened.http.responses[account] = TimeoutError()
    else:
        credentials.chmod(0o644)
    if sdk:
        sdk.positions.clear()
    supervisor._start_position_refresh(clock.at)
    for worker in supervisor.position_workers.values():
        worker.join(2)
    assert supervisor.position_refresh["binance"][1] == clock.at + timedelta(minutes=10)
    refreshed = position_bodies(opened.database)
    stale = refreshed[code]
    assert stale["quantity"] == "0.0019" and not stale["attribution_verified"]
    if sdk:
        assert refreshed["US.ABC"]["quantity"] == "0"
        supervisor.maintenance_wake.wait = lambda _: supervisor.stopping.set()
        supervisor._maintain()
        assert "ABC</td><td>" not in (opened.root / f"reports/{DAY}.html").read_text()
        watch = json.loads((opened.root / "held-watch.json").read_text())["symbols"]
        assert {row["code"] for row in watch} == {code}
    futu = supervisor.position_workers["futu"]
    credentials.chmod(0o600)
    opened.http.responses[account] = inventory
    clock.at += timedelta(minutes=10)
    supervisor._start_position_refresh(clock.at)
    supervisor.position_workers["binance"].join(2)
    assert supervisor.position_workers["futu"] is futu
    assert position_bodies(opened.database)[code]["attribution_verified"]
    opened.http.calls.clear()
    opened.http.responses["GET", "/fapi/v1/ticker/price"] = {
        "symbol": "BTCUSDT",
        "price": "80000",
    }
    opened.http.responses["GET", "/fapi/v1/premiumIndex"] = {
        "symbol": "BTCUSDT",
        "markPrice": "80000",
    }
    plan, info, _ = plan_exit_edition(tmp_path, opened, capsys, "v03", [{
        "code": code,
        "instrument_id": opened.instruments["BTC-USD"],
        "labels": ["开香槟"],
        "temperature": "热",
    }])
    [line] = plan["lines"]
    assert (
        line["action"],
        line["exit_kind"],
        line["quantity"],
        line["position_quantity"],
    ) == (
        "exit-long",
        "trim-third",
        "0.0006",
        "0.0019",
    )
    assert Decimal(line["notional"]) == Decimal("48") < Decimal("50")
    assert (
        "开香槟 止盈1/3（平多） | 数量 0.0006 | 在仓 0.0019 | "
        "市价 reduceOnly 7×24 窗口 "
        f"{line['opens_at']} 至 {line['closes_at']} Asia/Taipei"
    ) in plan["delivery"]
    assert "平多仅在已核实的正常交易时段提交" not in plan["delivery"]
    fill_reduction(opened.http, order_id=62103, remaining="0.0013")
    show_plan(tmp_path, plan, opened.clock.at + timedelta(seconds=1))
    opened.clock.at += timedelta(seconds=2)
    tab_record(tmp_path, "user", "确认全部", opened.clock.at)
    assert tab_command("cycle", plan["id"]) == 0
    [(path, order)] = binance_writes(opened.http)
    assert (path, order["side"], order["reduceOnly"], order["quantity"]) == (
        "/fapi/v1/order",
        "SELL",
        "true",
        "0.0006",
    )
    token = order["newClientOrderId"]
    assert re.fullmatch(r"TV3[0-9a-f]{25}", token)
    position = position_bodies(opened.database)[code]
    assert (
        position["quantity"],
        position["average_entry"],
        position["attribution_verified"],
    ) == (
        "0.0013",
        opened.positions[code]["average_entry"],
        True,
    )
    assert position["take_profit_triggered"] is True
    assert position["take_profit_attempts"] == [token]
    assert position["flat_attempts"] == {}
    html = verified_display(opened.root, info).decode()
    assert "0.0013 BTC" in html
    assert "已止盈 1/3" in html
    assert "已平仓" not in html


def test_short_one_third_take_profit_and_risk_reservation_isolation(
    tmp_path,
    monkeypatch,
    capsys,
):
    opened = open_crypto(tmp_path, monkeypatch, capsys, btc=False)
    code = "CC.ETHUSDT"
    opened.http.calls.clear()
    opened.clock.at = NOW + timedelta(minutes=3)
    evidence = prepare_exits(
        opened.root,
        opened.clock.at,
        "v03",
        [
            {
                "code": code,
                "instrument_id": opened.instruments["ETH"],
                "labels": ["上天台"],
                "temperature": "寒",
            }
        ],
    )
    info = publish_fixture(tmp_path, evidence)
    assert (
        exercise_paper_fixture(
            ["--session", NATIVE_SESSION, "--report-date", info["report_date"], "plan"]
        )
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert "上天台 止盈1/3（平空） | 数量 0.022 | 在仓 0.066" in plan["delivery"]
    assert "平多仅在已核实的正常交易时段提交" not in plan["delivery"]
    show_plan(tmp_path, plan, opened.clock.at + timedelta(seconds=1))
    opened.clock.at += timedelta(seconds=2)
    tab_record(tmp_path, "user", "确认全部", opened.clock.at)
    fill_reduction(opened.http, order_id=62104, remaining="-0.044")
    fill = opened.http.responses["POST", "/fapi/v1/order"]
    lookup = opened.http.responses["GET", "/fapi/v1/order"]
    order_params = []

    def acknowledge(params):
        order_params.append(params)
        return order_receipt(
            symbol="ETHUSDT",
            side="BUY",
            orderId=62104,
            reduceOnly=True,
            status="NEW",
            clientOrderId=params["newClientOrderId"],
            origQty="0.022",
            executedQty="0",
            avgPrice="0",
            cumQuote="0",
        )

    opened.http.responses["POST", "/fapi/v1/order"] = acknowledge
    assert tab_command("approve", plan["id"]) == 0
    [params] = order_params
    token = params["newClientOrderId"]
    cfg = paper_cli.settings(tmp_path)
    broker = paper_cli.build_broker(tmp_path, cfg)
    try:
        portfolio = Portfolio(broker.snapshot())
    finally:
        broker.close()
    cash, exposure = portfolio.cash.copy(), dict(portfolio.gross)
    with transaction(opened.database) as store:
        assert (
            store.execute(
                "SELECT state FROM attempts WHERE token=?", (token,)
            ).fetchone()[0]
            == "active"
        )
        existing_reservations(store, portfolio, opened.clock.at)
    assert portfolio.cash == cash
    assert portfolio.gross == exposure
    assert any(
        qty == Decimal("0.022") and kind == "orders"
        for _, qty, kind in portfolio.footprints[code]
    )

    settled = fill(params)
    opened.http.responses["GET", "/fapi/v1/order"] = lambda args: (
        settled if args["origClientOrderId"] == token else lookup(args)
    )
    opened.clock.at += timedelta(seconds=1)
    assert tab_command("cycle", plan["id"]) == 0
    [(path, order)] = binance_writes(opened.http)
    assert (path, order["side"], order["reduceOnly"], order["quantity"]) == (
        "/fapi/v1/order",
        "BUY",
        "true",
        "0.022",
    )
    position = position_bodies(opened.database)[code]
    assert (
        position["quantity"],
        position["attribution_verified"],
        position["take_profit_triggered"],
    ) == (
        "-0.044",
        True,
        True,
    )
    assert "−0.044 ETH" in verified_display(opened.root, info).decode()


def next_day_tab(
    home, opened, monkeypatch, *, session="00000000-0000-0000-0000-000000000002"
):
    date = opened.clock.at.date().isoformat()
    state = home / ".config/trend-animals/daily-state"
    previous_day = NOW.date().isoformat()
    previous = json.loads((state / f"{previous_day}.launch.json").read_bytes())
    prompt = (
        f"Initialize the scheduled daily session for {date} (Asia/Taipei). "
        f"Original immutable host launch ID: {NATIVE_LAUNCH}."
    )
    argv = [*previous["argv"][:-1], prompt]
    launch = previous | {
        "day": date,
        "name": f"trend507-{date}",
        "session": session,
        "argv": argv,
        "created_ms": int(opened.clock.at.timestamp() * 1000),
    }
    private_input(state, f"{date}.launch.json", launch)
    transcript = home / ".codex/sessions" / f"rollout-{session}.jsonl"
    lines = [
        {"type": "session_meta", "payload": {"id": session, "cwd": str(opened.root)}},
        {
            "type": "response_item",
            "payload": {"role": "user", "content": [{"text": prompt}]},
        },
    ]
    transcript.write_text("".join(json.dumps(line) + "\n" for line in lines))
    transcript.chmod(0o600)
    live = {
        "state": "live",
        "cwd": launch["root"],
        "created_ms": launch["created_ms"],
        "argv": argv,
        "labels": {"herdr.tab": launch["tab"], "herdr.space": launch["space"]},
        "status": {"app": "codex"},
        "foreground": {"name": "codex", "pid": os.getpid(), "cwd": launch["root"]},
    }
    monkeypatch.setattr(paper_authority, "native_terminal", lambda *_: live)
    return session


def plan_exit_edition(
    home, opened, capsys, revision, observations, *, session=NATIVE_SESSION
):
    evidence = prepare_exits(opened.root, opened.clock.at, revision, observations)
    info = publish_fixture(home, evidence)
    cli = ["--session", session, "--report-date", info["report_date"]]
    assert exercise_paper_fixture([*cli, "plan"]) == 0
    return json.loads(capsys.readouterr().out), info, cli


def approve_exit_edition(home, opened, capsys, plan, cli, *, order_id, remaining):
    fill_reduction(opened.http, order_id=order_id, remaining=remaining)
    transcript = home / ".codex/sessions" / f"rollout-{cli[1]}.jsonl"
    with transcript.open("a", encoding="utf-8") as stream:
        for role, body, delay in (
            ("assistant", plan["delivery"], 1),
            ("user", "确认全部", 2),
        ):
            stream.write(
                json.dumps(
                    {
                        "type": "response_item",
                        "timestamp": (
                            opened.clock.at + timedelta(seconds=delay)
                        ).isoformat(),
                        "payload": {
                            "type": "message",
                            "role": role,
                            **(
                                {"phase": "final_answer"} if role == "assistant" else {}
                            ),
                            "content": [
                                {
                                    "type": "output_text"
                                    if role == "assistant"
                                    else "input_text",
                                    "text": body,
                                }
                            ],
                        },
                    }
                )
                + "\n"
            )
    opened.clock.at += timedelta(seconds=2)
    opened.http.calls.clear()
    assert exercise_paper_fixture([*cli, "cycle", plan["id"]]) == 0
    capsys.readouterr()
    [(path, order)] = binance_writes(opened.http)
    assert path == "/fapi/v1/order" and order["reduceOnly"] == "true"
    return order


def test_terminal_crypto_close_recovers_only_after_reconciliation(
    tmp_path, monkeypatch, capsys
):
    for label, exchange_status, filled, remaining, state in (
        ("partial", "EXPIRED", "0.0006", "0.0013", "cancelled"),
        ("cancelled", "CANCELED", "0", "0.0019", "cancelled"),
        ("rejected", "REJECTED", "0", "0.0019", "rejected"),
        ("unknown", None, None, "0.0019", "unknown"),
    ):
        home = tmp_path / label
        home.mkdir()
        opened = open_crypto(home, monkeypatch, capsys, eth=False)
        opened.clock.at = NOW + timedelta(minutes=3)
        observation = btc_exit_observation(opened, "危险信号")
        first, _, cli = plan_exit_edition(home, opened, capsys, "v03", [observation])
        with transaction(opened.database) as store:
            (body,) = store.execute(
                "SELECT body FROM plans WHERE id=?", (first["id"],)
            ).fetchone()
        [first_line] = json.loads(body)["lines"]
        if exchange_status is None:

            def timeout(_):
                raise TimeoutError("offline full-close acknowledgement lost")

            opened.http.responses["POST", "/fapi/v1/order"] = timeout
        else:
            fill_reduction(
                opened.http,
                order_id=62201,
                remaining=remaining,
                status=exchange_status,
                filled=filled,
            )
        confirm_exit(home, opened, first)
        opened.http.calls.clear()
        assert exercise_paper_fixture([*cli, "approve", first["id"]]) == 0
        [result] = tab_results(capsys)
        assert result["state"] == state
        [(_, initial_order)] = binance_writes(opened.http)
        first_token = initial_order["newClientOrderId"]
        with transaction(opened.database) as store:
            assert (
                store.execute(
                    "SELECT reconciled FROM attempts WHERE token=?", (first_token,)
                ).fetchone()[0]
                is None
            )
            assert not same_round_available(store, first_line)
        [unresolved] = stock_origins(opened.root, opened.clock.at)
        assert "origin" not in unresolved

        if exchange_status is None:
            opened.clock.at += timedelta(minutes=1)
            blocked, _, _ = plan_exit_edition(
                home, opened, capsys, "v04", [observation]
            )
            assert blocked["lines"] == []
            assert [row["state"] for row in blocked["held_exits"]] == ["pending"]
            assert binance_writes(opened.http) == [("/fapi/v1/order", initial_order)]
            continue

        opened.clock.at += timedelta(seconds=1)
        assert exercise_paper_fixture([*cli, "reconcile", first["id"]]) == 0
        [result] = tab_results(capsys)
        assert (result["state"], result["filled"]) == (
            state,
            "0.0006" if label == "partial" else 0,
        )
        with transaction(opened.database) as store:
            assert (
                store.execute(
                    "SELECT reconciled FROM attempts WHERE token=?", (first_token,)
                ).fetchone()[0]
                == opened.clock.at.isoformat()
            )
        assert exercise_paper_fixture([*cli, "cycle", first["id"]]) in {0, 2}
        capsys.readouterr()
        assert binance_writes(opened.http) == [("/fapi/v1/order", initial_order)]
        [row] = stock_origins(opened.root, opened.clock.at)
        assert row["quantity"] == remaining
        assert "origin" in row, (
            "terminal reconciled full-close must retain its opening origin"
        )
        origin = row["origin"]
        assert "take_profit_triggered" not in origin
        if label == "partial":
            assert origin["prior_exits"][first_token]["exit_kind"] == "full-close"
            assert origin["prior_exits"][first_token]["quantity"] == "0.0006"
            assert origin["last_activity_at"] == opened.clock.at.isoformat()
        else:
            assert "prior_exits" not in origin

        opened.clock.at += timedelta(minutes=1)
        closing, info, cli = plan_exit_edition(
            home, opened, capsys, "v04", [observation]
        )
        [close] = closing["lines"]
        assert (close["exit_kind"], close["quantity"]) == ("full-close", remaining)
        order = approve_exit_edition(
            home, opened, capsys, closing, cli, order_id=62202, remaining="0"
        )
        close_token = order["newClientOrderId"]
        assert close_token != first_token and order["quantity"] == remaining
        position = position_bodies(opened.database)["CC.BTCUSDT"]
        assert position["quantity"] == "0" and position["attribution_verified"] is True
        assert position["flat_attempts"] == {
            opened.orders["BTCUSDT"]: "0.0019",
            close_token: remaining,
            **({first_token: "0.0006"} if label == "partial" else {}),
        }
        html = verified_display(opened.root, info).decode()
        assert "已平仓" in html and f"平仓日期 {info['report_date']}" in html


def test_same_day_retained_observation_survives_reconciled_crypto_reduction(
    tmp_path,
    monkeypatch,
    capsys,
):
    for label, kind in (("危险信号", "full-close"), ("开香槟", "trim-third")):
        home = tmp_path / kind
        home.mkdir()
        opened = open_crypto(home, monkeypatch, capsys, eth=False)
        observed = NOW.replace(hour=8, minute=29, second=0)
        observation = btc_exit_observation(opened, label) | {
            "observed_at": observed.isoformat(),
        }
        opened.clock.at = observed + timedelta(seconds=1)
        first, _, cli = plan_exit_edition(home, opened, capsys, "v03", [observation])
        [line] = first["lines"]
        assert line["exit_kind"] == kind
        opened.clock.at = NOW.replace(hour=9, minute=4, second=58)
        fill_reduction(
            opened.http,
            order_id=62301,
            remaining="0.0013",
            status="EXPIRED" if kind == "full-close" else "FILLED",
            filled="0.0006",
        )
        confirm_exit(home, opened, first)
        opened.http.calls.clear()
        assert exercise_paper_fixture([*cli, "approve", first["id"]]) == 0
        [outcome] = tab_results(capsys)
        assert (outcome["state"], outcome["filled"]) == (
            "cancelled" if kind == "full-close" else "filled",
            "0.0006",
        )
        assert exercise_paper_fixture([*cli, "reconcile", first["id"]]) == 0
        capsys.readouterr()
        [origin_row] = stock_origins(opened.root, opened.clock.at)
        assert origin_row["quantity"] == "0.0013"
        assert origin_row["origin"]["last_activity_at"] == opened.clock.at.isoformat()

        opened.clock.at += timedelta(minutes=1)
        evidence = prepare_exits(opened.root, opened.clock.at, "v04", [observation])
        projection, selection, info, directory = evidence
        prior = directory.parent / "v03" / "held-exit-0.json"
        assert prior.read_bytes() == (directory / "held-exit-0.json").read_bytes()
        [frozen] = selection["held_exits"]["rows"]
        [retained] = retained_exits(projection, selection, info, directory)
        expected = "due" if kind == "full-close" else "clear"
        assert frozen["state"] == expected
        assert retained["state"] == expected
        assert retained["proof"]["observed_at"] == observed.isoformat()

        publish_fixture(home, evidence)
        assert exercise_paper_fixture([*cli, "plan"]) == 0
        next_plan = json.loads(capsys.readouterr().out)
        if kind == "full-close":
            [line] = next_plan["lines"]
            assert (line["exit_kind"], line["quantity"]) == ("full-close", "0.0013")
            approve_exit_edition(
                home, opened, capsys, next_plan, cli, order_id=62302, remaining="0"
            )
            position = position_bodies(opened.database)["CC.BTCUSDT"]
            assert (position["quantity"], position["attribution_verified"]) == (
                "0",
                True,
            )
        else:
            assert next_plan["lines"] == []
            assert len(binance_writes(opened.http)) == 1
            old = observation | {
                "observed_at": (NOW - timedelta(seconds=1)).isoformat()
            }
            evidence = prepare_exits(opened.root, opened.clock.at, "v05", [old])
            assert [row["state"] for row in evidence[1]["held_exits"]["rows"]] == [
                "pending"
            ]
            assert [row["state"] for row in retained_exits(*evidence)] == ["pending"]


def test_filled_crypto_trim_shows_remaining_position(tmp_path, monkeypatch, capsys):
    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False)
    opened.clock.at = NOW + timedelta(minutes=3)
    plan, info, cli = plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v03",
        [btc_exit_observation(opened)],
    )
    approve_exit_edition(
        tmp_path, opened, capsys, plan, cli, order_id=62203, remaining="0.0013"
    )
    html = verified_display(opened.root, info).decode()
    [row] = re.findall(r"<li>CC\.BTCUSDT · 已止盈 1/3[^<]+</li>", html)
    assert "已成交 0.0006 BTC" in row
    assert "在仓 0.0013 BTC" in row
    assert "剩余 0 BTC" not in row
    assert "剩余 0.0013 BTC" not in row

    home = tmp_path / "cancelled-trim"
    home.mkdir()
    opened = open_crypto(home, monkeypatch, capsys, eth=False)
    opened.clock.at = NOW + timedelta(minutes=3)
    plan, info, cli = plan_exit_edition(
        home, opened, capsys, "v03", [btc_exit_observation(opened)]
    )
    fill_reduction(
        opened.http,
        order_id=62305,
        remaining="0.0017",
        status="CANCELED",
        filled="0.0002",
    )
    confirm_exit(home, opened, plan)
    assert exercise_paper_fixture([*cli, "approve", plan["id"]]) == 0
    capsys.readouterr()
    opened.clock.at += timedelta(seconds=1)
    assert exercise_paper_fixture([*cli, "reconcile", plan["id"]]) == 0
    [result] = tab_results(capsys)
    assert (result["state"], result["filled"], result["remaining"]) == (
        "cancelled",
        "0.0002",
        "0.0004",
    )
    html = verified_display(opened.root, info).decode()
    [row] = re.findall(r"<li>CC\.BTCUSDT · 已取消[^<]+</li>", html)
    assert "已成交 0.0002 BTC · 剩余 0.0004 BTC" in row


def test_historical_crypto_trim_keeps_its_verified_receipt_after_full_close(
    tmp_path, monkeypatch, capsys
):
    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False)
    opened.clock.at = NOW + timedelta(days=1, minutes=3)
    trim_session = next_day_tab(tmp_path, opened, monkeypatch)
    trim, trim_info, trim_cli = plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v01",
        [btc_exit_observation(opened)],
        session=trim_session,
    )
    approve_exit_edition(
        tmp_path, opened, capsys, trim, trim_cli, order_id=62501, remaining="0.0013"
    )
    before = verified_display(opened.root, trim_info).decode()
    [trim_row] = re.findall(r"<li>CC\.BTCUSDT · 已止盈 1/3[^<]+</li>", before)
    assert "已止盈 1/3 · 开香槟 · 已成交 0.0006 BTC · 在仓 0.0013 BTC" in trim_row

    opened.clock.at += timedelta(days=1)
    close_session = next_day_tab(
        tmp_path,
        opened,
        monkeypatch,
        session="00000000-0000-0000-0000-000000000003",
    )
    close, close_info, close_cli = plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v01",
        [btc_exit_observation(opened, "危险信号")],
        session=close_session,
    )
    approve_exit_edition(
        tmp_path, opened, capsys, close, close_cli, order_id=62502, remaining="0"
    )
    closed = verified_display(opened.root, close_info).decode()
    [close_row] = re.findall(r"<li>CC\.BTCUSDT · 已平仓[^<]+</li>", closed)
    assert "已平仓 · 危险信号 · 卖出 0.0013 BTC" in close_row

    selection = frozen_report(opened.root, trim_cli[-1], "v01", RELEASE).selection
    [frozen] = selection["held_exits"]["rows"]
    assert (frozen["state"], frozen["exit_kind"]) == ("due", "trim-third")
    matches = completed_held_exits(opened.root, selection, opened.clock.at)
    refresh_report(opened.root, trim_cli[-1], RELEASE, opened.clock.at)
    refreshed = verified_display(opened.root, trim_info).decode()
    rows = re.findall(r"<li>CC\.BTCUSDT · (?:已止盈|已平仓)[^<]+</li>", refreshed)
    assert (matches, rows) == ({}, [trim_row])


def test_pending_crypto_exit_upgrades_to_verified_closure(
    tmp_path, monkeypatch, capsys
):
    from test_held_exit import held_approval_service
    from test_interactive_notify import CardHTTP, make_notifier

    from trend_v3.interactive_web import Supervisor

    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False)
    opened.clock.at = NOW + timedelta(minutes=2)
    before_trim = prepare_exits(
        opened.root, opened.clock.at, "v03", [], continuous=False
    )
    publish_fixture(tmp_path, before_trim)
    opened.clock.at += timedelta(minutes=1)
    trim, _, cli = plan_exit_edition(
        tmp_path, opened, capsys, "v04", [btc_exit_observation(opened)]
    )
    approve_exit_edition(
        tmp_path, opened, capsys, trim, cli, order_id=62303, remaining="0.0013"
    )

    opened.clock.at += timedelta(minutes=1)
    close, _, cli = plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v05",
        [btc_exit_observation(opened, "危险信号")],
    )
    fill_reduction(
        opened.http, order_id=62304, remaining="0.0013", status="NEW", filled="0"
    )
    confirm_exit(tmp_path, opened, close)
    opened.http.calls.clear()
    assert exercise_paper_fixture([*cli, "approve", close["id"]]) == 0
    [result] = tab_results(capsys)
    assert result["state"] == "active"
    [(_, order)] = binance_writes(opened.http)

    opened.clock.at += timedelta(minutes=1)
    pending = prepare_exits(opened.root, opened.clock.at, "v06", [], continuous=False)
    [row] = pending[1]["held_exits"]["rows"]
    assert row["state"] == "pending" and row["quantity"] == "0.0013"
    assert row["reason"] == "exit_market_calendar_unverified"
    info = publish_fixture(tmp_path, pending)
    refresh_report(opened.root, cli[-1], RELEASE, opened.clock.at)
    assert "退出待核" in verified_display(opened.root, info).decode()
    assert completed_held_exits(opened.root, pending[1], opened.clock.at) == {}

    fill_reduction(opened.http, order_id=62304, remaining="0")
    opened.http.responses["POST", "/fapi/v1/order"](order)
    opened.clock.at += timedelta(minutes=1)
    assert exercise_paper_fixture([*cli, "reconcile", close["id"]]) == 0
    [result] = tab_results(capsys)
    assert (result["state"], result["filled"]) == ("filled", "0.0013")
    position = position_bodies(opened.database)["CC.BTCUSDT"]
    assert (position["quantity"], position["attribution_verified"]) == ("0", True)

    for evidence in (pending, before_trim):
        [match] = completed_held_exits(
            opened.root, evidence[1], opened.clock.at
        ).values()
        assert (match["state"], match["closed_at"], match["filled"]) == (
            "filled",
            cli[-1],
            "0.0013",
        )
        assert match["reason"] is None
    html = verified_display(opened.root, info).decode()
    [summary] = re.findall(r"<li>CC\.BTCUSDT · 已平仓[^<]+</li>", html)
    assert "卖出 0.0013 BTC" in summary
    assert f"平仓日期 {cli[-1]}" in summary
    assert "退出待核" not in html and "缺市场日历" not in html

    date = opened.clock.at.date().isoformat()
    service = held_approval_service(tmp_path, opened.root, opened.clock)
    report = service.inspect_report(date)
    assert report["revision"] == "v06"
    assert close["lines"][0]["item"] not in {
        row.get("item_id") for row in report["items"]
    }
    feishu = CardHTTP()
    notifier = make_notifier(
        tmp_path, feishu, request_json=feishu.request,
        inspect_report=service.inspect_report,
    )
    for _ in range(2):
        supervisor = Supervisor(service, startup_pin=RELEASE, notifier=notifier)
        supervisor.maintenance_wake.wait = lambda _: supervisor.stop()
        supervisor._maintain()
    [notice] = [
        row["content"] for row in feishu.messages
        if "已成交" in row["content"] and "数量 0.0013" in row["content"]
    ]
    assert "CC.BTCUSDT" in notice and "平仓" in notice and "成交均价" in notice


@pytest.mark.parametrize(
    "direction, code, closing_qty, balance, display",
    [
        ("long", "CC.BTCUSDT", "0.0013", "0.0011", "卖出 0.0013 BTC"),
        ("short", "CC.ETHUSDT", "0.066", "-0.0658", "买入 0.066 ETH"),
    ],
)
def test_pending_crypto_exit_during_partial_fill_upgrades_to_verified_closure(
    tmp_path,
    monkeypatch,
    capsys,
    direction,
    code,
    closing_qty,
    balance,
    display,
):
    short = direction == "short"
    opened = open_crypto(tmp_path, monkeypatch, capsys, btc=not short, eth=short)
    opened.clock.at = NOW + timedelta(minutes=3)
    if not short:
        trim, _, cli = plan_exit_edition(
            tmp_path, opened, capsys, "v03", [btc_exit_observation(opened)]
        )
        approve_exit_edition(
            tmp_path, opened, capsys, trim, cli, order_id=62503, remaining="0.0013"
        )
        opened.clock.at += timedelta(minutes=1)
    observation = (
        {
            "code": code,
            "instrument_id": opened.instruments["ETH"],
            "temperature": "寒",
            "labels": ["反抽警报"],
        }
        if short
        else btc_exit_observation(opened, "危险信号")
    )
    close, _, cli = plan_exit_edition(tmp_path, opened, capsys, "v04", [observation])
    [line] = close["lines"]
    assert (line["exit_kind"], line["direction"], line["quantity"]) == (
        "full-close",
        direction,
        closing_qty,
    )
    fill_reduction(
        opened.http,
        order_id=62504,
        remaining=balance,
        status="PARTIALLY_FILLED",
        filled="0.0002",
    )
    confirm_exit(tmp_path, opened, close)
    opened.http.calls.clear()
    assert exercise_paper_fixture([*cli, "approve", close["id"]]) == 0
    [partial] = tab_results(capsys)
    assert (partial["state"], partial["filled"]) == ("active", "0.0002")
    [(_, order)] = binance_writes(opened.http)
    token = order["newClientOrderId"]
    opened.clock.at += timedelta(seconds=1)
    assert exercise_paper_fixture([*cli, "reconcile", close["id"]]) == 0
    [partial] = tab_results(capsys)
    assert (partial["state"], partial["filled"]) == ("active", "0.0002")
    position = position_bodies(opened.database)[code]
    assert position["attribution_verified"] is True
    assert position["quantity"] == balance
    assert position["observed_attempts"][token] == "0.0002"

    opened.clock.at += timedelta(minutes=1)
    pending = prepare_exits(opened.root, opened.clock.at, "v05", [], continuous=False)
    [row] = pending[1]["held_exits"]["rows"]
    assert row["state"] == "pending"
    info = publish_fixture(tmp_path, pending)
    refresh_report(opened.root, cli[-1], RELEASE, opened.clock.at)
    assert "退出待核" in verified_display(opened.root, info).decode()
    assert completed_held_exits(opened.root, pending[1], opened.clock.at) == {}

    fill_reduction(opened.http, order_id=62504, remaining="0")
    opened.http.responses["POST", "/fapi/v1/order"](order)
    opened.clock.at += timedelta(minutes=1)
    assert exercise_paper_fixture([*cli, "reconcile", close["id"]]) == 0
    [completed] = tab_results(capsys)
    assert (completed["state"], completed["filled"]) == ("filled", closing_qty)
    position = position_bodies(opened.database)[code]
    assert (position["quantity"], position["attribution_verified"]) == ("0", True)

    matches = list(
        completed_held_exits(opened.root, pending[1], opened.clock.at).values()
    )
    html = verified_display(opened.root, info).decode()
    assert [
        (match["state"], match["direction"], match["filled"]) for match in matches
    ] == [("filled", direction, closing_qty)]
    assert "已平仓" in html and display in html and "退出待核" not in html


def test_closure_display_does_not_revalidate_historical_crypto_exits(
    tmp_path,
    monkeypatch,
    capsys,
):
    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False)
    opened.clock.at = NOW + timedelta(minutes=3)
    plan, info, cli = plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v03",
        [btc_exit_observation(opened, "危险信号")],
    )
    order = approve_exit_edition(
        tmp_path, opened, capsys, plan, cli, order_id=62306, remaining="0"
    )
    token = order["newClientOrderId"]
    assert "已平仓" in verified_display(opened.root, info).decode()
    historical = opened.clock.at
    as_of = historical + timedelta(days=1)
    query_day = as_of.date().isoformat()

    def query_count():
        selects = []
        with read_execution(opened.database) as (db, schema):

            def trace(sql):
                if sql.lstrip().upper().startswith("SELECT"):
                    selects.append(sql)

            db.set_trace_callback(trace)
            assert (
                standalone_completed_exits(
                    opened.root,
                    query_day,
                    as_of,
                    execution=(db, schema),
                )
                == {}
            )
        return len(selects)

    single = query_count()
    flat = position_bodies(opened.database)["CC.BTCUSDT"]
    with transaction(opened.database) as db:
        stored, created = db.execute(
            "SELECT body, created FROM plans WHERE id=?", (plan["id"],)
        ).fetchone()
        source = json.loads(stored)
        [line] = source["lines"]
        (receipt,) = db.execute(
            "SELECT body FROM exit_receipts WHERE token=?", (token,)
        ).fetchone()
        for index in range(19):
            identity = fingerprint(["fixture historical position", index])
            plan_id = fingerprint(["fixture historical plan", index])
            historical_line = line | {"position_key": identity}
            clone = source | {"id": plan_id, "lines": [historical_line]}
            clone["content_hash"] = fingerprint(
                {
                    key: value
                    for key, value in clone.items()
                    if key not in {"id", "content_hash"}
                }
            )
            key = PaperEntry.economic_key(historical_line)
            historic_token = "TV3" + fingerprint([key, 1])[:25]
            db.execute(
                "INSERT INTO plans VALUES (?, ?, ?, ?)",
                (plan_id, cli[-1], json.dumps(clone), created),
            )
            db.execute(
                "INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    historic_token,
                    key,
                    plan_id,
                    line["item"],
                    "0.0019",
                    1,
                    "filled",
                    str(62400 + index),
                    "0.0019",
                    "193.8",
                    None,
                    historical.isoformat(),
                ),
            )
            db.execute(
                "INSERT INTO exit_receipts VALUES (?, ?, ?)",
                (
                    historic_token,
                    historical.isoformat(),
                    json.dumps(
                        json.loads(receipt)
                        | {
                            "order_id": str(62400 + index),
                        }
                    ),
                ),
            )
            watermarks = flat["flat_attempts"].copy()
            watermarks[historic_token] = watermarks.pop(token)
            db.execute(
                "INSERT INTO position_history VALUES (?, ?, ?)",
                (
                    identity,
                    historical.isoformat(),
                    json.dumps(flat | {"flat_attempts": watermarks}),
                ),
            )
    many = query_count()
    with transaction(opened.database) as db:
        snapshots = db.execute(
            "SELECT identity, body FROM position_history WHERE as_of=?",
            (historical.isoformat(),),
        ).fetchall()
        assert len(snapshots) == 20
        for identity, body in snapshots:
            carried = json.loads(body) | {"as_of": as_of.isoformat()}
            assert (
                carried["quantity"] == "0" and carried["attribution_verified"] is True
            )
            db.execute(
                "INSERT INTO position_history VALUES (?, ?, ?)",
                (identity, as_of.isoformat(), json.dumps(carried)),
            )
    refreshed = query_count()
    assert single <= 10 and many == refreshed == single, (single, many, refreshed)


def test_confirmation_time_crypto_dust_skip_remains_visible(
    tmp_path, monkeypatch, capsys
):
    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False)
    symbols = opened.http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"]
    symbols[0] = market_rules("BTC", "0.0001", "0.0005", "50")
    opened.clock.at = NOW + timedelta(minutes=3)
    plan, info, cli = plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v03",
        [btc_exit_observation(opened)],
    )
    [line] = plan["lines"]
    assert (line["exit_kind"], line["quantity"]) == ("trim-third", "0.0006")
    symbols[0] = market_rules("BTC", "0.0001", "0.0008", "50")
    opened.http.calls.clear()
    confirm_exit(tmp_path, opened, plan)
    assert exercise_paper_fixture([*cli, "cycle", plan["id"]]) == 0
    [result] = tab_results(capsys)
    assert (result["state"], result["reason"]) == (
        "skipped",
        "exit_trim_below_minimum_size",
    )
    assert binance_writes(opened.http) == []
    assert exercise_paper_fixture([*cli, "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    [result] = [row for row in status["results"] if row.get("action") == "exit-long"]
    assert (result["state"], result["reason"]) == (
        "skipped",
        "exit_trim_below_minimum_size",
    )
    [held] = status["held_exits"]
    assert (held["state"], held["reason"]) == (
        "skipped",
        "exit_trim_below_minimum_size",
    )
    html = render_simulation(status, NOW.date(), info["revision"])
    assert "已跳过（碎单保护）" in html
    assert "退出待核" not in html


def test_later_revision_retains_verified_crypto_full_close(
    tmp_path, monkeypatch, capsys
):
    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False)
    opened.clock.at = NOW + timedelta(minutes=3)
    trim, _, cli = plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v03",
        [btc_exit_observation(opened)],
    )
    approve_exit_edition(
        tmp_path, opened, capsys, trim, cli, order_id=62204, remaining="0.0013"
    )
    opened.clock.at += timedelta(minutes=1)
    before_close = opened.clock.at
    closing, source, cli = plan_exit_edition(
        tmp_path,
        opened,
        capsys,
        "v04",
        [btc_exit_observation(opened, "危险信号")],
    )
    order = approve_exit_edition(
        tmp_path, opened, capsys, closing, cli, order_id=62205, remaining="0"
    )
    assert order["quantity"] == "0.0013"
    assert "已平仓" in verified_display(opened.root, source).decode()
    assert standalone_completed_exits(opened.root, cli[-1], before_close) == {}

    opened.clock.at += timedelta(minutes=1)
    evidence = prepare_exits(opened.root, opened.clock.at, "v05", [])
    assert evidence[1]["held_exits"]["rows"] == []
    info = publish_fixture(tmp_path, evidence)
    rows = standalone_completed_exits(opened.root, cli[-1], opened.clock.at)
    assert [row["code"] for row in rows.values()] == ["CC.BTCUSDT"]
    [row] = rows.values()
    assert (row["exit_kind"], row["state"], row["filled"], row["closed_at"]) == (
        "full-close",
        "filled",
        "0.0013",
        cli[-1],
    )
    assert _gross_held_exits(opened.root, opened.clock.at) == []
    refresh_report(opened.root, info["report_date"], RELEASE, opened.clock.at)
    html = verified_display(opened.root, info).decode()
    [row] = re.findall(r"<li>CC\.BTCUSDT · 已平仓[^<]+</li>", html)
    assert f"平仓日期 {cli[-1]}" in row
    assert "卖出 0.0013 BTC" in row
    assert "费用及净结果待结算" in row


def test_sequential_trim_then_same_day_dedup_then_next_day_trim_and_full_close_to_zero(
    tmp_path,
    monkeypatch,
    capsys,
):
    for index, short_trigger in enumerate((None, "反抽警报", "左侧结束", "平", "温")):
        home = tmp_path / str(index)
        home.mkdir()
        short = short_trigger is not None
        opened = open_crypto(home, monkeypatch, capsys, btc=not short, eth=short)
        symbol = "ETHUSDT" if short else "BTCUSDT"
        code = f"CC.{symbol}"
        observation = {
            "code": code,
            "instrument_id": opened.instruments["ETH" if short else "BTC-USD"],
            "temperature": "寒" if short else "热",
            "labels": ["上天台" if short else "开香槟"],
        }
        opened.clock.at = NOW + timedelta(minutes=3)
        trim, _, cli = plan_exit_edition(home, opened, capsys, "v03", [observation])
        first = approve_exit_edition(
            home,
            opened,
            capsys,
            trim,
            cli,
            order_id=62105,
            remaining="-0.044" if short else "0.0013",
        )
        trim_tokens = {first["newClientOrderId"]: "0.022" if short else "0.0006"}
        if not short:
            opened.clock.at += timedelta(minutes=1)
            duplicate, _, _ = plan_exit_edition(
                home, opened, capsys, "v04", [observation]
            )
            assert duplicate["lines"] == [] and duplicate["held_exits"] == []
            assert len(binance_writes(opened.http)) == 1

        opened.clock.at = NOW + timedelta(days=1, minutes=3)
        session = next_day_tab(home, opened, monkeypatch)
        if not short:
            trim, _, cli = plan_exit_edition(
                home, opened, capsys, "v01", [observation], session=session
            )
            second = approve_exit_edition(
                home, opened, capsys, trim, cli, order_id=62106, remaining="0.0009"
            )
            assert second["quantity"] == "0.0004"
            trim_tokens[second["newClientOrderId"]] = "0.0004"
            opened.clock.at += timedelta(minutes=1)

        full = observation | {"labels": [short_trigger or "危险信号"]}
        if short_trigger in {"平", "温"}:
            full.update(labels=[], temperature=short_trigger)
        closing, info, cli = plan_exit_edition(
            home, opened, capsys, "v02", [full], session=session
        )
        [line] = closing["lines"]
        assert line["exit_kind"] == "full-close"
        assert (
            line["quantity"]
            == line["position_quantity"]
            == ("0.044" if short else "0.0009")
        )
        final = approve_exit_edition(
            home,
            opened,
            capsys,
            closing,
            cli,
            order_id=62107,
            remaining="0" if short else "0.0009",
        )
        assert final["side"] == ("BUY" if short else "SELL")
        assert final["quantity"] == ("0.044" if short else "0.0009")
        close_token = final["newClientOrderId"]
        if not short:
            assert exercise_paper_fixture([*cli, "status"]) == 0
            [row] = json.loads(capsys.readouterr().out)["held_exits"]
            assert row["state"] == "filled" and "closed_at" not in row
            assert "已平仓" not in verified_display(opened.root, info).decode()
            [risk] = opened.http.responses["GET", "/fapi/v2/positionRisk"](
                {"symbol": symbol}
            )
            risk["positionAmt"] = "0"
            opened.http.responses["GET", "/fapi/v2/account"]["positions"].clear()
            opened.clock.at += timedelta(seconds=1)
            assert exercise_paper_fixture([*cli, "reconcile", closing["id"]]) == 0
            capsys.readouterr()
        position = position_bodies(opened.database)[code]
        assert (position["quantity"], position["attribution_verified"]) == ("0", True)
        assert position["flat_attempts"] == trim_tokens | {
            opened.orders[symbol]: "0.066" if short else "0.0019",
            close_token: final["quantity"],
        }
        assert "take_profit_triggered" not in position
        assert exercise_paper_fixture([*cli, "status"]) == 0
        status = json.loads(capsys.readouterr().out)
        assert status["holdings"]["verified_flat"] is True
        assert status["holdings"]["positions"] == []
        html = verified_display(opened.root, info).decode()
        assert "已平仓" in html
        assert (f"买入 {final['quantity']} ETH" if short else "卖出 0.0009 BTC") in html
        opening = frozen_report(opened.root, NOW.date().isoformat(), "v02", RELEASE)
        with read_execution(opened.database) as (store, schema):
            exits = held_exit_attempts(
                store, schema, opened.root, opening, {*trim_tokens, close_token}
            )
        assert set(exits) == {*trim_tokens, close_token}
        assert all(exits[token][4] is None for token in trim_tokens)
        assert exits[close_token][4] == opened.clock.at


def test_exit_precedence_temperature_boundaries_and_non_triggering_pullbacks(
    tmp_path,
    monkeypatch,
    capsys,
):
    opened = open_crypto(tmp_path, monkeypatch, capsys)
    opened.http.calls.clear()
    now = NOW + timedelta(minutes=3)
    cases = (
        (
            "BTC-USD",
            "CC.BTCUSDT",
            "long",
            (
                (("开香槟", "危险信号"), "热", ["危险信号"]),
                (("开香槟",), "平", ["当期温度为平"]),
                ((), "平", ["当期温度为平"]),
                ((), "凉", ["当期温度离开右侧"]),
                ((), "寒", ["当期温度离开右侧"]),
                ((), "冻", ["当期温度离开右侧"]),
                ((), "温", []),
                ((), "热", []),
                ((), "沸", []),
                (("反抽警报", "上天台"), "温", []),
            ),
        ),
        (
            "ETH",
            "CC.ETHUSDT",
            "short",
            (
                (("上天台", "反抽警报"), "寒", ["反抽警报"]),
                (("上天台",), "平", ["当期温度为平"]),
                ((), "平", ["当期温度为平"]),
                ((), "温", ["当期温度离开左侧"]),
                ((), "热", ["当期温度离开左侧"]),
                ((), "沸", ["当期温度离开左侧"]),
                ((), "凉", []),
                ((), "寒", []),
                ((), "冻", []),
                (("危险信号", "开香槟"), "凉", []),
            ),
        ),
    )
    revision = 3
    for symbol, code, direction, matrix in cases:
        for labels, temperature, expected in matrix:
            evidence = prepare_exits(
                opened.root,
                now,
                f"v{revision:02}",
                [
                    {
                        "code": code,
                        "instrument_id": opened.instruments[symbol],
                        "labels": list(labels),
                        "temperature": temperature,
                    }
                ],
            )
            revision += 1
            row = next(row for row in retained_exits(*evidence) if row["code"] == code)
            assert row["state"] == ("due" if expected else "clear"), (
                labels,
                temperature,
            )
            if expected:
                assert row["action"] == f"exit-{direction}"
                assert row["exit_kind"] == "full-close", (labels, temperature)
                assert exit_reasons(row) == expected
            else:
                assert "action" not in row
                assert "exit_kind" not in row
    assert binance_writes(opened.http) == []


def test_dust_guard_skips_one_third_trim_below_min_qty_without_closing_round(
    tmp_path,
    monkeypatch,
    capsys,
):
    for short, symbol, raw, quantity, cost, trim, temp in (
        (False, "BTCUSDT", "BTC-USD", "0.0002", "20.4", "开香槟", "热"),
        (True, "ETHUSDT", "ETH", "0.002", "6", "上天台", "寒"),
    ):
        home = tmp_path / symbol
        home.mkdir()
        opened = open_crypto(
            home,
            monkeypatch,
            capsys,
            btc=not short,
            eth=short,
            partial=(symbol, quantity, cost),
            eth_partial_rules=False,
        )
        code = f"CC.{symbol}"
        opened.clock.at = NOW + timedelta(minutes=3)
        opened.http.calls.clear()
        observation = {
            "code": code,
            "instrument_id": opened.instruments[raw],
            "labels": [trim],
            "temperature": temp,
        }
        closing, info, cli = plan_exit_edition(
            home, opened, capsys, "v03", [observation],
        )
        [line] = closing["lines"]
        assert (line["exit_kind"], line["quantity"], line["signal"]) == (
            "full-close", quantity, trim,
        )
        assert binance_writes(opened.http) == []
        [row] = closing["held_exits"]
        assert (row["state"], row["exit_kind"], row["position_quantity"]) == (
            "due", "full-close", quantity,
        )
        html = verified_display(opened.root, info).decode()
        assert trim in html and "已跳过（碎单保护）" not in html
        assert "已平仓" not in html
        position = position_bodies(opened.database)[code]
        assert position["quantity"] == ("-" if short else "") + quantity
        assert position["flat_attempts"] == {}

        report_day, revision = info["report_date"], info["revision"]
        report = frozen_report(opened.root, report_day, revision, RELEASE)
        directory = opened.root / "reports/_evidence" / report_day / revision
        document = report.selection["held_exits"]
        [frozen] = document["rows"]
        assert frozen["exit_kind"] == "full-close" and scheduled_policy(frozen) is None
        prior = frozen | {
            "recorded_policy": "trend-v3-held-crypto-recorded/v1",
            "exit_kind": "trim-third",
        }
        selected = report.selection | {"held_exits": document | {"rows": [prior]}}
        assert retained_exits(
            report.projection, selected, report.info, directory,
        ) == [prior]
        order = approve_exit_edition(
            home, opened, capsys, closing, cli, order_id=62108, remaining="0"
        )
        assert order["quantity"] == quantity
        position = position_bodies(opened.database)[code]
        assert (position["quantity"], position["attribution_verified"]) == ("0", True)


def test_crypto_planning_keeps_skip_for_minimum_above_the_step(
    tmp_path, monkeypatch, capsys,
):
    opened = open_crypto(
        tmp_path, monkeypatch, capsys, btc=False, partial=("ETHUSDT", "0.002", "6"),
    )
    opened.clock.at = NOW + timedelta(minutes=3)
    opened.http.calls.clear()
    plan, _, _ = plan_exit_edition(tmp_path, opened, capsys, "v03", [{
        "code": "CC.ETHUSDT", "instrument_id": opened.instruments["ETH"],
        "labels": ["上天台"], "temperature": "寒",
    }])
    assert plan["lines"] == [] and binance_writes(opened.http) == []
    [row] = plan["held_exits"]
    assert (row["state"], row["reason"], row["position_quantity"]) == (
        "skipped", "exit_trim_below_minimum_size", "0.002",
    )


def btc_exit_observation(opened, label="开香槟"):
    return {
        "code": "CC.BTCUSDT",
        "instrument_id": opened.instruments["BTC-USD"],
        "labels": [label],
        "temperature": "热",
    }


def confirm_exit(home, opened, plan):
    show_plan(home, plan, opened.clock.at + timedelta(seconds=1))
    opened.clock.at += timedelta(seconds=2)
    tab_record(home, "user", "确认全部", opened.clock.at)


def restart_cycle(home, live, now, plan, result):
    from test_paper_crypto_plan import offline_demo_transport

    with result, pytest.MonkeyPatch.context() as monkeypatch:
        http = demo_execution_http()
        offline_demo_transport(monkeypatch, http)
        code = run_daily_plan(
            home, PlanningOpenD(), now, live, monkeypatch, command=("cycle", plan)
        )
        result.send((code, binance_writes(http)))


def test_safety_guards_tab_only_policy_unknown_no_replay_inventory_mismatch_and_same_session_reentry(  # noqa: E501
    tmp_path,
    monkeypatch,
    capsys,
):
    for name, changes, expected in (
        ("quantity", {"positionAmt": "0.0050"}, "exit_inventory_unverified"),
        ("price", {"entryPrice": "103000"}, "exit_inventory_unverified"),
        ("leverage", {"leverage": "2"}, "exit_inventory_unverified"),
        ("order", {}, "exit_order_pending"),
    ):
        home = tmp_path / name
        home.mkdir()
        opened = open_crypto(home, monkeypatch, capsys, eth=False)
        opened.clock.at = NOW + timedelta(minutes=3)
        plan, _, cli = plan_exit_edition(
            home, opened, capsys, "v03", [btc_exit_observation(opened)]
        )
        confirm_exit(home, opened, plan)
        [risk] = opened.http.responses["GET", "/fapi/v2/positionRisk"](
            {"symbol": "BTCUSDT"}
        )
        risk.update(changes)
        if name == "order":
            opened.http.responses["GET", "/fapi/v1/openOrders"] = lambda params: [
                {"symbol": params["symbol"], "orderId": 9}
            ]
        opened.http.calls.clear()
        assert exercise_paper_fixture([*cli, "approve", plan["id"]]) == 0
        [result] = tab_results(capsys)
        assert (result["state"], result["reason"]) == ("skipped", expected)
        assert binance_writes(opened.http) == []

    for mode in ("unapproved", "withdrawn", "expired"):
        home = tmp_path / mode
        home.mkdir()
        opened = open_crypto(home, monkeypatch, capsys, eth=False)
        opened.clock.at = NOW + timedelta(minutes=3)
        plan, _, cli = plan_exit_edition(
            home, opened, capsys, "v03", [btc_exit_observation(opened, "危险信号")]
        )
        if mode != "unapproved":
            confirm_exit(home, opened, plan)
        if mode == "withdrawn":
            opened.clock.at += timedelta(seconds=1)
            tab_record(home, "user", plan["withdraw_all"], opened.clock.at)
        if mode == "expired":
            opened.clock.at = opened.clock.at.replace(
                hour=0, minute=0, second=0
            ) + timedelta(days=1)
        opened.http.calls.clear()
        result = exercise_paper_fixture([*cli, "approve", plan["id"]])
        assert result in (0, 2)
        capsys.readouterr()
        assert binance_writes(opened.http) == []

    home = tmp_path / "unknown"
    home.mkdir()
    opened = open_crypto(home, monkeypatch, capsys, eth=False)
    opened.clock.at = NOW + timedelta(minutes=3)
    plan, _, cli = plan_exit_edition(
        home, opened, capsys, "v03", [btc_exit_observation(opened)]
    )
    confirm_exit(home, opened, plan)
    opened.http.calls.clear()
    fill_reduction(opened.http, order_id=62109, remaining="0.0013")
    settle = opened.http.responses["POST", "/fapi/v1/order"]

    def timeout(_params):
        raise TimeoutError("offline timeout after transmission")

    opened.http.responses["POST", "/fapi/v1/order"] = timeout
    assert exercise_paper_fixture([*cli, "approve", plan["id"]]) == 0
    [result] = tab_results(capsys)
    assert result["state"] == "unknown"
    [(_, order)] = binance_writes(opened.http)
    assert exercise_paper_fixture([*cli, "approve", plan["id"]]) == 2
    capsys.readouterr()
    assert binance_writes(opened.http) == [("/fapi/v1/order", order)]

    opened.clock.at += timedelta(minutes=1)
    blocked, _, _ = plan_exit_edition(
        home, opened, capsys, "v04", [btc_exit_observation(opened, "危险信号")]
    )
    assert blocked["lines"] == []
    assert [row["state"] for row in blocked["held_exits"]] == ["pending"]
    context = get_context("spawn")
    read, write = context.Pipe(duplex=False)
    with read, write:
        process = context.Process(
            target=restart_cycle,
            args=(home, opened.live, opened.clock.at, blocked["id"], write),
        )
        process.start()
        write.close()
        try:
            assert read.poll(10), "restart cycle did not return within the watchdog"
            assert read.recv() == (2, [])
            process.join(10)
            assert process.exitcode == 0
        finally:
            if process.is_alive():
                process.terminate()
                process.join()
            process.close()

    lookup = opened.http.responses["GET", "/fapi/v1/order"]
    opened.http.responses["GET", "/fapi/v1/order"] = lambda _params: order_receipt(
        symbol="BTCUSDT",
        side="SELL",
        orderId=62109,
        reduceOnly=True,
        status="NEW",
        clientOrderId=order["newClientOrderId"],
        origQty="0.0006",
        executedQty="0",
        avgPrice="0",
        cumQuote="0",
    )
    assert exercise_paper_fixture([*cli, "reconcile", plan["id"]]) == 0
    [result] = tab_results(capsys)
    assert result["state"] == "active"
    opened.clock.at += timedelta(minutes=1)
    blocked, _, _ = plan_exit_edition(
        home, opened, capsys, "v05", [btc_exit_observation(opened)]
    )
    assert blocked["lines"] == []
    assert [row["state"] for row in blocked["held_exits"]] == ["pending"]
    opened.http.responses["GET", "/fapi/v1/order"] = lookup
    settle(order)
    assert exercise_paper_fixture([*cli, "reconcile", plan["id"]]) == 0
    [result] = tab_results(capsys)
    assert (result["state"], result["filled"]) == ("filled", "0.0006")
    assert binance_writes(opened.http) == [("/fapi/v1/order", order)]
    with transaction(opened.database) as store:
        assert placed_exit_codes(store, cli[-1]) == {"CC.BTCUSDT"}

    home = tmp_path / "short-reentry"
    home.mkdir()
    opened = open_crypto(home, monkeypatch, capsys, btc=False)
    opened.clock.at = NOW + timedelta(minutes=3)
    plan, _, cli = plan_exit_edition(
        home,
        opened,
        capsys,
        "v03",
        [
            {
                "code": "CC.ETHUSDT",
                "instrument_id": opened.instruments["ETH"],
                "labels": ["反抽警报"],
                "temperature": "寒",
            }
        ],
    )
    approve_exit_edition(home, opened, capsys, plan, cli, order_id=62110, remaining="0")
    with transaction(opened.database) as store:
        assert placed_exit_codes(store, cli[-1]) == {"CC.ETHUSDT"}

    home = tmp_path / "mixed"
    home.mkdir()
    sdk = FilledOpenD()
    opened = open_crypto(home, monkeypatch, capsys, sdk=sdk)
    opened.clock.at += timedelta(minutes=1)
    sdk.snapshot_time = f"{opened.clock.at.date()} 09:30:00"
    sdk.positions[0]["can_sell_qty"] = sdk.positions[0]["qty"]
    use_calendar_response(sdk, monkeypatch)
    observations = [
        btc_exit_observation(opened),
        {
            "code": "CC.ETHUSDT",
            "instrument_id": opened.instruments["ETH"],
            "labels": ["反抽警报"],
            "temperature": "寒",
        },
        {
            "code": "US.ABC",
            "market": "US",
            "instrument_type": "stock",
            "instrument_id": opened.instruments["ABC"],
            "labels": ["危险信号"],
        },
    ]
    evidence = prepare_exits(
        opened.root, opened.clock.at, "v03", observations, calendar_sdk=sdk
    )
    frozen = {row["code"]: row for row in retained_exits(*evidence)}
    assert scheduled_policy(frozen["CC.BTCUSDT"]) is None
    assert scheduled_policy(frozen["CC.ETHUSDT"]) is None
    assert scheduled_policy(frozen["US.ABC"]) is not None
    info = publish_fixture(home, evidence)
    opened.clock.at += timedelta(seconds=1)
    cli = ["--session", NATIVE_SESSION, "--report-date", info["report_date"]]
    assert exercise_paper_fixture([*cli, "plan"]) == 0
    mixed = json.loads(capsys.readouterr().out)
    assert {line["code"] for line in mixed["lines"]} == {
        "CC.BTCUSDT",
        "CC.ETHUSDT",
        "US.ABC",
    }
    state = home / ".config/trend-animals/daily-state"
    handoff = paper_authority.handoff_identity(cli[-1], NATIVE_LAUNCH, info)
    private_input(state, f"{cli[-1]}.local-authority.json", handoff | {
        "fees_sha256": info["fees_sha256"], "verified_at": opened.clock.at.timestamp(),
    })
    private_input(
        state,
        f"{cli[-1]}.paper-handoff.json",
        handoff
        | {
            "session": NATIVE_SESSION,
            "phase": "execution",
            "status": "requested",
        },
    )
    place_stock = sdk.place_order

    def exit_stock(**params):
        status, [receipt] = place_stock(**params)
        assert params["trd_side"] == "SELL"
        receipt["order_id"] = "paper-sell"
        sdk.positions.clear()
        return status, [receipt]

    monkeypatch.setattr(sdk, "place_order", exit_stock)
    opened.http.calls.clear()
    with pytest.raises(SystemExit, match="2"):
        paper_cli.main([*cli, "scheduled-danger", "--handoff", handoff["token"]])
    assert len(sdk.writes) == 1 and binance_writes(opened.http) == []
    capsys.readouterr()
    clock = opened.clock
    show_plan(home, mixed, clock.at)
    clock.at += timedelta(seconds=1)
    stock_number = next(index for index, line in enumerate(mixed["lines"], 1)
                        if line["code"] == "US.ABC")
    tab_record(home, "user", f"只确认第{stock_number}项", clock.at)
    assert exercise_paper_fixture([*cli, "approve", mixed["id"]]) == 0
    [result] = tab_results(capsys)
    assert (result["code"], result["state"]) == ("US.ABC", "filled")
    assert binance_writes(opened.http) == []
    assert [(order["code"], order["trd_side"]) for order in sdk.writes] == [
        ("US.ABC", "BUY"),
        ("US.ABC", "SELL"),
    ]

    scope = paper_authority.scheduled_scope(home, opened.root, cli[-1], NATIVE_SESSION)
    broker = paper_cli.build_broker(home, paper_cli.settings(home))
    try:
        service = PaperEntry(opened.database, broker, scope)
        items = {
            line["item"] for line in mixed["lines"] if line["code"].startswith("CC.")
        }
        before = (list(sdk.calls), list(sdk.quote_calls))
        assert service.reconcile(mixed["id"], now=opened.clock.at, items=items) == []
        assert (sdk.calls, sdk.quote_calls) == before
    finally:
        broker.close()


def open_split_crypto(tmp_path, monkeypatch, capsys):
    from test_held_exit import expand_opening_report

    opened = open_crypto(
        tmp_path, monkeypatch, capsys, eth=False,
        partial=("BTCUSDT", "0.0008", "81.6"),
    )
    opened.clock.at += timedelta(seconds=3)
    expanded = expand_opening_report(tmp_path, opened.root, opened.clock.at)
    [opening] = expanded["lines"]
    show_plan(tmp_path, expanded, opened.clock.at)
    prior_lookup = opened.http.responses["GET", "/fapi/v1/order"]
    fill_orders(opened.http, {"BTCUSDT": (62102, "0.0011", "112.2")})
    submit = opened.http.responses["POST", "/fapi/v1/order"]
    new_lookup = opened.http.responses["GET", "/fapi/v1/order"]
    position_risk = opened.http.responses["GET", "/fapi/v2/positionRisk"]
    [position] = opened.http.responses["GET", "/fapi/v2/account"]["positions"]

    def fill_retry(params):
        receipt = submit(params)
        [risk] = position_risk({"symbol": params["symbol"]})
        risk["positionAmt"] = position["positionAmt"] = "0.0019"
        return receipt

    def lookup(params):
        return (
            prior_lookup(params)
            if params["origClientOrderId"] in opened.orders.values()
            else new_lookup(params)
        )

    opened.http.responses["POST", "/fapi/v1/order"] = fill_retry
    opened.http.responses["GET", "/fapi/v1/order"] = lookup
    opened.clock.at += timedelta(seconds=1)
    token = opened.orders["BTCUSDT"]
    reply = f"模拟重试 {expanded['id']} {opening['item']} 0.0011 {token}"
    tab_record(tmp_path, "user", reply, opened.clock.at)
    assert tab_command("submit", expanded["id"], "--retry-item", opening["item"]) == 0
    [receipt] = tab_results(capsys)
    assert (receipt["state"], receipt["filled"]) == ("filled", "0.0019")
    opened.clock.at += timedelta(seconds=1)
    assert tab_command("reconcile", expanded["id"]) == 0
    [receipt] = tab_results(capsys)
    assert receipt["state"] == "filled"
    with read_execution(opened.database) as (db, _):
        retry = db.execute(
            "SELECT token, reconciled FROM attempts WHERE plan=? AND number=2",
            (expanded["id"],),
        ).fetchone()
        assert retry["reconciled"] is not None
        return opened, expanded, dict(retry)


def test_cross_plan_crypto_retry_retains_origin_for_next_report(
    tmp_path, monkeypatch, capsys,
):
    from trend_v3.paper_authority import latest_report

    opened, expanded, retry = open_split_crypto(tmp_path, monkeypatch, capsys)
    token = opened.orders["BTCUSDT"]
    opened.clock.at += timedelta(days=1)
    [held] = stock_origins(opened.root, opened.clock.at)
    origin = held["origin"]
    assert held["quantity"] == "0.0019"
    assert origin["attempt"] == token and origin["plan"] != expanded["id"]
    assert origin["open_fills"][retry["token"]]["plan"] == expanded["id"]
    evidence = prepare_exits(
        opened.root, opened.clock.at, "v01",
        [btc_exit_observation(opened, "危险信号")],
    )
    info = publish_fixture(tmp_path, evidence)
    day = info["report_date"]
    artifacts = latest_report(opened.root, day, RELEASE)
    [row] = retained_exits(*artifacts, evidence[-1])
    assert row["state"] == "due" and row["origin"] == origin
    broker = paper_cli.build_broker(
        tmp_path, paper_cli.settings(tmp_path), clock=lambda: opened.clock.at,
    )
    try:
        service = PaperEntry(
            opened.database, broker,
            {"date": day, "kind": "scheduled", "owner": "next", "id": "next"},
        )
        plan = paper_cli.plan_report(
            service, artifacts, opened.root / "reports/_evidence", opened.clock.at
        )
    finally:
        broker.close()
    [exit_line] = plan["lines"]
    assert (exit_line["action"], exit_line["quantity"]) == ("exit-long", "0.0019")


@pytest.mark.parametrize("original_plan_available", [True, False])
def test_fixed_exit_card_uses_only_verified_position_quantity(
    tmp_path, monkeypatch, capsys, original_plan_available,
):
    from test_held_exit import held_approval_service
    from test_interactive_notify import decision_buttons

    from trend_v3.interactive_notify import build_feishu_card

    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False)
    opened.clock.at += timedelta(minutes=3)
    close, _, cli = plan_exit_edition(
        tmp_path, opened, capsys, "v03", [btc_exit_observation(opened, "危险信号")],
    )
    service = held_approval_service(tmp_path, opened.root, opened.clock)
    with transaction(opened.database) as store:
        (body,) = store.execute(
            "SELECT body FROM plans WHERE id=?", (close["id"],),
        ).fetchone()
        original = json.loads(body)
    [line] = original["lines"]
    [held] = original["held_exits"]
    assert line["position_quantity"] == "0.0019"
    resized = line | {"item": "changed-exit-item", "position_quantity": "0.0013"}
    current = original | {
        "id": "changed-exit-plan", "lines": [resized],
        "held_exits": [held | {"position_quantity": "0.0013"}],
    }
    artifacts = service.latest_report(DAY, source_only=True)

    def display(plan):
        view = service._inspection(artifacts, plan, opened.clock.at)
        [item] = view["items"]
        card = build_feishu_card(view, report_link="", window_stage="execution")
        return item, json.dumps(card, ensure_ascii=False), decision_buttons(card)

    pending_line = {
        key: value for key, value in resized.items() if key != "position_quantity"
    }
    pending, card, buttons = display(current | {"lines": [pending_line]})
    assert pending["position_quantity"] == "0.0013" and "在仓 0.0013" in card
    assert {button["value"]["action"] for button in buttons} == {"approve", "deny"}

    approve_exit_edition(
        tmp_path, opened, capsys, close, cli, order_id=62201, remaining="0",
    )
    if not original_plan_available:
        with transaction(opened.database) as store:
            store.execute("UPDATE plans SET body='{}' WHERE id=?", (close["id"],))
    item, card, buttons = display(current)
    if original_plan_available:
        assert (item["state"], item["order_id"]) == ("filled", "62201")
        assert item["position_quantity"] == "0.0019" and "在仓 0.0019" in card
    else:
        assert item["state"] == "unknown" and "结果待核" in card
        assert item["position_quantity"] is None and "在仓 " not in card
    assert "在仓 0.0013" not in card
    assert not buttons
