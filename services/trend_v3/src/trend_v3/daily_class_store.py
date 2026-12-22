"""Local report-day class snapshots backed by private observation references."""

import fcntl
import json
import math
import os
import re
import stat
from contextlib import contextmanager
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import mkstemp
from time import time_ns

from .class_versions import same_class_version
from .collection_recovery import (
    POOL_KINDS,
    capture_bytes,
    daily_pool_dir,
    read_pool_records,
    verify_committed_frame,
    verify_staged_frame,
    write_pool_record,
)
from .paper_authority import private_bytes, require_private_dir, strict_json
from .paper_evidence import SELECTION_RULE_VERSION, TEMPERATURES, instant
from .paper_evidence import day as valid_day
from .paper_visual_revision import FRAME_FIELDS

GAP_REASONS = frozenset({
    "updating", "waiting_update", "date_conflict", "calendar_withdrawn",
    "partial_scan", "subpools_pending", "series_pending", "pending_rescan",
    "retry_cap", "checkpoint_skipped", "checkpoint_hard_stop",
    "missing_date_proof_on_signal", "conflicting_identity", "missing_candidate_code",
    "member_withdrawn",
    "board_withdrawn",
})
CANDIDATE_REASONS = frozenset({
    "unsupported_crypto_quote_read_only", "connected_crypto",
    "approved_hk_inverse_etf_proxy", "short_route_unsupported",
    "a_share_etf_route_unverified", "connected_equity_or_1x_etf",
    "futures_read_only", "option_read_only",
    "leveraged_or_unapproved_inverse_etf_read_only",
    "unsupported_channel_read_only",
    "unverified_market_calendar_read_only", "close_floor_not_met",
})
STATES = frozenset({"complete", "not_selected", "pending_update", "interrupted"})
SNAPSHOT_FIELDS = frozenset({
    "class_id", "data_date", "source_version", "version_key", "board_page_timestamp",
    "observed_at", "completed_at", "status", "strength", "temperature", "direction",
    "path", "assets", "observations", "gaps",
})
ITEM_FIELDS = frozenset({
    "path", "name", "signals", "channel", "instrument_id", "market", "code",
    "instrument_type", "data_date", "direction", "action", "reason", "strength",
})
BTC_ITEM_FIELDS = frozenset({"temperature", "currency", "observed_at"})
SENSITIVE = re.compile(
    r"[/\\]|://|\b(?:bearer|authorization|credential|password|passwd|api[-_ ]?key|"
    r"secret|access[-_ ]?token|refresh[-_ ]?token|broker[-_ ]?order|"
    r"order[-_ ]?(?:id|number))\b|\.(?:png|jpe?g|webp|gif|pem|json|sqlite3?)$"
    r"|[a-z0-9_-]*(?:token|secret|password|passwd|credential|api[-_ ]?key)\s*[:=]"
    r"|^(?:gh[pousr]_|sk[-_]|eyJ[A-Za-z0-9_-]+\.)",
    re.IGNORECASE,
)


def _safe_text(value):
    return bool(
        isinstance(value, str) and value.strip() and value not in {".", ".."}
        and all(char.isprintable() for char in value) and not SENSITIVE.search(value)
    )


def safe_identity(value, market):
    return _safe_text(value) or (
        market == "CRYPTO" and isinstance(value, str)
        and re.fullmatch(r"(?:(?:CC|CRYPTO)\.)?[A-Z0-9]+/[A-Z0-9]+", value)
        and all(map(_safe_text, value.split("/")))
    )


def _safe_path_list(value):
    return isinstance(value, list) and bool(value) and all(map(_safe_text, value))


