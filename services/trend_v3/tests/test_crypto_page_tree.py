"""Exercise BTC page collection through the hourly command and committed readers."""

import json
import shutil
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_daily_class_json import class_snapshot
from test_daily_tab_schedule import (
    SERVICE,
    board,
    capture_command,
    group,
    make_scheduled_host,
    member,
    membership,
    register_fixture_frames,
    run_hourly_fixture,
    subpool_row,
    tick_visible_wechat,
    visual_export_command,
)
from test_t1_class_drilldown_gate import visual as visual

from trend_v3.collection_recovery import PageCheckpointStore
from trend_v3.daily_class_store import (
    DailyJsonCorruptError,
    committed_operation_binding,
    read_capture_watermark,
    read_committed_capture,
    validate_class_snapshot,
)

BASIS = "2026-12-21"
DAY = "2026-12-22"
ROOT = ["金融资产", "加密币", "BTC"]
COMBINATION = ["资产组合", "加密币组合"]
MONEY = "Money, RWA & Payments"
CAP = "全市场市值龙头(加密币)"
VOLUME = "全市场成交主力(加密币)"
INDUSTRIES = "一级行业(加密币)"
WINTER = "冬至(加密币)"
BOARD_ENTRY = {"page_id": "board", "row": "BTC"}


@pytest.fixture(name="host")
def scheduled_capture_host(tmp_path, monkeypatch):
    return make_scheduled_host(tmp_path, monkeypatch)


def time(clock):
    return f"{DAY}T{clock}+08:00"


def btc_parent(strength=0, temperature="凉", **fields):
    return (
        group(
            "BTC",
            market="加密币",
            strength=strength,
            temperature=temperature,
            data_date=BASIS,
            version="v2",
        )
        | fields
    )


def start(host, parent=None, *, calendar=True, board_applicability=True, siblings=()):
    parent = parent or btc_parent()
    options = ("--builtin-calendars",) if calendar else ()
    first = board(
        f"{BASIS}T16:01",
        f"{BASIS}T09:30+08:00",
        [row | {"version": "v1"} for row in [parent, *siblings]],
    )
    current = board(f"{DAY}T09:30", time("09:29"), [parent, *siblings])
    if not board_applicability:
        del first["applicability"]
        del current["applicability"]
    host.tick(f"{BASIS}T16:00")
    host.skill("board", first, extra=options)
    tick_visible_wechat(host, f"{DAY}T09:00")
    return host.skill("board", current, extra=options)


def list_row(name, *, section="关联品种"):
    return {"row_type": "list", "name": name, "section": section}


def group_row(name, strength, temperature, *, signals=(), section="关联品种"):
    return {
        "row_type": "group",
        "name": name,
        "section": section,
        "crypto_strength": strength,
        "temperature": temperature,
        "signals": list(signals),
    }


def instrument(
    name, crypto_strength, *, hit=True, clock="09:31", section="关联品种", **extra
):
    return (
        {
            "row_type": "instrument",
            "name": name,
            "instrument_id": name,
            "section": section,
            "crypto_strength": crypto_strength,
            "market": "加密币",
            "instrument_type": "crypto spot",
            "temperature": "寒",
            "removed": False,
            "signals": ["凉转寒"] if hit else [],
        }
        | (
            {
                "data_date": BASIS,
                "detail_source": f"fixture/{name}-detail",
                "observed_at": time(clock),
                "currency": "USD",
            }
            if hit
            else {}
        )
        | extra
    )


def btc_self(crypto_strength=9, *, signals=(), **fields):
    return {
        "row_type": "instrument",
        "name": "BTC",
        "instrument_id": "BTC",
        "crypto_strength": crypto_strength,
        "market": "加密币",
        "instrument_type": "crypto",
        "temperature": "平",
        "removed": False,
        "signals": list(signals),
        "data_date": BASIS,
        "source": "fixture/BTC-top",
        "currency": "USD",
    } | fields


def reading(name, rows, *, clock="09:31", parent=BOARD_ENTRY, **extra):
    breadcrumb = ROOT if name == "BTC" else [*COMBINATION, name]
    return {
        "page": "crypto_components",
        "group": "BTC",
        "breadcrumb": breadcrumb,
        "entered_via": parent,
        "source": f"fixture/{name}-page",
        "page_timestamp": time("09:29"),
        "observed_at": time(clock),
        "strength_column": "页面内排名" if name == "BTC" else "加密币内排名",
        "sections": [
            {
                "name": section,
                "count": sum(row["section"] == section for row in rows),
                "tail_seen": True,
                "tail_evidence": f"fixture/{name}-{section}-tail",
            }
            for section in (
                dict.fromkeys(row["section"] for row in rows) or ("关联品种",)
            )
        ],
        "members": rows,
        "self_row": btc_self() if name == "BTC" else None,
    } | extra


def submit(host, name, rows, **extra):
    return host.skill("members", reading(name, rows, **extra))


def goto(host, at):
    tick_visible_wechat(host, f"{DAY}T{at}")


def following(result):
    return result.get("crypto_tree", {}).get("next")


def enter(host, result, name, rows, **extra):
    step = following(result)
    assert step is not None and step["entered_via"]["row"] == name
    return submit(host, name, rows, parent=step["entered_via"], **extra)


def committed(host):
    reports = host.root / "reports"
    return read_committed_capture(reports, reports / "_evidence", DAY)


def snapshot(host):
    document = committed(host)["daily_json"] or {}
    return document.get("classes", {}).get("BTC", {})


def candidate_rows(saved):
    return saved["assets"] + saved["observations"]


def test_btc_class_gate_enters_btc_page_only_when_class_strength_meets_threshold(host):
    neutral = btc_parent(strength=21)
    first = start(host, neutral)
    assert first["candidates"] == [] and following(first) is None
    goto(host, "10:00")
    selected = host.skill(
        "board",
        board(
            f"{DAY}T10:01",
            time("10:00"),
            [btc_parent(strength=20, version="v3")],
        ),
        extra=("--builtin-calendars",),
    )
    assert selected["candidates"] == ["BTC"]
    step = following(selected)
    assert step is not None and step["task_id"] == "root"
    assert step["entered_via"] == BOARD_ENTRY


def test_btc_page_uses_crypto_strength_not_page_rank(host):
    start(host)
    listing = instrument("BTC", 3, hit=False, section="BTC", strength=100)
    row = btc_self(3, signals=["凉转寒"], temperature="寒", strength=100)
    missing_strength = {
        key: value for key, value in row.items() if key != "crypto_strength"
    }
    assert not submit(host, "BTC", [listing], self_row=missing_strength)["complete"]
    assert submit(host, "BTC", [listing], self_row=row, clock="09:32")["complete"]
    [saved] = candidate_rows(snapshot(host))
    assert (saved["instrument_id"], saved["strength"]) == ("BTC", 3)


@pytest.mark.parametrize(
    "defect", ["missing", "untyped", "foreign-id", "foreign-code"],
)
def test_btc_root_requires_typed_self_row_and_can_be_resubmitted(host, defect):
    start(host)
    self_row = btc_self()
    if defect == "missing":
        self_row = None
    elif defect == "untyped":
        del self_row["row_type"]
    elif defect == "foreign-id":
        self_row["instrument_id"] = "RSR"
    else:
        self_row["code"] = "RSR"
    listing = [instrument("BTC", 9, hit=False, section="BTC")]
    pending = submit(host, "BTC", listing, self_row=self_row)
    assert not pending["complete"]
    assert following(pending)["task_id"] == "root"
    assert snapshot(host)["status"] == "interrupted"
    corrected = (
        btc_self(instrument_id="CC.BTC", code="BTC-USD")
        if defect in ("foreign-id", "foreign-code") else btc_self()
    )
    assert submit(host, "BTC", listing, clock="09:32", self_row=corrected)["complete"]
    assert snapshot(host)["status"] == "complete"


