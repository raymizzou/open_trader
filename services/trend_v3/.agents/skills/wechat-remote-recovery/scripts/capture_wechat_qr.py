"""Capture and locally Vision-verify WeChat desktop login QR windows."""

from __future__ import annotations

import argparse
import ctypes
import errno
import json
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

WECHAT_APP = "/Applications/WeChat.app"
WECHAT_EXECUTABLE = "/Applications/WeChat.app/Contents/MacOS/WeChat"
PS_CMD = ("/bin/ps", "-eo", "pid=,ppid=,comm=,args=")
FRAMEWORKS = Path("/System/Library/Frameworks")
MIN_MAIN_WIDTH = 700
MIN_MAIN_HEIGHT = 500
MIN_LOGIN_WIDTH = 150
MIN_LOGIN_HEIGHT = 150
WECHAT_NAMES = {"WeChat", "微信"}
CG_WINDOW_LIST_OPTION_ONSCREEN_ONLY = 1 << 0
CG_WINDOW_LIST_EXCLUDE_DESKTOP_ELEMENTS = 1 << 4
CG_WINDOW_LIST_OPTIONS = (
    CG_WINDOW_LIST_OPTION_ONSCREEN_ONLY
    | CG_WINDOW_LIST_EXCLUDE_DESKTOP_ELEMENTS
)
DESKTOP_LOGIN_HOSTS = {"login.weixin.qq.com", "login.wechat.com"}
DESKTOP_LOGIN_PATH_RE = re.compile(r"/(?:l|q)/[A-Za-z0-9_=-]{6,}")
WEIXIN_SHORT_PATH_RE = re.compile(r"/x/[A-Za-z0-9_=-]{6,}")
SECURITY_CHALLENGE_MARKERS = (
    "滑块",
    "安全验证",
    "短信",
    "辅助验证",
    "限制登录",
    "封禁",
    "账号异常",
    "冻结",
    "验证码",
    "security verification",
    "captcha",
    "sms verification",
)
ROUTINE_LOGIN_MARKERS = (
    "为了你的账号安全",
    "请重新登录",
    "仅传输文件",
    "扫码登录",
    "进入微信",
    "重新登录",
)

VISION_QR_SWIFT = """import Foundation
import Vision
import ImageIO

guard let path = CommandLine.arguments.dropFirst().first else {
    exit(2)
}
let url = URL(fileURLWithPath: path)
guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
      let cgImage = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
    exit(3)
}
let qrRequest = VNDetectBarcodesRequest()
qrRequest.symbologies = [.qr]
let textRequest = VNRecognizeTextRequest()
textRequest.recognitionLanguages = ["zh-Hans", "en-US"]
textRequest.recognitionLevel = .accurate
let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
try handler.perform([qrRequest, textRequest])
let payloads = (qrRequest.results ?? []).compactMap { $0.payloadStringValue }
let textLines = (textRequest.results ?? []).compactMap {
    $0.topCandidates(1).first?.string
}
let out: [String: Any] = ["qr": payloads, "text": textLines]
let data = try JSONSerialization.data(withJSONObject: out)
if let text = String(data: data, encoding: .utf8) {
    print(text)
}
"""


@dataclass(frozen=True)
class CaptureResult:
    status: str
    output_path: str | None = None
    window_id: int | None = None
    qr_verified: bool = False
    qr_host: str | None = None
    restarts: int = 0
    reason: str | None = None


@dataclass(frozen=True)
class LoginWaitResult:
    status: str
    window_id: int | None = None
    width: float | None = None
    height: float | None = None
    elapsed: float = 0.0
    reason: str | None = None


class _CGRect(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_double),
        ("y", ctypes.c_double),
        ("width", ctypes.c_double),
        ("height", ctypes.c_double),
    ]


def _macos_executable(pid: int) -> str | None:
    proc_pidpath = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pidpath
    proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]
    proc_pidpath.restype = ctypes.c_int
    buf = ctypes.create_string_buffer(4096)
    ctypes.set_errno(0)
    if proc_pidpath(pid, buf, len(buf)) > 0:
        return os.fsdecode(buf.value)
    err = ctypes.get_errno()
    if err == errno.ESRCH:
        return None
    raise OSError(err, "process identity lookup failed")


def _macos_framework(name: str) -> ctypes.CDLL:
    if sys.platform != "darwin":
        raise OSError("macOS framework unavailable")
    return ctypes.CDLL(str(FRAMEWORKS / f"{name}.framework" / name))


