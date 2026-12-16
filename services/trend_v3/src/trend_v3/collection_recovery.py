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

from .paper_authority import private_bytes, require_private_dir
from .paper_evidence import (
    SIGNALS,
    day,
    opening_signal_with_strength,
    parent_temperature_direction_ok,
    strength_meets_direction,
)

POOL_KINDS = (
    "board_observations", "member_observations", "series_observations",
    "subpool_observations",
)
POOL_METADATA = ("reuse_summary", "collection_metrics")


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
    end = datetime.fromisoformat(f"{day}T16:00:00").replace(
        tzinfo=ZoneInfo("Asia/Taipei"),
    )
    start = end - timedelta(days=1)
    pool = {
        "schema_version": 1, "report_date": day,
        **{kind: [] for kind in POOL_KINDS},
    }
    records = []
    for entry in path.glob("*.json"):
        if entry.name.startswith(".tmp"):
            continue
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
        records.append((observed, entry.name, kind, record))
    for _, _, kind, record in sorted(records):
        if kind in POOL_KINDS:
            pool[kind].append(record)
        else:
            pool[kind] = record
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
    relative = Path(value)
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
            if list(previous.values())[-size:] == list(current.values())[:size]:
                return None
            return "overlap_conflict"
    return "missing_overlap"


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
    for field in ("section_group", "expiry_group"):
        if not any(field + "s" in page for page in pages):
            continue
        groups = _consistent_value(pages, field + "s")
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
        counts = Counter(row.get(field) for row in rows)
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


class PageCheckpointStore:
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
        path = self._prepare_scope(scope_key) / f"page-{index:04}.json"
        try:
            _atomic_json(path, page, immutable=True)
        except FileExistsError:
            if json.loads(_read_regular(path)) != page:
                raise ValueError(f"conflicting immutable checkpoint: {path.name}")
        return path

    def load_checkpoint(self, scope_key):
        directory = self._scope_dir(scope_key)
        if any(path.is_symlink() for path in (
            self.day_dir, directory.parent, directory,
        )):
            raise ValueError("unsafe checkpoint directory")
        try:
            metadata = json.loads(_read_regular(directory / "meta.json"))
        except FileNotFoundError:
            metadata = {}
        except (OSError, ValueError):
            metadata = None
        pages, gaps, merged = [], [], {}
        previous = {}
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
            problem = self._page_problem(page, previous, merged)
            if problem is not None:
                gaps.append({"page_index": index, **problem})
                break
            previous = {
                _row_identity(row): row for row in page.get("rows", page.get("members"))
            }
            merged.update(previous)
            pages.append(page)
        rows = list(merged.values())
        tail_evidence = pages[-1].get("tail_evidence") if pages else None
        tail_seen = bool(pages and pages[-1].get("tail_seen") is True)
        if not gaps:
            if not tail_seen:
                gaps.append({"reason": "missing_tail"})
            elif not _counts_match(pages, rows):
                gaps.append({"reason": "count_mismatch"})
        if not isinstance(metadata, dict):
            gaps.append({"reason": "invalid_checkpoint_metadata"})
        elif metadata.get("gap"):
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
        }

    def _page_problem(self, page, previous, merged):
        if page["page_index"] == 0 and page.get("head_seen") is not True:
            return {"reason": "missing_head"}
        try:
            observed = _pool_timestamp(page)
            updated = datetime.fromisoformat(page.get("page_timestamp"))
        except (TypeError, ValueError):
            return {"reason": "invalid_page_clock"}
        if updated.utcoffset() is None or updated > observed:
            return {"reason": "invalid_page_clock"}
        fields = ["source"]
        if page.get("tail_seen") is True:
            fields.append("tail_evidence")
        for field in fields:
            path = page.get(field)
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
            if identity in current and current[identity] != row:
                return {"reason": "duplicate_identity_conflict"}
            current[identity] = row
        if page["page_index"] > 0:
            if problem := _overlap_problem(previous, current):
                return {"reason": problem}
        if any(merged[key] != current[key] for key in merged.keys() & current.keys()):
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
        _atomic_json(path / "meta.json", {"status": "finalized"})
        return self.load_checkpoint(scope_key)

    def mark_skipped_gap(self, scope_key, gap):
        path = self._prepare_scope(scope_key)
        _atomic_json(path / "meta.json", {"status": "skipped_with_gap", "gap": gap})
        return self.load_checkpoint(scope_key)


