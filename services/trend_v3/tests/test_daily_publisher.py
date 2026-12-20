import json
import os
import select
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_daily_class_json import submit_boards
from test_daily_tab_schedule import group
from test_paper_entry import delivery_host as delivery_host
from test_report_inputs import BASIS, DAY, _stock, _submit_members
from test_report_inputs import capture_builder as capture_builder
from test_report_inputs import visual as visual
from test_wechat_probe_recovery import alert_config

from trend_v3.paper_authority import read_json
from trend_v3.paper_report import atomic_private

PIN = "a" * 40
PRIVATE_PIN = "b" * 40
SERVICE = Path(__file__).resolve().parents[1]


def at(clock="17:40"):
    return datetime.fromisoformat(f"{BASIS}T{clock}:00+08:00")


def fixture_state(home):
    return home / ".config/trend-animals/daily-state"


@pytest.fixture
def publisher_case(capture_builder, monkeypatch):  # noqa: F811
    monkeypatch.syspath_prepend(str(SERVICE / "host"))
    import daily_publisher

    reports, evidence, run, _ = capture_builder
    home = reports.parents[3]
    config = fixture_state(home).parent
    release = config / "daily_release.py"
    atomic_private(
        release, f"PIN = '{PIN}'\nPRIVATE_ENTRY_PIN = '{PRIVATE_PIN}'\n".encode()
    )
    adapter = config / "private-entry-releases" / PRIVATE_PIN
    adapter.mkdir(mode=0o700, parents=True)
    script = adapter / "generate.py"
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
            service=SERVICE,
        )

    parent = group(
        "测试股票", market="CN", data_date=BASIS, temperature="热", version="v2"
    )
    return home, reports, evidence, run, publish, release, parent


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
    "problem", ["superseded", "private_pin", "switch_after_build", "bad_capture"]
)
def test_failed_preflight_never_invokes_formal_entry(
    publisher_case, monkeypatch, problem
):
    import daily_publisher

    home, reports, _, run, publish, config, parent = publisher_case
    submit_boards(run, parent)
    _submit_members(run, parent["name"], [_stock()])
    build = daily_publisher._build
    old_report = reports / f"{DAY}.html"
    old_report.write_text("existing report")

    def change_pin():
        config.write_text(
            f'PIN = "{PRIVATE_PIN}"\nPRIVATE_ENTRY_PIN = "{PRIVATE_PIN}"\n'
        )

    def candidate(*args, **kwargs):
        if problem == "bad_capture":
            raise ValueError("not a verified capture")
        edition = build(*args, **kwargs)
        change_pin()
        return edition

    if problem == "superseded":
        change_pin()
    elif problem == "private_pin":
        config.write_text(f'PIN = "{PIN}"\n')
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
