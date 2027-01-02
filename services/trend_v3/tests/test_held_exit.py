"""Synthetic held-stock round trips through the scheduled paper commands."""

import fcntl
import json
import multiprocessing
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from threading import Barrier, Event, get_ident
from time import monotonic
from types import SimpleNamespace

import pytest
import test_paper_entry
from test_kelly_paper import deal, order
from test_paper_entry import (
    DATA_DAY,
    DAY,
    NATIVE_LAUNCH,
    OPEN,
    RELEASE,
    BridgeOpenD,
    PlanningOpenD,
    delivery_boundaries,
    exercise_paper_fixture,
    frozen_bridge,
    private_input,
    tab_cli,
    tab_record,
    versioned_edition,
)

from trend_v3 import kelly_paper, paper_cli, paper_exit, paper_report
from trend_v3.kelly_paper_source import frozen_report
from trend_v3.kelly_report import offline_verified_reader, report_kelly
from trend_v3.market_calendars import builtin_applicability
from trend_v3.paper_calendar import CALENDAR_FILE, acquire_calendar, verified_calendars
from trend_v3.paper_futu import FutuPaperBroker

RUN_PROCESS = subprocess.run
delivery_host = test_paper_entry.delivery_host


@pytest.mark.parametrize("partial", [False, True], ids=["filled", "partial-cancelled"])
def test_legacy_paper_cli_commands_and_manual_holdings_fail_closed_while_readonly_status_and_positional_reconcile_work(  # noqa: E501
    tmp_path, monkeypatch, capsys, partial,
):
    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_exec import binance_writes, fill_orders
    from test_paper_crypto_plan import NOW

    from trend_v3 import paper_cli
    from trend_v3.paper_approval import RELEASE_SETTINGS

    service, reader, http = approval_case(tmp_path)
    monkeypatch.setattr(Path, "home", classmethod(lambda _: tmp_path))
    monkeypatch.setattr(paper_cli, "utc_now", lambda: NOW)
    release = tmp_path / RELEASE_SETTINGS
    release.write_text(f"PIN = {RELEASE!r}\n")
    release.chmod(0o600)
    config = service.config.paper_settings_path
    config.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    private_input(config.parent, config.name, {"environment": "SIMULATE"})
    calls = []

    def connect(*_args, **_kwargs):
        calls.append(True)
        return service.broker_factory()

    monkeypatch.setattr(paper_cli, "build_broker", connect)
    for args in (["plan"], ["approve", "old"], ["cycle", "old"],
                 ["submit", "old", "--retry-item", "item"],
                 ["scheduled-danger", "--handoff", "old"],
                 ["manual-holdings", "snapshot.json"]):
        with pytest.raises(SystemExit) as stopped:
            paper_cli.main(args)
        assert stopped.value.code == 2
        assert "已停用" in capsys.readouterr().err
    assert calls == []
    assert not service.database.parent.exists()
    assert paper_cli.main(["status"]) == 0
    assert json.loads(capsys.readouterr().out) is None
    assert not service.database.exists()

    inspection = service.inspect_report(DAY)
    [item] = inspection["items"]
    old_plan, _ = service._current(DAY)
    scope = {"owner": old_plan["owner"], "id": old_plan["session"],
             "date": DAY, "kind": "scheduled"}
    proof = {"timestamp": NOW.isoformat()}
    assert service._entry(scope, DAY, reply=proof).record_manual_holdings({
        "schema": "trend-v3-manual-holdings.v1",
        "strategy": "trend-v3", "environment": "SIMULATE", "date": DAY,
        "report_version": old_plan["report_version"], "account": "manual-crypto",
        "positions": [{"code": "BTC", "market": "CRYPTO", "product": "crypto",
                       "currency": "USD", "quantity": "0.1", "average_entry": "64000"}],
    }, proof, now=NOW)
    fill_orders(http, {"BTCUSDT": (62101, "0.0011", "99") if partial
                      else (62101, "0.0022", "198")})
    transmit = ("POST", "/fapi/v1/order")
    query = ("GET", "/fapi/v1/order")
    submit, find = http.responses[transmit], http.responses[query]

    def lost_response(params):
        submit(params)
        raise TimeoutError("original response lost")

    http.responses[transmit] = lost_response
    http.responses[query] = TimeoutError()
    assert service.decide(**request_for(item, inspection))["item"]["state"] == "unknown"
    frozen_db = service.database.read_bytes()
    assert paper_cli.main(["--report-date", DAY, "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["report_version"] == inspection["revision"]
    assert status["results"][0]["state"] == "unknown"
    assert status["results"][0]["reconciled"] is False
    [holding] = status["holdings"]["positions"]
    assert (holding["code"], holding["quantity"], holding["average_entry"]) == (
        "BTC", "0.1", "64000",
    )
    assert service.database.read_bytes() == frozen_db and calls == []

    http.responses[query] = (
        (lambda params: find(params) | {"status": "CANCELED"}) if partial else find
    )
    monkeypatch.setattr(paper_cli, "utc_now", lambda: NOW + timedelta(days=3))
    assert paper_cli.main(["reconcile", inspection["plan_id"]]) == 0
    [receipt] = json.loads(capsys.readouterr().out)["results"]
    assert receipt["state"] == ("cancelled" if partial else "filled")
    assert receipt["reconciled"] is True
    assert receipt["remaining"] == ("0.0011" if partial else 0)
    assert "retry_reply" not in receipt
    after_reconcile = service.database.read_bytes()
    assert paper_cli.main(["--report-date", DAY, "status"]) == 0
    [historical] = json.loads(capsys.readouterr().out)["results"]
    assert (historical["state"], historical["reconciled"], historical["remaining"]) == (
        receipt["state"], True, receipt["remaining"],
    )
    assert service.database.read_bytes() == after_reconcile
    assert calls == [True]
    assert [path for path, _ in binance_writes(http)].count("/fapi/v1/order") == 1
    assert reader.is_file()


def test_right_side_opening_accepts_verified_warm_to_boiling_bridge(tmp_path):
    projection, selection, info = test_paper_entry.dec8_bridge(tmp_path, [
        ("老登资产代表", 80, "green", [
            ("000538.SZ", "云南白药", 94, "沸", "stock", ["温转热"], "qualified"),
        ]),
    ])
    report = SimpleNamespace(projection=projection, selection=selection, info=info)
    line = {"signal": "温转热", "observation_paths": ["/long/0/direct/0"]}
    assert paper_exit.right_side_opening(report, line, "老登资产代表", tmp_path)


def test_right_side_opening_reads_historical_bridge_with_unrelated_laodeng(tmp_path):
    projection, selection, info = test_paper_entry.dec8_bridge(tmp_path, [
        ("老登资产代表", 80, "green", [
            ("000538.SZ", "云南白药", None, "热", "stock", ["温转热"], "qualified"),
        ]),
        ("另一大类", 87, None, [
            ("600887.SH", "伊利股份", None, "热", "stock", ["温转热"], "qualified"),
        ]),
    ])
    selection["daily_bridge"].pop("display_sources")
    report = SimpleNamespace(projection=projection, selection=selection, info=info)
    line = {"signal": "温转热", "observation_paths": ["/long/1/direct/0"]}
    assert paper_exit.right_side_opening(report, line, "另一大类", tmp_path)


@pytest.mark.parametrize("cn", [False, True])
def test_revised_reader_keeps_completed_exit_before_and_after_plan(
    tmp_path, monkeypatch, capsys, delivery_host, cn,
):
    """A later frozen candidate still refers to the original completed round."""
    root, live, sdk, clock, call = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=BridgeOpenD() if cn else None,
    )
    code, market, instrument = (
        ("SH.699998", "CN", "exact-CN-699998.SH") if cn
        else ("US.ABC", "US", "exact-US-ABC")
    )
    use_calendar_response(sdk, monkeypatch)
    place = sdk.place_order

    def sell_order(**params):
        status, rows = place(**params)
        rows[0]["order_id"] = "paper-b"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", sell_order)
    clock.at += timedelta(seconds=4)
    token, boundary = publish_exit_edition(
        tmp_path, root, live, clock.at, [], delivery_host, monkeypatch,
        calendar_sdk=sdk, code=code, market=market, instrument_id=instrument,
        temperature="平",
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    approve_current_held_exits(held_approval_service(tmp_path, root, clock))
    capsys.readouterr()
    buy, sell = sdk.writes
    clock.at += timedelta(seconds=1)
    revised, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, [], delivery_host, monkeypatch,
        calendar_sdk=sdk, code=code, market=market, instrument_id=instrument,
        temperature="平", revision="v04", boundary=boundary,
    )
    directory = root / "reports/_evidence" / DAY / "v04"
    info = json.loads((directory / "report-verification.json").read_text())
    original = (directory / "reader-original.html").read_bytes()
    old_manifest = json.loads((directory / "paper-display.json").read_text())
    old_display = paper_report.verified_display(root, info)
    before_fill = clock.at
    for quantity in (40, 100):
        clock.at += timedelta(seconds=1)
        sdk.history = [sdk.history[0], sell | {
            "order_id": "paper-b", "order_status": (
                "FILLED_PART" if quantity == 40 else "FILLED_ALL"
            ), "dealt_qty": quantity, "dealt_avg_price": "18.6",
        }]
        sdk.positions[0].update(qty=100 - quantity if quantity < 100 else 100)
        assert call("reconcile", plan["id"]) == 0
        capsys.readouterr()
        assert paper_report.refresh_report(root, DAY, RELEASE, clock.at)
        assert "已平仓" not in (root / "reports" / f"{DAY}.html").read_text()
    clock.at += timedelta(seconds=1)
    sdk.positions = []
    assert call("reconcile", plan["id"]) == 0
    capsys.readouterr()
    expected = (
        f"{code} · 已平仓 · 当期个股温度为平 · 卖出 100 股 · 剩余 0 股"
        f" · 平仓日期 {DAY}"
    )
    source = frozen_report(root, DAY, "v04", RELEASE)
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    connect, snapshots = sqlite3.connect, []

    class FrozenRead(sqlite3.Connection):
        def execute(self, sql, *args, **kwargs):
            result = super().execute(sql, *args, **kwargs)
            if (sql == "SELECT * FROM position_history"
                or sql.startswith("SELECT attempts.token, attempts.item, plans.body")):
                snapshots.append((self, self.in_transaction))
            return result

    def observe_frozen(path, *args, **kwargs):
        if str(path).split("?", 1)[0] in {str(database), database.as_uri()}:
            kwargs["factory"] = FrozenRead
        return connect(path, *args, **kwargs)

    # v04 has no matching current plan yet. Observe the real holdings and
    # completion reads at SQLite's boundary, preserving the business result.
    with monkeypatch.context() as observation:
        observation.setattr(sqlite3, "connect", observe_frozen)
        frozen = paper_report.stored_status(
            root, DAY, clock.at, info, selection=source.selection,
        )
    assert frozen["holdings"]["verified_flat"]
    assert frozen["held_exits"][0]["state"] == "filled"
    assert len(snapshots) >= 2
    assert all(in_transaction for _, in_transaction in snapshots), snapshots
    assert len({id(connection) for connection, _ in snapshots}) == 1, snapshots
    for planned in (False, True):
        if planned:
            assert call("plan", "--handoff", revised) == 0
            current = json.loads(capsys.readouterr().out)
            assert current["lines"] == []
        for _ in range(2):
            clock.at += timedelta(seconds=1)
            host_time(monkeypatch, lambda: clock.at)
            assert delivery_host.host_sync_once(
                tmp_path, DAY, NATIVE_LAUNCH, clock.at.timestamp()
            )["uploaded"]
            html = (root / "reports" / f"{DAY}.html").read_text()
            assert expected in html
            exits = html.split('class="paper-exits"', 1)[1].split('</ul>', 1)[0]
            assert "待平多" not in exits and "退出待核" not in exits
            assert paper_report.verified_display(root, info).decode() == html
            assert offline_verified_reader(
                directory / "reader-projection.json", DAY, "v04",
                info["projection_sha256"],
            ).decode() == html
    assert (
        paper_report.verified_display(root, info, manifest=old_manifest) == old_display
    )
    assert (directory / "reader-original.html").read_bytes() == original
    assert "已平仓" not in paper_report.display_bytes(
        original, paper_report.stored_status(
            root, DAY, before_fill, info,
            selection=frozen_report(root, DAY, "v04", RELEASE).selection,
        ), DAY, "v04",
    ).decode()
    output = tmp_path / "offline-full-reader.html"
    renderer = Path(__file__).resolve().parents[1] / (
        ".agents/skills/trend-v3-daily-report/render_report.py"
    )
    rendered = RUN_PROCESS(
        [sys.executable, str(renderer), str(directory / "reader-projection.json"),
         str(output), "--report-revision", "v04", "--verified-reader"],
        capture_output=True, text=True, timeout=10,
        env={**os.environ, "HOME": str(tmp_path)},
    )
    assert rendered.returncode == 0, rendered.stderr
    assert output.read_text() == html
    source = frozen_report(root, DAY, "v04", RELEASE)
    invalid = paper_report.stored_status(
        root, DAY, clock.at, info, selection=source.selection,
    )
    invalid["held_exits"][0]["closed_at"] = "<script>private-date</script>"
    invalid_html = paper_report.display_bytes(
        original, invalid, DAY, "v04", presentation="kelly-table-v5",
    ).decode()
    assert "<script>" not in invalid_html and "已平仓" not in invalid_html
    for field, value in (("position", "different-account-position"),
                         ("instrument_id", "different-instrument"),
                         ("origin", {"attempt": "different-opening-round"})):
        selection = json.loads(json.dumps(source.selection))
        selection["held_exits"]["rows"][0][field] = value
        status = paper_report.stored_status(
            root, DAY, clock.at, info, selection=selection,
        )
        assert not any(row.get("closed_at") for row in status["held_exits"])
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        identity, body = db.execute(
            "SELECT identity, body FROM position_history ORDER BY as_of DESC LIMIT 1"
        ).fetchone()
        closed_position = json.loads(body)
    clock.at += timedelta(seconds=1)
    sdk.positions = [{
        "acc_id": 42, "code": code, "currency": "CNY" if cn else "USD",
        "qty": 100, "can_sell_qty": 100, "market_val": "2000",
        "nominal_price": "20", "cost_price": "20", "cost_price_valid": True,
    }]
    assert call("reconcile", plan["id"]) == 0
    capsys.readouterr()
    assert paper_report.refresh_report(root, DAY, RELEASE, clock.at)
    assert "已平仓" not in (root / "reports" / f"{DAY}.html").read_text()
    assert (
        paper_report.verified_display(root, info, manifest=old_manifest) == old_display
    )
    # A different round's later flat watermark cannot complete this frozen row.
    clock.at += timedelta(seconds=1)
    closed_position["as_of"] = clock.at.isoformat()
    closed_position["flat_attempts"]["different-opening-round"] = 100
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("INSERT INTO position_history VALUES (?, ?, ?)",
                   (identity, clock.at.isoformat(), json.dumps(closed_position)))
    status = paper_report.stored_status(
        root, DAY, clock.at, info, selection=source.selection,
    )
    assert not any(row.get("closed_at") for row in status["held_exits"])
    assert len(sdk.writes) == 2


def expand_opening_report(home, root, now):
    from trend_v3 import paper_cli
    from trend_v3.paper_authority import latest_report, scheduled_scope
    from trend_v3.paper_entry import PaperEntry

    scope = scheduled_scope(home, root, DAY, test_paper_entry.NATIVE_SESSION)
    evidence = root / "reports/_evidence"
    artifacts = latest_report(root, DAY, RELEASE)
    broker = paper_cli.build_broker(home, paper_cli.settings(home), clock=lambda: now)
    try:
        service = PaperEntry(evidence / ".paper-entry/state.sqlite3", broker, scope)
        return paper_cli.plan_report(
            service, artifacts, evidence, now, expand_wave=True,
        )
    finally:
        broker.close()


def open_stock(home, monkeypatch, capsys, *, retry_opening=False, cn_sdk=None,
               shares=100, entry_price="20", expansion=None, cn_currency="CNY",
               filled_shares=None):
    release_dir = home / ".config/trend-animals/skill-releases" / RELEASE
    release_dir.mkdir(parents=True)
    discipline = release_dir / "纪律.md"
    discipline.write_text("# 趋势交易纪律 v3.3（合成）\n")
    discipline.chmod(0o644)
    cn = cn_sdk is not None
    stock, market, code, currency = (
        ("699998.SH", "CN", "SH.699998", "CNY")
        if cn
        else ("ABC", "US", "US.ABC", "USD")
    )
    root, live, now, _, _ = frozen_bridge(
        home,
        [(stock, market, "qualified")],
        late=not cn, cn_currency=cn_currency,
    )
    sdk = cn_sdk if cn else PlanningOpenD()
    clock, call = tab_cli(home, monkeypatch, sdk, live, start=now)
    plan = json.loads(capsys.readouterr().out)
    service = test_paper_entry.fixture_card_service(home, lambda: clock.at)
    if retry_opening:
        legacy, _ = test_paper_entry.seed_legacy_security_plan(service, DAY)
        plan = paper_cli.public_plan(legacy)
        assert [(row["code"], row["quantity"]) for row in plan["lines"]] == [
            (code, shares),
        ]
        clock.at += timedelta(seconds=1)
        tab_record(home, "assistant", plan["display"], clock.at, phase="final_answer")
    market_open = now.replace(hour=9, minute=30) if cn else OPEN
    clock.at = market_open + timedelta(seconds=1)
    sdk.snapshot_time = f"{DAY} 09:30:00"
    if retry_opening:
        tab_record(home, "user", "只确认第1项", clock.at)
        assert call("approve", plan["id"]) == 0
        capsys.readouterr()
    else:
        test_paper_entry.approve_fixture_security(service, DAY, code, shares)
    (opening,) = sdk.writes
    assert (opening["code"], opening["qty"]) == (code, shares)
    filled_shares = shares if filled_shares is None else filled_shares
    sdk.history = [
        {
            **opening,
            "order_id": "paper-a",
            "order_status": (
                "FILLED_ALL" if filled_shares == shares else "CANCELLED_PART"
            ),
            "dealt_qty": filled_shares,
            "dealt_avg_price": entry_price,
        }
    ]
    sdk.positions = [
        {
            "acc_id": 42,
            "code": code,
            "currency": currency,
            "qty": filled_shares,
            "can_sell_qty": filled_shares,
            "market_val": "2100",
            "nominal_price": "21",
            "cost_price": entry_price,
            "cost_price_valid": True,
        }
    ]
    if retry_opening:
        sdk.history[0].update(order_status="CANCELLED_PART", dealt_qty=40)
        sdk.positions[0].update(qty=40, can_sell_qty=40, market_val="840")
        clock.at += timedelta(seconds=1)
        if expansion == "before-reconcile":
            expanded = expand_opening_report(home, root, clock.at)
            assert expanded["id"] != plan["id"]
            plan = expanded
            tab_record(
                home, "assistant", plan["display"], clock.at, phase="final_answer",
            )
        assert call("reconcile", plan["id"]) == 0
        [partial] = json.loads(capsys.readouterr().out)["results"]
        assert partial["state"] == "cancelled" and partial["remaining"] == 60
        assert partial["reconciled"] and "retry_reply" not in partial
        database = root / "reports/_evidence/.paper-entry/state.sqlite3"
        with closing(sqlite3.connect(database)) as db:
            (original_attempt,) = db.execute(
                "SELECT token FROM attempts WHERE number=1",
            ).fetchone()
        retry_prompt = " ".join(("模拟重试", plan["id"], plan["lines"][0]["item"],
                                 "60", original_attempt))
        assert retry_prompt.startswith(f"模拟重试 {plan['id']} ")
        if expansion == "after-reconcile":
            expanded = expand_opening_report(home, root, clock.at)
            assert expanded["id"] != plan["id"]
            retry_prompt = retry_prompt.replace(plan["id"], expanded["id"], 1)
            plan = expanded
            tab_record(
                home, "assistant", plan["display"], clock.at, phase="final_answer",
            )
        record = sdk.place_order

        def place(**params):
            status, orders = record(**params)
            orders[0]["order_id"] = "paper-retry"
            return status, orders

        monkeypatch.setattr(sdk, "place_order", place)
        clock.at += timedelta(seconds=1)
        tab_record(home, "user", retry_prompt, clock.at)
        assert call("submit", plan["id"], "--retry-item", plan["lines"][0]["item"]) == 0
        capsys.readouterr()
        sdk.history.append(
            sdk.writes[-1]
            | {
                "order_id": "paper-retry",
                "order_status": "FILLED_ALL",
                "dealt_qty": 60,
                "dealt_avg_price": entry_price,
            }
        )
        sdk.positions[0].update(qty=100, can_sell_qty=100, market_val="2100")
    clock.at += timedelta(seconds=1)
    assert call("reconcile", plan["id"]) == 0
    (receipt,) = json.loads(capsys.readouterr().out)["results"]
    assert (receipt["state"], receipt["filled"]) == (
        "filled" if filled_shares == shares else "cancelled", filled_shares,
    )
    return root, live, sdk, clock, call


def host_time(monkeypatch, current):
    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            now = current()
            return now.astimezone(zone) if zone else now

    monkeypatch.setattr(sys.modules["daily_paper"], "datetime", Clock)


def publish_exit_edition(
    home,
    root,
    live,
    now,
    tags,
    host,
    monkeypatch,
    *,
    calendar_sdk=None,
    formal_calendar_required=False,
    cn_calendar=None,
    opening_source=None,
    revision="v03",
    boundary=None,
    conflicts=False,
    unreadable_record=False,
    legacy_origin=False,
    evening_owner=None,
    prepare_only=False,
    **changes,
):
    if boundary is None:
        boundary = delivery_boundaries(home, root, live, host, monkeypatch)
    report_path = root / "reports" / f"{DAY}.html"
    original = report_path.read_bytes()
    day_dir = root / "reports/_evidence" / DAY
    old = day_dir / "v02"
    if not (old / "reader-original.html").exists():
        (old / "reader-original.html").write_bytes(original)
        (old / "reader-original.html").chmod(0o600)
    _, info = versioned_edition(
        root,
        revision=revision,
        body=(old / "reader-original.html").read_bytes(),
    )
    edition = day_dir / revision
    prior = json.loads((old / "reader-projection.json").read_bytes())
    projection = {
        "date": DAY,
        "cutoff": now.isoformat(),
        "long": [],
        "short": [],
        "collection": {
            key: prior["collection"][key] for key in ("targets", "target_evidence")
        },
    }
    if evening_owner is not None:
        from trend_v3.paper_held_window import WINDOW_FILE

        window = private_input(edition, WINDOW_FILE, {
            "schema": "trend-v3-held-window/v1", "report_date": DAY,
            "source_revision": revision, "source_release": RELEASE,
            "launch": evening_owner, "session": test_paper_entry.NATIVE_SESSION,
        })
        projection["collection"]["held_window"] = {
            "sha256": sha256(window.read_bytes()).hexdigest(),
            "source_revision": revision, "source_release": RELEASE,
        }
    if cn_calendar is not None:
        target, proof = cn_calendar
        projection["collection"]["targets"]["CN"] = target
        projection["collection"]["target_evidence"]["CN"] = proof
    if calendar_sdk is not None:
        broker = FutuPaperBroker({"port": 11111}, sdk=calendar_sdk)
        try:
            calendar = acquire_calendar(
                broker, DAY, revision, RELEASE,
                [{"code": changes["code"], "market": changes["market"]}],
                clock=lambda: now - timedelta(seconds=2),
            )
        finally:
            broker.close()
        path = private_input(edition, CALENDAR_FILE, calendar)
        projection["collection"]["held_market_calendar"] = {
            "sha256": sha256(path.read_bytes()).hexdigest(),
            "source_revision": revision, "source_release": RELEASE,
        }
        projection["collection"]["target_evidence"].update(
            verified_calendars(
                calendar, DAY, revision, RELEASE, now, window_start=(
                    datetime.fromtimestamp(
                        evening_owner["created_ms"] / 1000, now.tzinfo,
                    )
                    if evening_owner is not None else None
                ),
            )
        )
    projection["board_date"] = DATA_DAY
    projection["board_version"] = "synthetic-board"
    projection["collection"]["parent_board"] = {
        "state": "verified",
        "complete": True,
        "source": "synthetic board export",
        "data_date": DATA_DAY,
        "version": "synthetic-board",
        "row_count": 2,
        "observed_at": now.isoformat(),
        "groups": [
            {"name": "Verified board group", "strength": 55},
            {"name": "Unrelated class", "strength": 32},
        ],
    }
    if opening_source is not None:
        other_projection = json.loads(
            (opening_source / "reader-projection.json").read_bytes()
        )
        projection.update(
            selection_mode=other_projection["selection_mode"],
            long=other_projection["long"],
        )
        opening_strengths = {
            group["name"]: group["board_strength"]
            for group in other_projection.get("long", [])
        }
        for group in projection["collection"]["parent_board"]["groups"]:
            if group["name"] in opening_strengths:
                group["strength"] = opening_strengths[group["name"]]
    private_input(edition, "reader-projection.json", projection)
    private_input(
        edition,
        "selection-draft.json",
        {
            "report_date": DAY,
            "revision": revision,
            "cutoff": now.isoformat(),
            "source": {"commit": RELEASE},
        },
    )
    at = now - timedelta(seconds=1)
    observed = {
        "code": "US.ABC",
        "market": "US",
        "instrument_id": "exact-US-ABC",
        "instrument_type": "stock",
        "data_date": DATA_DAY,
        "observed_at": at.isoformat(),
        "labels": tags,
        "surface": "official-detail",
    } | changes
    image = edition / "held-exit-abc-fixture.png"
    image.write_bytes(b"synthetic fixed official surface proof")
    image.chmod(0o600)
    observed["frame"] = {
        "path": image.name,
        "sha256": sha256(image.read_bytes()).hexdigest(),
    }
    source = private_input(edition, "held-exit-abc-original.json", observed)
    sources = [source]
    if conflicts:
        sources.append(private_input(
            edition, "held-exit-abc-conflicting.json", observed | {"temperature": "温"}
        ))
    private_input(
        edition,
        "held-exit-observations.json",
        {
            "schema": "trend-v3-held-exit-observations/v1",
            "report_date": DAY,
            "revision": revision,
            "cutoff": now.isoformat(),
            "source_release": RELEASE,
            "records": [
                {
                    "path": source.name,
                    "sha256": sha256(source.read_bytes()).hexdigest(),
                }
                for source in sources
            ] + (
                [{"path": "held-exit-unidentified.json", "sha256": "a" * 64}]
                if unreadable_record else []
            ),
        },
    )
    (edition / "selection-evidence.json").unlink()
    (edition / "report-verification.json").unlink()
    def formal_exit_builder(directory, projection, version, release):
        return paper_exit.freeze_exits(
            root, directory, projection, version, release,
            capture={"revision": version, "source_release": release},
        )

    binding = paper_report.prepare_report_evidence(
        root, DAY, revision, RELEASE,
        exit_builder=formal_exit_builder if formal_calendar_required else None,
    )
    if legacy_origin:
        selection = json.loads((edition / "selection-evidence.json").read_bytes())
        for row in selection["held_exits"]["rows"]:
            row.get("origin", {}).pop("opened_at", None)
        private_input(edition, "selection-evidence.json", selection)
        binding["selection_sha256"] = sha256(
            (edition / "selection-evidence.json").read_bytes()
        ).hexdigest()
    private_input(
        edition,
        "report-verification.json",
        info
        | binding
        | {
            "cutoff": now.isoformat(),
        },
    )
    if opening_source is not None:
        raw = opening_source / "bridge-fixture-native.json"
        copied = edition / raw.name
        copied.write_bytes(raw.read_bytes())
        copied.chmod(0o600)
        original = json.loads((opening_source / "selection-evidence.json").read_bytes())
        bridge = original["daily_bridge"]
        bridge.update(revision=revision, cutoff=now.isoformat(), **{
            "projection_sha256": binding["projection_sha256"],
        })
        for row in bridge["observations"]:
            for proof in (*row["sources"], *row["facts"].values()):
                key = "path" if "path" in proof else "source"
                proof[key] = proof[key].replace("/v02/", f"/{revision}/")
        frozen = json.loads((edition / "selection-evidence.json").read_bytes())
        frozen.update(schema=original["schema"], daily_bridge=bridge)
        test_paper_entry.update_selection(edition, frozen)
    host_time(monkeypatch, lambda: now)
    if prepare_only:
        return None, boundary
    assert (
        host.host_sync_once(home, DAY, NATIVE_LAUNCH, now.timestamp())["uploaded"]
        is True
    )
    state = home / ".config/trend-animals/daily-state"
    assert not list(state.glob(f"{DAY}.paper-handoff*.json"))
    from trend_v3.paper_authority import handoff_identity

    saved = json.loads((edition / "report-verification.json").read_bytes())
    return handoff_identity(DAY, NATIVE_LAUNCH, saved)["token"], boundary


def held_approval_service(home, root, clock):
    from trend_v3 import paper_cli
    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService

    return ApprovalService(
        ApprovalConfig(home=home, data_root=root, release_pin=RELEASE),
        ActionSigner(b"held-exit-simulate" * 3),
        broker_factory=lambda: paper_cli.build_broker(
            home, paper_cli.settings(home), clock=lambda: clock.at,
        ),
        clock=lambda: clock.at,
    )


def approve_current_held_exits(service, report_date=DAY):
    from test_paper_approval import request_for

    inspection = service.inspect_report(report_date)
    return [
        service.decide(**request_for(item, inspection))["item"]
        for item in inspection["items"]
        if item.get("is_exit") and item.get("approve_token")
    ]


def use_calendar_response(sdk, monkeypatch):
    single_day = sdk.request_trading_days

    def calendar(**query):
        if query["start"] == query["end"]:
            return single_day(**query)
        return 0, [{"time": DATA_DAY, "trade_date_type": "WHOLE"}]

    monkeypatch.setattr(sdk, "request_trading_days", calendar)


@pytest.mark.parametrize(("tags", "mode"), [
    (["危险信号"], "unknown"),
    (["危险信号", "右侧结束"], "unknown"),
    (["危险信号"], "settle"),
    (["危险信号"], "premarket"),
])
def test_signed_danger_exit_sells_once_and_recovers_lost_receipt(
    tmp_path, monkeypatch, capsys, delivery_host, tags, mode,
):
    if mode == "settle":
        settle_stock_exit(tmp_path, monkeypatch, capsys, delivery_host, scheduled=True)
        return
    if mode == "premarket":
        scheduled_premarket_exit(tmp_path, monkeypatch, capsys, delivery_host)
        return
    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=sdk,
    )
    clock.at += timedelta(seconds=4)
    use_calendar_response(sdk, monkeypatch)
    token, boundary = publish_exit_edition(
        tmp_path, root, live, clock.at, tags, delivery_host, monkeypatch,
        calendar_sdk=sdk, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH",
    )
    assert boundary.wakes == []
    with pytest.raises(SystemExit, match="2"):
        call("scheduled-danger", "--handoff", token)
    assert len(sdk.writes) == 1
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    (line,) = plan["lines"]
    assert line["quantity"] == 100

    def lose_receipt(**params):
        sdk.writes.append(params)
        raise TimeoutError("synthetic lost acknowledgment")

    monkeypatch.setattr(sdk, "place_order", lose_receipt)
    service = held_approval_service(tmp_path, root, clock)
    [approved] = approve_current_held_exits(service)
    assert approved["state"] == "unknown"
    capsys.readouterr()
    assert call("status") == 0
    (outcome,) = json.loads(capsys.readouterr().out)["held_exits"]
    assert outcome["state"] == "unknown"

    buy, sell = sdk.writes
    assert (sell["code"], sell["trd_side"], sell["order_type"], sell["qty"],
            sell["trd_env"], sell["acc_id"]) == (
        "SH.699998", "SELL", "MARKET", 100, "SIMULATE", 42,
    )
    sdk.history.append(sell | {
        "order_id": "synthetic-danger-exit", "order_status": "FILLED_PART",
        "dealt_qty": 40, "dealt_avg_price": "19",
    })
    sdk.positions[0].update(qty=60, can_sell_qty=0)
    clock.at += timedelta(seconds=1)
    assert service.reconcile_active_orders(DAY)
    capsys.readouterr()
    assert call("status") == 0
    (partial,) = json.loads(capsys.readouterr().out)["held_exits"]
    assert (partial["state"], partial["filled"], partial["remaining"]) == (
        "partial", 40, 60,
    )
    assert sdk.writes == [buy, sell]
    clock.at += timedelta(seconds=1)
    revised, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, tags, delivery_host, monkeypatch,
        calendar_sdk=sdk, code="SH.699998", market="CN", boundary=boundary,
        revision="v04", instrument_id="exact-CN-699998.SH",
    )
    with pytest.raises(SystemExit, match="2"):
        call("scheduled-danger", "--handoff", token)
    assert call("plan", "--handoff", revised) == 0
    revised_plan = json.loads(capsys.readouterr().out)
    assert revised_plan["lines"] == []
    assert approve_current_held_exits(service) == []
    assert call("status") == 0
    previous = json.loads(capsys.readouterr().out)["results"]
    [pending] = [
        row for row in previous
        if row.get("report_version") == "v03" and row["code"] == "SH.699998"
    ]
    assert (pending["filled"], pending["remaining"]) == (40, 60)
    assert sdk.writes == [buy, sell]
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        assert db.execute(
            "SELECT count(*) FROM sqlite_schema WHERE name='danger_authorizations'",
        ).fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM replies").fetchone() == (2,)


