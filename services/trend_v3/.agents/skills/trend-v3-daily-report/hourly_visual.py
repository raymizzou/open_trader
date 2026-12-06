"""Apply a single scheduled tab's visual evidence without accessing WeChat or APIs."""

import argparse
import hashlib
import json
import re
import sys
from contextlib import ExitStack
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from zoneinfo import ZoneInfo

from collection import (
    MEMBER_IDENTITY,
    BoardBatch,
    applicable_class,
    archive_visual_observation,
    board_class_version,
    board_count_needs_reconciliation,
    board_text,
    board_timeline_broke_scope,
    count_reconciled,
    effective_parent_at,
    export_classes,
    identical_visual_files,
    locked_file_dir,
    member_conflict_rows,
    member_scan_scope,
    next_resolved_parent,
    open_nofollow_dir,
    open_regular_file,
    partition_member_scans,
    read_nofollow_bytes,
    read_visual_bytes,
    reconcile_board_batches,
    reconcile_class_scans,
    reconciliation_fields,
    regular_file_stat,
    same_board_class_scope,
    same_member_fact,
    save_in_dir,
    scan_matches_parent_scope,
    strength_value,
    valid_date,
    valid_visual_slot,
    validate_visual_pool,
    visual_board_row,
    visual_candidate_strength,
    visual_instant,
    visual_member_record,
    visual_observation_entry,
    visual_page_time,
    visual_report_day,
    visual_report_window,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from trend_v3.paper_authority import scheduled_launch, strict_json  # noqa: E402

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
    return visual_page_time(board.get("page_timestamp"), board.get("page_time_iso"))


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
        page = page_time(board)
        if page is None:
            return []
        page_day = page.date().isoformat()
        for row in rows:
            if row.get("row_date") is not None:
                row_day = valid_date(row["row_date"])
                if not row_day or row_day > page_day:
                    return []
        if board_count_needs_reconciliation(board, len(rows)) and not all(
            visual_board_row(row, page_day) for row in rows
        ):
            return []
        return rows
    return []


def board_archive_entry(board, page_timestamp, page_update, raw_publishable, full_rows):
    page_day = instant(page_timestamp).date().isoformat()
    raw_rows = board.get("rows")
    raw_rows = raw_rows if isinstance(raw_rows, list) else []
    conflicts = duplicate_board_classes(raw_rows)
    rows, conflicting_rows = [], []
    for row in raw_rows:
        if not visual_board_row(row, page_day):
            continue
        name = row["name"]
        destination = conflicting_rows if name in conflicts else rows
        destination.append({
            key: row[key] for key in (
                "name", "strength", "row_date", "source", "market",
                "indicator", "version",
            ) if key in row
        } | {"applicable": name in raw_publishable})
    version = board.get("board_version")
    page_evidence = next(
        board[key] for key in ("page_evidence", "head_evidence", "source")
        if board_text(board.get(key))
    )
    complete = bool(rows) and bool(full_rows) and len(rows) == len(raw_rows)
    return {
        **{key: board[key] for key in (
            "app", "page", "group", "head_evidence", "source", "applicability",
        ) if key in board},
        "header_count": board.get("header_count"),
        "tail_seen": board.get("tail_seen"),
        "tail_evidence": board.get("tail_evidence"),
        **reconciliation_fields(board),
        "page_timestamp": page_timestamp,
        "page_timestamp_display": board.get("page_timestamp"),
        "board_version": page_timestamp if version is None else version,
        "page_update": page_update,
        "page_evidence": page_evidence,
        "complete": complete,
        "roster_complete": bool(full_rows),
        **({"roster_names": [row["name"] for row in full_rows]} if full_rows else {}),
        **({"conflicting_classes": sorted(conflicts)} if conflicts else {}),
        **({"conflicting_rows": conflicting_rows} if conflicting_rows else {}),
        "rows": rows,
    }


def duplicate_board_classes(rows):
    seen, conflicts = set(), set()
    for row in rows:
        name = row.get("name") if isinstance(row, dict) else None
        if board_text(name) and name == name.strip():
            if name in seen:
                conflicts.add(name)
            seen.add(name)
    return conflicts


def class_marker(version, row_date):
    return [version, row_date]


def marker_matches_scope(marker, previous_page, scope):
    return isinstance(marker, list) and len(marker) == 2 and same_board_class_scope(
        ["class", marker[0]], previous_page, marker[1], *scope,
    )


WATERMARK_FIELDS = {
    "completed": ("completed", "completed_dates", "completed_at"),
    "class_versions": ("class_versions", "watermark_at"),
    "prior_classes": ("prior_classes", "prior_watermark_at"),
}


def clear_watermark(state, name, *kinds):
    for kind in kinds:
        for field in WATERMARK_FIELDS[kind]:
            state.get(field, {}).pop(name, None)


def advance_board_watermarks(state, page, *, advanced):
    state.update(
        page_timestamp=page, advanced=advanced,
        prior_classes=state.get("class_versions", {}),
        prior_watermark_at=state.get("watermark_at", {}),
        class_versions={}, watermark_at={},
        completed={}, completed_dates={}, completed_at={},
    )


def prune_board_watermarks(state, present):
    for kind, fields in WATERMARK_FIELDS.items():
        for field in fields:
            watermarks = state.setdefault(field, {})
            for name in watermarks.keys() - present:
                clear_watermark(state, name, kind)


def invalidate_partial_board_watermarks(state, raw_rows, conflicts, current, page_day):
    previous_page = state.get("page_timestamp") or current
    completed = state.get("completed", {})
    completed_dates = state.get("completed_dates", {})
    for name in conflicts:
        clear_watermark(state, name, *WATERMARK_FIELDS)
    for row in raw_rows:
        if not visual_board_row(row, page_day) or row["name"] in conflicts:
            continue
        name, version, row_date = row["name"], row.get("version"), row["row_date"]
        key = ["class", version] if board_text(version) else ["page", current]
        scope = key, current, row_date
        completed_version = completed.get(name)
        if completed_version is not None and not same_board_class_scope(
            completed_version, previous_page, completed_dates.get(name), *scope,
        ):
            clear_watermark(state, name, "completed", "class_versions")
        for field in ("prior_classes", "class_versions"):
            markers = state.get(field, {})
            if name in markers and not marker_matches_scope(
                markers[name], previous_page, scope,
            ):
                clear_watermark(state, name, field)


def archived_board_context(args, observed):
    try:
        with open_nofollow_dir(args.day, parent_fd=args.state_dir_fd) as fd:
            raw = read_nofollow_bytes(
                fd, "visual-evidence-pool.json", missing_ok=True,
                private=True, max_bytes=None,
            )
    except FileNotFoundError:
        raw = None
    if raw is None:
        return [], []
    start, end = visual_report_window(args.day)
    validated = validate_visual_pool(
        json.loads(raw), args.day, args.launch, start, end, instant(args.launched_at),
    )
    return (
        [entry for entry in validated["board_observations"] if entry[1] <= observed],
        [entry for entry in validated["member_observations"] if entry[1] <= observed],
    )


def invalidate_archived_watermarks(state, timeline, observed):
    page = state.get("page_timestamp")
    if not timeline or page is None:
        return
    fallback = (
        instant(state.get("last_observed_at"))
        or instant(state.get("active", {}).get("observed_at"))
    )
    for kind, fields in WATERMARK_FIELDS.items():
        timestamps = state.get(fields[-1], {})
        for name, marker in list(state.get(kind, {}).items()):
            since = instant(timestamps.get(name)) or fallback
            scope = (
                (marker, page, state.get("completed_dates", {}).get(name))
                if kind == "completed" else (["class", marker[0]], page, marker[1])
            )
            if since is not None and board_timeline_broke_scope(
                timeline, name, scope, since, observed, inclusive_end=False,
            ):
                clear_watermark(state, name, kind)


def raw_publishable_classes(board, args, observed, page_day, today):
    # Independently verified rows can be published from partial boards.
    raw_rows = board.get("rows")
    raw_rows = raw_rows if isinstance(raw_rows, list) else []
    names = [row.get("name") for row in raw_rows if isinstance(row, dict)]
    return [
        row["name"] for row in raw_rows if isinstance(row, dict)
        and board_text(row.get("name")) and names.count(row["name"]) == 1
        and board_text(row.get("source"))
        and strength_value(row.get("strength")) is not None
        and update_status(row.get("indicator"), today) == "updated"
        and applicable_class(board, row, args.day, observed)
        and row["row_date"] <= page_day
    ]


def replay_board_watermarks(state, batch):
    batch_page = page_time(batch.board)
    if batch.roster is None:
        if batch.present_roster is not None:
            prune_board_watermarks(state, batch.present_roster - batch.conflicts)
        invalidate_partial_board_watermarks(
            state, batch.rows.values(), batch.conflicts,
            batch_page.isoformat(), batch_page.date().isoformat(),
        )
        return
    if batch_page > instant(state["page_timestamp"]):
        advance_board_watermarks(state, batch_page.isoformat(), advanced=True)
    prune_board_watermarks(state, batch.roster - batch.conflicts)
    page = state["page_timestamp"]
    for name, row in batch.rows.items():
        version = row.get("version")
        row_date = valid_date(row.get("row_date"))
        scope = board_class_version(row, page), page, row_date
        previous = state["prior_classes"].get(name)
        if previous is not None:
            same_marker = (
                row_date and row_date <= batch_page.date().isoformat()
                and board_text(row.get("source")) and board_text(version)
                and previous == class_marker(version, row_date)
            )
            if not same_marker:
                clear_watermark(state, name, "prior_classes")
            elif (
                row.get("indicator", "green") == "green"
                and row.get("applicable") is True
            ):
                record_class_version(state, name, previous, batch.at.isoformat())
        current = state["class_versions"].get(name)
        if current is not None and not marker_matches_scope(current, page, scope):
            clear_watermark(state, name, "class_versions")


def formal_replay_batch(board, at, day):
    page = page_time(board)
    page_day = page.date().isoformat()
    full_rows = full_board_rows(board)
    roster = {row["name"] for row in full_rows} if full_rows else None
    conflicts = duplicate_board_classes(board["rows"])
    rows = {
        row["name"]: row | {"applicable": (
            page.date() == at.date() and row.get("indicator", "green") == "green"
            and applicable_class(board, row, day, at)
        )}
        for row in board["rows"]
        if visual_board_row(row, page_day) and row["name"] not in conflicts
    }
    return BoardBatch(at, board, roster, roster, conflicts, rows, {})


def recover_board_baseline(state, args, observed, timeline):
    formal = max(
        (board for board, _ in daily_boards(
            args.state_dir_fd, args.day, observed,
            launch=args.launch, launched_at=instant(args.launched_at),
        )),
        key=lambda board: (page_time(board), instant(board["observed_at"])),
        default=None,
    )
    hourly_batches = list(timeline)
    formal_at = instant(formal["observed_at"]) if formal is not None else None
    use_formal = formal_at is not None and (
        not hourly_batches or formal_at <= hourly_batches[0].at
    )
    if use_formal:
        baseline, baseline_at = formal, formal_at
        rows = full_board_rows(baseline)
        advanced = not rows
    elif hourly_batches:
        hourly = hourly_batches[0]
        baseline, baseline_at = hourly.board, hourly.at
        advanced = hourly.roster is None
        rows = () if advanced else hourly.rows.values()
    else:
        return None
    page = page_time(baseline)
    page_day = page.date().isoformat()
    versions = {
        row["name"]: class_marker(row["version"], row_date)
        for row in rows
        if board_text(row.get("source")) and board_text(row.get("version"))
        and (row_date := valid_date(row.get("row_date"))) and row_date <= page_day
        and visual_candidate_strength(row.get("strength"))
        and row.get("indicator", "green") == "green"
        and (
            (
                page.date() == baseline_at.date()
                and applicable_class(baseline, row, args.day, baseline_at)
            )
            if use_formal else row.get("applicable") is True
        )
    }
    # A partial baseline establishes the page clock. Only a closed roster
    # can supply class watermarks.
    state.update(
        page_timestamp=page.isoformat(), advanced=advanced, class_versions=versions,
        watermark_at=dict.fromkeys(versions, baseline_at.isoformat()),
        prior_classes={}, prior_watermark_at={},
        completed={}, completed_dates={}, completed_at={},
    )
    if formal_at is not None and not use_formal and all(
        batch.at != formal_at for batch in hourly_batches
    ):
        hourly_batches.append(formal_replay_batch(formal, formal_at, args.day))
        hourly_batches.sort(key=lambda batch: batch.at)
    for batch in hourly_batches:
        if batch.at > baseline_at:
            replay_board_watermarks(state, batch)
    return instant(state["page_timestamp"])


def board_observation(state, args, board, observed):
    empty = {"candidates": []}
    if not visual_scope(board):
        return empty | {"status": "unverified"}
    updated = page_time(board)
    if updated is None or updated > observed:
        return empty | {"status": "unknown_version"}
    current = updated.isoformat()
    page_day = updated.date().isoformat()
    today = updated.date() == observed.date()
    empty.update(
        page_timestamp=current,
        page_timestamp_display=board.get("page_timestamp"),
        page_update=update_status(board.get("page_indicator"), today),
    )
    previous_time = instant(state.get("page_timestamp"))
    boards, archived_members = archived_board_context(args, observed)
    earlier_timeline = reconcile_board_batches([
        item for item in boards if item[1] < observed
    ])
    archived_page = max(
        (
            page_time(batch.board) for batch in earlier_timeline
            if batch.roster is not None
        ),
        default=None,
    )
    if previous_time is None:
        previous_time = recover_board_baseline(
            state, args, observed, earlier_timeline,
        )
    if (
        (previous_time is not None and updated < previous_time)
        or (archived_page is not None and updated < archived_page)
    ):
        return empty | {"status": "older_version"}
    first_baseline = previous_time is None
    invalidate_archived_watermarks(state, earlier_timeline, observed)

    rows = full_board_rows(board)
    publishable = raw_publishable_classes(board, args, observed, page_day, today)
    preview_entry = visual_observation_entry(args, observed, board_archive_entry(
        board, current, empty["page_update"], publishable, rows,
    ))
    observation = updated, observed, preview_entry
    if observation not in boards:
        boards.append(observation)
    preview_timeline = reconcile_board_batches(boards)
    preview_batch = preview_timeline[-1]
    empty["publishable_classes"] = [
        name for name in publishable if name in preview_batch.rows
    ]
    active_classes, historical_classes = (
        export_classes(archived_members, preview_timeline)
        if archived_members else ({}, {})
    )
    for name in historical_classes.keys() | preview_batch.conflicts:
        clear_watermark(state, name, *WATERMARK_FIELDS)
    if not rows:
        raw_rows = board.get("rows")
        raw_rows = raw_rows if isinstance(raw_rows, list) else []
        invalidate_partial_board_watermarks(
            state, raw_rows, preview_batch.conflicts, current, page_day,
        )
        archive_visual_observation(args, "board_observations", observed, preview_entry)
        return empty | {"status": "partial"}
    if updated != previous_time:
        advance_board_watermarks(state, current, advanced=previous_time is not None)
    prune_board_watermarks(state, {row["name"] for row in rows})
    completed_dates = state.get("completed_dates", {})
    candidates, classes = {}, []
    for row in rows:
        name = row["name"]
        row_date = valid_date(row.get("row_date"))
        update = update_status(row.get("indicator"), today)
        classes.append({"name": name, "update": update, "data_date": row_date})
        verified_row = preview_batch.rows.get(name)
        preview_verified = verified_row is not None
        scope_row = verified_row if preview_verified else row
        version = scope_row.get("version")
        if not (board_text(version) and board_text(scope_row.get("source"))):
            version = None
        applicable = applicable_class(board, row, args.day, observed)
        marker = (
            class_marker(version, row_date)
            if version is not None and row_date else None
        )
        previous_class = state["prior_classes"].get(name)
        already_known_prior = marker is not None and previous_class == marker
        # An opaque class version and the page clock belong to distinct domains.
        key = ["class", version] if version is not None else ["page", current]
        completed = state["completed"].get(name)
        already_completed = same_board_class_scope(
            completed, current, completed_dates.get(name), key, current, row_date,
        )
        archived_scope = None
        if visual_board_row(row, page_day):
            archived = active_classes.get(name)
            if archived is not None:
                if not archived["complete"]:
                    already_completed = already_known_prior = False
                elif preview_verified:
                    scope = member_scan_scope(archived)
                    if same_board_class_scope(*scope, key, current, row_date):
                        archived_scope = scope
                        already_completed = True
            if completed is not None and not already_completed:
                clear_watermark(state, name, "completed", "class_versions")
            if previous_class is not None and not already_known_prior:
                clear_watermark(state, name, "prior_classes")
            if name in state["class_versions"] and not marker_matches_scope(
                state["class_versions"][name], current, (key, current, row_date),
            ):
                clear_watermark(state, name, "class_versions")
            if archived_scope is not None:
                archived_key, _, archived_date = archived_scope
                state["completed"][name] = archived_key
                completed_dates[name] = archived_date
                state["completed_at"][name] = archived["observed_at"]
                if archived_key[0] == "class":
                    record_class_version(
                        state, name, class_marker(archived_key[1], archived_date),
                        archived["observed_at"],
                    )
        strength_eligible = visual_candidate_strength(row.get("strength"))
        is_candidate = (
            state["advanced"]
            and preview_verified
            and applicable
            and strength_eligible
            and update == "updated"
            and board_text(row.get("source"))
            and not already_known_prior and not already_completed
            and row_date and row_date <= page_day
        )
        if is_candidate:
            candidates[name] = {"version": key, "row_date": row_date}
        elif (
            archived_scope is None and preview_verified
            and marker is not None and row.get("indicator") == "green" and applicable
            and (
                (first_baseline and strength_eligible and update == "updated")
                or already_known_prior
                or already_completed
            )
        ):
            record_class_version(state, name, marker, observed.isoformat())
    state["active"] = dict(
        slot=args.slot, launch=args.launch, day=args.day,
        observed_at=observed.isoformat(), candidates=candidates, page_timestamp=current,
    )
    archive_visual_observation(args, "board_observations", observed, preview_entry)
    return empty | {
        "status": "current" if state["advanced"] else "baseline",
        "classes": classes, "candidates": list(candidates),
    }


FIELDS = ("temperature", "strength", "signals")


def visual_member_scope(proof):
    return proof.get("page") == "class_components" and board_text(proof.get("source"))


def verified_members(proof, row_date, observed_date=None):
    return verified_members_with_conflicts(proof, row_date, observed_date)[:3]


def verified_members_with_conflicts(proof, row_date, observed_date=None):
    if observed_date is None:
        observed = instant(proof.get("observed_at"))
        observed_date = observed.date().isoformat() if observed else None
    members = proof.get("members")
    recorded_complete = proof.get("complete")
    if (
        not valid_date(observed_date)
        or not isinstance(members, list) or not visual_member_scope(proof)
        or (recorded_complete is not None and type(recorded_complete) is not bool)
    ):
        return {}, {}, False, set()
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
    complete = (
        recorded_complete is not False and not conflicting
        and scanned_count == len(members)
        and count_reconciled(
            proof, proof.get("member_count"), scanned_count, allow_zero_visible=True,
        )
    )
    return facts, stale_facts, complete, conflicting


def daily_boards(state_dir_fd, day, before, *, launch=None, launched_at=None):
    for report_day in (day, (date.fromisoformat(day) - timedelta(days=1)).isoformat()):
        try:
            with open_nofollow_dir(report_day, parent_fd=state_dir_fd) as fd:
                raw = read_nofollow_bytes(fd, "board-acquisition.json")
                value = json.loads(raw)
                receipt = read_nofollow_bytes(fd, "daily-completion.json")
                completion = json.loads(receipt)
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
            and (
                report_day != day or (
                    (launch is None or value["launch"] == launch)
                    and (launched_at is None or observed >= launched_at)
                )
            )
        ):
            yield value, instant(completion.get("completed_at"))


