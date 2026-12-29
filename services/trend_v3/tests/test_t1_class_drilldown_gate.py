import json
import socket
import subprocess
from copy import deepcopy
from hashlib import sha256
from importlib import import_module
from types import SimpleNamespace

import pytest
from test_daily_tab_schedule import (
    SERVICE,
    board,
    frame_record,
    group,
    member,
    membership,
    read_pool_fixture,
    visual_export_command,
    write_pool_fixture,
)
from test_daily_tab_schedule import host as host

from trend_v3.candidate_channel import classify_candidate_channel
from trend_v3.market_calendars import builtin_applicability
from trend_v3.paper_approval import wave_allows_class, wave_allows_line, wave_readiness
from trend_v3.paper_evidence import parent_class_entry_gap
from trend_v3.paper_facts import hourly_member_location, verify_hourly_member_scope
from trend_v3.paper_visual_revision import counted_scan, verified_visual_classes


@pytest.fixture
def visual(monkeypatch):
    skill = SERVICE / ".agents/skills/trend-v3-daily-report"
    monkeypatch.syspath_prepend(str(skill))
    return import_module("hourly_visual")


@pytest.fixture
def broker_calls(monkeypatch):
    calls = []

    def external_call(*args, **kwargs):
        calls.append((args, kwargs))
        pytest.fail("Visual verification attempted an external call")

    monkeypatch.setattr(socket.socket, "connect", external_call)
    monkeypatch.setattr(socket.socket, "connect_ex", external_call)
    monkeypatch.setattr(subprocess, "Popen", external_call)
    return calls


def replay_args(tmp_path, hour, *, observed_day="2026-12-14", day="2026-12-15"):
    return SimpleNamespace(
        day=day, launch="f" * 32,
        slot=f"{observed_day}T{hour}:00+08:00", state=tmp_path / "visual.json",
    )


def archive_read(
    visual, state, args, action, payload, result, observed, candidate=None,
):
    launch = visual.instant(f"{args.slot[:10]}T16:00+08:00")
    visual.archive_visual(
        SimpleNamespace(**vars(args), action=action),
        payload, result, observed, candidate, launch, state,
    )


def board_read(
    visual, state, args, rows, *, applicability=None, archive=False, complete=True,
):
    slot = args.slot[:13]
    payload = board(
        f"{slot}:31:00", f"{slot}:30+08:00", rows, complete=complete,
    )
    if applicability is False:
        payload.pop("applicability")
    elif applicability is not None:
        payload["applicability"] = applicability
    payload = visual.with_builtin_applicability(payload, args.day, enabled=False)
    observed = visual.instant(payload["observed_at"])
    result = visual.board_observation(state, args, payload, observed)
    if archive:
        archive_read(visual, state, args, "board", payload, result, observed)
    return result


def member_read(visual, state, args, name, rows, *, minute=32, archive=False, **proof):
    slot = args.slot[:13]
    payload = membership(
        name, f"{slot}:{minute}:00", rows,
        **({"page_timestamp": f"{slot}:30+08:00"} | proof),
    )
    observed = visual.instant(payload["observed_at"])
    candidate = state["active"]["candidates"].get(name)
    result = visual.members_observation(state, args, payload, observed)
    if archive:
        archive_read(
            visual, state, args, "members", payload, result, observed, candidate,
        )
    return result


@pytest.mark.parametrize(("case", "expected"), [
    ("both-below", True),
    ("full-with-index", True),
    ("full-legacy", True),
    ("short-group-full-above", True),
    ("unreported-group", False),
    ("full-unreported-group", False),
    ("missing-section-groups", False),
    ("empty-group", False),
    ("wrong-count", False),
    ("no-index", False),
    ("stop-at-80", False),
    ("stop-at-81", False),
    ("strength-increases", False),
    ("missing-strength", False),
    ("full-without-tail", False),
    ("short-direction", False),
    ("option-series", False),
])
def test_direct_section_threshold_completion(visual, case, expected):
    basis, name = "2026-12-14", "Synthetic class"
    a = (91, 82, 79)
    hk = (85, 77)
    a_count, hk_count = 136, 14
    tail = case in {
        "full-with-index", "full-legacy", "full-unreported-group",
        "missing-section-groups",
    }
    if case in {
        "full-with-index", "full-legacy", "full-without-tail", "missing-section-groups",
    }:
        a_count, hk_count = len(a), len(hk)
    elif case == "short-group-full-above":
        hk = (85, 80)
        hk_count = len(hk)
    elif case in {"unreported-group", "full-unreported-group", "empty-group"}:
        hk = ()
        if case == "full-unreported-group":
            a += (50,) * (a_count - len(a))
    elif case == "stop-at-80":
        a = (91, 82, 80)
    elif case == "stop-at-81":
        a = (91, 82, 81)
    elif case == "strength-increases":
        a = (82, 91, 79)
    elif case == "missing-strength":
        a = (91, None, 79)

    sections = [{"name": "A股", "count": a_count}, {"name": "港股", "count": hk_count}]
    rows = [
        member(f"synthetic-{section}-{i}", data_date=basis, strength=score,
               market=market, instrument_type="stock", section_group=section)
        for section, market, scores in (("A股", "CN", a), ("港股", "HK", hk))
        for i, score in enumerate(scores)
    ]
    if case == "option-series":
        rows[0]["instrument_type"] = "option_series"
    declared = (
        sections[:1] if case in {"unreported-group", "full-unreported-group"}
        else sections
    )
    proof = membership(
        name, f"{basis}T17:32", rows, complete=tail, subpool_directory=False,
        member_count=(
            sum(section["count"] for section in declared) + (case == "wrong-count")
        ),
        section_groups=declared,
        section_index={
            "source": "fixture/index",
            "groups": [{"name": name, "count": 1}, *sections],
        },
    )
    if case in {"no-index", "full-legacy"}:
        del proof["section_index"]
    if case == "missing-section-groups":
        del proof["section_groups"]

    raw, complete = visual.extract_raw_members(
        proof, basis, class_direction="short" if case == "short-direction" else "long",
    )

    assert len(raw) == len(rows)
    assert complete is expected


@pytest.mark.parametrize(
    "tail_seen", [True, None], ids=["claimed-tail", "missing-tail-flag"],
)
def test_direct_section_threshold_requires_explicit_early_stop(visual, tail_seen):
    basis, name = "2026-12-14", "Synthetic class"
    sections = [{"name": "成分", "count": 7}]
    rows = [
        member(f"synthetic-{i}", data_date=basis, strength=score, section_group="成分")
        for i, score in enumerate((98, 95, 91, 79, 78, 2))
    ]
    proof = membership(
        name, f"{basis}T17:32", rows, complete=tail_seen is True,
        subpool_directory=False, member_count=7, section_groups=sections,
        section_index={"source": "fixture/index", "groups": sections},
    )
    if tail_seen is None:
        del proof["tail_seen"]

    raw, complete = visual.extract_raw_members(proof, basis, class_direction="long")

    assert len(raw) == len(rows)
    assert complete is False


@pytest.mark.parametrize(
    ("count", "tail", "related_count", "extra_sections", "expected"),
    [
        pytest.param(3, True, 1, [], True, id="full-read"),
        pytest.param(7, False, 3, [], True, id="threshold-stop"),
        pytest.param(
            3, True, 1, [{"name": "合成分组", "count": 2}], False, id="missing-section",
        ),
    ],
)
def test_direct_section_index_ignores_related_navigation(
    visual, count, tail, related_count, extra_sections, expected,
):
    basis, name = "2026-12-14", "Synthetic class"
    sections = [{"name": "成分", "count": count}]
    rows = [
        member(f"synthetic-{i}", data_date=basis, strength=score, section_group="成分")
        for i, score in enumerate((91, 85, 79))
    ]
    proof = membership(
        name, f"{basis}T17:32", rows, complete=tail, subpool_directory=False,
        member_count=count, section_groups=sections,
        section_index={"source": "fixture/index", "groups": [
            {"name": name, "count": 1}, *sections,
            {"name": "关联品种", "count": related_count}, *extra_sections,
        ]},
    )

    raw, complete = visual.extract_raw_members(proof, basis, class_direction="long")

    assert len(raw) == len(rows)
    assert complete is expected


@pytest.mark.parametrize(
    "full_first", [True, False], ids=["full-first", "threshold-first"],
)
def test_threshold_scan_infers_no_membership_changes(visual, tmp_path, full_first):
    name = "Synthetic class"
    sections = [{"name": "Synthetic section", "count": 3}]
    index = {"source": "fixture/index", "groups": sections}
    for basis, report_day, tail, first_score in (
        ("2026-12-14", "2026-12-15", full_first, 91),
        ("2026-12-15", "2026-12-16", not full_first, 90),
    ):
        state = {}
        args = replay_args(tmp_path, "17", observed_day=basis, day=report_day)
        parent = group(
            name, market=None, data_date=basis, temperature="温", strength=85,
        )
        assert board_read(
            visual, state, args, [parent],
            applicability={"builtin": True}, archive=True,
        )["candidates"] == [name]
        rows = [
            member(f"synthetic-{i}", data_date=basis, strength=score, market="CN",
                   instrument_type="stock", section_group="Synthetic section")
            for i, score in enumerate(
                (first_score, 79, 70) if tail else (first_score, 79)
            )
        ]
        result = member_read(
            visual, state, args, name, rows, member_count=3, complete=tail,
            section_groups=sections, section_index=index, subpool_directory=False,
            archive=True,
        )
        assert result["complete"] is True
        assert result["raw_complete"] is True

    assert result["changes"] == [
        {"instrument_id": "synthetic-0", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "synthetic-1", "kind": "current"},
        *([] if full_first else [{"instrument_id": "synthetic-2", "kind": "current"}]),
    ]


def test_ac1_old_qualified_new_disqualified_has_zero_drilldown_and_zero_broker_calls(
    visual, tmp_path, broker_calls,
):
    state = {}
    name = "港股"
    old = group(
        name, market="HK", version="v1", data_date="2026-12-13",
        strength=85, temperature="热",
    )
    current = group(
        name, market="HK", version="v2", data_date="2026-12-14",
        strength=60, temperature="平",
    )
    expected = (
        ("16", old, "selected"),
        ("17", current, "ineligible_strength_or_temperature"),
    )
    for hour, row, reason in expected:
        args = replay_args(tmp_path, hour)
        result = board_read(visual, state, args, [row], applicability={"builtin": True})
        assert result["candidates"] == ([name] if hour == "16" else [])
        if hour == "16":
            assert result["publishable_classes"] == []
        else:
            assert member_read(visual, state, args, name, []) == {
                "status": "unverified", "complete": False,
            }
        [decision] = result["class_decisions"]
        assert decision["reason"] == reason
        assert decision["drilldown"] is (hour == "16")
    assert broker_calls == []


def test_ac1_old_disqualified_new_qualified_not_eliminated_and_drills_down_on_update(
    visual, tmp_path,
):
    state = {}
    name = "港股"
    old = group(
        name, market="HK", version="v1", data_date="2026-12-13",
        strength=50, temperature="平",
    )
    current = group(
        name, market="HK", version="v2", data_date="2026-12-14",
        strength=85, temperature="热",
    )
    builtin = {"builtin": True}
    old_result = board_read(
        visual, state, replay_args(tmp_path, "16"), [old], applicability=builtin,
    )
    assert old_result["candidates"] == []
    assert old_result["class_decisions"][0]["reason"] == "waiting_update"
    args = replay_args(tmp_path, "17")
    result = board_read(visual, state, args, [current], applicability=builtin)
    assert result["candidates"] == [name]
    assert result["class_decisions"] == [{
        "name": name, "market": "HK", "data_date": "2026-12-14",
        "version": "v2", "update": "updated", "direction": "long",
        "drilldown": True, "reason": "selected",
    }]
    assert result["candidate_reasons"] == {name: "selected"}

    scan = member_read(visual, state, args, name, [
        member("0700.HK", market="HK", data_date="2026-12-14"),
    ], class_version="v2")
    assert scan["complete"] is True
    assert [row["instrument_id"] for row in scan["members"]] == ["0700.HK"]


def test_ac2_board_refresh_early_member_flashing_or_date_conflict_blocked_while_ready_class_and_held_exit_continue(  # noqa: E501
    visual, tmp_path,
):
    state = {}
    builtin = {"builtin": True}
    fresh, stale = "2026-12-14", "2026-12-11"
    ready = group("港股", market="HK", data_date=fresh, temperature="热", version="v2")
    updating = group(
        "A股", market="CN", data_date=fresh, temperature="热",
        indicator="flashing_yellow",
    )
    waiting = group("旧A股", market="CN", data_date=stale, temperature="热")
    conflict = group("日期冲突", market="HK", data_date="2026-12-15", temperature="热")
    lagging = group(
        "老登资产代表", market=None, data_date=stale, temperature="温", version="v1",
    )
    first = replay_args(tmp_path, "16")
    board_read(
        visual, state, first,
        [ready | {"row_date": stale, "version": "v1"}, waiting, lagging],
        applicability=builtin,
    )
    assert member_read(visual, state, first, lagging["name"], [
        member("0700.HK", market="HK", data_date=fresh),
    ], class_version="v1")["complete"]
    args = replay_args(tmp_path, "17")
    rows = [ready, updating, waiting, conflict, lagging]
    result = board_read(visual, state, args, rows, applicability=builtin)
    reasons = {row["name"]: row["reason"] for row in result["class_decisions"]}
    assert {name: reasons[name] for name in ("A股", "旧A股", "日期冲突")} == {
        "A股": "updating", "旧A股": "selected", "日期冲突": "date_conflict",
    }
    assert waiting["name"] not in result["publishable_classes"]
    for blocked in (updating, conflict):
        early = member_read(visual, state, args, blocked["name"], [
            member("0700.HK", market="HK", data_date=fresh),
        ])
        assert early == {"status": "unverified", "complete": False}
    scanned = member_read(visual, state, args, "港股", [
        member("0700.HK", market="HK", data_date=fresh),
    ], class_version="v2")
    assert scanned["complete"] is True

    pool = tmp_path / "visual-pool.json"
    pool.write_text(json.dumps({
        "member_observations": [{
            "group": "港股", "row_date": fresh, "complete": scanned["complete"],
            "observed_at": f"{fresh}T17:32+08:00",
        }],
    }))
    pool.chmod(0o600)
    projection = {
        "board_version": f"{fresh}T17:30+08:00",
        "collection": {"parent_board": {"groups": rows}},
    }
    cutoff = f"{fresh}T17:35+08:00"
    wave = wave_readiness(
        args.day, (projection, {}, {"cutoff": cutoff}), visual.instant(cutoff), [pool],
    )
    assert wave["ready_classes"] == ["港股"]
    assert wave_allows_class(wave, "A股") is False
    assert wave_allows_line(wave, projection, {"action": "exit-long", "group": "A股"})
    assert result["candidates"] == ["港股", "旧A股"]
    assert wave_allows_class(wave, "港股") is True


