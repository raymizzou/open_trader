import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from importlib import import_module
from threading import Barrier
from types import SimpleNamespace

import pytest
from test_daily_tab_schedule import SERVICE, board, group, member, subpool_row
from test_t1_class_drilldown_gate import board_read, member_read, replay_args

from trend_v3 import collection_recovery


DAY = "2026-12-15"
TRADE_DAY = "2026-12-14"
HK_SUBPOOLS = {
    "香港反向做空ETF": 13,
    "香港港股宽基ETF": 7,
    "香港杠杆做多ETF": 17,
    "香港商品ETF": 16,
}


@pytest.fixture
def visual_mod(monkeypatch):
    monkeypatch.syspath_prepend(str(SERVICE / ".agents/skills/trend-v3-daily-report"))
    return import_module("hourly_visual")


class ManualClock:
    def __init__(self):
        self.seconds = 0.0

    def monotonic(self):
        return self.seconds

    def sleep(self, seconds):
        self.seconds += seconds


class ScriptedPageSource:
    def __init__(self, clock, scripts):
        self.clock = clock
        self.scripts = {key: iter(events) for key, events in scripts.items()}
        self.reads = []
        self.recoveries = []

    def read_page(self, target, anchor, *, timeout_s):
        scope = target["scope_key"]
        self.reads.append((scope, anchor, timeout_s))
        elapsed, result = next(self.scripts[scope])
        self.clock.sleep(elapsed)
        return result

    def recover(self, target, anchor, *, timeout_s):
        self.recoveries.append((target["scope_key"], anchor, timeout_s))
        return None


def page(day_dir, name, index, rows, *, head=False, tail=False, count=None):
    original = day_dir / f"{name}-{index}.png"
    original.parent.mkdir(parents=True, exist_ok=True)
    original.write_bytes(b"offline original")
    return {
        "page_index": index,
        "source": original.name,
        "observed_at": "2026-12-15T10:00:00+08:00",
        "page_timestamp": "2026-12-15T09:59:00+08:00",
        "rows": [{"identity": row, "strength": 30} for row in rows],
        "head_seen": head,
        "tail_seen": tail,
        "tail_evidence": original.name if tail else None,
        "header_count": count,
    }


def test_ac1_scroll_unresponsive_and_session_lost_hit_retry_limits_skip_class_and_continue_others(  # noqa: E501
    tmp_path,
):
    store = collection_recovery.PageCheckpointStore(tmp_path, DAY)
    day_dir = tmp_path / DAY
    clock = ManualClock()
    policy = collection_recovery.RecoveryPolicy()
    source = ScriptedPageSource(clock, {
        "scroll": [
            (1, page(day_dir, "scroll", 0, ["a"], head=True, count=2)),
            (20, {"reason": "scroll_unresponsive"}),
            (20, {"reason": "scroll_unresponsive"}),
            (20, {"reason": "scroll_unresponsive"}),
        ],
        "session": [
            (1, page(day_dir, "session", 0, ["b"], head=True, count=2)),
            (1, {"reason": "session_lost"}),
            (1, {"reason": "session_lost"}),
        ],
        "ok": [(1, page(day_dir, "ok", 0, ["c"], head=True, tail=True, count=1))],
        "security": [
            (1, page(day_dir, "security", 0, ["d"], head=True, count=2)),
            (1, {"reason": "login_security"}),
        ],
    })
    keys = ["scroll", "session", "ok", "security", "untouched"]
    runner = collection_recovery.BoundedCollectionRunner(store, policy, clock)
    result = runner.collect_class_sequence(
        [{"scope_key": key} for key in keys], source,
    )

    assert list(result["classes"]) == keys[:-1]
    assert result["hard_stop"] == "login_security"
    for key, reason, used, timeouts, anchor in [
        ("scroll", "scroll_unresponsive", 2, 3, "a"),
        ("session", "session_lost", 1, 0, "b"),
    ]:
        result_class = result["classes"][key]
        assert result_class["status"] == "skipped_with_gap"
        assert result_class["complete"] is False
        assert result_class["gaps"][-1] == {
            "reason": reason,
            "retry_used": used,
            "retry_limit": used,
            "timeout_count": timeouts,
            "last_verified_page": 0,
            "last_verified_anchor": anchor,
        }
        assert store.load_checkpoint(key)["rows"] == [
            {"identity": anchor, "strength": 30},
        ]

    assert result["classes"]["ok"]["complete"] is True
    assert result["classes"]["security"]["status"] == "hard_stop"
    assert store.resume_anchor("security")["identity"] == "d"
    assert [scope for scope, _, _ in source.recoveries] == ["scroll", "session"]
    assert [timeout for scope, _, timeout in source.reads if scope == "scroll"] == [
        40, 20, 20, 16,
    ]
    assert len([scope for scope, _, _ in source.reads if scope == "security"]) == 2