def comparison_proof_scope(proof, board, row_date, at, *, earlier=False):
    if any(
        (earlier or field in proof) and proof.get(field) != board[field]
        for field in ("launch", "report_date")
    ):
        return None
    if (earlier or "slot" in proof) and not valid_visual_slot(
        proof.get("slot"), board["report_date"], at,
    ):
        return None
    proof_row_date = proof.get("row_date")
    own_date = valid_date(proof_row_date)
    if proof_row_date is not None and own_date is None:
        return None
    if "page_timestamp" in proof:
        page_dt = page_time(proof)
    else:
        page_dt = instant(proof.get("page_time_iso"))
    if (
        ("page_time_iso" in proof and instant(proof["page_time_iso"]) is None)
        or ("page_timestamp" in proof and page_dt is None)
        or (page_dt is not None and page_dt > at)
        or (
            earlier and (
                proof.get("scope_continuous") is not True or not page_dt or not own_date
            )
        )
    ):
        return None
    page = (page_dt or page_time(board)).isoformat()
    key = proof.get("version_key", ["page", page])
    if not (
        isinstance(key, list) and len(key) == 2 and key[0] in ("class", "page")
        and board_text(key[1])
        and (key[0] != "page" or instant(key[1]) == instant(page))
    ):
        return None
    class_version = proof.get("class_version")
    if key[0] == "class" and board_text(class_version) and class_version != key[1]:
        return None
    return member_scan_scope(proof | {
        "version_key": key, "page_timestamp": page,
        "row_date": own_date or row_date,
    })


