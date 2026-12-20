"""Exercise the forkserver runner and the hourly CLI's two launch paths."""

import fcntl
import json
import os
import select
import signal
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from stat import S_IMODE
from textwrap import dedent
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import test_daily_tab_schedule as schedule

NOW = "2026-12-01T16:05+08:00"
WATCHDOG = 20


def invoke(source, *args, cwd=None, env=None, timeout=10):
    from hourly_process import run

    return run(
        [sys.executable, "-B", "-c", dedent(source), *map(str, args)],
        cwd=cwd, env=os.environ.copy() if env is None else env, timeout=timeout,
    )


@pytest.mark.parametrize(
    ("source", "status", "stdout", "stderr"),
    [
        (
            "import sys; print('out'); print('err', file=sys.stderr)",
            0, "out\n", "err\n",
        ),
        ("raise SystemExit(23)", 23, "", ""),
        ("raise SystemExit('échec')", 1, "", "échec\n"),
        ("__import__('os')._exit(86)", 86, "", ""),
        ("__import__('os')._exit(87)", 87, "", ""),
    ],
    ids=["streams", "integer", "text", "exit-86", "exit-87"],
)
def test_exit_status_and_streams(source, status, stdout, stderr):
    result = invoke(source)
    assert (result.returncode, result.stdout, result.stderr) == (status, stdout, stderr)


def test_uncaught_exception_preserves_failure_site():
    source = "def fail():\n    raise LookupError('fixture missing')\nfail()"
    args = [sys.executable, "-B", "-c", source]
    cold = subprocess.run(args, capture_output=True, text=True, timeout=WATCHDOG)
    fork = invoke(source)
    assert cold.returncode == fork.returncode == 1
    assert cold.stdout == fork.stdout == ""
    assert fork.stderr == cold.stderr
    assert 'File "<string>", line 2, in fail' in fork.stderr
    assert fork.stderr.endswith("LookupError: fixture missing\n")


@pytest.mark.parametrize(
    "sig", [signal.SIGTERM, signal.SIGKILL, signal.SIGINT],
    ids=["sigterm", "sigkill", "sigint"],
)
def test_signal_exit_status(sig):
    result = invoke("import os, sys; os.kill(os.getpid(), int(sys.argv[1]))", int(sig))
    assert result.returncode == -sig


def test_large_output_keeps_streams_separate():
    result = invoke("""
        import os
        for _ in range(32):
            os.write(1, b"a" * 8192)
            os.write(2, b"b" * 8192)
    """)
    assert (result.returncode, result.stdout, result.stderr) == (
        0, "a" * 262144, "b" * 262144,
    )


def open_fifo(path, mode):
    return os.fdopen(os.open(path, os.O_RDWR | os.O_NONBLOCK), mode, buffering=0)


