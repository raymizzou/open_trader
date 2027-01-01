"""Exercise the offline daily class JSON through its public entry points."""

import fcntl
import json
import os
import select
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
from threading import Barrier, Event
from time import monotonic
from types import SimpleNamespace

import pytest
from test_collection_recovery import (
    COUNTS,
    DAY,
    NAME,
    NEW,
    SLOT,
    STAMP,
    TRADE,
    hk_pool,
    private,
)
from test_daily_tab_schedule import (
    CRYPTO_CLASS,
    SERVICE,
    board,
    capture_command,
    capture_inbox,
    frame_record,
    group,
    member,
    membership,
    register_fixture_frames,
    run_hourly_fixture,
    stage_capture,
    subpool_row,
    tick_visible_wechat,
    visual_export_command,
)
from test_daily_tab_schedule import host as host
from test_t1_class_drilldown_gate import visual as visual

from trend_v3 import daily_class_store
from trend_v3.candidate_channel import classify_candidate_channel
from trend_v3.collection_recovery import load_daily_pool, write_pool_record
from trend_v3.daily_class_store import read_daily_json, upsert_class
from trend_v3.market_calendars import builtin_applicability
from trend_v3.report_inputs import build_report_inputs

SKILL = SERVICE / ".agents/skills/trend-v3-daily-report"
COMMODITIES = "商品期货"


def mark(clock, date=TRADE):
    return f"{date}T{clock}+08:00"


def hourly_command(home, day=DAY, trade_date=TRADE):
    home = home.resolve()
    root = home / ".local/share/trend-animals"
    evidence = root / "reports/_evidence"
    private(home / ".config/trend-animals/daily-state" / f"{day}.launch.json", {
        "home": str(home), "root": str(root), "launch": NEW, "day": day,
        "name": f"trend507-{day}", "terminal": "t1", "argv": ["codex"],
        "tab": "tab", "space": "space",
        "created_ms": int(
            datetime.fromisoformat(mark("16:00", trade_date)).timestamp() * 1000
        ),
    })

    def run(action, payload, *, hour="17", options=(), raw_sources=False,
            slot_day=None, frame_at=None):
        slot = mark(f"{hour}:00", slot_day or trade_date)
        now = payload.get("observed_at", slot) if payload is not None else slot
        marker = home / ".config/trend-animals/daily-state/scheduled-slot.json"
        private(marker, {"day": day, "launch": NEW, "slot": slot, "mode": "normal"})
        args = [
            sys.executable, str(SKILL / "hourly_visual.py"),
            "--state", str(evidence / ".hourly-visual.json"),
            "--slot", slot, "--day", day, "--launch", NEW,
        ]
        if payload is not None:
            if (action != "recover" and not raw_sources
                    and payload.get("blocker") != "login_security"):
                payload = register_fixture_frames(home, args, payload, frame_at or now)
            input_path = private(home / f"input-{day}.json", payload)
            args = [*args, *options, action, input_path]
        else:
            args = [*args, *options, action]
        result = run_hourly_fixture(home, args, now)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    return root / "reports", run


def submit_boards(run, *rows):
    baseline = [row | {"version": "v1"} for row in rows]
    run("board", board(f"{TRADE}T16:01", mark("16:00"), baseline), hour="16",
        options=("--builtin-calendars",))
    return run("board", board(f"{TRADE}T17:31", STAMP, rows),
               options=("--builtin-calendars",))


def commodity_parent():
    return group(COMMODITIES, market=None, data_date=TRADE, strength=17,
                 temperature="凉", version="v2")


def future(code, market, strength):
    return member(code, market=market, instrument_type="future", data_date=TRADE,
                  strength=strength, signals=["凉转寒"],
                  detail_source=f"frames/{code}-detail.png")


def submit_commodities(run, rows, clock="17:32"):
    return run("members", membership(
        COMMODITIES, f"{TRADE}T{clock}", rows, page_timestamp=STAMP,
        class_version="v2", subpool_directory=False,
    ))


def _ac02_isolated_layer1_full_hierarchy(
    host,  # noqa: F811
    monkeypatch,
):
    observed_day, report_day = "2026-12-14", "2026-12-15"
    host.tick(f"{observed_day}T17:00:00")
    monkeypatch.setenv("TREND720_CAPTURE_ISOLATION", "1")
    page = mark("17:00", observed_day)
    names = (
        "跨市场组合", "香港目录", "国债目录", "美股目录", "加密目录",
        "股指期权", "未映射目录",
    )
    rows = [group(name, market=None, version="v1", data_date=observed_day,
                  temperature="热") for name in names]
    payload = board(f"{observed_day}T17:01", page, rows)
    del payload["applicability"]
    first = host.skill("board", payload)
    assert first["candidates"] == list(names)
    assert first["publishable_classes"] == []
    direct = host.skill("members", membership(
        names[0], f"{observed_day}T17:02", [
            member("AAPL", market="US", data_date=observed_day, signals=["温转热"]),
            member("0700.HK", market="HK", data_date=observed_day),
        ],
    ))
    assert direct["complete"] is True
    assert [row["execution_mode"] for row in direct["drilldown_candidates"]] == [
        "read_only",
    ]
    directories = (*names[1:5], names[-1])
    for name, market in zip(
        directories, ("HK", "CFFEX", "US", "CRYPTO", "DCE"), strict=True,
    ):
        result = host.skill("members", membership(
            name, f"{observed_day}T17:03", [member(
                name, market=market, instrument_type="futures_series",
                name=name, data_date=None, strength=50,
            )], subpool_directory=True, page_timestamp=(
                mark("16:30", observed_day) if market == "CFFEX" else page
            ),
        ))
        assert result["complete"] is (market != "DCE")
        if market == "DCE":
            assert result["status"] == "partial"
    series = member(
        "ETF-PUT", name="ETF-PUT", data_date=observed_day,
        instrument_type="option_series", temperature="热", signals=["温转热"],
    )
    manifest = host.skill("members", membership(
        "股指期权", f"{observed_day}T17:04", [series],
    ))
    assert manifest["raw_complete"] and manifest["pending_series"] == ["ETF-PUT"]
    leaf = member(
        "PUT-01", data_date=observed_day, instrument_type="option",
        expiry_group="2027-03", signals=["温转热"],
    )
    option = host.skill("members", membership(
        "股指期权", f"{observed_day}T17:05", [leaf], page="series_components",
        series="ETF-PUT", series_identity=["US", "option_series", "ETF-PUT"],
        expiry_groups=[{"name": "2027-03", "count": 1}],
    ))
    assert option["complete"] and option["raw_complete"]
    assert [row["channel"] for row in option["drilldown_candidates"]] == ["read_only"]
    result = host.run_offline([
        sys.executable, str(SKILL / "collection.py"),
        "read-committed-capture", "--day", report_day,
    ], capture_output=True, text=True, timeout=10,
        env=os.environ | {"HOME": str(host.home)})
    assert result.returncode == 0, result.stderr
    committed = json.loads(result.stdout)
    assert set(committed["watermark"]["completed_classes"]) == set(names[:-1])
    assert all(
        entry["assets"] == [] for entry in committed["daily_json"]["classes"].values()
    )
    assert committed["verified_frames"]


# The approved plan pins this pytest node name.
globals()[
    "test_ac02_isolated_layer1_full_hierarchy_succeeds_with_all_"
    "downstream_and_calendars_offline"
] = _ac02_isolated_layer1_full_hierarchy


@pytest.mark.parametrize("reason", [
    "pending_rescan", "updating", "not_selected", "board_withdrawn",
    "date_conflict", "calendar_withdrawn",
])
def test_watermark_all_six_invalidations_reappearance_recovery_and_sibling_isolation(
    host,  # noqa: F811
    reason,
):
    observed_day, report_day = "2026-12-14", "2026-12-15"
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    a = group("甲", market="CN", version="a1", data_date=observed_day,
              temperature="热")
    b = group("乙", version="b1", data_date=observed_day, temperature="热")

    def submit(hour, rows, *, complete=True, applicability=None):
        host.tick(f"{observed_day}T{hour}:00:00")
        data = board(f"{observed_day}T{hour}:01", mark(f"{hour}:00", observed_day),
                     rows, complete=complete)
        if applicability:
            data["applicability"]["targets"].update(applicability)
            data["applicability"]["target_evidence"].update(
                {market: {"state": "unknown"} for market in applicability}
            )
        return host.skill("board", data, extra=("--builtin-calendars",))

    def scan(hour, row):
        return host.skill("members", membership(
            row["name"], f"{observed_day}T{hour}:02", [member(
                row["name"] + "-ETF", market=row["market"], data_date=observed_day,
            )],
        ))

    launched = datetime.fromisoformat(mark("17:00", observed_day))
    host.actions.created_ms = int(launched.timestamp() * 1000)
    assert submit("17", [a, b])["candidates"] == ["甲", "乙"]
    assert scan("17", a)["complete"] and scan("17", b)["complete"]
    before = daily_class_store.read_capture_watermark(reports, evidence, report_day)
    assert set(before["completed_classes"]) == {"甲", "乙"}
    assert host.skill("probe", {
        "observed_at": mark("17:03", observed_day), "blocker": "login_security",
        "source": "fixture/login-prompt",
    })["status"] == "login_security"
    paused = daily_class_store.read_capture_watermark(reports, evidence, report_day)
    assert paused == before
    recovery = board(f"{observed_day}T17:04", mark("17:00", observed_day), [a, b])
    assert host.skill("recover", recovery | {
        "remote_recovery": {"mode": "direct", "window_visible": True},
    })["status"] == "recovered"

    changed = {
        "pending_rescan": a | {"version": "a2"},
        "updating": a | {"indicator": "flashing_yellow"},
        "not_selected": a | {"strength": 50},
        "board_withdrawn": None,
        "date_conflict": a | {"row_date": "2026-12-11"},
        "calendar_withdrawn": a,
    }[reason]
    if reason == "board_withdrawn":
        submit("18", [b], complete=False)
        after_partial = daily_class_store.read_capture_watermark(
            reports, evidence, report_day,
        )
        assert set(after_partial["completed_classes"]) == {"甲", "乙"}
    affected = [b] if changed is None else [changed, b]
    submit("19", affected,
           applicability={"CN": None} if reason == "calendar_withdrawn" else None)
    after = daily_class_store.read_capture_watermark(reports, evidence, report_day)
    assert after["completed_classes"] == ["乙"]
    assert after["classes"]["乙"] == before["classes"]["乙"]
    assert after["invalidated_classes"]["甲"]["invalidation_reason"] == reason
    assert after["invalidated_classes"]["甲"]["ever_completed"] is True
    assert after["watermark_seq"] > before["watermark_seq"]
    document = read_daily_json(reports, evidence, report_day)
    assert document["classes"]["甲"]["assets"] == []
    if reason == "not_selected":
        assert document["classes"]["甲"]["completed_at"]
    else:
        assert document["classes"]["甲"]["completed_at"] is None
    if reason == "board_withdrawn":
        (evidence / ".hourly-visual.json").unlink()
        assert "甲" in submit("20", [a, b])["candidates"]

        def export(clock):
            proof = visual_export_command(
                host, mark(clock, observed_day), day=report_day,
                launched_at=mark("16:00", observed_day),
            )
            result = host.run_offline(proof, capture_output=True, text=True, timeout=10)
            assert result.returncode == 0, result.stderr
            return json.loads(result.stdout)

        earlier = export("17:10")
        assert earlier["classes"]["甲"]["complete"] is True
        withdrawn = export("19:10")
        assert "甲" not in withdrawn["classes"]
        assert withdrawn["historical_classes"]["甲"]["status"] == "historical"
        fresh = export("20:01:30")["classes"]
        assert fresh["甲"]["pending_rescan"] is True
        assert fresh["乙"]["complete"] is True
        reuse = host.skill("reuse", {
            "observed_at": mark("20:01:40", observed_day),
            "page_timestamp": mark("20:00", observed_day),
        }, extra=("--op", "plan"))
        assert reuse["classes"]["甲"]["action"] == "collect"
        assert reuse["classes"]["乙"]["action"] == "reuse"
        assert scan("20", a)["complete"]
        restored = daily_class_store.read_capture_watermark(
            reports, evidence, report_day,
        )
        assert "甲" in restored["completed_classes"]
        assert "甲" not in restored["invalidated_classes"]
    else:
        recover_row = changed if reason == "pending_rescan" else a
        repeat = submit("20", [recover_row, b])
        if "甲" in repeat["candidates"]:
            assert scan("20", recover_row)["raw_complete"]
        restored = daily_class_store.read_capture_watermark(
            reports, evidence, report_day,
        )
        assert restored["completed_classes"] == ["乙", "甲"]
        assert restored["classes"]["乙"] == before["classes"]["乙"]
        assert "甲" not in restored["invalidated_classes"]


def crypto_held_row(
    symbol, at, *, data_date="2026-12-14", source="fixture/held-crypto",
):
    return {
        "market": "CRYPTO", "instrument_type": "crypto", "surface": "official-detail",
        "instrument_id": symbol, "platform_id": symbol, "code": f"CC.{symbol}USDT",
        "data_date": data_date, "updated_at": at, "observed_at": at,
        "signals": [], "temperature": "平", "source": source,
        "frame_sha256": sha256(source.encode()).hexdigest(),
    }


def stock_held_row(at, *, source="fixture/held-stock"):
    return {
        "market": "CN", "instrument_type": "stock", "surface": "official-detail",
        "platform_id": "300999", "instrument_id": "300999.SZ", "code": "SZ.300999",
        "data_date": "2026-12-14", "updated_at": "2026-12-14T15:00:00+08:00",
        "observed_at": at, "temperature": "平", "signals": [], "source": source,
        "frame_sha256": sha256(source.encode()).hexdigest(),
    }


def hk_held_row(
    at, *, source="fixture/held-hk", data_date="2026-12-14", close="16:10:00",
):
    return {
        "market": "HK", "instrument_type": "stock", "surface": "official-detail",
        "platform_id": "09990", "instrument_id": "9990.HK", "code": "HK.09990",
        "data_date": data_date, "updated_at": f"{data_date}T{close}+08:00",
        "observed_at": at, "temperature": "平", "signals": [], "source": source,
        "frame_sha256": sha256(source.encode()).hexdigest(),
    }


@pytest.mark.parametrize(("invalid", "error"), [
    ({"instrument_id": "9991.HK"}, "invalid stock held observation"),
    ({"instrument_id": "09990"}, "invalid stock held observation"),
    ({"code": "HK.9990"}, "invalid stock held observation"),
    ({"platform_id": "9990"}, "invalid stock held observation"),
    ({"data_date": "2026-12-23"}, "invalid stock held observation"),
    ({"updated_at": "2026-12-24T12:09:59+08:00"}, "invalid stock held observation"),
    ({"surface": "official-market-row"}, "invalid stock held observation"),
    ({"temperature": None, "temperature_unreadable": True},
     "invalid stock held observation"),
    ({"platform_id": "07376", "instrument_id": "7376.HK", "code": "HK.07376"},
     "invalid stock held observation"),
    ({"platform_id": "07399", "instrument_id": "7399.HK", "code": "HK.07399"},
     "invalid stock held observation"),
    ({"old_frame": True}, None),
    ({"updated_at": "2026-12-25T08:06:00+08:00"},
     "invalid stock held observation frame time"),
], ids=["instrument-mismatch", "missing-hk-suffix", "short-broker-code",
        "short-platform-id", "wrong-session", "before-half-day-close", "list",
        "unreadable", "inverse-7376", "inverse-7399",
        "previous-evening-frame", "update-after-frame"])
