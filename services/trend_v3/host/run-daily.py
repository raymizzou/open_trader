#!/opt/homebrew/opt/python@3.12/libexec/bin/python3
"""Dispatch the Trend V3 report to the existing local trend_v3 Herdr space."""

import argparse
import ctypes
import fcntl
import json
import os
import re
import shlex
import sqlite3
import stat
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from zoneinfo import ZoneInfo

import daily_wechat_probe
from daily_lifecycle import cleanup_old_tabs, record_launch
from daily_release import PIN, SERVICE_ROOT, SPACE_ID

if SERVICE_ROOT is not None:
    sys.path.insert(0, str(SERVICE_ROOT / "src"))

probe_wechat_window = daily_wechat_probe.probe_wechat_window
notify_wechat_alert = daily_wechat_probe.send_configured_alert

TAIPEI = ZoneInfo("Asia/Taipei")
HERDR_BUNDLE = Path("/Applications/Herdr.app")
HERDR_STARTUP_SECONDS = 12
OPEN_TREND_PRO_TIMEOUT = 20.0
CONFIRMED_NOT_SENT = frozenset({
    "original tab busy", "Herdr focus unknown", "original tab activity changed",
    "notice was not sent", "existing tab; launch skipped",
    "dispatch already in progress; launch skipped",
})
DEFERRED_INCIDENT = "deferred_incident_recovery"
INCIDENT_CLAIMED = "incident_recovery_claimed"
COMPLETED_HOURLY = (True, "skipped_expired", "skipped_paused", DEFERRED_INCIDENT)
RESUME_ERROR = (
    "interrupted replacement cannot be safely resumed; inspect tabs and state"
)
ROLLBACK_IDENTITY_ERROR = (
    "aborted replacement rollback could not verify restored original tab"
)


class DispatchError(Exception):
    """A safe operator-facing error. Never include Herdr output or argv."""


class HerdrNotExecuted(DispatchError):
    """The OS rejected execution before the Herdr command could run."""