def check_concurrent_commands(tmp_path):
    assert invoke("pass").returncode == 0
    source = """
        import json, os, sys
        from pathlib import Path

        side = sys.argv[1]
        with open(sys.argv[2], "wb", buffering=0) as ready:
            ready.write(side.encode())
        with open(sys.argv[3], "rb", buffering=0) as release:
            assert release.read(1) == b"!"
        assert "fixture_value" not in PRELOADED.__globals__
        PRELOADED.__globals__["fixture_value"] = side
        print(json.dumps([os.environ["RUNNER_VALUE"], str(Path.home()), os.getcwd(),
                          sys.argv, PRELOADED.__globals__["fixture_value"]]))
    """
    homes = [tmp_path.resolve() / side for side in ("a", "b")]
    for home in homes:
        home.mkdir()
    ready, release = (tmp_path / name for name in ("ready", "release"))
    for fifo in (ready, release):
        os.mkfifo(fifo)
    with (
        open_fifo(ready, "rb") as waiting,
        open_fifo(release, "wb") as go,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        requests = {
            home: pool.submit(
                invoke, source, home.name, ready, release, cwd=home,
                env=os.environ | {"HOME": str(home), "RUNNER_VALUE": home.name},
            )
            for home in homes
        }
        try:
            arrived = b""
            while len(arrived) < 2:
                assert select.select([waiting], [], [], WATCHDOG)[0], "missing arrival"
                arrived += waiting.read(2)
            assert sorted(arrived) == sorted(b"ab")
        finally:
            go.write(b"!!")
        for home, request in requests.items():
            result = request.result(timeout=WATCHDOG)
            assert result.returncode == 0, result.stderr
            assert json.loads(result.stdout) == [
                home.name, str(home), str(home),
                ["-c", home.name, str(ready), str(release)],
                home.name,
            ]
    assert invoke("assert 'fixture_value' not in PRELOADED.__globals__").returncode == 0


def check_timeout_reaps_command(tmp_path):
    assert invoke("pass").returncode == 0
    lock = tmp_path / "command.lock"
    ready = tmp_path / "ready"
    os.mkfifo(ready)
    source = f"""
        import fcntl, os, sys, threading
        with open(sys.argv[1], "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            print("started", flush=True)
            with open(sys.argv[2], "w") as ready:
                ready.write(str(os.getpid()))
            threading.Event().wait({WATCHDOG * 3})
    """
    with (
        open_fifo(ready, "rb") as waiting,
        ThreadPoolExecutor() as pool,
    ):
        command = pool.submit(invoke, source, lock, ready, timeout=3)
        assert select.select([waiting], [], [], WATCHDOG)[0], "lock was never acquired"
        pid = int(waiting.read(30))
        with pytest.raises(subprocess.TimeoutExpired) as error:
            command.result(timeout=WATCHDOG)
        assert error.value.output == b"started\n"
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        with lock.open() as released:
            fcntl.flock(released, fcntl.LOCK_EX | fcntl.LOCK_NB)


def isolated_runner(tmp_path, source, *, sitecustomize="", **extra_env):
    if sitecustomize:
        (tmp_path / "sitecustomize.py").write_text(dedent(sitecustomize))
    env = os.environ | {
        "HOME": str(tmp_path),
        "PYTHONPATH": os.pathsep.join([
            str(tmp_path), str(Path(__file__).parent), str(schedule.SERVICE / "src"),
        ]),
        "HOURLY_TEST_ROOT": str(tmp_path),
    } | extra_env
    return subprocess.run(
        [sys.executable, "-B", "-c", dedent(source)],
        capture_output=True, text=True, timeout=WATCHDOG, env=env,
    )


def run_check_with_watchdog(tmp_path, check):
    result = isolated_runner(tmp_path, f"""
        import os
        from pathlib import Path
        from test_hourly_process import {check.__name__}

        {check.__name__}(Path(os.environ["HOURLY_TEST_ROOT"]))
    """)
    assert result.returncode == 0, result.stderr


def test_concurrent_commands_isolate_environment_cwd_argv_and_module_globals(tmp_path):
    run_check_with_watchdog(tmp_path, check_concurrent_commands)


def test_timeout_reaps_command_before_returning(tmp_path):
    run_check_with_watchdog(tmp_path, check_timeout_reaps_command)


def test_preload_uses_isolated_home_and_exits_with_parent(tmp_path):
    result = isolated_runner(tmp_path, """
        import os, sys
        from hourly_process import run

        before = os.environ.copy()
        command = [sys.executable, "-B", "-c", "print(__import__('os').getppid())"]
        first = run(command, env=before)
        again = run(command, env=before)
        assert first.returncode == again.returncode == 0, (first.stderr, again.stderr)
        assert first.stdout == again.stdout
        assert os.environ.copy() == before
        print(first.stdout, end="")
    """, sitecustomize="""
        import atexit, os, runpy
        from pathlib import Path

        report = Path(os.environ["HOURLY_TEST_ROOT"])
        original = runpy.run_path
        def record_import(path, *args, **kwargs):
            if Path(path).name == "hourly_visual.py":
                with (report / "preload-import").open("a") as imports:
                    print(os.getpid(), file=imports)
            return original(path, *args, **kwargs)
        if Path.home() != report:
            (report / "preload-home").write_text(str(Path.home()))
            runpy.run_path = record_import
            atexit.register((report / "preload-exit").write_text, str(os.getpid()))
    """)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "preload-exit").read_text() == result.stdout.strip()
    assert (tmp_path / "preload-import").read_text() == result.stdout
    assert Path((tmp_path / "preload-home").read_text()) != tmp_path


