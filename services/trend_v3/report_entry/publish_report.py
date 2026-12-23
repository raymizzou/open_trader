"""Publish one certified daily revision from an independently retained capture."""

import argparse
import fcntl
import json
import os
import re
import stat
from contextlib import contextmanager
from datetime import UTC, date, datetime
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from build_input import freeze_observations, uses_btc_snapshot
from collection import (
    dated_projection, recorded_instrument_heat, target_dates, verified_market_days,
)
from entry_groups import render as group_reader
from entry_groups import sort_key
from html_dom import Parser
from render_report import TEMPLATE_PATH, instrument_sections, render
from trend_v3.favorite_heat import (
    Favorites, canonical_market, instrument_key, read_heat, read_retained_heat, retained_payload,
    source_filename, target_inventory,
)
from trend_v3.kelly_paper_source import FrozenReport
from trend_v3.kelly_report import report_kelly
from trend_v3.paper_authority import (
    HEX_SHA,
    REVISION,
    latest_report,
    private_bytes,
    read_json,
    require_private_dir,
    strict_json,
)
from trend_v3.paper_calendar import (
    CALENDAR_FILE, acquire_calendar, verified_calendars,
)
from trend_v3.paper_entry import encode
from trend_v3.paper_evidence import TAIPEI, day, instant
from trend_v3.paper_exit import (
    OBSERVATIONS, frame_reference, freeze_exits, observation_refs, public_exits,
    stock_origins,
)
from trend_v3.paper_facts import retained_bridge
from trend_v3.paper_futu import FutuPaperBroker
from trend_v3.paper_report import atomic_private, prepare_report_evidence, read_favorite_display
from trend_v3.paper_store import retained_holdings

INPUTS = ("reader-projection.json", "selection-draft.json", "fees.json")
INTERSECTIONS = "signal-evidence-index.json"
STRUCTURED_SOURCES = {"board-acquisition.json", "visual-session.json"}
OWN_HEAT_SOURCE = "observed-candidates.json"
FAVORITE_TARGETS = "favorite-targets.json"
FAVORITE_CONTROL = "favorite-control.json"
FAVORITE_OBSERVATIONS = "favorite-observations.json"
FAVORITE_SOURCES = "favorite-sources/"


def write_json(path, body):
    atomic_private(path, encode(body).encode())


@contextmanager
def report_lock(root, report_day):
    claims = root / ".claims"
    claims.mkdir(mode=0o700, exist_ok=True)
    require_private_dir(claims)
    claim = claims / report_day
    path = claims / f".official-publisher-{report_day}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "a") as guard:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise ValueError("official report lock is not private")
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("report day is locked") from None
        owner, receipt = claim / "owner", claim / "official-publisher.json"
        try:
            claim.mkdir(mode=0o700)
        except FileExistsError:
            try:
                require_private_dir(claim)
                record = read_json(receipt)
                token = private_bytes(owner)
                if not re.fullmatch(rb"[0-9a-f]{32}", token) or (
                    record != publisher_claim(report_day, token)
                ):
                    raise ValueError("publisher identity mismatch")
            except (OSError, TypeError, UnicodeError, ValueError):
                raise ValueError("report day is locked") from None
        else:
            token = os.urandom(16).hex().encode()
            atomic_private(owner, token)
            write_json(receipt, publisher_claim(report_day, token))
        try:
            yield
        finally:
            try:
                owns_claim = private_bytes(owner) == token and (
                    read_json(receipt) == publisher_claim(report_day, token)
                )
            except (OSError, ValueError):
                owns_claim = False
            if owns_claim:
                receipt.unlink()
                owner.unlink()
                claim.rmdir()


def publisher_claim(report_day, token):
    return {
        "schema": "trend-v3-official-publisher/v1",
        "date": report_day,
        "owner": token.decode("ascii"),
    }


def source_path(source, reference):
    if not isinstance(reference, str):
        raise ValueError("invalid retained source reference")
    raw = reference.split("#", 1)[0]
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts or path.as_posix() != raw:
        raise ValueError("retained source reference escapes this capture")
    if path.parts[:1] == ("_evidence",):
        path = Path(*path.parts[1:])
    report_day, revision = source.parent.name, source.name
    if path.parts[:2] == (report_day, revision):
        path = Path(*path.parts[2:])
    if path.parts[:1] == (report_day,):
        if len(path.parts) == 2 and path.suffix == ".json":
            return source.parent / path.name, path.name
        path = Path(*path.parts[1:])
        if path.parts[:1] != ("frames",):
            raise ValueError("retained source is outside the capture revision")
    if path.parts[:1] == ("frames",) and len(path.parts) > 1:
        return source.parent / path, path.as_posix()
    if len(path.parts) == 1 and path.suffix == ".json":
        return source / path, path.name
    raise ValueError("unsupported retained source reference")


def frame_name(reference, report_day):
    if not isinstance(reference, str):
        return None
    raw = reference.split("#", 1)[0]
    if not (raw.startswith("frames/") or "/frames/" in raw):
        return None
    path = Path(raw)
    if (
        path.is_absolute()
        or ".." in path.parts
        or path.as_posix() != raw
        or "\\" in raw
        or any(character.isspace() for character in raw)
    ):
        raise ValueError("retained frame path escapes this capture")
    if path.parts[:1] == ("_evidence",):
        path = Path(*path.parts[1:])
    if path.parts[:1] == (report_day,):
        path = Path(*path.parts[1:])
    if path.parts[:1] != ("frames",) or len(path.parts) < 2:
        raise ValueError("retained frame path is outside this report day")
    return path.as_posix()


def frame_parts(value):
    """Split visual mapping provenance that cites multiple local frames."""
    if value.startswith("frames/") and " + " in value:
        parts = value.split(" + ")
        if all(part.startswith("frames/") for part in parts):
            return parts
    return [value]


def frame_references(value, report_day):
    if isinstance(value, str):
        for part in frame_parts(value):
            if name := frame_name(part, report_day):
                yield name, None
    elif isinstance(value, dict):
        if "sha256" in value:
            for field in ("path", "source"):
                if name := frame_name(value.get(field), report_day):
                    yield name, value["sha256"]
        for child in value.values():
            yield from frame_references(child, report_day)
    elif isinstance(value, list):
        for child in value:
            yield from frame_references(child, report_day)


def retain_frames(source, originals):
    pending = [raw for name, raw in originals.items() if name.endswith(".json")]
    while pending:
        for name, expected in frame_references(
            strict_json(pending.pop()), source.parent.name
        ):
            if name not in originals:
                raw = private_bytes(source.parent / name)
                originals[name] = raw
                if name.endswith(".json"):
                    pending.append(raw)
            if expected is not None and sha256(originals[name]).hexdigest() != expected:
                raise ValueError(f"retained frame bytes do not match: {name}")


def indexed_frames(capture, aliases):
    names = {
        name: digest
        for name, digest in capture["files"].items()
        if name.startswith("frames/")
    }
    if not isinstance(aliases, dict) or aliases.keys() - names.keys():
        raise ValueError("unrecognized formal frame alias")
    result = {aliases.get(name, name): digest for name, digest in names.items()}
    if len(result) != len(names) or any(
        frame_name(name, capture["date"]) != name for name in result
    ):
        raise ValueError("ambiguous formal frame paths")
    return result


def capture_record(directory):
    record = read_json(directory / "revision-source.json")
    return record, record.pop("frame_archive", {})