def herdr(app, operation, *args, timeout=10):
    try:
        result = subprocess.run(
            [app, *args],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise DispatchError(f"{operation} timed out") from None
    except OSError as error:
        if error.filename == str(app):
            raise HerdrNotExecuted(
                f"{operation}: could not execute herdr-app"
            ) from None
        raise DispatchError(f"{operation}: local CLI I/O failed") from None
    if result.returncode:
        raise DispatchError(f"{operation} failed (exit {result.returncode})")
    try:
        data = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        raise DispatchError(f"{operation}: invalid JSON reply") from None
    if not isinstance(data, dict) or "error" in data:
        raise DispatchError(f"{operation}: invalid Herdr reply")
    return data


def gui_command(operation, argv):
    try:
        return subprocess.run(
            argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            timeout=5,
        ).returncode
    except subprocess.TimeoutExpired:
        raise DispatchError(f"{operation} timed out") from None
    except OSError:
        raise DispatchError(f"{operation}: could not execute system command") from None


def read_inventory(app, timeout=10):
    inventory = herdr(app, "Herdr inventory", "ls", timeout=timeout)
    if not isinstance(inventory.get("spaces"), list):
        raise DispatchError("Herdr inventory: missing spaces")
    return inventory


def inventory_with_startup(app):
    try:
        return read_inventory(app)
    except HerdrNotExecuted:
        raise
    except DispatchError as error:
        process_status = gui_command(
            "Herdr process check", ["/usr/bin/pgrep", "-x", "Herdr"]
        )
        if process_status == 0:
            raise DispatchError(f"{error}; Herdr is already running") from None
        if process_status != 1:
            raise DispatchError(
                f"{error}; could not verify that Herdr is closed"
            ) from None

    if not os.access(HERDR_BUNDLE / "Contents/MacOS/Herdr", os.X_OK):
        raise DispatchError(
            "verified Herdr application is missing or is not executable"
        )
    status = gui_command(
        "Herdr background start", ["/usr/bin/open", "-g", "-a", str(HERDR_BUNDLE)]
    )
    if status:
        raise DispatchError(f"Herdr background start failed (exit {status})")

    deadline = time.monotonic() + HERDR_STARTUP_SECONDS
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            return read_inventory(app, timeout=min(2, remaining))
        except DispatchError:
            time.sleep(min(0.5, max(0, deadline - time.monotonic())))
    raise DispatchError(
        f"Herdr startup timed out after {HERDR_STARTUP_SECONDS}s waiting for inventory"
    )


def verified_space(inventory, home):
    try:
        spaces = inventory["spaces"]
        [space] = [space for space in spaces if space["id"] == SPACE_ID]
        if (
            space["name"] != "trend_v3"
            or space["folder"] != str(home / ".local/share/trend-animals")
            or space["machine"] is not None
            or not isinstance(space["tabs"], list)
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise DispatchError(
            "verified local trend_v3 space is absent or changed"
        ) from None
    return space


def hourly_state(root):
    return root / "reports/_evidence/.hourly-visual.json"


def hourly_command(root, day, launch, at):
    skill = SERVICE_ROOT / ".agents/skills/trend-v3-daily-report/hourly_visual.py"
    slot = at.astimezone(TAIPEI).replace(minute=0, second=0, microsecond=0)
    command = [
        sys.executable, str(skill),
        "--state", str(hourly_state(root)), "--day", day, "--launch", launch,
        "--slot", slot.isoformat(timespec="minutes"),
    ]
    return shlex.join(command)


def hourly_capture_prompt(command, *, frozen_only=False):
    option = " --frozen-only" if frozen_only else ""
    return (
        "按状态和恢复限制，在保留本轮画面、核查持仓或准备发布输入前，运行一次以下命令。"
        "保留其 JSON，按同版 Skill 直接使用返回路径贯穿本轮。\n"
        f"{command} prepare-capture{option}\n"
    )


def scheduled_origin(day, launch):
    return (
        f"Initialize the scheduled daily session for {day} (Asia/Taipei). "
        f"Original immutable host launch ID: {launch}. "
    )


def reserve_capture_wake(home, day, launch, at, notice):
    from trend_v3.paper_authority import read_json

    command = hourly_command(home / ".local/share/trend-animals", day, launch, at)
    lines = notice.splitlines()
    if f"{command} prepare-capture --frozen-only" in lines:
        mode = "frozen_only"
    elif f"{command} prepare-capture" in lines:
        mode = "normal"
    else:
        return
    marker = home / ".config/trend-animals/daily-state/scheduled-slot.json"
    slot = at.astimezone(TAIPEI).replace(minute=0, second=0, microsecond=0)
    slot_key = slot.isoformat(timespec="minutes")
    try:
        recorded = read_json(marker)
    except FileNotFoundError:
        recorded = {}
    if recorded.get("slot", "") > slot_key:
        raise DispatchError("hourly capture wake has been superseded")
    reserve_slot(marker, {"slot": slot_key, "day": day, "launch": launch, "mode": mode})


def remote_recovery_instructions(at, opener, *, refresh=False):
    skill = SERVICE_ROOT / ".agents/skills/wechat-remote-recovery/SKILL.md"
    if refresh:
        capture = (
            "运行 capture_wechat_qr.py capture --refresh --max-restarts 2；"
            "若返回 refresh_baseline_qr_not_found，改用 capture --max-restarts 2。"
        )
    else:
        capture = "运行 capture_wechat_qr.py capture --max-restarts 2。"
    return (
        f"按同版 {skill} 恢复。"
        "先核实是否已经登录。已登录时只使用以下同版助手。它登记共用额度后"
        "调用限权 open_trend_pro.swift，并用探针核实小程序。\n"
        f"{opener}\n"
        "只在确认仍是官方常规登录界面时取码；读屏不明时保持零登录操作。"
        f"{capture}"
        "捕获会先尝试「进入微信」，未进入主窗口则自动切换账号取得 QR。"
        "若为 already_logged_in，使用上述助手并核实小程序。"
        "若本轮返回 qr_ready 且 qr_verified: true，先用现场时刻和脱敏 source 提交 "
        "blocker: login_security、qr_cleanup_pending: true。首次用 probe，原已暂停用 "
        "recover 加 refresh_blocker: true。用 status 核实标志后，才以本次 output_path "
        "作 qr_path 运行 "
        'deliver_qr.py feishu --qr "$qr_path" --config '
        "~/.config/trend-animals/wechat-alert.json。确认 sent 后运行 "
        "capture_wechat_qr.py wait-login --timeout 120；投递 unknown 时不重发，"
        "只读回登录结果并记录未确认。"
        "确认仍需登录且本轮取码失败时，运行 "
        f"deliver_qr.py feishu-notice --slot {at.isoformat(timespec='minutes')} "
        "--config ~/.config/trend-animals/wechat-alert.json，"
        "记录 sent、failed 或 unknown。"
        "无码提示只发本轮一次；无需等待人工回复。"
        "登录后使用上述助手，实际读回金融资产母榜。"
        "凡捕获过 QR，成功或失败后均须核对投递助手的清理结果，并用 "
        '[ -n "$qr_path" ] && test ! -e "$qr_path" 核实原临时文件已清除。'
        "local_cleanup_ok: false 时，即使原路径已不存在，也保留待核并提示 Ray。"
        "清理失败或未确认时保留 qr_cleanup_pending，"
        "不再取码或发送新码，不写二维码路径。"
        "遇 CAPTCHA、滑块、短信、好友验证、封禁或 security_challenge，"
        "用现场来源提交 blocker: login_security、hard_stop: true，立即停止微信操作。"
        "遇登录超时或投递失败，完成 QR 清理并用现场来源记录 blocker: login_security。"
        "若原已暂停且恢复失败，以 recover 记录 blocker 与 refresh_blocker: true。"
        "已暂停且恢复成功时，以 recover 提交现场「金融资产」母榜证据和 "
        'remote_recovery: {"mode": "direct", "window_visible": true}；'
        '扫码恢复用 mode: "qr" 并附 qr_cleanup_verified: true。'
        "只有核实待清理的那一张已清除，才附 pending_qr_cleanup_verified: true。"
        "原码已清理但尚未登录时，用 recover 和 refresh_blocker: true 记录相同的 "
        "remote_recovery 清理证明，读榜仍暂停。"
        "取得 recovered 后继续本时段观察。需介入的安全挑战立即提示 Ray。"
        "恢复未完成时按下文冻结证据流程继续。"
    )


def report_round(home, day, launch, at):
    slot = at.astimezone(TAIPEI).replace(minute=0, second=0, microsecond=0)
    return (
        home / ".local/share/trend-animals/reports/_evidence" / day
        / ".hourly-rounds" / launch / slot.isoformat(timespec="minutes")
    )


def window_recovery_command(round_dir, operation):
    return shlex.join([
        sys.executable, str(SERVICE_ROOT / "host/daily_wechat_probe.py"),
        operation, "--state", str(round_dir / "unresponsive-recovery.json"),
    ])


def hourly_publication_rules(round_dir):
    return (
        "截图归档及暂存一律用独立的 0600 单链接副本，禁止硬链接。"
        "正式 frames/ 若已有历史同名硬链接，保留历史文件并核实原始来源和摘要；"
        "本版用独立副本的新文件名及新引用，保留原观察时间和摘要。"
        f"在本轮私有目录 {round_dir} 保存发布记录。首次调用前记录正式基线和目标槽位。"
        "仅在提交前明确失败，并只读核实 latest-revision.json 与基线一致、"
        "无 publication-pending.json、无目标 vNN/ 且无并发发布者时，"
        "才可修正暂存并在本轮最多补跑一次。先在本轮记录已用额度，重启不重置。"
        "结果未知、基线已变或发现发布意图时停止并查正式目录和回执；"
        "已提交、结果未知或第二次失败均禁止重放及重复触发下游。"
    )


def hourly_prompt(
    home, day, launch, at, *, opening=False, recovery_allowed=True, refresh=False,
    window_recovery=None,
):
    skill = SERVICE_ROOT / ".agents/skills/trend-v3-daily-report/SKILL.md"
    command = hourly_command(home / ".local/share/trend-animals", day, launch, at)
    round_dir = report_round(home, day, launch, at)
    origin = scheduled_origin(day, launch) if opening else ""
    if window_recovery is None:
        window_recovery = recovery_allowed and not refresh
    if refresh:
        gate = (
            "先在此命令后加 status。hard_stop: true 时立即停止微信操作。"
            "若仍为 login_security 且没有 hard_stop: true，"
            "本轮可执行一次登录恢复，确认仍需登录时再刷新二维码。"
            "若已是 ready，按本时段正常观察。"
        )
    elif opening and at.hour == 16 and recovery_allowed:
        gate = (
            "先在此命令后加 status。hard_stop: true 时立即停止微信操作。"
            "status 为 ready，或 login_security 且没有 hard_stop: true 时，"
            "如小程序不可用或已有暂停，允许恢复一次。"
        )
    else:
        gate = "先在此命令后加 status；有暂停则停手。"
        if recovery_allowed:
            gate += (
                "从 ready 开始的观察中首次遇微信退出、小程序关闭或常规登录提示时，"
                "当轮可恢复一次，之后由主机在后续整点检查。"
            )
        elif not window_recovery:
            gate += "只核实当前可见的小程序，不运行微信恢复助手或操作登录。"
    if window_recovery:
        gate += "采集异常流程仅恢复已登录窗口，须有主机送达证明。停止于登录或安全提示。"
    if recovery_allowed:
        gate += "status 显示 qr_cleanup_pending: true 时，先核实原码清理，禁止再取码。"
    recovery = ""
    if window_recovery:
        recover = window_recovery_command(round_dir, "recover-collection")
        claim_refresh = window_recovery_command(round_dir, "claim-refresh")
        recovery = (
            "先核对每一步应取得的现场证据。打开、刷新、母榜、分页、成分和持仓搜索"
            "明确失败或等待到期时立即提交。无 JSON 也要用小时命令判断。\n"
            f"{command} collection-check --op <步骤> --outcome <结果>\n"
            "母榜刷新前只用本轮命令领取一次点击权。\n"
            f"{claim_refresh}\n"
            "仅 refresh_once 且未过 slot_end 才点一次底栏「刷新」。"
            "仅确认未送达时带返回的 token 执行 --not-sent；其余只读。"
            "步骤及结果取值见同版 Skill。已有画面用原取证命令提交一次。"
            "返回 diagnose 时先只读核实阻断。两次无响应的只读复核后，"
            "由助手登记额度并最小化调出一次。仍无进展且原步未触顶时续同一次恢复。\n"
            f"{recover} --proof <本轮私有证明>\n"
            "同一报告日及整点共用一次额度。中断或未知耗尽额度。window_adjusted 或"
            " window_ready 后实际复核"
            "受阻步骤，母榜已读全即续搜未完成项。仍无进展或未核实则保留 pending。"
        )
    if recovery_allowed:
        opener = window_recovery_command(round_dir, "reopen-after-login")
        recovery += remote_recovery_instructions(at, opener, refresh=refresh)
    fallback = (
        "恢复未完成时检查已有冻结视觉证据池，缺项留待核。"
        "仅收到主机 08:00 冻结指令时，可使用原件执行 held-exit-targets；"
        "已有适用事实则 publish-report，零 API。"
    ) if recovery_allowed or window_recovery else ""
    return origin + (
        f"Read {home / '.config/trend-animals/daily-report-sop.md'} and {skill}. "
        f"小时视觉观察 {at.isoformat(timespec='minutes')}。"
        "先读小时暂停状态。仅在允许时按同版日报技能的「小时视觉观察」，"
        "核对官方微信趋势动物Pro 的金融资产母榜页头与可见行，读到稳定后再取证。"
        "结果未知或已送达的刷新禁止重发。"
        "核对版次基准并核对本轮可刊用事实。"
        "按同版 Skill 在 board 前接入已核实的市场归属与报告日 "
        "applicability targets/target_evidence，"
        "可用 --builtin-calendars 选用内置市场日历。"
        "外部证明只用已有授权原件，夜间不新增 API。"
        "只有程序返回的 publishable_classes 可触发首版，"
        "candidates 才能下钻；旧绿点、较新子项或未知归属不能代替父类适用日。"
        "成稿方向区另按同版冻结母榜显示已证阈值行，保留该类真实行情日和母榜强度。\n"
        f"小时命令: {command}\n"
        f"{gate}{recovery}\n"
        f"{hourly_capture_prompt(command)}"
        "probe、board、members 和 checkpoint 各提交一次。每次先读 stderr 的"
        " collection-progress 决定，再续采、待核或停止。"
        "已有同启动完整母榜基线时可先交首屏给 probe，"
        "仅 continue 且返回 unchanged 跳过其余母榜翻页；"
        "仅无基线或返回 scan_required: true 时滚完整榜交 board 和本轮画面 JSON。"
        "遇暂停或无效状态立即停手，按同一决定停止或诊断并恢复，再决定是否留缺。"
        "无可用画面时用 collection-check，不重交同一份证据。\n"
        "另按同版 Skill「原 tab 逐只等待持仓指标更新」运行 SOP 的 "
        "generate.py held-exit-targets；独立于母榜阈值、类更新与 08:00；"
        "无持仓跳过，只补未解决标的，"
        "复用同版已核实原件；旧日期仍 pending，登录暂停则停手。"
        f"{hourly_publication_rules(round_dir)}"
        f"{fallback}"
        "先完成本时段返回的 candidates 下钻与 held-exit-targets 核查。"
        "本轮已有可核实且适用报告日的事实时，按同版 Skill 的正常 "
        "generate.py publish-report 正式入口发布完整日报，补跑仅按上述条件执行。"
        "首次发布不等第二个页面版次；"
        "缺少成分或日历只在受影响项待核。后续仅实质事实或有效性变化出新版本，"
        "重复观察、采集时刻变化和重启沿用原版。保留未被推翻事实的原件和观察时间。"
        "本版截至采用本轮真实截至，不以页面更新时间替代。"
        "按实际原 tab 启动时间 closeout。"
        "只有时间标签而无可刊用事实时不发布，等下一轮。"
        "夜间日报采集仅本轮已授权视觉来源，零 API、零核价，不修改收藏。"
        "独立主机规划通知后的只读模拟规划按同版模拟盘 Skill 既有权限核验，"
        "不扩趋势动物 API 范围。"
        "日报上传本身不授予订单权限。可信主机发 planning-only 通知后，"
        "可在同一原 tab 用同版 plan 生成并展示 T 日待确认计划；"
        "T−1 日 16:00–23:59 只允许规划，不运行 scheduled-danger 或执行命令。"
        "从 T 日 00:00 起按同版 Skill 等独立执行交接。"
        "开仓、平仓与止盈均须用户明确确认并遵守有效市场窗口。"
        "原 tab 路径须 T 日原 tab 新确认，也可在 T 日互动日报或飞书卡片确认。"
        "旧回复不可跨日授权。"
    )


def prepare_collection_slot(home, day, at):
    try:
        daily_wechat_probe.prepare_collection_slot(home, day, at)
    except (OSError, ValueError, RecursionError):
        # A visual notice can still collect or publish without a recovery grant.
        pass


def authorize_collection_notice(home, day, launch, at, notice, now):
    directory = report_round(home, day, launch, at)
    ordinary_command = window_recovery_command(directory, "recover-collection")
    lines = notice.splitlines()
    ordinary = any(line.startswith(ordinary_command + " --proof ") for line in lines)
    login = window_recovery_command(directory, "reopen-after-login") in lines
    if not (ordinary or login):
        return
    try:
        daily_wechat_probe.authorize_collection_window(
            home, day, launch, at, now, ordinary=ordinary, login=login,
        )
    except (OSError, ValueError, RecursionError):
        # The notice was already delivered. A failed grant cannot replay it.
        pass


def recovery_hourly_prompt(home, day, launch, at, *, opening=False, refresh=False):
    return (
        hourly_prompt(home, day, launch, at, opening=opening, refresh=refresh)
        + "主机未能确认小程序窗口。先完成上述恢复与现场核验，再读榜。"
    )


def hourly_refresh_prompt(home, day, launch, at, *, opening=False):
    return hourly_prompt(home, day, launch, at, opening=opening, refresh=True)


def available_evidence_prompt(home, day, launch, at, probe_status, *, opening=False):
    command = hourly_command(home / ".local/share/trend-animals", day, launch, at)
    skill = SERVICE_ROOT / ".agents/skills/trend-v3-daily-report/SKILL.md"
    reason = daily_wechat_probe.ALERT_REASONS.get(probe_status, "未核实官方微信窗口")
    origin = scheduled_origin(day, launch) if opening else ""
    return origin + (
        f"Read {home / '.config/trend-animals/daily-report-sop.md'} and {skill}. "
        f"小时视觉观察 {at.isoformat(timespec='minutes')}。先读小时暂停状态。"
        f"08:00 主机检查：{reason}。不要打开微信、操作登录或截取空白画面。\n"
        f"小时命令: {command}\n"
        f"{hourly_capture_prompt(command, frozen_only=True)}"
        f"{hourly_publication_rules(report_round(home, day, launch, at))}"
        "按同版 Skill 检查已有冻结视觉证据池，运行 generate.py held-exit-targets，"
        "仅使用现有已授权的原件，缺失项留待核。已有经核实且适用于报告日的事实时，"
        "用 generate.py publish-report 正常入口刊发完整日报。零趋势动物 API。"
    )


def reverify_prompt(
    home, day, launch, at, token, *, opening=False, cleanup_pending=False,
):
    command = hourly_command(home / ".local/share/trend-animals", day, launch, at)
    verification = f"{command} recover --reverify-token {token}"
    origin = scheduled_origin(day, launch) if opening else ""
    cleanup = (
        "共享暂停记录 qr_cleanup_pending: true。先核实原待清理的二维码已清除，"
        "不能确认则保持暂停。不得取新码或用其他二维码的清理证明。"
        "母榜证据的 remote_recovery 还须附 pending_qr_cleanup_verified: true。"
        if cleanup_pending else ""
    )
    return origin + (
        "主机已检测到官方「趋势动物Pro」窗口，小时视觉暂停仍有效。"
        "先只读检查「趋势动物Pro」当前画面。复验期间禁止操作微信主窗口、登录及安全验证。"
        "如有登录或安全验证提示，保持零点击，记录观测时点、现场来源及 "
        "blocker: login_security，明确安全挑战附 hard_stop: true。"
        "运行以下命令后立即停止。\n"
        f"{verification} <blocker.json>\n"
        "确认小程序已登录且没有验证提示后，如当前在首页或其他页面，"
        "可在小程序内导航至「大类资产 → 金融资产」。"
        "若本次恢复曾捕获登录码，先核实对应临时文件已清理，扫码证据附 "
        "remote_recovery.mode: qr 和 qr_cleanup_verified: true。"
        f"{cleanup}核对金融资产母榜及页面更新时间后提交证据。\n"
        f"{verification} <evidence.json>\n"
        "只在返回 recovered 后继续本小时观察和 held-exit-targets。"
        "以下小时指令仅在 recovered 后执行。\n"
        + hourly_prompt(home, day, launch, at, recovery_allowed=False)
    )


def pinned_daily_sop(sop):
    if not sop.is_file():
        return False
    text = sop.read_text()
    sha = r"\b[0-9a-f]{40}\b"
    paths = re.findall(r"skill-releases/([0-9a-f]{40})(?:/|\b)", text)
    private = set(re.findall(r"private-entry-releases/([0-9a-f]{40})(?:/|\b)", text))
    if set(paths) != {PIN} or set(re.findall(sha, text)) - ({PIN} | private):
        return False
    shell = re.sub(r"\\\n", " ", text)
    report_refs = re.findall(r"open_trader@([0-9a-f]{40})\b", text)
    report_refs += re.findall(r"指定的完整提交为\s*\x60?([0-9a-f]{40})", text)
    for command in re.findall(r"\bgit\s+-C\b[^\n;]+", shell):
        report_refs.extend(re.findall(sha, command))
    if any(ref != PIN for ref in report_refs):
        return False

    value = r"""(?:"([^"\n]*)"|'([^'\n]*)'|([^\s"'\x60;]*))"""
    assignments = [
        next(part for part in match.groups() if part is not None)
        for match in re.finditer(r"\breport_sha\s*=[^\S\n]*" + value, shell)
    ]
    if any(assigned != PIN for assigned in assignments):
        return False
    allowed = {PIN, "$report_sha", "${report_sha}"} if assignments else {PIN}
    for command in re.findall(r"\bpublish-report\b[^\n\x60;]*", shell):
        args = list(re.finditer(r"\s--release(?:\s+|=)" + value, command))
        if len(args) != len(re.findall(r"\s--release(?=\s|=|$)", command)):
            return False
        for match in args:
            double, single, bare = match.groups()
            if single is not None:
                if single != PIN:
                    return False
            elif (double if double is not None else bare) not in allowed:
                return False
    return True


def dispatch(
    home, root, day, tab_name, attempted, smoke, *, observation_at=None,
    prompt_builder=hourly_prompt,
):
    started = time.monotonic()
    app = home / ".local/bin/herdr-app"
    codex = home / ".local/bin/codex"
    sop = home / ".config/trend-animals/daily-report-sop.md"
    report = root / ("rehearsal" if smoke else "reports") / f"{day}.html"
    try:
        report_stat = report.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(report_stat.st_mode):
            raise DispatchError("report path is occupied by a non-regular file")
        if smoke:
            return "existing report; launch skipped"

    inventory = inventory_with_startup(app)
    space = verified_space(inventory, home)
    if any(tab["name"] == tab_name for tab in space["tabs"]):
        return "existing tab; launch skipped"
    if any(
        tab["name"] == tab_name for item in inventory["spaces"] for tab in item["tabs"]
    ):
        raise DispatchError(
            "matching tab is in another space; inspect Herdr before retrying"
        )
    if attempted.exists():
        raise DispatchError(
            "an earlier dispatch may have started; same-day retry blocked; see SOP"
        )
    if not os.access(codex, os.X_OK):
        raise DispatchError("Codex executable is missing or cannot be executed")
    if not smoke and not pinned_daily_sop(sop):
        raise DispatchError("daily report SOP is missing")
    report.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    permission_args = ["--yolo"]
    launch = uuid.uuid4().hex
    scheduled_at = observation_at
    if smoke:
        permission_args = [
            "--sandbox",
            "workspace-write",
            "-c",
            "sandbox_workspace_write.network_access=true",
            "--ask-for-approval",
            "never",
        ]
        prompt = (
            f"Run an offline REHEARSAL for {day} (Asia/Taipei) using only "
            f"invented UUP data. "
            "Use no APIs, keys, external sources, holdings, trades, "
            "communications or other agents. "
            "Create only a private, self-contained HTML sample with REHEARSAL "
            "visible in the "
            "title and body, a simulated price, signal and rank, and zero "
            "market data fees. "
            f"Use no remote resources. Atomically save it with mode 0600 to {report}. "
            "Reply with that path and stay interactive for Ray."
        )
    else:
        observation_at = observation_at or datetime.now(TAIPEI).replace(
            minute=0, second=0, microsecond=0,
        )
        prompt = prompt_builder(home, day, launch, observation_at, opening=True)
        try:
            cleanup_old_tabs(
                home, root, observation_at.date().isoformat(),
                app, herdr, verified_space,
            )
        except Exception:
            # Cleanup must never suppress today's authorized single dispatch.
            pass
    args = {
        "name": tab_name,
        "space": SPACE_ID,
        "focus": False,
        "folder": str(root),
        "argv": [
            str(codex),
            "--no-daemon",
            "--model",
            "gpt-6.2-sol",
            "-c",
            'model_reasoning_effort="high"',
            "-c",
            'service_tier="default"',
            *permission_args,
            "--cd",
            str(root),
            prompt,
        ],
    }
    # Reserve the date before requesting a side effect. Keep the reservation if
    # Herdr might have received the request or if this process is interrupted.
    if not smoke and scheduled_at is not None:
        prepare_collection_slot(home, day, scheduled_at)
        reserve_capture_wake(home, day, launch, scheduled_at, prompt)
    with attempted.open("x") as marker:
        marker.write(datetime.now(TAIPEI).isoformat(timespec="seconds") + "\n")
        marker.flush()
        os.fsync(marker.fileno())
    try:
        herdr(app, "Herdr tab creation", "do", "tab.new", json.dumps(args))
    except HerdrNotExecuted:
        attempted.unlink()
        raise
    except DispatchError as error:
        raise DispatchError(
            f"{error}; dispatch outcome unknown; same-day retry blocked; see SOP"
        ) from None

    try:
        created = verified_space(herdr(app, "Herdr tab readback", "ls"), home)
        terminals = [
            entry["terminal"]
            for tab in created["tabs"]
            if tab["name"] == tab_name
            for entry in tab["terminals"]
            if entry.get("pane") and entry.get("terminal")
        ]
    except DispatchError as error:
        raise DispatchError(f"{error}; same-day retry blocked; see SOP") from None
    except (KeyError, TypeError, AttributeError):
        terminals = []
    if len(terminals) != 1:
        raise DispatchError(
            "visible tab readback unverified; same-day retry blocked; see SOP"
        )
    if not smoke:
        try:
            [tab] = [t for t in created["tabs"] if t["name"] == tab_name]
            record_launch(home, root, day, launch, tab, terminals[0], SPACE_ID, None)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return (
                f"tab created; terminal={terminals[0]} "
                "(ownership unverified; future cleanup disabled)"
            )
        if scheduled_at is not None and (
            "recover-collection --state" in prompt
            or "reopen-after-login --state" in prompt
        ):
            from daily_handoff import original_owner

            from trend_v3.paper_authority import scheduled_launch

            try:
                owner = scheduled_launch(home, root, day)
                original_owner(home, root, owner)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pass
            else:
                authorize_collection_notice(
                    home, day, launch, scheduled_at, prompt,
                    scheduled_at + timedelta(seconds=time.monotonic() - started),
                )
    pending = (
        "hourly observation pending" if observation_at else "report generation pending"
    )
    return f"tab created; terminal={terminals[0]} ({pending})"


def run(home, day, tab_name, smoke, *, observation_at=None,
        prompt_builder=hourly_prompt):
    root = home / ".local/share/trend-animals"
    state = root / ".dispatch"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / f"{tab_name}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "dispatch already in progress; launch skipped"
        return dispatch(
            home, root, day, tab_name, state / f"{tab_name}.attempted", smoke,
            observation_at=observation_at, prompt_builder=prompt_builder,
        )


def recipient_activity_changed(initial, confirmed, current):
    return any(
        initial.get(key) != confirmed.get(key) or confirmed.get(key) != current.get(key)
        for key in ("address", "turn", "status", "foreground")
    )


def notify_original(
    home, root, launch, notice, *,
    before_send=None, reserve_send=None, slot_expired=None, capture_at=None,
):
    from daily_handoff import original_owner

    from trend_v3.paper_authority import native_tab_matches, native_terminal

    app = home / ".local/bin/herdr-app"
    started = time.monotonic()
    terminal = launch["terminal"]
    try:
        if before_send is not None and not before_send():
            return "notice was not sent"
        session, info = original_owner(home, root, launch)
        status = info["status"]["state"]
        if status not in ("idle", "done"):
            return "original tab busy"
        selection = herdr(app, "Herdr focused tab", "status")
        if not selection.get("tab"):
            return "Herdr focus unknown"
    except (
        DispatchError, OSError, KeyError, TypeError, ValueError,
        subprocess.SubprocessError,
    ):
        if reserve_send is None:
            raise
        return "notice was not sent"
    if reserve_send is not None and not reserve_send():
        return "notice was not sent"
    if capture_at is not None:
        if slot_expired is not None and slot_expired():
            return "notice was not sent"
        prepare_collection_slot(home, launch["day"], capture_at)
        reserve_capture_wake(home, launch["day"], launch["launch"], capture_at, notice)
    try:
        current_session, confirmed = original_owner(home, root, launch)
        current = native_terminal(home, terminal)
        if (
            current_session != session or not native_tab_matches(current, launch)
            or recipient_activity_changed(info, confirmed, current)
        ):
            return "original tab activity changed"
    except (
        DispatchError, OSError, KeyError, TypeError, ValueError,
        subprocess.SubprocessError,
    ):
        return "original tab activity changed"
    guards = ("--if", "idle") if status == "idle" else ()
    if slot_expired is not None and slot_expired():
        return "notice was not sent"
    try:
        reply = herdr(
            home / ".local/bin/hc", "scheduled notice", "send", "--json",
            *guards, terminal, notice,
        )
    except HerdrNotExecuted:
        return "notice was not sent"
    except Exception:
        return "notice outcome unknown; slot reserved"
    if reply.get("started") is not True:
        return "notice acceptance unverified; slot reserved"
    if capture_at is not None and reserve_send is None:
        authorize_collection_notice(
            home, launch["day"], launch["launch"], capture_at, notice,
            capture_at + timedelta(seconds=time.monotonic() - started),
        )
    return "scheduled notice submitted"


def reserve_slot(path, value):
    from daily_lifecycle import atomic_json

    atomic_json(path, value)
    sync_directory(path.parent)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def active_report_day(at):
    return (at.date() + timedelta(days=int(at.hour >= 16))).isoformat()


def process_table():
    result = subprocess.run(
        ["/bin/ps", "-axo", "pid=,ppid=,args="],
        capture_output=True, check=True, timeout=5,
    )
    for row in result.stdout.decode().splitlines():
        pid, parent, command = row.split(None, 2)
        yield int(pid), int(parent), command


def idle_codex_processes(info):
    root_pid = info.get("pid")
    foreground = info["foreground"]
    codex_pid = foreground["pid"]
    argv = foreground.get("argv") or []
    if type(root_pid) is not int or root_pid <= 0 or not argv:
        return False
    starts = [i for i, arg in enumerate(info["argv"]) if Path(arg).name == "codex"]
    if len(starts) != 1 or info["argv"][starts[0] + 1:] != argv[1:]:
        return False
    parents, commands = {}, {}
    for pid, parent, command in process_table():
        parents[pid], commands[pid] = parent, command
    chain = {codex_pid}
    current = codex_pid
    while current != root_pid:
        current = parents.get(current)
        if current is None or current in chain:
            return False
        chain.add(current)

    # Codex can be idle while its own fixed MCP servers remain connected.
    node = "/Applications/ChatGPT.app/Contents/Resources/cua_node/bin/node_repl"
    review_graph = (
        "/opt/homebrew/Cellar/python@3.12/3.12.12/Frameworks/Python.framework/"
        "Versions/3.12/Resources/Python.app/Contents/MacOS/Python"
        " -m code_review_graph serve"
    )
    mode_host = (
        str(Path(argv[0]).with_name("codex-code-mode-host")) + " --listen grpc+stdio://"
    )
    app_server = (
        "/Applications/ChatGPT.app/Contents/Resources/codex-cli/"
        "CodexCLI.app/Contents/MacOS/codex app-server --listen stdio://"
    )
    nodes = {node, f"{node} --require-browser-access"}
    allowed = chain | {
        pid for pid, parent in parents.items()
        if parent == codex_pid and commands[pid] in nodes | {review_graph, mode_host}
    }
    allowed.update(
        pid for pid, parent in parents.items()
        if parent in allowed and commands[parent] in nodes
        and commands[pid] == app_server
    )
    return root_pid in parents and not any(
        parent in allowed and pid not in allowed for pid, parent in parents.items()
    )


def idle_transcript(records):
    active = False
    calls = set()
    for record in records:
        item = record.get("payload", {})
        kind = item.get("type")
        if record.get("type") == "event_msg":
            if kind == "task_started":
                active = True
            elif kind == "task_complete":
                active = False
        elif record.get("type") == "response_item":
            if kind in ("function_call", "custom_tool_call"):
                calls.add(item.get("call_id"))
            elif kind in ("function_call_output", "custom_tool_call_output"):
                calls.discard(item.get("call_id"))
    return not active and not calls


def is_terminal_not_found(error, terminal):
    from trend_v3.paper_authority import strict_json

    if error.returncode != 3:
        return False
    try:
        payload = strict_json(error.stderr)
    except (ValueError, TypeError):
        return False
    detail = payload.get("error") if isinstance(payload, dict) else None
    return (
        isinstance(detail, dict) and detail.get("kind") == "not_found"
        and re.search(rf"\b{re.escape(terminal)}\b", str(detail.get("message", "")))
        is not None
    )


def terminal_matches_launch(info, launch):
    labels = info.get("labels") or {}
    return isinstance(labels, dict) and (
        info.get("address"), info.get("argv"), info.get("created_ms"),
        labels.get("herdr.tab"), labels.get("herdr.space"),
    ) == (
        launch["terminal"], launch.get("argv"), launch.get("created_ms"),
        launch["tab"], launch["space"],
    )


def replacement_owner(home, root, launch, tab):
    from daily_handoff import original_owner

    from trend_v3.paper_authority import (
        native_tab_matches,
        native_terminal,
        session_records,
    )

    terminal = launch["terminal"]
    if tab is None:
        try:
            info = native_terminal(home, terminal)
        except subprocess.CalledProcessError as error:
            if is_terminal_not_found(error, terminal):
                return launch.get("session"), None
            raise DispatchError(
                "original terminal closure could not be verified",
            ) from None
        if (
            not isinstance(info, dict) or info.get("state") != "finished"
            or info.get("address") != terminal
        ):
            raise DispatchError("original terminal is not confirmed closed")
        return launch.get("session"), info
    if (
        tab["name"] != launch["name"] or len(tab["terminals"]) != 1
        or tab["terminals"][0].get("terminal") != terminal
        or not tab["terminals"][0].get("pane")
    ):
        raise DispatchError("original tab ownership is unverified")
    info = native_terminal(home, terminal)
    labels = info.get("labels") or {}
    if (
        info.get("pinned") or labels.get("daily.protect") in ("true", "1")
        or labels.get("daily.cleanup") == "off" or info.get("children")
    ):
        raise DispatchError("original tab is protected or has child terminals")
    if info.get("state") == "finished":
        if not terminal_matches_launch(info, launch | {"tab": tab["id"]}):
            raise DispatchError("finished original terminal identity is unverified")
        return launch.get("session"), info
    if (
        not native_tab_matches(info, launch) or info.get("address") != terminal
        or (info.get("status") or {}).get("state") not in ("idle", "done")
    ):
        raise DispatchError("original tab is active or ownership is unverified")
    if not idle_codex_processes(info):
        raise DispatchError("original tab has active or unverified child processes")
    session, checked = original_owner(home, root, launch)
    if checked != info or not idle_transcript(session_records(home, session, root)):
        raise DispatchError("original tab transcript or activity is unsettled")
    return session, info


def verify_unique_day_tabs(inventory, space_id, name, *, allowed_ids):
    if any(
        tab["name"] == name
        and (space["id"] != space_id or tab["id"] not in allowed_ids)
        for space in inventory["spaces"] for tab in space["tabs"]
    ):
        raise DispatchError("another same-day tab already exists")


def replacement_tab(app, home, name, *, old_id):
    inventory = read_inventory(app)
    space = verified_space(inventory, home)
    tabs = [tab for tab in space["tabs"] if tab["name"] == name]
    if len(tabs) != 1 or tabs[0]["id"] == old_id:
        raise DispatchError("unique new tab readback is unverified")
    verify_unique_day_tabs(inventory, space["id"], name, allowed_ids={tabs[0]["id"]})
    return space, tabs[0]


def rename_exclusive(dir_fd, source_name, target_name):
    library = ctypes.CDLL(None, use_errno=True)
    symbol, flag = {
        "darwin": ("renameatx_np", 4),  # RENAME_EXCL
        "linux": ("renameat2", 1),  # RENAME_NOREPLACE
    }.get(sys.platform, (None, None))
    rename = getattr(library, symbol, None) if symbol else None
    if rename is None:
        raise DispatchError("atomic exclusive rename is unavailable")
    rename.argtypes = (
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    )
    if rename(dir_fd, os.fsencode(source_name), dir_fd, os.fsencode(target_name), flag):
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))


