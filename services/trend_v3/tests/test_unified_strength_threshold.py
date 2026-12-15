import json
from decimal import Decimal

import pytest
from test_paper_entry import delivery_host as delivery_host
from test_t1_class_drilldown_gate import broker_calls as broker_calls
from test_t1_class_drilldown_gate import visual as visual

from trend_v3.candidate_channel import classify_candidate_channel


@pytest.mark.parametrize(
    ("market", "kind", "code", "group", "expected_channel"),
    [
        ("US", "stock", "AAPL", "美股", "futu_simulate"),
        ("US", "etf", "AVLV", "美国ETF", "futu_simulate"),
        ("CRYPTO", "crypto", "BTC-USD", "加密币", "binance_demo"),
        ("DCE", "future", "I", "商品期货", "read_only"),
        ("US", "option", "SPY261218C00680000", "股指期权", "read_only"),
        ("HK", "etf", "7376.HK", "香港ETF", "futu_simulate"),
    ],
)
def test_member_channel_enforces_unified_strength_boundaries_and_missing(
    market, kind, code, group, expected_channel,
):
    from trend_v3.candidate_channel import evaluate_candidate_channel

    inverse = market == "HK"
    member = {
        "market": market,
        "instrument_type": kind,
        "instrument_id": code,
        "code": code,
        "currency": "USD",
        "data_date": "2026-12-14",
        "removed": False,
        "leveraged": False,
    }
    missing = "member_strength_missing"
    ineligible = "member_strength_ineligible"
    selected = "selected"
    long_cases = (
        (79, ineligible), (80, selected), (100, selected), (101, missing),
        (None, missing), ("NaN", missing), (True, missing), ("", missing),
        (" ", missing), (float("inf"), missing), ([], missing), ("8__0", missing),
        ("80.0", selected),
    )
    short_cases = (
        (0, selected), (20, selected), (21, ineligible), (39, ineligible),
        (-1, missing), (None, missing), ("6", selected),
    )
    if inverse:
        member.update(inverse_proxy=True, inverse_factor=-1)
        routing = {
            "subpool": "香港反向做空ETF",
            "subpool_identity": ["HK", "etf_group", "香港反向做空ETF"],
            "proxy_mode": "inverse_long",
        }
        cases = [("inverse_long", "温转热", long_cases[:2] + ((None, missing),))]
    else:
        routing = {}
        cases = [("long", "温转热", long_cases), ("short", "凉转寒", short_cases)]

    for direction, signal, scores in cases:
        context = {"group": group, "direction": direction, **routing}
        for score, reason in scores:
            row = member | {"signals": [signal], "strength": score}
            candidate, actual = evaluate_candidate_channel(row, **context)
            assert actual == reason, (direction, score)
            assert classify_candidate_channel(row, **context) == candidate
            if reason == selected:
                assert candidate["channel"] == expected_channel
                assert Decimal(candidate["strength"]) == Decimal(str(score))
                assert candidate["selection_rule_version"] == "unified-strength-v1"
            else:
                assert candidate is None

    row = member | {"strength": 80, "signals": ["温转热"]}
    context = {"group": group, "direction": "long", **routing}
    for changes, reason in (
        ({"signals": ["凉转寒"]}, "signal_mismatch"),
        ({"removed": True}, "member_removed"),
        ({"withdrawn": True}, "member_removed"),
        ({"instrument_id": ""}, "identity_unverified"),
        ({"data_date": None}, "data_date_unverified"),
    ):
        assert evaluate_candidate_channel(row | changes, **context) == (None, reason)


