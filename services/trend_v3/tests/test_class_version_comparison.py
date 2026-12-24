"""Exercise class version comparisons with synthetic offline observations."""

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_collection_recovery import DAY, NAME, NEW, STAMP, TRADE, private
from test_daily_class_json import class_snapshot, hourly_command, mark
from test_daily_tab_schedule import (
    board,
    capture_command,
    group,
    member,
    membership,
    run_hourly_fixture,
    same_day_revision_fixture,
    subpool_row,
)
from test_daily_tab_schedule import host as host
from test_daily_tab_schedule import replacement as replacement
from test_t1_class_drilldown_gate import board_read, member_read, replay_args
from test_t1_class_drilldown_gate import visual as visual

from trend_v3.collection_recovery import PageCheckpointStore
from trend_v3.daily_class_store import (
    read_capture_watermark,
    read_daily_json,
    upsert_class,
)
from trend_v3.paper_approval import wave_readiness


def parent(**fields):
    return group(
        NAME, market="HK", data_date=TRADE, strength=85, temperature="热",
    ) | fields


def submit_board(run, row, hour):
    payload = board(f"{TRADE}T{hour}:31", mark(f"{hour}:30"), [row])
    return run("board", payload, hour=hour, options=("--builtin-calendars",))


def wave(evidence, row, clock):
    cutoff = mark(clock)
    projection = {"collection": {"parent_board": {"groups": [row]}}}
    return wave_readiness(DAY, (projection, {}, {"cutoff": cutoff}),
                          datetime.fromisoformat(cutoff), [evidence])


def export_board(visual_module, live_pool, observed):
    return visual_module.export_visual_evidence(SimpleNamespace(
        day=DAY, launch=NEW, launched_at=mark("16:00"), cutoff=mark(observed),
        pool_input=live_pool, output=None, input=None,
    ))


def test_same_data_day_page_refresh_preserves_completion(
    tmp_path, visual,  # noqa: F811
):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    pool = evidence / DAY / "pool"
    row = parent()
    assert submit_board(run, row, "17")["candidates"] == [NAME]
    directory = run("members", membership(
        NAME, f"{TRADE}T17:32", [subpool_row("甲", 85, "温", kind="etf_group")],
        page_timestamp=STAMP,
    ))
    assert directory["pending_subpools"] == ["甲"]
    scan = run("members", membership(
        NAME, f"{TRADE}T17:33", [
            member("0001.HK", market="HK", data_date=TRADE, signals=["温转热"],
                   detail_source="frames/synthetic-hk-detail.png"),
        ], page_timestamp=STAMP, page="subpool_components",
        subpool="甲", subpool_identity=["HK", "etf_group", "甲"],
    ))
    assert scan["complete"]
    before = read_daily_json(reports, evidence, DAY)["classes"][NAME]
    assert before["status"] == "complete"
    assert wave(pool, row, "17:40")["openings_ready"]

    refreshed = submit_board(run, row, "18")
    assert refreshed["candidates"] == []
    assert refreshed["class_decisions"][0]["reason"] == "already_completed"
    exported = export_board(visual, pool, "18:40")
    assert exported["board"]["rows"][0]["direction_since"] == mark("17:31:00")
    assert exported["classes"][NAME]["complete"]
    coverage = exported["classes"][NAME]["subpool_coverage"]
    assert coverage["completed_subpools"] == ["甲"]
    assert [row["instrument_id"] for row in coverage["direct_hits"]] == ["0001.HK"]
    assert read_daily_json(reports, evidence, DAY)["classes"][NAME] == before
    assert wave(pool, row, "18:40")["openings_ready"]


