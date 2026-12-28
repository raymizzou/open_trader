import json
import os
import select
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest
from test_daily_class_json import crypto_held_row, stock_held_row, submit_boards
from test_daily_tab_schedule import board, group
from test_paper_entry import synthetic_delivery_host
from test_report_inputs import BASIS, DAY, _stock, _submit_members
from test_report_inputs import capture_builder as capture_builder
from test_report_inputs import visual as visual
from test_wechat_probe_recovery import alert_config

from trend_v3.daily_class_store import read_capture_watermark, read_daily_json
from trend_v3.market_calendars import builtin_applicability
from trend_v3.paper_authority import read_json
from trend_v3.paper_report import atomic_private

PIN = "a" * 40
SERVICE = Path(__file__).resolve().parents[1]


def at(clock="17:40"):
    return datetime.fromisoformat(f"{BASIS}T{clock}:00+08:00")


def fixture_state(home):
    return home / ".config/trend-animals/daily-state"


@pytest.fixture
def snapshot_report_entry(tmp_path):
    service = tmp_path / "service"
    entry = service / "report_entry/generate.py"
    entry.parent.mkdir(parents=True)
    return service, entry


@pytest.fixture
def delivery_host(snapshot_report_entry, monkeypatch):
    service, _ = snapshot_report_entry
    with synthetic_delivery_host(monkeypatch) as host:
        monkeypatch.setattr(host.daily_release, "SERVICE_ROOT", service)
        yield host


@pytest.fixture
def publisher_case(capture_builder, snapshot_report_entry, monkeypatch):  # noqa: F811
    monkeypatch.syspath_prepend(str(SERVICE / "host"))
    import daily_publisher

    reports, evidence, run, _ = capture_builder
    home = reports.parents[3]
    config = fixture_state(home).parent
    release = config / "daily_release.py"
    atomic_private(release, f"PIN = '{PIN}'\n".encode())
    service, script = snapshot_report_entry
    script.write_text("""
import fcntl
import json
import sys
from pathlib import Path

root, edition = map(Path, sys.argv[4:6])
mode_file = root / "fake-mode"
mode = mode_file.read_text() if mode_file.exists() else ""
day = edition.parent.name
index = root / "reports/_evidence" / day
journal = index / "publication-pending.json"
projection = json.loads((edition / "reader-projection.json").read_text())
with (root / "publisher-calls.jsonl").open("a") as stream:
    call = {"args": sys.argv[1:], "cutoff": projection["cutoff"],
            "calendars": projection["collection"]["target_evidence"]}
    print(json.dumps(call), file=stream)
claim = (root / "fake-lock").open("a")
try:
    fcntl.flock(claim, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit("Report publication stopped: report day is locked.")
if mode == "hold":
    with (root / "ready").open("wb") as stream:
        stream.write(b"1")
    with (root / "release").open("rb") as stream:
        stream.read(1)
if mode == "locked":
    sys.exit("Report publication stopped: report day is locked.")
if mode == "unknown":
    sys.exit("Report publication stopped: "
             "pending report publication lost its predecessor.")
if mode == "interrupt":
    journal.write_text("opaque")
    sys.exit(9)
if journal.exists():
    journal.unlink()
latest = index / "latest-revision.json"
facts = {
    "calendar": projection["collection"]["target_evidence"],
    "groups": [
        [group["name"], [card["code"] for card in group["direct"]]]
        for direction in ("long", "short") for group in projection[direction]
    ],
}
held = edition / "held-exit-observations.json"
if held.exists():
    facts["held"] = [
        {key: row[key] for key in ("code", "data_date", "temperature", "labels")}
        for entry in json.loads(held.read_text())["records"]
        for row in [json.loads((edition / entry["path"]).read_text())]
    ]
fake_facts = index / "fake-facts.json"
revision = 1
if latest.exists():
    revision = int(json.loads(latest.read_text())["revision"][1:])
    previous = json.loads(fake_facts.read_text())
    revision += previous != facts
receipt = {"report_date": day, "revision": f"v{revision:02}",
           "source": {"commit": sys.argv[sys.argv.index("--release") + 1]}}
(index / receipt["revision"]).mkdir(mode=0o700, exist_ok=True)
latest.write_text(json.dumps(receipt))
latest.chmod(0o600)
(index / receipt["revision"] / "report-verification.json").write_text(
    json.dumps(receipt | {"cutoff": projection["cutoff"]})
)
(index / receipt["revision"] / "report-verification.json").chmod(0o600)
fake_facts.write_text(json.dumps(facts))
fake_facts.chmod(0o600)
(root / "reports" / f"{day}.html").write_text("local revision")
print(json.dumps(receipt))
""")

    def publish(now):
        return daily_publisher.publish_day(
            home,
            DAY,
            now,
            pin=PIN,
            service=service,
        )

    parent = group(
        "测试股票", market="CN", data_date=BASIS, temperature="热", version="v2"
    )
    return home, reports, evidence, run, publish, release, parent


def publisher_calls(reports):
    return [
        json.loads(line)
        for line in (reports.parent / "publisher-calls.jsonl").read_text().splitlines()
    ]