def test_scheduled_danger_dispatch_defers_same_revision_expansion(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    from trend_v3 import paper_cli, paper_entry
    from trend_v3.paper_authority import latest_report

    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=sdk,
    )
    clock.at += timedelta(seconds=4)
    use_calendar_response(sdk, monkeypatch)
    handoff, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, ["危险信号"], delivery_host, monkeypatch,
        calendar_sdk=sdk, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH",
    )
    assert call("plan", "--handoff", handoff) == 0
    initial = json.loads(capsys.readouterr().out)
    artifacts = latest_report(root, DAY, RELEASE)
    evidence = root / "reports/_evidence"
    send = paper_entry.PaperEntry.send
    candidates = paper_entry.candidates
    expanded = []

    def new_wave(*args):
        rows, skipped = candidates(*args)
        return rows, [*skipped, {"code": "SH.000001", "reason": "wave_not_ready"}]

    def pause(entry, plan_id, line, token, quantity, deadline, **options):
        assert options["mode"] == "late"
        with paper_entry.transaction(entry.database) as store:
            assert tuple(store.execute(
                "SELECT state FROM attempts WHERE token=?", (token,),
            ).fetchone()) == ("unknown",)
        planner = paper_entry.PaperEntry(entry.database, entry.broker, entry.session)
        with monkeypatch.context() as patch:
            patch.setattr(paper_entry, "candidates", new_wave)
            expanded.append(paper_cli.plan_report(
                planner, artifacts, evidence, clock.at, expand_wave=True,
            ))
        outcome = send(entry, plan_id, line, token, quantity, deadline, **options)
        assert outcome["state"] in {"active", "filled"}, outcome.get("reason")
        with monkeypatch.context() as patch:
            patch.setattr(paper_entry, "candidates", new_wave)
            expanded.append(paper_cli.plan_report(
                planner, artifacts, evidence, clock.at, expand_wave=True,
            ))
        return outcome

    monkeypatch.setattr(paper_entry.PaperEntry, "send", pause)
    service = held_approval_service(tmp_path, root, clock)
    [sale] = approve_current_held_exits(service)
    assert sale["state"] in {"active", "filled"}
    assert [order["trd_side"] for order in sdk.writes] == ["BUY", "SELL"]
    during, after = expanded
    assert during["id"] == initial["id"] and after["id"] != initial["id"]


def next_day_held_launch(home, monkeypatch, capsys):
    sdk = BridgeOpenD()
    root, _, _, _, _ = open_stock(home, monkeypatch, capsys, cn_sdk=sdk)
    today, yesterday = "2026-11-25", DAY
    session = "10000000-0000-4000-8000-000000000001"
    launch = "6" * 32
    for module in (sys.modules[__name__], test_paper_entry):
        monkeypatch.setattr(module, "DAY", today)
        monkeypatch.setattr(module, "DATA_DAY", yesterday)
        monkeypatch.setattr(module, "NATIVE_LAUNCH", launch)
    monkeypatch.setattr(test_paper_entry, "NATIVE_SESSION", session)
    scratch = home / "next-launch-fixture"
    source, live, *_ = frozen_bridge(scratch, [("699998.SH", "CN", "unknown")])
    copytree(source / "reports/_evidence" / today, root / "reports/_evidence" / today)
    (root / "reports" / f"{today}.html").write_bytes(
        (source / "reports" / f"{today}.html").read_bytes()
    )
    (root / "reports" / f"{today}.html").chmod(0o600)
    relative_state = ".config/trend-animals/daily-state"
    for name in (f"{today}.upload.json", f"{today}.launch.json"):
        body = json.loads(
            (scratch / relative_state / name).read_text().replace(
                str(scratch), str(home)
            )
        )
        private_input(home / relative_state, name, body)
    transcripts = home / ".codex/sessions"
    (transcripts / "prior").mkdir()
    (prior,) = transcripts.glob("*.jsonl")
    prior.rename(transcripts / "prior" / prior.name)
    (new_transcript,) = (scratch / ".codex/sessions").glob("*.jsonl")
    current = transcripts / new_transcript.name
    current.write_text(new_transcript.read_text().replace(str(source), str(root)))
    current.chmod(0o600)
    live["cwd"] = live["foreground"]["cwd"] = str(root)
    live["argv"] = [arg.replace(str(source), str(root)) for arg in live["argv"]]
    return root, live, sdk


