"""Offline market target and calendar proof coverage."""

import json
import subprocess
import sys
from datetime import date, timedelta

import pytest
from test_daily_tab_schedule import (
    board,
    group,
    member,
    membership,
    visual_export_command,
)
from test_daily_tab_schedule import host as host
from test_hourly_collection import SKILL, control


def test_builtin_calendars_resolve_2026_holidays_weekends_and_crypto():
    from trend_v3.market_calendars import builtin_applicability

    markets = ("CN", "CFFEX", "SHFE", "HK", "US", "加密币")
    cases = {
        "2026-12-09": ("2026-12-08",) * 6,
        "2026-12-14": ("2026-12-11",) * 5 + ("2026-12-13",),
        "2026-11-27": (
            "2026-11-26", "2026-11-26", "2026-11-26", "2026-11-26",
            "2026-11-25", "2026-11-26",
        ),
        "2026-10-08": ("2026-09-30",) * 3 + ("2026-10-07",) * 3,
        "2026-04-08": (
            "2026-04-07", "2026-04-07", "2026-04-07", "2026-04-02",
            "2026-04-07", "2026-04-07",
        ),
        "2027-01-02": ("2026-12-31",) * 5 + ("2027-01-01",),
        "2028-01-02": (None,) * 5 + ("2028-01-01",),
    }
    collection = control()
    for day, values in cases.items():
        app = builtin_applicability(day)
        expected = dict(zip(markets, values, strict=True))
        assert app["date"] == day
        assert app["targets"] == expected
        resolved = {market for market, target in expected.items() if target is not None}
        collection.validate_targets(day, app, require_proof=resolved)
        assert all(
            app["calendars"][market]["state"] == "unknown"
            for market in expected.keys() - resolved
        )


def test_2027_builtin_targets_match_official_exchange_calendars():
    from trend_v3.market_calendars import builtin_applicability

    # Inclusive closure intervals from the SSE, CFFEX and SHFE announcements.
    mainland = (
        ("01-01", "01-03"), ("02-05", "02-13"), ("04-03", "04-05"),
        ("05-01", "05-05"), ("06-09", "06-09"), ("09-15", "09-15"),
        ("10-01", "10-07"),
    )
    # HKEX CT/077/26 (full closures only) and NYSE Holidays & Trading Hours.
    hong_kong = (
        ("01-01", "01-01"), ("02-08", "02-09"), ("03-26", "03-29"),
        ("04-05", "04-05"), ("05-13", "05-13"), ("06-09", "06-09"),
        ("07-01", "07-01"), ("09-16", "09-16"), ("10-01", "10-01"),
        ("10-08", "10-08"), ("12-27", "12-27"),
    )
    united_states = (
        ("01-01", "01-01"), ("01-18", "01-18"), ("02-15", "02-15"),
        ("03-26", "03-26"), ("05-31", "05-31"), ("06-18", "06-18"),
        ("07-05", "07-05"), ("09-06", "09-06"), ("11-25", "11-25"),
        ("12-24", "12-24"),
    )
    closures = {
        **dict.fromkeys(("CN", "CFFEX", "SHFE"), mainland),
        "HK": hong_kong,
        "US": united_states,
    }
    last_open = dict.fromkeys(closures, "2026-12-31")
    seen = {market: set() for market in closures}
    first = date(2027, 1, 1)
    for offset in range((date(2028, 1, 1) - first).days):
        basis = first + timedelta(days=offset)
        report_day = (basis + timedelta(days=1)).isoformat()
        targets = builtin_applicability(report_day)["targets"]
        month_day = basis.strftime("%m-%d")
        for market, intervals in closures.items():
            if basis.weekday() < 5 and not any(
                start <= month_day <= end for start, end in intervals
            ):
                last_open[market] = basis.isoformat()
            target = targets[market]
            assert target == last_open[market], (report_day, market)
            if target.startswith("2027-"):
                seen[market].add(target)
    assert {market: len(days) for market, days in seen.items()} == {
        "CN": 243, "CFFEX": 243, "SHFE": 243, "HK": 248, "US": 251,
    }