def preflight_screen_capture() -> bool:
    preflight = _macos_framework("CoreGraphics").CGPreflightScreenCaptureAccess
    preflight.argtypes = []
    preflight.restype = ctypes.c_bool
    return bool(preflight())


def wechat_processes(
    run_ps: Callable[..., subprocess.CompletedProcess],
    timeout: float = 3.0,
    *,
    native_macos: bool | None = None,
) -> tuple[set[int], set[int]]:
    """Return (root_pids, family_pids) for official WeChat processes."""
    if native_macos is None:
        native_macos = sys.platform == "darwin"
    result = run_ps(
        list(PS_CMD),
        capture_output=True,
        stdin=subprocess.DEVNULL,
        check=True,
        timeout=timeout,
    )
    if result.returncode:
        raise OSError("process table unavailable")
    output = result.stdout
    if isinstance(output, bytes):
        output = output.decode(errors="replace")
    parents: dict[int, int] = {}
    roots: set[int] = set()
    lookup_failed = False
    for row in output.splitlines():
        fields = row.split(None, 3)
        if len(fields) < 3:
            continue
        pid, parent = map(int, fields[:2])
        parents[pid] = parent
        command = fields[2]
        if native_macos:
            if command != "WeChat" and not WECHAT_EXECUTABLE.startswith(command):
                continue
            try:
                resolved = _macos_executable(pid)
            except OSError:
                lookup_failed = True
                continue
            if resolved is None:
                continue
            command = resolved
        if command == WECHAT_EXECUTABLE:
            roots.add(pid)
    if not roots and lookup_failed:
        raise OSError("process identity lookup failed")
    children: dict[int, list[int]] = {}
    for pid, parent in parents.items():
        children.setdefault(parent, []).append(pid)
    family = set(roots)
    pending = list(roots)
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in family:
                family.add(child)
                pending.append(child)
    return roots, family


def macos_windows() -> list[dict]:
    cg = _macos_framework("CoreGraphics")
    cf = _macos_framework("CoreFoundation")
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
    for fn, args, res in functions:
        fn.argtypes = args
        fn.restype = res

    int_keys = (
        ("layer", ptr.in_dll(cg, "kCGWindowLayer")),
        ("pid", ptr.in_dll(cg, "kCGWindowOwnerPID")),
        ("window_number", ptr.in_dll(cg, "kCGWindowNumber")),
    )
    str_keys = (
        ("name", ptr.in_dll(cg, "kCGWindowName")),
        ("owner", ptr.in_dll(cg, "kCGWindowOwnerName")),
    )
    onscreen_key = ptr.in_dll(cg, "kCGWindowIsOnscreen")
    bounds_key = ptr.in_dll(cg, "kCGWindowBounds")

    windows = cg.CGWindowListCopyWindowInfo(CG_WINDOW_LIST_OPTIONS, 0)
    if not windows:
        raise OSError("window list unavailable")
    result: list[dict] = []
    try:
        for i in range(cf.CFArrayGetCount(windows)):
            entry = cf.CFArrayGetValueAtIndex(windows, i)
            window: dict = {}
            for name, key in int_keys:
                val = cf.CFDictionaryGetValue(entry, key)
                if val:
                    num = ctypes.c_int64()
                    if cf.CFNumberGetValue(val, 4, ctypes.byref(num)):
                        window[name] = num.value
            for name, key in str_keys:
                val = cf.CFDictionaryGetValue(entry, key)
                if val:
                    buf = ctypes.create_string_buffer(1024)
                    if cf.CFStringGetCString(val, buf, len(buf), 0x08000100):
                        window[name] = buf.value.decode("utf-8")
            onscreen_val = cf.CFDictionaryGetValue(entry, onscreen_key)
            window["is_onscreen"] = (
                bool(cf.CFBooleanGetValue(onscreen_val)) if onscreen_val else False
            )
            bounds_val = cf.CFDictionaryGetValue(entry, bounds_key)
            if bounds_val:
                rect = _CGRect()
                if cg.CGRectMakeWithDictionaryRepresentation(
                    bounds_val, ctypes.byref(rect)
                ):
                    window["x"] = rect.x
                    window["y"] = rect.y
                    window["width"] = rect.width
                    window["height"] = rect.height
            result.append(window)
    finally:
        cf.CFRelease(windows)
    return result


