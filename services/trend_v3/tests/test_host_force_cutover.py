"""Exercise release cutover and holdings handoff against isolated host state."""

import fcntl
import importlib.util
import json
import math
import os
import re
import select
import shutil
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_daily_tab_schedule import PIN, host, replacement
from test_host_release import (
    HOST,
    commit,
    mini,
    next_release,
    release_cli,
    run,
    snapshot,
)
from test_paper_entry import (
    DAY,
    NATIVE_LAUNCH,
    BridgeOpenD,
    delivery_boundaries,
    delivery_host,
    frozen_bridge,
    private_input,
    run_daily_plan,
    synthetic_delivery_host,
)

__all__ = ["delivery_host", "host", "mini", "release_cli", "replacement"]


def test_busy_handoff_wakes_once_after_holdings_refresh(
    tmp_path, monkeypatch, delivery_host,
):
    home = tmp_path.resolve()
    midnight = datetime.fromisoformat(f"{DAY}T00:00:00+08:00")
    root, live, at, _, _ = frozen_bridge(
        home, [("600001.SH", "CN", "qualified")], cutoff_at=midnight,
    )
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    receipt = home / f".config/trend-animals/daily-state/{DAY}.paper-handoff.json"
    live["status"]["state"] = "working"
    assert delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, at.timestamp(),
    )["uploaded"]
    pending = json.loads(receipt.read_bytes())
    assert pending["status"] == "pending" and pending.get("needs_notice") is True
    assert boundary.wakes == []

    reserve = delivery_host.reserve_delivery

    def refresh(*args, **kwargs):
        return reserve(*args, **kwargs) | {"holdings_refreshed": True}

    monkeypatch.setattr(delivery_host, "reserve_delivery", refresh)
    live["status"]["state"] = "done"
    for seconds in (1, 2):
        assert delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, (at + timedelta(seconds=seconds)).timestamp(),
        )["uploaded"]
    assert len(boundary.wakes) == 1
    assert json.loads(receipt.read_bytes())["request_outcome"] == "sent"


@pytest.mark.parametrize("existing", [False, True])
def test_holdings_refresh_suppresses_unwakeable_handoff(
    tmp_path, monkeypatch, capsys, delivery_host, existing,
):
    from trend_v3.paper_authority import handoff_identity

    home = tmp_path.resolve()
    midnight = datetime.fromisoformat(f"{DAY}T00:00:00+08:00")
    root, live, at, _, _ = frozen_bridge(
        home, [("600001.SH", "CN", "qualified")], cutoff_at=midnight,
    )
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    receipt = state / f"{DAY}.paper-handoff.json"
    info = json.loads(
        (root / "reports/_evidence" / DAY / "v02/report-verification.json").read_bytes()
    )
    binding = handoff_identity(DAY, NATIVE_LAUNCH, info)
    if existing:
        private_input(state, receipt.name, binding | {
            "status": "pending", "phase": "execution",
        })
    reserve = delivery_host.reserve_delivery
    is_refresh = True

    def refresh(*args, **kwargs):
        entry = reserve(*args, **kwargs)
        if is_refresh:
            entry["holdings_refreshed"] = True
        else:
            entry.pop("holdings_refreshed", None)
        return entry

    monkeypatch.setattr(delivery_host, "reserve_delivery", refresh)
    assert delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, at.timestamp(),
    )["uploaded"]
    assert json.loads(receipt.read_bytes()) == binding | {
        "status": "suppressed", "phase": "execution",
    }
    assert boundary.wakes == []
    with pytest.raises(SystemExit, match="2"):
        run_daily_plan(home, BridgeOpenD(), at, live, monkeypatch, command=(
            "--report-date", DAY, "plan", "--handoff", binding["token"],
        ))
    assert "matching host planning notice is unavailable" in capsys.readouterr().err

    is_refresh = False
    assert delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, (at + timedelta(seconds=1)).timestamp(),
    )["uploaded"]
    assert len(boundary.wakes) == 1
    assert json.loads(receipt.read_bytes())["status"] == "requested"


def test_force_replace_tab_quiesces_working_tabs_and_archives_state(
    host, replacement, monkeypatch,
):
    day = replacement.day
    terminal = replacement.launch["terminal"]
    host.actions.status = "working"
    host.actions.launches["t2"] = host.actions.launches[terminal].copy()
    host.actions.tabs.append({
        "id": "duplicate", "name": f"trend507-{day}",
        "terminals": [{"terminal": "t2", "pane": "duplicate-pane"}],
    })
    old_pin = "b" * 40
    old_argv = replacement.launch["argv"]
    old_argv[-1] = old_argv[-1].replace(PIN, old_pin)
    host.actions.launches[terminal] = replacement.launch["argv"]
    host.write_private(replacement.launch_path, replacement.launch)
    history = replacement.history
    history["entries"][0]["status"] = "pending"
    host.write_private(replacement.history_path, history)

    for name, value in {
        "paper-handoff": {"status": "pending", "request_outcome": "unknown"},
        "paper-handoff-sends": {"entry": {"request_outcome": "unknown"}},
        "replace-intent": {"phase": "opening"},
    }.items():
        host.write_private(host.state / f"{day}.{name}.json", value)
    (host.state / f"{day}.protect").touch()
    trade_path = host.root / "manual-paper/trades.sqlite3"
    trade_path.parent.mkdir()
    trade_path.write_bytes(b"historical manual ledger")
    report = host.root / f"reports/{day}.html"
    report.write_bytes(b"prior report")
    preserved = {
        path: path.read_bytes() for path in (trade_path, replacement.database, report)
    }
    archived = {
        path: path.read_bytes() for path in (
            replacement.launch_path, replacement.attempted,
            *(host.state / f"{day}.{name}.json" for name in (
                "paper-handoff", "paper-handoff-sends", "replace-intent",
            )),
        )
    }
    prefix = replacement.launch["launch"][:8]
    collision = host.state / f"{day}.launch.replaced-{prefix}.json"
    collision.write_bytes(b"earlier archive")
    marker_collision = replacement.attempted.with_suffix(
        f".attempted.replaced-{prefix}",
    )
    marker_collision.write_bytes(b"earlier marker archive")

    def kill(target):
        host.actions.terminal_states[target] = "finished"
        host.actions.process_rows.clear()

    def tab_mutation(operation):
        if operation == "tab.new":
            assert set(host.actions.terminal_states) == {terminal, "t2"}
            host.actions.status = "done"

    host.actions.on_kill = kill
    host.actions.on_tab_mutation = tab_mutation
    with (host.state / f"{day}.sync.lock").open("a") as retry_lock:
        fcntl.flock(retry_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def release_old_sync_lock(_):
            assert set(host.actions.terminal_states) == {terminal, "t2"}
            fcntl.flock(retry_lock, fcntl.LOCK_UN)

        monkeypatch.setattr(host.launcher.time, "sleep", release_old_sync_lock)
        result = host.launcher.replace_tab(
            host.home, host.root, day, replacement.at, force=True,
        )

    assert result == "replacement active; terminal=t3"
    assert host.actions.core_mutations == [("kill", terminal), ("kill", "t2")]
    [tab] = host.actions.tabs
    assert tab["name"] == f"trend507-{day}" and tab["id"] == "tab-t3"
    new = json.loads(replacement.launch_path.read_bytes())
    assert new["tab"] == tab["id"] and new["launch"] != replacement.launch["launch"]
    assert f"skill-releases/{PIN}/" in new["argv"][-1]
    assert collision.read_bytes() == b"earlier archive"
    assert marker_collision.read_bytes() == b"earlier marker archive"
    for path, contents in archived.items():
        basename = path.stem if path.suffix == ".json" else path.name
        matches = path.parent.glob(f"{basename}.replaced-{prefix}*")
        assert contents in [match.read_bytes() for match in matches]
    assert {path: path.read_bytes() for path in preserved} == preserved
    assert json.loads(replacement.history_path.read_bytes()) == history | {
        "launch": new["launch"], "prior_launches": [replacement.launch["launch"]],
        "entries": [history["entries"][0] | {"launch": replacement.launch["launch"]}],
    }
    assert len(host.actions.send_args) == 1
    receiver, hourly = host.actions.send_args[0][-2:]
    assert receiver == "t3" and "2026-12-01T16:00" in hourly


def test_force_replace_tab_cli_creates_first_launch(host, monkeypatch, capsys):
    at = datetime.fromisoformat("2026-12-01T16:20:00+08:00")
    day = "2026-12-02"

    class Clock(datetime):
        @classmethod
        def now(cls, _zone):
            return at

    host.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = host.state.parent
    monkeypatch.setattr(host.launcher, "datetime", Clock)
    monkeypatch.setattr(host.launcher, "__file__", str(config / "run-daily.py"))
    monkeypatch.setattr(Path, "home", classmethod(lambda _: host.home))
    monkeypatch.setattr(host.launcher.os, "umask", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["run-daily.py", "--force"])
    with pytest.raises(SystemExit, match="2"):
        host.launcher.main()
    assert "--force requires --replace-tab" in capsys.readouterr().err

    monkeypatch.setattr(sys, "argv", [
        "run-daily.py", "--replace-tab", "--force", "--day", "2026-12-01",
    ])
    assert host.launcher.main() == 1
    assert "active Taipei report date" in capsys.readouterr().err
    assert host.actions.tab_mutations == []

    monkeypatch.setattr(sys, "argv", [
        "run-daily.py", "--replace-tab", "--force", "--day", day,
    ])
    assert host.launcher.main() == 0
    assert "replacement active; terminal=t1" in capsys.readouterr().out
    assert host.actions.tab_mutations == ["tab.new"]
    assert not host.actions.core_mutations
    launch = json.loads((host.state / f"{day}.launch.json").read_bytes())
    assert launch["day"] == day and launch["prior_launches"] == []
    assert f"skill-releases/{PIN}/" in launch["argv"][-1]
    assert len(host.actions.send_args) == 1


def test_force_replace_tab_refuses_active_scheduled_danger(host, replacement):
    danger = replacement.database.with_name("scheduled-danger-example.lock")
    launch_before = replacement.launch_path.read_bytes()
    with danger.open("w") as lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(host.launcher.DispatchError, match="scheduled danger exit"):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at, force=True,
            )
    assert host.actions.core_mutations == []
    assert host.actions.tab_mutations == []
    assert replacement.launch_path.read_bytes() == launch_before


@pytest.mark.parametrize("bad_owner", ["old-argv", "missing-terminal", "missing-pane",
                                       "shell"])
def test_force_preflights_each_old_terminal_before_mutating_any(
    host, replacement, bad_owner,
):
    old = replacement.launch
    duplicate_pane = {"terminal": "t2", "pane": "duplicate-pane"}
    host.actions.launches["t2"] = old["argv"].copy()
    host.actions.tabs.append({
        "id": "duplicate", "name": old["name"], "terminals": [duplicate_pane],
    })
    if bad_owner == "old-argv":
        host.actions.launches[old["terminal"]] = ["/bin/zsh"]
    elif bad_owner.startswith("missing-"):
        duplicate_pane.pop(bad_owner.removeprefix("missing-"))
    else:
        host.actions.foreground_names["t2"] = "zsh"
        host.actions.launches["t2"] = ["/bin/zsh"]

    def kill(target):
        host.actions.terminal_states[target] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    with pytest.raises(host.launcher.DispatchError, match="unverified|ambiguous"):
        host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at, force=True,
        )
    assert host.actions.core_mutations == []
    assert host.actions.tab_mutations == []


def test_force_accepts_finished_verified_original(host, replacement):
    terminal = replacement.launch["terminal"]
    host.actions.terminal_states[terminal] = "finished"
    host.actions.process_rows.clear()
    assert host.launcher.replace_tab(
        host.home, host.root, replacement.day, replacement.at, force=True,
    ) == "replacement active; terminal=t2"
    assert host.actions.core_mutations == []
    assert host.actions.tab_mutations.count("tab.close") == 1


@pytest.mark.parametrize("bad_lineage", ["orphan", "foreign-entry"])
def test_force_rejects_unverified_delivery_lineage_before_mutation(
    host, replacement, bad_lineage,
):
    if bad_lineage == "orphan":
        replacement.launch_path.unlink()
    else:
        history = replacement.history
        history["entries"][0]["launch"] = "c" * 32
        host.write_private(replacement.history_path, history)
    before = replacement.history_path.read_bytes()

    def kill(target):
        host.actions.terminal_states[target] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    with pytest.raises(host.launcher.DispatchError, match="delivery history"):
        host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at, force=True,
        )
    assert host.actions.core_mutations == []
    assert host.actions.tab_mutations == []
    assert replacement.history_path.read_bytes() == before


