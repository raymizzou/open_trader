#!/opt/homebrew/opt/python@3.12/libexec/bin/python3
"""Dispatch the Trend V3 report to the existing local trend_v3 Herdr space."""

import argparse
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
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from daily_lifecycle import cleanup_old_tabs, record_launch
from daily_release import PIN, SERVICE_ROOT, SPACE_ID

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


def hourly_state(root):
    return root / "reports/_evidence/.hourly-visual.json"


def hourly_command(root, day, launch, at):
    skill = SERVICE_ROOT / ".agents/skills/trend-v3-daily-report/hourly_visual.py"
    command = [
        sys.executable, str(skill),
        "--state", str(hourly_state(root)), "--day", day, "--launch", launch,
        "--slot", at.isoformat(timespec="minutes"),
    ]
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
        "T−1 日 16:00–23:59 只允许规划，不运行 scheduled-danger 或执行命令。"
        "从 T 日 00:00 起按同版 Skill 等独立执行交接。"
        "开仓须 T 日原 tab 新确认与有效市场窗口，旧回复不可跨日授权。"
    )


def pinned_daily_sop(sop):
    if not sop.is_file():
        return False
    text = sop.read_text()
    paths = re.findall(r"skill-releases/([0-9a-f]{40})/", text)
    aliases = re.findall(
        r'(?:\breport_sha\s*=\s*"?|\bopen_trader@)([0-9a-f]{40})\b', text,
    )
    return bool(paths) and set(paths + aliases) == {PIN}


def dispatch(home, root, day, tab_name, attempted, smoke, *, observation_at=None):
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
        prompt = hourly_prompt(home, day, launch, observation_at, opening=True)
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
    pending = (
        "hourly observation pending" if observation_at else "report generation pending"
    )
    return f"tab created; terminal={terminals[0]} ({pending})"


def run(home, day, tab_name, smoke, *, observation_at=None):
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
            observation_at=observation_at,
        )


def notify_original(home, root, launch, notice):
    from daily_handoff import original_owner

    from trend_v3.paper_authority import native_tab_matches, native_terminal

    app = home / ".local/bin/herdr-app"
    terminal = launch["terminal"]
    _, info = original_owner(home, root, launch)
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
    try:
        reply = herdr(
            home / ".local/bin/hc", "scheduled notice", "send", "--json",
            *guards, terminal, notice,
        )
    except HerdrNotExecuted:
        return "notice was not sent"
    except DispatchError:
        return "notice outcome unknown; slot reserved"
    if reply.get("started") is not True:
        return "notice acceptance unverified; slot reserved"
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
    result = subprocess.run(
        ["/bin/ps", "-axo", "pid=,ppid=,args="],
        capture_output=True, check=True, timeout=5,
    )
    parents, commands = {}, {}
    for row in result.stdout.decode().splitlines():
        pid, parent, command = row.split(None, 2)
        parents[int(pid)] = int(parent)
        commands[int(pid)] = command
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
                return launch.get("session")
            raise DispatchError(
                "original terminal closure could not be verified",
            ) from None
        if (
            not isinstance(info, dict) or info.get("state") != "finished"
            or info.get("address") != terminal
        ):
            raise DispatchError("original terminal is not confirmed closed")
        return launch.get("session")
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
        return launch.get("session")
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
    return session


def replacement_tab(app, home, name, *, old_id):
    space = verified_space(read_inventory(app), home)
    tabs = [tab for tab in space["tabs"] if tab["name"] == name]
    if len(tabs) != 1 or tabs[0]["id"] == old_id:
        raise DispatchError("unique new tab readback is unverified")
    return space, tabs[0]