def test_preload_imports_when_forkserver_ignores_parent_sys_path(tmp_path):
    tests_dir = Path(__file__).resolve().parent
    inherited_pythonpath = os.pathsep.join([
        str(tmp_path), str(schedule.SERVICE / "src"),
    ])
    result = isolated_runner(tmp_path, f"""
        import os, sys

        sys.path.insert(0, {str(tests_dir)!r})
        from hourly_process import run

        source = "print(__import__('os').environ['PYTHONPATH'])"
        command = [sys.executable, "-B", "-c", source]
        child = run(command, env=os.environ | {{"PYTHONPATH": "command-only"}})
        assert child.returncode == 0, child.stderr
        assert os.environ["PYTHONPATH"] == {inherited_pythonpath!r}
        print(child.stdout, end="")
    """, PYTHONPATH=inherited_pythonpath, sitecustomize="""
        import os
        from multiprocessing import forkserver
        from pathlib import Path

        original = forkserver.main
        def ignore_parent_sys_path(*args, **kwargs):
            kwargs.pop("sys_path", None)
            marker = Path(os.environ["HOURLY_TEST_ROOT"], "forkserver-pythonpath")
            marker.write_text(os.environ["PYTHONPATH"])
            return original(*args, **kwargs)
        forkserver.main = ignore_parent_sys_path
    """)
    assert result.returncode == 0, result.stderr
    assert result.stdout == "command-only\n"
    assert (tmp_path / "forkserver-pythonpath").read_text() == os.pathsep.join([
        str(tests_dir), inherited_pythonpath,
    ])


@pytest.mark.parametrize("stall", ["startup", "import"])
def test_preload_startup_timeout_kills_server_and_does_not_retry(tmp_path, stall):
    result = isolated_runner(tmp_path, """
        import os, sys
        from pathlib import Path
        import hourly_process

        hourly_process.STARTUP_TIMEOUT = 3
        before = os.environ.copy()
        command = [sys.executable, "-B", "-c", "assert False"]
        for _ in range(2):
            try:
                hourly_process.run(command, env=before)
            except TimeoutError as error:
                assert "preload" in str(error), error
            else:
                raise AssertionError("expected startup timeout")
            assert os.environ.copy() == before
        (pid,) = Path(os.environ["HOURLY_TEST_ROOT"], "starts").read_text().splitlines()
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError("preload still exists after startup timeout")
    """, HOURLY_TEST_STALL=stall, sitecustomize=f"""
        import os, runpy, threading
        from pathlib import Path

        report = Path(os.environ["HOURLY_TEST_ROOT"])
        def stall():
            with (report / "starts").open("a") as starts:
                print(os.getpid(), file=starts)
            threading.Event().wait({WATCHDOG * 3})

        original = runpy.run_path
        def delay_import(path, *args, **kwargs):
            if Path(path).name == "hourly_visual.py":
                stall()
            return original(path, *args, **kwargs)

        if Path.home() != report:
            if os.environ["HOURLY_TEST_STALL"] == "startup":
                stall()
            else:
                runpy.run_path = delay_import
    """)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("error_type", ["ImportError", "NameError"])
def test_preload_failure_is_reported_once_and_reaped(tmp_path, error_type):
    result = isolated_runner(tmp_path, """
        import os, sys
        from pathlib import Path
        from hourly_process import run

        command = [sys.executable, "-B", "-c", "print('must not run')"]
        expected = os.environ["HOURLY_TEST_ERROR"] + ": fixture " + "x" * 100_000
        failures = []
        for _ in range(2):
            try:
                run(command, env=os.environ)
            except RuntimeError as error:
                assert expected in str(error), "missing original exception"
                failures.append(str(error))
            else:
                raise AssertionError("expected preload failure")
        assert failures[0] == failures[1]
        (pid,) = Path(os.environ["HOURLY_TEST_ROOT"], "starts").read_text().splitlines()
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError("forkserver still exists after preload failure")
    """, HOURLY_TEST_ERROR=error_type, sitecustomize="""
        import builtins
        import os, runpy
        from multiprocessing import forkserver
        from pathlib import Path

        report = Path(os.environ["HOURLY_TEST_ROOT"])
        start = forkserver.main
        def record_start(*args, **kwargs):
            with (report / "starts").open("a") as starts:
                print(os.getpid(), file=starts)
            return start(*args, **kwargs)
        forkserver.main = record_start

        load = runpy.run_path
        def fail_hourly(path, *args, **kwargs):
            if Path(path).name == "hourly_visual.py":
                error_type = getattr(builtins, os.environ["HOURLY_TEST_ERROR"])
                raise error_type("fixture " + "x" * 100_000)
            return load(path, *args, **kwargs)
        if Path.home() != report:
            runpy.run_path = fail_hourly
    """)
    assert result.returncode == 0, result.stderr