@pytest.mark.parametrize(
    ("direction", "boundary", "outside", "temperature", "signal"),
    [("long", 80, 79, "温", "温转热"), ("short", 20, 21, "凉", "凉转寒")],
)
def test_layered_board_subpool_member_and_inverse_mirror_boundaries(
    visual, tmp_path, broker_calls, direction, boundary, outside, temperature, signal,
):
    from test_daily_tab_schedule import group, member
    from test_t1_class_drilldown_gate import (
        board_read,
        export_at,
        member_read,
        open_visual_class,
        pool_path,
        replay_args,
        write_private_json,
    )

    date = "2026-12-14"
    group_name = "香港ETF"
    parent = group(
        group_name, market="HK", data_date=date, temperature=temperature,
        strength=boundary, version="v2",
    )
    for strength in (outside, None):
        state = {}
        board_read(
            visual, state, replay_args(tmp_path, "16"), [parent | {"version": "v1"}],
            applicability={"builtin": True},
        )
        result = board_read(
            visual, state, replay_args(tmp_path, "17"),
            [parent | {"strength": strength}], applicability={"builtin": True},
        )
        assert result["candidates"] == []

    state = {}
    parent.update(temperature="平", signals=["龙头已死"])
    args = open_visual_class(visual, tmp_path, state, parent)
    directory_row = member(
        "Pass", name="Pass", market="HK", instrument_type="etf_group",
        temperature=temperature, data_date=date, strength=boundary,
    )
    directory = [
        directory_row,
        directory_row | {"name": "Fail", "instrument_id": "Fail", "strength": outside},
    ]
    needed = ["Pass"]
    inverse_name = "香港反向做空ETF"
    if direction == "short":
        mirror = directory_row | {
            "instrument_id": inverse_name, "name": inverse_name, "strength": 80,
            "inverse_proxy": True, "temperature": "平", "signals": ["龙头已死"],
        }
        directory.extend([
            mirror,
            mirror | {
                "name": "Mirror 79", "instrument_id": "Mirror 79", "strength": 79,
            },
        ])
        needed.append(inverse_name)
    manifest = member_read(
        visual, state, args, group_name, directory, archive=True, class_version="v2",
        subpool_directory=True,
    )
    assert manifest["pending_subpools"] == needed

    accepted = member(
        "02800.HK", market="HK", instrument_type="etf", data_date=date,
        strength=boundary, signals=[signal], detail_source="fixture/detail",
    )
    weak = member(
        "03033.HK", market="HK", instrument_type="etf", data_date=date,
        strength=outside, signals=[signal],
    )
    nonhits = [
        weak,
        accepted | {"instrument_id": "02828.HK", "signals": ["无开仓信号"]},
        accepted | {"instrument_id": "03032.HK", "removed": True},
    ]
    pass_scope = dict(
        class_version="v2", page="subpool_components", subpool="Pass",
        subpool_identity=["HK", "etf_group", "Pass"],
    )
    off_path = member_read(
        visual, state, args, group_name,
        [accepted | {
            "instrument_id": "AAPL", "market": "US", "instrument_type": "stock",
        }],
        class_version="v2", page="subpool_components", subpool="External",
        subpool_identity=["US", "etf_group", "External"], minute=33,
    )
    assert off_path == {"status": "unverified", "complete": False}
    incomplete = member_read(
        visual, state, args, group_name,
        [accepted | {"strength": None}], **pass_scope, minute=33,
    )
    assert incomplete["complete"] is False
    leaves = member_read(
        visual, state, args, group_name, [accepted, *nonhits], **pass_scope,
        archive=True, minute=34,
    )
    if direction == "short":
        assert leaves["pending_subpools"] == [inverse_name]
    else:
        assert leaves["complete"] is True
    assert len(leaves["members"]) == 4
    if direction == "short":
        mirror_member = member(
            "7376.HK", market="HK", instrument_type="etf", data_date=date,
            strength=80, signals=["温转热"], detail_source="fixture/mirror",
            inverse_proxy=True, inverse_factor=-1,
        ) | {"code": "7376.HK"}
        mirrored = member_read(
            visual, state, args, group_name,
            [mirror_member, mirror_member | {
                "instrument_id": "7399.HK", "code": "7399.HK", "strength": 79,
            }],
            minute=35, archive=True, class_version="v2", page="subpool_components",
            subpool=inverse_name, subpool_identity=["HK", "etf_group", inverse_name],
        )
        assert mirrored["complete"] is True

    cutoff = f"{date}T17:40+08:00"
    exported = export_at(visual, args, cutoff)["classes"][group_name]
    expected = ["02800.HK", "7376.HK"] if direction == "short" else ["02800.HK"]
    picks = exported["drilldown_candidates"]
    direct_hits = exported["subpool_coverage"]["direct_hits"]
    assert [row["instrument_id"] for row in picks] == expected
    assert [row["instrument_id"] for row in direct_hits] == ["02800.HK"]

    # Replay a newer, incomplete scan that re-observes the same member.
    pool = pool_path(args)
    archive = json.loads(pool.read_bytes())
    original = archive["subpool_observations"][0]
    for revised_score in (outside, None):
        rescanned = original | {
            "members": [accepted | {"strength": revised_score}],
            "complete": False,
            "observed_at": f"{date}T17:39+08:00",
        }
        write_private_json(pool, archive | {
            "subpool_observations": [*archive["subpool_observations"], rescanned],
        })
        revised = export_at(visual, args, cutoff)["classes"][group_name]
        assert [
            row["instrument_id"] for row in revised["drilldown_candidates"]
        ] == expected[1:]

    # Scan an option directory through the same public membership entry point.
    state = {}
    option = group(
        "股指期权", market="CN", data_date=date, temperature=temperature,
        strength=boundary, version="v2",
    )
    option_args = open_visual_class(
        visual, tmp_path / "option", state, option, archive=False,
    )
    series = member(
        "series-pass", market="CN", data_date=date, temperature=temperature,
        instrument_type="option_series", strength=boundary, signals=[signal],
    )
    first = member_read(
        visual, state, option_args, option["name"],
        [series, series | {"instrument_id": "series-fail", "strength": outside}],
        class_version="v2",
    )
    assert first["pending_series"] == ["series-pass"]

    # Every opening-label row misses the threshold in this complete subpool.
    state = {}
    zero_path = tmp_path / "zero"
    zero_path.mkdir(mode=0o700)
    zero_args = open_visual_class(visual, zero_path, state, parent)
    member_read(
        visual, state, zero_args, group_name, [directory_row], archive=True,
        class_version="v2", subpool_directory=True,
    )
    member_read(
        visual, state, zero_args, group_name, [weak], archive=True, minute=34,
        **pass_scope,
    )
    zero = export_at(visual, zero_args, cutoff)["classes"][group_name]
    zero = zero["subpool_coverage"]
    assert zero["direct_hits"] == []
    assert zero["zero_hit_complete"] is True
    assert broker_calls == []


