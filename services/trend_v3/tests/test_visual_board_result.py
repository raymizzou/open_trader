import json
import subprocess
import sys
from pathlib import Path

import pytest

DAY = "2025-01-02"
BOARD_DAY = "2025-01-01"
EDITION = "morning"
LAUNCH = "a" * 32
OBSERVED_AT = "2025-01-02T08:28:00+08:00"
LAUNCHED_AT = "2025-01-02T08:25:00+08:00"
SKILL = Path(__file__).resolve().parents[1] / ".agents/skills/trend-v3-daily-report"


def visual_row(name, strength):
    return {"name": name, "strength": strength, "row_date": BOARD_DAY}


def visual_proof():
    return {
        "mode": "fresh",
        "report_date": DAY,
        "launch": LAUNCH,
        "attempted": True,
        "app": "趋势动物Pro",
        "page": "大类资产",
        "page_evidence": "screens/board-top.png",
        "group": "金融资产",
        "page_timestamp": "01-02 08:00",
        "observed_at": OBSERVED_AT,
        "board_date": BOARD_DAY,
        "board_version": EDITION,
        "header_count": 2,
        "tail_seen": True,
        "tail_evidence": "screens/board-tail.png",
        "rows": [visual_row("Class A", 0), visual_row("Class B", "82.70")],
        "board_api_calls": 0,
        "coverage": "complete",
    }


def closeout(
    tmp_path, proof=None, *, context=None, reuse_sha=None, launched_at=LAUNCHED_AT,
):
    metadata = tmp_path / "context.json"
    metadata.write_text(json.dumps({"mode": "fresh"} | (context or {})))
    receipt = tmp_path / "daily-completion.json"
    command = [
        sys.executable, str(SKILL / "collection.py"), "closeout", str(metadata),
        "--day", DAY, "--launch", LAUNCH, "--launched-at", launched_at,
        "--state", str(receipt),
    ]
    if proof is not None:
        path = tmp_path / "board.json"
        data = proof if isinstance(proof, bytes) else json.dumps(proof).encode()
        path.write_bytes(data)
        command.extend(("--proof", str(path)))
    if reuse_sha is not None:
        command.extend(("--reuse-sha256", reuse_sha, "--reuse-revision", "v01"))
    result = subprocess.run(command, capture_output=True, text=True)
    return result, receipt


def test_complete_visual_board_includes_zero_and_needs_no_api(tmp_path):
    proof = visual_proof()
    result, receipt = closeout(tmp_path, proof)

    assert result.returncode == 0, result.stderr
    saved = json.loads(receipt.read_bytes())
    assert saved["launch"] == LAUNCH and saved["report_date"] == DAY
    assert saved["collection"] == "complete"
    acquisition = saved["acquisition"]
    assert acquisition["method"] == "visual"
    assert acquisition["board_api_calls"] == 0
    assert acquisition["visual_rows"] == proof["rows"]
    assert acquisition["rows"] == [
        visual_row("Class A", 0), visual_row("Class B", "82.70"),
    ]
    assert acquisition["board_version"] == EDITION


def test_reconciled_header_count_closes_without_api_and_rejects_unproven_mismatch(
    tmp_path,
):
    proof = visual_proof() | {"header_count": 3}
    removed = {"removed_count": 1, "removed_evidence": "screens/removed.png"}
    tail = {
        "tail_reconciled": True, "reconciliation_evidence": "screens/overlap-tail.png",
    }
    for reconciliation in (removed, tail):
        result, receipt = closeout(tmp_path, proof | reconciliation)
        assert result.returncode == 0, result.stderr
        saved = json.loads(receipt.read_bytes())
        assert saved["collection"] == "complete"
        acquisition = saved["acquisition"]
        assert acquisition["visual_status"] == "complete"
        assert acquisition["method"] == "visual"
        assert acquisition["board_api_calls"] == 0
        assert acquisition["rows"] == proof["rows"]

    for invalid in (
        {"removed_count": 1},
        removed | {"removed_count": True},
        removed | {"removed_count": -1},
        removed | {"removed_count": 2},
        {"tail_reconciled": True},
        tail | {"tail_seen": False},
        tail | {"tail_evidence": ""},
        tail | {"rows": [visual_row("Class A", 0), visual_row("Class B", None)]},
        tail | {"rows": [visual_row("Class A", 0), visual_row("Class A", 80)]},
        tail | {"rows": []},
    ):
        result, receipt = closeout(tmp_path, proof | invalid)
        assert result.returncode == 1, invalid
        assert json.loads(receipt.read_bytes())["collection"] == "workflow_failed"