def write_exclusive(path, data):
    tmp = path.with_name(f".{path.name}-{uuid.uuid4().hex}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            rename_exclusive(dir_fd, tmp.name, path.name)
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        tmp.unlink(missing_ok=True)


def wait_for_replacement_owner(home, root, new):
    from daily_handoff import original_owner

    deadline = time.monotonic() + 10
    while True:
        try:
            session, _ = original_owner(home, root, new)
            return session
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DispatchError("replacement Codex session is unverified") from None
            time.sleep(min(0.2, remaining))


def verify_replacement_tab(app, home, new, old_id, error):
    from trend_v3.paper_authority import native_tab_matches, native_terminal

    try:
        space, tab = replacement_tab(app, home, new["name"], old_id=old_id)
        if (
            tab["id"] != new["tab"] or len(tab["terminals"]) != 1
            or tab["terminals"][0].get("terminal") != new["terminal"]
            or not tab["terminals"][0].get("pane")
        ):
            raise ValueError
        info = native_terminal(home, new["terminal"])
        if info.get("address") != new["terminal"] or not native_tab_matches(info, new):
            raise ValueError
        return space
    except (
        DispatchError, OSError, ValueError, KeyError, TypeError,
        subprocess.SubprocessError,
    ):
        raise DispatchError(error) from None


def close_replaced_tab(app, home, root, old, new, old_id, session):
    before_close = (
        "replacement tab disappeared before closing original; old tab retained"
    )
    space = verify_replacement_tab(app, home, new, old_id, before_close)
    closing_tab = next((tab for tab in space["tabs"] if tab["id"] == old_id), None)
    if closing_tab is None:
        return True

    renamed = old | {
        "name": f"{old['name']}-replacing-{old['launch'][:8]}", "session": session,
    }
    try:
        same_session = replacement_owner(home, root, renamed, closing_tab)[0] == session
    except (
        DispatchError, OSError, ValueError, KeyError, TypeError,
        subprocess.SubprocessError,
    ):
        same_session = False

    fresh = verify_replacement_tab(app, home, new, old_id, before_close)
    fresh_old = next((tab for tab in fresh["tabs"] if tab["id"] == old_id), None)
    if fresh_old is None:
        return True
    if len(fresh["tabs"]) < 2:
        raise DispatchError(before_close)
    closing_terminals = closing_tab.get("terminals") or []
    if not same_session or len(closing_terminals) != 1:
        return False
    old_pane = closing_terminals[0].get("pane")
    if (
        fresh_old["name"] != renamed["name"]
        or len(fresh_old["terminals"]) != 1
        or fresh_old["terminals"][0].get("terminal") != old["terminal"]
        or fresh_old["terminals"][0].get("pane") != old_pane
    ):
        return False
    try:
        same_session = replacement_owner(home, root, renamed, fresh_old)[0] == session
    except (
        DispatchError, OSError, ValueError, KeyError, TypeError,
        subprocess.SubprocessError,
    ):
        same_session = False
    final = verify_replacement_tab(app, home, new, old_id, before_close)
    final_old = next((tab for tab in final["tabs"] if tab["id"] == old_id), None)
    if final_old is None:
        return True
    if not same_session or final_old != fresh_old:
        return False
    try:
        herdr(
            app, "Herdr old tab close", "do", "tab.close",
            json.dumps({"id": old_id}),
        )
    except DispatchError:
        # Resolve the actual outcome before reporting an active replacement.
        pass
    current = verify_replacement_tab(
        app, home, new, old_id,
        "replacement tab could not be verified after closing original",
    )
    return not any(tab["id"] == old_id for tab in current["tabs"])


def replacement_history(home, state, day, *launches):
    from daily_sync import delivery_history

    from trend_v3.paper_authority import read_json

    try:
        ledger = read_json(state / f"{day}.deliveries.json")
    except FileNotFoundError:
        return None
    if ledger.get("launch") not in launches:
        raise DispatchError("host delivery history scope changed")
    return delivery_history(home, day, ledger["launch"], ledger["identity"])


def outgoing_has_day_owner_lock(old):
    shas = re.findall(
        r"skill-releases/([0-9a-f]{40})/", " ".join(old.get("argv") or ()),
    )
    return bool(shas) and set(shas) == {PIN}


def is_paper_cli_command(command):
    try:
        argv = shlex.split(command)
    except ValueError:
        argv = command.split()
    args = iter(argv)
    executable = next(args, "")
    if Path(executable).name == "env":
        executable = next(args, "")
        while executable in ("-", "-i", "-u", "--ignore-environment", "--unset"):
            if executable in ("-u", "--unset"):
                next(args, None)
            executable = next(args, "")
        if executable == "--":
            executable = next(args, "")
    while re.match(r"[A-Za-z_][A-Za-z0-9_]*=", executable):
        executable = next(args, "")
    if not re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", Path(executable).name, re.I):
        return False
    cli_hint = "trend_v3.paper_cli" in command or "paper_cli.py" in command
    for arg in args:
        if arg == "--":
            return Path(next(args, "")).name == "paper_cli.py"
        if arg == "--check-hash-based-pycs":
            next(args, None)
            continue
        if not arg.startswith("-") or arg == "-":
            return Path(arg).name == "paper_cli.py"
        if arg.startswith("--"):
            return cli_hint
        for offset, flag in enumerate(arg[1:], start=2):
            if flag in "bBdEiIOPqRsSuvx":
                continue
            if flag == "m":
                return (arg[offset:] or next(args, None)) == "trend_v3.paper_cli"
            if flag == "c":
                return False
            if flag in "WX":
                if offset == len(arg):
                    next(args, None)
                break
            return cli_hint
    return False


def no_running_paper_cli(dead_pids=()):
    return not any(
        pid in dead_pids or parent in dead_pids or is_paper_cli_command(command)
        for pid, parent, command in process_table()
    )


def outgoing_finished(home, terminal):
    from trend_v3.paper_authority import native_terminal

    try:
        info = native_terminal(home, terminal)
    except subprocess.CalledProcessError as error:
        if is_terminal_not_found(error, terminal):
            return True
        raise
    return info.get("address") == terminal and info.get("state") == "finished"


def outgoing_pids(info):
    if info is None:
        return set()
    return {
        pid for pid in (info.get("pid"), (info.get("foreground") or {}).get("pid"))
        if type(pid) is int and pid > 0
    }


def restore_outgoing_keep(home, old):
    from trend_v3.paper_authority import native_terminal

    terminal = old["terminal"]
    try:
        info = native_terminal(home, terminal)
    except subprocess.CalledProcessError as error:
        if is_terminal_not_found(error, terminal):
            return
        raise
    if isinstance(info, dict) and info.get("address") == terminal:
        if info.get("state") == "finished":
            return
        if info.get("state") == "live" and terminal_matches_launch(info, old):
            try:
                subprocess.run(
                    [home / ".local/bin/hc", "keep", terminal, "--json"], check=True,
                    capture_output=True, stdin=subprocess.DEVNULL, timeout=5,
                )
            except (OSError, subprocess.SubprocessError):
                if not outgoing_finished(home, terminal):
                    raise
            return
    raise DispatchError("original terminal identity is unverified")


def quiesce_outgoing_terminal(home, old, info, dead_pids, *, before_kill=None):
    hc = home / ".local/bin/hc"
    terminal = old["terminal"]
    keep_disabled = False
    if info.get("keep") is True:
        try:
            subprocess.run(
                [hc, "keep", terminal, "--off", "--json"], check=True,
                capture_output=True, stdin=subprocess.DEVNULL, timeout=5,
            )
            keep_disabled = True
        except (OSError, subprocess.SubprocessError):
            raise DispatchError(
                "outgoing terminal keep could not be disabled",
            ) from None
    try:
        if before_kill is not None:
            fresh_info = before_kill()
            if fresh_info is None or fresh_info.get("state") != "live":
                return
        try:
            subprocess.run(
                [hc, "kill", terminal, "--json"], check=True,
                capture_output=True, stdin=subprocess.DEVNULL, timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            if not outgoing_finished(home, terminal):
                raise DispatchError(
                    "outgoing terminal did not reach verified quiescence",
                ) from None

        deadline = time.monotonic() + 5
        while not outgoing_finished(home, terminal):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DispatchError(
                    "outgoing terminal did not reach verified quiescence",
                )
            time.sleep(min(0.2, remaining))
        if not no_running_paper_cli(dead_pids):
            raise DispatchError("outgoing terminal or paper_cli is still running")
    except BaseException as error:
        if keep_disabled:
            try:
                restore_outgoing_keep(home, old)
            except BaseException:
                if isinstance(error, Exception):
                    raise DispatchError(
                        f"{error}; original terminal keep setting "
                        "could not be restored",
                    ) from None
        raise


def verify_replacement_paper_state(home, root, old):
    from trend_v3.paper_store import day_replacement_blocker

    state = home / ".config/trend-animals/daily-state"
    require_known_handoff(state, old["day"], old["launch"])
    if blocker := day_replacement_blocker(
        root / "reports/_evidence/.paper-entry/state.sqlite3", old["day"],
    ):
        raise DispatchError(f"paper state blocks tab replacement: {blocker}")


def verify_original_before_commit(app, home, root, old, new, old_id, session):
    from daily_handoff import original_owner

    error = "replacement Codex session is unverified"
    verify_replacement_tab(app, home, new, old_id, error)
    verify_replacement_paper_state(home, root, old)
    space = verify_replacement_tab(app, home, new, old_id, error)
    original_owner(home, root, new)
    tab = next((item for item in space["tabs"] if item["id"] == old_id), None)
    original = old | {
        "name": f"{old['name']}-replacing-{old['launch'][:8]}", "session": session,
    }
    checked_session, info = replacement_owner(home, root, original, tab)
    if checked_session != session:
        raise DispatchError("original session changed before ownership transfer")
    return info if tab is not None else None


def force_hourly_slot(intent_path, intent):
    new = intent["new"]
    marker = intent_path.parent / f"{new['day']}.scheduled-slot.json"
    reservation = {"day": new["day"], "launch": new["launch"], "slot": intent["slot"]}
    return marker, reservation


def force_hourly_outcome(marker, intent):
    outcome = marker.get("outcome")
    if outcome == "not_sent":
        token = marker.get("correction_token")
        if (
            not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{32}", token)
            or intent.get("confirmed_not_sent") != token
            or intent["hourly_sent"] is not False
        ):
            return "unknown"
    return outcome


def reconcile_force_hourly(intent_path, intent):
    from trend_v3.paper_authority import read_json

    if intent["hourly_sent"] not in (False, "unknown"):
        return
    marker, reservation = force_hourly_slot(intent_path, intent)
    try:
        saved = read_json(marker)
    except FileNotFoundError:
        return
    if any(saved.get(key) != value for key, value in reservation.items()):
        return
    outcome = force_hourly_outcome(saved, intent)
    outcomes = {
        "sent": True, "not_sent": False, "unknown": "unknown",
        "skipped_paused": "skipped_paused", DEFERRED_INCIDENT: DEFERRED_INCIDENT,
        INCIDENT_CLAIMED: DEFERRED_INCIDENT, "skipped_expired": "skipped_expired",
    }
    if not isinstance(outcome, str) or outcome not in outcomes:
        return
    disposition = outcomes[outcome]
    if outcome != saved["outcome"]:
        reserve_slot(marker, reservation | {"outcome": "unknown"})
    if intent["hourly_sent"] != disposition:
        intent["hourly_sent"] = disposition
        intent.pop("confirmed_not_sent", None)
        reserve_slot(intent_path, intent)


def deliver_replacement_hourly(home, intent_path, intent, at, *, clock=None):
    from trend_v3.paper_authority import native_tab_matches, native_terminal, read_json
    from trend_v3.paper_evidence import instant

    slot = instant(intent["slot"])
    new = intent["new"]
    root = home / ".local/share/trend-animals"
    force = intent.get("mode") == "force"
    marked_for_submission = False
    if force:
        marker, reservation = force_hourly_slot(intent_path, intent)
    wait_started = time.monotonic()
    read_at = clock
    if read_at is None and callable(at):
        read_at = at

    def restore_unknown_slot():
        try:
            reserve_slot(marker, reservation | {"outcome": "unknown"})
        except OSError:
            return False
        return True

    def record_hourly(disposition):
        nonlocal marked_for_submission
        if force:
            if disposition is False:
                return record_force_not_sent()
            outcome = "sent" if disposition is True else disposition
            if outcome == "unknown":
                marked_for_submission = True
            reserve_slot(marker, reservation | {"outcome": outcome})
            marked_for_submission = outcome == "unknown"
        intent["hourly_sent"] = disposition
        intent.pop("confirmed_not_sent", None)
        reserve_slot(intent_path, intent)
        return disposition

    def record_force_not_sent():
        nonlocal marked_for_submission
        token = uuid.uuid4().hex
        confirmed = {"hourly_sent": False, "confirmed_not_sent": token}
        try:
            reserve_slot(marker, reservation | {
                "outcome": "not_sent", "correction_token": token,
            })
        except OSError:
            if marked_for_submission:
                restore_unknown_slot()
            raise
        try:
            reserve_slot(intent_path, intent | confirmed)
        except OSError:
            if marked_for_submission and not restore_unknown_slot():
                # The failed acknowledgment may already be visible after rename.
                clean_intent = intent | {"hourly_sent": "unknown"}
                clean_intent.pop("confirmed_not_sent", None)
                try:
                    reserve_slot(intent_path, clean_intent)
                except OSError:
                    pass
            raise
        intent.update(confirmed)
        marked_for_submission = False
        return False

    @contextmanager
    def recover_pre_send_write():
        try:
            yield
        except OSError:
            if marked_for_submission:
                try:
                    record_force_not_sent()
                except OSError:
                    pass
            raise

    def skip_if_expired():
        current = (
            read_at().astimezone(TAIPEI) if read_at is not None else
            at + timedelta(seconds=max(0.0, time.monotonic() - wait_started))
        )
        if slot <= current < slot + timedelta(hours=1):
            return False
        record_hourly("skipped_expired")
        return True

    def reserve_delivery():
        if skip_if_expired():
            return False
        if force:
            global_marker = intent_path.parent / "scheduled-slot.json"
            slot_key = slot.astimezone(TAIPEI).isoformat(timespec="minutes")
            try:
                saved = read_json(global_marker)["slot"]
            except FileNotFoundError:
                saved = None
            else:
                previous = instant(saved)
                if previous is None:
                    raise ValueError("scheduled hourly slot is unverified")
                if previous > slot:
                    record_hourly("skipped_expired")
                    return False
            if saved != slot_key:
                reserve_slot(global_marker, {"slot": slot_key})
        record_hourly("unknown")
        return not skip_if_expired()

    if skip_if_expired():
        return "skipped_expired"
    prepare_collection_slot(home, new["day"], slot)

    terminal = new["terminal"]
    deadline = wait_started + 10
    while True:
        try:
            info = native_terminal(home, terminal)
            status = (info.get("status") or {}).get("state")
            ready = (
                info.get("address") == terminal and native_tab_matches(info, new)
                and status in ("idle", "done")
            )
        except (OSError, ValueError, TypeError, subprocess.SubprocessError):
            ready = False
        if ready:
            break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.2, remaining))

    builder, incident = (
        forced_observation_prompt(home, slot) if force else (
            ordinary_replacement_prompt(home, slot), None,
        )
    )
    if builder is None and incident is None:
        return record_hourly("skipped_paused")
    notice = builder(home, new["day"], new["launch"], slot) if builder else None
    guards = ("--if", "idle") if status == "idle" else ()
    if skip_if_expired():
        return "skipped_expired"
    if force:
        try:
            verified = verify_force_session(home, root, new)
            status = (verified.get("status") or {}).get("state")
            if status not in ("idle", "done"):
                raise DispatchError(
                    "replacement session is busy before hourly delivery",
                )
            guards = ("--if", "idle") if status == "idle" else ()
        except DispatchError:
            record_hourly(False)
            raise
        if skip_if_expired():
            return "skipped_expired"
    if incident is not None:
        notice = incident_prompt(incident)(home, new["day"], new["launch"], slot)

        def recovery_still_allowed():
            if slot.hour == 16 and not recovery_tab_available(
                home, root, slot.date().isoformat(),
            ):
                record_hourly("skipped_paused")
                return False
            return not skip_if_expired()

        # The incident dispatcher resolves submission uncertainty internally.
        with recover_pre_send_write():
            result = dispatch_incident_recovery(
                home, root, new["day"], at,
                intent_path.parent / daily_wechat_probe.PROBE_STATE, incident,
                replacement=new, before_send=recovery_still_allowed,
                reserve_send=reserve_delivery, slot_expired=skip_if_expired,
            )
        if intent["hourly_sent"] in ("skipped_paused", "skipped_expired"):
            return intent["hourly_sent"]
        if result == "scheduled notice submitted":
            sent = True
        elif result is None or result in CONFIRMED_NOT_SENT:
            sent = False
        else:
            return False
    else:
        with recover_pre_send_write():
            if not reserve_delivery():
                return intent["hourly_sent"]
            reserve_capture_wake(home, new["day"], new["launch"], slot, notice)
            if skip_if_expired():
                return "skipped_expired"
            if force:
                try:
                    confirmed = verify_force_session(home, root, new)
                    current = native_terminal(home, terminal)
                    still_ready = native_tab_matches(current, new) and not (
                        recipient_activity_changed(verified, confirmed, current)
                    )
                except (
                    DispatchError, OSError, KeyError, TypeError, ValueError,
                    subprocess.SubprocessError,
                ):
                    still_ready = False
                if still_ready and skip_if_expired():
                    return "skipped_expired"
        if force and not still_ready:
            return record_hourly(False)
        try:
            reply = herdr(
                home / ".local/bin/hc", "replacement hourly notice", "send", "--json",
                *guards, terminal, notice,
            )
        except HerdrNotExecuted:
            sent = False
        except DispatchError:
            return False
        else:
            if reply.get("started") is not True:
                return False
            sent = True
    disposition = record_hourly(sent)
    if sent and notice is not None:
        current = (
            read_at().astimezone(TAIPEI) if read_at is not None else
            at + timedelta(seconds=max(0.0, time.monotonic() - wait_started))
        )
        authorize_collection_notice(
            home, new["day"], new["launch"], slot, notice, current,
        )
    return disposition


