"""Apply a single scheduled tab's visual evidence without accessing WeChat or APIs."""

import argparse
import hashlib
import hmac
import json
import os
import re
import sys
import uuid
from collections import Counter
from contextlib import ExitStack
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from time import sleep
from types import SimpleNamespace
from unicodedata import normalize
from zoneinfo import ZoneInfo

from collection import (
    board_rows,
    board_text,
    check_evidence_path,
    count_reconciled,
    save,
    state_lock,
    strength_value,
    valid_date,
    validate_targets,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from trend_v3.candidate_channel import classify_candidate_channel  # noqa: E402
from trend_v3.class_versions import (  # noqa: E402
    same_class_version,
    same_scan_version,
    version_scope,
)
from trend_v3.collection_recovery import (  # noqa: E402
    PageCheckpointStore,
    btc_checkpoint_scope,
    build_same_edition_reuse_plan,
    capture_bytes,
    capture_frame_name,
    daily_pool_dir,
    daily_pool_has_records,
    load_daily_pool,
    load_daily_pool_with_files,
    raw_scan_complete,
    read_pool_records,
    require_capture_dir,
    same_checkpoint_binding,
    staged_frame_paths,
    sync_capture_directory,
    verify_committed_frame,
    verify_staged_frame,
    write_capture_sidecar,
    write_committed_frame,
    write_pool_record,
)
from trend_v3.daily_class_store import (  # noqa: E402
    DailyJsonCorruptError,
    committed_operation_binding,
    inspect_daily_json,
    inspect_unsealed_commit,
    load_interrupted_writer_pool,
    load_rebuild_pool,
    load_sealed_pool_baseline,
    record_held_observations,
    safe_identity,
    sync_classes,
    validate_class_snapshot,
)
from trend_v3.held_watch import (  # noqa: E402
    CN_STOCK_MARKETS,
    held_stock_session,
    hk_held_symbol,
    read_held_watch,
)
from trend_v3.market_calendars import (  # noqa: E402
    builtin_applicability,
    cash_calendar_market,
    market_component_floor,
)
from trend_v3.paper_authority import (  # noqa: E402
    HEX_SHA,
    REVISION,
    latest_report,
    private_bytes,
    read_json,
    require_private_dir,
    scheduled_launch,
    strict_json,
)
from trend_v3.paper_evidence import (  # noqa: E402
    BRIDGE_MARKETS,
    TEMPERATURES,
    a_share_symbol,
    group_counts,
    option_series_opening_eligible,
    parent_temperature_direction_ok,
    parse_row_signals,
    product_for,
    report_window_start,
    section_index_matches,
    sections_read_to_threshold,
    strength_meets_direction,
    strength_score,
)
from trend_v3.paper_evidence import identity as evidence_identity  # noqa: E402
from trend_v3.paper_facts import (  # noqa: E402
    FactsMissing,
    crypto_query_code,
    hourly_scan_is_later,
    observation_product,
)
from trend_v3.paper_visual_revision import (  # noqa: E402
    FRAME_FIELDS,
    OBSERVATIONS,
    bound_visual_pair,
    directory_ambiguous_names,
    directory_has_ambiguous_names,
    frame_path,
    original_index,
    verify_frame,
    write_capture_file,
)

TAIPEI = ZoneInfo("Asia/Taipei")
PROBE_LOCK_ATTEMPTS = 50
PROBE_LOCK_DELAY = 0.1
LOGIN_NOTICE = (
    "微信需要重新登录，趋势动物读榜已暂停。"
    "常规恢复未完成时，主机会在后续整点继续检查。"
)
LOGIN_HARD_STOP_NOTICE = (
    "微信出现安全验证，趋势动物读榜已暂停。"
    "请在官方微信处理验证并打开趋势动物Pro。"
)


def instant(value):
    try:
        observed = datetime.fromisoformat(value)
        return observed.astimezone(TAIPEI) if observed.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def collector_release_identity():
    release = Path(__file__).resolve().parents[3].parent.parent
    if (
        release.parent.parts[-3:] == (".config", "trend-animals", "skill-releases")
        and HEX_SHA.fullmatch(release.name)
    ):
        return release.name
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
    if indicator == "flashing_yellow":
        return "updating"
    if not today:
        return "stale"
    if indicator == "green":
        return "updated"
    return "unknown"


def settled_indicator(row):
    return row.get("indicator") in (None, "green")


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
        and all(
            isinstance(row, dict) and board_text(row.get("name"))
            and row["name"] == row["name"].strip()
            for row in rows
        )
        and len({row["name"] for row in rows}) == len(rows)
        and count_reconciled(board, board.get("header_count"), len(rows))
    ):
        return rows
    return []


def class_version_key(row, page):
    version = row.get("version")
    if board_text(version) and board_text(row.get("source")):
        return ["class", version]
    return ["page", page]


def direction_epoch_state(entries):
    """Return the latest board order, scope, and start of the current epoch."""
    buckets = {}
    for observed_at, page, complete, direction, row_key, row_date in entries:
        order = (instant(observed_at), instant(page))
        buckets.setdefault(order, []).append(
            (complete, direction, tuple(row_key), row_date),
        )
    latest_order = (None, None)
    latest_scope = (None, None, None)
    latest_group = None
    since = None
    for observed_at, page in sorted(buckets):
        scopes = {}
        for complete, direction, version, row_date in buckets[observed_at, page]:
            if version[0] == "page" and not complete:
                version = latest_scope[1] or version
            group = (direction, version_scope(version, row_date), row_date)
            scopes[group] = (direction, version, row_date)
        latest_order = (observed_at.isoformat(), page.isoformat())
        if len(scopes) == 1:
            [(group, scope_key)] = scopes.items()
            if group != latest_group:
                since = latest_order[0] if scope_key[0] is not None else None
            latest_group, latest_scope = group, scope_key
        else:
            latest_scope = (None, None, None)
            latest_group = None
            since = None
    return latest_order, latest_scope, since


def board_withdrawal_epoch(observed, page):
    return [observed, page, True, None, ["page", page], None]


def valid_market_calendar(market, target, proof, report_day, observed):
    if (
        not board_text(market) or market.strip().upper() == "UNKNOWN"
        or target is None or report_day is None or not isinstance(proof, dict)
    ):
        return False
    try:
        validate_targets(report_day, {
            "targets": {market: target}, "target_evidence": {market: proof},
        }, require_proof=(market,))
    except (TypeError, ValueError):
        return False
    if "observed_at" in proof:
        at = instant(proof["observed_at"])
        return at is not None and observed is not None and at <= observed
    return True


def verified_market_calendar(board, market, report_day, observed):
    scope = board.get("applicability")
    if (
        not board_text(market) or market.strip().upper() == "UNKNOWN"
        or not isinstance(scope, dict)
    ):
        return None, None
    family = cash_calendar_market(market)
    if any(
        cash_calendar_market(label) == family
        for label in explicit_calendar_withdrawals(board)
    ):
        return None, None
    targets, proofs = scope.get("targets"), scope.get("target_evidence")
    if not isinstance(targets, dict) or not isinstance(proofs, dict):
        return None, None
    matched_days, matched_proofs = set(), {}
    for label, target in targets.items():
        if not board_text(label) or cash_calendar_market(label) != family:
            continue
        proof = proofs.get(label)
        if valid_market_calendar(label, target, proof, report_day, observed):
            matched_days.add(target)
            matched_proofs[label] = proof
    if len(matched_days) != 1:
        return None, None
    target = matched_days.pop()
    proof = close_floor_proof(matched_proofs, market, target, report_day, observed)
    if proof is None:
        proof = matched_proofs.get(market, next(iter(matched_proofs.values())))
    return target, proof


def verified_market_target(board, market, report_day, observed):
    target, _ = verified_market_calendar(board, market, report_day, observed)
    return target


def calendar_evidence_for_targets(board, targets):
    if not targets:
        return {}
    proofs = board["applicability"].get("target_evidence")
    if not isinstance(proofs, dict):
        return {}
    return {
        market: proof for market, target in targets.items()
        if target is not None
        and isinstance(proof := proofs.get(market), dict)
        and proof.get("state") == "verified"
    }


def close_market_proofs(proofs, market):
    if not isinstance(proofs, dict) or market is None:
        return {}
    family = cash_calendar_market(market)
    return {
        label: proof for label, proof in proofs.items()
        if cash_calendar_market(label) == family
    }


def merge_calendar_families(values, updates, withdrawn):
    replaced = withdrawn | set(map(cash_calendar_market, updates))
    return without_calendar_families(values, replaced) | without_calendar_families(
        updates, withdrawn,
    )


def explicit_calendar_withdrawals(board):
    scope = board.get("applicability")
    if not isinstance(scope, dict) or not isinstance(scope.get("targets"), dict):
        return set()
    targets = scope["targets"]
    markets = scope.get("explicit_withdrawals", list(targets))
    if not isinstance(markets, list):
        return set()
    proofs = scope.get("target_evidence")
    proofs = proofs if isinstance(proofs, dict) else {}
    return {
        market for market in markets
        if board_text(market) and market != "BOARD"
        and market in targets and targets[market] is None
        and (
            (proof := proofs.get(market)) is None
            or isinstance(proof, dict) and proof.get("state") in (None, "unknown")
        )
    }


def without_calendar_families(values, families):
    return {market: value for market, value in values.items()
            if cash_calendar_market(market) not in families}


def calendar_days_by_family(targets):
    days = {}
    for market, target_day in targets.items():
        days.setdefault(cash_calendar_market(market), set()).add(target_day)
    return days


def conflicting_calendar_families(board, report_day, observed):
    scope = board.get("applicability")
    if not isinstance(scope, dict):
        return set()
    targets, proofs = scope.get("targets"), scope.get("target_evidence")
    if not isinstance(targets, dict) or not isinstance(proofs, dict):
        return set()
    verified = {
        label: target for label, target in targets.items()
        if board_text(label) and label != "BOARD"
        and valid_market_calendar(
            label, target, proofs.get(label), report_day, observed,
        )
    }
    return {family for family, days in calendar_days_by_family(verified).items()
            if len(days) > 1}


def invalidated_calendar_families(board):
    board = board or {}
    return set(board.get("withdrawn_calendar_families", ())) | set(
        board.get("conflicting_calendar_families", ())
    )


def close_floor_proof(
    proofs, market, target, report_day, observed, *, proof_times=None,
):
    verified = {
        market_component_floor(market, target, proof=proof): proof
        for label, proof in close_market_proofs(proofs, market).items()
        if valid_market_calendar(
            label, target, proof, report_day,
            instant(proof_times.get(label)) if proof_times is not None else observed,
        )
    }
    dated_floors = [floor for floor in verified if floor is not None]
    return verified.get(max(dated_floors, default=None))


def with_builtin_applicability(payload, day, *, enabled):
    explicit = payload.get("applicability", {})
    if not isinstance(explicit, dict):
        return payload
    if not enabled and explicit.get("builtin") is not True:
        return payload
    operator_withdrawals = explicit_calendar_withdrawals(payload)
    base = builtin_applicability(day)
    override_families = {
        cash_calendar_market(market)
        for field in ("targets", "target_evidence")
        if isinstance(explicit.get(field), dict)
        for market in explicit[field] if board_text(market)
    }
    resolved = {"explicit_withdrawals": sorted(operator_withdrawals)}
    for key in ("targets", "target_evidence"):
        override = explicit.get(key, {})
        resolved[key] = (
            without_calendar_families(base[key], override_families) | override
            if isinstance(override, dict) else override
        )
    if operator_withdrawals:
        proofs = resolved["target_evidence"]
        resolved["target_evidence"] = (
            (proofs if isinstance(proofs, dict) else {})
            | {market: {"state": "unknown"} for market in operator_withdrawals}
        )
    return payload | {"applicability": resolved}


def with_crypto_member_codes(payload):
    members = payload.get("members")
    if not isinstance(members, list):
        return payload
    equity_codes = {
        "CN": r"[0-9]{6}\.(?:SH|SZ)",
        "HK": r"[0-9]{4,5}\.HK",
        "US": r"[A-Z]{1,5}",
    }

    def with_code(row):
        if isinstance(row, dict):
            if (
                payload.get("page") == CRYPTO_COMPONENTS
                and row.get("row_type") == "instrument"
            ):
                row = row | {"market": "CRYPTO", "instrument_type": "crypto"}
            market = row.get("market")
            kind = row.get("instrument_type")
            instrument_id = row.get("instrument_id")
            if (
                row.get("code") in (None, "")
                and board_text(market)
                and BRIDGE_MARKETS.get(market, market) == "CRYPTO"
                and observation_product(kind, "CRYPTO") == "crypto"
                and board_text(instrument_id)
            ):
                return row | {"code": instrument_id}
            if row.get("code") in (None, "") and board_text(market):
                exchange = BRIDGE_MARKETS.get(market, market)
                pattern = equity_codes.get(exchange)
                if (pattern and observation_product(kind, exchange) in {"stock", "etf"}
                        and isinstance(instrument_id, str)
                        and re.fullmatch(pattern, instrument_id)):
                    return row | {"code": instrument_id}
            if (
                market == "CN" and kind == "stock" and isinstance(instrument_id, str)
                and re.fullmatch(r"[0-9]{6}\.(?:SH|SZ)", instrument_id)
                and row.get("code") == f"CN.{instrument_id[:6]}"
            ):
                return row | {"code": instrument_id}
        return row

    self_row = payload.get("self_row")
    if isinstance(self_row, dict) and self_row.get("row_type") == "instrument":
        payload = payload | {"self_row": with_code(self_row)}
    return payload | {"members": [with_code(row) for row in members]}


def verified_market_targets(board, report_day, observed):
    scope = board.get("applicability")
    targets = scope.get("targets") if isinstance(scope, dict) else None
    if not isinstance(targets, dict):
        return {}
    return {
        market: target for market in targets
        if (target := verified_market_target(board, market, report_day, observed))
        is not None
    }


def declared_member_targets(board, report_day, observed):
    scope = board.get("applicability")
    if not isinstance(scope, dict):
        return {}
    verified = verified_market_targets(board, report_day, observed)
    declared = set(verified)
    for field in ("targets", "target_evidence"):
        entries = scope.get(field)
        if isinstance(entries, dict):
            declared.update(market for market in entries if board_text(market))
    return {market: verified.get(market) for market in sorted(declared)}


def is_explicit_composite(row):
    return "market" in row and row["market"] is None


def class_target_dates(board, row, report_day, observed):
    if is_explicit_composite(row):
        return set(verified_market_targets(board, report_day, observed).values())
    market = row.get("market")
    if not board_text(market):
        return set()
    target = verified_market_target(board, market, report_day, observed)
    return {target} if target is not None else set()


def row_update_status(board, row, report_day, updated, observed):
    indicator = row.get("indicator")
    if not board_text(row.get("source")) or indicator not in (
        None, "green", "flashing_yellow",
    ):
        return "unknown"
    if indicator == "flashing_yellow":
        return "updating"
    if updated is None or observed is None or updated > observed:
        return "stale"
    page_day = updated.date().isoformat()
    row_date = valid_date(row.get("row_date"))
    targets = class_target_dates(board, row, report_day, observed)
    if not targets or row_date is None or row_date > page_day:
        return "unknown"
    if row_date in targets:
        return "updated" if indicator == "green" else "unknown"
    if is_explicit_composite(row) and row_date < max(targets):
        if page_day < min(targets):
            return "stale"
        return "updated" if indicator == "green" else "unknown"
    if row_date < min(targets):
        return "stale"
    return "unknown"


def composite_lags_target(row, latest_target):
    row_date = valid_date(row.get("row_date"))
    return (
        is_explicit_composite(row) and row_date is not None
        and latest_target is not None and row_date < latest_target
    )


def applicable_class(board, row, report_day, observed):
    """Use the original-day verified calendar for this row's proven market.

    Page clocks, green dots and newer child quotes cannot supply a parent day.
    Observation-only legacy payloads remain readable but authorize no actions.
    """
    updated = page_time(board)
    if updated is None or observed is None or updated > observed:
        return False
    row_date = valid_date(row.get("row_date"))
    return (
        row_date in class_target_dates(board, row, report_day, observed)
        and row_date <= updated.date().isoformat()
    )


def has_verified_date_conflict(board, row, report_day, updated, observed):
    if not board_text(row.get("source")):
        return False
    row_date = valid_date(row.get("row_date"))
    if row_date is None:
        return False
    targets = class_target_dates(board, row, report_day, observed)
    return (
        (bool(targets) and row_date not in targets)
        or row_date > updated.date().isoformat()
    )


def threshold_strength(strength):
    return strength_meets_direction(strength, "long") or strength_meets_direction(
        strength, "short",
    )


def board_temperature(value):
    return value if value in TEMPERATURES else None


def strength_direction(strength):
    return "long" if strength_meets_direction(strength, "long") else "short"


def parent_temperature_eligible(strength, row, *, require_temperature=False):
    if not threshold_strength(strength):
        return False
    if "temperature" not in row and not require_temperature:
        return parse_row_signals(row)[0]
    return parent_temperature_direction_ok(
        row.get("temperature"), strength_direction(strength), row,
    )


def verified_parent_direction(row):
    strength = strength_value(row.get("strength"))
    if parent_temperature_eligible(strength, row, require_temperature=True):
        return strength_direction(strength)
    return None


def row_disqualified_without_strength(row):
    if not parse_row_signals(row)[0]:
        return True
    return "temperature" in row and not any(
        parent_temperature_direction_ok(row["temperature"], direction, row)
        for direction in ("long", "short")
    )


def latest_close_floor(
    pairs, group, report_day, observed, proofs, prior_proofs=None, *, proof_times=None,
):
    floors = []
    for market, target in pairs:
        if not valid_date(target):
            continue
        matching = close_market_proofs(proofs, market)
        proof = close_floor_proof(
            matching or prior_proofs, market, target, report_day, observed,
            proof_times=proof_times if matching else None,
        )
        if floor := market_component_floor(market, target, group=group, proof=proof):
            floors.append(floor)
    return max(floors, default=None)


def manifest_page_record(progress, market):
    dates = [[market, progress["row_date"]]] if market is not None else progress.get(
        "manifest_member_dates", progress.get("member_dates", []),
    )
    return [progress["page_timestamp"], dates]


def revalidate_pending_scan(progress, *, records_key):
    manifest = instant(progress["page_timestamp"])
    if manifest is None or manifest > instant(progress["observed_at"]):
        return False
    records = progress.setdefault(records_key, {})
    for child in list(progress["completed"]):
        record = records.get(child)
        if record is None or instant(record[0]) is None:
            progress["completed"].remove(child)
            records.pop(child, None)
    return True


def clear_completion(state, scope, name, *, retain_class_completion=False):
    for index in (
        "completed", "completed_dates", "completed_member_targets",
        "completed_directions", "completed_manifest_at",
        "completed_page_records", "completed_page_stamps", "completed_member_dates",
    ):
        state.get(index, {}).pop(name, None)
    scope.get("class_member_targets", {}).pop(name, None)
    scope.get("member_watermarks", {}).pop(name, None)
    if not retain_class_completion:
        scope.get("class_completed_records", {}).pop(name, None)
        scope.get("class_completed_stamps", {}).pop(name, None)
        scope.get("class_completed_directions", {}).pop(name, None)


def completed_matches(
    state, name, key, row_date, member_targets=None, *,
    direction=None, close_valid=True,
):
    completed_date = state.get("completed_dates", {}).get(name)
    return (
        close_valid and completed_date == row_date
        and same_class_version(
            state.get("completed", {}).get(name), completed_date, key, row_date,
        )
        and state.get("completed_directions", {}).get(name) == direction
    )


def completed_date_corrected(state, name, row_date):
    completed_date = state.get("completed_dates", {}).get(name)
    return completed_date is not None and completed_date != row_date


def prior_completion_direction(scope, name, key, row_date):
    binding = scope.get("class_completed_directions", {}).get(name)
    if binding and binding[1] == row_date and same_class_version(
        *binding[:2], key, row_date,
    ):
        return binding[2]
    return None


def pending_class_matches(item, key, row_date):
    return item.get("row_date") == row_date and same_class_version(
        item.get("version"), item.get("row_date"), key, row_date,
    )


def drilldown_candidate(state, row, updated, key, row_date, *, require_temperature):
    if not (
        board_text(row.get("source")) and settled_indicator(row)
        and row_date is not None and row_date <= updated.date().isoformat()
        and parent_temperature_eligible(
            strength_value(row.get("strength")), row,
            require_temperature=require_temperature,
        )
    ):
        return None
    direction = strength_direction(strength_value(row.get("strength")))
    if completed_matches(state, row["name"], key, row_date, direction=direction):
        return None
    return {
        "version": key, "row_date": row_date, "market": row.get("market"),
        "direction": direction,
        "parent_temperature_verified": verified_parent_direction(row) is not None,
        "explicit_composite": is_explicit_composite(row),
    }


def class_drilldown_decision(
    state, board, row, report_day, updated, observed, *,
    key, update, member_targets=None, require_temperature=False,
    close_valid=True, reason=None, candidate=None, resuming=False, partial=False,
):
    name = row["name"]
    row_date = valid_date(row.get("row_date"))
    direction = verified_parent_direction(row)
    if candidate is not None and reason is None:
        if resuming:
            reason = "resume_pending_drilldown"
        elif candidate.get("lagging_composite"):
            reason = "selected_lagging_composite"
        else:
            reason = "selected"
    elif reason is None:
        targets = class_target_dates(board, row, report_day, observed)
        if not board_text(row.get("source")):
            reason = "unverified_source"
        elif update == "updating" or (
            partial and row.get("indicator") == "flashing_yellow"
        ):
            reason = "updating"
        elif not settled_indicator(row):
            reason = "unverified_indicator"
        elif row_date and row_date > updated.date().isoformat():
            reason = "date_conflict"
        elif partial:
            reason = (
                "date_conflict"
                if has_verified_date_conflict(board, row, report_day, updated, observed)
                else "partial_board_pending"
            )
        elif targets and (update == "stale" or not row_date or row_date < min(targets)):
            reason = "waiting_update"
        elif targets and has_verified_date_conflict(
            board, row, report_day, updated, observed,
        ):
            reason = "date_conflict"
        elif not targets and completed_matches(
            state, name, key, row_date, direction=direction,
        ) and parent_temperature_eligible(
            strength_value(row.get("strength")), row,
            require_temperature=require_temperature,
        ):
            reason = "already_completed"
        elif not targets:
            reason = "waiting_update"
        elif not parent_temperature_eligible(
            strength_value(row.get("strength")), row,
            require_temperature=require_temperature,
        ):
            reason = "ineligible_strength_or_temperature"
        elif completed_matches(
            state, name, key, row_date, member_targets,
            direction=direction, close_valid=close_valid,
        ):
            reason = "already_completed"
        elif not state.get("advanced"):
            reason = "baseline_recorded"
        else:
            reason = "unchanged_class_version"
    return {
        "name": name, "market": row.get("market"), "data_date": row_date,
        "version": key[1] if key[0] == "class" else None, "update": update,
        "direction": candidate["direction"] if candidate else direction,
        "drilldown": candidate is not None, "reason": reason,
    }


def publishable_fact_signature(row, current):
    facts = [
        strength_value(row["strength"]),
        valid_date(row.get("row_date")),
        row.get("market"),
        class_version_key(row, current),
    ]
    if "temperature" in row:
        facts.append(row["temperature"])
    _, signals = parse_row_signals(row)
    if signals is not None:
        facts.append({"signals": signals})
    return facts


def publishable_fact_matches(prior, current):
    if not (
        isinstance(prior, list)
        and len(prior) == len(current)
        and len(prior) in (4, 5, 6)
    ):
        return False
    old_strength = strength_value(prior[0])
    return (
        old_strength is not None
        and Decimal(old_strength) == Decimal(current[0])
        and prior[1:] == current[1:]
    )


def publishable_board_facts(board, raw_rows, report_day, current, updated, observed):
    # Publication of independently verified parent facts does not need a second
    # page version, complete members, or a fully read board. Formal projection
    # still validates each field's source and applicable calendar separately.
    if updated is None or observed is None or updated > observed:
        return {}
    raw_rows = raw_rows if isinstance(raw_rows, list) else []
    names = [
        row["name"].strip() for row in raw_rows
        if isinstance(row, dict) and board_text(row.get("name"))
    ]
    return {
        row["name"].strip(): publishable_fact_signature(row, current)
        for row in raw_rows if isinstance(row, dict)
        and board_text(row.get("name")) and names.count(row["name"].strip()) == 1
        and board_text(row.get("source"))
        and strength_value(row.get("strength")) is not None
        and parse_row_signals(row)[0]
        and settled_indicator(row)
        and applicable_class(board, row, report_day, observed)
        and row["row_date"] <= updated.date().isoformat()
    }


def read_publishable_facts(by_page, current):
    facts = by_page.get(current, {})
    if isinstance(facts, list):
        # Legacy entries establish the names. The next verified read supplies
        # their row facts.
        return {name: [] for name in facts if board_text(name)}
    return facts


def merge_publishable_facts(
    prior, board, raw_rows, current_facts, report_day, updated, observed,
):
    kept = dict(prior)
    kept.update(current_facts)
    if not isinstance(raw_rows, list):
        return kept
    rows = [
        row for row in raw_rows
        if isinstance(row, dict) and board_text(row.get("name"))
    ]
    names = [row["name"].strip() for row in rows]
    for row in rows:
        name = row["name"].strip()
        if name not in kept or name in current_facts or names.count(name) != 1:
            continue
        if has_verified_date_conflict(board, row, report_day, updated, observed):
            kept.pop(name, None)
    return kept


def read_probe_scope(state, args):
    scope = state.get("probe_scope")
    if isinstance(scope, dict) and scope.get("scope") == [args.day, args.launch]:
        return scope
    return {
        "publishable_by_page": {},
        "unsettled_observed_at": None,
        "pending_candidates": {},
        "pending_series": {},
        "pending_subpools": {},
    }


def write_probe_scope(state, args):
    scope = read_probe_scope(state, args)
    if "scope" not in scope:
        scope["scope"] = [args.day, args.launch]
        state["probe_scope"] = scope
    return scope


def record_unsettled_header(scope, observed):
    prior = instant(scope.get("unsettled_observed_at"))
    if prior is None or observed > prior:
        scope["unsettled_observed_at"] = observed.isoformat()


def record_verified_visual(state, observed):
    prior = instant(state.get("last_verified_observed_at"))
    if prior is None or observed > prior:
        state["last_verified_observed_at"] = observed.isoformat()


def prune_page_map(entries, updated):
    return {
        page: value for page, value in entries.items()
        if (at := instant(page)) is not None and at > updated
    }


def canonical_board_signals(row):
    valid, signals = parse_row_signals(row)
    return {"signals": signals} if not valid or signals is not None else {}


def class_roster_facts(rows):
    return {
        row["name"]: {
            "strength": strength_value(row.get("strength")),
            "version": row.get("version"), "indicator": row.get("indicator"),
            "row_date": valid_date(row.get("row_date")),
        } | (
            {"temperature": board_temperature(row["temperature"])}
            if "temperature" in row else {}
        ) | canonical_board_signals(row)
        for row in rows
    }


DAYTIME_CLOSE_MARKETS = frozenset({"CN", "SHFE", "CFFEX", "HK"})
SUPPORTED_DIRECTORY_MARKETS = frozenset({*DAYTIME_CLOSE_MARKETS, "US", "CRYPTO"})


def raw_class_watermark(scope, name, row_date):
    by_date = scope.get("prior_row_date_watermarks", {}).get(name, {})
    return max((stamp for day, stamp in by_date.items() if day < row_date),
               default=None)


def record_stale_class_watermarks(scope, rows, updated):
    watermarks = scope.setdefault("prior_row_date_watermarks", {})
    for row in rows:
        market = cash_calendar_market(row.get("market"))
        row_date = valid_date(row.get("row_date"))
        if (
            market is None or market in DAYTIME_CLOSE_MARKETS or not row_date
            or not board_text(row.get("source"))
            or row_date > updated.date().isoformat()
        ):
            continue
        by_date = watermarks.setdefault(row["name"], {})
        stamp = updated.isoformat()
        by_date[row_date] = max(by_date.get(row_date, stamp), stamp)


def reusable_board_classes(state, args, board, observed, rows, histories):
    if not rows or declared_member_targets(board, args.day, observed):
        return []
    seen = {row["name"]: row for row in rows}
    page = page_time(board).isoformat()
    reusable = []
    for name, history in histories.items():
        latest, (direction, version, row_date), since = direction_epoch_state(history)
        row = seen.get(name)
        if direction is None or row_date is None or since is None:
            continue
        key = list(version)
        strength = strength_value(row.get("strength")) if row else None
        if (
            instant(latest[0]) > observed
            or row is not None and (
                row.get("indicator") != "flashing_yellow"
                or row.get("row_date") != row_date
                or strength is not None and strength_direction(strength) != direction
                or not same_class_version(key, row_date, class_version_key(row, page), row_date)
            )
        ):
            continue
        if completed_matches(state, name, key, row_date, direction=direction):
            reusable.append(name)
        elif name == "BTC" and not state.get("completed", {}).get(name):
            # BTC's page tree is bound to the running collector release.
            candidate = {"version": key, "row_date": row_date, "direction": direction,
                         "direction_since": since}
            progress, _ = crypto_live_progress(
                args, candidate, observed,
                continuous_since=crypto_continuity_start(history),
            )
            if progress["complete"]:
                reusable.append(name)
    return reusable