def test_closeout_tail_reconciliation_requires_its_own_evidence(tmp_path):
    result, receipt = closeout(tmp_path, visual_proof() | {
        "header_count": 90, "tail_reconciled": True,
        "removed_evidence": "screens/removed.png",
    })
    assert result.returncode == 1
    assert json.loads(receipt.read_bytes())["collection"] == "workflow_failed"


def test_reconciled_closeout_rejects_rows_newer_than_page_or_observation(tmp_path):
    for row_date, display, page_iso in (
        ("2099-01-01", "01-02 08:00", None),
        (DAY, "01/01 23:50", "2025-01-01T23:50:00+08:00"),
    ):
        proof = visual_proof() | {
            "page_timestamp": display, "page_time_iso": page_iso,
            "rows": [visual_row("Class A", 0), visual_row("Future", 82) | {
                "row_date": row_date,
            }],
            "header_count": 3, "removed_count": 1,
            "removed_evidence": "screens/removed.png",
        }
        result, receipt = closeout(tmp_path, proof)
        assert result.returncode == 1
        assert json.loads(receipt.read_bytes())["collection"] == "workflow_failed"
        result, receipt = closeout(tmp_path, proof | {"coverage": "partial"})
        assert result.returncode == 0, result.stderr
        saved = json.loads(receipt.read_bytes())
        assert saved["collection"] == "partial"
        assert saved["acquisition"]["rows"] == [visual_row("Class A", 0)]


def test_closeout_rejects_contradictory_normalized_page_timestamp(tmp_path):
    result, receipt = closeout(tmp_path, visual_proof() | {
        "page_timestamp": "2025-01-02T08:00:00+08:00",
        "page_time_iso": "2025-01-02T07:00:00+08:00",
    })
    assert result.returncode == 1
    assert json.loads(receipt.read_bytes())["collection"] == "workflow_failed"


@pytest.mark.parametrize("displayed, expected", [
    ("01-02 08:00", "complete"), ("01-02 08:10", "workflow_failed"),
])
def test_closeout_verifies_hyphenated_page_display(tmp_path, displayed, expected):
    result, receipt = closeout(tmp_path, visual_proof() | {
        "page_timestamp": displayed,
        "page_time_iso": "2025-01-02T08:00:00+08:00",
    })
    assert result.returncode == (0 if expected == "complete" else 1), result.stderr
    assert json.loads(receipt.read_bytes())["collection"] == expected


@pytest.mark.parametrize("displayed, normalized", [
    ("2025-01-01T23:00:00+08:00", "2025-01-01T23:00:00+08:00"),
    ("2025-01-01T23:00:00+08:00", None),
    ("01/01 23:00", None),
])
def test_closeout_rejects_page_newer_than_observation(tmp_path, displayed, normalized):
    proof = visual_proof() | {
        "observed_at": "2025-01-01T21:01:00+08:00",
        "page_timestamp": displayed, "page_time_iso": normalized,
        "header_count": 3, "removed_count": 1,
        "removed_evidence": "screens/removed.png",
    }
    result, receipt = closeout(
        tmp_path, proof, launched_at="2025-01-01T16:00:00+08:00",
        context={"completed_at": "2025-01-01T21:30:00+08:00"},
    )
    assert result.returncode == 1
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "workflow_failed"
    assert saved["acquisition"]["reason"] == "visual_page_unverified"


@pytest.mark.parametrize(
    "displayed", ["01/01 20:00", "更新日期：01/01 20:00", "上午更新"],
)
def test_reconciled_closeout_requires_a_usable_page_day(tmp_path, displayed):
    proof = visual_proof() | {
        "observed_at": "2025-01-02T09:00:00+08:00",
        "page_timestamp": displayed,
        "rows": [
            visual_row("Class A", 0), visual_row("Class B", 82) | {"row_date": DAY},
        ],
        "header_count": 3, "removed_count": 1,
        "removed_evidence": "screens/removed.png",
    }
    result, receipt = closeout(tmp_path, proof)
    assert result.returncode == 1
    assert json.loads(receipt.read_bytes())["collection"] == "workflow_failed"
    result, receipt = closeout(tmp_path, proof | {"coverage": "partial"})
    assert result.returncode == 0, result.stderr
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "partial"
    if displayed != "上午更新":
        assert saved["acquisition"]["rows"] == [visual_row("Class A", 0)]


