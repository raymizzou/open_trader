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
    applicable_class,
    archive_visual_observation,
    board_class_version,
    board_count_needs_reconciliation,
    board_text,
    board_timeline_broke_scope,
    count_reconciled,
    effective_parent_at,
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
    visual_board_row,
    visual_candidate_strength,
    visual_instant,
    visual_member_record,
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


def archive_board(args, board, observed, result):
    page_day = instant(result["page_timestamp"]).date().isoformat()
    raw_rows = board.get("rows")
    raw_rows = raw_rows if isinstance(raw_rows, list) else []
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
    version = board.get("board_version")
    page_evidence = next(
        board[key] for key in ("page_evidence", "head_evidence", "source")
        if board_text(board.get(key))
    )
    full_rows = full_board_rows(board) if result["status"] != "partial" else []
    complete = bool(rows) and bool(full_rows) and len(rows) == len(raw_rows)
    archive_visual_observation(args, "board_observations", observed, {
        **{key: board[key] for key in (
            "app", "page", "group", "head_evidence", "source", "applicability",
        ) if key in board},
        "header_count": board.get("header_count"),
        "tail_seen": board.get("tail_seen"),
        "tail_evidence": board.get("tail_evidence"),
        **reconciliation_fields(board),
        "page_timestamp": result["page_timestamp"],
        "page_timestamp_display": board.get("page_timestamp"),
        "board_version": result["page_timestamp"] if version is None else version,
        "page_update": result["page_update"],
        "page_evidence": page_evidence,
        "complete": complete,
        "roster_complete": bool(full_rows),
        **({"roster_names": [row["name"] for row in full_rows]} if full_rows else {}),
        "rows": rows,
    })


def class_marker(version, row_date):
    return [version, row_date]


def marker_matches_scope(marker, previous_page, scope):
    return isinstance(marker, list) and len(marker) == 2 and same_board_class_scope(
        ["class", marker[0]], previous_page, marker[1], *scope,
    )