def test_fork_child_rejects_restarted_server_without_preload(tmp_path):
    result = isolated_runner(tmp_path, """
        import os, signal, sys
        from multiprocessing import forkserver
        from hourly_process import run

        command = [sys.executable, "-B", "-c", "print(__import__('os').getppid())"]
        first = run(command, env=os.environ)
        assert first.returncode == 0, first
        os.kill(int(first.stdout), signal.SIGKILL)
        forkserver._forkserver._stop()  # Reap before Process.start restarts it.

        command[-1] = "print('must not run')"
        next_command = run(command, env=os.environ)
        assert next_command.returncode == 1, next_command
        assert next_command.stdout == "", next_command
        assert "hourly_visual.py was not preloaded" in next_command.stderr, next_command
    """)
    assert result.returncode == 0, result.stderr


def run_fixture(
    monkeypatch, home, command, *, cold=False, platform="linux", runner=subprocess.run,
):
    # Select the Linux route even on macOS, without changing the interpreter platform.
    with monkeypatch.context() as patch:
        patch.setattr(schedule, "sys", SimpleNamespace(
            platform=platform, executable=sys.executable,
        ))
        if cold:
            patch.setenv("TREND_V3_HOURLY_COLD_START", "1")
        return schedule.run_hourly_fixture(home, command, NOW, runner)


@pytest.fixture
def fixture_runners(monkeypatch):
    import hourly_process

    # Observe which process launcher runs while allowing the command to execute.
    cold = Mock(wraps=subprocess.run)
    fork = Mock(wraps=hourly_process.run)
    monkeypatch.setattr(hourly_process, "run", fork)
    return cold, fork


def capture_context(tmp_path, monkeypatch):
    host = schedule.make_scheduled_host(tmp_path.resolve(), monkeypatch)
    schedule.tick_visible_wechat(host, "2026-12-01T16:00:00")
    return host, schedule.capture_command(host.actions.events[-1][1])


@pytest.mark.parametrize(
    ("platform", "flag", "mismatch", "route"),
    [
        ("linux", None, None, "fork"),
        ("darwin", None, None, "cold"),
        ("linux", "TREND720_DENY_CLOSEOUT", None, "cold"),
        ("linux", "TREND_V3_HOURLY_COLD_START", None, "cold"),
        ("linux", None, 1, "cold"),
        ("linux", None, 0, "cold"),
    ],
    ids=["linux", "macos", "deny-closeout", "cold-marker", "script", "interpreter"],
)
def test_fixture_selects_runner_for_scheduled_command(
    tmp_path, monkeypatch, fixture_runners, platform, flag, mismatch, route,
):
    host, command = capture_context(tmp_path, monkeypatch)
    if flag:
        monkeypatch.setenv(flag, "1")
    if mismatch is not None:
        command[mismatch] = str(tmp_path / "different")
    cold, fork = fixture_runners
    cold.return_value = subprocess.CompletedProcess(command, 0, stdout="cold")
    fork.return_value = subprocess.CompletedProcess(command, 0, stdout="fork")

    result = run_fixture(
        monkeypatch, host.home, [*command, "status"], platform=platform, runner=cold,
    )
    assert result.stdout == route
    assert cold.call_count == int(route == "cold")
    assert fork.call_count == int(route == "fork")


def test_fixture_reports_missing_hourly_script(tmp_path, monkeypatch, fixture_runners):
    host, command = capture_context(tmp_path, monkeypatch)
    missing = tmp_path / "missing-hourly-visual.py"
    command[1] = str(missing)
    cold, fork = fixture_runners
    fork.side_effect = AssertionError("cannot fork a command for a missing script")

    result = run_fixture(monkeypatch, host.home, [*command, "status"], runner=cold)
    assert result.returncode == 1
    assert "FileNotFoundError" in result.stderr
    assert str(missing) in result.stderr


