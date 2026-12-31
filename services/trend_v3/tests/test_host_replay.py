import importlib.util
import json
import re
import sqlite3
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pytest

DAY = "2026-01-07"
AT = f"{DAY}T13:52+08:00"
CODE = "600001.SH"
BROKER_CODE = "SH.600001"
SERVICE = Path(__file__).resolve().parents[1]
ENTRY = SERVICE / "host/replay.py"


def module_at(name, filename):
    spec = importlib.util.spec_from_file_location(name, filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def parse():
    return module_at("replay_html_dom", SERVICE / "report_entry/html_dom.py").Parser


@pytest.fixture(scope="module")
def replay():
    if not ENTRY.is_file():
        return None
    return module_at("host_replay", ENTRY)


@pytest.fixture(autouse=True)
def no_subprocess(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("replay unit tests must not launch a subprocess")

    monkeypatch.setattr("subprocess.Popen", forbidden)


def reader(*lines):
    return (
        '<section id="short"><details class="class-row">'
        '<span class="class-name">甲类</span>'
        '<div class="entry-positive"><h4 class="reader-name">'
        '600001.SH <span>· 甲股</span></h4></div>'
        "</details></section>"
        '<section id="long"><details class="class-row">'
        '<span class="class-name">乙类</span>'
        "</details></section>" + "".join(f"<p>{line}</p>" for line in lines)
    )


def point(at=AT, **overrides):
    return {
        "at": at,
        "publish": "published",
        "completed": ["甲类"],
        "submissions": [],
        "text": ["甲类", "乙类"],
        "plan": {"display_synced": True},
    } | overrides


def report_case(**fields):
    return {
        "id": "C1",
        "title": "合成用例",
        "issue": 754,
        "day": DAY,
        "checks": [{"at": AT, **fields}],
    }


def test_n1_compare_tracks_transient_and_ordered_changes(replay):
    assert replay is not None, "offline replay comparison entry point is missing"
    previous_day = "2026-01-06"
    observed = [
        f"{previous_day}T16:59:21+08:00",
        f"{previous_day}T17:01:42+08:00",
        f"{previous_day}T17:05:10+08:00",
    ]
    schedule = replay.schedule(DAY, map(datetime.fromisoformat, observed))
    checkpoints = [at.isoformat(timespec="minutes") for at in schedule]
    assert checkpoints == [
        f"{previous_day}T{time}+08:00"
        for time in ("17:00", "17:02", "17:06", "17:44", "17:46", "17:50")
    ]
    plan_times = {
        at.isoformat(timespec="minutes"): check.isoformat(timespec="minutes")
        for at, check in schedule.items()
    }
    assert plan_times[f"{previous_day}T17:02+08:00"] == f"{previous_day}T17:03+08:00"
    assert plan_times[f"{previous_day}T17:50+08:00"] == f"{previous_day}T17:51+08:00"

    times = [f"{DAY}T13:{minute}+08:00" for minute in ("50", "52", "54", "56", "58")]
    left = [
        point(at, text=["甲", "乙", "乙", "行情截至 2026-01-06"], candidates=[CODE])
        for at in times
    ]
    right = deepcopy(left)
    for row in right[1:3]:
        row.update(
            completed=["乙类"], text=["乙", "甲", "行情截至 2026-01-07"], candidates=[]
        )
    right[-1]["completed"] = []
    summary = "\n".join(replay.compare(left, right))
    assert times[0] not in summary and times[3] not in summary
    assert all(at in summary for at in (times[1], times[2], times[-1]))
    assert summary.count("candidates") == 1
    assert "-乙" in summary and "+乙" in summary
    assert "-行情截至 2026-01-06" in summary and "+行情截至 2026-01-07" in summary


def test_n2_equal_report_ignores_only_edition_and_cutoff(replay, parse):
    assert replay is not None, "offline replay report comparison is missing"
    one = replay.reader_view(
        reader(f"日报 {DAY} v04", f"截至 {AT}", "行情截至 2026-01-06"), parse
    )
    two = replay.reader_view(
        reader(f"日报 {DAY} v05", f"截至 {DAY}T13:56+08:00", "行情截至 2026-01-06"),
        parse,
    )
    assert one["text"] == two["text"]
    assert "行情截至 2026-01-06" in one["text"]
    left = [point(**one)]
    right = [point(**two)]
    assert "No differences" in "\n".join(replay.compare(left, right))


def test_n3_incomplete_takes_precedence(replay, monkeypatch):
    assert replay is not None, "offline replay completeness check is missing"
    ok = point(submissions=[{"group": "甲类", "status": "complete", "accepted": True}])
    for field, value, reason in [
        ("errors", ["collection command exited 1"], "collection command"),
        ("errors", ["missing original submission"], "missing original"),
        ("errors", ["missing frame"], "missing frame"),
        (
            "submissions",
            [{"group": "甲类", "status": "unverified", "accepted": False}],
            "accepted",
        ),
        ("publish", "failed", "publication"),
        ("plan", {"error": "inspection failed"}, "inspection failed"),
        ("plan", {"wave_ready": True, "display_synced": False}, "display_synced"),
        ("text", [], "report"),
    ]:
        errors = replay.incomplete([ok | {field: value}], expected=[AT])
        assert any(reason in error for error in errors), (field, errors)
        assert replay.exit_code(["case failed"], errors) == 2
    assert replay.incomplete([ok], expected=[AT]) == []
    assert (
        replay.incomplete(
            [point(f"{DAY}T13:50+08:00", publish="no_capture", text=[]), ok]
        )
        == []
    )
    assert replay.incomplete([ok, point(publish="no_capture", text=[])])
    missing_at = f"{DAY}T13:54+08:00"
    case = report_case(completed=["甲类"])
    trade = {"at": missing_at, "codes": [CODE], "quantity": 2000}
    for expected in ([missing_at], replay.case_times([case | {"trade": trade}])):
        errors = replay.incomplete([ok], expected=expected)
        assert missing_at in str(errors)
        assert replay.exit_code([], errors) == 2
    assert replay.exit_code([], replay.incomplete([ok], other=[point("lost")])) == 2
    assert replay.exit_code([], replay.incomplete([ok], returncode=3)) == 2

    checkpoints = [
        ok | dict(record_hours=["06T16", "06T19", "07T15"], frame_time_replacements=2),
        point(f"{DAY}T13:54+08:00", frame_time_replacements=1),
    ]
    monkeypatch.setattr(replay, "isolated_run", lambda *args: (checkpoints, 0, 0.0, []))
    report, _, _ = replay.run_batch(
        ENTRY, ENTRY.parent, ENTRY.parent, ENTRY.parent, [DAY],
        {"head": "head", "base": "base"}, [], None,
    )
    assert [line for line in report if "Hours without records" in line] == [
        f"{DAY}: Hours without records: 06T17-06T18, 06T20-07T14; "
        "Frames with substituted time: 3"
    ]


@pytest.mark.parametrize(
    ("mode", "status", "completed", "journal_complete", "expected_code"),
    [
        pytest.param("case", "complete", False, True, 1, id="case-failure"),
        pytest.param("case", "class_pending", False, True, 0, id="pending-class"),
        pytest.param("case", "complete", True, True, 0, id="complete-class"),
        pytest.param("compare", "complete", False, True, 0, id="complete-compare"),
        pytest.param("compare", "complete", False, False, 2, id="incomplete-compare"),
    ],
)
def test_n3_complete_receipt_requires_class_complete_at_submission(
    replay, monkeypatch, tmp_path, capsys, mode, status, completed, journal_complete,
    expected_code,
):
    import sys
    import tempfile

    observed = f"{DAY}T13:55:33+08:00"
    late_at = f"{DAY}T13:56+08:00"
    receipt = {
        "at": observed, "group": "甲类", "status": status, "accepted": True,
        "completed": completed,
        "gaps": [] if completed else [{"reason": "missing_date_proof_on_signal"}],
    }
    script = tmp_path / "repo/services/trend_v3/host/replay.py"
    script.parent.mkdir(parents=True)
    script.with_name("replay_cases.json").write_text(json.dumps({
        "cases": [report_case(completed=["甲类"])],
    }))

    def isolated(_repo, _run, _source, _input, side, *_args):
        result = receipt
        if mode == "compare" and side == "head":
            result = receipt | {"status": "class_pending"}
        journal = [
            {"schedule": [AT, late_at]}, point(record_hours=["07T13"]),
            point(late_at, completed=["甲类"], submissions=[result]),
        ]
        if journal_complete or side == "head":
            journal.append({"complete": True})
        points, errors = replay.read_checkpoints(journal)
        return points, 0, 0.0, errors

    args = (["--compare", "base", "--day", DAY] if mode == "compare"
            else ["--fixtures", "--case", "C1"])
    monkeypatch.setattr(replay, "__file__", str(script))
    monkeypatch.setattr(replay, "isolated_run", isolated)
    monkeypatch.setattr(
        replay, "git",
        lambda _repo, command, *_: "" if command == "status" else "a" * 40,
    )
    monkeypatch.setattr(replay.os, "umask", lambda _: 0o77)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", [str(script), *args])
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    assert replay.main() == expected_code
    output = capsys.readouterr().out
    if mode == "case" and expected_code == 1:
        assert "C1: FAIL" in output and "INCOMPLETE" not in output
        assert f"FAIL C1 {observed} 甲类:" in output
        assert "missing_date_proof_on_signal" in output
    elif mode == "case":
        assert "C1: PASS" in output
    elif journal_complete:
        assert "No differences" in output and "INCOMPLETE" not in output
    else:
        assert f"INCOMPLETE {DAY} base: Missing completion marker" in output


def test_n3_journal_requires_every_checkpoint_and_completion(replay, monkeypatch):
    times = [AT, f"{DAY}T14:36+08:00", f"{DAY}T14:58+08:00"]
    checkpoints = [
        point(at, record_hours=["07T13"], submissions=[
            {"group": "甲类", "status": "complete", "accepted": True}
        ])
        for at in times
    ]
    start, end = {"schedule": times}, {"complete": True}
    whole = [start, *checkpoints, end]
    assert replay.read_checkpoints(whole) == (checkpoints, [])
    def run_journal(journal):
        points, errors = replay.read_checkpoints(journal)
        return points, 0, 0.0, errors

    for journal, missing in (
        ([start, checkpoints[0], checkpoints[2], end], times[1]),
        ([start, *checkpoints[:2], end], times[2]),
        (whole[1:], "schedule"),
        (whole[:-1], "completion"),
    ):
        result = run_journal(journal)
        monkeypatch.setattr(replay, "isolated_run", lambda *args: result)
        report, failures, errors = replay.run_batch(
            ENTRY, ENTRY.parent, ENTRY.parent, ENTRY.parent, [DAY],
            {"head": "head", "base": "base"}, [], None,
        )
        assert replay.exit_code(failures, errors) == 2
        for side in ("head", "base"):
            label = f"{DAY} {side}:"
            assert any(label in error and missing in error for error in errors)
        assert "No differences" not in report


def test_n3_incomplete_comparison_keeps_known_differences(replay, monkeypatch):
    base = point(record_hours=["07T13"])
    head = base | {
        "submissions": [{"group": "甲类", "status": "complete", "accepted": True}]
    }
    sides = {"head": [head], "base": [base]}
    monkeypatch.setattr(
        replay, "isolated_run", lambda *args: (sides[args[4]], 0, 0.0, [])
    )
    report, failures, errors = replay.run_batch(
        ENTRY, ENTRY.parent, ENTRY.parent, ENTRY.parent, [DAY],
        {"head": "head", "base": "base"}, [], None,
    )
    assert replay.exit_code(failures, errors) == 2
    assert "No differences" not in report
    head["text"] = ["changed reader text"]
    sides["head"].insert(0, point(f"{DAY}T13:50+08:00", record_hours=["07T13"]))
    report, _, _ = replay.run_batch(
        ENTRY, ENTRY.parent, ENTRY.parent, ENTRY.parent, [DAY],
        {"head": "head", "base": "base"}, [], None,
    )
    assert "+changed reader text" in report


def test_n4_match_original_by_fields_then_write_order(replay):
    assert replay is not None, "offline replay submission matcher is missing"
    record = {
        "observed_at": AT,
        "source": "test-board",
        "rows": [2],
        "page_timestamp": AT,
        "target_evidence": {"甲类": {}},
    }
    weak = {k: v for k, v in record.items() if k != "target_evidence"} | {"rows": [1]}
    strong = {k: v for k, v in record.items() if k != "target_evidence"}
    last = strong | {"sample": "last"}
    match = replay.match_submission
    assert match("board_observations", record, [strong]) == strong
    assert match("board_observations", record, [strong, weak]) == strong
    assert match("board_observations", record, [strong, weak, last]) == last
    for unexpected in (
        strong | {"source": "other"},
        strong | {"group": "乙类"},
        strong | {"observed_at": f"{DAY}T13:51+08:00"},
    ):
        assert match("board_observations", record, [unexpected]) is None
    assert replay.capture_options("board_observations", record) == [
        "--builtin-calendars"
    ]
    assert replay.capture_options("member_observations", record) == []


def test_n5_case_checks_require_complete_inventory_and_panel_placement(replay, parse):
    assert replay is not None, "offline replay case evaluator is missing"
    source = reader("行情截至 2026-01-06")
    position = '<section id="simulation"><details class="class-row">'
    position += (
        '<span class="class-name">甲类</span><h4 class="reader-name">600001.SH</h4>'
    )
    position += '</details></section><section id="kelly">乙类 600001.SH</section>'
    plan = {
        "lines": [{"instrument_id": CODE}],
        "skipped": [
            {"instrument_id": "600002.SH", "reason": "broker_disconnected"},
            {"instrument_id": "600003.SH", "reason": "paper_market_facts_unavailable"},
            {"instrument_id": "600004.SH", "reason": "wave_not_ready"},
            {"instrument_id": "600005.SH", "reason": "observation_unverified"},
        ],
    }
    candidates, blocked = replay.plan_candidates(plan)
    assert candidates == [CODE]
    assert blocked == [
        ["600002.SH", "broker_disconnected"],
        ["600003.SH", "paper_market_facts_unavailable"],
        ["600004.SH", "wave_not_ready"],
        ["600005.SH", "observation_unverified"],
    ]
    fields = {
        "completed": ["甲类"],
        "completed_has": ["甲类"],
        "seats": {"short": ["甲类"], "long": ["乙类"]},
        "openable": {"甲类": [CODE]},
        "candidates": candidates,
    }
    case = report_case(**fields)
    checkpoint = point(
        **replay.reader_view(source + position, parse), candidates=candidates
    )
    assert replay.load_cases({"cases": [case]}) == [case]
    checked_in = json.loads((ENTRY.parent / "replay_cases.json").read_text())
    assert {row["id"] for row in replay.load_cases(checked_in)} == {
        "C1",
        "C2",
        "C3",
        "C4",
        "C5",
        "C6",
        "C7",
        "E1",
        "E2-long",
        "E2-short",
        "E3",
        "E4",
        "E5",
    }
    assert replay.check_case(case, [checkpoint]) == []
    for key, variants in {
        "completed": [[], ["甲类", "乙类"]],
        "seats": [
            {"short": [], "long": ["乙类"]},
            {"short": ["甲类", "乙类"], "long": ["乙类"]},
        ],
        "openable": [{"甲类": []}, {"甲类": [CODE, "600002.SH"]}, {}],
        "candidates": [candidates[1:], candidates + ["600004.SH"]],
    }.items():
        for variant in variants:
            failures = replay.check_case(case, [checkpoint | {key: variant}])
            assert failures and AT in str(failures)
            assert replay.exit_code(failures, []) == 1
    assert replay.exit_code([], []) == 0
    only_target = report_case(completed_has=["甲类"])
    assert (
        replay.check_case(only_target, [checkpoint | {"completed": ["甲类", "乙类"]}])
        == []
    )
    assert replay.check_case(only_target, [checkpoint | {"completed": ["乙类"]}])
    watch_only = report_case(text_has=["乙类"], not_openable=["600002.SH"])
    assert replay.load_cases({"cases": [watch_only]}) == [watch_only]
    assert replay.check_case(watch_only, [checkpoint]) == []
    assert replay.check_case(watch_only, [checkpoint | {"text": ["甲类"]}])
    assert replay.check_case(
        watch_only, [checkpoint | {"openable": {"乙类": ["600002.SH"]}}],
    )
    risk = "600002.SH"
    only_watch = report_case(watch_only=[risk])
    assert replay.load_cases({"cases": [only_watch]}) == [only_watch]
    assert replay.check_case(only_watch, [checkpoint | {
        "visible": [risk], "approve_buttons": [],
    }]) == []
    assert replay.check_case(only_watch, [checkpoint | {
        "visible": [], "approve_buttons": [],
    }])
    assert replay.check_case(only_watch, [checkpoint | {
        "visible": [risk], "approve_buttons": ["SH.600002"],
    }])
    for html in (
        position,
        "",
        source.replace("entry-positive", "entry-watch") + position,
    ):
        assert replay.check_case(case, [checkpoint | replay.reader_view(html, parse)])
    fixture_case = case | {"fixture_only": False}
    assert replay.load_cases({"cases": [fixture_case]}) == [fixture_case]
    for invalid in (
        [],
        [report_case(unknown=[])],
        [report_case()],
        [case | {"checks": []}],
        [case | {"fixture_only": "true"}],
        [case | {"fixture_only": 1}],
        [case | {"fixture_only": None}],
    ):
        with pytest.raises(ValueError):
            replay.load_cases({"cases": invalid})


def test_n6_trade_grading_uses_independent_quantity_and_durable_receipts(replay):
    assert replay is not None, "offline replay trade evaluator is missing"
    trade = {"at": AT, "codes": [CODE], "quantity": 2000}
    good = {
        "plan": [[CODE, BROKER_CODE, 2000, True]],
        "reader": {"openable": [CODE], "items": [BROKER_CODE]},
        "card": [
            [BROKER_CODE, "approve", "【同意】"], [BROKER_CODE, "deny", "【拒绝】"],
        ],
        "before_clicks": 0,
        "approvals": [["ok", False]],
        "orders": [[BROKER_CODE, 2000, "BUY", "SIMULATE", "fake-1"]],
        "duplicates": [["ok", True]],
        "after_duplicate": 1,
        "after_dispatch": 1,
        "pending": [],
        "ledger": [[CODE, "filled", 2000, "fake-1", AT]],
        "display": [[CODE, "全部成交"]],
        "display_synced": True,
        "denied": [],
        "holdings": ["600001"],
    }
    assert replay.check_trade(trade, good) is None
    wrong_code = good | {
        "plan": [[CODE, "SH.600002", 2000, True]],
        "orders": [["SH.600002", 2000, "BUY", "SIMULATE", "fake-2"]],
        "ledger": [[CODE, "filled", 2000, "fake-2", AT]],
    }
    failure = replay.check_trade(trade, wrong_code)
    assert failure and failure[0] == "plan"
    with pytest.raises(ValueError, match="A-share"):
        replay.check_trade(trade | {"codes": ["600001.HK"]}, good)
    smaller = {
        "plan": [[CODE, BROKER_CODE, 1000, True]],
        "orders": [[BROKER_CODE, 1000, "BUY", "SIMULATE", "fake-1"]],
        "ledger": [[CODE, "filled", 1000, "fake-1", AT]],
    }
    for step, changes in [
        ("reader", {"reader": good["reader"] | {"openable": []}}),
        ("reader", {"reader": good["reader"] | {"items": []}}),
        ("card", {"card": good["card"][:1]}),
        ("card", {"before_clicks": 1}),
        ("order", {"orders": []}),
        ("order", {"orders": good["orders"] * 2}),
        ("plan", smaller),
        ("fill", {"ledger": [[CODE, "active", 0, "fake-1", None]]}),
        ("fill", {"ledger": [[CODE, "filled", 2000, "fake-1", None]]}),
        ("fill", {"ledger": [[CODE, "filled", 2000, "other", AT]]}),
        ("duplicate", {"duplicates": [["error: failed", False]]}),
        ("duplicate", {"error": ["duplicate", "approve raised"]}),
        (
            "approval",
            {
                "approvals": [["failed", False]],
                "error": ["duplicate", "approve raised"],
            },
        ),
        ("duplicate", {"after_dispatch": 2}),
        ("order", {"orders": [[BROKER_CODE, 2000, "BUY", "REAL", "fake-1"]]}),
        ("approval", {"approvals": [["ok", True]]}),
        ("report", {"display_synced": False}),
        ("report", {"holdings": []}),
    ]:
        failure = replay.check_trade(trade, good | changes)
        assert failure and failure[0] == step


def test_trade_grading_requires_a_durable_denial_without_order_or_holding(replay):
    trade = {"at": AT, "codes": [CODE], "quantity": 2000, "deny": [CODE]}
    actual = {
        "plan": [[CODE, BROKER_CODE, 2000, True]],
        "reader": {"openable": [CODE], "items": [BROKER_CODE]},
        "card": [
            [BROKER_CODE, "approve", "【同意】"], [BROKER_CODE, "deny", "【拒绝】"],
        ],
        "before_clicks": 0,
        "approvals": [["ok", False]], "duplicates": [],
        "after_duplicate": 0, "after_dispatch": 0,
        "pending": [], "ledger": [], "display": [], "display_synced": True,
        "denied": [CODE], "holdings": [],
    }
    assert replay.check_trade(trade, actual) is None
    for step, changes in [
        ("order", {"orders": [[BROKER_CODE, 2000, "BUY", "SIMULATE", "fake-1"]]}),
        ("fill", {"ledger": [[CODE, "filled", 2000, "fake-1", AT]]}),
        ("report", {"denied": []}),
        ("report", {"holdings": ["600001"]}),
    ]:
        assert replay.check_trade(trade, actual | changes)[0] == step


@pytest.mark.parametrize("deny", [[CODE], [], ["600002.SH"], CODE, None])
def test_trade_case_accepts_only_a_deny_list_of_planned_codes(replay, deny):
    case = report_case(completed=["甲类"]) | {
        "trade": {"at": AT, "codes": [CODE], "quantity": 2000, "deny": deny},
    }
    if deny in ([CODE], []):
        assert replay.load_cases({"cases": [case]}) == [case]
    else:
        with pytest.raises(ValueError, match="Invalid trade"):
            replay.load_cases({"cases": [case]})


def test_n6_trade_stops_on_first_unverified_display(replay, monkeypatch, tmp_path):
    from trend_v3 import paper_approval

    initial = {"plan_id": "plan", "revision": "v01", "wave_ready": True, "items": [
        {"item_id": "one", "approve_token": "token", "issued_at": AT, "expires_at": AT}
    ]}
    reports = iter([
        initial | {"display_synced": False},
        initial | {"display_synced": True, "items": []},
    ])
    calls = []
    database = tmp_path / "state.sqlite3"

    class Approval:
        def __init__(self, *args, **kwargs):
            pass

        def inspect_report(self, day):
            calls.append(day)
            return next(reports)

        def _current(self, day):
            return [{"lines": [{"item": "one", "instrument_id": CODE,
                                "code": BROKER_CODE, "quantity": 2000}]}]

        def decide(self, **kwargs):
            return {"status": "ok"}

        def dispatch_due_openings(self, day):
            pass

        def reconcile_active_orders(self, day):
            with closing(sqlite3.connect(database)) as db:
                db.execute(
                    "CREATE TABLE attempts (item, state, filled, order_id, reconciled)"
                )

        def pending_receipt_days(self):
            return []

    monkeypatch.setattr(paper_approval, "ApprovalService", Approval)
    trade = {"at": AT, "codes": [CODE], "quantity": 2000}
    actual = replay.trade_day(
        None, None, DAY, datetime.fromisoformat(AT), database, trade, None,
    )
    assert "display_synced" in actual.get("incomplete", "")
    assert calls == [DAY]

    checkpoint = point(
        record_hours=["07T13"],
        trades={"C1": actual},
        candidates=[CODE],
        submissions=[
            {"group": "甲类", "status": "complete", "accepted": True,
             "completed": True},
        ],
    )
    result = ([checkpoint], 0, 0.0, [])
    monkeypatch.setattr(replay, "isolated_run", lambda *args: result)
    cases = [
        report_case(completed=["甲类"]) | {"trade": trade},
        report_case(candidates=[CODE]) | {"id": "C4"},
    ]
    args = (
        ENTRY, ENTRY.parent, ENTRY.parent, ENTRY.parent, [DAY], {"head": "head"},
        cases, None,
    )
    report, failures, errors = replay.run_batch(*args)
    assert not failures and replay.exit_code(failures, errors) == 2
    assert "C1: INCOMPLETE" in report
    assert "C4: PASS" in report
    assert any("initial trade display_synced" in error for error in errors)

    checkpoint["errors"] = ["daily capture incomplete"]
    report, _, _ = replay.run_batch(*args)
    assert "C1: INCOMPLETE" in report and "C4: INCOMPLETE" in report

    for report in (
        {"wave_ready": True, "plan_id": None},
        initial | {"wave_ready": False, "display_synced": False},
    ):
        reports = iter([report])
        empty = replay.trade_day(
            None, None, DAY, datetime.fromisoformat(AT), database, trade, None,
        )
        assert "incomplete" not in empty
        assert replay.check_trade(trade, empty)[0] == "plan"


@pytest.mark.parametrize("unexpected_attempt", [True, False])
def test_trade_ledger_rejects_unplanned_attempts_created_after_clicks(
    replay, parse, monkeypatch, tmp_path, unexpected_attempt,
):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from trend_v3 import feishu_ws, interactive_notify, paper_approval

    monkeypatch.syspath_prepend(str(ENTRY.parent))
    import replay_held

    database = tmp_path / "state.sqlite3"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE current_plan (report_day)")
        db.execute(
            "CREATE TABLE attempts (token, item, state, filled, order_id, reconciled)",
        )
        db.execute("INSERT INTO attempts VALUES ('old', 'held', 'filled', 1, '1', 1)")
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / f"{DAY}.html").write_text(reader())

    class Approval:
        def __init__(self, *args, **kwargs):
            pass

        def inspect_report(self, day):
            return {"display_synced": True, "wave_ready": True, "items": [{
                "code": BROKER_CODE, "item_id": "one", "state": "filled",
                "state_text": "全部成交",
            }]}

        def _current(self, day):
            return [{"lines": [{"item": "one", "instrument_id": CODE,
                                "code": BROKER_CODE, "quantity": 2000}]}]

        def dispatch_due_openings(self, day):
            with closing(sqlite3.connect(database)) as db, db:
                db.execute(
                    "INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?)",
                    ("expected", "one", "filled", 2000, "2", 1),
                )
                if unexpected_attempt:
                    db.execute(
                        "INSERT INTO attempts VALUES (?, ?, ?, ?, ?, ?)",
                        ("unexpected", "unplanned", "unknown", None, None, 0),
                    )

        def reconcile_active_orders(self, day):
            return []

        def pending_receipt_days(self):
            return []

    monkeypatch.setattr(paper_approval, "ApprovalService", Approval)
    monkeypatch.setattr(feishu_ws, "FeishuCardActionHandler", lambda *_: nullcontext())
    monkeypatch.setattr(replay_held, "configure_feishu", lambda _: None)
    notifier = SimpleNamespace(notify_if_needed=lambda *_a, **_kw: None)
    monkeypatch.setattr(
        interactive_notify, "FeishuReportNotifier", lambda *_a, **_kw: notifier,
    )
    actual = replay.trade_day(
        SimpleNamespace(data_root=tmp_path), None, DAY, datetime.fromisoformat(AT),
        database, {"codes": [CODE], "quantity": 2000, "pending_exit_codes": []}, parse,
    )
    if unexpected_attempt:
        assert actual["error"] == ["fill", "KeyError: 'unplanned'"]
    else:
        assert not actual.get("error"), actual
        assert actual["ledger"] == [[CODE, "filled", 2000, "2", 1]]


def test_n7_fake_sdk_round_trips_through_real_futu_adapter(replay):
    from trend_v3.paper_futu import FutuPaperBroker

    assert replay is not None, "offline replay fake SDK is missing"
    clock = lambda: datetime.fromisoformat(AT)  # noqa: E731
    sdk = replay.FakeSDK(clock)
    broker = FutuPaperBroker(replay.FUTU_CONFIG, sdk=sdk, clock=clock)
    assert len(replay.FUTU_CONFIG["accounts"]) == 1
    (account,) = replay.FUTU_CONFIG["accounts"]
    snapshot = broker.snapshot()[account]
    assert snapshot["available"] == 1_000_000 and snapshot["positions"] == []
    line = {
        "account": account,
        "account_identity": snapshot["identity"],
        "market": "SH",
        "product": "stock",
        "currency": "CNY",
        "direction": "long",
        "multiplier": "1",
        "order_type": "MARKET",
        "code": BROKER_CODE,
        "session_date": DAY,
        "closes_at": AT,
    }
    order = broker.place_market(line, 2000, "test-token")
    assert (order["state"], order["filled"]) == ("filled", 2000)
    assert broker.find_order(line, "test-token", order["id"], 2000) == order
    assert broker.snapshot()[account]["positions"]
    assert broker.capacity(line | {"reference_price": "10"}) == 100000
    methods = (
        sdk.accinfo_query, sdk.position_list_query, sdk.order_list_query,
        sdk.history_order_list_query, sdk.acctradinginfo_query, sdk.place_order,
    )
    for method in methods:
        for account_id, env in ((43, "SIMULATE"), (42, "REAL")):
            with pytest.raises(ValueError, match="simulation account"):
                method(acc_id=account_id, trd_env=env, code=BROKER_CODE, qty=2000)
    rows = broker.planning_quote(
        "request_trading_days", code=BROKER_CODE, start="2026-01-06", end="2026-01-06"
    )
    assert rows == [{"time": "2026-01-06", "trade_date_type": "WHOLE"}]
    with pytest.raises(ValueError, match="stock|market"):
        broker.planning_quote("get_market_snapshot", code_list=["US.TEST"])


def test_n8_freeze_discovery_plan_pointer_scope_and_owned_cleanup(replay, tmp_path):
    assert replay is not None, "offline replay snapshot tools are missing"
    older, newer = "2026-01-06", "2026-01-08"
    config, source, root = (tmp_path / name for name in ("config", "source", "replay"))
    state = config / "daily-state"
    inbox = source / "reports/_evidence" / DAY / "inbox"
    state.mkdir(parents=True)
    inbox.mkdir(parents=True)
    (state / f"{DAY}.launch.json").write_text(json.dumps({"launch": "synthetic"}))
    now = datetime.fromisoformat(f"{DAY}T16:00+08:00")

    def copy(source, destination):
        from shutil import copytree

        copytree(source, destination, dirs_exist_ok=True)

    with pytest.raises(ValueError, match="original"):
        replay.freeze_day(root, config, source, DAY, now, copy)
    (inbox / "submit.json").write_text(json.dumps({"observed_at": AT, "rows": [{}]}))
    with pytest.raises(ValueError, match="ended"):
        replay.freeze_day(root, config, source, DAY, datetime.fromisoformat(AT), copy)
    frozen = replay.freeze_day(root, config, source, DAY, now, copy)
    assert replay.replay_days(root) == [DAY]
    assert frozen.stat().st_mode & 0o777 == 0o700
    assert (frozen / "reports/_evidence" / DAY / "inbox/submit.json").is_file()
    with pytest.raises(FileExistsError):
        replay.freeze_day(root, config, source, DAY, now, copy)

    ledger = tmp_path / "plans.sqlite3"
    with closing(sqlite3.connect(ledger)) as db, db:
        db.execute("CREATE TABLE current_plan (report_day TEXT)")
        db.executemany(
            "INSERT INTO current_plan VALUES (?)", [(older,), (DAY,), (newer,)]
        )
        db.execute("CREATE TABLE plans (id TEXT)")
        db.execute("INSERT INTO plans VALUES ('historical')")
    replay.clear_current_plans(ledger, DAY)
    with closing(sqlite3.connect(ledger)) as db:
        assert db.execute("SELECT report_day FROM current_plan").fetchall() == [
            (older,)
        ]
        assert db.execute("SELECT id FROM plans").fetchall() == [("historical",)]
    owned = tmp_path / "owned"
    owned.mkdir()
    link = owned / "alias"
    link.hardlink_to(ledger)
    owned.chmod(0o500)
    before = ledger.stat().st_mode
    replay.cleanup(owned)
    assert not owned.exists() and ledger.stat().st_mode == before and frozen.exists()


def test_fixture_export_round_trips_and_requires_all_originals(
    replay, monkeypatch, tmp_path,
):
    from trend_v3 import daily_class_store

    saved = tmp_path / "frozen"
    evidence = saved / "reports/_evidence" / DAY
    inbox = evidence / "inbox"
    inbox.mkdir(parents=True)
    ref = "frames/sample.png"
    original = {"observed_at": AT, "group": "甲类", "source": ref, "rows": []}
    monkeypatch.setattr(
        daily_class_store, "load_committed_pool",
        lambda *args: ({"board_observations": [original]}, {}),
    )
    submission = inbox / "sample.json"
    submission.write_text(json.dumps(original))
    frame = evidence / ref
    frame.parent.mkdir()
    frame.write_bytes(b"synthetic frame")
    frame.with_name("sample.png.meta.json").write_text(json.dumps({"observed_at": AT}))

    submissions, _ = replay.frozen_submissions(saved, DAY)
    exported = replay.export_day(saved, DAY, tmp_path / "fixture")
    assert json.loads(exported.read_text()) == {"day": DAY, "submissions": submissions}
    assert len(submissions) == 1 and submissions[0]["frames"][ref]["observed_at"] == AT
    with pytest.raises(FileExistsError):
        replay.export_day(saved, DAY, exported.parent)

    missing = tmp_path / "missing"
    frame.unlink()
    with pytest.raises(FileNotFoundError, match="frame"):
        replay.export_day(saved, DAY, missing)
    assert not (missing / f"{DAY}.json").exists()
    submission.unlink()
    with pytest.raises(ValueError, match="original"):
        replay.export_day(saved, DAY, missing)
    assert not (missing / f"{DAY}.json").exists()


def test_fixture_export_round_trips_one_held_batch_and_requires_each_frame(
    replay, monkeypatch, tmp_path,
):
    from trend_v3 import daily_class_store

    saved = tmp_path / "frozen"
    evidence = saved / "reports/_evidence" / DAY
    inbox = evidence / "inbox"
    inbox.mkdir(parents=True)
    frame_dir = evidence / "capture-frames"
    frame_dir.mkdir()
    for name in ("board", "sol", "eth"):
        (frame_dir / f"{name}.png").write_bytes(name.encode())
    board = {"observed_at": AT, "source": "capture-frames/board.png", "rows": []}
    held = [
        {"market": "CRYPTO", "instrument_type": "crypto", "instrument_id": name.upper(),
         "platform_id": name.upper(), "code": f"CC.{name.upper()}USDT",
         "data_date": "2026-01-06", "updated_at": AT, "surface": "official-detail",
         "observed_at": f"{AT[:16]}:0{offset}+08:00",
         "signals": ["反抽警报"], "temperature": "凉",
         "source": f"capture-frames/{name}.png#detail",
         "frame_sha256": sha256(name.encode()).hexdigest()}
        for offset, name in enumerate(("sol", "eth"), 1)
    ]
    for row in held:
        ref = row["source"].partition("#")[0]
        replay.write(evidence / f"{ref}.meta.json", {"observed_at": AT})
    submitted = f"{AT[:16]}:05+08:00"
    replay.write(inbox / "board.json", board)
    replay.write(inbox / "held.json", {"observed_at": submitted, "observations": held})
    monkeypatch.setattr(daily_class_store, "load_committed_pool", lambda *args: (
        {"board_observations": [board], "held_observations": held}, {},
    ))
    exported = replay.export_day(saved, DAY, tmp_path / "fixture")
    _, batch = replay.read(exported)["submissions"]
    assert batch["observed_at"] == submitted
    registered = {}

    def command(action, payload, options=()):
        if action == "capture-frames":
            mapping = {row["path"]: f"capture-frames/{row['path']}"
                       for row in payload["records"]}
            for row in payload["records"]:
                filename = row["path"]
                registered[mapping[filename]] = (
                    sha256((inbox / filename).read_bytes()).hexdigest(),
                    row["observed_at"],
                )
            return {"mapping": mapping}
        assert action == "held"
        observations = payload["observations"]
        assert [row["instrument_id"] for row in observations] == ["SOL", "ETH"]
        for original, row in zip(held, observations, strict=True):
            digest, observed = registered[row["source"].partition("#")[0]]
            assert row["frame_sha256"] == digest != original["frame_sha256"]
            assert row["source"] != original["source"]
            assert row["source"].endswith("#detail")
            assert datetime.fromisoformat(observed) == datetime.fromisoformat(AT)
            assert row["signals"] == original["signals"]
        return {"status": "updated"}

    at = datetime.fromisoformat(submitted)
    slot = at.replace(minute=0, second=0)
    assert replay.replay_submission(
        batch, None, inbox, at, slot, command, {"frame_time_replacements": 0},
    ) == "updated"
    (frame_dir / "eth.png").unlink()
    with pytest.raises(FileNotFoundError, match="eth.png"):
        replay.export_day(saved, DAY, tmp_path / "missing-held-frame")
    (inbox / "held.json").unlink()
    with pytest.raises(ValueError, match="original submission"):
        replay.export_day(saved, DAY, tmp_path / "missing-held-submission")


@pytest.mark.parametrize("frozen", [False, True], ids=["missing-day", "empty-pool"])
def test_fixture_export_rejects_days_without_submissions(replay, tmp_path, frozen):
    saved = tmp_path / "days" / DAY
    if frozen:
        (saved / "reports/_evidence" / DAY / "pool").mkdir(mode=0o700, parents=True)
    directory = tmp_path / "fixtures"
    with pytest.raises(ValueError, match="no committed submissions"):
        replay.export_day(saved, DAY, directory)
    assert not (directory / f"{DAY}.json").exists()


def test_export_reexecutes_old_python_only_once(replay, monkeypatch, tmp_path, capsys):
    import sys

    interpreter = "/synthetic/python3.12"
    marker = "TREND_REPLAY_EXPORT_REEXEC"
    calls, exported = [], []

    def exec_python(executable, argv, env):
        calls.append((executable, argv, env[marker]))
        raise OSError("synthetic exec")

    def export(saved, day, directory):
        exported.append((saved, day, directory))
        return directory / f"{day}.json"

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "version_info", (3, 9, 6))
    monkeypatch.setattr(sys, "argv", [str(ENTRY), "--export", DAY])
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(replay.os, "umask", lambda _: 0o77)
    monkeypatch.setattr(replay.os, "execvpe", exec_python)
    monkeypatch.setattr(replay, "export_day", export)
    monkeypatch.setenv("TREND_REPLAY_PYTHON", interpreter)
    monkeypatch.delenv(marker, raising=False)

    assert replay.main() == 2
    assert calls == [(interpreter, [interpreter, str(ENTRY), "--export", DAY], "1")]
    assert not exported

    monkeypatch.setenv(marker, "1")
    capsys.readouterr()
    assert replay.main() == 2
    assert "Python 3.12 or later" in capsys.readouterr().out
    assert len(calls) == 1 and not exported

    monkeypatch.setattr(sys, "version_info", (3, 12, 0))
    assert replay.main() == 0
    assert len(calls) == 1 and len(exported) == 1


