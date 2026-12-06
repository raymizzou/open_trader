"""Apply a single scheduled tab's visual evidence without accessing WeChat or APIs."""

import argparse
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
    applicable_class,
    archive_visual_observation,
    board_archive_entry,
    board_class_version,
    board_row_page_date,
    board_row_scope,
    board_text,
    board_timeline_broke_scope,
    canonical_page_timestamp,
    canonical_version_key,
    comparison_member_proof,
    comparison_proof_scope,
    comparison_snapshot,
    effective_parent_at,
    export_classes,
    formal_board_observations,
    formal_comparison_live,
    formal_comparison_member_entries,
    full_board_rows,
    has_verified_member_parent,
    identical_visual_files,
    live_member_scan,
    locked_file_dir,
    member_conflict_rows,
    member_scan_scope,
    merge_board_observations,
    merge_comparison_snapshots,
    merge_member_observations,
    next_resolved_parent,
    open_nofollow_dir,
    open_regular_file,
    page_time,
    partition_member_scans,
    read_formal_board_receipts,
    read_nofollow_bytes,
    read_visual_bytes,
    reconcile_board_batches,
    reconcile_class_scans,
    reconciliation_fields,
    regular_file_stat,
    same_board_class_scope,
    save_in_dir,
    scan_matches_parent_scope,
    strength_value,
    valid_date,
    validate_visual_pool,
    verified_members_with_conflicts,
    verified_timeline_parent_index,
    visual_board_row,
    visual_candidate_strength,
    visual_instant,
    visual_member_record,
    visual_member_scope,
    visual_observation_entry,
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


def board_page_snapshot(state):
    fields = (
        "page_timestamp", "advanced",
        *(field for related in WATERMARK_FIELDS.values() for field in related),
    )
    return {
        field: value.copy() if isinstance(value := state.get(field), dict) else value
        for field in fields if field in state
    }


def restore_board_page_snapshot(state):
    snapshot = state.pop("page_snapshot", {})
    state.pop("page_observed_at", None)
    state.pop("page_timestamp", None)
    state.pop("advanced", None)
    for related in WATERMARK_FIELDS.values():
        for field in related:
            state.pop(field, None)
    state.update(snapshot)


def reconcile_board_clock(state, preview, observed, earlier_page):
    same_instant = instant(state.get("page_observed_at")) == observed
    if preview.verified_page is not None:
        if instant(state.get("page_timestamp")) != preview.verified_page:
            if not same_instant:
                state["page_snapshot"] = board_page_snapshot(state)
            advance_board_watermarks(
                state, preview.verified_page.isoformat(),
                advanced=earlier_page is not None or state.get("advanced", False),
            )
            state["page_observed_at"] = observed.isoformat()
        return
    if same_instant and "page_snapshot" in state:
        restore_board_page_snapshot(state)
    if earlier_page is None:
        state["advanced"] = True
    replay_board_watermarks(state, preview)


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


def verified_archived_pool(state_dir_fd, day, launch, launched_at, receipts):
    try:
        with open_nofollow_dir(day, parent_fd=state_dir_fd) as fd:
            raw = read_nofollow_bytes(
                fd, "visual-evidence-pool.json", missing_ok=True,
                private=True, max_bytes=None,
            )
    except FileNotFoundError:
        return [], []
    if raw is None:
        return [], []
    pool = json.loads(raw)
    if launch is None:
        launch = pool.get("launch") if isinstance(pool, dict) else None
        if not isinstance(launch, str) or not re.fullmatch(r"[a-f0-9]{32}", launch):
            return [], []
        if receipts and receipts[0].proof["launch"] != launch:
            return [], []
    start, end = visual_report_window(day)
    validated = validate_visual_pool(
        pool, day, launch, start, end, launched_at,
        extra_boards=[
            entry for receipt in receipts
            for entry in formal_board_observations(receipt)
        ],
    )
    return validated["board_observations"], validated["member_observations"]