def test_hk_held_rejects_bad_evidence_then_accepts_half_day_boundary(
    host, invalid, error,  # noqa: F811
):
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    day, basis = "2026-12-25", "2026-12-24"
    host.tick(f"{basis}T16:00:00")

    def register_frame(at, name):
        tick_visible_wechat(host, f"{at[:13]}:00:00")
        command = capture_command(host.actions.events[-1][1])
        frame = frame_record(capture_inbox(command), name, name.encode(), at)
        [staged] = stage_capture(host, command, [frame], at)["records"]
        return {"source": staged["path"], "frame_sha256": frame["sha256"]}

    old = register_frame(f"{basis}T23:05:00+08:00", "previous.png") if (
        invalid.get("old_frame")
    ) else {}
    frame = register_frame(f"{day}T08:05:00+08:00", "hk-stock.png")
    submitted = f"{day}T08:07:00+08:00"
    row = hk_held_row(submitted, data_date=basis, close="12:10:00") | frame

    def submit(value, error=None):
        return host.skill("held", {"observed_at": submitted, "observations": [value]},
                          raw_sources=True, expected_error=error)

    before = daily_class_store.inspect_capture_watermark(reports, evidence, day)
    if old:
        assert submit(row | old)["status"] == "updated"
    else:
        submit(row | invalid, error)
        after = daily_class_store.inspect_capture_watermark(reports, evidence, day)
        assert after == before
        assert submit(row)["status"] == "updated"
    capture = daily_class_store.read_committed_capture(reports, evidence, day)
    [record] = capture["pool"]["held_observations"]
    assert (record["surface"], record["code"], record["instrument_id"]) == (
        "official-detail", "HK.09990", "9990.HK",
    )
    assert capture["watermark"]["held_revision"] == 1


@pytest.mark.parametrize(("code", "detail_id", "wrong_id"), [
    ("80001", "80001.HK", "0001.HK"),
    ("00005", "0005.HK", "00005.HK"),
], ids=["five-digits", "one-zero-removed"])
def test_hk_held_requires_canonical_detail_identity(
    host, code, detail_id, wrong_id,  # noqa: F811
):
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    day = "2026-12-15"
    host.tick("2026-12-14T16:00:00")
    tick_visible_wechat(host, f"{day}T08:00:00")
    at = f"{day}T08:05:00+08:00"
    row = hk_held_row(at) | {"code": f"HK.{code}", "platform_id": code}

    before = daily_class_store.inspect_capture_watermark(reports, evidence, day)
    host.skill("held", {"observed_at": at, "observations": [
        row | {"instrument_id": wrong_id},
    ]}, expected_error="invalid stock held observation")
    assert daily_class_store.inspect_capture_watermark(reports, evidence, day) == before
    assert host.skill("held", {"observed_at": at, "observations": [
        row | {"instrument_id": detail_id},
    ]})["status"] == "updated"
    capture = daily_class_store.read_committed_capture(reports, evidence, day)
    [record] = capture["pool"]["held_observations"]
    assert (record["code"], record["platform_id"], record["instrument_id"]) == (
        f"HK.{code}", code, detail_id,
    )


@pytest.mark.parametrize("invalid", [
    {"data_date": "2026-12-13"},
    {"updated_at": "2026-12-14T14:59:59+08:00"},
    {"updated_at": "2026-12-15T08:06:00+08:00"},
    {"temperature": None, "temperature_unreadable": True},
    {"surface": "official-market-row"},
    {"platform_id": "300998"},
    {"instrument_id": "300999.SH"},
    {"code": "SH.300999"},
    {"market": "SZ"},
    {"old_frame": True},
], ids=["old-day", "early-update", "after-frame", "unreadable", "list",
        "platform-id", "instrument-id", "code", "market", "previous-evening-frame"])
def test_stock_held_rejects_bad_evidence_without_consuming_the_day(
    host,  # noqa: F811
    invalid,
):
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    day = "2026-12-15"
    host.tick("2026-12-14T16:00:00")
    old_source = {}
    if invalid.get("old_frame"):
        tick_visible_wechat(host, "2026-12-14T23:00:00")
        command = capture_command(host.actions.events[-1][1])
        at = "2026-12-14T23:05:00+08:00"
        frame = frame_record(capture_inbox(command), "previous.png", b"previous", at)
        [staged] = stage_capture(host, command, [frame], at)["records"]
        old_source = {"source": staged["path"], "frame_sha256": frame["sha256"]}
    tick_visible_wechat(host, "2026-12-15T08:00:00")
    command = capture_command(host.actions.events[-1][1])
    frame_at = "2026-12-15T08:05:00+08:00"
    submitted = "2026-12-15T08:07:00+08:00"
    frame = frame_record(capture_inbox(command), "stock.png", b"stock detail", frame_at)
    [staged] = stage_capture(host, command, [frame], submitted)["records"]
    row = stock_held_row(submitted, source=staged["path"]) | {
        "frame_sha256": frame["sha256"],
    }

    def submit(value, error=None):
        return host.skill("held", {"observed_at": submitted, "observations": [value]},
                          raw_sources=True, expected_error=error)

    before = daily_class_store.inspect_capture_watermark(reports, evidence, day)
    if old_source:
        assert submit(row | old_source)["status"] == "updated"
    else:
        submit(row | invalid, "invalid stock held observation")
        after = daily_class_store.inspect_capture_watermark(reports, evidence, day)
        assert after == before
        assert submit(row)["status"] == "updated"
    capture = daily_class_store.read_committed_capture(reports, evidence, day)
    [record] = capture["pool"]["held_observations"]
    assert record["surface"] == "official-detail"
    assert record["instrument_id"] == "300999.SZ" and record["code"] == "SZ.300999"
    assert capture["watermark"]["held_revision"] == 1


@pytest.mark.parametrize("market", ["CN", "HK"])
def test_evening_held_stock_rejects_stale_day_and_early_page(tmp_path, market):
    day, basis = "2026-12-25", "2026-12-24"
    reports, run = hourly_command(tmp_path / "evening", day, basis)
    evidence = reports / "_evidence"
    at = f"{basis}T18:05:00+08:00"
    if market == "HK":
        row = hk_held_row(at, data_date=basis, close="12:10:00")
        early = f"{basis}T12:09:59+08:00"
    else:
        row = stock_held_row(at) | {
            "data_date": basis, "updated_at": f"{basis}T15:00:00+08:00",
        }
        early = f"{basis}T14:59:59+08:00"
    before = daily_class_store.inspect_capture_watermark(reports, evidence, day)
    for change in ({"data_date": "2026-12-23"}, {"updated_at": early}):
        with pytest.raises(AssertionError, match="invalid stock held observation"):
            run("held", {"observed_at": at, "observations": [row | change]}, hour="18")
        after = daily_class_store.inspect_capture_watermark(reports, evidence, day)
        assert after == before
    result = run("held", {"observed_at": at, "observations": [row]}, hour="18")
    assert result["status"] == "updated"


def test_crypto_held_rejects_previous_evening_frame(host):  # noqa: F811
    day, basis = "2026-12-15", "2026-12-14"
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    host.tick(f"{basis}T16:00:00")
    tick_visible_wechat(host, f"{basis}T23:00:00")
    command = capture_command(host.actions.events[-1][1])
    evening = f"{basis}T23:05:00+08:00"
    frame = frame_record(capture_inbox(command), "crypto-old.png", b"evening", evening)
    [staged] = stage_capture(host, command, [frame], evening)["records"]
    tick_visible_wechat(host, f"{day}T08:00:00")
    at = f"{day}T08:05:00+08:00"
    before = daily_class_store.inspect_capture_watermark(reports, evidence, day)
    row = crypto_held_row("SOL", at, source=staged["path"]) | {
        "frame_sha256": frame["sha256"],
    }
    host.skill("held", {"observed_at": at, "observations": [row]}, raw_sources=True,
               expected_error="invalid crypto held observation frame time")
    assert daily_class_store.inspect_capture_watermark(reports, evidence, day) == before


@pytest.mark.parametrize("invalid", [
    {"platform_id": "ETH", "instrument_id": "ETH"},
    {"platform_id": "SOL-USDT", "instrument_id": "SOL-USDT"},
    {"data_date": "2026-12-13"},
    {"updated_at": "2026-12-14T23:59:59+08:00"},
    {"updated_at": "2026-12-15T08:06:00+08:00"},
    {"temperature": None, "temperature_unreadable": True},
    {"surface": "official-market-row"},
], ids=["wrong-code", "pair-code", "old-day", "early-update", "after-frame",
        "unreadable", "list"])
def test_crypto_held_rejects_bad_evidence_without_consuming_the_day(
    host,  # noqa: F811
    invalid,
):
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    report_day = "2026-12-15"
    host.tick("2026-12-14T16:00:00")
    tick_visible_wechat(host, "2026-12-15T08:00:00")
    command = capture_command(host.actions.events[-1][1])
    frame_at = "2026-12-15T08:05:00+08:00"
    submitted_at = "2026-12-15T08:07:00+08:00"
    frame = frame_record(capture_inbox(command), "sol.png", b"sol detail", frame_at)
    [registered] = stage_capture(host, command, [frame], submitted_at)["records"]
    row = crypto_held_row("SOL", frame_at) | {
        "observed_at": submitted_at, "source": registered["path"],
        "frame_sha256": frame["sha256"],
    }

    def submit(value, *, error=None):
        return host.skill(
            "held", {"observed_at": submitted_at, "observations": [value]},
            raw_sources=True, expected_error=error,
        )

    prior = daily_class_store.inspect_capture_watermark(reports, evidence, report_day)
    submit(row | invalid, error="invalid crypto held observation")
    after = daily_class_store.inspect_capture_watermark(reports, evidence, report_day)
    assert after == prior
    assert submit(row)["status"] == "updated"
    capture = daily_class_store.read_committed_capture(reports, evidence, report_day)
    [record] = capture["pool"]["held_observations"]
    assert record["code"] == "CC.SOLUSDT" and record["surface"] == "official-detail"
    assert capture["watermark"]["held_revision"] == 1


@pytest.mark.parametrize("legacy_watermark", [False, True])
def test_held_observations_contract_collision_ordering_and_batch_atomicity(
    host,  # noqa: F811
    legacy_watermark,
):
    observed_day, report_day = "2026-12-14", "2026-12-15"
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    host.tick(f"{observed_day}T17:00:00")
    observed = mark("17:10", observed_day)
    first = {
        "market": "CN", "instrument_type": "ETF|A", "instrument_id": "B",
        "code": "B", "platform_id": "B", "data_date": observed_day,
        "updated_at": mark("17:00", observed_day), "observed_at": observed,
        "signals": [], "temperature": None, "temperature_unreadable": True,
        "strength": 72, "source": "fixture/held-one",
        "frame_sha256": sha256(b"fixture/held-one").hexdigest(),
    }
    second = first | {"instrument_type": "ETF", "instrument_id": "A|B",
                      "code": "A|B", "platform_id": "A|B"}

    def hold(rows, *, at=observed, error=None):
        return host.skill("held", {"observed_at": at, "observations": rows},
                          expected_error=error)

    def committed():
        return daily_class_store.read_capture_watermark(reports, evidence, report_day)

    if legacy_watermark:
        upsert_class(
            reports, evidence, report_day, class_snapshot("已提交"), pool_files=[],
        )
        metadata = evidence / ".daily-json" / f"{report_day}.commit-meta.json"
        saved = json.loads(metadata.read_bytes())
        private(metadata, {key: saved[key] for key in ("revision", "binding_ids")})
        previous = read_daily_json(reports, evidence, report_day)
        hold([first, second])
        upgraded = committed()
        assert upgraded["schema_version"] == 2
        assert upgraded["revision"] == previous["revision"]
        assert upgraded["held_revision"] == 1
        assert len(upgraded["held"]["instruments"]) == 2
        assert read_daily_json(reports, evidence, report_day) == previous
        return

    hold([first, second])
    original = committed()
    assert original["revision"] == 0
    assert original["held_revision"] == 1
    expect_keys = {
        sha256(json.dumps([item[field] for field in ("market", "instrument_type",
                                                    "instrument_id")],
                          separators=(",", ":")).encode()).hexdigest()
        for item in (first, second)
    }
    assert set(original["held"]["instruments"]) == expect_keys
    with pytest.raises(daily_class_store.DailyJsonMissingError):
        read_daily_json(reports, evidence, report_day)
    pool = evidence / report_day / "pool"
    held_files = set(pool.glob("held_observations-*.json"))
    assert len(held_files) == 2

    hold([first, second])
    assert committed() == original
    newer_seen = mark("17:12", observed_day)
    hold([first | {"updated_at": mark("16:59", observed_day),
                   "observed_at": newer_seen}], at=newer_seen)
    assert committed() == original
    hold([first | {"strength": 71}], error="conflicting held observation")
    improved = first | {"observed_at": newer_seen, "strength": 76}
    incomplete = {key: value for key, value in second.items() if key != "signals"}
    hold([improved, incomplete], at=newer_seen, error="invalid held observation")
    assert committed() == original
    assert set(pool.glob("held_observations-*.json")) == held_files

    hold([improved], at=newer_seen)
    after = committed()
    assert after["watermark_seq"] == original["watermark_seq"] + 1
    assert after["held_revision"] == 2 and after["revision"] == 0
    assert datetime.fromisoformat(after["updated_at"]) == datetime.fromisoformat(
        newer_seen,
    )
    assert set(after["held"]["instruments"]) == expect_keys
    parent = group(
        "未入选", data_date=observed_day, version="v1", strength=50, temperature="平",
    )
    host.skill("board", board(
        f"{observed_day}T17:13", mark("17:00", observed_day), [parent],
    ))
    day_json = reports / report_day / f"{report_day}.json"
    private(day_json, {"corrupt": True})
    result = host.run_offline([
        sys.executable, str(SKILL / "collection.py"), "rebuild-daily-json",
        "--day", report_day,
    ], capture_output=True, text=True, timeout=10,
        env=os.environ | {"HOME": str(host.home)})
    assert result.returncode == 0, result.stderr
    rebuilt = committed()
    assert rebuilt["held"] == after["held"]
    assert rebuilt["held_revision"] == after["held_revision"]
    assert rebuilt["watermark_seq"] == after["watermark_seq"] + 2


