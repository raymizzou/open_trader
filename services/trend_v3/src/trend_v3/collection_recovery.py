"""Daily JSON collection evidence, page checkpoints, and same-edition reuse."""

import json
import os
import re
import stat
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import mkstemp
from time import time_ns
from uuid import uuid4

from . import paper_evidence
from .paper_authority import private_bytes, require_private_dir, strict_json
from .paper_evidence import TAIPEI, count_reconciled, instant, text

POOL_KINDS = (
    "board_observations", "member_observations", "series_observations",
    "subpool_observations",
)
IDENTITY = ("market", "instrument_type", "instrument_id")


def daily_pool_dir(evidence_root, day):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("expected an ISO report date")
    return evidence_root / day / "pool"


def _safe_path(path):
    if any(part.is_symlink() for part in (path, *path.absolute().parents)):
        raise ValueError(f"symlinked visual evidence path: {path}")


def _directory(path):
    _safe_path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    require_private_dir(path)


def _atomic_json(path, value):
    _safe_path(path)
    fd, name = mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _record_time(record, day):
    end = datetime.fromisoformat(f"{day}T16:00:00").replace(tzinfo=TAIPEI)
    if not isinstance(record, dict) or type(record.get("complete")) is not bool:
        raise ValueError("invalid visual evidence observation")
    observed = instant(record.get("observed_at"))
    page = instant(record.get("page_timestamp"))
    if not (page and observed and page <= observed and end - timedelta(days=1)
            <= observed < end):
        raise ValueError("invalid visual evidence timestamp")
    return observed


def write_pool_record(pool_dir, day, kind, record):
    expected = daily_pool_dir(pool_dir.parent.parent, day)
    if kind not in POOL_KINDS or pool_dir != expected:
        raise ValueError("invalid visual evidence observation scope")
    observed = _record_time(record, day)
    _validate_pool_rows(record, kind)
    _directory(pool_dir)
    stamp = f"{observed:%Y%m%dT%H%M%S%f}-{time_ns():020d}"
    path = pool_dir / f"{kind}-{stamp}-{uuid4().hex}.json"
    envelope = dict(schema_version=1, report_date=day, kind=kind, record=record)
    _atomic_json(path, envelope)
    return path


def daily_pool_has_records(path):
    _safe_path(path)
    if not path.exists():
        return False
    require_private_dir(path)
    return any(not _temporary(entry) for entry in path.iterdir())


def _temporary(entry):
    return entry.name.startswith(".tmp-") and not entry.is_symlink()


def _schema(value, day):
    return (isinstance(value, dict) and type(value.get("schema_version")) is int
            and value["schema_version"] == 1 and value.get("report_date") == day)


def _dict_rows(rows):
    return isinstance(rows, list) and all(isinstance(row, dict) for row in rows)


def _count(value):
    return type(value) is int and value >= 0


def _validate_pool_rows(record, kind):
    members = record.get("members", record.get("rows", []))
    rows = record.get("rows", members)
    if not _dict_rows(rows) or not _dict_rows(members) or len(rows) != len(members):
        raise ValueError("invalid visual evidence rows")
    visible = len(rows)
    fields = ("member_count", "header_count", "row_count", "expected_count")
    counts = [record[field] for field in fields if field in record]
    require_proof = kind != "board_observations" and (
        counts or "rows" in record or "members" in record
    )
    for count in counts or [visible]:
        if not (_count(count) or count is None and not record["complete"]) or (
            record["complete"] and (count != visible or require_proof)
            and not count_reconciled(record, count, visible, allow_zero_visible=True)
        ):
            raise ValueError("invalid visual evidence row count")