def board_observation(state, args, board, observed):
    empty = {"candidates": [], "class_decisions": [], "candidate_reasons": {}}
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
    record_verified_visual(state, observed)
    scope = write_probe_scope(state, args)
    release = collector_release_identity()
    release_changed = release is not None and state.get("completed_release") != release
    if state.get("completed_day") != args.day or release_changed:
        for name in list(state.get("completed", {})):
            clear_completion(state, scope, name)
        state["completed_day"] = args.day
    if release_changed:
        state["completed_release"] = release
        state["release_since"] = observed.isoformat()
    settled_header = board.get("page_indicator") in (None, "green")
    if not settled_header:
        record_unsettled_header(scope, observed)
    by_page = scope["publishable_by_page"]
    prior_publishable = read_publishable_facts(by_page, current)
    raw_rows = board.get("rows")
    publishable_facts = publishable_board_facts(
        board, raw_rows, args.day, current, updated, observed,
    )
    empty["publishable_classes"] = list(publishable_facts)
    rows = full_board_rows(board)
    observed_rows = rows or board_roster(raw_rows).values()
    pending_series = scope.setdefault("pending_series", {})
    pending_subpools = scope.setdefault("pending_subpools", {})
    histories = scope.setdefault("class_observation_history", {})
    previously_completed = set(state.get("completed", ()))
    if not histories:
        path = daily_pool_dir(args.state.parent, args.day)
        end = report_window_end(args.day)
        pool = (load_interrupted_writer_pool(args.state.parent, args.day)
                if getattr(args, "unsealed_commit", False) else
                read_visual_pool(path, args.day))
        boards = pool["board_observations"]
        boards = eligible_observations(boards, end - timedelta(days=1), end, observed)
        retained, _ = project_visual_board(boards, args.day)
        for row in (retained or {}).get("rows", ()):
            if is_btc_class(row["name"], row.get("market")):
                histories[row["name"]] = list(crypto_board_history(boards))
                continue
            if since := row.get("direction_since"):
                histories[row["name"]] = [[
                    since, since, True, verified_parent_direction(row),
                    row["version_key"], row["row_date"],
                ]]
    epochs = {}
    stale_observed_classes = set()
    changed = set()
    reusable = reusable_board_classes(state, args, board, observed, rows, histories)
    if reusable:
        empty["carried_classes"] = sorted(reusable)
    if rows and settled_header:
        absent = histories.keys() - {row["name"] for row in rows} - set(reusable)
        for name in absent:
            latest, _, _ = direction_epoch_state(histories[name])
            if tuple(map(instant, latest)) > (observed, updated):
                continue
            histories[name].append(
                board_withdrawal_epoch(observed.isoformat(), current),
            )
            clear_completion(state, scope, name)
            pending_series.pop(name, None)
            pending_subpools.pop(name, None)
    require_temperature = any("temperature" in row for row in observed_rows)
    for row in observed_rows:
        row_date = valid_date(row.get("row_date"))
        if (
            not board_text(row.get("source"))
            or not settled_indicator(row)
            or row_date is None
            or (
                strength_value(row.get("strength")) is None
                and not row_disqualified_without_strength(row)
            )
        ):
            continue
        name = row["name"]
        direction = verified_parent_direction(row)
        strength = strength_value(row.get("strength"))
        if not require_temperature and parent_temperature_eligible(strength, row):
            direction = strength_direction(strength)
        version_key = class_version_key(row, current)
        retained_version = state.get("class_versions", {}).get(name)
        if version_key[0] == "page" and current == previous and retained_version:
            version_key = ["class", retained_version]
        history = histories.setdefault(name, [])
        entry = [
            observed.isoformat(), current, bool(rows), direction, version_key, row_date,
        ]
        if entry not in history:
            history.append(entry)
        latest_order, latest_scope, epoch_since = direction_epoch_state(history)
        latest_order = tuple(map(instant, latest_order))
        latest_direction, latest_key, latest_date = latest_scope
        latest_version = list(latest_key) if latest_key is not None else None
        epoch_scope = [latest_direction, latest_version, latest_date]
        epochs[name] = (epoch_scope, epoch_since)
        epoch_start = instant(epoch_since)
        row_key = version_key if rows or board_text(row.get("version")) else None
        order = (observed, updated)
        scope_unverified = (
            direction != latest_direction
            or (row_key is not None and not same_class_version(
                row_key, row_date, latest_version, latest_date,
            ))
            or row_date != latest_date
            or epoch_start is None
        )
        is_earlier = order < latest_order
        is_tie_conflict = (
            order == latest_order and direction is not None and scope_unverified
        )
        if is_tie_conflict or (
            is_earlier and (scope_unverified or observed < epoch_start)
        ):
            stale_observed_classes.add(name)
            changed.add(name)

        active_candidate = state.get("active", {}).get("candidates", {}).get(name)
        if active_candidate is not None:
            active_candidate.update(
                epoch_scope=epoch_scope, direction_since=epoch_since,
            )
        pending = pending_subpools.get(name)
        binding = scope.get("class_completed_directions", {}).get(name)
        completed_direction = state.get("completed_directions", {}).get(
            name, binding[2] if binding else None,
        )
        completed_version = state.get("completed", {}).get(name) or (
            binding[0] if binding else None
        )
        completed_date = state.get("completed_dates", {}).get(name) or (
            binding[1] if binding else None
        )
        completed_manifest_at = state.get("completed_manifest_at", {}).get(name) or (
            binding[3] if binding and len(binding) >= 4 else None
        )
        if (
            completed_direction is None and same_class_version(
                completed_version, completed_date, version_key, row_date,
            )
            and completed_date == row_date and state.get("page_timestamp") == current
            and not scope_unverified and order == latest_order and history[-1] == entry
        ):
            _, prior_scope, _ = direction_epoch_state(history[:-1])
            if prior_scope[2] == row_date and same_class_version(
                prior_scope[1], prior_scope[2], tuple(version_key), row_date,
            ):
                completed_direction = prior_scope[0]
        completed_invalidated = (
            completed_direction is not None
            and (
                latest_direction != completed_direction
                or (completed_version is not None and not same_class_version(
                    completed_version, completed_date, latest_version, latest_date,
                ))
                or completed_date not in (None, latest_date)
                or (
                    completed_manifest_at is not None
                    and (
                        epoch_start is None
                        or instant(completed_manifest_at) < epoch_start
                    )
                )
            )
        )
        pending_invalidated = (
            pending is not None
            and (
                latest_direction != pending.get("direction")
                or (pending.get("version") is not None and not same_class_version(
                    pending["version"], pending.get("row_date"),
                    latest_version, latest_date,
                ))
                or pending.get("row_date") not in (None, latest_date)
                or epoch_start is None
                or instant(pending["observed_at"]) < epoch_start
            )
        )
        if completed_invalidated:
            clear_completion(state, scope, name)
        if pending_invalidated:
            pending_subpools.pop(name)
            if active_candidate is not None:
                active_candidate.pop("subpools", None)
        if completed_invalidated or pending_invalidated:
            changed.add(name)
    if changed:
        scope["reopened_direction_classes"] = sorted(
            changed.union(scope.get("reopened_direction_classes", ())),
        )
    record_stale_class_watermarks(scope, observed_rows, updated)
    if not rows:
        merged = merge_publishable_facts(
            prior_publishable, board, raw_rows, publishable_facts,
            args.day, updated, observed,
        )
        by_page[current] = merged
        class_decisions = [
            class_drilldown_decision(
                state, board, row, args.day, updated, observed,
                key=class_version_key(row, current),
                update=row_update_status(board, row, args.day, updated, observed),
                partial=True,
            )
            for row in observed_rows
        ]
        return empty | {"status": "partial", "class_decisions": class_decisions}
    changed.update(scope.get("reopened_direction_classes", ()))
    old_versions = state.get("class_versions", {})
    baseline_page, baseline_rows = None, None
    for value in layer1_history_boards(
        args.state, args.day, observed,
        recovering=getattr(args, "unsealed_commit", False),
    ):
        page = page_time(value)
        archived_rows = full_board_rows(value)
        if not archived_rows or page > updated:
            continue
        record_stale_class_watermarks(scope, archived_rows, page)
        if baseline_page is None or page > baseline_page:
            baseline_page, baseline_rows = page, archived_rows
    if previous is None and baseline_page is not None:
        previous = baseline_page.isoformat()
        old_versions = {
            row["name"]: row["version"] for row in baseline_rows
            if board_text(row.get("source")) and board_text(row.get("version"))
            and settled_indicator(row)
        }
        # The prior board can supply a watermark but cannot itself claim
        # any member read for the current version.
        state.update(
            page_timestamp=previous, advanced=False, class_versions=old_versions,
            prior_classes={}, completed={}, completed_dates={},
            completed_directions={}, completed_manifest_at={},
            completed_member_targets={}, completed_page_stamps={},
            completed_member_dates={}, completed_page_records={},
        )
        scope["pending_candidates"] = {}
        scope["complete_roster"] = {
            "page_timestamp": previous, "rows": class_roster_facts(baseline_rows),
            "changed_classes": [],
        }
    if current != previous:
        state.update(
            page_timestamp=current, advanced=previous is not None,
            prior_classes=old_versions, class_versions={},
        )
    rows_by_name = {row["name"]: row for row in rows}
    composite_targets = declared_member_targets(board, args.day, observed)
    calendar_proofs = calendar_evidence_for_targets(board, composite_targets)
    withdrawn = set(map(cash_calendar_market, explicit_calendar_withdrawals(board)))
    withdrawn.update(conflicting_calendar_families(board, args.day, observed))
    latest_calendar_day = max(
        verified_market_targets(board, args.day, observed).values(), default=None,
    )
    prior_pending = scope["pending_candidates"]
    prior_roster = scope.get("complete_roster", {})
    prior_rows = prior_roster.get("rows", {})
    basis_day = (date.fromisoformat(args.day) - timedelta(days=1)).isoformat()
    passive = set(scope.get("passive_rank_classes", ()))
    for tracker in (pending_series, pending_subpools):
        for name, progress in list(tracker.items()):
            row = rows_by_name.get(name)
            if row is None:
                del tracker[name]
                continue
            key = class_version_key(row, current)
            row_date = valid_date(row.get("row_date"))
            version_changed = (
                (key[0] == "class" or progress["version"][0] == "page")
                and not same_class_version(
                    key, row_date, progress["version"], progress["row_date"],
                )
            )
            if version_changed or row_date not in (None, progress["row_date"]) or (
                settled_indicator(row) and not parent_temperature_eligible(
                    strength_value(row.get("strength")), row,
                    require_temperature=require_temperature,
                )
            ):
                del tracker[name]
    candidates, classes, class_decisions = {}, [], []
    crypto_progress = {}
    for row in rows:
        name = row["name"]
        row_date = valid_date(row.get("row_date"))
        update = row_update_status(board, row, args.day, updated, observed)
        classes.append({"name": name, "update": update, "data_date": row_date})
        observed_key = class_version_key(row, current)
        key = observed_key
        retained_version = state.get("class_versions", {}).get(name)
        if key[0] == "page" and current == previous and retained_version:
            key = ["class", retained_version]
        if key[0] == "class" and settled_indicator(row):
            state["class_versions"][name] = key[1]
        btc_class = is_btc_class(name, row.get("market"))
        candidate = None if name in stale_observed_classes else drilldown_candidate(
            state, row, updated, key, row_date,
            require_temperature=require_temperature,
        )
        previous_row = prior_rows.get(name)
        if (
            candidate and previous_row and is_explicit_composite(row)
            and row_date < basis_day
            and row.get("indicator") is None
            and prior_roster.get("page_timestamp") == current
            and (previous_row.get("version"), previous_row.get("row_date"))
            == (row.get("version"), row_date)
            and (previous_row.get("temperature"), previous_row.get("signals"))
            == (row.get("temperature"), row.get("signals"))
            and (
                name in passive or not threshold_strength(previous_row.get("strength"))
            )
        ):
            candidate = None
            passive.add(name)
        else:
            passive.discard(name)
        progress = pending_series.get(name) or pending_subpools.get(name)
        pending_scope_mismatch = progress is not None and not pending_class_matches(
            progress, observed_key, row_date,
        )
        if pending_scope_mismatch:
            candidate = None
        if candidate is not None:
            if name in epochs:
                candidate["epoch_scope"], candidate["direction_since"] = epochs[name]
            market = candidate["market"]
            if composite_lags_target(row, latest_calendar_day):
                candidate["lagging_composite"] = True
            candidate["calendar_verified"] = name in publishable_facts
            candidate["calendar_invalidation_reason"] = (
                None if candidate["calendar_verified"] else "unverified_market_calendar"
            )
            if is_explicit_composite(row) and composite_targets:
                candidate["member_targets"] = composite_targets
            proofs = (
                calendar_proofs if is_explicit_composite(row)
                else close_market_proofs(calendar_proofs, market)
            )
            if proofs:
                candidate["target_evidence"] = proofs
            if name in pending_series:
                candidate["series"] = pending_series[name]
            if name in pending_subpools:
                candidate["subpools"] = pending_subpools[name]
            candidates[name] = candidate
        reason = None
        if pending_scope_mismatch:
            reason = "pending_drilldown_scope_mismatch"
        elif cash_calendar_market(row.get("market")) in withdrawn:
            reason = "calendar_withdrawn"
        elif name in previously_completed and row.get("market") is not None and (
            has_verified_date_conflict(board, row, args.day, updated, observed)
        ):
            reason = "date_conflict"
        # A prior selection alone resumes only under its original key.
        prior_selection = prior_pending.get(name, {})
        same_selection = (
            prior_selection.get("version"), prior_selection.get("row_date"),
        ) == (key, row_date)
        if btc_class and candidate is not None:
            crypto_progress, _ = crypto_live_progress(
                args, candidate, observed,
                continuous_since=crypto_continuity_start(histories.get(name, ())),
            )
            if crypto_progress["complete"] and reason is None:
                candidates.pop(name, None)
                candidate, reason = None, "already_completed"
        class_decisions.append(class_drilldown_decision(
            state, board, row, args.day, updated, observed, key=key, update=update,
            require_temperature=require_temperature, candidate=candidate,
            reason=reason, resuming=progress is not None or same_selection,
        ))
    scope["pending_candidates"] = candidates.copy()
    scope["passive_rank_classes"] = sorted(passive & rows_by_name.keys())
    scope["complete_roster"] = {
        "page_timestamp": current, "rows": class_roster_facts(rows),
    }
    prior_present = {
        name: signature for name, signature in prior_publishable.items()
        if name in rows_by_name
    }
    merged = merge_publishable_facts(
        prior_present, board, rows, publishable_facts,
        args.day, updated, observed,
    )
    scope["publishable_by_page"] = prune_page_map(by_page, updated) | {current: merged}
    if settled_header:
        unsettled = instant(scope.get("unsettled_observed_at"))
        if unsettled is None or observed >= unsettled:
            scope["unsettled_observed_at"] = None
    state["active"] = dict(
        slot=args.slot, launch=args.launch, day=args.day,
        observed_at=observed.isoformat(), candidates=candidates, page_timestamp=current,
    )
    return empty | {
        "status": "current" if state["advanced"] else "baseline",
        "classes": classes, "candidates": list(candidates),
        "class_decisions": class_decisions,
        "candidate_reasons": {
            item["name"]: item["reason"]
            for item in class_decisions if item["drilldown"]
        },
    } | ({"crypto_tree": crypto_progress} if crypto_progress else {})


IDENTITY = ("market", "instrument_type", "instrument_id")
FIELDS = ("temperature", "strength", "signals")
MEMBER_METADATA = ("name", "requires_series_drilldown", "expiry_group")
MEMBER_CHANNEL_FIELDS = ("currency", "inverse_factor")
CLASS_COMPONENTS = "class_components"
SERIES_COMPONENTS = "series_components"
SUBPOOL_TYPES = frozenset({"industry", "etf_group", "futures_series", "crypto_group"})
SUBPOOL_DIRECTORY_FIELDS = ("directory_group", "breadcrumb")
SUBPOOL_COMPONENTS = "subpool_components"
CRYPTO_COMPONENTS = "crypto_components"
TARGET_SIGNAL = {"long": "温转热", "short": "凉转寒"}
MEMBER_RISK_FLAGS = ("inverse_proxy", "leveraged")
SUBPOOL_METADATA = (
    "section_group", *MEMBER_RISK_FLAGS, "code", "detail_source",
    "date_verified_by", "hit", "proxy_mode",
)


def expiry_group_counts(proof):
    groups = proof.get("expiry_groups")
    return group_counts(groups) if groups else None


def strict_member_targets_for(row_date, member_targets):
    if not member_targets:
        return False
    return set(member_targets) != {"BOARD"} or member_targets["BOARD"] != row_date


def member_target_for_market(member_targets, market, default=None):
    family = cash_calendar_market(market)
    matches = {
        valid_date(target) for label, target in member_targets.items()
        if cash_calendar_market(label) == family
    }
    if not matches:
        return default
    return matches.pop() if len(matches) == 1 else None


def allows_unmapped_parent_match(record, row_date, member_targets):
    lagging = record.get("lagging_composite")
    if isinstance(lagging, bool):
        return not lagging
    return record.get("market") is not None or not any(
        (target := valid_date(value)) is not None and target > row_date
        for value in (member_targets or {}).values()
    )


def is_subpool_type(kind):
    return isinstance(kind, str) and kind in SUBPOOL_TYPES


def is_subpool_directory(proof):
    if proof.get("subpool_directory") is False:
        return False
    members = proof.get("members")
    return (
        proof.get("page") == CLASS_COMPONENTS and isinstance(members, list)
        and (
            "section_groups" in proof or proof.get("subpool_directory") is True
            or any(isinstance(row, dict) and is_subpool_type(row.get("instrument_type"))
                   for row in members)
        )
    )


def valid_subpool_directory_fields(proof):
    return all(
        key not in proof or board_text(proof[key]) for key in SUBPOOL_DIRECTORY_FIELDS
    )


def direct_class_needs_direction(proof):
    members = proof.get("members")
    return (
        (proof.get("subpool_directory") is False and "section_groups" in proof)
        or any(key in proof for key in SUBPOOL_DIRECTORY_FIELDS)
        or any(
            isinstance(row, dict) and row.get("removed") is False
            and row.get("data_date") is None
            for row in (members if isinstance(members, list) else ())
        )
    )


def subpool_directory_scope(record):
    return select_fields(record, SUBPOOL_DIRECTORY_FIELDS)


def same_subpool_directory(record, directory_scope):
    return (
        record.get("subpool_directory") is True
        and subpool_directory_scope(record) == directory_scope
    )


def subpool_row_identity(row, directory):
    if not isinstance(row, dict):
        return None
    market, kind, instrument_id = (row.get(field) for field in IDENTITY)
    name = row.get("name")
    if directory and board_text(name) and instrument_id is None:
        instrument_id = name.strip()
    if (
        all(board_text(part) for part in (market, kind, instrument_id))
        and is_subpool_type(kind) == directory
        and (not directory or board_text(name))
    ):
        return market, kind, instrument_id
    return None


def member_risk_flags(row):
    flags = {
        key: value for key, value in select_fields(row, MEMBER_RISK_FLAGS).items()
        if value is not None
    }
    return flags if all(type(value) is bool for value in flags.values()) else None


def member_channel_fields(row):
    return select_fields(row, MEMBER_CHANNEL_FIELDS)


def subpool_row_fact(row, *, directory, spec, conflicting=False):
    removed, source = row.get("removed"), row.get("source")
    if type(removed) is not bool or not board_text(source):
        return None
    fact = {"removed": removed, "source": source}
    if type(row.get("withdrawn")) is bool:
        fact["withdrawn"] = row["withdrawn"]
    if not removed and fact.get("withdrawn") is not True and not conflicting:
        temperature = row.get("temperature")
        strength = strength_value(row.get("strength"))
        if directory:
            valid_signals, signals = parse_row_signals(row)
        else:
            signals = row.get("signals")
            valid_signals = isinstance(signals, list) and all(
                board_text(signal) for signal in signals
            )
        if not (
            (temperature in TEMPERATURES or (temperature is None and not directory))
            and valid_signals and signals is not None
        ):
            return None
        fact.update(temperature=temperature, strength=strength,
                    signals=sorted(set(signals)))
    flags = member_risk_flags(row)
    if flags is None:
        return None
    fact.update(flags)
    if board_text(row.get("name")):
        fact["name"] = row["name"].strip()
    if directory:
        if board_text(row.get("section_group")):
            fact["section_group"] = row["section_group"]
    else:
        hit = not removed and subpool_opening_member(fact, spec)
        if hit and not (
            valid_date(row.get("data_date")) and board_text(row.get("detail_source"))
        ):
            return None
        fact.update(select_fields(row, ("code", "detail_source")))
        fact.update(member_channel_fields(row))
        fact.update(hit=hit, proxy_mode=spec["proxy_mode"])
    return fact


def subpool_opening_member(row, spec):
    direction = (
        "long" if spec["proxy_mode"] == "inverse_long"
        or spec["target_signal"] == TARGET_SIGNAL["long"] else "short"
    )
    return (
        row.get("withdrawn") is not True
        and spec["target_signal"] in (row.get("signals") or ())
        and strength_meets_direction(row.get("strength"), direction)
    )


MEMBER_BUCKETS = ("members", "stale_members", "missing_date_proof_members")
CONFLICTING_IDENTITY = "conflicting_identity"
UNMAPPED_MEMBER_TARGET = object()


def member_strengths_complete(buckets):
    # Keep a readable identity when its strength is lost so a partial scan can
    # withdraw an older hit. An unreadable score cannot certify full coverage.
    return all(
        fact["removed"] or fact.get("withdrawn") is True
        or fact.get("strength") is not None
        for rows in buckets.values() for fact in rows.values()
    )


def resolve_member_date_status(
    proof, market, data_date, row_date, *, member_targets, page_stamp,
    calendar_proofs, report_day, observed, allow_unmapped_parent_match,
    has_detail_source, directory=False, subpool=False,
):
    """Classify a syntactically valid date that has passed the observation ceiling."""
    default = (
        UNMAPPED_MEMBER_TARGET
        if strict_member_targets_for(row_date, member_targets) else row_date
    )
    expected = member_target_for_market(member_targets or {}, market, default)
    page_date = page_stamp.date().isoformat() if page_stamp is not None else None
    date_fields = {"data_date": data_date}
    if expected is None or (
        expected is UNMAPPED_MEMBER_TARGET
        and (
            not allow_unmapped_parent_match or data_date is None
            or (data_date == row_date and not directory and not has_detail_source)
        )
    ):
        if directory and data_date is None:
            return None, {}
        if data_date is None and (page_date is None or row_date > page_date):
            return None, {}
        return "missing_date_proof_members", date_fields | {
            "status": "missing_date_proof", "applicable": False,
        }
    if expected is UNMAPPED_MEMBER_TARGET:
        expected = row_date
        if data_date > expected:
            return "stale_members", date_fields | {
                "status": "date_conflict", "applicable": False,
            }
        if data_date == expected:
            date_fields.update(
                date_verified_by="parent_row_date_unmapped_calendar",
                calendar_proof="missing_calendar_mapping",
            )
    if data_date is not None and data_date != expected:
        return "stale_members", date_fields | {
            "status": "stale_date", "applicable": False,
        }
    if data_date is None and (page_date is None or expected > page_date):
        return None, {}
    calendar = close_floor_proof(
        calendar_proofs, market, expected, report_day, observed,
    )
    floor = market_component_floor(
        market, expected, group=proof.get("group"), proof=calendar,
    )
    composite = proof.get("explicit_composite", is_explicit_composite(proof))
    verified_days = [target for target in (member_targets or {}).values() if target]
    basis_day = (
        date.fromisoformat(report_day) - timedelta(days=1) if report_day else None
    )
    if composite and basis_day and verified_days and (
        row_date == basis_day.isoformat() == min(verified_days)
    ):
        composite_floor = instant(f"{row_date}T15:00+08:00")
        floor = max(floor, composite_floor) if floor is not None else composite_floor
    if (data_date is None or "section_groups" in proof) and not (
        directory or subpool
    ) and (
        cash_calendar_market(market) == "CRYPTO" and calendar
        and calendar.get("kind") == "continuous"
    ):
        # The verified continuous crypto day closes at Taipei midnight.
        floor = (
            datetime.fromisoformat(expected).replace(tzinfo=TAIPEI) + timedelta(days=1)
        )
    if page_stamp is not None and floor is not None and page_stamp < floor:
        return "missing_date_proof_members", date_fields | {
            "status": "missing_date_proof", "applicable": False,
            "calendar_invalidation_reason": "close_floor_not_met",
        }
    if data_date is None and not directory:
        if floor is None:
            return None, {}
        date_fields["date_verified_by"] = "page_close_floor"
    return "members", date_fields


def member_identity_conflicts(rows):
    raw_counts = Counter(identity for identity, _ in rows)
    canonical = {
        identity: candidate_member_identity(dict(zip(IDENTITY, identity)))
        for identity in raw_counts
    }
    canonical_counts = Counter(canonical.values())
    raw_conflicts = {identity for identity, count in raw_counts.items() if count > 1}
    raw_conflicts.update(
        identity for identity, row in rows
        if row.get("status") == CONFLICTING_IDENTITY and "signals" not in row
    )
    alias_conflicts = {
        identity for identity, key in canonical.items() if canonical_counts[key] > 1
    }
    alias_conflicts.update(
        identity for identity, row in rows if row.get("status") == CONFLICTING_IDENTITY
    )
    return raw_conflicts, alias_conflicts


def mark_member_conflicts(facts, conflicts, *, subpool_leaf=False):
    for identity in facts.keys() & conflicts:
        facts[identity]["status"] = CONFLICTING_IDENTITY
        if subpool_leaf:
            facts[identity]["hit"] = False


def extract_raw_subpool_rows(proof, row_date, max_date, page_stamp, *, directory, spec):
    section_counts = None
    if directory and "section_groups" in proof:
        section_counts = group_counts(proof["section_groups"])
        if section_counts is None:
            return {}, False
    rows = [
        (identity, row)
        for row in proof["members"]
        if (identity := subpool_row_identity(row, directory)) is not None
    ]
    raw_conflicting, alias_conflicting = member_identity_conflicts(rows)
    names = {}
    if directory:
        for identity, row in rows:
            canonical = candidate_member_identity(dict(zip(IDENTITY, identity)))
            names.setdefault(row["name"].strip(), set()).add(canonical)
    facts = {}
    conflicts = raw_conflicting | alias_conflicting
    page_date = page_stamp.date().isoformat()
    for identity, row in rows:
        if directory and len(names[row["name"].strip()]) != 1:
            continue
        if (fact := subpool_row_fact(
            row, directory=directory, spec=spec,
            conflicting=identity in raw_conflicting,
        )) is None:
            continue
        if (
            section_counts is not None
            and fact.get("section_group") not in section_counts
        ):
            continue
        raw_date = row.get("data_date")
        data_date = valid_date(raw_date)
        if raw_date is not None and (
            data_date is None or data_date > min(max_date, page_date)
        ):
            continue
        if data_date is None and (
            row_date > page_date or (directory and
            cash_calendar_market(identity[0]) not in SUPPORTED_DIRECTORY_MARKETS)
        ):
            continue
        if (
            fact.get("proxy_mode") == "inverse_long"
            and board_text(proof.get("subpool"))
        ):
            fact["subpool"] = proof["subpool"]
        fact["data_date"] = data_date
        fact["has_detail_source"] = board_text(row.get("detail_source"))
        if directory and data_date is None:
            fact["raw_date_basis"] = "directory_page_timestamp"
        facts[identity] = fact
    mark_member_conflicts(facts, conflicts, subpool_leaf=not directory)
    scanned_count = len(facts)
    expected_count = proof.get("member_count")
    sections_match = True
    if section_counts is not None:
        if "member_count" not in proof:
            expected_count = sum(section_counts.values())
        sections_match = Counter(
            fact["section_group"]
            for fact in facts.values()
        ) == Counter(section_counts)
    complete = (
        not raw_conflicting and not alias_conflicting
        and sections_match and scanned_count == len(proof["members"])
        and member_strengths_complete({"raw_members": facts})
        and count_reconciled(proof, expected_count, scanned_count,
                             allow_zero_visible=True)
    )
    return facts, complete


def extract_raw_members(
    proof, row_date, observed_date=None, *, page=CLASS_COMPONENTS, legacy_series=False,
    page_stamp=None, directory=False, subpool_spec=None, class_direction=None,
    legacy_unnamed_futures=False,
):
    members = proof.get("members")
    observed = instant(proof.get("observed_at"))
    max_date = (
        valid_date(observed_date) if observed_date is not None
        else observed.date().isoformat() if observed else valid_date(row_date)
    )
    if (
        not isinstance(members, list) or proof.get("page") != page
        or not board_text(proof.get("source"))
        or valid_date(row_date) is None or max_date is None
    ):
        return {}, False
    if directory or page == SUBPOOL_COMPONENTS:
        if page_stamp is None:
            return {}, False
        return extract_raw_subpool_rows(
            proof, row_date, max_date, page_stamp, directory=directory,
            spec=subpool_spec,
        )
    page_date = page_stamp.date().isoformat() if page_stamp is not None else None
    section_counts = None
    require_hit_detail = False
    if page == CLASS_COMPONENTS:
        if not valid_subpool_directory_fields(proof):
            return {}, False
        require_hit_detail = direct_class_needs_direction(proof)
        if require_hit_detail and class_direction not in TARGET_SIGNAL:
            return {}, False
        if "section_groups" in proof:
            section_counts = group_counts(proof["section_groups"])
            if section_counts is None:
                return {}, False
    check_expiry = page == SERIES_COMPONENTS and not legacy_series
    expiry_counts = expiry_group_counts(proof) if check_expiry else {}
    if expiry_counts is None:
        return {}, False
    facts = {}
    rows = [
        (tuple(row[field] for field in IDENTITY), row)
        for row in members
        if isinstance(row, dict)
        and all(board_text(row.get(field)) for field in IDENTITY)
    ]
    raw_conflicting, alias_conflicting = member_identity_conflicts(rows)
    conflicts = raw_conflicting | alias_conflicting
    for identity, row in rows:
        raw_date = row.get("data_date")
        data_date = valid_date(raw_date)
        withdrawn = row.get("withdrawn") is True
        series_manifest = (
            row["instrument_type"] == "option_series"
            or row.get("requires_series_drilldown") is True
        )
        if (
            not board_text(row.get("source")) or type(row.get("removed")) is not bool
            or (
                is_subpool_type(row["instrument_type"])
                and not (
                    legacy_unnamed_futures
                    and row["instrument_type"] == "futures_series"
                    and "name" not in row
                )
            )
            or (raw_date is not None and data_date is None)
            or (
                data_date is not None
                and data_date > min(max_date, page_date or max_date)
            )
            or (data_date is None and (
                page != CLASS_COMPONENTS or row["removed"]
            ))
            or (page == SERIES_COMPONENTS and row["instrument_type"] != "option")
        ):
            continue
        if row["removed"] or withdrawn or identity in raw_conflicting:
            fact = {"removed": row["removed"]}
        else:
            temperature = row.get("temperature")
            strength = strength_value(row.get("strength"))
            signals = row.get("signals")
            if not (
                (
                    temperature in TEMPERATURES
                    or (temperature is None and not series_manifest)
                )
                and isinstance(signals, list)
                and all(board_text(signal) for signal in signals)
            ):
                continue
            fact = {
                "temperature": temperature, "strength": strength,
                "signals": sorted(set(signals)), "removed": False,
            }
            if (
                require_hit_detail and TARGET_SIGNAL[class_direction] in signals
                and strength_meets_direction(strength, class_direction)
                and not (data_date is not None and board_text(row.get("detail_source")))
            ):
                continue
            if page in (CLASS_COMPONENTS, SERIES_COMPONENTS):
                fact.update({
                    field: row[field] for field in ("code", "detail_source")
                    if board_text(row.get(field))
                })
        if type(row.get("withdrawn")) is bool:
            fact["withdrawn"] = row["withdrawn"]
        if page == CLASS_COMPONENTS:
            flags = member_risk_flags(row)
            if flags is None:
                continue
            fact.update(flags)
        if board_text(row.get("name")):
            fact["name"] = row["name"]
        fact.update(member_channel_fields(row))
        if row.get("requires_series_drilldown") is True:
            fact["requires_series_drilldown"] = True
        if section_counts is not None:
            section = row.get("section_group")
            if not board_text(section) or section not in section_counts:
                continue
            fact["section_group"] = section
        if check_expiry:
            expiry = row.get("expiry_group")
            if not board_text(expiry) or expiry not in expiry_counts:
                continue
            fact["expiry_group"] = expiry
        if data_date is None and (
            series_manifest or not page_date or row_date > page_date
        ):
            continue
        fact.update(
            source=row["source"], data_date=data_date,
            has_detail_source=board_text(row.get("detail_source")),
        )
        facts[identity] = fact
    mark_member_conflicts(facts, conflicts)
    scanned_count = len(facts)
    expected_count = proof.get("member_count")
    if section_counts is not None and "member_count" not in proof:
        expected_count = sum(section_counts.values())
    valid_rows = not conflicts and scanned_count == len(members)
    complete = (
        valid_rows and not any(
            fact.get("withdrawn") is True and fact.get("data_date") is None
            for fact in facts.values()
        )
        and member_strengths_complete({"raw_members": facts})
        and count_reconciled(
            proof, expected_count, scanned_count, allow_zero_visible=True,
        )
    )
    if section_counts is not None:
        actual = Counter(
            fact["section_group"]
            for fact in facts.values()
        )
        complete = complete and actual == Counter(section_counts)
    if page == CLASS_COMPONENTS:
        if "section_index" in proof:
            complete = complete and section_index_matches(proof, section_counts)
        complete = complete or (
            valid_rows and threshold_stop_verified(proof, class_direction, section_counts, facts)
        )
    if check_expiry:
        actual = Counter(
            fact["expiry_group"]
            for fact in facts.values()
        )
        complete = complete and actual == Counter(expiry_counts)
    return facts, complete


def threshold_stop_verified(proof, direction, counts, facts):
    if not sections_read_to_threshold(
        proof | {"direction": direction}, counts, facts.values(),
    ):
        return False
    previous = {}
    for (_, kind, _), fact in facts.items():
        if kind == "option_series" or fact.get("requires_series_drilldown") is True:
            return False
        section, score = fact["section_group"], strength_score(fact["strength"])
        if section in previous and score > previous[section]:
            return False
        previous[section] = score
    return True