def test_reconciled_closeout_resolves_december_page_time_in_january(tmp_path):
    proof = visual_proof() | {
        "page_timestamp": "更新时间：12/31 23:59",
        "rows": [row | {"row_date": "2024-12-31"} for row in visual_proof()["rows"]],
        "header_count": 3, "removed_count": 1,
        "removed_evidence": "screens/removed.png",
    }
    result, receipt = closeout(tmp_path, proof)
    assert result.returncode == 0, result.stderr
    assert json.loads(receipt.read_bytes())["collection"] == "complete"


def test_unattempted_fresh_board_records_workflow_failure(tmp_path):
    proof = visual_proof() | {
        "attempted": False,
        "blocking_step": "old bulk-history pause",
        "restriction": {"source": "E17"},
    }
    result, receipt = closeout(
        tmp_path,
        proof,
        context={"collection": "complete", "sync": "uploaded", "revision": "v03"},
    )

    assert result.returncode == 1
    assert json.loads(result.stdout)["reason"] == "visual_attempt_required"
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "workflow_failed"
    assert saved["sync"] == "uploaded"
    assert saved["revision"] == "v03"

    result, _ = closeout(
        tmp_path,
        proof | {
            "rows": [],
            "coverage": "unavailable",
            "restriction": {
                "applies_to": "scheduled_daily_financial_board",
                "source": "current official provider policy",
                "evidence": "private/provider-policy-record",
            },
        },
    )
    assert result.returncode == 0
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "unavailable"
    assert saved["acquisition"]["reason"] == "applicable_restriction"


def test_partial_board_preserves_rows_and_reports_incomplete(tmp_path):
    proof = visual_proof() | {
        "tail_seen": False,
        "tail_evidence": None,
        "rows": [visual_row("Class A", 0), visual_row("Class B", None)],
        "blocking_step": "could not read the second strength or confirm the tail",
        "coverage": "partial",
    }
    result, receipt = closeout(tmp_path, proof, context={"sync": "uploaded"})

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "collection": "partial", "reason": "visual_coverage_incomplete",
    }
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "partial"
    assert saved["acquisition"]["rows"] == [visual_row("Class A", 0)]
    assert saved["sync"] == "uploaded"

    # Checking the app can be a real attempt even when the board never opens.
    blocked = {
        "mode": "fresh",
        "report_date": DAY,
        "launch": LAUNCH,
        "attempted": True,
        "observed_at": OBSERVED_AT,
        "blocking_step": "official WeChat displayed a login prompt",
        "board_api_calls": 0,
        "coverage": "unavailable",
    }
    result, _ = closeout(tmp_path, blocked)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["collection"] == "unavailable"


def test_fallback_fills_only_proven_gaps(tmp_path):
    gap = {"name": "Class B", "row_date": BOARD_DAY, "field": "strength"}
    fallback = {
        "state": "verified",
        "source": "private/official-board-response.json",
        "authorization": "private/confirmed-free",
        "group": "金融资产",
        "version": EDITION,
        "observed_at": "2025-01-02T08:29:00+08:00",
        "rows": [gap | {"strength": "82.70"}],
    }
    proof = visual_proof() | {
        "rows": [visual_row("Class A", 0), visual_row("Class B", None)],
        "gaps": [gap],
        "fallback": fallback,
        "board_api_calls": 1,
        "coverage": "partial",
    }

    result, receipt = closeout(tmp_path, proof)

    assert result.returncode == 0, result.stderr
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "complete"
    assert saved["acquisition"]["method"] == "visual_api"
    assert saved["acquisition"]["visual_rows"] == [visual_row("Class A", 0)]
    assert saved["acquisition"]["rows"] == [
        visual_row("Class A", 0), visual_row("Class B", "82.70"),
    ]

    for invalid in (
        {"version": "other"},
        {"rows": [gap | {"row_date": DAY, "strength": 93}]},
        {"rows": [gap | {"field": "temperature", "strength": 82}]},
        {"rows": [gap | {"name": "Class A", "strength": 93}]},
    ):
        closeout(tmp_path, proof | {"fallback": fallback | invalid})
        saved = json.loads(receipt.read_bytes())
        assert saved["collection"] != "complete"
        assert saved["acquisition"]["rows"] == [visual_row("Class A", 0)]


