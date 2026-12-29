"""Offline BTC snapshot contracts for the daily report entry point."""

import json
import sys
from datetime import timedelta
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from test_crypto_page_tree import (
    BASIS,
    CAP,
    DAY,
    VOLUME,
    btc_parent,
    btc_self,
    capture_dec22_tree,
    enter,
    instrument,
    list_row,
    new_board,
    new_launch,
    reading,
    snapshot,
    start,
    submit,
    time,
)
from test_daily_tab_schedule import board, make_scheduled_host, tick_visible_wechat
from test_paper_crypto_plan import PlanningOpenD, composite, demo_http, market_rules
from test_paper_entry import session

from host.daily_publisher import _calendar
from trend_v3.collection_recovery import load_daily_pool
from trend_v3.daily_class_store import read_capture_watermark
from trend_v3.kelly_report import _opening_label
from trend_v3.market_calendars import builtin_applicability
from trend_v3.paper_approval import limit_wave_candidates, wave_readiness
from trend_v3.paper_entry import PaperEntry
from trend_v3.paper_evidence import instant
from trend_v3.paper_exit import original_signal_consistent
from trend_v3.paper_facts import (
    plan_opening_strengths_verified,
    previous_close_gap,
    produce,
    retained_bridge,
)
from trend_v3.paper_futu import FutuPaperBroker
from trend_v3.report_inputs import build_report_inputs

if TYPE_CHECKING:
    from build_input import Sources, attach_class_page_evidence
    from entry_groups import adjudicate, sort_key, value
    from html_dom import Parser
    from publish_report import publish

RELEASE = "a" * 40
SOURCE_RELEASE = "b" * 40



@pytest.fixture(scope="module", autouse=True)
def report_entry_imports():
    service = Path(__file__).resolve().parents[1]
    with pytest.MonkeyPatch.context() as imports:
        for directory in (
            service / ".agents/skills/trend-v3-daily-report",
            service / "report_entry",
        ):
            imports.syspath_prepend(str(directory))
            # Save each short name even if it is absent from the module cache.
            for source in directory.glob("*.py"):
                imports.setitem(sys.modules, source.stem, None)
                del sys.modules[source.stem]

        build_input = import_module("build_input")
        entry_groups = import_module("entry_groups")
        for name, binding in {
            "Sources": build_input.Sources,
            "attach_class_page_evidence": build_input.attach_class_page_evidence,
            "adjudicate": entry_groups.adjudicate,
            "sort_key": entry_groups.sort_key,
            "value": entry_groups.value,
            "Parser": import_module("html_dom").Parser,
            "publish": import_module("publish_report").publish,
        }.items():
            imports.setitem(globals(), name, binding)
        yield


@pytest.fixture(autouse=True)
def offline_home(tmp_path, monkeypatch):
    home = tmp_path / "offline-home"
    home.mkdir(mode=0o700)
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))


def build_capture(
    host,
    path,
    *,
    clock="09:40:00",
    source_revision="v01",
    day=DAY,
    basis=BASIS,
    calendar=None,
    launch="f" * 32,
):
    reports = host.root / "reports"
    return build_report_inputs(
        reports,
        reports / "_evidence",
        path,
        day=day,
        cutoff=f"{day}T{clock}+08:00",
        launch=launch,
        launched_at=f"{basis}T16:00:00+08:00",
        revision=source_revision,
        release=RELEASE,
        source_release=SOURCE_RELEASE,
        calendar=calendar,
    )


def publish_capture(root, capture):
    info = publish(root, capture, RELEASE, SOURCE_RELEASE, [])
    evidence = root / "reports/_evidence"
    directory = evidence / info["report_date"] / info["revision"]
    projection = json.loads((directory / "reader-projection.json").read_bytes())
    selection = json.loads((directory / "selection-evidence.json").read_bytes())
    return directory, projection, selection, info


def positive_codes(directory):
    reader = (directory / "reader-original.html").read_text()
    return [
        node.text().partition(" ·")[0].strip()
        for block in Parser(reader).root.all(cls="entry-positive")
        for node in block.all("h4", "reader-name")
    ]