def test_replay_dec14_1740_77_commodity_members_and_v02_us_etf_without_expected_injection(  # noqa: E501
    visual, tmp_path, broker_calls,
):
    from test_daily_tab_schedule import group, member
    from test_t1_class_drilldown_gate import (
        board_read, export_at, member_read, replay_args,
    )

    from trend_v3.market_calendars import builtin_applicability

    date = "2026-12-14"
    state = {}
    commodities = group(
        "商品期货", market=None, data_date=date, strength=17, temperature="凉",
        version="v2",
    )
    args = replay_args(tmp_path, "17")
    sessions = builtin_applicability(args.day)["target_evidence"]["SHFE"]
    scope = {
        "builtin": True,
        "targets": {"CZCE": date},
        "target_evidence": {"CZCE": sessions | {"source": "fixture/CZCE"}},
    }
    board_read(
        visual, state, replay_args(tmp_path, "16"), [commodities | {"version": "v1"}],
        applicability=scope, archive=True,
    )
    assert board_read(
        visual, state, args, [commodities], applicability=scope, archive=True,
    )["candidates"] == [commodities["name"]]
    rows = [
        member(
            code, market=market, instrument_type="future", data_date=date,
            strength=score, signals=["凉转寒"], section_group="报价",
            **({"detail_source": f"fixture/{code}/detail"} if code != "OI" else {}),
        )
        for code, market, score in [
            ("I", "DCE", 12), ("RB", "SHFE", 15), ("ZN", "SHFE", 6), ("OI", "CZCE", 39),
        ]
    ] + [
        member(
            f"future-{index:02}", market="SHFE", instrument_type="future",
            data_date=date, section_group="无信号", strength=45,
        )
        for index in range(73)
    ]
    captured = member_read(
        visual, state, args, commodities["name"], rows, archive=True,
        class_version="v2", subpool_directory=False,
        section_groups=[{"name": "报价", "count": 4}, {"name": "无信号", "count": 73}],
    )
    assert captured["complete"] is True
    cutoff = f"{date}T17:40+08:00"
    result = export_at(visual, args, cutoff)["classes"][commodities["name"]]
    assert result["complete"] is True
    assert len(result["members"]) + len(result["missing_date_proof_members"]) == 77
    [oil] = [row for row in result["members"] if row["instrument_id"] == "OI"]
    assert oil["strength"] == "39"
    assert [
        (row["instrument_id"], row["channel"], row["action"])
        for row in result["drilldown_candidates"]
    ] == [(code, "read_only", "observe_short") for code in ("I", "RB", "ZN")]

    etf_path = tmp_path / "etf"
    etf_path.mkdir(mode=0o700)
    state = {}
    us_day = "2026-12-11"
    etfs = group(
        "美国ETF", market="US", data_date=us_day, strength=17,
        temperature="寒", version="v2",
    )
    etf_scope = {"day": "2026-12-14", "observed_day": "2026-12-13"}
    args = replay_args(etf_path, "17", **etf_scope)
    board_read(
        visual, state, replay_args(etf_path, "16", **etf_scope),
        [etfs | {"version": "v1"}], applicability={"builtin": True}, archive=True,
    )
    assert board_read(
        visual, state, args, [etfs], applicability={"builtin": True}, archive=True,
    )["candidates"] == [etfs["name"]]
    fund_pool = member(
        "Value", name="Value", market="US", instrument_type="etf_group",
        temperature="凉", data_date=us_day, strength=15,
    )
    manifest = member_read(
        visual, state, args, etfs["name"], [fund_pool],
        archive=True, class_version="v2", subpool_directory=True,
    )
    assert manifest["pending_subpools"] == ["Value"]
    fund_rows = [
        member(
            code, market="US", instrument_type="etf", data_date=us_day,
            strength=score, signals=["凉转寒"], detail_source=f"fixture/{code}/detail",
            leveraged=False,
        )
        for code, score in [
            ("VBR", 35), ("VONV", 25), ("IWD", 25), ("AVLV", 12), ("DFUV", 10),
        ]
    ]
    captured = member_read(
        visual, state, args, etfs["name"], fund_rows, archive=True,
        class_version="v2", page="subpool_components", subpool="Value",
        subpool_identity=["US", "etf_group", "Value"], minute=34,
    )
    assert captured["complete"] is True
    assert len(captured["members"]) == 5
    result = export_at(visual, args, "2026-12-13T17:40+08:00")["classes"][etfs["name"]]
    assert result["complete"] is True
    hits = result["subpool_coverage"]["direct_hits"]
    for rows in (hits, result["drilldown_candidates"]):
        assert [row["instrument_id"] for row in rows] == ["AVLV", "DFUV"]
    assert broker_calls == []


