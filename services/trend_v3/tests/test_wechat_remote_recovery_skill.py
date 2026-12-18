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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
SKILL_DIR = SERVICE_ROOT / ".agents/skills/wechat-remote-recovery"
SKILL_MD = SKILL_DIR / "SKILL.md"
SCRIPTS_DIR = SKILL_DIR / "scripts"
OFFICIAL_WECHAT = "/Applications/WeChat.app/Contents/MacOS/WeChat"


def test_daily_skills_reference_same_release_wechat_recovery() -> None:
    visual = (SKILL_DIR.parent / "trend-animals-visual/SKILL.md").read_text()
    daily = (SKILL_DIR.parent / "trend-v3-daily-report/SKILL.md").read_text()
    entry = visual.split("## 日报母榜现场入口", 1)[1].split("\n## ", 1)[0]
    hourly = visual.split("## 日报小时观察", 1)[1].split("\n## ", 1)[0]
    recovery = daily.split("## 小时视觉观察", 1)[1].split("\n## ", 1)[0]
    for section in (entry, hourly, recovery):
        assert "../wechat-remote-recovery/SKILL.md" in section
        assert "open_trend_pro.swift" in section
    for guard in ("CAPTCHA", "滑块", "短信", "好友验证", "冻结", "未获授权"):
        assert guard in entry
    for proof in (
        "金融资产母榜", "页面更新时间", "manual_confirmation: true",
        "--reverify-token", "login_security", "probe_wechat_window()", "清理",
    ):
        assert proof in recovery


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

    # Live-verified capture/restart/quick-relogin/Vision/canonical-tmp contract.
    assert "under `/private/tmp/...`" not in body
    assert "default timeout `20.0`s" not in body
    for live_marker in (
        "http://weixin.qq.com/x/",
        "NSRunningApplication.terminate()",
        "forceTerminate()",
        "进入微信",
        "切换账号",
        "30s",
        "TMPDIR",
        "/private/var/folders",
        "/private/tmp",
        "45.0",
        "--refresh",
        "refresh_baseline_qr_not_found",
        "daily_wechat_probe",
        "test ! -e",
    ):
        assert live_marker in body, f"Missing live-verified marker: {live_marker}"

    # Handoff section must require verified cleanup only when QR capture
    # occurred (L2), match deliver_qr.py CLI error output (no attempt reported
    # local_cleanup_ok: false), check non-empty $qr_path / $fresh_qr_path
    # directly (no literal placeholder), and NEVER recommend unconditional
    # rm -f when local_cleanup_ok is false (must surface cleanup_error instead).
    handoff_section = body.split("## Post-Login Reopening and Handoff", 1)[1]
    assert "local_cleanup_ok" in handoff_section
    assert "test ! -e" in handoff_section
    assert "output_path" in handoff_section
    assert "cleanup_error" in handoff_section
    assert "rm -f" not in handoff_section
    assert "<captured_output_path>" not in handoff_section
    assert '[ -n "$qr_path" ] && test ! -e "$qr_path"' in handoff_section
    assert (
        '[ -n "$qr_path" ] && test ! -e "$qr_path"'
        ' && [ -n "$fresh_qr_path" ] && test ! -e "$fresh_qr_path"'
        in handoff_section
    )
    assert "L1" in handoff_section
    assert "$fresh_qr_path" in handoff_section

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
        "http://weixin.qq.com/about",
        "http://login.weixin.qq.com/l/AbCdEf123456",
        "http://login.weixin.qq.com/l/ValidToken1234",
        "https://login.weixin.qq.com/",
        "https://user:pass@login.weixin.qq.com/l/AbCdEf123456",
        "https://login.weixin.qq.com/l/AbCdEf123456#frag",
        "http://weixin.qq.com/x/ValidToken1234?foo=bar",
        "http://weixin.qq.com/x/AbCdEf123456?a=1",
        "http://weixin.qq.com/x/AbCdEf1234567890abcd?",
        "http://weixin.qq.com/x/AbCdEf1234567890abcd#",
        "http://weixin.qq.com:/x/AbCdEf1234567890abcd",
        "https://login.weixin.qq.com/l/AbCdEf123456?",
        "http://weixin.qq.com:8080/x/AbCdEf123456",
        "http://weixin.qq.com:invalid/x/AbCdEf123456",
        "https://login.weixin.qq.com/l/short",
    ):
        assert capture_wechat_qr.is_valid_qr_payload(bad_url) is False

    for good_url in (
        "https://login.weixin.qq.com/l/AbCdEf123456",
        "https://login.wechat.com/q/XYZ_123456",
        "https://weixin.qq.com/x/AbCdEf-123_=",
        "http://weixin.qq.com/x/AbCdEf1234567890abcd",
    ):
        assert capture_wechat_qr.is_valid_qr_payload(good_url) is True

    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    out_http = tmp_path / "good-http-url.png"
    res_http = capture_wechat_qr.capture_qr(
        output_path=out_http,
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
        qr_decoder=lambda _p: ["http://weixin.qq.com/x/AbCdEf1234567890abcd"],
        screen_text_reader=lambda _p: ["扫码登录"],
    )
    assert res_http.status == "qr_ready"
    assert res_http.qr_verified is True
    assert res_http.qr_host == "weixin.qq.com"
    assert out_http.is_file()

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