def test_same_data_day_directory_continues_across_pages(
    tmp_path, visual,  # noqa: F811
):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    pool = evidence / DAY / "pool"
    row = parent()
    assert {"version", "version_key"}.isdisjoint(row)
    assert submit_board(run, row, "17")["candidates"] == [NAME]
    children = [subpool_row(name, 85, "温", kind="etf_group") for name in ("甲", "乙")]
    directory = membership(
        NAME, f"{TRADE}T17:32", children, page_timestamp=STAMP,
    )
    assert run("members", directory)["pending_subpools"] == ["甲", "乙"]

    def leaf(name, code, clock, page):
        return run("members", membership(
            NAME, f"{TRADE}T{clock}", [member(code, market="HK", data_date=TRADE)],
            page_timestamp=page, page="subpool_components",
            subpool=name, subpool_identity=["HK", "etf_group", name],
        ), hour=clock[:2])

    assert leaf("甲", "0001.HK", "17:33", STAMP)["pending_subpools"] == ["乙"]
    assert submit_board(run, row, "18")["candidates"] == [NAME]
    requested = {
        "rows": [row], "page_timestamp": mark("18:30"), "observed_at": mark("18:32"),
    }
    plans = {
        op: run("reuse", requested, hour="18", options=("--op", op))
        for op in ("plan", "apply")
    }
    for result in plans.values():
        assert result["classes"][NAME]["subpools"] == {"甲": "reuse", "乙": "collect"}
    assert plans["plan"]["applied"] == []
    # The live state already observed 甲 after the directory; applying the
    # plan must not replace newer progress with the older directory.
    assert plans["apply"]["applied"] == []

    partial = membership(
        NAME, f"{TRADE}T18:33", children[:1], complete=False,
        page_timestamp=mark("18:30"),
    )
    assert run("members", partial, hour="18")["pending_subpools"] == ["乙"]
    assert leaf("乙", "0002.HK", "18:34", mark("18:30"))["complete"]
    exported = export_board(visual, pool, "18:40")
    assert exported["classes"][NAME]["subpool_coverage"]["completed_subpools"] == [
        "甲", "乙",
    ]
    assert wave(pool, row, "18:40")["ready_classes"] == [NAME]


def test_same_data_day_reuse_applies_directory_after_tab_replacement(
    host, replacement,  # noqa: F811
):
    date = replacement.at.date().isoformat()
    row = group(NAME, market="HK", data_date=date, strength=85, temperature="热")
    first_page = f"{date}T16:11:00+08:00"
    calendar = {"applicability": {"builtin": True}}
    assert host.skill(
        "board", board(f"{date}T16:12", first_page, [row]) | calendar,
    )["candidates"] == [NAME]
    directory = [subpool_row(name, 85, "温", kind="etf_group") for name in ("甲", "乙")]
    assert host.skill("members", membership(
        NAME, f"{date}T16:13", directory, page_timestamp=first_page,
    ))["pending_subpools"] == ["甲", "乙"]

    def leaf(name, code, clock, page):
        return host.skill("members", membership(
            NAME, f"{date}T{clock}", [member(code, market="HK", data_date=date)],
            page="subpool_components", page_timestamp=page,
            subpool=name, subpool_identity=["HK", "etf_group", name],
        ))

    assert leaf("甲", "0001.HK", "16:14", first_page)["pending_subpools"] == ["乙"]

    def terminal_created_at(terminal):
        host.actions.created_ms = (
            replacement.launch["created_ms"]
            if terminal == replacement.launch["terminal"]
            else int(replacement.at.timestamp() * 1000)
        )

    host.actions.on_get = terminal_created_at
    host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    new_launch = json.loads(replacement.launch_path.read_bytes())["launch"]
    assert new_launch != replacement.launch["launch"]

    new_page = f"{date}T16:21:00+08:00"
    current = board(f"{date}T16:22", new_page, [row]) | calendar
    assert host.skill("board", current)["candidates"] == [NAME]
    result = host.skill("reuse", current | {"observed_at": f"{date}T16:23+08:00"},
                        extra=("--op", "apply"))
    assert result["classes"][NAME]["subpools"] == {"甲": "reuse", "乙": "collect"}
    assert result["applied"] == [NAME]

    final = leaf("乙", "0002.HK", "16:24", new_page)
    assert final["complete"] and final["pending_subpools"] == []