@pytest.mark.parametrize("interruption", ["new-tab", "launch-write", "unknown-send",
                                         "expired"])
def test_force_retry_reuses_launch_and_never_replays_hour(
    host, replacement, interruption,
):
    def kill(target):
        host.actions.terminal_states[target] = "finished"
        host.actions.process_rows.clear()

    def interrupt_after_tab(pid):
        if pid == 2:
            raise KeyboardInterrupt

    def interrupt_after_launch(path):
        if path == replacement.launch_path:
            raise KeyboardInterrupt

    host.actions.on_kill = kill
    host.actions.on_lsof = (
        interrupt_after_tab if interruption == "new-tab" else lambda _: None
    )
    host.actions.after_write = (
        interrupt_after_launch if interruption == "launch-write" else lambda _: None
    )
    host.actions.send_timeout = interruption == "unknown-send"
    at = (
        replacement.at + timedelta(hours=1)
        if interruption == "launch-write" else replacement.at
    )
    current = at
    if interruption == "expired":
        current += timedelta(hours=1)

    def force():
        return host.launcher.replace_tab(
            host.home, host.root, replacement.day, at,
            force=True, clock=lambda: current,
        )

    if interruption in ("new-tab", "launch-write"):
        with pytest.raises(KeyboardInterrupt):
            force()
        if interruption == "launch-write":
            assert host.launcher.scheduled(
                host.home, at.replace(minute=0),
            ) == "slot already handled"
            following = at.replace(minute=0) + timedelta(hours=1)
            assert host.launcher.scheduled(
                host.home, following,
            ) == "replacement ownership transfer pending"
            assert host.actions.send_args == []
            current = following
    elif interruption == "unknown-send":
        with pytest.raises(host.launcher.DispatchError, match="unverified"):
            force()
    else:
        assert "replacement active" in force()

    host.actions.on_lsof = lambda _: None
    host.actions.after_write = lambda _: None
    host.actions.send_timeout = False
    if interruption == "unknown-send":
        with pytest.raises(host.launcher.DispatchError, match="unverified"):
            force()
    elif interruption != "expired":
        assert "replacement active" in force()

    assert host.actions.tab_mutations.count("tab.new") == 1
    [tab] = host.actions.tabs
    launch = json.loads(replacement.launch_path.read_bytes())
    assert tab["id"] == launch["tab"]
    history = json.loads(replacement.history_path.read_bytes())
    assert history["launch"] == launch["launch"]
    assert history["prior_launches"] == [replacement.launch["launch"]]
    if interruption == "launch-write":
        dispatched = host.launcher.scheduled(host.home, following)
        assert dispatched == "scheduled notice submitted"
        assert host.actions.send_args[0][-2] == launch["terminal"]
    assert len(host.actions.send_args) == int(interruption != "expired")
    intent = host.state / f"{replacement.day}.replace-intent.json"
    if interruption == "unknown-send":
        assert json.loads(intent.read_bytes())["hourly_sent"] == "unknown"
    else:
        assert not intent.exists()


def test_superseded_companion_never_adopts_new_launch(
    tmp_path, monkeypatch, delivery_host,
):
    home = tmp_path.resolve()
    root, _, _, _, _ = frozen_bridge(
        home, [("600001.SH", "CN", "qualified")],
    )
    state = home / ".config/trend-animals/daily-state"
    pin_file = state.parent / "daily_release.py"
    installed = "b" * 40
    pin_file.write_text(f"PIN = {installed!r}\n")
    launch_file = state / f"{DAY}.launch.json"
    new_launch = "c" * 32
    new_owner = json.loads(launch_file.read_bytes()) | {"launch": new_launch}
    private_input(state, launch_file.name, new_owner)
    receipt_file = state / f"{DAY}.companion.json"
    new_receipt = {"pid": os.getpid() + 1, "status": "waiting", "release": installed}
    private_input(state, receipt_file.name, new_receipt)
    before = {path: path.read_bytes() for path in state.glob("*.json")}
    assert delivery_host.companion(home, DAY, NATIVE_LAUNCH, window=1) == "stopped"
    assert {path: path.read_bytes() for path in state.glob("*.json")} == before

    with pytest.raises(ValueError, match="superseded"):
        delivery_host.host_sync_once(home, DAY, new_launch)
    assert {path: path.read_bytes() for path in state.glob("*.json")} == before
    with (state / f"{DAY}.host.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    monkeypatch.setattr(delivery_host, "PIN", installed)
    assert delivery_host.companion(home, DAY, new_launch, window=0) == "stopped"
    receipt = json.loads(receipt_file.read_bytes())
    assert (receipt["status"], receipt["release"]) == ("stopped", installed)
    assert root.is_dir()


@pytest.mark.parametrize("send_timeout", [False, True])
def test_scheduler_does_not_resend_forced_observation(host, replacement, send_timeout):
    at = replacement.at + timedelta(hours=1)
    host.actions.send_timeout = send_timeout

    def kill(target):
        host.actions.terminal_states[target] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill

    def replace():
        return host.launcher.replace_tab(
            host.home, host.root, replacement.day, at, force=True,
        )

    if send_timeout:
        with pytest.raises(host.launcher.DispatchError, match="unverified"):
            replace()
    else:
        assert "replacement active" in replace()
    host.actions.send_timeout = False
    hour = at.replace(minute=0)
    assert host.launcher.scheduled(host.home, hour) == "slot already handled"
    assert len(host.actions.send_args) == 1
    marker = host.state / f"{replacement.day}.scheduled-slot.json"
    reservation = json.loads(marker.read_bytes())
    active = json.loads(replacement.launch_path.read_bytes())
    assert reservation == {
        "day": replacement.day, "launch": active["launch"],
        "slot": hour.isoformat(timespec="minutes"),
        "outcome": "unknown" if send_timeout else "sent",
    }


@pytest.mark.parametrize("paused", [False, True])
def test_force_observation_obeys_probe_and_visual_pause(host, replacement, paused):
    at = replacement.at + timedelta(hours=1)
    if paused:
        host.write_private(host.launcher.hourly_state(host.root), {
            "login_blocked": True, "login_hard_stop": True,
        })

    def kill(target):
        host.actions.terminal_states[target] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    assert "replacement active" in host.launcher.replace_tab(
        host.home, host.root, replacement.day, at, force=True,
    )
    if paused:
        assert host.actions.send_args == []
    else:
        [notice] = host.actions.send_args
        assert "只核实当前可见的小程序" in notice[-1]
        assert "deliver_qr.py" not in notice[-1]
        assert "open_trend_pro.swift" not in notice[-1]
    assert not (host.state / f"{replacement.day}.replace-intent.json").exists()


@pytest.mark.parametrize("indeterminate", ["inventory", "database", "journal"])
def test_holdings_refresh_keeps_unknown_handoff_blocked(
    tmp_path, monkeypatch, capsys, delivery_host, release_cli, indeterminate,
):
    from trend_v3.paper_authority import handoff_identity

    home = tmp_path.resolve()
    at = datetime.fromisoformat(f"{DAY}T00:00:00+08:00")
    root, live, _, _, _ = frozen_bridge(
        home, [("600001.SH", "CN", "qualified")], cutoff_at=at,
    )
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    reserve = delivery_host.reserve_delivery

    def refresh(*args, **kwargs):
        entry = reserve(*args, **kwargs)
        entry["holdings_refreshed"] = True
        return entry

    monkeypatch.setattr(delivery_host, "reserve_delivery", refresh)
    native = subprocess.run

    def with_unverifiable_evidence(argv, **kwargs):
        if argv[1:] == ["ls"]:
            if indeterminate == "inventory":
                return subprocess.CompletedProcess(argv, 0, b"{}", b"")
            database = root / "reports/_evidence/.paper-entry/state.sqlite3"
            database.parent.mkdir(mode=0o700, exist_ok=True)
            database.write_bytes(b"not a SQLite database")
            database.chmod(0o600)
        return native(argv, **kwargs)

    if indeterminate == "journal":
        proof = root / "reports/_evidence" / DAY / "v02/report-verification.json"
        binding = handoff_identity(DAY, NATIVE_LAUNCH, json.loads(proof.read_bytes()))
        private_input(state, f"{DAY}.paper-handoff-sends.json", {
            f"{binding['token']}:execution": binding | {
                "phase": "execution", "request_outcome": "sent",
                "requested_at": at.timestamp(), "message_sha256": "invalid",
            },
        })
    else:
        monkeypatch.setattr(subprocess, "run", with_unverifiable_evidence)

    assert delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, at.timestamp(),
    )["uploaded"]
    receipt = state / f"{DAY}.paper-handoff.json"
    assert json.loads(receipt.read_bytes())["status"] == "pending"
    assert boundary.wakes == []
    monkeypatch.setattr(release_cli, "report_cutoff_day", lambda: DAY)
    assert release_cli.main(["--home", str(home), "switch", "b" * 40]) == 1
    assert {"file": receipt.name, "kind": "paper-handoff"} in json.loads(
        capsys.readouterr().out,
    )["blockers"]


@pytest.mark.parametrize("proof", ["fresh", "retained", "lost-receipt"])
def test_pending_wake_survives_owner_error_and_is_consumed_on_send(
    tmp_path, monkeypatch, delivery_host, proof,
):
    home = tmp_path.resolve()
    at = datetime.fromisoformat(f"{DAY}T00:00:00+08:00")
    root, live, _, _, _ = frozen_bridge(
        home, [("600001.SH", "CN", "qualified")], cutoff_at=at,
    )
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    receipt = state / f"{DAY}.paper-handoff.json"
    native = subprocess.run

    def owner_unavailable(argv, **kwargs):
        if argv[1:] == ["ls"]:
            return subprocess.CompletedProcess(argv, 0, b"{}", b"")
        return native(argv, **kwargs)

    def scan(seconds):
        assert delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, (at + timedelta(seconds=seconds)).timestamp(),
        )["uploaded"]
        return json.loads(receipt.read_bytes())

    with monkeypatch.context() as outage:
        outage.setattr(subprocess, "run", owner_unavailable)
        pending = scan(0)
    assert pending["status"] == "pending" and pending.get("needs_notice") is True
    assert boundary.wakes == []

    reserve = delivery_host.reserve_delivery

    def refresh(*args, **kwargs):
        entry = reserve(*args, **kwargs)
        entry["holdings_refreshed"] = True
        return entry

    monkeypatch.setattr(delivery_host, "reserve_delivery", refresh)
    sent = scan(1)
    assert sent["request_outcome"] == "sent"
    assert "needs_notice" not in sent
    if proof != "fresh":
        journal = state / f"{DAY}.paper-handoff-sends.json"
        entries = json.loads(journal.read_bytes())
        entries[f"{sent['token']}:execution"]["needs_notice"] = True
        private_input(state, journal.name, entries)
        if proof == "lost-receipt":
            receipt.unlink()
        else:
            private_input(state, receipt.name, sent | {"needs_notice": True})
    assert scan(181) == sent
    assert scan(361) == sent
    assert len(boundary.wakes) == 1