@pytest.mark.parametrize(
    ("parent", "score", "temperature", "signal", "kind"),
    [
        pytest.param(btc_parent(), 9, "寒", "凉转寒", "crypto", id="short"),
        pytest.param(btc_parent(80, "温"), 91, "热", "温转热", "crypto", id="long"),
        pytest.param(
            btc_parent(), 9, "寒", "凉转寒", "crypto_spot", id="underscored-top",
        ),
    ],
)
def test_btc_self_row_supplies_hit_and_missing_code(
    host, parent, score, temperature, signal, kind,
):
    start(host, parent)
    listing = instrument("BTC", 50, hit=False, section="BTC", strength=100)
    self_row = btc_self(
        score, signals=[signal], temperature=temperature, instrument_type=kind,
    )
    result = submit(host, "BTC", [listing], self_row=self_row)
    assert result["complete"]
    assets = snapshot(host)["assets"]
    assert len(assets) == 1
    [saved] = assets
    assert (saved["instrument_id"], saved["code"]) == ("BTC", "BTC")
    assert (saved["instrument_type"], saved["market"]) == ("crypto", "CRYPTO")
    assert (saved["strength"], saved["signals"], saved["data_date"]) == (
        score, [signal], BASIS,
    )
    assert saved["observed_at"] == time("09:31:00")


@pytest.mark.parametrize(("fields", "gap", "observed"), [
    pytest.param({"status": "conflicting_identity"}, "conflicting_identity", False,
                 id="conflict"),
    pytest.param({"withdrawn": True}, "member_withdrawn", False, id="withdrawn"),
    pytest.param({"removed": True}, None, False, id="removed"),
    pytest.param({"leveraged": True}, None, True, id="leveraged"),
    pytest.param({"inverse_proxy": True}, None, True, id="inverse"),
])
def test_btc_list_row_keeps_vetoes_for_top_hit(host, fields, gap, observed):
    start(host)
    listing = instrument("BTC", 9, hit=False, section="BTC", **fields)
    top = btc_self(signals=["凉转寒"], temperature="寒")
    result = submit(host, "BTC", [listing], self_row=top)
    assert result["complete"] is (gap is None)
    saved = snapshot(host)
    assert saved["assets"] == []
    if gap:
        assert following(result)["task_id"] == "root"
        assert (gap, "BTC/BTC") in {
            (entry["reason"], entry["scope"]) for entry in saved["gaps"]
        }
    else:
        assert saved["gaps"] == []
    assert [
        (row["instrument_id"], row["channel"], row["reason"])
        for row in saved["observations"]
    ] == ([("BTC", "read_only", "unsupported_channel_read_only")] if observed else [])


def test_btc_self_row_no_hit_and_weak_money_does_not_block_completion(host):
    start(host)
    result = submit(
        host,
        "BTC",
        [
            instrument(
                "BTC", 9, hit=False, section="BTC", strength=100, temperature="平",
            ),
            list_row("大类资产"),
            list_row(CAP),
            list_row(VOLUME),
            group_row(MONEY, 23, "平"),
            list_row(WINTER),
        ],
        self_row=btc_self(signals=["龙头已死"]),
    )
    [raw] = result["raw_members"]
    assert (raw["instrument_id"], raw["strength"], raw["temperature"]) == (
        "BTC", "9", "平",
    )
    assert raw["signals"] == ["龙头已死"] and raw["hit"] is False
    for minute, name in enumerate((CAP, VOLUME, WINTER), 32):
        assert not result["complete"]
        result = enter(host, result, name, [], clock=f"09:{minute}")
    assert result["complete"] and following(result) is None
    assert not candidate_rows(snapshot(host))


def test_btc_self_row_and_market_cap_hit_merge_paths(host):
    start(host)
    result = submit(
        host, "BTC",
        [instrument("BTC", 9, hit=False, section="BTC"), list_row(CAP)],
        self_row=btc_self(signals=["凉转寒"], temperature="寒"),
    )
    assert enter(
        host, result, CAP, [instrument("BTC", 9, clock="09:32")], clock="09:32",
    )["complete"]
    [item] = candidate_rows(snapshot(host))
    assert item["instrument_id"] == "BTC"
    assert item.get("paths") == [["BTC"], ["BTC", CAP]]


@pytest.mark.parametrize(
    ("stamp", "complete"),
    [
        pytest.param(f"{BASIS}T23:59+08:00", False, id="before-close"),
        pytest.param(time("00:00"), True, id="at-close"),
    ],
)
def test_btc_close_boundary_without_calendar(host, stamp, complete):
    start(host, calendar=False)
    result = submit(host, "BTC", [instrument("RSR", 20)], page_timestamp=stamp)
    assert result["complete"] is complete
    saved = snapshot(host)
    if complete:
        assert saved["status"] == "complete"
        assert not saved["assets"]
        [row] = saved["observations"]
        assert row["reason"] == "unverified_market_calendar_read_only"
    else:
        assert following(result)["task_id"] == "root"
        assert saved["status"] == "interrupted" and not candidate_rows(saved)
        assert ("BTC/RSR", "missing_date_proof_on_signal") in {
            (gap["scope"], gap["reason"]) for gap in saved["gaps"]
        }


def test_btc_uses_legacy_direction_when_the_entire_board_has_no_temperature(host):
    parent = btc_parent(strength=20)
    del parent["temperature"]
    selected = start(host, parent)
    assert selected["candidates"] == ["BTC"]
    assert following(selected)["task_id"] == "root"
    root = submit(host, "BTC", [list_row(CAP)])
    new_launch(host)
    resumed = new_board(host, "10:01", parent)
    assert following(resumed) == following(root)
    assert enter(
        host, resumed, CAP, [instrument("RSR", 20, clock="10:02")],
        clock="10:02", page_timestamp=time("10:01"),
    )["complete"]
    saved = snapshot(host)
    assert saved["direction"] == "short"
    assert [row["instrument_id"] for row in candidate_rows(saved)] == ["RSR"]


def test_list_rows_need_no_strength_but_groups_and_instruments_do(host):
    start(host)
    next_list = list_row(CAP)
    invalid_rows = [
        {"row_type": "group", "name": MONEY, "section": "关联品种", "signals": []},
        {
            key: value
            for key, value in instrument("RSR", 20).items()
            if key != "crypto_strength"
        },
    ]
    for i, invalid in enumerate(invalid_rows, 31):
        if "observed_at" in invalid:
            invalid = invalid | {"observed_at": time(f"09:{i}")}
        result = submit(host, "BTC", [next_list, invalid], clock=f"09:{i}")
        assert not result["complete"]
        step = following(result)
        assert step is not None and step["task_id"] == "root"
    root = submit(host, "BTC", [next_list], clock="09:33")
    assert enter(host, root, CAP, [], clock="09:34")["complete"]


