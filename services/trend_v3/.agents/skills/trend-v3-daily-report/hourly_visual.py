"""Apply a single scheduled tab's visual evidence without accessing WeChat or APIs."""

import argparse
import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from collection import (
    MEMBER_IDENTITY,
    archive_visual_observation,
    board_text,
    count_reconciled,
    reconciliation_fields,
    save,
    state_lock,
    strength_value,
    valid_date,
    validate_targets,
    visual_board_row,
    visual_member_record,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from trend_v3.paper_authority import read_json, scheduled_launch  # noqa: E402

TAIPEI = ZoneInfo("Asia/Taipei")
LOGIN_NOTICE = (
    "微信出现登录或安全验证，趋势动物读榜已暂停。"
    "请在官方微信手动处理，恢复后在原日报 tab 告知。"
)


def instant(value):
    try:
        observed = datetime.fromisoformat(value)
        return observed.astimezone(TAIPEI) if observed.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def visual_scope(board):
    return (
        (board.get("app"), board.get("page"), board.get("group"))
        == ("趋势动物Pro", "大类资产", "金融资产")
        and board_text(
            board.get("source") or board.get("page_evidence")
            or board.get("head_evidence")
        )
    )


def update_status(indicator, today):
    if not today:
        return "stale"
    if indicator == "green":
        return "updated"
    if indicator == "flashing_yellow":
        return "updating"
    return "unknown"


def page_time(board):
    displayed = board.get("page_timestamp")
    clock = instant(displayed)
    normalized = board.get("page_time_iso")
    if normalized is None:
        return clock
    full = instant(normalized)
    if clock is not None:
        return clock if clock == full else None
    if full is not None and isinstance(displayed, str):
        short = re.fullmatch(r"(?:(?:更新日期|更新时间)[:：]\s*)?(\d\d/\d\d \d\d:\d\d)",
                             displayed.strip())
        if short and short[1] == full.strftime("%m/%d %H:%M"):
            return full
    return None


def full_board_rows(board):
    rows = board.get("rows")
    if (
        isinstance(rows, list) and rows
        and count_reconciled(board, board.get("header_count"), len(rows))
        and all(
            isinstance(row, dict) and board_text(row.get("name"))
            and row["name"] == row["name"].strip()
            for row in rows
        )
        and len({row["name"] for row in rows}) == len(rows)
    ):
        if (board.get("removed_count") or board.get("tail_reconciled")) and any(
            row.get("strength") is not None and strength_value(row["strength"]) is None
            for row in rows
        ):
            return []
        return rows
    return []


def applicable_class(board, row, report_day, observed):
    """Use the original-day verified calendar for this row's proven market.

    Page clocks, green dots and newer child quotes cannot supply a parent day.
    Observation-only legacy payloads remain readable but authorize no actions.
    """
    market = row.get("market")
    scope = board.get("applicability")
    if not board_text(market) or not isinstance(scope, dict):
        return False
    try:
        target = scope.get("targets", {}).get(market)
        proof = scope.get("target_evidence", {}).get(market)
        validate_targets(report_day, {
            "targets": {market: target}, "target_evidence": {market: proof},
        }, require_proof=(market,))
        if isinstance(proof, dict) and "observed_at" in proof:
            at = instant(proof["observed_at"])
            if at is None or at > observed:
                return False
        return target is not None and valid_date(row.get("row_date")) == target
    except (AttributeError, TypeError, ValueError):
        return False


def archive_board(args, board, observed, result):
    page_day = instant(result["page_timestamp"]).date().isoformat()
    raw_rows = board.get("rows")
    if not isinstance(raw_rows, list):
        return
    names = [row.get("name") for row in raw_rows if isinstance(row, dict)]
    rows = []
    for row in raw_rows:
        if not visual_board_row(row, page_day) or names.count(row["name"]) != 1:
            continue
        rows.append({
            key: row[key] for key in (
                "name", "strength", "row_date", "source", "market",
                "indicator", "version",
            ) if key in row
        } | {"applicable": row["name"] in result["publishable_classes"]})
    if rows:
        page_evidence = next(
            board[key] for key in ("page_evidence", "head_evidence", "source")
            if board_text(board.get(key))
        )
        archive_visual_observation(args, "board_observations", observed, {
            **{key: board[key] for key in (
                "app", "page", "group", "head_evidence", "source",
            ) if key in board},
            "header_count": board.get("header_count"),
            "tail_seen": board.get("tail_seen"),
            "tail_evidence": board.get("tail_evidence"),
            **reconciliation_fields(board),
            "page_timestamp": result["page_timestamp"],
            "page_timestamp_display": board.get("page_timestamp"),
            "board_version": board.get("board_version", result["page_timestamp"]),
            "page_update": result["page_update"],
            "page_evidence": page_evidence,
            "complete": result["status"] != "partial" and len(rows) == len(raw_rows),
            "rows": rows,
        })


def board_observation(state, args, board, observed):
    empty = {"candidates": []}
    if not visual_scope(board):
        return empty | {"status": "unverified"}
    updated = page_time(board)
    if updated is None or updated > observed:
        return empty | {"status": "unknown_version"}
    current = updated.isoformat()
    today = updated.date() == observed.date()
    empty.update(
        page_timestamp=current,
        page_timestamp_display=board.get("page_timestamp"),
        page_update=update_status(board.get("page_indicator"), today),
    )
    previous = state.get("page_timestamp")
    if previous and current < previous:
        return empty | {"status": "older_version"}
    # Publication of independently verified parent facts does not need a second
    # page version, complete members, or a fully read board. Formal projection
    # still validates each field's source and applicable calendar separately.
    raw_rows = board.get("rows", [])
    raw_rows = raw_rows if isinstance(raw_rows, list) else []
    names = [row.get("name") for row in raw_rows if isinstance(row, dict)]
    publishable = [
        row["name"] for row in raw_rows if isinstance(row, dict)
        and board_text(row.get("name")) and names.count(row["name"]) == 1
        and board_text(row.get("source"))
        and strength_value(row.get("strength")) is not None
        and update_status(row.get("indicator"), today) == "updated"
        and applicable_class(board, row, args.day, observed)
        and row["row_date"] <= updated.date().isoformat()
    ]
    empty["publishable_classes"] = publishable
    rows = full_board_rows(board)
    if not rows:
        return empty | {"status": "partial"}
    old_versions = state.get("class_versions", {})
    if previous is None:
        baseline = max(
            (value for value in daily_boards(args.state, args.day, observed)
             if full_board_rows(value) and page_time(value) <= updated),
            key=page_time,
            default=None,
        )
        if baseline is not None:
            previous = page_time(baseline).isoformat()
            old_versions = {
                row["name"]: row["version"] for row in full_board_rows(baseline)
                if board_text(row.get("source")) and board_text(row.get("version"))
            }
            # The daily proof can supply a watermark but cannot itself claim
            # any member read for the current version.
            state.update(
                page_timestamp=previous, advanced=False, class_versions=old_versions,
                prior_classes={}, completed={},
            )
    if current != previous:
        state.update(
            page_timestamp=current, advanced=previous is not None,
            prior_classes=old_versions, class_versions={}, completed={},
        )
    candidates, classes = {}, []
    for row in rows:
        name = row["name"]
        row_date = valid_date(row.get("row_date"))
        update = update_status(row.get("indicator"), today)
        classes.append({"name": name, "update": update, "data_date": row_date})
        version = row.get("version")
        if not (board_text(version) and board_text(row.get("source"))):
            version = None
        applicable = applicable_class(board, row, args.day, observed)
        if version is not None and row.get("indicator") == "green" and applicable:
            state["class_versions"][name] = version
        previous_class = state["prior_classes"].get(name)
        # An opaque class version and the page clock belong to distinct domains.
        key = ["class", version] if version is not None else ["page", current]
        completed = state["completed"].get(name)
        strength = strength_value(row.get("strength"))
        if (
            state["advanced"]
            and applicable
            and strength is not None
            and (Decimal(strength) >= 80 or Decimal(strength) < 20)
            and update == "updated"
            and board_text(row.get("source"))
            and (version is None or version != previous_class)
            and completed != key and (version is not None or completed is None)
            and row_date and row_date <= updated.date().isoformat()
        ):
            candidates[name] = {"version": key, "row_date": row_date}
    state["active"] = dict(
        slot=args.slot, launch=args.launch, day=args.day,
        observed_at=observed.isoformat(), candidates=candidates, page_timestamp=current,
    )
    return empty | {
        "status": "current" if state["advanced"] else "baseline",
        "classes": classes, "candidates": list(candidates),
    }


FIELDS = ("temperature", "strength", "signals")


def verified_members(proof, row_date, observed_date=None):
    if observed_date is None:
        observed = instant(proof.get("observed_at"))
        observed_date = observed.date().isoformat() if observed else None
    members = proof.get("members")
    if (
        not valid_date(observed_date)
        or not isinstance(members, list) or proof.get("page") != "class_components"
        or not board_text(proof.get("source"))
    ):
        return {}, {}, False
    facts, stale_facts = {}, {}
    seen, conflicting = set(), set()
    for row in members:
        if not (
            isinstance(row, dict)
            and all(board_text(row.get(field)) for field in MEMBER_IDENTITY)
        ):
            continue
        identity = tuple(row[field] for field in MEMBER_IDENTITY)
        if identity in seen:
            conflicting.add(identity)
        seen.add(identity)
        record = visual_member_record(row, observed_date)
        if record is None:
            continue
        destination = facts if record["data_date"] == row_date else stale_facts
        destination[identity] = record
    for identity in conflicting:
        facts.pop(identity, None)
        stale_facts.pop(identity, None)
    scanned_count = len(facts) + len(stale_facts)
    complete = not conflicting and scanned_count == len(members) and count_reconciled(
        proof, proof.get("member_count"), scanned_count, allow_zero_visible=True,
    )
    return facts, stale_facts, complete


def daily_boards(state_path, day, before):
    for report_day in (day, (date.fromisoformat(day) - timedelta(days=1)).isoformat()):
        path = state_path.parent / report_day / "board-acquisition.json"
        if not path.is_file():
            continue
        try:
            raw = path.read_bytes()
            value = json.loads(raw)
            receipt_path = path.with_name("daily-completion.json")
            completion = json.loads(receipt_path.read_bytes())
        except (OSError, ValueError):
            continue
        if not isinstance(value, dict) or not isinstance(completion, dict):
            continue
        acquisition = completion.get("acquisition")
        if not (
            isinstance(acquisition, dict)
            and acquisition.get("visual_status") in {"partial", "complete"}
            and acquisition.get("proof_sha256") == hashlib.sha256(raw).hexdigest()
            and completion.get("report_date") == report_day
            and board_text(value.get("launch"))
            and completion.get("launch") == value["launch"]
        ):
            continue
        observed = instant(value.get("observed_at"))
        timestamp = page_time(value)
        if (
            visual_scope(value) and value.get("mode") == "fresh"
            and value.get("report_date") == report_day
            and value.get("attempted") is True
            and observed is not None and timestamp is not None
            and timestamp <= observed < before
            and isinstance(value.get("rows"), list)
        ):
            yield value


def prior_members(args, name, candidate, observed):
    matching = []
    for board in daily_boards(args.state, args.day, observed):
        dates = [
            valid_date(row.get("row_date"))
            for row in board["rows"]
            if isinstance(row, dict) and row.get("name") == name
        ]
        if len(dates) != 1 or dates[0] is None or dates[0] > candidate["row_date"]:
            continue
        lists = board.get("hourly_comparison_members", [])
        if not isinstance(lists, list):
            continue
        for proof in lists:
            if not isinstance(proof, dict) or proof.get("group") != name:
                continue
            at = instant(proof.get("observed_at"))
            if at and instant(board["observed_at"]) <= at < observed:
                matching.append((at, verified_members(proof, dates[0])))
    if not matching:
        return {}, {}, False
    return max(matching, key=lambda item: item[0])[1]


def member_changes(
    current, complete, previous, previous_complete, *,
    current_stale=None, previous_stale=None,
):
    current_stale = current_stale or {}
    previous_stale = previous_stale or {}
    changes = []
    for identity, actual in current.items():
        old = previous.get(identity)
        stale = previous_stale.get(identity)
        if old is None and stale and not stale["removed"]:
            old = stale
        row = {"instrument_id": identity[-1], "kind": "current"}
        if actual["removed"]:
            row["kind"] = "removed"
        elif old and not old["removed"]:
            fields = [field for field in FIELDS if (
                Decimal(actual[field]) != Decimal(old[field]) if field == "strength"
                else actual[field] != old[field]
            )]
            if fields:
                row.update(kind="changed", fields=fields)
        elif old or complete and previous_complete:
            row["kind"] = "added"
        changes.append(row)
    if complete and previous_complete:
        changes.extend(
            {"instrument_id": identity[-1], "kind": "removed"}
            for identity, fact in previous.items()
            if identity not in current and not fact["removed"]
            and current_stale.get(identity, {"removed": True})["removed"]
        )
    return changes


def members_observation(state, args, payload, observed):
    active = state.get("active", {})
    name = payload.get("group")
    if (
        (active.get("slot"), active.get("launch"), active.get("day"))
        != (args.slot, args.launch, args.day)
        or name not in active["candidates"]
        or observed < instant(active["observed_at"])
    ):
        return {"status": "unverified", "complete": False}
    candidate = active["candidates"][name]
    proof_version = payload.get("class_version")
    page_stamp = page_time(payload)
    if (
        page_stamp is None or page_stamp.isoformat() != active["page_timestamp"]
        or (
            candidate["version"][0] == "class"
            and proof_version != candidate["version"][1]
        )
    ):
        return {"status": "version_unverified", "complete": False}
    facts, stale_facts, complete = verified_members(
        payload, candidate["row_date"], observed.date().isoformat(),
    )
    previous, previous_stale, previous_complete = prior_members(
        args, name, candidate, observed,
    )
    members = [
        dict(zip(MEMBER_IDENTITY, identity), **fact) for identity, fact in facts.items()
    ]
    stale_members = [
        dict(
            zip(MEMBER_IDENTITY, identity), status="stale_date", applicable=False,
            **fact,
        )
        for identity, fact in sorted(stale_facts.items())
    ]
    if members or stale_members or complete:
        archive_visual_observation(args, "member_observations", observed, {
            **{key: payload.get(key) for key in (
                "source", "member_count", "tail_seen", "tail_evidence", "class_version",
            )},
            **reconciliation_fields(payload),
            "group": name,
            "row_date": candidate["row_date"],
            "page_timestamp": active["page_timestamp"],
            "page_timestamp_display": payload.get("page_timestamp"),
            "version_key": candidate["version"],
            "complete": complete,
            "members": members,
            "stale_members": stale_members,
        })
    if complete:
        state["completed"][name] = candidate["version"]
        del active["candidates"][name]
    return {
        "status": "complete" if complete else "partial", "complete": complete,
        "changes": member_changes(
            facts, complete, previous, previous_complete,
            current_stale=stale_facts, previous_stale=previous_stale,
        ),
        "members": [{k: v for k, v in row.items() if k != "source"} for row in members],
        "stale_members": [
            {k: v for k, v in row.items() if k != "source"} for row in stale_members
        ],
    }


def apply_observation(state, args, payload, slot, observed):
    empty = {"candidates": [], "complete": False}
    latest = instant(state.get("slot"))
    if latest and slot < latest:
        return empty | {"status": "stale_slot"}
    if args.action == "recover":
        updated = page_time(payload)
        blocked_at = instant(state.get("blocked_at"))
        if not (
            state.get("login_blocked") is True
            and blocked_at is not None and blocked_at < observed
            and payload.get("manual_confirmation") is True
            and visual_scope(payload)
            and updated is not None and updated <= observed
        ):
            return empty | {"status": "recovery_unverified"}
        state.update(login_blocked=False, slot=args.slot)
        state.pop("active", None)
        state.pop("blocked_at", None)
        return empty | {"status": "recovered"}
    if state.get("login_blocked"):
        return empty | {"status": "login_security"}
    if slot != latest:
        state["slot"] = args.slot
        state.pop("active", None)
    if payload.get("blocker") == "login_security" and board_text(payload.get("source")):
        state.update(login_blocked=True, blocked_at=observed.isoformat())
        state.pop("active", None)
        return empty | {"status": "login_security", "notice": LOGIN_NOTICE}
    if args.action == "board":
        if state.get("active"):
            return empty | {"status": "board_already_observed"}
        result = board_observation(state, args, payload, observed)
        if result["status"] in {"baseline", "current", "partial"}:
            archive_board(args, payload, observed, result)
        return result
    return members_observation(state, args, payload, observed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--slot", required=True)
    parser.add_argument("--day", required=True)
    parser.add_argument("--launch", required=True)
    parser.add_argument("action", choices=("status", "board", "members", "recover"))
    parser.add_argument("input", type=Path, nargs="?")
    args = parser.parse_args()
    slot = instant(args.slot)
    try:
        if slot is None:
            raise ValueError("visual observation needs a timezone-aware slot")
        report_day = slot.date() + timedelta(days=int(slot.hour >= 16))
        if (
            slot.minute or slot.second or slot.microsecond
            or report_day.isoformat() != args.day
            or not re.fullmatch(r"[0-9a-f]{32}", args.launch)
        ):
            raise ValueError("invalid original report day, slot or launch")
        home = Path.home()
        root = home / ".local/share/trend-animals"
        if (
            args.state != root / "reports/_evidence/.hourly-visual.json"
            or scheduled_launch(home, root, args.day)["launch"] != args.launch
        ):
            raise ValueError("host launch receipt does not match this hourly command")
        if args.action == "status":
            state = read_json(args.state) if args.state.exists() else {}
            print(json.dumps({
                "status": "login_security" if state.get("login_blocked") else "ready"
            }))
            return 0
        if args.input is None:
            raise ValueError("visual evidence path is required")
        payload = read_json(args.input)
        observed = instant(payload.get("observed_at"))
        if not (observed and slot <= observed < slot + timedelta(hours=1)):
            raise ValueError("visual evidence is outside its slot")
        if args.state.resolve() == args.input.resolve():
            raise ValueError("visual input and state paths must differ")
        args.state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with state_lock(args.state):
            state = read_json(args.state) if args.state.exists() else {}
            result = apply_observation(state, args, payload, slot, observed)
            save(args.state, state)
    except (OSError, ValueError, TypeError, AttributeError) as error:
        print(f"Hourly visual evidence rejected: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