@pytest.mark.parametrize(
    "failure", ["send-timeout", "old-tab-open", "deferred-incident"],
)
def test_release_reopen_reports_real_launcher_disposition(
    mini, host, replacement, release_cli, monkeypatch, capsys, failure,
):
    config = host.state.parent
    layout = SimpleNamespace(repo=mini.repo, releases=config / "skill-releases")
    layout.releases.mkdir()
    with monkeypatch.context() as setup:
        setup.setattr(subprocess, "run", host.run_offline)
        target = next_release(mini)
        snapshot(layout, mini.sha)
    pin_path = config / "daily_release.py"
    service = layout.releases / mini.sha / "services/trend_v3"
    pin_path.write_text(
        "from pathlib import Path\n"
        f"PIN = {mini.sha!r}\nSERVICE_ROOT = Path({str(service)!r})\n"
        f"SPACE_ID = {host.launcher.SPACE_ID!r}\n",
    )
    (config / "daily-report-sop.md").write_text(f"skill-releases/{mini.sha}/\n")
    old = replacement.launch
    old["argv"][-1] = old["argv"][-1].replace(PIN, target)
    host.actions.launches[old["terminal"]] = old["argv"]
    host.write_private(replacement.launch_path, old)
    launcher = config / "run-daily.py"
    shutil.copyfile(HOST / "run-daily.py", launcher)
    # A real launcher subprocess can import the owner-controlled lifecycle API.
    (config / "daily_lifecycle.py").write_text(
        "cleanup_old_tabs = record_launch = lambda *_: None\n",
    )
    shutil.copyfile(HOST / "daily_wechat_probe.py", config / "daily_wechat_probe.py")
    plist = release_cli.daily_plist(host.home)
    plist.parent.mkdir(parents=True)
    shutil.copyfile(mini.plist, plist)
    host.actions.send_timeout = failure == "send-timeout"
    if failure == "old-tab-open":
        host.actions.on_send = host.actions.tabs[0]["terminals"].clear
    forced = failure == "deferred-incident"
    at = replacement.at + timedelta(hours=int(forced))
    if forced:
        set_confirmed_outage(host, replacement.day, at, monkeypatch)

        def kill(terminal):
            host.actions.terminal_states[terminal] = "finished"
            host.actions.process_rows.clear()

        host.actions.on_kill = kill
    native = subprocess.run

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz) if tz else at.replace(tzinfo=None)

    def external(argv, **kwargs):
        if len(argv) < 2 or argv[1] != str(launcher):
            return host.run_offline(argv, **kwargs)
        # Execute the installed launcher's main against the existing Herdr fixture.
        # A small real process separately verifies the installed import path.
        assert Path(argv[0]).resolve() == Path(sys.executable).resolve()
        installed = host.run_offline(
            [argv[0], "-B", "-c",
             "import runpy, sys; sys.path.insert(0, sys.argv[1]); "
             "ns = runpy.run_path(sys.argv[2]); import trend_v3; "
             "print(ns['PIN'], trend_v3.__file__)", str(config), str(launcher)],
            env=kwargs["env"] | {"PYTHONPATH": ""},
            text=True, capture_output=True, check=False,
        )
        assert installed.returncode == 0, installed.stderr
        target_service = layout.releases / target / "services/trend_v3"
        expected_module = target_service / "src/trend_v3/__init__.py"
        assert installed.stdout.strip() == f"{target} {expected_module}"
        spec = importlib.util.spec_from_file_location("installed_daily", launcher)
        program = importlib.util.module_from_spec(spec)
        installed_pin = SimpleNamespace(
            PIN=target, SERVICE_ROOT=target_service, SPACE_ID=host.launcher.SPACE_ID,
        )
        with monkeypatch.context() as launch:
            launch.setattr(subprocess, "run", native)
            launch.setattr(Path, "home", classmethod(lambda _: host.home))
            launch.setattr(sys, "argv", argv[1:])
            launch.setattr(sys, "path", sys.path.copy())
            launch.setitem(sys.modules, "daily_release", installed_pin)
            spec.loader.exec_module(program)
            launch.setattr(program, "datetime", Clock)
            launch.setattr(program.os, "umask", lambda _: None)
            launch.setattr(
                program, "probe_wechat_window", host.launcher.probe_wechat_window,
            )
            stdout, stderr = StringIO(), StringIO()
            with redirect_stdout(stdout), redirect_stderr(stderr):
                code = program.main()
        return subprocess.CompletedProcess(
            argv, code, stdout.getvalue(), stderr.getvalue(),
        )

    monkeypatch.setattr(subprocess, "run", external)
    monkeypatch.setattr(release_cli, "datetime", Clock)
    code = release_cli.main([
        "--home", str(host.home), "--repo", str(mini.repo), "switch", target,
        "--reopen-tab", "--apply", *(["--force"] if forced else []),
    ])
    assert code == int(not forced)
    result = json.loads(capsys.readouterr().out)
    assert result["verification"]["pin"] == target and result["switched"] is True
    assert Path(result["backup_dir"]).exists()
    if forced:
        assert result["reopen_tab"]["hourly_delivery"] == "sent"
        [notice] = host.actions.send_args
        assert "open_trend_pro.swift" in notice[-1]
        return
    assert "incomplete" in result["error"]
    status = result["reopen_tab"]["completion"]
    assert status["complete"] is False
    expected_delivery = "unknown" if failure == "send-timeout" else "sent"
    assert status["hourly_delivery"] == expected_delivery
    assert status["old_tab_closed"] is (failure == "send-timeout")


def test_force_refuses_unrecorded_empty_tab_at_intake(host, replacement):
    empty = {"id": "empty-duplicate", "name": replacement.launch["name"],
             "terminals": []}
    host.actions.tabs.append(empty)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    with pytest.raises(host.launcher.DispatchError, match="empty.*unverified"):
        host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at, force=True,
        )
    assert not host.actions.core_mutations
    assert not host.actions.tab_mutations
    assert empty in host.actions.tabs


@pytest.mark.parametrize(("outcome", "confirmation", "expired"), [
    ("sent", None, False),
    ("not_sent", "unconfirmed", False), ("not_sent", "unconfirmed", True),
    ("not_sent", "confirmed", False), ("not_sent", "confirmed", True),
    ("not_sent", "tokenless", False),
])
def test_force_resumes_after_durable_hourly_outcome_before_intent(
    host, replacement, monkeypatch, outcome, confirmation, expired,
):
    at = replacement.at
    current = at
    marker = host.state / f"{replacement.day}.scheduled-slot.json"
    intent_path = host.state / f"{replacement.day}.replace-intent.json"

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def interrupt(path):
        if (
            confirmation != "confirmed" and path == marker
            and json.loads(marker.read_bytes())["outcome"] == outcome
        ):
            raise KeyboardInterrupt

    sync_directory = host.launcher.sync_directory

    def interrupt_after_confirmation(path):
        sync_directory(path)
        if (
            path == intent_path.parent and intent_path.exists() and marker.exists()
            and json.loads(marker.read_bytes())["outcome"] == "not_sent"
            and json.loads(intent_path.read_bytes())["hourly_sent"] is False
        ):
            raise KeyboardInterrupt

    host.actions.on_kill = kill
    host.actions.after_write = interrupt
    native = subprocess.run

    def failed_exec(argv, **kwargs):
        if argv[1] == "send":
            raise FileNotFoundError(2, "test child did not start", str(argv[0]))
        return native(argv, **kwargs)

    def force():
        return host.launcher.replace_tab(
            host.home, host.root, replacement.day, at, force=True,
            clock=lambda: current, result_json=True,
        )

    with monkeypatch.context() as child:
        if outcome == "not_sent":
            child.setattr(subprocess, "run", failed_exec)
        if confirmation == "confirmed":
            child.setattr(host.launcher, "sync_directory", interrupt_after_confirmation)
        with pytest.raises(KeyboardInterrupt):
            force()
    saved_intent = json.loads(intent_path.read_bytes())
    saved_marker = json.loads(marker.read_bytes())
    if confirmation == "confirmed":
        assert saved_intent["hourly_sent"] is False
    else:
        assert saved_intent["hourly_sent"] == "unknown"
    host.actions.after_write = lambda _: None
    if confirmation == "tokenless":
        saved_marker.pop("correction_token", None)
        host.write_private(marker, saved_marker)
    if expired:
        current += timedelta(hours=1)
    result = force()
    if confirmation in ("unconfirmed", "tokenless"):
        assert result["hourly_delivery"] == "unknown"
        assert intent_path.exists()
        assert host.actions.send_args == []
    else:
        assert "replacement active" in result["message"]
        assert result["hourly_delivery"] == ("skipped_expired" if expired else "sent")
        assert not intent_path.exists()
        assert len(host.actions.send_args) == (0 if expired else 1)
    if confirmation == "confirmed":
        assert saved_marker["correction_token"] == saved_intent["confirmed_not_sent"]
    if confirmation == "unconfirmed":
        token = saved_marker["correction_token"]
        assert token != saved_intent.get("confirmed_not_sent")
    assert host.actions.tab_mutations.count("tab.new") == 1


