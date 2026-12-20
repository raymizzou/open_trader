"""Run hourly fixture commands in isolated children of one preloaded forkserver."""

import multiprocessing
import os
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from contextlib import suppress
from multiprocessing import forkserver, resource_tracker
from pathlib import Path

STARTUP_TIMEOUT = 10
_context = multiprocessing.get_context("forkserver")
_startup_lock = threading.Lock()
_started = False
_startup_error = None


def _start():
    global _started, _startup_error
    with _startup_lock:
        if _startup_error is not None:
            raise _startup_error.with_traceback(None)
        if _started:
            return
        try:
            _start_preload()
        except Exception as error:
            _startup_error = error
            raise
        _started = True


def _start_preload():
    deadline = time.monotonic() + STARTUP_TIMEOUT
    # Start the shared tracker before giving the forkserver its private HOME.
    resource_tracker.ensure_running()
    with tempfile.TemporaryDirectory(prefix="hourly-preload-") as home:
        ready = Path(home, "ready")
        os.mkfifo(ready, mode=0o600)
        with os.fdopen(os.open(ready, os.O_RDWR | os.O_NONBLOCK), "rb") as reader:
            _context.set_forkserver_preload(["hourly_preload"])
            tests_dir = str(Path(__file__).resolve().parent)
            launch_env = {
                "HOME": home,
                "_TREND_V3_HOURLY_READY": str(ready),
                # Older forkservers ignore the parent's sys.path during preload.
                "PYTHONPATH": os.pathsep.join(filter(None, (
                    tests_dir, os.environ.get("PYTHONPATH"),
                ))),
            }
            # Keep the Python environment seen by concurrent fixture callers intact.
            for key, value in launch_env.items():
                os.putenv(key, value)
            try:
                forkserver.ensure_running()
            finally:
                for key in launch_env:
                    if key in os.environ:
                        os.putenv(key, os.environ[key])
                    else:
                        os.unsetenv(key)
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([reader], [], [], remaining)[0]:
                    raise TimeoutError(
                        f"hourly forkserver preload exceeded {STARTUP_TIMEOUT}s",
                    )
                if reader.read(1) != b"1":
                    reason = ready.with_name("error").read_text(encoding="utf-8")
                    raise RuntimeError(f"hourly forkserver preload failed:\n{reason}")
            except BaseException:
                # CPython exposes the newly launched server's cleanup only internally.
                server = forkserver._forkserver
                with suppress(ProcessLookupError):
                    os.kill(server._forkserver_pid, signal.SIGKILL)
                server._stop()
                raise


def _execute(code, argv, env, cwd, output, errors):
    for path, stream in ((output, sys.stdout), (errors, sys.stderr)):
        with path.open("wb") as file:
            os.dup2(file.fileno(), stream.fileno())
    preload = sys.modules.get("hourly_preload")
    if preload is None or preload.PID != os.getppid():
        raise RuntimeError("hourly_visual.py was not preloaded")
    os.environ.clear()
    os.environ.update(env)
    os.chdir(cwd)
    sys.argv = argv
    try:
        exec(
            compile(code, "<string>", "exec"),
            {"__name__": "__main__", "PRELOADED": preload.MAIN},
        )
    except SystemExit:
        raise
    except BaseException as error:
        traceback.print_exception(type(error), error, error.__traceback__.tb_next)
        if isinstance(error, KeyboardInterrupt):
            sys.stderr.flush()
            signal.signal(signal.SIGINT, signal.SIG_DFL)
            signal.raise_signal(signal.SIGINT)
        raise SystemExit(1) from None


def run(command, *, env, cwd=None, timeout=10):
    """Execute the fixture's Python -c command and capture both text streams."""
    cwd = os.getcwd() if cwd is None else cwd
    env = dict(env)
    _start()
    with tempfile.TemporaryDirectory(prefix="hourly-command-") as folder:
        output, errors = Path(folder, "stdout"), Path(folder, "stderr")
        output.touch()
        errors.touch()
        process = _context.Process(
            target=_execute,
            args=(command[3], ["-c", *command[4:]], env, cwd, output, errors),
        )
        deadline = time.monotonic() + timeout
        try:
            process.start()
            process.join(max(0, deadline - time.monotonic()))
            if process.exitcode is None:
                process.kill()
                process.join()
                raise subprocess.TimeoutExpired(
                    command, timeout,
                    output=output.read_bytes() or None,
                    stderr=errors.read_bytes() or None,
                )
            return subprocess.CompletedProcess(
                command, process.exitcode, output.read_text(), errors.read_text(),
            )
        finally:
            if process.pid is not None and process.exitcode is None:
                process.kill()
                process.join()
            process.close()