@pytest.mark.parametrize("entry_kind", ["file", "missing", "symlink"])
def test_publisher_runs_release_report_entry(
    publisher_case, snapshot_report_entry, monkeypatch, entry_kind,
):
    import daily_publisher

    home, reports, _, run, _, _, parent = publisher_case
    service, entry = snapshot_report_entry
    if entry_kind != "file":
        target = entry.with_name("other.py")
        entry.rename(target)
        if entry_kind == "symlink":
            entry.symlink_to(target)
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    report = reports / f"{DAY}.html"
    report.write_bytes(b"previous report")
    publish = daily_publisher._publish
    entries = []

    def observe_entry(entry, service, *args):
        entries.append((entry, service))
        return publish(entry, service, *args)

    monkeypatch.setattr(daily_publisher, "_publish", observe_entry)
    result = daily_publisher.publish_day(home, DAY, at(), pin=PIN, service=service)
    if entry_kind == "file":
        assert entries == [(entry, service)]
        assert result == {"status": "published", "revision": "v01"}
        assert publisher_calls(reports)[0]["args"][:3] == [
            "--service-dir", str(service), "publish-report",
        ]
    else:
        assert result["status"] == "failed", result
        assert entries == []
        assert report.read_bytes() == b"previous report"
        state = read_json(fixture_state(home) / f"{DAY}.publisher.json")
        assert state["revision"]["status"] == "failed"


@pytest.mark.parametrize("transition", ["unchanged", "new_release", "resume"])
def test_publisher_ignores_legacy_entry_state(
    publisher_case, snapshot_report_entry, transition,
):
    import daily_publisher

    home, reports, evidence, run, _, release, parent = publisher_case
    service, _ = snapshot_report_entry
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    mode = reports.parent / "fake-mode"
    journal = evidence / DAY / "publication-pending.json"
    if transition == "resume":
        mode.write_text("interrupt")
    first = daily_publisher.publish_day(home, DAY, at(), pin=PIN, service=service)
    assert first["status"] == ("failed" if transition == "resume" else "published")
    state_path = fixture_state(home) / f"{DAY}.publisher.json"
    state = read_json(state_path)
    state["attempt"]["private_entry"] = "d" * 40
    state["revision"]["private_entry"] = "d" * 40
    atomic_private(state_path, json.dumps(state).encode())
    if transition == "resume":
        assert journal.read_text() == "opaque"
        mode.unlink()
    pin = "c" * 40 if transition == "new_release" else PIN
    if pin != PIN:
        atomic_private(release, f"PIN = '{pin}'\n".encode())

    result = daily_publisher.publish_day(
        home, DAY, at("17:41"), pin=pin, service=service,
    )

    if transition == "unchanged":
        assert result == {"status": "unchanged"}
        assert len(publisher_calls(reports)) == 1
        return
    assert result == {"status": "published", "revision": "v01"}
    assert len(publisher_calls(reports)) == 2
    state = read_json(state_path)
    assert state["attempt"]["release"] == state["revision"]["release"] == pin
    assert "private_entry" not in state["attempt"]
    assert "private_entry" not in state["revision"]
    receipt = read_json(evidence / DAY / "v01/report-verification.json")
    assert receipt["source"]["commit"] == pin
    assert not journal.exists()


def submit_held_observation(run, clock):
    observed = at(clock).isoformat()
    row = {
        "market": "CN",
        "instrument_type": "ETF",
        "instrument_id": "510999.SH",
        "code": "510999.SH",
        "platform_id": "510999.SH",
        "data_date": BASIS,
        "updated_at": observed,
        "observed_at": observed,
        "signals": [],
        "temperature": "温",
        "source": "fixture/held",
        "frame_sha256": sha256(b"fixture/held").hexdigest(),
    }
    run("held", {"observed_at": observed, "observations": [row]}, hour=clock[:2])


def publish_before_second_class_completion(run, publish, parent):
    second = "测试乙类"
    submit_boards(run, parent, parent | {"name": second})
    _submit_members(run, parent["name"], [_stock()])
    assert publish(at("17:33")) == {"status": "published", "revision": "v01"}
    return second


@pytest.mark.parametrize("change", ["page_time", "strength_drift"])
def test_same_day_board_rescan_does_not_call_formal_entry(publisher_case, change):
    home, reports, evidence, run, publish, _, parent = publisher_case
    parent = parent | {"strength": 85}
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    assert publish(at())["revision"] == "v01"
    paths = [
        evidence / DAY / name
        for name in (
            "latest-revision.json",
            "fake-facts.json",
            "v01/report-verification.json",
        )
    ] + [reports / f"{DAY}.html"]
    original = [path.read_bytes() for path in paths]
    state_path = fixture_state(home) / f"{DAY}.publisher.json"
    prior = read_json(state_path)

    row = parent | {"strength": 86} if change == "strength_drift" else parent
    page = "17:30" if change == "strength_drift" else "18:00"
    run(
        "board",
        board(f"{BASIS}T18:01", f"{BASIS}T{page}+08:00", [row]),
        hour="18",
        options=("--builtin-calendars",),
    )
    watermark = read_capture_watermark(reports, evidence, DAY)
    expected = sha256(json.dumps(watermark, sort_keys=True).encode()).hexdigest()
    assert expected != prior["processed_watermark"]
    result = publish(at("18:02"))
    state = read_json(state_path)
    assert state["processed_watermark"] == expected
    assert publish(at("18:03")) == {"status": "unchanged"}
    assert (
        result,
        len(publisher_calls(reports)),
        state["revision"],
        [path.read_bytes() for path in paths],
    ) == (
        {"status": "unchanged_facts", "revision": "v01"},
        1,
        prior["revision"],
        original,
    )