@pytest.mark.parametrize(("outcome", "confirmation", "pin_changed"), [
    ("sent", None, False), ("unknown", None, False),
    ("not_sent", "confirmed", False), ("not_sent", "unconfirmed", False),
    ("not_sent", "tokenless", False),
    ("skipped_paused", None, False), ("sent", None, True),
    ("skipped_paused", None, True), ("unknown", None, True),
])
def test_force_settles_proven_old_day_after_rollover(
    host, replacement, monkeypatch, capsys, release_cli, outcome, confirmation,
    pin_changed,
):
    day = replacement.day
    before = datetime.fromisoformat(f"{day}T15:59+08:00")
    after = before + timedelta(minutes=6)
    marker = host.state / f"{day}.scheduled-slot.json"
    intent = host.state / f"{day}.replace-intent.json"

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def crash(path):
        if (
            outcome != "unknown" and confirmation != "confirmed" and path == marker
            and json.loads(path.read_bytes())["outcome"] == outcome
        ):
            raise KeyboardInterrupt

    sync_directory = host.launcher.sync_directory

    def crash_after_confirmation(path):
        sync_directory(path)
        if (
            path == intent.parent and intent.exists() and marker.exists()
            and json.loads(marker.read_bytes())["outcome"] == "not_sent"
            and json.loads(intent.read_bytes())["hourly_sent"] is False
        ):
            raise KeyboardInterrupt

    def reject_send(argv, **kwargs):
        if argv[1] == "send":
            raise FileNotFoundError(2, "test send did not start", str(argv[0]))
        return native(argv, **kwargs)

    native = subprocess.run
    host.actions.on_kill = kill
    host.actions.after_write = crash
    host.actions.send_timeout = outcome == "unknown"
    if outcome == "skipped_paused":
        host.write_private(host.launcher.hourly_state(host.root), {
            "login_hard_stop": True,
        })
    with monkeypatch.context() as child:
        if outcome == "not_sent":
            child.setattr(subprocess, "run", reject_send)
        if confirmation == "confirmed":
            child.setattr(host.launcher, "sync_directory", crash_after_confirmation)
        error = (
            host.launcher.DispatchError if outcome == "unknown" else KeyboardInterrupt
        )
        with pytest.raises(error):
            host.launcher.replace_tab(host.home, host.root, day, before, force=True)
    saved = intent.read_bytes()
    assert json.loads(saved)["phase"] == "force-committed"
    saved_marker = json.loads(marker.read_bytes())
    assert saved_marker["outcome"] == outcome
    untouched = (host.actions.tab_mutations.copy(), host.actions.core_mutations.copy(),
                 host.actions.send_args.copy())
    host.actions.after_write = lambda _: None
    if confirmation == "tokenless":
        saved_marker.pop("correction_token", None)
        host.write_private(marker, saved_marker)
    installed_pin = "c" * 40 if pin_changed else PIN
    if pin_changed:
        monkeypatch.setattr(host.launcher, "PIN", installed_pin)
        (host.config / "daily-report-sop.md").write_text(
            f"skill-releases/{installed_pin}/",
        )
    (host.config / "daily_release.py").write_text(
        f"PIN = {installed_pin!r}\nSERVICE_ROOT = Path({str(HOST.parent)!r})\n"
        f"SPACE_ID = {replacement.launch['space']!r}\n"
    )
    blocked = outcome == "unknown" or confirmation in ("unconfirmed", "tokenless")
    if blocked:
        with pytest.raises(
            host.launcher.DispatchError, match="hourly outcome.*unverified",
        ):
            host.launcher.replace_tab(host.home, host.root, day, after, force=True)
        assert intent.read_bytes() == saved
    else:
        result = host.launcher.replace_tab(
            host.home, host.root, day, after, force=True, result_json=True,
        )
        assert result["complete"] and "settled" in result["message"]
        assert result["hourly_delivery"] == (
            "skipped_expired" if outcome == "not_sent" else outcome
        )
        assert not intent.exists()
    if confirmation == "confirmed":
        token = saved_marker["correction_token"]
        assert token == json.loads(saved)["confirmed_not_sent"]
    if confirmation == "unconfirmed":
        token = saved_marker["correction_token"]
        assert token != json.loads(saved).get("confirmed_not_sent")
    assert (host.actions.tab_mutations, host.actions.core_mutations,
            host.actions.send_args) == untouched

    monkeypatch.setattr(release_cli, "inspect_snapshot", lambda _: {})
    monkeypatch.setattr(release_cli, "verify_skills", lambda *_: {})
    monkeypatch.setattr(release_cli.shutil, "which", lambda _: None)
    assert release_cli.main(["--home", str(host.home), "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert (intent.name in {b["file"] for b in status["blockers"]}) == blocked


def test_force_transfer_keeps_corroborated_three_generation_history(host, replacement):
    ancestor = "a" * 32
    old = replacement.launch
    old["prior_launches"] = [{
        "launch": ancestor, "tab": "tab-earlier", "terminal": "t9",
        "session": None, "replaced_at": replacement.at.isoformat(),
    }]
    host.write_private(replacement.launch_path, old)
    history = replacement.history
    history["entries"][0]["launch"] = ancestor
    assert "prior_launches" not in history
    host.write_private(replacement.history_path, history)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    try:
        host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at, force=True,
        )
    except host.launcher.DispatchError:
        assert not host.actions.core_mutations
        assert not host.actions.tab_mutations
        return

    from daily_sync import delivery_history

    new = json.loads(replacement.launch_path.read_bytes())
    committed = delivery_history(
        host.home, replacement.day, new["launch"], history["identity"],
    )
    assert committed["entries"] == history["entries"]
    assert set(committed["prior_launches"]) == {ancestor, old["launch"]}


@pytest.mark.parametrize("surface", ["release", "launcher"])
def test_force_refuses_unverified_live_base_companion(
    mini, host, replacement, monkeypatch, surface,
):
    if surface == "release":
        at = datetime.now(host.launcher.TAIPEI)
        state, day = mini.state, host.launcher.active_report_day(at)
        receipt = state / f"{day}.launch.json"
        old_launch = "a" * 32
        receipt.write_text(json.dumps({"launch": old_launch}))
        with monkeypatch.context() as git_runner:
            git_runner.setattr(subprocess, "run", host.run_offline)
            target = next_release(mini)
        pin = mini.pin.read_bytes()
    else:
        state, day = host.state, replacement.day
        receipt = replacement.launch_path
        old_launch = replacement.launch["launch"]

    # Model the pre-guard loop at its real file and kernel-lock boundary.
    script = """
import fcntl
import json
import sys
from pathlib import Path

state, day = Path(sys.argv[1]), sys.argv[2]
with (state / f"{day}.host.lock").open("a") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    print("ready", flush=True)
    for _ in sys.stdin:
        launch = json.loads((state / f"{day}.launch.json").read_text())["launch"]
        (state / f"{day}.upload.json").write_text(json.dumps({"launch": launch}))
        print(launch, flush=True)
"""
    with subprocess.Popen(
        [sys.executable, "-u", "-c", script, str(state), day],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as old_companion:
        def reply():
            ready, _, _ = select.select([old_companion.stdout], [], [], 5)
            assert ready, "legacy companion tick did not complete"
            return old_companion.stdout.readline().strip()

        assert reply() == "ready"
        try:
            if surface == "release":
                with monkeypatch.context() as external:
                    external.setattr(subprocess, "run", host.run_offline)
                    code, result = run(mini, "switch", target, "--force", "--apply")
                assert code == 1 and "companion lock" in result["error"], result
                assert mini.pin.read_bytes() == pin
            else:
                host.actions.on_kill = lambda terminal: (
                    host.actions.terminal_states.update({terminal: "finished"}),
                    host.actions.process_rows.clear(),
                )
                with pytest.raises(host.launcher.DispatchError, match="companion lock"):
                    host.launcher.replace_tab(
                        host.home, host.root, day, replacement.at, force=True,
                    )
                assert not host.actions.core_mutations
                assert not host.actions.tab_mutations
            old_companion.stdin.write("tick\n")
            old_companion.stdin.flush()
            assert reply() == old_launch
            assert json.loads(receipt.read_bytes())["launch"] == old_launch
        finally:
            old_companion.stdin.close()
            old_companion.wait(timeout=5)

    if surface == "release":
        with monkeypatch.context() as external:
            external.setattr(subprocess, "run", host.run_offline)
            code, result = run(mini, "switch", target, "--force", "--apply")
        assert code == 0 and result["verification"]["pin"] == target
    else:
        assert "replacement active" in host.launcher.replace_tab(
            host.home, host.root, day, replacement.at, force=True,
        )
    with (state / f"{day}.host.lock").open("a") as next_companion:
        fcntl.flock(next_companion, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_real_host_with_missing_installed_pin_rejects_sync_without_writes(
    tmp_path, monkeypatch, delivery_host,
):
    home = tmp_path.resolve()
    root, live, _, _, _ = frozen_bridge(home, [("600001.SH", "CN", "qualified")])
    delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    config = home / ".config/trend-animals"
    pin_file = config / "daily_release.py"
    monkeypatch.setattr(sys.modules["daily_release"], "__file__", str(pin_file),
                        raising=False)
    before = {path: path.read_bytes() for path in config.rglob("*") if path.is_file()}
    with pytest.raises(ValueError, match="installed daily release pin is unverified"):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH)
    after = {path: path.read_bytes() for path in config.rglob("*") if path.is_file()}
    assert after == before


@pytest.mark.parametrize(
    "evidence", ["truncated-transcript", "invalid-pending-journal"],
)
def test_refresh_keeps_pending_when_transcript_or_send_proof_is_unverified(
    tmp_path, monkeypatch, capsys, delivery_host, release_cli, evidence,
):
    from trend_v3.paper_authority import handoff_identity

    home = tmp_path.resolve()
    at = datetime.fromisoformat(f"{DAY}T00:00:00+08:00")
    root, live, _, _, _ = frozen_bridge(
        home, [("600001.SH", "CN", "qualified")], cutoff_at=at,
    )
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    receipt = state / f"{DAY}.paper-handoff.json"
    journal = state / f"{DAY}.paper-handoff-sends.json"
    if evidence == "truncated-transcript":
        [transcript] = (home / ".codex/sessions").glob("*.jsonl")
        with transcript.open("ab") as stream:
            stream.write(b'\n{"type":"response_item"\n')
    else:
        proof = root / "reports/_evidence" / DAY / "v02/report-verification.json"
        binding = handoff_identity(DAY, NATIVE_LAUNCH, json.loads(proof.read_bytes()))
        private_input(state, receipt.name, binding | {
            "status": "pending", "phase": "execution", "needs_notice": True,
        })
        private_input(state, journal.name, {
            f"{binding['token']}:execution": binding | {
                "phase": "execution", "request_outcome": "sent",
                "requested_at": at.timestamp(), "message_sha256": "invalid",
            },
        })
        journal_bytes = journal.read_bytes()

    reserve = delivery_host.reserve_delivery

    def refresh(*args, **kwargs):
        entry = reserve(*args, **kwargs)
        entry["holdings_refreshed"] = True
        return entry

    monkeypatch.setattr(delivery_host, "reserve_delivery", refresh)
    assert delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, at.timestamp(),
    )["uploaded"]
    assert json.loads(receipt.read_bytes())["status"] == "pending"
    assert boundary.wakes == []
    if evidence == "invalid-pending-journal":
        assert journal.read_bytes() == journal_bytes
    monkeypatch.setattr(release_cli, "report_cutoff_day", lambda: DAY)
    assert release_cli.main(["--home", str(home), "switch", "b" * 40]) == 1
    assert {"file": receipt.name, "kind": "paper-handoff"} in json.loads(
        capsys.readouterr().out,
    )["blockers"]


def change_test_conversation(tab):
    transcript = tab["session_path"]
    session = "00000000-0000-0000-0000-000000000099"
    header, *events = transcript.read_text().splitlines()
    header = json.loads(header)
    header["payload"]["id"] = session
    transcript = transcript.with_name(f"rollout-{session}.jsonl")
    transcript.write_text("\n".join([json.dumps(header), *events]) + "\n")
    tab["session_path"] = transcript


@pytest.mark.parametrize("changed_at", ["resume-before-close", "probe-before-send"])
def test_force_rechecks_the_original_conversation(
    host, replacement, monkeypatch, changed_at,
):
    intent_path = host.state / f"{replacement.day}.replace-intent.json"

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def change_session():
        change_test_conversation(host.actions.tabs[-1])

    def interrupt(path):
        if (
            path == intent_path
            and json.loads(path.read_bytes())["phase"] == "force-verified"
        ):
            raise KeyboardInterrupt

    def force():
        return host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at, force=True,
        )

    host.actions.on_kill = kill
    if changed_at == "resume-before-close":
        host.actions.after_write = interrupt
        with pytest.raises(KeyboardInterrupt):
            force()
        host.actions.after_write = lambda _: None
        change_session()
    else:
        original_probe = host.launcher.safe_wechat_probe

        def replace_during_probe():
            change_session()
            return original_probe()

        monkeypatch.setattr(host.launcher, "safe_wechat_probe", replace_during_probe)

    with pytest.raises(host.launcher.DispatchError, match="session.*unverified"):
        force()
    if changed_at == "resume-before-close":
        assert "tab.close" not in host.actions.tab_mutations
    assert host.actions.send_args == []


def set_confirmed_outage(host, day, at, monkeypatch):
    module = host.launcher.daily_wechat_probe
    probe = module.ProbeResult("mini_program_closed")
    monkeypatch.setattr(host.launcher, "probe_wechat_window", lambda: probe)
    module.update_probe_state(
        host.home, host.state / module.PROBE_STATE, probe, {}, day,
        at - timedelta(minutes=30), lambda *_: ("sent", None),
    )


def launcher_cli(host, monkeypatch, capsys, at, *argv, expected_code=0):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz) if tz else at.replace(tzinfo=None)

    with monkeypatch.context() as cli:
        cli.setattr(host.launcher, "__file__", str(host.config / "run-daily.py"))
        cli.setattr(host.launcher, "datetime", Clock)
        cli.setattr(Path, "home", classmethod(lambda _: host.home))
        cli.setattr(sys, "argv", ["run-daily.py", *argv])
        cli.setattr(os, "umask", lambda _: None)
        code = host.launcher.main()
    output = capsys.readouterr()
    assert code == expected_code, output
    return output.out


def make_previous_report_unavailable(host, at, monkeypatch, outgoing_status):
    from daily_handoff import original_owner

    outgoing = at.date().isoformat()
    assert host.launcher.run(
        host.home, outgoing, f"trend507-{outgoing}", False,
    ).startswith("tab created; terminal=")
    owner = json.loads((host.state / f"{outgoing}.launch.json").read_bytes())
    _, live = original_owner(host.home, host.root, owner)
    assert live["status"]["state"] == "done"
    terminal = owner["terminal"]
    native = subprocess.run

    def terminal_state(argv, **kwargs):
        result = native(argv, **kwargs)
        if argv[1:] == ["get", terminal, "--json"]:
            live = json.loads(result.stdout)
            if outgoing_status == "busy":
                live["status"]["state"] = "working"
            else:
                live["foreground"]["name"] = "unknown"
            result.stdout = json.dumps(live).encode()
        return result

    monkeypatch.setattr(subprocess, "run", terminal_state)


@pytest.mark.parametrize("outgoing_status", ["busy", "unverifiable"])
def test_opening_force_pauses_recovery_if_outgoing_original_is_unavailable(
    host, replacement, monkeypatch, capsys, outgoing_status,
):
    at = replacement.at.replace(minute=0)
    make_previous_report_unavailable(host, at, monkeypatch, outgoing_status)

    def kill(target):
        host.actions.terminal_states[target] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    day = replacement.day
    set_confirmed_outage(host, day, at, monkeypatch)
    result = json.loads(launcher_cli(
        host, monkeypatch, capsys, at, "--replace-tab", "--force", "--result-json",
    ))
    assert result["hourly_delivery"] == "skipped_paused"
    marker = host.state / f"{day}.scheduled-slot.json"
    assert json.loads(marker.read_bytes())["outcome"] == "skipped_paused"
    assert not host.actions.send_args
    assert host.launcher.scheduled(host.home, at) == "slot already handled"
    old_marker = json.loads(marker.read_bytes()) | {
        "outcome": "deferred_incident_recovery",
    }
    host.write_private(marker, old_marker)
    assert host.launcher.scheduled(host.home, at) == "visual checks paused"
    assert json.loads(marker.read_bytes())["outcome"] == "skipped_paused"
    assert not host.actions.send_args


@pytest.mark.parametrize("previous", ["busy", "unverifiable"])
def test_ordinary_opening_replacement_respects_busy_previous_day(
    host, replacement, monkeypatch, previous,
):
    launcher = host.launcher
    at = replacement.at
    make_previous_report_unavailable(host, at, monkeypatch, previous)
    probe = launcher.daily_wechat_probe
    monkeypatch.setattr(launcher, "probe_wechat_window",
                        lambda: probe.ProbeResult("window_visible", "11:42"))
    result = launcher.replace_tab(
        host.home, host.root, replacement.day, at, clock=lambda: at, result_json=True,
    )
    assert result["hourly_delivery"] == "sent"
    _, notice = host.actions.events[-1]
    assert "只核实当前可见的小程序" in notice
    assert "recover-collection --state" not in notice
    owner = json.loads(replacement.launch_path.read_bytes())
    with pytest.raises(ValueError, match="delivery is unverified"):
        probe.claim_collection_window(
            host.home, replacement.day, at, launch=owner["launch"], now=at,
        )


