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

from .collection_recovery import POOL_KINDS
from .paper_authority import private_bytes, require_private_dir, strict_json
from .paper_evidence import SELECTION_RULE_VERSION, TEMPERATURES, instant
from .paper_evidence import day as valid_day

GAP_REASONS = frozenset({
    "updating", "waiting_update", "date_conflict", "calendar_withdrawn",
    "partial_scan", "subpools_pending", "series_pending", "pending_rescan",
    "retry_cap", "checkpoint_skipped", "checkpoint_hard_stop",
    "missing_date_proof_on_signal", "conflicting_identity", "missing_candidate_code",
    "member_withdrawn",
})
CANDIDATE_REASONS = frozenset({
    "unsupported_crypto_quote_read_only", "connected_crypto",
    "approved_hk_inverse_etf_proxy", "short_route_unsupported",
    "a_share_etf_route_unverified", "connected_equity_or_1x_etf",
    "futures_read_only", "option_read_only",
    "leveraged_or_unapproved_inverse_etf_read_only",
    "unsupported_channel_read_only",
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


def _validate_item(item, allowed_channels, action):
    if not (
        isinstance(item, dict) and ITEM_FIELDS <= item.keys() <= ITEM_FIELDS | {"paths"}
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
    if "paths" in item and not (
        isinstance(item["paths"], list) and len(item["paths"]) >= 2
        and all(map(_safe_path_list, item["paths"])) and item["path"] in item["paths"]
    ):
        raise ValueError("invalid daily class candidate paths")


def _validate_snapshot(snapshot):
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
    for item in snapshot["assets"]:
        _validate_item(item, {"futu_simulate", "binance_demo"}, "open")
        if item["code"] is None:
            raise ValueError("daily class asset has no verified code")
    for item in snapshot["observations"]:
        _validate_item(item, {"read_only"}, "observe")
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
        _validate_snapshot({
            key: value for key, value in row.items()
            if key not in {"class_revision", "evidence_binding"}
        })
        _validate_binding(row.get("evidence_binding"))


def read_daily_json(reports_root, evidence_root, day):
    """Read the committed document in a separate process or session."""
    target, metadata = _paths(reports_root, evidence_root, day)
    try:
        _check_path(target)
        try:
            raw = private_bytes(target.absolute())
        except FileNotFoundError:
            if (
                _read_watermark(metadata, day) is not None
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
        value = strict_json(private_bytes(watermark.absolute()))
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


def _write_watermark(metadata, day, document):
    value = {
        "revision": document["revision"],
        "binding_ids": {
            key: row["evidence_binding"]["binding_id"]
            for key, row in document["classes"].items()
        },
    }
    if _read_watermark(metadata, day) != value:
        _atomic_json(_watermark_path(metadata, day), value)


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
        return "updated" if new_page > old_page else "stale_ignored"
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


def sync_classes(reports_root, evidence_root, day, build_updates, *, from_projection):
    """Project and commit a command's classes under one report-day lock."""
    target, metadata = _paths(reports_root, evidence_root, day)
    with _daily_lock(metadata, day):
        try:
            document = read_daily_json(reports_root, evidence_root, day)
        except DailyJsonMissingError:
            document = {"schema_version": 1, "report_date": day, "revision": 0,
                        "classes": {}}
        watermark = _read_watermark(metadata, day)
        if watermark and watermark["revision"] > document["revision"]:
            raise DailyJsonCorruptError(
                "daily class JSON is older than its commit record",
            )
        classes = document["classes"]
        updates = list(build_updates(classes))
        for snapshot, refs in updates:
            _validate_snapshot(snapshot)
            _validate_pool_files(refs)
        outcomes = {}
        changed = False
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
            if prior:
                times = {_gap_key(gap): gap["detected_at"] for gap in prior["gaps"]}
                snapshot = snapshot | {"gaps": [
                    gap | {"detected_at": times.get(_gap_key(gap), gap["detected_at"])}
                    for gap in snapshot["gaps"]
                ]}
            classes[name] = _stage_class(metadata, day, snapshot, refs, prior)
            at = snapshot["observed_at"]
            document["updated_at"] = max(
                at, document.get("updated_at", at), key=instant,
            )
            changed = True
        if changed:
            document["revision"] += 1
            _commit(target, metadata, day, document)
            read_daily_json(reports_root, evidence_root, day)
        elif updates:
            _write_watermark(metadata, day, document)
        return outcomes


def _stage_class(metadata, day, snapshot, pool_files, prior):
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


def _commit(target, metadata, day, document):
    _atomic_json(target, document)
    _write_watermark(metadata, day, document)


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
            pass
        else:
            raise ValueError("daily class JSON already reads successfully")
        snapshots = snapshots() if callable(snapshots) else snapshots
        if not snapshots:
            raise DailyJsonCorruptError("visual pool did not yield verified classes")
        for snapshot, refs in snapshots.values():
            _validate_snapshot(snapshot)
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