def scheduled_premarket_exit(home, monkeypatch, capsys, delivery_host, *, flat=False):
    from test_paper_approval import request_for, seed_scheduled_preopen

    from trend_v3 import paper_cli

    root, live, sdk = next_day_held_launch(home, monkeypatch, capsys)
    today, yesterday = DAY, DATA_DAY
    session, launch = test_paper_entry.NATIVE_SESSION, NATIVE_LAUNCH
    preopen = datetime.fromisoformat(f"{today}T08:30:00+08:00")
    opening = preopen.replace(hour=9, minute=30)
    sdk.snapshot_time = f"{yesterday} 15:00:00"
    sdk.positions[0]["can_sell_qty"] = 0
    use_calendar_response(sdk, monkeypatch)
    assert test_paper_entry.run_daily_plan(
        home, sdk, preopen, live, monkeypatch, command=("status",),
    ) == 0
    capsys.readouterr()
    clock = SimpleNamespace(at=preopen)
    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)

    def invoke(*command):
        return exercise_paper_fixture(
            ["--session", session, "--report-date", today, *command],
        )

    def wait(seconds):
        assert [row["trd_side"] for row in sdk.writes] == ["BUY"]
        clock.at += timedelta(seconds=seconds)
        if clock.at == opening:
            uploaded = delivery_host.host_sync_once(
                home, today, launch, clock.at.timestamp()
            )
            assert uploaded["uploaded"]
            sdk.positions[0]["can_sell_qty"] = 100
            sdk.snapshot_time = f"{today} 09:30:00"

    monkeypatch.setattr(paper_cli, "sleep_open", wait)
    token, _ = publish_exit_edition(
        home, root, live, clock.at, [] if flat else ["危险信号"],
        delivery_host, monkeypatch,
        calendar_sdk=sdk, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH",
        **({"temperature": "平"} if flat else {}),
    )
    assert invoke("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    (line,) = plan["lines"]
    assert line["quantity"] == 100 and line["sellable"] is None
    if flat:
        assert line["signal"] == "当期个股温度为平"
    service = held_approval_service(home, root, clock)
    inspection = service.inspect_report(today)
    [item] = inspection["items"]
    queued = seed_scheduled_preopen(service, request_for(item, inspection))["item"]
    assert queued["state"] == "queued_preopen" and len(sdk.writes) == 1
    wait((opening - clock.at).total_seconds())
    assert clock.at == opening
    [outcome] = service.dispatch_due_openings(today)
    assert outcome["state"] in {"active", "filled"}
    assert [(row["trd_side"], row["qty"]) for row in sdk.writes] == [
        ("BUY", 100), ("SELL", 100),
    ]


def prepare_evening_held_exit(home, monkeypatch, capsys, delivery_host, proof):
    from trend_v3.paper_authority import scheduled_launch

    root, live, sdk = next_day_held_launch(home, monkeypatch, capsys)
    state = home / ".config/trend-animals/daily-state"
    launch_path = state / f"{DAY}.launch.json"
    created = datetime.fromisoformat(f"{DATA_DAY}T16:00:00+08:00")
    launched = json.loads(launch_path.read_bytes())
    launched["created_ms"] = live["created_ms"] = int(created.timestamp() * 1000)
    private_input(state, launch_path.name, launched)
    owner = scheduled_launch(home, root, DAY)
    use_calendar_response(sdk, monkeypatch)
    cutoff = datetime.fromisoformat(f"{DATA_DAY}T23:54:00+08:00")
    _, boundary = publish_exit_edition(
        home, root, live, cutoff, ["危险信号"], delivery_host, monkeypatch,
        calendar_sdk=sdk, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH", evening_owner=owner, prepare_only=True,
        updated_at=f"{DATA_DAY}T15:00:00+08:00",
        **({"observed_at": f"{DATA_DAY}T15:59:00+08:00"} if proof == "pending" else {}),
    )
    return root, live, sdk, boundary


@pytest.mark.parametrize(("proof", "outcome"), [
    ("due", "displayed"), ("due", "unknown"), ("pending", None), ("corrupt", None),
])
def test_evening_report_with_only_held_exit_gets_midnight_execution_handoff(
    tmp_path, monkeypatch, capsys, delivery_host, proof, outcome,
):
    from trend_v3.paper_authority import latest_report
    from trend_v3.paper_exit import retained_exits

    home = tmp_path.resolve()
    root, live, sdk, boundary = prepare_evening_held_exit(
        home, monkeypatch, capsys, delivery_host, proof,
    )
    state = home / ".config/trend-animals/daily-state"
    directory = root / "reports/_evidence" / DAY / "v03"
    if proof == "corrupt":
        source = directory / "held-exit-abc-original.json"
        source.write_bytes(source.read_bytes() + b" ")
    report, selection, info = latest_report(root, DAY, RELEASE)
    assert report["long"] == report["short"] == []
    exits = retained_exits(report, selection, info, directory)
    assert [row["state"] for row in exits] == ["due" if proof == "due" else "pending"]
    writes, quotes = list(sdk.writes), list(sdk.quote_calls)
    before = datetime.fromisoformat(f"{DATA_DAY}T23:55:00+08:00")
    after = datetime.fromisoformat(f"{DAY}T00:05:00+08:00")
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, before.timestamp())
    second = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, after.timestamp())
    assert first["uploaded"] and second["uploaded"]
    assert second["revision"] == first["revision"] == "v03"
    assert sdk.writes == writes and sdk.quote_calls == quotes
    assert not boundary.wakes and not list(state.glob(f"{DAY}.paper-handoff*.json"))
    if outcome is not None:
        clock = SimpleNamespace(at=after)
        # Seed the same fake broker configuration as the historical opening.
        assert test_paper_entry.run_daily_plan(
            home, sdk, after, live, monkeypatch,
            command=("--report-date", DAY, "status"),
        ) == 0
        capsys.readouterr()
        service = held_approval_service(home, root, clock)
        [exit_item] = service.inspect_report(DAY)["items"]
        assert exit_item["is_exit"] and exit_item["approve_token"]
        assert not sdk.writes[len(writes):]


@pytest.mark.parametrize("action", ["approve", "deny"])
def test_evening_exit_only_card_submits_or_denies_immediately(
    tmp_path, monkeypatch, capsys, delivery_host, action,
):
    from dataclasses import replace

    from test_feishu_ws import ack_toast, action_frame
    from test_interactive_notify import CardHTTP, decision_buttons, make_notifier
    from test_paper_approval import request_for

    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.paper_approval import ApprovalStaleError
    from trend_v3.paper_authority import scheduled_launch

    root, live, sdk, _ = prepare_evening_held_exit(
        tmp_path, monkeypatch, capsys, delivery_host, "due",
    )
    clock = SimpleNamespace(at=datetime.fromisoformat(f"{DATA_DAY}T23:55:00+08:00"))
    sdk.snapshot_time = f"{DATA_DAY} 15:00:00"
    assert test_paper_entry.run_daily_plan(
        tmp_path, sdk, clock.at, live, monkeypatch,
        command=("--report-date", DAY, "status"),
    ) == 0
    capsys.readouterr()
    owner = scheduled_launch(tmp_path, root, DAY)
    private_input(
        root / "reports/_evidence" / DAY,
        f"visual-evidence-pool-{owner['launch']}.json",
        {"board_observations": []},
    )
    service = held_approval_service(tmp_path, root, clock)
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)

    view = service.inspect_report(DAY)
    assert view["wave_ready"] and not view["openings_ready"]
    [item] = view["items"]
    assert item["is_exit"] and item["state"] == "actionable"
    assert notifier.notify_if_needed(view, now=clock.at) == "om_1"
    original_card = json.loads(http.messages[0]["content"])
    assert len(decision_buttons(original_card)) == 2
    assert "在仓 100" in json.dumps(original_card, ensure_ascii=False)
    request = request_for(item, view, action)
    acknowledgements = []
    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(request), acknowledgements.append)
        assert ack_toast(acknowledgements[-1])["type"] == "info"
        assert handler.wait_idle(timeout=5)
    if action == "approve":
        [receipt] = service.order_receipts(DAY, item_id=item["item_id"])
        assert receipt["state"] in {"active", "filled"}
        plan, _ = service._current(DAY)
        [line] = plan["lines"]
        assert "position_quantity" not in line
        [submitted] = service.card_plan_items(DAY, view["plan_id"], now=clock.at)
        assert submitted["state"] == receipt["state"]
        assert notifier.sync_latest_card(
            view | {"items": [submitted]}, message_id="om_1", now=clock.at,
        )
        message_id, card = http.patches[-1]
        assert message_id == "om_1"
        assert "在仓 100" in json.dumps(card, ensure_ascii=False)
        with pytest.raises(ApprovalStaleError):
            service.decide(**request)
    else:
        [current] = service.inspect_report(DAY)["items"]
        assert current["state"] == "denied"
        assert service.decide(**request)["idempotent"]
    assert [(order["trd_side"], order["qty"]) for order in sdk.writes] == (
        [("BUY", 100), ("SELL", 100)] if action == "approve" else [("BUY", 100)]
    )


@pytest.mark.parametrize("tag", ["危险信号", "右侧结束", None])
def test_scheduled_danger_exit_never_approves_mixed_openings(
    tmp_path, monkeypatch, capsys, delivery_host, tag,
):
    _, _, _, opening, _ = frozen_bridge(
        tmp_path / "unrelated-capture", [("698887.SH", "CN", "qualified")],
    )
    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    use_calendar_response(sdk, monkeypatch)
    clock.at += timedelta(seconds=4)
    token, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, [tag] if tag is not None else [],
        delivery_host, monkeypatch,
        calendar_sdk=sdk, opening_source=opening, code="SH.699998",
        market="CN", instrument_id="exact-CN-699998.SH",
        **({"temperature": "平"} if tag is None else {}),
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    assert {row["code"]: row.get("action") for row in plan["lines"]} == {
        "SH.698887": None, "SH.699998": "exit-long",
    }
    place_order = sdk.place_order

    def place(**params):
        status, rows = place_order(**params)
        rows[0]["order_id"] = f"synthetic-mixed-{len(sdk.writes)}"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", place)
    approve_current_held_exits(held_approval_service(tmp_path, root, clock))
    capsys.readouterr()
    assert [(row["code"], row["trd_side"]) for row in sdk.writes] == [
        ("SH.699998", "BUY"),
        ("SH.699998", "SELL"),
    ]
    service = held_approval_service(tmp_path, root, clock)
    assert service.dispatch_due_openings(DAY) == []
    assert len(sdk.writes) == 2
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    from test_paper_approval import request_for

    inspection = service.inspect_report(DAY)
    [opening] = [item for item in inspection["items"] if not item.get("is_exit")]
    assert service.decide(**request_for(opening, inspection))["status"] == "ok"
    assert (sdk.writes[-1]["code"], sdk.writes[-1]["trd_side"]) == ("SH.698887", "BUY")


@pytest.mark.parametrize("case", [
    "wrong-session", "wrong-tab", "new-release", "calendar-tamper",
    "future-observation",
    "pending-sell", "insufficient", "wrong-account", "changed-rule", "stale-receipt",
    "old-token", "reader",
])
def test_scheduled_danger_exit_requires_current_original_handoff(
    tmp_path, monkeypatch, capsys, delivery_host, case,
):
    from trend_v3 import paper_cli

    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    use_calendar_response(sdk, monkeypatch)
    clock.at += timedelta(seconds=4)
    token, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, ["危险信号"], delivery_host, monkeypatch,
        calendar_sdk=sdk, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH",
        **({"observed_at": (clock.at + timedelta(minutes=1)).isoformat()}
           if case == "future-observation" else {}),
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    assert bool(plan["lines"]) == (case != "future-observation")
    if case == "wrong-session":
        with pytest.raises(SystemExit, match="2"):
            paper_cli.main([
                "--session", "11111111-1111-1111-1111-111111111111",
                "--report-date", DAY, "scheduled-danger", "--handoff", token,
            ])
    elif case == "reader":
        assert call("status") == 0
        capsys.readouterr()
        assert paper_cli.main(
            ["rehearse", str(root), DAY, "v03", "--release", RELEASE]
        ) == 0
    else:
        if case == "wrong-tab":
            live["labels"]["herdr.tab"] = "unrelated-tab"
        elif case == "new-release":
            release_file = tmp_path / ".config/trend-animals/daily_release.py"
            release_file.write_text(f"PIN = {'a' * 40!r}\n")
            release_file.chmod(0o600)
        elif case == "calendar-tamper":
            artifact = root / "reports/_evidence" / DAY / "v03" / CALENDAR_FILE
            artifact.write_bytes(artifact.read_bytes() + b" ")
        elif case == "pending-sell":
            monkeypatch.setattr(sdk, "order_list_query", lambda **_: (0, [{
                "code": "SH.699998", "trd_side": "SELL", "order_status": "SUBMITTED",
            }]))
        elif case == "insufficient":
            sdk.positions[0]["can_sell_qty"] = 99
        elif case == "wrong-account":
            sdk.positions[0]["acc_id"] = 123
        elif case == "changed-rule":
            releases = tmp_path / ".config/trend-animals/skill-releases"
            rule = releases / RELEASE / "纪律.md"
            rule.write_text("# 趋势交易纪律 v9.9（合成）\n")
        elif case == "stale-receipt":
            clock.at += timedelta(minutes=6)
        elif case == "old-token":
            token = "0" * 64
        if case in {"wrong-tab", "new-release", "calendar-tamper",
                    "stale-receipt", "old-token", "changed-rule"}:
            with pytest.raises(SystemExit, match="2"):
                call("scheduled-danger", "--handoff", token)
        else:
            with pytest.raises(SystemExit, match="2"):
                call("scheduled-danger", "--handoff", token)
            if case in {"pending-sell", "insufficient", "wrong-account"}:
                service = held_approval_service(tmp_path, root, clock)
                approve_current_held_exits(service)
            elif case == "future-observation":
                assert plan["lines"] == []
    assert [order["trd_side"] for order in sdk.writes] == ["BUY"]


@pytest.mark.parametrize(
    "tags", [["危险信号"], ["右侧结束"], ["危险信号", "右侧结束"], None],
)
def test_published_long_exit_through_original_tab(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
    tags,
):
    root, live, sdk, clock, call = open_stock(tmp_path, monkeypatch, capsys)
    clock.at += timedelta(seconds=4)
    token, boundary = publish_exit_edition(
        tmp_path,
        root,
        live,
        clock.at,
        tags or [],
        delivery_host,
        monkeypatch,
        **({"temperature": "平"} if tags is None else {}),
    )
    assert "待平多" in next(boundary.cloud.glob("*.html")).read_text()
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    (line,) = plan["lines"]
    assert (line["code"], line["action"], line["quantity"]) == (
        "US.ABC",
        "exit-long",
        100,
    )
    expected_labels = tags if tags is not None else ["当期个股温度为平"]
    assert all(tag in plan["display"] for tag in expected_labels)
    assert "平多" in plan["display"] and "开空" not in plan["display"]
    assert call("status") == 0
    capsys.readouterr()
    assert call("cycle", plan["id"]) == 2
    assert len(sdk.writes) == 1
    capsys.readouterr()
    place_order = sdk.place_order

    def place(**params):
        status, rows = place_order(**params)
        rows[0]["order_id"] = "synthetic-us-sell"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", place)
    from test_paper_approval import request_for

    service = held_approval_service(tmp_path, root, clock)
    inspection = service.inspect_report(DAY)
    [exit_item] = [row for row in inspection["items"] if row.get("is_exit")]
    request = request_for(exit_item, inspection)
    start = Barrier(2, timeout=5)

    def process():
        start.wait()
        return service.decide(**request)["idempotent"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(process) for _ in range(2)]
        assert sorted(task.result(timeout=10) for task in futures) == [False, True]
    buy, sell = sdk.writes
    assert (buy["trd_side"], sell["trd_side"], sell["order_type"], sell["qty"]) == (
        "BUY",
        "SELL",
        "MARKET",
        100,
    )
    assert sell["trd_env"] == "SIMULATE" and sell["code"] == "US.ABC"
    assert call("approve", plan["id"]) == 2
    assert sdk.writes == [buy, sell]