def test_completed_lagging_class_flashing_does_not_call_formal_entry(publisher_case):
    home, reports, evidence, run, publish, _, parent = publisher_case
    name = parent["name"]
    old_date = "2026-12-11"
    parent = parent | {"row_date": old_date}
    initial = board(f"{BASIS}T17:31", f"{BASIS}T17:30+08:00", [parent])
    del initial["applicability"]
    assert run("board", initial)["candidates"] == [name]
    _submit_members(run, name, [_stock() | {"data_date": old_date}])
    assert read_capture_watermark(reports, evidence, DAY)["completed_classes"] == [name]
    assert publish(at()) == {"status": "published", "revision": "v01"}
    facts = read_json(fixture_state(home) / f"{DAY}.publisher.json")["revision"][
        "collection_facts"
    ]
    assert facts["targets"]["CN"] == BASIS
    assert facts["board"] == [[name, old_date]]
    assert facts["completed"] == [name]
    assert facts["verified"] == []

    flashing = board(f"{BASIS}T18:01", f"{BASIS}T18:00+08:00", [
        parent | {"indicator": "flashing_yellow"},
    ])
    del flashing["applicability"]
    result = run("board", flashing, hour="18")
    assert [item["reason"] for item in result["class_decisions"]] == ["updating"]
    assert (publish(at("18:02")), len(publisher_calls(reports))) == (
        {"status": "unchanged_facts", "revision": "v01"}, 1,
    )


def test_in_progress_class_evidence_does_not_call_formal_entry(publisher_case):
    _, reports, evidence, run, publish, _, parent = publisher_case
    second = publish_before_second_class_completion(run, publish, parent)
    results = []
    for minute, rows in [
        (34, [_stock("600998.SH")]),
        (36, [_stock("600998.SH"), _stock("600997.SH")]),
    ]:
        before = read_capture_watermark(reports, evidence, DAY)
        _submit_members(run, second, rows, minute, complete=False)
        after = read_capture_watermark(reports, evidence, DAY)
        assert after["watermark_seq"] > before["watermark_seq"]
        assert after["completed_classes"] == [parent["name"]]
        results.append(publish(at(f"17:{minute + 1:02d}")))
    assert (results, len(publisher_calls(reports))) == (
        [{"status": "unchanged_facts", "revision": "v01"}] * 2,
        1,
    )


@pytest.mark.parametrize("completion", ["layer1_complete", "layer2_calendar"])
def test_first_completion_of_class_calls_formal_entry(
    publisher_case, monkeypatch, completion
):
    import daily_publisher

    home, reports, evidence, run, publish, _, parent = publisher_case
    state_path = fixture_state(home) / f"{DAY}.publisher.json"
    if completion == "layer1_complete":
        name = publish_before_second_class_completion(run, publish, parent)
        _submit_members(run, name, [_stock("600998.SH")], 34, complete=False)
        publish(at("17:35"))
        rows = [_stock("600998.SH"), _stock("600997.SH")]
    else:
        name, holiday = "测试组合", "2026-12-11"
        proofs = builtin_applicability(DAY)["target_evidence"]
        days = {"CN": BASIS, "HK": holiday}
        calendar = {
            "targets": days,
            "target_evidence": {
                market: proofs[market] | {"sessions": [target]}
                for market, target in days.items()
            },
        }
        monkeypatch.setattr(
            daily_publisher, "builtin_applicability", lambda _day: calendar
        )
        reading = board(
            f"{BASIS}T17:31",
            f"{BASIS}T17:30+08:00",
            [group(name, market=None, data_date=BASIS, temperature="热", version="v2")],
        )
        del reading["applicability"]
        run("board", reading)
        assert publish(at("17:33"))["revision"] == "v01"
        rows = [_stock(), _stock("09999.HK") | {"market": "HK", "data_date": holiday}]
    prior = read_json(state_path)["revision"]
    calls_before = len(publisher_calls(reports))

    _submit_members(run, name, rows, 36)
    watermark = read_capture_watermark(reports, evidence, DAY)
    snapshot = read_daily_json(reports, evidence, DAY)["classes"][name]
    calendar_completion = completion == "layer2_calendar"
    assert snapshot["status"] == ("interrupted" if calendar_completion else "complete")
    assert (name in watermark["completed_classes"]) is not calendar_completion
    assert publish(at())["status"] == "published"
    assert len(publisher_calls(reports)) == calls_before + 1
    revision = read_json(state_path)["revision"]
    assert "collection_facts" in revision
    facts = revision["collection_facts"]
    if calendar_completion:
        previous = prior["collection_facts"]
        for field in ("board", "completed", "targets"):
            assert facts[field] == previous[field]
        assert previous["verified"] == []
        assert facts["verified"] == [["long", name]]
    else:
        assert name in facts["completed"]


@pytest.mark.parametrize("change", ["data_day", "added_class", "removed_class"])
def test_board_change_calls_formal_entry(publisher_case, change):
    _, reports, evidence, run, publish, _, parent = publisher_case
    neutral = parent | {
        "name": "测试未入选类",
        "strength": 50,
        "row_date": "2026-12-11",
    }
    initial = [parent] if change == "added_class" else [parent, neutral]
    submit_boards(run, *initial)
    _submit_members(run, parent["name"], [_stock()])
    cutoff = at("18:40")
    assert publish(cutoff)["revision"] == "v01"
    rows = [parent]
    if change != "removed_class":
        rows.append(neutral | {"row_date": BASIS} if change == "data_day" else neutral)
    run(
        "board",
        board(f"{BASIS}T18:40", f"{BASIS}T18:39+08:00", rows),
        hour="18",
        options=("--builtin-calendars",),
    )
    assert read_capture_watermark(reports, evidence, DAY)["completed_classes"] == [
        parent["name"]
    ]
    assert publish(cutoff)["status"] == "published"
    first, second = publisher_calls(reports)
    assert first["cutoff"] == second["cutoff"] == cutoff.isoformat()
    args = second["args"]
    assert args[args.index("--corrects") + 1] == "v01"


