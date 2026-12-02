"""Notify the verified original report session after a trusted upload."""

import argparse
import fcntl
import json
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from daily_lifecycle import atomic_json
from daily_release import SERVICE_ROOT, SPACE_ID

sys.path.insert(0, str(SERVICE_ROOT / "src"))
from trend_v3.paper_authority import (  # noqa: E402
    SESSION_ID,
    handoff_identity,
    native_tab_matches,
    native_terminal,
    original_prompt,
    plan_display,
    plan_displayed_at,
    private_bytes,
    read_json,
    scheduled_launch,
)
from trend_v3.paper_evidence import day as valid_day  # noqa: E402
from trend_v3.paper_evidence import instant
from trend_v3.paper_store import handoff_plan  # noqa: E402

TAIPEI = ZoneInfo("Asia/Taipei")


def original_owner(home, root, launch):
    terminal = launch["terminal"]
    info = native_terminal(home, terminal)
    inventory = subprocess.run(
        [str(home / ".local/bin/herdr-app"), "ls"],
        capture_output=True,
        check=True,
        timeout=5,
    )
    spaces = json.loads(inventory.stdout)["spaces"]
    [space] = [item for item in spaces if item["id"] == SPACE_ID]
    [tab] = [item for item in space["tabs"] if item["id"] == launch["tab"]]
    [pane] = tab["terminals"]
    if (
        launch["space"] != SPACE_ID
        or space["name"] != "trend_v3"
        or space["folder"] != str(root)
        or space["machine"] is not None
        or tab["name"] != launch["name"]
        or pane["terminal"] != terminal
        or not pane.get("pane")
        or not native_tab_matches(info, launch)
        or info.get("address") != terminal
    ):
        raise ValueError("original approval tab is unavailable")
    files = subprocess.run(
        ["/usr/sbin/lsof", "-a", "-p", str(info["foreground"]["pid"]), "-Fn"],
        capture_output=True,
        check=True,
        timeout=5,
    )
    sessions = home / ".codex/sessions"
    paths = {
        Path(line[1:])
        for line in files.stdout.decode().splitlines()
        if line.startswith("n")
        and Path(line[1:]).is_relative_to(sessions)
        and line.endswith(".jsonl")
    }
    [path] = paths
    session = path.stem[-36:]
    if (
        not SESSION_ID.fullmatch(session)
        or launch.get("session") not in (None, session)
        or not original_prompt(home, session, root, launch["launch"], launch["day"])
    ):
        raise ValueError("original approval session is unavailable")
    return session, info


def optional_private(path):
    try:
        return read_json(path)
    except (OSError, ValueError):
        return {}


def delivery_diagnostics(root, launch, session, upload):
    """Return independent operator messages from this report's actual evidence."""
    day = launch["day"]
    evidence = root / "reports/_evidence" / day
    completion = optional_private(evidence / "daily-completion.json")
    result = {}
    owner = tuple(completion.get(key) for key in ("report_date", "launch", "session"))
    if owner == (day, launch["launch"], session):
        acquisition = completion.get("acquisition")
        if isinstance(acquisition, dict):
            board = board_diagnostic(evidence, day, acquisition)
            if board:
                result["board"] = board
    if (
        upload.get("day") == day and upload.get("launch") == launch["launch"]
        and upload.get("uploaded") is False
    ):
        result["sync"] = (
            "日报的 iCloud 上传待确认。请等主机读回同版文件，再确认当前交付路径。"
        )
    return result


def board_diagnostic(evidence, day, acquisition):
    if acquisition.get("method") == "verified_reuse":
        return None
    if acquisition.get("visual_status") == "complete":
        visible_at = instant(acquisition.get("observed_at"))
        cutoff = datetime.fromisoformat(f"{day}T08:30:00").replace(tzinfo=TAIPEI)
        if visible_at is None or visible_at <= cutoff:
            return None
        completed = visible_at.astimezone(TAIPEI)
        label = completed.strftime("%H:%M:%S" if completed.second else "%H:%M")
        if completed.date() != cutoff.date():
            label = f"{completed.date()} {label}"
        return (
            f"金融资产母榜于 {label} 读全，晚于 08:30 日报截至时间。"
            "请按原报告日核对适用数据，符合条件后再作正式修订。"
        )
    proof_path = evidence / "board-acquisition.json"
    try:
        raw = private_bytes(proof_path)
        proof = json.loads(raw)
    except (OSError, ValueError):
        raw, proof = b"", {}
    if (
        isinstance(proof, dict) and proof.get("blocking_kind") == "login_security"
        and sha256(raw).hexdigest() == acquisition.get("proof_sha256")
    ):
        return (
            "微信出现登录或安全验证，08:30 未完整读到金融资产母榜。"
            "请在官方微信手动处理，实际确认页面恢复后再核对。"
        )
    return (
        "08:30 未核实完整金融资产母榜，日报使用了当时可用证据。"
        "请在原日报 tab 核对缺项，取得适用的完整证据后再作正式修订。"
    )