def test_fixture_placeholder_is_a_deterministic_valid_png(replay):
    import struct
    import zlib

    raw = replay.placeholder_png("frame-one")
    assert raw == replay.placeholder_png("frame-one")
    assert raw != replay.placeholder_png("frame-two")
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    offset = 8
    chunks = {}
    while offset < len(raw):
        size, tag = struct.unpack_from(">I4s", raw, offset)
        data = raw[offset + 8 : offset + 8 + size]
        crc, = struct.unpack_from(">I", raw, offset + 8 + size)
        assert crc == zlib.crc32(tag + data)
        chunks[tag] = data
        offset += 12 + size
    assert struct.unpack(">II", chunks[b"IHDR"][:8]) == (1, 1)
    assert zlib.decompress(chunks[b"IDAT"]) == b"\0" * 4
    assert chunks[b"IEND"] == b"" and offset == len(raw)


def test_linux_fixture_launch_needs_no_mini_paths_or_sandbox(
    replay, monkeypatch, tmp_path, capsys,
):
    import sys
    import tempfile
    from contextlib import nullcontext
    from types import SimpleNamespace

    def forbidden(*args, **kwargs):
        pytest.fail("Linux fixture replay accessed Mini paths or macOS copy")

    script = tmp_path / "repo/services/trend_v3/host/replay.py"
    fixtures = script.parent / "replay_days"
    fixtures.mkdir(parents=True)
    case = report_case(candidates=[CODE])
    (script.parent / "replay_cases.json").write_text(json.dumps({"cases": [case]}))
    fixture = fixtures / f"{DAY}.json"
    fixture.write_text(json.dumps({"day": DAY, "submissions": []}))

    def git(repo, *args):
        if args[0] == "status":
            return ""
        if args[0] == "rev-parse":
            return "a" * 40
        if args[0] == "worktree":
            (args[-2] / "services/trend_v3/host").mkdir(parents=True)
        return ""

    returncode = 0

    def popen(command, *, env, stderr, **kwargs):
        assert command[0] == sys.executable and fixture in command
        assert "sandbox-exec" not in " ".join(map(str, command))
        assert set(env) == {"HOME", "TMPDIR", "TZ", "PATH", "PYTHONDONTWRITEBYTECODE"}
        assert Path(env["HOME"]).is_dir() and Path(env["TMPDIR"]).is_dir()
        checkpoint = point(
            record_hours=["07T13"], candidates=[CODE],
            submissions=[
                {"group": "甲类", "status": "complete", "accepted": True,
                 "completed": True},
            ],
        )
        rows = [{"schedule": [AT]}, checkpoint, {"complete": True}]
        Path(command[-1]).write_text("\n".join(map(json.dumps, rows)))
        print("synthetic replay diagnostic", file=stderr)
        process = SimpleNamespace(poll=lambda: returncode, wait=lambda: returncode)
        return nullcontext(process)

    monkeypatch.setattr(replay, "__file__", str(script))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(Path, "home", forbidden)
    monkeypatch.setattr(replay, "clone", forbidden)
    monkeypatch.setattr(replay, "git", git)
    monkeypatch.setattr(replay.subprocess, "Popen", popen)
    monkeypatch.setattr(replay.os, "umask", lambda _: 0o77)
    monkeypatch.setenv("CI_SECRET", "synthetic")
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(sys, "argv", [str(script), "--fixtures", "--case", "C1"])
    assert replay.main() == 0
    assert "synthetic replay diagnostic" not in capsys.readouterr().err
    returncode = 1
    assert replay.main() == 2
    assert "synthetic replay diagnostic" in capsys.readouterr().err
    for mode in ([], ["--add", DAY], ["--export", DAY], ["--compare"]):
        monkeypatch.setattr(sys, "argv", [str(script), *mode])
        assert replay.main() == 2