@pytest.mark.parametrize(
    "boundary",
    [
        "missing_facts",
        "failed",
        "pointer_ahead",
        "public_release",
        "pending",
        "launch",
    ],
)
def test_skip_requires_matching_published_state(
    publisher_case, snapshot_report_entry, boundary, monkeypatch,
):
    import daily_publisher
    import test_daily_class_json

    home, reports, evidence, run, publish, release, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    assert publish(at())["revision"] == "v01"
    state_path = fixture_state(home) / f"{DAY}.publisher.json"
    state = read_json(state_path)
    launch_path = fixture_state(home) / f"{DAY}.launch.json"
    owner = read_json(launch_path)
    pin = PIN
    if boundary == "missing_facts":
        state["revision"].pop("collection_facts", None)
        atomic_private(state_path, json.dumps(state).encode())
    if boundary == "failed":
        state["revision"].update(status="failed", reason="fixture failure")
        atomic_private(state_path, json.dumps(state).encode())
    if boundary == "pointer_ahead":
        pointer = evidence / DAY / "latest-revision.json"
        newer = read_json(pointer) | {"revision": "v02"}
        atomic_private(pointer, json.dumps(newer).encode())
        new_dir = evidence / DAY / "v02"
        new_dir.mkdir(mode=0o700)
        atomic_private(
            new_dir / "report-verification.json",
            json.dumps(newer | {"cutoff": at().isoformat()}).encode(),
        )
    if boundary == "public_release":
        pin = "c" * 40
        atomic_private(release, f"PIN = '{pin}'\n".encode())
    if boundary == "pending":
        (evidence / DAY / "publication-pending.json").write_text("opaque")
    if boundary == "launch":
        prior = {key: owner[key] for key in ("launch", "tab", "terminal")}
        owner = owner | {
            "launch": "e" * 32,
            "tab": "replacement-tab",
            "terminal": "t2",
            "created_ms": int(at().timestamp() * 1000),
            "prior_launches": [
                prior | {"session": None, "replaced_at": at().isoformat()}
            ],
        }
        atomic_private(launch_path, json.dumps(owner).encode())
        monkeypatch.setattr(test_daily_class_json, "NEW", owner["launch"])

    before = read_capture_watermark(reports, evidence, DAY)
    submit_held_observation(run, "17:41")
    assert (
        read_capture_watermark(reports, evidence, DAY)["watermark_seq"]
        > before["watermark_seq"]
    )
    service, _ = snapshot_report_entry
    result = daily_publisher.publish_day(
        home, DAY, at("17:42"), pin=pin, service=service,
    )
    assert (result["status"], len(publisher_calls(reports))) == ("published", 2)
    assert result["revision"] == ("v02" if boundary == "pointer_ahead" else "v01")
    revision = read_json(state_path)["revision"]
    assert "collection_facts" in revision
    assert revision["launch"] == owner["launch"]


def test_held_observation_does_not_call_formal_entry(publisher_case):
    _, reports, evidence, run, publish, _, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    assert publish(at())["revision"] == "v01"
    before = read_capture_watermark(reports, evidence, DAY)
    submit_held_observation(run, "17:41")
    assert (
        read_capture_watermark(reports, evidence, DAY)["held_revision"]
        == before["held_revision"] + 1
    )
    result = publish(at("17:42"))
    assert (result, len(publisher_calls(reports))) == (
        {"status": "unchanged_facts", "revision": "v01"},
        1,
    )


def test_only_accepted_new_crypto_held_facts_trigger_publication(publisher_case):
    _, reports, evidence, run, publish, _, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    assert publish(at())["revision"] == "v01"

    def morning(minute):
        return datetime.fromisoformat(f"{DAY}T08:{minute:02}:00+08:00")

    def submit(symbol, minute, **changes):
        observed = morning(minute).isoformat()
        row = crypto_held_row(symbol, observed) | changes
        return run("held", {"observed_at": observed, "observations": [row]},
                   hour="08", slot_day=DAY)

    previous = read_capture_watermark(reports, evidence, DAY)
    with pytest.raises(AssertionError, match="invalid crypto held observation"):
        submit("SOL", 3, data_date="2026-12-13")
    assert read_capture_watermark(reports, evidence, DAY) == previous
    assert publish(morning(4)) == {"status": "unchanged"}
    assert submit("SOL", 5)["status"] == "updated"
    assert publish(morning(6)) == {"status": "published", "revision": "v02"}
    assert submit("SOL", 7)["status"] == "updated"
    assert publish(morning(8)) == {"status": "unchanged_facts", "revision": "v02"}
    assert len(publisher_calls(reports)) == 2


