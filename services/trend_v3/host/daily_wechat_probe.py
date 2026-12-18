"""Read-only WeChat host probe and private daily-report outage alerts."""

import argparse
import base64
import ctypes
import errno
import fcntl
import hashlib
import hmac
import json
import math
import os
import queue
import re
import secrets
import shlex
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from zoneinfo import ZoneInfo

CONFIG_DIR = Path(".config/trend-animals")
TAIPEI = ZoneInfo("Asia/Taipei")
PROBE_STATE = "wechat-probe-state.json"
UNAVAILABLE = ("wechat_not_running", "mini_program_closed")
WECHAT_EXECUTABLE = "/Applications/WeChat.app/Contents/MacOS/WeChat"
WECHAT_NAMES = ("WeChat", "微信")
PS = ("/bin/ps", "-eo", "pid=,ppid=,comm=,args=")
FRAMEWORKS = Path("/System/Library/Frameworks")
FILE_LIMIT = 65_536
DELIVERY_TIMEOUT = 5.0
REVERIFY_COOLDOWN = timedelta(minutes=30)
FEISHU = "https://open.feishu.cn/open-apis"
FEISHU_CONFIG = ("app_id", "app_secret", "receive_id_type", "receive_id")
RECEIVE_ID_TYPES = {"open_id", "user_id", "union_id", "email", "chat_id"}
ALERT_FIELDS = ("event", "kind", "day", "slot", "title", "message")
ALERT_REASONS = {
    "login_blocked": "微信出现登录或安全验证，读榜已暂停",
    "wechat_not_running": "微信未运行",
    "mini_program_closed": "「趋势动物Pro」窗口未打开",
}


@dataclass(frozen=True)
class ProbeResult:
    status: str
    window_key: str | None = None
    reason: str | None = None
    login_window_visible: bool = False
    main_window_key: str | None = None


class _CGRect(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_double), ("y", ctypes.c_double),
        ("width", ctypes.c_double), ("height", ctypes.c_double),
    ]


def call_before(deadline, operation):
    """Keep OS calls without their own timeout off the scheduler's main thread."""
    if time.monotonic() >= deadline:
        raise TimeoutError
    result = queue.Queue(maxsize=1)

    def work():
        try:
            result.put((operation(), None))
        except Exception as error:
            result.put((None, error))

    threading.Thread(target=work, daemon=True).start()
    try:
        value, error = result.get(timeout=max(0, deadline - time.monotonic()))
    except queue.Empty:
        raise TimeoutError from None
    if error is not None:
        raise error
    return value


def boot_script(command, paths):
    # macOS ps can render argv without quoting spaces in an absolute path.
    for path in paths:
        if " " in str(path):
            command = re.sub(
                rf"(?<!\S){re.escape(str(path))}(?=\s|$)",
                lambda _: shlex.quote(str(path)), command, count=1,
            )
    try:
        argv = shlex.split(command)
    except ValueError:
        argv = command.split()
    args = iter(argv)
    script = next(args, "")
    if re.fullmatch(r"[Pp]ython[\d.]*", Path(script).name):
        for script in args:
            if script == "--":
                script = next(args, "")
                break
            if script.startswith("-m"):
                module = script[2:] or next(args, "")
                return Path("daily_host.py") if module == "daily_host" and (
                    "--boot" in args
                ) else None
            if script.startswith("-c") or script == "-":
                return None
            if not script.startswith("-"):
                break
            if script in ("-W", "-X", "--check-hash-based-pycs"):
                next(args, None)
        else:
            return None
    return Path(script) if "--boot" in args else None


def process_cwd(pid):
    if sys.platform.startswith("linux"):
        return Path(f"/proc/{pid}/cwd").resolve(strict=True)
    result = subprocess.run(
        ["/usr/sbin/lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
        capture_output=True, check=True, timeout=5,
    )
    [cwd] = [Path(row[1:]) for row in os.fsdecode(result.stdout).splitlines()
             if row.startswith("n/")]
    return cwd


def host_boot_running(home):
    """Find this host's boot helper, including versions without a lifetime lock."""
    path = home / CONFIG_DIR / "daily_host.py"
    resolved = path.resolve()
    result = subprocess.run(
        ["/bin/ps", "-axww", "-o", "pid=,args="],
        capture_output=True, check=True, timeout=5,
    )
    for row in result.stdout.decode(errors="replace").splitlines():
        pid, command = row.split(None, 1)
        if int(pid) == os.getpid() or "--boot" not in command:
            continue
        script = boot_script(command, (path, resolved))
        if script is None:
            continue
        if not script.is_absolute():
            if script.name != path.name:
                continue
            try:
                script = process_cwd(int(pid)) / script
            except (OSError, ValueError, subprocess.SubprocessError):
                return True
        if script.resolve() == resolved:
            return True
        try:
            if script.samefile(resolved):
                return True
        except FileNotFoundError:
            continue
    return False


def wechat_processes(
    run_ps, remaining, *, native_macos, expected_pid=None, roots_only=False,
):
    result = run_ps(
        list(PS), capture_output=True, stdin=subprocess.DEVNULL,
        check=True, timeout=remaining,
    )
    if result.returncode:
        raise OSError("process table unavailable")
    parents, roots = {}, set()
    lookup_failed = False
    output = result.stdout
    if isinstance(output, bytes):
        output = output.decode(errors="replace")
    for row in output.splitlines():
        fields = row.split(None, 3)
        if len(fields) < 3:
            continue
        pid, parent = map(int, fields[:2])
        parents[pid] = parent
        command = fields[2]
        if native_macos:
            # Darwin truncates the non-final comm column. Confirm candidate
            # executable paths with the kernel; argv is never an identity.
            if command != "WeChat" and not WECHAT_EXECUTABLE.startswith(command):
                continue
            try:
                command = macos_executable(pid)
            except OSError:
                lookup_failed = True
                continue
        if command == WECHAT_EXECUTABLE:
            roots.add(pid)

    if not roots and lookup_failed:
        raise OSError("process identity lookup failed")
    if expected_pid is not None and roots != {expected_pid}:
        return set()
    if roots_only:
        return roots
    children = {}
    for pid, parent in parents.items():
        children.setdefault(parent, []).append(pid)
    family, pending = set(roots), list(roots)
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in family:
                family.add(child)
                pending.append(child)
    return family


def macos_executable(pid):
    proc_pidpath = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pidpath
    proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]
    proc_pidpath.restype = ctypes.c_int
    path = ctypes.create_string_buffer(4096)
    ctypes.set_errno(0)
    if proc_pidpath(pid, path, len(path)) > 0:
        return os.fsdecode(path.value)
    error = ctypes.get_errno()
    if error == errno.ESRCH:
        return None
    raise OSError(error, "process identity lookup failed")


def macos_framework(name):
    if sys.platform != "darwin":
        raise OSError("macOS framework unavailable")
    return ctypes.CDLL(str(FRAMEWORKS / f"{name}.framework" / name))


def preflight_screen_capture():
    preflight = macos_framework("CoreGraphics").CGPreflightScreenCaptureAccess
    preflight.argtypes = []
    preflight.restype = ctypes.c_bool
    return preflight()