def test_ac2_resume_after_fault_matches_single_pass_and_unverified_continuity_keeps_gap(
    tmp_path,
):
    store = collection_recovery.PageCheckpointStore(tmp_path, DAY)
    day_dir = tmp_path / DAY
    sequence = [
        page(day_dir, "shared", 0, ["a", "b"], head=True, count=5),
        page(day_dir, "shared", 1, ["b", "c"], count=5),
        page(day_dir, "shared", 2, ["c", "d"], count=5),
        page(day_dir, "shared", 3, ["d", "e"], tail=True, count=5),
    ]
    for screen in sequence:
        store.append_page("single", screen)
    uninterrupted = store.finalize_checkpoint("single")

    clock = ManualClock()
    runner = collection_recovery.BoundedCollectionRunner(
        store, collection_recovery.RecoveryPolicy(max_session_recoveries=0), clock,
    )
    fault = ScriptedPageSource(clock, {
        "resumed": [(1, sequence[0]), (1, sequence[1]),
                    (1, {"reason": "session_lost"})],
    })
    runner.collect_class_sequence([{"scope_key": "resumed"}], fault)
    reopened = collection_recovery.PageCheckpointStore(tmp_path, DAY)
    assert reopened.resume_anchor("resumed") == {"page_index": 1, "identity": "c"}

    restart = ScriptedPageSource(clock, {
        "resumed": [(1, sequence[2]), (1, sequence[3])],
    })
    resumed = runner.collect_class_sequence(
        [{"scope_key": "resumed"}], restart,
    )["classes"]["resumed"]

    assert resumed["complete"] is uninterrupted["complete"] is True
    assert resumed["gaps"] == uninterrupted["gaps"] == []
    assert resumed["rows"] == uninterrupted["rows"] == [
        {"identity": row, "strength": 30} for row in "abcde"
    ]
    assert resumed["head_seen"] is uninterrupted["head_seen"] is True
    assert resumed["tail_seen"] is uninterrupted["tail_seen"] is True
    assert resumed["tail_evidence"] == sequence[-1]["source"]

    for variant, replacement, reason in [
        ("missing", [{"identity": "d", "strength": 30}], "missing_overlap"),
        ("conflict", [{"identity": "c", "strength": 40}], "overlap_conflict"),
    ]:
        for screen in sequence[:2]:
            store.append_page(variant, screen)
        store.append_page(variant, sequence[2] | {"rows": replacement})
        store.append_page(variant, sequence[3])
        checkpoint = store.finalize_checkpoint(variant)
        assert checkpoint["complete"] is False
        assert {"reason": reason, "page_index": 2} in checkpoint["gaps"]
        assert checkpoint["last_verified_anchor"] == "c"

    (day_dir / sequence[2]["source"]).write_bytes(b"")
    assert store.load_checkpoint("single")["complete"] is False
    assert {
        "reason": "invalid_original", "page_index": 2, "path": sequence[2]["source"],
    } in store.load_checkpoint("single")["gaps"]


def hk_frames(tmp_path):
    frames = tmp_path / DAY / "frames"
    frames.mkdir(parents=True)

    def original(name):
        path = frames / f"{name}.png"
        path.write_bytes(b"offline original")
        return f"frames/{path.name}"

    roster = {}
    for index, (name, count) in enumerate(HK_SUBPOOLS.items(), start=1):
        source = original(f"leaf-{index}")
        roster[name] = [
            member(
                f"{index}{row:03}.HK", market="HK", data_date=None, strength=50,
                signals=[], source=source,
            )
            for row in range(1, count + 1)
        ]
    return original, roster


def capture_hk(visual_mod, tmp_path, *, include_hit=False):
    original, roster = hk_frames(tmp_path)
    if include_hit:
        roster["香港港股宽基ETF"][0].update(
            data_date=TRADE_DAY, strength=15, signals=["凉转寒"],
            detail_source=original("detail-2001"),
        )
    day_pool = collection_recovery.daily_pool_dir(tmp_path, DAY)
    args = replay_args(tmp_path, "17")
    state = {}
    parent = group(
        "香港ETF", market="HK", version="hk-v2", strength=13, temperature="凉",
        data_date=TRADE_DAY,
    )
    calendar = {"builtin": True}
    board_read(
        visual_mod, state, replay_args(tmp_path, "16"), [parent | {"version": "hk-v1"}],
        applicability=calendar, archive=True,
    )
    assert board_read(
        visual_mod, state, args, [parent], applicability=calendar, archive=True,
    )["candidates"] == ["香港ETF"]
    directory = [
        subpool_row(
            name, 100 if index == 0 else 10, "热" if index == 0 else "凉",
            kind="etf_group", inverse_proxy=index == 0, source=original(f"dir-{index}"),
        )
        for index, name in enumerate(roster)
    ] + [
        subpool_row(
            f"其他{i}", 50, "平", kind="etf_group", source=original(f"other-{i}"),
        )
        for i in range(7)
    ]
    directory_frame = original("directory")
    pending = member_read(
        visual_mod, state, args, "香港ETF", directory, archive=True,
        source=directory_frame, tail_evidence=directory_frame, class_version="hk-v2",
    )
    assert pending["pending_subpools"] == list(HK_SUBPOOLS)
    for index, (name, rows) in enumerate(roster.items(), start=33):
        saved = member_read(
            visual_mod, state, args, "香港ETF", rows, minute=index, archive=True,
            source=rows[0]["source"], tail_evidence=rows[0]["source"],
            page="subpool_components", subpool=name,
            subpool_identity=["HK", "etf_group", name], class_version="hk-v2",
        )
    assert saved["complete"] is True
    return day_pool, args, state, parent, directory, original


def test_ac3_hk_etf_53_row_zero_hit_same_day_second_tab_reuses_lockfree_pool_with_zero_duplicate(  # noqa: E501
    visual_mod, tmp_path,
):
    day_pool, args, state, parent, _, _ = capture_hk(visual_mod, tmp_path)
    recorded = set(day_pool.glob("*.json"))
    assert len(recorded) == 7

    second = SimpleNamespace(**(vars(args) | {"launch": "e" * 32}))
    check = board(
        f"{TRADE_DAY}T17:42:00", f"{TRADE_DAY}T17:30+08:00", [parent],
    )
    check = visual_mod.with_builtin_applicability(check, DAY, enabled=True)
    launched_at = visual_mod.instant(f"{TRADE_DAY}T17:40+08:00")
    reason = visual_mod.probe_scan_reason(
        state, second, check, visual_mod.page_time(check),
        visual_mod.instant(check["observed_at"]), launched_at,
    )
    assert reason is None
    assert set(day_pool.glob("*.json")) == recorded
    export = visual_mod.export_visual_evidence(SimpleNamespace(
        day=DAY, launch=second.launch, launched_at=launched_at.isoformat(),
        cutoff=f"{TRADE_DAY}T17:45+08:00", pool_input=day_pool, output=None, input=None,
    ))
    assert export["classes"]["香港ETF"]["subpool_coverage"]["zero_hit_complete"]
    assert {
        leaf["subpool"]: len(leaf["members"]) for leaf in export["subpool_observations"]
    } == HK_SUBPOOLS
    assert sum(len(leaf["members"]) for leaf in export["subpool_observations"]) == 53
    request = tmp_path / "reuse.json"
    request.write_text(json.dumps({
        "observed_at": check["observed_at"], "page_timestamp": check["page_timestamp"],
        "board_row": parent,
    }))
    request.chmod(0o600)
    decision = visual_mod.reuse_command(
        SimpleNamespace(**vars(second), op="plan", input=request),
        visual_mod.instant(second.slot),
    )
    assert decision["action"] == "reuse_complete"
    assert decision["collection_metrics"]["frames_captured"] == 0
    assert decision["collection_metrics"]["duplicate_reads"] == 0
    assert decision["collection_metrics"]["reused_members"] == 53

    barrier = Barrier(2, timeout=5)

    def same_instant_write(name, launch):
        barrier.wait()
        return collection_recovery.write_pool_record(
            day_pool, DAY, "subpool_observations",
            export["subpool_observations"][0] | {
                "group": name, "observed_at": f"{TRADE_DAY}T17:46:00.123456+08:00",
            },
            launch=launch,
        )

    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(same_instant_write, "一", args.launch)
        second_write = workers.submit(same_instant_write, "二", second.launch)
        assert first.result(timeout=5) != second_write.result(timeout=5)
    assert len(set(day_pool.glob("*.json")) - recorded) == 2
    pool = collection_recovery.load_daily_pool(day_pool, DAY)
    assert {
        row["group"] for row in pool["subpool_observations"][-2:]
    } == {"一", "二"}
    assert not list(day_pool.rglob("*.lock"))
    assert not list(day_pool.glob(".tmp-*"))
    early = board(
        f"{TRADE_DAY}T15:59:59", f"{TRADE_DAY}T15:50+08:00", [parent],
    ) | {"complete": True}
    end = visual_mod.report_window_end(DAY)
    with pytest.raises(ValueError, match="timestamp"):
        visual_mod.eligible_observations(
            [early], visual_mod.instant(f"{TRADE_DAY}T16:00+08:00"), end, end,
        )