def test_checked_in_fixtures_cover_cases_without_private_state(replay):
    folder = ENTRY.parent / "replay_days"
    cases = replay.load_cases(replay.read(ENTRY.with_name("replay_cases.json")))
    days = {case["day"] for case in cases}
    assert {path.stem for path in folder.glob("*.json")} == days

    def fields(value):
        if isinstance(value, dict):
            for key, item in value.items():
                yield key
                yield from fields(item)
        elif isinstance(value, list):
            for item in value:
                yield from fields(item)
        elif isinstance(value, str):
            yield value

    for day in days:
        data = replay.read(folder / f"{day}.json")
        assert data["day"] == day and data["submissions"]
        for text in fields(data):
            assert text not in {
                "launch", "launch_receipt", "account", "account_id", "credentials",
                "session", "ledger", "holdings", "positions", "home", "root",
            }
            assert not text.startswith(
                ("/Users/", "/home/", "/private/var/", "~/", "file://")
            )


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        pytest.param([], ["C1", "C2", "C3", "C4", "C6"], id="frozen"),
        pytest.param(
            ["--fixtures"],
            ["C1", "C2", "C3", "C4", "C5", "C6", "C7",
             "E1", "E2-long", "E2-short", "E3", "E4", "E5"],
            id="fixtures",
        ),
        pytest.param(["--case", "C5"], [], id="frozen-c5"),
        pytest.param(["--fixtures", "--case", "C5"], ["C5"], id="fixtures-c5"),
        pytest.param(["--case", "C7"], [], id="frozen-c7"),
        pytest.param(["--fixtures", "--case", "C7"], ["C7"], id="fixtures-c7"),
        pytest.param(["--case", "E1"], [], id="frozen-e1"),
    ],
)
def test_replay_selects_fixture_only_cases_by_mode(
    replay, monkeypatch, tmp_path, capsys, args, expected,
):
    import sys
    import tempfile

    selected = []

    def git(_repo, command, *_args):
        return {"status": "", "rev-parse": "a" * 40}[command]

    def run_batch(_repo, _root, _run, _source, days, _sides, cases, _pin, **_kwargs):
        assert days == sorted({case["day"] for case in cases})
        selected.extend(case["id"] for case in cases)
        return [], [], []

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", [str(ENTRY), *args])
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(replay.os, "umask", lambda _: 0o77)
    monkeypatch.setattr(replay, "git", git)
    monkeypatch.setattr(replay, "run_batch", run_batch)

    code = replay.main()
    assert selected == expected
    assert code == (0 if expected else 2)
    if not expected:
        assert "No matching replay days or cases" in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["day", "checkpoint", "complete"])