def verify_archived_evidence(directory, capture, aliases):
    """Verify the formal references and required archived originals."""
    index = directory.parent
    frames = indexed_frames(capture, aliases)
    documents = [
        path for path in directory.glob("*.json")
        if path.name not in {FAVORITE_TARGETS, FAVORITE_CONTROL, FAVORITE_OBSERVATIONS}
        and not path.name.startswith("held-exit-")
    ]
    documents.extend(index / name for name in frames if name.endswith(".json"))
    for path in documents:
        document = strict_json(private_bytes(path))
        for name, expected in frame_references(document, index.name):
            if path.name == OWN_HEAT_SOURCE:
                name = aliases.get(name, name)
            if name not in frames or (
                expected is not None and expected != frames[name]
            ):
                raise ValueError(f"formal frame is not bound to this capture: {name}")
    for name, expected in frames.items():
        try:
            matches = sha256(private_bytes(index / name)).hexdigest() == expected
        except FileNotFoundError:
            matches = False
        if not matches:
            raise ValueError(f"formal frame bytes are missing or changed: {name}")
    favorite_files = {
        name for name in capture["files"] if name.startswith(FAVORITE_SOURCES)
    } | {FAVORITE_TARGETS, FAVORITE_CONTROL, FAVORITE_OBSERVATIONS}
    for name in (
        STRUCTURED_SOURCES | favorite_files | {OWN_HEAT_SOURCE, "date-fallback.json"}
        | {name for name in capture["files"] if name.startswith("held-exit-")}
    ) & capture["files"].keys():
        try:
            matches = (
                sha256(private_bytes(directory / name)).hexdigest()
                == capture["files"][name]
            )
        except FileNotFoundError:
            matches = False
        if not matches:
            raise ValueError(f"formal structured source is missing or changed: {name}")


def archive_names(index, revision, capture):
    bound = {}
    aliases = {}
    for name, expected in indexed_frames(capture, {}).items():
        try:
            observed = sha256(private_bytes(index / name)).hexdigest()
        except FileNotFoundError:
            continue
        if observed == expected:
            continue
        if not bound:
            for directory in index.iterdir():
                if (
                    not REVISION.fullmatch(directory.name)
                    or not (directory / "revision-source.json").exists()
                ):
                    continue
                info = read_json(directory / "report-verification.json")
                if (
                    info.get("status") != "reader_verified"
                    or info.get("report_date") != index.name
                    or info.get("revision") != directory.name
                ):
                    raise ValueError("earlier frame archive lacks report verification")
                earlier, earlier_aliases = capture_record(directory)
                archived = indexed_frames(earlier, earlier_aliases)
                for path, digest in archived.items():
                    if bound.setdefault(path, digest) != digest:
                        raise ValueError(
                            f"earlier frame archive is inconsistent: {path}"
                        )
        if bound.get(name) != observed:
            raise ValueError(
                f"existing frame bytes lack matching archive evidence: {name}"
            )
        aliases[name] = f"frames/{revision}/{name.removeprefix('frames/')}"
    indexed_frames(capture, aliases)
    return aliases


def rebind_frames(value, report_day, aliases):
    if not aliases:
        return value
    if isinstance(value, str):
        if len(parts := frame_parts(value)) > 1:
            return " + ".join(rebind_frames(part, report_day, aliases) for part in parts)
        if (name := frame_name(value, report_day)) in aliases:
            path, separator, locator = value.partition("#")
            return path.removesuffix(name) + aliases[name] + separator + locator
    elif isinstance(value, dict):
        return {
            key: rebind_frames(child, report_day, aliases)
            for key, child in value.items()
        }
    elif isinstance(value, list):
        return [rebind_frames(child, report_day, aliases) for child in value]
    return value


def structured_references(value):
    if isinstance(value, dict):
        source = value.get("source")
        if isinstance(source, str) and source.partition("#")[0] in STRUCTURED_SOURCES:
            yield source.partition("#")[0]
        for child in value.values():
            yield from structured_references(child)
    elif isinstance(value, list):
        for child in value:
            yield from structured_references(child)


def read_structured_source(source, name, cutoff, release):
    found = []
    paths = (source / name, source.parent / name)
    for path in paths:
        try:
            found.append(private_bytes(path))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return None, "unreadable"
    if not found:
        return None, "missing"
    if len(set(found)) > 1:
        return None, "capture_mismatch"
    raw = found[0]
    try:
        document = strict_json(raw)
    except (UnicodeError, ValueError):
        return None, "unreadable"
    date = source.parent.name
    if not isinstance(document, dict) or (
        document.get("report_date") != date
        or document.get("revision", source.name) != source.name
        or document.get("source_release", release) != release
        or ("cutoff" in document and instant(document["cutoff"]) != cutoff)
    ):
        return None, "capture_mismatch"
    if "observed_at" in document:
        observed = instant(document["observed_at"])
        if (
            observed is None
            or observed > cutoff
        ):
            return None, "capture_mismatch"
    elif "cutoff" not in document:
        return None, "capture_mismatch"
    return raw, None


def bind_held_calendar(source, originals, projection, source_release, cutoff, *, root=None):
    from trend_v3.paper_held_window import WINDOW_FILE, verified_window

    window_start = None
    if (source / WINDOW_FILE).exists():
        raw_window = private_bytes(source / WINDOW_FILE)
        window_start = verified_window(
            strict_json(raw_window), projection["date"], source.name, source_release, root=root
        )
        originals[WINDOW_FILE] = raw_window
        collection = dict(projection.get("collection", {}))
        collection["held_window"] = {
            "sha256": sha256(raw_window).hexdigest(),
            "source_revision": source.name, "source_release": source_release,
        }
        projection = projection | {"collection": collection}
    path = source / CALENDAR_FILE
    try:
        raw = private_bytes(path)
    except FileNotFoundError:
        return projection
    try:
        calendars = verified_calendars(
            strict_json(raw), projection["date"], source.name, source_release, cutoff,
            window_start=window_start,
        )
    except (KeyError, TypeError, ValueError):
        calendars = {}
    originals[CALENDAR_FILE] = raw
    collection = dict(projection.get("collection", {}))
    targets = dict(collection.get("targets", {}))
    proofs = dict(collection.get("target_evidence", {}))
    expected_dates = target_dates(
        projection["date"],
        {market: proof for market, proof in calendars.items() if proof is not None},
    )
    for market, proof in calendars.items():
        expected = expected_dates.get(market)
        if expected is not None and any(
            current not in (None, expected)
            for label, current in targets.items()
            if canonical_market(label) == market
        ):
            expected = None
        targets[market] = expected
        if expected is None:
            proofs.pop(market, None)
        else:
            proofs[market] = proof
    collection.update(
        targets=targets, target_evidence=proofs,
        held_market_calendar={
            "sha256": sha256(raw).hexdigest(), "source_revision": source.name,
            "source_release": source_release,
        },
    )
    return projection | {"collection": collection}


