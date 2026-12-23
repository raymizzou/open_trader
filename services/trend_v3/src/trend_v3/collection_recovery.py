"""Daily JSON collection evidence, page checkpoints, and same-edition reuse."""

import json
import os
import re
import stat
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import mkstemp
from time import time_ns
from uuid import uuid4

from . import paper_evidence
from .class_versions import same_class_version, same_scan_version
from .paper_authority import (
    _open_owned,
    private_bytes,
    require_private_dir,
    strict_json,
)
from .paper_evidence import TAIPEI, instant, text

POOL_KINDS = (
    "board_observations", "member_observations", "series_observations",
    "subpool_observations", "held_observations", "crypto_page_observations",
)
IDENTITY = ("market", "instrument_type", "instrument_id")
FRAME_MAX_BYTES = 16_000_000
FRAME_NAME = re.compile(r"[^/#\\]+\.[a-zA-Z0-9]{1,12}")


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
        sync_capture_directory(path.parent)
    finally:
        Path(name).unlink(missing_ok=True)


def sync_capture_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def require_capture_dir(path):
    _safe_path(path)
    require_private_dir(path)
    if stat.S_IMODE(path.lstat().st_mode) != 0o700:
        raise PermissionError("capture directory permissions must be exactly 0700")


def capture_bytes(path):
    if path.is_symlink():
        raise ValueError("capture input is a symbolic link")
    with _open_owned(path, limit=FRAME_MAX_BYTES) as stream:
        if stat.S_IMODE(os.fstat(stream.fileno()).st_mode) != 0o600:
            raise PermissionError("capture input permissions must be exactly 0600")
        result = stream.read(FRAME_MAX_BYTES + 1)
        if len(result) > FRAME_MAX_BYTES:
            raise ValueError("capture input exceeds its size limit")
        return result


def capture_frame_name(value):
    if not isinstance(value, str) or not FRAME_NAME.fullmatch(value):
        raise ValueError("frame source must be a flat inbox filename")
    return value


def write_capture_bytes(path, raw):
    require_capture_dir(path.parent)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        path.unlink()
        raise


def write_capture_sidecar(path, proof):
    write_capture_bytes(path, json.dumps(proof, sort_keys=True).encode("utf-8"))


def write_committed_frame(directory, day, slot, launch, name, raw, proof):
    filename = f"{day}-{slot:%Y%m%dT%H%M}-{launch}-{uuid4().hex}{Path(name).suffix}"
    path = directory / filename
    metadata = {
        "schema_version": 1, "report_date": day,
        "path": f"capture-frames/{filename}", "sha256": proof["sha256"],
        "observed_at": proof["observed_at"], "capture_slot": slot.isoformat(),
        "capture_launch": launch,
    }
    write_capture_bytes(path, raw)
    try:
        write_capture_sidecar(directory / f"{filename}.meta.json", metadata)
    except BaseException:
        path.unlink()
        raise
    sync_capture_directory(directory)
    return metadata


def verify_committed_frame(directory, reference, day, observed):
    require_capture_dir(directory)
    name = capture_frame_name(reference.removeprefix("capture-frames/"))
    proof = strict_json(capture_bytes(directory / f"{name}.meta.json"))
    slot = instant(proof.get("capture_slot"))
    at = instant(proof.get("observed_at"))
    launch = proof.get("capture_launch", "")
    window_end = datetime.fromisoformat(f"{day}T16:00:00").replace(tzinfo=TAIPEI)
    if (
        proof.get("schema_version") != 1 or proof.get("report_date") != day
        or proof.get("path") != reference or not re.fullmatch(r"[0-9a-f]{32}", launch)
        or slot is None or at is None
        or any((slot.minute, slot.second, slot.microsecond))
        or not window_end - timedelta(days=1) <= slot <= at < window_end
        or not at < slot + timedelta(hours=1) or at > observed
        or not name.startswith(f"{day}-{slot:%Y%m%dT%H%M}-{launch}-")
        or proof.get("sha256") != sha256(capture_bytes(directory / name)).hexdigest()
    ):
        raise ValueError("capture frame is unverified")
    return proof


def staged_frame_paths(root, day, reference):
    filename = capture_frame_name(reference.removeprefix("frames/"))
    capture_id, separator, _ = filename.partition("--")
    if not separator or not re.fullmatch(
        rf"{day}-\d{{8}}T\d{{4}}-[0-9a-f]{{32}}-[a-z0-9_]{{8}}", capture_id,
    ):
        raise ValueError("invalid staged frame reference")
    capture = root / "report-captures" / capture_id
    return (
        capture / "reports/_evidence" / day / "frames" / filename,
        capture / "frame-meta" / f"{filename}.meta.json",
    )