def load_daily_pool(path, day, *, legacy_launch=None):
    _safe_path(path)
    if path.name == "pool":
        pool = dict(schema_version=1, report_date=day)
        pool.update({kind: [] for kind in POOL_KINDS})
        if daily_pool_has_records(path):
            records = []
            for entry in path.iterdir():
                if _temporary(entry):
                    continue
                _safe_path(entry)
                if entry.suffix != ".json" or not entry.is_file():
                    raise ValueError("invalid visual evidence pool entry")
                value = strict_json(private_bytes(entry.absolute()))
                if not _schema(value, day) or value.get("kind") not in POOL_KINDS:
                    raise ValueError("invalid visual evidence pool identity or schema")
                record = value.get("record")
                observed = _record_time(record, day)
                _validate_pool_rows(record, value["kind"])
                records.append((observed, entry.name, value["kind"], record))
            for _, _, kind, record in sorted(records):
                pool[kind].append(record)
            return pool
        if legacy_launch is None:
            return pool
        if not re.fullmatch(r"[a-f0-9]{32}", legacy_launch):
            raise ValueError("visual evidence pool identity or schema is invalid")
        path = path.with_name(f"visual-evidence-pool-{legacy_launch}.json")
        _safe_path(path)
        if not path.exists():
            return pool
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("visual evidence pool is not a regular file")
        pool = strict_json(stream.read())
    if (not _schema(pool, day)
            or (legacy_launch is not None and pool.get("launch") != legacy_launch)
            or any(not isinstance(pool.get(kind, []), list) for kind in POOL_KINDS)
            or any(kind not in pool for kind in POOL_KINDS[:2])):
        raise ValueError("visual evidence pool identity or schema is invalid")
    return pool


@dataclass(frozen=True)
class RecoveryPolicy:
    step_timeout_seconds: float = 12
    max_retries_per_step: int = 2
    max_consecutive_failures: int = 3
    max_no_progress_seconds: float = 45


def _member_key(row):
    if all(isinstance(row.get(field), str) and row[field] for field in IDENTITY):
        return tuple(row[field] for field in IDENTITY)
    key = row.get("identity") or row.get("instrument_id") or row.get("name")
    return (key,) if isinstance(key, str) and key else ()


def _business_rows(rows):
    return [{key: value for key, value in row.items()
             if key not in ("source", "detail_source", "original_ref")} for row in rows]


def _duration(value):
    if type(value) not in (int, float) or not 0 <= value < float("inf"):
        raise ValueError("invalid checkpoint duration")
    return value


def _validate_checkpoint(value, scope):
    if (not isinstance(value, dict) or value.get("scope") != scope
            or not all(_dict_rows(value.get(key))
                       for key in ("pages", "rows", "retries", "gaps"))
            or not all(type(value.get(key)) is bool
                       for key in ("complete", "skipped", "hard_stop"))):
        raise ValueError("invalid checkpoint schema")
    pages, rows, total = value["pages"], value["rows"], value.get("expected_total", -1)
    merged = {}
    for index, page in enumerate(pages):
        observed = page.get("observed_at")
        if (not _count(page.get("page_index")) or page["page_index"] != index
                or not _dict_rows(page.get("rows")) or not page["rows"]
                or "observed_at" not in page
                or (observed is not None and not instant(observed))):
            raise ValueError("invalid checkpoint page")
        _duration(page.get("duration_seconds"))
        page_rows = page["rows"]
        keys = [_member_key(row) for row in page_rows]
        unique = set(keys)
        overlap = len(unique.intersection(merged))
        if () in unique or len(unique) != len(keys) or overlap == len(keys):
            raise ValueError("invalid checkpoint page rows")
        if index and (not overlap or _business_rows(page_rows[:overlap])
                      != _business_rows(pages[index - 1]["rows"][-overlap:])):
            raise ValueError("invalid checkpoint page overlap")
        merged.update(zip(keys[overlap:], page_rows[overlap:]))
    blocked = not pages or value["gaps"] or value["skipped"] or value["hard_stop"]
    if (rows != list(merged.values())
            or (total is not None and (not _count(total) or total < len(rows)))
            or value["complete"] and (blocked or total not in (None, len(rows)))):
        raise ValueError("invalid checkpoint rows or completion")
    for retry in value["retries"]:
        index = retry.get("page_index")
        if (not text(retry.get("step_key")) or not text(retry.get("reason"))
                or not _count(index) or index > len(pages)):
            raise ValueError("invalid checkpoint retry")
        _duration(retry.get("duration_seconds"))
    return value