def test_ac3_incremental_add_remove_withdrawal_date_correction_and_missing_original(
    visual_mod, tmp_path,
):
    path, args, state, parent, directory, original = capture_hk(visual_mod, tmp_path)
    pool = collection_recovery.load_daily_pool(path, DAY)
    inverse, broad, leveraged, commodity = HK_SUBPOOLS
    incoming = next(row for row in directory if row["name"] == broad) | {
        "name": "香港新增ETF", "source": original("new-pool"),
    }

    def plan(rows=directory, changes=(), calendar=None):
        return collection_recovery.build_same_edition_reuse_plan(
            path.parent, parent,
            {"members": rows, "member_changes": list(changes)}, pool,
            calendar_context=calendar,
        )

    baseline = plan()
    assert baseline["action"] == "reuse_complete"
    assert baseline["reused_subpools"] == list(HK_SUBPOOLS)
    assert len(baseline["reused_members"]) == 53
    assert baseline["pending_details"] == []

    added = plan([*directory, incoming])
    assert added["action"] == "partial_refetch"
    assert added["pending_subpools"] == ["香港新增ETF"]
    assert added["reused_subpools"] == list(HK_SUBPOOLS)

    changed = plan([
        row | {"instrument_type": "industry"} if row["name"] == broad else row
        for row in directory
    ])
    assert changed["action"] == "partial_refetch"
    assert changed["pending_subpools"] == [broad]
    assert changed["reused_subpools"] == [inverse, leveraged, commodity]

    without_commodity = [row for row in directory if row["name"] != commodity]
    removed = plan(without_commodity, [{
        "subpool": broad, "instrument_id": "2001.HK", "withdrawn": True,
    }])
    assert removed["action"] == "recompute_only"
    assert removed["pending_subpools"] == removed["pending_details"] == []
    assert removed["reused_subpools"] == [inverse, broad, leveraged]
    assert len(removed["recomputed_result"]["members"]) == 36
    assert all(row["instrument_id"] != "2001.HK"
               for row in removed["recomputed_result"]["members"])

    correction = {
        "subpool": broad, "instrument_id": "2002.HK", "data_date": TRADE_DAY,
        "signals": ["凉转寒"], "strength": 15,
    }
    new_hit = plan(changes=[correction])
    assert new_hit["action"] == "partial_refetch"
    assert new_hit["pending_subpools"] == []
    assert new_hit["pending_details"] == ["2002.HK"]

    detail = original("2002-detail")
    proven = plan(changes=[correction | {"detail_source": detail}])
    assert proven["action"] == "recompute_only"
    assert proven["pending_subpools"] == proven["pending_details"] == []
    assert [row["instrument_id"] for row in proven["recomputed_result"]["hits"]] == [
        "2002.HK",
    ]

    stale = plan(changes=[correction | {"data_date": "2026-12-11"}])
    assert stale["action"] == "recompute_only"
    assert stale["pending_details"] == stale["recomputed_result"]["hits"] == []

    proof_only = plan(calendar={"targets": {"HK": TRADE_DAY}})
    assert proof_only["action"] == "recompute_only"
    assert proof_only["pending_subpools"] == proof_only["pending_details"] == []
    assert len(proof_only["recomputed_result"]["members"]) == 53

    missing = path.parent / "frames/leaf-3.png"
    missing.unlink()
    absent = plan()
    assert absent["action"] == "partial_refetch"
    assert absent["pending_subpools"] == [leveraged]
    assert absent["reused_subpools"] == [inverse, broad, commodity]
    assert absent["pending_details"] == []
    assert absent["missing_originals"] == ["frames/leaf-3.png"]
    export = visual_mod.export_visual_evidence(SimpleNamespace(
        day=DAY, launch=args.launch, launched_at=f"{TRADE_DAY}T16:00+08:00",
        cutoff=f"{TRADE_DAY}T17:45+08:00", pool_input=path, output=None, input=None,
    ))
    assert export["classes"]["香港ETF"]["complete"] is False
    assert export["classes"]["香港ETF"]["pending_subpools"] == [leveraged]
    new_args = replay_args(tmp_path, "18")
    now = board(
        f"{TRADE_DAY}T18:01:00", f"{TRADE_DAY}T17:30+08:00", [parent],
    )
    now = visual_mod.with_builtin_applicability(now, DAY, enabled=True)
    queued = visual_mod.board_observation(
        state, new_args, now, visual_mod.instant(now["observed_at"]),
    )
    assert queued["candidates"] == ["香港ETF"]
    progress = state["active"]["candidates"]["香港ETF"]["subpools"]
    assert visual_mod.unfinished_drilldowns(progress) == [leveraged]
    refreshed = member_read(
        visual_mod, state, new_args, "香港ETF", [*directory, incoming], minute="02",
        class_version="hk-v2", page_timestamp=f"{TRADE_DAY}T17:30+08:00",
        source=original("updated-directory"),
        tail_evidence="frames/updated-directory.png",
        archive=True,
    )
    assert refreshed["pending_subpools"] == [leveraged, "香港新增ETF"]
    replayed = visual_mod.export_visual_evidence(SimpleNamespace(
        day=DAY, launch=args.launch, launched_at=f"{TRADE_DAY}T16:00+08:00",
        cutoff=f"{TRADE_DAY}T18:10+08:00", pool_input=path, output=None, input=None,
    ))
    assert replayed["classes"]["香港ETF"]["pending_subpools"] == [
        leveraged, "香港新增ETF",
    ]
    missing.write_bytes(b"")
    assert plan()["pending_subpools"] == [leveraged]
    missing.unlink()
    missing.symlink_to(path.parent / "frames/leaf-4.png")
    assert plan()["pending_subpools"] == [leveraged]