@pytest.mark.parametrize(("hour", "interrupted"), [
    (16, False), (17, False), (17, True),
])
def test_force_cli_delivers_eligible_incident_once_in_the_current_hour(
    host, replacement, monkeypatch, capsys, hour, interrupted,
):
    at = replacement.at.replace(hour=hour, minute=0 if hour == 16 else 20)
    resumed_at = at + timedelta(minutes=1)
    tick = at + timedelta(minutes=2 if interrupted else 1)
    day = replacement.day
    set_confirmed_outage(host, day, at, monkeypatch)
    slot = at.replace(minute=0)
    # An earlier scheduler tick reserved this hour on the outgoing launch.
    host.write_private(host.state / "scheduled-slot.json", {
        "slot": slot.isoformat(timespec="minutes"),
    })

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def force(when):
        return json.loads(launcher_cli(
            host, monkeypatch, capsys, when,
            "--replace-tab", "--force", "--result-json",
        ))

    host.actions.on_kill = kill
    if interrupted:
        marker = host.state / f"{day}.scheduled-slot.json"

        def stop_after_durable_send(path):
            if path != marker:
                return
            outcome = json.loads(path.read_bytes())["outcome"]
            if outcome == "sent":
                raise KeyboardInterrupt

        host.actions.after_write = stop_after_durable_send
        with pytest.raises(KeyboardInterrupt):
            force(at)
        host.actions.after_write = lambda _: None
        assert len(host.actions.send_args) == 1
    result = force(resumed_at if interrupted else at)
    assert result["complete"]
    assert result["hourly_delivery"] == "sent"
    current = json.loads(replacement.launch_path.read_bytes())
    [notice] = host.actions.send_args
    assert notice[-2] == current["terminal"]
    assert "恢复" in notice[-1] and "open_trend_pro.swift" in notice[-1]
    marker = host.state / f"{day}.scheduled-slot.json"
    assert json.loads(marker.read_bytes()) == {
        "day": day, "launch": current["launch"],
        "slot": slot.isoformat(timespec="minutes"), "outcome": "sent",
    }
    probe = host.launcher.daily_wechat_probe
    incident = probe.read_probe_state(host.state / probe.PROBE_STATE)["active_incident"]
    assert incident["recovery_outcome"] == "dispatched"
    assert incident["recovery_dispatched_at"] == at.isoformat()
    assert host.launcher.scheduled(host.home, at if not at.minute else tick) in (
        "slot already handled", "outside scheduled slot",
    )
    assert "outside scheduled slot" in launcher_cli(
        host, monkeypatch, capsys, tick + timedelta(minutes=4),
    )
    assert len(host.actions.send_args) == 1


def test_midhour_without_deferred_claim_does_not_backfill(
    host, replacement, monkeypatch, capsys,
):
    at = replacement.at + timedelta(hours=1, minutes=5)
    assert host.launcher.scheduled(host.home, at) == "outside scheduled slot"
    assert "outside scheduled slot" in launcher_cli(host, monkeypatch, capsys, at)
    assert not host.actions.send_args


@pytest.mark.parametrize("dest_change", ["session", "activity"])
def test_direct_opening_recovery_rechecks_destination_after_outgoing_lookup(
    host, replacement, monkeypatch, capsys, dest_change,
):
    at = replacement.at.replace(minute=0)
    outgoing_day = at.date().isoformat()
    assert host.launcher.run(
        host.home, outgoing_day, f"trend507-{outgoing_day}", False,
    ).startswith("tab created; terminal=")
    outgoing = json.loads((host.state / f"{outgoing_day}.launch.json").read_bytes())
    outgoing_pid = int(outgoing["terminal"][1:])
    changed = False
    saw_outgoing = False
    saw_replacement_after_outgoing = False

    def change_destination(pid):
        nonlocal changed, saw_outgoing, saw_replacement_after_outgoing
        if pid != outgoing_pid:
            saw_replacement_after_outgoing |= saw_outgoing
            return
        saw_outgoing = True
        if not saw_replacement_after_outgoing or changed:
            return
        changed = True
        if dest_change == "activity":
            host.actions.status = "working"
            return
        owner = json.loads(replacement.launch_path.read_bytes())
        [tab] = [item for item in host.actions.tabs if item["id"] == owner["tab"]]
        change_test_conversation(tab)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    host.actions.on_lsof = change_destination
    set_confirmed_outage(host, replacement.day, at, monkeypatch)
    launcher_cli(
        host, monkeypatch, capsys, at, "--replace-tab", "--force", "--result-json",
        expected_code=1,
    )
    assert changed
    assert host.actions.send_args == []


@pytest.mark.parametrize("surface", ["scheduled", "force"])
@pytest.mark.parametrize("change", ["session", "busy", "turn"])
def test_incident_recovery_rechecks_destination_after_focus(
    host, replacement, monkeypatch, surface, change,
):
    at = replacement.at.replace(hour=17, minute=0)
    set_confirmed_outage(host, replacement.day, at, monkeypatch)
    native = subprocess.run
    changed_terminal = None

    def focus_with_destination_change(argv, **kwargs):
        nonlocal changed_terminal
        result = native(argv, **kwargs)
        if Path(argv[0]).name == "herdr-app" and argv[1:] == ["status"]:
            owner = json.loads(replacement.launch_path.read_bytes())
            changed_terminal = owner["terminal"]
            if change == "session":
                [tab] = [
                    item for item in host.actions.tabs if item["id"] == owner["tab"]
                ]
                change_test_conversation(tab)
            elif change == "busy":
                host.actions.status = "working"
        elif change == "turn" and changed_terminal is not None:
            if argv[1:] == ["get", changed_terminal, "--json"]:
                current = json.loads(result.stdout)
                current["turn"] += 1
                result.stdout = json.dumps(current).encode()
        return result

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    monkeypatch.setattr(subprocess, "run", focus_with_destination_change)
    if surface == "scheduled":
        host.launcher.scheduled(host.home, at)
    else:
        host.launcher.replace_tab(
            host.home, host.root, replacement.day, at, force=True, result_json=True,
        )
    assert changed_terminal is not None
    assert host.actions.send_args == []


def test_direct_recovery_rechecks_destination_after_reserving_submission(
    host, replacement, monkeypatch,
):
    at = replacement.at.replace(hour=17, minute=20)
    set_confirmed_outage(host, replacement.day, at, monkeypatch)
    probe = host.launcher.daily_wechat_probe
    persist = probe.write_probe_state
    changed = False

    def switch_during_reservation(path, state):
        nonlocal changed
        persist(path, state)
        if path.name != probe.PROBE_STATE:
            return
        incident = state["active_incident"]
        if not changed and incident.get("recovery_outcome") == "dispatched":
            owner = json.loads(replacement.launch_path.read_bytes())
            [tab] = [item for item in host.actions.tabs if item["id"] == owner["tab"]]
            change_test_conversation(tab)
            changed = True

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    monkeypatch.setattr(probe, "write_probe_state", switch_during_reservation)
    result = host.launcher.replace_tab(
        host.home, host.root, replacement.day, at, force=True, result_json=True,
    )
    assert changed
    assert host.actions.send_args == []
    assert result["hourly_delivery"] == "not_sent"
    incident = probe.read_probe_state(host.state / probe.PROBE_STATE)["active_incident"]
    assert "recovery_dispatched_at" not in incident


@pytest.mark.parametrize(("change", "recovery"), [
    ("session", None), ("busy", None), ("turn", None),
    ("turn", "same_slot"), ("turn", "rollover"),
])
def test_forced_observation_rechecks_destination_after_reserving(
    host, replacement, monkeypatch, change, recovery,
):
    at = replacement.at.replace(hour=17, minute=20)
    day = replacement.day
    intent = host.state / f"{day}.replace-intent.json"
    marker = host.state / f"{day}.scheduled-slot.json"
    probe = host.launcher.daily_wechat_probe
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: probe.ProbeResult("window_visible"),
    )
    changed_terminal = None
    native = subprocess.run
    sync_directory = host.launcher.sync_directory
    sync_failed = fallback_failed = False

    def change_after_write(path):
        nonlocal changed_terminal
        if path != intent or changed_terminal is not None or (
            json.loads(intent.read_bytes())["hourly_sent"] != "unknown"
        ):
            return
        owner = json.loads(replacement.launch_path.read_bytes())
        changed_terminal = owner["terminal"]
        if change == "session":
            [tab] = [item for item in host.actions.tabs if item["id"] == owner["tab"]]
            change_test_conversation(tab)
        elif change == "busy":
            host.actions.status = "working"

    def terminal_readback(argv, **kwargs):
        result = native(argv, **kwargs)
        if change == "turn" and changed_terminal is not None:
            if argv[1:] == ["get", changed_terminal, "--json"]:
                current = json.loads(result.stdout)
                current["turn"] += 1
                result.stdout = json.dumps(current).encode()
        return result

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def fail_marker_sync(path):
        nonlocal sync_failed
        if (
            path == marker.parent and marker.exists() and not sync_failed
            and json.loads(marker.read_bytes())["outcome"] == "not_sent"
        ):
            sync_failed = True
            raise OSError("test rejection marker directory sync failed")
        sync_directory(path)

    def fail_marker_fallback(path):
        nonlocal fallback_failed
        if path == marker and sync_failed and not fallback_failed:
            fallback_failed = True
            raise OSError("test rejection marker fallback write failed")

    def force(when):
        return host.launcher.replace_tab(
            host.home, host.root, day, when, force=True, result_json=True,
        )

    monkeypatch.setattr(subprocess, "run", terminal_readback)
    host.actions.on_kill = kill
    host.actions.after_write = change_after_write
    if recovery is not None:
        with monkeypatch.context() as storage:
            storage.setattr(host.launcher, "sync_directory", fail_marker_sync)
            storage.setattr(host.actions, "on_write", fail_marker_fallback)
            with pytest.raises(host.launcher.DispatchError, match="OSError"):
                force(at)
        assert changed_terminal is not None
        assert sync_failed and fallback_failed
        assert host.actions.send_args == []
        saved_marker = json.loads(marker.read_bytes())
        assert saved_marker["outcome"] == "not_sent"
        saved_intent = intent.read_bytes()
        assert json.loads(saved_intent)["hourly_sent"] == "unknown"
        host.actions.after_write = lambda _: None
        monkeypatch.setattr(subprocess, "run", native)
        if recovery == "same_slot":
            assert force(at + timedelta(minutes=1))["hourly_delivery"] == "unknown"
            assert json.loads(marker.read_bytes())["outcome"] == "unknown"
            assert json.loads(intent.read_bytes())["hourly_sent"] == "unknown"
        else:
            with pytest.raises(
                host.launcher.DispatchError, match="hourly outcome.*unverified",
            ):
                force(at + timedelta(days=1))
            assert intent.read_bytes() == saved_intent
        assert host.actions.send_args == []
        assert saved_marker["correction_token"] != json.loads(saved_intent).get(
            "confirmed_not_sent",
        )
        return

    result = force(at)
    assert changed_terminal is not None
    assert host.actions.send_args == []
    assert result["hourly_delivery"] == "not_sent"
    assert json.loads(marker.read_bytes())["outcome"] == "not_sent"
    assert json.loads(intent.read_bytes())["hourly_sent"] is False


