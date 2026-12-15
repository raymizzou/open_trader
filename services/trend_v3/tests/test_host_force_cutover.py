"""Exercise release cutover and holdings handoff against isolated host state."""

import fcntl
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_daily_tab_schedule import PIN, host, replacement
from test_paper_entry import (
    DAY,
    NATIVE_LAUNCH,
    BridgeOpenD,
    delivery_boundaries,
    delivery_host,
    frozen_bridge,
    private_input,
    run_daily_plan,
)

__all__ = ["delivery_host", "host", "replacement"]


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