def test_ac4_metrics_compare_initial_reuse_and_resume_without_dropping_coverage(
    tmp_path,
):
    store = collection_recovery.PageCheckpointStore(tmp_path, DAY)
    day_dir = tmp_path / DAY
    screens = [
        page(day_dir, "metric", 0, ["a", "b"], head=True, count=5),
        page(day_dir, "metric", 1, ["b", "c"], count=5),
        page(day_dir, "metric", 2, ["c", "d"], count=5),
        page(day_dir, "metric", 3, ["d", "e"], tail=True, count=5),
    ]
    clock = ManualClock()
    runner = collection_recovery.BoundedCollectionRunner(
        store, collection_recovery.RecoveryPolicy(), clock,
    )
    initial_source = ScriptedPageSource(clock, {"initial": [(1, p) for p in screens]})
    initial = runner.collect_class_sequence(
        [{"scope_key": "initial"}], initial_source,
    )
    reuse_source = ScriptedPageSource(clock, {})
    reuse = runner.collect_class_sequence([{"scope_key": "initial"}], reuse_source)
    resume_source = ScriptedPageSource(clock, {
        "resume": [(1, screens[0]), (1, screens[1]), (2, {"reason": "session_lost"}),
                   (1, screens[2]), (1, screens[3])],
    })
    resume = runner.collect_class_sequence([{"scope_key": "resume"}], resume_source)
    comparison = collection_recovery.compare_collection_runs(
        initial["metrics"], reuse["metrics"], resume["metrics"],
        initial_roster=initial["classes"]["initial"],
        reuse_roster=reuse["classes"]["initial"],
        resume_roster=resume["classes"]["resume"],
    )
    assert reuse_source.reads == []
    metric_fields = (
        "total_elapsed_ms", "effective_capture_ms", "wait_and_retry_ms",
        "max_no_progress_ms", "frames_captured", "duplicate_reads", "reused_classes",
        "reused_members",
    )
    assert {
        label: tuple(comparison[label][field] for field in metric_fields)
        for label in ("initial", "reuse", "resume")
    } == {
        "initial": (4000, 4000, 0, 1000, 4, 0, 0, 0),
        "reuse": (0, 0, 0, 0, 0, 0, 1, 5),
        "resume": (8000, 4000, 4000, 5000, 4, 0, 0, 0),
    }
    assert comparison["resume"]["retry_counts"]["session"] == {"used": 1, "limit": 1}
    assert comparison["resume"]["timeout_count"] == 0
    assert comparison["resume"]["skipped_classes"] == comparison["resume"]["gaps"] == []
    assert comparison["coverage_parity"] == {"reuse": {}, "resume": {}}
    degraded = collection_recovery.compare_collection_runs(
        initial["metrics"], reuse["metrics"], resume["metrics"],
        initial_roster=initial["classes"]["initial"],
        reuse_roster=reuse["classes"]["initial"],
        resume_roster=resume["classes"]["resume"] | {
            "rows": resume["classes"]["resume"]["rows"][:-1], "tail_seen": False,
        },
    )
    assert degraded["coverage_parity"]["resume"]["missing"] == ["e"]
    assert degraded["coverage_parity"]["resume"]["tail_seen"] == [True, False]


def test_checkpoint_rejects_bad_page_without_consuming_index_and_checks_scope(tmp_path):
    store = collection_recovery.PageCheckpointStore(tmp_path, DAY)
    day_dir = tmp_path / DAY
    scope = {"page": "class_components", "group": "甲", "version": ["class", "v2"],
             "row_date": TRADE_DAY}
    first = page(day_dir, "first", 0, ["a", "b"], head=True, count=3) | scope
    first["rows"][1]["source"] = first["source"]
    store.append_page("class", first)
    bad = page(day_dir, "bad", 1, ["c", "d"], tail=True, count=3) | scope
    assert store.append_page("class", bad)["accepted"] is False
    assert store.resume_anchor("class") == {"page_index": 0, "identity": "b"}
    assert not (day_dir / "checkpoints/class/page-0001.json").exists()

    last = page(day_dir, "last", 1, ["b", "c"], tail=True, count=3) | scope
    last["rows"][0]["source"] = last["source"]
    for mismatch in ({"group": "乙"}, {"version": ["class", "v3"]}):
        assert store.append_page("class", last | mismatch)["accepted"] is False
    assert store.append_page("class", last)["accepted"] is True
    result = store.finalize_checkpoint("class")
    assert result["complete"] is True
    assert result["scope_binding"]["group"] == "甲"
    assert [row["identity"] for row in result["rows"]] == list("abc")
    assert {"missing_overlap", "scope_mismatch"} <= {
        attempt["reason"] for attempt in result["rejected_attempts"]
    }


@pytest.mark.parametrize(
    ("count_proof", "field"),
    [
        ({"removed_count": 1}, "removed_evidence"),
        ({"non_instrument_count": 1}, "non_instrument_evidence"),
        ({"tail_reconciled": True}, "reconciliation_evidence"),
    ],
)
def test_checkpoint_rejects_missing_adjustment_original(tmp_path, count_proof, field):
    store = collection_recovery.PageCheckpointStore(tmp_path, DAY)
    day_dir = tmp_path / DAY
    count = 1 if "tail_reconciled" in count_proof else 2
    screen = page(day_dir, "one", 0, ["a"], head=True, tail=True, count=count)
    store.append_page(
        "class", screen | count_proof | {field: "missing.png"},
    )
    assert store.finalize_checkpoint("class")["complete"] is False