def test_concurrent_scheduled_exit_refresh_finishes_during_reconcile_commit(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    """An authenticated reader must finish while reconciliation awaits its snapshot."""
    root, live, sdk, clock, call = open_stock(tmp_path, monkeypatch, capsys)
    clock.at += timedelta(seconds=4)
    token, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, ["危险信号"], delivery_host, monkeypatch,
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)

    def lose_receipt(**params):
        sdk.writes.append(params)
        raise TimeoutError("synthetic lost acknowledgment")

    monkeypatch.setattr(sdk, "place_order", lose_receipt)
    service = held_approval_service(tmp_path, root, clock)
    [original] = approve_current_held_exits(service)
    assert original["state"] == "unknown"
    sale = sdk.writes[-1]
    sdk.history.append(sale | {
        "order_id": "delayed-sell", "order_status": "FILLED_PART",
        "dealt_qty": 40, "dealt_avg_price": "19",
    })
    sdk.positions[0].update(qty=60, can_sell_qty=0)
    directory = root / "reports/_evidence" / DAY / "v03"
    info = json.loads((directory / "report-verification.json").read_bytes())
    expected = paper_report.verified_display(root, info)
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    writer_ready, reader_snapshot, commit_started = Event(), Event(), Event()
    identities, errors, snapshot_states = {}, [], []
    connect = sqlite3.connect

    def observe_pending_commit():
        assert commit_started.wait(5), "independent commit-start watchdog"
        deadline, yield_poll = monotonic() + 5, Event()
        while monotonic() < deadline:
            # A genuine read-only SQLite read must encounter the pending writer.
            # The unwrapped factory keeps expected probe errors out of the
            # production-connection error log and preserves all normal options.
            with closing(connect(f"{database.as_uri()}?mode=ro", uri=True,
                                 timeout=0)) as probe:
                try:
                    probe.execute("SELECT sql FROM sqlite_schema").fetchall()
                except sqlite3.OperationalError as error:
                    if error.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                        return
                    raise
            # Bounded polling yields between successful reads; only actual
            # SQLITE_BUSY establishes ordering, never elapsed time alone.
            yield_poll.wait(0.005)
        pytest.fail("independent pending-commit watchdog: no actual SQLITE_BUSY")

    class ObservedConnection(sqlite3.Connection):
        reconcile = False

        def execute(self, sql, *args, **kwargs):
            try:
                result = super().execute(sql, *args, **kwargs)
            except sqlite3.Error as error:
                errors.append((get_ident(), sql, str(error)))
                raise
            if (get_ident() == identities.get("writer")
                and "UPDATE attempts SET state=" in sql):
                self.reconcile = True
            if (get_ident() == identities.get("reader")
                and "SELECT body FROM plans JOIN current_plan" in sql
                and not reader_snapshot.is_set()):
                # This SELECT has acquired the real read lock. Release the
                # writer, then continue only after its real commit is pending.
                snapshot_states.append(self.in_transaction)
                reader_snapshot.set()
                observe_pending_commit()
                snapshot_states.append(self.in_transaction)
            return result

        def commit(self):
            if self.reconcile and not writer_ready.is_set():
                writer_ready.set()
                assert reader_snapshot.wait(5), "independent read-snapshot watchdog"
                commit_started.set()
            try:
                return super().commit()
            except sqlite3.Error as error:
                errors.append((get_ident(), "COMMIT", str(error)))
                raise

    def observed_connect(path, *args, **kwargs):
        if str(path).split("?", 1)[0] in {str(database), database.as_uri()}:
            kwargs["factory"] = ObservedConnection
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", observed_connect)

    command = ("reconcile", plan["id"])

    def writer():
        identities["writer"] = get_ident()
        return call(*command)

    def reader():
        identities["reader"] = get_ident()
        return paper_report.verified_display(root, info)

    with ThreadPoolExecutor(max_workers=3) as pool:
        first = pool.submit(writer)
        try:
            assert writer_ready.wait(5), "reconciliation never reached commit"
            # Both receipt readers identify the original attempt while the
            # verified HTML reader holds its independent SQLite snapshot.
            duplicate = pool.submit(call, *command)
            display = pool.submit(reader)
            # The outer watchdog covers both setup events, probe observation
            # and SQLite's own waits. Actual busy errors establish RED below.
            assert display.result(timeout=20) == expected
            assert first.result(timeout=20) == duplicate.result(timeout=20) == 0
        finally:
            reader_snapshot.set()
    assert snapshot_states == [True, True]
    assert not errors, errors
    documents = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(documents) == 2
    assert all(document["plan"] == plan["id"] for document in documents)
    assert all(
        [(row["filled"], row["remaining"]) for row in document["results"]] == [(40, 60)]
        for document in documents
    )
    assert call("status") == 0
    [partial] = json.loads(capsys.readouterr().out)["held_exits"]
    assert (partial["state"], partial["filled"], partial["remaining"]) == (
        "partial", 40, 60,
    )
    buy, sell = sdk.writes
    assert (buy["trd_side"], sell["trd_side"], sell["order_type"], sell["qty"],
            sell["trd_env"], sell["code"], sell["acc_id"]) == (
        "BUY", "SELL", "MARKET", 100, "SIMULATE", "US.ABC", 42,
    )


@pytest.mark.parametrize("arrival", ["threads", "processes"])
@pytest.mark.parametrize("case", [
    "acknowledged", "unknown", "wrong-tab", "stale", "cleanup-error",
])
def test_duplicate_scheduled_exit_requests_are_serialized(
    tmp_path, monkeypatch, capsys, delivery_host, request, arrival, case,
):
    """Signed decisions overlap while broker lifetimes remain serialized."""

    root, live, sdk, clock, call = open_stock(tmp_path, monkeypatch, capsys)
    clock.at += timedelta(seconds=4)
    publish_exit_edition(
        tmp_path, root, live, clock.at, ["危险信号"], delivery_host, monkeypatch,
    )
    from test_paper_approval import request_for

    from trend_v3 import paper_approval
    from trend_v3.paper_approval import ApprovalService

    service = held_approval_service(tmp_path, root, clock)
    initial = service.inspect_report(DAY)
    [stock] = initial["items"]
    action = request_for(stock, initial)
    assert stock["is_exit"]
    context = multiprocessing.get_context("fork")
    waiters = context.Event()
    entered, allow_order, closing_broker, allow_close = (
        context.Event(), context.Event(), context.Event(), context.Event(),
    )
    pool = None
    results, orders = context.Queue(), context.Queue()
    request.addfinalizer(results.close)
    request.addfinalizer(orders.close)
    real_flock, live, place = fcntl.flock, service.broker_factory, sdk.place_order
    opens = context.Value("i", 0)
    placements = context.Value("i", 0)

    def observed_flock(fd, operation):
        try:
            return real_flock(fd, operation | fcntl.LOCK_NB)
        except BlockingIOError:
            waiters.set()
            if operation & fcntl.LOCK_NB:
                raise
            return real_flock(fd, operation)

    def broker():
        with opens.get_lock():
            opens.value += 1
            assert opens.value == 1
        entered.set()
        assert allow_order.wait(5)
        instance = live()
        close = instance.close

        def finish():
            close()
            closing_broker.set()
            assert allow_close.wait(5)
            if case == "cleanup-error":
                raise RuntimeError("synthetic cleanup error")

        instance.close = finish
        return instance

    def sell(**params):
        with placements.get_lock():
            placements.value += 1
        orders.put(params)
        status, rows = place(**params)
        rows[0]["order_id"] = "synthetic-serialized-sell"
        if case == "unknown":
            raise TimeoutError("synthetic lost acknowledgment")
        return status, rows

    monkeypatch.setattr(fcntl, "flock", observed_flock)
    monkeypatch.setattr(sdk, "place_order", sell)
    started = [context.Event(), context.Event()]
    go = [context.Event(), context.Event()]

    def invoke(index):
        worker = ApprovalService(
            service.config, service.signer, broker_factory=broker, clock=service.clock,
        )
        started[index].set()
        try:
            assert go[index].wait(5)
            value = action
            if index and case == "wrong-tab":
                value = action | {"signature": "invalid-fixture-signature"}
            if index and case == "stale":
                at = datetime.fromisoformat(action["expires_at"])
                result = worker.decide(**value, now=at)
            else:
                result = worker.decide(**value)
            results.put((index, result["idempotent"], None))
        except (paper_approval.ApprovalAuthError, RuntimeError) as error:
            results.put((index, None, type(error).__name__))

    if arrival == "threads":
        pool = ThreadPoolExecutor(max_workers=2)
        jobs = [pool.submit(invoke, index) for index in range(2)]
    else:
        jobs = [context.Process(target=invoke, args=(index,)) for index in range(2)]
        for job in jobs:
            job.start()
    try:
        assert all(signal.wait(5) for signal in started)
        go[0].set()
        assert entered.wait(5)
        go[1].set()
        if case not in {"wrong-tab", "stale"}:
            assert waiters.wait(5)
        allow_order.set()
        assert closing_broker.wait(5)
        assert opens.value == 1
    finally:
        allow_order.set()
        allow_close.set()
        for signal in go:
            signal.set()
        if pool is None:
            for job in jobs:
                job.join(timeout=10)
                assert job.exitcode == 0
        else:
            try:
                for job in jobs:
                    job.result(timeout=10)
            finally:
                pool.shutdown()
    result = {index: (replayed, error) for index, replayed, error in
              (results.get(timeout=5) for _ in jobs)}
    assert result[0] == (
        (None, "RuntimeError") if case == "cleanup-error" else (False, None)
    )
    assert result[1] == (
        (None, "ApprovalAuthError") if case in {"wrong-tab", "stale"} else (True, None)
    )
    assert opens.value == 1
    assert placements.value == 1
    sale = orders.get(timeout=5)
    assert (sale["code"], sale["trd_side"], sale["order_type"], sale["qty"],
            sale["trd_env"], sale["acc_id"]) == (
        "US.ABC", "SELL", "MARKET", 100, "SIMULATE", 42,
    )
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        [receipt] = db.execute(
            "SELECT state, quantity FROM attempts WHERE plan=?", (initial["plan_id"],),
        ).fetchall()
    assert receipt == ("unknown" if case == "unknown" else "active", "100")

    restarted = held_approval_service(tmp_path, root, clock)
    repeated = restarted.decide(**action)
    assert repeated["idempotent"] is True and placements.value == 1
    assert repeated["item"]["state"] == receipt[0]
    if case == "unknown":
        assert restarted.reconcile_active_orders(DAY) is False
        assert restarted.decide(**action)["item"]["state"] == "unknown"
        assert placements.value == 1
        return

    sdk.history.append(sale | {
        "order_id": "synthetic-serialized-sell", "order_status": "FILLED_ALL",
        "dealt_qty": 100, "dealt_avg_price": "19",
    })
    sdk.positions = []
    clock.at += timedelta(seconds=1)
    assert restarted.reconcile_active_orders(DAY) is True
    status = paper_cli.read_cli_status(DAY)
    [held] = status["held_exits"]
    assert (held["state"], held["remaining"]) == ("filled", 0)
    assert status["holdings"]["verified_flat"] is True
    assert restarted.decide(**action)["item"]["state"] == "filled"
    assert placements.value == 1


def test_independent_scheduled_exit_handoff_does_not_wait_for_prior(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    """A revised card may act while the superseded request cannot write."""
    from test_paper_approval import request_for

    from trend_v3.paper_approval import ApprovalStaleError

    root, live, sdk, clock, call = open_stock(tmp_path, monkeypatch, capsys)
    clock.at += timedelta(seconds=4)
    token, boundary = publish_exit_edition(
        tmp_path, root, live, clock.at, ["危险信号"], delivery_host, monkeypatch,
    )
    service = held_approval_service(tmp_path, root, clock)
    original = service.inspect_report(DAY)
    [exit_item] = original["items"]
    obsolete = request_for(exit_item, original)
    waiting, release = Event(), Event()
    place = sdk.place_order

    def sale(**params):
        status, rows = place(**params)
        rows[0]["order_id"] = "synthetic-independent-sell"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", sale)

    def submit_old():
        waiting.set()
        assert release.wait(5)
        with pytest.raises(ApprovalStaleError):
            service.decide(**obsolete)

    with ThreadPoolExecutor(max_workers=1) as pool:
        prior = pool.submit(submit_old)
        try:
            assert waiting.wait(5)
            revised, _ = publish_exit_edition(
                tmp_path, root, live, clock.at, ["右侧结束"],
                delivery_host, monkeypatch, revision="v04", boundary=boundary,
            )
            assert revised != token
            latest = service.inspect_report(DAY)
            assert latest["plan_id"] != original["plan_id"]
            [new_exit] = latest["items"]
            assert service.decide(**request_for(new_exit, latest))["status"] == "ok"
            assert not release.is_set() and len(sdk.writes) == 2
        finally:
            release.set()
        prior.result(timeout=5)
    buy, sell = sdk.writes
    assert (buy["trd_side"], sell["trd_side"], sell["qty"], sell["trd_env"]) == (
        "BUY", "SELL", 100, "SIMULATE",
    )


@pytest.mark.parametrize("case", [
    "symlink", "hardlink", "public-lock", "public-directory", "alias", "timeout",
])
def test_scheduled_exit_guard_rejects_unsafe_or_busy_state(
    tmp_path, monkeypatch, capsys, delivery_host, case,
):
    from test_paper_approval import request_for

    from trend_v3 import paper_approval, paper_cli

    root, live, sdk, clock, call = open_stock(tmp_path, monkeypatch, capsys)
    clock.at += timedelta(seconds=4)
    token, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, ["危险信号"], delivery_host, monkeypatch,
    )
    assert call("plan", "--handoff", token) == 0
    capsys.readouterr()
    place_order = sdk.place_order

    def place(**params):
        status, rows = place_order(**params)
        rows[0]["order_id"] = "synthetic-guard-sell"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", place)
    service = held_approval_service(tmp_path, root, clock)
    inspection = service.inspect_report(DAY)
    [item] = [row for row in inspection["items"] if row.get("is_exit")]
    action = request_for(item, inspection)
    state = root / "reports/_evidence/.paper-entry"
    lock = state / f"interactive-decide-{DAY}.lock"
    assert lock.stat().st_mode & 0o777 == 0o600
    writes = list(sdk.writes)
    broker, calls = paper_cli.FutuPaperBroker, []

    def observed_broker(*args, **kwargs):
        calls.append(True)
        return broker(*args, **kwargs)

    monkeypatch.setattr(paper_cli, "FutuPaperBroker", observed_broker)
    outside = tmp_path / "unrelated-private-file"
    outside.write_text("preserve unrelated bytes")
    outside.chmod(0o600)
    held = None
    if case == "symlink":
        lock.unlink()
        lock.symlink_to(outside)
    elif case == "hardlink":
        outside.unlink()
        outside.hardlink_to(lock)
    elif case == "public-lock":
        lock.chmod(0o644)
    elif case == "public-directory":
        state.chmod(0o755)
    elif case == "alias":
        target = state.with_name("isolated-original-state")
        state.rename(target)
        state.symlink_to(target, target_is_directory=True)
    else:
        held = lock.open("r+")
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        with monkeypatch.context() as busy:
            errors = (PermissionError, OSError, ValueError)
            if case == "timeout":
                elapsed = iter([0, 31])
                busy.setattr(paper_approval, "monotonic", lambda: next(elapsed))
                errors = (TimeoutError,)
            with pytest.raises(errors):
                service.decide(**action)
        assert not calls and sdk.writes == writes
        if case == "symlink":
            assert outside.read_text() == "preserve unrelated bytes"
    finally:
        if held is not None:
            held.close()
    if case == "timeout":
        # A bounded wait does not steal execution or make future recovery busy.
        assert service.decide(**action)["status"] == "ok"
        assert calls and len(sdk.writes) == len(writes) + 1


@pytest.mark.parametrize(
    "case",
    [
        "stale",
        "future",
        "wrong-code",
        "wrong-market",
        "wrong-id",
        "wrong-account",
        "wrong-environment",
        "pending-sell",
        "unknown-sellable",
        "missing-origin",
        "other-tab",
        "wrong-approval",
        "insufficient-inventory",
        "changed-rule",
        "unresolved",
        "closed",
        "halted",
    ],
)
def test_unverified_exit_skips_broker(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
    case,
):
    root, live, sdk, clock, call = open_stock(tmp_path, monkeypatch, capsys)
    clock.at += timedelta(seconds=4)
    observation = {
        "stale": {"data_date": "2026-11-20"},
        "future": {"observed_at": (clock.at + timedelta(seconds=1)).isoformat()},
        "wrong-code": {"code": "US.XYZ"},
        "wrong-market": {"market": "HK"},
        "wrong-id": {"instrument_id": "other-synthetic-identifier"},
    }.get(case, {})
    if case == "missing-origin":
        (
            tmp_path / ".config/trend-animals/skill-releases" / RELEASE / "纪律.md"
        ).unlink()
    token, _ = publish_exit_edition(
        tmp_path,
        root,
        live,
        clock.at,
        ["右侧结束"],
        delivery_host,
        monkeypatch,
        **observation,
    )
    if case == "unknown-sellable":
        sdk.positions[0].pop("can_sell_qty")
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    if case in {
        "stale",
        "future",
        "wrong-code",
        "wrong-market",
        "wrong-id",
        "missing-origin",
        "unknown-sellable",
    }:
        assert plan["lines"] == []
        assert plan["execution"] == "evidence_incomplete"
        assert plan["held_exits"][0]["state"] == "pending"
        assert "退出待核" in plan["display"]
        assert call("status") == 0
        snapshot = json.loads(capsys.readouterr().out)
        assert snapshot["held_exits"][0]["state"] == "pending"
    else:
        (line,) = plan["lines"]
        clock.at += timedelta(seconds=1)
        tab_record(
            tmp_path, "assistant", plan["display"], clock.at, phase="final_answer"
        )
        if case == "wrong-account":
            sdk.positions[0]["acc_id"] = 43
        elif case == "wrong-environment":
            sdk.positions[0]["trd_env"] = "REAL"
        elif case == "insufficient-inventory":
            sdk.positions[0]["can_sell_qty"] = 80
        elif case == "changed-rule":
            path = (
                tmp_path / ".config/trend-animals/skill-releases" / RELEASE / "纪律.md"
            )
            path.write_text("# 趋势交易纪律 v99.1（合成）\n")
        elif case in {"pending-sell", "unresolved"}:
            monkeypatch.setattr(
                sdk,
                "order_list_query",
                lambda **params: sdk.query(
                    "orders",
                    params,
                    [
                        {
                            "code": "US.ABC",
                            "order_id": "synthetic-unrelated",
                            "qty": 100,
                            "dealt_qty": 0,
                            "trd_side": "SELL",
                            "order_status": "SUBMITTED"
                            if case == "pending-sell"
                            else "UNKNOWN",
                        }
                    ],
                ),
            )
        elif case == "closed":
            monkeypatch.setattr(
                sdk,
                "get_market_state",
                lambda *, code_list: (
                    0,
                    [{"code": code_list[0], "market_state": "CLOSED"}],
                ),
            )
        elif case == "halted":
            sdk.snapshot_suspension = True

        clock.at += timedelta(seconds=1)
        tab_record(
            tmp_path,
            "user",
            f"模拟批准 {plan['id']} "
            + ("unknown-item" if case == "wrong-approval" else line["item"]),
            clock.at,
            recipient="other-tab" if case == "other-tab" else None,
        )
        result = call("approve", plan["id"])
        assert result == (
            2 if case in {"other-tab", "wrong-approval", "changed-rule"} else 0
        )
        capsys.readouterr()
    sides = [order["trd_side"] for order in sdk.writes]
    assert sides == (["BUY", "SELL"] if case in {"closed", "halted"} else ["BUY"])
    assert not (root / "kelly-paper/paper-kelly.sqlite").exists()