def test_ac3_commodity_futures_without_dce_czce_calendar_keeps_iron_ore_not_stale_and_separates_proof_gaps(  # noqa: E501
    host,  # noqa: F811
):
    fresh, old = "2026-12-14", "2026-12-11"
    name = "商品期货"
    parent = group(name, market=None, data_date=fresh, strength=17, temperature="凉")
    scope = {"applicability": {
        "builtin": True, "target_evidence": {"CN": {"state": "unknown"}},
    }}
    host.tick(f"{fresh}T16:00:00")
    host.skill("board", board(
        f"{fresh}T16:01:00", f"{fresh}T15:30+08:00",
        [parent | {"row_date": old, "indicator": None}],
    ) | scope)
    host.tick(f"{fresh}T17:00:00")
    assert host.skill("board", board(
        f"{fresh}T17:01:00", f"{fresh}T16:30+08:00", [parent],
    ) | scope)["candidates"] == [name]

    hits = [
        member(code, market=market, instrument_type="future", data_date=fresh,
               signals=["凉转寒"], detail_source=f"details/{code}",
               section_group="报价", strength=strength)
        for code, market, strength in (
            ("ZN", "SHFE", 6), ("RB", "SHFE", 15), ("I", "DCE", 12), ("OI", "CZCE", 39),
        )
    ]
    stale = hits[0] | {"instrument_id": "ZN-old", "data_date": old}
    explicit_unknown = member(
        "CN-unknown", market="CN", data_date=fresh, instrument_type="future",
        section_group="报价",
    )
    exchanges = ("DCE", "CZCE", "INE", "GFEX", "UNKNOWN")
    unmapped = [
        member(f"unmapped-{i}", market=exchanges[i % len(exchanges)],
               data_date=None, instrument_type="future", section_group="无信号")
        for i in range(56)
    ]
    mapped = [
        member(f"SHFE-{i}", market="SHFE", data_date=None,
               instrument_type="future", section_group="无信号")
        for i in range(15)
    ]
    scan = host.skill("members", membership(
        name, f"{fresh}T17:02:00", [*hits, stale, explicit_unknown, *unmapped, *mapped],
        page_timestamp=f"{fresh}T16:35+08:00", subpool_directory=False,
        section_groups=[{"name": "报价", "count": 6}, {"name": "无信号", "count": 71}],
    ))

    def check_scan(result, *, consumer_complete=True):
        assert result["raw_complete"] is True
        assert result["complete"] is consumer_complete
        facts = {row["instrument_id"]: row for row in result["members"]}
        assert set(facts) == {
            "I", "OI", "RB", "ZN", *(row["instrument_id"] for row in mapped),
        }
        assert facts["I"]["calendar_proof"] == "missing_calendar_mapping"
        assert facts["I"]["date_verified_by"] == "parent_row_date_unmapped_calendar"
        assert facts["SHFE-0"]["data_date"] is None
        assert facts["SHFE-0"]["date_verified_by"] == "page_close_floor"
        assert [
            (row["instrument_id"], row["status"], row["applicable"])
            for row in result["stale_members"]
        ] == [("ZN-old", "stale_date", False)]
        gaps = result["missing_date_proof_members"]
        assert {row["instrument_id"] for row in gaps} == {
            "CN-unknown", *(row["instrument_id"] for row in unmapped),
        }
        assert all(
            row["status"] == "missing_date_proof" and row["applicable"] is False
            for row in gaps
        )
        assert all(
            row["data_date"] is None
            for row in gaps if row["instrument_id"] != "CN-unknown"
        )

    check_scan(scan)
    assert [row["instrument_id"] for row in scan["drilldown_candidates"]] == [
        "ZN", "RB", "I",
    ]
    exported = host.run_offline(visual_export_command(
        host, f"{fresh}T17:10+08:00", day="2026-12-15",
        launched_at=f"{fresh}T16:00+08:00",
    ), capture_output=True, text=True, timeout=10)
    assert exported.returncode == 0, exported.stderr
    evidence = json.loads(exported.stdout)
    check_scan(evidence["classes"][name])
    candidates = evidence["classes"][name]["drilldown_candidates"]
    assert [row["instrument_id"] for row in candidates] == ["ZN", "RB", "I"]
    [record] = evidence["member_observations"]
    check_scan(record, consumer_complete=False)
    assert counted_scan(record)


def test_ac3_preserves_cross_timezone_post_holiday_and_night_session_date_conflicts(
    visual, tmp_path,
):
    builtin = {"builtin": True}
    for day, basis, cn_date, hk_date, us_date in (
        ("2026-10-08", "2026-10-07", "2026-09-30", "2026-10-07", "2026-10-07"),
        ("2026-11-27", "2026-11-26", "2026-11-26", "2026-11-26", "2026-11-25"),
    ):
        state = {}
        parent = group("跨市场综合类", market=None, data_date=basis, temperature="热")
        first = replay_args(tmp_path, "16", observed_day=basis, day=day)
        current = replay_args(tmp_path, "17", observed_day=basis, day=day)
        board_read(visual, state, first, [parent], applicability=builtin)
        assert board_read(
            visual, state, current, [parent], applicability=builtin,
        )["candidates"] == [parent["name"]]
        wrong_market = ("CN", hk_date) if cn_date != hk_date else ("US", cn_date)
        readings = [
            member("CN-correct", market="CN", data_date=cn_date),
            member("HK-correct", market="HK", data_date=hk_date),
            member("US-correct", market="US", data_date=us_date),
            member("wrong-day", market=wrong_market[0], data_date=wrong_market[1]),
        ]
        scan = member_read(visual, state, current, parent["name"], readings)
        assert scan["complete"] is True
        assert {row["instrument_id"] for row in scan["members"]} == {
            "CN-correct", "HK-correct", "US-correct",
        }
        assert [
            (row["instrument_id"], row["status"]) for row in scan["stale_members"]
        ] == [("wrong-day", "stale_date")]

    state = {}
    parent = group(
        "商品期货", market=None, data_date="2026-12-14", strength=17, temperature="凉",
        version="v1",
    )
    board_read(
        visual, state, replay_args(tmp_path, "16"), [parent], applicability=builtin,
    )
    evening = replay_args(tmp_path, "17")
    parent["version"] = "v2"
    assert board_read(visual, state, evening, [parent], applicability=builtin)[
        "candidates"
    ] == [parent["name"]]
    night = member("I", market="DCE", data_date="2026-12-15", instrument_type="future")
    early_page = member_read(
        visual, deepcopy(state), evening, parent["name"],
        [night | {"data_date": "2026-12-14"}],
        class_version="v2", page_timestamp="2026-12-14T14:55+08:00",
    )
    assert early_page["raw_complete"] is True
    assert [row["instrument_id"] for row in early_page["raw_members"]] == ["I"]
    assert early_page["drilldown_candidates"] == []
    future = member_read(
        visual, state, evening, parent["name"], [night], class_version="v2",
    )
    assert future["complete"] is False
    assert future["members"] == future["stale_members"] == []
    assert future["missing_date_proof_members"] == []

    morning = replay_args(tmp_path, "09", observed_day="2026-12-15")
    assert board_read(visual, state, morning, [parent], applicability=builtin)[
        "candidates"
    ] == [parent["name"]]
    conflict = member_read(
        visual, state, morning, parent["name"], [night], class_version="v2",
    )
    assert conflict["members"] == []
    assert [
        (row["instrument_id"], row["status"], row["applicable"])
        for row in conflict["stale_members"]
    ] == [("I", "date_conflict", False)]
    assert conflict["missing_date_proof_members"] == []


@pytest.mark.parametrize("later_scan", ["unchanged_inverse", "leverage_omitted"])
def test_ac4_real_hierarchy_no_unqualified_subpool_calls_and_channel_classification_without_substitution(  # noqa: E501
    visual, tmp_path, broker_calls, later_scan,
):
    state = {}
    fresh = "2026-12-14"
    inverse, tech = "香港反向做空ETF", "香港科技ETF"
    rows = [
        group("香港ETF", market="HK", strength=17, temperature="凉"),
        group("商品期货", market=None, strength=17, temperature="凉"),
        group("美股", market="US", strength=85, temperature="热"),
        group("加密币", market="CRYPTO", strength=85, temperature="热"),
    ]
    rows = [row | {"row_date": fresh, "version": "v2"} for row in rows]
    first, current = [replay_args(tmp_path, hour) for hour in ("16", "17")]
    builtin = {"builtin": True}
    board_read(
        visual, state, first, [row | {"version": "v1"} for row in rows],
        applicability=builtin, archive=True,
    )
    result = board_read(
        visual, state, current, rows, applicability=builtin, archive=True,
    )
    assert result["candidates"] == [row["name"] for row in rows]

    def scan(name, members, **proof):
        return member_read(
            visual, state, current, name, members, archive=True, class_version="v2",
            **proof,
        )

    def hit(code, market, kind, *, signal="温转热", **evidence):
        return member(
            code, market=market, instrument_type=kind, data_date=fresh,
            detail_source=f"detail/{code}", signals=[signal],
            strength=15 if signal == "凉转寒" else 83, **evidence,
        ) | {"code": code}

    directory = scan("香港ETF", [
        member(inverse, market="HK", instrument_type="etf_group", name=inverse,
               inverse_proxy=True, strength=100, data_date=None),
        member(tech, market="HK", instrument_type="etf_group", name=tech,
               temperature="平", strength=36, data_date=None),
    ])
    assert directory["pending_subpools"] == [inverse]
    rejected = scan(
        "香港ETF", [hit("3032.HK", "HK", "ETF", signal="凉转寒")], minute=33,
        page="subpool_components", subpool=tech,
        subpool_identity=["HK", "etf_group", tech],
    )
    assert rejected == {"status": "unverified", "complete": False}
    hk = scan(
        "香港ETF",
        [hit("7376.HK", "HK", "ETF", inverse_proxy=True),
         hit("7500.HK", "HK", "ETF", inverse_proxy=True)],
        minute=34, page="subpool_components", subpool=inverse,
        subpool_identity=["HK", "etf_group", inverse],
    )

    futures = scan("商品期货", [
        hit("ZN", "SHFE", "future", signal="凉转寒"),
        hit("I", "DCE", "future", signal="凉转寒"),
        hit("RB", "SHFE", "future", signal="凉转寒"),
    ])
    equities = scan("美股", [
        hit("ABC", "US", "stock"),
        hit("ONE", "US", "ETF", name="合成美国宽基ETF", leveraged=False),
        hit("UNPROVEN-ETF", "US", "ETF"),
        hit("LEVERAGED", "US", "ETF", leveraged=True),
        hit("INVERSE", "US", "ETF", inverse_proxy=True),
        hit("UNSUPPORTED", "US", "unrecognized"),
        hit("OPTION", "US", "option"),
        hit("REMOVED", "US", "stock", removed=True),
        hit("NO-SIGNAL", "US", "stock", signal="平转温"),
    ])
    crypto = scan("加密币", [
        hit("BTC", "CRYPTO", "spot"),
        hit("PLATFORM", "加密币", "platform_asset"),
        hit("UNMAPPED", "UNKNOWN", "crypto"),
        hit("BTC-EUR", "CRYPTO", "spot"),
        hit("ETH", "CRYPTO", "spot", currency="EUR"),
    ])
    connected, observe = "connected_paper", "read_only"
    expected = {
        "香港ETF": {
            "7376.HK": ("futu_simulate", connected, "open_long"),
            "7500.HK": ("read_only", observe, "observe_long"),
        },
        "商品期货": {
            code: ("read_only", observe, "observe_short") for code in ("ZN", "I", "RB")
        },
        "美股": {
            "ABC": ("futu_simulate", connected, "open_long"),
            "ONE": ("futu_simulate", connected, "open_long"),
            "UNPROVEN-ETF": ("read_only", observe, "observe_long"),
            "LEVERAGED": ("read_only", observe, "observe_long"),
            "INVERSE": ("read_only", observe, "observe_long"),
            "UNSUPPORTED": ("read_only", observe, "observe_long"),
            "OPTION": ("read_only", observe, "observe_long"),
        },
        "加密币": {
            "BTC": ("binance_demo", connected, "open_long"),
            "PLATFORM": ("binance_demo", connected, "open_long"),
            "UNMAPPED": ("read_only", observe, "observe_long"),
            "BTC-EUR": ("read_only", observe, "observe_long"),
            "ETH": ("read_only", observe, "observe_long"),
        },
    }

    def assert_channels(result, name):
        assert result["complete"] is True
        candidates = result["drilldown_candidates"]
        actual = {
            row["instrument_id"]: (row["channel"], row["execution_mode"], row["action"])
            for row in candidates
        }
        assert actual == expected[name]
        assert len(candidates) == len(actual)
        assert all(row["group"] == name for row in candidates)
        if name == "香港ETF":
            assert all(row["subpool"] == inverse for row in candidates)
            assert candidates[0]["reason"] == "approved_hk_inverse_etf_proxy"

    for name, result in zip(expected, [hk, futures, equities, crypto], strict=True):
        assert_channels(result, name)

    evidence = visual.export_visual_evidence(SimpleNamespace(
        day=current.day, launch=current.launch, launched_at=f"{fresh}T16:00+08:00",
        cutoff=f"{fresh}T17:45+08:00",
        pool_input=(
            tmp_path / current.day / "pool"
        ),
        output=None, input=None,
    ))
    for name in expected:
        assert_channels(evidence["classes"][name], name)
    [leaf] = evidence["subpool_observations"]
    assert leaf["subpool"] == inverse

    path = pool_path(current)
    pool = read_pool_fixture(path)
    if later_scan == "unchanged_inverse":
        bucket = "subpool_observations"
        group_name, instrument_id = "香港ETF", "7376.HK"
        [previous] = pool[bucket]
        [row] = [
            r for r in previous["members"] if r["instrument_id"] == instrument_id
        ]
        assert row["inverse_proxy"] is True
        expected_ids = {"7376.HK", "7500.HK"}
    else:
        bucket, group_name, instrument_id = "member_observations", "美股", "ONE"
        [previous] = [r for r in pool[bucket] if r["group"] == group_name]
        [row] = [
            r.copy() for r in previous["members"] if r["instrument_id"] == instrument_id
        ]
        assert row.pop("leveraged") is False
        expected_ids = set(expected[group_name]) - {instrument_id}
    pool[bucket].append(previous | {
        "members": [row], "complete": False, "observed_at": f"{fresh}T17:46+08:00",
    })
    write_pool_fixture(path, pool)
    updated = export_at(visual, current, f"{fresh}T17:47+08:00")
    assert updated[bucket][-1]["complete"] is False
    assert {
        row["instrument_id"]
        for row in updated["classes"][group_name]["drilldown_candidates"]
    } == expected_ids
    assert broker_calls == []