def test_identical_screens_exhaust_no_progress_budget_and_skip_only_one_class(tmp_path):
    store = collection_recovery.PageCheckpointStore(tmp_path, DAY)
    day_dir = tmp_path / DAY
    clock = ManualClock()
    runner = collection_recovery.BoundedCollectionRunner(
        store, collection_recovery.RecoveryPolicy(max_no_progress_s=6), clock,
    )
    first = page(day_dir, "repeat", 0, ["a"], head=True, count=2)
    repeats = [first | {"page_index": index, "head_seen": False} for index in (1, 2, 3)]
    second = page(day_dir, "other", 0, ["x"], head=True, tail=True, count=1)
    source = ScriptedPageSource(clock, {
        "repeat": [(1, first), *((1, screen) for screen in repeats)],
        "other": [(1, second)],
    })
    result = runner.collect_class_sequence(
        [{"scope_key": "repeat"}, {"scope_key": "other"}], source,
    )
    assert result["classes"]["repeat"]["status"] == "skipped_with_gap"
    assert result["classes"]["repeat"]["gaps"][-1]["reason"] == "no_progress"
    assert result["classes"]["other"]["complete"] is True


def test_metadata_export_preserves_earlier_cutoff(visual_mod, tmp_path):
    path = collection_recovery.daily_pool_dir(tmp_path, DAY)
    for hour, count in ((9, 1), (10, 2)):
        for kind in ("reuse_summary", "collection_metrics"):
            collection_recovery.write_pool_record(path, DAY, kind, {
                "observed_at": f"{DAY}T{hour:02}:00+08:00", "reused_classes": count,
            })
    exported = visual_mod.export_visual_evidence(SimpleNamespace(
        day=DAY, launch="b" * 32, launched_at=f"{TRADE_DAY}T16:00+08:00",
        cutoff=f"{DAY}T09:30+08:00", pool_input=path, output=None, input=None,
    ))
    assert exported["reuse_summary"]["reused_classes"] == 1
    assert exported["collection_metrics"]["reused_classes"] == 1


@pytest.mark.parametrize("replacement", [
    {"strength": 85, "temperature": "热"}, {"indicator": "flashing_yellow"},
    {"strength": 42}, {"version": "hk-v1"},
])
def test_reuse_plan_rejects_unverified_current_board(visual_mod, tmp_path, replacement):
    path, args, _, parent, _, _ = capture_hk(visual_mod, tmp_path)
    request = tmp_path / "current.json"
    request.write_text(json.dumps({
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00",
        "board_row": parent | replacement,
    }))
    request.chmod(0o600)
    result = visual_mod.reuse_command(
        SimpleNamespace(**vars(args), op="plan", input=request),
        visual_mod.instant(args.slot),
    )
    assert result["action"] == "full_scan"
    assert result["reused_members"] == []


def test_reuse_binds_distinct_subpool_and_member_identities(visual_mod, tmp_path):
    path, _, _, parent, directory, _ = capture_hk(visual_mod, tmp_path)
    pool = collection_recovery.load_daily_pool(path, DAY)
    updated = [
        row | {"instrument_id": "renamed-id"} if index == 1 else row
        for index, row in enumerate(directory)
    ]
    assert collection_recovery.build_same_edition_reuse_plan(
        path.parent, parent, {"members": updated}, pool,
    )["pending_subpools"] == ["香港港股宽基ETF"]
    rows = [
        {"market": market, "instrument_type": "ETF", "instrument_id": "SHARED",
         "subpool": subpool}
        for market, subpool in (("HK", "A"), ("US", "A"), ("HK", "B"))
    ]
    with pytest.raises(ValueError, match="ambiguous"):
        collection_recovery.recompute_local_member_changes(
            path.parent, rows, [{"instrument_id": "SHARED", "withdrawn": True}],
            direction="short", row_date=TRADE_DAY,
        )
    change = rows[0] | {"withdrawn": True}
    result = collection_recovery.recompute_local_member_changes(
        path.parent, rows, [change], direction="short", row_date=TRADE_DAY,
    )
    assert result["members"] == rows[1:]


def test_reuse_recomputes_stale_and_unmapped_members_without_inventing_date(
    visual_mod, tmp_path,
):
    path, _, _, parent, _, original = capture_hk(visual_mod, tmp_path)
    pool = collection_recovery.load_daily_pool(path, DAY)
    broad = "香港港股宽基ETF"
    leaf = next(row for row in pool["subpool_observations"] if row["subpool"] == broad)
    first, second = leaf["members"][:2]
    del leaf["members"][:2]
    first |= {"data_date": "2026-12-11", "signals": ["凉转寒"], "strength": 15}
    detail = original("saved-detail")
    second |= {"data_date": TRADE_DAY, "signals": ["凉转寒"], "strength": 15,
               "detail_source": detail}
    leaf["stale_members"] = [first]
    leaf["missing_date_proof_members"] = [second]
    changes = [{
        "market": "HK", "instrument_type": "ETF", "instrument_id": "2001.HK",
        "subpool": broad, "data_date": TRADE_DAY, "detail_source": detail,
    }]
    result = collection_recovery.build_same_edition_reuse_plan(
        path.parent, parent, {"member_changes": changes}, pool,
        calendar_context={"targets": {"HK": TRADE_DAY}},
    )
    assert result["action"] == "recompute_only"
    assert result["reused_subpools"] == list(HK_SUBPOOLS)
    assert len(result["reused_members"]) == 53
    assert [row["instrument_id"] for row in result["recomputed_result"]["hits"]] == [
        "2001.HK", "2002.HK",
    ]
    del second["data_date"]
    result = collection_recovery.build_same_edition_reuse_plan(
        path.parent, parent, None, pool,
        calendar_context={"targets": {"HK": TRADE_DAY}},
    )
    assert result["recomputed_result"]["hits"] == []
    assert result["pending_details"] == ["2002.HK"]


