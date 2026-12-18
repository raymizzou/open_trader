"""Offline checks at the host scheduler, notification and visual CLI boundaries."""

import errno
import fcntl
import json
import os
import re
import runpy
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from test_daily_tab_schedule import board, group, run_capture_command
from test_daily_tab_schedule import host as schedule_host
from test_daily_tab_schedule import replacement as schedule_replacement

host = schedule_host
replacement = schedule_replacement


def test_hourly_and_fallback_prompts_enforce_recovery_gating_single_link_and_precommit_retry(  # noqa: E501
    host,
):
    launcher = host.launcher
    at = datetime.fromisoformat("2026-12-02T08:00:00+08:00")
    day, launch = "2026-12-02", "1" * 32
    args = host.home, day, launch, at
    normal = launcher.hourly_prompt(*args)
    disabled = launcher.hourly_prompt(*args, recovery_allowed=False)
    reverify = launcher.reverify_prompt(*args, token="verified-token")
    fallback = launcher.available_evidence_prompt(*args, "mini_program_closed")
    commands = [
        shlex.split(line) for line in normal.splitlines()
        if " recover-collection --state " in line
    ]
    [command] = commands
    assert Path(command[1]).name == "daily_wechat_probe.py"
    assert command[-2:] == ["--proof", "<本轮私有证明>"]
    state = Path(command[-3])
    assert state.is_absolute() and state.name == "unresponsive-recovery.json"
    assert day in str(state) and launch in str(state)
    delayed = launcher.hourly_prompt(host.home, day, launch, at + timedelta(minutes=8))
    assert shlex.split(next(line for line in delayed.splitlines()
                            if " recover-collection --state " in line)) == command
    assert "两次无响应" in normal and "最小化调出一次" in normal
    assert "母榜已读全" in normal and "pending" in normal
    for prompt in (disabled, reverify, fallback):
        assert "recover-unresponsive" not in prompt
        assert "recover-collection" not in prompt
        assert "reopen-after-login" not in prompt
    for prompt in (normal, fallback):
        assert "独立的 0600 单链接" in prompt and "禁止硬链接" in prompt
        assert "历史同名硬链接" in prompt and "保留历史文件" in prompt
        assert "新文件名" in prompt and "观察时间和摘要" in prompt
        assert "首次调用前" in prompt and "提交前明确失败" in prompt
        assert "latest-revision.json" in prompt and "publication-pending.json" in prompt
        assert "目标 vNN/" in prompt and "无并发发布者" in prompt
        assert "最多补跑一次" in prompt and "重启不重置" in prompt
        assert "结果未知" in prompt and "已提交" in prompt and "禁止重放" in prompt


def pause_visual(host):
    host.tick("2026-12-01T16:00:00")
    result = host.skill("board", {
        "observed_at": "2026-12-01T16:04+08:00",
        "blocker": "login_security", "source": "fixture/visible-security-prompt",
        "rows": [], "page_timestamp": "2026-12-01T16:00+08:00",
    })
    assert result["status"] == "login_security"