def _finite_score(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _validate_item(item, allowed_channels, action, *, btc=False):
    allowed_fields = ITEM_FIELDS | {"paths"}
    if btc:
        allowed_fields |= BTC_ITEM_FIELDS
    if not (
        isinstance(item, dict) and ITEM_FIELDS <= item.keys() <= allowed_fields
        and _safe_text(item["market"]) and _safe_text(item["instrument_type"])
        and safe_identity(item["instrument_id"], item["market"])
        and (item["code"] is None or safe_identity(item["code"], item["market"]))
        and (item["name"] is None or _safe_text(item["name"]))
        and _safe_path_list(item["path"])
        and isinstance(item["signals"], list)
        and all(map(_safe_text, item["signals"]))
        and item["channel"] in allowed_channels
        and item["direction"] in ("long", "short")
        and item["action"] == f"{action}_{item['direction']}"
        and item["reason"] in CANDIDATE_REASONS and valid_day(item["data_date"])
        and _finite_score(item["strength"])
    ):
        raise ValueError("invalid or sensitive daily class candidate")
    if btc and (
        ("temperature" in item and item["temperature"] not in TEMPERATURES)
        or ("currency" in item and not (
            isinstance(item["currency"], str)
            and re.fullmatch(r"[A-Z][A-Z0-9]{1,11}", item["currency"])
        ))
        or ("observed_at" in item and not instant(item["observed_at"]))
    ):
        raise ValueError("invalid BTC daily class candidate fields")
    if "paths" in item and not (
        isinstance(item["paths"], list) and len(item["paths"]) >= 2
        and all(map(_safe_path_list, item["paths"])) and item["path"] in item["paths"]
    ):
        raise ValueError("invalid daily class candidate paths")


def validate_class_snapshot(snapshot):
    if not (
        isinstance(snapshot, dict) and snapshot.keys() == SNAPSHOT_FIELDS
        and _safe_text(snapshot["class_id"]) and _safe_text(snapshot["source_version"])
        and snapshot["version_key"] in (
            ["class", snapshot["source_version"]], ["page", snapshot["source_version"]],
        )
        and instant(snapshot["board_page_timestamp"])
        and instant(snapshot["observed_at"])
        and (snapshot["data_date"] is None or valid_day(snapshot["data_date"]))
        and snapshot["status"] in STATES
        and (snapshot["strength"] is None or _finite_score(snapshot["strength"]))
        and snapshot["temperature"] in (None, *TEMPERATURES)
        and snapshot["direction"] in (None, "long", "short")
        and _safe_path_list(snapshot["path"])
        and isinstance(snapshot["assets"], list)
        and isinstance(snapshot["observations"], list)
        and isinstance(snapshot["gaps"], list)
    ):
        raise ValueError("invalid or sensitive daily class snapshot")
    if snapshot["status"] in {"complete", "not_selected"}:
        if not instant(snapshot["completed_at"]) or snapshot["gaps"]:
            raise ValueError("invalid completed daily class snapshot")
    elif snapshot["completed_at"] is not None:
        raise ValueError("incomplete daily class has a completion timestamp")
    if snapshot["status"] != "complete" and (
        snapshot["assets"] or snapshot["observations"]
    ):
        raise ValueError("incomplete daily class has candidates")
    btc = snapshot["class_id"] == "BTC"
    for item in snapshot["assets"]:
        _validate_item(item, {"futu_simulate", "binance_demo"}, "open", btc=btc)
        if item["code"] is None:
            raise ValueError("daily class asset has no verified code")
    for item in snapshot["observations"]:
        _validate_item(item, {"read_only"}, "observe", btc=btc)
    for gap in snapshot["gaps"]:
        if not (
            isinstance(gap, dict) and gap.keys() == {"scope", "reason", "detected_at"}
            and isinstance(gap["scope"], str)
            and all(_safe_text(part) and not part.startswith(".")
                    for part in gap["scope"].split("/"))
            and gap["reason"] in GAP_REASONS and instant(gap["detected_at"])
        ):
            raise ValueError("invalid or sensitive daily class gap")


def _paths(reports_root, evidence_root, day):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("expected an ISO report date")
    return reports_root / day / f"{day}.json", evidence_root / ".daily-json"


def _check_path(path):
    if ".." in path.parts or any(
        parent.is_symlink() for parent in (path, *path.absolute().parents)
    ):
        raise ValueError("unsafe daily class JSON path")


def _json_bytes(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True,
    ).encode("utf-8")


def _atomic_json(path, value):
    _check_path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    require_private_dir(path.parent)
    raw = _json_bytes(value)
    fd, name = mkstemp(prefix=".tmp-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        _sync_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _sync_directory(path):
    directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class DailyJsonMissingError(FileNotFoundError):
    """There has been no committed report for this day."""


class DailyJsonCorruptError(ValueError):
    """The report or a required commit record needs verification."""


def _digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _validate_pool_files(refs):
    if not isinstance(refs, list) or not all(
        isinstance(ref, dict) and ref.keys() == {"kind", "file", "sha256"}
        and ref["kind"] in POOL_KINDS and _digest(ref["sha256"])
        and isinstance(ref["file"], str)
        and Path(ref["file"]).name == ref["file"]
        and ref["file"].endswith(".json")
        for ref in refs
    ):
        raise ValueError("invalid daily class source reference")


def _validate_binding(binding):
    if not (
        isinstance(binding, dict) and binding.keys() == {
            "binding_id", "record_digests", "discipline_version",
            "selection_rule_version",
        }
        and _digest(binding["binding_id"])
        and binding["discipline_version"] == "v3.3"
        and binding["selection_rule_version"] == SELECTION_RULE_VERSION
        and isinstance(binding["record_digests"], list)
        and all(
            isinstance(ref, dict) and ref.keys() == {"kind", "sha256"}
            and ref["kind"] in POOL_KINDS and _digest(ref["sha256"])
            for ref in binding["record_digests"]
        )
    ):
        raise ValueError("invalid daily class binding")


def _validate_document(document, day):
    if not (
        isinstance(document, dict) and document.keys() == {
            "schema_version", "report_date", "revision", "updated_at", "classes",
        }
        and type(document["schema_version"]) is int and document["schema_version"] == 1
        and document["report_date"] == day and instant(document["updated_at"])
        and type(document["revision"]) is int and document["revision"] >= 1
        and isinstance(document["classes"], dict) and bool(document["classes"])
    ):
        raise ValueError("invalid daily class JSON schema")
    for name, row in document["classes"].items():
        if not (
            isinstance(row, dict) and row.get("class_id") == name
            and type(row.get("class_revision")) is int
            and 1 <= row["class_revision"] <= document["revision"]
        ):
            raise ValueError("invalid daily class identity or revision")
        validate_class_snapshot({
            key: value for key, value in row.items()
            if key not in {"class_revision", "evidence_binding"}
        })
        _validate_binding(row.get("evidence_binding"))


def _read_document(reports_root, evidence_root, day):
    target, metadata = _paths(reports_root, evidence_root, day)
    try:
        _check_path(target)
        try:
            raw = private_bytes(target.absolute())
        except FileNotFoundError:
            if (
                (_read_watermark(metadata, day) or {}).get("revision", 0) > 0
                or next(metadata.glob(f"{day}.corrupt-*.json"), None) is not None
            ):
                raise DailyJsonCorruptError("committed daily class JSON is missing")
            raise DailyJsonMissingError("daily class JSON is missing") from None
        document = strict_json(raw.decode("utf-8"))
        _validate_document(document, day)
        return document
    except (DailyJsonMissingError, DailyJsonCorruptError):
        raise
    except (OSError, ValueError, TypeError) as exc:
        raise DailyJsonCorruptError("daily class JSON needs verification") from exc


def read_daily_json(reports_root, evidence_root, day):
    """Read the committed document in a separate process or session."""
    def document_only(_, document):
        if document is None:
            raise DailyJsonMissingError("daily class JSON is missing")
        _binding_pool_files(
            evidence_root / ".daily-json", day, document_bindings(document),
        )
        return document

    return _read_capture_snapshot(reports_root, evidence_root, day, document_only,
                                  allow_missing=True)


def inspect_daily_json(reports_root, evidence_root, day):
    """Return the committed document or an explicit read failure."""
    try:
        return read_daily_json(reports_root, evidence_root, day)
    except DailyJsonMissingError:
        return {"status": "missing", "report_date": day}
    except DailyJsonCorruptError:
        return {"status": "needs_verification", "report_date": day}


@contextmanager
def _daily_lock(metadata, day):
    lock = metadata / f"{day}.lock"
    _check_path(lock)
    metadata.mkdir(parents=True, exist_ok=True, mode=0o700)
    require_private_dir(metadata)
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o077):
            raise ValueError("daily class JSON lock must be private to its owner")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _watermark_path(metadata, day):
    return metadata / f"{day}.commit-meta.json"


def _read_watermark(metadata, day):
    watermark = _watermark_path(metadata, day)
    try:
        _check_path(watermark)
        value = strict_json(capture_bytes(watermark.absolute()))
        if isinstance(value, dict) and value.get("schema_version") == 2:
            if not (
                value.get("report_date") == day and type(value.get("revision")) is int
                and value["revision"] >= 0 and type(value.get("watermark_seq")) is int
                and value["watermark_seq"] >= 1 and instant(value.get("updated_at"))
                and isinstance(value.get("binding_ids"), dict)
                and all(map(_digest, value["binding_ids"].values()))
                and isinstance(value.get("classes"), dict)
                and value["classes"].keys() == value["binding_ids"].keys()
                and isinstance(value.get("held"), dict)
            ):
                raise ValueError("invalid capture watermark")
            _validate_pool_files(value.get("committed_pool_files"))
            return value
        if not (
            isinstance(value, dict) and value.keys() == {"revision", "binding_ids"}
            and type(value["revision"]) is int and value["revision"] >= 1
            and isinstance(value["binding_ids"], dict)
            and all(map(_digest, value["binding_ids"].values()))
        ):
            raise ValueError("invalid daily class JSON commit record")
        return value
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError) as exc:
        raise DailyJsonCorruptError(
            "daily class JSON commit record needs verification",
        ) from exc