def macos_windows():
    cg = macos_framework("CoreGraphics")
    cf = macos_framework("CoreFoundation")
    ptr, index = ctypes.c_void_p, ctypes.c_long
    functions = (
        (cg.CGWindowListCopyWindowInfo, [ctypes.c_uint32, ctypes.c_uint32], ptr),
        (
            cg.CGRectMakeWithDictionaryRepresentation,
            [ptr, ctypes.POINTER(_CGRect)],
            ctypes.c_bool,
        ),
        (cf.CFArrayGetCount, [ptr], index),
        (cf.CFArrayGetValueAtIndex, [ptr, index], ptr),
        (cf.CFDictionaryGetValue, [ptr, ptr], ptr),
        (cf.CFNumberGetValue, [ptr, ctypes.c_int, ptr], ctypes.c_bool),
        (cf.CFBooleanGetValue, [ptr], ctypes.c_bool),
        (cf.CFStringGetCString, [ptr, ptr, index, ctypes.c_uint32], ctypes.c_bool),
        (cf.CFRelease, [ptr], None),
    )
    for function, args, result in functions:
        function.argtypes = args
        function.restype = result

    # The exported dictionary keys are borrowed, as are the array's entries.
    fields = (
        ("layer", "kCGWindowLayer", int), ("pid", "kCGWindowOwnerPID", int),
        ("window_number", "kCGWindowNumber", int),
        ("name", "kCGWindowName", str), ("owner", "kCGWindowOwnerName", str),
    )
    keys = [(name, ptr.in_dll(cg, symbol), kind) for name, symbol, kind in fields]
    onscreen_key = ptr.in_dll(cg, "kCGWindowIsOnscreen")
    bounds_key = ptr.in_dll(cg, "kCGWindowBounds")
    # kCGWindowListOptionAll | kCGWindowListExcludeDesktopElements.
    windows = cg.CGWindowListCopyWindowInfo(1 << 4, 0)
    if not windows:
        raise OSError("window list unavailable")
    result = []
    try:
        for i in range(cf.CFArrayGetCount(windows)):
            entry = cf.CFArrayGetValueAtIndex(windows, i)
            window = {}
            for name, key, kind in keys:
                value = cf.CFDictionaryGetValue(entry, key)
                if not value:
                    continue
                if kind is int:
                    number = ctypes.c_int64()
                    # kCFNumberSInt64Type.
                    if cf.CFNumberGetValue(value, 4, ctypes.byref(number)):
                        window[name] = number.value
                else:
                    # kCFStringEncodingUTF8. Only exact, short titles can match.
                    label = ctypes.create_string_buffer(1024)
                    if cf.CFStringGetCString(value, label, len(label), 0x08000100):
                        window[name] = label.value.decode("utf-8")
            onscreen = cf.CFDictionaryGetValue(entry, onscreen_key)
            window["is_onscreen"] = bool(onscreen and cf.CFBooleanGetValue(onscreen))
            bounds = cf.CFDictionaryGetValue(entry, bounds_key)
            if bounds:
                rect = _CGRect()
                if cg.CGRectMakeWithDictionaryRepresentation(
                    bounds, ctypes.byref(rect),
                ):
                    window.update(width=rect.width, height=rect.height)
            result.append(window)
    finally:
        cf.CFRelease(windows)
    return result


def mini_program_windows(windows, pids):
    return [
        window for window in windows
        if type(window.get("pid")) is int and window["pid"] > 0
        and window["pid"] in pids and window.get("layer") == 0
        and window.get("owner") in WECHAT_NAMES and window.get("name") == "趋势动物Pro"
    ]


def window_key(windows, pids):
    for window in mini_program_windows(windows, pids):
        if window.get("is_onscreen", True) is True:
            pid, number = window["pid"], window.get("window_number")
            return f"{pid}:{number}" if number is not None else str(pid)
    return None


def visible_login_window(windows, pids, *, strict=False):
    has_login = False
    for window in windows:
        pid = window.get("pid")
        if not (
            type(pid) is int and pid > 0 and pid in pids and window.get("layer") == 0
            and window.get("owner") in WECHAT_NAMES
            and window.get("name") in WECHAT_NAMES
            and window.get("is_onscreen", True) is True
        ):
            continue
        width, height = window.get("width", 0), window.get("height", 0)
        if not (
            isinstance(width, (int, float)) and isinstance(height, (int, float))
            and math.isfinite(width) and math.isfinite(height)
        ):
            continue
        if width >= 700 and height >= 500:
            if not strict:
                return False
        elif width >= 150 and height >= 150:
            has_login = True
    return has_login


def probe_wechat_window(
    *, timeout: float = 3.0, ps_runner=None, screen_capture_preflight=None,
    window_list_provider=None, expected_pid=None, absent_window_key=None,
    allow_unfocused=False,
) -> ProbeResult:
    deadline = time.monotonic() + timeout
    try:
        pids = call_before(deadline, lambda: wechat_processes(
            ps_runner or subprocess.run, max(0, deadline - time.monotonic()),
            native_macos=ps_runner is None and sys.platform == "darwin",
            expected_pid=expected_pid,
        ))
    except Exception:
        return ProbeResult("probe_unavailable", reason="process_probe_failed")
    if not pids:
        return ProbeResult("wechat_not_running")
    try:
        preflight = screen_capture_preflight or preflight_screen_capture
        permitted = call_before(deadline, preflight)
    except Exception:
        permitted = False
    if not permitted:
        return ProbeResult(
            "probe_unavailable", reason="screen_capture_permission_unavailable",
        )
    try:
        get_windows = window_list_provider or macos_windows

        def inspect_windows():
            windows = list(get_windows())
            login = visible_login_window(windows, pids, strict=expected_pid is not None)
            main_key = None
            if expected_pid is not None:
                targets = mini_program_windows(windows, pids)
                if login:
                    return ProbeResult(
                        "window_target_unverified", login_window_visible=True,
                    )
                if absent_window_key and any(
                    absent_window_key
                    == f"{window.get('pid')}:{window.get('window_number')}"
                    for window in windows
                ):
                    return ProbeResult("window_target_unverified")
                if targets and not (
                    len(targets) == 1
                    and (allow_unfocused or targets[0].get("is_onscreen") is True)
                    and type(targets[0].get("window_number")) is int
                    and targets[0]["window_number"] > 0
                ):
                    return ProbeResult("window_target_unverified")
                onscreen = [
                    window for window in windows
                    if window.get("pid") in pids and window.get("layer") == 0
                    and window.get("owner") in WECHAT_NAMES
                    and window.get("is_onscreen") is True
                ]
                if targets and (not onscreen or onscreen[0] is not targets[0]):
                    if allow_unfocused:
                        target = targets[0]
                        key = f"{target['pid']}:{target['window_number']}"
                        return ProbeResult("window_present", key)
                    return ProbeResult("window_target_unverified")
                mains = [
                    window for window in onscreen if window.get("pid") == expected_pid
                    and window.get("name") in WECHAT_NAMES
                    and type(window.get("width")) in (int, float)
                    and type(window.get("height")) in (int, float)
                    and 700 <= window["width"] < math.inf
                    and 500 <= window["height"] < math.inf
                    and type(window.get("window_number")) is int
                    and window["window_number"] > 0
                ]
                if absent_window_key and len(mains) != 1:
                    return ProbeResult("window_target_unverified")
                if len(mains) == 1:
                    main_key = f"{expected_pid}:{mains[0]['window_number']}"
            key = window_key(windows, pids)
            if key is not None:
                return ProbeResult("window_visible", window_key=key)
            return ProbeResult(
                "mini_program_closed",
                login_window_visible=login,
                main_window_key=main_key,
            )

        return call_before(deadline, inspect_windows)
    except Exception:
        return ProbeResult("probe_unavailable", reason="window_probe_failed")


def canonical_path(path):
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("invalid config")
    return path