def test_hourly_login_refresh_until_recovered(host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    assert host.skill("probe", {
        "observed_at": "2026-12-01T16:03:00+08:00",
        "blocker": "login_security", "source": "fixture/routine-login",
    })["status"] == "login_security"
    probe = ProbeResult("mini_program_closed", login_window_visible=True)
    monkeypatch.setattr(host.launcher, "probe_wechat_window", lambda: probe)
    original, _ = host.actions.events[0]
    for index, slot in enumerate((
        "2026-12-01T17:00:00", "2026-12-01T18:00:00", "2026-12-02T00:00:00",
    ), start=2):
        assert host.tick(slot) == "scheduled notice submitted"
        assert len(host.actions.events) == index
        terminal, notice = host.actions.events[-1]
        assert terminal == original
        assert "capture_wechat_qr.py capture --refresh" in notice
        assert host.tick(slot) == "slot already handled"
        assert len(host.actions.events) == index

    probe = ProbeResult("window_visible", window_key="11:42")
    evidence = board(
        "2026-12-02T00:05:00", "2026-12-02T00:00+08:00", [group("美元")],
    )
    assert host.skill("recover", evidence | {
        "remote_recovery": {"mode": "direct", "window_visible": True},
    })["status"] == "recovered"
    assert host.tick("2026-12-02T01:00:00") == "scheduled notice submitted"
    assert "capture_wechat_qr.py capture --refresh" not in host.actions.events[-1][1]
    assert grant_state(host)["active_incident"] is None


def test_hourly_recovery_handoff(host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    host.tick("2026-12-01T16:00:00")
    assert host.skill("probe", {
        "observed_at": "2026-12-02T14:03:00+08:00",
        "blocker": "login_security", "source": "fixture/routine-login",
    }, slot="2026-12-02T14:00+08:00")["status"] == "login_security"
    probe = ProbeResult("mini_program_closed", login_window_visible=True)
    monkeypatch.setattr(host.launcher, "probe_wechat_window", lambda: probe)
    assert host.tick("2026-12-02T15:00:00") == "scheduled notice submitted"
    old_terminal, old_prompt = host.actions.events[-1]
    assert "capture_wechat_qr.py capture --refresh" in old_prompt

    probe = ProbeResult("mini_program_closed")

    def reopen_after_scan(**_):
        nonlocal probe
        probe = ProbeResult("window_visible", "11:42")
        return True

    monkeypatch.setattr(host.launcher, "reopen_wechat_window", reopen_after_scan)
    assert host.tick("2026-12-02T16:00:00").startswith("tab created")
    assert len(host.actions.events) == 3
    new_terminal, new_prompt = host.actions.events[-1]
    assert new_terminal != old_terminal
    assert new_prompt.startswith(
        "Initialize the scheduled daily session for 2026-12-03"
    )
    assert "只读检查" in new_prompt and "capture_wechat_qr.py" not in new_prompt
    assert "deliver_qr.py" not in new_prompt and "金融资产" in new_prompt
    assert host.tick("2026-12-02T16:00:00") == "slot already handled"

    evidence = board(
        "2026-12-02T16:05:00", "2026-12-02T16:00+08:00", [group("美元")],
    )
    proof = {"mode": "qr", "window_visible": True}
    assert host.skill("recover", evidence | {
        "remote_recovery": proof,
    })["status"] == "recovery_unverified"
    assert host.skill("recover", evidence | {
        "remote_recovery": proof | {"qr_cleanup_verified": True},
    })["status"] == "recovered"
    assert host.skill("status", {})["status"] == "ready"
    assert grant_state(host)["active_incident"] is None
    assert host.tick("2026-12-02T17:00:00") == "scheduled notice submitted"
    assert host.actions.events[-1][0] == new_terminal

    assert host.skill("probe", {
        "observed_at": "2026-12-03T15:04:00+08:00",
        "blocker": "login_security", "source": "fixture/routine-login",
    }, slot="2026-12-03T15:00+08:00")["status"] == "login_security"
    assert host.tick("2026-12-03T17:00:00").startswith("tab created")
    last_terminal, last_prompt = host.actions.events[-1]
    assert last_terminal not in (old_terminal, new_terminal)
    assert last_prompt.startswith(
        "Initialize the scheduled daily session for 2026-12-04"
    )
    assert "recover --reverify-token" in last_prompt
    assert "capture_wechat_qr.py" not in last_prompt


@pytest.mark.parametrize(("already_paused", "handoff"), [
    pytest.param(False, "visible", id="first"),
    pytest.param(True, "visible", id="retry"),
    pytest.param(True, "cleaned", id="cleaned-retry"),
    pytest.param(True, "unavailable", id="unavailable-retry"),
])
def test_qr_cleanup_pending_survives_hourly_handoff(
    host, monkeypatch, redeem, already_paused, handoff,
):
    from daily_wechat_probe import ProbeResult

    host.tick("2026-12-01T16:00:00")
    if already_paused:
        assert host.skill("probe", {
            "observed_at": "2026-12-02T14:03:00+08:00",
            "blocker": "login_security", "source": "fixture/routine-login",
        }, slot="2026-12-02T14:00+08:00")["status"] == "login_security"
    probe = ProbeResult("mini_program_closed", login_window_visible=True)
    monkeypatch.setattr(host.launcher, "probe_wechat_window", lambda: probe)
    assert host.tick("2026-12-02T15:00:00") == "scheduled notice submitted"
    old_terminal, _ = host.actions.events[-1]
    blocker = {
        "observed_at": "2026-12-02T15:05:00+08:00",
        "blocker": "login_security", "source": "fixture/unverified-qr-cleanup",
        "qr_cleanup_pending": True,
    }
    if already_paused:
        result = host.skill("recover", blocker | {"refresh_blocker": True})
    else:
        result = host.skill("probe", blocker)
    assert result["status"] == "login_security"
    assert host.skill("status", {}) == {
        "status": "login_security", "qr_cleanup_pending": True,
    }
    if handoff == "cleaned":
        assert host.skill("recover", {
            "observed_at": "2026-12-02T15:07:00+08:00",
            "blocker": "login_security", "source": "fixture/confirmed-original-cleanup",
            "refresh_blocker": True,
            "remote_recovery": {
                "mode": "qr", "qr_cleanup_verified": True,
                "pending_qr_cleanup_verified": True,
            },
        })["status"] == "login_security"
        assert host.skill("status", {}) == {"status": "login_security"}
    if handoff == "unavailable":
        assert host.tick("2026-12-02T16:00:00").startswith("tab created")
        new_terminal, notice = host.actions.events[-1]
        assert new_terminal != old_terminal and "capture_wechat_qr.py" not in notice
        assert host.tick("2026-12-02T17:00:00") == "visual checks paused"
        assert len(host.actions.events) == 3
        return

    probe = ProbeResult("window_visible", window_key="11:42")
    assert host.tick("2026-12-02T16:00:00").startswith("tab created")
    new_terminal, notice = host.actions.events[-1]
    assert new_terminal != old_terminal
    token = grant_state(host)["reverify"]["token"]
    assert token and f"recover --reverify-token {token}" in notice

    evidence = board(
        "2026-12-02T16:05:00", "2026-12-02T16:00+08:00", [group("美元")],
    )
    qr = {"mode": "qr", "window_visible": True}
    now = "2026-12-02T16:06+08:00"
    if handoff == "cleaned":
        assert redeem(host, token, evidence, now=now)["status"] == "recovered"
        return
    for invalid in (
        {},
        {"remote_recovery": qr | {"qr_cleanup_verified": False}},
        {"remote_recovery": {"mode": "direct", "window_visible": True}},
        {"manual_confirmation": True},
        {"remote_recovery": qr | {"qr_cleanup_verified": True}},
    ):
        assert redeem(host, token, evidence | invalid, now=now)[
            "status"
        ] == "recovery_unverified"
    assert host.skill("recover", evidence | {"manual_confirmation": True})[
        "status"
    ] == "recovery_unverified"
    assert "qr_cleanup_pending" in notice and "capture_wechat_qr.py" not in notice
    assert host.skill("status", {}) == {
        "status": "login_security", "qr_cleanup_pending": True,
    }
    state_path = host.root / "reports/_evidence/.hourly-visual.json"
    state = json.loads(state_path.read_text())
    assert {k: v for k, v in state.items() if k.startswith("qr_")} == {
        "qr_cleanup_pending": True,
    }
    proof = {"remote_recovery": qr | {
        "qr_cleanup_verified": True, "pending_qr_cleanup_verified": True,
    }}
    assert redeem(host, token, evidence | proof, now=now)["status"] == "recovered"
    assert host.skill("status", {}) == {"status": "ready"}
    assert "qr_cleanup_pending" not in json.loads(state_path.read_text())


@pytest.mark.parametrize(("at", "slot"), [
    ("08:27", "08:27"), ("08:27", "07:00"), ("10:45", "08:00"),
    ("16:15", "08:00"),
])
def test_manual_recovery_accepts_current_evidence_outside_the_slot(host, at, slot):
    pause_visual(host)
    state = host.root / "reports/_evidence/.hourly-visual.json"
    host.write_private(state, json.loads(state.read_text()) | {
        "completed": {"美元": ["page", "prior"]},
        "page_timestamp": "2026-12-01T10:00:00+08:00",
        "active": {"launch": "a" * 32}, "other": "preserved",
    })
    payload = board(
        f"2026-12-02T{at}:00", "2026-12-02T08:00+08:00", [group("美元")],
    )
    assert host.skill(
        "recover", payload | {"manual_confirmation": True},
        slot=f"2026-12-02T{slot}+08:00",
    )["status"] == "recovered"
    recovered = json.loads(state.read_text())
    hour = at[:2] + ":00"
    assert recovered["slot"] == f"2026-12-02T{hour}+08:00"
    assert recovered["login_blocked"] is False
    assert recovered["completed"] == {"美元": ["page", "prior"]}
    assert recovered["page_timestamp"] == "2026-12-01T10:00:00+08:00"
    assert recovered["last_verified_observed_at"] == payload["observed_at"]
    assert recovered["other"] == "preserved"
    assert "active" not in recovered and "blocked_at" not in recovered

    # The 16:00 board belongs to the next report day; recovery may use T's receipt.
    if hour == "16:00":
        host.tick("2026-12-02T16:00:00")
    next_board = payload | {"observed_at": f"2026-12-02T{at}:30+08:00"}
    assert host.skill("board", next_board, slot=f"2026-12-02T{hour}+08:00")[
        "status"
    ] in {"baseline", "current", "partial"}


@pytest.mark.parametrize("change", [
    {"group": "全国房产"},
    {"manual_confirmation": None},
    {"observed_at": "2026-12-01T16:04+08:00",
     "page_timestamp": "2026-12-01T16:00+08:00"},
    {"page_timestamp": "2026-12-02T09:00+08:00"},
])
def test_manual_recovery_preserves_pause_if_evidence_is_invalid(host, change):
    pause_visual(host)
    payload = board(
        "2026-12-02T08:27:00", "2026-12-02T08:00+08:00", [group("美元")],
    )
    payload = payload | {"manual_confirmation": True} | change
    if payload["manual_confirmation"] is None:
        del payload["manual_confirmation"]
    assert host.skill("recover", payload)["status"] == "recovery_unverified"
    assert host.skill("status", {})["status"] == "login_security"


@pytest.mark.parametrize("mode", ["direct", "qr"])
def test_remote_recovery_unpauses_only_with_verified_window_and_qr_cleanup(host, mode):
    pause_visual(host)
    assert host.skill("status", {}) == {"status": "login_security"}

    visual = host.root / "reports/_evidence/.hourly-visual.json"
    probe = host.state / "wechat-probe-state.json"
    host.write_private(probe, {
        "schema": 1,
        "active_incident": {"kind": "login_blocked"},
        "last_reopen_blocked_at": "2026-12-01T16:04:00+08:00",
        "morning_refresh": {"outcome": "dispatched"},
        "hourly_refresh": {"outcome": "dispatched"},
    })
    refresh = {
        "observed_at": "2026-12-02T08:03:00+08:00",
        "blocker": "login_security",
        "source": "fixture/visible-slider",
        "refresh_blocker": True,
        "hard_stop": True,
    }
    assert host.skill("recover", refresh)["status"] == "login_security"
    assert host.skill("status", {}) == {"status": "login_security", "hard_stop": True}
    blocked = json.loads(visual.read_text())
    assert blocked["blocked_at"] == refresh["observed_at"]
    assert blocked["slot"] == "2026-12-02T08:00+08:00"
    assert host.skill("recover", refresh | {"hard_stop": False})[
        "status"
    ] == "login_security"
    assert json.loads(visual.read_text()) == blocked

    evidence = board(
        "2026-12-02T08:07:00", "2026-12-02T08:00+08:00", [group("美元")],
    )
    proof = {"mode": "qr", "window_visible": True}
    for invalid in (
        {"remote_recovery": proof},
        {"remote_recovery": proof | {"qr_cleanup_verified": False}},
        {"remote_recovery": proof | {"qr_cleanup_verified": 1}},
        {"remote_recovery": {"mode": "direct", "window_visible": False}},
        {"remote_recovery": {"mode": "other", "window_visible": True}},
        {"remote_recovery": proof | {"qr_cleanup_verified": True},
         "observed_at": refresh["observed_at"]},
        {"remote_recovery": proof | {"qr_cleanup_verified": True}, "group": "全国房产"},
    ):
        assert host.skill("recover", evidence | invalid)[
            "status"
        ] == "recovery_unverified"
        assert json.loads(visual.read_text()) == blocked
        assert grant_state(host)["active_incident"] == {"kind": "login_blocked"}

    valid = {"mode": mode, "window_visible": True}
    if mode == "qr":
        valid["qr_cleanup_verified"] = True
    payload = evidence | {"remote_recovery": valid}
    assert host.skill("recover", payload, extra=("--reverify-token", "a" * 32))[
        "status"
    ] == "recovery_unverified"
    assert host.skill("recover", payload)["status"] == "recovered"
    state = json.loads(visual.read_text())
    assert state["login_blocked"] is False
    assert not {"login_hard_stop", "blocked_at", "active"}.intersection(state)
    probe_state = grant_state(host)
    assert probe_state["active_incident"] is None
    assert not {
        "last_reopen_blocked_at", "morning_refresh", "hourly_refresh",
    }.intersection(probe_state)
    assert host.skill("status", {}) == {"status": "ready"}


def test_manual_recovery_rejects_an_old_report_day(host):
    pause_visual(host)
    payload = board(
        "2026-12-04T08:27:00", "2026-12-04T08:00+08:00", [group("美元")],
    )
    host.skill(
        "recover", payload | {"manual_confirmation": True},
        expected_error="visual recovery is outside the original report day or launch",
    )
    assert host.skill("status", {})["status"] == "login_security"


@pytest.mark.parametrize("action", ["status", "board", "members"])
def test_normal_visual_actions_still_require_an_hour_boundary(host, action):
    pause_visual(host)
    host.skill(
        action, {"group": "美元", "observed_at": "2026-12-01T16:30+08:00"},
        slot="2026-12-01T16:30+08:00", expected_error="invalid original report day",
    )


@pytest.mark.parametrize("action", ["board", "members"])
def test_observations_still_expire_at_the_end_of_the_hour(host, action):
    pause_visual(host)
    host.skill(
        action, {"group": "美元", "observed_at": "2026-12-01T17:00+08:00"},
        expected_error="visual evidence is outside its slot",
    )


@pytest.mark.parametrize("delivery", ["idle", "tab_busy", "unknown", "missing"])
def test_outage_dispatches_tab_recovery_once_per_incident_and_retries_busy_tab(
    host, monkeypatch, delivery,
):
    from daily_wechat_probe import ProbeResult

    if delivery != "missing":
        assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    reopened = []
    monkeypatch.setattr(
        host.launcher, "reopen_wechat_window", lambda **_: reopened.append(True),
    )
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: ProbeResult(
            "mini_program_closed", login_window_visible=delivery != "tab_busy",
        ),
    )

    def assert_reserved():
        assert grant_state(host)["active_incident"]["recovery_outcome"] == "dispatched"

    host.actions.on_send = assert_reserved
    if delivery == "missing":
        host.actions.on_tab_mutation = lambda _: assert_reserved()
        first = host.tick("2026-12-02T07:00:00")
        assert first.startswith("tab created")
        assert len(host.actions.tabs) == 1
    else:
        host.actions.status = "working" if delivery == "tab_busy" else "idle"
        host.actions.send_timeout = delivery == "unknown"
        first = host.tick("2026-12-01T17:00:00")
        if delivery == "tab_busy":
            assert first == "original tab busy"
            assert reopened == []
            incident = grant_state(host)["active_incident"]
            assert incident["recovery_outcome"] == "tab_busy"
            assert len(host.actions.events) == 1
            host.actions.status = "idle"
            assert host.tick("2026-12-01T18:00:00") == "scheduled notice submitted"
        elif delivery == "unknown":
            assert first == "notice outcome unknown; slot reserved"
            host.actions.send_timeout = False
        else:
            assert first == "scheduled notice submitted"

    incident = grant_state(host)["active_incident"]
    assert incident["recovery_outcome"] == "dispatched"
    assert "wechat-remote-recovery/SKILL.md" in host.actions.events[-1][1]
    handled_hour = {
        "idle": "2026-12-01T17:00:00", "unknown": "2026-12-01T17:00:00",
        "tab_busy": "2026-12-01T18:00:00", "missing": "2026-12-02T07:00:00",
    }[delivery]
    events = list(host.actions.events)
    assert host.tick(handled_hour) == "slot already handled"
    assert host.actions.events == events
    if delivery != "missing":
        assert host.tick("2026-12-01T19:00:00") == "scheduled notice submitted"
        assert len(host.actions.events) == len(events) + 1
        assert "2026-12-01T19:00+08:00" in host.actions.events[-1][1]
        assert "capture_wechat_qr.py capture --refresh" in host.actions.events[-1][1]
    assert host.tick("2026-12-02T08:00:00") == "scheduled notice submitted"
    fallback = host.actions.events[-1][1]
    assert "恢复未完成时检查已有冻结视觉证据池" in fallback
    assert "held-exit-targets" in fallback and "publish-report" in fallback
    assert grant_state(host)["active_incident"]["id"] == incident["id"]


def test_opening_recovery_reserves_the_incident_before_creating_the_tab(
    host, monkeypatch,
):
    from daily_wechat_probe import ProbeResult

    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: ProbeResult("mini_program_closed", login_window_visible=True),
    )

    def assert_reserved(operation):
        assert operation == "tab.new"
        incident = grant_state(host)["active_incident"]
        assert incident["recovery_outcome"] == "dispatched"
        assert incident["recovery_dispatched_at"] == "2026-12-01T16:00:00+08:00"

    host.actions.on_tab_mutation = assert_reserved
    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    [(_, prompt)] = host.actions.events
    assert "wechat-remote-recovery/SKILL.md" in prompt
    assert host.tick("2026-12-01T16:00:00") == "slot already handled"
    assert len(host.actions.events) == 1
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    assert len(host.actions.tabs) == 1 and len(host.actions.events) == 2


def test_unavailable_probe_with_unreadable_ledger_only_wakes_for_observation(
    host, monkeypatch,
):
    from daily_wechat_probe import ProbeResult

    def unreadable(_path):
        raise OSError("probe ledger unavailable")

    monkeypatch.setattr(
        host.launcher, "probe_wechat_window", lambda: ProbeResult("probe_unavailable"),
    )
    monkeypatch.setattr(
        host.launcher.daily_wechat_probe, "read_probe_state", unreadable,
    )
    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    assert host.tick("2026-12-01T18:00:00") == "scheduled notice submitted"
    assert len(host.actions.events) == 3
    for _, prompt in host.actions.events:
        assert "只核实当前可见的小程序" in prompt
        assert "wechat-remote-recovery" not in prompt
        assert "capture_wechat_qr.py" not in prompt


