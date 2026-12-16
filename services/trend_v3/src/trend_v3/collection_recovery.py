"""Offline persistence and recovery for Trend Animals visual collection."""

import json
import os
import re
import stat
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from time import time_ns
from uuid import uuid4
from zoneinfo import ZoneInfo

from .market_calendars import (
    cash_calendar_market,
    market_component_floor,
    target_dates,
    valid_date,
)
from .paper_authority import private_bytes, require_private_dir
from .paper_evidence import (
    SIGNALS,
    TEMPERATURES,
    count_reconciled,
    day,
    instant,
    opening_signal_with_strength,
    parent_temperature_direction_ok,
    parse_row_signals,
    strength_meets_direction,
    strength_score,
)

POOL_KINDS = (
    "board_observations", "member_observations", "series_observations",
    "subpool_observations",
)
POOL_METADATA = ("reuse_summary", "collection_metrics", "calendar_updates")
DIRECTORY_SCOPE_FIELDS = ("directory_group", "breadcrumb")
ORIGINAL_FIELDS = (
    "source", "original_ref", "page_evidence", "head_evidence", "tail_evidence",
    "detail_source", "removed_evidence", "non_instrument_evidence",
    "reconciliation_evidence",
)


def daily_pool_dir(evidence_root: Path, day: str) -> Path:
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("expected an ISO report date")
    return evidence_root / day / "pool"


def _check_pool_path(path):
    if any(part.is_symlink() for part in (path, *path.absolute().parents)):
        raise ValueError(f"symlinked visual evidence path: {path}")


def _pool_timestamp(record):
    try:
        observed = datetime.fromisoformat(record["observed_at"])
        if observed.utcoffset() is not None:
            return observed
    except (KeyError, TypeError, ValueError):
        pass
    raise ValueError("invalid visual evidence observation timestamp")


def write_pool_record(pool_dir: Path, day: str, kind: str, record: dict, *,
                      launch: str | None = None) -> Path:
    if kind not in (*POOL_KINDS, *POOL_METADATA) or not isinstance(record, dict):
        raise ValueError("invalid visual evidence observation")
    if pool_dir != daily_pool_dir(pool_dir.parent.parent, day):
        raise ValueError("visual evidence pool is outside the report day")
    observed = _pool_timestamp(record)
    _check_pool_path(pool_dir)
    _private_directory(pool_dir.parent)
    _private_directory(pool_dir)
    require_private_dir(pool_dir)
    name = (
        f"{kind}-{observed:%Y%m%dT%H%M%S%f}-{time_ns():020d}-{uuid4().hex}.json"
    )
    path = pool_dir / name
    _atomic_json(path, {
        "schema_version": 1, "report_date": day, "kind": kind,
        "launch": launch, "record": record,
    })
    return path


def _unique_fields(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate visual evidence field: {key}")
        value[key] = item
    return value


def _invalid_constant(value):
    raise ValueError(f"invalid JSON constant: {value}")


def _read_pool_json(path, *, private=False):
    _check_pool_path(path)
    return json.loads(
        private_bytes(path.absolute()) if private else _read_regular(path),
        object_pairs_hook=_unique_fields,
        parse_constant=_invalid_constant,
    )


def _pool_identity(value, day):
    return (
        isinstance(value, dict) and type(value.get("schema_version")) is int
        and value["schema_version"] == 1 and value.get("report_date") == day
    )


def load_daily_pool(path: Path, day: str, *, launch: str | None = None) -> dict:
    _check_pool_path(path)
    if not path.is_dir():
        pool = _read_pool_json(path)
        if not (
            _pool_identity(pool, day)
            and (launch is None or pool.get("launch") == launch)
            and all(isinstance(pool.get(kind, []), list) for kind in POOL_KINDS)
            and all(kind in pool for kind in POOL_KINDS[:2])
        ):
            raise ValueError("visual evidence pool identity or schema is invalid")
        return pool

    require_private_dir(path)
    if path.stat().st_mode & 0o500 != 0o500:
        raise ValueError("visual evidence pool is not readable")
    end = datetime.fromisoformat(f"{day}T16:00:00").replace(
        tzinfo=ZoneInfo("Asia/Taipei"),
    )
    start = end - timedelta(days=1)
    pool = {
        "schema_version": 1, "report_date": day,
        **{kind: [] for kind in POOL_KINDS},
    }
    records = []
    pool["_metadata_records"] = {kind: [] for kind in POOL_METADATA}
    for entry in path.iterdir():
        if entry.name.startswith(".tmp") and not entry.is_symlink():
            continue
        if entry.suffix != ".json":
            raise ValueError("invalid visual evidence pool entry")
        envelope = _read_pool_json(entry, private=True)
        if not (
            _pool_identity(envelope, day) and envelope.get("kind") in (
                *POOL_KINDS, *POOL_METADATA,
            ) and isinstance(envelope.get("record"), dict)
        ):
            raise ValueError("invalid visual evidence pool record identity or schema")
        record = envelope["record"]
        observed = _pool_timestamp(record)
        if not start <= observed < end:
            raise ValueError("invalid visual evidence timestamp")
        kind = envelope["kind"]
        if kind in POOL_KINDS:
            try:
                updated = datetime.fromisoformat(record.get("page_timestamp"))
            except (TypeError, ValueError) as error:
                raise ValueError("invalid visual evidence timestamp") from error
            if updated.utcoffset() is None or updated > observed:
                raise ValueError("invalid visual evidence timestamp")
            if type(record.get("complete")) is not bool:
                raise ValueError("invalid visual evidence observation completeness")
        launch = envelope.get("launch")
        if kind in POOL_KINDS:
            record = record | {"originals_on_disk": True}
        if kind == "board_observations":
            record = {key: value for key, value in record.items() if key != "launch"}
            if isinstance(launch, str) and re.fullmatch(r"[a-f0-9]{32}", launch):
                record["launch"] = launch
        records.append((observed, entry.name, kind, record))
    for _, _, kind, record in sorted(records):
        if kind in POOL_KINDS:
            pool[kind].append(record)
        else:
            pool["_metadata_records"][kind].append(record)
    return pool


def _private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"unsafe evidence directory: {path}")