def test_retained_anchor_requires_prior_matching_manifest_and_supports_consumers(
    visual_mod, tmp_path,
):
    from trend_v3.paper_facts import resolved_subpool_hits
    from trend_v3.paper_visual_revision import confirmed_children

    path, _, _, parent, directory, _ = capture_hk(visual_mod, tmp_path)
    pool = collection_recovery.load_daily_pool(path, DAY)
    [old] = pool["member_observations"]
    leaves = pool["subpool_observations"]
    stamps = [old["observed_at"], old["page_timestamp"]]
    latest = old | {
        "observed_at": f"{TRADE_DAY}T17:39:00+08:00",
        "retained_manifest_anchors": dict.fromkeys(HK_SUBPOOLS, stamps),
    }
    pool["member_observations"].append(latest)
    assert confirmed_children(latest, "short", leaves, prior_manifests=[old]) == {
        leaf["subpool"]: leaf for leaf in leaves
    }
    active = latest | {
        "subpool_coverage": {
            "completed_subpools": list(HK_SUBPOOLS), "direct_hits": [],
        },
    }
    direct = leaves[1]
    assert resolved_subpool_hits(pool, direct, active) == []
    assert collection_recovery.build_same_edition_reuse_plan(
        path.parent, parent, {"members": directory}, pool,
    )["action"] == "reuse_complete"
    assert confirmed_children(
        latest, "short", leaves, prior_manifests=[old],
        since=visual_mod.instant(f"{TRADE_DAY}T17:33:00+08:00"),
    ) is None
    for forged in (
        old | {"direction": "long"}, old | {"breadcrumb": "wrong"},
        old | {"observed_at": f"{TRADE_DAY}T17:31:00+08:00"},
    ):
        assert confirmed_children(
            latest, "short", leaves, prior_manifests=[forged],
        ) is None


def test_original_refs_allow_fragments_and_detect_whole_directory_deletion(
    visual_mod, tmp_path,
):
    path, args, _, _, _, _ = capture_hk(visual_mod, tmp_path)
    day_dir = path.parent
    non_frame = day_dir / "originals"
    non_frame.mkdir()
    (non_frame / "read.jpg").write_bytes(b"real original")
    originals = collection_recovery.verify_original_files(day_dir, [
        {"source": "originals/read.jpg#row=1"},
        {"source": "frames/leaf-1.png#row=4"},
    ])
    assert originals["valid"] == ["originals/read.jpg#row=1", "frames/leaf-1.png#row=4"]
    (day_dir / "frames").rename(day_dir / "removed-frames")
    exported = visual_mod.export_visual_evidence(SimpleNamespace(
        day=DAY, launch=args.launch, launched_at=f"{TRADE_DAY}T16:00+08:00",
        cutoff=f"{TRADE_DAY}T17:45+08:00", pool_input=path, output=None, input=None,
    ))
    assert exported["classes"]["香港ETF"]["complete"] is False
    assert exported["classes"]["香港ETF"]["pending_subpools"] == list(HK_SUBPOOLS)


def offline_hourly_cli(tmp_path, *, slot=f"{TRADE_DAY}T17:00+08:00"):
    home = tmp_path.resolve()
    root = home / ".local/share/trend-animals"
    evidence = root / "reports/_evidence"
    receipt = home / ".config/trend-animals/daily-state" / f"{DAY}.launch.json"
    launch = "a" * 32
    started = f"{TRADE_DAY}T16:00+08:00"

    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_text(json.dumps(value))
        path.chmod(0o600)
        return str(path)

    write(receipt, {
        "home": str(home), "root": str(root), "launch": launch, "day": DAY,
        "name": f"trend507-{DAY}", "terminal": "t1",
        "created_ms": int(datetime.fromisoformat(started).timestamp() * 1000),
        "argv": ["codex"], "tab": "tab", "space": "space",
    })
    skill = SERVICE / ".agents/skills/trend-v3-daily-report"
    command = [
        sys.executable, str(skill / "hourly_visual.py"), "--state",
        str(evidence / ".hourly-visual.json"), "--day", DAY,
        "--launch", launch, "--slot", slot,
    ]

    def invoke(*args, error=None):
        result = subprocess.run(
            [*command, *args], env=os.environ | {"HOME": str(home)},
            capture_output=True, text=True, timeout=8,
        )
        if error:
            assert result.returncode != 0
            assert error in result.stderr
            return None
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    return SimpleNamespace(
        call=invoke, write=write, evidence=evidence, day_dir=evidence / DAY,
        launch=launch,
    )


def test_hourly_checkpoint_cli_requires_complete_bound_scope_and_reports_metrics(
    tmp_path,
):
    cli = offline_hourly_cli(tmp_path)
    proof = board(
        f"{TRADE_DAY}T17:05:00", f"{TRADE_DAY}T17:00+08:00",
        [group("A", data_date=TRADE_DAY)],
    )
    first = page(cli.day_dir, "head", 0, ["A"], head=True, tail=True, count=1) | {
        "observed_at": f"{TRADE_DAY}T17:01:00+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:00+08:00",
        "page": proof["page"], "group": proof["group"],
    }
    request = cli.write(tmp_path / "first.json", first)
    board_input = cli.write(tmp_path / "board.json", proof)
    skip = cli.write(tmp_path / "skip.json", {"reason": "scroll_unresponsive"})
    cli.call("checkpoint", "--op", "skip", "--scope-key", "missed", skip,
             error="retry")
    cli.call("checkpoint", "--op", "append", "--scope-key", "ready", request)
    assert cli.call("checkpoint", "--op", "resume", "--scope-key", "ready")[
        "anchor"
    ] == {"identity": "A", "page_index": 0}
    cli.call("board", "--checkpoint-scope", "ready", board_input, error="finalized")
    final = cli.call("checkpoint", "--op", "finalize", "--scope-key", "ready")
    assert final["collection_metrics"]["frames_captured"] == 1
    assert cli.call("board", "--checkpoint-scope", "ready", board_input)["status"] in {
        "baseline", "current",
    }
    skip = cli.write(tmp_path / "skip.json", {
        "reason": "scroll_unresponsive", "retry_used": 2, "retry_limit": 2,
        "timeout_count": 3, "elapsed_ms": 60000, "max_no_progress_ms": 60000,
        "observed_at": f"{TRADE_DAY}T17:10+08:00",
    })
    gap = cli.call("checkpoint", "--op", "skip", "--scope-key", "missed", skip)
    assert gap["collection_metrics"]["timeout_count"] == 3
    cli.call("board", "--checkpoint-scope", "missed", board_input, error="finalized")
    cli.call("members", "--checkpoint-scope", "missed", board_input, error="finalized")