def _document_binding_ids(document):
    return {key: row["evidence_binding"]["binding_id"]
            for key, row in document["classes"].items()}


def document_bindings(document):
    return {"binding_ids": _document_binding_ids(document)}


def _pool_ref_union(references):
    files = {}
    for ref in references:
        path = ref["file"]
        if path in files and files[path] != ref:
            raise DailyJsonCorruptError("conflicting committed pool identity")
        files[path] = ref
    return [files[path] for path in sorted(files)]


def _write_watermark(
    metadata, day, document, *, pool_files=(), observed_at=None, held=None,
    completed_revisions=None,
):
    prior = _read_watermark(metadata, day) or {}
    old_classes = prior.get("classes", {})
    binding_ids = _document_binding_ids(document)
    summaries = {}
    for name, row in document["classes"].items():
        last_complete = old_classes.get(name, {}).get("last_completed_revision")
        if last_complete is None and completed_revisions:
            last_complete = completed_revisions.get(name)
        if row["status"] == "complete":
            last_complete = row["class_revision"]
        reasons = [gap["reason"] for gap in row["gaps"]]
        summaries[name] = {
            "status": row["status"], "class_revision": row["class_revision"],
            "observed_at": row["observed_at"],
            "ever_completed": last_complete is not None,
            "last_completed_revision": last_complete,
            "invalidation_reason": (
                reasons[0] if reasons else
                "not_selected" if row["status"] == "not_selected" else None
            ),
        }
    at = max(filter(None, (
        observed_at, document.get("updated_at"), prior.get("updated_at"),
    )), key=instant)
    value = {
        "schema_version": 2, "report_date": day, "revision": document["revision"],
        "binding_ids": binding_ids, "classes": summaries, "updated_at": at,
        "held": held if held is not None else prior.get(
            "held", {"held_revision": 0, "updated_at": None, "instruments": {}},
        ),
        "watermark_seq": prior.get("watermark_seq", prior.get("revision", 0)),
        "committed_pool_files": _pool_ref_union([
            *(_binding_pool_files(metadata, day, prior) if prior and
              prior.get("schema_version") != 2 else ()),
            *prior.get("committed_pool_files", ()), *pool_files,
        ]),
    }
    if prior != value:
        value["watermark_seq"] += 1
        _atomic_json(_watermark_path(metadata, day), value)


