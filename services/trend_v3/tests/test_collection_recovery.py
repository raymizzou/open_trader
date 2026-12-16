import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from importlib import import_module
from threading import Barrier, Event, current_thread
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


def capture_hk(
    visual_mod, tmp_path, *, include_hit=False, include_inverse=False,
    inverse_code="1001.HK",
):
    original, roster = hk_frames(tmp_path)
    if include_hit:
        roster["香港港股宽基ETF"][0].update(
            data_date=TRADE_DAY, strength=15, signals=["凉转寒"],
            detail_source=original("detail-2001"),
        )
    if include_inverse:
        roster["香港反向做空ETF"][0].update(
            instrument_id=inverse_code,
            data_date=TRADE_DAY, strength=96, temperature="热", signals=["温转热"],
            detail_source=original("detail-1001"),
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


def test_reuse_requires_each_manifest_row_original(visual_mod, tmp_path):
    from test_t1_class_drilldown_gate import export_at, write_private_json

    from trend_v3.paper_approval import wave_readiness

    path, args, _, parent, _, _ = capture_hk(visual_mod, tmp_path)
    cutoff = f"{TRADE_DAY}T17:42+08:00"
    request = write_private_json(tmp_path / "reuse.json", {
        "observed_at": cutoff, "page_timestamp": f"{TRADE_DAY}T17:30+08:00",
        "board_row": parent,
    })
    original = path.parent / "frames/dir-1.png"
    content = original.read_bytes()
    original.unlink()
    assert (path.parent / "frames/directory.png").is_file()
    projection = {
        "board_version": cutoff, "collection": {"parent_board": {"groups": [parent]}},
    }

    def run(op):
        return visual_mod.reuse_command(
            SimpleNamespace(**vars(args), op=op, input=request),
            visual_mod.instant(args.slot),
        )

    for op in ("plan", "apply"):
        rejected = run(op)
        assert rejected["action"] == "full_scan"
        assert rejected["missing_originals"] == ["frames/dir-1.png"]
    exported = export_at(visual_mod, args, cutoff)
    assert exported["classes"][parent["name"]]["complete"] is False
    wave = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff), [path],
    )
    assert wave["pending_drill_classes"] == [parent["name"]]
    original.write_bytes(content)
    restored = run("plan")
    assert restored["action"] == "reuse_complete"
    assert restored["missing_originals"] == []
    assert restored["collection_metrics"]["reused_members"] == 53


def test_reuse_requires_complete_anchored_option_series_with_originals(
    visual_mod, tmp_path,
):
    from test_t1_class_drilldown_gate import export_at, open_visual_class

    from trend_v3.paper_approval import wave_readiness

    cli = offline_hourly_cli(tmp_path)
    original, _ = hk_frames(cli.evidence)
    parent = group(
        "股指期权", market="CN", version="v2", strength=86, temperature="热",
        data_date=TRADE_DAY,
    )
    state = {}
    args = open_visual_class(visual_mod, cli.evidence, state, parent)
    name, series = parent["name"], "深证100ETF认沽"
    directory = original("option-directory")
    wrapper = member(
        "sz100-put", name=series, market="CN", data_date=TRADE_DAY,
        instrument_type="option_series", signals=["温转热"], source=directory,
        detail_source=original("option-directory-detail"),
    )
    manifest = member_read(
        visual_mod, state, args, name, [wrapper], archive=True, class_version="v2",
        source=directory, tail_evidence=directory,
    )
    assert manifest["pending_series"] == [series]
    cli.write(args.state, state)
    pool_path = cli.day_dir / "pool"
    page_time = f"{TRADE_DAY}T17:30+08:00"
    projection = {
        "board_version": page_time,
        "collection": {"parent_board": {"groups": [parent]}},
    }

    def verify(minute, ready, *, missing=()):
        cutoff = f"{TRADE_DAY}T17:{minute}+08:00"
        plan = cli.call("reuse", "--op", "plan", cli.write(tmp_path / "series-plan", {
            "observed_at": cutoff, "page_timestamp": page_time, "board_row": parent,
        }))
        assert (plan["action"] == "reuse_complete") is ready
        assert plan.get("pending_series", []) == ([] if ready else [series])
        assert plan["missing_originals"] == list(missing)
        assert (plan["collection_metrics"]["frames_captured"] == 0) is ready
        exported = export_at(visual_mod, args, cutoff)["classes"][name]
        assert exported["complete"] is ready
        assert exported.get("pending_series", []) == ([] if ready else [series])
        wave = wave_readiness(
            DAY, (projection, {}, {"cutoff": cutoff}),
            visual_mod.instant(cutoff), [pool_path],
        )
        assert wave["pending_drill_classes"] == ([] if ready else [name])
        assert wave["ready_classes"] == ([name] if ready else [])

    verify(33, False)
    frame, source = original("series-page"), original("series-row")
    expiry = "2027年03月"
    result = member_read(
        visual_mod, state, args, name, [member(
            "90007852", market="CN", data_date=TRADE_DAY, instrument_type="option",
            signals=["温转热"], expiry_group=expiry, source=source,
        )],
        archive=True, minute=38, class_version="v2", page="series_components",
        series=series, series_identity=["CN", "option_series", "sz100-put"],
        expiry_groups=[{"name": expiry, "count": 1}], source=frame, tail_evidence=frame,
    )
    assert result["complete"]
    [leaf] = collection_recovery.load_daily_pool(pool_path, DAY)["series_observations"]
    for minute, fields in (
        (34, {"manifest_observed_at": f"{TRADE_DAY}T17:31:00+08:00"}),
        (36, {"complete": False, "tail_seen": False, "tail_evidence": None}),
    ):
        collection_recovery.write_pool_record(
            pool_path, DAY, "series_observations",
            leaf | fields | {"observed_at": f"{TRADE_DAY}T17:{minute}:00+08:00"},
        )
        verify(minute + 1, False)
    verify(39, True)
    (cli.day_dir / source).unlink()
    verify(40, False, missing=(source,))


def option_reuse_case(
    visual_mod, tmp_path, strengths, *,
    dates=None, wrapper_details=True, unmapped=False, ordinary_hit=False, market="CN",
    sibling_hit=False, launch="a" * 32,
):
    from test_daily_tab_schedule import hk_correction_calendar, membership
    from test_t1_class_drilldown_gate import open_visual_class

    from trend_v3.market_calendars import builtin_applicability

    cli = offline_hourly_cli(tmp_path, launch=launch)
    original, _ = hk_frames(cli.evidence)
    parent = group(
        "股指期权", market=None if unmapped else market, version="v2",
        strength=86, temperature="热",
        data_date=TRADE_DAY,
    )
    state = {}
    if unmapped or market == "HK":
        known = builtin_applicability(DAY)
        calendar = {field: {"HK": known[field]["HK"]}
                    for field in ("targets", "target_evidence")}
        if market == "HK":
            calendar["target_evidence"]["HK"] = hk_correction_calendar(
                TRADE_DAY, DAY, half_day=True,
            )
        board_read(
            visual_mod, state, replay_args(cli.evidence, "16"),
            [parent | {"version": "v1"}], applicability=calendar, archive=True,
        )
        args = replay_args(cli.evidence, "17")
        assert board_read(
            visual_mod, state, args, [parent], applicability=calendar, archive=True,
        )["candidates"] == [parent["name"]]
    else:
        args = open_visual_class(visual_mod, cli.evidence, state, parent)
    dates = dates or {}
    frame = original("series-directory")
    wrappers = [member(
        name, name=name, market=market, data_date=dates.get(name, TRADE_DAY),
        strength=strength, instrument_type="option_series", signals=["温转热"],
        source=frame, **({"detail_source": frame} if wrapper_details else {}),
    ) for name, strength in strengths.items()]
    ordinary = member(
        "ordinary", market="HK" if unmapped else market, data_date=TRADE_DAY,
        source=frame, **(
            {
                "strength": 83, "signals": ["温转热"],
                "detail_source": original("ordinary-initial-detail"),
            }
            if ordinary_hit else {}
        ),
    )
    rows = [*wrappers, ordinary]
    if sibling_hit:
        rows.append(ordinary | {"instrument_id": "sibling"})
    directory = member_read(
        visual_mod, state, args, parent["name"], rows,
        archive=True, class_version="v2", source=frame, tail_evidence=frame,
    )
    pending = [
        name for name, strength in strengths.items()
        if strength >= 80 and dates.get(name, TRADE_DAY) == TRADE_DAY
        and (not unmapped or wrapper_details)
    ]
    assert directory.get("pending_series", []) == pending
    assert directory["complete"] is (not pending)

    def series_proof(
        name, minute, frame, *, instrument_type="option_series", page=None,
    ):
        expiry = "2027年03月"
        page = page or ("12:10" if market == "HK" else "17:30")
        return membership(
            parent["name"], f"{TRADE_DAY}T17:{minute:02d}:00", [member(
                f"contract-{name}", market=market, data_date=TRADE_DAY,
                instrument_type="option", signals=["温转热"], expiry_group=expiry,
                source=frame, detail_source=frame,
            )],
            class_version="v2", page="series_components", series=name,
            series_identity=[market, instrument_type, name],
            expiry_groups=[{"name": expiry, "count": 1}],
            page_timestamp=f"{TRADE_DAY}T{page}+08:00",
            source=frame, tail_evidence=frame,
        )

    for minute, name in enumerate(pending, start=34):
        proof = series_proof(name, minute, original(f"series-{name}"))
        observed = visual_mod.instant(proof["observed_at"])
        candidate = state["active"]["candidates"][parent["name"]]
        result = visual_mod.members_observation(state, args, proof, observed)
        visual_mod.archive_visual(
            SimpleNamespace(**vars(args), action="members"), proof, result,
            observed, candidate, visual_mod.instant(f"{TRADE_DAY}T16:00+08:00"), state,
        )
    if pending:
        assert result["complete"]
    cli.write(cli.evidence / ".hourly-visual.json", state | {"slot": args.slot})
    pool = cli.day_dir / "pool"

    def reuse(op, minute, changes=(), *, applicability=None):
        request = {
            "observed_at": f"{TRADE_DAY}T17:{minute:02d}+08:00",
            "page_timestamp": f"{TRADE_DAY}T17:30+08:00", "board_row": parent,
        }
        if changes:
            request["manifest"] = {"member_changes": list(changes)}
        if applicability is not None:
            request["applicability"] = applicability
        path = cli.write(tmp_path / "option-reuse", request)
        return cli.call("reuse", "--op", op, path)

    return SimpleNamespace(
        cli=cli, args=args, parent=parent, pool=pool, original=original,
        reuse=reuse, series_proof=series_proof,
    )


def test_reuse_promotes_ordinary_hit_to_series_wrapper(visual_mod, tmp_path):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness

    case = option_reuse_case(visual_mod, tmp_path, {}, ordinary_hit=True)
    name = case.parent["name"]

    def export(minute):
        return export_at(visual_mod, case.args, f"{TRADE_DAY}T17:{minute}+08:00")

    assert [row["instrument_id"] for row
            in export(39)["classes"][name]["drilldown_candidates"]] == ["ordinary"]
    changes = [{"instrument_id": "ordinary", "requires_series_drilldown": True}]
    for op in ("plan", "apply"):
        result = case.reuse(op, 40, changes)
        assert result["action"] == "partial_series"
        assert result["pending_series"] == ["ordinary"]
    pending = export(41)["classes"][name]
    assert not pending["complete"] and pending["pending_series"] == ["ordinary"]
    assert pending["drilldown_candidates"] == []
    proof = case.series_proof(
        "ordinary", 42, case.original("ordinary-leaf"), instrument_type="ETF",
    )
    assert case.cli.call(
        "members", case.cli.write(tmp_path / "leaf", proof),
    )["complete"]
    active = export(43)["classes"][name]
    assert active["complete"]
    assert [row["instrument_id"] for row in active["drilldown_candidates"]] == [
        "contract-ordinary",
    ]
    cutoff = f"{TRADE_DAY}T17:43+08:00"
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [case.parent]}},
    }
    wave = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}),
        visual_mod.instant(cutoff), [case.pool],
    )
    assert wave["ready_classes"] == [name]


@pytest.mark.parametrize(("correction", "value", "sibling_hit"), [
    ("requires_series_drilldown", True, False),
    ("removed", True, False),
    ("withdrawn", True, False),
    ("strength", 79, True),
    ("signals", [], True),
])
def test_reuse_detail_repair_preserves_pending_member_correction(
    visual_mod, tmp_path, correction, value, sibling_hit,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_facts import hourly_member_location, verify_hourly_member_scope

    case = option_reuse_case(
        visual_mod, tmp_path, {}, ordinary_hit=True, sibling_hit=sibling_hit,
    )
    name = case.parent["name"]
    series = correction == "requires_series_drilldown"
    siblings = ["sibling"] if sibling_hit else []

    def export(minute):
        return export_at(visual_mod, case.args, f"{TRADE_DAY}T17:{minute}+08:00")

    def assert_pending_original(minute, *, pending):
        cutoff = f"{TRADE_DAY}T17:{minute}+08:00"
        at = visual_mod.instant(cutoff)
        doc = export(minute)
        active = doc["classes"][name]
        assert active["complete"] is not pending
        assert [row["instrument_id"] for row in active["drilldown_candidates"]] == (
            siblings if pending else ["ordinary", *siblings]
        )
        location = hourly_member_location("$.member_observations[0].members[0]")
        original_row, *sibling_rows = doc["member_observations"][0]["members"]
        fact = {
            "group": name, "direction": "long", "market": "CN",
            "instrument_type": "ETF", "identity": "ordinary", "code": "ordinary",
        }
        if pending:
            with pytest.raises(ValueError, match="inactive|resolved class|superseded"):
                verify_hourly_member_scope(doc, location, fact, original_row, at)
            archive = collection_recovery.load_daily_pool(case.pool, DAY)
            assert all(
                "frames/invalid-detail.png"
                not in collection_recovery.capture_original_refs(record)
                for record in archive["member_observations"]
            )
        else:
            verify_hourly_member_scope(doc, location, fact, original_row, at)
        if sibling_hit:
            [sibling_row] = sibling_rows
            location = hourly_member_location("$.member_observations[0].members[1]")
            sibling_fact = fact | {"identity": "sibling", "code": "sibling"}
            verify_hourly_member_scope(doc, location, sibling_fact, sibling_row, at)
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": [case.parent]}},
        }
        wave = wave_readiness(
            DAY, (projection, {}, {"cutoff": cutoff}), at, [case.pool],
        )
        assert wave["ready_classes"] == ([] if pending else [name])
        assert wave["pending_drill_classes"] == ([name] if pending else [])

    assert [row["instrument_id"] for row
            in export(39)["classes"][name]["drilldown_candidates"]] == [
                "ordinary", *siblings,
            ]
    decision = case.reuse("apply", 40, [{
        "instrument_id": "ordinary", correction: value,
        "detail_source": "frames/invalid-detail.png",
    }])
    assert decision["action"] == "partial_refetch"
    assert decision["pending_details"] == ["ordinary"]
    assert_pending_original("39:30", pending=False)
    assert_pending_original("40:30", pending=True)
    repair = {
        "group": name, "page": "class_components", "class_version": "v2",
        "observed_at": f"{TRADE_DAY}T17:41+08:00", "details_only": True,
        "members": [{
            "market": "CN", "instrument_type": "ETF", "instrument_id": "ordinary",
            "data_date": TRADE_DAY, "detail_source": "frames/absent.png",
        }],
    }
    case.cli.call(
        "members", case.cli.write(tmp_path / "repair", repair),
        error="does not match the pending original detail",
    )
    assert_pending_original("41:00", pending=True)
    repair["observed_at"] = f"{TRADE_DAY}T17:42+08:00"
    repair["members"][0]["detail_source"] = case.original("replacement-detail")
    repaired = case.cli.call("members", case.cli.write(tmp_path / "repair", repair))
    assert repaired["complete"] is not series
    assert repaired.get("pending_series", []) == (["ordinary"] if series else [])
    document = export(42)
    active = document["classes"][name]
    assert active["complete"] is not series
    assert [row["instrument_id"] for row in active["drilldown_candidates"]] == siblings
    member_row, *sibling_rows = document["member_observations"][-1]["members"]
    if correction == "strength":
        assert float(member_row[correction]) == value
    elif isinstance(value, bool):
        assert member_row[correction] is value
    else:
        assert member_row[correction] == value
    assert [row["instrument_id"] for row in sibling_rows] == siblings

    if series:
        leaf = case.series_proof(
            "ordinary", 43, case.original("replacement-series"), instrument_type="ETF",
        )
        submitted = case.cli.write(tmp_path / "series", leaf)
        assert case.cli.call("members", submitted)["complete"]
        active = export(44)["classes"][name]
        assert active["complete"]
        assert [row["instrument_id"] for row in active["drilldown_candidates"]] == [
            "contract-ordinary",
        ]
    cutoff = f"{TRADE_DAY}T17:44+08:00"
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [case.parent]}},
    }
    wave = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}),
        visual_mod.instant(cutoff), [case.pool],
    )
    assert wave["ready_classes"] == [name]