@pytest.mark.parametrize("score", [79, 80, None, "NaN", 101])
def test_hk_inverse_proxy_requires_member_strength_ge_80(tmp_path, score):
    from test_paper_hk_inverse import archive, freeze

    from trend_v3.paper_hk_inverse import PARENT, PRODUCTS, retain_proxies, verify_proxy

    fixture = archive(tmp_path)
    revision, report, visual, _ = fixture
    hits = visual["classes"][PARENT]["subpool_coverage"]["inverse_proxy_hits"]
    scan = visual["subpool_observations"][0]
    for member, hit in zip(scan["members"], hits, strict=True):
        if score is None:
            del member["strength"]
            del hit["strength"]
        else:
            member["strength"] = hit["strength"] = score
    selection, _ = freeze(tmp_path, fixture)
    retain_proxies(revision, report, selection)
    rows = selection["daily_bridge"]["observations"]
    assert [row["code"] for row in rows] == ["7376.HK", "7399.HK"]
    for row in rows:
        if score == 80:
            assert row["state"] == "qualified"
            verify_proxy(revision, report, selection, row)
        else:
            assert row["state"] == "unknown"
            marked = row | {"inverse_factor": PRODUCTS[row["code"]].factor}
            with pytest.raises(ValueError, match="unverified .*proxy"):
                verify_proxy(revision, report, selection, marked)