@pytest.mark.parametrize("incident", [False, True])
@pytest.mark.parametrize("failure", [
    "intent_write", "intent_after_write", "corrective_write", "corrective_after_write",
    "correction_and_fallback", "correction_intent_write",
    "correction_intent_after_write", "send_timeout",
])
def test_force_retries_only_a_durably_corrected_pre_send_reservation(
    host, replacement, monkeypatch, incident, failure,
):
    at = replacement.at.replace(hour=17, minute=20)
    day = replacement.day
    intent = host.state / f"{day}.replace-intent.json"
    marker = host.state / f"{day}.scheduled-slot.json"
    probe = host.launcher.daily_wechat_probe
    probe_path = host.state / probe.PROBE_STATE
    if incident:
        set_confirmed_outage(host, day, at, monkeypatch)
    else:
        monkeypatch.setattr(
            host.launcher, "probe_wechat_window",
            lambda: probe.ProbeResult("window_visible"),
        )
    before = probe.read_probe_state(probe_path)["active_incident"]
    intent_failed = correction_failed = fallback_failed = confirmation_failed = False
    intent_fault = failure.startswith("correction_intent_")
    unconfirmed = failure == "correction_and_fallback" or intent_fault
    sync_directory = host.launcher.sync_directory

    def fail_reservation_write(path):
        nonlocal intent_failed, correction_failed, fallback_failed, confirmation_failed
        if path not in (intent, marker) or not marker.exists():
            return
        outcome = json.loads(marker.read_bytes())["outcome"]
        if (
            path == marker and outcome == "not_sent" and not fallback_failed
            and (correction_failed or confirmation_failed)
            and unconfirmed
        ):
            fallback_failed = True
            raise OSError("test fallback marker write failed before replacement")
        if (
            path == intent and outcome == "not_sent" and intent_failed
            and failure == "correction_intent_write" and not confirmation_failed
        ):
            confirmation_failed = True
            raise OSError("test confirmation write failed before replacement")
        if outcome != "unknown":
            return
        if path == intent and not intent_failed and failure != "intent_after_write":
            intent_failed = True
            raise OSError("test intent write failed before submission")
        if path == marker and intent_failed and not correction_failed and (
            failure == "corrective_write"
        ):
            correction_failed = True
            raise OSError("test corrective marker write failed")

    def fail_after_reservation_write(path):
        nonlocal intent_failed, correction_failed, confirmation_failed
        if (
            path == intent and failure == "intent_after_write" and not intent_failed
            and json.loads(intent.read_bytes())["hourly_sent"] == "unknown"
        ):
            intent_failed = True
            raise OSError("test intent sync failed after replacement")
        if (
            path == marker and failure == "corrective_after_write" and intent_failed
            and not correction_failed
            and json.loads(marker.read_bytes())["outcome"] == "not_sent"
        ):
            correction_failed = True
            raise OSError("test corrective marker sync failed after replacement")
        if (
            path == intent and failure == "correction_intent_after_write"
            and not confirmation_failed
            and "confirmed_not_sent" in json.loads(intent.read_bytes())
        ):
            confirmation_failed = True
            raise OSError("test confirmation sync failed after replacement")

    def fail_directory_sync(path):
        nonlocal correction_failed
        if (
            failure == "correction_and_fallback" and path == marker.parent
            and intent_failed and not correction_failed
            and json.loads(marker.read_bytes())["outcome"] == "not_sent"
        ):
            correction_failed = True
            raise OSError("test corrective marker directory sync failed")
        sync_directory(path)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def force(when):
        return host.launcher.replace_tab(
            host.home, host.root, day, when, force=True, result_json=True,
        )

    host.actions.on_kill = kill
    if failure == "send_timeout":
        host.actions.send_timeout = True
        assert force(at)["hourly_delivery"] == "unknown"
        assert len(host.actions.send_args) == 1
    else:
        host.actions.on_write = fail_reservation_write
        host.actions.after_write = fail_after_reservation_write
        monkeypatch.setattr(host.launcher, "sync_directory", fail_directory_sync)
        with pytest.raises(host.launcher.DispatchError, match="OSError"):
            force(at)
        assert intent_failed
        assert host.actions.send_args == []
        assert probe.read_probe_state(probe_path)["active_incident"] == before

    corrected = failure.startswith("intent_")
    saved_marker = json.loads(marker.read_bytes())
    saved_intent = json.loads(intent.read_bytes())
    host.actions.on_write = lambda _: None
    host.actions.after_write = lambda _: None
    monkeypatch.setattr(host.launcher, "sync_directory", sync_directory)
    host.actions.send_timeout = False
    result = force(at + timedelta(minutes=1))
    assert result["hourly_delivery"] == ("sent" if corrected else "unknown")
    assert len(host.actions.send_args) == int(corrected or failure == "send_timeout")
    assert intent.exists() != corrected
    assert correction_failed == (
        failure.startswith("corrective_") or failure == "correction_and_fallback"
    )
    assert confirmation_failed == intent_fault
    assert fallback_failed == unconfirmed
    assert saved_marker["outcome"] == (
        "not_sent" if corrected or unconfirmed else "unknown"
    )
    if corrected:
        assert saved_marker["correction_token"] == saved_intent["confirmed_not_sent"]
    if unconfirmed:
        token = saved_marker["correction_token"]
        assert token != saved_intent.get("confirmed_not_sent")
        assert json.loads(marker.read_bytes())["outcome"] == "unknown"
        assert json.loads(intent.read_bytes())["hourly_sent"] == "unknown"


def test_direct_recovery_retries_a_proven_pre_send_focus_failure(
    host, replacement, monkeypatch, capsys,
):
    at = replacement.at.replace(hour=17, minute=20)
    day = replacement.day
    set_confirmed_outage(host, day, at, monkeypatch)
    probe = host.launcher.daily_wechat_probe
    probe_path = host.state / probe.PROBE_STATE
    original_incident = probe.read_probe_state(probe_path)["active_incident"]
    reserve_attempts = []
    persist_probe = probe.write_probe_state
    native = subprocess.run
    failure = True

    def observe_reservations(path, state):
        persist_probe(path, state)
        if path != probe_path:
            return
        incident = state["active_incident"]
        if incident.get("recovery_outcome") == "dispatched":
            reserve_attempts.append(incident["recovery_dispatched_at"])

    def unavailable_focus(argv, **kwargs):
        nonlocal failure
        if failure and Path(argv[0]).name == "herdr-app" and argv[1:] == ["status"]:
            failure = False
            raise subprocess.CalledProcessError(1, argv)
        return native(argv, **kwargs)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    monkeypatch.setattr(subprocess, "run", unavailable_focus)
    monkeypatch.setattr(probe, "write_probe_state", observe_reservations)
    args = ("--replace-tab", "--force", "--result-json")
    launcher_cli(host, monkeypatch, capsys, at, *args, expected_code=1)
    assert not failure
    assert host.actions.send_args == []
    marker = host.state / f"{day}.scheduled-slot.json"
    intent = host.state / f"{day}.replace-intent.json"
    assert json.loads(marker.read_bytes())["outcome"] == "not_sent"
    assert json.loads(intent.read_bytes())["hourly_sent"] is False
    assert reserve_attempts == []
    assert probe.read_probe_state(probe_path)["active_incident"] == original_incident
    retry_at = at + timedelta(minutes=1)
    result = json.loads(launcher_cli(
        host, monkeypatch, capsys, retry_at, *args,
    ))
    assert result["hourly_delivery"] == "sent"
    [notice] = host.actions.send_args
    assert "恢复" in notice[-1]
    assert reserve_attempts == [retry_at.isoformat()]
    final_incident = probe.read_probe_state(probe_path)["active_incident"]
    assert final_incident == original_incident | {
        "recovery_outcome": "dispatched",
        "recovery_dispatched_at": retry_at.isoformat(),
    }
    assert not intent.exists()


@pytest.mark.parametrize("send_started", [False, True])
def test_direct_recovery_retains_its_incident_only_when_send_may_have_started(
    host, replacement, monkeypatch, send_started,
):
    at = replacement.at.replace(hour=17, minute=20)
    day = replacement.day
    set_confirmed_outage(host, day, at, monkeypatch)
    probe = host.launcher.daily_wechat_probe
    probe_path = host.state / probe.PROBE_STATE
    initial = probe.read_probe_state(probe_path)["active_incident"]
    native = subprocess.run

    def send_boundary(argv, **kwargs):
        if not send_started and Path(argv[0]).name == "hc" and argv[1] == "send":
            raise FileNotFoundError(2, "test send not started", str(argv[0]))
        return native(argv, **kwargs)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    host.actions.send_timeout = send_started
    monkeypatch.setattr(subprocess, "run", send_boundary)
    result = host.launcher.replace_tab(
        host.home, host.root, day, at, force=True, result_json=True,
    )
    attempted = probe.read_probe_state(probe_path)["active_incident"]
    if send_started:
        assert result["hourly_delivery"] == "unknown"
        assert attempted == initial | {
            "recovery_outcome": "dispatched", "recovery_dispatched_at": at.isoformat(),
        }
        host.actions.send_timeout = False
        retried = host.launcher.replace_tab(
            host.home, host.root, day, at + timedelta(minutes=1),
            force=True, result_json=True,
        )
        assert retried["hourly_delivery"] == "unknown"
        assert probe.read_probe_state(probe_path)["active_incident"] == attempted
        assert len(host.actions.send_args) == 1
    else:
        assert result["hourly_delivery"] == "not_sent"
        assert attempted == initial
        assert host.actions.send_args == []


@pytest.mark.parametrize("stale_marker", [False, True])
def test_force_cli_establishes_current_no_qr_notice_slot(
    host, replacement, monkeypatch, capsys, stale_marker,
):
    scripts = HOST.parent / ".agents/skills/wechat-remote-recovery/scripts"
    monkeypatch.syspath_prepend(str(scripts))
    import deliver_qr

    at = replacement.at.replace(hour=17, minute=20)
    current = at.replace(minute=0).isoformat(timespec="minutes")
    stale = (at - timedelta(hours=1)).replace(minute=0).isoformat(timespec="minutes")
    marker = host.state / "scheduled-slot.json"
    if stale_marker:
        host.write_private(marker, {"slot": stale})
    else:
        marker.unlink(missing_ok=True)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    set_confirmed_outage(host, replacement.day, at, monkeypatch)
    result = json.loads(launcher_cli(
        host, monkeypatch, capsys, at, "--replace-tab", "--force", "--result-json",
    ))
    assert result["hourly_delivery"] == "sent"
    [notice] = host.actions.send_args
    assert "open_trend_pro.swift" in notice[-1]

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return at.astimezone(tz)

    config = host.config / "wechat-alert.json"
    host.write_private(config, {
        "type": "feishu_app", "app_id": "fixture_app", "app_secret": "fixture_secret",
        "receive_id_type": "open_id", "receive_id": "fixture_recipient",
    })
    messages = []

    def transport(url, body, _headers, _timeout):
        if url.endswith("/tenant_access_token/internal"):
            return b'{"code":0,"tenant_access_token":"fixture_token"}'
        assert url.endswith("/im/v1/messages?receive_id_type=open_id")
        messages.append(json.loads(body))
        return b'{"code":0,"data":{"message_id":"fixture-message"}}'

    monkeypatch.setattr(deliver_qr, "datetime", Clock)
    monkeypatch.setattr(deliver_qr, "_default_http_transport", transport)
    monkeypatch.setenv("HOME", str(host.home))

    def send(slot):
        code = deliver_qr.main([
            "feishu-notice", "--slot", slot, "--config", str(config),
        ])
        return code, json.loads(capsys.readouterr().out)["status"]

    assert send(stale) == (1, "invalid_input")
    assert send(current) == (0, "sent")
    assert send(current) == (1, "slot_reserved")
    assert len(messages) == 1


@pytest.fixture
def legacy_boot(host, monkeypatch):
    home = host.home
    at = datetime.fromisoformat(f"{DAY}T08:00+08:00")
    launch_file = host.state / f"{DAY}.launch.json"
    host.state.rmdir()  # The boot fixture creates the initial state directory.
    with monkeypatch.context() as boot, synthetic_delivery_host(boot) as helper:
        root, live, _, _, _ = frozen_bridge(
            home, [("600001.SH", "CN", "qualified")],
            cutoff_at=at - timedelta(minutes=5),
        )
        boundary = delivery_boundaries(home, root, live, helper, boot)
        run_delivery = subprocess.run
        metadata = helper.metadata
        release = helper.PIN
        boot.setattr(helper.time, "time", lambda: at.timestamp())
        launch_file.unlink()
        [result], code = helper.boot_sync(home, at)
        assert code == 0 and result["uploaded"]
    ledger = host.state / f"{DAY}.deliveries.json"
    upload = host.state / f"{DAY}.upload.json"
    legacy = json.loads(ledger.read_bytes())
    original_receipt = json.loads(upload.read_bytes())
    assert legacy["launch"] == f"host-recovery-{DAY}"
    assert not launch_file.exists()
    assert not (host.state / f"{DAY}.replace-intent.json").exists()
    assert host.tick(f"{DAY}T08:00:00").startswith("tab created; terminal=")
    owner = json.loads(launch_file.read_bytes())

    def sync(launch, when, *, rollback=False, history_fault=None):
        with monkeypatch.context() as checks, synthetic_delivery_host(checks) as helper:
            checks.setattr(subprocess, "run", run_delivery)
            reader = sys.modules["daily_sync"]
            checks.setattr(reader, "metadata", metadata)
            checks.setattr(helper, "metadata", metadata)
            if history_fault is not None:
                save_history = reader.save_history

                def fail_history_write(home, history):
                    if history_fault == "after_replace":
                        save_history(home, history)
                    raise OSError("test adoption history write failed")

                checks.setattr(reader, "save_history", fail_history_write)
            if rollback:
                checks.setattr(helper, "delivery_origin_launch", rollback_entry_launch)
                checks.setattr(
                    sys.modules["daily_sync"], "delivery_origin_launch",
                    rollback_entry_launch,
                )
            return helper.host_sync_once(home, DAY, launch, when.timestamp())

    def read_delivery(launch, when):
        with monkeypatch.context() as checks, synthetic_delivery_host(checks):
            reader = sys.modules["daily_sync"]
            checks.setattr(reader, "metadata", metadata)
            checks.setattr(reader.time, "time", lambda: when.timestamp())
            return reader.sync_report(
                home, DAY, original_receipt["revision"], None, launch,
            )

    def assert_rollback_readable(owner, when):
        from trend_v3.paper_authority import read_json

        launch = owner["launch"]
        saved_ledger, saved_upload = ledger.read_bytes(), upload.read_bytes()
        history = validate_rollback_delivery_history(
            read_json(ledger), DAY, launch, legacy["identity"],
        )
        receipt = read_json(upload)
        entry = next(
            item for item in history["entries"]
            if item["revision"] == receipt["revision"]
        )
        with monkeypatch.context() as checks, synthetic_delivery_host(checks) as helper:
            reader = sys.modules["daily_sync"]
            checks.setattr(reader, "metadata", metadata)
            checks.setattr(reader, "delivery_origin_launch", rollback_entry_launch)
            checks.setattr(reader.time, "time", lambda: when.timestamp())
            result = reader.sync_report(home, DAY, receipt["revision"], None, launch)
            assert result["uploaded"] and result["path"] == original_receipt["path"]
            assert reader.receipt_destination(home, DAY, launch, receipt) == (
                Path(original_receipt["path"])
            )
            origin = rollback_entry_launch(entry, launch)
            assert not (entry["release"] == helper.PIN and origin == launch)
            assert helper.original_confirmation(
                upload, boundary.cloud, entry, DAY, origin, when.timestamp(),
            ) == original_receipt["timestamp"]
        assert receipt["launch"] == entry["launch"] == "0" * 32
        assert ledger.read_bytes() == saved_ledger
        assert upload.read_bytes() == saved_upload
        assert not boundary.wakes
        assert not (host.state / f"{DAY}.paper-handoff.json").exists()

    return SimpleNamespace(
        at=at, ledger=ledger, history=legacy, owner=owner, launch_file=launch_file,
        upload=upload, receipt=original_receipt,
        assert_rollback_readable=assert_rollback_readable,
        sync=sync, read_delivery=read_delivery, wakes=boundary.wakes, release=release,
    )


