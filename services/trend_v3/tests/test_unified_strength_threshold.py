import json
from decimal import Decimal

import pytest
from test_paper_entry import delivery_host as delivery_host
from test_t1_class_drilldown_gate import broker_calls as broker_calls
from test_t1_class_drilldown_gate import visual as visual

from trend_v3.candidate_channel import classify_candidate_channel
from trend_v3.collection_recovery import load_daily_pool


@pytest.mark.parametrize(
    ("market", "code", "name", "subpool", "flags", "direction", "expected"),
    [
        ("US", "FBTC", "Fidelity Wise Origin Bitcoin Fund", None, {},
         "short", "futu_simulate"),
        ("US", "FTGC", "First Trust Global Tactical Commodity Strategy Fund", None,
         {}, "long", "futu_simulate"),
        ("US", "RDVY", "First Trust Rising Dividend Achievers ETF", None, {},
         "long", "futu_simulate"),
        ("US", "SDVY", "First Trust SMID Cap Rising Dividend Achievers ETF", None, {},
         "long", "futu_simulate"),
        ("US", "SPY", "SPDR S&P 500 ETF", "美国做多ETF", {"leveraged": False},
         "long", "read_only"),
        ("US", "SPY", "SPDR S&P 500 ETF", "美国反向ETF", {"inverse_proxy": False},
         "long", "read_only"),
        ("US", "FUNDS", "指数2倍 ETF", None, {"leveraged": False},
         "long", "read_only"),
        ("US", "FUNDS", "Index 3x ETF", None, {"leveraged": False},
         "long", "read_only"),
        ("US", "SPY", "SPDR S&P 500 ETF", None,
         {"leveraged": False, "inverse_proxy": True}, "long", "read_only"),
        ("US", "SPY", None, None, {"leveraged": False}, "long", "read_only"),
        ("HK", "2800.HK", "盈富基金", None, {}, "long", "futu_simulate"),
        ("HK", "2800.HK", "盈富基金", None, {}, "short", "read_only"),
        *(("HK", "2800.HK", f"{prefix} Index ETF", None, {"leveraged": False},
           "long", "read_only") for prefix in ("XL", "FL", "XI", "FI")),
        ("US", "XLK", "XL Sector ETF", None, {}, "long", "futu_simulate"),
        ("SH", "510300.SH", "沪深300ETF", None, {}, "long", "read_only"),
    ],
)
def test_etf_channel_requires_name_and_rejects_any_risk_evidence(
    market, code, name, subpool, flags, direction, expected,
):
    member = {
        "market": market, "instrument_type": "ETF", "instrument_id": code,
        "code": code, "name": name, "data_date": "2026-12-28", "removed": False,
        "strength": 15 if direction == "short" else 85,
        "signals": ["凉转寒" if direction == "short" else "温转热"],
    } | flags
    candidate = classify_candidate_channel(
        member, group="ETF", direction=direction, subpool=subpool,
    )
    assert candidate["channel"] == expected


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
        "name": "Avantis US Large Cap Value ETF" if code == "AVLV" else code,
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
    visual, tmp_path, broker_calls,  # noqa: F811
    direction, boundary, outside, temperature, signal,
):
    from test_daily_tab_schedule import group, member, write_pool_fixture
    from test_t1_class_drilldown_gate import (
        board_read,
        export_at,
        member_read,
        open_visual_class,
        pool_path,
        replay_args,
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
    if direction == "short":
        [inverse_hit] = exported["subpool_coverage"]["inverse_proxy_hits"]
        assert inverse_hit["subpool"] == inverse_name

    # Replay a newer, incomplete scan that re-observes the same member.
    pool = pool_path(args)
    archive = load_daily_pool(pool, args.day)
    original = archive["subpool_observations"][0]
    for revised_score in (outside, None):
        rescanned = original | {
            "members": [accepted | {"strength": revised_score}],
            "complete": False,
            "observed_at": f"{date}T17:39+08:00",
        }
        write_pool_fixture(pool, archive | {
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
    visual, tmp_path, broker_calls,  # noqa: F811
):
    from test_daily_tab_schedule import group, member
    from test_t1_class_drilldown_gate import (
        board_read,
        export_at,
        member_read,
        replay_args,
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
    revision, report, visual_doc, _ = fixture
    hits = visual_doc["classes"][PARENT]["subpool_coverage"]["inverse_proxy_hits"]
    scan = visual_doc["subpool_observations"][0]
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
def test_paper_bridge_and_wave_enforce_member_strength_across_all_classes(
    tmp_path, group, kind, market, code, direction, source_kind, case,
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

    from trend_v3.paper_approval import wave_allows_class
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

    readiness = {"openings_ready": True, "ready_classes": [group],
                 "waiting_classes": [], "pending_drill_classes": ["Unfinished class"]}
    assert wave_allows_class(readiness, group)
    assert not wave_allows_class(readiness, "Unfinished class")


@pytest.mark.parametrize(
    ("direction", "code", "local", "global_score", "inverse", "eligible"),
    [
        ("short", "ZN", 6, 85, False, True),
        ("short", "OI", 39, 20, False, False),
        ("short", "VBR", 35, None, False, False),
        ("short", "AVLV", 12, None, False, True),
        ("long", "WEAK", None, 79, False, False),
        ("long", "BOUNDARY", None, 80, False, True),
        ("long", "FORMATTED-LONG", None, "90 / 100", False, True),
        ("short", "FORMATTED-SHORT", None, "0 / 100", False, True),
        ("long", "FORMATTED-WEAK", None, "79 / 100", False, False),
        ("short", "FORMATTED-WEAK", None, "21 / 100", False, False),
        ("long", "MALFORMED", None, "8__0 / 100", False, False),
        ("long", "LEADING-PLUS", None, "+80 / 100", False, False),
        ("long", "TRAILING-POINT", None, "80. / 100", False, False),
        ("long", "UNKNOWN", None, None, False, False),
        ("short", "7376.HK", 80, None, True, True),
        ("short", "7399.HK", 79, None, True, False),
        ("short", "SQQQ", 80, None, True, True),
        ("short", "SH", 79, None, True, False),
        ("short", "7376.HK", 80, 85, True, False),
    ],
)
def test_dated_projection_enforces_member_strength_without_breaking_legacy(
    direction, code, local, global_score, inverse, eligible,
):
    from test_hourly_collection import control
    from test_paper_entry import report

    short = direction == "short"
    kind = "etf" if inverse else "stock"
    market = "HK" if inverse and code.endswith(".HK") else "US"
    original, _ = report(code, short=short, product=kind)
    day, target = original["date"], original["board_date"]
    original.update(selection_mode="threshold-v1", cutoff=f"{day}T08:30:00+08:00")
    [group] = original[direction]
    [asset] = group["direct"]
    collection = original["collection"]
    prefix = f"/{direction}/0/direct/0"
    evidence = collection["evidence"]
    if inverse:
        group["name"] = "香港ETF" if market == "HK" else "美股ETF"
        asset.update(market=market, inverse_proxy=True, proxy_mode="inverse_long")
        asset["inverse_factor"] = -1 if code == "7376.HK" else -2
        if global_score is None:
            group["subpool_coverage"] = {
                "required_subpools": ["反向ETF"],
                "inverse_proxy_hits": [{
                    "market": market, "code": code,
                    "instrument_id": asset["instrument_id"], "instrument_type": "etf",
                    "proxy_mode": "inverse_long", "subpool": "反向ETF", "hit": True,
                    "data_date": asset["data_date"],
                }],
            }
            group["members"] = [{
                "name": "反向ETF", "instrument_type": "etf_group",
                "inverse_proxy": True,
            }]
        collection["targets"][market] = target
        collection["target_evidence"][market] = collection["target_evidence"]["US"]
        for field in ("trend", "strength", "signal_events"):
            evidence[f"{prefix}/{field}"]["market"] = market
    collection["parent_board"] = {
        "state": "verified", "source": "fixture parent", "version": "v1",
        "observed_at": f"{day}T08:00:00+08:00", "temperature_schema": 1,
        "groups": [{
            "name": group["name"], "row_date": target, "market": market,
            "strength": 17 if short else 83, "temperature": "凉" if short else "温",
        }],
    }
    events = ["凉转寒"] if short and not inverse else ["温转热"]
    asset["signal_events"] = evidence[f"{prefix}/signal_events"]["value"] = events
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
    malformed = code in {"MALFORMED", "LEADING-PLUS", "TRAILING-POINT"}
    kept_strength = None if malformed else global_score
    assert card.get("strength") == kept_strength
    if code == "SQQQ":
        candidate = classify_candidate_channel(
            asset | {"strength": local, "removed": False, "signals": events},
            group=group["name"], direction="short", subpool="反向ETF",
            proxy_mode="inverse_long",
        )
        assert candidate["channel"] == "read_only"

    legacy, _ = api.dated_projection(original | {"selection_mode": "legacy-two-seat"})
    [old_card] = legacy[direction][0]["direct"]
    assert old_card["watch_eligible"] is not malformed
    assert old_card.get("local_strength") == local
    assert old_card.get("strength") == kept_strength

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
        GROUP,
        RELEASE,
        V33_METRICS,
        D,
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


@pytest.mark.parametrize("surface", ["interactive", "scheduled"])
def test_execution_rechecks_opening_strength_after_component_proof_changes(
    tmp_path, monkeypatch, capsys, surface,
):
    import sqlite3
    from contextlib import closing
    from datetime import timedelta
    from hashlib import sha256

    from test_paper_entry import (
        DAY,
        OPEN,
        RELEASE,
        PlanningOpenD,
        frozen_bridge,
        private_input,
        save_bridge_fixture,
        tab_cli,
        tab_record,
    )

    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService

    root, live, now, revision, selection = frozen_bridge(
        tmp_path, [("ABC", "US", "qualified"), ("XYZ", "US", "qualified")],
    )
    report = json.loads((revision / "reader-projection.json").read_bytes())
    first, _ = selection["daily_bridge"]["observations"]
    record = {
        "state": "verified", "identity": first["identity"], "code": first["code"],
        "market": "US", "instrument_type": "stock", "report_date": DAY,
        "data_date": first["target_day"], "group": first["group"], "direction": "long",
        "class_page_version": "fixture-v2", "class_page_strength": 85,
    }
    document = {"board_version": report["board_version"], "records": [record]}
    source = private_input(revision, "component-observations.json", document)
    path = str(source.relative_to(revision.parents[1]))
    selection["daily_bridge"]["display_sources"] = [
        {"path": path, "sha256": sha256(source.read_bytes()).hexdigest()},
    ]
    first["class_page_evidence"] = {
        "state": "verified", "class_page_version": "fixture-v2",
        "class_page_strength": 85,
        "evidence_source": f"{path}#records[0]",
    }
    save_bridge_fixture(revision, report, selection)

    sdk = PlanningOpenD()
    clock, call = tab_cli(tmp_path, monkeypatch, sdk, live, start=now)
    published = json.loads(capsys.readouterr().out)
    assert {line["code"] for line in published["lines"]} == {"US.ABC", "US.XYZ"}
    service = ApprovalService(
        ApprovalConfig(home=tmp_path, data_root=root, release_pin=RELEASE),
        ActionSigner(b"test-key" * 4),
    )
    db = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with closing(sqlite3.connect(db)) as store:
        plan = json.loads(store.execute(
            "SELECT body FROM plans WHERE id = ?", (published["id"],),
        ).fetchone()[0])
    assert service.check_plan(plan, DAY)
    record["class_page_strength"] = 79
    private_input(revision, source.name, document)
    if surface == "interactive":
        assert service.check_plan(plan, DAY)
        weak, healthy = sorted(plan["lines"], key=lambda line: line["code"])
        assert not service.check_opening_lines(plan, (weak,), DAY)
        assert service.check_opening_lines(plan, (healthy,), DAY)
    else:
        tab_record(
            tmp_path, "assistant", published["delivery"], now + timedelta(seconds=1),
            phase="final_answer",
        )
        clock.at = OPEN + timedelta(seconds=1)
        sdk.snapshot_time = f"{DAY} 09:30:00"
        weak = next(line for line in published["lines"] if line["code"] == "US.ABC")
        tab_record(tmp_path, "user", f"只确认第{weak['item']}项", clock.at)
        assert call("approve", published["id"]) == 2
        assert json.loads(capsys.readouterr().out)["reason"] == (
            "approval_clarification_required"
        )
        assert sdk.writes == []


def test_later_member_strength_leaves_sibling_and_explicit_exit_available(
    tmp_path, monkeypatch, capsys, delivery_host,  # noqa: F811
):
    import sqlite3
    from contextlib import closing
    from datetime import timedelta
    from hashlib import sha256

    from test_held_exit import open_stock, publish_exit_edition, use_calendar_response
    from test_paper_approval import request_for
    from test_paper_entry import (
        DATA_DAY,
        DAY,
        NATIVE_LAUNCH,
        RELEASE,
        BridgeOpenD,
        frozen_bridge,
        private_input,
        update_selection,
    )

    from trend_v3 import paper_cli
    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService

    _, _, _, captured, _ = frozen_bridge(tmp_path / "openings", [
        ("698887.SH", "CN", "qualified"), ("697776.SH", "CN", "qualified"),
    ])
    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    use_calendar_response(sdk, monkeypatch)
    clock.at += timedelta(seconds=4)
    _, _ = publish_exit_edition(
        tmp_path, root, live, clock.at, ["危险信号"], delivery_host, monkeypatch,
        calendar_sdk=sdk, opening_source=captured, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH", prepare_only=True,
    )
    edition = root / "reports/_evidence" / DAY / "v03"
    selection = json.loads((edition / "selection-evidence.json").read_bytes())
    weak, _ = selection["daily_bridge"]["observations"]
    member = {
        "instrument_id": weak["identity"], "code": weak["code"], "market": "CN",
        "instrument_type": "stock", "data_date": DATA_DAY, "removed": False,
        "signals": ["温转热"], "strength": 80, "temperature": "热",
    }
    scan = {
        "group": weak["group"], "version": ["class", "fixture"], "row_date": DATA_DAY,
        "observed_at": (clock.at - timedelta(seconds=2)).isoformat(),
        "members": [member], "complete": True,
    }
    source = private_input(edition, "visual-session.json", {
        "member_observations": [
            scan,
            scan | {
                "complete": False, "observed_at": clock.at.isoformat(),
                "members": [member | {"strength": 79}],
            },
        ],
    })
    where = f"{DAY}/v03/{source.name}"
    weak["sources"] = [{
        "path": where, "sha256": sha256(source.read_bytes()).hexdigest(),
    }]
    locator = f"{where}#$.member_observations[0].members[0]"
    weak["facts"]["labels"]["source"] = f"{locator}#signals"
    weak["facts"]["current"]["source"] = f"{locator}#temperature"
    update_selection(edition, selection)
    assert delivery_host.host_sync_once(
        tmp_path, DAY, NATIVE_LAUNCH, clock.at.timestamp(),
    )["uploaded"] is True
    state = tmp_path / ".config/trend-animals/daily-state"
    notice = state / f"{DAY}.paper-handoff.json"
    assert not notice.exists()
    assert call("plan") == 0
    published = json.loads(capsys.readouterr().out)
    assert {line["code"]: line.get("action") for line in published["lines"]} == {
        "SH.697776": None, "SH.699998": "exit-long",
    }
    service = ApprovalService(
        ApprovalConfig(home=tmp_path, data_root=root, release_pin=RELEASE),
        ActionSigner(b"test-key" * 4), clock=lambda: clock.at,
        broker_factory=lambda: paper_cli.build_broker(
            tmp_path, paper_cli.settings(tmp_path), clock=lambda: clock.at,
        ),
    )
    db = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with closing(sqlite3.connect(db)) as store:
        plan = json.loads(store.execute(
            "SELECT body FROM plans WHERE id = ?", (published["id"],),
        ).fetchone()[0])
    assert service.check_plan(plan, DAY)
    clock.at += timedelta(seconds=1)
    inspection = service.inspect_report(DAY)
    [held] = [item for item in inspection["items"] if item["code"] == "SH.699998"]
    assert service.decide(**request_for(held, inspection))["status"] == "ok"
    assert [(row["code"], row["trd_side"]) for row in sdk.writes] == [
        ("SH.699998", "BUY"), ("SH.699998", "SELL"),
    ]


@pytest.mark.parametrize("direction", ["long", "short"])
@pytest.mark.parametrize(
    "case",
    [
        "boundary", "outside", "missing", "withdrawn", "unverified", "raw-conflict",
        "official-valid", "official-score", "official-owner", "official-date",
        "official-version", "official-unversioned", "formatted-boundary",
        "formatted-weak", "formatted-malformed", "formatted-plus", "formatted-point",
        "raw-local-weak", "raw-local-unversioned", "raw-local-valid",
    ],
)
def test_non_bridge_direct_strength_binds_receipt_before_broker(
    tmp_path, direction, case,
):
    from hashlib import sha256

    from test_paper_entry import (
        DATA_DAY,
        DAY,
        PREOPEN,
        PlanningOpenD,
        daily_files,
        paper_settings,
        private_input,
        receipt,
        report,
    )

    from trend_v3.paper_evidence import candidates
    from trend_v3.paper_facts import plan_opening_strengths_verified, produce
    from trend_v3.paper_futu import FutuPaperBroker

    short = direction == "short"
    initial, _ = report("ABC")
    root, _, snapshot = daily_files(
        tmp_path, initial,
        supplemental={"ABC": {"trendStrengthCurr": 21 if short else 79}}
        if case == "raw-conflict" else None,
    )
    edition = root / "reports/_evidence" / DAY / "v02"
    selection = json.loads((edition / "selection-evidence.json").read_bytes())
    info = json.loads((edition / "report-verification.json").read_bytes())
    report_data, facts = report("ABC", short=short)
    report_data.update(selection_mode="threshold-v1", cutoff=info["cutoff"])
    [group] = report_data[direction]
    [asset] = group["direct"]
    board_strength, temperature = (15, "凉") if short else (85, "温")
    group["board_strength"] = board_strength
    collection = report_data["collection"]
    collection["parent_board"] = {
        "state": "verified", "source": "fixture board", "version": "v1",
        "data_date": DATA_DAY, "observed_at": info["cutoff"], "row_count": 1,
        "complete": True, "temperature_schema": 1,
        "groups": [{
            "name": group["name"], "strength": board_strength, "row_date": DATA_DAY,
            "market": "US", "temperature": temperature,
        }],
    }
    evidence = collection["evidence"]
    evidence[f"/{direction}/0/board_strength"]["value"] = board_strength
    boundary = 20 if short else 80
    outside = 21 if short else 79
    asset["strength"] = outside if case == "outside" else boundary
    if case.startswith("raw-local-"):
        asset["strength"] = board_strength
    prefix = f"/{direction}/0/direct/0"
    evidence[f"{prefix}/strength"]["value"] = asset["strength"]
    if case == "missing":
        asset["strength"] = evidence[f"{prefix}/strength"]["value"] = None
    elif case == "withdrawn":
        evidence[f"{prefix}/local_strength"] = receipt("ABC", None) | {
            "state": "withdrawn",
        }
    elif case == "unverified":
        evidence[f"{prefix}/strength"]["version"] = "wrong-version"
    elif case.startswith("formatted-"):
        value = {
            "formatted-boundary": "0 / 100" if short else "90 / 100",
            "formatted-weak": f"{outside} / 100",
            "formatted-malformed": "8__0 / 100",
            "formatted-plus": "+0 / 100" if short else "+80 / 100",
            "formatted-point": "0. / 100" if short else "80. / 100",
        }[case]
        asset["strength"] = evidence[f"{prefix}/strength"]["value"] = value
    if short:
        [selected] = selection["instruments"]
        selected.update(previous="凉", current="寒", labels="凉转寒")
        raw = json.loads(snapshot.read_bytes())
        raw["data"][0].update(
            trendTemperaturePrev="凉", trendTemperatureCurr="寒", tickerLabels="凉转寒",
        )
        private_input(snapshot.parent, snapshot.name, raw)
        selection["field_records"]["ABC"]["sha256"] = sha256(
            snapshot.read_bytes(),
        ).hexdigest()
    if case.startswith("official-"):
        from datetime import date, timedelta

        [selected] = selection["instruments"]
        native = {
            "tmId": selected["id"], "asset": selected["market"],
            "tickerSymbol": selected["code"], "asOfDate": DATA_DAY,
            "trendStrengthGlobalCurr": (
                61 if short else 39
            ) if case == "official-score" else boundary,
        }
        if case == "official-owner":
            native["tmId"] = "OTHER"
        elif case == "official-date":
            previous_day = date.fromisoformat(DATA_DAY) - timedelta(days=1)
            native["asOfDate"] = previous_day.isoformat()
        source = private_input(edition, "global-strength.json", {"data": [native]})
        selection["field_records"]["global-strength"] = {
            "identity": {key: native[key] for key in (
                "tmId", "asset", "tickerSymbol", "asOfDate",
            )},
            "version": "old" if case == "official-version" else "v1",
            "source": f"{DAY}/v02/{source.name}", "location": "$.data[0]",
            "fields": ["trendStrengthGlobalCurr"],
            "sha256": sha256(source.read_bytes()).hexdigest(),
        }
        if case == "official-unversioned":
            del selection["field_records"]["global-strength"]["version"]
        selected["field_refs"]["trendStrengthGlobalCurr"] = "global-strength"
    if case.startswith("raw-local-"):
        [selected] = selection["instruments"]
        raw_identity = {
            "tmId": selected["id"], "asset": selected["market"],
            "tickerSymbol": selected["code"], "asOfDate": DATA_DAY,
        }
        key = "trendStrengthLocalCurr"
        value = outside if case == "raw-local-weak" else boundary
        source = private_input(
            edition, "local-strength.json", {"data": [raw_identity | {key: value}]},
        )
        proof = {
            "identity": raw_identity,
            "source": f"{DAY}/v02/{source.name}", "location": "$.data[0]",
            "fields": [key], "sha256": sha256(source.read_bytes()).hexdigest(),
        }
        if case != "raw-local-unversioned":
            proof["version"] = "v1"
        selection["field_records"]["local-strength"] = proof
        selected["field_refs"][key] = "local-strength"

    good_receipt = case in (
        "boundary", "raw-conflict", "formatted-boundary",
    ) or case.startswith(("official-", "raw-local-"))
    rows, skipped = candidates(report_data, facts)
    assert [row["instrument_id"] for row in rows] == (["ABC"] if good_receipt else [])
    assert skipped == ([] if good_receipt else [
        {"code": "ABC", "reason": "member_strength_ineligible"},
    ])

    class ShortOpenD(PlanningOpenD):
        def get_market_snapshot(self, **params):
            status, items = super().get_market_snapshot(**params)
            items[0].update(enable_short_sell=True, short_available_volume=1000)
            return status, items

    sdk = ShortOpenD()
    broker = FutuPaperBroker(paper_settings(), sdk=sdk)
    produced, planned = produce(
        report_data, selection, info, edition.parents[1], broker, PREOPEN,
    )
    rows, skipped = candidates(produced, planned)
    allowed = case in (
        "boundary", "official-valid", "formatted-boundary", "raw-local-valid",
    )
    expected = ["ABC"] if allowed else []
    assert [row["instrument_id"] for row in rows] == expected
    if not allowed:
        assert {"code": "ABC", "reason": "member_strength_ineligible"} in skipped
        assert sdk.quote_calls == sdk.calls == []
    assert sdk.writes == []
    opening = {"instrument_id": "ABC", "market": "US", "product": "stock",
               "direction": direction, "signal_date": DATA_DAY,
               "code": "US.ABC", "group": group["name"]}
    assert plan_opening_strengths_verified(
        report_data, selection, None, {"lines": [opening]}, edition.parents[1], info,
    ) is allowed
    historical, _ = candidates(
        report_data | {"selection_mode": "legacy-two-seat"}, facts,
    )
    assert [row["instrument_id"] for row in historical] == ["ABC"]


@pytest.mark.parametrize(
    ("component_score", "native_scores", "withdrawn", "allowed"),
    [
        (82, {"strength": 39}, False, False),
        (82, {"strength": 91}, False, False),
        (82, {"strength": 82}, True, False),
        (None, {"strength": 82, "trendStrengthLocalCurr": 91}, False, False),
        (82, {"strength": "82.0", "trendStrengthLocalCurr": 82}, False, True),
        (None, {"strength": "82.0", "trendStrengthLocalCurr": 82}, False, True),
    ],
)
def test_member_strength_proof_rejects_native_withdrawal_and_conflicting_scores(
    tmp_path, component_score, native_scores, withdrawn, allowed,
):
    from hashlib import sha256

    from test_paper_entry import dec8_bridge, private_input

    from trend_v3.paper_facts import verify_member_page_strength

    report, selection, _ = dec8_bridge(tmp_path, [("A股", 85, "green", [
        (
            "600887.SH", "伊利股份", component_score, "热", "stock",
            ["温转热"], "qualified",
        ),
    ])])
    [row] = selection["daily_bridge"]["observations"]
    path = tmp_path / row["sources"][0]["path"]
    raw = json.loads(path.read_bytes())
    raw["data"][0].update(native_scores, withdrawn=withdrawn)
    private_input(path.parent, path.name, raw)
    row["sources"][0]["sha256"] = sha256(path.read_bytes()).hexdigest()
    assert verify_member_page_strength(report, selection, row, tmp_path) is allowed


@pytest.mark.parametrize(
    ("group_name", "market", "kind", "code", "factor", "flag"),
    [
        ("美股", "US", "stock", "ABC", -1, {"inverse_proxy": True}),
        ("香港ETF", "US", "etf", "7376.HK", -1, {"proxy_mode": "inverse_long"}),
        ("港股", "HK", "etf", "7376.HK", -1, {"inverse_proxy": True}),
        ("香港ETF", "HK", "etf", "7376.HK", -2, {"proxy_mode": "inverse_long"}),
        ("香港ETF", "HK", "stock", "7376.HK", -1, {"inverse_proxy": True}),
    ],
)
def test_spoofed_inverse_flags_cannot_flip_short_member_direction(
    tmp_path, group_name, market, kind, code, factor, flag,
):
    from hashlib import sha256

    from test_hourly_collection import control
    from test_paper_entry import (
        dec8_bridge,
        private_input,
        report,
        retain_dec8_component,
    )

    from trend_v3.paper_evidence import member_page_strength_eligible
    from trend_v3.paper_facts import verify_member_page_strength

    display, _ = report(code, short=True, product=kind)
    [group] = display["short"]
    [asset] = group["direct"]
    group["name"] = group_name
    asset.update(
        market=market, strength=80, signal_events=["温转热"], inverse_factor=factor,
    )
    asset.update(flag)
    day, target = display["date"], display["board_date"]
    display.update(selection_mode="threshold-v1", cutoff=f"{day}T08:30:00+08:00")
    collection = display["collection"]
    collection["targets"][market] = target
    collection["target_evidence"][market] = collection["target_evidence"]["US"]
    collection["parent_board"] = {
        "state": "verified", "source": "fixture board", "version": "v1",
        "observed_at": f"{day}T08:00:00+08:00", "temperature_schema": 1,
        "groups": [{
            "name": group_name, "row_date": target, "market": market,
            "strength": 20, "temperature": "凉",
        }],
    }
    for field in ("trend", "strength", "signal_events"):
        proof = collection["evidence"][f"/short/0/direct/0/{field}"]
        proof.update(market=market, value=asset[field])

    projection, selection, _ = dec8_bridge(tmp_path, [(group_name, 20, "green", [
        (code, code, 80, "热", kind, ["温转热"], "qualified"),
    ])])
    [row] = selection["daily_bridge"]["observations"]
    row.update(market=market, direction="short", inverse_factor=factor, **flag)
    row["proxy_mode"] = "inverse_long"
    component_name = row["class_page_evidence"]["evidence_source"].split("#")[0]
    component = json.loads((tmp_path / component_name).read_bytes())
    component["records"][0].update(market=market, direction="short")
    retain_dec8_component(tmp_path, selection, component)
    labels = tmp_path / row["sources"][0]["path"]
    document = json.loads(labels.read_bytes())
    document["data"][0].update(asset=market, strength=80)
    private_input(labels.parent, labels.name, document)
    row["sources"][0]["sha256"] = sha256(labels.read_bytes()).hexdigest()

    projected, _ = control().dated_projection(display)
    assert projected["short"][0]["direct"][0]["watch_eligible"] is False
    assert not member_page_strength_eligible(row)
    assert not verify_member_page_strength(projection, selection, row, tmp_path)


@pytest.mark.parametrize(
    ("case", "global_score", "donor_scores", "allowed"),
    [
        ("alias-strength", 79, [85], True),
        ("wrong-signal", 79, [85], False),
        ("lookup-pending", 79, [85], False),
        ("local-conflict", 85, [82, 91], False),
        ("local-withdrawn", 85, [None], False),
        ("ordinary-null", 85, [], False),
        ("ordinary-omitted", 85, [], True),
        ("ordinary-proof-only", 85, [], False),
    ],
)
def test_reconciled_strength_reconsiders_only_the_strength_veto(
    case, global_score, donor_scores, allowed,
):
    from test_hourly_collection import control
    from test_paper_entry import report

    display, _ = report("ABC")
    day, target = display["date"], display["board_date"]
    display.update(selection_mode="threshold-v1", cutoff=f"{day}T08:30:00+08:00")
    [group] = display["long"]
    [asset] = group["direct"]
    collection = display["collection"]
    collection["parent_board"] = {
        "state": "verified", "source": "fixture board", "version": "v1",
        "observed_at": f"{day}T08:00:00+08:00", "temperature_schema": 1,
        "groups": [{
            "name": group["name"], "row_date": target, "market": "US",
            "strength": 85, "temperature": "温",
        }],
    }
    evidence = collection["evidence"]
    scope = {"version": "v1", "data_date": target}
    asset.update(strength=global_score, strength_scope=scope)
    evidence["/long/0/direct/0/strength"]["value"] = global_score
    if case.startswith("ordinary-"):
        asset.pop("strength_scope")
        if case == "ordinary-null":
            asset["local_strength"] = None
        elif case == "ordinary-proof-only":
            evidence["/long/0/direct/0/local_strength"] = (
                evidence["/long/0/direct/0/trend"] | {"value": None}
            )
    if case == "wrong-signal":
        asset["signal_events"] = ["凉转寒"]
        evidence["/long/0/direct/0/signal_events"]["value"] = ["凉转寒"]
    if case == "lookup-pending":
        asset["lookup"] = "pending"
    group["related"] = []
    for index, score in enumerate(donor_scores):
        state = "withdrawn" if score is None else "verified"
        donor = asset | {
            "direct_verified": False, "platform_match_verified": True,
            "local_strength": score, "signal_events": ["温转热"],
            "strength_evidence": {"local_strength": scope | {"state": state}},
        }
        donor.pop("lookup", None)
        group["related"].append(donor)
        for field in ("trend", "signal_events", "strength", "local_strength"):
            evidence[f"/long/0/related/{index}/{field}"] = (
                evidence["/long/0/direct/0/trend"] | {"value": donor[field]}
            )
            if field == "local_strength":
                evidence[f"/long/0/related/{index}/{field}"]["state"] = state
    api = control()
    projected, _ = api.dated_projection(display)
    primary = projected["long"][0]["direct"][0]
    if case == "alias-strength":
        assert primary["watch_eligible"] is False
    if case.startswith("ordinary-"):
        assert primary["watch_eligible"] is allowed
    [card] = api.reconciled_instruments(projected["long"][0])[0]
    assert card["watch_eligible"] is allowed
    if case in ("local-conflict", "local-withdrawn"):
        assert card["local_strength"] is None
        assert card["strength"] == "85"
    if case == "alias-strength":
        assert card["local_strength"] == "85"


def subpool_leaf_replay(hourly_api, tmp_path, *, sibling=False, initial_strength=85):
    from copy import deepcopy

    from test_daily_tab_schedule import group, member
    from test_t1_class_drilldown_gate import member_read, open_visual_class

    name, day = "港股", "2026-12-14"
    state = {}
    args = open_visual_class(hourly_api, tmp_path, state, group(
        name, market="HK", data_date=day, temperature="热", version="v2",
    ))
    manifest = member_read(hourly_api, state, args, name, [member(
        "A", name="A", market="HK", instrument_type="industry",
        data_date=day, temperature="热",
    )], class_version="v2", archive=True, subpool_directory=True)
    assert manifest["pending_subpools"] == ["A"]
    reread_state = deepcopy(state)
    hits = [
        member(code, market="HK", instrument_type="stock", data_date=day,
               strength=initial_strength, signals=["温转热"],
               detail_source=f"detail/{code}")
        for code in (["0700.HK", "3690.HK"] if sibling else ["0700.HK"])
    ]

    def leaf(rows, minute, *, rescan=True, **proof):
        return member_read(
            hourly_api, reread_state if rescan else state, args, name, rows,
            class_version="v2", archive=True, page="subpool_components",
            subpool="A", subpool_identity=["HK", "industry", "A"], minute=minute,
            **proof,
        )

    assert leaf(hits, 33, rescan=False)["complete"] is True
    return args, leaf, hits


@pytest.mark.parametrize("change", [
    "withdrawn", "withdrawn-tombstone", "duplicate", "duplicate-no-detail",
])
def test_subpool_later_withdrawal_or_conflict_revokes_only_affected_hit(
    visual, tmp_path, change,  # noqa: F811
):
    from test_t1_class_drilldown_gate import export_at

    args, leaf, (hit, sibling) = subpool_leaf_replay(visual, tmp_path, sibling=True)
    if change.startswith("duplicate"):
        duplicate = hit | {"strength": 88}
        if change == "duplicate-no-detail":
            hit = {key: value for key, value in hit.items() if key != "detail_source"}
            del duplicate["detail_source"]
        rows = [hit, duplicate, sibling]
    else:
        withdrawn = hit | {"withdrawn": True}
        if change == "withdrawn-tombstone":
            for field in ("strength", "signals", "temperature", "detail_source"):
                del withdrawn[field]
        rows = [withdrawn, sibling]
    later = leaf(rows, 34, tail_seen=False)
    assert later["status"] == "partial"
    exported = export_at(visual, args, "2026-12-14T17:35+08:00")
    active = exported["classes"]["港股"]
    assert [
        row["instrument_id"] for row in active["subpool_coverage"]["direct_hits"]
    ] == ["3690.HK"]
    assert [row["instrument_id"] for row in active["drilldown_candidates"]] == [
        "3690.HK",
    ]
    assert active["subpool_coverage"]["inverse_proxy_hits"] == []
    if change.startswith("duplicate"):
        [conflict] = later["stale_members"]
        assert conflict["instrument_id"] == hit["instrument_id"]
        assert conflict["status"] == "conflicting_identity"
        assert conflict["applicable"] is False
        assert active["pending_subpools"] == ["A"]
    else:
        [withdrawn] = [row for row in later["members"] if row.get("withdrawn")]
        assert withdrawn["removed"] is False
        assert withdrawn["hit"] is False


@pytest.mark.parametrize("initial_strength", [85, 79])
def test_partial_unreadable_subpool_strength_reopens_coverage_until_complete(
    visual, tmp_path, initial_strength,  # noqa: F811
):
    from test_t1_class_drilldown_gate import export_at

    args, leaf, [hit] = subpool_leaf_replay(
        visual, tmp_path, initial_strength=initial_strength,
    )
    before = export_at(visual, args, "2026-12-14T17:33:30+08:00")[
        "classes"
    ]["港股"]
    assert before["complete"] is True
    expected = [hit["instrument_id"]] if initial_strength == 85 else []
    assert [row["instrument_id"] for row in before["drilldown_candidates"]] == expected
    assert leaf([hit | {"strength": None}], 34)["status"] == "partial"
    pending = export_at(visual, args, "2026-12-14T17:34:30+08:00")["classes"]["港股"]
    assert pending["complete"] is False
    assert pending["subpool_coverage"]["completed_subpools"] == []
    assert pending["pending_subpools"] == ["A"]
    assert pending["subpool_coverage"]["zero_hit_complete"] is False
    assert pending["drilldown_candidates"] == []

    assert leaf([hit | {"strength": 79}], 35)["complete"] is True
    resolved = export_at(visual, args, "2026-12-14T17:35:30+08:00")["classes"]["港股"]
    assert resolved["complete"] is True
    assert resolved["pending_subpools"] == []
    assert resolved["subpool_coverage"]["zero_hit_complete"] is True
    assert resolved["drilldown_candidates"] == []


def series_strength_evidence(tmp_path, temperature, signals):
    from datetime import timedelta

    from test_paper_crypto_plan import NOW
    from test_paper_entry import DATA_DAY, frozen_bridge

    root, _, _, revision, selection = frozen_bridge(
        tmp_path, [("NVDA", "US", "qualified")], cutoff_at=NOW,
    )
    report = json.loads((revision / "reader-projection.json").read_bytes())
    [row] = selection["daily_bridge"]["observations"]
    report["long"][0]["direct"][0]["instrument_type"] = "option"
    row["instrument_type"] = "option"
    start, leaf_at = [
        (NOW - timedelta(minutes=minutes)).isoformat() for minutes in (3, 2)
    ]
    wrapper = {
        "instrument_id": "s2", "market": "US", "instrument_type": "option_series",
        "name": "S2", "removed": False, "strength": 85, "signals": signals,
        "temperature": temperature, "data_date": DATA_DAY,
    }
    manifest = {
        "group": row["group"], "version": ["class", "v2"], "row_date": DATA_DAY,
        "observed_at": start, "page_timestamp": start, "complete": True,
        "members": [wrapper],
    }
    contract = {
        "instrument_id": row["identity"], "code": row["code"], "market": "US",
        "instrument_type": "option", "data_date": DATA_DAY, "removed": False,
        "signals": ["温转热"], "strength": 85,
    }
    leaf = manifest | {
        "observed_at": leaf_at, "page_timestamp": leaf_at, "members": [contract],
        "series": "S2", "series_identity": ["US", "option_series", "s2"],
        "manifest_observed_at": start, "manifest_page_timestamp": start,
    }
    visual_doc = {
        "classes": {row["group"]: manifest | {"status": "complete"}},
        "member_observations": [manifest],
        "series_observations": [leaf],
    }
    return report, selection, root / "reports/_evidence", revision, visual_doc


def bind_series_strength_evidence(report, selection, revision, visual_doc):
    from hashlib import sha256

    from test_paper_entry import DAY, private_input, save_bridge_fixture

    [row] = selection["daily_bridge"]["observations"]
    path = private_input(revision, "visual-session.json", visual_doc)
    source = f"{DAY}/{revision.name}/{path.name}"
    row["sources"] = [{"path": source, "sha256": sha256(path.read_bytes()).hexdigest()}]
    row["facts"] = {"labels": {
        "value": ["温转热"], "source": (
            f"{source}#$.series_observations[0].members[0]#signals"
        ),
    }}
    save_bridge_fixture(revision, report, selection)
    return row


@pytest.mark.parametrize("leader_dead", [False, True])
def test_flat_option_series_requires_leader_dead_across_consumers(
    visual, tmp_path, leader_dead,  # noqa: F811
):
    from test_daily_tab_schedule import group, member
    from test_t1_class_drilldown_gate import member_read, open_visual_class

    from trend_v3.paper_facts import verify_member_page_strength
    from trend_v3.paper_visual_revision import required_children

    signals = ["温转热", "龙头已死"] if leader_dead else ["温转热"]
    report, selection, evidence, revision, doc = series_strength_evidence(
        tmp_path, "平", signals,
    )
    row = bind_series_strength_evidence(report, selection, revision, doc)
    manifest = doc["member_observations"][0]
    state = {}
    name, day = "港股期权", "2026-12-14"
    args = open_visual_class(visual, tmp_path / "hourly", state, group(
        name, market="HK", data_date=day, temperature="热", version="v2",
    ), archive=False)
    wrapper = member(
        "hk-series", market="HK", data_date=day, instrument_type="option_series",
        name="S2", temperature="平", strength=85, signals=signals,
    )
    observed = member_read(visual, state, args, name, [wrapper], class_version="v2")
    assert (
        bool(observed.get("pending_series")),
        bool(required_children(manifest, "long", "series")),
        verify_member_page_strength(report, selection, row, evidence),
    ) == (leader_dead,) * 3


@pytest.mark.parametrize(("change", "allowed"), [
    ("weak", False), ("withdrawn", False), ("conflict", False),
    ("aliased-market", False), ("other-market", True),
    ("other-identity", True), ("other-version", True),
])
def test_later_partial_option_series_revokes_only_current_strength_proof(
    tmp_path, change, allowed,
):
    from datetime import timedelta

    from test_paper_crypto_plan import NOW

    from trend_v3.paper_facts import retained_bridge, verify_member_page_strength

    report, selection, evidence, revision, doc = series_strength_evidence(
        tmp_path, "热", ["温转热"],
    )
    [manifest] = doc["member_observations"]
    [wrapper] = manifest["members"]
    wrapper["strength"] = 80
    later_at = (NOW - timedelta(minutes=1)).isoformat()
    later = manifest | {
        "observed_at": later_at, "page_timestamp": later_at, "complete": False,
        "members": [wrapper | {"strength": 79}],
    }
    if change == "withdrawn":
        later["members"] = [wrapper | {"withdrawn": True}]
    elif change == "conflict":
        later["members"] = []
        later["stale_members"] = [wrapper | {"status": "conflicting_identity"}]
    elif change == "other-identity":
        later["members"][0].update(instrument_id="other-series", name="other")
    elif change == "aliased-market":
        later["members"][0]["market"] = "美股"
    elif change == "other-market":
        later["members"][0]["market"] = "HK"
    elif change == "other-version":
        later["version"] = ["class", "old"]
    doc["member_observations"].append(later)
    row = bind_series_strength_evidence(report, selection, revision, doc)
    info = json.loads((revision / "report-verification.json").read_bytes())
    assert retained_bridge(report, selection, info, evidence, for_paper=False) == [row]
    assert retained_bridge(report, selection, info, evidence, for_paper=True) == [row]
    assert verify_member_page_strength(report, selection, row, evidence) is allowed


@pytest.mark.parametrize("parent_field", [True, False])
def test_parent_class_rejects_underscore_strength_before_numeric_conversion(
    parent_field,
):
    from test_hourly_collection import control
    from test_paper_entry import report

    from trend_v3.paper_evidence import (
        parent_class_entry_gap,
        strength_meets_direction,
        strength_score,
    )

    display, _ = report("ABC")
    day, target = display["date"], display["board_date"]
    display.update(selection_mode="threshold-v1", cutoff=f"{day}T08:30:00+08:00")
    [group] = display["long"]
    row = {
        "group": group["name"], "market": "US",
        "target_day": target, "direction": "long",
    }
    parent_row = {
        "name": group["name"], "row_date": target, "market": "US", "temperature": "温",
    }
    display["collection"]["parent_board"] = {
        "state": "verified", "version": "v1", "source": "fixture board",
        "observed_at": f"{day}T08:00:00+08:00", "groups": [parent_row],
    }
    if parent_field:
        display["collection"]["parent_board"]["temperature_schema"] = 1
        parent_row["strength"] = "8__0"
        projected, _ = control().dated_projection(display)
        assert not projected["long"][0]["direct"][0]["watch_eligible"]
    else:
        group["board_strength"] = "8__0"
    assert strength_score("8__0") is None
    assert not strength_meets_direction("8__0", "long")
    assert parent_class_entry_gap(display, row) == "parent_class_strength_ineligible"


@pytest.mark.parametrize("surface", [
    "interactive", "scheduled-danger", "dispatch", "dispatch-race", "stalled-open",
])
def test_stale_opening_is_independent_in_an_existing_mixed_plan(
    tmp_path, monkeypatch, capsys, delivery_host, surface,  # noqa: F811
):
    from datetime import timedelta
    from hashlib import sha256

    from test_held_exit import open_stock, publish_exit_edition, use_calendar_response
    from test_paper_approval import request_for
    from test_paper_entry import (
        DAY,
        NATIVE_LAUNCH,
        RELEASE,
        BridgeOpenD,
        approval,
        frozen_bridge,
        private_input,
        seed_legacy_security_plan,
        update_selection,
    )

    from trend_v3 import paper_cli
    from trend_v3.paper_approval import (
        ActionSigner,
        ApprovalConfig,
        ApprovalService,
        ApprovalStaleError,
    )

    _, _, _, captured, _ = frozen_bridge(tmp_path / "capture", [
        ("698887.SH", "CN", "qualified"), ("697776.SH", "CN", "qualified"),
    ])
    sdk = BridgeOpenD()
    root, live, _, clock, call = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    use_calendar_response(sdk, monkeypatch)
    place_order = sdk.place_order

    def place(**params):
        status, rows = place_order(**params)
        rows[0]["order_id"] = f"strength-mixed-{len(sdk.writes)}"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", place)
    clock.at += timedelta(seconds=4)
    publish_exit_edition(
        tmp_path, root, live, clock.at, ["危险信号"], delivery_host, monkeypatch,
        calendar_sdk=sdk, opening_source=captured, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH", prepare_only=True,
    )
    edition = root / "reports/_evidence" / DAY / "v03"
    report = json.loads((edition / "reader-projection.json").read_bytes())
    selection = json.loads((edition / "selection-evidence.json").read_bytes())
    weak, _ = selection["daily_bridge"]["observations"]
    raw_name = "bridge-fixture-native.json"
    raw = json.loads((edition / raw_name).read_bytes())
    raw["data"][0]["strength"] = 80
    raw_digest = sha256(private_input(edition, raw_name, raw).read_bytes()).hexdigest()
    for row in selection["daily_bridge"]["observations"]:
        row["sources"][0]["sha256"] = raw_digest
    record = {
        "state": "verified", "identity": weak["identity"], "code": weak["code"],
        "market": "CN", "instrument_type": "stock", "report_date": DAY,
        "data_date": weak["target_day"], "group": weak["group"], "direction": "long",
        "class_page_version": "mixed-v1", "class_page_strength": 80,
    }
    document = {"board_version": report["board_version"], "records": [record]}
    component = private_input(edition, "component-observations.json", document)
    path = str(component.relative_to(edition.parents[1]))
    selection["daily_bridge"]["display_sources"] = [
        {"path": path, "sha256": sha256(component.read_bytes()).hexdigest()},
    ]
    weak["class_page_evidence"] = {
        "state": "verified", "class_page_version": "mixed-v1",
        "class_page_strength": 80, "evidence_source": f"{path}#records[0]",
    }
    update_selection(edition, selection)
    assert delivery_host.host_sync_once(
        tmp_path, DAY, NATIVE_LAUNCH, clock.at.timestamp(),
    )["uploaded"] is True
    state = tmp_path / ".config/trend-animals/daily-state"
    assert not (state / f"{DAY}.paper-handoff.json").exists()
    assert call("plan") == 0
    published = json.loads(capsys.readouterr().out)
    service = ApprovalService(
        ApprovalConfig(home=tmp_path, data_root=root, release_pin=RELEASE),
        ActionSigner(b"test-key" * 4), clock=lambda: clock.at,
        broker_factory=lambda: paper_cli.build_broker(
            tmp_path, paper_cli.settings(tmp_path), clock=lambda: clock.at,
        ),
    )
    plan, _ = service._current(DAY)
    assert plan["id"] == published["id"]
    if surface.startswith("dispatch"):
        plan, _ = seed_legacy_security_plan(service, DAY)
    lines = {line["code"]: line for line in plan["lines"]}
    assert {code: line.get("action") for code, line in lines.items()} == {
        "SH.698887": None, "SH.697776": None, "SH.699998": "exit-long",
    }
    stale, healthy = lines["SH.698887"], lines["SH.697776"]
    clock.at += timedelta(seconds=1)

    def supersede():
        record["class_page_strength"] = 79
        private_input(edition, component.name, document)

    if surface == "stalled-open":
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from trend_v3 import paper_approval

        entered, release = Event(), Event()
        snapshot = sdk.get_market_snapshot

        def stall_open(*, code_list):
            if code_list == [stale["code"]]:
                entered.set()
                assert release.wait(10)
            return snapshot(code_list=code_list)

        monkeypatch.setattr(sdk, "get_market_snapshot", stall_open)
        monkeypatch.setattr(paper_approval, "APPROVAL_READ_SECONDS", 5)
        inspection = service.inspect_report(DAY)
        [opening] = [
            item for item in inspection["items"] if item["code"] == stale["code"]
        ]
        held = lines["SH.699998"]
        reply = approval(
            plan, at=clock.at, selection=[held], event_id="held-reply",
            late_timing_disclosed=True, interactive_immediate=True,
            delivered_at=clock.at.isoformat(), owner=plan["owner"],
            session=plan["session"], author="Ray",
        )
        scope = service._plan_scope(DAY, plan, target_revision=plan["report_version"])
        with ThreadPoolExecutor() as pool:
            pending = pool.submit(service.decide, **request_for(opening, inspection))
            try:
                assert entered.wait(3)
                with service._live(scope, DAY, reply=reply) as entry:
                    recorded = entry.record_reply(plan["id"], reply, now=clock.at)
                    assert recorded["recorded"]
                    [exit_order] = entry.submit(
                        plan["id"], item=held["item"], now=clock.at, late_reply=reply,
                    )
                    assert exit_order["state"] == "active"
                    sdk.history.append(sdk.writes[-1] | {
                        "order_id": "strength-mixed-2", "order_status": "FILLED_ALL",
                        "dealt_qty": 100, "dealt_avg_price": "20",
                    })
                    sdk.positions = []
                    [closed] = entry.reconcile(
                        plan["id"], now=clock.at, items={held["item"]},
                    )
                    assert closed["state"] == "filled" and closed["reconciled"]
                assert not pending.done()
                assert [row["code"] for row in sdk.writes] == ["SH.699998", "SH.699998"]
            finally:
                release.set()
            assert pending.result(5)["item"]["state"] == "active"
        assert [row["code"] for row in sdk.writes] == [
            "SH.699998", "SH.699998", "SH.698887",
        ]
    elif surface.startswith("dispatch"):
        reply = approval(
            plan, at=clock.at, selection=[stale, healthy], event_id="mixed-approval",
            late_timing_disclosed=True, delivered_at=clock.at.isoformat(),
            owner=plan["owner"], session=plan["session"],
        )
        scope = service._plan_scope(DAY, plan, target_revision=plan["report_version"])
        with service._live(scope, DAY, reply=reply) as entry:
            assert entry.record_reply(plan["id"], reply, now=clock.at)["recorded"]
            if surface == "dispatch-race":
                prepare = entry.prepare_order

                def prepare_after_revocation(line, **kwargs):
                    if line["code"] == stale["code"]:
                        supersede()
                    return prepare(line, **kwargs)

                monkeypatch.setattr(entry, "prepare_order", prepare_after_revocation)
            else:
                supersede()
            outcomes = entry.submit(plan["id"], now=clock.at, late_reply=reply)
        by_item = {row["item"]: row for row in outcomes}
        assert by_item[stale["item"]]["state"] == "skipped"
        assert by_item[stale["item"]]["reason"] == "report_revised_or_unverified"
        assert by_item[healthy["item"]]["state"] in {"active", "filled"}, {
            row["code"]: row.get("reason") for row in outcomes
        }
        assert [row["code"] for row in sdk.writes] == ["SH.699998", "SH.697776"]
    elif surface == "interactive":
        def decide(line, action):
            expires = clock.at + timedelta(minutes=1)
            args = {
                "report_date": DAY, "revision": plan["report_version"],
                "plan_id": plan["id"], "item_id": line["item"], "action": action,
            }
            signed = service.signer.sign_decision(
                **args, issued_at=clock.at, expires_at=expires, round_number=0,
            )
            return service.decide(
                **args, signature=signed, issued_at=clock.at.isoformat(),
                expires_at=expires.isoformat(), now=clock.at,
            )

        supersede()
        with pytest.raises(ApprovalStaleError):
            decide(stale, "approve")
        assert decide(stale, "deny")["item"]["state"] == "denied"
        approved = decide(healthy, "approve")
        assert approved["status"] == "ok"
    else:
        supersede()
        inspection = service.inspect_report(DAY)
        [held] = [item for item in inspection["items"] if item["code"] == "SH.699998"]
        assert service.decide(**request_for(held, inspection))["status"] == "ok"
        assert [(row["code"], row["trd_side"]) for row in sdk.writes] == [
            ("SH.699998", "BUY"), ("SH.699998", "SELL"),
        ]


@pytest.mark.parametrize("date_missing", [True, False])
def test_class_withdrawal_revokes_the_hit_and_a_dated_member_can_return(
    visual, tmp_path, date_missing,  # noqa: F811
):
    from copy import deepcopy
    from hashlib import sha256

    from test_daily_tab_schedule import group, member
    from test_t1_class_drilldown_gate import (
        export_at,
        member_read,
        open_visual_class,
        pool_path,
        write_private_json,
    )

    name, day = "港股", "2026-12-14"
    state = {}
    args = open_visual_class(visual, tmp_path, state, group(
        name, market="HK", data_date=day, temperature="热", version="v2",
    ))
    first, sibling = [
        member(code, market="HK", instrument_type="stock", data_date=day,
               strength=score, signals=["温转热"], detail_source=f"detail/{code}")
        for code, score in (("0700.HK", 85), ("3690.HK", 88))
    ]

    def scan(rows, minute, **proof):
        return member_read(
            visual, deepcopy(state), args, name, rows, minute=minute,
            class_version="v2", archive=True, **proof,
        )

    def retain_comparison():
        path = pool_path(args)
        pool = load_daily_pool(path, args.day)
        acquisition = write_private_json(path.parent / "board-acquisition.json", {
            **pool["board_observations"][-1], "mode": "fresh", "report_date": args.day,
            "attempted": True, "launch": args.launch,
            "hourly_comparison_members": pool["member_observations"][-1:],
        })
        write_private_json(path.parent / "daily-completion.json", {
            "report_date": args.day, "launch": args.launch, "acquisition": {
                "visual_status": "complete",
                "proof_sha256": sha256(acquisition.read_bytes()).hexdigest(),
            },
        })

    assert scan([first, sibling], 32)["complete"]
    retain_comparison()
    withdrawn = first | {"withdrawn": True}
    if date_missing:
        withdrawn["data_date"] = None
    later = scan([withdrawn, sibling], 33)
    assert later["complete"] is (not date_missing)
    bucket = "missing_date_proof_members" if date_missing else "members"
    [marker] = [row for row in later[bucket] if row["instrument_id"] == "0700.HK"]
    assert marker["withdrawn"] is True and marker["removed"] is False
    if date_missing:
        assert marker["data_date"] is None and marker["applicable"] is False
    else:
        assert {"instrument_id": "0700.HK", "kind": "withdrawn"} in later["changes"]
    exported = export_at(visual, args, f"{day}T17:33:30+08:00")
    active = exported["classes"][name]["drilldown_candidates"]
    assert [row["instrument_id"] for row in active] == ["3690.HK"]
    if date_missing:
        [archived] = exported["member_observations"][-1]["missing_date_proof_members"]
        assert archived["instrument_id"] == "0700.HK"
        return
    retain_comparison()
    recovered = scan([first | {"strength": 86}, sibling], 34)
    assert recovered["complete"] is True
    assert {"instrument_id": "0700.HK", "kind": "added"} in recovered["changes"]
    assert {row["instrument_id"] for row in recovered["drilldown_candidates"]} == {
        "0700.HK", "3690.HK",
    }


@pytest.mark.parametrize("change", [
    "new-unreadable", "new-conflict", "passing-change", "crossing", "new-qualifying",
    "extra-signal-tag",
])
def test_partial_subpool_requires_complete_proof_for_new_or_changed_members(
    visual, tmp_path, change,  # noqa: F811
):
    from test_t1_class_drilldown_gate import export_at

    score = 85 if change in {"passing-change", "extra-signal-tag"} else 79
    args, leaf, [original] = subpool_leaf_replay(
        visual, tmp_path, initial_strength=score,
    )
    new = original | {"instrument_id": "3690.HK", "detail_source": "detail/3690"}
    if change == "passing-change":
        partial = [original | {"strength": 86}]
        resolved = partial
        expected = ["0700.HK"]
    elif change == "extra-signal-tag":
        partial = resolved = [original | {"signals": ["温转热", "开香槟"]}]
        expected = ["0700.HK"]
    elif change == "crossing":
        partial = resolved = [original | {"strength": 80}]
        expected = ["0700.HK"]
    elif change == "new-qualifying":
        partial = [new | {"strength": 80}]
        resolved = [original, *partial]
        expected = ["3690.HK"]
    else:
        partial = (
            [new | {"strength": None}] if change == "new-unreadable"
            else [new | {"strength": 80}, new | {"strength": 86}]
        )
        resolved = [original, new | {"strength": 78}]
        expected = []
    assert leaf(partial, 34, tail_seen=False)["status"] == "partial"
    active = export_at(visual, args, "2026-12-14T17:34:30+08:00")["classes"]["港股"]
    assert active["complete"] is False
    assert active["pending_subpools"] == ["A"]
    assert not active["subpool_coverage"]["zero_hit_complete"]
    assert not active["drilldown_candidates"]
    assert leaf(resolved, 35)["complete"] is True
    active = export_at(visual, args, "2026-12-14T17:35:30+08:00")["classes"]["港股"]
    assert active["complete"] is True
    assert active["pending_subpools"] == []
    assert [row["instrument_id"] for row in active["drilldown_candidates"]] == expected


def test_partial_subpool_return_to_original_strength_reopens_pending(
    visual, tmp_path,  # noqa: F811
):
    from test_t1_class_drilldown_gate import export_at

    args, leaf, [hit] = subpool_leaf_replay(visual, tmp_path)
    assert leaf([hit | {"strength": 79}], 34, tail_seen=False)["status"] == "partial"
    weak = export_at(visual, args, "2026-12-14T17:34:30+08:00")["classes"]["港股"]
    assert not weak["drilldown_candidates"]
    assert leaf([hit], 35, tail_seen=False)["status"] == "partial"
    pending = export_at(visual, args, "2026-12-14T17:35:30+08:00")["classes"]["港股"]
    assert pending["complete"] is False
    assert pending["subpool_coverage"]["zero_hit_complete"] is False
    assert pending["pending_subpools"] == ["A"]
    assert not pending["drilldown_candidates"]
    assert leaf([hit], 36)["complete"] is True
    complete = export_at(visual, args, "2026-12-14T17:36:30+08:00")["classes"]["港股"]
    assert complete["complete"] is True
    assert complete["pending_subpools"] == []
    assert [row["instrument_id"] for row in complete["drilldown_candidates"]] == [
        "0700.HK",
    ]


@pytest.mark.parametrize("temperature_proof", [
    "complete", "partial-with-baseline", "partial-without-baseline",
    "partial-target-mismatch", "completed-target-match", "completed-target-mismatch",
    "manifest-target-mismatch",
])
def test_pending_subpool_retains_only_healthy_paper_opening_and_exit(
    tmp_path, monkeypatch, capsys, delivery_host, visual, temperature_proof,  # noqa: F811
):
    from copy import deepcopy
    from datetime import timedelta
    from hashlib import sha256

    from test_daily_tab_schedule import group, member
    from test_held_exit import open_stock, publish_exit_edition, use_calendar_response
    from test_paper_entry import (
        DATA_DAY,
        DAY,
        BridgeOpenD,
        frozen_bridge,
        private_input,
        update_selection,
    )
    from test_t1_class_drilldown_gate import (
        board_read,
        export_at,
        member_read,
        replay_args,
    )

    from trend_v3 import paper_cli
    from trend_v3.paper_exit import retained_exits
    from trend_v3.paper_facts import (
        preflight_observations,
        retained_bridge,
        verify_member_page_strength,
    )

    _, _, _, capture, opening = frozen_bridge(tmp_path / "capture", [
        ("697776.SH", "CN", "qualified"),
    ])
    [expected] = opening["daily_bridge"]["observations"]
    name = expected["group"]
    sdk = BridgeOpenD()
    root, live, _, clock, _ = open_stock(tmp_path, monkeypatch, capsys, cn_sdk=sdk)
    use_calendar_response(sdk, monkeypatch)
    clock.at += timedelta(seconds=4)
    publish_exit_edition(
        tmp_path, root, live, clock.at, ["危险信号"], delivery_host, monkeypatch,
        calendar_sdk=sdk, opening_source=capture, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH", prepare_only=True,
    )

    hourly = tmp_path / "hourly"
    hourly.mkdir(mode=0o700)
    state = {}
    start, args = [
        replay_args(hourly, hour, observed_day=DATA_DAY, day=DAY)
        for hour in ("16", "17")
    ]
    parent = group(
        name, market="CN", data_date=DATA_DAY, temperature="热", version="v2",
    )
    for slot, version in ((start, "v1"), (args, "v2")):
        board_read(
            visual, state, slot, [parent | {"version": version}],
            applicability={"builtin": True}, archive=True,
        )
    assert member_read(visual, state, args, name, [member(
        "A", name="A", market="CN", instrument_type="industry", data_date=DATA_DAY,
        temperature="热",
    )], class_version="v2", subpool_directory=True, archive=True)["pending_subpools"]
    in_flight = deepcopy(state)
    code = expected["code"]
    rows = [
        member(
            owner, market="CN", instrument_type="stock", data_date=DATA_DAY,
            temperature="热", strength=85, signals=["温转热"],
            source="frames/member.png", detail_source="frames/detail.png",
        ) | {"code": symbol}
        for owner, symbol in [("lost", "698887.SH"), (expected["identity"], code)]
    ]
    scope = dict(
        class_version="v2", page="subpool_components", subpool="A", archive=True,
        subpool_identity=["CN", "industry", "A"],
    )
    assert member_read(visual, state, args, name, rows, minute=33, **scope)["complete"]
    if temperature_proof.startswith("completed-target-"):
        early = export_at(visual, args, f"{DATA_DAY}T17:33:30+08:00")
        completed = early["classes"][name]
    assert not member_read(
        visual, in_flight, args, name, [rows[0] | {"strength": None}, rows[1]],
        minute=34, **scope,
    )["complete"]
    doc = export_at(visual, args, f"{DATA_DAY}T17:35+08:00")
    coverage = doc["classes"][name]["subpool_coverage"]
    assert coverage["completed_subpools"] == []
    assert coverage["pending_subpools"] == ["A"]
    assert [hit["code"] for hit in coverage["direct_hits"]] == [code]
    if temperature_proof.startswith("completed-target-"):
        doc["classes"][name] = completed

    evidence = root / "reports/_evidence"
    edition = evidence / DAY / "v03"
    frames = edition.parent / "frames"
    frames.mkdir(mode=0o700, exist_ok=True)
    sources = [
        private_input(frames, frame, {"synthetic": frame})
        for frame in ("member.png", "detail.png")
    ]
    if temperature_proof == "partial-without-baseline":
        doc["subpool_observations"].pop(0)
        sources.append(edition / "bridge-fixture-native.json")
    elif "target-" in temperature_proof:
        baseline, partial = doc["subpool_observations"]
        [manifest] = [
            scan for scan in doc["member_observations"]
            if scan.get("subpool_directory") is True and scan["group"] == name
        ]
        targets = baseline.get("member_targets") or {}
        baseline["member_targets"] = targets | {"HK": DATA_DAY}
        partial["member_targets"] = targets | {
            "HK": DAY if temperature_proof in {
                "partial-target-mismatch", "completed-target-mismatch",
            } else DATA_DAY,
        }
        manifest["member_targets"] = targets | {
            "HK": DAY if temperature_proof == "manifest-target-mismatch" else DATA_DAY,
        }
        doc["classes"][name]["member_targets"] = manifest["member_targets"]
    sources.append(private_input(edition, "visual-session.json", doc))
    selection = json.loads((edition / "selection-evidence.json").read_bytes())
    report = json.loads((edition / "reader-projection.json").read_bytes())
    [row] = selection["daily_bridge"]["observations"]
    row["sources"] = [
        {
            "path": str(path.relative_to(evidence)),
            "sha256": sha256(path.read_bytes()).hexdigest(),
        }
        for path in sources
    ]
    native = f"{DAY}/v03/visual-session.json#$.subpool_observations[0].members"
    if temperature_proof != "partial-without-baseline":
        row["facts"]["labels"]["source"] = f"{native}[1]#signals"
    temperature_source = native
    if temperature_proof == "partial-with-baseline" or "target-" in temperature_proof:
        temperature_source = native.replace(
            "subpool_observations[0]", "subpool_observations[1]",
        )
    row["facts"]["current"]["source"] = f"{temperature_source}[1]#temperature"
    update_selection(edition, selection)
    info = json.loads((edition / "report-verification.json").read_bytes())
    if temperature_proof == "partial-without-baseline" or temperature_proof.endswith(
        "mismatch",
    ):
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            retained_bridge(report, selection, info, evidence, for_paper=True)
        return
    assert retained_bridge(report, selection, info, evidence, for_paper=True) == [row]
    assert verify_member_page_strength(report, selection, row, evidence)
    lost = deepcopy(row)
    lost.update(identity="lost", code="698887.SH")
    lost["facts"]["labels"]["source"] = f"{native}[0]#signals"
    lost["facts"]["current"]["source"] = f"{native}[0]#temperature"
    assert not verify_member_page_strength(report, selection, lost, evidence)
    broker = paper_cli.build_broker(tmp_path, paper_cli.settings(tmp_path))
    facts = preflight_observations(
        [row], report, selection, evidence, broker, clock.at, allow_late=True,
    )
    assert facts[row["projection_path"]]["route"]["value"]["code"] == "SH.697776"
    [held] = retained_exits(report, selection, info, edition)
    assert held["code"] == "SH.699998"


@pytest.mark.parametrize("shadow", ["other-code", "unseated", "ambiguous"])
def test_direct_opening_strength_uses_the_exact_eligible_card(tmp_path, shadow):
    from copy import deepcopy
    from hashlib import sha256

    from test_paper_entry import DATA_DAY, DAY, daily_files, private_input, report

    from trend_v3.paper_facts import direct_opening_strengths_verified

    display, _ = report("ABC")
    root, _, snapshot = daily_files(tmp_path, display)
    edition = root / "reports/_evidence" / DAY / "v02"
    selection = json.loads((edition / "selection-evidence.json").read_bytes())
    info = json.loads((edition / "report-verification.json").read_bytes())
    display.update(selection_mode="threshold-v1", cutoff=info["cutoff"])
    [group] = display["long"]
    [asset] = group["direct"]
    display["collection"]["parent_board"] = {
        "state": "verified", "source": "fixture board", "version": "v1",
        "data_date": DATA_DAY, "observed_at": info["cutoff"], "row_count": 1,
        "complete": True, "temperature_schema": 1,
        "groups": [{
            "name": group["name"], "strength": group["board_strength"],
            "row_date": DATA_DAY, "market": "US", "temperature": "温",
        }],
    }
    evidence = display["collection"]["evidence"]
    line = {
        "code": "US.ABC", "group": group["name"], "instrument_id": "ABC",
        "market": "US", "product": "stock", "direction": "long",
        "signal_date": DATA_DAY,
    }
    assert direct_opening_strengths_verified(
        display, selection, [line], edition.parents[1], info,
    )
    strength_path = "/long/0/direct/0/strength"
    asset["strength"] = evidence[strength_path]["value"] = 79
    impostor = asset | {"strength": 85}
    alternate_prefix = "/long/0/direct/1"
    if shadow == "unseated":
        display["long"].append(group | {
            "name": "Unseated group", "seat": 4, "direct": [impostor],
        })
        alternate_prefix = "/long/1/direct/0"
    else:
        group["direct"].append(impostor)
    for field in ("signal_events", "trend", "strength"):
        evidence[f"{alternate_prefix}/{field}"] = (
            evidence[f"/long/0/direct/0/{field}"] | {"value": impostor[field]}
        )

    [selected] = selection["instruments"]
    alternate = deepcopy(selected)
    if shadow == "other-code":
        impostor["code"] = alternate["code"] = "XYZ"
        document = json.loads(snapshot.read_bytes())
        native = document["data"][0] | {"tickerSymbol": "XYZ"}
        source = private_input(edition, "same-id-other-code.json", {"data": [native]})
        record = deepcopy(selection["field_records"]["ABC"])
        record["identity"]["tickerSymbol"] = "XYZ"
        record.update(
            source=f"{DAY}/v02/{source.name}",
            sha256=sha256(source.read_bytes()).hexdigest(),
        )
        if "record" in record:
            record["record"]["tickerSymbol"] = "XYZ"
        selection["field_records"]["other-code"] = record
        alternate["field_refs"] = dict.fromkeys(alternate["field_refs"], "other-code")
    elif shadow == "unseated":
        alternate["group"] = "Unseated group"
    else:
        asset["strength"] = evidence[strength_path]["value"] = 85
    if shadow != "ambiguous":
        selection["instruments"].append(alternate)
    assert not direct_opening_strengths_verified(
        display, selection, [line], edition.parents[1], info,
    )


@pytest.mark.parametrize(("value", "expected"), [
    ("90 / 100", "90"), ("0 / 100", "0"), ("80.5 / 100", "80.5"), ("100 / 100", "100"),
    ("8__0", None), ("8__0 / 100", None), ("90/100", None), ("-1 / 100", None),
    ("101 / 100", None), ("NaN / 100", None), ("abc / 100", None), (False, None),
    ("+80 / 100", None), ("80. / 100", None),
    (" 80 ", None), (" 80 / 100 ", None),
    (-0.0, None), (0, "0"), (0.0, "0.0"), ("0", "0"),
])
def test_report_and_paper_share_the_exact_strength_scale_suffix(value, expected):
    from test_hourly_collection import control

    from trend_v3.paper_evidence import strength_score

    assert control().strength_value(value) == expected
    score = Decimal(expected) if expected is not None else None
    assert strength_score(value) == score


@pytest.mark.parametrize(("proof_gap", "eligible"), [
    ("none", True), ("normal-subpool", False), ("missing-subpool", False),
    ("missing-directory", False), ("negative-hit", False), ("missing-hit", False),
    ("different-day", False), ("inverse-list-only", True),
])
def test_report_requires_explicit_inverse_subpool_proof(proof_gap, eligible):
    from test_hourly_collection import control
    from test_paper_entry import report

    projection, _ = report("SQQQ", short=True, product="etf")
    day, target = projection["date"], projection["board_date"]
    projection.update(selection_mode="threshold-v1", cutoff=f"{day}T08:30:00+08:00")
    [group] = projection["short"]
    [card] = group["direct"]
    card.update(strength=80, signal_events=["温转热"], inverse_proxy=True)
    collection = projection["collection"]
    collection["parent_board"] = {
        "state": "verified", "source": "fixture parent", "version": "v1",
        "observed_at": f"{day}T08:00:00+08:00", "temperature_schema": 1,
        "groups": [{
            "name": group["name"], "row_date": target, "market": "US",
            "strength": 17, "temperature": "凉",
        }],
    }
    for field in ("strength", "signal_events"):
        collection["evidence"][f"/short/0/direct/0/{field}"]["value"] = card[field]
    group["members"] = [
        {"name": "normal", "instrument_type": "etf_group", "inverse_proxy": False},
        {"name": "inverse", "instrument_type": "etf_group", "inverse_proxy": True},
    ]
    hit = {
        "code": "SQQQ", "market": "US", "instrument_id": card["instrument_id"],
        "instrument_type": "etf", "data_date": target, "hit": True,
        "proxy_mode": "inverse_long", "subpool": "inverse",
    }
    group["subpool_coverage"] = {
        "required_subpools": ["normal", "inverse"], "inverse_proxy_hits": [hit],
    }
    if proof_gap == "normal-subpool":
        card["subpool"] = hit["subpool"] = "normal"
    elif proof_gap == "missing-subpool":
        del hit["subpool"]
    elif proof_gap == "missing-directory":
        del group["members"]
    elif proof_gap == "negative-hit":
        hit["hit"] = False
    elif proof_gap == "missing-hit":
        del hit["hit"]
    elif proof_gap == "different-day":
        hit["data_date"] = projection["date"]
    elif proof_gap == "inverse-list-only":
        del group["members"]
        group["inverse_subpools"] = ["inverse"]

    projected, _ = control().dated_projection(projection)
    assert projected["short"][0]["direct"][0]["watch_eligible"] is eligible


@pytest.mark.parametrize(("product", "contract_version"), [
    ("stock", "v1"), ("future", "v1"), ("future", None), ("future", "stale"),
])
def test_generated_direct_opening_keeps_its_source_and_delivery_contract(
    tmp_path, product, contract_version,
):
    from copy import deepcopy

    from test_paper_entry import (
        DATA_DAY,
        DAY,
        PREOPEN,
        BridgeRouteBroker,
        Broker,
        PlanningOpenD,
        daily_files,
        paper_settings,
        report,
        session,
    )

    from trend_v3.paper_entry import PaperEntry
    from trend_v3.paper_evidence import board_seat_verified
    from trend_v3.paper_facts import direct_opening_strengths_verified, produce
    from trend_v3.paper_futu import FutuPaperBroker

    symbol = "MESmain" if product == "future" else "ABC"
    display, _ = report(symbol, product=product)
    contract = {
        "code": "US.MES2612", "root": "MES", "delivery_month": "2026-12",
        "underlying": symbol, "as_of": DAY,
    }
    root, _, _ = daily_files(
        tmp_path, display, supplemental={symbol: {"brokerContract": contract}}
        if product == "future" else None,
    )
    edition = root / "reports/_evidence" / DAY / "v02"
    selection = json.loads((edition / "selection-evidence.json").read_bytes())
    info = json.loads((edition / "report-verification.json").read_bytes())
    if contract_version == "v1":
        selection["field_records"][symbol]["version"] = contract_version
    elif contract_version is not None:
        [selected] = selection["instruments"]
        selected["field_refs"]["brokerContract"] = "broker-contract"
        selection["field_records"]["broker-contract"] = (
            selection["field_records"][symbol] | {"version": contract_version}
        )
    display.update(selection_mode="threshold-v1", cutoff=info["cutoff"])
    [group] = display["long"]
    collection = display["collection"]
    parents = [{
        "name": group["name"], "strength": group["board_strength"],
        "row_date": DATA_DAY, "market": "US", "temperature": "温",
    }]
    collection["parent_board"] = {
        "state": "verified", "source": "fixture board", "version": "v1",
        "data_date": DATA_DAY, "observed_at": info["cutoff"], "complete": True,
        "groups": parents, "row_count": 2 if product == "stock" else 1,
        "temperature_schema": 1,
    }
    evidence = collection["evidence"]
    if product == "stock":
        alternate = deepcopy(group) | {
            "name": "Second group", "seat": 2, "board_strength": 82,
        }
        display["long"].append(alternate)
        parents.append(parents[0] | {"name": alternate["name"], "strength": 82})
        for field in ("board_strength", "coverage"):
            evidence[f"/long/1/{field}"] = evidence[f"/long/0/{field}"] | {
                "identity": alternate["name"], "value": alternate[field],
            }
        for field in ("trend", "signal_events", "strength"):
            source = f"/long/0/direct/0/{field}"
            evidence[f"/long/1/direct/0/{field}"] = evidence[source]
        assert board_seat_verified(display, evidence, "long", 1)
        # The second card has verified membership and no native opening signal.
        selection["instruments"].append(
            selection["instruments"][0] | {
                "group": alternate["name"], "state": "未触发",
            },
        )
        quote_broker = plan_broker = FutuPaperBroker(
            paper_settings(), sdk=PlanningOpenD(),
        )
    else:
        class FutureBroker(BridgeRouteBroker):
            def planning_quote(self, method, **params):
                lookups.append(method)
                return super().planning_quote(method, **params)

            def planning_account(self, *args):
                lookups.append("account")
                return super().planning_account(*args)

        lookups = []
        quote_broker = FutureBroker("US")
        plan_broker = Broker()
        plan_broker.accounts["synthetic-account"] = plan_broker.accounts.pop("paper-us")
        plan_broker.accounts["synthetic-account"]["products"] = ["future"]

    produced, facts = produce(
        display, selection, info, edition.parents[1], quote_broker, PREOPEN,
    )
    entry = PaperEntry(tmp_path / "generated.sqlite3", plan_broker, session())
    plan = entry.plan(produced, facts, now=PREOPEN)
    if contract_version != "v1":
        assert plan["lines"] == []
        assert lookups == []
        return
    [line] = plan["lines"]
    assert line["code"] == ("US.MES2612" if product == "future" else "US.ABC")
    assert direct_opening_strengths_verified(
        display, selection, [line], edition.parents[1], info,
    )
    assert line["group"] == group["name"]
    assert line["projection_path"] == "/long/0/direct/0"
    if product == "future":
        wrong = line | {"code": "US.MES2703"}
        assert not direct_opening_strengths_verified(
            display, selection, [wrong], edition.parents[1], info,
        )
    else:
        # Older stored plans lack source metadata. A card without a native proof
        # in another seated group cannot make an otherwise unique card ambiguous.
        original = {key: value for key, value in line.items()
                    if key not in ("group", "projection_path")}
        assert direct_opening_strengths_verified(
            display, selection, [original], edition.parents[1], info,
        )


@pytest.mark.parametrize("product", ["stock", "future"])
@pytest.mark.parametrize("score", [79, None])
def test_bridge_rejects_unverified_member_strength_before_any_broker_lookup(
    tmp_path, product, score,
):
    from datetime import datetime
    from hashlib import sha256

    from test_paper_entry import (
        DATA_DAY,
        DAY,
        BridgeRouteBroker,
        frozen_bridge,
        private_input,
        separate_bridge_route_evidence,
    )

    from trend_v3.paper_facts import preflight_observations

    if product == "future":
        at = datetime.fromisoformat(f"{DAY}T09:45:00-05:00")
        evidence = tmp_path
        report, row = separate_bridge_route_evidence(evidence, product, at)
        selection = {"revision": "v02", "cutoff": report["cutoff"]}
    else:
        at = datetime.fromisoformat(f"{DAY}T08:50:00+08:00")
        root, _, _, edition, selection = frozen_bridge(
            tmp_path, [("600001.SH", "CN", "qualified")], cutoff_at=at,
        )
        evidence = root / "reports/_evidence"
        report = json.loads((edition / "reader-projection.json").read_bytes())
        [row] = selection["daily_bridge"]["observations"]
    proof = row["sources"][0]
    source = evidence / proof["path"]
    document = json.loads(source.read_bytes())
    [record] = document["data"]
    if product == "stock":
        record["updated_at"] = f"{DATA_DAY}T15:05:00+08:00"
    if score is None:
        del record["strength"]
    else:
        record["strength"] = score
    proof["sha256"] = sha256(
        private_input(source.parent, source.name, document).read_bytes(),
    ).hexdigest()

    class ObservedBroker(BridgeRouteBroker):
        lookups = []

        def planning_quote(self, method, **params):
            self.lookups.append(method)
            return super().planning_quote(method, **params)

        def planning_account(self, *args):
            self.lookups.append("account")
            return super().planning_account(*args)

    broker = ObservedBroker(row["market"])
    facts = preflight_observations(
        [row], report, selection, evidence, broker, at, allow_late=True,
    )
    [outcome] = facts.values()
    assert outcome["reason"] == "observation_unverified"
    assert "route" not in outcome
    assert broker.lookups == broker.quote_calls == broker.calls == []


@pytest.mark.parametrize(("minute", "reason"), [
    ("09:45", "observation_time_unverified"), ("10:05", None),
])
def test_future_observation_time_depends_on_verified_contract_open(
    tmp_path, minute, reason,
):
    from datetime import datetime
    from hashlib import sha256

    from test_paper_entry import (
        DAY,
        BridgeRouteBroker,
        private_input,
        separate_bridge_route_evidence,
    )

    from trend_v3.paper_facts import preflight_observations

    at = datetime.fromisoformat(f"{DAY}T{minute}:00-05:00")
    report, row = separate_bridge_route_evidence(tmp_path, "future", at)
    selection = {"revision": "v02", "cutoff": report["cutoff"]}
    proof = row["sources"][0]
    source = tmp_path / proof["path"]
    document = json.loads(source.read_bytes())
    del document["data"][0]["observed_at"]
    proof["sha256"] = sha256(
        private_input(source.parent, source.name, document).read_bytes(),
    ).hexdigest()

    broker = BridgeRouteBroker("US")
    facts = preflight_observations(
        [row], report, selection, tmp_path, broker, at, allow_late=True,
    )
    [outcome] = facts.values()
    assert outcome.get("reason") == reason
    if reason is None:
        assert outcome["route"]["value"]["code"] == "US.MES2612"
        assert outcome["session"]["opens_at"] == f"{DAY}T10:00:00-05:00"
    else:
        assert "route" not in outcome


@pytest.mark.parametrize(("product", "reason"), [
    ("crypto", "manual_crypto_preflight_required"),
    ("option", "option_paper_unsupported"),
])
def test_nonautomated_products_keep_their_disposition_without_observation_time(
    tmp_path, product, reason,
):
    from hashlib import sha256

    from test_paper_crypto_plan import NOW, crypto_bridge
    from test_paper_entry import frozen_bridge, private_input

    from trend_v3.paper_facts import preflight_observations

    if product == "crypto":
        root, _, _, report, selection, _ = crypto_bridge(tmp_path)
    else:
        root, _, _, edition, selection = frozen_bridge(
            tmp_path, [("ABC", "US", "qualified")], cutoff_at=NOW,
        )
        report = json.loads((edition / "reader-projection.json").read_bytes())
    evidence = root / "reports/_evidence"
    [row] = selection["daily_bridge"]["observations"]
    if product == "option":
        row["instrument_type"] = "option"
    proof = row["sources"][0]
    source = evidence / proof["path"]
    document = json.loads(source.read_bytes())
    del document["observed_at"]
    proof["sha256"] = sha256(
        private_input(source.parent, source.name, document).read_bytes(),
    ).hexdigest()

    facts = preflight_observations(
        [row], report, selection, evidence, object(), NOW, allow_late=True,
    )
    [outcome] = facts.values()
    assert outcome["reason"] == reason
    assert "route" not in outcome
    if product == "crypto":
        assert outcome["manual"]["code"] == "BTC-USD"


def bind_revocable_opening_strength(edition, report, selection):
    from hashlib import sha256

    from test_paper_entry import private_input, update_selection

    [row] = selection["daily_bridge"]["observations"]
    component = {
        "state": "verified", "identity": row["identity"], "code": row["code"],
        "market": row["market"], "instrument_type": row["instrument_type"],
        "report_date": report["date"], "data_date": row["target_day"],
        "group": row["group"], "direction": row["direction"],
        "class_page_version": "revocable-v1", "class_page_strength": 85,
    }
    document = {"board_version": report["board_version"], "records": [component]}
    file = private_input(edition, "component-observations.json", document)
    path = str(file.relative_to(edition.parents[1]))
    selection["daily_bridge"]["display_sources"] = [
        {"path": path, "sha256": sha256(file.read_bytes()).hexdigest()},
    ]
    row["class_page_evidence"] = {
        "state": "verified", "class_page_version": "revocable-v1",
        "class_page_strength": 85, "evidence_source": f"{path}#records[0]",
    }
    update_selection(edition, selection)

    def revoke():
        component["class_page_strength"] = 79
        private_input(edition, file.name, document)

    return revoke


@pytest.mark.parametrize("endpoint", ["/fapi/v1/exchangeInfo", "/fapi/v2/positionRisk"])
def test_crypto_strength_revoked_during_preparation_prevents_leverage_and_order_writes(
    tmp_path, monkeypatch, capsys, endpoint,
):
    from test_paper_crypto_exec import (
        binance_writes,
        configure_tab,
        demo_execution_http,
        tab_command,
        tab_results,
    )
    from test_paper_crypto_plan import crypto_bridge
    from test_paper_entry import tab_record

    from trend_v3.paper_store import readonly_store

    fixture = crypto_bridge(tmp_path)
    _, _, revision, report, selection, _ = fixture
    revoke = bind_revocable_opening_strength(revision, report, selection)
    http = demo_execution_http()
    plan, database, clock = configure_tab(tmp_path, fixture, http, monkeypatch, capsys)
    [line] = plan["lines"]
    assert line["code"] == "CC.BTCUSDT"
    reads, leverage = [], []
    key = ("GET", endpoint)
    original = http.responses[key]

    def read(params):
        reads.append(params.get("symbol"))
        response = original(params) if callable(original) else original
        if len(reads) == 1:
            if endpoint == "/fapi/v2/positionRisk":
                leverage.append(response[0]["leverage"])
            revoke()
        return response

    http.responses[key] = read
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("approve", plan["id"]) == 0
    [outcome] = tab_results(capsys)
    assert binance_writes(http) == []
    assert leverage == (["20"] if endpoint == "/fapi/v2/positionRisk" else [])
    assert (outcome["state"], outcome["reason"]) == (
        "skipped", "report_revised_or_unverified",
    )
    with readonly_store(database) as store:
        assert store.execute("SELECT 1 FROM attempts").fetchall() == []
    assert reads == ["BTCUSDT" if endpoint == "/fapi/v2/positionRisk" else None]


@pytest.mark.parametrize(("previous", "status", "state"), [
    ("deny", "already_decided", "denied"), ("approve", "ok", "active"),
])
def test_interactive_decision_receipt_stays_idempotent_after_strength_revocation(
    tmp_path, previous, status, state,
):
    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_plan import crypto_bridge
    from test_paper_entry import DAY, PREOPEN, PlanningOpenD

    root, _, revision, report, selection, _ = crypto_bridge(
        tmp_path, btc=False, stock=True, cutoff=PREOPEN,
    )
    revoke = bind_revocable_opening_strength(revision, report, selection)
    broker = PlanningOpenD()
    service, _, http = approval_case(tmp_path, root=root, sdk=broker, cutoff=PREOPEN)
    initial = service.inspect_report(DAY, now=PREOPEN)
    [item] = [row for row in initial["items"] if row["code"] == "US.ABC"]
    decided = service.decide(**request_for(item, initial, previous), now=PREOPEN)
    assert decided["item"]["state"] == state
    original_orders = broker.writes.copy()
    assert len(original_orders) == int(previous == "approve")
    revoke()
    broker.quote_calls.clear()
    broker.calls.clear()
    http.calls.clear()
    repeated = service.decide(**request_for(item, initial, "approve"), now=PREOPEN)
    assert (repeated["status"], repeated["idempotent"], repeated["item"]["state"]) == (
        status, True, state,
    )
    assert broker.quote_calls == broker.calls == http.calls == []
    assert broker.writes == original_orders