def private_bytes(path, *, limit=FILE_LIMIT):
    path = canonical_path(path)
    # Open from / without following links in any path component.
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open("/", directory_flags)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(path.name, flags, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077 or info.st_size > limit
            ):
                raise ValueError("invalid config")
            content = stream.read(limit + 1)
    finally:
        os.close(directory)
    if len(content) > limit:
        raise ValueError("invalid config")
    return content


def read_object(path, *, limit=FILE_LIMIT):
    value = json.loads(private_bytes(path, limit=limit))
    if not isinstance(value, dict):
        raise ValueError("invalid config")
    return value


def feishu_settings(config):
    if "env_file" in config:
        keys = {f"OPEN_TRADER_FEISHU_{key.upper()}": key for key in FEISHU_CONFIG}
        values = {}
        for line in private_bytes(Path(config["env_file"])).decode().splitlines():
            key, _, value = line.partition("=")
            field = keys.get(key.strip())
            if field is not None:
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                values[field] = value
        config = values
    if not all(isinstance(config.get(key), str) and config[key].strip()
               for key in FEISHU_CONFIG):
        raise ValueError("invalid config")
    settings = tuple(config[key] for key in FEISHU_CONFIG)
    if settings[2] not in RECEIVE_ID_TYPES:
        raise ValueError("invalid config")
    return settings


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post_json_http(url, body, headers, timeout):
    request = Request(
        url, data=json.dumps(body, ensure_ascii=False).encode(), method="POST",
        headers={"Content-Type": "application/json"} | headers,
    )
    https = HTTPSHandler(context=ssl.create_default_context())
    opener = build_opener(NoRedirect(), https)
    with opener.open(request, timeout=timeout) as response:
        body = response.read(FILE_LIMIT + 1)
    if len(body) > FILE_LIMIT:
        raise OSError("alert response exceeds the supported size")
    try:
        return json.loads(body)
    except (ValueError, RecursionError):
        raise OSError("alert response could not be read") from None


class AlertDeliveryError(Exception):
    """Delivery was rejected or never attempted."""


def accepted(response, *keys):
    if isinstance(response, dict):
        code = next((response[key] for key in keys if key in response), None)
        if (type(code) is int and code == 0) or code == "0":
            return
        if type(code) is int or (isinstance(code, str) and code):
            raise AlertDeliveryError
    raise OSError("alert response did not confirm delivery")


def send_feishu_app(settings, incident, text, post):
    app_id, app_secret, id_type, receive_id = settings
    try:
        result = post(
            f"{FEISHU}/auth/v3/tenant_access_token/internal",
            {"app_id": app_id, "app_secret": app_secret}, {},
        )
        accepted(result, "code")
    except Exception as error:
        # No message request has been made.
        raise AlertDeliveryError from error
    token = result.get("tenant_access_token")
    if not isinstance(token, str) or not token:
        raise AlertDeliveryError
    delivery_id = uuid.uuid5(uuid.NAMESPACE_URL, json.dumps(
        [incident, app_id, id_type, receive_id],
        ensure_ascii=False, separators=(",", ":"),
    ))
    result = post(f"{FEISHU}/im/v1/messages?receive_id_type={id_type}", {
        "receive_id": receive_id, "msg_type": "text",
        "content": json.dumps({"text": text}, ensure_ascii=False),
        "uuid": str(delivery_id),
    }, {"Authorization": f"Bearer {token}"})
    accepted(result, "code")


def send_feishu_webhook(config, text, post):
    url = config.get("url")
    if not isinstance(url, str):
        raise ValueError("invalid config")
    endpoint = urlsplit(url)
    secret = config.get("secret")
    if (
        endpoint.scheme != "https" or not endpoint.hostname
        or endpoint.username is not None or endpoint.password is not None
        or (secret is not None and not isinstance(secret, str))
    ):
        raise ValueError("invalid config")
    body = {"msg_type": "text", "content": {"text": text}}
    if secret:
        timestamp = str(int(time.time()))
        key = f"{timestamp}\n{secret}".encode()
        sign = base64.b64encode(hmac.digest(key, b"", hashlib.sha256)).decode("ascii")
        body.update(timestamp=timestamp, sign=sign)
    accepted(post(url, body, {}), "code", "StatusCode")


NOTIFICATION_SCRIPT = """
on run argv
    display notification (item 2 of argv) with title (item 1 of argv)
end run
"""


def run_alert_command(argv, payload, timeout):
    try:
        result = subprocess.run(
            argv, input=payload, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, timeout=timeout,
        )
    except (FileNotFoundError, PermissionError):
        raise AlertDeliveryError from None
    if result.returncode:
        # An executable can deliver before exiting with an error.
        raise OSError("alert command did not confirm delivery")


def send_command_alert(config, alert):
    path = canonical_path(Path(config.get("path", "")))
    try:
        info = path.lstat()
    except OSError:
        raise ValueError("invalid config") from None
    if (
        path.resolve(strict=True) != path or not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid() or info.st_mode & 0o022
        or not os.access(path, os.X_OK)
    ):
        raise ValueError("invalid config")
    payload = {key: alert[key] for key in ALERT_FIELDS}
    data = json.dumps(payload, ensure_ascii=False).encode()
    run_alert_command([str(path)], data, DELIVERY_TIMEOUT)


def safe_transport_error(error):
    if isinstance(error, AlertDeliveryError) and error.__cause__ is not None:
        error = error.__cause__
    if (
        isinstance(error, HTTPError) and type(error.code) is int
        and 100 <= error.code <= 599
    ):
        return f"HTTP {error.code}"
    if isinstance(error, URLError):
        error = error.reason
    if isinstance(error, ssl.SSLError):
        return "TLS error"
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        return "timed out"
    return "transport error"


def confirmed_delivery_failure(error):
    if isinstance(error, AlertDeliveryError):
        return True
    if isinstance(error, HTTPError):
        code = error.code
        return type(code) is int and 400 <= code <= 499 and code != 408
    if isinstance(error, URLError):
        error = error.reason
    return isinstance(error, ssl.SSLCertVerificationError)


def send_configured_alert(home, incident, alert, *, post_json=None):
    try:
        config = read_object(home / CONFIG_DIR / "wechat-alert.json")
    except FileNotFoundError:
        return "disabled", None
    except (OSError, ValueError, RecursionError):
        return "failed", "invalid config"

    deadline = time.monotonic() + DELIVERY_TIMEOUT

    def post(url, body, headers):
        http = post_json or post_json_http
        try:
            return call_before(deadline, lambda: http(
                url, body, headers, max(0, deadline - time.monotonic()),
            ))
        except (TypeError, ValueError, KeyError):
            raise OSError("alert transport outcome unknown") from None

    try:
        kind = config.get("type")
        text = f"{alert['title']}\n\n{alert['message']}"
        if kind == "feishu_app":
            try:
                settings = feishu_settings(config)
            except OSError:
                raise ValueError("invalid config") from None
            send_feishu_app(settings, incident, text, post)
        elif kind == "feishu_webhook":
            send_feishu_webhook(config, text, post)
        elif kind == "command":
            send_command_alert(config, alert)
        elif kind == "macos_notification":
            run_alert_command(
                ["/usr/bin/osascript", "-e", NOTIFICATION_SCRIPT, "--",
                 alert["title"], alert["message"]], b"", 3.0,
            )
        else:
            raise ValueError("invalid config")
    except (TypeError, ValueError, KeyError):
        return "failed", "invalid config"
    except Exception as error:
        retryable = confirmed_delivery_failure(error)
        return ("failed" if retryable else "unknown"), safe_transport_error(error)
    return "sent", None