def project_member_applicability(
    proof, raw, row_date, *, page=CLASS_COMPONENTS, member_targets=None,
    page_stamp=None, allow_unmapped_parent_match=True, calendar_proofs=None,
    report_day=None, directory=False,
):
    observed = instant(proof.get("observed_at"))
    buckets = {field: {} for field in MEMBER_BUCKETS}
    board_date_verified = valid_market_calendar(
        "BOARD", row_date, (calendar_proofs or {}).get("BOARD"), report_day, observed,
    )
    for identity, fact in raw.items():
        market = identity[0]
        data_date = fact["data_date"]
        if fact.get("status") == CONFLICTING_IDENTITY:
            buckets["stale_members"][identity] = fact | {"applicable": False}
            continue
        if fact.get("withdrawn") is True and data_date is None:
            buckets["missing_date_proof_members"][identity] = fact | {
                "status": "missing_date_proof", "applicable": False,
            }
            continue
        expected = member_target_for_market(member_targets or {}, market, row_date)
        calendar = close_floor_proof(
            calendar_proofs, market, expected, report_day, observed,
        )
        direction = proof.get("direction")
        missing_hit_detail = (
            page == CLASS_COMPONENTS and not directory and not fact["removed"]
            and cash_calendar_market(market) not in SUPPORTED_DIRECTORY_MARKETS
            and market != "BOARD" and not calendar and not fact["has_detail_source"]
            and direction in TARGET_SIGNAL
            and TARGET_SIGNAL[direction] in fact.get("signals", ())
            and strength_meets_direction(fact.get("strength"), direction)
        )
        bucket, date_fields = resolve_member_date_status(
            proof, market, data_date, row_date, member_targets=member_targets,
            page_stamp=page_stamp, calendar_proofs=calendar_proofs,
            report_day=report_day,
            observed=observed, allow_unmapped_parent_match=allow_unmapped_parent_match,
            has_detail_source=(
                fact["removed"] or fact.get("withdrawn") is True
                or page == SERIES_COMPONENTS or fact["has_detail_source"]
            ),
            directory=directory, subpool=page == SUBPOOL_COMPONENTS,
        )
        if bucket is None or missing_hit_detail:
            bucket, date_fields = "missing_date_proof_members", {
                "status": "missing_date_proof", "applicable": False,
            }
            if missing_hit_detail:
                date_fields["calendar_invalidation_reason"] = "missing_hit_detail"
        missing_calendar = not calendar and bucket == "members" and (
            cash_calendar_market(market) in SUPPORTED_DIRECTORY_MARKETS
            and not directory and expected == row_date and not member_targets
            and not board_date_verified
        )
        if missing_calendar:
            bucket, date_fields = "missing_date_proof_members", {
                "status": "missing_date_proof", "applicable": False,
            }
        buckets[bucket][identity] = fact | date_fields | {
            "calendar_verified": bool(calendar) and bucket == "members",
            "calendar_invalidation_reason": date_fields.get(
                "calendar_invalidation_reason",
                "calendar_missing" if missing_calendar else
                None if calendar and bucket == "members"
                else "unverified_market_calendar",
            ),
        }
        if bucket != "members" and page == SUBPOOL_COMPONENTS:
            buckets[bucket][identity]["hit"] = False
    return buckets


def serialize_member_buckets(buckets):
    return {
        field: [
            dict(zip(IDENTITY, identity), **fact) for identity, fact in rows.items()
        ]
        for field, rows in buckets.items()
    }


def serialize_raw_members(raw):
    return [dict(zip(IDENTITY, identity), **fact) for identity, fact in raw.items()]


def consumer_scan_complete(record, projection, report_day):
    if not (
        record["raw_complete"] and record.get("calendar_verified") is True
        and not projection["missing_date_proof_members"]
    ):
        return False
    market, row_date = record.get("market"), record["row_date"]
    proof = close_floor_proof(
        record.get("target_evidence"), market, row_date, report_day,
        instant(record["observed_at"]),
    )
    floor = market_component_floor(market, row_date, group=record["group"], proof=proof)
    return floor is None or instant(record["page_timestamp"]) >= floor


def raw_withdrawal_buckets(raw):
    return {
        "members": {key: value for key, value in raw.items()
                    if value.get("status") != CONFLICTING_IDENTITY},
        "stale_members": {key: value for key, value in raw.items()
                          if value.get("status") == CONFLICTING_IDENTITY},
        "missing_date_proof_members": {},
    }


def live_candidate_members(buckets, raw, parent):
    if not parent.get("calendar_verified"):
        return serialize_raw_members({
            identity: member | {"calendar_verified": False}
            for identity, member in raw.items()
            if member.get("status") != CONFLICTING_IDENTITY
            and not (
                identity in buckets["missing_date_proof_members"]
                and buckets["missing_date_proof_members"][identity].get(
                    "calendar_invalidation_reason",
                ) == "missing_hit_detail"
            )
        })
    eligible = buckets["members"] | {
        identity: fact
        for identity, fact in buckets["missing_date_proof_members"].items()
        if fact.get("calendar_invalidation_reason") == "close_floor_not_met"
    }
    return serialize_raw_members(eligible)


def drilldown_candidates(
    members, group, direction, *, subpool=None, subpool_identity=None,
    proxy_mode="direct", delivery_path=None, publication_path=None, btc_page=False,
):
    candidates = []
    for member in members:
        if member.get("instrument_type") == "option_series" or member.get(
            "requires_series_drilldown",
        ) is True:
            continue
        candidate = classify_candidate_channel(
            member, group=group, direction=direction, subpool=subpool,
            subpool_identity=subpool_identity, proxy_mode=proxy_mode,
        )
        if candidate is None:
            continue
        risk_excluded = btc_page and any(
            member.get(flag) is True for flag in MEMBER_RISK_FLAGS
        )
        if risk_excluded or member.get("calendar_verified") is False:
            invalidation = member.get("calendar_invalidation_reason")
            side = "short" if direction == "short" else "long"
            candidate.update(
                channel="read_only", execution_mode="read_only",
                action=f"observe_{side}",
                reason=(
                    "unsupported_channel_read_only" if risk_excluded
                    else "close_floor_not_met" if invalidation == "close_floor_not_met"
                    else "unverified_market_calendar_read_only"
                ),
            )
        if delivery_path is not None:
            candidate.update(path=delivery_path, name=member.get("name"),
                             signals=member["signals"])
        if publication_path is not None:
            candidate.update(path=publication_path, calendar_verified=member.get(
                "calendar_verified",
            ), observation=select_fields(member, (
                "name", "temperature", "signals", "source", "detail_source", "currency",
                "observed_at", "expiry_group", "inverse_factor",
            )))
        candidates.append(candidate)
    return candidates


def required_option_series_identities(facts, direction=None):
    identities = {}
    for identity, fact in facts.items():
        _, kind, instrument_id = identity
        if (
            fact["removed"]
            or (
                kind != "option_series"
                and fact.get("requires_series_drilldown") is not True
            )
            or not option_series_opening_eligible(fact, direction)
        ):
            continue
        name = fact.get("name", instrument_id)
        if name in identities:
            return None
        identities[name] = list(identity)
    return identities


def unfinished_drilldowns(progress):
    completed = set(progress.get("completed", []))
    required = progress.get("required", [])
    return [name for name in required if name not in completed]


def required_subpool_specs(facts, direction):
    specs = {}
    for identity, fact in facts.items():
        if fact["removed"] or fact.get("withdrawn") is True:
            continue
        target_direction, mode = direction, "direct"
        if fact.get("inverse_proxy") is True:
            if identity[1] != "etf_group" or direction != "short":
                continue
            target_direction, mode = "long", "inverse_long"
        if verified_parent_direction(fact) == target_direction:
            specs[fact["name"]] = {
                "identity": list(identity), "proxy_mode": mode,
                "target_signal": TARGET_SIGNAL[target_direction],
            }
    return specs


def subpool_spec_changed(name, spec, identity, fact, parent_direction):
    return required_subpool_specs({identity: fact}, parent_direction).get(name) != spec


def manifest_roster_expanded(original, observed):
    if observed is None:
        return True
    return any(
        name not in original
        or candidate_member_identity(dict(zip(IDENTITY, identity)))
        != candidate_member_identity(dict(zip(IDENTITY, original[name])))
        for name, identity in observed.items()
    )


def subpool_roster_expanded(specs, facts, direction):
    partial = required_subpool_specs(facts, direction)
    return manifest_roster_expanded(
        {name: spec["identity"] for name, spec in specs.items()},
        {name: spec["identity"] for name, spec in partial.items()},
    )


def withdraw_subpools_from_partial_directory(progress, buckets, parent_direction):
    if subpool_roster_expanded(progress["specs"], buckets["members"], parent_direction):
        progress["unconfirmed_roster_expansion"] = True
    inactive = {
        candidate_member_identity(dict(zip(IDENTITY, identity)))
        for field in ("stale_members", "missing_date_proof_members")
        for identity in buckets[field]
    }
    reobserved = {
        candidate_member_identity(dict(zip(IDENTITY, identity))): (identity, fact)
        for identity, fact in buckets["members"].items()
    }
    for name, spec in list(progress["specs"].items()):
        key = candidate_member_identity(dict(zip(IDENTITY, spec["identity"])))
        member = reobserved.get(key)
        if key in inactive or (
            member is not None
            and subpool_spec_changed(name, spec, *member, parent_direction)
        ):
            progress["subpools_withdrawn"] = True
            del progress["specs"][name]
            progress["required"].remove(name)
            if name in progress["completed"]:
                progress["completed"].remove(name)
            progress["subpool_records"].pop(name, None)


def withdraw_series_from_partial_manifest(progress, buckets, direction):
    if manifest_roster_expanded(
        progress["identities"],
        required_option_series_identities(buckets["members"], direction),
    ):
        progress["unconfirmed_roster_expansion"] = True
    readings = serialize_member_buckets(buckets)
    for name, identity in list(progress["identities"].items()):
        market = identity[0]
        dates = progress.get("series_dates", {})
        data_date = dates.get(name, member_target_for_market(
            progress.get("member_targets") or {}, market, progress["row_date"],
        ))
        member = dict(zip(IDENTITY, identity)) | {"data_date": data_date}
        if manifest_member_withdrawn(member, (readings,), parent_direction=direction):
            progress["series_withdrawn"] = True
            del progress["identities"][name]
            dates.pop(name, None)
            progress["required"].remove(name)
            if name in progress["completed"]:
                progress["completed"].remove(name)
            progress["series_records"].pop(name, None)


def layer1_history_pools(state_path, day, *, recovering=False):
    previous_day = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    for report_day in (day, previous_day):
        path = daily_pool_dir(state_path.parent, report_day)
        if report_day == day and recovering:
            yield report_day, load_interrupted_writer_pool(state_path.parent, day)
        else:
            yield report_day, read_visual_pool(path, report_day)


def layer1_history_boards(state_path, day, before, *, recovering=False):
    for report_day, pool in layer1_history_pools(
        state_path, day, recovering=recovering,
    ):
        end = report_window_end(report_day)
        start = end - timedelta(days=1)
        for board in eligible_observations(
            pool["board_observations"], start, end, before,
        ):
            if instant(board["observed_at"]) < before:
                yield board


def layer1_prior_members(args, name, candidate, observed):
    matching = []
    for report_day, pool in layer1_history_pools(
        args.state, args.day, recovering=getattr(args, "unsealed_commit", False),
    ):
        for scan in pool["member_observations"]:
            at = instant(scan["observed_at"])
            complete = scan.get("raw_complete", scan["complete"])
            if (
                scan["group"] != name or at >= observed
                or scan["row_date"] > candidate["row_date"]
                or (not complete and report_day == args.day
                    and scan["row_date"] == candidate["row_date"]
                    and same_scan_version(scan, candidate))
                or (report_day != args.day and not complete)
            ):
                continue
            matching.append((at, report_day, scan))
    if not matching:
        return {}, {}, False
    at, _, scan = max(matching, key=lambda item: item[0])
    raw, complete = extract_raw_members(
        scan, scan["row_date"], at.date().isoformat(),
        page_stamp=instant(scan["page_timestamp"]),
        directory=scan.get("subpool_directory") is True,
        class_direction=scan.get("direction"),
        legacy_unnamed_futures="subpool_directory" not in scan,
    )
    return raw, {}, (
        scan.get("raw_complete", scan["complete"]) and complete
        and scan.get("tail_seen") is True
    )


def member_changes(
    current, complete, previous, previous_complete, stale=None, previous_stale=None,
):
    changes = []
    previous_stale = previous_stale or {}
    for identity, actual in current.items():
        old = previous.get(identity)
        old_stale = previous_stale.get(identity)
        if actual.get("status") == CONFLICTING_IDENTITY or (
            old and old.get("status") == CONFLICTING_IDENTITY
        ):
            continue
        row = {"instrument_id": identity[-1], "kind": "current"}
        if actual["removed"]:
            row["kind"] = "removed"
        elif actual.get("withdrawn") is True:
            row["kind"] = "withdrawn"
        elif old and not old["removed"] and old.get("withdrawn") is not True:
            fields = [field for field in FIELDS if (
                strength_score(actual[field]) != strength_score(old[field])
                if field == "strength"
                else actual[field] != old[field]
            )]
            if fields:
                row.update(kind="changed", fields=fields)
        elif (
            (old and (old["removed"] or old.get("withdrawn") is True))
            or (old_stale and (old_stale["removed"] or old_stale.get("withdrawn")))
            or (old_stale is None and complete and previous_complete)
        ):
            row["kind"] = "added"
        changes.append(row)
    if complete and previous_complete:
        stale = stale or {}
        changes.extend(
            {"instrument_id": identity[-1], "kind": "removed"}
            for identity, fact in previous.items()
            if identity not in current and identity not in stale and not fact["removed"]
            and fact.get("withdrawn") is not True
            and fact.get("status") != CONFLICTING_IDENTITY
        )
    return changes


def component_page_version_valid(
    candidate, page_stamp, observed, report_day, stale_watermark=None, *, group=None,
):
    if page_stamp is None or page_stamp > observed:
        return False
    if page_stamp.date().isoformat() < candidate["row_date"]:
        return False
    market = cash_calendar_market(candidate.get("market"))
    if market is not None and market not in DAYTIME_CLOSE_MARKETS and stale_watermark:
        stale_page = instant(stale_watermark)
        return stale_page is not None and page_stamp > stale_page
    return True


def complete_member_scan(
    state, scope, name, candidate, page_records, *, direction=None,
    manifest_observed_at=None,
):
    version, row_date = candidate["version"], candidate["row_date"]
    targets = candidate.get("member_targets")
    state.setdefault("completed", {})[name] = version
    directions = state.setdefault("completed_directions", {})
    class_directions = scope.setdefault("class_completed_directions", {})
    manifest_times = state.setdefault("completed_manifest_at", {})
    if manifest_observed_at is not None:
        manifest_times[name] = manifest_observed_at
    else:
        manifest_times.pop(name, None)
    if direction is None:
        directions.pop(name, None)
        class_directions.pop(name, None)
    else:
        directions[name] = direction
        class_directions[name] = [version, row_date, direction, manifest_observed_at]
    state.setdefault("completed_dates", {})[name] = row_date
    state.setdefault("completed_page_records", {})[name] = page_records
    completed_targets = state.setdefault("completed_member_targets", {})
    if targets is not None:
        completed_targets[name] = targets
    else:
        completed_targets.pop(name, None)
    scope.get("class_completed_stamps", {}).pop(name, None)
    scope.setdefault("class_completed_records", {})[name] = [
        version, row_date, page_records,
    ]
    if version[0] == "class":
        class_targets = scope.setdefault("class_member_targets", {})
        if targets is not None:
            class_targets[name] = [version[1], targets]
        else:
            class_targets.pop(name, None)
    del state["active"]["candidates"][name]
    for key in ("pending_candidates", "pending_series", "pending_subpools"):
        scope.get(key, {}).pop(name, None)
    reopened = scope.get("reopened_direction_classes")
    if reopened and name in reopened:
        reopened.remove(name)


def subpool_close_pairs(candidate, facts):
    market, row_date = candidate.get("market"), candidate["row_date"]
    pairs = set() if market is None else {(market, row_date)}
    for (market, _, _), fact in facts.items():
        pairs.add((market, fact.get("data_date") or row_date))
    return [list(pair) for pair in sorted(pairs)]


def member_watermark_scope(candidate):
    return [
        candidate["version"], candidate["row_date"], candidate.get("direction_since"),
    ]


def member_watermark(scope, name, candidate):
    previous = scope.get("member_watermarks", {}).get(name, {})
    saved, current = previous.get("scope"), member_watermark_scope(candidate)
    if saved and saved[1:] == current[1:] and same_class_version(
        saved[0], saved[1], current[0], current[1],
    ):
        return previous
    return {}


def record_member_watermark(
    scope, name, candidate, observed, mode, page, *,
    directory_scope=None, invalidated=False,
):
    previous_at = instant(member_watermark(scope, name, candidate).get("observed_at"))
    if previous_at is None or observed >= previous_at:
        scope.setdefault("member_watermarks", {})[name] = {
            "scope": member_watermark_scope(candidate),
            "observed_at": observed.isoformat(),
            "mode": mode, "page": page, "directory_scope": directory_scope or {},
            "invalidated": invalidated,
        }


def candidate_in_epoch(candidate):
    epoch = candidate.get("epoch_scope")
    return epoch is not None and epoch[0] == candidate.get("direction") and (
        pending_class_matches(candidate, epoch[1], epoch[2])
    )


def subpool_observation(state, scope, args, payload, candidate, page_stamp, observed):
    if candidate.get("parent_temperature_verified") is not True:
        return {"status": "unverified", "complete": False}
    direction_since = instant(candidate.get("direction_since"))
    if direction_since is not None and observed < direction_since:
        return {"status": "unverified", "complete": False}
    if candidate.get("epoch_scope") is not None and not candidate_in_epoch(candidate):
        return {"status": "unverified", "complete": False}
    name, page = payload["group"], payload["page"]
    directory = page == CLASS_COMPONENTS
    if not valid_subpool_directory_fields(payload):
        return {"status": "unverified", "complete": False}
    tracker = scope.setdefault("pending_subpools", {})
    progress = candidate.get("subpools") or {}
    manifest_scope = progress.get("directory_scope", {})
    payload_scope = subpool_directory_scope(payload)
    observation_scope = payload_scope if directory else payload_scope or manifest_scope
    previous = member_watermark(scope, name, candidate)
    previous_at = instant(previous.get("observed_at"))
    invalidated_manifest = observed == previous_at and bool(previous.get("invalidated"))
    if previous_at is not None and (
        observed < previous_at
        or (observed == previous_at and (
            previous["mode"] == "direct" or invalidated_manifest
            or observation_scope != previous["directory_scope"]
        ))
    ):
        return {"status": "unverified", "complete": False}
    if progress and not revalidate_pending_scan(
        progress, records_key="subpool_records",
    ):
        tracker.pop(name, None)
        candidate.pop("subpools", None)
        progress = {}
    subpool = payload.get("subpool")
    latest_manifest = instant(
        progress.get("latest_observed_at") or progress.get("observed_at"),
    )
    scope_changed = payload_scope != progress.get("directory_scope", {})
    spec = None
    if directory:
        series = candidate.get("series") or {}
        series_at = instant(
            series.get("latest_observed_at") or series.get("observed_at"),
        )
        if (
            (latest_manifest is not None and observed < latest_manifest)
            or (progress and scope_changed and observed == latest_manifest)
            or (series_at is not None and observed <= series_at)
        ):
            return {"status": "unverified", "complete": False}
    else:
        if (
            not board_text(subpool) or subpool not in unfinished_drilldowns(progress)
            or not board_text(payload.get("source"))
            or observed < instant(progress["observed_at"])
            or (payload_scope and scope_changed)
        ):
            return {"status": "unverified", "complete": False}
        spec = progress["specs"][subpool]
        if payload.get("subpool_identity") != spec["identity"]:
            return {"status": "unverified", "complete": False}
    row_date, targets = candidate["row_date"], candidate.get("member_targets")
    raw, scan_complete = extract_raw_members(
        payload, row_date, observed.date().isoformat(), page=page,
        page_stamp=page_stamp, directory=directory, subpool_spec=spec,
    )
    buckets = project_member_applicability(
        payload | {"explicit_composite": candidate.get("explicit_composite", False),
                   "direction": candidate["direction"]},
        raw, row_date, page=page, member_targets=targets,
        allow_unmapped_parent_match=(candidate.get("explicit_composite", False)
                                     and not candidate.get("lagging_composite")),
        page_stamp=page_stamp, calendar_proofs=candidate.get("target_evidence"),
        report_day=args.day, directory=directory,
    )
    if (
        directory and not scan_complete and progress and scope_changed
        and board_text(payload.get("source"))
    ):
        tracker.pop(name, None)
        candidate.pop("subpools", None)
        progress = {}
        invalidated_manifest = True
    facts = raw
    page_record = [page_stamp.isoformat(), subpool_close_pairs(candidate, facts)]
    if directory and not scan_complete and progress and not scope_changed:
        if directory_has_ambiguous_names(payload):
            progress["unconfirmed_roster_expansion"] = True
        withdraw_subpools_from_partial_directory(
            progress, raw_withdrawal_buckets(raw), candidate["direction"],
        )
        tracker[name] = candidate["subpools"] = progress
    elif directory and scan_complete:
        invalidated_manifest = False
        specs = required_subpool_specs(facts, candidate["direction"])
        if (
            specs != progress.get("specs") or scope_changed
            or progress.get("subpools_withdrawn") is True
            or progress.get("unconfirmed_roster_expansion") is True
        ):
            if observed == latest_manifest:
                return {"status": "unverified", "complete": False}
            progress = {
                "version": candidate["version"], "row_date": row_date,
                "specs": specs,
                "direction": candidate["direction"], "directory_scope": payload_scope,
                "completed": [], "subpool_records": {},
                "observed_at": observed.isoformat(), "page_timestamp": page_record[0],
                "manifest_member_dates": page_record[1],
            }
        progress["required"] = list(specs)
        progress["latest_observed_at"] = observed.isoformat()
        candidate["subpools"] = tracker[name] = progress
    elif not directory and scan_complete:
        progress["completed"].append(subpool)
        progress["subpool_records"][subpool] = page_record
        tracker[name] = progress
    if board_text(payload.get("source")):
        if directory:
            candidate.pop("series", None)
            scope.get("pending_series", {}).pop(name, None)
        record_member_watermark(
            scope, name, candidate, observed, "subpool", page,
            directory_scope=observation_scope, invalidated=invalidated_manifest,
        )
    pending = unfinished_drilldowns(progress)
    complete = scan_complete and not pending and not progress.get(
        "unconfirmed_roster_expansion",
    )
    if complete:
        pages = [manifest_page_record(progress, None),
                 *progress["subpool_records"].values()]
        complete_member_scan(
            state, scope, name, candidate, pages, direction=candidate["direction"],
            manifest_observed_at=progress["observed_at"],
        )
    status = "partial"
    if scan_complete:
        status = "complete" if complete else "subpools_pending"
    result = {
        "status": status, "complete": complete, "changes": [],
        "raw_complete": scan_complete,
        "raw_members": serialize_raw_members(raw),
        "pending_subpools": pending,
    } | serialize_member_buckets(buckets)
    result["drilldown_candidates"] = [] if directory else drilldown_candidates(
        live_candidate_members(buckets, raw, candidate), name, candidate["direction"]
        if spec["proxy_mode"] == "direct" else "inverse_long",
        subpool=subpool, subpool_identity=spec["identity"],
        proxy_mode=spec["proxy_mode"],
    )
    if pending:
        result["pending_subpool_specs"] = {
            name: progress["specs"][name] for name in pending
        }
    return result


def is_btc_class(name, market):
    return name == "BTC" and cash_calendar_market(market) == "CRYPTO"


def crypto_page_name(name):
    return " ".join(normalize("NFKC", name).split()).casefold()


def crypto_page_key(prefix, parts):
    encoded = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return prefix + hashlib.sha256(encoded).hexdigest()[:12]


def crypto_page_scope(candidate):
    binding = [candidate["version"], candidate["row_date"],
               candidate.get("direction_since"), candidate["direction"]]
    if release := collector_release_identity():
        binding.append(release)
    return binding


def crypto_continuity_start(history):
    _, _, since = direction_epoch_state(
        (at, page, complete, direction, ["page", page], day)
        for at, page, complete, direction, _, day in history
    )
    return instant(since)


def crypto_board_history(boards):
    for board in boards:
        row = next((row for row in board["rows"] if row["name"] == "BTC"), None)
        if row is None:
            if (
                board["complete"] and board.get("page_indicator") in (None, "green")
                and "BTC" not in board.get("carried_classes", ())
            ):
                yield board_withdrawal_epoch(board["observed_at"], board["page_timestamp"])
            continue
        strength = strength_value(row.get("strength"))
        if not (
            board_text(row.get("source")) and settled_indicator(row)
            and valid_date(row.get("row_date"))
            and (strength is not None or row_disqualified_without_strength(row))
        ):
            continue
        require_temperature = any("temperature" in item for item in board["rows"])
        direction = (
            strength_direction(strength)
            if is_btc_class("BTC", row.get("market")) and parent_temperature_eligible(
                strength, row, require_temperature=require_temperature,
            )
            else None
        )
        yield (
            board["observed_at"], board["page_timestamp"], board["complete"], direction,
            class_version_key(row, board["page_timestamp"]), row.get("row_date"),
        )


def crypto_candidate_from_history(history, parent):
    _, (direction, version, row_date), since = direction_epoch_state(history)
    if (
        direction is None or row_date != parent.get("row_date")
        or not same_class_version(
            version, row_date, tuple(parent["version_key"]), row_date,
        )
    ):
        return None
    return {
        "version": parent["version_key"], "row_date": row_date,
        "direction_since": since, "direction": direction,
    }


def crypto_page_progress(
    records, candidate, store, observed, *,
    checkpoint=None, gap_at=None, include_committed_stops=False,
):
    """Follow committed page edges in order, with one checkpoint per child."""
    binding = crypto_page_scope(candidate)
    by_task = {}
    for record in records:
        if instant(record["observed_at"]) <= observed and same_checkpoint_binding(
            record["binding"], binding,
        ):
            by_task[record["task_id"]] = record
    seen_pages = set()
    seen_names = set()
    pending, readings, gaps = [], [], []
    pending_at = gap_at or observed
    root = {
        "task_id": "root", "entered_via": {"page_id": "board", "row": "BTC"},
        "parent_breadcrumb": ["资产组合", "大类资产"], "navigation": [],
    }
    todo = [root]
    while todo:
        step = todo.pop()
        task_id = step["task_id"]
        name = crypto_page_name(step["entered_via"]["row"])
        record = by_task.get(task_id)
        if record:
            readings.append(record)
            gaps.extend(record["member_gaps"])
        if record and record["complete"]:
            page_id = record["page_id"]
            if page_id in seen_pages:
                raise DailyJsonCorruptError("duplicate committed BTC page identity")
            seen_pages.add(page_id)
            seen_names.add(name)
            path = [*step["navigation"], record["breadcrumb"][-1]]
            todo.extend({
                "task_id": crypto_page_key("t", [page_id, crypto_page_name(child)]),
                "entered_via": {"page_id": page_id, "row": child},
                "parent_breadcrumb": record["breadcrumb"], "navigation": path,
            } for child in reversed(record["children"]))
            continue
        if name in seen_names and record is None:
            continue
        scope = f"BTC/{task_id}"
        status = (
            checkpoint[1] if checkpoint is not None and checkpoint[0] == scope
            else store.load(scope)
        )
        capped = status["skipped"] and (
            include_committed_stops or instant(status["observed_at"]) <= observed
        )
        if not capped:
            pending.append(step)
        elif include_committed_stops:
            pending_at = max(pending_at, instant(status["observed_at"]))
        gaps.append({
            "scope": scope, "reason": "retry_cap" if capped else "subpools_pending",
            "detected_at": status["observed_at"] if capped else (
                record["observed_at"] if record else None
            ),
        })
    for gap in gaps:
        if gap["detected_at"] is None:
            gap["detected_at"] = pending_at.isoformat()
    return {
        "next": pending[0] if pending else None, "complete": not gaps,
        "gaps": list({(gap["scope"], gap["reason"]): gap for gap in gaps}.values()),
    }, readings


def crypto_committed_records(args):
    if getattr(args, "unsealed_commit", False):
        pool = load_interrupted_writer_pool(args.state.parent, args.day)
    else:
        pool = read_visual_pool(daily_pool_dir(args.state.parent, args.day), args.day)
    return pool.get("crypto_page_observations", ())


def crypto_bound_progress(
    evidence, day, records, candidate, observed, *,
    checkpoint=None, continuous_since=None, gap_at=None, include_committed_stops=False,
):
    binding = crypto_page_scope(candidate)
    store = PageCheckpointStore(evidence, day, binding=binding)
    progress, readings = crypto_page_progress(
        records, candidate, store, observed, checkpoint=checkpoint, gap_at=gap_at,
        include_committed_stops=include_committed_stops,
    )
    if progress["complete"] or continuous_since is None:
        return progress, readings
    # Reuse a finished same-day tree after a board version advance.
    # Each incomplete tree still belongs to a single exact collection binding.
    for record in reversed(records):
        previous = record["binding"]
        if (
            record["task_id"] != "root" or not record["complete"]
            or previous[1] != binding[1] or previous[3] != binding[3]
            or previous[4:] != binding[4:]
            or instant(record["observed_at"]) < continuous_since
            or same_checkpoint_binding(previous, binding)
        ):
            continue
        version, row_date, since, direction = previous[:4]
        prior = {
            "version": version, "row_date": row_date,
            "direction_since": since, "direction": direction,
        }
        prior_store = PageCheckpointStore(evidence, day, binding=previous)
        retained, prior_readings = crypto_page_progress(
            records, prior, prior_store, observed,
            include_committed_stops=include_committed_stops,
        )
        if retained["complete"]:
            return retained, prior_readings
    return progress, readings


def current_btc_checkpoint_stop(args, release):
    evidence = args.state.parent
    committed = committed_operation_binding(evidence.parent, evidence, args.day, "BTC")
    if committed is not None:
        binding, _ = committed
        operation = binding.get("operation_proof", {})
        if operation.get("action") == "checkpoint" and btc_checkpoint_scope(
            operation.get("scope_key"),
        ):
            epoch = binding["checkpoint_transition"]["binding"]
            if epoch[4:] == ([release] if release is not None else []):
                return binding
    return None


def crypto_live_progress(
    args, candidate, observed, records=None, *,
    checkpoint=None, continuous_since=None, include_committed_stops=False,
):
    records = crypto_committed_records(args) if records is None else records
    if getattr(args, "action", None) != "checkpoint" and not getattr(
        args, "unsealed_commit", False,
    ):
        evidence = args.state.parent
        if binding := current_btc_checkpoint_stop(args, collector_release_identity()):
            operation = binding["operation_proof"]
            scope = operation["scope_key"]
            checkpoint_binding = binding["checkpoint_transition"]["binding"]
            store = PageCheckpointStore(evidence, args.day, binding=checkpoint_binding)
            saved = store.load(scope)
            if not saved["skipped"] or (
                operation["hard_stop"] and not saved["hard_stop"]
            ):
                raise DailyJsonCorruptError(
                    "committed checkpoint stop has not synchronized",
                )
    return crypto_bound_progress(
        args.state.parent, args.day, records, candidate, observed,
        checkpoint=checkpoint, continuous_since=continuous_since,
        include_committed_stops=include_committed_stops,
    )


def crypto_page_location(payload, step):
    crumb = payload.get("breadcrumb")
    if not (isinstance(crumb, list) and len(crumb) >= 3 and all(
        safe_identity(part, None) for part in crumb
    )):
        return None
    normalized = list(map(crypto_page_name, crumb))
    entered_via = payload.get("entered_via")
    if step is None or step["entered_via"] != entered_via:
        return None
    if normalized[-1] != crypto_page_name(entered_via["row"]):
        return None
    if step["task_id"] == "root":
        if normalized != ["金融资产", "加密币", "btc"]:
            return None
    elif normalized[:2] != ["资产组合", "加密币组合"]:
        return None
    return crypto_page_key("p", normalized)


def crypto_page_sections(payload):
    sections, rows = payload.get("sections"), payload.get("members")
    if not (
        isinstance(sections, list) and sections and isinstance(rows, list)
        and all(isinstance(section, dict) and safe_identity(section.get("name"), None)
                for section in sections)
        and all(isinstance(row, dict) and safe_identity(row.get("section"), None)
                for row in rows)
    ):
        return False
    counts = Counter(row["section"] for row in rows)
    names = {section["name"] for section in sections}
    return (
        len(names) == len(sections) and counts.keys() <= names
        and all(count_reconciled(
            {"source": payload.get("source"), "tail_seen": section.get("tail_seen"),
             "tail_evidence": section.get("tail_evidence")},
            section.get("count"), counts[section["name"]], allow_zero_visible=True,
        ) for section in sections)
    )


def crypto_member_details(row, candidate, page_stamp, observed, day):
    detail_at = instant(row.get("observed_at"))
    data_date = valid_date(row.get("data_date"))
    if not (
        detail_at and page_stamp <= detail_at <= observed
        and data_date and data_date < page_stamp.date().isoformat()
        and board_text(row.get("detail_source"))
    ):
        return None
    market = row["market"]
    proofs = candidate.get("target_evidence")
    targets = candidate.get("member_targets")
    bucket, fields = resolve_member_date_status(
        {"group": "BTC", "section_groups": True}, market, data_date,
        candidate["row_date"], member_targets=targets, page_stamp=page_stamp,
        calendar_proofs=proofs, report_day=day, observed=detail_at,
        allow_unmapped_parent_match=True, has_detail_source=True,
    )
    if bucket != "members":
        return None
    target = member_target_for_market(targets or {}, market, candidate["row_date"])
    verified = bool(close_floor_proof(proofs, market, target, day, detail_at))
    return fields | {
        "observed_at": detail_at.isoformat(), "calendar_verified": verified,
    }


