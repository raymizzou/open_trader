"""Exercise the recovery interfaces with offline JSON and no screenshot files."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
from threading import Barrier

import pytest
from test_daily_tab_schedule import (
    SERVICE,
    board,
    group,
    member,
    membership,
    subpool_row,
)
from test_t1_class_drilldown_gate import board_read, member_read, replay_args
from test_t1_class_drilldown_gate import visual as visual

from trend_v3.collection_recovery import (
    PageCheckpointStore,
    build_same_edition_reuse_plan,
    daily_pool_dir,
    load_daily_pool,
    summarize_run_metrics,
    write_pool_record,
)

DAY = "2026-12-15"
TRADE = "2026-12-14"
OLD = "f" * 32
NEW = "a" * 32
SLOT = f"{TRADE}T17:00+08:00"
STAMP = f"{TRADE}T17:30+08:00"
NAME = "香港ETF"
COUNTS = {"反向ETF": 13, "宽基ETF": 7, "杠杆ETF": 17, "商品ETF": 16}


def mark(clock):
    return f"{TRADE}T{clock}+08:00"


def read_fixture(path):
    return {file.name: file.read_bytes() for file in path.glob("*.json")}


def record(clock, *, complete=True, **fields):
    timing = dict(observed_at=mark(clock), page_timestamp=STAMP)
    return timing | {"complete": complete} | fields


def private(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    return str(path)


def test_daily_pool_merges_concurrent_writes_by_timestamp(tmp_path):
    pool = daily_pool_dir(tmp_path, DAY)
    barrier = Barrier(2, timeout=5)

    def write(clock):
        barrier.wait()
        return write_pool_record(pool, DAY, "board_observations", record(clock))

    with ThreadPoolExecutor(max_workers=2) as executor:
        later, earlier = executor.map(write, ("17:38", "17:32"))
    assert later != earlier
    (pool / ".tmp-unpublished").write_text("{")
    assert load_daily_pool(pool, DAY)["board_observations"] == [
        record("17:32"), record("17:38"),
    ]
    assert pool.stat().st_mode & 0o777 == 0o700
    assert all(path.stat().st_mode & 0o777 == 0o600 for path in (later, earlier))
    assert list(tmp_path.rglob("*.lock")) == []
    for row in ("retained", "withdrawn"):
        write_pool_record(pool, DAY, "member_observations", record("17:39", row=row))
    records = load_daily_pool(pool, DAY)["member_observations"]
    assert [scan["row"] for scan in records] == ["retained", "withdrawn"]


@pytest.mark.parametrize("entry", ["syntax", "schema", "symlink", "directory"])
def test_daily_pool_never_falls_back_past_corruption(tmp_path, entry):
    pool = daily_pool_dir(tmp_path, DAY)
    pool.mkdir(mode=0o700, parents=True)
    legacy = pool.with_name(f"visual-evidence-pool-{OLD}.json")
    private(legacy, dict(schema_version=1, report_date=DAY, launch=OLD,
                         board_observations=[], member_observations=[]))
    path = pool / "bad.json"
    if entry == "symlink":
        path.symlink_to(legacy)
    elif entry == "directory":
        path.mkdir()
    elif entry == "syntax":
        path.write_text("{")
        path.chmod(0o600)
    else:
        private(path, {"schema_version": True, "report_date": DAY})
    untouched = legacy.read_bytes()
    with pytest.raises(ValueError):
        load_daily_pool(pool, DAY, legacy_launch=OLD)
    assert legacy.read_bytes() == untouched


def test_empty_daily_pool_uses_matching_legacy_without_writing(tmp_path):
    pool = daily_pool_dir(tmp_path, DAY)
    pool.mkdir(mode=0o700, parents=True)
    legacy = pool.with_name(f"visual-evidence-pool-{OLD}.json")
    stored = dict(schema_version=1, report_date=DAY, launch=OLD,
                  board_observations=[record("17:31")], member_observations=[])
    private(legacy, stored)
    before = legacy.read_bytes()
    assert load_daily_pool(pool, DAY, legacy_launch=OLD) == stored
    with pytest.raises(ValueError, match="identity"):
        load_daily_pool(legacy, DAY, legacy_launch=NEW)
    assert not list(pool.iterdir()) and legacy.read_bytes() == before


def item(name):
    return {"identity": name, "strength": 20}


def test_checkpoint_resumes_verified_overlap_and_unique_count(tmp_path):
    first, second, third = map(item, ("A", "B", "C"))
    store = PageCheckpointStore(tmp_path, DAY)
    saved = store.record_page("class-A", 0, [first, second], expected_total=3)
    assert saved["rows"] == [first, second]
    resumed = PageCheckpointStore(tmp_path, DAY)
    assert resumed.list_scopes() == ["class-A"]
    assert not resumed.finalize("class-A")["complete"]
    resumed.record_page("class-A", 1, [second, third], overlap_rows=[second])
    final = resumed.finalize("class-A")
    assert final["rows"] == [first, second, third]
    assert final["complete"] and not final["gaps"]
    path = tmp_path / DAY / "checkpoints/class-A.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert list(tmp_path.rglob("*.lock")) == []


@pytest.mark.parametrize(("rows", "overlap"), [
    ([], []), ([item("C")], []), ([item("A"), item("C")], [item("A")]),
    ([item("B"), item("A")], [item("B")]),
])
def test_bad_tail_leaves_a_gap_and_does_not_consume_page(tmp_path, rows, overlap):
    a, b, c = map(item, ("A", "B", "C"))
    store = PageCheckpointStore(tmp_path, DAY)
    store.record_page("A", 0, [a, b], expected_total=3)
    bad = store.record_page("A", 1, rows, overlap_rows=overlap)
    assert len(bad["pages"]) == 1 and bad["gaps"]
    assert not store.finalize("A")["complete"]
    store.record_page("A", 1, [b, c], overlap_rows=[b])
    final = store.finalize("A")
    assert final["complete"] and final["rows"] == [a, b, c]


def test_bounded_retry_skips_only_affected_scope(tmp_path):
    store = PageCheckpointStore(tmp_path, DAY)
    assert not store.record_retry("A", "scroll", "timeout")["retry_cap_reached"]
    assert store.record_retry("A", "scroll", "timeout")["retry_cap_reached"]
    restored = PageCheckpointStore(tmp_path, DAY).load("A")
    assert restored["skipped"] and not restored["complete"]
    assert restored["gaps"] == [{"reason": "retry_cap"}]
    assert not store.finalize("A")["complete"]
    store.record_page("B", 0, [item("B")])
    assert store.finalize("B")["complete"]
    assert store.load("A")["gaps"] == [{"reason": "retry_cap"}]


def hk_pool(module, evidence, *, completed=False):
    args = replay_args(evidence, "17")
    parent = group(NAME, market="HK", version="v2", strength=13, temperature="凉",
                   data_date=TRADE)
    state = {}
    board_read(module, state, replay_args(evidence, "16"), [parent | {"version": "v1"}],
               applicability={"builtin": True}, archive=True)
    ready = board_read(module, state, args, [parent],
                       applicability={"builtin": True}, archive=True)
    assert ready["candidates"] == [NAME]
    pending = deepcopy(state)
    directory = [
        subpool_row(name, 100 if index == 0 else 10, "热" if index == 0 else "凉",
                   kind="etf_group", inverse_proxy=index == 0)
        for index, name in enumerate(COUNTS)
    ]
    assert member_read(module, state, args, NAME, directory, archive=True,
                       class_version="v2")["pending_subpools"] == list(COUNTS)
    for minute, (name, count) in enumerate(COUNTS.items(), start=33):
        members = [
            member(f"{minute}{index:02}.HK", market="HK", data_date=None, strength=50)
            for index in range(count)
        ]
        result = member_read(
            module, state, args, NAME, members, minute=minute, archive=True,
            page="subpool_components", subpool=name, class_version="v2",
            subpool_identity=["HK", "etf_group", name],
        )
    assert result["complete"] is True
    return daily_pool_dir(evidence, DAY), state if completed else pending


@pytest.mark.parametrize("defect", [None, "missing", "partial", "changed_edition"])
def test_json_reuse_plans_only_affected_hk_subpool(
    visual, tmp_path, defect,  # noqa: F811
):
    path, _ = hk_pool(visual, tmp_path)
    pool = load_daily_pool(path, DAY)
    assert sum(len(scan["members"]) for scan in pool["subpool_observations"]) == 53
    assert set(tmp_path.iterdir()) == {tmp_path / DAY}
    assert set(path.parent.iterdir()) == {path}
    current = pool["board_observations"][-1] | {
        "observed_at": mark("17:40"),
        "classes": {NAME: {"version": ["class", "v2"], "row_date": TRADE,
                           "subpools": list(COUNTS)}},
    }
    if defect == "missing":
        pool["subpool_observations"].pop()
    if defect == "partial":
        pool["subpool_observations"][-1]["complete"] = False
    if defect == "changed_edition":
        current["page_timestamp"] = mark("17:31")
    plans = build_same_edition_reuse_plan(pool, current, report_date=DAY)
    assert plans["duplicate_reads_count"] == 0
    affected = (set(COUNTS) if defect == "changed_edition" else
                {"商品ETF"} if defect else set())
    decision = plans["classes"][NAME]
    assert decision["action"] == ("collect" if affected else "reuse")
    assert set(child for child, action in decision["subpools"].items()
               if action == "collect") == affected


def hourly_cli(tmp_path, *, slot=SLOT):
    home = tmp_path.resolve()
    evidence = home / ".local/share/trend-animals/reports/_evidence"
    state = evidence / ".hourly-visual.json"
    private(home / ".config/trend-animals/daily-state" / f"{DAY}.launch.json", {
        "home": str(home), "root": str(evidence.parents[1]), "launch": NEW, "day": DAY,
        "name": f"trend507-{DAY}", "terminal": "t1", "argv": ["codex"],
        "tab": "tab", "space": "space",
        "created_ms": int(datetime.fromisoformat(mark("17:39")).timestamp() * 1000),
    })
    command = [
        sys.executable,
        str(SERVICE / ".agents/skills/trend-v3-daily-report/hourly_visual.py"),
        "--state", str(state), "--slot", slot, "--day", DAY, "--launch", NEW,
    ]

    def run(action, payload=None, *, options=()):
        args = [*command, *options, action]
        if payload is not None:
            args.append(private(tmp_path / "submission.json", payload))
        result = subprocess.run(args, capture_output=True, text=True, timeout=10,
                                env=os.environ | {"HOME": str(home)})
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    return evidence, state, run


@pytest.fixture
def progress_cli(visual, tmp_path, monkeypatch, capsys):  # noqa: F811
    evidence, state, _ = hourly_cli(tmp_path)
    home = tmp_path.resolve()
    private(home / ".config/trend-animals/daily-state/scheduled-slot.json", {
        "day": DAY, "slot": SLOT, "launch": NEW, "mode": "normal",
    })
    monkeypatch.setenv("HOME", str(home))
    observed = datetime.fromisoformat(mark("17:45"))
    monkeypatch.setattr(visual, "current_time", lambda: observed)
    command = [
        "hourly_visual.py", "--state", str(state), "--slot", SLOT,
        "--day", DAY, "--launch", NEW,
    ]

    def run(action, *options, payload=None):
        args = [*command, action, *options]
        if payload is not None:
            args.append(private(tmp_path / "submission.json", payload))
        monkeypatch.setattr(sys, "argv", args)
        result = visual.main()
        reply = capsys.readouterr()
        assert result == 0, reply.err
        return json.loads(reply.out)

    return evidence, state, run


def test_progress_failure_independent_of_symptom(progress_cli):
    _, state, run = progress_cli
    for step in ("open", "refresh", "board", "members", "holdings"):
        for outcome, reason in (
            ("failed", "unfamiliar adapter response"),
            ("unavailable", "reader lost its connection"),
            ("stalled", "nothing new arrived"),
        ):
            result = run(
                "collection-check", "--op", step, "--outcome", outcome,
                "--diagnostic", reason,
            )
            assert result == {"step": step, "decision": "diagnose"}
    assert not state.exists()

    # Only the existing validator can establish a business conclusion.
    verified = run("board", payload=board(f"{TRADE}T17:42", STAMP, [
        group(NAME, market="HK", strength=50, temperature="凉", data_date=TRADE),
    ]) | {"applicability": {"builtin": True}})
    assert verified["candidates"] == []


def test_progress_recovery_before_skip_preserves_limits(progress_cli):
    _, state, run = progress_cli

    def checkpoint(scope, **payload):
        return run(
            "checkpoint", "--op", "record", "--scope-key", scope,
            payload={"observed_at": mark("17:42"), **payload},
        )

    def decide(scope):
        return run(
            "collection-check", "--op", "page", "--scope-key", scope,
            "--outcome", "stalled",
        )["decision"]

    a, b, c = map(item, "ABC")
    checkpoint("A", page_index=0, rows=[a, b], expected_total=3)
    first = checkpoint("A", step_key="scroll", reason="no new row", duration_seconds=3)
    assert not first["skipped"]
    assert decide("A") == "diagnose"
    done = checkpoint("A", page_index=1, rows=[b, c], overlap_rows=[b], finalize=True)
    assert done["complete"] and done["rows"] == [a, b, c]
    assert len(done["retries"]) == 1

    for duration, attempts, scope in ((12, 1, "B"), (3, 2, "C")):
        for _ in range(attempts):
            capped = checkpoint(scope, step_key="scroll", reason="stalled",
                                duration_seconds=duration)
        assert capped["skipped"] and len(capped["retries"]) == attempts
        assert decide(scope) == "pending"
        assert run("checkpoint", "--op", "status", "--scope-key", scope) == {
            key: value for key, value in capped.items() if key != "retry_cap_reached"
        }

    assert checkpoint("D", page_index=0, rows=[c], finalize=True)["complete"]
    paused = json.loads(state.read_bytes()) | {"login_blocked": True}
    private(state, paused)
    assert decide("A") == "stop"
    assert json.loads(state.read_bytes()) == paused


@pytest.mark.parametrize("direction_changed", [False, True])
def test_replacement_board_reuses_completed_hk_subpools(
    visual, tmp_path, direction_changed,  # noqa: F811
):
    evidence, state_path, run = hourly_cli(tmp_path, slot=mark("18:00"))
    path, completed = hk_pool(visual, evidence, completed=True)
    assert completed["active"]["launch"] == OLD
    assert completed["completed"][NAME] == ["class", "v2"]
    private(state_path, completed | {"slot": SLOT})
    strength, temperature = (85, "热") if direction_changed else (13, "凉")
    parent = group(NAME, market="HK", version="v2", strength=strength,
                   temperature=temperature, data_date=TRADE)
    payload = board(f"{TRADE}T18:01", STAMP, [parent]) | {
        "applicability": {"builtin": True},
    }
    run("board", payload)
    before = read_fixture(path)
    result = run("reuse", payload, options=("--op", "apply"))
    current = json.loads(state_path.read_bytes())
    assert result["duplicate_reads_count"] == 0 and read_fixture(path) == before
    if direction_changed:
        assert result["classes"][NAME]["action"] == "collect"
        assert NAME not in current["completed"]
        return
    assert result["classes"][NAME] == {
        "action": "reuse", "subpools": dict.fromkeys(COUNTS, "reuse"),
    }
    assert current["completed"][NAME] == ["class", "v2"]
    completed_at = completed["completed_manifest_at"][NAME]
    assert current["completed_manifest_at"][NAME] == completed_at
    leaves = load_daily_pool(path, DAY)["subpool_observations"]
    assert sum(len(leaf["members"]) for leaf in leaves) == 53


def test_replacement_recollects_only_missing_hk_subpool(visual, tmp_path):  # noqa: F811
    evidence, state_path, run = hourly_cli(tmp_path, slot=mark("18:00"))
    path, completed = hk_pool(visual, evidence, completed=True)
    private(state_path, completed | {"slot": SLOT})
    missing = "商品ETF"
    for leaf in path.glob("subpool_observations-*.json"):
        if json.loads(leaf.read_bytes())["record"]["subpool"] == missing:
            leaf.unlink()
            break
    assert len(list(path.glob("subpool_observations-*.json"))) == 3
    parent = group(NAME, market="HK", version="v2", strength=13, temperature="凉",
                   data_date=TRADE)
    payload = board(f"{TRADE}T18:01", STAMP, [parent]) | {
        "applicability": {"builtin": True},
    }
    run("board", payload)
    result = run("reuse", payload, options=("--op", "apply"))
    assert result["classes"][NAME]["subpools"] == dict.fromkeys(COUNTS, "reuse") | {
        missing: "collect",
    }
    assert result["applied"] == [NAME] and result["duplicate_reads_count"] == 0
    members = [member(f"36{i:02}.HK", market="HK", data_date=None, strength=50)
               for i in range(COUNTS[missing])]
    before = read_fixture(path)
    result = run("members", membership(
        NAME, f"{TRADE}T18:02", members, page="subpool_components",
        page_timestamp=STAMP, class_version="v2", subpool=missing,
        subpool_identity=["HK", "etf_group", missing],
    ))
    assert result["complete"]
    assert json.loads(state_path.read_bytes())["completed"][NAME] == ["class", "v2"]
    after = read_fixture(path)
    assert before.items() <= after.items() and len(after) == len(before) + 1


@pytest.mark.parametrize("withdrawal", [False, True])
def test_reuse_apply_adopts_hk_evidence_without_rewriting_pool(
    visual, tmp_path, withdrawal,  # noqa: F811
):
    evidence, state_path, run = hourly_cli(tmp_path)
    path, state = hk_pool(visual, evidence)
    assert state["active"]["launch"] == OLD
    state["active"].update(launch=NEW, observed_at=mark("17:40"))
    private(state_path, state | {"slot": SLOT})
    if withdrawal:
        leaf = load_daily_pool(path, DAY)["subpool_observations"][-1]
        write_pool_record(path, DAY, "subpool_observations", leaf | record(
            "17:41", complete=False, members=[leaf["members"][0] | {"withdrawn": True}],
        ))
    retained = read_fixture(path)
    payload = {"page_timestamp": STAMP, "observed_at": mark("17:42")}
    before = state_path.read_bytes()
    plan = run("reuse", payload, options=("--op", "plan"))
    assert plan["classes"][NAME]["action"] == ("collect" if withdrawal else "reuse")
    assert state_path.read_bytes() == before
    for _ in range(2):
        run("reuse", payload, options=("--op", "apply"))
        saved = json.loads(state_path.read_bytes())
        if withdrawal:
            candidate = saved["active"]["candidates"][NAME]
            assert candidate["subpools"]["completed"] == list(COUNTS)[:-1]
            assert NAME not in saved["completed"]
        else:
            assert saved["completed"][NAME] == ["class", "v2"]
    assert read_fixture(path) == retained
    assert set(path.parent.iterdir()) == {path}


def test_login_security_precedes_checkpoint_and_reuse_checks(tmp_path):
    evidence, state_path, run = hourly_cli(tmp_path)
    result = run("checkpoint", {
        "blocker": "login_security", "source": "missing/prompt", "hard_stop": True,
        "observed_at": mark("17:40"),
    }, options=("--op", "record"))
    assert result["status"] == "login_security"
    paused = json.loads(state_path.read_bytes())
    assert paused["blocked_at"] == mark("17:40:00")
    assert run("status") == {"status": "login_security", "hard_stop": True}
    record_attempt = run("checkpoint", {
        "page_index": 0, "rows": [item("B")], "observed_at": mark("17:41"),
    }, options=("--op", "record", "--scope-key", "B"))
    assert record_attempt["status"] == "login_security"
    plan = run("reuse", {"page_timestamp": STAMP, "observed_at": mark("17:41")},
               options=("--op", "plan"))
    assert plan["status"] == "login_security" and plan["hard_stop"]
    assert not daily_pool_dir(evidence, DAY).exists()
    assert not (evidence / DAY / "checkpoints").exists()


def test_checkpoint_cli_retries_and_resumes_other_scopes(tmp_path):
    _, _, run = hourly_cli(tmp_path)
    scope = ("--scope-key", "A")
    retry = dict(step_key="scroll", reason="timeout", observed_at=mark("17:41"))
    assert not run("checkpoint", retry, options=("--op", "record", *scope))["skipped"]
    assert run("checkpoint", retry, options=("--op", "record", *scope))["skipped"]
    assert run("checkpoint", options=("--op", "status", *scope))["gaps"] == [
        {"reason": "retry_cap"},
    ]
    result = run("checkpoint", {
        "page_index": 0, "rows": [item("B")], "observed_at": mark("17:42"),
        "finalize": True, "expected_total": 1,
    }, options=("--op", "record", "--scope-key", "B"))
    assert result["complete"] and result["rows"] == [item("B")]


def test_undercounted_final_page_can_be_replaced(tmp_path):
    _, _, run = hourly_cli(tmp_path)
    opts = ("--op", "record", "--scope-key", "A")
    a, b, c, d = map(item, "ABCD")
    first = dict(page_index=0, rows=[a, b], expected_total=4, observed_at=mark("17:40"))
    run("checkpoint", first, options=opts)
    final = dict(page_index=1, rows=[b, d], overlap_rows=[b], finalize=True,
                 observed_at=mark("17:41"))
    failed = run("checkpoint", final, options=opts)
    assert not failed["complete"] and len(failed["pages"]) == 1
    assert {"page_index": 1, "reason": "incomplete_count"} in failed["gaps"]
    corrected = run("checkpoint", final | {"rows": [b, c, d]}, options=opts)
    assert corrected["complete"] and corrected["rows"] == [a, b, c, d]
    assert not corrected["gaps"]


def test_checkpoint_replay_rejects_conflicting_total(tmp_path):
    _, _, run = hourly_cli(tmp_path)
    opts = ("--op", "record", "--scope-key", "A")
    page = dict(page_index=0, rows=[item("A")], expected_total=1,
                observed_at=mark("17:40"))
    run("checkpoint", page, options=opts)
    replay = page | {"finalize": True}
    result = run("checkpoint", replay | {"expected_total": 2}, options=opts)
    assert not result["complete"] and result["expected_total"] == 1
    assert result["gaps"] == [{"page_index": 0, "reason": "unreconciled_count"}]
    assert run("checkpoint", replay, options=opts)["complete"]


@pytest.mark.parametrize("entry", ["symlink", "syntax"])
def test_checkpoint_rejects_symlink_or_invalid_json(tmp_path, entry):
    store = PageCheckpointStore(tmp_path, DAY)
    store.record_page("A", 0, [item("A")])
    path = tmp_path / DAY / "checkpoints/B.json"
    if entry == "symlink":
        path.symlink_to(path.with_name("A.json"))
    else:
        path.write_text("{")
        path.chmod(0o600)
    error = "symlink" if entry == "symlink" else "Expecting"
    with pytest.raises(ValueError, match=error):
        store.load("B")


@pytest.mark.parametrize("entry", ["symlink", "syntax"])
def test_wave_selects_daily_pool_and_rejects_invalid_entry(tmp_path, entry):
    from trend_v3.paper_approval import wave_pool_paths, wave_readiness

    path = daily_pool_dir(tmp_path, DAY)
    legacy = path.with_name(f"visual-evidence-pool-{OLD}.json")
    private(legacy, {"board_observations": [], "member_observations": []})
    assert wave_pool_paths(tmp_path, DAY, OLD) == [legacy]
    write_pool_record(path, DAY, "board_observations", record("17:31", rows=[]))
    paths = wave_pool_paths(tmp_path, DAY, NEW)
    assert paths == [path]
    malformed = path / "bad.json"
    if entry == "symlink":
        malformed.symlink_to(legacy)
    else:
        malformed.write_text("{")
        malformed.chmod(0o600)
    error = "symlink" if entry == "symlink" else "Expecting"
    with pytest.raises(ValueError, match=error):
        wave_readiness(DAY, ({}, {}, {"cutoff": mark("17:45")}),
                       datetime.fromisoformat(mark("17:45")), paths)


@pytest.mark.parametrize("defect", ["missing", "incomplete", "withdrawn"])
def test_reuse_requires_latest_qualified_option_series(defect):
    key = ["class", "v2"]
    wrapper = member("A", market="CN", instrument_type="option_series", data_date=TRADE,
                     signals=["温转热"], temperature="热")
    current = record("17:40", rows=[dict(name="指数", version="v2", row_date=TRADE)])
    manifest = record("17:32", group="指数", version=key, row_date=TRADE,
                      members=[wrapper], breadcrumb="指数 / 成分")
    leaf = record("17:33", group="指数", version=key, row_date=TRADE, series="A",
                  series_identity=["CN", "option_series", "A"],
                  manifest_observed_at=manifest["observed_at"],
                  manifest_page_timestamp=STAMP)
    pool = dict(board_observations=[record("17:31")], member_observations=[manifest],
                series_observations=[leaf])
    plan = build_same_edition_reuse_plan(pool, current)
    assert plan["classes"]["指数"]["action"] == "reuse"
    pool["series_observations"] = [] if defect == "missing" else [leaf, leaf | record(
        "17:34", complete=defect != "incomplete", withdrawn=defect == "withdrawn",
    )]
    plan = build_same_edition_reuse_plan(pool, current)
    assert plan["classes"]["指数"]["action"] == "collect"


def test_metrics_distinguish_scans_reuse_and_interrupted_resume(tmp_path):
    store = PageCheckpointStore(tmp_path, DAY)
    store.record_page("A", 0, [item("A")], duration_seconds=4)
    first = store.finalize("A")
    initial = summarize_run_metrics(checkpoints=[first], captures_count=1,
                                    started_at=mark("17:30"), finished_at=mark("17:31"))
    assert initial["total_duration_seconds"] == 60
    assert initial["captures_count"] == 1 and initial["max_no_progress_seconds"] == 4
    reuse = summarize_run_metrics(reuse_plan={"classes": {
        "A": {"action": "reuse", "subpools": {}},
        "B": {"action": "collect", "subpools": {"x": "reuse", "y": "collect"}},
    }})
    assert (reuse["reused_count"], reuse["collected_count"]) == (2, 1)
    assert reuse["captures_count"] == reuse["duplicate_reads_count"] == 0
    store.record_retry("B", "scroll", "timeout", duration_seconds=9)
    store.skip_scope("B", "expired")
    resumed = PageCheckpointStore(tmp_path, DAY)
    summary = summarize_run_metrics(checkpoints=[resumed.load("A"), resumed.load("B")])
    assert summary["gap_count"] == summary["retry_count"] == 1
    assert summary["skipped_count"] == 1
    assert summary["max_no_progress_seconds"] == 9