def commit_replacement(home, root, day, app, intent_path, intent, at, *, clock=None):
    from trend_v3.paper_authority import read_json, scheduled_launch

    state = intent_path.parent
    old, new = intent["old"], intent["new"]
    old_id = intent["old_tab_id"]
    archive = state / f"{day}.launch.replaced-{intent['old_prefix']}.json"
    receipt = state / f"{day}.launch.json"
    current = scheduled_launch(home, root, day)
    if current not in (old, new):
        raise DispatchError("replacement launch receipt changed")
    history = replacement_history(home, state, day, old["launch"], new["launch"])
    if intent["had_history"] and history is None:
        raise DispatchError("replacement delivery history chain is unverified")
    if history is not None and history["launch"] == new["launch"]:
        if current == old or (
            intent["had_history"]
            and old["launch"] not in history.get("prior_launches", ())
        ) or (
            not intent["had_history"] and any(
                entry.get("launch") != new["launch"] for entry in history["entries"]
            )
        ):
            raise DispatchError("replacement delivery history chain is unverified")
    if current == old and history is not None and not intent["had_history"]:
        intent["had_history"] = True
        reserve_slot(intent_path, intent)

    if current == old:
        old_info = verify_original_before_commit(
            app, home, root, old, new, old_id, intent["old_session"],
        )
        if not outgoing_has_day_owner_lock(old):
            dead_pids = set(intent["outgoing_pids"])
            if old_info is not None and old_info.get("state") == "live":
                if not no_running_paper_cli():
                    raise DispatchError("outgoing paper_cli is still running")
                dead_pids.update(outgoing_pids(old_info))
                intent["outgoing_pids"] = sorted(dead_pids)
                reserve_slot(intent_path, intent)

                def before_kill():
                    fresh_info = verify_original_before_commit(
                        app, home, root, old, new, old_id, intent["old_session"],
                    )
                    dead_pids.update(outgoing_pids(fresh_info))
                    intent["outgoing_pids"] = sorted(dead_pids)
                    reserve_slot(intent_path, intent)
                    if not no_running_paper_cli():
                        raise DispatchError("outgoing paper_cli is still running")
                    return fresh_info

                quiesce_outgoing_terminal(
                    home, old, old_info, dead_pids, before_kill=before_kill,
                )
            if not no_running_paper_cli(dead_pids):
                raise DispatchError("outgoing terminal or paper_cli is still running")
            verify_replacement_paper_state(home, root, old)
            verify_replacement_tab(
                app, home, new, old_id, "replacement Codex session is unverified",
            )
    try:
        try:
            saved = read_json(archive)
        except FileNotFoundError:
            data = (
                receipt.read_bytes() if current == old
                else json.dumps(old, sort_keys=True).encode()
            )
            try:
                write_exclusive(archive, data)
            except FileExistsError:
                saved = read_json(archive)
            else:
                saved = old
    except ValueError:
        raise DispatchError("replacement launch archive changed") from None
    if saved != old:
        raise DispatchError("replacement launch archive changed")
    if current == old:
        reserve_slot(receipt, new)
    if history is not None and history["launch"] == old["launch"]:
        for entry in history["entries"]:
            entry.setdefault("launch", old["launch"])
        history.setdefault("prior_launches", []).append(old["launch"])
        history["launch"] = new["launch"]
        reserve_slot(state / f"{day}.deliveries.json", history)

    result = f"replacement active; terminal={new['terminal']}"
    if intent["hourly_sent"] is False:
        deliver_replacement_hourly(home, intent_path, intent, at, clock=clock)
    if intent["hourly_sent"] == "skipped_expired":
        result += "; opening hour elapsed; waiting for next hourly slot"
    elif intent["hourly_sent"] is not True:
        result += "; hourly observation delivery unverified"
    closed = close_replaced_tab(
        app, home, root, old, new, old_id, intent["old_session"],
    )
    if not closed:
        result += "; inspect and close the old tab manually"
    elif intent["hourly_sent"] in (True, "skipped_expired"):
        intent_path.unlink()
        sync_directory(state)
    return replacement_result(result, intent["hourly_sent"], closed)


def replacement_result(message, hourly_sent, old_tab_closed):
    if hourly_sent is True:
        delivery = "sent"
    elif hourly_sent is False:
        delivery = "not_sent"
    else:
        delivery = hourly_sent
    return {
        "complete": old_tab_closed and hourly_sent in COMPLETED_HOURLY,
        "hourly_delivery": delivery, "old_tab_closed": old_tab_closed,
        "message": message,
    }


def replacement_opening_prompt(day, launch, *, release=None):
    return (
        f"Initialize the scheduled daily session for {day} (Asia/Taipei). "
        f"Original immutable host launch ID: {launch}. "
        f"Scheduled release: skill-releases/{release or PIN}/. "
        "Acknowledge initialization and wait for the host's post-commit hourly "
        "observation command before starting visual observation, publishing a "
        "report, or running paper commands."
    )


def replacement_command(home, root, day, launch, *, release=None):
    return [
        str(home / ".local/bin/codex"), "--no-daemon", "--model", "gpt-6.2-sol",
        "-c", 'model_reasoning_effort="high"', "-c", 'service_tier="default"',
        "--yolo", "--cd", str(root),
        replacement_opening_prompt(day, launch, release=release),
    ]


def read_replacement_intent(home, root, day, path, *, release=None):
    from trend_v3.paper_authority import read_json

    try:
        intent = read_json(path)
        if (
            intent.get("mode") == "force"
            or str(intent.get("phase")).startswith("force-")
        ):
            raise DispatchError("force replacement is pending; resume with --force")
        if intent["argv"] != replacement_command(
            home, root, day, intent["new_launch"], release=release,
        ):
            raise ValueError
    except (OSError, KeyError, ValueError):
        raise DispatchError(RESUME_ERROR) from None
    return intent


def replacement_prior_launch(intent):
    old = intent["old"]
    return {
        "launch": old["launch"], "tab": old["tab"], "terminal": old["terminal"],
        "session": intent["old_session"], "replaced_at": intent["replaced_at"],
    }


def adopt_replacement_tab(home, root, app, intent_path, intent):
    old = intent["old"]
    owner = new_tab_owner(
        home, root, app, old["name"], intent["argv"],
        old_id=intent["old_tab_id"], old_terminal=old["terminal"],
    )
    new = old | owner | {
        "launch": intent["new_launch"], "session": None,
        "prior_launches": [
            *old.get("prior_launches", ()), replacement_prior_launch(intent),
        ],
    }
    new["session"] = wait_for_replacement_owner(home, root, new)
    intent.update(phase="verified", new=new, new_tab_id=new["tab"])
    reserve_slot(intent_path, intent)