def _read_regular(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError(f"not a regular file: {path}")
        return stream.read()


def _atomic_json(path, value, *, immutable=False):
    fd, name = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(
                value, stream, ensure_ascii=False, sort_keys=True, allow_nan=False,
            )
            stream.flush()
            os.fsync(stream.fileno())
        if immutable:
            # Publish to the fixed page index without replacing another writer.
            os.link(name, path, follow_symlinks=False)
        else:
            os.replace(name, path)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        Path(name).unlink(missing_ok=True)


def _original_status(day_dir, value):
    if not isinstance(value, str) or not value or "\x00" in value:
        return "invalid"
    relative = Path(value.split("#", 1)[0])
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        return "invalid"
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        directory = os.open(day_dir, directory_flags)
        try:
            for part in relative.parts[:-1]:
                child = os.open(part, directory_flags, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(
                relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=directory,
            )
            with os.fdopen(fd, "rb") as stream:
                metadata = os.fstat(stream.fileno())
                if not stat.S_ISREG(metadata.st_mode) or not metadata.st_mode & 0o444:
                    return "invalid"
                if not stream.read(1):
                    return "invalid"
                if relative.suffix.lower() == ".json":
                    stream.seek(0)
                    json.load(
                        stream, object_pairs_hook=_unique_fields,
                        parse_constant=_invalid_constant,
                    )
        finally:
            os.close(directory)
    except FileNotFoundError:
        return "missing"
    except (OSError, ValueError):
        return "invalid"
    return "valid"


def _row_identity(row):
    if not isinstance(row, dict):
        return None
    if "identity" in row:
        identity = row["identity"]
        if isinstance(identity, str) and identity.strip():
            return identity
        if type(identity) is int and identity >= 0:
            return str(identity)
        return None
    if all(isinstance(row.get(key), str) and row[key] for key in (
        "market", "instrument_type", "instrument_id",
    )):
        return (row["market"], row["instrument_type"], row["instrument_id"])
    name = row.get("name")
    return name if isinstance(name, str) and name.strip() else None


def _overlap_problem(previous, current):
    for size in range(min(len(previous), len(current)), 0, -1):
        if list(previous)[-size:] == list(current)[:size]:
            if all(
                _business_row(left) == _business_row(right) for left, right in zip(
                    list(previous.values())[-size:], list(current.values())[:size],
                    strict=True,
                )
            ):
                return None
            return "overlap_conflict"
    return "missing_overlap"


def _business_row(row):
    fields = (
        "identity", "market", "instrument_type", "instrument_id", "code", "name",
        "temperature", "data_date", "row_date", "removed",
        "withdrawn", "section_group", "expiry_group", "inverse_proxy", "leveraged",
        "version", "indicator", "requires_series_drilldown", "currency",
        "inverse_factor",
    )
    facts = {key: row[key] for key in fields if key in row}
    if "strength" in row:
        score = strength_score(row["strength"])
        facts["strength"] = score if score is not None else row["strength"]
    if "signals" in row or "labels" in row:
        valid, signals = parse_row_signals(row)
        facts["signals"] = signals if valid else {
            key: row[key] for key in ("signals", "labels") if key in row
        }
    return facts


def _consistent_value(pages, *keys):
    values = [page[key] for page in pages for key in keys if page.get(key) is not None]
    return values[0] if values and all(value == values[0] for value in values) else None


def _counts_match(pages, rows):
    expected = _consistent_value(pages, "header_count", "member_count")
    adjustments = {}
    for key in ("removed_count", "non_instrument_count"):
        provided = any(key in page for page in pages)
        value = _consistent_value(pages, key) if provided else 0
        if type(value) is not int or value < 0:
            return False
        if value and not any(
            page.get(key.removesuffix("_count") + "_evidence")
            or page.get("reconciliation_evidence") for page in pages
        ):
            return False
        adjustments[key] = value
    grouped_count = None
    for group_field in ("section_group", "expiry_group"):
        if not any(group_field + "s" in page for page in pages):
            continue
        groups = _consistent_value(pages, group_field + "s")
        if not isinstance(groups, list) or not groups:
            return False
        declared = {}
        for group in groups:
            if not isinstance(group, dict):
                return False
            name, count = group.get("name"), group.get("count")
            if (
                not isinstance(name, str) or not name or name in declared
                or type(count) is not int or count < 0
            ):
                return False
            declared[name] = count
        counts = Counter(row.get(group_field) for row in rows)
        if counts.keys() - declared.keys() or any(
            counts[name] != count for name, count in declared.items()
        ):
            return False
        grouped_count = sum(declared.values())
    if expected is None and grouped_count is not None and not any(
        page.get("header_count") is not None or page.get("member_count") is not None
        for page in pages
    ):
        expected = grouped_count + sum(adjustments.values())
    return type(expected) is int and expected == len(rows) + sum(adjustments.values())


@dataclass(frozen=True)
class RecoveryPolicy:
    scroll_step_timeout_s: float = 20.0
    navigation_or_detail_timeout_s: float = 40.0
    max_no_progress_s: float = 60.0
    max_scroll_retries: int = 2
    max_session_recoveries: int = 1
    retry_backoff_s: float = 2.0


def normalized_directory_scope(record):
    declared = {}
    for key in DIRECTORY_SCOPE_FIELDS:
        if key in record:
            value = record[key]
            declared[key] = value.strip() if isinstance(value, str) else None
    return declared


def series_leaf_scope_matches(leaf, manifest):
    return (
        leaf.get("member_targets") == manifest.get("member_targets")
        and normalized_directory_scope(leaf) == normalized_directory_scope(manifest)
        and all(leaf.get(key) == manifest.get(key)
                for key in ("group", "version", "row_date"))
    )


class PageCheckpointStore:
    BINDING_FIELDS = ("page", "group", "version", "row_date", "subpool", "series")

    def __init__(self, evidence_root: Path, report_date: str):
        if date.fromisoformat(report_date).isoformat() != report_date:
            raise ValueError("expected an ISO report date")
        self.day_dir = evidence_root / report_date

    def _scope_dir(self, scope_key):
        if not isinstance(scope_key, str) or not re.fullmatch(
            r"[\w-]+(?:\.[\w-]+)*", scope_key
        ):
            raise ValueError("invalid checkpoint scope key")
        return self.day_dir / "checkpoints" / scope_key

    def _prepare_scope(self, scope_key):
        path = self._scope_dir(scope_key)
        for directory in (self.day_dir, path.parent, path):
            _private_directory(directory)
        return path

    def append_page(self, scope_key, page):
        index = page.get("page_index")
        if type(index) is not int or index < 0:
            raise ValueError("expected a nonnegative page index")
        directory = self._prepare_scope(scope_key)
        path = directory / f"page-{index:04}.json"
        checkpoint = self.load_checkpoint(scope_key)
        pages = checkpoint["pages"]
        if index < len(pages) and pages[index] == page:
            return {"accepted": True}
        previous = _page_rows(pages[-1]) if pages else {}
        merged = {_row_identity(row): row for row in checkpoint["rows"]}
        binding = self.scope_binding(page)
        if (
            index != len(pages) or (pages and pages[-1].get("tail_seen") is True)
        ):
            problem = {"reason": "invalid_page_index"}
        elif pages and binding != checkpoint["scope_binding"]:
            problem = {"reason": "scope_mismatch"}
        else:
            problem = self._page_problem(page, previous, merged)
            if problem is None and page.get("tail_seen") is True:
                rows = list((merged | _page_rows(page)).values())
                if reason := self._tail_problem([*pages, page], rows):
                    problem = {"reason": reason}
        if problem is not None:
            return self._reject_page(directory, index, problem)
        try:
            _atomic_json(path, page, immutable=True)
        except FileExistsError:
            if json.loads(_read_regular(path)) != page:
                return self._reject_page(
                    directory, index, {"reason": "conflicting_page"},
                )
        meta = self._metadata(directory)
        if not pages or meta.get("status") in ("skipped_with_gap", "hard_stop"):
            _atomic_json(directory / "meta.json", {
                "status": "collecting", "scope_binding": binding,
                "rejected_attempts": checkpoint["rejected_attempts"],
                "retry_events": checkpoint["retry_events"],
                "prior_gaps": [
                    *meta.get("prior_gaps", []),
                    *([meta["gap"]] if "gap" in meta else []),
                ],
            })
        return {"accepted": True}

    def scope_binding(self, page):
        binding = {
            "report_date": page.get("report_date", self.day_dir.name),
            **{key: page.get(key) for key in self.BINDING_FIELDS},
        }
        for key in ("subpool_identity", "series_identity"):
            if key in page:
                binding[key] = page[key]
        anchor = self.manifest_anchor(page)
        if anchor is not None:
            binding["manifest_anchor"] = anchor
        if directory_scope := normalized_directory_scope(page):
            binding["directory_scope"] = directory_scope
        return binding

    @staticmethod
    def manifest_anchor(page):
        fields = (
            ("manifest_observed_at", "directory_observed_at"),
            ("manifest_page_timestamp", "directory_page_timestamp"),
        )
        aliases = [[page[key] for key in keys if key in page] for keys in fields]
        if "manifest_anchor" in page:
            anchor = page["manifest_anchor"]
            if not isinstance(anchor, list) or len(anchor) != 2:
                return False
            for stamps, value in zip(aliases, anchor, strict=True):
                stamps.append(value)
        if not any(aliases):
            return None
        observed, updated = ({instant(value) for value in stamps} for stamps in aliases)
        if len(observed) != 1 or len(updated) != 1 or None in observed | updated:
            return False
        observed_at, updated_at = next(iter(observed)), next(iter(updated))
        if updated_at > observed_at:
            return False
        local = ZoneInfo("Asia/Taipei")
        return [
            stamp.astimezone(local).isoformat() for stamp in (observed_at, updated_at)
        ]

    @staticmethod
    def _metadata(directory):
        try:
            meta = json.loads(_read_regular(directory / "meta.json"))
        except FileNotFoundError:
            return {}
        if not isinstance(meta, dict):
            raise ValueError("invalid checkpoint metadata")
        return meta

    def _reject_page(self, directory, index, problem):
        meta = self._metadata(directory)
        attempt = {"page_index": index, **problem}
        _atomic_json(directory / "meta.json", meta | {
            "rejected_attempts": [*meta.get("rejected_attempts", []), attempt],
        })
        return {"accepted": False, "gap": attempt}

    def load_checkpoint(self, scope_key):
        directory = self._scope_dir(scope_key)
        if any(path.is_symlink() for path in (
            self.day_dir, directory.parent, directory,
        )):
            raise ValueError("unsafe checkpoint directory")
        try:
            metadata = self._metadata(directory)
        except (OSError, ValueError):
            metadata = None
        pages, gaps, merged = [], [], {}
        previous = {}
        binding = None
        paths = sorted(
            (int(path.stem[5:]), path) for path in directory.glob("page-*.json")
            if re.fullmatch(r"page-\d{4,}", path.stem)
        )
        for index, path in paths:
            try:
                page = json.loads(_read_regular(path))
            except (OSError, ValueError):
                page = None
            if index != len(pages) or not isinstance(page, dict) or (
                page.get("page_index") != index
            ):
                gaps.append({"reason": "invalid_page", "page_index": index})
                break
            if pages and pages[-1].get("tail_seen") is True:
                gaps.append({"reason": "page_after_tail", "page_index": index})
                break
            if binding is not None and self.scope_binding(page) != binding:
                gaps.append({"reason": "scope_mismatch", "page_index": index})
                break
            problem = self._page_problem(page, previous, merged)
            if problem is not None:
                gaps.append({"page_index": index, **problem})
                break
            binding = self.scope_binding(page)
            previous = _page_rows(page)
            merged.update(previous)
            pages.append(page)
        rows = list(merged.values())
        tail_evidence = pages[-1].get("tail_evidence") if pages else None
        tail_seen = bool(pages and pages[-1].get("tail_seen") is True)
        if not gaps:
            if not tail_seen:
                gaps.append({"reason": "missing_tail"})
            elif reason := self._tail_problem(pages, rows):
                gaps.append({"reason": reason})
        if not isinstance(metadata, dict):
            gaps.append({"reason": "invalid_checkpoint_metadata"})
            metadata = {}
        stored_binding = metadata.get("scope_binding", binding)
        if isinstance(stored_binding, dict):
            stored_binding = stored_binding.copy()
            if "manifest_anchor" in stored_binding:
                stored_binding["manifest_anchor"] = self.manifest_anchor(stored_binding)
            if binding and "directory_scope" in binding:
                stored_binding.setdefault("directory_scope", binding["directory_scope"])
        if stored_binding != binding:
            gaps.append({"reason": "scope_mismatch"})
        attempts, retry_events = _checkpoint_attempts(metadata)
        gaps.extend(gap for gap in attempts if gap["page_index"] >= len(pages))
        if metadata.get("gap"):
            gaps.append(metadata["gap"])
        return {
            "complete": not gaps,
            "pages": pages,
            "rows": rows,
            "gaps": gaps,
            "head_seen": bool(pages),
            "tail_seen": tail_seen,
            "tail_evidence": tail_evidence,
            "last_verified_page": pages[-1]["page_index"] if pages else None,
            "last_verified_anchor": next(reversed(previous), None),
            "scope_binding": binding,
            "checkpoint_status": metadata.get("status", "collecting"),
            "rejected_attempts": attempts,
            "retry_events": retry_events,
            "prior_gaps": metadata.get("prior_gaps", []),
        }

    def _tail_problem(self, pages, rows):
        if not _counts_match(pages, rows):
            return "count_mismatch"
        if any(self._missing_adjustment_proof(pages, flag, proof) for flag, proof in (
            ("removed_count", "removed_evidence"),
            ("non_instrument_count", "non_instrument_evidence"),
            ("tail_reconciled", "reconciliation_evidence"),
        )):
            return "invalid_count_original"
        return None

    def matches_submission(self, checkpoint, payload, *, row_field):
        rows = payload.get(row_field)
        if not isinstance(rows, list):
            return False
        identities = [_row_identity(row) for row in rows]
        if None in identities or len(set(identities)) != len(rows):
            return False
        saved_rows = checkpoint["rows"]
        coverage = (
            "header_count", "member_count", "removed_count", "non_instrument_count",
            "tail_reconciled", "section_groups", "expiry_groups", "page_indicator",
        )
        pages = checkpoint["pages"]
        observed = instant(payload.get("observed_at"))
        return (
            self.scope_binding(payload) == checkpoint["scope_binding"]
            and observed is not None
            and observed >= max(instant(page["observed_at"]) for page in pages)
            and [_business_row(row) for row in rows]
            == [_business_row(row) for row in saved_rows]
            and payload.get("tail_seen") is True
            and instant(payload.get("page_timestamp"))
            == instant(pages[-1]["page_timestamp"])
            and all(payload.get(key) == _consistent_value(pages, key)
                    for key in coverage)
            and self._tail_problem([payload], rows) is None
            and all(_original_status(self.day_dir, payload.get(key)) == "valid"
                    for key in ("source", "tail_evidence"))
            and all(
                _original_status(self.day_dir, row[key]) == "valid"
                for row in rows for key in ("source", "detail_source", "original_ref")
                if key in row
            )
        )

    def _missing_adjustment_proof(self, pages, flag, proof):
        if not any(page.get(flag) for page in pages):
            return False
        references = [
            ref for page in pages for ref in (
                page.get(proof), page.get("reconciliation_evidence"),
            ) if ref is not None
        ]
        return not references or any(
            _original_status(self.day_dir, ref) != "valid" for ref in references
        )

    def _page_problem(self, page, previous, merged):
        binding = self.scope_binding(page)
        if binding["report_date"] != self.day_dir.name:
            return {"reason": "scope_mismatch"}
        anchor = binding.get("manifest_anchor")
        if anchor is False or any(
            not value for value in binding.get("directory_scope", {}).values()
        ):
            return {"reason": "scope_mismatch"}
        for kind in ("subpool", "series"):
            if binding["page"] != f"{kind}_components":
                continue
            identity = binding.get(f"{kind}_identity")
            if not (
                binding[kind] and isinstance(identity, list) and len(identity) == 3
                and all(isinstance(part, str) and part.strip() for part in identity)
                and anchor is not None
            ):
                return {"reason": "scope_mismatch"}
        if page["page_index"] == 0 and page.get("head_seen") is not True:
            return {"reason": "missing_head"}
        try:
            observed = _pool_timestamp(page)
            updated = datetime.fromisoformat(page.get("page_timestamp"))
        except (TypeError, ValueError):
            return {"reason": "invalid_page_clock"}
        if updated.utcoffset() is None or updated > observed:
            return {"reason": "invalid_page_clock"}
        if anchor and instant(anchor[0]) > observed:
            return {"reason": "scope_mismatch"}
        fields = ["source"]
        if page.get("tail_seen") is True:
            fields.append("tail_evidence")
        for proof_field in fields:
            path = page.get(proof_field)
            if _original_status(self.day_dir, path) != "valid":
                return {"reason": "invalid_original", "path": path}
        rows = page.get("rows", page.get("members"))
        if not isinstance(rows, list):
            return {"reason": "invalid_rows"}
        current = {}
        for row in rows:
            identity = _row_identity(row)
            if identity is None:
                return {"reason": "invalid_identity"}
            if identity in current and _business_row(current[identity]) != (
                _business_row(row)
            ):
                return {"reason": "duplicate_identity_conflict"}
            current[identity] = row
        if page["page_index"] > 0:
            if problem := _overlap_problem(previous, current):
                return {"reason": problem}
        if any(
            _business_row(merged[key]) != _business_row(current[key])
            for key in merged.keys() & current.keys()
        ):
            return {"reason": "duplicate_identity_conflict"}
        return None

    def resume_anchor(self, scope_key):
        checkpoint = self.load_checkpoint(scope_key)
        if checkpoint["last_verified_page"] is None:
            return None
        return {
            "page_index": checkpoint["last_verified_page"],
            "identity": checkpoint["last_verified_anchor"],
        }

    def finalize_checkpoint(self, scope_key):
        path = self._prepare_scope(scope_key)
        result = self.load_checkpoint(scope_key)
        if result["complete"]:
            _atomic_json(path / "meta.json", self._metadata(path) | {
                "status": "finalized", "scope_binding": result["scope_binding"],
            })
            result["checkpoint_status"] = "finalized"
        return result

    def record_retry(self, scope_key, at, reason, index, cap):
        directory = self._prepare_scope(scope_key)
        checkpoint = self.load_checkpoint(scope_key)
        if type(index) is not int or index != len(checkpoint["pages"]):
            raise ValueError("checkpoint retry requires the current page index")
        if checkpoint["tail_seen"]:
            raise ValueError("checkpoint retry cannot follow a completed tail")
        retries, _ = _checkpoint_retry_totals(checkpoint)
        if retries[_retry_family(reason)] >= cap:
            raise ValueError("checkpoint retry exceeds the recovery limit")
        event = {"page_index": index, "reason": reason, "observed_at": at.isoformat()}
        _atomic_json(directory / "meta.json", self._metadata(directory) | {
            "retry_events": [*checkpoint["retry_events"], event],
            "rejected_attempts": checkpoint["rejected_attempts"],
        })
        return {"accepted": False, "gap": event}

    def mark_skipped_gap(self, scope_key, gap):
        status = "hard_stop" if gap.get("reason") in HARD_STOPS else "skipped_with_gap"
        path = self._prepare_scope(scope_key)
        metadata = self._metadata(path)
        _, recorded = _checkpoint_attempts(metadata)
        if recorded or "observed_at" in gap:
            gap = gap | {"retry_events_recorded": len(recorded)}
        prior = metadata.get("gap")
        if prior and prior != gap:
            metadata["prior_gaps"] = [*metadata.get("prior_gaps", ()), prior]
        _atomic_json(path / "meta.json", metadata | {"status": status, "gap": gap})
        return self.load_checkpoint(scope_key)


HARD_STOPS = {
    "login_security", "security_challenge", "ambiguous_window_ownership",
}
TIMEOUTS = {"scroll_unresponsive", "step_timeout", "no_progress"}


def _retry_family(reason):
    return "session" if reason == "session_lost" else "scroll"


def _checkpoint_attempts(metadata):
    rejections, legacy_retries = [], []
    for item in metadata.get("rejected_attempts", ()):
        if "observed_at" in item and item["reason"] in TIMEOUTS | {"session_lost"}:
            legacy_retries.append(item)
        else:
            rejections.append(item)
    return rejections, [*legacy_retries, *metadata.get("retry_events", ())]


def _checkpoint_retry_totals(checkpoint):
    events = checkpoint["retry_events"]
    retries = Counter(_retry_family(event["reason"]) for event in events)
    timeouts = sum(event["reason"] in TIMEOUTS for event in events)
    unrecorded = Counter()
    unrecorded_timeouts = 0
    for gap in (*checkpoint["prior_gaps"], *checkpoint["gaps"]):
        if "retry_used" not in gap:
            continue
        if "retry_events_recorded" in gap:
            recorded = events[:gap["retry_events_recorded"]]
        else:
            at = instant(gap.get("observed_at"))
            recorded = [
                event for event in events
                if at is None or instant(event["observed_at"]) <= at
            ]
        family = _retry_family(gap["reason"])
        seen = sum(_retry_family(event["reason"]) == family for event in recorded)
        seen_timeouts = sum(event["reason"] in TIMEOUTS for event in recorded)
        unrecorded[family] = max(unrecorded[family], gap["retry_used"] - seen)
        unrecorded_timeouts = max(
            unrecorded_timeouts, gap["timeout_count"] - seen_timeouts,
        )
    return retries + unrecorded, timeouts + unrecorded_timeouts


def _page_rows(page):
    return {
        _row_identity(row): row for row in page.get("rows", page.get("members", ()))
    }


@dataclass
class CollectionMetrics:
    started_at: float
    retry_limits: dict
    events: list = field(default_factory=list)
    ended_at: float | None = None

    def record(self, kind, at, **data):
        self.events.append({"kind": kind, "at": at, **data})


def summarize_run_metrics(metrics):
    if isinstance(metrics, CollectionMetrics):
        metrics = {
            "started_at": metrics.started_at, "ended_at": metrics.ended_at,
            "retry_limits": metrics.retry_limits, "events": metrics.events,
        }
    events = metrics["events"]
    start, end = metrics["started_at"], metrics["ended_at"]
    captures = [event for event in events if event["kind"] == "capture"]
    reads = [(event["scope"], event["source"]) for event in captures]
    settled = [start, *(event["at"] for event in captures), end]
    effective = sum(event["duration"] for event in captures)
    retry_counts = Counter(
        event["retry"] for event in events if event["kind"] == "retry"
    )
    reuse = [event for event in events if event["kind"] == "reuse"]
    def milliseconds(seconds):
        return round(seconds * 1000)

    return metrics | {
        "total_elapsed_ms": milliseconds(end - start),
        "effective_capture_ms": milliseconds(effective),
        "wait_and_retry_ms": milliseconds(max(0, end - start - effective)),
        "max_no_progress_ms": milliseconds(
            max(next_at - at for at, next_at in zip(settled, settled[1:]))
        ),
        "frames_captured": len(captures),
        "duplicate_reads": len(reads) - len(set(reads)),
        **{
            f"reused_{unit}": sum(event.get(unit, 0) for event in reuse)
            for unit in ("classes", "subpools", "members", "details")
        },
        "retry_counts": {
            key: {"used": retry_counts[key], "limit": limit}
            for key, limit in metrics["retry_limits"].items()
        },
        "timeout_count": sum(event["kind"] == "timeout" for event in events),
        "skipped_classes": [
            event["scope"] for event in events if event["kind"] == "skip"
        ],
        "gaps": [
            {"scope": event["scope"], **gap}
            for event in events if event["kind"] == "outcome"
            for gap in event["gaps"]
        ],
    }


def checkpoint_metrics(checkpoint):
    pages = checkpoint["pages"]
    observed = [instant(page["observed_at"]) for page in pages]
    sources = [page["source"].split("#", 1)[0] for page in pages]
    covered, progress = set(), []
    for page, at in zip(pages, observed, strict=True):
        identities = _page_rows(page).keys()
        if identities - covered or page.get("tail_seen") is True:
            progress.append(at)
        covered.update(identities)
    gaps = [
        gap for gap in (*checkpoint["prior_gaps"], *checkpoint["gaps"])
        if "retry_used" in gap
    ]
    policy = RecoveryPolicy()
    retries, timeouts = _checkpoint_retry_totals(checkpoint)
    recovery_limits = {
        "session": policy.max_session_recoveries, "scroll": policy.max_scroll_retries,
    }
    retry_counts_by_kind = {
        family: {"used": retries[family], "limit": limit}
        for family, limit in recovery_limits.items()
    }
    active_families = set(retries) | {
        _retry_family(gap["reason"]) for gap in gaps if gap["retry_limit"]
    }
    times = [*progress, *observed[-1:]]
    no_progress_ms = [
        round((after - before).total_seconds() * 1000)
        for before, after in zip(times, times[1:])
    ]
    elapsed_ms = (
        round((observed[-1] - observed[0]).total_seconds() * 1000) if observed else 0
    )
    return {
        "frames_captured": len(set(sources)),
        "duplicate_reads": len(sources) - len(set(sources)),
        "retry_counts": {
            "used": retries.total(),
            "limit": sum(recovery_limits[family] for family in active_families),
        },
        "retry_counts_by_kind": retry_counts_by_kind,
        "timeout_count": timeouts,
        "max_no_progress_ms": max(
            [0, *no_progress_ms, *(gap.get("max_no_progress_ms", 0) for gap in gaps)],
        ),
        "elapsed_ms": max([elapsed_ms, *(gap.get("elapsed_ms", 0) for gap in gaps)]),
        "gaps": checkpoint["gaps"],
    }


def _coverage_diff(initial, other):
    before = [_row_identity(row) for row in initial["rows"]]
    after = [_row_identity(row) for row in other["rows"]]
    result = {
        key: [initial.get(key), other.get(key)]
        for key in ("complete", "head_seen", "tail_seen")
        if initial.get(key) != other.get(key)
    }
    for key, difference in (
        ("missing", set(before) - set(after)), ("added", set(after) - set(before)),
    ):
        if difference:
            result[key] = sorted(difference, key=str)
    if before != after:
        result["roster_changed"] = True
    if len(before) != len(after):
        result["row_count"] = [len(before), len(after)]
    return result


def compare_collection_runs(initial_metrics, reuse_metrics, resume_metrics, *,
                            initial_roster, reuse_roster, resume_roster):
    return {
        "initial": summarize_run_metrics(initial_metrics),
        "reuse": summarize_run_metrics(reuse_metrics),
        "resume": summarize_run_metrics(resume_metrics),
        "coverage_parity": {
            "reuse": _coverage_diff(initial_roster, reuse_roster),
            "resume": _coverage_diff(initial_roster, resume_roster),
        },
    }


class BoundedCollectionRunner:
    """Coordinate checkpoints with a source that honors a blocking-call budget.

    A page source returns a page or a failure reason from read_page(), and
    returns None or a failure reason from recover(). Both take timeout_s.
    The source must stop its operation at that deadline before returning.
    """

    def __init__(self, store, policy, clock):
        self.store = store
        self.policy = policy
        self.clock = clock

    def collect_class_sequence(self, targets, page_source):
        classes = {}
        hard_stop = None
        metrics = CollectionMetrics(self.clock.monotonic(), {
            "scroll": self.policy.max_scroll_retries,
            "session": self.policy.max_session_recoveries,
        })
        for target in targets:
            scope = target["scope_key"]
            outcome = self._collect_class(target, page_source, metrics)
            classes[scope] = outcome
            at = self.clock.monotonic()
            metrics.record("outcome", at, scope=scope, gaps=outcome["gaps"])
            if outcome["status"] == "skipped_with_gap":
                metrics.record("skip", at, scope=scope)
            if outcome["status"] == "hard_stop":
                hard_stop = outcome["reason"]
                break
        metrics.ended_at = self.clock.monotonic()
        return {
            "classes": classes, "hard_stop": hard_stop,
            "metrics": summarize_run_metrics(metrics),
        }

    def _collect_class(self, target, source, metrics):
        scope = target["scope_key"]
        policy = self.policy
        checkpoint = self.store.load_checkpoint(scope)
        if checkpoint["complete"]:
            metrics.record(
                "reuse", self.clock.monotonic(), scope=scope, classes=1,
                members=len(checkpoint["rows"]),
                subpools=int(target.get("operation") == "subpool"),
                details=int(target.get("operation") == "detail"),
            )
            return {**checkpoint, "status": "complete"}
        anchor = self.store.resume_anchor(scope)
        progress_at = self.clock.monotonic()
        retries = recoveries = timeouts = 0
        reason = None
        while True:
            remaining = policy.max_no_progress_s - (
                self.clock.monotonic() - progress_at
            )
            if remaining <= 0:
                reason = reason or "no_progress"
                break
            step = (
                policy.navigation_or_detail_timeout_s
                if anchor is None or target.get("operation") == "detail"
                else policy.scroll_step_timeout_s
            )
            budget = min(remaining, step)
            started_at = self.clock.monotonic()
            timed_out = (
                "scroll_unresponsive" if step == policy.scroll_step_timeout_s
                else "step_timeout"
            )
            try:
                reading = source.read_page(target, anchor, timeout_s=budget)
            except TimeoutError:
                reading = {"reason": timed_out}
            reason = reading.get("reason")
            if reason in HARD_STOPS:
                return {**checkpoint, "status": "hard_stop", "reason": reason}
            if reason is None and self.clock.monotonic() - started_at >= budget:
                reason = timed_out
            if reason is None:
                expected = 0 if anchor is None else anchor["page_index"] + 1
                if reading.get("page_index") == expected:
                    accepted = self.store.append_page(scope, reading)
                    observed_at = self.clock.monotonic()
                    metrics.record(
                        "capture", observed_at, scope=scope,
                        source=reading.get("source"),
                        duration=observed_at - started_at,
                    )
                    covered = len(checkpoint["rows"])
                    checkpoint = self.store.load_checkpoint(scope)
                    if (
                        not accepted["accepted"]
                        or checkpoint["last_verified_page"] != expected
                    ):
                        return {**checkpoint, "status": "gap"}
                    anchor = self.store.resume_anchor(scope)
                    if reading.get("tail_seen"):
                        checkpoint = self.store.finalize_checkpoint(scope)
                        status = "complete" if checkpoint["complete"] else "gap"
                        return {**checkpoint, "status": status}
                    if len(checkpoint["rows"]) > covered:
                        progress_at = observed_at
                        continue
                reason = "no_progress"
            timeouts += int(reason in TIMEOUTS)
            if reason in TIMEOUTS:
                metrics.record("timeout", self.clock.monotonic(), scope=scope)
            session_lost = reason == "session_lost"
            retry_used = recoveries if session_lost else retries
            retry_limit = (
                policy.max_session_recoveries if session_lost
                else policy.max_scroll_retries
            )
            if (
                (reason not in TIMEOUTS and not session_lost)
                or retry_used >= retry_limit
                or self.clock.monotonic() - progress_at >= policy.max_no_progress_s
            ):
                break
            remaining = policy.max_no_progress_s - (
                self.clock.monotonic() - progress_at
            )
            if policy.retry_backoff_s >= remaining:
                break
            self.clock.sleep(policy.retry_backoff_s)
            if not session_lost:
                retries += 1
                metrics.record("retry", self.clock.monotonic(), scope=scope,
                               retry="scroll")
            if session_lost or (
                retries == 2 and recoveries < policy.max_session_recoveries
            ):
                recoveries += 1
                metrics.record("retry", self.clock.monotonic(), scope=scope,
                               retry="session")
                remaining = policy.max_no_progress_s - (
                    self.clock.monotonic() - progress_at
                )
                budget = min(remaining, policy.navigation_or_detail_timeout_s)
                try:
                    recovery = source.recover(target, anchor, timeout_s=budget)
                except TimeoutError:
                    recovery = "step_timeout"
                if recovery in HARD_STOPS:
                    return {**checkpoint, "status": "hard_stop", "reason": recovery}
                if recovery in TIMEOUTS:
                    timeouts += 1
                    metrics.record("timeout", self.clock.monotonic(), scope=scope)

        session_lost = reason == "session_lost"
        gap = {
            "reason": reason,
            "retry_used": recoveries if session_lost else retries,
            "retry_limit": (
                policy.max_session_recoveries if session_lost
                else policy.max_scroll_retries
            ),
            "timeout_count": timeouts,
            "last_verified_page": checkpoint["last_verified_page"],
            "last_verified_anchor": checkpoint["last_verified_anchor"],
        }
        return {**self.store.mark_skipped_gap(scope, gap), "status": "skipped_with_gap"}


def capture_original_refs(record):
    buckets = ("rows", *MEMBER_BUCKETS)
    rows = [row for bucket in buckets for row in record.get(bucket, ())]
    return list(dict.fromkeys(
        value for proof in (record, *rows) if isinstance(proof, dict)
        for key in ORIGINAL_FIELDS
        if isinstance(value := proof.get(key), str) and value
    ))


def archived_originals_missing(day_dir, record):
    if day_dir is None or record.get("originals_on_disk") is not True:
        return False
    refs = capture_original_refs(record)
    return any(_original_status(day_dir, ref) != "valid" for ref in refs)


def pool_board_blocks(board, daily, day_dir):
    return (
        board.get("page_indicator") == "flashing_yellow"
        or (not daily and board.get("complete") is False and not board.get("rows"))
        or archived_originals_missing(day_dir, board)
    )


def _qualified_daily_board(day_dir, board):
    observed = instant(board.get("observed_at"))
    rows = board.get("rows")
    if not (
        observed is not None and board.get("complete") is True
        and board.get("page_indicator") in (None, "green")
        and board.get("app") == "趋势动物Pro" and board.get("page") == "大类资产"
        and board.get("group") == "金融资产"
        and isinstance(rows, list) and rows
        and count_reconciled(board, board.get("header_count"), len(rows))
    ):
        return False
    observation_day = observed.astimezone(ZoneInfo("Asia/Taipei")).date().isoformat()
    names = set()
    for row in rows:
        if not isinstance(row, dict):
            return False
        name = row.get("name")
        if not (
            isinstance(name, str) and name and name == name.strip()
            and name not in names
            and valid_date(row.get("row_date"))
            and row["row_date"] <= observation_day
            and row.get("temperature") in (None, *TEMPERATURES)
            and strength_score(row.get("strength")) is not None
            and parse_row_signals(row)[0]
            and _original_status(day_dir, row.get("source")) == "valid"
        ):
            return False
        names.add(name)
    return not archived_originals_missing(day_dir, board | {"originals_on_disk": True})


def latest_pool_board(readings, day_dir):
    """Keep a block until a chronologically newer qualified reading clears it."""
    latest_key, latest, latest_daily = None, {}, False
    for key, board, daily in sorted(readings, key=lambda reading: reading[0]):
        if (
            pool_board_blocks(latest, latest_daily, day_dir)
            and not pool_board_blocks(board, daily, day_dir)
            and (
                key <= latest_key
                or (daily and not _qualified_daily_board(day_dir, board))
            )
        ):
            continue
        latest_key, latest, latest_daily = key, board, daily
    return latest, latest_daily


def verified_original_records(day_dir, records):
    return [
        record | {"complete": False, "originals_missing": True}
        if archived_originals_missing(day_dir, record) else record
        for record in records
    ]


def verify_original_files(evidence_day_dir: Path, records: list[dict]) -> dict:
    result = {"valid": [], "missing": [], "invalid": [], "affected": []}
    checked = {}
    for record in records:
        paths = [
            record[proof_field] for proof_field in ORIGINAL_FIELDS
            if record.get(proof_field) is not None
        ]
        affected = not paths
        for path in paths:
            if not isinstance(path, str):
                affected = True
                if None not in result["invalid"]:
                    result["invalid"].append(None)
                continue
            if path not in checked:
                checked[path] = _original_status(evidence_day_dir, path)
                result[checked[path]].append(path)
            affected |= checked[path] != "valid"
        if affected:
            result["affected"].append({
                "subpool": record.get("subpool"),
                "member": record.get("instrument_id"),
            })
    return result


def _direction(row):
    if row.get("indicator") not in (None, "green") or any(
        row.get(key) for key in ("withdrawn", "removed")
    ):
        return None
    return next(
        (direction for direction in SIGNALS
         if strength_meets_direction(row.get("strength"), direction)
         and parent_temperature_direction_ok(row.get("temperature"), direction, row)),
        None,
    )


def _subpool_specs(rows, direction):
    specs, seen = {}, set()
    for row in rows:
        kind = row.get("instrument_type")
        if kind not in {"industry", "etf_group", "futures_series", "crypto_group"}:
            continue
        name = row.get("name")
        if not isinstance(name, str) or not name or name in seen:
            return None
        seen.add(name)
        if row.get("removed") or row.get("withdrawn"):
            continue
        inverse = row.get("inverse_proxy") is True
        if inverse and (kind != "etf_group" or direction != "short"):
            continue
        target = "long" if inverse else direction
        if target == _direction(row) and target in SIGNALS:
            member = row.get("instrument_id")
            identity = [
                row.get("market"), kind, name.strip() if member is None else member,
            ]
            if not all(isinstance(part, str) and part.strip() for part in identity):
                return None
            specs[name] = {
                "identity": identity,
                "target_signal": SIGNALS[target][2],
                "proxy_mode": "inverse_long" if inverse else "direct",
            }
    return specs


def retained_subpool_anchor(manifest, candidates, name, direction, *,
                            since=None, floor_valid=None, originals_valid=None):
    """Resolve retained bindings against the complete directory they came from."""
    anchors = manifest.get("retained_manifest_anchors", {})
    if not isinstance(anchors, dict):
        return None
    if name not in anchors:
        return (
            manifest.get("manifest_observed_at", manifest.get("observed_at")),
            manifest.get("manifest_page_timestamp", manifest.get("page_timestamp")),
        )
    binding = anchors[name]
    if not isinstance(binding, list) or len(binding) != 2:
        return None
    anchor_at, anchor_page = map(instant, binding)
    current = instant(manifest.get("observed_at"))
    epoch = max(
        (stamp for stamp in (instant(manifest.get("direction_since")), since)
         if stamp is not None), default=None,
    )
    specs = _subpool_specs(manifest.get("members", ()), direction) or {}
    spec = specs.get(name)
    if not (
        spec and anchor_at and anchor_page and current
        and anchor_page <= anchor_at < current
        and (epoch is None or epoch <= anchor_at)
    ):
        return None
    scope = (
        "group", "version", "row_date", "directory_group", "breadcrumb",
        "member_targets",
    )
    found = False
    for prior in candidates:
        stamp = instant(prior.get("observed_at"))
        if not stamp or not anchor_at <= stamp < current or (
            prior.get("group") != manifest.get("group")
        ):
            continue
        if (
            not prior.get("subpool_directory") or prior.get("ambiguous_subpool_names")
            or prior.get("direction") != direction
            or any(prior.get(key) != manifest.get(key) for key in scope)
        ):
            return None
        if prior.get("complete") is not True:
            affected = [
                row for row in prior.get("members", ()) if row.get("name") == name
            ]
            partial_specs = _subpool_specs(affected, direction) or {}
            if affected and partial_specs.get(name) != spec:
                return None
            continue
        previous_specs = _subpool_specs(prior.get("members", ()), direction) or {}
        if previous_specs.get(name) != spec:
            return None
        if (
            stamp == anchor_at and instant(prior.get("page_timestamp")) == anchor_page
            and not prior.get("originals_missing")
            and (originals_valid is None or originals_valid(prior))
            and (
                floor_valid(prior) if floor_valid is not None
                else scan_after_close(prior, spec["identity"][0], None)
            )
        ):
            found = True
    return tuple(binding) if found else None


def leaf_matches_retained_anchor(leaf, manifest, binding):
    if binding is None:
        return False
    if (
        leaf.get("manifest_observed_at"), leaf.get("manifest_page_timestamp"),
    ) != binding:
        return False
    if leaf.get("subpool") not in manifest.get("retained_manifest_anchors", {}):
        return True
    anchor_at, anchor_page = map(instant, binding)
    at = instant(leaf.get("observed_at"))
    page = instant(leaf.get("page_timestamp"))
    return bool(at and page and at >= anchor_at and anchor_page <= page <= at)


def direct_subpool_binding(leaf, manifest, since=None):
    anchors = manifest.get("retained_manifest_anchors", {})
    name = leaf.get("subpool")
    if not isinstance(anchors, dict) or name not in anchors:
        return None
    direction = manifest.get("direction")
    specs = _subpool_specs(manifest.get("members", ()), direction) or {}
    spec = specs.get(name)
    if (
        spec is None or any(leaf.get(key) != manifest.get(key) for key in (
            "group", "version", "row_date", "directory_group", "breadcrumb",
            "member_targets",
        ))
        or leaf.get("subpool_identity") != spec["identity"]
        or leaf.get("target_signal") != spec["target_signal"]
        or leaf.get("proxy_mode") != spec["proxy_mode"]
    ):
        return None
    binding = (
        manifest.get("manifest_observed_at", manifest.get("observed_at")),
        manifest.get("manifest_page_timestamp", manifest.get("page_timestamp")),
    )
    anchor, page = map(instant, binding)
    epochs = (since, instant(manifest.get("direction_since")))
    if not anchor or not page or page > anchor or any(
        epoch is not None and epoch > anchor for epoch in epochs
    ):
        return None
    return binding if leaf_matches_retained_anchor(leaf, manifest, binding) else None


MEMBER_BUCKETS = ("members", "stale_members", "missing_date_proof_members")
MEMBER_SCOPE = ("market", "instrument_type", "instrument_id", "subpool")
MEMBER_CHANNEL_FIELDS = ("currency", "inverse_factor")
MEMBER_RISK_FLAGS = ("inverse_proxy", "leveraged")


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


def _calendar_families(calendar):
    return {
        cash_calendar_market(market) for key in (
            "withdrawn_markets", "conflicting_calendar_families",
        ) for market in calendar.get(key, ())
    }


def preserve_unverified_market_targets(record, verified_targets, invalidated=()):
    """Keep explicit market gaps distinct from markets the scan never mapped."""
    verified = {
        market: target for market, target in verified_targets.items()
        if cash_calendar_market(market) not in invalidated
    }
    verified_families = set(map(cash_calendar_market, verified))
    declared = record.get("reuse_member_targets", record.get("member_targets")) or {}
    unknown = {
        market for market, target in declared.items()
        if target is None and cash_calendar_market(market) not in verified_families
    }
    return verified | dict.fromkeys(unknown | set(invalidated))


def composite_scan_target_matches(scan_targets, declared_targets, missing_families):
    if scan_targets == declared_targets:
        return True
    if not missing_families:
        return False

    def unaffected(targets):
        return {
            market: target for market, target in (targets or {}).items()
            if cash_calendar_market(market) not in missing_families
        }

    remaining = unaffected(declared_targets)
    return bool(remaining) and unaffected(scan_targets) == remaining


def current_composite_scans(scans, targets, *, direction, missing=(), recovered=None):
    """A newer incompatible scope ends reuse of any older compatible scope."""
    compatible, latest_incompatible = [], None
    for scan in scans:
        if scan.get("direction", direction) != direction:
            continue
        at = instant(scan["observed_at"])
        if at is None:
            continue
        declared = scan.get("member_targets")
        if composite_scan_target_matches(declared, targets, missing) or (
            recovered and declared == recovered
        ):
            compatible.append((at, scan))
        elif latest_incompatible is None or at > latest_incompatible:
            latest_incompatible = at
    return [
        scan for at, scan in sorted(compatible, key=lambda reading: reading[0])
        if latest_incompatible is None or at > latest_incompatible
    ]


def market_calendar_target(targets, market, default=None):
    family = cash_calendar_market(market)
    dates = {
        valid_date(target)
        for name, target in targets.items()
        if cash_calendar_market(name) == family
    }
    return default if not dates else next(iter(dates)) if len(dates) == 1 else None


def _verified_archived_calendars(record, report_day):
    if not day(report_day):
        return {}
    observed = instant(record.get("observed_at"))
    basis = (date.fromisoformat(report_day) - timedelta(days=1)).isoformat()
    evidence = record.get("target_evidence", {})
    return {
        market: proof for market, proof in evidence.items()
        if isinstance(proof, dict) and proof.get("state") == "verified"
        and proof.get("report_date") == report_day and proof.get("basis_date") == basis
        and isinstance(proof.get("source"), str) and proof["source"].strip()
        and isinstance(sessions := proof.get("sessions", []), list)
        and all(valid_date(session) and session <= basis for session in sessions)
        and target_dates(report_day, {market: proof})[market] is not None
        and (
            "observed_at" not in proof
            or observed and (proof_at := instant(proof["observed_at"])) is not None
            and proof_at <= observed
        )
    }


def valid_market_calendar(market, target, proof, report_day, observed):
    if target is None or report_day is None:
        return False
    record = {
        "observed_at": observed.isoformat() if observed else None,
        "target_evidence": {market: proof},
    }
    return bool(_verified_archived_calendars(record, report_day)) and (
        target_dates(report_day, {market: proof})[market] == target
    )


def close_market_proofs(proofs, market):
    if not isinstance(proofs, dict) or market is None:
        return {}
    family = cash_calendar_market(market)
    return {
        label: proof for label, proof in proofs.items()
        if cash_calendar_market(label) == family
    }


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


def latest_close_floor(
    pairs, group, report_day, observed, proofs, prior_proofs=None, *,
    proof_times=None, invalidated=(),
):
    floors = []
    for market, target in pairs:
        if cash_calendar_market(market) in invalidated or not valid_date(target):
            continue
        matching = close_market_proofs(proofs, market)
        proof = close_floor_proof(
            matching or prior_proofs, market, target, report_day, observed,
            proof_times=proof_times if matching else None,
        )
        if floor := market_component_floor(market, target, group=group, proof=proof):
            floors.append(floor)
    return max(floors, default=None)


def subpool_close_pairs(candidate, facts):
    market, row_date = candidate.get("market"), candidate["row_date"]
    pairs = set() if market is None else {(market, row_date)}
    targets = candidate.get("member_targets")
    for (market, _, _), fact in facts.items():
        expected = market_calendar_target(targets or {}, market, row_date)
        if when := fact.get("data_date") or expected:
            pairs.add((market, when))
    return [list(pair) for pair in sorted(pairs)]


def scan_meets_close_floor(scan, market, report_day, proofs, proof_times, *,
                          invalidated=()):
    if scan.get("calendar_pending") or cash_calendar_market(market) in invalidated:
        return False
    page = scan.get("page")
    if scan.get("subpool_directory") or page == "subpool_components" or (
        page == "class_components" and class_page_requires_member_detail(scan)
    ):
        pairs = subpool_close_pairs(scan | {"market": market}, {
            tuple(row.get(field) for field in MEMBER_SCOPE[:3]): row
            for row in scan.get("members", ()) if row.get("market")
        })
    else:
        pairs = (
            [(market, scan["row_date"])] if market is not None
            else [(row.get("market"), row.get("data_date"))
                  for row in scan.get("members", ())]
        )
    floor = latest_close_floor(
        pairs, scan["group"], report_day, instant(scan["observed_at"]),
        proofs, prior_proofs=scan.get("target_evidence"), proof_times=proof_times,
        invalidated=invalidated,
    )
    stamp = instant(scan.get("page_timestamp"))
    return floor is None or (stamp is not None and stamp >= floor)


def without_calendar_families(values, families):
    return {market: value for market, value in values.items()
            if cash_calendar_market(market) not in families}


def merge_calendar_families(values, updates, withdrawn):
    replaced = withdrawn | set(map(cash_calendar_market, updates))
    return without_calendar_families(values, replaced) | without_calendar_families(
        updates, withdrawn,
    )


def invalidated_calendar_families(board):
    board = board or {}
    return set(board.get("withdrawn_calendar_families", ())) | set(
        board.get("conflicting_calendar_families", ())
    )


def member_calendar_update(board, updates):
    if not board:
        return None
    targets = dict(board.get("calendar_targets", {})) if updates else {}
    invalidated = (
        invalidated_calendar_families(board) if updates
        else board.get("missing_calendar_families", ())
    )
    targets.update(dict.fromkeys(invalidated))
    proofs = board.get("calendar_proofs", {}) if updates else {}
    return (targets, proofs) if targets else None


def projected_member_calendars(market, targets, proofs, calendar_update):
    if not calendar_update:
        return None
    update_targets, update_proofs = calendar_update
    families = set(map(cash_calendar_market, update_targets))
    if market is not None and cash_calendar_market(market) not in families:
        return None
    return (
        without_calendar_families(targets or {}, families) | update_targets,
        without_calendar_families(proofs or {}, families) | update_proofs,
    )


def project_collection_calendars(boards, report_day, calendar_updates=(), *,
                                 unavailable=()):
    # Calendar proof follows observation order independently of the visual roster.
    calendar_boards = [
        record for record in boards if "member_targets" in record
    ]
    calendar_context = {}
    latest_calendar = next(
        (record for record in reversed(calendar_boards)
         if id(record) not in unavailable),
        None,
    )
    board_calendar_ids = {id(record) for record in calendar_boards}
    board_targets = {}
    restored_by_latest_board = False
    calendar_reads = sorted(
        [*calendar_boards, *calendar_updates],
        key=lambda record: instant(record["observed_at"]),
    )
    if calendar_reads:
        proofs, proof_times, targets, withdrawn_families = {}, {}, {}, set()
        conflicting_families, missing_families = set(), set()
        for record in calendar_reads:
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
            missing = set()
            if id(record) in unavailable:
                # An unreadable revision can invalidate a calendar, never prove one.
                missing = set(map(cash_calendar_market, record["member_targets"]))
                withdrawn.update(missing)
                updates = {}
            revoked = withdrawn | conflicting
            updated_families = set(map(cash_calendar_market, updates))
            if record is latest_calendar:
                restored_by_latest_board = bool(updated_families & missing_families)
            missing_families.difference_update(updated_families | revoked)
            missing_families.update(missing)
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
            if id(record) in board_calendar_ids:
                board_targets = merge_calendar_families(
                    board_targets, new_targets, revoked,
                )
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
        if missing_families:
            calendar_context["missing_calendar_families"] = sorted(missing_families)
    if latest_calendar is not None:
        declared = latest_calendar["member_targets"]
        declared_families = set(map(cash_calendar_market, declared))
        if restored_by_latest_board:
            calendar_context["recovered_calendar_targets"] = (
                without_calendar_families(board_targets, declared_families) | declared
            )

    return calendar_context, latest_calendar


def strict_member_targets_for(row_date, member_targets):
    if not member_targets:
        return False
    return set(member_targets) != {"BOARD"} or member_targets["BOARD"] != row_date


def allows_unmapped_parent_match(record, row_date, member_targets):
    lagging = record.get("lagging_composite")
    if isinstance(lagging, bool):
        return not lagging
    return record.get("market") is not None or not any(
        (target := valid_date(value)) is not None and target > row_date
        for value in (member_targets or {}).values()
    )


UNMAPPED_MEMBER_TARGET = object()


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
    expected = market_calendar_target(member_targets or {}, market, default)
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
    if data_date is None and not (directory or subpool) and (
        cash_calendar_market(market) == "CRYPTO" and calendar
        and calendar.get("kind") == "continuous"
    ):
        # The verified continuous crypto day closes at Taipei midnight.
        floor = (
            datetime.fromisoformat(expected).replace(tzinfo=ZoneInfo("Asia/Taipei"))
            + timedelta(days=1)
        )
    if page_stamp is not None and floor is not None and page_stamp < floor:
        return None, {}
    if data_date is None and not directory:
        if floor is None:
            return None, {}
        date_fields["date_verified_by"] = "page_close_floor"
    return "members", date_fields


def _matching_corrections(rows, changes):
    corrections = {}
    for change in changes:
        if not change.get("instrument_id"):
            raise ValueError("missing member correction identity")
        matches = [
            i for i, row in enumerate(rows) if all(
                key not in change or change[key] == row.get(key) for key in MEMBER_SCOPE
            )
        ]
        if len(matches) != 1 or (
            matches[0] in corrections and corrections[matches[0]] != change
        ):
            raise ValueError("ambiguous or unknown member correction identity")
        corrections[matches[0]] = change
    return corrections


def class_page_requires_member_detail(record):
    rows = record.get("members")
    return (
        (record.get("subpool_directory") is False and "section_groups" in record)
        or any(key in record for key in DIRECTORY_SCOPE_FIELDS)
        or any(
            isinstance(row, dict) and row.get("removed") is False
            and row.get("data_date") is None
            for row in (rows if isinstance(rows, list) else ())
        )
    )


def is_option_series_wrapper(row):
    return (
        row.get("instrument_type") == "option_series"
        or row.get("requires_series_drilldown") is True
    )


def project_archived_series_calendars(scan, report_day, calendar_update):
    """Classify archived wrapper dates with the same cutoff calendar as export."""
    if scan.get("subpool_directory"):
        return scan
    projected = projected_member_calendars(
        scan.get("market"),
        scan.get("reuse_member_targets", scan.get("member_targets")),
        scan.get("target_evidence"), calendar_update,
    )
    if projected is None or not any(
        is_option_series_wrapper(row) for row in scan.get("members", ())
    ):
        return scan
    targets, proofs = projected
    row_date = valid_date(scan.get("row_date"))
    page, observed = (
        instant(scan.get("page_timestamp")), instant(scan.get("observed_at")),
    )
    if not row_date or not page or not observed:
        return scan | {"calendar_pending": True}
    members = []
    for row in scan["members"]:
        if not is_option_series_wrapper(row):
            members.append(row)
            continue
        data_date = valid_date(row.get("data_date"))
        if not data_date or data_date > min(page.date(), observed.date()).isoformat():
            return scan | {"calendar_pending": True}
        bucket, _ = resolve_member_date_status(
            scan, row.get("market"), data_date, row_date, member_targets=targets,
            page_stamp=page, calendar_proofs=proofs, report_day=report_day,
            observed=observed,
            allow_unmapped_parent_match=(
                (not scan.get("reuse_recomputed") or scan.get("market") is None)
                and allows_unmapped_parent_match(scan, row_date, targets)
            ),
            has_detail_source=(
                row.get("removed") or row.get("withdrawn") is True
                or bool(isinstance(row.get("detail_source"), str)
                        and row["detail_source"].strip())
            ),
        )
        if bucket is None:
            return scan | {"calendar_pending": True}
        if bucket == "members":
            members.append(row)
    return scan | {"members": members, "effective_member_targets": targets}


def recomputed_member_capture(scan, changes, observed_at, calendar):
    capture = {
        key: value for key, value in scan.items()
        if key not in (*MEMBER_BUCKETS, "effective_member_targets")
    }
    rows = [
        changes.get(tuple(row[field] for field in MEMBER_SCOPE[:3]), row)
        for bucket in MEMBER_BUCKETS for row in scan.get(bucket, ())
    ]
    return capture | {
        "members": rows, "observed_at": observed_at, "originals_on_disk": True,
        "reuse_recomputed": True,
        "reuse_member_targets": preserve_unverified_market_targets(
            scan, calendar.get("targets", {}), _calendar_families(calendar),
        ),
    }


def recompute_local_member_changes(evidence_day_dir, rows, changes, *,
                                   direction, row_date, calendar_context=None,
                                   wrapper_details_required=True):
    """Reconcile exact member identities inside retained subpools."""
    calendar = calendar_context or {}
    corrections = _matching_corrections(rows, changes)
    invalidated = _calendar_families(calendar)
    result = {
        "members": [], "hits": [], "pending_details": [], "missing_originals": [],
        "updated_rows": [], "pending_detail_keys": [], "pending_detail_rows": [],
        "missing_date_proof_members": [], "pending_source_only_keys": [],
    }
    for index, old in enumerate(rows):
        member = old.get("instrument_id")
        change = corrections.get(index, {})
        row = old | change
        if change:
            result["updated_rows"].append(row)
        wrapper = is_option_series_wrapper(row)
        broken = {
            field: ref for field in ("source", "detail_source")
            if (wrapper or field in change)
            and (
                (ref := row.get(field)) is not None
                or field == "source" and field in change
            )
            and _original_status(evidence_day_dir, ref) != "valid"
        }
        if broken:
            key = tuple(row.get(field) for field in MEMBER_SCOPE)
            result["pending_details"].append(member)
            result["pending_detail_keys"].append(key)
            if "source" in broken and row.get("data_date") == old.get("data_date"):
                result["pending_source_only_keys"].append(key)
            result["pending_detail_rows"].append(row)
            result["missing_originals"].extend(
                ref for ref in broken.values() if isinstance(ref, str)
            )
            continue
        if row.get("removed") or row.get("withdrawn"):
            continue
        result["members"].append(row)
        market = row.get("market")
        target = market_calendar_target(calendar.get("targets", {}), market)
        if (
            target is None
            and old.get("date_verified_by") == "parent_row_date_unmapped_calendar"
            and old.get("data_date") == row_date
            and market_calendar_target(calendar.get("targets", {}), market, row_date)
            == row_date
        ):
            target = row_date
        if not target or cash_calendar_market(market) in invalidated:
            result["missing_date_proof_members"].append(row | {
                "status": "missing_date_proof", "applicable": False,
            })
            continue
        effective = "long" if row.get("proxy_mode") == "inverse_long" else direction
        if (
            not day(target)
            or row.get("data_date") not in (None, target)
            or row.get("status") == "conflicting_identity"
            or not parse_row_signals(row)[0]
            or not opening_signal_with_strength(row, effective)
        ):
            continue
        if wrapper and not wrapper_details_required:
            continue
        detail = row.get("detail_source")
        checked = _original_status(evidence_day_dir, detail)
        old_date = old.get("data_date")
        if (
            checked == "valid" and row.get("data_date") == target
            and (old_date == target or "detail_source" in change)
        ):
            result["hits"].append(row)
        else:
            result["pending_details"].append(member)
            result["pending_detail_keys"].append(
                tuple(row.get(key) for key in MEMBER_SCOPE),
            )
            result["pending_detail_rows"].append(row)
            if isinstance(detail, str):
                result["missing_originals"].append(detail)
    return result


def _verify_manifest_originals(day_dir, manifest):
    manifest_proofs = [manifest]
    manifest_rows = [row for key in MEMBER_BUCKETS for row in manifest.get(key, ())]
    if manifest.get("subpool_directory") or any(
        row.get("instrument_type") == "option_series"
        or row.get("requires_series_drilldown") for row in manifest_rows
    ):
        manifest_proofs.extend(
            row for row in manifest_rows
            if any(row.get(field) is not None for field in ORIGINAL_FIELDS)
        )
    return verify_original_files(day_dir, manifest_proofs)


def _reuse_series_leaves(
    day_dir, manifest, effective, pool, result, direction, calendar, since,
):
    from .paper_visual_revision import (
        confirmed_children,
        counted_scan,
        required_children,
        series_manifest_anchor,
    )

    required = required_children(effective, direction, "series")
    previous = required_children(manifest, direction, "series")
    if not required and not previous:
        return {}
    candidates = pool.get("member_observations", ())
    selected = {}
    pending = result.setdefault("pending_series", [])
    anchors = {}
    result["series_identities"] = required
    result["series_anchors"] = anchors

    def originals_valid(prior):
        check = _verify_manifest_originals(day_dir, prior)
        result["missing_originals"].extend(check["missing"] + check["invalid"])
        return not check["affected"]

    for name, identity in required.items():
        binding = series_manifest_anchor(
            manifest, candidates, name, direction, originals_valid=originals_valid,
        ) if previous.get(name) == identity else None
        if binding is None or (since is not None and instant(binding[0]) < since):
            pending.append(name)
            if previous.get(name) == identity:
                result["series_anchor_invalid"] = True
            continue
        anchors[name] = list(binding)
        child_manifest = manifest | {"members": [
            row for row in manifest["members"]
            if [row.get(key) for key in MEMBER_SCOPE[:3]] == identity
        ]}
        readings = [
            leaf for leaf in pool.get("series_observations", ())
            if leaf.get("series") == name and leaf.get("series_identity") == identity
            and series_leaf_scope_matches(leaf, manifest)
        ]
        leaf = (confirmed_children(
            child_manifest, direction, readings, prior_manifests=candidates,
        ) or {}).get(name)
        if (
            leaf is None or not scan_after_close(leaf, identity[0], calendar)
            or not counted_scan(
                leaf, group_field="expiry_groups", member_field="expiry_group",
            )
        ):
            pending.append(name)
            continue
        proofs = [leaf, *({"source": ref} for ref in capture_original_refs(leaf))]
        check = verify_original_files(day_dir, proofs)
        if check["affected"]:
            pending.append(name)
            result["missing_originals"].extend(check["missing"] + check["invalid"])
        else:
            selected[name] = leaf
    result["reused_series"] = list(selected)
    unique = {tuple(anchor) for anchor in anchors.values()}
    if required and anchors.keys() == required.keys() and len(unique) == 1:
        [(observed_at, page_timestamp)] = unique
        originals = [
            reading for reading in candidates
            if reading.get("observed_at") == observed_at
            and reading.get("complete") is True
            and series_leaf_scope_matches(reading, manifest)
        ]
        if originals and all(
            reading.get("page_timestamp") == page_timestamp
            and required_children(reading, direction, "series") == required
            for reading in originals
        ):
            result["series_directory_anchor"] = [observed_at, page_timestamp]
    return selected


def build_same_edition_reuse_plan(
    evidence_day_dir: Path, current_board_row: dict, current_manifest: dict | None,
    pool: dict, *, calendar_context: dict | None = None, project_correction=None,
) -> dict:
    result = {
        "action": "full_scan", "reused_subpools": [], "pending_subpools": [],
        "reused_members": [], "pending_details": [], "missing_originals": [],
        "recomputed_result": None,
    }
    name = current_board_row.get("name")
    row_date = current_board_row.get("row_date")
    direction = _direction(current_board_row)
    version = current_board_row.get("version_key")
    if version is None and current_board_row.get("version"):
        version = ["class", current_board_row["version"]]
    if not name or not version or not day(row_date) or direction is None:
        return result
    calendar = calendar_context or {}
    market = current_board_row.get("market")
    target = market_calendar_target(calendar.get("targets", {}), market, row_date)
    if (
        cash_calendar_market(market) in _calendar_families(calendar)
        or target != row_date
    ):
        return result
    observations = [
        record for record in pool.get("member_observations", ())
        if record.get("group") == name
    ]
    if market is None and "member_targets" in current_board_row:
        current = [
            scan for scan in observations
            if scan.get("version") == version and scan.get("row_date") == row_date
        ]
        observations = current_composite_scans(
            current, current_board_row["member_targets"], direction=direction,
            missing=calendar.get("missing_calendar_families", ()),
            recovered=current_board_row.get("recovered_member_targets"),
        )
    if not observations:
        return result
    prior = observations[-1]
    since = instant(current_board_row.get("direction_since"))
    observed = instant(prior.get("observed_at"))
    if (
        not prior.get("complete") or prior.get("version") != version
        or prior.get("row_date") != row_date or prior.get("ambiguous_subpool_names")
        or prior.get("direction", direction) != direction
        or cash_calendar_market(prior.get("market", market))
        != cash_calendar_market(market)
        or (since is not None and (observed is None or observed < since))
        or not scan_after_close(prior, market, calendar)
    ):
        return result
    manifest = prior | (current_manifest or {})
    directory_fields = ("directory_group", "breadcrumb")
    if any(manifest.get(key) != prior.get(key) for key in directory_fields):
        return result
    original_check = _verify_manifest_originals(evidence_day_dir, prior)
    if original_check["affected"]:
        result["missing_originals"] = (
            original_check["missing"] + original_check["invalid"]
        )
        return result
    result["verified_manifest"] = prior
    result["verified_subpools"] = {}
    series_leaves = {}
    if prior.get("subpool_directory"):
        prior_specs = _subpool_specs(prior.get("members", []), direction)
        specs = _subpool_specs(
            manifest.get("members", prior.get("members", [])), direction,
        )
        if prior_specs is None or specs is None:
            return result
        rows = _reuse_subpool_rows(
            evidence_day_dir, prior, specs, prior_specs, pool, result,
            since=since, calendar=calendar, direction=direction,
        )
        result["subpool_specs"] = specs
        changed = specs != prior_specs
        result["directory_changed"] = changed
    else:
        rows = [row for bucket in MEMBER_BUCKETS for row in prior.get(bucket, ())]
        changed = False
    missing_rows = []
    for row in rows:
        check = verify_original_files(evidence_day_dir, [{
            key: value for key, value in row.items() if key != "detail_source"
        }])
        result["missing_originals"].extend(check["missing"] + check["invalid"])
        if check["affected"]:
            missing_rows.append(row)
    corrections = manifest.get("member_changes", ())
    report_day = evidence_day_dir.name
    original_calendars = _verified_archived_calendars(prior, report_day)
    proof_targets = (
        target_dates(report_day, original_calendars) if original_calendars else {}
    )
    effective_targets = preserve_unverified_market_targets(
        prior, calendar.get("targets", {}), _calendar_families(calendar),
    )
    explicit_families = set(map(cash_calendar_market, effective_targets))
    effective_targets.update({
        market: target for market, target in proof_targets.items()
        if cash_calendar_market(market) not in explicit_families
    })
    recomputed = recompute_local_member_changes(
        evidence_day_dir, rows, corrections, direction=direction,
        row_date=row_date, calendar_context=calendar | {"targets": effective_targets},
        wrapper_details_required=class_page_requires_member_detail(prior),
    )
    for row in missing_rows:
        identity = tuple(row.get(key) for key in MEMBER_SCOPE)
        if identity not in recomputed["pending_detail_keys"]:
            recomputed["pending_detail_keys"].append(identity)
            recomputed["pending_detail_rows"].append(row)
            recomputed["pending_details"].append(row["instrument_id"])
    pending_identities = set(recomputed["pending_detail_keys"])
    if not prior.get("subpool_directory"):
        effective = prior
        changes = {
            tuple(row.get(key) for key in MEMBER_SCOPE[:3]): row
            for row in recomputed["updated_rows"]
            if tuple(row.get(key) for key in MEMBER_SCOPE) not in pending_identities
        }
        has_series = any(
            is_option_series_wrapper(row)
            for row in (*rows, *changes.values(),
                        *prior.get("missing_date_proof_members", ()))
        )
        if has_series and (changes or calendar.get("recompute")):
            if project_correction is None:
                return result
            capture, effective = project_correction(prior, changes)
            if effective.get("calendar_pending"):
                return result
            if changes:
                result["recomputed_member_capture"] = capture
            else:
                result["verified_manifest"] = effective
            recomputed["missing_date_proof_members"] = effective.get(
                "missing_date_proof_members", [],
            )
        series_leaves = _reuse_series_leaves(
            evidence_day_dir, prior, effective, pool, result,
            direction, calendar, since,
        )
        if result.get("series_identities"):
            result["verified_series"] = series_leaves
    recomputed["hits"] = [
        row for row in recomputed["hits"]
        if tuple(row.get(key) for key in MEMBER_SCOPE) not in pending_identities
    ]
    result["pending_details"].extend(recomputed["pending_details"])
    result["missing_originals"].extend(recomputed["missing_originals"])
    result["missing_originals"] = list(dict.fromkeys(result["missing_originals"]))
    result["recomputed_result"] = recomputed
    pending = set(result["pending_details"])
    result["reused_members"] = [
        row["instrument_id"] for row in recomputed["members"]
        if row["instrument_id"] not in pending
    ] + [
        row["instrument_id"]
        for leaf in series_leaves.values() for bucket in MEMBER_BUCKETS
        for row in leaf.get(bucket, ())
    ]
    if result.get("series_anchor_invalid"):
        result["action"] = "full_scan"
    elif result["pending_subpools"] or result["pending_details"]:
        result["action"] = "partial_refetch"
    elif result.get("pending_series"):
        result["action"] = "partial_series"
    elif changed or corrections or calendar.get("recompute", bool(calendar)):
        result["action"] = "recompute_only"
    else:
        result["action"] = "reuse_complete"
    return result


def scan_after_close(scan, default_market, calendar):
    if scan.get("calendar_pending"):
        return False
    if calendar is None:
        observed = instant(scan.get("observed_at"))
        local = observed.astimezone(ZoneInfo("Asia/Taipei")) if observed else None
        report_day = (
            (local.date() + timedelta(days=int(local.hour >= 16))).isoformat()
            if local else None
        )
        proofs = _verified_archived_calendars(scan, report_day)
        calendar = {
            "proofs": proofs,
            "targets": target_dates(report_day, proofs) if proofs else {},
        }
    market = scan.get("market") or default_market
    family = cash_calendar_market(market)
    if family in _calendar_families(calendar):
        return False
    when = scan.get("row_date")
    if not day(when):
        return False
    targets = calendar.get("targets", {})
    proofs = [
        value for key, value in calendar.get("proofs", {}).items()
        if cash_calendar_market(key) == family and targets.get(key, when) == when
    ]
    floors = [
        floor for proof in proofs or [None]
        if (floor := market_component_floor(
            market, when, group=scan.get("group"), proof=proof,
        )) is not None
    ]
    floor = max(floors, default=None)
    page = instant(scan.get("page_timestamp"))
    return floor is None or (page is not None and page >= floor)


def _reuse_subpool_rows(day_dir, prior, specs, prior_specs, pool, result, *,
                       since, calendar, direction):
    def originals_valid(manifest):
        check = _verify_manifest_originals(day_dir, manifest)
        result["missing_originals"].extend(check["missing"] + check["invalid"])
        return not check["affected"]

    rows = []
    for name, spec in specs.items():
        eligible = [
            leaf for leaf in pool.get("subpool_observations", ())
            if leaf.get("subpool") == name and leaf.get("group") == prior["group"]
            and leaf.get("version") == prior["version"]
            and leaf.get("row_date") == prior["row_date"]
            and all(leaf.get(key) == prior.get(key) for key in (
                "directory_group", "breadcrumb", "member_targets",
            ))
            and leaf.get("subpool_identity") == spec["identity"]
            and leaf.get("target_signal") == spec["target_signal"]
            and leaf.get("proxy_mode") == spec["proxy_mode"]
        ] if spec == prior_specs.get(name) else []
        readings = [
            leaf for leaf in eligible if direct_subpool_binding(leaf, prior, since)
        ]
        if not readings and spec == prior_specs.get(name):
            binding = retained_subpool_anchor(
                prior, pool.get("member_observations", ()), name, direction,
                since=since, floor_valid=lambda scan: scan_after_close(
                    scan, spec["identity"][0], calendar,
                ),
                originals_valid=originals_valid,
            )
            readings = [
                leaf for leaf in eligible if leaf_matches_retained_anchor(
                    leaf, prior, binding,
                )
            ]
        if not readings or not readings[-1].get("complete"):
            result["pending_subpools"].append(name)
            continue
        leaf = readings[-1]
        if not scan_after_close(leaf, spec["identity"][0], calendar):
            result["pending_subpools"].append(name)
            continue
        check = verify_original_files(day_dir, [leaf])
        if check["affected"]:
            result["pending_subpools"].append(name)
            result["missing_originals"].extend(check["missing"] + check["invalid"])
            continue
        result["reused_subpools"].append(name)
        result["verified_subpools"][name] = leaf
        rows.extend(
            row | {"subpool": name, "proxy_mode": spec["proxy_mode"]}
            for bucket in MEMBER_BUCKETS for row in leaf.get(bucket, ())
        )
    return rows