def archived_board_context(args, observed):
    launched_at = instant(args.launched_at)
    receipts = formal_receipts_in_dir(
        args.state_dir_fd, args.day, args.launch, launched_at,
    )
    archived, archived_members = verified_archived_pool(
        args.state_dir_fd, args.day, args.launch, launched_at, receipts,
    )
    boards = [entry for entry in archived if entry[1] <= observed]
    members = [entry for entry in archived_members if entry[1] <= observed]
    boards = merge_board_observations(
        boards, (
            entry for receipt in receipts
            for entry in formal_board_observations(receipt, cutoff=observed)
        ),
    )
    return boards, merge_member_observations(
        members, formal_comparison_member_entries(
            receipts, observed, launched_at, timeline=reconcile_board_batches(boards),
            hourly_members=members,
        ),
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
    current = instant(state.get("page_timestamp"))
    if batch.verified_page is not None and (
        current is None or batch.verified_page > current
    ):
        state["page_snapshot"] = board_page_snapshot(state)
        advance_board_watermarks(
            state, batch.verified_page.isoformat(), advanced=current is not None,
        )
        state["page_observed_at"] = batch.at.isoformat()
    if batch.roster is None:
        if batch.present_roster is not None:
            prune_board_watermarks(state, batch.present_roster - batch.conflicts)
        invalidate_partial_board_watermarks(
            state, batch.rows.values(), batch.conflicts,
            batch_page.isoformat(), batch_page.date().isoformat(),
        )
        return
    prune_board_watermarks(state, batch.roster - batch.conflicts)
    page = state.get("page_timestamp") or batch_page.isoformat()
    for name, row in batch.rows.items():
        version = row.get("version")
        row_date = valid_date(row.get("row_date"))
        scope = board_class_version(row, page), page, row_date
        previous = state.get("prior_classes", {}).get(name)
        if previous is not None:
            same_marker = (
                row_date and row_date <= batch_page.date().isoformat()
                and board_text(row.get("source")) and board_text(version)
                and previous == class_marker(version, row_date)
            )
            if not same_marker:
                clear_watermark(state, name, "prior_classes")
            elif (
                row.get("indicator") == "green"
                and row.get("applicable") is True
            ):
                record_class_version(state, name, previous, batch.at.isoformat())
        current = state.get("class_versions", {}).get(name)
        if current is not None and not marker_matches_scope(current, page, scope):
            clear_watermark(state, name, "class_versions")


def recover_board_baseline(state, args, observed, timeline):
    earlier_day = (date.fromisoformat(args.day) - timedelta(days=1)).isoformat()
    earlier = formal_receipts_in_dir(args.state_dir_fd, earlier_day)
    earlier_timeline = reconcile_board_batches([
        entry for receipt in earlier
        for entry in formal_board_observations(receipt, cutoff=observed)
    ])
    timeline = [*earlier_timeline, *timeline]
    if not timeline:
        return None
    seed = next((batch for batch in timeline if batch.verified_page is not None), None)
    if seed is None:
        state["advanced"] = True
        return None
    page, baseline_at = seed.verified_page, seed.at
    advanced = seed is not timeline[0] or seed.roster is None
    rows = () if advanced else seed.rows.values()
    page_day = page.date().isoformat()
    versions = {
        row["name"]: class_marker(row["version"], row_date)
        for row in rows
        if board_text(row.get("source")) and board_text(row.get("version"))
        and (row_date := valid_date(row.get("row_date"))) and row_date <= page_day
        and visual_candidate_strength(row.get("strength"))
        and row.get("indicator") == "green"
        and row.get("applicable") is True
    }
    # Only an agreed page seeds the clock. Class watermarks also need a closed roster.
    state.update(
        page_timestamp=page.isoformat(), advanced=advanced, class_versions=versions,
        page_observed_at=baseline_at.isoformat(), page_snapshot={},
        watermark_at=dict.fromkeys(versions, baseline_at.isoformat()),
        prior_classes={}, prior_watermark_at={},
        completed={}, completed_dates={}, completed_at={},
    )
    for batch in timeline:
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
    page_at = instant(state.get("page_observed_at"))
    tentative_page = page_at == observed
    saved_page = state.get("page_snapshot", {}) if tentative_page else state
    previous_time = instant(saved_page.get("page_timestamp"))
    boards, archived_members = archived_board_context(args, observed)
    earlier_timeline = reconcile_board_batches([
        item for item in boards if item[1] < observed
    ])
    archived_page = max(
        (
            batch.verified_page for batch in earlier_timeline
            if batch.verified_page is not None
        ),
        default=None,
    )
    if page_at is not None and page_at < observed:
        saved_batch = next(
            (batch for batch in earlier_timeline if batch.at == page_at), None,
        )
        if saved_batch is not None and saved_batch.verified_page != previous_time:
            restore_board_page_snapshot(state)
            for batch in earlier_timeline:
                if batch.at >= page_at:
                    replay_board_watermarks(state, batch)
            previous_time = instant(state.get("page_timestamp"))
            if previous_time is not None and (
                archived_page is None or previous_time > archived_page
            ):
                restore_board_page_snapshot(state)
                previous_time = None
    if previous_time is None and not tentative_page:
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
    if observation in boards and state.get("active"):
        return empty | {"status": "board_already_observed"}
    if observation not in boards:
        boards.append(observation)
    preview_timeline = reconcile_board_batches(boards)
    preview_batch = preview_timeline[-1]
    reconcile_board_clock(state, preview_batch, observed, previous_time)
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
    if not rows or preview_batch.verified_page is None:
        if preview_batch.verified_page is None:
            state.pop("active", None)
        archive_visual_observation(args, "board_observations", observed, preview_entry)
        return empty | {"status": "partial"}
    if preview_batch.roster is not None:
        prune_board_watermarks(state, preview_batch.roster)
    else:
        for field in ("prior_classes", "class_versions", "completed",
                      "completed_dates", "completed_at", "watermark_at"):
            state.setdefault(field, {})
    completed_dates = state.get("completed_dates", {})
    candidates, classes, restored_completions = {}, [], {}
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
                if instant(archived["observed_at"]) == observed:
                    restored_completions[name] = {
                        "observed_at": archived["observed_at"],
                        "candidate": {"version": key, "row_date": row_date},
                        "previous_class_version": state["class_versions"].get(name),
                        "previous_watermark_at": state["watermark_at"].get(name),
                    }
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
        **({"completions": restored_completions} if restored_completions else {}),
    )
    archive_visual_observation(args, "board_observations", observed, preview_entry)
    return empty | {
        "status": "current" if state["advanced"] else "baseline",
        "classes": classes, "candidates": list(candidates),
    }