@pytest.mark.parametrize("crash_window", ["before_document", "after_document"])
def _committed_read_boundary_and_cross_hour_tab_exit(
    host,  # noqa: F811
    monkeypatch, crash_window,
):
    observed_day, report_day = "2026-12-14", "2026-12-15"
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    target = reports / report_day / f"{report_day}.json"
    pool = evidence / report_day / "pool"
    watermark = evidence / ".daily-json" / f"{report_day}.commit-meta.json"
    host.tick(f"{observed_day}T17:00:00")
    a = group("甲", version="a1", data_date=observed_day, temperature="热")
    b = group("乙", version="b1", data_date=observed_day, temperature="热")
    page = mark("17:00", observed_day)
    host.skill("board", board(f"{observed_day}T17:01", page, [a, b]))
    hourly = capture_command(host.actions.events[-1][1])
    inbox = capture_inbox(hourly)
    staged = []
    for name in ("first.png", "second.png"):
        frame = frame_record(inbox, name, name.encode(), mark("17:08", observed_day))
        result = stage_capture(
            host, hourly, [frame], mark("17:09", observed_day),
        )
        staged.append(result["mapping"][name])
    submitted = host.home / "member-reading.json"
    when = mark("17:13", observed_day)
    first = register_fixture_frames(host.home, hourly, membership(
        "甲", f"{observed_day}T17:10", [member("ONE", data_date=observed_day)],
        page_timestamp=page, class_version="a1",
    ), mark("17:10", observed_day), host.run_offline)
    first["members"][0]["source"] = f"{staged[0]}#instrument"
    different_frame = first | {
        "members": [first["members"][0] | {"source": f"{staged[1]}#instrument"}],
    }
    later = register_fixture_frames(host.home, hourly, membership(
        "乙", f"{observed_day}T17:12", [member("TWO", data_date=observed_day)],
        page_timestamp=page, class_version="b1",
    ), mark("17:12", observed_day), host.run_offline)

    def cli(payload, *, at=when):
        command = [*hourly, "members", private(submitted, payload)]
        return run_hourly_fixture(host.home, command, at, host.run_offline)

    def read_cli(action):
        return host.run_offline([
            sys.executable, str(SKILL / "collection.py"), action, "--day", report_day,
        ], capture_output=True, text=True, timeout=10,
            env=os.environ | {"HOME": str(host.home)})

    before = watermark.read_bytes()
    state = evidence / ".hourly-visual.json"
    before_document = crash_window == "before_document"
    with monkeypatch.context() as crash:
        hook = "BEFORE" if before_document else "AFTER"
        crash.setenv(f"TREND720_CRASH_{hook}_REPLACE", target.name)
        assert cli(first).returncode == (86 if before_document else 87)
    assert target.exists() is not before_document
    assert watermark.read_bytes() == before
    staged_pool = {entry.name: entry.read_bytes() for entry in pool.iterdir()}
    after_crash_state = state.read_bytes()
    if before_document:
        assert not load_daily_pool(pool, report_day)["member_observations"]
        result = read_cli("read-daily-json")
        assert result.returncode == 1
        assert json.loads(result.stdout)["status"] == "missing"
        for action in ("read-capture-watermark", "read-committed-capture"):
            result = read_cli(action)
            assert result.returncode == 0 and "ONE" not in result.stdout
        assert cli(later).returncode == 0
        members = load_daily_pool(pool, report_day)["member_observations"]
        assert [entry["group"] for entry in members] == ["乙"]
    else:
        for action in (
            "read-daily-json", "read-capture-watermark", "read-committed-capture",
        ):
            result = read_cli(action)
            assert result.returncode == 1, result.stdout
            assert json.loads(result.stdout)["status"] == "needs_verification"
        with pytest.raises(daily_class_store.DailyJsonCorruptError):
            load_daily_pool(pool, report_day)
        assert cli(later).returncode == 1
        assert cli(first | {"observed_at": when}).returncode == 1
        assert cli(different_frame).returncode == 1
        assert {
            entry.name: entry.read_bytes() for entry in pool.iterdir()
        } == staged_pool
        assert state.read_bytes() == after_crash_state
    exact = cli(first)
    assert exact.returncode == 0, exact.stderr
    assert json.loads(exact.stdout)["complete"] is True
    if not before_document:
        second = cli(later)
        assert second.returncode == 0, second.stderr
    host.tick(f"{observed_day}T18:00:00")
    assert cli(first, at=mark("18:10", observed_day)).returncode == 1
    (host.state / f"{report_day}.launch.json").unlink()
    result = read_cli("read-committed-capture")
    assert result.returncode == 0, result.stderr
    proof = json.loads(result.stdout)
    assert set(proof["watermark"]["completed_classes"]) == {"甲", "乙"}
    assert [row["group"] for row in proof["pool"]["member_observations"]] == [
        "甲", "乙",
    ]
    assert staged[0] in proof["verified_frames"]
    assert staged[1] not in proof["verified_frames"]
    assert any(ref.startswith("capture-frames/") for ref in proof["verified_frames"])
    assert proof["pool"]["member_observations"][0]["members"][0]["source"].endswith(
        "#instrument",
    )


# The approved plan pins this pytest node name.
globals()[
    "test_committed_read_boundary_excludes_uncommitted_pool_and_"
    "supports_cross_hour_tab_exit"
] = _committed_read_boundary_and_cross_hour_tab_exit


@pytest.mark.parametrize("crash_after", ["document", "watermark"])
@pytest.mark.parametrize("op", ["record", "skip"])
def test_checkpoint_stop_exact_retry_across_commit_windows(
    host,  # noqa: F811
    monkeypatch, crash_after, op,
):
    observed_day, report_day = "2026-12-14", "2026-12-15"
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    target = reports / report_day / f"{report_day}.json"
    watermark = evidence / ".daily-json" / f"{report_day}.commit-meta.json"
    host.tick(f"{observed_day}T17:00:00")
    parents = [group(name, version="same", data_date=observed_day, temperature="热")
               for name in ("甲", "乙")]
    page = mark("17:00", observed_day)
    host.skill("board", board(f"{observed_day}T17:01", page, parents))
    hourly = capture_command(host.actions.events[-1][1])
    submitted = host.home / "checkpoint-reading.json"
    now = mark("17:15", observed_day)
    base = {"step_key": "scroll", "reason": "fixture timeout",
            "observed_at": mark("17:10", observed_day)}

    def checkpoint(op, scope, payload=None):
        args = [*hourly, "--op", op, "--scope-key", scope, "checkpoint"]
        if payload is not None:
            args.append(private(submitted, payload))
        return run_hourly_fixture(host.home, args, now, host.run_offline)

    assert checkpoint("record", "甲", base).returncode == 0
    terminal = base | {"observed_at": mark("17:12", observed_day)}
    path = evidence / report_day / "checkpoints/甲.json"
    original = path.read_bytes()
    if op == "skip":
        terminal |= {"hard_stop": True}
    with monkeypatch.context() as crash:
        crash.setenv("TREND720_CRASH_AFTER_REPLACE",
                     target.name if crash_after == "document" else watermark.name)
        assert checkpoint(op, "甲", terminal).returncode == 87
    assert path.read_bytes() == original
    assert json.loads(original)["skipped"] is False
    assert checkpoint("status", "甲").returncode == 1
    for different in ({"step_key": "different"}, {"reason": "different"},
                      {"duration_seconds": 2}):
        assert checkpoint(op, "甲", terminal | different).returncode == 1
        assert path.read_bytes() == original
    assert checkpoint("record", "甲", terminal | {"step_key": "other"}).returncode == 1
    assert checkpoint("record", "甲", {
        "page_index": 0, "rows": ["new row"], "observed_at": terminal["observed_at"],
    }).returncode == 1
    assert path.read_bytes() == original
    if crash_after == "watermark":
        assert checkpoint("record", "乙", terminal).returncode == 0
    else:
        with pytest.raises(daily_class_store.DailyJsonCorruptError):
            read_daily_json(reports, evidence, report_day)
        result = host.run_offline([
            sys.executable, str(SKILL / "collection.py"),
            "read-daily-json", "--day", report_day,
        ], capture_output=True, text=True, timeout=10,
            env=os.environ | {"HOME": str(host.home)})
        assert result.returncode == 1
        assert json.loads(result.stdout)["status"] == "needs_verification"
    before_retry = watermark.read_bytes()
    changed = json.loads(original)
    changed["retries"][0]["reason"] = "different stored retry"
    private(path, changed)
    corrupted = path.read_bytes()
    assert checkpoint(op, "甲", terminal).returncode == 1
    assert path.read_bytes() == corrupted and watermark.read_bytes() == before_retry
    path.write_bytes(original)
    exact = checkpoint(op, "甲", terminal)
    assert exact.returncode == 0, exact.stderr
    assert json.loads(path.read_bytes())["skipped"] is True
    assert json.loads(path.read_bytes())["hard_stop"] is (op == "skip")
    assert checkpoint("status", "甲").returncode == 0
    if crash_after == "watermark":
        assert watermark.read_bytes() == before_retry
    assert (
        read_daily_json(reports, evidence, report_day)["classes"]["甲"]["status"]
        == "interrupted"
    )


