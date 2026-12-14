import json
import socket
import subprocess
from importlib import import_module
from types import SimpleNamespace

import pytest

from test_daily_tab_schedule import (
    SERVICE,
    board,
    group,
    host,  # noqa: F401 (shared pytest fixture)
    member,
    membership,
    visual_export_command,
)

from trend_v3.paper_approval import wave_allows_class, wave_allows_line, wave_readiness
from trend_v3.paper_visual_revision import counted_scan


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


def board_read(visual, state, args, rows, *, applicability=None, archive=False):
    slot = args.slot[:13]
    payload = board(
        f"{slot}:31:00", f"{slot}:30+08:00", rows,
    )
    if applicability is not None:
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
        ("16", old, "waiting_update"),
        ("17", current, "ineligible_strength_or_temperature"),
    )
    for hour, row, reason in expected:
        args = replay_args(tmp_path, hour)
        result = board_read(visual, state, args, [row], applicability={"builtin": True})
        assert result["candidates"] == []
        assert member_read(visual, state, args, name, []) == {
            "status": "unverified", "complete": False,
        }
        [decision] = result["class_decisions"]
        assert decision["reason"] == reason
        assert decision["drilldown"] is False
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
    board_read(
        visual, state, replay_args(tmp_path, "16"),
        [ready | {"row_date": stale, "version": "v1"}, waiting, lagging],
        applicability=builtin,
    )
    args = replay_args(tmp_path, "17")
    rows = [ready, updating, waiting, conflict, lagging]
    result = board_read(visual, state, args, rows, applicability=builtin)
    reasons = {row["name"]: row["reason"] for row in result["class_decisions"]}
    assert {name: reasons[name] for name in ("A股", "旧A股", "日期冲突")} == {
        "A股": "updating", "旧A股": "waiting_update", "日期冲突": "date_conflict",
    }
    for blocked in (updating, waiting, conflict):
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
    assert (result["candidates"], wave_allows_class(wave, "港股")) == (["港股"], True)


def test_ac3_commodity_futures_without_dce_czce_calendar_keeps_iron_ore_not_stale_and_separates_proof_gaps(  # noqa: E501
    host,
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
               section_group="报价")
        for code, market in (
            ("ZN", "SHFE"), ("RB", "SHFE"), ("I", "DCE"), ("OI", "CZCE"),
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

    def check_scan(result):
        assert result["complete"] is True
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
    exported = host.run_offline(visual_export_command(
        host, f"{fresh}T17:10+08:00", day="2026-12-15",
        launched_at=f"{fresh}T16:00+08:00",
    ), capture_output=True, text=True, timeout=10)
    assert exported.returncode == 0, exported.stderr
    evidence = json.loads(exported.stdout)
    check_scan(evidence["classes"][name])
    [record] = evidence["member_observations"]
    check_scan(record)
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
        visual, state, evening, parent["name"], [night | {"data_date": "2026-12-14"}],
        class_version="v2", page_timestamp="2026-12-14T14:55+08:00",
    )
    assert early_page == {"status": "version_unverified", "complete": False}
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


def test_ac4_real_hierarchy_no_unqualified_subpool_calls_and_channel_classification_without_substitution(  # noqa: E501
    visual, tmp_path, broker_calls,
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
            detail_source=f"detail/{code}", signals=[signal], **evidence,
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
        hit("ONE", "US", "ETF"),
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
            "LEVERAGED": ("read_only", observe, "observe_long"),
            "INVERSE": ("read_only", observe, "observe_long"),
            "UNSUPPORTED": ("read_only", observe, "observe_long"),
            "OPTION": ("read_only", observe, "observe_long"),
        },
        "加密币": {
            "BTC": ("binance_demo", connected, "open_long"),
            "PLATFORM": ("binance_demo", connected, "open_long"),
            "UNMAPPED": ("read_only", observe, "observe_long"),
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
            tmp_path / current.day / f"visual-evidence-pool-{current.launch}.json"
        ),
        output=None, input=None,
    ))
    for name in expected:
        assert_channels(evidence["classes"][name], name)
    [leaf] = evidence["subpool_observations"]
    assert leaf["subpool"] == inverse
    assert broker_calls == []