@pytest.mark.parametrize("case", ["exact", "opaque-discrepancy", "future-fallback"])
def test_gap_fill_and_count_reconciliation_use_their_own_coverage(tmp_path, case):
    fallback_day = DAY if case == "future-fallback" else BOARD_DAY
    gap = {"name": "Class B", "row_date": fallback_day, "field": "strength"}
    proof = visual_proof() | {
        "page_timestamp": (
            "2025-01-01T20:00:00+08:00" if case == "future-fallback" else "上午更新"
        ),
        "rows": [
            visual_row("Class A", 0),
            visual_row("Class B", None) | {"row_date": fallback_day},
        ],
        "coverage": "partial",
        "gaps": [gap],
        "board_api_calls": 1,
        "fallback": {
            "state": "verified", "source": "private/official-board-response.json",
            "authorization": "private/confirmed-free", "group": "金融资产",
            "version": EDITION, "observed_at": "2025-01-02T08:29:00+08:00",
            "rows": [gap | {"strength": "82.70"}],
        },
    }
    if case != "exact":
        proof.update(
            header_count=3, removed_count=1, removed_evidence="screens/removed.png",
        )
    result, receipt = closeout(tmp_path, proof)
    assert result.returncode == 0, result.stderr
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == ("complete" if case == "exact" else "partial")
    acquisition = saved["acquisition"]
    assert acquisition["visual_rows"] == [visual_row("Class A", 0)]
    assert acquisition["rows"] == (
        [visual_row("Class A", 0)]
        if case == "future-fallback" else visual_proof()["rows"]
    )
    if case == "exact":
        assert acquisition["method"] == "visual_api"
        assert acquisition["board_api_calls"] == 1
    if case == "opaque-discrepancy":
        result, receipt = closeout(tmp_path, proof | {"coverage": "complete"})
        assert result.returncode == 1
        assert json.loads(receipt.read_bytes())["collection"] == "workflow_failed"


@pytest.mark.parametrize("page, date_a, date_b, gap_fill, expected_names", [
    pytest.param(
        "2025-01-01T20:00:00+08:00", "2099-01-01", BOARD_DAY, True, ["Class B"],
        id="future-visual-with-gap-fill",
    ),
    pytest.param("01-01 20:00", BOARD_DAY, DAY, True, ["Class A"],
                 id="fallback-newer-than-page"),
    pytest.param("01-01 20:00", BOARD_DAY, "2099-01-01", True, ["Class A"],
                 id="future-fallback"),
    pytest.param("01-01 20:00", DAY, BOARD_DAY, False, ["Class B"],
                 id="visual-newer-than-page"),
    pytest.param("01-01 20:00", "2099-01-01", BOARD_DAY, False, ["Class B"],
                 id="future-visual-only"),
    pytest.param("上午更新", BOARD_DAY, DAY, True, ["Class A", "Class B"],
                 id="opaque-exact-gap-fill"),
    pytest.param("上午更新", BOARD_DAY, DAY, False, ["Class A", "Class B"],
                 id="opaque-exact-visual"),
    pytest.param("上午更新", BOARD_DAY, "2099-01-01", True, ["Class A"],
                 id="opaque-future-gap-fill"),
    pytest.param("上午更新", BOARD_DAY, "2099-01-01", False, ["Class A"],
                 id="opaque-future-visual"),
])
def test_exact_count_board_excludes_rows_newer_than_its_evidence(
    tmp_path, page, date_a, date_b, gap_fill, expected_names,
):
    row_a = visual_row("Class A", 0) | {"row_date": date_a}
    row_b = visual_row("Class B", "82.70") | {"row_date": date_b}
    proof = visual_proof() | {
        "page_timestamp": page, "rows": [row_a, row_b], "coverage": "partial",
    }
    if gap_fill:
        gap = {"name": "Class B", "row_date": date_b, "field": "strength"}
        proof.update(
            rows=[row_a, row_b | {"strength": None}],
            gaps=[gap], board_api_calls=1,
            fallback={
                "state": "verified", "source": "private/official-board-response.json",
                "authorization": "private/confirmed-free", "group": "金融资产",
                "version": EDITION, "observed_at": "2025-01-02T08:29:00+08:00",
                "rows": [gap | {"strength": "82.70"}],
            },
        )

    result, receipt = closeout(tmp_path, proof)
    assert result.returncode == 0, result.stderr
    saved = json.loads(receipt.read_bytes())
    complete = len(expected_names) == 2
    assert saved["collection"] == ("complete" if complete else "partial")
    expected_rows = [row for row in (row_a, row_b) if row["name"] in expected_names]
    assert saved["acquisition"]["rows"] == expected_rows
    assert saved["acquisition"]["visual_rows"] == (
        [row for row in expected_rows if row["name"] == "Class A"]
        if gap_fill else expected_rows
    )
    if not complete:
        result, receipt = closeout(tmp_path, proof | {"coverage": "complete"})
        assert result.returncode == 1
        failed = json.loads(receipt.read_bytes())
        assert failed["collection"] == "workflow_failed"
        assert failed["acquisition"]["rows"] == expected_rows