def invalidate_partial_board_watermarks(state, raw_rows, names, current, page_day):
    previous_page = state.get("page_timestamp") or current
    completed = state.get("completed", {})
    completed_dates = state.get("completed_dates", {})
    for row in raw_rows:
        if not visual_board_row(row, page_day) or names.count(row["name"]) != 1:
            continue
        name, version, row_date = row["name"], row.get("version"), row["row_date"]
        key = ["class", version] if board_text(version) else ["page", current]
        scope = key, current, row_date
        completed_version = completed.get(name)
        if completed_version is not None and not same_board_class_scope(
            completed_version, previous_page, completed_dates.get(name), *scope,
        ):
            completed.pop(name)
            completed_dates.pop(name, None)
            state.get("class_versions", {}).pop(name, None)
        for field in ("prior_classes", "class_versions"):
            markers = state.get(field, {})
            if name in markers and not marker_matches_scope(
                markers[name], previous_page, scope,
            ):
                markers.pop(name)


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
    if previous_time is not None and updated < previous_time:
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
        and row["row_date"] <= page_day
    ]
    empty["publishable_classes"] = publishable
    old_versions = state.get("class_versions", {})
    first_baseline = previous_time is None
    if first_baseline:
        baseline = max(
            (value for value in daily_boards(args.state_dir_fd, args.day, observed)
             if page_time(value) <= updated),
            key=page_time,
            default=None,
        )
        if baseline is not None:
            first_baseline = False
            baseline_page = page_time(baseline)
            previous_time = baseline_page
            baseline_day = baseline_page.date().isoformat()
            baseline_observed = instant(baseline.get("observed_at"))
            baseline_rows = full_board_rows(baseline)
            old_versions = {
                row["name"]: class_marker(row["version"], row_date)
                for row in baseline_rows
                if board_text(row.get("source")) and board_text(row.get("version"))
                and (row_date := valid_date(row.get("row_date")))
                and row_date <= baseline_day
                and visual_candidate_strength(row.get("strength"))
                and row.get("indicator", "green") == "green"
                and baseline_observed is not None
                and baseline_day == baseline_observed.date().isoformat()
                and applicable_class(baseline, row, args.day, baseline_observed)
            }
            # A verified partial receipt establishes the previous page clock.
            # Only a closed roster can supply class watermarks.
            state.update(
                page_timestamp=previous_time.isoformat(), advanced=not baseline_rows,
                class_versions=old_versions,
                prior_classes={}, completed={}, completed_dates={},
            )
    rows = full_board_rows(board)
    if not rows:
        invalidate_partial_board_watermarks(state, raw_rows, names, current, page_day)
        return empty | {"status": "partial"}
    if updated != previous_time:
        state.update(
            page_timestamp=current, advanced=previous_time is not None,
            prior_classes=old_versions, class_versions={},
            completed={}, completed_dates={},
        )
    present = {row["name"] for row in rows}
    for field in ("completed", "completed_dates", "prior_classes", "class_versions"):
        watermarks = state.setdefault(field, {})
        for name in watermarks.keys() - present:
            del watermarks[name]
    completed_dates = state.get("completed_dates", {})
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
        if visual_board_row(row, page_day):
            if completed is not None and not already_completed:
                state["completed"].pop(name, None)
                completed_dates.pop(name, None)
                state["class_versions"].pop(name, None)
            if previous_class is not None and not already_known_prior:
                state["prior_classes"].pop(name, None)
            if name in state["class_versions"] and not marker_matches_scope(
                state["class_versions"][name], current, (key, current, row_date),
            ):
                state["class_versions"].pop(name)
        strength_eligible = visual_candidate_strength(row.get("strength"))
        is_candidate = (
            state["advanced"]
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
            marker is not None and row.get("indicator") == "green" and applicable
            and (
                (first_baseline and strength_eligible and update == "updated")
                or already_known_prior
                or already_completed
            )
        ):
            state["class_versions"][name] = marker
    state["active"] = dict(
        slot=args.slot, launch=args.launch, day=args.day,
        observed_at=observed.isoformat(), candidates=candidates, page_timestamp=current,
    )
    return empty | {
        "status": "current" if state["advanced"] else "baseline",
        "classes": classes, "candidates": list(candidates),
    }


FIELDS = ("temperature", "strength", "signals")


def visual_member_scope(proof):
    return proof.get("page") == "class_components" and board_text(proof.get("source"))


def verified_members(proof, row_date, observed_date=None):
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
    complete = (
        recorded_complete is not False and not conflicting
        and scanned_count == len(members)
        and count_reconciled(
            proof, proof.get("member_count"), scanned_count, allow_zero_visible=True,
        )
    )
    return facts, stale_facts, complete


def daily_boards(state_dir_fd, day, before):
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
        ):
            yield value


def comparison_proof_scope(proof, board, row_date, at, *, earlier=False):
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


def prior_members(args, name, candidate, observed):
    matching = []
    for board in daily_boards(args.state_dir_fd, args.day, observed):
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
        board_matching = []
        for proof in lists:
            if not isinstance(proof, dict) or proof.get("group") != name:
                continue
            at = instant(proof.get("observed_at"))
            if at is None or not start <= at < min(end, observed):
                continue
            scope = comparison_proof_scope(
                proof, board, row_date, at, earlier=at < board_observed,
            )
            if scope is not None and same_board_class_scope(*scope, *board_scope):
                board_matching.append((at, scope, verified_members(proof, row_date)))
        if board_matching:
            matching.append(board_matching)
    if not matching:
        return {}, {}, False
    latest_at = max(at for batch in matching for at, *_ in batch)
    latest = []
    for batch in matching:
        tied = [item for item in batch if item[0] == latest_at]
        if tied and not comparison_scopes_agree(scope for _, scope, _ in batch):
            return {}, {}, False
        latest.extend(tied)
    if not comparison_scopes_agree(scope for _, scope, _ in latest):
        return {}, {}, False
    merged, merged_stale = {}, {}
    complete_proofs = []
    for *_, (facts, stale_facts, complete) in latest:
        if complete:
            complete_proofs.append((facts, stale_facts, complete))
        for source, target in ((facts, merged), (stale_facts, merged_stale)):
            for identity, fact in source.items():
                if identity in target and not same_member_fact(target[identity], fact):
                    return {}, {}, False
                target[identity] = fact
    if merged.keys() & merged_stale.keys() or any(
        facts.keys() != merged.keys() or stale_facts.keys() != merged_stale.keys()
        for facts, stale_facts, _ in complete_proofs
    ):
        return {}, {}, False
    return complete_proofs[0] if complete_proofs else (merged, merged_stale, False)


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