def planning_broker(code, cutoff):
    sdk, http = PlanningOpenD(), demo_http()
    if code == "RSR":
        http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"].append(
            market_rules("RSR", "1", "1", "5", maximum="100000"),
        )
        http.responses["GET", "/fapi/v1/ticker/price"] = {
            "symbol": "RSRUSDT",
            "price": "1",
        }
        http.responses["GET", "/fapi/v1/premiumIndex"] = {
            "symbol": "RSRUSDT",
            "markPrice": "1",
        }
    return composite(sdk, http, clock=lambda: cutoff), sdk, http


def plan_from_publication(stage, published, *, code="RSR"):
    directory, projection, selection, info = published
    evidence = directory.parents[1]
    cutoff = instant(info["cutoff"])
    broker, sdk, http = planning_broker(code, cutoff)
    report, facts = produce(projection, selection, info, evidence, broker, cutoff)
    scheduled = session() | {"date": info["report_date"]}
    plan = PaperEntry(stage / "paper.sqlite", broker, scheduled).plan(
        report,
        facts,
        now=cutoff,
    )
    assert not sdk.writes
    assert all(method == "GET" for method, *_ in http.calls)
    return plan


def run_replay(stage, monkeypatch):
    from trend_v3.kelly_paper_source import FrozenReport

    home = stage / "replay-home"
    home.mkdir(mode=0o700)
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
    host = make_scheduled_host(stage / "collector", monkeypatch)
    capture_dec22_tree(host)
    capture = build_capture(host, stage / "capture")
    publication = publish_capture(stage / "publisher", capture)
    directory, projection, selection, info = publication
    evidence = directory.parents[1]
    rows = retained_bridge(projection, selection, info, evidence, for_paper=True)
    [rsr] = rows
    assert (rsr["identity"], rsr["state"], rsr["report_action"]) == (
        "RSR",
        "qualified",
        "first_observation",
    ), (rsr["state"], rsr["missing_fields"], rsr.get("parent_entry_gap"))
    assert rsr["facts"]["display_events"]["value"] == ["凉转寒"]
    assert positive_codes(directory) == ["RSR"]
    assert not {"XPL", "ZETA", "O"} & {
        item["instrument_id"]
        for group in projection["short"] + projection["long"]
        for item in group["direct"]
    }
    source = f"{DAY}/{info['revision']}/class-snapshots.json"
    assert len(rsr["sources"]) == 1
    assert rsr["sources"][0]["path"] == source
    assert (
        rsr["sources"][0]["sha256"]
        == sha256((evidence / source).read_bytes()).hexdigest()
    )
    plan = plan_from_publication(stage, publication)
    [line] = plan["lines"]
    assert (line["code"], line["direction"]) == ("CC.RSRUSDT", "short")
    assert plan_opening_strengths_verified(
        projection,
        selection,
        rows,
        plan,
        evidence,
        info,
    )
    cutoff = instant(info["cutoff"])
    assert (
        previous_close_gap(
            projection,
            rsr,
            evidence,
            opens_at=cutoff + timedelta(minutes=1),
        )
        is None
    )
    pool = host.root / "reports/_evidence" / DAY / "pool"
    ready = wave_readiness(DAY, (projection, selection, info), cutoff, [pool])
    assert ready["openings_ready"]
    assert (
        "BTC" in ready["ready_classes"] and "BTC" not in ready["pending_drill_classes"]
    )
    frozen = FrozenReport(projection, selection, info)
    assert _opening_label(frozen, line, evidence) == ("BTC", rsr["name"], "RSR")
    assert original_signal_consistent(frozen, line, evidence)
    return {
        "report_date": info["report_date"],
        "revision": info["revision"],
        "qualified": [rsr["identity"]],
        "report_action": rsr["report_action"],
        "display_events": rsr["facts"]["display_events"]["value"],
        "opening_group": rsr["group"],
        "openings": [line["code"]],
        "excluded": ["XPL", "ZETA", "O"],
        "retained_bridge": "verified",
        "opening_strengths": "verified",
        "previous_close_clock": "verified",
        "ready": ready["ready_classes"],
        "kelly_and_exit_origin": "verified",
    }


@pytest.fixture
def capture_host(tmp_path, monkeypatch):
    return make_scheduled_host(tmp_path / "collector", monkeypatch)