def read_capture(source, source_release, visuals, *, root=None):
    originals = {name: private_bytes(source / name) for name in INPUTS}
    projection, draft, _ = (strict_json(originals[name]) for name in INPUTS)
    report_day, old = source.parent.name, source.name
    cutoff = instant(projection.get("cutoff"))
    if (
        not day(report_day)
        or not REVISION.fullmatch(old)
        or projection.get("date") != report_day
        or draft.get("report_date", draft.get("date")) != report_day
        or draft.get("revision", old) != old
        or projection.get("revision", old) != old
        or cutoff is None
        or draft.get("cutoff") != projection["cutoff"]
    ):
        raise ValueError("retained capture date, revision or cutoff does not match")
    if "paper_entry" in projection:
        raise ValueError("a report capture cannot supply paper holdings")
    if not isinstance(strict_json(originals["fees.json"]), dict):
        raise ValueError("retained fees evidence must be an object")
    proof_path = source / "report-verification.json"
    expected_release = draft.get("source", {}).get("commit")
    if proof_path.exists():
        proof = read_json(proof_path)
        certified_release = proof.get("source", {}).get("commit")
        if expected_release not in (None, certified_release) or (
            proof.get("report_date") != report_day
            or proof.get("revision") != old
            or proof.get("cutoff", projection["cutoff"]) != projection["cutoff"]
            or proof.get("projection_sha256")
            != sha256(originals[INPUTS[0]]).hexdigest()
            or proof.get("fees_sha256") != sha256(originals["fees.json"]).hexdigest()
        ):
            raise ValueError("retained capture verification does not match")
        expected_release = certified_release
    if not HEX_SHA.fullmatch(source_release) or expected_release not in (
        None,
        source_release,
    ):
        raise ValueError("retained capture release does not match")

    references = {}
    for key, reference in draft.get("sources", {}).items():
        digest = draft.get("source_sha256", {}).get(key)
        if digest is not None:
            references[reference] = digest
    for proof in (
        *draft.get("field_records", {}).values(),
        *draft.get("field_sources", {}).values(),
    ):
        reference = proof.get("source", proof.get("path"))
        if reference and proof.get("sha256"):
            digest = references.setdefault(reference, proof["sha256"])
            if digest != proof["sha256"]:
                raise ValueError("inconsistent digest for retained capture source")
    renamed_sources = {}
    for reference, digest in references.items():
        path, name = source_path(source, reference)
        try:
            raw = private_bytes(path)
        except FileNotFoundError:
            if path.parent != source:
                raise
            # Older captures used day-level sidecars for bare source names.
            raw = private_bytes(source.parent / name)
        if sha256(raw).hexdigest() != digest or originals.get(name, raw) != raw:
            raise ValueError("retained capture source bytes do not match")
        originals[name] = raw
        renamed_sources[reference] = name + (
            "#" + reference.split("#", 1)[1] if "#" in reference else ""
        )
    projection = bind_held_calendar(
        source, originals, projection, source_release, cutoff, root=root
    )
    exit_gap = None
    if (source / OBSERVATIONS).exists():
        try:
            raw = private_bytes(source / OBSERVATIONS)
            exit_refs = observation_refs(strict_json(raw))
        except (KeyError, OSError, TypeError, ValueError):
            exit_gap = "held_exit_observations_unverified"
            exit_refs = {}
        else:
            originals[OBSERVATIONS] = raw
        for name, digest in exit_refs.items():
            try:
                original = private_bytes(source / name)
            except (OSError, ValueError):
                continue
            if sha256(original).hexdigest() == digest:
                if name in originals and originals[name] != original:
                    raise ValueError("conflicting held exit capture source")
                originals[name] = original
                try:
                    frame, frame_sha = frame_reference(strict_json(original))
                    image = private_bytes(source / frame)
                except (KeyError, OSError, TypeError, ValueError):
                    continue
                if sha256(image).hexdigest() == frame_sha:
                    if frame in originals and originals[frame] != image:
                        raise ValueError("conflicting held exit frame")
                    originals[frame] = image
    if (source / INTERSECTIONS).exists():
        originals[INTERSECTIONS] = private_bytes(source / INTERSECTIONS)
    for name in visuals:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*\.json", name) or name in (
            *INPUTS,
            INTERSECTIONS,
            "selection-evidence.json",
            "report-verification.json",
            FAVORITE_TARGETS, FAVORITE_CONTROL, FAVORITE_OBSERVATIONS, "favorite-display.json",
            OWN_HEAT_SOURCE, "date-fallback.json",
        ):
            raise ValueError("invalid component score filename")
        originals[name] = private_bytes(source / name)
    source_names = {
        name
        for filename, raw in originals.items()
        if filename.endswith(".json")
        for name in structured_references(strict_json(raw))
    }
    gaps = [] if INTERSECTIONS in originals else ["signal_evidence_index_missing"]
    if exit_gap:
        gaps.append(exit_gap)
    for name in sorted(source_names):
        raw, reason = read_structured_source(source, name, cutoff, source_release)
        if reason is not None:
            gaps.append(f"{name}:{reason}")
        elif originals.get(name, raw) != raw:
            gaps.append(f"{name}:capture_mismatch")
        else:
            # Archival only. Qualification continues to use the declared frozen inputs.
            originals[name] = raw
    retain_frames(source, originals)
    capture = {
        "source_release": source_release,
        "source_revision": old,
        "date": report_day,
        "cutoff": projection["cutoff"],
        "files": {name: sha256(raw).hexdigest() for name, raw in originals.items()},
        "component_scores": visuals,
        "evidence_gaps": gaps,
    }
    return capture, originals, projection, draft, renamed_sources


def bind_index(raw, capture, revision):
    document = strict_json(raw)
    for item in (document, *document.get("certified_intersections", [])):
        if any(
            item.get(key, value) != value
            for key, value in (
                ("report_date", capture["date"]),
                ("revision", capture["source_revision"]),
                ("cutoff", capture["cutoff"]),
            )
        ):
            raise ValueError("retained visual index is from a different capture")
        if "revision" in item:
            item["revision"] = revision
    return document


def reader_positions(projection):
    presented, _ = dated_projection(projection)
    positions = {}
    for direction in ("short", "long"):
        for group_index, group in enumerate(presented.get(direction, ())):
            cards = (
                asset
                for section in instrument_sections(group, direction)
                for asset in section
            )
            for position, asset in enumerate(cards):
                for path in asset["_source_paths"]:
                    positions[f"/{direction}/{group_index}/{path}"] = position
    return positions


def reader_order(row, positions):
    _, direction, group, *_ = row["projection_path"].split("/")
    qualified = row["state"] == "qualified"
    return (
        direction == "long",
        int(group),
        not qualified,
        sort_key(row) if qualified else (),
        positions.get(row["projection_path"], len(positions)) if qualified else 0,
    )


def freeze_for_publication(directory, projection, selection, *, visual_paths):
    frozen = freeze_observations(
        directory, projection, selection, visual_paths=visual_paths
    )
    positions = reader_positions(projection)
    frozen["observations"].sort(key=lambda row: reader_order(row, positions))
    return frozen