def test_flashing_composite_blocks_its_own_openings(visual, tmp_path):
    pool = tmp_path / "visual-pool.json"
    pool.write_text("{}")
    pool.chmod(0o600)
    cutoff = "2026-12-14T18:00+08:00"
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [
            group("港股", market="HK", data_date="2026-12-14", strength=50),
            group("商品期货", market=None, indicator="flashing_yellow"),
        ]}},
    }
    wave = wave_readiness(
        "2026-12-15", (projection, {}, {"cutoff": cutoff}),
        visual.instant(cutoff), [pool],
    )
    assert wave["ready_classes"] == ["港股"]
    assert wave["openings_ready"] is True
    assert "商品期货" in wave["waiting_classes"]
    assert wave_allows_class(wave, "商品期货") is False
    assert wave_allows_class(wave, "港股") is True
    assert wave_allows_line(
        wave, projection, {"action": "exit-long", "group": "商品期货"},
    )


def write_private_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(0o600)
    return path


def pool_path(args):
    return args.state.parent / args.day / "pool"


def export_at(visual, args, cutoff):
    return visual.export_visual_evidence(SimpleNamespace(
        day=args.day, launch=args.launch, launched_at=f"{args.slot[:10]}T16:00+08:00",
        cutoff=cutoff, pool_input=pool_path(args), output=None, input=None,
    ))


@pytest.mark.parametrize("surface", ["export", "prior_members"])
def test_legacy_lagging_scan_keeps_unmapped_member_inactive(visual, tmp_path, surface):
    state = {}
    day, basis = "2026-12-09", "2026-12-08"
    args = replay_args(tmp_path, "17", day=day, observed_day=basis)
    name, row_date = "老登资产代表", "2026-12-07"
    parent = group(
        name, market=None, data_date=row_date, temperature="温", version="v1",
    )
    calendar = builtin_applicability(day)
    applicability = {
        field: {market: calendar[field][market] for market in ("CN", "HK")}
        for field in ("targets", "target_evidence")
    }
    assert board_read(
        visual, state, args, [parent], applicability=applicability, archive=True,
    )["candidates"] == [name]
    assert member_read(visual, state, args, name, [
        member(
            "JP", market="JP", data_date=row_date, detail_source="fixture/JP-detail",
        ),
    ], archive=True, class_version="v1")["complete"]
    path = pool_path(args)
    pool = read_pool_fixture(path)
    [legacy] = pool["member_observations"]
    legacy.pop("lagging_composite", None)
    del legacy["market"]
    legacy["complete"] = legacy["raw_complete"]
    write_pool_fixture(path, pool)

    cutoff = visual.instant(f"{basis}T17:40+08:00")
    if surface == "prior_members":
        members, _, complete = visual.layer1_prior_members(
            args, name, {"row_date": row_date, "version": ["class", "v2"]}, cutoff,
        )
        assert complete
        assert members[("JP", "ETF", "JP")]["data_date"] == row_date
    result = export_at(visual, args, cutoff.isoformat())["classes"][name]
    assert result["members"] == []
    [missing] = result["missing_date_proof_members"]
    assert missing["status"] == "missing_date_proof"
    assert missing["applicable"] is False


@pytest.mark.parametrize(("market", "kind", "direction", "code", "owner", "evidence"), [
    ("US", "ETF", "long", "ONE", "ONE", {}),
    ("CN", "stock", "short", "600001.SH", "600001.SH", {}),
    ("SH", "stock", "short", "600001.SH", "600001.SH", {}),
    ("SZ", "ETF", "long", "159999.SZ", "159999.SZ", {"leveraged": False}),
    ("HK", "ETF", "inverse_long", "7376.HK", "7500.HK", {}),
    ("HK", "ETF", "inverse_long", None, "7376.HK", {}),
    ("HK", "ETF", "inverse_long", "7399.HK", "7399.HK", {"inverse_factor": -1}),
    ("HK", "ETF", "inverse_long", "7376.HK", "7376.HK", {"inverse_factor": -1.0}),
    ("CRYPTO", "spot", "long", "BTC-EUR", "BTC-EUR", {}),
    ("CRYPTO", "crypto", "long", "BTC", "BTC", {"currency": "EUR"}),
])
def test_candidate_route_requires_consistent_product_evidence(
    market, kind, direction, code, owner, evidence,
):
    inverse = direction == "inverse_long"
    proof = member(
        owner, market=market, instrument_type=kind, data_date="2026-12-14",
        strength=15 if direction == "short" else 83,
        signals=["凉转寒" if direction == "short" else "温转热"], **evidence,
    )
    if code is not None:
        proof["code"] = code
    actual = classify_candidate_channel(
        proof, group="香港ETF" if inverse else "资产",
        direction=direction, subpool="香港反向做空ETF" if inverse else None,
        subpool_identity=["HK", "etf_group", "香港反向做空ETF"] if inverse else None,
        proxy_mode="inverse_long" if inverse else "direct",
    )
    assert actual["channel"] == actual["execution_mode"] == "read_only"
    assert actual["action"] == (
        "observe_short" if direction == "short" else "observe_long"
    )


@pytest.mark.parametrize("change", ["flashing", "missing", "stale", "removed", "risk"])
def test_export_excludes_invalidated_opening_candidate(visual, tmp_path, change):
    state = {}
    basis = "2026-12-14"
    name = "商品期货"
    row = group(name, market=None, data_date=basis, temperature="热", version="v2")
    builtin = {"builtin": True}
    board_read(
        visual, state, replay_args(tmp_path, "16"), [row | {"version": "v1"}],
        applicability=builtin, archive=True,
    )
    args = replay_args(tmp_path, "17")
    assert board_read(
        visual, state, args, [row], applicability=builtin, archive=True,
    )["candidates"] == [name]
    hit = member(
        "I", market="DCE", instrument_type="future", data_date=basis,
        signals=["温转热"], detail_source="fixture/I-detail",
    )
    sibling = hit | {"instrument_id": "RB", "market": "SHFE"}
    first = member_read(
        visual, state, args, name, [hit, sibling], archive=True, class_version="v2",
    )
    assert first["complete"] is True
    before = export_at(visual, args, f"{basis}T17:33+08:00")["classes"][name]
    assert [r["instrument_id"] for r in before["drilldown_candidates"]] == ["I", "RB"]

    if change == "flashing":
        args = replay_args(tmp_path, "18")
        board_read(
            visual, state, args, [row | {"indicator": "flashing_yellow"}],
            applicability=builtin, archive=True,
        )
    else:
        replacement = hit | {
            "missing": {"data_date": None, "signals": []},
            "stale": {"data_date": "2026-12-11"},
            "removed": {"removed": True},
            "risk": {"leveraged": True},
        }[change]
        path = pool_path(args)
        pool = read_pool_fixture(path)
        [first_record] = pool["member_observations"]
        pool["member_observations"].append(first_record | {
            "members": [replacement], "complete": False,
            "observed_at": f"{basis}T17:34+08:00",
        })
        write_pool_fixture(path, pool)
        verified = export_at(visual, args, f"{basis}T17:35+08:00")
        reading = verified["member_observations"][-1]
        assert reading["complete"] is False
        if change in ("missing", "stale"):
            bucket = (
                "missing_date_proof_members" if change == "missing" else "stale_members"
            )
            assert reading[bucket][0]["instrument_id"] == "I"

    after = export_at(visual, args, f"{args.slot[:13]}:40+08:00")["classes"][name]
    expected = [] if change == "flashing" else ["RB"]
    assert [r["instrument_id"] for r in after["drilldown_candidates"]] == expected


def test_lagging_scan_survives_page_advance_until_completed(visual, tmp_path):
    state = {}
    name = "老登资产代表"
    row = group(
        name, market=None, data_date="2026-12-11", temperature="温", version="v1",
    )
    builtin = {"builtin": True}
    first, next_read, final = (
        replay_args(tmp_path, hour) for hour in ("16", "17", "18")
    )
    assert board_read(visual, state, first, [row], applicability=builtin)[
        "candidate_reasons"
    ] == {name: "selected_lagging_composite"}
    assert board_read(visual, state, next_read, [row], applicability=builtin)[
        "candidate_reasons"
    ] == {name: "resume_pending_drilldown"}
    assert member_read(visual, state, next_read, name, [
        member("0700.HK", market="HK", data_date="2026-12-14"),
    ], class_version="v1")["complete"]
    assert board_read(visual, state, final, [row], applicability=builtin)[
        "candidates"
    ] == []


def open_visual_class(visual, tmp_path, state, row, *, archive=True):
    builtin = {"builtin": True}
    board_read(
        visual, state, replay_args(tmp_path, "16"), [row | {"version": "v1"}],
        applicability=builtin, archive=archive,
    )
    args = replay_args(tmp_path, "17")
    assert board_read(
        visual, state, args, [row], applicability=builtin, archive=archive,
    )["candidates"] == [row["name"]]
    return args


def test_ac03_calendar_free_full_lifecycle_and_readonly_isolation(visual, tmp_path):
    name, basis = "跨市场组合", "2026-12-14"
    active = group(name, market=None, data_date=basis, temperature="热", version="v1")
    future = active | {"name": "未来页", "row_date": "2026-12-15"}
    flashing = active | {"name": "闪黄页", "indicator": "flashing_yellow"}
    calendar = builtin_applicability("2026-12-15")
    unknown = {"targets": {"CN": None}, "target_evidence": {"CN": {"state": "unknown"}}}
    conflicting = deepcopy(calendar)
    conflicting["targets"]["cn_equity"] = "2026-12-11"
    conflicting["target_evidence"]["cn_equity"] = (
        conflicting["target_evidence"]["CN"] | {"sessions": ["2026-12-11"]}
    )
    raw = []
    for variant, applicability in (
        ("absent", False), ("unknown", unknown), ("conflict", conflicting),
        ("verified", calendar),
    ):
        state = {}
        args = replay_args(tmp_path / variant, "17")
        guarded = board_read(visual, {}, args, [active, future, flashing],
                             applicability=applicability)
        assert not {"未来页", "闪黄页"}.intersection(guarded["candidates"])
        result = board_read(visual, state, args, [active],
                            applicability=applicability, archive=True)
        assert result["candidates"] == [name]
        facts = [
            member("CURRENT-CN", market="CN", data_date=basis, signals=["温转热"]),
            member("US-OLD", market="US", data_date="2026-12-11"),
            member("EARLY-HK", market="HK", data_date="2026-12-10"),
        ]
        scan = member_read(
            visual, state, args, name, facts, archive=True, class_version="v1",
        )
        assert scan["raw_complete"] is True
        assert {row["instrument_id"] for row in scan["raw_members"]} == {
            "CURRENT-CN", "US-OLD", "EARLY-HK",
        }
        raw.append((scan["raw_members"], scan["changes"]))
        projected = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
        assert projected["raw_complete"] is True
        assert {row["instrument_id"] for row in projected["raw_members"]} == {
            "CURRENT-CN", "US-OLD", "EARLY-HK",
        }
        if variant in ("absent", "unknown"):
            assert result["publishable_classes"] == []
            assert scan["drilldown_candidates"]
            for row in scan["drilldown_candidates"]:
                assert row["channel"] == row["execution_mode"] == "read_only"
                assert row["action"] == "observe_long"
                assert row["reason"] == "unverified_market_calendar_read_only"
            assert projected["drilldown_candidates"]
            assert all(row["execution_mode"] == "read_only"
                       for row in projected["drilldown_candidates"])
            daily = visual.project_daily_class_snapshots(args.state.parent, args.day)
            assert daily[name][0]["assets"] == []
        repeat = board_read(
            visual, state, replay_args(tmp_path / variant, "18"), [active],
            applicability=applicability,
        )
        assert name not in repeat["candidates"]
    assert all(capture == raw[0] for capture in raw)

    manifest = active | {"name": "结构目录"}
    child = member(
        "行业", market="CN", instrument_type="industry", name="行业",
        data_date=None, temperature="热",
    )
    dated = child | {"instrument_id": "有日期", "name": "有日期",
                     "data_date": basis, "strength": 50}
    leaf = member(
        "600000.SH", market="CN", data_date=basis,
        instrument_type="stock", signals=["温转热"],
    )
    traces = []
    for variant, applicability in (
        ("absent", False), ("unknown", unknown), ("conflict", conflicting),
        ("verified", calendar),
    ):
        state = {}
        directory = tmp_path / "resume" / variant
        args = replay_args(directory, "17")
        board_read(visual, state, args, [manifest], applicability=applicability)
        first = member_read(
            visual, state, args, "结构目录", [child, dated],
            class_version="v1", subpool_directory=True,
        )
        scope = {
            "class_version": "v1", "page": "subpool_components", "subpool": "行业",
            "subpool_identity": ["CN", "industry", "行业"],
        }
        incomplete = member_read(
            visual, state, args, "结构目录", [leaf], minute=33, **scope,
        )
        assert incomplete["status"] == "partial"
        assert incomplete["pending_subpools"] == ["行业"]
        resumed = replay_args(directory, "18")
        board = board_read(
            visual, state, resumed, [manifest], applicability=applicability,
        )
        assert board["candidates"] == ["结构目录"]
        finished = member_read(
            visual, state, resumed, "结构目录",
            [leaf | {"detail_source": "fixture/held-row"}], **scope,
        )
        assert finished["raw_complete"] and finished["complete"]
        assert finished["pending_subpools"] == []
        traces.append((
            first["raw_members"], first["pending_subpool_specs"],
            first["raw_complete"],
            incomplete["raw_members"], finished["raw_members"],
        ))
    assert len(traces) == 4 and all(trace == traces[0] for trace in traces)

    for market in ("HK", "CFFEX", "US", "CRYPTO", "DCE"):
        state = {}
        args = replay_args(tmp_path / market, "17")
        board_read(visual, state, args, [active], applicability={})
        directory = member(
            f"{market}-directory", market=market, instrument_type="futures_series",
            data_date=None, name=f"{market}-directory",
        )
        scan = member_read(
            visual, state, args, name, [directory],
            class_version="v1", subpool_directory=True,
        )
        if market == "DCE":
            assert scan["status"] == "partial" and scan["raw_complete"] is False
        else:
            assert scan["raw_complete"] is True
            [fact] = scan["raw_members"]
            assert fact["data_date"] is None


