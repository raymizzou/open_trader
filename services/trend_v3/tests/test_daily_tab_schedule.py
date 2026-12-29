import fcntl
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, redirect_stdout
from datetime import datetime, timedelta
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace

import pytest

from trend_v3.collection_recovery import POOL_KINDS, load_daily_pool, write_pool_record
from trend_v3.daily_class_store import sync_classes
from trend_v3.paper_visual_revision import FRAME_FIELDS

SERVICE = Path(__file__).resolve().parents[1]
PIN = "f" * 40
SPACE = "sp1234"


@pytest.fixture
def host(tmp_path, monkeypatch):
    return make_scheduled_host(tmp_path, monkeypatch)


def make_scheduled_host(home, monkeypatch):
    home = home.resolve()
    root = home / ".local/share/trend-animals"
    config = home / ".config/trend-animals"
    state = config / "daily-state"
    state.mkdir(mode=0o700, parents=True)
    (config / "daily-report-sop.md").write_text(f"skill-releases/{PIN}/\n")
    codex = home / ".local/bin/codex"
    codex.parent.mkdir(parents=True)
    codex.touch(mode=0o700)
    tabs = []
    launches = {}
    events = []
    actions = SimpleNamespace(
        tabs=tabs, launches=launches, events=events, status="done",
        focus="outside-tab", send_timeout=False, on_send=lambda: None,
        native_wakes=[], send_args=[], tab_mutations=[], process_rows=[],
        terminal_labels={}, foreground_names={}, foreground_pids={}, other_spaces=[],
        created_ms=123,
        on_lsof=lambda _: None,
        on_close=lambda: None, before_close=lambda: None, close_payloads=[],
        on_tab_mutation=lambda _: None,
        terminal_states={}, terminal_keep={}, on_keep=lambda _: None,
        keep_restore_error=False,
        on_kill=lambda _: None, core_mutations=[],
        on_write=lambda _: None, after_write=lambda _: None,
        terminal_errors={}, on_get=lambda _: None,
    )

    def write_private(path, value):
        actions.on_write(path)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps(value))
        path.chmod(0o600)
        actions.after_write(path)

    def record_launch(home, root, day, launch, tab, terminal, space, proof):
        receipt = dict(
            home=str(home), root=str(root), day=day, launch=launch, tab=tab["id"],
            terminal=terminal, space=space, name=tab["name"],
            created_ms=actions.created_ms,
            argv=launches[terminal], cloud_identity=proof,
        )
        write_private(state / f"{day}.launch.json", receipt)

    monkeypatch.syspath_prepend(str(SERVICE / "host"))
    for name in ("daily_owner", "daily_paper", "daily_sync"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    for name, module in {
        "daily_release": SimpleNamespace(PIN=PIN, SERVICE_ROOT=SERVICE, SPACE_ID=SPACE),
        "daily_lifecycle": SimpleNamespace(
            cleanup_old_tabs=lambda *_: None, record_launch=record_launch,
            atomic_json=write_private,
        ),
        "daily_support": SimpleNamespace(
            sync_allowed=lambda *_: False, SyncDenied=ValueError,
        ),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    spec = importlib.util.spec_from_file_location(
        "scheduled_daily_launcher", SERVICE / "host/run-daily.py",
    )
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    monkeypatch.setattr(
        launcher, "probe_wechat_window",
        lambda: launcher.daily_wechat_probe.ProbeResult("probe_unavailable"),
    )
    monkeypatch.setattr(launcher, "reopen_wechat_window", lambda *_, **__: False)
    monkeypatch.setattr(launcher, "notify_wechat_alert", lambda *_: ("disabled", None))

    def foreground_pid(terminal):
        return actions.foreground_pids.get(terminal, int(terminal[1:]))

    def external(argv, **_):
        exe, *args = map(str, argv)
        assert exe in {
            str(home / ".local/bin/herdr-app"), str(home / ".local/bin/hc"),
            "/usr/sbin/lsof", "/bin/ps",
        }, (exe, args)
        if exe == "/bin/ps":
            return subprocess.CompletedProcess(
                argv, 0, stdout="\n".join(actions.process_rows).encode(),
            )
        reply = {}
        if exe.endswith("/herdr-app"):
            if args == ["ls"]:
                reply = {"spaces": [dict(
                    id=SPACE, name="trend_v3", folder=str(root),
                    machine=None, tabs=tabs,
                ), *actions.other_spaces]}
            elif args == ["status"]:
                reply = {"tab": actions.focus}
            else:
                assert args[0] == "do"
                request = json.loads(args[2])
                actions.tab_mutations.append(args[1])
                actions.on_tab_mutation(args[1])
                if args[1] == "tab.rename":
                    tab = next(tab for tab in tabs if tab["id"] == request["id"])
                    tab["name"] = request["name"]
                    return subprocess.CompletedProcess(argv, 0, stdout=b"{}")
                if args[1] == "tab.close":
                    actions.close_payloads.append(request)
                    assert request == {"id": request["id"]}
                    actions.before_close()
                    if len(tabs) < 2:
                        return subprocess.CompletedProcess(argv, 1, stdout=b"{}")
                    tab = next(tab for tab in tabs if tab["id"] == request["id"])
                    tabs.remove(tab)
                    actions.on_close()
                    return subprocess.CompletedProcess(argv, 0, stdout=b"{}")
                assert args[1] == "tab.new"
                terminal = f"t{len(launches) + 1}"
                tab_id = f"tab-{terminal}"
                tabs.append(dict(
                    id=tab_id, name=request["name"],
                    terminals=[{"terminal": terminal, "pane": f"pane-{terminal}"}],
                ))
                launches[terminal] = [
                    "/bin/zsh", "-lic", '"$@"; exec "$0" -li', "/bin/zsh",
                    *request["argv"],
                ]
                events.append((terminal, request["argv"][-1]))
                session = f"00000000-0000-0000-0000-{len(launches):012d}"
                target = home / f".codex/sessions/rollout-{session}.jsonl"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("\n".join(json.dumps(value) for value in (
                    {"type": "session_meta", "payload": {
                        "id": session, "cwd": str(root),
                    }},
                    {"type": "response_item", "payload": {"role": "user", "content": [
                        {"text": request["argv"][-1]},
                    ]}},
                )))
                tabs[-1]["session_path"] = target
        elif exe.endswith("/hc"):
            if args[0] == "exec":
                assert args == [
                    "exec", "--timeout", "50", "--cwd", str(config), "--",
                    "/opt/homebrew/opt/python@3.12/libexec/bin/python3",
                    str(config / "run-daily.py"), "--native-host",
                ]
                output = StringIO()
                actions.native_wakes.append(launcher.datetime.now(launcher.TAIPEI))
                with monkeypatch.context() as nested, redirect_stdout(output):
                    nested.setattr(sys, "argv", args[-2:])
                    code = launcher.main()
                return subprocess.CompletedProcess(
                    argv, code, stdout=output.getvalue().encode(),
                )
            elif args[0] == "get":
                terminal = args[1]
                actions.on_get(terminal)
                if terminal in actions.terminal_errors:
                    code, error = actions.terminal_errors[terminal]
                    raise subprocess.CalledProcessError(code, argv, stderr=error)
                tab = next(
                    tab for tab in tabs
                    if any(pane["terminal"] == terminal for pane in tab["terminals"])
                )
                reply = dict(
                    state=actions.terminal_states.get(terminal, "live"),
                    status={"app": "codex", "state": actions.status},
                    created_ms=actions.created_ms, cwd=str(root),
                    argv=launches[terminal],
                    address=terminal, pid=int(terminal[1:]), turn=len(events),
                    labels={
                        "herdr.tab": tab["id"], "herdr.space": SPACE,
                    } | actions.terminal_labels,
                    foreground={
                        "name": actions.foreground_names.get(terminal, "codex"),
                        "cwd": str(root),
                        "pid": foreground_pid(terminal),
                        "argv": launches[terminal][4:],
                    },
                    keep=actions.terminal_keep.get(terminal, False),
                )
            elif args[0] == "keep":
                if args[2:] == ["--off", "--json"]:
                    actions.core_mutations.append(("keep", args[1]))
                    actions.terminal_keep[args[1]] = False
                    actions.on_keep(args[1])
                else:
                    assert args[2:] == ["--json"]
                    actions.core_mutations.append(("restore-keep", args[1]))
                    if actions.keep_restore_error:
                        raise subprocess.CalledProcessError(1, argv)
                    actions.terminal_keep[args[1]] = True
            elif args[0] == "kill":
                assert args[2:] == ["--json"]
                actions.core_mutations.append(("kill", args[1]))
                actions.on_kill(args[1])
            else:
                assert args[0] == "send"
                actions.send_args.append(args)
                terminal, message = args[-2:]
                events.append((terminal, message))
                actions.on_send()
                if actions.send_timeout:
                    raise subprocess.TimeoutExpired(argv, 8)
                reply = {"started": True}
        else:
            session_path = next(
                tab["session_path"] for tab in tabs
                if any(
                    foreground_pid(pane["terminal"]) == int(args[2])
                    for pane in tab["terminals"]
                )
            )
            actions.on_lsof(int(args[2]))
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"n{session_path}\n".encode(),
            )
        return subprocess.CompletedProcess(
            argv, 0, stdout=json.dumps(reply, default=str).encode(),
        )

    offline = subprocess.run
    last_board = {}
    monkeypatch.setattr(subprocess, "run", external)

    def skill(action, payload, *, slot=None, extra=(), expected_error=None,
              raw_sources=False):
        _, prompt = events[-1]
        entry = re.search(r"^小时命令: (.+)$", prompt, re.M)
        assert entry is not None, prompt
        command = shlex.split(entry[1])
        if slot:
            command[command.index("--slot") + 1] = slot
        command_slot = command[command.index("--slot") + 1]
        visual_input = action in {
            "board", "members", "probe", "checkpoint", "reuse", "held",
        }
        visual_input = visual_input and payload.get("blocker") != "login_security"
        visual_input = visual_input and not (action == "reuse" and "plan" in extra)
        observed = payload.get("observed_at") or command_slot
        when = datetime.fromisoformat(observed)
        start = datetime.fromisoformat(command_slot)
        end = start + timedelta(hours=1)
        now = min(max(start, when), end - timedelta(microseconds=1)).isoformat()
        wake = state / "scheduled-slot.json"
        marker = json.loads(wake.read_bytes()) if wake.exists() else {}
        visual_state = root / "reports/_evidence/.hourly-visual.json"
        paused = visual_state.exists() and json.loads(visual_state.read_bytes()).get(
            "login_blocked",
        )
        reserved = datetime.fromisoformat(marker["slot"]) if "slot" in marker else None
        if (visual_input and not paused and not raw_sources and reserved == start
                and marker.get("mode") == "normal" and start <= when < end):
            payload = register_fixture_frames(home, command, payload, now, offline)
        if action == "board":
            last_board.clear()
            last_board.update(payload)
        elif action == "members":
            group_version = next(
                (row.get("version") for row in last_board["rows"]
                 if row["name"] == payload["group"]), None,
            )
            payload = {
                "page_timestamp": last_board["page_timestamp"],
                "class_version": group_version,
            } | payload
        evidence = root / "private-observation.json"
        write_private(evidence, payload)
        args = [*command, *extra, action, str(evidence)]
        result = run_hourly_fixture(home, args, now, offline)
        if expected_error is not None:
            assert result.returncode != 0
            assert expected_error in result.stderr
            return None
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def tick(at):
        return launcher.scheduled(home, datetime.fromisoformat(at + "+08:00"))

    def native_tick(at, *, via_launchd=False, expected_code=0):
        class Clock(datetime):
            @classmethod
            def now(cls, _zone):
                return datetime.fromisoformat(at + "+08:00")

        with monkeypatch.context() as native:
            native.setattr(launcher, "datetime", Clock)
            native.setattr(launcher, "__file__", str(config / "run-daily.py"))
            argv = ["run-daily.py"]
            if not via_launchd:
                argv.append("--native-host")
            native.setattr(sys, "argv", argv)
            native.setattr(Path, "home", classmethod(lambda _: home))
            native.setattr(launcher.os, "umask", lambda _: None)
            assert launcher.main() == expected_code

    def closeout(day, evidence):
        launch = json.loads((state / f"{day}.launch.json").read_bytes())["launch"]
        path = root / "reports/_evidence" / day
        proof = path / "board-acquisition.json"
        context = path / "closeout-context.json"
        write_private(proof, evidence | {
            "mode": "fresh", "report_date": day, "launch": launch,
            "attempted": True, "board_api_calls": 0,
        })
        write_private(context, {
            "mode": "fresh", "completed_at": f"{day}T23:59+08:00",
            "session": "00000000-0000-0000-0000-000000000001",
        })
        result = offline([
            sys.executable,
            str(SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"),
            "closeout", str(context), "--proof", str(proof), "--day", day,
            "--launch", launch, "--launched-at",
            f"{datetime.fromisoformat(day).date() - timedelta(days=1)}T16:00+08:00",
            "--state", str(path / "daily-completion.json"),
        ], capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr

    def diagnostics(day, *, uploaded):
        from daily_owner import original_owner

        from trend_v3.paper_authority import scheduled_launch

        launch = scheduled_launch(home, root, day)
        session, _ = original_owner(home, root, launch)
        state_file = root / "reports/_evidence" / day / "daily-completion.json"
        upload = state / f"{day}.upload.json"
        write_private(upload, {"day": day, "launch": launch["launch"],
                               "uploaded": uploaded})
        return (session, json.loads(state_file.read_bytes()),
                json.loads(upload.read_bytes()))

    return SimpleNamespace(
        tick=tick, native_tick=native_tick, root=root, config=config, actions=actions,
        skill=skill, closeout=closeout, diagnostics=diagnostics, home=home,
        launcher=launcher, state=state, write_private=write_private,
        run_offline=offline,
    )


@pytest.mark.parametrize(("observed", "error"), [
    ("08:35:00", None),
    ("08:59:00", None),
    ("09:00:00", "visual evidence is outside its slot"),
])
def test_0800_observation_uses_the_whole_hour(host, observed, error):
    host.tick("2026-12-01T16:00:00")
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    host.skill("board", board(
        f"2026-12-02T{observed}", "2026-12-02T08:00+08:00", [],
    ), expected_error=error)


def test_hourly_visual_rejects_formal_option(host):
    host.tick("2026-12-01T16:00:00")
    host.skill(
        "status", {}, slot="2026-12-02T08:30+08:00", extra=("--formal",),
        expected_error="unrecognized arguments: --formal",
    )


def test_hourly_visual_rejects_half_hour_slot(host):
    host.tick("2026-12-01T16:00:00")
    host.skill(
        "status", {}, slot="2026-12-02T08:30+08:00",
        expected_error="invalid original report day, slot or launch",
    )


def test_previous_day_1600_opens_one_report_tab_and_sends_first_ui_action(host):
    tick_visible_wechat(host, "2026-12-01T08:00:00")
    before = len(host.actions.events)
    host.tick("2026-12-01T15:59:00")
    assert len(host.actions.events) == before
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T16:00:10")
    [tab] = host.actions.tabs[1:]
    assert tab["name"] == "trend507-2026-12-02"
    assert tab["terminals"][0]["terminal"] == "t2"
    [(terminal, first_action)] = host.actions.events[before:]
    assert terminal == "t2"
    assert "小时视觉观察" in first_action and "金融资产" in first_action
    assert "核对版次基准" in first_action
    assert all(term not in first_action for term in (
        "paper_cli", "board-data API fallback",
    ))
    assert list(host.root.glob("reports/*.html")) == []


def capture_command(prompt):
    entry = re.search(r"^小时命令: (.+)$", prompt, re.M)
    assert entry is not None, "hourly notice must include the complete capture command"
    return shlex.split(entry[1])


def capture_inbox(command):
    state = Path(command[command.index("--state") + 1])
    day = command[command.index("--day") + 1]
    return state.parent / day / "inbox"


def manual_prepare_command(prompt):
    return [*capture_command(prompt), "prepare-capture"]


def run_hourly_fixture(home, command, now, run=subprocess.run):
    clock = """
import datetime
import os
import pathlib
import runpy
import sys

now, script, *arguments = sys.argv[1:]
sys.argv = [script, *arguments]
sys.path.insert(0, str(pathlib.Path(script).parent))

if os.environ.get("TREND720_DENY_CLOSEOUT") == "1":
    def reject_closeout(event, args):
        if event == "open" and isinstance(args[0], (str, bytes)):
            if os.path.basename(os.fsdecode(args[0])) in {
                "board-acquisition.json", "daily-completion.json",
            }:
                raise AssertionError("Layer 1 read a closeout artifact")

    sys.addaudithook(reject_closeout)

class Clock(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromisoformat(now).astimezone(tz)

main = globals().get("PRELOADED") or runpy.run_path(script)["main"]
crash_point = os.environ.get("TREND720_CRASH_AFTER_REPLACE")
crash_before = os.environ.get("TREND720_CRASH_BEFORE_REPLACE")
if crash_point or crash_before:
    original_replace = os.replace

    def replace_then_crash(src, dst):
        if pathlib.Path(dst).name == crash_before:
            os._exit(86)
        original_replace(src, dst)
        if pathlib.Path(dst).name == crash_point:
            os._exit(87)

    os.replace = replace_then_crash

if os.environ.get("TREND720_CAPTURE_ISOLATION") == "1":
    from trend_v3 import market_calendars

    def forbidden(*args, **kwargs):
        raise AssertionError("Layer 1 accessed an offline dependency")

    def audit_isolation(event, args):
        if event.startswith(("socket.", "subprocess.")):
            forbidden()
        if event == "open" and isinstance(args[0], (str, bytes)):
            path = os.fsdecode(args[0])
            if "Mobile Documents" in path or os.path.basename(path) in {
                "generate.py", "daily-completion.json", "board-acquisition.json",
                "held-watch.json", "trades.sqlite3",
            }:
                forbidden()

    market_calendars.builtin_applicability = forbidden
    main.__globals__["builtin_applicability"] = forbidden
    sys.addaudithook(audit_isolation)
main.__globals__["datetime"] = Clock
raise SystemExit(main())
"""
    argv = [command[0], "-B", "-c", clock, now, *command[1:]]
    env = os.environ | {"HOME": str(home)}
    hourly_visual = SERVICE / ".agents/skills/trend-v3-daily-report/hourly_visual.py"
    if (
        sys.platform == "linux"
        and tuple(command[:2]) == (sys.executable, str(hourly_visual))
        and "TREND720_DENY_CLOSEOUT" not in env
        and "TREND_V3_HOURLY_COLD_START" not in env
    ):
        from hourly_process import run as run_hourly

        return run_hourly(argv, env=env, timeout=10)
    return run(argv, capture_output=True, text=True, timeout=10, env=env)


def run_capture_command(host, command, now, *, error=None):
    result = run_hourly_fixture(host.home, command, now, host.run_offline)
    if error:
        assert result.returncode == 1 and error in result.stderr, result.stderr
        return
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def tick_visible_wechat(host, at):
    original = host.launcher.probe_wechat_window
    probe = host.launcher.daily_wechat_probe
    host.launcher.probe_wechat_window = lambda: probe.ProbeResult("window_visible")
    try:
        return host.tick(at)
    finally:
        host.launcher.probe_wechat_window = original


def test_capture_from_scheduled_and_frozen_prompts(host):
    marker = host.state / "scheduled-slot.json"
    root = host.root / "reports/_evidence/2026-12-02"
    for wake, now in (
        ("2026-12-01T16:00:00", "2026-12-01T16:05+08:00"),
        ("2026-12-02T08:00:00", "2026-12-02T08:05+08:00"),
    ):
        def reserved(*_):
            record = json.loads(marker.read_bytes())
            assert record["day"] == root.name
            assert record["mode"] == "normal"
            assert record["slot"] == wake[:16] + "+08:00"
            assert (root / "inbox").stat().st_mode & 0o777 == 0o700

        host.actions.on_tab_mutation = reserved
        host.actions.on_send = reserved
        tick_visible_wechat(host, wake)
        prompt = host.actions.events[-1][1]
        command = capture_command(prompt)
        status = run_capture_command(host, [*command, "status"], now)
        assert status == {"status": "ready"}
        inbox = capture_inbox(command)
        assert str(inbox) in prompt
        frame = frame_record(inbox, f"{wake[11:13]}.png", b"visual frame", now)
        [stored] = stage_capture(host, command, [frame], now)["records"]
        assert stored["path"].startswith("capture-frames/")
        assert (root / stored["path"]).read_bytes() == b"visual frame"
    assert not (host.root / "report-captures").exists()
    assert not (root / "v01").exists()


@pytest.mark.parametrize("existing", ["absent", "directory", "symlink"])
def test_capture_wake_inbox_policy(host, existing):
    at = datetime.fromisoformat("2026-12-01T16:00+08:00")
    root = host.root / "reports/_evidence/2026-12-02"
    inbox = root / "inbox"
    root.mkdir(mode=0o700, parents=True)
    root.parent.chmod(0o700)
    if existing == "directory":
        inbox.mkdir(mode=0o700)
    if existing == "symlink":
        inbox.symlink_to(root)
        with pytest.raises(ValueError, match="symlinked visual evidence path"):
            host.launcher.reserve_capture_wake(host.home, root.name, "a" * 32, at)
        assert not (host.state / "scheduled-slot.json").exists()
        assert inbox.is_symlink()
        return
    host.launcher.reserve_capture_wake(host.home, root.name, "a" * 32, at)
    assert inbox.stat().st_mode & 0o777 == 0o700
    with pytest.raises(host.launcher.DispatchError, match="superseded"):
        host.launcher.reserve_capture_wake(
            host.home, root.name, "b" * 32, at - timedelta(hours=1),
        )
    marker = json.loads((host.state / "scheduled-slot.json").read_bytes())
    assert marker["launch"] == "a" * 32


def test_capture_preserves_unique_slot_and_launch(host, replacement):
    first = manual_prepare_command(host.actions.events[-1][1])
    original = run_capture_command(host, first, "2026-12-01T16:05+08:00")
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    second = manual_prepare_command(host.actions.events[-1][1])
    later = run_capture_command(host, second, "2026-12-02T08:10+08:00")
    reopened_at = datetime.fromisoformat("2026-12-02T08:20+08:00")
    assert host.launcher.replace_tab(
        host.home, host.root, replacement.day, reopened_at,
    ) == "replacement active; terminal=t2"
    notice = host.actions.events[-1][1]
    third = manual_prepare_command(notice)
    reopened = run_capture_command(host, third, reopened_at.isoformat())
    assert len({result["capture_root"] for result in (original, later, reopened)}) == 3
    assert all(Path(result["capture_revision"]).is_dir()
               for result in (original, later, reopened))
    now = reopened_at.isoformat()
    original_inbox = capture_inbox(second)
    frame = frame_record(original_inbox, "after-replacement.png", b"late", now)
    stage_capture(host, second[:-1], [frame], now, error="host launch receipt")
    no_wake = third.copy()
    no_wake[no_wake.index("--slot") + 1] = "2026-12-02T09:00+08:00"
    run_capture_command(
        host, no_wake, "2026-12-02T09:10+08:00", error="reserved hourly wake",
    )
    rounds = host.root / "reports/_evidence" / replacement.day / ".hourly-rounds"
    current_launch = third[third.index("--launch") + 1]
    assert str(rounds / current_launch / "2026-12-02T08:00+08:00") in notice
    assert not rounds.exists()


def frame_record(directory, name, data, observed_at):
    frame = directory / name
    frame.write_bytes(data)
    frame.chmod(0o600)
    return {
        "path": name, "sha256": sha256(data).hexdigest(), "observed_at": observed_at,
    }


def register_fixture_frames(home, command, payload, now, run=subprocess.run):
    """Submit synthetic frames through the same registration CLI as live captures."""
    def needs_registration(value):
        if isinstance(value, (list, tuple)):
            return any(map(needs_registration, value))
        if not isinstance(value, dict):
            return False
        return any(
            (key in FRAME_FIELDS and isinstance(field, str) and bool(field.strip()))
            or (key not in ("target_evidence", "applicability")
                and needs_registration(field))
            for key, field in value.items()
        )

    if not needs_registration(payload):
        return payload
    state = Path(command[command.index("--state") + 1])
    day = command[command.index("--day") + 1]
    inbox_root = state.parent / day / "inbox"
    for directory in (state.parent, inbox_root.parent, inbox_root):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.chmod(0o700)
    with TemporaryDirectory(dir=inbox_root, prefix="fixture-frames-") as inbox:
        directory = Path(inbox)
        directory.chmod(0o700)
        records = {}

        def replace(value):
            if isinstance(value, (list, tuple)):
                return [replace(entry) for entry in value]
            if not isinstance(value, dict):
                return value
            result = dict(value)
            for key, field in value.items():
                if key in FRAME_FIELDS and isinstance(field, str) and field.strip():
                    references = []
                    for label in field.split(" + "):
                        name, fragment, suffix = label.partition("#")
                        if name.startswith("capture-frames/") or (
                            name.startswith("frames/") and "--" in name
                        ):
                            references.append(label)
                            continue
                        if name not in records:
                            filename = f"fixture-{len(records)}.png"
                            records[name] = frame_record(
                                directory, filename, name.encode(), now,
                            )
                        references.append(records[name]["path"] + fragment + suffix)
                    result[key] = " + ".join(references)
                elif key not in ("target_evidence", "applicability"):
                    result[key] = replace(field)
            return result

        rewritten = replace(payload)
        if not records:
            return rewritten
        manifest = directory / "manifest.json"
        manifest.write_text(json.dumps({"records": list(records.values())}))
        manifest.chmod(0o600)
        result = run_hourly_fixture(
            home, [*command, "capture-frames", str(manifest)], now, run,
        )
        assert result.returncode == 0, result.stderr
        mapping = json.loads(result.stdout)["mapping"]

        def resolve(value):
            if isinstance(value, (list, tuple)):
                return [resolve(entry) for entry in value]
            if not isinstance(value, dict):
                return value
            output = dict(value)
            for key, entry in value.items():
                if key in FRAME_FIELDS and isinstance(entry, str):
                    refs = [ref.partition("#") for ref in entry.split(" + ")]
                    output[key] = " + ".join(
                        mapping.get(name, name) + fragment + suffix
                        for name, fragment, suffix in refs
                    )
                elif key not in ("target_evidence", "applicability"):
                    output[key] = resolve(entry)
            return output

        return resolve(rewritten)


def stage_capture(host, command, records, now, *, error=None):
    manifest = capture_inbox(command) / "fixture-capture.json"
    host.write_private(manifest, {"records": records})
    return run_capture_command(
        host, [*command, "capture-frames", str(manifest)], now, error=error,
    )


def stage_manual_capture(
    host, command, capture, records, now, *, error=None, cutoff=None,
):
    manifest = Path(capture["inbox"]) / "stage-input.json"
    data = {"records": records}
    if cutoff is not None:
        data["cutoff"] = cutoff
    host.write_private(manifest, data)
    hourly = command[:command.index("prepare-capture")]
    return run_capture_command(
        host, [*hourly, "stage-frames", str(manifest)], now, error=error,
    )


def test_capture_archives_verified_frame_without_aliasing_history(host):
    host.tick("2026-12-01T16:00:00")
    command = manual_prepare_command(host.actions.events[-1][1])
    now = "2026-12-01T16:15+08:00"
    capture = run_capture_command(host, command, now)
    originals = Path(capture["inbox"])
    name = "board.png"
    when = "2026-12-01T16:09+08:00"
    record = frame_record(originals, name, b"new source frame", when)
    history = host.root / "reports/_evidence/2026-12-02/frames"
    history.mkdir(mode=0o700, parents=True)
    frame_record(history, name, b"historical frame", "2026-12-01T16:03+08:00")
    archived = history / name
    historical_link = history / "existing-link.png"
    historical_link.hardlink_to(archived)

    staged = stage_manual_capture(host, command, capture, [record], now)
    [bound] = staged["records"]
    assert len(Path(bound["path"]).parts) == 2
    assert bound["path"] != f"frames/{name}"
    assert staged["mapping"] == {name: bound["path"]}
    assert bound["sha256"] == record["sha256"] and bound["observed_at"] == when
    isolated = Path(capture["frames"]) / Path(bound["path"]).name
    assert (
        isolated.read_bytes() == (originals / name).read_bytes() == b"new source frame"
    )
    assert isolated.stat().st_mode & 0o777 == 0o600
    assert isolated.stat().st_nlink == 1 and not isolated.samefile(originals / name)
    assert archived.read_bytes() == historical_link.read_bytes() == b"historical frame"
    assert archived.stat().st_nlink == 2 and archived.samefile(historical_link)


def test_capture_rejects_invalid_source_before_publication(host):
    host.tick("2026-12-01T16:00:00")
    command = manual_prepare_command(host.actions.events[-1][1])
    now = "2026-12-01T16:15+08:00"
    capture = run_capture_command(host, command, now)
    inbox = Path(capture["inbox"])
    official = host.root / "reports/_evidence/2026-12-02/frames"
    official.mkdir(mode=0o700, parents=True)
    when = "2026-12-01T16:09+08:00"
    original = frame_record(official, "official.png", b"official", when)
    own = frame_record(inbox, "own.png", b"independent original", when)
    (inbox / "link.png").symlink_to(official / "official.png")
    for record, reason in (
        (own | {"sha256": "0" * 64}, "unverified"),
        (original | {"path": str(official / "official.png")}, "flat inbox"),
        (original | {"path": "../official.png"}, "flat inbox"),
        (original | {"path": "link.png"}, "symbolic link"),
    ):
        stage_manual_capture(host, command, capture, [record], now, error=reason)
    assert not list(Path(capture["frames"]).iterdir())
    assert list(official.iterdir()) == [official / "official.png"]
    assert (official / "official.png").read_bytes() == b"official"


def test_capture_separates_rebind_from_formal_root(host):
    case = same_day_revision_fixture(host, previous="v01")
    # The fixture is an earlier verified revision. The installed normal entry
    # receives the next notice at the real 11:00 wake for the same report day.
    host.launcher.probe_wechat_window = lambda: (
        host.launcher.daily_wechat_probe.ProbeResult("healthy")
    )
    host.tick("2026-12-14T11:00:00")
    command = manual_prepare_command(host.actions.events[-1][1])
    capture = run_capture_command(host, command, "2026-12-14T11:15+08:00")
    candidate = Path(capture["capture_revision"])
    capture_root = Path(capture["capture_root"])
    output = Path(capture["rebind_output"])
    assert capture["previous_revision"] == "v01"
    assert candidate == capture_root / "reports/_evidence/2026-12-14/v02"
    assert not output.exists() and output.parent.stat().st_mode & 0o777 == 0o700
    assert not (output.is_relative_to(host.root) or output.is_relative_to(capture_root))
    for source, destination in (
        (case.candidate, candidate), (case.capture_frames, Path(capture["frames"])),
    ):
        for path in source.iterdir():
            copy = destination / path.name
            copy.write_bytes(path.read_bytes())
            copy.chmod(0o600)
    preserved = {path: path.read_bytes() for directory in (case.prior, candidate)
                 for path in directory.iterdir() if path.is_file()}
    result = host.run_offline(
        [*case.command[:3], str(candidate), "--local", str(host.root),
         "--reuse-revision", capture["previous_revision"], "--output", str(output)],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["visual_rebound_classes"] == ["BTC"]
    rebound_frames = Path(capture["rebind_revision"]).parent / "frames"
    assert (rebound_frames / "btc-members.jpg").read_bytes() == (
        case.frames / "btc-members.jpg"
    ).read_bytes()
    assert all(path.read_bytes() == raw for path, raw in preserved.items())


def test_capture_preflight_does_not_consume_or_reset_publication(host):
    case = same_day_revision_fixture(host, previous="v01")
    host.launcher.probe_wechat_window = lambda: (
        host.launcher.daily_wechat_probe.ProbeResult("healthy")
    )
    host.tick("2026-12-14T11:00:00")
    command = manual_prepare_command(host.actions.events[-1][1])
    launch = command[command.index("--launch") + 1]
    official = case.prior.parent
    pointer = official / "latest-revision.json"
    pending = official / "publication-pending.json"
    publication_record = (
        official / ".hourly-rounds" / launch / "2026-12-14T11:00+08:00"
        / "publication.json"
    )
    host.write_private(pointer, {"report_date": case.day, "revision": "v01"})
    host.write_private(pending, {"baseline": "v01", "target": "v02"})
    host.write_private(publication_record, {"calls": 1, "retry_used": True})
    preserved = {
        path: path.read_bytes() for path in (pointer, pending, publication_record)
    }
    html = host.root / "reports" / f"{case.day}.html"
    preserved[html] = html.read_bytes()
    now = "2026-12-14T11:15+08:00"
    run_capture_command(host, command, now, error="publication intent")
    assert all(path.read_bytes() == raw for path, raw in preserved.items())
    assert not (host.root / "report-captures").exists()
    assert not (official / "v02").exists()

    pending.unlink()
    host.write_private(pointer, {"report_date": case.day, "revision": "v02"})
    run_capture_command(host, command, now, error="pointer does not match")
    assert publication_record.read_bytes() == preserved[publication_record]
    assert html.read_bytes() == preserved[html] and not (official / "v02").exists()


def test_capture_obeys_active_wake_and_recovery(host):
    host.tick("2026-12-01T16:00:00")
    opening = manual_prepare_command(host.actions.events[-1][1])
    run_capture_command(
        host, opening, "2026-12-01T17:00+08:00", error="outside the active hourly wake",
    )
    assert host.skill("board", {
        "observed_at": "2026-12-01T16:03+08:00",
        "blocker": "login_security", "source": "fixture/login-prompt",
    })["status"] == "login_security"
    probe = host.launcher.daily_wechat_probe
    host.launcher.probe_wechat_window = lambda: probe.ProbeResult(
        "window_visible", "18:20",
    )
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    notice = host.actions.events[-1][1]
    command = manual_prepare_command(notice)
    now = "2026-12-01T17:06+08:00"
    run_capture_command(host, command, now, error="paused")
    assert not (host.root / "report-captures").exists()
    token = re.search(r"recover --reverify-token ([0-9a-f]{32})", notice)[1]
    evidence = host.root / "reverify-evidence.json"
    host.write_private(evidence, board(
        "2026-12-01T17:05:00", "2026-12-01T17:00+08:00", [group("美元")],
    ))
    args = command[:command.index("prepare-capture")]
    assert run_capture_command(host, [
        *args, "recover", "--reverify-token", token, str(evidence),
    ], now)["status"] == "recovered"
    assert run_capture_command(host, command, now)["mode"] == "normal"

    assert host.skill("board", {
        "observed_at": "2026-12-01T17:12+08:00",
        "blocker": "login_security", "source": "fixture/pending-qr",
        "qr_cleanup_pending": True,
    })["status"] == "login_security"
    host.launcher.probe_wechat_window = lambda: probe.ProbeResult(
        "mini_program_closed", login_window_visible=True,
    )
    events = list(host.actions.events)
    assert host.tick("2026-12-02T08:00:00") == "visual checks paused"
    assert host.actions.events == events
    frozen = legacy_frozen_command(host, "2026-12-02T08:00+08:00")
    now = "2026-12-02T08:10+08:00"
    capture = run_capture_command(host, frozen, now)
    assert capture["mode"] == "frozen_only"
    record = frame_record(Path(capture["inbox"]), "fresh.png", b"new", now)
    stage_manual_capture(
        host, frozen, capture, [record], now, error="only prior observations",
    )

    assert host.skill("board", {
        "observed_at": now, "blocker": "login_security", "source": "fixture/challenge",
        "hard_stop": True, "refresh_blocker": True,
    }, slot="2026-12-02T08:00+08:00")["status"] == "login_security"
    run_capture_command(host, frozen, now, error="hard stop")


def legacy_frozen_command(host, slot):
    """Exercise the retained legacy CLI with a synthetic pre-Publisher host wake."""
    command = capture_command(host.actions.events[-1][1])
    command[command.index("--slot") + 1] = slot
    host.write_private(host.state / "scheduled-slot.json", {
        "slot": slot, "day": command[command.index("--day") + 1],
        "launch": command[command.index("--launch") + 1], "mode": "frozen_only",
    })
    return [*command, "prepare-capture", "--frozen-only"]


def test_capture_stages_prior_verified_observations(host):
    day = "2026-12-02"
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board("2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [
        group("A", version="a0"), group("B", version="b0"),
    ]))
    host.tick("2026-12-01T21:00:00")
    command = manual_prepare_command(host.actions.events[-1][1])
    now = "2026-12-01T21:10+08:00"
    capture = run_capture_command(host, command, now)
    frames = Path(capture["frames"])
    inbox = Path(capture["inbox"])
    recorded = stage_manual_capture(host, command, capture, [
        frame_record(inbox, "board.png", b"same-day board", "2026-12-01T21:01+08:00"),
        frame_record(inbox, "a.png", b"complete A", "2026-12-01T21:02+08:00"),
        frame_record(inbox, "b.png", b"complete B", "2026-12-01T21:03+08:00"),
    ], now)
    refs = recorded["mapping"]
    original_manifest = Path(capture["capture_revision"]) / "visual-originals.json"
    host.write_private(original_manifest, {
        "report_date": day, "revision": "v01", "source_release": PIN,
        "cutoff": now, "records": recorded["records"],
    })
    original_manifest_bytes = original_manifest.read_bytes()
    page = "2026-12-01T20:30+08:00"
    rows = [group(name, version="published") | {"source": refs["board.png"]}
            for name in ("A", "B")]
    assert host.skill("board", board("2026-12-01T21:01:00", page, rows) | {
        "source": refs["board.png"], "tail_evidence": refs["board.png"],
    })["candidates"] == ["A", "B"]
    for name, frame, time in (("A", "a.png", "21:02"), ("B", "b.png", "21:03")):
        result = host.skill("members", membership(
            name, f"2026-12-01T{time}:00", [member(f"{name}-ETF", source=refs[frame])],
            source=refs[frame], tail_evidence=refs[frame],
        ))
        assert result["complete"] is True

    # B's historical pointer still exists, but its original bytes are unavailable.
    (frames.parent / refs["b.png"]).unlink()
    frozen = legacy_frozen_command(host, "2026-12-02T08:00+08:00")
    cutoff = "2026-12-02T08:08+08:00"
    exported = host.run_offline(
        visual_export_command(host, cutoff), capture_output=True, text=True, timeout=10,
    )
    assert exported.returncode == 0, exported.stderr
    visual = json.loads(exported.stdout)
    assert {name: fact["source"] for name, fact in visual["classes"].items()} == {
        "A": refs["a.png"], "B": refs["b.png"],
    }
    next_capture = run_capture_command(host, frozen, cutoff)
    result = stage_manual_capture(
        host, frozen, next_capture, recorded["records"], cutoff, cutoff=cutoff,
    )
    assert {name for name, fact in visual["classes"].items()
            if fact["source"] in result["mapping"]} == {"A"}
    assert set(result["pending"]) == {refs["b.png"]}
    original = next(record for record in recorded["records"]
                    if record["path"] == refs["a.png"])
    rebound = next(record for record in result["records"]
                   if record["path"] == result["mapping"][refs["a.png"]])
    assert rebound["observed_at"] == original["observed_at"]
    assert rebound["sha256"] == original["sha256"]
    copy = Path(next_capture["frames"]).parent / rebound["path"]
    assert copy.read_bytes() == b"complete A" and copy.stat().st_nlink == 1
    assert original_manifest.read_bytes() == original_manifest_bytes
    assert (frames.parent / refs["a.png"]).read_bytes() == b"complete A"


@pytest.mark.parametrize("archive", [
    "verified", "digest_conflict", "time_conflict", "unbound", "hardlink",
    "both_missing", "staged_corrupt",
])
def test_capture_uses_verified_archive_when_prior_frame_missing(
    host, monkeypatch, archive,
):
    day = "2026-12-14"
    probe = host.launcher.daily_wechat_probe
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: probe.ProbeResult("window_visible"),
    )
    host.tick("2026-12-13T16:00:00")
    host.tick(f"{day}T10:00:00")
    earlier_command = manual_prepare_command(host.actions.events[-1][1])
    past_cutoff = f"{day}T10:15:00+08:00"
    observed = f"{day}T10:02:00+08:00"
    earlier = run_capture_command(host, earlier_command, past_cutoff)
    image = b"verified BTC board"
    frame = frame_record(Path(earlier["inbox"]), "board.png", image, observed)
    earlier_result = stage_manual_capture(
        host, earlier_command, earlier, [frame], past_cutoff,
    )
    [original] = earlier_result["records"]
    ref = original["path"]
    staged = Path(earlier["frames"]).parent / ref
    staged_originals = Path(earlier["capture_revision"]) / "visual-originals.json"
    host.write_private(staged_originals, {
        "report_date": day, "revision": "v01", "source_release": PIN,
        "cutoff": past_cutoff, "records": [original],
    })
    page = f"{day}T08:00:00+08:00"
    host.skill("board", board(
        f"{day}T10:02:00", page,
        [group("BTC", data_date="2026-12-13") | {"source": ref}],
    ) | {"source": ref, "tail_evidence": ref})

    archived_bytes = b"different BTC board" if archive == "digest_conflict" else image
    archived_record = original | {"sha256": sha256(archived_bytes).hexdigest()}
    if archive == "time_conflict":
        archived_record["observed_at"] = f"{day}T10:01:00+08:00"
    case = same_day_revision_fixture(
        host, previous="v01",
        archived_board=None if archive == "unbound" else archived_record,
    )
    official = case.frames.parent / ref
    if archive != "both_missing":
        frame_record(case.frames, official.name, archived_bytes, observed)
    if archive == "hardlink":
        (case.frames / "historic-link.png").hardlink_to(official)
    if archive == "staged_corrupt":
        staged.write_bytes(b"invalid staged bytes")
    else:
        staged.unlink()

    host.tick(f"{day}T11:00:00")
    command = manual_prepare_command(host.actions.events[-1][1])
    cutoff = f"{day}T11:05:00+08:00"
    prepared = run_capture_command(host, command, cutoff)
    assert prepared["previous_revision"] == "v01"
    preserved = {
        path: (path.read_bytes(), path.stat().st_nlink)
        for path in (*case.prior.iterdir(), *case.frames.iterdir(), staged_originals)
    }
    result = stage_manual_capture(
        host, command, prepared, [original], cutoff, cutoff=cutoff,
    )
    assert all((path.read_bytes(), path.stat().st_nlink) == before
               for path, before in preserved.items())
    if archive != "verified":
        assert set(result["pending"]) == {ref} and not result["mapping"]
        assert not list(Path(prepared["frames"]).iterdir())
        return
    assert not result["pending"]
    [recovered] = result["records"]
    assert result["mapping"] == {ref: recovered["path"]}
    assert recovered["path"] != ref
    assert recovered["sha256"] == sha256(image).hexdigest()
    assert recovered["observed_at"] == observed
    copy = Path(prepared["frames"]).parent / recovered["path"]
    assert copy.read_bytes() == image
    assert copy.stat().st_nlink == 1 and not copy.samefile(official)



@pytest.mark.parametrize(("first", "next_wake"), [
    ("2026-12-01T17:00:00", "2026-12-01T18:00:00"),
    ("2026-12-02T00:00:00", "2026-12-02T01:00:00"),
    ("2026-12-02T08:00:00", "2026-12-02T09:00:00"),
    ("2026-12-02T09:00:00", "2026-12-02T10:00:00"),
    ("2026-12-02T11:00:00", "2026-12-02T12:00:00"),
    ("2026-12-02T15:00:00", None),
])
def test_missing_tab_starts_once_at_next_whole_hour(
    host, monkeypatch, first, next_wake,
):
    if first.endswith("T08:00:00"):
        probe = host.launcher.daily_wechat_probe
        monkeypatch.setattr(
            host.launcher, "probe_wechat_window",
            lambda: probe.ProbeResult("window_visible"),
        )
    host.native_tick(first, via_launchd=True)
    [tab] = host.actions.tabs
    assert tab["name"] == "trend507-2026-12-02"
    receipt = host.config / "daily-state/2026-12-02.launch.json"
    original = receipt.read_bytes()
    launch = json.loads(original)
    assert (launch["day"], launch["name"], launch["terminal"], launch["tab"]) == (
        "2026-12-02", "trend507-2026-12-02", "t1", tab["id"],
    )
    [(terminal, prompt)] = host.actions.events
    assert terminal == "t1"
    assert f"小时视觉观察 {first[:16]}+08:00。" in prompt
    assert "先读小时暂停状态" in prompt
    assert all(term not in prompt for term in ("paper_cli", "board-data API fallback"))
    host.native_tick(first, via_launchd=True)
    assert len(host.actions.events) == 1
    if next_wake:
        host.native_tick(next_wake, via_launchd=True)
        assert len(host.actions.events) == 2
        terminal, prompt = host.actions.events[-1]
        assert terminal == "t1" and f"小时视觉观察 {next_wake[:16]}+08:00。" in prompt
    assert host.actions.tabs == [tab]
    assert receipt.read_bytes() == original
    assert list(host.root.glob("reports/*.html")) == []


@pytest.mark.parametrize(
    "uncertainty", ["attempted", "orphan", "unverifiable", "corrupt"],
)
def test_uncertain_launch_does_not_create_replacement(host, uncertainty):
    receipt = host.config / "daily-state/2026-12-02.launch.json"
    attempted = host.root / ".dispatch/trend507-2026-12-02.attempted"
    if uncertainty == "attempted":
        attempted.parent.mkdir(parents=True)
        attempted.write_text("prior unknown dispatch")
    else:
        host.native_tick("2026-12-01T16:00:00", via_launchd=True)
        if uncertainty == "orphan":
            receipt.unlink()
            attempted.unlink()  # Inventory alone must still prevent replacement.
        elif uncertainty == "unverifiable":
            launch = json.loads(receipt.read_bytes())
            launch["created_ms"] = 999  # Stale receipt cannot identify live t1.
            receipt.write_text(json.dumps(launch))
        else:
            receipt.write_text("{broken receipt")
    before = list(host.actions.events)
    tabs = list(host.actions.tabs)
    reservation = attempted.read_bytes() if attempted.exists() else None
    code = 0 if uncertainty == "orphan" else 1
    host.native_tick("2026-12-01T17:00:00", via_launchd=True, expected_code=code)
    host.native_tick("2026-12-01T17:00:10", via_launchd=True)
    host.native_tick("2026-12-02T11:00:00", via_launchd=True, expected_code=code)
    assert host.actions.tabs == tabs and host.actions.events == before
    assert host.actions.send_args == []
    assert (attempted.read_bytes() if attempted.exists() else None) == reservation
    slot = json.loads((host.config / "daily-state/scheduled-slot.json").read_bytes())
    assert slot == {"slot": "2026-12-02T11:00+08:00"}

def board(observed, updated, rows, *, complete=True, indicator="green"):
    # This fixture models an independently verified continuous board-day rule.
    # Equity/holiday cases below supply their own literal exchange calendars.
    wall = datetime.fromisoformat(observed)
    report_day = wall.date() + timedelta(days=int(wall.hour >= 16))
    target = (report_day - timedelta(days=1)).isoformat()
    return {
        "applicability": {
            "targets": {"BOARD": target},
            "target_evidence": {"BOARD": {
                "state": "verified", "kind": "continuous",
                "report_date": report_day.isoformat(), "basis_date": target,
                "source": "fixture/independently-verified-board-day-rule",
            }},
        },
        "app": "趋势动物Pro", "page": "大类资产", "group": "金融资产",
        "page_timestamp": updated, "page_indicator": indicator,
        "observed_at": observed + "+08:00", "source": "fixture/visible-page",
        "header_count": len(rows) + (not complete),
        "tail_seen": complete, "tail_evidence": "fixture/tail" if complete else None,
        "rows": rows,
    }


def group(name, *, strength=80, indicator="green", data_date="2026-12-01", **extra):
    return dict(
        name=name, indicator=indicator, strength=strength, row_date=data_date,
        source=f"fixture/{name}", **({"market": "BOARD"} | extra),
    )


def member(code, *, data_date="2026-12-01", strength=83, **extra):
    return dict(
        instrument_id=code, market="US", instrument_type="ETF", data_date=data_date,
        temperature="温", strength=strength, signals=[], removed=False,
        source=f"fixture/{code}",
    ) | extra


def membership(name, observed, members, *, complete=True, **extra):
    return dict(
        group=name, page="class_components", observed_at=observed + "+08:00",
        member_count=len(members) + (not complete), members=members,
        source="fixture/members", tail_seen=complete,
        tail_evidence="fixture/member-tail" if complete else None,
    ) | extra


@pytest.mark.parametrize(("evidence", "candidates"), [
    ({"removed_count": 1, "removed_evidence": "fixture/removed"}, ["A"]),
    ({"tail_reconciled": True, "reconciliation_evidence": "fixture/closed"}, ["A"]),
    ({"removed_count": 1}, []),
    ({"tail_reconciled": True}, []),
    ({"removed_count": 1, "removed_evidence": "fixture/removed",
      "tail_seen": False}, []),
    ({"removed_count": 1, "removed_evidence": "fixture/removed",
      "tail_evidence": ""}, []),
])
def test_hourly_board_requires_reconciled_visible_count(host, evidence, candidates):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("A")],
    ))
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    result = host.skill("board", board(
        "2026-12-02T08:01:00", "2026-12-02T07:30+08:00", [group("A")],
    ) | {"header_count": 2} | evidence)

    assert result["status"] == ("current" if candidates else "partial")
    assert result["candidates"] == candidates


def test_hourly_board_version_triggers_scoped_member_check_without_history(host):
    host.tick("2026-12-01T16:00:00")
    assert host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T09:30:00+08:00",
        [group("美元", data_date="2026-11-30"),
         group("英镑", data_date="2026-12-01", version="gbp-unchanged")],
    ))["candidates"] == ["美元", "英镑"]
    assert host.skill("members", membership(
        "英镑", "2026-12-01T16:02:00", [member("FXB")],
    ))["raw_complete"] is True
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    host.tick("2026-12-02T11:00:00")
    observed = board(
        "2026-12-02T11:01:00", "2026-12-02T10:30:00+08:00",
        [
            group("美元"), group("油", indicator="flashing_yellow"),
            group("黄金", version="v01"), group("日元"),
            group("英镑", version="gbp-unchanged"),
        ],
    )
    result = host.skill("board", observed)
    assert result["candidates"] == ["美元", "黄金", "日元"]
    assert host.skill("members", membership(
        "美元", "2026-12-02T11:02:00", [member("UUP")],
    ))["complete"] is True
    assert host.skill("members", membership(
        "日元", "2026-12-02T11:02:00", [member("FXY")], complete=False,
    ))["complete"] is False
    assert host.skill("members", membership(
        "黄金", "2026-12-02T11:02:00", [member("GLD")], class_version="different",
    ))["status"] == "version_unverified"
    stale = host.skill("members", membership(
        "黄金", "2026-12-02T11:02:00", [member("GLD", data_date="2026-11-30")],
    ))
    assert stale["complete"] is True
    assert stale["members"] == []
    assert [(row["instrument_id"], row["status"], row["applicable"])
            for row in stale["stale_members"]] == [("GLD", "stale_date", False)]
    sent = len(host.actions.events)
    host.tick("2026-12-02T11:00:10")
    assert len(host.actions.events) == sent

    host.tick("2026-12-02T12:00:00")
    observed["observed_at"] = "2026-12-02T12:01:00+08:00"
    observed["rows"][1]["indicator"] = "green"
    assert host.skill("board", observed)["candidates"] == ["油", "日元"]
    host.tick("2026-12-02T13:00:00")
    observed["observed_at"] = "2026-12-02T13:01:00+08:00"
    observed["page_timestamp"] = "2026-12-02T09:30:00+08:00"
    assert host.skill("board", observed)["candidates"] == []
    host.tick("2026-12-02T14:00:00")
    observed["observed_at"] = "2026-12-02T14:01:00+08:00"
    observed["page_timestamp"] = "更新时刻不明"
    assert host.skill("board", observed)["candidates"] == []
    host.tick("2026-12-02T15:00:00")
    observed["observed_at"] = "2026-12-02T15:01:00+08:00"
    observed["page_timestamp"] = "2026-12-02T14:30+08:00"
    observed["tail_seen"] = False
    assert host.skill("board", observed)["status"] == "partial"
    assert len(list(host.root.rglob("*hourly*.json"))) == 1


def test_hourly_member_collection_respects_class_strength_boundaries(host):
    host.tick("2026-12-01T16:00:00")
    baseline = [group("美元", data_date="2026-11-30")]
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T09:30+08:00", baseline,
    ))
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    host.tick("2026-12-02T11:00:00")
    rows = [
        group("A", strength=82), group("B", strength=80), group("C", strength=19),
        group("D", strength=0), group("E", strength=77), group("F", strength=20),
        group("G", strength=None), group("H", strength=80, indicator="flashing_yellow"),
    ]
    result = host.skill("board", board(
        "2026-12-02T11:01:00", "2026-12-02T10:30+08:00", rows,
    ))
    assert result["candidates"] == ["A", "B", "C", "D", "F"]
    for name in result["candidates"]:
        assert host.skill("members", membership(
            name, "2026-12-02T11:02:00", [member(name)],
        ))["complete"] is True
    for name in ("E", "G", "H"):
        assert host.skill("members", membership(
            name, "2026-12-02T11:02:00", [member(name)],
        ))["complete"] is False


def test_stale_member_completes_scan_without_current_change_or_retry(host):
    tick_visible_wechat(host, "2026-12-01T08:00:00")
    seed_layer1_history(host, "2026-12-01", board(
        "2026-12-01T15:14:00", "2026-12-01T09:30+08:00",
        [group("A", data_date="2026-11-30")],
    ) | {
        "page_evidence": "fixture/screen",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T15:15:00", [member("holiday", data_date="2026-11-30")],
        )],
    })
    host.tick("2026-12-01T16:00:00")
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    page = "2026-12-02T07:30+08:00"
    assert host.skill("board", board(
        "2026-12-02T08:01:00", page, [group("A", version="v01")],
    ))["candidates"] == ["A"]
    current = [member(f"ETF{index}") for index in range(9)]
    holiday = member("holiday", data_date="2026-11-30")
    invalid_reads = [
        ([*current, holiday | {"data_date": "2026-12-03"}], {}),
        ([*current, holiday | {"source": None}], {}),
        ([*current, holiday | {"instrument_id": "ETF0"}], {}),
        ([*current, holiday], {"tail_seen": False}),
    ]
    for index, (rows, fields) in enumerate(invalid_reads):
        assert host.skill("members", membership(
            "A", f"2026-12-02T08:02:0{index}", rows, **fields,
        ))["complete"] is False

    result = host.skill("members", membership(
        "A", "2026-12-02T08:03:00", [*current, holiday],
    ))
    assert result["complete"] is True
    assert result["status"] == "class_pending"
    assert [row["instrument_id"] for row in result["members"]] == [
        row["instrument_id"] for row in current
    ]
    assert [row["instrument_id"] for row in result["changes"]] == [
        row["instrument_id"] for row in [*current, holiday]
    ]
    assert [(row["instrument_id"], row["data_date"], row["status"], row["applicable"])
            for row in result["stale_members"]] == [
        ("holiday", "2026-11-30", "stale_date", False),
    ]
    state = host.root / "reports/_evidence/.hourly-visual.json"
    assert json.loads(state.read_bytes())["completed"] == {"A": ["class", "v01"]}

    host.tick("2026-12-02T09:00:00")
    assert host.skill("board", board(
        "2026-12-02T09:01:00", page, [group("A", version="v01")],
    ))["candidates"] == []
    host.tick("2026-12-02T10:00:00")
    assert host.skill("board", board(
        "2026-12-02T10:01:00", page, [group("A", version="v02")],
    ))["candidates"] == ["A"]


def test_member_changes_preserve_prior_stale_membership(host):
    tick_visible_wechat(host, "2026-12-01T08:00:00")
    seed_layer1_history(host, "2026-12-01", board(
        "2026-12-01T15:14:00", "2026-12-01T09:30+08:00",
        [group("黄金", data_date="2026-11-30")],
    ) | {
        "page_evidence": "fixture/screen",
        "hourly_comparison_members": [membership(
            "黄金", "2026-12-01T15:15:00", [
                member("GLD", data_date="2026-11-28"),
                member("GDX", data_date="2026-11-28", removed=True),
            ],
        )],
    })
    host.tick("2026-12-01T16:00:00")
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    assert host.skill("board", board(
        "2026-12-02T08:01:00", "2026-12-02T07:30+08:00", [group("黄金")],
    ))["candidates"] == ["黄金"]
    scan = host.skill("members", membership(
        "黄金", "2026-12-02T08:02:00", [member("GLD"), member("GDX"), member("IAU")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [
        {"instrument_id": "GLD", "kind": "current"},
        {"instrument_id": "GDX", "kind": "added"},
        {"instrument_id": "IAU", "kind": "added"},
    ]


def test_member_changes_use_comparable_daily_evidence(host):
    tick_visible_wechat(host, "2026-12-01T08:00:00")
    seed_layer1_history(host, "2026-12-01", board(
        "2026-12-01T15:14:00", "2026-12-01T09:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ) | {
        "page_evidence": "fixture/screen",
        "hourly_comparison_members": [membership(
            "美元", "2026-12-01T15:15:00",
            [member("UUP", data_date="2026-11-30", strength=81),
             member("UDN", data_date="2026-11-30")],
        )],
    })
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T09:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ))
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    host.tick("2026-12-02T11:00:00")
    host.skill("board", board(
        "2026-12-02T11:01:00", "2026-12-02T10:30+08:00", [group("美元")],
    ))
    partial = host.skill("members", membership(
        "美元", "2026-12-02T11:02:00",
        [member("UUP"), member("BIL")], complete=False,
    ))
    assert partial["changes"] == [
        {"instrument_id": "UUP", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "BIL", "kind": "current"},
    ]
    assert partial["complete"] is False
    complete = host.skill("members", membership(
        "美元", "2026-12-02T11:03:00", [member("UUP"), member("BIL")],
    ))
    assert complete["changes"] == [
        {"instrument_id": "UUP", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "BIL", "kind": "added"},
        {"instrument_id": "UDN", "kind": "removed"},
    ]
    assert complete["complete"] is True


def test_hourly_indicators_distinguish_page_update_class_update_and_row_date(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T09:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ))
    host.tick("2026-12-02T00:00:00")
    stale = host.skill("board", board(
        "2026-12-02T00:01:00", "2026-12-01T23:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ))
    assert stale["page_update"] == "stale"
    assert stale["publishable_classes"] == []
    assert stale["candidates"] == ["美元"]
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    host.tick("2026-12-02T10:00:00")
    observed = host.skill("board", board(
        "2026-12-02T10:01:00", "更新日期：12/02 09:30",
        [group("美元"), group("黄金", indicator="flashing_yellow"),
         group("油", indicator=None)],
    ) | {"page_time_iso": "2026-12-02T09:30+08:00"})
    assert observed["page_update"] == "updated"
    assert observed["page_timestamp"] == "2026-12-02T09:30:00+08:00"
    assert observed["page_timestamp_display"] == "更新日期：12/02 09:30"
    assert observed["classes"] == [
        {"name": "美元", "update": "updated", "data_date": "2026-12-01"},
        {"name": "黄金", "update": "updating", "data_date": "2026-12-01"},
        {"name": "油", "update": "unknown", "data_date": "2026-12-01"},
    ]
    assert observed["candidates"] == ["美元", "油"]


@pytest.mark.parametrize("observed_prior_page", [True, False])
def test_hourly_board_exports_new_composite_class_under_updating_header(
    host, observed_prior_page,
):
    day = "2026-12-08"
    target = "2026-12-07"

    def row(name, **kwargs):
        return group(name, data_date=target, **kwargs)

    def observation(at, page, rows, **kwargs):
        result = board(at, page, rows, **kwargs)
        applicability = result["applicability"]
        for market in ("CFFEX", "HK", "加密币"):
            applicability["targets"][market] = target
            applicability["target_evidence"][market] = (
                applicability["target_evidence"]["BOARD"] | {
                    "kind": "equity", "sessions": [target], "covered_through": target,
                }
            )
        return result

    host.tick("2026-12-07T16:00:00")
    if observed_prior_page:
        host.skill("board", observation(
            "2026-12-07T16:01:00", "2026-12-07T15:30:00+08:00",
            [row("中间档", strength=55)],
        ))
    rows = [
        row("股指期权", strength=87, market=None, indicator=None),
        row("中国国债期货", strength=93, market="CFFEX"),
        row("香港ETF", strength=17, market="HK", indicator=None),
        row("港股", strength=13, market="HK", indicator=None),
        row("BTC", strength=0, market="加密币", indicator=None),
        row("韩国KOSPI200", strength=60, indicator="flashing_yellow"),
        group("美国国债", strength=73, data_date="2026-12-04", market=None),
        row("20边界", strength=20, indicator=None),
        *[row(f"中间档 {index}", strength=55) for index in range(14)],
    ]
    page = f"{day}T07:50:00+08:00"
    tick_visible_wechat(host, f"{day}T08:00:00")
    first = host.skill("board", observation(f"{day}T08:01:00", page, rows))
    candidates = ["股指期权", "中国国债期货", "香港ETF", "港股", "BTC", "20边界"]
    assert first["candidates"] == candidates
    assert set(first["publishable_classes"]) == set(candidates) | {
        f"中间档 {index}" for index in range(14)
    }

    host.tick(f"{day}T09:00:00")
    rows.append(row("老登资产代表", market=None))
    added = observation(f"{day}T09:01:00", page, rows, indicator="flashing_yellow")
    probe = host.skill("probe", added)
    assert probe["scan_required"] is True
    assert probe["reason"] == "board_count_changed"
    result = host.skill("board", added | {"observed_at": f"{day}T09:02:00+08:00"})
    assert result["candidates"] == [*first["candidates"], "老登资产代表"]
    assert result["publishable_classes"] == [
        *first["publishable_classes"], "老登资产代表",
    ]
    assert result["page_update"] == "updating"

    launch = json.loads((host.state / f"{day}.launch.json").read_bytes())["launch"]
    pool = host.root / "reports/_evidence" / day / "pool"
    skill = SERVICE / ".agents/skills/trend-v3-daily-report"
    export = host.run_offline([
        sys.executable, str(skill / "collection.py"), "export-visual-evidence",
        "--day", day, "--launch", launch, "--launched-at", "2026-12-07T16:00+08:00",
        "--cutoff", f"{day}T09:05+08:00", "--input", str(pool),
    ], capture_output=True, text=True, timeout=10)
    assert export.returncode == 0, export.stderr
    acquisition = json.loads(export.stdout)["board_acquisition"]
    assert acquisition["coverage"] == "complete"
    assert acquisition["header_count"] == len(acquisition["rows"]) == 23
    assert acquisition["rows"][-1]["name"] == "老登资产代表"


def test_hourly_same_page_uses_previous_daily_roster_for_first_read(host):
    page = "2026-12-01T09:30+08:00"
    rows = [group(f"既有 {index}", strength=55, data_date="2026-11-30")
            for index in range(22)]
    tick_visible_wechat(host, "2026-12-01T08:00:00")
    seed_layer1_history(host, "2026-12-01", board(
        "2026-12-01T15:14:00", page, rows,
    ) | {"page_evidence": "fixture/screen"})

    host.tick("2026-12-01T16:00:00")
    current = board("2026-12-01T16:01:00", page, [
        *rows, group("老登资产代表", market=None),
    ])
    assert host.skill("board", current)["candidates"] == ["老登资产代表"]


@pytest.mark.parametrize("mode", ["plain", "expanded", "conflict"])
def test_layer1_history_rebuilds_baseline_and_prior_members_from_pool_only(
    host, monkeypatch, mode,
):
    current, previous, name = "2026-12-02", "2026-12-01", "复核类"
    page = "2026-12-01T15:00+08:00"
    version = "unchanged-class-version"
    evidence = host.root / "reports/_evidence"
    evidence.mkdir(mode=0o700, parents=True)
    older = evidence / previous / "pool"
    today = evidence / current / "pool"
    parent = group(name, version=version, data_date=previous, temperature="热")
    layout = {"subpool_directory": False, "breadcrumb": "金融资产 > BTC"} if (
        mode == "expanded"
    ) else {}
    asset = member("ABC", data_date=previous, strength=80)
    if mode == "expanded":
        asset.update(market="CRYPTO", instrument_type="spot")
    sibling = group("既有低强度类", strength=50, data_date=previous)
    old_board = board(
        f"{previous}T15:10", page, [parent | {"indicator": "flashing_yellow"}, sibling],
    )
    old_board.pop("applicability")
    write_pool_record(older, previous, "board_observations", old_board | {
        "complete": True,
    })
    old_scan = membership(
        name, f"{previous}T15:11", [asset],
        page_timestamp=page, version=["class", version], row_date=previous,
        market="BOARD", direction="long", **layout,
    )
    write_pool_record(older, previous, "member_observations", old_scan | {
        "complete": True,
    })
    for filename in ("board-acquisition.json", "daily-completion.json"):
        host.write_private(older.parent / filename, {"must_not_read": True})

    host.tick(f"{previous}T16:00:00")
    state = evidence / ".hourly-visual.json"
    state.unlink(missing_ok=True)
    monkeypatch.setenv("TREND720_DENY_CLOSEOUT", "1")
    result = host.skill("board", board(f"{previous}T16:01", page, [parent, sibling]))
    assert result["candidates"] == [name]
    partial = write_pool_record(today, current, "member_observations", old_scan | {
        "observed_at": f"{previous}T16:02+08:00", "complete": False,
        "members": [asset | {"strength": 90}],
    })
    sync_classes(
        evidence.parent, evidence, current, lambda _: [], from_projection=True,
        observed_at=f"{previous}T16:02+08:00", pool_files=[{
            "file": partial.name, "kind": "member_observations",
            "sha256": sha256(partial.read_bytes()).hexdigest(),
        }],
    )
    [committed_partial] = load_daily_pool(today, current)["member_observations"]
    assert committed_partial["complete"] is False
    updated = asset | {"strength": 90}
    readings = [updated, updated] if mode == "conflict" else [updated]
    scan = host.skill("members", membership(
        name, f"{previous}T16:03", readings,
        page_timestamp=page, class_version=version, **layout,
    ))
    if mode == "conflict":
        assert scan["status"] == "partial" and scan["complete"] is False
        assert scan["changes"] == [] and scan["drilldown_candidates"] == []
        [conflict] = scan["raw_members"]
        assert conflict["status"] == "conflicting_identity"
        return
    assert scan["complete"] is True
    assert scan["changes"] == [
        {"instrument_id": "ABC", "kind": "changed", "fields": ["strength"]},
    ]


@pytest.mark.parametrize(
    "change", ["replacement", "strength", "version", "settled", "date"],
)
def test_hourly_same_page_detects_class_changes_at_constant_row_count(host, change):
    day, page = "2026-12-02", "2026-12-02T07:50+08:00"
    previous = {
        "replacement": group("更换", strength=55),
        "strength": group("达标", strength=79),
        "version": group("达标", version="v0"),
        "settled": group("达标", indicator="flashing_yellow"),
        "date": group("达标", data_date="2026-11-30"),
    }[change]
    current = group("达标", version="v1") if change == "version" else group("达标")
    fillers = [group(f"中间 {index}", strength=55) for index in range(20)]
    host.tick("2026-12-01T16:00:00")
    tick_visible_wechat(host, f"{day}T08:00:00")
    assert host.skill("board", board(
        f"{day}T08:01:00", page, [previous, group("先完成", strength=79), *fillers],
    ))["candidates"] == (["达标"] if change in {"version", "date"} else [])
    if change in {"version", "date"}:
        assert host.skill("members", membership(
            "达标", f"{day}T08:02:00",
            [member("earlier", data_date=previous["row_date"])],
        ))["raw_complete"] is True
    host.tick(f"{day}T09:00:00")
    assert host.skill("board", board(
        f"{day}T09:01:00", page, [previous, group("先完成"), *fillers],
    ))["candidates"] == ["先完成"]
    assert host.skill("members", membership(
        "先完成", f"{day}T09:02:00", [member("finished")],
    ))["complete"] is True
    host.tick(f"{day}T10:00:00")
    assert host.skill("board", board(
        f"{day}T10:01:00", page, [current, group("先完成"), *fillers],
    ))["candidates"] == ["达标"]


@pytest.mark.parametrize("version", [None, "class-v1"])
def test_hourly_class_date_correction_reopens_completed_same_version(host, version):
    day, page = "2026-12-02", "2026-12-02T07:50+08:00"
    old_date, corrected_date = "2026-11-30", "2026-12-01"
    name = "综合类"
    us_proof = us_equity_applicability(old_date)["target_evidence"]["us_equity"]
    hk_proof = {
        "state": "verified", "kind": "equity", "report_date": day,
        "basis_date": corrected_date, "covered_through": corrected_date,
        "sessions": [corrected_date], "source": "fixture/hk-equity-calendar",
    }

    def reading(at, data_date):
        result = board(at, page, [
            group(name, market=None, version=version, data_date=data_date),
        ])
        result["applicability"]["targets"].update(US=old_date, HK=corrected_date)
        result["applicability"]["target_evidence"].update(US=us_proof, HK=hk_proof)
        return result

    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00",
        [group(name, strength=55, market=None, data_date=old_date)],
    ))
    tick_visible_wechat(host, f"{day}T08:00:00")
    assert host.skill("board", reading(f"{day}T08:01:00", old_date))[
        "candidates"
    ] == [name]
    assert host.skill("members", membership(
        name, f"{day}T08:02:00", [member("first-close", data_date=old_date)],
    ))["complete"] is True
    host.tick(f"{day}T09:00:00")
    corrected = host.skill("board", reading(f"{day}T09:01:00", corrected_date))
    assert corrected["publishable_classes"] == corrected["candidates"] == [name]
    result = host.skill("members", membership(
        name, f"{day}T09:02:00",
        [member("correct-close", market="HK", data_date=corrected_date)],
    ))
    assert result["complete"] is True
    assert [row["instrument_id"] for row in result["members"]] == ["correct-close"]
    host.tick(f"{day}T10:00:00")
    unchanged = reading(f"{day}T10:01:00", corrected_date)
    assert host.skill("probe", unchanged)["scan_required"] is False
    assert host.skill("board", unchanged)["candidates"] == []


def test_hourly_unreadable_version_keeps_completed_class_idempotent(host):
    day = "2026-12-08"
    data_date = "2026-12-07"
    page = f"{day}T08:00+08:00"
    name = "综合类"
    row = group(name, market=None, data_date=data_date, version="v1")
    host.tick("2026-12-07T16:00:00")
    host.skill("board", board(
        "2026-12-07T16:01:00", "2026-12-07T15:30+08:00",
        [row | {"version": "v0"}],
    ))
    tick_visible_wechat(host, f"{day}T08:00:00")
    assert host.skill("board", board(f"{day}T08:01:00", page, [row]))[
        "candidates"
    ] == [name]
    assert host.skill("members", membership(
        name, f"{day}T08:02:00", [member("current", data_date=data_date)],
    ))["complete"] is True

    for hour, next_row in ((9, row | {"version": None}), (10, row)):
        host.tick(f"{day}T{hour:02}:00:00")
        assert host.skill("board", board(
            f"{day}T{hour:02}:01:00", page, [next_row],
        ))["candidates"] == []
        state = host.root / "reports/_evidence/.hourly-visual.json"
        assert json.loads(state.read_bytes())["completed"][name] == ["class", "v1"]

    host.tick(f"{day}T11:00:00")
    assert host.skill("board", board(
        f"{day}T11:01:00", page, [row | {"version": "v2"}],
    ))["candidates"] == [name]


def visual_launch(host, day="2026-12-02"):
    return json.loads((host.state / f"{day}.launch.json").read_bytes())["launch"]


def visual_pool(host, launch, day="2026-12-02"):
    return host.root / "reports/_evidence" / day / "pool"


def read_pool_fixture(path):
    return load_daily_pool(path, path.parent.name)


def snapshot_pool(path):
    return {record.name: record.read_bytes() for record in path.glob("*.json")}


def fixture_frame_content(host, day, reference):
    assert reference.startswith("capture-frames/")
    evidence = host.root / "reports/_evidence" / day
    return (evidence / reference.split("#", 1)[0]).read_text()


def assert_before_market_close(scan, instrument):
    members = {row["instrument_id"]: row for row in scan["raw_members"]}
    assert scan["raw_complete"] is True and instrument in members
    assert instrument not in {row["instrument_id"] for row in scan["members"]}
    missing = {row["instrument_id"]: row for row in scan["missing_date_proof_members"]}
    assert missing[instrument]["calendar_invalidation_reason"] == "close_floor_not_met"
    assert missing[instrument]["calendar_verified"] is False
    assert all(
        candidate["execution_mode"] == "read_only"
        for candidate in scan.get("drilldown_candidates", ())
        if candidate["instrument_id"] == instrument
    )


def seed_layer1_history(host, day, payload):
    path = visual_pool(host, None, day)
    evidence = path.parent.parent
    for directory in (evidence, path.parent):
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    history = payload.get("hourly_comparison_members", ())
    board_proof = {key: value for key, value in payload.items()
                   if key not in {"applicability", "hourly_comparison_members"}}
    write_pool_record(path, day, "board_observations", board_proof | {"complete": True})
    rows = {row["name"]: row for row in payload["rows"]}
    for scan in history:
        row = rows[scan["group"]]
        page = payload["page_timestamp"]
        version = ["class", row["version"]] if row.get("version") else ["page", page]
        write_pool_record(path, day, "member_observations", {
            "complete": True, "row_date": row["row_date"], "version": version,
            "page_timestamp": page,
        } | ({"market": row["market"]} if "market" in row else {}) | scan)


def tamper_committed_pool_record(path, predicate, edit):
    for file in path.glob("*.json"):
        envelope = json.loads(file.read_bytes())
        if predicate(envelope):
            edit(envelope["record"])
            file.write_text(json.dumps(envelope))
            return file
    raise AssertionError("committed fixture record missing")


def write_pool_fixture(path, pool):
    # Tests use this only to forge or replay observations in isolated evidence.
    day = pool["report_date"]
    assert not (path.parents[1] / ".daily-json" / f"{day}.commit-meta.json").exists()
    for file in path.glob("*.json"):
        file.unlink()
    for kind in POOL_KINDS:
        for index, record in enumerate(pool.get(kind, ())):
            record = {
                key: value for key, value in record.items()
                if key not in {"frame_schema", "raw_complete", "explicit_composite"}
            }
            file = path / f"{kind}-{index:04}.json"
            file.write_text(json.dumps({
                "schema_version": pool["schema_version"],
                "report_date": pool["report_date"], "kind": kind, "record": record,
                "launch": record.get("launch"),
            }))
            file.chmod(0o600)


def isolated_legacy_pool(host, pool):
    path = host.home / "legacy-replay" / pool["report_date"] / "pool"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_pool_fixture(path, pool)
    return path


def visual_export_command(
    host, cutoff, *, launched_at="2026-12-01T16:00+08:00", day="2026-12-02",
    pool_input=None,
):
    launch = visual_launch(host, day)
    skill = SERVICE / ".agents/skills/trend-v3-daily-report"
    return [
        sys.executable, str(skill / "collection.py"),
        "export-visual-evidence", "--day", day, "--launch", launch,
        "--launched-at", launched_at, "--cutoff", cutoff,
        "--input", str(pool_input or visual_pool(host, launch, day)),
    ]


def evening_visual_scans(host):
    host.tick("2026-12-01T16:00:00")
    rows = [group("A", version="a0"), group("B", version="b0")]
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", rows,
    ))
    rows = [group("A", version="a1"), group("B", version="b1")]
    page = "2026-12-01T20:30+08:00"
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board("2026-12-01T21:01:00", page, rows))[
        "candidates"
    ] == ["A", "B"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00",
        [member("A-current"), member("A-holiday", data_date="2026-11-30")],
    ))["complete"] is True
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board("2026-12-01T22:01:00", page, rows))[
        "candidates"
    ] == ["B"]
    assert host.skill("members", membership(
        "B", "2026-12-01T22:02:00", [member("B-current")],
    ))["complete"] is True


@pytest.mark.parametrize("temperature", ["热", None])
def test_hourly_option_series_requires_contract_scan_before_completion(
    host, temperature,
):
    host.tick("2026-12-07T16:00:00")
    group_name = "股指期权"
    series = "深证100ETF认沽"
    rows = [group(
        group_name, strength=87, market=None, indicator=None, data_date="2026-12-07",
    )]
    host.skill("board", board(
        "2026-12-07T16:01:00", "2026-12-07T15:30+08:00", rows,
    ))
    tick_visible_wechat(host, "2026-12-08T08:00:00")
    page = "2026-12-08T07:50+08:00"
    assert host.skill("board", board("2026-12-08T08:01:00", page, rows))[
        "candidates"
    ] == [group_name]
    first_level = [
        member(
            "sz100-put", data_date="2026-12-07", name=series, strength=100,
            instrument_type="option_series", temperature="热",
            signals=["右侧开始", "温转热"],
        ),
        member(
            "hs300-put", data_date="2026-12-07", name="沪深300ETF认沽", strength=95,
            instrument_type="option_series", temperature="温", signals=["右侧开始"],
        ),
    ]
    first = host.skill("members", membership(
        group_name, "2026-12-08T08:02:00", first_level,
    ))
    assert first["complete"] is False
    assert first["pending_series"] == [series]

    host.tick("2026-12-08T09:00:00")
    current = board("2026-12-08T09:01:00", page, rows)
    assert host.skill("probe", current)["reason"] == "pending_candidates"
    assert host.skill("board", current)["candidates"] == [group_name]
    assert host.skill("members", membership(
        group_name, "2026-12-08T09:02:00", first_level,
    ))["pending_series"] == [series]
    contracts = [
        member(
            code, name=name, data_date="2026-12-07", instrument_type="option",
            strength=99, temperature=temperature, signals=[label], expiry_group=expiry,
        )
        for code, name, label, expiry in (
            ("90007852", "深证100ETF沽3月4100", "温转热", "2027年03月"),
            ("90007846", "深证100ETF沽3月3500", "波动率放大", "2027年03月"),
            ("fixture-dec", "深证100ETF沽12月4100", "波动率放大", "2026年12月"),
            ("fixture-jun", "深证100ETF沽6月4100", "波动率放大", "2027年06月"),
            ("fixture-jan", "深证100ETF沽1月4100", "波动率放大", "2027年01月"),
        )
    ]
    complete = membership(
        group_name, "2026-12-08T09:08:00", contracts, page="series_components",
        series=series, series_identity=["US", "option_series", "sz100-put"],
        expiry_groups=[
            {"name": expiry, "count": count} for expiry, count in (
                ("2026年12月", 1), ("2027年03月", 2),
                ("2027年06月", 1), ("2027年01月", 1),
            )
        ],
    )
    for minute, damage in enumerate((
        {"tail_seen": False},
        {"tail_evidence": None},
        {"member_count": len(contracts) + 1},
        {"members": [contracts[1], *contracts[1:]]},
        {"members": [contracts[0] | {"data_date": "2026-12-09"}, *contracts[1:]]},
    ), start=3):
        partial = host.skill("members", complete | damage | {
            "observed_at": f"2026-12-08T09:{minute:02}:00+08:00",
        })
        assert partial["status"] == "partial"
        assert partial["complete"] is False
        assert partial["pending_series"] == [series]
    assert host.skill("members", complete)["complete"] is True

    host.tick("2026-12-08T10:00:00")
    assert host.skill("probe", board("2026-12-08T10:01:00", page, rows))[
        "scan_required"
    ] is False
    for cutoff, expected_complete in (
        ("2026-12-08T09:07+08:00", False),
        ("2026-12-08T10:05+08:00", True),
    ):
        export = host.run_offline(
            visual_export_command(
                host, cutoff, day="2026-12-08", launched_at="2026-12-07T16:00+08:00",
            ),
            capture_output=True, text=True, timeout=10,
        )
        assert export.returncode == 0, export.stderr
        result = json.loads(export.stdout)
        assert result["schema_version"] == 1
        assert result["classes"][group_name]["complete"] is expected_complete
        verified = [scan for scan in result["series_observations"] if scan["complete"]]
        assert bool(verified) is expected_complete
    scan, = verified
    assert scan["group"] == group_name and scan["series"] == series
    assert scan["series_identity"] == complete["series_identity"]
    assert scan["expiry_groups"] == complete["expiry_groups"]
    members = {row["instrument_id"]: row for row in scan["members"]}
    assert members["90007852"]["name"] == "深证100ETF沽3月4100"
    assert members["90007852"]["signals"] == ["温转热"]
    assert members["90007846"]["signals"] == ["波动率放大"]
    assert members["90007852"]["expiry_group"] == "2027年03月"


OPTION_CLASS = "股指期权"
OPTION_DATE = "2026-12-08"


def option_series_member(name, *, instrument_id=None):
    return member(
        instrument_id or name, name=name, data_date="2026-12-07",
        instrument_type="option_series",
        temperature="热", signals=["温转热"],
    )


def option_contract_scan(series, time, *, instrument_id=None, **extra):
    expiry = "2027年03月"
    contracts = [
        member(
            series + "-contract", data_date="2026-12-07", instrument_type="option",
            expiry_group=expiry,
        ),
    ]
    return membership(
        OPTION_CLASS, f"{OPTION_DATE}T{time}:00", contracts, page="series_components",
        series=series, series_identity=["US", "option_series", instrument_id or series],
        expiry_groups=[{"name": expiry, "count": len(contracts)}],
    ) | extra


def open_option_hourly_board(host):
    page = f"{OPTION_DATE}T07:50+08:00"
    rows = [group(
        OPTION_CLASS, version="option-v1", market=None, data_date="2026-12-07",
    )]
    host.tick("2026-12-07T16:00:00")
    host.skill("board", board(
        "2026-12-07T16:01:00", "2026-12-07T15:30+08:00",
        [rows[0] | {"version": "option-v0"}],
    ))
    tick_visible_wechat(host, f"{OPTION_DATE}T08:00:00")
    assert host.skill("board", board(f"{OPTION_DATE}T08:01:00", page, rows))[
        "candidates"
    ] == [OPTION_CLASS]
    return page, rows


def export_option_hourly_class(host, *, pool_input=None):
    result = host.run_offline(visual_export_command(
        host, f"{OPTION_DATE}T09:10+08:00", day=OPTION_DATE,
        launched_at="2026-12-07T16:00+08:00", pool_input=pool_input,
    ), capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["classes"][OPTION_CLASS]


def option_visual_pool(host):
    return visual_pool(host, visual_launch(host, OPTION_DATE), OPTION_DATE)


@pytest.mark.parametrize("missing", ["series_identity", "source"])
def test_hourly_option_subpage_requires_its_own_proof(host, missing):
    open_option_hourly_board(host)
    host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T08:02:00", [option_series_member("A")],
    ))
    pool = option_visual_pool(host)
    before = snapshot_pool(pool)
    proof = option_contract_scan("A", "08:03")
    del proof[missing]
    assert host.skill("members", proof) == {"status": "unverified", "complete": False}
    assert snapshot_pool(pool) == before
    assert export_option_hourly_class(host)["pending_series"] == ["A"]
    assert host.skill("members", option_contract_scan("A", "08:04"))["complete"] is True


def test_visual_export_treats_legacy_series_without_identity_as_incomplete(host):
    open_option_hourly_board(host)
    host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T08:02:00", [option_series_member("A")],
    ))
    assert host.skill("members", option_contract_scan("A", "08:03"))["complete"] is True
    pool = option_visual_pool(host)
    evidence = read_pool_fixture(pool)
    [observation] = evidence["series_observations"]
    del observation["series_identity"]
    replay = isolated_legacy_pool(host, evidence)

    projected = export_option_hourly_class(host, pool_input=replay)
    assert projected["complete"] is False
    assert projected["pending_series"] == ["A"]


def test_visual_export_uses_latest_complete_first_level_series_manifest(host):
    page, rows = open_option_hourly_board(host)
    assert host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T08:02:00", [option_series_member("A")],
    ))["pending_series"] == ["A"]

    host.tick(f"{OPTION_DATE}T09:00:00")
    host.skill("board", board(f"{OPTION_DATE}T09:01:00", page, rows))
    assert host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T09:02:00",
        [option_series_member("A"), option_series_member("B")],
    ))["pending_series"] == ["A", "B"]
    assert host.skill("members", option_contract_scan("A", "09:05"))[
        "pending_series"
    ] == ["B"]

    projected = export_option_hourly_class(host)
    assert projected["complete"] is False
    assert projected["pending_series"] == ["B"]
    assert projected["observed_at"] == f"{OPTION_DATE}T09:02:00+08:00"


@pytest.mark.parametrize("reconfirmed", [False, True])
def test_hourly_option_series_rejects_out_of_order_first_level_scan(host, reconfirmed):
    page, rows = open_option_hourly_board(host)
    host.tick(f"{OPTION_DATE}T09:00:00")
    assert host.skill("board", board(f"{OPTION_DATE}T09:01:00", page, rows))[
        "candidates"
    ] == [OPTION_CLASS]
    required = [option_series_member(name) for name in ("A", "B", "C")]
    if reconfirmed:
        host.skill("members", membership(
            OPTION_CLASS, f"{OPTION_DATE}T09:02:00", required,
        ))
    host.skill("members", membership(OPTION_CLASS, f"{OPTION_DATE}T09:05:00", required))
    late = host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T09:03:00", [option_series_member("A")],
    ))
    assert late == {"status": "unverified", "complete": False}
    result = host.skill("members", option_contract_scan("A", "09:06"))
    assert result["complete"] is False
    assert result["pending_series"] == ["B", "C"]
    projected = export_option_hourly_class(host)
    assert projected["complete"] is False
    assert projected["pending_series"] == ["B", "C"]


def test_hourly_option_series_refuses_a_conflicting_manifest_at_the_same_time(host):
    open_option_hourly_board(host)
    first = membership(OPTION_CLASS, f"{OPTION_DATE}T08:02:00", [
        option_series_member("A"), option_series_member("B"),
    ])
    assert host.skill("members", first)["pending_series"] == ["A", "B"]
    assert host.skill("members", option_contract_scan("A", "08:03"))[
        "pending_series"
    ] == ["B"]

    pool = option_visual_pool(host)
    before = snapshot_pool(pool)
    revised = [option_series_member("A"), option_series_member("C")]
    for conflicting in (revised, []):
        result = host.skill("members", first | {
            "members": conflicting, "member_count": len(conflicting),
        })
        assert result == {"status": "unverified", "complete": False}
        assert snapshot_pool(pool) == before
    assert host.skill("members", first)["pending_series"] == ["B"]

    assert host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T08:04:00", revised,
    ))["pending_series"] == ["A", "C"]
    result = host.skill("members", option_contract_scan("C", "08:05"))
    assert result["complete"] is False
    assert result["pending_series"] == ["A"]
    projected = export_option_hourly_class(host)
    assert projected["complete"] is False
    assert projected["pending_series"] == ["A"]


def test_visual_export_rejects_conflicting_first_level_manifests_at_same_time(host):
    open_option_hourly_board(host)
    host.skill("members", membership(OPTION_CLASS, f"{OPTION_DATE}T08:02:00", [
        option_series_member("A"), option_series_member("B"),
    ]))
    host.skill("members", option_contract_scan("A", "08:03"))
    assert host.skill("members", option_contract_scan("B", "08:04"))["complete"] is True

    pool = option_visual_pool(host)
    evidence = read_pool_fixture(pool)
    [first] = evidence["member_observations"]
    [series_a, series_b] = first["members"]
    conflicting = first | {
        "members": [series_a, series_b | {"name": "C", "instrument_id": "C"}],
    }
    evidence["member_observations"].insert(0, conflicting)
    replay = isolated_legacy_pool(host, evidence)

    projected = export_option_hourly_class(host, pool_input=replay)
    assert projected["complete"] is False
    assert projected["pending_series"] == ["A", "B"]


@pytest.mark.parametrize("continuation", ["same-page", "new-page", "repeat-class"])
def test_hourly_option_series_progress_survives_next_board_read(host, continuation):
    page, rows = open_option_hourly_board(host)
    required = [option_series_member("A"), option_series_member("B")]
    assert host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T08:02:00", required,
    ))["pending_series"] == ["A", "B"]
    assert host.skill("members", option_contract_scan("A", "08:03"))[
        "pending_series"
    ] == ["B"]

    host.tick(f"{OPTION_DATE}T09:00:00")
    if continuation == "new-page":
        page = f"{OPTION_DATE}T08:50+08:00"
    current = board(f"{OPTION_DATE}T09:01:00", page, rows)
    assert host.skill("probe", current)["scan_required"] is True
    assert host.skill("board", current)["candidates"] == [OPTION_CLASS]
    if continuation == "repeat-class":
        assert host.skill("members", membership(
            OPTION_CLASS, f"{OPTION_DATE}T09:02:00", required,
        ))["pending_series"] == ["B"]
    assert host.skill("members", option_contract_scan("B", "09:05"))["complete"] is True
    assert export_option_hourly_class(host)["complete"] is True


@pytest.mark.parametrize("advanced_page", [False, True])
def test_hourly_option_series_requires_observed_class_version_for_continuation(
    host, advanced_page,
):
    page, rows = open_option_hourly_board(host)
    host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T08:02:00",
        [option_series_member("A"), option_series_member("B")],
    ))
    assert host.skill("members", option_contract_scan("A", "08:03"))[
        "pending_series"
    ] == ["B"]
    if advanced_page:
        page = f"{OPTION_DATE}T08:50+08:00"
    host.tick(f"{OPTION_DATE}T09:00:00")
    unverified = [{key: value for key, value in rows[0].items() if key != "version"}]
    unreadable_version = host.skill("board", board(
        f"{OPTION_DATE}T09:01:00", page, unverified,
    ))
    assert host.skill("members", option_contract_scan("B", "09:03")) == {
        "status": "unverified", "complete": False,
    }
    assert host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T09:04:00", [option_series_member("A")],
    )) == {"status": "unverified", "complete": False}
    assert unreadable_version["candidates"] == []
    host.tick(f"{OPTION_DATE}T10:00:00")
    resumed = board(f"{OPTION_DATE}T10:01:00", page, rows)
    assert host.skill("probe", resumed)["scan_required"] is True
    assert host.skill("board", resumed)["candidates"] == [OPTION_CLASS]
    assert host.skill("members", option_contract_scan("B", "10:02"))["complete"] is True


def test_hourly_option_series_does_not_reuse_completion_for_a_new_identity(host):
    page, rows = open_option_hourly_board(host)
    host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T08:02:00",
        [option_series_member("A", instrument_id="id-a1"), option_series_member("B")],
    ))
    first_contracts = option_contract_scan("A", "08:03", instrument_id="id-a1")
    assert host.skill("members", first_contracts)["pending_series"] == ["B"]
    host.tick(f"{OPTION_DATE}T09:00:00")
    host.skill("board", board(f"{OPTION_DATE}T09:01:00", page, rows))
    result = host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T09:02:00",
        [option_series_member("A", instrument_id="id-a2"), option_series_member("B")],
    ))
    assert result["pending_series"] == ["A", "B"]
    pool = option_visual_pool(host)
    before = snapshot_pool(pool)
    assert host.skill("members", option_contract_scan(
        "A", "09:04", instrument_id="id-a1",
    )) == {"status": "unverified", "complete": False}
    assert snapshot_pool(pool) == before
    result = host.skill("members", option_contract_scan("B", "09:05"))
    assert result["complete"] is False
    assert result["pending_series"] == ["A"]
    projected = export_option_hourly_class(host)
    assert projected["complete"] is False
    assert projected["pending_series"] == ["A"]


@pytest.mark.parametrize(
    "gap", ["missing-groups", "one-of-four", "missing-month", "unknown-month"],
)
def test_hourly_option_series_requires_verified_expiry_coverage(host, gap):
    open_option_hourly_board(host)
    host.skill("members", membership(
        OPTION_CLASS, f"{OPTION_DATE}T08:02:00", [option_series_member("A")],
    ))
    proof = option_contract_scan("A", "08:03")
    if gap == "missing-groups":
        del proof["expiry_groups"]
    elif gap == "one-of-four":
        proof.update(
            member_count=4, tail_reconciled=True,
            reconciliation_evidence="fixture tail",
        )
        proof["expiry_groups"].extend(
            {"name": month, "count": 1}
            for month in ("2026年12月", "2027年01月", "2027年06月")
        )
    elif gap == "missing-month":
        del proof["members"][0]["expiry_group"]
    else:
        proof["members"][0]["expiry_group"] = "2028年03月"
    result = host.skill("members", proof)
    assert result["status"] == "partial"
    assert result["complete"] is False
    assert result["pending_series"] == ["A"]


def test_hourly_visual_probe_skips_full_scan_only_when_settled_baseline_matches(host):
    evening_visual_scans(host)
    pool = visual_pool(host, visual_launch(host))
    original = snapshot_pool(pool)
    host.tick("2026-12-01T23:00:00")
    rows = [group("A", version="a1"), group("B", version="b1")]
    head = board(
        "2026-12-01T23:01:00", "2026-12-01T20:30+08:00", rows[:1],
        complete=False,
    )
    expected = {
        "status": "unchanged", "scan_required": False,
        "candidates": [], "publishable_classes": [],
        "page_timestamp": "2026-12-01T20:30:00+08:00",
    }
    assert host.skill("probe", head) == expected
    assert host.skill("probe", head) == expected
    assert snapshot_pool(pool) == original
    export = host.run_offline(
        visual_export_command(host, "2026-12-01T23:05+08:00"),
        capture_output=True, text=True, timeout=10,
    )
    assert export.returncode == 0, export.stderr
    exported = json.loads(export.stdout)
    assert exported["board"]["complete"] is True
    assert exported["board"]["observed_at"] == "2026-12-01T22:01:00+08:00"
    assert all(exported["classes"][name]["complete"] for name in ("A", "B"))

    next_page = "2026-12-01T22:30+08:00"
    rows[0] = group("A", version="a2")
    assert host.skill("board", board("2026-12-01T23:06:00", next_page, rows))[
        "candidates"
    ] == ["A"]
    saved = snapshot_pool(pool)
    assert host.skill("probe", board(
        "2026-12-01T23:07:00", next_page, rows[:1], complete=False,
    )) == {
        "status": "board_already_observed", "scan_required": False,
        "candidates": [], "publishable_classes": [],
    }
    assert snapshot_pool(pool) == saved
    assert host.skill("members", membership(
        "A", "2026-12-01T23:08:00", [member("A-current")],
    ))["complete"] is True


def test_hourly_visual_probe_requires_full_scan_on_new_publishable_calendar(host):
    page = "2026-12-01T19:30+08:00"
    rows = [group("A", strength=55)]
    host.tick("2026-12-01T20:00:00")
    baseline = board("2026-12-01T20:01:00", page, rows)
    del baseline["applicability"]
    first = host.skill("board", baseline)
    assert first["status"] == "baseline"
    assert first["publishable_classes"] == first["candidates"] == []

    host.tick("2026-12-01T21:00:00")
    result = host.skill("probe", board("2026-12-01T21:01:00", page, rows))
    assert result == {
        "status": "scan_required", "scan_required": True,
        "reason": "publishable_classes_changed",
        "candidates": [], "publishable_classes": [],
    }
    published = host.skill("board", board("2026-12-01T21:02:00", page, rows))
    assert published["publishable_classes"] == ["A"]
    assert published["candidates"] == []

    host.tick("2026-12-01T22:00:00")
    settled = host.skill("probe", board("2026-12-01T22:01:00", page, rows))
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


def test_hourly_visual_probe_requires_full_scan_on_verified_publishable_revocation(
    host,
):
    page = "2026-12-01T15:30+08:00"
    board_date = "2026-12-01"
    rows = [
        group("A", strength=55, market="us_equity", data_date=board_date),
        group("B", strength=55, market="hk_equity", data_date=board_date),
    ]
    targets = {"us_equity": board_date, "hk_equity": board_date}
    calendars = {
        market: {
            "state": "verified", "kind": "equity", "report_date": "2026-12-02",
            "basis_date": board_date, "covered_through": board_date,
            "sessions": [board_date], "source": f"fixture/{market}-calendar",
        }
        for market in targets
    }
    host.tick("2026-12-01T16:00:00")
    baseline = board("2026-12-01T16:01:00", page, rows) | {
        "applicability": {"targets": targets, "target_evidence": calendars},
    }
    first = host.skill("board", baseline)
    assert first["publishable_classes"] == ["A", "B"]
    assert first["candidates"] == []

    corrected_us = calendars["us_equity"] | {"sessions": ["2026-11-30"]}
    corrected_targets = targets | {"us_equity": "2026-11-30"}
    hk_only = {
        "targets": {"hk_equity": board_date},
        "target_evidence": {"hk_equity": calendars["hk_equity"]},
    }
    invalid_corrections = [
        corrected_us | {"state": "unverified"},
        corrected_us | {"sessions": "2026-11-30"},
        corrected_us | {"observed_at": "2026-12-01T20:05:00+08:00"},
    ]
    negative_scopes = [
        None,
        *(
            {
                "targets": corrected_targets,
                "target_evidence": calendars | {"us_equity": proof},
            }
            for proof in invalid_corrections
        ),
        hk_only,
    ]
    for hour, scope in enumerate(negative_scopes, 17):
        host.tick(f"2026-12-01T{hour}:00:00")
        head = board(f"2026-12-01T{hour}:01:00", page, rows[:1], complete=False)
        del head["applicability"]
        if scope is not None:
            head["applicability"] = scope
        result = host.skill("probe", head)
        assert result["status"] == "unchanged"
        assert result["scan_required"] is False

    corrected_scope = {
        "targets": corrected_targets,
        "target_evidence": calendars | {"us_equity": corrected_us},
    }
    host.tick("2026-12-01T22:00:00")
    head = board("2026-12-01T22:01:00", page, rows[:1], complete=False) | {
        "applicability": corrected_scope,
    }
    assert host.skill("probe", head) == {
        "status": "scan_required", "scan_required": True,
        "reason": "publishable_classes_changed",
        "candidates": [], "publishable_classes": [],
    }
    rescanned = host.skill("board", board("2026-12-01T22:02:00", page, rows) | {
        "applicability": corrected_scope,
    })
    assert rescanned["publishable_classes"] == ["B"]
    assert rescanned["candidates"] == []

    host.tick("2026-12-01T23:00:00")
    settled = host.skill("probe", head | {"observed_at": "2026-12-01T23:01:00+08:00"})
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


def test_hourly_visual_probe_preserves_unfinished_candidate_across_retry(host):
    host.tick("2026-12-01T16:00:00")
    baseline = board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("A", version="a0")],
    )
    assert host.skill("board", baseline)["candidates"] == ["A"]

    page = "2026-12-01T20:30+08:00"
    rows = [group("A", version="a1")]
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board("2026-12-01T21:01:00", page, rows))[
        "candidates"
    ] == ["A"]

    host.tick("2026-12-01T22:00:00")
    head = board("2026-12-01T22:01:00", page, rows)
    expected = {
        "status": "scan_required", "scan_required": True,
        "reason": "pending_candidates", "candidates": [], "publishable_classes": [],
    }
    assert host.skill("probe", head) == expected
    del head["applicability"]
    head["observed_at"] = "2026-12-01T22:02:00+08:00"
    assert host.skill("probe", head) == expected

    assert host.skill("board", board("2026-12-01T22:03:00", page, rows))[
        "candidates"
    ] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:04:00", [member("A-current")],
    ))["complete"] is True
    host.tick("2026-12-01T23:00:00")
    settled = host.skill("probe", board("2026-12-01T23:01:00", page, rows))
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


@pytest.mark.parametrize("missing", ["A", "B"])
def test_hourly_visual_probe_requires_full_scan_when_baseline_row_lacks_source(
    host, missing,
):
    page = "2026-12-01T15:30+08:00"
    rows = [group("A", strength=55)]
    if missing == "B":
        rows.append(group("B", strength=55))
    baseline_rows = [
        row | {"source": None} if row["name"] == missing else row for row in rows
    ]
    host.tick("2026-12-01T16:00:00")
    baseline = host.skill("board", board("2026-12-01T16:01:00", page, baseline_rows))
    assert baseline["status"] == "baseline"
    assert baseline["publishable_classes"] == (["A"] if missing == "B" else [])

    host.tick("2026-12-01T17:00:00")
    head = board("2026-12-01T17:01:00", page, rows[:1], complete=False) | {
        "header_count": len(rows),
    }
    result = host.skill("probe", head)
    assert result["scan_required"] is True
    assert result["reason"] == "incomplete_baseline"
    rescanned = host.skill("board", board("2026-12-01T17:02:00", page, rows))
    assert rescanned["publishable_classes"] == [row["name"] for row in rows]

    host.tick("2026-12-01T18:00:00")
    fresh = host.skill("probe", head | {
        "observed_at": "2026-12-01T18:01:00+08:00",
        "rows": [rows[0] | {"source": "fixture/fresh-screenshot"}],
    })
    assert fresh["status"] == "unchanged"
    assert fresh["scan_required"] is False


def us_equity_applicability(target):
    return {
        "targets": {"us_equity": target},
        "target_evidence": {"us_equity": {
            "state": "verified", "kind": "equity", "report_date": "2026-12-02",
            "basis_date": "2026-12-01", "covered_through": "2026-12-01",
            "sessions": [target], "source": "fixture/us-equity-calendar",
        }},
    }


@pytest.mark.parametrize("intervening", ["partial", "unproven"])
def _probe_retains_publishable_eligibility(host, intervening):
    page = "2026-12-01T15:30+08:00"
    rows = [group("A", strength=55, market="us_equity")]
    original = us_equity_applicability("2026-12-01")
    corrected = us_equity_applicability("2026-11-30")
    host.tick("2026-12-01T16:00:00")
    baseline = board("2026-12-01T16:01:00", page, rows)
    if intervening == "partial":
        del baseline["applicability"]
        expected = []
    else:
        baseline["applicability"] = original
        expected = ["A"]
    first = host.skill("board", baseline)
    assert first["status"] == "baseline"
    assert first["publishable_classes"] == expected

    host.tick("2026-12-01T17:00:00")
    if intervening == "partial":
        middle = board("2026-12-01T17:01:00", page, rows, complete=False) | {
            "applicability": original, "header_count": 1,
        }
        partial = host.skill("board", middle)
        assert partial["status"] == "partial"
        assert partial["publishable_classes"] == ["A"]
    else:
        middle = board("2026-12-01T17:01:00", page, rows)
        del middle["applicability"]
        unproven = host.skill("board", middle)
        assert unproven["status"] == "baseline"
        assert unproven["publishable_classes"] == []

    host.tick("2026-12-01T18:00:00")
    head = board("2026-12-01T18:01:00", page, rows) | {"applicability": corrected}
    result = host.skill("probe", head)
    assert result["scan_required"] is True
    assert result["reason"] == "publishable_classes_changed"
    reviewed = host.skill("board", head | {"observed_at": "2026-12-01T18:02:00+08:00"})
    assert reviewed["publishable_classes"] == []

    host.tick("2026-12-01T19:00:00")
    settled = host.skill("probe", head | {"observed_at": "2026-12-01T19:01:00+08:00"})
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


# Keep the specified pytest nodeid within the source line-length limit.
globals()[
    "test_hourly_visual_probe_retains_publishable_eligibility_"
    "across_partial_and_unproven_boards"
] = _probe_retains_publishable_eligibility


def test_hourly_visual_probe_requires_settled_full_scan_after_updating_page_header(
    host,
):
    page = "2026-12-01T15:30+08:00"
    rows = [group("A", strength=55)]
    host.tick("2026-12-01T16:00:00")
    first = host.skill("board", board(
        "2026-12-01T16:01:00", page, rows, indicator="flashing_yellow",
    ))
    assert first["status"] == "baseline"
    assert first["page_update"] == "updating"

    host.tick("2026-12-01T17:00:00")
    head = board("2026-12-01T17:01:00", page, rows, complete=False) | {
        "header_count": 1,
    }
    result = host.skill("probe", head)
    assert result["scan_required"] is True
    assert result["reason"] == "baseline_not_settled"
    partial = host.skill("board", head | {"observed_at": "2026-12-01T17:02:00+08:00"})
    assert partial["status"] == "partial"
    retry = host.skill("probe", head | {"observed_at": "2026-12-01T17:03:00+08:00"})
    assert retry["scan_required"] is True
    assert retry["reason"] == "baseline_not_settled"

    full = host.skill("board", board("2026-12-01T17:04:00", page, rows))
    assert full["status"] == "baseline"
    assert full["page_update"] == "updated"
    host.tick("2026-12-01T18:00:00")
    settled = host.skill("probe", head | {"observed_at": "2026-12-01T18:01:00+08:00"})
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


@pytest.mark.parametrize("ineligible_by", ["strength", "calendar"])
def test_hourly_visual_board_clears_confirmed_ineligible_pending_candidate_only(
    host, ineligible_by,
):
    original = us_equity_applicability("2026-12-01")
    host.tick("2026-12-01T16:00:00")
    old = group("A", market="us_equity", version="a0")
    initial = board("2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [old])
    first = host.skill("board", initial | {"applicability": original})
    assert first["candidates"] == ["A"]

    page = "2026-12-01T16:30+08:00"
    row = group("A", market="us_equity", version="a1")
    host.tick("2026-12-01T17:00:00")
    current = board("2026-12-01T17:01:00", page, [row])
    assert host.skill("board", current | {"applicability": original})[
        "candidates"
    ] == ["A"]

    host.tick("2026-12-01T18:00:00")
    updating = row | {"strength": 55, "indicator": "flashing_yellow"}
    uncertain = board("2026-12-01T18:01:00", page, [updating])
    assert host.skill("board", uncertain | {"applicability": original})[
        "candidates"
    ] == []

    host.tick("2026-12-01T19:00:00")
    without_calendar = board("2026-12-01T19:01:00", page, [row])
    del without_calendar["applicability"]
    assert host.skill("board", without_calendar)["candidates"] == ["A"]
    host.tick("2026-12-01T20:00:00")
    pending = host.skill("probe", without_calendar | {
        "observed_at": "2026-12-01T20:01:00+08:00",
    })
    assert pending["scan_required"] is True
    assert pending["reason"] == "pending_candidates"

    if ineligible_by == "strength":
        revised_row = row | {"strength": 55}
        applicability = original
        expected_publishable = ["A"]
    else:
        revised_row = row
        applicability = us_equity_applicability("2026-11-30")
        expected_publishable = []
    verified = board("2026-12-01T20:02:00", page, [revised_row]) | {
        "applicability": applicability,
    }
    confirmed = host.skill("board", verified)
    assert confirmed["candidates"] == ([] if ineligible_by == "strength" else ["A"])
    assert confirmed["publishable_classes"] == expected_publishable

    host.tick("2026-12-01T21:00:00")
    settled = host.skill("probe", verified | {
        "observed_at": "2026-12-01T21:01:00+08:00",
    })
    if ineligible_by == "strength":
        assert settled["status"] == "unchanged"
        assert settled["scan_required"] is False
    else:
        assert settled["scan_required"] and settled["reason"] == "pending_candidates"


def test_hourly_visual_probe_isolates_publishability_across_1600_handover(host):
    page = "2026-12-01T14:30+08:00"
    host.tick("2026-12-01T15:00:00")
    previous_rows = [group("A", strength=55, data_date="2026-11-30")]
    previous = host.skill("board", board("2026-12-01T15:01:00", page, previous_rows))
    assert previous["publishable_classes"] == ["A"]
    previous_launch = json.loads(
        (host.state / "2026-12-01.launch.json").read_bytes()
    )["launch"]

    host.tick("2026-12-01T16:00:00")
    assert visual_launch(host) != previous_launch
    current_rows = [group("A", strength=55)]
    unproven = board("2026-12-01T16:01:00", page, current_rows)
    del unproven["applicability"]
    first = host.skill("board", unproven)
    assert first["publishable_classes"] == first["candidates"] == []

    host.tick("2026-12-01T17:00:00")
    head = board("2026-12-01T17:01:00", page, current_rows)
    result = host.skill("probe", head)
    assert result["scan_required"] is True
    assert result["reason"] == "publishable_classes_changed"
    published = host.skill(
        "board", head | {"observed_at": "2026-12-01T17:02:00+08:00"},
    )
    assert published["publishable_classes"] == ["A"]

    host.tick("2026-12-01T18:00:00")
    settled = host.skill("probe", head | {"observed_at": "2026-12-01T18:01:00+08:00"})
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


@pytest.mark.parametrize("evidence", ["candidate", "publishability"])
def test_hourly_visual_unsourced_row_cannot_clear_candidate_or_publishability(
    host, evidence,
):
    original = us_equity_applicability("2026-12-01")
    row = group(
        "A", market="us_equity", strength=80 if evidence == "candidate" else 55,
        version="a1",
    )
    host.tick("2026-12-01T16:00:00")
    baseline = board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [row | {"version": "a0"}],
    ) | {"applicability": original}
    assert host.skill("board", baseline)["candidates"] == (
        ["A"] if evidence == "candidate" else []
    )

    page = "2026-12-01T16:30+08:00"
    host.tick("2026-12-01T17:00:00")
    full = board("2026-12-01T17:01:00", page, [row]) | {"applicability": original}
    first = host.skill("board", full)
    assert first["candidates"] == (["A"] if evidence == "candidate" else [])
    assert first["publishable_classes"] == ["A"]

    host.tick("2026-12-01T18:00:00")
    unsourced = row | {"source": None, "row_date": "2026-11-30"}
    conflict = board("2026-12-01T18:01:00", page, [unsourced]) | {
        "applicability": original,
    }
    second = host.skill("board", conflict)
    assert second["status"] == "current"
    assert second["publishable_classes"] == second["candidates"] == []

    host.tick("2026-12-01T19:00:00")
    restored = board("2026-12-01T19:01:00", page, [row])
    del restored["applicability"]
    third = host.skill("board", restored)
    assert third["publishable_classes"] == []
    assert third["candidates"] == (["A"] if evidence == "candidate" else [])

    host.tick("2026-12-01T20:00:00")
    head = restored | {"observed_at": "2026-12-01T20:01:00+08:00"}
    if evidence == "publishability":
        head["applicability"] = us_equity_applicability("2026-11-30")
    result = host.skill("probe", head)
    assert result["scan_required"] is True
    assert result["reason"] == (
        "pending_candidates" if evidence == "candidate"
        else "publishable_classes_changed"
    )


def test_cross_midnight_dec19_sample_reproduces_probe_and_board_publishability(
    tmp_path,
):
    trading_day = "2026-12-18"
    prior_day = "2026-12-17"
    report_day = "2026-12-19"
    baseline_page = f"{trading_day}T16:00+08:00"
    evening_page = f"{trading_day}T17:50+08:00"
    calendar = {"applicability": {"builtin": True}}
    baseline_facts = [
        ("中国国债期货", "CFFEX", prior_day, 93, "热"),
        ("金融期货", None, prior_day, 80, "平"),
        ("原油", "UNKNOWN", prior_day, 73, "温"),
        ("全球股指", None, prior_day, 67, "平"),
        ("ETF基金", "UNKNOWN", trading_day, 67, "平"),
        ("A股", "CN", trading_day, 60, "平"),
        ("股指期权", None, prior_day, 47, "平"),
        ("REITs", "UNKNOWN", trading_day, 43, "平"),
        ("商品期货", None, prior_day, 33, "平"),
        ("黄金", "SHFE", prior_day, 27, "平"),
        ("可转债", "CN", prior_day, 23, "凉"),
        ("港股", "HK", prior_day, 20, "凉"),
        ("香港ETF", "HK", prior_day, 17, "凉"),
        ("美元", "UNKNOWN", prior_day, 55, "平"),
        ("在岸人民币", "UNKNOWN", prior_day, 53, "平"),
        ("未上市公司", None, "2026-12-07", 52, "平"),
        ("现金", None, prior_day, 50, "平"),
        ("韩国KOSPI200", "KR", prior_day, 54, "平"),
        ("美股", "US", prior_day, 58, "平"),
        ("美国国债", "US", "2026-12-15", 53, "平"),
        ("美国ETF", "US", prior_day, 52, "平"),
        ("老登资产代表", None, prior_day, 50, "平"),
        ("BTC", "加密币", prior_day, 40, "平"),
    ]
    baseline_rows = [
        group(
            name, market=market, data_date=day, strength=strength,
            temperature=temperature,
            signals=["温转热"] if name == "中国国债期货" else [],
        )
        for name, market, day, strength, temperature in baseline_facts
    ]
    evening_changes = {
        "中国国债期货": {"strength": 90, "temperature": "温", "signals": []},
        "全球股指": {"strength": 63},
        "股指期权": {"strength": 40},
        "黄金": {"strength": 30, "temperature": "凉"},
    }
    evening_rows = [
        row | {"row_date": trading_day, "indicator": None}
        | evening_changes.get(row["name"], {})
        for row in baseline_rows[:13]
    ] + baseline_rows[13:]

    def start_baseline(scheduled):
        scheduled.tick(f"{trading_day}T16:00:00")
        result = scheduled.skill("board", board(
            f"{trading_day}T16:01:00", baseline_page, baseline_rows,
        ) | calendar)
        assert result["publishable_classes"] == ["A股"]

    def evening_board(observed):
        return board(observed, evening_page, evening_rows, indicator=None)

    with pytest.MonkeyPatch.context() as patch:
        evening_host = make_scheduled_host(tmp_path / "fixture/evening", patch)
        start_baseline(evening_host)
        evening_host.tick(f"{trading_day}T22:00:00")
        before = evening_host.skill(
            "board", evening_board(f"{trading_day}T22:01:00") | calendar,
        )

    with pytest.MonkeyPatch.context() as patch:
        midnight_host = make_scheduled_host(tmp_path / "fixture/midnight", patch)
        start_baseline(midnight_host)
        midnight_host.tick(f"{report_day}T00:00:00")
        probe = midnight_host.skill(
            "probe", evening_board(f"{report_day}T00:01:00") | calendar,
        )
        assert probe["scan_required"] is True
        assert probe["reason"] == "page_timestamp_changed"
        after = midnight_host.skill(
            "board", evening_board(f"{report_day}T00:02:00") | calendar,
        )
        assert after["publishable_classes"] == [
            "中国国债期货", "金融期货", "全球股指", "A股", "股指期权", "商品期货",
            "黄金", "可转债", "港股", "香港ETF",
        ]
        assert after["candidates"] == ["中国国债期货", "港股", "香港ETF"]
        decisions = {item["name"]: item for item in after["class_decisions"]}
        for name in ("原油", "ETF基金", "REITs", "韩国KOSPI200"):
            assert decisions[name]["reason"] == "waiting_update"
            assert decisions[name]["update"] == "unknown"
        for name in ("美股", "美国国债", "美国ETF", "BTC"):
            assert decisions[name]["reason"] == "waiting_update"
            assert decisions[name]["update"] == "stale"
        assert decisions["A股"]["reason"] == "ineligible_strength_or_temperature"
        for key in ("publishable_classes", "candidates", "classes", "class_decisions"):
            assert after[key] == before[key]

        midnight_host.tick(f"{report_day}T01:00:00")
        pending = midnight_host.skill(
            "probe", evening_board(f"{report_day}T01:01:00") | calendar,
        )
        assert pending["scan_required"] is True
        assert pending["reason"] == "pending_candidates"
        resumed = midnight_host.skill(
            "board", evening_board(f"{report_day}T01:02:00") | calendar,
        )
        assert resumed["candidates"] == after["candidates"]
        for name, market, strength, temperature in (
            ("中国国债期货", "CFFEX", 90, "温"),
            ("港股", "HK", 18, "凉"),
            ("香港ETF", "HK", 17, "凉"),
        ):
            quote = member(
                f"fixture-{name}", data_date=trading_day, market=market,
                strength=strength, temperature=temperature,
            )
            complete = midnight_host.skill("members", membership(
                name, f"{report_day}T01:03:00", [quote],
            ))
            assert complete["complete"] is True
        midnight_host.tick(f"{report_day}T02:00:00")
        settled = midnight_host.skill(
            "probe", evening_board(f"{report_day}T02:01:00") | calendar,
        )
        assert settled["status"] == "unchanged"
        assert settled["scan_required"] is False

    with pytest.MonkeyPatch.context() as patch:
        no_calendar_host = make_scheduled_host(tmp_path / "fixture/uncalendared", patch)
        no_calendar_host.tick(f"{report_day}T00:00:00")
        unverified = evening_board(f"{report_day}T00:01:00")
        del unverified["applicability"]
        baseline = no_calendar_host.skill("board", unverified)
        assert baseline["publishable_classes"] == []
        assert baseline["candidates"] == ["中国国债期货", "港股", "香港ETF"]
        no_calendar_host.tick(f"{report_day}T01:00:00")
        verified = no_calendar_host.skill(
            "probe", evening_board(f"{report_day}T01:01:00") | calendar,
        )
        assert verified["scan_required"] is True
        assert verified["reason"] in {
            "publishable_classes_changed", "pending_candidates",
        }


def test_cross_midnight_mixed_market_holidays_and_negative_guards(host):
    holiday = "2026-11-26"
    report_day = "2026-11-27"
    calendar = {"applicability": {"builtin": True}}
    rows = [
        group(
            "美股", market="US", data_date="2026-11-25",
            strength=85, temperature="热",
        ),
        group("港股", market="HK", data_date=holiday, strength=18, temperature="凉"),
        group("A股", market="CN", data_date=holiday, strength=55, temperature="平"),
        group(
            "过期美股", market="US", data_date="2026-11-24",
            strength=90, temperature="热",
        ),
        group(
            "冲突美股", market="US", data_date=holiday, strength=90, temperature="热",
        ),
        group(
            "无源港股", market="HK", data_date=holiday, strength=90, temperature="热",
        ) | {"source": None},
        group(
            "超前港股", market="HK", data_date=report_day,
            strength=90, temperature="热",
        ),
        group(
            "更新中A股", market="CN", data_date=holiday, strength=90, temperature="热",
            indicator="flashing_yellow",
        ),
    ]
    host.tick(f"{holiday}T16:00:00")
    baseline = host.skill("board", board(
        f"{holiday}T16:01:00", f"{holiday}T16:00+08:00", rows[:3],
    ) | calendar)
    assert baseline["candidates"] == ["美股", "港股"]
    host.tick(f"{report_day}T00:00:00")

    future = board(
        f"{report_day}T00:01:00", f"{report_day}T00:05+08:00", rows[:3],
    ) | calendar
    probe = host.skill("probe", future)
    assert probe["scan_required"] is True
    assert probe["reason"] == "unverified_page_time"
    invalid = host.skill("board", future)
    assert invalid["status"] == "unknown_version"
    assert invalid.get("publishable_classes", []) == invalid["candidates"] == []

    reading = board(f"{report_day}T00:01:00", f"{holiday}T17:50+08:00", rows)
    reading["page_indicator"] = "flashing_yellow"
    result = host.skill("board", reading | calendar)
    assert result["page_update"] == "updating"
    assert result["publishable_classes"] == ["美股", "港股", "A股"]
    assert result["candidates"] == ["美股", "港股", "过期美股", "冲突美股"]
    decisions = {item["name"]: item for item in result["class_decisions"]}
    assert decisions["过期美股"]["update"] == "stale"
    assert "过期美股" not in result["publishable_classes"]
    assert "冲突美股" not in result["publishable_classes"]
    assert decisions["无源港股"]["reason"] == "unverified_source"
    assert decisions["无源港股"]["update"] == "unknown"
    assert decisions["超前港股"]["reason"] == "date_conflict"
    assert decisions["更新中A股"]["update"] == "updating"
    assert decisions["更新中A股"]["reason"] == "updating"

    host.tick(f"{report_day}T01:00:00")
    proof = {
        "state": "verified", "kind": "continuous", "report_date": holiday,
        "basis_date": "2026-11-25", "source": "fixture/wrong-report-day",
    }
    wrong_day = host.skill("board", reading | {
        "observed_at": f"{report_day}T01:01:00+08:00",
        "applicability": {
            "targets": {market: "2026-11-25" for market in ("CN", "HK", "US")},
            "target_evidence": dict.fromkeys(("CN", "HK", "US"), proof),
        },
    })
    assert wrong_day["publishable_classes"] == []
    assert wrong_day["candidates"] == ["美股", "港股", "过期美股", "冲突美股"]

    friday = "2026-12-18"
    sunday = "2026-12-20"
    monday = "2026-12-21"
    weekend_rows = [
        group("A股", market="CN", data_date=friday, strength=55, temperature="平"),
        group("BTC", market="加密币", data_date=friday),
        group("BTC冲突", market="加密币", data_date=sunday),
    ]
    host.tick(f"{sunday}T16:00:00")
    host.tick(f"{monday}T00:00:00")
    weekend = host.skill("board", board(
        f"{monday}T00:01:00", f"{friday}T17:50+08:00", weekend_rows,
    ) | calendar)
    assert weekend["publishable_classes"] == ["A股"]
    assert weekend["candidates"] == []
    decisions = {item["name"]: item for item in weekend["class_decisions"]}
    assert decisions["BTC"]["update"] == "stale"
    assert decisions["BTC"]["reason"] == "waiting_update"
    assert decisions["BTC冲突"]["reason"] == "date_conflict"


@pytest.mark.parametrize("complete", [True, False], ids=["complete", "partial"])
def test_cross_midnight_board_rejects_unverified_rows(host, complete):
    day, report_day = "2026-12-18", "2026-12-19"
    page = f"{day}T17:50+08:00"
    unknown = " unknown "
    scope = {"applicability": {
        "builtin": True, "targets": {unknown: day},
        "target_evidence": {unknown: {
            "state": "verified", "kind": "continuous", "report_date": report_day,
            "basis_date": day, "source": "fixture/forged-unknown-market",
        }},
    }}
    valid = [
        group("A股", market="CN", data_date=day, indicator=None),
        group("Composite", market=None, data_date=day),
    ]
    missing = group("Missing market", data_date=day)
    del missing["market"]
    malformed = [group("List indicator", market="CN", data_date=day),
                 group("Yellow indicator", market=None, data_date=day)]
    host.tick(f"{report_day}T00:00:00")
    first = board(f"{report_day}T00:01:00", page, valid + malformed) | scope
    host.skill("board", first)

    malformed = [malformed[0] | {"indicator": ["flashing_yellow"]},
                 malformed[1] | {"indicator": "yellow"}]
    host.tick(f"{report_day}T01:00:00")
    probe = host.skill("probe", first | {
        "observed_at": f"{report_day}T01:01:00+08:00", "rows": valid + malformed,
    })
    assert probe["scan_required"] is True and probe["reason"] == "board_head_changed"
    forged = group("Unknown", market=unknown, data_date=day)
    rows = [*valid, *malformed, missing, forged]
    if not complete:
        rows.extend(
            group(name, market="HK", data_date=day) for name in ("港股", " 港股 ")
        )
    result = host.skill("board", board(
        f"{report_day}T01:02:00", f"{day}T18:50+08:00", rows, complete=complete,
    ) | scope)
    assert result["publishable_classes"] == ["A股", "Composite"]
    assert result["candidates"] == (
        ["A股", "Composite", "Missing market", "Unknown"] if complete else []
    )
    decisions = {item["name"]: item for item in result["class_decisions"]}
    assert "港股" not in decisions and " 港股 " not in decisions
    for name in ("List indicator", "Yellow indicator"):
        assert decisions[name]["update"] == "unknown"
        assert decisions[name]["reason"] == "unverified_indicator"
        assert decisions[name]["drilldown"] is False


def test_cross_midnight_probe_detects_explicit_composite_market_correction(host):
    day, report_day = "2026-12-18", "2026-12-19"
    page = f"{day}T17:50+08:00"
    row = group("Composite", market="UNKNOWN", data_date=day, strength=55)

    def submit(action, clock, parent):
        return host.skill(action, board(f"{report_day}T{clock}", page, [parent]) | {
            "applicability": {"builtin": True},
        })

    host.tick(f"{report_day}T00:00:00")
    assert submit("board", "00:01:00", row)["publishable_classes"] == []
    host.tick(f"{report_day}T01:00:00")
    corrected = row | {"market": None}
    probe = submit("probe", "01:01:00", corrected)
    assert probe["scan_required"] is True and probe["reason"] == "board_head_changed"
    observed = submit("board", "01:02:00", corrected)
    assert observed["publishable_classes"] == ["Composite"]
    host.tick(f"{report_day}T02:00:00")
    settled = submit("probe", "02:01:00", corrected)
    assert settled["status"] == "unchanged" and settled["scan_required"] is False


def test_cross_midnight_invalid_indicator_does_not_claim_class_version(host):
    day, report_day = SUBPOOL_DAY, SUBPOOL_REPORT_DAY
    row = group("港股", market="HK", data_date=day, strength=17, temperature="凉",
                version="v2")
    host.tick(f"{day}T16:00")
    baseline = row | {"strength": 55, "temperature": "平", "version": "v1"}
    subpool_board(host, "board", baseline, "16:01", page="16:00")
    host.tick(f"{day}T20:00")
    invalid = subpool_board(host, "board", row | {"indicator": "yellow"}, "20:01")
    assert invalid["publishable_classes"] == invalid["candidates"] == []
    host.tick(f"{report_day}T00:00")
    fresh = board(f"{report_day}T00:01:00", f"{day}T18:00+08:00", [row])
    fresh["applicability"] = {"builtin": True}
    selected = host.skill("board", fresh)
    assert selected["publishable_classes"] == selected["candidates"] == ["港股"]
    quote = member("fixture-HK", market="HK", data_date=day, strength=15,
                   temperature="凉")
    assert host.skill("members", membership(
        "港股", f"{report_day}T00:02:00", [quote],
    ))["complete"] is True
    host.tick(f"{report_day}T01:00")
    fresh["observed_at"] = f"{report_day}T01:01:00+08:00"
    probe = host.skill("probe", fresh)
    assert probe["status"] == "unchanged" and probe["scan_required"] is False
    assert host.skill("board", fresh)["candidates"] == []


def test_cross_midnight_lagging_composite_and_confirmed_ineligible_consistency(
    tmp_path,
):
    trading_day = "2026-12-18"
    prior_day = "2026-12-17"
    report_day = "2026-12-19"
    calendar = {"applicability": {"builtin": True}}
    evening_page = f"{trading_day}T17:50+08:00"
    name = "老登资产代表"
    lagging = group(
        name, market=None, data_date=prior_day, strength=85, temperature="热",
    )

    def read_composite(path, observed, page):
        with pytest.MonkeyPatch.context() as patch:
            scheduled = make_scheduled_host(path, patch)
            scheduled.tick(f"{trading_day}T16:00:00")
            scheduled.tick(observed[:13] + ":00:00")
            return scheduled.skill("board", board(observed, page, [lagging]) | calendar)

    midnight = f"{report_day}T00:01:00"
    current = read_composite(tmp_path / "fixture/lagging", midnight, evening_page)
    assert current["publishable_classes"] == []
    assert current["candidates"] == [name]
    [selected] = current["class_decisions"]
    assert selected["update"] == "updated"
    assert selected["reason"] == "selected_lagging_composite"
    evening = read_composite(
        tmp_path / "fixture/evening", f"{trading_day}T22:01:00", evening_page,
    )
    assert current["class_decisions"] == evening["class_decisions"]

    old_page = read_composite(
        tmp_path / "fixture/pre-calendar", midnight, f"{prior_day}T17:50+08:00",
    )
    assert old_page["publishable_classes"] == []
    assert old_page["candidates"] == [name]
    [stale] = old_page["class_decisions"]
    assert stale["update"] == "stale"
    assert stale["drilldown"] is True

    with pytest.MonkeyPatch.context() as patch:
        scheduled = make_scheduled_host(tmp_path / "fixture/ineligible", patch)
        hk = group(
            "港股", market="HK", data_date=trading_day, strength=18,
            temperature="凉", version="v1",
        )
        scheduled.tick(f"{trading_day}T16:00:00")
        baseline = scheduled.skill("board", board(
            f"{trading_day}T16:01:00", f"{trading_day}T16:00+08:00",
            [hk | {"version": "v0"}],
        ) | calendar)
        assert baseline["candidates"] == ["港股"]
        scheduled.tick(f"{trading_day}T22:00:00")
        pending = scheduled.skill("board", board(
            f"{trading_day}T22:01:00", evening_page, [hk],
        ) | calendar)
        assert pending["candidates"] == ["港股"]
        scheduled.tick(f"{report_day}T00:00:00")
        revised = hk | {"strength": 55, "temperature": "平", "indicator": None}
        result = scheduled.skill("board", board(
            midnight, evening_page, [revised], indicator=None,
        ) | calendar)
        assert result["publishable_classes"] == ["港股"]
        assert result["candidates"] == []
        scheduled.tick(f"{report_day}T01:00:00")
        settled = scheduled.skill("probe", board(
            f"{report_day}T01:01:00", evening_page, [revised], indicator=None,
        ) | calendar)
        assert settled["status"] == "unchanged"
        assert settled["scan_required"] is False


def test_hourly_visual_probe_settles_after_midnight_scan_on_unchanged_page(host):
    page = "2026-12-01T20:30+08:00"
    rows = [group("A", strength=55, market="us_equity")]
    original = us_equity_applicability("2026-12-01")
    host.tick("2026-12-01T22:00:00")
    evening = board("2026-12-01T22:01:00", page, rows) | {"applicability": original}
    assert host.skill("board", evening)["publishable_classes"] == ["A"]

    host.tick("2026-12-02T00:00:00")
    midnight = board("2026-12-02T00:01:00", page, rows) | {"applicability": original}
    result = host.skill("probe", midnight)
    assert result["scan_required"] is True
    assert result["reason"] == "observation_date_changed"
    rescanned = host.skill(
        "board", midnight | {"observed_at": "2026-12-02T00:02:00+08:00"},
    )
    assert rescanned["status"] == "baseline"
    assert rescanned["page_timestamp"] == "2026-12-01T20:30:00+08:00"

    for hour in (1, 2):
        host.tick(f"2026-12-02T{hour:02}:00:00")
        same = midnight | {"observed_at": f"2026-12-02T{hour:02}:01:00+08:00"}
        settled = host.skill("probe", same)
        assert settled["status"] == "unchanged"
        assert settled["scan_required"] is False

    host.tick("2026-12-02T03:00:00")
    corrected = midnight | {
        "observed_at": "2026-12-02T03:01:00+08:00",
        "applicability": us_equity_applicability("2026-11-30"),
    }
    result = host.skill("probe", corrected)
    assert result["scan_required"] is True
    assert result["reason"] == "publishable_classes_changed"
    verified = host.skill(
        "board", corrected | {"observed_at": "2026-12-02T03:02:00+08:00"},
    )
    assert verified["publishable_classes"] == []

    host.tick("2026-12-02T04:00:00")
    settled = host.skill(
        "probe", corrected | {"observed_at": "2026-12-02T04:01:00+08:00"},
    )
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


def test_hourly_visual_older_complete_board_retains_newer_partial_publishability(host):
    older_page = "2026-12-01T15:30+08:00"
    newer_page = "2026-12-01T16:30+08:00"
    rows = [group("A", strength=55, market="us_equity")]
    original = us_equity_applicability("2026-12-01")
    host.tick("2026-12-01T16:00:00")
    older = board("2026-12-01T16:01:00", older_page, rows) | {
        "applicability": original,
    }
    assert host.skill("board", older)["status"] == "baseline"

    host.tick("2026-12-01T17:00:00")
    partial = board("2026-12-01T17:01:00", newer_page, rows, complete=False) | {
        "applicability": original,
    }
    newer = host.skill("board", partial)
    assert newer["status"] == "partial"
    assert newer["publishable_classes"] == ["A"]

    host.tick("2026-12-01T18:00:00")
    older_again = host.skill(
        "board", older | {"observed_at": "2026-12-01T18:01:00+08:00"},
    )
    assert older_again["status"] == "baseline"
    assert older_again["page_timestamp"] == "2026-12-01T15:30:00+08:00"

    host.tick("2026-12-01T19:00:00")
    full = board("2026-12-01T19:01:00", newer_page, rows)
    del full["applicability"]
    rescanned = host.skill("board", full)
    assert rescanned["status"] == "current"
    assert rescanned["publishable_classes"] == []

    host.tick("2026-12-01T20:00:00")
    corrected_head = full | {
        "observed_at": "2026-12-01T20:01:00+08:00",
        "applicability": us_equity_applicability("2026-11-30"),
    }
    result = host.skill("probe", corrected_head)
    assert result["scan_required"] is True
    assert result["reason"] == "publishable_classes_changed"


@pytest.mark.parametrize("updating_action", ["board", "probe"])
def test_hourly_visual_partial_updating_header_invalidates_probe(host, updating_action):
    page = "2026-12-01T15:30+08:00"
    rows = [group("A", strength=55), group("B", strength=55)]
    host.tick("2026-12-01T16:00:00")
    first = host.skill("board", board("2026-12-01T16:01:00", page, rows))
    assert first["status"] == "baseline"

    host.tick("2026-12-01T17:00:00")
    head = board("2026-12-01T17:01:00", page, rows[:1], complete=False)
    assert host.skill("board", head)["status"] == "partial"
    host.tick("2026-12-01T18:00:00")
    settled = host.skill("probe", head | {"observed_at": "2026-12-01T18:01:00+08:00"})
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False

    host.tick("2026-12-01T19:00:00")
    flashing = host.skill(updating_action, head | {
        "observed_at": "2026-12-01T19:01:00+08:00", "page_indicator": "flashing_yellow",
    })
    if updating_action == "board":
        assert flashing["status"] == "partial"
        assert flashing["page_update"] == "updating"
    else:
        assert flashing["scan_required"] is True
        assert flashing["reason"] == "page_not_settled"

    host.tick("2026-12-01T20:00:00")
    green = host.skill("probe", head | {"observed_at": "2026-12-01T20:01:00+08:00"})
    assert green["scan_required"] is True
    assert green["reason"] == "baseline_not_settled"
    rescanned = host.skill("board", board("2026-12-01T20:02:00", page, rows))
    assert rescanned["status"] == "baseline"
    assert rescanned["page_update"] == "updated"

    host.tick("2026-12-01T21:00:00")
    settled = host.skill("probe", head | {"observed_at": "2026-12-01T21:01:00+08:00"})
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


def test_hourly_visual_flashing_newer_page_probe_requires_settled_scan(host):
    settled_page = "2026-12-01T17:30+08:00"
    rows = [group("A", strength=55), group("B", strength=55)]
    host.tick("2026-12-01T18:00:00")
    baseline = board("2026-12-01T18:01:00", settled_page, rows)
    assert host.skill("board", baseline)["page_update"] == "updated"

    host.tick("2026-12-01T19:00:00")
    newer = board(
        "2026-12-01T19:01:00", "2026-12-01T18:30+08:00", rows[:1],
        complete=False, indicator="flashing_yellow",
    )
    flash = host.skill("probe", newer)
    assert flash["scan_required"] is True
    assert flash["reason"] == "page_timestamp_changed"

    host.tick("2026-12-01T20:00:00")
    green = board("2026-12-01T20:01:00", settled_page, rows[:1], complete=False)
    retry = host.skill("probe", green)
    assert retry["scan_required"] is True
    assert retry["reason"] == "baseline_not_settled"
    rescanned = host.skill("board", board("2026-12-01T20:02:00", settled_page, rows))
    assert rescanned["page_update"] == "updated"

    host.tick("2026-12-01T21:00:00")
    settled = host.skill("probe", green | {"observed_at": "2026-12-01T21:01:00+08:00"})
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


@pytest.mark.parametrize("flash_source", ["probe", "partial_board"])
def test_hourly_visual_older_green_board_cannot_clear_newer_flash(host, flash_source):
    page = "2026-12-01T17:30+08:00"
    rows = [group("A", strength=55), group("B", strength=55)]
    host.tick("2026-12-01T18:00:00")
    assert host.skill("board", board("2026-12-01T18:01:00", page, rows))[
        "page_update"
    ] == "updated"

    host.tick("2026-12-01T19:00:00")
    flash = board(
        "2026-12-01T19:10:00", page, rows[:1],
        complete=False, indicator="flashing_yellow",
    )
    if flash_source == "probe":
        result = host.skill("probe", flash)
        assert result["scan_required"] is True
        assert result["reason"] == "page_not_settled"
    else:
        result = host.skill("board", flash)
        assert result["status"] == "partial"
        assert result["page_update"] == "updating"
    delayed = host.skill("board", board("2026-12-01T19:05:00", page, rows))
    assert delayed["status"] == "baseline"
    assert delayed["page_update"] == "updated"

    host.tick("2026-12-01T20:00:00")
    green = board("2026-12-01T20:01:00", page, rows[:1], complete=False)
    result = host.skill("probe", green)
    assert result["scan_required"] is True
    assert result["reason"] == "baseline_not_settled"
    verified = host.skill("board", board("2026-12-01T20:02:00", page, rows))
    assert verified["page_update"] == "updated"

    host.tick("2026-12-01T21:00:00")
    settled = host.skill("probe", green | {"observed_at": "2026-12-01T21:01:00+08:00"})
    assert settled["status"] == "unchanged"
    assert settled["scan_required"] is False


@pytest.mark.parametrize("equivalent_slot", [
    "2026-12-01T18:00:00+08:00", "2026-12-01T10:00:00+00:00",
])
def test_hourly_visual_probe_matches_equivalent_slot_timestamp_spellings(
    host, equivalent_slot,
):
    page = "2026-12-01T17:30+08:00"
    rows = [group("A", strength=55), group("B", strength=55)]
    host.tick("2026-12-01T18:00:00")
    original = board("2026-12-01T18:01:00", page, rows)
    assert host.skill("board", original, slot="2026-12-01T18:00+08:00")[
        "status"
    ] == "baseline"

    head = board("2026-12-01T18:02:00", page, rows[:1], complete=False)
    result = host.skill("probe", head, slot=equivalent_slot)
    assert result == {
        "status": "board_already_observed", "scan_required": False,
        "candidates": [], "publishable_classes": [],
    }
    duplicate = host.skill("board", board("2026-12-01T18:03:00", page, rows))
    assert duplicate["status"] == "board_already_observed"


@pytest.mark.parametrize("facts", ["changed", "identical", "high_precision_crossing"])
def test_hourly_visual_probe_requires_scan_when_changed_row_gains_calendar(host, facts):
    page = "2026-12-01T17:30+08:00"
    original = group("A", strength=79, data_date="2026-11-30", market="us_equity")
    old_calendar = us_equity_applicability("2026-11-30")
    if facts == "high_precision_crossing":
        original |= {
            "strength": "79.999999999999999999999999999",
            "row_date": "2026-12-01",
        }
        old_calendar = us_equity_applicability("2026-12-01")
    host.tick("2026-12-01T18:00:00")
    first = board("2026-12-01T18:01:00", page, [original]) | {
        "applicability": old_calendar,
    }
    assert host.skill("board", first)["publishable_classes"] == ["A"]

    if facts == "changed":
        current = original | {"strength": 82, "row_date": "2026-12-01"}
        calendar = us_equity_applicability("2026-12-01")
    elif facts == "high_precision_crossing":
        current = original | {"strength": 80}
        calendar = old_calendar
    else:
        current = original | {"strength": "79.00", "source": "fixture/unchanged-board"}
        calendar = old_calendar
    host.tick("2026-12-01T19:00:00")
    unproven = board("2026-12-01T19:01:00", page, [current])
    del unproven["applicability"]
    second = host.skill("board", unproven)
    assert second["publishable_classes"] == []
    assert second["candidates"] == ([] if facts == "identical" else ["A"])

    host.tick("2026-12-01T20:00:00")
    fresh = current | {"source": "fixture/probe-screen"}
    head = board("2026-12-01T20:01:00", page, [fresh]) | {
        "applicability": calendar,
    }
    result = host.skill("probe", head)
    if facts == "identical":
        assert result["status"] == "unchanged"
        assert result["scan_required"] is False
        return

    assert result == {
        "status": "scan_required", "scan_required": True,
        "reason": "pending_candidates",
        "candidates": [], "publishable_classes": [],
    }
    reread = board("2026-12-01T20:02:00", page, [current]) | {
        "applicability": calendar,
    }
    assert host.skill("board", reread)["publishable_classes"] == ["A"]

    host.tick("2026-12-01T21:00:00")
    next_head = head | {
        "observed_at": "2026-12-01T21:01:00+08:00",
        "rows": [current | {"source": "fixture/next-probe-screen"}],
    }
    settled = host.skill("probe", next_head)
    assert settled["scan_required"] and settled["reason"] == "pending_candidates"


@pytest.mark.parametrize("change", [
    "no_baseline", "timestamp_advanced", "flashing_page",
    "flashing_row_same_timestamp", "row_strength_changed_same_timestamp",
    "row_order_shifted", "header_count_changed", "crossed_midnight",
    "pending_candidate", "pending_member_rescan", "partial_baseline_only",
    "login_security", "older_version", "stale_slot",
    "offscreen_strength_gap", "offscreen_flashing", "boolean_removed_count",
    "older_closes_slot",
])
def test_hourly_visual_probe_requires_full_scan_on_any_change_or_gap(host, change):
    page = "2026-12-01T20:30+08:00"
    rows = [group("A", version="a1"), group("B", version="b1")]
    if change == "older_closes_slot":
        host.tick("2026-12-01T16:00:00")
        host.skill("board", board(
            "2026-12-01T16:01:00", "2026-12-01T15:30+08:00",
            [group("A", version="a0"), rows[1]],
        ))
        assert host.skill("members", membership(
            "B", "2026-12-01T16:02:00", [member("B-current")],
        ))["raw_complete"] is True
        host.tick("2026-12-01T21:00:00")
        assert host.skill("board", board("2026-12-01T21:01:00", page, rows))[
            "candidates"
        ] == ["A"]
        host.tick("2026-12-01T22:00:00")
        older = host.skill("probe", board(
            "2026-12-01T22:01:00", "2026-12-01T19:30+08:00", rows[:1],
            complete=False,
        ))
        assert older["status"] == "older_version"
        assert older["scan_required"] is False
        state = host.root / "reports/_evidence/.hourly-visual.json"
        pool = visual_pool(host, None, "2026-12-02")
        before = state.read_bytes(), snapshot_pool(pool)
        host.skill(
            "members", membership("A", "2026-12-01T21:02:00", [member("A-current")]),
            slot="2026-12-01T21:00+08:00",
            expected_error="capture does not match the reserved hourly wake",
        )
        assert (state.read_bytes(), snapshot_pool(pool)) == before
        head = board("2026-12-01T22:02:00", page, rows[:1], complete=False)
        del head["applicability"]
        retry = host.skill("probe", head)
        assert retry["scan_required"] is True
        assert retry["reason"] == "pending_candidates"
        return
    if change in {"offscreen_strength_gap", "offscreen_flashing"}:
        rows[1] = rows[1] | (
            {"strength": None} if change == "offscreen_strength_gap"
            else {"indicator": "flashing_yellow"}
        )
        host.tick("2026-12-01T22:00:00")
        host.skill("board", board("2026-12-01T22:01:00", page, rows))
        if change == "offscreen_strength_gap":
            export = host.run_offline(
                visual_export_command(host, "2026-12-01T22:05+08:00"),
                capture_output=True, text=True, timeout=10,
            )
            assert export.returncode == 0, export.stderr
            assert json.loads(export.stdout)["board_acquisition"]["coverage"] == (
                "partial"
            )
    elif change in {"no_baseline", "partial_baseline_only"}:
        host.tick("2026-12-01T22:00:00")
        if change == "partial_baseline_only":
            partial = board("2026-12-01T22:01:00", page, rows[:1], complete=False)
            assert host.skill("board", partial)["status"] == "partial"
    elif change in {"pending_candidate", "pending_member_rescan"}:
        host.tick("2026-12-01T16:00:00")
        host.skill("board", board(
            "2026-12-01T16:01:00", "2026-12-01T15:30+08:00",
            [group("A", version="a1"), group("B", version="b0")],
        ))
        assert host.skill("members", membership(
            "A", "2026-12-01T16:02:00", [member("A-current")],
        ))["raw_complete"] is True
        if change == "pending_member_rescan":
            host.tick("2026-12-01T21:00:00")
            assert host.skill("board", board("2026-12-01T21:01:00", page, rows))[
                "candidates"
            ] == ["B"]
            assert host.skill("members", membership(
                "B", "2026-12-01T21:02:00", [member("B-current")], complete=False,
            ))["status"] == "partial"
        host.tick("2026-12-01T22:00:00")
        baseline = board("2026-12-01T22:01:00", page, rows)
        del baseline["applicability"]
        reading = host.skill("board", baseline)
        assert reading["publishable_classes"] == []
        assert reading["candidates"] == ["B"]
    else:
        evening_visual_scans(host)

    slot = "2026-12-02T00:00" if change == "crossed_midnight" else "2026-12-01T23:00"
    host.tick(slot + ":00")
    observed = slot[:-2] + "01:00"
    head = board(observed, page, rows[:1], complete=False)
    if change == "login_security":
        assert host.skill("probe", {
            "observed_at": head["observed_at"],
            "source": "fixture/login-prompt", "blocker": "login_security",
        }) == {
            "status": "login_security", "scan_required": False, "candidates": [],
            "publishable_classes": [],
            "notice": (
                "微信需要重新登录，趋势动物读榜已暂停。"
                "常规恢复未完成时，主机会在后续整点继续检查。"
            ),
        }
        assert host.skill("probe", head)["status"] == "login_security"
        assert host.skill("board", board(observed, page, rows))[
            "status"
        ] == "login_security"
        return
    if change == "stale_slot":
        state = host.root / "reports/_evidence/.hourly-visual.json"
        pool = visual_pool(host, None, "2026-12-02")
        before = state.read_bytes(), snapshot_pool(pool)
        head["observed_at"] = "2026-12-01T21:03:00+08:00"
        host.skill("probe", head, slot="2026-12-01T21:00+08:00",
                   expected_error="capture does not match the reserved hourly wake")
        assert (state.read_bytes(), snapshot_pool(pool)) == before
        return
    if change == "older_version":
        head["page_timestamp"] = "2026-12-01T19:30+08:00"
        result = host.skill("probe", head)
        assert result == {
            "status": change, "scan_required": False,
            "candidates": [], "publishable_classes": [],
        }
        return

    if change == "timestamp_advanced":
        page = head["page_timestamp"] = "2026-12-01T22:30+08:00"
    if change == "flashing_page":
        head["page_indicator"] = "flashing_yellow"
    if change == "flashing_row_same_timestamp":
        head["rows"] = [rows[0] | {"indicator": "flashing_yellow"}]
    if change == "row_strength_changed_same_timestamp":
        head["rows"] = [rows[0] | {"strength": "81"}]
    if change == "row_order_shifted":
        head["rows"] = rows[1:]
    if change == "header_count_changed":
        head["header_count"] = 3
    if change == "boolean_removed_count":
        head["removed_count"] = False
    if change == "pending_member_rescan":
        del head["applicability"]
    result = host.skill("probe", head)
    assert result["status"] == "scan_required"
    assert result["scan_required"] is True
    assert result["reason"]
    assert result["candidates"] == result["publishable_classes"] == []
    if change in {"pending_candidate", "pending_member_rescan"}:
        assert result["reason"] == "pending_candidates"
    if change == "offscreen_strength_gap":
        assert result["reason"] == "incomplete_baseline"
    if change == "offscreen_flashing":
        assert result["reason"] == "baseline_not_settled"
    if change == "boolean_removed_count":
        assert result["reason"] == "board_count_changed"
    submitted = host.skill("board", board(slot[:-2] + "02:00", page, rows))
    assert submitted["status"] in {"baseline", "current"}
    assert submitted["page_timestamp"] == datetime.fromisoformat(page).isoformat()


def test_visual_evidence_exports_verified_evening_scans_after_login_pause(host):
    evening_visual_scans(host)
    host.tick("2026-12-02T01:00:00")
    assert host.skill("board", {
        "observed_at": "2026-12-02T01:01:00+08:00",
        "blocker": "login_security", "source": "fixture/security-prompt",
    })["status"] == "login_security"
    path = visual_pool(host, visual_launch(host))
    assert path.is_dir()
    assert path.stat().st_mode & 0o777 == 0o700
    assert all(file.stat().st_mode & 0o777 == 0o600 for file in path.glob("*.json"))
    assert len(list(host.root.rglob("*hourly*.json"))) == 1
    output = path.with_name("export.json")
    result = host.run_offline([
        *visual_export_command(host, "2026-12-02T08:30+08:00"), "--output", str(output),
    ], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert json.loads(output.read_bytes()) == exported
    assert output.stat().st_mode & 0o777 == 0o600
    assert exported["board_api_calls"] == 0
    assert exported["board"]["complete"] is True
    assert exported["board"]["first_observed_at"] == "2026-12-01T21:01:00+08:00"
    assert exported["board"]["observed_at"] == "2026-12-01T22:01:00+08:00"
    assert [row["name"] for row in exported["board"]["rows"]] == ["A", "B"]
    assert set(exported["classes"]) == {"A", "B"}
    for name, at in [("A", "21:02"), ("B", "22:02")]:
        scan = exported["classes"][name]
        assert scan["complete"] is True
        assert scan["observed_at"] == scan["first_observed_at"] == (
            f"2026-12-01T{at}:00+08:00"
        )
        assert [row["instrument_id"] for row in scan["members"]] == [f"{name}-current"]
    assert [(row["instrument_id"], row["status"])
            for row in exported["classes"]["A"]["stale_members"]] == [
        ("A-holiday", "stale_date"),
    ]
    assert exported["historical_classes"] == {}

    host.closeout("2026-12-02", exported["board_acquisition"])
    receipt = json.loads(path.with_name("daily-completion.json").read_bytes())
    assert receipt["collection"] == "complete"
    assert receipt["acquisition"]["board_api_calls"] == 0


def test_visual_evidence_overlays_partial_rows_and_tracks_roster_versions(host):
    evening_visual_scans(host)
    host.tick("2026-12-01T23:00:00")
    page = "2026-12-01T22:30+08:00"
    updated_a = group("A", strength=89, version="a2")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", page, [updated_a], complete=False,
    ))["status"] == "partial"

    def export(cutoff):
        result = host.run_offline(
            visual_export_command(host, cutoff), capture_output=True, text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    partial_overlay = export("2026-12-01T23:30+08:00")
    a_row, b_row = partial_overlay["board"]["rows"]
    assert (a_row["name"], a_row["strength"], a_row["observed_at"]) == (
        "A", 89, "2026-12-01T23:01:00+08:00",
    )
    assert b_row["name"] == "B"
    assert b_row["observed_at"] == "2026-12-01T22:01:00+08:00"
    pending = partial_overlay["classes"]["A"]
    assert pending["status"] == "pending_rescan"
    assert pending["parent_version"] == ["class", "a2"]
    assert pending["scanned_version"] == ["class", "a1"]
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert pending["observed_at"] == "2026-12-01T21:02:00+08:00"
    assert partial_overlay["classes"]["B"]["status"] == "complete"

    host.tick("2026-12-02T00:00:00")
    host.skill("board", board("2026-12-02T00:01:00", page, [updated_a]))
    projected = export("2026-12-02T08:30+08:00")
    assert set(projected["classes"]) == {"A"}
    historical_b = projected["historical_classes"]["B"]
    assert historical_b["status"] == "historical"
    assert historical_b["observed_at"] == "2026-12-01T22:02:00+08:00"


def export_review_visual_evidence(host):
    result = host.run_offline(
        visual_export_command(host, "2026-12-02T08:30+08:00"),
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_visual_export_merges_same_version_partial_member_scans(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("A", version="a0")],
    ))
    page = "2026-12-01T20:30+08:00"
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", version="a1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("ONE"), member("FLIP")], complete=False,
    ))["status"] == "partial"
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="a1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [
            member("TWO"),
            member("FLIP", data_date="2026-11-30", source="fixture/FLIP-2"),
        ], complete=False,
    ))["status"] == "partial"

    scan = export_review_visual_evidence(host)["classes"]["A"]
    assert scan["status"] == "partial"
    assert scan["complete"] is False
    assert scan["pending_rescan"] is True
    assert scan["first_observed_at"] == "2026-12-01T21:02:00+08:00"
    assert scan["observed_at"] == "2026-12-01T22:02:00+08:00"
    def facts(rows):
        return [
            (
                row["instrument_id"],
                fixture_frame_content(host, "2026-12-02", row["source"]),
                row["observed_at"],
            )
            for row in rows
        ]

    assert facts(scan["members"]) == [
        ("ONE", "fixture/ONE", "2026-12-01T21:02:00+08:00"),
        ("TWO", "fixture/TWO", "2026-12-01T22:02:00+08:00"),
    ]
    assert facts(scan["stale_members"]) == [
        ("FLIP", "fixture/FLIP-2", "2026-12-01T22:02:00+08:00"),
    ]


def test_visual_acquisition_cannot_close_unreadable_reconciled_board(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00",
        [group("A", strength=80), group("B", strength=None)],
    ) | {"tail_reconciled": True, "reconciliation_evidence": "fixture/closed"})
    acquisition = export_review_visual_evidence(host)["board_acquisition"]
    assert acquisition["coverage"] == "partial"
    host.closeout("2026-12-02", acquisition)
    receipt = visual_pool(host, visual_launch(host)).parent / "daily-completion.json"
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "partial"
    assert acquisition["tail_seen"] is False and acquisition["tail_evidence"] is None
    assert "tail_reconciled" not in acquisition
    assert "reconciliation_evidence" not in acquisition
    assert saved["acquisition"]["rows"] == [
        {"name": "A", "strength": 80, "row_date": "2026-12-01"},
    ]


def test_visual_partial_unreadable_new_parent_version_requires_rescan(host):
    evening_visual_scans(host)
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00",
        [group("A", strength=None, version="a2")], complete=False,
    ))["status"] == "partial"
    exported = export_review_visual_evidence(host)
    scan = exported["classes"]["A"]
    assert scan["status"] == "pending_rescan"
    assert scan["complete"] is False
    assert scan["pending_rescan"] is True
    assert scan["parent_version"] == ["class", "a2"]
    assert scan["scanned_version"] == ["class", "a1"]
    row = next(row for row in exported["board"]["rows"] if row["name"] == "A")
    assert row["strength"] is None


def test_visual_partial_board_restores_returned_class_with_unreadable_strength(host):
    evening_visual_scans(host)
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A", version="a1")],
    ))["status"] == "current"
    host.tick("2026-12-02T00:00:00")
    assert host.skill("board", board(
        "2026-12-02T00:01:00", "2026-12-01T23:30+08:00",
        [group("B", strength=None, version="b2")], complete=False,
    ))["status"] == "partial"

    exported = export_review_visual_evidence(host)
    rows = {row["name"]: row for row in exported["board"]["rows"]}
    assert rows["B"]["strength"] is None
    assert fixture_frame_content(host, "2026-12-02", rows["B"]["source"]) == "fixture/B"
    assert rows["B"]["row_date"] == "2026-12-01"
    scan = exported["classes"]["B"]
    assert scan["status"] == "pending_rescan"
    assert scan["complete"] is False
    assert scan["pending_rescan"] is True
    assert scan["parent_version"] == ["class", "b2"]
    assert scan["scanned_version"] == ["class", "b1"]
    assert "B" not in exported["historical_classes"]


def test_visual_partial_newer_page_survives_rereading_older_complete_page(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    older = board(
        "2026-12-01T21:01:00", "2026-12-01T20:30:00+08:00",
        [group("A", strength=82, version="a1")],
    )
    assert host.skill("board", older)["status"] == "baseline"
    host.tick("2026-12-01T22:00:00")
    newer_page = "2026-12-01T21:30:00+08:00"
    assert host.skill("board", board(
        "2026-12-01T22:01:00", newer_page,
        [group("A", strength=94, version="a2")], complete=False,
    ))["status"] == "partial"
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", older | {
        "observed_at": "2026-12-01T23:01:00+08:00",
    })["status"] == "baseline"
    projected = export_review_visual_evidence(host)["board"]
    assert projected["page_timestamp"] == newer_page
    assert projected["observed_at"] == "2026-12-01T22:01:00+08:00"
    assert projected["first_observed_at"] == "2026-12-01T22:01:00+08:00"
    [row] = projected["rows"]
    assert row["version_key"] == ["class", "a2"]
    assert row["strength"] == 94
    assert row["first_observed_at"] == "2026-12-01T22:01:00+08:00"


def test_visual_merged_acquisition_uses_time_of_latest_included_fact(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    older_page = "2026-12-01T20:30:00+08:00"
    host.skill("board", board(
        "2026-12-01T21:01:00", older_page,
        [group("A", strength=82), group("B", strength=None)],
    ))
    host.tick("2026-12-01T22:00:00")
    newer_page = "2026-12-01T21:30:00+08:00"
    host.skill("board", board(
        "2026-12-01T22:01:00", newer_page, [group("A", strength=94)], complete=False,
    ))
    host.tick("2026-12-01T23:00:00")
    host.skill("board", board(
        "2026-12-01T23:01:00", older_page,
        [group("A", strength=82), group("B", strength=50)],
    ))
    exported = export_review_visual_evidence(host)
    acquisition = exported["board_acquisition"]

    path = SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"
    spec = importlib.util.spec_from_file_location("visual_cutoff_collection", path)
    collection = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collection)
    args = (acquisition, "2026-12-02", visual_launch(host), "2026-12-01T16:00+08:00")
    assert collection.fresh_board(*args, cutoff="2026-12-01T22:30:00+08:00") == {
        "status": "workflow_failed", "reason": "observation_outside_launch",
    }
    accepted = collection.fresh_board(*args, cutoff="2026-12-02T08:30:00+08:00")
    assert accepted["status"] == "partial"
    assert accepted["rows"] == [
        {"name": "A", "strength": 94, "row_date": "2026-12-01"},
        {"name": "B", "strength": 50, "row_date": "2026-12-01"},
    ]
    projected = exported["board"]
    assert projected["page_timestamp"] == acquisition["page_timestamp"] == newer_page
    assert projected["first_observed_at"] == "2026-12-01T22:01:00+08:00"
    assert projected["observed_at"] == acquisition["observed_at"] == (
        "2026-12-01T23:01:00+08:00"
    )


@pytest.mark.parametrize(("strength", "count", "complete"), [
    (60, 2, True),
    ("60.00", 2, True),
    (75, 2, False),
    (60, 3, False),
])
def test_visual_same_page_partial_reread_preserves_complete_if_unchanged(
    host, strength, count, complete,
):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30:00+08:00"
    host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", strength=60), group("B", strength=50)],
    ))
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", page, [group("A", strength=strength)], complete=False,
    ) | {"header_count": count})["status"] == "partial"

    exported = export_review_visual_evidence(host)
    acquisition = exported["board_acquisition"]
    expected = "complete" if complete else "partial"
    observed_at = f"2026-12-01T{21 if complete else 23}:01:00+08:00"
    assert exported["board"]["complete"] is complete
    assert exported["board"]["status"] == acquisition["coverage"] == expected
    assert exported["board"]["observed_at"] == acquisition["observed_at"] == observed_at
    expected_strength = 60 if complete else strength
    expected_rows = [
        {"name": "A", "strength": expected_strength, "row_date": "2026-12-01"},
        {"name": "B", "strength": 50, "row_date": "2026-12-01"},
    ]
    host.closeout("2026-12-02", acquisition)
    receipt = visual_pool(host, visual_launch(host)).parent / "daily-completion.json"
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == expected
    assert saved["acquisition"]["rows"] == expected_rows


def test_visual_same_page_correction_can_restore_original_strength(host):
    host.tick("2026-12-01T16:00:00")
    page = "2026-12-01T20:30:00+08:00"
    for hour, strength, complete in [(21, 60, True), (22, 85, False), (23, 60, False)]:
        host.tick(f"2026-12-01T{hour}:00:00")
        host.skill("board", board(
            f"2026-12-01T{hour}:01:00", page,
            [group("A", strength=strength, version="a1")], complete=complete,
        ) | {"header_count": 1})

    exported = export_review_visual_evidence(host)
    acquisition = exported["board_acquisition"]
    expected_at = "2026-12-01T23:01:00+08:00"
    [row] = exported["board"]["rows"]
    assert row["strength"] == 60
    assert row["observed_at"] == expected_at
    assert exported["board"]["observed_at"] == acquisition["observed_at"] == expected_at
    assert acquisition["coverage"] == "partial"
    host.closeout("2026-12-02", acquisition)
    receipt = visual_pool(host, visual_launch(host)).parent / "daily-completion.json"
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "partial"
    assert saved["acquisition"]["observed_at"] == expected_at
    assert saved["acquisition"]["rows"] == [
        {"name": "A", "strength": 60, "row_date": "2026-12-01"},
    ]


def test_visual_same_page_removed_count_invalidates_complete_baseline(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30:00+08:00"
    host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A"), group("B")],
    ))
    host.tick("2026-12-01T23:00:00")
    reread = board(
        "2026-12-01T23:01:00", page, [group("A")], complete=False,
    ) | {
        "header_count": 2, "removed_count": 1, "removed_evidence": "fixture/removed",
    }
    assert host.skill("board", reread)["status"] == "partial"

    exported = export_review_visual_evidence(host)
    acquisition = exported["board_acquisition"]
    assert exported["board"]["complete"] is False
    assert acquisition["coverage"] == "partial"
    host.closeout("2026-12-02", acquisition)
    receipt = visual_pool(host, visual_launch(host)).parent / "daily-completion.json"
    assert json.loads(receipt.read_bytes())["collection"] == "partial"


def test_visual_same_page_reread_retains_new_market_binding(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30:00+08:00"
    host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", market=None)],
    ))
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", page, [group("A", market="BOARD")], complete=False,
    ) | {"header_count": 1})["status"] == "partial"

    projected = export_review_visual_evidence(host)["board"]
    [row] = projected["rows"]
    assert row["market"] == "BOARD"
    assert projected["observed_at"] == row["observed_at"] == "2026-12-01T23:01:00+08:00"


def visual_partial_overlay(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A", strength=60), group("B", strength=50)],
    ))
    host.tick("2026-12-01T23:00:00")
    host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00",
        [group("A", strength=89)], complete=False,
    ) | {"header_count": 5})
    return export_review_visual_evidence(host)


def test_visual_newer_partial_board_reports_partial_coverage(host):
    projected = visual_partial_overlay(host)["board"]
    assert projected["header_count"] == 5
    assert projected["complete"] is False
    assert projected["status"] == "partial"


def test_visual_partial_acquisition_retains_board_overlay_for_closeout(host):
    acquisition = visual_partial_overlay(host)["board_acquisition"]
    expected_rows = [
        {"name": "A", "strength": 89, "row_date": "2026-12-01"},
        {"name": "B", "strength": 50, "row_date": "2026-12-01"},
    ]
    assert acquisition["rows"] == expected_rows
    assert acquisition["coverage"] == "partial"
    assert acquisition["observed_at"] == "2026-12-01T23:01:00+08:00"
    assert acquisition["page_timestamp"] == "2026-12-01T22:30:00+08:00"
    assert acquisition["tail_seen"] is False and acquisition["tail_evidence"] is None
    assert not {
        "tail_reconciled", "reconciliation_evidence", "removed_count",
        "removed_evidence",
    } & acquisition.keys()
    host.closeout("2026-12-02", acquisition)
    receipt = visual_pool(host, visual_launch(host)).parent / "daily-completion.json"
    saved = json.loads(receipt.read_bytes())
    assert saved["collection"] == "partial"
    assert saved["acquisition"]["rows"] == expected_rows


@pytest.mark.parametrize("surface", ["archive", "export"])
def test_visual_evidence_rejects_future_dated_board_rows(host, surface):
    host.tick("2026-12-01T16:00:00")
    state = host.root / "reports/_evidence/.hourly-visual.json"
    pool = visual_pool(host, visual_launch(host))
    proof = board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("A")],
    )
    if surface == "archive":
        proof["rows"][0]["row_date"] = "2026-12-03"
        host.skill("board", proof, expected_error="invalid visual board row date")
        assert not pool.exists()
        assert not state.exists()
    else:
        host.skill("board", proof)
        evidence = read_pool_fixture(pool)
        tamper_committed_pool_record(
            pool, lambda entry: entry["kind"] == "board_observations",
            lambda record: record["rows"][0].update(row_date="2026-12-03"),
        )
        command = visual_export_command(host, "2026-12-02T08:30+08:00")
        before = snapshot_pool(pool)
        tampered = host.run_offline(command, capture_output=True, text=True, timeout=10)
        assert tampered.returncode == 2 and tampered.stdout == ""
        assert "committed capture needs verification" in tampered.stderr
        assert snapshot_pool(pool) == before

        evidence["board_observations"][0]["rows"][0]["row_date"] = "2026-12-03"
        replay = isolated_legacy_pool(host, evidence)
        result = host.run_offline(
            visual_export_command(host, "2026-12-02T08:30+08:00", pool_input=replay),
            capture_output=True, text=True, timeout=10,
        )
        assert result.returncode == 2
        assert "invalid visual board row date" in result.stderr
        assert result.stdout == ""


def test_visual_evidence_cutoff_excludes_later_board_and_member_facts(host):
    evening_visual_scans(host)
    command = visual_export_command(host, "2026-12-02T08:30+08:00")
    before = host.run_offline(command, capture_output=True, text=True, timeout=10)
    assert before.returncode == 0, before.stderr
    page = "2026-12-02T08:45+08:00"
    rows = [group("A", strength=98, version="a2"), group("C", version="c1")]
    host.tick("2026-12-02T09:00:00")
    host.skill("board", board("2026-12-02T09:01:00", page, rows))
    host.skill("members", membership("A", "2026-12-02T09:02:00", [member("LATE-A")]))
    host.tick("2026-12-02T10:00:00")
    host.skill("board", board("2026-12-02T10:01:00", page, rows))
    host.skill("members", membership("C", "2026-12-02T10:02:00", [member("LATE-C")]))
    after = host.run_offline(command, capture_output=True, text=True, timeout=10)
    assert after.returncode == 0, after.stderr
    assert json.loads(before.stdout) == json.loads(after.stdout)

    exact = host.run_offline(
        visual_export_command(host, "2026-12-02T09:01:00+08:00"),
        capture_output=True, text=True, timeout=10,
    )
    assert exact.returncode == 0, exact.stderr
    exported = json.loads(exact.stdout)
    assert exported["board"]["observed_at"] == "2026-12-02T09:01:00+08:00"
    assert exported["board"]["rows"][0]["strength"] == 98
    assert exported["classes"]["A"]["status"] == "pending_rescan"
    assert "LATE-A" not in exact.stdout and "LATE-C" not in exact.stdout


@pytest.mark.parametrize(("flag", "bad_value"), [
    ("--day", "2026-12-03"),
    ("--launch", "a" * 32),
    ("--cutoff", "2026-12-01T15:59+08:00"),
    ("--cutoff", "2026-12-02T16:00+08:00"),
    ("--cutoff", "2026-12-02T08:30"),
    ("--launched-at", "2026-12-02T09:00+08:00"),
])
def test_visual_evidence_rejects_wrong_identity_or_cutoff(host, flag, bad_value):
    evening_visual_scans(host)
    command = visual_export_command(host, "2026-12-02T08:30+08:00")
    if flag == "--launch":
        launch = visual_launch(host)
        pool = visual_pool(host, launch)
        legacy = pool.with_name(f"visual-evidence-pool-{launch}.json")
        host.write_private(legacy, read_pool_fixture(pool) | {"launch": launch})
        command[-1] = str(legacy)
    command[command.index(flag) + 1] = bad_value
    result = host.run_offline(command, capture_output=True, text=True, timeout=10)
    assert result.returncode != 0
    assert result.stdout == ""


def test_visual_evidence_rejects_symlink_and_same_output(host):
    evening_visual_scans(host)
    pool = visual_pool(host, visual_launch(host))
    before = snapshot_pool(pool)
    link = pool.with_name("linked-pool.json")
    link.symlink_to(pool)
    link_parent = pool.parent.with_name("linked-day")
    link_parent.symlink_to(pool.parent, target_is_directory=True)
    command = visual_export_command(host, "2026-12-02T08:30+08:00")
    for operation in (
        [*command, "--output", str(pool)],
        [*command, "--output", str(link)],
        [*command, "--output", str(link_parent / "export.json")],
        [*command[:-1], str(link)],
        [*command[:-1], str(link_parent / pool.name)],
    ):
        result = host.run_offline(operation, capture_output=True, text=True, timeout=10)
        assert result.returncode != 0
        assert result.stdout == ""
        assert snapshot_pool(pool) == before


def test_visual_evidence_rejects_corrupted_or_forged_observations(host):
    evening_visual_scans(host)
    pool = visual_pool(host, visual_launch(host))
    original = read_pool_fixture(pool)
    board_record = original["board_observations"][-1]
    member_record = original["member_observations"][-1]
    replay = isolated_legacy_pool(host, original)
    invalid = replay / "corrupt.json"
    command = visual_export_command(host, "2026-12-02T08:30+08:00", pool_input=replay)
    for corruption in (
        b"{", json.dumps({
            "schema_version": True, "report_date": "2026-12-02",
            "kind": "board_observations", "record": board_record,
        }).encode(),
    ):
        invalid.write_bytes(corruption)
        invalid.chmod(0o600)
        before = snapshot_pool(replay)
        result = host.run_offline(command, capture_output=True, text=True, timeout=10)
        assert result.returncode != 0
        assert result.stdout == ""
        assert snapshot_pool(replay) == before
        invalid.unlink()

    for evidence in (
        {"board_observations": [board_record | {"tail_seen": False}]},
        {"board_observations": [board_record | {
            "observed_at": "2026-12-02T16:01+08:00",
        }]},
        {"board_observations": [board_record | {
            "page_timestamp": "2026-12-02T09:30+08:00",
        }]},
        {"member_observations": [member_record | {"member_count": 8}]},
    ):
        replay = isolated_legacy_pool(host, original | evidence)
        command[command.index("--input") + 1] = str(replay)
        before = snapshot_pool(replay)
        result = host.run_offline(command, capture_output=True, text=True, timeout=10)
        assert result.returncode != 0
        assert result.stdout == ""
        assert snapshot_pool(replay) == before


def test_hourly_visual_pool_write_rejects_wrong_launch_symlinks_and_corruption(host):
    evening_visual_scans(host)
    pool = visual_pool(host, visual_launch(host))
    state = pool.parents[1] / ".hourly-visual.json"
    previous_state = state.read_bytes()
    original = read_pool_fixture(pool)
    assert not list(pool.parent.glob("*.lock"))
    assert not list(pool.glob("*.lock"))
    host.tick("2026-12-01T23:00:00")
    proof = board("2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A")])

    other = pool.with_name("other")
    pool.rename(other)
    pool.symlink_to(other)
    host.skill("board", proof, expected_error="committed capture needs verification")
    assert state.read_bytes() == previous_state
    pool.unlink()
    other.rename(pool)

    invalid = next(pool.glob("*.json"))
    original_bytes = invalid.read_bytes()
    sibling = host.home / "not-a-committed-record.json"
    sibling.write_bytes(original_bytes)
    invalid.unlink()
    invalid.symlink_to(sibling)
    host.skill("board", proof, expected_error="committed capture needs verification")
    assert invalid.is_symlink()
    assert state.read_bytes() == previous_state
    invalid.unlink()

    for corrupt in (
        b"{",
        json.dumps({
            "schema_version": 1, "report_date": "2026-12-02",
            "kind": "board_observations", "record": None,
        }).encode(),
    ):
        invalid.write_bytes(corrupt)
        invalid.chmod(0o600)
        host.skill(
            "board", proof, expected_error="committed capture needs verification",
        )
        assert invalid.read_bytes() == corrupt
        assert state.read_bytes() == previous_state
    invalid.write_bytes(original_bytes)

    historical = pool.with_name("visual-evidence-pool-legacy.json")
    host.write_private(historical, original | {"launch": "0" * 32})
    command = visual_export_command(host, "2026-12-02T08:30+08:00")
    result = host.run_offline(
        [*command[:-1], str(historical)], capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 2
    assert "visual evidence pool identity or schema is invalid" in result.stderr
    assert result.stdout == ""
    assert state.read_bytes() == previous_state


def test_midnight_and_next_1600_preserve_one_hourly_owner(host):
    host.native_tick("2026-12-01T16:00:00")
    host.native_tick("2026-12-01T23:00:00")
    host.native_tick("2026-12-02T00:00:00")
    host.native_tick("2026-12-02T16:00:00")
    assert [tab["name"] for tab in host.actions.tabs] == [
        "trend507-2026-12-02", "trend507-2026-12-03",
    ]
    assert [terminal for terminal, _ in host.actions.events] == ["t1", "t1", "t1", "t2"]


def test_hourly_runs_in_selected_idle_original_tab_once(host):
    host.native_tick("2026-12-01T16:00:00", via_launchd=True)
    [tab] = host.actions.tabs
    host.actions.focus = tab["id"]
    host.actions.status = "idle"

    host.native_tick("2026-12-01T17:00:00", via_launchd=True)
    host.native_tick("2026-12-01T17:00:10", via_launchd=True)
    host.native_tick("2026-12-01T18:00:00", via_launchd=True)
    host.native_tick("2026-12-01T18:00:20", via_launchd=True)
    assert host.actions.tabs == [tab]
    assert [terminal for terminal, _ in host.actions.events] == ["t1", "t1", "t1"]
    for hour, (_, prompt) in zip((17, 18), host.actions.events[1:], strict=True):
        assert f"小时视觉观察 2026-12-01T{hour}:00+08:00" in prompt

    host.actions.status = "working"
    host.native_tick("2026-12-01T19:00:00", via_launchd=True)
    host.actions.status = "idle"
    host.native_tick("2026-12-01T19:00:10", via_launchd=True)
    assert len(host.actions.events) == 3
    assert [args[:-1] for args in host.actions.send_args] == [
        ["send", "--json", "--if", "idle", "t1"],
        ["send", "--json", "--if", "idle", "t1"],
    ]


def test_hourly_restart_skips_duplicate_busy_and_unknown_slots(host):
    host.tick("2026-12-01T16:00:00")
    entered = Event()
    settle = Event()

    def send_in_progress():
        entered.set()
        assert settle.wait(timeout=3)

    host.actions.on_send = send_in_progress
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(host.tick, "2026-12-01T17:00:00")
        try:
            assert entered.wait(timeout=3)
            host.tick("2026-12-01T17:00:01")
            assert len(host.actions.events) == 2
        finally:
            settle.set()
        first.result(timeout=3)
    host.actions.on_send = lambda: None
    host.tick("2026-12-01T17:00:11")
    assert len(host.actions.events) == 2

    host.actions.status = "working"
    host.tick("2026-12-01T18:00:00")
    host.actions.status = "done"
    host.tick("2026-12-01T18:00:30")
    host.actions.focus = None
    host.tick("2026-12-01T19:00:00")
    host.actions.focus = "outside-tab"
    host.tick("2026-12-01T19:00:25")
    host.tick("2026-12-01T20:07:00")
    assert len(host.actions.events) == 2

    host.actions.send_timeout = True
    assert "unknown" in host.tick("2026-12-01T21:00:00")
    host.actions.send_timeout = False
    host.native_tick("2026-12-01T21:00:30")
    host.native_tick("2026-12-01T20:00:00")
    assert len(host.actions.events) == 3


@pytest.mark.parametrize("at", ["08:30:00", "08:32:00"])
@pytest.mark.parametrize("has_original", [False, True])
def test_half_hour_never_dispatches(host, at, has_original):
    if has_original:
        host.tick("2026-12-01T16:00:00")
    tabs, events = list(host.actions.tabs), list(host.actions.events)
    timestamp = f"2026-12-02T{at}"
    host.native_tick(timestamp, via_launchd=True)
    assert host.actions.native_wakes == []
    assert host.tick(timestamp) == "outside scheduled slot"
    assert host.actions.tabs == tabs and host.actions.events == events


def test_login_stop_survives_handoff_and_reports_in_plain_chinese(host):
    host.tick("2026-12-01T16:00:00")
    blocked = host.skill("board", {
        "observed_at": "2026-12-01T16:01+08:00",
        "blocker": "login_security", "source": "fixture/actual-security-prompt",
    })
    assert blocked["status"] == "login_security" and blocked["candidates"] == []
    assert blocked["notice"] == (
        "微信需要重新登录，趋势动物读榜已暂停。"
        "常规恢复未完成时，主机会在后续整点继续检查。"
    )
    host.tick("2026-12-01T17:00:00")
    assert len(host.actions.events) == 1

    assert host.tick("2026-12-02T08:00:00") == "visual checks paused"
    assert host.tick("2026-12-02T11:00:00") == "visual checks paused"
    assert len(host.actions.events) == 1
    host.tick("2026-12-02T16:00:00")
    assert "先读小时暂停状态" in host.actions.events[-1][1]
    again = host.skill("status", {})
    assert again["status"] == "login_security" and "notice" not in again
    # An inconclusive probe leaves a paused tab untouched, including a missing original.
    assert host.tick("2026-12-03T17:00:00") == "visual checks paused"
    assert len(host.actions.tabs) == len(host.actions.events) == 2
    host.tick("2026-12-04T16:00:00")
    assert host.skill("status", {})["status"] == "login_security"
    assert host.tick("2026-12-04T17:00:00") == "visual checks paused"
    assert len(host.actions.events) == 3
    recovery = board(
        "2026-12-04T17:03:00", "2026-12-04T16:30+08:00", [group("美元")],
    )
    slot = "2026-12-04T17:00+08:00"
    assert host.skill("recover", recovery, slot=slot)["status"] == "recovery_unverified"
    assert host.skill("recover", recovery | {
        "manual_confirmation": True,
    }, slot=slot)["status"] == "recovered"
    host.tick("2026-12-04T18:00:00")
    assert len(host.actions.events) == 4


def test_late_board_and_sync_status_are_reported_separately(host):
    host.tick("2026-12-01T16:00:00")
    tick_visible_wechat(host, "2026-12-02T08:00:00")
    host.closeout(
        "2026-12-02",
        {
            "observed_at": "2026-12-02T09:11+08:00",
            "blocking_step": "WeChat login prompt",
            "blocking_kind": "login_security",
        },
    )
    date = "2026-12-02"
    session, blocked, upload = host.diagnostics(date, uploaded=False)
    assert session == blocked["session"]
    assert blocked["collection"] == "unavailable"
    assert upload["uploaded"] is False and "blocking_kind" not in upload

    host.closeout(date, board(
        f"{date}T09:11:00", f"{date}T08:55+08:00", [group("美元")],
        complete=False,
    ) | {"page_evidence": "fixture/screen"})
    _, partial, pending = host.diagnostics(date, uploaded=False)
    assert partial != blocked and "login_security" not in json.dumps(partial)
    assert pending == upload

    host.closeout(date, board(
        f"{date}T09:11:00", f"{date}T08:55+08:00", [group("美元")],
    ) | {"page_evidence": "fixture/screen"})
    _, complete, pending = host.diagnostics(date, uploaded=False)
    assert complete != partial and pending == upload

    host.closeout(date, board(
        f"{date}T09:13:00", f"{date}T08:55+08:00", [group("美元")],
    ) | {"page_evidence": "fixture/screen"})
    _, late, uploaded = host.diagnostics(date, uploaded=True)
    assert f"{date}T09:13" in json.dumps(late)
    assert uploaded["uploaded"] is True
    assert len(host.actions.events) == 2
    assert not list((host.config / "daily-state").glob(f"{date}.paper-handoff*.json"))


def test_unreadable_pause_state_blocks_recovery(host):
    state = host.root / "reports/_evidence/.hourly-visual.json"
    state.parent.mkdir(parents=True)
    state.write_text("{broken pause state")
    assert host.tick("2026-12-02T11:00:00") == "visual checks paused"
    assert host.actions.tabs == host.actions.events == []


def test_recovery_accepts_current_verified_displayed_page_time(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", {
        "observed_at": "2026-12-01T16:04+08:00",
        "blocker": "login_security", "source": "fixture/actual-security-prompt",
    })
    recovery = board(
        "2026-12-01T16:07:00", "12/01 09:30", [group("美元", data_date="2026-11-30")],
    ) | {"page_time_iso": "2026-12-01T09:30+08:00", "manual_confirmation": True}
    assert host.skill("recover", recovery | {
        "manual_confirmation": False,
    })["status"] == "recovery_unverified"
    assert host.skill("recover", recovery | {
        "group": "全国房产",
    })["status"] == "recovery_unverified"
    assert host.skill("recover", recovery | {
        "page_time_iso": "2026-12-01T10:30+08:00",
    })["status"] == "recovery_unverified"
    assert host.skill("recover", recovery | {
        "observed_at": "2026-12-01T16:03+08:00",
    })["status"] == "recovery_unverified"
    assert host.skill("recover", recovery)["status"] == "recovered"
    host.tick("2026-12-01T17:00:00")
    host.skill("board", board(
        "2026-12-01T17:02:00", "2026-12-01T09:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ))
    assert host.skill("recover", recovery, slot="2026-12-01T16:00+08:00")[
        "status"
    ] == "stale_slot"


def test_held_pass_runs_once_on_first_eligible_report_day_wake(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T16:00:10")
    assert len(host.actions.tabs) == len(host.actions.events) == 1
    prompt = host.actions.events[0][1]
    assert "held-exit-targets" not in prompt
    assert "capture-frames" in prompt
    host.tick("2026-12-01T17:00:00")
    host.tick("2026-12-01T17:00:10")
    assert len(host.actions.events) == 2
    assert "capture-frames" in host.actions.events[-1][1]
    host.actions.status = "working"
    host.tick("2026-12-01T18:00:00")
    assert len(host.actions.events) == 2


def test_held_pass_independent_of_board_and_0800(host):
    host.tick("2026-12-01T16:00:00")
    host.skill(
        "board",
        board(
            "2026-12-01T16:01:00",
            "2026-12-01T09:30+08:00",
            [group("美元", strength=50, data_date="2026-11-30")],
        ),
    )
    host.tick("2026-12-01T23:00:00")
    host.tick("2026-12-02T00:00:00")
    for _, prompt in host.actions.events:
        assert "held-exit-targets" not in prompt
        assert "capture-frames" in prompt
    assert len(host.actions.tabs) == 1


def test_evening_formal_pass_selects_only_newly_ready_classes(host):
    host.tick("2026-12-03T19:00:00")
    applicability = {
        "targets": {"CN": "2026-12-03", "HK": "2026-11-27"},
        "target_evidence": {
            "CN": {"state": "verified", "report_date": "2026-12-04",
                   "basis_date": "2026-12-03", "kind": "equity",
                   "sessions": ["2026-12-02", "2026-12-03"],
                   "covered_through": "2026-12-03", "source": "fixture/CN-calendar"},
            "HK": {"state": "verified", "report_date": "2026-12-04",
                   "basis_date": "2026-12-03", "kind": "equity",
                   "sessions": ["2026-11-27"], "covered_through": "2026-12-03",
                   "source": "fixture/verified-holiday-calendar"},
        },
    }
    rows = [
        group("甲", version="a1", market="CN", data_date="2026-12-03"),
        group("旧父类", version="b1", market="CN", data_date="2026-11-27",
              member_data_date="2026-12-03"),
        group("假日", version="h1", market="HK", data_date="2026-11-27"),
        group("未知归属", version="u1", market="UNKNOWN", data_date="2026-12-03"),
        group("美股", version="us1", market="US", data_date="2026-12-03"),
    ]
    observed = board("2026-12-03T19:01:00", "2026-12-03T17:30:00+08:00", rows)
    observed["applicability"] = applicability
    result = host.skill("board", observed)
    assert result["publishable_classes"] == ["甲", "假日"]
    assert result["candidates"] == [row["name"] for row in rows]
    assert "publish-report" not in host.actions.events[-1][1]

    host.tick("2026-12-03T20:00:00")
    advanced = observed | {"observed_at": "2026-12-03T20:01:00+08:00",
                           "page_timestamp": "2026-12-03T19:30:00+08:00",
                           "rows": [row | {"version": row["version"] + "-new"}
                                    for row in rows]}
    result = host.skill("board", advanced)
    assert result["publishable_classes"] == ["甲", "假日"]
    assert result["candidates"] == [row["name"] for row in rows]
    historical = host.skill("members", membership(
        "旧父类", "2026-12-03T20:02:00",
        [member("fresh-child", data_date="2026-12-03")],
    ))
    assert all(row["execution_mode"] == "read_only"
               for row in historical.get("drilldown_candidates", ()))

    # Old observation-only inputs remain readable, but cannot authorize actions.
    host.tick("2026-12-03T21:00:00")
    legacy = advanced | {"observed_at": "2026-12-03T21:01:00+08:00",
                         "page_timestamp": "2026-12-03T20:30:00+08:00"}
    legacy.pop("applicability")
    result = host.skill("board", legacy)
    assert result.get("publishable_classes", []) == []
    assert result["candidates"] == [
        row["name"] for row in rows if row["name"] != "旧父类"
    ]
    assert len(result["classes"]) == len(rows)
    host.tick("2026-12-03T22:00:00")
    empty = board("2026-12-03T22:01:00", "2026-12-03T22:00:00+08:00", [])
    assert host.skill("board", empty).get("publishable_classes", []) == []
    host.tick("2026-12-03T23:00:00")
    wrong_day = advanced | {
        "observed_at": "2026-12-03T23:01:00+08:00",
        "page_timestamp": "2026-12-03T22:30:00+08:00", "tail_seen": False,
        "applicability": applicability | {"target_evidence": {
            **applicability["target_evidence"],
            "CN": applicability["target_evidence"]["CN"] | {
                "report_date": "2026-12-03",
            },
        }},
    }
    partial = host.skill("board", wrong_day)
    assert partial["status"] == "partial"
    assert partial["publishable_classes"] == ["假日"]
    assert partial["candidates"] == []


@pytest.fixture
def replacement(host):
    from trend_v3.paper_entry import fingerprint
    from trend_v3.paper_store import transaction

    day = "2026-12-02"
    host.tick("2026-12-01T16:00:00")
    launch_path = host.state / f"{day}.launch.json"
    launch = json.loads(launch_path.read_bytes())
    # Native launches use an installed skill-releases path in their argv.
    launch["argv"][-1] += f"\nScheduled release: skill-releases/{PIN}/."
    host.actions.launches[launch["terminal"]] = launch["argv"]
    host.write_private(launch_path, launch)
    session = "00000000-0000-0000-0000-000000000001"
    history_path = host.state / f"{day}.deliveries.json"
    entry = {
        "revision": "v01", "status": "uploaded", "basename": f"{day}.html",
        "origin": "host Foundation", "release": PIN, **dict.fromkeys(
            ("sha256", "source_sha256", "projection_sha256", "selection_sha256",
             "fees_sha256"),
            "a" * 64,
        ),
    }
    identity = {"path": "/cloud", "device": 1, "inode": 2, "owner": "owner",
                "role": "participant"}
    history = {"schema": 1, "day": day, "identity": identity,
               "launch": launch["launch"], "entries": [entry]}
    host.write_private(history_path, history)
    attempted = host.root / ".dispatch" / f"trend507-{day}.attempted"
    database = host.root / "reports/_evidence/.paper-entry/state.sqlite3"
    database.parent.mkdir(mode=0o700, parents=True)
    plan = {
        "owner": launch["tab"], "session": session, "date": day, "lines": [],
        "report_version": "v01",
    }
    plan.update(id="original-plan", content_hash=fingerprint(plan))
    host.actions.process_rows[:] = [
        "1 0 codex", "3 1 /Applications/ChatGPT.app/Contents/Resources/"
        "cua_node/bin/node_repl --require-browser-access",
    ]
    with transaction(database) as store:
        store.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            (plan["id"], day, json.dumps(plan), "2026-12-01T16:05:00+08:00"),
        )
        store.execute("INSERT INTO current_plan VALUES (?, ?)", (day, plan["id"]))
    host.actions.tab_mutations.clear()
    return SimpleNamespace(
        day=day, at=datetime.fromisoformat("2026-12-01T16:20:00+08:00"),
        launch=launch, launch_path=launch_path, history_path=history_path,
        attempted=attempted, database=database, plan=plan, entry=entry, history=history,
    )


def test_replace_tab_preserves_single_tab_space_and_hands_over_state(host, replacement):
    earlier = board(
        "2026-12-01T16:10:00", "2026-12-01T16:01:00+08:00", [group("英镑")],
    )
    assert host.skill("board", earlier)["status"] == "baseline"
    launch_bytes = replacement.launch_path.read_bytes()
    marker_bytes = replacement.attempted.read_bytes()
    old = replacement.launch

    host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)

    assert host.actions.tab_mutations == ["tab.rename", "tab.new", "tab.close"]
    [tab] = host.actions.tabs
    assert tab["name"] == f"trend507-{replacement.day}"
    assert tab["id"] != old["tab"]
    new = json.loads(replacement.launch_path.read_bytes())
    assert new["tab"] == tab["id"] and new["launch"] != old["launch"]
    assert new["prior_launches"] == [{
        "launch": old["launch"], "tab": old["tab"], "terminal": old["terminal"],
        "session": "00000000-0000-0000-0000-000000000001",
        "replaced_at": "2026-12-01T16:20:00+08:00",
    }]
    assert (
        host.state / f"{replacement.day}.launch.replaced-{old['launch'][:8]}.json"
    ).read_bytes() == launch_bytes
    assert replacement.attempted.with_suffix(
        f".attempted.replaced-{old['launch'][:8]}",
    ).read_bytes() == marker_bytes
    assert replacement.attempted.exists()
    assert json.loads(replacement.history_path.read_bytes()) == replacement.history | {
        "launch": new["launch"], "prior_launches": [old["launch"]],
        "entries": [replacement.entry | {"launch": old["launch"]}],
    }
    later = earlier | {"observed_at": "2026-12-01T16:21:00+08:00"}
    assert host.skill("board", later)["status"] == "baseline"
    assert host.skill("board", later)["status"] == "board_already_observed"


def test_visual_pool_rejects_observations_before_replacement_launch(host, replacement):
    host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    receipt = json.loads(replacement.launch_path.read_bytes())
    receipt["created_ms"] = int(replacement.at.timestamp() * 1000)
    host.write_private(replacement.launch_path, receipt)
    pool = visual_pool(host, receipt["launch"])
    state = pool.parents[1] / ".hourly-visual.json"
    proof = board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("A")],
    )
    host.skill("board", proof, expected_error="invalid visual evidence timestamp",
               raw_sources=True)
    assert not pool.exists()
    assert not state.exists()

    actual = proof | {"observed_at": "2026-12-01T16:21:00+08:00"}
    assert host.skill("board", actual)["status"] == "baseline"
    result = host.run_offline(
        visual_export_command(
            host, "2026-12-01T16:30+08:00", launched_at=replacement.at.isoformat(),
        ),
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert exported["board"]["first_observed_at"] == "2026-12-01T16:21:00+08:00"


def test_replace_tab_isolates_launch_scoped_visual_evidence_pools(host, replacement):
    old_launch = replacement.launch["launch"]
    daily = visual_pool(host, old_launch)
    old_pool = daily.with_name(f"visual-evidence-pool-{old_launch}.json")
    page = "2026-12-01T16:01:00+08:00"
    assert host.skill("board", board(
        "2026-12-01T16:10:00", page, [group("Old")],
    ))["status"] == "baseline"
    host.write_private(old_pool, read_pool_fixture(daily) | {"launch": old_launch})
    old_bytes = old_pool.read_bytes()
    assert json.loads(old_bytes)["launch"] == old_launch

    host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    new_launch = visual_launch(host)
    new_pool = daily.with_name(f"visual-evidence-pool-{new_launch}.json")
    assert new_launch != old_launch
    assert host.skill("board", board(
        "2026-12-01T16:21:00", page, [group("New")],
    ))["status"] == "baseline"
    current = read_pool_fixture(daily)
    assert [entry["rows"][0]["name"] for entry in current["board_observations"]] == [
        "Old", "New",
    ]
    host.write_private(new_pool, current | {
        "launch": new_launch, "board_observations": current["board_observations"][-1:],
    })
    assert json.loads(new_pool.read_bytes())["launch"] == new_launch

    command = visual_export_command(
        host, "2026-12-01T16:30+08:00", launched_at=replacement.at.isoformat(),
    )
    rejected = host.run_offline(
        [*command[:-1], str(old_pool)], capture_output=True, text=True, timeout=10,
    )
    assert rejected.returncode == 2
    assert "visual evidence pool identity or schema is invalid" in rejected.stderr
    assert rejected.stdout == ""

    result = host.run_offline(
        [*command[:-1], str(new_pool)], capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert exported["launch"] == new_launch
    assert exported["board_api_calls"] == 0
    assert exported["board"]["first_observed_at"] == "2026-12-01T16:21:00+08:00"
    assert [row["name"] for row in exported["board"]["rows"]] == ["New"]
    assert [row["name"] for row in exported["board_acquisition"]["rows"]] == ["New"]
    assert old_pool.read_bytes() == old_bytes
    assert len(list(host.root.rglob("*hourly*.json"))) == 1


def same_day_revision_fixture(
    host, gap=None, *, child_kind=None, previous="v02", archived_board=None,
):
    from hashlib import sha256

    from test_paper_entry import private_input

    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_report import prepare_report_evidence

    day = "2026-12-14"
    day_dir = host.root / "reports/_evidence" / day
    prior = day_dir / previous
    next_revision = f"v{int(previous[1:]) + 1:02d}"
    frames = day_dir / "frames"
    frames.mkdir(parents=True, mode=0o700)
    day_dir.chmod(0o700)
    day_dir.parent.chmod(0o700)
    prior.mkdir(mode=0o700)
    capture = host.home / "revision-input"
    candidate = capture / "reports/_evidence" / day / next_revision
    candidate.mkdir(parents=True, mode=0o700)
    capture_frames = candidate.parent / "frames"
    capture_frames.mkdir(mode=0o700)
    output_root = host.home / "rebound"
    targets = builtin_applicability(day)
    version = ["page", f"{day}T08:00:00+08:00"]

    def captured(name, clock, directory=frames):
        path = private_input(directory, name + ".jpg", {"frame": name})
        return {
            "path": "frames/" + path.name,
            "sha256": sha256(path.read_bytes()).hexdigest(),
            "observed_at": f"{day}T{clock}:00+08:00",
        }

    old_row = archived_board
    if old_row is None:
        old_row = captured("btc-board", "10:02")
    old_scan = captured("btc-members", "10:08")
    new_board = captured("new-board", "11:05", capture_frames)
    hk_scan = captured("hk-members", "11:09", capture_frames)
    btc = {
        "name": "BTC",
        "market": "加密币",
        "row_date": targets["targets"]["加密币"],
        "strength": 0,
        "temperature": "平",
        "signals": ["龙头已死"],
        "version_key": version,
        "page_timestamp": version[1],
        "indicator": "green",
        "observed_at": old_row["observed_at"],
        "source": old_row["path"],
    }
    hk = btc | {
        "name": "香港ETF",
        "market": "HK",
        "row_date": targets["targets"]["HK"],
        "strength": 85,
        "temperature": "热",
        "signals": [],
        "observed_at": new_board["observed_at"],
        "source": new_board["path"],
    }
    btc_scan = {
        "page": "class_components",
        "group": "BTC",
        "market": btc["market"],
        "direction": "short",
        "row_date": btc["row_date"],
        "version": version,
        "page_timestamp": f"{day}T09:00:00+08:00",
        "source": old_scan["path"],
        "tail_evidence": old_scan["path"],
        "observed_at": old_scan["observed_at"],
        "complete": True,
        "tail_seen": True,
        "member_count": 1,
        "members": [
            {
                "code": "SYN.BTC",
                "instrument_id": "synthetic-btc",
                "name": "Synthetic BTC",
                "market": btc["market"],
                "instrument_type": "crypto",
                "data_date": btc["row_date"],
                "temperature": "寒",
                "signals": ["凉转寒"],
                "removed": False,
                "source": old_scan["path"],
                "observed_at": old_scan["observed_at"],
            }
        ],
    }
    hk_scan_row = btc_scan | {
        "group": "香港ETF",
        "market": "HK",
        "direction": "long",
        "row_date": hk["row_date"],
        "member_count": 0,
        "members": [],
        "page_timestamp": f"{day}T11:02:00+08:00",
        "observed_at": hk_scan["observed_at"],
        "source": hk_scan["path"],
        "tail_evidence": hk_scan["path"],
    }
    old_envelope = {
        "report_date": day,
        "revision": previous,
        "source_release": PIN,
        "cutoff": f"{day}T10:15:00+08:00",
    }
    current_envelope = old_envelope | {
        "revision": next_revision,
        "cutoff": f"{day}T11:12:00+08:00",
    }
    prior_session = old_envelope | {
        "schema_version": 1,
        "board": {"rows": [btc], "complete": True},
        "classes": {"BTC": btc_scan | {"status": "complete"}},
        "member_observations": [btc_scan],
        "original_observation_release": "e" * 40,
    }
    prior_originals = old_envelope | {"records": [old_row, old_scan]}
    current_session = current_envelope | {
        "schema_version": 1,
        "board": {
            "complete": True,
            "rows": [
                btc
                | {
                    "source": new_board["path"],
                    "observed_at": new_board["observed_at"],
                },
                hk,
            ],
        },
        "classes": {"香港ETF": hk_scan_row | {"status": "complete"}},
        "member_observations": [hk_scan_row],
    }
    current_originals = current_envelope | {"records": [new_board, hk_scan]}
    current_btc = current_session["board"]["rows"][0]
    if gap == "alias":
        btc["market"] = "CRYPTO"
        current_btc["market"] = "加密货币"
        btc_scan["market"] = "加密币"
    elif gap == "removed_count":
        btc_scan.update(
            member_count=2, removed_count=1, removed_evidence=old_scan["path"]
        )
    elif gap == "section_groups":
        btc_scan.pop("member_count")
        btc_scan["members"][0]["section_group"] = "现货"
        btc_scan["section_groups"] = [{"name": "现货", "count": 1}]
    elif gap == "tail_reconciled":
        btc_scan.update(
            member_count=3,
            tail_reconciled=True,
            reconciliation_evidence=old_scan["path"],
        )
    elif gap == "old_version":
        historical = captured("btc-old-version", "10:04")
        prior_originals["records"].append(historical)
        prior_session["member_observations"].insert(
            0,
            btc_scan
            | {
                "version": ["class", "old"],
                "complete": False,
                "observed_at": historical["observed_at"],
                "source": historical["path"],
            },
        )
    elif gap == "market_unknown":
        btc["market"] = current_btc["market"] = None
    elif gap == "fresh_stale":
        old_version = ["class", "previous"]
        hk_scan_row["version"] = old_version
        current_session["classes"]["香港ETF"]["version"] = old_version
    if child_kind:
        kind = "crypto_group" if child_kind == "subpool" else "option_series"
        bucket = f"{child_kind}_observations"
        member = btc_scan["members"][0] | {
            "name": "child",
            "instrument_type": kind,
            "instrument_id": "child",
            "strength": 10,
            "temperature": "寒",
        }
        btc_scan["members"] = [member]
        if child_kind == "subpool":
            btc_scan["subpool_directory"] = True
            prior_session["classes"]["BTC"]["subpool_coverage"] = {
                "required_subpools": ["child"],
                "completed_subpools": ["child"],
                "pending_subpools": [],
            }
        prior_session["classes"]["BTC"]["members"] = [member]
        frame = captured("btc-child", "10:10")
        prior_originals["records"].append(frame)
        leaf = btc_scan | {
            child_kind: "child",
            f"{child_kind}_identity": [btc["market"], kind, "child"],
            "observed_at": frame["observed_at"],
            "source": frame["path"],
            "page": f"{child_kind}_components",
            "tail_evidence": frame["path"],
            "manifest_observed_at": btc_scan["observed_at"],
            "manifest_page_timestamp": btc_scan["page_timestamp"],
        }
        prior_session[bucket] = [] if gap == "missing_child" else [leaf]
        if gap == "partial_child":
            interrupted = captured("btc-partial-child", "10:11")
            prior_originals["records"].append(interrupted)
            prior_session[bucket].append(
                leaf
                | {
                    "observed_at": interrupted["observed_at"],
                    "source": interrupted["path"],
                    "tail_evidence": interrupted["path"],
                    "complete": False,
                }
            )
        elif gap == "conflicting_child":
            prior_session[bucket].append(leaf | {"members": [], "member_count": 0})
        elif gap == "changed_manifest":
            updated = captured("btc-new-directory", "10:12")
            prior_originals["records"].append(updated)
            replacement = btc_scan | {
                "observed_at": updated["observed_at"],
                "source": updated["path"],
                "page_timestamp": f"{day}T09:30:00+08:00",
            }
            prior_session["member_observations"].append(replacement)
            prior_session["classes"]["BTC"].update(replacement)
    if gap == "withdrawn_calendar":
        current_session["board"]["withdrawn_calendar_families"] = ["CRYPTO"]
    elif gap == "pending_rescan":
        current_session["classes"]["BTC"] = {"status": "pending_rescan"}
    elif gap == "newer_conflict":
        current_session["member_observations"].append(
            btc_scan
            | {
                "observed_at": f"{day}T11:07:00+08:00",
                "complete": False,
            }
        )
    elif gap == "flipped_direction":
        current_btc.update(strength=90, temperature="热")
    elif gap == "different_page":
        page = f"{day}T10:45:00+08:00"
        current_btc.update(page_timestamp=page, version_key=["page", page])
    elif gap == "future_capture":
        old_scan["observed_at"] = f"{day}T11:30:00+08:00"
    elif gap == "wrong_market_day":
        current_btc["row_date"] = "2026-12-12"
    hashes = {}
    files = {
        "visual-session": "visual-session.json",
        "visual-originals": "visual-originals.json",
    }
    for name, document in zip(files, (prior_session, prior_originals), strict=True):
        hashes[name] = sha256(
            private_input(prior, files[name], document).read_bytes()
        ).hexdigest()
    report = {
        "date": day,
        "cutoff": old_envelope["cutoff"],
        "board_version": version[1],
        "collection": {
            "targets": targets["targets"],
            "target_evidence": targets["target_evidence"],
            "parent_board": {"state": "verified", "complete": True, "groups": [btc]},
        },
    }
    raw = private_input(prior, "reader-projection.json", report).read_bytes()
    draft = {
        "report_date": day,
        "revision": previous,
        "cutoff": report["cutoff"],
        "source": {"commit": PIN},
        "sources": files,
        "source_sha256": hashes,
        "projection_sha256": sha256(raw).hexdigest(),
    }
    private_input(prior, "selection-draft.json", draft)
    binding = prepare_report_evidence(host.root, day, previous, PIN)
    fees = private_input(prior, "fees.json", {})
    reader = host.root / "reports" / f"{day}.html"
    reader.write_text("<html>Synthetic verified revision</html>")
    reader.chmod(0o600)
    private_input(
        prior,
        "report-verification.json",
        draft
        | binding
        | {
            "status": "reader_verified",
            "checks": dict.fromkeys(
                ("template", "privacy", "allowlist", "evidence_consistency"), True
            ),
            "report_sha256": sha256(reader.read_bytes()).hexdigest(),
            "fees_sha256": sha256(fees.read_bytes()).hexdigest(),
        },
    )
    for name, document in zip(files, (current_session, current_originals), strict=True):
        private_input(candidate, files[name], document)
    pool = day_dir / ("visual-evidence-pool-" + "2" * 32 + ".json")
    private_input(
        day_dir,
        pool.name,
        {
            "report_date": day,
            "launch": "2" * 32,
            "member_observations": [hk_scan_row],
        },
    )
    command = [
        sys.executable,
        str(SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"),
        "rebind-visual-evidence",
        str(candidate),
        "--local",
        str(host.root),
        "--reuse-revision",
        previous,
        "--output",
        str(output_root),
    ]
    return SimpleNamespace(
        day=day,
        prior=prior,
        frames=frames,
        candidate=candidate,
        pool=pool,
        current=current_session,
        prior_session=prior_session,
        command=command,
        output_root=output_root,
        output=output_root / "reports/_evidence" / day / next_revision,
        capture_frames=capture_frames,
        report=report,
        draft=draft,
    )


def test_revision_rebinds_verified_same_day_class_after_tab_replacement(host):
    from hashlib import sha256

    from test_paper_entry import private_input

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_report import prepare_report_evidence

    case = same_day_revision_fixture(host)
    initial = case.pool.read_bytes()
    previous = (case.prior / "visual-session.json").read_bytes()
    result = host.run_offline(case.command, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    source = json.loads(result.stdout)
    assert case.pool.read_bytes() == initial
    assert (case.prior / "visual-session.json").read_bytes() == previous
    visual = json.loads((case.output / "visual-session.json").read_bytes())
    assert visual["revision"] == "v03"
    assert set(visual["classes"]) == {"BTC", "香港ETF"}
    assert visual["classes"]["BTC"] == case.prior_session["classes"]["BTC"]
    assert (
        visual["member_observations"][0] == case.prior_session["member_observations"][0]
    )
    assert visual["rebound_classes"]["BTC"]["original_observation_release"] == "e" * 40
    originals = json.loads((case.output / "visual-originals.json").read_bytes())
    assert any(
        record["path"] == "frames/btc-members.jpg" for record in originals["records"]
    )

    revision = case.output
    cutoff = visual["cutoff"]
    report = case.report | {"cutoff": cutoff}
    report["collection"]["parent_board"]["groups"] = visual["board"]["rows"]
    raw = private_input(revision, "reader-projection.json", report).read_bytes()
    draft = (
        case.draft
        | source
        | {
            "revision": "v03",
            "cutoff": cutoff,
            "projection_sha256": sha256(raw).hexdigest(),
        }
    )
    private_input(revision, "selection-draft.json", draft)
    prepare_report_evidence(case.output_root, case.day, "v03", PIN)
    selected = json.loads((revision / "selection-evidence.json").read_bytes())
    pool = private_input(
        revision.parent, case.pool.name, json.loads(case.pool.read_bytes())
    )
    readiness = wave_readiness(
        case.day,
        (report, selected, draft),
        datetime.fromisoformat(cutoff),
        [pool],
    )
    assert readiness["openings_ready"]
    assert readiness["ready_classes"] == ["BTC", "香港ETF"]
    assert readiness["pending_drill_classes"] == []


@pytest.mark.parametrize(
    "gap",
    [
        "withdrawn_calendar",
        "pending_rescan",
        "newer_conflict",
        "flipped_direction",
        "different_page",
        "future_capture",
        "wrong_market_day",
        "different_report_day",
        "missing_frame",
        "tampered_frame",
        "tampered_session",
    ],
)
def test_revision_rejects_stale_or_untrusted_prior_evidence(host, gap):
    case = same_day_revision_fixture(host, gap)
    if gap == "missing_frame":
        (case.frames / "btc-members.jpg").unlink()
    elif gap == "tampered_frame":
        (case.frames / "btc-members.jpg").write_bytes(b"changed original")
    elif gap == "tampered_session":
        (case.prior / "visual-session.json").write_bytes(b"changed visual")
    elif gap == "different_report_day":
        for path in case.candidate.glob("*.json"):
            document = json.loads(path.read_bytes()) | {"report_date": "2026-12-15"}
            host.write_private(path, document)

    result = host.run_offline(case.command, capture_output=True, text=True, timeout=10)
    if gap in {"tampered_session", "different_report_day"}:
        assert result.returncode == 2 and not case.output_root.exists()
        return
    assert result.returncode == 0, result.stderr
    expected = ["BTC"] if gap == "different_page" else []
    assert json.loads(result.stdout)["visual_rebound_classes"] == expected
    result = json.loads((case.output / "visual-session.json").read_bytes())
    assert list(result.get("rebound_classes") or {}) == expected
    assert result["classes"]["香港ETF"]["status"] == "complete"
    if gap == "different_page":
        assert result["classes"]["BTC"] == case.prior_session["classes"]["BTC"]
    else:
        assert result["classes"].get("BTC", {}).get("complete") is not True


@pytest.mark.parametrize("gap", [
    None, "collision", "old_missing", "new_tampered", "new_symlink", "existing_output",
])
def test_rebind_stages_prior_frames_with_separate_capture(host, gap):
    from hashlib import sha256

    from test_paper_entry import private_input

    from trend_v3.paper_approval import wave_readiness
    from trend_v3.paper_report import prepare_report_evidence

    case = same_day_revision_fixture(host)
    if gap == "collision":
        frame = private_input(
            case.capture_frames, "btc-members.jpg", {"different": True}
        )
        path = case.candidate / "visual-originals.json"
        receipts = json.loads(path.read_bytes())
        receipts["records"].append(
            {
                "path": "frames/btc-members.jpg",
                "sha256": sha256(frame.read_bytes()).hexdigest(),
                "observed_at": receipts["cutoff"],
            }
        )
        host.write_private(path, receipts)
    elif gap == "old_missing":
        (case.frames / "btc-members.jpg").unlink()
    elif gap == "new_tampered":
        (case.capture_frames / "new-board.jpg").write_bytes(b"tampered capture")
    elif gap == "new_symlink":
        current_board = case.capture_frames / "new-board.jpg"
        current_board.unlink()
        current_board.symlink_to(case.frames / "btc-board.jpg")
    elif gap == "existing_output":
        case.output_root.mkdir(mode=0o700)
        marker = private_input(case.output_root, "marker.json", {"untouched": True})

    independent_frame = private_input(
        case.capture_frames, "details.jpg", {"detail": True},
    )
    independent = private_input(
        case.candidate,
        "visual-observations.json",
        {
            "stock_details": [{"state": "verified", "source": "frames/details.jpg"}],
        },
    )
    originals = {
        path: path.read_bytes()
        for directory in (case.frames, case.capture_frames, case.candidate)
        for path in directory.iterdir()
    }
    result = host.run_offline(case.command, capture_output=True, text=True, timeout=10)
    assert all(path.read_bytes() == raw for path, raw in originals.items())
    if gap in ("new_tampered", "new_symlink"):
        assert result.returncode == 2 and not case.output_root.exists()
        return
    if gap == "existing_output":
        assert result.returncode == 2 and list(case.output_root.iterdir()) == [marker]
        assert json.loads(marker.read_bytes()) == {"untouched": True}
        return
    assert result.returncode == 0, result.stderr
    source = json.loads(result.stdout)
    assert source["visual_rebound_classes"] == (["BTC"] if gap is None else [])
    assert (case.output / independent.name).read_bytes() == independent.read_bytes()
    visual = json.loads((case.output / "visual-session.json").read_bytes())
    staged_frames = case.output.parent / "frames"
    assert (staged_frames / independent_frame.name).read_bytes() == (
        independent_frame.read_bytes()
    )
    for frame in json.loads((case.output / "visual-originals.json").read_bytes())[
        "records"
    ]:
        staged = case.output.parent / frame["path"]
        assert sha256(staged.read_bytes()).hexdigest() == frame["sha256"]
    assert (staged_frames / "hk-members.jpg").is_file()
    if gap == "collision":
        assert (staged_frames / "btc-members.jpg").read_bytes() == (
            case.capture_frames / "btc-members.jpg"
        ).read_bytes()
    elif gap == "old_missing":
        assert not (staged_frames / "btc-members.jpg").exists()
    if gap is not None:
        assert "BTC" not in visual["classes"]
        return

    assert (staged_frames / "btc-members.jpg").read_bytes() == (
        case.frames / "btc-members.jpg"
    ).read_bytes()
    cutoff = visual["cutoff"]
    report = case.report | {"cutoff": cutoff}
    report["collection"]["parent_board"]["groups"] = visual["board"]["rows"]
    raw = private_input(case.output, "reader-projection.json", report).read_bytes()
    draft = (
        case.draft
        | source
        | {
            "revision": "v03",
            "cutoff": cutoff,
            "projection_sha256": sha256(raw).hexdigest(),
        }
    )
    private_input(case.output, "selection-draft.json", draft)
    prepare_report_evidence(case.output_root, case.day, "v03", PIN)
    selection = json.loads((case.output / "selection-evidence.json").read_bytes())
    pool = private_input(
        case.output.parent, case.pool.name, json.loads(case.pool.read_bytes())
    )
    wave = wave_readiness(
        case.day, (report, selection, draft), datetime.fromisoformat(cutoff), [pool]
    )
    assert wave["ready_classes"] == ["BTC", "香港ETF"]


def freeze_staged_visual(host, case, **pool_updates):
    from hashlib import sha256

    from test_paper_entry import private_input

    from trend_v3.paper_report import prepare_report_evidence

    result = host.run_offline(case.command, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    source = json.loads(result.stdout)
    visual = json.loads((case.output / "visual-session.json").read_bytes())
    cutoff = visual["cutoff"]
    report = case.report | {"cutoff": cutoff}
    report["collection"]["parent_board"]["groups"] = visual["board"]["rows"]
    raw = private_input(case.output, "reader-projection.json", report).read_bytes()
    evidence = (
        case.draft
        | source
        | {
            "revision": "v03",
            "cutoff": cutoff,
            "projection_sha256": sha256(raw).hexdigest(),
        }
    )
    private_input(case.output, "selection-draft.json", evidence)
    prepare_report_evidence(case.output_root, case.day, "v03", PIN)
    selection = json.loads((case.output / "selection-evidence.json").read_bytes())
    pool = private_input(
        case.output.parent,
        case.pool.name,
        json.loads(case.pool.read_bytes()) | pool_updates,
    )
    return (report, selection, evidence), pool


@pytest.mark.parametrize(
    ("change", "retained"),
    [
        ({}, True),
        ({"version": "new"}, False),
        ({"strength": 12}, True),
        ({"strength": 90, "temperature": "热"}, True),
        ({"temperature": "凉"}, True),
        ({"signals": []}, True),
    ],
    ids=["change0", "change1", "change2", "change3", "change4", "change5"],
)
def test_rebound_class_respects_current_pool_changes(host, change, retained):
    from trend_v3.paper_approval import wave_readiness

    case = same_day_revision_fixture(host)
    btc, hk = case.current["board"]["rows"]
    at = f"{case.day}T11:07:00+08:00"
    board = {
        "rows": [btc | change, hk],
        "complete": True,
        "page_timestamp": btc["page_timestamp"],
        "observed_at": at,
    }
    artifacts, pool = freeze_staged_visual(host, case, board_observations=[board])
    wave = wave_readiness(case.day, artifacts, datetime.fromisoformat(at), [pool])
    assert wave["ready_classes"] == (["BTC", "香港ETF"] if retained else ["香港ETF"])
    assert wave["pending_drill_classes"] == ([] if retained else ["BTC"])


def test_frozen_rebound_class_stays_ready_across_same_data_day_page_refresh(host):
    from test_paper_entry import private_input

    from trend_v3.paper_approval import wave_readiness

    case = same_day_revision_fixture(host)
    btc, hk = case.current["board"]["rows"]
    first = {
        "rows": [btc, hk], "complete": True, "page_timestamp": btc["page_timestamp"],
        "observed_at": f"{case.day}T11:06:00+08:00",
    }
    artifacts, pool = freeze_staged_visual(host, case, board_observations=[first])
    _, selection, info = artifacts
    assert selection["visual_rebound_classes"] == ["BTC"]
    now = datetime.fromisoformat(info["cutoff"])
    before = wave_readiness(case.day, artifacts, now, [pool])
    assert before["openings_ready"]
    assert before["ready_classes"] == ["BTC", "香港ETF"]
    assert before["pending_drill_classes"] == []

    new_page = f"{case.day}T11:07:00+08:00"
    refreshed = first | {
        "page_timestamp": new_page, "observed_at": f"{case.day}T11:08:00+08:00",
    }
    original = json.loads(pool.read_bytes())
    private_input(pool.parent, pool.name, original | {
        "board_observations": [first, refreshed],
    })
    after = wave_readiness(case.day, artifacts, now, [pool])
    assert after["ready_classes"] == ["BTC", "香港ETF"]
    assert after["pending_drill_classes"] == []
    assert after["openings_ready"]


@pytest.mark.parametrize("child_kind", ["subpool", "series"])
@pytest.mark.parametrize(
    "gap",
    [
        None,
        "missing_child",
        "partial_child",
        "conflicting_child",
        "changed_manifest",
        "current_partial_child",
        "current_changed_manifest",
    ],
)
def test_rebound_requires_complete_current_children(host, gap, child_kind):
    from trend_v3.paper_approval import wave_readiness

    case = same_day_revision_fixture(host, gap, child_kind=child_kind)
    pool_updates = {}
    if gap == "current_partial_child":
        bucket = f"{child_kind}_observations"
        [leaf] = case.prior_session[bucket]
        pool_updates[bucket] = [
            leaf
            | {
                "observed_at": f"{case.day}T11:10:00+08:00",
                "complete": False,
            }
        ]
    elif gap == "current_changed_manifest":
        [old_manifest] = case.prior_session["member_observations"]
        pool_updates["member_observations"] = [
            *json.loads(case.pool.read_bytes())["member_observations"],
            old_manifest | {
                "version": ["class", "current-version"],
                "observed_at": f"{case.day}T11:10:00+08:00",
            },
        ]
    artifacts, pool = freeze_staged_visual(host, case, **pool_updates)
    _, selected, info = artifacts
    expected_reuse = gap in (None, "current_partial_child", "current_changed_manifest")
    assert selected["visual_rebound_classes"] == (["BTC"] if expected_reuse else [])
    wave = wave_readiness(
        case.day, artifacts, datetime.fromisoformat(info["cutoff"]), [pool]
    )
    assert wave["ready_classes"] == (["BTC", "香港ETF"] if gap is None else ["香港ETF"])
    assert wave["pending_drill_classes"] == ([] if gap is None else ["BTC"])


@pytest.mark.parametrize(
    "shape",
    [
        "alias",
        "removed_count",
        "section_groups",
        "tail_reconciled",
        "old_version",
        "legacy_hk_directory",
        "market_unknown",
    ],
)
def test_verified_revision_accepts_supported_export_shapes(host, shape):
    from hashlib import sha256

    from test_paper_entry import private_input
    from test_paper_hk_inverse import PARENT, archive, freeze, verify_reader

    from trend_v3.paper_approval import wave_readiness

    if shape != "legacy_hk_directory":
        case = same_day_revision_fixture(host, shape)
        artifacts, pool = freeze_staged_visual(host, case)
        _, selected, info = artifacts
        expected = [] if shape == "market_unknown" else ["BTC"]
        assert selected["visual_rebound_classes"] == expected
        wave = wave_readiness(
            case.day, artifacts, datetime.fromisoformat(info["cutoff"]), [pool]
        )
        assert wave["ready_classes"] == [*expected, "香港ETF"]
        return

    fixture = archive(host.root)
    _, info = freeze(host.root, fixture)
    verify_reader(host.root, fixture, info)
    _, _, old_visual, _ = fixture
    day = info["report_date"]
    capture = host.home / "legacy-hk-capture" / "reports/_evidence" / day
    revision, frames = capture / "v03", capture / "frames"
    revision.mkdir(parents=True, mode=0o700)
    frames.mkdir(mode=0o700)
    frame = private_input(frames, "new-hk-parent.jpg", {"synthetic": "current board"})
    at = f"{day}T11:10:00+08:00"
    envelope = {
        "report_date": day,
        "revision": "v03",
        "source_release": PIN,
        "cutoff": at,
    }
    row = old_visual["board"]["rows"][0] | {
        "source": f"frames/{frame.name}",
        "observed_at": at,
    }
    private_input(
        revision,
        "visual-session.json",
        envelope
        | {
            "schema_version": 1,
            "board": {"complete": True, "rows": [row]},
            "classes": {},
        },
    )
    private_input(
        revision,
        "visual-originals.json",
        envelope
        | {
            "records": [
                {
                    "path": row["source"],
                    "observed_at": at,
                    "sha256": sha256(frame.read_bytes()).hexdigest(),
                }
            ]
        },
    )
    output = host.home / "rebound"
    result = host.run_offline(
        [
            sys.executable,
            str(SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"),
            "rebind-visual-evidence",
            str(revision),
            "--local",
            str(host.root),
            "--reuse-revision",
            "v02",
            "--output",
            str(output),
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["visual_rebound_classes"] == [PARENT]
    retained = json.loads(
        (output / "reports/_evidence" / day / "v03/visual-session.json").read_bytes()
    )
    assert retained["classes"][PARENT] == old_visual["classes"][PARENT]
    assert retained["subpool_observations"] == old_visual["subpool_observations"]


@pytest.mark.parametrize("gap", [None, "fresh_stale", "fresh_conflict"])
def test_manual_revision_accepts_verified_new_class_beside_rebound(host, gap):
    from trend_v3.paper_approval import wave_readiness

    case = same_day_revision_fixture(host, gap)
    btc, hk = case.current["board"]["rows"]
    board = {
        "rows": [btc, hk],
        "complete": True,
        "page_timestamp": btc["page_timestamp"],
        "observed_at": f"{case.day}T11:06:00+08:00",
    }
    boards = [board]
    if gap == "fresh_conflict":
        boards.append(
            board
            | {
                "rows": [btc, hk | {"strength": 91}],
                "observed_at": f"{case.day}T11:11:00+08:00",
            }
        )
    artifacts, pool = freeze_staged_visual(
        host,
        case,
        board_observations=boards,
        member_observations=[],
    )
    _, selected, info = artifacts
    assert selected["visual_rebound_classes"] == ["BTC"]
    wave = wave_readiness(
        case.day, artifacts, datetime.fromisoformat(info["cutoff"]), [pool]
    )
    wait_for_hk = gap == "fresh_stale"
    assert wave["ready_classes"] == (["BTC"] if wait_for_hk else ["BTC", "香港ETF"])
    assert wave["pending_drill_classes"] == (["香港ETF"] if wait_for_hk else [])


@pytest.mark.parametrize(("blocker", "reason"), [
    ("working_tab", "tab is active"),
    ("active_child_process", "active or unverified child processes"),
    ("actionable_plan", "actionable_paper_plan_exists"),
    ("approval", "paper_approvals_exist"),
    ("active_attempt", "paper_attempts_exist"),
    ("unknown_attempt", "paper_attempts_exist"),
    ("danger_auth", "danger_authorizations_exist"),
    ("unknown_handoff", "handoff outcome is unknown"),
    ("journal_request", "handoff outcome is unknown"),
    ("journal_alert", "handoff outcome is unknown"),
    ("protected_tab", "tab is protected"),
    ("danger_lock_held", "scheduled danger exit is currently running"),
])
def test_replace_tab_fails_closed_on_active_or_trading_state(
    host, replacement, blocker, reason,
):
    from trend_v3.paper_entry import fingerprint
    from trend_v3.paper_store import DANGER_AUTHORIZATIONS, transaction

    database, plan = replacement.database, replacement.plan
    with ExitStack() as locks:
        if blocker == "working_tab":
            host.actions.status = "working"
        elif blocker == "active_child_process":
            host.actions.process_rows.append("2 1 active-command")
        elif blocker == "protected_tab":
            host.actions.terminal_labels["daily.protect"] = "true"
        elif blocker == "unknown_handoff":
            host.write_private(host.state / f"{replacement.day}.paper-handoff.json", {
                "launch": replacement.launch["launch"], "request_outcome": "unknown",
            })
        elif blocker in ("journal_request", "journal_alert"):
            outcome = (
                "request_outcome" if blocker == "journal_request" else "alert_outcome"
            )
            record = {"launch": replacement.launch["launch"], outcome: "unknown"}
            host.write_private(
                host.state / f"{replacement.day}.paper-handoff-sends.json",
                {"token:execution": record},
            )
            if blocker == "journal_alert":
                host.write_private(
                    host.state / f"{replacement.day}.paper-handoff.json",
                    {"launch": replacement.launch["launch"], "status": "pending"},
                )
        elif blocker == "danger_lock_held":
            lock = locks.enter_context(
                database.with_name("scheduled-danger-example.lock").open("w"),
            )
            os.fchmod(lock.fileno(), 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        else:
            with transaction(database) as store:
                if blocker == "actionable_plan":
                    actionable = {k: v for k, v in plan.items()
                                  if k not in {"id", "content_hash"}}
                    actionable["lines"] = [{"id": "actionable"}]
                    actionable.update(
                        id=plan["id"], content_hash=fingerprint(actionable),
                    )
                    store.execute(
                        "UPDATE plans SET body = ? WHERE id = ?",
                        (json.dumps(actionable), plan["id"]),
                    )
                elif blocker == "approval":
                    store.execute(
                        "INSERT INTO approvals VALUES (?, 'item', 1, ?)",
                        (plan["id"], replacement.at.isoformat()),
                    )
                else:
                    state = "unknown" if blocker == "unknown_attempt" else "active"
                    store.execute(
                        "INSERT INTO attempts (token, economic_key, plan, item, "
                        "quantity, number, state) VALUES "
                        "('attempt', 'economy', ?, 'item', 1, 1, ?)",
                        (plan["id"], state),
                    )
                    if blocker == "danger_auth":
                        store.execute(DANGER_AUTHORIZATIONS)
                        store.execute(
                            "INSERT INTO danger_authorizations (token, body) "
                            "VALUES ('attempt', '{}')",
                        )
        before = {
            path: path.read_bytes()
            for path in (replacement.launch_path, replacement.history_path,
                         replacement.attempted, database)
        }
        with pytest.raises(host.launcher.DispatchError, match=reason):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        assert not host.actions.tab_mutations
        assert {path: path.read_bytes() for path in before} == before


def test_replace_tab_rejects_replacement_shell(host, replacement, monkeypatch):
    host.actions.foreground_names["t2"] = "zsh"
    ticks = iter(range(30))
    monkeypatch.setattr(host.launcher, "time", SimpleNamespace(
        monotonic=lambda: next(ticks), sleep=lambda _: None,
    ))
    before = {
        path: path.read_bytes()
        for path in (replacement.launch_path, replacement.history_path)
    }
    with pytest.raises(host.launcher.DispatchError, match="replacement Codex session"):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert host.actions.tab_mutations == ["tab.rename", "tab.new"]
    assert {path: path.read_bytes() for path in before} == before


@pytest.mark.parametrize("when", ["before_close", "after_close"])
def test_replace_tab_reports_lost_replacement(host, replacement, when):
    def remove_replacement():
        host.actions.tabs[:] = [
            tab for tab in host.actions.tabs if tab["id"] == replacement.launch["tab"]
        ]

    if when == "before_close":
        def old_transcript(pid):
            receipt = json.loads(replacement.launch_path.read_bytes())
            if pid == 1 and receipt["launch"] != replacement.launch["launch"]:
                remove_replacement()

        host.actions.on_lsof = old_transcript
        reason = "replacement tab disappeared before closing original"
    else:
        host.actions.on_close = remove_replacement
        reason = "replacement tab could not be verified after closing original"
    with pytest.raises(host.launcher.DispatchError, match=reason):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert host.actions.tab_mutations.count("tab.close") == int(when == "after_close")
    if when == "before_close":
        assert [tab["id"] for tab in host.actions.tabs] == [replacement.launch["tab"]]


def test_replace_tab_recovers_interrupted_delivery_handover(host, replacement):
    intent = host.state / f"{replacement.day}.replace-intent.json"

    def interrupt_history(path):
        if path == replacement.history_path:
            raise OSError("interrupted history write")

    host.actions.on_write = interrupt_history
    with pytest.raises(host.launcher.DispatchError):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    new = json.loads(replacement.launch_path.read_bytes())
    assert new["launch"] != replacement.launch["launch"]
    assert json.loads(replacement.history_path.read_bytes()) == replacement.history
    assert host.actions.tab_mutations == ["tab.rename", "tab.new"]

    host.actions.on_write = lambda _: None
    result = host.launcher.replace_tab(
        host.home, host.root, replacement.day, replacement.at,
    )
    assert result == f"replacement active; terminal={new['terminal']}"
    assert host.actions.tab_mutations == ["tab.rename", "tab.new", "tab.close"]
    assert json.loads(replacement.launch_path.read_bytes()) == new
    history = json.loads(replacement.history_path.read_bytes())
    assert history["launch"] == new["launch"]
    assert history["prior_launches"] == [replacement.launch["launch"]]
    assert history["entries"][0]["launch"] == replacement.launch["launch"]
    assert not intent.exists()


def test_replace_tab_blocks_concurrent_paper_mutation(host, replacement):
    path = replacement.database.with_name(f"day-owner-{replacement.day}.lock")
    with path.open("x") as locked:
        path.chmod(0o600)
        fcntl.flock(locked, fcntl.LOCK_SH)
        with pytest.raises(host.launcher.DispatchError, match="day-owner"):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
    assert host.actions.tab_mutations == []


@pytest.mark.parametrize(("table", "reason"), [
    ("attempts", "dangling_paper_execution_record"),
    ("current_plan", "corrupt_paper_plan"),
])
def test_replace_tab_rejects_orphan_paper_state(host, replacement, table, reason):
    import sqlite3
    from contextlib import closing

    from trend_v3.paper_store import day_replacement_blocker

    with closing(sqlite3.connect(replacement.database)) as store:
        store.execute("PRAGMA foreign_keys=OFF")
        if table == "attempts":
            store.execute(
                "INSERT INTO attempts (token, economic_key, plan, item, quantity, "
                "number, state) VALUES "
                "('attempt', 'key', 'missing', 'item', 1, 1, 'unknown')",
            )
        else:
            store.execute("UPDATE current_plan SET id='missing'")
        store.commit()
    before = replacement.database.read_bytes()
    with pytest.raises(host.launcher.DispatchError, match=reason):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert day_replacement_blocker(replacement.database, replacement.day) == reason
    assert host.actions.tab_mutations == []
    assert replacement.database.read_bytes() == before


@pytest.mark.parametrize(("code", "error", "closed"), [
    (1, b"transport unavailable", False),
    (3, b'{"error":{"kind":"not_found","message":"no terminal \\"t10\\""}}', False),
    (3, b'{"error":{"kind":"not_found","message":"no terminal \\"t1\\""}}', True),
])
def test_replace_tab_verifies_absent_original_terminal(
    host, replacement, code, error, closed,
):
    host.actions.tabs.clear()
    host.actions.terminal_errors[replacement.launch["terminal"]] = (code, error)
    if not closed:
        with pytest.raises(
            host.launcher.DispatchError,
            match="original terminal closure could not be verified",
        ):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        assert host.actions.tab_mutations == []
    else:
        result = host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at,
        )
        assert result == "replacement active; terminal=t2"
        assert host.actions.tab_mutations == ["tab.new"]


def test_replace_tab_rejects_mixed_report_sop_pins(host, replacement):
    sop = host.config / "daily-report-sop.md"
    sop.write_text(f'skill-releases/{PIN}/\nreport_sha="{"a" * 40}"\n')
    with pytest.raises(host.launcher.DispatchError, match="SOP release does not match"):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert host.actions.tab_mutations == []


@pytest.mark.parametrize(
    "private_path", [f"{PIN}/generate.py", f"{'b' * 40}/generate.py", ""],
    ids=["current-pin", "other-pin", "bare-path"],
)
def test_replace_tab_rejects_private_entry_sop_refs(host, replacement, private_path):
    sop = host.config / "daily-report-sop.md"
    sop.write_text(sop.read_text() + f"private-entry-releases/{private_path}\n")
    receipt = replacement.launch_path.read_bytes()
    with pytest.raises(host.launcher.DispatchError, match="SOP release does not match"):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert host.actions.tab_mutations == []
    assert replacement.launch_path.read_bytes() == receipt


@pytest.mark.parametrize("denial", ["codex", "sop", "protect", "receipt"])
def test_replace_tab_static_denial_preserves_directory_listings(
    host, replacement, denial,
):
    dispatch = host.root / ".dispatch"
    (dispatch / f"trend507-{replacement.day}.lock").unlink()
    if denial == "codex":
        (host.home / ".local/bin/codex").unlink()
    elif denial == "sop":
        (host.config / "daily-report-sop.md").write_text("missing release")
    elif denial == "protect":
        (host.state / f"{replacement.day}.protect").touch()
    else:
        replacement.launch_path.unlink()
    paths = (dispatch, host.state, replacement.database.parent)
    before = {path: set(path.iterdir()) for path in paths}
    with pytest.raises(host.launcher.DispatchError):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert {path: set(path.iterdir()) for path in paths} == before
    assert host.actions.tab_mutations == []


@pytest.mark.parametrize(
    "race", ["none", "old_gains_pane", "replacement_disappears", "old_loses_panes"],
)
def test_replace_tab_revalidates_old_tab_and_uses_native_close_guard(
    host, replacement, race,
):
    old = replacement.launch
    old_tab = host.actions.tabs[0]

    def owner_read(pid):
        current = json.loads(replacement.launch_path.read_bytes())
        if pid == 1 and current["launch"] != old["launch"]:
            old_tab["terminals"].append({"terminal": "t9", "pane": "pane-t9"})

    if race == "old_loses_panes":
        host.actions.on_send = old_tab["terminals"].clear
    if race == "old_gains_pane":
        host.actions.on_lsof = owner_read
    elif race == "replacement_disappears":
        host.actions.before_close = host.actions.tabs.pop

    if race == "replacement_disappears":
        with pytest.raises(host.launcher.DispatchError, match="after closing original"):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        assert host.actions.tabs == [old_tab]
    else:
        result = host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at,
        )
        assert ("inspect and close the old tab manually" in result) == (
            race in ("old_gains_pane", "old_loses_panes")
        )
    if race in ("old_gains_pane", "old_loses_panes"):
        assert host.actions.close_payloads == []
        assert old_tab in host.actions.tabs
    else:
        assert host.actions.close_payloads == [{"id": old["tab"]}]


def test_replace_tab_resumes_slow_opening(host, replacement, monkeypatch):
    intent_path = host.state / f"{replacement.day}.replace-intent.json"
    observed = []

    def observe_mutation(operation):
        if operation in ("tab.rename", "tab.new"):
            value = json.loads(intent_path.read_bytes()) if intent_path.exists() else {}
            observed.append(value.get("phase"))

    host.actions.on_tab_mutation = observe_mutation
    host.actions.foreground_names["t2"] = "zsh"
    ticks = iter(range(30))
    monkeypatch.setattr(host.launcher, "time", SimpleNamespace(
        monotonic=lambda: next(ticks), sleep=lambda _: None,
    ))
    with pytest.raises(host.launcher.DispatchError, match="Codex session"):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert observed == ["opening", "opening"]
    assert json.loads(intent_path.read_bytes())["phase"] == "opening"
    assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch
    del host.actions.foreground_names["t2"]

    assert host.launcher.replace_tab(
        host.home, host.root, replacement.day, replacement.at,
    ) == "replacement active; terminal=t2"
    assert host.actions.tab_mutations == ["tab.rename", "tab.new", "tab.close"]
    assert len(host.actions.send_args) == 1
    assert not intent_path.exists()


@pytest.mark.parametrize("had_history", [False, True])
def test_replace_tab_resumes_with_first_new_launch_ledger(
    host, replacement, had_history,
):
    if not had_history:
        replacement.history_path.unlink()

    def crash():
        raise KeyboardInterrupt("interrupted after committing launch")

    host.actions.before_close = crash
    with pytest.raises(KeyboardInterrupt):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    new = json.loads(replacement.launch_path.read_bytes())
    assert new["launch"] != replacement.launch["launch"]
    first_entry = replacement.entry | {"launch": new["launch"]}
    ledger = replacement.history | {"launch": new["launch"], "entries": [first_entry]}
    host.write_private(replacement.history_path, ledger)
    host.actions.before_close = lambda: None
    if had_history:
        with pytest.raises(
            host.launcher.DispatchError, match="history chain is unverified",
        ):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        assert len(host.actions.tabs) == 2
    else:
        assert host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at,
        ) == "replacement active; terminal=t2"
        assert len(host.actions.tabs) == 1
    assert host.actions.tab_mutations.count("tab.new") == 1
    assert json.loads(replacement.history_path.read_bytes()) == ledger


def test_replacement_hourly_prompt_follows_durable_handover(host, replacement):
    from trend_v3.paper_authority import original_prompt, scheduled_launch

    observed = []

    def status_output(launch):
        command = host.launcher.hourly_command(
            host.root, replacement.day, launch, replacement.at.replace(minute=0),
        )
        return host.run_offline(
            [*shlex.split(command), "status"], capture_output=True, text=True,
            timeout=10, env=os.environ | {"HOME": str(host.home)},
        )

    def on_write(path):
        if path == replacement.launch_path:
            prompt = host.actions.events[-1][1]
            pattern = r"Original immutable host launch ID: ([0-9a-f]{32})"
            launch = re.search(pattern, prompt)[1]
            assert status_output(launch).returncode == 1
            assert "hourly_visual.py" not in prompt
            observed.append("opening")

    def on_send():
        launch = scheduled_launch(host.home, host.root, replacement.day)
        ledger = json.loads(replacement.history_path.read_bytes())
        terminal, message = host.actions.events[-1]
        assert (terminal, ledger["launch"]) == (launch["terminal"], launch["launch"])
        assert original_prompt(
            host.home, launch["session"], host.root, launch["launch"], replacement.day,
        )
        assert "Original immutable host launch ID" not in message
        assert status_output(launch["launch"]).returncode == 0
        observed.append("sent")

    def crash():
        raise KeyboardInterrupt("interrupted after sending hourly notice")

    host.actions.on_write = on_write
    host.actions.on_send = on_send
    host.actions.before_close = crash
    with pytest.raises(KeyboardInterrupt):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert observed == ["opening", "sent"]
    host.actions.before_close = lambda: None
    assert host.launcher.replace_tab(
        host.home, host.root, replacement.day, replacement.at,
    ) == "replacement active; terminal=t2"
    assert observed == ["opening", "sent"]
    assert len(host.actions.send_args) == 1


@pytest.mark.parametrize("outcome", [
    "quiesced", "late_plan", "lingering_cli", "not_finished", "current_pin",
])
def test_replace_tab_quiesces_prelock_outgoing_terminal(
    host, replacement, monkeypatch, outcome,
):
    from trend_v3.paper_entry import fingerprint
    from trend_v3.paper_store import transaction

    old = replacement.launch
    terminal = old["terminal"]
    if outcome != "current_pin":
        old["argv"][-1] = old["argv"][-1].replace(PIN, "b" * 40)
        host.actions.launches[terminal] = old["argv"]
        host.write_private(replacement.launch_path, old)
    host.actions.terminal_keep[terminal] = True
    ticks = iter(range(100))
    monkeypatch.setattr(host.launcher, "time", SimpleNamespace(
        monotonic=lambda: next(ticks), sleep=lambda _: None,
    ))

    def kill(target):
        assert target == terminal
        assert json.loads(replacement.launch_path.read_bytes()) == old
        intent_path = host.state / f"{replacement.day}.replace-intent.json"
        assert json.loads(intent_path.read_bytes())["phase"] == "verified"
        if outcome == "not_finished":
            return
        host.actions.terminal_states[target] = "finished"
        host.actions.process_rows.clear()
        if outcome == "lingering_cli":
            host.actions.process_rows.append("99 0 python -m trend_v3.paper_cli plan")
        if outcome == "late_plan":
            plan = {
                key: value for key, value in replacement.plan.items()
                if key not in ("id", "content_hash")
            }
            plan["lines"] = [{"item": "late-action"}]
            plan.update(id=replacement.plan["id"], content_hash=fingerprint(plan))
            with transaction(replacement.database) as store:
                store.execute("UPDATE plans SET body = ?", (json.dumps(plan),))

    host.actions.on_kill = kill
    if outcome in ("quiesced", "current_pin"):
        result = host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at,
        )
        assert result == "replacement active; terminal=t2"
        committed = json.loads(replacement.launch_path.read_bytes())
        assert committed["launch"] != old["launch"]
    else:
        with pytest.raises(
            host.launcher.DispatchError,
            match="quiescence|paper_cli|actionable_paper_plan_exists",
        ):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        assert json.loads(replacement.launch_path.read_bytes()) == old
        assert host.actions.close_payloads == []
    quiesce = [("keep", terminal), ("kill", terminal)]
    if outcome == "not_finished":
        quiesce.append(("restore-keep", terminal))
        assert host.actions.terminal_keep[terminal] is True
    expected = [] if outcome == "current_pin" else quiesce
    assert host.actions.core_mutations == expected


@pytest.mark.parametrize(("binding", "accepted"), [
    ("valid", True),
    ("valid_bare_path", True),
    ("single_quote", False),
    ("single_quoted_var", False),
    ("single_quoted_braced", False),
    ("empty_double_assignment", False),
    ("empty_single_assignment", False),
    ("empty_release", False),
    ("unquoted", False),
    ("git_prose", False),
    ("git_command", False),
    ("literal", False),
    ("quoted_literal", False),
    ("equals_literal", False),
    ("wrong_variable", False),
    ("other_release_assignment", False),
    ("other_release_argument", False),
])
def test_replace_tab_verifies_all_sop_release_bindings(
    host, replacement, binding, accepted,
):
    old, other_release = "a" * 40, "b" * 40
    extra = {
        "valid": "",
        "valid_bare_path": "",
        "single_quote": f"report_sha='{old}'",
        "single_quoted_var": "publish-report --release '$report_sha'",
        "single_quoted_braced": "publish-report --release '${report_sha}'",
        "empty_double_assignment": 'report_sha=""',
        "empty_single_assignment": "report_sha=''",
        "empty_release": 'publish-report --release ""',
        "unquoted": f"report_sha={old}",
        "git_prose": f"指定的完整提交为 `{old}`",
        "git_command": f'git -C "/project" show {other_release}',
        "literal": f"publish-report --release {old}",
        "quoted_literal": f"publish-report --release '{old}'",
        "equals_literal": f'publish-report --release="{old}"',
        "wrong_variable": 'publish-report --release "$wrong_var"',
        "other_release_assignment": f'report_sha="{other_release}"',
        "other_release_argument": f'publish-report --release "{other_release}"',
    }[binding]
    sop = host.config / "daily-report-sop.md"
    sop.write_text("\n".join((
        f"skill-releases/{PIN}" + ("" if binding == "valid_bare_path" else "/"),
        f"open_trader@{PIN}",
        f"指定的完整提交为 `{PIN}`",
        f'report_sha="{PIN}"',
        "publish-report report revision " + chr(92),
        '  --release "$report_sha"',
        extra,
    )))
    if accepted:
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
        assert host.actions.tab_mutations == ["tab.rename", "tab.new", "tab.close"]
    else:
        with pytest.raises(
            host.launcher.DispatchError, match="SOP release does not match",
        ):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        assert host.actions.tab_mutations == []


@pytest.mark.parametrize(
    "denial",
    [
        "duplicate_tab", "handoff", "active_tab", "plan", "lock",
        "public_owner_lock", "readonly_owner_lock",
    ],
)
def test_replace_tab_denied_preflight_creates_no_files(host, replacement, denial):
    from trend_v3.paper_entry import fingerprint
    from trend_v3.paper_store import transaction

    dispatch = host.root / ".dispatch"
    (dispatch / f"trend507-{replacement.day}.lock").unlink()
    paper = replacement.database.parent
    with ExitStack() as stack:
        if denial == "plan":
            content = {
                k: v for k, v in replacement.plan.items()
                if k not in ("id", "content_hash")
            }
            content["lines"] = [{"item": "existing-action"}]
            content.update(id=replacement.plan["id"], content_hash=fingerprint(content))
            with transaction(replacement.database) as store:
                store.execute("UPDATE plans SET body = ?", (json.dumps(content),))
        else:
            replacement.database.unlink()
            paper.rmdir()
        if denial == "duplicate_tab":
            host.actions.tabs.append({
                "id": "duplicate", "name": replacement.launch["name"], "terminals": [],
            })
        elif denial == "active_tab":
            host.actions.status = "working"
        elif denial == "handoff":
            host.write_private(host.state / f"{replacement.day}.paper-handoff.json", {
                "launch": replacement.launch["launch"], "request_outcome": "unknown",
            })
        elif denial in ("public_owner_lock", "readonly_owner_lock"):
            paper.mkdir(mode=0o700)
            lock_path = paper / f"day-owner-{replacement.day}.lock"
            mode = 0o644 if denial == "public_owner_lock" else 0o400
            lock_path.touch()
            lock_path.chmod(mode)
            for name in ("hourly.lock", f"{replacement.day}.sync.lock"):
                (host.state / name).unlink(missing_ok=True)
        elif denial == "lock":
            lock = stack.enter_context((host.state / "hourly.lock").open("a"))
            fcntl.flock(lock, fcntl.LOCK_EX)

        roots = (dispatch, host.state, paper.parent)
        before = {path: set(path.rglob("*")) for path in roots}
        with pytest.raises(host.launcher.DispatchError):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        assert {path: set(path.rglob("*")) for path in roots} == before
        assert host.actions.tab_mutations == []


def set_prelock_release(host, replacement):
    old = replacement.launch
    old["argv"][-1] = old["argv"][-1].replace(PIN, "b" * 40)
    host.actions.launches[old["terminal"]] = old["argv"]
    host.write_private(replacement.launch_path, old)
    host.actions.terminal_keep[old["terminal"]] = True


def test_replace_tab_persists_outgoing_pid_across_resume(host, replacement):
    set_prelock_release(host, replacement)
    host.actions.foreground_pids["t1"] = 42
    host.actions.process_rows[:] = ["1 0 codex", "42 1 codex"]
    intent_path = host.state / f"{replacement.day}.replace-intent.json"
    stored_pids = []

    def kill(terminal):
        stored_pids.append(json.loads(intent_path.read_bytes()).get("outgoing_pids"))
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows[:] = ["42 0 codex"]

    host.actions.on_kill = kill
    for _ in range(2):
        with pytest.raises(host.launcher.DispatchError, match="still running"):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch
    assert stored_pids == [[1, 42]]
    host.actions.process_rows.clear()
    assert host.launcher.replace_tab(
        host.home, host.root, replacement.day, replacement.at,
    ) == "replacement active; terminal=t2"
    assert host.actions.core_mutations == [("keep", "t1"), ("kill", "t1")]


@pytest.mark.parametrize(
    "failure", ["interrupted_write", "conflicting_archive", "hard_exit_after_publish"],
)
def test_replace_tab_publishes_launch_archive_atomically(
    host, replacement, monkeypatch, failure,
):
    from trend_v3.paper_authority import read_json

    set_prelock_release(host, replacement)
    archive = host.state / (
        f"{replacement.day}.launch.replaced-{replacement.launch['launch'][:8]}.json"
    )
    conflict = {"unexpected": "existing archive"}
    archive_fd = None
    caught = []
    open_file, fdopen = os.open, os.fdopen

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def open_archive(path, flags, *args, **kwargs):
        nonlocal archive_fd
        if isinstance(path, Path) and (
            path == archive or path.name.startswith(f".{archive.name}-")
        ):
            caught.append(path)
            assert host.actions.terminal_states["t1"] == "finished"
            if failure == "conflicting_archive":
                host.write_private(archive, conflict)
            elif failure == "hard_exit_after_publish":
                raise KeyboardInterrupt
            archive_fd = open_file(path, flags, *args, **kwargs)
            return archive_fd
        return open_file(path, flags, *args, **kwargs)

    def interrupt_before_write(fd, *args, **kwargs):
        if fd == archive_fd and failure == "interrupted_write":
            os.close(fd)
            raise KeyboardInterrupt
        return fdopen(fd, *args, **kwargs)

    host.actions.on_kill = kill
    args = host.home, host.root, replacement.day, replacement.at
    with monkeypatch.context() as fault:
        fault.setattr(os, "open", open_archive)
        fault.setattr(os, "fdopen", interrupt_before_write)
        if failure != "conflicting_archive":
            with pytest.raises(KeyboardInterrupt):
                host.launcher.replace_tab(*args)
            assert not archive.exists()
        else:
            with pytest.raises(
                host.launcher.DispatchError, match="launch archive changed",
            ):
                host.launcher.replace_tab(*args)
            assert archive.read_bytes() == json.dumps(conflict).encode()
    assert len(caught) == 1 and not list(host.state.glob(f".{archive.name}-*"))
    assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch
    if failure == "hard_exit_after_publish":
        child = """
import os
import runpy
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

sys.modules["daily_lifecycle"] = SimpleNamespace(
    cleanup_old_tabs=None, record_launch=None,
)
sys.modules["daily_release"] = SimpleNamespace(
    PIN=None, SERVICE_ROOT=None, SPACE_ID=None,
)
sys.path.insert(0, str(Path(sys.argv[1]).parent))
write_exclusive = runpy.run_path(sys.argv[1])["write_exclusive"]
fsync = os.fsync

def exit_after_directory_sync(fd):
    fsync(fd)
    if stat.S_ISDIR(os.fstat(fd).st_mode):
        os._exit(23)

os.fsync = exit_after_directory_sync
write_exclusive(Path(sys.argv[2]), Path(sys.argv[3]).read_bytes())
"""
        result = host.run_offline(
            [sys.executable, "-c", child, str(SERVICE / "host/run-daily.py"),
             str(archive), str(replacement.launch_path)],
            capture_output=True, timeout=10,
        )
        assert result.returncode == 23, result.stderr.decode()
        assert read_json(archive) == replacement.launch
        assert archive.stat().st_nlink == 1
        assert not list(host.state.glob(f".{archive.name}-*"))

    if failure != "conflicting_archive":
        assert host.launcher.replace_tab(*args) == "replacement active; terminal=t2"
        assert json.loads(archive.read_bytes()) == replacement.launch
        assert host.actions.core_mutations == [("keep", "t1"), ("kill", "t1")]


@pytest.mark.parametrize("restore_fails", [False, True])
def test_replace_tab_retains_old_terminal_if_replacement_disappears_during_keep(
    host, replacement, restore_fails,
):
    set_prelock_release(host, replacement)
    old_tab = host.actions.tabs[0]

    def lose_replacement(terminal):
        assert terminal == "t1"
        assert host.actions.tabs.pop()["id"] == "tab-t2"

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_keep = lose_replacement
    host.actions.on_kill = kill
    host.actions.keep_restore_error = restore_fails
    with pytest.raises(
        host.launcher.DispatchError, match="replacement Codex session",
    ) as exc:
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert ("keep setting could not be restored" in str(exc.value)) == restore_fails
    assert host.actions.core_mutations == [("keep", "t1"), ("restore-keep", "t1")]
    assert host.actions.terminal_keep["t1"] is not restore_fails
    assert host.actions.tabs == [old_tab]
    assert host.actions.terminal_states.get("t1", "live") == "live"
    assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch


@pytest.mark.parametrize(("failure", "restore_fails"), [
    ("interrupt", False),
    ("interrupt", True),
    ("rejected", False),
    ("rejected", True),
    ("timed_out", False),
])
def test_replace_tab_restores_keep_when_quiescence_aborts(
    host, replacement, failure, restore_fails,
):
    set_prelock_release(host, replacement)
    old_tab = host.actions.tabs[0]

    def check_terminal(terminal):
        if (
            failure == "interrupt" and terminal == "t2"
            and not host.actions.terminal_keep["t1"]
        ):
            raise KeyboardInterrupt

    def abort_kill(terminal):
        command = ["hc", "kill", terminal]
        if failure == "timed_out":
            raise subprocess.TimeoutExpired(command, 5)
        raise subprocess.CalledProcessError(1, command)

    host.actions.on_get = check_terminal
    host.actions.on_kill = abort_kill
    host.actions.keep_restore_error = restore_fails
    args = host.home, host.root, replacement.day, replacement.at
    if failure == "interrupt":
        with pytest.raises(KeyboardInterrupt):
            host.launcher.replace_tab(*args)
        expected = [("keep", "t1"), ("restore-keep", "t1")]
    else:
        message = "outgoing terminal did not reach verified quiescence"
        if restore_fails:
            message += "; original terminal keep setting could not be restored"
        with pytest.raises(host.launcher.DispatchError, match=message):
            host.launcher.replace_tab(*args)
        expected = [("keep", "t1"), ("kill", "t1"), ("restore-keep", "t1")]
    assert host.actions.core_mutations == expected
    assert host.actions.terminal_keep["t1"] is not restore_fails
    assert host.actions.tabs[0] is old_tab
    assert host.actions.terminal_states.get("t1", "live") == "live"
    assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch


@pytest.mark.parametrize(("command", "blocks"), [
    ("less /repo/services/trend_v3/src/trend_v3/paper_cli.py", False),
    ("python3 -m trend_v3.paper_cli plan", True),
    ('/opt/Python "/path with spaces/paper_cli.py" plan', True),
    (
        "env -i -u DISPLAY MODE=dev python3.12 -I -X dev -W error "
        "-m trend_v3.paper_cli",
        True,
    ),
    ("python3 -c 'import trend_v3.paper_cli' paper_cli.py", False),
    ("python3 -um trend_v3.paper_cli plan", True),
    ("python3 -Bm trend_v3.paper_cli plan", True),
    ("python3 -Bumtrend_v3.paper_cli plan", True),
    ("python3 -uWignore -Bm trend_v3.paper_cli plan", True),
    ("python3 -BX dev -uW ignore -um trend_v3.paper_cli plan", True),
    ("""python3 -Bc 'print("paper_cli.py")'""", False),
    ("python3 --unknown -m trend_v3.paper_cli plan", True),
])
def test_replace_tab_distinguishes_paper_cli_invocations(
    host, replacement, command, blocks,
):
    set_prelock_release(host, replacement)
    host.actions.process_rows.append(f"99 0 {command}")

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows[:] = [f"99 0 {command}"]

    host.actions.on_kill = kill
    if blocks:
        with pytest.raises(host.launcher.DispatchError, match="paper_cli"):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch
        assert host.actions.tabs[0]["id"] == replacement.launch["tab"]
        assert host.actions.core_mutations == []
        assert host.actions.close_payloads == []
    else:
        assert host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at,
        ) == "replacement active; terminal=t2"


def test_replace_tab_revalidates_replacement_after_paper_audit(
    host, replacement, monkeypatch,
):
    import sqlite3

    set_prelock_release(host, replacement)
    connect = sqlite3.connect
    lost_tab = []

    def during_audit(*args, **kwargs):
        if kwargs.get("uri") is True and len(host.actions.tabs) == 2:
            lost_tab.append(host.actions.tabs.pop()["id"])
        return connect(*args, **kwargs)

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    monkeypatch.setattr(sqlite3, "connect", during_audit)
    with pytest.raises(host.launcher.DispatchError, match="replacement Codex session"):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert lost_tab == ["tab-t2"]
    assert not host.actions.core_mutations
    assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch
    assert [tab["id"] for tab in host.actions.tabs] == [replacement.launch["tab"]]


@pytest.mark.parametrize("phase", ["opening", "verified"])
def test_replace_tab_resume_rejects_duplicate_in_another_space(
    host, replacement, phase,
):
    intent_path = host.state / f"{replacement.day}.replace-intent.json"
    target = intent_path if phase == "opening" else replacement.launch_path

    def interrupt(path):
        if path == target and len(host.actions.tabs) == 2:
            raise KeyboardInterrupt

    host.actions.on_write = interrupt
    with pytest.raises(KeyboardInterrupt):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert json.loads(intent_path.read_bytes())["phase"] == phase
    host.actions.on_write = lambda _: None
    host.actions.other_spaces.append({
        "id": "foreign", "name": "foreign", "tabs": [
            {"id": "foreign-tab", "name": replacement.launch["name"], "terminals": []},
        ],
    })
    with pytest.raises(host.launcher.DispatchError, match="another same-day tab"):
        host.launcher.replace_tab(host.home, host.root, replacement.day, replacement.at)
    assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch
    assert host.actions.tab_mutations == ["tab.rename", "tab.new"]
    assert not host.actions.core_mutations


@pytest.mark.parametrize("outcome", ["expired", "unknown"])
def test_replacement_hourly_resume_respects_delivery_disposition(
    host, replacement, outcome,
):
    intent_path = host.state / f"{replacement.day}.replace-intent.json"
    if outcome == "expired":
        def interrupt(path):
            if path == replacement.launch_path:
                raise KeyboardInterrupt

        host.actions.on_write = interrupt
        with pytest.raises(KeyboardInterrupt):
            host.launcher.replace_tab(
                host.home, host.root, replacement.day, replacement.at,
            )
        host.actions.on_write = lambda _: None
        statuses = []
        host.actions.before_close = lambda: statuses.append(
            json.loads(intent_path.read_bytes())["hourly_sent"],
        )
        result = host.launcher.replace_tab(
            host.home, host.root, replacement.day, replacement.at + timedelta(hours=1),
        )
        assert statuses == ["skipped_expired"]
        assert "opening hour elapsed" in result
        assert not host.actions.send_args
        assert not intent_path.exists()
    else:
        host.actions.send_timeout = True
        args = host.home, host.root, replacement.day, replacement.at
        result = host.launcher.replace_tab(*args)
        recorded = json.loads(intent_path.read_bytes())
        launch = json.loads(replacement.launch_path.read_bytes())
        assert "hourly observation delivery unverified" in result
        assert recorded["hourly_sent"] == "unknown"
        assert recorded["new"]["launch"] == launch["launch"]
        assert recorded["slot"] == "2026-12-01T16:00+08:00"
        assert host.launcher.replace_tab(*args) == result
        assert json.loads(intent_path.read_bytes()) == recorded
        assert len(host.actions.send_args) == 1
    assert len(host.actions.tabs) == 1


def test_replacement_hourly_slot_expires_while_waiting_for_readiness(
    host, replacement, monkeypatch,
):
    at = datetime.fromisoformat(f"{replacement.day}T10:59:59+08:00")
    intent_path = host.state / f"{replacement.day}.replace-intent.json"
    clock = SimpleNamespace(seconds=0)
    polls = []
    dispositions = []

    def observe(terminal):
        current = json.loads(replacement.launch_path.read_bytes())
        if terminal == "t2" and current["terminal"] == "t2":
            host.actions.status = "working" if clock.seconds == 0 else "done"
            polls.append(host.actions.status)

    def advance(_):
        clock.seconds += 3

    monkeypatch.setattr(host.launcher, "time", SimpleNamespace(
        monotonic=lambda: clock.seconds, sleep=advance,
    ))
    host.actions.on_get = observe
    host.actions.before_close = lambda: dispositions.append(
        json.loads(intent_path.read_bytes())["hourly_sent"],
    )
    result = host.launcher.replace_tab(host.home, host.root, replacement.day, at)
    assert polls[:2] == ["working", "done"]
    assert host.actions.send_args == []
    assert dispositions == ["skipped_expired"]
    assert "opening hour elapsed" in result
    assert [tab["id"] for tab in host.actions.tabs] == ["tab-t2"]
    assert not intent_path.exists()


def test_replacement_hourly_slot_expires_while_persisting_send_intent(
    host, replacement,
):
    intent_path = host.state / f"{replacement.day}.replace-intent.json"
    at = datetime.fromisoformat(f"{replacement.day}T10:59:59.900+08:00")
    clock = SimpleNamespace(at=at)
    dispositions = []

    def delay_send_intent(path):
        if path == intent_path:
            outcome = json.loads(path.read_bytes())["hourly_sent"]
            dispositions.append(outcome)
            if outcome == "unknown":
                clock.at = at + timedelta(milliseconds=150)

    host.actions.after_write = delay_send_intent
    result = host.launcher.replace_tab(
        host.home, host.root, replacement.day, at, clock=lambda: clock.at,
    )
    assert clock.at.hour == 11
    assert host.actions.send_args == []
    assert dispositions[-2:] == ["unknown", "skipped_expired"]
    assert "opening hour elapsed" in result
    assert [tab["id"] for tab in host.actions.tabs] == ["tab-t2"]
    assert not intent_path.exists()


@pytest.mark.parametrize("route", ["ordinary", "force", "incident"])
def test_replacement_hourly_slot_expires_while_reserving_capture(
    host, replacement, monkeypatch, route,
):
    from test_host_force_cutover import set_confirmed_outage

    day = replacement.day
    at = datetime.fromisoformat(f"{day}T10:59:59.900+08:00")
    clock = SimpleNamespace(at=at)
    global_marker = host.state / "scheduled-slot.json"
    probe = host.launcher.daily_wechat_probe
    if route == "incident":
        set_confirmed_outage(host, day, at, monkeypatch)
        incident_before = probe.read_probe_state(host.state / probe.PROBE_STATE)
    else:
        monkeypatch.setattr(
            host.launcher, "probe_wechat_window",
            lambda: probe.ProbeResult("window_visible"),
        )

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    def finish_capture_reservation(path):
        if path == global_marker and json.loads(path.read_bytes()).get("mode"):
            clock.at = at + timedelta(milliseconds=150)

    host.actions.on_kill = kill
    host.actions.after_write = finish_capture_reservation
    result = host.launcher.replace_tab(
        host.home, host.root, day, at, clock=lambda: clock.at,
        force=route != "ordinary", result_json=True,
    )
    assert clock.at.hour == 11
    assert host.actions.send_args == []
    assert result["complete"] and result["hourly_delivery"] == "skipped_expired"
    assert not (host.state / f"{day}.replace-intent.json").exists()
    if route != "ordinary":
        marker = host.state / f"{day}.scheduled-slot.json"
        assert json.loads(marker.read_bytes())["outcome"] == "skipped_expired"
    if route == "incident":
        assert probe.read_probe_state(host.state / probe.PROBE_STATE) == incident_before


@pytest.mark.parametrize(("route", "change"), [
    ("scheduled", "session"), ("force", "busy"), ("incident", "turn"),
])
def test_capture_reservation_precedes_final_destination_check(
    host, replacement, monkeypatch, route, change,
):
    from test_host_force_cutover import change_test_conversation, set_confirmed_outage

    day = replacement.day
    at = datetime.fromisoformat(f"{day}T10:00:00+08:00")
    global_marker = host.state / "scheduled-slot.json"
    probe = host.launcher.daily_wechat_probe
    if route == "incident":
        set_confirmed_outage(host, day, at, monkeypatch)
        incident_before = probe.read_probe_state(host.state / probe.PROBE_STATE)
    else:
        monkeypatch.setattr(
            host.launcher, "probe_wechat_window",
            lambda: probe.ProbeResult("window_visible"),
        )

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    changed_terminal = None

    def change_destination_after_write(path):
        nonlocal changed_terminal
        if path != global_marker or not json.loads(path.read_bytes()).get("mode"):
            return
        owner = json.loads(replacement.launch_path.read_bytes())
        changed_terminal = owner["terminal"]
        if change == "session":
            [tab] = [item for item in host.actions.tabs if item["id"] == owner["tab"]]
            change_test_conversation(tab)
        elif change == "busy":
            host.actions.status = "working"
        else:
            host.actions.events.append((changed_terminal, "fixture new turn"))

    host.actions.on_kill = kill
    host.actions.after_write = change_destination_after_write
    if route == "scheduled":
        result = host.launcher.scheduled(host.home, at)
    else:
        result = host.launcher.replace_tab(
            host.home, host.root, day, at, clock=lambda: at,
            force=True, result_json=True,
        )
    assert changed_terminal == ("t1" if route == "scheduled" else "t2")
    assert host.actions.send_args == []
    if route == "scheduled":
        assert result == "original tab activity changed"
        assert host.launcher.scheduled(host.home, at) == "slot already handled"
        assert host.actions.send_args == []
        return

    assert result["hourly_delivery"] == "not_sent"
    marker = host.state / f"{day}.scheduled-slot.json"
    intent = host.state / f"{day}.replace-intent.json"
    disposition = json.loads(marker.read_bytes())
    assert disposition["outcome"] == "not_sent"
    recorded = json.loads(intent.read_bytes())
    assert recorded["hourly_sent"] is False
    assert disposition["correction_token"] == recorded["confirmed_not_sent"]
    if route == "incident":
        assert probe.read_probe_state(host.state / probe.PROBE_STATE) == incident_before


@pytest.mark.parametrize(
    "outcome", ["rename_not_executed", "prepared", "renaming", "renamed", "creating"],
)
def test_replace_tab_recovers_only_known_opening_stages(host, replacement, outcome):
    intent_path = host.state / f"{replacement.day}.replace-intent.json"
    old_name = replacement.launch["name"]

    def fail_mutation(operation):
        if operation == "tab.rename" and outcome == "rename_not_executed":
            path = str(host.home / ".local/bin/herdr-app")
            raise FileNotFoundError(2, "herdr unavailable", path)
        if operation == "tab.new" and outcome == "creating":
            raise subprocess.TimeoutExpired("tab.new", 10)

    def fail_write(path):
        if path != intent_path or not path.exists():
            return
        if outcome != "prepared" and host.actions.tabs[0]["name"] == old_name:
            return
        if json.loads(path.read_bytes()).get("opening_stage") == outcome:
            raise KeyboardInterrupt

    host.actions.on_tab_mutation = fail_mutation
    host.actions.on_write = fail_write
    args = host.home, host.root, replacement.day, replacement.at
    expected_error = (
        KeyboardInterrupt if outcome in ("prepared", "renaming", "renamed")
        else host.launcher.DispatchError
    )
    with pytest.raises(expected_error):
        host.launcher.replace_tab(*args)
    assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch
    if outcome == "rename_not_executed":
        assert not intent_path.exists()
    else:
        assert json.loads(intent_path.read_bytes())["opening_stage"] == outcome
    host.actions.on_write = lambda _: None
    host.actions.on_tab_mutation = lambda _: None
    if outcome == "creating":
        with pytest.raises(host.launcher.DispatchError, match="readback is unverified"):
            host.launcher.replace_tab(*args)
        assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch
        assert host.actions.tab_mutations == ["tab.rename", "tab.new"]
    else:
        assert host.launcher.replace_tab(*args) == "replacement active; terminal=t2"
        assert [tab["name"] for tab in host.actions.tabs] == [old_name]
        assert not intent_path.exists()
        assert host.actions.tab_mutations.count("tab.new") == 1


@pytest.mark.parametrize("changed", ["executable", "flags", "cwd", "prompt"])
def test_replace_tab_rejects_noncanonical_resume_command(host, replacement, changed):
    intent_path = host.state / f"{replacement.day}.replace-intent.json"

    def stop_before_rename(path):
        if path == intent_path and path.exists():
            raise KeyboardInterrupt

    args = host.home, host.root, replacement.day, replacement.at
    host.actions.on_write = stop_before_rename
    with pytest.raises(KeyboardInterrupt):
        host.launcher.replace_tab(*args)
    host.actions.on_write = lambda _: None
    intent = json.loads(intent_path.read_bytes())
    assert intent["opening_stage"] == "prepared"
    argv = intent["argv"]
    position, value = {
        "executable": (0, "/unexpected/other-codex"),
        "flags": (1, "--unexpected"),
        "cwd": (argv.index("--cd") + 1, str(host.home)),
        "prompt": (-1, argv[-1] + " Unexpected instruction."),
    }[changed]
    argv[position] = value
    host.write_private(intent_path, intent)
    for lock in (
        host.root / ".dispatch" / f"{replacement.launch['name']}.lock",
        host.state / "hourly.lock",
        host.state / f"{replacement.day}.sync.lock",
    ):
        lock.unlink(missing_ok=True)
    before = {
        path: path.read_bytes() for path in host.home.rglob("*") if path.is_file()
    }
    with pytest.raises(host.launcher.DispatchError, match="cannot be safely resumed"):
        host.launcher.replace_tab(*args)
    assert host.actions.tab_mutations == []
    assert host.actions.core_mutations == []
    assert {p: p.read_bytes() for p in host.home.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize(
    "outcome",
    [
        "retained", "disappeared", "different_panes", "different_session", "absent",
        "changed_pane_before_retry", "changed_session_before_retry",
    ],
)
def test_replace_tab_finishes_rollback_after_herdr_recovers(
    host, replacement, monkeypatch, outcome,
):
    intent_path = host.state / f"{replacement.day}.replace-intent.json"
    marker = replacement.attempted
    before = marker.read_bytes()
    old_name = replacement.launch["name"]
    old_tab = host.actions.tabs[0]
    attempted_create = False

    def fail_after_initial_rename(operation):
        nonlocal attempted_create
        if operation == "tab.new":
            attempted_create = True
        if attempted_create:
            path = str(host.home / ".local/bin/herdr-app")
            raise FileNotFoundError(2, "herdr unavailable", path)

    args = host.home, host.root, replacement.day, replacement.at
    host.actions.on_tab_mutation = fail_after_initial_rename
    if outcome == "absent":
        host.actions.tabs.clear()
        host.actions.terminal_errors["t1"] = (
            3, json.dumps({
                "error": {"kind": "not_found", "message": "no terminal t1"},
            }).encode(),
        )
        unlink = Path.unlink

        def interrupt(path, *args, **kwargs):
            if path == intent_path:
                raise KeyboardInterrupt
            return unlink(path, *args, **kwargs)

        with monkeypatch.context() as fault:
            fault.setattr(Path, "unlink", interrupt)
            with pytest.raises(KeyboardInterrupt):
                host.launcher.replace_tab(*args)
    else:
        with pytest.raises(host.launcher.HerdrNotExecuted, match="old tab rename"):
            host.launcher.replace_tab(*args)
    assert json.loads(intent_path.read_bytes())["opening_stage"] == "rolling_back"
    assert marker.read_bytes() == before
    assert not list(marker.parent.glob(f"{marker.name}.replaced-*"))

    def change_original(operation):
        assert operation == "tab.rename"
        if outcome == "different_panes":
            old_tab["terminals"].append({"terminal": "t9", "pane": "pane-t9"})
        elif outcome == "different_session":
            old_tab["session_path"] = old_tab["session_path"].with_name(
                "rollout-00000000-0000-0000-0000-000000000009.jsonl",
            )

    host.actions.on_tab_mutation = change_original
    errors = {
        "disappeared": "original tab disappeared — no active daily tab",
        "different_panes": "could not verify restored original tab",
        "different_session": "could not verify restored original tab",
        "changed_pane_before_retry": "could not verify restored original tab",
        "changed_session_before_retry": "could not verify restored original tab",
    }
    if outcome in errors:
        recorded = intent_path.read_bytes()
        prior_mutations = host.actions.tab_mutations.copy()
        temporary_name = old_tab["name"]
        if outcome == "disappeared":
            host.actions.tabs.clear()
        elif outcome == "changed_pane_before_retry":
            old_tab["terminals"][:] = [{"terminal": "t9", "pane": "pane-t9"}]
        elif outcome == "changed_session_before_retry":
            old_tab["session_path"] = old_tab["session_path"].with_name(
                "rollout-00000000-0000-0000-0000-000000000009.jsonl",
            )
        with pytest.raises(host.launcher.DispatchError, match=errors[outcome]):
            host.launcher.replace_tab(*args)
        if outcome.endswith("_before_retry"):
            assert temporary_name.startswith(f"{old_name}-replacing-")
            assert old_tab["name"] == temporary_name
            assert host.actions.tab_mutations == prior_mutations
        assert intent_path.read_bytes() == recorded
        assert marker.read_bytes() == before
        assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch
        assert host.actions.tab_mutations.count("tab.new") == 1
        return
    host.actions.status = "working"
    result = host.launcher.replace_tab(*args)
    assert result == "aborted replacement rolled back; " + (
        "original tab was already absent" if outcome == "absent" else "old tab retained"
    )
    assert host.actions.tab_mutations.count("tab.new") == 1
    assert not intent_path.exists()
    assert [tab["name"] for tab in host.actions.tabs] == (
        [] if outcome == "absent" else [old_name]
    )
    assert marker.read_bytes() == before
    assert json.loads(replacement.launch_path.read_bytes()) == replacement.launch

    host.actions.status = "done"
    host.actions.on_tab_mutation = lambda _: None
    assert host.launcher.replace_tab(*args) == "replacement active; terminal=t2"
    assert host.actions.tab_mutations.count("tab.new") == 2
    assert [tab["name"] for tab in host.actions.tabs] == [old_name]


@pytest.mark.parametrize(
    "mode", ["payload", "flag", "invalid_cn", "explicit_cn", "omitted"],
)
def test_hourly_board_supports_opt_in_builtin_calendars_while_preserving_legacy_fail_closed(  # noqa: E501
    host, mode,
):
    host.tick("2026-12-08T16:00:00")
    rows = [
        group("A股", market="CN", data_date="2026-12-08"),
        group("港股", market="HK", data_date="2026-12-08"),
    ]
    baseline = board(
        "2026-12-08T16:01:00", "2026-12-08T09:10:00+08:00",
        [row | {"row_date": "2026-12-07"} for row in rows],
    )
    baseline.pop("applicability")
    host.skill("board", baseline)
    host.tick("2026-12-08T21:00:00")
    payload = board("2026-12-08T21:01:00", "2026-12-08T17:40:00+08:00", rows)
    payload.pop("applicability")
    expected = ["A股", "港股"]
    flags = ()
    if mode == "flag":
        flags = ("--builtin-calendars",)
    elif mode == "omitted":
        expected = []
    elif mode == "invalid_cn":
        payload["applicability"] = {
            "builtin": True, "target_evidence": {"CN": {"state": "unknown"}},
        }
        expected = ["港股"]
    elif mode == "explicit_cn":
        payload["applicability"] = {
            "targets": {"CN": "2026-12-08"},
            "target_evidence": {"CN": {
                "state": "verified", "kind": "equity", "source": "fixture/CN",
                "report_date": "2026-12-09", "basis_date": "2026-12-08",
                "covered_through": "2026-12-08", "sessions": ["2026-12-08"],
            }},
        }
        expected = ["A股"]
    else:
        payload["applicability"] = {"builtin": True}
    result = host.skill("board", payload, extra=flags)
    assert result["publishable_classes"] == expected
    assert result["candidates"] == ["A股", "港股"]


def test_hourly_members_decouple_component_timestamp_from_board_and_reject_stale_pages(
    host,
):
    day = "2026-12-09"
    rows = [
        group("中国国债期货", market="CFFEX", data_date="2026-12-08", strength=93),
        group("股指期权", market=None, data_date="2026-12-08"),
        group("美股", market="US", data_date="2026-12-08", strength=82),
    ]
    host.tick("2026-12-08T16:00:00")
    host.skill("board", board(
        "2026-12-08T16:01:00", "2026-12-08T09:10+08:00",
        [row | {"row_date": "2026-12-07", "indicator": None} for row in rows],
    ) | {"applicability": {"builtin": True}})
    host.tick("2026-12-08T21:00:00")
    observed = host.skill("board", board(
        "2026-12-08T21:01:00", "2026-12-08T17:40+08:00", rows,
    ) | {"applicability": {"builtin": True}})
    assert observed["candidates"] == ["中国国债期货", "股指期权", "美股"]

    bonds = membership(
        "中国国债期货", "2026-12-08T21:02:00",
        [member("T", market="CFFEX", data_date="2026-12-08")],
    )
    for page in ("2026-12-07T17:30", "2026-12-08T21:30"):
        rejected = host.skill("members", bonds | {"page_timestamp": page + "+08:00"})
        assert rejected["status"] == "version_unverified"
        assert rejected["complete"] is False
    manifest_page = "2026-12-08T16:30:00+08:00"
    result = host.skill("members", bonds | {"page_timestamp": manifest_page})
    assert result["complete"] is True

    series_name = "深证100ETF认沽"
    manifest = membership(
        "股指期权", "2026-12-08T21:03:00",
        [member("sz100-put", data_date="2026-12-08", name=series_name,
                instrument_type="option_series", temperature="热", signals=["温转热"])],
        page_timestamp=manifest_page,
    )
    assert host.skill("members", manifest)["pending_series"] == [series_name]
    expiry = "2027年03月"
    result = host.skill("members", membership(
        "股指期权", "2026-12-08T21:04:00",
        [member("90007852", data_date="2026-12-08", instrument_type="option",
                expiry_group=expiry)],
        page="series_components", page_timestamp="2026-12-08T17:30:00+08:00",
        series=series_name, series_identity=["US", "option_series", "sz100-put"],
        expiry_groups=[{"name": expiry, "count": 1}],
    ))
    assert result["complete"] is True

    export = host.run_offline(visual_export_command(
        host, "2026-12-08T21:10+08:00", day=day, launched_at="2026-12-08T16:00+08:00",
    ), capture_output=True, text=True, timeout=10)
    assert export.returncode == 0, export.stderr
    evidence = json.loads(export.stdout)
    for name in ("中国国债期货", "股指期权"):
        assert evidence["classes"][name]["complete"] is True
        assert evidence["classes"][name]["page_timestamp"] == manifest_page
    [series] = evidence["series_observations"]
    assert series["page_timestamp"] == "2026-12-08T17:30:00+08:00"
    assert series["manifest_page_timestamp"] == manifest_page
    rows[0]["version"] = "early"
    host.tick("2026-12-08T22:00:00")
    reread = board("2026-12-08T22:01:00", "2026-12-08T17:40+08:00", rows)
    assert host.skill("board", reread | {"applicability": {"builtin": True}})[
        "candidates"
    ] == ["中国国债期货", "美股"]
    early = host.skill("members", bonds | {
        "observed_at": "2026-12-08T22:02:00+08:00",
        "page_timestamp": "2026-12-08T07:50+08:00",
    })
    assert_before_market_close(early, "T")


@pytest.mark.parametrize(
    "day,market,target,baseline,board_page,slot,valid_page,stale",
    [
        (
            "2026-12-09", "US", "2026-12-08", "2026-12-07",
            "2026-12-09T03:40", "2026-12-09T03:00", "2026-12-09T03:15",
            ["2026-12-08T09:10", "2026-12-08T07:50"],
        ),
        (
            "2026-12-25", "HK", "2026-12-24", "2026-12-23",
            "2026-12-24T17:40", "2026-12-24T21:00", "2026-12-24T12:30",
            ["2026-12-24T11:30"],
        ),
        (
            "2026-12-14", "CN", "2026-12-11", "2026-12-11",
            "2026-12-14T08:00", "2026-12-14T08:00", "2026-12-11T16:30", [],
        ),
    ],
    ids=["us-23h", "hk-half-day", "monday-friday-session"],
)
def test_hourly_members_accept_us_23h_arbitrary_post_baseline_timestamp_and_reject_pre_baseline(  # noqa: E501
    host, day, market, target, baseline, board_page, slot, valid_page, stale,
):
    basis = (datetime.fromisoformat(day).date() - timedelta(days=1)).isoformat()
    host.tick(f"{basis}T16:00:00")
    name = {"US": "美股", "HK": "港股", "CN": "A股"}[market]
    host.skill("board", board(
        f"{basis}T16:01:00", f"{basis}T09:10+08:00",
        [group(name, market=market, data_date=baseline, strength=70, indicator=None)],
    ) | {"applicability": {"builtin": True}})
    round_start = datetime.fromisoformat(slot)
    if round_start.hour == 8:
        tick_visible_wechat(host, round_start.isoformat())
    else:
        host.tick(round_start.isoformat())
    assert host.skill("board", board(
        round_start.replace(minute=41).isoformat(), board_page + "+08:00",
        [group(name, market=market, data_date=target, strength=82)],
    ) | {"applicability": {"builtin": True}})["candidates"] == [name]

    scan = membership(
        name, round_start.replace(minute=42).isoformat(),
        [member("ABC", market=market, data_date=target)],
    )
    for page in stale:
        if market == "HK":
            continue
        result = host.skill("members", scan | {"page_timestamp": page + "+08:00"})
        assert result["status"] == "version_unverified"
        assert result["complete"] is False
    result = host.skill("members", scan | {"page_timestamp": valid_page + "+08:00"})
    assert result["complete"] is True
    if market == "HK":
        next_hour = round_start + timedelta(hours=1)
        host.tick(next_hour.isoformat())
        parent = group(name, market=market, data_date=target, version="early")
        assert host.skill("board", board(
            next_hour.replace(minute=1).isoformat(), board_page + "+08:00", [parent],
        ) | {"applicability": {"builtin": True}})["candidates"] == [name]
        [early_page] = stale
        early = host.skill("members", scan | {
            "observed_at": next_hour.replace(minute=2).isoformat() + "+08:00",
            "page_timestamp": early_page + "+08:00",
        })
        assert_before_market_close(early, "ABC")


def test_hourly_4a_lagging_composite_drills_down_and_verifies_members_per_market(host):
    day = "2026-12-09"
    old = "2026-12-07"
    current = "2026-12-08"
    name = "老登资产代表"
    builtin = {"applicability": {"builtin": True}}
    rows = [
        group(name, market=None, data_date=old, strength=80, indicator=None),
        group("未上市公司", market=None, data_date=old, strength=83, indicator=None),
        group("美元", market=None, data_date=old, strength=100, indicator=None),
    ]
    host.tick("2026-12-08T16:00:00")
    host.skill("board", board(
        "2026-12-08T16:01:00", "2026-12-08T09:10+08:00", rows,
    ) | builtin)
    host.tick("2026-12-08T21:00:00")
    result = host.skill("board", board(
        "2026-12-08T21:01:00", "2026-12-08T17:40+08:00",
        [
            rows[0] | {"strength": 83, "indicator": "green"},
            rows[1] | {"strength": 87},
            rows[2],
            group("旧A股", market="CN", data_date=old, strength=85),
        ],
    ) | builtin)
    assert result["candidates"] == [name, "未上市公司", "美元", "旧A股"]
    assert result["publishable_classes"] == []

    scan = host.skill("members", membership(
        name, "2026-12-08T21:02:00",
        [
            member("600566.SH", market="CN", data_date=current, strength=90,
                   temperature="热", signals=["温转热"]),
            member("AAPL", market="US", data_date=old, strength=85,
                   temperature="热", signals=["温转热"]),
            member("UNKNOWN_MKT", market="JP", data_date=current, strength=85,
                   temperature="热", signals=["温转热"]),
        ],
        page_timestamp="2026-12-08T16:40+08:00",
    ))
    assert scan["complete"] is True
    assert [(row["instrument_id"], row["data_date"]) for row in scan["members"]] == [
        ("600566.SH", current),
    ]
    assert [
        (row["instrument_id"], row["status"], row["applicable"])
        for row in scan["stale_members"]
    ] == [("AAPL", "stale_date", False)]
    assert [
        (row["instrument_id"], row["status"], row["applicable"])
        for row in scan["missing_date_proof_members"]
    ] == [("UNKNOWN_MKT", "missing_date_proof", False)]

    export = host.run_offline(visual_export_command(
        host, "2026-12-08T21:10+08:00", day=day, launched_at="2026-12-08T16:00+08:00",
    ), capture_output=True, text=True, timeout=10)
    assert export.returncode == 0, export.stderr
    evidence = json.loads(export.stdout)
    parent = next(
        row for row in evidence["board_acquisition"]["rows"] if row["name"] == name
    )
    assert parent["row_date"] == old
    members = evidence["classes"][name]["members"]
    assert [(row["instrument_id"], row["data_date"]) for row in members] == [
        ("600566.SH", current),
    ]
    assert [
        (row["instrument_id"], row["status"], row["applicable"])
        for row in evidence["classes"][name]["missing_date_proof_members"]
    ] == [("UNKNOWN_MKT", "missing_date_proof", False)]


@pytest.mark.parametrize("baseline", ["asian", "partial-us", "startup-us"])
def test_stale_board_clock_does_not_block_independent_asian_component_page_while_partial_and_baseline_capture_us_watermarks(  # noqa: E501
    host, baseline,
):
    old, day = "2026-12-07", "2026-12-08"
    scope = {"applicability": {"builtin": True}}
    if baseline == "startup-us":
        tick_visible_wechat(host, f"{day}T08:00:00")
        seed_layer1_history(host, day, board(
            f"{day}T15:14:00", f"{day}T15:00+08:00",
            [group("美股", market="US", data_date=old)],
        ) | {"page_evidence": "fixture/startup-screen"})

    host.tick(f"{day}T16:00:00")
    if baseline == "asian":
        hour = "22"
        name, market, invalid, valid = "中国国债期货", "CFFEX", "15:05", "16:30"
        host.skill("board", board(
            f"{day}T16:01:00", f"{day}T09:10+08:00",
            [group(name, market=market, data_date=old)],
        ) | scope)
        host.tick(f"{day}T21:00:00")
        host.skill("board", board(
            f"{day}T21:01:00", f"{day}T17:40+08:00",
            [group(name, market=market, data_date=old)],
        ) | scope)
        host.tick(f"{day}T22:00:00")
    else:
        hour = "21"
        name, market, invalid, valid = "美股", "US", "10:00", "18:00"
        if baseline == "partial-us":
            host.skill("board", board(
                f"{day}T16:01:00", f"{day}T09:10+08:00",
                [group("A股", market="CN", data_date=old)],
            ) | scope)
            host.tick(f"{day}T17:00:00")
            partial = host.skill("board", board(
                f"{day}T17:01:00", f"{day}T16:40+08:00",
                [group(name, market=market, data_date=old)], complete=False,
            ) | scope)
            assert partial["status"] == "partial"
        host.tick(f"{day}T21:00:00")

    result = host.skill("board", board(
        f"{day}T{hour}:02:00", f"{day}T17:40+08:00",
        [group(name, market=market, data_date=day)],
    ) | scope)
    assert result["candidates"] == [name]
    scan = membership(
        name, f"{day}T{hour}:03:00", [member("ABC", market=market, data_date=day)],
    )
    rejected = host.skill(
        "members", scan | {"page_timestamp": f"{day}T{invalid}+08:00"},
    )
    if baseline == "asian":
        assert_before_market_close(rejected, "ABC")
        host.tick(f"{day}T23:00:00")
        proof = board(
            f"{day}T23:01:00", f"{day}T17:40+08:00",
            [group(name, market=market, data_date=day, version="at-close")],
        )
        assert host.skill("board", proof | scope)["candidates"] == [name]
        scan["observed_at"] = f"{day}T23:02:00+08:00"
    else:
        assert rejected["status"] == "version_unverified"
        assert rejected["complete"] is False
    accepted = host.skill("members", scan | {"page_timestamp": f"{day}T{valid}+08:00"})
    assert accepted["complete"] is True


@pytest.mark.parametrize("early", [True, False])
def test_mixed_holiday_composite_verifies_members_by_own_market_and_page_date(
    host, early,
):
    name, us_day, cn_day = "跨市场综合类", "2026-11-25", "2026-11-26"
    scope = {"applicability": {"builtin": True}}
    host.tick(f"{cn_day}T16:00:00")
    host.skill("board", board(
        f"{cn_day}T16:01:00", f"{cn_day}T09:10+08:00",
        [group(name, market=None, data_date=us_day, indicator=None, temperature="温")],
    ) | scope)
    host.tick(f"{cn_day}T21:00:00")
    result = host.skill("board", board(
        f"{cn_day}T21:01:00", f"{cn_day}T17:40+08:00",
        [group(name, market=None, data_date=us_day, temperature="温")],
    ) | scope)
    assert result["publishable_classes"] == [name]
    assert result["candidates"] == [name]
    cn_current = member(
        "CN-current", market="CN", data_date=cn_day, signals=["温转热"],
    )
    cn_stale = member("CN-stale", market="CN", data_date=us_day)
    us_current = member("US-current", market="US", data_date=us_day)
    invalid = host.skill("members", membership(
        name, f"{cn_day}T21:02:00", [cn_current, us_current],
        page_timestamp=f"{us_day}T17:40+08:00",
    ))
    assert invalid["complete"] is False
    assert "CN-current" not in {row["instrument_id"] for row in invalid["raw_members"]}
    component_time = "07:50" if early else "16:30"
    scan = host.skill("members", membership(
        name, f"{cn_day}T21:04:00", [cn_current, cn_stale, us_current],
        page_timestamp=f"{cn_day}T{component_time}+08:00",
    ))
    assert scan["complete"] and scan["raw_complete"]
    assert [row["instrument_id"] for row in scan["raw_members"]] == [
        "CN-current", "CN-stale", "US-current",
    ]
    expected = [("US-current", us_day)] if early else [
        ("CN-current", cn_day), ("US-current", us_day),
    ]
    assert [(row["instrument_id"], row["data_date"]) for row in scan["members"]] == (
        expected
    )
    assert [row["instrument_id"] for row in scan["stale_members"]] == ["CN-stale"]
    if early:
        [missing] = scan["missing_date_proof_members"]
        assert missing["instrument_id"] == "CN-current"
        assert not missing["calendar_verified"]
        assert missing["calendar_invalidation_reason"] == "close_floor_not_met"
        [candidate] = scan["drilldown_candidates"]
        assert candidate["execution_mode"] == "read_only"
        day = "2026-11-27"
        path = host.root / "reports" / day / f"{day}.json"
        document = json.loads(path.read_bytes())
        assert document["classes"][name]["assets"] == []
    else:
        assert all(row["calendar_verified"] for row in scan["members"])


@pytest.mark.parametrize("page", ["2026-12-07T09:00+08:00", "2026-12-08T15:05+08:00"])
def test_visual_export_rejects_prior_day_component_timestamp(host, page):
    day, report_day = "2026-12-08", "2026-12-09"
    name = "中国国债期货"
    scope = {"applicability": {"builtin": True}}
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00",
        [group(name, market="CFFEX", data_date="2026-12-07")],
    ) | scope)
    host.tick(f"{day}T21:00:00")
    result = host.skill("board", board(
        f"{day}T21:01:00", f"{day}T17:40+08:00",
        [group(name, market="CFFEX", data_date=day)],
    ) | scope)
    assert result["candidates"] == [name]
    scan = host.skill("members", membership(
        name, f"{day}T21:02:00", [member("future", market="CFFEX", data_date=day)],
        page_timestamp=f"{day}T16:30+08:00",
    ))
    assert scan["complete"] is True

    command = visual_export_command(
        host, f"{day}T21:10+08:00", day=report_day, launched_at=f"{day}T16:00+08:00",
    )
    original = host.run_offline(command, capture_output=True, text=True, timeout=10)
    assert original.returncode == 0, original.stderr
    path = visual_pool(host, visual_launch(host, report_day), report_day)
    pool = read_pool_fixture(path)
    pool["member_observations"][0]["page_timestamp"] = page
    replay = isolated_legacy_pool(host, pool)
    command[command.index("--input") + 1] = str(replay)
    replayed = host.run_offline(command, capture_output=True, text=True, timeout=10)
    if page[:10] < day:
        assert replayed.returncode != 0
        assert "invalid visual member scan scope" in replayed.stderr
    else:
        assert replayed.returncode == 0, replayed.stderr
        member_scan = json.loads(replayed.stdout)["member_observations"][0]
        [missing] = member_scan["missing_date_proof_members"]
        assert missing["calendar_invalidation_reason"] == "close_floor_not_met"
        assert member_scan["members"] == []


def test_calendar_override_reopens_completed_composite_scan(host):
    old, day, report_day = "2026-12-07", "2026-12-08", "2026-12-09"
    name, page = "老登资产代表", f"{day}T17:40+08:00"
    scope = {"applicability": {"builtin": True}}
    rows = [group(name, market=None, data_date=day)]
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00", [rows[0] | {"row_date": old}],
    ) | scope)
    host.tick(f"{day}T21:00:00")
    assert host.skill("board", board(f"{day}T21:01:00", page, rows) | scope)[
        "candidates"
    ] == [name]
    scan = host.skill("members", membership(
        name, f"{day}T21:02:00", [member("old-CN", market="CN", data_date=day)],
        page_timestamp=f"{day}T16:30+08:00",
    ))
    assert scan["complete"] is True

    corrected = {"applicability": {
        "builtin": True,
        "targets": {"CN": old},
        "target_evidence": {"CN": {
            "state": "verified", "kind": "equity", "source": "fixture/ad-hoc-closure",
            "report_date": report_day, "basis_date": day, "covered_through": day,
            "sessions": [old],
        }},
    }}
    host.tick(f"{day}T22:00:00")
    probe = host.skill("probe", board(f"{day}T22:01:00", page, rows) | corrected)
    assert probe["scan_required"] is True
    assert host.skill("board", board(f"{day}T22:02:00", page, rows) | corrected)[
        "candidates"
    ] == []
    cutoff = visual_export_command(
        host, f"{day}T22:02:30+08:00", day=report_day,
        launched_at=f"{day}T16:00+08:00",
    )
    saved = host.run_offline(cutoff, capture_output=True, text=True, timeout=10)
    assert saved.returncode == 0, saved.stderr
    reprojected = json.loads(saved.stdout)["classes"][name]
    assert reprojected["raw_complete"] and not reprojected["complete"]
    assert reprojected["members"] == []
    assert [row["instrument_id"] for row in reprojected["stale_members"]] == [
        "old-CN",
    ]
    host.tick(f"{day}T23:00:00")
    rows[0]["version"] = "corrected-v2"
    assert host.skill("board", board(f"{day}T23:03:00", page, rows) | corrected)[
        "candidates"
    ] == [name]
    current = member("corrected-CN", market="CN", data_date=old)
    scan = host.skill("members", membership(
        name, f"{day}T23:03:30", [current], complete=False,
        page_timestamp=f"{day}T16:40+08:00",
    ))
    assert scan["complete"] is False
    assert [row["instrument_id"] for row in scan["members"]] == ["corrected-CN"]

    export = host.run_offline(visual_export_command(
        host, f"{day}T23:04+08:00", day=report_day, launched_at=f"{day}T16:00+08:00",
    ), capture_output=True, text=True, timeout=10)
    assert export.returncode == 0, export.stderr
    evidence = json.loads(export.stdout)["classes"][name]
    assert evidence["complete"] is False
    assert [row["instrument_id"] for row in evidence["members"]] == ["corrected-CN"]

    scan = host.skill("members", membership(
        name, f"{day}T23:05:00", [current], page_timestamp=f"{day}T16:40+08:00",
    ))
    assert scan["complete"] is True


@pytest.mark.parametrize("case", ["new-version", "same-page-date", "prior-members"])
def test_lagging_composite_new_launch_same_page_correction_and_prior_member_changes(
    host, case,
):
    before, old, day = "2026-12-06", "2026-12-07", "2026-12-08"
    name, page = "老登资产代表", f"{day}T17:40+08:00"
    scope = {"applicability": {"builtin": True}}
    if case == "prior-members":
        tick_visible_wechat(host, f"{day}T08:00:00")
        prior = membership(
            name, f"{day}T15:15:00",
            [member("600566.SH", market="CN", data_date=old, strength=80)],
            page_timestamp=f"{old}T16:30+08:00", member_targets={"CN": old},
        )
        seed_layer1_history(host, day, board(
            f"{day}T15:14:00", f"{day}T09:30+08:00",
            [group(name, market=None, data_date=before)],
        ) | {"page_evidence": "fixture/history", "hourly_comparison_members": [prior]})

    host.tick(f"{day}T16:00:00")
    first = group(name, market=None, data_date=before, indicator=None)
    baseline = [first]
    if case == "new-version":
        baseline.append(group("已知版本", market=None, data_date=old,
                              indicator=None, version="v0"))
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00", baseline,
    ) | scope)

    host.tick(f"{day}T21:00:00")
    if case == "new-version":
        rows = [
            first | {"row_date": old, "version": "v1"},
            baseline[1] | {"version": "v1"},
        ]
        result = host.skill("board", board(f"{day}T21:01:00", page, rows) | scope)
        assert result["candidates"] == [name, "已知版本"]
        return

    row_date = before if case == "same-page-date" else old
    result = host.skill("board", board(
        f"{day}T21:01:00", page, [first | {"row_date": row_date, "indicator": "green"}],
    ) | scope)
    assert result["candidates"] == [name]
    scan = host.skill("members", membership(
        name, f"{day}T21:02:00",
        [member("600566.SH", market="CN", data_date=day, strength=90)],
        page_timestamp=f"{day}T16:30+08:00",
    ))
    assert scan["complete"] is True
    if case == "prior-members":
        assert scan["changes"] == [
            {"instrument_id": "600566.SH", "kind": "changed", "fields": ["strength"]},
        ]
        return

    host.tick(f"{day}T22:00:00")
    corrected = board(f"{day}T22:01:00", page, [first | {"row_date": old}]) | scope
    assert host.skill("probe", corrected)["scan_required"] is True
    assert host.skill("board", corrected)["candidates"] == [name]


def test_mixed_holiday_current_composite_rejects_prior_day_component_page(host):
    name = "跨市场综合类"
    us_day, cn_day = "2026-11-25", "2026-11-26"
    scope = {"applicability": {"builtin": True}}
    host.tick(f"{cn_day}T16:00:00")
    host.skill("board", board(
        f"{cn_day}T16:01:00", f"{cn_day}T09:10+08:00",
        [group(name, market=None, data_date=us_day, indicator=None)],
    ) | scope)
    host.tick(f"{cn_day}T21:00:00")
    result = host.skill("board", board(
        f"{cn_day}T21:01:00", f"{cn_day}T17:40+08:00",
        [group(name, market=None, data_date=cn_day)],
    ) | scope)
    assert result["publishable_classes"] == result["candidates"] == [name]

    scan = membership(
        name, f"{cn_day}T21:02:00",
        [member("US-current", market="US", data_date=us_day)],
    )
    rejected = host.skill("members", scan | {"page_timestamp": f"{us_day}T17:40+08:00"})
    assert rejected["status"] == "version_unverified" and rejected["complete"] is False
    accepted = host.skill("members", scan | {"page_timestamp": f"{cn_day}T16:30+08:00"})
    assert accepted["complete"] is True

    report_day = "2026-11-27"
    path = visual_pool(host, visual_launch(host, report_day), report_day)
    pool = read_pool_fixture(path)
    pool["member_observations"][0]["page_timestamp"] = f"{us_day}T17:40+08:00"
    pool_input = isolated_legacy_pool(host, pool)
    replay = host.run_offline(visual_export_command(
        host, f"{cn_day}T21:10+08:00", day=report_day,
        launched_at=f"{cn_day}T16:00+08:00", pool_input=pool_input,
    ), capture_output=True, text=True, timeout=10)
    assert replay.returncode != 0
    assert "invalid visual member scan scope" in replay.stderr


def test_composite_with_explicit_unknown_cn_rejects_cn_member_in_live_and_export(host):
    day, report_day = "2026-12-08", "2026-12-09"
    name = "跨市场综合类"
    scope = {"applicability": {
        "builtin": True,
        "target_evidence": {"CN": {"state": "unknown"}},
    }}
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00",
        [group(name, market=None, data_date="2026-12-07", indicator=None)],
    ) | scope)
    host.tick(f"{day}T21:00:00")
    assert host.skill("board", board(
        f"{day}T21:01:00", f"{day}T17:40+08:00",
        [group(name, market=None, data_date=day)],
    ) | scope)["candidates"] == [name]

    scan = host.skill("members", membership(
        name, f"{day}T21:02:00",
        [member("CN-unknown", market="CN", data_date=day),
         member("HK-current", market="HK", data_date=day)],
        page_timestamp=f"{day}T16:30+08:00",
    ))
    assert scan["complete"] is True
    assert [row["instrument_id"] for row in scan["members"]] == ["HK-current"]
    assert [
        (row["instrument_id"], row["status"], row["applicable"])
        for row in scan["missing_date_proof_members"]
    ] == [("CN-unknown", "missing_date_proof", False)]
    assert scan["stale_members"] == []

    export = host.run_offline(visual_export_command(
        host, f"{day}T21:10+08:00", day=report_day, launched_at=f"{day}T16:00+08:00",
    ), capture_output=True, text=True, timeout=10)
    assert export.returncode == 0, export.stderr
    exported = json.loads(export.stdout)["classes"][name]
    assert exported["complete"] is True
    assert [row["instrument_id"] for row in exported["members"]] == ["HK-current"]
    assert [
        (row["instrument_id"], row["status"], row["applicable"])
        for row in exported["missing_date_proof_members"]
    ] == [("CN-unknown", "missing_date_proof", False)]
    assert exported["stale_members"] == []


@pytest.mark.parametrize("complete", [True, False])
def test_export_marks_composite_pending_rescan_immediately_after_calendar_override_board(  # noqa: E501
    host, complete,
):
    old, day, report_day = "2026-12-07", "2026-12-08", "2026-12-09"
    name, page = "老登资产代表", f"{day}T17:40+08:00"
    rows = [group(name, market=None, data_date=day)]
    scope = {"applicability": {"builtin": True}}
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00", [rows[0] | {"row_date": old}],
    ) | scope)
    host.tick(f"{day}T21:00:00")
    assert host.skill("board", board(f"{day}T21:01:00", page, rows) | scope)[
        "candidates"
    ] == [name]
    assert host.skill("members", membership(
        name, f"{day}T21:02:00", [member("old-CN", market="CN", data_date=day)],
        page_timestamp=f"{day}T16:30+08:00",
    ))["complete"] is True

    corrected = {"applicability": {
        "builtin": True,
        "targets": {"CN": old},
        "target_evidence": {"CN": {
            "state": "verified", "kind": "equity", "source": "fixture/ad-hoc-closure",
            "report_date": report_day, "basis_date": day, "covered_through": day,
            "sessions": [old],
        }},
    }}
    host.tick(f"{day}T22:00:00")
    replacement = board(f"{day}T22:02:00", page, rows, complete=complete)
    host.skill("board", replacement | corrected | {"header_count": len(rows)})
    export = host.run_offline(visual_export_command(
        host, f"{day}T22:02:30+08:00", day=report_day,
        launched_at=f"{day}T16:00+08:00",
    ), capture_output=True, text=True, timeout=10)
    assert export.returncode == 0, export.stderr
    evidence = json.loads(export.stdout)["classes"][name]
    assert evidence["complete"] is False
    assert evidence["status"] == "pending_rescan"
    assert evidence["pending_rescan"] is True


@pytest.mark.parametrize("case", ["us-pool", "us-startup", "composite"])
def test_replay_rejects_pre_watermark_us_and_pre_1500_composite_same_day_timestamps(
    host, case,
):
    day, old, report_day = "2026-12-08", "2026-12-07", "2026-12-09"
    name = "跨市场综合类" if case == "composite" else "美股"
    market = None if case == "composite" else "US"
    scope = {"applicability": {"builtin": True}}
    stale_row = group(name, market=market, data_date=old, indicator=None)
    if case == "us-startup":
        tick_visible_wechat(host, f"{day}T08:00:00")
        seed_layer1_history(host, day, board(
            f"{day}T15:14:00", f"{day}T15:00+08:00", [stale_row],
        ) | {"page_evidence": "fixture/startup-screen"})

    host.tick(f"{day}T16:00:00")
    if case != "us-startup":
        host.skill("board", board(
            f"{day}T16:01:00", f"{day}T09:10+08:00", [stale_row],
        ) | scope)
    if case == "us-pool":
        host.tick(f"{day}T17:00:00")
        partial = host.skill("board", board(
            f"{day}T17:01:00", f"{day}T16:40+08:00", [stale_row], complete=False,
        ) | scope)
        assert partial["status"] == "partial"

    host.tick(f"{day}T21:00:00")
    assert host.skill("board", board(
        f"{day}T21:01:00", f"{day}T17:40+08:00",
        [group(name, market=market, data_date=day)],
    ) | scope)["candidates"] == [name]
    scan = host.skill("members", membership(
        name, f"{day}T21:02:00", [
            member("ABC", market="CN" if case == "composite" else "US", data_date=day),
        ],
        page_timestamp=f"{day}T18:00+08:00",
    ))
    assert scan["complete"] is True

    command = visual_export_command(
        host, f"{day}T21:10+08:00", day=report_day, launched_at=f"{day}T16:00+08:00",
    )
    original = host.run_offline(command, capture_output=True, text=True, timeout=10)
    assert original.returncode == 0, original.stderr
    path = visual_pool(host, visual_launch(host, report_day), report_day)
    pool = read_pool_fixture(path)
    archived, = pool["member_observations"]
    invalid = "09:00" if case == "composite" else "10:00"
    archived["page_timestamp"] = f"{day}T{invalid}+08:00"
    if case == "us-pool":
        # Replay must recover the 16:40 bound from board records independently.
        archived.pop("stale_watermark", None)
    replay = isolated_legacy_pool(host, pool)
    command[command.index("--input") + 1] = str(replay)
    rejected = host.run_offline(command, capture_output=True, text=True, timeout=10)
    if case == "composite":
        assert rejected.returncode == 0, rejected.stderr
        [reading] = json.loads(rejected.stdout)["member_observations"]
        [missing] = reading["missing_date_proof_members"]
        assert missing["calendar_invalidation_reason"] == "close_floor_not_met"
        assert reading["members"] == []
    else:
        assert rejected.returncode != 0
        assert "invalid visual member scan scope" in rejected.stderr


def test_prior_members_preserves_board_only_composite_change_detection(host):
    old, day = "2026-12-07", "2026-12-08"
    name = "综合类"
    old_row = group(name, market=None, data_date=old, indicator=None)
    tick_visible_wechat(host, f"{day}T08:00:00")
    prior = membership(
        name, f"{day}T15:15:00",
        [member("ABC", market="US", data_date=old, strength=80)],
        member_targets={"BOARD": old}, page_timestamp=f"{old}T16:30+08:00",
    )
    seed_layer1_history(host, day, board(
        f"{day}T15:14:00", f"{day}T09:10+08:00", [old_row],
    ) | {"page_evidence": "fixture/history", "hourly_comparison_members": [prior]})

    host.tick(f"{day}T16:00:00")
    host.skill("board", board(f"{day}T16:01:00", f"{day}T09:10+08:00", [old_row]))
    host.tick(f"{day}T21:00:00")
    assert host.skill("board", board(
        f"{day}T21:01:00", f"{day}T17:40+08:00",
        [group(name, market=None, data_date=day)],
    ))["candidates"] == [name]
    scan = host.skill("members", membership(
        name, f"{day}T21:02:00",
        [member("ABC", market="US", data_date=day, strength=90)],
        page_timestamp=f"{day}T16:30+08:00",
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [
        {"instrument_id": "ABC", "kind": "changed", "fields": ["strength"]},
    ]


def test_observation_only_board_does_not_restore_calendar_superseded_scan(host):
    old, day, report_day = "2026-12-07", "2026-12-08", "2026-12-09"
    name, page = "老登资产代表", f"{day}T17:40+08:00"
    rows = [group(name, market=None, data_date=day)]
    builtin = {"applicability": {"builtin": True}}
    corrected = {"applicability": {
        "builtin": True,
        "targets": {"CN": old},
        "target_evidence": {"CN": {
            "state": "verified", "kind": "equity", "source": "fixture/ad-hoc-closure",
            "report_date": report_day, "basis_date": day, "covered_through": day,
            "sessions": [old],
        }},
    }}

    def evidence(cutoff):
        result = host.run_offline(visual_export_command(
            host, cutoff, day=report_day, launched_at=f"{day}T16:00+08:00",
        ), capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["classes"][name]

    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00",
        [rows[0] | {"row_date": old, "indicator": None}],
    ) | builtin)
    host.tick(f"{day}T20:00:00")
    assert host.skill("board", board(f"{day}T20:01:00", page, rows) | builtin)[
        "candidates"
    ] == [name]
    assert host.skill("members", membership(
        name, f"{day}T20:02:00", [member("old-CN", market="CN", data_date=day)],
        page_timestamp=f"{day}T16:30+08:00",
    ))["complete"] is True

    host.tick(f"{day}T21:00:00")
    host.skill("board", board(f"{day}T21:02:00", page, rows) | corrected)
    assert evidence(f"{day}T21:02:30+08:00")["status"] == "pending_rescan"

    # Use adjacent slots so the probe runs after the observation-only board.
    host.tick(f"{day}T22:00:00")
    observation = board(f"{day}T22:01:00", page, rows)
    del observation["applicability"]
    assert host.skill("board", observation)["candidates"] == []
    replay = evidence(f"{day}T22:01:30+08:00")
    assert replay["status"] == "pending_rescan"
    assert replay["complete"] is False and replay["pending_rescan"] is True

    host.tick(f"{day}T23:00:00")
    probe = host.skill("probe", observation | {"observed_at": f"{day}T23:05:00+08:00"})
    assert probe["status"] == "unchanged" and probe["scan_required"] is False
    rows[0]["version"] = "corrected-v2"
    assert host.skill("board", board(f"{day}T23:06:00", page, rows) | corrected)[
        "candidates"
    ] == [name]
    assert host.skill("members", membership(
        name, f"{day}T23:07:00", [member("new-CN", market="CN", data_date=old)],
        page_timestamp=f"{day}T16:30+08:00",
    ))["complete"] is True

    host.tick(f"{report_day}T00:00:00")
    later = observation | {"observed_at": f"{report_day}T00:01:00+08:00"}
    assert host.skill("board", later)["candidates"] == []
    replay = evidence(f"{report_day}T00:01:30+08:00")
    assert replay["complete"] is True
    assert [row["instrument_id"] for row in replay["members"]] == ["new-CN"]


@pytest.mark.parametrize("declaration", ["unknown", "target-only", "evidence-only"])
def test_board_plus_explicit_unknown_cn_does_not_fall_back_to_board_date(
    host, declaration,
):
    day, report_day = "2026-12-08", "2026-12-09"
    name = "综合类"
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00",
        [group(name, market=None, data_date="2026-12-07", indicator=None)],
    ))
    host.tick(f"{day}T21:00:00")
    supplied = board(
        f"{day}T21:01:00", f"{day}T17:40+08:00",
        [group(name, market=None, data_date=day)],
    )
    applicability = supplied["applicability"]
    if declaration != "evidence-only":
        applicability["targets"]["CN"] = None
    if declaration != "target-only":
        applicability["target_evidence"]["CN"] = {"state": "unknown"}
    assert host.skill("board", supplied)["candidates"] == [name]
    scan = host.skill("members", membership(
        name, f"{day}T21:02:00", [member("CN-unknown", market="CN", data_date=day)],
        page_timestamp=f"{day}T16:30+08:00",
    ))

    def assert_missing_proof(evidence):
        assert evidence["complete"] is True
        assert evidence["members"] == []
        assert evidence["stale_members"] == []
        assert [
            (row["instrument_id"], row["status"], row["applicable"])
            for row in evidence["missing_date_proof_members"]
        ] == [("CN-unknown", "missing_date_proof", False)]

    assert_missing_proof(scan)
    export = host.run_offline(visual_export_command(
        host, f"{day}T21:10+08:00", day=report_day, launched_at=f"{day}T16:00+08:00",
    ), capture_output=True, text=True, timeout=10)
    assert export.returncode == 0, export.stderr
    assert_missing_proof(json.loads(export.stdout)["classes"][name])


@pytest.mark.parametrize(
    "market", ["US", None], ids=["legacy-us", "explicit-composite"],
)
def test_replay_accepts_legacy_base_us_member_record_without_market_key(host, market):
    old, day, report_day = "2026-12-06", "2026-12-07", "2026-12-08"
    name = "美股" if market else "综合类"
    scope = {"applicability": {"builtin": True}}
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T08:10+08:00",
        [group(name, market=market, data_date=old, indicator=None)],
    ) | scope)
    host.tick(f"{day}T17:00:00")
    assert host.skill("board", board(
        f"{day}T17:01:00", f"{day}T09:10+08:00",
        [group(name, market=market, data_date=day)],
    ) | scope)["candidates"] == [name]
    clock = "09:10" if market else "16:30"
    assert host.skill("members", membership(
        name, f"{day}T17:02:00", [member("US-current", market="US", data_date=day)],
        page_timestamp=f"{day}T{clock}+08:00",
    ))["complete"] is True

    path = visual_pool(host, visual_launch(host, report_day), report_day)
    pool = read_pool_fixture(path)
    archived, = pool["member_observations"]
    if market:
        for field in ("market", "stale_watermark", "member_targets"):
            archived.pop(field, None)
        for observed_board in pool["board_observations"]:
            observed_board.pop("member_targets", None)
    else:
        assert "market" in archived and archived["market"] is None
        archived["page_timestamp"] = f"{day}T09:00+08:00"
        archived["members"][0]["market"] = "CN"
    pool_input = isolated_legacy_pool(host, pool)

    result = host.run_offline(visual_export_command(
        host, f"{day}T17:05+08:00", day=report_day, launched_at=f"{day}T16:00+08:00",
        pool_input=pool_input,
    ), capture_output=True, text=True, timeout=10)
    if market:
        assert result.returncode == 0, result.stderr
        scan = json.loads(result.stdout)["classes"][name]
        assert scan["complete"] is True
        assert [row["instrument_id"] for row in scan["members"]] == ["US-current"]
    else:
        assert result.returncode == 0, result.stderr
        [reading] = json.loads(result.stdout)["member_observations"]
        [missing] = reading["missing_date_proof_members"]
        assert missing["calendar_invalidation_reason"] == "close_floor_not_met"
        assert reading["members"] == []


def test_sole_unknown_market_revokes_completed_composite_scan_in_export(host):
    day, report_day = "2026-12-08", "2026-12-09"
    name, page = "综合类", f"{day}T17:40+08:00"
    rows = [group(name, market=None, data_date=day)]
    known = {"applicability": {
        "targets": {"CN": day},
        "target_evidence": {"CN": {
            "state": "verified", "kind": "equity", "report_date": report_day,
            "basis_date": day, "covered_through": day, "sessions": [day],
            "source": "fixture/cn-equity-calendar",
        }},
    }}
    unknown = {"applicability": {
        "targets": {"CN": None}, "target_evidence": {"CN": {"state": "unknown"}},
    }}

    def export(clock, *, cutoff_day=day, pool_input=None):
        return host.run_offline(visual_export_command(
            host, f"{cutoff_day}T{clock}+08:00", day=report_day,
            launched_at=f"{day}T16:00+08:00", pool_input=pool_input,
        ), capture_output=True, text=True, timeout=10)

    def assert_pending(clock, *, cutoff_day=day):
        result = export(clock, cutoff_day=cutoff_day)
        assert result.returncode == 0, result.stderr
        scan = json.loads(result.stdout)["classes"][name]
        assert scan["status"] == "pending_rescan"
        assert scan["complete"] is False
        assert scan["pending_rescan"] is True

    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00",
        [rows[0] | {"row_date": "2026-12-07", "indicator": None}],
    ) | known)
    host.tick(f"{day}T21:00:00")
    assert host.skill("board", board(f"{day}T21:01:00", page, rows) | known)[
        "candidates"
    ] == [name]
    assert host.skill("members", membership(
        name, f"{day}T21:02:00", [member("CN-current", market="CN", data_date=day)],
        page_timestamp=f"{day}T16:30+08:00",
    ))["complete"] is True

    host.tick(f"{day}T22:00:00")
    assert host.skill("board", board(f"{day}T22:02:00", page, rows) | unknown)[
        "candidates"
    ] == []
    assert_pending("22:03")

    host.tick(f"{day}T23:00:00")
    observation_only = board(f"{day}T23:01:00", page, rows)
    del observation_only["applicability"]
    assert host.skill("board", observation_only)["candidates"] == []
    assert_pending("23:02")

    host.tick(f"{report_day}T00:00:00")
    missing_market = dict(rows[0])
    del missing_market["market"]
    untyped_obs = board(f"{report_day}T00:01:00", page, [missing_market])
    del untyped_obs["applicability"]
    result = host.skill("board", untyped_obs)
    assert result["publishable_classes"] == result["candidates"] == []
    assert_pending("00:02", cutoff_day=report_day)
    earlier = export("21:05")
    assert earlier.returncode == 0, earlier.stderr
    assert json.loads(earlier.stdout)["classes"][name]["complete"] is True

    path = visual_pool(host, visual_launch(host, report_day), report_day)
    pool = read_pool_fixture(path)
    [scan] = pool["member_observations"]
    scan["member_targets"] = {"CN": None}
    replay = isolated_legacy_pool(host, pool)
    tamper_committed_pool_record(
        path, lambda entry: entry["kind"] == "member_observations",
        lambda record: record.update(member_targets={"CN": None}),
    )
    rejected = export("23:02")
    assert rejected.returncode != 0
    assert "committed capture needs verification" in rejected.stderr
    isolated = export("23:02", pool_input=replay)
    assert isolated.returncode == 0, isolated.stderr
    [scan] = json.loads(isolated.stdout)["member_observations"]
    assert scan["members"] == []
    [missing] = scan["missing_date_proof_members"]
    assert missing["instrument_id"] == "CN-current" and not missing["calendar_verified"]


def test_earlier_cutoff_export_accepts_later_legacy_us_member_record(host):
    day, report_day = "2026-12-07", "2026-12-08"
    name = "美股"
    scope = {"applicability": {"builtin": True}}
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T08:10+08:00",
        [group("港股", market="HK", data_date=day)],
    ) | scope)
    host.tick(f"{day}T17:00:00")
    assert host.skill("board", board(
        f"{day}T17:01:00", f"{day}T09:10+08:00",
        [group(name, market="US", data_date=day)],
    ) | scope)["candidates"] == [name]
    assert host.skill("members", membership(
        name, f"{day}T17:02:00", [member("US-current", market="US", data_date=day)],
        page_timestamp=f"{day}T09:10+08:00",
    ))["complete"] is True

    path = visual_pool(host, visual_launch(host, report_day), report_day)
    pool = read_pool_fixture(path)
    [scan] = pool["member_observations"]
    for field in ("market", "stale_watermark", "member_targets"):
        scan.pop(field, None)
    for recorded_board in pool["board_observations"]:
        recorded_board.pop("member_targets", None)
    pool_input = isolated_legacy_pool(host, pool)

    def export(clock):
        result = host.run_offline(visual_export_command(
            host, f"{day}T{clock}+08:00", day=report_day,
            launched_at=f"{day}T16:00+08:00", pool_input=pool_input,
        ), capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    earlier = export("16:10")
    assert earlier["board"]["observed_at"] == f"{day}T16:01:00+08:00"
    assert [row["market"] for row in earlier["board"]["rows"]] == ["HK"]
    assert earlier["classes"] == {}

    later = export("17:03")
    assert later["board"]["observed_at"] == f"{day}T17:01:00+08:00"
    assert later["classes"][name]["complete"] is True
    assert [row["instrument_id"] for row in later["classes"][name]["members"]] == [
        "US-current",
    ]


def test_probe_requests_board_scan_on_explicit_calendar_withdrawal(host):
    day, report_day = "2026-12-08", "2026-12-09"
    name, page = "综合类", f"{day}T17:40+08:00"
    rows = [group(name, market=None, data_date=day)]
    known = {"applicability": {
        "targets": {"CN": day},
        "target_evidence": {"CN": {
            "state": "verified", "kind": "equity", "report_date": report_day,
            "basis_date": day, "covered_through": day, "sessions": [day],
            "source": "fixture/cn-equity-calendar",
        }},
    }}
    withdrawn = {"applicability": {
        "targets": {"CN": None}, "target_evidence": {"CN": {"state": "unknown"}},
    }}
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00",
        [rows[0] | {"row_date": "2026-12-07", "indicator": None}],
    ) | known)
    host.tick(f"{day}T19:00:00")
    assert host.skill("board", board(f"{day}T19:01:00", page, rows) | known)[
        "candidates"
    ] == [name]
    assert host.skill("members", membership(
        name, f"{day}T19:02:00", [member("CN-current", market="CN", data_date=day)],
        page_timestamp=f"{day}T16:30+08:00",
    ))["complete"] is True

    host.tick(f"{day}T20:00:00")
    identical = host.skill("probe", board(f"{day}T20:01:00", page, rows) | known)
    assert identical["status"] == "unchanged" and identical["scan_required"] is False

    host.tick(f"{day}T21:00:00")
    observation_only = board(f"{day}T21:01:00", page, rows)
    del observation_only["applicability"]
    omitted = host.skill("probe", observation_only)
    assert omitted["status"] == "unchanged" and omitted["scan_required"] is False

    host.tick(f"{day}T22:00:00")
    probe = host.skill("probe", board(f"{day}T22:01:00", page, rows) | withdrawn)
    assert probe["scan_required"] is True
    assert probe["reason"] == "publishable_classes_changed"
    assert host.skill("board", board(f"{day}T22:02:00", page, rows) | withdrawn)[
        "candidates"
    ] == []

    export = host.run_offline(visual_export_command(
        host, f"{day}T22:03+08:00", day=report_day, launched_at=f"{day}T16:00+08:00",
    ), capture_output=True, text=True, timeout=10)
    assert export.returncode == 0, export.stderr
    scan = json.loads(export.stdout)["classes"][name]
    assert scan["status"] == "pending_rescan"
    assert scan["complete"] is False and scan["pending_rescan"] is True


@pytest.mark.parametrize("change", ["withdraw", "override"])
def test_probe_and_board_handle_calendar_change_after_class_version_page_advance(
    host, change,
):
    old, day, report_day = "2026-12-07", "2026-12-08", "2026-12-09"
    name, page = "综合类", f"{day}T19:40+08:00"

    def applicability(cn_target):
        targets = {"CN": cn_target}
        if change == "override":
            targets["HK"] = day
        evidence = {
            market: {
                "state": "verified", "kind": "equity", "report_date": report_day,
                "basis_date": day, "covered_through": day, "sessions": [target],
                "source": f"fixture/{market}-equity-calendar",
            } if target is not None else {"state": "unknown"}
            for market, target in targets.items()
        }
        return {"applicability": {"targets": targets, "target_evidence": evidence}}

    def exported_scan(clock):
        result = host.run_offline(visual_export_command(
            host, f"{day}T{clock}+08:00", day=report_day,
            launched_at=f"{day}T16:00+08:00",
        ), capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["classes"][name]

    known = applicability(day)
    rows = [group(name, market=None, data_date=day, version="v2")]
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00",
        [group(name, market=None, data_date=old, version="v1", indicator=None)],
    ) | known)
    host.tick(f"{day}T18:00:00")
    assert host.skill("board", board(
        f"{day}T18:01:00", f"{day}T17:40+08:00", rows,
    ) | known)["candidates"] == [name]
    assert host.skill("members", membership(
        name, f"{day}T18:02:00", [member("old-CN", market="CN", data_date=day)],
        page_timestamp=f"{day}T16:30+08:00",
    ))["complete"] is True

    host.tick(f"{day}T19:00:00")
    advance = host.skill("board", board(f"{day}T19:41:00", page, rows) | known)
    assert advance["candidates"] == []
    assert exported_scan("19:42")["complete"] is True

    host.tick(f"{day}T20:00:00")
    identical = host.skill("probe", board(f"{day}T20:01:00", page, rows) | known)
    assert identical["status"] == "unchanged" and identical["scan_required"] is False

    host.tick(f"{day}T21:00:00")
    observation_only = board(f"{day}T21:01:00", page, rows)
    del observation_only["applicability"]
    omitted = host.skill("probe", observation_only)
    assert omitted["status"] == "unchanged" and omitted["scan_required"] is False

    corrected = applicability(None if change == "withdraw" else old)
    host.tick(f"{day}T22:00:00")
    probe = host.skill("probe", board(f"{day}T22:01:00", page, rows) | corrected)
    assert probe["scan_required"] is True
    assert probe["reason"] == "publishable_classes_changed"
    corrected_board = host.skill(
        "board", board(f"{day}T22:02:00", page, rows) | corrected,
    )
    if change == "withdraw":
        assert corrected_board["candidates"] == []
        scan = exported_scan("22:03")
        assert scan["status"] == "pending_rescan"
        assert scan["complete"] is False and scan["pending_rescan"] is True
    else:
        assert corrected_board["candidates"] == []
        projected = exported_scan("22:02:30")
        assert projected["raw_complete"] and not projected["complete"]
        assert [row["instrument_id"] for row in projected["stale_members"]] == [
            "old-CN",
        ]
        host.tick(f"{day}T23:00:00")
        rows[0]["version"] = "corrected-v3"
        assert host.skill("board", board(f"{day}T23:02:00", page, rows) | corrected)[
            "candidates"
        ] == [name]
        replacement = host.skill("members", membership(
            name, f"{day}T23:03:00",
            [member("new-CN", market="CN", data_date=old),
             member("new-HK", market="HK", data_date=day)],
            page_timestamp=f"{day}T19:50+08:00",
        ))
        assert replacement["complete"] is True
        scan = exported_scan("23:04")
        assert scan["complete"] is True
        members = scan["members"]
        assert [(row["instrument_id"], row["data_date"]) for row in members] == [
            ("new-CN", old), ("new-HK", day),
        ]


@pytest.mark.parametrize("scenario", ["roster", "same-page"])
def test_hourly_visual_gates_drilldown_by_parent_temperature_and_preserves_early_lagging_warm(  # noqa: E501
    host,
    scenario,
):
    day, report_day, prior = "2026-12-08", "2026-12-09", "2026-12-07"
    name = "老登资产代表"
    page = f"{day}T17:40+08:00"
    applicability = {"applicability": {"builtin": True}}

    def read(action, clock, rows, *, stamp=page):
        return host.skill(action, board(f"{day}T{clock}", stamp, rows) | applicability)

    def acquisition(clock):
        exported = host.run_offline(
            visual_export_command(
                host,
                f"{day}T{clock}+08:00",
                day=report_day,
                launched_at=f"{day}T16:00+08:00",
            ),
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert exported.returncode == 0, exported.stderr
        return json.loads(exported.stdout)["board_acquisition"]

    warm = group(name, market=None, data_date=prior, strength=83, temperature="温")
    host.tick(f"{day}T16:00:00")
    read(
        "board",
        "16:01:00",
        [warm | {"indicator": None, "version": "v1"}],
        stamp=f"{day}T09:10+08:00",
    )
    host.tick(f"{day}T19:00:00")
    if scenario == "roster":
        rows = [
            warm,
            group(
                "股指期权", market="CN", strength=83, data_date=day, temperature="平"
            ),
            group("港股", market="HK", strength=20, data_date=day, temperature="平"),
            group("香港ETF", market="HK", strength=17, data_date=day, temperature="凉"),
        ]
        result = read("board", "19:01:00", rows)
        assert result["candidates"] == [name, "香港ETF"]
        assert result["publishable_classes"] == ["股指期权", "港股", "香港ETF"]
        snapshot = acquisition("19:10")
        assert snapshot["temperature_schema"] == 1
        assert {row["name"]: row["temperature"] for row in snapshot["rows"]} == {
            name: "温",
            "股指期权": "平",
            "港股": "平",
            "香港ETF": "凉",
        }

        host.tick(f"{day}T20:00:00")
        missing = group("缺温度大类", market="CN", strength=89, data_date=day)
        result = read("board", "20:01:00", [*rows, missing])
        assert "缺温度大类" not in result["candidates"]
        assert "缺温度大类" in result["publishable_classes"]
        assert "temperature_schema" not in acquisition("20:05")
        return

    warm.update(indicator=None, version="v2")
    assert read("board", "19:01:00", [warm])["candidates"] == [name]
    host.tick(f"{day}T20:00:00")
    flat = warm | {"temperature": "平"}
    assert read("probe", "20:01:00", [flat])["scan_required"] is True
    assert read("board", "20:02:00", [flat])["candidates"] == []
    [parent] = acquisition("20:05")["rows"]
    assert parent["temperature"] == "平"

    host.tick(f"{day}T21:00:00")
    same_page_warm = flat | {"temperature": "温"}
    result = read("probe", "21:01:00", [same_page_warm])
    assert result["scan_required"] is True and result["reason"] == "board_head_changed"
    assert read("board", "21:02:00", [same_page_warm])["candidates"] == [name]


@pytest.mark.parametrize("scenario", ["round-trip", "probe"])
def test_hourly_explicit_unreadable_temperature_is_distinct_from_legacy(host, scenario):
    from test_hourly_collection import control

    from trend_v3.paper_evidence import parent_class_entry_gap

    day, report_day = "2026-12-01", "2026-12-02"
    page = f"{day}T15:30+08:00"
    legacy = group("读不到温度", strength=83, data_date=day)
    unreadable = legacy | {"temperature": None}
    host.tick(f"{day}T16:00:00")
    baseline = board(
        f"{day}T16:01:00",
        page,
        [
            legacy if scenario == "probe" else unreadable,
        ],
    )
    host.skill("board", baseline)
    if scenario == "probe":
        host.tick(f"{day}T17:00:00")
        result = host.skill("probe", board(f"{day}T17:01:00", page, [unreadable]))
        assert (
            result["scan_required"] is True and result["reason"] == "board_head_changed"
        )
        return

    acquisition = export_review_visual_evidence(host)["board_acquisition"]
    [row] = acquisition["rows"]
    assert "temperature" in row and row["temperature"] is None
    assert acquisition["temperature_schema"] == 1
    cutoff = f"{report_day}T08:30:00+08:00"
    accepted = control().fresh_board(
        acquisition,
        report_day,
        visual_launch(host),
        f"{day}T16:00+08:00",
        cutoff,
    )
    assert accepted["status"] == "complete"
    assert accepted["temperature_schema"] == 1
    assert accepted["rows"] == [
        {
            field: row[field] for field in
            ("name", "strength", "row_date", "temperature", "market", "indicator")
        }
    ]
    report = {
        "selection_mode": "threshold-v1",
        "date": report_day,
        "cutoff": cutoff,
        "board_version": accepted["board_version"],
        "collection": baseline["applicability"]
        | {
            "parent_board": {
                "state": "verified",
                "source": "fixture board",
                "version": accepted["board_version"],
                "groups": accepted["rows"],
                "observed_at": accepted["observed_at"],
                "temperature_schema": accepted["temperature_schema"],
            }
        },
    }
    gap = parent_class_entry_gap(
        report,
        {
            "group": row["name"],
            "direction": "long",
            "market": "BOARD",
            "target_day": day,
        },
    )
    assert gap == "parent_class_temperature_unverified"


@pytest.mark.parametrize("retain_visual_state", [False, True])
def test_exported_us_board_rebuilds_startup_watermark_next_launch(
    host, retain_visual_state
):
    day, first_report, prior = "2026-12-08", "2026-12-08", "2026-12-07"
    name = "美股"
    host.tick(f"{prior}T16:00:00")
    host.tick(f"{day}T15:00:00")
    host.skill(
        "board",
        board(
            f"{day}T15:32:00",
            f"{day}T15:30+08:00",
            [group(name, market="US", data_date=prior, indicator=None)],
        )
        | {"applicability": {"builtin": True}},
    )
    exported = host.run_offline(
        visual_export_command(
            host,
            f"{day}T15:35+08:00",
            day=first_report,
            launched_at=f"{prior}T16:00+08:00",
        ),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert exported.returncode == 0, exported.stderr
    acquisition = json.loads(exported.stdout)["board_acquisition"]
    host.closeout(first_report, acquisition)
    if not retain_visual_state:
        (host.root / "reports/_evidence/.hourly-visual.json").unlink()

    host.tick(f"{day}T16:00:00")
    host.tick(f"{day}T18:00:00")
    current = board(
        f"{day}T18:01:00",
        f"{day}T17:40+08:00",
        [group(name, market="US", data_date=day)],
    ) | {"applicability": {"builtin": True}}
    assert host.skill("board", current)["candidates"] == [name]
    members = membership(name, f"{day}T18:02:00", [member("ABC", data_date=day)])
    old = host.skill("members", members | {"page_timestamp": f"{day}T09:10+08:00"})
    assert old["status"] == "version_unverified" and old["complete"] is False
    current_members = host.skill(
        "members",
        members | {"page_timestamp": f"{day}T17:45+08:00"},
    )
    assert current_members["complete"] is True
    [row] = acquisition["rows"]
    assert row["market"] == "US"
    assert fixture_frame_content(host, first_report, row["source"]) == f"fixture/{name}"


@pytest.mark.parametrize(
    ("report_day", "target", "market", "bad_times", "good_time"),
    [
        ("2026-12-09", "2026-12-08", "hk_equity", ("09:10", "16:05"), "16:10"),
        ("2026-12-25", "2026-12-24", "HK", ("12:05",), "12:10"),
        ("2027-02-06", "2027-02-05", "HK", ("12:05",), "12:10"),
        ("2027-02-10", "2027-02-05", "HK", ("12:05",), "12:10"),
        ("2027-02-11", "2027-02-10", "HK", ("16:05",), "16:10"),
    ],
)
def test_hourly_enforces_hk_cash_auction_close_live_and_from_archive(
    host,
    report_day,
    target,
    market,
    bad_times,
    good_time,
):
    from trend_v3.market_calendars import builtin_applicability

    basis = (datetime.fromisoformat(report_day) - timedelta(days=1)).date().isoformat()
    older = (datetime.fromisoformat(target) - timedelta(days=1)).date().isoformat()
    name = "港股"
    proof = builtin_applicability(report_day)["target_evidence"]["HK"]
    if report_day.startswith("2027"):
        proof = {
            "state": "verified",
            "kind": "equity",
            "report_date": report_day,
            "basis_date": basis,
            "covered_through": basis,
            "sessions": [target],
            "source": "fixture verified HK calendar",
            "half_days": ["2027-02-05"],
        }
    scope = {
        "applicability": {
            "targets": {market: target},
            "target_evidence": {market: proof},
        }
    }
    host.tick(f"{basis}T16:00:00")
    host.skill(
        "board",
        board(
            f"{basis}T16:01:00",
            f"{basis}T09:10+08:00",
            [group(name, market=market, data_date=older, indicator=None)],
        )
        | scope,
    )
    host.tick(f"{basis}T21:00:00")
    current = (
        board(
            f"{basis}T21:01:00",
            f"{basis}T17:40+08:00",
            [group(name, market=market, data_date=target)],
        )
        | scope
    )
    assert host.skill("board", current)["candidates"] == [name]
    scan = membership(
        name, f"{basis}T21:02:00", [member("ABC", market=market, data_date=target)]
    )
    accepted = host.skill(
        "members", scan | {"page_timestamp": f"{target}T{good_time}+08:00"}
    )
    assert accepted["complete"] is True

    export = visual_export_command(
        host,
        f"{basis}T21:10+08:00",
        day=report_day,
        launched_at=f"{basis}T16:00+08:00",
    )
    valid = host.run_offline(export, capture_output=True, text=True, timeout=10)
    assert valid.returncode == 0, valid.stderr
    assert json.loads(valid.stdout)["classes"][name]["complete"] is True
    for hour, clock in enumerate(bad_times, 22):
        host.tick(f"{basis}T{hour}:00:00")
        version = f"early-{hour}"
        rows = [group(name, market=market, data_date=target, version=version)]
        resumed = board(f"{basis}T{hour}:01:00", current["page_timestamp"], rows)
        assert host.skill("board", resumed | scope)["candidates"] == [name]
        denied = host.skill("members", scan | {
            "observed_at": f"{basis}T{hour}:02:30+08:00",
            "page_timestamp": f"{target}T{clock}+08:00",
        })
        assert_before_market_close(denied, "ABC")
        projected = host.run_offline(
            visual_export_command(
                host, f"{basis}T{hour}:03:00+08:00", day=report_day,
                launched_at=f"{basis}T16:00+08:00",
            ),
            capture_output=True, text=True, timeout=10,
        )
        assert projected.returncode == 0, projected.stderr
        evidence = json.loads(projected.stdout)["classes"][name]
        assert_before_market_close(evidence, "ABC")


def test_probe_ignores_archived_partial_scan_after_parent_turns_flat(host):
    day, name = "2026-12-01", "A"
    page = f"{day}T17:40+08:00"
    warm = group(name, version="v2", strength=83, temperature="温")
    host.tick(f"{day}T16:00:00")
    host.skill(
        "board",
        board(
            f"{day}T16:01:00",
            f"{day}T15:30+08:00",
            [warm | {"version": "v1"}],
        ),
    )
    host.tick(f"{day}T19:00:00")
    assert host.skill("board", board(f"{day}T19:01:00", page, [warm]))[
        "candidates"
    ] == [name]
    partial = host.skill(
        "members",
        membership(
            name,
            f"{day}T19:02:00",
            [member("ABC")],
            complete=False,
        ),
    )
    assert partial["status"] == "partial" and partial["complete"] is False

    flat = warm | {"temperature": "平"}
    host.tick(f"{day}T20:00:00")
    assert (
        host.skill("board", board(f"{day}T20:01:00", page, [flat]))["candidates"] == []
    )
    host.tick(f"{day}T21:00:00")
    same_board = host.skill("probe", board(f"{day}T21:01:00", page, [flat]))
    assert same_board["status"] == "unchanged" and same_board["scan_required"] is False

    scan = export_review_visual_evidence(host)["classes"][name]
    assert scan["complete"] is False
    assert [row["instrument_id"] for row in scan["members"]] == ["ABC"]


def test_mixed_holiday_composite_does_not_drill_on_passive_rank_crossing(host):
    day, prior, name = "2026-11-26", "2026-11-25", "节日跨市场综合类"
    page = f"{day}T17:40+08:00"
    scope = {"applicability": {"builtin": True}}
    composite = group(
        name,
        market=None,
        data_date=prior,
        strength=79,
        version="v1",
        temperature="温",
        indicator=None,
    )

    def submit(action, clock, row):
        return host.skill(action, board(f"{day}T{clock}", page, [row]) | scope)

    host.tick(f"{day}T16:00:00")
    host.skill(
        "board",
        board(
            f"{day}T16:01:00",
            f"{day}T09:10+08:00",
            [composite],
        )
        | scope,
    )
    host.tick(f"{day}T19:00:00")
    assert submit("board", "19:01:00", composite)["candidates"] == []
    host.tick(f"{day}T20:00:00")
    drifted = composite | {"strength": 83}
    assert submit("probe", "20:01:00", drifted)["scan_required"] is True
    drift = submit("board", "20:02:00", drifted)
    assert drift["publishable_classes"] == [name]
    assert drift["candidates"] == []

    host.tick(f"{day}T21:00:00")
    same = submit("probe", "21:01:00", drifted)
    assert same["status"] == "unchanged" and same["scan_required"] is False
    host.tick(f"{day}T22:00:00")
    updated = drifted | {"indicator": "green"}
    assert submit("probe", "22:01:00", updated)["scan_required"] is True
    assert submit("board", "22:02:00", updated)["candidates"] == [name]


def test_yellow_parent_survives_closeout_and_blocks_post_open_broker_preflight(
    host,
    tmp_path,
):
    import test_paper_entry as paper_fixture
    from test_hourly_collection import control

    from trend_v3 import paper_evidence, paper_facts
    from trend_v3.paper_futu import FutuPaperBroker

    day, report_day, prior = "2026-12-08", "2026-12-09", "2026-12-07"
    name = "中国A股"
    page = f"{day}T17:40+08:00"
    warm = group(name, market="CN", data_date=day, strength=83, temperature="温")

    def submit(clock, stamp, row):
        return host.skill(
            "board",
            board(
                f"{day}T{clock}",
                stamp,
                [row],
            )
            | {"applicability": {"builtin": True}},
        )

    host.tick(f"{day}T16:00:00")
    submit(
        "16:01:00", f"{day}T09:10+08:00", warm | {"row_date": prior, "indicator": None}
    )
    host.tick(f"{day}T19:00:00")
    assert submit("19:01:00", page, warm)["candidates"] == [name]
    read = host.skill(
        "members",
        membership(
            name,
            f"{day}T19:02:00",
            [member("600566.SH", market="CN", data_date=day)],
            page_timestamp=f"{day}T16:30+08:00",
        ),
    )
    assert read["complete"] is True
    host.tick(f"{day}T20:00:00")
    yellow = warm | {"indicator": "flashing_yellow"}
    assert submit("20:01:00", page, yellow)["candidates"] == []

    cutoff = f"{report_day}T09:35:00+08:00"
    launch_start = f"{day}T16:00+08:00"
    exported = host.run_offline(
        visual_export_command(
            host,
            cutoff,
            day=report_day,
            launched_at=launch_start,
        ),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert exported.returncode == 0, exported.stderr
    acquisition = json.loads(exported.stdout)["board_acquisition"]
    launch = visual_launch(host, report_day)
    api = control()
    closeout = api.fresh_board(acquisition, report_day, launch, launch_start, cutoff)
    assert closeout["status"] == "complete" and closeout["temperature_schema"] == 1

    root = tmp_path / "paper-evidence"
    projection, selection, info = paper_fixture.dec8_bridge(
        root,
        [
            (
                name,
                83,
                "green",
                [
                    (
                        "600566.SH",
                        "济川药业",
                        85,
                        "热",
                        "stock",
                        ["温转热"],
                        "qualified",
                    ),
                ],
            ),
        ],
        cutoff=cutoff,
        report_day=report_day,
    )
    projection["board_version"] = closeout["board_version"]
    projection["collection"]["parent_board"] = {
        "state": "verified",
        "source": acquisition["source"],
        "observed_at": closeout["observed_at"],
        "version": closeout["board_version"],
        "temperature_schema": 1,
        "groups": closeout["rows"],
    }
    [row] = paper_facts.retained_bridge(
        projection, selection, info, root, for_paper=True
    )
    sdk = paper_fixture.BridgeOpenD()
    sdk.snapshot_time = f"{report_day} 09:36:00"
    settings = paper_fixture.paper_settings()
    settings["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    broker = FutuPaperBroker(settings, sdk=sdk)
    [result] = paper_facts.preflight_observations(
        [row],
        projection,
        selection,
        root,
        broker,
        datetime.fromisoformat(f"{report_day}T09:36:00+08:00"),
        allow_late=True,
    ).values()
    assert result.get("reason") == "parent_market_data_unverified"
    assert sdk.calls == sdk.quote_calls == []
    assert paper_evidence.parent_class_entry_gap(projection, row) == result["reason"]
    [saved] = closeout["rows"]
    assert saved["market"] == "CN" and saved["indicator"] == "flashing_yellow"
    [exported_row] = acquisition["rows"]
    assert exported_row["indicator"] == "flashing_yellow"

    legacy = {
        key: value for key, value in acquisition.items() if key != "temperature_schema"
    }
    legacy["rows"] = [
        {key: value for key, value in exported_row.items() if key != "temperature"}
    ]
    historical = api.fresh_board(legacy, report_day, launch, launch_start, cutoff)
    assert historical["rows"] == [
        {"name": name, "strength": 83, "row_date": day, "indicator": "flashing_yellow"}
    ]


@pytest.mark.parametrize(
    "composite", [False, True, "withdrawal", "earlier_target"],
    ids=["hk", "composite", "withdrawal", "earlier_target"],
)
def test_corrected_hk_close_reopens_completed_scan_with_cutoff_isolation(
    host, composite
):
    day, report_day = (
        ("2027-02-09", "2027-02-10")
        if composite
        else (
            "2027-02-05",
            "2027-02-06",
        )
    )
    target, name = "2027-02-05", "跨市场综合类" if composite else "港股"
    market = None if composite else "HK"
    page = f"{day}T17:40+08:00"
    row = group(name, market=market, data_date=target, temperature="温", version="v2")
    full_day = {
        "state": "verified",
        "kind": "equity",
        "report_date": report_day,
        "basis_date": day,
        "covered_through": day,
        "sessions": [target],
        "source": "fixture HK exchange calendar",
    }
    half_day = full_day | {"half_days": [target]}

    def submit(action, clock, proof, *, stamp=page, parent=row):
        return host.skill(
            action,
            board(f"{day}T{clock}", stamp, [parent])
            | {
                "applicability": {
                    "targets": {"HK": target},
                    "target_evidence": {"HK": proof},
                },
            },
        )

    def scan(clock, member_page):
        return host.skill(
            "members",
            membership(
                name,
                f"{day}T{clock}",
                [member("00005", market="HK", data_date=target)],
                page_timestamp=f"{target}T{member_page}+08:00",
            ),
        )

    def export(clock):
        result = host.run_offline(
            visual_export_command(
                host,
                f"{day}T{clock}+08:00",
                day=report_day,
                launched_at=f"{day}T16:00+08:00",
            ),
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["classes"][name]

    host.tick(f"{day}T16:00:00")
    submit(
        "board",
        "16:01:00",
        half_day,
        stamp=f"{day}T09:10+08:00",
        parent=row | {"version": "v1"},
    )
    host.tick(f"{day}T19:00:00")
    assert submit("board", "19:01:00", half_day)["candidates"] == [name]
    assert scan("19:02:00", "12:10")["complete"] is True
    if composite in ("withdrawal", "earlier_target"):
        corrected = None if composite == "withdrawal" else "2027-02-04"
        proof = {"state": "unknown"} if corrected is None else (
            full_day | {"sessions": [corrected]}
        )
        host.tick(f"{report_day}T00:00:00")
        result = host.skill("board", board(f"{report_day}T00:01:00", page, [row]) | {
            "applicability": {
                "targets": {"HK": corrected},
                "target_evidence": {"HK": proof},
            },
        })
        assert result["publishable_classes"] == result["candidates"] == []
        if corrected is not None:
            [decision] = result["class_decisions"]
            assert decision["name"] == name and decision["reason"] == "date_conflict"
        return

    host.tick(f"{day}T20:00:00")
    correction = submit("probe", "20:01:00", full_day)
    assert (
        correction["scan_required"] is True
        and correction["reason"] == "publishable_classes_changed"
    )
    assert submit("board", "20:02:00", full_day)["candidates"] == []
    pending = export("20:03")
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert pending["status"] == "pending_rescan"
    earlier = export("19:10")
    assert earlier["complete"] is True
    assert earlier["page_timestamp"] == f"{target}T12:10:00+08:00"

    [too_early] = pending["missing_date_proof_members"]
    assert too_early["calendar_invalidation_reason"] == "close_floor_not_met"
    assert not too_early["calendar_verified"]
    host.tick(f"{day}T21:00:00")
    assert submit("board", "21:01:00", full_day, parent=row | {"version": "v3"})[
        "candidates"
    ] == [name]
    assert scan("21:02:00", "16:10")["complete"] is True
    host.tick(f"{day}T22:00:00")
    current = submit("probe", "22:01:00", full_day, parent=row | {"version": "v3"})
    assert current["status"] == "unchanged" and current["scan_required"] is False
    assert submit("board", "22:02:00", full_day, parent=row | {"version": "v3"})[
        "candidates"
    ] == []
    later = export("22:03")
    assert later["complete"] is True
    assert later["page_timestamp"] == f"{target}T16:10:00+08:00"


@pytest.mark.parametrize("proof_case", ["one-alias", "same-proofs", "conflict"])
def test_hk_cash_parent_and_member_share_verified_close_family(host, proof_case):
    target, report_day, name = "2027-02-05", "2027-02-06", "港股"
    full_day = {
        "state": "verified",
        "kind": "equity",
        "report_date": report_day,
        "basis_date": target,
        "covered_through": target,
        "sessions": [target],
        "source": "fixture HK exchange calendar",
    }
    half_day = full_day | {"half_days": [target]}
    proofs = {"hk_equity": half_day}
    if proof_case != "one-alias":
        proofs["HK"] = full_day if proof_case == "conflict" else half_day
    scope = {
        "applicability": {
            "targets": dict.fromkeys(proofs, target),
            "target_evidence": proofs,
        }
    }
    parent = group(name, market="hk_equity", data_date=target, temperature="温")
    host.tick(f"{target}T16:00:00")
    host.skill(
        "board",
        board(
            f"{target}T16:01:00",
            f"{target}T09:10+08:00",
            [parent],
        )
        | scope,
    )
    host.tick(f"{target}T19:00:00")
    current = (
        board(
            f"{target}T19:01:00",
            f"{target}T17:40+08:00",
            [parent],
        )
        | scope
    )
    assert host.skill("board", current)["candidates"] == [name]

    def scan(hour, clock):
        return host.skill(
            "members",
            membership(
                name,
                f"{target}T{hour}:02:00",
                [member("00005", market="HK", data_date=target)],
                page_timestamp=f"{target}T{clock}+08:00",
            ),
        )

    early = scan("19", "12:05")
    assert_before_market_close(early, "00005")

    def next_version(number, hour):
        host.tick(f"{target}T{hour}:00:00")
        reading = board(
            f"{target}T{hour}:01:00", current["page_timestamp"],
            [parent | {"version": number}],
        )
        assert host.skill("board", reading | scope)["candidates"] == [name]

    next_version("v2", "20")
    if proof_case == "conflict":
        assert_before_market_close(scan("20", "12:10"), "00005")
        next_version("v3", "21")
        accepted = scan("21", "16:10")
        cutoff = "21:10"
    else:
        accepted = scan("20", "12:10")
        cutoff = "20:10"
    assert accepted["complete"] is True
    assert [row["instrument_id"] for row in accepted["members"]] == ["00005"]
    result = host.run_offline(
        visual_export_command(
            host,
            f"{target}T{cutoff}+08:00",
            day=report_day,
            launched_at=f"{target}T16:00+08:00",
        ),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    saved = json.loads(result.stdout)["classes"][name]
    assert saved["complete"] is True
    assert [row["instrument_id"] for row in saved["members"]] == ["00005"]


def test_flat_composite_archives_calendar_withdrawal_once_and_rescans_when_warm(host):
    from trend_v3.market_calendars import builtin_applicability

    day, report_day, name = "2026-12-08", "2026-12-09", "跨市场综合类"
    page = f"{day}T17:40+08:00"
    loaded = builtin_applicability(report_day)
    markets = ("CN", "HK")
    known = {
        "targets": {market: loaded["targets"][market] for market in markets},
        "target_evidence": {
            market: loaded["target_evidence"][market] for market in markets
        },
    }
    withdrawn = {
        "targets": known["targets"] | {"HK": None},
        "target_evidence": known["target_evidence"] | {"HK": {"state": "unknown"}},
    }
    warm = group(name, market=None, data_date=day, temperature="温", version="v2")

    def submit(action, clock, row, calendars, stamp=page):
        return host.skill(
            action,
            board(f"{day}T{clock}", stamp, [row])
            | {
                "applicability": calendars,
            },
        )

    host.tick(f"{day}T16:00:00")
    submit("board", "16:01:00", warm | {"version": "v1"}, known, f"{day}T09:10+08:00")
    host.tick(f"{day}T19:00:00")
    assert submit("board", "19:01:00", warm, known)["candidates"] == [name]
    completed = host.skill(
        "members",
        membership(
            name,
            f"{day}T19:02:00",
            [
                member("CN-1", market="CN", data_date=day),
                member("HK-1", market="HK", data_date=day),
            ],
            page_timestamp=f"{day}T16:30+08:00",
        ),
    )
    assert completed["complete"] is True

    host.tick(f"{day}T20:00:00")
    flat = warm | {"temperature": "平"}
    assert submit("probe", "20:01:00", flat, withdrawn)["scan_required"] is True
    assert submit("board", "20:02:00", flat, withdrawn)["candidates"] == []
    result = host.run_offline(
        visual_export_command(
            host,
            f"{day}T20:03+08:00",
            day=report_day,
            launched_at=f"{day}T16:00+08:00",
        ),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    frozen = json.loads(result.stdout)["classes"][name]
    assert frozen["complete"] is False and frozen["pending_rescan"] is True

    host.tick(f"{day}T21:00:00")
    same = submit("probe", "21:01:00", flat, withdrawn)
    assert same["status"] == "unchanged" and same["scan_required"] is False
    host.tick(f"{day}T22:00:00")
    assert submit("probe", "22:01:00", warm, withdrawn)["scan_required"] is True
    assert submit("board", "22:02:00", warm, withdrawn)["candidates"] == [name]


@pytest.mark.parametrize(
    "scenario", ["blank-market", "yellow-partial", "yellow-legacy", "yellow-complete"]
)
def test_closeout_cannot_turn_unverified_parent_scope_into_a_route(
    host, tmp_path, scenario
):
    import test_paper_entry as paper_fixture
    from test_hourly_collection import control

    from trend_v3 import paper_evidence, paper_facts
    from trend_v3.paper_futu import FutuPaperBroker

    day, report_day, name = "2026-12-08", "2026-12-09", "中国A股"
    complete = scenario in ("blank-market", "yellow-complete")
    row = group(
        name,
        strength=83,
        data_date=day,
        market="" if scenario == "blank-market" else "CN",
        indicator="green" if scenario == "blank-market" else "flashing_yellow",
    )
    if scenario in ("blank-market", "yellow-partial"):
        row["temperature"] = "温"
    host.tick(f"{day}T16:00:00")
    rows = [row]
    if scenario == "yellow-complete":
        settled = [
            group("absent", strength=50, data_date=day, market="CN"),
            group("null", strength=50, data_date=day, market="CN", indicator=None),
            group("green", strength=50, data_date=day, market="CN"),
        ]
        del settled[0]["indicator"]
        row["version"] = "v1"
        rows.extend(settled)
        calendar = {"applicability": {"builtin": True}}
        host.skill(
            "board",
            board(
                f"{day}T16:01:00", f"{day}T15:30+08:00",
                [row | {"indicator": "green", "version": "v0"}, *settled],
            ) | calendar,
        )
        host.tick(f"{day}T19:00:00")
        assert host.skill(
            "board",
            board(
                f"{day}T19:01:00", f"{day}T17:30+08:00",
                [row | {"indicator": "green"}, *settled],
            ) | calendar,
        )["candidates"] == [name]
        assert host.skill(
            "members",
            membership(
                name, f"{day}T19:02:00",
                [member("600566.SH", market="CN", data_date=day)],
                page_timestamp=f"{day}T17:35+08:00",
            ),
        )["complete"] is True
        host.tick(f"{day}T20:00:00")
    reading = board(
        f"{day}T20:01:00" if scenario == "yellow-complete" else f"{day}T16:01:00",
        f"{day}T17:30+08:00" if scenario == "yellow-complete" else f"{day}T15:30+08:00",
        rows,
        complete=complete,
    )
    submitted = host.skill("board", reading | {"applicability": {"builtin": True}})
    if scenario == "yellow-complete":
        assert submitted["status"] == "current"
    cutoff = f"{report_day}T09:35:00+08:00"
    launched = f"{day}T16:00+08:00"
    result = host.run_offline(
        visual_export_command(
            host,
            cutoff,
            day=report_day,
            launched_at=launched,
        ),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    acquisition = json.loads(result.stdout)["board_acquisition"]
    closeout = control().fresh_board(
        acquisition,
        report_day,
        visual_launch(host, report_day),
        launched,
        cutoff,
    )
    assert closeout["status"] == ("complete" if complete else "partial")
    if scenario == "yellow-complete":
        assert acquisition["rows"][0]["indicator"] == "flashing_yellow"

    root = tmp_path / "paper-evidence"
    projection, selection, info = paper_fixture.dec8_bridge(
        root,
        [
            (
                name,
                83,
                "green",
                [
                    (
                        "600566.SH",
                        "济川药业",
                        85,
                        "热",
                        "stock",
                        ["温转热"],
                        "qualified",
                    ),
                ],
            ),
        ],
        cutoff=cutoff,
        report_day=report_day,
    )
    projection["board_version"] = closeout["board_version"]
    projection["collection"]["parent_board"] = {
        "state": "verified",
        "source": acquisition["page_evidence"],
        "version": closeout["board_version"],
        "observed_at": closeout["observed_at"],
        "complete": complete,
        "groups": closeout["rows"],
    }
    if "temperature_schema" in closeout:
        projection["collection"]["parent_board"]["temperature_schema"] = closeout[
            "temperature_schema"
        ]
    [member_row] = paper_facts.retained_bridge(
        projection,
        selection,
        info,
        root,
        for_paper=True,
    )
    sdk = paper_fixture.BridgeOpenD()
    sdk.snapshot_time = f"{report_day} 09:36:00"
    settings = paper_fixture.paper_settings()
    settings["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    broker = FutuPaperBroker(settings, sdk=sdk)
    [preflight] = paper_facts.preflight_observations(
        [member_row],
        projection,
        selection,
        root,
        broker,
        datetime.fromisoformat(f"{report_day}T09:36:00+08:00"),
        allow_late=True,
    ).values()
    assert preflight.get("reason") == "parent_market_data_unverified"
    assert sdk.calls == sdk.quote_calls == []
    assert (
        paper_evidence.parent_class_entry_gap(projection, member_row)
        == preflight["reason"]
    )
    saved, *other_rows = closeout["rows"]
    if scenario in ("yellow-legacy", "yellow-complete"):
        assert acquisition["rows"][0]["indicator"] == "flashing_yellow"
        assert saved == {
            "name": name, "strength": 83, "row_date": day,
            "indicator": "flashing_yellow",
        }
        if scenario == "yellow-complete":
            assert other_rows == [
                {"name": name, "strength": 50, "row_date": day}
                for name in ("absent", "null", "green")
            ]
    else:
        assert (
            saved["market"] == row["market"] and saved["indicator"] == row["indicator"]
        )
        assert saved["temperature"] == "温"
        assert (
            "market" in acquisition["rows"][0] and "indicator" in acquisition["rows"][0]
        )


def hk_correction_calendar(day, report_day, *, half_day=False):
    proof = {
        "state": "verified",
        "kind": "equity",
        "report_date": report_day,
        "basis_date": day,
        "covered_through": day,
        "sessions": [day],
        "source": "fixture verified HK calendar",
    }
    if half_day:
        proof["half_days"] = [day]
    return proof


def completed_named_market_scan(
    host, day, report_day, parent, calendars, page_clock, *, scan_hour="19",
):
    stamp = f"{day}T17:40+08:00"
    name, market = parent["name"], parent["market"]

    def submit(action, clock, scope, *, page=stamp, row=parent):
        return host.skill(
            action,
            board(f"{day}T{clock}", page, [row]) | {"applicability": scope},
        )

    def scan(clock, page_clock):
        return host.skill(
            "members",
            membership(
                name, f"{day}T{clock}",
                [member("fixture-member", market=market, data_date=day)],
                page_timestamp=f"{day}T{page_clock}+08:00",
            ),
        )

    def snapshot(clock):
        result = host.run_offline(
            visual_export_command(
                host, f"{day}T{clock}+08:00", day=report_day,
                launched_at=f"{day}T16:00+08:00",
            ),
            capture_output=True, text=True, timeout=10,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    host.tick(f"{day}T16:00:00")
    submit(
        "board", "16:01:00", calendars, page=f"{day}T09:10+08:00",
        row=parent | {"version": "v0"},
    )
    host.tick(f"{day}T{scan_hour}:00:00")
    assert submit("board", f"{scan_hour}:01:00", calendars)["candidates"] == [name]
    assert scan(f"{scan_hour}:02:00", page_clock)["complete"] is True
    return SimpleNamespace(submit=submit, scan=scan, snapshot=snapshot)


def test_conflicting_named_calendars_invalidate_scan_until_resolved(host):
    from test_market_calendars import alias_equity_calendar

    report_day, day, earlier = "2026-12-09", "2026-12-08", "2026-12-07"
    name = "中国A股"
    parent = group(name, market="CN", version="v1", data_date=day, temperature="温")
    flow = completed_named_market_scan(
        host, day, report_day, parent, {"builtin": True}, "15:05",
    )
    current_proof = alias_equity_calendar(report_day, day, day)
    conflicting = {
        "targets": {"CN": day, "cn_equity": earlier},
        "target_evidence": {
            "CN": current_proof,
            "cn_equity": alias_equity_calendar(report_day, day, earlier),
        },
    }
    host.tick(f"{day}T20:00:00")
    probe = flow.submit("probe", "20:01:00", conflicting)
    assert probe["scan_required"] is True
    assert probe["reason"] == "publishable_classes_changed"
    result = flow.submit("board", "20:02:00", conflicting)
    assert result["publishable_classes"] == result["candidates"] == []
    saved = flow.snapshot("20:05")
    assert saved["board"]["conflicting_calendar_families"] == ["CN"]
    scan = saved["classes"][name]
    assert scan["status"] == "pending_rescan"
    assert scan["complete"] is False and scan["pending_rescan"] is True
    assert flow.snapshot("19:10")["classes"][name]["complete"] is True

    host.tick(f"{day}T21:00:00")
    identical = flow.submit("probe", "21:01:00", conflicting)
    assert identical["status"] == "unchanged" and identical["scan_required"] is False
    host.tick(f"{day}T22:00:00")
    resolved = {
        "targets": {"cn_equity": day},
        "target_evidence": {"cn_equity": current_proof},
    }
    assert flow.submit("probe", "22:01:00", resolved)["scan_required"] is True
    assert flow.submit("board", "22:02:00", resolved)["publishable_classes"] == [name]
    saved = flow.snapshot("22:05")
    assert "conflicting_calendar_families" not in saved["board"]
    assert saved["classes"][name]["complete"] is True


def test_replay_uses_us_alias_to_recover_watermark_from_board(host):
    from test_market_calendars import alias_equity_calendar

    report_day, day, earlier = "2026-12-09", "2026-12-08", "2026-12-07"
    name = "美股"
    applicability = {"applicability": {
        "targets": {"us_equity": day},
        "target_evidence": {"us_equity": alias_equity_calendar(report_day, day, day)},
    }}
    host.tick(f"{day}T16:00:00")
    stale = group(name, market="US", data_date=earlier, indicator=None)
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00", [stale],
    ) | applicability)
    host.tick(f"{day}T17:00:00")
    host.skill("board", board(
        f"{day}T17:01:00", f"{day}T16:40+08:00", [stale], complete=False,
    ) | applicability)
    host.tick(f"{day}T19:00:00")
    assert host.skill("board", board(
        f"{day}T19:01:00", f"{day}T17:40+08:00",
        [group(name, market="US", data_date=day)],
    ) | applicability)["candidates"] == [name]
    assert host.skill("members", membership(
        name, f"{day}T19:02:00", [member("ABC", market="US", data_date=day)],
        page_timestamp=f"{day}T18:00+08:00",
    ))["complete"] is True
    command = visual_export_command(
        host, f"{day}T19:10+08:00", day=report_day, launched_at=f"{day}T16:00+08:00",
    )
    valid = host.run_offline(command, capture_output=True, text=True, timeout=10)
    assert valid.returncode == 0, valid.stderr
    assert json.loads(valid.stdout)["classes"][name]["complete"] is True
    path = visual_pool(host, visual_launch(host, report_day), report_day)
    pool = read_pool_fixture(path)
    [archived] = pool["member_observations"]
    archived.pop("stale_watermark", None)
    archived["page_timestamp"] = f"{day}T16:39+08:00"
    replay = isolated_legacy_pool(host, pool)
    command[command.index("--input") + 1] = str(replay)
    rejected = host.run_offline(command, capture_output=True, text=True, timeout=10)
    assert rejected.returncode != 0
    assert "invalid visual member scan scope" in rejected.stderr


@pytest.mark.parametrize(
    "withdraw", [True, False], ids=["explicit-null", "builtin-null"],
)
def test_builtin_calendars_archive_only_operator_withdrawals(host, withdraw):
    day, report_day = (
        ("2026-12-08", "2026-12-09") if withdraw else ("2028-02-04", "2028-02-05")
    )
    name = "港股"
    parent = group(name, market="HK", version="v1", data_date=day, temperature="温")
    calendars = {"builtin": True}
    if not withdraw:
        half = hk_correction_calendar(day, report_day, half_day=True)
        calendars.update(targets={"HK": day}, target_evidence={"HK": half})
    flow = completed_named_market_scan(
        host, day, report_day, parent, calendars, "16:10" if withdraw else "12:10",
    )
    host.tick(f"{day}T20:00:00")
    if withdraw:
        update = {"builtin": True, "targets": {"HK": None}}
        assert flow.submit("probe", "20:01:00", update)["scan_required"] is True
    else:
        cn = hk_correction_calendar(day, report_day)
        update = {
            "builtin": True, "targets": {"CN": day}, "target_evidence": {"CN": cn},
        }
    assert flow.submit("board", "20:02:00", update)["candidates"] == []
    host.tick(f"{day}T21:00:00")
    assert flow.submit("probe", "21:01:00", update)["status"] == "unchanged"
    saved = flow.snapshot("21:05")
    assert saved["classes"][name]["complete"] is (not withdraw)
    assert saved["classes"][name]["pending_rescan"] is withdraw
    if withdraw:
        assert saved["board"]["withdrawn_calendar_families"] == ["HK"]
    else:
        assert "withdrawn_calendar_families" not in saved["board"]
        assert saved["board"]["calendar_proofs"]["HK"] == half


@pytest.mark.parametrize("mode", ["cli", "builtin"])
def test_hourly_2026_calendar_alias_drives_named_and_composite_scans(
    host, tmp_path, mode,
):
    from test_market_calendars import alias_equity_calendar, run_calendar_override_cli

    report_day, day, corrected = "2026-12-09", "2026-12-08", "2026-12-07"
    proof = alias_equity_calendar(report_day, day, corrected)
    applicability = (
        run_calendar_override_cli(
            tmp_path, report_day, {"cn_equity": proof}, runner=host.run_offline,
        )
        if mode == "cli"
        else {
            "builtin": True, "targets": {"cn_equity": corrected},
            "target_evidence": {"cn_equity": proof},
        }
    )
    stale = group("stale CN", market="CN", version="v1", data_date=day)
    named = group("corrected CN", market="CN", version="v1", data_date=corrected)
    composite = group("composite", market=None, version="v1", data_date=day)
    rows = [stale, named, composite]
    page = f"{day}T17:40+08:00"

    def submit(action, clock, stamp, visible):
        payload = board(f"{day}T{clock}", stamp, visible)
        return host.skill(action, payload | {"applicability": applicability})

    host.tick(f"{day}T16:00:00")
    submit("board", "16:01:00", f"{day}T09:10+08:00", [
        row | {"version": "v0"} for row in rows
    ])
    host.tick(f"{day}T19:00:00")
    observed = submit("board", "19:01:00", page, rows)
    expected = [named["name"], composite["name"]]
    assert observed["publishable_classes"] == ["corrected CN", "composite"]
    assert observed["candidates"] == [row["name"] for row in rows]
    good = member("CN-good", market="CN", data_date=corrected)
    outdated = member("CN-outdated", market="CN", data_date=day)
    raw_only = host.skill("members", membership(
        stale["name"], f"{day}T19:02:00",
        [outdated | {"signals": ["温转热"]}],
        page_timestamp=f"{day}T16:30+08:00",
    ))
    assert raw_only["raw_complete"]
    [read_only] = raw_only["drilldown_candidates"]
    assert read_only["execution_mode"] == "read_only"
    scans = ((named["name"], [good]), (composite["name"], [good, outdated]))
    for name, members in scans:
        scanned = host.skill("members", membership(
            name, f"{day}T19:02:00", members, page_timestamp=f"{day}T16:30+08:00",
        ))
        assert scanned["complete"] is True
        actual = [
            (row["instrument_id"], row["data_date"]) for row in scanned["members"]
        ]
        assert actual == [("CN-good", corrected)]
        if name == composite["name"]:
            assert [row["instrument_id"] for row in scanned["stale_members"]] == [
                "CN-outdated",
            ]
    result = host.run_offline(
        visual_export_command(
            host, f"{day}T19:05+08:00", day=report_day,
            launched_at=f"{day}T16:00+08:00",
        ),
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    saved = json.loads(result.stdout)["classes"]
    assert set(saved) == {stale["name"], *expected}
    assert all(saved[name]["complete"] for name in expected)
    assert saved[stale["name"]]["raw_complete"]
    assert not saved[stale["name"]]["calendar_verified"]
    host.tick(f"{day}T20:00:00")
    probe = submit("probe", "20:01:00", page, rows)
    assert probe["status"] == "unchanged" and probe["scan_required"] is False


@pytest.mark.parametrize("mode", ["cli", "builtin", "target-only-alias"])
def test_hourly_calendar_alias_preserves_override_and_completes(
    host, tmp_path, mode,
):
    from test_market_calendars import alias_equity_calendar, run_calendar_override_cli

    report_day, day = "2028-01-05", "2028-01-04"
    proof = alias_equity_calendar(report_day, day, day)
    if mode == "cli":
        calendars = run_calendar_override_cli(
            tmp_path, report_day, {"cn_equity": proof}, runner=host.run_offline,
        )
    else:
        targets = {"cn_equity": day}
        if mode == "target-only-alias":
            targets["CN"] = day
        calendars = {
            "builtin": True, "targets": targets,
            "target_evidence": {"cn_equity": proof},
        }
    page = f"{day}T17:40+08:00"
    labels = ["CN", "cn_equity"]
    rows = [group(label, market=label, version="v1", data_date=day) for label in labels]

    def submit(action, clock, stamp, visible):
        payload = board(f"{day}T{clock}", stamp, visible) | {"applicability": calendars}
        return host.skill(action, payload)

    host.tick(f"{day}T16:00:00")
    submit("board", "16:01:00", f"{day}T09:10+08:00", [
        row | {"version": "v0"} for row in rows
    ])
    host.tick(f"{day}T19:00:00")
    saved = submit("board", "19:01:00", page, rows)
    assert saved["publishable_classes"] == saved["candidates"] == labels
    for label in labels:
        scan = host.skill("members", membership(
            label, f"{day}T19:02:00", [member("member", market=label, data_date=day)],
            page_timestamp=f"{day}T16:10+08:00",
        ))
        assert scan["complete"] is True
    result = host.run_offline(
        visual_export_command(
            host, f"{day}T19:05+08:00", day=report_day,
            launched_at=f"{day}T16:00+08:00",
        ),
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    saved = json.loads(result.stdout)["classes"]
    assert set(saved) == set(labels)
    assert all(value["complete"] for value in saved.values())
    host.tick(f"{day}T20:00:00")
    probe = submit("probe", "20:01:00", page, rows)
    assert probe["status"] == "unchanged" and probe["scan_required"] is False


@pytest.mark.parametrize("withdraw", [True, False], ids=["withdrawn", "conflicting"])
def test_hourly_operator_calendar_alias_vetoes_cn_class(host, tmp_path, withdraw):
    from test_market_calendars import alias_equity_calendar, run_calendar_override_cli

    report_day, day, earlier = "2026-12-09", "2026-12-08", "2026-12-07"
    parent = group(
        "中国A股", market="CN", version="v1", data_date=day, temperature="温",
    )
    flow = completed_named_market_scan(
        host, day, report_day, parent, {"builtin": True}, "15:05",
    )
    overrides = {"cn_equity": {"state": "unknown"}} if withdraw else {
        "CN": alias_equity_calendar(report_day, day, day),
        "cn_equity": alias_equity_calendar(report_day, day, earlier),
    }
    calendars = run_calendar_override_cli(
        tmp_path, report_day, overrides, runner=host.run_offline,
    )
    host.tick(f"{day}T20:00:00")
    result = flow.submit("board", "20:02:00", calendars)
    assert result["publishable_classes"] == result["candidates"] == []
    if withdraw:
        saved = flow.snapshot("20:05")
        assert saved["classes"][parent["name"]]["status"] == "pending_rescan"


def test_visual_named_market_alias_withdrawal_blocks_cn_class(host):
    day, report_day, name = "2026-12-08", "2026-12-09", "中国A股"
    parent = group(name, market="CN", version="v1", data_date=day, temperature="温")
    flow = completed_named_market_scan(
        host, day, report_day, parent, {"builtin": True}, "15:05",
    )
    withdrawn = {"builtin": True, "targets": {"cn_equity": None}}
    host.tick(f"{day}T20:00:00")
    assert flow.submit("probe", "20:01:00", withdrawn)["scan_required"] is True
    result = flow.submit("board", "20:02:00", withdrawn)
    assert result["publishable_classes"] == result["candidates"] == []
    saved = flow.snapshot("20:05")
    assert saved["classes"][name]["status"] == "pending_rescan"
    assert saved["classes"][name]["complete"] is False
    assert "CN" not in saved["board"].get("calendar_proofs", {})


@pytest.mark.parametrize("withdraw_first", [True, False])
def test_named_market_target_day_change_invalidates_old_scan_without_probe_loop(
    host, withdraw_first,
):
    day, report_day, corrected_day = "2027-02-05", "2027-02-06", "2027-02-04"
    name = "港股"
    parent = group(name, market="HK", version="v1", data_date=day, temperature="温")
    calendar = hk_correction_calendar(day, report_day)
    flow = completed_named_market_scan(
        host, day, report_day, parent,
        {"targets": {"HK": day}, "target_evidence": {"HK": calendar}},
        "16:10",
    )
    if withdraw_first:
        host.tick(f"{day}T20:00:00")
        withdrawn = {"targets": {"HK": None}}
        assert flow.submit("probe", "20:01:00", withdrawn)["scan_required"] is True
        assert flow.submit("board", "20:02:00", withdrawn)["candidates"] == []
    host.tick(f"{day}T21:00:00")
    corrected = {
        "targets": {"HK": corrected_day},
        "target_evidence": {"HK": calendar | {"sessions": [corrected_day]}},
    }
    assert flow.submit("probe", "21:01:00", corrected)["scan_required"] is True
    result = flow.submit("board", "21:02:00", corrected)
    assert result["publishable_classes"] == result["candidates"] == []
    later = flow.snapshot("21:05")
    assert later["classes"][name]["status"] == "pending_rescan"
    assert later["classes"][name]["complete"] is False
    assert later["board"]["calendar_targets"]["HK"] == corrected_day
    host.tick(f"{day}T22:00:00")
    assert flow.submit("probe", "22:01:00", corrected)["status"] == "unchanged"
    earlier = flow.snapshot("19:10")
    assert earlier["classes"][name]["complete"] is True
    assert earlier["board"]["calendar_targets"]["HK"] == day


@pytest.mark.parametrize(
    "stricter_close", [True, False], ids=["later-close", "same-close"],
)
def test_named_calendar_restore_uses_completion_after_page_advance(
    host, stricter_close,
):
    day, report_day, name = "2027-02-05", "2027-02-06", "港股"
    parent = group(name, market="HK", version="v1", data_date=day, temperature="温")
    half = hk_correction_calendar(day, report_day, half_day=True)
    original = {"targets": {"HK": day}, "target_evidence": {"HK": half}}
    flow = completed_named_market_scan(
        host, day, report_day, parent, original, "12:10", scan_hour="18",
    )
    advanced = f"{day}T18:40+08:00"
    host.tick(f"{day}T19:00:00")
    assert flow.submit("board", "19:01:00", original, page=advanced)["candidates"] == []
    host.tick(f"{day}T20:00:00")
    withdrawn = {"targets": {"HK": None}}
    assert flow.submit("probe", "20:01:00", withdrawn, page=advanced)["scan_required"]
    result = flow.submit("board", "20:02:00", withdrawn, page=advanced)
    assert result["publishable_classes"] == result["candidates"] == []
    host.tick(f"{day}T21:00:00")
    same = flow.submit("probe", "21:01:00", withdrawn, page=advanced)
    assert same["status"] == "unchanged"

    proof = hk_correction_calendar(day, report_day) if stricter_close else half
    restored = {"targets": {"HK": day}, "target_evidence": {"HK": proof}}
    host.tick(f"{day}T22:00:00")
    assert flow.submit("probe", "22:01:00", restored, page=advanced)["scan_required"]
    result = flow.submit("board", "22:02:00", restored, page=advanced)
    assert result["publishable_classes"] == [name]
    assert result["candidates"] == []
    ready_at, settled_at, active = "22:05", "23", parent
    if stricter_close:
        invalidated = flow.snapshot("22:02:30")["classes"][name]
        assert invalidated["raw_complete"] and invalidated["status"] == "pending_rescan"
        host.tick(f"{day}T23:00:00")
        active = parent | {"version": "v2"}
        assert flow.submit("board", "23:01:00", restored, page=advanced, row=active)[
            "candidates"
        ] == [name]
        assert flow.scan("23:02:00", "16:10")["complete"] is True
        assert flow.snapshot("23:03")["classes"][name]["complete"] is True
        return
    assert flow.snapshot(ready_at)["classes"][name]["complete"] is True
    host.tick(f"{day}T{settled_at}:00:00")
    probe = flow.submit("probe", f"{settled_at}:01:00", restored, page=advanced)
    assert probe["status"] == "unchanged" and probe["scan_required"] is False
    assert flow.submit(
        "board", f"{settled_at}:02:00", restored, page=advanced, row=active,
    )["candidates"] == []


def test_unrelated_calendar_keeps_hk_close_correction_at_later_cutoff(host):
    day, report_day, name = "2027-02-05", "2027-02-06", "港股"
    stamp = f"{day}T17:40+08:00"
    parent = group(name, version="v1", market="HK", data_date=day, temperature="温")
    half = hk_correction_calendar(day, report_day, half_day=True)
    full = hk_correction_calendar(day, report_day)
    observed_full = full | {"observed_at": f"{day}T20:01:00+08:00"}

    def read(clock, proofs, page=stamp, row=parent):
        scope = {"targets": dict.fromkeys(proofs, day), "target_evidence": proofs}
        return host.skill(
            "board",
            board(f"{day}T{clock}", page, [row])
            | {
                "applicability": scope,
            },
        )

    def snapshot(cutoff):
        result = host.run_offline(
            visual_export_command(
                host,
                f"{day}T{cutoff}+08:00",
                day=report_day,
                launched_at=f"{day}T16:00+08:00",
            ),
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)["classes"][name]

    host.tick(f"{day}T16:00:00")
    read("16:01:00", {"HK": half}, f"{day}T09:10+08:00", parent | {"version": "v0"})
    host.tick(f"{day}T19:00:00")
    assert read("19:01:00", {"HK": half, "hk_equity": half})["candidates"] == [name]
    observed = host.skill(
        "members",
        membership(
            name,
            f"{day}T19:02:00",
            [member("00005", market="HK", data_date=day)],
            page_timestamp=f"{day}T12:10+08:00",
        ),
    )
    assert observed["complete"] is True
    host.tick(f"{day}T20:00:00")
    read("20:01:00", {"HK": observed_full})
    corrected = snapshot("20:05")
    assert corrected["status"] == "pending_rescan" and corrected["complete"] is False

    host.tick(f"{day}T21:00:00")
    read("21:01:00", {"CN": full | {"source": "fixture verified CN calendar"}})
    later = snapshot("21:05")
    assert later["status"] == "pending_rescan"
    assert later["complete"] is False and later["pending_rescan"] is True
    assert snapshot("19:10")["complete"] is True


def test_named_hk_calendar_withdrawal_archives_once_and_preserves_earlier_cutoff(host):
    day, report_day, name = "2027-02-05", "2027-02-06", "港股"
    stamp = f"{day}T17:40+08:00"
    parent = group(name, version="v1", market="HK", data_date=day, temperature="温")
    half = hk_correction_calendar(day, report_day, half_day=True)
    verified = {"targets": {"HK": day}, "target_evidence": {"HK": half}}
    withdrawn = {
        "targets": {"HK": None}, "target_evidence": {"HK": {"state": "unknown"}},
    }

    def submit(action, clock, calendars, page=stamp, row=parent):
        return host.skill(
            action,
            board(f"{day}T{clock}", page, [row]) | {"applicability": calendars},
        )

    def snapshot(clock):
        result = host.run_offline(
            visual_export_command(
                host, f"{day}T{clock}+08:00",
                day=report_day, launched_at=f"{day}T16:00+08:00",
            ),
            capture_output=True, text=True, timeout=10,
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    host.tick(f"{day}T16:00:00")
    submit(
        "board", "16:01:00", verified, f"{day}T09:10+08:00", parent | {"version": "v0"},
    )
    host.tick(f"{day}T19:00:00")
    assert submit("board", "19:01:00", verified)["candidates"] == [name]
    assert host.skill(
        "members",
        membership(
            name, f"{day}T19:02:00", [member("00005", market="HK", data_date=day)],
            page_timestamp=f"{day}T12:10+08:00",
        ),
    )["complete"] is True
    host.tick(f"{day}T20:00:00")
    probe = submit("probe", "20:01:00", withdrawn)
    assert probe["scan_required"] is True
    assert probe["reason"] == "publishable_classes_changed"
    revoked = submit("board", "20:02:00", withdrawn)
    assert revoked["publishable_classes"] == revoked["candidates"] == []
    host.tick(f"{day}T21:00:00")
    same = submit("probe", "21:01:00", withdrawn)
    assert same["status"] == "unchanged" and same["scan_required"] is False

    later = snapshot("21:05")
    scan = later["classes"][name]
    assert scan["complete"] is False and scan["pending_rescan"] is True
    assert scan["status"] == "pending_rescan"
    assert "HK" not in later["board"].get("calendar_proofs", {})
    earlier = snapshot("19:10")
    assert earlier["classes"][name]["complete"] is True
    assert earlier["board"]["calendar_proofs"]["HK"] == half


def test_hk_close_correction_rechecks_completed_pending_series(host):
    day, report_day, name = "2027-02-05", "2027-02-06", "港股"
    stamp = f"{day}T17:40+08:00"
    parent = group(name, version="v1", market="HK", data_date=day, temperature="温")
    half = hk_correction_calendar(day, report_day, half_day=True)
    full = hk_correction_calendar(day, report_day)
    expiry = "2027年03月"

    def read_board(clock, proof, page=stamp, row=parent):
        return host.skill(
            "board", board(f"{day}T{clock}", page, [row]) | {"applicability": {
                "targets": {"HK": day}, "target_evidence": {"HK": proof},
            }},
        )

    def manifest(clock):
        return host.skill(
            "members",
            membership(
                name, f"{day}T{clock}",
                [
                    member(
                        series, market="HK", data_date=day,
                        instrument_type="option_series", signals=["温转热"],
                    )
                    for series in ("A", "B")
                ],
                page_timestamp=f"{day}T16:20+08:00",
            ),
        )

    def series_scan(clock, series, page_clock):
        return host.skill(
            "members",
            membership(
                name, f"{day}T{clock}",
                [member(
                    f"{series}-1", market="HK", data_date=day, instrument_type="option",
                    expiry_group=expiry,
                )],
                page="series_components", series=series,
                series_identity=["HK", "option_series", series],
                expiry_groups=[{"name": expiry, "count": 1}],
                page_timestamp=f"{day}T{page_clock}+08:00",
            ),
        )

    def snapshot(clock):
        export = host.run_offline(
            visual_export_command(
                host, f"{day}T{clock}+08:00", day=report_day,
                launched_at=f"{day}T16:00+08:00",
            ),
            capture_output=True, text=True, timeout=10,
        )
        assert export.returncode == 0, export.stderr
        return json.loads(export.stdout)["classes"][name]

    host.tick(f"{day}T16:00:00")
    read_board("16:01:00", half, f"{day}T09:10+08:00", parent | {"version": "v0"})
    host.tick(f"{day}T19:00:00")
    assert read_board("19:01:00", half)["candidates"] == [name]
    assert manifest("19:02:00")["pending_series"] == ["A", "B"]
    assert series_scan("19:03:00", "A", "12:10")["pending_series"] == ["B"]

    host.tick(f"{day}T20:00:00")
    assert read_board("20:01:00", full)["candidates"] == [name]
    assert manifest("20:02:00")["pending_series"] == ["B"]
    assert series_scan("20:03:00", "B", "16:10")["complete"] is True
    saved = snapshot("20:03:30")
    assert saved["raw_complete"] and saved["pending_rescan"]
    assert saved["complete"] is False
    host.tick(f"{day}T21:00:00")
    assert read_board("21:01:00", full, row=parent | {"version": "v2"})[
        "candidates"
    ] == [name]
    assert manifest("21:02:00")["pending_series"] == ["A", "B"]
    assert series_scan("21:03:00", "A", "16:10")["pending_series"] == ["B"]
    assert series_scan("21:04:00", "B", "16:10")["complete"] is True
    assert snapshot("21:05")["complete"] is True


def test_mixed_market_option_completion_uses_each_pages_close_floor(host):
    from trend_v3.market_calendars import builtin_applicability

    day, report_day, name = "2026-12-08", "2026-12-09", "跨市场期权"
    page = f"{day}T17:40+08:00"
    markets = ("CN", "HK")
    calendars = builtin_applicability(report_day)
    scope = {
        "applicability": {
            field: {market: calendars[field][market] for market in markets}
            for field in ("targets", "target_evidence")
        },
    }
    parent = group(name, market=None, version="v1", data_date=day, temperature="温")
    host.tick(f"{day}T16:00:00")
    host.skill("board", board(
        f"{day}T16:01:00", f"{day}T09:10+08:00", [parent | {"version": "v0"}],
    ) | scope)
    host.tick(f"{day}T19:00:00")
    assert host.skill(
        "board", board(f"{day}T19:01:00", page, [parent]) | scope,
    )["candidates"] == [name]
    manifest = host.skill(
        "members", membership(
            name, f"{day}T19:02:00",
            [
                member(
                    market, market=market, data_date=day,
                    instrument_type="option_series", signals=["温转热"],
                )
                for market in markets
            ],
            page_timestamp=f"{day}T16:20+08:00",
        ),
    )
    assert manifest["pending_series"] == list(markets)

    def read_series(market, minute, page_clock):
        expiry = "2027年01月"
        return host.skill(
            "members",
            membership(
                name, f"{day}T19:{minute}:00",
                [member(
                    f"{market}-1", market=market, data_date=day,
                    instrument_type="option", expiry_group=expiry,
                )],
                page="series_components", series=market,
                series_identity=[market, "option_series", market],
                expiry_groups=[{"name": expiry, "count": 1}],
                page_timestamp=f"{day}T{page_clock}+08:00",
            ),
        )

    assert read_series("CN", "03", "15:05")["pending_series"] == ["HK"]
    assert read_series("HK", "04", "16:10")["complete"] is True
    export = host.run_offline(
        visual_export_command(
            host, f"{day}T19:05+08:00", day=report_day,
            launched_at=f"{day}T16:00+08:00",
        ),
        capture_output=True, text=True, timeout=10,
    )
    assert export.returncode == 0, export.stderr
    assert json.loads(export.stdout)["classes"][name]["complete"] is True
    host.tick(f"{day}T20:00:00")
    probe = host.skill("probe", board(f"{day}T20:01:00", page, [parent]) | scope)
    assert probe["status"] == "unchanged" and probe["scan_required"] is False


@pytest.mark.parametrize("scenario", ["page-advance", "manifest", "early-series"])
def test_hk_close_correction_reopens_versioned_completion_and_option_pages(
    host, scenario
):
    day, report_day, name = "2027-02-05", "2027-02-06", "港股"
    stamp = f"{day}T17:40+08:00"
    same_version = group(
        name, version="v1", market="HK", data_date=day, temperature="温"
    )
    half = hk_correction_calendar(day, report_day, half_day=True)
    full = hk_correction_calendar(day, report_day)
    expiry = "2027年03月"

    def submit(action, clock, proof, *, page=stamp, parent=same_version):
        return host.skill(
            action,
            board(f"{day}T{clock}", page, [parent])
            | {
                "applicability": {
                    "targets": {"HK": day},
                    "target_evidence": {"HK": proof},
                },
            },
        )

    def read(clock, page_clock, rows, **extra):
        return host.skill(
            "members",
            membership(
                name,
                f"{day}T{clock}",
                rows,
                page_timestamp=f"{day}T{page_clock}+08:00",
                **extra,
            ),
        )

    def complete(hour, first_page, series_page):
        if scenario == "page-advance":
            result = read(
                f"{hour}:03:00",
                first_page,
                [member("00005", market="HK", data_date=day)],
            )
        else:
            manifest = read(
                f"{hour}:03:00",
                first_page,
                [
                    member(
                        series,
                        name=series,
                        market="HK",
                        data_date=day,
                        instrument_type="option_series",
                        signals=["温转热"],
                    )
                    for series in ("calls", "puts")
                ],
            )
            assert manifest["pending_series"] == ["calls", "puts"]
            for minute, series in ((4, "calls"), (5, "puts")):
                clock = series_page if series == "calls" else "16:10"
                result = read(
                    f"{hour}:0{minute}:00",
                    clock,
                    [
                        member(
                            series + "-1",
                            market="HK",
                            data_date=day,
                            instrument_type="option",
                            expiry_group=expiry,
                        ),
                    ],
                    page="series_components",
                    series=series,
                    series_identity=["HK", "option_series", series],
                    expiry_groups=[{"name": expiry, "count": 1}],
                )
        assert result["complete"] is True

    host.tick(f"{day}T16:00:00")
    submit(
        "board",
        "16:01:00",
        half,
        page=f"{day}T09:10+08:00",
        parent=same_version | {"version": "v0"},
    )
    host.tick(f"{day}T19:00:00")
    assert submit("board", "19:01:00", half)["candidates"] == [name]
    if scenario == "early-series":
        complete("19", "16:10", "12:10")
    else:
        complete("19", "12:10", "16:10")

    corrected_stamp = f"{day}T18:40+08:00" if scenario == "page-advance" else stamp
    host.tick(f"{day}T20:00:00")
    assert (
        submit("probe", "20:01:00", full, page=corrected_stamp)["scan_required"] is True
    )
    assert submit("board", "20:02:00", full, page=corrected_stamp)["candidates"] == []
    frozen = host.run_offline(
        visual_export_command(
            host,
            f"{day}T20:02:30+08:00",
            day=report_day,
            launched_at=f"{day}T16:00+08:00",
        ),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert frozen.returncode == 0, frozen.stderr
    pending = json.loads(frozen.stdout)["classes"][name]
    assert pending["raw_complete"] and not pending["complete"]
    assert pending["pending_rescan"] is True
    host.tick(f"{day}T21:00:00")
    fresh = same_version | {"version": "v2"}
    assert submit("board", "21:01:00", full, page=corrected_stamp, parent=fresh)[
        "candidates"
    ] == [name]
    complete("21", "16:10", "16:10")
    host.tick(f"{day}T22:00:00")
    result = submit("probe", "22:01:00", full, page=corrected_stamp, parent=fresh)
    assert result["status"] == "unchanged" and result["scan_required"] is False
    assert submit("board", "22:02:00", full, page=corrected_stamp, parent=fresh)[
        "candidates"
    ] == []


def test_hk_conflicting_verified_closes_cannot_use_earlier_builtin_half_day(host):
    day, report_day, name = "2026-12-24", "2026-12-25", "港股"
    proof = hk_correction_calendar(day, report_day)
    proofs = {
        "hk_equity": proof | {"session_closes": {day: "12:10"}},
        "HK": proof | {"session_closes": {day: "16:10"}},
    }
    scope = {
        "applicability": {
            "targets": dict.fromkeys(proofs, day),
            "target_evidence": proofs,
        },
    }
    parent = group(name, market="hk_equity", data_date=day, temperature="温")
    host.tick(f"{day}T16:00:00")
    host.skill(
        "board",
        board(
            f"{day}T16:01:00",
            f"{day}T09:10+08:00",
            [parent],
        )
        | scope,
    )
    host.tick(f"{day}T19:00:00")
    current = board(f"{day}T19:01:00", f"{day}T17:40+08:00", [parent]) | scope
    assert host.skill("board", current)["candidates"] == [name]

    def scan(minute, clock):
        return host.skill(
            "members",
            membership(
                name,
                f"{day}T19:{minute}:00",
                [member("00005", market="HK", data_date=day)],
                page_timestamp=f"{day}T{clock}+08:00",
            ),
        )

    early = scan("02", "12:10")
    assert_before_market_close(early, "00005")
    export = visual_export_command(
        host,
        f"{day}T19:10+08:00",
        day=report_day,
        launched_at=f"{day}T16:00+08:00",
    )
    replay = host.run_offline(export, capture_output=True, text=True, timeout=10)
    assert replay.returncode == 0, replay.stderr
    assert_before_market_close(json.loads(replay.stdout)["classes"][name], "00005")
    host.tick(f"{day}T20:00:00")
    updated = board(f"{day}T20:01:00", current["page_timestamp"], [
        parent | {"version": "confirmed-close"},
    ])
    assert host.skill("board", updated | scope)["candidates"] == [name]
    accepted = host.skill("members", membership(
        name, f"{day}T20:02:00", [member("00005", market="HK", data_date=day)],
        page_timestamp=f"{day}T16:10+08:00",
    ))
    assert accepted["complete"] and accepted["members"][0]["calendar_verified"]


SUBPOOL_DAY = "2026-12-09"
SUBPOOL_REPORT_DAY = "2026-12-10"


def subpool_board(host, action, parent, clock, *, calendar=None, page="17:40"):
    return host.skill(action, board(
        f"{SUBPOOL_DAY}T{clock}", f"{SUBPOOL_DAY}T{page}+08:00", [parent],
    ) | {"applicability": {"builtin": True} if calendar is None else calendar})


def open_subpool_board(host, name, *, market="HK", strength=17, temperature="凉",
                       calendar=None, hour="20"):
    row = group(
        name, market=market, strength=strength, temperature=temperature,
        version="v2", data_date=SUBPOOL_DAY,
    )
    host.tick(f"{SUBPOOL_DAY}T16:00")
    subpool_board(host, "board", row | {"version": "v1"}, "16:01", page="09:10",
                  calendar=calendar)
    host.tick(f"{SUBPOOL_DAY}T{hour}:00")
    current = subpool_board(host, "board", row, f"{hour}:01", calendar=calendar)
    assert current["candidates"] == [name]
    return row


def subpool_row(name, strength, temperature, *, market="HK", kind="industry", **extra):
    return dict(
        name=name, market=market, instrument_type=kind, strength=strength,
        temperature=temperature, removed=False, signals=[], source=f"frames/{name}.png",
    ) | extra


def subpool_directory(host, parent, clock, rows, **extra):
    return host.skill("members", membership(
        parent["name"], f"{SUBPOOL_DAY}T{clock}", rows, **extra,
    ))


def subpool_leaves(host, parent, clock, name, rows, *, identity=None, page="17:30"):
    return host.skill("members", membership(
        parent["name"], f"{SUBPOOL_DAY}T{clock}", rows,
        page="subpool_components", subpool=name,
        subpool_identity=identity or [parent["market"], "industry", name],
        page_timestamp=f"{SUBPOOL_DAY}T{page}+08:00",
    ))


def export_subpools(host, cutoff, *, cutoff_day=SUBPOOL_DAY, pool_input=None):
    result = host.run_offline(
        visual_export_command(
            host, f"{cutoff_day}T{cutoff}+08:00",
            day=SUBPOOL_REPORT_DAY, launched_at=f"{SUBPOOL_DAY}T16:00+08:00",
            pool_input=pool_input,
        ),
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.parametrize(
    ("parent_strength", "leaf_strength", "kind", "inverse"),
    [(20, 20, "industry", False), (80, 80, "industry", False),
     (20, 80, "etf_group", True)],
    ids=["short", "long", "inverse"],
)
def test_flat_leader_dead_selects_parent_and_subpool(
    host, parent_strength, leaf_strength, kind, inverse,
):
    parent = group(
        "港股", market="HK", strength=parent_strength, temperature="平",
        version="v2", data_date=SUBPOOL_DAY, signals=[],
    )
    host.tick(f"{SUBPOOL_DAY}T16:00")
    subpool_board(host, "board", parent | {"version": "v1"}, "16:01", page="09:10")
    host.tick(f"{SUBPOOL_DAY}T20:00")
    assert subpool_board(host, "board", parent, "20:01")["candidates"] == []
    host.tick(f"{SUBPOOL_DAY}T21:00")
    marked = parent | {"signals": ["龙头已死"]}
    assert subpool_board(host, "board", marked, "21:01")["candidates"] == ["港股"]
    flat = subpool_row("无信号", leaf_strength, "平", kind=kind, inverse_proxy=inverse)
    tagged = flat | {
        "name": "有信号", "signals": ["龙头已死"], "labels": [" 龙头已死 "],
    }
    opposite = tagged | {"name": "错误方向", "strength": 100 - leaf_strength}
    result = subpool_directory(host, marked, "21:02", [flat, tagged, opposite])
    assert result["pending_subpools"] == ["有信号"]


def test_flat_leader_dead_probe_and_partial_board_restart_direction_epoch(host):
    flat = group(
        "港股", market="HK", strength=20, temperature="平", version="v2",
        data_date=SUBPOOL_DAY, signals=[],
    )
    active = flat | {"signals": ["龙头已死"]}
    host.tick(f"{SUBPOOL_DAY}T16:00")
    subpool_board(host, "board", flat | {"version": "v1"}, "16:01", page="09:10")
    host.tick(f"{SUBPOOL_DAY}T20:00")
    assert subpool_board(host, "board", flat, "20:01")["candidates"] == []
    host.tick(f"{SUBPOOL_DAY}T21:00")
    absent = {key: value for key, value in flat.items() if key != "signals"}
    for row in (absent, active):
        probe = subpool_board(host, "probe", row, "21:01")
        assert (probe["scan_required"], probe["reason"]) == (True, "board_head_changed")
    assert subpool_board(host, "board", active, "21:02")["candidates"] == ["港股"]
    assert subpool_directory(host, active, "21:03", [
        subpool_row("冷门行业", 10, "凉"),
    ])["pending_subpools"] == ["冷门行业"]
    hit = member(
        "0700.HK", market="HK", instrument_type="stock", data_date=SUBPOOL_DAY,
        temperature="寒", strength=15, signals=["凉转寒"],
        detail_source="frames/0700-detail.png",
    )
    assert subpool_leaves(host, active, "21:04", "冷门行业", [hit])["complete"]
    assert export_subpools(host, "21:05")["classes"]["港股"]["complete"]

    host.tick(f"{SUBPOOL_DAY}T22:00")
    equivalent = absent | {"labels": [" 龙头已死 ", "龙头已死"]}
    assert subpool_board(host, "probe", equivalent, "22:01")["status"] == "unchanged"
    probe = subpool_board(host, "probe", flat, "22:02")
    assert (probe["scan_required"], probe["reason"]) == (True, "board_head_changed")
    submit_partial_subpool_board(host, flat, "22:03")
    revoked = export_subpools(host, "22:04")
    assert revoked["board"]["complete"] is False
    assert revoked["board_acquisition"]["rows"][0]["signals"] == []
    assert not revoked["classes"]["港股"]["complete"]
    assert revoked["classes"]["港股"]["subpool_coverage"]["direct_hits"] == []

    host.tick(f"{SUBPOOL_DAY}T23:00")
    assert subpool_board(host, "board", active, "23:01")["candidates"] == ["港股"]
    pending = export_subpools(host, "23:02")["classes"]["港股"]
    assert pending["pending_rescan"] is True
    assert pending["subpool_coverage"]["direct_hits"] == []


@pytest.mark.parametrize(
    "row_signals",
    [{"signals": "龙头已死"}, {"signals": [""]},
     {"signals": ["龙头已死"], "labels": []}, {"signals": None}],
    ids=["string", "blank", "conflict", "unreadable"],
)
def test_hourly_malformed_parent_signals_fail_closed(host, row_signals):
    parent = open_subpool_board(host, "港股")
    invalid = parent | row_signals
    host.tick(f"{SUBPOOL_DAY}T21:00")
    probe = subpool_board(host, "probe", invalid, "21:01")
    assert (probe["scan_required"], probe["reason"]) == (True, "board_head_changed")
    assert subpool_board(host, "board", invalid, "21:02")["candidates"] == []
    exported = export_subpools(host, "21:03")
    assert exported["board_acquisition"]["rows"][0]["signals"] is None

    if row_signals == {"signals": None}:
        return
    launch = visual_launch(host, SUBPOOL_REPORT_DAY)
    pool = visual_pool(host, launch, SUBPOOL_REPORT_DAY)
    archive = read_pool_fixture(pool)
    archive["board_observations"][-1]["rows"][0].update(row_signals)
    replay = isolated_legacy_pool(host, archive)
    rejected = host.run_offline(
        visual_export_command(
            host, f"{SUBPOOL_DAY}T21:03+08:00", day=SUBPOOL_REPORT_DAY,
            launched_at=f"{SUBPOOL_DAY}T16:00+08:00",
            pool_input=replay,
        ),
        capture_output=True, text=True, timeout=10,
    )
    assert rejected.returncode != 0
    assert "invalid visual board scope, rows or completeness" in rejected.stderr


CRYPTO_CLASS = "其他加密币大类"


def complete_crypto_subpool(host, parent, *, hour):
    directory = subpool_directory(
        host, parent, f"{hour}:03", [subpool_row("币种", 5, "凉", market="加密币")],
    )
    assert directory["pending_subpools"] == ["币种"]
    hit = member(
        "ONDO", market="加密币", instrument_type="crypto spot",
        data_date=SUBPOOL_DAY, temperature="寒",
        strength=15, signals=["凉转寒"], detail_source="frames/ondo-detail.png",
    )
    assert subpool_leaves(host, parent, f"{hour}:04", "币种", [hit])["complete"]


@pytest.mark.parametrize(
    ("withdrawal", "complete"),
    [
        ({"signals": [], "strength": None}, False),
        ({"signals": ["龙头已死"], "labels": ["平转热"]}, True),
        ({"signals": [""]}, False),
    ],
    ids=["flat-unreadable-strength", "full-conflict", "partial-malformed"],
)
def test_disqualifying_board_revokes_subpool_epoch_and_preserves_sibling(
    host, withdrawal, complete,
):
    from test_hourly_collection import control

    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_evidence import parent_class_entry_gap

    btc = group(
        CRYPTO_CLASS, market="加密币", strength=0, temperature="平", version="v2",
        data_date=SUBPOOL_DAY, signals=["龙头已死"],
    )
    hk = group(
        "港股", market="HK", strength=17, temperature="凉", version="v2",
        data_date=SUBPOOL_DAY,
    )

    def submit(action, clock, rows, *, complete=True, page="17:40"):
        return host.skill(action, board(
            f"{SUBPOOL_DAY}T{clock}", f"{SUBPOOL_DAY}T{page}+08:00", rows,
            complete=complete,
        ) | {"applicability": {"builtin": True}})

    host.tick(f"{SUBPOOL_DAY}T16:00")
    submit("board", "16:01", [row | {"version": "v1"} for row in (btc, hk)],
           page="09:10")
    host.tick(f"{SUBPOOL_DAY}T20:00")
    assert submit("board", "20:01", [btc, hk])["candidates"] == [CRYPTO_CLASS, "港股"]
    complete_short_subpool(host, hk)
    complete_crypto_subpool(host, btc, hour="20")
    before = export_subpools(host, "20:05")
    assert before["classes"][CRYPTO_CLASS]["complete"]
    assert [row["instrument_id"] for row in before["classes"][CRYPTO_CLASS][
        "subpool_coverage"
    ]["direct_hits"]] == ["ONDO"]
    assert before["classes"]["港股"]["complete"]

    host.tick(f"{SUBPOOL_DAY}T21:00")
    invalid = btc | withdrawal
    visible = [invalid, hk] if complete else [invalid]
    result = submit("board", "21:01", visible, complete=complete)
    assert result["candidates"] == []
    revoked = export_subpools(host, "21:02")
    assert revoked["board"]["complete"] is complete
    exported = {row["name"]: row for row in revoked["board"]["rows"]}
    expected_signals = [] if "strength" in withdrawal else None
    assert exported[CRYPTO_CLASS]["signals"] == expected_signals
    assert revoked["classes"][CRYPTO_CLASS]["complete"] is False
    assert revoked["classes"][CRYPTO_CLASS]["subpool_coverage"]["direct_hits"] == []
    assert revoked["classes"]["港股"]["complete"] is True

    if complete:
        cutoff = f"{SUBPOOL_DAY}T21:02+08:00"
        accepted = control().fresh_board(
            revoked["board_acquisition"], SUBPOOL_REPORT_DAY,
            visual_launch(host, SUBPOOL_REPORT_DAY), f"{SUBPOOL_DAY}T16:00+08:00",
            cutoff,
        )
        assert accepted["status"] == "complete"
        projection = {
            "selection_mode": "threshold-v1", "date": SUBPOOL_REPORT_DAY,
            "cutoff": cutoff, "board_version": accepted["board_version"],
            "collection": builtin_applicability(SUBPOOL_REPORT_DAY) | {
                "parent_board": {
                    "state": "verified", "source": "fixture/board",
                    "version": accepted["board_version"], "groups": accepted["rows"],
                    "observed_at": accepted["observed_at"], "temperature_schema": 1,
                },
            },
        }
        assert parent_class_entry_gap(projection, {
            "group": CRYPTO_CLASS, "direction": "short", "market": "加密币",
            "target_day": SUBPOOL_DAY,
        }) == "parent_class_temperature_unverified"

    host.tick(f"{SUBPOOL_DAY}T22:00")
    probe = submit("probe", "22:01", [btc, hk])
    assert probe["scan_required"] is True
    reason = "board_head_changed" if complete else "incomplete_baseline"
    assert probe["reason"] == reason
    assert submit("board", "22:02", [btc, hk])["candidates"] == [CRYPTO_CLASS]
    pending = export_subpools(host, "22:02")["classes"][CRYPTO_CLASS]
    assert pending["complete"] is False
    assert pending["subpool_coverage"]["direct_hits"] == []
    complete_crypto_subpool(host, btc, hour="22")
    assert export_subpools(host, "22:05")["classes"][CRYPTO_CLASS]["complete"] is True


def test_same_class_version_eligibility_crossing_survives_page_advances(host):
    flat = group(
        CRYPTO_CLASS, market="加密币", strength=0, temperature="平", version="v2",
        data_date=SUBPOOL_DAY, signals=[],
    )
    marked = flat | {"signals": ["龙头已死"]}
    host.tick(f"{SUBPOOL_DAY}T16:00")
    assert subpool_board(
        host, "board", flat, "16:01", page="09:00",
    )["candidates"] == []
    host.tick(f"{SUBPOOL_DAY}T20:00")
    selected = subpool_board(host, "board", marked, "20:01", page="09:50")
    assert selected["publishable_classes"] == [CRYPTO_CLASS]
    assert selected["candidates"] == [CRYPTO_CLASS]
    host.tick(f"{SUBPOOL_DAY}T21:00")
    assert subpool_board(
        host, "board", marked, "21:01", page="10:50",
    )["candidates"] == [CRYPTO_CLASS]
    complete_crypto_subpool(host, marked, hour="21")
    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(
        host, "board", marked, "22:01", page="11:50",
    )["candidates"] == []
    assert export_subpools(host, "22:02")["classes"][CRYPTO_CLASS]["complete"] is True


@pytest.mark.parametrize(
    "other_scope",
    [{"directory_group": "其他币", "breadcrumb": "金融资产 > 其他币"}, {}],
    ids=["other-directory", "absent-breadcrumb"],
)
def test_subpool_provenance_change_rebinds_manifest_and_leaves(host, other_scope):
    parent = open_subpool_board(host, CRYPTO_CLASS, market="加密币", strength=0)
    original = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    names = ["币种", "加密股"]
    rows = [subpool_row(name, 5, "凉", market="加密币") for name in names]
    hit = member(
        "ONDO", market="加密币", instrument_type="spot",
        data_date=SUBPOOL_DAY, temperature="寒",
        strength=15, signals=["凉转寒"], detail_source="frames/ondo-detail.png",
    )
    assert subpool_directory(
        host, parent, "20:02", rows, **original,
    )["pending_subpools"] == names
    assert subpool_leaves(
        host, parent, "20:03", "币种", [hit],
    )["pending_subpools"] == ["加密股"]
    assert subpool_directory(
        host, parent, "20:04", rows, **original,
    )["pending_subpools"] == ["加密股"]
    conflict = subpool_directory(host, parent, "20:04", rows, **other_scope)
    assert conflict["status"] == "unverified" and conflict["complete"] is False
    replacement = subpool_directory(host, parent, "20:05", rows, **other_scope)
    assert replacement["status"] == "subpools_pending" and not replacement["complete"]
    assert replacement["pending_subpools"] == names

    before = export_subpools(host, "20:04")["classes"][CRYPTO_CLASS]
    assert before["subpool_coverage"]["completed_subpools"] == ["币种"]
    assert before["subpool_coverage"]["breadcrumb"] == original["breadcrumb"]
    assert len(before["subpool_coverage"]["direct_hits"]) == 1
    after = export_subpools(host, "20:05")["classes"][CRYPTO_CLASS]
    assert after["complete"] is False
    assert after["subpool_coverage"]["direct_hits"] == []
    assert after["subpool_coverage"].get("breadcrumb") == other_scope.get("breadcrumb")

    assert subpool_leaves(
        host, parent, "20:06", "币种", [hit],
    )["pending_subpools"] == ["加密股"]
    assert subpool_leaves(
        host, parent, "20:07", "加密股", [hit | {"signals": []}],
    )["complete"]
    exported = export_subpools(host, "20:08")
    final = exported["classes"][CRYPTO_CLASS]
    assert final["complete"] is True
    assert [row["instrument_id"] for row in final["subpool_coverage"][
        "direct_hits"
    ]] == ["ONDO"]
    first_leaf, second_leaf, _ = exported["subpool_observations"]
    for key in original:
        assert first_leaf[key] == original[key]
        assert second_leaf.get(key) == final["subpool_coverage"].get(key)
        assert second_leaf.get(key) == other_scope.get(key)


def test_partial_subpool_directory_change_requires_a_fresh_manifest(host):
    parent = open_subpool_board(host, CRYPTO_CLASS, market="加密币", strength=0)
    scope_a = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    scope_b = {"directory_group": "其他币", "breadcrumb": "金融资产 > 其他币"}
    rows = [subpool_row(name, 5, "凉", market="加密币") for name in ("S1", "S2")]
    hit = member(
        "ONDO", market="加密币", instrument_type="spot", data_date=SUBPOOL_DAY,
        temperature="寒", strength=15, signals=["凉转寒"],
        detail_source="frames/ondo-detail.png",
    )
    assert subpool_directory(
        host, parent, "20:02", rows, **scope_a,
    )["pending_subpools"] == ["S1", "S2"]
    assert subpool_leaves(host, parent, "20:03", "S1", [hit])["pending_subpools"] == [
        "S2",
    ]
    conflict = subpool_directory(
        host, parent, "20:02", rows[:1], complete=False, **scope_b,
    )
    assert conflict["status"] == "unverified" and conflict["complete"] is False
    same = subpool_directory(
        host, parent, "20:04", rows[:1], complete=False, **scope_a,
    )
    assert same["status"] == "partial" and same["pending_subpools"] == ["S2"]
    before = export_subpools(host, "20:04")["classes"][CRYPTO_CLASS]["subpool_coverage"]
    assert before["completed_subpools"] == ["S1"]
    assert [row["instrument_id"] for row in before["direct_hits"]] == ["ONDO"]

    replacement = subpool_directory(
        host, parent, "20:05", rows[:1], complete=False, **scope_b,
    )
    assert replacement["status"] == "partial" and replacement["complete"] is False
    assert replacement["pending_subpools"] == []
    blocked = subpool_leaves(host, parent, "20:06", "S2", [hit])
    assert blocked["status"] == "unverified" and blocked["complete"] is False
    after = export_subpools(host, "20:06")["classes"][CRYPTO_CLASS]
    assert after["complete"] is False
    assert after["subpool_coverage"]["breadcrumb"] == scope_b["breadcrumb"]
    assert after["subpool_coverage"]["direct_hits"] == []
    assert subpool_directory(
        host, parent, "20:07", rows, **scope_b,
    )["pending_subpools"] == ["S1", "S2"]


@pytest.mark.parametrize(
    "invalid_scope",
    [{"directory_group": "其他币", "breadcrumb": "金融资产 > 其他币"},
     {"directory_group": 3}, {"breadcrumb": " "}],
    ids=["different-directory", "non-text-group", "blank-breadcrumb"],
)
def test_subpool_leaf_explicit_provenance_must_match_manifest(host, invalid_scope):
    parent = open_subpool_board(host, CRYPTO_CLASS, market="加密币", strength=0)
    location = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    assert subpool_directory(
        host, parent, "20:02", [subpool_row("S1", 5, "凉", market="加密币")],
        **location,
    )["pending_subpools"] == ["S1"]
    hit = member(
        "ONDO", market="加密币", instrument_type="spot", data_date=SUBPOOL_DAY,
        temperature="寒", strength=15, signals=["凉转寒"],
        detail_source="frames/ondo-detail.png",
    )
    leaf = {
        "page": "subpool_components", "subpool": "S1",
        "subpool_identity": ["加密币", "industry", "S1"],
    }
    rejected = host.skill("members", membership(
        CRYPTO_CLASS, f"{SUBPOOL_DAY}T20:03", [hit], **leaf, **invalid_scope,
    ))
    assert rejected["status"] == "unverified" and rejected["complete"] is False
    before = export_subpools(host, "20:03")
    assert "subpool_observations" not in before
    accepted = host.skill("members", membership(
        CRYPTO_CLASS, f"{SUBPOOL_DAY}T20:04", [hit], **leaf, **location,
    ))
    assert accepted["status"] == "complete" and accepted["complete"] is True
    [record] = export_subpools(host, "20:05")["subpool_observations"]
    assert {key: record[key] for key in location} == location


def test_offline_partial_subpool_directory_preserves_only_matching_completion(host):
    parent = open_subpool_board(host, CRYPTO_CLASS, market="加密币", strength=0)
    scope_a = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    scope_b = {"directory_group": "其他币", "breadcrumb": "金融资产 > 其他币"}
    assert subpool_directory(
        host, parent, "20:02", [subpool_row("S1", 5, "凉", market="加密币")],
        **scope_a,
    )["pending_subpools"] == ["S1"]
    hit = member(
        "ONDO", market="加密币", instrument_type="spot", data_date=SUBPOOL_DAY,
        temperature="寒", strength=15, signals=["凉转寒"],
        detail_source="frames/ondo-detail.png",
    )
    assert subpool_leaves(host, parent, "20:03", "S1", [hit])["complete"]

    # Model a later partial read in the replay archive. The live collector
    # stops accepting members after completion for the current board.
    launch = visual_launch(host, SUBPOOL_REPORT_DAY)
    path = visual_pool(host, launch, SUBPOOL_REPORT_DAY)
    pool = read_pool_fixture(path)
    [manifest] = pool["member_observations"]
    for clock, location in (("20:04", scope_a), ("20:05", scope_b)):
        pool["member_observations"].append(manifest | location | {
            "observed_at": f"{SUBPOOL_DAY}T{clock}:00+08:00", "complete": False,
            "tail_seen": False, "tail_evidence": None, "member_count": 2,
            "source": f"frames/partial-directory-{clock}.png",
        })
    pool_input = isolated_legacy_pool(host, pool)
    for clock in ("20:03", "20:04"):
        original = export_subpools(host, clock, pool_input=pool_input)["classes"][
            CRYPTO_CLASS
        ]
        assert original["complete"] is True
        assert original["subpool_coverage"]["breadcrumb"] == scope_a["breadcrumb"]
        assert len(original["subpool_coverage"]["direct_hits"]) == 1

    classes = export_subpools(host, "20:05", pool_input=pool_input)["classes"]
    changed = classes[CRYPTO_CLASS]
    assert changed["complete"] is False and changed["pending_rescan"] is True
    assert changed["subpool_coverage"]["breadcrumb"] == scope_b["breadcrumb"]
    assert changed["subpool_coverage"]["direct_hits"] == []


@pytest.mark.parametrize(
    ("admission", "started"),
    [("version", True), ("crossing", True), ("crossing", False)],
    ids=["version-subpool", "crossing-subpool", "crossing-queued"],
)
def test_lagging_composite_pending_subpools_survive_same_version_page_advance(
    host, admission, started,
):
    from trend_v3.market_calendars import builtin_applicability

    calendar = builtin_applicability(SUBPOOL_REPORT_DAY)
    scope = {
        field: {"HK": calendar[field]["HK"]}
        for field in ("targets", "target_evidence")
    }
    name = "老登资产代表"
    row = group(
        name, market=None, strength=80, temperature="平", version="v2",
        data_date="2026-12-08", indicator=None, signals=["龙头已死"],
    )
    baseline = row | ({"version": "v1"} if admission == "version" else {"signals": []})
    rows = [subpool_row(name, 80, "温") for name in ("S1", "S2")]

    def submit(clock, page, parent):
        return subpool_board(host, "board", parent, clock, calendar=scope, page=page)

    def leaves(clock, subpool):
        leaf = member(
            "0700.HK", market="HK", instrument_type="stock", data_date=SUBPOOL_DAY,
            temperature="热", signals=["温转热"],
            detail_source="frames/0700-detail.png",
        )
        return subpool_leaves(
            host, row, clock, subpool, [leaf], identity=["HK", "industry", subpool],
        )

    host.tick(f"{SUBPOOL_DAY}T16:00")
    assert submit("16:01", "09:10", baseline)["candidates"] == (
        [name] if admission == "version" else []
    )
    host.tick(f"{SUBPOOL_DAY}T20:00")
    assert submit("20:01", "17:40", row)["candidates"] == [name]
    if started:
        assert subpool_directory(
            host, row, "20:02", rows,
        )["pending_subpools"] == ["S1", "S2"]
        assert leaves("20:03", "S1")["pending_subpools"] == ["S2"]

    host.tick(f"{SUBPOOL_DAY}T21:00")
    assert submit("21:01", "20:40", row)["candidates"] == [name]
    if not started:
        assert subpool_directory(
            host, row, "21:02", rows,
        )["pending_subpools"] == ["S1", "S2"]
        assert leaves("21:03", "S1")["pending_subpools"] == ["S2"]
    result = leaves("21:04", "S2")
    assert result["status"] == "complete" and result["complete"] is True
    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert submit("22:01", "21:40", row)["candidates"] == []
    exported = export_subpools(host, "22:02")["classes"][name]
    assert exported["complete"] is True
    assert exported["subpool_coverage"]["completed_subpools"] == ["S1", "S2"]


@pytest.mark.parametrize("advance", [False, True], ids=["same-slot", "next-slot"])
def test_replacement_directory_rejects_replay_and_keeps_version_candidate(
    host, advance,
):
    parent = open_subpool_board(host, CRYPTO_CLASS, market="加密币", strength=0)
    scope_a = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    scope_b = {"directory_group": "其他币", "breadcrumb": "金融资产 > 其他币"}
    rows = [
        subpool_row(name, 10, "凉", market="加密币", kind="crypto_group")
        for name in ("S1", "S2")
    ]
    hit = member(
        "ONDO", market="加密币", instrument_type="spot", data_date=SUBPOOL_DAY,
        temperature="寒", strength=15, signals=["凉转寒"],
        detail_source="frames/ondo-detail.png",
    )

    def leaf(clock, name, value):
        return subpool_leaves(
            host, parent, clock, name, [value],
            identity=["加密币", "crypto_group", name],
        )

    assert subpool_directory(
        host, parent, "20:02", rows, **scope_a,
    )["pending_subpools"] == ["S1", "S2"]
    assert leaf("20:03", "S1", hit)["pending_subpools"] == ["S2"]
    partial = subpool_directory(
        host, parent, "20:05", rows[:1], complete=False, **scope_b,
    )
    assert partial["status"] == "partial" and partial["pending_subpools"] == []

    if advance:
        host.tick(f"{SUBPOOL_DAY}T21:00")
        assert subpool_board(
            host, "board", parent, "21:01", page="20:40",
        )["candidates"] == [CRYPTO_CLASS]
    else:
        for clock in ("20:02", "20:05"):
            replay = subpool_directory(host, parent, clock, rows, **scope_a)
            assert replay == {"status": "unverified", "complete": False}

    hour = "21" if advance else "20"
    assert leaf(f"{hour}:06", "S2", hit) == {"status": "unverified", "complete": False}
    assert subpool_directory(
        host, parent, f"{hour}:07", rows, **scope_b,
    )["pending_subpools"] == ["S1", "S2"]
    assert leaf(f"{hour}:08", "S1", hit | {"signals": []})["pending_subpools"] == [
        "S2",
    ]
    assert leaf(f"{hour}:09", "S2", hit | {"instrument_id": "NVDA"})["complete"]
    before = export_subpools(host, "20:04")["classes"][CRYPTO_CLASS]["subpool_coverage"]
    assert before["breadcrumb"] == scope_a["breadcrumb"]
    assert [member["instrument_id"] for member in before["direct_hits"]] == ["ONDO"]
    after = export_subpools(host, f"{hour}:10")["classes"][CRYPTO_CLASS]
    assert after["complete"] is True
    assert after["subpool_coverage"]["breadcrumb"] == scope_b["breadcrumb"]
    assert [
        member["instrument_id"] for member in after["subpool_coverage"]["direct_hits"]
    ] == ["NVDA"]
    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(
        host, "board", parent, "22:01", page="21:40",
    )["candidates"] == []


@pytest.mark.parametrize("surface", ["live", "offline"])
def test_partial_direct_read_supersedes_directory_without_mixing_members(host, surface):
    parent = open_subpool_board(host, CRYPTO_CLASS, market="加密币", strength=0)
    directory = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    rows = [
        subpool_row(name, 10, "凉", market="加密币", kind="crypto_group")
        for name in ("S1", "S2")
    ]
    btc = member(
        "BTC", market="加密币", instrument_type="spot", data_date=SUBPOOL_DAY,
    )
    assert subpool_directory(
        host, parent, "20:01:30", [btc | {"instrument_id": "OLD"}], complete=False,
    )["status"] == "partial"
    assert subpool_directory(
        host, parent, "20:02", rows, **directory,
    )["pending_subpools"] == ["S1", "S2"]
    leaf = btc | {
        "instrument_id": "ONDO", "temperature": "寒", "strength": 15,
        "signals": ["凉转寒"],
        "detail_source": "frames/ondo-detail.png",
    }
    assert subpool_leaves(
        host, parent, "20:03", "S1", [leaf], identity=["加密币", "crypto_group", "S1"],
    )["pending_subpools"] == ["S2"]
    direct = subpool_directory(host, parent, "20:04", [btc], complete=False)
    assert direct["status"] == "partial" and direct["complete"] is False
    if surface == "live":
        assert subpool_leaves(
            host, parent, "20:05", "S2", [leaf],
            identity=["加密币", "crypto_group", "S2"],
        ) == {"status": "unverified", "complete": False}
        assert subpool_directory(
            host, parent, "20:02", rows, **directory,
        ) == {"status": "unverified", "complete": False}
        assert subpool_directory(
            host, parent, "20:03:30", [btc | {"instrument_id": "OLD"}],
        ) == {"status": "unverified", "complete": False}

    earlier = export_subpools(host, "20:03")["classes"][CRYPTO_CLASS]
    assert earlier["subpool_coverage"]["completed_subpools"] == ["S1"]
    assert [row["instrument_id"] for row in earlier["subpool_coverage"][
        "direct_hits"
    ]] == ["ONDO"]
    after = export_subpools(host, "20:04")["classes"][CRYPTO_CLASS]
    assert after["complete"] is False
    assert [(row["instrument_id"], row["instrument_type"]) for row in after[
        "members"
    ]] == [("BTC", "spot")]
    assert subpool_directory(host, parent, "20:06", [btc])["complete"]
    final = export_subpools(host, "20:07")["classes"][CRYPTO_CLASS]
    assert final["complete"] is True
    assert [row["instrument_id"] for row in final["members"]] == ["BTC"]


@pytest.mark.parametrize("partial_clock", ["20:03", "20:02"], ids=["later", "tie"])
def test_partial_directory_supersedes_direct_completion_in_replay(host, partial_clock):
    parent = open_subpool_board(host, CRYPTO_CLASS, market="加密币", strength=0)
    btc = member(
        "BTC", market="加密币", instrument_type="spot", data_date=SUBPOOL_DAY,
    )
    assert subpool_directory(host, parent, "20:02", [btc])["complete"]

    # A completed live candidate can no longer accept members. Replay can
    # still encounter a partial or conflicting record in an older archive.
    launch = visual_launch(host, SUBPOOL_REPORT_DAY)
    path = visual_pool(host, launch, SUBPOOL_REPORT_DAY)
    pool = read_pool_fixture(path)
    [direct] = pool["member_observations"]
    pool["member_observations"].append(direct | {
        "subpool_directory": True, "direction": "short", "directory_group": "加密币",
        "breadcrumb": "金融资产 > 加密币", "complete": False,
        "observed_at": f"{SUBPOOL_DAY}T{partial_clock}:00+08:00",
        "tail_seen": False, "tail_evidence": None, "member_count": 2,
        "members": [
            subpool_row("S1", 10, "凉", market="加密币") | {"instrument_id": "S1"},
        ],
    })
    pool_input = isolated_legacy_pool(host, pool)
    if partial_clock != "20:02":
        classes = export_subpools(host, "20:02", pool_input=pool_input)["classes"]
        before = classes[CRYPTO_CLASS]
        assert before["complete"] is True
        assert [row["instrument_id"] for row in before["members"]] == ["BTC"]
    classes = export_subpools(host, "20:03", pool_input=pool_input)["classes"]
    after = classes[CRYPTO_CLASS]
    assert after["complete"] is False and after["pending_rescan"] is True
    assert after["subpool_coverage"]["directory_group"] == "加密币"
    assert after["subpool_coverage"]["direct_hits"] == []
    assert [row["instrument_id"] for row in after["members"]] == ["S1"]


def test_partial_subpool_directory_replaces_pending_option_series(host):
    parent = open_subpool_board(host, "港股", strength=85, temperature="温")
    series = member(
        "SERIES", market="HK", instrument_type="option_series", data_date=SUBPOOL_DAY,
        signals=["温转热"],
    )
    assert subpool_directory(
        host, parent, "20:02", [series],
    )["pending_series"] == ["SERIES"]
    rows = [subpool_row("S1", 85, "温")]
    partial = subpool_directory(host, parent, "20:04", rows, complete=False)
    assert partial["status"] == "partial" and partial["complete"] is False
    expiry = "2027年01月"
    old_leaf = host.skill("members", membership(
        "港股", f"{SUBPOOL_DAY}T20:05",
        [member("HK.1", market="HK", instrument_type="option", data_date=SUBPOOL_DAY,
                expiry_group=expiry)],
        page="series_components", series="SERIES",
        series_identity=["HK", "option_series", "SERIES"],
        expiry_groups=[{"name": expiry, "count": 1}],
    ))
    assert old_leaf == {"status": "unverified", "complete": False}
    assert subpool_directory(
        host, parent, "20:06", rows,
    )["pending_subpools"] == ["S1"]


@pytest.mark.parametrize("state", ["withdrawn", "restored"])
def test_parent_direction_cycle_keeps_superseded_direct_page_out_of_replay(host, state):
    parent = group(
        CRYPTO_CLASS, market="加密币", strength=0, temperature="平", version="v2",
        data_date=SUBPOOL_DAY, signals=["龙头已死"],
    )
    flat = parent | {"signals": []}
    directory = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    rows = [subpool_row("S1", 10, "凉", market="加密币")]
    old = member(
        "OLD", market="加密币", instrument_type="spot", data_date=SUBPOOL_DAY,
    )
    host.tick(f"{SUBPOOL_DAY}T16:00")
    subpool_board(host, "board", parent | {"version": "v1"}, "16:01", page="09:00")
    host.tick(f"{SUBPOOL_DAY}T17:00")
    assert subpool_board(
        host, "board", parent, "17:01", page="16:40",
    )["candidates"] == [CRYPTO_CLASS]
    assert subpool_directory(host, parent, "17:02", [old])["complete"]
    historical = export_subpools(host, "17:03")["classes"][CRYPTO_CLASS]
    assert historical["complete"] is True
    assert [row["instrument_id"] for row in historical["members"]] == ["OLD"]
    host.tick(f"{SUBPOOL_DAY}T18:00")
    assert subpool_board(host, "board", flat, "18:01", page="17:40")["candidates"] == []
    host.tick(f"{SUBPOOL_DAY}T19:00")
    assert subpool_board(
        host, "board", parent, "19:01", page="18:40",
    )["candidates"] == [CRYPTO_CLASS]
    first = export_subpools(host, "19:01")["classes"][CRYPTO_CLASS]
    assert first["complete"] is False and first["pending_rescan"] is True
    assert first["raw_complete"] is True
    assert [row["instrument_id"] for row in first["members"]] == ["OLD"]
    assert first["drilldown_candidates"] == []
    partial = subpool_directory(
        host, parent, "19:02", rows, complete=False, **directory,
    )
    assert partial["status"] == "partial" and partial["complete"] is False
    superseded = export_subpools(host, "19:03")["classes"][CRYPTO_CLASS]
    assert superseded["complete"] is False and superseded["pending_rescan"] is True
    assert [row["instrument_id"] for row in superseded["members"]] == ["S1"]

    host.tick(f"{SUBPOOL_DAY}T20:00")
    assert subpool_board(host, "board", flat, "20:01", page="19:40")["candidates"] == []
    if state == "withdrawn":
        snapshot = export_subpools(host, "20:02")["classes"][CRYPTO_CLASS]
        assert snapshot["complete"] is False and snapshot["pending_rescan"] is True
        assert [row["instrument_id"] for row in snapshot["members"]] == ["S1"]
        assert snapshot["subpool_coverage"]["direct_hits"] == []

    host.tick(f"{SUBPOOL_DAY}T21:00")
    assert subpool_board(
        host, "board", parent, "21:01", page="20:40",
    )["candidates"] == [CRYPTO_CLASS]
    snapshot = export_subpools(host, "21:02")["classes"][CRYPTO_CLASS]
    assert snapshot["complete"] is False and snapshot["pending_rescan"] is True
    assert [row["instrument_id"] for row in snapshot["members"]] == ["S1"]
    assert snapshot["subpool_coverage"]["direct_hits"] == []
    assert subpool_directory(
        host, parent, "21:03", rows, **directory,
    )["pending_subpools"] == ["S1"]
    hit = member(
        "ONDO", market="加密币", instrument_type="spot", data_date=SUBPOOL_DAY,
        temperature="寒", strength=15, signals=["凉转寒"],
        detail_source="frames/ondo-detail.png",
    )
    assert subpool_leaves(host, parent, "21:04", "S1", [hit])["complete"]
    final = export_subpools(host, "21:05")["classes"][CRYPTO_CLASS]
    assert final["complete"] is True
    assert [row["instrument_id"] for row in final["subpool_coverage"][
        "direct_hits"
    ]] == ["ONDO"]


def test_subpool_same_capture_correction_only_before_manifest_invalidation(host):
    parent = open_subpool_board(host, CRYPTO_CLASS, market="加密币", strength=0)
    scope_a = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    scope_b = {"directory_group": "其他币", "breadcrumb": "金融资产 > 其他币"}
    rows = [subpool_row(name, 10, "凉", market="加密币") for name in ("S1", "S2")]
    partial = subpool_directory(
        host, parent, "20:02", rows, **scope_a, tail_evidence=None,
    )
    assert partial["status"] == "partial" and partial["pending_subpools"] == []
    corrected = subpool_directory(host, parent, "20:02", rows, **scope_a)
    assert corrected["status"] == "subpools_pending"
    assert corrected["pending_subpools"] == ["S1", "S2"]

    replacement = subpool_directory(
        host, parent, "20:05", rows, **scope_b, tail_evidence=None,
    )
    assert replacement["status"] == "partial" and replacement["pending_subpools"] == []
    denied = {"status": "unverified", "complete": False}
    assert subpool_directory(host, parent, "20:02", rows, **scope_a) == denied
    assert subpool_directory(host, parent, "20:05", rows, **scope_a) == denied
    assert subpool_directory(host, parent, "20:05", rows, **scope_b) == denied
    fresh = subpool_directory(host, parent, "20:06", rows, **scope_b)
    assert fresh["status"] == "subpools_pending"
    assert fresh["pending_subpools"] == ["S1", "S2"]


def test_crypto_breadcrumb_directory_exports_direct_crypto_hits(host):
    basis, day = "2026-12-10", "2026-12-11"
    parent = group(
        CRYPTO_CLASS, market="加密币", strength=0, temperature="平", version="v2",
        data_date=basis, signals=["龙头已死"],
    )
    applicability = {"applicability": {"builtin": True}}
    host.tick(f"{basis}T16:00")
    host.skill("board", board(
        f"{basis}T16:01", f"{basis}T09:10+08:00", [parent | {"version": "v1"}],
    ) | applicability)
    host.tick(f"{day}T09:00")
    selected = host.skill("board", board(
        f"{day}T09:50", f"{day}T09:50+08:00", [parent],
    ) | applicability)
    assert selected["candidates"] == selected["publishable_classes"] == [CRYPTO_CLASS]
    location = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    rows = [
        subpool_row("代币化美股", 19, "凉", market="加密币", section_group="分类"),
        subpool_row(
            "实用代币", 20, "平", market="加密币", kind="crypto_group",
            signals=["龙头已死"], section_group="分类",
        ),
        subpool_row("平温", 0, "平", market="加密币", section_group="分类"),
        subpool_row("超门槛", 21, "寒", market="加密币", section_group="分类"),
    ]
    directory = dict(
        subpool_directory=True, section_groups=[{"name": "分类", "count": 4}],
    ) | location
    invalid = host.skill("members", membership(
        CRYPTO_CLASS, f"{day}T09:51", rows, **(directory | {"directory_group": 1}),
    ))
    assert invalid["status"] == "unverified" and invalid["complete"] is False
    result = host.skill("members", membership(
        CRYPTO_CLASS, f"{day}T09:52", rows, **directory,
    ))
    assert result["pending_subpools"] == ["代币化美股", "实用代币"]
    for clock, directory_row, codes in zip(
        ["09:53", "09:54"], rows[:2], [("SOXL", "NVDA"), ("ONDO",)], strict=True,
    ):
        leaves = [
            member(
                code, market="加密币", instrument_type="crypto spot",
                data_date=basis, temperature="冻" if code == "ONDO" else "寒",
                strength=15, signals=["凉转寒"],
                detail_source=f"frames/{code}-detail.png",
            )
            for code in codes
        ]
        name, kind = directory_row["name"], directory_row["instrument_type"]
        result = host.skill("members", membership(
            CRYPTO_CLASS, f"{day}T{clock}", leaves,
            page="subpool_components", subpool=name,
            subpool_identity=["加密币", kind, name],
        ))
    assert result["complete"] is True
    result = host.run_offline(
        visual_export_command(
            host, f"{day}T09:55+08:00", day=day, launched_at=f"{basis}T16:00+08:00",
        ),
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert exported["board_acquisition"]["rows"][0]["signals"] == ["龙头已死"]
    pool = visual_pool(host, visual_launch(host, day), day)
    [observed] = read_pool_fixture(pool)["member_observations"]
    scan = exported["classes"][CRYPTO_CLASS]
    assert scan["complete"] is True
    coverage = scan["subpool_coverage"]
    for key, value in location.items():
        assert observed[key] == coverage[key] == value
    assert coverage["inverse_proxy_hits"] == []
    assert {
        (hit["instrument_id"], hit["market"], hit["proxy_mode"])
        for hit in coverage["direct_hits"]
    } == {(code, "加密币", "direct") for code in ("SOXL", "ONDO", "NVDA")}


@pytest.mark.parametrize("gap", [
    None, "hit-date", "hit-detail", "pre-close", "section-count", "invalid-breadcrumb",
])
def test_expanded_crypto_class_components_bind_undated_non_hits_to_close(host, gap):
    basis, day = "2026-12-10", "2026-12-11"
    parent = group(
        CRYPTO_CLASS, market="加密币", strength=0, temperature="平", version="v2",
        data_date=basis, signals=["龙头已死"],
    )
    applicability = {"applicability": {"builtin": True}}
    host.tick(f"{basis}T16:00")
    host.skill("board", board(
        f"{basis}T16:01", f"{basis}T09:10+08:00", [parent | {"version": "v1"}],
    ) | applicability)
    host.tick(f"{day}T09:00")
    selected = host.skill("board", board(
        f"{day}T09:50", f"{day}T09:50+08:00", [parent],
    ) | applicability)
    assert selected["candidates"] == [CRYPTO_CLASS]

    hits = {"NVDA": "凉", "SOXL": "寒", "ONDO": "冻"} | {
        f"HIT-{i}": "平" for i in range(6)
    }
    rows = [
        member(
            code, data_date=basis, market="加密币", instrument_type="crypto spot",
            temperature=temperature, strength=15, signals=["凉转寒"],
            detail_source=f"frames/{code}-detail.png", section_group="标的组0",
        ) | {"code": code}
        for code, temperature in hits.items()
    ]
    rows.extend(
        member(
            f"NON-HIT-{i}", data_date=None, market="加密币",
            instrument_type="crypto spot", section_group=f"标的组{1 + i // 12}",
        )
        for i in range(84)
    )
    counts = [{"name": "标的组0", "count": 9}]
    counts.extend({"name": f"标的组{i}", "count": 12} for i in range(1, 8))
    location = {"directory_group": "加密币", "breadcrumb": "金融资产 > 加密币"}
    page_stamp = f"{day}T09:50:00+08:00"
    displayed = "12/11 09:50"
    if gap == "hit-date":
        rows[0]["data_date"] = None
    elif gap == "hit-detail":
        del rows[0]["detail_source"]
    elif gap == "pre-close":
        page_stamp = f"{basis}T23:59:00+08:00"
        displayed = "12/10 23:59"
    elif gap == "section-count":
        counts[0]["count"] += 1
    elif gap == "invalid-breadcrumb":
        location["breadcrumb"] = ["金融资产", "加密币"]
    live = host.skill("members", membership(
        CRYPTO_CLASS, f"{day}T09:51", rows, class_version="v2",
        page_timestamp=displayed, page_time_iso=page_stamp, section_groups=counts,
        subpool_directory=False, **location,
    ))
    if gap == "invalid-breadcrumb":
        assert live["complete"] is False
        assert not live.get("members")
        return
    complete = gap in (None, "pre-close")
    expected_status = "complete" if complete else "partial"
    assert live["status"] == expected_status and live["complete"] is complete
    assert "pending_subpools" not in live

    result = host.run_offline(
        visual_export_command(
            host, f"{day}T09:52+08:00", day=day, launched_at=f"{basis}T16:00+08:00",
        ),
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    visual = json.loads(result.stdout)
    exported = visual["classes"][CRYPTO_CLASS]
    assert exported["complete"] is complete
    if gap == "pre-close":
        for reading in (live, exported):
            assert_before_market_close(reading, "NVDA")
        target = host.root / "reports" / day / f"{day}.json"
        assert json.loads(target.read_bytes())["classes"][CRYPTO_CLASS]["assets"] == []
    if gap:
        return

    pool = visual_pool(host, visual_launch(host, day), day)
    [archived] = read_pool_fixture(pool)["member_observations"]
    [exported_observation] = visual["member_observations"]
    assert [row["data_date"] for row in archived["members"] if "凉转寒" not in row[
        "signals"
    ]] == [None] * 84
    for reading in (live, exported, exported_observation):
        members = reading["members"]
        assert len(members) == 93
        found = {
            row["instrument_id"]: row for row in members if "凉转寒" in row["signals"]
        }
        assert {code: row["temperature"] for code, row in found.items()} == hits
        for code, row in found.items():
            assert row["data_date"] == basis and row["code"] == code
            assert fixture_frame_content(host, day, row["detail_source"]) == (
                f"frames/{code}-detail.png"
            )
            assert row["section_group"] == "标的组0"
            assert "date_verified_by" not in row
        assert all(
            row["data_date"] is None and row["date_verified_by"] == "page_close_floor"
            for row in members if row["instrument_id"] not in hits
        )
    assert {key: archived[key] for key in location} == location
    assert archived["section_groups"] == counts
    assert {key: exported_observation[key] for key in location} == location
    assert exported_observation["section_groups"] == counts


def test_hourly_subpool_hk_multi_group_zero_hit_completion(host):
    parent = open_subpool_board(host, "港股")
    sections = {
        "消费与出行": [("食品饮料", 96, "温"), ("零售与商贸", 22, "寒")],
        "互联网与传媒": [
            ("传媒娱乐与广告", 8, "凉"), ("软件与云服务", 12, "凉"),
            ("电商与本地生活", 16, "凉"), ("AI与数据服务", 24, "凉"),
        ],
        "边界": [("边界平温行业", 20, "平"), ("边界凉温行业", 20, "凉")],
    }
    rows = [
        subpool_row(*row, section_group=name)
        for name, entries in sections.items() for row in entries
    ]
    counts = [{"name": name, "count": len(entries)}
              for name, entries in sections.items()]
    partial = subpool_directory(
        host, parent, "20:02", rows[:2], section_groups=counts, complete=False,
    )
    assert partial["status"] == "partial" and partial["complete"] is False
    grouped = membership("港股", f"{SUBPOOL_DAY}T20:03", rows, section_groups=counts)
    del grouped["member_count"]
    pending = host.skill("members", grouped)
    required = ["传媒娱乐与广告", "软件与云服务", "电商与本地生活", "边界凉温行业"]
    assert pending["status"] == "subpools_pending" and pending["complete"] is False
    assert pending["pending_subpools"] == required

    host.tick(f"{SUBPOOL_DAY}T21:00")
    probe = subpool_board(host, "probe", parent, "21:01")
    assert probe["scan_required"] is True and probe["reason"] == "pending_candidates"
    assert subpool_board(host, "board", parent, "21:02")["candidates"] == ["港股"]
    for index, (name, code) in enumerate(zip(
        required, ["0700.HK", "9988.HK", "3690.HK", "1024.HK"], strict=True,
    )):
        leaf = member(code, market="HK", instrument_type="stock", data_date=None)
        result = subpool_leaves(host, parent, f"21:0{index + 3}", name, [leaf])
        assert result["members"][0]["data_date"] is None
    assert result["status"] == "complete" and result["complete"] is True

    host.tick(f"{SUBPOOL_DAY}T22:00")
    probe = subpool_board(host, "probe", parent, "22:01")
    assert probe["status"] == "unchanged" and probe["scan_required"] is False
    export = export_subpools(host, "22:02")
    class_scan = export["classes"]["港股"]
    assert class_scan["complete"] is True
    assert class_scan["subpool_coverage"] == {
        "required_subpools": required, "completed_subpools": required,
        "pending_subpools": [], "direct_hits": [], "inverse_proxy_hits": [],
        "zero_hit_complete": True,
    }
    assert [entry["subpool"] for entry in export["subpool_observations"]] == required


def test_hourly_subpool_hketf_inverse_mirror_and_detail_date_gate(host):
    parent = open_subpool_board(host, "香港ETF", strength=13)
    inverse, flat, tech, leveraged, commodity = (
        "香港反向做空ETF", "香港全局平ETF", "香港科技ETF",
        "香港杠杆做多ETF", "香港商品ETF",
    )
    rows = [
        subpool_row(inverse, 100, "热", kind="etf_group", inverse_proxy=True,
                    signals=["温转热"]),
        subpool_row(flat, 82, "平", kind="etf_group"),
        subpool_row(tech, 18, "凉", kind="etf_group"),
        subpool_row(leveraged, 9, "凉", kind="etf_group", leveraged=True),
        subpool_row(commodity, 0, "寒", kind="etf_group"),
    ]
    pending = subpool_directory(host, parent, "20:02", rows)
    assert pending["status"] == "subpools_pending"
    assert pending["pending_subpools"] == [inverse, tech, leveraged, commodity]
    assert pending["pending_subpool_specs"] == {
        name: {"identity": ["HK", "etf_group", name], "target_signal": signal,
               "proxy_mode": mode}
        for name, signal, mode in (
            (inverse, "温转热", "inverse_long"), (tech, "凉转寒", "direct"),
            (leveraged, "凉转寒", "direct"), (commodity, "凉转寒", "direct"),
        )
    }

    def scan(clock, name, *rows):
        return subpool_leaves(
            host, parent, clock, name, list(rows), identity=["HK", "etf_group", name],
        )

    hit = member("7500.HK", market="HK", data_date=SUBPOOL_DAY,
                 signals=["温转热"], detail_source="frames/7500-detail.png")
    for index, field in enumerate(("data_date", "detail_source")):
        incomplete = hit.copy()
        del incomplete[field]
        partial = scan(f"20:0{3 + index}", inverse, incomplete)
        assert partial["status"] == "partial" and partial["complete"] is False
    sibling = member("7300.HK", market="HK", data_date=None)
    assert scan("20:05", inverse, hit, sibling)["pending_subpools"] == [
        tech, leveraged, commodity,
    ]
    direct = member(
        "3032.HK", market="HK", data_date=SUBPOOL_DAY, strength=15,
        signals=["凉转寒"], detail_source="frames/3032-detail.png",
    )
    stale = direct | {"instrument_id": "7226.HK", "data_date": "2026-12-08",
                      "detail_source": "frames/7226-detail.png", "leveraged": True}
    scan("20:06", tech, direct)
    scan("20:07", leveraged, stale)
    result = scan("20:08", commodity, member("2840.HK", market="HK", data_date=None))
    assert result["status"] == "class_pending" and result["complete"] is True

    export = export_subpools(host, "20:09")
    coverage = export["classes"]["香港ETF"]["subpool_coverage"]
    assert coverage["zero_hit_complete"] is False
    [direct_hit] = coverage["direct_hits"]
    assert direct_hit["instrument_id"] == "3032.HK"
    assert direct_hit["data_date"] == SUBPOOL_DAY
    assert fixture_frame_content(
        host, SUBPOOL_REPORT_DAY, direct_hit["detail_source"],
    ) == "frames/3032-detail.png"
    [inverse_hit] = coverage["inverse_proxy_hits"]
    assert inverse_hit["instrument_id"] == "7500.HK"
    assert inverse_hit["proxy_mode"] == "inverse_long" and inverse_hit["hit"] is True
    scans = {record["subpool"]: record for record in export["subpool_observations"]}
    assert scans[leveraged]["stale_members"][0]["instrument_id"] == "7226.HK"
    assert scans[inverse]["members"][1]["date_verified_by"] == "page_close_floor"


def test_hourly_subpool_treasury_futures_series_and_nav_reconciliation(host):
    parent = open_subpool_board(
        host, "中国国债期货", market="CFFEX", strength=93, temperature="热",
    )
    rows = [
        subpool_row(name, strength, "热", market="CFFEX", kind="futures_series")
        for name, strength in (
            ("T 10年期国债期货", 100), ("TS 2年期国债期货", 80),
            ("TF 5年期国债期货", 40), ("TL 30年期国债期货", 20),
        )
    ]
    unproven = subpool_directory(
        host, parent, "20:02", rows, member_count=6, non_instrument_count=2,
    )
    assert unproven["status"] == "partial" and unproven["complete"] is False
    pending = subpool_directory(
        host, parent, "20:03", rows, member_count=6, non_instrument_count=2,
        non_instrument_evidence="frames/treasury-tail.png",
    )
    assert pending["status"] == "subpools_pending"
    assert pending["pending_subpools"] == ["T 10年期国债期货", "TS 2年期国债期货"]

    def scan(clock, name, page):
        prefix = name.split()[0]
        return subpool_leaves(
            host, parent, clock, name, [
                member(f"{prefix}{expiry}", market="CFFEX", instrument_type="future",
                       data_date=None)
                for expiry in (2603, 2606, 2609)
            ],
            identity=["CFFEX", "futures_series", name], page=page,
        )

    main, short = pending["pending_subpools"]
    early = scan("20:04", main, "15:10")
    assert_before_market_close(early, "T2603")
    assert early["pending_subpools"] == [short]
    result = scan("20:06", short, "16:50")
    assert result["status"] == "complete" and result["complete"] is True
    export = export_subpools(host, "20:07")
    assert export["classes"]["中国国债期货"]["complete"] is True


def test_hourly_subpool_zero_qualifying_completes_and_calendar_revalidation_reopens(
    host,
):
    name, empty_name = "港股", "港股观察"
    parent = group(
        name, market="HK", strength=17, temperature="凉", version="v2",
        data_date=SUBPOOL_DAY,
    )
    empty = parent | {"name": empty_name}
    full = hk_correction_calendar(SUBPOOL_DAY, SUBPOOL_REPORT_DAY)
    half = full | {"half_days": [SUBPOOL_DAY]}

    def submit(action, clock, proof, *, page="17:40", version="v2"):
        rows = [row | {"version": version} for row in (parent, empty)]
        return host.skill(action, board(
            f"{SUBPOOL_DAY}T{clock}", f"{SUBPOOL_DAY}T{page}+08:00", rows,
        ) | {"applicability": {
            "targets": {"HK": SUBPOOL_DAY}, "target_evidence": {"HK": proof},
        }})

    host.tick(f"{SUBPOOL_DAY}T16:00")
    submit("board", "16:01", half, page="09:10", version="v1")
    host.tick(f"{SUBPOOL_DAY}T20:00")
    assert submit("board", "20:01", half)["candidates"] == [name, empty_name]
    no_qualifying = subpool_directory(
        host, empty, "20:02", [subpool_row("S0", 20, "平")],
    )
    assert no_qualifying["status"] == "complete" and no_qualifying["complete"] is True
    assert no_qualifying.get("pending_subpools", []) == []
    no_hits = export_subpools(host, "20:03")["classes"][empty_name]
    assert no_hits["complete"] is True
    assert no_hits["subpool_coverage"]["zero_hit_complete"] is True

    manifest = subpool_directory(host, parent, "20:04", [subpool_row("S1", 10, "凉")])
    assert manifest["pending_subpools"] == ["S1"]
    leaf = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    assert subpool_leaves(host, parent, "20:05", "S1", [leaf], page="12:20")["complete"]

    host.tick(f"{SUBPOOL_DAY}T21:00")
    probe = submit("probe", "21:01", full)
    assert probe["scan_required"] is True
    assert probe["reason"] == "publishable_classes_changed"
    assert submit("board", "21:02", full)["candidates"] == []
    pending = export_subpools(host, "21:03")["classes"][name]
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert pending["raw_complete"] and pending["pending_subpools"] == []
    assert export_subpools(host, "20:06")["classes"][name]["complete"] is True


def test_hourly_subpool_cross_hour_resume_and_manifest_invalidation(host):
    parent = open_subpool_board(host, "港股")
    rows = [subpool_row("S1", 10, "凉"), subpool_row("S2", 20, "凉")]
    result = subpool_directory(host, parent, "20:02", rows)
    assert result["pending_subpools"] == ["S1", "S2"]
    leaf = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    early = subpool_leaves(host, parent, "20:01:30", "S2", [leaf])
    assert early["status"] == "unverified" and early["complete"] is False
    assert subpool_leaves(host, parent, "20:03", "S1", [leaf])["pending_subpools"] == [
        "S2",
    ]

    host.tick(f"{SUBPOOL_DAY}T21:00")
    assert subpool_board(host, "board", parent, "21:01")["candidates"] == ["港股"]
    resumed = subpool_directory(host, parent, "21:02", rows)
    assert resumed["pending_subpools"] == ["S2"]
    conflicting = subpool_directory(host, parent, "21:02", rows[:1])
    assert conflicting["status"] == "unverified" and conflicting["complete"] is False
    wrong = subpool_leaves(
        host, parent, "21:03", "S2", [leaf], identity=["HK", "industry", "S1"],
    )
    assert wrong["status"] == "unverified" and wrong["complete"] is False
    coverage = export_subpools(host, "21:04")["classes"]["港股"]["subpool_coverage"]
    assert coverage["completed_subpools"] == ["S1"]
    assert coverage["pending_subpools"] == ["S2"]

    flat = parent | {"temperature": "平"}
    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "board", flat, "22:01")["candidates"] == []
    host.tick(f"{SUBPOOL_DAY}T23:00")
    probe = subpool_board(host, "probe", flat, "23:01")
    assert probe["status"] == "unchanged" and probe["scan_required"] is False


def test_hourly_subpool_direction_flip_invalidates_completion_and_export(host):
    short = open_subpool_board(host, "港股")
    assert subpool_directory(
        host, short, "20:02", [subpool_row("S1", 10, "凉")],
    )["pending_subpools"] == ["S1"]
    short_hit = member(
        "0700.HK", market="HK", instrument_type="stock", data_date=SUBPOOL_DAY,
        strength=15, signals=["凉转寒"], detail_source="frames/0700-detail.png",
    )
    assert subpool_leaves(host, short, "20:03", "S1", [short_hit])["complete"] is True
    before = export_subpools(host, "20:04")["classes"]["港股"]["subpool_coverage"]
    assert [row["instrument_id"] for row in before["direct_hits"]] == ["0700.HK"]

    long = short | {"strength": 85, "temperature": "热"}
    host.tick(f"{SUBPOOL_DAY}T21:00")
    assert subpool_board(host, "probe", long, "21:01")["scan_required"] is True
    board_result = subpool_board(host, "board", long, "21:02")
    assert board_result["candidates"] == ["港股"]
    after_flip = export_subpools(host, "21:03")["classes"]["港股"]
    assert after_flip["complete"] is False and after_flip["pending_rescan"] is True
    assert after_flip["subpool_coverage"]["direct_hits"] == []
    assert after_flip["subpool_coverage"]["inverse_proxy_hits"] == []
    assert subpool_directory(
        host, long, "21:04", [subpool_row("S2", 90, "热")],
    )["pending_subpools"] == ["S2"]
    long_hit = short_hit | {
        "instrument_id": "9988.HK", "strength": 85, "signals": ["温转热"],
        "detail_source": "frames/9988-detail.png",
    }
    assert subpool_leaves(host, long, "21:05", "S2", [long_hit])["complete"] is True
    after_scan = export_subpools(host, "21:06")["classes"]["港股"]
    assert after_scan["complete"] is True
    hits = after_scan["subpool_coverage"]["direct_hits"]
    assert [row["instrument_id"] for row in hits] == ["9988.HK"]

    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "probe", long, "22:01")["status"] == "unchanged"
    subpool_board(host, "board", long | {"temperature": "平"}, "22:02")
    flat = export_subpools(host, "22:03")["classes"]["港股"]
    assert flat["complete"] is False and flat["pending_rescan"] is True
    assert flat["subpool_coverage"]["direct_hits"] == []


def test_hourly_subpool_empty_members_with_section_groups_stays_partial(host):
    parent = open_subpool_board(host, "港股")
    name = "软件与云服务"
    rows = [subpool_row(name, 12, "凉", section_group="互联网与传媒")]
    assert subpool_directory(
        host, parent, "20:02", rows,
        section_groups=[{"name": "互联网与传媒", "count": 1}],
    )["pending_subpools"] == [name]

    for clock, counts in (
        ("20:03", [{"name": "互联网与传媒", "count": 2}]), ("20:04", []),
    ):
        partial = subpool_directory(
            host, parent, clock, [], member_count=0,
            section_groups=counts, tail_seen=True, tail_evidence="f/tail.png",
        )
        assert partial["status"] == "partial" and partial["complete"] is False
        assert partial["pending_subpools"] == [name]
    saved = export_subpools(host, "20:05")["classes"]["港股"]
    assert saved["complete"] is False
    assert saved["subpool_coverage"]["pending_subpools"] == [name]


def test_legacy_pool_futures_series_without_name_remains_exportable(host):
    parent = open_subpool_board(
        host, "中国国债期货", market="CFFEX", strength=93, temperature="热",
    )
    flat = member("T", market="CFFEX", instrument_type="future", data_date=SUBPOOL_DAY)
    assert subpool_directory(host, parent, "20:02", [flat])["complete"] is True

    launch = visual_launch(host, SUBPOOL_REPORT_DAY)
    path = visual_pool(host, launch, SUBPOOL_REPORT_DAY)
    pool = read_pool_fixture(path)
    assert pool["schema_version"] == 1
    [legacy] = pool["member_observations"]
    assert "subpool_directory" not in legacy
    [archived] = legacy["members"]
    assert "name" not in archived
    archived["instrument_type"] = "futures_series"
    pool_input = isolated_legacy_pool(host, pool)

    host.tick(f"{SUBPOOL_DAY}T21:00")
    probe = subpool_board(host, "probe", parent, "21:01")
    assert probe["status"] == "unchanged" and probe["scan_required"] is False
    evidence = export_subpools(host, "21:02", pool_input=pool_input)
    exported = evidence["classes"][parent["name"]]
    assert exported["complete"] is True and "subpool_coverage" not in exported
    [row] = exported["members"]
    assert row["instrument_type"] == "futures_series" and row["instrument_id"] == "T"
    assert row["data_date"] == SUBPOOL_DAY and "name" not in row


def test_hourly_subpool_rejects_unverified_parent_temperature_board(host):
    parent = group(
        "港股", market="HK", strength=17, version="v2", data_date=SUBPOOL_DAY,
    )
    host.tick(f"{SUBPOOL_DAY}T16:00")
    subpool_board(host, "board", parent | {"version": "v1"}, "16:01", page="09:10")
    host.tick(f"{SUBPOOL_DAY}T20:00")
    assert subpool_board(host, "board", parent, "20:01")["candidates"] == ["港股"]
    denied = subpool_directory(host, parent, "20:02", [subpool_row("S1", 10, "凉")])
    assert denied["status"] == "unverified" and denied["complete"] is False
    exported = export_subpools(host, "20:03")
    assert "港股" not in exported["classes"]
    assert not exported.get("subpool_observations")

    flat = member(
        "0700.HK", market="HK", instrument_type="stock", data_date=SUBPOOL_DAY,
    )
    assert subpool_directory(host, parent, "20:04", [flat])["complete"] is True


@pytest.mark.parametrize("temperature", ["温", None])
def test_hourly_subpool_dateless_leaf_rejected_without_close_floor_and_bad_flags(
    host, temperature,
):
    parent = open_subpool_board(host, "美股", market="US", strength=15)
    name = "US_TECH"
    assert subpool_directory(
        host, parent, "20:02", [subpool_row(name, 10, "凉", market="US")],
    )["pending_subpools"] == [name]
    stock = member("AAPL", market="US", instrument_type="stock", data_date=None)
    dated = stock | {
        "data_date": SUBPOOL_DAY, "leveraged": False, "temperature": temperature,
    }
    for clock, flag in (("20:05", "leveraged"), ("20:06", "inverse_proxy")):
        invalid = subpool_leaves(host, parent, clock, name, [dated | {flag: "yes"}])
        assert invalid["status"] == "partial" and invalid["complete"] is False
    result = subpool_leaves(host, parent, "20:07", name, [dated])
    assert result["status"] == "complete" and result["complete"] is True
    [row] = result["members"]
    assert row["data_date"] == SUBPOOL_DAY and "date_verified_by" not in row
    assert row.get("temperature") == temperature
    completed = export_subpools(host, "20:08")["classes"]["美股"]
    assert completed["complete"] is True
    assert completed["subpool_coverage"]["zero_hit_complete"] is True
    host.tick(f"{SUBPOOL_DAY}T21:00")
    next_parent = parent | {"version": "v3"}
    assert subpool_board(host, "board", next_parent, "21:01")["candidates"] == ["美股"]
    assert subpool_directory(
        host, next_parent, "21:02", [subpool_row(name, 10, "凉", market="US")],
    )["pending_subpools"] == [name]
    dateless = subpool_leaves(host, next_parent, "21:03", name, [stock])
    assert dateless["raw_complete"] and dateless["complete"]
    [missing] = dateless["missing_date_proof_members"]
    assert missing["instrument_id"] == "AAPL"
    assert missing["data_date"] is None and missing["applicable"] is False
    replay = export_subpools(host, "21:04")["classes"]["美股"]
    assert replay["raw_complete"]
    assert replay["subpool_coverage"]["zero_hit_complete"] is False


@pytest.mark.parametrize("case", [
    "flags", "bad-leveraged", "bad-inverse", "omitted-temperature", "bad-temperature",
    "masquerading-subpool", "grouped-hit-without-detail",
])
def test_hourly_direct_class_members_validate_leaf_fields(host, case):
    parent = open_subpool_board(host, "港股")
    row = member(
        "0700.HK", market="HK", instrument_type="ETF", data_date=SUBPOOL_DAY,
        temperature="凉", strength=15, signals=["凉转寒"],
        leveraged=True, inverse_proxy=False,
    )
    metadata = {"subpool_directory": False}
    if case == "bad-leveraged":
        row["leveraged"] = 1
    elif case == "bad-inverse":
        row["inverse_proxy"] = "false"
    elif case == "omitted-temperature":
        del row["temperature"]
    elif case == "bad-temperature":
        row["temperature"] = "未确认"
    elif case == "masquerading-subpool":
        row["instrument_type"] = "industry"
    elif case == "grouped-hit-without-detail":
        row["section_group"] = "行业"
        metadata["section_groups"] = [{"name": "行业", "count": 1}]

    live = subpool_directory(host, parent, "20:02", [row], **metadata)
    visual = export_subpools(host, "20:03")
    [scan] = visual["member_observations"]
    exported = visual["classes"][parent["name"]]
    if case in {"flags", "omitted-temperature"}:
        for reading in (live, scan, exported):
            assert reading["complete"] is True
            [hit] = reading["members"]
            assert hit["leveraged"] is True and hit["inverse_proxy"] is False
            assert hit.get("temperature") == row.get("temperature")
    else:
        assert live["status"] == "partial"
        for reading in (live, scan, exported):
            assert reading["complete"] is False and reading["members"] == []


def test_hourly_subpool_directory_rejects_older_or_same_time_over_option_series(host):
    parent = open_subpool_board(host, "港股")
    series_names = ["A", "B"]
    series = [
        member(
            name, market="HK", instrument_type="option_series", data_date=SUBPOOL_DAY,
            strength=15, temperature="凉", signals=["凉转寒"],
        )
        for name in series_names
    ]
    manifest = subpool_directory(host, parent, "20:05", series)
    assert manifest["pending_series"] == series_names

    alternate = [subpool_row("S1", 10, "凉")]
    for clock in ("20:03", "20:05"):
        rejected = subpool_directory(host, parent, clock, alternate)
        assert rejected["status"] == "unverified" and rejected["complete"] is False
    exported = export_subpools(host, "20:06")["classes"]["港股"]
    assert exported["pending_series"] == series_names

    expiry = "2027年03月"
    contract = member("A-1", market="HK", instrument_type="option",
                      data_date=SUBPOOL_DAY, expiry_group=expiry)
    progress = host.skill("members", membership(
        "港股", f"{SUBPOOL_DAY}T20:07", [contract], page="series_components",
        series="A", series_identity=["HK", "option_series", "A"],
        expiry_groups=[{"name": expiry, "count": 1}],
    ))
    assert progress["pending_series"] == ["B"]


@pytest.mark.parametrize("interruption", ["complete_long", "incomplete_long", "flat"])
def test_hourly_subpool_aba_reversal_invalidates_stale_hits_and_live_state(
    host, interruption,
):
    short = open_subpool_board(host, "港股")
    short_rows = [subpool_row("S1", 10, "凉")]
    assert subpool_directory(host, short, "20:02", short_rows)["pending_subpools"] == [
        "S1",
    ]
    stock = member(
        "0700.HK", market="HK", instrument_type="stock", data_date=SUBPOOL_DAY,
    )
    short_hit = stock | {
        "strength": 15, "signals": ["凉转寒"],
        "detail_source": "frames/0700-detail.png",
    }
    assert subpool_leaves(host, short, "20:03", "S1", [short_hit])["complete"] is True

    host.tick(f"{SUBPOOL_DAY}T21:00")
    if interruption == "flat":
        flat = short | {"temperature": "平"}
        assert subpool_board(host, "board", flat, "21:01")["candidates"] == []
    else:
        long = short | {"strength": 85, "temperature": "热"}
        assert subpool_board(host, "board", long, "21:01")["candidates"] == ["港股"]
        directory = subpool_directory(
            host, long, "21:02", [subpool_row("S2", 90, "热")],
        )
        assert directory["pending_subpools"] == ["S2"]
        if interruption == "complete_long":
            assert subpool_leaves(host, long, "21:03", "S2", [stock])["complete"]

    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "board", short, "22:01")["candidates"] == ["港股"]
    pending = export_subpools(host, "22:02")["classes"]["港股"]
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert pending["subpool_coverage"]["direct_hits"] == []
    assert pending["subpool_coverage"]["zero_hit_complete"] is False
    historical = export_subpools(host, "20:05")["classes"]["港股"]
    assert historical["complete"] is True
    historical_hits = historical["subpool_coverage"]["direct_hits"]
    assert [hit["instrument_id"] for hit in historical_hits] == ["0700.HK"]

    if interruption == "complete_long":
        result = subpool_directory(host, short, "22:03", short_rows)
        assert result["pending_subpools"] == ["S1"]
        assert subpool_leaves(host, short, "22:04", "S1", [stock])["complete"] is True
        current = export_subpools(host, "22:05")["classes"]["港股"]
        assert current["complete"] is True
        assert current["subpool_coverage"]["zero_hit_complete"] is True
        assert current["subpool_coverage"]["direct_hits"] == []
    else:
        host.tick(f"{SUBPOOL_DAY}T23:00")
        probe = subpool_board(host, "probe", short, "23:01")
        assert probe["scan_required"] is True
        assert probe["reason"] == "pending_candidates"


def complete_short_subpool(host, parent, *, hour="20"):
    directory = subpool_directory(
        host, parent, f"{hour}:02", [subpool_row("S1", 10, "凉")],
    )
    assert directory["pending_subpools"] == ["S1"]
    hit = member(
        "0700.HK", market="HK", instrument_type="stock", data_date=SUBPOOL_DAY,
        strength=15, signals=["凉转寒"], detail_source="frames/0700-detail.png",
    )
    assert subpool_leaves(host, parent, f"{hour}:03", "S1", [hit])["complete"] is True


def test_cross_midnight_replay_preserves_subpool_after_invalid_indicator(host):
    short = open_subpool_board(host, "港股")
    complete_short_subpool(host, short)
    host.tick(f"{SUBPOOL_DAY}T21:00")
    invalid = short | {"temperature": "平", "indicator": "yellow"}
    subpool_board(host, "board", invalid, "21:01")
    host.tick(f"{SUBPOOL_REPORT_DAY}T00:00")
    recovered = board(
        f"{SUBPOOL_REPORT_DAY}T00:01:00", f"{SUBPOOL_DAY}T17:40+08:00", [short],
    ) | {"applicability": {"builtin": True}}
    live = host.skill("board", recovered)
    assert live["candidates"] == []
    assert live["class_decisions"][0]["reason"] == "already_completed"
    replay = export_subpools(host, "00:02", cutoff_day=SUBPOOL_REPORT_DAY)
    retained = replay["classes"]["港股"]
    assert retained["complete"] is True and retained["pending_rescan"] is False
    hits = retained["subpool_coverage"]["direct_hits"]
    assert [hit["instrument_id"] for hit in hits] == ["0700.HK"]
    host.tick(f"{SUBPOOL_REPORT_DAY}T01:00")
    recovered["observed_at"] = f"{SUBPOOL_REPORT_DAY}T01:01:00+08:00"
    probe = host.skill("probe", recovered)
    assert probe["status"] == "unchanged" and probe["scan_required"] is False


def submit_partial_subpool_board(host, parent, clock, *, page="17:40"):
    result = host.skill("board", board(
        f"{SUBPOOL_DAY}T{clock}", f"{SUBPOOL_DAY}T{page}+08:00", [parent],
        complete=False,
    ) | {"applicability": {"builtin": True}})
    assert result["status"] == "partial"


@pytest.mark.parametrize("reversal", [True, False], ids=["reversal", "steady"])
def test_subpool_direction_history_ignores_unusable_partial_board(host, reversal):
    short = open_subpool_board(host, "港股")
    complete_short_subpool(host, short)
    host.tick(f"{SUBPOOL_DAY}T21:00")
    if reversal:
        long = short | {"strength": 85, "temperature": "热"}
        assert subpool_board(host, "board", long, "21:01")["candidates"] == ["港股"]
        host.tick(f"{SUBPOOL_DAY}T22:00")
        assert subpool_board(host, "board", short, "22:01")["candidates"] == ["港股"]
        host.tick(f"{SUBPOOL_DAY}T23:00")
        submit_partial_subpool_board(host, short | {"row_date": None}, "23:01")
        exported = export_subpools(host, "23:02")["classes"]["港股"]
        assert exported["complete"] is False and exported["pending_rescan"] is True
        assert exported["subpool_coverage"]["direct_hits"] == []
    else:
        submit_partial_subpool_board(host, short | {"row_date": None}, "21:01")
        subpool_board(host, "board", short, "21:05")
        exported = export_subpools(host, "21:06")["classes"]["港股"]
        assert exported["complete"] is True and exported["pending_rescan"] is False
        hits = exported["subpool_coverage"]["direct_hits"]
        assert [hit["instrument_id"] for hit in hits] == ["0700.HK"]


@pytest.mark.parametrize(
    "interruption", [{"temperature": "平"}, {"strength": 85, "temperature": "热"}],
    ids=["flat", "long"],
)
def test_subpool_partial_board_restarts_unfinished_directory(host, interruption):
    short = open_subpool_board(host, "港股")
    rows = [subpool_row(name, 10, "凉") for name in ("S1", "S2")]
    directory = subpool_directory(host, short, "20:02", rows)
    assert directory["pending_subpools"] == ["S1", "S2"]
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    first = subpool_leaves(host, short, "20:03", "S1", [stock])
    assert first["pending_subpools"] == ["S2"]

    host.tick(f"{SUBPOOL_DAY}T21:00")
    submit_partial_subpool_board(host, short | interruption, "21:01")
    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "board", short, "22:01")["candidates"] == ["港股"]
    stale = subpool_leaves(host, short, "22:02", "S2", [stock])
    assert stale["status"] == "unverified" and stale["complete"] is False
    restarted = subpool_directory(host, short, "22:03", rows)
    assert restarted["pending_subpools"] == ["S1", "S2"]
    exported = export_subpools(host, "22:04")["classes"]["港股"]
    assert exported["subpool_coverage"]["pending_subpools"] == ["S1", "S2"]


def test_subpool_partial_board_reopens_completed_unchanged_version(host):
    short = open_subpool_board(host, "港股")
    complete_short_subpool(host, short)

    # Advance the page clock while keeping the class version and direction stable.
    host.tick(f"{SUBPOOL_DAY}T21:00")
    advanced = subpool_board(host, "board", short, "21:01", page="18:00")
    assert advanced["candidates"] == []
    host.tick(f"{SUBPOOL_DAY}T22:00")
    submit_partial_subpool_board(
        host, short | {"temperature": "平"}, "22:01", page="18:00",
    )
    host.tick(f"{SUBPOOL_DAY}T23:00")
    assert subpool_board(host, "probe", short, "23:01", page="18:00")["scan_required"]
    resumed = subpool_board(host, "board", short, "23:02", page="18:00")
    assert resumed["candidates"] == ["港股"]


@pytest.mark.parametrize(
    "unusable", [{"row_date": None, "temperature": "平"}, {"strength": None}],
    ids=["missing_date", "missing_strength"],
)
def test_subpool_unusable_partial_board_preserves_live_completion(host, unusable):
    short = open_subpool_board(host, "港股")
    complete_short_subpool(host, short)
    host.tick(f"{SUBPOOL_DAY}T21:00")
    submit_partial_subpool_board(host, short | unusable, "21:01")
    reread = subpool_board(host, "board", short, "21:02")
    assert reread["candidates"] == []
    host.tick(f"{SUBPOOL_DAY}T22:00")
    probe = subpool_board(host, "probe", short, "22:01")
    assert probe["status"] == "unchanged" and probe["scan_required"] is False


def test_subpool_cross_page_direction_reopen_persists_until_completion(host):
    short = open_subpool_board(host, "港股", hour="19")
    complete_short_subpool(host, short, hour="19")
    flat = short | {"temperature": "平"}
    host.tick(f"{SUBPOOL_DAY}T20:00")
    assert subpool_board(host, "board", flat, "20:01", page="18:00")["candidates"] == []
    host.tick(f"{SUBPOOL_DAY}T21:00")
    probe = subpool_board(host, "probe", flat, "21:01", page="18:00")
    assert probe["status"] == "unchanged" and probe["scan_required"] is False

    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "probe", short, "22:01", page="19:00")["scan_required"]
    reread = subpool_board(host, "board", short, "22:02", page="19:00")
    assert reread["candidates"] == ["港股"]
    pending = export_subpools(host, "22:03")["classes"]["港股"]
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert subpool_directory(
        host, short, "22:04", [subpool_row("S1", 10, "凉")],
    )["pending_subpools"] == ["S1"]
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    assert subpool_leaves(host, short, "22:05", "S1", [stock], page="19:00")["complete"]
    host.tick(f"{SUBPOOL_DAY}T23:00")
    later = subpool_board(host, "board", short, "23:01", page="20:00")
    assert later["candidates"] == []


@pytest.mark.parametrize("reading", ["flashing_yellow", "out_of_order"])
def test_subpool_export_rejects_direction_without_confirmed_start(host, reading):
    short = open_subpool_board(host, "港股")
    complete_short_subpool(host, short)
    long = short | {"strength": 85, "temperature": "热"}
    host.tick(f"{SUBPOOL_DAY}T21:00")
    if reading == "flashing_yellow":
        assert subpool_board(host, "board", long, "21:01")["candidates"] == ["港股"]
        host.tick(f"{SUBPOOL_DAY}T22:00")
        partial = short | {"indicator": "flashing_yellow"}
        submit_partial_subpool_board(host, partial, "22:01")
        cutoff = "22:02"
    else:
        submit_partial_subpool_board(host, short, "21:01", page="17:50")
        submit_partial_subpool_board(host, long, "21:05", page="17:40")
        cutoff = "21:06"
    export = export_subpools(host, cutoff)
    [parent] = export["board"]["rows"]
    assert parent["temperature"] == "凉" and "direction_since" not in parent
    pending = export["classes"]["港股"]
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert pending["subpool_coverage"]["direct_hits"] == []


@pytest.mark.parametrize("alternative_version", [None, "v3"], ids=["unreadable", "v3"])
def test_subpool_export_direction_reversal_crosses_class_versions(
    host, alternative_version,
):
    short = open_subpool_board(host, "港股")
    complete_short_subpool(host, short)
    long = short | {"strength": 85, "temperature": "热"}
    host.tick(f"{SUBPOOL_DAY}T21:00")
    if alternative_version is None:
        del long["version"]
        submit_partial_subpool_board(host, long, "21:01")
    else:
        long["version"] = alternative_version
        assert subpool_board(host, "board", long, "21:01")["candidates"] == ["港股"]
    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "board", short, "22:01")["candidates"] == ["港股"]
    pending = export_subpools(host, "22:02")["classes"]["港股"]
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert pending["subpool_coverage"]["direct_hits"] == []


def test_subpool_full_flashing_opposite_score_preserves_pending_directory(host):
    short = open_subpool_board(host, "港股")
    rows = [subpool_row(name, 10, "凉") for name in ("S1", "S2")]
    directory = subpool_directory(host, short, "20:02", rows)
    assert directory["pending_subpools"] == ["S1", "S2"]
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    first = subpool_leaves(host, short, "20:03", "S1", [stock])
    assert first["pending_subpools"] == ["S2"]

    host.tick(f"{SUBPOOL_DAY}T21:00")
    flashing = short | {
        "strength": 85, "temperature": "热", "indicator": "flashing_yellow",
    }
    assert subpool_board(host, "board", flashing, "21:01")["candidates"] == []
    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "board", short, "22:01")["candidates"] == ["港股"]
    resumed = subpool_directory(host, short, "22:02", rows)
    assert resumed["pending_subpools"] == ["S2"]
    assert subpool_leaves(host, short, "22:03", "S2", [stock])["complete"] is True
    assert export_subpools(host, "22:04")["classes"]["港股"]["complete"] is True


@pytest.mark.parametrize(
    "intervening",
    ["complete_v3", "incomplete_v3", "partial_v3", "new_page_partial_v3"],
)
def test_subpool_same_direction_version_bounce_requires_new_scan(host, intervening):
    v2 = open_subpool_board(host, "港股")
    complete_short_subpool(host, v2)
    v3 = v2 | {"version": "v3"}
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    directory = [subpool_row("S1", 10, "凉")]

    host.tick(f"{SUBPOOL_DAY}T21:00")
    if intervening in ("partial_v3", "new_page_partial_v3"):
        page = "18:00" if intervening == "new_page_partial_v3" else "17:40"
        submit_partial_subpool_board(host, v3, "21:01", page=page)
    else:
        assert subpool_board(host, "board", v3, "21:01")["candidates"] == ["港股"]
        assert subpool_directory(host, v3, "21:02", directory)["pending_subpools"] == [
            "S1",
        ]
        if intervening == "complete_v3":
            assert subpool_leaves(host, v3, "21:03", "S1", [stock])["complete"] is True

    host.tick(f"{SUBPOOL_DAY}T22:00")
    page = "18:10" if intervening == "new_page_partial_v3" else "17:40"
    returned = subpool_board(host, "board", v2, "22:01", page=page)
    assert returned["candidates"] == ["港股"]
    pending = export_subpools(host, "22:02")["classes"]["港股"]
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert pending["subpool_coverage"]["direct_hits"] == []

    earlier = export_subpools(host, "20:05")["classes"]["港股"]
    assert earlier["complete"] is True
    [hit] = earlier["subpool_coverage"]["direct_hits"]
    assert hit["instrument_id"] == "0700.HK"

    assert subpool_directory(host, v2, "22:03", directory)["pending_subpools"] == ["S1"]
    assert subpool_leaves(host, v2, "22:04", "S1", [stock])["complete"] is True
    current = export_subpools(host, "22:05")["classes"]["港股"]
    assert current["complete"] is True
    assert current["subpool_coverage"]["zero_hit_complete"] is True
    assert current["subpool_coverage"]["direct_hits"] == []


def test_subpool_equal_observation_time_prefers_newer_page(host):
    v2 = open_subpool_board(host, "港股")
    host.tick(f"{SUBPOOL_DAY}T21:00")
    submit_partial_subpool_board(host, v2 | {"version": "v3"}, "21:05", page="18:00")
    older = subpool_board(host, "board", v2, "21:05", page="17:45")
    assert older["candidates"] == []

    host.tick(f"{SUBPOOL_DAY}T22:00")
    fresh = subpool_board(host, "board", v2, "22:01", page="18:00")
    assert fresh["candidates"] == ["港股"]
    directory = subpool_directory(host, v2, "22:02", [subpool_row("S1", 10, "凉")])
    assert directory["pending_subpools"] == ["S1"]
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    leaf = subpool_leaves(host, v2, "22:03", "S1", [stock], page="18:00")
    assert leaf["complete"] is True
    assert export_subpools(host, "22:04")["classes"]["港股"]["complete"] is True

    host.tick(f"{SUBPOOL_DAY}T23:00")
    probe = subpool_board(host, "probe", v2, "23:01", page="18:00")
    assert probe["status"] == "unchanged" and probe["scan_required"] is False


@pytest.mark.parametrize(
    ("partial_versions", "complete_page"),
    [
        (("v3", "v2"), "17:45"),
        (("v2", "v3"), "17:45"),
        (("v3", "v3", "v2"), "17:45"),
        (("v3", "v2", "v3"), "17:45"),
        (("v2", "v3", "v3"), "17:45"),
        (("v3",), "18:00"),
    ],
    ids=[
        "v3-first", "v2-first", "duplicate-start", "duplicate-end",
        "duplicate-after-v2", "complete-at-tie",
    ],
)
def test_subpool_exact_timestamp_conflict_requires_newer_board(
    host, partial_versions, complete_page,
):
    v2 = open_subpool_board(host, "港股")
    complete_short_subpool(host, v2)
    host.tick(f"{SUBPOOL_DAY}T21:00")
    for version in partial_versions:
        submit_partial_subpool_board(
            host, v2 | {"version": version}, "21:05", page="18:00",
        )
    stale = subpool_board(host, "board", v2, "21:05", page=complete_page)
    assert stale["candidates"] == []
    pending = export_subpools(host, "21:06")["classes"]["港股"]
    assert pending["pending_rescan"] is True and pending["complete"] is False
    assert pending["subpool_coverage"]["direct_hits"] == []

    host.tick(f"{SUBPOOL_DAY}T22:00")
    fresh = subpool_board(host, "board", v2, "22:01", page="18:00")
    assert fresh["candidates"] == ["港股"]
    rows = [subpool_row("S1", 10, "凉")]
    assert subpool_directory(host, v2, "22:02", rows)["pending_subpools"] == ["S1"]
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    leaf = subpool_leaves(host, v2, "22:03", "S1", [stock], page="18:00")
    assert leaf["complete"] is True
    current = export_subpools(host, "22:04")["classes"]["港股"]
    assert current["complete"] is True
    assert current["subpool_coverage"]["zero_hit_complete"] is True

    host.tick(f"{SUBPOOL_DAY}T23:00")
    probe = subpool_board(host, "probe", v2, "23:01", page="18:00")
    assert probe["status"] == "unchanged" and probe["scan_required"] is False


@pytest.mark.parametrize(
    ("authorization", "arrival_order", "prior_completion"),
    [
        ("late", "v3_first", False),
        ("confirmed", "v3_first", False),
        ("late", "v2_first", False),
        ("late", "v2_first", True),
    ],
    ids=["late", "confirmed", "v2-first", "v2-first-after-completion"],
)
def test_subpool_scan_must_start_in_current_version_epoch(
    host, authorization, arrival_order, prior_completion,
):
    v2 = open_subpool_board(host, "港股")
    rows = [subpool_row("S1", 10, "凉")]
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    if prior_completion:
        complete_short_subpool(host, v2)
        completed = export_subpools(host, "20:04")["classes"]["港股"]
        assert completed["complete"] is True
    host.tick(f"{SUBPOOL_DAY}T21:00")
    v3 = v2 | {"version": "v3"}
    partials = (
        [(v3, "21:05"), (v2, "21:08")] if arrival_order == "v3_first"
        else [(v2, "21:08"), (v3, "21:05")]
    )
    for parent, observed_at in partials:
        submit_partial_subpool_board(host, parent, observed_at)
    if prior_completion:
        pending = export_subpools(host, "21:09")["classes"]["港股"]
        assert pending["complete"] is False and pending["pending_rescan"] is True
        assert pending["subpool_coverage"]["direct_hits"] == []

    board_at = "21:02" if authorization == "late" else "21:08"
    result = subpool_board(host, "board", v2, board_at)
    assert result["candidates"] == ([] if authorization == "late" else ["港股"])
    early = subpool_directory(host, v2, "21:03", rows)
    assert early["status"] == "unverified" and early["complete"] is False
    early_leaf = subpool_leaves(host, v2, "21:04", "S1", [stock])
    assert early_leaf["status"] == "unverified" and early_leaf["complete"] is False

    if authorization == "late":
        host.tick(f"{SUBPOOL_DAY}T22:00")
        recovered = subpool_board(host, "board", v2, "22:01")
        assert recovered["candidates"] == ["港股"]
        directory_at, leaf_at, cutoff = "22:03", "22:04", "22:05"
    else:
        directory_at, leaf_at, cutoff = "21:09", "21:10", "21:11"
    assert subpool_directory(host, v2, directory_at, rows)["pending_subpools"] == ["S1"]
    assert subpool_leaves(host, v2, leaf_at, "S1", [stock])["complete"] is True
    current = export_subpools(host, cutoff)["classes"]["港股"]
    assert current["complete"] is True
    assert current["subpool_coverage"]["zero_hit_complete"] is True

    host.tick(f"{SUBPOOL_DAY}T23:00")
    probe = subpool_board(host, "probe", v2, "23:01")
    assert probe["status"] == "unchanged" and probe["scan_required"] is False


def test_subpool_steady_direction_partial_without_version_preserves_scan(host):
    v2 = open_subpool_board(host, "港股")
    complete_short_subpool(host, v2)
    unversioned = v2.copy()
    del unversioned["version"]
    host.tick(f"{SUBPOOL_DAY}T21:00")
    submit_partial_subpool_board(host, unversioned, "21:01")
    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "board", v2, "22:01")["candidates"] == []
    current = export_subpools(host, "22:02")["classes"]["港股"]
    assert current["complete"] is True and current["pending_rescan"] is False
    [hit] = current["subpool_coverage"]["direct_hits"]
    assert hit["instrument_id"] == "0700.HK"


def test_subpool_export_rejects_projected_version_overridden_by_later_observation(host):
    v2 = open_subpool_board(host, "港股")
    complete_short_subpool(host, v2)
    host.tick(f"{SUBPOOL_DAY}T21:00")
    submit_partial_subpool_board(host, v2, "21:01", page="17:50")
    submit_partial_subpool_board(host, v2 | {"version": "v3"}, "21:05", page="17:40")
    export = export_subpools(host, "21:06")
    [parent] = export["board"]["rows"]
    assert parent["version_key"] == ["class", "v2"]
    pending = export["classes"]["港股"]
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert pending["subpool_coverage"]["direct_hits"] == []


def test_subpool_partial_version_bounce_discards_unfinished_v2_directory(host):
    v2 = open_subpool_board(host, "港股")
    rows = [subpool_row(name, 10, "凉") for name in ("S1", "S2")]
    directory = subpool_directory(host, v2, "20:02", rows)
    assert directory["pending_subpools"] == ["S1", "S2"]
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    first = subpool_leaves(host, v2, "20:03", "S1", [stock])
    assert first["pending_subpools"] == ["S2"]
    host.tick(f"{SUBPOOL_DAY}T21:00")
    submit_partial_subpool_board(host, v2 | {"version": "v3"}, "21:01")
    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "board", v2, "22:01")["candidates"] == ["港股"]
    stale = subpool_leaves(host, v2, "22:02", "S2", [stock])
    assert stale["status"] == "unverified" and stale["complete"] is False
    reopened = subpool_directory(host, v2, "22:03", rows)
    assert reopened["pending_subpools"] == ["S1", "S2"]


@pytest.mark.parametrize(
    "finish_page_scan", [True, False], ids=["complete", "incomplete"],
)
def test_subpool_full_page_version_breaks_explicit_version_history(
    host, finish_page_scan,
):
    v2 = open_subpool_board(host, "港股")
    complete_short_subpool(host, v2)
    unversioned = v2.copy()
    del unversioned["version"]
    directory = [subpool_row("S1", 10, "凉")]
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)

    host.tick(f"{SUBPOOL_DAY}T21:00")
    first = subpool_board(host, "board", unversioned, "21:01", page="18:00")
    assert first["candidates"] == ["港股"]
    page_scan = subpool_directory(host, unversioned, "21:02", directory)
    assert page_scan["pending_subpools"] == ["S1"]
    if finish_page_scan:
        leaf = subpool_leaves(host, unversioned, "21:03", "S1", [stock], page="18:00")
        assert leaf["complete"] is True
        current = export_subpools(host, "21:04")["classes"]["港股"]
        assert current["subpool_coverage"]["zero_hit_complete"] is True

    host.tick(f"{SUBPOOL_DAY}T22:00")
    returned = subpool_board(host, "board", v2, "22:01", page="19:00")
    assert returned["candidates"] == ["港股"]
    pending = export_subpools(host, "22:02")["classes"]["港股"]
    assert pending["complete"] is False and pending["pending_rescan"] is True
    assert pending["subpool_coverage"]["direct_hits"] == []
    earlier = export_subpools(host, "20:05")["classes"]["港股"]
    assert earlier["complete"] is True
    [hit] = earlier["subpool_coverage"]["direct_hits"]
    assert hit["instrument_id"] == "0700.HK"

    assert subpool_directory(host, v2, "22:03", directory)["pending_subpools"] == ["S1"]
    assert subpool_leaves(host, v2, "22:04", "S1", [stock])["complete"] is True
    updated = export_subpools(host, "22:05")["classes"]["港股"]
    assert updated["complete"] is True
    assert updated["subpool_coverage"]["zero_hit_complete"] is True
    assert updated["subpool_coverage"]["direct_hits"] == []


@pytest.mark.parametrize(
    "prior_completion", [False, True], ids=["unscanned", "scanned"],
)
def test_subpool_late_conflicting_observation_cannot_authorize_scan(
    host, prior_completion,
):
    v2 = open_subpool_board(host, "港股")
    if prior_completion:
        complete_short_subpool(host, v2)
    host.tick(f"{SUBPOOL_DAY}T21:00")
    submit_partial_subpool_board(host, v2 | {"version": "v3"}, "21:05")
    late = subpool_board(host, "board", v2, "21:02")
    assert late["candidates"] == []

    host.tick(f"{SUBPOOL_DAY}T22:00")
    assert subpool_board(host, "board", v2, "22:01")["candidates"] == ["港股"]
    if prior_completion:
        pending = export_subpools(host, "22:02")["classes"]["港股"]
        assert pending["complete"] is False and pending["pending_rescan"] is True
        assert pending["subpool_coverage"]["direct_hits"] == []
    assert subpool_directory(
        host, v2, "22:03", [subpool_row("S1", 10, "凉")],
    )["pending_subpools"] == ["S1"]
    stock = member("0700.HK", market="HK", instrument_type="stock", data_date=None)
    assert subpool_leaves(host, v2, "22:04", "S1", [stock])["complete"] is True
    current = export_subpools(host, "22:05")["classes"]["港股"]
    assert current["complete"] is True
    assert current["subpool_coverage"]["zero_hit_complete"] is True
    host.tick(f"{SUBPOOL_DAY}T23:00")
    probe = subpool_board(host, "probe", v2, "23:01")
    assert probe["status"] == "unchanged" and probe["scan_required"] is False