def new_tab_owner(home, root, app, name, argv, *, old_id=None, old_terminal=None):
    from trend_v3.paper_authority import native_terminal

    space, tab = replacement_tab(app, home, name, old_id=old_id)
    if len(tab["terminals"]) != 1 or not tab["terminals"][0].get("pane"):
        raise DispatchError("replacement pane readback is unverified")
    terminal = tab["terminals"][0]["terminal"]
    info = native_terminal(home, terminal)
    labels = info.get("labels") or {}
    if (
        terminal == old_terminal or info.get("address") != terminal
        or type(info.get("created_ms")) is not int
        or not isinstance(info.get("argv"), list) or info["argv"][-len(argv):] != argv
        or info.get("state") != "live" or info.get("cwd") != str(root)
        or labels.get("herdr.tab") != tab["id"]
        or labels.get("herdr.space") != space["id"]
    ):
        raise DispatchError("replacement terminal identity is unverified")
    return {
        "tab": tab["id"], "terminal": terminal,
        "created_ms": info["created_ms"], "argv": info["argv"],
    }


def resume_replacement(home, root, day, app, intent_path, at, *, clock=None):
    from daily_handoff import original_owner
    from daily_sync import native_launch_id

    from trend_v3.paper_authority import SESSION_ID, scheduled_launch
    from trend_v3.paper_evidence import instant

    intent = read_replacement_intent(home, root, day, intent_path)
    try:
        old, new = intent["old"], intent["new"]
        old_id = intent["old_tab_id"]
        old_session = intent["old_session"]
        slot = instant(intent["slot"])
        replaced = instant(intent["replaced_at"])
        argv = intent["argv"]
        hourly_sent = intent["hourly_sent"]
        pids = intent["outgoing_pids"]
        if (
            intent["phase"] not in ("opening", "verified")
            or type(intent["had_history"]) is not bool
            or not native_launch_id(old["launch"])
            or not native_launch_id(intent["new_launch"])
            or old["launch"] == intent["new_launch"]
            or intent["old_prefix"] != old["launch"][:8]
            or old_id not in (None, old["tab"])
            or old_session is not None and not SESSION_ID.fullmatch(old_session)
            or (old["day"], old["name"], old["root"], old["home"])
            != (day, f"trend507-{day}", str(root), str(home))
            or slot is None or replaced is None or active_report_day(slot) != day
            or slot.minute or slot.second or slot.microsecond
            or not slot <= replaced < slot + timedelta(hours=1)
            or not (
                type(hourly_sent) is bool
                or hourly_sent in ("unknown", "skipped_expired")
            )
            or not isinstance(pids, list)
            or not all(type(pid) is int and pid > 0 for pid in pids)
            or type(intent["had_marker"]) is not bool
        ):
            raise ValueError
        if intent["phase"] == "opening":
            if (
                new is not None or intent["new_tab_id"] is not None
                or hourly_sent is not False or scheduled_launch(home, root, day) != old
                or intent["opening_stage"] not in (
                    "prepared", "renaming", "renamed", "creating", "created",
                    "rolling_back",
                )
            ):
                raise ValueError
        else:
            if (
                new["launch"] != intent["new_launch"] or new["tab"] == old["tab"]
                or intent["new_tab_id"] != new["tab"]
                or new["terminal"] == old["terminal"]
                or not SESSION_ID.fullmatch(new["session"])
                or new["argv"][-len(argv):] != argv
                or any(
                    new[key] != old[key]
                    for key in ("day", "name", "root", "home", "space")
                )
                or new["prior_launches"] != [
                    *old.get("prior_launches", ()), replacement_prior_launch(intent),
                ]
            ):
                raise ValueError
            verify_replacement_tab(app, home, new, old_id, RESUME_ERROR)
            original_owner(home, root, new)
    except (
        DispatchError, OSError, ValueError, KeyError, TypeError, IndexError,
        subprocess.SubprocessError,
    ):
        raise DispatchError(RESUME_ERROR) from None
    if intent["phase"] == "opening":
        if intent["opening_stage"] == "rolling_back":
            return rollback_opening(home, root, app, intent_path, intent)
        open_replacement_tab(home, root, app, intent_path, intent)
    return commit_replacement(
        home, root, day, app, intent_path, intent, at, clock=clock,
    )


def rename_old_tab(app, old_id, name):
    herdr(
        app, "Herdr old tab rename", "do", "tab.rename",
        json.dumps({"id": old_id, "name": name}),
    )


def verify_original_tab_identity(home, root, old, tab):
    from daily_handoff import original_owner

    from trend_v3.paper_authority import native_tab_matches, native_terminal

    panes = tab.get("terminals") or ()
    try:
        if (
            len(panes) != 1 or panes[0].get("terminal") != old["terminal"]
            or not panes[0].get("pane")
        ):
            raise ValueError
        info = native_terminal(home, old["terminal"])
        if info.get("state") == "finished":
            verified = terminal_matches_launch(info, old)
        else:
            verified = (
                native_tab_matches(info, old)
                and original_owner(home, root, old)[0] == old["session"]
            )
        if not verified:
            raise ValueError
    except (
        OSError, ValueError, KeyError, TypeError, AttributeError,
        subprocess.SubprocessError,
    ):
        raise DispatchError(ROLLBACK_IDENTITY_ERROR) from None


def verify_restored_original(app, home, root, old):
    inventory = read_inventory(app)
    space = verified_space(inventory, home)
    old_id = old["tab"]
    verify_unique_day_tabs(inventory, space["id"], old["name"], allowed_ids={old_id})
    restored = next((tab for tab in space["tabs"] if tab["id"] == old_id), None)
    if restored is None or restored["name"] != old["name"]:
        raise ValueError
    verify_original_tab_identity(home, root, old, restored)


def rollback_opening(home, root, app, intent_path, intent):
    old = intent["old"] | {"session": intent["old_session"]}
    name, old_id = old["name"], intent["old_tab_id"]
    prefix = intent["old_prefix"]
    inventory = read_inventory(app)
    space = verified_space(inventory, home)
    allowed = {old_id} if old_id is not None else set()
    verify_unique_day_tabs(inventory, space["id"], name, allowed_ids=allowed)
    old_tab = next((tab for tab in space["tabs"] if tab["id"] == old_id), None)
    renamed = f"{name}-replacing-{prefix}"
    marker = root / ".dispatch" / f"{name}.attempted"
    archived_marker = marker.with_suffix(f".attempted.replaced-{prefix}")
    if intent["had_marker"]:
        if archived_marker.exists():
            marker.unlink(missing_ok=True)
            archived_marker.rename(marker)
    else:
        marker.unlink(missing_ok=True)
    sync_directory(marker.parent)
    if old_id is not None:
        if old_tab is None:
            raise DispatchError(
                "aborted replacement rollback incomplete; original tab disappeared — "
                "no active daily tab; inspect launch and attempted state",
            )
        if old_tab["name"] not in (name, renamed):
            raise DispatchError("original tab rename is unverified")
        if old_tab["name"] == renamed:
            verify_original_tab_identity(home, root, old | {"name": renamed}, old_tab)
            rename_old_tab(app, old_id, name)

    try:
        if old_id is None:
            if replacement_owner(home, root, old, None)[0] != old["session"]:
                raise ValueError
            status = "original tab was already absent"
        else:
            verify_restored_original(app, home, root, old)
            status = "old tab retained"
    except (
        DispatchError, OSError, ValueError, KeyError, TypeError, AttributeError,
        subprocess.SubprocessError,
    ):
        raise DispatchError(ROLLBACK_IDENTITY_ERROR) from None
    intent_path.unlink()
    sync_directory(intent_path.parent)
    return replacement_result(
        f"aborted replacement rolled back; {status}", False, False,
    )


def open_replacement_tab(home, root, app, intent_path, intent):
    old, old_id = intent["old"], intent["old_tab_id"]
    name, prefix = old["name"], intent["old_prefix"]
    stage = intent["opening_stage"]
    inventory = read_inventory(app)
    space = verified_space(inventory, home)
    tabs = space["tabs"]
    old_tab = next((tab for tab in tabs if tab["id"] == old_id), None)
    renamed = f"{name}-replacing-{prefix}"
    if stage in ("creating", "created"):
        if old_tab is not None and old_tab["name"] != renamed:
            raise DispatchError("original tab rename is unverified")
        owner = old | {"name": renamed, "session": intent["old_session"]}
        if replacement_owner(home, root, owner, old_tab)[0] != intent["old_session"]:
            raise DispatchError("original session changed before ownership transfer")
        verify_replacement_paper_state(home, root, old)
        adopt_replacement_tab(home, root, app, intent_path, intent)
        return

    allowed = {old_id} if stage != "renamed" else set()
    verify_unique_day_tabs(inventory, space["id"], name, allowed_ids=allowed)
    names = {
        "prepared": {name}, "renaming": {name, renamed}, "renamed": {renamed},
    }
    if old_id is not None and (old_tab is None or old_tab["name"] not in names[stage]):
        raise DispatchError("original tab rename is unverified")
    owner = old | {
        "name": old_tab["name"] if old_tab else name, "session": intent["old_session"],
    }
    if replacement_owner(home, root, owner, old_tab)[0] != intent["old_session"]:
        raise DispatchError("original session changed before ownership transfer")
    verify_replacement_paper_state(home, root, old)

    marker = root / ".dispatch" / f"{name}.attempted"
    archived_marker = marker.with_suffix(f".attempted.replaced-{prefix}")
    if stage != "renamed" and os.path.lexists(archived_marker):
        raise DispatchError("earlier replacement outcome is unresolved")

    def advance(value):
        intent["opening_stage"] = value
        reserve_slot(intent_path, intent)

    if old_tab is not None and old_tab["name"] == name:
        advance("renaming")
        try:
            rename_old_tab(app, old_id, renamed)
        except HerdrNotExecuted:
            intent_path.unlink()
            sync_directory(intent_path.parent)
            raise
    if stage != "renamed":
        advance("renamed")
    if intent["had_marker"] and not archived_marker.exists():
        marker.rename(archived_marker)
    if not marker.exists():
        write_exclusive(marker, (intent["replaced_at"] + "\n").encode())
    sync_directory(marker.parent)
    advance("creating")
    payload = {
        "name": name, "space": space["id"], "focus": False, "folder": str(root),
        "argv": intent["argv"],
    }
    try:
        herdr(
            app, "Herdr replacement tab creation", "do", "tab.new", json.dumps(payload),
        )
    except HerdrNotExecuted:
        advance("rolling_back")
        rollback_opening(home, root, app, intent_path, intent)
        raise
    except DispatchError as error:
        raise DispatchError(f"{error}; replacement outcome unknown") from None

    advance("created")
    adopt_replacement_tab(home, root, app, intent_path, intent)


def replacement_launch(
    home, root, day, at, app, old, tab, session, info, had_history, *, clock=None,
):
    state = home / ".config/trend-animals/daily-state"
    name = old["name"]
    prefix = old["launch"][:8]
    marker = root / ".dispatch" / f"{name}.attempted"
    launch = uuid.uuid4().hex
    slot = at.replace(minute=0, second=0, microsecond=0)
    intent_path = state / f"{day}.replace-intent.json"
    intent = {
        "phase": "opening", "opening_stage": "prepared",
        "old": old, "new_launch": launch, "new": None,
        "old_tab_id": tab["id"] if tab else None, "new_tab_id": None,
        "old_session": session, "outgoing_pids": sorted(outgoing_pids(info)),
        "old_prefix": prefix, "had_history": had_history, "had_marker": marker.exists(),
        "slot": slot.isoformat(timespec="minutes"), "replaced_at": at.isoformat(),
        "argv": replacement_command(home, root, day, launch),
        "hourly_sent": False,
    }
    reserve_slot(intent_path, intent)
    open_replacement_tab(home, root, app, intent_path, intent)
    return commit_replacement(
        home, root, day, app, intent_path, intent, at, clock=clock,
    )


def require_known_handoff(state, day, old_launch):
    from daily_sync import native_launch_id

    from trend_v3.paper_authority import read_json

    for suffix in ("paper-handoff", "paper-handoff-sends"):
        try:
            stored = read_json(state / f"{day}.{suffix}.json")
        except FileNotFoundError:
            continue
        records = stored.values() if suffix.endswith("-sends") else (stored,)
        for record in records:
            if not isinstance(record, dict):
                raise DispatchError("handoff send journal is corrupt")
            launch = record.get("launch")
            if (launch == old_launch or not native_launch_id(launch)) and (
                record.get("request_outcome") == "unknown"
                or record.get("alert_outcome") == "unknown"
            ):
                raise DispatchError("original handoff outcome is unknown")


def replacement_preflight(home, root, state, day):
    from trend_v3.paper_authority import scheduled_launch

    if not os.access(home / ".local/bin/codex", os.X_OK):
        raise DispatchError("Codex executable is missing or cannot be executed")
    if not pinned_daily_sop(state.parent / "daily-report-sop.md"):
        raise DispatchError("daily report SOP release does not match the host")
    if os.path.lexists(state / f"{day}.protect"):
        raise DispatchError("report day is protected")
    return scheduled_launch(home, root, day)


def replacement_locks(root, state, day):
    return (
        root / ".dispatch" / f"trend507-{day}.lock",
        state / "hourly.lock",
        state / f"{day}.sync.lock",
    )


def require_private_lock_directory(path):
    from trend_v3.paper_authority import require_private_dir

    require_private_dir(path)
    if path.resolve(strict=True) != path:
        raise DispatchError("replacement lock directory is unverified")


def lock_replacement_file(
    stack, path, *, create=False, busy=None, private=False, access=os.O_RDWR,
    wait_until=None,
):
    if private and os.path.lexists(path.parent):
        require_private_lock_directory(path.parent)
    flags = os.O_RDWR | os.O_CREAT if create else access
    try:
        fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except FileNotFoundError:
        if create:
            raise
        return
    stack.callback(os.close, fd)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or private and (
        info.st_uid != os.geteuid() or info.st_nlink != 1 or info.st_mode & 0o077
    ):
        raise DispatchError(f"replacement lock is unverified: {path.name}")
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            remaining = wait_until - time.monotonic() if wait_until is not None else 0
            if remaining <= 0:
                raise DispatchError(
                    busy or f"replacement lock is busy: {path.name}"
                ) from None
            time.sleep(min(0.2, remaining))


def take_replacement_paper_locks(stack, root, day):
    from trend_v3.paper_store import day_owner_lock

    try:
        stack.enter_context(day_owner_lock(root, day, exclusive=True))
    except BlockingIOError:
        raise DispatchError(f"replacement lock is busy: day-owner-{day}.lock") from None
    paper = root / "reports/_evidence/.paper-entry"
    for lock in sorted(paper.glob("scheduled-danger-*.lock")):
        lock_replacement_file(
            stack, lock, private=True, access=os.O_RDONLY,
            busy="scheduled danger exit is currently running",
        )


def verify_replacement_candidate(
    home, root, state, day, app, *, check_existing_locks=False,
):
    old = replacement_preflight(home, root, state, day)
    # Starting Herdr here could mutate state before the safety checks.
    inventory = read_inventory(app)
    space = verified_space(inventory, home)
    candidate = None
    if old["space"] != space["id"]:
        raise DispatchError("original launch space is unverified")
    intent_path = state / f"{day}.replace-intent.json"
    resuming = os.path.lexists(intent_path)
    if resuming and check_existing_locks:
        read_replacement_intent(home, root, day, intent_path)
    allowed = {tab["id"] for tab in space["tabs"]} if resuming else {old["tab"]}
    verify_unique_day_tabs(inventory, space["id"], old["name"], allowed_ids=allowed)
    if not resuming:
        matches = [tab for tab in space["tabs"] if tab["id"] == old["tab"]]
        if len(matches) > 1:
            raise DispatchError("another same-day tab already exists")
        marker = root / ".dispatch" / f"trend507-{day}.attempted"
        prefix = old["launch"][:8]
        archive = state / f"{day}.launch.replaced-{prefix}.json"
        if os.path.lexists(archive) or os.path.lexists(
            marker.with_suffix(f".attempted.replaced-{prefix}"),
        ):
            raise DispatchError("earlier replacement outcome is unresolved")
        tab = matches[0] if matches else None
        history = replacement_history(home, state, day, old["launch"])
        session, info = replacement_owner(home, root, old, tab)
        verify_replacement_paper_state(home, root, old)
        candidate = old, tab, session, info, history is not None

    if check_existing_locks:
        paper = root / "reports/_evidence/.paper-entry"
        if os.path.lexists(paper):
            require_private_lock_directory(paper)
        with ExitStack() as probe:
            for lock in replacement_locks(root, state, day):
                lock_replacement_file(probe, lock)
            lock_replacement_file(probe, paper / f"day-owner-{day}.lock", private=True)
            for lock in sorted(paper.glob("scheduled-danger-*.lock")):
                lock_replacement_file(
                    probe, lock, private=True, access=os.O_RDONLY,
                    busy="scheduled danger exit is currently running",
                )
    return candidate


