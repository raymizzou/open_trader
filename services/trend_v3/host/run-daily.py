#!/opt/homebrew/opt/python@3.12/libexec/bin/python3
"""Dispatch the Trend V3 report to the existing local trend_v3 Herdr space."""

import argparse
import fcntl
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from daily_lifecycle import cleanup_old_tabs, record_launch
from daily_paper import latest_report
from daily_release import PIN, SERVICE_ROOT, SPACE_ID
from daily_support import sync_allowed
from daily_sync import folder_identity

TAIPEI = ZoneInfo("Asia/Taipei")
HERDR_BUNDLE = Path("/Applications/Herdr.app")
HERDR_STARTUP_SECONDS = 12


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


def cloud_report_folder(home):
    folder = home / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
    try:
        if (
            stat.S_ISDIR(folder.lstat().st_mode)
            and folder.resolve(strict=True) == folder
            and os.access(folder, os.R_OK | os.W_OK | os.X_OK)
        ):
            return folder
    except (OSError, RuntimeError):
        pass
    return None


def hourly_state(root):
    return root / "reports/_evidence/.hourly-visual.json"


def hourly_command(root, day, launch, at, *, formal=False):
    skill = SERVICE_ROOT / ".agents/skills/trend-v3-daily-report/hourly_visual.py"
    command = [
        sys.executable, str(skill),
        "--state", str(hourly_state(root)), "--day", day, "--launch", launch,
        "--slot", at.isoformat(timespec="minutes"),
    ]
    if formal:
        command.append("--formal")
    return shlex.join(command)


def hourly_prompt(home, day, launch, at, *, opening=False):
    skill = SERVICE_ROOT / ".agents/skills/trend-v3-daily-report/SKILL.md"
    command = hourly_command(home / ".local/share/trend-animals", day, launch, at)
    origin = ""
    if opening:
        origin = (
            f"Initialize the scheduled daily session for {day} (Asia/Taipei). "
            f"Original immutable host launch ID: {launch}. "
        )
    return origin + (
        f"Read {home / '.config/trend-animals/daily-report-sop.md'} and {skill}. "
        f"小时视觉观察 {at.isoformat(timespec='minutes')}。"
        "先读小时暂停状态。仅在允许时按同版日报技能的「小时视觉观察」，"
        "读官方微信趋势动物Pro 的金融资产母榜，"
        "核对版次基准并核对本轮可刊用事实。"
        "按同版 Skill 在 board 前接入已核实的市场归属与报告日 "
        "applicability targets/target_evidence；只用已有授权原件，夜间不新增 API。"
        "只有程序返回的 publishable_classes 可触发首版，"
        "candidates 才能下钻；旧绿点、较新子项或未知归属不能代替父类适用日。"
        "成稿方向区另按同版冻结母榜显示已证阈值行，保留该类真实行情日和母榜强度。\n"
        f"小时命令: {command}\n"
        "先在此命令后加 status；有暂停则停手。可读时加 board 和本轮画面 JSON。"
        "只下钻返回的类，"
        "逐一提交 members 和同轮现场 JSON。\n"
        "另按同版 Skill「原 tab 逐只等待持仓指标更新」运行 SOP 的 "
        "generate.py held-exit-targets；独立于母榜阈值、类更新与 08:00；"
        "无持仓跳过，只补未解决标的，"
        "复用同版已核实原件；旧日期仍 pending，登录暂停则停手。"
        "本轮已有可核实且适用报告日的事实时，立即按同版 Skill 的正常 "
        "generate.py publish-report 正式入口发布完整日报。首次发布不等第二个页面版次；"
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
        "此夜间通知只允许规划，不运行 scheduled-danger 或执行命令。"
        "开仓须 T 日原 tab 新确认与有效市场窗口，旧回复不可跨日授权。"
        "08:30 在同一原 tab 核对晨间更新，无变化复用旧版，无前版按晨报兜底。"
    )