def _window_size(window: dict) -> tuple[float, float]:
    bounds = window.get("bounds")
    src = bounds if isinstance(bounds, dict) else window
    width = src.get("width", src.get("Width", 0))
    height = src.get("height", src.get("Height", 0))
    try:
        return float(width), float(height)
    except (TypeError, ValueError):
        return 0.0, 0.0


def _is_official_wechat_window(window: dict, pids: set[int] | None) -> bool:
    if window.get("layer") != 0:
        return False
    if window.get("is_onscreen") is not True:
        return False
    if window.get("owner") not in WECHAT_NAMES:
        return False
    if pids is not None:
        pid = window.get("pid")
        if type(pid) is not int or pid not in pids:
            return False
    return True


def _is_main_window(window: dict, pids: set[int] | None) -> bool:
    if not _is_official_wechat_window(window, pids):
        return False
    if window.get("name") not in WECHAT_NAMES:
        return False
    width, height = _window_size(window)
    return width >= MIN_MAIN_WIDTH and height >= MIN_MAIN_HEIGHT


def _is_login_window(window: dict, pids: set[int] | None) -> bool:
    if not _is_official_wechat_window(window, pids):
        return False
    if window.get("name") not in WECHAT_NAMES:
        return False
    wid = window.get("window_number")
    if type(wid) is not int or wid <= 0:
        return False
    width, height = _window_size(window)
    if width < MIN_LOGIN_WIDTH or height < MIN_LOGIN_HEIGHT:
        return False
    return width < MIN_MAIN_WIDTH or height < MIN_MAIN_HEIGHT


def _is_named_wechat_dialog(window: dict, pids: set[int] | None) -> bool:
    layer = window.get("layer")
    if type(layer) is not int or layer < 0:
        return False
    if window.get("is_onscreen") is not True:
        return False
    if window.get("owner") not in WECHAT_NAMES:
        return False
    if pids is not None:
        pid = window.get("pid")
        if type(pid) is not int or pid not in pids:
            return False
    name = window.get("name")
    if not (
        isinstance(name, str)
        and name.strip()
        and name not in WECHAT_NAMES
        and name != "趋势动物Pro"
    ):
        return False
    width, height = _window_size(window)
    return layer == 0 or (width >= 100 and height >= 80)


def _is_explicit_security_dialog_title(name: str) -> bool:
    return _has_security_challenge([name]) or bool(
        re.search(r"\bsms\b", name, re.IGNORECASE)
    )


def _classify_frontmost_wechat_window(
    windows: list[dict], pids: set[int] | None
) -> tuple[str, dict | None]:
    # Pass 1: explicit security challenge dialog anywhere on screen takes priority.
    for win in windows:
        if _is_named_wechat_dialog(win, pids) and _is_explicit_security_dialog_title(
            str(win.get("name", ""))
        ):
            return "security_challenge", win
    # Pass 2: front-to-back z-order; unknown dialogs ahead block, behind are
    # bypassed so remaining windows are still scanned for an active main window.
    first_login: dict | None = None
    for win in windows:
        if _is_named_wechat_dialog(win, pids):
            if first_login is None:
                return "security_challenge", win
            continue
        if _is_main_window(win, pids):
            return "main", win
        if _is_login_window(win, pids) and first_login is None:
            first_login = win
    if first_login is not None:
        return "login", first_login
    return "none", None


def _validate_output_path(path: Path) -> Path:
    if ".." in path.parts:
        raise ValueError("path traversal '..' is forbidden in output path")
    if path.is_symlink():
        raise ValueError("symlink output path is forbidden")
    parent = path.parent
    if parent.is_symlink():
        raise ValueError("symlink parent directory is forbidden")
    if not parent.is_dir():
        raise ValueError("output parent directory does not exist")
    try:
        dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise ValueError("output parent directory is invalid or symlink") from error
    os.close(dir_fd)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if stat.S_ISLNK(info.st_mode):
        raise ValueError("symlink output path is forbidden")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("output path must be a regular file")
    return path


def _default_capture_window(window_id: int, output_path: Path) -> None:
    subprocess.run(
        ["/usr/sbin/screencapture", "-x", "-o", "-l", str(window_id), str(output_path)],
        check=True,
        capture_output=True,
        timeout=10.0,
    )