def settle_stock_exit(
    tmp_path, monkeypatch, capsys, delivery_host, *, fee_delay=0, scheduled=False,
    flat=False, lose_ack=False, with_danger=False, mid_session=False,
):
    root, live, sdk, clock, call = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=BridgeOpenD() if scheduled else None,
    )
    code, market, currency = (
        ("SH.699998", "CN", "CNY") if scheduled else ("US.ABC", "US", "USD")
    )
    opening_time = clock.at.replace(hour=9, minute=30, second=1)
    if scheduled:
        use_calendar_response(sdk, monkeypatch)
    clock.at += timedelta(seconds=4)
    if mid_session:
        clock.at = clock.at.replace(hour=10, minute=0, second=0)
        sdk.snapshot_time = f"{DAY} 10:00:00"
    token, boundary = publish_exit_edition(
        tmp_path,
        root,
        live,
        clock.at,
        [] if flat and not with_danger else ["危险信号"],
        delivery_host,
        monkeypatch,
        **({"temperature": "平"} if flat else {}),
        **({
            "calendar_sdk": sdk, "code": code, "market": market,
            "instrument_id": "exact-CN-699998.SH",
        } if scheduled else {}),
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    assert len(plan["lines"]) == 1
    if flat and not with_danger:
        assert plan["lines"][0]["signal"] == "当期个股温度为平"
        assert "当期个股温度为平" in plan["display"]
    place_order = sdk.place_order

    def place(**params):
        status, rows = place_order(**params)
        if params["trd_side"] == "SELL":
            rows[0]["order_id"] = "paper-b"
            if lose_ack:
                raise TimeoutError("synthetic lost sell acknowledgment")
        return status, rows

    monkeypatch.setattr(sdk, "place_order", place)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    assert call("approve", plan["id"]) == 0
    dispatch = capsys.readouterr().out
    assert len(sdk.writes) == 2, dispatch
    buy, sell = sdk.writes
    if flat:
        assert (sell["code"], sell["trd_side"], sell["order_type"], sell["qty"],
                sell["trd_env"], sell["acc_id"]) == (
            code, "SELL", "MARKET", 100, "SIMULATE", 42,
        )
    if lose_ack:
        records = [json.loads(line) for line in dispatch.splitlines()]
        [outcome] = [row for record in records for row in record.get("results", [])]
        assert outcome["state"] == "unknown"
        assert call("status") == 0
        history = json.loads(capsys.readouterr().out)["held_exits"]
        assert history[0]["state"] == "unknown"
        with pytest.raises(SystemExit, match="2"):
            call("scheduled-danger", "--handoff", token)
        capsys.readouterr()
        assert sdk.writes == [buy, sell]
    first_sale = (clock.at + timedelta(seconds=1)).isoformat()
    last_sale = (clock.at + timedelta(seconds=5)).isoformat()
    clock.at += timedelta(seconds=2)
    original = sdk.history[0]
    evidence = root / "reports/_evidence"
    ledger = root / "kelly-paper/paper-kelly.sqlite"
    ledger.parent.mkdir(mode=0o700)
    receipts = tmp_path / "broker-receipts"
    receipts.mkdir(mode=0o700)
    export = private_input(
        receipts, "original.json", {"fixture": "synthetic broker export"}
    )

    def cli(command, *extra):
        kelly_paper.main(
            [
                command,
                "--root",
                str(root),
                "--date",
                DAY,
                "--revision",
                "v02",
                "--release",
                RELEASE,
                "--execution-db",
                str(evidence / ".paper-entry/state.sqlite3"),
                "--ledger",
                str(ledger),
                *extra,
            ]
        )
        return json.loads(capsys.readouterr().out)

    def reference(path):
        return {"file": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}

    def import_receipts(qty, fee=None):
        fills = [deal("exit-partial", first_sale, 40, 18)]
        if qty == 100:
            fills.append(deal("exit-final", last_sale, 60, 19))
        identity = dict(
            account_id="42", code=code, account_market=market, currency=currency
        )
        orders = [
            order(
                "paper-a",
                "buy",
                100,
                100,
                2000,
                [
                    deal(
                        "opening-fill",
                        opening_time.isoformat(),
                        100,
                        20,
                    ),
                ],
                **identity,
            ),
            order(
                "paper-b",
                "sell",
                100,
                qty,
                720 if qty == 40 else 1860,
                fills,
                **identity,
            ),
        ]
        settlements = (
            []
            if fee is None
            else [
                {
                    "opening_order_id": "paper-a",
                    "broker": "Futu",
                    "environment": "SIMULATE",
                    "account_id": "42",
                    "account_market": market,
                    "currency": currency,
                    "confirmed_at": clock.at.isoformat(),
                    "fees": {"paper-a": "1", "paper-b": fee},
                }
            ]
        )
        document = private_input(
            receipts,
            "normalized.json",
            {
                "schema": "trend-v3-kelly-document-v1",
                "source": "broker_export",
                "original": reference(export),
                "orders": orders,
                "settlements": settlements,
            },
        )
        proof = reference(document)
        package = private_input(
            receipts,
            "manifest.json",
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
                "settlements": [
                    {"opening_order_id": "paper-a", "proof": proof} for _ in settlements
                ],
            },
        )
        return cli("sync", "--receipts", str(package))["kelly"]

    def read_fill(qty, average):
        sdk.history = [
            original,
            {
                **sell,
                "order_id": "paper-b",
                "dealt_qty": qty,
                "dealt_avg_price": average,
                "order_status": "FILLED_PART" if qty < 100 else "FILLED_ALL",
            },
        ]
        if qty < 100:
            sdk.positions[0].update(qty=100 - qty, can_sell_qty=0)
        else:
            sdk.positions = []
        assert call("reconcile", plan["id"]) == 0
        capsys.readouterr()
        assert call("status") == 0
        return json.loads(capsys.readouterr().out)

    report = frozen_report(root, DAY, "v03", RELEASE)
    assert cli("init")["kelly"]["rounds"] == 0
    earlier = report_kelly(root, evidence / DAY / "v03", report, clock.at)
    assert all(stats[:2] == (0, 0) for stats in earlier["metrics"].values())
    snapshot = read_fill(40, "18")
    assert [row["quantity"] for row in snapshot["holdings"]["positions"]] == ["60"]
    assert snapshot["held_exits"][0]["state"] == "partial"
    if lose_ack:
        assert call("reconcile", plan["id"]) == 0
        (outcome,) = json.loads(capsys.readouterr().out)["results"]
        assert (outcome["filled"], outcome["remaining"]) == (40, 60)
        assert sdk.writes == [buy, sell]
    assert import_receipts(40)["open_rounds"] == 1
    clock.at += timedelta(seconds=1)
    assert read_fill(40, "18")["held_exits"] == snapshot["held_exits"]
    assert import_receipts(40)["confirmed_samples"] == 0
    clock.at += timedelta(seconds=5)
    snapshot = read_fill(100, "18.6")
    assert snapshot["holdings"]["positions"] == []
    assert import_receipts(100)["closed_pending_costs"] == 1
    assert import_receipts(100)["confirmed_samples"] == 0
    assert "费用及净结果待结算" in (root / "reports" / f"{DAY}.html").read_text()
    clock.at += timedelta(seconds=1, hours=fee_delay)
    assert import_receipts(100, "2")["confirmed_samples"] == 1
    assert import_receipts(100, "2")["confirmed_samples"] == 1
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute(
            "SELECT source_group, net_pnl, return_base FROM rounds"
        ).fetchall() == [("Verified board group", "-143", "2000")]
        assert db.execute(
            """SELECT origin_attempt, exit_attempt, discipline_version,
                      discipline_release FROM held_exit_rounds"""
        ).fetchall() == [(buy["remark"], sell["remark"], "v3.3", RELEASE)]
    resolved = report_kelly(root, evidence / DAY / "v03", report, clock.at)
    assert resolved["complete_samples"] == 1
    assert resolved["metrics"]["Verified board group"][:4] == (1, 1, "0.00%", "-7.00%")
    assert (
        resolved["metrics"]["Unrelated class"] == earlier["metrics"]["Unrelated class"]
    )
    with closing(sqlite3.connect(evidence / ".paper-entry/state.sqlite3")) as db:
        events = db.execute(
            "SELECT body FROM exit_receipts WHERE token=? ORDER BY rowid",
            (sell["remark"],),
        ).fetchall()
        assert db.execute(
            "SELECT order_id, state FROM attempts WHERE token=?", (sell["remark"],)
        ).fetchone() == ("paper-b", "filled")
        if flat:
            [(decision,)] = db.execute(
                "SELECT r.body FROM replies r JOIN attempts a ON a.plan=r.plan "
                "WHERE a.token=?",
                (sell["remark"],),
            ).fetchall()
            assert json.loads(decision)["decision"] == "approve"
            line = plan["lines"][0]
            expected = "当期个股温度为平"
            if with_danger:
                expected = f"危险信号、{expected}"
            assert line["signal"] == expected
    assert [
        (event["state"], event["filled"])
        for (body,) in events
        if (event := json.loads(body))
    ] == [
        ("unknown", None) if lose_ack else ("active", 0),
        ("active", 40),
        ("filled", 100),
    ]
    host_time(monkeypatch, lambda: clock.at)
    synced = delivery_host.host_sync_once(
        tmp_path, DAY, NATIVE_LAUNCH, clock.at.timestamp()
    )
    assert synced["uploaded"]
    html = (root / "reports" / f"{DAY}.html").read_text()
    assert "亏损" in html and "-143" in html
    if flat and not with_danger:
        assert "当期个股温度为平" in html
        assert "paper-b" not in html
    if lose_ack:
        clock.at += timedelta(seconds=1)
        revised, _ = publish_exit_edition(
            tmp_path, root, live, clock.at, [] if with_danger else ["危险信号"],
            delivery_host, monkeypatch,
            calendar_sdk=sdk, code=code, market=market, boundary=boundary,
            revision="v04", instrument_id="exact-CN-699998.SH", temperature="平",
        )
        assert call("plan", "--handoff", revised) == 0
        assert json.loads(capsys.readouterr().out)["lines"] == []
        service = held_approval_service(tmp_path, root, clock)
        assert approve_current_held_exits(service) == []
    assert len(sdk.writes) == 2
    return root, clock.at


@pytest.mark.parametrize("phase", [
    "preopen", "settlement", "mid-session", "closed", "wrong-report-date",
])
def test_flat_right_side_long_schedules_one_exit_without_danger(
    tmp_path, monkeypatch, capsys, delivery_host, phase,
):
    if phase == "preopen":
        scheduled_premarket_exit(
            tmp_path, monkeypatch, capsys, delivery_host, flat=True,
        )
    elif phase in {"settlement", "mid-session"}:
        settle_stock_exit(
            tmp_path, monkeypatch, capsys, delivery_host, scheduled=True, flat=True,
            mid_session=phase == "mid-session",
        )
    else:
        sdk = BridgeOpenD()
        root, live, _, clock, call = open_stock(
            tmp_path, monkeypatch, capsys, cn_sdk=sdk,
        )
        clock.at += timedelta(seconds=4)
        if phase == "closed":
            clock.at = clock.at.replace(hour=15, minute=0, second=0)
            sdk.snapshot_time = f"{DAY} 15:00:00"
        use_calendar_response(sdk, monkeypatch)
        token, _ = publish_exit_edition(
            tmp_path, root, live, clock.at, [], delivery_host, monkeypatch,
            calendar_sdk=sdk, code="SH.699998", market="CN",
            instrument_id="exact-CN-699998.SH", temperature="平",
        )
        assert call("plan", "--handoff", token) == 0
        plan = json.loads(capsys.readouterr().out)
        if phase == "closed":
            assert plan["lines"] == []
            assert plan["held_exits"][0]["labels"] == ["当期个股温度为平"]
            service = held_approval_service(tmp_path, root, clock)
            assert approve_current_held_exits(service) == []
        else:
            assert plan["lines"][0]["signal"] == "当期个股温度为平"
            clock.at += timedelta(days=1)
            with pytest.raises(SystemExit, match="2"):
                call("scheduled-danger", "--handoff", token)
        assert [row["trd_side"] for row in sdk.writes] == ["BUY"]


@pytest.mark.parametrize("case", [
    "control", "stale", "future", "wrong-instrument", "class-only",
    "malformed", "pullback", "fabricated-label", "lost-origin", "changed-frame",
    "other-tab", "wrong-asset", "wrong-account", "conflicting", "non-right-side",
    "missing-calendar",
])
def test_flat_exit_requires_verified_origin_and_current_instrument_temperature(
    tmp_path, monkeypatch, capsys, delivery_host, case,
):
    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    clock.at += timedelta(seconds=4)
    if case == "non-right-side":
        database = root / "reports/_evidence/.paper-entry/state.sqlite3"
        with closing(sqlite3.connect(database)) as db, db:
            (body,) = db.execute("SELECT body FROM plans").fetchone()
            plan = json.loads(body)
            plan["lines"][0]["signal"] = "普通回调"
            plan["content_hash"] = test_paper_entry.paper_entry.fingerprint({
                key: value for key, value in plan.items()
                if key not in {"id", "content_hash"}
            })
            db.execute(
                "UPDATE plans SET body=? WHERE id=?", (json.dumps(plan), plan["id"]),
            )
    use_calendar_response(sdk, monkeypatch)
    observation = {"temperature": "平", "instrument_id": "exact-CN-699998.SH"}
    observation.update({
        "stale": {"data_date": "2026-11-19"},
        "future": {"observed_at": (clock.at + timedelta(seconds=1)).isoformat()},
        "wrong-instrument": {"instrument_id": "different-stock"},
        "class-only": {"surface": "class-overview"},
        "malformed": {"temperature": ["平"]},
        "pullback": {"temperature": "温"},
        "fabricated-label": {"temperature": "温"},
        "wrong-asset": {"instrument_type": "etf"},
    }.get(case, {}))
    tags = ["当期个股温度为平"] if case == "fabricated-label" else []
    token, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, tags, delivery_host, monkeypatch,
        calendar_sdk=None if case == "missing-calendar" else sdk,
        formal_calendar_required=case == "missing-calendar",
        code="SH.699998", market="CN",
        conflicts=case == "conflicting", **observation,
    )
    if case == "wrong-account":
        sdk.positions[0]["acc_id"] = 43
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    edition = root / "reports/_evidence" / DAY
    if case in {"lost-origin", "changed-frame", "other-tab"}:
        assert plan["lines"][0]["signal"] == "当期个股温度为平"
        if case == "other-tab":
            monkeypatch.setattr(
                test_paper_entry, "NATIVE_SESSION",
                "10000000-0000-4000-8000-000000000009",
            )
        elif case == "lost-origin":
            (edition / "v02/bridge-fixture-native.json").write_text("{}")
        else:
            (edition / "v03/held-exit-abc-fixture.png").write_bytes(b"changed")
        with pytest.raises(SystemExit, match="2"):
            call("scheduled-danger", "--handoff", token)
    else:
        service = held_approval_service(tmp_path, root, clock)
        approved = approve_current_held_exits(service)
        assert bool(approved) == (case == "control")
    assert [row["trd_side"] for row in sdk.writes] == (
        ["BUY", "SELL"] if case == "control" else ["BUY"]
    )


@pytest.mark.parametrize("with_danger", [True, False], ids=["coincident", "flat-first"])
def test_flat_and_danger_share_one_round_receipt(
    tmp_path, monkeypatch, capsys, delivery_host, with_danger,
):
    settle_stock_exit(
        tmp_path, monkeypatch, capsys, delivery_host, scheduled=True, flat=True,
        lose_ack=True, with_danger=with_danger,
    )


def test_partial_to_fee_settled_loss_updates_original_group_once(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
):
    settle_stock_exit(tmp_path, monkeypatch, capsys, delivery_host)


def later_edition(home, root, when, release, rule, *, board_proof=None, revision="v01"):
    report_day = when.date().isoformat()
    edition = root / "reports/_evidence" / report_day / revision
    edition.mkdir(mode=0o700, parents=True)
    version = home / ".config/trend-animals/skill-releases" / release
    version.mkdir(parents=True)
    if rule is not None:
        discipline = version / "纪律.md"
        discipline.write_text(f"# 趋势交易纪律 {rule}（合成）\n")
        discipline.chmod(0o644)
    board_date = (when - timedelta(days=1)).date().isoformat()
    projection = {
        "date": report_day,
        "cutoff": when.isoformat(),
        "board_date": board_date,
        "board_version": "later synthetic board",
        "long": [],
        "short": [],
        "collection": {
            "parent_board": {
                "state": "verified",
                "complete": True,
                "source": "synthetic board export",
                "data_date": board_date,
                "version": "later synthetic board",
                "row_count": 2,
                "observed_at": when.isoformat(),
                "groups": [
                    {"name": "Verified board group", "strength": 55},
                    {"name": "Unrelated class", "strength": 32},
                ],
            }
        },
    }
    board_binding = {}
    if board_proof is not None:
        board = private_input(edition, "board-acquisition.json", board_proof)
        board_binding = {
            "board": {"scope": "金融资产", "coverage": "complete_visual"},
            "sources": {"parent_board": board.name},
            "source_sha256": {"parent_board": sha256(board.read_bytes()).hexdigest()},
        }
    path = private_input(edition, "reader-projection.json", projection)
    private_input(
        edition,
        "selection-draft.json",
        {
            "report_date": report_day,
            "revision": revision,
            "cutoff": when.isoformat(),
            "source": {"commit": release},
            **board_binding,
        },
    )
    fees = private_input(edition, "fees.json", {})
    binding = paper_report.prepare_report_evidence(root, report_day, revision, release)
    original = (
        '<section id="simulation"><h2>模拟盘持仓</h2></section>'
        '<section id="kelly"><h2>当前凯利胜率</h2><p class="positions-note">未接入</p>'
        "</section>"
    ).encode()
    reader = root / "reports" / f"{report_day}.html"
    paper_report.atomic_private(reader, original)
    info = binding | {
        "report_date": report_day,
        "revision": revision,
        "cutoff": when.isoformat(),
        "source": {"commit": release},
        "status": "reader_verified",
        "report_sha256": sha256(original).hexdigest(),
        "fees_sha256": sha256(fees.read_bytes()).hexdigest(),
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"),
            True,
        ),
    }
    private_input(edition, "report-verification.json", info)
    return path, reader, info


def test_next_daily_report_keeps_settled_group_and_discipline(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
):
    from zoneinfo import ZoneInfo

    root, fee_at = settle_stock_exit(
        tmp_path,
        monkeypatch,
        capsys,
        delivery_host,
        fee_delay=4,
    )
    prior = root / "reports" / f"{DAY}.html"
    prior_bytes = prior.read_bytes()
    later = fee_at.astimezone(ZoneInfo("Asia/Taipei"))
    before = later - timedelta(minutes=1)
    release = "4" * 40
    projection, reader, info = later_edition(tmp_path, root, before, release, "v3.3")
    report_day = info["report_date"]
    assert report_day != DAY
    assert not (projection.parent / "held-exit-observations.json").exists()
    assert paper_report.refresh_report(root, report_day, release, before)
    older = paper_report.verified_display(root, info)
    assert older.count("费前亏损 140.00 USD".encode()) == 1 and b"-143" not in older

    after = later + timedelta(seconds=1)
    assert paper_report.refresh_report(root, report_day, release, after)
    display = paper_report.verified_display(root, info)
    assert display == reader.read_bytes()
    assert display.count("费前亏损 140.00 USD".encode()) == 1
    assert "纪律 v3.3" in display.decode()
    assert b"<td>1</td><td>1</td><td>0.00%</td><td>-7.00%</td>" in display
    assert b"<td>0</td><td>0</td>" in display
    assert display == paper_report.verified_display(root, info)
    assert (
        offline_verified_reader(
            projection, report_day, "v01", info["projection_sha256"]
        )
        == display
    )
    other = later + timedelta(days=1)
    _, _, different = later_edition(tmp_path, root, other, "5" * 40, "v8.0")
    assert paper_report.refresh_report(root, different["report_date"], "5" * 40, other)
    separate = paper_report.verified_display(root, different)
    assert b"<td>1</td><td>1</td><td>0.00%</td><td>-7.00%</td>" not in separate
    assert "纪律 v3.3" in separate.decode()
    assert separate.count("费前亏损 140.00 USD".encode()) == 1

    unknown_at = later + timedelta(days=2)
    path, _, unknown = later_edition(tmp_path, root, unknown_at, "6" * 40, None)
    unknown_day = unknown["report_date"]
    manifest = paper_report.refresh_report(root, unknown_day, "6" * 40, unknown_at)
    assert manifest
    checked = paper_report.verified_display(root, unknown)
    assert "平多统计纪律" not in checked.decode()
    assert checked.count("费前亏损 140.00 USD".encode()) == 1
    unknown_report = frozen_report(root, unknown_day, "v01", "6" * 40)
    unknown_stats = report_kelly(root, path.parent, unknown_report, unknown_at)
    assert unknown_stats["complete_samples"] is None
    assert "Verified board group" not in unknown_stats["metrics"]
    assert prior.read_bytes() == prior_bytes