FIELDS = ("temperature", "strength", "signals")


def daily_formal_receipts(state_dir_fd, day, *, launch=None, launched_at=None):
    for report_day in (day, (date.fromisoformat(day) - timedelta(days=1)).isoformat()):
        same_day = report_day == day
        yield from formal_receipts_in_dir(
            state_dir_fd, report_day, launch if same_day else None,
            launched_at if same_day else None,
        )


def formal_receipts_in_dir(state_dir_fd, day, launch=None, launched_at=None):
    try:
        with open_nofollow_dir(day, parent_fd=state_dir_fd) as fd:
            return read_formal_board_receipts(fd, day, launch, launched_at)
    except FileNotFoundError:
        return []


def comparison_scopes_agree(scopes):
    return all(
        same_board_class_scope(*first, *second)
        or same_board_class_scope(*second, *first)
        for first, second in combinations(scopes, 2)
    )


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


def verified_comparison_parent(name, at, proof, scope, parents, timeline):
    version_key, page, row_date = scope
    scan = {"group": name, "row_date": row_date, "page_timestamp": page,
            "version_key": version_key}
    if version_key[0] == "class":
        scan["class_version"] = version_key[1]
    if "slot" in proof:
        scan["slot"] = proof["slot"]
    parent = effective_parent_at(timeline, name, at)
    if not formal_comparison_live(scan, parent):
        return False
    if has_verified_member_parent(parents, scan, at):
        return True
    raw_key = proof.get("version_key")
    page_key = ["page", canonical_page_timestamp(page)]
    return (
        raw_key is not None and canonical_version_key(raw_key) == page_key
        and has_verified_member_parent(
            parents, scan | {"version_key": page_key, "class_version": None}, at,
        )
    )