def _watermark_view(value):
    classes = value.get("classes", {})
    return value | {
        "held_revision": value.get("held", {}).get("held_revision", 0),
        "completed_classes": sorted(name for name, row in classes.items()
                                    if row["status"] == "complete"),
        "pending_classes": sorted(name for name, row in classes.items()
                                  if row["status"] != "complete"),
        "invalidated_classes": {
            name: row for name, row in classes.items()
            if row["ever_completed"] and row["status"] != "complete"
        },
    }


def _read_capture_snapshot(
    reports_root, evidence_root, day, read_payload, *, allow_missing=False,
):
    _, metadata = _paths(reports_root, evidence_root, day)
    for _ in range(3):
        watermark = _read_watermark(metadata, day)
        try:
            document = _coherent_document(reports_root, evidence_root, day, watermark)
            if watermark is None and not allow_missing:
                raise DailyJsonMissingError("capture watermark is missing")
            result = read_payload(watermark, document)
        except DailyJsonMissingError:
            if _read_watermark(metadata, day) != watermark:
                continue
            raise
        except (OSError, ValueError, TypeError, KeyError) as exc:
            if _read_watermark(metadata, day) != watermark:
                continue
            if watermark is None and isinstance(exc, ValueError):
                raise DailyJsonCorruptError(str(exc)) from exc
            raise DailyJsonCorruptError("committed capture needs verification") from exc
        if _read_watermark(metadata, day) == watermark:
            return result
    raise DailyJsonCorruptError("capture watermark changed during the bounded read")


def _coherent_document(reports_root, evidence_root, day, watermark):
    try:
        document = _read_document(reports_root, evidence_root, day)
    except DailyJsonMissingError:
        if watermark and watermark["revision"]:
            raise DailyJsonCorruptError(
                "committed daily class JSON is missing",
            ) from None
        return None
    if not watermark or (
        document["revision"] != watermark["revision"]
        or _document_binding_ids(document) != watermark["binding_ids"]
    ):
        raise DailyJsonCorruptError("daily class JSON and capture watermark differ")
    return document


def _binding_contents(metadata, day, name, binding_id):
    if not _digest(binding_id):
        raise DailyJsonCorruptError("invalid daily class binding identity")
    raw = capture_bytes(metadata / "bindings" / day / f"{binding_id}.json")
    if sha256(raw).hexdigest() != binding_id:
        raise DailyJsonCorruptError("daily class binding needs verification")
    body = strict_json(raw)
    if body["report_date"] != day or body["class_id"] != name:
        raise DailyJsonCorruptError("daily class binding scope differs")
    _validate_pool_files(body["pool_files"])
    return body


def _binding_pool_files(metadata, day, watermark):
    references = []
    for name, binding_id in (watermark or {}).get("binding_ids", {}).items():
        visited = set()
        while binding_id is not None:
            if binding_id in visited:
                raise DailyJsonCorruptError("invalid daily class binding chain")
            visited.add(binding_id)
            body = _binding_contents(metadata, day, name, binding_id)
            references.extend(body["pool_files"])
            binding_id = body["previous_binding_id"]
    return _pool_ref_union(references)


def _read_pool_for_watermark(evidence_root, day, watermark, *, legacy_launch=None):
    path = daily_pool_dir(evidence_root, day)
    if watermark is None:
        return read_pool_records(path, day, legacy_launch=legacy_launch,
                                 exclude_live_records=True)
    binding_refs = _binding_pool_files(evidence_root / ".daily-json", day, watermark)
    if watermark.get("schema_version") != 2:
        return read_pool_records(
            path, day, committed=binding_refs, exclude_live_records=True,
        )
    refs = watermark["committed_pool_files"]
    if _pool_ref_union([*refs, *binding_refs]) != refs:
        raise DailyJsonCorruptError(
            "committed pool watermark omits a binding reference",
        )
    return read_pool_records(path, day, committed=refs)


def load_sealed_pool_baseline(evidence_root, day, watermark, *, legacy_launch=None):
    """Read the immutable sealed pool using a writer's known watermark."""
    return _read_pool_for_watermark(
        evidence_root, day, watermark, legacy_launch=legacy_launch,
    )


def load_interrupted_writer_pool(evidence_root, day):
    watermark = _read_watermark(evidence_root / ".daily-json", day)
    return load_sealed_pool_baseline(evidence_root, day, watermark)[0]