def restore_class_version(state, name, previous):
    versions = state.setdefault("class_versions", {})
    if previous is None:
        versions.pop(name, None)
    else:
        versions[name] = previous


def reopen_completion(state, name, candidate, previous_class_version=None):
    active = state["active"]
    for field in ("completions", "page_completions"):
        active.get(field, {}).pop(name, None)
    active["candidates"][name] = candidate
    for field in ("completed", "completed_dates"):
        state.get(field, {}).pop(name, None)
    restore_class_version(state, name, previous_class_version)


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


def later_hourly_batch(batches, timeline, name, observed, scopes, *, page_candidate):
    for at in sorted(batches, reverse=True):
        if at <= observed:
            break
        parent, scans = batches[at]
        if not scans:
            continue
        scan_scopes = [member_scan_scope(scan) for scan in scans]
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
    facts, stale_facts, complete = verified_members(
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
    live_batches = live_hourly_batches(
        pool["member_observations"], timeline, name, observed,
    )
    live_obs = live_batches[observed][1]
    obs_reconciliation = (
        reconcile_class_scans(live_obs, target_row) if live_obs else None
    )
    if current_entry not in live_obs:
        if rechecking and (
            obs_reconciliation is None or not obs_reconciliation[0]["complete"]
            or board_timeline_broke_scope(
                timeline, name, member_scan_scope(obs_reconciliation[0]),
                observed, cutoff,
            )
            or later_hourly_batch(
                live_batches, timeline, name, observed,
                [member_scan_scope(obs_reconciliation[0])],
                page_candidate=page_candidate,
            )[0] != observed
        ):
            reopen_completion(state, name, candidate, previous_class_version)
        return withheld
    obs_rec, _, _, _, obs_resolved, _ = obs_reconciliation
    obs_scopes = (
        [member_scan_scope(obs_rec)] if obs_resolved
        else [member_scan_scope(scan) for scan in live_obs]
    )
    latest_at, latest_scans = later_hourly_batch(
        live_batches, timeline, name, observed, obs_scopes,
        page_candidate=page_candidate,
    )
    reconciled, merged, conflicts, _, scope_resolved, _ = (
        obs_reconciliation if latest_at == observed
        else reconcile_class_scans(latest_scans, target_row)
    )
    reconciled_scope = member_scan_scope(reconciled)
    if scope_resolved and board_timeline_broke_scope(
        timeline, name, reconciled_scope, latest_at, cutoff,
    ):
        if rechecking:
            reopen_completion(state, name, candidate, previous_class_version)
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
        kind, version = effective_version
        if kind == "class":
            marker = class_marker(version, candidate["row_date"])
        else:
            marker = previous_class_version
        restore_class_version(state, name, marker)
        active["candidates"].pop(name, None)
        active.get("page_completions", {}).pop(name, None)
        active.setdefault("completions", {})[name] = {
            "observed_at": observed.isoformat(), "candidate": candidate,
            "previous_class_version": previous_class_version,
        }
    elif rechecking:
        reopen_completion(state, name, candidate, previous_class_version)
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