def test_marked_btc_freezes_qualified_card_and_page_strength(tmp_path, capture_host):
    start(capture_host)
    assert submit(
        capture_host,
        "BTC",
        [
            instrument("RSR", 20, strength=97, signals=["凉转寒", "下行开始"]),
            instrument("ETH", 7, strength=99),
        ],
    )["complete"]
    capture = build_capture(capture_host, tmp_path / "capture")
    directory, report, selection, info = publish_capture(
        tmp_path / "publisher", capture
    )
    rows = selection["daily_bridge"]["observations"]
    assert [(row["identity"], row["state"]) for row in rows] == [
        ("ETH", "qualified"),
        ("RSR", "qualified"),
    ]
    rsr = rows[1]
    assert rsr["class_source"] == "daily_class_json"
    assert rsr["class_page_evidence"]["class_page_strength"] == 20
    assert rsr["class_page_evidence"]["state"] == "verified"
    assert rsr["class_page_evidence"]["version"]
    assert (rsr["target_day"], rsr["actual_day"], rsr["currency"]) == (
        BASIS,
        BASIS,
        "USD",
    )
    assert value(rsr, "membership") is True
    assert value(rsr, "current") == "寒"
    assert value(rsr, "labels") == ["凉转寒", "下行开始"]
    assert value(rsr, "eligibility") is True
    assert "#$.classes.BTC.assets[" in rsr["facts"]["labels"]["source"]
    assert sort_key(rows[0]) < sort_key(rows[1])
    assert positive_codes(directory) == ["ETH", "RSR"]
    assert retained_bridge(report, selection, info, directory.parents[1]) == rows


@pytest.mark.parametrize("code", ["RSR", "BTC"])
def test_btc_publisher_calendar_turns_collected_hit_into_paper_plan(
    tmp_path, capture_host, code,
):
    start(capture_host, calendar=False, board_applicability=False)
    if code == "BTC":
        listing = instrument("BTC", 9, hit=False, section="BTC")
        result = submit(
            capture_host, "BTC", [listing],
            self_row=btc_self(signals=["凉转寒"], temperature="寒"),
        )
    else:
        result = submit(capture_host, "BTC", [instrument("RSR", 20)])
    assert result["complete"]
    saved = snapshot(capture_host)
    assert saved["assets"] == []
    assert len(saved["observations"]) == 1
    [read_only] = saved["observations"]
    assert (read_only["code"], read_only["channel"], read_only["reason"]) == (
        code, "read_only", "unverified_market_calendar_read_only",
    )
    cutoff = instant(time("09:40"))
    calendar = _calendar(DAY, {}, instant(time("09:39")), cutoff)
    capture = build_capture(capture_host, tmp_path / "capture", calendar=calendar)
    publication = publish_capture(tmp_path / "publisher", capture)
    directory, projection, selection, info = publication
    [row] = selection["daily_bridge"]["observations"]
    assert row["class_source"] == "daily_class_json"
    assert value(row, "membership") is True
    assert value(row, "labels") == ["凉转寒"]
    assert value(row, "eligibility") is True
    assert row["report_contract_policy_applied"] is True
    assert row["state"] == "qualified" and row["report_action"] == "first_observation"
    assert positive_codes(directory) == [code]
    plan = plan_from_publication(tmp_path, publication, code=code)
    [line] = plan["lines"]
    assert (line["code"], line["direction"]) == (f"CC.{code}USDT", "short")
    pool = capture_host.root / "reports/_evidence" / DAY / "pool"
    ready = wave_readiness(DAY, (projection, selection, info), cutoff, [pool])
    assert ready["openings_ready"]
    assert "BTC" in ready["ready_classes"]
    assert "BTC" not in ready["pending_drill_classes"]


def test_btc_without_calendar_stays_read_only_with_contract_route(
    tmp_path, capture_host,
):
    start(capture_host, calendar=False)
    assert submit(capture_host, "BTC", [instrument("RSR", 20)])["complete"]
    capture = build_capture(capture_host, tmp_path / "capture")
    publication = publish_capture(tmp_path / "publisher", capture)
    directory, _, selection, _ = publication
    [row] = selection["daily_bridge"]["observations"]
    assert row["class_source"] == "daily_class_json"
    assert value(row, "membership") is True
    assert value(row, "labels") == ["凉转寒"]
    assert value(row, "eligibility") is False
    assert row["report_contract_policy_applied"] is True
    assert row["state"] == "rejected" and row["report_action"] == "none"
    assert positive_codes(directory) == []
    assert plan_from_publication(tmp_path, publication)["lines"] == []