@pytest.mark.parametrize(
    ("strength", "temperature", "groups", "eligible"),
    [
        (
            0,
            "凉",
            [
                (MONEY, 20, "寒", ()),
                ("中性", 15, "平", ("龙头已死",)),
                ("偏热", 1, "热", ()),
                ("未达门槛", 21, "凉", ()),
            ],
            [MONEY, "中性"],
        ),
        (
            80,
            "温",
            [
                (MONEY, 80, "热", ()),
                ("未达门槛", 79, "热", ()),
                ("偏寒", 99, "寒", ()),
            ],
            [MONEY],
        ),
    ],
)
def test_lists_always_enqueued_and_groups_need_threshold_and_temperature(
    host,
    strength,
    temperature,
    groups,
    eligible,
):
    start(host, btc_parent(strength, temperature))
    result = submit(
        host,
        "BTC",
        [
            list_row(CAP),
            *[
                group_row(name, score, temp, signals=signals)
                for name, score, temp, signals in groups
            ],
        ],
    )
    for minute, name in enumerate([CAP, *eligible], 32):
        result = enter(host, result, name, [], clock=f"09:{minute}")
    assert result["complete"] and following(result) is None


@pytest.mark.parametrize(
    ("parent", "strength", "below", "signal"),
    [
        (btc_parent(), 20, 21, "凉转寒"),
        (btc_parent(80, "温"), 80, 79, "温转热"),
    ],
)
def test_instrument_needs_crypto_strength_and_own_opening_signal(
    host,
    parent,
    strength,
    below,
    signal,
):
    start(host, parent)
    result = submit(
        host,
        "BTC",
        [
            instrument("RSR", strength, signals=[signal]),
            instrument("BORDER", below, signals=[signal]),
            instrument("NONE", strength, hit=False),
        ],
    )
    assert result["complete"]
    assert [row["instrument_id"] for row in candidate_rows(snapshot(host))] == ["RSR"]


@pytest.mark.parametrize(
    "defect", ["missing-date", "missing-source", "stale", "future", "pre-close"]
)
def test_selected_instrument_requires_valid_detail_date_before_page_completes(
    host, defect
):
    start(host)
    row = instrument("RSR", 20)
    settings = {}
    if defect == "missing-date":
        del row["data_date"]
    elif defect == "missing-source":
        del row["detail_source"]
    elif defect == "stale":
        row["data_date"] = "2026-12-20"
    elif defect == "future":
        row["data_date"] = "2026-12-23"
    else:
        settings["page_timestamp"] = f"{BASIS}T23:59+08:00"
    result = submit(
        host, "BTC", [row, instrument("NON-HIT", 83, hit=False)], **settings
    )
    assert not result["complete"]
    saved = snapshot(host)
    assert saved.get("status") == "interrupted" and not candidate_rows(saved)
    assert ("BTC/RSR", "missing_date_proof_on_signal") in {
        (gap["scope"], gap["reason"]) for gap in saved["gaps"]
    }


@pytest.mark.parametrize(
    "defect",
    [
        "not-at-tail",
        "missing-tail-proof",
        "count",
        "strength",
        "column",
        "breadcrumb",
        "entry",
        "identity",
    ],
)
def test_page_validation_failures_keep_page_pending(host, defect):
    start(host)
    row = instrument("RSR", 20)
    payload = reading("BTC", [row])
    section = payload["sections"][0]
    if defect == "not-at-tail":
        section["tail_seen"] = False
    elif defect == "missing-tail-proof":
        del section["tail_evidence"]
    elif defect == "count":
        section["count"] = 2
    elif defect == "strength":
        del row["crypto_strength"]
    elif defect == "column":
        payload["strength_column"] = "强度"
    elif defect == "breadcrumb":
        payload["breadcrumb"] = ["资产组合", "大类资产", "BTC"]
    elif defect == "entry":
        payload["entered_via"] = {"page_id": "wrong", "row": "BTC"}
    else:
        payload["members"].append(row | {"crypto_strength": 19})
        section["count"] = 2
    result = host.skill("members", payload)
    assert not result["complete"]
    saved = snapshot(host)
    assert saved.get("status") == "interrupted"
    assert ("BTC/root", "subpools_pending") in {
        (gap["scope"], gap["reason"]) for gap in saved["gaps"]
    }
    assert not candidate_rows(saved)


def test_self_row_outside_counted_sections_is_skipped(host):
    start(host)
    root = submit(host, "BTC", [group_row(MONEY, 13, "凉")])
    money = enter(
        host,
        root,
        MONEY,
        [instrument("RSR", 20, clock="09:32")],
        clock="09:32",
        self_row=group_row(MONEY, 13, "凉"),
    )
    assert money["complete"] and following(money) is None
    assert {row["instrument_id"] for row in candidate_rows(snapshot(host))} == {"RSR"}


def test_non_root_self_row_cannot_supply_an_instrument_hit(host):
    start(host)
    root = submit(host, "BTC", [group_row(MONEY, 13, "凉")])
    self_row = instrument(
        MONEY, 20, clock="09:32", instrument_id="RSR", source="fixture/money-top",
    )
    result = enter(host, root, MONEY, [], clock="09:32", self_row=self_row)
    assert result["complete"] and following(result) is None
    assert result["drilldown_candidates"] == candidate_rows(snapshot(host)) == []


def test_depth_first_sequence_with_return_and_known_page_names(host):
    start(host)
    root = submit(
        host,
        "BTC",
        [
            list_row("大类资产"),
            list_row(CAP),
            list_row(VOLUME),
            group_row(MONEY, 13, "凉"),
            list_row(WINTER),
        ],
    )
    cap = enter(host, root, CAP, [], clock="09:32")
    volume = enter(host, cap, VOLUME, [], clock="09:33")
    money = enter(host, volume, MONEY, [list_row(INDUSTRIES)], clock="09:34")
    assert following(money)["parent_breadcrumb"] == [*COMBINATION, MONEY]
    industries = enter(
        host, money, INDUSTRIES, [group_row(MONEY, 13, "凉")], clock="09:35"
    )
    assert following(industries)["parent_breadcrumb"] == ROOT
    winter = enter(host, industries, WINTER, [], clock="09:36")
    assert winter["complete"]
    pages = committed(host)["pool"]["crypto_page_observations"]
    assert [page["breadcrumb"][-1] for page in pages] == [
        "BTC",
        CAP,
        VOLUME,
        MONEY,
        INDUSTRIES,
        WINTER,
    ]


def test_reentering_collected_breadcrumb_is_rejected_without_new_record(host):
    start(host)
    root = submit(host, "BTC", [list_row(CAP), list_row(WINTER)])
    cap = enter(host, root, CAP, [], clock="09:32")
    replay = submit(host, CAP, [], clock="09:33", parent=following(root)["entered_via"])
    assert not replay["complete"]
    assert following(replay) is not None
    assert following(replay) == following(cap)
    pages = committed(host)["pool"]["crypto_page_observations"]
    assert [page["breadcrumb"][-1] for page in pages] == ["BTC", CAP]


def test_instruments_deduplicated_across_pages_with_all_paths(host):
    start(host)
    root_row = instrument("RSR", 20, instrument_type="crypto_spot")
    root = submit(host, "BTC", [list_row(CAP), root_row])
    assert enter(
        host,
        root,
        CAP,
        [
            instrument(
                "RSR", 20, clock="09:32", market="CRYPTO", instrument_type="crypto"
            ),
        ],
        clock="09:32",
    )["complete"]
    [item] = candidate_rows(snapshot(host))
    assert item["paths"] == [["BTC"], ["BTC", CAP]]