@pytest.mark.parametrize(
    ("group", "kind", "market", "code", "direction"),
    [
        ("美股", "stock", "US", "AAPL", "long"),
        ("美国ETF", "etf", "US", "AVLV", "short"),
        ("加密币", "crypto spot", "CRYPTO", "ETH", "short"),
        ("股指期权", "option", "CN", "90007852", "long"),
    ],
)
@pytest.mark.parametrize(
    ("source_kind", "case"),
    [
        ("visual", "boundary"), ("visual", "outside"), ("visual", "missing"),
        ("visual", "later-strength"), ("component", "boundary"),
        ("component", "outside"), ("component", "missing"), ("native", "boundary"),
        ("native", "outside"), ("native", "missing"), ("native", "conflict"),
    ],
)
def test_paper_bridge_and_handoff_enforce_member_strength_across_all_classes(
    tmp_path, delivery_host, group, kind, market, code, direction, source_kind, case,
):
    from datetime import datetime, timedelta
    from hashlib import sha256

    from test_paper_entry import (
        DEC7,
        DEC8,
        BridgeOpenD,
        dec8_bridge,
        paper_settings,
        private_input,
        retain_dec8_component,
    )

    from trend_v3.paper_approval import _has_ready_wave_candidate
    from trend_v3.paper_facts import preflight_observations, verify_member_page_strength
    from trend_v3.paper_futu import FutuPaperBroker

    long = direction == "long"
    boundary, outside = (80, 79) if long else (20, 21 if market == "US" else 39)
    board_strength, parent_temp = (85, "热") if long else (15, "凉")
    signal = "温转热" if long else "凉转寒"
    cutoff = datetime.fromisoformat(
        f"{DEC8}T08:30:00+08:00" if market == "CRYPTO" else f"{DEC7}T20:00:00+08:00",
    )
    root = tmp_path / "reports/_evidence"
    bundle = dec8_bridge(root, [(group, board_strength, "green", [
        (code, code, boundary, "热" if long else "寒", kind, [signal], "qualified"),
    ])], cutoff=cutoff.isoformat())
    report, selection, info = bundle
    collection = report["collection"]
    collection["targets"][market] = DEC7
    collection["target_evidence"][market] = collection["target_evidence"]["CN"] | {
        "kind": "continuous" if market == "CRYPTO" else "equity",
    }
    [parent] = collection["parent_board"]["groups"]
    parent.update(market=market, temperature=parent_temp)
    if not long:
        report["short"] = report.pop("long")
    [asset] = report[direction][0]["direct"]
    [row] = selection["daily_bridge"]["observations"]
    currency = "CNY" if market == "CN" else "USD"
    asset.update(market=market, currency=currency)
    row.update(
        direction=direction, market=market, currency=currency,
        projection_path=f"/{direction}/0/direct/0",
    )

    revision = root / DEC8 / "v02"
    score = outside if case == "outside" else boundary
    native = json.loads((revision / "bridge-native.json").read_bytes())
    [record] = native["data"]
    record["asset"] = market
    if source_kind == "component":
        document = json.loads((revision / "component-observations.json").read_bytes())
        [component] = document["records"]
        component.update(market=market, direction=direction)
        row["class_page_evidence"]["class_page_strength"] = score
        component["class_page_strength"] = score
        if case == "missing":
            del component["class_page_strength"]
        retain_dec8_component(root, selection, document)
    else:
        del row["class_page_evidence"]

    if source_kind == "visual":
        member = {
            "instrument_id": row["identity"], "code": code, "instrument_type": kind,
            "market": market, "data_date": DEC7, "removed": False, "signals": [signal],
        }
        if case != "missing":
            member["strength"] = score
        scan = {
            "group": group, "version": ["class", "v2"], "row_date": DEC7,
            "observed_at": (cutoff - timedelta(minutes=2)).isoformat(),
            "members": [member],
        }
        document = {"member_observations": [scan], "observed_at": cutoff.isoformat()}
        if case == "later-strength":
            document["member_observations"].append(scan | {
                "observed_at": (cutoff - timedelta(minutes=1)).isoformat(),
                "members": [
                    member | {"strength": None if market == "CRYPTO" else outside},
                ],
                "complete": False,
            })
        path = private_input(revision, "visual-session.json", document)
        relative = str(path.relative_to(root))
        locator = "$.member_observations[0].members[0]#signals"
    else:
        if source_kind == "native" and case != "missing":
            record["strength"] = score
            if case == "conflict":
                record["trendStrengthLocalCurr"] = outside
        path = private_input(revision, "bridge-native.json", native)
        relative = str(path.relative_to(root))
        locator = "$.data[0]#tickerLabels"

    row["sources"] = [
        {"path": relative, "sha256": sha256(path.read_bytes()).hexdigest()},
    ]
    row["facts"] = {
        "labels": {"value": [signal], "source": f"{relative}#{locator}"},
    }

    permitted = case == "boundary"
    assert verify_member_page_strength(report, selection, row, root) is permitted
    now = cutoff + timedelta(seconds=1)
    sdk = BridgeOpenD()
    sdk.snapshot_time = f"{DEC7} 16:00:00"
    broker = FutuPaperBroker(paper_settings(), sdk=sdk)
    [result] = preflight_observations(
        [row], report, selection, root, broker, now, allow_late=True,
    ).values()
    if permitted:
        assert result.get("reason") != "observation_unverified"
        assert "asset" in result
    else:
        assert result["reason"] == "observation_unverified"
        assert sdk.quote_calls == []
    assert sdk.writes == []

    ready = permitted and kind != "option"
    assert _has_ready_wave_candidate(bundle, root, {group}) is ready
    if market != "CRYPTO":
        owner = {"day": DEC8, "created_ms": int(cutoff.timestamp() * 1000)}
        if case == "later-strength":
            with pytest.raises(
                ValueError, match="daily observation evidence unverified",
            ):
                delivery_host.handoff_phase(
                    tmp_path, tmp_path, owner, info, now, frozen=bundle,
                )
        else:
            assert delivery_host.handoff_phase(
                tmp_path, tmp_path, owner, info, now, frozen=bundle,
            ) == ("planning" if ready else None)