def crypto_page_rows(payload, candidate, path, page_stamp, observed, day):
    """Validate counts and rows before offering children or selecting candidates."""
    if payload.get("strength_column") not in ("加密币内排名", "页面内排名"):
        return None
    if not crypto_page_sections(payload):
        return None
    self_row = payload.get("self_row")
    page_name = crypto_page_name(path[-1])
    if self_row is not None and not (
        isinstance(self_row, dict) and safe_identity(self_row.get("name"), None)
        and crypto_page_name(self_row["name"]) == page_name
    ):
        return None
    self_kind = self_row.get("row_type") if len(path) == 1 and self_row else None
    if len(path) == 1 and self_kind not in ("instrument", "group", "list"):
        return None
    rows = payload["members"]
    if self_kind == "instrument":
        if not (
            board_text(self_row.get("source"))
            and observation_product(self_row.get("instrument_type"), "CRYPTO") == "crypto"
        ):
            return None
        instrument_id, code = self_row.get("instrument_id"), self_row.get("code")
        codes = (instrument_id,) if code in (None, "") else (instrument_id, code)
        try:
            if any(
                crypto_query_code(value, None)[1].lower() != page_name
                for value in codes
            ):
                return None
        except FactsMissing:
            return None
        self_row = self_row | {"detail_source": self_row["source"]}
        if self_row.get("observed_at") is None:
            self_row["observed_at"] = observed.isoformat()
        rows = [self_row, *rows]

    children, members, gaps = [], [], []
    navigation_names = set()
    direction = candidate["direction"]
    for row in rows:
        kind, name = row.get("row_type"), row.get("name")
        market = cash_calendar_market(row.get("market"))
        if kind not in ("list", "group", "instrument") or not safe_identity(
            name, market if kind == "instrument" else None,
        ):
            return None
        key = crypto_page_name(name)
        if self_kind == kind == "instrument" and key == page_name and row is not self_row:
            if row.get("status") == CONFLICTING_IDENTITY:
                members[0]["status"] = CONFLICTING_IDENTITY
            members[0].update({
                flag: True for flag in ("withdrawn", "removed", *MEMBER_RISK_FLAGS)
                if row.get(flag) is True
            })
            continue
        if kind != "instrument":
            if key in navigation_names:
                return None
            navigation_names.add(key)
            if key == "大类资产":
                continue
        raw_strength = row.get("crypto_strength")
        if kind != "instrument" and (
            raw_strength == "-" or (kind == "list" and raw_strength is None)
        ):
            children.append(name)
            continue
        score = strength_score(raw_strength)
        signals = row.get("signals")
        temperature = row.get("temperature")
        if not (
            score is not None and temperature in TEMPERATURES
            and isinstance(signals, list)
            and all(safe_identity(signal, None) for signal in signals)
        ):
            return None
        in_range = strength_meets_direction(score, direction)
        if kind != "instrument":
            if in_range and parent_temperature_direction_ok(
                temperature, direction, row,
            ):
                children.append(name)
            continue
        if not (
            safe_identity(row.get("market"), None)
            and safe_identity(row.get("instrument_type"), None)
            and not is_subpool_type(row["instrument_type"])
            and safe_identity(row.get("instrument_id"), market)
            and (row.get("code") in (None, "")
                 or safe_identity(row["code"], market))
            and type(row.get("removed")) is bool
            and ("withdrawn" not in row or type(row["withdrawn"]) is bool)
            and ("currency" not in row or (
                isinstance(row["currency"], str)
                and re.fullmatch(r"[A-Z][A-Z0-9]{1,11}", row["currency"])
            ))
        ):
            return None
        flags = member_risk_flags(row)
        if flags is None:
            return None
        members.append(select_fields(row, (
            *IDENTITY, *FIELDS, *MEMBER_CHANNEL_FIELDS, "name", "data_date", "code",
            "source", "detail_source", "observed_at", "removed", "withdrawn",
            "section",
        )) | flags | {"strength": str(score), "hit": in_range
                      and TARGET_SIGNAL[direction] in signals})
        if row.get("status") == CONFLICTING_IDENTITY:
            members[-1]["status"] = CONFLICTING_IDENTITY
    identified = [(tuple(row[field] for field in IDENTITY), row) for row in members]
    raw_conflicts, alias_conflicts = member_identity_conflicts(identified)
    conflicts = raw_conflicts | alias_conflicts
    selected, retained = [], []
    for identity, row in identified:
        reason = None
        if identity in conflicts:
            reason = "conflicting_identity"
        elif row.get("withdrawn") is True and (row["hit"] or not row.get("data_date")):
            reason = "member_withdrawn"
        elif row["hit"] and not row["removed"] and row.get("withdrawn") is not True:
            details = crypto_member_details(row, candidate, page_stamp, observed, day)
            if details is None:
                reason = "missing_date_proof_on_signal"
            else:
                row.update(details)
                selected.append(row)
                retained.append(row)
        if reason:
            retained.append(row)
            gaps.append({
                "scope": daily_gap_scope(path, row), "reason": reason,
                "detected_at": observed.isoformat(),
            })
    return children, members, retained, selected, gaps


def crypto_page_observation(args, payload, candidate, page_stamp, observed):
    records = crypto_committed_records(args)
    binding = crypto_page_scope(candidate)
    # A late observation cannot reuse a task from older committed progress.
    latest = max((
        instant(record["observed_at"]) for record in records
        if same_checkpoint_binding(record["binding"], binding)
    ), default=observed)

    def reject():
        progress, _ = crypto_live_progress(
            args, candidate, max(latest, observed), records,
            include_committed_stops=True,
        )
        return {"status": "unverified", "complete": False, "crypto_tree": progress}

    if observed < latest:
        return reject()
    progress, readings = crypto_live_progress(args, candidate, observed, records)
    step = progress["next"]
    if (page_id := crypto_page_location(payload, step)) is None:
        return reject()
    if not board_text(payload.get("source")) or any(
        record["complete"] and record["page_id"] == page_id for record in readings
    ):
        return reject()
    checkpoint = PageCheckpointStore(args.state.parent, args.day, binding=binding)
    stop = checkpoint.load(f"BTC/{step['task_id']}")
    if stop["skipped"]:
        return reject()
    path = [*step["navigation"], payload["breadcrumb"][-1]]
    rows = crypto_page_rows(payload, candidate, path, page_stamp, observed, args.day)
    children, members, retained, selected, gaps = rows or ([], [], [], [], [])
    record = {
        **select_fields(payload, (
            "page", "group", "source", "breadcrumb", "entered_via",
            "sections", "strength_column", "self_row",
        )),
        "task_id": step["task_id"], "page_id": page_id, "path": path,
        "binding": binding,
        "page_timestamp": page_stamp.isoformat(), "observed_at": observed.isoformat(),
        "complete": rows is not None and not gaps,
        "children": children, "members": retained, "selected_members": selected,
        "member_gaps": gaps,
    }
    progress, _ = crypto_live_progress(args, candidate, observed, [*records, record])
    args.crypto_page_record = record
    return {
        "status": ("complete" if progress["complete"] else
                   "subpools_pending" if record["complete"] else "partial"),
        "complete": progress["complete"], "crypto_tree": progress,
        "raw_members": members,
        "drilldown_candidates": drilldown_candidates(
            selected if record["complete"] else (), "BTC", candidate["direction"],
            delivery_path=path, btc_page=True,
        ),
    }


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
    btc_class = is_btc_class(name, candidate["market"])
    if btc_class and payload.get("page") != CRYPTO_COMPONENTS:
        return {
            "status": "unverified", "complete": False,
            "required_page": CRYPTO_COMPONENTS,
        }
    proof_version = payload.get("class_version")
    page_stamp = page_time(payload)
    scope = read_probe_scope(state, args)
    stale_watermark = raw_class_watermark(scope, name, candidate["row_date"])
    if (
        not component_page_version_valid(
            candidate, page_stamp, observed, args.day, stale_watermark, group=name,
        )
        or (
            candidate["version"][0] == "class"
            and proof_version != candidate["version"][1]
        )
    ):
        return {"status": "version_unverified", "complete": False}
    page = payload.get("page")
    if btc_class:
        return crypto_page_observation(args, payload, candidate, page_stamp, observed)
    if page == CRYPTO_COMPONENTS:
        return {"status": "unverified", "complete": False}
    if page == SUBPOOL_COMPONENTS or is_subpool_directory(payload):
        return subpool_observation(
            state, scope, args, payload, candidate, page_stamp, observed,
        )
    if page == CLASS_COMPONENTS and not valid_subpool_directory_fields(payload):
        return {"status": "unverified", "complete": False}
    watermark = member_watermark(scope, name, candidate)
    watermark_at = instant(watermark.get("observed_at"))
    older_first_level = (
        page == CLASS_COMPONENTS and watermark_at is not None
        and observed < watermark_at
    )
    if watermark_at is not None and (
        (watermark["mode"] == "subpool" and observed <= watermark_at)
        or (older_first_level and watermark.get("page") != SERIES_COMPONENTS)
    ):
        return {"status": "unverified", "complete": False}
    series = payload.get("series")
    subpools = candidate.get("subpools")
    if page == CLASS_COMPONENTS and subpools and observed <= instant(
        subpools.get("latest_observed_at") or subpools.get("observed_at"),
    ):
        return {"status": "unverified", "complete": False}
    series_progress = scope.setdefault("pending_series", {})
    parent_scan = candidate.get("series") or {}
    market = candidate["market"]
    if parent_scan and not revalidate_pending_scan(
        parent_scan, records_key="series_records",
    ):
        series_progress.pop(name, None)
        candidate.pop("series", None)
        parent_scan = {}
    manifest_at = instant(parent_scan.get("observed_at"))
    latest_manifest_read = instant(parent_scan.get("latest_observed_at")) or manifest_at
    pending = unfinished_drilldowns(parent_scan)
    if page == SERIES_COMPONENTS:
        if (
            series not in pending
            or (expected := parent_scan.get("identities", {}).get(series)) is None
            or not board_text(payload.get("source"))
            or payload.get("series_identity") != expected
            or manifest_at is None or observed < manifest_at
        ):
            return {"status": "unverified", "complete": False}
    elif latest_manifest_read is not None and observed < latest_manifest_read:
        return {"status": "unverified", "complete": False}
    member_targets = candidate.get("member_targets")
    class_direction = None
    if (
        page == CLASS_COMPONENTS and direct_class_needs_direction(payload)
        and candidate.get("parent_temperature_verified") is True
        and candidate_in_epoch(candidate)
        and (direction_since := instant(candidate.get("direction_since"))) is not None
        and observed >= direction_since
    ):
        class_direction = candidate.get("direction")
    scan_page = SERIES_COMPONENTS if page == SERIES_COMPONENTS else CLASS_COMPONENTS
    raw, scan_complete = extract_raw_members(
        payload, candidate["row_date"], observed.date().isoformat(),
        page=scan_page, page_stamp=page_stamp, class_direction=class_direction,
    )
    buckets = project_member_applicability(
        payload | {"explicit_composite": candidate.get("explicit_composite", False),
                   "direction": candidate["direction"]},
        raw, candidate["row_date"], page=scan_page,
        member_targets=member_targets,
        allow_unmapped_parent_match=(candidate.get("explicit_composite", False)
                                     and not candidate.get("lagging_composite")),
        page_stamp=page_stamp, calendar_proofs=candidate.get("target_evidence"),
        report_day=args.day,
    )
    facts = raw
    member_dates = {(market, fact["data_date"])
                    for (market, _, _), fact in facts.items()
                    if fact["data_date"] is not None}
    pairs = (
        [[market, candidate["row_date"]]]
        if market is not None else sorted(member_dates)
    )
    page_record = [page_stamp.isoformat(), pairs]
    if page == SERIES_COMPONENTS:
        if scan_complete:
            parent_scan["completed"].append(series)
            parent_scan["series_records"][series] = page_record
        pending = unfinished_drilldowns(parent_scan)
        series_progress[name] = parent_scan
        changes = []
    else:
        identities = (
            required_option_series_identities(facts, candidate["direction"])
            if scan_complete else None
        )
        roster_changed = (
            identities != parent_scan.get("identities")
            or parent_scan.get("series_withdrawn") is True
            or parent_scan.get("unconfirmed_roster_expansion") is True
        )
        # A newer series leaf does not supersede its verified first-level manifest.
        if older_first_level and (
            observed != latest_manifest_read or not identities
            or roster_changed
        ):
            return {"status": "unverified", "complete": False}
        if identities is None:
            scan_complete = False
        if scan_complete:
            if observed in (manifest_at, latest_manifest_read) and roster_changed:
                return {"status": "unverified", "complete": False}
            if identities:
                # An identical manifest continues the verified series scan.
                # A changed roster supersedes that manifest's completion proof.
                if roster_changed:
                    parent_scan = {
                        "version": candidate["version"],
                        "row_date": candidate["row_date"],
                        "member_targets": member_targets,
                        "required": list(identities), "identities": identities,
                        "series_dates": {
                            child: facts[tuple(identity)]["data_date"]
                            for child, identity in identities.items()
                        },
                        "completed": [],
                        "observed_at": observed.isoformat(),
                        "page_timestamp": page_stamp.isoformat(),
                        "manifest_member_dates": page_record[1],
                        "series_records": {},
                    }
                parent_scan["latest_observed_at"] = observed.isoformat()
                pending = unfinished_drilldowns(parent_scan)
                candidate["series"] = series_progress[name] = parent_scan
            else:
                pending = []
                candidate.pop("series", None)
                parent_scan = {}
        elif page == CLASS_COMPONENTS and parent_scan:
            withdraw_series_from_partial_manifest(
                parent_scan, raw_withdrawal_buckets(raw), candidate["direction"],
            )
            parent_scan["latest_observed_at"] = observed.isoformat()
            pending = unfinished_drilldowns(parent_scan)
            candidate["series"] = series_progress[name] = parent_scan
        previous, previous_stale, previous_complete = layer1_prior_members(
            args, name, candidate, observed,
        )
        changes = member_changes(
            facts, scan_complete and payload.get("tail_seen") is True,
            previous, previous_complete,
            previous_stale=previous_stale,
        )
    if page in (CLASS_COMPONENTS, SERIES_COMPONENTS) and board_text(
        payload.get("source"),
    ):
        if page == CLASS_COMPONENTS:
            scope.get("pending_subpools", {}).pop(name, None)
            candidate.pop("subpools", None)
        invalidated = page == CLASS_COMPONENTS and not scan_complete and bool(subpools)
        record_member_watermark(
            scope, name, candidate, observed, "direct", page, invalidated=invalidated,
        )
    complete = scan_complete and not pending and not parent_scan.get(
        "unconfirmed_roster_expansion",
    )
    if complete:
        page_records = (
            [
                manifest_page_record(parent_scan, market),
                *parent_scan["series_records"].values(),
            ]
            if page == SERIES_COMPONENTS else [page_record]
        )
        complete_member_scan(
            state, scope, name, candidate, page_records,
            direction=candidate["direction"],
            manifest_observed_at=observed.isoformat() if class_direction else None,
        )
    status = (
        "complete" if complete else "series_pending" if scan_complete else "partial"
    )
    result = {
        "status": status,
        "complete": complete,
        "raw_complete": scan_complete,
        "raw_members": serialize_raw_members(raw),
        "changes": changes,
    } | serialize_member_buckets(buckets)
    result["drilldown_candidates"] = drilldown_candidates(
        live_candidate_members(buckets, raw, candidate), name, candidate["direction"],
    )
    if pending:
        result["pending_series"] = pending
    return result


def recovery_observation_allowed(observed, launched_at, day):
    if observed is None or observed < launched_at:
        return False
    observed_day = observed.date()
    active_day = observed_day + timedelta(days=int(observed.hour >= 16))
    return day in {observed_day.isoformat(), active_day.isoformat()}


def current_time():
    return datetime.now(TAIPEI)


def reverify_grant(probe_state, visual, args, observed):
    grant = probe_state.get("reverify") if probe_state else None
    if not isinstance(grant, dict):
        return False
    token = grant.get("token")
    issued_at = instant(grant.get("issued_at"))
    expires_at = instant(grant.get("expires_at"))
    now = current_time()
    return (
        grant.get("outcome") == "dispatched"
        and grant.get("day") == args.day
        and grant.get("launch") == args.launch
        and grant.get("blocked_at") == visual.get("blocked_at")
        and isinstance(token, str) and re.fullmatch(r"[0-9a-f]{32}", token)
        and re.fullmatch(r"[0-9a-f]{32}", args.reverify_token)
        and hmac.compare_digest(token, args.reverify_token)
        and issued_at is not None and expires_at is not None
        and issued_at <= observed <= now <= expires_at
    )


def read_locked_probe_state(home, locks):
    directory = home / ".config/trend-animals/daily-state"
    path = directory / "wechat-probe-state.json"
    try:
        require_private_dir(directory)
        path.lstat()
        lock_probe_state(directory, locks)
        state = read_json(path)
    except BlockingIOError:
        raise ValueError(
            "hourly probe state is temporarily busy; retry shortly"
        ) from None
    except (OSError, ValueError):
        return path, None
    if type(state.get("schema")) is not int or state["schema"] != 1 or any(
        state.get(key) is not None and not isinstance(state[key], dict)
        for key in ("active_incident", "reverify")
    ):
        return path, None
    return path, state


def lock_probe_state(directory, locks):
    # Acquire the scheduler's lock before the visual state's lock.
    for attempt in range(PROBE_LOCK_ATTEMPTS):
        try:
            locks.enter_context(state_lock(directory / "hourly", nofollow=True))
            return
        except BlockingIOError:
            if attempt + 1 == PROBE_LOCK_ATTEMPTS:
                raise
            sleep(PROBE_LOCK_DELAY)


def finish_probe_recovery(path, probe_state, status, *, verified):
    if status == "recovered":
        probe_state["active_incident"] = None
        probe_state.pop("last_reopen_blocked_at", None)
        probe_state.pop("hourly_refresh", None)
        probe_state.pop("morning_refresh", None)
    if verified:
        probe_state["reverify"].update(
            token=None,
            outcome="still_blocked" if status == "login_security" else status,
        )
    save(path, probe_state)


def verified_remote_recovery(payload):
    remote = payload.get("remote_recovery")
    return (
        isinstance(remote, dict)
        and remote.get("window_visible") is True
        and remote.get("mode") in ("direct", "qr")
        and (remote["mode"] == "direct" or remote.get("qr_cleanup_verified") is True)
    )


def verified_pending_qr_cleanup(payload):
    remote = payload.get("remote_recovery")
    return (
        isinstance(remote, dict)
        and remote.get("mode") == "qr"
        and remote.get("qr_cleanup_verified") is True
        and remote.get("pending_qr_cleanup_verified") is True
    )


def login_blocker(payload):
    return payload.get("blocker") == "login_security" and board_text(
        payload.get("source")
    )


def set_login_hard_stop(state, payload):
    if payload.get("hard_stop") is True:
        state["login_hard_stop"] = True


def record_login_blocker(state, payload, slot, observed):
    if state.get("login_blocked"):
        blocked_at = instant(state.get("blocked_at"))
        if (
            payload.get("refresh_blocker") is not True
            or blocked_at is None
            or observed <= blocked_at
        ):
            return False
    state.update(login_blocked=True, blocked_at=observed.isoformat(), slot=slot)
    set_login_hard_stop(state, payload)
    if payload.get("qr_cleanup_pending") is True:
        state["qr_cleanup_pending"] = True
    state.pop("active", None)
    return True


def apply_observation(
    state, args, payload, slot, observed, *, host_reverify_verified=False,
):
    empty = {"candidates": [], "complete": False}
    latest = instant(state.get("slot"))
    if args.action == "recover":
        if state.get("login_blocked") is not True:
            status = "stale_slot" if latest and slot < latest else "recovery_unverified"
            return empty | {"status": status}
        if args.reverify_token is not None and not host_reverify_verified:
            return empty | {"status": "recovery_unverified"}
        observed_hour = observed.replace(minute=0, second=0, microsecond=0)
        if login_blocker(payload) and (
            host_reverify_verified or payload.get("refresh_blocker") is True
        ):
            if latest is None or observed_hour >= latest:
                recorded = record_login_blocker(
                    state, payload, observed_hour.isoformat(timespec="minutes"),
                    observed,
                )
                if (
                    recorded and payload.get("qr_cleanup_pending") is not True
                    and verified_pending_qr_cleanup(payload)
                ):
                    state.pop("qr_cleanup_pending", None)
                if (
                    host_reverify_verified
                    and payload.get("refresh_blocker") is not True
                ):
                    set_login_hard_stop(state, payload)
            return empty | {"status": "login_security"}
        updated = page_time(payload)
        blocked_at = instant(state.get("blocked_at"))
        if state.get("qr_cleanup_pending") is True and not (
            verified_pending_qr_cleanup(payload) and verified_remote_recovery(payload)
        ):
            return empty | {"status": "recovery_unverified"}
        if not (
            blocked_at is not None and blocked_at < observed
            and (latest is None or observed_hour >= latest)
            and (
                payload.get("manual_confirmation") is True
                or (host_reverify_verified and "remote_recovery" not in payload)
                or verified_remote_recovery(payload)
            )
            and visual_scope(payload)
            and updated is not None and updated <= observed
        ):
            return empty | {"status": "recovery_unverified"}
        state.update(
            login_blocked=False, slot=observed_hour.isoformat(timespec="minutes"),
        )
        state.pop("active", None)
        state.pop("blocked_at", None)
        state.pop("login_hard_stop", None)
        state.pop("qr_cleanup_pending", None)
        record_verified_visual(state, observed)
        return empty | {"status": "recovered"}
    if latest and slot < latest:
        return empty | {"status": "stale_slot"}
    if login_blocker(payload):
        already_blocked = state.get("login_blocked")
        record_login_blocker(state, payload, args.slot, observed)
        if already_blocked:
            return empty | {"status": "login_security"}
        notice = (
            LOGIN_HARD_STOP_NOTICE if state.get("login_hard_stop") else LOGIN_NOTICE
        )
        return empty | {"status": "login_security", "notice": notice}
    if state.get("login_blocked"):
        return empty | {"status": "login_security"}
    if slot != latest:
        state["slot"] = args.slot
        state.pop("active", None)
    if args.action == "board":
        if state.get("active") and state["active"].get("launch") == args.launch:
            return empty | {"status": "board_already_observed"}
        return board_observation(state, args, payload, observed)
    return members_observation(state, args, payload, observed)


COUNT_PROOF = (
    "tail_seen", "tail_evidence", "head_evidence", "page_evidence", "source",
    "removed_count", "removed_evidence", "tail_reconciled", "reconciliation_evidence",
    "non_instrument_count", "non_instrument_evidence", "section_index",
)
BOARD_PROOF = ("app", "page", "group", "header_count", "page_indicator", *COUNT_PROOF)
BOARD_ROW = (
    "name", "strength", "row_date", "version", "source", "market", "indicator",
    "temperature",
)


def select_fields(value, fields):
    return {key: value[key] for key in fields if key in value}


def board_roster(rows):
    """Keep unambiguous visible class names, even when a field was unreadable."""
    if not isinstance(rows, list):
        return {}
    roster, duplicates = {}, set()
    for row in rows:
        if isinstance(row, dict) and board_text(row.get("name")):
            name = row["name"].strip()
            if name in roster:
                duplicates.add(name)
            roster[name] = (
                select_fields(row, BOARD_ROW) | {"name": name}
                | canonical_board_signals(row)
            )
    for name in duplicates:
        del roster[name]
    return roster


def read_visual_pool(path, day, launch=None):
    return load_daily_pool(path, day, legacy_launch=launch)


def collection_pool(args):
    path = daily_pool_dir(args.state.parent, args.day)
    return path if daily_pool_has_records(path) else path.with_name(
        f"visual-evidence-pool-{args.launch}.json",
    )


def report_window_end(day):
    return datetime.fromisoformat(day + "T16:00:00").replace(tzinfo=TAIPEI)


def archive_visual(args, payload, result, observed, candidate, launched_at, state):
    status = result["status"]
    if args.action == "board" and status in {"baseline", "current", "partial"}:
        kind = "board_observations"
        record = select_fields(payload, BOARD_PROOF) | {
            "rows": list(board_roster(payload.get("rows")).values()),
            "complete": status != "partial",
        }
        decisions = {
            row["name"]: row["reason"] for row in result.get("class_decisions", ())
            if row["reason"] in DAILY_PENDING_REASONS
            or row["reason"] in {
                "ineligible_strength_or_temperature", "already_completed",
            }
        }
        if decisions:
            record["daily_class_decisions"] = decisions
        if result.get("carried_classes"):
            record["carried_classes"] = result["carried_classes"]
        if record.get("page_indicator") not in (None, "green", "flashing_yellow"):
            del record["page_indicator"]
        if targets := declared_member_targets(payload, args.day, observed):
            record["member_targets"] = targets
            if proofs := calendar_evidence_for_targets(payload, targets):
                record["target_evidence"] = proofs
        if withdrawn := explicit_calendar_withdrawals(payload):
            record["withdrawn_markets"] = sorted(withdrawn)
        if conflicting := conflicting_calendar_families(payload, args.day, observed):
            record["conflicting_calendar_families"] = sorted(conflicting)
    elif args.action == "members" and getattr(args, "crypto_page_record", None):
        kind = "crypto_page_observations"
        record = args.crypto_page_record
    elif (
        args.action == "members"
        and status in {"complete", "partial", "series_pending", "subpools_pending"}
        and payload.get("page") in (
            CLASS_COMPONENTS, SERIES_COMPONENTS, SUBPOOL_COMPONENTS,
        )
        and board_text(payload.get("source"))
    ):
        is_series = payload["page"] == SERIES_COMPONENTS
        kind = "series_observations" if is_series else "member_observations"
        is_subpool = payload["page"] == SUBPOOL_COMPONENTS
        directory = is_subpool_directory(payload)
        # Keep the original per-row provenance for each verified fact.
        members = payload.get("members")
        sources = {
            tuple(row[field] for field in IDENTITY): row["source"]
            for row in members if isinstance(row, dict)
            and all(board_text(row.get(field)) for field in (*IDENTITY, "source"))
        } if isinstance(members, list) else {}
        record = select_fields(payload, ("group", "page", "member_count", *COUNT_PROOF))
        progress = candidate.get("series")
        market = candidate.get("market")
        record["market"] = market
        if candidate.get("lagging_composite"):
            record["lagging_composite"] = True
        stale_watermark = raw_class_watermark(read_probe_scope(state, args),
                                               record["group"], candidate["row_date"])
        if stale_watermark is not None:
            record["stale_watermark"] = stale_watermark
        record["direction"] = candidate["direction"]
        record["calendar_verified"] = candidate.get("calendar_verified", False)
        record["raw_complete"] = result["raw_complete"]
        record["explicit_composite"] = candidate.get("explicit_composite", False)
        if "member_targets" in candidate:
            record["member_targets"] = candidate["member_targets"]
        if "target_evidence" in candidate:
            record["target_evidence"] = candidate["target_evidence"]
        if is_series:
            record.update(select_fields(payload, ("series", "expiry_groups")))
            record["manifest_page_timestamp"] = progress["page_timestamp"]
            record["manifest_observed_at"] = progress["observed_at"]
            record["series_identity"] = payload["series_identity"]
            record["expiry_group_schema"] = 1
        elif is_subpool:
            kind = "subpool_observations"
            manifest = candidate["subpools"]
            subpool = payload["subpool"]
            spec = manifest["specs"][subpool]
            record.update(
                subpool=subpool, subpool_identity=spec["identity"],
                target_signal=spec["target_signal"], proxy_mode=spec["proxy_mode"],
                manifest_page_timestamp=manifest["page_timestamp"],
                manifest_observed_at=manifest["observed_at"],
            )
            record.update(manifest.get("directory_scope", {}))
        elif directory:
            record.update(subpool_directory=True, direction=candidate["direction"])
            if ambiguous := sorted(directory_ambiguous_names(payload)):
                record["ambiguous_subpool_names"] = ambiguous
            record.update(subpool_directory_scope(payload))
            if group_counts(payload.get("section_groups")) is not None:
                record["section_groups"] = payload["section_groups"]
            manifest = candidate.get("subpools")
            if status != "partial" and manifest["observed_at"] != observed.isoformat():
                record["manifest_observed_at"] = manifest["observed_at"]
                record["manifest_page_timestamp"] = manifest["page_timestamp"]
        elif (
            status == "series_pending"
            and progress["observed_at"] != observed.isoformat()
        ):
            record["manifest_observed_at"] = progress["observed_at"]
            record["manifest_page_timestamp"] = progress["page_timestamp"]
        member_fields = (
            *IDENTITY, *FIELDS, *MEMBER_METADATA, *MEMBER_CHANNEL_FIELDS,
            "data_date", "removed", "withdrawn", "code", "detail_source",
        )
        if directory or is_subpool:
            member_fields += (*SUBPOOL_METADATA, "source")
        elif not is_series:
            record.update(subpool_directory_scope(payload))
            if payload.get("subpool_directory") is False:
                record["subpool_directory"] = False
            if group_counts(payload.get("section_groups")) is not None:
                record["section_groups"] = payload["section_groups"]
            member_fields += (
                "section_group", "date_verified_by",
                *MEMBER_RISK_FLAGS,
            )
        rows = []
        for row in result["raw_members"]:
            normalized = select_fields(row, member_fields)
            if row.get("status") == CONFLICTING_IDENTITY:
                normalized["status"] = CONFLICTING_IDENTITY
            if "source" not in normalized:
                normalized["source"] = sources[tuple(row[field] for field in IDENTITY)]
            rows.append(normalized)
        record.update(version=candidate["version"], row_date=candidate["row_date"],
                      members=rows)
    else:
        return
    record.update(
        page_timestamp=page_time(payload).isoformat(), observed_at=observed.isoformat(),
    )
    if "raw_complete" in record:
        record["complete"] = consumer_scan_complete(record, result, args.day)
    if getattr(args, "capture_authorized", False):
        record.update(
            frame_schema=2, capture_slot=args.slot, capture_launch=args.launch,
        )
    if observed < launched_at:
        raise ValueError("invalid visual evidence timestamp")
    path = daily_pool_dir(args.state.parent, args.day)
    pool, refs = load_daily_pool_with_files(path, args.day, legacy_launch=args.launch)
    pool[kind] = [*pool.get(kind, ()), record]
    end = report_window_end(args.day)
    start = end - timedelta(days=1)
    boards = eligible_observations(pool["board_observations"], start, end, end)
    stale_watermarks = pool_stale_class_watermarks(boards, args.day)
    board_markets = pool_board_markets(boards)
    eligible_observations(
        pool["member_observations"], start, end, cutoff=None,
        member_page=CLASS_COMPONENTS, stale_watermarks=stale_watermarks,
        board_markets=board_markets, board_records=boards,
    )
    eligible_observations(
        pool.get("series_observations", []), start, end, cutoff=None,
        member_page=SERIES_COMPONENTS, stale_watermarks=stale_watermarks,
        board_markets=board_markets,
    )
    eligible_observations(
        pool.get("subpool_observations", []), start, end, cutoff=None,
        member_page=SUBPOOL_COMPONENTS, stale_watermarks=stale_watermarks,
        board_markets=board_markets,
    )
    if getattr(args, "capture_authorized", False):
        validate_archived_identity(kind, record)
        refs[kind].append({"file": "!incoming", "kind": kind})
        for snapshot, _ in project_daily_class_snapshots(
            args.state.parent, args.day, pool_inputs=(pool, refs),
        ).values():
            validate_class_snapshot(snapshot)
    committed = write_pool_record(path, args.day, kind, record)
    return {"kind": kind, "file": committed.name,
            "sha256": hashlib.sha256(private_bytes(committed)).hexdigest()}


def validate_archived_identity(kind, record):
    if kind == "board_observations":
        for row in record["rows"]:
            if not safe_identity(row["name"], None) or (
                row.get("version") is not None
                and not safe_identity(row["version"], None)
            ):
                raise ValueError("invalid or sensitive daily class snapshot")
        return
    for row in record["members"]:
        market = cash_calendar_market(row["market"])
        if not safe_identity(row["instrument_id"], market):
            raise ValueError("invalid or sensitive daily class gap")
        if not all(
            key not in row or row[key] is None or safe_identity(row[key], market)
            for key in ("market", "instrument_type", "name", "code")
        ):
            raise ValueError("invalid or sensitive daily class candidate")