def formal_prompt(home, day, launch, launched_at, report, reuse_identity, proof,
                  *, original_launched_at=None):
    sop = home / ".config/trend-animals/daily-report-sop.md"
    prompt = (
        f"Read {sop} and {SERVICE_ROOT}/.agents/skills/trend-v3-daily-"
        f"report/SKILL.md. "
        "Use the daily skill's formal publication command for every new "
        "revision, including the first. Send only the verified report link in "
        "the report turn. After trusted upload the host will notify this "
        "original tab to run the same-release paper_cli plan --handoff TOKEN. "
        "A planning-only notice permits generation and display only. "
        "Follow scoped scheduled-danger instructions only in the morning "
        "execution handoff. Show the exact plan display by itself in a final reply. "
        "Wait for Ray on openings. "
        "Only an explicit original-tab reply "
        f"permits paper_cli --report-date {day} cycle PLAN. Keep the original "
        "plan IDs and quantities. Preopen approvals wait for their opening. "
        "Fresh approvals after opening may submit during that item's verified "
        "market trade date after current checks, using the original report date "
        "across Taipei midnight. Keep independent confirmations available while "
        "a supervised handle waits. Read actual broker receipts. "
        "A missed preopen approval never authorizes automatic catch-up. "
        "Never manufacture approval, run cycle from a host notice or repeat "
        "planning on reader refresh/reconnect. "
        f"Initialize the scheduled daily session for {day} (Asia/Taipei). "
        "Ray's schedule here overrides all earlier scheduling text in the "
        "pinned skill. "
        "Keep the pinned data, evidence and reader rules. "
        f"This tab owns today's report at {report}. "
        "Start at 08:30 Asia/Taipei every calendar day, including weekends. "
        "If a current verified skill-generated report for this date "
        "already exists, "
        "先核对晨间更新；无新事实沿用已交付版，有新增或更正才发布下一版。"
        "无前版按 08:30 截至出完整首版并保留缺项。"
        "08:30 后观察的事实只能进入真实截至更晚的修订。"
        "复用未经推翻事实的原件与观察时间，仅时间变化不出新版本。"
        "Only if existing evidence proves no fact change and the original report "
        "can be verified, reuse it without opening WeChat, fetching data or "
        "regenerating it; recover only missing sync for that frozen revision. "
        "When fresh board data are needed, check the applicable permission "
        "and use Computer Use in official WeChat to first "
        "read a visible 趋势动物Pro mini-program page. If the main WeChat "
        "window appears first, use Window → 趋势动物Pro. E17's bulk-history "
        "stop does not block checking access for this single daily read. "
        "Read within existing authorization and honor actual restrictions "
        "on scheduled use. Stop for account warnings or login and security "
        "prompts. Leave login to Ray. "
        "Follow the pinned visual skill to 大类资产 → 金融资产. Use "
        "overlapping scrolls to the group tail and record "
        "every displayed class name and exact strength, including zero. "
        "Keep the displayed update time, observation time and data date "
        "separate. In private run evidence, record the actual attempt or "
        "applicable prohibition, the specific blocking step if any, the "
        "observed rows and scores, and whether coverage was complete, "
        "partial or unavailable. "
        "Before any board-data API fallback, preserve the verified visual "
        "rows. Use fallback for only unreadable or missing board fields "
        "after that attempt or prohibition. With a complete visual board, "
        "make zero board-data API calls. Status and pricing metadata supply "
        "no board rows. For official API fallback after visual failure, "
        "incomplete read or applicable prohibition at the board, directional "
        "signal or membership stage, use available local price evidence first. "
        "Verified entirely free data and known-free online pricing may proceed "
        "directly without asking, within independent user scope limits: verify "
        "the base fee, all requested fields and applicable row fees are zero; "
        "cache expectation alone is insufficient. If price is unknown, use "
        "known-free pricing automatically when available; metadata alone does "
        "not prove a pricing lookup is free. Before the first paid, possibly "
        "paid or still-unknown-cost call, including a pricing lookup, explain "
        "the blocking step, missing fields, needed endpoints, targets and "
        "estimated cost (say unknown if unpriced) in the original same-day "
        "daily tab. "
        "In an ordinary visible Chinese message, ask once for this report day before "
        "sending: "
        f"可否在 {day} 日报中使用收费或费用未知的官方行情 API，"
        "包括本报告日后续的榜图、成分、信号、快照、分页、补缺和重跑？ "
        "A clear reply such as 可以 to this whole-day question covers that "
        "whole report day "
        "within the original data scope, without asking again for each "
        "endpoint, request list or ordinary cost change. "
        "Any user-specified monetary, call-count and target limits remain binding; "
        "stop at those limits. A limited earlier yes never becomes unlimited "
        "permission. "
        "Use no default budget. A new report day in its new daily tab needs "
        "its own approval "
        "before its first chargeable call; free extras within the allowed "
        "data scope need no question. "
        "Refusal or silence blocks only those affected calls; continue other "
        "authorized free operations. Never infer paid or unknown-cost consent "
        "from other tabs, prior days, the schedule, assistant or host "
        "messages, or paper-order replies. "
        "No separate approval record or second confirmation of the same list "
        "is required. Deliver the 08:30 full HTML from available evidence "
        "without waiting, before asking or while approval is pending; put the "
        "question in separate commentary and keep report-link-only delivery. "
        "Always release locks before asking or waiting. On a later same-day "
        "reply in this original tab, reacquire the existing locks, re-read "
        "existing evidence and resume only missing fields through the existing "
        "same-day revision workflow; do not replay the whole daily pass. "
        "Keep existing identity, rate and pricing stop conditions, the shared "
        "charge ledger, pre-send intent and UNKNOWN no-replay safeguards. "
        "Independent explicitly authorized nonfallback queries keep their "
        "existing rules; visual-only, offline and verified reuse do no API work. "
        "If a fresh report is needed, run only one authorized daily pass "
        "and render one full HTML from available evidence. "
        "Missing markets or data do not trigger a coverage check, delay, "
        "or hourly retry. "
        "If the start was missed, run the pending daily pass once. Keep the original "
        "08:30 Taipei report cutoff. Do not backdate any later visual evidence. Follow "
        "the skill for per-instrument outcomes. "
        "Keep the existing billing and no-replay safeguards. Release locks"
        " while waiting. "
        "Stay interactive for Ray. Read private inputs only as directed by"
        " the SOP. Keep "
        "local writes to reports and their evidence/cache. Return the link"
        " to the verified iCloud HTML or report a file or sync error. "
        "No other agents."
    )
    helper = home / ".config/trend-animals/daily_sync.py"
    evidence = report.parent / "_evidence" / day
    pause_command = hourly_command(
        report.parent.parent,
        day,
        launch,
        datetime.fromisoformat(launched_at),
        formal=True,
    )
    closeout = [
        sys.executable,
        str(SERVICE_ROOT / ".agents/skills/trend-v3-daily-report/collection.py"),
        "closeout",
        str(evidence / "closeout-context.json"),
        "--day",
        day,
        "--launch",
        launch,
        "--launched-at",
        original_launched_at or launched_at,
        "--state",
        str(evidence / "daily-completion.json"),
        "--proof",
        str(evidence / "board-acquisition.json"),
    ]
    if reuse_identity:
        digest, revision = reuse_identity
        closeout.extend(("--reuse-sha256", digest, "--reuse-revision", revision))
    prompt += (
        f" Original immutable host launch ID: {launch}. Original host "
        f"folder proof JSON: " + json.dumps(proof, sort_keys=True) + ". "
        "The trusted host launchd job performs fixed upload and handoff "
        "work on the host, "
        "checks fresh Foundation identity/permission and latest verified "
        "report hashes, and "
        "publishes a date-bound uploaded receipt for the daily tab to "
        "verify. Only the host job may write that receipt. Do not copy "
        "on missing folder metadata or use expired proof to invent permission. "
        f"After report verification use fixed Python 3.12 and {helper} "
        f"--day {day} --revision <latest verified vNN> --launch {launch} "
        f"--proof null. "
        "This command only verifies the trusted host receipt and same "
        "current destination bytes. Use the returned actual path for delivery: "
        "first DATE.html, then DATE-v2.html, DATE-v3.html for new formal "
        "revisions. A holdings refresh updates only the latest verified path "
        "for the same frozen revision. Earlier paths and bytes stay intact. "
        "An occupied name without ownership proof is a sync conflict. "
        "A pending current upload may retain a still-verified historical "
        "path for reading only. It cannot "
        "authorize the current paper plan. "
        "If pending, release locks and retry this receipt check after 60 "
        "seconds, then 5 and "
        "15 minutes at most. The fixed native host job retries "
        "independently; no collection/render/fee replay, no new "
        "daily tab. Report local bytes, host-confirmed cloud upload and "
        "other-device receipt separately. "
        f"Read {home / '.config/trend-animals/daily_handoff.py'} --day {day} "
        "with fixed Python 3.12 for current private diagnostics. Use the returned "
        "Chinese sync or board message as ordinary commentary, separate from HTML "
        "and the exact paper display. "
        "Current explicit read-only/changed identity always denies. Keep "
        "local report; no alternate "
        "folders, auxiliary cloud files or share links. No market "
        "completeness gate. "
        "For fresh acquisition, retain private board-acquisition.json using "
        "the pinned skill's acquisition evidence contract. Prepare private "
        "closeout-context.json with mode=fresh, or mode=verified_reuse "
        "only when the verified reused report matches the host's pre-launch "
        "source digest and revision. Record that original digest as "
        "reused_sha256, separate from the current display digest. "
        "Record independent lifecycle facts in the context: "
        "session=current real Codex UUID, verified revision and sha256 if known, "
        "recheck=complete or not_scheduled, pending=false only if no "
        "tasks/timers remain, "
        "sync=uploaded only after matching trusted host receipt, "
        "next_check_execution=complete "
        "only when no check remains, turn=expected completed hc turn (read"
        " working n as n+1, done/idle n as n), last_user_at=latest actual "
        "non-context role=user response_item (or legacy user_message) "
        "timestamp from this session, and completed_at=ISO timestamp. "
        "Run the pinned closeout command when the acquisition outcome is "
        "known, even if render or sync is blocked. Refresh the context "
        "and run the same command with the same acquisition proof when "
        "later lifecycle facts settle. Run this command:\n"
        f"{shlex.join(closeout)}\n"
        "Only this command writes the receipt. Report workflow_failed or "
        "a command error explicitly to Ray in this tab. Report partial or "
        "unavailable coverage as such and keep the available HTML. "
        "Acquisition status does not report trading opportunities or set "
        "render, sync or paper results. A failed closeout never starts a replay. "
        "Read your exact terminal ID from the trusted daily-state launch "
        "receipt before reading "
        "hc identity; do not infer it from inherited environment. Later "
        "Ray work invalidates prior "
        "completion until refreshed. Preserve all waiting checks, "
        "especially existing 11/23. "
        "Stay interactive for Ray; tomorrow's cleanup may close only "
        "verified owned inactive tabs."
    )
    return prompt + (
        "\n早报如实际遇到微信安全或登录提示，请在母榜证明填写 "
        "blocking_kind=login_security 与真实 blocking_step，并调用下方命令加 board "
        "和本轮暂停证据 JSON，让后续小时及交班保留停手状态。"
        f"\n{pause_command}\n"
        "只传观察时刻、阻断类型及私有证据引用，避免记录登录材料。"
    )