def test_verified_fallback_can_fill_a_recorded_gap_omitted_from_visual_rows(tmp_path):
    gap = {"name": "Class B", "row_date": BOARD_DAY, "field": "strength"}
    proof = visual_proof() | {
        "rows": [visual_row("Class A", 0)],
        "coverage": "partial",
        "gaps": [gap],
        "board_api_calls": 1,
        "fallback": {
            "state": "verified", "source": "private/official-board-response.json",
            "authorization": "private/confirmed-free", "group": "金融资产",
            "version": EDITION, "observed_at": "2025-01-02T08:29:00+08:00",
            "rows": [gap | {"strength": "82.70"}],
        },
    }
    result, receipt = closeout(tmp_path, proof)
    assert result.returncode == 0, result.stderr
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "complete"
    assert saved["acquisition"]["method"] == "visual_api"
    assert saved["acquisition"]["board_api_calls"] == 1
    assert saved["acquisition"]["rows"] == visual_proof()["rows"]

    result, receipt = closeout(tmp_path, proof | {"gaps": []})
    assert result.returncode == 0, result.stderr
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "partial"
    assert saved["acquisition"]["rows"] == [visual_row("Class A", 0)]


def test_invalid_complete_claim_cannot_close_fresh_run(tmp_path):
    proof = visual_proof()
    for invalid in (
        None,
        [],
        b"{",
        proof | {"tail_seen": False},
        proof | {"tail_evidence": ""},
        proof | {"header_count": 3},
        proof | {"header_count": True},
        proof | {"header_count": 1, "rows": [
            visual_row("Class A", 0), visual_row("Class B", None),
        ]},
        proof | {"rows": [visual_row("Class A", 0), visual_row("Class A", 80)]},
        proof | {"rows": [visual_row("Class A", False), visual_row("Class B", 80)]},
        proof | {"rows": [visual_row("Class A", "NaN"), visual_row("Class B", 80)]},
        proof | {"rows": [visual_row("Class A", 101), visual_row("Class B", 80)]},
        proof | {"board_api_calls": 1},
        proof | {"board_api_calls": False},
        proof | {"app": "WeChat"},
        proof | {"group": "other"},
        proof | {"observed_at": "2025-01-02"},
        proof | {"observed_at": "2025-01-02T08:24:00+08:00"},
        proof | {"launch": "b" * 32},
    ):
        result, receipt = closeout(
            tmp_path, invalid, context={"collection": "complete"},
        )
        assert result.returncode == 1
        assert json.loads(receipt.read_bytes())["collection"] == "workflow_failed"

    # Readback of the published page's raw date text and row-specific dates is
    # sufficient for the acquisition guard. No fabricated board-wide data day.
    proof.pop("board_date")
    proof.pop("board_version")
    proof["head_evidence"] = proof.pop("page_evidence")
    proof["rows"][1]["row_date"] = DAY
    result, receipt = closeout(tmp_path, proof)
    assert result.returncode == 0, result.stderr
    assert json.loads(receipt.read_bytes())["acquisition"]["rows"] == proof["rows"]