@pytest.mark.parametrize("field", ["detail_source", "source"])
@pytest.mark.parametrize("mode", ["missing", "empty", "symlink", "valid"])
def test_reuse_checks_supplied_wrapper_originals(visual_mod, tmp_path, field, mode):
    case = option_reuse_case(visual_mod, tmp_path, {"A": 83}, wrapper_details=False)
    assert case.reuse("plan", 39)["action"] == "reuse_complete"
    proof = (
        case.original("replacement") if mode == "valid" else "frames/replacement.png"
    )
    path = case.cli.day_dir / proof
    if mode == "empty":
        path.touch()
    if mode == "symlink":
        path.symlink_to(case.cli.day_dir / case.original("symlink-target"))
    changes = [{"instrument_id": "A", field: proof}]
    for op in ("plan", "apply"):
        result = case.reuse(op, 40, changes)
        if mode == "valid":
            assert result["action"] == "recompute_only"
            assert result["missing_originals"] == []
        else:
            assert result["action"] == "partial_refetch"
            assert result["pending_details"] == ["A"]
            assert proof in result["missing_originals"]
            assert result["collection_metrics"]["frames_captured"] is None
    archived = collection_recovery.load_daily_pool(case.pool, DAY)
    row = next(
        row for row in archived["member_observations"][-1]["members"]
        if row["instrument_id"] == "A"
    )
    assert (row.get(field) == proof) is (mode == "valid")
    if field == "source" and mode != "valid":
        replacement = case.original("repaired-wrapper")
        repair = {
            "group": case.parent["name"], "page": "class_components",
            "class_version": "v2", "observed_at": f"{TRADE_DAY}T17:41+08:00",
            "details_only": True,
        }
        expected = {
            "market": "CN", "instrument_type": "option_series", "instrument_id": "A",
            "data_date": TRADE_DAY, "source": replacement,
        }
        for invalid in (
            {"instrument_id": "ordinary", "instrument_type": "ETF"},
            {"source": proof},
            {"data_date": "2026-12-11"},
            {"source": proof, "detail_source": replacement},
            {"detail_source": replacement, "data_date": "2026-12-11"},
        ):
            bad = case.cli.write(tmp_path / "repair", repair | {
                "members": [expected | invalid],
            })
            case.cli.call(
                "members", bad, error="does not match the pending original detail",
            )
        submitted = case.cli.write(
            tmp_path / "repair", repair | {"members": [expected]},
        )
        assert case.cli.call("members", submitted)["complete"]
        archived = collection_recovery.load_daily_pool(case.pool, DAY)
        restored = next(
            row for row in archived["member_observations"][-1]["members"]
            if row["instrument_id"] == "A"
        )
        assert restored["source"] == replacement
        assert restored.get("detail_source") is None


@pytest.mark.parametrize(("sibling_available", "lost_before_final", "anchor_loss"), [
    (True, False, None), (False, False, None), (True, True, None),
    (True, False, "before-ordinary"), (True, True, "before-sibling"),
    (True, False, "board"), (True, False, "probe"),
])
def test_series_promotion_after_detail_repair_keeps_verified_sibling(
    visual_mod, tmp_path, sibling_available, lost_before_final, anchor_loss,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_visual_revision import complete_class, confirmed_children

    case = option_reuse_case(visual_mod, tmp_path, {"B": 84}, ordinary_hit=True)
    name = case.parent["name"]
    original = collection_recovery.load_daily_pool(case.pool, DAY)
    [prior] = original["member_observations"]
    [sibling] = original["series_observations"]
    anchor = [prior["observed_at"], prior["page_timestamp"]]
    decision = case.reuse("apply", 40, [{
        "instrument_id": "ordinary", "requires_series_drilldown": True,
        "detail_source": "frames/missing-detail.png",
    }])
    assert decision["action"] == "partial_refetch"
    assert decision["pending_details"] == ["ordinary"]
    assert decision["reused_series"] == ["B"]
    if not sibling_available:
        (case.cli.day_dir / sibling["source"]).unlink()
    repair = case.cli.write(tmp_path / "detail-repair", {
        "group": name, "page": "class_components", "class_version": "v2",
        "observed_at": f"{TRADE_DAY}T17:41+08:00", "details_only": True,
        "members": [{
            "market": "CN", "instrument_type": "ETF", "instrument_id": "ordinary",
            "data_date": TRADE_DAY, "detail_source": case.original("ordinary-proof"),
        }],
    })
    repaired = case.cli.call("members", repair)
    assert repaired["pending_series"] == (
        ["ordinary"] if sibling_available else ["B", "ordinary"]
    )
    pending = export_at(visual_mod, case.args, f"{TRADE_DAY}T17:42+08:00")
    assert [
        row["instrument_id"] for row in pending["classes"][name]["drilldown_candidates"]
    ] == (["contract-B"] if sibling_available else [])
    if sibling_available:
        stored = pending["member_observations"][-1]["retained_series_anchors"]
        assert stored["B"] == anchor

    if lost_before_final:
        (case.cli.day_dir / sibling["source"]).unlink()
    historical_original = case.cli.day_dir / "frames/ordinary-initial-detail.png"
    if anchor_loss == "before-ordinary":
        historical_original.unlink()
    proof = case.series_proof(
        "ordinary", 43, case.original("ordinary-leaf"), instrument_type="ETF",
    )
    result = case.cli.call("members", case.cli.write(tmp_path / "new-leaf", proof))
    if anchor_loss == "before-ordinary":
        assert result == {"status": "unverified", "complete": False}
        state = json.loads((case.cli.evidence / ".hourly-visual.json").read_bytes())
        assert name in state["active"]["candidates"]
        return
    assert result["complete"] is (sibling_available and not lost_before_final)
    if not sibling_available:
        assert result["pending_series"] == ["B"]
        return
    if lost_before_final:
        assert result["pending_series"] == ["B"]
        cutoff = f"{TRADE_DAY}T17:44+08:00"
        at = visual_mod.instant(cutoff)
        incomplete = export_at(visual_mod, case.args, cutoff)
        active = incomplete["classes"][name]
        assert active["pending_series"] == ["B"] and not active["complete"]
        assert [row["instrument_id"] for row in active["drilldown_candidates"]] == [
            "contract-ordinary",
        ]
        manifests = incomplete["member_observations"]
        assert confirmed_children(
            manifests[-1], "long", incomplete["series_observations"],
            prior_manifests=manifests,
        ) is None
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": [case.parent]}},
        }
        wave = wave_readiness(
            DAY, (projection, {}, {"cutoff": cutoff}), at, [case.pool],
        )
        assert wave["pending_drill_classes"] == [name]
        replacement = case.series_proof("B", 45, case.original("recollected-B"))
        submitted = case.cli.write(tmp_path / "recollected-sibling", replacement)
        if anchor_loss == "before-sibling":
            historical_original.unlink()
            assert case.cli.call("members", submitted) == {
                "status": "unverified", "complete": False,
            }
            final = export_at(visual_mod, case.args, f"{TRADE_DAY}T17:46+08:00")
            assert final["classes"][name]["pending_series"] == ["B"]
            assert [
                scan for scan in final["series_observations"]
                if scan.get("source") == replacement["source"]
            ] == []
            return
        assert case.cli.call("members", submitted)["complete"]
    archive = collection_recovery.load_daily_pool(case.pool, DAY)
    siblings = [
        leaf for leaf in archive["series_observations"] if leaf["series"] == "B"
    ]
    assert siblings[0] == sibling
    assert len(siblings) == (2 if lost_before_final else 1)
    cutoff = f"{TRADE_DAY}T17:{46 if lost_before_final else 44}+08:00"
    at = visual_mod.instant(cutoff)
    doc = export_at(visual_mod, case.args, cutoff)
    assert doc["classes"][name]["complete"]
    assert {
        row["instrument_id"] for row in doc["classes"][name]["drilldown_candidates"]
    } == {"contract-B", "contract-ordinary"}
    manifests = doc["member_observations"]
    children = confirmed_children(
        manifests[-1], "long", doc["series_observations"], prior_manifests=manifests,
    )
    assert set(children) == {"B", "ordinary"}
    assert [children["B"][key] for key in (
        "manifest_observed_at", "manifest_page_timestamp",
    )] == anchor
    assert children["ordinary"]["manifest_observed_at"] == manifests[-1]["observed_at"]
    [row] = doc["board"]["rows"]
    start = visual_mod.report_window_end(DAY) - timedelta(days=1)
    assert complete_class(
        doc, row, name, ("CN", TRADE_DAY, ["class", "v2"], "long"), start, at,
    )
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [case.parent]}},
    }
    wave = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}), at, [case.pool],
    )
    assert wave["ready_classes"] == [name]
    assert wave["pending_drill_classes"] == []
    for child in ("B", "ordinary"):
        check_option_series_strength(case, doc, child)
    if anchor_loss in ("board", "probe"):
        from trend_v3.market_calendars import builtin_applicability

        state_path = case.cli.evidence / ".hourly-visual.json"
        assert name in json.loads(state_path.read_bytes())["completed"]
        historical_original.unlink()
        cli = offline_hourly_cli(
            tmp_path, slot=f"{TRADE_DAY}T18:00+08:00", launch=case.cli.launch,
        )
        capture = board(
            f"{TRADE_DAY}T18:01:00", f"{TRADE_DAY}T17:30+08:00", [case.parent],
        ) | {"applicability": builtin_applicability(DAY)}
        update = cli.call(anchor_loss, cli.write(tmp_path / "next-board", capture))
        assert name not in json.loads(state_path.read_bytes())["completed"]
        if anchor_loss == "board":
            assert update["candidates"] == [name]
        else:
            assert update["scan_required"] and update["reason"] == "pending_candidates"


def test_wrapper_original_repair_accepts_an_approved_date_change(visual_mod, tmp_path):
    case = option_reuse_case(
        visual_mod, tmp_path, {"A": 83}, wrapper_details=False,
        dates={"A": "2026-12-11"},
    )
    result = case.reuse("apply", 40, [{
        "instrument_id": "A", "data_date": TRADE_DAY,
        "source": "frames/missing-approved-source.png",
        "detail_source": "frames/missing-approved-detail.png",
    }])
    assert result["action"] == "partial_refetch"
    assert result["pending_details"] == ["A"]
    original = case.original("approved-original")
    repair = {
        "group": case.parent["name"], "page": "class_components", "class_version": "v2",
        "observed_at": f"{TRADE_DAY}T17:41+08:00", "details_only": True,
        "members": [{
            "market": "CN", "instrument_type": "option_series", "instrument_id": "A",
            "data_date": TRADE_DAY, "source": original, "detail_source": original,
        }],
    }
    path = case.cli.write(tmp_path / "date-repair", repair)
    response = case.cli.call("members", path)
    assert response["pending_series"] == ["A"]
    leaf = case.series_proof("A", 42, case.original("approved-leaf"))
    assert case.cli.call("members", case.cli.write(tmp_path / "approved-leaf", leaf))[
        "complete"
    ]


def test_calendar_only_reuse_opens_unmapped_series(visual_mod, tmp_path):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_visual_revision import complete_class, confirmed_children

    case = option_reuse_case(
        visual_mod, tmp_path, {"A": 83}, unmapped=True, wrapper_details=False,
    )
    name = case.parent["name"]
    start = visual_mod.report_window_end(DAY) - timedelta(days=1)

    def evaluate(minute, *, pending):
        cutoff = f"{TRADE_DAY}T17:{minute}+08:00"
        at = visual_mod.instant(cutoff)
        doc = export_at(visual_mod, case.args, cutoff)
        active = doc["classes"][name]
        assert active["complete"] is not pending
        assert active.get("pending_series", []) == (["A"] if pending else [])
        manifests = doc["member_observations"]
        children = confirmed_children(
            manifests[-1], "long", doc.get("series_observations", ()),
            prior_manifests=manifests,
        )
        assert (children is None) is pending
        [parent] = doc["board"]["rows"]
        scope = (None, TRADE_DAY, ["class", "v2"], "long")
        if pending:
            with pytest.raises(ValueError, match="lacks complete current coverage"):
                complete_class(doc, parent, name, scope, start, at)
        else:
            assert complete_class(doc, parent, name, scope, start, at)
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": [case.parent]}},
        }
        wave = wave_readiness(
            DAY, (projection, {}, {"cutoff": cutoff}), at, [case.pool],
        )
        assert wave["ready_classes"] == ([] if pending else [name])
        assert wave["pending_drill_classes"] == ([name] if pending else [])
        return doc

    initial = evaluate(39, pending=False)
    [manifest] = initial["member_observations"]
    assert [row["instrument_id"] for row in manifest["missing_date_proof_members"]] == [
        "A",
    ]
    known = builtin_applicability(DAY)
    cn = {field: {"CN": known[field]["CN"]} for field in ("targets", "target_evidence")}
    for op in ("plan", "apply"):
        result = case.reuse(op, 40, applicability=cn)
        assert result["action"] == "partial_series"
        assert result["pending_series"] == ["A"]
        assert result["collection_metrics"]["frames_captured"] is None
    pending = evaluate(41, pending=True)
    [directory] = pending["member_observations"]
    assert directory["observed_at"] == manifest["observed_at"]
    assert directory["member_targets"] == manifest["member_targets"]
    proof = case.series_proof("A", 42, case.original("calendar-series"))
    assert case.cli.call(
        "members", case.cli.write(tmp_path / "leaf", proof),
    )["complete"]
    resolved = evaluate(43, pending=False)
    [leaf] = resolved["series_observations"]
    assert leaf["manifest_observed_at"] == manifest["observed_at"]
    assert [row["instrument_id"] for row
            in resolved["classes"][name]["drilldown_candidates"]] == ["contract-A"]
    evaluate(39, pending=False)
    series_original = case.cli.day_dir / leaf["source"]
    original_bytes = series_original.read_bytes()
    decision = case.reuse("apply", 44, [{
        "instrument_id": "ordinary", "source": "frames/missing-ordinary.png",
    }])
    assert decision["action"] == "partial_refetch"
    assert decision["pending_details"] == ["ordinary"]
    assert decision["reused_series"] == ["A"]
    repair = case.cli.write(tmp_path / "ordinary-repair", {
        "group": name, "page": "class_components", "class_version": "v2",
        "observed_at": f"{TRADE_DAY}T17:45+08:00", "details_only": True,
        "members": [{
            "market": "HK", "instrument_type": "ETF", "instrument_id": "ordinary",
            "source": case.original("replacement-ordinary"),
        }],
    })
    repaired = case.cli.call("members", repair)
    assert repaired["complete"]
    assert repaired.get("pending_series", []) == []
    assert {row["instrument_id"] for row in repaired["members"]} == {"A", "ordinary"}
    assert repaired["missing_date_proof_members"] == []
    final = evaluate(46, pending=False)
    assert final["series_observations"] == [leaf]
    assert series_original.read_bytes() == original_bytes
    current = final["member_observations"][-1]
    assert current["member_targets"] == manifest["member_targets"]
    assert current["manifest_observed_at"] == manifest["observed_at"]
    confirmed = confirmed_children(
        current, "long", final["series_observations"],
        prior_manifests=final["member_observations"],
    )
    assert confirmed == {"A": leaf}
    check_option_series_strength(case, final, "A")


@pytest.mark.parametrize(("promotion", "retain_sibling"), [
    (True, False), (False, False), (True, True),
])
def test_reuse_resolves_series_after_correcting_directory_members(
    visual_mod, tmp_path, promotion, retain_sibling,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_visual_revision import complete_class, confirmed_children

    strengths = {"A": 79 if promotion else 83}
    if retain_sibling:
        strengths["B"] = 84
    case = option_reuse_case(visual_mod, tmp_path, strengths)
    changes = [{"instrument_id": "A" if promotion else "ordinary", "strength": 83}]
    if not promotion:
        assert case.reuse("plan", 39)["action"] == "reuse_complete"
    for op in ("plan", "apply"):
        outcome = case.reuse(op, 40, changes)
        assert outcome.get("pending_series", []) == (["A"] if promotion else [])
        assert (outcome["collection_metrics"]["frames_captured"] == 0) is not promotion
    cutoff = f"{TRADE_DAY}T17:41+08:00"
    result = export_at(visual_mod, case.args, cutoff)
    name = case.parent["name"]
    active = result["classes"][name]
    assert active["complete"] is not promotion
    assert active.get("pending_series", []) == (["A"] if promotion else [])
    manifests = result["member_observations"]
    leaves = result.get("series_observations", [])
    selected = confirmed_children(
        manifests[-1], "long", leaves, prior_manifests=manifests,
    )
    if promotion:
        assert selected is None
        if retain_sibling:
            assert [row["instrument_id"] for row in active["drilldown_candidates"]] == [
                "contract-B",
            ]
    else:
        assert selected is not None
        assert selected["A"]["manifest_observed_at"] == manifests[0]["observed_at"]
        assert any(row["instrument_id"] == "contract-A"
                   for row in active["drilldown_candidates"])
        assert case.reuse("plan", 42)["action"] == "reuse_complete"
        [row] = result["board"]["rows"]
        start = visual_mod.report_window_end(DAY) - timedelta(days=1)
        assert complete_class(
            result, row, name, ("CN", TRADE_DAY, ["class", "v2"], "long"),
            start, visual_mod.instant(cutoff),
        )
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [case.parent]}},
    }
    wave = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}),
        visual_mod.instant(cutoff), [case.pool],
    )
    assert wave["ready_classes"] == ([] if promotion else [name])
    assert wave["pending_drill_classes"] == ([name] if promotion else [])
    if retain_sibling:
        repair = case.series_proof("A", 42, case.original("promoted-A"))
        submitted = case.cli.write(tmp_path / "promoted-series.json", repair)
        assert case.cli.call("members", submitted)["complete"]
        resolved = export_at(visual_mod, case.args, f"{TRADE_DAY}T17:43+08:00")
        assert resolved["classes"][name]["complete"]
        candidates = resolved["classes"][name]["drilldown_candidates"]
        assert {row["instrument_id"] for row in candidates} == {
            "contract-A", "contract-B",
        }
        resolved_manifests = resolved["member_observations"]
        children = confirmed_children(
            resolved_manifests[-1], "long", resolved["series_observations"],
            prior_manifests=resolved_manifests,
        )
        assert children is not None
        assert children["B"]["manifest_observed_at"] == manifests[0]["observed_at"]
        assert children["A"]["manifest_observed_at"] == manifests[-1]["observed_at"]
        [row] = resolved["board"]["rows"]
        start = visual_mod.report_window_end(DAY) - timedelta(days=1)
        assert complete_class(
            resolved, row, name, ("CN", TRADE_DAY, ["class", "v2"], "long"),
            start, visual_mod.instant(f"{TRADE_DAY}T17:43+08:00"),
        )


