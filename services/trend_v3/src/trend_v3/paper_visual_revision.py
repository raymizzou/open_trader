"""Bind still-applicable visual originals to an unpublished same-day revision."""

import json
import os
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

from .market_calendars import builtin_applicability, cash_calendar_market
from .paper_authority import (
    HEX_SHA,
    REVISION,
    latest_report,
    private_bytes,
    read_json,
    require_private_dir,
    strict_json,
)
from .paper_evidence import (
    TAIPEI,
    day,
    decimal,
    instant,
    parent_temperature_direction_ok,
    target,
)

SOURCES = {
    "visual-session": "visual-session.json",
    "visual-originals": "visual-originals.json",
}
OBSERVATIONS = ("member_observations", "series_observations", "subpool_observations")
SCOPE = ("report_date", "revision", "source_release", "cutoff")
FRAME_FIELDS = {
    "source",
    "tail_evidence",
    "head_evidence",
    "page_evidence",
    "detail_source",
    "removed_evidence",
    "reconciliation_evidence",
    "non_instrument_evidence",
}


def bound_visual_pair(directory, selection):
    documents = []
    identity = (
        selection["report_date"],
        selection["revision"],
        selection["source"]["commit"],
        selection["cutoff"],
    )
    for kind, filename in SOURCES.items():
        raw = private_bytes(directory / filename)
        if (
            selection["sources"][kind] != filename
            or selection["source_sha256"][kind] != sha256(raw).hexdigest()
        ):
            raise ValueError("visual source digest or path mismatch")
        document = strict_json(raw)
        if tuple(document[key] for key in SCOPE) != identity:
            raise ValueError("visual source identity mismatch")
        documents.append(document)
    return tuple(documents)


def board_rows(visual):
    board = visual["board"]
    if (
        board.get("complete") is not True
        or board.get("page_indicator") == "flashing_yellow"
    ):
        raise ValueError("visual board is incomplete or unsettled")
    rows = {row["name"]: row for row in board["rows"]}
    if len(rows) != len(board["rows"]):
        raise ValueError("ambiguous visual parent")
    return rows


def parent_direction(row):
    strength = decimal(row.get("strength"))
    if strength is not None and 0 <= strength <= 100:
        direction = "long" if strength >= 80 else "short" if strength <= 20 else None
        if direction and parent_temperature_direction_ok(
            row.get("temperature"), direction, row
        ):
            return direction
    return None


def parent_scope(row, start, cutoff):
    direction = parent_direction(row)
    version = row.get("version_key")
    observed = instant(row.get("observed_at"))
    page = instant(row.get("page_timestamp"))
    if (
        direction is None
        or row.get("indicator") not in (None, "green")
        or row.get("state", "verified") != "verified"
        or any(row.get(key) for key in ("withdrawn", "removed", "pending_rescan"))
        or not isinstance(version, list)
        or not version
        or not (observed and page and start <= page <= observed <= cutoff)
        or not day(row.get("row_date"))
        or not isinstance(row.get("market"), str)
    ):
        raise ValueError("visual parent scope is not current")
    return row["market"], row["row_date"], version, direction


def matches_projection(row, scope, start, cutoff):
    market, data_date, version, direction = scope
    observed = instant(row.get("observed_at"))
    return (
        row.get("market") == market
        and row.get("row_date") == data_date
        and parent_direction(row) == direction
        and row.get("version_key", version) == version
        and row.get("indicator") in (None, "green")
        and row.get("state", "verified") == "verified"
        and not any(row.get(key) for key in ("withdrawn", "removed", "pending_rescan"))
        and ("observed_at" not in row or (observed and start <= observed <= cutoff))
    )


def original_index(originals):
    records = {record["path"]: record for record in originals["records"]}
    if len(records) != len(originals["records"]):
        raise ValueError("ambiguous original frame")
    return records


def verify_frames(day_dir, records, value, start, cutoff, *, inherited=None):
    """Collect the exact receipt records for nested capture references."""
    used = set()
    if isinstance(value, dict):
        observed = (
            instant(value.get("observed_at")) if "observed_at" in value else inherited
        )
        if "observed_at" in value and not (observed and start <= observed <= cutoff):
            raise ValueError("visual observation outside its frozen window")
        for key, item in value.items():
            if key in FRAME_FIELDS and item is not None:
                name = item.split("#", 1)[0]
                path = Path(name)
                if (
                    path.parts[:1] != ("frames",)
                    or len(path.parts) < 2
                    or ".." in path.parts
                    or path.as_posix() != name
                ):
                    raise ValueError("visual frame path is not report-relative")
                record = records[name]
                at = instant(record["observed_at"])
                if not (
                    at
                    and start <= at <= (observed or cutoff)
                    and record["sha256"]
                    == sha256(private_bytes(day_dir / path)).hexdigest()
                ):
                    raise ValueError("visual frame is unverified")
                used.add(name)
            elif key != "target_evidence" and isinstance(item, (dict, list)):
                used.update(
                    verify_frames(
                        day_dir,
                        records,
                        item,
                        start,
                        cutoff,
                        inherited=observed,
                    )
                )
    elif isinstance(value, list):
        for item in value:
            used.update(
                verify_frames(
                    day_dir,
                    records,
                    item,
                    start,
                    cutoff,
                    inherited=inherited,
                )
            )
    return used