@pytest.mark.parametrize(
    ("action", "status", "expected"),
    [
        (["status"], 0, "ready"),
        (["invalid-action"], 2, "invalid choice"),
        (["--frozen-only", "status"], 1, "frozen-only mode is only valid"),
    ],
    ids=["status", "argument-error", "command-error"],
)
def test_deterministic_cli_matches_cold_start(
    tmp_path, monkeypatch, fixture_runners, action, status, expected,
):
    host, command = capture_context(tmp_path, monkeypatch)
    cold_run, fork_run = fixture_runners
    cold = run_fixture(
        monkeypatch, host.home, [*command, *action], cold=True, runner=cold_run,
    )
    assert (cold_run.call_count, fork_run.call_count) == (1, 0)
    fork = run_fixture(monkeypatch, host.home, [*command, *action], runner=cold_run)
    assert (cold_run.call_count, fork_run.call_count) == (1, 1)
    assert cold.returncode == fork.returncode == status
    assert (cold.stdout, cold.stderr) == (fork.stdout, fork.stderr)
    assert expected in (cold.stdout if status == 0 else cold.stderr)


def test_capture_frames_matches_cold_start(tmp_path, monkeypatch, fixture_runners):
    cold_run, fork_run = fixture_runners
    captures = []
    for route in ("cold", "fork"):
        with monkeypatch.context() as patch:
            host, command = capture_context(tmp_path / route, patch)
            inbox = schedule.capture_inbox(command)
            manifest = inbox / "manifest.json"
            frame = schedule.frame_record(inbox, "fixture.png", b"fixture frame", NOW)
            host.write_private(manifest, {"records": [frame]})
            result = run_fixture(
                patch, host.home, [*command, "capture-frames", str(manifest)],
                cold=route == "cold", runner=cold_run,
            )
        assert (cold_run.call_count, fork_run.call_count) == (1, int(route == "fork"))
        assert (result.returncode, result.stderr) == (0, "")
        payload = json.loads(result.stdout)
        (record,) = payload["records"]
        path = inbox.parent / record["path"]
        assert payload["mapping"] == {"fixture.png": record["path"]}
        assert path.parent.name == "capture-frames"
        assert path.read_bytes() == b"fixture frame"
        assert S_IMODE(path.stat().st_mode) == 0o600
        assert S_IMODE(path.parent.stat().st_mode) == 0o700
        assert record["capture_launch"] == command[command.index("--launch") + 1]
        assert record["capture_launch"] in path.name
        sidecar = path.with_name(path.name + ".meta.json")
        assert json.loads(sidecar.read_text()) == record
        assert S_IMODE(sidecar.stat().st_mode) == 0o600
        captures.append({
            key: value for key, value in record.items()
            if key not in {"path", "capture_launch"}
        })
    assert captures[0] == captures[1]


@pytest.mark.parametrize(
    ("guard", "filename", "failure"),
    [
        (
            "TREND_V3_HOURLY_COLD_START", "render_report.py",
            "sitecustomize rejected access",
        ),
        (
            "TREND720_DENY_CLOSEOUT", "daily-completion.json",
            "Layer 1 read a closeout artifact",
        ),
    ],
    ids=["sitecustomize", "closeout"],
)
def test_startup_guards_reject_access(
    tmp_path, monkeypatch, guard, filename, failure,
):
    assert invoke("pass").returncode == 0
    # An illegal read at script import distinguishes startup guards from later hooks.
    guarded = tmp_path / filename
    guarded.touch()
    script = tmp_path / "probe.py"
    script.write_text(f"open({str(guarded)!r}).close()\ndef main():\n    return 0\n")
    if guard == "TREND_V3_HOURLY_COLD_START":
        (tmp_path / "sitecustomize.py").write_text(dedent("""
            import sys
            def audit(event, args):
                if event == "open" and str(args[0]).endswith("render_report.py"):
                    raise OSError("sitecustomize rejected access")
            sys.addaudithook(audit)
        """))
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join([
            str(tmp_path), os.environ.get("PYTHONPATH", ""),
        ]))
    assert subprocess.run(
        [sys.executable, "-B", "-S", str(script)],
        capture_output=True, timeout=WATCHDOG,
    ).returncode == 0
    monkeypatch.setenv(guard, "1")
    result = run_fixture(monkeypatch, tmp_path, [sys.executable, str(script)])
    assert result.returncode == 1
    assert failure in result.stderr