def initial_folder_proof(home, day, launch):
    cloud = cloud_report_folder(home)
    proof = None
    if cloud is not None:
        try:
            identity = folder_identity(cloud)
            if identity.get("permission") == "read-write" and sync_allowed(
                identity, None, day, launch
            ):
                proof = dict(
                    identity, day=day, launch=launch, timestamp=time.time()
                )
        except (OSError, ValueError, ConnectionError, subprocess.SubprocessError):
            pass
    return proof


def verified_reuse_identity(root, day):
    try:
        _, _, verification = latest_report(root, day, PIN, source_only=True)
        return verification["report_sha256"], verification["revision"]
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def dispatch(home, root, day, tab_name, attempted, smoke, *, observation_at=None,
             visual_pause="", formal_at=None):
    app = home / ".local/bin/herdr-app"
    codex = home / ".local/bin/codex"
    sop = home / ".config/trend-animals/daily-report-sop.md"
    report = root / ("rehearsal" if smoke else "reports") / f"{day}.html"
    reuse_identity = None
    try:
        report_stat = report.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISREG(report_stat.st_mode):
            raise DispatchError("report path is occupied by a non-regular file")
        if smoke:
            return "existing report; launch skipped"
        if observation_at is None:
            reuse_identity = verified_reuse_identity(root, day)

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
    if not smoke and (
        not sop.is_file()
        or set(re.findall(r"skill-releases/([0-9a-f]{40})/", sop.read_text())) != {PIN}
    ):
        raise DispatchError("daily report SOP is missing")
    report.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    permission_args = ["--yolo"]
    launch = uuid.uuid4().hex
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
    elif observation_at is not None:
        proof = None
        prompt = hourly_prompt(home, day, launch, observation_at, opening=True)
    else:
        proof = initial_folder_proof(home, day, launch)
        launched_at = formal_at or datetime.now(TAIPEI)
        prompt = visual_pause + formal_prompt(
            home, day, launch, launched_at.isoformat(), report,
            reuse_identity, proof,
        )
    if not smoke:
        try:
            cleanup_day = (
                day if observation_at is None else observation_at.date().isoformat()
            )
            cleanup_old_tabs(home, root, cleanup_day, app, herdr, verified_space)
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
            record_launch(home, root, day, launch, tab, terminals[0], SPACE_ID, proof)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return (
                f"tab created; terminal={terminals[0]} "
                "(ownership unverified; future cleanup disabled)"
            )
    pending = (
        "hourly observation pending" if observation_at else "report generation pending"
    )
    return f"tab created; terminal={terminals[0]} ({pending})"