def verify_reader(body, report_day, rows):
    tree = Parser(body).root
    [navigation] = tree.all("nav")
    [timestamp] = tree.all("time")
    if (
        [node.attrs.get("href") for node in navigation.all("a")]
        != ["#short", "#long", "#simulation", "#kelly"]
        or timestamp.attrs.get("datetime") != report_day
        or any(
            node.tag in {"script", "iframe", "object", "embed", "link", "form"}
            or any(key.startswith("on") or key == "src" for key in node.attrs)
            or ("href" in node.attrs and not node.attrs["href"].startswith("#"))
            for node in tree.all()
        )
        or re.search(r"\bhttps?://|url\(|@import|/Users/|_evidence|实盘|#live|live-title", body)
        or any(node.attrs.get("id") == "live" for node in tree.all())
    ):
        raise ValueError("daily reader failed template and privacy checks")
    expected = [
        (row["direction"], row["group"], row["code"], row["name"])
        for row in rows
        if row["state"] == "qualified"
    ]
    actual = []
    for direction in ("short", "long"):
        [section] = [
            node for node in tree.all("section") if node.attrs.get("id") == direction
        ]
        for group in section.all("details", "class-row"):
            [name] = group.all(cls="class-name")
            [positive] = group.all(cls="entry-positive")
            for heading in positive.all("h4", "reader-name"):
                code, _, label = heading.text().partition(" ·")
                actual.append(
                    (direction, name.text().strip(), code.strip(), label.strip())
                )
    if list(dict.fromkeys(expected)) != actual:
        raise ValueError("daily reader and frozen openable inventory do not match")


def freeze_candidate(
    stage, capture, originals, projection, draft, names, revision, release, aliases,
    *, root=None,
):
    report_day = capture["date"]
    directory = stage / "reports/_evidence" / report_day / revision
    directory.mkdir(mode=0o700, parents=True)
    for name, raw in originals.items():
        if name in {INPUTS[0], INPUTS[1], INTERSECTIONS}:
            continue
        base = directory.parent if name.startswith("frames/") else directory
        path = base / aliases.get(name, name)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if aliases and name.endswith(".json") and not (
            name.startswith("held-exit-") or name in {FAVORITE_TARGETS, FAVORITE_CONTROL, FAVORITE_OBSERVATIONS, OWN_HEAT_SOURCE}
            or name.startswith(FAVORITE_SOURCES)
        ):
            document = strict_json(raw)
            if name in capture["component_scores"]:
                rebound = rebind_frames(document, report_day, aliases)
                if rebound != document:
                    write_json(path, rebound)
                    continue
            references = frame_references(document, report_day)
            if any(frame in aliases for frame, _ in references):
                # Keep original receipt bytes and its verified digest together.
                raise ValueError(
                    f"a retained original JSON has a frame collision: {name}"
                )
        atomic_private(path, raw)
    if INTERSECTIONS in originals:
        write_json(
            directory / INTERSECTIONS,
            rebind_frames(
                bind_index(originals[INTERSECTIONS], capture, revision),
                report_day,
                aliases,
            ),
        )
    write_json(
        directory / INPUTS[0],
        rebind_frames(
            projection | {"revision": revision},
            report_day,
            aliases,
        ),
    )
    draft = draft | {
        "date": report_day,
        "revision": revision,
        "source": {"commit": release},
    }
    if "projection_sha256" in draft:
        if draft["projection_sha256"] != capture["files"][INPUTS[0]]:
            raise ValueError("original capture projection digest does not match")
        draft["projection_sha256"] = sha256(
            private_bytes(directory / INPUTS[0])
        ).hexdigest()
    for key, reference in draft.get("sources", {}).items():
        draft["sources"][key] = names.get(reference, reference)
    for key, field in (("field_records", "source"), ("field_sources", "path")):
        for proof in draft.get(key, {}).values():
            if proof.get(field) in names:
                path = names[proof[field]]
                proof[field] = (
                    f"{report_day}/{revision}/{path}"
                    if key == "field_records"
                    else path
                )
    write_json(directory / INPUTS[1], rebind_frames(draft, report_day, aliases))
    selection = prepare_report_evidence(
        stage,
        report_day,
        revision,
        release,
        exit_builder=(
            partial(
                freeze_exits, root,
                capture={"revision": capture["source_revision"],
                         "source_release": capture["source_release"]},
            ) if root else None
        ),
        observation_builder=partial(
            freeze_for_publication,
            visual_paths=[directory / name for name in capture["component_scores"]],
        ),
    )
    return directory, selection


def prepare_candidate(
    stage,
    capture,
    originals,
    projection,
    draft,
    names,
    revision,
    release,
    aliases,
    holdings,
    allow_retained,
    *,
    root,
):
    directory, selection = freeze_candidate(
        stage, capture, originals, projection, draft, names, revision, release, aliases,
        root=root,
    )
    report_day = capture["date"]
    projection = read_json(directory / INPUTS[0])
    frozen = read_json(directory / "selection-evidence.json")
    rows = frozen["daily_bridge"]["observations"]
    cutoff = instant(capture["cutoff"])
    scope = FrozenReport(projection, frozen, selection | {
        "report_date": report_day, "revision": revision, "cutoff": capture["cutoff"],
        "source": {"commit": release}, "report_sha256": None,
    })
    kelly = report_kelly(root, directory, scope, cutoff)
    heat = None
    display_info = {}
    target_days = None
    if FAVORITE_TARGETS in originals:
        heat, target_days = favorite_projection(
            capture, originals, projection, rows, holdings, release, allow_retained
        )
        path = directory / "favorite-display.json"
        write_json(
            path,
            {
                "date": report_day,
                "revision": revision,
                "cutoff": capture["cutoff"],
                "heat": {"|".join(key): values for key, values in heat.items()},
                "target_days": {
                    "|".join(key): value for key, value in target_days.items()
                },
            },
        )
        display_info["favorite_display_sha256"] = sha256(
            private_bytes(path)
        ).hexdigest()
    exits = public_exits(frozen.get("held_exits", {}).get("rows", []))
    if exits and holdings is None:
        holdings = retained_holdings(root, report_day, revision, cutoff)
    if holdings is not None:
        projection["paper_entry"] = {
            "schema": "trend-v3-paper-entry.v1",
            "date": report_day,
            "report_version": revision,
            "results": [],
            "skipped": [],
            "holdings": holdings | {"report_version": revision},
        }
        if exits:
            projection["paper_entry"]["held_exits"] = exits
    body = render(
        projection,
        TEMPLATE_PATH.read_text(encoding="utf-8"),
        report_revision=revision,
        kelly=kelly,
        favorite_heat=heat,
        favorite_target_days=target_days,
        instrument_heat=recorded_instrument_heat(
            directory / INPUTS[0], projection, frame_aliases=aliases
        ),
        favorite_card_paths={
            row["projection_path"] for row in rows if row["state"] == "qualified"
        }
        if heat is not None
        else None,
    )
    prepared, _ = group_reader(body, rows, frozen=True)
    verify_reader(prepared, report_day, rows)
    reader = prepared.encode()
    atomic_private(directory / "reader-original.html", reader)
    write_json(
        directory / "report-verification.json",
        selection
        | {
            "report_date": report_day,
            "revision": revision,
            "cutoff": capture["cutoff"],
            "source": {"commit": release},
            "status": "reader_verified",
            "checks": dict.fromkeys(
                ("template", "privacy", "allowlist", "evidence_consistency"), True
            ),
            "report_sha256": sha256(reader).hexdigest(),
            "fees_sha256": capture["files"]["fees.json"],
            "evidence_gaps": capture["evidence_gaps"],
            **display_info,
        },
    )
    write_json(directory / "revision-source.json", capture | {"frame_archive": aliases})
    verify_archived_evidence(directory, capture, aliases)
    return directory


def latest_name(index):
    revisions = [path.name for path in index.iterdir() if REVISION.fullmatch(path.name)]
    return max(revisions, key=lambda name: int(name[1:]), default=None)


def current_reader_hash(reader):
    try:
        return sha256(private_bytes(reader)).hexdigest()
    except FileNotFoundError:
        return None