def test_new_stock_held_facts_publish_and_equivalent_reading_does_not(publisher_case):
    _, reports, _, run, publish, _, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    assert publish(at())["revision"] == "v01"

    def morning(minute):
        return datetime.fromisoformat(f"{DAY}T08:{minute:02}:00+08:00")

    def submit(minute, temperature):
        observed = morning(minute).isoformat()
        row = stock_held_row(observed) | {"temperature": temperature}
        return run("held", {"observed_at": observed, "observations": [row]},
                   hour="08", slot_day=DAY)

    assert submit(3, "热")["status"] == "updated"
    assert publish(morning(4)) == {"status": "published", "revision": "v02"}
    assert submit(5, "平")["status"] == "updated"
    assert publish(morning(6)) == {"status": "published", "revision": "v03"}
    assert submit(7, "平")["status"] == "updated"
    assert publish(morning(8)) == {"status": "unchanged_facts", "revision": "v03"}
    assert len(publisher_calls(reports)) == 3


def test_unchanged_facts_still_retries_same_revision_delivery(
    publisher_case,
    monkeypatch,
    delivery_host,  # noqa: F811
):
    home, reports, evidence, run, _, _, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    next_reader = reports / f"{DAY}.html"
    deliveries = []
    monkeypatch.setattr(delivery_host, "PIN", PIN)

    def deliver(_home, day, _launch, deadline, *, bounded):
        assert bounded and deadline > 0
        assert next_reader.is_file()
        if day == DAY:
            deliveries.append(day)
            if len(deliveries) == 1:
                raise ConnectionError("offline")
        return {"day": day, "uploaded": True, "publisher_display": "verified"}

    monkeypatch.setattr(delivery_host, "_boot_delivery", deliver)
    results, _ = delivery_host.boot_sync(home, at("19:00"), bounded=True)
    assert results[-1]["publication"] == {"status": "published", "revision": "v01"}
    state_path = fixture_state(home) / f"{DAY}.publisher.json"
    first_state = read_json(state_path)
    assert first_state["icloud"]["status"] == "pending"
    first_dirs = sorted((evidence / DAY).glob("v*"))
    submit_held_observation(run, "19:01")
    results, _ = delivery_host.boot_sync(home, at("19:02"), bounded=True)
    assert results[-1]["uploaded"] is True
    state = read_json(state_path)
    assert state["processed_watermark"] != first_state["processed_watermark"]
    assert state["display"]["status"] == "verified"
    assert state["icloud"]["status"] == "uploaded"
    assert deliveries == [DAY, DAY]
    assert sorted((evidence / DAY).glob("v*")) == first_dirs
    assert (results[-1]["publication"], len(publisher_calls(reports))) == (
        {"status": "unchanged_facts", "revision": "v01"},
        1,
    )


def test_publishes_committed_capture_after_original_tab_exits(publisher_case):
    home, reports, _, run, publish, _, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    result = publish(at("18:40"))
    assert result["status"] == "published"
    assert (reports / f"{DAY}.html").read_text() == "local revision"
    [call] = (reports.parent / "publisher-calls.jsonl").read_text().splitlines()
    request = json.loads(call)
    assert request["cutoff"] == at("18:40").isoformat()
    assert request["args"][request["args"].index("--release") + 1] == PIN
    assert request["args"][request["args"].index("--source-release") + 1] == PIN
    assert request["args"][-2:] == ["--visual", "component-observations.json"]
    state = fixture_state(home) / f"{DAY}.publisher.json"
    assert state.stat().st_mode & 0o777 == 0o600
    assert read_json(state)["revision"]["status"] == "published"
    assert publish(at("19:00"))["status"] == "unchanged"
    assert len((reports.parent / "publisher-calls.jsonl").read_text().splitlines()) == 1


def test_retry_after_local_commit_reuses_calendar_and_revision(
    publisher_case, monkeypatch
):
    import daily_publisher
    from test_daily_tab_schedule import board

    home, reports, _, run, publish, _, parent = publisher_case
    reading = board(f"{BASIS}T17:31", f"{BASIS}T17:30+08:00", [parent])
    del reading["applicability"]
    run("board", reading)
    _submit_members(run, parent["name"], [_stock()])
    save = daily_publisher._save

    def crash(home, day, state):
        if state["processed_watermark"]:
            raise SystemExit(87)
        save(home, day, state)

    with monkeypatch.context() as stopped, pytest.raises(SystemExit, match="87"):
        stopped.setattr(daily_publisher, "_save", crash)
        publish(at())
    state = read_json(fixture_state(home) / f"{DAY}.publisher.json")
    assert state["processed_watermark"] is None
    assert state["calendar"]["target_evidence"]["CN"]["acquired_at"] == at().isoformat()
    assert (reports / f"{DAY}.html").exists()
    assert publish(at("17:42"))["revision"] == "v01"
    first, retry = map(
        json.loads, (reports.parent / "publisher-calls.jsonl").read_text().splitlines()
    )
    assert first["cutoff"] != retry["cutoff"]
    assert first["calendars"] == retry["calendars"]
    assert first["calendars"]["CN"]["acquired_at"] == at().isoformat()
    assert len(list((reports / "_evidence" / DAY).glob("v*"))) == 1


@pytest.mark.parametrize("unverified", [False, True], ids=["recovers", "blocks"])
def test_formal_entry_owns_interrupted_recovery(publisher_case, unverified):
    _, reports, evidence, run, publish, _, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    mode = reports.parent / "fake-mode"
    mode.write_text("interrupt")
    assert publish(at())["status"] == "failed"
    journal = evidence / DAY / "publication-pending.json"
    assert journal.read_text() == "opaque"
    mode.write_text("unknown" if unverified else "")
    assert publish(at("17:41"))["status"] == ("blocked" if unverified else "published")
    if unverified:
        assert journal.read_text() == "opaque"
        assert publish(at("17:42"))["status"] == "blocked"
        assert not (reports / f"{DAY}.html").exists()
    else:
        assert not journal.exists()
        assert (reports / f"{DAY}.html").exists()
    assert len((reports.parent / "publisher-calls.jsonl").read_text().splitlines()) == 2