@pytest.mark.parametrize(
    ("first", "updated", "candidate"),
    [
        ({"row_date": "2026-12-13"}, {"row_date": TRADE}, True),
        ({"version": "v1"}, {"version": "v2"}, True),
        ({"version": "v1"}, {"version": "v2", "strength": 70}, False),
    ],
    ids=["data-day", "class-version-qualified", "class-version-disqualified"],
)
def test_new_data_day_or_explicit_version_reevaluates_completion(
    visual,  # noqa: F811
    tmp_path, first, updated, candidate,
):
    state = {}
    initial = parent(**first)
    args = replay_args(tmp_path, "17")
    assert board_read(visual, state, args, [initial])["candidates"] == [NAME]
    assert member_read(visual, state, args, NAME, [], **(
        {"class_version": first["version"]} if "version" in first else {}
    ))["raw_complete"]
    assert NAME in state["completed"]

    result = board_read(visual, state, replay_args(tmp_path, "18"), [parent(**updated)])
    assert (NAME in result["candidates"]) is candidate
    assert NAME not in state["completed"]


def test_same_data_day_drift_does_not_reopen_completed_class(
    tmp_path, visual,  # noqa: F811
):
    reports, run = hourly_command(tmp_path)
    pool = reports / "_evidence" / DAY / "pool"
    row = parent()
    assert submit_board(run, row, "17")["candidates"] == [NAME]
    assert run("members", membership(
        NAME, f"{TRADE}T17:32", [member("0001.HK", market="HK", data_date=TRADE)],
        page_timestamp=STAMP,
    ))["complete"]

    drift = parent(strength=86, temperature="温", signals=["平转温"])
    candidates = [submit_board(run, current, hour)["candidates"]
                  for hour, current in (("18", drift), ("19", row))]
    assert candidates == [[], []]
    for clock, current in (("18:40", drift), ("19:40", row)):
        exported = export_board(visual, pool, clock)
        assert exported["classes"][NAME]["complete"]
        assert exported["board"]["rows"][0]["strength"] == current["strength"]
        assert wave(pool, current, clock)["openings_ready"]