@pytest.mark.parametrize(("missing_leaf_at_apply", "missing_before_repair"), [
    (True, False), (False, False), (False, True),
])
def test_wrapper_source_repair_keeps_verified_series_progress(
    visual_mod, tmp_path, missing_leaf_at_apply, missing_before_repair,
):
    from test_t1_class_drilldown_gate import export_at

    case = option_reuse_case(
        visual_mod, tmp_path, {"A": 83, "B": 84}, wrapper_details=False,
    )
    name = case.parent["name"]
    original_a = case.cli.day_dir / "frames/series-A.png"
    if missing_leaf_at_apply:
        original_a.unlink()
    decision = case.reuse("apply", 40, [
        {"instrument_id": "B", "source": "frames/missing-wrapper.png"},
    ])
    assert decision["action"] == "partial_refetch"
    assert decision["pending_details"] == ["B"]
    assert decision["pending_series"] == (["A"] if missing_leaf_at_apply else [])
    assert decision["reused_series"] == (["B"] if missing_leaf_at_apply else ["A", "B"])
    if missing_leaf_at_apply:
        premature = case.series_proof("A", 41, case.original("too-early"))
        submitted = case.cli.write(tmp_path / "leaf-before-repair", premature)
        assert case.cli.call("members", submitted)["status"] == "unverified"
    if missing_before_repair:
        original_a.unlink()
    repair = {
        "group": name, "page": "class_components", "class_version": "v2",
        "observed_at": f"{TRADE_DAY}T17:42+08:00", "details_only": True,
        "members": [{
            "market": "CN", "instrument_type": "option_series", "instrument_id": "B",
            "source": case.original("replacement-wrapper"),
        }],
    }
    response = case.cli.call("members", case.cli.write(tmp_path / "repair", repair))
    missing = missing_leaf_at_apply or missing_before_repair
    assert response["complete"] is not missing
    pending = ["A"] if missing else []
    assert response.get("pending_series", []) == pending
    state_path = case.cli.evidence / ".hourly-visual.json"
    state = json.loads(state_path.read_bytes())
    cli = case.cli
    cutoff = f"{TRADE_DAY}T17:46+08:00"
    if not missing:
        original = state["probe_scope"]["completed_originals"][name]
        assert original["kind"] == "series"
        assert set(original["children"]) == {"A", "B"}
        assert set(original["progress"]["series_records"]) == {"A", "B"}
        assert len(state["completed_page_records"][name]) == 3
        original_a.unlink()
        cli = offline_hourly_cli(tmp_path, slot=f"{TRADE_DAY}T18:00+08:00")
        refreshed = board(
            f"{TRADE_DAY}T18:01:00", f"{TRADE_DAY}T18:00+08:00", [case.parent],
        ) | {
            "source": case.original("refresh-board"),
            "tail_evidence": case.original("refresh-tail"),
            "applicability": {"builtin": True},
        }
        refreshed["rows"] = [case.parent | {"source": refreshed["source"]}]
        path = cli.write(tmp_path / "refresh", refreshed)
        assert cli.call("board", path)["candidates"] == [name]
        state = json.loads(state_path.read_bytes())
        progress = state["probe_scope"]["pending_series"][name]
        assert progress["completed"] == ["B"]
        request = cli.write(tmp_path / "reuse", {
            "observed_at": f"{TRADE_DAY}T18:03+08:00",
            "page_timestamp": f"{TRADE_DAY}T18:00+08:00", "board_row": case.parent,
        })
        later = cli.call("reuse", "--op", "apply", request)
        assert later["action"] == "partial_series"
        assert later["pending_series"] == ["A"] and later["reused_series"] == ["B"]
        cutoff = f"{TRADE_DAY}T18:06+08:00"
    leaf = case.series_proof("A", 45, case.original("replacement-leaf-a"))
    if not missing:
        leaf["observed_at"] = f"{TRADE_DAY}T18:05+08:00"
    assert cli.call("members", cli.write(tmp_path / "only-leaf-a", leaf))["complete"]
    document = export_at(visual_mod, case.args, cutoff)
    assert document["classes"][name]["complete"]
    [retained_b] = [
        leaf for leaf in document["series_observations"] if leaf["series"] == "B"
    ]
    assert retained_b["source"] == "frames/series-B.png"
    assert {row["instrument_id"] for row in document["classes"][name][
        "drilldown_candidates"
    ]} == {"contract-A", "contract-B"}


@pytest.mark.parametrize("wrapper_details", [True, False])
def test_reuse_reopens_only_missing_option_series_leaf(
    visual_mod, tmp_path, wrapper_details,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_visual_revision import confirmed_children

    case = option_reuse_case(
        visual_mod, tmp_path, {"A": 83, "B": 84}, wrapper_details=wrapper_details,
    )
    before = collection_recovery.load_daily_pool(case.pool, DAY)
    [original_manifest] = before["member_observations"]
    original_b = next(
        leaf for leaf in before["series_observations"] if leaf["series"] == "B"
    )
    assert case.reuse("plan", 39)["action"] == "reuse_complete"
    original_a = case.cli.day_dir / "frames/series-A.png"
    original_a.unlink()
    for op in ("plan", "apply"):
        result = case.reuse(op, 40)
        assert result["pending_series"] == ["A"]
        assert result["pending_details"] == []
        assert result["action"] == "partial_series"
        assert result["reused_series"] == ["B"]
        assert "frames/series-A.png" in result["missing_originals"]
    state = json.loads((case.cli.evidence / ".hourly-visual.json").read_bytes())
    name = case.parent["name"]
    progress = state["active"]["candidates"][name]["series"]
    assert progress["completed"] == ["B"]
    assert progress["observed_at"] == original_manifest["observed_at"]
    assert progress["identities"] == {
        child: ["CN", "option_series", child] for child in ("A", "B")
    }
    proof = case.series_proof("A", 41, case.original("replacement-A"))
    collected = case.cli.call(
        "members", case.cli.write(tmp_path / "only-series-A.json", proof),
    )
    assert collected["complete"]
    cutoff = f"{TRADE_DAY}T17:42+08:00"
    final = export_at(visual_mod, case.args, cutoff)
    assert final["classes"][name]["complete"]
    assert {
        row["instrument_id"] for row in final["classes"][name]["drilldown_candidates"]
    } == {"contract-A", "contract-B"}
    [manifest] = final["member_observations"]
    children = confirmed_children(manifest, "long", final["series_observations"])
    assert children is not None and set(children) == {"A", "B"}
    after = collection_recovery.load_daily_pool(case.pool, DAY)
    assert [leaf for leaf in after["series_observations"] if leaf["series"] == "B"] == [
        original_b,
    ]
    assert case.reuse("plan", 43)["action"] == "reuse_complete"
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [case.parent]}},
    }
    wave = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}),
        visual_mod.instant(cutoff), [case.pool],
    )
    assert wave["ready_classes"] == [name]
    assert wave["pending_drill_classes"] == []
    (case.cli.day_dir / "frames/series-directory.png").unlink()
    assert case.reuse("plan", 44)["action"] == "full_scan"


@pytest.mark.parametrize(
    "bucket", ["stale_members", "missing_date_proof_members", "members"],
)
def test_reuse_reclassifies_option_series_date_before_planning(
    visual_mod, tmp_path, bucket,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness

    old_date = "2026-12-11"
    promoted = bucket != "members"
    case = option_reuse_case(
        visual_mod, tmp_path, {"A": 83},
        dates={"A": old_date} if bucket == "stale_members" else {},
        unmapped=bucket == "missing_date_proof_members",
        wrapper_details=bucket != "missing_date_proof_members",
    )
    initial = export_at(visual_mod, case.args, f"{TRADE_DAY}T17:39+08:00")
    [manifest] = initial["member_observations"]
    assert any(row["instrument_id"] == "A" for row in manifest[bucket])
    corrected = {"instrument_id": "A", "data_date": TRADE_DAY if promoted else old_date,
                 "detail_source": case.original("corrected-wrapper")}
    for op in ("plan", "apply"):
        result = case.reuse(op, 40, [corrected])
        assert result.get("pending_series", []) == (["A"] if promoted else [])
        assert result["action"] == ("partial_series" if promoted else "recompute_only")
    cutoff = f"{TRADE_DAY}T17:41+08:00"
    name = case.parent["name"]
    active = export_at(visual_mod, case.args, cutoff)["classes"][name]
    assert active["complete"] is not promoted
    if promoted:
        assert active["pending_series"] == ["A"]
        proof = case.series_proof("A", 42, case.original("new-series"))
        assert case.cli.call("members", case.cli.write(tmp_path / "new-series", proof))[
            "complete"
        ]
        cutoff = f"{TRADE_DAY}T17:43+08:00"
        active = export_at(visual_mod, case.args, cutoff)["classes"][name]
        assert active["complete"]
        assert [row["instrument_id"] for row in active["drilldown_candidates"]] == [
            "contract-A",
        ]
    else:
        assert [row["instrument_id"] for row in active["stale_members"]] == ["A"]
        assert active["drilldown_candidates"] == []
        assert case.reuse("plan", 43)["action"] == "reuse_complete"
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [case.parent]}},
    }
    wave = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}),
        visual_mod.instant(cutoff), [case.pool],
    )
    assert wave["ready_classes"] == [name]
    assert wave["pending_drill_classes"] == []


def check_option_series_strength(case, document, name, *, accepted=True):
    from hashlib import sha256

    from test_paper_entry import private_input

    from trend_v3.paper_entry import encode
    from trend_v3.paper_facts import (
        hourly_member_location,
        verify_hourly_member_scope,
        verify_member_page_strength,
    )

    revision = case.cli.day_dir / "v03"
    revision.mkdir(mode=0o700, exist_ok=True)
    path = private_input(revision, "visual-session.json", document)
    source = f"{DAY}/v03/{path.name}"
    # The structured synthetic fixture is bound by a digest. Frames use their refs.
    digest = sha256(encode(document).encode()).hexdigest()
    sources = [{"path": source, "sha256": digest}]
    leaves = document["series_observations"]
    index, leaf = next(
        (i, leaves[i]) for i in range(len(leaves) - 1, -1, -1)
        if leaves[i]["series"] == name
    )
    [contract] = leaf["members"]
    location = f"$.series_observations[{index}].members[0]"
    frame_refs = {contract["source"], contract["detail_source"]}
    sources.extend({"path": f"{DAY}/{ref}"} for ref in sorted(frame_refs))
    row = {
        "group": case.parent["name"], "direction": "long", "market": "CN",
        "instrument_type": "option", "identity": contract["instrument_id"],
        "code": contract["instrument_id"], "target_day": TRADE_DAY,
        "sources": sources,
        "facts": {"labels": {"source": f"{source}#{location}#signals",
                             "value": contract["signals"]}},
    }
    cutoff = f"{TRADE_DAY}T17:55+08:00"
    selection = {"revision": "v03", "cutoff": cutoff}
    report = {"date": DAY}
    if accepted:
        verify_hourly_member_scope(
            document, hourly_member_location(location), row, contract,
            collection_recovery.instant(cutoff),
        )
    else:
        with pytest.raises(ValueError, match="resolved class|superseded"):
            verify_hourly_member_scope(
                document, hourly_member_location(location), row, contract,
                collection_recovery.instant(cutoff),
            )
    verified = verify_member_page_strength(report, selection, row, case.cli.evidence)
    assert verified is accepted


def test_paper_facts_verify_retained_and_new_option_series_anchors(
    visual_mod, tmp_path,
):
    from copy import deepcopy

    from test_t1_class_drilldown_gate import export_at

    case = option_reuse_case(visual_mod, tmp_path, {"A": 79, "B": 84})
    assert case.reuse("apply", 40, [{"instrument_id": "A", "strength": 83}])[
        "pending_series"
    ] == ["A"]
    proof = case.series_proof("A", 41, case.original("promoted-A"))
    submitted = case.cli.write(tmp_path / "promoted-series", proof)
    assert case.cli.call("members", submitted)["complete"]
    doc = export_at(visual_mod, case.args, f"{TRADE_DAY}T17:42+08:00")
    check_option_series_strength(case, doc, "A")
    check_option_series_strength(case, doc, "B")

    forged = deepcopy(doc)
    manifest = forged["member_observations"][-1]
    manifest["retained_series_anchors"]["B"] = [
        f"{TRADE_DAY}T17:33+08:00", manifest["page_timestamp"],
    ]
    check_option_series_strength(case, forged, "B", accepted=False)

    missing = deepcopy(doc)
    missing["member_observations"][0]["originals_missing"] = True
    check_option_series_strength(case, missing, "B", accepted=False)

    withdrawn = deepcopy(doc)
    manifest = withdrawn["member_observations"][-1]
    b = next(row for row in manifest["members"] if row["instrument_id"] == "B")
    withdrawn["member_observations"].append(manifest | {
        "complete": False, "observed_at": f"{TRADE_DAY}T17:43+08:00",
        "members": [b | {"withdrawn": True}],
    })
    check_option_series_strength(case, withdrawn, "B", accepted=False)

    mismatched = deepcopy(doc)
    leaf = next(
        scan for scan in mismatched["series_observations"] if scan["series"] == "B"
    )
    leaf["series_identity"] = ["CN", "option_series", "different"]
    check_option_series_strength(case, mismatched, "B", accepted=False)


@pytest.mark.parametrize("name", ["A", "B"])
@pytest.mark.parametrize(("field", "value"), [
    ("member_targets", {"CN": "2026-12-11"}),
    ("directory_group", "other directory"),
    ("breadcrumb", "other breadcrumb"),
])
def test_paper_facts_reject_option_series_scope_mismatch(
    visual_mod, tmp_path, name, field, value,
):
    from test_t1_class_drilldown_gate import export_at

    case = option_reuse_case(visual_mod, tmp_path, {"A": 79, "B": 84})
    assert case.reuse("apply", 40, [{"instrument_id": "A", "strength": 83}])[
        "pending_series"
    ] == ["A"]
    proof = case.series_proof("A", 41, case.original("promoted-A"))
    assert case.cli.call(
        "members", case.cli.write(tmp_path / "leaf", proof),
    )["complete"]
    doc = export_at(visual_mod, case.args, f"{TRADE_DAY}T17:42+08:00")
    check_option_series_strength(case, doc, name)
    leaf = next(scan for scan in doc["series_observations"] if scan["series"] == name)
    leaf[field] = value
    check_option_series_strength(case, doc, name, accepted=False)


def test_reuse_retains_original_series_roster_anchor_across_two_corrections(
    visual_mod, tmp_path,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_visual_revision import complete_class, confirmed_children

    case = option_reuse_case(visual_mod, tmp_path, {"A": 83, "B": 84})
    for minute, changes in (
        (40, [{"instrument_id": "A", "strength": 79}]),
        (42, [{"instrument_id": "ordinary", "strength": 88}]),
    ):
        for op in ("plan", "apply"):
            outcome = case.reuse(op, minute, changes)
            assert outcome["action"] == "recompute_only"
            assert outcome["pending_series"] == []
            assert outcome["reused_series"] == ["B"]
    cutoff = f"{TRADE_DAY}T17:43+08:00"
    document = export_at(visual_mod, case.args, cutoff)
    name = case.parent["name"]
    assert document["classes"][name]["complete"]
    original, second, latest = document["member_observations"]
    anchor = [original["observed_at"], original["page_timestamp"]]
    assert latest["retained_series_anchors"] == second["retained_series_anchors"] == {
        "B": anchor,
    }
    assert "manifest_observed_at" not in latest
    children = confirmed_children(
        latest, "long", document["series_observations"],
        prior_manifests=[original, second, latest],
    )
    assert children is not None and set(children) == {"B"}
    [parent] = document["board"]["rows"]
    window = visual_mod.report_window_end(DAY) - timedelta(days=1)
    assert complete_class(
        document, parent, name, ("CN", TRADE_DAY, ["class", "v2"], "long"),
        window, visual_mod.instant(cutoff),
    )
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [case.parent]}},
    }
    wave = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}),
        visual_mod.instant(cutoff), [case.pool],
    )
    assert wave["ready_classes"] == [name] and wave["pending_drill_classes"] == []
    assert case.reuse("plan", 44)["action"] == "reuse_complete"
    check_option_series_strength(case, document, "B")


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
    bad_count = store.append_page("class", screen | {"header_count": 9})
    bad_proof = store.append_page(
        "class", screen | count_proof | {field: "missing.png"},
    )
    assert bad_count["gap"]["reason"] == "count_mismatch"
    assert bad_proof["gap"]["reason"] == "invalid_count_original"
    assert not (day_dir / "checkpoints/class/page-0000.json").exists()
    assert store.finalize_checkpoint("class")["complete"] is False
    assert store.append_page(
        "class", screen | count_proof | {field: screen["source"]},
    )["accepted"] is True
    assert store.finalize_checkpoint("class")["complete"] is True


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