@pytest.mark.parametrize("failure", ["not_executed", "locked", "unknown"])
def test_original_creation_retries_only_when_confirmed_not_sent(
    host, monkeypatch, failure,
):
    from daily_wechat_probe import ProbeResult

    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: ProbeResult("mini_program_closed", login_window_visible=True),
    )
    slot = "2026-12-02T07:00:00"
    guard = host.root / ".dispatch/trend507-2026-12-02"
    if failure == "locked":
        guard.parent.mkdir(mode=0o700, parents=True)
        with guard.with_suffix(".lock").open("a") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert host.tick(slot) == "dispatch already in progress; launch skipped"
    else:
        app = str(host.home / ".local/bin/herdr-app")

        def fail_startup(operation):
            assert operation == "tab.new"
            if failure == "not_executed":
                raise FileNotFoundError(errno.ENOENT, "cli missing in fixture", app)
            raise subprocess.TimeoutExpired(["herdr-app", operation], 10)

        host.actions.on_tab_mutation = fail_startup
        error_type = (
            host.launcher.HerdrNotExecuted if failure == "not_executed"
            else host.launcher.DispatchError
        )
        message = (
            "could not execute herdr-app" if failure == "not_executed"
            else "dispatch outcome unknown"
        )
        with pytest.raises(error_type, match=message):
            host.tick(slot)
    assert host.actions.events == []
    assert guard.with_suffix(".attempted").exists() is (failure == "unknown")
    host.actions.on_tab_mutation = lambda _: None
    if failure == "unknown":
        assert grant_state(host)["active_incident"]["recovery_outcome"] == "dispatched"
        assert host.tick("2026-12-02T09:00:00") == (
            "launch outcome unknown; day reserved"
        )
        assert host.actions.events == []
    else:
        assert grant_state(host)["active_incident"]["recovery_outcome"] == "tab_busy"
        assert host.tick("2026-12-02T09:00:00").startswith("tab created")
        [(_, prompt)] = host.actions.events
        assert "wechat-remote-recovery/SKILL.md" in prompt


@pytest.mark.parametrize(
    "delivery", ["sent", "busy", "unknown", "hard_stop", "missing"],
)
def test_morning_0800_dispatches_single_qr_refresh_unless_hard_stopped(
    host, monkeypatch, delivery,
):
    from daily_wechat_probe import ProbeResult

    blocked_at = "2026-12-02T02:03:00+08:00"
    hard_stop = delivery == "hard_stop"
    if delivery == "missing":
        host.write_private(host.root / "reports/_evidence/.hourly-visual.json", {
            "login_blocked": True,
            "blocked_at": blocked_at,
            "slot": "2026-12-02T02:00+08:00",
        })
    else:
        host.tick("2026-12-01T16:00:00")
        assert host.skill("probe", {
            "observed_at": blocked_at,
            "blocker": "login_security",
            "source": "fixture/login-prompt",
            "hard_stop": hard_stop,
        }, slot="2026-12-02T02:00+08:00")["status"] == "login_security"
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: ProbeResult(
            "wechat_not_running" if hard_stop else "mini_program_closed",
            login_window_visible=not hard_stop,
        ),
    )
    if hard_stop:
        def unexpected_reopen(**_):
            pytest.fail("must not reopen WeChat after a hard stop")

        monkeypatch.setattr(host.launcher, "reopen_wechat_window", unexpected_reopen)
    events = len(host.actions.events)
    host.actions.status = "working" if delivery == "busy" else "idle"
    host.actions.send_timeout = delivery == "unknown"

    def assert_reserved():
        reservation = grant_state(host)["hourly_refresh"]
        assert reservation["outcome"] == "dispatched"
        assert reservation["day"] == "2026-12-02"
        assert reservation["blocked_at"] == blocked_at

    host.actions.on_send = assert_reserved
    first = host.tick("2026-12-02T08:00:00")
    if hard_stop:
        assert first == "visual checks paused"
        assert len(host.actions.events) == events
        assert "hourly_refresh" not in grant_state(host)
    elif delivery == "busy":
        assert first == "original tab busy"
        assert len(host.actions.events) == events
        assert grant_state(host)["hourly_refresh"]["outcome"] == "tab_busy"
    else:
        if delivery == "missing":
            assert first.startswith("tab created")
        elif delivery == "unknown":
            assert first == "notice outcome unknown; slot reserved"
        else:
            assert first == "scheduled notice submitted"
        assert_reserved()
        assert len(host.actions.events) == events + 1
        prompt = host.actions.events[-1][1]
        for instruction in (
            "capture_wechat_qr.py capture --refresh --max-restarts 2",
            "refresh_baseline_qr_not_found", "deliver_qr.py feishu",
            "wait-login --timeout 120", "open_trend_pro.swift", "recover",
            "冻结视觉证据池", "held-exit-targets", "publish-report", "零 API",
        ):
            assert instruction in prompt

    assert host.tick("2026-12-02T08:00:00") == "slot already handled"
    host.actions.status = "idle"
    host.actions.send_timeout = False
    after = len(host.actions.events)
    for hour in (9, 10):
        result = host.tick(f"2026-12-02T{hour:02}:00:00")
        if hard_stop:
            assert result == "visual checks paused"
            continue
        assert result == "scheduled notice submitted"
        assert "capture_wechat_qr.py capture --refresh" in host.actions.events[-1][1]
        assert grant_state(host)["hourly_refresh"]["attempted_at"] == (
            f"2026-12-02T{hour:02}:00:00+08:00"
        )
        after += 1
    assert len(host.actions.events) == after


def test_morning_retry_requires_a_matching_busy_reservation(host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    assert host.skill("probe", {
        "observed_at": "2026-12-02T10:03:00+08:00",
        "blocker": "login_security",
        "source": "fixture/new-daytime-login-prompt",
    }, slot="2026-12-02T10:00+08:00")["status"] == "login_security"
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: ProbeResult("mini_program_closed", login_window_visible=True),
    )
    assert "hourly_refresh" not in grant_state(host)
    assert host.tick("2026-12-02T11:00:00") == "scheduled notice submitted"
    reservation = grant_state(host)["hourly_refresh"]
    assert reservation["blocked_at"] == "2026-12-02T10:03:00+08:00"
    assert reservation["outcome"] == "dispatched"
    assert len(host.actions.events) == 2


@pytest.mark.parametrize("kind", ["wechat_not_running", "mini_program_closed"])
def test_host_skips_missing_window_and_deduplicates_across_kind_changes(
    host, monkeypatch, kind,
):
    from daily_wechat_probe import ProbeResult

    alerts = []
    result = ProbeResult("window_visible")
    monkeypatch.setattr(host.launcher, "probe_wechat_window", lambda: result)
    def send_alert(*args):
        alerts.append(args)
        return "sent", None

    monkeypatch.setattr(host.launcher, "notify_wechat_alert", send_alert)
    host.tick("2026-12-01T16:00:00")
    result = ProbeResult(kind)
    assert host.tick("2026-12-01T20:00:00") == "scheduled notice submitted"
    assert "wechat-remote-recovery/SKILL.md" in host.actions.events[-1][1]
    result = ProbeResult(
        "mini_program_closed" if kind == "wechat_not_running" else "wechat_not_running",
    )
    host.tick("2026-12-01T21:00:00")
    host.tick("2026-12-01T22:00:00")
    assert len(alerts) == 1 and len(host.actions.events) == 4

    state = host.state / "wechat-probe-state.json"
    incident = json.loads(state.read_text())["active_incident"]
    assert incident["initial_kind"] == kind and incident["latest_kind"] == result.status
    assert incident["alert_outcome"] == "sent" and incident["alert_attempts"] == 1
    assert state.stat().st_mode & 0o777 == 0o600

    host.tick("2026-12-02T08:00:00")
    prompt = host.actions.events[-1][1]
    assert "小时命令: " in prompt
    assert "held-exit-targets" in prompt and "publish-report" in prompt
    assert "恢复未完成时检查已有冻结视觉证据池" in prompt
    assert len(alerts) == 1

    result = ProbeResult("window_visible", window_key="100:200")
    host.tick("2026-12-02T09:00:00")
    assert json.loads(state.read_text())["active_incident"] is None
    assert len(alerts) == 1
    result = ProbeResult(kind)
    host.tick("2026-12-02T10:00:00")
    assert len(alerts) == 2
    host.tick("2026-12-02T16:00:00")
    assert len(host.actions.tabs) == 2


@pytest.mark.parametrize("code", [400, 403, 429])
def test_alert_failure_does_not_block_tab_and_retries_only_once(
    host, monkeypatch, code,
):
    from urllib.error import HTTPError

    from daily_wechat_probe import ProbeResult, send_configured_alert

    alerts = []
    endpoint = "https://private.invalid/SECRET"
    alert_config(host.home, {"type": "feishu_webhook", "url": endpoint})

    def reject(*_):
        raise HTTPError(endpoint, code, "/private/config", {}, None)

    def fail(home, incident, alert):
        alerts.append((incident, alert))
        return send_configured_alert(home, incident, alert, post_json=reject)

    monkeypatch.setattr(host.launcher, "probe_wechat_window",
                        lambda: ProbeResult("wechat_not_running"))
    monkeypatch.setattr(host.launcher, "notify_wechat_alert", fail)
    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    host.tick("2026-12-01T17:00:00")
    host.tick("2026-12-01T18:00:00")
    assert len(alerts) == 2 and alerts[0][0] == alerts[1][0]
    state = (host.state / "wechat-probe-state.json").read_text()
    assert "SECRET" not in state and "/private/config" not in state
    incident = json.loads(state)["active_incident"]
    assert incident["alert_attempts"] == 2
    assert incident["alert_outcome"] == "failed"
    assert incident["last_error"] == f"HTTP {code}"


def alert_config(tmp_path, config):
    home = tmp_path.resolve()
    path = home / ".config/trend-animals/wechat-alert.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(config))
    path.chmod(0o600)
    return home, path


def alert_payload():
    return {
        "event": "wechat_outage", "kind": "wechat_not_running",
        "day": "2026-12-02", "slot": "20:00",
        "title": "趋势动物日报提醒",
        "message": "微信未运行。请打开官方微信 → 趋势动物Pro。",
    }


@pytest.mark.parametrize("use_env_file", [False, True])
def test_feishu_app_uses_the_token_and_stable_delivery_uuid(
    tmp_path, monkeypatch, use_env_file,
):
    import sys
    import uuid

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "host"))
    from daily_wechat_probe import send_configured_alert

    config = {
        "app_id": "cli_offline", "app_secret": "fixture-only",
        "receive_id_type": "chat_id", "receive_id": "oc_test",
    }
    if use_env_file:
        env_file = tmp_path.resolve() / "notify.env"
        env_file.write_text(
            '# only approved keys\n'
            'OPEN_TRADER_FEISHU_APP_ID="cli_offline"\n'
            "OPEN_TRADER_FEISHU_APP_SECRET='fixture-only'\n"
            'OPEN_TRADER_FEISHU_RECEIVE_ID_TYPE=chat_id\n'
            'OPEN_TRADER_FEISHU_RECEIVE_ID=oc_test\n'
            f'PYTHONPATH={sys.executable}\n'
        )
        env_file.chmod(0o600)
        config = {"env_file": str(env_file)}
    home, _ = alert_config(tmp_path, {"type": "feishu_app"} | config)
    calls = []

    def post(url, payload, headers, timeout):
        assert 0 < timeout <= 5
        calls.append((url, payload, headers))
        if len(calls) % 2:
            return {"code": "0", "tenant_access_token": "mock-token"}
        return {"code": 0}

    incident = "d" * 32
    alert = alert_payload()
    for _ in range(2):
        delivery = send_configured_alert(home, incident, alert, post_json=post)
        assert delivery == ("sent", None)
    assert calls[:2] == calls[2:]
    assert calls[0] == (
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        {"app_id": "cli_offline", "app_secret": "fixture-only"}, {},
    )
    assert calls[1] == (
        "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
        {
            "receive_id": "oc_test", "msg_type": "text",
            "content": json.dumps({"text": alert["title"] + "\n\n" + alert["message"]},
                                  ensure_ascii=False),
            "uuid": str(uuid.uuid5(
                uuid.NAMESPACE_URL, f'["{incident}","cli_offline","chat_id","oc_test"]',
            )),
        },
        {"Authorization": "Bearer mock-token"},
    )


@pytest.fixture
def probe_module(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "host"))
    return __import__("daily_wechat_probe")