def comparison_scopes_agree(scopes):
    return all(
        same_board_class_scope(*first, *second)
        or same_board_class_scope(*second, *first)
        for first, second in combinations(scopes, 2)
    )


def merge_comparison_snapshots(snapshots):
    merged, merged_stale = {}, {}
    rosters = []
    complete = False
    for facts, stale_facts, covered, roster_closed in snapshots:
        complete |= covered
        if roster_closed:
            rosters.append((facts.keys(), stale_facts.keys()))
        for source, target in ((facts, merged), (stale_facts, merged_stale)):
            for identity, fact in source.items():
                if identity in target and not same_member_fact(target[identity], fact):
                    return None
                target[identity] = fact
    if merged.keys() & merged_stale.keys() or any(
        keys != (merged.keys(), merged_stale.keys()) for keys in rosters
    ):
        return None
    return merged, merged_stale, complete, bool(rosters)


def comparison_snapshot(proof, row_date):
    facts, stale, complete, conflicts = verified_members_with_conflicts(proof, row_date)
    if conflicts or proof.get("conflicting_members"):
        return None
    # Raw closed rosters can still dispute tied facts after coverage was downgraded.
    roster_closed = complete or (
        proof.get("complete") is False and proof.get("roster_closed") is True
        and proof.get("tail_seen") is True
        and verified_members(proof | {"complete": True}, row_date)[2]
    )
    return facts, stale, complete, roster_closed


