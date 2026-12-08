"""Tests for the Trend V3 WeChat remote recovery skill."""

import io
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import sys
import zlib
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = SERVICE_ROOT / ".agents/skills/wechat-remote-recovery"
SKILL_MD = SKILL_DIR / "SKILL.md"
SCRIPTS_DIR = SKILL_DIR / "scripts"
OFFICIAL_WECHAT = "/Applications/WeChat.app/Contents/MacOS/WeChat"


@pytest.fixture
def skill_scripts(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.syspath_prepend(str(SCRIPTS_DIR))
    return SCRIPTS_DIR


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    match = re.match(r"\A---\n(.*?)\n---\n(.*)$", text, flags=re.S)
    assert match, "SKILL.md must begin with YAML frontmatter delimited by ---"
    data: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        key, sep, value = line.partition(":")
        assert sep == ":", f"Invalid frontmatter line: {line!r}"
        data[key.strip()] = value.strip().strip("'\"")
    return data, match.group(2)


def test_skill_document_contract() -> None:
    assert SKILL_MD.is_file(), "SKILL.md must exist"
    content = SKILL_MD.read_text(encoding="utf-8")
    frontmatter, body = _parse_frontmatter(content)

    assert frontmatter.get("name") == "wechat-remote-recovery"
    assert len(frontmatter.get("description", "")) >= 20

    # Relative markdown links to all three bundled scripts.
    for rel_path in (
        "./scripts/capture_wechat_qr.py",
        "./scripts/deliver_qr.py",
        "./scripts/open_trend_pro.swift",
    ):
        assert f"({rel_path})" in body, f"Missing relative link to {rel_path}"

    # Layered recovery paths (L1 / L2 / L3) and key live findings/handoffs.
    for marker in (
        "L1",
        "L2",
        "L3",
        "/Applications/WeChat.app",
        "进入微信",
        "为了你的账号安全，请重新登录",
        "max_restarts",
        "趋势动物Pro",
        "daily_wechat_probe.py",
        "trend-animals-visual",
        "hourly_visual.py recover",
    ):
        assert marker in body, f"Missing required workflow marker: {marker}"

    # Platform constraint: mobile blocks album / long-press login QR scan.
    assert "无法识别" in body
    assert "second screen" in body.lower() or "另一块屏幕" in body
    assert "Screen Sharing" in body or "屏幕共享" in body

    # macOS TCC prerequisites.
    assert "Screen Recording" in body
    assert "Accessibility" in body

    # External 0600 config rules.
    assert "0600" in body
    assert "wechat-alert.json" in body
    assert "wechat-recovery.json" in body
    assert "symlink" in body.lower()

    # Hard-stop rules (distinct from routine re-login) and forbidden channels/reads.
    lower = body.lower()
    for hard_stop in ("captcha", "slider", "sms", "friend", "freeze", "ban"):
        assert hard_stop in lower, f"Missing hard-stop rule for {hard_stop}"
    assert "MMKV" in body
    assert "Library/Containers" in body
    assert "chat_id" in body

    # Zero orphaned temp-file shell patterns in SKILL.md.
    assert "mktemp -t" not in body
    assert "capture_wechat_qr.py capture --max-restarts 2" in body

    # Recapture before iCloud fallback + required expected_owner + 1:1 temporary note.
    assert "missing_upload_scope" in body
    assert "expected_owner" in body
    assert "1:1" in body
    assert "im:resource:upload" in body
    assert (
        "recapture" in lower
        or "capture_wechat_qr.py capture` again" in body
        or "run `capture_wechat_qr.py capture` again" in lower
    )
    assert (
        "requires `expected_owner`" in lower
        or "requires expected_owner" in lower
    )

    # Zero hardcoded secrets, personal identifiers, or personal user paths in skill dir.
    forbidden_patterns = (
        r"/Users/[A-Za-z0-9._-]+",
        r"Library/Mobile Documents",
        r"\bcli_[A-Za-z0-9]{10,}",
        r"\bou_[0-9a-fA-F]{12,}",
        r"\boc_[0-9a-fA-F]{12,}",
        r"open\.feishu\.cn/open-apis/bot/v2/hook/[A-Za-z0-9-]{8,}",
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
    )
    for path in sorted(SKILL_DIR.rglob("*")):
        if (
            path.is_file()
            and "__pycache__" not in path.parts
            and path.suffix != ".pyc"
        ):
            text = path.read_text(encoding="utf-8")
            for pattern in forbidden_patterns:
                assert not re.search(pattern, text, flags=re.I), (
                    f"Forbidden sensitive/personal pattern {pattern!r} in {path}"
                )


def _fake_ps(rows: str):
    def run(argv, **_kwargs):
        assert argv == ["/bin/ps", "-eo", "pid=,ppid=,comm=,args="]
        return subprocess.CompletedProcess(argv, 0, stdout=rows.encode())

    return run


def test_capture_wechat_qr_restart_and_decode_gate(
    tmp_path: Path, skill_scripts,
) -> None:
    import capture_wechat_qr

    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")

    # (a) Already logged-in main window returns already_logged_in with zero restarts.
    restarts: list[set[int]] = []
    captures: list[int] = []
    out_a = tmp_path / "already.png"
    res_a = capture_wechat_qr.capture_qr(
        output_path=out_a,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 41,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 42,
                "is_onscreen": True,
                "width": 920,
                "height": 680,
            },
        ],
        capture_runner=lambda wid, _p: captures.append(wid),
        qr_decoder=lambda _p: pytest.fail("should not decode when logged in"),
        restart_runner=lambda pids: restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_a.status == "already_logged_in"
    assert res_a.restarts == 0
    assert restarts == []
    assert captures == []
    assert not out_a.exists()

    # (b) Attempt 1 blurred routine re-login triggers 1 restart; attempt 2 succeeds.
    restarts.clear()
    captures.clear()
    decode_calls = [0]
    out_b = tmp_path / "qr.png"

    def capture_png(wid: int, path: Path) -> None:
        captures.append(wid)
        path.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")
        path.chmod(0o644)  # Ensure capture_qr hardens output to 0600.

    def decode_on_second(_path: Path) -> list[str]:
        decode_calls[0] += 1
        if decode_calls[0] <= 2:
            return []
        return ["https://login.weixin.qq.com/l/AbCdEf123456"]

    res_b = capture_wechat_qr.capture_qr(
        output_path=out_b,
        max_restarts=2,
        login_window_timeout=1.0,
        poll_interval=1.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 55,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
        ],
        capture_runner=capture_png,
        qr_decoder=decode_on_second,
        screen_text_reader=lambda _p: ["为了你的账号安全，请重新登录。"],
        restart_runner=lambda pids: restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_b.status == "qr_ready"
    assert res_b.restarts == 1
    assert res_b.qr_verified is True
    assert res_b.qr_host == "login.weixin.qq.com"
    assert not hasattr(res_b, "qr_payload")
    assert "AbCdEf123456" not in json.dumps(asdict(res_b))
    assert len(restarts) == 1 and restarts[0] == {101}
    assert captures == [55, 55, 55]
    assert out_b.is_file()
    assert stat.S_IMODE(out_b.stat().st_mode) == 0o600

    # (c) Exceeding max_restarts=2 fails closed (qr_not_ready) and removes temp PNG.
    restarts.clear()
    out_c_dir = tmp_path / "fail_dir"
    out_c_dir.mkdir()
    out_c = out_c_dir / "never-ready.png"
    res_c = capture_wechat_qr.capture_qr(
        output_path=out_c,
        max_restarts=2,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 77,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
        ],
        capture_runner=capture_png,
        qr_decoder=lambda _p: [],
        screen_text_reader=lambda _p: ["为了你的账号安全，请重新登录。"],
        restart_runner=lambda pids: restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_c.status == "qr_not_ready"
    assert res_c.restarts == 2
    assert len(restarts) == 2
    assert not out_c.exists()
    assert list(out_c_dir.iterdir()) == []

    # (d) Symlink output paths are rejected without writing target.
    real_target = tmp_path / "real-target.png"
    real_target.write_bytes(b"untouched")
    sym_out = tmp_path / "sym-qr.png"
    sym_out.symlink_to(real_target)
    with pytest.raises(ValueError, match="symlink"):
        capture_wechat_qr.capture_qr(
            output_path=sym_out,
            ps_runner=ps,
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda: pytest.fail("must fail before window probe"),
            capture_runner=lambda *_a: pytest.fail("must not capture"),
            qr_decoder=lambda _p: pytest.fail("must not decode"),
            restart_runner=lambda _p: pytest.fail("must not restart"),
        )
    assert real_target.read_bytes() == b"untouched"

    # (e) Negative & positive restart safety gates.
    # (e.1) 280x380 window titled "SMS" is not treated as login window -> zero restarts.
    restarts.clear()
    res_sms = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "sms.png",
        max_restarts=2,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "SMS",
                "window_number": 81,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
        ],
        capture_runner=capture_png,
        qr_decoder=lambda _p: [],
        screen_text_reader=lambda _p: ["为了你的账号安全，请重新登录。"],
        restart_runner=lambda pids: restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_sms.status == "security_challenge"
    assert res_sms.reason == "verification_dialog_ahead_of_login"
    assert res_sms.restarts == 0
    assert restarts == []

    # (e.2) Challenge OCR text triggers immediate security_challenge with zero restarts.
    res_sec = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "sec.png",
        max_restarts=2,
        login_window_timeout=5.0,
        poll_interval=1.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 82,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
        ],
        capture_runner=capture_png,
        qr_decoder=lambda _p: ["https://login.weixin.qq.com/l/ShouldNotPass"],
        screen_text_reader=lambda _p: ["安全验证 请拖动滑块"],
        restart_runner=lambda _pids: pytest.fail("must not restart on challenge"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_sec.status == "security_challenge"
    assert res_sec.restarts == 0
    assert not (tmp_path / "sec.png").exists()

    # (e.3) Unrecognized or empty OCR text stops with zero restarts.
    for unknown_text in ([], ["Unknown Dialog Text"]):
        res_unk = capture_wechat_qr.capture_qr(
            output_path=tmp_path / "unk.png",
            max_restarts=2,
            login_window_timeout=0.0,
            ps_runner=ps,
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda: [
                {
                    "layer": 0,
                    "owner": "WeChat",
                    "pid": 101,
                    "name": "微信",
                    "window_number": 83,
                    "is_onscreen": True,
                    "width": 280,
                    "height": 380,
                },
            ],
            capture_runner=capture_png,
            qr_decoder=lambda _p: [],
            screen_text_reader=lambda _p, txt=unknown_text: txt,
            restart_runner=lambda _pids: pytest.fail("must not restart on unknown"),
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
        assert res_unk.status == "unknown_login_state"
        assert res_unk.restarts == 0

    # (e.4) Blurred "仅传输文件" spinner allows bounded restart and succeeds.
    restarts.clear()
    spinner_calls = [0]

    def decode_spinner(_path: Path) -> list[str]:
        spinner_calls[0] += 1
        return (
            []
            if spinner_calls[0] == 1
            else ["https://login.weixin.qq.com/l/SpinnerRecovered9"]
        )

    out_spin = tmp_path / "spinner.png"
    res_spin = capture_wechat_qr.capture_qr(
        output_path=out_spin,
        max_restarts=2,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 84,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
        ],
        capture_runner=capture_png,
        qr_decoder=decode_spinner,
        screen_text_reader=lambda _p: ["仅传输文件"],
        restart_runner=lambda pids: restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_spin.status == "qr_ready"
    assert res_spin.restarts == 1
    assert len(restarts) == 1
    assert out_spin.is_file()

    # (e.5) Current-state-only restart gate & verification dialog ahead of login:
    # - Poll 1 sees routine login text, then login window disappears -> 0 restarts.
    restarts.clear()
    disappear_polls = [0]

    def disappearing_windows() -> list[dict]:
        disappear_polls[0] += 1
        if disappear_polls[0] == 1:
            return [
                {
                    "layer": 0,
                    "owner": "WeChat",
                    "pid": 101,
                    "name": "微信",
                    "window_number": 85,
                    "is_onscreen": True,
                    "width": 280,
                    "height": 380,
                }
            ]
        return []

    res_disappear = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "disappear.png",
        max_restarts=2,
        login_window_timeout=1.0,
        poll_interval=1.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=disappearing_windows,
        capture_runner=capture_png,
        qr_decoder=lambda _p: [],
        screen_text_reader=lambda _p: ["为了你的账号安全，请重新登录。"],
        restart_runner=lambda _pids: pytest.fail("must not restart when disappeared"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_disappear.status == "qr_not_ready"
    assert res_disappear.restarts == 0

    # - Poll 1 sees routine login text, final poll OCR returns empty -> 0 restarts.
    ocr_polls = [0]

    def flaky_ocr(_p: Path) -> list[str]:
        ocr_polls[0] += 1
        return ["为了你的账号安全，请重新登录。"] if ocr_polls[0] == 1 else []

    res_faded = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "faded.png",
        max_restarts=2,
        login_window_timeout=1.0,
        poll_interval=1.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 86,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            }
        ],
        capture_runner=capture_png,
        qr_decoder=lambda _p: [],
        screen_text_reader=flaky_ocr,
        restart_runner=lambda _pids: pytest.fail(
            "must not restart when final OCR empty"
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_faded.status == "unknown_login_state"
    assert res_faded.restarts == 0

    # - Official WeChat window titled "SMS" ahead of "微信" login -> security_challenge.
    res_sms_ahead = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "sms-ahead.png",
        max_restarts=2,
        login_window_timeout=1.0,
        poll_interval=1.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "SMS",
                "window_number": 87,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 88,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
        ],
        capture_runner=lambda *_a: pytest.fail("must stop before capture"),
        qr_decoder=lambda _p: pytest.fail("must stop before decode"),
        screen_text_reader=lambda _p: pytest.fail("must stop before OCR"),
        restart_runner=lambda _pids: pytest.fail(
            "must not restart on verification dialog"
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_sms_ahead.status == "security_challenge"
    assert res_sms_ahead.reason == "verification_dialog_ahead_of_login"
    assert res_sms_ahead.restarts == 0

    # (e.6) Z-order & explicit security dialog precedence over main/login windows:
    sms_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "SMS",
        "window_number": 93,
        "is_onscreen": True,
        "width": 280,
        "height": 380,
    }
    login_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "微信",
        "window_number": 94,
        "is_onscreen": True,
        "width": 280,
        "height": 380,
    }
    main_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "微信",
        "window_number": 95,
        "is_onscreen": True,
        "width": 900,
        "height": 680,
    }
    settings_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "Settings",
        "window_number": 96,
        "is_onscreen": True,
        "width": 500,
        "height": 420,
    }

    for order in ([sms_win, login_win, main_win], [main_win, sms_win]):
        res_z_sec = capture_wechat_qr.capture_qr(
            output_path=tmp_path / "z-sec.png",
            max_restarts=2,
            login_window_timeout=0.0,
            ps_runner=ps,
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda w=order: w,
            capture_runner=lambda *_a: pytest.fail("must stop on security dialog"),
            qr_decoder=lambda _p: pytest.fail("must stop on security dialog"),
            screen_text_reader=lambda _p: pytest.fail("must stop on security dialog"),
            restart_runner=lambda _pids: pytest.fail("must not restart"),
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
        assert res_z_sec.status == "security_challenge"
        assert res_z_sec.restarts == 0

    out_behind = tmp_path / "qr-settings-behind.png"
    res_behind = capture_wechat_qr.capture_qr(
        output_path=out_behind,
        max_restarts=2,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [login_win, settings_win],
        capture_runner=capture_png,
        qr_decoder=lambda _p: ["https://login.weixin.qq.com/l/ValidSettingsBehind"],
        screen_text_reader=lambda _p: ["扫码登录"],
        restart_runner=lambda _pids: pytest.fail("must not restart"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_behind.status == "qr_ready"
    assert res_behind.restarts == 0
    assert out_behind.is_file()

    # Non-security dialog behind residual login window must not hide main_win.
    res_login_settings_main = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "z-login-settings-main.png",
        max_restarts=2,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [login_win, settings_win, main_win],
        capture_runner=lambda *_a: pytest.fail("must not capture login"),
        qr_decoder=lambda _p: pytest.fail("must not decode"),
        screen_text_reader=lambda _p: pytest.fail("must not OCR"),
        restart_runner=lambda _pids: pytest.fail("must not restart logged-in session"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_login_settings_main.status == "already_logged_in"
    assert res_login_settings_main.window_id == main_win["window_number"]
    assert res_login_settings_main.restarts == 0

    # Dialog ahead of login window (with no main window) still fails closed.
    res_settings_ahead = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "z-settings-ahead.png",
        max_restarts=2,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [settings_win, login_win],
        capture_runner=lambda *_a: pytest.fail("must stop on dialog ahead"),
        qr_decoder=lambda _p: pytest.fail("must stop on dialog ahead"),
        screen_text_reader=lambda _p: pytest.fail("must stop on dialog ahead"),
        restart_runner=lambda _pids: pytest.fail("must not restart"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_settings_ahead.status == "security_challenge"
    assert res_settings_ahead.restarts == 0

    # Fix 2: CoreGraphics window probe includes kCGWindowListOptionOnScreenOnly.
    assert capture_wechat_qr.CG_WINDOW_LIST_OPTIONS == ((1 << 0) | (1 << 4))
    capture_src = Path(capture_wechat_qr.__file__).read_text(encoding="utf-8")
    assert "CGWindowListCopyWindowInfo(CG_WINDOW_LIST_OPTIONS, 0)" in capture_src


def test_capture_qr_polls_confirmed_window_until_deadline(
    tmp_path: Path, skill_scripts,
) -> None:
    import capture_wechat_qr

    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")

    def capture_png(_wid: int, path: Path) -> None:
        path.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")

    def delayed_qr(_path: Path) -> list[str]:
        if clock[0] >= 4.0:
            return ["https://login.weixin.qq.com/l/DelayedQrToken99"]
        return []

    out = tmp_path / "delayed.png"
    res = capture_wechat_qr.capture_qr(
        output_path=out,
        max_restarts=2,
        login_window_timeout=15.0,
        poll_interval=1.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 91,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
        ],
        capture_runner=capture_png,
        qr_decoder=delayed_qr,
        screen_text_reader=lambda _p: ["请重新登录"],
        restart_runner=lambda _pids: pytest.fail("must poll within deadline first"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res.status == "qr_ready"
    assert res.restarts == 0
    assert res.qr_host == "login.weixin.qq.com"
    assert clock[0] == 4.0


def test_capture_qr_validates_desktop_login_url_forms(
    tmp_path: Path, skill_scripts,
) -> None:
    import capture_wechat_qr

    for bad_url in (
        "https://weixin.qq.com/about",
        "http://login.weixin.qq.com/l/AbCdEf123456",
        "https://login.weixin.qq.com/",
        "https://user:pass@login.weixin.qq.com/l/AbCdEf123456",
        "https://login.weixin.qq.com/l/AbCdEf123456#frag",
        "https://login.weixin.qq.com/l/short",
    ):
        assert capture_wechat_qr.is_valid_qr_payload(bad_url) is False

    for good_url in (
        "https://login.weixin.qq.com/l/AbCdEf123456",
        "https://login.wechat.com/q/XYZ_123456",
        "https://weixin.qq.com/x/AbCdEf-123_=",
    ):
        assert capture_wechat_qr.is_valid_qr_payload(good_url) is True

    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    out = tmp_path / "bad-url.png"
    res = capture_wechat_qr.capture_qr(
        output_path=out,
        max_restarts=0,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 92,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
        ],
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=lambda _p: ["https://weixin.qq.com/about"],
        screen_text_reader=lambda _p: ["扫码登录"],
    )
    assert res.status != "qr_ready"
    assert not out.exists()


def test_capture_wait_for_login_transition(skill_scripts) -> None:
    import capture_wechat_qr

    clock = [100.0]
    sleeps: list[float] = []

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    polls = [0]

    def window_transition() -> list[dict]:
        polls[0] += 1
        base = [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 10,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            },
            {
                "layer": 1,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 11,
                "is_onscreen": True,
                "width": 900,
                "height": 700,
            },
            {
                "layer": 0,
                "owner": "Chrome",
                "pid": 202,
                "name": "微信",
                "window_number": 12,
                "is_onscreen": True,
                "width": 900,
                "height": 700,
            },
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 13,
                "is_onscreen": False,
                "width": 900,
                "height": 700,
            },
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 14,
                "width": 900,
                "height": 700,
            },
        ]
        if polls[0] >= 3:
            base.append(
                {
                    "layer": 0,
                    "owner": "WeChat",
                    "pid": 101,
                    "name": "微信",
                    "window_number": 99,
                    "is_onscreen": True,
                    "width": 700,
                    "height": 500,
                }
            )
        return base

    res_ok = capture_wechat_qr.wait_for_login(
        timeout=10.0,
        poll_interval=2.0,
        window_list_provider=window_transition,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_ok.status == "logged_in"
    assert res_ok.window_id == 99
    assert res_ok.elapsed == 4.0
    assert sleeps == [2.0, 2.0]

    # Timeout case with zero real sleep when main window never appears.
    clock[0] = 0.0
    sleeps.clear()
    res_timeout = capture_wechat_qr.wait_for_login(
        timeout=5.0,
        poll_interval=2.0,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 10,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            }
        ],
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_timeout.status == "timeout"
    assert res_timeout.elapsed == 5.0
    assert sleeps == [2.0, 2.0, 1.0]

    # Wait-for-login treats explicit security dialogs (ahead or behind main) as
    # security_challenge, while ignoring benign Settings behind main.
    sms_dialog = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "SMS",
        "window_number": 101,
        "is_onscreen": True,
        "width": 280,
        "height": 380,
    }
    main_window = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "微信",
        "window_number": 102,
        "is_onscreen": True,
        "width": 900,
        "height": 680,
    }
    settings_dialog = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "Settings",
        "window_number": 103,
        "is_onscreen": True,
        "width": 500,
        "height": 420,
    }
    for order in ([sms_dialog, main_window], [main_window, sms_dialog]):
        res_wait_sec = capture_wechat_qr.wait_for_login(
            timeout=5.0,
            poll_interval=1.0,
            window_list_provider=lambda w=order: w,
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
        assert res_wait_sec.status == "security_challenge"

    res_wait_settings = capture_wechat_qr.wait_for_login(
        timeout=5.0,
        poll_interval=1.0,
        window_list_provider=lambda: [main_window, settings_dialog],
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_wait_settings.status == "logged_in"
    assert res_wait_settings.window_id == 102

    login_dialog = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "微信",
        "window_number": 100,
        "is_onscreen": True,
        "width": 280,
        "height": 380,
    }
    res_wait_login_settings_main = capture_wechat_qr.wait_for_login(
        timeout=5.0,
        poll_interval=1.0,
        window_list_provider=lambda: [login_dialog, settings_dialog, main_window],
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_wait_login_settings_main.status == "logged_in"
    assert res_wait_login_settings_main.window_id == 102


def _write_private_json(path: Path, data: dict, mode: int = 0o600) -> Path:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    path.chmod(mode)
    return path


def _minimal_png_bytes(width: int = 1) -> bytes:
    def chunk(tag: bytes, payload: bytes) -> bytes:
        body = tag + payload
        return (
            struct.pack(">I", len(payload))
            + body
            + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" + (b"\xff\xff\xff" * width))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


def test_deliver_qr_feishu_app_and_security_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    skill_scripts,
) -> None:
    import deliver_qr

    root = tmp_path.resolve()
    app_id = "cli_fixture_sensitive_id"
    app_secret = "sec_fixture_secret_value"
    receive_id = "ou_fixture_sensitive_recipient"
    token = "t-fixture-secret-token-xyz"
    custom_base = "https://feishu-custom.example.invalid/open-apis"

    def fail_transport(*_args, **_kwargs):
        pytest.fail("HTTP transport must not be called for invalid configs")

    # (a) Reject 0644 / symlinked config & env_file, insecure api_base, and chat_id.
    png_bytes = _minimal_png_bytes()
    qr_a = root / "qr-a.png"
    qr_a.write_bytes(png_bytes)

    cfg_0644 = _write_private_json(
        root / "cfg-0644.json",
        {
            "type": "feishu_app",
            "app_id": app_id,
            "app_secret": app_secret,
            "receive_id_type": "open_id",
            "receive_id": receive_id,
        },
        mode=0o644,
    )
    with pytest.raises(ValueError):
        deliver_qr.deliver_feishu(
            qr_a, config_path=cfg_0644, http_transport=fail_transport
        )

    qr_a.write_bytes(png_bytes)
    cfg_real = _write_private_json(
        root / "cfg-real.json",
        {
            "type": "feishu_app",
            "app_id": app_id,
            "app_secret": app_secret,
            "receive_id_type": "open_id",
            "receive_id": receive_id,
        },
        mode=0o600,
    )
    cfg_sym = root / "cfg-sym.json"
    cfg_sym.symlink_to(cfg_real)
    with pytest.raises(ValueError):
        deliver_qr.deliver_feishu(
            qr_a, config_path=cfg_sym, http_transport=fail_transport
        )

    # env_file with 0644 or symlink must also be rejected.
    env_0644 = root / "bad.env"
    env_0644.write_text(
        f"OPEN_TRADER_FEISHU_APP_ID={app_id}\n"
        f"OPEN_TRADER_FEISHU_APP_SECRET={app_secret}\n"
        "OPEN_TRADER_FEISHU_RECEIVE_ID_TYPE=open_id\n"
        f"OPEN_TRADER_FEISHU_RECEIVE_ID={receive_id}\n",
        encoding="utf-8",
    )
    env_0644.chmod(0o644)
    cfg_env_bad = _write_private_json(
        root / "cfg-env-bad.json",
        {"type": "feishu_app", "env_file": str(env_0644)},
    )
    qr_a.write_bytes(png_bytes)
    with pytest.raises(ValueError):
        deliver_qr.deliver_feishu(
            qr_a, config_path=cfg_env_bad, http_transport=fail_transport
        )

    env_good = root / "good.env"
    env_good.write_text(env_0644.read_text(encoding="utf-8"), encoding="utf-8")
    env_good.chmod(0o600)
    env_sym = root / "sym.env"
    env_sym.symlink_to(env_good)
    cfg_env_sym = _write_private_json(
        root / "cfg-env-sym.json",
        {"type": "feishu_app", "env_file": str(env_sym)},
    )
    qr_a.write_bytes(png_bytes)
    with pytest.raises(ValueError):
        deliver_qr.deliver_feishu(
            qr_a, config_path=cfg_env_sym, http_transport=fail_transport
        )

    # Reject non-HTTPS and credential-bearing api_base.
    for bad_base in (
        "http://open.feishu.cn/open-apis",
        "https://user:pass@open.feishu.cn/open-apis",
    ):
        cfg_bad_base = _write_private_json(
            root / "cfg-bad-base.json",
            {
                "type": "feishu_app",
                "app_id": app_id,
                "app_secret": app_secret,
                "receive_id_type": "open_id",
                "receive_id": receive_id,
                "api_base": bad_base,
            },
        )
        qr_a.write_bytes(png_bytes)
        with pytest.raises(ValueError):
            deliver_qr.deliver_feishu(
                qr_a, config_path=cfg_bad_base, http_transport=fail_transport
            )

    # Hard-block chat_id for sensitive login QR delivery.
    cfg_chat = _write_private_json(
        root / "cfg-chat.json",
        {
            "type": "feishu_app",
            "app_id": app_id,
            "app_secret": app_secret,
            "receive_id_type": "chat_id",
            "receive_id": "oc_group_forbidden",
        },
    )
    qr_a.write_bytes(png_bytes)
    with pytest.raises(ValueError, match="chat_id"):
        deliver_qr.deliver_feishu(
            qr_a, config_path=cfg_chat, http_transport=fail_transport
        )

    # (b) Upload multipart/form-data PNG + send msg_type=image + optional caption;
    #     verify env_file + api_base override + delete_after=True in finally.
    env_full = root / "full.env"
    env_full.write_text(
        f'OPEN_TRADER_FEISHU_APP_ID="{app_id}"\n'
        f"OPEN_TRADER_FEISHU_APP_SECRET='{app_secret}'\n"
        "OPEN_TRADER_FEISHU_RECEIVE_ID_TYPE=user_id\n"
        f"OPEN_TRADER_FEISHU_RECEIVE_ID={receive_id}\n"
        f"OPEN_TRADER_FEISHU_API_BASE={custom_base}/\n",
        encoding="utf-8",
    )
    env_full.chmod(0o600)
    cfg_valid = _write_private_json(
        root / "cfg-valid.json",
        {"type": "feishu_app", "env_file": str(env_full)},
    )
    png_bytes = _minimal_png_bytes()
    qr_b = root / "qr-b.png"
    qr_b.write_bytes(png_bytes)

    requests: list[tuple[str, bytes, dict[str, str], float]] = []

    def ok_transport(url: str, body: bytes, headers: dict[str, str], timeout: float):
        requests.append((url, body, headers, timeout))
        assert timeout >= 15.0
        if url.endswith("/auth/v3/tenant_access_token/internal"):
            return json.dumps({"code": 0, "tenant_access_token": token}).encode()
        if url.endswith("/im/v1/images"):
            return json.dumps(
                {"code": 0, "data": {"image_key": "img_v3_qr_123"}}
            ).encode()
        if "/im/v1/messages" in url:
            return json.dumps(
                {"code": 0, "data": {"message_id": "om_msg_456"}}
            ).encode()
        raise AssertionError(f"Unexpected URL: {url}")

    res_ok = deliver_qr.deliver_feishu(
        qr_b,
        config_path=cfg_valid,
        caption="Please scan with phone camera on a second screen.",
        http_transport=ok_transport,
    )
    assert res_ok.status == "sent"
    assert res_ok.image_key == "img_v3_qr_123"
    assert not qr_b.exists()
    assert len(requests) == 4
    assert requests[0][0] == f"{custom_base}/auth/v3/tenant_access_token/internal"
    assert requests[1][0] == f"{custom_base}/im/v1/images"
    assert requests[1][2]["Authorization"] == f"Bearer {token}"
    assert requests[1][2]["Content-Type"].startswith("multipart/form-data; boundary=")
    assert b'name="image_type"' in requests[1][1] and b"message" in requests[1][1]
    assert b'name="image"' in requests[1][1] and png_bytes in requests[1][1]
    assert requests[2][0] == f"{custom_base}/im/v1/messages?receive_id_type=user_id"
    cap_payload = json.loads(requests[2][1].decode("utf-8"))
    assert cap_payload["msg_type"] == "text"
    assert "second screen" in json.loads(cap_payload["content"])["text"]
    assert cap_payload["receive_id"] == receive_id
    assert requests[3][0] == f"{custom_base}/im/v1/messages?receive_id_type=user_id"
    msg_payload = json.loads(requests[3][1].decode("utf-8"))
    assert msg_payload["msg_type"] == "image"
    assert json.loads(msg_payload["content"]) == {"image_key": "img_v3_qr_123"}
    assert msg_payload["receive_id"] == receive_id

    # Local QR file is also deleted in finally when delivery fails.
    qr_fail = root / "qr-fail.png"
    qr_fail.write_bytes(png_bytes)

    def failing_transport(url: str, _body: bytes, _headers: dict[str, str], _to: float):
        if url.endswith("/auth/v3/tenant_access_token/internal"):
            return json.dumps({"code": 0, "tenant_access_token": token}).encode()
        raise TimeoutError(f"timeout reaching {custom_base} with {token}")

    res_fail = deliver_qr.deliver_feishu(
        qr_fail, config_path=cfg_valid, http_transport=failing_transport
    )
    assert res_fail.status == "failed"
    assert not qr_fail.exists()
    serialized_fail = json.dumps(res_fail.__dict__)
    for secret in (app_id, app_secret, receive_id, token, custom_base):
        assert secret not in serialized_fail

    # (c) Feishu 99991672 maps to missing_upload_scope with zero secret leakage
    #     and sends zero caption/message requests when upload fails.
    qr_scope = root / "qr-scope.png"
    qr_scope.write_bytes(png_bytes)
    scope_urls: list[str] = []

    def scope_400_transport(
        url: str, _body: bytes, _headers: dict[str, str], _to: float
    ):
        scope_urls.append(url)
        if url.endswith("/auth/v3/tenant_access_token/internal"):
            return json.dumps({"code": 0, "tenant_access_token": token}).encode()
        err_body = json.dumps(
            {
                "code": 99991672,
                "msg": (
                    f"Access denied for {app_id} {app_secret} {receive_id} "
                    f"{token} {custom_base}; need im:resource:upload"
                ),
            }
        ).encode()
        raise HTTPError(url, 400, "Bad Request", {}, io.BytesIO(err_body))

    res_scope = deliver_qr.deliver_feishu(
        qr_scope,
        config_path=cfg_valid,
        caption="Should not be sent on upload failure.",
        http_transport=scope_400_transport,
    )
    assert res_scope.status == "missing_upload_scope"
    assert len(scope_urls) == 2
    assert not any("/im/v1/messages" in u for u in scope_urls)
    assert not qr_scope.exists()
    serialized_scope = json.dumps(res_scope.__dict__)
    assert "im:resource:upload" in serialized_scope
    for secret in (app_id, app_secret, receive_id, token, custom_base):
        assert secret not in serialized_scope

    # (d) Non-PNG input fails before transport & is NEVER deleted;
    #     cleanup failure after sent keeps status="sent" with local_cleanup_ok=False.
    not_png = root / "CHANGELOG.md"
    not_png.write_text("# Changelog\n", encoding="utf-8")
    with pytest.raises(ValueError, match="PNG"):
        deliver_qr.deliver_feishu(
            not_png, config_path=cfg_valid, http_transport=fail_transport
        )
    assert not_png.read_text(encoding="utf-8") == "# Changelog\n"

    locked_dir = root / "locked-qr-dir"
    locked_dir.mkdir(mode=0o700)
    qr_locked = locked_dir / "qr-locked.png"
    qr_locked.write_bytes(png_bytes)
    qr_locked.chmod(0o600)
    real_unlink = Path.unlink

    def deny_unlink(self: Path, *args, **kwargs):
        if self == qr_locked or (
            self.parent == qr_locked.parent and self.name.startswith(".qr-cleanup-")
        ):
            raise PermissionError("simulated unlink denial")
        return real_unlink(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", deny_unlink)
        res_cleanup_err = deliver_qr.deliver_feishu(
            qr_locked,
            config_path=cfg_valid,
            http_transport=ok_transport,
        )
    assert res_cleanup_err.status == "sent"
    assert res_cleanup_err.local_cleanup_ok is False
    assert res_cleanup_err.cleanup_error is not None
    assert "preserved at" in res_cleanup_err.cleanup_error
    assert qr_locked.exists()

    # (e) Replacing qr_path during transport preserves replacement (different inode).
    qr_race = root / "qr-race.png"
    qr_race.write_bytes(png_bytes)
    replacement_bytes = _minimal_png_bytes() + b""

    def replacing_transport(
        url: str, body: bytes, headers: dict[str, str], timeout: float
    ):
        if "/im/v1/images" in url:
            swapped_tmp = root / "qr-race-swap.png"
            swapped_tmp.write_bytes(replacement_bytes)
            swapped_tmp.replace(qr_race)
        return ok_transport(url, body, headers, timeout)

    res_race = deliver_qr.deliver_feishu(
        qr_race,
        config_path=cfg_valid,
        http_transport=replacing_transport,
    )
    assert res_race.status == "sent"
    assert res_race.local_cleanup_ok is False
    assert "replaced" in (res_race.cleanup_error or "").lower()
    assert qr_race.is_file() and qr_race.read_bytes() == replacement_bytes

    # (f) CLI main surfaces local_cleanup_ok=False when unlink fails on invalid_input.
    qr_cli_fail = root / "qr-cli-fail.png"
    qr_cli_fail.write_bytes(png_bytes)

    def deny_cli_unlink(self: Path, *args, **kwargs):
        if self == qr_cli_fail or (
            self.parent == qr_cli_fail.parent and self.name.startswith(".qr-cleanup-")
        ):
            raise PermissionError("simulated cli unlink denial")
        return real_unlink(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", deny_cli_unlink)
        exit_code = deliver_qr.main(
            ["feishu", "--qr", str(qr_cli_fail), "--config", str(cfg_0644)]
        )
    assert exit_code == 1
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["status"] == "invalid_input"
    assert cli_out["local_cleanup_ok"] is False
    assert cli_out["cleanup_error"]

    # (g) KeyboardInterrupt (BaseException) inside Feishu transport still cleans up.
    qr_kb = root / "qr-kb-feishu.png"
    qr_kb.write_bytes(png_bytes)

    def kb_transport(url: str, *_args):
        if url.endswith("/auth/v3/tenant_access_token/internal"):
            raise KeyboardInterrupt("simulated ctrl-c during feishu")
        pytest.fail("must not reach upload")

    with pytest.raises(KeyboardInterrupt):
        deliver_qr.deliver_feishu(
            qr_kb, config_path=cfg_valid, http_transport=kb_transport
        )
    assert not qr_kb.exists()

    # (h) Atomic rename-claim TOCTOU race inside os.rename preserves fresh QR.
    race_dir = root / "rename-race-dir"
    race_dir.mkdir(mode=0o700)
    qr_orig = race_dir / "qr-target.png"
    qr_orig.write_bytes(png_bytes)
    orig_st = os.lstat(qr_orig)
    orig_id = (orig_st.st_dev, orig_st.st_ino)

    qr_fresh = race_dir / "qr-fresh.png"
    fresh_bytes = _minimal_png_bytes() + b""
    qr_fresh.write_bytes(fresh_bytes)

    real_rename = os.rename
    raced = [False]

    def racing_rename(src, dst, *args, **kwargs):
        src_p, dst_p = Path(src), Path(dst)
        if (
            not raced[0]
            and src_p == qr_orig
            and dst_p.parent == race_dir
            and dst_p.name.startswith(".qr-cleanup-")
        ):
            raced[0] = True
            real_rename(qr_fresh, qr_orig)
        return real_rename(src, dst, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(os, "rename", racing_rename)
        ok, err = deliver_qr._cleanup_local_qr(
            qr_orig, delete_after=True, expected_identity=orig_id
        )
    assert raced[0] is True
    assert ok is False
    assert err == "local QR path replaced before cleanup"
    assert qr_orig.is_file() and qr_orig.read_bytes() == fresh_bytes
    assert [p.name for p in race_dir.iterdir()] == ["qr-target.png"]

    # (i) Unlink failure + concurrent new QR write must not overwrite fresh QR.
    ul_dir = root / "unlink-race-dir"
    ul_dir.mkdir(mode=0o700)
    qr_ul = ul_dir / "qr-target.png"
    old_png = _minimal_png_bytes(1)
    fresh_png = _minimal_png_bytes(2)
    assert old_png != fresh_png
    qr_ul.write_bytes(old_png)
    ul_st = os.lstat(qr_ul)
    ul_id = (ul_st.st_dev, ul_st.st_ino)
    ul_seen: list[Path] = []

    def racing_unlink(self: Path, *args, **kwargs):
        if self.parent == ul_dir and self.name.startswith(".qr-cleanup-"):
            ul_seen.append(self)
            tmp_new = ul_dir / "qr-new.tmp"
            tmp_new.write_bytes(fresh_png)
            real_rename(tmp_new, qr_ul)
            raise PermissionError("simulated unlink failure after new capture")
        return real_unlink(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", racing_unlink)
        ok_ul, err_ul = deliver_qr._cleanup_local_qr(
            qr_ul, delete_after=True, expected_identity=ul_id
        )
    assert len(ul_seen) == 1
    claim_ul = ul_seen[0]
    assert ok_ul is False
    assert err_ul is not None
    assert "local QR cleanup failed" in err_ul
    assert "preserved at" in err_ul
    assert claim_ul.name in err_ul
    assert qr_ul.is_file() and qr_ul.read_bytes() == fresh_png
    assert claim_ul.is_file() and claim_ul.read_bytes() == old_png

    # (j) Mismatch + occupied destination preserves 3rd QR & claimed file on disk.
    occ_dir = root / "mismatch-occupied-dir"
    occ_dir.mkdir(mode=0o700)
    qr_occ = occ_dir / "qr-target.png"
    second_png = _minimal_png_bytes(2)
    third_png = _minimal_png_bytes(3)
    assert len({old_png, second_png, third_png}) == 3
    qr_occ.write_bytes(old_png)
    occ_st = os.lstat(qr_occ)
    occ_orig_id = (occ_st.st_dev, occ_st.st_ino)
    qr_second = occ_dir / "qr-second.png"
    qr_second.write_bytes(second_png)
    qr_third = occ_dir / "qr-third.png"
    qr_third.write_bytes(third_png)
    occ_claims: list[Path] = []

    def mismatch_occupied_rename(src, dst, *args, **kwargs):
        src_p, dst_p = Path(src), Path(dst)
        if (
            not occ_claims
            and src_p == qr_occ
            and dst_p.parent == occ_dir
            and dst_p.name.startswith(".qr-cleanup-")
        ):
            occ_claims.append(dst_p)
            real_rename(qr_second, qr_occ)
            res = real_rename(src, dst, *args, **kwargs)
            real_rename(qr_third, qr_occ)
            return res
        return real_rename(src, dst, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(os, "rename", mismatch_occupied_rename)
        ok_occ, err_occ = deliver_qr._cleanup_local_qr(
            qr_occ, delete_after=True, expected_identity=occ_orig_id
        )
    assert len(occ_claims) == 1
    claim_occ = occ_claims[0]
    assert ok_occ is False
    assert err_occ is not None
    assert "local QR path replaced before cleanup" in err_occ
    assert "preserved at" in err_occ
    assert claim_occ.name in err_occ
    assert qr_occ.is_file() and qr_occ.read_bytes() == third_png
    assert claim_occ.is_file() and claim_occ.read_bytes() == second_png

    # (k) No non-atomic os.path.lexists + rename restoration remains in deliver_qr.py.
    deliver_src = Path(deliver_qr.__file__).read_text(encoding="utf-8")
    assert "lexists" not in deliver_src


def test_deliver_qr_icloud_fallback_and_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    skill_scripts,
) -> None:
    import deliver_qr

    root = tmp_path.resolve()
    png_bytes = _minimal_png_bytes()

    # (a) Refuses missing dir, unshared dir (shared: false), owner mismatch, or omitted.
    qr_missing = root / "qr-missing.png"
    qr_missing.write_bytes(png_bytes)
    with pytest.raises(ValueError, match="icloud"):
        deliver_qr.deliver_icloud(
            qr_missing,
            icloud_dir=root / "does-not-exist",
            expected_owner="owner-expected",
            metadata_runner=lambda _p: pytest.fail("must not probe missing dir"),
        )

    icloud_dir = root / "shared-qr"
    icloud_dir.mkdir(mode=0o700)
    qr_no_owner = root / "qr-no-owner.png"
    qr_no_owner.write_bytes(png_bytes)
    with pytest.raises(ValueError, match="expected_owner"):
        deliver_qr.deliver_icloud(
            qr_no_owner,
            icloud_dir=icloud_dir,
            metadata_runner=lambda _p: pytest.fail("expected_owner required"),
        )

    qr_unshared = root / "qr-unshared.png"
    qr_unshared.write_bytes(png_bytes)
    with pytest.raises(ValueError, match="shared"):
        deliver_qr.deliver_icloud(
            qr_unshared,
            icloud_dir=icloud_dir,
            expected_owner="owner-alpha",
            metadata_runner=lambda _p: {
                "safe": True,
                "icloud": True,
                "shared": False,
                "owner": "owner-alpha",
            },
        )

    qr_owner = root / "qr-owner.png"
    qr_owner.write_bytes(png_bytes)
    with pytest.raises(ValueError, match="owner"):
        deliver_qr.deliver_icloud(
            qr_owner,
            icloud_dir=icloud_dir,
            expected_owner="owner-expected",
            metadata_runner=lambda _p: {
                "safe": True,
                "icloud": True,
                "shared": True,
                "owner": "owner-other",
            },
        )

    # (b) Cleans stale wechat-login-qr-*.png without touching 2026-12-08.html,
    #     writes timestamped PNG, polls until uploaded: true, deletes local QR.
    report_html = icloud_dir / "2026-12-08.html"
    report_html.write_text("<html>report</html>", encoding="utf-8")
    stale_qr = icloud_dir / "wechat-login-qr-20261207-120000.png"
    stale_qr.write_bytes(b"stale")
    other_png = icloud_dir / "unrelated.png"
    other_png.write_bytes(b"keep-me")

    qr_src = root / "qr-icloud.png"
    qr_src.write_bytes(png_bytes)

    clock = [0.0]
    sleeps: list[float] = []
    file_polls = [0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    def fake_metadata(target: Path) -> dict:
        if target == icloud_dir:
            return {
                "safe": True,
                "icloud": True,
                "shared": True,
                "owner": "owner-expected",
            }
        file_polls[0] += 1
        return {
            "safe": True,
            "icloud": True,
            "shared": True,
            "uploaded": file_polls[0] >= 3,
            "uploading": file_polls[0] < 3,
            "upload_error": False,
        }

    fixed_now = datetime(2026, 12, 8, 10, 35, 42, tzinfo=timezone.utc)
    res_ok = deliver_qr.deliver_icloud(
        qr_src,
        icloud_dir=icloud_dir,
        expected_owner="owner-expected",
        metadata_runner=fake_metadata,
        upload_timeout=10.0,
        poll_interval=1.5,
        delete_after=True,
        now_fn=lambda: fixed_now,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    expected_dest = icloud_dir / "wechat-login-qr-20261208-103542.png"
    assert res_ok.status == "sent"
    assert res_ok.remote_path == str(expected_dest)
    assert expected_dest.is_file() and expected_dest.read_bytes() == png_bytes
    assert not stale_qr.exists()
    assert report_html.read_text(encoding="utf-8") == "<html>report</html>"
    assert other_png.read_bytes() == b"keep-me"
    assert not qr_src.exists()
    assert sleeps == [1.5, 1.5]

    # (c) cleanup_icloud removes only wechat-login-qr-*.png and preserves .html files.
    cleanup_res = deliver_qr.cleanup_icloud(icloud_dir=icloud_dir)
    assert cleanup_res["count"] == 1
    assert cleanup_res["removed"] == ["wechat-login-qr-20261208-103542.png"]
    assert not expected_dest.exists()
    assert report_html.read_text(encoding="utf-8") == "<html>report</html>"
    assert other_png.read_bytes() == b"keep-me"

    # (d) External 0600 recovery config parses fields and rejects 0644 / symlinks.
    meta_bin = root / "cloud-metadata"
    meta_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    rec_cfg = _write_private_json(
        root / "wechat-recovery.json",
        {
            "icloud_dir": str(icloud_dir),
            "expected_owner": "owner-expected",
            "cloud_metadata_bin": str(meta_bin),
        },
        mode=0o600,
    )
    parsed = deliver_qr.load_recovery_config(rec_cfg)
    assert parsed.icloud_dir == icloud_dir
    assert parsed.expected_owner == "owner-expected"
    assert parsed.cloud_metadata_bin == meta_bin

    rec_bad = _write_private_json(
        root / "wechat-recovery-0644.json",
        {"icloud_dir": str(icloud_dir)},
        mode=0o644,
    )
    with pytest.raises(ValueError):
        deliver_qr.load_recovery_config(rec_bad)

    rec_sym = root / "wechat-recovery-sym.json"
    rec_sym.symlink_to(rec_cfg)
    with pytest.raises(ValueError):
        deliver_qr.load_recovery_config(rec_sym)

    # (e) Non-PNG file rejected before metadata/cleanup and preserved intact.
    not_png = root / "README.txt"
    not_png.write_text("do not delete me", encoding="utf-8")
    with pytest.raises(ValueError, match="PNG"):
        deliver_qr.deliver_icloud(
            not_png,
            icloud_dir=icloud_dir,
            expected_owner="owner-expected",
            metadata_runner=lambda _p: pytest.fail("must validate PNG before metadata"),
        )
    assert not_png.read_text(encoding="utf-8") == "do not delete me"

    # (f) Directory swap (TOCTOU) between metadata check and write is rejected
    #     with zero writes to the swapped directory.
    swap_dir = root / "swap-target"
    swap_dir.mkdir(mode=0o700)
    attacker_dir = root / "attacker-dir"
    attacker_dir.mkdir(mode=0o700)
    qr_swap = root / "qr-swap.png"
    qr_swap.write_bytes(png_bytes)

    def swapping_metadata(target: Path) -> dict:
        if target == swap_dir:
            old = root / "swap-old"
            swap_dir.rename(old)
            attacker_dir.rename(swap_dir)
            return {
                "safe": True,
                "icloud": True,
                "shared": True,
                "owner": "owner-expected",
            }
        pytest.fail("must not poll file after directory swap")

    with pytest.raises(ValueError, match="identity"):
        deliver_qr.deliver_icloud(
            qr_swap,
            icloud_dir=swap_dir,
            expected_owner="owner-expected",
            metadata_runner=swapping_metadata,
        )
    assert list(swap_dir.iterdir()) == []

    # (g) Directory swap during final file metadata poll (when returning uploaded=True)
    #     must fail closed with ValueError and never return sent.
    swap2_dir = root / "swap2-target"
    swap2_dir.mkdir(mode=0o700)
    attacker2_dir = root / "attacker2-dir"
    attacker2_dir.mkdir(mode=0o700)
    qr_swap2 = root / "qr-swap2.png"
    qr_swap2.write_bytes(png_bytes)

    def swap_on_file_meta(target: Path) -> dict:
        if target == swap2_dir:
            return {
                "safe": True,
                "icloud": True,
                "shared": True,
                "owner": "owner-expected",
            }
        old2 = root / "swap2-old"
        swap2_dir.rename(old2)
        attacker2_dir.rename(swap2_dir)
        return {
            "safe": True,
            "icloud": True,
            "shared": True,
            "uploaded": True,
            "upload_error": False,
        }

    with pytest.raises(ValueError, match="identity"):
        deliver_qr.deliver_icloud(
            qr_swap2,
            icloud_dir=swap2_dir,
            expected_owner="owner-expected",
            metadata_runner=swap_on_file_meta,
        )

    # (h) CLI icloud surfaces local_cleanup_ok=False on invalid_input when unlink fails.
    qr_icli_fail = root / "qr-icli-fail.png"
    qr_icli_fail.write_bytes(png_bytes)
    real_unlink = Path.unlink

    def deny_icli_unlink(self: Path, *args, **kwargs):
        if self == qr_icli_fail or (
            self.parent == qr_icli_fail.parent and self.name.startswith(".qr-cleanup-")
        ):
            raise PermissionError("simulated icloud cli unlink denial")
        return real_unlink(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", deny_icli_unlink)
        icli_code = deliver_qr.main(
            ["icloud", "--qr", str(qr_icli_fail), "--icloud-dir", str(icloud_dir)]
        )
    assert icli_code == 1
    icli_out = json.loads(capsys.readouterr().out)
    assert icli_out["status"] == "invalid_input"
    assert icli_out["local_cleanup_ok"] is False
    assert icli_out["cleanup_error"]

    # (i) KeyboardInterrupt in deliver_icloud file poll propagates and deletes QR.
    qr_ikb = root / "qr-kb-icloud.png"
    qr_ikb.write_bytes(png_bytes)

    def kb_metadata(target: Path) -> dict:
        if target == icloud_dir:
            return {
                "safe": True,
                "icloud": True,
                "shared": True,
                "owner": "owner-expected",
            }
        raise KeyboardInterrupt("simulated ctrl-c during icloud upload poll")

    with pytest.raises(KeyboardInterrupt):
        deliver_qr.deliver_icloud(
            qr_ikb,
            icloud_dir=icloud_dir,
            expected_owner="owner-expected",
            metadata_runner=kb_metadata,
        )
    assert not qr_ikb.exists()


def test_open_trend_pro_swift_self_test_and_static_audit() -> None:
    swift_path = SCRIPTS_DIR / "open_trend_pro.swift"
    assert swift_path.is_file(), "open_trend_pro.swift must exist"
    source = swift_path.read_text(encoding="utf-8")

    # Static security & guard audit.
    assert "CGPreflightPostEventAccess" in source
    assert "com.tencent.xinWeChat" in source
    assert "700" in source and "500" in source
    assert "isFinite" in source
    assert "CGEvent.post(tap: .cghidEventTap" in source or ".cghidEventTap" in source
    assert ".mouseMoved" in source
    assert "1_000_000" in source and "1_500_000" in source
    assert "cliDiscover" in source
    assert "topmostWindowAt" in source
    assert "windowOccluded" in source
    assert "optionOnScreenOnly" in source
    assert "openat(" in source
    assert "unnamedCoveringOverlay" in source
    for override_flag in (
        "--config",
        "--discover",
        "--mini-programs",
        "--pinned",
        "--recent",
    ):
        assert override_flag in source, f"Missing override option {override_flag}"
    for forbidden in (
        "Library/Containers",
        "MMKV",
        "Group Containers",
        "/Users/",
    ):
        assert forbidden not in source, f"Forbidden reference {forbidden!r} in Swift"

    # Run --self-test on macOS when swift is installed (zero UI events).
    swift_bin = shutil.which("swift")
    if sys.platform == "darwin" and swift_bin is not None:
        proc = subprocess.run(
            [swift_bin, str(swift_path), "--self-test"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr or proc.stdout
        assert "PASS" in proc.stdout
        assert (
            "ui_events=0" in proc.stdout
            or '"ui_events": 0' in proc.stdout
            or '"ui_events":0' in proc.stdout
        )