@pytest.mark.parametrize("group_name", ["Other crypto", "BTC"])
def test_old_card_keeps_exact_page_evidence_and_contract_short_policy(group_name):
    row = dict(
        group=group_name,
        code="ETH",
        name="ETH",
        identity="ETH",
        market="CRYPTO",
        instrument_type="crypto",
        currency="USD",
        direction="short",
        target_day=BASIS,
        actual_day=BASIS,
        report_date=DAY,
        version="v01",
        facts={},
    )
    receipt = dict(
        state="verified",
        source="fixture",
        identity="ETH",
        group=group_name,
        market="CRYPTO",
        instrument_type="crypto",
        version="v01",
        scope_date=DAY,
        data_date=BASIS,
    )
    row["facts"].update(
        membership=receipt | {"value": True},
        current=receipt | {"value": "寒"},
        labels=receipt | {"value": ["凉转寒"]},
        eligibility=receipt
        | {"value": False, "eligibility_scope": "spot_shortability"},
    )
    row["observation_route"] = receipt | {
        "policy": "private-contract-short-observation/v1",
        "mode": "contract_short",
        "state": "authorized",
    }
    sources = Sources()
    record = receipt | {
        "code": "ETH",
        "direction": "short",
        "report_date": DAY,
        "class_page_version": "v2",
        "class_page_strength": 20,
        "class_page_position": 1,
    }
    sources.page_visual.append(
        (
            {"schema": "private-visual-observations/v1", "records": [record]},
            "fixture-scores.json",
        )
    )
    attach_class_page_evidence([row], sources)
    qualified = adjudicate(row)
    assert "class_source" not in qualified and qualified["state"] == "qualified"
    assert qualified["report_contract_policy_applied"]
    assert qualified["class_page_evidence"]["source"] == "fixture"
    assert value(qualified, "eligibility") is False
    row["facts"]["eligibility"]["eligibility_scope"] = "report_policy"
    assert adjudicate(row)["state"] == "rejected"
    attach_class_page_evidence([row], Sources())
    assert row["class_page_evidence"] is None
    assert "class_page_strength" in adjudicate(row)["missing_fields"]


def test_live_shaped_tree_freezes_and_replays_to_opener(tmp_path, monkeypatch):
    result = run_replay(tmp_path, monkeypatch)
    assert result["qualified"] == ["RSR"] and result["openings"] == ["CC.RSRUSDT"]