def force_day_tabs(app, home, name):
    inventory = read_inventory(app)
    space = verified_space(inventory, home)
    pattern = re.compile(rf"{re.escape(name)}(?:-replacing-[0-9a-f]{{8}})?")
    tabs = [
        (item["id"], tab) for item in inventory["spaces"] for tab in item["tabs"]
        if pattern.fullmatch(tab["name"])
    ]
    if any(space_id != space["id"] for space_id, _ in tabs):
        raise DispatchError("same-day tab is outside the verified local space")
    by_id = {tab["id"]: tab for _, tab in tabs}
    if len(by_id) != len(tabs):
        raise DispatchError("outgoing tab IDs are ambiguous")
    return space["id"], by_id


def force_tab_terminals(tab):
    panes = tab["terminals"]
    if any(not pane.get("terminal") or not pane.get("pane") for pane in panes):
        raise DispatchError("outgoing pane identity is unverified")
    identities = {(pane["terminal"], pane["pane"]) for pane in panes}
    if len(identities) != len(panes):
        raise DispatchError("outgoing terminal ownership is ambiguous")
    return identities


def force_terminal_info(home, root, terminal, tab_id, space):
    from trend_v3.paper_authority import native_terminal

    if not re.fullmatch(r"t[0-9a-z]+", terminal):
        raise DispatchError("outgoing terminal address is unverified")
    try:
        info = native_terminal(home, terminal)
    except subprocess.CalledProcessError as error:
        if is_terminal_not_found(error, terminal):
            return None
        raise
    labels = info.get("labels") or {}
    if (
        info.get("address") != terminal or info.get("cwd") != str(root)
        or labels.get("herdr.tab") != tab_id or labels.get("herdr.space") != space
        or info.get("state") not in ("live", "finished")
    ):
        raise DispatchError("outgoing terminal identity is unverified")
    return info


def stop_force_tabs(home, root, app, name, space, tabs, old, *, before_stop):
    targets = {}
    for tab_id, tab in tabs.items():
        for terminal, pane in sorted(force_tab_terminals(tab)):
            if not pane or terminal in targets:
                raise DispatchError("outgoing terminal ownership is ambiguous")
            targets[terminal] = (tab_id, pane)
    if old is not None:
        targets.setdefault(old["terminal"], (old["tab"], None))
    if not no_running_paper_cli():
        raise DispatchError("paper_cli is still running")
    verified = []
    for terminal, (tab_id, pane) in targets.items():
        info = force_terminal_info(home, root, terminal, tab_id, space)
        recorded = old is not None and (
            terminal == old["terminal"] or tab_id == old["tab"]
        )
        if info is None:
            if recorded:
                continue
            raise DispatchError("outgoing scheduled launch identity is unverified")
        if recorded:
            valid = terminal_matches_launch(info, old)
        else:
            day = name.removeprefix("trend507-")
            argv = info.get("argv") or []
            executable = str(home / ".local/bin/codex")
            valid = (
                (argv[:1] == [executable] or (
                    len(argv) >= 6
                    and argv[1:4] == ["-lic", '"$@"; exec "$0" -li', argv[0]]
                    and argv[4] == executable
                ))
                and re.match(
                    rf"Initialize the scheduled daily session for {day} "
                    r"\(Asia/Taipei\)\. Original immutable host launch ID: "
                    r"[0-9a-f]{32}\. ",
                    argv[-1],
                ) is not None
                and (info["state"] == "finished"
                     or (info.get("foreground") or {}).get("name") == "codex")
            )
        if not valid:
            raise DispatchError("outgoing scheduled launch identity is unverified")
        if info["state"] == "live":
            verified.append((terminal, tab_id, pane, info))

    before_stop()
    for terminal, tab_id, pane, info in verified:
        owner = {
            "terminal": terminal, "tab": tab_id, "space": space,
            "argv": info["argv"], "created_ms": info["created_ms"],
        }
        dead_pids = outgoing_pids(info)

        def before_kill():
            fresh_space, current = force_day_tabs(app, home, name)
            fresh_info = force_terminal_info(home, root, terminal, tab_id, fresh_space)
            if fresh_info is None or fresh_info["state"] == "finished":
                return fresh_info
            if (
                not terminal_matches_launch(fresh_info, owner)
                or pane is not None and (
                    tab_id not in current
                    or current[tab_id]["name"] != tabs[tab_id]["name"]
                    or (terminal, pane) not in force_tab_terminals(current[tab_id])
                )
            ):
                raise DispatchError("outgoing terminal changed before termination")
            if not no_running_paper_cli():
                raise DispatchError("paper_cli is still running")
            dead_pids.update(outgoing_pids(fresh_info))
            return fresh_info

        fresh = before_kill()
        if fresh is not None and fresh["state"] == "live":
            quiesce_outgoing_terminal(
                home, owner, fresh, dead_pids, before_kill=before_kill,
            )


def archive_force_file(path, prefix, *, keep=False):
    if not os.path.lexists(path):
        return
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        sequence = 0
        while True:
            tail = f"{prefix}-{sequence}" if sequence else prefix
            archived = path.with_name(f"{path.stem}.replaced-{tail}{path.suffix}")
            if path.suffix == ".attempted":
                archived = path.with_suffix(f".attempted.replaced-{tail}")
            try:
                if keep:
                    source_fd = os.open(
                        path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    )
                    with os.fdopen(source_fd, "rb") as source:
                        if not stat.S_ISREG(os.fstat(source_fd).st_mode):
                            raise DispatchError(
                                f"replacement file is unverified: {path.name}"
                            )
                        write_exclusive(archived, source.read())
                else:
                    rename_exclusive(fd, path.name, archived.name)
                    os.fsync(fd)
                return
            except FileExistsError:
                sequence += 1
    finally:
        os.close(fd)


def force_replacement_history(home, state, day, old):
    from daily_sync import LEGACY_RECOVERY_LAUNCH_ID

    launches = () if old is None else (
        old["launch"], *(item["launch"] for item in old.get("prior_launches", ())),
    )
    history = replacement_history(home, state, day, *launches)
    if history is None:
        return None
    prior = set(history.get("prior_launches", ()))
    trusted = set(launches)
    if history.get("legacy_recovery_launch") == f"host-recovery-{day}":
        trusted.add(LEGACY_RECOVERY_LAUNCH_ID)
    if not prior <= trusted or any(
        entry.get("launch", history["launch"]) not in trusted
        for entry in history["entries"]
    ):
        raise DispatchError("host delivery history contains a foreign launch")
    return history


def force_delivery_transfer(day, current, new_launch, history):
    from daily_sync import validate_delivery_history

    if history is None or history["launch"] == new_launch:
        return None
    prior = history["launch"]
    ancestors = [item["launch"] for item in current.get("prior_launches", ())]
    prior_launches = list(dict.fromkeys([
        *history.get("prior_launches", ()), *ancestors, prior,
    ]))
    proposed = history | {
        "launch": new_launch,
        "prior_launches": [launch for launch in prior_launches if launch != new_launch],
        "entries": [{"launch": prior} | entry for entry in history["entries"]],
    }
    validate_delivery_history(proposed, day, new_launch, history["identity"])
    return proposed


def replacement_receipt_release(owner):
    [release] = re.findall(
        r"Scheduled release: skill-releases/([0-9a-f]{40})/\.", owner["argv"][-1],
    )
    return release


def read_force_intent(home, root, day, path, current, space, *, receipt_bound=False):
    from daily_sync import native_launch_id

    from trend_v3.paper_authority import SESSION_ID, read_json
    from trend_v3.paper_evidence import instant

    try:
        intent = read_json(path)
    except FileNotFoundError:
        return None
    phase = intent.get("phase")
    if intent.get("mode") != "force" and not str(phase).startswith("force-"):
        return None
    try:
        launch, old, new = intent["new_launch"], intent["old"], intent["new"]
        slot, replaced = instant(intent["slot"]), instant(intent["replaced_at"])
        release = PIN
        if receipt_bound:
            if phase != "force-committed" or current != new:
                raise ValueError
            release = replacement_receipt_release(current)
        if (
            intent.get("mode") != "force"
            or phase not in (
                "force-prepared", "force-opening", "force-verified", "force-committed",
            )
            or intent["day"] != day or intent["space"] != space
            or not native_launch_id(launch)
            or intent["argv"] != replacement_command(
                home, root, day, launch, release=release,
            )
            or slot is None or replaced is None or active_report_day(slot) != day
            or slot.minute or slot.second or slot.microsecond
            or not slot <= replaced < slot + timedelta(hours=1)
            or intent["old_prefix"] != ((old or {}).get("launch") or launch)[:8]
            or re.fullmatch(r"[0-9a-f]{8}", intent["old_prefix"]) is None
            or current not in (old, new) or (current is None and old is not None)
            or type(intent["had_history"]) is not bool
            or type(intent["archived"]) is not bool
            or not isinstance(intent["tabs"], dict)
            or not (type(intent["hourly_sent"]) is bool
                    or intent["hourly_sent"] in (
                        "unknown", *COMPLETED_HOURLY[1:],
                    ))
            or ((phase in ("force-prepared", "force-opening")) != (new is None))
            or (phase != "force-committed" and intent["hourly_sent"] is not False)
            or (phase == "force-committed" and current != new)
            or (new is not None and (
                new["launch"] != launch or new["argv"][-len(intent["argv"]):]
                != intent["argv"] or new["day"] != day or new["space"] != space
                or not SESSION_ID.fullmatch(new["session"])
            ))
        ):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise DispatchError("force replacement intent is unverified") from None
    return intent


def prepare_force_intent(home, root, day, at, space, tabs, old, history):
    name = f"trend507-{day}"
    launch = uuid.uuid4().hex
    return {
        "mode": "force", "phase": "force-prepared", "day": day, "space": space,
        "old": old, "new": None, "new_launch": launch,
        "argv": replacement_command(home, root, day, launch),
        "slot": at.replace(minute=0, second=0, microsecond=0).isoformat(
            timespec="minutes",
        ),
        "replaced_at": at.isoformat(), "hourly_sent": False, "archived": False,
        "old_prefix": (old["launch"] if old else launch)[:8],
        "had_history": history is not None,
        "tabs": {
            tab_id: {
                "name": tab["name"],
                "renamed": (
                    f"{name}-replacing-{uuid.uuid4().hex[:8]}"
                    if tab["name"] == name else tab["name"]
                ),
                "terminals": sorted(force_tab_terminals(tab)),
            }
            for tab_id, tab in tabs.items()
        },
    }


def verify_force_outgoing(
    tabs, intent, *, renamed_only=False, before_verification=False,
):
    if before_verification and set(tabs) != set(intent["tabs"]):
        raise DispatchError("outgoing same-day tab changed during replacement")
    for tab_id, tab in tabs.items():
        saved = intent["tabs"].get(tab_id)
        if saved is None:
            raise DispatchError("an unverified same-day tab appeared")
        names = {saved["renamed"]}
        if not renamed_only:
            names.add(saved["name"])
        panes = {tuple(pane) for pane in saved["terminals"]}
        current_panes = force_tab_terminals(tab)
        if (
            tab["name"] not in names or not current_panes <= panes
            or (before_verification and current_panes != panes)
        ):
            raise DispatchError("outgoing same-day tab changed during replacement")


def require_no_boot_writer(home):
    if daily_wechat_probe.host_boot_running(home):
        raise DispatchError("active daily host boot writer prevents force replacement")


def force_replace_tab(home, root, day, at, app, state, *, clock=None):
    from trend_v3.paper_authority import scheduled_launch

    if not os.access(home / ".local/bin/codex", os.X_OK):
        raise DispatchError("Codex executable is missing or cannot be executed")
    if not pinned_daily_sop(state.parent / "daily-report-sop.md"):
        raise DispatchError("daily report SOP release does not match the host")
    name = f"trend507-{day}"
    space, _ = force_day_tabs(app, home, name)
    state.mkdir(mode=0o700, exist_ok=True)
    state_lock, *host_locks = replacement_locks(root, state, day)
    state_lock.parent.mkdir(mode=0o700, exist_ok=True)
    intent_path = state / f"{day}.replace-intent.json"

    def read_current():
        try:
            return scheduled_launch(home, root, day)
        except FileNotFoundError:
            return None

    with ExitStack() as stack:
        lock_replacement_file(stack, state_lock, create=True)
        lock_replacement_file(
            stack, state / f"{day}.host.lock", create=True,
            busy="active companion lock prevents force replacement",
        )
        require_no_boot_writer(home)
        take_replacement_paper_locks(stack, root, day)
        current = read_current()
        if current is not None and current["space"] != space:
            raise DispatchError("original launch space is unverified")
        intent = read_force_intent(home, root, day, intent_path, current, space)
        fresh = intent is None
        history = force_replacement_history(home, state, day, current)
        if fresh:
            _, tabs = force_day_tabs(app, home, name)
            old_tab_id = (current or {}).get("tab")
            if any(
                tab_id != old_tab_id and not tab["terminals"]
                for tab_id, tab in tabs.items()
            ):
                raise DispatchError("empty same-day tab ownership is unverified")
            intent = prepare_force_intent(
                home, root, day, at, space, tabs, current, history,
            )
        force_delivery_transfer(day, current, intent["new_launch"], history)
        if intent["phase"] == "force-prepared":
            _, tabs = force_day_tabs(app, home, name)
            verify_force_outgoing(tabs, intent, before_verification=fresh)

            def before_stop():
                if fresh:
                    archive_force_file(intent_path, intent["old_prefix"])
                    reserve_slot(intent_path, intent)

            stop_force_tabs(
                home, root, app, name, space, tabs, intent["old"],
                before_stop=before_stop,
            )
        deadline = time.monotonic() + 5
        for path in host_locks:
            lock_replacement_file(stack, path, create=True, wait_until=deadline)
        require_no_boot_writer(home)
        if read_current() != current:
            raise DispatchError("scheduled launch changed during force replacement")
        history = force_replacement_history(home, state, day, current)
        if intent["had_history"] and history is None:
            raise DispatchError("host delivery history disappeared during replacement")
        transferred = force_delivery_transfer(
            day, current, intent["new_launch"], history,
        )
        return run_force_intent(
            home, root, day, at, app, intent_path, intent, current, transferred,
            clock=clock,
        )


def open_forced_replacement(home, root, app, intent_path, intent):
    day, space = intent["day"], intent["space"]
    state = intent_path.parent
    name = f"trend507-{day}"
    marker = root / ".dispatch" / f"{name}.attempted"
    if not intent["archived"]:
        prefix = intent["old_prefix"]
        for suffix in ("paper-handoff", "paper-handoff-sends"):
            archive_force_file(state / f"{day}.{suffix}.json", prefix)
        for path in (state / f"{day}.launch.json", marker):
            archive_force_file(path, prefix, keep=True)
        if not marker.exists():
            write_exclusive(marker, (intent["replaced_at"] + "\n").encode())
        intent["archived"] = True
        reserve_slot(intent_path, intent)

    _, tabs = force_day_tabs(app, home, name)
    verify_force_outgoing(tabs, intent)
    for tab_id, tab in tabs.items():
        renamed = intent["tabs"][tab_id]["renamed"]
        if tab["name"] != renamed:
            rename_old_tab(app, tab_id, renamed)
    intent["phase"] = "force-opening"
    reserve_slot(intent_path, intent)
    try:
        herdr(
            app, "Herdr force replacement tab creation", "do", "tab.new", json.dumps({
                "name": name, "space": space, "focus": False, "folder": str(root),
                "argv": intent["argv"],
            }),
        )
    except HerdrNotExecuted:
        intent["phase"] = "force-prepared"
        reserve_slot(intent_path, intent)
        raise