def test_undated_unmapped_subpool_keeps_directory_partial(visual, tmp_path):
    state = {}
    basis = "2026-12-14"
    name = "商品期货"
    parent = group(
        name, market=None, data_date=basis, strength=17, temperature="凉", version="v2",
    )
    args = open_visual_class(visual, tmp_path, state, parent)
    product = member(
        "铁矿", name="铁矿", market="DCE", instrument_type="futures_series",
        data_date=None, strength=10, temperature="凉",
    )
    result = member_read(
        visual, state, args, name, [product], archive=True,
        class_version="v2", subpool_directory=True,
    )
    exported = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    assert result["status"] == "partial"
    assert result["missing_date_proof_members"] == []
    assert result["complete"] is exported["complete"] is False
    assert exported["subpool_coverage"]["zero_hit_complete"] is False


def test_dated_unmapped_member_requires_its_own_detail_source(visual, tmp_path):
    state = {}
    basis = "2026-12-14"
    name = "商品期货"
    parent = group(
        name, market=None, data_date=basis, strength=17, temperature="凉", version="v2",
    )
    args = open_visual_class(visual, tmp_path, state, parent)
    hit = member(
        "I", market="DCE", instrument_type="future", data_date=basis,
        strength=12, signals=["凉转寒"],
    )
    confirmed = hit | {"instrument_id": "J", "detail_source": "fixture/J-detail"}
    live = member_read(
        visual, state, args, name, [hit, confirmed], archive=True, class_version="v2",
    )
    exported = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    for result in (live, exported):
        assert result["complete"] is True
        [current] = result["members"]
        assert current["instrument_id"] == "J"
        assert current["date_verified_by"] == "parent_row_date_unmapped_calendar"
        [missing] = result["missing_date_proof_members"]
        assert missing["instrument_id"] == "I"
        assert missing["status"] == "missing_date_proof"
        assert missing["applicable"] is False
        assert [r["instrument_id"] for r in result["drilldown_candidates"]] == ["J"]


def test_export_classifies_option_contracts_instead_of_series_wrapper(visual, tmp_path):
    state = {}
    basis = "2026-12-14"
    name, series = "股指期权", "深证100ETF认沽"
    parent = group(name, market="CN", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    wrapper = member(
        "sz100-put", name=series, market="CN", data_date=basis,
        instrument_type="option_series", signals=["温转热"],
    )
    manifest = member_read(
        visual, state, args, name, [wrapper], archive=True, class_version="v2",
    )
    assert manifest["pending_series"] == [series]
    expiry = "2027年03月"
    hit = member(
        "90007852", market="CN", data_date=basis, instrument_type="option",
        signals=["温转热"], expiry_group=expiry,
    )
    non_hit = hit | {"instrument_id": "90007846", "signals": ["平转温"]}
    result = member_read(
        visual, state, args, name, [hit, non_hit], archive=True, minute=34,
        class_version="v2", page="series_components", series=series,
        series_identity=["CN", "option_series", "sz100-put"],
        expiry_groups=[{"name": expiry, "count": 2}],
    )
    assert result["complete"]
    exported = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    [candidate] = exported["drilldown_candidates"]
    assert {
        field: candidate[field]
        for field in ("instrument_id", "instrument_type", "channel", "action", "reason")
    } == {
        "instrument_id": "90007852", "instrument_type": "option",
        "channel": "read_only",
        "action": "observe_long", "reason": "option_read_only",
    }
    assert manifest["drilldown_candidates"] == []

    path = pool_path(args)
    pool = read_pool_fixture(path)
    [complete] = pool["series_observations"]
    pool["series_observations"].append(complete | {
        "members": [hit | {"signals": ["平转温"]}], "complete": False,
        "observed_at": f"{basis}T17:41+08:00",
    })
    write_pool_fixture(path, pool)
    later = export_at(visual, args, f"{basis}T17:45+08:00")["classes"][name]
    assert later["drilldown_candidates"] == []


def test_partial_board_reports_only_unambiguous_class_decisions(visual, tmp_path):
    basis = "2026-12-14"
    visible = group("港股", market="HK", data_date=basis, temperature="热")
    rows = [
        visible,
        visible | {"name": "沪股", "source": None},
        visible | {"name": "美股", "indicator": "flashing_yellow"},
        visible | {"name": "未来", "row_date": "2026-12-15"},
        visible | {"name": "过期", "row_date": "2026-12-11"},
        visible | {"name": "重复"},
        visible | {"name": "重复", "row_date": "2026-12-11"},
    ]
    result = board_read(
        visual, {}, replay_args(tmp_path, "17"), rows,
        applicability={"builtin": True}, complete=False,
    )
    assert result["status"] == "partial"
    assert result["candidates"] == [] and result["candidate_reasons"] == {}
    assert all(item["drilldown"] is False for item in result["class_decisions"])
    assert {item["name"]: item["reason"] for item in result["class_decisions"]} == {
        "港股": "partial_board_pending", "沪股": "unverified_source",
        "美股": "updating", "未来": "date_conflict", "过期": "date_conflict",
    }


def test_unreadable_pending_series_scope_has_its_own_decision_reason(visual, tmp_path):
    state = {}
    basis = "2026-12-14"
    name = "股指期权"
    parent = group(name, market="CN", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    manifest = member_read(visual, state, args, name, [
        member("series", market="CN", data_date=basis,
               instrument_type="option_series", signals=["温转热"]),
    ], class_version="v2")
    assert manifest["pending_series"] == ["series"]
    result = board_read(
        visual, state, replay_args(tmp_path, "18"), [parent | {"version": None}],
        applicability={"builtin": True},
    )
    assert result["candidates"] == []
    [decision] = result["class_decisions"]
    assert decision["drilldown"] is False
    assert decision["reason"] == "pending_drilldown_scope_mismatch"


@pytest.mark.parametrize(
    "surface", ["export", "append", "live", "wave-legacy", "wave-export"],
)
def test_legacy_dated_unknown_directory_remains_readable(visual, tmp_path, surface):
    state = {}
    day, basis = "2026-12-09", "2026-12-08"
    name, sibling = "跨市场目录", "港股"
    calendar = builtin_applicability(day)
    applicability = {
        "targets": {"HK": basis, "CN": None},
        "target_evidence": {
            "HK": calendar["target_evidence"]["HK"], "CN": {"state": "unknown"},
        },
    }
    rows = [
        group(name, market=None, data_date=basis, temperature="热", version="v2"),
        group(sibling, market="HK", data_date=basis, temperature="热", version="v2"),
    ]
    first = replay_args(tmp_path, "16", day=day, observed_day=basis)
    args = replay_args(tmp_path, "17", day=day, observed_day=basis)
    board_read(
        visual, state, first, [row | {"version": "v1"} for row in rows],
        applicability=applicability, archive=True,
    )
    assert board_read(
        visual, state, args, rows, applicability=applicability, archive=True,
    )["candidates"] == [name, sibling]
    neutral = member(
        "目录行", name="目录行", market="CN" if surface == "live" else "HK",
        instrument_type="etf_group",
        data_date=basis, strength=50, temperature="平",
    )
    directory_read = member_read(
        visual, state, args, name, [neutral], archive=True, class_version="v2",
        subpool_directory=True,
    )
    assert directory_read["complete"] is True
    assert directory_read["raw_complete"] is True
    if surface == "live":
        [missing] = directory_read["missing_date_proof_members"]
        assert missing["market"] == "CN" and missing["applicable"] is False
    assert member_read(
        visual, state, args, sibling, [member("0700.HK", market="HK", data_date=basis)],
        archive=True, class_version="v2",
    )["complete"]
    path = pool_path(args)
    pool = read_pool_fixture(path)
    [directory] = [
        scan for scan in pool["member_observations"] if scan["group"] == name
    ]
    assert directory["member_targets"] == {"HK": basis, "CN": None}
    directory["members"][0]["market"] = "CN"
    directory.pop("lagging_composite", None)
    write_pool_fixture(path, pool)

    if surface == "append":
        args = replay_args(tmp_path, "18", day=day, observed_day=basis)
        board_read(visual, state, args, rows, applicability=applicability, archive=True)
        assert len(read_pool_fixture(path)["board_observations"]) == 3
    cutoff = f"{args.slot[:13]}:40+08:00"
    evidence = export_at(visual, args, cutoff)
    result = evidence["classes"]
    assert result[sibling]["complete"] is True
    assert result[name]["complete"] is False
    assert result[name]["subpool_coverage"]["zero_hit_complete"] is False
    [missing] = result[name]["missing_date_proof_members"]
    assert missing["market"] == "CN" and missing["status"] == "missing_date_proof"
    if surface in ("wave-legacy", "wave-export"):
        wave_pool = path if surface == "wave-legacy" else write_private_json(
            tmp_path / "exported-pool.json", evidence,
        )
        projection = {
            "board_version": cutoff, "collection": {"parent_board": {"groups": rows}},
        }
        wave = wave_readiness(
            day, (projection, {}, {"cutoff": cutoff}),
            visual.instant(f"{basis}T18:30+08:00"), [wave_pool],
        )
        assert wave["pending_drill_classes"] == [name]
        assert wave["ready_classes"] == [sibling]
        assert wave_allows_class(wave, name) is False
        assert wave_allows_class(wave, sibling) is True


@pytest.mark.parametrize("change", ["omitted", "null", "canonical_same_time"])
def test_reobserved_etf_revokes_earlier_one_x_channel(visual, tmp_path, change):
    state = {}
    basis = "2026-12-14"
    name = "美股"
    parent = group(name, market="US", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    hit = member(
        "ONE", market="US", data_date=basis, instrument_type="ETF",
        name="合成美国宽基ETF", signals=["温转热"], leveraged=False,
    )
    initial = member_read(
        visual, state, args, name, [hit], archive=True, class_version="v2",
    )
    assert initial["drilldown_candidates"][0]["channel"] == "futu_simulate"

    # A separate valid reading of the same scope leaves an ordered record in the pool.
    competing = {}
    open_visual_class(visual, tmp_path, competing, parent, archive=False)
    later = hit.copy()
    del later["leveraged"]
    del later["name"]
    minute = 33
    if change == "null":
        later["leveraged"] = None
    if change == "canonical_same_time":
        later.update(instrument_type="etf", removed=True)
        minute = 32
    partial = member_read(
        visual, competing, args, name, [later], minute=minute, archive=True,
        class_version="v2", member_count=2,
    )
    assert partial["status"] == "partial"
    [observed] = partial["members"]
    assert "leveraged" not in observed
    if change != "canonical_same_time":
        assert partial["drilldown_candidates"][0]["channel"] == "read_only"
    exported = export_at(visual, args, f"{basis}T17:40+08:00")
    [first, second] = exported["member_observations"]
    assert second["members"][0]["instrument_id"] == "ONE"
    if change == "canonical_same_time":
        assert first["observed_at"] == second["observed_at"]
    assert exported["classes"][name]["drilldown_candidates"] == []


@pytest.mark.parametrize(
    ("factor", "expected"), [(-1, ["7376.HK"]), (-1.0, [])], ids=["int", "float"],
)
def test_inverse_factor_evidence_is_type_strict(visual, tmp_path, factor, expected):
    state = {}
    basis = "2026-12-14"
    name, inverse = "香港ETF", "香港反向做空ETF"
    parent = group(
        name, market="HK", data_date=basis, temperature="凉", strength=15, version="v2",
    )
    args = open_visual_class(visual, tmp_path, state, parent)
    directory = member(
        inverse, name=inverse, market="HK", instrument_type="etf_group",
        data_date=None, temperature="热", inverse_proxy=True, strength=100,
    )
    manifest = member_read(
        visual, state, args, name, [directory], archive=True, class_version="v2",
        subpool_directory=True,
    )
    assert manifest["pending_subpools"] == [inverse]
    hit = member(
        "7376.HK", market="HK", data_date=basis, signals=["温转热"],
        detail_source="detail/7376", inverse_proxy=True, inverse_factor=-1,
    ) | {"code": "7376.HK"}
    scope = {
        "page": "subpool_components", "subpool": inverse,
        "subpool_identity": ["HK", "etf_group", inverse], "class_version": "v2",
    }
    complete = member_read(
        visual, state, args, name, [hit], archive=True, minute=33, **scope,
    )
    assert complete["complete"] and complete["drilldown_candidates"][0][
        "channel"
    ] == "futu_simulate"

    competing = {}
    open_visual_class(visual, tmp_path, competing, parent, archive=False)
    member_read(
        visual, competing, args, name, [directory], class_version="v2",
        subpool_directory=True,
    )
    partial = member_read(
        visual, competing, args, name, [hit | {"inverse_factor": factor}],
        archive=True, minute=34, member_count=2, **scope,
    )
    assert partial["status"] == "partial"
    evidence = export_at(visual, args, f"{basis}T17:40+08:00")
    [latest] = evidence["subpool_observations"][-1]["members"]
    assert type(latest["inverse_factor"]) is type(factor)
    candidates = evidence["classes"][name]["drilldown_candidates"]
    assert [row["instrument_id"] for row in candidates] == expected


@pytest.mark.parametrize("kind", ["subpool", "series"])
@pytest.mark.parametrize(
    "change", ["withdrawal", "foreign_manifest", "foreign_identity"],
)
def test_child_candidate_follows_its_own_manifest(visual, tmp_path, kind, change):
    state = {}
    basis = "2026-12-14"
    market = "HK" if kind == "subpool" else "CN"
    name = "港股" if kind == "subpool" else "股指期权"
    parent = group(name, market=market, data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    child_type = "industry" if kind == "subpool" else "option_series"
    manifest = [
        member(child, name=child, market=market, instrument_type=child_type,
               data_date=basis, signals=["温转热"], temperature="热")
        for child in ("A", "B")
    ]
    manifest_read = member_read(
        visual, state, args, name, manifest, archive=True, class_version="v2",
        **({"subpool_directory": True} if kind == "subpool" else {}),
    )
    pending_key = "pending_subpools" if kind == "subpool" else "pending_series"
    assert manifest_read[pending_key] == ["A", "B"]
    for minute, child in enumerate(("A", "B"), 33):
        leaf = member(
            f"{child}-leaf", market=market, data_date=basis, signals=["温转热"],
            instrument_type="stock" if kind == "subpool" else "option",
            detail_source=f"detail/{child}-leaf",
        )
        if kind == "series":
            leaf["expiry_group"] = "2027年03月"
        scan = member_read(
            visual, state, args, name, [leaf], archive=True, minute=minute,
            class_version="v2", page=f"{kind}_components",
            **{kind: child, f"{kind}_identity": [market, child_type, child]},
            **({"expiry_groups": [{"name": "2027年03月", "count": 1}]}
               if kind == "series" else {}),
        )
    assert scan["complete"] is True
    before = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    assert {row["instrument_id"] for row in before["drilldown_candidates"]} == {
        "A-leaf", "B-leaf",
    }

    path = pool_path(args)
    pool = read_pool_fixture(path)
    if change == "withdrawal":
        bucket = "member_observations"
        [original] = pool[bucket]
        replacement = manifest[0] | {"removed": True}
        scope = {}
        expected = {"B-leaf"}
    else:
        bucket = f"{kind}_observations"
        [original] = [entry for entry in pool[bucket] if entry[kind] == "A"]
        replacement = original["members"][0] | {"removed": True}
        scope = (
            {"manifest_observed_at": f"{basis}T17:33:00+08:00"}
            if change == "foreign_manifest"
            else {f"{kind}_identity": [market, child_type, "other-A"]}
        )
        expected = {"A-leaf", "B-leaf"}
    pool[bucket].append(original | scope | {
        "members": [replacement], "complete": False,
        "observed_at": f"{basis}T17:43:00+08:00",
    })
    write_pool_fixture(path, pool)
    exported = export_at(visual, args, f"{basis}T17:45+08:00")
    assert exported[bucket][-1]["members"][0]["removed"] is True
    assert {
        row["instrument_id"]
        for row in exported["classes"][name]["drilldown_candidates"]
    } == expected


@pytest.mark.parametrize("composite", ["complete", "partial", "stale", "untyped"])
def test_ready_composite_opens_beside_independently_flashing_class(
    visual, tmp_path, composite,
):
    basis = "2026-12-14"
    name = "商品期货"
    cutoff = f"{basis}T18:00+08:00"
    row_date = "2026-12-12" if composite == "stale" else basis
    row = group(name, market=None, data_date=row_date, strength=17, temperature="凉")
    if composite == "untyped":
        del row["market"]
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [
            group("港股", market="HK", data_date=basis, strength=50),
            row,
            group("A股", market="CN", data_date=basis, indicator="flashing_yellow"),
        ]}},
    }
    pool = write_private_json(tmp_path / "visual-pool.json", {
        "member_observations": [{
            "group": name, "row_date": row_date, "observed_at": cutoff,
            "complete": composite != "partial",
        }],
    })
    wave = wave_readiness(
        "2026-12-15", (projection, {}, {"cutoff": cutoff}),
        visual.instant(cutoff), [pool],
    )
    expected_waiting = [name, "A股"] if composite == "stale" else ["A股"]
    assert wave["waiting_classes"] == expected_waiting
    assert wave_allows_class(wave, "A股") is False
    if composite == "complete":
        assert wave["ready_classes"] == ["港股", name]
        assert wave_allows_class(wave, name) is True
        assert wave_allows_class(wave, "港股") is True
    else:
        assert wave["ready_classes"] == ["港股"]
        pending = [name] if composite == "partial" else []
        assert wave["pending_drill_classes"] == pending
        assert wave_allows_class(wave, name) is False


@pytest.mark.parametrize(("market", "code", "kind", "extra"), [
    ("HK", "7376.HK", "stock", {}),
    ("HK", "7399.HK", "stock", {}),
    ("HK", "07376", "stock", {}),
    ("HK", "07399", "stock", {}),
    ("HK", "HK.07376", "stock", {}),
    ("HK", "HK.07399", "stock", {}),
    ("HK", "7376", "stock", {}),
    ("HK", "7399", "stock", {}),
    ("CRYPTO", "BTC", "spot", {"currency": ""}),
    ("CRYPTO", "BTC", "spot", {"currency": 123}),
])
def test_conflicting_direct_channel_evidence_is_read_only(
    visual, tmp_path, broker_calls, market, code, kind, extra,
):
    state = {}
    basis = "2026-12-14"
    name = "港股" if market == "HK" else "加密币"
    parent = group(name, market=market, data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    hit = member(
        code, market=market, instrument_type=kind, data_date=basis,
        signals=["温转热"], **extra,
    ) | {"code": code}
    live = member_read(
        visual, state, args, name, [hit], archive=True, class_version="v2",
    )
    exported = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    for result in (live, exported):
        [candidate] = result["drilldown_candidates"]
        assert candidate["channel"] == "read_only"
        assert candidate["action"] == "observe_long"
        if extra:
            [observed] = result["members"]
            assert observed["currency"] == extra["currency"]
            assert candidate["reason"] == "unsupported_crypto_quote_read_only"
    assert broker_calls == []


@pytest.mark.parametrize(
    ("market", "code", "kind", "flags", "expected"),
    [
        (
            "HK", "0700.HK", "stock", {},
            ("read_only", "read_only", "observe_short", "short_route_unsupported"),
        ),
        (
            "HK", "2800.HK", "ETF", {"leveraged": False},
            ("read_only", "read_only", "observe_short", "short_route_unsupported"),
        ),
        (
            "US", "NVDA", "stock", {},
            (
                "futu_simulate", "connected_paper", "open_short",
                "connected_equity_or_1x_etf",
            ),
        ),
    ],
    ids=["hk-stock", "hk-1x-etf", "us-stock"],
)
def test_direct_short_candidate_channels(
    visual, tmp_path, broker_calls, market, code, kind, flags, expected,
):
    state = {}
    basis = "2026-12-14"
    name = "港股" if market == "HK" else "美股"
    parent = group(
        name, market=market, data_date=basis, temperature="凉",
        strength=15, version="v2",
    )
    args = open_visual_class(visual, tmp_path, state, parent)
    hit = member(
        code, market=market, instrument_type=kind, data_date=basis,
        strength=15, signals=["凉转寒"], **flags,
    ) | {"code": code}
    classified = classify_candidate_channel(hit, group=name, direction="short")
    live = member_read(
        visual, state, args, name, [hit], class_version="v2", archive=True,
    )
    replay = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    assert live["complete"] is replay["complete"] is True
    [live_candidate] = live["drilldown_candidates"]
    [replay_candidate] = replay["drilldown_candidates"]
    fields = ("channel", "execution_mode", "action", "reason")
    for candidate in (classified, live_candidate, replay_candidate):
        assert tuple(candidate[field] for field in fields) == expected
    assert broker_calls == []


@pytest.mark.parametrize(
    "subpool_market", ["HK", "US", None], ids=["exact", "wrong", "missing"],
)
def test_hk_inverse_requires_exact_verified_subpool_identity(
    visual, tmp_path, broker_calls, subpool_market,
):
    state = {}
    basis = "2026-12-14"
    name, inverse = "香港ETF", "香港反向做空ETF"
    parent = group(
        name, market="HK", data_date=basis, temperature="凉", strength=15, version="v2",
    )
    args = open_visual_class(visual, tmp_path, state, parent)
    directory = member(
        inverse, name=inverse, market=subpool_market or "HK",
        instrument_type="etf_group", data_date=basis, strength=100,
        temperature="热", inverse_proxy=True,
    )
    manifest = member_read(
        visual, state, args, name, [directory], archive=True, class_version="v2",
        subpool_directory=True,
    )
    assert manifest["pending_subpools"] == [inverse]
    hit = member(
        "7376.HK", market="HK", data_date=basis, signals=["温转热"],
        detail_source="detail/7376", inverse_proxy=True, inverse_factor=-1,
    ) | {"code": "7376.HK"}
    live = member_read(
        visual, state, args, name, [hit], archive=True, minute=33, class_version="v2",
        page="subpool_components", subpool=inverse,
        **({"subpool_identity": [subpool_market, "etf_group", inverse]}
           if subpool_market else {}),
    )
    exported = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    if subpool_market is None:
        candidate = classify_candidate_channel(
            hit, group=name, direction="inverse_long", subpool=inverse,
            proxy_mode="inverse_long",
        )
        assert candidate["channel"] == "read_only"
        assert live == {"status": "unverified", "complete": False}
        assert exported["drilldown_candidates"] == []
    else:
        expected = "futu_simulate" if subpool_market == "HK" else "read_only"
        for result in (live, exported):
            [candidate] = result["drilldown_candidates"]
            assert candidate["channel"] == expected
            if subpool_market == "HK":
                assert (
                    candidate["execution_mode"], candidate["action"],
                    candidate["reason"],
                ) == (
                    "connected_paper", "open_long", "approved_hk_inverse_etf_proxy",
                )
    assert broker_calls == []


@pytest.mark.parametrize(("report_day", "latest", "row_date", "current"), [
    ("2026-12-15", "2026-12-14", "2026-12-12", False),
    ("2026-11-27", "2026-11-26", "2026-11-25", False),
    ("2026-11-27", "2026-11-26", "2026-11-26", True),
], ids=["stale", "older-holiday-target", "latest-holiday-target"])
def test_composite_wave_requires_latest_target_with_only_ready_sibling(
    visual, tmp_path, report_day, latest, row_date, current,
):
    name = "商品期货"
    cutoff = f"{latest}T18:00+08:00"
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [
            group("港股", market="HK", data_date=latest, strength=50),
            group(name, market=None, data_date=row_date, strength=17, temperature="凉"),
        ]}},
    }
    pool = write_private_json(tmp_path / "visual-pool.json", {
        "member_observations": [{
            "group": name, "row_date": row_date, "observed_at": cutoff,
            "complete": True,
        }],
    })
    wave = wave_readiness(
        report_day, (projection, {}, {"cutoff": cutoff}),
        visual.instant(cutoff), [pool],
    )
    assert wave["ready_classes"] == (["港股", name] if current else ["港股"])
    assert wave["waiting_classes"] == ([] if current else [name])
    assert wave_allows_class(wave, "港股") is True
    assert wave_allows_class(wave, name) is current