@pytest.mark.parametrize("frozen", [False, True])
def test_revised_close_floor_invalidates_retained_subpool_anchor(
    visual_mod, tmp_path, frozen,
):
    from test_daily_tab_schedule import hk_correction_calendar, record_fixture_originals
    from test_t1_class_drilldown_gate import board_read

    from trend_v3.paper_approval import _retained_children_unchanged, wave_readiness
    from trend_v3.paper_visual_revision import VerifiedClass, confirmed_children

    cli = offline_hourly_cli(tmp_path)
    pool = cli.day_dir / "pool"
    name, child = "香港ETF", "A"
    parent = group(
        name, market="HK", version="v2", strength=87, temperature="热",
        data_date=TRADE_DAY,
    )
    half = hk_correction_calendar(TRADE_DAY, DAY, half_day=True)
    full = hk_correction_calendar(TRADE_DAY, DAY)
    targets = {"HK": TRADE_DAY}
    board_read(
        visual_mod, {}, replay_args(cli.evidence, "17"), [parent], archive=True,
        applicability={"targets": targets, "target_evidence": {"HK": half}},
    )
    m1 = {
        "group": name, "market": "HK", "row_date": TRADE_DAY,
        "version": ["class", "v2"], "direction": "long", "complete": True,
        "member_targets": targets, "target_evidence": {"HK": half},
        "observed_at": f"{TRADE_DAY}T17:32+08:00",
        "page_timestamp": f"{TRADE_DAY}T15:50+08:00",
        "page": "class_components", "subpool_directory": True,
        "members": [member(
            child, name=child, market="HK", instrument_type="etf_group",
            temperature="热", signals=["温转热"], data_date=TRADE_DAY,
        )],
        "source": "frames/first-directory.png",
    }
    m2 = m1 | {
        "observed_at": f"{TRADE_DAY}T17:33+08:00",
        "page_timestamp": f"{TRADE_DAY}T16:15+08:00",
        "retained_manifest_anchors": {child: [
            m1["observed_at"], m1["page_timestamp"],
        ]},
        "source": "frames/second-directory.png",
    }
    scope = ("group", "market", "row_date", "version", "member_targets")
    leaf = {k: m2[k] for k in scope} | {
        "observed_at": f"{TRADE_DAY}T17:34+08:00",
        "page_timestamp": m2["page_timestamp"], "complete": True,
        "page": "subpool_components", "subpool": child,
        "subpool_identity": ["HK", "etf_group", child],
        "target_signal": "温转热", "proxy_mode": "direct",
        "manifest_observed_at": m1["observed_at"],
        "manifest_page_timestamp": m1["page_timestamp"],
        "members": [member("00005", market="HK", data_date=TRADE_DAY)],
        "source": "frames/retained-leaf.png",
    }

    def archive(bucket, record):
        record_fixture_originals(cli.day_dir, record)
        collection_recovery.write_pool_record(
            pool, DAY, bucket, record, launch=cli.launch,
        )

    archive("member_observations", m1)
    archive("member_observations", m2)
    archive("subpool_observations", leaf)

    def verify(minute, *, ready, calendar):
        cutoff = f"{TRADE_DAY}T17:{minute}+08:00"
        at = visual_mod.instant(cutoff)
        daily = collection_recovery.load_daily_pool(pool, DAY)
        *_, current = daily["member_observations"]
        leaves = daily["subpool_observations"]

        def floor_valid(record):
            return collection_recovery.scan_meets_close_floor(
                record, "HK", DAY, {"HK": calendar}, None,
            )

        if frozen:
            proof = VerifiedClass(
                parent, visual_mod.instant(current["observed_at"]), current, "long",
                "subpool_observations", leaves[:1], tuple(daily["member_observations"]),
            )
            confirmed = _retained_children_unchanged(proof, [daily], at, floor_valid)
            assert confirmed is ready
        else:
            projection = {
                "board_version": cutoff,
                "collection": {"parent_board": {"groups": [parent]}},
            }
            wave = wave_readiness(DAY, (projection, {}, {"cutoff": cutoff}), at, [pool])
            assert wave["ready_classes"] == ([name] if ready else [])
            assert wave["pending_drill_classes"] == ([] if ready else [name])
        if minute != 39:
            children = confirmed_children(
                current, "long", leaves, prior_manifests=daily["member_observations"],
                floor_valid=floor_valid,
            )
            assert (children is not None) is ready

    verify(39, ready=True, calendar=half)
    archive("calendar_updates", {
        "observed_at": f"{TRADE_DAY}T17:40+08:00", "member_targets": targets,
        "target_evidence": {"HK": full},
    })
    verify(41, ready=False, calendar=full)
    direct = leaf | {
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "manifest_observed_at": m2["observed_at"],
        "manifest_page_timestamp": m2["page_timestamp"],
        "source": "frames/direct-leaf.png",
    }
    archive("subpool_observations", direct)
    verify(43, ready=True, calendar=full)
    if not frozen:
        cutoff = f"{TRADE_DAY}T17:43+08:00"
        at = visual_mod.instant(cutoff)
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": [parent]}},
        }
        legacy = {
            "member_observations": [m1 | {"target_evidence": {"HK": full}}, m2],
            "subpool_observations": [leaf],
        }
        path = cli.day_dir / "legacy-wave.json"

        def legacy_readiness():
            cli.write(path, legacy)
            return wave_readiness(DAY, (projection, {}, {"cutoff": cutoff}), at, [path])

        assert legacy_readiness()["pending_drill_classes"] == [name]
        legacy["subpool_observations"].append(direct)
        assert legacy_readiness()["ready_classes"] == [name]


def test_retained_half_day_anchor_requires_original_day_calendar(visual_mod, tmp_path):
    from trend_v3.paper_visual_revision import confirmed_children

    path, *_ = capture_hk(visual_mod, tmp_path)
    pool = collection_recovery.load_daily_pool(path, DAY)
    [original] = pool["member_observations"]
    page_at = f"{TRADE_DAY}T15:50+08:00"
    evidence = original["target_evidence"]["HK"]
    old = original | {
        "page_timestamp": page_at,
        "target_evidence": {
            "HK": evidence | {"session_closes": {TRADE_DAY: "12:10"}},
        },
    }
    latest = original | {
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "retained_manifest_anchors": dict.fromkeys(
            HK_SUBPOOLS, [old["observed_at"], page_at],
        ),
    }
    leaves = [
        leaf | {"manifest_page_timestamp": page_at}
        for leaf in pool["subpool_observations"]
    ]
    assert confirmed_children(latest, "short", leaves, prior_manifests=[old]) == {
        leaf["subpool"]: leaf for leaf in leaves
    }
    half_day = old["target_evidence"]["HK"]
    for invalid in (
        {"report_date": TRADE_DAY},
        {"sessions": []},
        {"covered_through": "2026-12-11"},
        {"sessions": ["2026-12-11"]},
    ):
        bad = old | {"target_evidence": {"HK": half_day | invalid}}
        assert confirmed_children(
            latest, "short", leaves, prior_manifests=[bad],
        ) is None
    aliases = old | {
        "target_evidence": {
            "HK": half_day, "港股": evidence | {
                "session_closes": {TRADE_DAY: "16:10"},
            },
        },
    }
    assert confirmed_children(
        latest, "short", leaves, prior_manifests=[aliases],
    ) is None


def test_probe_preserves_newer_legacy_board_block_until_qualified_reread(
    visual_mod, tmp_path,
):
    path, args, state, parent, _, _ = capture_hk(visual_mod, tmp_path)
    pool = collection_recovery.load_daily_pool(path, DAY)
    newest = pool["board_observations"][-1]
    legacy = path.parent / f"visual-evidence-pool-{args.launch}.json"
    legacy.write_text(json.dumps({
        "schema_version": 1, "report_date": DAY, "launch": args.launch,
        "member_observations": [],
        "board_observations": [newest | {
            "page_indicator": "flashing_yellow",
            "observed_at": f"{TRADE_DAY}T17:40+08:00",
        }],
    }))
    legacy.chmod(0o600)
    reading = board(f"{TRADE_DAY}T17:42:00", newest["page_timestamp"], [parent])
    reading = visual_mod.with_builtin_applicability(reading, DAY, enabled=True)
    probe_args = (
        state, args, reading, visual_mod.page_time(reading),
        visual_mod.instant(reading["observed_at"]),
        visual_mod.instant(f"{TRADE_DAY}T16:00+08:00"),
    )
    assert visual_mod.probe_scan_reason(*probe_args) == "baseline_not_settled"
    green = newest | {
        "observed_at": f"{TRADE_DAY}T17:41+08:00", "page_indicator": "green",
    }
    collection_recovery.write_pool_record(path, DAY, "board_observations", green)
    assert visual_mod.probe_scan_reason(*probe_args) is None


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


def offline_hourly_cli(tmp_path, *, slot=f"{TRADE_DAY}T17:00+08:00", launch="a" * 32):
    home = tmp_path.resolve()
    root = home / ".local/share/trend-animals"
    evidence = root / "reports/_evidence"
    receipt = home / ".config/trend-animals/daily-state" / f"{DAY}.launch.json"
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
        "page_indicator": proof["page_indicator"],
    }
    first["rows"] = [proof["rows"][0] | {"source": first["source"]}]
    submitted = page(cli.day_dir, "submitted", 0, ["A"], tail=True)
    proof = proof | {
        "source": submitted["source"], "tail_evidence": submitted["tail_evidence"],
        "rows": [proof["rows"][0] | {"source": submitted["source"]}],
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
    for update in (
        {"name": "B"}, {"strength": 30}, {"version": "different"},
        {"indicator": "flashing_yellow"},
    ):
        wrong = proof | {"rows": [proof["rows"][0] | update]}
        path = cli.write(tmp_path / "wrong.json", wrong)
        cli.call("board", "--checkpoint-scope", "ready", path,
                 error="finalized checkpoint")
    for coverage in (
        {"header_count": 2}, {"tail_seen": False},
        {"page_indicator": "flashing_yellow"},
        {"page_timestamp": f"{TRADE_DAY}T16:55+08:00"},
        {"observed_at": f"{TRADE_DAY}T17:00:30+08:00"},
    ):
        path = cli.write(tmp_path / "wrong-coverage.json", proof | coverage)
        cli.call("board", "--checkpoint-scope", "ready", path,
                 error="finalized checkpoint")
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


def test_member_checkpoint_binds_effective_class_version(visual_mod, tmp_path):
    from test_daily_tab_schedule import membership
    from test_t1_class_drilldown_gate import open_visual_class

    cli = offline_hourly_cli(tmp_path, launch="f" * 32)
    original, _ = hk_frames(cli.evidence)
    parent = group(
        "港股", market="HK", version="v2", strength=85, temperature="热",
        data_date=TRADE_DAY,
    )
    state = {}
    args = open_visual_class(visual_mod, cli.evidence, state, parent)
    cli.write(cli.evidence / ".hourly-visual.json", state | {"slot": args.slot})
    saved_frame, actual_frame = original("checkpoint"), original("actual")
    saved_row = member("00005", market="HK", data_date=TRADE_DAY, source=saved_frame)
    proof = membership(
        parent["name"], f"{TRADE_DAY}T17:40:00",
        [saved_row | {"source": actual_frame}],
        page_timestamp=f"{TRADE_DAY}T17:35+08:00", class_version="v2",
        source=actual_frame, tail_evidence=actual_frame,
    )
    for version in ("v1", "v2"):
        screen = {
            "page_index": 0, "page": proof["page"], "group": proof["group"],
            "version": ["class", version], "row_date": TRADE_DAY,
            "observed_at": f"{TRADE_DAY}T17:39+08:00",
            "page_timestamp": proof["page_timestamp"], "members": [saved_row],
            "member_count": 1, "source": saved_frame, "tail_evidence": saved_frame,
            "head_seen": True, "tail_seen": True,
        }
        checkpoint = cli.write(tmp_path / f"{version}.json", screen)
        assert cli.call(
            "checkpoint", "--op", "append", "--scope-key", version, checkpoint,
        )["accepted"]
        assert cli.call("checkpoint", "--op", "finalize", "--scope-key", version)[
            "complete"
        ]
    stale = cli.write(tmp_path / "stale.json", proof | {"version": ["class", "v1"]})
    cli.call("members", "--checkpoint-scope", "v1", stale, error="finalized checkpoint")
    current = cli.write(tmp_path / "current.json", proof)
    assert cli.call("members", "--checkpoint-scope", "v2", current)["complete"]


@pytest.mark.parametrize("kind", ["subpool", "series"])
def test_checkpoint_child_identity_and_manifest_anchor_bind_pages_and_submission(
    visual_mod, tmp_path, kind,
):
    from test_daily_tab_schedule import membership
    from test_t1_class_drilldown_gate import open_visual_class

    cli = offline_hourly_cli(tmp_path, launch="f" * 32)
    original, _ = hk_frames(cli.evidence)
    parent = group(
        "下钻类", market="HK", version="v2", strength=85, temperature="热",
        data_date=TRADE_DAY,
    )
    state = {}
    args = open_visual_class(visual_mod, cli.evidence, state, parent)
    product = "industry" if kind == "subpool" else "option_series"
    identity_key = f"{kind}_identity"
    identity = ["HK", product, "A"]
    directory_scope = {"directory_group": "B", "breadcrumb": "家族 > B"}
    directory_frame = original("directory")
    first = member_read(
        visual_mod, state, args, parent["name"], [
            member(
                "A", name="同名", market="HK", instrument_type=product,
                data_date=TRADE_DAY, temperature="热", signals=["温转热"],
                source=directory_frame, detail_source=original("wrapper-detail"),
            ),
        ],
        class_version="v2", source=directory_frame, tail_evidence=directory_frame,
        **directory_scope,
        **({"subpool_directory": True} if kind == "subpool" else {}),
    )
    pending = "pending_subpools" if kind == "subpool" else "pending_series"
    assert first[pending] == ["同名"]
    cli.write(cli.evidence / ".hourly-visual.json", state | {"slot": args.slot})
    saved, actual = original("saved-child"), original("submitted-child")
    row = member(
        "leaf", market="HK", data_date=TRADE_DAY, source=saved,
        instrument_type="option" if kind == "series" else "stock",
    )
    coverage = {}
    if kind == "series":
        row["expiry_group"] = "2027年03月"
        coverage["expiry_groups"] = [{"name": row["expiry_group"], "count": 1}]
    anchor = [f"{TRADE_DAY}T17:32:00+08:00", f"{TRADE_DAY}T17:30:00+08:00"]
    scope = {
        "page": f"{kind}_components", "group": parent["name"], kind: "同名",
        identity_key: identity, "manifest_anchor": anchor,
        "version": ["class", "v2"], "row_date": TRADE_DAY,
    }
    screen = {
        "page_index": 0, "observed_at": f"{TRADE_DAY}T17:38+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:35+08:00", "members": [row],
        "member_count": 1, "source": saved, "head_seen": True, "tail_seen": True,
        "tail_evidence": saved,
    } | scope | coverage | directory_scope
    proof = membership(
        parent["name"], f"{TRADE_DAY}T17:40:00", [row | {"source": actual}],
        page_timestamp=screen["page_timestamp"], class_version="v2",
        source=actual, tail_evidence=actual,
    ) | scope | coverage
    wrong_values = (
        {identity_key: ["HK", product, "B"]},
        {"manifest_anchor": [f"{TRADE_DAY}T17:33+08:00", anchor[1]]},
        {"directory_group": "A"}, {"breadcrumb": "家族 > A"},
    )

    def submit(op, key, payload, *, error=None):
        path = cli.write(tmp_path / "checkpoint-child.json", payload)
        if op == "members":
            return cli.call(op, "--checkpoint-scope", key, path, error=error)
        return cli.call("checkpoint", "--op", "append", "--scope-key", key, path)

    for index, wrong in enumerate(wrong_values):
        key = f"wrong-{index}"
        assert submit("checkpoint", key, screen | wrong)["accepted"]
        finalized = cli.call("checkpoint", "--op", "finalize", "--scope-key", key)
        assert finalized["complete"]
        submit("members", key, proof, error="finalized checkpoint scope")
    assert submit("checkpoint", "right", screen)["accepted"]
    finalized = cli.call("checkpoint", "--op", "finalize", "--scope-key", "right")
    assert finalized["complete"]
    for wrong in (
        *wrong_values, {"directory_observed_at": f"{TRADE_DAY}T17:33+08:00"},
    ):
        submit("members", "right", proof | wrong, error="finalized checkpoint scope")
    anchored_proof = proof.copy()
    del anchored_proof["manifest_anchor"]
    utc_anchor = [f"{TRADE_DAY}T09:32:00Z", f"{TRADE_DAY}T09:30:00Z"]
    anchored_proof |= {
        "directory_observed_at": utc_anchor[0],
        "directory_page_timestamp": utc_anchor[1],
    }
    assert submit("members", "right", anchored_proof)["complete"]
    cli.write(cli.evidence / ".hourly-visual.json", state | {"slot": args.slot})
    assert submit("members", "right", anchored_proof | {"directory_group": " B "})[
        "complete"
    ]

    head = screen | {"tail_seen": False, "tail_evidence": None}
    assert submit("checkpoint", "pages", head)["accepted"]
    tail = screen | {
        "page_index": 1, "head_seen": False, "observed_at": f"{TRADE_DAY}T17:39+08:00",
    }
    for wrong in wrong_values:
        response = submit("checkpoint", "pages", tail | wrong)
        assert response["gap"]["reason"] == "scope_mismatch"
    assert submit("checkpoint", "pages", tail | {"manifest_anchor": utc_anchor})[
        "accepted"
    ]
    final = cli.call("checkpoint", "--op", "finalize", "--scope-key", "pages")
    assert final["complete"]
    assert final["scope_binding"]["manifest_anchor"] == anchor


def test_hourly_checkpoint_cli_caps_hard_stops_and_successful_retries(tmp_path):
    cli = offline_hourly_cli(tmp_path)
    at = f"{TRADE_DAY}T17:10+08:00"
    skip = {
        "reason": "scroll_unresponsive", "retry_used": 2, "retry_limit": 2,
        "timeout_count": 3, "observed_at": at,
    }
    for invalid in (
        {"retry_used": 3, "retry_limit": 3}, {"retry_limit": 9},
        {"reason": "session_lost"}, {"reason": "login_security"},
    ):
        request = cli.write(tmp_path / "skip-invalid.json", skip | invalid)
        cli.call("checkpoint", "--op", "skip", "--scope-key", "skip", request,
                 error="retry")
    request = cli.write(tmp_path / "skip.json", skip)
    assert cli.call("checkpoint", "--op", "skip", "--scope-key", "skip", request)[
        "checkpoint_status"
    ] == "skipped_with_gap"
    screen = page(cli.day_dir, "screen", 0, ["A"], head=True, tail=True, count=1)
    screen |= {"observed_at": at, "page_timestamp": at}
    request = cli.write(tmp_path / "failed-step.json", {
        "observed_at": at, "page_index": 0, "reason": "step_timeout",
    })
    assert not cli.call("checkpoint", "--op", "append", "--scope-key", "other",
                        request)["accepted"]
    request = cli.write(tmp_path / "screen.json", screen)
    assert cli.call("checkpoint", "--op", "append", "--scope-key", "other",
                    request)["accepted"]
    final = cli.call("checkpoint", "--op", "finalize", "--scope-key", "other")
    assert final["complete"] is True
    assert final["collection_metrics"]["retry_counts"]["used"] == 1
    assert final["collection_metrics"]["timeout_count"] == 1
    stop = cli.write(tmp_path / "stop.json", skip | {
        "reason": "ambiguous_window_ownership", "retry_used": 0, "retry_limit": 0,
        "timeout_count": 0,
    })
    assert cli.call("checkpoint", "--op", "skip", "--scope-key", "stop", stop)[
        "checkpoint_status"
    ] == "hard_stop"
    cli.call("checkpoint", "--op", "append", "--scope-key", "blocked", request,
             error="hard stop")
    cli.call("checkpoint", "--op", "skip", "--scope-key", "blocked", stop,
             error="hard stop")
    cli.call("checkpoint", "--op", "finalize", "--scope-key", "other",
             error="hard stop")
    proof = board(f"{TRADE_DAY}T17:10:00", at, [group("A", data_date=TRADE_DAY)])
    board_input = cli.write(tmp_path / "stopped-board.json", proof)
    cli.call("board", board_input, error="hard stop")
    next_launch = offline_hourly_cli(tmp_path, launch="b" * 32)
    assert next_launch.call(
        "checkpoint", "--op", "append", "--scope-key", "new-session", request,
    )["accepted"]


@pytest.mark.parametrize(("reason", "limit", "timeouts"), [
    ("session_lost", 1, 0), ("scroll_unresponsive", 2, 2),
])
def test_checkpoint_retry_budget_applies_to_entire_class(
    tmp_path, reason, limit, timeouts,
):
    cli = offline_hourly_cli(tmp_path)

    def append(payload, *, error=None):
        path = cli.write(tmp_path / "attempt.json", payload)
        return cli.call("checkpoint", "--op", "append", "--scope-key", "class", path,
                        error=error)

    first = page(cli.day_dir, "first", 0, ["a"], head=True, count=2) | {
        "observed_at": f"{TRADE_DAY}T17:11+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:00+08:00",
    }
    invalid = append(first | {"source": "missing.png"})
    assert invalid["gap"]["reason"] == "invalid_original"
    for index in range(limit):
        assert not append({
            "reason": reason, "page_index": 0,
            "observed_at": f"{TRADE_DAY}T17:0{index + 8}+08:00",
        })["accepted"]
    assert append(first)["accepted"]
    append({
        "reason": reason, "page_index": 1, "observed_at": f"{TRADE_DAY}T17:12+08:00",
    }, error="exceeds the recovery limit")
    last = page(cli.day_dir, "last", 1, ["a", "b"], tail=True, count=2) | {
        "observed_at": f"{TRADE_DAY}T17:13+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:00+08:00",
    }
    assert append(last)["accepted"]
    final = cli.call("checkpoint", "--op", "finalize", "--scope-key", "class")
    assert final["complete"]
    assert [item["reason"] for item in final["rejected_attempts"]] == [
        "invalid_original",
    ]
    assert [event["reason"] for event in final["retry_events"]] == [reason] * limit
    assert final["collection_metrics"]["retry_counts"] == {
        "used": limit, "limit": limit,
    }
    assert final["collection_metrics"]["timeout_count"] == timeouts


def test_checkpoint_retry_and_skip_summary_count_same_timeout_once(tmp_path):
    cli = offline_hourly_cli(tmp_path)
    key = ("--scope-key", "class")
    at = f"{TRADE_DAY}T17:09+08:00"
    event = cli.write(tmp_path / "timeout.json", {
        "reason": "step_timeout", "page_index": 0, "observed_at": at,
    })
    assert not cli.call("checkpoint", "--op", "append", *key, event)["accepted"]
    gap = cli.write(tmp_path / "skip.json", {
        "reason": "step_timeout", "retry_used": 1, "retry_limit": 2,
        "timeout_count": 1, "observed_at": at,
    })
    cli.call("checkpoint", "--op", "skip", *key, gap)
    screen = page(cli.day_dir, "resumed", 0, ["a"], head=True, tail=True, count=1) | {
        "observed_at": f"{TRADE_DAY}T17:10+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:00+08:00",
    }
    path = cli.write(tmp_path / "resume.json", screen)
    assert cli.call("checkpoint", "--op", "append", *key, path)["accepted"]
    final = cli.call("checkpoint", "--op", "finalize", *key)
    assert final["complete"]
    assert final["collection_metrics"]["retry_counts"] == {"used": 1, "limit": 2}
    assert final["collection_metrics"]["timeout_count"] == 1


def test_checkpoint_consecutive_skips_keep_independent_budgets(tmp_path):
    cli = offline_hourly_cli(tmp_path)
    scope = ("--scope-key", "class")

    def request(op, payload, *, error=None):
        path = cli.write(tmp_path / "request.json", payload)
        return cli.call("checkpoint", "--op", op, *scope, path, error=error)

    for minute, reason, limit, timeouts in (
        (5, "session_lost", 1, 0), (6, "scroll_unresponsive", 2, 1),
    ):
        assert request("skip", {
            "reason": reason, "retry_used": 1, "retry_limit": limit,
            "timeout_count": timeouts, "observed_at": f"{TRADE_DAY}T17:0{minute}+08:00",
        })["checkpoint_status"] == "skipped_with_gap"
    session = {
        "reason": "session_lost", "page_index": 0,
        "observed_at": f"{TRADE_DAY}T17:07+08:00",
    }
    request("append", session, error="exceeds the recovery limit")
    scroll = session | {
        "reason": "step_timeout", "observed_at": f"{TRADE_DAY}T17:08+08:00",
    }
    assert not request("append", scroll)["accepted"]
    skipped = request("skip", scroll | {
        "retry_used": 2, "retry_limit": 2, "timeout_count": 2,
    })
    assert [gap["reason"] for gap in skipped["prior_gaps"]] == [
        "session_lost", "scroll_unresponsive",
    ]
    screen = page(cli.day_dir, "resumed", 0, ["a"], head=True, tail=True, count=1)
    assert request("append", screen | {
        "observed_at": f"{TRADE_DAY}T17:10+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:00+08:00",
    })["accepted"]
    final = cli.call("checkpoint", "--op", "finalize", *scope)
    assert final["complete"]
    metrics = final["collection_metrics"]
    assert metrics["retry_counts"] == {"used": 3, "limit": 3}
    assert metrics["retry_counts_by_kind"] == {
        "scroll": {"used": 2, "limit": 2}, "session": {"used": 1, "limit": 1},
    }
    assert metrics["timeout_count"] == 2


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


@pytest.mark.parametrize(("inverse", "sibling_loss"), [
    (False, False), (True, False), (False, True),
])
def test_pending_original_blocks_subpool_zero_hit_completion(
    visual_mod, tmp_path, inverse, sibling_loss,
):
    from test_daily_tab_schedule import membership
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_visual_revision import confirmed_children

    cli = offline_hourly_cli(tmp_path)
    path, args, state, parent, _, original = capture_hk(
        visual_mod, cli.evidence, include_hit=not inverse, include_inverse=inverse,
        inverse_code="7376.HK",
    )
    cli.write(cli.evidence / ".hourly-visual.json", state)
    name = parent["name"]
    child = "香港反向做空ETF" if inverse else "香港港股宽基ETF"
    code = "7376.HK" if inverse else "2001.HK"
    hit_bucket = "inverse_proxy_hits" if inverse else "direct_hits"

    def verify(minute, *, pending, hit, pending_child=None):
        cutoff = f"{TRADE_DAY}T17:{minute}+08:00"
        at = visual_mod.instant(cutoff)
        document = export_at(visual_mod, args, cutoff)
        active = document["classes"][name]
        coverage = active["subpool_coverage"]
        assert active["complete"] is not pending
        assert active["pending_subpools"] == (
            [pending_child or child] if pending else []
        )
        assert coverage["zero_hit_complete"] is (not pending and not hit)
        assert [row["instrument_id"] for row in coverage[hit_bucket]] == (
            [code] if hit else []
        )
        manifests = document["member_observations"]
        children = confirmed_children(
            manifests[-1], "short", document["subpool_observations"],
            prior_manifests=manifests,
        )
        assert (children is None) is pending
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": [parent]}},
        }
        wave = wave_readiness(DAY, (projection, {}, {"cutoff": cutoff}), at, [path])
        assert wave["ready_classes"] == ([] if pending else [name])
        assert wave["pending_drill_classes"] == ([name] if pending else [])

    verify("41", pending=False, hit=True)
    identity = {"market": "HK", "instrument_type": "ETF", "instrument_id": code}
    request = cli.write(tmp_path / "withdraw", {
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00", "board_row": parent,
        "manifest": {"member_changes": [identity | {
            "subpool": child, "withdrawn": True, "detail_source": "frames/missing.png",
        }]},
    })
    result = cli.call("reuse", "--op", "apply", request)
    assert result["action"] == "partial_refetch"
    assert result["pending_details"] == [code]
    verify("42:30", pending=True, hit=False)
    repair = cli.write(tmp_path / "repair", {
        "group": name, "page": "subpool_components", "class_version": "hk-v2",
        "observed_at": f"{TRADE_DAY}T17:43+08:00", "details_only": True,
        "subpool": child, "subpool_identity": ["HK", "etf_group", child],
        "members": [identity | {
            "data_date": TRADE_DAY, "detail_source": original("withdrawal-proof"),
        }],
    })
    if sibling_loss:
        (cli.day_dir / "frames/leaf-3.png").unlink()
    response = cli.call("members", repair)
    assert response["complete"] is not sibling_loss
    if sibling_loss:
        sibling = "香港杠杆做多ETF"
        assert response["pending_subpools"] == [sibling]
        verify("44", pending=True, hit=False, pending_child=sibling)
        frame = original("replacement-sibling")
        proof = membership(
            name, f"{TRADE_DAY}T17:45:00", [
                member(
                    f"3{index:03}.HK", market="HK", data_date=None, strength=50,
                    source=frame,
                )
                for index in range(1, HK_SUBPOOLS[sibling] + 1)
            ],
            class_version="hk-v2", page="subpool_components", subpool=sibling,
            subpool_identity=["HK", "etf_group", sibling],
            page_timestamp=f"{TRADE_DAY}T17:30+08:00", source=frame,
            tail_evidence=frame,
        )
        submitted = cli.write(tmp_path / "recollect-sibling", proof)
        assert cli.call("members", submitted)["complete"]
    verify("46" if sibling_loss else "44", pending=False, hit=False)


