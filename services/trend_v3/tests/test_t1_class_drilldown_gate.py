import json
import socket
import subprocess
from hashlib import sha256
from importlib import import_module
from types import SimpleNamespace

import pytest
from test_daily_tab_schedule import (
    SERVICE,
    board,
    group,
    member,
    membership,
    visual_export_command,
)
from test_daily_tab_schedule import host as host

from trend_v3.candidate_channel import classify_candidate_channel
from trend_v3.market_calendars import builtin_applicability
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


def board_read(
    visual, state, args, rows, *, applicability=None, archive=False, complete=True,
):
    slot = args.slot[:13]
    payload = board(
        f"{slot}:31:00", f"{slot}:30+08:00", rows, complete=complete,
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
        hit("ONE", "US", "ETF", leveraged=False),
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
            tmp_path / current.day / f"visual-evidence-pool-{current.launch}.json"
        ),
        output=None, input=None,
    ))
    for name in expected:
        assert_channels(evidence["classes"][name], name)
    [leaf] = evidence["subpool_observations"]
    assert leaf["subpool"] == inverse

    path = pool_path(current)
    pool = json.loads(path.read_bytes())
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
    write_private_json(path, pool)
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
    return args.state.parent / args.day / f"visual-evidence-pool-{args.launch}.json"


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
    pool = json.loads(path.read_bytes())
    [legacy] = pool["member_observations"]
    del legacy["lagging_composite"]
    del legacy["market"]
    write_private_json(path, pool)

    cutoff = visual.instant(f"{basis}T17:40+08:00")
    if surface == "export":
        result = export_at(visual, args, cutoff.isoformat())["classes"][name]
        assert result["members"] == []
        [missing] = result["missing_date_proof_members"]
    else:
        [board_record] = pool["board_observations"]
        acquisition = write_private_json(path.parent / "board-acquisition.json", {
            **board_record, "mode": "fresh", "report_date": day, "attempted": True,
            "launch": args.launch, "hourly_comparison_members": [legacy],
        })
        write_private_json(path.parent / "daily-completion.json", {
            "report_date": day, "launch": args.launch,
            "acquisition": {
                "visual_status": "complete",
                "proof_sha256": sha256(acquisition.read_bytes()).hexdigest(),
            },
        })
        members, inactive, complete = visual.prior_members(
            args, name, {"row_date": row_date}, cutoff,
        )
        assert complete
        assert members == {}
        missing = inactive[("JP", "ETF", "JP")]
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
        signals=["凉转寒" if direction == "short" else "温转热"], **evidence,
    )
    if code is not None:
        proof["code"] = code
    actual = classify_candidate_channel(
        proof, group="香港ETF" if inverse else "资产",
        direction=direction, subpool="香港反向做空ETF" if inverse else None,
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
        pool = json.loads(path.read_bytes())
        [first_record] = pool["member_observations"]
        pool["member_observations"].append(first_record | {
            "members": [replacement], "complete": False,
            "observed_at": f"{basis}T17:34+08:00",
        })
        write_private_json(path, pool)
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


def open_visual_class(visual, tmp_path, state, row):
    builtin = {"builtin": True}
    board_read(
        visual, state, replay_args(tmp_path, "16"), [row | {"version": "v1"}],
        applicability=builtin, archive=True,
    )
    args = replay_args(tmp_path, "17")
    assert board_read(
        visual, state, args, [row], applicability=builtin, archive=True,
    )["candidates"] == [row["name"]]
    return args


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
        signals=["凉转寒"],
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
    pool = json.loads(path.read_bytes())
    [complete] = pool["series_observations"]
    pool["series_observations"].append(complete | {
        "members": [hit | {"signals": ["平转温"]}], "complete": False,
        "observed_at": f"{basis}T17:41+08:00",
    })
    write_private_json(path, pool)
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