@pytest.mark.parametrize("classification", [
    pytest.param({"instrument_type": "crypto", "market": "CRYPTO"}, id="canonical"),
    pytest.param({"instrument_type": "etf", "market": "US"}, id="etf"),
    pytest.param({"instrument_type": "unknown", "market": "UNKNOWN"}, id="unknown"),
    pytest.param(
        {"instrument_type": "crypto_spot", "market": "CRYPTO"}, id="underscored",
    ),
    pytest.param({}, id="omitted"),
])
def test_btc_list_normalizes_soxl_to_the_same_class_candidate(host, classification):
    start(host)
    root = submit(host, "BTC", [list_row(CAP)])
    row = instrument("SOXL", 20, clock="09:32")
    del row["instrument_type"], row["market"]
    result = enter(host, root, CAP, [row | classification], clock="09:32")
    assert result["complete"]
    saved = snapshot(host)
    assert saved["status"] == "complete" and saved["observations"] == []
    assert saved["assets"] == [{
        "action": "open_short", "channel": "binance_demo", "code": "SOXL",
        "currency": "USD", "data_date": BASIS, "direction": "short",
        "instrument_id": "SOXL", "instrument_type": "crypto", "market": "CRYPTO",
        "name": "SOXL", "observed_at": time("09:32:00"), "path": ["BTC", CAP],
        "reason": "connected_crypto", "signals": ["凉转寒"], "strength": 20,
        "temperature": "寒",
    }]


def test_btc_normalized_soxl_keeps_its_leverage_exclusion(host):
    start(host)
    row = instrument("SOXL", 20, market="US", instrument_type="etf", leveraged=True)
    assert submit(host, "BTC", [row])["complete"]
    saved = snapshot(host)
    assert saved["assets"] == []
    [observation] = saved["observations"]
    assert (
        observation["instrument_type"], observation["market"], observation["code"],
        observation["channel"], observation["reason"],
    ) == ("crypto", "CRYPTO", "SOXL", "read_only", "unsupported_channel_read_only")


def test_btc_completes_only_after_all_enterable_pages(host):
    start(host)
    root = submit(host, "BTC", [list_row(CAP), list_row(VOLUME)])
    assert not root["complete"]
    assert snapshot(host).get("status") == "interrupted"
    cap = enter(host, root, CAP, [], clock="09:32")
    assert not cap["complete"]
    assert snapshot(host).get("status") == "interrupted"
    assert enter(host, cap, VOLUME, [], clock="09:33")["complete"]
    assert snapshot(host).get("status") == "complete"
    assert not candidate_rows(snapshot(host))


def test_old_btc_routes_are_rejected_and_other_crypto_routes_unaffected(host):
    start(host, siblings=[btc_parent(name="加密范围测试类")])
    legacy = membership("BTC", f"{DAY}T09:31", [], subpool_directory=False)
    for kind in ("class_components", "subpool_components"):
        result = host.skill("members", legacy | {"page": kind})
        assert result.get("required_page") == "crypto_components"
        assert not result["complete"]
    directory = [subpool_row(MONEY, 13, "凉", market="CRYPTO", kind="crypto_group")]
    result = host.skill(
        "members", membership("加密范围测试类", f"{DAY}T09:32", directory)
    )
    assert result["pending_subpools"] == [MONEY]


def test_crypto_page_stale_pairs_keep_date_gap_scopes(host):
    start(host)
    pairs = ("BTC/USDT", "CC.BTC/USDT", "CRYPTO.BTC/USDT")
    result = submit(
        host,
        "BTC",
        [instrument(pair, 15, data_date="2026-12-20", code=pair) for pair in pairs],
    )
    assert not result["complete"]
    saved = snapshot(host)
    assert saved.get("status") == "interrupted"
    assert {(gap["scope"], gap["reason"]) for gap in saved["gaps"]} == {
        ("BTC/root", "subpools_pending"),
        *((f"BTC/{pair}", "missing_date_proof_on_signal") for pair in pairs),
    }
    [page] = committed(host)["pool"]["crypto_page_observations"]
    assert {row["instrument_id"] for row in page["members"]} == set(pairs)


def optional_field_snapshot(class_name):
    saved = class_snapshot(class_name)
    item = {
        "path": [class_name],
        "name": "RSR",
        "signals": ["凉转寒"],
        "channel": "binance_demo",
        "instrument_id": "RSR",
        "market": "CRYPTO",
        "code": "RSR",
        "instrument_type": "crypto spot",
        "data_date": BASIS,
        "direction": "short",
        "action": "open_short",
        "reason": "connected_crypto",
        "strength": 20,
    }
    saved["assets"] = [item]
    validate_class_snapshot(saved)
    item.update(temperature="寒", currency="USD", observed_at=time("09:31"))
    return saved


def test_btc_items_accept_optional_temperature_currency_observed_at():
    validate_class_snapshot(optional_field_snapshot("BTC"))


def test_non_btc_items_reject_unknown_fields():
    with pytest.raises(ValueError, match="daily class candidate"):
        validate_class_snapshot(optional_field_snapshot("港股"))


def new_launch(host):
    """Issue a new synthetic launch receipt and command for the same report day."""
    goto(host, "10:00")
    launch_path = host.state / f"{DAY}.launch.json"
    receipt = json.loads(launch_path.read_bytes())
    launch = "f" * 32 if receipt["launch"] != "f" * 32 else "e" * 32
    host.write_private(
        launch_path,
        receipt
        | {
            "launch": launch,
            "created_ms": int(datetime.fromisoformat(time("10:00")).timestamp() * 1000),
        },
    )
    wake = host.state / "scheduled-slot.json"
    host.write_private(wake, json.loads(wake.read_bytes()) | {"launch": launch})
    terminal, prompt = host.actions.events[-1]
    command = capture_command(prompt)
    assert command[command.index("--launch") + 1] == receipt["launch"]
    host.actions.events[-1] = (terminal, prompt.replace(receipt["launch"], launch))


def new_board(host, clock, *rows):
    return host.skill(
        "board",
        board(f"{DAY}T{clock}", time(clock), list(rows)),
        extra=("--builtin-calendars",),
    )


def retry(host, step, clock):
    return host.skill(
        "checkpoint",
        {
            "step_key": "scroll",
            "reason": "fixture timeout",
            "observed_at": time(clock),
        },
        extra=("--op", "record", "--scope-key", f"BTC/{step['task_id']}"),
    )


def test_resume_returns_navigation_path_after_tab_replacement(host):
    start(host)
    root = submit(host, "BTC", [group_row(MONEY, 13, "凉"), list_row(WINTER)])
    money = enter(host, root, MONEY, [list_row(INDUSTRIES)], clock="09:32")
    new_launch(host)
    result = new_board(host, "10:01", btc_parent())
    step = following(result)
    assert step is not None
    assert step["entered_via"] == following(money)["entered_via"]
    assert step["navigation"] == ["BTC", MONEY]
    assert step["parent_breadcrumb"] == [*COMBINATION, MONEY]


@pytest.mark.parametrize(
    "finish_sibling", [True, False], ids=["sibling-completes", "all-capped"]
)
def test_page_retry_cap_marks_gap_and_blocks_completion(host, finish_sibling):
    start(host)
    root = submit(host, "BTC", [list_row(CAP), list_row(VOLUME)])
    first = following(root)
    assert first is not None
    assert not retry(host, first, "09:32")["retry_cap_reached"]
    capped = retry(host, first, "09:33")
    assert capped["retry_cap_reached"]
    second = following(capped)
    assert second is not None and second["entered_via"]["row"] == VOLUME
    assert second["task_id"] != first["task_id"]
    if finish_sibling:
        assert not enter(host, capped, VOLUME, [], clock="09:34")["complete"]
    else:
        assert not retry(host, second, "09:34")["retry_cap_reached"]
        assert retry(host, second, "09:35")["retry_cap_reached"]
    new_launch(host)
    resumed = new_board(host, "10:01", btc_parent())
    assert following(resumed) is None
    saved = snapshot(host)
    assert saved.get("status") == "interrupted"
    expected = {f"BTC/{first['task_id']}"}
    if not finish_sibling:
        expected.add(f"BTC/{second['task_id']}")
    assert {(gap["scope"], gap["reason"]) for gap in saved["gaps"]} == {
        (scope, "retry_cap") for scope in expected
    }
    assert "BTC" not in committed(host)["watermark"]["completed_classes"]


