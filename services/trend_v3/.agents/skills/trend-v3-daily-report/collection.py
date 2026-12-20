"""Offline collection assessment and run-day control. No network or fee authority."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from trend_v3.market_calendars import (  # noqa: E402
    builtin_applicability,
    cash_calendar_market,
    target_dates,
    valid_date,
)
from trend_v3.paper_evidence import (  # noqa: E402
    SIGNALS,
    TEMPERATURES,
    count_reconciled,
    effective_direction,
    parent_class_entry_gap,
    parse_row_signals,
    strength_meets_direction,
)
from trend_v3.paper_public import PAPER_REASONS  # noqa: E402


def load_report(path, *, parse_float=float, raw=None):
    """Reconcile owned recorded events from fixed revision siblings, offline only.

    Standalone/historical projections remain valid inputs. Source strings are
    identifiers, never filesystem paths to open.
    """
    path = Path(path)
    if raw is None:
        raw = path.read_bytes()
    report = json.loads(raw, parse_float=parse_float)
    for direction in ("long", "short"):
        for group in report.get(direction, []):
            for section in ("direct", "searchable", "related"):
                for asset in group.get(section, []):
                    asset.pop("_recorded_own_events", None)
                    asset.pop("_recorded_own_labels", None)
    draft_path = path.with_name("selection-draft.json")
    visual_path = path.with_name("visual-observations.json")
    if (
        path.name != "reader-projection.json"
        or not draft_path.exists()
        or not visual_path.exists()
    ):
        return report
    if any(
        p.resolve().parent != path.resolve().parent for p in (draft_path, visual_path)
    ):
        raise ValueError("own-event source escapes revision directory")
    draft = json.loads(draft_path.read_text(encoding="utf-8"))
    visual_bytes = visual_path.read_bytes()
    visual = json.loads(visual_bytes)
    if not visual.get("stock_details") or not draft.get("field_records"):
        return report
    expected_source = draft.get("sources", {}).get("visual")
    pattern = (
        rf"_evidence/{re.escape(report['date'])}/v[0-9]+/visual-observations\.json"
    )
    if not isinstance(expected_source, str) or not re.fullmatch(
        pattern, expected_source
    ):
        raise ValueError(
            "own-event source is not the standard revision-relative source"
        )
    if (
        draft.get("source_sha256", {}).get("visual")
        != hashlib.sha256(visual_bytes).hexdigest()
    ):
        raise ValueError("own-event source digest mismatch")
    if draft.get("date") != report["date"] or draft.get("board", {}).get(
        "version"
    ) != report.get("board_version"):
        return report
    records = {
        expected_source + f"#stock_details[{i}]": row
        for i, row in enumerate(visual.get("stock_details", []))
    }
    evidence = report.get("collection", {}).get("evidence", {})
    for direction in ("short", "long"):
        for gi, group in enumerate(report.get(direction, [])):
            for section in ("direct", "searchable", "related"):
                for ai, asset in enumerate(group.get(section, [])):
                    prefix = f"/{direction}/{gi}/{section}/{ai}/"
                    target = valid_date(resolve_market_target(
                        report.get("collection", {}).get("targets", {}),
                        asset.get("market"),
                    ))
                    trend_proof = evidence.get(prefix + "trend", {})
                    for item in draft.get("instruments", []):
                        ref = item.get("field_refs", {}).get("labels")
                        owned = draft.get("field_records", {}).get(ref, {})
                        record = records.get(owned.get("source"))
                        if (
                            not record
                            or owned.get("record") != record
                            or record.get("state", "verified") != "verified"
                            or record.get("verified") is False
                        ):
                            continue
                        if not (
                            item.get("id")
                            == asset.get("instrument_id")
                            == record.get("identity")
                            and item.get("code")
                            == asset.get("code")
                            == record.get("code")
                            and item.get("market")
                            == asset.get("market")
                            == record.get("market")
                            and item.get("instrument_type")
                            == asset.get("instrument_type")
                            == record.get("instrument_type")
                            and item.get("data_date")
                            == asset.get("data_date")
                            == record.get("data_date")
                            == target
                            and target
                            and owned.get("version") == report.get("board_version")
                            and field_proof_matches(asset, "trend", trend_proof, target)
                            and trend_proof.get("source") == owned.get("source")
                            and trend_proof.get("version") == owned.get("version")
                            and record.get("temperature") == asset.get("trend")
                        ):
                            continue
                        # Validate names with the same public event vocabulary. Generic
                        # labels, board titles and temperature alone prove no event.
                        from render_report import (
                            LEGACY_EVENT_NAMES,
                            verified_event_names,
                        )

                        names = list(
                            dict.fromkeys(
                                n
                                for n in verified_event_names(record.get("labels", []))
                                if n in LEGACY_EVENT_NAMES
                            )
                        )
                        if not names:
                            continue
                        existing = evidence.get(prefix + "signal_events", {})
                        receipt_bound = field_evidence_matches(
                            dict(asset, signal_events=existing.get("value")),
                            "signal_events",
                            existing,
                            target,
                            ("verified", "withdrawn"),
                        )
                        if (
                            receipt_bound
                            and existing.get("version") == owned.get("version")
                            and (
                                existing.get("state") == "withdrawn"
                                or existing.get("value") != names
                            )
                        ):
                            raise ValueError(
                                "own-event discrepancy: conflicting signal receipt "
                                + prefix
                            )
                        asset["_recorded_own_events"] = names
                        asset["_recorded_own_labels"] = record["labels"]
                        asset["signal_events"] = names
                        evidence[prefix + "signal_events"] = dict(
                            trend_proof, value=names
                        )
    return report



def recorded_instrument_heat(path, report, *, frame_aliases=None):
    """Read display-only official own heat from the retained visual receipt."""
    directory = Path(path).absolute().parent
    if Path(path).name != "reader-projection.json":
        return {}
    draft_path = directory / "selection-draft.json"
    if (
        not draft_path.is_file()
        or not (directory / "observed-candidates.json").is_file()
    ):
        return {}

    from trend_v3.favorite_heat import instrument_key, platform_id
    from trend_v3.paper_authority import private_bytes, strict_json
    from trend_v3.paper_evidence import instant

    def bound_json(draft, key, name):
        if draft.get("sources", {}).get(key) != name:
            return None
        try:
            raw = private_bytes(directory / name)
            if hashlib.sha256(raw).hexdigest() == draft.get("source_sha256", {}).get(
                key
            ):
                return strict_json(raw)
        except (OSError, ValueError):
            pass
        return None

    try:
        draft = strict_json(private_bytes(draft_path))
        scope = (report.get("date"), report.get("revision"), report.get("cutoff"))
        if (
            scope
            != (
                draft.get("report_date", draft.get("date")),
                draft.get("revision"),
                draft.get("cutoff"),
            )
            or (directory.parent.name, directory.name) != scope[:2]
        ):
            return {}
        cutoff = instant(scope[2])
        if cutoff is None or not valid_date(scope[0]):
            return {}
        rows = bound_json(draft, "instrument_heat", "observed-candidates.json")
        bindings = draft.get("instrument_heat_observations")
        if not isinstance(rows, list) or not isinstance(bindings, list):
            return {}
        dates = bound_json(draft, "instrument_heat_dates", "date-fallback.json")
    except (AttributeError, OSError, TypeError, ValueError):
        return {}

    market_days = verified_market_days(report)

    def has_date_proof(row, key, identity, data_day):
        if row.get("date_source") == row.get("detail"):
            return True  # The same retained frame supplies the visible quote date.
        if (
            row.get("date_source") != "date-fallback.json"
            or not isinstance(dates, dict)
            or dates.get("report_date") != scope[0]
        ):
            return False
        confirmed = set()
        for request in dates.get("requests", ()):
            if not isinstance(request, dict):
                continue
            stamp = instant(request.get("receipt", {}).get("received_at"))
            sent = instant(request.get("sent_at"))
            if (
                request.get("endpoint") != "getTickerSnapshot"
                or request.get("status") != "received"
                or request.get("receipt", {}).get("http_status") != 200
                or stamp is None
                or sent is None
                or not sent <= stamp <= cutoff
            ):
                continue
            for fact in request.get("rows", ()):
                if not isinstance(fact, dict):
                    continue
                subject = {
                    "code": fact.get("tickerSymbol"),
                    "market": fact.get("asset"),
                    "instrument_type": key[1],
                    "tmId": fact.get("tmId"),
                }
                if instrument_key(subject) == key and platform_id(subject) == identity:
                    confirmed.add(fact.get("asOfDate"))
        return confirmed == {data_day}

    values = {}
    for binding in bindings:
        if not isinstance(binding, dict):
            continue
        i = binding.get("record")
        observed = instant(binding.get("observed_at"))
        if (
            type(i) is not int
            or not 0 <= i < len(rows)
            or not isinstance(rows[i], dict)
            or observed is None
            or observed > cutoff
        ):
            continue
        row = rows[i]
        if any(
            row.get(field, expected) != expected
            for field, expected in zip(
                ("report_date", "revision", "cutoff"), scope, strict=True
            )
        ):
            continue
        if "observed_at" in row and instant(row["observed_at"]) != observed:
            continue
        key, identity = instrument_key(row), platform_id(row)
        data_day = valid_date(row.get("data_date"))
        score, frame = row.get("display_market_relative"), row.get("detail")
        if (
            not key
            or not identity
            or not data_day
            or market_days.get(key[0]) != data_day
            or row.get("state") != "verified"
            or row.get("verified") is False
            or type(score) is not int
            or not 0 <= score <= 100
            or not isinstance(frame, str)
            or not re.fullmatch(r"frames/[A-Za-z0-9][A-Za-z0-9._-]*", frame)
        ):
            continue
        try:
            raw = private_bytes(
                directory.parent / (frame_aliases or {}).get(frame, frame)
            )
            if hashlib.sha256(raw).hexdigest() != binding.get("detail_sha256"):
                continue
            if not has_date_proof(row, key, identity, data_day):
                continue
        except (AttributeError, OSError, TypeError, ValueError):
            continue
        values.setdefault((key, identity, data_day), set()).add(score)
    return {
        key: str(next(iter(scores))) if len(scores) == 1 else "待核"
        for key, scores in values.items()
    }


LOOKUP_LABELS = {"miss": "查不到", "pending": "待核"}


def platform_id(asset):
    value = asset.get("instrument_id")
    if value is None or value == "":
        return None
    if type(value) is int and value >= 0:
        return str(value)
    if isinstance(value, str):
        return value.strip() or None
    raise ValueError("Instrument ID must be text or a nonnegative integer")


def instrument_scope(asset):
    # Currency is an additional boundary when supplied, never inferred.
    values = (asset.get("market"), asset.get("instrument_type"))
    if not all(isinstance(value, str) and value.strip() for value in values):
        return None
    currency = asset.get("currency")
    if currency is not None and not isinstance(currency, str):
        raise ValueError("Instrument currency must be text")
    return (*values, currency or None)


def instrument_identity(asset, ids_by_code):
    # A code-only alias can use a single established ID in this exact scope.
    # Multiple contradictory IDs never make the alias identify either one.
    scope = instrument_scope(asset)
    if scope is None:
        return None
    identifier = platform_id(asset)
    code = asset.get("code")
    if identifier is None and isinstance(code, str) and code.strip():
        ids = ids_by_code.get((*scope, code), set())
        if len(ids) == 1:
            identifier = next(iter(ids))
        else:
            return (*scope, "code", code)
    return (*scope, "instrument_id", identifier) if identifier is not None else None


def reconcile_lookup(preferred, aliases):
    # Winner selection uses the original rows. Only the exact-identity match
    # fact can aggregate here; quotes require the separate strength-only opt-in.
    # Events and eligibility never transfer.
    evidence = [
        row
        for row in aliases
        if row.get("platform_match_verified") is True
        or row.get("lookup") in LOOKUP_LABELS
    ]
    if not evidence:
        return preferred
    has_match = any(row.get("platform_match_verified") is True for row in evidence)
    scopes = set()
    for row in evidence:
        scope = row.get("lookup_scope")
        if scope is not None and (not isinstance(scope, str) or not scope.strip()):
            raise ValueError("Lookup scope must be nonempty text")
        scopes.add(scope)
    conflict = len(scopes) > 1 or (
        has_match and any(row.get("lookup") == "miss" for row in evidence)
    )
    same_scope_miss = (
        preferred.get("lookup") == "pending"
        and None not in scopes
        and any(row.get("lookup") == "miss" for row in evidence)
    )
    if not has_match and not conflict and not same_scope_miss:
        return preferred
    reconciled = dict(preferred)
    reconciled["platform_match_verified"] = has_match and not conflict
    if conflict:
        if "_signal_pending" in reconciled:
            reconciled["_signal_pending"] = True
        reconciled["lookup"] = "pending"
        reconciled["reason"] = "平台匹配证据冲突或适用范围待核。"
    elif same_scope_miss and not has_match:
        # A pending query does not invalidate a completed negative in the same
        # explicit scope. Keep winner identity/classification, never donor facts.
        reconciled["lookup"] = "miss"
        reconciled.pop("reason", None)
    elif preferred.get("lookup") == "pending":
        # Removing a pending lookup must not unmask its old quote/event payload
        # or activate an old watch flag. Identity success proves no market data.
        for field in (
            "lookup",
            "trend",
            "strength",
            "local_strength",
            "signal",
            "strength_reason",
            "local_strength_reason",
        ):
            reconciled.pop(field, None)
        reconciled["signal_events"] = []
        if "_signal_pending" in reconciled:
            reconciled["_signal_pending"] = True
        reconciled["watch_eligible"] = False
        reconciled["reason"] = "平台身份已核实，行情字段待核。"
    return reconciled


def instrument_aliases(group):
    candidates = []
    for field in ("direct", "searchable", "related"):
        assets = group.get(field, [])
        if not isinstance(assets, list):
            raise ValueError("Asset lists must be arrays")
        candidates.extend(assets)
    ids_by_code = {}
    for asset in candidates:
        scope = instrument_scope(asset)
        identifier = platform_id(asset)
        code = asset.get("code")
        if scope is not None and identifier is not None and isinstance(code, str):
            ids_by_code.setdefault((*scope, code), set()).add(identifier)
    aliases_by_identity = {}
    for asset in candidates:
        identity = instrument_identity(asset, ids_by_code)
        if identity is not None:
            aliases_by_identity.setdefault(identity, []).append(asset)
    return candidates, ids_by_code, aliases_by_identity


DATE_FORMAT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
STRENGTH_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")


def strength_value(value):
    """Keep source precision while validating the 0–100 comparison scale."""
    raw = str(value)
    if raw.endswith(" / 100"):
        raw = raw[:-6]
    try:
        if STRENGTH_NUMBER.fullmatch(raw) and Decimal(raw) <= 100:
            return raw
    except InvalidOperation:
        pass
    return None


def strength_inputs(asset):
    """Normalize field provenance before deciding presence or invalidation."""
    fields = {key: asset[key] for key in ("strength", "local_strength") if key in asset}
    legacy = fields.get("strength")
    if isinstance(legacy, str) and legacy.startswith("同品种 "):
        # Peer-only text supplies no global claim, including no withdrawal.
        # Explicit local null still wins over the legacy local value.
        fields.pop("strength")
        fields.setdefault("local_strength", legacy.removeprefix("同品种 "))
    return fields


def strength_fields(asset):
    fields = strength_inputs(asset)
    return (
        strength_value(fields.get("strength")),
        strength_value(fields.get("local_strength")),
    )


WATCH_STRENGTH_REASON = "标的强度未核实或未达到入选门槛。"
INVALID_STRENGTH_REASON = "该强度证据已失效或存在冲突，待核。"


def gate_watch_strength(card, direction, *, require_local=False):
    global_score, local_score = strength_fields(card)
    require_local = (
        require_local or card.get("_local_strength_present") is True
        or "local_strength" in strength_inputs(card)
    )
    score = local_score if local_score is not None or require_local else global_score
    local_invalid = (
        card.get("_local_strength_invalidated") is True
        or "local_strength" in (card.get("_strength_withdrawals") or {})
    )
    if local_invalid or not strength_meets_direction(score, direction):
        card["watch_eligible"] = False
        card.setdefault("reason", WATCH_STRENGTH_REASON)
    elif card.get("reason") == WATCH_STRENGTH_REASON:
        card.pop("reason")


def strength_scope(value):
    if not isinstance(value, dict):
        return None
    version = value.get("version")
    if not isinstance(version, str) or not version.strip():
        return None
    try:
        day = report_date(value.get("data_date"))
    except (TypeError, ValueError):
        return None
    return day, version


def strength_candidate_withdrawn(candidate, field, aliases):
    scope = strength_scope(candidate.get("_strength_field_scopes", {}).get(field))
    if scope is None:
        return False
    return any(
        platform_id(row) == platform_id(candidate)
        and instrument_scope(row) == instrument_scope(candidate)
        and row.get("lookup") is None
        and strength_scope(row.get("_strength_withdrawals", {}).get(field)) == scope
        for row in aliases
    )


def reconcile_strengths(preferred, reconciled, aliases):
    """Opt-in, field-only bridge for independently verified split projections."""
    # Explicit, validated current null withdrawals are field-local. They must
    # survive duplicate selection even without the optional split-field opt-in.
    withdrawn = {
        field
        for field in preferred.get("_strength_field_scopes", {})
        if strength_candidate_withdrawn(preferred, field, aliases)
    }
    if withdrawn:
        preferred = {**preferred, **{field: None for field in withdrawn}}
        reconciled = {**reconciled, **{field: None for field in withdrawn}}
        if "local_strength" in withdrawn:
            reconciled["_local_strength_invalidated"] = True
            reconciled["local_strength_reason"] = INVALID_STRENGTH_REASON
    scope = strength_scope(preferred.get("strength_scope"))
    identifier = platform_id(preferred)
    identity_scope = instrument_scope(preferred)
    # Identity resolution alone must never revive pending/hidden market data.
    if (
        scope is None
        or identifier is None
        or identity_scope is None
        or preferred.get("lookup") is not None
        or reconciled.get("lookup") is not None
    ):
        return reconciled
    result = dict(reconciled)
    preferred_inputs = strength_inputs(preferred)
    own_evidence = preferred.get("strength_evidence", {})
    if not isinstance(own_evidence, dict):
        own_evidence = {}
    for field, current in zip(
        ("strength", "local_strength"), strength_fields(preferred), strict=True
    ):
        values = [current] if current is not None else []
        # Omission can be supplemented. An explicit null/invalid value cannot.
        invalidated = field in preferred_inputs and current is None
        if field in own_evidence:
            proof = own_evidence[field]
            invalidated |= (
                strength_scope(proof) != scope or proof.get("state") != "verified"
            )
        for row in aliases:
            if (
                row is preferred
                or row.get("lookup") is not None
                or row.get("platform_match_verified") is not True
                or platform_id(row) != identifier
                or instrument_scope(row) != identity_scope
            ):
                continue
            withdrawal = row.get("_strength_withdrawals", {}).get(field)
            if strength_scope(withdrawal) == scope:
                invalidated = True
                continue
            evidence = row.get("strength_evidence", {})
            proof = evidence.get(field) if isinstance(evidence, dict) else None
            if strength_scope(proof) != scope:
                continue
            row_inputs = strength_inputs(row)
            if proof.get("state") == "withdrawn":
                invalidated = True
            elif proof.get("state") == "verified" and field in row_inputs:
                value = strength_value(row_inputs[field])
                if value is None or strength_candidate_withdrawn(row, field, aliases):
                    invalidated = True
                else:
                    values.append(value)
        if invalidated or len({Decimal(value) for value in values}) > 1:
            result[field] = None
            result[field + "_reason"] = INVALID_STRENGTH_REASON
            if field == "local_strength":
                result["_local_strength_invalidated"] = True
        elif values:
            # Equal values are compatible; preserve preferred precision, otherwise
            # choose the longest source representation independently of row order.
            result[field] = current or max(
                values, key=lambda value: (len(value), value)
            )
            result.pop(field + "_reason", None)
            if field == "local_strength":
                result.pop("_local_strength_invalidated", None)
    return result


def report_date(value):
    if not isinstance(value, str) or not DATE_FORMAT.fullmatch(value):
        raise ValueError("Report and board dates must use YYYY-MM-DD")
    return date.fromisoformat(value)


def reconciled_instruments(group):
    candidates, ids_by_code, aliases_by_identity = instrument_aliases(group)
    source_paths = {}
    for section in ("direct", "searchable", "related"):
        for index, asset in enumerate(group.get(section, [])):
            source_paths.setdefault(id(asset), []).append(f"{section}/{index}")
    sections = [[], [], []]
    seen = set()
    # Resolve strongest verified classification before removing duplicates.
    # Keep selected-row facts and eligibility. Only explicitly verified strength
    # fields may cross rows below; never infer membership from list position.
    for priority in range(3):
        for asset in candidates:
            category = (
                0
                if asset.get("direct_verified") is True
                else 1
                if asset.get("platform_match_verified") is True
                else 2
            )
            if category != priority:
                continue
            identity = instrument_identity(asset, ids_by_code)
            if identity is not None:
                if identity in seen:
                    continue
                seen.add(identity)
            aliases = aliases_by_identity.get(identity, [asset])
            reconciled = reconcile_lookup(asset, aliases)
            reconciled = reconcile_strengths(asset, reconciled, aliases)
            reconciled = dict(reconciled)
            direction = asset.get("_watch_strength_direction")
            if direction:
                base_eligible = asset.get(
                    "_watch_eligible_before_strength", reconciled.get("watch_eligible"),
                )
                reconciled["watch_eligible"] = (
                    base_eligible is True and reconciled.get("lookup") is None
                )
                if reconciled["watch_eligible"]:
                    original_local = strength_fields(asset)[1]
                    gate_watch_strength(
                        reconciled, direction, require_local=original_local is not None,
                    )
            reconciled["_source_paths"] = list(
                dict.fromkeys(
                    path for alias in aliases for path in source_paths[id(alias)]
                )
            )
            final_category = (
                0
                if reconciled.get("direct_verified") is True
                else 1
                if reconciled.get("platform_match_verified") is True
                else 2
            )
            sections[final_category].append(reconciled)
    return sections


def evidence_for(evidence, path):
    value = evidence.get(path) if isinstance(evidence, dict) else None
    return value if isinstance(value, dict) else {}


def field_evidence_matches(asset, field, proof, target, states=("verified",)):
    identifier = asset.get("instrument_id")
    known_id = (type(identifier) is int and identifier >= 0) or (
        isinstance(identifier, str) and bool(identifier.strip())
    )
    return (
        known_id
        and bool(target)
        and all(
            isinstance(asset.get(key), str) and asset[key].strip()
            for key in ("market", "instrument_type")
        )
        and proof.get("state") in states
        and valid_date(proof.get("data_date")) == target
        and proof.get("value") == asset.get(field)
        and proof.get("identity") == identifier
        and proof.get("market") == asset.get("market")
        and proof.get("instrument_type") == asset.get("instrument_type")
        and all(
            isinstance(proof.get(key), str) and proof[key].strip()
            for key in ("source", "version")
        )
    )


def lookup_scope_matches(asset, proof):
    """Bind a negative receipt independently to the row's declared scope."""
    scope = asset.get("lookup_scope")
    if scope is None:
        # Preserve the scope-less receipt contract, not a partial explicit bind.
        return "lookup_scope" not in proof
    if not isinstance(scope, str) or not scope.strip():
        return False
    if "lookup_scope" in proof and proof["lookup_scope"] != scope:
        return False
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}/[^/]+", scope):
        # Only this complete date/version form has defined component semantics.
        # Even an equal explicit scope cannot override contradictory fields.
        return scope == f"{proof.get('data_date')}/{proof.get('version')}"
    # Opaque cutoffs/catalog IDs cannot be reconstructed from the row or a
    # version substring; the receipt must independently record the exact scope.
    return proof.get("lookup_scope") == scope