def test_held_replay_missing_required_evidence_is_incomplete(replay, missing):
    rows = [
        {"day": "2026-12-24", "checkpoint": "opened"},
        {"day": "2026-12-25", "checkpoint": "clear"},
        {"day": "2026-12-26", "checkpoint": "pending"},
        {"day": "2026-12-26", "checkpoint": "new-edition"},
        {"day": "2026-12-26", "checkpoint": "close-card"},
        {"day": "2026-12-26", "checkpoint": "closed"},
        {"day": "2026-12-26", "checkpoint": "settled"},
        {"day": "2026-12-26", "checkpoint": "no-replay"},
        {"complete": True},
    ]
    assert replay.held_replay_problems(rows, 0) == []
    removed = {"day": 1, "checkpoint": 5, "complete": 8}[missing]
    errors = replay.held_replay_problems(rows[:removed] + rows[removed + 1:], 0)
    assert errors and replay.exit_code([], errors) == 2
    assert replay.exit_code([], replay.held_replay_problems(rows, 1)) == 2


def assert_public_fixture(value):
    if isinstance(value, dict):
        assert not value.keys() & {
            "launch", "launch_receipt", "account", "account_id", "credentials",
            "session", "ledger", "holdings", "positions", "home", "root",
            "order_id",
        }
        for nested in value.values():
            assert_public_fixture(nested)
    elif isinstance(value, list):
        for nested in value:
            assert_public_fixture(nested)
    elif isinstance(value, str):
        assert not value.startswith(("/Users/", "/home/", "/private/", "~/", "file://"))