@pytest.mark.parametrize(
    ("displayed_shares", "tags"),
    [(40, ["危险信号", "右侧结束"]), (0, ["危险信号", "右侧结束"]), (0, ["右侧结束"])],
)
def test_a_share_published_exit_through_original_tab(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
    displayed_shares,
    tags,
):
    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(
        tmp_path,
        monkeypatch,
        capsys,
        cn_sdk=sdk,
    )
    depth_requests = []
    depth = {"code": "SH.699998", "Bid": [(19, displayed_shares, 1, {})]}

    def book(code, *, num):
        depth_requests.append((code, num))
        return 0, depth | {"svr_recv_time_bid": clock.at.isoformat()}

    monkeypatch.setattr(sdk, "get_order_book", book, raising=False)
    use_calendar_response(sdk, monkeypatch)
    clock.at += timedelta(seconds=4)
    token, boundary = publish_exit_edition(
        tmp_path,
        root,
        live,
        clock.at,
        tags,
        delivery_host,
        monkeypatch,
        calendar_sdk=sdk,
        code="SH.699998",
        market="CN",
        instrument_id="exact-CN-699998.SH",
    )
    assert "待平多" in next(boundary.cloud.glob("*.html")).read_text()
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    (line,) = plan["lines"]
    assert (line["code"], line["action"], line["sellable"]) == (
        "SH.699998",
        "exit-long",
        100,
    )
    assert all(tag in plan["display"] for tag in tags)
    assert "开空" not in plan["display"]
    assert call("approve", plan["id"]) == 2
    capsys.readouterr()

    def send(**params):
        sdk.writes.append(params)
        raise TimeoutError("synthetic lost acknowledgment")

    monkeypatch.setattr(sdk, "place_order", send)
    approve_current_held_exits(held_approval_service(tmp_path, root, clock))
    capsys.readouterr()
    assert [(row["trd_side"], row["qty"]) for row in sdk.writes] == [
        ("BUY", 100),
        ("SELL", 100),
    ]
    sale = sdk.writes[1]
    assert (sale["code"], sale["trd_env"], sale["order_type"], sale["acc_id"]) == (
        "SH.699998",
        "SIMULATE",
        "MARKET",
        42,
    )
    assert sale["qty"] > depth["Bid"][0][1]
    assert depth_requests == []
    assert call("status") == 0
    unknown = json.loads(capsys.readouterr().out)["held_exits"]
    assert [(row["state"], row["remaining"]) for row in unknown] == [("unknown", None)]
    assert call("approve", plan["id"]) == 2
    capsys.readouterr()

    sdk.history.append(
        sale
        | {
            "order_id": "synthetic-cn-exit",
            "order_status": "FILLED_PART",
            "dealt_qty": 40,
            "dealt_avg_price": "19",
        }
    )
    sdk.positions[0].update(qty=60, can_sell_qty=0, market_val="1140")
    clock.at += timedelta(seconds=1)
    assert call("reconcile", plan["id"]) == 0
    capsys.readouterr()
    assert call("status") == 0
    snapshot = json.loads(capsys.readouterr().out)
    assert [
        (row["state"], row["filled"], row["remaining"])
        for row in snapshot["held_exits"]
    ] == [("partial", 40, 60)]
    assert [row["quantity"] for row in snapshot["holdings"]["positions"]] == ["60"]
    assert call("approve", plan["id"]) == 2
    assert len(sdk.writes) == 2


def test_held_exit_sizes_the_entire_verified_retried_opening(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
):
    root, live, sdk, clock, call = open_stock(
        tmp_path,
        monkeypatch,
        capsys,
        retry_opening=True,
    )
    clock.at += timedelta(seconds=3)
    token, _ = publish_exit_edition(
        tmp_path,
        root,
        live,
        clock.at,
        ["右侧结束"],
        delivery_host,
        monkeypatch,
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [(line["action"], line["quantity"]) for line in plan["lines"]] == [
        ("exit-long", 100),
    ]
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)

    def exit_order(**params):
        sdk.writes.append(params)
        return 0, [
            params
            | {
                "order_id": "paper-exit-a",
                "order_status": "SUBMITTED",
                "dealt_qty": 0,
            }
        ]

    monkeypatch.setattr(sdk, "place_order", exit_order)
    assert call("approve", plan["id"]) == 0
    assert [(order["trd_side"], order["qty"]) for order in sdk.writes] == [
        ("BUY", 100),
        ("BUY", 60),
        ("SELL", 100),
    ]


def _current_exit_case(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
    reason,
    *,
    other_buy=False,
):
    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    place = sdk.place_order

    def sell_order(**params):
        status, rows = place(**params)
        rows[0]["order_id"] = "synthetic-current-exit"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", sell_order)
    clock.at += timedelta(seconds=4)
    use_calendar_response(sdk, monkeypatch)
    token, _ = publish_exit_edition(
        tmp_path,
        root,
        live,
        clock.at,
        (reason if isinstance(reason, list) else [] if reason == "平" else [reason]),
        delivery_host,
        monkeypatch,
        calendar_sdk=sdk,
        code="SH.699998",
        market="CN",
        instrument_id="exact-CN-699998.SH",
        temperature="平" if reason == "平" or isinstance(reason, list) else "温",
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    assert len(plan["lines"]) == 1 and plan["lines"][0]["quantity"] == 100
    if other_buy:
        from test_paper_approval import external_stock_order

        read_orders = sdk.order_list_query

        def with_other_buy(**params):
            status, rows = read_orders(**params)
            return status, [*rows, external_stock_order(
                code="SH.600002", currency="CNH", side="BUY",
            )]

        monkeypatch.setattr(sdk, "order_list_query", with_other_buy)
    for _ in range(2):
        approve_current_held_exits(held_approval_service(tmp_path, root, clock))
        out = capsys.readouterr().out
    assert [(row["trd_side"], row["qty"]) for row in sdk.writes] == [
        ("BUY", 100),
        ("SELL", 100),
    ], out


@pytest.mark.parametrize("reason", ["危险信号", "平", "右侧结束"])
def test_each_verified_exit_reason_sells_once(
    tmp_path, monkeypatch, capsys, delivery_host, reason
):
    _current_exit_case(tmp_path, monkeypatch, capsys, delivery_host, reason)


def test_other_working_buy_does_not_block_stock_exit(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    _current_exit_case(
        tmp_path, monkeypatch, capsys, delivery_host, "危险信号", other_buy=True,
    )


def test_multiple_verified_exit_reasons_share_one_order(
    tmp_path, monkeypatch, capsys, delivery_host
):
    _current_exit_case(
        tmp_path, monkeypatch, capsys, delivery_host, ["危险信号", "右侧结束"]
    )


@pytest.mark.parametrize("reason", ["危险信号", "平", "右侧结束"])
def test_recorded_policy_does_not_require_historical_right_side(reason):
    # Policy-seam synthetic normalized origin, not a claim of an ordinary CLI BUY.
    from trend_v3.paper_exit import RECORDED_POLICY, scheduled_policy

    row = {
        "market": "US",
        "state": "due",
        "quantity": "100",
        "instrument_id": "synthetic-ordinary",
        "origin": {"attempt": "verified-original"},
        "recorded_policy": RECORDED_POLICY,
        "proof": {"labels": [] if reason == "平" else [reason], "temperature": reason},
    }
    assert scheduled_policy(row) == RECORDED_POLICY
    legacy = row | {"recorded_policy": None}
    assert scheduled_policy(legacy) == (
        "trend-v3-held-stock-danger/v1" if reason == "危险信号" else None
    )


def test_formal_hk_stock_exit_without_broker_calendar_requires_approval():
    row = {
        "market": "HK", "state": "due",
        "recorded_policy": paper_exit.RECORDED_POLICY,
        "proof": {"labels": ["危险信号"], "temperature": "温"},
    }
    assert paper_exit.scheduled_policy(row) is None


def cn_builtin_calendar():
    calendar = builtin_applicability(DAY)
    return calendar["targets"]["CN"], calendar["target_evidence"]["CN"]


@pytest.mark.parametrize(("temperature", "labels", "kind", "flat"), [
    ("温", ["开香槟", "右侧结束"], "full-close", None),
    ("温", ["开香槟", "危险信号"], "full-close", None),
    ("平", ["开香槟"], "full-close", True),
    ("凉", ["开香槟"], "trim-third", None),
    ("寒", ["开香槟"], "trim-third", None),
    ("冻", ["开香槟"], "trim-third", None),
    ("冻", [], None, None),
])
def test_stock_champagne_selection_prioritizes_full_exit(
    tmp_path, monkeypatch, capsys, delivery_host, temperature, labels, kind, flat,
):
    sdk = BridgeOpenD()
    sdk.lot = 10
    root, live, _, clock, _ = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    clock.at += timedelta(seconds=4)
    publish_exit_edition(
        tmp_path, root, live, clock.at, labels, delivery_host, monkeypatch,
        formal_calendar_required=True, cn_calendar=cn_builtin_calendar(),
        code="SH.699998", market="CN", instrument_id="exact-CN-699998.SH",
        temperature=temperature,
    )
    report = frozen_report(root, DAY, "v03", RELEASE)
    directory = root / "reports/_evidence" / DAY / "v03"
    [frozen] = report.selection["held_exits"]["rows"]
    [row] = paper_exit.retained_exits(
        report.projection, report.selection, report.info, directory,
    )
    assert row == frozen
    assert row["state"] == ("due" if kind else "clear")
    assert row.get("exit_kind") == kind
    assert row.get("flat_exit") is flat
    assert ("开香槟" in row["proof"]["labels"]) == ("开香槟" in labels)
    missing_evidence = report.selection | {
        "held_exits": report.selection["held_exits"] | {"records": []},
    }
    [pending] = paper_exit.retained_exits(
        report.projection, missing_evidence, report.info, directory,
    )
    assert pending["state"] == "pending"
    if kind == "trim-third":
        assert paper_exit.scheduled_policy(row) is None
        assert paper_exit.danger_authorization(
            {}, {"action": "exit-long", "exit_kind": kind}, row, {}, None,
        ) is None
        for field, value in (("state", "clear"), ("exit_kind", "full-close"),
                             ("flat_exit", True)):
            document = report.selection["held_exits"]
            selection = report.selection | {
                "held_exits": document | {"rows": [frozen | {field: value}]},
            }
            [unverified] = paper_exit.retained_exits(
                report.projection, selection, report.info, directory,
            )
            assert unverified["state"] == "pending"

    if labels in (["开香槟"], ["开香槟", "危险信号"]) and temperature in {"温", "凉"}:
        # The v1 provenance used this same original observation but only
        # retained the full-close labels in the proof.
        legacy = {key: value for key, value in frozen.items() if key != "exit_kind"}
        legacy.update(
            recorded_policy="trend-v3-held-stock-recorded/v1",
            state="due" if "危险信号" in labels else "clear",
            proof=frozen["proof"] | {
                "labels": [tag for tag in labels if tag != "开香槟"],
            },
        )
        document = report.selection["held_exits"]
        selection = report.selection | {"held_exits": document | {"rows": [legacy]}}
        assert paper_exit.retained_exits(
            report.projection, selection, report.info, directory,
        ) == [legacy]


def test_stock_readback_isolates_unidentified_observation(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    root, live, _, clock, _ = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=BridgeOpenD(),
    )
    clock.at += timedelta(seconds=4)
    publish_exit_edition(
        tmp_path, root, live, clock.at, ["右侧结束"], delivery_host, monkeypatch,
        formal_calendar_required=True, cn_calendar=cn_builtin_calendar(),
        unreadable_record=True, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH", temperature="温",
    )
    report = frozen_report(root, DAY, "v03", RELEASE)
    directory = root / "reports/_evidence" / DAY / "v03"
    [row] = report.selection["held_exits"]["rows"]
    assert (row["code"], row["state"]) == ("SH.699998", "due")
    assert paper_exit.retained_exits(
        report.projection, report.selection, report.info, directory,
    ) == [row]


@pytest.mark.parametrize(("shares", "sellable"), [(300, 100), (900, 300)])
def test_stock_champagne_approval_uses_separate_position_and_order_sizes(
    tmp_path, monkeypatch, capsys, delivery_host, shares, sellable,
):
    class LargeStockAccount(BridgeOpenD):
        def accinfo_query(self, **params):
            status, [balance] = super().accinfo_query(**params)
            return status, [balance | {
                "total_assets": str(shares * 1000),
                "available_funds": str(shares * 1000),
            }]

    root, live, sdk, clock, call = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=LargeStockAccount(), shares=shares,
    )
    clock.at += timedelta(seconds=4)
    token, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, ["开香槟"], delivery_host, monkeypatch,
        formal_calendar_required=True, cn_calendar=cn_builtin_calendar(),
        code="SH.699998", market="CN", instrument_id="exact-CN-699998.SH",
        temperature="温",
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    [exit_row] = plan["held_exits"]
    service = held_approval_service(tmp_path, root, clock)
    [item] = service.inspect_report(DAY)["items"]
    assert int(item["position_quantity"]) == shares
    assert (exit_row["state"], exit_row["quantity"], exit_row["position_quantity"]) == (
        "due", sellable, shares,
    )
    assert item["direction_label"] == "1/3 止盈（平多）"
    assert item["unit"] == "股"
    assert item["quantity"] == sellable
    assert "1/3 止盈（平多）" in plan["display"]
    report = frozen_report(root, DAY, "v03", RELEASE)
    [frozen] = report.selection["held_exits"]["rows"]
    [bound] = service._current(DAY)[0]["lines"]
    from trend_v3.paper_entry import PaperEntry, card_line_key

    assert PaperEntry.economic_key(bound) == PaperEntry.economic_key(
        bound | {"session_date": "2026-11-25"},
    )
    next_reading = bound | {"signal_date": "2026-11-24"}
    assert PaperEntry.economic_key(bound) != PaperEntry.economic_key(next_reading)
    assert card_line_key(bound) != card_line_key(next_reading)
    legacy = {key: value for key, value in bound.items() if key != "exit_kind"}
    full = legacy | {"exit_kind": "full-close"}
    assert PaperEntry.economic_key(legacy) == PaperEntry.economic_key(full)
    assert card_line_key(legacy) == card_line_key(full)
    # The whole holding can contain odd shares without sizing an odd-lot sale.
    lot_row = frozen | {"quantity": str(shares + 99)}
    assert paper_exit.matches_frozen_exit(
        lot_row, bound | {"position_quantity": shares + 99},
    )
    assert not paper_exit.matches_frozen_exit(
        lot_row, bound | {"position_quantity": shares + 99, "quantity": sellable + 1},
    )

    if shares == 300:
        sdk.positions[0]["qty"] = sellable
    elif shares == 900:
        sdk.positions[0]["can_sell_qty"] = sellable
    [result] = approve_current_held_exits(service)
    assert result["reason"] == "exit_inventory_unverified"
    assert [order["trd_side"] for order in sdk.writes] == ["BUY"]


@pytest.mark.parametrize(("shares", "held", "kind", "sell"), [
    (100, 100, "full-close", 100), (200, 200, "full-close", 200),
    (300, 250, "full-close", 250), (300, 300, "trim-third", 100),
])
def test_stock_champagne_uses_full_close_when_three_lots_are_unavailable(
    tmp_path, monkeypatch, capsys, delivery_host, shares, held, kind, sell,
):
    class LargeStockAccount(BridgeOpenD):
        def accinfo_query(self, **params):
            status, [balance] = super().accinfo_query(**params)
            capital = str(shares * 1000)
            return status, [
                balance | {"total_assets": capital, "available_funds": capital},
            ]

    root, live, sdk, clock, call = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=LargeStockAccount(),
        shares=shares, filled_shares=held,
    )
    use_calendar_response(sdk, monkeypatch)
    clock.at += timedelta(seconds=4)
    handoff, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, ["开香槟"], delivery_host, monkeypatch,
        formal_calendar_required=True, cn_calendar=cn_builtin_calendar(),
        calendar_sdk=sdk, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH", temperature="温",
    )
    report = frozen_report(root, DAY, "v03", RELEASE)
    directory = root / "reports/_evidence" / DAY / "v03"
    document = report.selection["held_exits"]
    [row] = document["rows"]
    assert (row["state"], row["exit_kind"], int(row["quantity"])) == ("due", kind, held)
    assert row["proof"].get("calendar_sha256")
    assert paper_exit.exit_reasons(row) == ["开香槟"]
    assert paper_exit.scheduled_policy(row) is None
    assert paper_exit.retained_exits(
        report.projection, report.selection, report.info, directory,
    ) == [row]
    other_kind = "trim-third" if kind == "full-close" else "full-close"
    for changed in ({"quantity": str(held - 1)}, {"exit_kind": other_kind}):
        selection = report.selection | {
            "held_exits": document | {"rows": [row | changed]},
        }
        [unverified] = paper_exit.retained_exits(
            report.projection, selection, report.info, directory,
        )
        assert unverified["state"] == "pending"
    assert call("plan", "--handoff", handoff) == 0
    [line] = json.loads(capsys.readouterr().out)["lines"]
    assert (line["exit_kind"], line["quantity"], line["signal"]) == (
        kind, sell, "开香槟",
    )
    service = held_approval_service(tmp_path, root, clock)
    current, _ = service._current(DAY)
    [bound] = current["lines"]
    assert paper_exit.danger_authorization(
        current, bound, row, report.info, "test",
    ) is None
    [item] = service.inspect_report(DAY)["items"]
    assert item["approve_token"]
    expected_label = "股票平多" if kind == "full-close" else "1/3 止盈（平多）"
    assert item["direction_label"] == expected_label
    assert item["exit_trigger"] == "开香槟" and item["quantity"] == sell
    assert [order["trd_side"] for order in sdk.writes] == ["BUY"]