def finish(root, index, reader, journal, intent):
    revision = intent["revision"]
    info = read_json(index / revision / "report-verification.json")
    source = private_bytes(index / revision / "reader-original.html")
    report_day = index.name
    projection, selection, _ = latest_report(
        root,
        report_day,
        intent["release"],
        frozen_revision=revision,
    )
    retained_bridge(projection, selection, info, index.parent)
    capture, aliases = capture_record(index / revision)
    if capture != intent["capture"]:
        raise ValueError("pending publication has different capture evidence")
    verify_archived_evidence(index / revision, capture, aliases)
    read_favorite_display(index / revision, info)
    if (
        latest_name(index) != revision
        or sha256(source).hexdigest() != info["report_sha256"]
        or current_reader_hash(reader)
        not in (intent["predecessor"], info["report_sha256"])
    ):
        raise ValueError(
            "pending report publication no longer matches the current reader"
        )
    if current_reader_hash(reader) != info["report_sha256"]:
        atomic_private(reader, source)
    write_json(
        index / "latest-revision.json",
        {
            "report_date": report_day,
            "revision": revision,
        },
    )
    latest_report(root, report_day, intent["release"])
    journal.unlink()
    return info


def favorite_target_days(projection, rows, targets):
    """Bind each target to a verified day, independent of the report day."""
    by_market = verified_market_days(projection)
    days = {key: by_market.get(key[0]) for key in targets}
    for row in rows:
        key = instrument_key(row)
        if row["state"] == "qualified" and key in days:
            if row.get("target_day") != days[key] or row.get("actual_day") != days[key]:
                days[key] = None
    return days


def inventory_document(capture, projection, rows, holdings, release):
    revision = capture["source_revision"]
    report_day = date.fromisoformat(capture["date"])
    targets = target_inventory(rows, (holdings,), report_day, revision)
    days = favorite_target_days(projection, rows, targets)
    return {
        "scope": {
            "date": capture["date"],
            "edition": revision,
            "cutoff": capture["cutoff"],
        },
        "release": release,
        "capture_sha256": sha256(encode(capture).encode()).hexdigest(),
        "targets": {"|".join(key): value for key, value in sorted(targets.items())},
        "target_days": {"|".join(key): value for key, value in sorted(days.items())},
    }


def prepare_favorite_targets(root, source, release, source_release, visuals):
    if not HEX_SHA.fullmatch(release) or source.resolve(strict=True) != source:
        raise ValueError("invalid favorites capture or release")
    require_private_dir(source)
    capture, originals, projection, draft, names = read_capture(
        source, source_release, visuals, root=root
    )
    revision = capture["source_revision"]
    holdings = retained_holdings(
        root, capture["date"], revision, instant(capture["cutoff"])
    )
    with TemporaryDirectory(prefix=".favorite-targets-", dir=source) as temp:
        directory, _ = freeze_candidate(
            Path(temp),
            capture,
            originals,
            projection,
            draft,
            names,
            revision,
            release,
            {},
        )
        rows = read_json(directory / "selection-evidence.json")["daily_bridge"][
            "observations"
        ]
    inventory = inventory_document(capture, projection, rows, holdings, release)
    path = source / FAVORITE_TARGETS
    # Both preparation and collection use this one lock to avoid replacing
    # the inventory behind an already issued visual action.
    from collection import state_lock

    with state_lock(source / FAVORITE_CONTROL):
        if path.exists():
            if read_json(path) != inventory:
                raise ValueError(
                    "favorites inventory changed; retain prior intent and start a new capture"
                )
        else:
            write_json(path, inventory)
    return inventory


def retain_read_only_receipts(source, originals, extra, document):
    """Archive the structured read-only rows without rewriting their bytes."""
    pointers = document.get("retained_rows")
    if not isinstance(pointers, list):
        return []

    def read_frame(name):
        return private_bytes(source / FAVORITE_SOURCES / name)

    photos = []
    for pointer in pointers:
        raw = retained_payload(pointer, read_frame)
        if raw is None:
            continue
        try:
            row = strict_json(raw)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        name = FAVORITE_SOURCES + pointer["path"]
        originals[name] = raw
        extra[name] = pointer["sha256"]
        photos.append({"path": row.get("frame"), "sha256": row.get("sha256")})
    return photos


def add_favorite_capture(source, originals):
    try:
        originals[FAVORITE_TARGETS] = private_bytes(source / FAVORITE_TARGETS)
    except FileNotFoundError:
        return {}
    extra = {FAVORITE_TARGETS: sha256(originals[FAVORITE_TARGETS]).hexdigest()}
    for name in (FAVORITE_CONTROL, FAVORITE_OBSERVATIONS):
        try:
            originals[name] = private_bytes(source / name)
        except FileNotFoundError:
            continue
        extra[name] = sha256(originals[name]).hexdigest()
    receipts = []
    if FAVORITE_OBSERVATIONS in originals:
        try:
            document = strict_json(originals[FAVORITE_OBSERVATIONS])
            receipts.extend(
                retain_read_only_receipts(source, originals, extra, document)
            )
            records = document.get("records")
            if isinstance(records, list):
                receipts.extend(
                    record.get("source")
                    for record in records
                    if isinstance(record, dict)
                )
        except (AttributeError, ValueError):
            pass
    if FAVORITE_CONTROL in originals:
        try:
            entries = strict_json(originals[FAVORITE_CONTROL])["state"]["membership"]
            for entry in entries.values():
                receipts.extend(
                    entry.get(field) for field in ("source", "intent_source")
                )
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
    for receipt in receipts:
        if not isinstance(receipt, dict) or not source_filename(receipt.get("path")):
            continue
        name = FAVORITE_SOURCES + receipt["path"]
        try:
            raw = private_bytes(source / name)
        except (OSError, ValueError):
            continue
        if sha256(raw).hexdigest() == receipt.get("sha256"):
            originals[name] = raw
            extra[name] = receipt["sha256"]
    return extra


def favorite_basis(capture):
    return {key: value for key, value in capture.items() if key != "favorite_from"} | {
        "files": {
            name: digest
            for name, digest in capture["files"].items()
            if name not in {FAVORITE_TARGETS, FAVORITE_CONTROL, FAVORITE_OBSERVATIONS}
            and not name.startswith(FAVORITE_SOURCES)
        }
    }


def favorite_projection(
    capture, originals, projection, rows, holdings, release, allow_retained
):
    basis = favorite_basis(capture)
    inventory = inventory_document(basis, projection, rows, holdings, release)
    targets = {
        tuple(key.split("|")): value for key, value in inventory["targets"].items()
    }
    target_days = {key: inventory["target_days"]["|".join(key)] for key in targets}
    heat = {key: (value, None, None) for key, value in targets.items()}
    try:
        evidence = strict_json(originals[FAVORITE_OBSERVATIONS])
        raw = originals[FAVORITE_TARGETS]
        acquired = strict_json(raw)
        if "favorite_from" in capture:
            # The publisher verified this document against the certified
            # predecessor. Recheck identities and applicable days on the
            # independently frozen replacement before using the late readback.
            use_evidence = all(
                acquired[key] == inventory[key] for key in ("targets", "target_days")
            )
            publication_cutoff = instant(capture["cutoff"])
        else:
            use_evidence = acquired == inventory
            publication_cutoff = None
        if not use_evidence:
            return heat, target_days

        def read_frame(name):
            return originals.get(FAVORITE_SOURCES + name)

        readings = {}
        digest = sha256(raw).hexdigest()
        if FAVORITE_CONTROL in originals:
            control = strict_json(originals[FAVORITE_CONTROL])
            if control.get("inventory_sha256") == digest:
                run = Favorites(targets, control["state"])
                readings = read_heat(
                    run,
                    evidence,
                    acquired["scope"],
                    read_frame,
                    target_days=target_days,
                    publication_cutoff=publication_cutoff,
                )
        elif (
            allow_retained
            and publication_cutoff is None
            and "records" not in evidence
            and "snapshot_at" not in evidence
            and evidence.get("inventory_sha256") == digest
            and all(
                evidence.get(key) == value for key, value in acquired["scope"].items()
            )
        ):
            readings = read_retained_heat(evidence, targets, target_days, read_frame)
        heat.update((key, (targets[key], *scores)) for key, scores in readings.items())
    except (KeyError, TypeError, AttributeError, ValueError):
        pass  # The report and unaffected evidence still publish.
    return heat, target_days


