"""Notify the verified original report session after a trusted upload."""

import argparse
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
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
from trend_v3.paper_evidence import instant  # noqa: E402
from trend_v3.paper_store import handoff_plan, handoff_plan_conflict  # noqa: E402

TAIPEI = ZoneInfo("Asia/Taipei")
SENT_BACKOFF_SECONDS = (120, 300)
MAX_SENT_ATTEMPTS = 3
BLOCK_SETTLE_SECONDS = 120
UNSENT_BACKOFF_SECONDS = (120, 300, 600)
MAX_UNSENT_ATTEMPTS = 4
RECOVERABLE_BLOCKS = (
    "undisplayed_after_max_attempts", "send_unavailable_after_max_attempts",
)
BLOCKED_REMINDERS = {
    "undisplayed_after_max_attempts": (
        "多次请求后仍未核实模拟盘计划卡。请在本页人工检查当前日报和计划卡。"
    ),
    "plan_owner_conflict": (
        "当前日报的模拟盘计划仍归属其他会话。请人工核对计划归属后再处理交接。"
    ),
    "corrupt_paper_plan": (
        "当前日报的模拟盘计划记录无法核验。请人工核对计划后再处理交接。"
    ),
}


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


def attempt_completed_at(record):
    """Validate the host clock bounds and use the start when completion is absent."""
    requested_at = record.get("requested_at")
    completed_at = record.get("completed_at", requested_at)
    if (
        type(requested_at) not in (float, int)
        or type(completed_at) not in (float, int)
        or completed_at < requested_at
    ):
        return None
    try:
        return max(
            datetime.fromtimestamp(requested_at, UTC),
            datetime.fromtimestamp(completed_at, UTC),
        )
    except (OSError, ValueError, OverflowError):
        return None