def field_proof_matches(asset, field, proof, target):
    value = asset.get(field)
    valid_value = value is not None
    if field in ("strength", "local_strength"):
        raw = str(value).removesuffix(" / 100")
        valid_value = bool(
            re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", raw)
        )
        if valid_value:
            valid_value = Decimal(raw) <= 100
    elif field == "lookup":
        valid_value = value == "miss" and lookup_scope_matches(asset, proof)
    elif field == "trend":
        valid_value = (
            isinstance(value, str)
            and bool(value.strip())
            and value.casefold() not in ("unknown", "pending", "待核")
        )
    elif field == "signal_events":
        valid_value = isinstance(value, list) and all(
            isinstance(name, str)
            and bool(name.strip())
            and name.casefold() not in ("unknown", "pending", "待核")
            for name in value
        )
    return valid_value and field_evidence_matches(asset, field, proof, target)


def fact_evidence_matches(value, proof, target, identity, item, market, actual):
    """Match one frozen obligation to its original value and source evidence."""
    return bool(
        target
        and identity
        and value is not None
        and item.get("target_date") == target
        and item.get("market") == market
        and proof.get("state") == "verified"
        and valid_date(proof.get("data_date")) == target
        and actual == target
        and proof.get("identity") == identity
        and proof.get("value") == value
        and proof.get("source")
        and proof.get("version")
    )


