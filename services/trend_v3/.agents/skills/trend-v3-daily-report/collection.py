"""Offline collection assessment and run-day control. No network or fee authority."""

import argparse
import errno
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from itertools import combinations
from pathlib import Path
from typing import NamedTuple
from uuid import uuid4
from zoneinfo import ZoneInfo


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
                    target = valid_date(
                        report.get("collection", {})
                        .get("targets", {})
                        .get(asset.get("market"))
                    )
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


def valid_date(value):
    try:
        return (
            date.fromisoformat(value).isoformat()
            if isinstance(value, str)
            and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)
            else None
        )
    except ValueError:
        return None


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
            result[field + "_reason"] = "该强度证据已失效或存在冲突，待核。"
        elif values:
            # Equal values are compatible; preserve preferred precision, otherwise
            # choose the longest source representation independently of row order.
            result[field] = current or max(
                values, key=lambda value: (len(value), value)
            )
            result.pop(field + "_reason", None)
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


def dated_projection(report):
    result = deepcopy(report)
    collection = report.get("collection") or {}
    evidence_bearing = "collection" in report
    basis = (report_date(report["date"]) - timedelta(days=1)).isoformat()
    targets = collection.get("targets", {})
    obligations = {
        item.get("path"): item for item in collection.get("worklist", [])
        if isinstance(item, dict)
    }
    board_target = valid_date(targets.get("BOARD"))
    try:
        validate_targets(report["date"], {
            "targets": {"BOARD": board_target},
            "target_evidence": collection.get("target_evidence", {}),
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
                    asset.pop("_card_current", None)
                    actual = valid_date(asset.get("data_date"))
                    market = asset.get("market")
                    raw_target = targets.get(market)
                    target = valid_date(raw_target)
                    target_contradictory = raw_target is not None and target is None
                    if not target_contradictory:
                        try:
                            validate_targets(
                                report["date"],
                                {
                                    "targets": {market: target},
                                    "target_evidence": {
                                        market: collection["target_evidence"][market]
                                    }
                                    if market in collection.get("target_evidence", {})
                                    else {},
                                },
                            )
                        except ValueError:
                            target = None
                            target_contradictory = True
                    if not target_contradictory and target is None:
                        proof = collection.get("target_evidence", {}).get(market)
                        if proof is not None:
                            through = (
                                valid_date(proof.get("covered_through"))
                                if isinstance(proof, dict)
                                else None
                            )
                            sessions = (
                                proof.get("sessions", [])
                                if isinstance(proof, dict)
                                else None
                            )
                            coherent_undercovered = (
                                isinstance(proof, dict)
                                and proof.get("state") == "verified"
                                and proof.get("kind") == "equity"
                                and proof.get("report_date") == report["date"]
                                and proof.get("basis_date") == basis
                                and isinstance(proof.get("source"), str)
                                and bool(proof["source"].strip())
                                and isinstance(through, str)
                                and through < basis
                                and isinstance(sessions, list)
                                and all(
                                    isinstance(value, str)
                                    and valid_date(value) == value
                                    and value <= through
                                    for value in sessions
                                )
                                and target_dates(report["date"], {market: proof}).get(
                                    market
                                )
                                is None
                            )
                            if not coherent_undercovered:
                                target_contradictory = True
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
                    # Display freshness is separate from publication/watch eligibility.
                    display_target = target
                    try:
                        validate_targets(report["date"], {
                            "targets": {market: target},
                            "target_evidence": collection.get("target_evidence", {}),
                        }, require_proof=(market,))
                    except ValueError:
                        display_target = None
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
                    prefix = f"/{direction}/{gi}/{section}/{ai}"
                    proofs = collection.get("evidence", {})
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
                        proof = evidence_for(proofs, prefix + "/" + field)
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
                            if field in ("trend", "signal_events") or (
                                supplied and not missing_strength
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
                    expected = collection.get("targets", {}).get(asset.get("market"))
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
    target = valid_date(collection.get("targets", {}).get(asset.get("market")))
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
            row.get("state", "verified") == "verified"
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
    target = collection.get("targets", {}).get(market) if board_text(market) else None
    if target is not None:
        try:
            proofs = collection.get("target_evidence", {})
            validate_targets(report["date"], {
                "targets": {market: target}, "target_evidence": proofs,
            }, require_proof=(market,))
            acquired = proofs[market].get("acquired_at", report["cutoff"])
            if not observed_by(acquired, report["cutoff"]):
                target = None
        except (TypeError, ValueError):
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
        target = valid_date(targets.get(market))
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
def state_lock(path):
    # NB: never wait holding another lock. This is not a billing/run-lock token.
    fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "w") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def board_text(value):
    return isinstance(value, str) and bool(value.strip())


def count_reconciled(proof, expected_count, visible_count, *, allow_zero_visible=False):
    minimum = 0 if allow_zero_visible else 1
    head = (
        proof.get("head_evidence") or proof.get("page_evidence") or proof.get("source")
    )
    if not (
        type(expected_count) is int and expected_count >= minimum
        and (allow_zero_visible or visible_count > 0)
        and proof.get("tail_seen") is True and board_text(proof.get("tail_evidence"))
        and board_text(head)
    ):
        return False
    removed = proof.get("removed_count")
    tail_reconciled = proof.get("tail_reconciled")
    if (
        (removed is not None and (type(removed) is not int or removed < 0))
        or (tail_reconciled is not None and type(tail_reconciled) is not bool)
    ):
        return False
    removed = removed or 0
    if visible_count == expected_count and removed == 0:
        return True
    removed_evidence = proof.get("removed_evidence")
    reconciliation_evidence = proof.get("reconciliation_evidence")
    return (
        removed > 0 and visible_count + removed == expected_count
        and board_text(removed_evidence or reconciliation_evidence)
    ) or (
        visible_count > 0 and tail_reconciled is True
        and board_text(reconciliation_evidence)
    )


def board_count_needs_reconciliation(proof, visible_count):
    return (
        proof.get("header_count") != visible_count
        or bool(proof.get("removed_count")) or proof.get("tail_reconciled") is True
    )


VISUAL_OBSERVATIONS = ("board_observations", "member_observations")
MEMBER_IDENTITY = ("market", "instrument_type", "instrument_id")
VISUAL_MEMBER_LISTS = ("members", "stale_members")
RECONCILIATION_FIELDS = (
    "removed_count", "removed_evidence", "tail_reconciled", "reconciliation_evidence",
)


def reconciliation_fields(proof):
    return {key: proof[key] for key in RECONCILIATION_FIELDS if key in proof}


def visual_report_window(day):
    end = datetime.fromisoformat(day + "T16:00:00").replace(tzinfo=TAIPEI)
    return end - timedelta(days=1), end


def visual_report_day(slot):
    return (slot.date() + timedelta(days=int(slot.hour >= 16))).isoformat()


SYMLINK_ERROR = "visual evidence paths must not be symlinks"
REGULAR_FILE_ERROR = "visual evidence path must be a regular file"


@contextmanager
def open_nofollow_dir(path, *, create_missing=False, mode=0o700, parent_fd=None):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    if parent_fd is None:
        parts = Path(os.path.abspath(path)).parts[1:]
        fd = os.open("/", flags)
    else:
        path = Path(path)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("visual evidence path is outside its directory")
        parts = path.parts
        fd = os.dup(parent_fd)
    try:
        for part in parts:
            if create_missing:
                try:
                    os.mkdir(part, mode, dir_fd=fd)
                except FileExistsError:
                    pass
            try:
                child_fd = os.open(part, flags, dir_fd=fd)
            except OSError as error:
                if error.errno == errno.ELOOP or (
                    error.errno == errno.ENOTDIR
                    and stat.S_ISLNK(os.lstat(part, dir_fd=fd).st_mode)
                ):
                    raise ValueError(SYMLINK_ERROR) from error
                raise
            os.close(fd)
            fd = child_fd
        yield fd
    finally:
        os.close(fd)


def regular_file_stat(dir_fd, filename):
    try:
        info = os.lstat(filename, dir_fd=dir_fd)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        raise ValueError(SYMLINK_ERROR)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(REGULAR_FILE_ERROR)
    return info


@contextmanager
def open_regular_file(dir_fd, filename, flags=os.O_RDONLY, *, missing_ok=False):
    try:
        fd = os.open(
            filename, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=dir_fd,
        )
    except FileNotFoundError:
        if not missing_ok:
            raise
        yield None, None
        return
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise ValueError(SYMLINK_ERROR) from error
        if error.errno == errno.EISDIR:
            raise ValueError(REGULAR_FILE_ERROR) from error
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(REGULAR_FILE_ERROR)
        with os.fdopen(fd, "rb", closefd=False) as stream:
            yield stream, info
    finally:
        os.close(fd)


@contextmanager
def locked_file_dir(dir_fd, lock_name, *, blocking=False):
    with open_regular_file(dir_fd, lock_name, os.O_CREAT | os.O_RDWR) as (stream, info):
        operation = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
        fcntl.flock(stream, operation)
        yield info


def read_visual_bytes(stream, info, *, private=False, max_bytes=16_000_000):
    if private and (
        info.st_uid != os.geteuid() or info.st_nlink != 1
        or info.st_mode & 0o077
    ):
        raise PermissionError(
            "visual input ownership, type or permissions do not match"
        )
    if max_bytes is None:
        return stream.read()
    if info.st_size > max_bytes:
        raise ValueError("visual input exceeds the supported size")
    raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError("visual input exceeds the supported size")
    return raw


def read_nofollow_bytes(
    dir_fd, filename, *, missing_ok=False, private=False, max_bytes=16_000_000,
):
    with open_regular_file(dir_fd, filename, missing_ok=missing_ok) as (stream, info):
        if stream is None:
            return None
        return read_visual_bytes(stream, info, private=private, max_bytes=max_bytes)


def identical_visual_files(input_dir, input_name, info, output_dir, output_name):
    target = regular_file_stat(output_dir, output_name)
    same_dir = os.path.samestat(os.fstat(input_dir), os.fstat(output_dir))
    return (same_dir and input_name == output_name) or (
        target is not None and os.path.samestat(info, target)
    )


def save_in_dir(dir_fd, filename, value):
    regular_file_stat(dir_fd, filename)
    temp_name = f".visual-{uuid4().hex}.tmp"
    fd = os.open(
        temp_name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
        0o600, dir_fd=dir_fd,
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        regular_file_stat(dir_fd, filename)
        os.replace(temp_name, filename, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        temp_name = None
        os.fsync(dir_fd)
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name, dir_fd=dir_fd)
            except FileNotFoundError:
                pass


def ordered_explicit_page_tie(entries, entry):
    if entry["version_key"][0] != "page" or not board_text(entry.get("class_version")):
        return entries
    observed = visual_instant(entry["observed_at"])
    page = canonical_page_timestamp(entry["page_timestamp"])
    positions = [
        index for index, scan in enumerate(entries)
        if scan["version_key"][0] == "page" and board_text(scan.get("class_version"))
        and scan["group"] == entry["group"] and scan["row_date"] == entry["row_date"]
        and visual_instant(scan["observed_at"]) == observed
        and canonical_page_timestamp(scan["page_timestamp"]) == page
    ]
    tied = [entries[index] for index in positions]
    if len({scan["class_version"] for scan in tied}) > 1:
        for index, scan in zip(positions, ordered_class_scans(tied)):
            entries[index] = scan
    return entries


def visual_observation_entry(args, observed, evidence):
    return evidence | {
        "report_date": args.day, "launch": args.launch, "slot": args.slot,
        "observed_at": observed.isoformat(),
    }


def archive_visual_observation(args, kind, observed, evidence):
    filename = "visual-evidence-pool.json"
    entry = visual_observation_entry(args, observed, evidence)
    start, end = visual_report_window(args.day)
    launched_at = visual_instant(args.launched_at)
    with (
        open_nofollow_dir(
            args.day, create_missing=True, parent_fd=args.state_dir_fd,
        ) as fd,
        locked_file_dir(fd, filename + ".lock"),
    ):
        formal_boards = formal_day_board_observations(
            fd, args.day, args.launch, launched_at,
        )
        raw = read_nofollow_bytes(
            fd, filename, missing_ok=True, private=True, max_bytes=None,
        )
        if raw is not None:
            pool = json.loads(raw)
            validate_visual_pool(
                pool, args.day, args.launch, start, end, launched_at,
                extra_boards=formal_boards,
            )
        else:
            pool = {
                "schema_version": 1, "report_date": args.day, "launch": args.launch,
                "board_observations": [], "member_observations": [],
            }
        updated = dict(pool)
        updated.setdefault("launched_at", args.launched_at)
        if entry not in pool[kind]:
            observations = [*pool[kind], entry]
            updated[kind] = (
                ordered_explicit_page_tie(observations, entry)
                if kind == "member_observations" else observations
            )
        if updated != pool:
            validate_visual_pool(
                updated, args.day, args.launch, start, end, launched_at,
                require_bound_launch=True, extra_boards=formal_boards,
            )
            save_in_dir(fd, filename, updated)
        return updated, entry


def visual_instant(value):
    stamp = confirmation_time(value)
    return datetime.fromisoformat(stamp).astimezone(TAIPEI) if stamp else None


def canonical_page_timestamp(value):
    parsed = visual_instant(value)
    return parsed.isoformat() if parsed is not None else value


SHORT_PAGE_TIME = re.compile(
    r"(?:(?:更新日期|更新时间)[:：]\s*)?(\d\d)[/-](\d\d)\s+(\d\d):(\d\d)"
)


def visual_page_time(displayed, normalized=None):
    clock = visual_instant(displayed)
    if normalized is None:
        return clock
    full = visual_instant(normalized)
    if clock is not None:
        return clock if clock == full else None
    if full is not None and isinstance(displayed, str):
        short = SHORT_PAGE_TIME.fullmatch(displayed.strip())
        if short and tuple(map(int, short.groups())) == (
            full.month, full.day, full.hour, full.minute,
        ):
            return full
    return None


def fresh_board_page_time(displayed, normalized, observed):
    page = visual_page_time(displayed, normalized)
    if normalized is not None or page is not None:
        return (page, True) if page is not None and page <= observed else (None, False)
    short = None
    if isinstance(displayed, str):
        short = SHORT_PAGE_TIME.fullmatch(displayed.strip())
    if short is None:
        return None, True
    month, day, hour, minute = map(int, short.groups())
    try:
        page = datetime(observed.year, month, day, hour, minute, tzinfo=TAIPEI)
        if page > observed and observed.month == 1 and month == 12:
            page = page.replace(year=observed.year - 1)
    except ValueError:
        return None, False
    return (page, True) if page <= observed else (None, False)


def formal_board_row(row, page_day):
    if not isinstance(row, dict):
        return False
    name, row_date = row.get("name"), valid_date(row.get("row_date"))
    return (
        board_text(name) and name == name.strip()
        and bool(row_date) and row_date <= page_day
        and strength_value(row.get("strength")) is not None
    )


def visual_board_row(row, page_day):
    return formal_board_row(row, page_day) and board_text(row.get("source"))


def page_time(board):
    return visual_page_time(board.get("page_timestamp"), board.get("page_time_iso"))


def full_board_rows(board, *, allow_missing_row_source=False):
    valid_row = formal_board_row if allow_missing_row_source else visual_board_row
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
            valid_row(row, page_day) for row in rows
        ):
            return []
        return rows
    return []


def board_archive_entry(
    board, page_timestamp, page_update, raw_publishable, full_rows,
    *, allow_missing_row_source=False,
):
    valid_row = formal_board_row if allow_missing_row_source else visual_board_row
    page_day = visual_instant(page_timestamp).date().isoformat()
    raw_rows = board.get("rows")
    raw_rows = raw_rows if isinstance(raw_rows, list) else []
    conflicts = duplicate_board_classes(raw_rows)
    rows, conflicting_rows = [], []
    for row in raw_rows:
        if not valid_row(row, page_day):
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


def applicable_class(board, row, report_day, observed):
    """Use the verified calendar for the original report day and parent market."""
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
            at = visual_instant(proof["observed_at"])
            if at is None or at > observed:
                return False
        return target is not None and valid_date(row.get("row_date")) == target
    except (AttributeError, TypeError, ValueError):
        return False


class FormalBoardReceipt(NamedTuple):
    proof: dict
    observed: datetime
    page: datetime
    completed: datetime | None
    acquisition: dict
    sha256: str
    summary_only: bool = False


FORMAL_HISTORY = "formal-board-history.json"
FORMAL_PROOF = "board-acquisition.json"
FORMAL_COMPLETION = "daily-completion.json"
FORMAL_SUCCESS = ("partial", "complete")
FORMAL_ACQUISITION_FIELDS = ("status", "visual_status", "method", "board_api_calls")


def validate_formal_receipt(
    proof, completion, digest, day, launch, launched_at, *, summary_only=False,
):
    if not isinstance(proof, dict) or not isinstance(completion, dict):
        return None
    acquisition = completion.get("acquisition")
    if not (
        completion.get("collection") in FORMAL_SUCCESS
        and isinstance(acquisition, dict)
        and acquisition.get("status") in FORMAL_SUCCESS
        and acquisition.get("visual_status") in FORMAL_SUCCESS
        and isinstance(digest, str) and re.fullmatch(r"[a-f0-9]{64}", digest)
        and acquisition.get("proof_sha256") == digest
        and completion.get("report_date") == proof.get("report_date") == day
        and board_text(proof.get("launch"))
        and completion.get("launch") == proof["launch"]
        and (launch is None or proof["launch"] == launch)
        and (proof.get("app"), proof.get("page"), proof.get("group"))
        == ("趋势动物Pro", "大类资产", "金融资产")
        and (
            summary_only or any(board_text(proof.get(key)) for key in (
                "page_evidence", "head_evidence", "source",
            ))
        )
        and proof.get("mode") == "fresh" and proof.get("attempted") is True
        and isinstance(proof.get("rows"), list)
    ):
        return None
    observed = visual_instant(proof.get("observed_at"))
    if observed is None:
        return None
    page, valid_page = fresh_board_page_time(
        proof.get("page_timestamp"), proof.get("page_time_iso"), observed,
    )
    completed = visual_instant(completion.get("completed_at"))
    start, end = visual_report_window(day)
    if not (
        valid_page and page is not None
        and start <= observed < end and (launched_at is None or observed >= launched_at)
        and ("completed_at" not in completion or completed is not None)
        and (completed is None or observed <= completed)
    ):
        return None
    return FormalBoardReceipt(
        proof | {"page_time_iso": page.isoformat()},
        observed, page, completed, acquisition, digest, summary_only,
    )


def load_formal_history(fd, day, launch):
    raw = read_nofollow_bytes(
        fd, FORMAL_HISTORY, missing_ok=True, private=True, max_bytes=None,
    )
    if raw is None:
        return None
    history = json.loads(raw)
    if not (
        isinstance(history, dict) and type(history.get("schema_version")) is int
        and history["schema_version"] in (1, 2) and history.get("report_date") == day
        and board_text(history.get("launch"))
        and (launch is None or history["launch"] == launch)
        and isinstance(history.get("receipts"), list)
        and all(isinstance(record, dict) for record in history["receipts"])
    ):
        raise ValueError("formal board history identity or schema mismatch")
    return history


def read_private_formal_file(fd, filename):
    raw = read_nofollow_bytes(
        fd, filename, missing_ok=True, private=True, max_bytes=None,
    )
    if raw is None:
        return None, None
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("invalid formal board receipt")
    return value, raw


def check_formal_acquisition(proof, completion, day, start):
    if "completed_at" not in completion and proof.get("hourly_comparison_members"):
        proof = proof | {"hourly_comparison_members": []}
    return fresh_board(
        proof, day, proof["launch"], start.isoformat(), completion.get("completed_at"),
        cutoff_supplied="completed_at" in completion,
    )


def verified_current_formal_api(proof, completion, acquisition, day, start):
    calls = proof.get("board_api_calls")
    checked = check_formal_acquisition(proof, completion, day, start)
    return (
        type(acquisition.get("board_api_calls")) is int
        and (calls is None or type(calls) is int)
        and all(
            checked.get(key) == acquisition.get(key)
            for key in (*FORMAL_ACQUISITION_FIELDS, "rows")
        )
    )


def private_formal_proof(fd):
    try:
        return read_private_formal_file(fd, FORMAL_PROOF)
    except (OSError, ValueError):
        return None, None


def current_formal_receipt(proof, raw, completion, day, launch, launched_at):
    digest = hashlib.sha256(raw).hexdigest() if raw is not None else None
    current = validate_formal_receipt(
        proof, completion, digest, day, launch, launched_at,
    )
    if current is not None and verified_current_formal_api(
        proof, completion, current.acquisition, day,
        launched_at or visual_report_window(day)[0],
    ):
        return current
    return None


def formal_receipt_key(digest, completed_at):
    completed = (
        completed_at if isinstance(completed_at, datetime)
        else visual_instant(completed_at)
    )
    return digest, completed.isoformat() if completed is not None else None


def formal_history_key(record):
    return formal_receipt_key(record.get("proof_sha256"), record.get("completed_at"))


def legacy_completion_receipt(completion, day, launch, launched_at):
    if not isinstance(completion, dict):
        return None
    acquisition = completion.get("acquisition")
    if not isinstance(acquisition, dict):
        return None
    rows, visual = acquisition.get("rows"), acquisition.get("visual_rows")
    method, calls = acquisition.get("method"), acquisition.get("board_api_calls")
    if not (
        acquisition.get("group") == "金融资产"
        and method in ("visual", "visual_api")
        and type(calls) is int and calls >= 0 and (method != "visual_api" or calls)
        and isinstance(rows, list) and isinstance(visual, list)
    ):
        return None
    observed = visual_instant(acquisition.get("observed_at"))
    if observed is None:
        return None
    display = acquisition.get("page_timestamp")
    page, valid_page = fresh_board_page_time(display, None, observed)
    if not valid_page or page is None:
        return None
    page_day = page.date().isoformat()
    if not all(
        formal_board_row(row, page_day)
        for row in (*rows, *visual)
    ) or duplicate_board_classes(rows) or duplicate_board_classes(visual):
        return None
    by_name = {row["name"]: row for row in rows}
    if (
        any(by_name.get(row["name"]) != row for row in visual)
        or (method == "visual" and rows != visual)
        or (acquisition.get("status") == "complete" and not rows)
    ):
        return None
    proof = {
        "report_date": day, "launch": completion.get("launch"), "mode": "fresh",
        "attempted": True, "app": "趋势动物Pro", "page": "大类资产",
        "group": "金融资产",
        "observed_at": observed.isoformat(), "page_timestamp": display,
        "page_time_iso": page.isoformat(),
        "board_version": acquisition.get("board_version", display),
        "rows": visual,
    }
    return validate_formal_receipt(
        proof, completion, acquisition.get("proof_sha256"), day, launch, launched_at,
        summary_only=True,
    )


def upgrade_history_record(record, version, current_raw):
    if version == 1 and "proof_raw" not in record:
        digest = record.get("proof_sha256")
        acquisition = record.get("acquisition")
        if (
            current_raw is None or hashlib.sha256(current_raw).hexdigest() != digest
            or not isinstance(acquisition, dict)
            or acquisition.get("proof_sha256") != digest
        ):
            return None
        record = {key: value for key, value in record.items() if key != "proof"}
        return record | {"proof_raw": current_raw.decode("utf-8"), "committed": True}
    return record


def checked_formal_history_proof(record):
    proof_raw = record.get("proof_raw")
    acquisition = record.get("acquisition")
    if not isinstance(proof_raw, str) or not isinstance(acquisition, dict):
        raise ValueError("formal board history digest mismatch")
    raw = proof_raw.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    if not digest == record.get("proof_sha256") == acquisition.get("proof_sha256"):
        raise ValueError("formal board history digest mismatch")
    return digest, json.loads(proof_raw.removeprefix("\ufeff"))


def checked_formal_history_summary(record):
    raw = record.get("completion_raw")
    if (
        not isinstance(raw, str)
        or hashlib.sha256(raw.encode("utf-8")).hexdigest()
        != record.get("completion_sha256")
    ):
        raise ValueError("formal board history digest mismatch")
    completion = json.loads(raw.removeprefix("\ufeff"))
    acquisition = (
        completion.get("acquisition") if isinstance(completion, dict) else None
    )
    if not isinstance(acquisition, dict) or formal_receipt_key(
        acquisition.get("proof_sha256"), completion.get("completed_at"),
    ) != formal_history_key(record):
        raise ValueError("formal board history digest mismatch")
    return completion


def staged_record_proven_by_completion(
    record, completion, day, launch, launched_at, start,
):
    if (
        record.get("committed") is not False
        or record.get("kind") == "legacy_completion_summary"
        or not isinstance(completion, dict)
    ):
        return None
    acquisition = completion.get("acquisition")
    if not isinstance(acquisition, dict) or (
        formal_history_key(record) != formal_receipt_key(
            acquisition.get("proof_sha256"), completion.get("completed_at"),
        )
    ):
        return None
    digest, proof = checked_formal_history_proof(record)
    receipt = validate_formal_receipt(
        proof, completion, digest, day, launch, launched_at,
    )
    if receipt is None:
        return None
    checked = check_formal_acquisition(proof, completion, day, start)
    if type(acquisition.get("board_api_calls")) is int and all(
        checked.get(field) == acquisition.get(field)
        for field in (*FORMAL_ACQUISITION_FIELDS, "rows")
    ):
        return receipt._replace(acquisition=checked)
    return None


def read_formal_board_receipts(day_dir_fd, day, launch=None, launched_at=None):
    history = load_formal_history(day_dir_fd, day, None)
    if history is not None and launch is not None and history["launch"] != launch:
        history = None
    start = launched_at or visual_report_window(day)[0]
    try:
        completion, _ = read_private_formal_file(day_dir_fd, FORMAL_COMPLETION)
    except (OSError, ValueError):
        completion = None
    proof, raw = private_formal_proof(day_dir_fd)
    current = current_formal_receipt(
        proof, raw, completion, day, launch, launched_at,
    )
    verified = (
        {formal_receipt_key(current.sha256, current.completed): current}
        if current is not None else {}
    )
    for stored in history["receipts"] if history is not None else ():
        record = upgrade_history_record(stored, history["schema_version"], raw)
        if record is None:
            continue
        key = formal_history_key(record)
        if record.get("kind") == "legacy_completion_summary":
            saved = checked_formal_history_summary(record)
            receipt = legacy_completion_receipt(
                saved, day, history["launch"], launched_at,
            )
        else:
            digest, proof = checked_formal_history_proof(record)
            receipt = validate_formal_receipt(
                proof, record, digest, day, history["launch"], launched_at,
            )
            if receipt is not None:
                checked = check_formal_acquisition(proof, record, day, start)
                if not all(
                    checked.get(field) == receipt.acquisition.get(field)
                    for field in FORMAL_ACQUISITION_FIELDS
                ):
                    continue
                receipt = receipt._replace(acquisition=checked)
        if record.get("committed", True) is not True:
            receipt = staged_record_proven_by_completion(
                record, completion, day, history["launch"], launched_at, start,
            )
        previous = verified.get(key)
        if receipt is not None and (
            previous is None or (previous.summary_only and not receipt.summary_only)
        ):
            verified[key] = receipt
    minimum = datetime.min.replace(tzinfo=TAIPEI)
    return sorted(
        verified.values(),
        key=lambda item: (
            item.observed, item.page, item.sha256, item.completed or minimum,
        ),
    )


def legacy_summary_observations(receipt, cutoff):
    board, observed, page, completed, acquisition, _, _ = receipt
    rows = [
        {key: row[key] for key in ("name", "strength", "row_date")}
        | {"_summary_only": True, "applicable": False}
        for row in board["rows"]
    ]
    entry = {
        key: board[key] for key in (
            "app", "page", "group", "report_date", "launch", "board_version",
        )
    } | {
        "observed_at": observed.isoformat(), "slot": visual_slot_at(observed),
        "page_timestamp": page.isoformat(),
        "page_timestamp_display": board["page_timestamp"],
        "rows": rows, "complete": False, "tail_seen": False, "summary_only": True,
    }
    calls = acquisition["board_api_calls"]
    if calls > 0:
        entry["formal_board_api_calls"] = calls
    if acquisition["visual_status"] == "complete":
        entry.update(roster_complete=True, roster_names=[row["name"] for row in rows])
        return [(page, observed, entry)]
    if acquisition["status"] != "complete":
        return [(page, observed, entry)]
    roster = {
        "roster_complete": True,
        "roster_names": [row["name"] for row in acquisition["rows"]],
    }
    if completed == observed:
        return [(page, observed, entry | roster)]
    visual = entry | {"formal_fallback_pending": True}
    if completed is None or (cutoff is not None and completed > cutoff):
        return [(page, observed, visual)]
    closure = entry | roster | {
        "observed_at": completed.isoformat(), "slot": visual_slot_at(completed),
        "rows": [],
        "formal_observed_at": observed.isoformat(), "formal_visual_rows": rows,
    }
    return [(page, observed, visual), (page, completed, closure)]


def formal_board_observations(receipt, *, cutoff=None):
    if cutoff is not None and receipt.observed > cutoff:
        return []
    if receipt.summary_only:
        return legacy_summary_observations(receipt, cutoff)
    board, observed, page, _, acquisition, _, _ = receipt
    day = board["report_date"]
    page_day = page.date().isoformat()
    conflicts = duplicate_board_classes(board["rows"])
    calendar_applicable = {
        row["name"] for row in board["rows"]
        if formal_board_row(row, page_day) and row["name"] not in conflicts
        and page.date() == observed.date() and row.get("indicator") == "green"
        and applicable_class(board, row, day, observed)
    }
    publishable = {
        row["name"] for row in board["rows"]
        if visual_board_row(row, page_day) and row["name"] in calendar_applicable
    }
    page_update = "updated" if page.date() == observed.date() else "stale"
    entry = board_archive_entry(
        board, page.isoformat(), page_update, publishable,
        full_board_rows(board, allow_missing_row_source=True),
        allow_missing_row_source=True,
    )
    entry.update(
        report_date=board["report_date"], launch=board["launch"],
        observed_at=observed.isoformat(),
        slot=observed.replace(minute=0, second=0, microsecond=0).isoformat(),
        complete=entry["complete"] and acquisition["visual_status"] == "complete",
    )
    for row in entry["rows"]:
        if not board_text(row.get("source")) and row["name"] in calendar_applicable:
            row["_applicable_without_source"] = True
    fallback, gaps = board.get("fallback"), board.get("gaps")
    fallback_at = (
        visual_instant(fallback.get("observed_at"))
        if isinstance(fallback, dict) else None
    )
    acquired_rows = acquisition.get("rows")
    calls = acquisition.get("board_api_calls")
    if not (
        acquisition.get("method") == "visual_api" and fallback_at is not None
        and isinstance(gaps, list) and isinstance(acquired_rows, list)
        and all(
            isinstance(row, dict) and board_text(row.get("name"))
            for row in acquired_rows
        )
    ):
        if type(calls) is int and calls > 0:
            entry["formal_board_api_calls"] = calls
        return [(page, observed, entry)]
    fallback_entry = entry | {
        "observed_at": fallback_at.isoformat(),
        "slot": fallback_at.replace(minute=0, second=0, microsecond=0).isoformat(),
        "formal_observed_at": observed.isoformat(),
        "formal_method": "visual_api", "formal_status": acquisition["status"],
        "formal_board_api_calls": calls, "formal_gaps": gaps,
        "formal_fallback": fallback, "formal_tail_seen": board.get("tail_seen"),
        "formal_coverage": acquisition["status"],
    }
    if acquisition["status"] == "complete":
        fallback_entry.update(
            roster_complete=True, roster_names=[row["name"] for row in acquired_rows],
        )
    if fallback_at == observed:
        return [(page, observed, fallback_entry)]
    fallback_entry.update(rows=[], formal_visual_rows=entry["rows"])
    fallback_entry.pop("conflicting_rows", None)
    fallback_entry.pop("conflicting_classes", None)
    visual = entry | {"complete": False, "formal_fallback_pending": True}
    observations = [(page, observed, visual)]
    if cutoff is None or fallback_at <= cutoff:
        observations.append((page, fallback_at, fallback_entry))
    return observations


def formal_day_board_observations(
    day_dir_fd, day, launch, launched_at=None, *, cutoff=None,
):
    return [
        entry
        for receipt in read_formal_board_receipts(day_dir_fd, day, launch, launched_at)
        for entry in formal_board_observations(receipt, cutoff=cutoff)
    ]


def board_observation_content(board):
    return (
        board["complete"], closed_board_roster(board),
        sorted(board["rows"], key=lambda row: row["name"]),
        sorted(board.get("conflicting_classes", ())),
        sorted(
            board.get("conflicting_rows", ()),
            key=lambda row: json.dumps(row, sort_keys=True),
        ),
    )


def merge_board_observations(boards, formal_observations):
    merged = list(boards)
    for page, observed, board in formal_observations:
        content = board_observation_content(board)
        metadata = {
            key: value for key, value in board.items() if key.startswith("formal_")
        }
        if not any(
            (other_page, at) == (page, observed)
            and board_observation_content(other) == content
            and all(other.get(key) == value for key, value in metadata.items())
            for other_page, at, other in merged
        ):
            merged.append((page, observed, board))
    return merged


def visual_candidate_strength(value):
    strength = strength_value(value)
    if strength is None:
        return False
    score = Decimal(strength)
    return score >= 80 or score < 20


def visual_member_record(row, observed_day):
    actual_date = valid_date(row.get("data_date"))
    if not (
        actual_date and actual_date <= observed_day
        and board_text(row.get("source")) and type(row.get("removed")) is bool
    ):
        return None
    record = {
        "removed": row["removed"], "data_date": actual_date, "source": row["source"],
    }
    if row["removed"]:
        return record
    strength, signals = strength_value(row.get("strength")), row.get("signals")
    if not (
        board_text(row.get("temperature")) and strength is not None
        and isinstance(signals, list) and all(board_text(signal) for signal in signals)
    ):
        return None
    return record | {
        "temperature": row["temperature"], "strength": strength,
        "signals": sorted(set(signals)),
    }


def same_member_fact(first, second):
    if (
        first["removed"] != second["removed"]
        or first["data_date"] != second["data_date"]
    ):
        return False
    if first["removed"]:
        return True
    first_strength = strength_value(first.get("strength"))
    second_strength = strength_value(second.get("strength"))
    return (
        first_strength is not None and second_strength is not None
        and Decimal(first_strength) == Decimal(second_strength)
        and first["temperature"] == second["temperature"]
        and sorted(set(first["signals"])) == sorted(set(second["signals"]))
    )


def validate_board_roster(entry, rows):
    complete = entry["complete"]
    roster_complete = entry.get("roster_complete", complete)
    if type(roster_complete) is not bool or (complete and not roster_complete):
        raise ValueError("invalid visual board roster")
    if not roster_complete:
        if "roster_names" in entry:
            raise ValueError("invalid visual board roster")
        return
    row_names = {row["name"] for row in rows}
    names = entry.get("roster_names")
    if names is None and complete:
        names = list(row_names)
    if not (
        isinstance(names, list) and names
        and all(board_text(name) and name == name.strip() for name in names)
        and len(set(names)) == len(names)
        and row_names <= set(names)
        and (not complete or len(names) == len(rows))
        and count_reconciled(entry, entry.get("header_count"), len(names))
        and (complete or not board_count_needs_reconciliation(entry, len(names)))
    ):
        raise ValueError("invalid visual board roster")


def validate_visual_board(entry, day, page_day, observed):
    rows = entry.get("rows")
    display_time = entry.get("page_timestamp_display") or entry.get("page_timestamp")
    if not (
        (entry.get("app"), entry.get("page"), entry.get("group"))
        == ("趋势动物Pro", "大类资产", "金融资产")
        and board_text(entry.get("page_evidence"))
        and board_text(entry.get("board_version"))
        and board_text(display_time)
        and isinstance(rows, list) and (not entry["complete"] or bool(rows))
        and all(visual_board_row(row, page_day) and type(row.get("applicable")) is bool
                for row in rows)
        and len({row["name"] for row in rows}) == len(rows)
    ):
        raise ValueError("invalid visual board observation")
    for row in rows:
        expected_applicable = (
            row.get("indicator") == "green" and page_day == observed.date().isoformat()
            and applicable_class(entry, row, day, observed)
        )
        if row["applicable"] is not expected_applicable:
            raise ValueError("unverified applicable board row")
    validate_board_roster(entry, rows)
    conflicts = entry.get("conflicting_classes", [])
    conflicting_rows = entry.get("conflicting_rows", [])
    if not (
        isinstance(conflicts, list)
        and all(board_text(name) and name == name.strip() for name in conflicts)
        and len(set(conflicts)) == len(conflicts)
        and not set(conflicts).intersection(row["name"] for row in rows)
        and (not conflicts or not (entry["complete"] or entry.get("roster_complete")))
        and isinstance(conflicting_rows, list)
        and all(
            visual_board_row(row, page_day) and row["name"] in conflicts
            and row.get("applicable") is False
            for row in conflicting_rows
        )
    ):
        raise ValueError("invalid visual board conflicts")


def validate_visual_members(entry, page_day, observed_day):
    class_day = valid_date(entry.get("row_date"))
    if not (
        board_text(entry.get("group")) and board_text(entry.get("source"))
        and class_day and class_day <= page_day
        and all(isinstance(entry.get(key), list) for key in VISUAL_MEMBER_LISTS)
    ):
        raise ValueError("invalid visual class observation")
    seen = set()
    for kind in VISUAL_MEMBER_LISTS:
        stale = kind == "stale_members"
        for row in entry[kind]:
            if not (
                isinstance(row, dict)
                and all(board_text(row.get(key)) for key in MEMBER_IDENTITY)
                and visual_member_record(row, observed_day) is not None
                and (row["data_date"] != class_day) == stale
                and (
                    not stale or (
                        row.get("status") == "stale_date"
                        and row.get("applicable") is False
                    )
                )
            ):
                raise ValueError("invalid visual member row")
            identity = tuple(row[key] for key in MEMBER_IDENTITY)
            if identity in seen:
                raise ValueError("conflicting visual member identity")
            seen.add(identity)
    conflicts = entry.get("conflicting_members", [])
    if not isinstance(conflicts, list) or (conflicts and entry["complete"]):
        raise ValueError("invalid visual member conflicts")
    for row in conflicts:
        if not isinstance(row, dict) or not all(
            board_text(row.get(key)) for key in MEMBER_IDENTITY
        ):
            raise ValueError("invalid visual member conflict identity")
        identity = tuple(row[key] for key in MEMBER_IDENTITY)
        if identity in seen:
            raise ValueError("duplicate visual member conflict identity")
        seen.add(identity)
    if entry["complete"] and not count_reconciled(
        entry, entry.get("member_count"), len(seen), allow_zero_visible=True,
    ):
        raise ValueError("invalid complete visual member count")


def board_class_version(row, page_timestamp):
    version = row.get("version")
    if board_text(version):
        return ["class", version]
    return ["page", canonical_page_timestamp(page_timestamp)]


def canonical_version_key(key):
    return ["page", canonical_page_timestamp(key[1])] if key[0] == "page" else key


def same_board_class_scope(
    completed_version_key, completed_page, completed_date,
    current_version_key, current_page, current_date,
):
    if completed_date != current_date or completed_version_key is None:
        return False
    if canonical_version_key(completed_version_key) == canonical_version_key(
        current_version_key,
    ):
        return True
    return current_version_key[0] == "page" and canonical_page_timestamp(
        completed_page,
    ) == canonical_page_timestamp(current_page)


def parent_row_eligible(row):
    return row["applicable"] and visual_candidate_strength(row["strength"])


def visual_slot_at(observed):
    return observed.replace(minute=0, second=0, microsecond=0).isoformat()


def index_verified_member_parent(parents, row, slot, page, observed):
    if parent_row_eligible(row):
        key = (
            canonical_page_timestamp(slot), canonical_page_timestamp(page),
            row["name"], row["row_date"], *board_class_version(row, page),
        )
        include_first(parents, key, observed)


def verified_timeline_parent_index(timeline):
    parents = {}
    for batch in timeline:
        slot = visual_slot_at(batch.at)
        for row in batch.rows.values():
            index_verified_member_parent(
                parents, row, slot, row["page_timestamp"], batch.at,
            )
    return parents


def verified_member_parent_index(boards):
    parents = verified_timeline_parent_index(reconcile_board_batches(boards))
    for _, observed, board in boards:
        for row in board["rows"]:
            index_verified_member_parent(
                parents, row, board["slot"], board["page_timestamp"], observed,
            )
    return parents


def has_verified_member_parent(parents, scan, observed):
    version_key = scan.get("version_key")
    if not (
        isinstance(version_key, list) and len(version_key) == 2
        and version_key[0] in ("class", "page") and board_text(version_key[1])
        and (version_key[0] != "class" or version_key[1] == scan.get("class_version"))
    ):
        return False
    slot = canonical_page_timestamp(visual_slot_at(observed))
    if "slot" in scan and canonical_page_timestamp(scan["slot"]) != slot:
        return False
    key = (
        slot, canonical_page_timestamp(scan["page_timestamp"]),
        scan["group"], scan["row_date"], *canonical_version_key(version_key),
    )
    return key in parents and parents[key] <= observed


def validate_member_parents(boards, scans):
    if not scans:
        return
    parents = verified_member_parent_index(boards)
    for _, observed, scan in scans:
        if not has_verified_member_parent(parents, scan, observed):
            raise ValueError("member observation lacks verified parent board")


def valid_visual_slot(slot_value, day, observed):
    slot = visual_instant(slot_value)
    start, end = visual_report_window(day)
    return (
        slot is not None and start <= slot < end
        and not (slot.minute or slot.second or slot.microsecond)
        and visual_report_day(slot) == day
        and slot <= observed < slot + timedelta(hours=1)
    )


def validate_visual_pool(
    pool, day, launch, start, end, launched_at=None, *,
    require_bound_launch=False, extra_boards=(),
):
    if not (
        isinstance(pool, dict)
        and type(pool.get("schema_version")) is int and pool["schema_version"] == 1
        and pool.get("report_date") == day and pool.get("launch") == launch
        and all(isinstance(pool.get(key), list) for key in VISUAL_OBSERVATIONS)
    ):
        raise ValueError("visual evidence pool identity or schema mismatch")
    if require_bound_launch or "launched_at" in pool:
        bound_launch = visual_instant(pool.get("launched_at"))
        if not (
            bound_launch and start <= bound_launch < end
            and (launched_at is None or launched_at == bound_launch)
        ):
            raise ValueError("visual evidence pool launch time mismatch")
        launched_at = bound_launch

    result = {}
    for kind in VISUAL_OBSERVATIONS:
        validated = []
        for entry in pool[kind]:
            if not (
                isinstance(entry, dict) and entry.get("report_date") == day
                and entry.get("launch") == launch
                and type(entry.get("complete")) is bool
            ):
                raise ValueError("visual observation identity or schema mismatch")
            observed = visual_instant(entry.get("observed_at"))
            page = visual_instant(entry.get("page_timestamp"))
            if not (observed and page and start <= observed < end and page <= observed):
                raise ValueError("visual observation is outside the report window")
            displayed = entry.get("page_timestamp_display")
            if displayed is not None and visual_page_time(
                displayed, entry["page_timestamp"],
            ) != page:
                raise ValueError("inconsistent page_timestamp_display")
            if not valid_visual_slot(entry.get("slot"), day, observed):
                raise ValueError("visual observation is outside its slot")
            if launched_at and observed < launched_at:
                raise ValueError("visual observation predates launch")
            if kind == "board_observations":
                validate_visual_board(entry, day, page.date().isoformat(), observed)
            else:
                validate_visual_members(
                    entry, page.date().isoformat(), observed.date().isoformat(),
                )
            validated.append((page, observed, entry))
        result[kind] = sorted(validated, key=lambda item: item[:2])
    validate_member_parents(
        [*result["board_observations"], *extra_boards], result["member_observations"],
    )
    return result


def include_first(seen, key, at):
    seen[key] = min(seen.get(key, at), at)


def observed_board_row(board, row):
    return row | {
        "observed_at": board["observed_at"],
        "page_timestamp": board["page_timestamp"],
        "page_timestamp_display": (
            board.get("page_timestamp_display") or board["page_timestamp"]
        ),
    }


def export_board(timeline):
    rows, partial_rows = {}, {}
    first, first_applicable = {}, {}
    last_complete = None
    for batch in timeline:
        complete = batch.board["complete"]
        if complete:
            last_complete = batch.board
            rows.clear()
            partial_rows.clear()
        destination = partial_rows if last_complete and not complete else rows
        for name in batch.conflicts:
            rows.pop(name, None)
            partial_rows.pop(name, None)
        if batch.present_roster is not None:
            for snapshot in (rows, partial_rows):
                for name in snapshot.keys() - batch.present_roster:
                    del snapshot[name]
        for name, row in batch.rows.items():
            include_first(first, name, batch.at)
            if row["applicable"]:
                include_first(first_applicable, name, batch.at)
            destination[name] = dict(row)
    for snapshot in (rows, partial_rows):
        for name, row in snapshot.items():
            row["first_observed_at"] = first[name].isoformat()
            at = first_applicable.get(name)
            row["first_applicable_at"] = at.isoformat() if at else None
    complete = bool(timeline and timeline[-1].board["complete"])
    status = "complete" if complete else "partial" if timeline else "empty"
    board = {
        "status": status, "complete": complete, "rows": list(rows.values()),
        "partial_rows": list(partial_rows.values()),
    }
    if last_complete:
        board["last_complete_observed_at"] = last_complete["observed_at"]
    return board, last_complete


def retain_prior_members(snapshot, prior):
    for identity, (kind, member, version) in snapshot.items():
        prior[identity] = member | version | {"prior_kind": kind}
    snapshot.clear()


def closed_board_roster(entry):
    if entry["complete"]:
        return {row["name"] for row in entry["rows"]}
    if entry.get("roster_complete"):
        return set(entry["roster_names"])
    return None


def board_row_scope(row):
    page = row["page_timestamp"]
    return board_class_version(row, page), page, row["row_date"]


def board_row_page_date(row):
    return canonical_page_timestamp(row["page_timestamp"]), row["row_date"]


class BoardBatch(NamedTuple):
    at: datetime
    board: dict
    roster: set | None
    present_roster: set | None
    conflicts: set
    rows: dict
    observed_rows: dict
    verified_page: datetime | None = None


def sourced_applicability_agrees(sourced, formal):
    return (
        sourced["applicable"] and board_text(sourced.get("source"))
        and not board_text(formal.get("source"))
        and formal.get("_applicable_without_source") is True
    )


def board_rows_agree(first, second):
    if first.get("_summary_only") is True or second.get("_summary_only") is True:
        return (
            board_row_page_date(first) == board_row_page_date(second)
            and Decimal(strength_value(first["strength"]))
            == Decimal(strength_value(second["strength"]))
        )
    return (
        (
            first["applicable"] == second["applicable"]
            or sourced_applicability_agrees(first, second)
            or sourced_applicability_agrees(second, first)
        )
        and first.get("market") == second.get("market")
        and first.get("indicator") == second.get("indicator")
        and Decimal(strength_value(first["strength"]))
        == Decimal(strength_value(second["strength"]))
        and (
            same_board_class_scope(*board_row_scope(first), *board_row_scope(second))
            or same_board_class_scope(*board_row_scope(second), *board_row_scope(first))
        )
    )


def reconciled_board_row(observations):
    row, _ = max(observations, key=lambda item: (
        not item[0].get("_summary_only", False),
        board_text(item[0].get("version")), board_text(item[0].get("source")),
        item[0]["applicable"], item[1],
        canonical_page_timestamp(item[0]["page_timestamp"]),
        json.dumps(item[0], sort_keys=True),
    ))
    compatible_sources = [
        candidate["source"] for candidate, _ in observations
        if (candidate["applicable"] and board_text(candidate.get("source"))
            and board_row_page_date(candidate) == board_row_page_date(row))
    ]
    if not row["applicable"] and compatible_sources:
        row = row | {"source": max(compatible_sources), "applicable": True}
    return {
        key: value for key, value in row.items()
        if key not in ("_applicable_without_source", "_summary_only")
    }


def representative_rows(original, rows_by_name, valid_names):
    page = canonical_page_timestamp(original["page_timestamp"])
    return [
        reconciled_board_row([
            observation for observation in rows_by_name[name]
            if canonical_page_timestamp(observation[0]["page_timestamp"]) == page
        ])
        for row in original["rows"] if (name := row["name"]) in valid_names
    ]


def fallback_board_conflicts(boards, rows_by_name):
    facts, conflicts = {}, set()
    for board in boards:
        fallback = board.get("formal_fallback")
        if fallback is None:
            continue
        for row in fallback["rows"]:
            name, field = row["name"].strip(), row["field"]
            value = row["row_date"], Decimal(strength_value(row[field]))
            fact = fallback["version"], value
            if facts.setdefault((name, field), fact) != fact or any(
                (visual["row_date"], Decimal(strength_value(visual[field]))) != value
                for visual, _ in rows_by_name.get(name, ())
            ):
                conflicts.add((name, field))
    return {name for name, _ in conflicts}, conflicts


def retained_fallback_fields(boards, conflicts, field_conflicts, page, board_version):
    retained = {}
    for board in boards:
        fallback, gaps = board.get("formal_fallback"), board.get("formal_gaps")
        if (
            canonical_page_timestamp(board["page_timestamp"]) != page
            or board.get("board_version") != board_version
            or fallback is None or fallback.get("version") != board_version
            or gaps is None
        ):
            continue
        by_gap = {key: gap for gap in gaps if (key := board_gap_key(gap)) is not None}
        for row in fallback["rows"]:
            name, field = row["name"].strip(), row["field"]
            if name not in conflicts and (name, field) not in field_conflicts:
                gap = by_gap[board_gap_key(row)]
                retained.setdefault((name, field), (row, gap, fallback, board))
    if not retained:
        return {}
    evidence = [item for _, item in sorted(retained.items())]
    _, _, base, _ = evidence[0]
    multisource = len({
        (row.get("source", fallback["source"]),
         row.get("authorization", fallback["authorization"]))
        for row, _, fallback, _ in evidence
    }) > 1
    return {
        "formal_method": "visual_api",
        "formal_board_api_calls": max(
            board["formal_board_api_calls"] for _, _, _, board in evidence
        ),
        "formal_fallback": base | {"rows": [
            {"source": fallback["source"], "authorization": fallback["authorization"]}
            | row if multisource else row
            for row, _, fallback, _ in evidence
        ]},
        "formal_gaps": [gap for _, gap, _, _ in evidence],
    }


def board_batch_evidence(boards):
    closed_rosters = [
        roster for board in boards if (roster := closed_board_roster(board)) is not None
    ]
    closed_pages = {
        visual_instant(board["page_timestamp"])
        for board in boards if closed_board_roster(board) is not None
    }
    rows_by_name = {}
    for board in boards:
        for row in board["rows"]:
            observation = observed_board_row(board, row), board["complete"]
            rows_by_name.setdefault(row["name"], []).append(observation)
        for row in board.get("conflicting_rows", ()):
            rows_by_name.setdefault(row["name"], []).append((
                observed_board_row(board, row), False,
            ))
    visual_conflicts = {
        name for name, observations in rows_by_name.items()
        if any(name not in roster for roster in closed_rosters)
        or any(
            not board_rows_agree(first, second)
            for (first, _), (second, _) in combinations(observations, 2)
        )
    }
    for board in boards:
        visual_conflicts.update(board.get("conflicting_classes", ()))
    fallback_conflicts, field_conflicts = fallback_board_conflicts(boards, rows_by_name)
    roster_conflicts = set()
    for first, second in combinations(closed_rosters, 2):
        roster_conflicts.update(first ^ second)
    for board in boards:
        fallback = board.get("formal_fallback")
        if fallback is None:
            continue
        for row in fallback["rows"]:
            name = row["name"].strip()
            if any(name not in roster for roster in closed_rosters):
                roster_conflicts.add(name)
    conflicts = visual_conflicts | fallback_conflicts | roster_conflicts
    non_fallback_conflicts = visual_conflicts | roster_conflicts
    return (
        closed_rosters, closed_pages, rows_by_name, conflicts,
        non_fallback_conflicts, field_conflicts,
    )


def board_batch_clock_page(boards, closed_pages, conflicts):
    if len(closed_pages) == 1:
        return next(iter(closed_pages))
    if not closed_pages and not conflicts:
        pages = {visual_instant(board["page_timestamp"]) for board in boards}
        if len(pages) == 1:
            return next(iter(pages))
    return None


def drop_superseded_boards(boards, at, max_verified_page, max_seen_page):
    direct, delayed = [], []
    for board in boards:
        page = visual_instant(board["page_timestamp"])
        if max_verified_page is not None and page < max_verified_page:
            continue
        formal_at = visual_instant(board.get("formal_observed_at"))
        if formal_at is not None and formal_at < at:
            if max_seen_page is None or page >= max_seen_page:
                delayed.append(board)
        else:
            direct.append(board)
    if not direct or not delayed:
        return direct + delayed
    _, closed_pages, _, conflicts, _, _ = board_batch_evidence(direct)
    direct_floor = (
        min(closed_pages) if closed_pages
        else board_batch_clock_page(direct, closed_pages, conflicts)
    )
    return direct + [
        board for board in delayed
        if direct_floor is None
        or visual_instant(board["page_timestamp"]) >= direct_floor
    ]


def reconcile_board_batches(board_entries):
    by_time = {}
    for _, at, board in board_entries:
        by_time.setdefault(at, []).append(board)
    timeline, unresolved = [], {}
    max_verified_page = max_seen_page = None
    for at, boards in sorted(by_time.items()):
        boards = drop_superseded_boards(boards, at, max_verified_page, max_seen_page)
        if not boards:
            continue
        if len(boards) > 1:
            boards.sort(reverse=True, key=lambda board: (
                board["complete"], closed_board_roster(board) is not None,
                canonical_page_timestamp(board["page_timestamp"]),
                json.dumps(board, sort_keys=True),
            ))
        (
            closed_rosters, closed_pages, rows_by_name, conflicts,
            non_fallback_conflicts, field_conflicts,
        ) = board_batch_evidence(boards)
        verified_page = next(iter(closed_pages)) if len(closed_pages) == 1 else None
        if verified_page is not None and (
            max_verified_page is None or verified_page > max_verified_page
        ):
            max_verified_page = verified_page
        clock_page = board_batch_clock_page(boards, closed_pages, conflicts)
        if clock_page is not None and (
            max_seen_page is None or clock_page > max_seen_page
        ):
            max_seen_page = clock_page
        roster = closed_rosters[0] if closed_rosters and not conflicts else None
        present_roster = (
            set().union(*closed_rosters, rows_by_name, conflicts) if closed_rosters
            else None
        )

        for name in conflicts:
            versioned_scopes = unresolved.setdefault(name, set())
            versioned_scopes.update(
                board_row_page_date(row)
                for row, _ in rows_by_name.get(name, ())
                if board_text(row.get("version"))
            )
        if present_roster is not None:
            for name in unresolved.keys() - present_roster:
                del unresolved[name]

        rows = {}
        for name, observations in rows_by_name.items():
            if name in conflicts:
                continue
            row = reconciled_board_row(observations)
            if name in unresolved:
                if (
                    not board_text(row.get("version"))
                    and board_row_page_date(row) in unresolved[name]
                ):
                    continue
                del unresolved[name]
            rows[name] = row

        complete_boards = [board for board in boards if board["complete"]]
        complete = (
            bool(complete_boards) and roster is not None and not unresolved
            and len({
                canonical_page_timestamp(board["page_timestamp"])
                for board in complete_boards
            }) == 1
        )
        if complete:
            original = complete_boards[0]
            representative = original | {
                "rows": representative_rows(original, rows_by_name, rows),
            }
        elif len(boards) == 1 and not unresolved:
            original = boards[0]
            representative = original | {
                "rows": representative_rows(original, rows_by_name, rows),
            }
        else:
            original = boards[0]
            representative = original | {
                "complete": False, "roster_complete": roster is not None,
                "rows": representative_rows(original, rows_by_name, rows),
            }
            representative.pop("roster_names", None)
            if roster is not None:
                representative["roster_names"] = sorted(roster)
        observed_rows = {
            name: [row for row, _ in observations]
            for name, observations in rows_by_name.items()
        }
        if conflicts or len(closed_pages) > 1:
            representative = {
                key: value for key, value in representative.items()
                if not key.startswith("formal_") or key in (
                    "formal_board_api_calls", "formal_observed_at",
                    "formal_visual_rows",
                )
            }
            if "formal_visual_rows" in representative:
                representative["formal_visual_rows"] = [
                    row for row in representative["formal_visual_rows"]
                    if row["name"] not in conflicts
                ]
        elif any(board.get("formal_fallback_pending") for board in boards):
            representative["formal_fallback_pending"] = True
        if (
            len(closed_pages) <= 1 and not complete and (conflicts or len(boards) > 1)
            and any(board.get("formal_fallback") for board in boards)
        ):
            for key in ("formal_fallback", "formal_gaps", "formal_method"):
                representative.pop(key, None)
            representative.update(retained_fallback_fields(
                boards, non_fallback_conflicts, field_conflicts,
                canonical_page_timestamp(original["page_timestamp"]),
                original.get("board_version"),
            ))
        timeline.append(BoardBatch(
            at, representative, roster, present_roster, conflicts, rows, observed_rows,
            verified_page,
        ))
    return timeline


def effective_parent_at(timeline, name, limit_at):
    state = ("none",)
    removed_at = None
    superseded = {}
    seen_versions = {}
    for batch in timeline:
        if batch.at > limit_at:
            break
        observations = batch.observed_rows.get(name, ())
        if name in batch.conflicts or (
            state[0] == "ambiguous" and name not in batch.rows and observations
        ):
            for row in observations:
                version = row.get("version")
                if board_text(version):
                    key = board_row_page_date(row)
                    seen_versions.setdefault(key, set()).add(version)
            at = batch.at if name in batch.conflicts else state[1]
            state = ("ambiguous", at, observations)
        elif name in batch.rows:
            row = batch.rows[name]
            key = board_row_page_date(row)
            version = row.get("version")
            previous = state[1] if state[0] == "present" else None
            if (
                batch.board.get("summary_only") is True and previous is not None
                and board_rows_agree(previous, row | {"_summary_only": True})
            ):
                continue
            previous_version = (
                previous.get("version")
                if previous is not None and board_row_page_date(previous) == key
                else None
            )
            inherited = not board_text(version) and board_text(previous_version)
            if board_text(version):
                seen = seen_versions.setdefault(key, set())
                excluded = superseded.setdefault(key, set())
                excluded.update(seen - {version})
                excluded.discard(version)
                seen.add(version)
            elif inherited:
                row = row | {"version": previous_version}
            excluded = () if board_text(row.get("version")) else superseded.get(key, ())
            state = ("present", row, removed_at, frozenset(excluded), inherited)
        elif batch.present_roster is not None:
            if name not in batch.present_roster:
                removed_at = batch.at
                state = ("removed", removed_at)
            elif state[0] in ("removed", "row_pending"):
                state = ("row_pending", batch.board, removed_at)
    return state


def next_resolved_parent(timeline, name, after_at):
    for batch in timeline:
        if batch.at <= after_at:
            continue
        if name in batch.conflicts:
            return "ambiguous", batch.at
        if name in batch.rows:
            return "present", batch.rows[name], None
        if batch.present_roster is not None and name not in batch.present_roster:
            return "removed", batch.at
    return "ambiguous", after_at


def board_timeline_broke_scope(
    timeline, name, scope, start, end, *, inclusive_end=True,
):
    for batch in timeline:
        at = batch.at
        if at < start:
            continue
        if at > end or (at == end and not inclusive_end):
            break
        if batch.present_roster is not None and name not in batch.present_roster:
            return True
        if at > start and name in batch.conflicts:
            return True
        row = batch.rows.get(name)
        if row is not None and not same_board_class_scope(
            *scope, *board_row_scope(row),
        ):
            return True
    return False


def scan_matches_parent_scope(scan_scope, row, *, inherited):
    if inherited and scan_scope[0][0] == "page":
        page, row_date = board_row_page_date(row)
        return same_board_class_scope(*scan_scope, ["page", page], page, row_date)
    return same_board_class_scope(*scan_scope, *board_row_scope(row))


def parent_scope_update(entry, parent, timeline, *, stale_scan=False):
    kind = parent[0]
    if kind == "removed":
        return {
            "status": "removed_from_board", "complete": False,
            "removed_by_board_at": parent[1].isoformat(),
        }
    if kind == "row_pending":
        _, board, removed_at = parent
        return {
            "status": "pending_rescan", "complete": False,
            "board_row_pending": True,
            "page_timestamp": board["page_timestamp"],
            "page_timestamp_display": (
                board.get("page_timestamp_display") or board["page_timestamp"]
            ),
            "board_observed_at": board["observed_at"],
            "removed_by_board_at": removed_at.isoformat(),
        }
    if kind == "ambiguous":
        return {
            "status": "pending_rescan", "complete": False, "board_scope_conflict": True,
            "board_observed_at": parent[1].isoformat(),
        }
    if kind == "none":
        return {}
    _, row, removed_at, _, inherited = parent
    observed = visual_instant(entry["observed_at"])
    row_observed = visual_instant(row["observed_at"])
    reentered = removed_at is not None and (stale_scan or removed_at >= observed)
    target_scope = board_row_scope(row)
    completed_scope = member_scan_scope(entry)
    if (
        not stale_scan and row["applicable"] and not reentered
        and scan_matches_parent_scope(completed_scope, row, inherited=inherited)
        and (
            row_observed <= observed
            or not board_timeline_broke_scope(
                timeline, entry["group"], completed_scope, observed, row_observed,
                inclusive_end=False,
            )
        )
    ):
        return {}
    update = {
        "status": "pending_rescan", "complete": False,
        "row_date": row["row_date"], "version_key": target_scope[0],
        "page_timestamp": row["page_timestamp"],
        "page_timestamp_display": row["page_timestamp_display"],
        "class_version": row.get("version"),
        "board_observed_at": row["observed_at"],
    }
    if not row["applicable"]:
        update.update(status="parent_not_applicable", applicable=False)
    if reentered:
        update["removed_by_board_at"] = removed_at.isoformat()
    return update


def member_scan_scope(scan):
    version = scan.get("class_version")
    key = (
        ["class", version] if board_text(version)
        else canonical_version_key(scan["version_key"])
    )
    return key, scan["page_timestamp"], scan["row_date"]


def scopes_compatible(scans):
    return all(
        same_board_class_scope(*first, *second)
        or same_board_class_scope(*second, *first)
        for first, second in combinations(map(member_scan_scope, scans), 2)
    )


def class_scan_members(scan):
    version = {
        key: scan.get(key) for key in ("row_date", "version_key", "class_version")
    }
    for kind in VISUAL_MEMBER_LISTS:
        for row in scan[kind]:
            identity = tuple(row[key] for key in MEMBER_IDENTITY)
            member = row | {"observed_at": scan["observed_at"]}
            yield identity, (kind, member, version)


def class_scan_metadata(scan, complete):
    entry = {
        key: value for key, value in scan.items()
        if key not in (*VISUAL_MEMBER_LISTS, "formal_comparison", "conflict_only")
    }
    entry["complete"] = complete
    if not complete:
        entry["status"] = "partial"
    return entry


def member_conflict_rows(conflicts):
    return [
        dict(zip(MEMBER_IDENTITY, identity), observed_at=at, status="conflicting")
        for identity, at in sorted(conflicts.items())
    ]


def reconcile_compatible_scans(scans):
    normal = [scan for scan in scans if not scan.get("conflict_only")]
    merged, conflicts = {}, set()
    complete_sets = []
    for scan in normal:
        conflicts.update(
            tuple(row[field] for field in MEMBER_IDENTITY)
            for row in scan.get("conflicting_members", ())
        )
        identities = set()
        for identity, observation in class_scan_members(scan):
            kind, member, _ = observation
            identities.add((identity, kind))
            old_kind, old_member, _ = merged.setdefault(identity, observation)
            if old_kind != kind or not same_member_fact(old_member, member):
                conflicts.add(identity)
        if scan["complete"] or scan.get("roster_closed") is True:
            complete_sets.append(identities)
    merged_set = {(identity, kind) for identity, (kind, _, _) in merged.items()}
    for identities in complete_sets:
        conflicts.update(identity for identity, _ in merged_set - identities)
    for scan in scans:
        if not scan.get("conflict_only"):
            continue
        conflicts.update(
            identity for row in scan.get("conflicting_members", ())
            if (identity := tuple(row[field] for field in MEMBER_IDENTITY)) in merged
        )
        for identity, (kind, member, _) in class_scan_members(scan):
            old = merged.get(identity)
            if old is not None and (
                old[0] != kind or not same_member_fact(old[1], member)
            ):
                conflicts.add(identity)
    for identity in conflicts:
        merged.pop(identity, None)
    roster_closed = bool(complete_sets)
    complete = any(scan["complete"] for scan in normal) and not conflicts
    return class_scan_metadata(normal[0], complete), merged, conflicts, roster_closed


def ordered_class_scans(scans):
    # Prefer complete evidence, then choose stable metadata and row provenance.
    return sorted(
        scans, reverse=True, key=lambda scan: (
            not scan.get("conflict_only", False), scan["complete"],
            canonical_page_timestamp(scan["page_timestamp"]),
            member_scan_scope(scan)[0][0] == "class", scan.get("source") or "",
            json.dumps(scan, sort_keys=True),
        ),
    ) if len(scans) > 1 else scans


def raw_scan_conflicts(scans, raw_last, parent=None):
    key, page, row_date = member_scan_scope(raw_last)
    keys = [key]
    page_date = canonical_page_timestamp(page), row_date
    same_page_parent = (
        parent is not None and parent[0] == "present"
        and board_row_page_date(parent[1]) == page_date
    )
    parent_version = parent[1].get("version") if same_page_parent else None
    if not board_text(parent_version):
        parent_version = None
    excluded = parent[3] if same_page_parent else frozenset()
    explicit = {
        scope[0][1] for scan in scans
        if (scope := member_scan_scope(scan))[0][0] == "class"
        and not scan.get("conflict_only")
        and scope[0][1] not in excluded
        and board_row_page_date(scan) == page_date
    }
    if key[0] == "class":
        if key[1] not in excluded and (
            parent_version == key[1] or (parent_version is None and len(explicit) <= 1)
        ):
            keys.append(["page", page_date[0]])
    elif parent_version is not None:
        keys.append(["class", parent_version])
    elif len(explicit) == 1:
        version, = explicit
        keys.append(["class", version])
    comparable = [
        scan for scan in scans
        if scan["row_date"] == row_date and member_scan_scope(scan)[0] in keys
    ]
    return reconcile_compatible_scans(comparable)[2]


def prior_scan_members(scans):
    for scan in scans:
        if scan.get("conflict_only"):
            continue
        for identity, (kind, member, version) in class_scan_members(scan):
            yield identity, member | version | {"prior_kind": kind}


def retain_stale_members(scans, snapshot, prior, first_by_identity, observed):
    for identity, member in prior_scan_members(scans):
        include_first(first_by_identity, identity, observed)
        if identity not in snapshot:
            prior[identity] = member


def reconcile_class_scans(scans, target_row=None):
    scans = ordered_class_scans(scans)
    normal = [scan for scan in scans if not scan.get("conflict_only")]
    probes = [scan for scan in scans if scan.get("conflict_only")]
    if scopes_compatible(normal):
        comparisons = normal + [
            scan for scan in probes if scopes_compatible([*normal, scan])
        ]
        entry, merged, conflicts, roster_closed = reconcile_compatible_scans(
            comparisons,
        )
        return entry, merged, conflicts, [], True, roster_closed

    matching, prior_scans = [], []
    if target_row is not None:
        target_scope = board_row_scope(target_row)
        for scan in normal:
            if same_board_class_scope(*member_scan_scope(scan), *target_scope):
                matching.append(scan)
            else:
                prior_scans.append(scan)
    scope_resolved = bool(matching) and scopes_compatible(matching)
    if scope_resolved:
        comparisons = matching + [
            scan for scan in probes if scopes_compatible([*matching, scan])
        ]
        entry, merged, conflicts, roster_closed = reconcile_compatible_scans(
            comparisons,
        )
        entry.update(complete=False, status="partial")
    else:
        entry, merged, conflicts = class_scan_metadata(scans[0], False), {}, set()
        prior_scans = normal
        roster_closed = False
    prior_rows = list(prior_scan_members(prior_scans))
    return entry, merged, conflicts, prior_rows, scope_resolved, roster_closed


def partition_member_scans(scans, parent, resolved_parent=None):
    if parent[0] == "none":
        return scans, []
    ambiguous = parent[0] == "ambiguous"
    target = resolved_parent if ambiguous else parent
    if target is None or target[0] != "present" or not parent_row_eligible(target[1]):
        return [], scans
    excluded = () if ambiguous else parent[3]
    inherited = not ambiguous and parent[4]
    live, stale = [], []
    for scan in scans:
        scan_scope = member_scan_scope(scan)
        kind, version = scan_scope[0]
        matches = (
            not (kind == "class" and version in excluded)
            and scan_matches_parent_scope(scan_scope, target[1], inherited=inherited)
            and (not ambiguous or any(
                parent_row_eligible(row)
                and same_board_class_scope(*scan_scope, *board_row_scope(row))
                for row in parent[2]
            ))
        )
        destination = live if matches else stale
        destination.append(scan)
    if live and all(scan.get("conflict_only") for scan in live):
        stale.extend(live)
        live = []
    return live, stale


def live_member_scan(scan, timeline):
    at = visual_instant(scan["observed_at"])
    name = scan["group"]
    parent = effective_parent_at(timeline, name, at)
    resolved = (
        next_resolved_parent(timeline, name, at) if parent[0] == "ambiguous" else None
    )
    return bool(partition_member_scans([scan], parent, resolved)[0])


def export_classes(entries, timeline):
    classes, first, members_by_group, first_members = {}, {}, {}, {}
    prior_by_group, conflicts_by_group = {}, {}
    last_complete, latest_scan = {}, {}
    cutoff_at = timeline[-1].at if timeline else None
    batches = {}
    for _, observed, entry in entries:
        batches.setdefault((observed, entry["group"]), []).append(entry)
    cutoff_parents = {
        name: effective_parent_at(timeline, name, cutoff_at)
        for name in {name for _, name in batches}
    }
    for (observed, name), scans in sorted(batches.items()):
        raw_last = ordered_class_scans(scans)[0]
        parent = effective_parent_at(timeline, name, observed)
        latest_scan[name] = raw_last, raw_scan_conflicts(scans, raw_last, parent)
        resolved_parent = (
            next_resolved_parent(timeline, name, observed)
            if parent[0] == "ambiguous" else None
        )
        live, stale = partition_member_scans(scans, parent, resolved_parent)
        include_first(first, name, observed)
        first_by_identity = first_members.setdefault(name, {})
        snapshot = members_by_group.setdefault(name, {})
        prior = prior_by_group.setdefault(name, {})
        if stale:
            stale = ordered_class_scans(stale)
        if not live:
            retain_stale_members(stale, snapshot, prior, first_by_identity, observed)
            continue
        cutoff_parent = cutoff_parents[name]
        target_row = cutoff_parent[1] if cutoff_parent[0] == "present" else None
        (
            entry, merged, batch_conflicts, prior_rows, scope_resolved, roster_closed,
        ) = reconcile_class_scans(live, target_row)
        conflicts = conflicts_by_group.setdefault(name, {})
        previous = classes.get(name)
        if entry["complete"]:
            # A complete scan supersedes all previous membership for this group.
            snapshot.clear()
            prior.clear()
            conflicts.clear()
            last_complete[name] = entry["observed_at"]
        elif previous:
            previous_at = visual_instant(previous["observed_at"])
            previous_scope = member_scan_scope(previous)
            if (
                not scope_resolved
                or not same_board_class_scope(
                    *previous_scope, *member_scan_scope(entry),
                )
                or board_timeline_broke_scope(
                    timeline, name, previous_scope, previous_at, observed,
                )
            ):
                retain_prior_members(snapshot, prior)
                conflicts.clear()
        if roster_closed and not entry["complete"]:
            snapshot.clear()
            conflicts.clear()

        for identity, member in prior_rows:
            include_first(first_by_identity, identity, observed)
            prior[identity] = member
        for identity, member in merged.items():
            include_first(first_by_identity, identity, observed)
            prior.pop(identity, None)
            conflicts.pop(identity, None)
            snapshot[identity] = member
        for identity in batch_conflicts:
            include_first(first_by_identity, identity, observed)
            snapshot.pop(identity, None)
            conflicts[identity] = observed.isoformat()
        retain_stale_members(stale, snapshot, prior, first_by_identity, observed)
        classes[name] = entry
    active, historical = {}, {}
    for name in sorted(latest_scan):
        raw_last, raw_conflicts = latest_scan[name]
        stale_scan = name not in classes
        entry = raw_last if stale_scan else classes[name]
        snapshot = members_by_group.get(name, {})
        prior = prior_by_group.get(name, {})
        conflicts = conflicts_by_group.get(name, {})
        scope_update = parent_scope_update(
            entry, cutoff_parents[name], timeline, stale_scan=stale_scan,
        )
        if scope_update:
            retain_prior_members(snapshot, prior)
            conflicts.clear()
            entry = {
                **{key: raw_last[key] for key in (
                    "report_date", "launch", "group", "observed_at",
                )},
                **scope_update,
                "last_scan": {
                    key: raw_last[key] for key in (
                        "slot", "observed_at", "page_timestamp",
                        "page_timestamp_display",
                        "row_date", "class_version", "version_key", "source",
                        "member_count", "tail_seen", "tail_evidence", "complete",
                        *RECONCILIATION_FIELDS,
                    ) if key in raw_last
                },
            }
            if raw_conflicts:
                entry["last_scan_conflicts"] = member_conflict_rows({
                    identity: raw_last["observed_at"] for identity in raw_conflicts
                })
        entry["first_observed_at"] = first[name].isoformat()
        if name in last_complete:
            entry["last_complete_observed_at"] = last_complete[name]
        entry["members"], entry["stale_members"] = [], []
        for identity, (kind, member, _) in snapshot.items():
            member["first_observed_at"] = first_members[name][identity].isoformat()
            entry[kind].append(member)
        entry["prior_version_members"] = [
            member | {"first_observed_at": first_members[name][identity].isoformat()}
            for identity, member in prior.items()
        ]
        if conflicts:
            entry.update(complete=False, status="partial")
        entry["conflicting_members"] = member_conflict_rows(conflicts)
        destination = (
            historical if scope_update.get("status") == "removed_from_board" else active
        )
        destination[name] = entry
    return active, historical


def visual_member_scope(proof):
    return proof.get("page") == "class_components" and board_text(proof.get("source"))


def verified_members(proof, row_date, observed_date=None):
    return verified_members_with_conflicts(proof, row_date, observed_date)[:3]


def verified_members_with_conflicts(proof, row_date, observed_date=None):
    if observed_date is None:
        observed = visual_instant(proof.get("observed_at"))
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
        page_dt, page_valid = fresh_board_page_time(
            proof["page_timestamp"], proof.get("page_time_iso"), at,
        )
        if not page_valid:
            return None
    else:
        page_dt = visual_instant(proof.get("page_time_iso"))
    if (
        ("page_time_iso" in proof and visual_instant(proof["page_time_iso"]) is None)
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
        and (key[0] != "page" or visual_instant(key[1]) == visual_instant(page))
    ):
        return None
    class_version = proof.get("class_version")
    if key[0] == "class" and board_text(class_version) and class_version != key[1]:
        return None
    return member_scan_scope(proof | {
        "version_key": key, "page_timestamp": page,
        "row_date": own_date or row_date,
    })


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


def comparison_member_proof(scan):
    proof = scan | {
        "page": "class_components",
        "page_timestamp": scan.get("page_timestamp_display") or scan["page_timestamp"],
        "page_time_iso": scan["page_timestamp"],
        "members": scan["members"] + scan["stale_members"],
    }
    if not scan["complete"]:
        proof["tail_seen"] = False
        proof.pop("tail_reconciled", None)
        proof.pop("reconciliation_evidence", None)
    return proof


def formal_comparison_scans(receipts, cutoff, launched_at):
    for receipt in receipts:
        if receipt.observed > cutoff:
            continue
        board = receipt.proof
        start, end = visual_report_window(board["report_date"])
        if launched_at is not None:
            start = max(start, launched_at)
        page_day = receipt.page.date().isoformat()
        conflicts = duplicate_board_classes(board["rows"])
        rows = {
            row["name"]: row for row in board["rows"]
            if formal_board_row(row, page_day) and row["name"] not in conflicts
        }
        proofs = board.get("hourly_comparison_members")
        for proof in proofs if isinstance(proofs, list) else ():
            if not (
                isinstance(proof, dict) and visual_member_scope(proof)
                and isinstance(proof.get("members"), list)
                and (proof.get("complete") is None or type(proof["complete"]) is bool)
                and board_text(proof.get("group"))
            ):
                continue
            row = rows.get(proof["group"])
            at = visual_instant(proof.get("observed_at"))
            if (
                row is None or at is None or not start <= at < end or at > cutoff
                or (receipt.completed is not None and at > receipt.completed)
            ):
                continue
            page = receipt.page.isoformat()
            scope = comparison_proof_scope(
                proof, board, row["row_date"], at, earlier=at < receipt.observed,
            )
            if scope is None or not same_board_class_scope(
                *scope, board_class_version(row, page), page, row["row_date"],
            ):
                continue
            version, proof_page, row_date = scope
            snapshot = comparison_snapshot(proof, row_date)
            result = {
                key: proof[key] for key in (
                    "group", "observed_at", "slot", "source", "member_count",
                    "tail_seen", "tail_evidence", "members", "roster_closed",
                    "conflicting_members", *RECONCILIATION_FIELDS,
                ) if key in proof
            } | {
                "page": "class_components", "report_date": board["report_date"],
                "launch": board["launch"], "row_date": row_date, "version_key": version,
                "page_timestamp": proof_page, "page_time_iso": proof_page,
                "complete": snapshot is not None and snapshot[2],
            }
            raw_key = proof.get("version_key")
            page_key = ["page", canonical_page_timestamp(proof_page)]
            if raw_key is not None and canonical_version_key(raw_key) == page_key:
                result["version_key"] = page_key
            if version[0] == "class":
                result["class_version"] = version[1]
            if "page_timestamp" in proof:
                result["page_timestamp_display"] = proof["page_timestamp"]
            yield visual_instant(proof_page), at, result


def comparison_evidence_key(proof):
    at = visual_instant(proof["observed_at"])
    observed_day = at.date().isoformat()
    page = proof["page_time_iso"]
    scope = member_scan_scope(proof | {"page_timestamp": page})
    members = []
    for row in proof["members"]:
        record = (
            visual_member_record(row, observed_day) if isinstance(row, dict) else None
        )
        if record is not None and all(
            board_text(row.get(key)) for key in MEMBER_IDENTITY
        ):
            row = record | {field: row[field] for field in MEMBER_IDENTITY}
        members.append(row)
    return json.dumps({
        **{key: proof.get(key) for key in (
            "group", "report_date", "launch", "source", "member_count", "tail_seen",
            "tail_evidence", "complete", "roster_closed", "conflicting_members",
            *RECONCILIATION_FIELDS,
        )},
        "scope": scope, "observed_at": at.isoformat(),
        "members": sorted(members, key=lambda row: json.dumps(row, sort_keys=True)),
    }, sort_keys=True)


def formal_comparison_member_entries(
    receipts, cutoff, launched_at, *, timeline, hourly_members,
):
    if not receipts:
        return
    parents = verified_timeline_parent_index(timeline)
    hourly_keys = {(scan["group"], at) for _, at, scan in hourly_members}
    for page, at, proof in formal_comparison_scans(receipts, cutoff, launched_at):
        name = proof["group"]
        if not formal_comparison_live(proof, effective_parent_at(timeline, name, at)):
            continue
        parent_verified = has_verified_member_parent(parents, proof, at)
        if not parent_verified and (name, at) not in hourly_keys:
            continue
        row_date = proof["row_date"]
        facts, stale, complete, conflicts = verified_members_with_conflicts(
            proof, row_date,
        )
        recorded = proof.get("conflicting_members")
        if isinstance(recorded, list):
            conflicts.update(
                tuple(row[field] for field in MEMBER_IDENTITY) for row in recorded
                if isinstance(row, dict)
                and all(board_text(row.get(field)) for field in MEMBER_IDENTITY)
            )
        snapshot = comparison_snapshot(proof, row_date)
        scan = {
            key: proof[key] for key in (
                "group", "report_date", "launch", "row_date", "page_timestamp",
                "page_timestamp_display", "version_key", "class_version", "source",
                "member_count", "tail_seen", "tail_evidence", "slot",
                *RECONCILIATION_FIELDS,
            ) if key in proof
        } | {
            "observed_at": at.isoformat(), "formal_comparison": True,
            "complete": (
                parent_verified and complete and not conflicts and snapshot is not None
            ),
            "roster_closed": parent_verified and snapshot is not None and snapshot[3],
            "members": [
                dict(zip(MEMBER_IDENTITY, identity), **fact)
                for identity, fact in facts.items() if identity not in conflicts
            ],
            "stale_members": [
                dict(zip(MEMBER_IDENTITY, identity), status="stale_date",
                     applicable=False, **fact)
                for identity, fact in stale.items() if identity not in conflicts
            ],
        }
        if not parent_verified:
            scan["conflict_only"] = True
        if conflicts:
            scan["conflicting_members"] = [
                dict(zip(MEMBER_IDENTITY, identity)) for identity in sorted(conflicts)
            ]
        yield page, at, scan


def merge_member_observations(hourly_members, formal_members):
    def signature(scan):
        return comparison_evidence_key(scan | {
            "page_time_iso": scan["page_timestamp"],
            "members": scan["members"] + scan["stale_members"],
            "roster_closed": scan["complete"] or scan.get("roster_closed") is True,
        })

    merged = list(hourly_members)
    seen = {signature(scan) for _, _, scan in merged}
    for entry in formal_members:
        key = signature(entry[2])
        if key not in seen:
            seen.add(key)
            merged.append(entry)
    return merged


def formal_comparison_live(scan, parent):
    if parent[0] != "present":
        return False
    _, row, _, excluded, inherited = parent
    if not parent_row_eligible(row) or (
        canonical_page_timestamp(scan["page_timestamp"])
        != canonical_page_timestamp(row["page_timestamp"])
    ):
        return False
    scope = member_scan_scope(scan)
    kind, version = scope[0]
    return (
        not (kind == "class" and version in excluded)
        and scan_matches_parent_scope(scope, row, inherited=inherited)
    )


def comparison_matches_parent(scan, parent, page_timestamp):
    if parent is None:
        return False
    return same_board_class_scope(
        *member_scan_scope(scan),
        board_class_version(parent, page_timestamp),
        page_timestamp,
        parent["row_date"],
    )


def anchored_epoch_comparisons(
    candidates, timeline, name, board_observed, page, row_date,
):
    next_explicit = next((
        batch.at for batch in timeline
        if batch.at > board_observed and name in batch.rows
        and board_text(batch.rows[name].get("version"))
    ), None)
    epoch = [
        item for item in candidates if next_explicit is None or item[1] < next_explicit
    ]
    versions = {
        key[1] for _, _, scan in epoch
        if (key := member_scan_scope(scan)[0])[0] == "class"
    }
    if len(versions) != 1:
        return epoch if epoch and next_explicit is not None else candidates
    version, = versions
    anchored_scope = ["class", version], page, row_date
    return [
        (index, at, scan) for index, at, scan in candidates
        if (
            (scope := member_scan_scope(scan))[0][0] == "page"
            or same_board_class_scope(*scope, *anchored_scope)
        )
        and not board_timeline_broke_scope(
            timeline, name, anchored_scope, min(at, board_observed),
            max(at, board_observed), inclusive_end=at >= board_observed,
        )
    ]


def comparison_disputes_hourly_proof(hourly, formal):
    if not scopes_compatible([hourly, formal]):
        return False
    facts, stale, _, _ = verified_members_with_conflicts(hourly, hourly["row_date"])
    other_facts, other_stale, _, conflicts = verified_members_with_conflicts(
        formal, formal["row_date"],
    )
    conflicts.update(
        tuple(row[key] for key in MEMBER_IDENTITY)
        for row in (formal.get("conflicting_members") or ())
        if isinstance(row, dict)
        and all(board_text(row.get(key)) for key in MEMBER_IDENTITY)
    )
    return bool(conflicts & (facts.keys() | stale.keys())) or any(
        identity in other_kind
        or (identity in compared and not same_member_fact(fact, compared[identity]))
        for current, compared, other_kind in (
            (facts, other_facts, other_stale), (stale, other_stale, other_facts),
        )
        for identity, fact in current.items()
    )


def export_board_acquisition(
    entry, class_entries, timeline, receipts=(), cutoff=None, launched_at=None,
):
    rows = entry.get("formal_visual_rows", entry["rows"])
    complete = entry["complete"]
    board_at = visual_instant(entry["observed_at"])
    proof_observed = entry.get("formal_observed_at") or entry["observed_at"]
    board_observed = visual_instant(proof_observed)
    parent_rows = {row["name"]: row for row in rows}
    selected_parents = {
        name: effective_parent_at(timeline, name, board_at)
        for name in parent_rows
    }
    group_candidates, scan_batches, probes = {}, {}, {}
    formal_start = len(class_entries)
    parents = verified_timeline_parent_index(timeline)
    formal_scans = formal_comparison_scans(receipts, cutoff, launched_at)
    for index, (_, at, scan) in enumerate([*class_entries, *formal_scans]):
        name = scan["group"]
        formal = index >= formal_start
        if not formal:
            scan_batches.setdefault((name, at), []).append(scan)
        selected = selected_parents.get(name)
        if selected is None or selected[0] != "present":
            continue
        if not comparison_matches_parent(
            scan, parent_rows[name], entry["page_timestamp"],
        ):
            continue
        if formal:
            live = formal_comparison_live(scan, effective_parent_at(timeline, name, at))
            if not has_verified_member_parent(parents, scan, at):
                if live and (name, at) in scan_batches:
                    probes.setdefault((name, at), []).append(scan)
                continue
        else:
            live = live_member_scan(scan, timeline)
        if not live:
            continue
        _, row, _, excluded, inherited = selected
        scope = member_scan_scope(scan)
        kind, version = scope[0]
        if (kind == "class" and version in excluded) or not scan_matches_parent_scope(
            scope, row, inherited=inherited,
        ):
            continue
        start, end = sorted((at, board_at))
        if board_timeline_broke_scope(
            timeline, name, scope, start, end, inclusive_end=at >= board_at,
        ):
            continue
        group_candidates.setdefault(name, []).append((index, at, scan))
    comparisons, batch_coverage, proof_batches = [], {}, {}
    for name, candidates in group_candidates.items():
        if not board_text(selected_parents[name][1].get("version")):
            candidates = anchored_epoch_comparisons(
                candidates, timeline, name, board_at,
                entry["page_timestamp"], parent_rows[name]["row_date"],
            )
        for index, at, scan in candidates:
            formal = index >= formal_start
            proof = scan.copy() if formal else comparison_member_proof(scan)
            if not formal and scan["complete"]:
                batch_key = name, at
                if batch_key not in batch_coverage:
                    parent = effective_parent_at(timeline, name, at)
                    resolved = (
                        next_resolved_parent(timeline, name, at)
                        if parent[0] == "ambiguous" else None
                    )
                    live, _ = partition_member_scans(
                        scan_batches[batch_key], parent, resolved,
                    )
                    batch_coverage[batch_key] = bool(live) and reconcile_class_scans(
                        live, selected_parents[name][1],
                    )[0]["complete"]
                if not batch_coverage[batch_key] or any(
                    comparison_disputes_hourly_proof(
                        proof | {"page_timestamp": proof["page_time_iso"]}, probe,
                    )
                    for probe in probes.get(batch_key, ())
                ):
                    proof.update(complete=False, roster_closed=True)
            if at < board_observed:
                proof["scope_continuous"] = True
                if formal and "slot" not in proof:
                    slot = at.replace(minute=0, second=0, microsecond=0).isoformat()
                    if valid_visual_slot(slot, proof["report_date"], at):
                        proof["slot"] = slot
            comparisons.append((index, proof))
            proof_batches.setdefault((name, at), []).append((formal, proof))
    for batch in proof_batches.values():
        if len(batch) < 2 or not any(formal for formal, _ in batch):
            continue
        snapshots = [
            comparison_snapshot(proof, proof["row_date"]) for _, proof in batch
        ]
        if (
            any(snapshot is None for snapshot in snapshots)
            or merge_comparison_snapshots(snapshots) is None
        ):
            for _, proof in batch:
                if proof["complete"]:
                    proof.update(complete=False, roster_closed=True)
    distinct = {}
    for _, proof in sorted(comparisons):
        distinct.setdefault(comparison_evidence_key(proof), proof)
    acquisition = {
        **{key: entry[key] for key in (
            "app", "page", "group", "page_evidence", "head_evidence", "source",
            "applicability",
            "report_date", "launch", "header_count", "tail_evidence",
            "board_version", "observed_at",
        ) if key in entry},
        **reconciliation_fields(entry),
        "mode": "fresh", "attempted": True, "observed_at": proof_observed,
        "board_api_calls": entry.get("formal_board_api_calls", 0),
        "page_timestamp": (
            entry.get("page_timestamp_display") or entry["page_timestamp"]
        ),
        "page_time_iso": entry["page_timestamp"],
        "tail_seen": complete, "coverage": "complete" if complete else "partial",
        "rows": [
            {
                key: row[key] for key in (
                    "name", "strength", "row_date", "source", "version", "market",
                    "indicator",
                ) if key in row
            }
            for row in rows
        ],
        "hourly_comparison_members": list(distinct.values()),
    }
    if entry.get("formal_method") == "visual_api":
        acquisition.update(
            gaps=entry["formal_gaps"], fallback=entry["formal_fallback"],
            tail_seen=entry.get("formal_tail_seen", False),
            coverage=entry.get("formal_coverage", "partial"),
        )
    if entry.get("summary_only") is True:
        acquisition.update(summary_only=True, tail_seen=False, coverage="partial")
    return acquisition


def export_visual_evidence(args):
    cutoff = visual_instant(args.cutoff)
    if not (
        valid_date(args.day)
        and re.fullmatch(r"[a-f0-9]{32}", args.launch or "") and cutoff
    ):
        raise ValueError("export requires day, launch ID and timezone-aware cutoff")
    start, end = visual_report_window(args.day)
    launched_at = visual_instant(args.launched_at)
    if not (launched_at and start <= launched_at <= cutoff < end):
        raise ValueError("launch or cutoff is outside the report window")
    input_path = Path(os.path.abspath(args.input))
    lock_name = input_path.name + ".lock"
    output_path = (
        Path(os.path.abspath(args.output)) if args.output is not None else None
    )
    with ExitStack() as dirs:
        input_fd = dirs.enter_context(open_nofollow_dir(input_path.parent))
        output_fd = (
            dirs.enter_context(open_nofollow_dir(output_path.parent))
            if output_path is not None else None
        )
        with (
            locked_file_dir(input_fd, lock_name) as lock_info,
            open_regular_file(input_fd, input_path.name) as (stream, info),
        ):
            if output_fd is not None:
                protect_formal_export_inputs(
                    input_fd, output_fd, output_path.name,
                    {input_path.name: info, lock_name: lock_info},
                )
            raw = read_visual_bytes(stream, info, private=True, max_bytes=None)
            pool = json.loads(raw)
            receipts = read_formal_board_receipts(
                input_fd, args.day, args.launch, launched_at,
            )
            formal_boards = [
                entry for receipt in receipts
                for entry in formal_board_observations(receipt)
            ]
            validated = validate_visual_pool(
                pool, args.day, args.launch, start, end, launched_at,
                extra_boards=formal_boards,
            )
        eligible = [receipt for receipt in receipts if receipt.observed <= cutoff]
        validated["board_observations"] = merge_board_observations(
            validated["board_observations"],
            (
                entry for receipt in eligible
                for entry in formal_board_observations(receipt, cutoff=cutoff)
            ),
        )
        value = visual_export_value(args, cutoff, validated, eligible, launched_at)
        if output_fd is not None:
            save_in_dir(output_fd, output_path.name, value)
        return value


def protect_formal_export_inputs(input_fd, output_fd, output_name, pool_files):
    reserved = (
        FORMAL_PROOF, FORMAL_COMPLETION, FORMAL_COMPLETION + ".lock",
        FORMAL_HISTORY, FORMAL_HISTORY + ".lock",
    )
    if (
        os.path.samestat(os.fstat(input_fd), os.fstat(output_fd))
        and output_name in (*pool_files, *reserved)
    ):
        raise ValueError("visual evidence input and output paths must differ")
    protected = pool_files | {
        name: regular_file_stat(input_fd, name) for name in reserved
    }
    if any(
        info is not None
        and identical_visual_files(input_fd, name, info, output_fd, output_name)
        for name, info in protected.items()
    ):
        raise ValueError("visual evidence input and output paths must differ")


def visual_export_value(args, cutoff, validated, receipts=(), launched_at=None):
    boards = [item for item in validated["board_observations"] if item[1] <= cutoff]
    member_scans = [
        item for item in validated["member_observations"] if item[1] <= cutoff
    ]
    timeline = reconcile_board_batches(boards)
    board, _ = export_board(timeline)
    last_complete = next((
        batch.board for batch in reversed(timeline)
        if batch.board["complete"] or batch.board.get("formal_status") == "complete"
    ), None)
    acquisition = None
    if timeline:
        selected = timeline[-1].board
        if last_complete:
            complete_at = visual_instant(last_complete["observed_at"])
            complete_roster = closed_board_roster(last_complete)
            board_invalidated = any(
                batch.at > complete_at and (
                    batch.conflicts
                    or (batch.roster is not None and batch.roster != complete_roster)
                    or batch.board.get("formal_fallback_pending")
                )
                for batch in timeline
            )
            if not board_invalidated:
                selected = last_complete
        acquisition = export_board_acquisition(
            selected, member_scans, timeline, receipts, cutoff, launched_at,
        )
    merged_members = merge_member_observations(
        member_scans, formal_comparison_member_entries(
            receipts, cutoff, launched_at, timeline=timeline,
            hourly_members=member_scans,
        ),
    )
    classes, historical_classes = export_classes(merged_members, timeline)
    return {
        "schema_version": 1, "report_date": args.day, "launch": args.launch,
        "cutoff": args.cutoff, "board_api_calls": 0, "board": board,
        "board_acquisition": acquisition, "classes": classes,
        "historical_classes": historical_classes,
    }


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
                rows.setdefault(row["name"].strip(), {
                    key: row[key] for key in ("name", "strength", "row_date")
                })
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


def fresh_board(proof, day, launch, launched_at, cutoff, *, cutoff_supplied=False):
    if (
        proof.get("mode") != "fresh"
        or proof.get("report_date") != day
        or proof.get("launch") != launch
    ):
        return {"status": "workflow_failed", "reason": "proof_identity_mismatch"}
    comparisons = proof.get("hourly_comparison_members")
    cutoff_at = confirmation_time(cutoff)
    if comparisons is not None and not isinstance(comparisons, list):
        return {"status": "workflow_failed", "reason": "invalid_comparison_members"}
    if comparisons and cutoff_at is None:
        return {"status": "workflow_failed", "reason": "invalid_comparison_cutoff"}
    observed_at = confirmation_time(proof.get("observed_at"))
    observed = visual_instant(observed_at)
    _, report_end = visual_report_window(day)
    if (
        observed is None or observed >= report_end
        or not observed_by(launched_at, observed_at)
        or ((cutoff_supplied or cutoff is not None) and cutoff_at is None)
        or (cutoff_at is not None and not observed_by(observed_at, cutoff_at))
    ):
        return {"status": "workflow_failed", "reason": "observation_outside_launch"}
    if comparisons and any(
        not observed_by(confirmation_time(item["observed_at"]), cutoff_at)
        for item in comparisons
        if isinstance(item, dict) and item.get("observed_at") is not None
    ):
        return {"status": "workflow_failed", "reason": "comparison_after_cutoff"}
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

    displayed = proof.get("page_timestamp")
    page, page_valid = fresh_board_page_time(
        displayed, proof.get("page_time_iso"), observed,
    )
    if not page_valid:
        return {"status": "workflow_failed", "reason": "visual_page_unverified"}
    version = proof.get("board_version", displayed)
    count, calls = proof.get("header_count"), proof.get("board_api_calls")
    if type(calls) is not int or calls < 0:
        return {"status": "workflow_failed", "reason": "invalid_api_call_count"}
    scope = (
        proof.get("app") == "趋势动物Pro"
        and proof.get("page") == "大类资产"
        and proof.get("group") == "金融资产"
        and board_text(proof.get("page_evidence", proof.get("head_evidence")))
        and board_text(displayed)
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
    raw_rows = board_rows(values)
    visual_needs_reconciliation = board_count_needs_reconciliation(proof, len(raw_rows))
    observed_day = observed.date().isoformat()
    page_day = page.date().isoformat() if page is not None else observed_day
    max_row_day = min(day, observed_day, page_day)
    rows = {
        name: row for name, row in raw_rows.items() if row["row_date"] <= max_row_day
    }
    visual_page_ok = (
        (not visual_needs_reconciliation or page is not None)
        and len(rows) == len(raw_rows)
    )
    row_dates = {
        row["name"].strip(): valid_date(row.get("row_date"))
        for row in values
        if isinstance(row, dict) and board_text(row.get("name"))
    }
    base_closed_scope = (
        type(count) is int
        and count > 0
        and len(row_dates) == len(values)
        and proof.get("tail_seen") is True
        and board_text(proof.get("tail_evidence"))
    )
    visual_complete = (
        base_closed_scope and visual_page_ok and len(rows) == len(values)
        and count_reconciled(proof, count, len(rows))
    )
    fallback = {}
    if not visual_complete:
        evidence = board_api_evidence(proof, observed_at, version, cutoff)
        fallback = board_fallback(evidence, proof.get("gaps"), raw_rows, row_dates)
    all_combined = raw_rows | fallback
    combined_needs_reconciliation = board_count_needs_reconciliation(
        proof, len(all_combined),
    )
    combined = {
        name: row for name, row in all_combined.items()
        if row["row_date"] <= max_row_day
    }
    combined_page_ok = (
        (not combined_needs_reconciliation or page is not None)
        and len(combined) == len(all_combined)
    )
    fallback = {name: row for name, row in fallback.items() if name in combined}
    complete = (
        visual_complete and calls == 0
    ) or (
        bool(fallback) and base_closed_scope and combined_page_ok
        and row_dates.keys() <= combined.keys()
        and count_reconciled(proof, count, len(combined))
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
    if visual_complete and calls != 0:
        result.update(
            status="workflow_failed", reason="invalid_complete_visual_call_count",
        )
    elif not complete and proof.get("coverage") == "complete":
        result.update(status="workflow_failed", reason="unsupported_complete_claim")
    elif not complete:
        result["reason"] = "visual_coverage_incomplete"
    return result


def read_board_result(path, day, launch, launched_at, cutoff, *, cutoff_supplied=False):
    missing = {"status": "workflow_failed", "reason": "missing_acquisition_proof"}
    invalid = {"status": "workflow_failed", "reason": "invalid_acquisition_proof"}
    if path is None:
        return missing, None
    try:
        with (
            open_nofollow_dir(path.parent) as fd,
            open_regular_file(fd, path.name) as (stream, info),
        ):
            try:
                raw = read_visual_bytes(stream, info, private=True, max_bytes=None)
                private = True
            except PermissionError:
                raw = read_visual_bytes(stream, info, max_bytes=None)
                private = False
        proof = json.loads(raw.decode("utf-8"))
    except FileNotFoundError:
        return missing, None
    except (OSError, ValueError):
        return invalid, None
    if not isinstance(proof, dict):
        return invalid, None
    result = fresh_board(
        proof, day, launch, launched_at, cutoff, cutoff_supplied=cutoff_supplied,
    )
    result["proof_sha256"] = hashlib.sha256(raw).hexdigest()
    return result, raw if private else None


def formal_history_record(raw, receipt):
    acquisition = receipt["acquisition"]
    return {
        key: receipt[key] for key in (
            "report_date", "launch", "collection", "acquisition", "completed_at",
        ) if key in receipt
    } | {"proof_raw": raw.decode("utf-8"), "proof_sha256": acquisition["proof_sha256"]}


def formal_summary_record(raw, completion):
    record = {
        "kind": "legacy_completion_summary", "completion_raw": raw.decode("utf-8"),
        "completion_sha256": hashlib.sha256(raw).hexdigest(),
        "proof_sha256": completion["acquisition"]["proof_sha256"], "committed": True,
    }
    if "completed_at" in completion:
        record["completed_at"] = completion["completed_at"]
    return record


def full_committed_history_keys(records):
    return {
        formal_history_key(record) for record in records
        if record.get("committed", True) is True
        and record.get("kind") != "legacy_completion_summary"
    }


def promote_staged_formal_receipt(records, existing, args):
    launched_at = visual_instant(args.launched_at)
    start = launched_at or visual_report_window(args.day)[0]
    pending = next((
        record for record in records
        if staged_record_proven_by_completion(
            record, existing, args.day, args.launch, launched_at, start,
        ) is not None
    ), None)
    if pending is None:
        return records
    key = formal_history_key(pending)
    full_keys = full_committed_history_keys(records)
    recovered = []
    for record in records:
        if formal_history_key(record) != key or (
            record.get("committed", True) is True
            and record.get("kind") != "legacy_completion_summary"
        ):
            recovered.append(record)
        elif record is pending and key not in full_keys:
            promoted = record | {"committed": True}
            promoted.pop("attempt_id", None)
            recovered.append(promoted)
    return recovered


def stage_formal_receipt(
    fd, args, raw, receipt, legacy, disk_raw, attempt_id, *, existing,
):
    current = None
    if raw is not None:
        digest = hashlib.sha256(raw).hexdigest()
        if validate_formal_receipt(
            json.loads(raw), receipt, digest, args.day, args.launch,
            visual_instant(args.launched_at),
        ) is not None:
            current = formal_history_record(raw, receipt)
    with locked_file_dir(fd, FORMAL_HISTORY + ".lock"):
        prior = load_formal_history(fd, args.day, args.launch)
        if prior is None and legacy is None and current is None:
            return False
        history = prior or {
            "schema_version": 2, "report_date": args.day, "launch": args.launch,
            "receipts": [],
        }
        records = []
        for stored in history["receipts"]:
            record = upgrade_history_record(stored, history["schema_version"], disk_raw)
            if record is None:
                continue
            if record.get("kind") == "legacy_completion_summary":
                checked_formal_history_summary(record)
            else:
                checked_formal_history_proof(record)
            if history["schema_version"] == 1:
                record = {"committed": True} | record
            records.append(record)
        records = promote_staged_formal_receipt(records, existing, args)
        records = [
            record for record in records if record.get("committed", True) is True
        ]
        committed_keys = {formal_history_key(record) for record in records}
        if legacy is not None:
            key = formal_history_key(legacy)
            if legacy.get("kind") == "legacy_completion_summary":
                if key not in committed_keys:
                    records.append(legacy)
            elif key not in full_committed_history_keys(records):
                records = [
                    record for record in records
                    if record.get("kind") != "legacy_completion_summary"
                    or formal_history_key(record) != key
                ]
                records.append(legacy | {"committed": True})
        staged = (
            current is not None
            and formal_history_key(current) not in full_committed_history_keys(records)
        )
        if staged:
            records.append(current | {"committed": False, "attempt_id": attempt_id})
        written = history | {"schema_version": 2, "receipts": records}
        if written != prior:
            save_in_dir(fd, FORMAL_HISTORY, written)
        return staged


def finish_formal_receipt(fd, args, attempt_id, *, committed):
    with locked_file_dir(fd, FORMAL_HISTORY + ".lock"):
        history = load_formal_history(fd, args.day, args.launch)
        if history is None:
            return
        pending = next((
            record for record in history["receipts"]
            if record.get("attempt_id") == attempt_id
            and record.get("committed") is False
        ), None)
        if pending is None:
            return
        key = formal_history_key(pending)
        full_keys = full_committed_history_keys(history["receipts"])
        records = []
        for record in history["receipts"]:
            if record is pending:
                if committed and key not in full_keys:
                    entry = record | {"committed": True}
                    entry.pop("attempt_id")
                    records.append(entry)
            elif not (
                committed and record.get("kind") == "legacy_completion_summary"
                and formal_history_key(record) == key
            ):
                records.append(record)
        save_in_dir(fd, FORMAL_HISTORY, history | {"receipts": records})


def captured_formal_record(
    existing, existing_raw, disk_proof, disk_raw, args, launched_at,
):
    receipt = current_formal_receipt(
        disk_proof, disk_raw, existing, args.day, args.launch, launched_at,
    )
    if receipt is not None:
        return formal_history_record(disk_raw, existing)
    summary = legacy_completion_receipt(existing, args.day, args.launch, launched_at)
    if summary is not None and (
        disk_raw is None or hashlib.sha256(disk_raw).hexdigest() != summary.sha256
    ):
        return formal_summary_record(existing_raw, existing)
    return None


def discard_formal_attempt(fd, args, attempt_id, *, staged):
    if not staged:
        return
    try:
        finish_formal_receipt(fd, args, attempt_id, committed=False)
    except (OSError, ValueError):
        pass


def closeout_existing_receipt(fd, args):
    existing, raw = read_private_formal_file(fd, args.state.name)
    if existing is not None and existing.get("launch") != args.launch:
        raise ValueError("completion belongs to another launch")
    return existing, raw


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
    private_proof = None
    if mode == "fresh":
        acquisition, private_proof = read_board_result(
            args.proof, args.day, args.launch, launched_at, context.get("completed_at"),
            cutoff_supplied="completed_at" in context,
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
    with open_nofollow_dir(args.state.parent) as fd:
        lock_name = args.state.name + ".lock"
        with locked_file_dir(fd, lock_name, blocking=True):
            existing, existing_raw = closeout_existing_receipt(fd, args)
            disk_proof, disk_raw = private_formal_proof(fd)
            legacy = captured_formal_record(
                existing, existing_raw, disk_proof, disk_raw, args,
                visual_instant(launched_at),
            )
            attempt_id = uuid4().hex
            staged = stage_formal_receipt(
                fd, args, private_proof, receipt, legacy, disk_raw, attempt_id,
                existing=existing,
            )
            try:
                save_in_dir(fd, args.state.name, receipt)
            except (OSError, ValueError):
                discard_formal_attempt(fd, args, attempt_id, staged=staged)
                raise
            if staged:
                finish_formal_receipt(fd, args, attempt_id, committed=True)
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


def target_dates(report_day, calendars):
    """Freeze D-1, or the last verified local closing session on/before D-1."""
    previous = date.fromisoformat(report_day) - timedelta(days=1)
    result = {}
    for market, calendar in calendars.items():
        target = None
        if calendar.get("source"):
            if calendar.get("kind") == "continuous":
                target = previous.isoformat()
            elif calendar.get("kind") == "equity":
                through = valid_date(calendar.get("covered_through"))
                sessions = calendar.get("sessions", [])
                if (
                    through
                    and through >= previous.isoformat()
                    and sessions
                    and all(valid_date(value) for value in sessions)
                ):
                    eligible = [
                        value for value in sessions if value <= previous.isoformat()
                    ]
                    target = max(eligible) if eligible else None
        result[market] = target
    return result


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
                value != frozen.get(market) for market, value in declared.items()
            )
            payload["targets"] = {
                market: frozen.get(market)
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
        and card["data_date"] == targets.get(card.get("market"))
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
    return {"schema": "private-visual-observations/v1", "records": verified}


def member_day(payload, member):
    return payload.get("targets", {}).get(
        member.get("market"), payload["board"]["data_date"]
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
            "export-visual-evidence",
        ),
    )
    parser.add_argument(
        "input", type=Path, help="Verified projection, or calendar JSON for targets"
    )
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
    parser.add_argument("--cutoff", help="Timezone-aware visual evidence cutoff")
    parser.add_argument("--output", type=Path, help="Visual evidence export path")
    parser.add_argument("--proof", type=Path, help="Private board acquisition record")
    parser.add_argument("--reuse-sha256", help="Pre-launch verified-reuse digest")
    parser.add_argument("--reuse-revision", help="Pre-launch verified-reuse revision")
    parser.add_argument("--scheduled-visual", action="store_true")
    parser.add_argument("--allow-pending", action="store_true")
    parser.add_argument("--target")
    parser.add_argument("--observation", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "export-visual-evidence":
            print(json.dumps(export_visual_evidence(args), ensure_ascii=False))
            return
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