@pytest.mark.parametrize("details_only", [False, True])
@pytest.mark.parametrize("missing_clock", [False, True])
def test_member_login_blocker_takes_precedence_over_pending_repair(
    visual_mod, tmp_path, details_only, missing_clock,
):
    case = option_reuse_case(
        visual_mod, tmp_path, {}, ordinary_hit=True, launch="f" * 32,
    )
    assert case.reuse("apply", 40, [{
        "instrument_id": "ordinary", "withdrawn": True,
        "detail_source": "frames/missing.png",
    }])["pending_details"] == ["ordinary"]
    name = case.parent["name"]
    state_path = case.cli.evidence / ".hourly-visual.json"
    state = json.loads(state_path.read_bytes())
    repair = state["active"]["candidates"][name]["detail_reuse"][""]
    assert repair["pending_detail_observed_at"] == f"{TRADE_DAY}T17:40:00+08:00"
    if missing_clock:
        del repair["pending_detail_observed_at"]
        case.cli.write(state_path, state)
    archived = collection_recovery.load_daily_pool(case.pool, DAY)
    blocker = {
        "group": name, "blocker": "login_security", "hard_stop": True,
        "source": case.original("security-challenge"),
    }
    if details_only:
        blocker["details_only"] = True
    request = tmp_path / "login-blocker"
    path = case.cli.write(
        request, blocker | {"observed_at": f"{TRADE_DAY}T16:59+08:00"},
    )
    case.cli.call("members", path, error="outside its slot")
    assert case.cli.call("status")["status"] == "ready"
    path = case.cli.write(
        request, blocker | {"observed_at": f"{TRADE_DAY}T17:40+08:00"},
    )
    response = case.cli.call("members", path)
    assert response["status"] == "login_security" and response["complete"] is False
    blocked = json.loads(state_path.read_bytes())
    assert blocked["login_blocked"] is True
    assert blocked["login_hard_stop"] is True
    assert blocked["blocked_at"] == f"{TRADE_DAY}T17:40:00+08:00"
    assert case.cli.call("status")["status"] == "login_security"
    assert collection_recovery.load_daily_pool(case.pool, DAY) == archived


@pytest.mark.parametrize("subpool", [False, True])
@pytest.mark.parametrize("attempt", ["17:39", "17:40"])
@pytest.mark.parametrize(("details_only", "second_apply"), [
    (True, None), (False, None), (False, "with-state"),
    (False, "archive-at-reapply"), (False, "archive-at-submit"),
], ids=["details", "full-page", "after-reapply", "archive-at-reapply",
        "archive-at-submit"])
def test_member_repair_must_follow_same_launch_correction(
    visual_mod, tmp_path, subpool, attempt, details_only, second_apply,
):
    from test_daily_tab_schedule import membership
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_facts import hourly_member_location, verify_hourly_member_scope

    launch = "f" * 32
    if subpool:
        cli = offline_hourly_cli(tmp_path, launch=launch)
        pool, args, state, parent, _, original = capture_hk(
            visual_mod, cli.evidence, include_hit=True,
        )
        cli.write(cli.evidence / ".hourly-visual.json", state | {"slot": args.slot})
        child = "香港港股宽基ETF"
        market, code, version, direction = "HK", "2001.HK", "hk-v2", "short"
        scope = {
            "subpool": child, "page": "subpool_components",
            "subpool_identity": ["HK", "etf_group", child],
        }
        bucket = "subpool_observations"
    else:
        case = option_reuse_case(
            visual_mod, tmp_path, {}, ordinary_hit=True, launch=launch,
        )
        cli, pool, args, parent, original = (
            case.cli, case.pool, case.args, case.parent, case.original,
        )
        market, code, version, direction = "CN", "ordinary", "v2", "long"
        scope, bucket = {"page": "class_components"}, "member_observations"
    name = parent["name"]
    state_path = cli.evidence / ".hourly-visual.json"
    assert json.loads(state_path.read_bytes())["active"]["launch"] == launch
    identity = {"market": market, "instrument_type": "ETF", "instrument_id": code}
    correction = identity | {"withdrawn": True, "detail_source": "frames/missing.png"}
    if subpool:
        correction["subpool"] = child
    request = cli.write(tmp_path / "correction", {
        "board_row": parent,
        "observed_at": f"{TRADE_DAY}T17:40+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00",
        "manifest": {"member_changes": [correction]},
    })
    assert cli.call("reuse", "--op", "apply", request)["pending_details"] == [code]

    def drop_local_repair():
        state = json.loads(state_path.read_bytes())
        for candidate in (
            state["active"]["candidates"][name],
            state["probe_scope"]["pending_candidates"][name],
        ):
            candidate.pop("detail_reuse", None)
            candidate.pop("pending_repair_floors", None)
        cli.write(state_path, state)

    if second_apply:
        if second_apply == "archive-at-reapply":
            drop_local_repair()
        request = cli.write(tmp_path / "reapply", {
            "board_row": parent,
            "observed_at": f"{TRADE_DAY}T17:41+08:00",
            "page_timestamp": f"{TRADE_DAY}T17:30+08:00",
        })
        assert cli.call("reuse", "--op", "apply", request)["applied"]
        if second_apply == "archive-at-submit":
            drop_local_repair()
    original_state = state_path.read_bytes()
    fact = {
        "group": name, "direction": direction, "market": market,
        "instrument_type": "ETF", "identity": code, "code": code,
    }

    def verify(clock, *, ready, hit):
        cutoff = f"{TRADE_DAY}T{clock}+08:00"
        at = visual_mod.instant(cutoff)
        document = export_at(visual_mod, args, cutoff)
        active = document["classes"][name]
        assert active["complete"] is ready
        assert [row["instrument_id"] for row in active["drilldown_candidates"]] == (
            [code] if hit else []
        )
        index, row_index, record = next(
            (index, index_row, row)
            for index, scan in enumerate(document[bucket])
            for index_row, row in enumerate(scan["members"])
            if row["instrument_id"] == code
        )
        location = hourly_member_location(f"$.{bucket}[{index}].members[{row_index}]")
        if hit:
            verify_hourly_member_scope(document, location, fact, record, at)
        else:
            with pytest.raises(ValueError, match="inactive|resolved class|superseded"):
                verify_hourly_member_scope(document, location, fact, record, at)
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": [parent]}},
        }
        wave = wave_readiness(DAY, (projection, {}, {"cutoff": cutoff}), at, [pool])
        assert wave["ready_classes"] == ([name] if ready else [])
        assert wave["pending_drill_classes"] == ([] if ready else [name])
        return document

    historical = verify("17:39:30", ready=True, hit=True)
    frame = original("withdrawal-proof")
    if details_only:
        repair = scope | {
            "group": name, "class_version": version, "details_only": True,
            "observed_at": f"{TRADE_DAY}T{attempt}+08:00",
            "members": [identity | {"data_date": TRADE_DAY, "detail_source": frame}],
        }
    else:
        prior = next(scan for scan in historical[bucket] if any(
            row["instrument_id"] == code for row in scan["members"]
        ))
        rows = [
            row | {"source": frame, "detail_source": frame, "strength": 50,
                   "temperature": "平", "signals": []}
            if row["instrument_id"] == code else row
            for row in prior["members"]
        ]
        repair = membership(
            name, f"{TRADE_DAY}T{attempt}:00", rows, class_version=version,
            source=frame, tail_evidence=frame,
            page_timestamp=prior["page_timestamp"],
        ) | scope
    cli.call(
        "members", cli.write(tmp_path / "repair", repair),
        error="must be later than the pending correction",
    )
    assert state_path.read_bytes() == original_state
    assert verify("17:39:30", ready=True, hit=True) == historical
    verify("17:40:30", ready=False, hit=False)
    completed = "17:42" if second_apply else "17:41"
    repair["observed_at"] = f"{TRADE_DAY}T{completed}+08:00"
    assert cli.call("members", cli.write(tmp_path / "repair", repair))["complete"]
    verify(f"{completed}:30", ready=True, hit=False)
    assert verify("17:39:30", ready=True, hit=True) == historical


@pytest.mark.parametrize("pending_first", [True, False])
@pytest.mark.parametrize(("field", "value"), [
    ("withdrawn", True), ("removed", True), ("code", "different-code"),
    ("inverse_proxy", True), ("leveraged", True), ("requires_series_drilldown", True),
    ("currency", "CNH"), ("inverse_factor", 2), (None, None),
], ids=["withdrawn", "removed", "code", "inverse", "leverage", "series",
        "currency", "inverse-factor", "compatible"])