@pytest.mark.parametrize(
    ("receipt_status", "followup"),
    [
        ("SUBMIT_FAILED", "next-trim"),
        ("FAILED", "next-trim"),
        ("SUBMIT_FAILED", "next-full"),
        ("FAILED", "next-full"),
        ("SUBMIT_FAILED", "same-day"),
        ("FAILED", "same-day"),
        ("CANCELLED_ALL", "next-trim"),
    ],
)
def test_stock_trim_first_terminal_receipt_controls_later_sales(
    tmp_path, monkeypatch, capsys, receipt_status, followup,
):
    from test_paper_crypto_exit import next_day_tab, prepare_exits, publish_fixture

    sdk = BridgeOpenD()
    sdk.lot = 10
    root, _, _, clock, _ = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    clock.at += timedelta(seconds=4)
    service = held_approval_service(tmp_path, root, clock)
    observation = {
        "code": "SH.699998", "market": "CN", "instrument_type": "stock",
        "instrument_id": "exact-CN-699998.SH", "temperature": "温",
    }

    def calendar(**query):
        return 0, [{"time": query["end"], "trade_date_type": "WHOLE"}]

    monkeypatch.setattr(sdk, "request_trading_days", calendar)

    def publish(revision, label, expected_data_day):
        report_day = clock.at.date().isoformat()
        start = clock.at.replace(hour=0, minute=0, second=0)
        broker = FutuPaperBroker({"port": 11111}, sdk=sdk)
        try:
            capture = acquire_calendar(
                broker, report_day, revision, RELEASE, [observation],
                clock=lambda: clock.at - timedelta(seconds=2),
            )
        finally:
            broker.close()
        edition = prepare_exits(
            root, clock.at, revision,
            [observation | {"labels": [label], "data_date": expected_data_day}],
            calendar_capture=(capture, start),
        )
        publish_fixture(tmp_path, edition)
        [row] = edition[1]["held_exits"]["rows"]
        return row

    frozen = publish("v03", "开香槟", DATA_DAY)
    assert (frozen["state"], frozen["exit_kind"]) == ("due", "trim-third")

    def submit(**order):
        sdk.writes.append(order)
        status = receipt_status if len(sdk.writes) == 2 else "SUBMITTED"
        receipt = order | {
            "order_id": f"first-terminal-{len(sdk.writes)}",
            "order_status": status,
            "dealt_qty": 0,
            "dealt_avg_price": "0",
        }
        sdk.history.append(receipt)
        return 0, [receipt]

    monkeypatch.setattr(sdk, "place_order", submit)
    monkeypatch.setattr(
        sdk, "order_list_query",
        lambda **params: sdk.query("orders", params, sdk.history[1:]),
    )
    [first] = approve_current_held_exits(service)
    assert first["state"] == "failed"
    state = "cancelled" if receipt_status == "CANCELLED_ALL" else "rejected"
    assert [(order["trd_side"], order["qty"]) for order in sdk.writes] == [
        ("BUY", 100), ("SELL", 30),
    ]
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        assert db.execute(
            "SELECT state, filled, reconciled FROM attempts WHERE order_id=?",
            ("first-terminal-2",),
        ).fetchall() == [(state, "0", None)]

    clock.at += timedelta(seconds=2)
    if followup == "same-day":
        publish("v04", "开香槟", DATA_DAY)
        approve_current_held_exits(service)
        assert len(sdk.writes) == 2
        return

    clock.at += timedelta(days=1)
    report_day = clock.at.date().isoformat()
    sdk.snapshot_time = f"{report_day} 09:30:00"
    next_day_tab(tmp_path, SimpleNamespace(root=root, clock=clock), monkeypatch)
    full = followup == "next-full"
    frozen = publish("v01", "右侧结束" if full else "开香槟", DAY)
    if state == "cancelled":
        assert frozen["state"] == "pending"
        assert approve_current_held_exits(service, report_day) == []
        assert len(sdk.writes) == 2
        return

    assert frozen["state"] == "due"
    assert frozen["exit_kind"] == ("full-close" if full else "trim-third")
    assert int(frozen["quantity"]) == 100
    approvals = approve_current_held_exits(service, report_day)
    assert len(approvals) == 1
    [second] = approvals
    assert second["state"] == "active"
    assert [(order["trd_side"], order["qty"]) for order in sdk.writes] == [
        ("BUY", 100), ("SELL", 30), ("SELL", 100 if full else 30),
    ]


@pytest.mark.parametrize("outcome", [
    "zero", "rejected", "partial", "mismatch", "unknown", "cost",
    "complete", "unverified", "manual",
])
def test_stock_trim_origin_requires_verified_net_shares(
    tmp_path, monkeypatch, capsys, delivery_host, outcome,
):
    class SmallLotAccount(BridgeOpenD):
        def __init__(self):
            super().__init__()
            self.lot = 10

    root, live, sdk, clock, call = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=SmallLotAccount(),
    )
    clock.at += timedelta(seconds=4)
    args = {
        "formal_calendar_required": True, "cn_calendar": cn_builtin_calendar(),
        "code": "SH.699998", "market": "CN",
        "instrument_id": "exact-CN-699998.SH", "temperature": "温",
    }
    token, boundary = publish_exit_edition(
        tmp_path, root, live, clock.at, ["开香槟"], delivery_host, monkeypatch, **args,
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    service = held_approval_service(tmp_path, root, clock)
    trim_at = clock.at.isoformat()

    def submit(**order):
        sdk.writes.append(order)
        if outcome == "unknown":
            raise TimeoutError("synthetic lost acknowledgement")
        receipt = order | {
            "order_id": f"synthetic-stock-sale-{len(sdk.writes)}",
            "order_status": "SUBMITTED", "dealt_qty": 0,
        }
        sdk.history.append(receipt)
        return 0, [receipt]

    monkeypatch.setattr(sdk, "place_order", submit)
    if outcome != "cost":
        [first] = approve_current_held_exits(service)
        assert first["state"] == ("unknown" if outcome == "unknown" else "active")
        assert [(order["trd_side"], order["qty"]) for order in sdk.writes] == [
            ("BUY", 100), ("SELL", 30),
        ]
        if outcome != "unknown":
            filled = 0 if outcome in {"zero", "rejected"} else 10
            state = "CANCELLED_PART" if filled else (
                "SUBMIT_FAILED" if outcome == "rejected" else "CANCELLED_ALL"
            )
            sdk.history[-1].update(
                order_status=state,
                dealt_qty=filled, dealt_avg_price="22" if filled else "0",
            )
            if outcome == "rejected":
                monkeypatch.setattr(
                    sdk, "order_list_query",
                    lambda **params: sdk.query("orders", params, [sdk.history[-1]]),
                )
            sdk.positions[0].update(qty=100 - filled, can_sell_qty=100 - filled)
            if outcome == "mismatch":
                sdk.positions[0].update(qty=91, can_sell_qty=91)
    if outcome not in {"unknown", "zero", "rejected"}:
        sdk.positions[0]["cost_price"] = "18"
    clock.at += timedelta(seconds=1)
    assert call("reconcile", plan["id"]) == 0
    capsys.readouterr()
    clock.at += timedelta(seconds=1)
    if outcome == "cost":
        assert paper_exit.stock_origins(root, clock.at) == []
        return

    # A different trigger still cannot cause a second submission while the
    # trim is unresolved, and the full-close quantity must be the net holding.
    revised, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, ["右侧结束"], delivery_host, monkeypatch,
        revision="v04", boundary=boundary, **args,
    )
    report = frozen_report(root, DAY, "v04", RELEASE)
    exits = report.selection.get("held_exits", {}).get("rows", ())
    if outcome in {"mismatch", "unknown"}:
        [held] = exits
        assert held["state"] == "pending"
        assert len(sdk.writes) == 2
        return
    [held] = exits
    assert held["state"] == "due"
    remaining = 100 if outcome in {"zero", "rejected"} else 90
    assert int(held["quantity"]) == remaining
    reductions = held["origin"].get("prior_exits", {})
    if remaining == 90:
        [reduction] = reductions.values()
        assert (reduction["quantity"], reduction["notional"]) == (10, "220")
        assert held["origin"]["average_entry"] == "20"
    else:
        assert not reductions
    assert call("plan", "--handoff", revised) == 0
    revised_plan = json.loads(capsys.readouterr().out)
    [line] = revised_plan["lines"]
    assert line["quantity"] == remaining
    assert line["exit_kind"] == "full-close"
    if outcome in {"zero", "rejected", "partial"}:
        return
    from trend_v3.kelly_report import (
        _gross_held_exits,
        completed_held_exits,
        standalone_completed_exits,
    )

    assert _gross_held_exits(root, clock.at) == []
    clock.at += timedelta(seconds=1)
    close_at = clock.at.isoformat()
    if outcome != "manual":
        [final_sale] = approve_current_held_exits(service)
        assert final_sale["state"] == "active"
        assert (sdk.writes[-1]["trd_side"], sdk.writes[-1]["qty"]) == ("SELL", 90)
        sdk.history[-1].update(
            order_status="FILLED_ALL", dealt_qty=90, dealt_avg_price="21",
        )
    sdk.positions.clear()
    clock.at += timedelta(seconds=1)
    assert call("reconcile", revised_plan["id"]) == 0
    if outcome == "manual":
        assert paper_exit.stock_origins(root, clock.at) == []
        assert _gross_held_exits(root, clock.at) == []
        return

    def verified_round():
        [sample] = _gross_held_exits(root, clock.at)
        assert (sample["quantity"], sample["base"], sample["net"]) == (100, 2000, 110)
        [closed] = completed_held_exits(root, report.selection, clock.at).values()
        [standalone] = standalone_completed_exits(root, DAY, clock.at).values()
        assert (closed["filled"], standalone["filled"]) == (90, 90)

    verified_round()
    if outcome == "complete":
        receipts = tmp_path / "stock-trim-receipts"
        receipts.mkdir(mode=0o700)
        export = private_input(
            receipts, "original.json", {"fixture": "synthetic broker"},
        )
        ledger = root / "kelly-paper/paper-kelly.sqlite"
        ledger.parent.mkdir(mode=0o700)
        cli_args = [
            "--root", str(root), "--date", DAY, "--revision", "v02",
            "--release", RELEASE, "--execution-db", str(service.database),
            "--ledger", str(ledger),
        ]
        kelly_paper.main(["init", *cli_args])
        assert ledger.is_file()
        identity = {"account_id": "42", "account_market": "CN",
                    "currency": "CNY", "code": "SH.699998"}
        opening = order("paper-a", "buy", 100, 100, 2000, [
            deal("buy-fill", f"{DAY}T09:30:01+08:00", 100, 20),
        ], **identity)
        trim = order("synthetic-stock-sale-2", "sell", 30, 10, 220, [
            deal("trim-fill", trim_at, 10, 22),
        ], **(identity | {"state": "cancelled"}))
        close_order = order("synthetic-stock-sale-3", "sell", 90, 90, 1890, [
            deal("close-fill", close_at, 90, 21),
        ], **identity)

        def reference(path):
            return {"file": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}

        for closing_round in (False, True):
            orders = [opening, trim, close_order] if closing_round else [opening, trim]
            settlements = [{
                "opening_order_id": "paper-a", "broker": "Futu",
                "environment": "SIMULATE", "account_id": "42", "account_market": "CN",
                "currency": "CNY", "confirmed_at": clock.at.isoformat(),
                "fees": {row["order_id"]: "1" for row in orders},
            }] if closing_round else []
            document = private_input(receipts, "normalized.json", {
                "schema": "trend-v3-kelly-document-v1", "source": "broker_export",
                "original": reference(export), "orders": orders,
                "settlements": settlements,
            })
            proof = reference(document)
            bindings = [{
                "order_id": row["order_id"], "proof": proof,
                "attempt": write["remark"],
                **({"opening_order_id": "paper-a"} if row["side"] == "sell" else {}),
            } for row, write in zip(orders, sdk.writes[:len(orders)], strict=True)]
            manifest = private_input(receipts, "manifest.json", {
                "schema": "trend-v3-kelly-receipts-v1", "orders": bindings,
                "settlements": [
                    {"opening_order_id": "paper-a", "proof": proof} for _ in settlements
                ],
            })
            capsys.readouterr()
            kelly_paper.main(["sync", *cli_args, "--receipts", str(manifest)])
            stats = json.loads(capsys.readouterr().out)["kelly"]
            assert stats["confirmed_samples"] == int(closing_round)
            if not closing_round:
                assert stats["open_rounds"] == 1
                with closing(sqlite3.connect(ledger)) as db:
                    assert not db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='held_exit_rounds'",
                    ).fetchone()
        with closing(sqlite3.connect(ledger)) as db:
            bindings = db.execute(
                "SELECT exit_attempt FROM held_exit_rounds",
            ).fetchall()
            assert bindings == [
                (sdk.writes[-1]["remark"],),
            ]
            assert db.execute("SELECT net_pnl, return_base FROM rounds").fetchall() == [
                ("107", "2000"),
            ]
    if outcome == "unverified":
        token, = reductions
        database = root / "reports/_evidence/.paper-entry/state.sqlite3"
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("DELETE FROM exit_receipts WHERE token=?", (token,))
        assert _gross_held_exits(root, clock.at) == []
        assert standalone_completed_exits(root, DAY, clock.at) == {}


@pytest.mark.parametrize("case", [
    "verified", "no-acquired-at", "changed-content", "wrong-target", "withdrawn",
    "after-cutoff", "invalid-acquired-at",
])
def test_formal_cn_stock_exit_checks_builtin_calendar(tmp_path, monkeypatch, capsys,
                                                     delivery_host, case):
    sdk = BridgeOpenD()
    root, live, _, clock, _ = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    clock.at += timedelta(seconds=4)
    target, proof = cn_builtin_calendar()
    proof = proof.copy()
    if case == "verified":
        proof["acquired_at"] = clock.at.isoformat()
        proof["observed_at"] = (clock.at - timedelta(minutes=1)).isoformat()
    elif case == "changed-content":
        proof["sessions"] = proof["sessions"][1:]
    elif case == "wrong-target":
        target = proof["sessions"][-2]
    elif case == "withdrawn":
        target, proof["state"] = None, "unknown"
    elif case == "after-cutoff":
        proof["acquired_at"] = (clock.at + timedelta(seconds=1)).isoformat()
    elif case == "invalid-acquired-at":
        proof["acquired_at"] = None
    publish_exit_edition(
        tmp_path, root, live, clock.at, [], delivery_host, monkeypatch,
        formal_calendar_required=True, cn_calendar=(target, proof),
        code="SH.699998", market="CN", instrument_id="exact-CN-699998.SH",
        temperature="平",
    )
    report = frozen_report(root, DAY, "v03", RELEASE)
    [row] = report.selection["held_exits"]["rows"]
    if case in {"verified", "no-acquired-at"}:
        assert row["state"] == "due"
        assert "calendar_sha256" not in row["proof"]
        assert paper_exit.scheduled_policy(row) is None
    else:
        assert row["state"] == "pending"
        assert row["reason"] == "exit_market_calendar_unverified"


@pytest.mark.parametrize("case", ["short-inventory", "superseded"])
def test_cn_stock_preopen_dispatch_requires_current_approval_and_sellable_inventory(
    tmp_path, monkeypatch, capsys, delivery_host, case,
):
    from test_paper_approval import request_for

    from trend_v3.paper_approval import ApprovalStaleError

    root, live, sdk = next_day_held_launch(tmp_path, monkeypatch, capsys)
    clock = SimpleNamespace(at=datetime.fromisoformat(f"{DAY}T08:05:00+08:00"))
    sdk.positions[0]["can_sell_qty"] = 0
    sdk.snapshot_time = f"{DATA_DAY} 15:00:00"
    assert test_paper_entry.run_daily_plan(
        tmp_path, sdk, clock.at, live, monkeypatch, command=("status",),
    ) == 0
    capsys.readouterr()
    args = {
        "formal_calendar_required": True, "cn_calendar": cn_builtin_calendar(),
        "code": "SH.699998", "market": "CN",
        "instrument_id": "exact-CN-699998.SH", "temperature": "平",
    }
    _, boundary = publish_exit_edition(
        tmp_path, root, live, clock.at, [], delivery_host, monkeypatch, **args,
    )
    service = held_approval_service(tmp_path, root, clock)
    [frozen] = frozen_report(root, DAY, "v03", RELEASE).selection["held_exits"]["rows"]
    assert frozen["state"] == "due", frozen
    inspection = service.inspect_report(DAY)
    [item] = inspection["items"]
    assert item["state"] == "actionable" and item.get("is_exit"), inspection
    request = request_for(item, inspection)
    assert [order["trd_side"] for order in sdk.writes] == ["BUY"]

    if case == "superseded":
        clock.at = clock.at.replace(hour=9, minute=5)
        publish_exit_edition(
            tmp_path, root, live, clock.at, [], delivery_host, monkeypatch,
            revision="v04", boundary=boundary, **args,
        )
        [new] = service.inspect_report(DAY)["items"]
        assert new["state"] == "actionable" and new.get("approve_token")
        sdk.positions[0]["can_sell_qty"] = 100
        with pytest.raises(ApprovalStaleError):
            service.decide(**request)
    else:
        sdk.positions[0]["can_sell_qty"] = 99
        blocked = service.decide(**request)["item"]
        assert blocked["state"] == "blocked"
        assert blocked["reason"] == "exit_inventory_unverified"
    clock.at = clock.at.replace(hour=9, minute=30)
    sdk.snapshot_time = f"{DAY} 09:30:00"
    assert service.dispatch_due_openings(DAY) == []
    assert [order["trd_side"] for order in sdk.writes] == ["BUY"]


@pytest.mark.parametrize("currency", [None, "CNY"], ids=["missing", "cny"])
def test_cn_stock_opening_currency_preserves_origin_and_gross_kelly(
    tmp_path, monkeypatch, capsys, delivery_host, currency,
):
    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=sdk, cn_currency=currency,
    )
    clock.at += timedelta(seconds=4)
    token, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, [], delivery_host, monkeypatch,
        formal_calendar_required=True, cn_calendar=cn_builtin_calendar(),
        code="SH.699998", market="CN", instrument_id="exact-CN-699998.SH",
        temperature="平",
    )
    report = frozen_report(root, DAY, "v03", RELEASE)
    [frozen] = report.selection["held_exits"]["rows"]
    evidence = root / "reports/_evidence" / DAY / "v03"
    [readback] = paper_exit.retained_exits(
        report.projection, report.selection, report.info, evidence,
    )
    initial = (0, 0, "—", "—", "—", "—")
    assert frozen["state"] == readback["state"] == "due"
    assert readback["origin"]["group"] == "Verified board group"
    assert readback["origin"]["currency"] == "CNY"
    place = sdk.place_order

    def sell_order(**params):
        status, orders = place(**params)
        orders[0]["order_id"] = "synthetic-currency-sell"
        return status, orders

    monkeypatch.setattr(sdk, "place_order", sell_order)
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    approve_current_held_exits(held_approval_service(tmp_path, root, clock))
    assert [(row["trd_side"], row["qty"]) for row in sdk.writes] == [
        ("BUY", 100), ("SELL", 100),
    ]
    assert report_kelly(root, evidence, report, clock.at)["metrics"][
        "Verified board group"
    ] == initial
    clock.at += timedelta(seconds=1)
    sdk.history.append(sdk.writes[-1] | {
        "order_id": "synthetic-currency-sell", "order_status": "FILLED_ALL",
        "dealt_qty": 100, "dealt_avg_price": "22",
    })
    sdk.positions = []
    for _ in range(2):
        clock.at += timedelta(seconds=1)
        assert call("reconcile", plan["id"]) == 0
        stats = report_kelly(root, evidence, report, clock.at)
        assert stats["metrics"]["Verified board group"] == (
            1, 1, "100.00%", "10.00%", "—", "—",
        )