def run(home, day, tab_name, smoke, *, observation_at=None, visual_pause="",
        formal_at=None):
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
            observation_at=observation_at, visual_pause=visual_pause,
            formal_at=formal_at,
        )


def notify_original(home, root, launch, notice, *, morning_marker=None):
    from daily_handoff import original_owner

    from trend_v3.paper_authority import native_tab_matches, native_terminal

    app = home / ".local/bin/herdr-app"
    terminal = launch["terminal"]
    _, info = original_owner(home, root, launch)
    if (
        morning_marker is not None
        and "formal publication command" in launch["argv"][-1]
    ):
        # An already-started morning fallback (including the prior 08:30-only
        # launcher) can be encountered during a same-day restart or activation.
        reserve_slot(morning_marker, {"day": launch["day"]})
        return "formal pass already launched in original tab"
    status = info["status"]["state"]
    if status not in ("idle", "done"):
        return "original tab busy"
    selection = herdr(app, "Herdr focused tab", "status")
    if not selection.get("tab"):
        return "Herdr focus unknown"
    current = native_terminal(home, terminal)
    if not native_tab_matches(current, launch) or any(
        info.get(key) != current.get(key)
        for key in ("address", "turn", "status", "foreground")
    ):
        return "original tab activity changed"
    guards = ("--if", "idle") if status == "idle" else ()
    if morning_marker is not None:
        reserve_slot(morning_marker, {"day": launch["day"]})
    try:
        reply = herdr(
            home / ".local/bin/hc", "scheduled notice", "send", "--json",
            *guards, terminal, notice,
        )
    except HerdrNotExecuted:
        if morning_marker is not None:
            morning_marker.unlink()
        return "notice was not sent"
    except DispatchError:
        return "notice outcome unknown; slot reserved"
    if reply.get("started") is not True:
        return "notice acceptance unverified; slot reserved"
    return "scheduled notice submitted"