HARD_STOPS = {
    "login_security", "security_challenge", "ambiguous_window_ownership",
}
TIMEOUTS = {"scroll_unresponsive", "step_timeout", "no_progress"}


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
                    try:
                        self.store.append_page(scope, reading)
                    except ValueError:
                        return {**checkpoint, "status": "gap", "gaps": [
                            *checkpoint["gaps"], {"reason": "conflicting_page"},
                        ]}
                    observed_at = self.clock.monotonic()
                    metrics.record(
                        "capture", observed_at, scope=scope,
                        source=reading.get("source"),
                        duration=observed_at - started_at,
                    )
                    checkpoint = self.store.load_checkpoint(scope)
                    if checkpoint["last_verified_page"] != expected:
                        return {**checkpoint, "status": "gap"}
                    anchor = self.store.resume_anchor(scope)
                    progress_at = observed_at
                    if reading.get("tail_seen"):
                        checkpoint = self.store.finalize_checkpoint(scope)
                        status = "complete" if checkpoint["complete"] else "gap"
                        return {**checkpoint, "status": status}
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


def verify_original_files(evidence_day_dir: Path, records: list[dict]) -> dict:
    result = {"valid": [], "missing": [], "invalid": [], "affected": []}
    checked = {}
    for record in records:
        paths = [
            record[field] for field in (
                "source", "page_evidence", "head_evidence", "tail_evidence",
                "detail_source", "removed_evidence", "non_instrument_evidence",
                "reconciliation_evidence",
            ) if record.get(field) is not None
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
    if row.get("indicator") == "flashing_yellow":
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
            specs[name] = {
                "identity": [row.get("market"), kind, name],
                "target_signal": SIGNALS[target][2],
                "proxy_mode": "inverse_long" if inverse else "direct",
            }
    return specs


def recompute_local_member_changes(evidence_day_dir, rows, changes, *,
                                   direction, row_date, calendar_context=None):
    """Reconcile exact member identities inside retained subpools."""
    calendar = calendar_context or {}
    corrections = {}
    for change in changes:
        key = (change.get("subpool"), change.get("instrument_id"))
        if not key[1] or (key in corrections and corrections[key] != change):
            raise ValueError("conflicting or missing member correction identity")
        corrections[key] = change
    result = {
        "members": [], "hits": [], "pending_details": [], "missing_originals": [],
    }
    for old in rows:
        subpool, member = old.get("subpool"), old.get("instrument_id")
        exact = (subpool, member)
        key = exact if exact in corrections else (None, member)
        change = corrections.get(key)
        if change and any(
            field in change and change[field] != old.get(field)
            for field in ("market", "instrument_type")
        ):
            raise ValueError("member correction changes instrument identity")
        row = old | (change or {})
        row["subpool"] = subpool
        if row.get("removed") or row.get("withdrawn"):
            continue
        result["members"].append(row)
        market = row.get("market")
        targets = calendar.get("targets", {})
        if (
            market in calendar.get("withdrawn_markets", ())
            or market in calendar.get("conflicting_calendar_families", ())
            or (targets and market not in targets and not row.get("detail_source"))
        ):
            continue
        target = targets.get(market, row_date)
        effective = "long" if row.get("proxy_mode") == "inverse_long" else direction
        if (
            not day(target) or (row.get("data_date") or target) != target
            or not opening_signal_with_strength(row, effective)
        ):
            continue
        detail = row.get("detail_source")
        checked = _original_status(evidence_day_dir, detail)
        if checked == "valid":
            result["hits"].append(row)
        else:
            result["pending_details"].append(member)
            if isinstance(detail, str):
                result["missing_originals"].append(detail)
    return result


def build_same_edition_reuse_plan(
    evidence_day_dir: Path, current_board_row: dict, current_manifest: dict | None,
    pool: dict, *, calendar_context: dict | None = None,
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
    if (
        market in calendar.get("withdrawn_markets", ())
        or market in calendar.get("conflicting_calendar_families", ())
        or calendar.get("targets", {}).get(market, row_date) != row_date
    ):
        return result
    observations = [
        record for record in pool.get("member_observations", ())
        if record.get("group") == name
    ]
    if not observations:
        return result
    prior = observations[-1]
    if (
        not prior.get("complete") or prior.get("version") != version
        or prior.get("row_date") != row_date or prior.get("ambiguous_subpool_names")
        or prior.get("direction", direction) != direction
        or prior.get("observed_at", "") < current_board_row.get("direction_since", "")
    ):
        return result
    manifest = current_manifest if current_manifest is not None else prior
    directory_fields = ("directory_group", "breadcrumb")
    if any(manifest.get(key) != prior.get(key) for key in directory_fields):
        return result
    original_check = verify_original_files(evidence_day_dir, [prior])
    if original_check["affected"]:
        result["missing_originals"] = (
            original_check["missing"] + original_check["invalid"]
        )
        return result
    if prior.get("subpool_directory"):
        prior_specs = _subpool_specs(prior.get("members", []), direction)
        specs = _subpool_specs(manifest.get("members", []), direction)
        if prior_specs is None or specs is None:
            return result
        rows = _reuse_subpool_rows(
            evidence_day_dir, prior, specs, prior_specs, pool, result,
        )
        changed = specs != prior_specs
    else:
        rows = prior.get("members", [])
        changed = False
    available = []
    for row in rows:
        check = verify_original_files(evidence_day_dir, [{
            key: value for key, value in row.items() if key != "detail_source"
        }])
        result["missing_originals"].extend(check["missing"] + check["invalid"])
        if check["affected"]:
            result["pending_details"].append(row["instrument_id"])
        else:
            available.append(row)
    corrections = manifest.get("member_changes", ())
    recomputed = recompute_local_member_changes(
        evidence_day_dir, available, corrections, direction=direction,
        row_date=row_date, calendar_context=calendar,
    )
    result["pending_details"].extend(recomputed["pending_details"])
    result["missing_originals"].extend(recomputed["missing_originals"])
    result["missing_originals"] = list(dict.fromkeys(result["missing_originals"]))
    result["recomputed_result"] = recomputed
    pending = set(result["pending_details"])
    result["reused_members"] = [
        row["instrument_id"] for row in recomputed["members"]
        if row["instrument_id"] not in pending
    ]
    if result["pending_subpools"] or result["pending_details"]:
        result["action"] = "partial_refetch"
    elif changed or corrections or calendar:
        result["action"] = "recompute_only"
    else:
        result["action"] = "reuse_complete"
    return result


def _reuse_subpool_rows(day_dir, prior, specs, prior_specs, pool, result):
    rows = []
    for name, spec in specs.items():
        readings = [
            leaf for leaf in pool.get("subpool_observations", ())
            if leaf.get("subpool") == name and leaf.get("group") == prior["group"]
            and leaf.get("version") == prior["version"]
            and leaf.get("row_date") == prior["row_date"]
            and leaf.get("manifest_observed_at") == prior.get(
                "manifest_observed_at", prior.get("observed_at"),
            ) and leaf.get("subpool_identity") == spec["identity"]
            and leaf.get("target_signal") == spec["target_signal"]
            and leaf.get("proxy_mode") == spec["proxy_mode"]
        ] if spec == prior_specs.get(name) else []
        if not readings or not readings[-1].get("complete"):
            result["pending_subpools"].append(name)
            continue
        leaf = readings[-1]
        check = verify_original_files(day_dir, [leaf])
        if check["affected"]:
            result["pending_subpools"].append(name)
            result["missing_originals"].extend(check["missing"] + check["invalid"])
            continue
        result["reused_subpools"].append(name)
        rows.extend(
            row | {"subpool": name, "proxy_mode": spec["proxy_mode"]}
            for row in leaf.get("members", ())
        )
    return rows