def write_probe_state(path, state):
    fd, name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(name).unlink(missing_ok=True)


def read_probe_state(path):
    directory = path.parent.lstat()
    if (
        not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.geteuid()
        or directory.st_mode & 0o077
    ):
        raise ValueError("invalid probe state directory")
    try:
        value = read_object(path)
    except FileNotFoundError:
        return {"schema": 1, "active_incident": None, "reverify": None}
    if value.get("schema") != 1 or any(
        value.get(key) is not None and not isinstance(value[key], dict)
        for key in ("active_incident", "reverify", "hourly_refresh", "morning_refresh")
    ):
        raise ValueError("invalid probe state")
    return value


@contextmanager
def collection_slot_record(home, day, at):
    slot = at.astimezone(TAIPEI).replace(minute=0, second=0, microsecond=0)
    if day != (slot.date() + timedelta(days=int(slot.hour >= 16))).isoformat():
        raise ValueError("collection slot does not match its report day")
    directory = home / CONFIG_DIR / "daily-state"
    if canonical_path(directory).resolve(strict=True) != directory:
        raise ValueError("collection state directory is not canonical")
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError("collection state directory must be private")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = directory / f"{day}.collection-{slot:%H}.json"
        try:
            record = read_object(path)
        except FileNotFoundError:
            record = None
        if record is not None and (
            record.get("slot") != slot.isoformat(timespec="minutes")
            or type(record.get("used")) is not bool
        ):
            raise ValueError("collection state does not match its original slot")
        yield path, slot, record
    finally:
        os.close(fd)


def prepare_collection_slot(home, day, at):
    with collection_slot_record(home, day, at) as (path, slot, record):
        if record is not None:
            return
        try:
            wake = read_object(path.with_name("scheduled-slot.json"))
        except FileNotFoundError:
            pass
        else:
            previous = instant(wake.get("slot"))
            if previous is None or previous >= slot:
                return
        write_probe_state(path, {
            "slot": slot.isoformat(timespec="minutes"), "launch": None, "used": False,
            "refresh": None,
        })


def collection_wake_matches(path, day, launch, slot):
    wake = read_object(path.with_name("scheduled-slot.json"))
    owner = read_object(path.with_name(f"{day}.launch.json"))
    return (
        owner.get("launch") == launch
        and (wake.get("day"), wake.get("launch"), wake.get("mode"),
             instant(wake.get("slot"))) == (day, launch, "normal", slot)
    )


def authorize_collection_window(
    home, day, launch, at, now, *, ordinary=True, login=False,
):
    with collection_slot_record(home, day, at) as (path, slot, record):
        if record is None or not slot <= now < slot + timedelta(hours=1):
            return
        if not collection_wake_matches(path, day, launch, slot):
            return
        if login:
            require_ordinary_recovery(now, home=home, login_authorized=True)
            record["login_launch"] = launch
        if ordinary:
            try:
                require_ordinary_recovery(now, home=home)
            except ValueError:
                if not login:
                    raise
            else:
                record["launch"] = launch
        write_probe_state(path, record)


def claim_collection_window(home, day, at, *, now, launch=None, login=False):
    """Spend the shared opportunity before leaving the lock to touch a window."""
    with collection_slot_record(home, day, at) as (path, slot, record):
        if (
            record is None or record["used"]
            or not slot <= now.astimezone(TAIPEI) < slot + timedelta(hours=1)
        ):
            raise ValueError("collection slot has no remaining window recovery")
        if launch is not None:
            require_collection_delivery(path, record, day, launch, slot, login=login)
            require_ordinary_recovery(now, home=home, login_authorized=login)
        write_probe_state(path, record | {"used": True})


def require_collection_delivery(path, record, day, launch, slot, *, login=False):
    field = "login_launch" if login else "launch"
    if (
        record is None or record.get(field) != launch
        or not collection_wake_matches(path, day, launch, slot)
    ):
        raise ValueError("collection window delivery is unverified")


def claim_board_refresh(state, not_sent, home, now):
    day, launch, slot = require_scheduled_recovery(state, home, now)
    with collection_slot_record(home, day, slot) as (path, _, record):
        require_collection_delivery(path, record, day, launch, slot)
        require_ordinary_recovery(now, home=home)
        if "refresh" not in record:
            raise ValueError("previous refresh outcome is unverified")
        if not_sent is not None and record["refresh"] == [launch, not_sent]:
            write_probe_state(path, record | {"refresh": None})
            return {"status": "refresh_available"}
        if not_sent is not None or record["refresh"] is not None:
            return {"status": "observe_only"}
        token = uuid.uuid4().hex
        write_probe_state(path, record | {"refresh": [launch, token]})
        return {"status": "refresh_once", "token": token,
                "slot_end": (slot + timedelta(hours=1)).isoformat()}