def replay_comparison_receipt(by_time):
    running, running_stale = {}, {}
    complete = False
    for at in sorted(by_time):
        snapshots = by_time[at]
        batch = (
            None if any(snapshot is None for snapshot in snapshots)
            else merge_comparison_snapshots(snapshots)
        )
        if batch is None:
            running, running_stale, complete = {}, {}, False
            continue
        facts, stale_facts, complete, roster_closed = batch
        if complete or roster_closed:
            running, running_stale = facts, stale_facts
        else:
            for source, target, other in (
                (facts, running, running_stale), (stale_facts, running_stale, running),
            ):
                for identity, fact in source.items():
                    other.pop(identity, None)
                    target[identity] = fact
    return None if batch is None else (running, running_stale, complete)


def prior_members(args, name, candidate, observed):
    matching = []
    launched_at = instant(getattr(args, "launched_at", None))
    for board, completed_at in daily_boards(
        args.state_dir_fd, args.day, observed,
        launch=args.launch, launched_at=launched_at,
    ):
        rows = [
            row
            for row in board["rows"]
            if isinstance(row, dict) and row.get("name") == name
        ]
        if len(rows) != 1:
            continue
        row, = rows
        row_date = valid_date(row.get("row_date"))
        if row_date is None or row_date > candidate["row_date"]:
            continue
        lists = board.get("hourly_comparison_members", [])
        if not isinstance(lists, list):
            continue
        board_page = page_time(board).isoformat()
        board_scope = board_class_version(row, board_page), board_page, row_date
        board_observed = instant(board["observed_at"])
        start, end = visual_report_window(board["report_date"])
        if board["report_date"] == args.day and launched_at is not None:
            start = max(start, launched_at)
        by_time, scopes = {}, []
        for proof in lists:
            if not (
                isinstance(proof, dict) and proof.get("group") == name
                and visual_member_scope(proof)
                and isinstance(proof.get("members"), list)
                and (proof.get("complete") is None or type(proof["complete"]) is bool)
            ):
                continue
            at = instant(proof.get("observed_at"))
            if (
                at is None or not start <= at < min(end, observed)
                or (completed_at is not None and at > completed_at)
            ):
                continue
            scope = comparison_proof_scope(
                proof, board, row_date, at, earlier=at < board_observed,
            )
            if scope is not None and same_board_class_scope(*scope, *board_scope):
                scopes.append(scope)
                by_time.setdefault(at, []).append(comparison_snapshot(proof, row_date))
        if by_time:
            snapshot = (
                replay_comparison_receipt(by_time) if comparison_scopes_agree(scopes)
                else None
            )
            matching.append((max(by_time), scopes, snapshot))
    if not matching:
        return {}, {}, False
    latest_at = max(at for at, _, _ in matching)
    latest = [
        (scopes, snapshot) for at, scopes, snapshot in matching if at == latest_at
    ]
    if any(snapshot is None for _, snapshot in latest) or not comparison_scopes_agree(
        scope for scopes, _ in latest for scope in scopes
    ):
        return {}, {}, False
    merged = merge_comparison_snapshots(
        (*snapshot, snapshot[2]) for _, snapshot in latest
    )
    return merged[:3] if merged is not None else ({}, {}, False)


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