def load_committed_pool(path, day, *, legacy_launch=None):
    evidence = path.parent.parent
    return _read_capture_snapshot(
        evidence.parent, evidence, day,
        lambda watermark, _: _read_pool_for_watermark(
            evidence, day, watermark, legacy_launch=legacy_launch,
        ),
        allow_missing=True,
    )


def load_rebuild_pool(evidence, day):
    watermark = _read_watermark(evidence / ".daily-json", day)
    # A controlled rebuild rejects a damaged pool. Valid orphaned records
    # remain outside the projection even though their envelope was readable.
    read_pool_records(daily_pool_dir(evidence, day), day)
    return _read_pool_for_watermark(evidence, day, watermark)


def read_capture_watermark(reports_root, evidence_root, day):
    def load(watermark, _):
        _binding_pool_files(evidence_root / ".daily-json", day, watermark)
        _verify_held_references(reports_root, evidence_root, day, watermark)
        return _watermark_view(watermark)

    return _read_capture_snapshot(
        reports_root, evidence_root, day, load,
    )


def inspect_capture_watermark(reports_root, evidence_root, day):
    try:
        return read_capture_watermark(reports_root, evidence_root, day)
    except DailyJsonMissingError:
        return {"status": "missing", "report_date": day}
    except DailyJsonCorruptError:
        return {"status": "needs_verification", "report_date": day}


def _capture_frame_references(value):
    if isinstance(value, list):
        for entry in value:
            yield from _capture_frame_references(entry)
    elif isinstance(value, dict):
        for field, entry in value.items():
            if field in FRAME_FIELDS and isinstance(entry, str):
                yield from (part.split("#", 1)[0] for part in entry.split(" + "))
            elif field not in ("target_evidence", "applicability"):
                yield from _capture_frame_references(entry)


def _verify_held_references(reports_root, evidence_root, day, watermark):
    for entry in watermark.get("held", {}).get("instruments", {}).values():
        blob = capture_bytes(daily_pool_dir(evidence_root, day) / entry["pool_file"])
        ref = entry["frame_path"]
        observed = instant(entry["observed_at"])
        frame = (
            verify_committed_frame(evidence_root / day / "capture-frames", ref, day,
                                   observed) if ref.startswith("capture-frames/")
            else verify_staged_frame(reports_root.parent, day, ref, observed)
        )
        if sha256(blob).hexdigest() != entry["pool_sha256"] or (
            frame["sha256"] != entry["frame_sha256"]
        ):
            raise DailyJsonCorruptError("committed held observation needs verification")


def read_committed_capture(reports_root, evidence_root, day):
    def payload(watermark, document):
        _verify_held_references(reports_root, evidence_root, day, watermark)
        pool, _ = _read_pool_for_watermark(evidence_root, day, watermark)
        frames = {}
        for kind in POOL_KINDS:
            for record in pool.get(kind, ()):
                for ref in set(_capture_frame_references(record)):
                    if ref.startswith("capture-frames/"):
                        proof = verify_committed_frame(
                            evidence_root / day / "capture-frames", ref, day,
                            instant(record["observed_at"]),
                        )
                        frames[ref] = proof
                    elif ref.startswith("frames/") and record.get("frame_schema") == 2:
                        frames[ref] = verify_staged_frame(
                            reports_root.parent, day, ref,
                            instant(record["observed_at"]),
                        )
        return {"watermark": _watermark_view(watermark), "daily_json": document,
                "pool": pool, "verified_frames": frames}

    return _read_capture_snapshot(reports_root, evidence_root, day, payload)