def test_reuse_plan_and_first_board_continue_from_page_records(host):
    start(host)
    root = submit(host, "BTC", [list_row(CAP), list_row(VOLUME)])
    cap = enter(host, root, CAP, [], clock="09:32")
    new_launch(host)
    board_result = new_board(host, "10:01", btc_parent())
    step = following(board_result)
    assert step is not None and step == following(cap)
    payload = board(f"{DAY}T10:02", time("10:01"), [btc_parent()])
    for op in ("plan", "apply"):
        reuse = host.skill("reuse", payload, extra=("--op", op))
        assert following(reuse) == step
    assert enter(
        host, board_result, VOLUME, [], clock="10:03", page_timestamp=time("10:01")
    )["complete"]


def test_completed_btc_same_data_date_not_reread_and_no_new_edition(host):
    start(host)
    reports = host.root / "reports"
    evidence = reports / "_evidence"

    def completed_classes(day=DAY):
        return read_capture_watermark(reports, evidence, day)["completed_classes"]

    root = submit(host, "BTC", [list_row(CAP)])
    assert completed_classes() == []
    assert enter(host, root, CAP, [], clock="09:32")["complete"]
    assert completed_classes() == ["BTC"]
    before = snapshot(host)
    goto(host, "10:00")
    repeated = new_board(host, "10:01", btc_parent(version="v3"))
    assert repeated["candidates"] == [] and following(repeated) is None
    assert snapshot(host) == before
    assert completed_classes() == ["BTC"]

    host.tick(f"{DAY}T16:00")
    next_day = "2026-12-23"
    advanced = btc_parent(data_date=DAY, row_date=DAY, version="v4")
    host.skill(
        "board",
        board(
            f"{DAY}T16:01",
            time("15:45"),
            [advanced],
        ),
        extra=("--builtin-calendars",),
    )
    tick_visible_wechat(host, f"{next_day}T09:00")
    result = host.skill(
        "board",
        board(
            f"{next_day}T09:31",
            f"{next_day}T09:30+08:00",
            [advanced | {"version": "v5"}],
        ),
        extra=("--builtin-calendars",),
    )
    assert following(result)["task_id"] == "root"
    assert completed_classes(next_day) == []
    caught_up = reading(
        "BTC",
        [],
        observed_at=f"{next_day}T09:32+08:00",
        page_timestamp=f"{next_day}T09:30+08:00",
        class_version="v5",
    )
    assert host.skill("members", caught_up)["complete"]
    assert completed_classes(next_day) == ["BTC"]


def test_disqualified_board_does_not_reuse_btc_tree_and_keeps_sibling(host):
    sibling = btc_parent(name="港股", market="HK", strength=86, temperature="温")
    start(host, siblings=[sibling])
    assert submit(host, "BTC", [instrument("RSR", 20)])["complete"]
    assert host.skill(
        "members",
        membership(
            "港股",
            f"{DAY}T09:32",
            [
                member(
                    "03032",
                    market="HK",
                    data_date=BASIS,
                    strength=92,
                    signals=["温转热"],
                    detail_source="fixture/hk-detail",
                )
                | {"code": "03032"},
            ],
        ),
    )["complete"]
    goto(host, "10:00")
    result = new_board(host, "10:01", btc_parent(strength=21), sibling)
    assert following(result) is None
    state = committed(host)
    assert state["watermark"]["completed_classes"] == ["港股"]
    assert state["daily_json"]["classes"]["BTC"]["assets"] == []
    assert state["daily_json"]["classes"]["BTC"]["status"] == "not_selected"


def capture_dec22_tree(host):
    start(host)
    root = submit(
        host,
        "BTC",
        [
            instrument("BTC", 3, hit=False, section="BTC", strength=100),
            list_row("大类资产"),
            list_row(CAP),
            list_row(VOLUME),
            group_row(MONEY, 13, "凉"),
            list_row(WINTER),
        ],
        self_row=btc_self(3, temperature="寒"),
    )
    cap = enter(host, root, CAP, [instrument("BTC", 3, hit=False)], clock="09:32")
    volume = enter(
        host,
        cap,
        VOLUME,
        [instrument("ZEC", 42, hit=False, signals=["下行开始", "凉转寒"])],
        clock="09:33",
    )
    money = enter(
        host,
        volume,
        MONEY,
        [
            list_row(INDUSTRIES, section="加密币组合"),
            instrument("RSR", 20, clock="09:34", section="加密币"),
            instrument("XRP", 15, hit=False, section="加密币"),
        ],
        clock="09:34",
        self_row=group_row(MONEY, 13, "凉"),
    )
    industries = enter(
        host,
        money,
        INDUSTRIES,
        [
            group_row(MONEY, 13, "凉"),
            group_row("Smart Contract Platforms", 33, "凉"),
            group_row("Infrastructure", 46, "凉"),
            group_row("DeFi", 50, "凉"),
        ],
        clock="09:35",
    )
    for minute, name, decoy in [
        (36, "Smart Contract Platforms", "XPL"),
        (37, "Infrastructure", "ZETA"),
        (38, "DeFi", "O"),
    ]:
        result = submit(
            host,
            name,
            [instrument(decoy, 15, clock=f"09:{minute}")],
            clock=f"09:{minute}",
            parent=following(money)["entered_via"] | {"row": name},
        )
        assert not result["complete"]
        assert following(result) == following(industries)
    assert enter(host, industries, WINTER, [], clock="09:39")["complete"]
    return money


def test_dec22_tree_selects_rsr_and_drops_xpl_zeta_o(host):
    money = capture_dec22_tree(host)
    [rsr] = candidate_rows(snapshot(host))
    assert (
        rsr["instrument_id"],
        rsr["data_date"],
        rsr["strength"],
        rsr["observed_at"],
    ) == (
        "RSR",
        BASIS,
        20,
        time("09:34:00"),
    )
    assert rsr["path"] == ["BTC", MONEY]
    pages = committed(host)["pool"]["crypto_page_observations"]
    assert {row["instrument_id"] for page in pages for row in page["members"]} == {
        "RSR",
    }
    assert {row["instrument_id"] for row in money["raw_members"]} == {"RSR", "XRP"}


def test_dec22_tree_flows_to_frozen_report_inputs(host, visual):  # noqa: F811
    from trend_v3.report_inputs import build_report_inputs

    capture_dec22_tree(host)
    reports = host.root / "reports"
    edition = build_report_inputs(
        reports, reports / "_evidence", host.home / "btc-report",
        day=DAY, cutoff=time("09:40:00"), launch="f" * 32,
        launched_at=f"{BASIS}T16:00:00+08:00", revision="v01",
        release="a" * 40, source_release="b" * 40,
    )
    report = json.loads((edition / "reader-projection.json").read_bytes())
    [btc] = report["short"]
    assert [card["instrument_id"] for card in btc["direct"]] == ["RSR"]
    frozen = json.loads((edition / "class-snapshots.json").read_bytes())
    assert frozen["classes"]["BTC"] == snapshot(host)
    draft = json.loads((edition / "selection-draft.json").read_bytes())
    assert [row["id"] for row in draft["instruments"]] == ["RSR"]