def _default_analyze_image(image_path: Path) -> tuple[list[str], list[str]]:
    proc = subprocess.run(
        ["/usr/bin/swift", "-", str(image_path)],
        input=VISION_QR_SWIFT,
        text=True,
        capture_output=True,
        check=True,
        timeout=15.0,
    )
    parsed = json.loads(proc.stdout or "{}")
    if isinstance(parsed, dict):
        qr = [p for p in parsed.get("qr", []) if isinstance(p, str)]
        text = [t for t in parsed.get("text", []) if isinstance(t, str)]
        return qr, text
    if isinstance(parsed, list):
        return [p for p in parsed if isinstance(p, str)], []
    return [], []


def _has_security_challenge(lines: list[str]) -> bool:
    folded = "\n".join(lines).casefold()
    return any(marker.casefold() in folded for marker in SECURITY_CHALLENGE_MARKERS)


def _has_routine_login_text(lines: list[str]) -> bool:
    folded = "\n".join(lines).casefold()
    return any(marker.casefold() in folded for marker in ROUTINE_LOGIN_MARKERS)


def _default_restart_wechat(
    pids: set[int],
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
    grace: float = 3.0,
) -> None:
    for pid in sorted(pids):
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    deadline = monotonic() + grace
    while pids and monotonic() < deadline:
        alive = False
        for pid in pids:
            try:
                os.kill(pid, 0)
                alive = True
            except ProcessLookupError:
                pass
        if not alive:
            break
        sleep(0.2)
    subprocess.run(
        ["/usr/bin/open", "-a", WECHAT_APP],
        check=True,
        capture_output=True,
        timeout=10.0,
    )