def write_exclusive(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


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

    renamed = old | {"name": f"{old['name']}-replacing-{old['launch'][:8]}"}
    try:
        same_session = replacement_owner(home, root, renamed, closing_tab) == session
    except (
        DispatchError, OSError, ValueError, KeyError, TypeError,
        subprocess.SubprocessError,
    ):
        same_session = False

    fresh = verify_replacement_tab(app, home, new, old_id, before_close)
    if not any(tab["id"] == old_id for tab in fresh["tabs"]):
        return True
    if len(fresh["tabs"]) < 2:
        raise DispatchError(before_close)
    if not same_session:
        return False
    try:
        herdr(
            app, "Herdr old tab close", "do", "tab.close",
            json.dumps({"id": old_id, "confirmed": True}),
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


def verify_original_before_commit(app, home, root, old, new, old_id, session):
    from trend_v3.paper_store import day_replacement_blocker

    space = verify_replacement_tab(
        app, home, new, old_id, "replacement Codex session is unverified",
    )
    tab = next((item for item in space["tabs"] if item["id"] == old_id), None)
    original = old | {"name": f"{old['name']}-replacing-{old['launch'][:8]}"}
    if tab is None:
        original["session"] = session
    if replacement_owner(home, root, original, tab) != session:
        raise DispatchError("original session changed before ownership transfer")
    state = home / ".config/trend-animals/daily-state"
    require_known_handoff(state, old["day"], old["launch"])
    if blocker := day_replacement_blocker(
        root / "reports/_evidence/.paper-entry/state.sqlite3", old["day"],
    ):
        raise DispatchError(f"paper state blocks tab replacement: {blocker}")


def commit_replacement(home, root, day, app, intent_path, intent):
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
    if (
        history is not None and history["launch"] == new["launch"]
        and old["launch"] not in history.get("prior_launches", ())
    ):
        raise DispatchError("replacement delivery history chain is unverified")

    if current == old:
        verify_original_before_commit(
            app, home, root, old, new, old_id, intent["old_session"],
        )
    try:
        saved = read_json(archive)
    except FileNotFoundError:
        if current == old:
            write_exclusive(archive, receipt.read_bytes())
        else:
            reserve_slot(archive, old)
    else:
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
    if not close_replaced_tab(app, home, root, old, new, old_id, intent["old_session"]):
        return result + "; inspect and close the old tab manually"
    intent_path.unlink()
    sync_directory(state)
    return result


def resume_replacement(home, root, day, app, intent_path):
    from daily_handoff import original_owner
    from daily_sync import native_launch_id

    from trend_v3.paper_authority import SESSION_ID, read_json

    message = "interrupted replacement cannot be safely resumed; inspect tabs and state"
    try:
        intent = read_json(intent_path)
        old, new = intent["old"], intent["new"]
        old_id = intent["old_tab_id"]
        old_session = intent["old_session"]
        if (
            not native_launch_id(old["launch"]) or not native_launch_id(new["launch"])
            or old["launch"] == new["launch"]
            or intent["old_prefix"] != old["launch"][:8]
            or old_id not in (None, old["tab"])
            or new["tab"] == old["tab"] or intent["new_tab_id"] != new["tab"]
            or new["terminal"] == old["terminal"]
            or not SESSION_ID.fullmatch(new["session"])
            or old_session is not None and not SESSION_ID.fullmatch(old_session)
            or any(
                (launch["day"], launch["name"], launch["root"], launch["home"])
                != (day, f"trend507-{day}", str(root), str(home))
                for launch in (old, new)
            )
        ):
            raise ValueError
        chain = new["prior_launches"]
        if (
            chain[:-1] != old.get("prior_launches", [])
            or any(chain[-1][key] != value for key, value in {
                "launch": old["launch"], "tab": old["tab"],
                "terminal": old["terminal"], "session": old_session,
            }.items())
        ):
            raise ValueError
        verify_replacement_tab(app, home, new, old_id, message)
        original_owner(home, root, new)
    except (
        DispatchError, OSError, ValueError, KeyError, TypeError, IndexError,
        subprocess.SubprocessError,
    ):
        raise DispatchError(message) from None
    return commit_replacement(home, root, day, app, intent_path, intent)


def replacement_launch(home, root, day, at, app, space, old, tab, session):
    from trend_v3.paper_authority import native_terminal

    state = home / ".config/trend-animals/daily-state"
    name = old["name"]
    prefix = old["launch"][:8]
    marker = root / ".dispatch" / f"{name}.attempted"
    archived_marker = marker.with_suffix(f".attempted.replaced-{prefix}")
    archive = state / f"{day}.launch.replaced-{prefix}.json"
    if archived_marker.exists() or archive.exists():
        raise DispatchError("earlier replacement outcome is unresolved")

    launch = uuid.uuid4().hex
    slot = at.replace(minute=0, second=0, microsecond=0)
    old_id = tab["id"] if tab else None
    payload = {
        "name": name, "space": space["id"], "focus": False, "folder": str(root),
        "argv": [
            str(home / ".local/bin/codex"), "--no-daemon", "--model", "gpt-6.2-sol",
            "-c", 'model_reasoning_effort="high"', "-c", 'service_tier="default"',
            "--yolo", "--cd", str(root),
            hourly_prompt(home, day, launch, slot, opening=True),
        ],
    }

    def rename(value):
        herdr(
            app, "Herdr old tab rename", "do", "tab.rename",
            json.dumps({"id": old_id, "name": value}),
        )

    if tab:
        rename(f"{name}-replacing-{prefix}")
    saved_marker = marker.exists()
    if saved_marker:
        marker.rename(archived_marker)
    write_exclusive(marker, (at.isoformat() + "\n").encode())
    try:
        herdr(
            app, "Herdr replacement tab creation", "do", "tab.new", json.dumps(payload),
        )
    except HerdrNotExecuted:
        marker.unlink()
        if saved_marker:
            archived_marker.rename(marker)
        if tab:
            rename(name)
        raise
    except DispatchError as error:
        raise DispatchError(f"{error}; replacement outcome unknown") from None

    _, new_tab = replacement_tab(app, home, name, old_id=old_id)
    if len(new_tab["terminals"]) != 1 or not new_tab["terminals"][0].get("pane"):
        raise DispatchError("replacement pane readback is unverified")
    terminal = new_tab["terminals"][0]["terminal"]
    info = native_terminal(home, terminal)
    chain = [*old.get("prior_launches", ()), {
        "launch": old["launch"], "tab": old["tab"], "terminal": old["terminal"],
        "session": session, "replaced_at": at.isoformat(),
    }]
    new = old | {
        "launch": launch, "tab": new_tab["id"], "terminal": terminal,
        "created_ms": info.get("created_ms"), "argv": info.get("argv"),
        "session": None, "prior_launches": chain,
    }
    if (
        terminal == old["terminal"] or info.get("address") != terminal
        or type(new["created_ms"]) is not int
        or not isinstance(new["argv"], list)
        or new["argv"][-len(payload["argv"]):] != payload["argv"]
        or info.get("state") != "live" or info.get("cwd") != str(root)
        or (info.get("labels") or {}).get("herdr.tab") != new_tab["id"]
        or (info.get("labels") or {}).get("herdr.space") != space["id"]
    ):
        raise DispatchError("replacement terminal identity is unverified")
    new["session"] = wait_for_replacement_owner(home, root, new)
    intent_path = state / f"{day}.replace-intent.json"
    intent = {
        "old": old, "new": new, "old_tab_id": old_id, "new_tab_id": new["tab"],
        "old_session": session, "old_prefix": prefix,
    }
    reserve_slot(intent_path, intent)
    return commit_replacement(home, root, day, app, intent_path, intent)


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


def take_replacement_paper_locks(stack, root, day):
    from trend_v3.paper_store import day_owner_lock

    try:
        stack.enter_context(day_owner_lock(root, day, exclusive=True))
    except BlockingIOError:
        raise DispatchError(f"replacement lock is busy: day-owner-{day}.lock") from None
    paper = root / "reports/_evidence/.paper-entry"
    for lock in sorted(paper.glob("scheduled-danger-*.lock")):
        fd = os.open(lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        stream = stack.enter_context(os.fdopen(fd, "rb"))
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise DispatchError("scheduled danger lock is unverified")
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DispatchError("scheduled danger exit is currently running") from None
    return paper


def replace_tab(home, root, day, now):
    from trend_v3.paper_store import day_replacement_blocker

    at = now.astimezone(TAIPEI)
    if day != active_report_day(at):
        raise DispatchError("replacement requires the active Taipei report date")
    name = f"trend507-{day}"
    app = home / ".local/bin/herdr-app"
    state = home / ".config/trend-animals/daily-state"
    locks = (
        root / ".dispatch" / f"{name}.lock",
        state / "hourly.lock",
        state / f"{day}.sync.lock",
    )
    try:
        replacement_preflight(home, root, state, day)
        with ExitStack() as stack:
            for lock in locks:
                stream = stack.enter_context(lock.open("a"))
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise DispatchError(
                        f"replacement lock is busy: {lock.name}",
                    ) from None
            old = replacement_preflight(home, root, state, day)
            # Starting Herdr here could mutate its state before the safety checks.
            inventory = read_inventory(app)
            space = verified_space(inventory, home)
            intent_path = state / f"{day}.replace-intent.json"
            if os.path.lexists(intent_path):
                take_replacement_paper_locks(stack, root, day)
                return resume_replacement(home, root, day, app, intent_path)
            if old["space"] != space["id"]:
                raise DispatchError("original launch space is unverified")
            matches = [tab for tab in space["tabs"] if tab["id"] == old["tab"]]
            if len(matches) > 1 or any(
                tab["name"] == name and (item["id"], tab["id"]) != (
                    space["id"], old["tab"],
                )
                for item in inventory["spaces"] for tab in item["tabs"]
            ):
                raise DispatchError("another same-day tab already exists")
            tab = matches[0] if matches else None
            replacement_history(home, state, day, old["launch"])
            require_known_handoff(state, day, old["launch"])
            if not (root / "reports/_evidence/.paper-entry").exists():
                replacement_owner(home, root, old, tab)
            paper = take_replacement_paper_locks(stack, root, day)
            session = replacement_owner(home, root, old, tab)
            if blocker := day_replacement_blocker(paper / "state.sqlite3", day):
                raise DispatchError(f"paper state blocks tab replacement: {blocker}")
            return replacement_launch(
                home, root, day, at, app, space, old, tab, session,
            )
    except (
        OSError, ValueError, KeyError, TypeError, sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        raise DispatchError(
            f"replacement could not verify local state ({type(error).__name__})"
        ) from None


def scheduled(home, now):
    at = now.astimezone(TAIPEI)
    if at.minute:
        return "outside scheduled slot"
    from trend_v3.paper_authority import read_json, scheduled_launch

    day = active_report_day(at)
    root = home / ".local/share/trend-animals"
    state = home / ".config/trend-animals/daily-state"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / "hourly.lock").open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "slot already in progress"
        slot = at.isoformat(timespec="minutes")
        marker = state / "scheduled-slot.json"
        if marker.exists() and read_json(marker)["slot"] >= slot:
            return "slot already handled"
        reserve_slot(marker, {"slot": slot})
        if at.hour == 16:
            return run(home, day, f"trend507-{day}", False, observation_at=at)

        try:
            if read_json(hourly_state(root)).get("login_blocked") is True:
                return "visual checks paused"
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            return "visual checks paused"
        try:
            launch = scheduled_launch(home, root, day)
        except FileNotFoundError:
            # Dispatch verifies inventory and prior attempts before creating a tab.
            return run(home, day, f"trend507-{day}", False, observation_at=at)
        notice = hourly_prompt(home, day, launch["launch"], at)
        return notify_original(home, root, launch, notice)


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
    parser.add_argument("--day")
    args = parser.parse_args()
    if args.replace_tab and (args.smoke or args.native_host):
        parser.error("--replace-tab cannot be combined with --smoke or --native-host")
    if args.day is not None and not args.replace_tab:
        parser.error("--day requires --replace-tab")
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