@pytest.mark.parametrize(
    ("direction", "code", "local", "global_score", "inverse", "eligible"),
    [
        ("short", "ZN", 6, 85, False, True),
        ("short", "OI", 39, 20, False, False),
        ("short", "VBR", 35, None, False, False),
        ("short", "AVLV", 12, None, False, True),
        ("long", "WEAK", None, 79, False, False),
        ("long", "BOUNDARY", None, 80, False, True),
        ("long", "UNKNOWN", None, None, False, False),
        ("short", "7376.HK", 80, None, True, True),
        ("short", "7399.HK", 79, None, True, False),
    ],
)
def test_dated_projection_enforces_member_strength_without_breaking_legacy(
    direction, code, local, global_score, inverse, eligible,
):
    from test_hourly_collection import control
    from test_paper_entry import report

    short = direction == "short"
    original, _ = report(code, short=short)
    day, target = original["date"], original["board_date"]
    original.update(selection_mode="threshold-v1", cutoff=f"{day}T08:30:00+08:00")
    [group] = original[direction]
    [asset] = group["direct"]
    collection = original["collection"]
    collection["parent_board"] = {
        "state": "verified", "source": "fixture parent", "version": "v1",
        "observed_at": f"{day}T08:00:00+08:00", "temperature_schema": 1,
        "groups": [{
            "name": group["name"], "row_date": target, "market": "US",
            "strength": 17 if short else 83, "temperature": "凉" if short else "温",
        }],
    }
    prefix = f"/{direction}/0/direct/0"
    evidence = collection["evidence"]
    events = ["凉转寒"] if short and not inverse else ["温转热"]
    asset["signal_events"] = evidence[f"{prefix}/signal_events"]["value"] = events
    if inverse:
        asset.update(inverse_proxy=True, proxy_mode="inverse_long")
    for field, score in (("local_strength", local), ("strength", global_score)):
        path = f"{prefix}/{field}"
        if score is None:
            asset.pop(field, None)
            evidence.pop(path, None)
        else:
            asset[field] = score
            evidence[path] = evidence[f"{prefix}/trend"] | {"value": score}

    api = control()
    projected, _ = api.dated_projection(original)
    [card] = projected[direction][0]["direct"]
    assert card["watch_eligible"] is eligible
    assert card.get("local_strength") == local
    assert card.get("strength") == global_score

    legacy, _ = api.dated_projection(original | {"selection_mode": "legacy-two-seat"})
    [old_card] = legacy[direction][0]["direct"]
    assert old_card["watch_eligible"] is True
    assert old_card.get("local_strength") == local
    assert old_card.get("strength") == global_score

    if code == "BOUNDARY":
        scope = {
            "data_date": target, "version": evidence[f"{prefix}/strength"]["version"],
        }
        asset.update(strength_scope=scope, direct_verified=True)
        alias = asset | {
            "direct_verified": False,
            "platform_match_verified": True,
            "strength_evidence": {"strength": scope | {"state": "verified"}},
            "strength": 81,
        }
        group["related"] = [alias]
        for field in ("trend", "strength", "signal_events"):
            evidence[f"/long/0/related/0/{field}"] = (
                evidence[f"{prefix}/{field}"] | {"value": alias[field]}
            )
        conflicted, _ = api.dated_projection(original)
        [card] = api.reconciled_instruments(conflicted["long"][0])[0]
        assert card["strength"] is None
        assert card["watch_eligible"] is False