def verify_staged_frame(root, day, reference, cutoff):
    path, sidecar = staged_frame_paths(root, day, reference)
    require_capture_dir(path.parent)
    require_capture_dir(sidecar.parent)
    proof = strict_json(capture_bytes(sidecar))
    end = datetime.fromisoformat(day + "T16:00").replace(tzinfo=TAIPEI)
    observed = instant(proof.get("observed_at"))
    slot = instant(proof.get("capture_slot"))
    launch = proof.get("capture_launch", "")
    if not (
        proof.get("schema_version") == 1 and proof.get("path") == reference
        and proof.get("report_date") == day and observed and slot
        and end - timedelta(days=1) <= observed < end and observed <= cutoff
        and re.fullmatch(r"[a-f0-9]{32}", launch)
        and path.name.startswith(f"{day}-{slot:%Y%m%dT%H%M}-{launch}-")
        and proof.get("sha256") == sha256(capture_bytes(path)).hexdigest()
    ):
        raise ValueError("staged frame is unverified")
    return proof


def _record_time(record, day):
    end = datetime.fromisoformat(f"{day}T16:00:00").replace(tzinfo=TAIPEI)
    if not isinstance(record, dict) or type(record.get("complete")) is not bool:
        raise ValueError("invalid visual evidence observation")
    observed = instant(record.get("observed_at"))
    page = instant(record.get("page_timestamp"))
    if not (page and observed and page <= observed and end - timedelta(days=1)
            <= observed < end):
        raise ValueError("invalid visual evidence timestamp")
    if "updated_at" in record and (
        not record["complete"] or instant(record["updated_at"]) != page
    ):
        raise ValueError("invalid held observation timestamp")
    return observed


def write_pool_record(pool_dir, day, kind, record):
    expected = daily_pool_dir(pool_dir.parent.parent, day)
    if kind not in POOL_KINDS or pool_dir != expected:
        raise ValueError("invalid visual evidence observation scope")
    observed = _record_time(record, day)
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


def load_daily_pool(path, day, *, legacy_launch=None):
    return load_daily_pool_with_files(path, day, legacy_launch=legacy_launch)[0]


def load_daily_pool_with_files(path, day, *, legacy_launch=None):
    """Read the pool and its immutable record references in the same order."""
    if path.name == "pool":
        from .daily_class_store import load_committed_pool

        return load_committed_pool(path, day, legacy_launch=legacy_launch)
    return read_pool_records(path, day, legacy_launch=legacy_launch)


def read_pool_records(path, day, *, legacy_launch=None, committed=None,
                      exclude_live_records=False):
    files = {kind: [] for kind in POOL_KINDS}
    pool = _load_daily_pool(
        path, day, legacy_launch=legacy_launch, files=files, committed=committed,
        exclude_live_records=exclude_live_records,
    )
    return pool, files


def _load_daily_pool(path, day, *, legacy_launch, files, committed,
                     exclude_live_records):
    _safe_path(path)
    if path.name == "pool":
        pool = dict(schema_version=1, report_date=day)
        pool.update({kind: [] for kind in POOL_KINDS})
        if committed is not None or daily_pool_has_records(path):
            whitelist = {ref["file"]: ref for ref in committed or ()}
            entries = (
                (path / name for name in whitelist)
                if committed is not None
                else (entry for entry in path.iterdir() if not _temporary(entry))
            )
            records = []
            for entry in entries:
                _safe_path(entry)
                if entry.suffix != ".json" or not entry.is_file():
                    raise ValueError("invalid visual evidence pool entry")
                raw = private_bytes(entry.absolute())
                value = strict_json(raw)
                if not _schema(value, day) or value.get("kind") not in POOL_KINDS:
                    raise ValueError("invalid visual evidence pool identity or schema")
                record = value.get("record")
                observed = _record_time(record, day)
                digest = sha256(raw).hexdigest()
                if committed is not None and whitelist[entry.name] != {
                    "kind": value["kind"], "file": entry.name, "sha256": digest,
                }:
                    raise ValueError("committed pool reference differs")
                if exclude_live_records and record.get("frame_schema") == 2:
                    continue
                records.append((observed, entry.name, value["kind"], record, digest))
            for _, filename, kind, record, digest in sorted(records):
                pool[kind].append(record)
                if files is not None:
                    files[kind].append(
                        {"kind": kind, "file": filename, "sha256": digest}
                    )
            if records or committed is not None:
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


def same_checkpoint_binding(saved, current):
    return (
        isinstance(saved, list) and saved[1:] == current[1:]
        and same_class_version(*saved[:2], *current[:2])
    )


def btc_checkpoint_scope(scope):
    return isinstance(scope, str) and re.fullmatch(r"BTC/(?:root|t[0-9a-f]{12})", scope)