def test_paper_facts_rejects_same_timestamp_member_conflict(
    visual_mod, tmp_path, pending_first, field, value,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_facts import hourly_member_location, verify_hourly_member_scope

    case = option_reuse_case(visual_mod, tmp_path, {}, ordinary_hit=True)
    cutoff = f"{TRADE_DAY}T17:40+08:00"
    at = visual_mod.instant(cutoff)
    document = export_at(visual_mod, case.args, cutoff)
    [hit] = document["member_observations"]
    [record] = hit["members"]
    fact = {
        "group": case.parent["name"], "direction": "long", "market": "CN",
        "instrument_type": "ETF", "identity": "ordinary", "code": "ordinary",
    }

    def verify(index):
        location = hourly_member_location(f"$.member_observations[{index}].members[0]")
        verify_hourly_member_scope(document, location, fact, record, at)

    verify(0)
    peer = hit | {"members": [record | ({field: value} if field else {})]}
    if field in ("withdrawn", "removed"):
        peer.update(complete=False, pending_member_repairs=True)
    document["member_observations"] = (
        [peer, hit] if pending_first else [hit, peer]
    )
    if field is None:
        verify(0)
        verify(1)
    else:
        with pytest.raises(ValueError, match="superseded"):
            verify(int(pending_first))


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
    # Rescan a retained child against the expanded manifest, using a new frame.
    (path.parent / "frames/replacement-leaf.png").unlink()
    query = {key: value for key, value in request.items() if key != "manifest"}
    query["observed_at"] = f"{TRADE_DAY}T17:50+08:00"
    reopened = cli.call("reuse", "--op", "apply", cli.write(tmp_path / "again", query))
    assert reopened["pending_subpools"] == [missing]
    frame = original("recollected")
    refreshed = [row | {"source": frame} for row in rows]
    refreshed[0].update(
        strength=15, temperature="凉", signals=["凉转寒"], data_date=TRADE_DAY,
        detail_source=original("recollected-detail"),
    )
    recollected = leaf | {
        "observed_at": f"{TRADE_DAY}T17:51+08:00", "source": frame,
        "tail_evidence": frame, "members": refreshed,
    }
    assert cli.call("members", cli.write(tmp_path / "fresh-leaf", recollected))[
        "complete"
    ] is True
    cutoff = f"{TRADE_DAY}T17:52+08:00"
    final = export_at(visual_mod, args, cutoff)
    active = final["classes"]["香港ETF"]
    assert active["complete"] is True
    assert active["subpool_coverage"]["completed_subpools"] == [*HK_SUBPOOLS, added]
    fresh_leaf = next(
        record for record in reversed(final["subpool_observations"])
        if record["subpool"] == missing
    )
    assert [hit["instrument_id"] for hit in resolved_subpool_hits(
        final, fresh_leaf, active,
    )] == ["3001.HK"]
    [final_parent] = final["board"]["rows"]
    assert complete_class(
        final, final_parent, "香港ETF", scope, window, visual_mod.instant(cutoff),
    ) is not None
    assert wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff), [path],
    )["ready_classes"] == ["香港ETF"]
    query["observed_at"] = cutoff
    assert cli.call("reuse", "--op", "plan", cli.write(tmp_path / "final-plan", query))[
        "action"
    ] == "reuse_complete"
    # Only the first directory capture is lost. The new directory and leaves survive.
    (path.parent / "frames/directory.png").unlink()
    assert (path.parent / "frames/new-directory.png").is_file()
    cutoff = f"{TRADE_DAY}T17:53+08:00"
    query["observed_at"] = cutoff
    command = cli.write(tmp_path / "missing-anchor.json", query)
    plan = cli.call("reuse", "--op", "plan", command)
    retained = set(HK_SUBPOOLS) - {missing}
    assert plan["action"] == "partial_refetch"
    assert set(plan["pending_subpools"]) == retained
    assert set(plan["reused_subpools"]) == {missing, added}
    assert plan["missing_originals"] == ["frames/directory.png"]
    assert set(export_at(
        visual_mod, args, cutoff,
    )["classes"][parent["name"]]["pending_subpools"]) == retained
    assert wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff), [path],
    )["pending_drill_classes"] == [parent["name"]]

    reopened = cli.call("reuse", "--op", "apply", command)
    assert set(reopened["pending_subpools"]) == retained
    for minute, name in enumerate(sorted(retained), start=54):
        frame = original(f"refreshed-{minute}")
        current_leaf = leaf | {
            "subpool": name, "subpool_identity": ["HK", "etf_group", name],
            "observed_at": f"{TRADE_DAY}T17:{minute}:00+08:00",
            "source": frame, "tail_evidence": frame, "member_count": 1,
            "members": [member(f"5{minute:03}.HK", market="HK", data_date=None,
                               strength=50, source=frame)],
        }
        submitted = cli.write(tmp_path / "direct.json", current_leaf)
        complete = cli.call("members", submitted)
    assert complete["complete"]
    cutoff = f"{TRADE_DAY}T17:58+08:00"
    query["observed_at"] = cutoff
    restored = cli.call(
        "reuse", "--op", "plan", cli.write(tmp_path / "direct-plan.json", query),
    )
    assert restored["action"] == "reuse_complete"
    assert set(restored["reused_subpools"]) == {*HK_SUBPOOLS, added}
    assert export_at(visual_mod, args, cutoff)["classes"][parent["name"]]["complete"]
    assert wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff), [path],
    )["ready_classes"] == [parent["name"]]


def test_partial_direct_rescans_revoke_retained_direct_and_inverse_hits(
    visual_mod, tmp_path,
):
    from test_t1_class_drilldown_gate import export_at, write_private_json

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_visual_revision import confirmed_children

    cli = offline_hourly_cli(tmp_path)
    path, args, state, parent, directory, original = capture_hk(
        visual_mod, cli.evidence, include_hit=True, include_inverse=True,
    )
    cli.write(args.state, state)
    expanded_source = original("expanded")
    added = "新增分类"
    request = {
        "observed_at": f"{TRADE_DAY}T17:43+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00", "board_row": parent,
        "manifest": {
            "members": [*directory, subpool_row(
                added, 12, "凉", kind="etf_group", source=expanded_source,
            )],
            "member_count": 12, "source": expanded_source,
            "tail_seen": True, "tail_evidence": expanded_source,
        },
    }
    applied = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "expand.json", request),
    )
    assert applied["pending_subpools"] == [added]
    raw = collection_recovery.load_daily_pool(path, DAY)
    manifest = raw["member_observations"][-1]
    leaves = raw["subpool_observations"]
    retained = {leaf["subpool"]: leaf for leaf in leaves}
    inverse, direct = list(HK_SUBPOOLS)[:2]
    source = original("added-leaf")
    leaf = {
        "group": parent["name"], "subpool": added,
        "subpool_identity": ["HK", "etf_group", added], "page": "subpool_components",
        "page_timestamp": request["page_timestamp"],
        "observed_at": f"{TRADE_DAY}T17:44+08:00", "class_version": "hk-v2",
        "member_count": 1, "source": source, "tail_seen": True,
        "tail_evidence": source,
        "members": [member("5001.HK", market="HK", strength=42,
                           data_date=None, source=source)],
    }
    assert cli.call("members", cli.write(tmp_path / "added.json", leaf))["complete"]
    earlier = f"{TRADE_DAY}T17:45+08:00"
    prior = export_at(visual_mod, args, earlier)["classes"][parent["name"]]
    coverage = prior["subpool_coverage"]
    assert prior["complete"]
    assert [row["instrument_id"] for row in coverage["direct_hits"]] == ["2001.HK"]
    assert [row["instrument_id"] for row in coverage["inverse_proxy_hits"]] == [
        "1001.HK",
    ]
    for child in (direct, inverse):
        previous = retained[child]
        frame = original(f"partial-{previous['proxy_mode']}")
        removed = previous["members"][0] | {"withdrawn": True, "source": frame}
        partial = previous | {
            "observed_at": f"{TRADE_DAY}T17:46+08:00", "complete": False,
            "tail_seen": False, "tail_evidence": None, "source": frame,
            "manifest_observed_at": manifest["observed_at"],
            "manifest_page_timestamp": manifest["page_timestamp"],
            "members": [removed],
        }
        collection_recovery.write_pool_record(
            path, DAY, "subpool_observations", partial,
        )
        assert (path.parent / previous["source"]).is_file()
    cutoff = f"{TRADE_DAY}T17:47+08:00"
    current = export_at(visual_mod, args, cutoff)
    active = current["classes"][parent["name"]]
    coverage = active["subpool_coverage"]
    assert coverage["direct_hits"] == coverage["inverse_proxy_hits"] == []
    assert set(coverage["pending_subpools"]) == {direct, inverse}
    assert active["complete"] is False
    latest = current["member_observations"][-1]
    assert confirmed_children(
        latest, "short", current["subpool_observations"],
        prior_manifests=current["member_observations"],
    ) is None
    projection = {
        "board_version": request["page_timestamp"],
        "collection": {"parent_board": {"groups": [parent]}},
    }
    wave = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff), [path],
    )
    assert parent["name"] in wave["pending_drill_classes"]
    new_retained = [
        retained[name] | {"observed_at": cutoff} for name in (direct, inverse)
    ]
    legacy = write_private_json(
        path.with_name(f"visual-evidence-pool-{args.launch}.json"),
        {"subpool_observations": new_retained},
    )
    raw = collection_recovery.load_daily_pool(path, DAY)
    assert confirmed_children(
        manifest, "short", raw["subpool_observations"], other_leaves=new_retained,
        prior_manifests=raw["member_observations"],
    ) is None
    assert confirmed_children(
        manifest, "short", new_retained, other_leaves=raw["subpool_observations"],
        prior_manifests=raw["member_observations"],
    ) is None
    combined = wave_readiness(
        DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff),
        [legacy, path],
    )
    assert combined["pending_drill_classes"] == [parent["name"]]
    assert combined["ready_classes"] == []
    query = {k: v for k, v in request.items() if k != "manifest"} | {
        "observed_at": cutoff,
    }
    result = cli.call(
        "reuse", "--op", "plan", cli.write(tmp_path / "pending.json", query),
    )
    assert set(result["pending_subpools"]) == {direct, inverse}

    direct_anchor = {
        "manifest_observed_at": manifest["observed_at"],
        "manifest_page_timestamp": manifest["page_timestamp"],
    }
    for child in (direct, inverse):
        collection_recovery.write_pool_record(
            path, DAY, "subpool_observations",
            retained[child] | direct_anchor | {
                "observed_at": f"{TRADE_DAY}T17:48+08:00",
            },
        )
    raw = collection_recovery.load_daily_pool(path, DAY)
    cutoff = f"{TRADE_DAY}T17:49+08:00"
    conflict = retained[direct] | direct_anchor | {
        "observed_at": cutoff, "complete": False, "tail_seen": False,
        "members": [retained[direct]["members"][0] | {"withdrawn": True}],
    }
    for fields, ready in (
        ({"subpool_identity": ["HK", "etf_group", "别的子池"]}, True),
        ({"manifest_observed_at": f"{TRADE_DAY}T17:47+08:00"}, True),
        ({"subpool_identity": None}, False),
    ):
        foreign = conflict | fields
        write_private_json(legacy, {"subpool_observations": [foreign]})
        children = confirmed_children(
            manifest, "short", raw["subpool_observations"], other_leaves=[foreign],
            prior_manifests=raw["member_observations"],
        )
        assert (children is not None) is ready
        wave = wave_readiness(
            DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff),
            [legacy, path],
        )
        assert wave["ready_classes"] == ([parent["name"]] if ready else [])
        assert wave["pending_drill_classes"] == ([] if ready else [parent["name"]])


def test_concurrent_reuse_apply_composes_same_leaf_withdrawals(
    visual_mod, tmp_path, monkeypatch,
):
    from test_t1_class_drilldown_gate import export_at

    cli = offline_hourly_cli(tmp_path)
    path, args, state, parent, _, _ = capture_hk(
        visual_mod, cli.evidence, include_hit=True,
    )
    cli.write(args.state, state)
    first_locked, second_at_lock, first_done = (Event() for _ in range(3))
    original_lock = visual_mod.state_lock

    @contextmanager
    def interleaved_lock(path):
        first = current_thread().name.endswith("_0")
        if not first:
            second_at_lock.set()
            assert first_done.wait(timeout=6)
        with original_lock(path):
            if first:
                first_locked.set()
                assert second_at_lock.wait(timeout=6)
            yield

    monkeypatch.setattr(visual_mod, "state_lock", interleaved_lock)
    child = "香港港股宽基ETF"

    def apply(code, minute):
        request = cli.write(tmp_path / code, {
            "observed_at": f"{TRADE_DAY}T17:{minute}+08:00",
            "page_timestamp": f"{TRADE_DAY}T17:30+08:00", "board_row": parent,
            "manifest": {"member_changes": [{
                "subpool": child, "market": "HK", "instrument_type": "ETF",
                "instrument_id": code, "withdrawn": True,
            }]},
        })
        try:
            return visual_mod.reuse_command(
                SimpleNamespace(**vars(args), op="apply", input=request),
                visual_mod.instant(args.slot),
            )
        finally:
            if minute == 42:
                first_done.set()

    with ThreadPoolExecutor(max_workers=2) as executor:
        one = executor.submit(apply, "2001.HK", 42)
        assert first_locked.wait(timeout=6)
        two = executor.submit(apply, "2002.HK", 43)
        assert one.result(timeout=8)["action"] == "recompute_only"
        assert two.result(timeout=8)["action"] == "recompute_only"
    pool = collection_recovery.load_daily_pool(path, DAY)
    leaves = [leaf for leaf in pool["subpool_observations"] if leaf["subpool"] == child]
    withdrawn = {
        row["instrument_id"] for row in leaves[-1]["members"] if row.get("withdrawn")
    }
    assert withdrawn == {"2001.HK", "2002.HK"}
    exported = export_at(visual_mod, args, f"{TRADE_DAY}T17:44+08:00")
    result = exported["classes"]["香港ETF"]["subpool_coverage"]
    assert result["zero_hit_complete"] is True
    assert not list(path.parent.rglob("*.lock"))


@pytest.mark.parametrize("invalid", [
    "unknown", "first-baseline", "unselected-baseline", "target-day", "withdrawal",
    "direction",
])
def test_ineligible_reuse_apply_leaves_board_state_intact(
    visual_mod, tmp_path, invalid,
):
    cli = offline_hourly_cli(tmp_path)
    parent = group(
        "A", version="v2", strength=80, temperature="热", data_date=TRADE_DAY,
    )
    if invalid == "unselected-baseline":
        state = {}
        args = replay_args(cli.evidence, "16")
        result = board_read(visual_mod, state, args, [parent], archive=True)
        assert result["candidates"] == []
        cli.write(cli.evidence / ".hourly-visual.json", state)
    elif invalid != "first-baseline":
        path, _, state, parent, _, _ = capture_hk(visual_mod, cli.evidence)
        cli.write(cli.evidence / ".hourly-visual.json", state)
        assert path.is_dir()
    state_path = cli.evidence / ".hourly-visual.json"
    before = state_path.read_bytes() if state_path.exists() else None
    options = {
        "unknown": {"name": "unknown"},
        "target-day": {"row_date": "2026-12-13"},
        "direction": {"strength": 85, "temperature": "热"},
    }
    request = {
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00",
        "board_row": parent | options.get(invalid, {}),
    }
    if invalid == "withdrawal":
        request["applicability"] = {"targets": {"HK": None}}
    result = cli.call("reuse", "--op", "apply", cli.write(tmp_path / "apply", request))
    assert result["action"] == "full_scan"
    assert result["applied"] is False
    assert (state_path.read_bytes() if state_path.exists() else None) == before
    name = request["board_row"]["name"]
    invalid_members = cli.write(tmp_path / "members", {
        "observed_at": f"{TRADE_DAY}T17:45+08:00", "group": name,
        "page": "class_components",
    })
    response = cli.call("members", invalid_members)
    assert not response.get("complete")
    if invalid in ("first-baseline", "unselected-baseline"):
        valid = board(f"{TRADE_DAY}T17:46:00", f"{TRADE_DAY}T17:30+08:00", [parent])
        expected = "baseline" if invalid == "first-baseline" else "current"
        assert cli.call("board", cli.write(tmp_path / "board", valid))["status"] == (
            expected
        )


def test_reuse_calendar_only_apply_changes_formal_hits_at_cutoff(visual_mod, tmp_path):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.market_calendars import builtin_applicability

    cli = offline_hourly_cli(tmp_path)
    original, _ = hk_frames(cli.evidence)
    args = replay_args(cli.evidence, "17")
    parent = group(
        "Composite", market=None, strength=15, temperature="凉", version="v2",
        data_date="2026-12-11",
    )
    builtin = builtin_applicability(DAY)
    initial = {
        field: {market: builtin[field][market] for market in ("CN", "HK")}
        for field in ("targets", "target_evidence")
    }
    state = {}
    assert board_read(
        visual_mod, state, args, [parent], applicability=initial, archive=True,
    )["candidates"] == [parent["name"]]
    detail = original("jp-detail")
    rows = [
        member("JP-known", market="JP", data_date=TRADE_DAY, strength=15,
               signals=["凉转寒"], source=detail, detail_source=detail),
        member("unmapped", market="UNKNOWN", data_date="2026-12-11", strength=15,
               signals=["凉转寒"], source=detail, detail_source=detail),
    ]
    scan = member_read(
        visual_mod, state, args, parent["name"], rows, archive=True,
        class_version="v2", source=detail, tail_evidence=detail,
    )
    assert scan["complete"]
    assert {row["instrument_id"] for row in scan["missing_date_proof_members"]} == {
        "JP-known", "unmapped",
    }
    cli.write(args.state, state)
    supplement = {
        "targets": {"JP": TRADE_DAY},
        "target_evidence": {"JP": {
            "state": "verified", "kind": "equity", "report_date": DAY,
            "covered_through": TRADE_DAY,
            "basis_date": TRADE_DAY, "source": "test calendar", "sessions": [TRADE_DAY],
        }},
    }
    request = {
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00",
        "board_row": parent, "applicability": supplement,
    }
    before = export_at(visual_mod, args, f"{TRADE_DAY}T17:41+08:00")
    assert before["classes"][parent["name"]]["drilldown_candidates"] == []
    applied = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "calendar", request),
    )
    hits = applied["recomputed_result"]["hits"]
    assert [row["instrument_id"] for row in hits] == ["JP-known"]
    after = export_at(visual_mod, args, f"{TRADE_DAY}T17:43+08:00")
    current = after["classes"][parent["name"]]
    assert [row["instrument_id"] for row in current["drilldown_candidates"]] == [
        "JP-known",
    ]
    assert [row["instrument_id"] for row in current["missing_date_proof_members"]] == [
        "unmapped",
    ]
    assert export_at(visual_mod, args, f"{TRADE_DAY}T17:41+08:00") == before
    withdraw = request | {
        "observed_at": f"{TRADE_DAY}T17:44+08:00",
        "applicability": {"targets": {"JP": None}},
    }
    withdrawn = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "withdraw", withdraw),
    )
    assert withdrawn["recomputed_result"]["hits"] == []
    latest = export_at(visual_mod, args, f"{TRADE_DAY}T17:45+08:00")
    assert latest["classes"][parent["name"]]["drilldown_candidates"] == []