def valid_member_targets(targets, at):
    last_date = at.date().isoformat()
    return (
        isinstance(targets, dict)
        and bool(targets)
        and all(
            board_text(market)
            and (target is None or (valid_date(target) and target <= last_date))
            for market, target in targets.items()
        )
    )


def pool_stale_class_watermarks(boards, report_day):
    watermarks = {}
    for board in boards:
        observed = instant(board["observed_at"])
        page = instant(board["page_timestamp"])
        for row in board["rows"]:
            market = cash_calendar_market(row.get("market"))
            row_date = valid_date(row.get("row_date"))
            if (market is not None and market not in DAYTIME_CLOSE_MARKETS
                and row_date and board_text(row.get("source"))):
                history = watermarks.setdefault(row["name"], [])
                history.append((observed, page, row_date))
    return watermarks


def pool_board_markets(boards):
    markets = {}
    for board in boards:
        observed = instant(board["observed_at"])
        for row in board["rows"]:
            if "market" in row:
                markets.setdefault(row["name"], []).append((observed, row["market"]))
    return markets


def eligible_observations(
    records, launched, end, cutoff, *,
    member_page=None, stale_watermarks=None, board_markets=None, board_records=(),
):
    eligible = []
    report_day = end.date().isoformat()
    parents_at = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("invalid visual evidence observation")
        at = instant(record.get("observed_at"))
        page = instant(record.get("page_timestamp"))
        if not (
            at is not None and launched <= at < end and page is not None and page <= at
            and type(record.get("complete")) is bool
            and type(record.get("raw_complete", record["complete"])) is bool
        ):
            raise ValueError("invalid visual evidence timestamp or completeness")
        if member_page is not None:
            row_date = valid_date(record.get("row_date"))
            version = record.get("version")
            members = record.get("members")
            if not (
                board_text(record.get("group"))
                and record.get("page") == member_page
                and (
                    member_page != SERIES_COMPONENTS or board_text(record.get("series"))
                )
                and board_text(record.get("source")) and row_date
                and row_date <= at.date().isoformat() and isinstance(members, list)
                and isinstance(version, list) and len(version) == 2 and (
                    version[0] == "class" and board_text(version[1])
                    or version[0] == "page"
                    and (version_page := instant(version[1])) is not None
                    and version_page <= at
                )
            ):
                raise ValueError("invalid visual member scan scope")
            ambiguous = record.get("ambiguous_subpool_names", False)
            if type(record.get("lagging_composite", False)) is not bool or not (
                isinstance(ambiguous, bool)
                or (
                    isinstance(ambiguous, list) and ambiguous
                    and all(map(board_text, ambiguous))
                    and ambiguous == sorted(ambiguous)
                )
            ):
                raise ValueError("invalid visual member scan scope")
            member_targets = record.get("member_targets")
            if "member_targets" in record and not valid_member_targets(
                member_targets, at,
            ):
                raise ValueError("invalid visual member market targets")
            effective_market = record.get("market")
            if "market" not in record and board_markets:
                readings = board_markets.get(record["group"], ())
                effective_market = next(
                    (market for observed, market in reversed(readings)
                     if observed <= at),
                    None,
                )
            if effective_market is not None and not board_text(effective_market):
                raise ValueError("invalid visual member scan scope")
            stale_watermark = record.get("stale_watermark")
            stored = instant(stale_watermark)
            if "stale_watermark" in record and stored is None:
                raise ValueError("invalid visual member scan scope")
            if stale_watermarks and effective_market is not None:
                readings = stale_watermarks.get(record["group"], ())
                latest_board = max(
                    (stamp for observed, stamp, day in readings
                     if observed <= at and day < row_date),
                    default=None,
                )
                if latest_board is not None and (
                    stored is None or stored < latest_board
                ):
                    stale_watermark = latest_board.isoformat()
            scan_scope = (
                record if "market" in record else record | {"market": effective_market}
            )
            if not component_page_version_valid(
                scan_scope, page, at, report_day, stale_watermark,
                group=record["group"],
            ):
                raise ValueError("invalid visual member scan scope")
            if "manifest_page_timestamp" in record:
                parent_page = instant(record["manifest_page_timestamp"])
                parent_at = instant(record.get("manifest_observed_at"))
                if (
                    parent_page is None or parent_page > at
                    or (parent_at is not None and not launched <= parent_at <= at)
                    or ("manifest_observed_at" in record and parent_at is None)
                ):
                    raise ValueError("invalid visual series manifest association")
            if "series_identity" in record:
                series_identity = record["series_identity"]
                if not (
                    member_page == SERIES_COMPONENTS
                    and isinstance(series_identity, list)
                    and len(series_identity) == len(IDENTITY)
                    and all(board_text(part) for part in series_identity)
                ):
                    raise ValueError("invalid visual option series identity")
            subpool_spec = None
            directory = (
                member_page == CLASS_COMPONENTS
                and record.get("subpool_directory") is True
            )
            if member_page != SERIES_COMPONENTS and not valid_subpool_directory_fields(
                record,
            ):
                raise ValueError("invalid visual subpool directory metadata")
            class_direction = None
            if member_page == CLASS_COMPONENTS and not directory and (
                direct_class_needs_direction(record)
            ):
                if at not in parents_at:
                    board, _ = project_visual_board([
                        reading for reading in board_records
                        if instant(reading["observed_at"]) <= at
                    ], report_day)
                    parents_at[at] = {
                        row["name"]: row for row in (board or {}).get("rows", [])
                    }
                parent = parents_at[at].get(record["group"])
                if (
                    parent and parent.get("direction_since")
                    and parent.get("row_date") == row_date
                    and same_class_version(
                        parent["version_key"], parent["row_date"], version, row_date,
                    )
                ):
                    class_direction = verified_parent_direction(parent)
                if class_direction is None and members:
                    # A conflicting parent observation withdraws this scan's scope.
                    continue
            if member_page == SUBPOOL_COMPONENTS:
                subpool_identity = record.get("subpool_identity")
                target_signal, proxy_mode = (
                    record.get("target_signal"), record.get("proxy_mode"),
                )
                if not (
                    board_text(record.get("subpool"))
                    and isinstance(subpool_identity, list)
                    and len(subpool_identity) == len(IDENTITY)
                    and all(board_text(part) for part in subpool_identity)
                    and is_subpool_type(subpool_identity[1])
                    and target_signal in TARGET_SIGNAL.values()
                    and proxy_mode in ("direct", "inverse_long")
                    and "manifest_page_timestamp" in record
                    and "manifest_observed_at" in record
                ):
                    raise ValueError("invalid visual subpool manifest association")
                subpool_spec = {
                    "target_signal": target_signal, "proxy_mode": proxy_mode,
                }
            legacy_series = (
                member_page == SERIES_COMPONENTS
                and (
                    "series_identity" not in record
                    or record.get("expiry_group_schema") != 1
                )
            )
            raw_members, complete = extract_raw_members(
                record, row_date, at.date().isoformat(), page=member_page,
                legacy_series=legacy_series, page_stamp=page,
                directory=directory, subpool_spec=subpool_spec,
                class_direction=class_direction,
                # Old pools used this type for unnamed outright futures.
                legacy_unnamed_futures=(
                    member_page == CLASS_COMPONENTS
                    and "subpool_directory" not in record
                ),
            )
            buckets = project_member_applicability(
                record, raw_members, row_date, page=member_page,
                member_targets=member_targets, page_stamp=page,
                allow_unmapped_parent_match=(
                    record.get("explicit_composite", allows_unmapped_parent_match(
                        scan_scope, row_date, member_targets,
                    )) and not record.get("lagging_composite")
                ),
                calendar_proofs=record.get("target_evidence"), report_day=report_day,
                directory=directory,
            )
            recorded_complete = record.get("raw_complete", record["complete"])
            if legacy_series or (recorded_complete and any(
                fact.get("status") == CONFLICTING_IDENTITY
                for fact in buckets["stale_members"].values()
            )):
                recorded_complete = False
            if (
                sum(map(len, buckets.values())) != len(members)
                or recorded_complete and not complete
                or (
                    member_page == CLASS_COMPONENTS and recorded_complete
                    and not directory
                    and required_option_series_identities(
                        raw_members, class_direction,
                    ) is None
                )
            ):
                raise ValueError("invalid visual member rows or completeness proof")
            if cutoff is not None and at <= cutoff:
                sources = {
                    tuple(row[field] for field in IDENTITY): row["source"]
                    for row in members
                }
                record = record | ({"subpool_directory": True} if directory else {})
                record["complete"] = recorded_complete
                if "raw_complete" in record:
                    record["raw_complete"] = recorded_complete
                    record.update(
                        raw_members=serialize_raw_members(raw_members),
                        complete=consumer_scan_complete(record, buckets, report_day),
                    )
                if class_direction is not None:
                    record["direction"] = class_direction
                for field, rows in buckets.items():
                    record[field] = [
                        dict(
                            zip(IDENTITY, identity),
                            data_date=fact.get("data_date", row_date),
                            source=sources[identity], observed_at=record["observed_at"],
                        ) | fact
                        for identity, fact in rows.items()
                    ]
                    if "raw_complete" in record and not record.get("calendar_verified"):
                        for member in record[field]:
                            member["calendar_verified"] = False
        else:
            rows = record.get("rows")
            roster = board_roster(rows)
            if not (
                visual_scope(record) and isinstance(rows, list)
                and list(roster.values()) == rows
                and all(row.get("temperature") in (None, *TEMPERATURES) for row in rows)
                and all(
                    row.get("signals") is None or parse_row_signals(row)[0]
                    for row in rows
                )
                and (not record["complete"] or full_board_rows(record))
            ):
                raise ValueError("invalid visual board scope, rows or completeness")
            if "member_targets" in record and not valid_member_targets(
                record["member_targets"], at,
            ):
                raise ValueError("invalid visual board market targets")
            if "withdrawn_markets" in record:
                withdrawn = record["withdrawn_markets"]
                targets = record.get("member_targets", {})
                if not (
                    isinstance(withdrawn, list) and withdrawn
                    and all(
                        board_text(market) and market != "BOARD"
                        and market in targets and targets[market] is None
                        for market in withdrawn
                    )
                    and withdrawn == sorted(set(withdrawn))
                ):
                    raise ValueError("invalid visual board calendar withdrawals")
            if "conflicting_calendar_families" in record:
                conflicts = record["conflicting_calendar_families"]
                if not (
                    isinstance(conflicts, list) and conflicts
                    and all(
                        board_text(family) and family != "BOARD"
                        and family == cash_calendar_market(family)
                        for family in conflicts
                    )
                    and conflicts == sorted(set(conflicts))
                ):
                    raise ValueError("invalid visual board calendar conflicts")
            observed_date = at.date().isoformat()
            if any(
                row_date is not None
                and (valid_date(row_date) is None or row_date > observed_date)
                for row_date in (row.get("row_date") for row in rows)
            ):
                raise ValueError("invalid visual board row date")
        if cutoff is not None and at <= cutoff:
            eligible.append(record)
    return sorted(eligible, key=lambda record: instant(record["observed_at"]))


def same_board_temperature(row, old):
    return (
        ("temperature" in row) == ("temperature" in old)
        and row.get("temperature") == old.get("temperature")
    )


def same_board_signals(row, old):
    valid, signals = parse_row_signals(row)
    old_valid, old_signals = parse_row_signals(old)
    return valid and old_valid and signals == old_signals


def same_page_board_subset(record, baseline):
    if record.get("header_count") not in (None, baseline.get("header_count")):
        return False
    removed = record.get("removed_count")
    if removed is not None and removed != (baseline.get("removed_count") or 0):
        return False
    prior = {row["name"]: row for row in baseline["rows"]}
    page = baseline["page_timestamp"]
    for row in record["rows"]:
        old = prior.get(row["name"])
        if (
            old is None or class_version_key(row, page) != class_version_key(old, page)
            or row.get("row_date") not in (None, old.get("row_date"))
            or (board_text(row.get("market")) and row["market"] != old.get("market"))
            or ("indicator" in row and row["indicator"] != old.get("indicator"))
            or not same_board_temperature(row, old)
            or not same_board_signals(row, old)
        ):
            return False
        strength = strength_value(row.get("strength"))
        previous = strength_value(old.get("strength"))
        if strength is not None and (
            previous is None or Decimal(strength) != Decimal(previous)
        ):
            return False
    return True


def daily_partial_row_verified(row):
    return (
        board_text(row.get("source")) and valid_date(row.get("row_date"))
        and strength_score(row.get("strength")) is not None
        and board_temperature(row.get("temperature")) is not None
    )


def project_visual_board(boards, report_day, *, daily_delivery=False):
    if not boards:
        return None, None

    def page_order(record):
        return instant(record["page_timestamp"]), instant(record["observed_at"])

    observed_boards = sorted(
        boards, key=lambda record: (
            instant(record["observed_at"]), instant(record["page_timestamp"]),
        ),
    )
    first_pages, first_rows, direction_history = {}, {}, {}
    seen, withdrawn_classes = {}, {}
    for record in observed_boards:
        page, at = record["page_timestamp"], record["observed_at"]
        first_pages.setdefault(page, at)
        if record["complete"] and record.get("page_indicator") in (None, "green"):
            visible = {row["name"] for row in record["rows"]}
            for name in seen.keys() - visible:
                if name in record.get("carried_classes", ()):
                    continue
                if name not in withdrawn_classes:
                    direction_history.setdefault(name, []).append(
                        board_withdrawal_epoch(at, page),
                    )
                    withdrawn_classes[name] = (seen[name], record)
            for name in visible:
                withdrawn_classes.pop(name, None)
        for row in record["rows"]:
            name, row_date = row["name"], row.get("row_date")
            row_key = tuple(class_version_key(row, page))
            row_scope = version_scope(row_key, row_date)
            first_rows.setdefault((name, row_scope, row_date), at)
            seen[name] = row | {"version_key": list(row_key), "page_timestamp": page}
            if (
                board_text(row.get("source"))
                and settled_indicator(row)
                and row_date is not None
                and (not daily_delivery or record["complete"]
                     or daily_partial_row_verified(row))
                and (
                    strength_value(row.get("strength")) is not None
                    or row_disqualified_without_strength(row)
                )
            ):
                direction_history.setdefault(name, []).append((
                    at, page, record["complete"], verified_parent_direction(row),
                    row_key, row_date,
                ))

    ordered = sorted(boards, key=page_order)
    baseline = next((board for board in reversed(ordered) if board["complete"]), None)
    latest, rows = baseline or ordered[0], {}
    settled, carried = {}, {}
    for record in ordered:
        if record["complete"]:
            carried = {name: settled[name] for name in record.get("carried_classes", ())
                       if name in settled}
        for row in record["rows"]:
            if (
                settled_indicator(row) and board_text(row.get("source"))
                and row.get("row_date") is not None
                and strength_value(row.get("strength")) is not None
                and (record["complete"] or daily_partial_row_verified(row))
            ):
                key = class_version_key(row, record["page_timestamp"])
                settled[row["name"]] = row | {
                    "version_key": key, "page_timestamp": record["page_timestamp"],
                    "observed_at": record["observed_at"],
                    "first_observed_at": first_rows[
                        row["name"], version_scope(key, row["row_date"]), row["row_date"]
                    ],
                }
        if (
            baseline and record is not baseline
            and page_order(record) <= page_order(baseline)
        ):
            continue
        same_visible_rows = (
            baseline and latest is baseline and not record["complete"]
            and instant(record["page_timestamp"]) == instant(baseline["page_timestamp"])
            and same_page_board_subset(record, baseline)
        )
        if not same_visible_rows:
            latest = record
            page, at = record["page_timestamp"], record["observed_at"]
            for row in record["rows"]:
                name, row_date = row["name"], row.get("row_date")
                kept = carried.get(name)
                if (record["complete"]
                        and row.get("indicator") == "flashing_yellow" and kept
                        and kept["row_date"] == row_date):
                    rows[name] = kept
                    continue
                if (daily_delivery and not record["complete"]
                        and not daily_partial_row_verified(row)):
                    continue
                version = class_version_key(row, page)
                existing = rows.get(name)
                usable = (
                    row_date is not None
                    and (
                        strength_value(row.get("strength")) is not None
                        or (
                            board_text(row.get("source"))
                            and settled_indicator(row)
                            and row_disqualified_without_strength(row)
                        )
                    )
                )
                changed = existing is not None and (
                    not same_class_version(
                        version, row_date,
                        existing["version_key"], existing.get("row_date"),
                    )
                    or (row_date is not None and row_date != existing.get("row_date"))
                )
                returned = (
                    existing is None and row_date is not None
                    and board_text(row.get("source"))
                )
                if record is baseline or usable or changed or returned:
                    first = first_rows[name, version_scope(version, row_date), row_date]
                    if (
                        daily_delivery and existing and not record["complete"]
                        and version[0] == "page"
                    ):
                        version = existing["version_key"]
                    rows[name] = row | {
                        "version_key": version, "page_timestamp": page,
                        "observed_at": at, "first_observed_at": first,
                    }
    for name, row in carried.items():
        rows.setdefault(name, row)
    for name, row in rows.items():
        _, (direction, version, row_date), since = direction_epoch_state(
            direction_history.get(name, ()),
        )
        if (
            since is not None and direction == verified_parent_direction(row)
            and row_date == row.get("row_date")
            and same_class_version(
                version, row_date, tuple(row["version_key"]), row.get("row_date"),
            )
        ):
            row["direction_since"] = since
    # Calendar proof follows observation order independently of the visual roster.
    calendar_boards = [
        record for record in observed_boards if "member_targets" in record
    ]
    calendar_context = {}
    if calendar_boards:
        latest_targets = calendar_boards[-1]["member_targets"]
        for row in rows.values():
            if is_explicit_composite(row):
                row["member_targets"] = latest_targets
        proofs, proof_times, targets, withdrawn_families = {}, {}, {}, set()
        conflicting_families = set()
        for record in calendar_boards:
            readings = record.get("target_evidence", {})
            observed_at = record["observed_at"]
            updates = {
                market: proof for market, proof in readings.items()
                if valid_market_calendar(
                    market, record["member_targets"].get(market), proof,
                    report_day, instant(observed_at),
                )
            }
            withdrawn = set(
                map(cash_calendar_market, record.get("withdrawn_markets", ()))
            )
            conflicting = set(record.get("conflicting_calendar_families", ()))
            revoked = withdrawn | conflicting
            updated_families = set(map(cash_calendar_market, updates))
            withdrawn_families.difference_update(updated_families | revoked)
            conflicting_families.difference_update(updated_families | revoked)
            proofs = merge_calendar_families(proofs, updates, revoked)
            proof_times = merge_calendar_families(
                proof_times, dict.fromkeys(updates, observed_at), revoked,
            )
            new_targets = {
                market: record["member_targets"][market] for market in updates
            }
            targets = merge_calendar_families(targets, new_targets, revoked)
            withdrawn_families.update(withdrawn)
            conflicting_families.update(conflicting - withdrawn)
        if proofs:
            calendar_context = {
                "calendar_proofs": proofs, "calendar_observed_by_market": proof_times,
                "calendar_targets": targets,
            }
        if withdrawn_families:
            calendar_context["withdrawn_calendar_families"] = sorted(withdrawn_families)
        if conflicting_families:
            calendar_context["conflicting_calendar_families"] = sorted(
                conflicting_families
            )
    complete = latest is baseline
    return select_fields(latest, (
        "app", "page", "group", "header_count", "source", "head_evidence",
        "page_evidence", "page_timestamp",
    )) | {
        "complete": complete, "status": "complete" if complete else "partial",
        "rows": list(rows.values()),
        "first_observed_at": first_pages[latest["page_timestamp"]],
        "observed_at": max(
            (latest["observed_at"], *(row["observed_at"] for row in rows.values())),
            key=instant,
        ),
    } | calendar_context | (
        {"withdrawn_class_observations": withdrawn_classes} if daily_delivery else {}
    ), baseline


def scan_meets_close_floor(scan, market, report_day, proofs, proof_times):
    if scan.get("subpool_directory") or scan["page"] == SUBPOOL_COMPONENTS or (
        scan["page"] == CLASS_COMPONENTS and direct_class_needs_direction(scan)
    ):
        pairs = subpool_close_pairs(scan | {"market": market}, {
            tuple(row[field] for field in IDENTITY): row for row in scan["members"]
        })
    else:
        pairs = (
            [(market, scan["row_date"])] if market is not None
            else [(row["market"], row["data_date"]) for row in scan["members"]]
        )
    floor = latest_close_floor(
        pairs, scan["group"], report_day, instant(scan["observed_at"]),
        proofs, prior_proofs=scan.get("target_evidence"), proof_times=proof_times,
    )
    return floor is None or instant(scan["page_timestamp"]) >= floor


def named_market_target_matches(market, row_date, days_by_family, withdrawn):
    if market is None:
        return True
    family = cash_calendar_market(market)
    days = days_by_family.get(family)
    return family not in withdrawn and (days is None or days == {row_date})


def subpool_scan_specs(scan, parent):
    direction = scan.get("direction")
    if direction not in ("long", "short"):
        strength = strength_value((parent or {}).get("strength"))
        if strength is None:
            return {}
        direction = strength_direction(strength)
    return required_subpool_specs({
        tuple(row[field] for field in IDENTITY): row
        for row in scan.get("raw_members", scan["members"])
    }, direction)


def subpool_manifest_binding(
    scan, candidates, parent, specs, floor_valid, *, min_observed_at,
):
    directory_scope = subpool_directory_scope(scan)
    manifest_at = scan["observed_at"]
    manifest_page = scan["page_timestamp"]
    anchor_at = scan.get("manifest_observed_at", manifest_at)
    anchor_page = scan.get("manifest_page_timestamp", manifest_page)
    if min_observed_at is None or instant(anchor_at) < min_observed_at:
        return None
    if anchor_at == manifest_at and anchor_page != manifest_page:
        return None
    if anchor_at != manifest_at and not any(
        raw_scan_complete(entry) and same_subpool_directory(entry, directory_scope)
        and entry["observed_at"] == anchor_at
        and entry["page_timestamp"] == anchor_page
        and instant(anchor_at) < instant(manifest_at)
        and subpool_scan_specs(entry, parent) == specs and floor_valid(entry)
        for entry in candidates
    ):
        return None
    conflicting = any(
        instant(anchor_at) <= instant(entry["observed_at"]) <= instant(manifest_at)
        and (
            not same_subpool_directory(entry, directory_scope)
            or (raw_scan_complete(entry) and subpool_scan_specs(entry, parent) != specs)
        )
        for entry in candidates
    )
    return None if conflicting else (anchor_at, anchor_page)


def candidate_member_identity(row):
    market = BRIDGE_MARKETS.get(row["market"], row["market"])
    product = observation_product(row["instrument_type"], market)
    owner = evidence_identity(row["instrument_id"])
    if product is None or owner is None:
        return tuple(row[field] for field in IDENTITY)
    return market, product, owner


def observations_after(scan, records):
    records = list(records)
    observed = instant(scan["observed_at"])
    index = next(i for i, record in enumerate(records) if record is scan)
    return (
        record for i, record in enumerate(records)
        if hourly_scan_is_later(instant(record["observed_at"]), i, observed, index)
    )


def member_supersedes_candidate(row, member):
    return (
        row.get("removed") is True or row.get("withdrawn") is True
        or strength_score(row.get("strength")) != strength_score(member.get("strength"))
        or any(
            (type(row.get(field)), row.get(field))
            != (type(member.get(field)), member.get(field))
            for field in (
                *MEMBER_RISK_FLAGS, "signals", "data_date", "code",
                "requires_series_drilldown", *MEMBER_CHANNEL_FIELDS,
            )
        )
    )


def unsuperseded_candidate_members(scan, records, *, members=None):
    current, seen = {}, set()
    for row in scan["members"] if members is None else members:
        key = candidate_member_identity(row)
        if key in seen:
            current.pop(key, None)
        else:
            seen.add(key)
            current[key] = row
    for later in observations_after(scan, records):
        for field in ("stale_members", "missing_date_proof_members"):
            for row in later.get(field, ()):
                current.pop(candidate_member_identity(row), None)
        for row in later["members"]:
            key = candidate_member_identity(row)
            member = current.get(key)
            if member is not None and member_supersedes_candidate(row, member):
                del current[key]
    return list(current.values())


def manifest_member_withdrawn(
    member, readings, *, parent_direction=None, expected_spec=None, expected_date=None,
):
    key = candidate_member_identity(member)
    for record in readings:
        if "raw_members" not in record and any(
            candidate_member_identity(row) == key
            for field in ("stale_members", "missing_date_proof_members")
            for row in record.get(field, ())
        ):
            return True
        for row in record.get("raw_members", record["members"]):
            if candidate_member_identity(row) != key:
                continue
            observed_date = row.get("data_date")
            original_date = member.get("data_date")
            if expected_spec is not None and expected_date is not None:
                observed_date = observed_date or expected_date
                original_date = original_date or expected_date
            if (
                row.get("removed") is True or row.get("withdrawn") is True
                or row.get("status") == CONFLICTING_IDENTITY
                or observed_date != original_date
            ):
                return True
            if expected_spec is None:
                if not (
                    row.get("instrument_type") == "option_series"
                    or row.get("requires_series_drilldown") is True
                ) or not option_series_opening_eligible(row, parent_direction):
                    return True
            elif subpool_spec_changed(
                member["name"], expected_spec, tuple(row[field] for field in IDENTITY),
                row, parent_direction,
            ):
                return True
    return False


def subpool_strength_reading_pending(leaf, readings, spec):
    active_hits = {
        candidate_member_identity(row): row
        for row in leaf["members"] if row.get("hit") is True
    }
    for later in observations_after(leaf, readings):
        if raw_scan_complete(later):
            continue
        for field in ("stale_members", "missing_date_proof_members"):
            for row in later.get(field, ()):
                if row.get("status") == CONFLICTING_IDENTITY:
                    return True
                active_hits.pop(candidate_member_identity(row), None)
        for row in later["members"]:
            key = candidate_member_identity(row)
            if row.get("removed") is True or row.get("withdrawn") is True:
                active_hits.pop(key, None)
                continue
            score = strength_score(row.get("strength"))
            if score is None or row.get("status") == CONFLICTING_IDENTITY:
                return True
            if not subpool_opening_member(row, spec):
                active_hits.pop(key, None)
            elif key not in active_hits or member_supersedes_candidate(
                row, active_hits[key],
            ):
                return True
    return False


def daily_gap_scope(path, member):
    market, identity = member["market"], member["instrument_id"]
    if not safe_identity(identity, BRIDGE_MARKETS.get(market, market)):
        raise ValueError("invalid or sensitive daily class gap")
    return "/".join([*path, identity])


def daily_member_gaps(readings, direction, path, selected=()):
    complete = max(
        (i for i, reading in enumerate(readings) if raw_scan_complete(reading)),
        default=0,
    )
    readings = readings[complete:]
    opening = TARGET_SIGNAL.get(direction)
    hits = set(selected)
    if readings and raw_scan_complete(readings[0]):
        hits.update(
            candidate_member_identity(row) for row in readings[0]["members"]
            if row.get("removed") is False and row.get("withdrawn") is not True
            and (row.get("hit") is True or (
                opening in row.get("signals", ())
                and strength_meets_direction(row.get("strength"), direction)
            ))
        )
    latest = {}
    for reading in readings:
        for bucket in MEMBER_BUCKETS:
            for member in reading.get(bucket, ()):
                latest[candidate_member_identity(member)] = bucket, member
    gaps = []
    for key, (bucket, member) in latest.items():
        reason = None
        if member.get("status") == CONFLICTING_IDENTITY:
            reason = "conflicting_identity"
        elif key in hits and any(member.get(flag) is True for flag in (
            "withdrawn", "removed",
        )):
            reason = "member_withdrawn"
        elif (
            bucket in {"stale_members", "missing_date_proof_members"}
            and member.get("calendar_invalidation_reason") not in {
                "calendar_missing", "close_floor_not_met",
            }
            and direction in TARGET_SIGNAL
            and TARGET_SIGNAL[direction] in member.get("signals", ())
            and member.get("removed") is False
            and member.get("withdrawn") is not True
            and (strength_score(member.get("strength")) is None
                 or strength_meets_direction(member["strength"], direction))
        ):
            reason = "missing_date_proof_on_signal"
        if reason:
            gaps.append({
                "scope": daily_gap_scope(path, member),
                "reason": reason, "detected_at": member["observed_at"],
            })
    return gaps


def project_subpool_coverage(
    scan, candidates, parent, subpool_scans, *,
    manifest_current, floor_valid, min_observed_at, active_readings,
    daily_delivery=False, publication=False,
):
    specs = subpool_scan_specs(scan, parent) if raw_scan_complete(scan) else {}
    scan_direction = scan.get("direction") or verified_parent_direction(parent or {})
    directory_members = {
        tuple(row[field] for field in IDENTITY): row
        for row in scan.get("raw_members", scan["members"])
    }
    active_specs = dict(specs)
    roster_expanded = False
    for later in observations_after(scan, active_readings):
        if later.get("ambiguous_subpool_names") is True:
            roster_expanded = True
            active_specs = {}
            continue
        later_members = {
            tuple(row[field] for field in IDENTITY): row
            for row in later.get("raw_members", later["members"])
        }
        ambiguous = directory_ambiguous_names(later)
        if ambiguous or (
            scan_direction in TARGET_SIGNAL
            and subpool_roster_expanded(active_specs, later_members, scan_direction)
        ):
            roster_expanded = True
        active_specs = {
            name: spec for name, spec in active_specs.items()
            if name not in ambiguous and not manifest_member_withdrawn(
                directory_members[tuple(spec["identity"])], (later,),
                parent_direction=scan_direction, expected_spec=spec,
                expected_date=scan["row_date"],
            )
        }
    directory_scope = subpool_directory_scope(scan)
    matched, pending_readings = {}, {}
    binding = subpool_manifest_binding(
        scan, candidates, parent, specs, floor_valid, min_observed_at=min_observed_at,
    )
    if manifest_current and binding is not None:
        manifest_at, manifest_page = binding
        for record in subpool_scans:
            spec = active_specs.get(record["subpool"])
            if (
                spec is not None and record["subpool_identity"] == spec["identity"]
                and record["target_signal"] == spec["target_signal"]
                and record["proxy_mode"] == spec["proxy_mode"]
                and subpool_directory_scope(record) == directory_scope
                and (
                    "raw_members" in record
                    or record.get("member_targets") == scan.get("member_targets")
                )
                and same_scan_version(record, scan)
                and all(record[field] == scan[field] for field in ("group", "row_date"))
                and record["manifest_page_timestamp"] == manifest_page
                and record["manifest_observed_at"] == manifest_at
                and floor_valid(record)
            ):
                if raw_scan_complete(record):
                    matched[record["subpool"]] = record
                elif daily_delivery:
                    pending_readings.setdefault(record["subpool"], []).append(record)
    completed = []
    direct_hits, inverse_hits, classified = [], [], []
    completion_times = [scan["observed_at"]]
    daily_readings = []
    daily_gaps = daily_member_gaps(
        active_readings, scan_direction, daily_class_path(scan["group"], scan),
        selected=[
            candidate_member_identity(directory_members[tuple(spec["identity"])])
            for spec in specs.values()
        ],
    ) if daily_delivery else []
    for name, spec in active_specs.items():
        mode = spec["proxy_mode"]
        direction = (
            "long" if spec["target_signal"] == TARGET_SIGNAL["long"] else "short"
        )
        if name not in matched:
            if daily_delivery:
                readings = pending_readings.get(name, ())
                daily_readings.extend(readings)
                daily_gaps.extend(daily_member_gaps(
                    readings, direction, daily_class_path(scan["group"], scan) + [name],
                ))
            continue
        leaf = matched[name]
        readings = [
            record for record in subpool_scans
            if same_scan_version(record, leaf)
            and all(record.get(field) == leaf.get(field) for field in (
                "group", "subpool", "row_date", "subpool_identity",
                "manifest_observed_at", "manifest_page_timestamp", "member_targets",
            )) and subpool_directory_scope(record) == subpool_directory_scope(leaf)
        ]
        if not subpool_strength_reading_pending(leaf, readings, spec):
            completed.append(name)
            completion_times.append(leaf["observed_at"])
        if daily_delivery:
            daily_readings.extend(readings)
            daily_gaps.extend(daily_member_gaps(
                readings, direction, daily_class_path(scan["group"], scan) + [name],
            ))
        current = unsuperseded_candidate_members(leaf, readings)
        hits = [
            row for row in current
            if row.get("hit") is True and subpool_opening_member(row, spec)
        ]
        (direct_hits if mode == "direct" else inverse_hits).extend(hits)
        if not settled_indicator(parent):
            continue
        classified.extend(drilldown_candidates(
            hits, scan["group"], direction,
            subpool=name, subpool_identity=spec["identity"], proxy_mode=mode,
            delivery_path=daily_class_path(scan["group"], scan) + [name]
            if daily_delivery else None,
            publication_path=daily_class_path(scan["group"], scan) + [name]
            if publication else None,
        ))
    pending = [name for name in active_specs if name not in completed]
    raw_coverage_complete = (
        manifest_current and raw_scan_complete(scan) and binding is not None
        and not pending and not roster_expanded
    )
    complete = raw_coverage_complete and not scan.get("missing_date_proof_members")
    zero_hits = complete and not (direct_hits or inverse_hits) and not any(
        leaf["missing_date_proof_members"] for leaf in matched.values()
    )
    return {
        "complete": complete,
        "raw_coverage_complete": raw_coverage_complete,
        "calendar_revalidation_pending": any(
            leaf.get("calendar_revalidation_pending") for leaf in matched.values()
        ),
        "pending_subpools": pending,
        "drilldown_candidates": classified,
        "subpool_coverage": {
            "required_subpools": list(active_specs), "completed_subpools": completed,
            "pending_subpools": pending, "direct_hits": direct_hits,
            "inverse_proxy_hits": inverse_hits,
            "zero_hit_complete": zero_hits,
        } | directory_scope,
    } | ({
        "completed_at": max(completion_times, key=instant), "daily_gaps": daily_gaps,
        "daily_readings": [*active_readings, *daily_readings],
    } if daily_delivery else {}) | ({
        "component_leaves": [
            [name, matched[name]["observed_at"]] for name in completed
        ],
    } if publication else {})