def coverage_members_match(group):
    """Coverage describes the exact current list, including every identity."""
    members = [
        asset.get("instrument_id")
        for section in ("direct", "searchable", "related")
        for asset in group.get(section, [])
    ]
    coverage = group.get("coverage") or {}
    return (
        coverage.get("state") == "complete"
        and coverage.get("instrument_ids") == members
        and all(members)
    )


def family_calendar_entries(mapping, market):
    if not isinstance(mapping, dict) or not board_text(market):
        return {}
    family = cash_calendar_market(market)
    if family == "BOARD":
        return {market: mapping[market]} if market in mapping else {}
    return {
        label: value for label, value in mapping.items()
        if board_text(label) and cash_calendar_market(label) == family
    }


def resolve_market_target(targets, market, *, default=None):
    matches = family_calendar_entries(targets, market)
    if not matches:
        return default
    first, *rest = matches.values()
    return first if all(value == first for value in rest) else None


def coherent_undercovered_calendar(report_day, basis, market, proof):
    if not isinstance(proof, dict):
        return False
    through = valid_date(proof.get("covered_through"))
    sessions = proof.get("sessions", [])
    return (
        proof.get("state") == "verified"
        and proof.get("kind") == "equity"
        and proof.get("report_date") == report_day
        and proof.get("basis_date") == basis
        and board_text(proof.get("source"))
        and through is not None and through < basis
        and isinstance(sessions, list)
        and all(valid_date(value) == value and isinstance(value, str)
                and value <= through for value in sessions)
        and target_dates(report_day, {market: proof}).get(market) is None
    )


def resolve_card_target(report_day, basis, targets, target_proofs, market):
    matches = family_calendar_entries(targets, market)
    proofs = {
        label: proof for label, proof in family_calendar_entries(
            target_proofs, market,
        ).items() if proof is not None
    }
    raw_target = next(iter(matches.values()), None)
    target = valid_date(raw_target)
    if (
        any(value != raw_target for value in matches.values())
        or (raw_target is not None and (target is None or target > basis))
    ):
        return None, None, True
    if target is None:
        contradictory = not all(
            coherent_undercovered_calendar(report_day, basis, label, proof)
            for label, proof in proofs.items()
        )
        return None, None, contradictory
    if not proofs:
        return target, None, False
    try:
        validate_targets(report_day, {
            "targets": dict.fromkeys(proofs, target), "target_evidence": proofs,
        }, require_proof=proofs)
    except ValueError:
        return None, None, True
    return target, target, False


def verified_inverse_etf_card(group, asset, direction):
    kind = asset.get("instrument_type")
    coverage = group.get("subpool_coverage")
    if not (
        direction == "short" and isinstance(kind, str) and kind.lower() == "etf"
        and (
            asset.get("inverse_proxy") is True
            or asset.get("proxy_mode") == "inverse_long"
        )
        and isinstance(coverage, dict)
        and ("members" in group or "inverse_subpools" in group)
    ):
        return False
    hits = coverage.get("inverse_proxy_hits")
    required = coverage.get("required_subpools")
    fields = ("code", "market", "instrument_id")
    if not (
        isinstance(hits, list) and isinstance(required, list) and required
        and all(isinstance(name, str) and name.strip() for name in required)
        and all(asset.get(field) for field in fields)
    ):
        return False
    if "inverse_subpools" in group:
        declared = group["inverse_subpools"]
        if not isinstance(declared, list):
            return False
        required = [name for name in required if name in declared]
    if "members" in group:
        if not isinstance(members := group["members"], list):
            return False
        required = [
            name for name in required
            if (rows := [row for row in members if (
                isinstance(row, dict) and row.get("name") == name
            )]) and all(
                row.get("instrument_type") == "etf_group"
                and row.get("inverse_proxy") is True
                and row.get("removed") is not True
                and row.get("withdrawn") is not True
                for row in rows
            )
        ]
    return any(
        isinstance(hit, dict) and hit.get("proxy_mode") == "inverse_long"
        and (subpool := hit.get("subpool")) in required
        and subpool == asset.get("subpool", subpool)
        and hit.get("data_date") == asset.get("data_date")
        and isinstance(hit.get("instrument_type"), str)
        and hit["instrument_type"].lower() == "etf"
        and hit.get("removed") is not True and hit.get("withdrawn") is not True
        and hit.get("hit") is True and hit.get("applicable") is not False
        and all(hit.get(key) == asset[key] for key in fields)
        for hit in hits
    )


def dated_projection(report):
    result = deepcopy(report)
    collection = report.get("collection") or {}
    evidence_bearing = "collection" in report
    threshold_mode = report.get("selection_mode") == "threshold-v1"
    gate_parent = evidence_bearing and threshold_mode
    basis = (report_date(report["date"]) - timedelta(days=1)).isoformat()
    targets = collection.get("targets")
    targets = targets if isinstance(targets, dict) else {}
    target_proofs = collection.get("target_evidence")
    target_proofs = target_proofs if isinstance(target_proofs, dict) else {}
    obligations = {
        item.get("path"): item for item in collection.get("worklist", [])
        if isinstance(item, dict)
    }
    board_target = valid_date(resolve_market_target(targets, "BOARD"))
    try:
        validate_targets(report["date"], {
            "targets": {"BOARD": board_target},
            "target_evidence": target_proofs,
        })
    except ValueError:
        board_target = None
    pending = []
    for direction in ("short", "long"):
        for gi, group in enumerate(result.get(direction, [])):
            group["_date_note"] = "大类数据日期 " + (
                valid_date(group.get("data_date")) or "待核"
            )
            coverage_path = f"/{direction}/{gi}/coverage"
            coverage_proof = evidence_for(collection.get("evidence", {}), coverage_path)
            group["_coverage_pending"] = evidence_bearing and not (
                coverage_members_match(group)
                and valid_date(group.get("data_date")) == board_target
                and fact_evidence_matches(
                    group.get("coverage"), coverage_proof, board_target,
                    group.get("name"), obligations.get(coverage_path, {}),
                    "BOARD", valid_date(coverage_proof.get("data_date")),
                )
            )
            for section in ("direct", "searchable", "related"):
                for ai, asset in enumerate(group.get(section, [])):
                    # These annotations are derived anew from this report's proofs.
                    asset.pop("_strength_field_scopes", None)
                    asset.pop("_strength_withdrawals", None)
                    asset.pop("_watch_strength_direction", None)
                    asset.pop("_watch_eligible_before_strength", None)
                    asset.pop("_local_strength_invalidated", None)
                    asset.pop("_card_current", None)
                    prefix = f"/{direction}/{gi}/{section}/{ai}"
                    proofs = collection.get("evidence", {})
                    asset["_local_strength_present"] = (
                        "local_strength" in strength_inputs(asset)
                        or (
                            isinstance(proofs, dict)
                            and f"{prefix}/local_strength" in proofs
                        )
                    )
                    actual = valid_date(asset.get("data_date"))
                    market = asset.get("market")
                    target, display_target, target_contradictory = resolve_card_target(
                        report["date"], basis, targets, target_proofs, market,
                    )
                    card_current = bool(actual and target and actual == target)
                    asset["_card_current"] = card_current
                    card_retainable = bool(
                        evidence_bearing
                        and not card_current
                        and not target_contradictory
                        and actual
                        and actual <= basis
                        and (target is None or actual < target)
                    )
                    asset["_freshness"] = (
                        "fresh" if actual and display_target == actual else "waiting"
                    )
                    asset["_freshness_label"] = (
                        "本期最新" if asset["_freshness"] == "fresh"
                        else f"待更新 · 等 {display_target}"
                        if actual and display_target and actual < display_target
                        else "日期待核"
                    )
                    asset["_date_note"] = "行情截至 " + (actual or "待核")
                    if evidence_bearing and not card_current:
                        asset["reason"] = "行情日期不适用或待核，不作当期比较。"
                    if not evidence_bearing and (
                        (asset.get("data_date") is not None and not actual)
                        or (actual and target and actual > target)
                    ):
                        for field in ("trend", "strength", "local_strength", "signal"):
                            asset[field] = None
                        asset["signal_events"] = []
                        asset["watch_eligible"] = False
                        asset["reason"] = "行情日期无效或晚于目标日，行情待核。"
                    lookup_proof = evidence_for(proofs, prefix + "/lookup")
                    if asset.get("lookup") == "miss" and evidence_bearing:
                        if (
                            not field_proof_matches(
                                asset, "lookup", lookup_proof, target
                            )
                            or lookup_proof.get("full_lookup") is not True
                        ):
                            asset["lookup"] = "pending"
                            asset["reason"] = "完整查询证据或适用范围待核。"
                    fields_current = True
                    for field, label in (
                        ("trend", "趋势"),
                        ("strength", "全局强度"),
                        ("local_strength", "同品种强度"),
                        ("signal_events", "特殊信号"),
                    ):
                        field_path = prefix + "/" + field
                        proof = evidence_for(proofs, field_path)
                        field_day = valid_date(proof.get("data_date"))
                        field_verified = field in asset and field_proof_matches(
                            asset, field, proof, target
                        )
                        retained_verified = (
                            card_retainable
                            and field in asset
                            and field_proof_matches(asset, field, proof, actual)
                        )
                        display_verified = (
                            (card_current and field_verified) or retained_verified
                        )
                        if evidence_bearing and field == "signal_events":
                            # Retain the original verdict before masking to [].
                            # A missing/mismatched signal is not verified absence.
                            asset["_signal_pending"] = not display_verified
                        scope_target = (
                            target
                            if card_current
                            else (actual if card_retainable else None)
                        )
                        current_strength_scope = (
                            field in ("strength", "local_strength")
                            and scope_target is not None
                            and field_evidence_matches(
                                asset,
                                field,
                                proof,
                                scope_target,
                                states=("verified", "withdrawn"),
                            )
                        )
                        if evidence_bearing and current_strength_scope:
                            asset.setdefault("_strength_field_scopes", {})[field] = {
                                "data_date": proof["data_date"],
                                "version": proof["version"],
                            }
                            if (
                                proof["state"] == "withdrawn"
                                and asset.get(field) is None
                            ):
                                asset.setdefault("_strength_withdrawals", {})[field] = {
                                    "data_date": proof["data_date"],
                                    "version": proof["version"],
                                }
                        if (
                            evidence_bearing and not card_current
                        ) or not field_verified:
                            supplied = field in asset or bool(proof)
                            missing_strength = (
                                field in ("strength", "local_strength")
                                and asset.get(field) is None
                                and (
                                    not proof
                                    or field_evidence_matches(
                                        asset,
                                        field,
                                        proof,
                                        target,
                                        states=("verified", "withdrawn"),
                                    )
                                )
                            )
                            missing_trend = (
                                field == "trend"
                                and asset.get(field) is None
                                and (
                                    not isinstance(proofs, dict)
                                    or field_path not in proofs
                                    or field_evidence_matches(
                                        asset, field, proof, target,
                                        states=("verified", "withdrawn"),
                                    )
                                )
                            )
                            if field == "signal_events" or (
                                field == "trend" and not missing_trend
                            ) or (
                                supplied and not (missing_strength or missing_trend)
                            ):
                                fields_current = False
                            if evidence_bearing and not display_verified:
                                # Filter each source before identity dedup/ranking.
                                # Explicit invalid input remains a withdrawal; mere
                                # omission can still use a verified split-field donor.
                                if (
                                    supplied
                                    or field == "signal_events"
                                    or not card_current
                                ):
                                    asset[field] = (
                                        [] if field == "signal_events" else None
                                    )
                                if field in ("strength", "local_strength"):
                                    split = asset.get("strength_evidence")
                                    if isinstance(split, dict):
                                        split.pop(field, None)
                            if missing_trend:
                                continue
                            pending.append(
                                f"{asset['code']} {field}：目标 {target or '待核'}，"
                                f"实际 {field_day or actual or '待核'}"
                            )
                    if not evidence_bearing:
                        asset.pop("_signal_pending", None)
                    if not fields_current:
                        asset["watch_eligible"] = False
                    if not actual or not target or actual != target:
                        asset["watch_eligible"] = False
                        if actual and target and actual < target:
                            asset["_date_note"] += "（历史数据）"
                        pending.append(
                            f"{asset['code']}：目标 {target or '待核'}，"
                            f"实际 {actual or '待核'}"
                        )
                    if gate_parent and (gap := parent_class_entry_gap(report, {
                        "group": group.get("name"), "direction": direction,
                        "market": market, "target_day": target or actual,
                    })):
                        asset["watch_eligible"] = False
                        asset.setdefault("reason", PAPER_REASONS[gap])
                    if threshold_mode:
                        effective = effective_direction(
                            direction, inverse=verified_inverse_etf_card(
                                group, asset, direction,
                            ),
                        )
                        opening_label = SIGNALS[effective][2]
                        if opening_label not in (asset.get("signal_events") or ()):
                            asset["watch_eligible"] = False
                        asset["_watch_strength_direction"] = effective
                        asset["_watch_eligible_before_strength"] = (
                            asset.get("watch_eligible") is True
                            and asset.get("lookup") is None
                        )
                        gate_watch_strength(asset, effective)
    # Annotate only the final identity/date/lookup-safe direct projection.
    planned = report_signal_plan(report) if "signal_search" in report else None
    for direction in ("long", "short"):
        for group in result.get(direction, []):
            matches = [
                g
                for g in (planned or {}).get("groups", [])
                if g["name"] == group.get("name") and g["direction"] == direction
            ]
            hits = [h for g in matches for h in g["hits"]]
            group.pop("_signal_coverage_pending", None)
            group.pop("_missing_signal_hits", None)
            if report.get("selection_mode") == "threshold-v1":
                group["_signal_coverage_pending"] = (
                    not planned
                    or planned.get("pending_scope", False)
                    or not matches
                    or any(g["gaps"] for g in matches)
                )
                cutoff = report.get("cutoff")
                group["_date_note"] += "；截至 " + (
                    cutoff if observed_by(cutoff, cutoff) else "待核"
                )
            for section in ("direct", "searchable", "related"):
                for asset in group.get(section, []):
                    asset.pop("signal_sources", None)
            final_direct = reconciled_instruments(group)[0]
            safe = {search_identity(a) for a in final_direct if not a.get("lookup")}
            present = {
                search_identity(a)
                for a in final_direct
                if a.get("direct_verified") is True
            }
            group["_missing_signal_hits"] = any(
                search_identity(h) not in present for h in hits
            )
            for section in ("direct", "searchable", "related"):
                for asset in group.get(section, []):
                    identity = search_identity(asset)
                    if asset.get("direct_verified") is not True or identity not in safe:
                        continue
                    expected = resolve_market_target(targets, asset.get("market"))
                    if (
                        expected is None
                        and not evidence_bearing
                        and "signal_search" in report
                    ):
                        expected = member_day(report["signal_search"], asset)
                    for hit in hits:
                        if (
                            identity == search_identity(hit)
                            and valid_date(asset.get("data_date"))
                            == valid_date(expected)
                            and valid_date(expected) is not None
                            and all(
                                source["data_date"] == expected
                                for source in hit["signal_sources"]
                            )
                        ):
                            asset["signal_sources"] = hit["signal_sources"]
    return result, pending