class PageCheckpointStore:
    def __init__(self, evidence_root, day, *, policy=RecoveryPolicy()):
        self.directory = daily_pool_dir(evidence_root, day).with_name("checkpoints")
        self.policy = policy

    def _path(self, scope):
        if (not isinstance(scope, str)
                or not re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", scope)):
            raise ValueError("invalid checkpoint scope")
        path = self.directory / f"{scope}.json"
        _safe_path(path)
        return path

    def load(self, scope):
        path = self._path(scope)
        if not path.exists():
            return dict(scope=scope, pages=[], rows=[], retries=[], gaps=[],
                        complete=False, skipped=False, hard_stop=False,
                        expected_total=None)
        require_private_dir(self.directory)
        return _validate_checkpoint(strict_json(private_bytes(path.absolute())), scope)

    def list_scopes(self):
        _safe_path(self.directory)
        if not self.directory.exists():
            return []
        require_private_dir(self.directory)
        return sorted(self.load(path.stem)["scope"]
                      for path in self.directory.glob("*.json"))

    def _save(self, state):
        _directory(self.directory)
        _atomic_json(self._path(state["scope"]), state)
        return state

    def record_page(self, scope, page_index, rows, *, overlap_rows=None,
                    expected_total=None, observed_at=None, duration_seconds=0.0,
                    finalize=False):
        state = self.load(scope)
        if state["skipped"] or state["hard_stop"]:
            return state
        index = len(state["pages"])
        if type(page_index) is not int or page_index < 0:
            raise ValueError("invalid checkpoint page index")
        duration = _duration(duration_seconds)
        previous = state["pages"][-1]["rows"] if index else []
        seen = {_member_key(row) for row in state["rows"]}
        total = state["expected_total"] if expected_total is None else expected_total
        keys = [_member_key(row) for row in rows] if _dict_rows(rows) else []
        overlap = len(overlap_rows) if isinstance(overlap_rows, list) else 0
        reason = None
        if page_index < index and rows == state["pages"][page_index]["rows"]:
            gap = dict(page_index=page_index, reason="unreconciled_count")
            if expected_total is None:
                return state
            if not _count(total) or total != state["expected_total"]:
                if gap not in state["gaps"]:
                    state["gaps"].append(gap)
                state["complete"] = False
            elif gap in state["gaps"]:
                state["gaps"].remove(gap)
            else:
                return state
            return self._save(state)
        if page_index != index or not keys or () in keys or len(set(keys)) != len(keys):
            reason = "invalid_page" if page_index == index else "page_order"
        elif index and (
            not overlap or not all(isinstance(row, dict) for row in overlap_rows)
            or _business_rows(previous[-overlap:]) != _business_rows(overlap_rows)
            or _business_rows(rows[:overlap]) != _business_rows(overlap_rows)
        ):
            reason = "unverified_overlap"
        elif ((not index and overlap) or seen.intersection(keys[overlap:])
              or overlap >= len(keys)):
            reason = "duplicate_rows"
        elif total is not None:
            projected = len(seen) + len(keys) - overlap
            if (not _count(total) or total < projected
                    or state["expected_total"] not in (None, total)):
                reason = "unreconciled_count"
            elif finalize and projected != total:
                reason = "incomplete_count"
        at = instant(observed_at)
        prior = instant(state["pages"][-1]["observed_at"]) if index else None
        if (observed_at is not None and at is None) or (prior and at and at < prior):
            reason = "invalid_page_time"
        if reason:
            gap = dict(page_index=page_index, reason=reason)
            if gap not in state["gaps"]:
                state["gaps"].append(gap)
        else:
            page = dict(page_index=index, rows=rows, observed_at=observed_at)
            state["pages"].append(page | {"duration_seconds": duration})
            state["rows"].extend(rows[overlap:])
            state["expected_total"] = total
            state["gaps"] = [gap for gap in state["gaps"]
                             if gap.get("page_index") != index]
        state["complete"] = False
        return self._save(state)

    def record_retry(self, scope, step_key, reason, *, duration_seconds=0.0,
                     observed_at=None):
        if not text(step_key) or not text(reason):
            raise ValueError("invalid checkpoint retry")
        state = self.load(scope)
        if state["skipped"] or state["hard_stop"]:
            return state | {"retry_cap_reached": True}
        page = len(state["pages"])
        duration = _duration(duration_seconds)
        attempt = dict(step_key=step_key, reason=reason, page_index=page,
                       duration_seconds=duration)
        state["retries"].append(attempt)
        retries = [retry for retry in state["retries"] if retry["page_index"] == page]
        cap = (sum(retry["step_key"] == step_key for retry in retries)
               >= self.policy.max_retries_per_step
               or len(retries) >= self.policy.max_consecutive_failures
               or duration >= self.policy.step_timeout_seconds
               or sum(retry["duration_seconds"] for retry in retries)
               >= self.policy.max_no_progress_seconds)
        if cap:
            state.update(skipped=True, complete=False, observed_at=observed_at)
            state["gaps"].append({"reason": "retry_cap"})
        self._save(state)
        return state | {"retry_cap_reached": cap}

    def skip_scope(self, scope, reason, *, hard_stop=False, observed_at=None):
        state = self.load(scope)
        state.update(skipped=True, hard_stop=state["hard_stop"] or hard_stop,
                     complete=False, observed_at=observed_at)
        gap = {"reason": reason}
        if gap not in state["gaps"]:
            state["gaps"].append(gap)
        return self._save(state)

    def finalize(self, scope, *, observed_at=None):
        state = self.load(scope)
        state["gaps"] = [gap for gap in state["gaps"]
                         if gap != {"reason": "incomplete_count"}]
        if state["expected_total"] not in (None, len(state["rows"])):
            state["gaps"].append({"reason": "incomplete_count"})
        state.update(complete=bool(state["pages"] and not state["gaps"]
                                   and not state["hard_stop"] and not state["skipped"]),
                     observed_at=observed_at)
        return self._save(state)


def _latest(records):
    return max(enumerate(records), key=lambda item: (
        instant(item[1].get("observed_at")) or datetime.min.replace(tzinfo=TAIPEI),
        item[0],
    ), default=(-1, {}))[1]


def _version(record):
    version = record.get("version_key", record.get("version"))
    return ["class", version] if isinstance(version, str) else version


def _bound_leaf(leaf, prior, anchor, page, *, directory=False):
    fields = ("group", "version", "row_date", "member_targets")
    if directory:
        fields += ("directory_group", "breadcrumb")
    return (anchor and page and all(leaf.get(key) == prior.get(key) for key in fields)
        and instant(leaf.get("manifest_observed_at")) == anchor
        and instant(leaf.get("manifest_page_timestamp")) == page
        and (seen := instant(leaf.get("observed_at"))) and seen >= anchor)


def _series_complete(readings, prior, anchor, page, strength):
    direction = next((d for d in ("long", "short")
                      if paper_evidence.strength_meets_direction(strength, d)), None)
    for row in prior.get("members", ()):
        if (row.get("removed")
                or not paper_evidence.option_series_opening_eligible(row, direction)
                or (row.get("instrument_type") != "option_series"
                    and row.get("requires_series_drilldown") is not True)):
            continue
        name = row.get("name") or row.get("instrument_id")
        leaf = _latest(scan for scan in readings if scan.get("series") == name
                       and _bound_leaf(scan, prior, anchor, page))
        if not (leaf.get("complete") is True and not leaf.get("withdrawn")
                and not leaf.get("removed")
                and leaf.get("series_identity") == list(_member_key(row))):
            return False
    return True


def build_same_edition_reuse_plan(pool, current_board, *, report_date=None):
    """Plan from retained JSON only. A newer incomplete record revokes reuse."""
    cutoff = instant(current_board.get("observed_at"))
    if cutoff is not None:
        pool = {key: [scan for scan in pool.get(key, ())
                      if (at := instant(scan.get("observed_at"))) and at <= cutoff]
                for key in POOL_KINDS} | {"report_date": pool.get("report_date")}
    latest = _latest(pool.get("board_observations", ()))
    edition = instant(current_board.get("page_timestamp"))
    same_edition = (
        edition is not None and edition == instant(latest.get("page_timestamp"))
        and latest.get("complete") is True
        and (report_date is None or pool.get("report_date") == report_date)
    )
    classes = current_board.get("classes", current_board.get("rows", ()))
    if isinstance(classes, dict):
        classes = [row | {"name": name} for name, row in classes.items()]
    archived = {row["name"]: row for row in latest.get("rows", ())}
    decisions = {}
    for row in classes:
        name = row["name"]
        prior = _latest([scan for scan in pool.get("member_observations", ())
                         if scan.get("group") == name])
        version, row_date = _version(row), row.get("row_date")
        matched = (
            same_edition and ("rows" not in latest or name in archived)
            and _version(archived.get(name, {})) in (None, version)
            and archived.get(name, {}).get("row_date") in (None, row_date)
            and version is not None and row_date is not None
            and _version(prior) == version and prior.get("row_date") == row_date
            and prior.get("complete") is True
            and (not prior.get("subpool_directory") or "subpools" in row)
        )
        children = {}
        anchor = instant(prior.get("manifest_observed_at", prior.get("observed_at")))
        page_stamp = prior.get("manifest_page_timestamp", prior.get("page_timestamp"))
        page = instant(page_stamp)
        for child in row.get("subpools", ()):
            leaf = _latest(
                scan for scan in pool.get("subpool_observations", ())
                if scan.get("group") == name and scan.get("subpool") == child
            )
            bound = (matched and leaf.get("complete") is True
                     and _bound_leaf(leaf, prior, anchor, page, directory=True))
            children[child] = "reuse" if bound else "collect"
        reuse = matched and all(action == "reuse" for action in children.values())
        if reuse and not prior.get("subpool_directory"):
            strength = row.get("strength", archived.get(name, {}).get("strength"))
            reuse = _series_complete(pool.get("series_observations", ()),
                                     prior, anchor, page, strength)
        action = "reuse" if reuse else "collect"
        decisions[name] = dict(action=action, subpools=children)
    return {"classes": decisions, "duplicate_reads_count": 0}


def summarize_run_metrics(*, checkpoints=(), reuse_plan=None, captures_count=0,
                          started_at=None, finished_at=None):
    checkpoints = list(checkpoints)
    decisions = (reuse_plan or {}).get("classes", {}).values()
    actions = [action for item in decisions
               for action in (item["subpools"].values() or (item["action"],))]
    stalls = []
    for checkpoint in checkpoints:
        consecutive = {}
        for retry in checkpoint["retries"]:
            page = retry["page_index"]
            consecutive[page] = consecutive.get(page, 0) + retry["duration_seconds"]
        stalls.extend(consecutive.values())
        stalls.extend(page["duration_seconds"] for page in checkpoint["pages"])
    start, end = instant(started_at), instant(finished_at)
    duration = max(0.0, (end - start).total_seconds()) if start and end else 0.0
    return dict(
        total_duration_seconds=duration,
        max_no_progress_seconds=max(stalls, default=0.0),
        reused_count=actions.count("reuse"), collected_count=actions.count("collect"),
        captures_count=captures_count,
        duplicate_reads_count=(reuse_plan or {}).get("duplicate_reads_count", 0),
        retry_count=sum(len(state["retries"]) for state in checkpoints),
        skipped_count=sum(state["skipped"] for state in checkpoints),
        gap_count=sum(len(state["gaps"]) for state in checkpoints),
    )
