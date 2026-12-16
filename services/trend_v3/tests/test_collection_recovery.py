import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from test_daily_tab_schedule import board, group, member, subpool_row
from test_t1_class_drilldown_gate import (
    board_read,
    member_read,
    replay_args,
)
from test_t1_class_drilldown_gate import visual as visual

from trend_v3 import collection_recovery


DAY = "2026-12-15"
TRADE_DAY = "2026-12-14"
HK_SUBPOOLS = {
    "香港反向做空ETF": 13,
    "香港港股宽基ETF": 7,
    "香港杠杆做多ETF": 17,
    "香港商品ETF": 16,
}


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


def capture_hk(visual, tmp_path):
    original, roster = hk_frames(tmp_path)
    day_pool = collection_recovery.daily_pool_dir(tmp_path, DAY)
    args = replay_args(tmp_path, "17")
    state = {}
    parent = group(
        "香港ETF", market="HK", version="hk-v2", strength=13, temperature="凉",
        data_date=TRADE_DAY,
    )
    calendar = {"builtin": True}
    board_read(
        visual, state, replay_args(tmp_path, "16"), [parent | {"version": "hk-v1"}],
        applicability=calendar, archive=True,
    )
    assert board_read(
        visual, state, args, [parent], applicability=calendar, archive=True,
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
        visual, state, args, "香港ETF", directory, archive=True,
        source=directory_frame, tail_evidence=directory_frame, class_version="hk-v2",
    )
    assert pending["pending_subpools"] == list(HK_SUBPOOLS)
    for index, (name, rows) in enumerate(roster.items(), start=33):
        saved = member_read(
            visual, state, args, "香港ETF", rows, minute=index, archive=True,
            source=rows[0]["source"], tail_evidence=rows[0]["source"],
            page="subpool_components", subpool=name,
            subpool_identity=["HK", "etf_group", name], class_version="hk-v2",
        )
    assert saved["complete"] is True
    return day_pool, args, state, parent, directory, original


def test_ac3_hk_etf_53_row_zero_hit_same_day_second_tab_reuses_lockfree_pool_with_zero_duplicate(  # noqa: E501
    visual, tmp_path,
):
    day_pool, args, state, parent, _, _ = capture_hk(visual, tmp_path)
    recorded = set(day_pool.glob("*.json"))
    assert len(recorded) == 7

    second = SimpleNamespace(**(vars(args) | {"launch": "e" * 32}))
    check = board(
        f"{TRADE_DAY}T17:42:00", f"{TRADE_DAY}T17:30+08:00", [parent],
    )
    check = visual.with_builtin_applicability(check, DAY, enabled=True)
    launched_at = visual.instant(f"{TRADE_DAY}T17:40+08:00")
    reason = visual.probe_scan_reason(
        state, second, check, visual.page_time(check),
        visual.instant(check["observed_at"]), launched_at,
    )
    assert reason is None
    assert set(day_pool.glob("*.json")) == recorded
    export = visual.export_visual_evidence(SimpleNamespace(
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
    decision = visual.reuse_command(
        SimpleNamespace(**vars(second), op="plan", input=request),
        visual.instant(second.slot),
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
    end = visual.report_window_end(DAY)
    with pytest.raises(ValueError, match="timestamp"):
        visual.eligible_observations(
            [early], visual.instant(f"{TRADE_DAY}T16:00+08:00"), end, end,
        )


def test_ac3_incremental_add_remove_withdrawal_date_correction_and_missing_original(
    visual, tmp_path,
):
    path, args, state, parent, directory, original = capture_hk(visual, tmp_path)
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
    export = visual.export_visual_evidence(SimpleNamespace(
        day=DAY, launch=args.launch, launched_at=f"{TRADE_DAY}T16:00+08:00",
        cutoff=f"{TRADE_DAY}T17:45+08:00", pool_input=path, output=None, input=None,
    ))
    assert export["classes"]["香港ETF"]["complete"] is False
    assert export["classes"]["香港ETF"]["pending_subpools"] == [leveraged]
    new_args = replay_args(tmp_path, "18")
    now = board(
        f"{TRADE_DAY}T18:01:00", f"{TRADE_DAY}T17:30+08:00", [parent],
    )
    now = visual.with_builtin_applicability(now, DAY, enabled=True)
    queued = visual.board_observation(
        state, new_args, now, visual.instant(now["observed_at"]),
    )
    assert queued["candidates"] == ["香港ETF"]
    progress = state["active"]["candidates"]["香港ETF"]["subpools"]
    assert visual.unfinished_drilldowns(progress) == [leveraged]
    refreshed = member_read(
        visual, state, new_args, "香港ETF", [*directory, incoming], minute="02",
        class_version="hk-v2", page_timestamp=f"{TRADE_DAY}T17:30+08:00",
        source=original("updated-directory"), archive=True,
    )
    assert refreshed["pending_subpools"] == [leveraged, "香港新增ETF"]
    replayed = visual.export_visual_evidence(SimpleNamespace(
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