def record_class_version(state, name, marker, at):
    if marker is None:
        clear_watermark(state, name, "class_versions")
        return
    state.setdefault("class_versions", {})[name] = marker
    if at is not None:
        state.setdefault("watermark_at", {})[name] = at
    else:
        state.get("watermark_at", {}).pop(name, None)


def reopen_completion(state, name, candidate):
    active = state["active"]
    for field in ("completions", "page_completions"):
        active.get(field, {}).pop(name, None)
    active["candidates"][name] = candidate
    clear_watermark(state, name, "completed")


def record_incomplete_scan(
    state, name, candidate, disputed_scopes, *, rechecking, previous_version,
):
    page = state["active"]["page_timestamp"]

    def disputed(marker):
        return any(
            marker_matches_scope(marker, page, scope) for scope in disputed_scopes
        )

    if rechecking:
        reopen_completion(state, name, candidate)
        marker, at = previous_version
        record_class_version(state, name, None if disputed(marker) else marker, at)
    for kind in ("class_versions", "prior_classes"):
        if disputed(state.get(kind, {}).get(name)):
            clear_watermark(state, name, kind)


def live_hourly_batches(scans, timeline, name, observed):
    batches = {}
    for scan in scans:
        if (
            scan["group"] == name
            and (at := visual_instant(scan["observed_at"])) >= observed
        ):
            batches.setdefault(at, []).append(scan)
    live = {}
    for at, entries in batches.items():
        parent = effective_parent_at(timeline, name, at)
        resolved = (
            next_resolved_parent(timeline, name, at)
            if parent[0] == "ambiguous" else None
        )
        scans_at, _ = partition_member_scans(entries, parent, resolved)
        live[at] = parent, scans_at
    return live