@pytest.mark.parametrize(
    ("case", "coverage"),
    [
        pytest.param("complete", "complete", id="complete"),
        pytest.param("header-refresh", "complete", id="header-refresh"),
        pytest.param("partial", "pending", id="partial"),
        pytest.param("advance-partial", "pending", id="advance-partial"),
        pytest.param("drift", None, id="drift"),
        pytest.param("row-gone", "complete", id="row-gone"),
        pytest.param("advance-complete", "complete", id="advance-complete"),
    ],
)
def test_frozen_us_class_reaches_paper_plan(tmp_path, capsys, case, coverage):
    from publish_report import main
    from test_daily_class_json import hourly_command
    from test_daily_tab_schedule import group, member, membership

    day, basis = "2026-12-15", "2026-12-14"
    reports, run = hourly_command(tmp_path / "collector", day, basis)
    evidence = reports / "_evidence"
    name = "US equity fixture"
    advanced = case.startswith("advance-")
    data_day = "2026-12-11" if advanced else basis
    parent = group(name, market="US", data_date=data_day, strength=85,
                   temperature="热", version="v2")
    stamp = f"{basis}T17:30+08:00"
    reading = board(f"{basis}T17:31", stamp, [parent])
    reading.pop("applicability")
    run("board", reading)
    stock = member("ABC", instrument_type="stock", data_date=data_day,
                   signals=["温转热"], detail_source="fixture/ABC/detail",
                   currency="USD") | {"code": "ABC"}
    run("members", membership(name, f"{basis}T17:32", [stock],
                             complete=case != "partial", page_timestamp=stamp,
                             class_version="v2"))

    next_stamp = f"{basis}T18:30+08:00"
    later = {
        "header-refresh": parent,
        "drift": parent | {"strength": 50},
        "row-gone": parent | {"name": "Neutral fixture", "strength": 50},
    }.get(case)
    if advanced:
        later = parent | {"row_date": basis, "version": "v3"}
    if later is not None:
        reading = board(f"{basis}T18:31", next_stamp, [later])
        reading.pop("applicability")
        run("board", reading, hour="18")
    if advanced:
        run("members", membership(name, f"{basis}T18:32",
                                 [stock | {"data_date": basis}],
                                 complete=case == "advance-complete",
                                 page_timestamp=next_stamp, class_version="v3"),
            hour="18")
    pool_path = evidence / day / "pool"
    scans = load_daily_pool(pool_path, day)["member_observations"]
    assert [scan["complete"] for scan in scans] == [False] * (2 if advanced else 1)

    calendar = builtin_applicability(day)
    targets = {market: date for market, date in calendar["targets"].items() if date}
    capture = build_report_inputs(
        reports, evidence, tmp_path / "capture", day=day,
        cutoff=f"{basis}T18:40:00+08:00", launch="f" * 32,
        launched_at=f"{basis}T16:00:00+08:00", revision="v01", release=RELEASE,
        source_release=SOURCE_RELEASE, calendar={
            "targets": targets,
            "target_evidence": {
                market: calendar["target_evidence"][market]
                | {"acquired_at": f"{basis}T17:39:00+08:00"}
                for market in targets
            },
        },
    )
    visual = "component-observations.json"
    root = tmp_path / "publisher"
    args = [
        str(root), str(capture), "--release", RELEASE,
        "--source-release", SOURCE_RELEASE,
    ]
    if (capture / visual).is_file():
        args.extend(("--visual", visual))
    main(args)
    info = json.loads(capsys.readouterr().out)
    directory = root / "reports/_evidence" / day / info["revision"]
    report = json.loads((directory / "reader-projection.json").read_bytes())
    selection = json.loads((directory / "selection-evidence.json").read_bytes())
    assert [item["coverage"]["state"] for item in report["long"]] == (
        [coverage] if coverage else []
    )
    readiness = wave_readiness(
        day, (report, selection, info), instant(info["cutoff"]) + timedelta(minutes=1),
        [pool_path],
    )
    complete = coverage == "complete"
    if coverage:
        assert (name in readiness["ready_classes"]) is complete, readiness
        assert (name in readiness["pending_drill_classes"]) is (coverage == "pending")
    now = instant(f"{day}T09:00:00+08:00")
    sdk = PlanningOpenD()
    sdk.snapshot_time = f"{basis} 16:00:00"
    broker = composite(sdk, demo_http())
    evidence = directory.parents[1]
    projection, facts = produce(report, selection, info, evidence, broker, now)
    entry = PaperEntry(tmp_path / "paper.sqlite", broker, session() | {"date": day})
    eligible = limit_wave_candidates(projection, facts, readiness)
    plan = entry.plan(eligible, facts, now=now)
    assert [line["code"] for line in plan["lines"]] == (
        ["US.ABC"] if complete else []
    ), plan["skipped"]
    awaiting = [
        row["code"] for row in plan["observations"]
        if row["state"] == "awaiting_approval"
    ]
    assert awaiting == (["ABC"] if complete else [])
    assert not sdk.writes