def test_stricter_reuse_calendar_invalidates_only_the_early_class(
    visual_mod, tmp_path,
):
    from test_daily_tab_schedule import hk_correction_calendar, membership
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_approval import wave_readiness

    cli = offline_hourly_cli(tmp_path, launch="f" * 32)
    original, _ = hk_frames(cli.evidence)
    state = {}
    args = replay_args(cli.evidence, "17")
    hk = group(
        "港股", market="HK", version="v2", strength=84, temperature="热",
        data_date=TRADE_DAY,
    )
    cn = group(
        "A股", market="CN", version="v2", strength=84, temperature="热",
        data_date=TRADE_DAY,
    )
    calendar = {
        "targets": {"HK": TRADE_DAY, "CN": TRADE_DAY},
        "target_evidence": {
            "HK": hk_correction_calendar(TRADE_DAY, DAY, half_day=True),
            "CN": builtin_applicability(DAY)["target_evidence"]["CN"],
        },
    }
    board_read(
        visual_mod, state, replay_args(cli.evidence, "16"),
        [hk | {"version": "v1"}, cn | {"version": "v1"}],
        applicability=calendar, archive=True,
    )
    assert board_read(
        visual_mod, state, args, [hk, cn], applicability=calendar, archive=True,
    )["candidates"] == [hk["name"], cn["name"]]
    for parent, code, page in ((hk, "00005", "12:10"), (cn, "600519", "16:30")):
        frame = original(code)
        reading = member_read(
            visual_mod, state, args, parent["name"], [
                member(
                    code, market=parent["market"], data_date=TRADE_DAY,
                    strength=90, temperature="热", signals=["温转热"],
                    source=frame, detail_source=frame,
                ),
            ],
            archive=True, minute=34, class_version="v2", source=frame,
            tail_evidence=frame, page_timestamp=f"{TRADE_DAY}T{page}+08:00",
        )
        assert reading["complete"]
    cli.write(cli.evidence / ".hourly-visual.json", state | {"slot": args.slot})

    def verify_wave(cutoff, *, ready, pending):
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": [hk, cn]}},
        }
        wave = wave_readiness(
            DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff),
            [cli.day_dir / "pool"],
        )
        assert wave["ready_classes"] == ready
        assert wave["pending_drill_classes"] == pending

    before = f"{TRADE_DAY}T17:41+08:00"
    historical = export_at(visual_mod, args, before)
    assert historical["classes"][hk["name"]]["complete"]
    verify_wave(before, ready=[hk["name"], cn["name"]], pending=[])
    request = {
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00", "board_row": hk,
        "applicability": {
            "targets": {"HK": TRADE_DAY},
            "target_evidence": {"HK": hk_correction_calendar(TRADE_DAY, DAY)},
        },
    }
    applied = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "full-day.json", request),
    )
    assert applied["calendar_applied"] is True
    assert applied["action"] == "full_scan"
    cutoff = f"{TRADE_DAY}T17:43+08:00"
    current = export_at(visual_mod, args, cutoff)["classes"]
    assert current[hk["name"]]["status"] == "pending_rescan"
    assert current[hk["name"]]["drilldown_candidates"] == []
    assert current[cn["name"]] == historical["classes"][cn["name"]]
    assert export_at(visual_mod, args, before) == historical
    verify_wave(cutoff, ready=[cn["name"]], pending=[hk["name"]])
    frame = original("new-hk-scan")
    proof = membership(
        hk["name"], f"{TRADE_DAY}T17:44:00", [member(
            "00005", market="HK", data_date=TRADE_DAY, strength=90, temperature="热",
            signals=["温转热"], source=frame, detail_source=frame,
        )],
        class_version="v2", page_timestamp=f"{TRADE_DAY}T16:10+08:00",
        source=frame, tail_evidence=frame,
    )
    recollected = cli.call("members", cli.write(tmp_path / "new-hk-scan", proof))
    assert recollected["complete"], recollected
    cutoff = f"{TRADE_DAY}T17:45+08:00"
    assert export_at(visual_mod, args, cutoff)["classes"][hk["name"]]["complete"]
    verify_wave(cutoff, ready=[hk["name"], cn["name"]], pending=[])


def test_stricter_reuse_calendar_invalidates_an_early_series_leaf(visual_mod, tmp_path):
    from test_daily_tab_schedule import hk_correction_calendar
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness

    case = option_reuse_case(visual_mod, tmp_path, {"A": 83}, market="HK")
    name = case.parent["name"]
    revised = {
        "targets": {"HK": TRADE_DAY},
        "target_evidence": {"HK": hk_correction_calendar(TRADE_DAY, DAY)},
    }

    def verify(minute, *, ready):
        cutoff = f"{TRADE_DAY}T17:{minute}+08:00"
        document = export_at(visual_mod, case.args, cutoff)
        scan = document["classes"][name]
        assert scan["page_timestamp"] == f"{TRADE_DAY}T17:30:00+08:00"
        assert scan["complete"] is ready
        assert scan.get("pending_series", []) == ([] if ready else ["A"])
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": [case.parent]}},
        }
        wave = wave_readiness(
            DAY, (projection, {}, {"cutoff": cutoff}),
            visual_mod.instant(cutoff), [case.pool],
        )
        assert wave["ready_classes"] == ([name] if ready else [])
        assert wave["pending_drill_classes"] == ([] if ready else [name])
        return document

    before = verify(39, ready=True)
    [leaf] = before["series_observations"]
    assert leaf["page_timestamp"] == f"{TRADE_DAY}T12:10:00+08:00"
    for op in ("plan", "apply"):
        result = case.reuse(op, 40, applicability=revised)
        assert result["action"] == "partial_series"
        assert result["pending_series"] == ["A"]
    verify(41, ready=False)
    recovered = case.series_proof(
        "A", 42, case.original("new-series-leaf"), page="16:10",
    )
    path = case.cli.write(tmp_path / "new-leaf", recovered)
    assert case.cli.call("members", path)["complete"]
    final = verify(43, ready=True)
    assert final["series_observations"][-1]["page_timestamp"] == (
        f"{TRADE_DAY}T16:10:00+08:00"
    )


@pytest.mark.parametrize("explicit_unknown", [True, False])
def test_member_only_reuse_keeps_market_date_proof_state(
    visual_mod, tmp_path, explicit_unknown,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.market_calendars import builtin_applicability

    cli = offline_hourly_cli(tmp_path)
    original, _ = hk_frames(cli.evidence)
    parent = group(
        "跨市场组合", market=None, strength=17, temperature="凉", version="v2",
        data_date=TRADE_DAY,
    )
    builtin = builtin_applicability(DAY)
    calendar = {
        field: {"HK": builtin[field]["HK"]} for field in ("targets", "target_evidence")
    }
    if explicit_unknown:
        calendar["targets"]["DCE"] = None
        calendar["target_evidence"]["DCE"] = {"state": "unknown"}
        calendar["explicit_withdrawals"] = []
    state = {}
    args = replay_args(cli.evidence, "17")
    board_read(
        visual_mod, state, replay_args(cli.evidence, "16"),
        [parent | {"version": "v1"}], applicability=calendar, archive=True,
    )
    assert board_read(
        visual_mod, state, args, [parent], applicability=calendar, archive=True,
    )["candidates"] == [parent["name"]]
    frame = original("components")
    reading = member_read(
        visual_mod, state, args, parent["name"], [
            member(
                "I", market="DCE", instrument_type="future", strength=12,
                signals=["凉转寒"], data_date=TRADE_DAY, source=frame,
                detail_source=original("iron-detail"),
            ),
            member("00005", market="HK", data_date=TRADE_DAY, source=frame, signals=[]),
        ],
        archive=True, class_version="v2", source=frame, tail_evidence=frame,
    )
    assert reading["complete"]
    cli.write(args.state, state)
    expected_hits = [] if explicit_unknown else ["I"]
    expected_pending = ["I"] if explicit_unknown else []

    def check_export(minute):
        result = export_at(visual_mod, args, f"{TRADE_DAY}T17:{minute}+08:00")
        scan = result["classes"][parent["name"]]
        assert [row["instrument_id"] for row in scan["drilldown_candidates"]] == (
            expected_hits
        )
        assert [row["instrument_id"] for row in scan["missing_date_proof_members"]] == (
            expected_pending
        )

    check_export(41)
    request = {
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00", "board_row": parent,
    }
    change = {"market": "HK", "instrument_type": "ETF", "instrument_id": "00005"}
    corrected = request | {"manifest": {"member_changes": [change | {"strength": 49}]}}
    applied = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "member-change.json", corrected),
    )
    assert applied["action"] == "recompute_only"
    check_export(43)
    later = request | {"observed_at": f"{TRADE_DAY}T17:44+08:00"}
    plan = cli.call("reuse", "--op", "plan", cli.write(tmp_path / "plan.json", later))
    recomputed = plan["recomputed_result"]
    assert [row["instrument_id"] for row in recomputed["hits"]] == expected_hits
    assert [
        row["instrument_id"] for row in recomputed["missing_date_proof_members"]
    ] == expected_pending


def test_unrelated_calendar_supplement_keeps_independent_composite_detail(
    visual_mod, tmp_path,
):
    from test_t1_class_drilldown_gate import export_at, open_visual_class

    from trend_v3.market_calendars import builtin_applicability

    cli = offline_hourly_cli(tmp_path)
    original, _ = hk_frames(cli.evidence)
    parent = group(
        "商品期货", market=None, strength=17, temperature="凉", version="v2",
        data_date=TRADE_DAY,
    )
    state = {}
    args = open_visual_class(visual_mod, cli.evidence, state, parent)
    frame = original("commodity")
    iron = member(
        "I", market="DCE", instrument_type="future", strength=12, signals=["凉转寒"],
        data_date=TRADE_DAY, source=frame,
    )
    member_read(
        visual_mod, state, args, parent["name"],
        [
            iron | {"detail_source": original("iron-detail")},
            iron | {"instrument_id": "J"},
        ],
        archive=True, class_version="v2", source=frame, tail_evidence=frame,
    )
    cli.write(args.state, state)
    before = export_at(visual_mod, args, f"{TRADE_DAY}T17:41+08:00")
    assert [hit["instrument_id"] for hit in before["classes"][parent["name"]][
        "drilldown_candidates"
    ]] == ["I"]
    builtin = builtin_applicability(DAY)
    request = {
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00", "board_row": parent,
        "applicability": {
            field: {"HK": builtin[field]["HK"]}
            for field in ("targets", "target_evidence")
        },
    }
    applied = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "supplement.json", request),
    )
    after = export_at(visual_mod, args, f"{TRADE_DAY}T17:43+08:00")
    current = after["classes"][parent["name"]]
    assert [hit["instrument_id"] for hit in current["drilldown_candidates"]] == ["I"]
    assert [row["instrument_id"] for row in current["missing_date_proof_members"]] == [
        "J",
    ]
    assert [row["instrument_id"] for row in applied["recomputed_result"]["hits"]] == [
        "I",
    ]
    withdrawal = request | {
        "observed_at": f"{TRADE_DAY}T17:44+08:00",
        "applicability": {"targets": {"DCE": None}},
    }
    withdraw = cli.write(tmp_path / "withdraw.json", withdrawal)
    cli.call("reuse", "--op", "apply", withdraw)
    final = export_at(visual_mod, args, f"{TRADE_DAY}T17:45+08:00")
    assert final["classes"][parent["name"]]["drilldown_candidates"] == []


def test_reuse_supplement_preserves_other_verified_market_hits(visual_mod, tmp_path):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.market_calendars import builtin_applicability

    cli = offline_hourly_cli(tmp_path)
    _, args, state, parent, _, _ = capture_hk(
        visual_mod, cli.evidence, include_hit=True,
    )
    cli.write(args.state, state)
    builtin = builtin_applicability(DAY)
    request = {
        "observed_at": f"{TRADE_DAY}T17:42+08:00",
        "page_timestamp": f"{TRADE_DAY}T17:30+08:00",
        "board_row": parent,
        "applicability": {field: {"CN": builtin[field]["CN"]}
                          for field in ("targets", "target_evidence")},
    }
    result = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "calendar", request),
    )
    assert result["calendar_applied"] is True
    assert [hit["instrument_id"] for hit in result["recomputed_result"]["hits"]] == [
        "2001.HK",
    ]
    final = export_at(visual_mod, args, f"{TRADE_DAY}T17:43+08:00")
    coverage = final["classes"]["香港ETF"]["subpool_coverage"]
    assert [hit["instrument_id"] for hit in coverage["direct_hits"]] == ["2001.HK"]


@pytest.mark.parametrize("withdraw", [False, True])
def test_missing_board_original_keeps_calendar_revision_invalidated(
    visual_mod, tmp_path, withdraw,
):
    from test_daily_tab_schedule import (
        hk_correction_calendar,
        membership,
        record_fixture_originals,
    )
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.market_calendars import builtin_applicability

    cli = offline_hourly_cli(tmp_path)
    original, _ = hk_frames(cli.evidence)
    hk = group(
        "港股", market="HK", version="v2", strength=86, temperature="热",
        data_date=TRADE_DAY,
    )
    cn = group(
        "A股", market="CN", version="v2", strength=86, temperature="热",
        data_date=TRADE_DAY,
    )
    initial_targets = {
        "targets": {"HK": TRADE_DAY, "CN": TRADE_DAY},
        "target_evidence": {
            "HK": hk_correction_calendar(TRADE_DAY, DAY, half_day=True),
            "CN": builtin_applicability(DAY)["target_evidence"]["CN"],
        },
    }

    def submit(hour, rows, calendar):
        entry = offline_hourly_cli(tmp_path, slot=f"{TRADE_DAY}T{hour}:00+08:00")
        frame = original(f"calendar-board-{hour}")
        payload = board(
            f"{TRADE_DAY}T{hour}:01:00", f"{TRADE_DAY}T{hour}:00+08:00", rows,
        ) | {"source": frame, "tail_evidence": frame, "applicability": calendar}
        record_fixture_originals(entry.day_dir, payload)
        request = entry.write(tmp_path / "calendar-board.json", payload)
        response = entry.call("board", request)
        return entry, response

    submit(18, [row | {"version": "v1"} for row in (hk, cn)], initial_targets)
    entry, result = submit(19, [hk, cn], initial_targets)
    assert result["candidates"] == [hk["name"], cn["name"]]
    for parent, code, page_time in ((hk, "00005", "12:10"), (cn, "600519", "16:30")):
        frame = original(code)
        row = member(
            code, market=parent["market"], data_date=TRADE_DAY, strength=87,
            temperature="热", signals=["温转热"], source=frame, detail_source=frame,
        )
        proof = membership(
            parent["name"], f"{TRADE_DAY}T19:02:00", [row],
            page_timestamp=f"{TRADE_DAY}T{page_time}+08:00", class_version="v2",
            source=frame, tail_evidence=frame,
        )
        request = entry.write(tmp_path / "calendar-scan.json", proof)
        assert entry.call("members", request)["complete"]
    args = replay_args(cli.evidence, "21")
    old_cutoff, cutoff = (f"{TRADE_DAY}T{time}+08:00" for time in ("19:30", "21:05"))
    early = export_at(visual_mod, args, old_cutoff)
    assert early["classes"][hk["name"]]["complete"]
    revision = {"targets": {"HK": None}} if withdraw else {
        "targets": {"HK": TRADE_DAY},
        "target_evidence": {"HK": hk_correction_calendar(TRADE_DAY, DAY)},
    }
    submit(20, [hk, cn], revision)
    submit(21, [hk, cn], {
        field: {"CN": initial_targets[field]["CN"]}
        for field in ("targets", "target_evidence")
    })
    assert export_at(visual_mod, args, cutoff)["classes"][hk["name"]]["status"] == (
        "pending_rescan"
    )
    (entry.day_dir / "frames/calendar-board-20.png").unlink()
    result = export_at(visual_mod, args, cutoff)["classes"]
    assert result[hk["name"]]["status"] == "pending_rescan"
    assert result[hk["name"]]["drilldown_candidates"] == []
    assert result[cn["name"]] == early["classes"][cn["name"]]
    assert export_at(visual_mod, args, old_cutoff) == early
    submit(22, [hk, cn], initial_targets)
    restored = export_at(visual_mod, args, f"{TRADE_DAY}T22:05+08:00")["classes"]
    assert restored[hk["name"]]["complete"]