def test_discipline_v33_refinement_and_historical_rounds_preserved(
    tmp_path, monkeypatch,
):
    from pathlib import Path
    from types import SimpleNamespace

    from test_manual_trade import (
        D,
        GROUP,
        RELEASE,
        V33_METRICS,
        cohort_edition,
        cohort_ledger,
        installed_pin,
        record_manual_cohorts,
        rooted,
    )
    from test_paper_entry import dec8_bridge

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly
    from trend_v3.manual_trade import read_context
    from trend_v3.paper_exit import discipline_for_release, right_side_opening
    from trend_v3.paper_public import render_kelly

    raw = (Path(__file__).resolve().parents[3] / "纪律.md").read_bytes()
    current = "6" * 40
    installed_pin(tmp_path, current)
    directory = tmp_path / ".config/trend-animals/skill-releases" / current
    directory.mkdir(mode=0o700, parents=True)
    (directory / "纪律.md").write_bytes(raw)
    monkeypatch.setenv("HOME", str(tmp_path))
    discipline = discipline_for_release(current)
    assert discipline["version"] == "v3.3"
    content = raw.decode()
    assert "2026-12-15 细化：全大类统一逐层强度门槛" in content
    assert "做多 ≥80 且温转热，做空 ≤20 且凉转寒" in content
    assert "反向 ETF 子池与产品按做多镜像核验，强度缺证不得入选" in content
    assert "#657" not in content

    record_manual_cohorts(tmp_path)
    path, _, _, as_of = cohort_edition(tmp_path, "v3.3")
    cohort_ledger(tmp_path)
    root = rooted(tmp_path)
    old = discipline_for_release(RELEASE)
    assert old["version"] == "v3.3"
    assert old["release"] != discipline["release"]
    assert old["sha256"] != discipline["sha256"]
    frozen = frozen_report(root, D, "v01", RELEASE)
    assert frozen.selection["held_exit_kelly"]["discipline"] == old
    context = read_context(root, D, as_of, home=tmp_path)
    assert context["active_discipline"] == "v3.3"
    assert context["today_report"]["release"] == RELEASE
    assert context["discipline_source"] == "today_report"
    assert context["pin"] == current

    stats = report_kelly(root, path.parent, frozen, as_of)
    assert stats["held_exit_discipline"] == "v3.3"
    assert stats["metrics"][GROUP] == V33_METRICS
    assert stats["manual_samples"] == 2
    html = render_kelly(stats, D, "v01", table_version=7)
    top_level = html.split("<thead>", 1)[1].split("</thead>", 1)[0]
    assert top_level.count('<th scope="col">') == 7
    assert "纪律 v3.3 · 手工模拟" in html

    evidence = tmp_path / "historical-opening"
    projection, selection, info = dec8_bridge(evidence, [
        ("美股", 85, "green", [
            ("600887.SH", "历史标的", None, "热", "stock", ["温转热"], "qualified"),
        ]),
    ])
    opening = SimpleNamespace(projection=projection, selection=selection, info=info)
    line = {"observation_paths": ["/long/0/direct/0"], "signal": "温转热"}
    assert right_side_opening(opening, line, "美股", evidence)
    assert discipline_for_release(RELEASE) == old