@pytest.mark.parametrize(("day", "target", "source_year"), [
    ("2027-01-01", "2026-12-31", 2026),
    ("2027-01-02", "2026-12-31", 2027),
    ("2027-01-03", "2026-12-31", 2027),
    ("2027-01-04", "2026-12-31", 2027),
    ("2027-01-05", "2027-01-04", 2027),
])
def test_cross_year_calendar_proof_uses_basis_year(day, target, source_year):
    from trend_v3.market_calendars import builtin_applicability

    app = builtin_applicability(day)
    for market in ("CN", "CFFEX", "SHFE", "HK", "US"):
        assert app["targets"][market] == target
        proof = app["target_evidence"][market]
        assert proof["source"] == f"builtin:{source_year}-exchange-holidays/{market}"
        basis = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        assert proof["basis_date"] == proof["covered_through"] == basis


def test_cross_year_calendar_proof_retains_ten_sessions_and_matching_half_days():
    from trend_v3.market_calendars import builtin_market_calendars

    first = builtin_market_calendars("2027-01-15", markets=("HK",))["HK"]
    second = builtin_market_calendars("2027-01-16", markets=("HK",))["HK"]
    assert len(first["sessions"]) == len(second["sessions"]) == 10
    assert first["sessions"][0] == "2026-12-31"
    assert second["sessions"] == first["sessions"][1:] + ["2027-01-15"]
    assert second["sessions"][0] == "2027-01-04"
    assert second["half_days"] == ["2027-02-05", "2027-12-24", "2027-12-31"]
    assert first["half_days"] == [
        "2026-02-16", "2026-12-24", "2026-12-31", *second["half_days"],
    ]


@pytest.mark.parametrize(("day", "mainland", "hk", "us"), [
    ("2027-02-06", "2027-02-04", "2027-02-05", "2027-02-05"),
    ("2027-02-10", "2027-02-04", "2027-02-05", "2027-02-09"),
])
def test_2027_builtin_calendar_targets_can_differ_by_market(day, mainland, hk, us):
    from trend_v3.market_calendars import builtin_applicability

    assert builtin_applicability(day)["targets"] == {
        "CN": mainland, "CFFEX": mainland, "SHFE": mainland, "HK": hk, "US": us,
        "加密币": (date.fromisoformat(day) - timedelta(days=1)).isoformat(),
    }


@pytest.mark.parametrize(("day", "target", "close", "without_proof"), [
    ("2027-01-02", "2026-12-31", "12:10", "12:10"),
    ("2027-02-06", "2027-02-05", "12:10", "16:10"),
    ("2027-02-11", "2027-02-10", "16:10", "16:10"),
    ("2027-12-25", "2027-12-24", "12:10", "16:10"),
    ("2028-01-01", "2027-12-31", "12:10", "16:10"),
])
def test_builtin_hk_cash_close_uses_half_day_proof(day, target, close, without_proof):
    from trend_v3.market_calendars import builtin_applicability, market_component_floor

    app = builtin_applicability(day)
    assert app["targets"]["HK"] == target
    proof = app["target_evidence"]["HK"]
    assert (target in proof["half_days"]) is (close == "12:10")
    assert market_component_floor("HK", target, proof=proof).strftime("%H:%M") == close
    assert market_component_floor("HK", target).strftime("%H:%M") == without_proof


def test_builtin_calendar_unknown_in_uncovered_year():
    from trend_v3.market_calendars import builtin_applicability

    app = builtin_applicability("2028-01-02")
    markets = ("CN", "CFFEX", "SHFE", "HK", "US")
    assert app["targets"] == dict.fromkeys(markets) | {"加密币": "2028-01-01"}
    for market in markets:
        assert app["target_evidence"][market] == {
            "state": "unknown", "kind": "equity", "source": None,
        }


def test_collection_builtin_calendars_cli_and_override_precedence(tmp_path):
    command = [
        sys.executable, str(SKILL / "collection.py"),
        "builtin-calendars", "--day", "2026-12-09",
    ]

    def run(*args, check=True):
        return subprocess.run(
            [*command, *args], check=check, capture_output=True, text=True, timeout=10,
        )

    default = json.loads(run().stdout)
    assert default["targets"] == dict.fromkeys(
        ("CN", "CFFEX", "SHFE", "HK", "US", "加密币"), "2026-12-08",
    )
    override = {
        "state": "verified", "kind": "equity", "source": "fixture/ad-hoc-closure",
        "report_date": "2026-12-09", "basis_date": "2026-12-08",
        "covered_through": "2026-12-08", "sessions": ["2026-12-07"],
    }
    overrides = tmp_path / "overrides.json"
    overrides.write_text(json.dumps({"calendars": {"CN": override}}))
    output = tmp_path / "calendars.json"
    run("--input", str(overrides), "--output", str(output))
    amended = json.loads(output.read_text())
    assert amended["targets"] == default["targets"] | {"CN": "2026-12-07"}
    assert amended["target_evidence"]["CN"] == override

    overrides.write_text(json.dumps({"CN": override | {"report_date": "2026-12-08"}}))
    invalid = run("--input", str(overrides), check=False)
    assert invalid.returncode != 0
    assert "Verified original-day calendar proof required" in invalid.stderr