def is_valid_qr_payload(payload: str) -> bool:
    text = payload.strip()
    if not text:
        return False
    parsed = urlsplit(text)
    if (
        parsed.scheme != "https"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        return False
    if parsed.hostname in DESKTOP_LOGIN_HOSTS:
        return bool(DESKTOP_LOGIN_PATH_RE.fullmatch(parsed.path))
    if parsed.hostname == "weixin.qq.com":
        return bool(WEIXIN_SHORT_PATH_RE.fullmatch(parsed.path))
    return False


def _create_stage_file(parent: Path) -> Path:
    fd, name = tempfile.mkstemp(prefix=".wechat-qr-", suffix=".png", dir=parent)
    os.fchmod(fd, 0o600)
    os.close(fd)
    return Path(name)


def capture_qr(
    *,
    output_path: Path | str | None = None,
    max_restarts: int = 2,
    login_window_timeout: float = 15.0,
    poll_interval: float = 0.5,
    ps_runner: Callable[..., subprocess.CompletedProcess] | None = None,
    screen_capture_preflight: Callable[[], bool] | None = None,
    window_list_provider: Callable[[], list[dict]] | None = None,
    capture_runner: Callable[[int, Path], None] | None = None,
    qr_decoder: Callable[[Path], list[str]] | None = None,
    screen_text_reader: Callable[[Path], list[str]] | None = None,
    restart_runner: Callable[[set[int]], None] | None = None,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> CaptureResult:
    """Capture a WeChat login QR window and validate it locally with Vision."""
    if max_restarts < 0:
        raise ValueError("max_restarts must be non-negative")

    clock = monotonic or time.monotonic
    sleeper = sleep or time.sleep
    owns_output = output_path is None
    if output_path is None:
        fd, name = tempfile.mkstemp(
            prefix="wechat-login-qr-",
            suffix=".png",
            dir=Path(tempfile.gettempdir()).resolve(),
        )
        os.fchmod(fd, 0o600)
        os.close(fd)
        target_path = Path(name)
        target_path.unlink(missing_ok=True)
    else:
        target_path = _validate_output_path(Path(output_path))

    preflight = screen_capture_preflight or preflight_screen_capture
    if not preflight():
        return CaptureResult(
            status="probe_unavailable",
            reason="screen_capture_permission_unavailable",
        )

    get_windows = window_list_provider or macos_windows
    capture = capture_runner or _default_capture_window
    restarter = restart_runner or (
        lambda pids: _default_restart_wechat(pids, monotonic=clock, sleep=sleeper)
    )
    use_native_ps = ps_runner is None and sys.platform == "darwin"
    run_ps = ps_runner or subprocess.run

    def analyze_frame(image_path: Path) -> tuple[list[str], list[str]]:
        if qr_decoder is None and screen_text_reader is None:
            return _default_analyze_image(image_path)
        if qr_decoder is None:
            qr_list, _ = _default_analyze_image(image_path)
        else:
            qr_list = qr_decoder(image_path)
        if screen_text_reader is None:
            text_list: list[str] = []
        else:
            text_list = screen_text_reader(image_path)
        return qr_list, text_list

    for restarts in range(max_restarts + 1):
        try:
            roots, family = wechat_processes(run_ps, native_macos=use_native_ps)
        except Exception:
            if owns_output:
                target_path.unlink(missing_ok=True)
            return CaptureResult(
                status="probe_unavailable",
                restarts=restarts,
                reason="process_probe_failed",
            )

        if not family and ps_runner is None:
            subprocess.run(
                ["/usr/bin/open", "-a", WECHAT_APP],
                check=True,
                capture_output=True,
                timeout=10.0,
            )

        deadline = clock() + max(0.0, login_window_timeout)
        current_routine_login = False
        last_login_wid: int | None = None
        last_non_ready_status = "qr_not_ready"
        last_non_ready_reason = "login_window_not_found"
        while True:
            current_routine_login = False
            if not family:
                try:
                    roots, family = wechat_processes(
                        run_ps, native_macos=use_native_ps
                    )
                except Exception:
                    family = set()
            if family:
                try:
                    windows = get_windows()
                except Exception:
                    if owns_output:
                        target_path.unlink(missing_ok=True)
                    return CaptureResult(
                        status="probe_unavailable",
                        restarts=restarts,
                        reason="window_probe_failed",
                    )
                kind, classified_win = _classify_frontmost_wechat_window(
                    windows, family
                )
                if kind == "security_challenge":
                    if owns_output:
                        target_path.unlink(missing_ok=True)
                    return CaptureResult(
                        status="security_challenge",
                        window_id=(
                            classified_win.get("window_number")
                            if classified_win
                            else None
                        ),
                        restarts=restarts,
                        reason="verification_dialog_ahead_of_login",
                    )
                if kind == "main":
                    if owns_output:
                        target_path.unlink(missing_ok=True)
                    return CaptureResult(
                        status="already_logged_in",
                        window_id=(
                            classified_win.get("window_number")
                            if classified_win
                            else None
                        ),
                        restarts=restarts,
                    )
                if kind == "none" or classified_win is None:
                    last_login_wid = None
                    last_non_ready_status = "qr_not_ready"
                    last_non_ready_reason = "login_window_not_found"
                else:
                    wid = int(classified_win["window_number"])
                    stage_path = _create_stage_file(target_path.parent)
                    try:
                        capture(wid, stage_path)
                        if stage_path.is_symlink():
                            raise ValueError("capture target became a symlink")
                        os.chmod(stage_path, 0o600)
                        payloads, ocr_lines = analyze_frame(stage_path)
                        if _has_security_challenge(ocr_lines):
                            if owns_output:
                                target_path.unlink(missing_ok=True)
                            return CaptureResult(
                                status="security_challenge",
                                window_id=wid,
                                restarts=restarts,
                                reason="security_challenge_detected",
                            )
                        valid = [
                            p.strip() for p in payloads if is_valid_qr_payload(p)
                        ]
                        if valid:
                            os.chmod(stage_path, 0o600)
                            os.replace(stage_path, target_path)
                            qr_host = urlsplit(valid[0]).hostname
                            return CaptureResult(
                                status="qr_ready",
                                output_path=str(target_path),
                                window_id=wid,
                                qr_verified=True,
                                qr_host=qr_host,
                                restarts=restarts,
                            )
                        if _has_routine_login_text(ocr_lines):
                            current_routine_login = True
                            last_login_wid = wid
                            last_non_ready_status = "qr_not_ready"
                            last_non_ready_reason = "qr_decode_failed"
                        else:
                            current_routine_login = False
                            last_login_wid = None
                            last_non_ready_status = "unknown_login_state"
                            last_non_ready_reason = "unrecognized_login_screen"
                    finally:
                        stage_path.unlink(missing_ok=True)
            now = clock()
            if now >= deadline:
                break
            step = min(max(0.05, poll_interval), deadline - now)
            sleeper(step)

        if not (current_routine_login and last_login_wid is not None):
            if owns_output:
                target_path.unlink(missing_ok=True)
            return CaptureResult(
                status=last_non_ready_status,
                restarts=restarts,
                reason=last_non_ready_reason,
            )

        if restarts < max_restarts:
            restarter(roots or family)

    if owns_output:
        target_path.unlink(missing_ok=True)
    return CaptureResult(
        status="qr_not_ready",
        restarts=max_restarts,
        reason="qr_decode_failed",
    )


def wait_for_login(
    *,
    timeout: float = 120.0,
    poll_interval: float = 1.0,
    ps_runner: Callable[..., subprocess.CompletedProcess] | None = None,
    screen_capture_preflight: Callable[[], bool] | None = None,
    window_list_provider: Callable[[], list[dict]] | None = None,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> LoginWaitResult:
    """Poll CoreGraphics windows until an on-screen WeChat main window appears."""
    clock = monotonic or time.monotonic
    sleeper = sleep or time.sleep
    start = clock()
    deadline = start + max(0.0, timeout)

    if screen_capture_preflight is not None or window_list_provider is None:
        preflight = screen_capture_preflight or preflight_screen_capture
        if not preflight():
            return LoginWaitResult(
                status="probe_unavailable",
                elapsed=max(0.0, clock() - start),
                reason="screen_capture_permission_unavailable",
            )

    get_windows = window_list_provider or macos_windows
    use_ps = ps_runner is not None or window_list_provider is None
    use_native_ps = ps_runner is None and sys.platform == "darwin"
    run_ps = ps_runner or subprocess.run

    while True:
        pids: set[int] | None = None
        if use_ps:
            try:
                _, pids = wechat_processes(run_ps, native_macos=use_native_ps)
            except Exception:
                return LoginWaitResult(
                    status="probe_unavailable",
                    elapsed=max(0.0, clock() - start),
                    reason="process_probe_failed",
                )
        if pids is None or pids:
            try:
                windows = get_windows()
            except Exception:
                return LoginWaitResult(
                    status="probe_unavailable",
                    elapsed=max(0.0, clock() - start),
                    reason="window_probe_failed",
                )
            kind, classified_win = _classify_frontmost_wechat_window(windows, pids)
            if kind == "security_challenge":
                return LoginWaitResult(
                    status="security_challenge",
                    window_id=(
                        classified_win.get("window_number")
                        if classified_win
                        else None
                    ),
                    elapsed=max(0.0, clock() - start),
                    reason="verification_dialog_detected",
                )
            if kind == "main" and classified_win is not None:
                width, height = _window_size(classified_win)
                return LoginWaitResult(
                    status="logged_in",
                    window_id=classified_win.get("window_number"),
                    width=width,
                    height=height,
                    elapsed=max(0.0, clock() - start),
                )
        now = clock()
        if now >= deadline:
            return LoginWaitResult(
                status="timeout",
                elapsed=max(0.0, now - start),
                reason="login_timeout",
            )
        step = min(max(0.05, poll_interval), deadline - now)
        if step <= 0:
            return LoginWaitResult(
                status="timeout",
                elapsed=max(0.0, now - start),
                reason="login_timeout",
            )
        sleeper(step)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    cap = subparsers.add_parser("capture", help="Capture and verify WeChat login QR.")
    cap.add_argument("--output", type=Path, default=None)
    cap.add_argument("--max-restarts", type=int, default=2)
    cap.add_argument("--timeout", type=float, default=15.0)
    cap.add_argument("--poll-interval", type=float, default=0.5)
    wait = subparsers.add_parser(
        "wait-login", help="Poll until the WeChat main window appears."
    )
    wait.add_argument("--timeout", type=float, default=120.0)
    wait.add_argument("--poll-interval", type=float, default=1.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "capture":
        try:
            result = capture_qr(
                output_path=args.output,
                max_restarts=args.max_restarts,
                login_window_timeout=args.timeout,
                poll_interval=args.poll_interval,
            )
        except ValueError as error:
            print(json.dumps({"status": "invalid_input", "reason": str(error)}))
            return 1
        print(json.dumps(asdict(result), ensure_ascii=False))
        return 0 if result.status in {"qr_ready", "already_logged_in"} else 1
    if args.command == "wait-login":
        result = wait_for_login(
            timeout=args.timeout,
            poll_interval=args.poll_interval,
        )
        print(json.dumps(asdict(result), ensure_ascii=False))
        if result.status == "logged_in":
            return 0
        return 2 if result.status == "timeout" else 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