def test_webhook_config_and_transport_errors_are_redacted(tmp_path, probe_module):
    import ssl
    from urllib.error import URLError

    endpoint = "https://open.feishu.cn/offline-secret"
    home, _ = alert_config(tmp_path, {"type": "feishu_webhook", "url": endpoint})
    alert = alert_payload()

    def post(url, payload, headers, timeout):
        assert url == endpoint and headers == {} and 0 < timeout <= 5
        assert payload == {
            "msg_type": "text",
            "content": {"text": alert["title"] + "\n\n" + alert["message"]},
        }
        return {"StatusCode": "0"}

    def tls_failure(*_):
        raise URLError(ssl.SSLError("SECRET /private/absolute/path"))

    delivery = probe_module.send_configured_alert(
        home, "a" * 32, alert, post_json=post,
    )
    assert delivery == ("sent", None)
    assert probe_module.send_configured_alert(
        home, "a" * 32, alert, post_json=tls_failure,
    ) == ("unknown", "TLS error")


@pytest.mark.parametrize("kind", ["feishu_webhook", "command"])
def test_uncertain_alert_timeout_does_not_replay(host, probe_module, monkeypatch, kind):
    sends = []
    if kind == "command":
        executable = host.home / "offline-command"
        executable.touch(mode=0o700)
        alert_config(host.home, {"type": kind, "path": str(executable)})
        run = subprocess.run

        def timeout_command(argv, **kwargs):
            if argv[0] == str(executable):
                sends.append(argv)
                raise subprocess.TimeoutExpired(argv, 5)
            return run(argv, **kwargs)

        monkeypatch.setattr(subprocess, "run", timeout_command)
    else:
        alert_config(host.home, {"type": kind, "url": "https://private.invalid/SECRET"})

        def timeout_post(url, *_):
            sends.append(url)
            raise TimeoutError(url)

        monkeypatch.setattr(probe_module, "post_json_http", timeout_post)

    monkeypatch.setattr(
        host.launcher, "notify_wechat_alert", probe_module.send_configured_alert,
    )
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: probe_module.ProbeResult("wechat_not_running"),
    )
    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    incident = grant_state(host)["active_incident"]
    assert incident["alert_outcome"] == "unknown"
    assert incident["last_error"] == "timed out"
    host.tick("2026-12-01T17:00:00")
    assert len(sends) == grant_state(host)["active_incident"]["alert_attempts"] == 1


def test_interrupted_alert_reservation_is_not_replayed(host, probe_module, monkeypatch):
    class InterruptedSend(BaseException):
        pass

    def interrupt(*_):
        raise InterruptedSend

    monkeypatch.setattr(host.launcher, "notify_wechat_alert", interrupt)
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: probe_module.ProbeResult("wechat_not_running"),
    )
    with pytest.raises(InterruptedSend):
        host.tick("2026-12-01T16:00:00")
    incident = grant_state(host)["active_incident"]
    assert incident["alert_outcome"] == "unknown"
    monkeypatch.setattr(
        host.launcher, "notify_wechat_alert",
        lambda *_: pytest.fail("An interrupted delivery must not be replayed."),
    )
    host.tick("2026-12-01T17:00:00")
    assert grant_state(host)["active_incident"]["alert_attempts"] == 1


@pytest.mark.parametrize(("kind", "code"), [
    ("feishu_webhook", 500), ("feishu_app", 500),
    ("feishu_webhook", 408), ("feishu_webhook", 502), ("feishu_webhook", 504),
    ("feishu_app", 408), ("feishu_app", 502), ("feishu_app", 504),
    ("feishu_app", None),
])
def test_uncertain_feishu_message_is_never_resent(
    host, probe_module, monkeypatch, kind, code,
):
    from urllib.error import HTTPError

    config = (
        {"type": kind, "url": "https://private.invalid/SECRET"}
        if kind == "feishu_webhook" else {
            "type": kind, "app_id": "cli_fixture", "app_secret": "fixture_secret",
            "receive_id_type": "chat_id", "receive_id": "oc_fixture",
        }
    )
    alert_config(host.home, config)
    messages = []

    def post(url, *_):
        if url.endswith("/tenant_access_token/internal"):
            return {"code": 0, "tenant_access_token": "fixture_token"}
        messages.append(url)
        if code is None:
            raise TimeoutError(url)
        raise HTTPError(url, code, "fixture_secret", {}, None)

    monkeypatch.setattr(probe_module, "post_json_http", post)
    monkeypatch.setattr(
        host.launcher, "notify_wechat_alert", probe_module.send_configured_alert,
    )
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: probe_module.ProbeResult("wechat_not_running"),
    )
    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    incident = grant_state(host)["active_incident"]
    assert incident["alert_outcome"] == "unknown"
    assert incident["last_error"] == ("timed out" if code is None else f"HTTP {code}")
    host.tick("2026-12-01T17:00:00")
    assert len(messages) == grant_state(host)["active_incident"]["alert_attempts"] == 1


@pytest.mark.parametrize("code", [None, 500, 504], ids=["timeout", "server", "gateway"])
def test_feishu_token_fetch_failure_retries_the_same_incident(
    host, probe_module, monkeypatch, code,
):
    from urllib.error import HTTPError

    alert_config(host.home, {
        "type": "feishu_app", "app_id": "cli_fixture", "app_secret": "fixture_secret",
        "receive_id_type": "chat_id", "receive_id": "oc_fixture",
    })
    incidents, posts = [], []

    def post(url, *_):
        token_request = url.endswith("/tenant_access_token/internal")
        posts.append("token" if token_request else "message")
        if len(posts) == 1:
            if code is None:
                raise TimeoutError
            raise HTTPError(url, code, "fixture_secret", {}, None)
        return {"code": 0, "tenant_access_token": "fixture_token"}

    def notify(home, incident, alert):
        incidents.append(incident)
        return probe_module.send_configured_alert(home, incident, alert, post_json=post)

    monkeypatch.setattr(host.launcher, "notify_wechat_alert", notify)
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: probe_module.ProbeResult("wechat_not_running"),
    )
    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    incident = grant_state(host)["active_incident"]
    assert (posts, incident["alert_outcome"]) == (["token"], "failed")
    assert incident["last_error"] == ("timed out" if code is None else f"HTTP {code}")
    host.tick("2026-12-01T17:00:00")
    host.tick("2026-12-01T18:00:00")
    assert posts == ["token", "token", "message"]
    assert incidents == [incident["id"], incident["id"]]
    assert grant_state(host)["active_incident"]["alert_outcome"] == "sent"


def test_command_sink_uses_redacted_stdin_and_clean_environment(tmp_path, probe_module):
    script = tmp_path.resolve() / "offline-command"
    result = script.parent / "command-input"
    script.write_text(
        '#!/bin/sh\n[ "$PATH" = /usr/bin:/bin ] && [ "$LANG" = C.UTF-8 ] '
        f'&& [ "$#" = 0 ] && /bin/cat > "{result}"\n'
    )
    script.chmod(0o700)
    home, _ = alert_config(tmp_path, {"type": "command", "path": str(script)})
    alert = alert_payload()
    assert probe_module.send_configured_alert(
        home, "a" * 32, alert | {"secret": "not delivered"},
    ) == ("sent", None)
    assert json.loads(result.read_text()) == alert


@pytest.mark.parametrize("target", ["config", "env_file"])
@pytest.mark.parametrize("unsafe", ["public", "symlink"])
def test_alert_refuses_insecure_config_and_env_files(
    tmp_path, probe_module, target, unsafe,
):
    env_file = tmp_path.resolve() / "notify.env"
    env_file.write_text("OPEN_TRADER_FEISHU_APP_SECRET=synthetic\n")
    env_file.chmod(0o600)
    home, config = alert_config(
        tmp_path, {"type": "feishu_app", "env_file": str(env_file)},
    )
    path = config if target == "config" else env_file
    if unsafe == "public":
        path.chmod(0o644)
    else:
        renamed = path.with_suffix(".original")
        path.rename(renamed)
        path.symlink_to(renamed)

    def unexpected_post(*_):
        pytest.fail("insecure input must not initiate delivery")

    assert probe_module.send_configured_alert(
        home, "a" * 32, alert_payload(), post_json=unexpected_post,
    ) == ("failed", "invalid config")