@pytest.mark.parametrize(
    "problem", ["superseded", "entry_missing", "switch_after_build", "bad_capture"]
)
def test_failed_preflight_never_invokes_formal_entry(
    publisher_case, snapshot_report_entry, monkeypatch, problem,
):
    import daily_publisher

    home, reports, _, run, publish, config, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    build = daily_publisher._build
    old_report = reports / f"{DAY}.html"
    old_report.write_text("existing report")

    def change_pin():
        config.write_text(f'PIN = "{"b" * 40}"\n')

    def candidate(*args, **kwargs):
        if problem == "bad_capture":
            raise ValueError("not a verified capture")
        edition = build(*args, **kwargs)
        change_pin()
        return edition

    if problem == "superseded":
        change_pin()
    elif problem == "entry_missing":
        _, entry = snapshot_report_entry
        entry.unlink()
    else:
        monkeypatch.setattr(daily_publisher, "_build", candidate)
    expected = "release_changed" if problem == "switch_after_build" else "failed"
    assert publish(at())["status"] == expected
    assert not (reports.parent / "publisher-calls.jsonl").exists()
    assert old_report.read_text() == "existing report"
    if expected == "failed":
        state = read_json(fixture_state(home) / f"{DAY}.publisher.json")
        assert state["revision"]["status"] == "failed"


def test_staged_pool_without_watermark_is_never_published(publisher_case):
    from trend_v3.collection_recovery import write_pool_record

    _, reports, evidence, _, publish, _, _ = publisher_case
    (evidence / DAY).mkdir(mode=0o700, parents=True)
    write_pool_record(
        evidence / DAY / "pool",
        DAY,
        "board_observations",
        {
            "observed_at": f"{BASIS}T17:32+08:00",
            "page_timestamp": f"{BASIS}T17:30+08:00",
            "complete": False,
        },
    )
    assert publish(at())["status"] == "no_capture"
    assert not (reports.parent / "publisher-calls.jsonl").exists()


def test_concurrent_publishers_leave_single_formal_edition(publisher_case):
    _, reports, evidence, run, publish, _, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    root = reports.parent
    (root / "fake-mode").write_text("hold")
    for name in ("ready", "release"):
        os.mkfifo(root / name, mode=0o600)
    ready, release = (os.open(root / name, os.O_RDWR) for name in ("ready", "release"))
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(publish, at())
            try:
                assert select.select([ready], [], [], 8)[0] == [ready]
                assert os.read(ready, 1) == b"1"
                assert publish(at())["status"] == "locked"
            finally:
                os.write(release, b"1")
            assert first.result(timeout=8)["revision"] == "v01"
    finally:
        os.close(ready)
        os.close(release)
    assert len(list((evidence / DAY).glob("v*"))) == 1


def test_tail_capture_is_published_with_cutoff_before_1600(publisher_case):
    from test_collection_recovery import NEW, private
    from test_daily_tab_schedule import (
        board,
        register_fixture_frames,
        run_hourly_fixture,
    )

    home, reports, evidence, run, publish, _, parent = publisher_case
    submit_boards(run, parent)
    slot = f"{DAY}T15:00+08:00"
    command = [
        sys.executable,
        str(SERVICE / ".agents/skills/trend-v3-daily-report/hourly_visual.py"),
        "--state",
        str(evidence / ".hourly-visual.json"),
        "--slot",
        slot,
        "--day",
        DAY,
        "--launch",
        NEW,
    ]
    private(
        fixture_state(home) / "scheduled-slot.json",
        {"day": DAY, "launch": NEW, "slot": slot, "mode": "normal"},
    )
    reading = board(f"{DAY}T15:59", f"{DAY}T15:58+08:00", [parent])
    observed = reading["observed_at"]
    payload = register_fixture_frames(home, command, reading, observed)
    path = private(home / "tail-board.json", payload)
    capture = run_hourly_fixture(
        home,
        [*command, "--builtin-calendars", "board", path],
        observed,
    )
    assert capture.returncode == 0, capture.stderr
    result = publish(datetime.fromisoformat(f"{DAY}T16:10+08:00"))
    assert result["status"] == "published"
    [call] = map(
        json.loads, (reports.parent / "publisher-calls.jsonl").read_text().splitlines()
    )
    assert call["cutoff"] == f"{DAY}T15:59:59.999999+08:00"
    assert Path(call["args"][4]).parent.name == DAY


def test_latest_watermark_supersedes_backlog_and_publishes_withdrawal(publisher_case):
    from test_daily_tab_schedule import board

    _, reports, _, run, publish, _, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    assert publish(at())["revision"] == "v01"
    for hour, name in (("18", "中间版"), ("19", "最终版")):
        row = parent | {"name": name}
        run(
            "board",
            board(f"{BASIS}T{hour}:01", f"{BASIS}T{hour}:00+08:00", [row]),
            hour=hour,
            options=("--builtin-calendars",),
        )
    assert publish(at("19:40"))["revision"] == "v02"
    assert publish(at("20:40"))["status"] == "unchanged"
    assert len((reports.parent / "publisher-calls.jsonl").read_text().splitlines()) == 2
    facts = read_json(reports / "_evidence" / DAY / "fake-facts.json")
    assert facts["groups"] == [["最终版", []]]