def eligible_comparison_receipts(
    receipts, current_day, name, candidate_date, observed, launched_at,
):
    for receipt in receipts:
        if receipt.observed >= observed:
            continue
        board, completed_at = receipt.proof, receipt.completed
        day = board["report_date"]
        rows = [
            row
            for row in board["rows"]
            if isinstance(row, dict) and row.get("name") == name
        ]
        if len(rows) != 1:
            continue
        row, = rows
        row_date = valid_date(row.get("row_date"))
        if row_date is None or row_date > candidate_date:
            continue
        lists = board.get("hourly_comparison_members", [])
        if not isinstance(lists, list):
            continue
        board_page = page_time(board).isoformat()
        board_scope = board_class_version(row, board_page), board_page, row_date
        board_observed = receipt.observed
        start, end = visual_report_window(day)
        if day == current_day and launched_at is not None:
            start = max(start, launched_at)
        observations = []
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
                observations.append((at, proof, scope))
        if observations:
            yield receipt, observations


def prior_members(args, name, candidate, observed):
    matching = []
    launched_at = instant(getattr(args, "launched_at", None))
    receipts = list(daily_formal_receipts(
        args.state_dir_fd, args.day, launch=args.launch, launched_at=launched_at,
    ))
    comparisons = list(eligible_comparison_receipts(
        receipts, args.day, name, candidate["row_date"], observed, launched_at,
    ))
    if not comparisons:
        return {}, {}, False
    formal_boards = [
        entry for receipt in receipts if receipt.observed < observed
        for entry in formal_board_observations(receipt, cutoff=observed)
    ]
    receipts_by_day = {}
    for receipt in receipts:
        receipts_by_day.setdefault(receipt.proof["report_date"], []).append(receipt)
    hourly_boards, hourly_scans = [], []
    previous_day = (date.fromisoformat(args.day) - timedelta(days=1)).isoformat()
    for day in (previous_day, args.day):
        same_day = day == args.day
        try:
            boards, scans = verified_archived_pool(
                args.state_dir_fd, day, args.launch if same_day else None,
                launched_at if same_day else None, receipts_by_day.get(day, ()),
            )
        except OSError:
            return {}, {}, False
        hourly_boards.extend(item for item in boards if item[1] < observed)
        hourly_scans.extend(item for item in scans if item[1] < observed)
    all_boards = merge_board_observations(hourly_boards, formal_boards)
    timeline = reconcile_board_batches(all_boards)
    parents = verified_timeline_parent_index(timeline)
    for receipt, proofs in comparisons:
        observations = []
        for at, proof, scope in proofs:
            if verified_comparison_parent(name, at, proof, scope, parents, timeline):
                snapshot = comparison_snapshot(proof, scope[2])
                observations.append((at, (scope,), snapshot, receipt.observed))
        board_observed = receipt.observed
        scopes = tuple(scopes[0] for _, scopes, _, _ in observations)
        if observations and not comparison_scopes_agree(scopes):
            matching.append((
                max(item[0] for item in observations), scopes, None, board_observed,
            ))
        else:
            matching.extend(observations)
    if not matching:
        return {}, {}, False
    latest_at = max(item[0] for item in matching)
    latest = [item for item in matching if item[0] == latest_at]
    latest_scopes = [scope for _, scopes, _, _ in latest for scope in scopes]
    if any(item[2] is None for item in latest) or not comparison_scopes_agree(
        latest_scopes,
    ):
        return {}, {}, False
    if any(
        batch.present_roster is not None and name not in batch.present_roster
        for batch in timeline if latest_at < batch.at < observed
    ):
        return {}, {}, False
    selected = []
    for at, scopes, snapshot, board_obs in matching:
        if not comparison_scopes_agree([*latest_scopes, *scopes]):
            continue
        if at < latest_at and any(
            board_timeline_broke_scope(timeline, name, scope, at, latest_at)
            for scope in scopes
        ):
            continue
        selected.append((at, scopes, snapshot, board_obs))
    if not comparison_scopes_agree(
        [*latest_scopes, *(scope for _, scopes, _, _ in selected for scope in scopes)],
    ):
        return {}, {}, False
    by_time, scopes_by_time, receipt_at_by_time = {}, {}, {}
    for at, scopes, snapshot, board_obs in selected:
        by_time.setdefault(at, []).append(snapshot)
        scopes_by_time.setdefault(at, []).extend(scopes)
        receipt_at_by_time[at] = max(receipt_at_by_time.get(at, at), board_obs)
    for _, at, scan in hourly_scans:
        if (
            at not in by_time or scan["group"] != name
            or not live_member_scan(scan, timeline)
        ):
            continue
        scan_scope = member_scan_scope(scan)
        scan_page_date = (
            canonical_page_timestamp(scan["page_timestamp"]), scan["row_date"],
        )
        parent = effective_parent_at(timeline, name, at)
        if (
            parent[0] == "present" and not board_text(parent[1].get("version"))
            and scan_scope[0][0] == "class"
            and not comparison_scopes_agree([*scopes_by_time[at], scan_scope])
        ):
            resolution = next((
                row for batch in timeline if at < batch.at <= receipt_at_by_time[at]
                and (row := batch.rows.get(name)) is not None
                and board_row_page_date(row) == scan_page_date
                and board_text(row.get("version"))
            ), None)
            if resolution is not None:
                resolved_scope = board_row_scope(resolution)
                if not same_board_class_scope(*scan_scope, *resolved_scope) and all(
                    same_board_class_scope(*kept, *resolved_scope)
                    for kept in scopes_by_time[at]
                ):
                    continue
        if not comparison_scopes_agree([
            *latest_scopes, *scopes_by_time[at], scan_scope,
        ]):
            by_time[at].append(None)
            continue
        proof = comparison_member_proof(scan)
        snapshot = comparison_snapshot(proof, scan["row_date"])
        if snapshot is not None:
            # Hourly evidence can dispute a formal roster without certifying it.
            facts, stale, _, roster_closed = snapshot
            snapshot = facts, stale, False, roster_closed
        by_time[at].append(snapshot)
    merged = replay_comparison_receipt(by_time)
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
    boards = [
        (
            visual_instant(board["page_timestamp"]),
            visual_instant(board["observed_at"]),
            board,
        ) for board in pool["board_observations"]
    ]
    launched_at = instant(args.launched_at)
    receipts = formal_receipts_in_dir(
        args.state_dir_fd, args.day, args.launch, launched_at,
    )
    boards = merge_board_observations(boards, (
        entry for receipt in receipts
        for entry in formal_board_observations(receipt, cutoff=observed)
    ))
    timeline = reconcile_board_batches(boards)
    withheld = {
        "status": "partial", "complete": False, "changes": [], "members": [],
        "stale_members": [],
    }
    cutoff = timeline[-1].at if timeline else observed
    cutoff_parent = effective_parent_at(timeline, name, cutoff)
    target_row = cutoff_parent[1] if cutoff_parent[0] == "present" else None
    parent_inapplicable = target_row is not None and not target_row["applicable"]
    hourly_members = [
        (page_time(scan), instant(scan["observed_at"]), scan)
        for scan in pool["member_observations"]
    ]
    merged_members = merge_member_observations(
        hourly_members, formal_comparison_member_entries(
            receipts, observed, launched_at, timeline=timeline,
            hourly_members=hourly_members,
        ),
    )
    live_batches = live_hourly_batches(
        (scan for _, _, scan in merged_members), timeline, name, observed,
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
        active = state.get("active")
        if active and (
            instant(active.get("observed_at")) != observed
            or active.get("completions") or active.get("page_completions")
            or active.get("members_observed")
            or (instant(state.get("last_observed_at")) or observed) != observed
        ):
            return empty | {"status": "board_already_observed"}
        result = board_observation(state, args, payload, observed)
        if result["status"] in {"baseline", "current", "partial"} and (
            instant(state.get("last_observed_at")) or observed
        ) <= observed:
            state["last_observed_at"] = observed.isoformat()
    else:
        result = members_observation(state, args, payload, observed)
        if result["status"] in {"complete", "partial"}:
            if isinstance(state.get("active"), dict):
                state["active"]["members_observed"] = True
            if (instant(state.get("last_observed_at")) or observed) <= observed:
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