def test_suspended_committed_reader_does_not_hold_writer_lock(tmp_path, monkeypatch):
    reports = tmp_path.resolve()
    evidence = reports / "_evidence"
    first = class_snapshot("甲")
    upsert_class(reports, evidence, DAY, first, pool_files=[])
    before = daily_class_store.read_capture_watermark(reports, evidence, DAY)
    suspended, resume = Event(), Event()
    load = daily_class_store._read_pool_for_watermark

    def suspend_first_read(*args, **kwargs):
        if not suspended.is_set():
            suspended.set()
            assert resume.wait(timeout=10)
        return load(*args, **kwargs)

    monkeypatch.setattr(
        daily_class_store, "_read_pool_for_watermark", suspend_first_read,
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        read = executor.submit(
            daily_class_store.read_committed_capture, reports, evidence, DAY,
        )
        try:
            assert suspended.wait(timeout=5)
            later = first | {
                "strength": 83, "observed_at": mark("17:45"),
                "completed_at": mark("17:45"),
            }
            write = executor.submit(
                upsert_class, reports, evidence, DAY, later, pool_files=[],
            )
            assert write.result(timeout=5)["changed"]
            assert not read.done()
        finally:
            resume.set()
        view = read.result(timeout=5)
    assert view["watermark"]["watermark_seq"] == before["watermark_seq"] + 1
    assert view["daily_json"]["classes"]["甲"]["strength"] == 83


def test_late_hourly_writer_preserves_next_report_day_state(host, visual):  # noqa: F811
    state = host.root / "reports/_evidence/.hourly-visual.json"
    snapshots = {}
    for day, name in ((TRADE, "当日旧版"), (DAY, "次日报告")):
        host.tick(f"{day}T16:00:00")
        host.skill("board", board(
            f"{day}T16:01", mark("16:00", day),
            [group(name, data_date=day, strength=50, temperature="平")],
        ))
        snapshots[day] = json.loads(state.read_bytes())
    latest = state.read_bytes()
    previous = snapshots[TRADE]
    args = SimpleNamespace(state=state, slot=previous["slot"])
    visual.persist_hourly_state(args, previous | {"completed": {}}, previous)
    assert state.read_bytes() == latest
    assert snapshots[DAY]["slot"] == mark("16:00", DAY)


@pytest.mark.parametrize("when", ["before", "after"])
def test_first_v2_capture_seals_from_v1_only_after_document_commit(
    host,  # noqa: F811
    monkeypatch, when,
):
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    target = reports / DAY / f"{DAY}.json"
    metadata = evidence / ".daily-json" / f"{DAY}.commit-meta.json"
    upsert_class(reports, evidence, DAY, class_snapshot("旧类"), pool_files=[])
    initial = json.loads(metadata.read_bytes())
    private(metadata, {key: initial[key] for key in ("revision", "binding_ids")})
    v1 = metadata.read_bytes()
    for directory in (evidence, evidence / DAY):
        directory.mkdir(mode=0o700, exist_ok=True)
        directory.chmod(0o700)
    host.tick(f"{TRADE}T18:00:00")
    command = capture_command(host.actions.events[-1][1])
    observed = mark("18:03")
    row = group(
        "新类", version="v1", data_date=TRADE, strength=50, temperature="平",
    )
    proof = register_fixture_frames(
        host.home, command, board(observed[:-6], mark("18:00"), [row]),
        observed, host.run_offline,
    )
    payload = private(host.home / "first-v2.json", proof)

    def submit():
        return run_hourly_fixture(
            host.home, [*command, "board", payload], observed, host.run_offline,
        )

    with monkeypatch.context() as crash:
        crash.setenv(f"TREND720_CRASH_{when.upper()}_REPLACE", target.name)
        assert submit().returncode == (86 if when == "before" else 87)
    assert metadata.read_bytes() == v1
    pool = evidence / DAY / "pool"
    if when == "before":
        assert not load_daily_pool(pool, DAY)["board_observations"]
        assert set(read_daily_json(reports, evidence, DAY)["classes"]) == {"旧类"}
    else:
        with pytest.raises(daily_class_store.DailyJsonCorruptError):
            load_daily_pool(pool, DAY)
    result = submit()
    assert result.returncode == 0, result.stderr
    sealed = daily_class_store.read_committed_capture(reports, evidence, DAY)
    assert set(sealed["daily_json"]["classes"]) == {"旧类", "新类"}
    assert sealed["watermark"]["schema_version"] == 2
    assert len(sealed["pool"]["board_observations"]) == 1


def read_in_new_process(path):
    result = subprocess.run(
        [
            sys.executable, "-c",
            "import pathlib, sys; print(pathlib.Path(sys.argv[1]).read_text())",
            str(path),
        ],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_first_class_persists_immediately_and_independent_session_reads_back(tmp_path):
    reports, run = hourly_command(tmp_path)
    hk = group(NAME, market="HK", data_date=TRADE, strength=83,
               temperature="温", version="v2")
    assert set(submit_boards(run, commodity_parent(), hk)["candidates"]) == {
        COMMODITIES, NAME,
    }
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]

    target = reports / DAY / f"{DAY}.json"
    first = read_in_new_process(target)
    assert first["schema_version"] == 1
    assert first["report_date"] == DAY
    assert first["revision"] == 1
    assert first["updated_at"].endswith("+08:00")
    a = first["classes"][COMMODITIES]
    assert a["class_id"] == COMMODITIES and a["class_revision"] == 1
    assert a["status"] == "complete"
    assert a["data_date"] == TRADE and a["source_version"] == "v2"
    assert a["version_key"] == ["class", "v2"]
    assert datetime.fromisoformat(a["board_page_timestamp"]) == datetime.fromisoformat(
        STAMP
    )
    assert (a["strength"], a["temperature"], a["direction"]) == (17, "凉", "short")
    assert a["path"][-1] == COMMODITIES
    assert a["assets"] == a["gaps"] == []
    assert [row["instrument_id"] for row in a["observations"]] == ["ZN"]
    assert a["evidence_binding"]["record_digests"]
    assert datetime.fromisoformat(a["completed_at"]) == datetime.fromisoformat(
        mark("17:32")
    )

    directory = [
        subpool_row(name, 85, "温", kind="etf_group") for name in COUNTS
    ]
    manifest = run("members", membership(
        NAME, f"{TRADE}T17:33", directory, page_timestamp=STAMP, class_version="v2",
    ))
    assert manifest["pending_subpools"] == list(COUNTS)
    expected = []
    for minute, (subpool, count) in enumerate(COUNTS.items(), start=34):
        rows = [
            member(
                f"{minute}{i:02}.HK", market="HK", data_date=None, strength=52,
                leveraged=False,
            ) | {"code": f"{minute}{i:02}.HK"}
            for i in range(count)
        ]
        if minute < 37:
            rows[0].update(
                name="合成香港宽基ETF",
                signals=["温转热"], strength=86, data_date=TRADE,
                detail_source=f"frames/{minute}00-detail.png",
            )
            expected.append((rows[0]["instrument_id"], [NAME, subpool]))
        result = run("members", membership(
            NAME, f"{TRADE}T17:{minute}", rows, page="subpool_components",
            page_timestamp=STAMP, class_version="v2", subpool=subpool,
            subpool_identity=["HK", "etf_group", subpool],
        ))
    assert result["complete"]
    second = read_in_new_process(target)
    assert second["revision"] > first["revision"]
    assert second["classes"][COMMODITIES] == a
    b = second["classes"][NAME]
    assert b["status"] == "complete"
    assert datetime.fromisoformat(b["completed_at"]) == datetime.fromisoformat(
        mark("17:37")
    )
    actionable = [item for item in expected if item[1][-1] == "宽基ETF"]
    observed = [item for item in expected if item not in actionable]
    assert sorted((row["instrument_id"], row["path"]) for row in b["assets"]) == sorted(
        actionable
    )
    assert sorted(
        (row["instrument_id"], row["path"]) for row in b["observations"]
    ) == sorted(observed)
    assert set(target.parent.iterdir()) == {target}
    assert ("3400.HK", [NAME, "反向ETF"]) in observed
    assert ("3600.HK", [NAME, "杠杆ETF"]) in observed
    capture = build_report_inputs(
        reports, reports / "_evidence", tmp_path / "report-capture",
        day=DAY, cutoff=mark("09:00", DAY), launch=NEW, launched_at=mark("16:00"),
        revision="v01", release="a" * 40, source_release="b" * 40,
        calendar=builtin_applicability(DAY),
    )
    projection = json.loads((capture / "reader-projection.json").read_bytes())
    [hong_kong] = [row for row in projection["long"] if row["name"] == NAME]
    cards = {row["code"]: row for row in hong_kong["direct"]}
    assert cards["3400.HK"]["watch_eligible"] is False
    assert cards["3600.HK"]["watch_eligible"] is False
    published = tmp_path / "published"
    publisher = subprocess.run(
        [
            sys.executable, str(SERVICE / "report_entry/generate.py"),
            "--service-dir", str(SERVICE), "publish-report", str(published),
            str(capture), "--release", "a" * 40, "--source-release", "b" * 40,
        ],
        env=os.environ | {"HOME": str(tmp_path)},
        capture_output=True, text=True, timeout=20,
    )
    assert publisher.returncode == 0, publisher.stderr
    reader = (published / "reports" / f"{DAY}.html").read_text()
    assert "3400.HK" in reader and "3600.HK" in reader




def class_snapshot(name, *, at=None):
    observed = at or mark("17:32")
    return {
        "class_id": name, "data_date": TRADE, "source_version": "v2",
        "version_key": ["class", "v2"], "board_page_timestamp": STAMP,
        "observed_at": observed, "completed_at": observed, "status": "complete",
        "strength": 17, "temperature": "凉", "direction": "short", "path": [name],
        "assets": [], "observations": [], "gaps": [],
    }


def test_concurrent_writes_cli_lock_separation_and_cross_day_isolation(tmp_path):
    reports = tmp_path.resolve() / "storage"
    evidence = reports / "_evidence"
    barrier = Barrier(2, timeout=5)

    def write_class(name):
        barrier.wait()
        return upsert_class(reports, evidence, DAY, class_snapshot(name), pool_files=[])

    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = [pool.submit(write_class, name) for name in ("甲", "乙")]
        for write in writes:
            assert write.result(timeout=10)["changed"]
    document = read_daily_json(reports, evidence, DAY)
    assert set(document["classes"]) == {"甲", "乙"}
    assert document["revision"] == 2

    reports, first = hourly_command(tmp_path / "cli")
    assert submit_boards(first, commodity_parent())["candidates"] == [COMMODITIES]
    evidence = reports / "_evidence"
    lock = evidence / ".daily-json" / f"{DAY}.lock"
    lock.parent.mkdir(mode=0o700, exist_ok=True)
    holder = subprocess.Popen(
        [
            sys.executable, "-u", "-c",
            "import fcntl, os, sys; "
            "f = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600); "
            "fcntl.flock(f, fcntl.LOCK_EX); "
            "print('held'); sys.stdin.read()",
            str(lock),
        ],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert select.select([holder.stdout], [], [], 5)[0]
            assert holder.stdout.readline().strip() == "held"
            waiting = pool.submit(first, "members", membership(
                COMMODITIES, f"{TRADE}T17:32", [future("ZN", "SHFE", 6)],
                page_timestamp=STAMP, class_version="v2", subpool_directory=False,
            ))
            deadline = monotonic() + 5
            seen = Event()
            archive = evidence / DAY / "pool"
            while not list(archive.glob("member_observations-*.json")):
                assert monotonic() < deadline
                seen.wait(0.01)
            other = "2026-12-16"
            _, second = hourly_command(tmp_path / "cli", other, DAY)
            trading = commodity_parent() | {"row_date": DAY}
            second("board", board(f"{DAY}T16:01", mark("16:00", DAY),
                                  [trading | {"version": "v1"}]),
                   hour="16", options=("--builtin-calendars",))
            second("board", board(f"{DAY}T17:31", mark("17:30", DAY), [trading]),
                   options=("--builtin-calendars",))
            assert second("members", membership(
                COMMODITIES, f"{DAY}T17:32",
                [future("RB", "SHFE", 15) | {"data_date": DAY}],
                page_timestamp=mark("17:30", DAY), class_version="v2",
                subpool_directory=False,
            ))["complete"]
            assert not waiting.done()
            assert not (reports / DAY / f"{DAY}.json").exists()
        finally:
            holder.stdin.close()
            holder.wait(timeout=5)
            holder.stdout.close()
        assert waiting.result(timeout=10)["complete"]
    a = read_daily_json(reports, evidence, DAY)
    b = read_daily_json(reports, evidence, other)
    assert a["report_date"] == DAY and b["report_date"] == other
    assert a["classes"][COMMODITIES]["observations"][0]["code"] == "ZN"
    assert b["classes"][COMMODITIES]["observations"][0]["code"] == "RB"



def test_idempotency_same_edition_completion_out_of_order_bounce_and_same_timestamp_withdrawal(  # noqa: E501
    tmp_path, visual,  # noqa: F811
):
    reports = tmp_path.resolve() / "storage"
    evidence = reports / "_evidence"
    name = "甲"
    original = class_snapshot(name)
    first_gap = {"scope": name, "reason": "partial_scan", "detected_at": mark("17:32")}
    partial = original | {
        "status": "interrupted", "completed_at": None, "gaps": [first_gap],
    }

    def put(snapshot, **options):
        return upsert_class(reports, evidence, DAY, snapshot, pool_files=[], **options)

    assert put(partial)["changed"]
    before = read_daily_json(reports, evidence, DAY)
    assert put(partial | {
        "observed_at": mark("17:33"),
        "gaps": [first_gap | {"detected_at": mark("17:33")}],
    }) == {"changed": False, "outcome": "unchanged"}
    assert read_daily_json(reports, evidence, DAY) == before
    completed = original | {"observed_at": mark("17:34"), "completed_at": mark("17:34")}
    assert put(completed)["changed"]
    assert put(completed | {
        "observed_at": mark("17:36"), "completed_at": mark("17:36"),
    }) == {"changed": False, "outcome": "unchanged"}
    assert read_daily_json(reports, evidence, DAY)["classes"][name][
        "completed_at"
    ] == mark("17:34")
    assert put(partial)["outcome"] == "stale_ignored"
    assert put(partial | {
        "board_page_timestamp": mark("17:29"), "observed_at": mark("17:49"),
    })["outcome"] == "stale_ignored"
    withdrawn = partial | {"observed_at": completed["observed_at"]}
    assert put(withdrawn)["outcome"] == "stale_ignored"
    assert put(withdrawn, from_projection=True)["changed"]
    later = completed | {
        "source_version": "v3", "version_key": ["class", "v3"],
        "board_page_timestamp": mark("17:40"), "observed_at": mark("17:41"),
        "completed_at": mark("17:41"),
    }
    assert put(later)["changed"]
    bounce = completed | {
        "board_page_timestamp": mark("17:45"), "observed_at": mark("17:46"),
        "completed_at": mark("17:46"),
    }
    assert put(bounce)["changed"]
    corrected = bounce | {
        "data_date": "2026-12-13", "observed_at": mark("17:47"),
        "completed_at": mark("17:47"),
    }
    assert put(corrected)["changed"]
    assert put(corrected | {
        "board_page_timestamp": mark("17:50"), "observed_at": mark("17:51"),
    })["changed"]
    latest = read_daily_json(reports, evidence, DAY)
    assert latest["revision"] == latest["classes"][name]["class_revision"] == 7
    assert latest["classes"][name]["version_key"] == ["class", "v2"]

    reports, run = hourly_command(tmp_path / "reuse")
    evidence = reports / "_evidence"
    _, state = hk_pool(visual, evidence)
    state["active"].update(launch=NEW, observed_at=mark("17:40"))
    private(evidence / ".hourly-visual.json", state | {"slot": SLOT})
    assert run("reuse", {"page_timestamp": STAMP, "observed_at": mark("17:42")},
               options=("--op", "apply"))["applied"] == [NAME]
    retained = read_daily_json(reports, evidence, DAY)
    run("reuse", {"page_timestamp": STAMP, "observed_at": mark("17:43")},
        options=("--op", "apply"))
    assert read_daily_json(reports, evidence, DAY) == retained


@pytest.mark.parametrize("full_reversal", [False, True])
def test_all_four_statuses_invalidation_multi_path_and_unbound_checkpoint(
    tmp_path, full_reversal,
):
    reports, run = hourly_command(tmp_path / "states")
    evidence = reports / "_evidence"
    target = reports / DAY / f"{DAY}.json"
    flat = group("平类", data_date=TRADE, strength=50, temperature="平", version="v2")
    updating = group(
        "待更新", data_date=None, strength=None, indicator="flashing_yellow",
        version="v2",
    )
    commodity = commodity_parent()
    assert submit_boards(run, commodity, flat, updating)["candidates"] == [COMMODITIES]
    classes = read_daily_json(reports, evidence, DAY)["classes"]
    assert classes["平类"]["status"] == "not_selected"
    assert classes["待更新"]["status"] == "pending_update"
    assert classes["待更新"]["data_date"] is None
    assert classes["待更新"]["strength"] is None
    assert classes["待更新"]["temperature"] is None
    assert classes["待更新"]["direction"] is None
    unproven = future("I", "DCE", 12)
    del unproven["detail_source"]
    partial = run("members", membership(
        COMMODITIES, f"{TRADE}T17:32", [unproven],
        page_timestamp=STAMP, class_version="v2", subpool_directory=False,
        complete=False,
    ))
    assert partial["status"] == "partial"
    interrupted = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert interrupted["status"] == "interrupted"
    assert interrupted["gaps"][0]["reason"] == "missing_date_proof_on_signal"
    assert interrupted["assets"] == interrupted["observations"] == []
    assert interrupted["completed_at"] is None

    assert submit_commodities(run, [future("ZN", "SHFE", 6)], "17:33")["complete"]
    complete = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert complete["status"] == "complete"
    assert complete["observations"][0]["code"] == "ZN"
    before = target.read_bytes()
    run("status", None)
    run("probe", board(f"{TRADE}T17:35", STAMP, [commodity]))
    run("reuse", {"page_timestamp": STAMP, "observed_at": mark("17:36")},
        options=("--op", "plan"))
    run("checkpoint", {"reason": "fixture interruption", "observed_at": mark("17:37")},
        options=("--op", "skip", "--scope-key", "unbound"))
    assert run("members", membership(
        "未绑定", f"{TRADE}T17:39", [],
    ))["status"] in {"unverified", "version_unverified"}
    incomplete_board = run("board", board(
        f"{TRADE}T18:01", mark("17:59"),
        [commodity | {"version": None, "row_date": None}],
        complete=False,
    ), hour="18", options=("--builtin-calendars",))
    assert incomplete_board["status"] == "partial"
    assert target.read_bytes() == before

    reversed_parent = commodity | {"strength": 85, "temperature": "热"}
    changed_rows = (
        [reversed_parent, flat, updating] if full_reversal else [reversed_parent]
    )
    reversal = run("board", board(
        f"{TRADE}T19:01", STAMP, changed_rows, complete=full_reversal,
    ), hour="19", options=("--builtin-calendars",))
    if full_reversal:
        assert COMMODITIES in reversal["candidates"]
    changed = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert changed["status"] in {"pending_update", "interrupted"}
    assert changed["assets"] == changed["observations"] == []
    assert changed["completed_at"] is None
    assert changed["version_key"] == ["class", "v2"]

    reports, run = hourly_command(tmp_path / "paths")
    evidence = reports / "_evidence"
    option, series = "股指期权", "深证100ETF认沽"
    hk = group(NAME, market="HK", strength=13, temperature="凉",
               data_date=TRADE, version="v2")
    equity_options = group(option, market="CN", data_date=TRADE,
                           temperature="热", version="v2")
    btc = group(CRYPTO_CLASS, market="加密币", strength=0, temperature="平",
                data_date=TRADE, version="v2", signals=["龙头已死"])
    assert set(submit_boards(run, hk, equity_options, btc)["candidates"]) == {
        NAME, option, CRYPTO_CLASS,
    }
    inverse = "香港反向做空ETF"
    wrapper = subpool_row(inverse, 100, "热", kind="etf_group", inverse_proxy=True)
    run("members", membership(
        NAME, f"{TRADE}T17:32", [wrapper], page_timestamp=STAMP, class_version="v2",
    ))
    hit = member("7376.HK", market="HK", data_date=TRADE, signals=["温转热"],
                 detail_source="frames/7376-detail.png") | {"code": "7376.HK"}
    assert run("members", membership(
        NAME, f"{TRADE}T17:33", [hit], page_timestamp=STAMP, class_version="v2",
        page="subpool_components", subpool=inverse,
        subpool_identity=["HK", "etf_group", inverse],
    ))["complete"]
    assets = read_daily_json(reports, evidence, DAY)["classes"][NAME]["assets"]
    assert [(row["code"], row["path"]) for row in assets] == [
        ("7376.HK", [NAME, inverse]),
    ]

    option_wrapper = member(
        "sz100-put", name=series, market="CN", data_date=TRADE,
        instrument_type="option_series", signals=["温转热"],
    )
    run("members", membership(
        option, f"{TRADE}T17:34", [option_wrapper], page_timestamp=STAMP,
        class_version="v2",
    ))
    expiry = "2027年03月"
    contract = member(
        "90007852", market="CN", data_date=TRADE, instrument_type="option",
        signals=["温转热"], expiry_group=expiry,
    )
    assert run("members", membership(
        option, f"{TRADE}T17:35", [contract], page_timestamp=STAMP,
        class_version="v2", page="series_components", series=series,
        series_identity=["CN", "option_series", "sz100-put"],
        expiry_groups=[{"name": expiry, "count": 1}],
    ))["complete"]
    observations = read_daily_json(reports, evidence, DAY)["classes"][option][
        "observations"
    ]
    assert [(row["instrument_id"], row["path"]) for row in observations] == [
        ("90007852", [option, series]),
    ]

    pair = "CC.BTC/USDT" if full_reversal else "CRYPTO.BTC/USDT"
    direct = member(
        pair, name="Fan Token", market="加密币", instrument_type="crypto spot",
        data_date=TRADE,
        temperature="寒", strength=15, signals=["凉转寒"],
        detail_source="frames/BTC-detail.png",
    ) | {"code": pair, "currency": "USDT"}
    assert run("members", membership(
        CRYPTO_CLASS, f"{TRADE}T17:36", [direct], page_timestamp=STAMP,
        class_version="v2",
        subpool_directory=False, directory_group="加密币",
        breadcrumb="金融资产 > 加密币",
    ))["complete"]
    assets = read_daily_json(reports, evidence, DAY)["classes"][CRYPTO_CLASS]["assets"]
    [crypto] = assets
    assert crypto["path"] == ["金融资产", "加密币", CRYPTO_CLASS]
    assert crypto["code"] == crypto["instrument_id"] == pair
    assert crypto["name"] == "Fan Token"
    withdrawal = board(f"{TRADE}T18:01", mark("17:59"), [hk, equity_options, btc])
    withdrawal["applicability"]["targets"]["HK"] = None
    withdrawal["applicability"]["target_evidence"]["HK"] = {"state": "unknown"}
    run("board", withdrawal, hour="18", options=("--builtin-calendars",))
    invalidated = read_daily_json(reports, evidence, DAY)["classes"][NAME]
    assert invalidated["status"] == "pending_update"
    assert invalidated["gaps"][0]["reason"] == "calendar_withdrawn"
    assert invalidated["assets"] == invalidated["observations"] == []
    target = reports / DAY / f"{DAY}.json"
    before = target.read_bytes()
    blocked = run("members", {
        "observed_at": mark("18:02"), "blocker": "login_security",
        "source": "fixture/login",
    }, hour="18")
    assert blocked["status"] == "login_security"
    assert target.read_bytes() == before

    reports, run = hourly_command(tmp_path / "zero")
    evidence = reports / "_evidence"
    submit_boards(run, hk)
    directory = [
        subpool_row(name, 10, "凉", kind="etf_group") for name in COUNTS
    ]
    run("members", membership(
        NAME, f"{TRADE}T17:32", directory, page_timestamp=STAMP, class_version="v2",
    ))
    for minute, (subpool, count) in enumerate(COUNTS.items(), start=33):
        run("members", membership(
            NAME, f"{TRADE}T17:{minute}", [
                member(f"{minute}{i:02}.HK", market="HK", data_date=None, strength=50)
                for i in range(count)
            ], page_timestamp=STAMP, class_version="v2", page="subpool_components",
            subpool=subpool, subpool_identity=["HK", "etf_group", subpool],
        ))
    zero = read_daily_json(reports, evidence, DAY)["classes"][NAME]
    assert zero["status"] == "complete"
    assert zero["assets"] == zero["observations"] == zero["gaps"] == []


def test_commodity_futures_1214_raw_codes_exclude_oi_and_signal_missing_detail_blocks(
    tmp_path,
):
    hits = [
        future("I", "DCE", 12), future("RB", "SHFE", 15), future("ZN", "SHFE", 6),
        future("OI", "CZCE", 39),
    ]
    quiet = [
        future(f"Q{i:02}", "DCE" if i < 56 else "SHFE", 47) | {"signals": []}
        for i in range(73)
    ]
    for row in quiet:
        del row["detail_source"]
    for missing_detail in (False, True):
        home = tmp_path / str(missing_detail)
        reports, run = hourly_command(home)
        evidence = reports / "_evidence"
        parent = commodity_parent() | {"version": mark("17:40")}
        submit_boards(run, parent)
        rows = [row.copy() for row in hits] + quiet
        if missing_detail:
            del rows[0]["detail_source"]
        assert len(rows) == 77
        result = run("members", membership(
            COMMODITIES, f"{TRADE}T17:41", rows, page_timestamp=STAMP,
            class_version=mark("17:40"), subpool_directory=False,
        ))
        assert result["complete"]
        item = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
        assert item["assets"] == []
        assert (item["strength"], item["temperature"], item["direction"]) == (
            17, "凉", "short",
        )
        assert item["data_date"] == TRADE
        assert item["source_version"] == mark("17:40")
        if missing_detail:
            assert item["status"] == "interrupted"
            assert item["observations"] == []
            assert item["completed_at"] is None
            assert [(gap["scope"], gap["reason"]) for gap in item["gaps"]] == [
                (f"{COMMODITIES}/I", "missing_date_proof_on_signal"),
            ]
            correction = membership(
                COMMODITIES, f"{TRADE}T17:42", hits + quiet, page_timestamp=STAMP,
                class_version=mark("17:40"), subpool_directory=False,
            )
            assert run("members", correction)["status"] == "unverified"
            after = read_daily_json(reports, evidence, DAY)
            assert after["classes"][COMMODITIES] == item
            continue
        assert item["status"] == "complete" and item["gaps"] == []
        assert [
            (row["code"], row["instrument_id"], row["market"], row["strength"])
            for row in item["observations"]
        ] == [("ZN", "ZN", "SHFE", 6), ("I", "I", "DCE", 12),
              ("RB", "RB", "SHFE", 15)]
        for row in item["observations"]:
            assert row["path"] == [COMMODITIES]
            assert row["signals"] == ["凉转寒"]
            assert row["instrument_type"] == "future"
            assert (row["direction"], row["action"]) == ("short", "observe_short")


def collection_cli(home, action, day=DAY, *, runner=None):
    return (runner or subprocess.run)(
        [sys.executable, str(SKILL / "collection.py"), action, "--day", day],
        capture_output=True, text=True, timeout=10,
        env=os.environ | {"HOME": str(home.resolve())},
    )


def assert_capture_readers_need_verification(home, *, runner=None):
    for action in (
        "read-daily-json", "read-capture-watermark", "read-committed-capture",
    ):
        result = collection_cli(home, action, runner=runner)
        assert result.returncode == 1, result.stderr
        assert json.loads(result.stdout) == {
            "status": "needs_verification", "report_date": DAY,
        }


def test_capture_readers_all_reject_corrupt_binding(tmp_path):
    reports, _ = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    upsert_class(reports, evidence, DAY, class_snapshot("甲"), pool_files=[])
    binding, = (evidence / ".daily-json/bindings" / DAY).glob("*.json")
    binding.write_bytes(binding.read_bytes() + b" ")
    assert_capture_readers_need_verification(tmp_path)


def test_missing_parent_market_remains_read_only_on_all_three_surfaces(
    host,  # noqa: F811
):
    host.tick(f"{TRADE}T17:00:00")
    parent = group("缺市场", data_date=TRADE, temperature="热", version="v1")
    del parent["market"]
    host.skill("board", board(f"{TRADE}T17:01", mark("17:00"), [parent]))
    stock = member(
        "600000.SH", market="CN", instrument_type="stock",
        data_date=TRADE, signals=["温转热"], strength=92,
    ) | {"code": "600000.SH"}
    live = host.skill("members", membership(
        parent["name"], f"{TRADE}T17:02", [stock], class_version="v1",
    ))
    result = host.run_offline(visual_export_command(
        host, mark("17:03"), day=DAY, launched_at=mark("16:00"),
    ), capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)["classes"][parent["name"]]
    for reading in (live, exported):
        [hit] = reading["drilldown_candidates"]
        assert hit["instrument_id"] == stock["instrument_id"]
        assert hit["execution_mode"] == hit["channel"] == "read_only"
    reports = host.root / "reports"
    document = read_daily_json(reports, reports / "_evidence", DAY)
    snapshot = document["classes"][parent["name"]]
    assert snapshot["assets"] == []
    [observation] = snapshot["observations"]
    assert observation["code"] == stock["code"]
    assert observation["channel"] == "read_only"


@pytest.mark.parametrize("withdrawal", ["market", "calendar"])
def test_same_page_board_resyncs_completed_class_assets(tmp_path, withdrawal):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    name, code = "沪股", "600000.SH"
    parent = group(name, market="CN", data_date=TRADE, temperature="热", version="v1")

    def observe(hour, row, *, calendar=True):
        payload = board(f"{TRADE}T{hour}:31", STAMP, [row])
        payload["applicability"] = {"builtin": True}
        if not calendar:
            payload["applicability"]["targets"] = {"CN": None}
            payload["applicability"]["target_evidence"] = {"CN": {"state": "unknown"}}
        return run("board", payload, hour=hour)

    def committed():
        document = read_daily_json(reports, evidence, DAY)
        watermark = daily_class_store.read_capture_watermark(reports, evidence, DAY)
        return document["classes"][name], watermark

    assert observe("17", parent)["candidates"] == [name]
    stock = member(
        code, market="CN", instrument_type="stock", data_date=TRADE,
        signals=["温转热"], strength=92,
    ) | {"code": code}
    assert run("members", membership(
        name, f"{TRADE}T17:32", [stock], page_timestamp=STAMP, class_version="v1",
    ))["raw_complete"]
    first, before = committed()
    assert [asset["code"] for asset in first["assets"]] == [code]
    reread = parent.copy()
    if withdrawal == "market":
        del reread["market"]
    result = observe("18", reread, calendar=withdrawal == "market")
    assert result["status"] == "baseline" and result["candidates"] == []
    revoked, after = committed()
    assert revoked["assets"] == []
    assert after["watermark_seq"] > before["watermark_seq"]
    result = observe("19", parent)
    assert result["status"] == "baseline" and result["candidates"] == []
    restored, last = committed()
    assert restored["board_page_timestamp"] == revoked["board_page_timestamp"]
    assert restored["board_page_timestamp"] == first["board_page_timestamp"]
    assert [asset["code"] for asset in restored["assets"]] == [code]
    assert last["watermark_seq"] > after["watermark_seq"]
    assert last["completed_classes"] == [name]


def test_offline_unmapped_hit_requires_detail_and_keeps_raw_count(tmp_path):
    reports, run = hourly_command(tmp_path)
    parent = commodity_parent()
    payload = board(f"{TRADE}T17:31", STAMP, [parent])
    del payload["applicability"]
    assert run("board", payload)["candidates"] == [COMMODITIES]
    row = future("I", "DCE", 12)
    del row["detail_source"]
    live = submit_commodities(run, [row])
    assert live["complete"] and live["raw_complete"]
    assert live["drilldown_candidates"] == []
    [missing] = live["missing_date_proof_members"]
    assert missing["instrument_id"] == "I"
    evidence = reports / "_evidence"
    snapshot = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert snapshot["status"] == "interrupted"
    assert snapshot["assets"] == snapshot["observations"] == []
    assert [gap["reason"] for gap in snapshot["gaps"]] == [
        "missing_date_proof_on_signal",
    ]


def test_repeat_board_without_calendars_keeps_raw_completion(tmp_path):
    reports, run = hourly_command(tmp_path)
    parent = commodity_parent()

    def observe(hour):
        payload = board(f"{TRADE}T{hour}:31", mark(f"{hour}:30"), [parent])
        del payload["applicability"]
        return run("board", payload, hour=hour)

    assert observe("17")["candidates"] == [COMMODITIES]
    assert submit_commodities(run, [future("I", "DCE", 12)])["raw_complete"]
    evidence = reports / "_evidence"
    before = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert before["status"] == "complete"
    repeat = observe("18")
    assert repeat["candidates"] == []
    assert [row["reason"] for row in repeat["class_decisions"]] == ["already_completed"]
    assert read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES] == before


def test_completed_class_keeps_daily_snapshot_until_data_date_advances(tmp_path):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    old_date = "2026-12-11"
    parent = group(COMMODITIES, market=None, data_date=old_date, strength=20,
                   temperature="凉")

    def observe(hour, row):
        payload = board(f"{TRADE}T{hour}:31", mark(f"{hour}:30"), [row])
        del payload["applicability"]
        return run("board", payload, hour=hour)

    assert observe("17", parent)["candidates"] == [COMMODITIES]
    assert run("members", membership(
        COMMODITIES, f"{TRADE}T17:32",
        [future("I", "DCE", 12) | {"data_date": old_date}],
        page_timestamp=STAMP, subpool_directory=False,
    ))["raw_complete"]
    before = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert before["status"] == "complete"
    assert daily_class_store.read_capture_watermark(reports, evidence, DAY)[
        "completed_classes"
    ] == [COMMODITIES]

    for hour, row, reason in (
        ("18", parent | {"indicator": "flashing_yellow"}, "updating"),
        ("19", parent, "already_completed"),
    ):
        result = observe(hour, row)
        assert result["candidates"] == []
        assert [item["reason"] for item in result["class_decisions"]] == [reason]
        assert read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES] == before
        assert daily_class_store.read_capture_watermark(reports, evidence, DAY)[
            "completed_classes"
        ] == [COMMODITIES]

    assert observe("20", parent | {"row_date": TRADE, "strength": 17})[
        "candidates"
    ] == [COMMODITIES]