def test_crypto_page_missing_code_uses_instrument_id_after_request_binding(
    host, monkeypatch
):
    start(host, calendar=False)
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    watermark_path = evidence / ".daily-json" / f"{DAY}.commit-meta.json"
    before = watermark_path.read_bytes()
    command = capture_command(host.actions.events[-1][1])
    observed = time("09:31")
    original = register_fixture_frames(
        host.home,
        command,
        reading(
            "BTC",
            [
                instrument("RSR", 20),
            ],
            class_version="v2",
        ),
        observed,
        host.run_offline,
    )
    [row] = original["members"]
    explicit = original | {"members": [row | {"code": "RSR"}]}

    def send(payload):
        path = host.home / "test-crypto-reading.json"
        host.write_private(path, payload)
        return run_hourly_fixture(
            host.home,
            [*command, "members", str(path)],
            observed,
            host.run_offline,
        )

    with monkeypatch.context() as crash:
        crash.setenv("TREND720_CRASH_AFTER_REPLACE", f"{DAY}.json")
        interrupted = send(original)
        assert interrupted.returncode == 87, interrupted.stderr
    assert watermark_path.read_bytes() == before
    [archive] = (evidence / DAY / "pool").glob("crypto_page_observations-*.json")
    archived = archive.read_bytes()
    rejected = send(explicit)
    assert rejected.returncode == 1
    assert "interrupted class commit needs its exact request" in rejected.stderr
    assert watermark_path.read_bytes() == before
    resumed = send(original)
    assert resumed.returncode == 0, resumed.stderr
    assert json.loads(resumed.stdout)["complete"] is True
    assert watermark_path.read_bytes() != before
    assert (archive.read_bytes(), list(archive.parent.glob(archive.name))) == (
        archived,
        [archive],
    )
    [saved] = snapshot(host)["observations"]
    assert (saved["code"], saved["reason"]) == (
        "RSR",
        "unverified_market_calendar_read_only",
    )
    assert committed(host)["watermark"]["completed_classes"] == ["BTC"]


def test_crypto_page_nested_frames_are_verified_and_omitted_from_offline_visual_export(
    host,
):
    start(host)
    result = submit(host, "BTC", [instrument("RSR", 20)])
    assert result["complete"]
    captured = committed(host)
    [record] = captured["pool"]["crypto_page_observations"]
    [row] = record["members"]
    refs = captured["verified_frames"]
    assert row["detail_source"] in refs
    assert record["sections"][0]["tail_evidence"] in refs
    previous_frame = row["detail_source"]

    new_launch(host)
    new_board(host, "10:01", btc_parent())
    replay = reading(
        "BTC",
        [
            instrument(
                "RSR",
                20,
                clock="10:02",
                detail_source=previous_frame,
            )
        ],
        clock="10:02",
        page_timestamp=time("10:01"),
    )
    host.skill(
        "members",
        replay,
        expected_error="visual frame does not match the active hourly wake",
    )
    command = visual_export_command(
        host,
        time("10:03"),
        day=DAY,
        launched_at=time("10:00"),
        pool_input=host.root / "reports" / "_evidence" / DAY / "pool",
    )
    export = host.run_offline(command, capture_output=True, text=True, timeout=10)
    assert export.returncode == 0, export.stderr
    evidence = json.loads(export.stdout)
    assert "BTC" not in evidence["classes"]
    assert "crypto_page_observations" not in evidence


@pytest.mark.parametrize("boundary", ["capped-task", "newer-page"])
def test_late_btc_page_cannot_change_committed_progress(host, boundary):
    start(host)
    root = submit(host, "BTC", [list_row(CAP), list_row(VOLUME)])
    first = following(root)
    if boundary == "capped-task":
        retry(host, first, "09:33")
        current = retry(host, first, "09:34")
        late_step, late_name = first, CAP
    else:
        cap = enter(host, root, CAP, [], clock="09:32")
        late_step, late_name = following(cap), VOLUME
        current = enter(
            host,
            cap,
            VOLUME,
            [instrument("RSR", 20, data_date="2026-12-20", clock="09:34")],
            clock="09:34",
        )
    before = committed(host)
    late = submit(
        host,
        late_name,
        [],
        clock="09:33" if boundary == "newer-page" else "09:32",
        parent=late_step["entered_via"],
    )
    assert late["status"] == "unverified" and late["complete"] is False
    assert committed(host) == before
    assert following(late) == following(current)
    sibling = enter(host, current, VOLUME, [], clock="09:35")
    if boundary == "capped-task":
        assert not sibling["complete"]
        assert [(gap["scope"], gap["reason"]) for gap in snapshot(host)["gaps"]] == [
            (f"BTC/{first['task_id']}", "retry_cap"),
        ]
    else:
        assert sibling["complete"]


@pytest.mark.parametrize(
    "cap_both", [False, True], ids=["sibling-pending", "all-capped"]
)
def test_late_btc_page_returns_committed_navigation_after_a_partial_page(
    host, cap_both
):
    start(host)
    root = submit(host, "BTC", [list_row(CAP), list_row(VOLUME)])
    first = following(root)
    partial = reading(CAP, [], clock="09:33", parent=first["entered_via"])
    partial["sections"][0]["tail_seen"] = False
    assert host.skill("members", partial)["status"] == "partial"

    assert not retry(host, first, "09:34")["retry_cap_reached"]
    capped = retry(host, first, "09:35")
    assert capped["retry_cap_reached"]
    second = following(capped)
    assert second["entered_via"]["row"] == VOLUME
    scopes = {f"BTC/{first['task_id']}"}
    if cap_both:
        assert not retry(host, second, "09:36")["retry_cap_reached"]
        capped = retry(host, second, "09:37")
        assert capped["retry_cap_reached"]
        scopes.add(f"BTC/{second['task_id']}")

    before = committed(host)
    checkpoint_dir = host.root / "reports/_evidence" / DAY / "checkpoints"
    checkpoints = {
        path.name: path.read_bytes() for path in checkpoint_dir.glob("*.json")
    }
    assert len(checkpoints) == len(scopes)
    late = submit(host, CAP, [], clock="09:32", parent=first["entered_via"])
    assert (late["status"], late["complete"]) == ("unverified", False)
    assert committed(host) == before
    assert {path.name: path.read_bytes() for path in checkpoint_dir.glob("*.json")} == (
        checkpoints
    )
    assert following(late) == (None if cap_both else second)
    assert {
        gap["scope"]
        for gap in late["crypto_tree"]["gaps"]
        if gap["reason"] == "retry_cap"
    } == scopes
    assert late["crypto_tree"] == capped["crypto_tree"]


def test_btc_explicit_identity_conflict_is_kept_as_a_member_gap(host):
    start(host)
    result = submit(host, "BTC", [instrument("RSR", 20, status="conflicting_identity")])
    assert not result["complete"] and result["drilldown_candidates"] == []
    saved = snapshot(host)
    assert saved["assets"] == saved["observations"] == []
    assert ("BTC/RSR", "conflicting_identity") in {
        (gap["scope"], gap["reason"]) for gap in saved["gaps"]
    }
    [record] = committed(host)["pool"]["crypto_page_observations"]
    assert record["members"][0]["status"] == "conflicting_identity"