def complete_class(visual, row, name, scope, start, cutoff):
    market, data_date, version, direction = scope
    active = visual["classes"][name]
    observed = instant(active.get("observed_at"))
    page = instant(active.get("page_timestamp"))
    if (
        active.get("status") != "complete"
        or active.get("complete") is not True
        or any(
            active.get(key)
            for key in (
                "pending_rescan",
                "pending_subpools",
                "pending_series",
                "withdrawn",
            )
        )
        or active.get("version") != version
        or active.get("row_date") != data_date
        or active.get("direction", direction) != direction
        or not (page and observed and start <= observed <= cutoff and page <= observed)
        or not active.get("source")
    ):
        raise ValueError("visual class lacks complete current coverage")
    scans = {
        bucket: [scan for scan in visual.get(bucket, ()) if scan.get("group") == name]
        for bucket in OBSERVATIONS
    }
    [base] = [
        scan
        for scan in scans["member_observations"]
        if scan.get("complete") is True
        and scan.get("observed_at") == active["observed_at"]
    ]
    for bucket, readings in scans.items():
        for scan in readings:
            stamp = instant(scan.get("observed_at"))
            if (
                not stamp
                or not start <= stamp <= cutoff
                or scan.get("row_date") != data_date
                or scan.get("version") != version
                or scan.get("market", market) != market
                or scan.get("direction", direction) != direction
                or scan.get("withdrawn")
                or (
                    bucket == "member_observations"
                    and stamp >= observed
                    and scan != base
                )
            ):
                raise ValueError("a conflicting visual class observation is present")
    for key in ("page_timestamp", "source", "members"):
        if base.get(key) != active.get(key):
            raise ValueError("visual class does not match its scan")
    if not (
        base.get("tail_seen") is True
        and base.get("tail_evidence")
        and base.get("member_count")
        == len(base["members"]) + len(base.get("stale_members", ()))
        and (
            "member_targets" not in row
            or base.get("member_targets") == row["member_targets"]
        )
    ):
        raise ValueError("visual class original is incomplete")
    return scans


def current_target(visual, market, report_date):
    canonical = cash_calendar_market(market)
    board = visual["board"]
    if any(
        canonical in board.get(key, ())
        for key in ("withdrawn_calendar_families", "conflicting_calendar_families")
    ):
        return None
    targets = board.get("calendar_targets") or {}
    if any(cash_calendar_market(key) == canonical for key in targets):
        verified_day = target(
            {"targets": targets, "target_evidence": board.get("calendar_proofs")},
            market,
            day(report_date),
        )
        return verified_day.isoformat() if verified_day else None
    return builtin_applicability(report_date)["targets"].get(market)