def verify_favorite_predecessor(
    root,
    directory,
    prior,
    prior_selection,
    info,
    capture,
    originals,
    release,
    prior_cutoff,
):
    from_revision = capture["favorite_from"]["source_revision"]
    if (
        instant(capture["cutoff"]) <= prior_cutoff
        or instant(capture["cutoff"]) > datetime.now(TAIPEI)
        or info["source"]["commit"] != release
    ):
        raise ValueError(
            "favorites require a later eligible cutoff and the same release"
        )
    earlier, aliases = capture_record(directory)
    if earlier["source_revision"] != from_revision:
        raise ValueError(
            "favorites source edition does not match the verified predecessor"
        )
    verify_archived_evidence(directory, earlier, aliases)
    raw = originals[FAVORITE_TARGETS]
    if earlier["files"].get(FAVORITE_TARGETS) != sha256(raw).hexdigest():
        raise ValueError("favorites inventory does not match the verified predecessor")
    holdings = retained_holdings(root, earlier["date"], from_revision, prior_cutoff)
    rows = prior_selection["daily_bridge"]["observations"]
    expected = inventory_document(
        favorite_basis(earlier), prior, rows, holdings, release
    )
    if strict_json(raw) != expected:
        raise ValueError(
            "favorites inventory could not be reverified for the predecessor"
        )


def archived_favorite_write(index):
    """A published collector intent requires the post-write capture path."""
    for revision in index.iterdir():
        if not REVISION.fullmatch(revision.name):
            continue
        try:
            state = read_json(revision / FAVORITE_CONTROL)["state"]["membership"]
            if any(
                entry.get("intent_at") or entry.get("attempts", 0)
                for entry in state.values()
            ):
                return True
        except FileNotFoundError:
            continue
        except (AttributeError, KeyError, OSError, TypeError, ValueError):
            return True
    return False



def edition_facts(directory):
    """Compare validated facts after freezing, independently of capture clocks.

    Source bytes and their timestamps remain archived on the chosen edition.
    A new observation is evaluated at its real cutoff before this comparison,
    so expiry, withdrawals and changed eligibility cannot revive earlier facts.
    """
    metadata = {
        "cutoff", "revision", "report_version", "source_revision", "board_version",
        "observed_at", "fetched_at", "collected_at", "completed_at", "verified_at",
        "next_check", "page_timestamp", "page_time_iso", "private_version",
        "source", "sources", "source_sha256", "sha256", "path", "location",
        "frame", "frame_sha256", "version",
    }

    def facts(value):
        if isinstance(value, dict):
            return {key: facts(item) for key, item in value.items()
                    if key not in metadata and not key.endswith("_sha256")}
        if isinstance(value, (list, tuple)):
            return [facts(item) for item in value]
        return value

    projection = dated_projection(read_json(directory / INPUTS[0]))
    cutoff = projection[0].get("cutoff")
    cutoff_note = f"截至 {cutoff}"
    btc_directions = set()
    for direction in ("short", "long"):
        for group in projection[0].get(direction, []):
            if uses_btc_snapshot(group.get("name"), group):
                btc_directions.add(direction)
                if "_date_note" in group:
                    group["_date_note"] = group["_date_note"].removesuffix(f"；{cutoff_note}")

    reader = Parser(private_bytes(directory / "reader-original.html").decode()).root
    for panel in reader.all("section"):
        if panel.attrs.get("id") not in btc_directions:
            continue
        for group in panel.all("details", "class-row"):
            if not any(node.text().strip() == "BTC" for node in group.all(cls="class-name")):
                continue
            for note in group.all("p", "data-date"):
                if note.text().strip() == cutoff_note:
                    note.children = []
    for status in reader.all(cls="collection-status"):
        for clock in status.all("p"):
            clock.children = []
    return {
        "projection": facts(projection),
        "selection": facts(read_json(directory / "selection-evidence.json")),
        "fees": read_json(directory / "fees.json"),
        "reader": reader.html(),
    }