def test_cffex_treasury_close_floor_is_1515_and_index_futures_is_1500(
    host,  # noqa: F811
):
    from trend_v3.market_calendars import market_component_floor

    day = "2026-12-08"
    treasury, index = "中国国债期货", "股指期货"
    assert market_component_floor("CFFEX", day).isoformat() == f"{day}T15:15:00+08:00"
    assert (
        market_component_floor("CFFEX", day, group=treasury).isoformat()
        == f"{day}T15:15:00+08:00"
    )
    assert (
        market_component_floor("CFFEX", day, group=index).isoformat()
        == f"{day}T15:00:00+08:00"
    )

    rows = [
        group(name, market="CFFEX", data_date=day, version="v1")
        for name in (treasury, index)
    ]
    applicability = {"applicability": {"builtin": True}}
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00",
        [row | {"row_date": "2026-12-07"} for row in rows],
    ) | applicability)
    host.tick(f"{day}T21:00:00")
    result = host.skill("board", board(
        f"{day}T21:01:00", f"{day}T17:40+08:00", rows,
    ) | applicability)
    assert result["candidates"] == [treasury, index]

    boundaries = [(treasury, "TF", "15:05", "15:15"), (index, "IF", "14:55", "15:00")]

    def scan(hour, name, instrument, page):
        row = member(
            instrument, market="CFFEX", data_date=day, instrument_type="future",
        )
        return host.skill("members", membership(
            name, f"{day}T{hour}:02:00", [row],
            page_timestamp=f"{day}T{page}+08:00",
        ))

    for name, instrument, early, _ in boundaries:
        live = scan("21", name, instrument, early)
        assert live["raw_complete"] is True and live["members"] == []
        [missing] = live["missing_date_proof_members"]
        assert missing["instrument_id"] == instrument
        assert missing["calendar_invalidation_reason"] == "close_floor_not_met"

    # The first page completed raw capture, so the follow-up uses a fresh class version.
    host.tick(f"{day}T22:00:00")
    updated = [row | {"version": "v2"} for row in rows]
    assert host.skill("board", board(
        f"{day}T22:01:00", f"{day}T21:40+08:00", updated,
    ) | applicability)["candidates"] == [treasury, index]
    for name, instrument, _, close in boundaries:
        assert scan("22", name, instrument, close)["complete"] is True

    exported = host.run_offline(
        visual_export_command(
            host, f"{day}T22:10+08:00", day="2026-12-09",
            launched_at=f"{day}T16:00+08:00",
        ),
        capture_output=True, text=True, timeout=10,
    )
    assert exported.returncode == 0, exported.stderr
    scans = {
        (row["group"], row["page_timestamp"]): row
        for row in json.loads(exported.stdout)["member_observations"]
    }
    for name, instrument, early, close in boundaries:
        denied = scans[name, f"{day}T{early}:00+08:00"]
        assert denied["raw_complete"] is True
        assert denied["complete"] is False
        assert denied["members"] == []
        [missing] = denied["missing_date_proof_members"]
        assert missing["instrument_id"] == instrument
        assert missing["calendar_invalidation_reason"] == "close_floor_not_met"
        assert missing["applicable"] is False and missing["calendar_verified"] is False
        accepted = scans[name, f"{day}T{close}:00+08:00"]
        assert accepted["complete"] is True
        assert [row["instrument_id"] for row in accepted["members"]] == [instrument]