def test_host_sync_rejects_conflicting_legacy_entry_before_adoption(host, legacy_boot):
    history = legacy_boot.history
    history["entries"][0]["launch"] = legacy_boot.owner["launch"]
    host.write_private(legacy_boot.ledger, history)
    original = legacy_boot.ledger.read_bytes()
    with pytest.raises(ValueError, match="legacy delivery ownership is unverified"):
        legacy_boot.sync(
            legacy_boot.owner["launch"], legacy_boot.at + timedelta(minutes=1),
        )
    assert legacy_boot.ledger.read_bytes() == original
    assert not legacy_boot.wakes
    assert not (host.state / f"{DAY}.paper-handoff.json").exists()


@pytest.mark.parametrize("history_fault", ["before_replace", "after_replace"])
def test_host_sync_preserves_legacy_confirmation_after_adoption_write_failure(
    host, legacy_boot, history_fault,
):
    launch = legacy_boot.owner["launch"]
    original_ledger = legacy_boot.ledger.read_bytes()
    failed_at = legacy_boot.at + timedelta(minutes=1)
    with pytest.raises(OSError, match="test adoption history write failed"):
        legacy_boot.sync(launch, failed_at, history_fault=history_fault)

    status = json.loads((host.state / f"{DAY}.host-status.json").read_bytes())
    assert status["status"] == "pending"
    sentinel = "0" * 32
    receipt = json.loads(legacy_boot.upload.read_bytes())
    if history_fault == "before_replace":
        assert legacy_boot.ledger.read_bytes() == original_ledger
        assert receipt == legacy_boot.receipt
    else:
        assert receipt == legacy_boot.receipt | {"launch": sentinel}
    assert receipt["uploaded"] and receipt["bytes_verified"]
    assert not legacy_boot.wakes

    retried_at = failed_at + timedelta(minutes=1)
    result = legacy_boot.sync(launch, retried_at)
    assert result["uploaded"] and result["launch"] == sentinel
    assert result["path"] == legacy_boot.receipt["path"]
    assert result["timestamp"] == legacy_boot.receipt["timestamp"]
    legacy_boot.assert_rollback_readable(legacy_boot.owner, retried_at)
    assert not legacy_boot.wakes
    assert not (host.state / f"{DAY}.paper-handoff.json").exists()


def test_host_sync_invalidates_adopted_receipt_on_share_pin_mismatch(host, legacy_boot):
    launch = legacy_boot.owner["launch"]
    adopted_at = legacy_boot.at + timedelta(minutes=1)
    adopted = legacy_boot.sync(launch, adopted_at)
    assert adopted["uploaded"] and adopted["launch"] == "0" * 32
    denied_at = adopted_at + timedelta(minutes=1)
    assert legacy_boot.read_delivery(launch, denied_at)["uploaded"] is True

    pin = host.state / f"{DAY}.share.json"
    identity = json.loads(pin.read_bytes())
    host.write_private(pin, identity | {"inode": identity["inode"] + 1})
    with pytest.raises(ValueError, match="approved share identity changed") as denied:
        legacy_boot.sync(launch, denied_at)
    assert type(denied.value).__name__ == "SyncDenied"

    assert legacy_boot.read_delivery(launch, denied_at)["uploaded"] is False
    assert json.loads(legacy_boot.upload.read_bytes())["uploaded"] is False
    status = json.loads((host.state / f"{DAY}.host-status.json").read_bytes())
    assert status["status"] == "denied"
    assert not legacy_boot.wakes


def validate_rollback_delivery_history(history, day, launch, identity):
    """Validate the ledger format accepted by daily_sync.py at 6e63d136."""

    def native_launch_id(value):
        return (
            isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None
        )

    identity_keys = ("path", "device", "inode", "owner", "role")
    if (
        not isinstance(history, dict)
        or history.get("schema") != 1
        or history.get("day") != day
        or history.get("launch") != launch
        or history.get("identity") != {key: identity[key] for key in identity_keys}
        or not isinstance(history.get("entries"), list)
    ):
        raise ValueError("host delivery history scope changed")
    prior = history.get("prior_launches", [])
    if not isinstance(prior, list) or not all(native_launch_id(item) for item in prior):
        raise ValueError("invalid host delivery launch history")

    basename_pattern = re.escape(day) + r"(?:-v([2-9]|[1-9][0-9]+))?\.html"
    names = set()
    for entry in history["entries"]:
        if not isinstance(entry, dict):
            raise ValueError("invalid host delivery entry")
        if (
            "launch" in entry and not native_launch_id(entry["launch"])
            or prior and entry.get("launch") not in (launch, *prior)
        ):
            raise ValueError("invalid host delivery launch")
        name = entry.get("basename")
        matched_name = re.fullmatch(basename_pattern, name or "")
        if matched_name is None:
            raise ValueError("invalid host delivery basename")
        int(matched_name[1] or "1")
        if name in names or entry.get("origin") != "host Foundation":
            raise ValueError("invalid host delivery history")
        names.add(name)
        for field, length in (
            ("sha256", 64),
            ("source_sha256", 64),
            ("release", 40),
            ("projection_sha256", 64),
            ("selection_sha256", 64),
            ("fees_sha256", 64),
        ):
            if not re.fullmatch(rf"[0-9a-f]{{{length}}}", entry.get(field, "")):
                raise ValueError("invalid host delivery binding")

        confirmation = entry.get("preserved_confirmation", 0)
        events = entry.get("manual_events", [])
        if (
            not re.fullmatch(r"v[0-9]{2,}", entry.get("revision", ""))
            or entry.get("status") not in ("reserved", "pending", "uploaded")
            or type(entry.get("manual_refreshed", False)) is not bool
            or not (
                type(confirmation) in (int, float)
                and 0 <= confirmation <= sys.float_info.max
                and math.isfinite(confirmation)
            )
            or not isinstance(events, list)
            or not all(
                isinstance(event, str) and re.fullmatch(r"[0-9a-f]{64}", event)
                for event in events
            )
        ):
            raise ValueError("invalid host delivery state")
    return history


def rollback_entry_launch(existing, launch):
    return existing.get("launch", launch) if existing else launch


def test_scheduler_adopts_legacy_delivery_on_the_next_hour(host, legacy_boot):
    assert host.tick(f"{DAY}T09:00:00") == "scheduled notice submitted"
    [notice] = host.actions.send_args
    assert notice[-2] == legacy_boot.owner["terminal"]
    history = json.loads(legacy_boot.ledger.read_bytes())
    assert history["launch"] == legacy_boot.owner["launch"]


def test_adopted_legacy_delivery_readable_by_rollback(host, legacy_boot):
    from daily_sync import delivery_history

    from trend_v3.paper_authority import read_json

    first = legacy_boot.owner
    legacy = legacy_boot.history
    with (host.state / f"{DAY}.sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        delivery_history(
            host.home, DAY, first["launch"], legacy["identity"], adopt_legacy=True,
        )
    baseline_reader_at = legacy_boot.at + timedelta(minutes=1)
    legacy_boot.assert_rollback_readable(first, baseline_reader_at)
    assert read_json(legacy_boot.upload) == legacy_boot.receipt | {"launch": "0" * 32}
    history = validate_rollback_delivery_history(
        read_json(legacy_boot.ledger), DAY, first["launch"], legacy["identity"],
    )
    assert history == delivery_history(
        host.home, DAY, first["launch"], legacy["identity"],
    )
    assert history["legacy_recovery_launch"] == legacy["launch"]
    sentinel = "0" * 32
    assert not any(
        entry["release"] == legacy_boot.release
        and rollback_entry_launch(entry, first["launch"]) == first["launch"]
        for entry in history["entries"]
    )
    assert history["prior_launches"] == [sentinel]
    assert history["entries"] == [
        entry | {"launch": sentinel, "legacy_recovery_launch": legacy["launch"]}
        for entry in legacy["entries"]
    ]
    with pytest.raises(ValueError, match="invalid host delivery launch history"):
        validate_rollback_delivery_history(
            history | {"prior_launches": [legacy["launch"]]},
            DAY, first["launch"], legacy["identity"],
        )
    with pytest.raises(ValueError, match="invalid host delivery launch$"):
        validate_rollback_delivery_history(
            history | {"entries": [
                entry | {"launch": legacy["launch"]} for entry in history["entries"]
            ]},
            DAY, first["launch"], legacy["identity"],
        )
    result = legacy_boot.sync(first["launch"], legacy_boot.at + timedelta(minutes=2))
    assert result["uploaded"] and result["launch"] == sentinel
    assert result["timestamp"] == legacy_boot.receipt["timestamp"]
    result = legacy_boot.sync(
        first["launch"], legacy_boot.at + timedelta(minutes=3), rollback=True,
    )
    assert result["uploaded"] and result["release"] == legacy_boot.release
    assert result["launch"] == sentinel
    assert not legacy_boot.wakes
    assert not (host.state / f"{DAY}.paper-handoff.json").exists()

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    receipt_before_force = legacy_boot.upload.read_bytes()
    at = legacy_boot.at + timedelta(minutes=4)
    assert "replacement active" in host.launcher.replace_tab(
        host.home, host.root, DAY, at, force=True,
    )
    second = json.loads(legacy_boot.launch_file.read_bytes())
    assert second["launch"] != first["launch"]
    assert legacy_boot.upload.read_bytes() == receipt_before_force
    legacy_boot.assert_rollback_readable(second, at)
    history = validate_rollback_delivery_history(
        read_json(legacy_boot.ledger), DAY, second["launch"], legacy["identity"],
    )
    assert history["prior_launches"] == [sentinel, first["launch"]]
    for entry in history["entries"]:
        assert entry["launch"] == sentinel
        assert entry["legacy_recovery_launch"] == legacy["launch"]
        assert not (
            entry["release"] == legacy_boot.release
            and rollback_entry_launch(entry, second["launch"]) == second["launch"]
        )
    result = legacy_boot.sync(second["launch"], at + timedelta(minutes=1))
    assert result["uploaded"] and result["launch"] == sentinel
    assert result["timestamp"] == legacy_boot.receipt["timestamp"]
    result = legacy_boot.sync(
        second["launch"], at + timedelta(minutes=2), rollback=True,
    )
    assert result["uploaded"] and result["release"] == legacy_boot.release
    assert result["launch"] == sentinel
    assert not legacy_boot.wakes
    assert not (host.state / f"{DAY}.paper-handoff.json").exists()


@pytest.mark.parametrize("placement", ["current", "prior_launches", "entry"])
def test_reserved_legacy_launch_requires_historical_provenance(legacy_boot, placement):
    from daily_sync import validate_delivery_history

    sentinel = "0" * 32
    launch = sentinel if placement == "current" else legacy_boot.owner["launch"]
    history = legacy_boot.history | {"launch": launch}
    if placement == "prior_launches":
        history["prior_launches"] = [sentinel]
    if placement != "current":
        history["entries"] = [
            entry | {"launch": sentinel} for entry in history["entries"]
        ]
    with pytest.raises(ValueError, match="legacy"):
        validate_delivery_history(history, DAY, launch, history["identity"])