@pytest.fixture
def paused_host(host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    probe = ProbeResult("probe_unavailable")
    alerts = []

    def set_probe(status, key=None):
        nonlocal probe
        probe = ProbeResult(status, window_key=key)

    def send_alert(_home, incident, alert):
        alerts.append((incident, alert))
        return "sent", None

    monkeypatch.setattr(host.launcher, "probe_wechat_window", lambda: probe)
    monkeypatch.setattr(host.launcher, "notify_wechat_alert", send_alert)
    pause_visual(host)
    return host, set_probe, alerts


def grant_state(host):
    return json.loads((host.state / "wechat-probe-state.json").read_text())


def reverify_evidence():
    return board(
        "2026-12-01T17:05:00", "2026-12-01T17:00+08:00", [group("美元")],
    )


@pytest.fixture
def redeem(monkeypatch, capsys):
    def run(
        host, token, evidence, *, now="2026-12-01T17:06+08:00",
        on_retry=None, expected_error=None,
    ):
        _, notice = host.actions.events[-1]
        command = shlex.split(re.search(r"^小时命令: (.+)$", notice, re.M)[1])
        evidence_path = host.root / "visual-reverify.json"
        host.write_private(evidence_path, evidence)
        with monkeypatch.context() as env:
            env.syspath_prepend(str(Path(command[1]).parent))
            env.setenv("HOME", str(host.home))
            env.setattr(sys, "argv", [
                *command[1:], "recover", "--reverify-token", token, str(evidence_path),
            ])
            main = runpy.run_path(command[1])["main"]
            env.setitem(
                main.__globals__, "current_time", lambda: datetime.fromisoformat(now),
            )
            if on_retry is not None:
                env.setitem(main.__globals__, "PROBE_LOCK_ATTEMPTS", 3)
                env.setitem(main.__globals__, "sleep", on_retry)
            code = main()
        output = capsys.readouterr()
        if expected_error is not None:
            assert code != 0, output.out
            assert expected_error in output.err
            return None
        assert code == 0, output.err
        return json.loads(output.out)

    return run


@pytest.mark.parametrize("now", ["2026-12-01T18:10+08:00", "2026-12-01T17:04+08:00"])
def test_reverify_requires_current_unexpired_host_time(paused_host, redeem, now):
    host, probe, _ = paused_host
    probe("window_visible", "18:20")
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    token = grant_state(host)["reverify"]["token"]
    result = redeem(host, token, reverify_evidence(), now=now)
    assert result["status"] == "recovery_unverified"
    assert host.skill("status", {})["status"] == "login_security"


@pytest.mark.parametrize("contended", [False, True], ids=["released", "persistent"])
def test_reverify_retries_the_host_lock(paused_host, redeem, contended):
    host, probe, _ = paused_host
    probe("window_visible", "18:20")
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    token = grant_state(host)["reverify"]["token"]
    evidence = reverify_evidence()
    with (host.state / "hourly.lock").open("r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def retry(_delay):
            if not contended:
                fcntl.flock(lock, fcntl.LOCK_UN)

        if contended:
            redeem(
                host, token, evidence, on_retry=retry,
                expected_error="temporarily busy",
            )
            assert grant_state(host)["reverify"]["token"] == token
            assert host.skill("status", {})["status"] == "login_security"
        else:
            result = redeem(host, token, evidence, on_retry=retry)
            assert result["status"] == "recovered"
            assert grant_state(host)["reverify"]["token"] is None


@pytest.mark.parametrize("expired", [False, True])
def test_real_subprocess_reverify_checks_current_host_time(host, expired):
    # Bind receipt and evidence to the observation's actual report day. The
    # test works across 16:00 and midnight even when the host clock advances.
    now = datetime.now(ZoneInfo("Asia/Taipei")).replace(second=0, microsecond=0)
    observed = now - timedelta(minutes=2)
    opening = observed.replace(hour=16, minute=0) - timedelta(days=observed.hour < 16)
    host.tick(opening.replace(tzinfo=None).isoformat())
    _, notice = host.actions.events[-1]
    command = shlex.split(re.search(r"^小时命令: (.+)$", notice, re.M)[1])
    day = (opening.date() + timedelta(days=1)).isoformat()
    launch = command[command.index("--launch") + 1]
    token = "b" * 32
    blocked_at = (now - timedelta(minutes=45)).isoformat()
    state_path = host.root / "reports/_evidence/.hourly-visual.json"
    host.write_private(state_path, {
        "login_blocked": True, "blocked_at": blocked_at, "slot": opening.isoformat(),
    })
    expiry = now - timedelta(minutes=1) if expired else now + timedelta(minutes=40)
    host.write_private(host.state / "wechat-probe-state.json", {
        "schema": 1, "reverify": {
            "outcome": "dispatched", "day": day, "launch": launch,
            "blocked_at": blocked_at, "token": token,
            "issued_at": (now - timedelta(minutes=5)).isoformat(),
            "expires_at": expiry.isoformat(),
        },
    })
    evidence = board(
        observed.replace(tzinfo=None).isoformat(), observed.isoformat(),
        [group("美元")],
    )
    path = host.root / "visual-reverify.json"
    host.write_private(path, evidence)
    result = host.run_offline(
        [*command, "recover", "--reverify-token", token, str(path)],
        capture_output=True, text=True, timeout=10,
        env=os.environ | {"HOME": str(host.home)},
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["status"] == (
        "recovery_unverified" if expired else "recovered"
    )
    assert json.loads(state_path.read_text())["login_blocked"] is expired


def test_scheduled_reverify_silently_consumes_grant_and_unpauses(paused_host, redeem):
    host, probe, alerts = paused_host
    probe("window_visible", "18:20")
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    assert len(alerts) == 1 and alerts[0][1]["kind"] == "login_blocked"
    grant = grant_state(host)["reverify"]
    token = grant["token"]
    notice = host.actions.events[-1][1]
    assert f"recover --reverify-token {token}" in notice
    assert "只读" in notice and "held-exit-targets" in notice
    inspection, navigation = notice.split(f"{token} <blocker.json>", 1)
    assert "零点击" in inspection and "blocker: login_security" in inspection
    assert "大类资产 → 金融资产" in navigation and "小程序内" in navigation
    assert grant["outcome"] == "dispatched"
    assert grant["expires_at"] == "2026-12-01T17:55:00+08:00"
    evidence = reverify_evidence()
    assert redeem(host, token, evidence)["status"] == "recovered"
    state = grant_state(host)
    assert state["active_incident"] is None
    assert state["reverify"]["outcome"] == "recovered"
    assert state["reverify"]["token"] is None
    assert host.skill("board", evidence)["status"] == "baseline"
    assert redeem(host, token, evidence)["status"] == "recovery_unverified"
    host.tick("2026-12-01T18:00:00")
    assert len(alerts) == 1


@pytest.mark.parametrize("change", ["window_key", "non_visible"])
def test_still_blocked_requires_window_change_before_another_wake(
    paused_host, redeem, change,
):
    host, probe, alerts = paused_host
    probe("window_visible", "18:20")
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    initial = grant_state(host)["reverify"]
    blocker = {
        "observed_at": "2026-12-01T17:05+08:00",
        "blocker": "login_security", "source": "fixture/current-login",
    }
    assert redeem(host, initial["token"], blocker)["status"] == "login_security"
    assert grant_state(host)["reverify"] == (
        initial | {"outcome": "still_blocked", "token": None}
    )
    assert host.tick("2026-12-01T18:00:00") == "visual checks paused"
    window = "18:21"
    if change == "non_visible":
        probe("mini_program_closed")
        assert host.tick("2026-12-01T19:00:00") == "scheduled notice submitted"
        assert "capture_wechat_qr.py capture --refresh" in host.actions.events[-1][1]
        assert grant_state(host)["reverify"]["seen_non_visible"] is True
        assert grant_state(host)["reverify"]["token"] is None
        window = "18:20"
    probe("window_visible", window)
    assert host.tick("2026-12-01T20:00:00") == "scheduled notice submitted"
    assert grant_state(host)["reverify"]["token"] != initial["token"]
    assert grant_state(host)["reverify"]["blocked_at"] == initial["blocked_at"]
    assert len(alerts) == 1


def test_busy_original_and_unavailable_probe_do_not_burn_reverify(paused_host):
    host, probe, alerts = paused_host
    assert host.tick("2026-12-01T17:00:00") == "visual checks paused"
    assert grant_state(host)["reverify"] is None
    probe("window_visible", "18:20")
    host.actions.status = "working"
    assert host.tick("2026-12-01T18:00:00") == "original tab busy"
    grant = grant_state(host)["reverify"]
    assert grant["outcome"] == "tab_busy" and grant["token"] is None
    host.actions.status = "idle"
    assert host.tick("2026-12-01T19:00:00") == "scheduled notice submitted"
    assert len(alerts) == 1 and len(host.actions.events) == 2


@pytest.mark.parametrize("timeout", [True, False], ids=["timeout", "unverified"])
def test_uncertain_original_send_preserves_the_reverify_grant(
    paused_host, monkeypatch, timeout,
):
    host, probe, _ = paused_host
    probe("window_visible", "18:20")
    host.actions.send_timeout = timeout
    run = subprocess.run

    def send_with_unverified_reply(argv, **kwargs):
        response = run(argv, **kwargs)
        if Path(argv[0]).name == "hc" and argv[1] == "send":
            response.stdout = b'{"started": false}'
        return response

    if not timeout:
        monkeypatch.setattr(subprocess, "run", send_with_unverified_reply)
    expected = "notice outcome unknown" if timeout else "notice acceptance unverified"
    assert host.tick("2026-12-01T17:00:00") == f"{expected}; slot reserved"
    grant = grant_state(host)["reverify"]
    assert grant["outcome"] == "dispatched"
    assert grant["token"] and grant["token"] in host.actions.events[-1][1]
    assert host.tick("2026-12-01T18:00:00") == "visual checks paused"
    assert grant_state(host)["reverify"] == grant
    assert len(host.actions.send_args) == 1


@pytest.mark.parametrize("outcome", ["not_executed", "unknown"])
def test_starting_reverify_retries_only_confirmed_nonlaunch(
    paused_host, redeem, outcome,
):
    host, probe, _ = paused_host
    probe("window_visible", "18:20")
    prior_events = list(host.actions.events)
    grants = []

    def fail_startup(operation):
        assert operation == "tab.new"
        grant = grant_state(host)["reverify"]
        assert grant["outcome"] == "dispatched" and grant["token"]
        grants.append(grant)
        if outcome == "not_executed":
            app = str(host.home / ".local/bin/herdr-app")
            raise FileNotFoundError(errno.ENOENT, "cli missing in fixture", app)
        raise subprocess.TimeoutExpired(["herdr-app", operation], 10)

    host.actions.on_tab_mutation = fail_startup
    if outcome == "not_executed":
        error = host.launcher.HerdrNotExecuted
        message = "could not execute herdr-app"
    else:
        error = host.launcher.DispatchError
        message = "dispatch outcome unknown"
    with pytest.raises(error, match=message):
        host.tick("2026-12-02T16:00:00")
    assert host.actions.events == prior_events and len(grants) == 1
    assert host.tick("2026-12-02T16:00:00") == "slot already handled"

    host.actions.on_tab_mutation = lambda _: None
    if outcome == "unknown":
        assert host.tick("2026-12-02T17:00:00") == "visual checks paused"
        assert host.actions.events == prior_events
        assert grant_state(host)["reverify"] == grants[0]
        return

    assert grant_state(host)["reverify"]["token"] is None
    assert host.tick("2026-12-02T17:00:00").startswith("tab created")
    assert len(host.actions.events) == len(prior_events) + 1
    new_grant = grant_state(host)["reverify"]
    assert new_grant["token"] != grants[0]["token"]
    assert new_grant["launch"] != grants[0]["launch"]
    notice = host.actions.events[-1][1]
    assert f"recover --reverify-token {new_grant['token']}" in notice
    assert "capture_wechat_qr.py" not in notice
    evidence = board(
        "2026-12-02T17:05:00", "2026-12-02T17:00+08:00", [group("美元")],
    )
    now = "2026-12-02T17:06+08:00"
    result = redeem(host, grants[0]["token"], evidence, now=now)
    assert result["status"] == "recovery_unverified"
    assert redeem(host, new_grant["token"], evidence, now=now)["status"] == "recovered"


@pytest.mark.parametrize("invalid", ["forged", "expired", "public", "symlink"])
def test_reverify_refuses_invalid_grants(paused_host, redeem, invalid):
    host, probe, _ = paused_host
    probe("window_visible", "18:20")
    host.tick("2026-12-01T17:00:00")
    token = grant_state(host)["reverify"]["token"]
    evidence = reverify_evidence()
    path = host.state / "wechat-probe-state.json"
    if invalid == "forged":
        token = "a" * 32 if token != "a" * 32 else "b" * 32
    elif invalid == "expired":
        evidence["observed_at"] = "2026-12-01T17:56+08:00"
    elif invalid == "public":
        path.chmod(0o644)
    else:
        renamed = path.with_name("old-state.json")
        path.rename(renamed)
        path.symlink_to(renamed)
    assert redeem(host, token, evidence)["status"] == "recovery_unverified"
    assert host.skill("status", {})["status"] == "login_security"


def test_reverify_token_cannot_authorize_a_normal_action(paused_host):
    host, _, _ = paused_host
    host.skill(
        "board", reverify_evidence(), extra=("--reverify-token", "a" * 32),
        expected_error="reverify token is only valid for recovery",
    )


def test_manual_recovery_silently_retires_the_old_alert_incident(paused_host):
    host, probe, alerts = paused_host
    assert host.tick("2026-12-01T17:00:00") == "visual checks paused"
    [(old_id, old_alert)] = alerts
    assert old_alert["kind"] == "login_blocked"
    evidence = reverify_evidence() | {"manual_confirmation": True}
    assert host.skill("recover", evidence)["status"] == "recovered"
    assert grant_state(host)["active_incident"] is None
    assert len(alerts) == 1

    probe("wechat_not_running")
    assert host.tick("2026-12-01T18:00:00") == "scheduled notice submitted"
    assert "wechat-remote-recovery/SKILL.md" in host.actions.events[-1][1]
    assert len(alerts) == 2
    new_id, new_alert = alerts[1]
    assert new_id != old_id and new_alert["kind"] == "wechat_not_running"


def test_probe_identifies_official_process_and_exact_window_title(probe_module):
    from subprocess import CompletedProcess

    official = "/Applications/WeChat.app/Contents/MacOS/WeChat"

    def process_snapshot(rows):
        def run(argv, **kwargs):
            assert argv == ["/bin/ps", "-eo", "pid=,ppid=,comm=,args="]
            assert 0 < kwargs["timeout"] <= 3
            return CompletedProcess(argv, 0, stdout=rows.encode())
        return run

    assert probe_module.probe_wechat_window(
        ps_runner=process_snapshot(
            f"10 1 /usr/local/bin/WeChat /usr/local/bin/WeChat {official}\n",
        ),
        screen_capture_preflight=lambda: pytest.fail("no official process"),
    ).status == "wechat_not_running"

    ps = process_snapshot(
        f"11 1 {official} {official}\n"
        "12 11 /app/WeChatAppEx /app/WeChatAppEx\n"
        "13 12 /app/helper /app/helper\n",
    )
    distractors = [
        {"layer": 1, "owner": "WeChat", "pid": 11, "name": "趋势动物Pro"},
        {"layer": 0, "owner": "Chrome", "pid": 14, "name": "趋势动物Pro"},
        {"layer": 0, "owner": "WeChat", "pid": 14, "name": "趋势动物Pro"},
        {"layer": 0, "owner": "WeChat", "pid": 11, "name": "微信"},
        {"layer": 0, "owner": "Helper", "pid": 13, "name": "趋势动物Pro"},
    ]
    for extra, status, key in (
        ([], "mini_program_closed", None),
        ([{"layer": 0, "owner": "WeChat", "pid": 13, "name": "趋势动物Pro",
           "window_number": 77}], "window_visible", "13:77"),
        ([{"layer": 0, "owner": "WeChat", "pid": 11, "name": "趋势动物Pro"}],
         "window_visible", "11"),
    ):
        result = probe_module.probe_wechat_window(
            ps_runner=ps, screen_capture_preflight=lambda: True,
            window_list_provider=lambda: distractors + extra,
        )
        assert (result.status, result.window_key) == (status, key)

    result = probe_module.probe_wechat_window(
        ps_runner=ps, screen_capture_preflight=lambda: False,
        window_list_provider=lambda: pytest.fail("no screen recording permission"),
    )
    assert (result.status, result.reason) == (
        "probe_unavailable", "screen_capture_permission_unavailable",
    )


@pytest.mark.parametrize("failure", [
    "ps-error", "ps-exit", "ps-timeout", "window-error",
])
def test_probe_returns_redacted_unavailable_on_boundary_failure(probe_module, failure):
    from subprocess import CompletedProcess, TimeoutExpired

    def ps(argv, **_):
        if failure == "ps-error":
            raise OSError("/private/path")
        if failure == "ps-exit":
            return CompletedProcess(argv, 1)
        if failure == "ps-timeout":
            raise TimeoutExpired(argv, 3)
        return CompletedProcess(
            argv, 0, stdout=b"11 1 /Applications/WeChat.app/Contents/MacOS/WeChat cmd",
        )

    def window():
        raise OSError("/private/path")

    result = probe_module.probe_wechat_window(
        ps_runner=ps, screen_capture_preflight=lambda: True,
        window_list_provider=window,
    )
    assert (result.status, result.reason) == (
        "probe_unavailable",
        "window_probe_failed" if failure == "window-error" else "process_probe_failed",
    )


@pytest.mark.parametrize(("lookup_error", "status", "reason"), [
    (errno.ESRCH, "wechat_not_running", None),
    (errno.EPERM, "probe_unavailable", "process_probe_failed"),
])
def test_probe_distinguishes_exited_pid_from_unverified_identity(
    probe_module, monkeypatch, lookup_error, status, reason,
):
    def pidpath(pid, _buffer, _length):
        assert pid == 11
        probe_module.ctypes.set_errno(lookup_error)
        return 0

    monkeypatch.setattr(probe_module, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(probe_module.ctypes, "CDLL", lambda *_a, **_kw: SimpleNamespace(
        proc_pidpath=pidpath,
    ))

    def ps(argv, **_kw):
        return subprocess.CompletedProcess(
            argv, 0, stdout=b"11 1 /Applications/We WeChat",
        )

    monkeypatch.setattr(subprocess, "run", ps)
    result = probe_module.probe_wechat_window(
        screen_capture_preflight=lambda: pytest.fail("no verified process"),
    )
    assert (result.status, result.reason) == (status, reason)


def test_probe_uses_one_deadline_even_if_a_window_provider_stalls(probe_module):
    from subprocess import CompletedProcess
    from threading import Event
    from time import monotonic

    release = Event()
    started = Event()

    def window():
        started.set()
        assert release.wait(5)
        return []

    try:
        before = monotonic()
        result = probe_module.probe_wechat_window(
            timeout=0.2, ps_runner=lambda argv, **_: CompletedProcess(
                argv, 0,
                stdout=b"11 1 /Applications/WeChat.app/Contents/MacOS/WeChat cmd",
            ),
            screen_capture_preflight=lambda: True, window_list_provider=window,
        )
        assert result.status == "probe_unavailable"
        assert result.reason == "window_probe_failed"
        assert started.is_set() and monotonic() - before < 5
    finally:
        release.set()


def test_probe_has_no_input_or_private_wechat_read_capability(probe_module):
    source = Path(probe_module.__file__).read_text()
    for forbidden in (
        "CGEvent", "kCGEvent", "activateIgnoringOtherApps", "Library/Containers",
        "MMKV", "CGRequestScreenCaptureAccess",
    ):
        assert forbidden not in source


def test_morning_fallback_can_start_a_missing_original(host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    probe = ProbeResult("mini_program_closed")
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window", lambda: probe,
    )
    early_wake = host.tick("2026-12-02T07:00:00")
    assert early_wake.startswith("tab created")
    assert [tab["name"] for tab in host.actions.tabs] == ["trend507-2026-12-02"]
    receipt = json.loads((host.state / "2026-12-02.launch.json").read_text())
    recovery = host.actions.events[-1][1]
    assert recovery.startswith(
        "Initialize the scheduled daily session for 2026-12-02 (Asia/Taipei). "
        f"Original immutable host launch ID: {receipt['launch']}. "
    )
    assert "wechat-remote-recovery/SKILL.md" in recovery
    probe = ProbeResult("probe_unavailable")
    assert host.tick("2026-12-02T08:00:00") == "scheduled notice submitted"
    assert len(host.actions.tabs) == 1
    notice = host.actions.events[-1][1]
    assert "冻结视觉证据池" in notice and "不要打开微信" in notice
    assert "held-exit-targets" in notice and "publish-report" in notice
    assert "读官方微信趋势动物Pro" not in notice


def test_login_reverify_waits_for_cooldown_and_later_whole_hour(host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: ProbeResult("window_visible", "11:22"),
    )
    host.tick("2026-12-01T16:00:00")
    result = host.skill("board", {
        "observed_at": "2026-12-01T16:45+08:00",
        "blocker": "login_security", "source": "fixture/security-prompt",
    })
    assert result["status"] == "login_security"
    assert host.tick("2026-12-01T17:00:00") == "visual checks paused"
    assert grant_state(host)["reverify"] is None
    assert host.tick("2026-12-01T18:00:00") == "scheduled notice submitted"


def test_probe_error_requires_fresh_readable_board_to_clear_outage(host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    result = ProbeResult("mini_program_closed")
    monkeypatch.setattr(host.launcher, "probe_wechat_window", lambda: result)
    host.tick("2026-12-01T16:00:00")
    incident = grant_state(host)["active_incident"]["id"]
    result = ProbeResult("probe_unavailable")
    host.tick("2026-12-01T17:00:00")
    assert grant_state(host)["active_incident"]["id"] == incident
    payload = board(
        "2026-12-01T17:01:00", "2026-12-01T17:00+08:00", [group("美元")],
    )
    assert host.skill("board", payload)["status"] == "baseline"
    host.tick("2026-12-01T18:00:00")
    assert grant_state(host)["active_incident"] is None


@pytest.mark.parametrize(("verified", "recurs"), [
    pytest.param(True, False, id="unchanged"),
    pytest.param(False, False, id="scan-required"),
    pytest.param(True, True, id="outage-recurs"),
])
def test_first_screen_probe_only_retires_outage_after_verified_read(
    host, monkeypatch, verified, recurs,
):
    from daily_wechat_probe import ProbeResult

    status = "probe_unavailable"
    alerts = []

    def notify(_home, incident, alert):
        alerts.append((incident, alert["kind"]))
        return "sent", None

    monkeypatch.setattr(
        host.launcher, "probe_wechat_window", lambda: ProbeResult(status),
    )
    monkeypatch.setattr(host.launcher, "notify_wechat_alert", notify)
    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    page = "2026-12-01T15:30+08:00"
    rows = [group("美元", strength=55)]
    baseline = board("2026-12-01T16:01:00", page, rows)
    assert host.skill("board", baseline)["status"] == "baseline"
    visual_path = host.root / "reports/_evidence/.hourly-visual.json"

    status = "wechat_not_running"
    host.tick("2026-12-01T17:00:00")
    assert len(alerts) == 1 and alerts[0][1] == "wechat_not_running"
    outage_id = alerts[0][0]

    status = "probe_unavailable"
    assert host.tick("2026-12-01T18:00:00") == "scheduled notice submitted"
    assert "wechat-remote-recovery/SKILL.md" not in host.actions.events[-1][1]
    head = board("2026-12-01T18:01:00", page, rows)
    if not verified:
        head["group"] = "unverified scope"
    result = host.skill("probe", head)
    assert result["status"] == ("unchanged" if verified else "scan_required")
    assert result["scan_required"] is (not verified)
    visual = json.loads(visual_path.read_text())
    assert "active" not in visual

    if recurs:
        status = "wechat_not_running"
        wake = host.tick("2026-12-01T19:00:00")
        assert wake == "scheduled notice submitted"
        assert "wechat-remote-recovery/SKILL.md" in host.actions.events[-1][1]
        incident = grant_state(host)["active_incident"]
        assert incident["id"] != outage_id
        assert alerts == [
            (outage_id, "wechat_not_running"), (incident["id"], "wechat_not_running"),
        ]
        return

    host.tick("2026-12-01T19:00:00")
    active_incident = grant_state(host)["active_incident"]
    assert alerts == [(outage_id, "wechat_not_running")]
    if verified:
        assert active_incident is None
        assert visual["last_verified_observed_at"] == head["observed_at"]
        status = "wechat_not_running"
        host.tick("2026-12-01T20:00:00")
        assert len(alerts) == 2 and alerts[1][0] != outage_id
        assert alerts[1][1] == "wechat_not_running"
    else:
        assert active_incident["id"] == outage_id
        assert visual["last_verified_observed_at"] == baseline["observed_at"]


def test_late_verified_evidence_does_not_retire_a_newer_outage(host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    alerts = []

    def notify(_home, incident, _alert):
        alerts.append(incident)
        return "sent", None

    monkeypatch.setattr(
        host.launcher, "probe_wechat_window", lambda: ProbeResult("wechat_not_running"),
    )
    monkeypatch.setattr(host.launcher, "notify_wechat_alert", notify)
    assert host.tick("2026-12-01T16:00:00").startswith("tab created")
    host.tick("2026-12-01T17:00:00")
    incident = grant_state(host)["active_incident"]
    assert alerts == [incident["id"]]
    assert incident["last_seen_at"] == "2026-12-01T17:00:00+08:00"

    # Evidence submitted late was observed before the latest confirmed outage.
    payload = board(
        "2026-12-01T16:30:00", "2026-12-01T15:30+08:00", [group("美元")],
    )
    assert host.skill("board", payload, slot="2026-12-01T16:00+08:00")[
        "status"
    ] == "baseline"
    host.tick("2026-12-01T18:00:00")
    retained = grant_state(host)["active_incident"]
    assert retained["id"] == incident["id"]
    assert retained["last_seen_at"] == "2026-12-01T18:00:00+08:00"
    assert alerts == [incident["id"]]


@pytest.mark.parametrize(("windows", "status", "login"), [
    (["hidden_trend"], "mini_program_closed", False),
    (["login"], "mini_program_closed", True),
    (["login", "hidden_trend"], "mini_program_closed", True),
    (["login", "main"], "mini_program_closed", False),
    (["login", "visible_trend"], "window_visible", False),
    (["localized_trend"], "window_visible", False),
    (["hidden_localized_trend"], "mini_program_closed", False),
    (["hidden_login", "pill", "sibling", "wrong_pid", "wrong_layer", "infinite"],
     "mini_program_closed", False),
])
def test_probe_reports_only_onscreen_trend_and_official_login(
    probe_module, windows, status, login,
):
    official = {
        "pid": 11, "owner": "微信", "name": "微信", "layer": 0, "is_onscreen": True,
    }
    login_window = official | {"width": 280.0, "height": 380.0}
    trend = official | {"owner": "WeChat", "name": "趋势动物Pro", "window_number": 42}
    candidates = {
        "login": login_window,
        "hidden_login": login_window | {"is_onscreen": False},
        "main": official | {"width": 700.0, "height": 500.0},
        "visible_trend": trend,
        "hidden_trend": trend | {"is_onscreen": False},
        "localized_trend": trend | {"owner": "微信"},
        "hidden_localized_trend": trend | {"owner": "微信", "is_onscreen": False},
        "pill": official | {"width": 149.0, "height": 30.0},
        "sibling": official | {"name": "微信 (窗口)", "width": 576.0, "height": 689.0},
        "wrong_pid": login_window | {"pid": 12},
        "wrong_layer": login_window | {"layer": 1},
        "infinite": login_window | {"height": float("inf")},
    }
    result = probe_module.probe_wechat_window(
        ps_runner=lambda argv, **_: subprocess.CompletedProcess(
            argv, 0, stdout=f"11 1 {probe_module.WECHAT_EXECUTABLE}\n",
        ),
        screen_capture_preflight=lambda: True,
        window_list_provider=lambda: [candidates[key] for key in windows],
    )
    assert result.status == status
    assert result.login_window_visible is login
    assert result.window_key == ("11:42" if status == "window_visible" else None)


def test_one_slot_recovery_across_host_and_replacement(host, replacement, monkeypatch):
    launcher = host.launcher
    helper = launcher.daily_wechat_probe
    at = replacement.at.replace(hour=17, minute=0)
    day = replacement.day
    probe = helper.ProbeResult("mini_program_closed")
    monkeypatch.setattr(launcher, "probe_wechat_window", lambda: probe)
    actions = []

    def reopen(**_):
        actions.append("open")
        raise subprocess.TimeoutExpired("opener", 2)

    monkeypatch.setattr(launcher, "reopen_wechat_window", reopen)
    assert launcher.scheduled(host.home, at) == "scheduled notice submitted"
    assert actions == ["open"]

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    at += timedelta(minutes=5)
    replaced = launcher.replace_tab(
        host.home, host.root, day, at, force=True, clock=lambda: at, result_json=True,
    )
    assert replaced["hourly_delivery"] == "sent"
    owner = json.loads(replacement.launch_path.read_bytes())
    state = (
        host.root / "reports/_evidence" / day / ".hourly-rounds"
        / owner["launch"] / at.replace(minute=0).isoformat(timespec="minutes")
        / "unresponsive-recovery.json"
    )
    state.parent.mkdir(mode=0o700, parents=True)

    def close(*_, **__):
        actions.append("close")
        return False

    for _ in range(2):
        result = helper.recover_unresponsive_window(
            state, home=host.home, clock=lambda: at, closer=close,
            probe=lambda **_: helper.ProbeResult("window_visible", "123:45"),
            main_pid_resolver=lambda **_: 123,
        )
        assert result["status"] == "stopped"
    assert actions == ["open"]
    launcher.scheduled(host.home, at.replace(minute=0))
    assert len(host.actions.send_args) == 2
    assert actions == ["open"]

    probe = helper.ProbeResult("window_visible", "123:45")
    at = at.replace(hour=18, minute=0)
    assert launcher.scheduled(host.home, at) == "scheduled notice submitted"
    state = state.parent.parent / at.isoformat(timespec="minutes") / state.name
    state.parent.mkdir(mode=0o700)
    launched = Barrier(2, timeout=2)

    def recover():
        launched.wait()
        return helper.recover_unresponsive_window(
            state, home=host.home, clock=lambda: at, closer=close,
            probe=lambda **_: probe, main_pid_resolver=lambda **_: 123,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(recover), pool.submit(recover)]
        statuses = [attempt.result(timeout=5)["status"] for attempt in attempts]
        assert statuses == ["stopped", "stopped"]
    assert actions == ["open", "close"]


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize("outcome", ["sent", "unknown", "not_sent"])
def test_hourly_refresh_is_not_replayed_across_launches(
    host, replacement, monkeypatch, force, outcome,
):
    launcher = host.launcher
    probe = launcher.daily_wechat_probe.ProbeResult("window_visible", "11:42")
    monkeypatch.setattr(launcher, "probe_wechat_window", lambda: probe)
    at = replacement.at.replace(hour=17, minute=0)
    assert launcher.scheduled(host.home, at) == "scheduled notice submitted"
    actions = []

    def command():
        notice = host.actions.events[-1][1]
        match = re.search(r"^(.+ claim-refresh --state .+)$", notice, re.M)
        assert match
        return shlex.split(match[1])

    def refresh(cmd, delivered):
        result = run_capture_command(host, cmd, at.isoformat())
        if result["status"] == "refresh_once" and delivered:
            actions.append("click")
        return result

    original = command()
    initial = refresh(original, outcome != "not_sent")
    assert initial["status"] == "refresh_once"
    if outcome == "not_sent":
        release = ["--not-sent", initial["token"]]
        assert run_capture_command(host, [*original, *release], at.isoformat()) == {
            "status": "refresh_available",
        }

    def kill(terminal):
        host.actions.terminal_states[terminal] = "finished"
        host.actions.process_rows.clear()

    host.actions.on_kill = kill
    at += timedelta(minutes=5)
    result = launcher.replace_tab(
        host.home, host.root, replacement.day, at,
        force=force, clock=lambda: at, result_json=True,
    )
    assert result["hourly_delivery"] == "sent"
    current = command()
    assert refresh(original, True)["status"] == "observe_only"
    assert refresh(current, True)["status"] == (
        "refresh_once" if outcome == "not_sent" else "observe_only"
    )
    assert refresh(current, True)["status"] == "observe_only"
    assert actions == ["click"]


@pytest.mark.parametrize(
    "route", ["opening", "scheduled", "ordinary", "force", "read_only"],
)
def test_collection_stall_uses_same_recovery_in_all_notices(
    host, monkeypatch, request, route,
):
    launcher = host.launcher
    helper = launcher.daily_wechat_probe
    monkeypatch.setattr(
        launcher, "probe_wechat_window",
        lambda: helper.ProbeResult(
            "probe_unavailable" if route == "read_only" else "window_visible", "11:42",
        ),
    )
    if route in {"ordinary", "force"}:
        replaced = request.getfixturevalue("replacement")
        at = replaced.at.replace(hour=17, minute=0)

        def kill(terminal):
            host.actions.terminal_states[terminal] = "finished"
            host.actions.process_rows.clear()

        host.actions.on_kill = kill
        result = launcher.replace_tab(
            host.home, host.root, replaced.day, at,
            force=route == "force", clock=lambda: at, result_json=True,
        )
        assert result["hourly_delivery"] == "sent"
    else:
        host.tick("2026-12-01T16:00:00")
        hour = 16 if route == "opening" else 17
        at = datetime.fromisoformat(f"2026-12-01T{hour}:00+08:00")
        if hour == 17:
            assert launcher.scheduled(host.home, at) == "scheduled notice submitted"
    notice = host.actions.events[-1][1]
    assert "结果未知或已送达的刷新禁止重发" in notice
    if route == "read_only":
        assert "recover-collection --state" not in notice
        assert "capture_wechat_qr.py" not in notice
        return
    template = r"^(.+ collection-check) --op <步骤> --outcome <结果>$"
    use = re.search(template, notice, re.M)
    assert use
    assert "recover-collection --state" in notice
    slot = host.state / f"{launcher.active_report_day(at)}.collection-{at:%H}.json"
    receipt = json.loads(slot.read_bytes())
    assert receipt["launch"]
    if route in {"ordinary", "force"}:
        assert "reopen-after-login --state" not in notice
        assert "capture_wechat_qr.py" not in notice
        assert "login_launch" not in receipt
    else:
        assert receipt["login_launch"] == receipt["launch"]
    sent_to = tuple(host.actions.send_args)
    result = run_capture_command(
        host, [*shlex.split(use[1]), "--op", "refresh", "--outcome", "failed",
               "--diagnostic", "adapter returned a new failure"],
        (at + timedelta(minutes=5)).isoformat(),
    )
    assert result == {"step": "refresh", "decision": "diagnose"}
    assert tuple(host.actions.send_args) == sent_to


@pytest.mark.parametrize("outcome", ["opened", "failed", "error", "visible_login"])
def test_scheduled_reopens_missing_mini_program_or_keeps_fallback(
    host, monkeypatch, outcome,
):
    from daily_wechat_probe import ProbeResult

    host.tick("2026-12-01T16:00:00")
    alerts = []
    monkeypatch.setattr(
        host.launcher, "notify_wechat_alert",
        lambda *args: (alerts.append(args) or "sent", None),
    )
    probe = SimpleNamespace(
        status="mini_program_closed", window_key=None,
        login_window_visible=outcome == "visible_login",
    )
    reopened = []

    def reopen(**_):
        nonlocal probe
        reopened.append(True)
        if outcome == "error":
            raise OSError("swift failed")
        if outcome == "opened":
            probe = ProbeResult("window_visible", window_key="11:42")
            return True
        return False

    monkeypatch.setattr(host.launcher, "probe_wechat_window", lambda: probe)
    monkeypatch.setattr(host.launcher, "reopen_wechat_window", reopen)
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    assert len(reopened) == int(outcome != "visible_login")
    assert len(alerts) == int(outcome != "opened")
    assert grant_state(host)["last_probe"]["window_key"] == probe.window_key
    if outcome != "opened":
        assert "先完成上述恢复" in host.actions.events[-1][1]
        assert host.tick("2026-12-02T08:00:00") == "scheduled notice submitted"
        assert "恢复未完成时检查已有冻结视觉证据池" in host.actions.events[-1][1]
        assert len(reopened) == 2 * int(outcome != "visible_login")
        assert len(alerts) == 1


def test_scheduled_reopens_after_login_cooldown_and_dispatches_reverify(
    paused_host, monkeypatch,
):
    host, set_probe, alerts = paused_host
    set_probe("mini_program_closed")
    attempted = []

    def reopen(**_):
        attempted.append(True)
        set_probe("window_visible", "11:42")
        return True

    monkeypatch.setattr(host.launcher, "reopen_wechat_window", reopen)
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    grant = grant_state(host)["reverify"]
    assert grant["window_key"] == "11:42" and grant["outcome"] == "dispatched"
    assert attempted == [True]
    assert len(alerts) == 1


@pytest.mark.parametrize("opened", [False, True], ids=["failed", "opened"])
def test_scheduled_reopens_exited_wechat_only_once_per_blocker(
    paused_host, monkeypatch, opened,
):
    host, set_probe, _ = paused_host
    set_probe("wechat_not_running")
    attempted = []
    def reopen(**_):
        attempted.append(grant_state(host).get("last_reopen_blocked_at"))
        if opened:
            set_probe("window_visible", "11:42")
        return opened

    monkeypatch.setattr(host.launcher, "reopen_wechat_window", reopen)
    for hour in (17, 18):
        set_probe("wechat_not_running")
        slot = f"2026-12-01T{hour}:00:00"
        assert host.tick(slot) == "scheduled notice submitted"
        prompt = host.actions.events[-1][1]
        assert ("capture_wechat_qr.py" in prompt) is (not opened)
        assert host.tick(slot) == "slot already handled"
    marker = "2026-12-01T16:04:00+08:00"
    assert attempted == [marker, marker]

    set_probe("window_visible", "11:42")
    expected = "visual checks paused" if opened else "scheduled notice submitted"
    assert host.tick("2026-12-01T19:00:00") == expected
    assert grant_state(host)["last_reopen_blocked_at"] == marker


@pytest.mark.parametrize(("time", "visual", "prior", "eligible"), [
    ("16:40", {"blocked_at": "2026-12-01T16:04+08:00"}, {}, False),
    ("17:00", {"blocked_at": "2026-12-01T16:45+08:00"}, {}, False),
    ("17:00", {"blocked_at": "2026-12-01T16:30+08:00"}, {}, True),
    ("17:00", {"blocked_at": "bad"}, {}, False),
    (
        "17:00", {"blocked_at": "2026-12-01T16:04+08:00"},
        {"reverify": {
            "blocked_at": "2026-12-01T16:04+08:00", "outcome": "still_blocked",
        }},
        False,
    ),
    (
        "17:00", {"blocked_at": "2026-12-01T16:04+08:00"},
        {"reverify": {
            "blocked_at": "2026-11-30T16:04+08:00", "outcome": "still_blocked",
        }},
        True,
    ),
])
def test_reopen_respects_login_blocker_identity_and_cooldown(
    host, time, visual, prior, eligible,
):
    from daily_wechat_probe import ProbeResult

    at = datetime.fromisoformat(f"2026-12-01T{time}+08:00")
    assert host.launcher.can_attempt_reopen(
        ProbeResult("mini_program_closed"), visual | {"login_blocked": True}, prior, at,
    ) is eligible


@pytest.mark.parametrize(("outcome", "expected"), [
    ((0, '{"status":"opened"}'), True),
    ((0, '{"status":"already_open"}'), True),
    ((1, '{"status":"opened"}'), False),
    ((0, '{"status":"login_required"}'), False),
    ((0, '[]'), False),
    ((0, '{"status":[]}'), False),
    ((0, 'not json'), False),
    (OSError("missing swift"), False),
    (subprocess.TimeoutExpired("/usr/bin/swift", 20), False),
])
def test_reopen_subprocess_is_bounded_and_accepts_only_success(
    host, monkeypatch, outcome, expected,
):
    launcher = host.launcher

    def run(argv, **options):
        assert argv == [
            "/usr/bin/swift",
            str(launcher.SERVICE_ROOT / ".agents/skills/wechat-remote-recovery"
                / "scripts/open_trend_pro.swift"),
        ]
        assert options == {
            "capture_output": True, "stdin": subprocess.DEVNULL,
            "text": True, "timeout": 20.0,
        }
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(argv, outcome[0], stdout=outcome[1])

    monkeypatch.setattr(launcher.subprocess, "run", run)
    helper = runpy.run_path(launcher.__file__)["reopen_wechat_window"]
    assert helper() is expected


@pytest.mark.parametrize("outage", ["mini_program_closed", "wechat_not_running"])
def test_inconclusive_reprobe_preserves_morning_outage(host, monkeypatch, outage):
    from daily_wechat_probe import ProbeResult

    host.tick("2026-12-01T16:00:00")
    attempts = []
    alerts = []

    def probe():
        if not attempts:
            return ProbeResult(outage)
        if outage == "wechat_not_running":
            raise OSError("window readback unavailable")
        return ProbeResult("probe_unavailable")

    def notify(_home, _incident, payload):
        alerts.append(payload["kind"])
        return "sent", None

    monkeypatch.setattr(host.launcher, "probe_wechat_window", probe)
    monkeypatch.setattr(
        host.launcher, "reopen_wechat_window", lambda **_: attempts.append(True),
    )
    monkeypatch.setattr(host.launcher, "notify_wechat_alert", notify)

    assert host.tick("2026-12-02T08:00:00") == "scheduled notice submitted"
    prompt = host.actions.events[-1][1]
    assert "wechat-remote-recovery/SKILL.md" not in prompt
    assert "不要打开微信" in prompt
    assert "冻结视觉证据池" in prompt and "publish-report" in prompt
    assert alerts == [outage] and attempts == [True]
    assert grant_state(host)["last_probe"] == {
        "status": outage, "checked_at": "2026-12-02T08:00:00+08:00",
        "window_key": None, "reprobe_status": "probe_unavailable",
    }


def test_pending_qr_cleanup_preserves_morning_frozen_evidence(paused_host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    host, _, _ = paused_host
    original, _ = host.actions.events[0]
    assert host.skill("recover", {
        "observed_at": "2026-12-01T16:06:00+08:00",
        "blocker": "login_security", "source": "fixture/unverified-qr-cleanup",
        "refresh_blocker": True, "qr_cleanup_pending": True,
    })["status"] == "login_security"
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: ProbeResult("mini_program_closed", login_window_visible=True),
    )

    def unexpected_reopen(**_):
        pytest.fail("visible login must not trigger the reopen helper")

    monkeypatch.setattr(host.launcher, "reopen_wechat_window", unexpected_reopen)
    assert host.tick("2026-12-02T08:00:00") == "scheduled notice submitted"
    assert len(host.actions.events) == 2
    terminal, notice = host.actions.events[-1]
    assert terminal == original
    for required in (
        "不要打开微信、操作登录", "冻结视觉证据池", "held-exit-targets",
        "已有经核实且适用于报告日的事实时", "publish-report", "零趋势动物 API",
    ):
        assert required in notice
    for forbidden in (
        "capture_wechat_qr.py", "deliver_qr.py", "open_trend_pro.swift",
        "--reverify-token",
    ):
        assert forbidden not in notice
    assert host.skill("status", {}) == {
        "status": "login_security", "qr_cleanup_pending": True,
    }
    assert host.tick("2026-12-02T08:00:00") == "slot already handled"
    assert host.tick("2026-12-02T09:00:00") == "visual checks paused"
    assert len(host.actions.events) == 2


@pytest.mark.parametrize("outage", ["wechat_not_running", "mini_program_closed"])
def test_pending_cleanup_frozen_evidence_after_failed_reopen(
    paused_host, monkeypatch, outage,
):
    from daily_wechat_probe import ProbeResult

    host, _, _ = paused_host
    original, _ = host.actions.events[0]
    assert host.skill("recover", {
        "observed_at": "2026-12-01T16:06:00+08:00",
        "blocker": "login_security", "source": "fixture/unverified-qr-cleanup",
        "refresh_blocker": True, "qr_cleanup_pending": True,
    })["status"] == "login_security"
    boundary_events = []

    def probe():
        boundary_events.append("probe")
        return ProbeResult(outage, login_window_visible=False)

    def reopen(**_):
        boundary_events.append("reopen")
        return False

    monkeypatch.setattr(host.launcher, "probe_wechat_window", probe)
    monkeypatch.setattr(host.launcher, "reopen_wechat_window", reopen)
    assert host.tick("2026-12-02T08:00:00") == "scheduled notice submitted"
    assert len(host.actions.events) == 2
    terminal, notice = host.actions.events[-1]
    assert terminal == original
    for required in (
        "不要打开微信、操作登录", "冻结视觉证据池", "held-exit-targets",
        "已有经核实且适用于报告日的事实时", "publish-report", "零趋势动物 API",
    ):
        assert required in notice
    for forbidden in (
        "capture_wechat_qr.py", "deliver_qr.py", "open_trend_pro.swift",
        "--reverify-token",
    ):
        assert forbidden not in notice
    assert host.skill("status", {}) == {
        "status": "login_security", "qr_cleanup_pending": True,
    }
    assert host.tick("2026-12-02T08:00:00") == "slot already handled"
    assert boundary_events == ["probe", "reopen", "probe"]
    assert len(host.actions.events) == 2


def test_paused_morning_reprobe_preserves_frozen_evidence(paused_host, monkeypatch):
    host, set_probe, _ = paused_host
    original, _ = host.actions.events[0]
    set_probe("wechat_not_running")
    reopened = []

    def reopen(**_):
        reopened.append(True)
        set_probe("probe_unavailable")
        return False

    monkeypatch.setattr(host.launcher, "reopen_wechat_window", reopen)
    assert host.tick("2026-12-02T08:00:00") == "scheduled notice submitted"
    assert reopened == [True] and len(host.actions.events) == 2
    terminal, notice = host.actions.events[-1]
    assert terminal == original
    for required in (
        "不要打开微信、操作登录", "冻结视觉证据池", "held-exit-targets",
        "publish-report", "零趋势动物 API",
    ):
        assert required in notice
    for forbidden in ("capture_wechat_qr.py", "deliver_qr.py", "open_trend_pro.swift"):
        assert forbidden not in notice
    assert host.skill("status", {}) == {"status": "login_security"}
    assert host.tick("2026-12-02T08:00:00") == "slot already handled"
    assert host.tick("2026-12-02T09:00:00") == "visual checks paused"
    assert reopened == [True] and len(host.actions.events) == 2


@pytest.mark.parametrize("problem", [
    "corrupt", "symlink", "write_failed", "read_recursion", "write_recursion",
])
def test_blocked_wechat_reopen_requires_trusted_durable_state(
    paused_host, monkeypatch, problem,
):
    host, set_probe, _ = paused_host
    set_probe("wechat_not_running")
    path = host.state / "wechat-probe-state.json"
    if problem == "corrupt":
        path.write_text("{")
    elif problem == "symlink":
        target = path.with_name("other-probe-state.json")
        path.rename(target)
        path.symlink_to(target)
    else:
        operation = (
            "read_probe_state" if problem == "read_recursion" else "write_probe_state"
        )
        error = OSError if problem == "write_failed" else RecursionError

        def fail_state_io(*_):
            raise error("probe state unavailable")

        monkeypatch.setattr(host.launcher.daily_wechat_probe, operation, fail_state_io)

    attempts = []
    monkeypatch.setattr(
        host.launcher, "reopen_wechat_window", lambda **_: attempts.append(True),
    )
    assert host.tick("2026-12-01T17:00:00") == "visual checks paused"
    assert attempts == []


def test_morning_fallback_survives_probe_state_recursion_error(host, monkeypatch):
    from daily_wechat_probe import ProbeResult

    host.tick("2026-12-01T16:00:00")

    def fail_read(_path):
        raise RecursionError("probe state nesting limit")

    monkeypatch.setattr(host.launcher.daily_wechat_probe, "read_probe_state", fail_read)
    monkeypatch.setattr(
        host.launcher, "probe_wechat_window",
        lambda: ProbeResult("mini_program_closed"),
    )
    assert host.tick("2026-12-02T08:00:00") == "scheduled notice submitted"
    prompt = host.actions.events[-1][1]
    assert "不要打开微信" in prompt and "冻结" in prompt
    assert "held-exit-targets" in prompt and "publish-report" in prompt


@pytest.mark.parametrize("verified", [False, True], ids=["manual", "token"])
def test_confirmed_recovery_clears_exited_wechat_reservation(
    paused_host, monkeypatch, redeem, verified,
):
    host, set_probe, _ = paused_host
    set_probe("wechat_not_running")
    attempts = []
    monkeypatch.setattr(
        host.launcher, "reopen_wechat_window", lambda **_: attempts.append(True),
    )
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    assert attempts == [True]

    set_probe("window_visible", "11:42")
    assert host.tick("2026-12-01T18:00:00") == "scheduled notice submitted"
    state = grant_state(host)
    assert state["last_reopen_blocked_at"] == "2026-12-01T16:04:00+08:00"
    evidence = reverify_evidence() | {
        "observed_at": "2026-12-01T18:05:00+08:00",
        "page_timestamp": "2026-12-01T18:00:00+08:00",
    }
    if verified:
        result = redeem(
            host, state["reverify"]["token"], evidence, now="2026-12-01T18:06+08:00",
        )
    else:
        result = host.skill("recover", evidence | {"manual_confirmation": True})
    assert result["status"] == "recovered"
    assert "last_reopen_blocked_at" not in grant_state(host)

    blocker = {
        "observed_at": "2026-12-01T18:10+08:00",
        "blocker": "login_security", "source": "fixture/next-security-prompt",
    }
    assert host.skill("board", blocker)["status"] == "login_security"
    set_probe("wechat_not_running")
    assert host.tick("2026-12-01T19:00:00") == "scheduled notice submitted"
    assert grant_state(host)["last_reopen_blocked_at"] == "2026-12-01T18:10:00+08:00"
    assert host.tick("2026-12-01T20:00:00") == "scheduled notice submitted"
    assert attempts == [True, True, True]


def test_reopened_same_window_can_replace_expired_reverify_grant(
    paused_host, monkeypatch,
):
    host, set_probe, alerts = paused_host
    set_probe("window_visible", "11:42")
    assert host.tick("2026-12-01T17:00:00") == "scheduled notice submitted"
    first = grant_state(host)["reverify"]
    assert first["outcome"] == "dispatched" and first["seen_non_visible"] is False
    assert first["expires_at"] == "2026-12-01T17:55:00+08:00"
    set_probe("mini_program_closed")

    def reopen(**_):
        set_probe("window_visible", "11:42")
        return True

    monkeypatch.setattr(host.launcher, "reopen_wechat_window", reopen)
    assert host.tick("2026-12-01T18:00:00") == "scheduled notice submitted"
    second = grant_state(host)["reverify"]
    assert second["window_key"] == first["window_key"]
    assert second["blocked_at"] == first["blocked_at"]
    assert second["token"] != first["token"] and second["outcome"] == "dispatched"
    assert second["expires_at"] == "2026-12-01T18:55:00+08:00"
    assert len(alerts) == 1