def reserve_slot(path, value):
    from daily_lifecycle import atomic_json

    atomic_json(path, value)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def formal_due(home, at):
    from trend_v3.paper_authority import read_json

    if not (8, 30) <= (at.hour, at.minute) < (16, 0):
        return False
    path = home / ".config/trend-animals/daily-state/morning-slot.json"
    try:
        return read_json(path)["day"] < at.date().isoformat()
    except FileNotFoundError:
        return True


def scheduled(home, now):
    at = now.astimezone(TAIPEI)
    if at.minute and not formal_due(home, at):
        return "outside scheduled slot"
    from trend_v3.paper_authority import read_json, scheduled_launch

    day = (at.date() + timedelta(days=int(at.hour >= 16))).isoformat()
    root = home / ".local/share/trend-animals"
    state = home / ".config/trend-animals/daily-state"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / "hourly.lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "slot already in progress"
        morning = formal_due(home, at)
        if at.minute == 0:
            slot = at.isoformat(timespec="minutes")
            marker = state / "scheduled-slot.json"
            already_handled = marker.exists() and read_json(marker)["slot"] >= slot
            if already_handled and not morning:
                return "slot already handled"
            if not already_handled:
                # A missed hour is spent even if the formal pass takes priority.
                reserve_slot(marker, {"slot": slot})
        elif not morning:
            return "outside scheduled slot"
        if at.hour == 16:
            return run(home, day, f"trend507-{day}", False, observation_at=at)

        morning_marker = state / "morning-slot.json" if morning else None
        try:
            login_blocked = read_json(hourly_state(root)).get("login_blocked") is True
            visual_pause = (
                "微信曾出现登录或安全验证，禁止再次尝试登录或读屏。"
                "保留原暂停。按可用、已获授权的证据完成 08:30 日报。\n"
                if login_blocked else ""
            )
        except FileNotFoundError:
            visual_pause = ""
        except (OSError, ValueError):
            visual_pause = (
                "无法验证小时观察的暂停状态。暂停微信操作并用可用证据交付 08:30 日报。"
                "请在原日报 tab 核对暂停回执。\n"
            )
        try:
            launch = scheduled_launch(home, root, day)
        except FileNotFoundError:
            if morning:
                result = run(
                    home, day, f"trend507-{day}", False, visual_pause=visual_pause,
                    formal_at=at,
                )
                if result.startswith("tab created;"):
                    reserve_slot(morning_marker, {"day": day})
                return result
            if at.hour >= 16 or (at.hour, at.minute) < (8, 30):
                if visual_pause:
                    return "visual checks paused"
                # Recover only a genuinely absent original, using the same
                # inventory, attempted-marker and dispatch-lock protections.
                # Only this actual slot starts; missed observations stay spent.
                return run(home, day, f"trend507-{day}", False, observation_at=at)
            return "no scheduled tab for this slot"
        if morning:
            notice = visual_pause + formal_prompt(
                home, day, launch["launch"], at.isoformat(),
                root / "reports" / f"{day}.html",
                verified_reuse_identity(root, day), launch.get("cloud_identity"),
                original_launched_at=datetime.fromtimestamp(
                    launch["created_ms"] / 1000, TAIPEI,
                ).isoformat(),
            )
        else:
            if visual_pause:
                return "visual checks paused"
            notice = hourly_prompt(home, day, launch["launch"], at)
        return notify_original(
            home, root, launch, notice, morning_marker=morning_marker,
        )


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
    args = parser.parse_args()
    smoke = args.smoke
    os.umask(0o077)
    started = datetime.now(TAIPEI)
    day = started.date().isoformat()
    tab_name = f"trend507-smoke-{day}" if smoke else f"trend507-{day}"
    prefix = f"{started.isoformat(timespec='seconds')} {tab_name}"
    try:
        home = Path.home()
        if smoke:
            result = run(home, day, tab_name, smoke)
        elif args.native_host:
            result = scheduled(home, started)
        elif started.minute == 0 or formal_due(home, started):
            result = native_dispatch(home)
        else:
            result = "outside scheduled slot"
    except DispatchError as error:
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
    print(f"{prefix} {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