def _held_key(record):
    return sha256(json.dumps(
        [record[field] for field in ("market", "instrument_type", "instrument_id")],
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()


def record_held_observations(reports_root, evidence_root, day, records, *, authorize):
    _, metadata = _paths(reports_root, evidence_root, day)
    with _daily_lock(metadata, day):
        authorize()
        prior = _read_watermark(metadata, day) or {}
        document = _coherent_document(reports_root, evidence_root, day, prior)
        if document is None:
            document = {"revision": 0, "classes": {}}
        else:
            _binding_pool_files(metadata, day, prior)
        held = prior.get("held", {"held_revision": 0, "instruments": {}})
        instruments = held["instruments"].copy()
        changed = {}
        outcomes = []
        reference_fields = (
            "market", "instrument_type", "instrument_id", "code", "data_date",
            "updated_at", "observed_at", "frame_sha256",
        )
        for record in records:
            key = _held_key(record)
            old = instruments.get(key)
            current = {field: record[field] for field in reference_fields}
            timing = (instant(record["updated_at"]), instant(record["observed_at"]))
            current["fact_digest"] = _digest_held_record(record)
            if old is not None:
                previous = (instant(old["updated_at"]), instant(old["observed_at"]))
                if timing < previous:
                    outcomes.append("stale_ignored")
                    continue
                if timing == previous:
                    if old["fact_digest"] != current["fact_digest"]:
                        raise ValueError(
                            "conflicting held observation at the same time",
                        )
                    outcomes.append("unchanged")
                    continue
            instruments[key] = current
            changed[key] = record
            outcomes.append("updated")
        if not changed:
            return {"status": "unchanged", "outcomes": outcomes}
        directory = daily_pool_dir(evidence_root, day)
        refs = []
        for key, record in changed.items():
            path = write_pool_record(directory, day, "held_observations", record)
            digest = sha256(capture_bytes(path)).hexdigest()
            refs.append(
                {"kind": "held_observations", "file": path.name, "sha256": digest},
            )
            instruments[key].update(
                pool_file=path.name, pool_sha256=digest,
                frame_path=record["source"].split("#", 1)[0],
            )
        observed_at = max(
            (entry["observed_at"] for entry in instruments.values()), key=instant,
        )
        _write_watermark(
            metadata, day, document, pool_files=refs, observed_at=observed_at,
                         held={"held_revision": held["held_revision"] + 1,
                               "updated_at": observed_at, "instruments": instruments})
        return {"status": "updated", "outcomes": outcomes}


def _digest_held_record(record):
    return _digest_bytes({key: value for key, value in record.items()
                          if key not in {"source", "capture_slot", "capture_launch"}})


def _digest_bytes(value):
    return sha256(_json_bytes(value)).hexdigest()


def _gap_key(gap):
    return gap["scope"], gap["reason"]


def _business_value(snapshot):
    keys = (
        "version_key", "data_date", "status", "strength", "temperature", "direction",
        "path", "assets", "observations",
    )
    return tuple(snapshot[key] for key in keys) + (
        sorted(_gap_key(gap) for gap in snapshot["gaps"]),
    )


def _update_outcome(prior, snapshot, from_projection):
    old_page = instant(prior["board_page_timestamp"])
    new_page = instant(snapshot["board_page_timestamp"])
    if new_page != old_page:
        if new_page < old_page:
            return "stale_ignored"
        old_key, *old_values = _business_value(prior)
        new_key, *new_values = _business_value(snapshot)
        if (
            old_key[0] == new_key[0] == "page" and old_values == new_values
            and same_class_version(old_key, prior["data_date"],
                                   new_key, snapshot["data_date"])
        ):
            return "unchanged"
        return "updated"
    if _business_value(prior) == _business_value(snapshot):
        return "unchanged"
    old_observed, new_observed = instant(prior["observed_at"]), instant(
        snapshot["observed_at"]
    )
    if new_observed != old_observed:
        return "updated" if new_observed > old_observed else "stale_ignored"
    if not from_projection:
        downgrade = (
            prior["status"] == "complete"
            and snapshot["status"] in {"pending_update", "interrupted"}
        )
        old_date, new_date = prior["data_date"], snapshot["data_date"]
        if downgrade or (old_date and new_date and new_date < old_date):
            return "stale_ignored"
    return "updated"


def upsert_class(
    reports_root, evidence_root, day, snapshot, *, pool_files, from_projection=False,
):
    """Commit one class and preserve other classes in the report."""
    outcomes = sync_classes(
        reports_root, evidence_root, day, lambda _: [(snapshot, pool_files)],
        from_projection=from_projection,
    )
    return outcomes[snapshot["class_id"]]


def _unsealed_bindings(metadata, day, document, watermark):
    revision = (watermark or {}).get("revision", 0)
    old = (watermark or {}).get("binding_ids", {})
    current = _document_binding_ids(document)
    if document["revision"] == revision and current == old:
        return {}
    if document["revision"] != revision + 1 or old.keys() - current.keys():
        raise DailyJsonCorruptError("cannot prove a single interrupted class commit")
    changes = {}
    for name, binding_id in current.items():
        if binding_id == old.get(name):
            continue
        proof = _binding_contents(metadata, day, name, binding_id)
        if (
            proof.get("previous_binding_id") != old.get(name)
            or proof["class_revision"] != document["classes"][name]["class_revision"]
        ):
            raise DailyJsonCorruptError("interrupted class commit identity differs")
        changes[name] = proof
    if not changes:
        raise DailyJsonCorruptError("interrupted class commit has no binding changes")
    return changes


def inspect_unsealed_commit(reports_root, evidence_root, day):
    _, metadata = _paths(reports_root, evidence_root, day)
    for _ in range(3):
        watermark = _read_watermark(metadata, day)
        try:
            document = _read_document(reports_root, evidence_root, day)
        except DailyJsonMissingError:
            if not (watermark or {}).get("revision"):
                return {}
            raise DailyJsonCorruptError("committed class document is missing") from None
        if _read_watermark(metadata, day) == watermark:
            return _unsealed_bindings(metadata, day, document, watermark)
    raise DailyJsonCorruptError("capture watermark changed during commit inspection")


def committed_operation_binding(reports_root, evidence_root, day, name):
    def inspect(watermark, document):
        if document is None or name not in document["classes"]:
            return None
        row = document["classes"][name]
        binding = _binding_contents(
            evidence_root / ".daily-json", day, name, watermark["binding_ids"][name],
        )
        return binding, (row["version_key"], row["data_date"])

    return _read_capture_snapshot(reports_root, evidence_root, day, inspect,
                                  allow_missing=True)


def sync_classes(
    reports_root, evidence_root, day, build_updates, *, from_projection,
    pool_files=(), observed_at=None, operation_proof=None, checkpoint_transition=None,
):
    """Project and commit a command's classes under one report-day lock."""
    target, metadata = _paths(reports_root, evidence_root, day)
    with _daily_lock(metadata, day):
        try:
            document = _read_document(reports_root, evidence_root, day)
        except DailyJsonMissingError:
            document = {"schema_version": 1, "report_date": day, "revision": 0,
                        "classes": {}}
        watermark = _read_watermark(metadata, day)
        classes = document["classes"]
        ahead = _unsealed_bindings(metadata, day, document, watermark)
        upgrading = watermark is not None and watermark.get("schema_version") != 2
        completed_revisions = {}
        if upgrading:
            _binding_pool_files(metadata, day, watermark)
            completed_revisions = {
                name: row["class_revision"] for name, row in classes.items()
                if name not in ahead and row["status"] == "complete"
            }
            completed_revisions.update({
                name: proof["previous_completed_revision"]
                for name, proof in ahead.items()
                if "previous_completed_revision" in proof
            })
        if ahead:
            operation_files = _pool_ref_union([
                ref for proof in ahead.values()
                for ref in proof.get("operation_pool_files", ())
            ])
            if pool_files or any(
                proof.get("operation_proof") != operation_proof
                or proof.get("checkpoint_transition") != checkpoint_transition
                for proof in ahead.values()
            ):
                raise DailyJsonCorruptError(
                    "interrupted class commit needs its exact request",
                )
        else:
            operation_files = list(pool_files)
        if operation_proof is None:
            updates = list(build_updates(classes))
        else:
            updates = list(build_updates(classes, watermark, operation_files, ahead))
        for snapshot, refs in updates:
            validate_class_snapshot(snapshot)
            _validate_pool_files(refs)
        if ahead:
            if {snapshot["class_id"] for snapshot, _ in updates} != ahead.keys():
                raise DailyJsonCorruptError(
                    "interrupted class commit class set differs",
                )
            for snapshot, refs in updates:
                name = snapshot["class_id"]
                if (
                    ahead[name].get("request_snapshot_sha256")
                    != _digest_bytes([snapshot, from_projection])
                    or _business_value(snapshot) != _business_value(classes[name])
                    or instant(snapshot["observed_at"])
                    != instant(classes[name]["observed_at"])
                    or _pool_ref_union(refs)
                    != _pool_ref_union(ahead[name]["pool_files"])
                ):
                    raise DailyJsonCorruptError(
                        "interrupted snapshot or pool identity differs",
                    )
            references = _pool_ref_union([
                *operation_files, *(ref for _, refs in updates for ref in refs),
            ])
            read_pool_records(
                daily_pool_dir(evidence_root, day), day, committed=references,
            )
            _write_watermark(metadata, day, document, pool_files=references,
                             observed_at=observed_at,
                             completed_revisions=completed_revisions)
            return {name: {"changed": False, "outcome": "unchanged"} for name in ahead}
        outcomes = {}
        changed = False
        committed = list(pool_files)
        if operation_proof is not None and watermark is None:
            _, legacy_refs = load_sealed_pool_baseline(evidence_root, day, None)
            committed.extend(ref for refs in legacy_refs.values() for ref in refs)
        for snapshot, refs in updates:
            name = snapshot["class_id"]
            prior = classes.get(name)
            outcome = (
                _update_outcome(prior, snapshot, from_projection)
                if prior else "updated"
            )
            outcomes[name] = {"changed": outcome == "updated", "outcome": outcome}
            if outcome != "updated":
                continue
            request_digest = _digest_bytes([snapshot, from_projection])
            if prior:
                times = {_gap_key(gap): gap["detected_at"] for gap in prior["gaps"]}
                snapshot = snapshot | {"gaps": [
                    gap | {"detected_at": times.get(_gap_key(gap), gap["detected_at"])}
                    for gap in snapshot["gaps"]
                ]}
            classes[name] = _stage_class(
                metadata, day, snapshot, refs, prior, operation_proof=operation_proof,
                operation_pool_files=operation_files,
                checkpoint_transition=checkpoint_transition,
                request_digest=request_digest,
                previous_completed_revision=completed_revisions.get(name),
            )
            committed.extend(refs)
            at = snapshot["observed_at"]
            document["updated_at"] = max(
                at, document.get("updated_at", at), key=instant,
            )
            changed = True
        if changed:
            document["revision"] += 1
            _commit(target, metadata, day, document, pool_files=committed,
                    observed_at=observed_at, completed_revisions=completed_revisions)
            read_daily_json(reports_root, evidence_root, day)
        elif updates or pool_files:
            _write_watermark(metadata, day, document, pool_files=committed,
                             observed_at=observed_at)
        return outcomes


def _stage_class(
    metadata, day, snapshot, pool_files, prior, *, operation_proof=None,
    operation_pool_files=(), checkpoint_transition=None, request_digest=None,
    previous_completed_revision=None,
):
    class_id = snapshot["class_id"]
    class_revision = prior["class_revision"] + 1 if prior else 1
    binding = {
        "report_date": day, "class_id": class_id, "class_revision": class_revision,
        "prepared_at": snapshot["observed_at"],
        "previous_binding_id": (
            prior["evidence_binding"]["binding_id"] if prior else None
        ),
        "pool_files": pool_files,
    }
    if operation_proof is not None:
        binding.update(operation_proof=operation_proof,
                       operation_pool_files=list(operation_pool_files))
    if checkpoint_transition is not None:
        binding["checkpoint_transition"] = checkpoint_transition
    if request_digest is not None:
        binding["request_snapshot_sha256"] = request_digest
    if previous_completed_revision is not None:
        binding["previous_completed_revision"] = previous_completed_revision
    binding_id = sha256(_json_bytes(binding)).hexdigest()
    binding_path = metadata / "bindings" / day / f"{binding_id}.json"
    if not binding_path.exists():
        _atomic_json(binding_path, binding)
    return snapshot | {
        "class_revision": class_revision,
        "evidence_binding": {
            "binding_id": binding_id,
            "selection_rule_version": SELECTION_RULE_VERSION,
            "discipline_version": "v3.3",
            "record_digests": [
                {"kind": ref["kind"], "sha256": ref["sha256"]} for ref in pool_files
            ],
        },
    }


def _commit(
    target, metadata, day, document, *, pool_files=(), observed_at=None,
    completed_revisions=None,
):
    _atomic_json(target, document)
    _write_watermark(metadata, day, document, pool_files=pool_files,
                     observed_at=observed_at, completed_revisions=completed_revisions)


def _prior_binding(metadata, evidence_root, day, name, binding_id):
    head, visited = None, set()
    pool = evidence_root / day / "pool"
    while binding_id is not None:
        if not _digest(binding_id) or binding_id in visited:
            raise DailyJsonCorruptError("invalid daily class binding chain")
        visited.add(binding_id)
        path = metadata / "bindings" / day / f"{binding_id}.json"
        raw = private_bytes(path.absolute())
        if sha256(raw).hexdigest() != binding_id:
            raise DailyJsonCorruptError("daily class binding needs verification")
        value = strict_json(raw)
        if value["report_date"] != day or value["class_id"] != name:
            raise DailyJsonCorruptError("daily class binding scope differs")
        _validate_pool_files(value["pool_files"])
        for ref in value["pool_files"]:
            original = private_bytes((pool / ref["file"]).absolute())
            if sha256(original).hexdigest() != ref["sha256"]:
                raise DailyJsonCorruptError("committed source needs verification")
        if head is None:
            head = {
                "class_revision": value["class_revision"],
                "evidence_binding": {"binding_id": binding_id},
            }
        binding_id = value["previous_binding_id"]
    return head


def commit_rebuilt_daily_json(reports_root, evidence_root, day, snapshots):
    """Replace a damaged report using the Skill's checked pool projection."""
    target, metadata = _paths(reports_root, evidence_root, day)
    with _daily_lock(metadata, day):
        try:
            read_daily_json(reports_root, evidence_root, day)
        except DailyJsonCorruptError:
            try:
                unsealed = inspect_unsealed_commit(reports_root, evidence_root, day)
            except DailyJsonCorruptError:
                unsealed = {}
            if unsealed:
                raise DailyJsonCorruptError(
                    "daily class JSON is ahead of its watermark",
                )
        else:
            raise ValueError("daily class JSON already reads successfully")
        snapshots = snapshots() if callable(snapshots) else snapshots
        if not snapshots:
            raise DailyJsonCorruptError("visual pool did not yield verified classes")
        for snapshot, refs in snapshots.values():
            validate_class_snapshot(snapshot)
            _validate_pool_files(refs)
        _check_path(target.parent)
        watermark = _read_watermark(metadata, day)
        revision = watermark["revision"] if watermark else 0
        previous = watermark["binding_ids"] if watermark else {}
        if previous.keys() - snapshots.keys():
            raise DailyJsonCorruptError("committed class absent from evidence pool")
        try:
            prior = {
                name: _prior_binding(metadata, evidence_root, day, name, binding_id)
                for name, binding_id in previous.items()
            }
        except FileNotFoundError as exc:
            raise DailyJsonCorruptError(
                "committed binding or source is missing",
            ) from exc
        classes = {
            name: _stage_class(metadata, day, snapshot, refs, prior.get(name))
            for name, (snapshot, refs) in snapshots.items()
        }
        updated_at = max((row["observed_at"] for row in classes.values()), key=instant)
        document = {
            "schema_version": 1, "report_date": day, "revision": revision + 1,
            "classes": classes, "updated_at": updated_at,
        }
        _validate_document(document, day)
        if target.exists() or target.is_symlink():
            if not target.is_symlink() and not target.is_file():
                raise DailyJsonCorruptError("unexpected daily class JSON file type")
            os.replace(target, metadata / f"{day}.corrupt-{time_ns()}.json")
            _sync_directory(metadata)
            _sync_directory(target.parent)
        _commit(target, metadata, day, document)
        return read_daily_json(reports_root, evidence_root, day)