@pytest.mark.parametrize(
    ("fields", "status"),
    [
        pytest.param(
            {"crypto_strength": 33, "temperature": "凉", "signals": []},
            "complete",
            id="above-short-threshold",
        ),
        pytest.param(
            {"crypto_strength": 13, "temperature": "凉", "signals": []},
            "subpools_pending",
            id="within-short-threshold",
        ),
        pytest.param(
            {"crypto_strength": 13, "temperature": "温", "signals": []},
            "complete",
            id="opposite-temperature",
        ),
        pytest.param(
            {"crypto_strength": 13, "signals": []},
            "partial",
            id="missing-temperature",
        ),
        pytest.param({}, "subpools_pending", id="unscored-list"),
        pytest.param(
            {"row_type": "group", "crypto_strength": "-"},
            "subpools_pending",
            id="dash-marked-as-group",
        ),
    ],
)
def test_btc_navigation_uses_strength_instead_of_row_type(host, fields, status):
    start(host)
    name = "Smart Contract Platforms"
    result = submit(host, "BTC", [list_row(name) | fields])
    assert (result["status"], result["complete"]) == (status, status == "complete")
    [record] = committed(host)["pool"]["crypto_page_observations"]
    if status == "subpools_pending":
        assert record["children"] == [name]
        assert following(result)["entered_via"]["row"] == name
        assert enter(host, result, name, [], clock="09:32")["complete"]
    else:
        assert record["children"] == []
        if status == "complete":
            assert following(result) is None
        else:
            assert following(result)["task_id"] == "root"


def test_btc_probe_reuses_complete_tree_and_scans_changed_board(host):
    row = btc_parent()
    start(host, parent=row)

    def probe(clock, parent=row):
        return host.skill(
            "probe",
            board(f"{DAY}T{clock}", time("09:29"), [parent]),
            extra=("--builtin-calendars",),
        )

    goto(host, "10:00")
    assert probe("10:01")["reason"] == "pending_candidates"
    host.skill(
        "board",
        board(f"{DAY}T10:02", time("09:29"), [row]),
        extra=("--builtin-calendars",),
    )
    assert submit(host, "BTC", [], clock="10:03")["complete"]
    goto(host, "11:00")
    result = probe("11:01")
    assert result["status"] == "unchanged" and not result["scan_required"]
    changed = probe("11:02", row | {"strength": 1})
    assert changed["scan_required"] and changed["reason"] == "board_head_changed"


def test_btc_risk_flags_preserve_read_only_observations(host):
    start(host)
    result = submit(
        host,
        "BTC",
        [
            instrument("RSR", 20),
            instrument("ETH", 15, leveraged=True),
            instrument("SOL", 16, inverse_proxy=True),
        ],
    )
    assert result["complete"]
    saved = snapshot(host)
    assert [row["instrument_id"] for row in saved["assets"]] == ["RSR"]
    assert [
        (row["instrument_id"], row["channel"], row["action"])
        for row in saved["observations"]
    ] == [
        ("ETH", "read_only", "observe_short"),
        ("SOL", "read_only", "observe_short"),
    ]
    assert {
        row["instrument_id"]: row["channel"] for row in result["drilldown_candidates"]
    } == {
        "RSR": "binance_demo",
        "ETH": "read_only",
        "SOL": "read_only",
    }


def test_btc_risk_exclusion_survives_merging_the_same_identity(host):
    start(host)
    root = submit(host, "BTC", [instrument("ETH", 20), list_row(CAP)])
    assert enter(
        host,
        root,
        CAP,
        [instrument("ETH", 20, clock="09:32", leveraged=True)],
        clock="09:32",
    )["complete"]
    saved = snapshot(host)
    assert saved["assets"] == []
    [item] = saved["observations"]
    assert (item["instrument_id"], item["channel"], item["paths"]) == (
        "ETH",
        "read_only",
        [["BTC"], ["BTC", CAP]],
    )


@pytest.fixture(scope="module")
def simulated_btc_release(tmp_path_factory):
    home = tmp_path_factory.mktemp("btc-release").resolve()
    pin = "b" * 40
    service = home / ".config/trend-animals/skill-releases" / pin / "services/trend_v3"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    skill = Path(".agents/skills/trend-v3-daily-report")
    for source in (Path("src"), skill):
        shutil.copytree(SERVICE / source, service / source, ignore=ignore)
    return home, pin, service


def test_release_switch_rewalks_completed_btc_tree(simulated_btc_release, monkeypatch):
    from trend_v3.report_inputs import build_report_inputs

    home, pin, service = simulated_btc_release
    host = make_scheduled_host(home, monkeypatch)
    start(host)
    root = submit(host, "BTC", [list_row(CAP)])
    old_task = following(root)["task_id"]
    assert enter(
        host, root, CAP, [instrument("ETH", 20, clock="09:32")], clock="09:32"
    )["complete"]
    assert [row["instrument_id"] for row in candidate_rows(snapshot(host))] == ["ETH"]
    assert committed(host)["watermark"]["completed_classes"] == ["BTC"]
    pages = committed(host)["pool"]["crypto_page_observations"]
    assert {len(row["binding"]) for row in pages} == {4}

    monkeypatch.setattr(host.launcher, "SERVICE_ROOT", service)
    new_launch(host)
    assert Path(capture_command(host.actions.events[-1][1])[1]).is_relative_to(service)
    switched = new_board(host, "10:01", btc_parent(version="v3"))
    reasons = {row["name"]: row["reason"] for row in switched["class_decisions"]}
    assert switched["candidates"] == ["BTC"], reasons
    assert following(switched)["task_id"] == "root"
    root = submit(
        host,
        "BTC",
        [list_row(CAP)],
        clock="10:02",
        page_timestamp=time("10:01"),
    )
    assert not root["complete"] and following(root)["task_id"] == old_task
    assert snapshot(host)["status"] == "interrupted"
    assert committed(host)["watermark"]["completed_classes"] == []
    assert not candidate_rows(snapshot(host))
    assert enter(
        host,
        root,
        CAP,
        [instrument("RSR", 20, clock="10:03")],
        clock="10:03",
        page_timestamp=time("10:01"),
    )["complete"]
    saved = snapshot(host)
    assert saved["status"] == "complete"
    [item] = candidate_rows(saved)
    assert item["instrument_id"] == "RSR" and item["observed_at"] == time("10:03:00")
    assert committed(host)["watermark"]["completed_classes"] == ["BTC"]
    pages = committed(host)["pool"]["crypto_page_observations"]
    assert [record["binding"][4:] for record in pages] == [[], [], [pin], [pin]]

    wake_path = host.state / "scheduled-slot.json"
    wake = json.loads(wake_path.read_bytes())
    slot = time("11:00")
    host.write_private(wake_path, wake | {"slot": slot})
    hourly = host.launcher.hourly_command(
        host.root, DAY, wake["launch"], datetime.fromisoformat(slot)
    )
    host.actions.events.append((host.actions.events[-1][0], f"小时命令: {hourly}"))
    repeated = new_board(host, "11:01", btc_parent(version="v4"))
    assert repeated["class_decisions"][0]["reason"] == "already_completed"
    assert snapshot(host) == saved
    reports = host.root / "reports"
    edition = build_report_inputs(
        reports,
        reports / "_evidence",
        home / "btc-release-report",
        day=DAY,
        cutoff=time("11:05:00"),
        launch=wake["launch"],
        launched_at=f"{BASIS}T16:00:00+08:00",
        revision="v01",
        release=pin,
        source_release=pin,
    )
    report = json.loads((edition / "reader-projection.json").read_bytes())
    [btc] = report["short"]
    assert [card["instrument_id"] for card in btc["direct"]] == ["RSR"]
    frozen = json.loads((edition / "class-snapshots.json").read_bytes())
    assert frozen["classes"]["BTC"] == saved
    for field in ("local_strength", "signal_events", "trend"):
        proof = report["collection"]["evidence"][f"/short/0/direct/0/{field}"]
        assert proof["source"].startswith("class-snapshots.json#$.classes.BTC.")
        assert proof["observed_at"] == item["observed_at"]