@pytest.mark.parametrize(
    "complete", [True, False], ids=["all-sections", "unreported-group"],
)
def test_threshold_section_scan_reaches_opening_plan(tmp_path, capsys, complete):
    from publish_report import main
    from test_daily_class_json import hourly_command
    from test_daily_tab_schedule import group, member, membership

    day, basis, name = "2026-12-24", "2026-12-23", "Synthetic mixed-market class"
    home = tmp_path / "collector"
    reports, run = hourly_command(home, day, day)
    # Keep the launch timestamp on the preceding day while collecting in today's slot.
    hourly_command(home, day, basis)
    parent = group(name, market=None, data_date=basis, strength=83, temperature="温")
    reading = board(f"{day}T08:33", f"{day}T07:30+08:00", [parent])
    reading.pop("applicability", None)
    assert run("board", reading, hour="08", options=("--builtin-calendars",))[
        "candidates"
    ] == [name]

    # Positions 29 and 30 straddle 80. The second section ties at 80.
    a_rows = [
        member(
            f"0099{i:02}.SZ", name=f"Synthetic A row {i}",
            data_date=basis, strength=score, market="CN", instrument_type="stock",
            temperature="热", signals=["温转热"] if i in (1, 29, 30) else [],
            source="fixture/a-rows", detail_source="fixture/a-detail",
            section_group="A股",
        ) | {"code": f"0099{i:02}.SZ"}
        for i, score in enumerate((92, *(85,) * 27, 80, 79), 1)
    ]
    hk_rows = [
        member(
            code, name=f"Synthetic HK row {i}",
            data_date=basis, strength=score, market="HK", instrument_type="stock",
            temperature="热", signals=["温转热"] if i == 0 else [],
            source="fixture/hk-rows", detail_source="fixture/hk-detail",
            section_group="港股",
        ) | {"code": code}
        for i, (code, score) in enumerate((("00000", 80), ("99999", 79)))
    ]
    sections = [{"name": "A股", "count": 136}, {"name": "港股", "count": 14}]
    scan = run("members", membership(
        name, f"{day}T08:40", a_rows + (hk_rows if complete else []), complete=False,
        page_timestamp=f"{day}T07:30+08:00", subpool_directory=False,
        member_count=150 if complete else 136,
        section_groups=sections if complete else sections[:1],
        section_index={
            "source": "fixture/index",
            "groups": [{"name": name, "count": 1}, *sections],
        },
    ), hour="08")
    assert scan["raw_complete"] is complete

    evidence = reports / "_evidence"
    calendar = builtin_applicability(day)
    targets = {market: date for market, date in calendar["targets"].items() if date}
    cutoff = f"{day}T08:50:00+08:00"
    capture = build_report_inputs(
        reports, evidence, tmp_path / "capture", day=day, cutoff=cutoff,
        launch="f" * 32, launched_at=f"{basis}T16:00:00+08:00", revision="v01",
        release=RELEASE, source_release=SOURCE_RELEASE, calendar={
            "targets": targets,
            "target_evidence": {
                market: calendar["target_evidence"][market]
                | {"acquired_at": f"{basis}T17:39:00+08:00"}
                for market in targets
            },
        },
    )
    root = tmp_path / "publisher"
    args = [
        str(root), str(capture), "--release", RELEASE,
        "--source-release", SOURCE_RELEASE,
    ]
    visual = "component-observations.json"
    if (capture / visual).is_file():
        args.extend(("--visual", visual))
    main(args)
    info = json.loads(capsys.readouterr().out)
    directory = root / "reports/_evidence" / day / info["revision"]
    report = json.loads((directory / "reader-projection.json").read_bytes())
    selection = json.loads((directory / "selection-evidence.json").read_bytes())
    assert [item["coverage"]["state"] for item in report["long"]] == [
        "complete" if complete else "pending",
    ]
    assert positive_codes(directory) == (
        ["009901.SZ", "009929.SZ", "00000"] if complete else []
    )
    reader = Parser((directory / "reader-original.html").read_text()).root
    watched = " ".join(block.text() for block in reader.all(cls="entry-watch"))
    assert all((code in watched) is not complete for code in ("009901.SZ", "009929.SZ"))

    now = instant(cutoff)
    readiness = wave_readiness(
        day, (report, selection, info), now, [evidence / day / "pool"],
    )
    assert readiness["ready_classes"] == ([name] if complete else [])
    assert readiness["pending_drill_classes"] == ([] if complete else [name])
    sdk = PlanningOpenD(market="HK")
    sdk.snapshot_time = f"{basis} 16:00:00"
    broker = FutuPaperBroker({"port": 11111}, sdk=sdk)
    projection, facts = produce(
        report, selection, info, directory.parents[1], broker, now,
    )
    entry = PaperEntry(tmp_path / "paper.sqlite", broker, session() | {"date": day})
    plan = entry.plan(
        limit_wave_candidates(projection, facts, readiness), facts, now=now,
    )
    assert [line["code"] for line in plan["lines"]] == (
        ["SZ.009901", "SZ.009929", "HK.00000"] if complete else []
    ), plan["skipped"]
    awaiting = [
        row["code"] for row in plan["observations"]
        if row["state"] == "awaiting_approval"
    ]
    assert awaiting == (["009901.SZ", "009929.SZ", "00000"] if complete else [])
    assert sdk.calls == sdk.quote_calls == []
    assert not sdk.writes