def test_verified_flashing_row_on_partial_board_still_revokes_completion(tmp_path):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    parent = commodity_parent()
    initial = board(f"{TRADE}T17:31", STAMP, [parent])
    del initial["applicability"]
    assert run("board", initial)["candidates"] == [COMMODITIES]
    assert submit_commodities(run, [future("I", "DCE", 12)])["raw_complete"]
    assert daily_class_store.read_capture_watermark(reports, evidence, DAY)[
        "completed_classes"
    ] == [COMMODITIES]

    flashing = board(f"{TRADE}T18:01", mark("18:00"), [
        parent | {"indicator": "flashing_yellow"},
    ], complete=False)
    del flashing["applicability"]
    result = run("board", flashing, hour="18")
    assert result["status"] == "partial"
    assert [item["reason"] for item in result["class_decisions"]] == ["updating"]
    saved = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert saved["status"] == "pending_update"
    assert saved["gaps"][0]["reason"] == "updating"
    assert saved["assets"] == []
    assert daily_class_store.read_capture_watermark(reports, evidence, DAY)[
        "completed_classes"
    ] == []


@pytest.mark.parametrize("missing_market", [False, True], ids=["market", "no-market"])
def test_completed_btc_flashing_preserves_completion(tmp_path, missing_market):
    from test_crypto_page_tree import btc_parent, reading

    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    parent = btc_parent(row_date=TRADE)
    if missing_market:
        # A BTC row without a market uses the ordinary member scan.
        del parent["market"]
    initial = board(f"{TRADE}T17:31", STAMP, [parent])
    del initial["applicability"]
    assert run("board", initial)["candidates"] == ["BTC"]
    if missing_market:
        members = membership(
            "BTC", f"{TRADE}T17:32", [], page_timestamp=STAMP,
            class_version=parent["version"], subpool_directory=False,
        )
    else:
        members = reading(
            "BTC", [], observed_at=mark("17:32"), page_timestamp=STAMP,
            class_version=parent["version"],
        )
    result = run("members", members)
    assert result["complete"], result
    assert daily_class_store.read_capture_watermark(reports, evidence, DAY)[
        "completed_classes"
    ] == ["BTC"]

    flashing = board(f"{TRADE}T18:01", mark("18:00"), [
        parent | {"indicator": "flashing_yellow"},
    ])
    del flashing["applicability"]
    result = run("board", flashing, hour="18")
    assert [item["reason"] for item in result["class_decisions"]] == ["updating"]
    saved = read_daily_json(reports, evidence, DAY)["classes"]["BTC"]
    assert saved["status"] == "complete" and saved["gaps"] == []
    assert daily_class_store.read_capture_watermark(reports, evidence, DAY)[
        "completed_classes"
    ] == ["BTC"]


@pytest.mark.parametrize("pure_held", [False, True], ids=["missing", "zero"])
def test_first_document_ahead_blocks_readers_and_held(tmp_path, monkeypatch, pure_held):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    row = {
        "market": "CN", "instrument_type": "ETF", "instrument_id": "510300.SH",
        "code": "510300.SH", "platform_id": "510300.SH", "data_date": TRADE,
        "updated_at": mark("17:01"), "observed_at": mark("17:03"),
        "signals": [], "temperature": "温", "source": "fixture/held",
        "frame_sha256": sha256(b"fixture/held").hexdigest(),
    }
    if pure_held:
        run("held", {"observed_at": row["observed_at"], "observations": [row]})
    target = reports / DAY / f"{DAY}.json"
    def interrupt_watermark(*args, **kwargs):
        raise OSError("document replaced before watermark")

    with monkeypatch.context() as crash:
        crash.setattr(daily_class_store, "_write_watermark", interrupt_watermark)
        with pytest.raises(OSError, match="document replaced"):
            upsert_class(reports, evidence, DAY, class_snapshot("甲"), pool_files=[])
    assert target.exists()
    assert_capture_readers_need_verification(tmp_path)
    prior = committed_class_artifacts(reports)
    with pytest.raises(AssertionError, match="watermark differ"):
        updated = row | {"updated_at": mark("17:06"), "observed_at": mark("17:07")}
        run("held", {"observed_at": updated["observed_at"], "observations": [updated]})
    assert committed_class_artifacts(reports) == prior