def required_facts(report):
    """Enumerate visible obligations; the supplied missing list is never authority."""
    yield "/board_date", "榜图", "BOARD", "board", report.get("board_date")
    yield "/board_version", "榜图版次", "BOARD", "board", report.get("board_version")
    for direction in ("short", "long"):
        for gi, group in enumerate(report.get(direction, [])):
            prefix = f"/{direction}/{gi}"
            for field in ("board_strength", "coverage"):
                yield (
                    prefix + "/" + field,
                    group["name"] + " " + field,
                    "BOARD",
                    group["name"],
                    group.get(field),
                )
            for section in ("direct", "searchable", "related"):
                for ai, asset in enumerate(group.get(section, [])):
                    fields = (
                        ("lookup",)
                        if asset.get("lookup")
                        else ("trend", "strength", "local_strength", "signal_events")
                    )
                    for field in fields:
                        yield (
                            prefix + f"/{section}/{ai}/" + field,
                            asset["code"] + " " + field,
                            asset.get("market"),
                            asset.get("instrument_id"),
                            asset.get(field),
                        )


def confirmation_time(value):
    try:
        parsed = datetime.fromisoformat(value)
        return value if parsed.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def verified_final_miss(report, asset, prefix):
    """Only an applicable full negative can exempt final market fields."""
    if asset.get("lookup") != "miss":
        return False
    collection = report.get("collection") or {}
    target = valid_date(resolve_market_target(
        collection.get("targets", {}), asset.get("market"),
    ))
    for source in asset["_source_paths"]:
        proof = evidence_for(collection.get("evidence"), prefix + source + "/lookup")
        if proof.get("full_lookup") is True and field_proof_matches(
            asset, "lookup", proof, target
        ):
            return True
    return False


def pending_final_fields(report):
    """Assess the actual sanitized, deduplicated lookup/strength card result."""
    projected, _ = dated_projection(report)
    result = []
    for direction in ("short", "long"):
        for gi, group in enumerate(projected.get(direction, [])):
            prefix = f"/{direction}/{gi}/"
            for section in reconciled_instruments(group):
                for asset in section:
                    if verified_final_miss(report, asset, prefix):
                        continue
                    if asset.get("lookup") is not None:
                        fields = ("lookup",)
                    else:
                        fields = [
                            field
                            for field, value in zip(
                                ("strength", "local_strength"),
                                strength_fields(asset),
                                strict=True,
                            )
                            if value is None
                        ]
                    for field in fields:
                        for source in asset["_source_paths"]:
                            result.append(
                                {
                                    "path": prefix + source + "/" + field,
                                    "field": field,
                                    "market": asset.get("market"),
                                    "code": asset["code"],
                                }
                            )
    return result


def threshold_groups(report):
    """Expected classes derive from a separately retained complete parent board."""
    parent = report.get("collection", {}).get("parent_board") or {}
    groups = parent.get("groups", [])
    if (
        not isinstance(groups, list)
        or not groups
        or parent.get("row_count") != len(groups)
        or parent.get("complete") is not True
        or not retained_scope(
            parent,
            {
                "data_date": report.get("board_date"),
                "version": report.get("board_version"),
            },
            report.get("cutoff"),
        )
        or len({g.get("name") for g in groups}) != len(groups)
        or any(
            not g.get("name") or strength_value(g.get("strength")) is None
            for g in groups
        )
    ):
        raise ValueError("Independent complete parent board pending")
    result = {}
    for direction in ("long", "short"):
        ordered = sorted(
            groups,
            key=lambda g: Decimal(strength_value(g["strength"])),
            reverse=direction == "long",
        )
        result[direction] = [
            g
            for g in ordered
            if (
                Decimal(strength_value(g["strength"])) >= 80
                if direction == "long"
                else Decimal(strength_value(g["strength"])) <= 20
            )
        ]
    return result


def reader_board_rows(report):
    """Read frozen financial-assets rows without applying the trading calendar."""
    parent = report.get("collection", {}).get("parent_board")
    version, cutoff = report.get("board_version"), report.get("cutoff")
    if not (
        isinstance(parent, dict)
        and parent.get("state") == "verified"
        and parent.get("group", "金融资产") == "金融资产"
        and board_text(parent.get("source"))
        and board_text(version)
        and parent.get("version") == version
        and parent.get("report_date", report["date"]) == report["date"]
        and observed_by(parent.get("observed_at"), cutoff)
        and isinstance(parent.get("groups"), list)
    ):
        return None, False

    originals = parent["groups"]
    unique = {}
    for row in originals:
        if isinstance(row, dict) and board_text(row.get("name")):
            name = row["name"].strip()
            unique[name] = row if name not in unique else None
    complete = (
        parent.get("complete") is True
        and type(parent.get("row_count")) is int
        and parent["row_count"] == len(originals) == len(unique)
    )
    rows = {}
    for name, row in unique.items():
        if row is None:
            continue
        source = row.get("source", parent["source"] if complete else None)
        observed = row.get("observed_at", parent["observed_at"])
        score = strength_value(row.get("strength"))
        if (
            row.get("board_state", row.get("state", "verified")) == "verified"
            and row.get("version", version) == version
            and board_text(source)
            and observed_by(observed, cutoff)
            and score is not None
        ):
            rows[name] = row | {"strength": score, "observed_at": observed}
    return rows, complete and len(rows) == len(originals)


def reader_class_dates(report, board):
    """Use only the date field on the exact board row or its class detail."""
    report_day, cutoff = report["date"], report["cutoff"]
    readings = {}
    for name, row in board.items():
        if "row_date" in row:
            readings[name] = [(row["observed_at"], row["row_date"])]
    details = report["collection"].get("class_update_dates", [])
    if isinstance(details, list):
        for detail in details:
            if not isinstance(detail, dict):
                continue
            name, observed = detail.get("name"), detail.get("observed_at")
            if (
                board_text(name)
                and name in board
                and detail.get("state") == "verified"
                and board_text(detail.get("source"))
                and detail.get("version") == report["board_version"]
                and detail.get("report_date", report_day) == report_day
                and observed_by(observed, cutoff)
            ):
                readings.setdefault(name, []).append(
                    (observed, detail.get("update_date"))
                )

    dates = {}
    for name, items in readings.items():
        observations = [(datetime.fromisoformat(at), value) for at, value in items]
        latest = max(at for at, _ in observations)
        latest_day = latest.astimezone(TAIPEI).date().isoformat()
        days = {valid_date(value) for at, value in observations if at == latest}
        if len(days) == 1:
            (actual,) = days
            if actual and actual <= min(report_day, latest_day):
                dates[name] = actual
    return dates


def reader_class_date_note(report, row, actual):
    if actual is None:
        return "行情日待核"
    collection = report["collection"]
    market = row.get("market")
    report_day = report["date"]
    basis = (report_date(report_day) - timedelta(days=1)).isoformat()
    proofs = collection.get("target_evidence", {})
    _, target, _ = resolve_card_target(
        report_day, basis, collection.get("targets", {}), proofs, market,
    )
    if target is not None and not all(
        observed_by(proof.get("acquired_at", report["cutoff"]), report["cutoff"])
        for proof in family_calendar_entries(proofs, market).values()
        if isinstance(proof, dict) and proof.get("state") == "verified"
    ):
        target = None
    note = "更新日期 " + actual
    return note + " · 待更新" if target and actual < target else note


def reader_directions(report):
    """Project independent display seats after instrument evidence is reconciled."""
    result = {
        direction: list(enumerate(report.get(direction, [])))
        for direction in ("short", "long")
    }
    if report.get("selection_mode") != "threshold-v1":
        return result, True
    board, ranked = reader_board_rows(report)
    if board is None:
        return {
            direction: [
                (index, group | {"_class_date_note": "行情日待核"})
                for index, group in groups
            ]
            for direction, groups in result.items()
        }, True
    dates = reader_class_dates(report, board)
    scores = {name: Decimal(row["strength"]) for name, row in board.items()}
    for direction, groups in result.items():
        by_name = {}
        for index, group in groups:
            name = group["name"]
            by_name[name] = (index, group) if name not in by_name else (None, {})
        qualifying = (
            (name for name, score in scores.items() if score <= 20)
            if direction == "short"
            else (name for name, score in scores.items() if score >= 80)
        )
        ordered = sorted(
            qualifying, key=scores.__getitem__, reverse=direction == "long"
        )
        rows = []
        for seat, name in enumerate(ordered, 1):
            original_index, group = by_name.get(name, (None, {}))
            row = board[name]
            if (
                group.get("market") and row.get("market")
                and group["market"] != row["market"]
            ):
                original_index, group = None, {}
            rows.append((
                original_index,
                group | {
                    "name": name,
                    "seat": seat,
                    "board_strength": row["strength"],
                    "_class_date_note": reader_class_date_note(
                        report, row, dates.get(name)
                    ),
                },
            ))
        result[direction] = rows
    return result, ranked