@pytest.mark.parametrize("scenario", ["stored-status", "unsynchronized-stop"])
def test_release_switch_ignores_prior_release_btc_checkpoints(
    visual,  # noqa: F811
    tmp_path,
    monkeypatch,
    scenario,
):
    old_pin, new_pin = "a" * 40, "b" * 40
    current = old_pin if scenario == "stored-status" else None
    monkeypatch.setattr(
        visual, "collector_release_identity", lambda: current, raising=False
    )
    reports = tmp_path / "reports"
    evidence = reports / "_evidence"
    scope = "BTC/root"
    args = SimpleNamespace(
        day=DAY,
        state=evidence / ".hourly-visual.json",
        action="checkpoint",
        op="status",
        scope_key=scope,
        slot=time("10:00"),
        launch="b" * 32,
    )
    four = [["class", "v2"], BASIS, f"{BASIS}T16:01:00+08:00", "short"]
    payload = {
        "step_key": "scroll",
        "reason": "synthetic timeout",
        "observed_at": time("10:03:00"),
        "hard_stop": True,
    }

    def checkpoint(op="status", key=scope, *, state=None, reading=None):
        request = SimpleNamespace(**(vars(args) | {"op": op, "scope_key": key}))
        return visual.checkpoint_command(request, reading or {}, state), request

    def saved_path(key):
        return evidence / DAY / "checkpoints" / (key.replace("/", "%") + ".json")

    if scenario == "stored-status":
        old = PageCheckpointStore(evidence, DAY, binding=[*four, old_pin])
        legacy = PageCheckpointStore(evidence, DAY, binding=four)
        latest = PageCheckpointStore(evidence, DAY, binding=[*four, new_pin])
        migration = "BTC/t000000000001"
        previous = "BTC/t000000000002"
        ordinary = "港股/甲"
        old.record_page(scope, 0, [{"identity": "old"}], expected_total=2)
        retry_args = (scope, "scroll", "synthetic timeout")
        assert not old.record_retry(*retry_args)["retry_cap_reached"]
        assert old.record_retry(*retry_args, observed_at=time("09:35"))[
            "retry_cap_reached"
        ]
        old.skip_scope(
            previous, "synthetic hard stop", hard_stop=True, observed_at=time("09:35")
        )
        legacy.record_page(migration, 0, [{"identity": "legacy"}], expected_total=2)
        legacy.record_page(ordinary, 0, [{"identity": "ordinary"}], expected_total=2)
        assert checkpoint()[0]["skipped"] and len(checkpoint()[0]["pages"]) == 1
        assert checkpoint(key=previous)[0]["hard_stop"]

        current = new_pin
        latest.record_page(
            "BTC/t000000000003", 0, [{"identity": "new"}], expected_total=2
        )
        for key in (scope, migration, previous):
            result, _ = checkpoint(key=key)
            assert not result["skipped"] and not result["hard_stop"], result
            assert result["pages"] == result["retries"] == []
        assert checkpoint(key=None)[0]["scopes"] == ["BTC/t000000000003", ordinary]
        assert checkpoint(key=ordinary)[0]["rows"] == [{"identity": "ordinary"}]
        assert checkpoint(key="BTC/t000000000003")[0]["rows"] == [{"identity": "new"}]
        before = saved_path(scope).read_bytes()
        for op in ("record", "skip"):
            late, _ = checkpoint(op, reading=payload)
            assert late["pages"] == late["retries"] == [] and not late["hard_stop"]
            assert saved_path(scope).read_bytes() == before
        return

    def capture_board(state, clock, launch, slot):
        request = SimpleNamespace(
            **(vars(args) | {"action": "board", "launch": launch, "slot": time(slot)})
        )
        value = visual.with_builtin_applicability(
            board(f"{DAY}T{clock}", time(clock), [btc_parent()]),
            DAY,
            enabled=True,
        )
        at = visual.instant(value["observed_at"])
        result = visual.board_observation(state, request, value, at)
        ref = visual.archive_visual(request, value, result, at, None, at, state)
        visual.sync_daily_json_from_hourly(request, value, result, state, ref)
        return result

    def commit_stop(state, reading):
        stopped, request = checkpoint("skip", state=state, reading=reading)
        assert stopped["hard_stop"] and request.checkpoint_write
        visual.sync_daily_json_from_hourly(request, reading, stopped, state)
        binding, _ = committed_operation_binding(reports, evidence, DAY, "BTC")
        assert binding["checkpoint_transition"] == request.checkpoint_transition
        return stopped, request

    state = {}
    old_launch = "a" * 32
    assert (
        following(capture_board(state, "09:30", old_launch, "09:00"))["task_id"]
        == "root"
    )
    old_candidate = state["active"]["candidates"]["BTC"]
    args.launch, args.slot = old_launch, time("09:00")
    old_reading = payload | {"observed_at": time("09:33:00")}
    checkpoint("record", state=state, reading=old_reading)
    legacy_bytes = saved_path(scope).read_bytes()
    _, request = commit_stop(state, old_reading | {"observed_at": time("09:34:00")})
    assert len(request.checkpoint_transition["binding"]) == 4
    assert saved_path(scope).read_bytes() == legacy_bytes

    args.launch, args.slot = "b" * 32, time("10:00")
    current = new_pin
    board_args = SimpleNamespace(**(vars(args) | {"action": "board"}))
    live, _ = visual.crypto_live_progress(
        board_args,
        old_candidate,
        visual.instant(time("10:01")),
    )
    assert live["next"]["task_id"] == "root"
    assert checkpoint()[0]["retries"] == []
    assert checkpoint(key=None)[0]["scopes"] == []
    assert (
        following(capture_board(state, "10:01", args.launch, "10:00"))["task_id"]
        == "root"
    )
    _, request = commit_stop(state, payload)
    assert request.checkpoint_transition["binding"][4:] == [new_pin]
    assert saved_path(scope).read_bytes() == legacy_bytes

    active_candidate = state["active"]["candidates"]["BTC"]
    observed = visual.instant(time("10:04"))
    current = "c" * 40
    live, _ = visual.crypto_live_progress(board_args, active_candidate, observed)
    assert live["next"]["task_id"] == "root"
    assert checkpoint()[0]["retries"] == []
    assert checkpoint(key=None)[0]["scopes"] == []
    current = new_pin

    # The file is physically present, but its binding is from the previous release.
    # The current committed stop must still be checked through each reader.
    error = "committed checkpoint stop has not synchronized"
    with pytest.raises(DailyJsonCorruptError, match=error):
        visual.crypto_live_progress(board_args, active_candidate, observed)
    for key in (scope, None):
        with pytest.raises(DailyJsonCorruptError, match=error):
            checkpoint(key=key)
    retried, exact = checkpoint("skip", state=state, reading=payload)
    assert (
        retried["hard_stop"]
        and exact.checkpoint_transition == request.checkpoint_transition
    )
    store, key, next_state = exact.checkpoint_write
    store.commit_state(key, next_state)
    assert checkpoint()[0]["hard_stop"]
