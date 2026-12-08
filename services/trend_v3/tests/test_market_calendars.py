"""Offline market target and calendar proof coverage."""

import json
import subprocess
import sys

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
        "2027-01-02": (None,) * 5 + ("2027-01-01",),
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