def verify_force_new_tab(home, root, app, name, intent_path, intent):
    old = intent["old"] or {}
    owner = new_tab_owner(
        home, root, app, name, intent["argv"],
        old_id=old.get("tab"), old_terminal=old.get("terminal"),
    )
    if owner["tab"] in intent["tabs"]:
        raise DispatchError("force replacement tab reused an outgoing identity")
    new = {
        "home": str(home), "root": str(root), "day": intent["day"], "name": name,
        "space": intent["space"], "launch": intent["new_launch"],
        "cloud_identity": old.get("cloud_identity"),
        "prior_launches": list(old.get("prior_launches", ())),
    } | owner
    if old:
        new["prior_launches"].append({
            "launch": old["launch"], "tab": old["tab"], "terminal": old["terminal"],
            "session": old.get("session"), "replaced_at": intent["replaced_at"],
        })
    new["session"] = wait_for_replacement_owner(home, root, new)
    intent.update(phase="force-verified", new=new)
    reserve_slot(intent_path, intent)


def verify_force_session(home, root, launch):
    from daily_handoff import original_owner

    try:
        session, info = original_owner(home, root, launch)
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
        raise DispatchError("replacement Codex session is unverified") from None
    if session != launch["session"]:
        raise DispatchError("replacement Codex session is unverified")
    return info


def run_force_intent(
    home, root, day, at, app, intent_path, intent, current, transferred, *, clock=None,
):
    state = intent_path.parent
    name = f"trend507-{day}"
    if intent["phase"] == "force-prepared":
        open_forced_replacement(home, root, app, intent_path, intent)
    if intent["phase"] == "force-opening":
        verify_force_new_tab(home, root, app, name, intent_path, intent)
    new = intent["new"]
    for tab_id in intent["tabs"]:
        verify_replacement_tab(app, home, new, None, "new scheduled tab is unverified")
        _, tabs = force_day_tabs(app, home, name)
        tabs.pop(new["tab"], None)
        verify_force_outgoing(tabs, intent, renamed_only=True)
        if tab_id not in tabs:
            continue
        if any(not outgoing_finished(home, terminal)
               for terminal, _ in force_tab_terminals(tabs[tab_id])):
            raise DispatchError("outgoing tab changed before closure")
        verify_force_session(home, root, new)
        herdr(app, "Herdr force old tab close", "do", "tab.close",
              json.dumps({"id": tab_id}))
    _, tabs = force_day_tabs(app, home, name)
    if set(tabs) != {new["tab"]}:
        raise DispatchError("old same-day tab closure is unverified")
    verify_replacement_tab(app, home, new, None, "new scheduled tab is unverified")
    if current != new:
        verify_force_session(home, root, new)
        # Reserve before making the new launch visible to the scheduler, even
        # if the host stops between the receipt write and the hourly send.
        reserve_slot(state / f"{day}.scheduled-slot.json", {
            "day": day, "launch": new["launch"], "slot": intent["slot"],
            "outcome": "planned",
        })
        reserve_slot(state / f"{day}.launch.json", new)
    if transferred is not None:
        reserve_slot(state / f"{day}.deliveries.json", transferred)
    if intent["phase"] != "force-committed":
        intent["phase"] = "force-committed"
        reserve_slot(intent_path, intent)
    reconcile_force_hourly(intent_path, intent)
    if intent["hourly_sent"] is False:
        deliver_replacement_hourly(home, intent_path, intent, at, clock=clock)
    if intent["hourly_sent"] not in COMPLETED_HOURLY:
        return replacement_result(
            "replacement is active; current hourly delivery unverified",
            intent["hourly_sent"], True,
        )
    intent_path.unlink()
    sync_directory(state)
    return replacement_result(
        f"replacement active; terminal={new['terminal']}", intent["hourly_sent"], True,
    )


def settle_prior_force_intent(home, root, state, day, at):
    from trend_v3.paper_authority import read_json, scheduled_launch
    from trend_v3.paper_evidence import instant

    intent_path = state / f"{day}.replace-intent.json"
    if not os.path.lexists(intent_path):
        return None
    with ExitStack() as stack:
        for lock in replacement_locks(root, state, day):
            lock_replacement_file(stack, lock)
        try:
            current = scheduled_launch(home, root, day)
            intent = read_force_intent(
                home, root, day, intent_path, current, current["space"],
                receipt_bound=True,
            )
        except FileNotFoundError:
            raise DispatchError("prior replacement launch is unverified") from None
        if intent is None:
            return None
        if intent["phase"] != "force-committed":
            raise DispatchError("prior replacement commitment is unverified")
        history = force_replacement_history(home, state, day, current)
        if (history is None and intent["had_history"]) or (
            history is not None and history["launch"] != current["launch"]
        ):
            raise DispatchError("prior replacement delivery ownership is unverified")
        marker, reservation = force_hourly_slot(intent_path, intent)
        try:
            saved = read_json(marker)
        except FileNotFoundError:
            saved = {}
        if any(saved.get(key) != value for key, value in reservation.items()):
            raise DispatchError("prior replacement hourly outcome is unverified")
        outcome = force_hourly_outcome(saved, intent)
        if outcome == "sent":
            disposition = True
        elif outcome in ("skipped_paused", "skipped_expired"):
            disposition = outcome
        elif (
            outcome in ("not_sent", DEFERRED_INCIDENT)
            and at >= instant(intent["slot"]) + timedelta(hours=1)
        ):
            disposition = "skipped_expired" if outcome == "not_sent" else outcome
        else:
            raise DispatchError("prior replacement hourly outcome is unverified")
        if intent["hourly_sent"] not in (False, "unknown", disposition):
            raise DispatchError("prior replacement hourly evidence disagrees")
        intent_path.unlink()
        sync_directory(state)
    return replacement_result(f"prior force replacement settled for {day}",
                              disposition, True)