def test_held_replay_inputs_are_public_capture_text(replay):
    fixture = replay.read(ENTRY.with_name("replay_held.json"))
    assert [day["day"] for day in fixture["days"]] == [
        "2026-12-24", "2026-12-25", "2026-12-26",
    ]

    for day in fixture["days"]:
        kinds = [row["kind"] for row in day["submissions"]]
        assert kinds.count("board_observations") == 1
        assert "crypto_page_observations" in kinds
    assert_public_fixture(fixture)


def test_stock_held_replay_inputs_contain_only_synthetic_identifiers(replay):
    path = ENTRY.with_name("replay_held_stock.json")
    assert_public_fixture(replay.read(path))
    identifier = r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|[a-f0-9]{24,}"
    if re.search(identifier, path.read_text(), re.IGNORECASE):
        pytest.fail("UUID or long hex identifier in stock fixture", pytrace=False)


def test_stock_held_replay_requires_every_checkpoint_and_first_card_time(replay):
    checkpoints = [
        ("2026-12-24", "opened"), ("2026-12-24", "clear"),
        ("2026-12-25", "pending"), ("2026-12-25", "close-card"),
        ("2026-12-25", "approved-preopen"), ("2026-12-25", "reissued-card"),
        ("2026-12-25", "reapproved-preopen"), ("2026-12-25", "opened-session"),
        ("2026-12-25", "intraday"), ("2026-12-25", "settled"),
        ("2026-12-25", "no-replay"),
    ]
    points = [{"day": day, "checkpoint": name} for day, name in checkpoints]
    points[3]["at"] = "2026-12-25T08:05:00+08:00"
    points.append({"complete": True})
    assert replay.held_replay_problems(points, 0, kind="stock") == []
    for index in range(len(points)):
        errors = replay.held_replay_problems(
            points[:index] + points[index + 1:], 0, kind="stock",
        )
        assert replay.exit_code([], errors) == 2
    late = points.copy()
    late[3] = late[3] | {"at": "2026-12-25T09:05:00+08:00"}
    assert replay.exit_code([], replay.held_replay_problems(late, 0, kind="stock")) == 2
    errors = replay.held_replay_problems(points, 1, kind="stock")
    assert replay.exit_code([], errors) == 2