def test_concurrent_hourly_cli_preserves_private_checkpoint_and_pool_records(tmp_path):
    cli = offline_hourly_cli(tmp_path)
    gate = Barrier(3, timeout=5)

    def run(scope):
        screen = page(cli.day_dir, scope, 0, [scope], head=True, tail=True, count=1)
        screen |= {
            "observed_at": f"{TRADE_DAY}T17:02+08:00",
            "page_timestamp": f"{TRADE_DAY}T17:00+08:00",
        }
        path = cli.write(tmp_path / f"{scope}.json", screen)
        gate.wait()
        cli.call("checkpoint", "--op", "append", "--scope-key", scope, path)
        return cli.call("checkpoint", "--op", "finalize", "--scope-key", scope)

    def apply():
        path = cli.write(tmp_path / "parallel-reuse.json", {
            "observed_at": f"{TRADE_DAY}T17:02+08:00",
            "page_timestamp": f"{TRADE_DAY}T17:00+08:00",
            "board_row": {"name": "unknown"},
        })
        gate.wait()
        return cli.call("reuse", "--op", "apply", path)

    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = [executor.submit(run, scope) for scope in ("one", "two")]
        applied = executor.submit(apply)
        results = [future.result(timeout=12) for future in futures]
        assert applied.result(timeout=12)["action"] == "full_scan"
    assert all(result["complete"] for result in results)
    pool = collection_recovery.load_daily_pool(cli.day_dir / "pool", DAY)
    metrics = pool["_metadata_records"]["collection_metrics"]
    assert {event.get("scope_key") for event in metrics} == {"one", "two", None}
    assert not list(cli.day_dir.rglob("*.lock"))


def test_reuse_apply_replays_withdrawal_then_accepts_only_pending_subpool(
    visual_mod, tmp_path,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_facts import resolved_subpool_hits
    from trend_v3.paper_visual_revision import complete_class

    cli = offline_hourly_cli(tmp_path)
    path, args, state, parent, directory, original = capture_hk(
        visual_mod, cli.evidence, include_hit=True,
    )
    cli.write(cli.evidence / ".hourly-visual.json", state)
    assert export_at(
        visual_mod, args, f"{TRADE_DAY}T17:38+08:00",
    )["classes"]["香港ETF"]["subpool_coverage"]["direct_hits"][0][
        "instrument_id"
    ] == "2001.HK"
    request = {
        "observed_at": f"{TRADE_DAY}T17:42:00+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30:00+08:00",
        "board_row": parent,
        "manifest": {"member_changes": [{
            "subpool": "香港港股宽基ETF", "market": "HK", "instrument_type": "ETF",
            "instrument_id": "2001.HK", "withdrawn": True,
        }]},
    }
    response = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "reuse.json", request),
    )
    assert response["action"] == "recompute_only"
    cutoff = f"{TRADE_DAY}T17:43+08:00"
    after = export_at(visual_mod, args, cutoff)
    assert after["classes"]["香港ETF"]["subpool_coverage"]["zero_hit_complete"] is True
    assert export_at(
        visual_mod, args, f"{TRADE_DAY}T17:38+08:00",
    )["classes"]["香港ETF"]["subpool_coverage"]["direct_hits"]
    projection = {
        "board_version": f"{TRADE_DAY}T17:30:00+08:00",
        "collection": {"parent_board": {"groups": [parent]}},
    }
    readiness = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff), [path],
    )
    assert readiness["ready_classes"] == ["香港ETF"]

    missing = "香港杠杆做多ETF"
    (path.parent / "frames/leaf-3.png").unlink()
    request.pop("manifest")
    request["observed_at"] = f"{TRADE_DAY}T17:44:00+08:00"
    response = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "repair.json", request),
    )
    assert response["pending_subpools"] == [missing]
    fresh = original("replacement-leaf")
    rows = [
        member(f"3{row:03}.HK", market="HK", data_date=None, strength=50, source=fresh)
        for row in range(1, 18)
    ]
    leaf = {
        "group": "香港ETF", "subpool": missing,
        "subpool_identity": ["HK", "etf_group", missing], "page": "subpool_components",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00",
        "observed_at": f"{TRADE_DAY}T17:45+08:00", "class_version": "hk-v2",
        "member_count": 17, "source": fresh, "tail_seen": True, "tail_evidence": fresh,
        "members": rows,
    }
    result = cli.call("members", cli.write(tmp_path / "replacement.json", leaf))
    assert result["complete"] is True
    assert export_at(
        visual_mod, args, f"{TRADE_DAY}T17:46+08:00",
    )["classes"]["香港ETF"]["subpool_coverage"]["zero_hit_complete"] is True
    added = "新增分类"
    directory_frame = original("new-directory")
    request["manifest"] = {
        "members": [*directory, subpool_row(
            added, 10, "凉", kind="etf_group", source=directory_frame,
        )],
        "member_count": 12, "source": directory_frame,
        "tail_seen": True, "tail_evidence": directory_frame,
    }
    request["observed_at"] = f"{TRADE_DAY}T17:47:00+08:00"
    added_plan = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "add.json", request),
    )
    assert added_plan["pending_subpools"] == [added]
    newest = original("new-leaf")
    cli.call("members", cli.write(tmp_path / "new-leaf.json", leaf | {
        "subpool": added, "subpool_identity": ["HK", "etf_group", added],
        "observed_at": f"{TRADE_DAY}T17:48+08:00",
        "member_count": 1, "source": newest, "tail_evidence": newest,
        "members": [member("5001.HK", market="HK", strength=40, data_date=None,
                           source=newest)],
    }))
    cutoff = f"{TRADE_DAY}T17:49+08:00"
    updated = export_at(visual_mod, args, cutoff)
    active = updated["classes"]["香港ETF"]
    assert active["subpool_coverage"]["completed_subpools"] == [*HK_SUBPOOLS, added]
    [projected_parent] = updated["board"]["rows"]
    scope = ("HK", TRADE_DAY, ["class", "hk-v2"], "short")
    window = visual_mod.report_window_end(DAY) - timedelta(days=1)
    _, manifest = complete_class(
        updated, projected_parent, "香港ETF", scope, window, visual_mod.instant(cutoff),
    )
    assert set(manifest["retained_manifest_anchors"]) == set(HK_SUBPOOLS)
    retained = next(
        reading for reading in reversed(updated["subpool_observations"])
        if reading["subpool"] == "香港港股宽基ETF"
    )
    assert resolved_subpool_hits(updated, retained, active) == []
    assert wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff), [path],
    )["ready_classes"] == ["香港ETF"]
    assert cli.call(
        "reuse", "--op", "plan", cli.write(tmp_path / "next-plan.json", {
            **{key: value for key, value in request.items() if key != "manifest"},
            "observed_at": cutoff,
        }),
    )["action"] == "reuse_complete"
    earlier = export_at(visual_mod, args, f"{TRADE_DAY}T17:43+08:00")
    assert earlier["reuse_summary"]["observed_at"] == f"{TRADE_DAY}T17:42:00+08:00"
    assert earlier["collection_metrics"]["frames_captured"] == 0