def replace_tab(home, root, day, now, *, clock=None, force=False, result_json=False):
    at = now.astimezone(TAIPEI)
    app = home / ".local/bin/herdr-app"
    state = home / ".config/trend-animals/daily-state"
    try:
        active = active_report_day(at)
        if day != active:
            outcome = None
            if force and day < active and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                outcome = settle_prior_force_intent(home, root, state, day, at)
            if outcome is None:
                raise DispatchError(
                    "replacement requires the active Taipei report date",
                )
        elif force:
            outcome = force_replace_tab(home, root, day, at, app, state, clock=clock)
        else:
            verify_replacement_candidate(
                home, root, state, day, app, check_existing_locks=True,
            )
            with ExitStack() as stack:
                for lock in replacement_locks(root, state, day):
                    lock_replacement_file(stack, lock, create=True)
                take_replacement_paper_locks(stack, root, day)
                candidate = verify_replacement_candidate(home, root, state, day, app)
                if candidate is None:
                    intent_path = state / f"{day}.replace-intent.json"
                    outcome = resume_replacement(
                        home, root, day, app, intent_path, at, clock=clock,
                    )
                else:
                    outcome = replacement_launch(
                        home, root, day, at, app, *candidate, clock=clock,
                    )
        if result_json:
            return outcome
        if force and not outcome["complete"]:
            raise DispatchError(outcome["message"])
        return outcome["message"]
    except (
        OSError, ValueError, KeyError, TypeError, sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        raise DispatchError(
            f"replacement could not verify local state ({type(error).__name__})"
        ) from None


def reopen_wechat_window(
    timeout=OPEN_TREND_PRO_TIMEOUT, *, running_only=False, slot_end=None,
):
    if running_only:
        if slot_end is None:
            return False
        deadline = time.monotonic() + timeout
        pid = daily_wechat_probe.official_wechat_main(timeout=timeout)
        current = daily_wechat_probe.probe_wechat_window(
            expected_pid=pid, timeout=max(0, deadline - time.monotonic()),
        )
        remaining = deadline - time.monotonic()
        if remaining <= 0 or current.status != "mini_program_closed":
            return False
        opened = daily_wechat_probe.running_window_action(
            "open", pid, current.main_window_key, timeout=remaining, slot_end=slot_end,
        )
        return isinstance(opened, dict) and opened.get("status") == "opened"
    script = (
        SERVICE_ROOT / ".agents/skills/wechat-remote-recovery"
        / "scripts/open_trend_pro.swift"
    )
    try:
        result = subprocess.run(
            ["/usr/bin/swift", str(script)],
            capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=timeout,
        )
        if result.returncode != 0:
            return False
        payload = json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
        return False
    return (
        isinstance(payload, dict)
        and payload.get("status") in ("opened", "already_open")
    )


def can_attempt_reopen(probe, visual, prior_probe_state, at):
    if (
        probe.status not in daily_wechat_probe.UNAVAILABLE
        or getattr(probe, "login_window_visible", False)
        or not isinstance(prior_probe_state, dict)
    ):
        return False
    if visual.get("login_blocked") is not True:
        return True
    if visual.get("login_hard_stop") is True:
        return False
    blocked_at = visual.get("blocked_at")
    if not daily_wechat_probe.reverify_cooldown_elapsed(blocked_at, at):
        return False
    reverify = prior_probe_state.get("reverify")
    if (
        isinstance(reverify, dict) and reverify.get("blocked_at") == blocked_at
        and reverify.get("outcome") == "still_blocked"
    ):
        return False
    return True


def safe_wechat_probe():
    try:
        return probe_wechat_window()
    except Exception:
        return daily_wechat_probe.ProbeResult("probe_unavailable")


def probe_inconclusive(probe, probe_state):
    return probe.status == "probe_unavailable" or (
        (probe_state or {}).get("last_probe", {}).get("reprobe_status")
        == "probe_unavailable"
    )


def probe_observation_prompt(probe, probe_state, at):
    inconclusive = probe_inconclusive(probe, probe_state)
    unavailable = probe.status in daily_wechat_probe.UNAVAILABLE
    if at.hour == 8 and (inconclusive or unavailable):
        return partial(available_evidence_prompt, probe_status=probe.status)
    if unavailable and at.hour != 16:
        return None
    if unavailable or inconclusive or probe_state is None:
        return partial(hourly_prompt, recovery_allowed=False)
    return hourly_prompt


def replacement_window_allowed(probe, state, at):
    return (
        state is not None and not probe_inconclusive(probe, state)
        and not probe.login_window_visible
        and (
            probe.status == "window_visible"
            or (probe.status == "mini_program_closed" and at.hour != 8)
        )
    )


def ordinary_replacement_prompt(home, at):
    root = home / ".local/share/trend-animals"
    if at.hour == 16 and not recovery_tab_available(home, root, at.date().isoformat()):
        return partial(hourly_prompt, recovery_allowed=False)
    directory = home / ".config/trend-animals/daily-state"
    probe_path = directory / daily_wechat_probe.PROBE_STATE
    probe = safe_wechat_probe()
    try:
        daily_wechat_probe.require_ordinary_recovery(at, home=home)
        state = daily_wechat_probe.read_probe_state(probe_path)
    except (OSError, ValueError):
        state = None
    if at.hour == 8 and (probe_inconclusive(probe, state)
                        or probe.status in daily_wechat_probe.UNAVAILABLE):
        return partial(available_evidence_prompt, probe_status=probe.status)
    return partial(
        hourly_prompt, recovery_allowed=False,
        window_recovery=replacement_window_allowed(probe, state, at),
    )


def forced_observation_prompt(home, at):
    from trend_v3.paper_authority import read_json

    root = home / ".local/share/trend-animals"
    state = home / ".config/trend-animals/daily-state"
    probe_path = state / daily_wechat_probe.PROBE_STATE
    observation_only = partial(hourly_prompt, recovery_allowed=False)
    try:
        visual = read_json(hourly_state(root))
    except FileNotFoundError:
        visual = {}
    except (OSError, ValueError):
        return (observation_only if at.hour == 16 else None), None
    try:
        probe_state = daily_wechat_probe.read_probe_state(probe_path)
    except (OSError, ValueError, TypeError, KeyError):
        probe_state = None
    probe = safe_wechat_probe()
    if visual.get("login_hard_stop") is True:
        return None, None
    if visual.get("login_blocked") is True:
        if at.hour == 16:
            return observation_only, None
        if (
            at.hour == 8 and probe.status in daily_wechat_probe.UNAVAILABLE
            and (probe_inconclusive(probe, probe_state)
                 or visual.get("qr_cleanup_pending") is True)
        ):
            return partial(available_evidence_prompt, probe_status=probe.status), None
        return None, None
    if (
        probe.status in daily_wechat_probe.UNAVAILABLE
        and not probe_inconclusive(probe, probe_state)
        and daily_wechat_probe.can_dispatch_incident_recovery(probe_state)
    ):
        if at.hour == 16 and not recovery_tab_available(
            home, root, at.date().isoformat(),
        ):
            return None, None
        return None, probe_state
    if at.hour == 16 and not recovery_tab_available(home, root, at.date().isoformat()):
        return observation_only, None
    if replacement_window_allowed(probe, probe_state, at):
        limited = partial(hourly_prompt, recovery_allowed=False, window_recovery=True)
        return limited, None
    return probe_observation_prompt(probe, probe_state, at), None


def recovery_tab_available(home, root, day):
    from daily_handoff import original_owner

    from trend_v3.paper_authority import scheduled_launch

    try:
        launch = scheduled_launch(home, root, day)
    except FileNotFoundError:
        return not (root / f".dispatch/trend507-{day}.attempted").exists()
    except (OSError, ValueError, RecursionError):
        return False
    try:
        _, info = original_owner(home, root, launch)
        return info["status"]["state"] in ("idle", "done")
    except (
        DispatchError, OSError, ValueError, KeyError, RecursionError,
        subprocess.SubprocessError,
    ):
        return False


def observe_wechat(home, root, probe_path, visual, day, at):
    try:
        prior = daily_wechat_probe.read_probe_state(probe_path)
    except Exception:
        prior = None
    initial_probe = safe_wechat_probe()
    probe = initial_probe
    saw_non_visible = initial_probe.status in daily_wechat_probe.UNAVAILABLE
    reprobe_status = None
    attempt_reopen = can_attempt_reopen(initial_probe, visual, prior, at)
    if attempt_reopen:
        report_owner = (at.date().isoformat() if at.hour == 16 else day)
        attempt_reopen = recovery_tab_available(home, root, report_owner)
    if (
        attempt_reopen and visual.get("login_blocked") is True
        and initial_probe.status == "wechat_not_running"
    ):
        # Keep the reservation even if the helper is interrupted or opens a window.
        prior["last_reopen_blocked_at"] = visual.get("blocked_at")
        try:
            daily_wechat_probe.write_probe_state(probe_path, prior)
        except Exception:
            attempt_reopen = False
    if attempt_reopen:
        try:
            daily_wechat_probe.claim_collection_window(home, day, at, now=at)
        except (OSError, ValueError, RecursionError):
            attempt_reopen = False
    if attempt_reopen:
        try:
            slot = at.replace(minute=0, second=0, microsecond=0)
            reopen_wechat_window(
                running_only=initial_probe.status == "mini_program_closed",
                slot_end=slot + timedelta(hours=1),
            )
        except Exception:
            pass
        # Read back the window even if the helper could not confirm the result.
        post_probe = safe_wechat_probe()
        if post_probe.status == "probe_unavailable" and saw_non_visible:
            reprobe_status = post_probe.status
        else:
            probe = post_probe

    try:
        state = daily_wechat_probe.update_probe_state(
            home, probe_path, probe, visual, day, at, notify_wechat_alert,
            saw_non_visible=saw_non_visible, reprobe_status=reprobe_status,
        )
    except Exception:
        # Independent alert I/O cannot stop the scheduled report. Without a
        # trusted state write the scheduler cannot dispatch a reverify grant.
        state = None
    return probe, state


def dispatch_reverify(home, root, launch, day, at, visual, probe, path, state):
    try:
        token = daily_wechat_probe.issue_reverify_grant(
            path, state, visual, probe, day, launch["launch"], at,
        )
    except (OSError, ValueError):
        return "visual checks paused"
    try:
        result = notify_original(
            home, root, launch, reverify_prompt(
                home, day, launch["launch"], at, token,
                cleanup_pending=visual.get("qr_cleanup_pending") is True,
            ), capture_at=at,
        )
    except Exception:
        result = "notice was not sent"
    if result in CONFIRMED_NOT_SENT:
        try:
            daily_wechat_probe.mark_reverify_tab_busy(path, state)
        except (OSError, ValueError):
            # Preserve the reservation if the durable result is uncertain.
            pass
    return result


def dispatch_hourly(home, root, day, at, prompt_builder):
    from trend_v3.paper_authority import scheduled_launch

    if at.hour != 16:
        try:
            launch = scheduled_launch(home, root, day)
        except FileNotFoundError:
            pass
        else:
            notice = prompt_builder(home, day, launch["launch"], at)
            return notify_original(home, root, launch, notice, capture_at=at)
    return run(
        home, day, f"trend507-{day}", False, observation_at=at,
        prompt_builder=prompt_builder,
    )


def mark_recovery_tab_busy(path, state, reservation, outcome_key):
    reservation[outcome_key] = "tab_busy"
    try:
        daily_wechat_probe.write_probe_state(path, state)
    except (OSError, ValueError, RecursionError):
        # The durable reservation may still be dispatched. Do not assume it cleared.
        pass


def dispatch_reserved_recovery(
    home, root, day, at, path, state, reservation, outcome_key, prompt_builder,
    *, replacement=None, before_send=None,
):
    if replacement is None and at.hour != 16:
        from trend_v3.paper_authority import scheduled_launch

        if (root / f".dispatch/trend507-{day}.attempted").exists():
            try:
                scheduled_launch(home, root, day)
            except FileNotFoundError:
                return "launch outcome unknown; day reserved"
    try:
        daily_wechat_probe.write_probe_state(path, state)
    except (OSError, ValueError, RecursionError):
        return None
    try:
        if replacement is None:
            result = dispatch_hourly(home, root, day, at, prompt_builder)
        else:
            slot = at.replace(minute=0, second=0, microsecond=0)
            notice = prompt_builder(home, day, replacement["launch"], slot)
            result = notify_original(
                home, root, replacement, notice, before_send=before_send,
                capture_at=at,
            )
    except HerdrNotExecuted:
        mark_recovery_tab_busy(path, state, reservation, outcome_key)
        raise
    if result in CONFIRMED_NOT_SENT:
        mark_recovery_tab_busy(path, state, reservation, outcome_key)
    return result


def incident_prompt(state):
    refresh = state["active_incident"].get("recovery_dispatched_at") is not None
    return partial(recovery_hourly_prompt, refresh=refresh)


def dispatch_incident_recovery(
    home, root, day, at, path, state, *, replacement=None, before_send=None,
    reserve_send=None, slot_expired=None,
):
    incident = state["active_incident"]
    attempt = {
        "recovery_outcome": "dispatched", "recovery_dispatched_at": at.isoformat(),
    }
    builder = incident_prompt(state)
    if reserve_send is not None:
        claimed = False

        def restore_incident():
            try:
                daily_wechat_probe.write_probe_state(path, state)
            except (OSError, ValueError, RecursionError):
                raise DispatchError(
                    "incident reservation could not be restored",
                ) from None

        def reserve_incident():
            nonlocal claimed
            if not reserve_send():
                return False
            advanced = state | {"active_incident": incident | attempt}
            try:
                daily_wechat_probe.write_probe_state(path, advanced)
            except OSError:
                restore_incident()
                raise
            except (ValueError, RecursionError):
                restore_incident()
                return False
            claimed = True
            return True

        slot = at.replace(minute=0, second=0, microsecond=0)
        notice = builder(home, day, replacement["launch"], slot)
        try:
            result = notify_original(
                home, root, replacement, notice, before_send=before_send,
                reserve_send=reserve_incident, slot_expired=slot_expired,
                capture_at=slot,
            )
        except OSError:
            if claimed:
                restore_incident()
            raise
        if claimed and result in CONFIRMED_NOT_SENT:
            restore_incident()
        return result

    incident.update(attempt)
    return dispatch_reserved_recovery(
        home, root, day, at, path, state, incident, "recovery_outcome",
        builder, replacement=replacement, before_send=before_send,
    )


def dispatch_hourly_refresh(home, root, day, at, path, state, visual):
    refresh = {
        "day": day, "blocked_at": visual["blocked_at"],
        "attempted_at": at.isoformat(), "outcome": "dispatched",
    }
    state["hourly_refresh"] = refresh
    return dispatch_reserved_recovery(
        home, root, day, at, path, state, refresh, "outcome", hourly_refresh_prompt,
    )


def dispatch_starting_reverify(home, root, day, at, visual, probe, path, state):
    grant_issued = False

    def prompt(home, day, launch, at, *, opening=False):
        nonlocal grant_issued
        try:
            token = daily_wechat_probe.issue_reverify_grant(
                path, state, visual, probe, day, launch, at,
            )
        except (OSError, ValueError, RecursionError):
            return hourly_prompt(
                home, day, launch, at, opening=opening, recovery_allowed=False,
            )
        grant_issued = True
        return reverify_prompt(
            home, day, launch, at, token, opening=opening,
            cleanup_pending=visual.get("qr_cleanup_pending") is True,
        )

    try:
        return dispatch_hourly(home, root, day, at, prompt)
    except HerdrNotExecuted:
        if grant_issued:
            try:
                daily_wechat_probe.mark_reverify_tab_busy(path, state)
            except (OSError, ValueError, RecursionError):
                # An uncertain state write cannot safely make the grant retryable.
                pass
        raise


def scheduled_transfer_ready(home, root, state, day, *, slot=None):
    from trend_v3.paper_authority import SESSION_ID, read_json, scheduled_launch
    from trend_v3.paper_evidence import instant

    try:
        intent_path = state / f"{day}.replace-intent.json"
        has_intent = os.path.lexists(intent_path)
        history_path = state / f"{day}.deliveries.json"
        launch_path = state / f"{day}.launch.json"
        has_history = os.path.lexists(history_path)
        if not has_intent and (not os.path.lexists(launch_path) or not has_history):
            return True
        owner = scheduled_launch(home, root, day)
        if has_intent:
            intent = read_force_intent(
                home, root, day, intent_path, owner, owner["space"], receipt_bound=True,
            )
            if intent is None:
                intent = read_replacement_intent(
                    home, root, day, intent_path,
                    release=replacement_receipt_release(owner),
                )
                argv = intent["argv"]
                if (
                    intent["phase"] != "verified" or intent["new"] != owner
                    or intent["hourly_sent"] != "unknown"
                    or intent["new_launch"] != owner["launch"]
                    or intent["new_tab_id"] != owner["tab"]
                    or not SESSION_ID.fullmatch(owner["session"])
                    or argv != owner["argv"][-len(argv):]
                    or owner["prior_launches"] != [
                        *intent["old"].get("prior_launches", ()),
                        replacement_prior_launch(intent),
                    ]
                ):
                    return False
            reserved = instant(intent["slot"])
            replaced = instant(intent["replaced_at"])
            if reserved is None or replaced is None:
                return False
            reserved = reserved.astimezone(TAIPEI)
            if (
                type(intent["had_history"]) is not bool
                or (intent["had_history"] and not has_history)
                or active_report_day(reserved) != day
                or reserved.minute or reserved.second or reserved.microsecond
                or not reserved <= replaced < reserved + timedelta(hours=1)
            ):
                return False
            # The intent also reserves its original slot if the slot marker is lost.
            if reserved.isoformat(timespec="minutes") == slot:
                return False
        if not has_history:
            return True
        launch = owner["launch"]
        history_launch = read_json(history_path)["launch"]
        if history_launch == launch:
            return True
        if has_intent or history_launch != f"host-recovery-{day}":
            return False
        from daily_sync import delivery_history

        with ExitStack() as stack:
            lock_replacement_file(stack, state / f"{day}.sync.lock", create=True)
            identity = read_json(state / f"{day}.share.json")
            delivery_history(home, day, launch, identity, adopt_legacy=True)
        return True
    except (DispatchError, IndexError, KeyError, OSError, TypeError, ValueError):
        return False


def scheduled(home, now):
    at = now.astimezone(TAIPEI)
    from trend_v3.paper_authority import read_json, scheduled_launch

    day = active_report_day(at)
    root = home / ".local/share/trend-animals"
    state = home / ".config/trend-animals/daily-state"
    force_marker = state / f"{day}.scheduled-slot.json"
    if at.minute and not os.path.lexists(force_marker):
        return "outside scheduled slot"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / "hourly.lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "slot already in progress"
        slot = at.replace(minute=0).isoformat(timespec="minutes")
        marker = state / "scheduled-slot.json"
        replacement = None
        try:
            forced = read_json(force_marker)
            owner = scheduled_launch(home, root, day)
        except FileNotFoundError:
            pass
        else:
            if (
                (forced.get("day"), forced.get("launch"), forced.get("slot"))
                == (day, owner["launch"], slot)
            ):
                outcome = forced.get("outcome")
                if outcome == DEFERRED_INCIDENT:
                    replacement = owner
                elif not at.minute or outcome == INCIDENT_CLAIMED:
                    return "slot already handled"
        if at.minute and replacement is None:
            return "outside scheduled slot"
        if marker.exists():
            handled = read_json(marker)["slot"]
            if handled > slot or (handled == slot and replacement is None):
                return "slot already handled"
        if not scheduled_transfer_ready(
            home, root, state, day, slot=slot if replacement is None else None,
        ):
            return "replacement ownership transfer pending"
        def deferred_recovery_allowed():
            if at.hour != 16 or recovery_tab_available(
                home, root, at.date().isoformat(),
            ):
                return True
            reserve_slot(force_marker, forced | {"outcome": "skipped_paused"})
            return False

        if replacement is not None:
            if not deferred_recovery_allowed():
                return "visual checks paused"
            reserve_slot(force_marker, forced | {"outcome": INCIDENT_CLAIMED})
        prepare_collection_slot(home, day, at)
        reserve_slot(marker, {"slot": slot})
        try:
            visual = read_json(hourly_state(root))
        except FileNotFoundError:
            visual = {}
        except (OSError, ValueError):
            if at.hour == 16 and replacement is None:
                return dispatch_hourly(
                    home, root, day, at, partial(hourly_prompt, recovery_allowed=False),
                )
            return "visual checks paused"

        probe_path = state / daily_wechat_probe.PROBE_STATE
        probe, probe_state = observe_wechat(home, root, probe_path, visual, day, at)
        opening = at.hour == 16
        unavailable = probe.status in daily_wechat_probe.UNAVAILABLE
        inconclusive = probe_inconclusive(probe, probe_state)
        login_blocked = visual.get("login_blocked") is True
        observation_only = partial(hourly_prompt, recovery_allowed=False)
        if replacement is not None:
            if (
                unavailable and not inconclusive and not login_blocked
                and visual.get("login_hard_stop") is not True
                and daily_wechat_probe.can_dispatch_incident_recovery(probe_state)
            ):
                return dispatch_incident_recovery(
                    home, root, day, at, probe_path, probe_state,
                    replacement=replacement, before_send=deferred_recovery_allowed,
                )
            return "deferred incident recovery no longer eligible"
        if opening and not recovery_tab_available(home, root, at.date().isoformat()):
            return dispatch_hourly(home, root, day, at, observation_only)

        if login_blocked:
            if probe_state is not None and daily_wechat_probe.can_auto_reverify(
                visual, probe_state, probe, day, at,
            ):
                if not opening:
                    try:
                        launch = scheduled_launch(home, root, day)
                    except FileNotFoundError:
                        pass
                    else:
                        return dispatch_reverify(
                            home, root, launch, day, at, visual, probe, probe_path,
                            probe_state,
                        )
                return dispatch_starting_reverify(
                    home, root, day, at, visual, probe, probe_path, probe_state,
                )
            if (
                probe_state is not None and not inconclusive
                and daily_wechat_probe.can_dispatch_hourly_refresh(visual, probe, at)
            ):
                result = dispatch_hourly_refresh(
                    home, root, day, at, probe_path, probe_state, visual,
                )
                if result is not None:
                    return result
            if opening:
                return dispatch_hourly(home, root, day, at, observation_only)
            if (
                at.hour == 8 and unavailable
                and visual.get("login_hard_stop") is not True
                and (inconclusive or visual.get("qr_cleanup_pending") is True)
            ):
                try:
                    launch = scheduled_launch(home, root, day)
                except FileNotFoundError:
                    return "visual checks paused"
                return notify_original(
                    home, root, launch,
                    available_evidence_prompt(
                        home, day, launch["launch"], at, probe.status,
                    ), capture_at=at,
                )
            return "visual checks paused"

        if not unavailable or at.hour == 8 and inconclusive:
            prompt_builder = probe_observation_prompt(probe, probe_state, at)
            return dispatch_hourly(home, root, day, at, prompt_builder)
        if not inconclusive and daily_wechat_probe.can_dispatch_incident_recovery(
            probe_state,
        ):
            result = dispatch_incident_recovery(
                home, root, day, at, probe_path, probe_state,
            )
            if result is not None:
                return result
        if opening:
            return dispatch_hourly(home, root, day, at, observation_only)
        if at.hour == 8:
            fallback = partial(available_evidence_prompt, probe_status=probe.status)
            return dispatch_hourly(home, root, day, at, fallback)
        return f"wechat unavailable ({probe.status})"


def native_dispatch(home):
    """launchd bootstrap uses GUI APIs only; cloud I/O runs in the native local core."""
    app = home / ".local/bin/herdr-app"
    verified_space(inventory_with_startup(app), home)
    trusted = home / ".config/trend-animals"
    argv = [
        str(home / ".local/bin/hc"),
        "exec",
        "--timeout",
        "50",
        "--cwd",
        str(trusted),
        "--",
        "/opt/homebrew/opt/python@3.12/libexec/bin/python3",
        str(trusted / "run-daily.py"),
        "--native-host",
    ]
    try:
        result = subprocess.run(
            argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=55
        )
    except subprocess.TimeoutExpired:
        raise DispatchError(
            "native dispatcher timed out; outcome unknown; preserve same-day "
            "reservation; see SOP"
        ) from None
    except OSError:
        raise DispatchError(
            "native dispatcher unavailable; no automatic daily replay"
        ) from None
    if result.returncode:
        raise DispatchError(
            f"native dispatcher failed (exit {result.returncode}); preserve "
            f"same-day reservation; see SOP"
        )
    try:
        return result.stdout.decode().strip()
    except UnicodeError:
        raise DispatchError(
            "native dispatcher result unavailable; preserve same-day reservation"
        ) from None


def main():
    # Host must never execute a daily-workspace-controlled launcher/helper.
    trusted = Path.home() / ".config/trend-animals"
    if Path(__file__).resolve().parent != trusted.resolve():
        print(
            "ERROR host launcher must be installed outside "
            "the daily writable workspace",
            file=sys.stderr,
        )
        return 1
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--smoke", action="store_true", help="open an offline rehearsal tab"
    )
    parser.add_argument("--native-host", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--replace-tab", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--result-json", action="store_true")
    parser.add_argument("--day")
    args = parser.parse_args()
    if args.replace_tab and (args.smoke or args.native_host):
        parser.error("--replace-tab cannot be combined with --smoke or --native-host")
    if args.day is not None and not args.replace_tab:
        parser.error("--day requires --replace-tab")
    if args.force and not args.replace_tab:
        parser.error("--force requires --replace-tab")
    if args.result_json and not args.replace_tab:
        parser.error("--result-json requires --replace-tab")
    smoke = args.smoke
    os.umask(0o077)
    started = datetime.now(TAIPEI)
    day = (
        args.day if args.day is not None else active_report_day(started)
    ) if args.replace_tab else started.date().isoformat()
    tab_name = f"trend507-smoke-{day}" if smoke else f"trend507-{day}"
    prefix = f"{started.isoformat(timespec='seconds')} {tab_name}"
    try:
        home = Path.home()
        if args.replace_tab:
            result = replace_tab(
                home, home / ".local/share/trend-animals", day, started,
                clock=lambda: datetime.now(TAIPEI), force=args.force,
                result_json=args.result_json,
            )
        elif smoke:
            result = run(home, day, tab_name, smoke)
        elif args.native_host:
            result = scheduled(home, started)
        elif started.minute == 0:
            result = native_dispatch(home)
        else:
            result = "outside scheduled slot"
    except DispatchError as error:
        if args.result_json:
            print(json.dumps(replacement_result(str(error), "unverified", False)))
        else:
            print(f"{prefix} ERROR {error}", file=sys.stderr)
        return 1
    except (
        OSError, ValueError, KeyError, TypeError, AttributeError,
        subprocess.SubprocessError,
    ) as error:
        print(
            f"{prefix} ERROR local I/O or unexpected inventory "
            f"({type(error).__name__})",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result) if args.result_json else f"{prefix} {result}")
    return int(args.result_json and args.force and not result["complete"])


if __name__ == "__main__":
    raise SystemExit(main())
