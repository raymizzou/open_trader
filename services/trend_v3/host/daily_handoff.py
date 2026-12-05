"""Notify the verified original report session after a trusted upload."""

import argparse
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from daily_lifecycle import atomic_json
from daily_release import SERVICE_ROOT, SPACE_ID
from daily_sync import directory

sys.path.insert(0, str(SERVICE_ROOT / "src"))
from trend_v3.paper_authority import (  # noqa: E402
    REVISION,
    SESSION_ID,
    handoff_identity,
    message_text,
    native_tab_matches,
    native_terminal,
    original_prompt,
    plan_display,
    plan_displayed_at,
    private_bytes,
    read_json,
    require_private_dir,
    scheduled_launch,
    session_records,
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


def delivery_diagnostics(root, launch, session, upload, verification=None):
    """Return independent operator messages from this report's actual evidence."""
    day = launch["day"]
    evidence = root / "reports/_evidence" / day
    completion = optional_private(evidence / "daily-completion.json")
    result = {}
    owner = tuple(completion.get(key) for key in ("report_date", "launch", "session"))
    if owner == (day, launch["launch"], session):
        acquisition = completion.get("acquisition")
        if isinstance(acquisition, dict):
            if verification is None:
                revision = upload.get("revision")
                if isinstance(revision, str) and REVISION.fullmatch(revision):
                    verification = optional_private(
                        evidence / revision / "report-verification.json",
                    )
            cutoff = instant((verification or {}).get("cutoff"))
            board = board_diagnostic(evidence, day, acquisition, cutoff)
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


def observation_label(at, day):
    local = at.astimezone(TAIPEI)
    precision = "auto" if local.second or local.microsecond else "minutes"
    label = local.time().isoformat(timespec=precision)
    return label if local.date().isoformat() == day else f"{local.date()} {label}"


def board_diagnostic(evidence, day, acquisition, cutoff=None):
    if acquisition.get("method") == "verified_reuse":
        return None
    if acquisition.get("visual_status") == "complete":
        visible_at = instant(acquisition.get("observed_at"))
        if cutoff is None or visible_at is None or visible_at <= cutoff:
            return None
        label = observation_label(visible_at, day)
        cutoff_label = observation_label(cutoff, day)
        return (
            f"金融资产母榜于 {label} 读全，晚于本版截至时间（{cutoff_label}）。"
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
            "微信出现登录或安全验证，本轮未完整读到金融资产母榜。"
            "请在官方微信手动处理，实际确认页面恢复后再核对。"
        )
    return (
        "本轮未核实完整金融资产母榜，日报使用了当时可用证据。"
        "请在原日报 tab 核对缺项，取得适用的完整证据后再作正式修订。"
    )


def read_send_journal(path):
    try:
        return read_json(path)
    except FileNotFoundError:
        return {}


def verified_send(record, binding, session, phase):
    """Check the host send identity before using its digest or time."""
    if (
        not isinstance(record, dict)
        or any(record.get(key) != value for key, value in binding.items())
        or record.get("session") != session
        or record.get("phase") != phase
        or record.get("request_outcome") not in ("sent", "unknown", "not_sent")
        or not isinstance(record.get("message_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", record["message_sha256"])
    ):
        return {}
    requested_at = record.get("requested_at")
    completed_at = record.get("completed_at", requested_at)
    if (
        type(requested_at) not in (float, int)
        or type(completed_at) not in (float, int)
        or completed_at < requested_at
    ):
        return {}
    try:
        datetime.fromtimestamp(requested_at, UTC)
        datetime.fromtimestamp(completed_at, UTC)
    except (OSError, ValueError, OverflowError):
        return {}
    return record


def transcript_handoffs(
    home, root, session, binding, midnight, checked_at, attempt=None,
):
    """Correlate the first exact delivery within the host send window."""
    token = binding["token"]
    header = f"Trend V3 host delivery {binding['day']} {binding['revision']} {token}. "
    execution_command = f"paper_cli scheduled-danger --handoff {token}"
    needs_notice = False
    execution_at = None
    attempt_start = attempt_end = None
    if attempt and attempt.get("request_outcome") in ("sent", "unknown"):
        requested_at = attempt["requested_at"]
        completed_at = max(requested_at, attempt.get("completed_at", requested_at))
        attempt_start = max(midnight, datetime.fromtimestamp(requested_at, UTC))
        attempt_end = min(
            checked_at,
            datetime.fromtimestamp(completed_at, UTC) + timedelta(seconds=10),
        )
    for record in session_records(home, session, root):
        if record.get("type") != "response_item":
            continue
        at = instant(record.get("timestamp"))
        message = message_text(record.get("payload", {}), "user")
        if (
            at is None or at > checked_at
            or not message or not message.startswith(header)
        ):
            continue
        if message.removeprefix(header).startswith("planning-only."):
            needs_notice = True
        elif midnight <= at and execution_command in message:
            needs_notice = True
            if (
                attempt_start is not None and attempt_start <= at <= attempt_end
                and (execution_at is None or at < execution_at)
                and sha256(message.encode()).hexdigest() == attempt["message_sha256"]
            ):
                execution_at = at
    return needs_notice, execution_at


def execution_display_from(previous, created, notice_at):
    """Require a display at or after the verified execution request."""
    if previous.get("status") != "requested":
        return None if previous.get("needs_notice") else created
    requested_at = previous.get("requested_at")
    if requested_at is None or previous.get("request_outcome") == "not_sent":
        return None
    return max(created, datetime.fromtimestamp(requested_at, UTC), notice_at or created)


def check_handoff(
    home, root, launch, upload, verification, authorize, *,
    wake=True, phase="execution", clock=None,
):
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
    journal_path = state / f"{day}.paper-handoff-sends.json"
    binding = handoff_identity(day, launch["launch"], verification)
    if upload["source_sha256"] != binding["source_sha256"]:
        return
    read_time = clock or (lambda: upload["timestamp"])
    try:
        require_private_dir(state)
        try:
            previous = read_json(path)
        except FileNotFoundError:
            previous = {}
        if any(previous.get(key) != value for key, value in binding.items()):
            previous = binding | {"status": "pending", "phase": phase}
            atomic_json(path, previous)
        elif previous.get("phase", "execution") == "execution" and phase == "planning":
            return  # A clock rollback cannot re-open the completed planning phase.
        elif previous.get("phase", "execution") != phase:
            previous = binding | {
                "status": "pending", "phase": phase, "needs_notice": True,
            }
            atomic_json(path, previous)
        elif previous.get("status") == "displayed":
            return

        token = binding["token"]
        journal = read_send_journal(journal_path)
        checked_at = datetime.fromtimestamp(read_time(), UTC)
        session, info = original_owner(home, root, launch)
        if previous.get("session") not in (None, session):
            return
        recorded = verified_send(
            journal.get(f"{token}:{phase}"), binding, session, phase,
        )
        status = previous.get("status")
        reconciled = recorded and (
            status == "pending"
            or (
                status == "requested"
                and (
                    recorded["requested_at"] > previous.get("requested_at", 0)
                    or (
                        recorded["requested_at"] == previous.get("requested_at")
                        and recorded["message_sha256"] == previous.get("message_sha256")
                        and previous.get("request_outcome") == "unknown"
                        and recorded["request_outcome"] in ("sent", "not_sent")
                    )
                )
            )
        )
        if reconciled:
            previous.pop("completed_at", None)
            previous = previous | recorded | {"status": "requested"}
            atomic_json(path, previous)

        if phase == "execution":
            midnight = datetime.fromisoformat(day).replace(tzinfo=TAIPEI)
            cutoff = instant(verification.get("cutoff"))
            planning = verified_send(
                journal.get(f"{token}:planning"), binding, session, "planning",
            )
            send = verified_send(previous, binding, session, phase) or recorded
            strict_display, notice_at = transcript_handoffs(
                home, root, session, binding, midnight, checked_at, send,
            )
            needs_notice = (
                previous.get("needs_notice") or strict_display
                or planning.get("request_outcome") in ("sent", "unknown")
                or (cutoff is not None and cutoff < midnight)
            )
            if (
                (
                    status == "pending"
                    or reconciled
                    or previous.get("request_outcome") == "not_sent"
                )
                and needs_notice and not previous.get("needs_notice")
            ):
                previous = previous | {"needs_notice": True}
                atomic_json(path, previous)
        scope = {"date": day, "id": session, "owner": launch["tab"]}
        database = root / "reports/_evidence/.paper-entry/state.sqlite3"
        plan, created = handoff_plan(database, scope, verification)
        if plan is not None and created is not None:
            display_from = created
            if phase == "execution":
                if (
                    previous.get("status") == "pending"
                    and created < midnight
                    and not previous.get("needs_notice")
                ):
                    previous = previous | {"needs_notice": True}
                    atomic_json(path, previous)
                display_from = execution_display_from(previous, created, notice_at)
            elif previous.get("request_outcome") == "not_sent":
                display_from = None
            at = (
                plan_displayed_at(home, root, session, plan, display_from, checked_at)
                if display_from is not None else None
            )
            if at is not None and authorize():
                atomic_json(
                    path,
                    binding
                    | {
                        "status": "displayed",
                        "phase": phase,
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
            (not wake and not previous.get("needs_notice"))
            # Adopting a confirmed send is itself the recovery action for this scan.
            or (reconciled and previous.get("request_outcome") == "sent")
            or (
                previous.get("status") == "requested"
                and (
                    previous.get("request_outcome") == "unknown"
                    or (
                        phase == "planning"
                        and previous.get("request_outcome") != "not_sent"
                    )
                )
            )
            or info["status"]["state"] not in ("idle", "done")
            or not authorize()
        ):
            return
        now_info = native_terminal(home, launch["terminal"])
        if not native_tab_matches(now_info, launch) or any(
            now_info.get(key) != info.get(key)
            for key in ("turn", "foreground", "status", "address")
        ):
            return
        message = (
            f"Trend V3 host delivery {day} {revision} {token}. "
            "Open the pinned daily report skill's "
            "original-tab handoff section. Verify the latest revision and host "
            f"receipt, then run paper_cli plan --handoff {token}. In this original "
            f"tab start paper_cli scheduled-danger --handoff {token} as a supervised "
            "command for authenticated danger signals, a current instrument "
            "temperature of 平, "
            "or an explicit right-side-end on attributed simulated stock longs. "
            "Then show the exact plan display by itself in a "
            "final reply. Openings still require an explicit original-tab "
            "user decision."
        )
        if phase == "planning":
            message = (
                f"Trend V3 host delivery {day} {revision} {token}. planning-only. "
                "Open the pinned daily report skill's original-tab handoff section. "
                "Verify the latest revision and host receipt, then run "
                f"paper_cli --report-date {day} plan --handoff {token}. "
                "Show the exact plan display by itself in a final reply. "
                "This notice permits generation and display only. No execution "
                "command is authorized by this evening notice or an old reply. "
                "Wait for the report day's fresh original-tab decision and the "
                "supported market window."
            )
        diagnostics = delivery_diagnostics(root, launch, session, upload, verification)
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
            send_at = read_time()
            requested_at = previous.get("requested_at")
            if requested_at is not None and send_at - requested_at < 120:
                return
            send_key = f"{token}:{phase}"
            send = binding | {
                "phase": phase, "session": session,
                "requested_at": send_at, "request_outcome": "unknown",
                "message_sha256": sha256(message.encode()).hexdigest(),
            }
            intent = {"status": "requested"}
            if previous.get("needs_notice"):
                intent["needs_notice"] = True

            def save_send(outcome):
                record = send | {"request_outcome": outcome}
                if outcome == "sent":
                    record["completed_at"] = max(send_at, read_time())
                journal[send_key] = record
                # A missing receipt must leave the independent intent recoverable.
                with directory(state) as fd:
                    atomic_json(journal_path, journal)
                    os.fsync(fd)
                    atomic_json(path, intent | journal[send_key])
                    os.fsync(fd)

            save_send("unknown")
            try:
                subprocess.run(
                    [
                        str(home / ".local/bin/hc"), "send", "--json",
                        launch["terminal"], message,
                    ],
                    capture_output=True, check=True, timeout=8,
                )
            except FileNotFoundError:
                save_send("not_sent")
            except (OSError, subprocess.SubprocessError):
                # A lost result is not evidence that the send failed.
                return
            else:
                save_send("sent")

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