def check_handoff(home, root, launch, upload, verification, authorize, *, wake=True):
    """Record verified display and optionally request the formal plan handoff."""
    if (
        upload.get("uploaded") is not True
        or "basename" not in upload
        or "path" not in upload
    ):
        return
    day, revision = upload["day"], upload["revision"]
    state = home / ".config/trend-animals/daily-state"
    path = state / f"{day}.paper-handoff.json"
    binding = handoff_identity(day, launch["launch"], verification)
    if upload["source_sha256"] != binding["source_sha256"]:
        return
    previous = read_json(path) if path.exists() else {}
    if previous.get("token") != binding["token"]:
        previous = binding | {"status": "pending"}
        atomic_json(path, previous)
    elif previous.get("status") == "displayed":
        return

    stamp = upload["timestamp"]
    try:
        session, info = original_owner(home, root, launch)
        if previous.get("session") not in (None, session):
            return
        scope = {"date": day, "id": session, "owner": launch["tab"]}
        database = root / "reports/_evidence/.paper-entry/state.sqlite3"
        plan, created = handoff_plan(database, scope, verification)
        if plan is not None and created is not None:
            at = plan_displayed_at(
                home,
                root,
                session,
                plan,
                created,
                datetime.fromtimestamp(stamp, UTC),
            )
            if at is not None and authorize():
                atomic_json(
                    path,
                    binding
                    | {
                        "status": "displayed",
                        "session": session,
                        "plan": plan["id"],
                        "displayed_at": at.isoformat(),
                        "display_sha256": sha256(
                            plan_display(plan).encode()
                        ).hexdigest(),
                    },
                )
                return
        if (
            not wake
            or info["status"]["state"] not in ("idle", "done")
            or not authorize()
        ):
            return
        if stamp - previous.get("requested_at", stamp - 120) < 120:
            return
        now_info = native_terminal(home, launch["terminal"])
        if not native_tab_matches(now_info, launch) or any(
            now_info.get(key) != info.get(key)
            for key in ("turn", "foreground", "status", "address")
        ):
            return
        token = binding["token"]
        message = (
            f"Trend V3 host delivery {day} {revision} {token}. "
            "Open the pinned daily report skill's "
            "original-tab handoff section. Verify the latest revision and host "
            f"receipt, then run paper_cli plan --handoff {token}. In this original "
            f"tab start paper_cli scheduled-danger --handoff {token} as a supervised "
            "command for authenticated danger signals and verified right-side "
            "openings with a current instrument temperature of 平 on attributed "
            "simulated stock longs. Then show the exact plan display by itself in a "
            "final reply. Openings and exits based solely on the generic "
            "right-side-end tag still require an explicit original-tab user decision."
        )
        diagnostics = delivery_diagnostics(root, launch, session, upload)
        if diagnostics:
            message += (
                "\n在卡片前紧邻的一条普通中文消息单独说明以下已核实情况，"
                "然后用独立最终回复逐字显示正式计划卡。\n"
                + "\n".join(diagnostics.values())
            )
        with (state / "hourly.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            current = native_terminal(home, launch["terminal"])
            if any(
                current.get(key) != now_info.get(key)
                for key in ("turn", "foreground", "status", "address")
            ) or not native_tab_matches(current, launch):
                return
            atomic_json(
                path,
                binding
                | {
                    "status": "requested",
                    "session": session,
                    "requested_at": stamp,
                },
            )
            subprocess.run(
                [
                    str(home / ".local/bin/hc"),
                    "send",
                    "--json",
                    launch["terminal"],
                    message,
                ],
                capture_output=True,
                check=True,
                timeout=8,
            )
    except (
        KeyError,
        OSError,
        TypeError,
        ValueError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ):
        return


def main():
    parser = argparse.ArgumentParser(
        description="Read original-tab delivery diagnostics.",
    )
    parser.add_argument("--day", required=True)
    args = parser.parse_args()
    if not valid_day(args.day):
        parser.error("invalid report day")
    home = Path.home()
    root = home / ".local/share/trend-animals"
    try:
        launch = scheduled_launch(home, root, args.day)
        session, _ = original_owner(home, root, launch)
        state = home / ".config/trend-animals/daily-state"
        upload = optional_private(state / f"{args.day}.upload.json")
        print(json.dumps(delivery_diagnostics(root, launch, session, upload),
                         ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        print("Original report diagnostics are unavailable.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