@pytest.mark.parametrize("error", ["offline", "dataless", "hung"])
def test_boot_publishes_next_day_before_cloud_and_retries_only_delivery(
    publisher_case,
    monkeypatch,
    delivery_host,  # noqa: F811
    error,
):
    home, reports, _, run, _, _, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    next_reader = reports / f"{DAY}.html"
    assert not next_reader.exists()
    deliveries = []
    monkeypatch.setattr(delivery_host, "PIN", PIN)

    def deliver(_home, day, _launch, deadline, *, bounded):
        assert bounded and deadline > 0
        assert next_reader.is_file()
        if day == DAY:
            deliveries.append(day)
            if len(deliveries) == 1:
                if error == "hung":
                    raise subprocess.TimeoutExpired("fake sync", 12)
                if error == "dataless":
                    raise delivery_host.CloudDatalessError("cold file")
                raise ConnectionError("offline")
        return {"day": day, "uploaded": True, "publisher_display": "verified"}

    monkeypatch.setattr(delivery_host, "_boot_delivery", deliver)
    results, _ = delivery_host.boot_sync(home, at("19:00"), bounded=True)
    assert results[-1]["publication"]["status"] == "published"
    state_path = fixture_state(home) / f"{DAY}.publisher.json"
    state = read_json(state_path)
    assert state["icloud"]["status"] == "pending"
    assert state["processed_watermark"]
    results, _ = delivery_host.boot_sync(home, at("19:01"), bounded=True)
    assert results[-1]["publication"]["status"] == "unchanged"
    assert results[-1]["uploaded"] is True
    state = read_json(state_path)
    assert state["display"]["status"] == "verified"
    assert state["icloud"]["status"] == "uploaded"
    assert deliveries == [DAY, DAY]
    assert len((reports.parent / "publisher-calls.jsonl").read_text().splitlines()) == 1


def test_boot_removes_only_stale_publisher_directories(
    publisher_case, monkeypatch, delivery_host,  # noqa: F811
):
    import daily_publisher

    home, reports, *_ = publisher_case
    now = at()
    reports.mkdir(parents=True, exist_ok=True)
    for name, age in (
        (".publisher-stale", 601), (".publisher-active", 599),
        (".publisher-boundary", 600), (".publisher-denied", 601),
        (".other-stale", 601),
    ):
        path = reports / name
        path.mkdir()
        timestamp = now.timestamp() - age
        os.utime(path, (timestamp, timestamp))
    (reports / ".publisher-link").symlink_to(reports / ".other-stale")
    (reports / ".publisher-file").touch()
    rmtree = daily_publisher.shutil.rmtree

    def remove(path):
        if path.name == ".publisher-denied":
            raise PermissionError(path)
        return rmtree(path)

    monkeypatch.setattr(daily_publisher.shutil, "rmtree", remove)
    delivery_host.boot_sync(home, now)
    assert not (reports / ".publisher-stale").exists()
    assert all(
        (reports / name).exists() for name in (
            ".publisher-active", ".publisher-boundary", ".publisher-denied",
            ".other-stale", ".publisher-file",
        )
    )
    assert (reports / ".publisher-link").is_symlink()


def test_boot_alert_precedes_cloud_and_unknown_is_not_replayed(
    publisher_case, monkeypatch, delivery_host,  # noqa: F811
):
    import daily_wechat_probe

    home, reports, _, run, _, _, parent = publisher_case
    submit_boards(run, parent)
    (reports.parent / "fake-mode").write_text("interrupt")
    monkeypatch.setattr(delivery_host, "PIN", PIN)
    calls = []

    def deliver(_home, day, _launch, _deadline, *, bounded):
        assert bounded
        calls.append(day)
        return {"day": day, "uploaded": False}

    def send(_home, _incident, _alert):
        assert calls == [BASIS, DAY]
        calls.append("notify")
        return "unknown", "timed out"

    monkeypatch.setattr(delivery_host, "_boot_delivery", deliver)
    monkeypatch.setattr(daily_wechat_probe, "send_configured_alert", send)
    delivery_host.boot_sync(home, at("18:00"), bounded=True)
    assert calls == [BASIS, DAY]
    (reports.parent / "fake-mode").write_text("unknown")
    delivery_host.boot_sync(home, at("18:01"), bounded=True)
    delivery_host.boot_sync(home, at("18:02"), bounded=True)
    assert calls == [BASIS, DAY, "notify", BASIS, DAY, BASIS, DAY]
    state = read_json(fixture_state(home) / f"{DAY}.publisher.json")
    assert state["alerts"]["formal publication recovery is unverified"] == {
        "status": "unknown", "error": "timed out",
        "attempted_at": at("18:01").isoformat(),
    }