@pytest.mark.parametrize("reason", ["board_withdrawn", "pending_rescan"])
@pytest.mark.parametrize(
    ("prior_schema", "interrupted"), [("v2", True), ("v1", True), ("v1", False)],
    ids=["v2-retry", "v1-retry", "v1-first-invalidation"],
)
def test_board_invalidation_retries_from_sealed_baseline(
    host,  # noqa: F811
    monkeypatch, reason, prior_schema, interrupted,
):
    a, b = [
        group(name, market="CN", data_date=TRADE, version="v1", temperature="热")
        for name in ("甲", "乙")
    ]
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    target = reports / DAY / f"{DAY}.json"
    metadata = evidence / ".daily-json" / f"{DAY}.commit-meta.json"
    initial = board(f"{TRADE}T17:01", mark("17:00"), [a, b])
    if prior_schema == "v1":
        pool = evidence / DAY / "pool"

        def legacy_ref(kind, record):
            path = write_pool_record(pool, DAY, kind, record)
            return {"kind": kind, "file": path.name,
                    "sha256": sha256(path.read_bytes()).hexdigest()}

        board_ref = legacy_ref("board_observations", initial | {"complete": True})
        for name in ("甲", "乙"):
            scan_ref = legacy_ref("member_observations", membership(
                name, f"{TRADE}T17:02", [], version=["class", "v1"], row_date=TRADE,
                page_timestamp=mark("17:00"), market="CN",
            ) | {"complete": True, "direction": "long"})
            upsert_class(reports, evidence, DAY, class_snapshot(name) | {
                "version_key": ["class", "v1"], "source_version": "v1",
                "board_page_timestamp": mark("17:00"), "observed_at": mark("17:02"),
                "completed_at": mark("17:02"), "direction": "long",
            }, pool_files=[board_ref, scan_ref])
        watermark = json.loads(metadata.read_bytes())
        private(metadata, {key: watermark[key] for key in ("revision", "binding_ids")})
        for directory in (evidence, evidence / DAY):
            directory.chmod(0o700)
    else:
        host.tick(f"{TRADE}T17:00:00")
        host.skill("board", initial)
        for name in ("甲", "乙"):
            assert host.skill("members", membership(
                name, f"{TRADE}T17:02", [], class_version="v1",
            ))["complete"]
    original = read_daily_json(reports, evidence, DAY)
    before = metadata.read_bytes()
    host.tick(f"{TRADE}T18:00:00")
    rows = [b] if reason == "board_withdrawn" else [a | {"version": "v2"}, b]
    received = board(f"{TRADE}T18:01", mark("18:00"), rows)
    observed = mark("18:01")
    command = capture_command(host.actions.events[-1][1])
    payload = register_fixture_frames(
        host.home, command, received, observed, host.run_offline,
    )
    args = [*command, "board", private(host.home / "withdrawal.json", payload)]
    if interrupted:
        with monkeypatch.context() as crash:
            crash.setenv("TREND720_CRASH_AFTER_REPLACE", target.name)
            crashed = run_hourly_fixture(host.home, args, observed, host.run_offline)
            assert crashed.returncode == 87, crashed.stderr
        assert metadata.read_bytes() == before
        assert_capture_readers_need_verification(host.home, runner=host.run_offline)
    result = run_hourly_fixture(host.home, args, observed, host.run_offline)
    assert result.returncode == 0, result.stderr
    watermark = daily_class_store.read_capture_watermark(reports, evidence, DAY)
    assert watermark["completed_classes"] == ["乙"]
    invalidated = watermark["invalidated_classes"]["甲"]
    assert invalidated["invalidation_reason"] == reason
    assert invalidated["last_completed_revision"] == original["classes"]["甲"][
        "class_revision"
    ]


def test_hk_etf_stuck_and_external_render_icloud_broker_failures_do_not_block_completed_class(  # noqa: E501
    tmp_path, monkeypatch,
):
    guard = tmp_path / "guard"
    guard.mkdir()
    calls = tmp_path / "external-calls"
    (guard / "sitecustomize.py").write_text(
        "import pathlib, sys\n"
        "def guard(event, args):\n"
        "    requested = str(args[0]) if args else ''\n"
        "    if event in {'socket.connect', 'subprocess.Popen'} or (event == 'open'\n"
        "        and any(name in requested for name in "
        "('iCloud', 'CloudDocs', 'render_report.py'))):\n"
        f"        pathlib.Path({str(calls)!r}).write_text(event)\n"
        "        raise OSError('Fixture external service unavailable')\n"
        "sys.addaudithook(guard)\n",
        encoding="utf-8",
    )
    paths = [str(guard), str(SERVICE / "src"), os.environ.get("PYTHONPATH")]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, paths)))
    monkeypatch.setenv("TREND_V3_HOURLY_COLD_START", "1")
    reports, run = hourly_command(tmp_path / "home")
    hk = group(NAME, market="HK", data_date=TRADE, strength=13,
               temperature="凉", version="v2")
    submit_boards(run, commodity_parent(), hk)
    retry = {"step_key": "scroll", "reason": "fixture timeout"}
    for minute in (32, 33):
        checkpoint = run(
            "checkpoint", retry | {"observed_at": mark(f"17:{minute}")},
            options=("--op", "record", "--scope-key", NAME),
        )
    assert checkpoint["retry_cap_reached"]
    assert submit_commodities(run, [
        future("I", "DCE", 12), future("RB", "SHFE", 15), future("ZN", "SHFE", 6),
    ], "17:34")["complete"]
    result = collection_cli(tmp_path / "home", "read-daily-json")
    assert result.returncode == 0, result.stderr
    item = json.loads(result.stdout)["classes"]
    assert item[NAME]["status"] == "interrupted"
    assert item[NAME]["gaps"][0]["reason"] == "retry_cap"
    assert item[NAME]["assets"] == item[NAME]["observations"] == []
    assert item[NAME]["completed_at"] is None
    assert item[COMMODITIES]["status"] == "complete"
    assert [row["code"] for row in item[COMMODITIES]["observations"]] == [
        "ZN", "I", "RB",
    ]
    assert not calls.exists()
    evidence = reports / "_evidence"
    assert (evidence / DAY / "checkpoints").is_dir()



def test_redaction_separates_raw_evidence_and_preserves_single_commit_binding_chain(
    tmp_path,
):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    trade = commodity_parent()
    unrelated = group(
        "另一个大类", data_date=TRADE, strength=50, temperature="平", version="v2",
    )
    submit_boards(run, trade, unrelated)
    first = future("ZN", "SHFE", 6) | {
        "detail_source": "frames/7500-detail.png", "name": "锌",
    }
    assert submit_commodities(run, [first])["complete"]
    document = read_daily_json(reports, evidence, DAY)
    old = document["classes"][COMMODITIES]
    path = reports / DAY / f"{DAY}.json"
    assert all(word not in path.read_text() for word in (
        "frames/", "capture-frames/", "detail_source", "fixture/",
        "board_observations-",
    ))
    assert old["observations"][0]["name"] == "锌"
    pool = evidence / DAY / "pool"
    [first_record] = pool.glob("member_observations-*.json")
    raw = json.loads(first_record.read_bytes())["record"]
    original = raw["members"][0]["detail_source"]
    assert original.startswith("capture-frames/")
    assert (pool.parent / original).read_bytes() == b"frames/7500-detail.png"
    assert (pool.parent / raw["source"]).read_bytes().startswith(b"fixture/")
    assert set(pool.parent.iterdir()) == {
        pool, pool.parent / "capture-frames", pool.parent / "inbox",
    }
    dates = evidence / ".daily-json/bindings" / DAY
    binding_id = old["evidence_binding"]["binding_id"]
    before = path.read_bytes()
    binding_files = set(dates.iterdir())
    candidate = old["observations"][0]
    forbidden = [
        candidate | {"name": "/Users/example/credentials.json"},
        *(candidate | {"name": f"{key}=demo12345"}
          for key in ("token", "api_token", "my_secret", "auth_token")),
        *(candidate | {"instrument_id": identity, "market": "CRYPTO",
                       "code": "BTC/USDT"}
          for identity in (".ssh/id_rsa", "../BTC/USDT", "foo.bar/baz")),
        candidate | {"signals": ["session_token=demo12345"]},
        candidate | {"code": "Bearer fixture-sensitive-token"},
        candidate | {"path": ["商品期货", "frames/7500-detail.png"]},
        candidate | {"signals": ["api_key=fixture-sensitive-token"]},
        candidate | {"token": "fixture-sensitive-token"},
    ]
    for row in forbidden:
        with pytest.raises(ValueError):
            upsert_class(
                reports, evidence, DAY, class_snapshot(COMMODITIES) | {
                    "observations": [row],
                }, pool_files=[],
            )
        assert set(dates.iterdir()) == binding_files
        assert path.read_bytes() == before
    with pytest.raises(ValueError):
        upsert_class(reports, evidence, DAY, class_snapshot(COMMODITIES) | {
            "status": "interrupted", "completed_at": None, "gaps": [
                {"scope": COMMODITIES, "reason": "uncaught external error",
                 "detected_at": mark("17:32")},
            ],
        }, pool_files=[])
    assert set(dates.iterdir()) == binding_files
    assert path.read_bytes() == before

    trade = trade | {"version": "v3"}
    run("board", board(f"{TRADE}T18:01", mark("17:59"), [trade, unrelated]),
        hour="18", options=("--builtin-calendars",))
    assert run("members", membership(
        COMMODITIES, f"{TRADE}T18:02", [future("RB", "SHFE", 15)],
        page_timestamp=mark("17:59"), class_version="v3", subpool_directory=False,
    ), hour="18")["complete"]
    newest = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    ids = [newest["evidence_binding"]["binding_id"]]
    history = []
    while ids[-1] is not None:
        record_bytes = (dates / f"{ids[-1]}.json").read_bytes()
        assert sha256(record_bytes).hexdigest() == ids[-1]
        record = json.loads(record_bytes)
        history.append(record)
        for ref in record["pool_files"]:
            digest = sha256((pool / ref["file"]).read_bytes()).hexdigest()
            assert digest == ref["sha256"]
        ids.append(record["previous_binding_id"])
    assert binding_id in ids
    assert history[-1]["class_revision"] == 1
    assert first_record.name in {ref["file"] for ref in history[-1]["pool_files"]}
    latest_members = [
        ref["file"] for ref in history[0]["pool_files"]
        if ref["kind"] == "member_observations"
    ]
    assert len(latest_members) == 1
    assert "RB" == json.loads((pool / latest_members[0]).read_bytes())[
        "record"
    ]["members"][0]["instrument_id"]
    held = first_record.with_name(".tmp-held-historical")
    first_record.rename(held)
    path.write_bytes(b"{")
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    assert path.read_bytes() == b"{"
    held.rename(first_record)
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode == 0