def assess(report):
    """Evidence must bind every obligation to its frozen target and actual value."""
    collection = report.get("collection") or {}
    targets = collection.get("targets") or {}
    evidence = collection.get("evidence") or {}
    worklist = collection.get("worklist") or []
    obligations = {
        item.get("path"): item for item in worklist if isinstance(item, dict)
    }
    pending = []
    try:
        validate_targets(report["date"], collection)
    except ValueError:
        pending.append("目标日历证据待核")
    facts = list(required_facts(report))
    paths = [item.get("path") for item in worklist if isinstance(item, dict)]
    if not worklist or len(paths) != len(worklist) or len(set(paths)) != len(paths):
        pending.append("工作清单缺失或重复")
    known_paths = {fact[0] for fact in facts}
    for path in paths:
        if path not in known_paths:
            pending.append("额外工作项待核")
    for path, label, market, identity, value in facts:
        parts = path.strip("/").split("/")
        subject = report
        for part in parts[:-1]:
            subject = subject[int(part)] if isinstance(subject, list) else subject[part]
        item = obligations.get(path, {})
        proof = evidence_for(evidence, path)
        target = valid_date(resolve_market_target(targets, market))
        evidence_day = valid_date(proof.get("data_date"))
        # A proof's metadata cannot replace the actual date cited in the report.
        # Board edition remains independent of the board's data day.
        actual = valid_date(value) if path == "/board_date" else evidence_day
        if not fact_evidence_matches(
            value, proof, target, identity, item, market, actual
        ):
            pending.append(f"{label}：目标 {target or '待核'}，实际 {actual or '待核'}")
        if len(parts) == 5:
            if (
                not field_proof_matches(subject, parts[-1], proof, target)
                or not subject.get("instrument_type")
                or proof.get("market") != market
                or proof.get("instrument_type") != subject.get("instrument_type")
                or valid_date(subject.get("data_date")) != target
            ):
                pending.append(label + "：身份范围或行情日期待核")
        if len(parts) == 3 and valid_date(subject.get("data_date")) != target:
            pending.append(label + "：大类日期待核")
        if parts[-1] in ("strength", "local_strength", "board_strength"):
            raw = str(value).removesuffix(" / 100")
            try:
                usable = (
                    re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", raw)
                    and Decimal(raw) <= 100
                )
            except InvalidOperation:
                usable = False
            if not usable:
                pending.append(label + "：数值待核")
        if path.endswith("/lookup") and (
            value != "miss"
            or proof.get("full_lookup") is not True
            or subject.get("platform_match_verified") is True
        ):
            pending.append(label + "：完整查询范围待核")
    mode = report.get("selection_mode", "legacy-two-seat")
    expected = None
    if mode == "threshold-v1":
        try:
            expected = threshold_groups(report)
        except (ValueError, TypeError, KeyError):
            pending.append("完整独立母榜待核")
    elif mode != "legacy-two-seat":
        pending.append("报告选择版本待核")
    for direction in ("short", "long"):
        groups = report.get(direction, [])
        if mode == "threshold-v1":
            actual = [
                (g.get("name"), strength_value(g.get("board_strength")), g.get("seat"))
                for g in groups
            ]
            required = [
                (g["name"], strength_value(g["strength"]), i + 1)
                for i, g in enumerate((expected or {}).get(direction, []))
            ]
            if expected is None or actual != required:
                pending.append(direction + "：独立母榜预期大类待核")
        elif {g.get("seat") for g in groups} != {1, 2} or len(groups) != 2:
            pending.append(direction + "：榜图席位待核")
        for group in groups:
            if not coverage_members_match(group):
                pending.append(group["name"] + "：成分及查询覆盖待核")
    if report.get("selection_mode") == "threshold-v1" and "signal_search" not in report:
        pending.append("信号搜索覆盖待核")
    if "signal_search" in report and report_signal_plan(report)["pending"]:
        pending.append("信号搜索或独立归属覆盖待核")
    projected, _ = dated_projection(report)
    for direction in ("long", "short"):
        for group in projected.get(direction, []):
            if group.get("_missing_signal_hits"):
                pending.append(group["name"] + "：已核实信号命中尚未入直属卡")
    final_pending = pending_final_fields(report)
    lookup_pending = [item for item in final_pending if item["field"] == "lookup"]
    pending.extend(
        item["code"] + " " + item["field"] + "：最终卡片字段待核。"
        for item in final_pending
    )
    verified_at = confirmation_time(collection.get("verified_at"))
    if not verified_at:
        pending.append("完备核实时间待核")
    return {
        "complete": not pending,
        "pending": pending,
        "verified_at": verified_at,
        "lookup_pending": lookup_pending,
        "final_pending": final_pending,
    }


# Persistent controls deliberately do not send requests, sleep, or hold the shared
# billing lock. The scheduled owner uses the existing ledger around each send.
TAIPEI = ZoneInfo("Asia/Taipei")


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def save(path, value):
    """Durably replace control state; failure must propagate to the owner."""
    fd, name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        parent_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextmanager
def state_lock(path, *, nofollow=False):
    # NB: never wait holding another lock. This is not a billing/run-lock token.
    flags = os.O_CREAT | os.O_RDWR
    if nofollow:
        flags |= os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(str(path) + ".lock", flags, 0o600)
    with os.fdopen(fd, "w") as stream:
        if nofollow and not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("visual evidence lock is not a regular file")
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def check_evidence_path(path):
    if any(part.is_symlink() for part in (path, *path.absolute().parents)):
        raise ValueError(f"symlinked visual evidence path: {path}")
    if path.exists() and not path.is_file():
        raise ValueError(f"visual evidence path is not a regular file: {path}")


def board_text(value):
    return isinstance(value, str) and bool(value.strip())


def board_rows(values):
    rows = {}
    if isinstance(values, list):
        for row in values:
            if (
                isinstance(row, dict)
                and board_text(row.get("name"))
                and valid_date(row.get("row_date"))
                and strength_value(row.get("strength")) is not None
            ):
                evidence = {key: row[key] for key in ("name", "strength", "row_date")}
                valid_signals, signals = parse_row_signals(row)
                if not valid_signals or signals is not None:
                    evidence["signals"] = signals
                if "temperature" in row:
                    temperature = row["temperature"]
                    evidence["temperature"] = (
                        temperature if temperature in TEMPERATURES else None
                    )
                    if "market" in row:
                        market = row["market"]
                        evidence["market"] = (
                            market if market is None or board_text(market) else ""
                        )
                    if "indicator" in row and row["indicator"] in (
                        None, "green", "flashing_yellow",
                    ):
                        evidence["indicator"] = row["indicator"]
                elif row.get("indicator") == "flashing_yellow":
                    evidence["indicator"] = row["indicator"]
                rows.setdefault(row["name"].strip(), evidence)
    return rows


def board_gap_key(row):
    if (
        isinstance(row, dict)
        and board_text(row.get("name"))
        and valid_date(row.get("row_date"))
        and row.get("field") == "strength"
    ):
        return row["name"].strip(), row["row_date"]
    return None


def board_api_evidence(proof, observed, version, cutoff):
    fallback, calls = proof.get("fallback"), proof.get("board_api_calls")
    if (
        type(calls) is int and calls > 0
        and isinstance(fallback, dict)
        and fallback.get("state") == "verified"
        and fallback.get("group") == "金融资产"
        and board_text(version) and fallback.get("version") == version
        and board_text(fallback.get("source"))
        and board_text(fallback.get("authorization"))
        and observed_by(observed, fallback.get("observed_at"))
        and (cutoff is None or observed_by(fallback.get("observed_at"), cutoff))
    ):
        return fallback
    return {}


def board_fallback(fallback, gaps, rows, row_dates):
    if not fallback or not isinstance(gaps, list):
        return {}
    recorded = {board_gap_key(gap) for gap in gaps} - {None}
    values = fallback.get("rows")
    accepted = board_rows(values)
    if not accepted or len(accepted) != len(values):
        return {}
    for row in values:
        name = row["name"].strip()
        if (
            board_gap_key(row) not in recorded
            or name in rows
            or row_dates.get(name) not in (None, row["row_date"])
        ):
            return {}
    return accepted


def unavailable_board(proof, observed, reason, cutoff):
    result = {"status": "unavailable", "visual_status": "unavailable", "reason": reason}
    version = proof.get("board_version")
    fallback = board_api_evidence(proof, observed, version, cutoff)
    values = fallback.get("rows")
    rows = board_rows(values)
    count = fallback.get("row_count")
    if (
        not proof.get("rows")
        and fallback.get("complete") is True
        and board_text(fallback.get("tail_evidence"))
        and type(count) is int and count > 0
        and count == len(rows) == len(values)
    ):
        result.update(
            status="complete",
            method="api",
            visual_status="unavailable",
            visual_rows=[],
            rows=list(rows.values()),
            group=fallback["group"],
            observed_at=fallback["observed_at"],
            board_version=version,
            board_api_calls=proof["board_api_calls"],
        )
    return result


def fresh_board(proof, day, launch, launched_at, cutoff):
    if (
        proof.get("mode") != "fresh"
        or proof.get("report_date") != day
        or proof.get("launch") != launch
    ):
        return {"status": "workflow_failed", "reason": "proof_identity_mismatch"}
    observed_at = confirmation_time(proof.get("observed_at"))
    if not observed_by(launched_at, observed_at) or (
        cutoff is not None and not observed_by(observed_at, cutoff)
    ) or (
        datetime.fromisoformat(observed_at).astimezone(TAIPEI)
        >= datetime.fromisoformat(day + "T16:00:00").replace(tzinfo=TAIPEI)
    ):
        return {"status": "workflow_failed", "reason": "observation_outside_launch"}
    if proof.get("attempted") is not True:
        restriction = proof.get("restriction")
        if (
            proof.get("attempted") is False
            and isinstance(restriction, dict)
            and restriction.get("applies_to") == "scheduled_daily_financial_board"
            and all(board_text(restriction.get(key)) for key in ("source", "evidence"))
        ):
            return unavailable_board(
                proof, observed_at, "applicable_restriction", cutoff,
            )
        return {"status": "workflow_failed", "reason": "visual_attempt_required"}

    version = proof.get("board_version", proof.get("page_timestamp"))
    count, calls = proof.get("header_count"), proof.get("board_api_calls")
    if type(calls) is not int or calls < 0:
        return {"status": "workflow_failed", "reason": "invalid_api_call_count"}
    scope = (
        proof.get("app") == "趋势动物Pro"
        and proof.get("page") == "大类资产"
        and proof.get("group") == "金融资产"
        and board_text(proof.get("page_evidence", proof.get("head_evidence")))
        and board_text(proof.get("page_timestamp"))
        and board_text(version)
    )
    if not scope:
        if (
            board_text(proof.get("blocking_step"))
            and proof.get("coverage") != "complete"
        ):
            return unavailable_board(proof, observed_at, "visual_blocked", cutoff)
        return {"status": "workflow_failed", "reason": "visual_page_unverified"}

    values = proof.get("rows")
    values = values if isinstance(values, list) else []
    rows = board_rows(values)
    row_dates = {
        row["name"].strip(): valid_date(row.get("row_date"))
        for row in values
        if isinstance(row, dict) and board_text(row.get("name"))
    }
    closed_scope = (
        type(count) is int
        and count > 0
        and len(row_dates) == len(values)
        and proof.get("tail_seen") is True
        and board_text(proof.get("tail_evidence"))
    )
    visual_complete = (
        closed_scope and len(rows) == len(values)
        and count_reconciled(proof, count, len(rows))
    )
    fallback = {}
    if not visual_complete:
        evidence = board_api_evidence(proof, observed_at, version, cutoff)
        fallback = board_fallback(evidence, proof.get("gaps"), rows, row_dates)
    combined = rows | fallback
    complete = (
        visual_complete and calls == 0
    ) or (
        bool(fallback) and closed_scope
        and row_dates.keys() <= combined.keys()
        and count_reconciled(proof, count, len(combined), visual_count=len(rows))
    )
    result = {
        "status": "complete" if complete else "partial",
        "method": "visual_api" if fallback else "visual",
        "visual_status": "complete" if visual_complete else "partial",
        "visual_rows": list(rows.values()),
        "rows": list(combined.values()),
        "group": proof["group"],
        "page_timestamp": proof["page_timestamp"],
        "observed_at": observed_at,
        "board_version": version,
        "board_api_calls": calls,
    }
    if complete and (
        proof.get("temperature_schema") == 1
        or (combined and all("temperature" in row for row in combined.values()))
    ):
        result["temperature_schema"] = 1
    if visual_complete and calls != 0:
        result.update(
            status="workflow_failed", reason="invalid_complete_visual_call_count",
        )
    elif not complete and proof.get("coverage") == "complete":
        result.update(status="workflow_failed", reason="unsupported_complete_claim")
    elif not complete:
        result["reason"] = "visual_coverage_incomplete"
    return result


def read_board_result(path, day, launch, launched_at, cutoff):
    if path is None:
        return {"status": "workflow_failed", "reason": "missing_acquisition_proof"}
    try:
        raw = path.read_bytes()
        proof = json.loads(raw)
    except FileNotFoundError:
        return {"status": "workflow_failed", "reason": "missing_acquisition_proof"}
    except (OSError, ValueError):
        return {"status": "workflow_failed", "reason": "invalid_acquisition_proof"}
    if not isinstance(proof, dict):
        return {"status": "workflow_failed", "reason": "invalid_acquisition_proof"}
    result = fresh_board(proof, day, launch, launched_at, cutoff)
    result["proof_sha256"] = hashlib.sha256(raw).hexdigest()
    return result