def publish(
    root, source, release, source_release, visuals, corrects=None, favorite_from=None
):
    if not HEX_SHA.fullmatch(release):
        raise ValueError("invalid scheduled report release")
    home = Path.home()
    if root == home / ".local/share/trend-animals" and TEMPLATE_PATH.parents[6] != (
        home / ".config/trend-animals/skill-releases" / release
    ):
        raise ValueError(
            "formal publication requires the same immutable installed release"
        )
    if source.resolve(strict=True) != source:
        raise ValueError("source revision is not canonical")
    require_private_dir(source)
    capture, originals, projection, draft, names = read_capture(
        source, source_release, visuals, root=root
    )
    from collection import state_lock

    report_day = capture["date"]
    reports = root / "reports"
    index = reports / "_evidence" / report_day
    if source.is_relative_to(index) or (
        favorite_from is not None and favorite_from.is_relative_to(index)
    ):
        raise ValueError("stage these captures outside the official revision directory")
    favorites_source = source
    if favorite_from is not None:
        if (
            not corrects
            or not REVISION.fullmatch(corrects)
            or favorite_from.resolve(strict=True) != favorite_from
            or favorite_from.parent.name != report_day
            or not REVISION.fullmatch(favorite_from.name)
            or int(favorite_from.name[1:]) >= int(source.name[1:])
            or (source / FAVORITE_TARGETS).exists()
        ):
            raise ValueError(
                "favorites require a separate earlier capture and named predecessor"
            )
        require_private_dir(favorite_from)
        favorites_source = favorite_from
        capture["favorite_from"] = {
            "predecessor": corrects,
            "source_revision": favorite_from.name,
        }
    if (favorites_source / FAVORITE_TARGETS).exists():
        with state_lock(favorites_source / FAVORITE_CONTROL):
            extra = add_favorite_capture(favorites_source, originals)
        capture["files"].update(extra)
    if favorite_from is not None and FAVORITE_TARGETS not in originals:
        raise ValueError(
            "the earlier capture is missing its frozen favorites inventory"
        )
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.resolve(strict=True) != root:
        raise ValueError("report root is not canonical")
    require_private_dir(root)
    with report_lock(root, report_day):
        index.mkdir(mode=0o700, parents=True, exist_ok=True)
        state = index.parent / ".paper-entry"
        state.mkdir(mode=0o700, exist_ok=True)
        require_private_dir(state)
        fd = os.open(
            state / "display.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(fd, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            reader = reports / (report_day + ".html")
            journal = index / "publication-pending.json"
            if journal.exists():
                intent = read_json(journal)
                if (index / intent["revision"]).exists():
                    finish(root, index, reader, journal, intent)
                elif (
                    current_reader_hash(reader) == intent["predecessor"]
                    and latest_name(index) == intent["predecessor_revision"]
                ):
                    # The interrupted publisher left only a private staging intent.
                    journal.unlink()
                else:
                    raise ValueError("pending report publication lost its predecessor")

            previous = latest_name(index)
            predecessor = current_reader_hash(reader)
            if previous is not None:
                old = index / previous
                info = read_json(old / "report-verification.json")
                prior, prior_selection, _ = latest_report(
                    root, report_day, info["source"]["commit"]
                )
                original = old / "reader-original.html"
                if predecessor is None:
                    raise ValueError("current report file is missing")
                captured = old / "revision-source.json"
                if captured.exists() and release == info["source"]["commit"]:
                    earlier, earlier_aliases = capture_record(old)
                    if capture == earlier:
                        verify_archived_evidence(old, capture, earlier_aliases)
                        read_favorite_display(old, info)
                        return info
                prior_cutoff = instant(info.get("cutoff", prior.get("cutoff")))
                cutoff = instant(capture["cutoff"])
                if prior_cutoff is None or (
                    prior.get("cutoff") and instant(prior["cutoff"]) != prior_cutoff
                ):
                    raise ValueError("current report cutoff cannot be verified")
                if cutoff < prior_cutoff:
                    raise ValueError(
                        "older report cutoff cannot replace the current report"
                    )
                if corrects is not None and corrects != previous:
                    raise ValueError("the correction predecessor changed")
                if favorite_from is not None:
                    verify_favorite_predecessor(
                        root,
                        old,
                        prior,
                        prior_selection,
                        info,
                        capture,
                        originals,
                        release,
                        prior_cutoff,
                    )
                if cutoff == prior_cutoff and corrects != previous:
                    raise ValueError(
                        "same-cutoff correction requires its current predecessor"
                    )
                if not original.exists():
                    if predecessor != info["report_sha256"]:
                        raise ValueError("current predecessor cannot be archived")
                    atomic_private(original, private_bytes(reader))
            elif predecessor is not None or corrects is not None:
                raise ValueError("unverified current report will not be overwritten")

            revision = f"v{1 if previous is None else int(previous[1:]) + 1:02d}"
            aliases = archive_names(index, revision, capture)
            holdings = (
                retained_holdings(
                    root,
                    report_day,
                    capture["source_revision"],
                    instant(capture["cutoff"]),
                )
                if FAVORITE_TARGETS in originals or OBSERVATIONS in originals
                else None
            )
            allow_retained = (
                FAVORITE_OBSERVATIONS in originals
                and FAVORITE_CONTROL not in originals
                and not archived_favorite_write(index)
            )
            with TemporaryDirectory(prefix=".report-revision-", dir=reports) as temp:
                candidate = prepare_candidate(
                    Path(temp),
                    capture,
                    originals,
                    projection,
                    draft,
                    names,
                    revision,
                    release,
                    aliases,
                    holdings,
                    allow_retained,
                    root=root,
                )
                if (
                    previous is not None
                    and release == info["source"]["commit"]
                    and edition_facts(candidate) == edition_facts(index / previous)
                ):
                    # No publication intent, frame archival or delivery reservation
                    # is created for a duplicate fact set, including after restart.
                    return info
                for name, raw in originals.items():
                    if name.startswith("frames/"):
                        frame = index / aliases.get(name, name)
                        frame.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                        if frame.exists():
                            if private_bytes(frame) != raw:
                                raise ValueError(
                                    "current report already has different frame bytes"
                                )
                        else:
                            atomic_private(frame, raw)
                if (
                    current_reader_hash(reader) != predecessor
                    or latest_name(index) != previous
                ):
                    raise ValueError("current report changed during publication")
                intent = {
                    "capture": capture,
                    "revision": revision,
                    "release": release,
                    "predecessor": predecessor,
                    "predecessor_revision": previous,
                }
                write_json(journal, intent)
                os.rename(candidate, index / revision)
                return finish(root, index, reader, journal, intent)


def scheduled_held_capture(args, root, cutoff):
    """Resume held-only evidence in the authorized original tab on an existing wake."""
    from datetime import timedelta
    from collection import state_lock
    from trend_v3.paper_authority import scheduled_launch, scheduled_scope
    from trend_v3.paper_held_window import WINDOW_FILE, verified_window
    from trend_v3.paper_exit import _observations, OBSERVATION_SCHEMA

    now = datetime.now(UTC)
    slot = instant(args.slot)
    if slot is not None:
        slot = slot.astimezone(TAIPEI)
    if (args.capture is None or slot is None or slot.second or slot.microsecond
        or not slot <= now < slot + timedelta(minutes=25 if (slot.hour, slot.minute) == (8, 0) else 60)
        or not slot <= cutoff <= now
        or not (slot.minute == 0 or (8, 30) <= (slot.hour, slot.minute) < (16, 0))):
        raise ValueError("held capture requires a current existing scheduled wake")
    scope = scheduled_scope(Path.home(), root, args.date, args.session)
    if scope["launch"] != args.launch:
        raise ValueError("held capture launch does not match")
    pause = root / "reports/_evidence/.hourly-visual.json"
    if pause.exists() and read_json(pause).get("login_blocked") is True:
        raise ValueError("held capture is paused for login/security")
    capture = args.capture.absolute()
    require_private_dir(capture)
    if (capture.parent.name != args.date or not REVISION.fullmatch(capture.name)
        or not HEX_SHA.fullmatch(args.source_release or "")):
        raise ValueError("held capture edition does not match")
    window = {
        "schema": "trend-v3-held-window/v1", "report_date": args.date,
        "source_revision": capture.name, "source_release": args.source_release,
        "launch": scheduled_launch(Path.home(), root, args.date),
        "session": args.session,
    }
    start = verified_window(window, args.date, capture.name, args.source_release, root=root)
    # Notices name their nominal minute; the native process starts seconds later.
    # Keep the actual cutoff and every own observation bound to the exact start.
    origin_slot = start.replace(second=0, microsecond=0)
    if (slot < origin_slot or slot.astimezone(TAIPEI).date() not in {
            day(args.date), day(args.date) - timedelta(days=1)}
        or (slot.astimezone(TAIPEI).date() == day(args.date) and slot.hour >= 16)):
        raise ValueError("held capture wake belongs to another original report window")
    if cutoff < start:
        raise ValueError("held capture precedes original report ownership")
    with state_lock(capture / ".held-capture"):
        path = capture / WINDOW_FILE
        if path.exists() and read_json(path) != window:
            raise ValueError("held capture window changed")
        if not path.exists():
            write_json(path, window)
        origins = stock_origins(root, cutoff)
        targets = [{k: row[k] for k in ("code", "market", "instrument_id") if k in row}
                   for row in origins]
        result = {"date": args.date, "cutoff": args.cutoff, "targets": targets}
        if not origins:
            return result | {"pending_targets": [], "market_days": {}}
        calendar_path = capture / CALENDAR_FILE
        document = read_json(calendar_path) if calendar_path.exists() else None
        calendars = verified_calendars(document, args.date, capture.name,
                                       args.source_release, now, window_start=start)
        missing = [row for row in origins if calendars.get(canonical_market(row["market"])) is None]
        attempt_path = capture / "held-calendar-attempt.json"
        previous_slot = read_json(attempt_path).get("slot") if attempt_path.exists() else None
        if missing and (previous_slot is None or instant(previous_slot) < slot):
            write_json(attempt_path, {"slot": args.slot})
            broker = FutuPaperBroker({"host": os.getenv("OPEN_TRADER_FUTU_HOST", "127.0.0.1"),
                                      "port": int(os.getenv("OPEN_TRADER_FUTU_PORT", "11111"))})
            try:
                fresh = acquire_calendar(broker, args.date, capture.name, args.source_release,
                                         missing, clock=lambda: datetime.now(UTC))
            finally:
                broker.close()
            good = {market for market, proof in calendars.items() if proof is not None}
            if document is not None:
                from trend_v3.paper_calendar import market_for_code
                fresh["receipts"] += [receipt for receipt in document["receipts"]
                                       if market_for_code(receipt["code"]) in good]
            document = fresh
            now = datetime.now(UTC)
            write_json(calendar_path, document)
            calendars = verified_calendars(document, args.date, capture.name,
                                           args.source_release, now, window_start=start)
        expected = target_dates(args.date, {k: v for k, v in calendars.items() if v is not None})
        projection = {"date": args.date, "cutoff": cutoff.isoformat(), "collection": {
            "targets": expected, "target_evidence": calendars,
            "held_market_calendar": {"sha256": sha256(private_bytes(calendar_path)).hexdigest(),
                "source_revision": capture.name, "source_release": args.source_release},
            "held_window": {"sha256": sha256(private_bytes(path)).hexdigest(),
                "source_revision": capture.name, "source_release": args.source_release}}}
        state_path = capture / "held-readiness.json"
        state = read_json(state_path) if state_path.exists() else {}
        rounds = {row["position"]: row["origin"]["attempt"] for row in origins if "origin" in row}
        if state.get("rounds") != rounds:
            # Keep only proof bound to the very same original position/round.
            old = state.get("rounds", {})
            state["records"] = [r for r in state.get("records", [])
                                if old.get(r["position"]) == rounds.get(r["position"])
                                and r["position"] in rounds]
        state["rounds"] = rounds
        records = state.setdefault("records", [])
        refs = [{k: r[k] for k in ("path", "sha256")} for r in records]
        for source in args.observation:
            if source.absolute().parent != capture:
                raise ValueError("held observations must be originals in this capture")
            try:
                raw = private_bytes(source)
                row = strict_json(raw)
                matches = [o for o in origins if all(row.get(k) == o.get(k)
                           for k in ("code", "market", "instrument_id")) and "origin" in o]
                if len(matches) != 1:
                    continue
                ref = {"path": source.name, "sha256": sha256(raw).hexdigest()}
                proof, complete, unverified = _observations(capture,
                    {"schema": OBSERVATION_SCHEMA, "records": [ref]}, projection, cutoff,
                    capture_temperature=True)
                if complete and not unverified and any(v != [None] for v in proof.values()):
                    if ref not in refs:
                        refs.append(ref)
                        records.append(ref | {"position": matches[0]["position"]})
            except (AttributeError, KeyError, OSError, TypeError, ValueError):
                # A failed own-row proof leaves that target unresolved; ready peers survive.
                continue
        manifest = {"schema": OBSERVATION_SCHEMA, "report_date": args.date,
            "revision": capture.name, "source_release": args.source_release,
            "cutoff": cutoff.isoformat(), "records": refs}
        checked, complete, unverified = _observations(capture, manifest, projection, cutoff,
                                                       capture_temperature=True)
        pending = []
        for target in targets:
            key = tuple(target.get(k) for k in ("code", "market", "instrument_id"))
            values = checked.get(key, [])
            if key in unverified or len(values) != 1 or values[0] is None:
                pending.append(target)
        write_json(state_path, state)
        write_json(capture / OBSERVATIONS, manifest)
        return result | {"pending_targets": pending,
                         "market_days": {r["market"]: expected.get(canonical_market(r["market"]))
                                         for r in origins}}


def held_exit_targets(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("date")
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--capture", type=Path)
    parser.add_argument("--source-release")
    parser.add_argument("--session")
    parser.add_argument("--launch")
    parser.add_argument("--slot")
    parser.add_argument("--observation", type=Path, action="append", default=[])
    args = parser.parse_args(argv)
    try:
        root = args.root.resolve(strict=True)
        require_private_dir(root)
        cutoff = instant(args.cutoff)
        if args.session or args.launch or args.slot or args.observation:
            print(encode(scheduled_held_capture(args, root, cutoff)))
            return
        if cutoff is None or cutoff.astimezone(TAIPEI).date() != day(args.date):
            raise ValueError("invalid held exit cutoff")
        origins = stock_origins(root, cutoff)
        result = {
            "date": args.date, "cutoff": args.cutoff,
            "targets": [
                {field: row[field] for field in ("code", "market", "instrument_id")
                 if field in row} for row in origins
            ],
        }
        if args.capture is not None:
            capture = args.capture.absolute()
            require_private_dir(capture)
            if (
                capture.parent.name != args.date
                or not REVISION.fullmatch(capture.name)
                or not HEX_SHA.fullmatch(args.source_release or "")
            ):
                raise ValueError("held market calendar capture identity does not match")
            path = capture / CALENDAR_FILE
            if path.exists():
                document = read_json(path)
            else:
                broker = FutuPaperBroker({
                    "host": os.getenv("OPEN_TRADER_FUTU_HOST", "127.0.0.1"),
                    "port": int(os.getenv("OPEN_TRADER_FUTU_PORT", "11111")),
                })
                try:
                    document = acquire_calendar(
                        broker, args.date, capture.name, args.source_release, origins,
                        clock=lambda: datetime.now(UTC),
                    )
                finally:
                    broker.close()
                with NamedTemporaryFile(dir=capture, prefix=".held-calendar-") as stream:
                    stream.write(encode(document).encode())
                    stream.flush()
                    os.fsync(stream.fileno())
                    try:
                        os.link(stream.name, path)
                    except FileExistsError:
                        document = read_json(path)
            calendars = verified_calendars(
                document, args.date, capture.name, args.source_release, datetime.now(UTC)
            )
            expected_dates = target_dates(
                args.date,
                {market: proof for market, proof in calendars.items() if proof is not None},
            )
            result["market_days"] = {
                row["market"]: expected_dates.get(canonical_market(row["market"]))
                for row in origins
            }
        print(encode(result))
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(2, f"Held exit inventory stopped: {error}.\n")


def main(argv, *, operation="publish-report"):
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("--release", required=True)
    parser.add_argument("--source-release", required=True)
    parser.add_argument("--visual", action="append", default=[])
    parser.add_argument("--corrects")
    if operation == "publish-report":
        parser.add_argument("--favorite-from", type=Path)
    args = parser.parse_args(argv)
    try:
        if operation == "favorite-targets":
            result = prepare_favorite_targets(
                args.root.absolute(),
                args.source.absolute(),
                args.release,
                args.source_release,
                args.visual,
            )
            print(json.dumps(result, ensure_ascii=False))
            return
        print(
            json.dumps(
                publish(
                    args.root.absolute(),
                    args.source.absolute(),
                    args.release,
                    args.source_release,
                    args.visual,
                    args.corrects,
                    args.favorite_from.absolute() if args.favorite_from else None,
                )
            )
        )
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(2, f"Report publication stopped: {error}.\n")