def test_default_restart_wechat_prefers_appkit_terminate_and_escalates(
    tmp_path: Path, skill_scripts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import signal

    import capture_wechat_qr

    # (a) Clean AppKit terminate(): zero SIGTERM, zero force, calls open_runner.
    clock = [0.0]
    sleeps: list[float] = []
    terminate_calls: list[tuple[str, set[int]]] = []
    kill_calls: list[tuple[int, int]] = []
    open_calls = [0]
    alive_pids = {101}

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    def fake_terminate_clean(mode: str, target_pids: set[int]) -> None:
        terminate_calls.append((mode, set(target_pids)))
        if mode == "graceful":
            alive_pids.clear()

    def fake_kill(pid: int, sig: int) -> None:
        kill_calls.append((pid, sig))
        if pid not in alive_pids:
            raise ProcessLookupError(pid)

    capture_wechat_qr._default_restart_wechat(
        {101},
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        terminate_runner=fake_terminate_clean,
        kill_fn=fake_kill,
        open_runner=lambda: open_calls.__setitem__(0, open_calls[0] + 1),
    )
    assert terminate_calls == [("graceful", {101})]
    assert [(pid, sig) for pid, sig in kill_calls if sig != 0] == []
    assert open_calls[0] == 1
    assert sleeps == []

    # (b) Hung on AppKit terminate() escalates through SIGTERM -> forceTerminate().
    clock[0] = 0.0
    sleeps.clear()
    terminate_calls.clear()
    kill_calls.clear()
    open_calls[0] = 0
    alive_pids = {201, 202}

    def fake_terminate_force_only(mode: str, target_pids: set[int]) -> None:
        terminate_calls.append((mode, set(target_pids)))
        if mode == "force":
            alive_pids.clear()

    def fake_kill_ignore_term(pid: int, sig: int) -> None:
        kill_calls.append((pid, sig))
        if pid not in alive_pids:
            raise ProcessLookupError(pid)
        # WeChat 4.x ignores SIGTERM (sig != 0) when hung on spinner.

    capture_wechat_qr._default_restart_wechat(
        {201, 202},
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        grace=0.5,
        term_grace=0.5,
        force_grace=0.5,
        terminate_runner=fake_terminate_force_only,
        kill_fn=fake_kill_ignore_term,
        open_runner=lambda: open_calls.__setitem__(0, open_calls[0] + 1),
    )
    assert terminate_calls == [("graceful", {201, 202}), ("force", {201, 202})]
    assert [(pid, sig) for pid, sig in kill_calls if sig != 0] == [
        (201, signal.SIGTERM),
        (202, signal.SIGTERM),
    ]
    assert open_calls[0] == 1

    # (c) Still-hung PID (including PermissionError probe) fails closed without
    #     calling open_runner.
    clock[0] = 0.0
    terminate_calls.clear()
    open_calls[0] = 0

    def fake_kill_perm_error(_pid: int, sig: int) -> None:
        if sig == 0:
            raise PermissionError("process still alive under permission error")

    with pytest.raises(OSError, match="exit"):
        capture_wechat_qr._default_restart_wechat(
            {301},
            monotonic=fake_monotonic,
            sleep=fake_sleep,
            grace=0.2,
            term_grace=0.2,
            force_grace=0.2,
            terminate_runner=lambda mode, pids: terminate_calls.append(
                (mode, set(pids))
            ),
            kill_fn=fake_kill_perm_error,
            open_runner=lambda: open_calls.__setitem__(0, open_calls[0] + 1),
        )
    assert terminate_calls == [("graceful", {301}), ("force", {301})]
    assert open_calls[0] == 0

    # (d) capture_qr returns restart_failed cleanly when restarter raises OSError.
    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    res_restart_err = capture_wechat_qr.capture_qr(
        output_path=None,
        max_restarts=1,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [
            {
                "layer": 0,
                "owner": "WeChat",
                "pid": 101,
                "name": "微信",
                "window_number": 95,
                "is_onscreen": True,
                "width": 280,
                "height": 380,
            }
        ],
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=lambda _p: [],
        screen_text_reader=lambda _p: ["为了你的账号安全，请重新登录。"],
        restart_runner=lambda _pids: (_ for _ in ()).throw(
            OSError("WeChat did not exit before restart")
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_restart_err.status == "restart_failed"
    assert res_restart_err.restarts == 0
    assert res_restart_err.reason == "wechat_restart_failed"
    assert res_restart_err.output_path is None

    # (e) TERMINATE_WECHAT_SWIFT parses cleanly, binds strictly to verified PID +
    #     bundleURL + executableURL, and _default_terminate_wechat_app passes PIDs.
    assert capture_wechat_qr.WECHAT_BUNDLE_ID == "com.tencent.xinWeChat"
    swift_src = capture_wechat_qr.TERMINATE_WECHAT_SWIFT
    assert "NSRunningApplication(processIdentifier:" in swift_src
    assert "runningApplications(withBundleIdentifier:" not in swift_src
    assert "bundleURL" in swift_src and "/Applications/WeChat.app" in swift_src
    assert "executableURL" in swift_src and OFFICIAL_WECHAT in swift_src
    swiftc_bin = shutil.which("swiftc")
    if sys.platform == "darwin" and swiftc_bin is not None:
        parsed = subprocess.run(
            [swiftc_bin, "-parse", "-"],
            input=swift_src,
            text=True,
            capture_output=True,
            timeout=30,
            check=False,
        )
        assert parsed.returncode == 0, parsed.stderr or parsed.stdout

    seen_swift_calls: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(
        capture_wechat_qr.subprocess,
        "run",
        lambda argv, **kwargs: (
            seen_swift_calls.append((argv, kwargs))
            or subprocess.CompletedProcess(argv, 0)
        ),
    )
    capture_wechat_qr._default_terminate_wechat_app("graceful", {101})
    assert len(seen_swift_calls) == 1
    assert seen_swift_calls[0][0] == ["/usr/bin/swift", "-", "graceful", "101"]
    assert seen_swift_calls[0][1]["input"] == capture_wechat_qr.TERMINATE_WECHAT_SWIFT
    assert seen_swift_calls[0][1]["check"] is False
    assert (
        seen_swift_calls[0][1]["timeout"]
        == capture_wechat_qr.VISION_TIMEOUT_SECONDS
    )

    # (f) TimeoutExpired in terminate_runner("graceful") falls through to SIGTERM.
    clock[0] = 0.0
    terminate_calls.clear()
    kill_calls.clear()
    open_calls[0] = 0
    alive_pids = {401}

    def timeout_on_graceful(mode: str, target_pids: set[int]) -> None:
        terminate_calls.append((mode, set(target_pids)))
        if mode == "graceful":
            raise subprocess.TimeoutExpired(["/usr/bin/swift", "-", "graceful"], 30.0)

    def kill_succeeds_on_term(pid: int, sig: int) -> None:
        kill_calls.append((pid, sig))
        if pid not in alive_pids:
            raise ProcessLookupError(pid)
        if sig == signal.SIGTERM:
            alive_pids.discard(pid)

    capture_wechat_qr._default_restart_wechat(
        {401},
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        grace=0.2,
        term_grace=0.2,
        force_grace=0.2,
        terminate_runner=timeout_on_graceful,
        kill_fn=kill_succeeds_on_term,
        open_runner=lambda: open_calls.__setitem__(0, open_calls[0] + 1),
    )
    assert terminate_calls == [("graceful", {401})]
    assert [(pid, sig) for pid, sig in kill_calls if sig != 0] == [
        (401, signal.SIGTERM)
    ]
    assert open_calls[0] == 1

    # (g) Failure in terminate_runner("force") with remaining PIDs fails closed.
    clock[0] = 0.0
    open_calls[0] = 0
    with pytest.raises(subprocess.TimeoutExpired):
        capture_wechat_qr._default_restart_wechat(
            {501},
            monotonic=fake_monotonic,
            sleep=fake_sleep,
            grace=0.1,
            term_grace=0.1,
            force_grace=0.1,
            terminate_runner=lambda mode, _pids: (_ for _ in ()).throw(
                subprocess.TimeoutExpired(["/usr/bin/swift", "-", mode], 30.0)
            )
            if mode == "force"
            else None,
            kill_fn=lambda _pid, _sig: None,
            open_runner=lambda: open_calls.__setitem__(0, open_calls[0] + 1),
        )
    assert open_calls[0] == 0

    # (h) Two same-bundle-ID copies in ps: selects ONLY official PID 101, never 202.
    fake_copy = "/tmp/WeChatCopy.app/Contents/MacOS/WeChat"
    with monkeypatch.context() as mp:
        mp.setattr(
            capture_wechat_qr,
            "_macos_executable",
            lambda pid: OFFICIAL_WECHAT if pid == 101 else fake_copy,
        )
        ps_two = _fake_ps(
            f"101 1 WeChat {OFFICIAL_WECHAT}\n"
            f"202 1 WeChat {fake_copy}\n"
        )
        roots_two, family_two = capture_wechat_qr.wechat_processes(
            ps_two, native_macos=True
        )
    assert roots_two == {101}
    assert family_two == {101}
    clock[0] = 0.0
    terminate_calls.clear()
    kill_calls.clear()
    open_calls[0] = 0
    alive_two = {101, 202}

    def kill_only_official(pid: int, sig: int) -> None:
        kill_calls.append((pid, sig))
        assert pid == 101, f"must never signal unofficial PID {pid}"
        if pid not in alive_two:
            raise ProcessLookupError(pid)
        if sig == signal.SIGTERM:
            alive_two.discard(pid)

    capture_wechat_qr._default_restart_wechat(
        roots_two,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
        grace=0.2,
        term_grace=0.2,
        terminate_runner=lambda mode, pids: terminate_calls.append(
            (mode, set(pids))
        ),
        kill_fn=kill_only_official,
        open_runner=lambda: open_calls.__setitem__(0, open_calls[0] + 1),
    )
    assert terminate_calls == [("graceful", {101})]
    assert 202 in alive_two
    assert open_calls[0] == 1

    # (i) Instance replaced during graceful wait (verify_pid_fn returns False after
    #     graceful) fails closed with ZERO SIGTERM, ZERO force, ZERO open_runner.
    clock[0] = 0.0
    terminate_calls.clear()
    kill_calls.clear()
    open_calls[0] = 0
    exe_map = {101: OFFICIAL_WECHAT}

    def replace_on_graceful(mode: str, pids: set[int]) -> None:
        terminate_calls.append((mode, set(pids)))
        if mode == "graceful":
            exe_map[101] = fake_copy

    with pytest.raises(OSError, match="WeChat process identity changed before restart"):
        capture_wechat_qr._default_restart_wechat(
            {101},
            monotonic=fake_monotonic,
            sleep=fake_sleep,
            grace=0.2,
            term_grace=0.2,
            force_grace=0.2,
            terminate_runner=replace_on_graceful,
            kill_fn=lambda pid, sig: kill_calls.append((pid, sig)),
            open_runner=lambda: open_calls.__setitem__(0, open_calls[0] + 1),
            verify_pid_fn=lambda pid: exe_map.get(pid) == OFFICIAL_WECHAT,
        )
    assert terminate_calls == [("graceful", {101})]
    assert [(pid, sig) for pid, sig in kill_calls if sig != 0] == []
    assert open_calls[0] == 0


def test_capture_qr_handles_missing_and_empty_screencapture_frames(
    tmp_path: Path, skill_scripts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import capture_wechat_qr

    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    login_win = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "微信",
            "window_number": 96,
            "is_onscreen": True,
            "width": 280,
            "height": 380,
        }
    ]

    # (a) capture_runner unlinks stage_path on poll 1 and succeeds on poll 2 ->
    #     qr_ready, 0 restarts.
    calls = [0]
    out_ok = tmp_path / "recovered-frame.png"

    def unlink_then_write(_wid: int, stage: Path) -> None:
        calls[0] += 1
        if calls[0] == 1:
            stage.unlink(missing_ok=True)
            return
        stage.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    res_ok = capture_wechat_qr.capture_qr(
        output_path=out_ok,
        max_restarts=2,
        login_window_timeout=2.0,
        poll_interval=1.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=unlink_then_write,
        qr_decoder=lambda _p: ["http://weixin.qq.com/x/ValidRecovered123"],
        screen_text_reader=lambda _p: ["扫码登录"],
        restart_runner=lambda _pids: pytest.fail(
            "must not restart on transient missing frame"
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_ok.status == "qr_ready"
    assert res_ok.restarts == 0
    assert out_ok.is_file()

    # (b) capture_runner always raises CaptureFrameUnavailable ->
    #     qr_not_ready, 0 restarts.
    clock[0] = 0.0
    out_miss = tmp_path / "never-captured.png"

    def always_unavailable(_wid: int, stage: Path) -> None:
        stage.unlink(missing_ok=True)
        raise capture_wechat_qr.CaptureFrameUnavailable(
            "screencapture produced no frame"
        )

    res_miss = capture_wechat_qr.capture_qr(
        output_path=out_miss,
        max_restarts=2,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=always_unavailable,
        qr_decoder=lambda _p: pytest.fail("must not decode missing frame"),
        restart_runner=lambda _pids: pytest.fail("must not restart on missing frame"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_miss.status == "qr_not_ready"
    assert res_miss.reason == "capture_frame_unavailable"
    assert res_miss.restarts == 0
    assert not out_miss.exists()

    # (c) _default_capture_window raises CaptureFrameUnavailable on missing or 0-byte.
    missing_path = tmp_path / "missing-frame.png"
    empty_path = tmp_path / "empty-frame.png"
    empty_path.write_bytes(b"")

    monkeypatch.setattr(
        capture_wechat_qr.subprocess,
        "run",
        lambda argv, **_kwargs: subprocess.CompletedProcess(argv, 0),
    )
    with pytest.raises(capture_wechat_qr.CaptureFrameUnavailable, match="no frame"):
        capture_wechat_qr._default_capture_window(96, missing_path)
    with pytest.raises(capture_wechat_qr.CaptureFrameUnavailable, match="empty frame"):
        capture_wechat_qr._default_capture_window(96, empty_path)


def test_vision_analyzer_precompiles_once_and_recovers_on_timeout(
    tmp_path: Path, skill_scripts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import capture_wechat_qr

    assert capture_wechat_qr.VISION_TIMEOUT_SECONDS == 30.0

    # (a) _VisionAnalyzer compiles ONCE across multiple .analyze() calls with 0700
    #     temp dir and 0600 source, and cleans up temp dir even on KeyboardInterrupt.
    compile_calls: list[tuple[list[str], dict]] = []
    exec_calls: list[tuple[list[str], dict]] = []
    seen_temp_dirs: list[Path] = []
    seen_src_modes: list[int] = []
    seen_dir_modes: list[int] = []

    def fake_compile(argv, **kwargs):
        compile_calls.append((argv, kwargs))
        src_file = Path(argv[4])
        temp_dir = src_file.parent
        seen_temp_dirs.append(temp_dir)
        seen_dir_modes.append(stat.S_IMODE(temp_dir.stat().st_mode))
        seen_src_modes.append(stat.S_IMODE(src_file.stat().st_mode))
        assert src_file.read_text(encoding="utf-8") == capture_wechat_qr.VISION_QR_SWIFT
        return subprocess.CompletedProcess(argv, 0)

    def fake_exec(argv, **kwargs):
        exec_calls.append((argv, kwargs))
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout=json.dumps(
                {
                    "qr": ["http://weixin.qq.com/x/CompiledOnce1234"],
                    "text": ["扫码登录"],
                }
            ),
        )

    img = tmp_path / "frame.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    with pytest.raises(KeyboardInterrupt):
        with capture_wechat_qr._VisionAnalyzer(
            compiler_runner=fake_compile, exec_runner=fake_exec
        ) as analyzer:
            analyzer.warmup()
            assert analyzer._temp_dir is not None
            assert not (analyzer._temp_dir / "warmup.png").exists()
            qr1, text1 = analyzer.analyze(img)
            qr2, text2 = analyzer.analyze(img)
            assert qr1 == ["http://weixin.qq.com/x/CompiledOnce1234"]
            assert text1 == ["扫码登录"]
            assert qr2 == ["http://weixin.qq.com/x/CompiledOnce1234"]
            assert text2 == ["扫码登录"]
            raise KeyboardInterrupt("simulated ctrl-c")

    assert len(compile_calls) == 1
    assert compile_calls[0][0][:3] == ["/usr/bin/swiftc", "-O", "-o"]
    assert compile_calls[0][1]["timeout"] == 30.0
    assert compile_calls[0][1]["check"] is True
    assert len(exec_calls) == 3
    assert Path(exec_calls[0][0][1]).name == "warmup.png"
    assert exec_calls[0][1]["timeout"] == 30.0
    assert exec_calls[0][1]["check"] is True
    assert seen_dir_modes == [0o700]
    assert seen_src_modes == [0o600]
    assert len(seen_temp_dirs) == 1 and not seen_temp_dirs[0].exists()

    # (b) Compilation failure cleans up temp dir immediately and falls back to
    #     _default_analyze_image.
    fallback_dirs: list[Path] = []
    fallback_calls: list[tuple[Path, float | None]] = []

    def failing_compile(argv, **_kwargs):
        fallback_dirs.append(Path(argv[4]).parent)
        raise subprocess.CalledProcessError(1, argv, stderr=b"swiftc unavailable")

    def fake_default_analyze(path: Path, timeout: float = 30.0):
        fallback_calls.append((path, timeout))
        return ["https://login.weixin.qq.com/l/FallbackToken1"], ["扫码登录"]

    monkeypatch.setattr(
        capture_wechat_qr, "_default_analyze_image", fake_default_analyze
    )
    with capture_wechat_qr._VisionAnalyzer(
        compiler_runner=failing_compile,
        exec_runner=lambda *_a, **_k: pytest.fail("must not execute uncompiled binary"),
    ) as fallback_analyzer:
        assert len(fallback_dirs) == 1 and not fallback_dirs[0].exists()
        fallback_analyzer.warmup()
        assert len(fallback_calls) == 1
        assert fallback_calls[0][0].name.startswith("wechat-vision-warmup-")
        assert not fallback_calls[0][0].exists()
        assert fallback_analyzer.analyze(img) == (
            ["https://login.weixin.qq.com/l/FallbackToken1"],
            ["扫码登录"],
        )
    assert len(fallback_calls) == 2 and fallback_calls[1] == (img, 30.0)

    def raising_exec(argv, **_kwargs):
        raise subprocess.TimeoutExpired(argv, 30.0)

    with capture_wechat_qr._VisionAnalyzer(
        compiler_runner=fake_compile, exec_runner=raising_exec
    ) as err_analyzer:
        with pytest.raises(subprocess.TimeoutExpired):
            err_analyzer.warmup()

    # ENOSPC during os.write inside fallback warmup() must still unlink warmup file.
    import errno as _errno

    warmup_tmp = (tmp_path / "warmup_enospc").resolve()
    warmup_tmp.mkdir()
    real_os_write = capture_wechat_qr.os.write

    def failing_os_write(fd: int, data: bytes) -> int:
        if data == capture_wechat_qr._MINIMAL_WARMUP_PNG:
            raise OSError(_errno.ENOSPC, "No space left on device")
        return real_os_write(fd, data)

    with monkeypatch.context() as mp:
        mp.setattr(capture_wechat_qr.tempfile, "gettempdir", lambda: str(warmup_tmp))
        mp.setattr(capture_wechat_qr.os, "write", failing_os_write)
        with capture_wechat_qr._VisionAnalyzer(
            compiler_runner=failing_compile,
            exec_runner=lambda *_a, **_k: pytest.fail("must not execute"),
        ) as enospc_fallback:
            assert enospc_fallback._binary is None
            assert enospc_fallback._temp_dir is None
            with pytest.raises(OSError, match="No space left on device"):
                enospc_fallback.warmup()
    assert list(warmup_tmp.iterdir()) == []

    # (c) Transient TimeoutExpired in Vision analysis recovers on next poll;
    #     persistent TimeoutExpired -> unknown_login_state (vision_analysis_failed).
    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    login_win = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "微信",
            "window_number": 97,
            "is_onscreen": True,
            "width": 280,
            "height": 380,
        }
    ]
    decode_attempts = [0]

    def timeout_then_succeed(_path: Path) -> list[str]:
        decode_attempts[0] += 1
        if decode_attempts[0] == 1:
            raise subprocess.TimeoutExpired(["/usr/bin/swift", "-"], 30.0)
        return ["http://weixin.qq.com/x/RecoveredAfterTimeout"]

    out_ok = tmp_path / "vision-recovered.png"
    res_ok = capture_wechat_qr.capture_qr(
        output_path=out_ok,
        max_restarts=2,
        login_window_timeout=2.0,
        poll_interval=1.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=timeout_then_succeed,
        screen_text_reader=lambda _p: ["扫码登录"],
        restart_runner=lambda _pids: pytest.fail(
            "must not restart on transient timeout"
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_ok.status == "qr_ready"
    assert res_ok.restarts == 0
    assert out_ok.is_file()

    clock[0] = 0.0
    out_fail = tmp_path / "vision-always-timeout.png"
    res_timeout = capture_wechat_qr.capture_qr(
        output_path=out_fail,
        max_restarts=2,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=lambda _p: (_ for _ in ()).throw(
            subprocess.TimeoutExpired(["/usr/bin/swift", "-"], 30.0)
        ),
        screen_text_reader=lambda _p: ["扫码登录"],
        restart_runner=lambda _pids: pytest.fail("must not restart on vision failure"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_timeout.status == "unknown_login_state"
    assert res_timeout.reason == "vision_analysis_failed"
    assert res_timeout.restarts == 0
    assert not out_fail.exists()

    # (d) capture_qr with qr_decoder=None on darwin enters _VisionAnalyzer once.
    clock[0] = 0.0
    monkeypatch.setattr(capture_wechat_qr.sys, "platform", "darwin")
    analyzer_runs: list[str] = []

    class FakeAnalyzer:
        def __init__(self) -> None:
            self.calls = 0

        def __enter__(self):
            analyzer_runs.append("enter")
            return self

        def warmup(self) -> None:
            analyzer_runs.append("warmup")

        def analyze(self, _path: Path):
            self.calls += 1
            analyzer_runs.append(f"analyze-{self.calls}")
            if self.calls == 1:
                raise subprocess.TimeoutExpired(["vision_qr"], 30.0)
            return ["http://weixin.qq.com/x/PrecompileFlow12"], ["扫码登录"]

        def __exit__(self, *_args) -> None:
            analyzer_runs.append("exit")

    monkeypatch.setattr(capture_wechat_qr, "_VisionAnalyzer", FakeAnalyzer)
    out_flow = tmp_path / "vision-flow.png"
    res_flow = capture_wechat_qr.capture_qr(
        output_path=out_flow,
        max_restarts=1,
        login_window_timeout=2.0,
        poll_interval=1.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail("must not restart"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_flow.status == "qr_ready"
    assert res_flow.restarts == 0
    assert analyzer_runs == ["enter", "warmup", "analyze-1", "analyze-2", "exit"]


def test_capture_qr_compensates_one_time_vision_warmup_deadline(
    tmp_path: Path, skill_scripts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import capture_wechat_qr

    monkeypatch.setattr(capture_wechat_qr.sys, "platform", "darwin")
    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    login_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "微信",
        "window_number": 97,
        "is_onscreen": True,
        "width": 280,
        "height": 380,
    }
    sms_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "SMS",
        "window_number": 98,
        "is_onscreen": True,
        "width": 280,
        "height": 380,
    }

    # (a) Dots r4836164887: 18s warmup occurs BEFORE capturing any frame; if a
    #     security challenge appears during warmup, capture_qr never captures
    #     the pre-warmup frame and returns security_challenge cleanly.
    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    warmed_up = [False]
    warmup_calls = [0]

    class SecurityDuringWarmupAnalyzer:
        def __enter__(self):
            clock[0] += 1.0
            return self

        def warmup(self) -> None:
            warmup_calls[0] += 1
            clock[0] += 17.0
            warmed_up[0] = True

        def analyze(self, _path: Path):
            pytest.fail("must not analyze pre-warmup frame when SMS appeared")

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(
        capture_wechat_qr, "_VisionAnalyzer", SecurityDuringWarmupAnalyzer
    )
    out_sec = tmp_path / "warmup-sec.png"
    res_sec = capture_wechat_qr.capture_qr(
        output_path=out_sec,
        max_restarts=2,
        login_window_timeout=15.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: (
            [sms_win, login_win] if warmed_up[0] else [login_win]
        ),
        capture_runner=lambda *_a: pytest.fail(
            "must not capture pre-warmup frame"
        ),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail("must not restart on challenge"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_sec.status == "security_challenge"
    assert res_sec.output_path is None
    assert res_sec.restarts == 0
    assert warmup_calls[0] == 1
    assert not out_sec.exists()

    # (b) 18s warmup before first capture preserves full login_window_timeout;
    #     poll 1 captures fresh post-warmup frame (blurred) and poll 2 succeeds.
    clock[0] = 0.0
    warmup_calls[0] = 0
    analyze_calls = [0]
    capture_times: list[float] = []

    class WarmupRoutineAnalyzer:
        def __enter__(self):
            clock[0] += 1.0
            return self

        def warmup(self) -> None:
            warmup_calls[0] += 1
            clock[0] += 17.0

        def analyze(self, _path: Path):
            analyze_calls[0] += 1
            clock[0] += 0.15
            if analyze_calls[0] == 1:
                return [], ["为了你的账号安全，请重新登录。"]
            return ["http://weixin.qq.com/x/WarmupBudgetQr1"], ["扫码登录"]

        def __exit__(self, *_args) -> None:
            return None

    def record_capture(_wid: int, p: Path) -> None:
        capture_times.append(clock[0])
        p.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    monkeypatch.setattr(capture_wechat_qr, "_VisionAnalyzer", WarmupRoutineAnalyzer)
    out_a = tmp_path / "warmup-a.png"
    res_a = capture_wechat_qr.capture_qr(
        output_path=out_a,
        max_restarts=2,
        login_window_timeout=15.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [login_win],
        capture_runner=record_capture,
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail(
            "must not restart before login_window_timeout after warmup"
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_a.status == "qr_ready"
    assert res_a.qr_host == "weixin.qq.com"
    assert res_a.restarts == 0
    assert warmup_calls[0] == 1
    assert analyze_calls[0] == 2
    assert len(capture_times) == 2 and capture_times[0] == 18.0
    assert out_a.is_file()

    # (c) Post-warmup TimeoutExpired on call 1 still recovers on call 2 within budget.
    clock[0] = 0.0
    warmup_calls[0] = 0
    analyze_calls[0] = 0

    class WarmupTimeoutAnalyzer:
        def __enter__(self):
            clock[0] += 1.0
            return self

        def warmup(self) -> None:
            warmup_calls[0] += 1
            clock[0] += 17.0

        def analyze(self, _path: Path):
            analyze_calls[0] += 1
            clock[0] += 0.15
            if analyze_calls[0] == 1:
                raise subprocess.TimeoutExpired(["vision_qr"], 30.0)
            return ["http://weixin.qq.com/x/TimeoutWarmupQr2"], ["扫码登录"]

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(capture_wechat_qr, "_VisionAnalyzer", WarmupTimeoutAnalyzer)
    out_b = tmp_path / "warmup-b.png"
    res_b = capture_wechat_qr.capture_qr(
        output_path=out_b,
        max_restarts=2,
        login_window_timeout=15.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [login_win],
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail(
            "must not restart after compensated call-1 timeout"
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_b.status == "qr_ready"
    assert res_b.restarts == 0
    assert warmup_calls[0] == 1
    assert analyze_calls[0] == 2
    assert out_b.is_file()

    # (d) Warmup runs only once across polls and restarts; subsequent polls honor
    #     exact login_window_timeout.
    clock[0] = 0.0
    warmup_calls[0] = 0
    analyze_calls[0] = 0

    class PersistentBlurAnalyzer:
        def __enter__(self):
            clock[0] += 1.0
            return self

        def warmup(self) -> None:
            warmup_calls[0] += 1
            clock[0] += 17.0

        def analyze(self, _path: Path):
            analyze_calls[0] += 1
            clock[0] += 0.25
            return [], ["为了你的账号安全，请重新登录。"]

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(capture_wechat_qr, "_VisionAnalyzer", PersistentBlurAnalyzer)
    restarts: list[set[int]] = []
    res_c = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "warmup-c.png",
        max_restarts=1,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [login_win],
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda pids: restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_c.status == "qr_not_ready"
    assert res_c.restarts == 1
    assert len(restarts) == 1
    assert warmup_calls[0] == 1
    assert analyze_calls[0] == 4
    assert clock[0] == 20.0


def test_capture_qr_rechecks_windows_on_fallback_or_slow_analysis(
    tmp_path: Path, skill_scripts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import capture_wechat_qr

    monkeypatch.setattr(capture_wechat_qr.sys, "platform", "darwin")
    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    login_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "微信",
        "window_number": 97,
        "is_onscreen": True,
        "width": 280,
        "height": 380,
    }
    sms_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "SMS",
        "window_number": 98,
        "is_onscreen": True,
        "width": 280,
        "height": 380,
    }
    main_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "微信",
        "window_number": 99,
        "is_onscreen": True,
        "width": 900,
        "height": 680,
    }

    # (a) Fallback (_binary is None) + slow 18s analysis: window changes to SMS
    #     challenge during analyze(); must return security_challenge, never qr_ready.
    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    win_state = [[login_win]]

    class FallbackSlowSecurityAnalyzer:
        def __init__(self) -> None:
            self._binary = None

        def __enter__(self):
            return self

        def warmup(self) -> None:
            clock[0] += 1.0

        def analyze(self, _path: Path):
            clock[0] += 18.0
            win_state[0] = [sms_win, login_win]
            return ["http://weixin.qq.com/x/StaleFallbackQr1"], ["扫码登录"]

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(
        capture_wechat_qr, "_VisionAnalyzer", FallbackSlowSecurityAnalyzer
    )
    out_sec = tmp_path / "stale-fallback-sec.png"
    res_sec = capture_wechat_qr.capture_qr(
        output_path=out_sec,
        max_restarts=2,
        login_window_timeout=15.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: win_state[0],
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail("must not restart on challenge"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_sec.status == "security_challenge"
    assert res_sec.reason == "verification_dialog_ahead_of_login"
    assert res_sec.output_path is None
    assert res_sec.restarts == 0
    assert not out_sec.exists()

    # (b) Window vanishes during slow fallback analysis of blurred routine text ->
    #     returns qr_not_ready (window_changed_during_analysis) with 0 restarts.
    clock[0] = 0.0
    win_state[0] = [login_win]

    class FallbackVanishAnalyzer:
        def __init__(self) -> None:
            self._binary = None

        def __enter__(self):
            return self

        def warmup(self) -> None:
            clock[0] += 0.5

        def analyze(self, _path: Path):
            clock[0] += 2.0
            win_state[0] = []
            return [], ["为了你的账号安全，请重新登录。"]

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(capture_wechat_qr, "_VisionAnalyzer", FallbackVanishAnalyzer)
    res_vanish = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "stale-vanish.png",
        max_restarts=2,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: win_state[0],
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail(
            "must not restart on stale vanished login frame"
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_vanish.status == "qr_not_ready"
    assert res_vanish.reason == "window_changed_during_analysis"
    assert res_vanish.restarts == 0

    # (c) Window transitions to main window during slow analysis -> already_logged_in.
    clock[0] = 0.0
    win_state[0] = [login_win]

    class SlowMainAnalyzer:
        def __init__(self) -> None:
            self._binary = Path("/tmp/fake_bin")

        def __enter__(self):
            return self

        def warmup(self) -> None:
            clock[0] += 0.5

        def analyze(self, _path: Path):
            clock[0] += 1.5
            win_state[0] = [main_win]
            return ["http://weixin.qq.com/x/StaleQrBeforeMain"], ["扫码登录"]

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(capture_wechat_qr, "_VisionAnalyzer", SlowMainAnalyzer)
    out_main = tmp_path / "stale-main.png"
    res_main = capture_wechat_qr.capture_qr(
        output_path=out_main,
        max_restarts=2,
        login_window_timeout=5.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: win_state[0],
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail("must not restart logged-in"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_main.status == "already_logged_in"
    assert res_main.output_path is None
    assert res_main.restarts == 0
    assert not out_main.exists()

    # (d) Dots PRR_kwDOS8d1xc8AAAABc57NWw: same window_number=22 stays on screen,
    #     poll 1 takes 18.0s (> MAX_FRAME_ANALYSIS_AGE=5.0) returning a valid QR
    #     (rejected as stale), poll 2 takes 0.2s seeing 安全验证 -> security_challenge.
    assert capture_wechat_qr.MAX_FRAME_ANALYSIS_AGE == 5.0
    clock[0] = 0.0
    win_22 = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "微信",
            "window_number": 22,
            "is_onscreen": True,
            "width": 280,
            "height": 380,
        }
    ]
    poll_calls = [0]

    class SameWindowContentChangedAnalyzer:
        def __init__(self) -> None:
            self._binary = Path("/tmp/fake_bin")

        def __enter__(self):
            return self

        def warmup(self) -> None:
            clock[0] += 0.1

        def analyze(self, _path: Path):
            poll_calls[0] += 1
            if poll_calls[0] == 1:
                clock[0] += 18.0
                return ["http://weixin.qq.com/x/StaleSameWindow22"], ["扫码登录"]
            clock[0] += 0.2
            return [], ["安全验证 请拖动滑块"]

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(
        capture_wechat_qr, "_VisionAnalyzer", SameWindowContentChangedAnalyzer
    )
    out_22 = tmp_path / "stale-same-wid22.png"
    res_22 = capture_wechat_qr.capture_qr(
        output_path=out_22,
        max_restarts=2,
        login_window_timeout=20.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: win_22,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail("must not restart on stale/challenge"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_22.status == "security_challenge"
    assert res_22.window_id == 22
    assert res_22.output_path is None
    assert res_22.restarts == 0
    assert poll_calls[0] == 2
    assert not out_22.exists()

    # (e) Persistent >5s analysis of blurred routine text never restarts and fails
    #     closed as qr_not_ready (analysis_frame_stale, 0 restarts).
    clock[0] = 0.0

    class PersistentSlowBlurAnalyzer:
        def __init__(self) -> None:
            self._binary = Path("/tmp/fake_bin")

        def __enter__(self):
            return self

        def warmup(self) -> None:
            clock[0] += 0.1

        def analyze(self, _path: Path):
            clock[0] += 6.0
            return [], ["为了你的账号安全，请重新登录。"]

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(
        capture_wechat_qr, "_VisionAnalyzer", PersistentSlowBlurAnalyzer
    )
    out_slow_blur = tmp_path / "slow-blur.png"
    res_slow_blur = capture_wechat_qr.capture_qr(
        output_path=out_slow_blur,
        max_restarts=2,
        login_window_timeout=5.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: win_22,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail(
            "must not restart from stale >5s routine frame"
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_slow_blur.status == "qr_not_ready"
    assert res_slow_blur.reason == "analysis_frame_stale"
    assert res_slow_blur.restarts == 0
    assert not out_slow_blur.exists()


def test_capture_qr_handles_vision_setup_and_warmup_errors(
    tmp_path: Path, skill_scripts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import errno

    import capture_wechat_qr

    monkeypatch.setattr(capture_wechat_qr.sys, "platform", "darwin")
    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    login_win = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "微信",
            "window_number": 97,
            "is_onscreen": True,
            "width": 280,
            "height": 380,
        }
    ]
    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    # (a) Persistent OSError(ENOSPC) inside _VisionAnalyzer.__enter__ fails closed
    #     as unknown_login_state (vision_analysis_failed, 0 restarts) without crash.
    class EnospcEnterAnalyzer:
        def __enter__(self):
            raise OSError(errno.ENOSPC, "No space left on device")

        def warmup(self) -> None:
            pytest.fail("must not reach warmup when __enter__ fails")

        def analyze(self, _path: Path):
            pytest.fail("must not analyze when setup failed")

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(capture_wechat_qr, "_VisionAnalyzer", EnospcEnterAnalyzer)
    out_enter = tmp_path / "enospc-enter.png"
    res_enter = capture_wechat_qr.capture_qr(
        output_path=out_enter,
        max_restarts=2,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda *_a: pytest.fail("must not capture on failed setup"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail("must not restart on vision failure"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_enter.status == "unknown_login_state"
    assert res_enter.reason == "vision_analysis_failed"
    assert res_enter.restarts == 0
    assert res_enter.output_path is None
    assert not out_enter.exists()

    # (b) Persistent OSError(ENOSPC) inside _VisionAnalyzer.warmup() fails closed
    #     as unknown_login_state (vision_analysis_failed, 0 restarts) without crash.
    clock[0] = 0.0
    enter_count = [0]

    class EnospcWarmupAnalyzer:
        def __enter__(self):
            enter_count[0] += 1
            return self

        def warmup(self) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        def analyze(self, _path: Path):
            pytest.fail("must not analyze when warmup failed")

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(capture_wechat_qr, "_VisionAnalyzer", EnospcWarmupAnalyzer)
    out_warmup = tmp_path / "enospc-warmup.png"
    res_warmup = capture_wechat_qr.capture_qr(
        output_path=out_warmup,
        max_restarts=2,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda *_a: pytest.fail("must not capture on failed warmup"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail("must not restart on vision failure"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_warmup.status == "unknown_login_state"
    assert res_warmup.reason == "vision_analysis_failed"
    assert res_warmup.restarts == 0
    assert res_warmup.output_path is None
    assert enter_count[0] == 1
    assert not out_warmup.exists()

    # (c) Transient warmup TimeoutExpired on poll 1 recovers on poll 2 without
    #     re-entering _VisionAnalyzer.
    clock[0] = 0.0
    enter_count[0] = 0
    warmup_tries = [0]

    class TransientWarmupAnalyzer:
        def __init__(self) -> None:
            self._binary = Path("/tmp/fake_bin")

        def __enter__(self):
            enter_count[0] += 1
            return self

        def warmup(self) -> None:
            warmup_tries[0] += 1
            if warmup_tries[0] == 1:
                clock[0] += 5.0
                raise subprocess.TimeoutExpired(["vision_qr"], 30.0)
            clock[0] += 0.2

        def analyze(self, _path: Path):
            clock[0] += 0.1
            return ["http://weixin.qq.com/x/WarmupRetryQr1"], ["扫码登录"]

        def __exit__(self, *_args) -> None:
            return None

    monkeypatch.setattr(capture_wechat_qr, "_VisionAnalyzer", TransientWarmupAnalyzer)
    out_retry = tmp_path / "warmup-retry.png"
    res_retry = capture_wechat_qr.capture_qr(
        output_path=out_retry,
        max_restarts=2,
        login_window_timeout=2.0,
        poll_interval=0.5,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=None,
        screen_text_reader=None,
        restart_runner=lambda _pids: pytest.fail("must not restart"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_retry.status == "qr_ready"
    assert res_retry.restarts == 0
    assert enter_count[0] == 1
    assert warmup_tries[0] == 2
    assert out_retry.is_file()


def test_warmup_png_meets_macos_vision_minimum_dimensions(skill_scripts) -> None:
    import capture_wechat_qr
    import deliver_qr

    raw = capture_wechat_qr._MINIMAL_WARMUP_PNG
    assert isinstance(raw, bytes)
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")

    # Parse PNG chunks strictly (IHDR, IDAT, IEND with valid CRC32).
    offset = 8
    chunks: list[tuple[bytes, bytes]] = []
    while offset < len(raw):
        assert offset + 12 <= len(raw)
        length = struct.unpack(">I", raw[offset : offset + 4])[0]
        ctype = raw[offset + 4 : offset + 8]
        cdata = raw[offset + 8 : offset + 8 + length]
        crc_actual = struct.unpack(
            ">I", raw[offset + 8 + length : offset + 12 + length]
        )[0]
        assert len(cdata) == length
        assert (zlib.crc32(ctype + cdata) & 0xFFFFFFFF) == crc_actual
        chunks.append((ctype, cdata))
        offset += 12 + length
    assert offset == len(raw)
    assert chunks[0][0] == b"IHDR"
    assert chunks[-1][0] == b"IEND"

    width, height, bit_depth, color_type, comp, filt, interlace = struct.unpack(
        ">IIBBBBB", chunks[0][1]
    )
    # macOS Vision rejects images <= 2px in either dimension with Code=13.
    assert width >= 32
    assert height >= 32
    assert bit_depth == 8
    assert color_type == 2
    assert (comp, filt, interlace) == (0, 0, 0)

    idat_bytes = b"".join(data for ctype, data in chunks if ctype == b"IDAT")
    decompressed = zlib.decompress(idat_bytes)
    assert len(decompressed) == height * (1 + width * 3)

    # Also accepted by deliver_qr's strict PNG structural validator.
    deliver_qr._validate_png_bytes(raw)


def test_capture_qr_stages_non_dotfile_in_private_0700_subdir_and_cleans_up(
    tmp_path: Path,
    skill_scripts,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import capture_wechat_qr

    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    login_win = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "微信",
            "window_number": 99,
            "is_onscreen": True,
            "width": 280,
            "height": 380,
        }
    ]

    # (a) qr_ready: non-dot filename inside a 0700 child dir of target_path.parent;
    #     final target hardened to 0600 even if screencapture wrote 0644; dir removed.
    ok_dir = tmp_path / "stage_ok"
    ok_dir.mkdir(mode=0o700)
    out_ok = ok_dir / "qr.png"
    seen_stages: list[tuple[Path, int]] = []

    def capture_inspect_ok(_wid: int, stage: Path) -> None:
        assert not stage.name.startswith(".")
        assert stage.parent != ok_dir
        assert stage.parent.parent == ok_dir
        dir_mode = stat.S_IMODE(stage.parent.stat().st_mode)
        assert dir_mode == 0o700
        seen_stages.append((stage, dir_mode))
        stage.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")
        stage.chmod(0o644)

    res_ok = capture_wechat_qr.capture_qr(
        output_path=out_ok,
        max_restarts=0,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=capture_inspect_ok,
        qr_decoder=lambda _p: ["http://weixin.qq.com/x/ValidStageDir12345"],
        screen_text_reader=lambda _p: ["扫码登录"],
        restart_runner=lambda _pids: pytest.fail("must not restart"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_ok.status == "qr_ready"
    assert len(seen_stages) == 1
    assert not seen_stages[0][0].parent.exists()
    assert list(ok_dir.iterdir()) == [out_ok]
    assert stat.S_IMODE(out_ok.stat().st_mode) == 0o600

    # (b) Capture failures, failed quick relogin, challenges, and interruption
    #     all clean up the private stage dir completely.
    for label, setup in (
        ("capture_unavailable", "unavailable"),
        ("quick_relogin", "quick"),
        ("security_challenge", "challenge"),
        ("keyboard_interrupt", "interrupt"),
    ):
        case_dir = tmp_path / f"stage_{label}"
        case_dir.mkdir(mode=0o700)
        out_case = case_dir / "qr.png"
        case_stage_dirs: list[Path] = []
        actions: list[str] = []
        started_at = fake_monotonic()

        def fail_quick_action(action: str, _wid: int, _pids: set[int]) -> bool:
            actions.append(action)
            return False

        def case_capture(_wid: int, stage: Path, mode: str = setup) -> None:
            assert not stage.name.startswith(".")
            assert stage.parent.parent == case_dir
            assert stat.S_IMODE(stage.parent.stat().st_mode) == 0o700
            case_stage_dirs.append(stage.parent)
            if mode == "unavailable":
                raise capture_wechat_qr.CaptureFrameUnavailable("no frame")
            if mode == "interrupt":
                stage.write_bytes(b"\x89PNG\r\n\x1a\npartial")
                raise KeyboardInterrupt("simulated ctrl-c")
            stage.write_bytes(b"\x89PNG\r\n\x1a\nfake-png")
            stage.chmod(0o644)

        ocr_map = {
            "unavailable": [],
            "quick": ["进入微信", "切换账号"],
            "challenge": ["安全验证"],
            "interrupt": [],
        }

        expected_outcomes = {
            "unavailable": ("qr_not_ready", "capture_frame_unavailable"),
            "quick": ("qr_not_ready", "quick_relogin_incomplete"),
            "challenge": ("security_challenge", "security_challenge_detected"),
        }

        if setup == "interrupt":
            with pytest.raises(KeyboardInterrupt):
                capture_wechat_qr.capture_qr(
                    output_path=out_case,
                    max_restarts=0,
                    login_window_timeout=0.0,
                    ps_runner=ps,
                    screen_capture_preflight=lambda: True,
                    window_list_provider=lambda: login_win,
                    capture_runner=case_capture,
                    qr_decoder=lambda _p: [],
                    screen_text_reader=lambda _p: [],
                    restart_runner=lambda _pids: pytest.fail("must not restart"),
                    monotonic=fake_monotonic,
                    sleep=fake_sleep,
                )
        else:
            res_case = capture_wechat_qr.capture_qr(
                output_path=out_case,
                max_restarts=2 if setup == "quick" else 0,
                login_window_timeout=2.0 if setup == "quick" else 0.0,
                ps_runner=ps,
                screen_capture_preflight=lambda: True,
                window_list_provider=lambda: login_win,
                capture_runner=case_capture,
                qr_decoder=lambda _p: [],
                screen_text_reader=lambda _p, lines=ocr_map[setup]: lines,
                restart_runner=lambda _pids: pytest.fail("must not restart"),
                quick_relogin_runner=fail_quick_action,
                monotonic=fake_monotonic,
                sleep=fake_sleep,
            )
            exp_status, exp_reason = expected_outcomes[setup]
            assert res_case.status == exp_status
            assert res_case.reason == exp_reason
            assert res_case.restarts == 0
            assert res_case.output_path is None

        if setup == "quick":
            assert actions == ["enter_wechat", "switch_to_qr"]
            assert len(case_stage_dirs) >= 3
            assert fake_monotonic() - started_at == 2.0
        else:
            assert len(case_stage_dirs) == 1
        assert all(not path.exists() for path in case_stage_dirs)
        assert list(case_dir.iterdir()) == []

    # (c) Denied stage cleanup after a frame is produced must NOT be swallowed:
    #     security_challenge and timeout paths stop immediately with sanitized
    #     cleanup_failed, preserve private 0600/0700 permissions, and never deliver.
    real_unlink = Path.unlink
    for label, ocr_lines, timeout_s in (
        ("deny_on_security", ["安全验证"], 5.0),
        ("deny_on_timeout", ["为了你的账号安全，请重新登录。"], 1.0),
    ):
        clock[0] = 0.0
        deny_dir = tmp_path / label
        deny_dir.mkdir(mode=0o700)
        out_deny = deny_dir / "qr.png"
        staged_frames: list[Path] = []
        capture_calls = [0]

        def write_0644_frame(_wid: int, stage: Path) -> None:
            capture_calls[0] += 1
            staged_frames.append(stage)
            stage.write_bytes(b"\x89PNG\r\n\x1a\nsecret-qr-frame")
            stage.chmod(0o644)

        def deny_stage_unlink(self: Path, *args, **kwargs):
            if staged_frames and self == staged_frames[-1]:
                raise PermissionError(f"ACL denied for {self}")
            return real_unlink(self, *args, **kwargs)

        with monkeypatch.context() as mp:
            mp.setattr(Path, "unlink", deny_stage_unlink)
            res_deny = capture_wechat_qr.capture_qr(
                output_path=out_deny,
                max_restarts=2,
                login_window_timeout=timeout_s,
                poll_interval=0.5,
                ps_runner=ps,
                screen_capture_preflight=lambda: True,
                window_list_provider=lambda: login_win,
                capture_runner=write_0644_frame,
                qr_decoder=lambda _p: [],
                screen_text_reader=lambda _p, lines=ocr_lines: lines,
                restart_runner=lambda _pids: pytest.fail("must not restart on error"),
                monotonic=fake_monotonic,
                sleep=fake_sleep,
            )

        assert res_deny.status == "cleanup_failed"
        assert res_deny.reason == "stage_cleanup_failed"
        assert res_deny.output_path is None
        assert res_deny.qr_verified is False
        assert res_deny.restarts == 0
        assert capture_calls[0] == 1
        assert str(deny_dir) not in json.dumps(asdict(res_deny))
        assert not out_deny.exists()
        assert len(staged_frames) == 1
        stranded = staged_frames[0]
        assert stranded.is_file()
        assert stat.S_IMODE(stranded.stat().st_mode) == 0o600
        assert stat.S_IMODE(stranded.parent.stat().st_mode) == 0o700
        shutil.rmtree(stranded.parent)

    # (d) Cancellation (KeyboardInterrupt) after writing a 0644 frame when unlink
    #     also fails must surface _StageCleanupError and harden frame to 0600.
    kb_deny_dir = tmp_path / "deny_on_interrupt"
    kb_deny_dir.mkdir(mode=0o700)
    out_kb = kb_deny_dir / "qr.png"
    kb_frames: list[Path] = []

    def interrupt_after_write(_wid: int, stage: Path) -> None:
        kb_frames.append(stage)
        stage.write_bytes(b"\x89PNG\r\n\x1a\nsecret-partial-frame")
        stage.chmod(0o644)
        raise KeyboardInterrupt("simulated cancel")

    def deny_kb_unlink(self: Path, *args, **kwargs):
        if kb_frames and self == kb_frames[-1]:
            raise PermissionError(f"ACL denied for {self}")
        return real_unlink(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "unlink", deny_kb_unlink)
        with pytest.raises(capture_wechat_qr._StageCleanupError) as exc_info:
            capture_wechat_qr.capture_qr(
                output_path=out_kb,
                max_restarts=0,
                login_window_timeout=0.0,
                ps_runner=ps,
                screen_capture_preflight=lambda: True,
                window_list_provider=lambda: login_win,
                capture_runner=interrupt_after_write,
                qr_decoder=lambda _p: [],
                screen_text_reader=lambda _p: [],
                restart_runner=lambda _pids: pytest.fail("must not restart"),
                monotonic=fake_monotonic,
                sleep=fake_sleep,
            )
    assert str(exc_info.value) == "stage_cleanup_failed"
    assert not out_kb.exists()
    assert len(kb_frames) == 1
    assert kb_frames[0].is_file()
    assert stat.S_IMODE(kb_frames[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(kb_frames[0].parent.stat().st_mode) == 0o700
    shutil.rmtree(kb_frames[0].parent)

    # (e) Directory removal failure on qr_ready must NOT overwrite or delete a
    #     pre-existing --output sentinel file, must clean up any promote temp file,
    #     and must surface sanitized cleanup_failed with output_path=None.
    rm_dir = tmp_path / "deny_on_rmdir"
    rm_dir.mkdir(mode=0o700)
    out_rm = rm_dir / "qr.png"
    sentinel_bytes = b"existing-caller-output-sentinel-do-not-clobber"
    out_rm.write_bytes(sentinel_bytes)
    out_rm.chmod(0o600)
    rm_stage_dirs: list[Path] = []
    real_rmtree = capture_wechat_qr.shutil.rmtree

    def write_ok_frame(_wid: int, stage: Path) -> None:
        rm_stage_dirs.append(stage.parent)
        stage.write_bytes(b"\x89PNG\r\n\x1a\nvalid-qr")
        stage.chmod(0o644)

    def failing_rmtree(path, *args, **kwargs):
        if rm_stage_dirs and Path(path) == rm_stage_dirs[-1]:
            raise PermissionError("simulated rmtree failure")
        return real_rmtree(path, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(capture_wechat_qr.shutil, "rmtree", failing_rmtree)
        res_rm = capture_wechat_qr.capture_qr(
            output_path=out_rm,
            max_restarts=0,
            login_window_timeout=0.0,
            ps_runner=ps,
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda: login_win,
            capture_runner=write_ok_frame,
            qr_decoder=lambda _p: ["http://weixin.qq.com/x/ValidStageDir12345"],
            screen_text_reader=lambda _p: ["扫码登录"],
            restart_runner=lambda _pids: pytest.fail("must not restart"),
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
    assert res_rm.status == "cleanup_failed"
    assert res_rm.reason == "stage_cleanup_failed"
    assert res_rm.output_path is None
    assert res_rm.qr_verified is False
    assert out_rm.is_file()
    assert out_rm.read_bytes() == sentinel_bytes
    assert len(rm_stage_dirs) == 1
    assert sorted(p.name for p in rm_dir.iterdir()) == sorted(
        [out_rm.name, rm_stage_dirs[0].name]
    )
    real_rmtree(rm_stage_dirs[0])

    # (f) Final os.replace failure + denied promotion-file unlink (e.g. read-only
    #     filesystem after staging cleanup) routes through sanitized cleanup_failed
    #     in CLI main() (exit code 1, no private path leaked, sentinel preserved).
    ro_dir = tmp_path / "deny_final_replace_and_promote_unlink"
    ro_dir.mkdir(mode=0o700)
    out_ro = ro_dir / "qr.png"
    ro_sentinel = b"existing-caller-sentinel-ro-bytes"
    out_ro.write_bytes(ro_sentinel)
    out_ro.chmod(0o600)
    real_os_replace = capture_wechat_qr.os.replace
    ro_promotes: list[Path] = []

    def failing_final_replace(src, dst):
        src_p, dst_p = Path(src), Path(dst)
        if dst_p == out_ro:
            ro_promotes.append(src_p)
            raise PermissionError(f"read-only filesystem replacing {dst_p}")
        return real_os_replace(src, dst)

    def deny_ro_promote_unlink(self: Path, *args, **kwargs):
        if ro_promotes and self == ro_promotes[-1]:
            raise PermissionError(f"read-only filesystem unlinking {self}")
        return real_unlink(self, *args, **kwargs)

    real_capture_qr = capture_wechat_qr.capture_qr

    def wired_capture_qr(**kwargs):
        kwargs.update(
            ps_runner=ps,
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda: login_win,
            capture_runner=lambda _wid, stage: (
                stage.write_bytes(b"\x89PNG\r\n\x1a\nverified-qr"),
                stage.chmod(0o644),
            ),
            qr_decoder=lambda _p: ["http://weixin.qq.com/x/ValidStageDir12345"],
            screen_text_reader=lambda _p: ["扫码登录"],
            restart_runner=lambda _pids: pytest.fail("must not restart"),
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
        return real_capture_qr(**kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(capture_wechat_qr.os, "replace", failing_final_replace)
        mp.setattr(Path, "unlink", deny_ro_promote_unlink)
        mp.setattr(capture_wechat_qr, "capture_qr", wired_capture_qr)
        ro_rc = capture_wechat_qr.main(
            [
                "capture",
                "--output",
                str(out_ro),
                "--max-restarts",
                "0",
                "--timeout",
                "0",
            ]
        )
    ro_json_text = capsys.readouterr().out
    ro_out = json.loads(ro_json_text)
    assert ro_rc == 1
    assert ro_out["status"] == "cleanup_failed"
    assert ro_out["reason"] == "stage_cleanup_failed"
    assert ro_out["output_path"] is None
    assert ro_out["qr_verified"] is False
    assert str(ro_dir) not in ro_json_text
    assert out_ro.is_file() and out_ro.read_bytes() == ro_sentinel
    assert len(ro_promotes) == 1
    assert ro_promotes[0].is_file()
    assert stat.S_IMODE(ro_promotes[0].stat().st_mode) == 0o600
    real_unlink(ro_promotes[0])

    # (g) Stage rmtree failure + denied promotion-file unlink keeps sentinel intact,
    #     preserves 0600 on stranded promote file, and surfaces cleanup_failed.
    both_dir = tmp_path / "deny_rmtree_and_promote_unlink"
    both_dir.mkdir(mode=0o700)
    out_both = both_dir / "qr.png"
    both_sentinel = b"existing-caller-sentinel-both-bytes"
    out_both.write_bytes(both_sentinel)
    out_both.chmod(0o600)
    both_stage_dirs: list[Path] = []
    both_promotes: list[Path] = []

    def track_both_replace(src, dst):
        dst_p = Path(dst)
        if dst_p.parent == both_dir and dst_p.name.startswith("wechat-qr-promote-"):
            both_promotes.append(dst_p)
        return real_os_replace(src, dst)

    def fail_both_rmtree(path, *args, **kwargs):
        if both_stage_dirs and Path(path) == both_stage_dirs[-1]:
            raise PermissionError("simulated rmtree failure")
        return real_rmtree(path, *args, **kwargs)

    def fail_both_promote_unlink(self: Path, *args, **kwargs):
        if both_promotes and self == both_promotes[-1]:
            raise PermissionError(f"cannot unlink {self}")
        return real_unlink(self, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(capture_wechat_qr.os, "replace", track_both_replace)
        mp.setattr(capture_wechat_qr.shutil, "rmtree", fail_both_rmtree)
        mp.setattr(Path, "unlink", fail_both_promote_unlink)
        res_both = capture_wechat_qr.capture_qr(
            output_path=out_both,
            max_restarts=0,
            login_window_timeout=0.0,
            ps_runner=ps,
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda: login_win,
            capture_runner=lambda _wid, stage: (
                both_stage_dirs.append(stage.parent),
                stage.write_bytes(b"\x89PNG\r\n\x1a\nverified-qr"),
                stage.chmod(0o644),
            ),
            qr_decoder=lambda _p: ["http://weixin.qq.com/x/ValidStageDir12345"],
            screen_text_reader=lambda _p: ["扫码登录"],
            restart_runner=lambda _pids: pytest.fail("must not restart"),
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
    assert res_both.status == "cleanup_failed"
    assert res_both.reason == "stage_cleanup_failed"
    assert res_both.output_path is None
    assert res_both.qr_verified is False
    assert str(both_dir) not in json.dumps(asdict(res_both))
    assert out_both.is_file() and out_both.read_bytes() == both_sentinel
    assert len(both_promotes) == 1
    assert both_promotes[0].is_file()
    assert stat.S_IMODE(both_promotes[0].stat().st_mode) == 0o600
    real_unlink(both_promotes[0])
    real_rmtree(both_stage_dirs[0])


def test_capture_qr_refresh_forces_bounded_restart_without_bypassing_guards(
    tmp_path: Path,
    skill_scripts,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import capture_wechat_qr

    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    ps_running = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    login_win = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "微信",
            "window_number": 91,
            "is_onscreen": True,
            "width": 280,
            "height": 380,
        }
    ]
    main_win = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "微信",
            "window_number": 92,
            "is_onscreen": True,
            "width": 900,
            "height": 680,
        }
    ]
    sms_win = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "SMS",
            "window_number": 93,
            "is_onscreen": True,
            "width": 280,
            "height": 380,
        }
    ]

    # (a) refresh=True with max_restarts=0 fails closed with ValueError.
    with pytest.raises(ValueError, match="refresh"):
        capture_wechat_qr.capture_qr(
            output_path=tmp_path / "bad-refresh.png",
            max_restarts=0,
            refresh=True,
            ps_runner=ps_running,
            screen_capture_preflight=lambda: pytest.fail("must validate before probe"),
        )
    rc_bad = capture_wechat_qr.main(
        [
            "capture",
            "--refresh",
            "--max-restarts",
            "0",
            "--output",
            str(tmp_path / "x.png"),
        ]
    )
    assert rc_bad == 1
    out_bad = json.loads(capsys.readouterr().out)
    assert out_bad["status"] == "invalid_input"

    # (b) Already logged in returns already_logged_in with 0 restarts.
    res_main = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "main.png",
        max_restarts=2,
        refresh=True,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: main_win,
        capture_runner=lambda *_a: pytest.fail("must not capture logged-in window"),
        qr_decoder=lambda _p: pytest.fail("must not decode"),
        restart_runner=lambda _pids: pytest.fail("must not restart logged-in WeChat"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_main.status == "already_logged_in"
    assert res_main.restarts == 0

    # (c) Security challenge dialog ahead of login or challenge OCR -> 0 restarts.
    res_sms = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "sms.png",
        max_restarts=2,
        refresh=True,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: sms_win + login_win,
        capture_runner=lambda *_a: pytest.fail("must stop before capture"),
        qr_decoder=lambda _p: pytest.fail("must stop before decode"),
        restart_runner=lambda _pids: pytest.fail("must not restart on security dialog"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_sms.status == "security_challenge"
    assert res_sms.restarts == 0

    res_ocr_sec = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "ocr-sec.png",
        max_restarts=2,
        refresh=True,
        login_window_timeout=5.0,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nchallenge"),
        qr_decoder=lambda _p: ["http://weixin.qq.com/x/OldToken123456"],
        screen_text_reader=lambda _p: ["安全验证 请拖动滑块"],
        restart_runner=lambda _pids: pytest.fail("must not restart on challenge OCR"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_ocr_sec.status == "security_challenge"
    assert res_ocr_sec.restarts == 0

    # (d) Switching from L1 in refresh mode produces a fresh QR without a restart.
    switched = False
    actions = []

    def switch_from_l1(action: str, _wid: int, _pids: set[int]) -> bool:
        nonlocal switched
        actions.append(action)
        switched = action == "switch_to_qr"
        return switched

    res_l1 = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "l1.png",
        max_restarts=2,
        refresh=True,
        login_window_timeout=5.0,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nl1"),
        qr_decoder=lambda _p: (
            ["http://weixin.qq.com/x/FreshSwitchedToken123"] if switched else []
        ),
        screen_text_reader=lambda _p: (
            ["扫码登录"] if switched else ["进入微信", "切换账号", "仅传输文件"]
        ),
        quick_relogin_runner=switch_from_l1,
        restart_runner=lambda _pids: pytest.fail("must not restart on L1 prompt"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_l1.status == "qr_ready"
    assert res_l1.qr_verified is True
    assert actions == ["enter_wechat", "switch_to_qr"]
    assert res_l1.restarts == 0

    # (e) Unrecognized screen stops with unknown_login_state and 0 restarts.
    res_unk = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "unk.png",
        max_restarts=2,
        refresh=True,
        login_window_timeout=0.0,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nunk"),
        qr_decoder=lambda _p: [],
        screen_text_reader=lambda _p: ["Unexpected Modal"],
        restart_runner=lambda _pids: pytest.fail("must not restart unknown screen"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_unk.status == "unknown_login_state"
    assert res_unk.restarts == 0

    # (f) Stale crisp L2 QR triggers immediate single restart (without waiting out
    #     login_window_timeout) and publishes only the post-restart fresh QR.
    clock[0] = 0.0
    restarts: list[set[int]] = []
    cap_round = [0]
    out_fresh = tmp_path / "refreshed.png"
    stale_bytes = b"\x89PNG\r\n\x1a\nstale-expired-qr"
    fresh_bytes = b"\x89PNG\r\n\x1a\nbrand-new-qr-after-restart"

    def capture_stale_then_fresh(_wid: int, p: Path) -> None:
        cap_round[0] += 1
        p.write_bytes(stale_bytes if cap_round[0] == 1 else fresh_bytes)

    def decode_stale_then_fresh(_p: Path) -> list[str]:
        return (
            ["http://weixin.qq.com/x/OldExpiredToken12345"]
            if cap_round[0] == 1
            else ["http://weixin.qq.com/x/FreshServerToken9876"]
        )

    res_fresh = capture_wechat_qr.capture_qr(
        output_path=out_fresh,
        max_restarts=2,
        refresh=True,
        login_window_timeout=15.0,
        poll_interval=1.0,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=capture_stale_then_fresh,
        qr_decoder=decode_stale_then_fresh,
        screen_text_reader=lambda _p: ["扫码登录", "仅传输文件"],
        restart_runner=lambda pids: restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_fresh.status == "qr_ready"
    assert res_fresh.restarts == 1
    assert res_fresh.qr_host == "weixin.qq.com"
    assert restarts == [{101}]
    assert cap_round[0] == 2
    assert clock[0] == 0.0
    assert out_fresh.read_bytes() == fresh_bytes

    # (g) Cold-start (WeChat not running at entry) with refresh=True captures fresh
    #     QR directly without a redundant restart.
    ps_calls = [0]

    def ps_cold_then_running(argv, **_kwargs):
        ps_calls[0] += 1
        rows = (
            ""
            if ps_calls[0] == 1
            else f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"
        )
        return subprocess.CompletedProcess(argv, 0, stdout=rows.encode())

    out_cold = tmp_path / "cold-refresh.png"
    res_cold = capture_wechat_qr.capture_qr(
        output_path=out_cold,
        max_restarts=2,
        refresh=True,
        login_window_timeout=5.0,
        poll_interval=0.5,
        ps_runner=ps_cold_then_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(fresh_bytes),
        qr_decoder=lambda _p: ["http://weixin.qq.com/x/ColdStartFresh123456"],
        screen_text_reader=lambda _p: ["扫码登录"],
        restart_runner=lambda _pids: pytest.fail("cold start needs no extra restart"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_cold.status == "qr_ready"
    assert res_cold.restarts == 0
    assert out_cold.read_bytes() == fresh_bytes

    # (h) Old QR persists unchanged after refresh restart -> fails closed without
    #     delivering stale QR or doing a second restart (even with max_restarts=2).
    clock[0] = 0.0
    unchanged_restarts: list[set[int]] = []
    out_same = tmp_path / "unchanged-after-refresh.png"
    res_same = capture_wechat_qr.capture_qr(
        output_path=out_same,
        max_restarts=2,
        refresh=True,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(stale_bytes),
        qr_decoder=lambda _p: ["http://weixin.qq.com/x/OldExpiredToken12345"],
        screen_text_reader=lambda _p: ["扫码登录", "仅传输文件"],
        restart_runner=lambda pids: unchanged_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_same.status == "qr_not_ready"
    assert res_same.reason == "qr_unchanged_after_refresh"
    assert res_same.restarts == 1
    assert res_same.output_path is None
    assert unchanged_restarts == [{101}]
    assert not out_same.exists()
    assert "OldExpiredToken12345" not in json.dumps(asdict(res_same))

    # (i) Post-refresh sees stale QR on first poll then brand-new QR before deadline
    #     -> skips stale QR and delivers only the new QR (restarts=1).
    clock[0] = 0.0
    transition_restarts: list[set[int]] = []
    transition_caps = [0]
    out_trans = tmp_path / "stale-then-fresh-after-refresh.png"

    def cap_transition(_wid: int, p: Path) -> None:
        transition_caps[0] += 1
        p.write_bytes(fresh_bytes if transition_caps[0] >= 3 else stale_bytes)

    def decode_transition(_p: Path) -> list[str]:
        if transition_caps[0] < 3:
            return ["http://weixin.qq.com/x/OldExpiredToken12345"]
        return ["http://weixin.qq.com/x/BrandNewAfterDelay99"]

    res_trans = capture_wechat_qr.capture_qr(
        output_path=out_trans,
        max_restarts=2,
        refresh=True,
        login_window_timeout=2.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=cap_transition,
        qr_decoder=decode_transition,
        screen_text_reader=lambda _p: ["扫码登录", "仅传输文件"],
        restart_runner=lambda pids: transition_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_trans.status == "qr_ready"
    assert res_trans.restarts == 1
    assert res_trans.qr_host == "weixin.qq.com"
    assert transition_restarts == [{101}]
    assert transition_caps[0] == 3
    assert out_trans.read_bytes() == fresh_bytes

    # (j) After one refresh restart (with decoded baseline QR), persistent routine
    #     login text without QR must stop at deadline with 0 extra restarts
    #     (total restarts=1 even if max_restarts=2).
    clock[0] = 0.0
    text_only_restarts: list[set[int]] = []
    text_only_caps = [0]
    out_text_only = tmp_path / "text-only-after-refresh.png"

    def cap_text_only(_wid: int, p: Path) -> None:
        text_only_caps[0] += 1
        p.write_bytes(stale_bytes)

    def decode_text_only(_p: Path) -> list[str]:
        if text_only_caps[0] == 1:
            return ["http://weixin.qq.com/x/OldExpiredToken12345"]
        return []

    res_text_only = capture_wechat_qr.capture_qr(
        output_path=out_text_only,
        max_restarts=2,
        refresh=True,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=cap_text_only,
        qr_decoder=decode_text_only,
        screen_text_reader=lambda _p: ["为了你的账号安全，请重新登录。"],
        restart_runner=lambda pids: text_only_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_text_only.status == "qr_not_ready"
    assert res_text_only.reason == "qr_decode_failed"
    assert res_text_only.restarts == 1
    assert res_text_only.output_path is None
    assert text_only_restarts == [{101}]
    assert not out_text_only.exists()

    # (k) Refresh without a decoded baseline QR before deadline must NOT restart
    #     blind or deliver an uncompared post-restart QR (stops with 0 restarts).
    clock[0] = 0.0
    blind_restarts: list[set[int]] = []
    out_no_base = tmp_path / "refresh-no-baseline-qr.png"

    def decode_only_if_restarted(_p: Path) -> list[str]:
        if blind_restarts:
            return ["http://weixin.qq.com/x/OldExpiredToken12345"]
        return []

    res_no_base = capture_wechat_qr.capture_qr(
        output_path=out_no_base,
        max_restarts=2,
        refresh=True,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(stale_bytes),
        qr_decoder=decode_only_if_restarted,
        screen_text_reader=lambda _p: ["扫码登录", "仅传输文件"],
        restart_runner=lambda pids: blind_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_no_base.status == "qr_not_ready"
    assert res_no_base.reason == "refresh_baseline_qr_not_found"
    assert res_no_base.restarts == 0
    assert res_no_base.output_path is None
    assert blind_restarts == []
    assert not out_no_base.exists()

    # (l) Transient decode miss on first poll before baseline QR decodes still
    #     captures the baseline fingerprint, restarts once, rejects the stale QR,
    #     and publishes only the new QR.
    clock[0] = 0.0
    delayed_base_restarts: list[set[int]] = []
    delayed_base_caps = [0]
    out_delayed_base = tmp_path / "refresh-delayed-baseline.png"

    def cap_delayed_base(_wid: int, p: Path) -> None:
        delayed_base_caps[0] += 1
        p.write_bytes(fresh_bytes if delayed_base_caps[0] >= 4 else stale_bytes)

    def decode_delayed_base(_p: Path) -> list[str]:
        if delayed_base_caps[0] == 1:
            return []
        if delayed_base_caps[0] in (2, 3):
            return ["http://weixin.qq.com/x/OldExpiredToken12345"]
        return ["http://weixin.qq.com/x/FreshAfterDelayedBase7"]

    res_delayed_base = capture_wechat_qr.capture_qr(
        output_path=out_delayed_base,
        max_restarts=2,
        refresh=True,
        login_window_timeout=2.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=cap_delayed_base,
        qr_decoder=decode_delayed_base,
        screen_text_reader=lambda _p: ["扫码登录", "仅传输文件"],
        restart_runner=lambda pids: delayed_base_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_delayed_base.status == "qr_ready"
    assert res_delayed_base.restarts == 1
    assert delayed_base_restarts == [{101}]
    assert delayed_base_caps[0] == 4
    assert out_delayed_base.read_bytes() == fresh_bytes

    # (m) Conflicting quick-relogin OCR ("进入微信" + "切换账号", without L2 markers)
    #     alongside a decoded QR must NOT publish the QR and must NOT restart;
    #     it stops fail-closed with unknown_login_state if conflict persists, or
    #     proceeds cleanly once a later poll resolves unambiguously to L2.
    clock[0] = 0.0
    conflict_restarts: list[set[int]] = []
    out_conflict = tmp_path / "refresh-conflicting-quick-relogin-and-qr.png"
    res_conflict = capture_wechat_qr.capture_qr(
        output_path=out_conflict,
        max_restarts=2,
        refresh=True,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(stale_bytes),
        qr_decoder=lambda _p: ["http://weixin.qq.com/x/OldExpiredToken12345"],
        screen_text_reader=lambda _p: ["进入微信", "切换账号", "仅传输文件"],
        restart_runner=lambda pids: conflict_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_conflict.status == "unknown_login_state"
    assert res_conflict.reason == "conflicting_quick_relogin_and_qr"
    assert res_conflict.restarts == 0
    assert res_conflict.output_path is None
    assert conflict_restarts == []
    assert not out_conflict.exists()

    # Transient conflict on poll 1 resolving to unambiguous L2 QR on poll 2
    # triggers the single refresh restart and publishes only the post-restart QR.
    clock[0] = 0.0
    resolved_restarts: list[set[int]] = []
    resolved_caps = [0]
    out_resolved = tmp_path / "refresh-conflict-then-l2.png"

    def cap_resolved(_wid: int, p: Path) -> None:
        resolved_caps[0] += 1
        p.write_bytes(fresh_bytes if resolved_caps[0] >= 3 else stale_bytes)

    def decode_resolved(_p: Path) -> list[str]:
        if resolved_caps[0] <= 2:
            return ["http://weixin.qq.com/x/OldExpiredToken12345"]
        return ["http://weixin.qq.com/x/FreshAfterL2Resolve88"]

    def ocr_resolved(_p: Path) -> list[str]:
        if resolved_caps[0] == 1:
            return ["进入微信", "切换账号", "仅传输文件"]
        return ["扫码登录", "仅传输文件"]

    res_resolved = capture_wechat_qr.capture_qr(
        output_path=out_resolved,
        max_restarts=2,
        refresh=True,
        login_window_timeout=2.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=cap_resolved,
        qr_decoder=decode_resolved,
        screen_text_reader=ocr_resolved,
        restart_runner=lambda pids: resolved_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_resolved.status == "qr_ready"
    assert res_resolved.restarts == 1
    assert resolved_restarts == [{101}]
    assert resolved_caps[0] == 3
    assert out_resolved.read_bytes() == fresh_bytes

    # (n) Mixed post-refresh frame containing BOTH the known stale QR and a new QR
    #     must NOT be promoted; keep polling until a clean frame arrives or timeout.
    clock[0] = 0.0
    mixed_persist_restarts: list[set[int]] = []
    mixed_persist_caps = [0]
    mixed_bytes = b"\x89PNG\r\n\x1a\nmixed-stale-and-fresh"
    out_mixed_persist = tmp_path / "refresh-mixed-stale-persists.png"

    def cap_mixed_persist(_wid: int, p: Path) -> None:
        mixed_persist_caps[0] += 1
        p.write_bytes(stale_bytes if mixed_persist_caps[0] == 1 else mixed_bytes)

    def decode_mixed_persist(_p: Path) -> list[str]:
        if mixed_persist_caps[0] == 1:
            return ["http://weixin.qq.com/x/OldExpiredToken12345"]
        return [
            "http://weixin.qq.com/x/OldExpiredToken12345",
            "http://weixin.qq.com/x/FreshBesideStale1234",
        ]

    res_mixed_persist = capture_wechat_qr.capture_qr(
        output_path=out_mixed_persist,
        max_restarts=2,
        refresh=True,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=cap_mixed_persist,
        qr_decoder=decode_mixed_persist,
        screen_text_reader=lambda _p: ["扫码登录", "仅传输文件"],
        restart_runner=lambda pids: mixed_persist_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_mixed_persist.status == "qr_not_ready"
    assert res_mixed_persist.reason == "qr_unchanged_after_refresh"
    assert res_mixed_persist.restarts == 1
    assert res_mixed_persist.output_path is None
    assert mixed_persist_restarts == [{101}]
    assert not out_mixed_persist.exists()

    clock[0] = 0.0
    mixed_recover_restarts: list[set[int]] = []
    mixed_recover_caps = [0]
    out_mixed_recover = tmp_path / "refresh-mixed-then-clean.png"

    def cap_mixed_recover(_wid: int, p: Path) -> None:
        mixed_recover_caps[0] += 1
        if mixed_recover_caps[0] == 1:
            p.write_bytes(stale_bytes)
        elif mixed_recover_caps[0] == 2:
            p.write_bytes(mixed_bytes)
        else:
            p.write_bytes(fresh_bytes)

    def decode_mixed_recover(_p: Path) -> list[str]:
        if mixed_recover_caps[0] == 1:
            return ["http://weixin.qq.com/x/OldExpiredToken12345"]
        if mixed_recover_caps[0] == 2:
            return [
                "http://weixin.qq.com/x/OldExpiredToken12345",
                "http://weixin.qq.com/x/FreshBesideStale1234",
            ]
        return ["http://weixin.qq.com/x/CleanFreshOnly567890"]

    res_mixed_recover = capture_wechat_qr.capture_qr(
        output_path=out_mixed_recover,
        max_restarts=2,
        refresh=True,
        login_window_timeout=2.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=cap_mixed_recover,
        qr_decoder=decode_mixed_recover,
        screen_text_reader=lambda _p: ["扫码登录", "仅传输文件"],
        restart_runner=lambda pids: mixed_recover_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_mixed_recover.status == "qr_ready"
    assert res_mixed_recover.restarts == 1
    assert mixed_recover_restarts == [{101}]
    assert mixed_recover_caps[0] == 3
    assert out_mixed_recover.read_bytes() == fresh_bytes

    # (o) QR decoded on a conflicting quick-relogin frame during refresh_pending
    #     must still be remembered as stale if a subsequent clean frame triggers
    #     the refresh restart and the original QR reappears afterward.
    clock[0] = 0.0
    conflict_remember_restarts: list[set[int]] = []
    conflict_remember_caps = [0]
    out_conflict_rem = tmp_path / "refresh-conflict-remembers-qr-a.png"

    def cap_conflict_rem(_wid: int, p: Path) -> None:
        conflict_remember_caps[0] += 1
        p.write_bytes(fresh_bytes if conflict_remember_caps[0] == 4 else stale_bytes)

    def decode_conflict_rem(_p: Path) -> list[str]:
        if conflict_remember_caps[0] == 1:
            return ["http://weixin.qq.com/x/ConflictStaleA12345"]
        if conflict_remember_caps[0] == 2:
            return ["http://weixin.qq.com/x/CleanStaleB67890123"]
        if conflict_remember_caps[0] == 3:
            return ["http://weixin.qq.com/x/ConflictStaleA12345"]
        return ["http://weixin.qq.com/x/BrandNewFreshC99999"]

    def ocr_conflict_rem(_p: Path) -> list[str]:
        if conflict_remember_caps[0] == 1:
            return ["进入微信", "切换账号", "仅传输文件"]
        return ["扫码登录", "仅传输文件"]

    res_conflict_rem = capture_wechat_qr.capture_qr(
        output_path=out_conflict_rem,
        max_restarts=2,
        refresh=True,
        login_window_timeout=2.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=cap_conflict_rem,
        qr_decoder=decode_conflict_rem,
        screen_text_reader=ocr_conflict_rem,
        restart_runner=lambda pids: conflict_remember_restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_conflict_rem.status == "qr_ready"
    assert res_conflict_rem.restarts == 1
    assert conflict_remember_restarts == [{101}]
    assert conflict_remember_caps[0] == 4
    assert out_conflict_rem.read_bytes() == fresh_bytes


def test_capture_qr_ignores_small_system_overlay_and_recovers_routine_relogin_popup(
    tmp_path: Path,
    skill_scripts,
) -> None:
    import capture_wechat_qr

    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    ps_running = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    popup_sheet = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "",
        "window_number": 4545,
        "is_onscreen": True,
        "width": 280,
        "height": 171,
    }
    screen_sharing_pill = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "Window",
        "window_number": 4547,
        "is_onscreen": True,
        "width": 66,
        "height": 20,
    }
    login_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "微信",
        "window_number": 4543,
        "is_onscreen": True,
        "width": 280,
        "height": 380,
    }

    # (a) Exact live Mini forced-logout 3-window layout: untitled 280x171 sheet
    #     + macOS 66x20 "Window" screen-sharing pill ahead of 280x380 login window.
    #     Must NOT falsely raise security_challenge; immediately restarts once from
    #     the static routine popup (without wasting login_window_timeout), handles
    #     a blurred spinner on restart #1, and delivers crisp QR on restart #2.
    restarts: list[set[int]] = []
    restart_times: list[float] = []
    captured_wids: list[int] = []
    out_ok = tmp_path / "popup-recovered.png"
    fresh_bytes = b"\x89PNG\r\n\x1a\ncrisp-qr-after-popup-recovery"

    def do_restart(pids: set[int]) -> None:
        restarts.append(pids)
        restart_times.append(clock[0])

    def capture_step(wid: int, p: Path) -> None:
        captured_wids.append(wid)
        p.write_bytes(fresh_bytes)

    def ocr_by_round(_p: Path) -> list[str]:
        if len(restarts) == 0:
            return [
                "提示",
                "为了你的账号安全，请重新登录。",
                "我知道了",
                "进入微信",
                "切换账号",
                "仅传输文件",
            ]
        if len(restarts) == 1:
            return ["仅传输文件"]
        return ["扫码登录", "仅传输文件"]

    def qr_by_round(_p: Path) -> list[str]:
        if len(restarts) >= 2:
            return ["http://weixin.qq.com/x/FreshAfterPopup999"]
        return []

    res_ok = capture_wechat_qr.capture_qr(
        output_path=out_ok,
        max_restarts=2,
        login_window_timeout=2.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [popup_sheet, screen_sharing_pill, login_win],
        capture_runner=capture_step,
        qr_decoder=qr_by_round,
        screen_text_reader=ocr_by_round,
        restart_runner=do_restart,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_ok.status == "qr_ready"
    assert res_ok.restarts == 2
    assert res_ok.qr_host == "weixin.qq.com"
    assert restarts == [{101}, {101}]
    assert restart_times[0] == 0.0  # Immediate restart on static routine popup.
    assert restart_times[1] == 2.0  # Blurred spinner still polls full timeout.
    assert set(captured_wids) == {4543}
    assert out_ok.read_bytes() == fresh_bytes

    # (b) Small explicit security-titled dialog on layer 0 STILL hard-stops
    #     with security_challenge and 0 restarts.
    for sec_title in ("SMS", "安全验证", "Captcha"):
        small_sec = {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": sec_title,
            "window_number": 4600,
            "is_onscreen": True,
            "width": 66,
            "height": 20,
        }
        res_small_sec = capture_wechat_qr.capture_qr(
            output_path=tmp_path / f"small-sec-{sec_title}.png",
            max_restarts=2,
            login_window_timeout=1.0,
            ps_runner=ps_running,
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda w=small_sec: [w, login_win],
            capture_runner=lambda *_a: pytest.fail("must stop before capture"),
            qr_decoder=lambda _p: pytest.fail("must stop before decode"),
            restart_runner=lambda _pids: pytest.fail("must not restart"),
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
        assert res_small_sec.status == "security_challenge"
        assert res_small_sec.reason == "verification_dialog_ahead_of_login"
        assert res_small_sec.restarts == 0

    # (c) Large (>=100x80) unknown named dialog ("Window") ahead of login STILL
    #     fails closed with security_challenge and 0 restarts.
    large_unknown = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "Window",
        "window_number": 4601,
        "is_onscreen": True,
        "width": 120,
        "height": 90,
    }
    res_large_unk = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "large-unknown.png",
        max_restarts=2,
        login_window_timeout=1.0,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [large_unknown, login_win],
        capture_runner=lambda *_a: pytest.fail("must stop before capture"),
        qr_decoder=lambda _p: pytest.fail("must stop before decode"),
        restart_runner=lambda _pids: pytest.fail("must not restart"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_large_unk.status == "security_challenge"
    assert res_large_unk.reason == "verification_dialog_ahead_of_login"
    assert res_large_unk.restarts == 0

    # (d) Routine forced-logout popup with max_restarts=0 must NOT restart.
    clock[0] = 0.0
    out_no_restart = tmp_path / "popup-no-restart.png"
    res_no_restart = capture_wechat_qr.capture_qr(
        output_path=out_no_restart,
        max_restarts=0,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [popup_sheet, screen_sharing_pill, login_win],
        capture_runner=lambda _wid, p: p.write_bytes(fresh_bytes),
        qr_decoder=lambda _p: [],
        screen_text_reader=lambda _p: [
            "提示",
            "为了你的账号安全，请重新登录。",
            "我知道了",
        ],
        restart_runner=lambda _pids: pytest.fail("must not restart when max=0"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_no_restart.status == "qr_not_ready"
    assert res_no_restart.reason == "routine_relogin_popup_detected"
    assert res_no_restart.restarts == 0
    assert res_no_restart.output_path is None
    assert not out_no_restart.exists()

    # (e) Routine forced-logout popup with refresh=True (no baseline QR) must NOT
    #     restart blind (stops with refresh_baseline_qr_not_found, 0 restarts).
    clock[0] = 0.0
    out_ref_popup = tmp_path / "popup-refresh-no-baseline.png"
    res_ref_popup = capture_wechat_qr.capture_qr(
        output_path=out_ref_popup,
        max_restarts=2,
        refresh=True,
        login_window_timeout=1.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [popup_sheet, screen_sharing_pill, login_win],
        capture_runner=lambda _wid, p: p.write_bytes(fresh_bytes),
        qr_decoder=lambda _p: [],
        screen_text_reader=lambda _p: [
            "提示",
            "为了你的账号安全，请重新登录。",
            "我知道了",
        ],
        restart_runner=lambda _pids: pytest.fail("refresh must not restart blind"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_ref_popup.status == "qr_not_ready"
    assert res_ref_popup.reason == "refresh_baseline_qr_not_found"
    assert res_ref_popup.restarts == 0
    assert res_ref_popup.output_path is None
    assert not out_ref_popup.exists()

    # (f) Popup containing both routine text AND a real security challenge marker
    #     still hard-stops immediately as security_challenge with 0 restarts.
    clock[0] = 0.0
    res_real_sec = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "popup-real-challenge.png",
        max_restarts=2,
        login_window_timeout=2.0,
        poll_interval=0.5,
        ps_runner=ps_running,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [popup_sheet, screen_sharing_pill, login_win],
        capture_runner=lambda _wid, p: p.write_bytes(fresh_bytes),
        qr_decoder=lambda _p: [],
        screen_text_reader=lambda _p: [
            "提示",
            "为了你的账号安全，请完成安全验证后重新登录。",
            "我知道了",
        ],
        restart_runner=lambda _pids: pytest.fail("must not restart on challenge"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_real_sec.status == "security_challenge"
    assert res_real_sec.reason == "security_challenge_detected"
    assert res_real_sec.restarts == 0

    # (g) Named layer-0 foreground dialog with missing/unreadable/zero bounds
    #     must FAIL CLOSED as security_challenge in both capture_qr and
    #     wait_for_login (never exempted as a tiny overlay).
    main_win = {
        "layer": 0,
        "owner": "WeChat",
        "pid": 101,
        "name": "微信",
        "window_number": 4544,
        "is_onscreen": True,
        "width": 900,
        "height": 680,
    }
    for bad_dialog in (
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "Window",
            "window_number": 4602,
            "is_onscreen": True,
        },
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "Window",
            "window_number": 4603,
            "is_onscreen": True,
            "width": 0,
            "height": 0,
        },
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "Window",
            "window_number": 4604,
            "is_onscreen": True,
            "width": "bad",
            "height": None,
        },
    ):
        out_bad = tmp_path / f"bad-bounds-{bad_dialog['window_number']}.png"
        res_bad_cap = capture_wechat_qr.capture_qr(
            output_path=out_bad,
            max_restarts=2,
            login_window_timeout=1.0,
            ps_runner=ps_running,
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda d=bad_dialog: [d, login_win],
            capture_runner=lambda *_a: pytest.fail("must stop on unknown-size dialog"),
            qr_decoder=lambda _p: pytest.fail("must stop before decode"),
            restart_runner=lambda _pids: pytest.fail("must not restart"),
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
        assert res_bad_cap.status == "security_challenge"
        assert res_bad_cap.reason == "verification_dialog_ahead_of_login"
        assert res_bad_cap.restarts == 0

        res_bad_wait = capture_wechat_qr.wait_for_login(
            timeout=1.0,
            poll_interval=0.5,
            ps_runner=ps_running,
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda d=bad_dialog: [d, main_win],
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
        assert res_bad_wait.status == "security_challenge"
        assert res_bad_wait.window_id == bad_dialog["window_number"]

    # (h) Cold-start --refresh seeing a transient routine popup at 0s then a QR
    #     at 0.5s must capture the cold-start QR directly with 0 restarts (no
    #     immediate fast-restart in refresh mode).
    clock[0] = 0.0
    cold_ps_calls = [0]

    def ps_cold_popup(argv, **_kwargs):
        cold_ps_calls[0] += 1
        rows = (
            ""
            if cold_ps_calls[0] == 1
            else f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"
        )
        return subprocess.CompletedProcess(argv, 0, stdout=rows.encode())

    cold_caps = [0]
    out_cold_popup = tmp_path / "cold-refresh-popup-then-qr.png"

    def cap_cold_popup(_wid: int, p: Path) -> None:
        cold_caps[0] += 1
        p.write_bytes(fresh_bytes)

    res_cold_popup = capture_wechat_qr.capture_qr(
        output_path=out_cold_popup,
        max_restarts=2,
        refresh=True,
        login_window_timeout=2.0,
        poll_interval=0.5,
        ps_runner=ps_cold_popup,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [popup_sheet, login_win],
        capture_runner=cap_cold_popup,
        qr_decoder=lambda _p: (
            []
            if cold_caps[0] == 1
            else ["http://weixin.qq.com/x/ColdRefreshQrAfterPopup"]
        ),
        screen_text_reader=lambda _p: (
            ["提示", "为了你的账号安全，请重新登录。", "我知道了"]
            if cold_caps[0] == 1
            else ["扫码登录", "仅传输文件"]
        ),
        restart_runner=lambda _pids: pytest.fail(
            "cold-start refresh must not fast-restart before deadline"
        ),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_cold_popup.status == "qr_ready"
    assert res_cold_popup.restarts == 0
    assert cold_caps[0] == 2
    assert out_cold_popup.read_bytes() == fresh_bytes


def test_capture_qr_resolves_quick_relogin_directly_or_switches_to_qr(
    tmp_path: Path,
    skill_scripts,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import capture_wechat_qr

    clock = [0.0]

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        clock[0] += seconds

    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    login_win = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "微信",
            "window_number": 98,
            "is_onscreen": True,
            "width": 280,
            "height": 380,
        }
    ]

    png = b"\x89PNG\r\n\x1a\nfake"
    for scenario, switch_label, expected_status in (
        ("direct", "切换账号", "already_logged_in"),
        ("direct", "Switch Account", "already_logged_in"),
        ("qr", "切换账号", "qr_ready"),
        ("challenge", "切换账号", "security_challenge"),
        ("ax-challenge", "切换账号", "security_challenge"),
        ("ax-challenge-after-enter", "切换账号", "security_challenge"),
    ):
        clock[0] = 0.0
        stage = "l1"
        actions = []
        out = tmp_path / f"{scenario}-{switch_label}.png"

        def windows():
            if stage == "main":
                return [
                    dict(login_win[0], window_number=99, width=880, height=697)
                ]
            return login_win

        def act(action: str, wid: int, pids: set[int]) -> bool | str:
            nonlocal stage
            assert (wid, pids) == (98, {101})
            actions.append((action, fake_monotonic()))
            if scenario == "ax-challenge" or (
                scenario == "ax-challenge-after-enter" and action == "switch_to_qr"
            ):
                return "security_challenge"
            if action == "switch_to_qr":
                stage = "qr"
            elif scenario == "direct":
                stage = "main"
            elif scenario == "challenge":
                stage = "challenge"
            return True

        def read_screen(_path: Path) -> list[str]:
            if stage == "challenge":
                return ["安全验证 请拖动滑块"]
            if stage == "qr":
                return ["扫码登录"]
            return ["Alice", "进入微信", switch_label, "仅传输文件"]

        result = capture_wechat_qr.capture_qr(
            output_path=out,
            max_restarts=2,
            login_window_timeout=5.0,
            poll_interval=1.0,
            ps_runner=ps,
            screen_capture_preflight=lambda: True,
            window_list_provider=windows,
            capture_runner=lambda _wid, p: p.write_bytes(png),
            qr_decoder=lambda _p: (
                ["http://weixin.qq.com/x/SwitchedToken12345"] if stage == "qr" else []
            ),
            screen_text_reader=read_screen,
            restart_runner=lambda _pids: pytest.fail("must not restart"),
            quick_relogin_runner=act,
            quick_relogin_timeout=2.0,
            monotonic=fake_monotonic,
            sleep=fake_sleep,
        )
        assert result.status == expected_status
        assert result.restarts == 0
        if scenario == "qr":
            assert actions == [("enter_wechat", 0.0), ("switch_to_qr", 2.0)]
            assert result.qr_verified is True
            assert result.qr_host == "weixin.qq.com"
            assert result.output_path == str(out)
            assert out.read_bytes() == png
            assert stat.S_IMODE(out.stat().st_mode) == 0o600
        else:
            expected_actions = [("enter_wechat", 0.0)]
            if scenario == "ax-challenge-after-enter":
                expected_actions.append(("switch_to_qr", 2.0))
            assert actions == expected_actions
            assert result.output_path is None
            assert not out.exists()
        if scenario == "direct":
            assert result.window_id == 99
            with monkeypatch.context() as patch:
                patch.setattr(capture_wechat_qr, "capture_qr", lambda **_: result)
                assert capture_wechat_qr.main(["capture"]) == 0
            assert json.loads(capsys.readouterr().out)["status"] == expected_status

    # (c) Routine L2 re-login ("为了你的账号安全，请重新登录。", "进入微信")
    #     still triggers restart.
    restarts: list[set[int]] = []
    decode_calls = [0]
    out_l2 = tmp_path / "l2-relogin.png"

    def decode_after_restart(_path: Path) -> list[str]:
        decode_calls[0] += 1
        return (
            []
            if decode_calls[0] == 1
            else ["http://weixin.qq.com/x/RoutineL2Recovered1"]
        )

    res_l2 = capture_wechat_qr.capture_qr(
        output_path=out_l2,
        max_restarts=2,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=decode_after_restart,
        screen_text_reader=lambda _p: ["为了你的账号安全，请重新登录。", "进入微信"],
        restart_runner=lambda pids: restarts.append(pids),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_l2.status == "qr_ready"
    assert res_l2.restarts == 1
    assert len(restarts) == 1
    assert out_l2.is_file()

    # (d) "进入微信" alone (without 切换账号 or routine markers) is
    #     unknown_login_state with 0 restarts.
    assert "进入微信" not in capture_wechat_qr.ROUTINE_LOGIN_MARKERS
    res_alone = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "enter-only.png",
        max_restarts=2,
        login_window_timeout=0.0,
        ps_runner=ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: login_win,
        capture_runner=lambda _wid, p: p.write_bytes(b"\x89PNG\r\n\x1a\nfake"),
        qr_decoder=lambda _p: [],
        screen_text_reader=lambda _p: ["进入微信"],
        restart_runner=lambda _pids: pytest.fail("must not restart unknown screen"),
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_alone.status == "unknown_login_state"
    assert res_alone.restarts == 0


@pytest.mark.parametrize("cancelled_text", ["登录已取消", "Login cancelled"])
def test_capture_qr_does_not_switch_on_cancelled_status_text_after_enter_wechat(
    tmp_path: Path, skill_scripts, cancelled_text: str,
) -> None:
    from capture_wechat_qr import capture_qr

    window = {
        "layer": 0, "owner": "WeChat", "pid": 101, "name": "微信",
        "window_number": 98, "is_onscreen": True, "width": 280, "height": 380,
    }
    clock = 0.0
    actions: list[str] = []
    out = tmp_path / "cancelled.png"

    def sleep(seconds: float) -> None:
        nonlocal clock
        clock += seconds

    def act(action: str, wid: int, pids: set[int]) -> bool:
        assert (wid, pids) == (98, {101})
        actions.append(action)
        return True

    result = capture_qr(
        output_path=out,
        max_restarts=2, login_window_timeout=5.0,
        quick_relogin_timeout=2.0, poll_interval=1.0,
        ps_runner=_fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"),
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [window],
        capture_runner=lambda _wid, path: path.write_bytes(b"\x89PNG\r\n\x1a\nfixture"),
        qr_decoder=lambda _path: [],
        screen_text_reader=lambda _path: (
            [cancelled_text] if actions else ["进入微信", "切换账号", "仅传输文件"]
        ),
        quick_relogin_runner=act,
        restart_runner=lambda _pids: pytest.fail("must not restart unknown screen"),
        monotonic=lambda: clock,
        sleep=sleep,
    )
    assert actions == ["enter_wechat"]
    assert result.restarts == 0
    assert result.status == "unknown_login_state"
    assert result.output_path is None and not out.exists()


@pytest.mark.parametrize("refresh", [False, True], ids=["capture", "refresh"])
def test_capture_qr_switches_directly_to_qr_after_enter_wechat_retriggers_relogin_popup(
    tmp_path, skill_scripts, refresh,
) -> None:
    from capture_wechat_qr import capture_qr

    window = {
        "layer": 0, "owner": "WeChat", "pid": 101, "name": "微信",
        "window_number": 98, "is_onscreen": True, "width": 280, "height": 380,
    }
    clock = 0.0
    screen = ["进入微信", "切换账号", "仅传输文件"]
    actions = []
    restarts = []
    out = tmp_path / "post-popup.png"

    def sleep(seconds):
        nonlocal clock
        clock += seconds

    def act(action, wid, pids):
        nonlocal screen
        assert (wid, pids) == (98, {101})
        actions.append(action)
        if action == "enter_wechat":
            screen = [
                "为了你的账号安全，请重新登录。", "我知道了",
                "进入微信", "切换账号", "仅传输文件",
            ]
        else:
            assert action == "switch_to_qr"
            screen = ["扫码登录"]
        return True

    def restart(pids):
        nonlocal screen
        assert pids == {101}
        restarts.append(pids)
        screen = ["进入微信", "切换账号", "仅传输文件"]

    result = capture_qr(
        output_path=out,
        refresh=refresh, max_restarts=2, login_window_timeout=5.0,
        quick_relogin_timeout=2.0, poll_interval=1.0,
        ps_runner=_fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"),
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [window],
        capture_runner=lambda _wid, path: path.write_bytes(b"\x89PNG\r\n\x1a\nfixture"),
        qr_decoder=lambda _path: (
            ["https://login.weixin.qq.com/l/PostPopupSwitched88"]
            if screen == ["扫码登录"] else []
        ),
        screen_text_reader=lambda _path: screen,
        quick_relogin_runner=act,
        restart_runner=restart,
        monotonic=lambda: clock,
        sleep=sleep,
    )
    if refresh:
        assert result.status == "qr_not_ready"
        assert result.reason == "refresh_baseline_qr_not_found"
        assert actions == ["enter_wechat"]
        assert result.restarts == 0 and restarts == []
        assert result.output_path is None and not out.exists()
        return

    assert result.status == "qr_ready", result
    assert actions == ["enter_wechat", "switch_to_qr"]
    assert result.restarts == 1 and restarts == [{101}]
    assert result.qr_verified is True
    assert result.qr_host == "login.weixin.qq.com"


@pytest.mark.parametrize(
    ("ocr_lines", "payloads", "expected_status"),
    [
        (
            ["SMS", "Verification", "扫码登录"],
            ["https://login.weixin.qq.com/l/SmsFrame99"],
            "security_challenge",
        ),
        (["SMS", "进入微信", "切换账号", "仅传输文件"], [], "security_challenge"),
        (
            ["cosmos", "扫码登录"],
            ["https://login.weixin.qq.com/l/Cosmos99"],
            "qr_ready",
        ),
    ],
    ids=["sms-with-valid-qr", "sms-with-quick-relogin", "cosmos-with-valid-qr"],
)
def test_capture_qr_hard_stops_on_ocr_standalone_sms_even_with_valid_qr(
    tmp_path: Path, skill_scripts, ocr_lines: list[str], payloads: list[str],
    expected_status: str,
) -> None:
    from capture_wechat_qr import capture_qr

    window = {
        "layer": 0, "owner": "WeChat", "pid": 101, "name": "微信",
        "window_number": 98, "is_onscreen": True, "width": 280, "height": 380,
    }
    actions: list[str] = []
    out = tmp_path / "ocr-sms.png"
    png = b"\x89PNG\r\n\x1a\nfixture"

    def act(action: str, _wid: int, _pids: set[int]) -> bool:
        actions.append(action)
        return False

    result = capture_qr(
        output_path=out,
        max_restarts=2, login_window_timeout=0.0,
        ps_runner=_fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"),
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [window],
        capture_runner=lambda _wid, path: path.write_bytes(png),
        qr_decoder=lambda _path: payloads,
        screen_text_reader=lambda _path: ocr_lines,
        quick_relogin_runner=act,
        restart_runner=lambda _pids: pytest.fail("must not restart"),
        monotonic=lambda: 0.0,
    )
    assert result.status == expected_status
    assert result.restarts == 0
    assert actions == []
    if expected_status == "security_challenge":
        assert result.output_path is None and not out.exists()
    else:
        assert result.output_path == str(out)
        assert out.read_bytes() == png


@pytest.mark.parametrize("scenario", ["reopened", "stuck", "partial_stuck"])
def test_capture_qr_refresh_reswitches_when_blurry_qr_restart_reopens_l1(
    tmp_path, skill_scripts, scenario,
) -> None:
    from capture_wechat_qr import capture_qr

    window = {
        "layer": 0, "owner": "WeChat", "pid": 101, "name": "微信",
        "window_number": 98, "is_onscreen": True, "width": 280, "height": 380,
    }
    clock = 0.0
    stage = "l1"
    actions = []
    restarts = []
    out = tmp_path / "refresh-after-blurry-qr.png"
    fresh_png = b"\x89PNG\r\n\x1a\nfresh-switched-frame"

    def sleep(seconds):
        nonlocal clock
        clock += seconds

    def act(action, wid, pids):
        nonlocal stage
        assert (wid, pids) == (98, {101})
        actions.append(action)
        if action == "switch_to_qr":
            if scenario == "reopened":
                stage = "qr_crisp" if restarts else "qr_blurry"
            elif scenario == "partial_stuck":
                stage = "partial_l1"
        return True

    def capture(_wid, path):
        frame = fresh_png if stage == "qr_crisp" else b"\x89PNG\r\n\x1a\nno-qr"
        path.write_bytes(frame)

    def restart(pids):
        nonlocal stage
        restarts.append(pids)
        stage = "l1"

    def read_screen(_path):
        if stage == "l1":
            return ["进入微信", "切换账号", "仅传输文件"]
        if stage == "partial_l1":
            return ["进入微信", "仅传输文件"]
        return ["扫码登录", "仅传输文件"]

    result = capture_qr(
        output_path=out,
        refresh=True, max_restarts=2, login_window_timeout=3.0,
        quick_relogin_timeout=1.0, poll_interval=1.0,
        ps_runner=_fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"),
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [window],
        capture_runner=capture,
        qr_decoder=lambda _path: (
            ["https://login.weixin.qq.com/l/PostRestartSwitched99"]
            if stage == "qr_crisp" else []
        ),
        screen_text_reader=read_screen,
        quick_relogin_runner=act,
        restart_runner=restart,
        monotonic=lambda: clock,
        sleep=sleep,
    )
    if scenario != "reopened":
        assert actions == ["enter_wechat", "switch_to_qr"]
        assert result.restarts == 0 and restarts == []
        assert result.status == "qr_not_ready"
        assert result.reason == "quick_relogin_incomplete"
        assert result.output_path is None and not out.exists()
        return

    assert actions == ["enter_wechat", "switch_to_qr", "switch_to_qr"]
    assert result.restarts == 1 and restarts == [{101}]
    assert result.status == "qr_ready"
    assert result.qr_verified is True
    assert result.qr_host == "login.weixin.qq.com"
    assert result.output_path == str(out)
    assert out.read_bytes() == fresh_png
    assert stat.S_IMODE(out.stat().st_mode) == 0o600


def test_routine_login_qr_fallback(tmp_path, skill_scripts) -> None:
    from capture_wechat_qr import capture_qr

    ps = _fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n")
    window = {
        "layer": 0, "owner": "WeChat", "pid": 101, "name": "微信",
        "window_number": 98, "is_onscreen": True, "width": 280, "height": 380,
    }
    for scenario in ("late_qr", "challenge", "unknown"):
        clock = 0.0
        actions = []
        png = b"\x89PNG\r\n\x1a\nfixture"
        out = tmp_path / f"{scenario}.png"

        def sleep(seconds):
            nonlocal clock
            clock += seconds

        def act(action, wid, pids):
            assert (wid, pids) == (98, {101})
            actions.append(action)
            # The native action can time out before the UI finishes changing.
            return False

        def read_screen(_path):
            if "switch_to_qr" in actions and clock >= 1.0:
                return ["扫码登录"]
            if not actions or scenario == "late_qr":
                return ["进入微信", "切换账号"]
            if scenario == "challenge":
                return ["安全验证 请拖动滑块", "切换账号"]
            return ["未知画面"]

        result = capture_qr(
            output_path=out, max_restarts=2,
            login_window_timeout=3.0, poll_interval=1.0,
            ps_runner=ps, screen_capture_preflight=lambda: True,
            window_list_provider=lambda: [window],
            capture_runner=lambda _wid, path: path.write_bytes(png),
            qr_decoder=lambda path: (
                ["https://login.weixin.qq.com/l/FreshCode42"]
                if read_screen(path) == ["扫码登录"] else []
            ),
            screen_text_reader=read_screen,
            quick_relogin_runner=act,
            restart_runner=lambda _pids: pytest.fail("must not repeat the action"),
            monotonic=lambda: clock, sleep=sleep,
        )
        if scenario == "late_qr":
            assert result.status == "qr_ready"
            assert result.qr_verified is True
            assert result.output_path == str(out) and out.read_bytes() == png
            assert actions == ["enter_wechat", "switch_to_qr"]
        else:
            assert result.status == (
                "security_challenge"
                if scenario == "challenge"
                else "unknown_login_state"
            )
            assert actions == ["enter_wechat"]
            assert result.output_path is None and not out.exists()


@pytest.mark.parametrize("refresh", [False, True], ids=["capture", "refresh"])
@pytest.mark.parametrize("switch_outcome", ["confirmed", "unknown", "challenge"])
def test_confirmed_switch_blurry_qr_keeps_bounded_restart(
    tmp_path, skill_scripts, refresh, switch_outcome,
) -> None:
    from capture_wechat_qr import capture_qr

    window = {
        "layer": 0, "owner": "WeChat", "pid": 101, "name": "微信",
        "window_number": 98, "is_onscreen": True, "width": 280, "height": 380,
    }
    clock = 0.0
    actions = []
    restarts = []
    output = tmp_path / "login.png"
    fresh_png = b"\x89PNG\r\n\x1a\nnew-verified-frame"

    def sleep(seconds):
        nonlocal clock
        clock += seconds

    def act(action, _wid, _pids):
        actions.append(action)
        return action == "enter_wechat" or switch_outcome != "unknown"

    def read_screen(_path):
        if "switch_to_qr" not in actions:
            return ["进入微信", "切换账号"]
        if switch_outcome == "challenge":
            return ["扫码登录", "安全验证 请拖动滑块"]
        return ["扫码登录", "仅传输文件"]

    result = capture_qr(
        output_path=output, refresh=refresh, max_restarts=1,
        login_window_timeout=2.0, quick_relogin_timeout=1.0, poll_interval=1.0,
        ps_runner=_fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"),
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [window],
        capture_runner=lambda _wid, path: path.write_bytes(
            fresh_png if restarts else b"blurred-frame"
        ),
        qr_decoder=lambda path: (
            ["https://login.weixin.qq.com/l/FreshRestart123"]
            if path.read_bytes() == fresh_png else []
        ),
        screen_text_reader=read_screen,
        quick_relogin_runner=act,
        restart_runner=restarts.append,
        monotonic=lambda: clock, sleep=sleep,
    )
    assert actions == ["enter_wechat", "switch_to_qr"]
    if switch_outcome == "confirmed":
        assert result.status == "qr_ready"
        assert result.restarts == 1 and restarts == [{101}]
        assert result.qr_verified is True and output.read_bytes() == fresh_png
    else:
        assert result.status == (
            "security_challenge" if switch_outcome == "challenge" else "qr_not_ready"
        )
        assert result.restarts == 0 and not restarts and not output.exists()


def test_default_quick_relogin_action_preserves_ax_challenge(
    skill_scripts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import capture_wechat_qr

    def run(argv, **_kwargs):
        assert argv == ["/usr/bin/swift", "-", "enter_wechat", "98", "101"]
        return subprocess.CompletedProcess(argv, 3)

    with monkeypatch.context() as patch:
        patch.setattr(capture_wechat_qr.sys, "platform", "darwin")
        patch.setattr(capture_wechat_qr.subprocess, "run", run)
        outcome = capture_wechat_qr._default_quick_relogin_action(
            "enter_wechat", 98, {101},
        )
    assert outcome == "security_challenge"


def test_wechat_processes_prefix_guard_and_transient_retry(
    tmp_path: Path, skill_scripts, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import capture_wechat_qr

    # (a) Short command "/" skips _macos_executable lookup under native_macos=True,
    #     while truncated >=15-char prefix "/Applications/W" and "WeChat" are probed.
    looked_up: list[int] = []

    def fake_exec(pid: int) -> str | None:
        looked_up.append(pid)
        if pid in (101, 102):
            return OFFICIAL_WECHAT
        return "/usr/bin/other"

    monkeypatch.setattr(capture_wechat_qr, "_macos_executable", fake_exec)
    ps_prefix = _fake_ps(
        "100 1 / /sbin/launchd\n"
        "101 1 /Applications/W /Applications/WeChat.app/Contents/MacOS/WeChat\n"
        "102 1 WeChat /Applications/WeChat.app/Contents/MacOS/WeChat\n"
    )
    roots, family = capture_wechat_qr.wechat_processes(ps_prefix, native_macos=True)
    assert looked_up == [101, 102]
    assert roots == {101, 102}
    assert family == {101, 102}
    monkeypatch.undo()

    # (b) Transient OSError on attempt 1 of ps_runner recovers on attempt 2 in
    #     capture_qr and wait_for_login using injected sleeper.
    clock = [0.0]
    sleeps: list[float] = []

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    attempts = [0]

    def transient_ps(argv, **_kwargs):
        attempts[0] += 1
        if attempts[0] == 1:
            raise OSError("transient process identity lookup failed")
        return subprocess.CompletedProcess(
            argv, 0, stdout=f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n".encode()
        )

    main_win = [
        {
            "layer": 0,
            "owner": "WeChat",
            "pid": 101,
            "name": "微信",
            "window_number": 99,
            "is_onscreen": True,
            "width": 900,
            "height": 680,
        }
    ]
    res_cap_ok = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "retry-ok.png",
        ps_runner=transient_ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: main_win,
        qr_decoder=lambda _p: [],
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_cap_ok.status == "already_logged_in"
    assert attempts[0] == 2
    assert sleeps == [0.5]

    attempts[0] = 0
    sleeps.clear()
    res_wait_ok = capture_wechat_qr.wait_for_login(
        timeout=5.0,
        poll_interval=1.0,
        ps_runner=transient_ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: main_win,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_wait_ok.status == "logged_in"
    assert res_wait_ok.elapsed == pytest.approx(0.5)
    assert attempts[0] == 2
    assert sleeps == [0.5]

    # (c) Persistent OSError across all 3 attempts fails closed with probe_unavailable.
    fail_attempts = [0]
    sleeps.clear()

    def always_fail_ps(_argv, **_kwargs):
        fail_attempts[0] += 1
        raise OSError("persistent proc_pidpath failure")

    res_cap_fail = capture_wechat_qr.capture_qr(
        output_path=tmp_path / "retry-fail.png",
        ps_runner=always_fail_ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: main_win,
        qr_decoder=lambda _p: [],
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_cap_fail.status == "probe_unavailable"
    assert res_cap_fail.reason == "process_probe_failed"
    assert fail_attempts[0] == 3
    assert sleeps == [0.5, 0.5]

    fail_attempts[0] = 0
    sleeps.clear()
    res_wait_fail = capture_wechat_qr.wait_for_login(
        timeout=5.0,
        poll_interval=1.0,
        ps_runner=always_fail_ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: main_win,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_wait_fail.status == "probe_unavailable"
    assert res_wait_fail.reason == "process_probe_failed"
    assert fail_attempts[0] == 3
    assert sleeps == [0.5, 0.5]

    # (d) Short wait_for_login(timeout=0.1) clamps retry sleep to remaining budget
    #     and returns timeout at 0.1s instead of sleeping 0.5s or returning late login.
    clock[0] = 0.0
    attempts[0] = 0
    sleeps.clear()
    res_wait_short = capture_wechat_qr.wait_for_login(
        timeout=0.1,
        poll_interval=0.05,
        ps_runner=transient_ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: main_win,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_wait_short.status == "timeout"
    assert res_wait_short.reason == "login_timeout"
    assert res_wait_short.elapsed == pytest.approx(0.1)
    assert sleeps == [pytest.approx(0.1)]
    assert attempts[0] == 1

    # (e) Window probe pushing clock past deadline returns timeout, not logged_in.
    clock[0] = 0.0
    sleeps.clear()

    def slow_windows():
        clock[0] += 0.25
        return main_win

    res_late_win = capture_wechat_qr.wait_for_login(
        timeout=0.1,
        poll_interval=0.05,
        ps_runner=_fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"),
        screen_capture_preflight=lambda: True,
        window_list_provider=slow_windows,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_late_win.status == "timeout"
    assert res_late_win.reason == "login_timeout"

    # (f) Underlying TimeoutError from ps_runner across all 3 attempts well before
    #     120s deadline returns probe_unavailable (process_probe_failed), not timeout.
    clock[0] = 0.0
    sleeps.clear()
    timeout_attempts = [0]

    def timeout_ps(_argv, **_kwargs):
        timeout_attempts[0] += 1
        raise TimeoutError("ps timed out")

    res_ps_timeout = capture_wechat_qr.wait_for_login(
        timeout=120.0,
        poll_interval=1.0,
        ps_runner=timeout_ps,
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: main_win,
        monotonic=fake_monotonic,
        sleep=fake_sleep,
    )
    assert res_ps_timeout.status == "probe_unavailable"
    assert res_ps_timeout.reason == "process_probe_failed"
    assert res_ps_timeout.elapsed == pytest.approx(1.0)
    assert timeout_attempts[0] == 3
    assert sleeps == [0.5, 0.5]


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


@pytest.fixture
def notice_clock(monkeypatch, skill_scripts):
    import deliver_qr

    now = None

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            assert now is not None
            return now.astimezone(tz)

    def set_time(value):
        nonlocal now
        now = datetime.fromisoformat(value)

    monkeypatch.setattr(deliver_qr, "datetime", Clock)
    return set_time


@pytest.mark.parametrize(
    "timing", ["stale", "future", "waiting_for_lock", "after_token", "marker_changed"],
)
def test_no_qr_notice_rejects_stale_scheduled_hour(
    tmp_path, monkeypatch, capsys, notice_clock, timing,
):
    import deliver_qr

    home = tmp_path.resolve()
    daily_state = home / ".config/trend-animals/daily-state"
    daily_state.mkdir(mode=0o700, parents=True)
    monkeypatch.setenv("HOME", str(home))
    config = _write_private_json(daily_state.parent / "wechat-alert.json", {
        "type": "feishu_app", "app_id": "fixture_app", "app_secret": "fixture_secret",
        "receive_id_type": "open_id", "receive_id": "fixture_recipient",
    })
    marker = daily_state / "scheduled-slot.json"
    reservation = daily_state / "wechat-no-qr.json"
    active = "2026-12-02T09:00+08:00"
    next_hour = "2026-12-02T10:00+08:00"
    slot = {"stale": "2026-12-01T17:00+08:00", "future": next_hour}.get(timing, active)
    notice_clock("2026-12-02T09:30+08:00")
    _write_private_json(marker, {"slot": slot})
    requests = []

    def transport(url, _body, _headers, _timeout):
        if url.endswith("/tenant_access_token/internal"):
            requests.append("token")
            if timing == "after_token":
                notice_clock("2026-12-02T10:01+08:00")
            if timing == "marker_changed":
                _write_private_json(marker, {"slot": next_hour})
            return b'{"code":0,"tenant_access_token":"fixture_token"}'
        requests.append("message")
        return b'{"code":0,"data":{"message_id":"fixture-message"}}'

    if timing == "waiting_for_lock":
        flock = deliver_qr.fcntl.flock

        def lock_after_boundary(fd, operation):
            flock(fd, operation)
            notice_clock("2026-12-02T10:01+08:00")

        monkeypatch.setattr(deliver_qr.fcntl, "flock", lock_after_boundary)
    monkeypatch.setattr(deliver_qr, "_default_http_transport", transport)
    exit_code = deliver_qr.main([
        "feishu-notice", "--slot", slot, "--config", str(config),
    ])
    assert exit_code == 1
    assert json.loads(capsys.readouterr().out)["status"] == "invalid_input"
    if timing in ("after_token", "marker_changed"):
        assert requests == ["token"]
        assert json.loads(reservation.read_text()) == {"slot": slot}
    else:
        assert requests == [] and not reservation.exists()


def test_no_qr_private_notice(tmp_path, monkeypatch, capsys, notice_clock):
    import deliver_qr

    home = tmp_path.resolve()
    daily_state = home / ".config/trend-animals/daily-state"
    daily_state.mkdir(mode=0o700, parents=True)
    monkeypatch.setenv("HOME", str(home))
    secrets = ("fixture_app", "fixture_secret", "fixture_recipient", "fixture_token")
    config = _write_private_json(daily_state.parent / "wechat-alert.json", {
        "type": "feishu_app", "app_id": secrets[0], "app_secret": secrets[1],
        "receive_id_type": "open_id", "receive_id": secrets[2],
    }, mode=0o600)
    group_config = _write_private_json(daily_state.parent / "group.json", {
        **json.loads(config.read_text()), "receive_id_type": "chat_id",
    }, mode=0o600)
    messages = []
    ambiguous = False

    def transport(url, body, _headers, _timeout):
        if url.endswith("/tenant_access_token/internal"):
            return json.dumps({"code": 0, "tenant_access_token": secrets[3]}).encode()
        assert url.endswith("/im/v1/messages?receive_id_type=open_id")
        payload = json.loads(body)
        assert payload["receive_id"] == secrets[2] and payload["msg_type"] == "text"
        content = json.loads(payload["content"])
        assert set(content) == {"text"}
        assert all(secret not in content["text"] for secret in secrets)
        messages.append(content["text"])
        if ambiguous:
            raise TimeoutError("unconfirmed " + secrets[3])
        return b'{"code":0,"data":{"message_id":"fixture-message"}}'

    monkeypatch.setattr(deliver_qr, "_default_http_transport", transport)

    def run(slot, config_path=config):
        exit_code = deliver_qr.main([
            "feishu-notice", "--slot", slot, "--config", str(config_path),
        ])
        out = capsys.readouterr().out
        assert all(secret not in out for secret in secrets)
        return exit_code, json.loads(out)["status"]

    first = "2026-12-01T17:00+08:00"
    second = "2026-12-01T18:00+08:00"
    marker = daily_state / "scheduled-slot.json"
    notice_clock("2026-12-01T17:30+08:00")
    _write_private_json(marker, {"slot": first}, mode=0o600)
    assert run(second) == (1, "invalid_input")
    assert run(first, group_config) == (1, "invalid_input")
    assert messages == []
    assert run(first) == (0, "sent")
    assert run(first) == (1, "slot_reserved")
    assert len(messages) == 1
    assert "17:00" in messages[0] and "官方微信" in messages[0]
    _write_private_json(marker, {"slot": second}, mode=0o600)
    notice_clock("2026-12-01T18:10+08:00")
    ambiguous = True
    assert run(second) == (1, "unknown")
    assert run(second) == (1, "slot_reserved")
    assert run(first) == (1, "slot_reserved")
    assert len(messages) == 2
    assert "18:00" in messages[1]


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
    assert deliver_qr.DEFAULT_HTTP_TIMEOUT == 45.0
    assert deliver_qr._build_parser().parse_args(
        ["feishu", "--qr", str(qr_b)]
    ).timeout == 45.0
    assert requests[0][3] == 45.0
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

    qr_unknown = root / "qr-unknown.png"
    qr_unknown.write_bytes(png_bytes)
    message_requests = []

    def post_timeout(url, body, headers, timeout):
        if "/im/v1/messages?" in url:
            message_requests.append(json.loads(body)["msg_type"])
            raise TimeoutError(token)
        return ok_transport(url, body, headers, timeout)

    result = deliver_qr.deliver_feishu(
        qr_unknown, config_path=cfg_valid, http_transport=post_timeout,
    )
    assert result.status == "unknown" and result.reason == "timed out"
    assert message_requests == ["image"] and not qr_unknown.exists()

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


def test_quick_relogin_swift_dedupes_qt_nested_labels_and_activates_with_open_fallback(
    skill_scripts,
) -> None:
    import capture_wechat_qr

    source = capture_wechat_qr.QUICK_RELOGIN_SWIFT
    for guard in (
        '"com.tencent.xinWeChat"',
        '"/Applications/WeChat.app"',
        f'"{OFFICIAL_WECHAT}"',
        "CGPreflightPostEventAccess",
        "topmostWindowAt",
        '"--self-test"',
        '"/usr/bin/open"',
        ".mouseMoved",
        "classifyLoginWindow",
        "postMouseDownUp",
        "var actionReadable: Bool",
        "guard target.canPress || target.actionReadable",
        "switch resolveUniqueTarget(labels, in: windowProvider(), bounds: bounds)",
        "switch verifyTarget(refreshedTarget.actionNode, point)",
        r'#"\bsms\b"#',
    ):
        assert guard in source
    assert (
        source.index("hoverWait()")
        < source.index(
            "switch resolveUniqueTarget(labels, in: windowProvider(), bounds: bounds)",
            source.index("hoverWait()"),
        )
        < source.index("switch verifyTarget(refreshedTarget.actionNode, point)")
        < source.index("postMouseDownUp(point)")
    )
    for forbidden in ("Library/Containers", "Group Containers", "MMKV", "/Users/"):
        assert forbidden not in source

    swift_bin = shutil.which("swift")
    if sys.platform == "darwin" and swift_bin is not None:
        result = subprocess.run(
            [swift_bin, "-", "--self-test"],
            input=source,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, result.stderr or result.stdout
        assert "PASS ui_events=0" in result.stdout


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
    assert '"login_required"' in source
    assert "kAXRaiseAction" in source
    assert "windowOccluded" in source
    assert "optionOnScreenOnly" in source
    assert "openat(" in source
    assert "unnamedCoveringOverlay" in source
    assert "activateOfficialWeChatWithHooks" in source
    assert "openOfficialWeChatBundle" in source
    assert "pumpRunLoop" in source
    assert "RunLoop.current.run" in source
    assert "sleepStep: { step in pumpRunLoop(for: step) }" in source
    assert "pumpRunLoop(for: step)" in source
    assert "deadlineUptime" in source
    assert "systemUptime" in source
    assert '"/usr/bin/open"' in source
    assert '"/Applications/WeChat.app"' in source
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


def test_running_only_opener_refuses_new_wechat_process() -> None:
    if sys.platform != "darwin" or shutil.which("swift") is None:
        pytest.skip("Swift AppKit self-test requires macOS")
    script = SCRIPTS_DIR / "open_trend_pro.swift"
    result = subprocess.run(
        ["swift", str(script), "--self-test-running-only"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert json.loads(result.stdout) == {
        "status": "PASS",
        "ui_events": 0,
        "presses": {
            "normal": 3, "process_replaced": 1, "main_gone": 1,
            "duplicate": 2, "challenge": 1, "control_gone": 1,
            "window_changed": 1, "unknown_press": 3, "unknown_open": 3,
            "no_process": 0,
        },
    }


def test_recovery_stops_on_slot_boundary_during_action(tmp_path, monkeypatch):
    if sys.platform != "darwin" or shutil.which("swift") is None:
        pytest.skip("Swift AppKit self-test requires macOS")
    script = SCRIPTS_DIR / "open_trend_pro.swift"
    result = subprocess.run(
        ["swift", str(script), "--self-test-slot-boundary"],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert json.loads(result.stdout) == {
        "status": "PASS", "ui_events": 0, "open": 1, "adjust": 1, "raise": 0,
    }
    monkeypatch.syspath_prepend(str(SERVICE_ROOT / "host"))
    import daily_wechat_probe as helper

    home = tmp_path.resolve()
    state = scheduled_recovery_state(home)
    slot = home / helper.CONFIG_DIR / "daily-state/2026-12-14.collection-11.json"
    record = json.loads(slot.read_bytes())
    helper.write_probe_state(slot, record | {"login_launch": record["launch"]})
    now = datetime.fromisoformat("2026-12-14T11:59:59.900+08:00")
    monkeypatch.setattr(helper, "official_wechat_main", lambda **_: 101)
    monkeypatch.setattr(helper, "probe_wechat_window", lambda **_: helper.ProbeResult(
        "mini_program_closed", main_window_key="101:7",
    ))

    def opener(_action, _pid, _key, *, timeout, slot_end):
        assert slot_end == datetime.fromisoformat("2026-12-14T12:00:00+08:00")
        assert 0 < timeout <= 0.1
        raise subprocess.TimeoutExpired("restricted Swift opener", timeout)

    monkeypatch.setattr(helper, "running_window_action", opener)
    with pytest.raises(subprocess.TimeoutExpired):
        helper.reopen_after_login(state, home, lambda: now)


def test_daily_visual_skills_document_safe_wechat_reopen() -> None:
    skills = SKILL_DIR.parent
    recovery = SKILL_MD.read_text(encoding="utf-8")
    visual = (skills / "trend-animals-visual/SKILL.md").read_text(encoding="utf-8")
    daily = (skills / "trend-v3-daily-report/SKILL.md").read_text(encoding="utf-8")
    assert "login_required" in recovery and "AXRaise" in recovery
    for skill in (visual, daily):
        assert "../wechat-remote-recovery/scripts/open_trend_pro.swift" in skill
        assert "login_required" in skill
    step = daily.split("若收到主机发给原 tab 的复验指令", 1)[1].split("\n", 1)[0]
    assert step.index("只读") < step.index("零点击") < step.index("大类资产 → 金融资产")
    entry = visual.split("## 日报母榜现场入口", 1)[1].split("\n3. ", 1)[0]
    assert "普通或手工入口" in entry and "持主机复验令牌时" in entry
    reverify = entry.split("持主机复验令牌时", 1)[1]
    assert "禁止操作微信主窗口或运行重开助手" in reverify
    assert "窗口缺失时停止并等待下一次主机检查" in reverify
    for skill in (visual, daily):
        assert "performClose:" in skill
        assert "close_once" in skill and "reopen_once" in skill and "recovered" in skill
    assert "unresponsive claim" in recovery


def scheduled_recovery_state(home, *, slot="2026-12-14T11:00+08:00", launch="1" * 32):
    day = "2026-12-14"
    launch_path = home / f".config/trend-animals/daily-state/{day}.launch.json"
    launch_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not launch_path.exists():
        owner = {"day": day, "launch": "1" * 32, "created_ms": 0}
        launch_path.write_text(json.dumps(owner))
        launch_path.chmod(0o600)
        wake = {"day": day, "slot": slot, "launch": "1" * 32, "mode": "normal"}
        for name, value in {
            "scheduled-slot.json": wake,
            f"{day}.collection-{datetime.fromisoformat(slot):%H}.json": {
                "slot": slot, "launch": "1" * 32, "used": False,
            },
        }.items():
            private = launch_path.with_name(name)
            private.write_text(json.dumps(value))
            private.chmod(0o600)
    round_dir = (
        home / ".local/share/trend-animals/reports/_evidence"
        / day / ".hourly-rounds" / launch / slot
    )
    round_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    return round_dir / "unresponsive-recovery.json"


def scheduled_adjustment(helper, home, state, now):
    slot = home / helper.CONFIG_DIR / "daily-state/2026-12-14.collection-11.json"
    helper.write_probe_state(slot, json.loads(slot.read_bytes()) | {"used": True})
    helper.write_probe_state(state, {
        "status": "adjusted", "step": "board", "scope_key": None,
        "main_pid": 101, "window_key": "102:42",
        "adjusted_at": (now - timedelta(seconds=1)).isoformat(),
    })
    return {
        "step": "board", "outcome": "stalled", "observed_at": now.isoformat(),
        "duration_seconds": 1, "tool_available": True, "screen_verified": True,
        "user_active": False, "security_prompt": False, "unresponsive_checks": 2,
        "minimize_restore_failed": True,
        "wechat_pid": 101, "approved_window_key": "102:42",
    }


@pytest.mark.parametrize(("route", "expected"), [
    ("visible", ["raise"]),
    ("closed", ["open"]),
    ("unresponsive", ["adjust", "close", "open"]),
    ("simulated_tool_missing", []),
    ("target_unverified", []),
    ("timeout", ["open"]),
    ("foreign-launch", []),
    ("used", []),
    ("reverify", []),
    ("frozen", []),
    ("security", []),
    ("incomplete_unresponsive_proof", []),
    ("step_timeout", []),
])
def test_replacement_restores_logged_in_window_once(
    tmp_path, monkeypatch, capsys, route, expected,
):
    monkeypatch.syspath_prepend(str(SERVICE_ROOT / "host"))
    import daily_wechat_probe as helper

    home = tmp_path.resolve()
    home.chmod(0o700)
    monkeypatch.setenv("HOME", str(home))
    state = scheduled_recovery_state(home)
    host_dir = home / helper.CONFIG_DIR / "daily-state"
    now = datetime.fromisoformat("2026-12-14T11:10:00+08:00")

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(helper, "datetime", Clock)
    if route == "foreign-launch":
        state = scheduled_recovery_state(home, launch="2" * 32)
    if route == "frozen":
        path = host_dir / "scheduled-slot.json"
        wake = json.loads(path.read_bytes()) | {"mode": "frozen_only"}
        path.write_text(json.dumps(wake))
    if route == "used":
        path = host_dir / "2026-12-14.collection-11.json"
        path.write_text(json.dumps(json.loads(path.read_bytes()) | {"used": True}))
    if route == "reverify":
        helper.write_probe_state(host_dir / helper.PROBE_STATE, {
            "schema": 1, "reverify": {"token": "x", "expires_at": now.isoformat()},
        })
    proof = state.with_name("collection-failure.json")
    failure = {
        "step": "board", "outcome": "stalled", "observed_at": now.isoformat(),
        "tool_available": route != "simulated_tool_missing",
        "screen_verified": True,
        "wechat_pid": 101,
        "approved_window_key": "101:7" if route in {"closed", "timeout"} else "101:42",
        "user_active": False, "security_prompt": route == "security",
        "duration_seconds": 12 if route == "step_timeout" else 4,
        "unresponsive_checks": 2 if route == "unresponsive" else (
            1 if route == "incomplete_unresponsive_proof" else 0
        ),
    }
    proof.write_text(json.dumps(failure))
    proof.chmod(0o600)
    current = (
        helper.ProbeResult("window_target_unverified") if route == "target_unverified"
        else helper.ProbeResult("mini_program_closed", main_window_key="101:7")
        if route in {"closed", "timeout"}
        else helper.ProbeResult("window_visible", "101:42")
    )
    actions = []

    def window(action, pid, key, *, timeout, slot_end):
        nonlocal current
        assert timeout > 0
        assert slot_end == now.replace(hour=12, minute=0, second=0)
        assert pid == 101
        actions.append(action)
        if route == "timeout":
            raise subprocess.TimeoutExpired("swift", timeout)
        if action in {"raise", "adjust"}:
            assert key == "101:42"
            status = "raised" if action == "raise" else "adjusted"
            return {"status": status, "window_number": 42}
        current = helper.ProbeResult("window_visible", "101:43")
        return {"status": "opened", "window_number": 43}

    def close(pid, key, *, timeout):
        nonlocal current
        assert (pid, key) == (101, "101:42")
        assert timeout > 0
        actions.append("close")
        current = helper.ProbeResult("mini_program_closed", main_window_key="101:7")
        return True

    monkeypatch.setattr(helper, "official_wechat_main", lambda **_: 101)
    monkeypatch.setattr(helper, "probe_wechat_window", lambda **_: current)
    monkeypatch.setattr(helper, "running_window_action", window)
    monkeypatch.setattr(helper, "close_verified_window", close)
    monkeypatch.setattr(sys, "argv", [
        "daily_wechat_probe.py", "recover-collection", "--state", str(state),
        "--proof", str(proof),
    ])
    if route == "unresponsive":
        assert helper.main() == 0
        assert json.loads(capsys.readouterr().out) == {"status": "window_adjusted"}
        assert actions == ["adjust"]
        assert helper.main() == 2
        assert json.loads(capsys.readouterr().out)["status"] == "pending"
        now += timedelta(seconds=1)
        proof.write_text(json.dumps(failure | {
            "minimize_restore_failed": True, "observed_at": now.isoformat(),
        }))
    ready = route in {"visible", "closed", "unresponsive"}
    assert helper.main() == (0 if ready else 2)
    assert json.loads(capsys.readouterr().out)["status"] == (
        "window_ready" if ready else "pending"
    )
    assert helper.main() == 2
    assert json.loads(capsys.readouterr().out)["status"] == "pending"
    assert actions == expected


@pytest.mark.parametrize("legacy", ["claim", "recover-unresponsive"])
@pytest.mark.parametrize("invalid", ["missing", "once", "timeout", "no_adjustment"])
def test_legacy_close_requires_current_adjustment(
    tmp_path, monkeypatch, capsys, legacy, invalid,
):
    monkeypatch.syspath_prepend(str(SERVICE_ROOT / "host"))
    import daily_wechat_probe as helper

    home = tmp_path.resolve()
    monkeypatch.setenv("HOME", str(home))
    state = scheduled_recovery_state(home)
    now = datetime.fromisoformat("2026-12-14T11:10+08:00")
    monkeypatch.setattr(helper, "datetime", type("Clock", (datetime,), {
        "now": classmethod(lambda cls, tz=None: now.astimezone(tz)),
    }))
    def probe(**_):
        return helper.ProbeResult("window_visible", "102:42")

    automated = helper.recover_unresponsive_window
    monkeypatch.setattr(automated, "__kwdefaults__", automated.__kwdefaults__ | {
        "probe": probe, "main_pid_resolver": lambda **_: 101,
        "closer": lambda *_, **__: pytest.fail("close attempted without adjustment"),
        "clock": lambda: now,
    })
    manual = helper.unresponsive_recovery
    monkeypatch.setattr(
        manual, "__kwdefaults__", manual.__kwdefaults__ | {"probe": probe},
    )
    proof = state.with_name("proof.json")
    data = {
        "executable": OFFICIAL_WECHAT, "wechat_pid": 101, "authorized": True,
        "logged_in": True, "security_prompt": False, "host_reverify": False,
        "target": "趋势动物Pro", "approved_window_key": "102:42",
        "foreground_window_key": "102:42", "minimize_restore_attempts": 1,
        "symptom": "unresponsive", "close_menu_action": "performClose:",
    }
    if invalid != "missing":
        data.update(scheduled_adjustment(helper, home, state, now))
        if invalid == "once":
            data["unresponsive_checks"] = 1
        elif invalid == "timeout":
            data["duration_seconds"] = 12
        else:
            state.unlink()
    helper.write_probe_state(proof, data)
    operation = ["unresponsive", "claim"] if legacy == "claim" else [legacy]
    opts = ["--proof", str(proof)] if legacy == "claim" or invalid != "missing" else []
    monkeypatch.setattr(sys, "argv", [
        "daily_wechat_probe.py", *operation, "--state", str(state), *opts,
    ])
    assert helper.main() == 2
    assert "close_once" not in capsys.readouterr().out
    assert not state.exists() or json.loads(state.read_bytes())["status"] in {
        "adjusted", "stopped",
    }


@pytest.mark.parametrize(("target", "before_launch", "closed", "actions"), [
    ("101:9", False, False, []),
    ("101:9", False, True, []),
    ("101:42", True, False, []),
    ("101:42", False, False, ["raise"]),
])
def test_recovery_rejects_window_changed_since_observation(
    tmp_path, monkeypatch, target, before_launch, closed, actions,
):
    monkeypatch.syspath_prepend(str(SERVICE_ROOT / "host"))
    import daily_wechat_probe as helper

    home = tmp_path.resolve()
    now = datetime.fromisoformat("2026-12-14T11:10+08:00")
    state = scheduled_recovery_state(home)
    receipt = home / helper.CONFIG_DIR / "daily-state/2026-12-14.launch.json"
    owner = json.loads(receipt.read_bytes())
    owner["created_ms"] = int(now.timestamp() * 1000)
    helper.write_probe_state(receipt, owner)
    proof = {
        "step": "open", "outcome": "failed", "duration_seconds": 1,
        "observed_at": (now - timedelta(seconds=int(before_launch))).isoformat(),
        "tool_available": True, "screen_verified": True,
        "user_active": False, "security_prompt": False,
        "wechat_pid": 101, "approved_window_key": target,
    }
    actual = []

    def window(action, pid, key, **_):
        actual.append(action)
        assert (pid, key) == (101, "101:42")
        return {"status": "raised", "window_number": 42}

    monkeypatch.setattr(helper, "official_wechat_main", lambda **_: 101)
    observed = (
        helper.ProbeResult("mini_program_closed", main_window_key="101:7") if closed
        else helper.ProbeResult("window_visible", "101:42")
    )
    monkeypatch.setattr(helper, "probe_wechat_window", lambda **_: observed)
    monkeypatch.setattr(helper, "running_window_action", window)
    if actions:
        assert helper.recover_collection_window(
            state, proof, home=home, clock=lambda: now,
        ) == {"status": "window_ready"}
    else:
        with pytest.raises(ValueError):
            helper.recover_collection_window(state, proof, home=home, clock=lambda: now)
    assert actual == actions


@pytest.mark.parametrize("route", [
    "different-filename", "different-directory", "expired", "future",
    "foreign-launch", "minute-alias", "symlinked-launch",
])
def test_scheduled_recovery_rejects_other_round_state_paths(
    tmp_path, monkeypatch, route,
):
    monkeypatch.syspath_prepend(str(SERVICE_ROOT / "host"))
    import daily_wechat_probe as helper

    home = tmp_path.resolve()
    home.chmod(0o700)
    monkeypatch.setenv("HOME", str(home))
    state = scheduled_recovery_state(home)
    if route == "different-filename":
        state = state.with_name("second-recovery.json")
    elif route == "different-directory":
        state = home / state.name
    elif route == "foreign-launch":
        state = scheduled_recovery_state(home, launch="2" * 32)
    elif route == "symlinked-launch":
        launch = home / ".config/trend-animals/daily-state/2026-12-14.launch.json"
        target = launch.rename(home / "launch.json")
        launch.symlink_to(target)
    else:
        minute = {"expired": "10:00", "future": "12:00", "minute-alias": "11:05"}[route]
        state = scheduled_recovery_state(home, slot=f"2026-12-14T{minute}+08:00")

    def no_ui(**kwargs):
        pytest.fail("unverified round reached the WeChat process resolver")

    now = datetime.fromisoformat("2026-12-14T11:10:00+08:00")
    with pytest.raises((OSError, ValueError)):
        helper.recover_unresponsive_window(
            state, open_script=SCRIPTS_DIR / "open_trend_pro.swift",
            clock=lambda: now, main_pid_resolver=no_ui,
        )
    assert not state.exists()


@pytest.mark.parametrize("condition", [
    "normal", "two-targets", "foreground-changed", "login-alongside-main",
    "close-failed", "already-open", "open-timeout", "same-window",
    "interrupted", "pause-after-close", "legacy-first", "close-probe-unavailable",
    "reopen-target-unverified", "different-window-number", "async-close",
    "close-target-unverified", "close-different-window",
])
def test_recover_unresponsive_enforces_identity_limits_and_safety_gates(
    tmp_path, monkeypatch, condition,
):
    monkeypatch.syspath_prepend(str(SERVICE_ROOT / "host"))
    import daily_wechat_probe as helper

    home = tmp_path.resolve()
    home.chmod(0o700)
    monkeypatch.setenv("HOME", str(home))
    state = scheduled_recovery_state(home)
    now = datetime.fromisoformat("2026-12-14T11:01:00+08:00")
    target = dict(
        pid=102, window_number=42, layer=0, owner="WeChat", name="趋势动物Pro",
        is_onscreen=True,
    )
    main = target | {"pid": 101, "window_number": 7, "name": "微信",
                     "width": 920, "height": 680}
    login = main | {"window_number": 8, "width": 450, "height": 480}
    ui = SimpleNamespace(windows=[target, main], at=0.0, next_status=None)
    actions = []
    absence_checks = []

    def probe(*, expected_pid, timeout=3.0, absent_window_key=None):
        assert expected_pid == 101
        if absent_window_key is not None:
            absence_checks.append((absent_window_key, ui.at))
        if ui.next_status:
            status = ui.next_status
            ui.next_status = None
            return helper.ProbeResult(status)
        processes = f"101 1 {OFFICIAL_WECHAT} official\n102 101 helper helper\n"
        return helper.probe_wechat_window(
            timeout=timeout, expected_pid=expected_pid,
            absent_window_key=absent_window_key, ps_runner=_fake_ps(processes),
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda: ui.windows,
        )

    def close(pid, key, *, timeout):
        assert 0 < timeout <= 1
        assert (pid, key) == (101, "102:42")
        actions.append("close")
        if condition == "interrupted":
            raise KeyboardInterrupt
        if condition == "close-failed":
            return False
        if condition == "close-target-unverified":
            ui.windows = [target, target | {"window_number": 25}, main]
        elif condition == "close-different-window":
            ui.windows = [target | {"window_number": 25}, main]
        elif condition != "async-close":
            ui.windows = [main]
        if condition == "close-probe-unavailable":
            ui.next_status = "probe_unavailable"
        if condition == "pause-after-close":
            evidence = home / ".local/share/trend-animals/reports/_evidence"
            visual = evidence / ".hourly-visual.json"
            visual.parent.mkdir(mode=0o700, parents=True)
            visual.write_text('{"qr_cleanup_pending":true}')
            visual.chmod(0o600)
        return True

    def reopen(script, *, timeout):
        assert 0 < timeout <= 1
        assert script == SCRIPTS_DIR / "open_trend_pro.swift"
        actions.append("reopen")
        if condition == "open-timeout":
            raise subprocess.TimeoutExpired("swift", timeout)
        number = 42 if condition == "same-window" else 43
        ui.windows = [target | {"window_number": number}, main]
        if condition == "reopen-target-unverified":
            ui.next_status = "window_target_unverified"
        return {
            "status": "already_open" if condition == "already-open" else "opened",
            "window_number": 99 if condition == "different-window-number" else number,
        }

    def sleep(delay):
        ui.at += delay
        if condition == "async-close" and ui.at == 0.5:
            ui.windows = [main]

    claim = dict(
        executable=OFFICIAL_WECHAT, wechat_pid=101,
        authorized=True, logged_in=True, security_prompt=False, host_reverify=False,
        target="趋势动物Pro", approved_window_key="102:42",
        foreground_window_key="102:42",
        minimize_restore_attempts=1, symptom="unresponsive",
        close_menu_action="performClose:",
    )
    if condition == "legacy-first":
        claim.update(scheduled_adjustment(helper, home, state, now))
        assert helper.unresponsive_recovery(
            "claim", state, claim, probe=probe, clock=lambda: now,
        ) == "close_once"
    elif condition == "two-targets":
        ui.windows.insert(1, target | {"window_number": 25})
    elif condition == "foreground-changed":
        ui.windows.reverse()
    elif condition == "login-alongside-main":
        ui.windows.append(login)

    options = dict(
        probe=probe, main_pid_resolver=lambda **kwargs: 101,
        closer=close, reopener=reopen,
        open_script=SCRIPTS_DIR / "open_trend_pro.swift", clock=lambda: now,
        monotonic_clock=lambda: ui.at, sleep=sleep,
        total_timeout=1, poll_interval=0.25,
    )
    def recover():
        return helper.recover_unresponsive_window(state, **options)

    if condition == "interrupted":
        with pytest.raises(KeyboardInterrupt):
            recover()
        assert recover()["status"] == "stopped"
    elif condition in {"normal", "async-close"}:
        assert recover() == {
            "status": "recovered", "old_window_key": "102:42",
            "new_window_key": "102:43",
        }
        assert recover()["status"] == "stopped"
    else:
        assert recover()["status"] == "stopped"
        assert recover()["status"] == "stopped"
    with pytest.raises(ValueError):
        helper.unresponsive_recovery(
            "claim", state, claim, probe=probe, clock=lambda: now,
        )
    if condition in {
        "normal", "async-close", "already-open", "open-timeout", "same-window",
        "reopen-target-unverified", "different-window-number",
    }:
        assert actions == ["close", "reopen"]
    elif condition in {
        "close-failed", "interrupted", "pause-after-close", "close-probe-unavailable",
        "close-target-unverified", "close-different-window",
    }:
        assert actions == ["close"]
    else:
        assert actions == []
    if condition in {
        "close-probe-unavailable", "close-target-unverified", "close-different-window",
        "reopen-target-unverified",
    }:
        assert ui.at == 0
    if condition == "async-close":
        assert absence_checks == [("102:42", 0.5)]

    if condition == "normal":
        monkeypatch.setitem(sys.modules, "daily_release", None)
        calls = []

        def fixed_script(path, *, open_script, **_):
            calls.append((path, open_script))
            return {"status": "recovered"}

        adjustment = state.with_name("proof.json")
        proof = scheduled_adjustment(helper, home, state, now)
        helper.write_probe_state(adjustment, proof)
        monkeypatch.setattr(helper, "datetime", type("Clock", (datetime,), {
            "now": classmethod(lambda cls, tz=None: now.astimezone(tz)),
        }))
        monkeypatch.setattr(helper, "official_wechat_main", lambda **_: 101)
        monkeypatch.setattr(helper, "probe_wechat_window",
                            lambda **_: helper.ProbeResult("window_visible", "102:42"))
        monkeypatch.setattr(helper, "recover_unresponsive_window", fixed_script)
        monkeypatch.setattr(sys, "argv", [
            "daily_wechat_probe.py", "recover-unresponsive", "--state", str(state),
            "--proof", str(adjustment),
        ])
        assert helper.main() == 0
        assert calls == [(state, SCRIPTS_DIR / "open_trend_pro.swift")]
        monkeypatch.setitem(sys.modules, "daily_release", SimpleNamespace(
            SERVICE_ROOT=SERVICE_ROOT,
        ))
        monkeypatch.setattr(
            helper, "__file__", str(home / helper.CONFIG_DIR / "daily_wechat_probe.py"),
        )
        assert helper.main() == 0
        assert calls == [(state, SCRIPTS_DIR / "open_trend_pro.swift")] * 2
        sys.argv.extend(["--open-script", "/tmp/foreign.swift"])
        with pytest.raises(SystemExit, match="2"):
            helper.main()


def test_unresponsive_window_recovery_is_bounded_and_identity_checked(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.syspath_prepend(str(SERVICE_ROOT / "host"))
    from daily_wechat_probe import (
        ProbeResult,
        probe_wechat_window,
        unresponsive_recovery,
    )

    tmp_path = tmp_path.resolve()
    tmp_path.chmod(0o700)
    monkeypatch.setenv("HOME", str(tmp_path))
    state = tmp_path / "unresponsive-recovery.json"
    now = datetime.fromisoformat("2026-12-14T11:00:00+08:00")
    claim = {
        "executable": OFFICIAL_WECHAT,
        "wechat_pid": 101,
        "authorized": True,
        "logged_in": True,
        "security_prompt": False,
        "host_reverify": False,
        "target": "趋势动物Pro",
        "approved_window_key": "101:42",
        "foreground_window_key": "101:42",
        "minimize_restore_attempts": 1,
        "symptom": "still_loading",
        "close_menu_action": "performClose:",
    }

    def fake(status, key=None):
        def probe(*, expected_pid, absent_window_key=None):
            assert expected_pid == 101
            if absent_window_key is not None:
                assert absent_window_key == "101:42"
            return ProbeResult(status, window_key=key)

        return probe

    def check(action, path, proof, probe):
        return unresponsive_recovery(
            action, path, proof, probe=probe, clock=lambda: now
        )

    visible, absent, reopened = (
        fake("window_visible", "101:42"),
        fake("mini_program_closed"),
        fake("window_visible", "101:43"),
    )
    for denied in (
        {"authorized": False},
        {"logged_in": False},
        {"security_prompt": True},
        {"host_reverify": True},
        {"minimize_restore_attempts": 0},
        {"foreground_window_key": "101:99"},
        {"target": "Other"},
        {"close_menu_action": "shortcut"},
        {"symptom": "responsive"},
        {"executable": "/Applications/Other.app/Contents/MacOS/WeChat"},
    ):
        with pytest.raises(ValueError):
            check("claim", state, claim | denied, visible)
        assert not state.exists()
    for probe in (absent, reopened, fake("window_target_unverified")):
        with pytest.raises(ValueError):
            check("claim", state, claim, probe)
        assert not state.exists()

    window = {
        "pid": 101,
        "window_number": 42,
        "layer": 0,
        "owner": "WeChat",
        "name": "趋势动物Pro",
        "is_onscreen": True,
    }

    def window_probe(windows, **options):
        return probe_wechat_window(
            ps_runner=_fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"),
            screen_capture_preflight=lambda: True,
            window_list_provider=lambda: windows,
            expected_pid=101,
            **options,
        )

    assert window_probe([window]).window_key == "101:42"
    assert window_probe([window, window | {"window_number": 43}]).status == (
        "window_target_unverified"
    )
    assert (
        window_probe([window | {"name": "Loading"}], absent_window_key="101:42").status
        == "window_target_unverified"
    )
    main = window | {"window_number": 7, "name": "微信", "width": 920, "height": 680}
    assert (
        window_probe([main], absent_window_key="101:42").status == "mini_program_closed"
    )

    assert check("claim", state, claim, visible) == "close_once"
    with pytest.raises(ValueError):
        check("claim", state, claim, visible)

    closed = claim | {"close_performed": True, "foreground_window_key": None}
    assert check("closed", state, closed, absent) == "reopen_once"
    with pytest.raises(ValueError):
        check("closed", state, closed, absent)
    checked = claim | {
        "foreground_window_key": "101:43",
        "reopen_status": "opened",
        "board_group": "金融资产",
        "board_refreshed": True,
        "overlapping_rows": 1,
        "board_observed_at": now.isoformat(),
    }
    assert check("verify", state, checked, reopened) == "recovered"
    with pytest.raises(ValueError):
        check("claim", state, claim, visible)

    for index, (action, evidence, probe) in enumerate(
        (
            ("closed", closed, visible),
            ("closed", closed | {"security_prompt": True}, absent),
            ("verify", checked | {"overlapping_rows": 0}, reopened),
            ("verify", checked | {"foreground_window_key": "101:42"}, visible),
            (
                "verify",
                checked | {"board_observed_at": "2026-12-14T10:59:00+08:00"},
                reopened,
            ),
        )
    ):
        failed = tmp_path / f"attempt-{index}.json"
        check("claim", failed, claim, visible)
        if action == "verify":
            check("closed", failed, closed, absent)
        with pytest.raises(ValueError):
            check(action, failed, evidence, probe)
        with pytest.raises(ValueError):
            check("claim", failed, claim, visible)


def test_recovery_rechecks_frontmost_and_host_authority(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(SERVICE_ROOT / "host"))
    from daily_wechat_probe import probe_wechat_window, unresponsive_recovery

    home = tmp_path.resolve()
    home.chmod(0o700)
    monkeypatch.setenv("HOME", str(home))
    now = datetime.fromisoformat("2026-12-14T11:00:00+08:00")
    config = home / ".config/trend-animals/daily-state"
    config.mkdir(mode=0o700, parents=True)
    probe_state = config / "wechat-probe-state.json"
    visual = home / ".local/share/trend-animals/reports/_evidence/.hourly-visual.json"
    visual.parent.mkdir(mode=0o700, parents=True)
    proof = {
        "executable": OFFICIAL_WECHAT,
        "wechat_pid": 101,
        "authorized": True,
        "logged_in": True,
        "security_prompt": False,
        "host_reverify": False,
        "target": "趋势动物Pro",
        "approved_window_key": "101:42",
        "foreground_window_key": "101:42",
        "minimize_restore_attempts": 1,
        "symptom": "unresponsive",
        "close_menu_action": "performClose:",
    }
    target = {
        "pid": 101,
        "window_number": 42,
        "layer": 0,
        "owner": "WeChat",
        "name": "趋势动物Pro",
        "is_onscreen": True,
    }
    main = target | {"window_number": 7, "name": "微信", "width": 920, "height": 680}

    def check(phase, path, evidence, windows):
        def probe(**options):
            return probe_wechat_window(
                ps_runner=_fake_ps(f"101 1 {OFFICIAL_WECHAT} {OFFICIAL_WECHAT}\n"),
                screen_capture_preflight=lambda: True,
                window_list_provider=lambda: windows,
                **options,
            )

        return unresponsive_recovery(
            phase, path, evidence, probe=probe, clock=lambda: now
        )

    def write(path, payload):
        path.write_text(json.dumps(payload))
        path.chmod(0o600)

    state = home / "ordinary.json"
    with pytest.raises(ValueError, match="foreground"):
        check("claim", state, proof, [main, target])
    assert not state.exists()
    write(
        probe_state,
        {
            "schema": 1,
            "reverify": {
                "outcome": "dispatched",
                "token": "1" * 32,
                "issued_at": "2026-12-14T10:55:00+08:00",
                "expires_at": "2026-12-14T11:30:00+08:00",
            },
        },
    )
    with pytest.raises(ValueError, match="reverify"):
        check("claim", state, proof, [target, main])
    assert not state.exists()
    write(probe_state, {"schema": 1})
    write(visual, {"login_blocked": True})
    with pytest.raises(ValueError, match="paused"):
        check("claim", state, proof, [target, main])
    assert not state.exists()
    write(visual, {})
    write(probe_state, {
        "schema": 1, "active_incident": {"latest_kind": "login_blocked"},
    })
    with pytest.raises(ValueError, match="paused"):
        check("claim", state, proof, [target, main])
    assert not state.exists()
    write(probe_state, {"schema": 1})
    assert check("claim", state, proof, [target, main]) == "close_once"
    closed = proof | {"close_performed": True, "foreground_window_key": None}
    with pytest.raises(ValueError):
        check("closed", state, closed, [])
    assert json.loads(state.read_bytes())["status"] == "stopped"

    alternate = home / "changed-key.json"
    assert check("claim", alternate, proof, [target, main]) == "close_once"
    with pytest.raises(ValueError):
        check("closed", alternate, closed | {"approved_window_key": "101:7"}, [main])
    assert json.loads(alternate.read_bytes())["status"] == "stopped"

    verified = home / "verified.json"
    assert check("claim", verified, proof, [target, main]) == "close_once"
    assert check("closed", verified, closed, [main]) == "reopen_once"
    assert json.loads(verified.read_bytes())["window_key"] == "101:42"