def test_hk_cash_close_floor_uses_verified_exchange_metadata():
    from trend_v3.market_calendars import builtin_applicability, market_component_floor

    def time(market, day, **options):
        floor = market_component_floor(market, day, **options)
        return floor.strftime("%H:%M") if floor else None

    builtin = builtin_applicability("2026-12-25")["target_evidence"]["HK"]
    assert time("hk_equity", "2026-12-08") == "16:10"
    assert builtin["half_days"] == ["2026-02-16", "2026-12-24", "2026-12-31"]
    assert time("港股", "2026-12-24", proof=builtin) == "12:10"
    override = {"state": "verified", "half_days": ["2027-02-05"]}
    assert time("香港股票", "2027-02-05", proof=override) == "12:10"
    assert time("香港ETF", "2027-02-10", proof=override) == "16:10"
    closes = override | {
        "session_closes": {"2027-02-05": "12:22", "2027-02-10": "24:00"}
    }
    assert time("HK", "2027-02-05", proof=closes) == "12:22"
    assert time("HK", "2027-02-10", proof=closes) == "16:10"
    assert time("HK", "2027-02-05", proof=override | {"state": "unknown"}) == "16:10"
    for market in ("香港期货", "香港股指期货"):
        assert time(market, "2026-12-08") is None
    for market in ("SH", "SZ", "cn_equity", "中国A股", "中国ETF", "SHFE"):
        assert time(market, "2026-12-08") == "15:00"


def run_calendar_override_cli(tmp_path, report_day, overrides, *, runner=None):
    path = tmp_path / "calendar-alias-overrides.json"
    path.write_text(json.dumps(overrides))
    result = (runner or subprocess.run)(
        [
            sys.executable, str(SKILL / "collection.py"),
            "builtin-calendars", "--day", report_day, "--input", str(path),
        ],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def alias_equity_calendar(report_day, basis, target):
    return {
        "state": "verified", "kind": "equity", "source": "fixture alias override",
        "report_date": report_day, "basis_date": basis,
        "covered_through": basis, "sessions": [target],
    }


def test_calendar_alias_overrides_replace_builtin_cash_defaults(tmp_path):
    from trend_v3.market_calendars import market_component_floor

    report_day, basis, corrected = "2026-12-09", "2026-12-08", "2026-12-07"
    cn = alias_equity_calendar(report_day, basis, corrected)
    resolved = run_calendar_override_cli(tmp_path, report_day, {"cn_equity": cn})
    assert resolved["targets"] == {
        **dict.fromkeys(("CFFEX", "SHFE", "HK", "US", "加密币"), basis),
        "cn_equity": corrected,
    }
    assert "CN" not in resolved["target_evidence"]
    assert resolved["target_evidence"]["cn_equity"] == cn
    assert resolved["explicit_withdrawals"] == []
    crypto = cn | {"kind": "continuous", "sessions": []}
    crypto_resolved = run_calendar_override_cli(
        tmp_path, report_day, {"CRYPTO": crypto},
    )
    assert crypto_resolved["targets"] == {
        **dict.fromkeys(("CN", "CFFEX", "SHFE", "HK", "US"), basis),
        "CRYPTO": basis,
    }
    assert "加密币" not in crypto_resolved["target_evidence"]
    assert market_component_floor("CRYPTO", basis) is None


def test_calendar_alias_overrides_distinguish_generated_and_explicit_unknowns(tmp_path):
    from trend_v3.market_calendars import builtin_applicability

    report_day, basis = "2028-01-05", "2028-01-04"
    proof = alias_equity_calendar(report_day, basis, basis)
    resolved = run_calendar_override_cli(tmp_path, report_day, {"cn_equity": proof})
    assert "CN" not in resolved["targets"]
    assert resolved["targets"]["cn_equity"] == basis
    assert resolved["explicit_withdrawals"] == []
    for market in ("CFFEX", "SHFE", "HK", "US"):
        assert resolved["targets"][market] is None

    withdrawn = run_calendar_override_cli(
        tmp_path, "2026-12-09", {"cn_equity": {"state": "unknown"}},
    )
    assert "CN" not in withdrawn["targets"]
    assert withdrawn["targets"]["cn_equity"] is None
    assert withdrawn["explicit_withdrawals"] == ["cn_equity"]

    report_day, basis, earlier = "2026-12-09", "2026-12-08", "2026-12-07"
    conflicting = builtin_applicability(report_day, overrides={
        "CN": alias_equity_calendar(report_day, basis, basis),
        "cn_equity": alias_equity_calendar(report_day, basis, earlier),
    })
    assert conflicting["targets"]["CN"] == basis
    assert conflicting["targets"]["cn_equity"] == earlier