def test_boot_reserves_alert_time_before_cloud_timeout(
    publisher_case, monkeypatch, delivery_host,  # noqa: F811
):
    import daily_publisher as publisher
    import daily_wechat_probe as probe

    from trend_v3 import paper_authority

    home, *_ = publisher_case
    failure = {"status": "failed", "reason": "timeout: /private/CN.600999"}
    script, payload = home / "offline-command", home / "command-input"
    script.write_text(f'#!/bin/sh\n/bin/cat > "{payload}"\n')
    script.chmod(0o700)
    alert_config(home, {"type": "command", "path": str(script)})
    start = clock = 100
    monkeypatch.setattr(delivery_host, "PIN", PIN)
    monkeypatch.setattr(publisher, "monotonic", lambda: clock)
    monkeypatch.setattr(delivery_host, "monotonic", lambda: clock)
    publisher.notify_publication_failure(home, BASIS, failure, at(), 145)
    monkeypatch.setattr(paper_authority, "scheduled_launch", lambda *_: {
        "launch": "fixture", "created_ms": at("16:05").timestamp() * 1000,
    })
    calls, send_alert = [], probe.send_configured_alert

    def advance(end, cap):
        nonlocal clock
        clock = min(end, clock + cap)

    def publish(_home, day, _now, *, deadline, **kwargs):
        calls.append(("publish", day, deadline))
        advance(deadline, publisher.PUBLISH_TIMEOUT)
        return failure

    def send(*args):
        calls.append(("alert",))
        advance(start + 45, 1)
        return send_alert(*args)

    def sync(_home, day, _launch, deadline, **kwargs):
        calls.append(("sync", day, deadline))
        advance(deadline, 12)
        raise subprocess.TimeoutExpired("offline sync", 12)

    monkeypatch.setattr(publisher, "publish_day", publish)
    monkeypatch.setattr(probe, "send_configured_alert", send)
    monkeypatch.setattr(delivery_host, "_boot_delivery", sync)
    results, _ = delivery_host.boot_sync(home, at("18:00"), bounded=True)
    assert calls == [
        ("publish", BASIS, 139), ("publish", DAY, 139), ("alert",),
        ("sync", BASIS, 145), ("sync", DAY, 145),
    ]
    assert clock == 145
    assert all(result["status"] == "sync pending" for result in results)
    assert json.loads(payload.read_bytes()) == {
        "event": "publisher_failure", "kind": "failed", "day": BASIS, "slot": "18:00",
        "title": "Trend V3 日报发布停止",
        "message": f"{BASIS} 的日报发布状态为 failed。详细原因见本机发布状态。",
    }


def test_failed_alert_requires_continuous_reason_and_time_in_round(
    publisher_case, monkeypatch,
):
    import daily_publisher
    import daily_wechat_probe

    home, *_ = publisher_case
    state_path = fixture_state(home) / f"{DAY}.publisher.json"
    monkeypatch.setattr(daily_publisher, "monotonic", lambda: 100)
    notified = []

    def send(home, incident, alert):
        notified.append(incident)
        # Use the real alert adapter's no-configuration path.
        return send_configured(home, incident, alert)

    send_configured = daily_wechat_probe.send_configured_alert
    monkeypatch.setattr(daily_wechat_probe, "send_configured_alert", send)

    def check(minute, status="failed", reason="capture invalid", deadline=145):
        daily_publisher.notify_publication_failure(
            home, DAY, {"status": status, "reason": reason},
            at() + timedelta(minutes=minute), deadline,
        )

    check(0)
    check(10)
    check(11, status="locked")
    check(12)
    check(22)
    check(23, reason="different failure")
    check(33, reason="different failure")
    assert not notified
    check(34, reason="different failure", deadline=104)
    assert not notified
    check(35, reason="different failure")
    check(36, reason="different failure")
    assert len(notified) == 1
    assert read_json(state_path)["alerts"]["different failure"]["status"] == "disabled"


def test_publish_alert_retries_confirmed_failure_until_sent(
    publisher_case, monkeypatch,
):
    import daily_publisher
    import daily_wechat_probe

    home, *_ = publisher_case
    state_path = fixture_state(home) / f"{DAY}.publisher.json"
    results = iter([("failed", "transport rejected"), ("sent", None)])
    attempts = []
    reason = "formal publication recovery is unverified"

    def send(_home, incident, _alert):
        attempts.append(incident)
        assert read_json(state_path)["alerts"][reason]["status"] == "unknown"
        return next(results)

    monkeypatch.setattr(daily_wechat_probe, "send_configured_alert", send)
    monkeypatch.setattr(daily_publisher, "monotonic", lambda: 100)
    publication = {"status": "blocked", "reason": reason}
    daily_publisher.notify_publication_failure(home, DAY, publication, at(), 145)
    assert read_json(state_path)["alerts"][reason]["status"] == "failed"
    daily_publisher.notify_publication_failure(
        home, DAY, publication, at("17:41"), 145,
    )
    assert read_json(state_path)["alerts"][reason]["status"] == "sent"
    daily_publisher.notify_publication_failure(
        home, DAY, publication, at("17:42"), 145,
    )
    assert len(attempts) == 2 and attempts[0] == attempts[1]


def test_boot_cli_always_uses_bounded_delivery(
    publisher_case, monkeypatch, delivery_host, capsys,  # noqa: F811
):
    home, *_ = publisher_case
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
    installed = fixture_state(home).parent / "daily_host.py"
    assert not installed.exists()
    monkeypatch.setattr(delivery_host, "__file__", str(installed))
    monkeypatch.setattr(sys, "argv", [str(installed), "--boot"])

    def boot(_home, _now, *, bounded):
        assert bounded is True
        return [{"uploaded": False}], 2

    monkeypatch.setattr(delivery_host, "boot_sync", boot)
    assert delivery_host.main() == 2
    assert json.loads(capsys.readouterr().out) == {"uploaded": False}
