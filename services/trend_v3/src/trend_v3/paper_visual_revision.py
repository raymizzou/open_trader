"""Bind still-applicable visual originals to an unpublished same-day revision."""

import json
import os
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import NamedTuple

from .collection_recovery import (
    direct_subpool_binding,
    invalidated_calendar_families,
    leaf_matches_retained_anchor,
    retained_subpool_anchor,
    scan_meets_close_floor,
    series_leaf_scope_matches,
)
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
    BRIDGE_MARKETS,
    TAIPEI,
    count_reconciled,
    day,
    decimal,
    group_counts,
    instant,
    option_series_opening_eligible,
    parent_temperature_direction_ok,
    parse_row_signals,
    target,
    text,
)
from .paper_hk_inverse import PARENT as HK_INVERSE_PARENT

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


class VerifiedClass(NamedTuple):
    parent: dict
    observed_at: datetime
    manifest: dict
    direction: str
    child_bucket: str
    children: list
    manifests: tuple = ()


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
    return cash_calendar_market(row["market"]), row["row_date"], version, direction


def matches_projection(row, scope, start, cutoff):
    market, data_date, version, direction = scope
    observed = instant(row.get("observed_at"))
    return (
        cash_calendar_market(row.get("market")) == market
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


def frame_path(name):
    path = Path(name)
    if (
        path.parts[:1] != ("frames",)
        or len(path.parts) < 2
        or ".." in path.parts
        or path.as_posix() != name
    ):
        raise ValueError("visual frame path is not report-relative")
    return path


def verify_frame(raw, record, start, cutoff):
    at = instant(record["observed_at"])
    if not (
        at and start <= at <= cutoff and record["sha256"] == sha256(raw).hexdigest()
    ):
        raise ValueError("visual frame is unverified")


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
                raw = private_bytes(day_dir / frame_path(name))
                verify_frame(raw, records[name], start, observed or cutoff)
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


def _drill_identity(row):
    return [row.get(key) for key in ("market", "instrument_type", "instrument_id")]


def _canonical_drill_identity(row):
    from .paper_facts import hourly_member_identity

    market = row.get("market")
    owner, market, product = hourly_member_identity(
        row, BRIDGE_MARKETS.get(market, market),
    )
    if owner and product:
        return owner, market, product
    return tuple(_drill_identity(row))


def scan_has_identity_conflict(scan):
    members = scan.get("members", ())
    if any(
        row.get("status") == "conflicting_identity"
        for row in (*members, *scan.get("stale_members", ()))
    ):
        return True
    seen = set()
    for row in members:
        key = _canonical_drill_identity(row)
        if all(key):
            if key in seen:
                return True
            seen.add(key)
    return False


def directory_ambiguous_names(record) -> set[str]:
    archived = record.get("ambiguous_subpool_names")
    if isinstance(archived, list):
        return {name for name in archived if text(name)}
    rows = record.get("members")
    if not isinstance(rows, (list, tuple)):
        return set()
    by_name = {}
    for row in rows:
        if not isinstance(row, dict) or not text(row.get("name")):
            continue
        name = row["name"].strip()
        if row.get("instrument_id") is None:
            row = row | {"instrument_id": name}
        if not all(map(text, _drill_identity(row))):
            continue
        by_name.setdefault(name, set()).add(_canonical_drill_identity(row))
    return {name for name, identities in by_name.items() if len(identities) > 1}


def directory_has_ambiguous_names(record):
    return record.get("ambiguous_subpool_names") is True or bool(
        directory_ambiguous_names(record),
    )


def resolve_directory_member_target(declared, market):
    if not isinstance(declared, dict) or not declared:
        return False, None
    family = cash_calendar_market(market)
    matches = {
        target_day for name, target_day in declared.items()
        if name != "BOARD" and cash_calendar_market(name) == family
    }
    return bool(matches), matches.pop() if len(matches) == 1 else None


def required_children(manifest, direction, kind):
    declared = manifest.get("member_targets")
    if kind == "series":
        declared = manifest.get(
            "effective_member_targets", manifest.get("reuse_member_targets", declared),
        )
    declares_member_targets = isinstance(declared, dict) and any(
        market != "BOARD" for market in declared
    )
    parent_date = manifest.get("row_date") or ""
    lagging = manifest.get("lagging_composite") is True or (
        declares_member_targets and manifest.get("market") is None
        and any(
            isinstance(when, str) and when > parent_date for when in declared.values()
        )
    )
    required = {}
    for row in manifest.get("members", ()):
        if row.get("removed"):
            continue
        instrument = row.get("instrument_type")
        identity = _drill_identity(row)
        matched, expected = resolve_directory_member_target(
            declared, row.get("market"),
        )
        row_date = row.get("data_date")
        if not matched:
            if declares_member_targets and (
                lagging or row_date != parent_date or not row_date
                or (kind == "series" and not text(row.get("detail_source")))
            ):
                continue
            expected = parent_date
        if (matched and expected is None) or (
            row_date and expected and row_date != expected
        ):
            continue
        if kind == "series":
            if (
                instrument == "option_series" or row.get("requires_series_drilldown")
            ) and option_series_opening_eligible(row, direction):
                required[row.get("name", row.get("instrument_id"))] = identity
            continue
        target = direction
        if row.get("inverse_proxy"):
            target = (
                "long" if direction == "short" and instrument == "etf_group" else None
            )
        if target and parent_direction(row) == target:
            required[row["name"]] = identity
    return required


def series_manifest_anchor(manifest, candidates, name, direction, *,
                           originals_valid=None):
    """Resolve an option series against the directory that actually qualified it."""
    retained = manifest.get("retained_series_anchors", {})
    if not isinstance(retained, dict):
        return None
    current = (manifest["observed_at"], manifest["page_timestamp"])
    pair = retained.get(name, [
        manifest.get("manifest_observed_at", current[0]),
        manifest.get("manifest_page_timestamp", current[1]),
    ])
    if not isinstance(pair, list) or len(pair) != 2:
        return None
    binding = tuple(pair)
    anchor, page = map(instant, binding)
    current_at = instant(current[0])
    if not anchor or not page or not current_at or not page <= anchor <= current_at:
        return None
    if binding == current:
        return binding
    if anchor >= current_at:
        return None

    required = required_children(manifest, direction, "series")
    identity = required.get(name)
    if identity is None:
        return None
    scope = ("group", "version", "row_date", "member_targets", "directory_group",
             "breadcrumb")
    history = [
        reading for reading in candidates
        if all(reading.get(key) == manifest.get(key) for key in scope)
        and (stamp := instant(reading.get("observed_at"))) is not None
        and anchor <= stamp < current_at
    ]
    anchors = [
        reading for reading in history
        if reading.get("complete") is True and reading.get("observed_at") == pair[0]
    ]
    if not anchors:
        return None
    for reading in anchors:
        identities = required_children(reading, direction, "series")
        if (
            reading.get("page_timestamp") != pair[1]
            or identities.get(name) != identity
            or (name not in retained and identities != required)
            or reading.get("originals_missing")
            or (originals_valid is not None and not originals_valid(reading))
        ):
            return None
    if name in retained and any(
        required_children(reading, direction, "series").get(name) != identity
        for reading in history
        if reading.get("complete") is True or any(
            row.get("name", row.get("instrument_id")) == name
            for bucket in ("members", "stale_members", "missing_date_proof_members")
            for row in reading.get(bucket, ())
        )
    ):
        return None
    return binding


def _cross_pool_child(leaf, manifest, kind, identity, bindings):
    """Resolve a foreign reading, or flag it when ownership remains ambiguous."""
    claimed = leaf.get(f"{kind}_identity")
    exact_identity = (
        isinstance(claimed, list) and len(claimed) == len(identity)
        and all(isinstance(value, str) and value for value in claimed)
    )
    if exact_identity and all(identity) and claimed != identity:
        return None
    scope = ("group", "version", "row_date", "directory_group", "breadcrumb")
    if any(
        leaf.get(key) is not None and leaf[key] != manifest.get(key) for key in scope
    ):
        return None
    anchor_keys = ("manifest_observed_at", "manifest_page_timestamp")
    actual = tuple(instant(leaf.get(key)) for key in anchor_keys)
    binding = next((
        pair for pair in bindings if pair is not None and all(
            claimed is None or claimed == instant(expected)
            for claimed, expected in zip(actual, pair, strict=True)
        )
    ), None)
    if binding is None:
        return None
    if (
        not exact_identity or claimed != identity or None in actual
        or any(leaf.get(key) != manifest.get(key) for key in scope)
        or any(manifest.get(key) is None for key in ("group", "version", "row_date"))
    ):
        return leaf | {"complete": False}
    return leaf | dict(zip(anchor_keys, binding, strict=True))



def confirmed_children(
    manifest, direction, leaves, *, later_manifests=(), prior_manifests=(),
    since=None, other_leaves=(), floor_valid=None,
):
    """Return the latest unambiguous, complete reading of each required child."""
    kind = "subpool" if manifest.get("subpool_directory") else "series"
    required = required_children(manifest, direction, kind)
    if later_manifests:
        originals = {
            tuple(_drill_identity(row)): row for row in manifest["members"]
        }
        active_names_by_key = {
            _canonical_drill_identity(originals[tuple(identity)]): name
            for name, identity in required.items()
        }
        chronological = sorted(
            later_manifests, key=lambda scan: instant(scan["observed_at"]),
        )
        for later in chronological:
            if kind == "subpool" and directory_has_ambiguous_names(later):
                return None
            withdrawn = {
                _canonical_drill_identity(row)
                for bucket in ("stale_members", "missing_date_proof_members")
                for row in later.get(bucket, ())
            }
            for row in later.get("members", ()):
                key = _canonical_drill_identity(row)
                name = active_names_by_key.get(key)
                eligible = required_children(
                    later | {"members": [row]}, direction, kind,
                )
                if eligible and (name not in required or name not in eligible):
                    return None
                if name not in required:
                    continue
                original = originals[tuple(required[name])]
                observed_date = row.get("data_date")
                original_date = original.get("data_date")
                if kind == "subpool" and None in (original_date, observed_date):
                    matched, expected = resolve_directory_member_target(
                        manifest.get("member_targets"), original.get("market"),
                    )
                    expected_date = expected if matched else manifest.get("row_date")
                    original_date = original_date or expected_date
                    observed_date = observed_date or expected_date
                if (
                    name not in eligible
                    or observed_date != original_date
                    or (
                        kind == "subpool"
                        and bool(row.get("inverse_proxy"))
                        != bool(original.get("inverse_proxy"))
                    )
                ):
                    withdrawn.add(key)
            for key in withdrawn:
                if key in active_names_by_key:
                    del required[active_names_by_key.pop(key)]
    manifest_at = manifest.get("manifest_observed_at", manifest["observed_at"])
    manifest_page = manifest.get(
        "manifest_page_timestamp", manifest.get("page_timestamp")
    )
    selected = {}
    for name, identity in required.items():
        binding = (manifest_at, manifest_page)
        if kind == "subpool":
            binding = retained_subpool_anchor(
                manifest, prior_manifests, name, direction, since=since,
                floor_valid=floor_valid,
            )
        elif name in manifest.get("retained_series_anchors", {}):
            binding = series_manifest_anchor(manifest, prior_manifests, name, direction)
        anchor = instant(binding[0]) if binding else None
        readings = [
            (stamp, leaf)
            for leaf in leaves
            if leaf.get(kind) == name
            and (stamp := instant(leaf.get("observed_at"))) is not None
            and (
                (anchor is not None and stamp >= anchor)
                or (kind == "subpool" and direct_subpool_binding(leaf, manifest, since))
            )
        ]
        bindings = [binding]
        retained_field = (
            "retained_manifest_anchors" if kind == "subpool"
            else "retained_series_anchors"
        )
        if name in manifest.get(retained_field, {}):
            bindings.append((manifest_at, manifest_page))
        for other in other_leaves:
            stamp = instant(other.get("observed_at"))
            if (
                other.get(kind) == name and stamp is not None
                and any(stamp >= at for candidate in bindings if candidate is not None
                        if (at := instant(candidate[0])) is not None)
                and (child := _cross_pool_child(
                    other, manifest, kind, identity, bindings,
                )) is not None
            ):
                readings.append((stamp, child))
        if kind == "subpool" and any(
            direct_subpool_binding(leaf, manifest, since) for _, leaf in readings
        ):
            current_anchor = (manifest_at, manifest_page)
            current_at = instant(manifest_at)
            # Keep current conflicts when a direct rescan supersedes old anchors.
            readings = [
                (stamp, child) for stamp, leaf in readings
                if stamp >= current_at and (child := _cross_pool_child(
                    leaf, manifest, kind, identity, (current_anchor,),
                )) is not None
            ]
        if not readings:
            return None
        latest = max(at for at, _ in readings)
        peers = [leaf for at, leaf in readings if at == latest]
        leaf = peers[0]
        if (
            any(other != leaf for other in peers)
            or leaf.get("complete") is not True
            or scan_has_identity_conflict(leaf)
            or leaf.get("withdrawn")
            or leaf.get("version") != manifest.get("version")
            or (
                not leaf_matches_retained_anchor(leaf, manifest, binding)
                and not (kind == "subpool" and direct_subpool_binding(
                    leaf, manifest, since,
                ))
            )
            or (kind == "series" and not series_leaf_scope_matches(leaf, manifest))
            or (all(identity) and leaf.get(f"{kind}_identity") != identity)
            or (kind == "subpool" and (
                leaf.get("member_targets") != manifest.get("member_targets")
                or any(
                    leaf.get(key) != manifest[key]
                    for key in ("directory_group", "breadcrumb")
                    if key in manifest
                )
            ))
        ):
            return None
        selected[name] = leaf
    return selected


def counted_scan(scan, *, group_field="section_groups", member_field="section_group"):
    members = [
        *scan["members"],
        *scan.get("stale_members", ()),
        *scan.get("missing_date_proof_members", ()),
    ]
    count = scan.get("member_count")
    if group_field in scan:
        counts = group_counts(scan[group_field])
        if counts is None or Counter(
            row.get(member_field) for row in members
        ) != Counter(counts):
            return False
        if count is None:
            count = sum(counts.values())
    return count_reconciled(scan, count, len(members), allow_zero_visible=True)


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

    scans = {bucket: [] for bucket in OBSERVATIONS}
    for bucket in OBSERVATIONS:
        for scan in visual.get(bucket, ()):
            if scan.get("group") != name:
                continue
            at = instant(scan.get("observed_at"))
            if not at or not start <= at <= cutoff:
                raise ValueError(
                    "visual class observation is outside its frozen window"
                )
            if (
                scan.get("row_date") != data_date
                or scan.get("version") != version
                or cash_calendar_market(scan.get("market", market)) != market
                or scan.get("direction", direction) != direction
            ):
                if at < observed:
                    continue
                raise ValueError("a conflicting visual class observation is present")
            scans[bucket].append(scan)
    class_scans = scans["member_observations"]
    coverage = active.get("subpool_coverage")
    if class_scans:
        [base] = [
            scan
            for scan in class_scans
            if scan.get("complete") is True and instant(scan["observed_at"]) == observed
        ]
        if (
            any(
                instant(scan["observed_at"]) >= observed
                and (scan != base or scan.get("withdrawn"))
                for scan in class_scans
            )
            or any(
                base.get(key) != active.get(key)
                for key in (
                    "page_timestamp",
                    "source",
                    "members",
                    "stale_members",
                )
            )
            or base.get("missing_date_proof_members", [])
            != active.get("missing_date_proof_members", [])
            or (
                "member_targets" in row
                and base.get("member_targets") != row["member_targets"]
            )
            or not counted_scan(base)
        ):
            raise ValueError("visual class does not match its complete scan")
    elif (
        name == HK_INVERSE_PARENT
        and market == "HK"
        and isinstance(coverage, dict)
        and not any(
            scan.get("group") == name for scan in visual.get("member_observations", ())
        )
    ):
        # The original certified directory can be the manifest itself.
        base = active | {"subpool_directory": True}
        for key in ("directory_group", "breadcrumb"):
            if key in coverage:
                base[key] = coverage[key]
        if not required_children(base, direction, "subpool"):
            raise ValueError("original directory lacks a verifiable child inventory")
    else:
        raise ValueError("visual class has no complete member scan")

    kind = "subpool" if base.get("subpool_directory") else "series"
    anchor = base.get("manifest_observed_at", base["observed_at"])
    if anchor != base["observed_at"] and not any(
        scan.get("complete") is True
        and scan["observed_at"] == anchor
        and scan["page_timestamp"] == base.get("manifest_page_timestamp")
        and required_children(scan, direction, kind)
        == required_children(base, direction, kind)
        for scan in class_scans
    ):
        raise ValueError("original directory anchor is missing")
    board = visual.get("board", {})
    proofs = board.get("calendar_proofs")
    invalidated = invalidated_calendar_families(board)

    def floor_valid(scan):
        return scan_meets_close_floor(
            scan, scan.get("market", market), visual.get("report_date"), proofs,
            board.get("calendar_observed_by_market"), invalidated=invalidated,
        )

    children = confirmed_children(
        base, direction, scans[f"{kind}_observations"],
        prior_manifests=class_scans, since=instant(row.get("direction_since")),
        floor_valid=floor_valid if proofs or invalidated else None,
    )
    if children is None or not all(
        counted_scan(leaf, group_field="expiry_groups", member_field="expiry_group")
        if kind == "series"
        else counted_scan(leaf)
        for leaf in children.values()
    ):
        raise ValueError("required visual children are incomplete or conflicted")
    if isinstance(coverage, dict) and (
        coverage.get("pending_subpools")
        or set(coverage.get("required_subpools", ())) != children.keys()
        or set(coverage.get("completed_subpools", ())) != children.keys()
    ):
        raise ValueError("directory coverage does not match the verified children")
    return scans, base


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
    return next(
        (
            value
            for key, value in builtin_applicability(report_date)["targets"].items()
            if cash_calendar_market(key) == canonical
        ),
        None,
    )


def capture_files(directory, relative_to):
    require_private_dir(directory)
    files = {}
    for path in directory.rglob("*"):
        if path.is_symlink():
            raise ValueError("capture contains a symbolic link")
        if not path.is_dir():
            files[path.relative_to(relative_to).as_posix()] = path
    return files


def write_capture_file(path, raw):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(
        os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
    ) as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def staged_revision(root, previous, candidate, output):
    """Stage one complete unpublished capture without altering existing originals."""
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
    if candidate.parts[-4:] != ("reports", "_evidence", report_date, revision):
        raise ValueError("expected the current capture's report revision directory")
    capture_day = candidate.parent
    if (
        not output.is_absolute()
        or output.resolve() != output
        or output.is_relative_to(root)
        or output.is_relative_to(candidate.parents[3])
    ):
        raise ValueError("visual output must be a separate private staging directory")
    require_private_dir(output.parent)
    files = capture_files(candidate, candidate)
    if {"report-verification.json", "selection-evidence.json"} & files.keys():
        raise ValueError("the current capture must be unpublished")
    frame_sources = capture_files(capture_day / "frames", capture_day)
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
    for name in new_records:
        frame_path(name)
        if name not in frame_sources:
            raise ValueError("current visual frame is absent")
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
                or decimal(prior_row["strength"]) != decimal(row["strength"])
                or prior_row.get("temperature") != row.get("temperature")
                or parse_row_signals(prior_row) != parse_row_signals(row)
                or not matches_projection(official[name], scope, start, old_cutoff)
                or scope[1] != current_target(current, scope[0], report_date)
                or scope[1] != current_target(old, scope[0], report_date)
                or not row.get("source")
                or not prior_row.get("source")
                or instant(row["observed_at"]) < instant(prior_row["observed_at"])
            ):
                continue
            active = old["classes"][name]
            scans, _ = complete_class(old, prior_row, name, scope, start, old_cutoff)
            changed = instant(row.get("direction_since"))
            first = instant(row.get("first_observed_at"))
            if (
                changed
                and first
                and first < changed
                and instant(active["observed_at"]) < changed
            ):
                continue
            verify_frames(capture_day, new_records, row, start, cutoff)
            used = verify_frames(
                day_dir, old_records, [prior_row, active, scans], start, old_cutoff
            )
            if any(
                path in frame_sources and new_records.get(path) != old_records[path]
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
        for path in used:
            frame_sources.setdefault(path, day_dir / frame_path(path))
    for key in OBSERVATIONS:
        if current.get(key):
            current[key].sort(key=lambda scan: instant(scan["observed_at"]))
    if taken:
        current["rebound_classes"] = taken
        originals["records"] = list(new_records.values())
    hashes = {}
    with TemporaryDirectory(prefix=".visual-capture-", dir=output.parent) as staging:
        staged_day = Path(staging) / "reports/_evidence" / report_date
        staged_revision_dir = staged_day / revision
        for name, path in frame_sources.items():
            raw = private_bytes(path)
            if name in new_records:
                verify_frame(raw, new_records[name], start, cutoff)
            write_capture_file(staged_day / name, raw)
        for name, path in files.items():
            if name not in (*SOURCES.values(), "selection-draft.json"):
                write_capture_file(staged_revision_dir / name, private_bytes(path))
        for (kind, filename), document in zip(
            SOURCES.items(), (current, originals), strict=True
        ):
            raw = json.dumps(document, ensure_ascii=False, allow_nan=False).encode()
            write_capture_file(staged_revision_dir / filename, raw)
            hashes[kind] = sha256(raw).hexdigest()
        output.mkdir(mode=0o700)
        (Path(staging) / "reports").rename(output / "reports")
    return {
        "sources": SOURCES,
        "source_sha256": hashes,
        "visual_rebound_classes": sorted(taken),
    }


def verified_visual_classes(day_dir, selection, cutoff, projected_rows):
    rebound = selection.get("visual_rebound_classes") or ()
    if cutoff is None or not (selection.get("sources") or {}).keys() >= SOURCES.keys():
        return {}
    directory = day_dir / selection["revision"]
    start = datetime.combine(
        day(day_dir.name), datetime.min.time(), TAIPEI
    ) - timedelta(hours=8)
    checked = {}
    try:
        visual, originals = bound_visual_pair(directory, selection)
        rows, frames = board_rows(visual), original_index(originals)
        projection = {row["name"]: row for row in projected_rows}
        if (
            visual.get("schema_version") != 1
            or instant(visual["cutoff"]) != cutoff
            or set(visual.get("rebound_classes") or ()) != set(rebound)
            or len(projection) != len(projected_rows)
        ):
            return {}
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return {}
    for name in visual.get("classes", {}):
        try:
            row = rows[name]
            scope = parent_scope(row, start, cutoff)
            if not matches_projection(projection[name], scope, start, cutoff) or scope[
                1
            ] != current_target(visual, scope[0], day_dir.name):
                continue
            scans, manifest = complete_class(visual, row, name, scope, start, cutoff)
            verify_frames(
                day_dir, frames, [row, visual["classes"][name], scans], start, cutoff
            )
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            continue
        bucket = (
            "subpool_observations"
            if manifest.get("subpool_directory")
            else "series_observations"
        )
        checked[name] = VerifiedClass(
            row,
            instant(visual["classes"][name]["observed_at"]),
            manifest,
            scope[-1],
            bucket,
            scans[bucket],
            tuple(scans["member_observations"]),
        )
    return checked