def test_scheduler_waits_for_launch_and_ledger_to_agree(host, replacement):
    at = replacement.at.replace(hour=17, minute=0)
    history = replacement.history
    host.write_private(replacement.history_path, history | {"launch": "a" * 32})
    assert host.launcher.scheduled(host.home, at) == (
        "replacement ownership transfer pending"
    )
    assert not host.actions.send_args
    host.write_private(replacement.history_path, history)
    assert host.launcher.scheduled(host.home, at) == "scheduled notice submitted"
    assert len(host.actions.send_args) == 1


@pytest.mark.parametrize("ledger_removed", [False, True])
def test_unknown_force_send_reserves_its_slot_and_requires_its_committed_history(
    host, replacement, ledger_removed,
):
    at = replacement.at.replace(hour=17, minute=0)
    day = replacement.day
    intent = host.state / f"{day}.replace-intent.json"
    marker = host.state / f"{day}.scheduled-slot.json"

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def force():
        return host.launcher.replace_tab(host.home, host.root, day, at, force=True)

    host.actions.on_kill = kill
    host.actions.send_timeout = True
    with pytest.raises(host.launcher.DispatchError, match="unverified"):
        force()
    saved_intent, saved_marker = intent.read_bytes(), marker.read_bytes()
    assert json.loads(saved_intent)["phase"] == "force-committed"
    assert json.loads(saved_intent)["hourly_sent"] == "unknown"
    assert json.loads(saved_marker)["outcome"] == "unknown"
    current = json.loads(replacement.launch_path.read_bytes())
    history = json.loads(replacement.history_path.read_bytes())
    assert history["launch"] == current["launch"]
    assert host.launcher.scheduled(host.home, at) == "slot already handled"
    host.actions.send_timeout = False
    with pytest.raises(host.launcher.DispatchError, match="unverified"):
        force()
    assert len(host.actions.send_args) == 1
    if ledger_removed:
        replacement.history_path.unlink()
    following_hour = host.launcher.scheduled(host.home, at + timedelta(hours=1))
    if ledger_removed:
        assert following_hour == "replacement ownership transfer pending"
        assert len(host.actions.send_args) == 1
    else:
        assert following_hour == "scheduled notice submitted"
        _, following = host.actions.send_args
        assert following[-2] == current["terminal"] and "T18:00" in following[-1]
    assert intent.read_bytes() == saved_intent
    assert marker.read_bytes() == saved_marker


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("outcome", ["sent", "not_sent", "unknown", "grant_failed"])
def test_replacement_lost_window_has_no_login_authority(
    host, replacement, monkeypatch, force, outcome,
):
    at = replacement.at.replace(hour=17, minute=0)
    day = replacement.day
    grant = host.state / f"{day}.collection-17.json"
    probe_module = host.launcher.daily_wechat_probe
    closed = probe_module.ProbeResult("mini_program_closed")
    visible = probe_module.ProbeResult("window_visible", "10:20")
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window", lambda: closed if force else visible,
    )

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def sending():
        if grant.exists():
            assert json.loads(grant.read_bytes())["launch"] is None
        if outcome == "not_sent":
            raise host.launcher.HerdrNotExecuted("notice was not sent")

    def write(path, value):
        if path == grant and value["launch"] is not None and outcome == "grant_failed":
            raise PermissionError("grant unavailable")
        real_write(path, value)

    real_write = probe_module.write_probe_state
    monkeypatch.setattr(probe_module, "write_probe_state", write)
    host.actions.on_kill = kill
    host.actions.on_send = sending
    host.actions.send_timeout = outcome == "unknown"
    result = host.launcher.replace_tab(
        host.home, host.root, day, at, force=force, result_json=True, clock=lambda: at,
    )
    expected = "sent" if outcome == "grant_failed" else outcome
    assert result["hourly_delivery"] == expected
    [notice] = host.actions.send_args
    assert "仅恢复已登录窗口" in notice[-1]
    assert all(forbidden not in notice[-1] for forbidden in (
        "capture_wechat_qr.py", "deliver_qr.py", "open_trend_pro.swift",
    ))
    current = json.loads(replacement.launch_path.read_bytes())
    assert notice[-2] == current["terminal"]
    assert json.loads(grant.read_bytes())["launch"] == (
        current["launch"] if outcome == "sent" else None
    )
    if expected == "sent":
        assert not (host.state / f"{day}.replace-intent.json").exists()


def test_unknown_ordinary_send_reserves_its_slot_and_allows_the_next_hour(
    host, replacement,
):
    at = replacement.at.replace(hour=17, minute=0)
    intent = host.state / f"{replacement.day}.replace-intent.json"
    host.actions.send_timeout = True
    result = host.launcher.replace_tab(
        host.home, host.root, replacement.day, at, result_json=True,
    )
    assert result["hourly_delivery"] == "unknown" and result["old_tab_closed"]
    saved = intent.read_bytes()
    record = json.loads(saved)
    assert record["phase"] == "verified"
    owner = json.loads(replacement.launch_path.read_bytes())
    assert record["new"] == owner
    history = json.loads(replacement.history_path.read_bytes())
    assert history["launch"] == owner["launch"]
    host.actions.send_timeout = False
    host.launcher.scheduled(host.home, at)
    assert len(host.actions.send_args) == 1
    assert host.launcher.scheduled(host.home, at + timedelta(hours=1)) == (
        "scheduled notice submitted"
    )
    _, following = host.actions.send_args
    assert following[-2] == owner["terminal"] and "T18:00" in following[-1]
    assert intent.read_bytes() == saved


def test_force_refuses_duplicate_when_its_pane_disappears_before_verification(
    host, replacement, monkeypatch,
):
    old = replacement.launch
    host.actions.launches["t2"] = old["argv"].copy()
    duplicate = {
        "id": "duplicate", "name": old["name"],
        "terminals": [{"terminal": "t2", "pane": "duplicate-pane"}],
    }
    host.actions.tabs.append(duplicate)
    listings = 0
    native = subprocess.run

    def inventory(argv, **kwargs):
        nonlocal listings
        if str(argv[0]).endswith("/herdr-app") and argv[1:] == ["ls"]:
            listings += 1
            # Verify space, capture intake, then re-read before ownership checks.
            if listings == 3:
                duplicate["terminals"].clear()
        return native(argv, **kwargs)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    monkeypatch.setattr(subprocess, "run", inventory)
    host.actions.on_kill = kill
    with pytest.raises(host.launcher.DispatchError, match="changed during replacement"):
        host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at, force=True,
        )
    assert listings >= 3
    assert host.actions.core_mutations == host.actions.tab_mutations == []


def test_force_switch_refuses_busy_companion_before_creating_backup(mini):
    target = next_release(mini)
    code, first = run(mini, "switch", target, "--apply")
    assert code == 0, first
    (mini.service / "src/trend_v3/__init__.py").write_text("VERSION = 3\n")
    later = commit(mini.repo, "later release")
    backups = mini.config / "release-backups"
    original = set(backups.iterdir())
    with (mini.state / f"{mini.today}.host.lock").open("a") as lease:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        preview = run(mini, "switch", later, "--force")
        applied = run(mini, "switch", later, "--force", "--apply")
        assert preview[0] == applied[0] == 1, (preview, applied)
        assert all("companion lock" in result["error"] for _, result in (
            preview, applied,
        ))
        assert set(backups.iterdir()) == original
    code, rolled_back = run(mini, "rollback", "--apply")
    assert code == 0 and rolled_back["verification"]["pin"] == mini.sha, rolled_back


@pytest.mark.parametrize("surface", ["release", "launcher"])
@pytest.mark.parametrize("script_arg", [
    "absolute", "daily_host.py", "./daily_host.py", "-m", "-mdaily_host",
])
def test_force_refuses_legacy_boot_writer_until_it_exits(
    mini, host, replacement, monkeypatch, surface, script_arg,
):
    if surface == "release":
        config = mini.config
        day = host.launcher.active_report_day(datetime.now(host.launcher.TAIPEI))
        receipt = mini.state / f"{day}.launch.json"
        old_launch = "a" * 32
        receipt.write_text(json.dumps({"launch": old_launch}))
        with monkeypatch.context() as external:
            external.setattr(subprocess, "run", host.run_offline)
            target = next_release(mini)
        pin_before = mini.pin.read_bytes()
    else:
        config, day = host.config, replacement.day
        receipt = replacement.launch_path
        old_launch = replacement.launch["launch"]

    script = config / "daily_host.py"
    script.write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "assert sys.argv[1] == '--boot'\n"
        "state = Path.home() / '.config/trend-animals/daily-state'\n"
        "print('ready', flush=True)\n"
        "for _ in sys.stdin:\n"
        f"    owner = json.loads((state / '{receipt.name}').read_text())['launch']\n"
        f"    (state / '{day}.boot-write').write_text(owner)\n"
        "    print(owner, flush=True)\n"
    )

    def process_table(argv, **kwargs):
        if argv[:2] == ["/bin/ps", "-axww"] or "-d" in argv and "cwd" in argv:
            return host.run_offline(argv, **kwargs)
        return native(argv, **kwargs)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    native = subprocess.run
    host.actions.on_kill = kill
    monkeypatch.setattr(subprocess, "run", process_table)

    def switch_release(*options):
        with monkeypatch.context() as external:
            external.setattr(subprocess, "run", host.run_offline)
            return run(mini, "switch", target, "--force", *options)

    def replace():
        return host.launcher.replace_tab(
            host.home, host.root, day, replacement.at, force=True,
        )

    script_args = {
        "absolute": [str(script)], "-m": ["-m", "daily_host"],
    }.get(script_arg, [script_arg])
    with subprocess.Popen(
        [sys.executable, "-u", *script_args, "--boot"],
        cwd=config,
        env=os.environ | {"HOME": str(config.parent.parent)},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    ) as legacy:
        def read_tick():
            ready, _, _ = select.select([legacy.stdout], [], [], 5)
            assert ready, "legacy boot writer did not respond"
            return legacy.stdout.readline().strip()

        try:
            assert read_tick() == "ready"
            if surface == "release":
                preview = switch_release()
                applied = switch_release("--apply")
                assert preview[0] == applied[0] == 1, (preview, applied)
                assert all("boot writer" in result["error"] for _, result in (
                    preview, applied,
                ))
                assert mini.pin.read_bytes() == pin_before
                assert not (mini.config / "release-backups").exists()
            else:
                with pytest.raises(host.launcher.DispatchError, match="boot writer"):
                    replace()
                assert host.actions.core_mutations == host.actions.tab_mutations == []
            legacy.stdin.write("tick\n")
            legacy.stdin.flush()
            assert read_tick() == old_launch
            assert (receipt.parent / f"{day}.boot-write").read_text() == old_launch
        finally:
            legacy.stdin.close()
            try:
                legacy.wait(timeout=5)
            except subprocess.TimeoutExpired:
                legacy.kill()
                raise
    if surface == "release":
        preview_code, preview = switch_release()
        assert preview_code == 0 and preview["dry_run"], preview
        code, switched = switch_release("--apply")
        assert code == 0 and switched["verification"]["pin"] == target, switched
    else:
        assert "replacement active" in replace()
        assert json.loads(receipt.read_bytes())["launch"] != old_launch


def test_superseded_boot_does_not_reread_tomorrows_launch(
    tmp_path, monkeypatch, delivery_host,
):
    from trend_v3 import paper_authority

    now = datetime.fromisoformat(f"{DAY}T19:00+08:00")
    tomorrow = (now.date() + timedelta(days=1)).isoformat()
    home = tmp_path.resolve()
    reports = home / ".local/share/trend-animals/reports"
    reports.mkdir(parents=True)
    (reports / f"{tomorrow}.html").touch()
    installed = delivery_host.PIN
    inspections = []

    def scheduled(_home, _root, day):
        inspections.append(day)
        return {"launch": NATIVE_LAUNCH, "created_ms": int(now.timestamp() * 1000)}

    def sync(_home, day, _launch):
        nonlocal installed
        installed = "b" * 40
        return {"day": day, "uploaded": True}

    monkeypatch.setattr(paper_authority, "scheduled_launch", scheduled)
    monkeypatch.setattr(delivery_host, "installed_release_pin", lambda _: installed)
    monkeypatch.setattr(delivery_host, "host_sync_once", sync)
    results, code = delivery_host.boot_sync(home, now)
    assert code == 0 and results[0] == {"day": DAY, "uploaded": True}
    assert inspections == [tomorrow, DAY]