def test_partial_scans_merge_aliases_across_member_buckets(visual, tmp_path):
    state = {}
    basis = "2026-12-14"
    name = "美股"
    parent = group(name, market="US", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    etf = member(
        "ONE", market="US", instrument_type="ETF", data_date=basis,
        name="合成美国宽基ETF", leveraged=False, signals=["温转热"],
    )
    stock = member(
        "ABC", market="US", instrument_type="stock", data_date=basis,
        signals=["温转热"],
    )
    first = member_read(
        visual, state, args, name, [etf, stock], class_version="v2",
        archive=True, member_count=3,
    )
    assert first["status"] == "partial"
    second = member_read(
        visual, state, args, name,
        [etf | {"instrument_type": "etf", "data_date": "2026-12-11"}],
        class_version="v2", archive=True, member_count=3, minute=33,
    )
    assert second["status"] == "partial"
    assert [row["instrument_id"] for row in second["stale_members"]] == ["ONE"]
    exported = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    assert exported["complete"] is False
    assert [row["instrument_id"] for row in exported["members"]] == ["ABC"]
    assert [row["instrument_id"] for row in exported["stale_members"]] == ["ONE"]
    assert [row["instrument_id"] for row in exported["drilldown_candidates"]] == ["ABC"]


def test_partial_directory_revokes_only_withdrawn_subpool_live(visual, tmp_path):
    state = {}
    basis = "2026-12-14"
    name = "港股"
    parent = group(name, market="HK", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    directory = [
        member(child, name=child, market="HK", instrument_type="industry",
               data_date=basis, temperature="热")
        for child in ("A", "B")
    ]
    manifest = member_read(
        visual, state, args, name, directory, class_version="v2", archive=True,
        subpool_directory=True,
    )
    assert manifest["status"] == "subpools_pending"
    assert manifest["pending_subpools"] == ["A", "B"]
    partial = member_read(
        visual, state, args, name, [directory[0] | {"removed": True}],
        class_version="v2", archive=True, subpool_directory=True,
        member_count=2, minute=33,
    )
    assert partial["status"] == "partial" and partial["complete"] is False
    assert partial["pending_subpools"] == ["B"]
    hit = member(
        "0700.HK", market="HK", instrument_type="stock", data_date=basis,
        signals=["温转热"], detail_source="detail/0700.HK",
    )

    def read_child(child, minute):
        return member_read(
            visual, state, args, name, [hit], class_version="v2", archive=True,
            page="subpool_components", subpool=child, minute=minute,
            subpool_identity=["HK", "industry", child],
        )

    assert read_child("A", 34) == {"status": "unverified", "complete": False}
    surviving = read_child("B", 35)
    assert surviving["complete"] is True
    assert surviving["drilldown_candidates"][0]["instrument_id"] == "0700.HK"


def test_partial_directory_proxy_flag_removal_revokes_inverse_export(visual, tmp_path):
    state = {}
    basis = "2026-12-14"
    name, inverse = "香港ETF", "香港反向做空ETF"
    parent = group(
        name, market="HK", data_date=basis, temperature="凉", strength=15, version="v2",
    )
    args = open_visual_class(visual, tmp_path, state, parent)
    inverse_row = member(
        inverse, name=inverse, market="HK", instrument_type="etf_group",
        data_date=basis, temperature="热", strength=100, inverse_proxy=True,
    )
    sibling = member(
        "B", name="B", market="HK", instrument_type="industry",
        data_date=basis, temperature="凉", strength=15,
    )
    first = member_read(
        visual, state, args, name, [inverse_row, sibling], class_version="v2",
        archive=True, subpool_directory=True,
    )
    assert first["pending_subpools"] == [inverse, "B"]
    hit = member(
        "7376.HK", market="HK", data_date=basis, signals=["温转热"],
        detail_source="detail/7376", inverse_proxy=True, inverse_factor=-1,
    ) | {"code": "7376.HK"}
    leaf = member_read(
        visual, state, args, name, [hit], class_version="v2", archive=True,
        page="subpool_components", subpool=inverse, minute=33,
        subpool_identity=["HK", "etf_group", inverse],
    )
    assert leaf["drilldown_candidates"][0]["channel"] == "futu_simulate"
    before = export_at(visual, args, f"{basis}T17:33:30+08:00")["classes"][name]
    assert [
        row["instrument_id"] for row in before["drilldown_candidates"]
    ] == ["7376.HK"]
    update = member_read(
        visual, state, args, name, [inverse_row | {"inverse_proxy": False}],
        class_version="v2", archive=True, subpool_directory=True,
        member_count=2, minute=34,
    )
    assert update["status"] == "partial"
    after = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    assert after["drilldown_candidates"] == []


@pytest.mark.parametrize(
    ("kind", "refresh", "expansion"),
    [
        ("subpool", False, None),
        ("series", False, None),
        ("series", True, None),
        ("subpool", True, None),
        ("subpool", False, "new-name"),
        ("series", False, "new-name"),
        ("series", False, "same-name"),
        ("subpool", False, "same-name"),
        ("subpool", False, "returning"),
        ("series", False, "returning"),
        ("series", False, "clear-wrapper"),
        ("series", False, "clear-wrapper-after-leaf"),
    ],
    ids=[
        "subpool", "series", "series-refresh", "subpool-refresh",
        "subpool-expansion", "series-expansion", "series-name-conflict",
        "subpool-name-conflict", "subpool-returning", "series-returning",
        "clear-series-wrapper", "clear-series-wrapper-after-leaf",
    ],
)
def test_partial_manifest_withdrawal_completes_surviving_child(
    visual, tmp_path, kind, refresh, expansion,
):
    state = {}
    basis = "2026-12-14"
    is_directory = kind == "subpool"
    market = "HK" if is_directory else "CN"
    child_type = "industry" if is_directory else "option_series"
    name = "港股" if is_directory else "股指期权"
    parent = group(name, market=market, data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    directory_fields = {"subpool_directory": True} if is_directory else {}
    manifest = [
        member(child, name=child, market=market, instrument_type=child_type,
               data_date=basis, signals=["温转热"], temperature="热")
        for child in ("A", "B")
    ]
    clear_wrapper = expansion in ("clear-wrapper", "clear-wrapper-after-leaf")
    if clear_wrapper:
        manifest[0].update(instrument_type="stock", requires_series_drilldown=True)
    new_child = manifest[1] | {"name": "C", "instrument_id": "C"}
    pending = f"pending_{'subpools' if is_directory else 'series'}"
    first = member_read(
        visual, state, args, name, manifest, archive=True, class_version="v2",
        **directory_fields,
    )
    assert first[pending] == ["A", "B"]

    def read_child(child, minute):
        hit = member(
            f"{child}-leaf", market=market, data_date=basis, signals=["温转热"],
            instrument_type="stock" if is_directory else "option",
            detail_source=f"detail/{child}-leaf",
        )
        leaf_fields = {}
        if not is_directory:
            hit["expiry_group"] = "2027年03月"
            leaf_fields["expiry_groups"] = [{"name": "2027年03月", "count": 1}]
        identity_type = "stock" if clear_wrapper and child == "A" else child_type
        return member_read(
            visual, state, args, name, [hit], archive=True, minute=minute,
            class_version="v2", page=f"{kind}_components",
            **{kind: child, f"{kind}_identity": [market, identity_type, child]},
            **leaf_fields,
        )

    if is_directory or expansion == "clear-wrapper-after-leaf":
        earlier = read_child("A", 33)
        assert earlier["drilldown_candidates"][0]["instrument_id"] == "A-leaf"
    expanded = expansion is not None and not clear_wrapper
    changed = (
        {"requires_series_drilldown": False} if clear_wrapper else {"removed": True}
    )
    partial_rows = [manifest[0] | changed]
    if expansion == "same-name":
        partial_rows.extend([new_child | {"name": "B"}, manifest[1]])
    elif expansion == "new-name":
        partial_rows.append(new_child)
    partial = member_read(
        visual, state, args, name, partial_rows, archive=True, class_version="v2",
        member_count=len(partial_rows) + 1, minute=34,
        **directory_fields,
    )
    rejected = read_child("A", 35)
    if expansion == "returning":
        returning = member_read(
            visual, state, args, name, [manifest[0]], archive=True, class_version="v2",
            member_count=2, minute=36, **directory_fields,
        )
        assert returning["complete"] is False and returning[pending] == ["B"]
    if refresh:
        # A subsequent full reading with the reduced roster is a new manifest.
        refreshed = member_read(
            visual, state, args, name, [manifest[1]], archive=True,
            class_version="v2", minute=36,
            **directory_fields,
        )
        assert refreshed[pending] == ["B"]
    live = read_child("B", 37)
    cutoff = f"{basis}T17:40+08:00"
    evidence = export_at(visual, args, cutoff)
    if refresh:
        [leaf] = [record for record in evidence[f"{kind}_observations"]
                  if record[kind] == "B"]
        assert leaf["manifest_observed_at"] == f"{basis}T17:36:00+08:00"
    exported = evidence["classes"][name]
    projection = {
        "board_version": cutoff, "collection": {"parent_board": {"groups": [parent]}},
    }
    exported_path = write_private_json(tmp_path / "exported-pool.json", evidence)
    waves = [
        wave_readiness(
            args.day, (projection, {}, {"cutoff": cutoff}),
            visual.instant(cutoff), [path],
        )
        for path in (pool_path(args), exported_path)
    ]

    assert rejected == {"status": "unverified", "complete": False}
    assert partial["status"] == "partial" and partial[pending] == ["B"]
    ambiguous_subpool = is_directory and expansion == "same-name"
    exported_hits = [] if ambiguous_subpool else ["B-leaf"]
    for result, expected_hits in ((live, ["B-leaf"]), (exported, exported_hits)):
        assert result["complete"] is (not expanded)
        assert result.get(pending, []) == []
        assert [
            candidate["instrument_id"] for candidate in result["drilldown_candidates"]
        ] == expected_hits
    if is_directory:
        coverage = exported["subpool_coverage"]
        expected_subpools = [] if ambiguous_subpool else ["B"]
        assert coverage["required_subpools"] == expected_subpools
        assert coverage["completed_subpools"] == expected_subpools
        assert coverage["pending_subpools"] == coverage["inverse_proxy_hits"] == []
        assert [
            hit["instrument_id"] for hit in coverage["direct_hits"]
        ] == exported_hits
        assert coverage["zero_hit_complete"] is False
    for wave in waves:
        assert wave["ready_classes"] == ([] if expanded else [name])
        assert wave["pending_drill_classes"] == ([name] if expanded else [])
        assert wave_allows_class(wave, name) is (not expanded)
    if ambiguous_subpool:
        [observation] = [scan for scan in evidence["member_observations"]
                         if not scan["complete"]]
        assert observation["ambiguous_subpool_names"] == ["B"]
    if expanded:
        other = manifest[0] if expansion == "returning" else new_child
        confirmed = member_read(
            visual, state, args, name, [manifest[1], other], archive=True,
            class_version="v2", minute=41, **directory_fields,
        )
        other_name = other["name"]
        assert confirmed[pending] == ["B", other_name]
        assert read_child("B", 42)[pending] == [other_name]
        assert read_child(other_name, 43)["complete"] is True
        cutoff = f"{basis}T17:45+08:00"
        exported = export_at(visual, args, cutoff)["classes"][name]
        assert exported["complete"] is True
        assert [
            candidate["instrument_id"] for candidate in exported["drilldown_candidates"]
        ] == ["B-leaf", f"{other_name}-leaf"]
        wave = wave_readiness(
            args.day, (projection, {}, {"cutoff": cutoff}),
            visual.instant(cutoff), [pool_path(args)],
        )
        assert wave["ready_classes"] == [name]
        assert wave["pending_drill_classes"] == []
        assert wave_allows_class(wave, name) is True



@pytest.mark.parametrize("row_date", ["2026-12-11", "2026-12-13"])
def test_composite_wave_and_entry_use_verified_frozen_targets(
    visual, tmp_path, row_date,
):
    report_day, hk_target = "2026-12-14", "2026-12-11"
    cutoff = "2026-12-13T18:00+08:00"
    name = "跨市场组合"
    calendar = builtin_applicability(report_day)
    assert calendar["targets"]["HK"] == hk_target
    parent = group(name, market=None, data_date=row_date, temperature="热")
    projection = {
        "date": report_day, "selection_mode": "threshold-v1",
        "board_version": cutoff,
        "collection": {
            "targets": {"HK": hk_target},
            "target_evidence": {"HK": calendar["target_evidence"]["HK"]},
            "parent_board": {
                "state": "verified", "source": "board", "version": cutoff,
                "groups": [parent],
            },
        },
    }
    path = write_private_json(tmp_path / "visual-pool.json", {
        "member_observations": [{
            "group": name, "row_date": row_date, "observed_at": cutoff,
            "complete": True,
        }],
    })
    entry = {
        "group": name, "market": "HK", "target_day": hk_target, "direction": "long",
    }
    wave = wave_readiness(
        report_day, (projection, {}, {"cutoff": cutoff}),
        visual.instant(cutoff), [path],
    )
    current = row_date == hk_target
    assert parent_class_entry_gap(projection, entry) == (
        None if current else "parent_market_data_unverified"
    )
    assert wave["ready_classes"] == ([name] if current else [])
    assert wave["waiting_classes"] == ([] if current else [name])
    assert wave_allows_class(wave, name) is current


@pytest.mark.parametrize("explicit", [False, True], ids=["legacy", "empty-targets"])
def test_composite_wave_distinguishes_empty_frozen_targets(visual, tmp_path, explicit):
    report_day, basis = "2026-12-15", "2026-12-14"
    cutoff = f"{basis}T17:40+08:00"
    name = "跨市场组合"
    parent = group(name, market=None, data_date=basis, temperature="热")
    collection = {"parent_board": {
        "state": "verified", "source": "board", "version": cutoff, "groups": [parent],
    }}
    if explicit:
        collection["targets"] = {}
    projection = {
        "date": report_day, "selection_mode": "threshold-v1",
        "board_version": cutoff, "collection": collection,
    }
    path = write_private_json(tmp_path / "visual-pool.json", {
        "member_observations": [{
            "group": name, "row_date": basis, "observed_at": cutoff, "complete": True,
        }],
    })
    wave = wave_readiness(
        report_day, (projection, {}, {"cutoff": cutoff}),
        visual.instant(cutoff), [path],
    )
    assert wave["ready_classes"] == ([] if explicit else [name])
    assert wave["waiting_classes"] == ([name] if explicit else [])
    assert wave_allows_class(wave, name) is (not explicit)
    if explicit:
        entry = {
            "group": name, "market": "HK", "target_day": basis, "direction": "long",
        }
        assert parent_class_entry_gap(projection, entry) == "market_calendar_unverified"


@pytest.mark.parametrize(
    ("report_day", "basis", "bucket", "is_directory", "board_target"),
    [
        ("2026-12-15", "2026-12-14", "stale_members", True, None),
        ("2026-12-09", "2026-12-08", "missing_date_proof_members", True, None),
        ("2026-12-15", "2026-12-14", "stale_members", False, None),
        ("2026-12-15", "2026-12-14", "missing_date_proof_members", False, None),
        ("2026-12-15", "2026-12-14", "members", False, None),
        ("2026-12-14", "2026-12-11", "missing_date_proof_members", False, "2026-12-13"),
        ("2026-12-14", "2026-12-11", "missing_date_proof_members", True, "2026-12-13"),
    ],
    ids=[
        "expired-hk", "conflicting-cn-aliases", "expired-option-series",
        "unmapped-series-no-detail", "unmapped-series-with-detail",
        "legacy-board-lagging-series", "legacy-board-lagging-subpool",
    ],
)
def test_wave_directory_readiness_matches_raw_and_exported_pool(
    visual, tmp_path, report_day, basis, bucket, is_directory, board_target,
):
    state = {}
    name, sibling = "跨市场目录", "港股"
    stale = bucket == "stale_members"
    needs_contracts = bucket == "members"
    ready = stale or (not is_directory and not needs_contracts)
    calendar = builtin_applicability(report_day)
    applicability = {
        "targets": {"HK": basis, "CN": None},
        "target_evidence": {
            "HK": calendar["target_evidence"]["HK"], "CN": {"state": "unknown"},
        },
    }
    if board_target:
        applicability["targets"].pop("CN")
        applicability["target_evidence"].pop("CN")
    rows = [
        group(name, market=None, data_date=basis, temperature="热", version="v2"),
        group(sibling, market="HK", data_date=basis, temperature="热", version="v2"),
    ]
    observed_day = board_target or basis
    first = replay_args(tmp_path, "16", day=report_day, observed_day=observed_day)
    args = replay_args(tmp_path, "17", day=report_day, observed_day=observed_day)
    board_read(
        visual, state, first, [row | {"version": "v1"} for row in rows],
        applicability=applicability, archive=True,
    )
    assert board_read(
        visual, state, args, rows, applicability=applicability, archive=True,
    )["candidates"] == [name, sibling]
    directory = member(
        "子池", name="子池", market="HK", data_date=basis,
        instrument_type="etf_group" if is_directory else "option_series",
        signals=[] if is_directory else ["温转热"],
        strength=90 if stale else 50, temperature="热" if stale else "平",
    )
    member_read(
        visual, state, args, name, [directory], archive=True, class_version="v2",
        **({"subpool_directory": True} if is_directory else {}),
    )
    assert member_read(
        visual, state, args, sibling, [member("0700.HK", market="HK", data_date=basis)],
        archive=True, class_version="v2",
    )["complete"]
    raw_path = pool_path(args)
    pool = read_pool_fixture(raw_path)
    [scan] = [scan for scan in pool["member_observations"] if scan["group"] == name]
    assert scan["complete"] is True
    if board_target:
        scan["members"][0].update(market="JP", detail_source="detail/jp-directory-row")
        scan["member_targets"]["BOARD"] = board_target
        scan.pop("lagging_composite", None)
        pool["board_observations"][-1]["member_targets"]["BOARD"] = board_target
    elif stale:
        scan["members"][0]["data_date"] = "2026-12-11"
    elif is_directory:
        scan["members"][0]["market"] = "CN"
        scan["member_targets"]["SH"] = basis
        pool["board_observations"][-1]["member_targets"]["SH"] = basis
    else:
        scan["members"][0]["market"] = "JP"
        if needs_contracts:
            scan["members"][0].update(
                detail_source="detail/jp-series", strength=85, temperature="热",
            )
    write_pool_fixture(raw_path, pool)
    cutoff = f"{observed_day}T17:40+08:00"
    evidence = export_at(visual, args, cutoff)
    exported = evidence["classes"][name]
    assert [row["instrument_id"] for row in exported[bucket]] == ["子池"]
    if is_directory:
        assert exported["subpool_coverage"]["required_subpools"] == []
    else:
        expected_pending = ["子池"] if needs_contracts else []
        assert exported.get("pending_series", []) == expected_pending
    assert exported["complete"] is ready
    export_path = write_private_json(tmp_path / "exported-pool.json", evidence)
    projection = {
        "board_version": cutoff, "collection": {"parent_board": {"groups": rows}},
    }
    if board_target:
        projection["collection"].update(applicability)
    waves = [
        wave_readiness(
            report_day, (projection, {}, {"cutoff": cutoff}),
            visual.instant(f"{observed_day}T18:30+08:00"), [path],
        )
        for path in (raw_path, export_path)
    ]
    assert waves[0] == waves[1]
    wave = waves[0]
    assert wave["ready_classes"] == ([name, sibling] if ready else [sibling])
    assert wave["waiting_classes"] == []
    assert wave["pending_drill_classes"] == ([] if ready else [name])
    for result in waves:
        assert wave_allows_class(result, name) is ready
        assert wave_allows_class(result, sibling) is True


def test_wave_blocks_early_empty_cffex_pages_in_raw_and_exported_pool(visual, tmp_path):
    basis, day = "2026-12-14", "2026-12-15"
    args = replay_args(tmp_path, "17")
    parents = [
        group(name, market="CFFEX", version="v1", data_date=basis, temperature="热")
        for name in ("中国国债期货", "股指期货")
    ]
    cutoff = f"{basis}T18:10+08:00"
    projection = {"board_version": cutoff, "collection": {
        "parent_board": {"groups": parents},
    }}
    for phase, stamps in (("early", ("15:05", "14:55")), ("close", ("15:15", "15:00"))):
        args = replay_args(tmp_path / phase, "17")
        state = {}
        board_read(
            visual, state, args, parents, applicability=builtin_applicability(day),
            archive=True,
        )
        for parent, stamp in zip(parents, stamps, strict=True):
            live = member_read(
                visual, state, args, parent["name"], [], archive=True,
                class_version="v1", page_timestamp=f"{basis}T{stamp}+08:00",
            )
            assert live["raw_complete"] is True and live["members"] == []
        raw_path = pool_path(args)
        exported = export_at(visual, args, cutoff)
        export_path = write_private_json(raw_path.parent / "export.json", exported)
        ready = phase == "close"
        for pool in (read_pool_fixture(raw_path), exported):
            for scan in pool["member_observations"]:
                assert scan["raw_complete"] is True and scan["complete"] is ready
        for path in (raw_path, export_path):
            wave = wave_readiness(
                day, (projection, {}, {"cutoff": cutoff}),
                visual.instant(f"{basis}T18:30+08:00"), [path],
            )
            assert all(wave_allows_class(wave, row["name"]) is ready for row in parents)


def test_wave_blocks_unproven_close_floor_in_raw_and_exported_pool(visual, tmp_path):
    basis, day = "2026-12-14", "2026-12-15"
    args = replay_args(tmp_path, "17")
    day_dir = pool_path(args).parent
    frames = day_dir / "frames"
    frames.mkdir(mode=0o700, parents=True)
    frame = frame_record(frames, "wave.png", b"fixture", f"{basis}T17:30+08:00")
    frame["path"] = f'frames/{frame["path"]}'
    source = frame["path"]
    parents = [
        group(name, market="HK", version="v1", data_date=basis, temperature="热")
        | {"source": source}
        for name in ("收盘待核", "兄弟类")
    ]
    state = {}
    calendar = builtin_applicability(day)
    board_read(visual, state, args, parents, applicability=calendar, archive=True)
    for minute, parent, stamp in zip(
        (32, 33), parents, ("15:30", "16:30"), strict=True,
    ):
        result = member_read(
            visual, state, args, parent["name"], [
                member("0700.HK", market="HK", data_date=basis, source=source),
            ], minute=minute, archive=True, class_version="v1",
            page_timestamp=f"{basis}T{stamp}+08:00", source=source,
            tail_evidence=source,
        )
        assert result["raw_complete"] is True
    cutoff = f"{basis}T17:40+08:00"
    exported = export_at(visual, args, cutoff)
    raw = read_pool_fixture(pool_path(args))
    for pool in (raw, exported):
        scans = {row["group"]: row for row in pool["member_observations"]}
        assert scans["收盘待核"]["raw_complete"] is True
        assert scans["收盘待核"]["complete"] is False
        assert scans["兄弟类"]["complete"] is True
    frozen = {"board_version": cutoff, "collection": {
        "parent_board": {"groups": parents},
    }}
    identity = {
        "report_date": day, "revision": "v01", "source_release": "f" * 40,
        "cutoff": cutoff,
    }
    session = exported | identity | {
        "classes": {"兄弟类": exported["classes"]["兄弟类"]},
    }
    originals = identity | {"records": [frame]}
    selection = identity | {"source": {"commit": identity["source_release"]}}
    selection["sources"] = {}
    selection["source_sha256"] = {}
    revision = day_dir / "v01"
    revision.mkdir(mode=0o700)
    pair = (("visual-session", session), ("visual-originals", originals))
    for kind, document in pair:
        path = write_private_json(revision / f"{kind}.json", document)
        selection["sources"][kind] = path.name
        selection["source_sha256"][kind] = sha256(path.read_bytes()).hexdigest()
    assert list(verified_visual_classes(
        day_dir, selection, visual.instant(cutoff), parents,
    )) == ["兄弟类"]
    export_path = write_private_json(day_dir / "export.json", exported)
    for path in (pool_path(args), export_path):
        wave = wave_readiness(
            day, (frozen, selection, {"cutoff": cutoff}),
            visual.instant(f"{basis}T18:30+08:00"), [path],
        )
        assert not wave_allows_class(wave, "收盘待核")
        assert wave_allows_class(wave, "兄弟类")


@pytest.mark.parametrize(
    ("reverse", "future"),
    [(False, False), (True, False), (False, True)],
    ids=["upper-first", "lower-first", "future-alias"],
)
def test_same_scan_etf_aliases_quarantine_conflicting_identity(
    visual, tmp_path, reverse, future,
):
    state = {}
    basis = "2026-12-14"
    name = "美股"
    parent = group(name, market="US", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    etf = member(
        "ONE", market="US", instrument_type="ETF", data_date=basis,
        leveraged=not future, signals=["温转热"],
    )
    aliases = [etf, etf | {
        "instrument_type": "etf", "leveraged": future,
        "data_date": "2026-12-15" if future else basis,
    }]
    if reverse:
        aliases.reverse()
    stock = member(
        "ABC", market="US", instrument_type="stock", data_date=basis,
        signals=["温转热"],
    )
    live = member_read(
        visual, state, args, name, [*aliases, stock], archive=True, class_version="v2",
    )
    exported = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    for result in (live, exported):
        assert result["complete"] is False
        assert [row["instrument_id"] for row in result["members"]] == ["ABC"]
        assert [
            row["instrument_id"] for row in result["drilldown_candidates"]
        ] == ["ABC"]
        assert {row["instrument_id"] for row in result["stale_members"]} == {"ONE"}
        assert {
            row["status"] for row in result["stale_members"]
        } == {"conflicting_identity"}
    if future:
        [archived] = read_pool_fixture(pool_path(args))["member_observations"]
        [ordinary] = [
            row for row in archived["members"] if row["instrument_id"] == "ABC"
        ]
        assert "status" not in ordinary


@pytest.mark.parametrize("legacy", [False, True], ids=["later-scan", "legacy-pool"])
def test_alias_conflict_revokes_prior_hit_and_keeps_pool_readable(
    visual, tmp_path, legacy,
):
    state = {}
    basis = "2026-12-14"
    name, sibling = "美股", "港股"
    parents = [
        group(name, market="US", data_date=basis, temperature="热", version="v2"),
        group(sibling, market="HK", data_date=basis, temperature="热", version="v2"),
    ]
    first, args = replay_args(tmp_path, "16"), replay_args(tmp_path, "17")
    calendar = {"builtin": True}
    board_read(
        visual, state, first, [row | {"version": "v1"} for row in parents],
        applicability=calendar, archive=True,
    )
    assert board_read(
        visual, state, args, parents, applicability=calendar, archive=True,
    )["candidates"] == [name, sibling]
    # A second collector can have an in-flight observation before the first finishes.
    pending_state = deepcopy(state)
    etf = member(
        "ONE", market="US", instrument_type="ETF", data_date=basis,
        leveraged=False, signals=["温转热"],
    ) | {"code": "ONE", "name": "SPDR S&P 500 ETF Trust"}
    stock = member(
        "ABC", market="US", instrument_type="stock", data_date=basis,
        signals=["温转热"],
    )
    assert member_read(
        visual, state, args, sibling, [member("0700.HK", market="HK", data_date=basis)],
        class_version="v2", archive=True,
    )["complete"]
    first_scan = member_read(
        visual, state, args, name, [etf, stock], class_version="v2", archive=True,
    )
    assert first_scan["complete"] is True
    prior = export_at(visual, args, f"{basis}T17:32:30+08:00")["classes"][name]
    [prior_etf] = [row for row in prior["drilldown_candidates"]
                   if row["instrument_id"] == "ONE"]
    assert (prior_etf["channel"], prior_etf["action"]) == ("futu_simulate", "open_long")
    aliases = [etf | {"leveraged": True}, etf | {"instrument_type": "etf"}]

    if legacy:
        path = pool_path(args)
        pool = read_pool_fixture(path)
        [scan] = [scan for scan in pool["member_observations"] if scan["group"] == name]
        scan.update(members=[*aliases, stock], member_count=3)
        assert scan["complete"] is True
        write_pool_fixture(path, pool)
    else:
        later = member_read(
            visual, pending_state, args, name, aliases, class_version="v2",
            archive=True, minute=33,
        )
        assert later["complete"] is False

    evidence = export_at(visual, args, f"{basis}T17:40+08:00")
    exported = evidence["classes"][name]
    assert [row["instrument_id"] for row in exported["drilldown_candidates"]] == ["ABC"]
    assert evidence["classes"][sibling]["complete"] is True
    scan = next(
        scan for scan in reversed(evidence["member_observations"])
        if scan["group"] == name
    )
    assert scan["complete"] is False
    assert {row["instrument_type"] for row in scan["stale_members"]} == {"ETF", "etf"}
    assert all(
        row["instrument_id"] == "ONE" and row["status"] == "conflicting_identity"
        and row["applicable"] is False
        for row in scan["stale_members"]
    )
    expected_members = ["ABC"] if legacy else []
    assert [row["instrument_id"] for row in scan["members"]] == expected_members
    if legacy:
        assert exported["complete"] is False
        cutoff = f"{basis}T17:40+08:00"
        export_path = write_private_json(tmp_path / "exported-pool.json", evidence)
        projection = {
            "board_version": cutoff,
            "collection": {"parent_board": {"groups": parents}},
        }
        for wave_path in (path, export_path):
            wave = wave_readiness(
                args.day, (projection, {}, {"cutoff": cutoff}),
                visual.instant(f"{basis}T18:30+08:00"), [wave_path],
            )
            assert wave["pending_drill_classes"] == [name]
            assert wave["ready_classes"] == [sibling]
            assert wave_allows_class(wave, name) is False
            assert wave_allows_class(wave, sibling) is True
        args = replay_args(tmp_path, "18")
        board_read(visual, state, args, parents, applicability=calendar, archive=True)
        assert len(read_pool_fixture(path)["board_observations"]) == 3
        appended = export_at(visual, args, f"{basis}T18:40+08:00")
        assert appended["classes"][sibling]["complete"] is True


def test_later_identity_conflict_supersedes_unchanged_stock_fact(visual):
    basis, name = "2026-12-14", "美股"
    row = {"identity": "ABC", "market": "US", "instrument_type": "stock", "group": name}
    stock = member(
        "ABC", market="US", instrument_type="stock", data_date=basis,
        temperature="热", signals=["温转热"],
    )
    first_scan = {
        "group": name, "version": ["class", "v2"], "row_date": basis,
        "observed_at": f"{basis}T17:32+08:00", "complete": True, "members": [stock],
    }
    later_scan = first_scan | {
        "observed_at": f"{basis}T17:33+08:00", "complete": False, "members": [],
        "stale_members": [
            stock | {"status": "conflicting_identity", "applicable": False},
        ],
    }
    location = hourly_member_location("$.member_observations[0].members[0]")
    cutoff = visual.instant(f"{basis}T17:40+08:00")
    verify_hourly_member_scope(
        {"member_observations": [first_scan]}, location, row, stock, cutoff,
        field="current",
    )
    with pytest.raises(ValueError, match="own observation member was superseded"):
        verify_hourly_member_scope(
            {"member_observations": [first_scan, later_scan]}, location, row, stock,
            cutoff, field="current",
        )


@pytest.mark.parametrize("future", [False, True], ids=["current", "future-alias"])
def test_subpool_alias_conflict_is_retained_as_non_hit_evidence(
    visual, tmp_path, future,
):
    state = {}
    basis = "2026-12-14"
    name, child = "美股", "US ETFs"
    parent = group(name, market="US", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    directory = member(
        child, name=child, market="US", instrument_type="etf_group",
        data_date=basis, temperature="热",
    )
    assert member_read(
        visual, state, args, name, [directory], class_version="v2",
        subpool_directory=True, archive=True,
    )["pending_subpools"] == [child]
    etf = member(
        "ONE", market="US", instrument_type="ETF", data_date=basis,
        signals=["温转热"], detail_source="detail/ONE", leveraged=True,
    )
    stock = member(
        "ABC", market="US", instrument_type="stock", data_date=basis,
        signals=["温转热"], detail_source="detail/ABC",
    )
    alias = etf | {
        "instrument_type": "etf", "leveraged": False,
        "data_date": "2026-12-15" if future else basis,
    }
    hit = member_read(
        visual, state, args, name,
        [etf, alias, stock],
        class_version="v2", page="subpool_components", subpool=child,
        subpool_identity=["US", "etf_group", child], minute=33, archive=True,
    )
    [leaf] = export_at(
        visual, args, f"{basis}T17:40+08:00",
    )["subpool_observations"]
    for result in (hit, leaf):
        assert result["complete"] is False
        assert [row["instrument_id"] for row in result["members"]] == ["ABC"]
        aliases = result["stale_members"]
        expected_types = {"ETF"} if future else {"ETF", "etf"}
        assert {row["instrument_type"] for row in aliases} == expected_types
        assert all(
            row["instrument_id"] == "ONE" and row["status"] == "conflicting_identity"
            and row["applicable"] is False and row["hit"] is False
            for row in aliases
        )


def test_wave_rejects_legacy_subpool_leaf_with_conflicting_aliases(visual, tmp_path):
    state = {}
    basis = "2026-12-14"
    name, child, sibling = "美股", "US ETFs", "港股"
    parents = [
        group(name, market="US", data_date=basis, temperature="热", version="v2"),
        group(sibling, market="HK", data_date=basis, temperature="热", version="v2"),
    ]
    first, args = replay_args(tmp_path, "16"), replay_args(tmp_path, "17")
    calendar = {"builtin": True}
    board_read(
        visual, state, first, [row | {"version": "v1"} for row in parents],
        applicability=calendar, archive=True,
    )
    board_read(visual, state, args, parents, applicability=calendar, archive=True)
    directory = member(
        child, name=child, market="US", instrument_type="etf_group",
        data_date=basis, temperature="热",
    )
    assert member_read(
        visual, state, args, name, [directory], class_version="v2",
        subpool_directory=True, archive=True,
    )["pending_subpools"] == [child]
    assert member_read(
        visual, state, args, sibling, [member("0700.HK", market="HK", data_date=basis)],
        class_version="v2", archive=True,
    )["complete"]
    etf = member(
        "ONE", market="US", instrument_type="ETF", data_date=basis,
        signals=["温转热"], detail_source="detail/ONE", leveraged=False,
    )
    assert member_read(
        visual, state, args, name, [etf], class_version="v2", page="subpool_components",
        subpool=child, subpool_identity=["US", "etf_group", child],
        minute=33, archive=True,
    )["complete"]
    path = pool_path(args)
    pool = read_pool_fixture(path)
    [leaf] = pool["subpool_observations"]
    assert leaf["complete"] is True
    leaf["members"].append(leaf["members"][0] | {"instrument_type": "etf"})
    leaf["member_count"] = 2
    write_pool_fixture(path, pool)

    cutoff = f"{basis}T17:40+08:00"
    evidence = export_at(visual, args, cutoff)
    assert evidence["classes"][name]["complete"] is False
    exported_path = write_private_json(tmp_path / "exported-pool.json", evidence)
    projection = {
        "board_version": cutoff, "collection": {"parent_board": {"groups": parents}},
    }
    for wave_path in (path, exported_path):
        wave = wave_readiness(
            args.day, (projection, {}, {"cutoff": cutoff}),
            visual.instant(f"{basis}T18:30+08:00"), [wave_path],
        )
        assert wave["ready_classes"] == [sibling]
        assert wave["pending_drill_classes"] == [name]
        assert wave_allows_class(wave, name) is False
        assert wave_allows_class(wave, sibling) is True


def test_removed_subpool_and_replacement_name_keep_directory_pending(visual, tmp_path):
    state = {}
    basis, name = "2026-12-14", "港股"
    parent = group(name, market="HK", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    a, b = [
        member(child, name=child, market="HK", instrument_type="industry",
               data_date=basis, temperature="热")
        for child in ("A", "B")
    ]
    replacement = b | {"instrument_id": "C"}

    def directory(rows, minute, **proof):
        return member_read(
            visual, state, args, name, rows, class_version="v2", archive=True,
            minute=minute, subpool_directory=True, **proof,
        )

    def leaf(child, identity, minute):
        hit = member(
            f"{identity}-leaf", market="HK", instrument_type="stock", data_date=basis,
            signals=["温转热"], detail_source=f"detail/{identity}",
        )
        return member_read(
            visual, state, args, name, [hit], class_version="v2", archive=True,
            minute=minute, page="subpool_components", subpool=child,
            subpool_identity=["HK", "industry", identity],
        )

    assert directory([a, b], 32)["pending_subpools"] == ["A", "B"]
    assert leaf("B", "B", 33)["pending_subpools"] == ["A"]
    assert directory(
        [b | {"removed": True}, replacement], 34, member_count=3,
    )["complete"] is False
    live = leaf("A", "A", 35)
    cutoff = f"{basis}T17:40+08:00"
    evidence = export_at(visual, args, cutoff)
    assert live["complete"] is False
    pending = evidence["classes"][name]
    assert pending["complete"] is False
    assert [
        row["instrument_id"] for row in pending["drilldown_candidates"]
    ] == ["A-leaf"]
    coverage = pending["subpool_coverage"]
    assert [row["instrument_id"] for row in coverage["direct_hits"]] == ["A-leaf"]
    assert coverage["inverse_proxy_hits"] == []
    exported = write_private_json(tmp_path / "exported-pool.json", evidence)
    projection = {
        "board_version": cutoff, "collection": {"parent_board": {"groups": [parent]}},
    }
    for path in (pool_path(args), exported):
        wave = wave_readiness(
            args.day, (projection, {}, {"cutoff": cutoff}),
            visual.instant(cutoff), [path],
        )
        assert wave["pending_drill_classes"] == [name]
        assert wave_allows_class(wave, name) is False

    assert directory([a, replacement], 41)["pending_subpools"] == ["A", "B"]
    assert leaf("A", "A", 42)["pending_subpools"] == ["B"]
    assert leaf("B", "C", 43)["complete"] is True
    refreshed = export_at(visual, args, f"{basis}T17:45+08:00")["classes"][name]
    assert refreshed["complete"] is True
    assert [
        row["instrument_id"] for row in refreshed["drilldown_candidates"]
    ] == ["A-leaf", "C-leaf"]

    path = pool_path(args)
    pool = read_pool_fixture(path)
    [ambiguous_scan] = [
        scan for scan in pool["member_observations"]
        if "ambiguous_subpool_names" in scan
    ]
    ambiguous_scan["ambiguous_subpool_names"] = True
    write_pool_fixture(path, pool)
    legacy_evidence = export_at(visual, args, cutoff)
    legacy = legacy_evidence["classes"][name]
    assert legacy["complete"] is False
    assert legacy["drilldown_candidates"] == []
    assert legacy["subpool_coverage"]["direct_hits"] == []
    legacy_exported = write_private_json(
        tmp_path / "legacy-exported-pool.json", legacy_evidence,
    )
    for wave_path in (path, legacy_exported):
        wave = wave_readiness(
            args.day, (projection, {}, {"cutoff": cutoff}),
            visual.instant(cutoff), [wave_path],
        )
        assert wave["pending_drill_classes"] == [name]
        assert wave_allows_class(wave, name) is False


@pytest.mark.parametrize(
    "initially_dated", [False, True], ids=["date-filled", "date-omitted"],
)
def test_applicable_subpool_date_change_preserves_pending_leaf(
    visual, tmp_path, initially_dated,
):
    state = {}
    basis, name = "2026-12-14", "港股"
    parent = group(name, market="HK", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    subpool = member(
        "A", name="A", market="HK", instrument_type="industry",
        data_date=basis if initially_dated else None, temperature="热",
    )
    assert member_read(
        visual, state, args, name, [subpool], class_version="v2",
        subpool_directory=True, archive=True,
    )["pending_subpools"] == ["A"]
    reread = member_read(
        visual, state, args, name,
        [subpool | {"data_date": None if initially_dated else basis}],
        class_version="v2", subpool_directory=True, archive=True, minute=33,
        member_count=2,
    )
    assert reread["pending_subpools"] == ["A"]
    cutoff = f"{basis}T17:40+08:00"
    evidence = export_at(visual, args, cutoff)
    exported = evidence["classes"][name]
    assert exported["complete"] is False
    assert exported["pending_subpools"] == ["A"]
    assert exported["subpool_coverage"]["zero_hit_complete"] is False
    exported_path = write_private_json(tmp_path / "exported-pool.json", evidence)
    projection = {
        "board_version": cutoff, "collection": {"parent_board": {"groups": [parent]}},
    }
    for path in (pool_path(args), exported_path):
        wave = wave_readiness(
            args.day, (projection, {}, {"cutoff": cutoff}),
            visual.instant(cutoff), [path],
        )
        assert wave["pending_drill_classes"] == [name]
        assert wave_allows_class(wave, name) is False


def test_member_gaining_series_requirement_revokes_prior_direct_hit(visual, tmp_path):
    state = {}
    basis, name = "2026-12-14", "美股"
    parent = group(name, market="US", data_date=basis, temperature="热", version="v2")
    args = open_visual_class(visual, tmp_path, state, parent)
    pending_state = deepcopy(state)
    stock = member(
        "ABC", market="US", instrument_type="stock", data_date=basis,
        signals=["温转热"],
    ) | {"code": "ABC"}
    assert member_read(
        visual, state, args, name, [stock], class_version="v2", archive=True,
    )["complete"]
    before = export_at(visual, args, f"{basis}T17:32:30+08:00")["classes"][name]
    [candidate] = before["drilldown_candidates"]
    assert (candidate["channel"], candidate["action"]) == ("futu_simulate", "open_long")

    later = member_read(
        visual, pending_state, args, name,
        [stock | {"requires_series_drilldown": True}],
        class_version="v2", archive=True, minute=33, member_count=2,
    )
    assert later["complete"] is False
    after = export_at(visual, args, f"{basis}T17:40+08:00")["classes"][name]
    assert after["drilldown_candidates"] == []


@pytest.mark.parametrize(
    "case",
    [
        "hit",
        "zero",
        "incomplete",
        "pending-sibling",
        "old-btc",
        "other-marked",
    ],
)
def test_wave_readiness_btc_from_daily_json_group(tmp_path, case):
    from datetime import timedelta

    from test_paper_crypto_plan import (
        DATA_DAY,
        DAY,
        NOW,
        PlanningOpenD,
        bridge_plan,
        composite,
        daily_json_bridge_info,
        daily_json_btc_bridge,
        demo_http,
        market_rules,
        public_plan,
    )
    from test_paper_entry import save_bridge_fixture

    from trend_v3.collection_recovery import write_pool_record

    name = "Other crypto" if case == "other-marked" else "BTC"
    ready = case in {"hit", "zero", "pending-sibling", "other-marked"}
    candidate = case in {"hit", "pending-sibling"}
    fixture = daily_json_btc_bridge(
        tmp_path,
        name=name,
        marked=case != "old-btc",
        hit=candidate,
        coverage="pending" if case == "incomplete" else "complete",
    )
    root, _, revision, report, selection, _ = fixture
    parents = report["collection"]["parent_board"]["groups"]
    if case == "pending-sibling":
        parents.append(
            group(
                "港股",
                market="HK",
                data_date=DATA_DAY,
                strength=86,
                temperature="热",
                version="v2",
            )
        )
        report["long"] = [
            {
                "name": "港股",
                "coverage": {"state": "pending"},
                "direct": [],
                "searchable": [],
                "related": [],
            }
        ]
        report["collection"]["targets"]["HK"] = DATA_DAY
        save_bridge_fixture(revision, report, selection)
    evidence = root / "reports/_evidence"
    pool = evidence / DAY / "pool"
    for version, offset in (("v1", 10), ("v2", 5)):
        observed = (NOW - timedelta(minutes=offset)).isoformat()
        write_pool_record(
            pool,
            DAY,
            "board_observations",
            {
                "page_timestamp": observed,
                "observed_at": observed,
                "complete": True,
                "page_indicator": "green",
                "rows": [
                    row | {"version": version, "source": "fixture/board-row"}
                    for row in parents
                ],
            },
        )
    info = daily_json_bridge_info(revision)
    readiness = wave_readiness(DAY, (report, selection, info), NOW, [pool])
    assert (name in readiness["ready_classes"]) is ready
    expected_pending = (
        ["港股"] if case == "pending-sibling" else [] if ready else [name]
    )
    assert readiness["pending_drill_classes"] == expected_pending
    assert wave_allows_class(readiness, name) is ready
    if not ready:
        return
    sdk, http = PlanningOpenD(), demo_http()
    http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"].append(
        market_rules("RSR", "1", "1", "5", maximum="100000"),
    )
    http.responses["GET", "/fapi/v1/ticker/price"] = {"symbol": "RSRUSDT", "price": "1"}
    http.responses["GET", "/fapi/v1/premiumIndex"] = {
        "symbol": "RSRUSDT",
        "markPrice": "1",
    }
    plan = bridge_plan(fixture, composite(sdk, http), tmp_path / "wave.sqlite")
    display = public_plan(plan)
    assert [line["code"] for line in display["lines"]] == (
        ["CC.RSRUSDT"] if candidate else []
    ), display["skipped"]
    if candidate:
        from trend_v3.kelly_report import _opening_label
        from trend_v3.paper_exit import original_signal_consistent

        [line] = plan["lines"]
        retained = SimpleNamespace(projection=report, selection=selection, info=info)
        assert _opening_label(retained, line, evidence) == (
            "BTC",
            report["short"][0]["direct"][0]["name"],
            "RSR",
        )
        assert original_signal_consistent(retained, line, evidence)
    assert sdk.writes == []


@pytest.mark.parametrize("class_market", ["CRYPTO", "US"])
def test_marked_btc_still_waits_for_the_parent_date(tmp_path, class_market):
    from test_paper_crypto_plan import (
        DAY,
        NOW,
        daily_json_bridge_info,
        daily_json_btc_bridge,
    )

    from trend_v3.collection_recovery import write_pool_record

    root, _, revision, report, selection, _ = daily_json_btc_bridge(tmp_path, hit=False)
    [parent] = report["collection"]["parent_board"]["groups"]
    parent["market"], parent["row_date"] = class_market, "2026-11-20"
    report["collection"]["targets"][class_market] = "2026-11-23"
    pool = root / "reports/_evidence" / DAY / "pool"
    write_pool_record(
        pool,
        DAY,
        "board_observations",
        {
            "page_timestamp": NOW.isoformat(),
            "observed_at": NOW.isoformat(),
            "complete": True,
            "page_indicator": "green",
            "rows": [parent],
        },
    )
    readiness = wave_readiness(
        DAY,
        (report, selection, daily_json_bridge_info(revision)),
        NOW,
        [pool],
    )
    assert readiness["waiting_classes"] == ["BTC"]
    assert readiness["ready_classes"] == []