def test_offline_and_verified_reuse_avoid_new_acquisition(tmp_path):
    report = tmp_path / f"{DAY}.html"
    report.write_bytes(b"original known HTML")
    digest = "0" * 64
    offline, receipt = closeout(tmp_path, [], context={"mode": "offline"})
    assert offline.returncode == 0, offline.stderr
    assert json.loads(offline.stdout) == {"collection": "not_applicable"}
    assert not receipt.exists()

    context = {"mode": "verified_reuse", "revision": "v01", "reused_sha256": digest}
    reused, _ = closeout(tmp_path, [], reuse_sha=digest, context=context)
    assert reused.returncode == 0, reused.stderr
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "complete"
    assert saved["acquisition"] == {
        "status": "not_applicable", "method": "verified_reuse",
    }
    assert report.read_bytes() == b"original known HTML"

    refused, _ = closeout(tmp_path, reuse_sha="1" * 64, context=context)
    assert refused.returncode == 1
    assert json.loads(receipt.read_bytes())["collection"] == "workflow_failed"
    mismatch, _ = closeout(
        tmp_path, reuse_sha=digest, context=context | {"revision": "v02"},
    )
    assert mismatch.returncode == 1


def test_unavailable_visual_only_completes_with_independent_api_board(tmp_path):
    fallback = {
        "state": "verified",
        "source": "private/official-board-response.json",
        "group": "金融资产",
        "version": EDITION,
        "observed_at": "2025-01-02T08:29:00+08:00",
        "complete": True,
        "row_count": 2,
        "tail_evidence": "private/official-last-page",
        "authorization": "private/confirmed-free",
        "rows": visual_proof()["rows"],
    }
    proof = {
        "mode": "fresh", "report_date": DAY, "launch": LAUNCH, "attempted": True,
        "observed_at": OBSERVED_AT, "blocking_step": "app access rejected",
        "coverage": "unavailable", "board_api_calls": 1, "board_version": EDITION,
        "fallback": fallback,
    }
    result, receipt = closeout(tmp_path, proof)
    assert result.returncode == 0, result.stderr
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "complete"
    assert saved["acquisition"]["visual_status"] == "unavailable"
    assert saved["acquisition"]["visual_rows"] == []
    assert saved["acquisition"]["rows"] == fallback["rows"]

    for invalid in ({"authorization": ""}, {"row_count": 3}, {"version": "other"}):
        closeout(tmp_path, proof | {"fallback": fallback | invalid})
        assert json.loads(receipt.read_bytes())["collection"] == "unavailable"


def test_evening_closeout_checks_original_launch_and_actual_cutoff(tmp_path):
    launched = "2025-01-01T16:00:00+08:00"
    cutoff = "2025-01-01T19:03:00+08:00"
    proof = visual_proof() | {
        "observed_at": "2025-01-01T19:01:00+08:00",
        "page_timestamp": "01-01 19:00",
    }
    context = {"completed_at": cutoff}
    for name, fields, start, expected in (
        ("valid", {}, launched, "complete"),
        ("wrong-tab", {"launch": "b" * 32}, launched, "workflow_failed"),
        ("wrong-day", {"report_date": BOARD_DAY}, launched, "workflow_failed"),
        ("future", {"observed_at": "2025-01-01T20:01:00+08:00"},
         launched, "workflow_failed"),
        ("before-open", {"observed_at": "2025-01-01T15:59:00+08:00"},
         launched, "workflow_failed"),
        ("before-launch", {}, "2025-01-01T19:02:00+08:00", "workflow_failed"),
        ("after-window", {"observed_at": "2025-01-02T16:01:00+08:00"},
         launched, "workflow_failed"),
    ):
        folder = tmp_path / name
        folder.mkdir()
        result, receipt = closeout(
            folder, proof | fields, launched_at=start,
            context=({"completed_at": "2025-01-02T16:02:00+08:00"}
                     if name == "after-window" else context),
        )
        assert result.returncode == (0 if expected == "complete" else 1), result.stderr
        assert json.loads(receipt.read_bytes())["collection"] == expected
    folder = tmp_path / "invalid-launch"
    folder.mkdir()
    result, receipt = closeout(folder, proof, context=context,
                              launched_at="2025-01-01T15:59:00+08:00")
    assert result.returncode != 0 and not receipt.exists()