def class_member_page_identity(record):
    if record.get("subpool_directory"):
        return "subpool", tuple(subpool_directory_scope(record).items())
    return "direct", ()


def active_class_page_readings(readings):
    by_time = {}
    for entry in readings:
        by_time.setdefault(instant(entry["observed_at"]), []).append(entry)
    ordered_times = sorted(by_time)
    latest = ordered_times[-1]
    identities = {class_member_page_identity(entry) for entry in by_time[latest]}
    if len(identities) > 1:
        return by_time[latest], True
    start = latest
    for at in reversed(ordered_times[:-1]):
        if {class_member_page_identity(entry) for entry in by_time[at]} != identities:
            break
        start = at
    active = [entry for at in ordered_times if at >= start for entry in by_time[at]]
    return active, False


def reproject_member_calendar(
    scan, targets, proofs, invalidated, day, as_of, parent, *, publication=False,
):
    if "raw_members" not in scan:
        return scan
    member_targets = merge_calendar_families(
        scan.get("member_targets", {}), targets, invalidated,
    ) | dict.fromkeys(invalidated)
    calendar_proofs = merge_calendar_families(
        scan.get("target_evidence", {}), proofs or {}, invalidated,
    )
    page, row_date = scan["page"], scan["row_date"]
    market = scan.get("market")
    parent_markets = (
        [label for label, target in member_targets.items() if target == row_date]
        if scan.get("explicit_composite") is True
        else [market] if market is not None else []
    )
    same_market = parent is None or (
        "market" in parent
        and is_explicit_composite(parent) == (scan.get("explicit_composite") is True)
        and cash_calendar_market(parent["market"]) == cash_calendar_market(market)
    )
    verified = same_market and any(
        valid_market_calendar(label, row_date, proof, day, instant(as_of))
        for market in parent_markets
        for label, proof in close_market_proofs(calendar_proofs, market).items()
    )
    if (member_targets == scan.get("member_targets", {})
            and calendar_proofs == scan.get("target_evidence", {})
            and bool(scan.get("calendar_verified")) == verified):
        return scan
    raw = {tuple(row[field] for field in IDENTITY): {
        key: value for key, value in row.items() if key not in IDENTITY
    } for row in scan["raw_members"]}
    buckets = project_member_applicability(
        scan | {"observed_at": as_of}, raw, row_date, page=page,
        member_targets=member_targets, page_stamp=instant(scan["page_timestamp"]),
        allow_unmapped_parent_match=(
            not scan.get("lagging_composite")
            and (scan.get("explicit_composite") or (
                scan.get("market") is not None and not scan.get("member_targets")
            ))
        ),
        calendar_proofs=calendar_proofs, report_day=day,
        directory=scan.get("subpool_directory") is True,
    )
    projected = serialize_member_buckets(buckets)
    for rows in projected.values():
        for row in rows:
            row["observed_at"] = scan["observed_at"]
            if not verified:
                row["calendar_verified"] = False
    current_ids = {
        tuple(row[field] for field in IDENTITY) for row in projected["members"]
        if row["calendar_verified"]
    }
    invalidated_proof = any(
        row.get("calendar_verified") is True
        and tuple(row[field] for field in IDENTITY) not in current_ids
        for row in scan["members"]
    )
    return scan | projected | {
        "calendar_verified": verified,
        "complete": consumer_scan_complete(
            scan | {"calendar_verified": verified, "target_evidence": calendar_proofs,
                    "observed_at": as_of},
            projected, day,
        ),
        "calendar_revalidation_pending": invalidated_proof,
    } | ({"target_evidence": calendar_proofs} if publication else {})


def reproject_member_readings(readings, board, report_day, *, publication=False):
    if not board:
        return readings
    targets = board.get("calendar_targets", {})
    proofs = board.get("calendar_proofs", {})
    invalidated = invalidated_calendar_families(board)
    proof_times = board.get("calendar_observed_by_market", {})
    as_of = max((board["observed_at"], *proof_times.values()), key=instant)
    parents = {row["name"]: row for row in board["rows"]}
    if publication:
        latest = max((date for market, date in targets.items() if market != "BOARD"),
                     default=None)
        if latest:
            readings = [
                scan | {"lagging_composite": scan["row_date"] < latest}
                if scan.get("explicit_composite") is True else scan
                for scan in readings
            ]
    return [
        reproject_member_calendar(
            scan, targets, proofs, invalidated, report_day,
            max(as_of, scan["observed_at"], key=instant),
            parents.get(scan["group"]), publication=publication,
        )
        for scan in readings
    ]


def project_visual_classes(
    scans, board, series_scans, *, subpool_scans=(), report_day=None,
    daily_delivery=False, publication=False,
):
    context = board or {}
    effective_proofs = context.get("calendar_proofs")
    proof_times = context.get("calendar_observed_by_market")
    effective_withdrawn = invalidated_calendar_families(board)
    days_by_family = calendar_days_by_family(context.get("calendar_targets", {}))
    parents = {row["name"]: row for row in board["rows"]} if board else {}
    by_class = {}
    for scan in scans:
        by_class.setdefault(scan["group"], []).append(scan)
    classes, historical = {}, {}
    for name, readings in by_class.items():
        parent = parents.get(name)
        parent_ready = (
            parent is not None and settled_indicator(parent)
        )
        parent_direction = verified_parent_direction(parent) if parent else None
        direction_since = instant(parent.get("direction_since")) if parent else None
        bound = [
            scan for scan in readings
            if parent and same_class_version(
                scan["version"], scan["row_date"],
                parent["version_key"], parent.get("row_date"),
            )
            and scan["row_date"] == parent.get("row_date")
            and (
                "raw_complete" in scan or "member_targets" not in parent
                or scan.get("member_targets") == parent["member_targets"]
            )
        ]
        latest = readings[-1]
        scope_readings = bound or [
            scan for scan in readings if same_scan_version(scan, latest)
            and scan["row_date"] == latest["row_date"]
        ]
        latest_targets = scope_readings[-1].get("member_targets")
        active_readings, ambiguous_completion = active_class_page_readings([
            entry for entry in scope_readings
            if "raw_complete" in entry or entry.get("member_targets") == latest_targets
        ])
        matching = [
            scan for scan in active_readings
            if (
                not daily_delivery and "temperature" not in parent
                and not scan.get("subpool_directory")
                and not direct_class_needs_direction(scan)
                or (
                    parent_direction is not None
                    and direction_since is not None
                    and scan.get("direction", parent_direction) == parent_direction
                    and instant(scan["observed_at"]) >= direction_since
                )
            ) and (
                "raw_complete" in scan or (
                    named_market_target_matches(
                        scan.get("market", parent.get("market")), scan["row_date"],
                        days_by_family, effective_withdrawn,
                    ) and scan_meets_close_floor(
                        scan, scan.get("market", parent.get("market")), report_day,
                        effective_proofs, proof_times,
                    )
                )
            )
        ] if bound and not ambiguous_completion else []
        candidates = matching or active_readings
        scan = candidates[-1]
        if not ambiguous_completion:
            scan = next(
                (entry for entry in reversed(candidates) if raw_scan_complete(entry)),
                scan,
            )
        result = select_fields(scan, (
            "version", "row_date", "page_timestamp", "observed_at",
            "source", *MEMBER_BUCKETS, "lagging_composite", "raw_members",
            "raw_complete",
            "calendar_verified",
        )) | {"first_observed_at": candidates[0]["observed_at"],
              "complete": raw_scan_complete(scan)}
        result["drilldown_candidates"] = []
        if daily_delivery:
            result["path"] = daily_class_path(name, scan)
            result["daily_readings"] = list(active_readings)
            result["daily_gaps"] = daily_member_gaps(
                active_readings, parent_direction, result["path"],
            )
        matched_series_scans = {}
        if scan.get("subpool_directory"):
            def floor_valid(record):
                return "raw_members" in record or scan_meets_close_floor(
                    record, record.get("market", (parent or {}).get("market")),
                    report_day, effective_proofs, proof_times,
                )

            result.update(project_subpool_coverage(
                scan, candidates, parent, subpool_scans,
                manifest_current=scan in matching, floor_valid=floor_valid,
                min_observed_at=direction_since, active_readings=active_readings,
                daily_delivery=daily_delivery, publication=publication,
            ))
        elif ambiguous_completion:
            result["complete"] = False
        elif raw_scan_complete(scan):
            series = scan_option_series_identities(scan, parent_direction)
            manifest_members = {
                tuple(row[field] for field in IDENTITY): row
                for row in scan.get("raw_members", scan["members"])
            }
            active_series = dict(series)
            roster_expanded = False
            for later in observations_after(scan, active_readings):
                if manifest_roster_expanded(
                    active_series,
                    scan_option_series_identities(later, parent_direction),
                ):
                    roster_expanded = True
                active_series = {
                    child: identity for child, identity in active_series.items()
                    if not manifest_member_withdrawn(
                        manifest_members[tuple(identity)], (later,),
                        parent_direction=parent_direction,
                    )
                }
            manifest_at, manifest_page = scan["observed_at"], scan["page_timestamp"]
            if "manifest_observed_at" in scan and any(
                raw_scan_complete(earlier)
                and earlier["observed_at"] == scan["manifest_observed_at"]
                and earlier["page_timestamp"] == scan["manifest_page_timestamp"]
                and scan_option_series_identities(earlier, parent_direction) == series
                for earlier in candidates
                if instant(earlier["observed_at"]) < instant(scan["observed_at"])
            ) and not conflicting_series_manifest(
                candidates, scan["manifest_observed_at"], series, parent_direction,
            ):
                manifest_at = scan["manifest_observed_at"]
                manifest_page = scan["manifest_page_timestamp"]
            conflict = conflicting_series_manifest(
                candidates, scan["observed_at"], series, parent_direction,
            )
            matched_series_scans = {
                record["series"]: record for record in series_scans
                if raw_scan_complete(record) and record["series"] in active_series
                and record.get("series_identity") == active_series[record["series"]]
                and (
                    "raw_members" in record
                    or record.get("member_targets") == scan.get("member_targets")
                )
                and all(
                    record[field] == scan[field]
                    for field in ("group", "row_date")
                )
                and same_scan_version(record, scan)
                and record.get("manifest_page_timestamp", record["page_timestamp"])
                == manifest_page
                and record.get("manifest_observed_at", manifest_at) == manifest_at
                and instant(record["observed_at"]) >= instant(manifest_at)
                and (
                    "raw_members" in record or scan_meets_close_floor(
                        record,
                        record.get("market", parent.get("market") if parent else None),
                        report_day, effective_proofs, proof_times,
                    )
                )
            } if active_series and not conflict else {}
            pending = [
                child for child in active_series if child not in matched_series_scans
            ]
            if pending or conflict or roster_expanded:
                result.update(complete=False, pending_series=pending)
        else:
            merged = {}
            for entry in candidates:
                for field in MEMBER_BUCKETS:
                    for row in entry.get(field, ()):
                        merged[candidate_member_identity(row)] = field, row
            for field in MEMBER_BUCKETS:
                result[field] = [
                    row for bucket, row in merged.values() if bucket == field
                ]
        if matching and parent_ready and not scan.get("subpool_directory"):
            too_early = [
                row for row in result["missing_date_proof_members"]
                if row.get("calendar_invalidation_reason") == "close_floor_not_met"
            ]
            members = unsuperseded_candidate_members(
                scan, active_readings, members=result["members"] + too_early,
            )
            if scan.get("calendar_verified") is False and not members:
                missing_detail = {
                    candidate_member_identity(row)
                    for row in scan["missing_date_proof_members"]
                    if row.get("calendar_invalidation_reason") == "missing_hit_detail"
                }
                rows = [
                    row | {"calendar_verified": False}
                    for row in scan.get("raw_members", ())
                    if candidate_member_identity(row) not in missing_detail
                ]
                members = unsuperseded_candidate_members(
                    scan, active_readings, members=rows,
                )
            result["drilldown_candidates"] = drilldown_candidates(
                members, name, parent_direction,
                delivery_path=result.get("path"),
                publication_path=daily_class_path(name, scan) if publication else None,
            )
            for series_name, leaf in matched_series_scans.items():
                series_readings = [
                    record for record in series_scans
                    if same_scan_version(record, leaf)
                    and all(record.get(field) == leaf.get(field) for field in (
                        "group", "series", "row_date",
                        "series_identity", "member_targets",
                    ))
                    and record.get(
                        "manifest_page_timestamp", record["page_timestamp"],
                    ) == manifest_page
                    and record.get("manifest_observed_at", manifest_at) == manifest_at
                ]
                current = unsuperseded_candidate_members(leaf, series_readings)
                if daily_delivery:
                    result["daily_readings"].extend(series_readings)
                    result["daily_gaps"].extend(daily_member_gaps(
                        series_readings, parent_direction,
                        result["path"] + [series_name],
                    ))
                result["drilldown_candidates"].extend(drilldown_candidates(
                    current, name, parent_direction,
                    delivery_path=result["path"] + [series_name]
                    if daily_delivery else None,
                    publication_path=daily_class_path(name, scan) + [series_name]
                    if publication else None,
                ))
            if daily_delivery and matched_series_scans:
                result["completed_at"] = max(
                    (scan["observed_at"], *(
                        leaf["observed_at"] for leaf in matched_series_scans.values()
                    )), key=instant,
                )
        if (
            publication and bound and not ambiguous_completion
            and parent.get("indicator") == "flashing_yellow"
            and not scan.get("subpool_directory") and scan.get("direction") in ("long", "short")
        ):
            # Show already verified hits for the same class edition as observations.
            direction = scan["direction"]
            result["drilldown_candidates"] = [
                candidate | {
                    "channel": "read_only", "execution_mode": "read_only",
                    "action": f"observe_{direction}", "reason": "parent_updating",
                }
                for candidate in drilldown_candidates(
                    unsuperseded_candidate_members(scan, active_readings),
                    name, direction, publication_path=daily_class_path(name, scan),
                )
            ]
        calendar_pending = result.pop("calendar_revalidation_pending", False)
        result["raw_coverage_complete"] = bool(matching) and result.get(
            "raw_coverage_complete", result["complete"],
        )
        if parent is None:
            historical[name] = result | {"status": "historical"}
        elif (
            not matching or scan.get("calendar_revalidation_pending")
            or calendar_pending or any(
                leaf.get("calendar_revalidation_pending")
                for leaf in matched_series_scans.values()
            )
        ):
            classes[name] = result | {
                "status": "pending_rescan", "complete": False, "pending_rescan": True,
                "parent_version": parent["version_key"],
                "scanned_version": scan["version"],
            }
        else:
            classes[name] = result | {
                "status": "complete" if result["complete"] else "partial",
                "pending_rescan": not result["complete"],
            }
    return classes, historical


def scan_option_series_identities(scan, direction=None):
    return required_option_series_identities({
        tuple(row[field] for field in IDENTITY): row
        for row in scan.get("raw_members", scan["members"])
    }, direction)


def conflicting_series_manifest(candidates, timestamp, identities, direction):
    at = instant(timestamp)
    return any(
        raw_scan_complete(scan) and instant(scan["observed_at"]) == at
        and scan_option_series_identities(scan, direction) != identities
        for scan in candidates
    )


def matches_board_head(rows, baseline_rows, current):
    if not isinstance(rows, list) or not rows or len(rows) > len(baseline_rows):
        return False
    # A complete baseline already requires unique stripped names. Comparing
    # in order also rejects duplicate, unstripped and displaced visible rows.
    for row, old in zip(rows, baseline_rows):
        if not isinstance(row, dict) or row.get("name") != old["name"]:
            return False
        strength = strength_value(row.get("strength"))
        old_strength = strength_value(old.get("strength"))
        row_date = valid_date(row.get("row_date"))
        indicator = row.get("indicator")
        if not (
            board_text(row.get("source")) and board_text(old.get("source"))
            and strength is not None and old_strength is not None
            and row_date and row_date == valid_date(old.get("row_date"))
            and Decimal(strength) == Decimal(old_strength)
            and settled_indicator(row) and indicator == old.get("indicator")
            and same_board_temperature(row, old)
            and same_board_signals(row, old)
            and class_version_key(row, current) == class_version_key(old, current)
            and (
                "market" not in row
                or ("market" in old and row["market"] == old["market"])
            )
        ):
            return False
    return True


def probe_scan_reason(state, args, payload, updated, observed, launched_at):
    path = collection_pool(args)
    pool = (
        read_visual_pool(path, args.day, args.launch)
        if path.exists() or path.is_symlink() else None
    )
    if not visual_scope(payload):
        return "unverified_scope"
    if updated is None or updated > observed:
        return "unverified_page_time"
    if pool is None:
        return "no_baseline"

    current = updated.isoformat()
    end = report_window_end(args.day)
    start = end - timedelta(days=1) if path.name == "pool" else launched_at
    all_boards = eligible_observations(pool["board_observations"], start, end, end)
    boards = [
        record for record in all_boards if instant(record["observed_at"]) <= observed
    ]
    projected, baseline = project_visual_board(boards, args.day)
    if baseline is None or projected["complete"] is not True:
        return "incomplete_baseline"
    complete_rows = board_rows(baseline["rows"])
    if (
        len(complete_rows) != len(baseline["rows"])
        or any(not board_text(row.get("source")) for row in baseline["rows"])
        or not count_reconciled(
            baseline, baseline.get("header_count"), len(complete_rows),
        )
    ):
        return "incomplete_baseline"
    if (
        state.get("page_timestamp") != current
        or instant(baseline["page_timestamp"]).isoformat() != current
    ):
        return "page_timestamp_changed"
    if instant(baseline["observed_at"]).date() != observed.date():
        return "observation_date_changed"
    count = payload.get("header_count")
    if type(count) is int and count > 0 and count != baseline.get("header_count"):
        return "board_count_changed"
    if payload.get("page_indicator") not in (None, "green"):
        return "page_not_settled"
    scope = read_probe_scope(state, args)
    if (
        scope.get("unsettled_observed_at") is not None
        or any(not settled_indicator(row) for row in baseline["rows"])
    ):
        return "baseline_not_settled"
    if type(count) is not int or count <= 0:
        return "board_count_changed"
    if "removed_count" in payload:
        removed = payload["removed_count"]
        if type(removed) is not int or removed != (baseline.get("removed_count") or 0):
            return "board_count_changed"
    if not matches_board_head(payload.get("rows"), baseline["rows"], current):
        return "board_head_changed"
    release = collector_release_identity()
    if release is not None and state.get("completed_release") != release:
        return "release_changed"

    require_temperature = any("temperature" in row for row in baseline["rows"])
    eligible_classes = {
        row["name"] for row in baseline["rows"]
        if settled_indicator(row) and parent_temperature_eligible(
            strength_value(row.get("strength")), row,
            require_temperature=require_temperature,
        )
    }
    passive = scope.get("passive_rank_classes", ())
    for row in baseline["rows"]:
        name = row["name"]
        if name not in eligible_classes or name in passive:
            continue
        pending = drilldown_candidate(
            state, row, updated, class_version_key(row, current),
            valid_date(row.get("row_date")), require_temperature=require_temperature,
        )
        if pending is None:
            continue
        if is_btc_class(name, row.get("market")):
            history = list(crypto_board_history(boards))
            parent = row | {"version_key": pending["version"]}
            if candidate := crypto_candidate_from_history(history, parent):
                progress, _ = crypto_live_progress(
                    args, candidate, observed, pool.get("crypto_page_observations", ()),
                    continuous_since=crypto_continuity_start(history),
                )
                if progress["complete"]:
                    continue
        return "pending_candidates"
    board = baseline
    if "applicability" in payload:
        board = baseline | {"applicability": payload["applicability"]}
        invalidated = invalidated_calendar_families(projected)
        withdrawn = set(map(cash_calendar_market, explicit_calendar_withdrawals(board)))
        withdrawn.update(conflicting_calendar_families(board, args.day, observed))
        markets = {
            cash_calendar_market(row.get("market")) for row in baseline["rows"]
        }
        composite = any(map(is_explicit_composite, baseline["rows"]))
        relevant = withdrawn if composite else withdrawn & markets
        if relevant - invalidated:
            return "publishable_classes_changed"
        prior_targets = calendar_days_by_family(projected.get("calendar_targets", {}))
        incoming = verified_market_targets(board, args.day, observed)
        prior_proofs = projected.get("calendar_proofs", {})
        for market, target in incoming.items():
            family = cash_calendar_market(market)
            if not composite and family not in markets:
                continue
            if prior_targets.get(family) != {target}:
                return "publishable_classes_changed"
            previous = close_floor_proof(
                prior_proofs, market, target, args.day, observed,
            )
            _, current_proof = verified_market_calendar(
                board, market, args.day, observed,
            )
            if market_component_floor(market, target, proof=previous) != (
                market_component_floor(market, target, proof=current_proof)
            ):
                return "publishable_classes_changed"
    prior_facts = read_publishable_facts(scope["publishable_by_page"], current)
    current_facts = publishable_board_facts(
        board, baseline["rows"], args.day, current, updated, observed,
    )
    changed = any(
        not publishable_fact_matches(prior_facts.get(name), sig)
        for name, sig in current_facts.items()
    )
    revoked = any(
        row["name"] in prior_facts and row["name"] not in current_facts
        and has_verified_date_conflict(board, row, args.day, updated, observed)
        for row in baseline["rows"]
    )
    if changed or revoked:
        return "publishable_classes_changed"
    return None


def close_probe_slot(state, slot):
    state["slot"] = slot
    state.pop("active", None)


def advance_probe_slot(state, args, slot):
    active = state.get("active", {})
    if (
        (active.get("day"), active.get("launch")) == (args.day, args.launch)
        and active.get("page_timestamp") == state.get("page_timestamp")
        and active.get("candidates")
    ):
        scope = write_probe_scope(state, args)
        scope["pending_candidates"].update(active["candidates"])
    close_probe_slot(state, slot)


def probe_observation(state, args, payload, slot, observed, launched_at):
    empty = {"scan_required": False, "candidates": [], "publishable_classes": []}
    latest = instant(state.get("slot"))
    if latest and slot < latest:
        return empty | {"status": "stale_slot"}
    if login_blocker(payload):
        already_blocked = state.get("login_blocked")
        record_login_blocker(state, payload, args.slot, observed)
        if already_blocked:
            return empty | {"status": "login_security"}
        notice = (
            LOGIN_HARD_STOP_NOTICE if state.get("login_hard_stop") else LOGIN_NOTICE
        )
        return empty | {"status": "login_security", "notice": notice}
    if state.get("login_blocked"):
        return empty | {"status": "login_security"}
    active = state.get("active", {})
    if (instant(active.get("slot")), active.get("launch")) == (slot, args.launch):
        return empty | {"status": "board_already_observed"}

    updated = page_time(payload)
    previous = state.get("page_timestamp")
    verified_page = (
        visual_scope(payload) and updated is not None and updated <= observed
    )
    if verified_page and previous and updated.isoformat() < previous:
        if slot != latest:
            close_probe_slot(state, args.slot)
        return empty | {"status": "older_version"}
    if verified_page and payload.get("page_indicator") not in (None, "green"):
        record_unsettled_header(write_probe_scope(state, args), observed)
    reason = probe_scan_reason(state, args, payload, updated, observed, launched_at)
    if reason:
        if slot != latest:
            if reason in {"unverified_scope", "unverified_page_time"}:
                close_probe_slot(state, args.slot)
            else:
                advance_probe_slot(state, args, args.slot)
        return empty | {
            "status": "scan_required", "scan_required": True, "reason": reason,
        }
    advance_probe_slot(state, args, args.slot)
    record_verified_visual(state, observed)
    return empty | {"status": "unchanged", "page_timestamp": updated.isoformat()}


def projected_board_acquisition(board, baseline, day, launch, cutoff):
    acquisition = {
        "mode": "fresh", "report_date": day, "launch": launch,
        "attempted": True, "board_api_calls": 0,
    }
    if board is None:
        return acquisition | {
            "observed_at": cutoff, "coverage": "unavailable",
            "blocking_step": "no verified board observed by cutoff",
        }
    rows = board_rows(board["rows"])
    baseline_rows = board_rows(baseline["rows"]) if baseline else {}
    present = rows.keys() & baseline_rows.keys()
    complete = (
        baseline is not None and board["complete"] and len(present) == len(baseline["rows"])
        and count_reconciled(baseline, baseline.get("header_count"), len(present))
    )
    if complete:
        carried = set(baseline.get("carried_classes", ()))
        raw_rows = {row["name"]: row for row in baseline["rows"]}
        rows = {name: baseline_rows[name] if name in carried else row
                for name, row in rows.items() if name in present}
        for source_row in board["rows"]:
            name = source_row["name"]
            row = rows.get(name)
            if row is None:
                continue
            if name in carried:
                source_row = raw_rows[name]
            if "market" in source_row:
                row.setdefault("market", source_row["market"])
            if "indicator" in source_row:
                row["indicator"] = source_row["indicator"]
            if board_text(source_row.get("source")):
                row["source"] = source_row["source"]
    proof = baseline if complete else board
    fields = BOARD_PROOF if complete else ("app", "page", "group", "header_count")
    acquisition.update(select_fields(
        proof, (*fields, "page_timestamp", "observed_at"),
    ))
    acquisition.update(
        coverage="complete" if complete else "partial", rows=list(rows.values()),
        page_evidence=next(
            proof[key] for key in ("page_evidence", "head_evidence", "source")
            if board_text(proof.get(key))
        ),
    )
    if complete and rows and all("temperature" in row for row in rows.values()):
        acquisition["temperature_schema"] = 1
    if not complete:
        included_times = (
            row["observed_at"] for row in board["rows"] if row["name"] in rows
        )
        acquisition.update(
            tail_seen=False, tail_evidence=None,
            observed_at=max((board["observed_at"], *included_times), key=instant),
        )
    return acquisition


def merge_export_calendar(board, calendar, day, cutoff):
    if board is None:
        return None
    targets, proofs, times = {}, {}, {}
    blocked = invalidated_calendar_families(board)
    recorded = board.get("calendar_targets", {})
    for market, target in sorted(calendar.get("targets", {}).items()):
        proof = calendar.get("target_evidence", {}).get(market)
        acquired = instant(proof.get("acquired_at")) if isinstance(proof, dict) else None
        if (
            acquired is None or acquired > cutoff
            or cash_calendar_market(market) in blocked
            or not valid_market_calendar(market, target, proof, day, acquired)
        ):
            continue
        targets[market], proofs[market], times[market] = target, proof, acquired.isoformat()
    conflicts = {
        family for family, days in calendar_days_by_family(recorded | targets).items()
        if len(days) > 1
    } | {
        cash_calendar_market(market) for market in recorded.keys() & targets.keys()
        if recorded[market] != targets[market]
    }
    if not targets:
        return board
    blocked |= conflicts
    known = calendar_days_by_family(recorded)
    targets, proofs, times = (
        without_calendar_families(values, known) for values in (targets, proofs, times)
    )
    effective = merge_calendar_families(recorded, targets, blocked)
    return board | {
        "calendar_targets": effective,
        "calendar_proofs": merge_calendar_families(
            board.get("calendar_proofs", {}), proofs, blocked,
        ),
        "calendar_observed_by_market": merge_calendar_families(
            board.get("calendar_observed_by_market", {}), times, blocked,
        ),
        "conflicting_calendar_families": sorted(
            set(board.get("conflicting_calendar_families", ())) | conflicts,
        ),
        "rows": [
            row | {"member_targets": effective | dict.fromkeys(blocked)}
            if is_explicit_composite(row) else row
            for row in board["rows"]
        ],
    }


def export_visual_evidence(args, *, writer_pool=None, calendar=None):
    day, launch = args.day, args.launch
    if (
        not valid_date(day) or not re.fullmatch(r"[0-9a-f]{32}", launch or "")
        or args.pool_input is None or args.input is not None
    ):
        raise ValueError("visual export requires a report day, launch ID and --input")
    end = report_window_end(day)
    launched, cutoff = instant(args.launched_at), instant(args.cutoff)
    if not (
        launched and cutoff and end - timedelta(days=1) <= launched <= cutoff < end
    ):
        raise ValueError("launch and cutoff must be zoned and within the report window")
    path = args.pool_input
    committed_export = writer_pool is not None and calendar is not None
    if not committed_export and path.name == "pool" and not daily_pool_has_records(path):
        path = path.with_name(f"visual-evidence-pool-{launch}.json")
    if not committed_export and not path.exists() and not path.is_symlink():
        raise ValueError("visual evidence pool does not exist")
    if args.output:
        check_evidence_path(args.output)
        if args.output.resolve().is_relative_to(path.resolve()) or (
            args.output.exists() and path.samefile(args.output)
        ):
            raise ValueError("visual evidence input and output must differ")
    pool = read_visual_pool(path, day, launch) if writer_pool is None else writer_pool
    start = end - timedelta(days=1) if path.name == "pool" else launched
    all_boards = eligible_observations(pool["board_observations"], start, end, end)
    boards = [
        record for record in all_boards if instant(record["observed_at"]) <= cutoff
    ]
    if calendar is not None:
        all_boards = boards
    stale_watermarks = pool_stale_class_watermarks(all_boards, args.day)
    board_markets = pool_board_markets(all_boards)
    scans = eligible_observations(
        pool["member_observations"], start, end, cutoff,
        member_page=CLASS_COMPONENTS, stale_watermarks=stale_watermarks,
        board_markets=board_markets, board_records=all_boards,
    )
    series_scans = eligible_observations(
        pool.get("series_observations", []), start, end, cutoff,
        member_page=SERIES_COMPONENTS, stale_watermarks=stale_watermarks,
        board_markets=board_markets,
    )
    subpool_scans = eligible_observations(
        pool.get("subpool_observations", []), start, end, cutoff,
        member_page=SUBPOOL_COMPONENTS, stale_watermarks=stale_watermarks,
        board_markets=board_markets,
    )
    board, baseline = project_visual_board(boards, day)
    if calendar is not None:
        board = merge_export_calendar(board, calendar, day, cutoff)
    scans, series_scans, subpool_scans = (
        reproject_member_readings(
            readings, board, day, publication=calendar is not None,
        )
        for readings in (scans, series_scans, subpool_scans)
    )
    classes, historical = project_visual_classes(
        scans, board, series_scans, subpool_scans=subpool_scans, report_day=day,
        publication=calendar is not None,
    )
    btc = any(is_btc_class(row["name"], row.get("market")) for record in boards
              for row in record["rows"])
    if btc:
        current_btc = next((row for row in (board or {}).get("rows", ())
                            if row["name"] == "BTC"), None)
        if current_btc is None or is_btc_class("BTC", current_btc.get("market")):
            classes.pop("BTC", None)
            historical.pop("BTC", None)
        def legacy_btc_scan(scan):
            if scan["group"] != "BTC":
                return False
            at = instant(scan["observed_at"])
            market = scan["market"] if "market" in scan else next((
                market for seen, market in reversed(board_markets.get("BTC", ()))
                if seen <= at
            ), None)
            return is_btc_class("BTC", market)

        scans, series_scans, subpool_scans = (
            [scan for scan in readings if not legacy_btc_scan(scan)]
            for readings in (scans, series_scans, subpool_scans)
        )
    result = {
        "schema_version": 1, "report_date": day, "launch": launch,
        "launched_at": launched.isoformat(), "cutoff": cutoff.isoformat(),
        "board_api_calls": 0, "board": board,
        "board_acquisition": projected_board_acquisition(
            board, baseline, day, launch, cutoff.isoformat(),
        ),
        "classes": classes, "historical_classes": historical,
    }
    if scans:
        result["member_observations"] = scans
    if series_scans:
        result["series_observations"] = series_scans
    if subpool_scans:
        result["subpool_observations"] = subpool_scans
    held = [record for record in pool.get("held_observations", ())
            if instant(record["observed_at"]) <= cutoff]
    if held:
        result["held_observations"] = held
    if args.output:
        save(args.output, result)
    return result