def verified_send(record, binding, session, phase):
    """Check the host send identity before using its digest or time."""
    if (
        not isinstance(record, dict)
        or any(record.get(key) != value for key, value in binding.items())
        or record.get("session") != session
        or record.get("phase") != phase
        or record.get("request_outcome") not in ("sent", "unknown", "not_sent")
        or any(
            key in record and (type(record[key]) is not int or record[key] < 0)
            for key in ("sent_attempts", "unsent_attempts")
        )
        or (
            "blocked_reason" in record and record["blocked_reason"] not in (
                "undisplayed_after_max_attempts", "send_unavailable_after_max_attempts",
                "plan_owner_conflict",
                "corrupt_paper_plan",
            )
        )
        or (
            "alert_outcome" in record and record["alert_outcome"] not in (
                "pending", "unknown", "sent", "not_sent",
            )
        )
        or (record.get("status") == "blocked" and not record.get("blocked_reason"))
    ):
        return {}
    if (
        record.get("status") == "blocked"
        and record.get("blocked_reason") in (
            "plan_owner_conflict", "corrupt_paper_plan",
        )
        and record["request_outcome"] == "not_sent"
        and "requested_at" not in record
    ):
        if attempt_completed_at({"requested_at": record.get("blocked_at")}) is None:
            return {}
    elif (
        not isinstance(record.get("message_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", record["message_sha256"])
        or attempt_completed_at(record) is None
    ):
        return {}
    return record


def transcript_handoffs(home, root, session, binding, midnight, checked_at):
    """Require a fresh notice when the pending handoff has a transcript marker."""
    token = binding["token"]
    header = f"Trend V3 host delivery {binding['day']} {binding['revision']} {token}. "
    execution_command = f"paper_cli scheduled-danger --handoff {token}"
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
            return True
        if midnight <= at and (
            f"plan --handoff {token}" in message or execution_command in message
        ):
            return True
    return False


def execution_display_from(previous, created):
    """Use the host's clock to determine when a card can answer the notice."""
    if previous.get("status") == "blocked":
        if "completed_at" not in previous:
            return created
        completed_at = attempt_completed_at(previous)
        return max(created, completed_at) if completed_at is not None else None
    if previous.get("status") != "requested":
        return None if previous.get("needs_notice") else created
    if previous.get("request_outcome") == "not_sent":
        return None
    completed_at = attempt_completed_at(previous)
    return max(created, completed_at) if completed_at is not None else None


def send_counts(record):
    outcome = record.get("request_outcome")
    return {
        "sent_attempts": record.get("sent_attempts", int(outcome == "sent")),
        "unsent_attempts": record.get("unsent_attempts", int(outcome == "not_sent")),
    }


def retry_policy(record, counts, now):
    outcome = record.get("request_outcome")
    if outcome == "sent":
        attempts = counts["sent_attempts"]
        if attempts >= MAX_SENT_ATTEMPTS:
            reason = "undisplayed_after_max_attempts"
            delay = BLOCK_SETTLE_SECONDS
        else:
            reason = None
            delay = SENT_BACKOFF_SECONDS[max(0, attempts - 1)]
    elif outcome == "not_sent":
        attempts = counts["unsent_attempts"]
        if attempts >= MAX_UNSENT_ATTEMPTS:
            return False, "send_unavailable_after_max_attempts"
        reason = None
        delay = UNSENT_BACKOFF_SECONDS[max(0, attempts - 1)]
    else:
        return outcome is None, None
    if now - record["requested_at"] < delay:
        return False, None
    return reason is None, reason


def save_handoff_record(path, journal_path, journal, key, record, *, notice=None):
    journal[key] = record
    # The journal commits first so a missing notice cannot replay a send.
    with directory(path.parent) as fd:
        atomic_json(journal_path, journal)
        os.fsync(fd)
        atomic_json(path, record if notice is None else notice)
        os.fsync(fd)


def send_native_notice(home, terminal, message):
    try:
        subprocess.run(
            [
                str(home / ".local/bin/hc"), "send", "--json", terminal, message,
            ],
            capture_output=True, check=True, timeout=8,
        )
    except FileNotFoundError:
        return "not_sent"
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return "sent"


def alert_blocked(home, terminal, previous, now, save):
    reminder = BLOCKED_REMINDERS.get(previous.get("blocked_reason"))
    if not reminder or previous.get("alert_outcome") != "pending":
        return
    intent = previous | {"alert_outcome": "unknown", "alert_requested_at": now}
    save(intent)
    outcome = send_native_notice(home, terminal, reminder)
    if outcome != "unknown":
        save(intent | {"alert_outcome": outcome})


def save_displayed_handoff(path, journal_path, journal, key, notice, authorize):
    if key not in journal:
        atomic_json(path, notice)
        return
    with (path.parent / "hourly.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        saved = read_send_journal(journal_path)
        entry = saved.get(key)
        if not isinstance(entry, dict) or entry != journal[key] or not authorize():
            return
        discarded = {"blocked_reason", "blocked_at"}
        if entry.get("alert_outcome") == "unknown":
            notice = notice | {
                "alert_outcome": "unknown",
                "alert_requested_at": entry.get("alert_requested_at"),
            }
        else:
            discarded.update(("alert_requested_at", "alert_outcome"))
        recovered = {
            field: value for field, value in entry.items() if field not in discarded
        } | notice
        save_handoff_record(path, journal_path, saved, key, recovered, notice=notice)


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
        deferred_pending = False
        was_suppressed = previous == binding | {
            "status": "suppressed", "phase": phase,
        }
        if any(previous.get(key) != value for key, value in binding.items()):
            previous = binding | {"status": "pending", "phase": phase}
            deferred_pending = not wake
        elif previous.get("phase", "execution") == "execution" and phase == "planning":
            return  # A clock rollback cannot re-open the completed planning phase.
        elif previous.get("phase", "execution") != phase:
            previous = binding | {
                "status": "pending", "phase": phase, "needs_notice": True,
            }
            atomic_json(path, previous)
        elif was_suppressed:
            previous = binding | {"status": "pending", "phase": phase}
            deferred_pending = not wake

        if (
            wake and previous.get("status") == "pending"
            and previous.get("request_outcome") is None
            and not previous.get("needs_notice")
        ):
            # A later scan must retain this wake even if evidence is unavailable.
            # This scan can still recognize a plan already displayed by its owner.
            atomic_json(path, previous | {"needs_notice": True})

        token = binding["token"]
        send_key = f"{token}:{phase}"
        evidence_errors = (
            KeyError, OSError, TypeError, ValueError, sqlite3.Error,
            subprocess.SubprocessError,
        )
        try:
            journal = read_send_journal(journal_path)
            session, info = original_owner(home, root, launch)
            idle = info["status"]["state"] in ("idle", "done")
            scope = {"date": day, "id": session, "owner": launch["tab"]}
            scope["prior_owners"] = tuple(
                (item["tab"], item.get("session"))
                for item in launch.get("prior_launches", ())
            )
            database = root / "reports/_evidence/.paper-entry/state.sqlite3"
            plan_conflict = handoff_plan_conflict(database, scope)
        except evidence_errors:
            if deferred_pending:
                atomic_json(path, previous)
            raise
        checked_at = datetime.fromtimestamp(read_time(), UTC)
        if previous.get("session") not in (None, session):
            return
        displayed = previous.get("status") == "displayed"
        if displayed and plan_conflict is None:
            return
        saved_record = journal.get(send_key, {})
        recorded = verified_send(saved_record, binding, session, phase)
        if not recorded and isinstance(saved_record, dict) and (
            saved_record.get("request_outcome") == "unknown"
            or saved_record.get("status") == "blocked"
        ):
            if deferred_pending:
                atomic_json(path, previous)
            return
        status = previous.get("status")
        reconciled = recorded and (
            recorded.get("status") == "blocked"
            or status == "pending"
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
            previous = previous | recorded | {
                "status": recorded.get("status", "requested"),
            }
            if recorded["request_outcome"] in ("sent", "not_sent"):
                previous.pop("needs_notice", None)
            atomic_json(path, previous)

        if phase == "execution":
            midnight = datetime.fromisoformat(day).replace(tzinfo=TAIPEI)
            cutoff = instant(verification.get("cutoff"))
            planning = verified_send(
                journal.get(f"{token}:planning"), binding, session, "planning",
            )
            needs_notice = (
                previous.get("needs_notice")
                or planning.get("request_outcome") in ("sent", "unknown")
                or (cutoff is not None and cutoff < midnight)
                or (
                    previous.get("status") == "pending"
                    and transcript_handoffs(
                        home, root, session, binding, midnight, checked_at,
                    )
                )
            )
            if (
                (status == "pending" or reconciled)
                and previous.get("request_outcome") not in ("sent", "not_sent")
                and needs_notice and not previous.get("needs_notice")
            ):
                previous = previous | {"needs_notice": True}
                atomic_json(path, previous)
        permanent_block = (
            previous.get("status") == "blocked"
            and previous.get("blocked_reason") not in RECOVERABLE_BLOCKS
        )
        try:
            if plan_conflict is not None or displayed or permanent_block:
                plan, created = None, None
            else:
                plan, created = handoff_plan(database, scope, verification)
        except evidence_errors:
            if deferred_pending and previous.get("status") == "pending":
                atomic_json(path, previous)
            raise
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
                display_from = execution_display_from(previous, created)
            elif (
                previous.get("status") != "blocked"
                and previous.get("request_outcome") == "not_sent"
            ):
                display_from = None
            at = (
                plan_displayed_at(home, root, session, plan, display_from, checked_at)
                if display_from is not None else None
            )
            if at is not None and authorize():
                notice = binding | {
                    "status": "displayed", "phase": phase, "session": session,
                    "plan": plan["id"], "displayed_at": at.isoformat(),
                    "display_sha256": sha256(plan_display(plan).encode()).hexdigest(),
                }
                outcome = previous.get("request_outcome")
                if outcome == "not_sent" or previous.get("status") == "blocked":
                    if outcome is not None:
                        notice["request_outcome"] = outcome
                save_displayed_handoff(
                    path, journal_path, journal, send_key, notice, authorize,
                )
                return
        blocked = previous.get("status") == "blocked"
        outcome = previous.get("request_outcome")
        verified_previous = verified_send(previous, binding, session, phase)
        if (
            outcome == "unknown"
            or displayed and recorded.get("request_outcome") == "unknown"
            or not displayed and outcome is not None and not verified_previous
        ):
            return
        if (
            outcome in ("sent", "not_sent") and verified_previous
            and "needs_notice" in previous
        ):
            previous.pop("needs_notice")
            atomic_json(path, previous)
        conflict = not blocked and plan_conflict is not None
        retry_unsent = outcome == "not_sent" and verified_previous
        counts = send_counts(previous)
        cap_exhausted = not blocked and (
            (outcome == "sent" and phase == "execution"
             and counts["sent_attempts"] >= MAX_SENT_ATTEMPTS)
            or (
                outcome == "not_sent"
                and counts["unsent_attempts"] >= MAX_UNSENT_ATTEMPTS
            )
        )
        may_wake = wake or previous.get("needs_notice") or retry_unsent
        if (
            previous.get("status") == "pending" and not may_wake
            and send_key not in journal and plan is None and plan_conflict is None
        ):
            if not was_suppressed:
                atomic_json(path, binding | {"status": "suppressed", "phase": phase})
            return
        if deferred_pending and previous.get("status") == "pending":
            atomic_json(path, previous)
        if not conflict and (
            (not blocked and not may_wake and not cap_exhausted)
            # Adopting a confirmed send is itself the recovery action for this scan.
            or (reconciled and not blocked and outcome == "sent")
            or (not blocked and phase == "planning" and outcome == "sent")
            or (blocked and previous.get("alert_outcome") != "pending")
            or not idle
        ):
            return
        if not authorize():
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
            f"receipt, then run paper_cli --report-date {day} plan --handoff {token}. "
            "Show the exact plan display by itself in a final reply. "
            "All opening, closing, and take-profit items require an explicit user "
            "decision in the interactive report, Feishu card, or this original tab. "
            "Do not run scheduled-danger or unattended exit commands."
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
            saved = read_send_journal(journal_path)
            if saved.get(send_key) != journal.get(send_key):
                return

            def save(record):
                save_handoff_record(path, journal_path, saved, send_key, record)

            saved_entry = saved.get(send_key)
            unresolved = {}
            for record in (saved_entry, previous):
                if (
                    isinstance(record, dict)
                    and record.get("alert_outcome") == "unknown"
                ):
                    unresolved = {
                        "alert_outcome": "unknown",
                        "alert_requested_at": record.get("alert_requested_at"),
                    }
                    break

            if conflict:
                reason = (
                    "corrupt_paper_plan" if plan_conflict == "corrupt_paper_plan"
                    else "plan_owner_conflict"
                )
                previous = previous | binding | counts | {
                    "phase": phase, "session": session, "request_outcome": "not_sent",
                    "status": "blocked", "blocked_reason": reason,
                    "blocked_at": send_at, "alert_requested_at": None,
                    "alert_outcome": "pending",
                } | unresolved
                save(previous)
                blocked = True
            if blocked:
                if idle:
                    alert_blocked(home, launch["terminal"], previous, send_at, save)
                return
            retry, reason = retry_policy(previous, counts, send_at)
            if reason is not None:
                notice = previous | counts | {
                    "status": "blocked", "blocked_reason": reason,
                    "blocked_at": send_at, "alert_requested_at": None,
                    "alert_outcome": (
                        "pending" if reason in BLOCKED_REMINDERS else "not_sent"
                    ),
                } | unresolved
                save(notice)
                alert_blocked(home, launch["terminal"], notice, send_at, save)
                return
            if not retry or not may_wake:
                return
            send = binding | {
                "phase": phase, "session": session,
                "requested_at": send_at, "request_outcome": "unknown",
                "message_sha256": sha256(message.encode()).hexdigest(),
            } | counts | {"status": "requested"}
            if previous.get("needs_notice"):
                send["needs_notice"] = True
            save(send)
            outcome = send_native_notice(home, launch["terminal"], message)
            if outcome == "sent":
                send.pop("needs_notice", None)
                save(send | {
                    "request_outcome": outcome,
                    "sent_attempts": counts["sent_attempts"] + 1,
                    "completed_at": max(send_at, read_time()),
                })
            elif outcome == "not_sent":
                send.pop("needs_notice", None)
                save(send | {
                    "request_outcome": outcome,
                    "unsent_attempts": counts["unsent_attempts"] + 1,
                })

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