def test_interrupted_first_and_update_writes_post_replace_crash_and_retry(
    tmp_path, monkeypatch,
):
    reports = tmp_path.resolve() / "reports"
    evidence = reports / "_evidence"
    target = reports / DAY / f"{DAY}.json"
    watermark = evidence / ".daily-json" / f"{DAY}.commit-meta.json"
    replace = os.replace
    fsync = os.fsync

    def put(name):
        return upsert_class(reports, evidence, DAY, class_snapshot(name), pool_files=[])

    def break_before(failure_path):
        def interrupted(source, destination):
            if failure_path(destination):
                raise OSError("pre-replace failure")
            replace(source, destination)
        return interrupted

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", break_before(lambda path: path == target))
        with pytest.raises(OSError, match="pre-replace failure"):
            put("甲")
    assert not watermark.exists()
    assert not target.exists()
    missing = read_in_new_process_status(reports, evidence)
    assert missing == {"status": "missing", "report_date": DAY}

    assert put("甲")["changed"]
    first = target.read_bytes()
    for failure in (
        lambda path: path.parent.parent.name == "bindings",
        lambda path: path == target,
    ):
        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", break_before(failure))
            with pytest.raises(OSError, match="pre-replace failure"):
                put("乙")
        assert target.read_bytes() == first
        assert set(read_in_new_process(target)["classes"]) == {"甲"}

    published = False

    def record_replace(source, destination):
        nonlocal published
        replace(source, destination)
        if destination == target:
            published = True

    def interrupt_directory_sync(fd):
        if published:
            raise OSError("post-replace failure")
        fsync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", record_replace)
        patch.setattr(os, "fsync", interrupt_directory_sync)
        with pytest.raises(OSError, match="post-replace failure"):
            put("乙")
    after = read_in_new_process(target)
    assert set(after["classes"]) == {"甲", "乙"} and after["revision"] == 2
    different = class_snapshot("乙") | {"board_page_timestamp": mark("17:01")}
    with pytest.raises(daily_class_store.DailyJsonCorruptError):
        upsert_class(reports, evidence, DAY, different, pool_files=[])
    assert read_in_new_process(target) == after
    assert put("乙") == {"changed": False, "outcome": "unchanged"}
    assert read_in_new_process(target) == after
    assert json.loads(watermark.read_bytes())["revision"] == 2

    published = False
    open_file = os.open

    def interrupt_readback(path, *args, **kwargs):
        if published and path == target.name:
            raise OSError("readback failure")
        return open_file(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", record_replace)
        patch.setattr(os, "open", interrupt_readback)
        with pytest.raises(daily_class_store.DailyJsonCorruptError):
            put("丙")
    newest = read_in_new_process(target)
    assert set(newest["classes"]) == {"甲", "乙", "丙"} and newest["revision"] == 3
    assert put("丙") == {"changed": False, "outcome": "unchanged"}
    assert read_in_new_process(target) == newest
    assert set(target.parent.iterdir()) == {target}


def read_in_new_process_status(reports, evidence):
    proc = subprocess.run(
        [
            sys.executable, "-c",
            "import json, pathlib, sys; "
            "from trend_v3.daily_class_store import inspect_daily_json; "
            "print(json.dumps(inspect_daily_json(*map(pathlib.Path, sys.argv[1:3]), "
            "sys.argv[3])))",
            str(reports), str(evidence), DAY,
        ],
        capture_output=True, text=True, timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)



@pytest.mark.parametrize("defect", [
    "truncated", "duplicate", "nan", "infinity", "schema", "day", "symlink", "deleted",
])
def test_corrupt_and_post_commit_missing_json_fail_fast_and_controlled_pool_rebuild(
    tmp_path, defect,
):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    target = reports / DAY / f"{DAY}.json"
    submit_boards(run, commodity_parent())
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    document = read_daily_json(reports, evidence, DAY)
    original = target.read_bytes()
    if defect == "symlink":
        link_target = tmp_path / "do-not-touch"
        link_target.write_bytes(original)
        target.unlink()
        target.symlink_to(link_target)
    elif defect == "deleted":
        target.unlink()
    else:
        bad = {
            "truncated": b"{",
            "duplicate": b'{"revision": 77, ' + original[1:],
            "nan": original.replace(b'"strength": 17.0', b'"strength": NaN'),
            "infinity": original.replace(b'"strength": 17.0', b'"strength": Infinity'),
            "schema": json.dumps(dict(
                (key, value) for key, value in document.items() if key != "classes"
            )).encode(),
            "day": original.replace(b'"report_date": "2026-12-15"',
                                    b'"report_date": "2026-12-16"'),
        }[defect]
        assert bad != original
        target.write_bytes(bad)

    result = collection_cli(tmp_path, "read-daily-json")
    assert result.returncode != 0
    assert json.loads(result.stdout) == {
        "status": "needs_verification", "report_date": DAY,
    }
    with pytest.raises(daily_class_store.DailyJsonCorruptError):
        read_daily_json(reports, evidence, DAY)
    with pytest.raises(daily_class_store.DailyJsonCorruptError):
        upsert_class(reports, evidence, DAY, class_snapshot("新类"), pool_files=[])
    if defect == "deleted":
        assert not target.exists()
    elif defect == "symlink":
        assert target.is_symlink() and link_target.read_bytes() == original
    else:
        assert target.read_bytes() == bad

    pool = evidence / DAY / "pool"
    failed = pool.with_name("test-held-pool")
    pool.rename(failed)
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    failed.rename(pool)
    corrupt_pool = pool / "corrupt.json"
    corrupt_pool.write_text("{", encoding="utf-8")
    corrupt_pool.chmod(0o600)
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    corrupt_pool.unlink()
    [member_file] = pool.glob("member_observations-*.json")
    held_member = member_file.with_name(".tmp-test-held-member")
    member_file.rename(held_member)
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    held_member.rename(member_file)
    assert collection_cli(tmp_path, "read-daily-json").returncode != 0

    rebuilt = collection_cli(tmp_path, "rebuild-daily-json")
    assert rebuilt.returncode == 0, rebuilt.stderr
    repaired = json.loads(rebuilt.stdout)
    assert repaired == read_daily_json(reports, evidence, DAY)
    assert repaired["revision"] == document["revision"] + 1
    assert repaired["classes"][COMMODITIES]["status"] == "complete"
    assert repaired["classes"][COMMODITIES]["observations"][0]["code"] == "ZN"
    assert set(pool.parent.iterdir()) == {
        pool, pool.parent / "capture-frames", pool.parent / "inbox",
    }
    isolated = list((evidence / ".daily-json").glob(f"{DAY}.corrupt-*.json"))
    if defect == "deleted":
        assert isolated == []
    else:
        [saved] = isolated
        if defect == "symlink":
            assert saved.is_symlink() and link_target.read_bytes() == original
        else:
            assert saved.read_bytes() == bad


@pytest.mark.parametrize(
    "parent_lagging", [False, True], ids=["hk-date", "parent-date"],
)
def test_members_receipt_waits_for_class_date_proof(tmp_path, parent_lagging):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    name, prior_date = "测试组合", "2026-12-11"
    parent = group(name, market=None, data_date=prior_date if parent_lagging else TRADE,
                   strength=86, temperature="温", version="v2")
    reading = board(f"{TRADE}T17:31", STAMP, [parent])
    del reading["applicability"]
    calendars = ("--builtin-calendars",)
    assert run("board", reading, options=calendars if parent_lagging else ())[
        "candidates"
    ] == [name]
    row = member("09999.HK", market="HK", instrument_type="stock",
                 data_date=prior_date, strength=91, signals=["温转热"],
                 detail_source="frames/hk-detail.png") | {"code": "09999.HK"}

    def submit(clock, version, page_timestamp, instrument):
        return run("members", membership(
            name, f"{TRADE}T{clock}", [instrument], class_version=version,
            page_timestamp=page_timestamp, subpool_directory=False,
        ), hour=clock.split(":")[0])

    reply = submit("17:32", "v2", STAMP, row)
    snapshot = read_daily_json(reports, evidence, DAY)["classes"][name]
    assert reply["complete"] is True and reply["raw_complete"] is True
    if parent_lagging:
        [stale] = reply["stale_members"]
        assert (stale["instrument_id"], stale["status"]) == ("09999.HK", "stale_date")
    assert snapshot["status"] == "interrupted" and snapshot["completed_at"] is None
    assert reply["status"] == "class_pending"
    assert reply["gaps"] == snapshot["gaps"]
    assert [(gap["scope"], gap["reason"]) for gap in reply["gaps"]] == [
        (f"{name}/09999.HK", "missing_date_proof_on_signal"),
    ]

    updated = parent | {"row_date": TRADE, "version": "v3"}
    reading = board(f"{TRADE}T18:31", mark("18:30"), [updated])
    assert run("board", reading, hour="18", options=calendars)[
        "candidates"
    ] == [name]
    reply = submit("18:32", "v3", mark("18:30"), row | {"data_date": TRADE})
    snapshot = read_daily_json(reports, evidence, DAY)["classes"][name]
    assert reply["status"] == "complete" and reply["raw_complete"] is True
    assert snapshot["status"] == "complete" and snapshot["gaps"] == []
    assert snapshot["completed_at"] is not None


def test_multi_path_same_instrument_and_missing_asset_code_rules(tmp_path):
    hk = group(NAME, market="HK", data_date=TRADE, strength=86,
               temperature="温", version="v2")
    subpools = ["乙基金", "甲基金"]
    expected_paths = sorted([NAME, child] for child in subpools)
    for supplied_code, identifier in (
        ("3032.HK", "3032.HK"),
        (None, "3032.HK"),
        (None, "3032"),
    ):
        reports, run = hourly_command(tmp_path / f"{supplied_code}-{identifier}")
        submit_boards(run, hk)
        directory = [
            subpool_row(child, 85, "温", kind="etf_group") for child in subpools
        ]
        run("members", membership(
            NAME, f"{TRADE}T17:32", directory, class_version="v2", page_timestamp=STAMP,
        ))
        hit = member(
            identifier, name="合成恒生科技ETF", market="HK",
            data_date=TRADE, strength=91,
            signals=["温转热"], leveraged=False, detail_source="frames/3032-detail.png",
        )
        if supplied_code:
            hit["code"] = supplied_code
        for minute, child in enumerate(subpools, start=33):
            result = run("members", membership(
                NAME, f"{TRADE}T17:{minute}", [hit], class_version="v2",
                page_timestamp=STAMP, page="subpool_components", subpool=child,
                subpool_identity=["HK", "etf_group", child],
            ))
        assert result["complete"]
        saved = read_daily_json(reports, reports / "_evidence", DAY)["classes"][NAME]
        if identifier == "3032":
            assert saved["status"] == "interrupted"
            assert saved["assets"] == saved["observations"] == []
            assert saved["completed_at"] is None
            assert {gap["reason"] for gap in saved["gaps"]} == {
                "missing_candidate_code",
            }
            assert result["status"] == "class_pending"
            assert result["gaps"] == saved["gaps"]
            continue
        assert saved["status"] == "complete"
        assert result["status"] == "complete"
        [asset] = saved["assets"]
        assert asset["name"] == "合成恒生科技ETF"
        assert asset["code"] == "3032.HK"
        assert asset["path"] == expected_paths[0]
        assert asset["paths"] == expected_paths
        assert saved["observations"] == [] and saved["gaps"] == []


def test_rejects_whole_board_before_writing_a_binding(tmp_path):
    reports, run = hourly_command(tmp_path)
    parent = commodity_parent()
    submit_boards(run, parent)
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    target = reports / DAY / f"{DAY}.json"
    bindings = reports / "_evidence/.daily-json/bindings" / DAY
    before = target.read_bytes(), set(bindings.iterdir())
    prior = committed_class_artifacts(reports)
    rows = [
        group(name, strength=50, data_date=TRADE, version=version)
        for name, version in (("A", "v3"), ("Z", "/Users/example/secret"))
    ]
    with pytest.raises(AssertionError, match="sensitive"):
        run("board", board(f"{TRADE}T18:01", mark("17:59"), rows), hour="18")
    assert (target.read_bytes(), set(bindings.iterdir())) == before
    assert committed_class_artifacts(reports) == prior


def committed_class_artifacts(reports):
    evidence = reports / "_evidence"
    paths = [
        evidence / ".hourly-visual.json",
        evidence / ".daily-json" / f"{DAY}.commit-meta.json",
        *list((evidence / DAY / "pool").glob("*.json")),
        *list((evidence / ".daily-json/bindings" / DAY).glob("*.json")),
    ]
    return {path: path.read_bytes() for path in paths if path.exists()}


def test_same_class_withdrawal_observes_concurrent_completion(tmp_path):
    reports = tmp_path.resolve()
    evidence = reports / "_evidence"
    projected, entered = Event(), Event()
    snapshot = class_snapshot(COMMODITIES)

    def complete(previous):
        assert previous == {}
        with (evidence / ".daily-json" / f"{DAY}.lock").open() as lock:
            with pytest.raises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        projected.set()
        assert entered.wait(timeout=5)
        yield snapshot, []

    def withdraw(previous):
        assert previous[COMMODITIES]["status"] == "complete"
        yield snapshot | {"status": "interrupted", "completed_at": None}, []

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(daily_class_store.sync_classes, reports, evidence, DAY,
                            complete, from_projection=True)
        assert projected.wait(timeout=5)
        second = pool.submit(daily_class_store.sync_classes, reports, evidence, DAY,
                             withdraw, from_projection=True)
        entered.set()
        assert first.result(timeout=10)[COMMODITIES]["changed"]
        assert second.result(timeout=10)[COMMODITIES]["changed"]
    saved = read_daily_json(reports, evidence, DAY)
    assert saved["classes"][COMMODITIES]["status"] == "interrupted"


def test_checkpoint_scope_and_old_retry_cap(tmp_path):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    parent = group(NAME, market="HK", data_date=TRADE, strength=86,
                   temperature="温", version="v2")
    submit_boards(run, parent)
    rows = [subpool_row(child, 85, "温", kind="etf_group") for child in ("A", "B")]

    def scan(clock, members, **extra):
        return run("members", membership(
            NAME, f"{TRADE}T{clock}", members, **extra,
        ), hour=clock[:2])

    scan("17:32", rows, page_timestamp=STAMP, class_version="v2")
    scan("17:33", [member("3032.HK", market="HK", data_date=None, strength=50)],
         page_timestamp=STAMP, class_version="v2", page="subpool_components",
         subpool="A", subpool_identity=["HK", "etf_group", "A"])

    def retry(scope, clock):
        return run("checkpoint", {
            "step_key": "scroll", "reason": "fixture timeout",
            "observed_at": mark(clock),
        }, hour=clock[:2], options=("--op", "record", "--scope-key", scope))

    def saved():
        return read_daily_json(reports, evidence, DAY)["classes"][NAME]

    before = saved()
    assert not retry(f"{NAME}/A", "17:34")["retry_cap_reached"]
    assert retry(f"{NAME}/A", "17:35")["retry_cap_reached"]
    assert saved() == before
    for scope in (f"/{NAME}", f"{NAME}/", f"{NAME}/../B", f"{NAME}//B"):
        with pytest.raises(AssertionError, match="invalid checkpoint scope"):
            retry(scope, "17:36")
    assert not retry(f"{NAME}/B", "17:37")["retry_cap_reached"]
    assert retry(f"{NAME}/B", "17:38")["retry_cap_reached"]
    assert saved()["gaps"][0]["scope"] == f"{NAME}/B"
    assert saved()["gaps"][0]["reason"] == "retry_cap"
    listed = run("checkpoint", None, options=("--op", "status"))
    assert listed["scopes"] == [f"{NAME}/A", f"{NAME}/B"]
    checkpoint_dir = evidence / DAY / "checkpoints"
    assert len(list(checkpoint_dir.glob("*.json"))) == 2

    page = mark("17:59")
    run("board", board(f"{TRADE}T18:01", page, [parent | {"version": "v3"}]),
        hour="18", options=("--builtin-calendars",))
    scan("18:02", rows, page_timestamp=page, class_version="v3")
    before = saved()
    fresh = retry(f"{NAME}/B", "18:03")
    assert not fresh["retry_cap_reached"] and len(fresh["retries"]) == 1
    assert saved() == before and saved()["source_version"] == "v3"


def test_clean_checkpoint_stop_does_not_block_new_version_before_members(tmp_path):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    parent = commodity_parent()
    submit_boards(run, parent)
    opts = ("--op", "record", "--scope-key", COMMODITIES)
    step = {"step_key": "scroll", "reason": "fixture timeout"}
    for minute, expected in ((32, False), (33, True)):
        retry = run("checkpoint", step | {
            "observed_at": mark(f"17:{minute}"),
        }, options=opts)
        assert retry["retry_cap_reached"] is expected
    previous = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert previous["gaps"][0]["reason"] == "retry_cap"
    current = board(f"{TRADE}T18:01", mark("18:00"), [
        parent | {"version": "v3"},
    ])
    assert run("board", current, hour="18")["candidates"] == [COMMODITIES]
    first = run("checkpoint", step | {"observed_at": mark("18:02")}, hour="18",
                options=opts)
    assert first["retry_cap_reached"] is False and len(first["retries"]) == 1


def test_late_checkpoint_retains_active_hard_stop(tmp_path):
    reports, run = hourly_command(tmp_path)
    submit_boards(run, commodity_parent())
    opts = ("--scope-key", COMMODITIES)
    retry = {"step_key": "scroll", "reason": "timeout", "observed_at": mark("17:31")}
    run("checkpoint", retry, options=(*opts, "--op", "record"))
    run("checkpoint", retry | {"observed_at": mark("17:32"), "hard_stop": True},
        options=(*opts, "--op", "skip"))
    checkpoint, = (reports / "_evidence" / DAY / "checkpoints").glob("*.json")
    before = checkpoint.read_bytes()
    late = run("checkpoint", retry | {"observed_at": mark("17:30")},
               options=(*opts, "--op", "record"))
    assert late["hard_stop"] and late["skipped"] and len(late["retries"]) == 1
    assert checkpoint.read_bytes() == before


def test_same_time_checkpoint_cannot_replace_completed_class(
    tmp_path, visual,  # noqa: F811
):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    submit_boards(run, commodity_parent())
    path = evidence / ".hourly-visual.json"
    state = json.loads(path.read_bytes())
    args = SimpleNamespace(
        state=path, action="checkpoint", day=DAY, launch=NEW, slot=SLOT, op="skip",
        scope_key=COMMODITIES,
    )
    event = {"observed_at": mark("17:32"), "reason": "timeout"}
    result = visual.checkpoint_command(args, event, state)
    assert result["skipped"] and args.checkpoint_failure
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    target = reports / DAY / f"{DAY}.json"
    before = target.read_bytes()
    visual.sync_daily_json_from_hourly(args, event, result, state)
    assert target.read_bytes() == before


@pytest.mark.parametrize("flag", ["withdrawn", "removed"])
def test_withdrawn_child_interrupts_completed_projection(tmp_path, flag):
    reports, run = hourly_command(tmp_path)
    parent = group(NAME, market="HK", data_date=TRADE, strength=86,
                   temperature="温", version="v2")
    submit_boards(run, parent)
    first, second = [
        subpool_row(child, 85, "温", kind="etf_group") for child in ("A", "B")
    ]

    def scan(clock, rows, **extra):
        return run("members", membership(
            NAME, f"{TRADE}T{clock}", rows, page_timestamp=STAMP,
            class_version="v2", **extra,
        ))

    scan("17:32", [first, second])
    scan("17:33", [member("3032.HK", market="HK", data_date=None, strength=50)],
         page="subpool_components", subpool="A",
         subpool_identity=["HK", "etf_group", "A"])
    scan("17:34", [first | {flag: True}], complete=False)
    leaf = member("3033.HK", market="HK", data_date=None, strength=50)
    result = scan("17:35", [leaf], page="subpool_components", subpool="B",
                  subpool_identity=["HK", "etf_group", "B"])
    assert result["complete"]
    saved = read_daily_json(reports, reports / "_evidence", DAY)["classes"][NAME]
    assert saved["status"] == "interrupted"
    assert [gap["reason"] for gap in saved["gaps"]] == ["member_withdrawn"]


def test_rebuild_rejects_omitting_an_entire_committed_class(tmp_path):
    reports, run = hourly_command(tmp_path)
    submit_boards(run, commodity_parent())
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    # The next collector has no current-release completion proof to carry forward.
    (reports / "_evidence/.hourly-visual.json").unlink()
    run("board", board(f"{TRADE}T18:01", mark("17:59"), [
        group("B", strength=50, data_date=TRADE, version="v3"),
    ]), hour="18")
    target = reports / DAY / f"{DAY}.json"
    assert set(read_in_new_process(target)["classes"]) == {COMMODITIES, "B"}
    target.write_bytes(b"{")
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    assert target.read_bytes() == b"{"



def test_rebuild_projects_while_holding_day_lock(tmp_path, visual):  # noqa: F811
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    submit_boards(run, commodity_parent())
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    (reports / DAY / f"{DAY}.json").write_bytes(b"{")

    def project():
        with (evidence / ".daily-json" / f"{DAY}.lock").open() as lock:
            with pytest.raises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return visual.project_daily_class_snapshots(evidence, DAY)

    rebuilt = daily_class_store.commit_rebuilt_daily_json(
        reports, evidence, DAY, project,
    )
    assert rebuilt["classes"][COMMODITIES]["status"] == "complete"



@pytest.mark.parametrize("identity", [".ssh/id_rsa", "etc/passwd"])
def test_member_gap_rejects_path_before_writing_daily_report(tmp_path, identity):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    flat = group("平类", data_date=TRADE, strength=50, temperature="平", version="v2")
    submit_boards(run, commodity_parent(), flat)
    target = reports / DAY / f"{DAY}.json"
    bindings = evidence / ".daily-json/bindings" / DAY
    before = target.read_bytes(), set(bindings.iterdir())
    prior = committed_class_artifacts(reports)
    row = future(identity, "DCE", 12)
    del row["detail_source"]
    with pytest.raises(AssertionError, match="invalid or sensitive daily class gap"):
        submit_commodities(run, [row])
    assert (target.read_bytes(), set(bindings.iterdir())) == before
    assert committed_class_artifacts(reports) == prior
    if identity.startswith("."):
        snapshot = class_snapshot(COMMODITIES) | {
            "status": "interrupted", "completed_at": None, "gaps": [{
                "scope": f"{COMMODITIES}/{identity}",
                "reason": "missing_date_proof_on_signal", "detected_at": mark("17:32"),
            }],
        }
        with pytest.raises(ValueError, match="invalid or sensitive daily class gap"):
            upsert_class(reports, evidence, DAY, snapshot, pool_files=[])
        assert (target.read_bytes(), set(bindings.iterdir())) == before


def test_partial_board_revokes_only_verified_disqualification(tmp_path):
    reports, run = hourly_command(tmp_path)
    parent = commodity_parent()
    submit_boards(run, parent)
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    target = reports / DAY / f"{DAY}.json"
    before = target.read_bytes()
    for hour, change in enumerate((
        {"row_date": None}, {"source": None}, {"strength": None},
        {"temperature": None}, {}, {"strength": 50, "temperature": "平"},
    ), start=18):
        result = run("board", board(
            f"{TRADE}T{hour}:01", STAMP, [parent | change], complete=False,
        ), hour=str(hour), options=("--builtin-calendars",))
        assert result["status"] == "partial"
        if hour < 23:
            assert target.read_bytes() == before
    saved = read_in_new_process(target)["classes"][COMMODITIES]
    assert saved["status"] == "interrupted"
    assert saved["assets"] == saved["observations"] == []
    assert saved["completed_at"] is None
    assert saved["gaps"][0]["reason"] == "pending_rescan"


def test_late_unbound_retry_leaves_active_checkpoint_unchanged(tmp_path):
    reports, run = hourly_command(tmp_path)
    submit_boards(run, commodity_parent())
    opts = ("--scope-key", COMMODITIES, "--op", "record")
    retry = {"step_key": "open", "reason": "timeout", "observed_at": mark("17:32")}
    assert not run("checkpoint", retry, options=opts)["retry_cap_reached"]
    checkpoint, = (reports / "_evidence" / DAY / "checkpoints").glob("*.json")
    before = checkpoint.read_bytes()
    retry["step_key"] = "scroll"
    late = run("checkpoint", retry | {"observed_at": mark("17:30")}, options=opts)
    assert len(late["retries"]) == 1 and checkpoint.read_bytes() == before
    active = run("checkpoint", retry | {"observed_at": mark("17:33")}, options=opts)
    assert len(active["retries"]) == 2 and not active["retry_cap_reached"]
    assert not (reports / DAY / f"{DAY}.json").exists()


def test_members_registration_normalizes_matching_cn_stock_code(tmp_path):
    _, run = hourly_command(tmp_path)
    cases = [
        ("匹配组", "CN.603233", "603233.SH"),
        ("不匹配组", "CN.600000", "CN.600000"),
    ]
    submit_boards(run, *(
        group(name, market="CN", data_date=TRADE, temperature="热", version="v2")
        for name, _, _ in cases
    ))
    row = member("603233.SH", market="CN", instrument_type="stock", data_date=TRADE,
                 signals=["温转热"], detail_source="frames/603233-detail.png")
    for name, code, expected in cases:
        live = run("members", membership(
            name, f"{TRADE}T17:32", [row | {"code": code}], page_timestamp=STAMP,
            class_version="v2", subpool_directory=False,
        ))
        assert live["complete"], live
        [registered] = live["raw_members"]
        assert registered["instrument_id"] == "603233.SH"
        assert registered["code"] == expected


def test_code_less_crypto_member_is_archived_and_exported_with_code(
    tmp_path, visual,  # noqa: F811
):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    parent = group(CRYPTO_CLASS, market="CRYPTO", data_date=TRADE, strength=13,
                   temperature="寒", version="v2")
    payload = board(f"{TRADE}T17:31", STAMP, [parent])
    del payload["applicability"]
    assert run("board", payload)["candidates"] == [CRYPTO_CLASS]
    row = member("XPL", market="CRYPTO", instrument_type="crypto", data_date=TRADE,
                 strength=15, signals=["凉转寒"], detail_source="frames/XPL-detail.png")
    live = run("members", membership(
        CRYPTO_CLASS, f"{TRADE}T17:32", [row], page_timestamp=STAMP, class_version="v2",
        subpool_directory=False,
    ))
    assert live["complete"]
    [raw_member] = live["raw_members"]
    [live_candidate] = live["drilldown_candidates"]
    assert live_candidate["channel"] == "read_only"
    assert live_candidate["reason"] == "unverified_market_calendar_read_only"

    committed = daily_class_store.read_committed_capture(reports, evidence, DAY)
    [scan] = committed["pool"]["member_observations"]
    [archived_member] = scan["members"]
    builtin = builtin_applicability(DAY)
    calendar = {
        "targets": {"加密币": builtin["targets"]["加密币"]},
        "target_evidence": {
            "加密币": builtin["target_evidence"]["加密币"]
            | {"acquired_at": mark("17:39")},
        },
    }
    export = visual.export_visual_evidence(
        SimpleNamespace(day=DAY, launch=NEW, launched_at=mark("16:00"),
                        cutoff=mark("17:40"), pool_input=evidence / DAY / "pool",
                        input=None, output=None),
        writer_pool=committed["pool"], calendar=calendar,
    )
    [candidate] = export["classes"][CRYPTO_CLASS]["drilldown_candidates"]
    assert candidate["calendar_verified"] is True
    assert candidate["channel"] == "binance_demo"
    records = (raw_member, archived_member, candidate)
    assert [record["instrument_id"] for record in records] == ["XPL"] * 3
    assert [record.get("code") for record in records] == ["XPL"] * 3


@pytest.mark.parametrize(("market", "code_fields"), [
    pytest.param("CRYPTO", {}, id="absent"),
    pytest.param("加密币", {"code": None}, id="null"),
    pytest.param("CRYPTO", {"code": ""}, id="empty"),
])
def test_with_crypto_member_codes_fills_missing_codes(
    visual, market, code_fields,  # noqa: F811
):
    row = member("XPL", market=market, instrument_type="crypto") | code_fields
    payload = {"group": "BTC", "members": [row]}
    assert visual.with_crypto_member_codes(payload) == payload | {
        "members": [row | {"code": "XPL"}],
    }


@pytest.mark.parametrize(("market", "kind", "code_fields"), [
    pytest.param("CRYPTO", "crypto", {"code": False}, id="false"),
    pytest.param("CRYPTO", "crypto", {"code": 0}, id="zero"),
    pytest.param("CRYPTO", "crypto", {"code": []}, id="array"),
    pytest.param("CRYPTO", "crypto", {"code": {}}, id="object"),
    pytest.param("CRYPTO", "crypto", {"code": "CRYPTO.BTC/USDT"}, id="existing"),
    pytest.param("香港ETF", "ETF", {}, id="hk-etf"),
    pytest.param("US", "stock", {}, id="us-stock"),
    pytest.param("CRYPTO", "crypto_group", {}, id="crypto-group"),
    pytest.param("UNMAPPED", "crypto", {}, id="unmapped-market"),
])
def test_with_crypto_member_codes_preserves_other_rows(
    visual, market, kind, code_fields,  # noqa: F811
):
    row = member("BTC", market=market, instrument_type=kind) | code_fields
    payload = {"group": "BTC", "members": [row]}
    result = visual.with_crypto_member_codes(payload)
    expected = member("BTC", market=market, instrument_type=kind) | code_fields
    if (market, kind) == ("US", "stock"):
        expected["code"] = "BTC"
    assert result == {"group": "BTC", "members": [expected]}
    if "code" in code_fields:
        assert type(result["members"][0]["code"]) is type(code_fields["code"])


@pytest.mark.parametrize(("market", "kind", "instrument_id", "fields", "expected"), [
    pytest.param("CN", "stock", "601156.SH", {}, {"code": "601156.SH"}, id="cn-stock"),
    pytest.param("港股", "stock", "00300.HK", {"code": None},
                 {"code": "00300.HK"}, id="hk-stock"),
    pytest.param("美股", "stock", "AAPL", {"code": ""},
                 {"code": "AAPL"}, id="us-stock"),
    pytest.param("美国ETF", "ETF", "SPY", {}, {"code": "SPY"}, id="us-etf"),
    pytest.param("CN", "stock", "000001.SZ", {"code": "SZ.000001"}, {},
                 id="existing-code"),
    pytest.param("CN", "convertible_bond", "113001.SH", {}, {}, id="convertible-bond"),
    pytest.param("香港ETF", "etf_group", "3032.HK", {}, {}, id="subpool-directory"),
    pytest.param("CN", "industry", "601156.SH", {}, {}, id="industry"),
    pytest.param("US", "fx", "USD", {}, {}, id="fx"),
    pytest.param("US", "futures", "GC", {}, {}, id="future"),
    pytest.param("CN", "stock", "601156", {}, {}, id="incomplete-cn"),
    pytest.param("HK", "ETF", "3032", {}, {}, id="incomplete-hk"),
    pytest.param("US", "stock", "BRK.B", {}, {}, id="incomplete-us"),
])
def test_with_crypto_member_codes_validates_stock_and_etf_identity(
    visual, market, kind, instrument_id, fields, expected,  # noqa: F811
):
    row = member(instrument_id, market=market, instrument_type=kind) | fields
    payload = {"members": [row]}
    original = json.loads(json.dumps(payload))
    assert visual.with_crypto_member_codes(payload) == {"members": [row | expected]}
    assert payload == original


def test_with_crypto_member_codes_preserves_navigation_and_request(visual):  # noqa: F811
    group_row = {"row_type": "group", "name": "Money", "market": "US"}
    list_row = {"row_type": "list", "name": "Leaders", "instrument_type": "etf"}
    row = {"row_type": "instrument", "instrument_id": "SOXL"}
    payload = {
        "page": "crypto_components", "members": [group_row, list_row, row],
        "self_row": group_row,
    }
    original = json.loads(json.dumps(payload))
    result = visual.with_crypto_member_codes(payload)
    assert payload == original
    assert result == original | {"members": [
        group_row, list_row,
        row | {"market": "CRYPTO", "instrument_type": "crypto", "code": "SOXL"},
    ]}


def test_unsupported_crypto_quote_stays_read_only_after_code_fill(visual):  # noqa: F811
    row = member("BTC-EUR", market="CRYPTO", instrument_type="crypto", data_date=TRADE,
                 strength=15, signals=["凉转寒"])
    [normalized] = visual.with_crypto_member_codes({"members": [row]})["members"]
    assert normalized.get("code") == "BTC-EUR"
    candidate = classify_candidate_channel(normalized, group="BTC", direction="short")
    assert candidate["channel"] == "read_only"
    assert candidate["reason"] == "unsupported_crypto_quote_read_only"


def test_stale_crypto_pairs_keep_full_date_gap_scopes(tmp_path):
    reports, run = hourly_command(tmp_path)
    parent = group(CRYPTO_CLASS, market="加密币", data_date=TRADE, strength=13,
                   temperature="寒", version="v2")
    assert submit_boards(run, parent)["publishable_classes"] == [CRYPTO_CLASS]
    pairs = ("BTC/USDT", "CC.BTC/USDT", "CRYPTO.BTC/USDT")
    rows = [
        member(pair, market="加密币", instrument_type="crypto spot",
               data_date="2026-12-13", strength=15, signals=["凉转寒"],
               detail_source="frames/BTC-detail.png") | {"code": pair}
        for pair in pairs
    ]
    live = run("members", membership(
        CRYPTO_CLASS, f"{TRADE}T17:32", rows, page_timestamp=STAMP, class_version="v2",
        subpool_directory=False,
    ))
    assert {row["instrument_id"] for row in live["stale_members"]} == set(pairs)
    classes = read_daily_json(reports, reports / "_evidence", DAY)["classes"]
    saved = classes[CRYPTO_CLASS]
    assert saved["status"] == "interrupted"
    assert len(saved["gaps"]) == 3
    assert {(gap["scope"], gap["reason"]) for gap in saved["gaps"]} == {
        (f"{CRYPTO_CLASS}/{pair}", "missing_date_proof_on_signal") for pair in pairs
    }


def test_interrupted_crypto_member_requires_original_missing_code_request(
    host,  # noqa: F811
    monkeypatch,
):
    reports = host.root / "reports"
    evidence = reports / "_evidence"
    target = reports / DAY / f"{DAY}.json"
    pool = evidence / DAY / "pool"
    watermark = evidence / ".daily-json" / f"{DAY}.commit-meta.json"
    host.tick(f"{TRADE}T17:00:00")
    parent = group(CRYPTO_CLASS, market="CRYPTO", data_date=TRADE, strength=13,
                   temperature="寒", version="v2")
    assert host.skill("board", board(f"{TRADE}T17:31", STAMP, [parent]))[
        "candidates"
    ] == [CRYPTO_CLASS]
    previous_watermark = watermark.read_bytes()
    hourly = capture_command(host.actions.events[-1][1])
    observed = mark("17:32")
    row = member("XPL", market="CRYPTO", instrument_type="crypto", data_date=TRADE,
                 strength=15, signals=["凉转寒"], detail_source="frames/XPL-detail.png")
    original = register_fixture_frames(host.home, hourly, membership(
        CRYPTO_CLASS, f"{TRADE}T17:32", [row], page_timestamp=STAMP, class_version="v2",
        subpool_directory=False,
    ), observed, host.run_offline)
    [registered_row] = original["members"]
    explicit = original | {"members": [registered_row | {"code": "XPL"}]}

    def submit(payload):
        path = private(host.home / "crypto-reading.json", payload)
        return run_hourly_fixture(
            host.home, [*hourly, "members", path], observed, host.run_offline,
        )

    with monkeypatch.context() as crash:
        crash.setenv("TREND720_CRASH_AFTER_REPLACE", target.name)
        interrupted = submit(original)
        assert interrupted.returncode == 87, interrupted.stderr
    assert target.exists()
    assert watermark.read_bytes() == previous_watermark
    [archive] = pool.glob("member_observations-*.json")
    original_archive = archive.read_bytes()

    rejected = submit(explicit)
    assert rejected.returncode == 1, rejected.stdout
    assert "interrupted class commit needs its exact request" in rejected.stderr
    assert watermark.read_bytes() == previous_watermark

    recovered = submit(original)
    assert recovered.returncode == 0, recovered.stderr
    assert json.loads(recovered.stdout)["complete"] is True
    committed = daily_class_store.read_committed_capture(reports, evidence, DAY)
    assert committed["watermark"]["completed_classes"] == [CRYPTO_CLASS]
    assert watermark.read_bytes() != previous_watermark
    [scan] = committed["pool"]["member_observations"]
    assert [row["instrument_id"] for row in scan["members"]] == ["XPL"]
    assert list(pool.glob("member_observations-*.json")) == [archive]
    assert archive.read_bytes() == original_archive


@pytest.mark.parametrize("pair", ["BTC/USDT", "CC.BTC/USDT", "CRYPTO.BTC/USDT", "XPL"])
def test_crypto_pair_survives_missing_code_gap(tmp_path, pair):
    reports, run = hourly_command(tmp_path)
    parent = group(CRYPTO_CLASS, market="加密币", data_date=TRADE, strength=13,
                   temperature="寒", version="v2")
    submit_boards(run, parent)
    row = member(pair, market="加密币", instrument_type="crypto spot", data_date=TRADE,
                 strength=15, signals=["凉转寒"], detail_source="frames/BTC-detail.png")
    assert run("members", membership(
        CRYPTO_CLASS, f"{TRADE}T17:32", [row], page_timestamp=STAMP, class_version="v2",
        subpool_directory=False,
    ))["complete"]
    saved = read_in_new_process(reports / DAY / f"{DAY}.json")["classes"][CRYPTO_CLASS]
    assert saved["status"] == "complete"
    assert saved["gaps"] == []
    [asset] = saved["assets"]
    assert asset["code"] == pair