def daily_class_path(name, scan):
    breadcrumb = scan.get("breadcrumb")
    if isinstance(breadcrumb, str):
        path = [part.strip() for part in breadcrumb.split(">") if part.strip()]
    elif isinstance(breadcrumb, list):
        path = list(breadcrumb)
    else:
        path = []
    directory = scan.get("directory_group")
    if directory and (not path or path[-1] != directory) and directory != name:
        path.append(directory)
    if not path or path[-1] != name:
        path.append(name)
    return path


def daily_candidate_items(projected):
    candidates, gaps = {}, list(projected.get("daily_gaps", ()))
    risk_exclusions = {}
    crypto_tree = projected.get("crypto_page_tree")
    for row in projected.get("drilldown_candidates", ()):
        item = select_fields(row, (
            "path", "name", "signals", "channel", "instrument_id", "market",
            "code", "instrument_type", "data_date", "direction", "action", "reason",
        ))
        if crypto_tree:
            item.update(select_fields(row, ("temperature", "currency", "observed_at")))
            if not safe_identity(item["name"], None):
                item["name"] = None
        score = strength_score(row["strength"])
        item["strength"] = int(score) if score == int(score) else float(score)
        if not item["code"] and item["instrument_type"] in ("future", "futures"):
            item["code"] = item["instrument_id"]
        if not item["code"] and row["execution_mode"] == "connected_paper":
            gaps.append({
                "scope": daily_gap_scope(row["path"], row),
                "reason": "missing_candidate_code",
                "detected_at": projected["observed_at"],
            })
        key = (
            candidate_member_identity(item) if crypto_tree
            else (item["market"], item["instrument_type"], item["instrument_id"])
        )
        # Any verified path may exclude trading for the same BTC instrument.
        if crypto_tree and any(row.get(flag) is True for flag in MEMBER_RISK_FLAGS):
            risk_exclusions[key] = select_fields(item, ("channel", "action", "reason"))
        candidates.setdefault(key, {})[tuple(item["path"])] = item

    assets, observations = [], []
    if gaps or not projected.get("complete"):
        return assets, observations, gaps
    for key, matches in candidates.items():
        paths = sorted(matches)
        item = matches[paths[0]]
        if key in risk_exclusions:
            item.update(risk_exclusions[key])
        if len(paths) > 1:
            item["paths"] = [list(path) for path in paths]
        (observations if item["channel"] == "read_only" else assets).append(item)
    for items in (assets, observations):
        items.sort(key=lambda row: (
            row["strength"] if row["direction"] == "short" else -row["strength"],
            row["market"], row["instrument_id"], row["path"],
        ))
    return assets, observations, gaps


def project_crypto_daily_class(evidence, day, pool, boards, parent, end, checkpoint):
    history = list(crypto_board_history(boards))
    candidate = crypto_candidate_from_history(history, parent)
    if candidate is None:
        return {}
    direction = candidate["direction"]
    records = pool.get("crypto_page_observations", ())
    observed = max(
        (instant(parent["observed_at"]), *(instant(record["observed_at"])
                                          for record in records)),
    )
    if checkpoint is not None:
        observed = max(observed, instant(checkpoint[1]["observed_at"]))
    progress, readings = crypto_bound_progress(
        evidence, day, records, candidate, end, checkpoint=checkpoint, gap_at=observed,
        continuous_since=crypto_continuity_start(history),
    )
    observed = max((observed, *(
        instant(gap["detected_at"]) for gap in progress["gaps"]
    )))
    candidates = []
    for record in readings:
        selected = record["selected_members"] if record["complete"] else ()
        for row in selected:
            accepted = drilldown_candidates(
                [row], "BTC", direction, delivery_path=record["path"], btc_page=True,
            )
            candidates.extend(
                item | select_fields(row, (
                    "temperature", "currency", "observed_at", *MEMBER_RISK_FLAGS,
                ))
                for item in accepted
            )
    return {
        "crypto_page_tree": True, "complete": progress["complete"],
        "direction": direction,
        "daily_readings": readings, "daily_gaps": progress["gaps"],
        "drilldown_candidates": candidates, "observed_at": observed.isoformat(),
        "completed_at": max((row["observed_at"] for row in readings),
                            key=instant, default=None),
    }


def project_daily_class_snapshots(evidence, day, *, pool_inputs=None, checkpoint=None):
    pool, files = (
        load_rebuild_pool(evidence, day) if pool_inputs is None else pool_inputs
    )
    end = report_window_end(day)
    start = end - timedelta(days=1)
    for kind, refs in files.items():
        pool[kind] = [
            entry | {"daily_pool_ref": ref}
            for entry, ref in zip(pool[kind], refs, strict=True)
        ]
    boards = eligible_observations(pool["board_observations"], start, end, end)
    board, _ = project_visual_board(boards, day, daily_delivery=True)
    if board is None:
        return {}
    stale = pool_stale_class_watermarks(boards, day)
    markets = pool_board_markets(boards)
    scans = {
        kind: reproject_member_readings(
            eligible_observations(
                pool[kind], start, end, end, member_page=page, stale_watermarks=stale,
                board_markets=markets,
                board_records=boards if page == CLASS_COMPONENTS else (),
            ),
            board, day,
        )
        for kind, page in (
            ("member_observations", CLASS_COMPONENTS),
            ("series_observations", SERIES_COMPONENTS),
            ("subpool_observations", SUBPOOL_COMPONENTS),
        )
    }
    classes, _ = project_visual_classes(
        scans["member_observations"], board, scans["series_observations"],
        subpool_scans=scans["subpool_observations"], report_day=day,
        daily_delivery=True,
    )
    snapshots = {}
    for parent in board["rows"]:
        name = parent["name"]
        if is_btc_class(name, parent.get("market")):
            projected = project_crypto_daily_class(
                evidence, day, pool, boards, parent, end, checkpoint,
            )
        else:
            projected = classes.get(name, {})
        assets, observations, gaps = daily_candidate_items(projected)
        complete = projected.get("complete", False) and not gaps
        readings = projected.get("daily_readings", ())
        relevant_boards = [
            entry for entry in boards
            if any(row["name"] == name for row in entry["rows"])
        ]
        calendar_boards = [
            entry for entry in boards if "member_targets" in entry
        ]
        at = max(
            (projected.get("observed_at", parent["observed_at"]),
             parent["observed_at"], *(entry["observed_at"] for entry in readings)),
            key=instant,
        )
        completed = (
            projected.get("completed_at", projected["observed_at"])
            if complete else None
        )
        score = strength_score(parent.get("strength"))
        snapshot = {
            "class_id": name, "path": projected.get("path", [name]),
            "data_date": parent.get("row_date"),
            "source_version": parent["version_key"][1],
            "version_key": parent["version_key"],
            "board_page_timestamp": parent["page_timestamp"],
            "observed_at": at, "completed_at": completed,
            "status": "complete" if complete else "interrupted",
            "temperature": parent.get("temperature"),
            "strength": float(score) if score is not None else None,
            "direction": projected["direction"] if projected.get("crypto_page_tree")
            else verified_parent_direction(parent),
            "assets": assets, "observations": observations, "gaps": [],
        }
        if not complete:
            reason = "partial_scan"
            if projected.get("status") == "pending_rescan":
                reason = "pending_rescan"
            elif projected.get("pending_series"):
                reason = "series_pending"
            elif projected.get("pending_subpools"):
                reason = "subpools_pending"
            snapshot = incomplete_daily_snapshot(snapshot, "interrupted", reason, at)
            if gaps:
                snapshot["gaps"] = sorted(
                    gaps, key=lambda gap: (gap["scope"], gap["reason"]),
                )
        decision = next((
            entry for entry in reversed(relevant_boards)
            if instant(entry["page_timestamp"]) == instant(parent["page_timestamp"])
            and instant(entry["observed_at"]) >= instant(at)
            and name in entry.get("daily_class_decisions", {})
            and (entry["complete"] or any(
                row["name"] == name and daily_partial_row_verified(row)
                for row in entry["rows"]
            ))
        ), None)
        if decision:
            reason = decision["daily_class_decisions"][name]
            if reason == "updating" and name in decision.get("carried_classes", ()):
                pass
            elif reason in DAILY_PENDING_REASONS:
                snapshot = incomplete_daily_snapshot(
                    snapshot, "pending_update", reason, decision["observed_at"],
                )
            elif reason == "ineligible_strength_or_temperature":
                snapshot = incomplete_daily_snapshot(
                    snapshot, "not_selected", None, decision["observed_at"],
                )
        refs = {
            entry["daily_pool_ref"]["file"]: entry["daily_pool_ref"]
            for entry in (*relevant_boards, *calendar_boards, *readings)
        }
        snapshots[name] = (snapshot, list(refs.values()))
    if pool_inputs is None:
        return snapshots
    for name, (parent, withdrawal) in board["withdrawn_class_observations"].items():
        score = strength_score(parent.get("strength"))
        snapshot = incomplete_daily_snapshot({
            "class_id": name, "path": [name], "data_date": parent.get("row_date"),
            "source_version": parent["version_key"][1],
            "version_key": parent["version_key"],
            "board_page_timestamp": withdrawal["page_timestamp"],
            "temperature": parent.get("temperature"),
            "strength": float(score) if score is not None else None,
            "direction": verified_parent_direction(parent),
        }, "interrupted", "board_withdrawn", withdrawal["observed_at"])
        snapshots[name] = (snapshot, [withdrawal["daily_pool_ref"]])
    return snapshots


def incomplete_daily_snapshot(snapshot, status, reason, observed):
    return snapshot | {
        "status": status, "observed_at": observed,
        "completed_at": observed if status == "not_selected" else None,
        "assets": [], "observations": [],
        "gaps": [{"scope": snapshot["class_id"], "reason": reason,
                  "detected_at": observed}] if reason else [],
    }


DAILY_PENDING_REASONS = {
    "updating", "waiting_update", "date_conflict", "calendar_withdrawn",
}


def daily_checkpoint_target(args, payload, state):
    active = state.get("active", {})
    if (active.get("day"), active.get("launch"), active.get("slot")) != (
        args.day, args.launch, args.slot,
    ) or (args.op != "status"
          and instant(payload["observed_at"]) < instant(active["observed_at"])):
        return None
    candidates = active["candidates"]
    scope = args.scope_key
    name = scope
    if name not in candidates:
        if not scope or "/" not in scope:
            return None
        name, child = scope.rsplit("/", 1)
        btc = candidates.get(name, {})
        if is_btc_class(name, btc.get("market")):
            if not re.fullmatch(r"root|t[0-9a-f]{12}", child):
                return None
            at = (instant(payload["observed_at"]) if "observed_at" in payload
                  else current_time())
            progress, _ = crypto_live_progress(args, btc, at)
            step = progress["next"]
            if step is not None and child == step["task_id"]:
                return name, crypto_page_scope(btc)
            return None
        pending = candidates.get(name, {}).get("subpools", {})
        if (
            child not in pending.get("specs", {})
            or child in pending.get("completed", ())
        ):
            return None
    candidate = candidates[name]
    return name, [candidate["version"], candidate["row_date"],
                  candidate.get("direction_since"), candidate["direction"]]


def project_operation_pool(evidence, day, watermark, references):
    pool, files = load_sealed_pool_baseline(evidence, day, watermark)
    if not references:
        return pool, files
    archived, archived_files = read_pool_records(
        daily_pool_dir(evidence, day), day, committed=references,
    )
    for kind in pool:
        if kind not in files:
            continue
        records = {ref["file"]: (row, ref) for row, ref in zip(
            [*pool[kind], *archived[kind]], [*files[kind], *archived_files[kind]],
            strict=True,
        )}
        ordered = sorted(records.values(), key=lambda item: (
            instant(item[0]["observed_at"]), item[1]["file"],
        ))
        pool[kind] = [row for row, _ in ordered]
        files[kind] = [ref for _, ref in ordered]
    return pool, files


def sync_daily_json_from_hourly(
    args, payload, result, state, pool_ref=None, *, operation_proof=None,
):
    if operation_proof is None:
        operation_proof = capture_operation_proof(args, payload)
    action, status = args.action, result.get("status")
    if action == "members" and status in {
        "complete", "partial", "series_pending", "subpools_pending",
    }:
        names = [payload["group"]]
    elif action == "reuse" and args.op == "apply":
        active = state.get("active", {})
        if (
            (active.get("day"), active.get("launch"), active.get("slot"))
            != (args.day, args.launch, args.slot)
            or instant(active.get("page_timestamp")) != page_time(payload)
            or instant(payload["observed_at"]) < instant(active["observed_at"])
        ):
            return
        names = set(result.get("applied", ())) | {
            name for name, info in result.get("classes", {}).items()
            if info["action"] == "reuse" and name in state.get("completed", {})
        }
    elif action == "checkpoint" and status != "login_security":
        checkpoint = getattr(args, "checkpoint_failure", None)
        if checkpoint is None:
            return
        names = [checkpoint[0]]
    elif action == "board" and status in {"baseline", "current", "partial"}:
        decisions = {row["name"]: row for row in result.get("class_decisions", ())}
        names = [
            name for name, row in decisions.items()
            if row["drilldown"] or row["reason"] in DAILY_PENDING_REASONS
            or row["reason"] == "ineligible_strength_or_temperature"
            or (status == "partial" and row["reason"] == "partial_board_pending")
            or (status == "current" and row["reason"] in {
                "already_completed", "baseline_recorded", "unchanged_class_version",
            })
        ]
    else:
        return
    if not names and pool_ref is None:
        return
    evidence = args.state.parent
    partial_board = action == "board" and status == "partial"
    visible = board_roster(payload.get("rows")) if partial_board else {}
    reopened = read_probe_scope(state, args).get("reopened_direction_classes", ())

    def build_updates(previous, watermark, references, interrupted):
        pool_inputs = project_operation_pool(evidence, args.day, watermark, references)
        btc_checkpoint = getattr(args, "crypto_checkpoint", None)
        projected = project_daily_class_snapshots(
            evidence, args.day, pool_inputs=pool_inputs, checkpoint=btc_checkpoint,
        )
        retry_board = action == "board" and bool(interrupted)
        targets = set(interrupted if retry_board else names)
        if action == "board" and not partial_board and not retry_board:
            targets.update(
                name for name, (snapshot, _) in projected.items()
                if name in previous
                and any(gap["reason"] == "board_withdrawn" for gap in snapshot["gaps"])
            )
            if status == "baseline":
                targets.update(
                    name for name, decision in decisions.items()
                    if name in previous and decision["reason"] == "already_completed"
                )
        for name in sorted(targets):
            if name not in projected:
                continue
            snapshot, refs = projected[name]
            if action == "board":
                observed = instant(payload["observed_at"])
                if observed < instant(snapshot["observed_at"]):
                    continue
                at = observed.isoformat()
                if name not in decisions:
                    if not retry_board and previous[name]["status"] != "complete":
                        continue
                    yield snapshot, refs
                    continue
                decision = decisions[name]
                reason = decision["reason"]
                prior = previous.get(name, {})
                btc = is_btc_class(name, decision.get("market"))
                if (
                    btc and reason == "already_completed" and not retry_board
                    and prior.get("status") == "complete"
                ):
                    continue
                if partial_board and not retry_board and prior.get(
                    "status",
                ) == "complete":
                    row = visible.get(name, {})
                    if not (
                        daily_partial_row_verified(row)
                        and (
                            name in reopened or reason in DAILY_PENDING_REASONS
                            or (prior["direction"] and decision["direction"] is None)
                            or any(
                                decision[key] not in (None, prior[field])
                                for key, field in (
                                    ("data_date", "data_date"),
                                    ("direction", "direction"),
                                    ("version", "source_version"),
                                )
                            )
                        )
                    ):
                        continue
                has_calendar = bool(
                    declared_member_targets(payload, args.day, observed),
                )
                if (
                    reason == "updating" and prior.get("status") == "complete"
                    and name in result.get("carried_classes", ())
                    and not partial_board and not retry_board and not has_calendar
                ):
                    continue
                applicability_changed = (
                    prior.get("status") == "complete"
                    and (prior["assets"], prior["observations"])
                    != (snapshot["assets"], snapshot["observations"])
                )
                restored = has_calendar and snapshot["status"] == "complete" and any(
                    gap["reason"] in DAILY_PENDING_REASONS
                    or (reason == "already_completed"
                        and gap["reason"] == "pending_rescan")
                    for gap in prior.get("gaps", ())
                ) and same_class_version(
                    prior.get("version_key"), prior.get("data_date"),
                    snapshot["version_key"], snapshot["data_date"],
                ) and all(
                    prior.get(field) == snapshot[field]
                    for field in ("data_date", "direction")
                )
                needs_rescan = any(
                    gap["reason"] == "pending_rescan" for gap in snapshot["gaps"]
                )
                if (
                    needs_rescan and reason not in DAILY_PENDING_REASONS
                    and reason != "ineligible_strength_or_temperature"
                    and (retry_board or prior.get("status") == "complete")
                ):
                    snapshot = incomplete_daily_snapshot(
                        snapshot, "interrupted", "pending_rescan", at,
                    )
                elif not (
                    retry_board or applicability_changed or restored
                    or (btc and decision["drilldown"])
                    or reason in DAILY_PENDING_REASONS
                    or reason == "ineligible_strength_or_temperature"
                ):
                    continue
            elif action == "checkpoint":
                _, binding, reason = checkpoint
                version, row_date, _, direction = binding[:4]
                at = instant(payload["observed_at"])
                if (
                    not same_class_version(
                        snapshot["version_key"], snapshot["data_date"],
                        version, row_date,
                    )
                    or snapshot["data_date"] != row_date
                    or (snapshot["direction"] is not None
                        and snapshot["direction"] != direction)
                    or at < instant(snapshot["observed_at"])
                    or (snapshot["status"] == "complete"
                        and at == instant(snapshot["observed_at"]))
                ):
                    continue
                if btc_checkpoint is None:
                    snapshot = incomplete_daily_snapshot(
                        snapshot, "interrupted", reason, at.isoformat(),
                    )
                    snapshot["gaps"][0]["scope"] = args.scope_key
            yield snapshot, refs

    sync_classes(
        evidence.parent, evidence, args.day, build_updates, from_projection=True,
        pool_files=[pool_ref] if pool_ref is not None else [],
        observed_at=payload.get("observed_at"),
        operation_proof=operation_proof,
        checkpoint_transition=getattr(args, "checkpoint_transition", None),
    )


def checkpoint_scope_class(scope):
    return scope.split("/", 1)[0] if scope else None


def checkpoint_stop_binding(args, scope, store, payload, release):
    reports, evidence = args.state.parent.parent, args.state.parent
    name = checkpoint_scope_class(scope)
    if getattr(args, "unsealed_commit", False):
        return inspect_unsealed_commit(reports, evidence, args.day).get(name)
    committed = committed_operation_binding(reports, evidence, args.day, name)
    if committed is None:
        return None
    binding, scope_version = committed
    operation = binding.get("operation_proof") or {}
    if operation.get("action") != "checkpoint" or operation.get("scope_key") != scope:
        return None
    epoch = binding.get("checkpoint_transition", {}).get("binding")
    if btc_checkpoint_scope(scope) and epoch[4:] != ([release] if release else []):
        return None
    if store.binding is not None and (
        store.binding[1] != scope_version[1]
        or not same_class_version(*store.binding[:2], *scope_version)
        or epoch is not None and not same_checkpoint_binding(epoch, store.binding)
    ):
        return None
    current = store.load(scope)
    if current["skipped"] and (not operation["hard_stop"] or current["hard_stop"]):
        return None
    if operation != capture_operation_proof(args, payload):
        raise DailyJsonCorruptError("committed checkpoint stop has not synchronized")
    return binding


def checkpoint_state_digest(state):
    return hashlib.sha256(json.dumps(
        state, ensure_ascii=False, sort_keys=True, allow_nan=False,
    ).encode("utf-8")).hexdigest()


def checkpoint_command(args, payload, state=None):
    target = daily_checkpoint_target(args, payload, state) if state else None
    binding = target[1] if target else None
    release = collector_release_identity()
    store = PageCheckpointStore(
        args.state.parent, args.day, binding=binding,
        btc_release_tail=[release] if release is not None else [],
    )
    scope = args.scope_key
    if args.op == "status":
        evidence = args.state.parent
        ahead = inspect_unsealed_commit(evidence.parent, evidence, args.day)
        if ahead and (scope is None or checkpoint_scope_class(scope) in ahead):
            raise DailyJsonCorruptError("daily class JSON is ahead of its watermark")
        if scope:
            checkpoint_stop_binding(args, scope, store, payload, release)
            return store.load(scope)
        scopes = store.list_scopes()
        checks = set(scopes)
        # A committed stop can await synchronization even without a current file.
        if release is not None and (stop := current_btc_checkpoint_stop(args, release)):
            checks.add(stop["operation_proof"]["scope_key"])
        for key in sorted(checks):
            checkpoint_stop_binding(args, key, store, payload, release)
        return {"scopes": scopes}
    pending = checkpoint_stop_binding(args, scope, store, payload, release)
    if target is None and args.op in {"record", "skip"} and store.has_binding(scope):
        existing = store.load(scope)
        if args.op == "record" and "step_key" in payload:
            return existing | {
                "retry_cap_reached": existing["skipped"] or existing["hard_stop"],
            }
        return existing
    observed = payload["observed_at"]
    if args.op == "skip" or (args.op == "record" and "step_key" in payload):
        before = store.load(scope)
        if args.op == "skip":
            result = store.skip_scope(scope, payload["reason"], observed_at=observed,
                                      hard_stop=payload.get("hard_stop") is True,
                                      persist=False)
            reason = (
                "checkpoint_hard_stop" if result["hard_stop"] else "checkpoint_skipped"
            )
        else:
            result = store.record_retry(
                scope, payload["step_key"], payload["reason"],
                duration_seconds=payload.get("duration_seconds", 0),
                observed_at=observed, persist=False,
            )
            reason = "retry_cap"
        if target and (
            (result["skipped"] and not before["skipped"])
            or (result["hard_stop"] and not before["hard_stop"])
        ):
            args.checkpoint_failure = (*target, reason)
            next_state = {key: value for key, value in result.items()
                          if key != "retry_cap_reached"}
            transition = {
                "before": checkpoint_state_digest(before),
                "after": checkpoint_state_digest(next_state),
                "binding": binding,
            }
            if pending is not None and transition != pending.get(
                "checkpoint_transition",
            ):
                raise DailyJsonCorruptError(
                    "checkpoint stop transition could not be reproduced",
                )
            args.checkpoint_transition = transition
            args.checkpoint_write = (store, scope, next_state)
        elif pending is not None:
            raise DailyJsonCorruptError(
                "checkpoint stop transition could not be reproduced",
            )
        elif not (before["skipped"] or before["hard_stop"]) or args.op == "skip":
            store.commit_state(scope, {key: value for key, value in result.items()
                                       if key != "retry_cap_reached"})
        if target and is_btc_class(
            target[0], state["active"]["candidates"][target[0]]["market"],
        ):
            candidate = state["active"]["candidates"][target[0]]
            if getattr(args, "checkpoint_write", None):
                args.crypto_checkpoint = scope, next_state
            progress, _ = crypto_live_progress(
                args, candidate, instant(observed), checkpoint=(scope, result),
            )
            result = result | {"crypto_tree": progress}
        return result
    if args.op != "record":
        raise ValueError("checkpoint requires record, skip or status")
    if "page_index" in payload:
        state = store.record_page(scope, payload["page_index"], payload["rows"],
                                  **select_fields(payload, (
                                      "overlap_rows", "expected_total", "observed_at",
                                      "duration_seconds", "finalize",
                                  )))
        if not payload.get("finalize") or state["gaps"]:
            return state
    elif payload.get("finalize") is not True:
        raise ValueError("checkpoint needs a page, retry or finalization")
    return store.finalize(scope, observed_at=observed)


def apply_retained_class(state, scope, name, candidate, manifest, evidence, decision):
    watermark = member_watermark(scope, name, candidate)
    last = instant(watermark.get("observed_at"))
    seen = instant(manifest["observed_at"])
    if (not pending_class_matches(candidate, manifest["version"], manifest["row_date"])
            or candidate.get("member_targets") != manifest.get("member_targets")
            or name in scope.get("reopened_direction_classes", ())
            or last == seen and watermark.get("invalidated") or last and last > seen):
        return False
    at = manifest.get("manifest_observed_at", manifest["observed_at"])
    page = manifest.get("manifest_page_timestamp", manifest["page_timestamp"])
    def pages(scan):
        facts = {tuple(row[field] for field in IDENTITY): row
                 for row in scan.get("raw_members", scan["members"])}
        return [scan["page_timestamp"], subpool_close_pairs(candidate, facts)]

    manifest_page = pages(manifest)
    leaves = [scan for bucket in ("series_observations", "subpool_observations")
              for scan in evidence.get(bucket, ()) if scan["group"] == name
              and raw_scan_complete(scan) and same_scan_version(scan, manifest)
              and scan["row_date"] == manifest["row_date"]
              and scan.get("member_targets") == manifest.get("member_targets")
              and scan.get("manifest_observed_at") == at
              and scan.get("manifest_page_timestamp") == page]
    if decision["action"] == "reuse":
        complete_member_scan(
            state, scope, name, candidate, [manifest_page, *map(pages, leaves)],
            direction=candidate["direction"], manifest_observed_at=at,
        )
        return True
    if not manifest.get("subpool_directory") or candidate.get("series"):
        return False
    specs = subpool_scan_specs(manifest, None)
    if specs.keys() != decision["subpools"].keys():
        return False
    progress = candidate.get("subpools") or dict(
        version=manifest["version"], row_date=manifest["row_date"], specs=specs,
        direction=candidate["direction"], required=list(specs), completed=[],
        directory_scope=subpool_directory_scope(manifest),
        member_targets=manifest.get("member_targets"),
        subpool_records={}, observed_at=at, page_timestamp=page,
        latest_observed_at=manifest["observed_at"],
        manifest_member_dates=manifest_page[1],
    )
    if (progress["observed_at"] != at or progress["specs"] != specs
            or progress.get("subpools_withdrawn")
            or progress.get("unconfirmed_roster_expansion")):
        return False
    for leaf in leaves:
        child = leaf.get("subpool")
        if decision["subpools"].get(child) == "reuse":
            progress["subpool_records"][child] = pages(leaf)
    progress["completed"] = list(progress["subpool_records"])
    scope.setdefault("pending_subpools", {})[name] = candidate["subpools"] = progress
    return True


def reuse_command(state, args, payload, observed, launched_at):
    if state.get("login_blocked"):
        return dict(status="login_security",
                    hard_stop=state.get("login_hard_stop", False))
    if args.op not in ("plan", "apply") or page_time(payload) is None:
        raise ValueError("reuse requires plan or apply and a current board timestamp")
    path = collection_pool(args)
    empty = {"classes": {}, "duplicate_reads_count": 0, "applied": []}
    if not path.exists() and not path.is_symlink():
        return empty
    request = argparse.Namespace(**(vars(args) | dict(
        input=None, pool_input=path, output=None, launched_at=launched_at.isoformat(),
        cutoff=observed.isoformat(),
    )))
    writer_pool = (
        load_interrupted_writer_pool(args.state.parent, args.day)
        if getattr(args, "unsealed_commit", False) else None
    )
    evidence = export_visual_evidence(request, writer_pool=writer_pool)
    board = evidence.get("board")
    if not board:
        return empty
    classes = evidence["classes"]
    rows = [row | {"subpools": classes.get(row["name"], {}).get("subpool_coverage", {})
                   .get("required_subpools", ())}
            for row in payload.get("rows", board["rows"])]
    current = board | {"page_timestamp": page_time(payload).isoformat(),
                       "observed_at": observed.isoformat(), "rows": rows}
    plan = build_same_edition_reuse_plan(
        evidence | {"board_observations": [board]},
        current, report_date=args.day,
    ) | {"applied": []}
    active = state.get("active", {})
    apply = (args.op == "apply" and not state.get("login_blocked")
             and (active.get("day"), active.get("launch"), active.get("slot"))
             == (args.day, args.launch, args.slot)
             and instant(active["page_timestamp"]) == page_time(payload)
             and instant(active["observed_at"]) <= observed)
    scope = read_probe_scope(state, args)
    parents = {row["name"]: row for row in board["rows"]}
    release = collector_release_identity()
    release_changed = release is not None and state.get("completed_release") != release
    release_since = instant(state.get("release_since")) if release is not None else None
    for name, decision in plan["classes"].items():
        parent = parents.get(name, {})
        if is_btc_class(name, parent.get("market")):
            pool = writer_pool if writer_pool is not None else read_visual_pool(
                path, args.day, args.launch,
            )
            history = list(crypto_board_history(
                record for record in pool["board_observations"]
                if instant(record["observed_at"]) <= observed
            ))
            live = active.get("candidates", {}).get(name)
            supplied = next((row for row in rows if row["name"] == name), {})
            updated = page_time(payload)
            supplied_version = class_version_key(supplied, updated.isoformat())
            supplied_candidate = drilldown_candidate(
                {}, supplied, updated, supplied_version,
                valid_date(supplied.get("row_date")),
                require_temperature=any("temperature" in row for row in rows),
            ) if is_btc_class(name, supplied.get("market")) else None
            candidate = live if apply and live else crypto_candidate_from_history(
                history, parent,
            )
            if (
                candidate and supplied_candidate
                and instant(board["page_timestamp"]) == updated
                and supplied_candidate["row_date"] == candidate["row_date"]
                and supplied_candidate["direction"] == candidate["direction"]
                and same_class_version(
                    supplied_version, supplied_candidate["row_date"],
                    candidate["version"], candidate["row_date"],
                )
            ):
                tree, _ = crypto_live_progress(
                    args, candidate, observed, pool.get("crypto_page_observations", ()),
                    continuous_since=crypto_continuity_start(history),
                )
                plan["crypto_tree"] = tree
                decision.update(
                    action="reuse" if tree["complete"] else "collect", subpools={},
                )
            continue
        proof = classes.get(name, {})
        proof_time = instant(proof.get("observed_at")) if release_since else None
        if release_changed or (proof_time and proof_time < release_since):
            decision.update(
                action="collect",
                subpools=dict.fromkeys(decision["subpools"], "collect"),
            )
            continue
        if not proof.get("raw_coverage_complete"):
            decision["action"] = "collect"
        completed = proof.get("subpool_coverage", {}).get("completed_subpools", ())
        for child in decision["subpools"].keys() - set(completed):
            decision["subpools"][child] = "collect"
        candidate = active.get("candidates", {}).get(name)
        reuse = "reuse" in (decision["action"], *decision["subpools"].values())
        reopen = (candidate is None and proof.get("status") == "partial"
                  and proof.get("pending_subpools")
                  and name in state.get("completed", {}))
        if not (apply and (reuse and candidate or reopen)):
            continue
        at = proof.get("observed_at")
        manifest = next(scan for scan in evidence["member_observations"]
                        if scan["group"] == name and scan["observed_at"] == at)
        if reopen:
            parent = parents[name]
            direction = verified_parent_direction(parent)
            version, row_date = manifest["version"], manifest["row_date"]
            targets = manifest.get("member_targets")
            anchor = manifest.get("manifest_observed_at", at)
            if (not direction or not raw_scan_complete(manifest)
                    or current["page_timestamp"] != board["page_timestamp"]
                    or state.get("completed_manifest_at", {}).get(name) != anchor
                    or not completed_matches(
                        state, name, version, row_date, targets, direction=direction,
                    )):
                continue
            market, proofs = parent.get("market"), board.get("calendar_proofs")
            candidate = dict(
                version=version, row_date=row_date, market=market, direction=direction,
                parent_temperature_verified=True,
                epoch_scope=[direction, version, row_date],
                direction_since=parent.get("direction_since"),
            )
            candidate.update(select_fields(manifest, ("member_targets",)))
            if market is not None:
                proofs = close_market_proofs(proofs, market)
            if proofs:
                candidate["target_evidence"] = proofs
        if apply_retained_class(
            state, scope, name, candidate, manifest, evidence, decision,
        ):
            if reopen:
                clear_completion(state, scope, name)
                active["candidates"][name] = candidate
            plan["applied"].append(name)
    return plan