def instant(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return result if result.utcoffset() is not None else None


def alert_payload(kind, day, now):
    slot = now.strftime("%H:%M")
    guidance = "请打开官方微信 → 趋势动物Pro。"
    if kind == "login_blocked":
        guidance = "请在官方微信手动处理登录或安全验证，再打开趋势动物Pro。"
    return {
        "event": "wechat_outage", "kind": kind, "day": day, "slot": slot,
        "title": "趋势动物日报提醒",
        "message": f"{ALERT_REASONS[kind]}。报告日 {day}，时段 {slot}。{guidance}",
    }


def update_probe_state(
    home, path, probe, visual, day, now, notify, *,
    saw_non_visible: bool = False, reprobe_status: str | None = None,
):
    state = read_probe_state(path)
    if visual.get("login_blocked") is not True:
        state.pop("last_reopen_blocked_at", None)
    checked_at = now.isoformat()
    state["last_probe"] = {
        "status": probe.status, "checked_at": checked_at,
        "window_key": probe.window_key,
    }
    if reprobe_status is not None:
        state["last_probe"]["reprobe_status"] = reprobe_status
    previous_grant = state.get("reverify")
    if previous_grant is not None and (probe.status in UNAVAILABLE or saw_non_visible):
        previous_grant["seen_non_visible"] = True

    incident = state.get("active_incident")
    kind = "login_blocked" if visual.get("login_blocked") is True else probe.status
    if incident is not None and fresh_visual(visual, incident):
        incident = None
        state["active_incident"] = None
    if kind not in ALERT_REASONS:
        if probe.status == "window_visible":
            state["active_incident"] = None
        write_probe_state(path, state)
        return state
    if incident is None:
        incident = {
            "id": secrets.token_hex(16), "initial_kind": kind, "opened_at": checked_at,
            "alerted_at": None, "alert_attempts": 0, "alert_outcome": "failed",
            "last_error": None,
        }
        state["active_incident"] = incident
    incident.update(latest_kind=kind, last_seen_at=checked_at)
    if incident["alert_outcome"] != "failed" or incident["alert_attempts"] >= 2:
        write_probe_state(path, state)
        return state

    # Reserve the attempt durably before contacting the sink.
    incident.update(
        alert_attempts=incident["alert_attempts"] + 1,
        alert_outcome="unknown",
        last_error="delivery outcome unknown",
    )
    write_probe_state(path, state)
    try:
        outcome, error = notify(home, incident["id"], alert_payload(kind, day, now))
    except Exception:
        outcome, error = "unknown", "transport error"
    incident.update(alert_outcome=outcome, last_error=error)
    if outcome == "sent":
        incident["alerted_at"] = checked_at
    write_probe_state(path, state)
    return state


def fresh_visual(visual, incident):
    if (
        incident["latest_kind"] == "login_blocked"
        and visual.get("login_blocked") is False
    ):
        return True
    observed = [instant(visual.get("last_verified_observed_at"))]
    active = visual.get("active")
    if isinstance(active, dict):
        observed.append(instant(active.get("observed_at")))
    reference = instant(incident.get("last_seen_at")) or instant(incident["opened_at"])
    return reference is not None and any(
        at is not None and at > reference for at in observed
    )


def can_dispatch_incident_recovery(state):
    if not isinstance(state, dict):
        return False
    return isinstance(state.get("active_incident"), dict)


def reverify_cooldown_elapsed(blocked_at, now):
    blocked_at = instant(blocked_at)
    if blocked_at is None or now < blocked_at + REVERIFY_COOLDOWN:
        return False
    blocked_hour = blocked_at.astimezone(now.tzinfo).replace(
        minute=0, second=0, microsecond=0,
    )
    return now.replace(minute=0, second=0, microsecond=0) > blocked_hour


def can_dispatch_hourly_refresh(visual, probe, now):
    blocked_at = instant(visual.get("blocked_at"))
    return (
        visual.get("login_hard_stop") is not True
        and visual.get("qr_cleanup_pending") is not True
        and probe.status in UNAVAILABLE
        and blocked_at is not None
        and blocked_at < now
    )


def can_auto_reverify(visual, state, probe, day, now):
    if (
        visual.get("login_blocked") is not True or probe.status != "window_visible"
        or not reverify_cooldown_elapsed(visual.get("blocked_at"), now)
    ):
        return False
    grant = state.get("reverify")
    if (
        grant is None or grant.get("blocked_at") != visual["blocked_at"]
        or grant.get("outcome") == "tab_busy"
    ):
        return True
    attempted_at = instant(grant.get("attempted_at"))
    return attempted_at is not None and now >= attempted_at + REVERIFY_COOLDOWN and (
        grant.get("seen_non_visible") is True or day != grant.get("day")
        or (bool(probe.window_key) and probe.window_key != grant.get("window_key"))
    )


def issue_reverify_grant(path, state, visual, probe, day, launch, now):
    token = secrets.token_hex(16)
    state["reverify"] = {
        "blocked_at": visual["blocked_at"], "attempted_at": now.isoformat(),
        "day": day, "slot": now.isoformat(timespec="minutes"), "launch": launch,
        "window_key": probe.window_key, "token": token, "issued_at": now.isoformat(),
        "expires_at": (now + timedelta(minutes=55)).isoformat(),
        "outcome": "dispatched", "seen_non_visible": False,
    }
    write_probe_state(path, state)
    return token


def mark_reverify_tab_busy(path, state):
    state["reverify"].update(outcome="tab_busy", token=None)
    write_probe_state(path, state)


def recovery_window_key(value):
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*:[1-9][0-9]*", value)


def require_ordinary_recovery(now, *, home=None, login_authorized=False):
    """Use the scheduler's own read-only pause and token state."""
    home = Path.home() if home is None else home
    try:
        probe = read_probe_state(home / CONFIG_DIR / "daily-state" / PROBE_STATE)
    except FileNotFoundError:
        probe = {}
    reverify = probe.get("reverify") or {}
    if reverify.get("token") is not None or reverify.get("outcome") == "dispatched":
        expires = instant(reverify.get("expires_at"))
        if expires is None or now <= expires:
            raise ValueError("host reverify authority is active or unverified")
    incident = probe.get("active_incident") or {}
    if incident.get("latest_kind") == "login_blocked" and not login_authorized:
        raise ValueError("host visual observation is paused")

    visual_path = (
        home / ".local/share/trend-animals/reports/_evidence/.hourly-visual.json"
    )
    try:
        visual = read_object(visual_path, limit=16_000_000)
    except FileNotFoundError:
        return
    if visual.get("login_hard_stop", False) is not False or (
        not login_authorized and any(
            visual.get(key, False) is not False
            for key in ("login_blocked", "qr_cleanup_pending")
        )
    ):
        raise ValueError("host visual observation is paused")


def unresponsive_recovery(
    action,
    path,
    proof,
    *,
    probe=probe_wechat_window,
    clock=lambda: datetime.now().astimezone(),
):
    """Authorize one action per phase for the already approved visual round."""
    home = Path.home().resolve()
    evidence = home / ".local/share/trend-animals/reports/_evidence"
    scheduled = path.is_relative_to(evidence)
    required_phase = {
        "claim": "adjusted" if scheduled else None,
        "closed": "close_once", "verify": "reopen_once",
    }
    canonical_path(path)
    parent = path.parent
    if parent.resolve() != parent:
        raise ValueError("recovery round directory is not canonical")
    directory = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        owner = os.fstat(directory)
        if owner.st_uid != os.geteuid() or owner.st_mode & 0o077:
            raise ValueError("recovery round directory must be private")
        fcntl.flock(directory, fcntl.LOCK_EX)
        try:
            state = read_object(path)
        except FileNotFoundError:
            state = None
        if (
            action not in required_phase
            or (state or {}).get("status") != required_phase[action]
            or (not scheduled and action == "claim" and state is not None)
            or (state is not None and state.get("actor") == "supervised")
        ):
            raise ValueError("window recovery has no remaining action for this phase")
        try:
            pid = proof.get("wechat_pid")
            key = proof.get("approved_window_key")
            foreground = proof.get("foreground_window_key")
            if not (
                proof.get("executable") == WECHAT_EXECUTABLE
                and type(pid) is int
                and pid > 0
                and recovery_window_key(key)
                and proof.get("authorized") is True
                and proof.get("logged_in") is True
                and proof.get("security_prompt") is False
                and proof.get("host_reverify") is False
                and proof.get("target") == "趋势动物Pro"
                and (action == "claim" or (pid, key) == (
                    state["pid"], state["window_key"],
                ))
            ):
                raise ValueError(
                    "official logged-in target or round authorization unverified"
                )
            if action == "closed":
                observed = probe(expected_pid=pid, absent_window_key=key)
            else:
                observed = probe(expected_pid=pid)
            now = clock()
            require_ordinary_recovery(now)
            if scheduled:
                day, launch, slot = require_scheduled_recovery(path, home, now)
            if observed.login_window_visible:
                raise ValueError("WeChat shows a login window")
            if action == "claim":
                attempts = proof.get("minimize_restore_attempts")
                if not (
                    type(attempts) is int
                    and attempts == 1
                    and proof.get("symptom") in ("unresponsive", "still_loading")
                    and proof.get("close_menu_action") == "performClose:"
                    and observed.status == "window_visible"
                    and observed.window_key == key
                    and foreground == key
                ):
                    raise ValueError(
                        "unresponsive foreground window or File menu unverified"
                    )
                if scheduled:
                    _, _, _, _, adjusted = verify_collection_failure(
                        path, proof, home, day, slot, now,
                    )
                    bound = state["main_pid"], state["window_key"]
                    if not adjusted or bound != (pid, key):
                        raise ValueError("manual target differs from adjusted window")
                    with collection_slot_record(home, day, slot) as (location, _, row):
                        require_collection_delivery(location, row, day, launch, slot)
                        if not row["used"]:
                            raise ValueError("window adjustment was not reserved")
                status = "close_once"
            elif action == "closed":
                if not (
                    proof.get("close_performed") is True
                    and observed.status == "mini_program_closed"
                ):
                    raise ValueError("old mini-program window did not close")
                status = "reopen_once"
            else:
                overlap = proof.get("overlapping_rows")
                board_at = instant(proof.get("board_observed_at"))
                reopen_granted_at = instant(state.get("granted_at"))
                if not (
                    proof.get("reopen_status") == "opened"
                    and observed.status == "window_visible"
                    and recovery_window_key(foreground)
                    and observed.window_key == foreground
                    and foreground != key
                    and proof.get("board_group") == "金融资产"
                    and proof.get("board_refreshed") is True
                    and board_at
                    and reopen_granted_at
                    and reopen_granted_at <= board_at <= now
                    and type(overlap) is int
                    and overlap > 0
                ):
                    raise ValueError("reopened window or refreshed board is unverified")
                status = "recovered"
        except (KeyError, OSError, ValueError):
            if state is not None:
                write_probe_state(path, state | {"status": "stopped"})
            raise
        write_probe_state(
            path,
            {
                "pid": pid,
                "window_key": key,
                "status": status,
                "granted_at": now.isoformat(),
            },
        )
        return status
    finally:
        os.close(directory)


def recovery_opener():
    helper = Path(__file__).resolve()
    if helper.parent == Path.home() / CONFIG_DIR:
        from daily_release import SERVICE_ROOT

        service_root = SERVICE_ROOT
    else:
        service_root = helper.parents[1]

    return (
        service_root / ".agents/skills/wechat-remote-recovery/scripts"
        / "open_trend_pro.swift"
    )


def verified_recovery_opener(path):
    script = canonical_path(path)
    info = script.lstat()
    if (
        script.resolve(strict=True) != script or not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid() or info.st_mode & 0o022 or info.st_nlink != 1
    ):
        raise ValueError("same-release opener is unverified")
    return script


def official_wechat_main(*, timeout):
    roots = wechat_processes(
        subprocess.run, timeout, native_macos=True, roots_only=True,
    )
    if len(roots) != 1:
        raise ValueError("official WeChat main process is unverified")
    return roots.pop()


def ax_close_window(main_pid, key, deadline):
    """Close only the AX window that owns the independently verified CG window ID."""
    pid, number = map(int, key.split(":"))
    ax = macos_framework("ApplicationServices")
    cf = macos_framework("CoreFoundation")
    ptr, integer = ctypes.c_void_p, ctypes.c_int
    get_window = getattr(ax, "_AXUIElementGetWindow", None)
    if get_window is None:
        return False
    for function, args, result in (
        (ax.AXUIElementCreateApplication, [integer], ptr),
        (ax.AXUIElementCopyAttributeValue, [ptr, ptr, ctypes.POINTER(ptr)], integer),
        (ax.AXUIElementPerformAction, [ptr, ptr], integer),
        (get_window, [ptr, ctypes.POINTER(ctypes.c_uint32)], integer),
        (cf.CFStringCreateWithCString, [ptr, ctypes.c_char_p, ctypes.c_uint32], ptr),
        (cf.CFEqual, [ptr, ptr], ctypes.c_bool),
        (cf.CFRelease, [ptr], None),
    ):
        function.argtypes, function.restype = args, result
    owned = []

    def retain(value):
        if not value:
            raise ValueError("WeChat accessibility target is unverified")
        owned.append(value)
        return value

    def label(name):
        return retain(cf.CFStringCreateWithCString(None, name.encode(), 0x08000100))

    def attribute(element, name):
        value = ptr()
        if ax.AXUIElementCopyAttributeValue(element, label(name), ctypes.byref(value)):
            raise ValueError("WeChat accessibility attribute is unavailable")
        return retain(value.value)

    try:
        application = retain(ax.AXUIElementCreateApplication(pid))
        focused = attribute(application, "AXFocusedWindow")
        ref = ctypes.c_uint32()
        if (
            get_window(focused, ctypes.byref(ref)) or ref.value != number
            or not cf.CFEqual(attribute(focused, "AXTitle"), label("趋势动物Pro"))
        ):
            return False
        close = attribute(focused, "AXCloseButton")
        press = label("AXPress")
        require_ordinary_recovery(datetime.now().astimezone())
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        observed = probe_wechat_window(expected_pid=main_pid, timeout=remaining)
        return (
            observed.status == "window_visible" and observed.window_key == key
            and not observed.login_window_visible and time.monotonic() < deadline
            and ax.AXUIElementPerformAction(close, press) == 0
        )
    finally:
        for value in reversed(owned):
            cf.CFRelease(value)


def close_verified_window(main_pid, key, *, timeout):
    # Keep the AX call in a bounded subprocess, so a wedged UI cannot act late
    # after the supervisor returns. The child rechecks the exact window ID.
    start = (
        "import runpy, sys; "
        "close = runpy.run_path(sys.argv[1])['ax_close_window']; "
        "raise SystemExit(0 if close(int(sys.argv[2]), sys.argv[3], "
        "float(sys.argv[4])) else 2)"
    )
    result = subprocess.run(
        [
            sys.executable, "-I", "-c", start, str(Path(__file__).resolve()),
            str(main_pid), key, str(time.monotonic() + timeout),
        ],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
    )
    return result.returncode == 0


def running_window_action(action, pid, key, *, timeout, slot_end):
    script = verified_recovery_opener(recovery_opener())
    if not recovery_window_key(key):
        raise ValueError("official recovery window key is unverified")
    args = {
        "open": ["--running-pid", str(pid), key],
        "raise": ["--restore-running-window", str(pid), key],
        "adjust": ["--adjust-running-window", str(pid), key],
    }[action]
    result = subprocess.run(
        ["/usr/bin/swift", str(script), *args, str(slot_end.timestamp())],
        stdin=subprocess.DEVNULL,
        capture_output=True, timeout=timeout,
    )
    if result.returncode:
        raise ValueError("restricted WeChat window action was unverified")
    return json.loads(result.stdout)


def require_scheduled_recovery(path, home, now):
    base = home / ".local/share/trend-animals/reports/_evidence"
    parts = canonical_path(path).relative_to(base).parts
    if len(parts) != 5:
        raise ValueError("invalid scheduled recovery state path")
    day, rounds, launch, slot_label, name = parts
    slot = instant(slot_label)
    if (
        rounds != ".hourly-rounds" or name != "unresponsive-recovery.json"
        or not re.fullmatch(r"[0-9a-f]{32}", launch) or slot is None
    ):
        raise ValueError("invalid scheduled recovery state path")
    slot = slot.astimezone(TAIPEI)
    report_day = (slot.date() + timedelta(days=int(slot.hour >= 16))).isoformat()
    if (
        day != report_day or slot.minute or slot.second or slot.microsecond
        or slot.isoformat(timespec="minutes") != slot_label
        or not slot <= now < slot + timedelta(hours=1)
    ):
        raise ValueError("scheduled recovery slot is inactive or unverified")
    owner = read_object(home / CONFIG_DIR / "daily-state" / f"{day}.launch.json")
    if (owner.get("day"), owner.get("launch")) != (day, launch):
        raise ValueError("scheduled recovery launch changed")
    return day, launch, slot


def recover_unresponsive_window(
    path, *, home=None, probe=probe_wechat_window,
    main_pid_resolver=official_wechat_main,
    closer=close_verified_window, reopener=None, open_script=None,
    after_adjustment=False,
    clock=lambda: datetime.now().astimezone(), total_timeout=25.0, poll_interval=0.25,
    monotonic_clock=time.monotonic, sleep=time.sleep,
):
    """Consume one round grant and supervise the close/reopen sequence."""
    deadline = monotonic_clock() + total_timeout
    home = (Path.home() if home is None else home).resolve(strict=True)

    def remaining():
        slot_remaining = (slot_end - clock()).total_seconds()
        seconds = min(deadline - monotonic_clock(), slot_remaining)
        if seconds <= 0:
            raise TimeoutError("window recovery deadline expired")
        return seconds

    def observe(pid, *, absent=None):
        observation = probe(
            expected_pid=pid, timeout=remaining(), absent_window_key=absent,
        )
        if (
            observation.login_window_visible
            or observation.status not in {"window_visible", "mini_program_closed"}
        ):
            raise ValueError("official logged-in WeChat is unverified")
        return observation

    def wait_for(pid, accept):
        while True:
            observation = observe(pid)
            if accept(observation):
                return observation
            sleep(min(poll_interval, remaining()))

    day, launch, slot = require_scheduled_recovery(path, home, clock())
    slot_end = slot + timedelta(hours=1)
    if path.parent.resolve() != path.parent:
        raise ValueError("recovery round directory is not canonical")
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    recorded = {}
    try:
        parent = os.fstat(fd)
        if parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
            raise ValueError("recovery round directory must be private")
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                sleep(min(poll_interval, remaining()))
        previous = read_object(path) if os.path.lexists(path) else {}
        if (previous and not after_adjustment) or (
            after_adjustment and previous.get("status") != "adjusted"
        ):
            return {
                "status": "stopped",
                "reason": "window recovery has no remaining action",
            }

        try:
            remaining()
            script = verified_recovery_opener(
                open_script if open_script is not None else recovery_opener()
            )
            require_ordinary_recovery(clock(), home=home)
            pid = main_pid_resolver(timeout=remaining())
            if type(pid) is not int or pid <= 0:
                raise ValueError("official WeChat main process is unverified")
            old = observe(pid)
            if (
                old.status != "window_visible"
                or not recovery_window_key(old.window_key)
            ):
                raise ValueError("unresponsive foreground window is unverified")
            if after_adjustment:
                planned = previous.get("main_pid"), previous.get("window_key")
                if planned != (pid, old.window_key):
                    raise ValueError("adjusted window changed before closing")
            else:
                claim_collection_window(home, day, slot, now=clock(), launch=launch)
            recorded = {
                "main_pid": pid, "window_key": old.window_key,
                "granted_at": clock().isoformat(), "status": "close_once",
                "actor": "supervised",
            }
            write_probe_state(path, recorded)
            fcntl.flock(fd, fcntl.LOCK_UN)
            require_ordinary_recovery(clock(), home=home)
            if observe(pid) != old:
                raise ValueError("WeChat window changed before closing")
            require_scheduled_recovery(path, home, clock())
            if not closer(pid, old.window_key, timeout=remaining()):
                raise ValueError("verified mini-program window did not close")
            while (observation := observe(pid)) == old:
                sleep(min(poll_interval, remaining()))
            if observation.status != "mini_program_closed":
                raise ValueError("WeChat window changed while closing")
            require_ordinary_recovery(clock(), home=home)
            recorded["status"] = "reopen_once"
            write_probe_state(path, recorded)
            main = observe(pid, absent=old.window_key)
            if main.status != "mini_program_closed":
                raise ValueError("WeChat window changed before reopening")
            require_scheduled_recovery(path, home, clock())
            opened = (
                reopener(script, timeout=remaining()) if reopener is not None
                else running_window_action(
                    "open", pid, main.main_window_key,
                    timeout=remaining(), slot_end=slot_end,
                )
            )
            if (
                not isinstance(opened, dict) or opened.get("status") != "opened"
                or type(opened.get("window_number")) is not int
                or opened["window_number"] <= 0
            ):
                raise ValueError("same-release opener did not open a new window")
            new = wait_for(pid, lambda value: (
                value.status == "window_visible"
                and recovery_window_key(value.window_key)
                and value.window_key != old.window_key
                and int(value.window_key.split(":")[1]) == opened["window_number"]
            ))
            result = {
                "status": "recovered", "old_window_key": old.window_key,
                "new_window_key": new.window_key,
            }
            write_probe_state(path, recorded | result)
            return result
        except (
            OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt,
        ) as error:
            interrupted = isinstance(error, KeyboardInterrupt)
            reason = "interrupted" if interrupted else str(error)
            result = {"status": "stopped", "reason": reason}
            if recorded or not after_adjustment:
                write_probe_state(path, recorded | result)
            if interrupted:
                raise
            return result
    finally:
        os.close(fd)


def verify_collection_failure(path, proof, home, day, slot, now):
    script = verified_recovery_opener(recovery_opener())
    sys.path.insert(0, str(script.parents[4] / "src"))
    from trend_v3.collection_recovery import (
        COLLECTION_FAILURES,
        COLLECTION_STEPS,
        PageCheckpointStore,
        RecoveryPolicy,
        checkpoint_progress,
        collection_progress,
    )

    step, observed = proof.get("step"), instant(proof.get("observed_at"))
    owner = read_object(home / CONFIG_DIR / "daily-state" / f"{day}.launch.json")
    created = owner.get("created_ms")
    duration, scope = proof.get("duration_seconds"), proof.get("scope_key")
    policy = RecoveryPolicy()
    if (
        step not in COLLECTION_STEPS or proof.get("outcome") not in COLLECTION_FAILURES
        or not (observed is not None and slot <= observed <= now)
        or type(created) is not int or observed.timestamp() * 1000 < created
        or proof.get("tool_available") is not True
        or proof.get("screen_verified") is not True
        or proof.get("user_active") is not False
        or proof.get("security_prompt") is not False
        or type(duration) not in (int, float)
        or not 0 <= duration < policy.step_timeout_seconds
        or (step == "page" and not scope)
    ):
        raise ValueError("collection failure or its remaining budget is unverified")
    budget = {}
    if scope is not None:
        evidence = home / ".local/share/trend-animals/reports/_evidence"
        checkpoint = PageCheckpointStore(evidence, day).load(scope)
        if checkpoint["hard_stop"]:
            raise ValueError("collection scope has a hard stop")
        budget = checkpoint_progress(checkpoint)
    if collection_progress(step, active=True, **budget)["decision"] != "diagnose":
        raise ValueError("collection step has no remaining recovery")
    checks = proof.get("unresponsive_checks", 0)
    after_adjustment = proof.get("minimize_restore_failed") is True
    if (
        type(checks) is not int or checks not in (0, 2)
        or (after_adjustment and checks != 2)
    ):
        raise ValueError("unresponsive window has not been verified twice")
    if after_adjustment:
        previous = read_object(path, limit=FILE_LIMIT)
        adjusted_at = instant(previous.get("adjusted_at"))
        if (
            previous.get("status") != "adjusted" or adjusted_at is None
            or not adjusted_at < observed
            or previous.get("step") != step or previous.get("scope_key") != scope
        ):
            raise ValueError("fresh check of the adjusted window is unverified")
    return script, step, scope, checks, after_adjustment


def recover_collection_window(
    path, proof, *, home, clock, timeout=25.0, close_only=False,
):
    deadline = time.monotonic() + timeout

    def remaining():
        seconds = min(deadline - time.monotonic(), (slot_end - clock()).total_seconds())
        if seconds <= 0:
            raise TimeoutError("collection window recovery timed out")
        return seconds

    now = clock()
    day, launch, slot = require_scheduled_recovery(path, home, now)
    slot_end = slot + timedelta(hours=1)
    script, step, scope, checks, after_adjustment = verify_collection_failure(
        path, proof, home, day, slot, now,
    )
    if close_only and not after_adjustment:
        raise ValueError("closing requires a verified ineffective window adjustment")
    with collection_slot_record(home, day, slot) as (record_path, _, record):
        require_collection_delivery(record_path, record, day, launch, slot)
        if record["used"] != after_adjustment:
            raise ValueError("collection slot has no remaining window recovery")
    require_ordinary_recovery(now, home=home)
    pid = official_wechat_main(timeout=remaining())
    if type(pid) is not int or pid <= 0:
        raise ValueError("official WeChat main process is unverified")
    def observe(*, allow_unfocused=False):
        return probe_wechat_window(
            expected_pid=pid, timeout=remaining(), allow_unfocused=allow_unfocused,
        )

    current = observe(allow_unfocused=True)
    if current.login_window_visible:
        raise ValueError("WeChat shows a login window")
    key = current.window_key or current.main_window_key
    if (
        not recovery_window_key(key) or proof.get("approved_window_key") != key
        or type(proof.get("wechat_pid")) is not int or proof["wechat_pid"] != pid
    ):
        raise ValueError("WeChat identity changed since the collection observation")
    if after_adjustment:
        if current.status != "window_visible":
            raise ValueError("unresponsive foreground window is unverified")
        result = recover_unresponsive_window(
            path, home=home, clock=clock, probe=probe_wechat_window,
            main_pid_resolver=official_wechat_main, closer=close_verified_window,
            total_timeout=remaining(), after_adjustment=True, open_script=script,
        )
        if close_only:
            return result
        if result["status"] != "recovered":
            raise ValueError(result["reason"])
        return {"status": "window_ready"}
    if current.status in {"window_visible", "window_present"} and recovery_window_key(
        current.window_key,
    ):
        if checks == 2:
            if current.status != "window_visible" or os.path.lexists(path):
                raise ValueError("foreground window adjustment is unverified")
            action, expected = "adjust", "adjusted"
        else:
            action, expected = "raise", "raised"
    elif current.status == "mini_program_closed" and not checks:
        action, expected = "open", "opened"
    else:
        raise ValueError("current official WeChat window is unverified")
    claim_collection_window(home, day, slot, now=clock(), launch=launch)
    confirmed = observe(allow_unfocused=True)
    if confirmed != current:
        raise ValueError("WeChat window changed before recovery")
    require_scheduled_recovery(path, home, clock())
    require_ordinary_recovery(clock(), home=home)
    if action == "adjust":
        adjusted = {
            "status": "adjusting", "main_pid": pid, "window_key": current.window_key,
            "step": step, "scope_key": scope,
        }
        write_probe_state(path, adjusted)
    result = running_window_action(
        action, pid, key, timeout=remaining(), slot_end=slot_end,
    )
    observed_window = observe()
    if not (
        isinstance(result, dict) and result.get("status") == expected
        and observed_window.status == "window_visible"
        and not observed_window.login_window_visible
        and recovery_window_key(observed_window.window_key)
        and type(result.get("window_number")) is int
        and int(observed_window.window_key.split(":")[1]) == result["window_number"]
        and (action == "open" or observed_window.window_key == current.window_key)
    ):
        raise ValueError("recovered window is unverified")
    if action == "adjust":
        write_probe_state(path, adjusted | {
            "status": "adjusted", "adjusted_at": clock().isoformat(),
        })
        return {"status": "window_adjusted"}
    return {"status": "window_ready"}


def reopen_after_login(path, home, clock, timeout=20):
    now = clock()
    day, launch, slot = require_scheduled_recovery(path, home, now)
    slot_end = slot + timedelta(hours=1)
    with collection_slot_record(home, day, slot) as (record_path, _, record):
        require_collection_delivery(record_path, record, day, launch, slot, login=True)
    require_ordinary_recovery(now, home=home, login_authorized=True)
    deadline = time.monotonic() + timeout
    pid = official_wechat_main(timeout=timeout)

    def observe():
        return probe_wechat_window(
            expected_pid=pid, timeout=max(0, deadline - time.monotonic()),
        )

    current = observe()
    if current.status == "window_visible" and not current.login_window_visible:
        return {"status": "window_ready"}
    if current.status != "mini_program_closed" or current.login_window_visible:
        raise ValueError("already logged-in official WeChat is unverified")
    claim_collection_window(home, day, slot, now=clock(), launch=launch, login=True)
    require_scheduled_recovery(path, home, clock())
    require_ordinary_recovery(clock(), home=home, login_authorized=True)
    if observe() != current:
        raise ValueError("WeChat window changed before reopening")
    remaining = min(deadline - time.monotonic(), (slot_end - clock()).total_seconds())
    if remaining <= 0:
        raise TimeoutError("post-login window recovery timed out")
    result = running_window_action(
        "open", pid, current.main_window_key, timeout=remaining, slot_end=slot_end,
    )
    observed = observe()
    if not (
        isinstance(result, dict) and result.get("status") == "opened"
        and observed.status == "window_visible" and not observed.login_window_visible
        and recovery_window_key(observed.window_key)
        and type(result.get("window_number")) is int
        and int(observed.window_key.split(":")[1]) == result["window_number"]
    ):
        raise ValueError("post-login window is unverified")
    return {"status": "window_ready"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    operations = parser.add_subparsers(dest="operation", required=True)
    legacy = operations.add_parser("unresponsive")
    legacy.add_argument("phase", choices=("claim", "closed", "verify"))
    legacy.add_argument("--state", required=True, type=Path)
    legacy.add_argument("--proof", required=True, type=Path)
    single = operations.add_parser("recover-unresponsive")
    single.add_argument("--state", required=True, type=Path)
    single.add_argument("--proof", type=Path)
    collection = operations.add_parser("recover-collection")
    collection.add_argument("--state", required=True, type=Path)
    collection.add_argument("--proof", required=True, type=Path)
    post_login = operations.add_parser("reopen-after-login")
    post_login.add_argument("--state", required=True, type=Path)
    refresh = operations.add_parser("claim-refresh")
    refresh.add_argument("--state", required=True, type=Path)
    refresh.add_argument("--not-sent")
    args = parser.parse_args()
    if args.operation == "claim-refresh":
        try:
            result = claim_board_refresh(
                args.state, args.not_sent, Path.home().resolve(), datetime.now(TAIPEI),
            )
        except (OSError, ValueError, RecursionError):
            result = {"status": "observe_only"}
        print(json.dumps(result))
        return 0
    supervised = ("reopen-after-login", "recover-collection", "recover-unresponsive")
    if args.operation in supervised:
        home = Path.home().resolve()
        legacy_close = args.operation == "recover-unresponsive"

        def clock():
            return datetime.now(TAIPEI)

        try:
            if args.operation == "reopen-after-login":
                result = reopen_after_login(args.state, home, clock)
            else:
                if (
                    args.proof is None or args.proof.parent != args.state.parent
                    or args.proof == args.state
                ):
                    raise ValueError("proof must belong to the current round")
                result = recover_collection_window(
                    args.state, read_object(args.proof), home=home, clock=clock,
                    close_only=legacy_close,
                )
        except (
            OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt,
        ) as error:
            status = "stopped" if legacy_close else "pending"
            result = {"status": status, "reason": str(error) or "interrupted"}
        print(json.dumps(result))
        ready = result["status"] in ("window_ready", "window_adjusted", "recovered")
        return 0 if ready else 2
    if args.state == args.proof:
        parser.error("recovery proof and state must be different files")
    try:
        require_scheduled_recovery(
            args.state, Path.home().resolve(), datetime.now(TAIPEI),
        )
        status = unresponsive_recovery(args.phase, args.state, read_object(args.proof))
    except (OSError, ValueError) as error:
        print(f"Window recovery stopped: {error}", file=sys.stderr)
        return 2
    print(json.dumps({"status": status}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