def test_evening_replay_requires_two_new_plan_ids_and_no_duplicate_message(replay):
    trade = {
        "at": "2026-12-23T00:02+08:00",
        "codes": ["600001.SH"],
        "quantity": 2000,
        "evening_cards": [
            "2026-12-22T16:04+08:00",
            "2026-12-22T17:04+08:00",
            "2026-12-22T18:04+08:00",
        ],
    }
    case = {
        "id": "E5", "day": "2026-12-23", "fixture_only": True,
        "checks": [{"at": trade["at"], "completed_has": ["A股"]}], "trade": trade,
    }
    assert replay.load_cases({"cases": [case]}) == [case]
    assert replay.case_times([case]) == {trade["at"], *trade["evening_cards"]}
    observed = {
        "evening_cards": [["om_1", "v02", "p2"], ["om_1", "v03", "p3"],
                          ["om_1", "v04", "p4"]],
        "orders_before_click": 0,
        "orders": [["SH.600001", 2000, "BUY", "SIMULATE", "MARKET"]],
        "orders_unchanged_after_duplicate": True,
        "orders_after_midnight": 1,
        "messages_after_midnight": 1,
    }
    assert replay.check_trade(trade, observed) is None
    for step in (
        {"orders_before_click": 1}, {"orders_after_midnight": 2},
        {"messages_after_midnight": 2},
        {"orders": [["SH.600001", 2000, "BUY", "SIMULATE", "LIMIT"]]},
        {"orders_unchanged_after_duplicate": False},
        {"evening_cards": [["om_1", "v02", "p2"], ["om_1", "v03", "p2"],
                           ["om_2", "v04", "p4"]]},
    ):
        assert replay.check_trade(trade, observed | step) is not None