@pytest.mark.parametrize("supplement_cn", [False, True])
@pytest.mark.parametrize("withdraw_cn", [False, True])
def test_composite_export_applies_board_calendar_gap_without_reuse_updates(
    visual_mod, tmp_path, supplement_cn, withdraw_cn,
):
    from test_daily_tab_schedule import membership, record_fixture_originals
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_facts import hourly_member_location, verify_hourly_member_scope

    cli = offline_hourly_cli(tmp_path)
    original, _ = hk_frames(cli.evidence)
    parent = group(
        "跨市场组合", market=None, version="v2", strength=86, temperature="热",
        data_date=TRADE_DAY,
    )
    builtin = builtin_applicability(DAY)
    initial = {
        field: {market: builtin[field][market] for market in ("HK", "CN")}
        for field in ("targets", "target_evidence")
    }

    def submit(hour, row, calendar):
        entry = offline_hourly_cli(tmp_path, slot=f"{TRADE_DAY}T{hour}:00+08:00")
        source = original(f"composite-board-{hour}")
        at = f"{TRADE_DAY}T{hour}:01:00+08:00"
        proof = board(at[:19], at, [row]) | {
            "source": source, "tail_evidence": source, "applicability": calendar,
        }
        record_fixture_originals(entry.day_dir, proof)
        request = entry.write(tmp_path / "calendar-board.json", proof)
        result = entry.call("board", request)
        return entry, result

    supplement = {field: {"CN": initial[field]["CN"]} for field in initial}
    restore_hk = {field: {"HK": initial[field]["HK"]} for field in initial}
    if withdraw_cn:
        if supplement_cn:
            submit(16, parent | {"version": "v1"}, restore_hk)
            entry, observed = submit(17, parent, restore_hk)
            assert observed["candidates"] == [parent["name"]]
            frame = original("early-hk")
            proof = membership(
                parent["name"], f"{TRADE_DAY}T17:02:00", [member(
                    "00001", market="HK", data_date=TRADE_DAY, strength=87,
                    temperature="热", signals=["温转热"],
                    source=frame, detail_source=frame,
                )],
                class_version="v2", page_timestamp=f"{TRADE_DAY}T17:01:00+08:00",
                source=frame, tail_evidence=frame,
            )
            assert entry.call("members", entry.write(tmp_path / "early-hk", proof))[
                "complete"
            ]
        else:
            submit(17, parent | {"version": "v1"}, supplement)
        entry, observed = submit(18, parent, supplement)
        assert observed["candidates"] == [parent["name"]]
        frame = original("early-cn")
        early_cn = membership(
            parent["name"], f"{TRADE_DAY}T18:02:00", [member(
                "600519", market="CN", data_date=TRADE_DAY, strength=87,
                temperature="热", signals=["温转热"], source=frame, detail_source=frame,
            )],
            class_version="v2", page_timestamp=f"{TRADE_DAY}T18:01:00+08:00",
            source=frame, tail_evidence=frame,
        )
        assert entry.call("members", entry.write(tmp_path / "early-cn.json", early_cn))[
            "complete"
        ]
    else:
        submit(18, parent | {"version": "v1"}, initial)
    entry, observed = submit(19, parent, initial)
    assert observed["candidates"] == [parent["name"]]
    frame = original("composite-members")
    rows = [
        member(
            code, market=market, data_date=TRADE_DAY, strength=87, temperature="热",
            signals=["温转热"], source=frame, detail_source=original(code),
        )
        for market, code in (("HK", "00005"), ("CN", "600519"))
    ]
    new_cn = "600000" if withdraw_cn else "600519"
    current = [
        rows[0], rows[1] | {"withdrawn": True}, rows[1] | {"instrument_id": new_cn},
    ] if withdraw_cn else rows
    proof = membership(
        parent["name"], f"{TRADE_DAY}T19:02:00", current, class_version="v2",
        page_timestamp=f"{TRADE_DAY}T19:01:00+08:00", source=frame, tail_evidence=frame,
    )
    result = entry.call("members", entry.write(tmp_path / "composite.json", proof))
    assert result["complete"]
    args = replay_args(cli.evidence, "21")

    def hits(at):
        exported = export_at(visual_mod, args, f"{TRADE_DAY}T{at}+08:00")
        scan = exported["classes"][parent["name"]]
        return (
            {row["instrument_id"] for row in scan["drilldown_candidates"]},
            {row["instrument_id"] for row in scan["missing_date_proof_members"]},
        )

    def verify_wave(at, *, ready):
        cutoff = f"{TRADE_DAY}T{at}+08:00"
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": [parent]}},
        }
        wave = wave_readiness(
            DAY, (projection, {}, {"cutoff": cutoff}), visual_mod.instant(cutoff),
            [cli.day_dir / "pool"],
        )
        assert wave["ready_classes"] == ([parent["name"]] if ready else [])
        assert wave["pending_drill_classes"] == ([] if ready else [parent["name"]])

    assert hits("19:30") == ({"00005", new_cn}, set())
    submit(20, parent, {"targets": {"HK": None}})
    entry, _ = submit(21, parent, supplement if supplement_cn or withdraw_cn else {})
    (entry.day_dir / "frames/composite-board-20.png").unlink()
    pool = collection_recovery.load_daily_pool(entry.day_dir / "pool", DAY)
    assert not pool.get("_metadata_records", {}).get("calendar_updates")
    assert hits("21:05") == ({new_cn}, {"00005"})
    if withdraw_cn:
        cutoff = f"{TRADE_DAY}T21:05+08:00"
        exported = export_at(visual_mod, args, cutoff)
        fact = {
            "group": parent["name"], "direction": "long", "market": "CN",
            "instrument_type": "ETF", "identity": new_cn, "code": new_cn,
        }
        scans = exported["member_observations"]
        *_, old, latest = scans
        old_index, latest_index = len(scans) - 2, len(scans) - 1
        index, record = next(
            (index, row) for index, row in enumerate(latest["members"])
            if row["instrument_id"] == new_cn
        )
        location = hourly_member_location(
            f"$.member_observations[{latest_index}].members[{index}]",
        )
        verify_hourly_member_scope(
            exported, location, fact, record, visual_mod.instant(cutoff),
        )
        [old_cn] = old["members"]
        old_location = hourly_member_location(
            f"$.member_observations[{old_index}].members[0]",
        )
        with pytest.raises(ValueError, match="resolved class|superseded"):
            verify_hourly_member_scope(
                exported, old_location, fact | {"identity": "600519", "code": "600519"},
                old_cn, visual_mod.instant(cutoff),
            )
        request = entry.write(tmp_path / "after-gap-plan.json", {
            "observed_at": cutoff, "page_timestamp": f"{TRADE_DAY}T21:01:00+08:00",
            "board_row": parent,
        })
        planned = entry.call("reuse", "--op", "plan", request)
        planned_hits = planned["recomputed_result"]["hits"]
        assert [row["instrument_id"] for row in planned_hits] == [new_cn]
    assert hits("19:30") == ({"00005", new_cn}, set())
    entry, _ = submit(22, parent, restore_hk)
    assert hits("22:05") == ({"00005", new_cn}, set())
    if withdraw_cn and supplement_cn:
        verify_wave("22:05", ready=True)
        plan = entry.call(
            "reuse", "--op", "plan", entry.write(tmp_path / "restored-plan", {
                "observed_at": f"{TRADE_DAY}T22:05+08:00",
                "page_timestamp": f"{TRADE_DAY}T22:01:00+08:00", "board_row": parent,
            }),
        )
        assert {row["instrument_id"] for row in plan["recomputed_result"]["hits"]} == {
            "00005", new_cn,
        }

    version = "v2" if supplement_cn else "v3"
    scoped_parent = parent | {"version": version}
    entry, observed = submit(23, scoped_parent, supplement)
    assert observed["candidates"] == [parent["name"]]
    if withdraw_cn and supplement_cn:
        verify_wave("23:01:30", ready=False)
        cutoff = f"{TRADE_DAY}T23:01:30+08:00"
        exported = export_at(visual_mod, args, cutoff)
        active = exported["classes"][parent["name"]]
        assert all(row["instrument_id"] != "600519"
                   for row in active["drilldown_candidates"])
        with pytest.raises(ValueError, match="resolved class|superseded|inactive"):
            verify_hourly_member_scope(
                exported, old_location,
                fact | {"identity": "600519", "code": "600519"},
                old_cn, visual_mod.instant(cutoff),
            )
        plan = entry.call(
            "reuse", "--op", "plan", entry.write(tmp_path / "narrow-plan", {
                "observed_at": cutoff, "page_timestamp": f"{TRADE_DAY}T23:01:00+08:00",
                "board_row": scoped_parent,
            }),
        )
        assert "600519" not in plan["reused_members"]
        assert all(row["instrument_id"] != "600519"
                   for row in (plan["recomputed_result"] or {}).get("hits", ()))
    frame = original("cn-only-rescan")
    proof = membership(
        parent["name"], f"{TRADE_DAY}T23:02:00", [
            rows[1] | {
                "instrument_id": "601318", "source": frame, "detail_source": frame,
            },
        ],
        class_version=version, page_timestamp=f"{TRADE_DAY}T23:01:00+08:00",
        source=frame, tail_evidence=frame,
    )
    result = entry.call("members", entry.write(tmp_path / "cn-only.json", proof))
    assert result["complete"]
    cutoff = f"{TRADE_DAY}T23:05+08:00"
    assert hits("23:05") == ({"601318"}, set())
    if withdraw_cn and supplement_cn:
        verify_wave("23:05", ready=True)
    document = export_at(visual_mod, args, cutoff)
    [current] = document["board"]["rows"]
    assert current["member_targets"] == {"CN": TRADE_DAY}
    active = document["classes"][parent["name"]]
    assert active["complete"] and active["version"] == ["class", version]
    evidence_index = len(document["member_observations"]) - 1
    evidence = document["member_observations"][evidence_index]
    [record] = evidence["members"]
    locator = f"$.member_observations[{evidence_index}].members[0]"
    location = hourly_member_location(locator)
    fact = {
        "group": parent["name"], "direction": "long", "market": "CN",
        "instrument_type": "ETF", "identity": "601318", "code": "601318",
    }
    verify_hourly_member_scope(
        document, location, fact, record, visual_mod.instant(cutoff),
    )
    reuse = entry.call("reuse", "--op", "plan", entry.write(tmp_path / "scoped-reuse", {
        "observed_at": cutoff, "page_timestamp": proof["page_timestamp"],
        "board_row": scoped_parent,
    }))
    assert reuse["action"] == "reuse_complete"
    assert reuse["reused_members"] == ["601318"]


def test_missing_intermediate_board_original_does_not_restore_old_epoch(
    visual_mod, tmp_path,
):
    from test_daily_tab_schedule import membership, record_fixture_originals
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_facts import hourly_member_location, verify_hourly_member_scope

    cli = offline_hourly_cli(tmp_path)
    original, _ = hk_frames(cli.evidence)
    name = "港股"
    short = group(
        name, market="HK", version="v2", strength=14, temperature="凉",
        data_date=TRADE_DAY,
    )
    other = group(
        "A股", market="CN", version="v2", strength=86, temperature="热",
        data_date=TRADE_DAY,
    )

    def submit(hour, rows):
        entry = offline_hourly_cli(tmp_path, slot=f"{TRADE_DAY}T{hour}:00+08:00")
        frame = original(f"board-{hour}")
        payload = board(
            f"{TRADE_DAY}T{hour}:01:00", f"{TRADE_DAY}T{hour}:00+08:00", rows,
        ) | {
            "source": frame, "tail_evidence": frame, "applicability": {"builtin": True},
        }
        record_fixture_originals(entry.day_dir, payload)
        result = entry.call("board", entry.write(tmp_path / "board.json", payload))
        return entry, result

    submit(19, [row | {"version": "v1"} for row in (short, other)])
    entry, active = submit(20, [short, other])
    assert active["candidates"] == [name, other["name"]]
    roster = ((short, "00005", "凉转寒"), (other, "600519", "温转热"))
    for parent, code, signal in roster:
        frame = original(code)
        row = member(
            code, market=parent["market"], data_date=TRADE_DAY,
            strength=parent["strength"], temperature=parent["temperature"],
            signals=[signal], source=frame, detail_source=frame, section_group="成分",
        )
        payload = membership(
            parent["name"], f"{TRADE_DAY}T20:02:00", [row],
            page_timestamp=f"{TRADE_DAY}T20:00+08:00", class_version="v2",
            source=frame, tail_evidence=frame, subpool_directory=False,
            section_groups=[{"name": "成分", "count": 1}],
        )
        assert entry.call("members", entry.write(tmp_path / "member.json", payload))[
            "complete"
        ]
    args = replay_args(cli.evidence, "22")
    old_cutoff = f"{TRADE_DAY}T20:30+08:00"
    prior = export_at(visual_mod, args, old_cutoff)
    assert prior["classes"][name]["complete"]
    location = hourly_member_location("$.member_observations[0].members[0]")
    fact = {
        "group": name, "direction": "short", "market": "HK",
        "instrument_type": "ETF", "identity": "00005", "code": "00005",
    }
    record = prior["member_observations"][0]["members"][0]
    verify_hourly_member_scope(
        prior, location, fact, record, visual_mod.instant(old_cutoff),
    )
    submit(21, [short | {"version": "v3", "strength": 86, "temperature": "热"}, other])
    entry, _ = submit(22, [short, other])
    new_cutoff = f"{TRADE_DAY}T22:10+08:00"
    assert export_at(visual_mod, args, new_cutoff)["classes"][name]["status"] == (
        "pending_rescan"
    )
    (entry.day_dir / "frames/board-21.png").unlink()
    result = export_at(visual_mod, args, new_cutoff)
    assert result["classes"][name]["status"] == "pending_rescan"
    assert result["classes"][name]["drilldown_candidates"] == []
    assert result["classes"][other["name"]]["complete"]
    assert export_at(visual_mod, args, old_cutoff) == prior
    with pytest.raises(ValueError, match="class is inactive"):
        verify_hourly_member_scope(
            result, location, fact, record, visual_mod.instant(new_cutoff),
        )
    query = {
        "observed_at": new_cutoff, "page_timestamp": f"{TRADE_DAY}T22:00+08:00",
        "board_row": short,
    }
    assert entry.call("reuse", "--op", "plan", entry.write(tmp_path / "epoch", query))[
        "action"
    ] == "full_scan"


@pytest.mark.parametrize("initially_absent", [True, False])
def test_hourly_members_remain_pending_without_originals_and_accept_source_repair(
    visual_mod, tmp_path, initially_absent,
):
    from test_daily_tab_schedule import membership
    from test_t1_class_drilldown_gate import export_at, open_visual_class

    cli = offline_hourly_cli(tmp_path, launch="f" * 32)
    original, _ = hk_frames(cli.evidence)
    parent = group(
        "港股", market="HK", version="v2", strength=85, temperature="热",
        data_date=TRADE_DAY,
    )
    state = {}
    args = open_visual_class(visual_mod, cli.evidence, state, parent)
    state_path = cli.evidence / ".hourly-visual.json"
    cli.write(state_path, state | {"slot": args.slot})
    row = member(
        "00005", market="HK", data_date=None, strength=39, source="frames/member.png",
        section_group="成分",
    )
    proof = membership(
        parent["name"], f"{TRADE_DAY}T17:35:00", [row],
        class_version="v2", page_timestamp=f"{TRADE_DAY}T17:30+08:00",
        source="frames/screen.png", tail_evidence="frames/tail.png",
        subpool_directory=False, section_groups=[{"name": "成分", "count": 1}],
    )
    path = cli.write(tmp_path / "members.json", proof)
    query = {
        "observed_at": f"{TRADE_DAY}T17:37+08:00",
        "page_timestamp": proof["page_timestamp"], "board_row": parent,
    }
    if initially_absent:
        absent = cli.call("members", path)
        assert absent["complete"] is False
        current_state = json.loads(state_path.read_text())
        assert parent["name"] not in current_state.get("completed", {})
        assert cli.call(
            "reuse", "--op", "plan", cli.write(tmp_path / "absent.json", query),
        )["action"] == "full_scan"
    original("screen")
    original("tail")
    original("member")
    assert cli.call("members", path)["complete"] is True

    (cli.day_dir / row["source"]).unlink()
    query["observed_at"] = f"{TRADE_DAY}T17:42+08:00"
    applied = cli.call(
        "reuse", "--op", "apply", cli.write(tmp_path / "repair.json", query),
    )
    assert applied["pending_details"] == ["00005"]
    repair = {
        "group": parent["name"], "page": "class_components", "class_version": "v2",
        "observed_at": f"{TRADE_DAY}T17:43+08:00", "details_only": True,
        "members": [{
            "market": "HK", "instrument_type": "ETF", "instrument_id": "00005",
            "source": original("new-row"),
        }],
    }
    result = cli.call("members", cli.write(tmp_path / "source-only.json", repair))
    assert result["complete"] is True
    [restored] = result["members"]
    assert restored["data_date"] is None
    assert restored["date_verified_by"] == "page_close_floor"
    projected = export_at(visual_mod, args, f"{TRADE_DAY}T17:44+08:00")
    assert projected["classes"][parent["name"]]["complete"]


def test_new_daily_pool_checks_initially_absent_board_and_member_originals(
    visual_mod, tmp_path,
):
    from test_t1_class_drilldown_gate import export_at

    from trend_v3.paper_approval import wave_readiness

    path, args, _, parent, _, original = capture_hk(
        visual_mod, tmp_path, include_hit=True,
    )
    pool = collection_recovery.load_daily_pool(path, DAY)
    last = pool["board_observations"][-1]
    source = "frames/absent-board.png"
    board_row_path = "frames/absent-row.png"
    bad_board = last | {
        "source": source, "tail_evidence": source,
        "rows": [last["rows"][0] | {"source": board_row_path}],
        "observed_at": f"{TRADE_DAY}T17:40+08:00",
    }
    collection_recovery.write_pool_record(
        path, DAY, "board_observations", bad_board, launch=args.launch,
    )
    cutoff = f"{TRADE_DAY}T17:46+08:00"
    assert export_at(visual_mod, args, cutoff)["board"]["complete"] is False
    original("absent-board")
    assert export_at(visual_mod, args, cutoff)["board"]["complete"] is False
    original("absent-row")
    assert export_at(visual_mod, args, cutoff)["board"]["complete"] is True

    child = "香港港股宽基ETF"
    leaf = next(
        item for item in pool["subpool_observations"] if item["subpool"] == child
    )
    members = [leaf["members"][0] | {"source": "frames/absent-member.png"},
               *leaf["members"][1:]]
    collection_recovery.write_pool_record(path, DAY, "subpool_observations", leaf | {
        "observed_at": f"{TRADE_DAY}T17:41+08:00", "members": members,
    })
    result = export_at(visual_mod, args, cutoff)["classes"]["香港ETF"]
    assert result["complete"] is False and child in result["pending_subpools"]
    latest = collection_recovery.load_daily_pool(path, DAY)
    plan = collection_recovery.build_same_edition_reuse_plan(
        path.parent, parent, None, latest,
        calendar_context={"targets": {"HK": TRADE_DAY}},
    )
    assert ["HK", "ETF", "2001.HK", child] == list(
        plan["recomputed_result"]["pending_detail_keys"][0],
    )
    projection = {
        "board_version": last["page_timestamp"],
        "collection": {"parent_board": {"groups": [parent]}},
    }
    artifacts = (projection, {}, {"cutoff": cutoff})
    now = visual_mod.instant(cutoff)
    assert wave_readiness(DAY, artifacts, now, [path])["ready_classes"] == []
    original("absent-member")
    assert export_at(visual_mod, args, cutoff)["classes"]["香港ETF"]["complete"] is True
    assert wave_readiness(DAY, artifacts, now, [path])["ready_classes"] == ["香港ETF"]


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
    exported = export_at(visual_mod, args, f"{TRADE_DAY}T17:44+08:00")
    result = exported["classes"]["香港ETF"]
    hits = result["subpool_coverage"]["direct_hits"]
    assert [hit["instrument_id"] for hit in hits] == ["2001.HK"]