def test_same_data_day_drift_allows_rebind_cli(host):  # noqa: F811
    case = same_day_revision_fixture(host)
    case.current["board"]["rows"][0].update(strength=12, temperature="凉", signals=[])
    host.write_private(case.candidate / "visual-session.json", case.current)
    result = host.run_offline(case.command, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["visual_rebound_classes"] == ["BTC"]


@pytest.mark.parametrize("stop_first", [False, True], ids=["retry-budget", "hard-stop"])
def test_checkpoint_keeps_same_data_day_scope(tmp_path, stop_first):
    _, run = hourly_command(tmp_path)
    row = parent(row_date="2026-12-11")
    assert submit_board(run, row, "17")["candidates"] == [NAME]
    step = {"step_key": "scroll", "reason": "synthetic timeout"}

    def checkpoint(op, clock, **fields):
        return run("checkpoint", step | fields | {"observed_at": mark(clock)},
                   hour=clock[:2], options=("--op", op, "--scope-key", NAME))

    before = checkpoint("record", "17:32")
    assert len(before["retries"]) == 1 and not before["retry_cap_reached"]
    if stop_first:
        assert checkpoint("skip", "17:33", hard_stop=True)["hard_stop"]

    assert submit_board(run, row, "18")["candidates"] == [NAME]
    after = checkpoint("record", "18:32")
    assert after["hard_stop"] is stop_first
    assert after["retry_cap_reached"]
    assert len(after["retries"]) == (1 if stop_first else 2)

    assert submit_board(run, parent(), "19")["candidates"] == [NAME]
    new_scope = checkpoint("record", "19:32")
    assert not new_scope["hard_stop"] and not new_scope["retry_cap_reached"]
    assert len(new_scope["retries"]) == 1


def test_checkpoint_replay_keeps_exact_request_after_page_refresh(
    host,  # noqa: F811
    monkeypatch,
):
    row = parent()
    host.tick(f"{TRADE}T17:00")
    host.skill("board", board(f"{TRADE}T17:31", STAMP, [row]))
    host.tick(f"{TRADE}T18:00")
    host.skill("board", board(f"{TRADE}T18:31", mark("18:30"), [row]))
    command = capture_command(host.actions.events[-1][1])
    payload = {"reason": "synthetic timeout", "observed_at": mark("18:32"),
               "hard_stop": True}
    submitted = host.home / "checkpoint-reading.json"
    path = host.root / "reports/_evidence" / DAY / "checkpoints" / f"{NAME}.json"

    def skip(request):
        args = [
            *command, "--op", "skip", "--scope-key", NAME, "checkpoint",
            private(submitted, request),
        ]
        return run_hourly_fixture(host.home, args, mark("18:35"), host.run_offline)

    with monkeypatch.context() as crash:
        crash.setenv("TREND720_CRASH_AFTER_REPLACE", f"{DAY}.json")
        interrupted = skip(payload)
        assert interrupted.returncode == 87, interrupted.stderr
    assert not path.exists()
    assert skip(payload | {"reason": "different request"}).returncode == 1
    assert not path.exists()
    exact = skip(payload)
    assert exact.returncode == 0, exact.stderr
    assert json.loads(path.read_bytes())["hard_stop"]


@pytest.mark.parametrize(
    ("reading_date", "scan_page", "expected"),
    [(None, "17:30", True), (None, "17:20", False), (TRADE, "17:20", True)],
    ids=["missing-date-same-key", "missing-date-different-key", "own-date-same-day"],
)
def test_wave_version_comparison_uses_scan_own_data_day(
    tmp_path, reading_date, scan_page, expected,
):
    row = parent()
    scan = {
        "group": NAME, "version": ["page", mark(scan_page)],
        "observed_at": mark("17:32"), "complete": True,
    }
    if reading_date is not None:
        scan["row_date"] = reading_date
    pool = tmp_path / "visual-pool.json"
    private(pool, {
        "board_observations": [board(f"{TRADE}T17:31", STAMP, [row])],
        "member_observations": [scan],
    })
    assert wave(pool, row, "17:40")["openings_ready"] is expected


@pytest.mark.parametrize("kind", ["page", "class"])
def test_daily_class_page_only_change_keeps_business_snapshot(tmp_path, kind):
    def put(snapshot):
        return upsert_class(
            tmp_path, tmp_path / "_evidence", DAY, snapshot, pool_files=[],
        )

    original = class_snapshot(NAME)
    if kind == "page":
        original.update(version_key=["page", STAMP], source_version=STAMP)
    assert put(original)["outcome"] == "updated"
    later_page = mark("17:40")
    refreshed = original | {
        "board_page_timestamp": later_page, "observed_at": mark("17:41"),
    }
    if kind == "page":
        refreshed.update(version_key=["page", later_page], source_version=later_page)
    assert put(refreshed)["outcome"] == ("unchanged" if kind == "page" else "updated")
    assert put(refreshed | {"strength": 18, "observed_at": mark("17:42")})[
        "outcome"
    ] == "updated"


def capture_class_read(
    visual, args, state, action, payload, *, builtin_calendar=True,  # noqa: F811
):
    args = SimpleNamespace(**(vars(args) | {"action": action}))
    observed = visual.instant(payload["observed_at"])
    candidate = None
    if action == "board":
        payload = visual.with_builtin_applicability(
            payload, args.day, enabled=builtin_calendar,
        )
        result = visual.board_observation(state, args, payload, observed)
    else:
        candidate = state["active"]["candidates"][payload["group"]]
        result = visual.members_observation(state, args, payload, observed)
    ref = visual.archive_visual(
        args,
        payload,
        result,
        observed,
        candidate,
        visual.instant(mark("16:00", args.slot[:10])),
        state,
    )
    visual.sync_daily_json_from_hourly(args, payload, result, state, ref)
    return result


def release_class_args(tmp_path, hour, **fields):
    args = replay_args(tmp_path, hour, **fields)
    args.state = tmp_path / "reports/_evidence/.hourly-visual.json"
    return args


def release_board(clock, rows, *, page=None, date=TRADE):
    return board(f"{date}T{clock}", page or mark(clock, date), rows)


@pytest.mark.parametrize("previous", [None, "a" * 40], ids=["unversioned", "pinned"])
def test_release_switch_reopens_completed_class(
    visual, tmp_path, monkeypatch, previous  # noqa: F811
):
    current = previous
    monkeypatch.setattr(
        visual, "collector_release_identity", lambda: current, raising=False
    )
    args = release_class_args(tmp_path, "17")
    rows = [parent(version="same"), parent(name="港股", version="same")]
    names = [row["name"] for row in rows]
    state = {} if previous is None else {"completed_release": previous}

    def capture_board(args, clock, *, date=TRADE):
        return capture_class_read(
            visual, args, state, "board", release_board(clock, rows, date=date)
        )

    def capture_members(args, name, identifier, clock):
        payload = membership(
            name,
            f"{TRADE}T{clock}",
            [member(identifier, market="HK", data_date=TRADE, signals=["温转热"])],
            page_timestamp=state["active"]["page_timestamp"],
            class_version="same",
        )
        assert capture_class_read(visual, args, state, "members", payload)[
            "raw_complete"
        ]

    assert capture_board(args, "17:31")["candidates"] == names
    for name in names:
        capture_members(args, name, "0001.HK", "17:32")
    assert set(state["completed"]) == set(names)
    evidence = args.state.parent
    before = read_daily_json(evidence.parent, evidence, DAY)["classes"][NAME]
    assert before["status"] == "complete"

    current = "b" * 40
    next_args = release_class_args(tmp_path, "18")
    next_args.launch = "b" * 32
    switched = capture_board(next_args, "18:31")
    reasons = {row["name"]: row["reason"] for row in switched["class_decisions"]}
    assert switched["candidates"] == names, reasons
    assert not state["completed"]
    assert state["completed_release"] == current
    assert visual.instant(state["release_since"]) == visual.instant(mark("18:31"))
    for name in names:
        capture_members(next_args, name, "0002.HK", "18:32")
    after = read_daily_json(evidence.parent, evidence, DAY)["classes"][NAME]
    assert after["status"] == "complete"
    assert [
        item["instrument_id"] for item in after["assets"] + after["observations"]
    ] == [
        "0002.HK",
    ]

    same = release_class_args(tmp_path, "19")
    same.launch = "c" * 32
    continued = capture_board(same, "19:31")
    assert {item["reason"] for item in continued["class_decisions"]} == {
        "already_completed"
    }
    assert visual.instant(state["release_since"]) == visual.instant(mark("18:31"))
    next_day = release_class_args(tmp_path, "17", day="2026-12-16", observed_day=DAY)
    assert capture_board(next_day, "17:31", date=DAY)["candidates"] == names
    assert not state["completed"]
    assert visual.instant(state["release_since"]) == visual.instant(mark("18:31"))


def test_release_switch_flashing_board_revokes_completion_until_rescan(
    visual, tmp_path, monkeypatch,  # noqa: F811
):
    current = "a" * 40
    monkeypatch.setattr(visual, "collector_release_identity", lambda: current)
    state = {"completed_release": current}
    row = parent(version="same")
    args = release_class_args(tmp_path, "17")
    evidence = args.state.parent
    reports = evidence.parent

    def capture_board(args, clock, row):
        payload = release_board(clock, [row])
        del payload["applicability"]
        return capture_class_read(
            visual, args, state, "board", payload, builtin_calendar=False,
        )

    assert capture_board(args, "17:31", row)["candidates"] == [NAME]
    members = membership(
        NAME, f"{TRADE}T17:32",
        [member("0001.HK", market="HK", data_date=TRADE)],
        page_timestamp=state["active"]["page_timestamp"], class_version="same",
    )
    assert capture_class_read(visual, args, state, "members", members)["raw_complete"]
    before = read_daily_json(reports, evidence, DAY)["classes"][NAME]
    assert before["status"] == "complete"
    assert read_capture_watermark(reports, evidence, DAY)["completed_classes"] == [NAME]

    current = "b" * 40
    next_args = release_class_args(tmp_path, "18")
    next_args.launch = "b" * 32
    flashing = capture_board(next_args, "18:31", row | {"indicator": "flashing_yellow"})
    assert flashing["candidates"] == []
    assert [item["reason"] for item in flashing["class_decisions"]] == ["updating"]
    assert state["completed_release"] == current
    assert not state["completed"]
    snapshot = read_daily_json(reports, evidence, DAY)["classes"][NAME]
    assert snapshot["status"] == "pending_update"
    assert read_capture_watermark(reports, evidence, DAY)["completed_classes"] == []

    settled_args = release_class_args(tmp_path, "19")
    settled_args.launch = next_args.launch
    assert capture_board(settled_args, "19:31", row)["candidates"] == [NAME]


def test_release_switch_probe_requests_board_on_unchanged_page(
    visual, tmp_path, monkeypatch  # noqa: F811
):
    current = "a" * 40
    monkeypatch.setattr(
        visual, "collector_release_identity", lambda: current, raising=False
    )
    args = release_class_args(tmp_path, "17")
    state = {"completed_release": current}
    rows = [parent(strength=50, temperature="平")]
    assert (
        capture_class_read(visual, args, state, "board", release_board("17:31", rows))[
            "candidates"
        ]
        == []
    )
    args = release_class_args(tmp_path, "18")
    payload = release_board("18:01", rows, page=mark("17:31"))
    slot = visual.instant(args.slot)
    observed = visual.instant(payload["observed_at"])
    launched = visual.instant(mark("16:00"))
    control = visual.probe_observation(state, args, payload, slot, observed, launched)
    assert control["status"] == "unchanged" and not control["scan_required"]

    current = "b" * 40
    changed = visual.probe_observation(state, args, payload, slot, observed, launched)
    assert changed["scan_required"] and changed["reason"] == "release_changed", changed
    unverified = payload | {"group": "wrong"}
    assert (
        visual.probe_observation(state, args, unverified, slot, observed, launched)[
            "reason"
        ]
        == "unverified_scope"
    )


def test_release_switch_reuse_plan_collects_prior_release_work(
    visual, tmp_path, monkeypatch  # noqa: F811
):
    current = "a" * 40
    monkeypatch.setattr(
        visual, "collector_release_identity", lambda: current, raising=False
    )
    args = release_class_args(tmp_path, "17")
    rows = [parent(version="same"), parent(name="港股", version="same")]
    state = {"completed_release": current}
    page = mark("17:30")
    capture_class_read(
        visual, args, state, "board", release_board("17:31", rows, page=page)
    )

    def members(args, name, clock, rows, **fields):
        payload = membership(
            name,
            f"{TRADE}T{clock}",
            rows,
            page_timestamp=page,
            class_version="same",
            **fields,
        )
        return capture_class_read(visual, args, state, "members", payload)

    children = [subpool_row(name, 85, "温", kind="etf_group") for name in ("甲", "乙")]
    assert members(args, NAME, "17:32", children)["pending_subpools"] == ["甲", "乙"]
    assert members(
        args,
        NAME,
        "17:33",
        [member("0001.HK", market="HK", data_date=TRADE)],
        subpool="甲",
        subpool_identity=["HK", "etf_group", "甲"],
        page="subpool_components",
    )["pending_subpools"] == ["乙"]
    assert members(args, "港股", "17:34", [])["raw_complete"]

    def reuse(args, clock, op):
        request = SimpleNamespace(**vars(args), op=op)
        return visual.reuse_command(
            state,
            request,
            release_board(clock, rows, page=page),
            visual.instant(mark(clock)),
            visual.instant(mark(args.slot[11:16])),
        )

    new_tab = release_class_args(tmp_path, "18")
    new_tab.launch = "b" * 32
    assert reuse(new_tab, "18:01", "plan")["classes"] == {
        NAME: {"action": "collect", "subpools": {"甲": "reuse", "乙": "collect"}},
        "港股": {"action": "reuse", "subpools": {}},
    }
    current = "b" * 40
    collect = {
        NAME: {"action": "collect", "subpools": {"甲": "collect", "乙": "collect"}},
        "港股": {"action": "collect", "subpools": {}},
    }
    for op in ("plan", "apply"):
        result = reuse(new_tab, "18:02", op)
        assert result["classes"] == collect
        assert result["applied"] == []

    capture_class_read(
        visual, new_tab, state, "board", release_board("18:03", rows, page=page)
    )
    assert visual.instant(state["release_since"]) == visual.instant(mark("18:03"))
    state["release_since"] = "2026-12-14T10:03:00+00:00"
    for op in ("plan", "apply"):
        result = reuse(new_tab, "18:04", op)
        assert result["classes"] == collect
        assert result["applied"] == []
    assert not state["completed"]
    assert not visual.read_probe_scope(state, new_tab)["pending_subpools"]

    assert members(new_tab, "港股", "18:05", [])["raw_complete"]
    same_release = release_class_args(tmp_path, "19")
    same_release.launch = "c" * 32
    assert reuse(same_release, "19:01", "plan")["classes"]["港股"]["action"] == "reuse"


def test_collector_release_identity(visual, tmp_path, monkeypatch):  # noqa: F811
    release = "b" * 40
    relative = (
        Path("services/trend_v3/.agents/skills/trend-v3-daily-report")
        / "hourly_visual.py"
    )
    releases = tmp_path / ".config/trend-animals/skill-releases"
    for source, expected in (
        (releases / release / relative, release),
        (tmp_path / "worktrees" / release / relative, None),
        (releases / "invalid" / relative, None),
    ):
        source.parent.mkdir(parents=True, exist_ok=True)
        source.touch()
        monkeypatch.setattr(visual, "__file__", str(source))
        assert visual.collector_release_identity() == expected, source


def test_pinned_collector_preserves_non_crypto_btc_subpool_checkpoint(
    visual, tmp_path, monkeypatch  # noqa: F811
):
    release = "b" * 40
    monkeypatch.setattr(visual, "collector_release_identity", lambda: release)
    args = release_class_args(tmp_path, "17")
    state = {}
    page = mark("17:30")
    row = parent(name="BTC", market="HK", version="v2")
    capture_class_read(
        visual, args, state, "board", release_board("17:31", [row], page=page),
    )
    directory = membership(
        "BTC", f"{TRADE}T17:32", [subpool_row("甲", 85, "温", kind="etf_group")],
        page_timestamp=page, class_version="v2",
    )
    assert capture_class_read(visual, args, state, "members", directory)[
        "pending_subpools"
    ] == ["甲"]
    assert state["active"]["candidates"]["BTC"]["market"] == "HK"

    evidence = args.state.parent
    legacy = [["class", "v1"], TRADE, mark("16:01"), "short"]
    old = PageCheckpointStore(evidence, DAY, binding=[*legacy, "a" * 40])
    old.record_page("BTC/root", 0, [{"identity": "old"}], expected_total=2)
    ordinary = "BTC/甲"

    def checkpoint(op, key, reading=None):
        request = SimpleNamespace(
            **vars(args), action="checkpoint", op=op, scope_key=key,
        )
        result = visual.checkpoint_command(request, reading or {}, state)
        if op == "record":
            visual.sync_daily_json_from_hourly(request, reading, result, state)
            before = visual.read_json(args.state) if args.state.exists() else {}
            visual.persist_hourly_state(request, state, before)
        return result

    rows = [{"identity": "ordinary"}]
    first_page = checkpoint("record", ordinary, {
        "page_index": 0, "rows": rows, "expected_total": 2,
        "observed_at": mark("17:33"),
    })
    assert first_page["rows"] == rows and len(first_page["pages"]) == 1
    step = {"step_key": "scroll", "reason": "fixture timeout"}
    first = checkpoint("record", ordinary, step | {"observed_at": mark("17:34")})
    assert not first["retry_cap_reached"] and len(first["retries"]) == 1
    second = checkpoint("record", ordinary, step | {"observed_at": mark("17:35")})
    assert second["retry_cap_reached"], second

    status = checkpoint("status", ordinary)
    assert status["rows"] == rows and len(status["pages"]) == 1
    assert status["skipped"] and not status["hard_stop"] and len(status["retries"]) == 2
    saved = json.loads((evidence / DAY / "checkpoints/BTC%甲.json").read_bytes())
    assert len(saved["binding"]) == 4
    assert checkpoint("status", "BTC/root")["pages"] == []
    assert checkpoint("status", None)["scopes"] == [ordinary]
