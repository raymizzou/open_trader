"""Build a private, disposable publication capture from the committed daily pool."""

import json
import os
import re
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from . import daily_class_store
from .candidate_channel import classify_candidate_channel
from .class_versions import same_scan_version
from .collection_recovery import (
    POOL_KINDS,
    capture_bytes,
    daily_pool_dir,
    staged_frame_paths,
    write_capture_bytes,
)
from .market_calendars import cash_calendar_market
from .paper_authority import REVISION, require_private_dir
from .paper_evidence import (
    BRIDGE_MARKETS,
    TEMPERATURES,
    continuous_target,
    instant,
    product_for,
    strength_meets_direction,
    strength_score,
    text,
)
from .paper_evidence import day as valid_day
from .paper_exit import OBSERVATION_SCHEMA, OBSERVATIONS
from .paper_visual_revision import FRAME_FIELDS, SOURCES


def json_bytes(value):
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n"
    ).encode()


def _frame_sources(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in FRAME_FIELDS and isinstance(child, str):
                yield from (
                    part.partition("#")[0]
                    for part in child.split(" + ")
                    if part.startswith(("capture-frames/", "frames/"))
                )
            elif key not in ("target_evidence", "applicability"):
                yield from _frame_sources(child)
    elif isinstance(value, list):
        for child in value:
            yield from _frame_sources(child)


def _rewrite_frames(value, aliases):
    if isinstance(value, list):
        return [_rewrite_frames(child, aliases) for child in value]
    if isinstance(value, dict):
        return {key: _rewrite_frames(child, aliases) for key, child in value.items()}
    if isinstance(value, str):
        parts = [part.partition("#") for part in value.split(" + ")]
        return " + ".join(
            aliases.get(name, name) + tag + location for name, tag, location in parts
        )
    return value


def _read_frame(ref, proof, reports_root, evidence_root, day, cutoff):
    if proof is None or instant(proof["observed_at"]) > cutoff:
        raise ValueError("publication frame is outside the verified capture")
    if ref.startswith("capture-frames/"):
        source = evidence_root / day / ref
    else:
        source, _ = staged_frame_paths(reports_root.parent, day, ref)
    raw = capture_bytes(source)
    if sha256(raw).hexdigest() != proof["sha256"]:
        raise ValueError("publication frame digest changed")
    return raw


def _retain_frames(pool, proofs, reports_root, evidence_root, day, revision, cutoff):
    blobs, aliases, originals = {}, {}, {}
    for ref in sorted(set(_frame_sources(pool))):
        proof = proofs.get(ref)
        raw = _read_frame(ref, proof, reports_root, evidence_root, day, cutoff)
        receipt = sha256(
            json_bytes(
                [
                    proof["observed_at"],
                    proof.get("capture_slot"),
                    proof.get("capture_launch"),
                ]
            )
        ).hexdigest()[:16]
        suffix = Path(ref).suffix.lower()
        name = f"frames/{revision}-{proof['sha256']}-{receipt}{suffix}"
        blobs[name] = raw
        aliases[ref] = name
        originals[name] = proof | {"path": name}
    records = [originals[key] for key in sorted(originals)]
    return blobs, records, aliases


def _held_exit_files(capture, reports, evidence, day, cutoff, revision, source_release):
    latest = {}
    for row in capture["pool"].get("held_observations", ()):
        if (
            (row["market"] in {"CRYPTO", "CC"}
             or (row["market"] in {"CN", "HK"} and row["instrument_type"] == "stock"))
            and row.get("surface") == "official-detail"
            and instant(row["observed_at"]) <= cutoff
        ):
            code = row["code"]
            timing = (instant(row["updated_at"]), instant(row["observed_at"]))
            if code not in latest or timing > latest[code][0]:
                latest[code] = timing, row

    files, records = {}, []
    for _, row in (latest[code] for code in sorted(latest)):
        ref = row["source"].partition("#")[0]
        proof = capture["verified_frames"].get(ref)
        stem = f"held-exit-{len(records) + 1}"
        image = stem + Path(ref).suffix.lower()
        files[image] = _read_frame(ref, proof, reports, evidence, day, cutoff)
        name = stem + ".json"
        files[name] = json_bytes({
            field: row[field] for field in (
                "code", "market", "instrument_id", "instrument_type", "data_date",
                "surface", "updated_at", "temperature",
            )
        } | {
            "observed_at": proof["observed_at"],
            "labels": row["signals"],
            "frame": {"path": image, "sha256": proof["sha256"]},
        })
        records.append({"path": name, "sha256": sha256(files[name]).hexdigest()})
    if records:
        files[OBSERVATIONS] = json_bytes({
            "schema": OBSERVATION_SCHEMA, "report_date": day, "revision": revision,
            "cutoff": cutoff.isoformat(), "source_release": source_release,
            "records": records,
        })
    return files


def _capture_status(captured, name, cutoff):
    row = (captured or {}).get("classes", {}).get(name)
    if row is None or instant(row["observed_at"]) > cutoff:
        return None, ()
    return row["status"], row.get("gaps", ())


def _btc_class(parent):
    market = cash_calendar_market(parent.get("market"))
    return parent["name"] == "BTC" and market == "CRYPTO"


def _btc_snapshot(captured, board, cutoff):
    parent = next(
        (row for row in (board or {}).get("rows", ()) if _btc_class(row)), None,
    )
    snapshot = (captured or {}).get("classes", {}).get("BTC")
    if (
        parent is not None and snapshot is not None
        and snapshot["data_date"] == parent.get("row_date")
        and strength_meets_direction(parent.get("strength"), snapshot["direction"])
        and instant(snapshot["observed_at"]) <= cutoff
    ):
        return snapshot
    return None


def _apply_btc_publication_calendar(snapshot, board, report_day):
    if snapshot is None or not snapshot["observations"]:
        return snapshot
    target = continuous_target(
        {
            "targets": board.get("calendar_targets"),
            "target_evidence": board.get("calendar_proofs"),
        },
        "CRYPTO",
        valid_day(report_day),
    )
    if target is None:
        return snapshot

    assets, observations = list(snapshot["assets"]), []
    for row in snapshot["observations"]:
        if (
            row["reason"] == "unverified_market_calendar_read_only"
            and valid_day(row["data_date"]) == target
        ):
            if product_for(row["instrument_type"], "CRYPTO") != "crypto":
                observations.append(row | {"reason": "unsupported_channel_read_only"})
                continue
            candidate = classify_candidate_channel(
                row | {"removed": False}, group="BTC", direction=row["direction"],
            )
            if candidate is not None:
                row = row | {"reason": candidate["reason"]}
                if candidate["channel"] == "binance_demo" and candidate["code"]:
                    assets.append(row | {
                        "channel": candidate["channel"], "action": candidate["action"],
                    })
                    continue
        observations.append(row)
    updated = snapshot | {"assets": assets, "observations": observations}
    daily_class_store.validate_class_snapshot({
        key: value for key, value in updated.items()
        if key not in {"class_revision", "evidence_binding"}
    })
    return updated


def _btc_snapshot_scan(snapshot):
    if snapshot is None:
        return {}
    source = "class-snapshots.json#$.classes.BTC"
    scan = {"source": source, "observed_at": snapshot["observed_at"]}
    if snapshot["status"] != "complete":
        return scan
    candidates = []
    for bucket, mode in (("assets", "connected_paper"), ("observations", "read_only")):
        for index, row in enumerate(snapshot[bucket]):
            item_source = f"{source}.{bucket}[{index}]"
            candidates.append(row | {
                "execution_mode": mode,
                "proxy_mode": "direct",
                "subpool": None,
                "observation": {
                    "name": row["name"], "temperature": row.get("temperature"),
                    "signals": row["signals"], "currency": row.get("currency"),
                    "detail_source": item_source, "observed_at": row.get("observed_at"),
                },
            })
    return scan | {"complete": True, "drilldown_candidates": candidates}


def _class_reason(parent, scan, status, gaps, targets):
    from hourly_visual import settled_indicator

    scopes = {}
    for row in scan.get("drilldown_candidates", ()):
        scope = "/".join([*row["path"], row["instrument_id"]])
        scopes.setdefault(scope, []).append(row["calendar_verified"])
    reasons = {
        gap["reason"] for gap in gaps
        if gap["reason"] != "missing_date_proof_on_signal"
        or scopes.get(gap.get("scope")) != [True]
    }
    market = parent.get("market")
    if parent.get("indicator") == "flashing_yellow" or reasons & {
        "updating",
        "waiting_update",
    }:
        return "updating"
    if (
        "market" not in parent
        or "indicator" not in parent
        or not settled_indicator(parent)
        or parent.get("temperature") not in TEMPERATURES
    ):
        return "unknown_class_scope"
    days = (
        {
            value for key, value in targets.items()
            if key != "BOARD" and cash_calendar_market(key) != "CRYPTO" and value
        }
        if market is None
        else {
            value
            for key, value in targets.items()
            if cash_calendar_market(key) == cash_calendar_market(market) and value
        }
    )
    row_date = parent.get("row_date")
    if not days or row_date not in days or (market is None and row_date < max(days)):
        return "market_date_pending"
    if (
        not scan.get("complete")
        or scan.get("pending_subpools")
        or scan.get("pending_series")
    ):
        return "partial_coverage"
    if status in ("pending_update", "not_selected"):
        return "capture_pending"
    if status == "interrupted" and (
        not scan.get("raw_coverage_complete")
        or reasons
        - {"partial_scan", "pending_rescan", "series_pending", "subpools_pending"}
    ):
        return "capture_pending"
    return None


def _add_proof(
    evidence,
    path,
    value,
    source,
    board_version,
    data_date,
    identity,
    market,
    instrument_type=None,
    *,
    observed_at,
):
    if value is None or not source or not data_date or not observed_at:
        return
    evidence[path] = {
        "state": "verified",
        "source": source,
        "version": board_version,
        "data_date": data_date,
        "identity": identity,
        "market": market,
        "value": value,
        "observed_at": observed_at,
    }
    if instrument_type is not None:
        evidence[path]["instrument_type"] = instrument_type


def _direction_group(parent, scan, reason):
    group = {
        "name": parent["name"],
        "data_date": parent.get("row_date"),
        "board_strength": parent["strength"],
        "direct": [],
        "searchable": [],
        "related": [],
    }
    if coverage := scan.get("subpool_coverage"):
        group["subpool_coverage"] = coverage
        group["inverse_subpools"] = list(
            dict.fromkeys(
                hit["subpool"]
                for hit in coverage.get("inverse_proxy_hits", ())
                if hit.get("subpool")
            )
        )
    details = []
    used = set()
    for candidate in scan.get("drilldown_candidates", ()):
        identity = candidate["instrument_id"]
        key = candidate["market"], candidate["instrument_type"], identity
        if key in used:
            continue
        used.add(key)
        fact = candidate["observation"]
        code = candidate.get("code") or identity
        kind = candidate["instrument_type"]
        connected = candidate["execution_mode"] == "connected_paper"
        card = {
            "code": code,
            "name": fact.get("name") or identity,
            "instrument_id": identity,
            "market": candidate["market"],
            "instrument_type": kind,
            "data_date": candidate["data_date"],
            "currency": fact.get("currency"),
            "local_strength": candidate["strength"],
            "strength": None,
            "trend": fact.get("temperature"),
            "signal_events": fact.get("signals"),
            "direct_verified": True,
            "platform_match_verified": True,
            "watch_eligible": reason is None
            and connected
            and bool(candidate.get("code"))
            and bool(fact),
            "proxy_mode": candidate["proxy_mode"],
            "subpool": candidate["subpool"],
        }
        group["direct"].append(card)
        details.append((candidate, fact))
    group["coverage"] = {
        "state": "complete" if reason is None else "pending",
        "instrument_ids": [card["instrument_id"] for card in group["direct"]],
    }
    if reason:
        group["coverage_note"] = "成分覆盖待核"
        group["coverage"]["reason"] = reason
    return group, details


def _component_key(row, subpool):
    market = row["market"]
    return (
        BRIDGE_MARKETS.get(market, market),
        row["instrument_type"].lower(),
        row["instrument_id"],
        subpool,
    )


def _component_page(visual, parent, scan, direction, edition, cards):
    latest = next(
        (
            row
            for row in reversed(visual.get("member_observations", ()))
            if row["group"] == parent["name"]
            and same_scan_version(row, scan)
            and row["observed_at"] == scan.get("observed_at")
            and row["row_date"] == parent["row_date"]
            and row.get("raw_complete")
        ),
        None,
    )
    if latest is None:
        return None
    readings = [latest]
    if latest.get("subpool_directory"):
        if not scan.get("complete"):
            return None
        available = {
            (row["subpool"], row["observed_at"]): row
            for row in visual.get("subpool_observations", ())
            if row["group"] == parent["name"]
            and same_scan_version(row, latest)
            and row["row_date"] == latest["row_date"]
        }
        readings = [available[tuple(leaf)] for leaf in scan["component_leaves"]]
    # Keep the roster order, including non-hits. For a directory, walk its
    # attested complete child rosters in directory order.
    selected = {_component_key(card, card.get("subpool")): card for card in cards}
    members = []
    version = latest["version"][1]
    rows = (
        (raw, reading.get("subpool"))
        for reading in readings
        for raw in reading["raw_members"]
    )
    for position, (raw, subpool) in enumerate(rows, start=1):
        card = selected.get(_component_key(raw, subpool))
        verified = (
            card is not None
            and card.get("proxy_mode") != "inverse_long"
            and raw["removed"] is False
            and raw.get("withdrawn") is not True
            and raw["data_date"] == card["data_date"]
            and strength_score(raw.get("strength"))
            == strength_score(card["local_strength"])
            and bool(raw.get("source"))
        )
        members.append(
            (
                card
                if verified
                else {
                    key: raw.get(key)
                    for key in (
                        "code",
                        "instrument_id",
                        "market",
                        "instrument_type",
                        "data_date",
                    )
                }
            )
            | {
                "state": "verified" if verified else "pending",
                "removed": raw.get("removed"),
                "class_page_version": version,
                "class_page_strength": raw.get("strength") if verified else None,
                "class_page_position": position,
                "class_page_source": raw.get("source"),
            }
        )
    if not members:
        return None
    return {
        "group": parent["name"],
        "state": "verified",
        "version": edition,
        "source": latest["source"],
        "observed_at": max((row["observed_at"] for row in readings), key=instant),
        "component_page": {
            "kind": "class_components",
            "group": parent["name"],
            "version": version,
            "column": "强度",
            "direction": direction,
            "report_date": visual["report_date"],
        },
        "members": members,
    }


def _reader_projection(visual, captured, revision, frame_hashes, *, btc_snapshot=None):
    board = visual["board"] or {}
    day, cutoff = visual["report_date"], visual["cutoff"]
    targets = board.get("calendar_targets", {})
    proofs = board.get("calendar_proofs", {})
    invalidated = sorted(
        {
            *board.get("withdrawn_calendar_families", ()),
            *board.get("conflicting_calendar_families", ()),
        }
    )
    version = board.get("page_timestamp")
    source = (
        board.get("page_evidence") or board.get("head_evidence") or board.get("source")
    )
    evidence, instruments = {}, []
    pending = {
        name: "board_withdrawn"
        for name in (captured or {}).get("classes", {})
        if any(
            gap["reason"] == "board_withdrawn"
            for gap in _capture_status(captured, name, instant(cutoff))[1]
        )
    }
    parents = []
    projection = {
        "date": day,
        "revision": revision,
        "cutoff": cutoff,
        "board_date": None,
        "board_version": version,
        "selection_mode": "threshold-v1",
        "long": [],
        "short": [],
        "signal_search": {"component_pages": []},
    }
    for parent in board.get("rows", []):
        name = parent["name"]
        if name in pending:
            continue
        if not board.get("complete") and (
            not parent.get("source")
            or not valid_day(parent.get("row_date"))
            or strength_score(parent.get("strength")) is None
        ):
            pending[name] = "board_row_unverified"
            continue
        row = {
            key: parent[key]
            for key in (
                "name",
                "market",
                "strength",
                "temperature",
                "signals",
                "indicator",
                "row_date",
                "observed_at",
                "source",
            )
            if key in parent
        }
        if row_source := row.get("source"):
            row["source_sha256"] = frame_hashes.get(row_source.partition("#")[0])
        parents.append(row)
    for direction in ("long", "short"):
        ordered = sorted(
            (
                row
                for row in parents
                if strength_meets_direction(row.get("strength"), direction)
            ),
            key=lambda row: strength_score(row["strength"]),
            reverse=direction == "long",
        )
        for index, parent in enumerate(ordered):
            name = parent["name"]
            btc = _btc_class(parent)
            group_parent = parent
            if btc:
                scan = _btc_snapshot_scan(btc_snapshot)
                reason = None if scan.get("complete") else "partial_coverage"
                if btc_snapshot is not None:
                    group_parent = parent | {
                        "strength": btc_snapshot["strength"],
                        "row_date": btc_snapshot["data_date"],
                    }
            else:
                scan = visual["classes"].get(name, {})
                status, gaps = _capture_status(captured, name, instant(cutoff))
                reason = _class_reason(parent, scan, status, gaps, targets)
            if reason:
                pending[name] = reason
                parent["state"] = "pending"
                if text(parent.get("source")):
                    parent["board_state"] = "verified"
            group, details = _direction_group(group_parent, scan, reason)
            if btc:
                group["class_source"] = "daily_class_json"
                for card in group["direct"]:
                    card["class_source"] = group["class_source"]
            group["seat"] = index + 1
            projection[direction].append(group)
            page = None if btc else _component_page(
                visual, parent, scan, direction, version, group["direct"]
            )
            if page is not None:
                projection["signal_search"]["component_pages"].append(page)
            prefix = f"/{direction}/{index}"
            for field in ("board_strength", "coverage"):
                # _materialize verifies inverse subpool membership from raw frames.
                if field == "coverage" and any(
                    card.get("proxy_mode") == "inverse_long" for card in group["direct"]
                ):
                    continue
                _add_proof(
                    evidence,
                    f"{prefix}/{field}",
                    group[field],
                    scan.get("source") if btc or field == "coverage"
                    else parent.get("source"),
                    version,
                    group["data_date"],
                    name,
                    "BOARD",
                    observed_at=(
                        scan.get("observed_at") if btc or field == "coverage"
                        else parent["observed_at"]
                    ),
                )
            for offset, ((candidate, fact), card) in enumerate(
                zip(details, group["direct"])
            ):
                path = f"{prefix}/direct/{offset}"
                for field in ("local_strength", "signal_events", "trend"):
                    _add_proof(
                        evidence,
                        f"{path}/{field}",
                        card[field],
                        fact.get("detail_source") or fact.get("source"),
                        version,
                        card["data_date"],
                        card["instrument_id"],
                        card["market"],
                        card["instrument_type"],
                        observed_at=fact.get("observed_at"),
                    )
                instruments.append(
                    {
                        "id": card["instrument_id"],
                        "code": card["code"],
                        "group": name,
                        "market": card["market"],
                        "instrument_type": card["instrument_type"],
                        "data_day": card["data_date"],
                        "data_date": card["data_date"],
                        "current": card["trend"],
                        "labels": card["signal_events"],
                        "previous": None,
                        "detail_source": fact.get("detail_source"),
                        "state": "已触发" if card["watch_eligible"] else "待核",
                        "relationship": "直属",
                        "direction": candidate["direction"],
                        "path": candidate["path"],
                        "projection_path": path,
                        "selected_new_position": card["watch_eligible"],
                        "channel": candidate["channel"]
                        if card["watch_eligible"]
                        else "read_only",
                    }
                )
    projection["collection"] = {
        "targets": targets | dict.fromkeys(invalidated),
        "target_evidence": proofs | {key: {"state": "unknown"} for key in invalidated},
        "evidence": evidence,
        "parent_board": {
            "state": "verified" if source else "pending",
            "source": source,
            "version": version,
            "data_date": None,
            "group": board.get("group"),
            "temperature_schema": 1,
            "observed_at": board.get("observed_at"),
            "report_date": day,
            "complete": board.get("complete", False),
            "row_count": len(parents),
            "groups": parents,
        },
        "worklist": [
            {
                "path": path,
                "market": proof["market"],
                "target_date": targets.get(proof["market"]),
            }
            for path, proof in evidence.items()
        ],
        "pending_classes": pending,
    }
    return projection, instruments


def build_report_inputs(
    reports_root,
    evidence_root,
    output,
    *,
    day,
    cutoff,
    launch,
    launched_at,
    revision,
    release,
    source_release,
    calendar=None,
):
    """Create a new staging tree and return its report-day/revision directory.

    The caller supplies the pinned daily-report skill on the import path and an
    absent output path under a private directory. Optional calendar evidence
    uses the existing targets/target_evidence shape with acquired_at per proof.
    """
    from collection import component_observations
    from hourly_visual import export_visual_evidence

    reports_root, evidence_root, output = map(
        Path, (reports_root, evidence_root, output)
    )
    if (
        not valid_day(day)
        or not REVISION.fullmatch(revision)
        or not all(
            re.fullmatch(r"[0-9a-f]{40}", value) for value in (release, source_release)
        )
        or output.absolute() != output.parent.resolve() / output.name
    ):
        raise ValueError("invalid report capture identity or output directory")
    if os.path.lexists(output):
        raise FileExistsError(output)
    cutoff_at = instant(cutoff)
    if cutoff_at is None:
        raise ValueError("report cutoff must be zoned")
    capture = daily_class_store.read_committed_capture(reports_root, evidence_root, day)
    pool = {
        kind: sorted(
            (
                row
                for row in capture["pool"].get(kind, ())
                if instant(row["observed_at"]) <= cutoff_at
            ),
            key=lambda row: (instant(row["observed_at"]), json_bytes(row)),
        )
        for kind in POOL_KINDS
        if kind != "held_observations"
    }
    args = SimpleNamespace(
        day=day,
        cutoff=cutoff,
        launch=launch,
        launched_at=launched_at,
        input=None,
        pool_input=daily_pool_dir(evidence_root, day),
        output=None,
    )
    visuals = export_visual_evidence(args, writer_pool=pool, calendar=calendar or {})
    blobs, originals, aliases = _retain_frames(
        visuals,
        capture["verified_frames"],
        reports_root,
        evidence_root,
        day,
        revision,
        cutoff_at,
    )
    visuals = _rewrite_frames(visuals, aliases) | {
        "revision": revision,
        "release": release,
        "source_release": source_release,
    }
    frame_hashes = {row["path"]: row["sha256"] for row in originals}
    btc_snapshot = _btc_snapshot(capture["daily_json"], visuals["board"], cutoff_at)
    btc_snapshot = _apply_btc_publication_calendar(btc_snapshot, visuals["board"], day)
    projection, instruments = _reader_projection(
        visuals,
        capture["daily_json"],
        revision,
        frame_hashes,
        btc_snapshot=btc_snapshot,
    )
    documents = {
        "visual-session.json": visuals,
        "visual-originals.json": {
            "report_date": day,
            "revision": revision,
            "cutoff": visuals["cutoff"],
            "source_release": source_release,
            "records": originals,
        },
        "board-acquisition.json": visuals["board_acquisition"],
        "reader-projection.json": projection,
        "fees.json": {"total": 0},
    }
    if btc_snapshot is not None:
        documents["class-snapshots.json"] = {
            "report_date": day, "revision": revision, "cutoff": visuals["cutoff"],
            "classes": {"BTC": btc_snapshot},
        }
    components = component_observations(projection)
    if components.get("records"):
        documents["component-observations.json"] = components
    files = {name: json_bytes(value) for name, value in documents.items()}
    artifacts = files | blobs
    sources = {name: name for name in artifacts if name not in SOURCES.values()}
    sources.update(SOURCES)
    digests = {
        key: sha256(artifacts[name]).hexdigest() for key, name in sources.items()
    }
    files["selection-draft.json"] = json_bytes(
        {
            "report_date": day,
            "revision": revision,
            "cutoff": visuals["cutoff"],
            "source": {"commit": source_release},
            "sources": sources,
            "source_sha256": digests,
            "projection_sha256": digests["reader-projection.json"],
            "instruments": instruments,
            "field_records": {},
        }
    )
    files.update(_held_exit_files(
        capture, reports_root, evidence_root, day, cutoff_at, revision, source_release,
    ))
    require_private_dir(output.parent)
    with TemporaryDirectory(dir=output.parent, prefix=".report-inputs-") as temporary:
        root = Path(temporary) / "capture"
        edition = root / day / revision
        root.mkdir(mode=0o700)
        edition.parent.mkdir(mode=0o700)
        edition.mkdir(mode=0o700)
        if blobs:
            (edition.parent / "frames").mkdir(mode=0o700)
        for name, raw in files.items():
            write_capture_bytes(edition / name, raw)
        for name, raw in blobs.items():
            write_capture_bytes(edition.parent / name, raw)
        os.rename(root, output)
    return output / day / revision