def closeout(args):
    launched_at = confirmation_time(args.launched_at)
    if (
        not valid_date(args.day)
        or not re.fullmatch(r"[a-f0-9]{32}", args.launch or "")
        or not launched_at
        or not (
            datetime.fromisoformat(args.day + "T16:00:00").replace(tzinfo=TAIPEI)
            - timedelta(days=1)
            <= datetime.fromisoformat(launched_at).astimezone(TAIPEI)
            < datetime.fromisoformat(args.day + "T16:00:00").replace(tzinfo=TAIPEI)
        )
        or args.state is None
    ):
        raise ValueError(
            "closeout requires report day, launch ID/time and completion path"
        )
    context = json.loads(args.input.read_bytes())
    mode = context.get("mode")
    if mode == "offline":
        return {"collection": "not_applicable"}
    if mode == "fresh":
        acquisition = read_board_result(
            args.proof, args.day, args.launch, launched_at, context.get("completed_at"),
        )
        status = acquisition["status"]
    elif (
        mode == "verified_reuse"
        and re.fullmatch(r"[a-f0-9]{64}", args.reuse_sha256 or "")
        and context.get("reused_sha256") == args.reuse_sha256
        and re.fullmatch(r"v[0-9]{2,}", args.reuse_revision or "")
        and context.get("revision") == args.reuse_revision
    ):
        status = "complete"
        acquisition = {"status": "not_applicable", "method": "verified_reuse"}
    else:
        status = "workflow_failed"
        reason = "reuse_identity_mismatch" if mode == "verified_reuse" else (
            "invalid_closeout_mode"
        )
        acquisition = {"status": status, "reason": reason}

    receipt = {
        key: context[key]
        for key in (
            "session", "revision", "sha256", "recheck", "pending", "sync",
            "next_check_execution", "turn", "last_user_at", "completed_at",
        )
        if key in context
    }
    receipt.update(
        launch=args.launch,
        report_date=args.day,
        collection=status,
        acquisition=acquisition,
    )
    with state_lock(args.state):
        if args.state.exists() and json.loads(
            args.state.read_bytes()
        ).get("launch") != args.launch:
            raise ValueError("completion belongs to another launch")
        save(args.state, receipt)
    result = {"collection": receipt["collection"]}
    if "reason" in acquisition:
        result["reason"] = acquisition["reason"]
    return result


def initialize(path, report):
    path = Path(path)
    day = valid_date(report.get("date"))
    if not day:
        raise ValueError("Invalid report day")
    with state_lock(path):
        if path.exists():
            state = json.loads(path.read_text())
            if check_frozen(state, report):
                save(path, state)
            return state
        validate_targets(day, report.get("collection", {}))
        state = {
            "date": day,
            "selection_mode": report.get("selection_mode", "legacy-two-seat"),
            "parent_board": deepcopy(report.get("collection", {}).get("parent_board")),
            "cutoff": report.get("cutoff"),
            "targets": report.get("collection", {}).get("targets", {}),
            "worklist": report.get("collection", {}).get("worklist", []),
            "target_evidence": report.get("collection", {}).get("target_evidence", {}),
            "last_slot": -1,
            "rounds": [],
            "evidence": {},
            "published": None,
        }
        save(path, state)
        return state


def validate_targets(day, collection, require_proof=()):
    """Legacy initial dates remain supported; first resolution needs day-bound proof."""
    basis = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    proofs = collection.get("target_evidence", {})
    for market, target in collection.get("targets", {}).items():
        if target is None:
            continue
        if valid_date(target) != target or target > basis:
            raise ValueError("Invalid or future target")
        proof = proofs.get(market)
        if proof is None and market not in require_proof:
            continue
        if (
            not isinstance(proof, dict)
            or proof.get("state") != "verified"
            or proof.get("report_date") != day
            or proof.get("basis_date") != basis
            or not isinstance(proof.get("source"), str)
            or not proof["source"].strip()
        ):
            raise ValueError("Verified original-day calendar proof required")
        sessions = proof.get("sessions", [])
        if (
            not isinstance(sessions, list)
            or any(not valid_date(value) or value > basis for value in sessions)
            or target_dates(day, {market: proof}).get(market) != target
        ):
            raise ValueError("Target does not match original-day calendar proof")


def verified_market_days(report):
    """Return verified applicable dates by canonical market."""
    from trend_v3.favorite_heat import canonical_market

    collection = report.get("collection", {})
    market_days = {}
    for label, target in collection.get("targets", {}).items():
        market = canonical_market(label)
        if market is None:
            continue
        try:
            validate_targets(
                report["date"],
                {
                    "targets": {label: target},
                    "target_evidence": collection.get("target_evidence", {}),
                },
                require_proof=(label,),
            )
        except (TypeError, ValueError):
            target = None
        market_days.setdefault(market, set()).add(target)

    return {
        market: next(iter(days)) if len(days) == 1 else None
        for market, days in market_days.items()
    }


def check_parent_resolution(state, report):
    old = state.get("parent_board")
    new = report.get("collection", {}).get("parent_board")
    if old == new:
        return False
    if old and old.get("complete") is True and old.get("state") == "verified":
        raise ValueError("Independent parent board is frozen")
    if old:
        if not new or any(
            old.get(k) is not None and old.get(k) != new.get(k)
            for k in ("source", "data_date", "version", "row_count", "observed_at")
        ):
            raise ValueError("Established parent facts are frozen")
        incoming = {g.get("name"): g for g in new.get("groups", [])}
        if any(g != incoming.get(g.get("name")) for g in old.get("groups", [])):
            raise ValueError("Established parent rows are frozen")
    if new and new.get("complete") is True:
        try:
            threshold_groups(report)
        except (ValueError, TypeError, KeyError) as error:
            raise ValueError(
                "Verified cutoff-eligible parent required; old facts frozen"
            ) from error
    return True


def check_frozen(state, report):
    if report.get("date") != state["date"]:
        raise ValueError("Report day is frozen; reconcile original run")
    collection = report.get("collection", {})
    if state.get("selection_mode", "legacy-two-seat") != report.get(
        "selection_mode", "legacy-two-seat"
    ) or state.get("cutoff") != report.get("cutoff"):
        raise ValueError("Selection and independent parent board are frozen")
    parent_changed = check_parent_resolution(state, report)
    incoming = collection.get("targets", {})
    old = state["targets"]
    if any(
        market not in incoming or (target is not None and incoming[market] != target)
        for market, target in old.items()
    ):
        raise ValueError("Established targets are frozen; reconcile original run")
    resolving = {
        market
        for market, target in incoming.items()
        if target is not None and old.get(market) is None
    }
    validate_targets(state["date"], collection, resolving)
    changed = incoming != old or parent_changed
    if changed:
        # Called only under state_lock; the caller must persist before returning,
        # even when the current hourly slot is not due. No request is authorized.
        state.update(
            targets=deepcopy(incoming),
            parent_board=deepcopy(collection.get("parent_board")),
            worklist=collection.get("worklist", []),
            projection=report,
            assessment=assess(report),
            published=None,
        )
        state["pending_target_changes"] = sorted(
            set(state.get("pending_target_changes", []))
            | resolving
            | ({"BOARD"} if parent_changed else set())
        )
        state.setdefault("target_evidence", {}).update(
            {market: collection["target_evidence"][market] for market in resolving}
        )
    return changed


