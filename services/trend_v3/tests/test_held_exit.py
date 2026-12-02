"""Synthetic held-stock round trips through the scheduled paper commands."""

import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from threading import Barrier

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
    frozen_bridge,
    private_input,
    tab_cli,
    tab_record,
    versioned_edition,
)

from trend_v3 import kelly_paper, paper_report
from trend_v3.kelly_paper_source import frozen_report
from trend_v3.kelly_report import offline_verified_reader, report_kelly

delivery_host = test_paper_entry.delivery_host


def open_stock(home, monkeypatch, capsys, *, retry_opening=False, cn_sdk=None):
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
        late=not cn,
    )
    sdk = cn_sdk if cn else PlanningOpenD()
    clock, call = tab_cli(home, monkeypatch, sdk, live, start=now)
    plan = json.loads(capsys.readouterr().out)
    assert [(row["code"], row["quantity"]) for row in plan["lines"]] == [
        (code, 100),
    ]
    clock.at += timedelta(seconds=1)
    tab_record(home, "assistant", plan["display"], clock.at, phase="final_answer")
    market_open = now.replace(hour=9, minute=30) if cn else OPEN
    clock.at = market_open + timedelta(seconds=1)
    sdk.snapshot_time = f"{DAY} 09:30:00"
    tab_record(home, "user", "只确认第1项", clock.at)
    assert call("approve", plan["id"]) == 0
    capsys.readouterr()
    (opening,) = sdk.writes
    sdk.history = [
        {
            **opening,
            "order_id": "paper-a",
            "order_status": "FILLED_ALL",
            "dealt_qty": 100,
            "dealt_avg_price": "20",
        }
    ]
    sdk.positions = [
        {
            "acc_id": 42,
            "code": code,
            "currency": currency,
            "qty": 100,
            "can_sell_qty": 100,
            "market_val": "2100",
            "nominal_price": "21",
            "cost_price": "20",
            "cost_price_valid": True,
        }
    ]
    if retry_opening:
        sdk.history[0].update(order_status="CANCELLED_PART", dealt_qty=40)
        sdk.positions[0].update(qty=40, can_sell_qty=40, market_val="840")
        clock.at += timedelta(seconds=1)
        assert call("reconcile", plan["id"]) == 0
        (partial,) = json.loads(capsys.readouterr().out)["results"]
        record = sdk.place_order

        def place(**params):
            status, orders = record(**params)
            orders[0]["order_id"] = "paper-retry"
            return status, orders

        monkeypatch.setattr(sdk, "place_order", place)
        clock.at += timedelta(seconds=1)
        tab_record(home, "user", partial["retry_reply"], clock.at)
        assert call("submit", plan["id"], "--retry-item", plan["lines"][0]["item"]) == 0
        capsys.readouterr()
        sdk.history.append(
            sdk.writes[-1]
            | {
                "order_id": "paper-retry",
                "order_status": "FILLED_ALL",
                "dealt_qty": 60,
                "dealt_avg_price": "20",
            }
        )
        sdk.positions[0].update(qty=100, can_sell_qty=100, market_val="2100")
    clock.at += timedelta(seconds=1)
    assert call("reconcile", plan["id"]) == 0
    (receipt,) = json.loads(capsys.readouterr().out)["results"]
    assert (receipt["state"], receipt["filled"]) == ("filled", 100)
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
    **changes,
):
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
        body=(old / "reader-original.html").read_bytes(),
    )
    edition = day_dir / "v03"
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
    private_input(edition, "reader-projection.json", projection)
    private_input(
        edition,
        "selection-draft.json",
        {
            "report_date": DAY,
            "revision": "v03",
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
    private_input(
        edition,
        "held-exit-observations.json",
        {
            "schema": "trend-v3-held-exit-observations/v1",
            "report_date": DAY,
            "revision": "v03",
            "cutoff": now.isoformat(),
            "source_release": RELEASE,
            "records": [
                {
                    "path": source.name,
                    "sha256": sha256(source.read_bytes()).hexdigest(),
                }
            ],
        },
    )
    (edition / "selection-evidence.json").unlink()
    (edition / "report-verification.json").unlink()
    binding = paper_report.prepare_report_evidence(root, DAY, "v03", RELEASE)
    private_input(
        edition,
        "report-verification.json",
        info
        | binding
        | {
            "cutoff": now.isoformat(),
        },
    )
    host_time(monkeypatch, lambda: now)
    assert (
        host.host_sync_once(home, DAY, NATIVE_LAUNCH, now.timestamp())["uploaded"]
        is True
    )
    notice = json.loads(
        (
            home / ".config/trend-animals/daily-state" / f"{DAY}.paper-handoff.json"
        ).read_bytes()
    )
    return notice["token"], boundary


@pytest.mark.parametrize("tags", [["危险信号"], ["右侧结束"], ["危险信号", "右侧结束"]])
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
        tags,
        delivery_host,
        monkeypatch,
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
    assert all(tag in plan["display"] for tag in tags)
    assert "平多" in plan["display"] and "开空" not in plan["display"]
    assert call("status") == 0
    capsys.readouterr()
    assert call("cycle", plan["id"]) == 2
    assert len(sdk.writes) == 1
    capsys.readouterr()
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    start = Barrier(2, timeout=5)

    def confirm():
        start.wait()
        return call("approve", plan["id"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(confirm) for _ in range(2)]
        assert sorted(task.result(timeout=10) for task in futures) == [0, 2]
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
        assert result == (2 if case in {"other-tab", "wrong-approval"} else 0)
        capsys.readouterr()
    assert [order["trd_side"] for order in sdk.writes] == ["BUY"]
    assert not (root / "kelly-paper/paper-kelly.sqlite").exists()


def settle_stock_exit(tmp_path, monkeypatch, capsys, delivery_host, *, fee_delay=0):
    root, live, sdk, clock, call = open_stock(tmp_path, monkeypatch, capsys)
    clock.at += timedelta(seconds=4)
    token, _ = publish_exit_edition(
        tmp_path,
        root,
        live,
        clock.at,
        ["危险信号"],
        delivery_host,
        monkeypatch,
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    assert len(plan["lines"]) == 1
    place_order = sdk.place_order

    def place(**params):
        status, rows = place_order(**params)
        if params["trd_side"] == "SELL":
            rows[0]["order_id"] = "paper-b"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", place)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    assert call("approve", plan["id"]) == 0
    capsys.readouterr()
    buy, sell = sdk.writes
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
        identity = dict(account_id="42", code="US.ABC")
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
                        (OPEN + timedelta(seconds=1)).isoformat(),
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
                    "account_market": "US",
                    "currency": "USD",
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
    assert resolved["metrics"]["Verified board group"][:4] == (1, 1, "0.00%", "-7.15%")
    assert (
        resolved["metrics"]["Unrelated class"] == earlier["metrics"]["Unrelated class"]
    )
    with closing(sqlite3.connect(evidence / ".paper-entry/state.sqlite3")) as db:
        events = db.execute(
            "SELECT body FROM exit_receipts WHERE token=? ORDER BY rowid",
            (sell["remark"],),
        ).fetchall()
    assert [
        (event["state"], event["filled"])
        for (body,) in events
        if (event := json.loads(body))
    ] == [
        ("active", 0),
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
    assert len(sdk.writes) == 2
    return root, clock.at


def test_partial_to_fee_settled_loss_updates_original_group_once(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
):
    settle_stock_exit(tmp_path, monkeypatch, capsys, delivery_host)


def later_edition(home, root, when, release, rule):
    report_day = when.date().isoformat()
    edition = root / "reports/_evidence" / report_day / "v01"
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
    path = private_input(edition, "reader-projection.json", projection)
    private_input(
        edition,
        "selection-draft.json",
        {
            "report_date": report_day,
            "revision": "v01",
            "cutoff": when.isoformat(),
            "source": {"commit": release},
        },
    )
    fees = private_input(edition, "fees.json", {})
    binding = paper_report.prepare_report_evidence(root, report_day, "v01", release)
    original = (
        '<section id="simulation"><h2>模拟盘持仓</h2></section>'
        '<section id="kelly"><h2>当前凯利胜率</h2><p class="positions-note">未接入</p>'
        "</section>"
    ).encode()
    reader = root / "reports" / f"{report_day}.html"
    paper_report.atomic_private(reader, original)
    info = binding | {
        "report_date": report_day,
        "revision": "v01",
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
    assert b"US.ABC" not in older and b"-143" not in older

    after = later + timedelta(seconds=1)
    assert paper_report.refresh_report(root, report_day, release, after)
    display = paper_report.verified_display(root, info)
    assert display == reader.read_bytes()
    assert display.count(b"-143 USD") == 1
    assert "纪律 v3.3" in display.decode()
    assert b"<td>1</td><td>1</td><td>0.00%</td><td>-7.15%</td>" in display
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
    assert b"<td>1</td><td>1</td><td>0.00%</td><td>-7.15%</td>" not in separate
    assert "纪律 v3.3" in separate.decode() and separate.count(b"-143 USD") == 1

    unknown_at = later + timedelta(days=2)
    path, _, unknown = later_edition(tmp_path, root, unknown_at, "6" * 40, None)
    unknown_day = unknown["report_date"]
    manifest = paper_report.refresh_report(root, unknown_day, "6" * 40, unknown_at)
    assert manifest
    checked = paper_report.verified_display(root, unknown)
    assert "平多统计纪律" not in checked.decode() and checked.count(b"-143 USD") == 1
    unknown_report = frozen_report(root, unknown_day, "v01", "6" * 40)
    unknown_stats = report_kelly(root, path.parent, unknown_report, unknown_at)
    assert unknown_stats["complete_samples"] is None
    assert "Verified board group" not in unknown_stats["metrics"]
    assert prior.read_bytes() == prior_bytes


@pytest.mark.parametrize("displayed_shares", [40, 0])
def test_a_share_published_exit_through_original_tab(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
    displayed_shares,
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
    clock.at += timedelta(seconds=4)
    token, boundary = publish_exit_edition(
        tmp_path,
        root,
        live,
        clock.at,
        ["右侧结束", "危险信号"],
        delivery_host,
        monkeypatch,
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
    assert "右侧结束" in plan["display"] and "危险信号" in plan["display"]
    assert "开空" not in plan["display"]
    assert call("approve", plan["id"]) == 2
    capsys.readouterr()

    def send(**params):
        sdk.writes.append(params)
        raise TimeoutError("synthetic lost acknowledgment")

    monkeypatch.setattr(sdk, "place_order", send)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    with monkeypatch.context() as market_break:
        market_break.setattr(
            sdk,
            "get_market_state",
            lambda *, code_list: (
                0,
                [{"code": code_list[0], "market_state": "CLOSED"}],
            ),
        )
        assert call("approve", plan["id"]) == 0
    closed = [json.loads(row) for row in capsys.readouterr().out.splitlines()]
    assert any(
        order["reason"] == "market_not_open"
        for event in closed
        for order in event.get("results", [])
    )
    assert len(sdk.writes) == 1
    clock.at = clock.at.replace(hour=13, minute=1, second=0)
    sdk.snapshot_time = f"{DAY} 13:01:00"
    assert call("approve", plan["id"]) == 2
    capsys.readouterr()
    assert len(sdk.writes) == 1
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    assert call("approve", plan["id"]) == 0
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