@pytest.mark.parametrize("currency", ["USD", ""], ids=["conflict", "empty-string"])
def test_cn_stock_opening_source_rejects_non_cny_currency(
    tmp_path, monkeypatch, capsys, currency,
):
    from trend_v3 import kelly_report

    root, _, _, _, _ = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=BridgeOpenD())
    evidence = root / "reports/_evidence"
    with closing(sqlite3.connect(evidence / ".paper-entry/state.sqlite3")) as db:
        (body,) = db.execute("SELECT body FROM plans").fetchone()
    [line] = json.loads(body)["lines"]
    report = frozen_report(root, DAY, "v02", RELEASE)
    [source] = kelly_report.retained_bridge(
        report.projection, report.selection, report.info, evidence,
    )
    group, _, _ = kelly_report._opening_label(report, line, evidence)
    assert group == "Verified board group"
    monkeypatch.setattr(kelly_report, "retained_bridge",
                        lambda *_: [source | {"currency": currency}])
    with pytest.raises(ValueError, match="opening source is unverified"):
        kelly_report._opening_label(report, line, evidence)


def test_held_calendar_records_real_early_request_range():
    from trend_v3.paper_calendar import acquire_calendar, verified_calendars

    events = []
    at = datetime.fromisoformat("2026-11-22T14:00:00+08:00")

    def clock():
        events.append("clock")
        return at

    def quote(operation, **query):
        events.append("query")
        assert operation == "request_trading_days"
        assert query["end"] == "2026-11-22"
        return [{"time": "2026-11-20", "trade_date_type": "WHOLE"}]

    document = acquire_calendar(
        SimpleNamespace(planning_quote=quote), DAY, "v01", RELEASE,
        [{"code": "US.ABC", "market": "US"}], clock=clock,
    )
    assert events == ["clock", "query", "clock"]
    assert document["receipts"][0]["end"] == "2026-11-22"
    assert verified_calendars(
        document, DAY, "v01", RELEASE, datetime.fromisoformat(DAY+"T08:30:00+08:00")
    ) == {"US": None}


@pytest.mark.parametrize("case", [
    "loss", "win", "breakeven", "partial", "unknown", "origin", "retry",
])
def test_flat_round_counts_gross_without_deals_or_fees(
    tmp_path, monkeypatch, capsys, delivery_host, case,
):
    sdk = BridgeOpenD()
    funds = sdk.accinfo_query

    def account(**params):
        status, rows = funds(**params)
        rows[0]["total_assets"] = "100000" if case == "retry" else "400000"
        return status, rows

    monkeypatch.setattr(sdk, "accinfo_query", account)
    root, live, sdk, clock, call = open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=None if case == "retry" else sdk,
        shares=100 if case == "retry" else 400,
        entry_price="20" if case == "retry" else "43.69", retry_opening=case == "retry",
    )
    place = sdk.place_order

    def sell_order(**params):
        status, rows = place(**params)
        rows[0]["order_id"] = "paper-b"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", sell_order)
    clock.at += timedelta(seconds=4)
    use_calendar_response(sdk, monkeypatch)
    token, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, [], delivery_host, monkeypatch,
        calendar_sdk=sdk, code="US.ABC" if case == "retry" else "SH.699998",
        market="US" if case == "retry" else "CN",
        instrument_id="exact-US-ABC" if case == "retry" else "exact-CN-699998.SH",
        temperature="平", legacy_origin=True,
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    approve_current_held_exits(held_approval_service(tmp_path, root, clock))
    capsys.readouterr()
    buy, sell = sdk.writes[0], sdk.writes[-1]
    evidence = root / "reports/_evidence"
    with closing(sqlite3.connect(evidence / ".paper-entry/state.sqlite3")) as db:
        (body,) = db.execute(
            "SELECT body FROM plans WHERE id=?", (plan["id"],),
        ).fetchone()
        assert "opened_at" not in json.loads(body)["lines"][0]["origin"]
    report = frozen_report(root, DAY, "v03", RELEASE)
    before = clock.at
    clock.at += timedelta(seconds=1)
    price = {"win": "44.69", "breakeven": "43.69", "retry": "18.6"}.get(case, "42.41")
    sdk.history.append(sell | {
        "order_id": "paper-b",
        "order_status": "FILLED_PART" if case == "partial" else "FILLED_ALL",
        "dealt_qty": 200 if case == "partial" else 100 if case == "retry" else 400,
        "dealt_avg_price": price,
    })
    if case == "partial":
        sdk.positions = [sdk.positions[0] | {"qty": 200, "can_sell_qty": 200}]
    if case != "unknown":
        assert call("reconcile", plan["id"]) == 0
        capsys.readouterr()
    filled_at = clock.at
    clock.at += timedelta(seconds=1)
    if case != "partial":
        sdk.positions = []
    if case != "unknown":
        assert call("reconcile", plan["id"]) == 0
        capsys.readouterr()
    unflattened = report_kelly(root, evidence / DAY / "v03", report, filled_at)
    assert unflattened["metrics"]["Verified board group"][:2] == (0, 0)
    if case == "origin":
        database = evidence / ".paper-entry/state.sqlite3"
        with closing(sqlite3.connect(database)) as db, db:
            db.execute(
                "UPDATE attempts SET filled_notional='17477' WHERE token=?",
                (buy["remark"],),
            )
    assert not (root / "kelly-paper/paper-kelly.sqlite").exists()
    earlier = report_kelly(root, evidence / DAY / "v03", report, before)
    assert earlier["metrics"].get("Verified board group", (0, 0))[:2] == (0, 0)
    stats = report_kelly(root, evidence / DAY / "v03", report, clock.at)
    expected = {
        "retry": (1, 1, "0.00%", "-7.00%", "—", "—"),
        "loss": (1, 1, "0.00%", "-2.93%", "—", "—"),
        "win": (1, 1, "100.00%", "2.29%", "—", "—"),
        "breakeven": (1, 1, "0.00%", "0.00%", "—", "—"),
    }.get(case, (0, 0, "—", "—", "—", "—"))
    assert stats["metrics"]["Verified board group"] == expected
    assert stats["metrics"]["Unrelated class"] == (0, 0, "—", "—", "—", "—")
    assert len(sdk.writes) == (3 if case == "retry" else 2)


def test_gross_round_once_across_reports_and_fee_import(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    root, at = settle_stock_exit(
        tmp_path, monkeypatch, capsys, delivery_host, fee_delay=4,
    )
    evidence = root / "reports/_evidence" / DAY / "v03"
    info = json.loads((evidence / "report-verification.json").read_text())
    manifest = json.loads((evidence / "paper-display.json").read_text())
    display = paper_report.verified_display(root, info)
    report = frozen_report(root, DAY, "v03", RELEASE)
    # The saved flat proof predates the later fee import by four hours.
    before_fee = at - timedelta(hours=2)
    stats = report_kelly(root, evidence, report, before_fee)
    expected = (1, 1, "0.00%", "-7.00%", "—", "—")
    assert stats["metrics"]["Verified board group"] == expected
    assert paper_report.refresh_report(root, DAY, RELEASE, at + timedelta(seconds=1))
    assert paper_report.verified_display(root, info) == display
    assert paper_report.verified_display(root, info, manifest=manifest) == display
    next_day = at + timedelta(days=1)
    projection, reader, later = later_edition(
        tmp_path, root, next_day, "4" * 40, "v3.3",
    )
    assert paper_report.refresh_report(root, later["report_date"], "4" * 40, next_day)
    checked = paper_report.verified_display(root, later)
    assert checked == reader.read_bytes()
    assert "费前" in checked.decode()
    assert checked.count("费前亏损 140.00 USD".encode()) == 1
    assert b"<td>1</td><td>1</td><td>0.00%</td><td>-7.00%</td>" in checked
    later_source = frozen_report(root, later["report_date"], "v01", "4" * 40)
    legacy = paper_report.display_bytes(
        (projection.parent / "reader-original.html").read_bytes(), None,
        later["report_date"], "v01", with_kelly=True,
        kelly=report_kelly(
            root, projection.parent, later_source, next_day, gross=False,
        ),
        presentation="kelly-table-v3",
    )
    legacy_manifest = json.loads(
        (projection.parent / "paper-display.json").read_text()
    ) | {
        "presentation": "kelly-table-v3", "display_sha256": sha256(legacy).hexdigest(),
    }
    assert b"-143 USD" in legacy and b"-7.15%" in legacy
    assert (
        paper_report.verified_display(root, later, manifest=legacy_manifest) == legacy
    )
    historical_v4 = paper_report.display_bytes(
        (projection.parent / "reader-original.html").read_bytes(), None,
        later["report_date"], "v01", with_kelly=True,
        kelly=report_kelly(root, projection.parent, later_source, next_day),
        presentation="kelly-table-v4",
    )
    historical_manifest = legacy_manifest | {
        "presentation": "kelly-table-v4",
        "display_sha256": sha256(historical_v4).hexdigest(),
    }
    assert b"-140 USD" in historical_v4 and b"-143 USD" not in historical_v4
    assert paper_report.verified_display(
        root, later, manifest=historical_manifest,
    ) == historical_v4
    assert offline_verified_reader(
        projection, later["report_date"], "v01", later["projection_sha256"],
    ) == checked
    other_day = at + timedelta(days=2)
    _, _, other = later_edition(tmp_path, root, other_day, "5" * 40, "v8.0")
    assert paper_report.refresh_report(root, other["report_date"], "5" * 40, other_day)
    other_report = frozen_report(root, other["report_date"], "v01", "5" * 40)
    separate = report_kelly(root, projection.parent, other_report, other_day)
    assert separate["metrics"]["Verified board group"] == (0, 0, "—", "—", "—", "—")
    cohort = separate["held_exit_cohorts"]["Verified board group"][0]
    assert cohort["metrics"] == expected
    with closing(sqlite3.connect(root / "kelly-paper/paper-kelly.sqlite")) as db:
        assert db.execute("SELECT net_pnl FROM rounds").fetchall() == [("-143",)]


def test_standalone_completed_exit_displays_without_selection_held_exits(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    # P2-9: A verified same-day completed stock exit (with zero remaining open
    # positions and no held_exits rows in the new revision's selection) must still
    # surface in standalone_holdings status.
    root, settled_at = settle_stock_exit(tmp_path, monkeypatch, capsys, delivery_host)
    closed_day = settled_at.astimezone(
        __import__("trend_v3.paper_evidence", fromlist=["TAIPEI"]).TAIPEI
    ).date().isoformat()
    status = paper_report.stored_status(
        root,
        closed_day,
        settled_at,
        selection={"report_date": closed_day, "cutoff": settled_at.isoformat()},
        standalone_holdings=True,
        revision="v09",
    )
    assert status is not None
    exits = status.get("held_exits", [])
    assert len(exits) == 1
    assert exits[0]["code"] == "US.ABC"
    assert exits[0]["state"] == "filled"
    assert exits[0]["closed_at"] == closed_day
    assert exits[0]["filled"] == 100
    assert exits[0]["remaining"] == 0

    # Round-2 #9: When an empty same-revision plan arrives on closed_day, the
    # verified same-day completed exit MUST still be retained (not dropped!).
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    later = settled_at + timedelta(minutes=5)
    from trend_v3.paper_entry import fingerprint
    from trend_v3.paper_store import transaction

    plan_hash = sha256(b"empty-v09").hexdigest()
    empty_plan = {
        "id": "empty-v09-plan",
        "date": closed_day,
        "report_version": "v09",
        "report_hash": plan_hash,
        "owner": "owner",
        "session": "sess-v09",
        "lines": [],
        "skipped": [],
    }
    empty_plan["content_hash"] = fingerprint(
        {k: v for k, v in empty_plan.items() if k != "id"}
    )
    with transaction(database) as store:
        store.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            (empty_plan["id"], closed_day, json.dumps(empty_plan), later.isoformat()),
        )
        store.execute(
            "INSERT OR REPLACE INTO current_plan VALUES (?, ?)",
            (closed_day, empty_plan["id"]),
        )
    info_v09 = {
        "report_date": closed_day,
        "revision": "v09",
        "projection_sha256": "empty-",
        "selection_sha256": "v09",
    }
    status_with_plan = paper_report.stored_status(
        root,
        closed_day,
        later,
        info_v09,
        selection={"report_date": closed_day, "cutoff": later.isoformat()},
        standalone_holdings=True,
    )
    assert status_with_plan is not None
    plan_exits = status_with_plan.get("held_exits", [])
    assert len(plan_exits) == 1
    assert plan_exits[0]["code"] == "US.ABC"
    assert plan_exits[0]["state"] == "filled"
    assert plan_exits[0]["filled"] == 100


def test_first_render_keeps_completed_exit_with_prefilled_holdings(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    import importlib.util

    from test_manual_trade import SKILL, frozen_input

    from trend_v3.kelly_paper_source import FrozenReport
    from trend_v3.paper_evidence import TAIPEI
    from trend_v3.paper_store import retained_holdings

    root, settled_at = settle_stock_exit(tmp_path, monkeypatch, capsys, delivery_host)
    cutoff = settled_at.astimezone(TAIPEI)
    report_day = cutoff.date().isoformat()
    path, info, _ = frozen_input(tmp_path, report_day, revision="v09", cutoff=cutoff)
    projection = json.loads(path.read_bytes())
    selection = json.loads((path.parent / "selection-evidence.json").read_bytes())
    assert not selection.get("held_exits", {}).get("rows")
    kelly = report_kelly(
        root, path.parent, FrozenReport(projection, selection, info), cutoff,
    )

    renderer = SKILL / "render_report.py"
    monkeypatch.syspath_prepend(str(SKILL))
    spec = importlib.util.spec_from_file_location("held_exit_render", renderer)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    template = module.TEMPLATE_PATH.read_text(encoding="utf-8")
    without_observations = module.render(
        projection, template, report_revision="v09", kelly=kelly,
    )
    prefilled = {
        "schema": "trend-v3-paper-entry.v1",
        "date": report_day,
        "report_version": "v09",
        "results": [],
        "skipped": [],
        "holdings": retained_holdings(root, report_day, "v09", cutoff),
    }

    def simulation(html):
        return html.split('<section id="simulation"', 1)[1].split("</section>", 1)[0]

    baseline = simulation(without_observations)
    for text in ("US.ABC", "已平仓", "卖出 100 股"):
        assert text in baseline

    completed_exits = kelly["standalone_paper"]["held_exits"]
    for paper in (prefilled, prefilled | {"held_exits": completed_exits}):
        with_observations = module.render(
            projection | {"paper_entry": paper},
            template,
            report_revision="v09",
            kelly=kelly,
        )
        assert simulation(with_observations) == baseline


@pytest.mark.parametrize("expansion", ["after-reconcile", "before-reconcile"])
def test_cross_plan_stock_retry_retains_origin_for_next_report(
    tmp_path, monkeypatch, capsys, expansion,
):
    from copy import deepcopy

    from test_paper_crypto_exit import prepare_exits, publish_fixture

    from trend_v3 import paper_cli
    from trend_v3.paper_authority import latest_report
    from trend_v3.paper_entry import PaperEntry
    from trend_v3.paper_store import transaction

    root, _, sdk, clock, _ = open_stock(
        tmp_path, monkeypatch, capsys, retry_opening=True, expansion=expansion
    )
    assert [order["qty"] for order in sdk.writes] == [100, 60]
    clock.at = OPEN + timedelta(days=1, minutes=5)
    [held] = paper_exit.stock_origins(root, clock.at)
    origin = held["origin"]
    assert held["quantity"] == "100"
    fills = origin["open_fills"]
    assert sorted(fill["quantity"] for fill in fills.values()) == [40, 60]
    assert origin["open_fills"][origin["attempt"]].get("plan", origin["plan"]) == (
        origin["plan"]
    )
    [retry_token] = sorted(set(fills) - {origin["attempt"]})
    carried = fills[retry_token]
    assert carried["plan"] != origin["plan"] and carried["quantity"] == 60

    day = clock.at.date().isoformat()
    single_day = sdk.request_trading_days

    def calendar(**query):
        if query["start"] == query["end"]:
            return single_day(**query)
        return 0, [{"time": DAY, "trade_date_type": "WHOLE"}]

    monkeypatch.setattr(sdk, "request_trading_days", calendar)
    evidence = prepare_exits(
        root, clock.at, "v01",
        [{
            "code": "US.ABC", "market": "US", "instrument_type": "stock",
            "instrument_id": held["instrument_id"], "labels": ["危险信号"],
            "temperature": "热",
        }],
        calendar_sdk=sdk,
    )
    publish_fixture(tmp_path, evidence)
    artifacts = latest_report(root, day, RELEASE)
    [row] = paper_exit.retained_exits(*artifacts, evidence[-1])
    assert row["state"] == "due" and row["origin"] == origin, (row, evidence[0])
    mismatched = deepcopy(row)
    mismatched["origin"]["open_fills"][retry_token]["plan"] = origin["plan"]
    assert not paper_exit.retained_right_side(root, mismatched, clock.at, recorded=True)
    sdk.snapshot_time = f"{DAY} 16:00:00"
    broker = FutuPaperBroker(
        test_paper_entry.paper_settings(), sdk=sdk, clock=lambda: clock.at,
    )
    try:
        evidence_root = root / "reports/_evidence"
        service = PaperEntry(
            evidence_root / ".paper-entry/state.sqlite3", broker,
            test_paper_entry.session() | {"date": day},
        )
        plan = paper_cli.plan_report(service, artifacts, evidence_root, clock.at)
        with transaction(service.database) as store:
            stored, _ = service.current(store, plan["id"])
            [terms] = stored["lines"]
            assert paper_exit.same_round_available(store, terms)
            assert not paper_exit.same_round_available(
                store, terms | {"origin": mismatched["origin"]},
            )
    finally:
        broker.close()
    [line] = plan["lines"]
    assert (line["action"], line["quantity"]) == ("exit-long", 100)