def previous_capture_revision(root, day):
    official = root / "reports/_evidence" / day
    if official.resolve() != official:
        raise ValueError("formal report evidence is not canonical")
    if os.path.lexists(official / "publication-pending.json"):
        raise ValueError("formal publication intent is pending; check the receipt")
    revisions = {}
    if official.exists():
        for path in official.iterdir():
            if REVISION.fullmatch(path.name):
                number = int(path.name[1:])
                if number < 1 or number in revisions:
                    raise ValueError("conflicting formal revision numbers")
                revisions[number] = path.name
    if not revisions:
        if os.path.lexists(official / "latest-revision.json") or os.path.lexists(
            root / "reports" / f"{day}.html",
        ):
            raise ValueError("formal report has no verified revision")
        return None, "v01"
    latest = max(revisions)
    previous = revisions[latest]
    if (official / "latest-revision.json").is_symlink():
        raise ValueError("formal revision pointer is a symbolic link")
    info = read_json(official / previous / "report-verification.json")
    _, _, verified = latest_report(
        root, day, info["source"]["commit"], source_only=True,
    )
    if verified["revision"] != previous:
        raise ValueError("formal revision changed during capture preparation")
    return previous, f"v{latest + 1:02d}"


def capture_time(args, slot, mode):
    now = current_time()
    if not slot <= now < slot + timedelta(hours=1):
        raise ValueError("capture is outside the active hourly wake")
    try:
        state = read_json(args.state)
    except FileNotFoundError:
        state = {}
    if state.get("login_hard_stop") is True:
        raise ValueError("visual checks have a hard stop")
    if mode == "normal" and (
        state.get("login_blocked") or state.get("qr_cleanup_pending")
    ):
        raise ValueError("visual checks are paused")
    if mode == "frozen_only" and slot.hour != 8:
        raise ValueError("frozen-only preparation requires the 08:00 wake")
    return now


def require_capture_wake(home, args, slot, mode):
    marker = home / ".config/trend-animals/daily-state/scheduled-slot.json"
    try:
        wake = read_json(marker)
    except FileNotFoundError:
        raise ValueError("capture has no reserved hourly wake") from None
    if (
        wake.get("day"), wake.get("launch"),
        instant(wake.get("slot")), wake.get("mode"),
    ) != (args.day, args.launch, slot, mode):
        raise ValueError("capture does not match the reserved hourly wake")


def authorize_live_capture_write(home, root, args, slot, observed=None):
    now = current_time()
    if not slot <= now < slot + timedelta(hours=1):
        raise ValueError("capture is outside the active hourly wake")
    require_capture_wake(home, args, slot, "normal")
    launch = scheduled_launch(home, root, args.day)
    launched_at = datetime.fromtimestamp(launch["created_ms"] / 1000, tz=TAIPEI)
    if launch["launch"] != args.launch:
        raise ValueError("host launch receipt does not match this hourly command")
    if observed is not None and not max(slot, launched_at) <= observed <= now:
        raise ValueError("visual observation is outside the active hourly wake")
    return now


def prepare_capture(home, root, args, slot):
    mode = "frozen_only" if args.frozen_only else "normal"
    capture_time(args, slot, mode)
    require_capture_wake(home, args, slot, mode)
    if root.resolve() != root:
        raise ValueError("report data root is not canonical")
    previous, next_revision = previous_capture_revision(root, args.day)
    captures = root / "report-captures"
    captures.mkdir(mode=0o700, exist_ok=True)
    require_private_dir(captures)
    capture = Path(mkdtemp(
        prefix=f"{args.day}-{slot:%Y%m%dT%H%M}-{args.launch}-", dir=captures,
    ))
    day_dir = capture
    for name in ("reports", "_evidence", args.day):
        day_dir /= name
        day_dir.mkdir(mode=0o700)
    revision = day_dir / next_revision
    frames, inbox = day_dir / "frames", capture / "inbox"
    for directory in (revision, frames, inbox):
        directory.mkdir(mode=0o700)
    prepared = {
        "mode": mode,
        "revision": next_revision,
        "capture_root": str(capture),
        "capture_revision": str(revision),
        "frames": str(frames),
        "inbox": str(inbox),
        "stage_manifest": str(inbox / "stage-input.json"),
    }
    if previous is not None:
        parent = Path(mkdtemp(prefix=f".rebind-{capture.name}-", dir=root.parent))
        output = parent / "capture"
        prepared.update(
            previous_revision=previous,
            rebind_output=str(output),
            rebind_revision=str(
                output / "reports/_evidence" / args.day / next_revision
            ),
        )
    save(capture / "capture.json", prepared | {
        "day": args.day,
        "slot": slot.isoformat(timespec="minutes"),
        "launch": args.launch,
    })
    return prepared


def read_capture_batch(manifest, start, cutoff):
    if manifest is None or not manifest.is_absolute():
        raise ValueError("capture-frames requires an absolute inbox manifest")
    require_capture_dir(manifest.parent)
    request = strict_json(capture_bytes(manifest))
    records = request["records"]
    if not isinstance(records, list) or not records:
        raise ValueError("frame manifest must contain selected records")
    frames = {}
    for record in records:
        name = capture_frame_name(record["path"])
        if name in frames or name == manifest.name:
            raise ValueError("conflicting frame references")
        raw = capture_bytes(manifest.parent / name)
        verify_frame(raw, record, start, cutoff)
        frames[name] = (raw, record)
    return frames


def capture_frames(home, root, args, slot, launched):
    now = authorize_live_capture_write(home, root, args, slot)
    capture_time(args, slot, "normal")
    day_dir = args.state.parent / args.day
    if args.input is not None:
        inbox = args.input.parent
        if inbox != day_dir / "inbox" and inbox.parent != day_dir / "inbox":
            capture = inbox.parent
            if inbox.name != "inbox" or capture.parent != root / "report-captures":
                raise ValueError("frame manifest is outside the allocated inbox")
            prepared = read_json(capture / "capture.json")
            if (prepared["day"], prepared["launch"], instant(prepared["slot"])) != (
                args.day, args.launch, slot,
            ) or prepared["inbox"] != str(inbox):
                raise ValueError("frame manifest is outside the allocated inbox")
    pending = read_capture_batch(args.input, max(slot, launched), now)
    args.state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    require_capture_dir(args.state.parent)
    with state_lock(args.state, nofollow=True):
        authorize_live_capture_write(home, root, args, slot)
        capture_time(args, slot, "normal")
        day_dir.mkdir(mode=0o700, exist_ok=True)
        require_capture_dir(day_dir)
        directory = day_dir / "capture-frames"
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            pass
        else:
            directory.chmod(0o700)
        require_capture_dir(directory)
        records = [write_committed_frame(directory, args.day, slot, args.launch,
                                         name, raw, proof)
                   for name, (raw, proof) in pending.items()]
    return {"records": records, "mapping": dict(zip(pending, (
        record["path"] for record in records
    ), strict=True))}


def frame_references(value, observed):
    if isinstance(value, dict):
        observed = instant(value.get("observed_at")) or observed
        for key, field in value.items():
            if key in FRAME_FIELDS:
                if field is None or isinstance(field, str) and not field.strip():
                    continue
                if not isinstance(field, str):
                    raise ValueError("invalid visual frame reference")
                for entry in field.split(" + "):
                    yield entry.split("#", 1)[0], observed
            elif key not in ("target_evidence", "applicability"):
                yield from frame_references(field, observed)
    elif isinstance(value, list):
        for field in value:
            yield from frame_references(field, observed)


def verify_live_frames(root, args, slot, payload, observed):
    verified = {}
    for reference, cutoff in frame_references(payload, observed):
        if reference not in verified:
            if reference.startswith("capture-frames/"):
                verified[reference] = verify_committed_frame(
                    args.state.parent / args.day / "capture-frames", reference,
                    args.day, min(cutoff, observed),
                )
            elif reference.startswith("frames/"):
                verified[reference] = verify_staged_frame(
                    root, args.day, reference, min(cutoff, observed),
                )
            else:
                raise ValueError("visual frame has no verified capture reference")
        proof = verified[reference]
        if args.action in ("probe", "board", "members") and reference.startswith(
            "frames/",
        ) and (
            proof.get("origin_verified") is not True
            or instant(proof.get("original_slot")) != slot
            or proof.get("original_launch") != args.launch
        ):
            raise ValueError("visual frame has no verified origin in the active wake")
        if (
            (
                not (args.action == "held" and reference.startswith("capture-frames/"))
                and (instant(proof["capture_slot"]) != slot
                     or proof["capture_launch"] != args.launch)
            ) or instant(proof["observed_at"]) > min(cutoff, observed)
        ):
            raise ValueError("visual frame does not match the active hourly wake")
    if args.action in ("board", "members", "probe", "held") and not verified:
        raise ValueError("visual frame has no verified capture reference")
    return verified


def held_command(home, root, args, slot, launched, payload, observed):
    authorize_live_capture_write(home, root, args, slot, observed)
    capture_time(args, slot, "normal")
    incoming = payload.get("observations")
    if not isinstance(incoming, list) or not incoming:
        raise ValueError("invalid held observation batch")
    records = []
    for item in incoming:
        if not isinstance(item, dict):
            raise ValueError("invalid held observation")
        market = item.get("market")
        updated = instant(item.get("updated_at"))
        at = instant(item.get("observed_at"))
        data_date = valid_date(item.get("data_date"))
        temperature = item.get("temperature")
        raw_strength = item.get("strength")
        signals = item.get("signals")
        source = item.get("source")
        if not (
            all(safe_identity(item.get(field), market) for field in (
                *IDENTITY, "code", "platform_id",
            ))
            and data_date and at and updated and updated <= at <= observed
            and max(slot, launched) <= at
            and data_date <= updated.date().isoformat()
            and isinstance(signals, list) and all(map(board_text, signals))
            and (temperature in TEMPERATURES or (
                "temperature" in item and temperature is None
                and item.get("temperature_unreadable") is True
            ))
            and (raw_strength is None or strength_value(raw_strength) is not None)
            and board_text(source) and " + " not in source
        ):
            raise ValueError("invalid held observation")
        crypto = market in {"CRYPTO", "CC"}
        if crypto:
            symbol = item["platform_id"]
            try:
                _, base = crypto_query_code(symbol, "USDT")
            except FactsMissing:
                raise ValueError("invalid crypto held observation") from None
            report_day = date.fromisoformat(args.day)
            basis = report_day - timedelta(days=1)
            if not (
                symbol == base == item["instrument_id"]
                and item["code"] == f"CC.{base}USDT"
                and product_for(item["instrument_type"], market) == "crypto"
                and item.get("surface") == "official-detail"
                and data_date == basis.isoformat()
                and datetime.combine(report_day, time(), TAIPEI) <= updated
                and temperature in TEMPERATURES
            ):
                raise ValueError("invalid crypto held observation")
        stock = item["instrument_type"] == "stock" and (
            market == "HK" or market in CN_STOCK_MARKETS
        )
        if stock:
            if market == "HK":
                symbol = hk_held_symbol(item["code"])
                matches = (
                    symbol is not None and symbol == item["platform_id"]
                    and item["instrument_id"] == f"{symbol.removeprefix('0')}.HK"
                )
            else:
                exchange, symbol = a_share_symbol(market, item["platform_id"])
                matches = (
                    market == "CN" and symbol == item["platform_id"]
                    and item["instrument_id"] == f"{symbol}.{exchange}"
                    and item["code"] == f"{exchange}.{symbol}"
                )
            if not matches:
                raise ValueError("invalid stock held observation")
            session, calendar = held_stock_session(args.day, market)
            if not (
                item.get("surface") == "official-detail"
                and temperature in TEMPERATURES
                and data_date == session
                and market_component_floor(market, data_date, proof=calendar) <= updated
            ):
                raise ValueError("invalid stock held observation")
        records.append(select_fields(item, (
            *IDENTITY, "name", "code", "platform_id", "temperature_unreadable",
            "temperature", "strength", "frame_sha256", "source",
        )) | {
            "data_date": data_date, "updated_at": updated.isoformat(),
            "observed_at": at.isoformat(), "page_timestamp": updated.isoformat(),
            "signals": sorted(set(signals)), "complete": True,
            "capture_slot": slot.isoformat(), "capture_launch": args.launch,
            "frame_schema": 2,
        } | ({"surface": "official-detail"} if crypto or stock else {}))

    def verify_authority_and_frames():
        authorize_live_capture_write(home, root, args, slot, observed)
        capture_time(args, slot, "normal")
        frames = verify_live_frames(root, args, slot, payload, observed)
        for record in records:
            ref = record["source"].split("#", 1)[0]
            frame = frames[ref]
            if frame["sha256"] != record.get("frame_sha256"):
                raise ValueError("held observation frame digest differs")
            if record["market"] in {"CRYPTO", "CC"} and not (
                instant(record["updated_at"]) <= instant(frame["observed_at"])
                <= instant(record["observed_at"])
            ):
                raise ValueError("invalid crypto held observation frame time")
            if record["market"] in {"CN", "HK"} and record["instrument_type"] == "stock":
                frame_at = instant(frame["observed_at"])
                report_day = date.fromisoformat(args.day)
                if not (
                    report_window_start(report_day) <= frame_at
                    and frame_at.date() <= report_day
                    and instant(record["updated_at"]) <= frame_at
                    <= instant(record["observed_at"])
                ):
                    raise ValueError("invalid stock held observation frame time")

    verify_authority_and_frames()
    return record_held_observations(
        args.state.parent.parent, args.state.parent, args.day, records,
        authorize=verify_authority_and_frames,
    )


def exported_frame_times(value, observed, references):
    if isinstance(value, dict):
        observed = instant(value.get("observed_at")) or observed
        for key, entry in value.items():
            if key in FRAME_FIELDS and isinstance(entry, str):
                for part in entry.split(" + "):
                    name = part.split("#", 1)[0]
                    references[name] = min(references.get(name, observed), observed)
            elif key != "target_evidence":
                exported_frame_times(entry, observed, references)
    elif isinstance(value, list):
        for entry in value:
            exported_frame_times(entry, observed, references)


def prior_capture_frame(root, prepared, path):
    day = prepared["day"]
    capture_id, separator, _ = path.name.partition("--")
    if separator and re.fullmatch(
        rf"{day}-\d{{8}}T\d{{4}}-[0-9a-f]{{32}}-[a-z0-9_]{{8}}", capture_id,
    ):
        origin = root / "report-captures" / capture_id
        try:
            metadata = read_json(origin / "capture.json")
            revision = Path(metadata["capture_revision"])
            origin_day = origin / "reports/_evidence" / day
            if (
                metadata["day"] != day or revision.parent != origin_day
                or not REVISION.fullmatch(revision.name)
            ):
                raise ValueError("prior capture is outside its report day")
            originals = read_json(revision / "visual-originals.json")
        except FileNotFoundError:
            pass
        else:
            if (originals["report_date"], originals["revision"]) != (
                day, revision.name,
            ):
                raise ValueError("prior capture original identity differs")
            return origin_day / path, originals
    return archived_capture_frame(root, prepared, path)


def archived_capture_frame(root, prepared, path):
    day = prepared["day"]
    previous = prepared.get("previous_revision")
    if previous is None:
        raise ValueError("no verified prior frame source")
    day_dir = root / "reports/_evidence" / day
    metadata = read_json(day_dir / previous / "report-verification.json")
    _, selection, verified = latest_report(
        root, day, metadata["source"]["commit"], source_only=True,
    )
    if verified["revision"] != previous:
        raise ValueError("official revision changed after capture preparation")
    _, originals = bound_visual_pair(day_dir / previous, selection)
    return day_dir / path, originals


def read_prior_capture_frame(root, prepared, path, record, start, cutoff):
    source, originals = prior_capture_frame(root, prepared, path)
    proof = original_index(originals)[record["path"]]
    fields = ("sha256", "observed_at")
    if any(key in record and record[key] != proof[key] for key in fields):
        raise ValueError("prior frame record disagrees with the original")
    cutoff = min(cutoff, instant(originals["cutoff"]))
    try:
        raw = private_bytes(source)
    except FileNotFoundError:
        if not source.is_relative_to(root / "report-captures"):
            raise
        archive, archived_originals = archived_capture_frame(root, prepared, path)
        archived_proof = original_index(archived_originals)[record["path"]]
        if any(archived_proof[key] != proof[key] for key in fields):
            raise ValueError("archived frame record disagrees with the prior capture")
        cutoff = min(cutoff, instant(archived_originals["cutoff"]))
        raw = private_bytes(archive)
    verify_frame(raw, proof, start, cutoff)
    return raw, proof


def staged_origin(root, day, reference, proof):
    default = {"kind": "restaged_legacy_unverified_origin", "origin_verified": False}
    try:
        _, sidecar = staged_frame_paths(root, day, reference)
    except ValueError:
        return default
    try:
        origin = strict_json(capture_bytes(sidecar))
    except FileNotFoundError:
        return default
    if any(origin.get(key) != proof[key] for key in ("sha256", "observed_at")):
        raise ValueError("staged frame disagrees with the original")
    if origin.get("origin_verified") is not True:
        return default
    return {
        "kind": "restaged_verified_origin", "origin_verified": True,
        "original_slot": origin["original_slot"],
        "original_launch": origin["original_launch"],
    }


def stage_capture_frames(home, root, args, slot, launched):
    manifest = args.input
    if manifest is None or not manifest.is_absolute():
        raise ValueError("stage-frames requires an absolute inbox manifest")
    inbox = manifest.parent
    capture = inbox.parent
    if capture.parent != root / "report-captures" or inbox.name != "inbox":
        raise ValueError("frame manifest is outside the allocated inbox")
    require_capture_dir(capture)
    require_capture_dir(inbox)
    prepared = read_json(capture / "capture.json")
    if (prepared["day"], prepared["launch"], instant(prepared["slot"])) != (
        args.day, args.launch, slot,
    ):
        raise ValueError("capture does not match the hourly command")
    now = capture_time(args, slot, prepared["mode"])
    require_capture_wake(home, args, slot, prepared["mode"])
    frames = Path(prepared["frames"])
    if frames != capture / "reports/_evidence" / args.day / "frames":
        raise ValueError("capture frame directory differs from the allocated path")
    require_capture_dir(frames)
    request = strict_json(capture_bytes(manifest))
    records = request["records"]
    if not isinstance(records, list) or not records:
        raise ValueError("frame manifest must contain selected records")
    prior_refs = {}
    start = report_window_end(args.day) - timedelta(days=1)
    cutoff = instant(request["cutoff"]) if "cutoff" in request else now
    if cutoff is None or not max(start, launched) <= cutoff <= now:
        raise ValueError("frame cutoff is outside the current report window or launch")
    if any(record["path"].startswith("frames/") for record in records):
        exported = export_visual_evidence(SimpleNamespace(
            day=args.day, launch=args.launch, input=None, output=None,
            pool_input=daily_pool_dir(args.state.parent, args.day),
            launched_at=max(start, launched).isoformat(), cutoff=cutoff.isoformat(),
        ))
        for key in ("board", "board_acquisition", "classes", *OBSERVATIONS):
            exported_frame_times(exported.get(key), cutoff, prior_refs)
    mapping, pending, staged = {}, {}, []
    metadata = {}
    formal = root / "reports/_evidence" / args.day / "frames"
    with TemporaryDirectory(prefix=".stage-frames-", dir=capture) as staging:
        for record in records:
            name = record["path"]
            if name in mapping or name in pending:
                raise ValueError("conflicting frame references")
            if name.startswith("frames/"):
                relative = frame_path(name)
                if name not in prior_refs:
                    raise ValueError(
                        "prior frame is outside the selected visual export"
                    )
                try:
                    raw, proof = read_prior_capture_frame(
                        root, prepared, relative, record, start, prior_refs[name],
                    )
                except (OSError, ValueError, TypeError, KeyError) as error:
                    pending[name] = str(error)
                    continue
                provenance = staged_origin(root, args.day, name, proof)
            else:
                if prepared["mode"] == "frozen_only":
                    raise ValueError("a frozen wake accepts only prior observations")
                capture_frame_name(name)
                source = inbox / name
                raw = capture_bytes(source)
                proof = record
                verify_frame(raw, proof, max(slot, launched), cutoff)
                provenance = {
                    "kind": "fresh", "origin_verified": True,
                    "original_slot": slot.isoformat(), "original_launch": args.launch,
                }
            suffix = Path(name).suffix
            if not re.fullmatch(r"\.[a-zA-Z0-9]{1,12}", suffix):
                raise ValueError("frame filename needs a valid extension")
            filename = f"{capture.name}--{uuid.uuid4().hex}{suffix}"
            reference = f"frames/{filename}"
            if os.path.lexists(formal / filename) or os.path.lexists(frames / filename):
                raise ValueError("frame output name is occupied")
            write_capture_file(Path(staging) / filename, raw)
            mapping[name] = reference
            staged.append({
                "path": reference, "sha256": proof["sha256"],
                "observed_at": proof["observed_at"],
            })
            metadata[filename] = staged[-1] | provenance | {
                "schema_version": 1, "report_date": args.day,
                "capture_slot": slot.isoformat(), "capture_launch": args.launch,
            }
        capture_time(args, slot, prepared["mode"])
        require_capture_wake(home, args, slot, prepared["mode"])
        sidecars = capture / "frame-meta"
        if metadata:
            sidecars.mkdir(mode=0o700, exist_ok=True)
            require_capture_dir(sidecars)
        for path in Path(staging).iterdir():
            # Preserve exclusive creation even if two stage commands overlap.
            output = frames / path.name
            write_capture_file(output, capture_bytes(path))
            try:
                write_capture_sidecar(
                    sidecars / f"{path.name}.meta.json", metadata[path.name],
                )
            except BaseException:
                output.unlink()
                raise
        if metadata:
            sync_capture_directory(frames)
            sync_capture_directory(sidecars)
    return {"records": staged, "mapping": mapping, "pending": pending}


def capture_operation_proof(args, payload, *, result=None):
    if args.action == "checkpoint":
        return {
            "action": "checkpoint", "op": args.op, "scope_key": args.scope_key,
            "step_key": payload.get("step_key"), "reason": payload.get("reason"),
            "duration_seconds": payload.get("duration_seconds", 0),
            "hard_stop": payload.get("hard_stop") is True,
            "observed_at": payload.get("observed_at"),
        }
    if args.action == "reuse" and args.op == "apply":
        identity = {
            "action": "reuse", "op": "apply",
            "observed_at": payload["observed_at"],
            "page_timestamp": payload.get("page_timestamp"),
        }
        if result is not None:
            identity["applied"] = sorted(result.get("applied", ()))
        return identity
    return {
        "action": args.action, "launch": args.launch, "slot": args.slot,
        "observed_at": payload.get("observed_at"),
        "request_sha256": hashlib.sha256(json.dumps(
            payload, ensure_ascii=False, allow_nan=False, sort_keys=True,
        ).encode("utf-8")).hexdigest(),
    }


def verify_interrupted_request(args, operation, *, classes=None):
    evidence = args.state.parent
    unsealed = inspect_unsealed_commit(evidence.parent, evidence, args.day)
    if not unsealed:
        return False
    if classes is not None and unsealed.keys().isdisjoint(classes):
        if args.action == "checkpoint" and args.op == "status":
            return False
        raise DailyJsonCorruptError("daily class JSON is ahead of its watermark")
    def matches(binding):
        proof = binding.get("operation_proof", {})
        if args.action == "reuse" and args.op == "apply":
            return {key: value for key, value in proof.items() if key != "applied"} == (
                operation
            )
        return proof == operation

    if not all(map(matches, unsealed.values())):
        raise DailyJsonCorruptError("interrupted class commit needs its exact request")
    return True


def persist_hourly_state(args, state, before):
    with state_lock(args.state, nofollow=True):
        live = read_json(args.state) if args.state.exists() else {}
        live_slot = instant(live.get("slot"))
        if live_slot is not None and live_slot > instant(args.slot):
            return
        if before != live:
            raise ValueError(
                "hourly state advanced during the commit; retry the request",
            )
        if checkpoint := getattr(args, "checkpoint_write", None):
            store, scope, next_state = checkpoint
            digest = checkpoint_state_digest(store.load(scope))
            if digest != args.checkpoint_transition["before"]:
                raise DailyJsonCorruptError(
                    "checkpoint state changed during the commit",
                )
            store.commit_state(scope, next_state)
        save(args.state, state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--slot", required=True)
    parser.add_argument("--day", required=True)
    parser.add_argument("--launch", required=True)
    parser.add_argument("--reverify-token")
    parser.add_argument("--builtin-calendars", action="store_true")
    parser.add_argument("--op")
    parser.add_argument("--scope-key")
    parser.add_argument("--frozen-only", action="store_true")
    parser.add_argument(
        "action", choices=(
            "status", "probe", "board", "members", "recover", "checkpoint", "reuse",
            "prepare-capture", "stage-frames", "capture-frames", "held", "held-watch",
        ),
    )
    parser.add_argument("input", type=Path, nargs="?")
    args = parser.parse_intermixed_args()
    if args.builtin_calendars and args.action not in ("board", "probe"):
        parser.error("--builtin-calendars is only valid for board or probe")
    slot = instant(args.slot)
    try:
        if args.reverify_token is not None and args.action != "recover":
            raise ValueError("reverify token is only valid for recovery")
        if args.frozen_only and args.action != "prepare-capture":
            raise ValueError("frozen-only mode is only valid for capture preparation")
        if slot is None:
            raise ValueError("visual observation needs a timezone-aware slot")
        report_day = slot.date() + timedelta(days=int(slot.hour >= 16))
        if (
            not valid_date(args.day) or not re.fullmatch(r"[0-9a-f]{32}", args.launch)
            or (args.action != "recover" and (
                slot.minute or slot.second or slot.microsecond
                or report_day.isoformat() != args.day
            ))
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
        if args.action == "status":
            state = read_json(args.state) if args.state.exists() else {}
            blocked = state.get("login_blocked")
            status = {"status": "login_security" if blocked else "ready"}
            if blocked and state.get("login_hard_stop") is True:
                status["hard_stop"] = True
            if blocked and state.get("qr_cleanup_pending") is True:
                status["qr_cleanup_pending"] = True
            print(json.dumps(status))
            return 0
        if args.action == "held-watch":
            if args.input is not None:
                raise ValueError("held watch takes no input file")
            result = read_held_watch(root, args.day, current_time())
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.action in ("prepare-capture", "stage-frames", "capture-frames"):
            try:
                if args.action == "prepare-capture":
                    if args.input is not None:
                        raise ValueError("capture preparation takes no input file")
                    result = prepare_capture(home, root, args, slot)
                else:
                    launched = datetime.fromtimestamp(
                        receipt["created_ms"] / 1000, tz=TAIPEI,
                    )
                    result = (
                        capture_frames(home, root, args, slot, launched)
                        if args.action == "capture-frames" else
                        stage_capture_frames(home, root, args, slot, launched)
                    )
            except KeyError as error:
                raise ValueError(f"capture input is missing {error}") from None
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.action == "checkpoint" and args.op == "status" and args.input is None:
            state = read_json(args.state) if args.state.exists() else {}
            print(json.dumps(checkpoint_command(args, {}, state), ensure_ascii=False))
            return 0
        if args.input is None:
            raise ValueError("visual evidence path is required")
        payload = read_json(args.input)
        if args.action in ("board", "probe"):
            payload = with_builtin_applicability(
                payload, args.day, enabled=args.builtin_calendars,
            )
        observed = instant(payload.get("observed_at"))
        launched_at = datetime.fromtimestamp(receipt["created_ms"] / 1000, tz=TAIPEI)
        if args.action == "recover":
            if not recovery_observation_allowed(observed, launched_at, args.day):
                raise ValueError(
                    "visual recovery is outside the original report day or launch"
                )
        else:
            if not (observed and slot <= observed < slot + timedelta(hours=1)):
                raise ValueError("visual evidence is outside its slot")
            if observed < launched_at:
                raise ValueError("invalid visual evidence timestamp")
        if args.state.resolve() == args.input.resolve():
            raise ValueError("visual input and state paths must differ")
        if args.action == "reuse" and args.op == "plan" and not login_blocker(payload):
            state = read_json(args.state) if args.state.exists() else {}
            print(json.dumps(reuse_command(state, args, payload, observed, launched_at),
                             ensure_ascii=False))
            return 0
        live_write = args.action != "recover" and not login_blocker(payload)
        if args.action == "held" and live_write:
            paused = read_json(args.state) if args.state.exists() else {}
            if not paused.get("login_blocked"):
                result = held_command(
                    home, root, args, slot, launched_at, payload, observed,
                )
                print(json.dumps(result, ensure_ascii=False))
                return 0
            authorize_live_capture_write(home, root, args, slot, observed)
            print(json.dumps({"status": "login_security",
                              "hard_stop": paused.get("login_hard_stop", False)}))
            return 0
        if live_write:
            authorize_live_capture_write(home, root, args, slot, observed)
            persisted = read_json(args.state) if args.state.exists() else {}
            if not persisted.get("login_blocked"):
                verify_live_frames(root, args, slot, payload, observed)
        operation = capture_operation_proof(args, payload)
        recovery = verify_interrupted_request(args, operation) if live_write else False
        args.capture_authorized = live_write
        args.state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        pool_ref = None
        with ExitStack() as locks:
            probe_state, probe_path = None, None
            if args.action == "recover":
                probe_path, probe_state = read_locked_probe_state(home, locks)
            locks.enter_context(state_lock(args.state, nofollow=True))
            state = read_json(args.state) if args.state.exists() else {}
            if live_write:
                authorize_live_capture_write(home, root, args, slot, observed)
                if not state.get("login_blocked"):
                    verify_live_frames(root, args, slot, payload, observed)
                recovery = verify_interrupted_request(args, operation)
                args.unsealed_commit = recovery
            if args.action == "members":
                # Recovery binds the original request before members are normalized.
                payload = with_crypto_member_codes(payload)
            before = strict_json(json.dumps(state, ensure_ascii=False))
            paused = state.get("login_blocked") or login_blocker(payload)
            verified = False
            if args.action == "probe":
                result = probe_observation(
                    state, args, payload, slot, observed, launched_at,
                )
            elif args.action in ("checkpoint", "reuse") and not paused:
                result = (
                    checkpoint_command(args, payload, state)
                    if args.action == "checkpoint"
                    else reuse_command(state, args, payload, observed, launched_at)
                )
            else:
                candidate = state.get("active", {}).get("candidates", {}).get(
                    payload.get("group")
                ) if args.action == "members" else None
                verified = (
                    args.reverify_token is not None and probe_state is not None
                    and reverify_grant(probe_state, state, args, observed)
                )
                result = apply_observation(
                    state, args, payload, slot, observed,
                    host_reverify_verified=verified,
                )
                if not recovery:
                    pool_ref = archive_visual(
                        args, payload, result, observed, candidate, launched_at, state,
                    )
            status = result.get("status")
            if args.action == "reuse" and status == "login_security":
                result["hard_stop"] = state.get("login_hard_stop", False)
            if args.action == "recover" and state != before:
                save(args.state, state)
            if probe_state is not None and (
                status == "recovered" or (verified and status == "login_security")
            ):
                finish_probe_recovery(
                    probe_path, probe_state, status, verified=verified,
                )
        if args.state.parent.name == "_evidence":
            if args.action == "reuse" and args.op == "apply":
                operation = capture_operation_proof(args, payload, result=result)
            sync_daily_json_from_hourly(
                args, payload, result, state, pool_ref, operation_proof=operation,
            )
        if args.action != "recover":
            persist_hourly_state(args, state, before)
        if (args.action == "members" and status == "complete"
                and args.state.parent.name == "_evidence"):
            evidence = args.state.parent
            document = inspect_daily_json(evidence.parent, evidence, args.day)
            snapshot = document.get("classes", {}).get(payload["group"], {})
            if snapshot.get("status") != "complete":
                result = result | {
                    "status": "class_pending", "gaps": snapshot.get("gaps", []),
                }
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as error:
        print(f"Hourly visual evidence rejected: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