def claim_round(path, report, now):
    path = Path(path)
    instant = datetime.fromisoformat(now)
    if instant.utcoffset() is None:
        raise ValueError("Clock must have a timezone")
    with state_lock(path):
        state = json.loads(path.read_text())
        targets_changed = check_frozen(state, report)
        start = datetime.fromisoformat(state["date"] + "T16:00:00").replace(
            tzinfo=TAIPEI
        ) - timedelta(days=1)
        slot = int((instant - start).total_seconds() // 3600)
        last_slot = state["last_slot"]
        if state["rounds"]:
            # Legacy slot numbers used a different anchor. Keep the latest
            # claimed observation spent under the new whole-hour schedule.
            observed = datetime.fromisoformat(state["rounds"][-1]["observed_at"])
            last_slot = max(last_slot, int((observed - start).total_seconds() // 3600))
        if slot < 0 or slot <= last_slot:
            if targets_changed:
                save(path, state)
            return None
        if state.get("published") == fingerprint(report) and assess(report)["complete"]:
            return None
        evidence = report.get("collection", {}).get("evidence", {})
        hashes = {key: fingerprint(value) for key, value in evidence.items()}
        changed = sorted(
            key
            for key in set(hashes) | set(state["evidence"])
            if hashes.get(key) != state["evidence"].get(key)
        )
        target_changes = set(state.get("pending_target_changes", []))
        changed = sorted(
            set(changed)
            | {fact[0] for fact in required_facts(report) if fact[2] in target_changes}
        )
        assessment = assess(report)
        # Re-assess cheap local facts, but request/recompute only affected items.
        # Release observation alone does not satisfy any instrument obligation.
        pending_paths = [item["path"] for item in assessment["final_pending"]]
        markets = {
            item["market"] for item in assessment["final_pending"] if item["market"]
        }
        for fact in required_facts(report):
            path_, label, market, identity, value = fact
            if any(text.startswith(label + "：") for text in assessment["pending"]):
                pending_paths.append(path_)
                if market:
                    markets.add(market)
        if not assessment["complete"] and not pending_paths:
            markets.add("BOARD")
        result = {
            "slot": slot,
            "observed_at": now,
            "next_check": (start + timedelta(hours=slot + 1)).isoformat(),
            "markets": sorted(markets),
            "pending_paths": list(dict.fromkeys(pending_paths)),
            "changed": changed,
            "affected_groups": sorted(
                {
                    "/".join(p.split("/")[:3])
                    for p in changed
                    if p.startswith(("/short/", "/long/"))
                }
            ),
        }
        state.update(
            last_slot=slot,
            evidence=hashes,
            worklist=report.get("collection", {}).get("worklist", []),
            assessment=assessment,
            projection=report,
        )
        state["rounds"].append(result)
        state["pending_target_changes"] = []
        state["published"] = None
        save(path, state)  # claim before any observation; unknown is never replayed
        return result


def render_html(report, *, report_revision=None, source_path=None):
    """Use the official public renderer, including its exact pinned template."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        source, output = source_path, root / "report.html"
        if source is None:
            source = root / "input.json"
            source.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        command = [
            sys.executable,
            str(Path(__file__).with_name("render_report.py")),
            str(source),
            str(output),
        ]
        if report_revision is not None:
            command += ["--report-revision", report_revision]
        subprocess.run(command, check=True, capture_output=True)
        return output.read_text(encoding="utf-8")


def confirm_publication(
    path, report, local, delivered, *, report_revision=None, source_path=None
):
    """Stop only after current complete HTML is published and read back exactly."""
    path = Path(path)
    if not assess(report)["complete"]:
        raise ValueError("Report evidence is incomplete")
    expected = render_html(
        report, report_revision=report_revision, source_path=source_path
    ).encode("utf-8")
    if Path(local).read_bytes() != expected or Path(delivered).read_bytes() != expected:
        raise ValueError("Current HTML publication readback mismatch")
    with state_lock(path):
        state = json.loads(path.read_text())
        check_frozen(state, report)
        state.update(
            published=fingerprint(report),
            projection=report,
            assessment=assess(report),
            publication={
                "local": str(local),
                "delivered": str(delivered),
                "html_sha256": hashlib.sha256(expected).hexdigest(),
            },
        )
        save(path, state)


def report_signal_plan(report):
    payload = report.get("signal_search", {})
    parent = payload.get("board", {})
    if (
        parent.get("data_date") != report.get("board_date")
        or parent.get("version") != report.get("board_version")
        or payload.get("cutoff") != report.get("cutoff")
        or (
            report.get("selection_mode") == "threshold-v1"
            and parent.get("groups")
            != (report.get("collection", {}).get("parent_board") or {}).get("groups")
        )
    ):
        return {"groups": [], "pending": True, "pending_scope": True}
    try:
        payload = deepcopy(payload)
        divergent = False
        if "collection" in report:
            frozen = report["collection"].get("targets", {})
            declared = payload.get("targets", {})
            divergent = any(
                value != resolve_market_target(frozen, market)
                for market, value in declared.items()
            )
            payload["targets"] = {
                market: resolve_market_target(frozen, market)
                for mapping in payload.get("group_markets", [])
                for market in (m.get("market") for m in mapping.get("markets", []))
            }
        plan = search_plan(payload)
        if divergent:
            for group in plan["groups"]:
                group["gaps"].append("搜索市场目标与报告冻结目标不符")
                group["status"] = "待核"
        plan["metrics"]["uncovered_groups"] = sum(
            bool(g["gaps"]) for g in plan["groups"]
        )
        plan["pending"] = divergent or any(g["gaps"] for g in plan["groups"])
        return plan
    except (ValueError, KeyError, TypeError):
        return {"groups": [], "pending": True, "pending_scope": True}


def observed_by(value, cutoff):
    try:
        actual, limit = datetime.fromisoformat(value), datetime.fromisoformat(cutoff)
        return (
            actual.tzinfo is not None and limit.tzinfo is not None and actual <= limit
        )
    except (TypeError, ValueError):
        return False


def retained_scope(value, board, cutoff):
    return (
        value.get("state") == "verified"
        and isinstance(value.get("source"), str)
        and bool(value["source"].strip())
        and valid_date(value.get("data_date")) is not None
        and valid_date(value.get("data_date")) == valid_date(board.get("data_date"))
        and value.get("version") == board.get("version")
        and observed_by(value.get("observed_at"), cutoff)
    )


def search_identity(member):
    try:
        pid = platform_id(member)
        scope = instrument_scope(member)
    except ValueError:
        return None
    asset_code = member.get("code")
    if (
        pid is None
        or scope is None
        or not isinstance(asset_code, str)
        or not asset_code.strip()
    ):
        return None
    return (pid, asset_code, *scope)


def market_scope(value):
    return value.get("market"), value.get("instrument_type")


def component_observations(report):
    """Carry observed component scores into the private reader's existing input."""
    day = valid_date(report.get("date"))
    edition = report.get("board_version")
    if not day:
        raise ValueError("Component observations require a report day")
    targets = report.get("collection", {}).get("targets", {})
    current = {
        (group["name"], direction, search_identity(card), card["data_date"])
        for direction in ("long", "short")
        for group in report.get(direction, [])
        for section in ("direct", "searchable", "related")
        for card in group.get(section, [])
        if card.get("lookup") not in ("pending", "miss")
        and valid_date(card.get("data_date"))
        and card["data_date"] == resolve_market_target(targets, card.get("market"))
    }
    records, versions, positions = {}, {}, {}
    conflicts, withdrawals = set(), set()
    captures = report.get("signal_search", {}).get("component_pages", [])
    for capture in captures:
        page = capture.get("component_page", {})
        if (
            not isinstance(page, dict)
            or page.get("kind") != "class_components"
            or page.get("group") != capture.get("group")
            or not board_text(page.get("group"))
            or page.get("direction") not in ("long", "short")
            or page.get("report_date") != day
            or page.get("column") not in (
                "强度", "页面内排名", "强度 / 页面内排名",
            )
            or not board_text(page.get("version"))
            or capture.get("state") not in ("verified", "withdrawn")
            or not board_text(edition)
            or capture.get("version") != edition
            or not board_text(capture.get("source"))
            or not observed_by(capture.get("observed_at"), report.get("cutoff"))
        ):
            continue
        group, direction, version = page["group"], page["direction"], page["version"]
        page_key = group, direction
        members = capture.get("members", [])
        if capture["state"] == "withdrawn" and members == []:
            withdrawals.add((*page_key, version, capture["source"]))
            continue
        versions.setdefault(page_key, set()).add(version)
        for member in members:
            identity = search_identity(member)
            data_date = valid_date(member.get("data_date"))
            if (
                identity is None
                or (group, direction, identity, data_date) not in current
                or member.get("class_page_version") != version
            ):
                continue
            pid, code, market, instrument_type, _ = identity
            key = group, direction, pid, code, market, instrument_type, data_date
            if (
                capture["state"] == "withdrawn"
                or member.get("state") == "withdrawn"
                or member.get("removed") is True
            ):
                conflicts.add(key)
                continue
            score = member.get("class_page_strength")
            digits = strength_value(score)
            position = member.get("class_page_position")
            source = member.get("class_page_source")
            if (
                member.get("state") != "verified"
                or member.get("removed") is not False
                or not board_text(source)
                or digits is None
                or type(position) is not int
                or position < 1
            ):
                continue
            position_key = (*page_key, version, position)
            previous_key = positions.setdefault(position_key, key)
            if previous_key != key:
                conflicts.update((previous_key, key))
            previous = records.get(key)
            if previous:
                if (
                    Decimal(strength_value(previous["class_page_strength"]))
                    != Decimal(digits)
                    or previous["class_page_position"] != position
                ):
                    conflicts.add(key)
                continue
            records[key] = {
                "group": group, "code": code, "identity": pid,
                "market": market, "instrument_type": instrument_type,
                "direction": direction, "report_date": day,
                "data_date": data_date, "state": "verified",
                "class_page_strength": digits if isinstance(score, str) else score,
                "class_page_position": position,
                "class_page_version": version,
                "source": source,
                "class_page_source": capture["source"],
            }
    verified = [
        row for key, row in records.items()
        if key not in conflicts
        and len(versions[key[:2]]) == 1
        and (*key[:2], row["class_page_version"], row["class_page_source"])
        not in withdrawals
    ]
    return {
        "schema": "private-visual-observations/v1",
        "board_version": edition,
        "records": verified,
    }


def member_day(payload, member):
    return resolve_market_target(
        payload.get("targets", {}), member.get("market"),
        default=payload["board"]["data_date"],
    )


def member_current(payload, member, container):
    expected = valid_date(member_day(payload, member))
    return (
        expected is not None
        and member.get("state", "verified") == "verified"
        and valid_date(member.get("data_date", container.get("data_date"))) == expected
        and member.get("version", container.get("version")) == container.get("version")
    )


def declared_scopes(value, fallback=()):
    """Legacy omission is unambiguous only for one known market/product pair."""
    if "markets" not in value:
        scopes = set(fallback) if len(fallback) == 1 else set()
        if ("market" in value or "instrument_type" in value) and market_scope(
            value
        ) not in scopes:
            return set()
        return scopes
    rows = value["markets"]
    if (
        not isinstance(rows, list)
        or not rows
        or any(
            not isinstance(row, dict)
            or row.get("state", "verified") != "verified"
            or any(
                not isinstance(row.get(key), str) or not row[key].strip()
                for key in ("market", "instrument_type")
            )
            for row in rows
        )
    ):
        return set()
    scopes = {market_scope(row) for row in rows}
    if ("market" in value or "instrument_type" in value) and market_scope(
        value
    ) not in scopes:
        return set()
    return scopes


def current_scopes(payload, value, fallback=()):
    """One container date proves only the declared combinations with that target."""
    reference = {**payload["board"], "data_date": value.get("data_date")}
    if not retained_scope(value, reference, payload["cutoff"]):
        return set()
    return {
        scope
        for scope in declared_scopes(value, fallback)
        if valid_date(value.get("data_date"))
        == valid_date(member_day(payload, {"market": scope[0]}))
    }


def applicable_board(payload, value):
    return bool(current_scopes(payload, value))


def search_plan(payload):
    """Reconcile independent retained membership and signal facts; never fetch."""
    board, cutoff = payload["board"], payload["cutoff"]
    if (
        not valid_date(board.get("data_date"))
        or not board.get("version")
        or not retained_scope(board, board, cutoff)
        or board.get("complete") is not True
        or any(
            not g.get("name") or strength_value(g.get("strength")) is None
            for g in board.get("groups", [])
        )
        or len({g["name"] for g in board.get("groups", [])})
        != len(board.get("groups", []))
    ):
        raise ValueError("Complete applicable independent parent board required")
    result = {
        "searches": [],
        "boards_to_read": [],
        "groups": [],
        "metrics": {
            "basis": "offline_design_and_retained_snapshots",
            "unique_boards_read": 0,
            "keyword_searches": 0,
            "extra_membership_queries": 0,
            "verified_hits": 0,
            "uncovered_groups": 0,
            "elapsed_seconds": None,
        },
    }
    signals, read, requests = {}, set(), set()
    for signal in payload.get("boards", []):
        key = signal.get("board_id"), signal.get("version")
        if not all(isinstance(k, str) and k.strip() for k in key):
            continue
        if key in signals and signals[key] != signal:
            signals[key] = None
        elif key not in signals:
            signals[key] = signal
    for group in board["groups"]:
        strength = Decimal(strength_value(group["strength"]))
        if strength >= 80:
            direction, label = "long", "温转热"
        elif strength <= 20:
            direction, label = "short", "凉转寒"
        else:
            continue
        if label not in result["searches"]:
            result["searches"].append(label)
        gaps, hits, covered = [], {}, set()
        mappings = [
            m
            for m in payload.get("group_markets", [])
            if m.get("group") == group["name"]
            and m.get("state") == "verified"
            and m.get("source")
        ]
        markets = {
            market_scope(m)
            for mapping in mappings
            for m in mapping.get("markets", [])
            if all(market_scope(m))
        }
        if not mappings or not all(m.get("complete") is True for m in mappings):
            gaps.append("适用市场和品种映射待核")
        memberships = [
            m
            for m in payload.get("memberships", [])
            if m.get("group") == group["name"]
            and m.get("state") in ("verified", "withdrawn")
            and m.get("source")
            and m.get("version") == board["version"]
            and observed_by(m.get("observed_at"), cutoff)
        ]
        # Empty withdrawn containers revoke the retained source/scope, including
        # its obsolete empty coverage proof; no repeated member rows are needed.
        revoked_scopes = {}
        for membership in memberships:
            if (
                membership.get("state") != "withdrawn"
                or membership.get("members") != []
            ):
                continue
            declared = declared_scopes(membership, markets)
            applicable = current_scopes(
                payload, {**membership, "state": "verified"}, markets
            )
            if not declared:
                # Unknown scope must not silently preserve this source's facts.
                # Bound the veto to independently known combinations of this day.
                applicable = current_scopes(
                    payload,
                    {
                        **{
                            key: value
                            for key, value in membership.items()
                            if key not in ("market", "instrument_type")
                        },
                        "state": "verified",
                        "markets": [
                            {"market": market, "instrument_type": kind}
                            for market, kind in markets
                        ],
                    },
                )
            key = tuple(
                json.dumps(membership.get(field), sort_keys=True)
                for field in ("source", "version", "data_date")
            )
            revoked_scopes.setdefault(key, set()).update(applicable & markets)
        membership_scopes = []
        for membership in memberships:
            if (
                membership.get("state") == "withdrawn"
                and membership.get("members") == []
            ):
                continue
            declared = declared_scopes(membership, markets)
            current = current_scopes(payload, membership, markets)
            key = tuple(
                json.dumps(membership.get(field), sort_keys=True)
                for field in ("source", "version", "data_date")
            )
            revoked = revoked_scopes.get(key, set())
            if revoked:
                if declared and declared <= revoked:
                    continue
                membership = {
                    **membership,
                    "members": [
                        row
                        for row in membership.get("members", [])
                        if market_scope(row) not in revoked
                    ],
                }
                declared, current = declared - revoked, current - revoked
            membership_scopes.append((membership, declared, current))
        membership_coverage = set()
        for membership, declared, current in membership_scopes:
            if not declared:
                gaps.append("直属清单覆盖市场和品种待核")
            if (declared & markets) - current:
                gaps.append("直属清单容器适用日待核")
            if membership.get("complete") is True:
                membership_coverage.update(current & markets)
            elif declared & markets:
                gaps.append("独立直属覆盖待核")
        if not markets <= membership_coverage or not markets:
            gaps.append("独立直属覆盖待核")
            result["metrics"]["extra_membership_queries"] += 1
        discovery = [
            m
            for m in payload.get("search_coverage", [])
            if m.get("direction") == direction
            and retained_scope(m, board, cutoff)
            and m.get("complete") is True
        ]
        if not discovery:
            gaps.append("方向搜索及适用组合覆盖待核")
        expected_boards = {}
        for discovery_row in discovery:
            for entry in discovery_row.get("boards", []):
                key = entry.get("board_id"), entry.get("version")
                observed = signals.get(key)
                scopes = entry.get("markets")
                if scopes is None and observed and applicable_board(payload, observed):
                    scopes = [
                        {"market": market, "instrument_type": kind}
                        for market, kind in declared_scopes(observed)
                    ]
                catalogue_scopes = declared_scopes({**entry, "markets": scopes})
                if not catalogue_scopes or entry.get("state", "verified") != "verified":
                    gaps.append("搜索结果适用组合映射待核")
                    continue
                if catalogue_scopes & markets:
                    if all(isinstance(k, str) and k.strip() for k in key):
                        expected_boards.setdefault(key, set()).update(
                            catalogue_scopes & markets
                        )
                    else:
                        gaps.append("搜索结果榜身份待核")
        for key, signal in signals.items():
            if (
                not signal
                or signal.get("direction") != direction
                or signal.get("label") != label
                or not applicable_board(payload, signal)
            ):
                continue
            advertised = declared_scopes(signal) & markets
            scopes = current_scopes(payload, signal) & markets
            if advertised - scopes:
                gaps.append("信号榜部分适用组合日期待核")
                requests.add(key)
            if not scopes:
                continue
            read.add(key)
            if not isinstance(signal.get("title"), str) or not signal["title"].strip():
                gaps.append("信号榜标题待核")
                continue
            if signal.get("complete") is True:
                covered.update(scopes)
            else:
                gaps.append("信号榜未读到组尾")
                requests.add(key)
            independent = [
                (m, declared, current)
                for m, declared, current in membership_scopes
                if m["source"] != signal["source"] and declared & scopes
            ]
            independent_coverage = set()
            for membership, _, current in independent:
                if membership.get("complete") is True:
                    independent_coverage.update(current)
            if not scopes <= independent_coverage:
                gaps.append("直属名单缺独立完整适用范围")
            member_proofs, invalidated_proofs = set(), set()
            for membership, declared, current in independent:
                for member in membership.get("members", []):
                    identity = search_identity(member)
                    # A same-source/day invalidation must not depend on row order,
                    # or erase a different source's independently current proof.
                    proof_key = (
                        json.dumps(membership["source"], sort_keys=True),
                        identity,
                        json.dumps(
                            member.get("data_date", membership.get("data_date"))
                        ),
                        json.dumps(member.get("version", membership.get("version"))),
                    )
                    if (
                        identity is None
                        or membership.get("state") != "verified"
                        or type(member.get("removed", False)) is not bool
                        or market_scope(member) not in declared
                        or market_scope(member) not in current
                        or not member_current(payload, member, membership)
                    ):
                        gaps.append("直属成员身份、声明范围或适用日待核")
                        invalidated_proofs.add(proof_key)
                    elif member.get("removed") is True:
                        invalidated_proofs.add(proof_key)
                    else:
                        member_proofs.add(proof_key)
            if member_proofs & invalidated_proofs:
                gaps.append("直属成员核实与撤回或移出证明冲突待核")
            members = {proof[1] for proof in member_proofs - invalidated_proofs}
            rows = {}
            for member in signal.get("members", []):
                identity = search_identity(member)
                rows.setdefault(identity, []).append(member)
            for identity, copies in rows.items():
                member = copies[0]
                signatures = {
                    (
                        json.dumps(m.get("labels"), ensure_ascii=False),
                        json.dumps(m.get("removed")),
                        json.dumps(m.get("state", "verified")),
                        m.get("data_date", signal["data_date"]),
                        m.get("version", signal["version"]),
                    )
                    for m in copies
                }
                if (
                    identity is None
                    or len(signatures) != 1
                    or not member_current(payload, member, signal)
                    or market_scope(member) not in current_scopes(payload, signal)
                    or type(member.get("removed")) is not bool
                    or not isinstance(member.get("labels"), list)
                    or any(not isinstance(v, str) for v in member["labels"])
                ):
                    gaps.append("信号成员身份、日期、标签或退出状态待核")
                    continue
                if (
                    identity not in members
                    or market_scope(member) not in scopes
                    or member["removed"]
                    or label not in member["labels"]
                ):
                    continue
                hit = hits.setdefault(
                    identity,
                    {
                        k: member[k]
                        for k in (
                            "instrument_id",
                            "code",
                            "market",
                            "instrument_type",
                            "currency",
                        )
                        if k in member
                    },
                )
                source = {
                    k: signal[k] for k in ("board_id", "title", "label", "version")
                }
                source["data_date"] = member.get("data_date", signal["data_date"])
                hit.setdefault("signal_sources", []).append(source)
        for key in expected_boards:
            signal = signals.get(key)
            if (
                not signal
                or not applicable_board(payload, signal)
                or signal.get("complete") is not True
                or signal.get("direction") != direction
                or signal.get("label") != label
                or not expected_boards[key] <= current_scopes(payload, signal)
            ):
                gaps.append("搜索结果中的榜缺失、改版、日期或适用组合不符")
                requests.add(key)
        if not markets or not markets <= covered:
            gaps.append("适用市场信号榜覆盖待核")
        result["groups"].append(
            {
                "name": group["name"],
                "direction": direction,
                "hits": list(hits.values()),
                "gaps": sorted(set(gaps)),
                "status": "待核" if gaps else "已命中" if hits else "无命中",
            }
        )
    result["boards_to_read"] = [
        {"board_id": key[0], "version": key[1]} for key in sorted(requests)
    ]
    result["metrics"].update(
        unique_boards_read=len(read),
        keyword_searches=len(result["searches"]),
        boards_scheduled=len(requests),
        verified_hits=sum(len(g["hits"]) for g in result["groups"]),
        uncovered_groups=sum(bool(g["gaps"]) for g in result["groups"]),
    )
    return result


def favorite_control(args):
    from trend_v3.favorite_heat import Favorites, retained_source, source_filename
    from trend_v3.paper_authority import private_bytes, require_private_dir, strict_json
    from trend_v3.paper_evidence import instant

    if not args.scheduled_visual:
        return {"action": "pending"}
    inventory_path = args.input.absolute()
    directory = inventory_path.parent
    require_private_dir(directory)
    state_path = directory / "favorite-control.json"
    if (
        inventory_path.name != "favorite-targets.json"
        or args.state is None
        or args.state.absolute() != state_path
    ):
        raise ValueError("favorites control requires the bound private capture paths")
    now = instant(args.now)
    raw = private_bytes(inventory_path)
    inventory = strict_json(raw)
    scope = inventory["scope"]
    if not (
        now is not None
        and instant(scope["cutoff"]) is not None
        and valid_date(scope["date"])
    ):
        return {"action": "pending"}
    digest = hashlib.sha256(raw).hexdigest()
    targets = {
        tuple(key.split("|")): identity
        for key, identity in inventory["targets"].items()
    }

    with state_lock(state_path):
        try:
            control = strict_json(private_bytes(state_path))
        except FileNotFoundError:
            control = {"inventory_sha256": digest, "state": None}
        if control.get("inventory_sha256") != digest:
            raise ValueError("favorites control belongs to a different inventory")
        run = Favorites(targets, control["state"])
        if args.action == "favorite-seal":
            if not run.seal(args.now, allow_pending=args.allow_pending):
                return {"action": "pending"}
            action = "refresh-all"
        else:
            key = tuple((args.target or "").split("|"))
            if key not in targets:
                return {"action": "pending"}
            observation = None
            if args.observation is not None:
                source = args.observation.absolute()
                if source.parent != directory:
                    raise ValueError(
                        "favorites membership observation must belong to the capture"
                    )
                observation = strict_json(private_bytes(source))
                at = instant(observation.get("observed_at"))
                if not (
                    all(observation.get(k) == v for k, v in scope.items())
                    and at
                    and at <= now
                    and retained_source(
                        observation,
                        lambda name: private_bytes(
                            directory / "favorite-sources" / name
                        )
                        if source_filename(name)
                        else None,
                    )
                ):
                    return {"action": "pending"}
            action, _ = run.next_action(
                key, observation, live=args.scheduled_visual, now=args.now
            )
        if run.state != control["state"]:
            save(state_path, control | {"state": run.state})
        return {"action": action}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "targets", "init", "claim", "assess", "confirm", "search-plan", "closeout",
            "component-observations", "favorite-membership", "favorite-seal",
            "export-visual-evidence", "rebind-visual-evidence", "builtin-calendars",
            "read-daily-json", "rebuild-daily-json",
            "read-capture-watermark", "read-committed-capture",
        ),
    )
    parser.add_argument(
        "input", type=Path, nargs="?",
        help="Verified projection, or calendar JSON for targets",
    )
    parser.add_argument("--input", dest="pool_input", type=Path,
                        help="Daily visual pool directory or legacy read-only JSON")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--cutoff")
    parser.add_argument("--state", type=Path)
    parser.add_argument(
        "--now", help="Timezone-aware observation time; no waiting or requests"
    )
    parser.add_argument("--local", type=Path)
    parser.add_argument("--delivered", type=Path)
    parser.add_argument(
        "--report-revision", help="Independently verified report revision"
    )
    parser.add_argument("--day", help="Closeout report day")
    parser.add_argument("--launch", help="Closeout launch identity")
    parser.add_argument("--launched-at", help="Start of the bound scheduled launch")
    parser.add_argument("--proof", type=Path, help="Private board acquisition record")
    parser.add_argument("--reuse-sha256", help="Pre-launch verified-reuse digest")
    parser.add_argument("--reuse-revision", help="Pre-launch verified-reuse revision")
    parser.add_argument("--scheduled-visual", action="store_true")
    parser.add_argument("--allow-pending", action="store_true")
    parser.add_argument("--target")
    parser.add_argument("--observation", type=Path)
    args = parser.parse_args()
    try:
        if args.action in {
            "read-daily-json", "rebuild-daily-json", "read-capture-watermark",
            "read-committed-capture",
        }:
            from trend_v3.daily_class_store import (
                DailyJsonCorruptError,
                DailyJsonMissingError,
                commit_rebuilt_daily_json,
                inspect_capture_watermark,
                inspect_daily_json,
                read_committed_capture,
            )

            if not valid_date(args.day) or args.input is not None:
                parser.error(f"{args.action} requires an ISO --day")
            reports = Path.home() / ".local/share/trend-animals/reports"
            evidence = reports / "_evidence"
            if args.action == "rebuild-daily-json":
                from hourly_visual import project_daily_class_snapshots

                try:
                    value = commit_rebuilt_daily_json(
                        reports, evidence, args.day,
                        lambda: project_daily_class_snapshots(evidence, args.day),
                    )
                except (OSError, ValueError, TypeError):
                    value = {"status": "needs_verification", "report_date": args.day}
            elif args.action == "read-capture-watermark":
                value = inspect_capture_watermark(reports, evidence, args.day)
            elif args.action == "read-committed-capture":
                try:
                    value = read_committed_capture(reports, evidence, args.day)
                except DailyJsonMissingError:
                    value = {"status": "missing", "report_date": args.day}
                except DailyJsonCorruptError:
                    value = {"status": "needs_verification", "report_date": args.day}
            else:
                value = inspect_daily_json(reports, evidence, args.day)
            print(json.dumps(value, ensure_ascii=False))
            if "status" in value:
                raise SystemExit(1)
            return
        if args.action == "builtin-calendars":
            if args.day is None or args.input is not None:
                parser.error("builtin-calendars requires --day and accepts --input")
            overrides = None
            if args.pool_input is not None:
                payload = json.loads(args.pool_input.read_bytes())
                overrides = payload.get("calendars", payload)
                if not isinstance(overrides, dict):
                    raise ValueError("Calendar overrides must map markets to proofs")
            value = builtin_applicability(args.day, overrides=overrides)
            validate_targets(args.day, value, require_proof=value["targets"])
            for market, proof in (overrides or {}).items():
                if not isinstance(proof, dict) or (
                    value["targets"][market] is None and proof.get("state") != "unknown"
                ):
                    raise ValueError(f"Invalid calendar override for {market}")
            if args.output is not None:
                save(args.output, value)
            else:
                print(json.dumps(value, ensure_ascii=False))
            return
        if args.action == "export-visual-evidence":
            from hourly_visual import export_visual_evidence

            print(json.dumps(export_visual_evidence(args), ensure_ascii=False))
            return
        if args.action == "rebind-visual-evidence":
            from trend_v3.paper_visual_revision import staged_revision

            if args.input is None or args.local is None or args.output is None:
                parser.error(
                    "rebind-visual-evidence requires input, --local and --output"
                )
            result = staged_revision(
                args.local, args.reuse_revision, args.input, args.output
            )
            print(json.dumps(result, ensure_ascii=False))
            return
        if args.input is None or any(
            value is not None for value in (args.pool_input, args.output, args.cutoff)
        ):
            parser.error("this action requires a positional input")
        if args.action in {"favorite-membership", "favorite-seal"}:
            print(json.dumps(favorite_control(args), ensure_ascii=False))
            return
        if args.action == "component-observations":
            if args.state is None or args.state.resolve() == args.input.resolve():
                raise ValueError("Component observations require a private output path")
            projection = json.loads(args.input.read_bytes())
            with state_lock(args.state):
                save(args.state, component_observations(projection))
            return
        if args.action == "closeout":
            value = closeout(args)
            print(json.dumps(value, ensure_ascii=False))
            if value["collection"] == "workflow_failed":
                raise SystemExit(1)
            return
        report = load_report(args.input)
        if args.action == "search-plan":
            value = search_plan(report)
        elif args.action == "targets":
            value = target_dates(report["date"], report["calendars"])
        elif args.action == "assess":
            value = assess(report)
        else:
            if args.state is None:
                raise ValueError("--state is required")
            if args.action == "init":
                value = initialize(args.state, report)
            elif args.action == "claim":
                if args.now is None:
                    raise ValueError("--now is required")
                value = claim_round(args.state, report, args.now)
            else:
                if args.local is None or args.delivered is None:
                    raise ValueError("--local and --delivered are required")
                confirm_publication(
                    args.state, report, args.local, args.delivered,
                    report_revision=args.report_revision, source_path=args.input,
                )
                value = {"publication_verified": True}
        print(json.dumps(value, ensure_ascii=False))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        subprocess.CalledProcessError,
    ) as error:
        parser.exit(2, f"Collection control failed: {error}\n")


if __name__ == "__main__":
    main()