def staged_revision(root, previous, candidate, output):
    """Emit a new source pair and draft bindings without altering existing originals."""
    if not REVISION.fullmatch(previous or ""):
        raise ValueError("a verified previous revision is required")
    current = read_json(candidate / SOURCES["visual-session"])
    originals = read_json(candidate / SOURCES["visual-originals"])
    report_date, revision, release, raw_cutoff = (current[key] for key in SCOPE)
    report_day = day(report_date)
    if (
        report_day is None
        or not REVISION.fullmatch(revision)
        or not HEX_SHA.fullmatch(release)
        or int(previous[1:]) >= int(revision[1:])
        or current.get("schema_version") != 1
        or "rebound_classes" in current
        or any(originals.get(key) != current[key] for key in SCOPE)
    ):
        raise ValueError("invalid unpublished visual source identity")
    start = datetime.combine(report_day, datetime.min.time(), TAIPEI) - timedelta(
        hours=8
    )
    cutoff = instant(raw_cutoff)
    if not cutoff or not start <= cutoff < start + timedelta(days=1):
        raise ValueError("unpublished visual cutoff is outside the report window")
    day_dir = root / "reports/_evidence" / report_date
    previous_dir = day_dir / previous
    info = read_json(previous_dir / "report-verification.json")
    prior_report, selection, verified = latest_report(
        root,
        report_date,
        info["source"]["commit"],
        source_only=True,
    )
    old_cutoff = instant(verified["cutoff"])
    if (
        verified["revision"] != previous
        or not old_cutoff
        or not start <= old_cutoff <= cutoff
    ):
        raise ValueError(
            "previous verified revision is not current or precedes the report window"
        )
    old, old_originals = bound_visual_pair(previous_dir, selection)
    if old.get("schema_version") != 1:
        raise ValueError("previous visual source schema is unavailable")
    current_rows, old_rows = board_rows(current), board_rows(old)
    official_rows = prior_report["collection"]["parent_board"]["groups"]
    official = {row["name"]: row for row in official_rows}
    if len(official) != len(official_rows):
        raise ValueError("ambiguous parent in the previous verified revision")
    new_records, old_records = original_index(originals), original_index(old_originals)
    taken = {}
    for name, row in current_rows.items():
        if (
            name not in old.get("classes", {})
            or name in current.get("classes", {})
            or name in current.get("historical_classes", {})
            or any(
                scan.get("group") == name
                for key in OBSERVATIONS
                for scan in current.get(key, ())
            )
        ):
            continue
        try:
            scope = parent_scope(row, start, cutoff)
            prior_row = old_rows[name]
            if (
                parent_scope(prior_row, start, old_cutoff) != scope
                or not matches_projection(official[name], scope, start, old_cutoff)
                or scope[1] != current_target(current, scope[0], report_date)
                or scope[1] != current_target(old, scope[0], report_date)
                or not row.get("source")
                or not prior_row.get("source")
                or instant(row["observed_at"]) < instant(prior_row["observed_at"])
            ):
                continue
            active = old["classes"][name]
            scans = complete_class(old, prior_row, name, scope, start, old_cutoff)
            changed = instant(row.get("direction_since"))
            first = instant(row.get("first_observed_at"))
            if (
                changed
                and first
                and first < changed
                and instant(active["observed_at"]) < changed
            ):
                continue
            verify_frames(day_dir, new_records, row, start, cutoff)
            used = verify_frames(
                day_dir, old_records, [prior_row, active, scans], start, old_cutoff
            )
            if any(
                path in new_records and new_records[path] != old_records[path]
                for path in used
            ):
                continue
            origin = old.get("rebound_classes", {}).get(name, {})
            observation_release = origin.get(
                "original_observation_release",
                old.get("original_observation_release", old["source_release"]),
            )
            if not HEX_SHA.fullmatch(observation_release):
                continue
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            continue
        retained_from = {
            "report_date": report_date,
            "revision": previous,
            "cutoff": old["cutoff"],
            "source_release": old["source_release"],
            "source_sha256": {key: selection["source_sha256"][key] for key in SOURCES},
        }
        taken[name] = retained_from | {
            "original_source": origin.get("original_source", retained_from),
            "original_observation_release": observation_release,
        }
        current.setdefault("classes", {})[name] = active
        for key, records in scans.items():
            if records:
                current.setdefault(key, []).extend(records)
        new_records.update({path: old_records[path] for path in sorted(used)})
    for key in OBSERVATIONS:
        if current.get(key):
            current[key].sort(key=lambda scan: instant(scan["observed_at"]))
    if taken:
        current["rebound_classes"] = taken
        originals["records"] = list(new_records.values())
    if (
        not output.is_absolute()
        or output.resolve() != output
        or output.is_relative_to(root / "reports/_evidence")
    ):
        raise ValueError("visual output must be a separate private staging directory")
    require_private_dir(output.parent)
    output.mkdir(mode=0o700)
    hashes = {}
    for (kind, filename), document in zip(
        SOURCES.items(), (current, originals), strict=True
    ):
        raw = json.dumps(document, ensure_ascii=False, allow_nan=False).encode()
        with os.fdopen(
            os.open(output / filename, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
            "wb",
        ) as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        hashes[kind] = sha256(raw).hexdigest()
    return {
        "sources": SOURCES,
        "source_sha256": hashes,
        "visual_rebound_classes": sorted(taken),
    }


def verified_rebound_classes(day_dir, selection, cutoff, projected_rows):
    names = selection.get("visual_rebound_classes")
    if not names or cutoff is None:
        return set()
    directory = day_dir / selection["revision"]
    start = datetime.combine(
        day(day_dir.name), datetime.min.time(), TAIPEI
    ) - timedelta(hours=8)
    checked = set()
    try:
        visual, originals = bound_visual_pair(directory, selection)
        rows, frames = board_rows(visual), original_index(originals)
        projection = {row["name"]: row for row in projected_rows}
        if instant(visual["cutoff"]) != cutoff or set(visual["rebound_classes"]) != set(
            names
        ):
            return set()
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return set()
    for name in names:
        try:
            row = rows[name]
            scope = parent_scope(row, start, cutoff)
            if not matches_projection(projection[name], scope, start, cutoff) or scope[
                1
            ] != current_target(visual, scope[0], day_dir.name):
                continue
            scans = complete_class(visual, row, name, scope, start, cutoff)
            verify_frames(
                day_dir, frames, [row, visual["classes"][name], scans], start, cutoff
            )
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            continue
        checked.add(name)
    return checked