def test_publisher_editions_follow_committed_btc_business_changes(
    tmp_path, capture_host
):
    root = tmp_path / "publisher"
    start(capture_host)
    first = submit(capture_host, "BTC", [list_row(CAP), list_row(VOLUME)])
    assert not first["complete"]

    def publish_at(label, clock, source_revision, **options):
        capture = build_capture(
            capture_host,
            tmp_path / label,
            clock=clock,
            source_revision=source_revision,
            **options,
        )
        return publish_capture(root, capture)

    _, _, _, initial = publish_at("initial", "09:31:10", "v01")
    assert initial["revision"] == "v01"
    progress = enter(
        capture_host, first, CAP, [instrument("RSR", 20, clock="09:32")], clock="09:32"
    )
    assert not progress["complete"]
    _, _, _, pending = publish_at("progress", "09:33:00", "v02")
    assert pending["revision"] == "v01"

    new_launch(capture_host)
    resumed = new_board(capture_host, "10:01", btc_parent())
    _, _, _, switched = publish_at("new-tab", "10:02:00", "v03", launch="e" * 32)
    assert switched["revision"] == "v01"
    assert enter(
        capture_host,
        resumed,
        VOLUME,
        [],
        clock="10:03",
        page_timestamp=f"{DAY}T10:01:00+08:00",
    )["complete"]
    finished, _, _, completed = publish_at("complete", "10:04:00", "v04")
    assert completed["revision"] == "v02"
    assert positive_codes(finished) == ["RSR"]
    new_board(capture_host, "10:05", btc_parent(version="v3"))
    _, _, _, duplicate = publish_at("repeat", "10:06:00", "v05")
    assert duplicate["revision"] == "v02"

    following_day = "2026-12-23"
    capture_host.tick(f"{DAY}T16:00")
    advanced = btc_parent(data_date=DAY, row_date=DAY, version="v4")
    capture_host.skill(
        "board",
        board(f"{DAY}T16:01", f"{DAY}T15:45:00+08:00", [advanced]),
        extra=("--builtin-calendars",),
    )
    tick_visible_wechat(capture_host, f"{following_day}T09:00")
    capture_host.skill(
        "board",
        board(
            f"{following_day}T09:31",
            f"{following_day}T09:30:00+08:00",
            [advanced | {"version": "v5"}],
        ),
        extra=("--builtin-calendars",),
    )
    reports = capture_host.root / "reports"
    watermark = read_capture_watermark(reports, reports / "_evidence", following_day)
    assert watermark["completed_classes"] == []
    assert capture_host.skill(
        "members",
        reading(
            "BTC",
            [
                instrument(
                    "RSR",
                    20,
                    data_date=DAY,
                    observed_at=f"{following_day}T09:32:00+08:00",
                )
            ],
            observed_at=f"{following_day}T09:32:00+08:00",
            page_timestamp=f"{following_day}T09:30:00+08:00",
            class_version="v5",
        ),
    )["complete"]
    watermark = read_capture_watermark(reports, reports / "_evidence", following_day)
    assert watermark["completed_classes"] == ["BTC"]
    destination, _, advanced_selection, advanced_info = publish_at(
        "new-data-day",
        "09:33:00",
        "v01",
        day=following_day,
        basis=DAY,
    )
    assert advanced_info["report_date"] == following_day
    assert advanced_info["revision"] == "v01"
    [row] = advanced_selection["daily_bridge"]["observations"]
    assert (row["actual_day"], row["state"]) == (DAY, "qualified")
    assert positive_codes(destination) == ["RSR"]
    assert positive_codes(finished) == ["RSR"]


@pytest.mark.parametrize("risk", ["leveraged", "inverse_proxy"])
def test_btc_risk_flags_exclude_opening_through_private_publication(
    tmp_path, capture_host, risk
):
    start(capture_host)
    assert submit(
        capture_host,
        "BTC",
        [
            instrument("RSR", 20),
            instrument("ETH", 15, **{risk: True}),
        ],
    )["complete"]
    capture = build_capture(capture_host, tmp_path / "risk-capture")
    publication = publish_capture(tmp_path / "publisher", capture)
    directory, _, selection, _ = publication
    rows = {row["identity"]: row for row in selection["daily_bridge"]["observations"]}
    assert rows["RSR"]["state"] == "qualified"
    assert (rows["ETH"]["state"], rows["ETH"]["report_action"]) == ("rejected", "none")
    assert value(rows["ETH"], "eligibility") is False
    assert positive_codes(directory) == ["RSR"]
    plan = plan_from_publication(tmp_path, publication)
    assert [line["code"] for line in plan["lines"]] == ["CC.RSRUSDT"]