class PageCheckpointStore:
    def __init__(self, evidence_root, day, *, policy=RecoveryPolicy(), binding=None,
                 btc_release_tail=None):
        self.directory = daily_pool_dir(evidence_root, day).with_name("checkpoints")
        self.policy = policy
        self.binding = binding
        self.btc_release_tail = btc_release_tail

    def _path(self, scope):
        segments = scope.split("/") if isinstance(scope, str) else []
        if not 1 <= len(segments) <= 2 or not all(
            re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", part) for part in segments
        ):
            raise ValueError("invalid checkpoint scope")
        path = self.directory / ("%".join(segments) + ".json")
        _safe_path(path)
        return path

    def has_binding(self, scope):
        path = self._path(scope)
        value = strict_json(private_bytes(path.absolute())) if path.exists() else {}
        return isinstance(value, dict) and bool(value.get("binding"))

    def load(self, scope):
        empty = dict(scope=scope, pages=[], rows=[], retries=[], gaps=[],
                     complete=False, skipped=False, hard_stop=False,
                     expected_total=None)
        saved = self._read(scope)
        if saved is None:
            return empty
        value, saved_binding = saved
        if self.binding is not None and not same_checkpoint_binding(
            saved_binding, self.binding,
        ):
            return empty
        return value

    def _read(self, scope):
        path = self._path(scope)
        if not path.exists():
            return None
        require_private_dir(self.directory)
        value = strict_json(private_bytes(path.absolute()))
        if (not isinstance(value, dict) or value.get("scope") != scope
                or not all(isinstance(value.get(key), list)
                           for key in ("pages", "rows", "retries", "gaps"))
                or not all(type(value.get(key)) is bool
                           for key in ("complete", "skipped", "hard_stop"))):
            raise ValueError("invalid checkpoint schema")
        saved_binding = value.pop("binding", [])
        if (self.btc_release_tail is not None and btc_checkpoint_scope(scope)
                and saved_binding[4:] != self.btc_release_tail):
            return None
        return value, saved_binding

    def list_scopes(self):
        _safe_path(self.directory)
        if not self.directory.exists():
            return []
        require_private_dir(self.directory)
        scopes = (path.stem.replace("%", "/") for path in self.directory.glob("*.json"))
        return sorted(scope for scope in scopes if self._read(scope) is not None)

    def _save(self, state):
        _directory(self.directory)
        path = self._path(state["scope"])
        binding = self.binding
        if binding is None and path.exists():
            binding = strict_json(private_bytes(path.absolute())).get("binding")
        value = state | {"binding": binding} if binding is not None else state
        _atomic_json(path, value)
        return state

    def commit_state(self, scope, state):
        if state.get("scope") != scope:
            raise ValueError("checkpoint state scope differs")
        return self._save(state)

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
                     observed_at=None, persist=True):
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
        if persist:
            self._save(state)
        return state | {"retry_cap_reached": cap}

    def skip_scope(self, scope, reason, *, hard_stop=False, observed_at=None,
                   persist=True):
        state = self.load(scope)
        state.update(skipped=True, hard_stop=state["hard_stop"] or hard_stop,
                     complete=False, observed_at=observed_at)
        gap = {"reason": reason}
        if gap not in state["gaps"]:
            state["gaps"].append(gap)
        return self._save(state) if persist else state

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


def raw_scan_complete(record):
    return record.get("raw_complete", record.get("complete")) is True


def _bound_leaf(leaf, prior, anchor, page, *, directory=False):
    fields = ("group", "row_date", "member_targets")
    if directory:
        fields += ("directory_group", "breadcrumb")
    return (anchor and page and all(leaf.get(key) == prior.get(key) for key in fields)
        and same_scan_version(leaf, prior)
        and instant(leaf.get("manifest_observed_at")) == anchor
        and instant(leaf.get("manifest_page_timestamp")) == page
        and (seen := instant(leaf.get("observed_at"))) and seen >= anchor)


def _series_complete(readings, prior, anchor, page, strength):
    direction = next((d for d in ("long", "short")
                      if paper_evidence.strength_meets_direction(strength, d)), None)
    for row in prior.get("raw_members", prior.get("members", ())):
        if (row.get("removed")
                or not paper_evidence.option_series_opening_eligible(row, direction)
                or (row.get("instrument_type") != "option_series"
                    and row.get("requires_series_drilldown") is not True)):
            continue
        name = row.get("name") or row.get("instrument_id")
        leaf = _latest(scan for scan in readings if scan.get("series") == name
                       and _bound_leaf(scan, prior, anchor, page))
        if not (raw_scan_complete(leaf) and not leaf.get("withdrawn")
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
        if version is None and "version_key" not in row and same_edition:
            version = ["page", current_board["page_timestamp"]]
        archived_row = archived.get(name, {})
        archived_version = _version(archived_row)
        matched = (
            same_edition and ("rows" not in latest or name in archived)
            and (archived_version is None or same_class_version(
                archived_version, archived_row.get("row_date"), version, row_date,
            ))
            and archived_row.get("row_date") in (None, row_date)
            and version is not None and row_date is not None
            and prior.get("row_date") == row_date
            and same_class_version(
                _version(prior), prior["row_date"], version, row_date,
            )
            and raw_scan_complete(prior)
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
            bound = (matched and raw_scan_complete(leaf)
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