def later_hourly_batch(
    batches, timeline, name, observed, scopes, *, page_candidate, target_row,
):
    for at in sorted(batches, reverse=True):
        if at <= observed:
            break
        parent, scans = batches[at]
        if not scans:
            continue
        reconciled, _, _, _, resolved, _ = reconcile_class_scans(scans, target_row)
        scan_scopes = (
            [member_scan_scope(reconciled)] if resolved
            else [member_scan_scope(scan) for scan in scans]
        )
        for scope in scopes:
            if board_timeline_broke_scope(timeline, name, scope, observed, at):
                continue
            if parent[0] == "present" and not scan_matches_parent_scope(
                scope, parent[1], inherited=parent[4],
            ):
                continue
            if any(
                same_board_class_scope(*scan_scope, *scope)
                or (
                    page_candidate and scan_scope[0][0] == "page"
                    and same_board_class_scope(*scope, *scan_scope)
                )
                for scan_scope in scan_scopes
            ):
                return at, scans
    return observed, batches[observed][1]


def members_observation(state, args, payload, observed):
    active = state.get("active", {})
    name = payload.get("group")
    if (
        instant(active.get("slot")) != instant(args.slot)
        or (active.get("launch"), active.get("day")) != (args.launch, args.day)
        or observed < instant(active["observed_at"])
        or not visual_member_scope(payload)
    ):
        return {"status": "unverified", "complete": False}
    proof_version = payload.get("class_version")
    candidate = active["candidates"].get(name)
    rechecking = candidate is None
    previous_class_version = state.get("class_versions", {}).get(name)
    previous_watermark_at = state.get("watermark_at", {}).get(name)
    if rechecking:
        completion = active.get("completions", {}).get(name)
        if completion is None:
            completion = active.get("page_completions", {}).get(name)
        if (
            completion is None or observed != instant(completion["observed_at"])
            or state.get("completed", {}).get(name) is None
        ):
            return {"status": "unverified", "complete": False}
        candidate = completion["candidate"]
        previous_class_version = completion.get("previous_class_version")
        previous_watermark_at = completion.get("previous_watermark_at")
    page_candidate = candidate["version"][0] == "page"
    page_stamp = page_time(payload)
    if (
        page_stamp is None or page_stamp.isoformat() != active["page_timestamp"]
        or (
            candidate["version"][0] == "class"
            and proof_version != candidate["version"][1]
        )
    ):
        return {"status": "version_unverified", "complete": False}
    observed_day = observed.date().isoformat()
    facts, stale_facts, complete, conflicting = verified_members_with_conflicts(
        payload, candidate["row_date"], observed_day,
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
    evidence = {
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
    }
    if conflicting:
        evidence["conflicting_members"] = [
            dict(zip(MEMBER_IDENTITY, identity)) for identity in sorted(conflicting)
        ]
    pool, current_entry = archive_visual_observation(
        args, "member_observations", observed, evidence,
    )
    timeline = reconcile_board_batches([
        (
            visual_instant(board["page_timestamp"]),
            visual_instant(board["observed_at"]),
            board,
        ) for board in pool["board_observations"]
    ])
    withheld = {
        "status": "partial", "complete": False, "changes": [], "members": [],
        "stale_members": [],
    }
    cutoff = timeline[-1].at if timeline else observed
    cutoff_parent = effective_parent_at(timeline, name, cutoff)
    target_row = cutoff_parent[1] if cutoff_parent[0] == "present" else None
    parent_inapplicable = target_row is not None and not target_row["applicable"]
    live_batches = live_hourly_batches(
        pool["member_observations"], timeline, name, observed,
    )
    live_obs = live_batches[observed][1]
    obs_reconciliation = (
        reconcile_class_scans(live_obs, target_row) if live_obs else None
    )
    incomplete_options = {
        "rechecking": rechecking,
        "previous_version": (previous_class_version, previous_watermark_at),
    }
    if current_entry not in live_obs:
        scopes = [member_scan_scope(scan) for scan in live_obs]
        live_complete = (
            obs_reconciliation is not None and obs_reconciliation[0]["complete"]
        )
        if rechecking and (
            parent_inapplicable or not live_complete
            or board_timeline_broke_scope(
                timeline, name, member_scan_scope(obs_reconciliation[0]),
                observed, cutoff,
            )
            or later_hourly_batch(
                live_batches, timeline, name, observed,
                [member_scan_scope(obs_reconciliation[0])],
                page_candidate=page_candidate, target_row=target_row,
            )[0] != observed
        ):
            completion_scope = (
                state["completed"][name], active["page_timestamp"],
                candidate["row_date"],
            )
            record_incomplete_scan(
                state, name, candidate, [*scopes, completion_scope],
                **incomplete_options,
            )
        elif scopes and (parent_inapplicable or not live_complete):
            record_incomplete_scan(state, name, candidate, scopes, **incomplete_options)
        return withheld
    obs_rec, _, _, _, obs_resolved, _ = obs_reconciliation
    obs_scopes = (
        [member_scan_scope(obs_rec)] if obs_resolved
        else [member_scan_scope(scan) for scan in live_obs]
    )
    latest_at, latest_scans = later_hourly_batch(
        live_batches, timeline, name, observed, obs_scopes,
        page_candidate=page_candidate, target_row=target_row,
    )
    reconciled, merged, conflicts, _, scope_resolved, _ = (
        obs_reconciliation if latest_at == observed
        else reconcile_class_scans(latest_scans, target_row)
    )
    reconciled_scope = member_scan_scope(reconciled)
    if parent_inapplicable or (scope_resolved and board_timeline_broke_scope(
        timeline, name, reconciled_scope, latest_at, cutoff,
    )):
        record_incomplete_scan(
            state, name, candidate, [member_scan_scope(scan) for scan in latest_scans],
            **incomplete_options,
        )
        return withheld
    complete = observed == latest_at and reconciled["complete"]
    if observed < latest_at or len(latest_scans) > 1:
        facts, stale_facts = {}, {}
        members, stale_members = [], []
        for identity, (kind, member, _) in merged.items():
            row = {key: value for key, value in member.items() if key != "observed_at"}
            fact = visual_member_record(row, latest_at.date().isoformat())
            if kind == "members":
                facts[identity] = fact
                members.append(row)
            else:
                stale_facts[identity] = fact
                stale_members.append(row)
        stale_members.sort(key=lambda row: tuple(row[key] for key in MEMBER_IDENTITY))
    if complete:
        effective_version = reconciled_scope[0]
        state["completed"][name] = effective_version
        state.setdefault("completed_dates", {})[name] = candidate["row_date"]
        state.setdefault("completed_at", {})[name] = observed.isoformat()
        kind, version = effective_version
        if kind == "class":
            record_class_version(
                state, name, class_marker(version, candidate["row_date"]),
                observed.isoformat(),
            )
        else:
            record_class_version(
                state, name, previous_class_version, previous_watermark_at,
            )
        active["candidates"].pop(name, None)
        active.get("page_completions", {}).pop(name, None)
        active.setdefault("completions", {})[name] = {
            "observed_at": observed.isoformat(), "candidate": candidate,
            "previous_class_version": previous_class_version,
            "previous_watermark_at": previous_watermark_at,
        }
    else:
        record_incomplete_scan(
            state, name, candidate, [member_scan_scope(scan) for scan in latest_scans],
            **incomplete_options,
        )
    previous, previous_stale, previous_complete = prior_members(
        args, name, candidate, latest_at,
    )
    result = {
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
    if conflicts:
        result["conflicting_members"] = member_conflict_rows({
            identity: latest_at.isoformat() for identity in conflicts
        })
    return result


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
        if (active_at := state.get("active", {}).get("observed_at")) is not None:
            state.setdefault("last_observed_at", active_at)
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
            state["last_observed_at"] = observed.isoformat()
    else:
        result = members_observation(state, args, payload, observed)
        if result["status"] in {"complete", "partial"} and (
            instant(state.get("last_observed_at")) or observed
        ) <= observed:
            state["last_observed_at"] = observed.isoformat()
    return result


def visual_object(raw):
    value = strict_json(raw)
    if not isinstance(value, dict):
        raise ValueError("visual input must be an object")
    return value


def hourly_state(fd, name):
    raw = read_nofollow_bytes(fd, name, missing_ok=True, private=True)
    return {} if raw is None else visual_object(raw)


def hourly_status(path):
    try:
        with open_nofollow_dir(path.parent) as fd:
            regular_file_stat(fd, path.name + ".lock")
            state = hourly_state(fd, path.name)
    except FileNotFoundError:
        state = {}
    return {"status": "login_security" if state.get("login_blocked") else "ready"}


def check_hourly_input_path(input_fd, input_name, info, state_fd, state_name):
    if any(
        identical_visual_files(input_fd, input_name, info, state_fd, name)
        for name in (state_name, state_name + ".lock")
    ):
        raise ValueError("visual input and state paths must differ")


def apply_hourly_input(args, slot, created, launch_error):
    if args.input is None:
        raise ValueError("visual evidence path is required")
    if not args.input.is_absolute() or ".." in args.input.parts:
        raise ValueError("visual input path is not canonical")
    with (
        open_nofollow_dir(args.input.parent) as input_fd,
        open_regular_file(input_fd, args.input.name) as (stream, info),
        ExitStack() as dirs,
    ):
        try:
            state_fd = dirs.enter_context(open_nofollow_dir(args.state.parent))
        except FileNotFoundError:
            state_fd = None
        if state_fd is not None:
            check_hourly_input_path(
                input_fd, args.input.name, info, state_fd, args.state.name,
            )
        # Validate input before creating missing state directories.
        payload = visual_object(read_visual_bytes(stream, info, private=True))
        observed = instant(payload.get("observed_at"))
        if not (observed and slot <= observed < slot + timedelta(hours=1)):
            raise ValueError("visual evidence is outside its slot")
        if observed < created:
            raise ValueError(launch_error)
        args.launched_at = created.isoformat()
        if state_fd is None:
            state_fd = dirs.enter_context(
                open_nofollow_dir(args.state.parent, create_missing=True),
            )
            check_hourly_input_path(
                input_fd, args.input.name, info, state_fd, args.state.name,
            )
        args.state_dir_fd = state_fd
        with locked_file_dir(state_fd, args.state.name + ".lock"):
            state = hourly_state(state_fd, args.state.name)
            result = apply_observation(state, args, payload, slot, observed)
            save_in_dir(state_fd, args.state.name, state)
            return result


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
        if (
            slot.minute or slot.second or slot.microsecond
            or visual_report_day(slot) != args.day
            or not re.fullmatch(r"[0-9a-f]{32}", args.launch)
        ):
            raise ValueError("invalid original report day, slot or launch")
        home = Path.home()
        root = home / ".local/share/trend-animals"
        receipt = scheduled_launch(home, root, args.day)
        if (
            args.state != root / "reports/_evidence/.hourly-visual.json"
            or receipt["launch"] != args.launch
        ):
            raise ValueError("host launch receipt does not match this hourly command")
        start, end = visual_report_window(args.day)
        created = datetime.fromtimestamp(receipt["created_ms"] / 1000, TAIPEI)
        launch_error = "visual observation predates or falls outside host launch"
        if not start <= created < end:
            raise ValueError(launch_error)
        result = (
            hourly_status(args.state) if args.action == "status"
            else apply_hourly_input(args, slot, created, launch_error)
        )
    except (OSError, ValueError, TypeError, AttributeError, OverflowError) as error:
        print(f"Hourly visual evidence rejected: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