@pytest.mark.parametrize("change", ["request-alias", "archived-withdrawal", "bounce"])
def test_reuse_rejects_calendar_revocation_and_prior_epoch(
    visual_mod, tmp_path, change,
):
    _, _, state, parent, _, _ = capture_hk(visual_mod, tmp_path)
    at = f"{TRADE_DAY}T17:42:00+08:00"
    updated = f"{TRADE_DAY}T17:30:00+08:00"
    args = replay_args(tmp_path, "17")
    withdrawal = {"targets": {"hk_equity": None}}
    if change == "archived-withdrawal":
        args = replay_args(tmp_path, "18")
        board_read(
            visual_mod, state, args, [parent], applicability=withdrawal, archive=True,
        )
        at, updated = f"{TRADE_DAY}T18:42:00+08:00", f"{TRADE_DAY}T18:30:00+08:00"
    elif change == "bounce":
        board_read(visual_mod, state, replay_args(tmp_path, "18"),
                   [parent | {"version": "other"}], archive=True)
        args = replay_args(tmp_path, "19")
        board_read(visual_mod, state, args, [parent], archive=True)
        at, updated = f"{TRADE_DAY}T19:42:00+08:00", f"{TRADE_DAY}T19:30:00+08:00"
    request = tmp_path / "reuse-request.json"
    payload = {"observed_at": at, "page_timestamp": updated, "board_row": parent}
    if change == "request-alias":
        payload["applicability"] = withdrawal
    request.write_text(json.dumps(payload))
    request.chmod(0o600)
    result = visual_mod.reuse_command(
        SimpleNamespace(**vars(args), op="plan", input=request),
        visual_mod.instant(args.slot),
    )
    assert result["action"] == "full_scan"
    assert result["reused_members"] == []


def test_cn_equity_alias_withdrawal_revokes_cn_reuse(visual_mod, tmp_path):
    args = replay_args(tmp_path, "17")
    day_dir = tmp_path / DAY
    day_dir.mkdir()
    (day_dir / "member.jpg").write_bytes(b"offline original")
    parent = group(
        "A股", market="CN", version="v2", strength=85, temperature="热",
        data_date=TRADE_DAY,
    )
    state = {}
    board_read(
        visual_mod, state, replay_args(tmp_path, "16"), [parent | {"version": "v1"}],
        applicability={"builtin": True}, archive=True,
    )
    board_read(
        visual_mod, state, args, [parent], applicability={"builtin": True},
        archive=True,
    )
    observed = member_read(
        visual_mod, state, args, "A股", [
            member("600001.SH", market="CN", instrument_type="stock",
                   strength=40, data_date=TRADE_DAY, source="member.jpg"),
        ],
        source="member.jpg", tail_evidence="member.jpg", class_version="v2",
        archive=True,
    )
    assert observed["complete"]
    request = tmp_path / "cn-reuse.json"
    payload = {
        "board_row": parent, "observed_at": f"{TRADE_DAY}T17:42:00+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30:00+08:00",
    }
    for calendar, expected in (({}, "reuse_complete"), (
        {"targets": {"cn_equity": None}}, "full_scan",
    )):
        request.write_text(json.dumps(payload | {"applicability": calendar}))
        request.chmod(0o600)
        result = visual_mod.reuse_command(
            SimpleNamespace(**vars(args), op="plan", input=request),
            visual_mod.instant(args.slot),
        )
        assert result["action"] == expected


def test_reuse_apply_accepts_targeted_detail_without_truncating_roster(
    visual_mod, tmp_path,
):
    from test_t1_class_drilldown_gate import export_at

    cli = offline_hourly_cli(tmp_path)
    _, args, state, parent, _, original = capture_hk(visual_mod, cli.evidence)
    cli.write(cli.evidence / ".hourly-visual.json", state)
    subpool = "香港港股宽基ETF"
    identity = {"market": "HK", "instrument_type": "ETF", "instrument_id": "2001.HK"}
    request = cli.write(tmp_path / "plan.json", {
        "observed_at": f"{TRADE_DAY}T17:41+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00",
        "board_row": parent,
        "manifest": {"member_changes": [identity | {
            "subpool": subpool, "strength": 15, "signals": ["凉转寒"],
            "data_date": TRADE_DAY,
        }]},
    })
    decision = cli.call("reuse", "--op", "apply", request)
    assert decision["pending_subpools"] == []
    assert decision["pending_details"] == ["2001.HK"]
    assert decision["collection_metrics"]["frames_captured"] is None
    detail = original("new-detail")
    proof = {
        "observed_at": f"{TRADE_DAY}T17:43+08:00",
        "page": "subpool_components", "group": "香港ETF", "class_version": "hk-v2",
        "subpool": subpool, "subpool_identity": ["HK", "etf_group", subpool],
        "details_only": True, "members": [identity | {
            "data_date": TRADE_DAY, "detail_source": detail,
        }],
    }
    response = cli.call("members", cli.write(tmp_path / "detail.json", proof))
    assert response["complete"] is True
    assert len(response["members"]) == 7
    result = export_at(visual_mod, args, f"{TRADE_DAY}T17:44+08:00")["classes"]["香港ETF"]
    hits = result["subpool_coverage"]["direct_hits"]
    assert [hit["instrument_id"] for hit in hits] == ["2001.HK"]
