"""Retain the daily report's selection evidence before verifying its publication."""

import os
import re
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from .paper_authority import (
    HEX_DIGEST,
    HEX_SHA,
    REVISION,
    check_selection_identity,
    private_bytes,
    read_json,
    require_private_dir,
    strict_json,
)
from .paper_entry import encode, plan_identity_matches
from .paper_evidence import (
    BRIDGE_REPORT_SCHEMA,
    REPORT_SCHEMA,
    day,
    decimal,
    instant,
)
from .paper_visual_revision import verified_visual_classes

_KELLY_ID = re.compile(
    r"""<[a-z][\w:-]*(?=[\s/>])[^<>]*\s+id\s*=\s*"""
    r"""(?:"kelly"|'kelly'|kelly(?=[\s/>]))""",
    re.I,
)
_KELLY_SECTION = re.compile(
    r'(?P<opening><section id="kelly"(?=[\s>])[^<>]*>)'
    r'(?P<body>(?:(?!</?section\b).)*)</section>',
    re.S,
)
_KELLY_SLOT = re.compile(
    r'<div><dt>模拟盘</dt><dd>(?:(?!</?d[dt]\b).)*</dd></div>'
    r'(?:<!-- paper-kelly -->)?',
    re.S,
)
_KELLY_LABEL = re.compile(r'<dt\b[^>]*>\s*模拟盘\s*</dt>', re.I)
_KELLY_HEADING = re.compile(r'\s*<h2\b[^<>]*>[^<>]+</h2>')
KELLY_PRESENTATION = "kelly-table-v5"
MANUAL_PRESENTATION = "kelly-table-v6"
DECOUPLED_PRESENTATION = "kelly-table-v7"
DECOUPLED_MANUAL_PRESENTATION = "kelly-table-v8"
_MANUAL_DISPLAY_MARKER = "<!-- paper-display: kelly-table-v8 -->"
UNIVERSAL_MANUAL_PRESENTATION = "kelly-table-v9"
_UNIVERSAL_MANUAL_DISPLAY_MARKER = "<!-- paper-display: kelly-table-v9 -->"
MANUAL_COHORT_PRESENTATION = "kelly-table-v10"
_MANUAL_COHORT_DISPLAY_MARKER = "<!-- paper-display: kelly-table-v10 -->"
_MANUAL_MARKERS = {
    DECOUPLED_MANUAL_PRESENTATION: _MANUAL_DISPLAY_MARKER,
    UNIVERSAL_MANUAL_PRESENTATION: _UNIVERSAL_MANUAL_DISPLAY_MARKER,
    MANUAL_COHORT_PRESENTATION: _MANUAL_COHORT_DISPLAY_MARKER,
}
_MANUAL_PRESENTATIONS = (MANUAL_PRESENTATION, *_MANUAL_MARKERS)
_UNIVERSAL_MANUAL_PRESENTATIONS = (
    UNIVERSAL_MANUAL_PRESENTATION, MANUAL_COHORT_PRESENTATION,
)
_DECOUPLED_PRESENTATIONS = (DECOUPLED_PRESENTATION, *_MANUAL_MARKERS)
_MODERN_PRESENTATIONS = (
    KELLY_PRESENTATION,
    MANUAL_PRESENTATION,
    DECOUPLED_PRESENTATION,
    *_MANUAL_MARKERS,
)
_KELLY_TABLE_VERSIONS = {
    "kelly-table-v1": 1, "kelly-table-v2": 2, "kelly-table-v3": 3,
    "kelly-table-v4": 4, KELLY_PRESENTATION: 5, MANUAL_PRESENTATION: 5,
    DECOUPLED_PRESENTATION: 5, DECOUPLED_MANUAL_PRESENTATION: 5,
    UNIVERSAL_MANUAL_PRESENTATION: 6, MANUAL_COHORT_PRESENTATION: 7,
}
_COVERAGE_UNKNOWN = object()


def normalize_field_sources(selection, report_day):
    """Translate references to retained snapshots, without deriving new facts."""
    if "field_sources" not in selection:
        return selection
    records = selection.get("field_records")
    records = dict(records) if isinstance(records, dict) else {}
    sources = selection["field_sources"]
    if not isinstance(sources, dict):
        sources, records = {}, {}
    identity_fields = ("tmId", "asset", "tickerSymbol", "asOfDate")
    for key, proof in sources.items():
        if not isinstance(proof, dict) or not isinstance(proof.get("path"), str):
            records.pop(key, None)
            continue
        raw = proof.get("record")
        if not isinstance(raw, dict) or not all(
            name in raw for name in identity_fields
        ):
            records.pop(key, None)
            continue
        source = Path(proof["path"])
        if source.parts and not source.is_absolute() and not day(source.parts[0]):
            source = Path(report_day) / source
        normalized = {
            "source": source.as_posix(),
            "sha256": proof.get("sha256"),
            "location": proof.get("location"),
            "identity": {name: raw[name] for name in identity_fields},
            "fields": sorted(raw),
            "record": raw,
        }
        if "version" in proof:
            normalized["version"] = proof["version"]
        if key in records and records[key] != normalized:
            records.pop(key)
        else:
            records[key] = normalized
    return {
        key: value for key, value in selection.items() if key != "field_sources"
    } | {"field_records": records}


def prepare_report_evidence(
    root,
    report_day,
    revision,
    release,
    *,
    observation_builder=None,
    exit_builder=None,
):
    """Write a private canonical selection for an unpublished report revision."""
    if (
        not day(report_day)
        or not REVISION.fullmatch(revision)
        or not HEX_SHA.fullmatch(release)
    ):
        raise ValueError("invalid daily report date or release")
    directory = root.resolve(strict=True) / "reports/_evidence" / report_day / revision
    require_private_dir(directory)
    destination = directory / "selection-evidence.json"
    if (directory / "report-verification.json").exists() or destination.exists():
        raise ValueError("daily selection evidence already exists")
    projection = private_bytes(directory / "reader-projection.json")
    digest = sha256(projection).hexdigest()
    report = strict_json(projection)
    draft = read_json(directory / "selection-draft.json")
    check_selection_identity(draft, report, report_day, revision, release, digest)
    if "daily_bridge" in draft or draft.get("schema") == BRIDGE_REPORT_SCHEMA:
        raise ValueError("an observation handoff must be built from the report sources")
    cutoff = instant(draft.get("cutoff"))
    if cutoff is None:
        raise ValueError("frozen report cutoff is unavailable")
    if rebound := draft.get("visual_rebound_classes"):
        parent = (report.get("collection") or {}).get("parent_board") or {}
        if (
            not set(rebound)
            <= verified_visual_classes(
                directory.parent,
                draft,
                cutoff,
                parent.get("groups", ()),
            ).keys()
        ):
            raise ValueError("rebound visual originals do not match the revision")
    selection = normalize_field_sources(draft, report_day)
    selection = {
        key: value
        for key, value in selection.items()
        if key not in {"date", "instrument_heat_observations"}
    }
    for field in ("sources", "source_sha256"):
        if any(
            key in selection.get(field, {})
            for key in ("instrument_heat", "instrument_heat_dates")
        ):
            keep = {
                key: value
                for key, value in selection.pop(field).items()
                if key not in {"instrument_heat", "instrument_heat_dates"}
            }
            if keep:
                selection[field] = keep
    selection.update(
        schema=REPORT_SCHEMA,
        report_date=report_day,
        revision=revision,
        source={"commit": release},
        projection_sha256=digest,
    )
    selection.setdefault("field_records", {})
    selection.setdefault("instruments", [])
    if observation_builder is not None:
        from .paper_facts import retained_bridge
        from .paper_hk_inverse import retain_proxies

        selection["schema"] = BRIDGE_REPORT_SCHEMA
        selection["daily_bridge"] = observation_builder(directory, report, selection)
        retain_proxies(directory, report, selection)
        retained_bridge(report, selection, selection, directory.parents[1])
    from .kelly_report import HELD_EXIT_KELLY
    from .paper_exit import discipline_for_release, freeze_exits

    try:
        discipline = discipline_for_release(release)
    except (OSError, ValueError):
        discipline = None
    selection["held_exit_kelly"] = {"schema": HELD_EXIT_KELLY, "discipline": discipline}
    exits = (
        exit_builder(directory, report, revision, release) if exit_builder
        else freeze_exits(root, directory, report, revision, release)
    )
    if exits is not None:
        selection["held_exits"] = exits
    payload = encode(selection).encode()
    with NamedTemporaryFile(dir=directory, prefix=".selection-") as temporary:
        temporary.write(payload)
        temporary.flush()
        os.fsync(temporary.fileno())
        os.link(temporary.name, destination)
    return {
        "projection_sha256": digest,
        "selection_sha256": sha256(payload).hexdigest(),
    }


def simulation_section(
    paper, report_day, revision, favorite_heat=None, *, modern=True, universal=True,
):
    """Use the exact same allowlist as the scheduled reader."""
    from datetime import date

    from .paper_public import render_simulation

    return render_simulation(
        paper, date.fromisoformat(report_day), revision, favorite_heat=favorite_heat,
        modern=modern, universal=universal,
    )


def atomic_private(path, raw):
    with NamedTemporaryFile(dir=path.parent, prefix=".paper-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _kelly_section(reader):
    # Keep character offsets for splicing the original reader.
    markup = re.sub(
        r'<!--(?! paper-kelly -->).*?(?:-->|\Z)',
        lambda comment: " " * len(comment[0]),
        reader,
        flags=re.S,
    )
    declarations = list(_KELLY_ID.finditer(markup))
    if (
        not declarations
        and '<!-- paper-kelly -->' not in markup
        and 'class="kelly-class"' not in markup
    ):
        return markup, None
    if (
        len(declarations) == 1
        and (section := _KELLY_SECTION.search(markup))
        and len(re.findall(r'\s+id\s*=', section["opening"], re.I)) == 1
    ):
        return markup, section
    raise ValueError("daily reader Kelly section unavailable")


def kelly_display_slot(reader):
    """Locate the one supported historical slot when verifying its display."""
    markup, section = _kelly_section(reader)
    if section is None:
        return None
    start, end = section.span("body")
    slots = list(_KELLY_SLOT.finditer(markup, start, end))
    labels = list(_KELLY_LABEL.finditer(markup, start, end))
    if len(slots) == len(labels) == 1:
        return slots[0]
    raise ValueError("daily reader Kelly section unavailable")


def _present_reader(reader, report_day, revision, kelly, *, table_version):
    from .paper_public import (
        GROSS_KELLY_NOTE,
        KELLY_NOTE,
        KELLY_PLACEHOLDER,
        KELLY_TABLE_STYLES,
        SAMPLE_KELLY_NOTE,
        UNIVERSAL_KELLY_NOTE,
        render_kelly,
    )

    content = render_kelly(
        kelly, report_day, revision, table_version=table_version,
    )
    markup, section = _kelly_section(reader)
    if section is not None:
        start, end = section.span("body")
        heading = _KELLY_HEADING.match(markup, start, end)
        if heading is None:
            raise ValueError("daily reader Kelly section unavailable")
        start = heading.end()
        body = reader[start:end].strip()
        if body != KELLY_PLACEHOLDER and not (
            body.startswith(tuple(KELLY_TABLE_STYLES.values()))
            and body.count('<table class="kelly-stats">') == 1
            and body.count("</table>") == 1
            and any(body.endswith(f'<p class="kelly-note">{note}</p>')
                    for note in (
                        KELLY_NOTE, GROSS_KELLY_NOTE, SAMPLE_KELLY_NOTE,
                        UNIVERSAL_KELLY_NOTE,
                    ))
        ):
            kelly_display_slot(reader)
        reader = reader[:start] + f"\n        {content}\n      " + reader[end:]
    elif '<main id="report"' in reader and reader.count("</main>") == 1:
        reader = reader.replace(
            '</main>',
            '<section id="kelly" class="record" aria-labelledby="kelly-title">'
            '<h2 id="kelly-title" class="section-title">当前凯利胜率</h2>'
            f"\n        {content}\n      </section>\n    </main>",
            1,
        )
        if '<a href="#kelly">' not in reader:
            reader, count = re.subn(
                r'(<nav\b[^<>]*class="contents"[^<>]*>(?:(?!</nav>).)*)</nav>',
                r'\1<a href="#kelly">凯利胜率</a></nav>',
                reader, count=1, flags=re.S,
            )
            if not count:
                raise ValueError("daily reader navigation unavailable")
    reader = re.sub(r'[ \t]*<a href="#live">实盘</a>\n?', "", reader)
    reader = re.sub(
        r'[ \t]*<section id="live"[^<>]*>(?:(?!</?section\b).)*</section>\n*',
        "", reader, flags=re.S,
    )
    if re.search(
        r"""\s(?:id|href|aria-labelledby)\s*=\s*["'](?:live|#live|live-title)["']""",
        reader,
    ):
        raise ValueError("daily reader live section is unavailable for migration")
    return re.sub(
        r'^ *\.(?:reserved|kelly-values)\b[^{}]*\{[^{}]*\}\n'
        r'|^ */\* Simulated Kelly disclosures \*/[\s\S]*?'
        r'/\* End simulated Kelly disclosures \*/\n',
        "", reader, flags=re.M,
    )


def display_bytes(
    original, paper, report_day, revision, *, favorite_heat=None,
    with_kelly=False, kelly=None, presentation=None,
):
    result = original.decode("utf-8")
    if paper is not None:
        heading = r'(<section id="simulation"[^>]*>\s*<h2[^>]*>.*?</h2>)'
        result, count = re.subn(
            heading + r'.*?(</section>)',
            lambda match: match[1]
            + "\n"
            + simulation_section(
                paper, report_day, revision, favorite_heat,
                modern=presentation in _MODERN_PRESENTATIONS,
                universal=presentation in _UNIVERSAL_MANUAL_PRESENTATIONS,
            )
            + "\n      "
            + match[2],
            result,
            count=1,
            flags=re.S,
        )
        if count != 1:
            raise ValueError("daily reader simulation section unavailable")
    if isinstance(presentation, str) and presentation in _KELLY_TABLE_VERSIONS:
        result = _present_reader(
            result, report_day, revision, kelly,
            table_version=_KELLY_TABLE_VERSIONS[presentation],
        )
    elif with_kelly:
        from .paper_public import render_legacy_kelly

        slot = kelly_display_slot(result)
        if slot is None:
            raise ValueError("daily reader Kelly section unavailable")
        result = (
            result[:slot.start()]
            + render_legacy_kelly(kelly, report_day, revision)
            + result[slot.end():]
        )
    if marker := _MANUAL_MARKERS.get(presentation):
        # Bind the manual proof requirement to the digest even when the visible
        # display is identical to an older presentation.
        head, closing_body, tail = result.rpartition("</body>")
        if closing_body:
            result = head + marker + closing_body + tail
        else:
            result += marker
    return result.encode("utf-8")


def stored_status(
    root,
    report_day,
    now,
    info=None,
    *,
    selection=None,
    completed=True,
    standalone_holdings=False,
    revision=None,
    crypto_kelly=True,
):
    from .kelly_paper_source import has_position_history, read_execution
    from .paper_entry import PaperEntry
    from .paper_exit import normalize_exit_rows, public_exits
    from .paper_store import (
        project_holdings,
        project_verified_holdings,
        retained_holdings,
    )

    frozen_exits = (selection or {}).get("held_exits")
    frozen_rows = normalize_exit_rows(
        frozen_exits.get("rows") if isinstance(frozen_exits, dict) else None
    )
    if isinstance(frozen_exits, dict):
        selection = selection | {"held_exits": frozen_exits | {"rows": frozen_rows}}
    elif frozen_exits is not None:
        selection = selection | {"held_exits": {"rows": []}}
    exits = public_exits(frozen_rows)
    target_revision = info["revision"] if info is not None else revision

    def exit_signature(row):
        key = (
            row.get("code"), row.get("state"), row.get("closed_at"), row.get("filled"),
        )
        return (*key, row.get("direction")) if crypto_kelly else key

    def add_legacy_exit_results(rows):
        # Unmarked displays resolved settlements as each set of exit rows was read.
        if not crypto_kelly and info is not None and rows:
            with_exit_results(root, info, rows, now, crypto_kelly=False)

    def merge_standalone_exits(status, execution=None):
        if (
            status is None
            or not completed
            or not standalone_holdings
            or execution is None
        ):
            return status
        from .kelly_report import standalone_completed_exits

        extra = standalone_completed_exits(root, report_day, now, execution=execution)
        if not extra:
            return status
        known_positions = {
            item.get("position")
            for item in frozen_rows if item.get("position")
        }
        existing_rows = list(status.get("held_exits", []))
        existing_keys = {
            exit_signature(row) for row in existing_rows if isinstance(row, dict)
        }
        added = []
        for pos_key, exit_row in extra.items():
            if pos_key in known_positions:
                continue
            sig = exit_signature(exit_row)
            if sig in existing_keys:
                continue
            existing_keys.add(sig)
            added.append(dict(exit_row))
        if added:
            add_legacy_exit_results(added)
            status["held_exits"] = [*existing_rows, *added]
        return status

    def project_completed(status, execution=None):
        if status is None:
            return status
        if completed and selection is not None:
            from .kelly_report import completed_held_exits

            matches = completed_held_exits(root, selection, now, execution=execution)
            for row in status.get("held_exits", []):
                if row.get("exit_kind") == "trim-third" or (
                    row.get("product") == "crypto" and row.get("state") == "filled"
                ):
                    continue
                candidates = [
                    item for item in frozen_rows if item["code"] == row["code"]
                ]
                if len(candidates) == 1 and candidates[0]["position"] in matches:
                    row.update(matches[candidates[0]["position"]])
        status = merge_standalone_exits(status, execution=execution)
        rows = status.get("held_exits", ())
        if crypto_kelly and info is not None and rows:
            with_exit_results(root, info, rows, now)
        for row in rows:
            row.pop("exit_attempt", None)
        return status

    def frozen_status(execution=None):
        if target_revision is None:
            return None
        combined_exits = [dict(row) for row in exits]
        if standalone_holdings:
            has_observation = False
            if execution is None:
                holdings = None
            else:
                store, schema = execution
                if has_position_history(schema):
                    rows = store.execute(
                        "SELECT identity, as_of, body FROM position_history"
                    )
                    holdings, has_observation = project_verified_holdings(
                        rows, report_day, target_revision, now,
                    )
                else:
                    holdings = None
                if completed:
                    from .kelly_report import standalone_completed_exits

                    extra = standalone_completed_exits(
                        root, report_day, now, execution=execution,
                    )
                    known_positions = {
                        item.get("position") for item in frozen_rows
                        if item.get("position")
                    }
                    for pos_key, exit_row in extra.items():
                        if pos_key not in known_positions:
                            combined_exits.append(dict(exit_row))
            has_positions = bool(holdings and holdings["positions"])
            is_verified_flat = bool(holdings and holdings.get("verified_flat") is True)
            if (
                not combined_exits
                and not has_positions
                and not is_verified_flat
                and not has_observation
            ):
                return None
            if holdings is None:
                holdings = {
                    "schema": "trend-v3-paper-holdings.v1",
                    "date": report_day,
                    "report_version": target_revision,
                    "verified_flat": False,
                    "positions": [],
                }
        else:
            if not combined_exits:
                return None
            if execution is None:
                holdings = retained_holdings(
                    root, report_day, target_revision, now, verified_only=False,
                )
            else:
                store, schema = execution
                holdings = (
                    project_holdings(
                        store.execute("SELECT * FROM position_history"),
                        report_day, target_revision, now,
                    )
                    if has_position_history(schema)
                    else None
                )
        status = {
            "schema": "trend-v3-paper-entry.v1",
            "date": report_day,
            "report_version": target_revision,
            "results": [],
            "skipped": [],
            "holdings": holdings,
        }
        if combined_exits:
            status["held_exits"] = combined_exits
            add_legacy_exit_results(combined_exits)
        return status

    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    if not database.exists():
        return project_completed(frozen_status())
    with read_execution(database) as execution:
        store, schema = execution
        if info is None and target_revision is not None:
            return project_completed(frozen_status(execution), execution)
        row = store.execute(
            "SELECT body FROM plans JOIN current_plan ON plans.id=current_plan.id "
            "WHERE current_plan.report_day=?",
            (report_day,),
        ).fetchone()
        plan = None
        historical_plan_id = None
        if not standalone_holdings:
            if row is None:
                return project_completed(frozen_status(execution), execution)
            plan = strict_json(row["body"])
            if info is not None and plan["report_version"] != info["revision"]:
                return project_completed(frozen_status(execution), execution)
            if info is not None and (
                plan["date"] != report_day
                or plan["report_hash"]
                != sha256(
                    (info["projection_sha256"] + info["selection_sha256"]).encode()
                ).hexdigest()
            ):
                raise ValueError("daily display evidence binding does not match")
        else:
            expected_hash = (
                sha256(
                    (info["projection_sha256"] + info["selection_sha256"]).encode()
                ).hexdigest()
                if info is not None
                else None
            )
            if row is not None:
                cur = strict_json(row["body"])
                if info is None or cur["report_version"] == info["revision"]:
                    meta = store.execute(
                        "SELECT plans.id, plans.created FROM plans JOIN current_plan "
                        "ON plans.id=current_plan.id WHERE current_plan.report_day=?",
                        (report_day,),
                    ).fetchone()
                    created = instant(meta["created"]) if meta is not None else None
                    if created is not None and created <= now:
                        if info is not None and (
                            not plan_identity_matches(cur, meta["id"], report_day)
                            or cur["report_hash"] != expected_hash
                        ):
                            raise ValueError(
                                "daily display evidence binding does not match"
                            )
                        plan = cur
            if plan is None and info is not None:
                for cand_row in store.execute(
                    "SELECT id, body, created FROM plans "
                    "WHERE report_day=? ORDER BY created DESC, rowid DESC",
                    (report_day,),
                ):
                    cand_created = instant(cand_row["created"])
                    if cand_created is None or cand_created > now:
                        continue
                    cand = strict_json(cand_row["body"])
                    if (
                        cand.get("report_version") == info["revision"]
                        and cand.get("report_hash") == expected_hash
                    ):
                        if not plan_identity_matches(cand, cand_row["id"], report_day):
                            raise ValueError(
                                "daily display evidence binding does not match"
                            )
                        plan = cand
                        historical_plan_id = cand_row["id"]
                        break
            if plan is None:
                return project_completed(frozen_status(execution), execution)
        scope = {
            "owner": plan["owner"],
            "id": plan["session"],
            "date": report_day,
            "kind": "scheduled",
        }
        broker = type("ReadOnly", (), {"environment": "SIMULATE"})()
        status = PaperEntry(database, broker, scope).read_status(
            store,
            now,
            has_position_history=has_position_history(schema),
            plan=plan if historical_plan_id is not None else None,
            plan_id=historical_plan_id,
            verified_holdings=standalone_holdings,
        )
        add_legacy_exit_results(status.get("held_exits"))
        return project_completed(status, execution)


def _legacy_exit_results(db, reference, rows, now):
    """Reproduce the frozen display's exact-revision settled results."""
    values = {}
    for record in db.execute(
        """SELECT r.instrument_key, r.net_pnl, r.currency, r.round_id,
                  MIN(e.occurred_at) AS settled
           FROM held_exit_rounds h JOIN rounds r USING (round_id)
           JOIN trade_events e USING (round_id)
           WHERE h.exit_report_ref=? AND e.event_type='settle' AND r.currency!='USDT'
           GROUP BY r.round_id""",
        (reference,),
    ):
        settled = instant(record["settled"])
        if settled is None or settled > now:
            continue
        net = decimal(record["net_pnl"])
        if net is None:
            continue
        for event in db.execute(
            """SELECT occurred_at, cash_adjustment FROM trade_events
               WHERE round_id=? AND event_type='adjustment'""",
            (record["round_id"],),
        ):
            if instant(event["occurred_at"]) > now:
                net -= decimal(event["cash_adjustment"])
        values.setdefault(record["instrument_key"], []).append({
            "net_pnl": str(net), "currency": record["currency"],
        })
    for row in rows:
        matches = values.get(row["code"], ())
        if row.get("state") == "filled" and len(matches) == 1:
            row.update(matches[0])


def with_exit_results(root, info, rows, now, *, crypto_kelly=True):
    import sqlite3
    from collections import defaultdict
    from contextlib import nullcontext
    from datetime import UTC, datetime, time, timedelta
    from decimal import localcontext

    from .kelly_ledger import KellyLedger, has_held_exit_rounds
    from .kelly_paper_receipts import require_formal_ledger
    from .kelly_report import _net_as_of
    from .paper_evidence import TAIPEI

    ledger = root / "kelly-paper/paper-kelly.sqlite"
    if not ledger.exists():
        return
    digest = sha256(
        (info["projection_sha256"] + info["selection_sha256"]).encode()
    ).hexdigest()
    reference = f"{info['report_date']}/{info['revision']}/{digest}"
    try:
        precision = localcontext(prec=64) if crypto_kelly else nullcontext()
        with precision, KellyLedger(ledger).read() as db:
            require_formal_ledger(db)
            if not has_held_exit_rounds(db):
                return
            if not crypto_kelly:
                _legacy_exit_results(db, reference, rows, now)
                return
            starts = datetime.combine(day(info["report_date"]), time(), TAIPEI)
            ends = starts + timedelta(days=1)
            window = tuple(
                at.astimezone(UTC).isoformat(timespec="microseconds")
                for at in (starts, ends)
            )
            attempts = {
                row["exit_attempt"] for row in rows
                if row.get("state") == "filled"
                and isinstance(row.get("exit_attempt"), str)
            }
            attempt_clause = ""
            if attempts:
                placeholders = ",".join("?" for _ in attempts)
                attempt_clause = f" OR h.exit_attempt IN ({placeholders})"
            by_attempt, primary = defaultdict(list), defaultdict(list)
            for record in db.execute(
                f"""SELECT r.instrument_key, r.direction, r.net_pnl, r.currency,
                          r.closed_at, r.round_id, h.exit_attempt, h.exit_report_ref,
                          MIN(e.occurred_at) AS settled
                   FROM held_exit_rounds h JOIN rounds r USING (round_id)
                   LEFT JOIN trade_events e ON e.round_id=r.round_id
                     AND e.event_type='settle'
                   WHERE r.environment='SIMULATE'
                     AND (h.exit_report_ref=? OR (r.closed_at>=? AND r.closed_at<?)
                          {attempt_clause})
                   GROUP BY r.round_id""",
                (reference, *window, *attempts),
            ):
                exact = record["exit_report_ref"] == reference
                closed = instant(record["closed_at"])
                today = closed is not None and starts <= closed < ends
                code = record["instrument_key"]
                if exact or today or record["exit_attempt"] in attempts:
                    by_attempt[record["exit_attempt"], code].append((exact, record))
                if exact:
                    primary[code].append(record)
            for row in rows:
                if row.get("state") != "filled" or (
                    row.get("product") != "crypto"
                    and row.get("exit_kind") == "trim-third"
                ):
                    continue
                code = row["code"]
                if "exit_attempt" in row:
                    attempt_rows = by_attempt[row["exit_attempt"], code]
                    matches = [
                        record for exact, record in attempt_rows
                        if exact or row.get("closed_at") == info["report_date"]
                    ]
                else:
                    matches = [
                        record for record in primary[code]
                        if "direction" not in row
                        or record["direction"] == row["direction"]
                    ]
                if len(matches) != 1:
                    continue
                [record] = matches
                settled = instant(record["settled"])
                closed = instant(record["closed_at"])
                net = decimal(record["net_pnl"])
                if (
                    closed is None or settled is None
                    or not closed <= settled <= now or net is None
                ):
                    continue
                net = _net_as_of(db, record["round_id"], net, now)
                row.update(net_pnl=str(net), currency=record["currency"])
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return


def read_favorite_display(directory, info):
    """Read the display-only snapshot bound to this verified revision."""
    digest = info.get("favorite_display_sha256")
    if digest is None:
        return None
    raw = private_bytes(directory / "favorite-display.json")
    document = strict_json(raw)
    if (
        sha256(raw).hexdigest() != digest
        or document.get("date") != info["report_date"]
        or document.get("revision") != info["revision"]
        or document.get("cutoff") != info["cutoff"]
    ):
        raise ValueError("daily favorites display binding does not match")
    return {tuple(key.split("|")): value for key, value in document["heat"].items()}


def manual_paper(paper, snapshot, report_day, revision):
    """Merge read-only manual trades into the existing four-column holdings."""
    if snapshot is None:
        return paper
    paper = paper or {
        "schema": "trend-v3-paper-entry.v1",
        "date": report_day,
        "report_version": revision,
        "results": [],
        "skipped": [],
    }
    holdings = paper.get("holdings") or snapshot.get("retained_holdings") or {
        "schema": "trend-v3-paper-holdings.v1",
        "date": report_day,
        "report_version": revision,
        "positions": [],
    }
    automatic = holdings["positions"]
    manual = snapshot["positions"]
    return paper | {
        "holdings": holdings | {
            "report_version": revision, "positions": [*automatic, *manual],
        },
        "manual_fills": snapshot.get("display_fills", ()),
        "manual_status": snapshot["state"],
    }


def _retained_for_manual(root, report_day, as_of, *, verified_only=True):
    from sqlite3 import Error as SQLiteError

    from .paper_store import retained_holdings

    try:
        return retained_holdings(
            root, report_day, "v01", as_of, verified_only=verified_only,
        )
    except (OSError, SQLiteError, ValueError):
        return None


def _overlap_instrument(market, code, *, universal):
    from .manual_trade import canonical_instrument

    if universal:
        return canonical_instrument(market, code)
    if market:
        code = code.removeprefix(market + ".")
    return market, code


def _matches_automatic_instrument(observed, manual):
    observed_market, observed_symbol = observed
    manual_market, manual_symbol = manual
    return observed_symbol == manual_symbol and (
        manual_market is None or observed_market == manual_market
    )


def _automatic_holdings(existing, *, universal):
    result = set()
    for row in (existing or {}).get("positions", ()):
        quantity = decimal(row.get("quantity"))
        market, code = row.get("market"), row.get("code")
        if not market or not code or not quantity:
            continue
        result.add((
            row.get("product"),
            _overlap_instrument(market, code.upper(), universal=universal),
            "long" if quantity > 0 else "short",
        ))
    return result


def _automatic_round_occurrences(root, as_of, *, universal, include_settlements):
    """Use verified automatic account rounds to flag a possible manual replay."""
    from sqlite3 import Error as SQLiteError

    from .kelly_ledger import KellyLedger
    from .kelly_paper_receipts import require_formal_ledger
    from .manual_trade import CONTRACT, MARKET, MARKETS, SYMBOL
    from .paper_evidence import TAIPEI

    path = root / "kelly-paper/paper-kelly.sqlite"
    markets_by_currency = {currency: market for market, currency in MARKETS.items()}
    openings, settlements = set(), set()
    try:
        with KellyLedger(path).read() as ledger:
            require_formal_ledger(ledger)
            for row in ledger.execute("""
                SELECT instrument_key, currency, direction, opened_at, closed_at
                FROM rounds WHERE environment='SIMULATE'
            """):
                opened = instant(row["opened_at"])
                if opened is None or opened > as_of:
                    continue
                code = row["instrument_key"].upper()
                market = markets_by_currency.get(row["currency"])
                if universal:
                    prefix, dot, symbol = code.partition(".")
                    if dot and MARKET.fullmatch(prefix) and (
                        prefix in MARKETS or prefix in ("CC", "CRYPTO")
                    ):
                        market, code = prefix, symbol
                market, code = _overlap_instrument(market, code, universal=universal)
                pattern = SYMBOL if universal else CONTRACT
                if market is not None and pattern.fullmatch(code):
                    instrument, direction = (market, code), row["direction"]
                    opened_day = opened.astimezone(TAIPEI).date().isoformat()
                    openings.add((instrument, direction, opened_day))
                    if include_settlements:
                        settlements.add((instrument, direction, opened_day, None))
                        closed = instant(row["closed_at"])
                        if closed is not None and opened <= closed <= as_of:
                            closed_day = closed.astimezone(TAIPEI).date().isoformat()
                            settlements.add((instrument, direction, closed_day, None))
    except (OSError, SQLiteError, ValueError):
        openings.clear()
        settlements.clear()
    if include_settlements:
        settlements.update(_automatic_gross_occurrences(root, as_of))
    return openings, settlements


def _automatic_gross_occurrences(root, as_of):
    from sqlite3 import Error as SQLiteError

    from .kelly_report import _gross_held_exits

    try:
        return {
            (
                _overlap_instrument(
                    row["execution"]["market"], row["code"], universal=True,
                ),
                "long", date, row["execution"]["product"],
            )
            for row in _gross_held_exits(root, as_of) or ()
            for date in (row.get("opened_at"), row["closed_at"])
            if date is not None
        }
    except (OSError, SQLiteError, ValueError, AttributeError, KeyError, TypeError):
        return set()


def _manual_record(manifest):
    snapshot = manifest["manual_snapshot"]
    return {
        key: manifest[key] for key in (
            "report_date", "revision", "source", "source_sha256",
            "display_sha256", "as_of",
        )
    } | {
        "state": snapshot["state"],
        "snapshot_sha256": sha256(encode(snapshot).encode()).hexdigest(),
        "positions": snapshot["positions"],
    }


def _read_manual_record(store, key):
    if store is None or not isinstance(key, str) or not HEX_DIGEST.fullmatch(key):
        return None
    try:
        require_private_dir(store.parent)
        require_private_dir(store)
        raw = private_bytes(store / (key + ".json"))
        if sha256(raw).hexdigest() == key:
            value = strict_json(raw)
            if isinstance(value, dict):
                return value
    except (OSError, ValueError):
        pass
    return None


def _matching_manual_record(store, manifest):
    record = _manual_record(manifest)
    key = sha256(encode(record).encode()).hexdigest()
    return _read_manual_record(store, key) == record


def _prior_manual_record(store, report_day, as_of, ref=None):
    """Resolve an independently retained projection within its verified scope."""
    if store is None:
        return None, None, False
    refs, available = [], False
    if ref is not None:
        refs.append(ref)
    else:
        for pointer in store.glob("latest-*.json"):
            available = True
            try:
                if day(pointer.stem.removeprefix("latest-")) is not None:
                    refs.append(read_json(pointer)["record"])
            except (KeyError, OSError, ValueError):
                continue
    choices = []
    for key in refs:
        record = _read_manual_record(store, key)
        if record is None or record.get("state") != "verified":
            continue
        checked, date = instant(record.get("as_of")), day(record.get("report_date"))
        if (
            checked is not None and checked <= as_of and date is not None
            and date.isoformat() <= report_day
            and isinstance(record.get("positions"), list)
        ):
            choices.append((checked, date, key, record))
    if not choices:
        return None, None, available
    _, _, key, record = max(choices, key=lambda item: item[:3])
    return key, record, available


def _unavailable_manual(reason, ref=None, prior=None):
    positions = [] if prior is None else [
        row | {"stale": True} for row in prior["positions"]
    ]
    return {
        "state": "unavailable", "reason": reason, "positions": positions,
        "event_ids": [], "prior_attestation": ref,
    }


def manual_snapshot(
    root, report_day, as_of, *,
    verified_only=True, universal=False, with_delivery=False,
):
    """Read the journal or retain the last verified holdings as pending."""
    from sqlite3 import Error as SQLiteError

    from .manual_trade import (
        MARKETS,
        backfill_at,
        instrument_code,
        manual_host_evidence,
        read_snapshot,
    )
    from .paper_evidence import TAIPEI

    try:
        snapshot = read_snapshot(root, report_day, as_of, delivery=with_delivery)
    except (OSError, SQLiteError, ValueError, AttributeError, KeyError, TypeError):
        snapshot = {"state": "unavailable"}
    if snapshot["state"] in {"unavailable", "missing"}:
        store = manual_host_evidence(root)
        ref, prior, available = _prior_manual_record(store, report_day, as_of)
        if snapshot["state"] == "unavailable" or available or snapshot.get(
            "previously_initialized"
        ):
            return _unavailable_manual("journal_" + snapshot["state"], ref, prior)
        return None
    if not snapshot["fills"]:
        return None
    holdings = _retained_for_manual(
        root, report_day, as_of, verified_only=verified_only,
    )
    automatic = _automatic_holdings(holdings, universal=universal)
    include_settlements = universal and any(
        row["action"] == "closed_round" for row in snapshot["rounds"]
    )
    automatic_rounds, automatic_settlements = _automatic_round_occurrences(
        root, as_of, universal=universal, include_settlements=include_settlements,
    )
    overlapping = set()
    for row in snapshot["rounds"]:
        if row.get("overlap_confirmed_distinct"):
            continue
        instrument = _overlap_instrument(
            row.get("market"), row["contract"] if universal else instrument_code(row),
            universal=universal,
        )
        direction = row.get("direction")
        product = row.get("product", "future")
        if include_settlements and row["action"] == "closed_round":
            match = any(
                _matches_automatic_instrument(observed, instrument)
                and (direction is None or observed_direction == direction)
                and (product == "other" or observed_product in (None, product))
                for observed_product, observed, observed_direction in automatic
            ) or any(
                _matches_automatic_instrument(observed, instrument)
                and date == row["trade_day"]
                and (direction is None or observed_direction == direction)
                and (product == "other" or observed_product in (None, product))
                for observed, observed_direction, date, observed_product
                in automatic_settlements
            )
        else:
            match = (
                (product, instrument, direction) in automatic
                or (instrument, direction, row["trade_day"]) in automatic_rounds
            )
        if match:
            overlapping.add(row["round_id"])
    receipt_events, details, settled_days = [], [], {}
    for fill in snapshot["fills"]:
        if fill["action"] in {"close", "close_all", "closed_round"}:
            rid, date = fill["round_id"], fill["trade_day"]
            settled_days[rid] = max(date, settled_days.get(rid, date))
        late = backfill_at(fill["trade_day"], fill["recorded_at"])
        events = [(fill["event_id"], fill["recorded_at"]), *fill.get("updates", ())]
        observed_on_day = any(
            instant(at).astimezone(TAIPEI).date().isoformat() == report_day
            for _, at in events
        )
        if fill["trade_day"] == report_day or observed_on_day:
            receipt_events.extend(key for key, _ in events)
            fields = (
                "market", "contract", "direction", "action", "trade_day",
                "quantity", "outcome",
            )
            if "product" in fill:
                fields += (
                    "symbol", "code", "product", "currency", "unit", "pnl",
                    "pnl_basis", "return_base", "return_rate", "buy_average",
                    "sell_average", "group", "discipline",
                )
            details.append({key: fill[key] for key in fields if key in fill} | {
                "backfill_at": late,
                "overlap_pending": fill.get("overlap_pending", False)
                or fill["round_id"] in overlapping,
            })
    round_fields = (
        "round_id", "remaining", "group", "discipline", "outcome", "net_pnl",
        "return_base", "return_rate",
    )
    general_fields = (
        "trade_day", "symbol", "code", "product", "currency", "unit", "pnl",
        "pnl_basis", "buy_average", "sell_average",
    )
    rounds = []
    for row in snapshot["rounds"]:
        rid = row["round_id"]
        projected = {key: row[key] for key in round_fields if key in row}
        if "product" in row:
            projected.update({key: row[key] for key in general_fields if key in row})
        if universal and not row["remaining"] and row.get("outcome"):
            projected.update(
                trade_day=settled_days.get(rid, row["trade_day"]),
                symbol=row["contract"],
                code=instrument_code(row),
                product=row.get("product", "future"),
                currency=row.get("currency", MARKETS.get(row.get("market"))),
            )
        projected["overlap_pending"] = row["overlap_pending"] or rid in overlapping
        rounds.append(projected)
    result = {
        "state": "verified",
        "retained_holdings": holdings,
        "positions": [
            row for row in snapshot["positions"] if row["round_id"] not in overlapping
        ],
        "rounds": rounds,
        "display_fills": details,
        "event_ids": receipt_events,
    }
    if with_delivery:
        result["delivery"] = snapshot["delivery"]
    return result


def _retain_manual_attestation(root, manifest):
    """Archive host-verified source and display separately from report manifests."""
    from .manual_trade import manual_host_evidence

    snapshot = manifest.get("manual_snapshot")
    store = manual_host_evidence(root)
    if store is None or not snapshot:
        return
    try:
        config = store.parent.parent
        metadata = config.lstat()
        if (
            config.resolve(strict=True) != config or not config.is_dir()
            or metadata.st_uid != os.geteuid() or metadata.st_mode & 0o022
        ):
            return
        store.parent.mkdir(mode=0o700, exist_ok=True)
        require_private_dir(store.parent)
        store.mkdir(mode=0o700, exist_ok=True)
        require_private_dir(store)
        record = _manual_record(manifest)
        raw = encode(record).encode()
        key = sha256(raw).hexdigest()
        path = store / (key + ".json")
        if not path.exists():
            atomic_private(path, raw)
        if record["state"] != "verified" or _read_manual_record(store, key) != record:
            return
        pointer = store / f'latest-{manifest["report_date"]}.json'
        try:
            previous = _read_manual_record(store, read_json(pointer).get("record"))
        except (OSError, ValueError):
            previous = None
        if previous is None or instant(previous["as_of"]) < instant(record["as_of"]):
            atomic_private(pointer, encode({"record": key}).encode())
    except (OSError, ValueError, TypeError, KeyError):
        # An unavailable host store cannot widen the evidence on a later read.
        return


def _verify_manual_snapshot(
    root, report_day, as_of, manifest, *, verified_only=True, universal=False,
):
    from .manual_trade import manual_host_evidence

    snapshot = manifest.get("manual_snapshot")
    if not isinstance(snapshot, dict) or snapshot.get("event_ids") != manifest.get(
        "manual_events"
    ):
        raise ValueError("manual display source is unverified")
    store = manual_host_evidence(root)
    if snapshot.get("state") == "verified":
        current = manual_snapshot(
            root, report_day, as_of, verified_only=verified_only, universal=universal,
        )
        if (current or {}).get("state") != "unavailable":
            if current == snapshot:
                return snapshot
        elif _matching_manual_record(store, manifest):
            return snapshot
    elif snapshot.get("state") == "unavailable":
        reason = snapshot.get("reason")
        claim = snapshot.get("prior_attestation")
        ref, prior = None, None
        if claim is not None:
            ref, prior, _ = _prior_manual_record(store, report_day, as_of, ref=claim)
        if (
            reason in {"journal_unavailable", "journal_missing"}
            and snapshot == _unavailable_manual(reason, ref, prior)
            and (ref is None or _matching_manual_record(store, manifest))
        ):
            return snapshot
    raise ValueError("manual display does not match independent evidence")


def verified_display(root, info, *, manifest=None):
    """Recompute the display from immutable source and current durable paper state."""
    from .kelly_paper_source import frozen_report
    from .kelly_report import report_kelly

    report_day, revision = info["report_date"], info["revision"]
    evidence = root / "reports/_evidence" / report_day / revision
    if manifest is None:
        manifest = read_json(evidence / "paper-display.json")
    original = private_bytes(evidence / "reader-original.html")
    if (
        sha256(original).hexdigest() != info["report_sha256"]
        or manifest.get("source_sha256") != info["report_sha256"]
        or not isinstance(manifest.get("display_sha256"), str)
        or not HEX_DIGEST.fullmatch(manifest["display_sha256"])
        or manifest.get("source") != info["source"]
        or manifest.get("revision") != revision
        or manifest.get("report_date") != report_day
        or instant(manifest.get("as_of")) is None
    ):
        raise ValueError("daily display source binding does not match")
    as_of = instant(manifest["as_of"])
    source = frozen_report(root, report_day, revision, info["source"]["commit"])
    with_kelly = manifest.get("kelly") is True
    presentation = manifest.get("presentation")
    crypto_kelly = manifest.get("crypto_kelly", False)
    known_presentation = presentation is None or (
        isinstance(presentation, str) and presentation in _KELLY_TABLE_VERSIONS
    )
    if type(crypto_kelly) is not bool or not known_presentation:
        raise ValueError("daily display presentation is unavailable")
    is_decoupled = presentation in _DECOUPLED_PRESENTATIONS
    paper = stored_status(
        root, report_day, as_of, info, selection=source.selection,
        completed=presentation in _MODERN_PRESENTATIONS,
        standalone_holdings=is_decoupled,
        crypto_kelly=crypto_kelly,
    )
    snapshot = None
    if presentation in _MANUAL_PRESENTATIONS:
        snapshot = _verify_manual_snapshot(
            root,
            report_day,
            as_of,
            manifest,
            verified_only=is_decoupled,
            universal=presentation in _UNIVERSAL_MANUAL_PRESENTATIONS,
        )
        paper = manual_paper(paper, snapshot, report_day, revision)
    elif presentation == DECOUPLED_PRESENTATION:
        if "manual_snapshot" in manifest or "manual_events" in manifest:
            raise ValueError("manual display source is unverified")
    kelly = None
    if with_kelly:
        if source.info != info:
            raise ValueError("daily display source binding does not match")
        kelly = report_kelly(
            root, evidence, source, as_of,
            gross=_KELLY_TABLE_VERSIONS.get(presentation, 0) >= 4,
            manual=snapshot,
            allow_fallback=is_decoupled,
            standalone=None,
            crypto_kelly=crypto_kelly,
        )
    if paper is None and not with_kelly and presentation is None:
        raise ValueError("daily display state does not match")
    expected = display_bytes(
        original, paper, report_day, revision,
        favorite_heat=read_favorite_display(evidence, info),
        with_kelly=with_kelly, kelly=kelly, presentation=presentation,
    )
    if presentation in _KELLY_TABLE_VERSIONS and with_kelly != (
        b'<table class="kelly-stats">' in expected
    ):
        raise ValueError("daily display state does not match")
    if sha256(expected).hexdigest() != manifest.get("display_sha256"):
        raise ValueError("daily display state does not match")
    return expected


def _verified_manual_events(snapshot):
    return (
        isinstance(snapshot, dict)
        and snapshot.get("state") == "verified"
        and bool(snapshot.get("event_ids"))
    )


def _confirmed_manual_display(
    root, info, reader, manifest_path, events, delivery, *,
    delivered_digest=None, delivered_events=None, on_legacy_coverage=None,
):
    """Verify the local reader and check the event coverage of the host copy."""
    try:
        previous = read_json(manifest_path)
    except FileNotFoundError:
        previous = None
    reader_bytes = private_bytes(reader)
    reader_matches_manifest = True
    if previous is None:
        if sha256(reader_bytes).hexdigest() != info["report_sha256"]:
            raise ValueError("frozen reader does not match its verification")
        display_digest = info["report_sha256"]
    else:
        expected_display = verified_display(root, info, manifest=previous)
        reader_matches_manifest = reader_bytes == expected_display
        # The manifest is replaced first. A crash can leave an authentic
        # manifest alongside the frozen reader or the last host-bound display.
        if not reader_matches_manifest and sha256(reader_bytes).hexdigest() not in (
            info["report_sha256"], delivered_digest,
        ):
            raise ValueError("existing manual display does not match its verification")
        display_digest = previous["display_sha256"]
    event_set = set(events)
    explicit_covered = (
        delivered_events is not None and event_set.issubset(delivered_events)
    )
    if explicit_covered:
        if not reader_matches_manifest:
            raise ValueError("existing manual display does not match its verification")
    else:
        previous_matches = previous is not None and (
            delivered_digest is None or display_digest == delivered_digest
        )
        verified_manual_events = (
            list(previous.get("manual_events", ()))
            if previous is not None
            and previous.get("presentation") in _MANUAL_PRESENTATIONS
            else []
        )
        previous_covers = (
            previous_matches and event_set.issubset(verified_manual_events)
        )
        persist_legacy = (
            on_legacy_coverage is not None
            and delivered_events is None
            and previous_matches
            and reader_matches_manifest
        )
        all_delivered = all(
            delivery.get(event, {}).get("state") == "verified" for event in events
        )
        if not all_delivered:
            if persist_legacy:
                on_legacy_coverage(list(verified_manual_events))
            return None
        receipt_digest = (
            info["report_sha256"]
            if previous is None and delivered_digest is None
            else delivered_digest
        )
        binding = (info["report_date"], info["revision"], receipt_digest)
        fields = ("report_day", "revision", "digest")
        receipts_cover = receipt_digest is not None and all(
            tuple(delivery[event].get(key) for key in fields) == binding
            for event in events
        )
        if not reader_matches_manifest:
            if delivered_events is None:
                return _COVERAGE_UNKNOWN
            if receipts_cover:
                raise ValueError(
                    "existing manual display does not match its verification"
                )
            return None
        if not (previous_covers or receipts_cover):
            if delivered_events is None and not previous_matches:
                return _COVERAGE_UNKNOWN
            if persist_legacy:
                on_legacy_coverage(list(verified_manual_events))
            return None
    return {
        "revision": info["revision"],
        "display_sha256": display_digest,
        "manual_events": events,
        "already_confirmed": True,
    }


def refresh_report(
    root, report_day, release, now, *,
    trusted_manual=False, require_pending_manual=False,
    delivered_digest=None, delivered_events=None, on_legacy_coverage=None,
):
    """Update only the display; preserve every original report evidence byte."""
    import fcntl

    from .kelly_paper_source import FrozenReport
    from .kelly_report import report_kelly
    from .paper_authority import latest_report

    lock_path = root / "reports/_evidence/.paper-entry/display.lock"
    if not lock_path.parent.is_dir():
        available = manual_snapshot(
            root, report_day, now, universal=require_pending_manual,
        )
        if available is None or (
            require_pending_manual and not _verified_manual_events(available)
        ):
            return None
        lock_path.parent.mkdir(mode=0o700, exist_ok=True)
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        snapshot = manual_snapshot(
            root, report_day, now, universal=True, with_delivery=require_pending_manual,
        )
        if require_pending_manual and not _verified_manual_events(snapshot):
            return None
        source = FrozenReport(
            *latest_report(root, report_day, release, source_only=True)
        )
        info = source.info
        reader = root / "reports" / f"{report_day}.html"
        evidence = root / "reports/_evidence" / report_day / info["revision"]
        manifest_path = evidence / "paper-display.json"
        if require_pending_manual:
            delivery = snapshot.pop("delivery")
            events = snapshot["event_ids"]
            confirmed = _confirmed_manual_display(
                root, info, reader, manifest_path, events, delivery,
                delivered_digest=delivered_digest,
                delivered_events=delivered_events,
                on_legacy_coverage=on_legacy_coverage,
            )
            if confirmed is _COVERAGE_UNKNOWN:
                return None
            if confirmed is not None:
                return confirmed
        paper = stored_status(
            root, report_day, now, info, selection=source.selection,
            standalone_holdings=True,
        )
        presentation = (
            MANUAL_COHORT_PRESENTATION
            if snapshot is not None
            else DECOUPLED_PRESENTATION
        )
        paper = manual_paper(paper, snapshot, report_day, info["revision"])
        kelly = report_kelly(
            root, evidence, source, now,
            manual=snapshot, allow_fallback=True, standalone=None,
        )
        original_path = evidence / "reader-original.html"
        previous = None
        try:
            previous = read_json(manifest_path)
        except (OSError, ValueError):
            pass
        archived = original_path.exists()
        original = private_bytes(original_path if archived else reader)
        if sha256(original).hexdigest() != info["report_sha256"]:
            raise ValueError("daily report artifact digest does not match")
        output = display_bytes(
            original, paper, report_day, info["revision"],
            favorite_heat=read_favorite_display(evidence, info),
            kelly=kelly,
            presentation=presentation,
        )
        if paper is None and output == original and previous is None:
            return None
        if not archived:
            with NamedTemporaryFile(dir=evidence, prefix=".original-") as stream:
                stream.write(original)
                stream.flush()
                os.fsync(stream.fileno())
                os.link(stream.name, original_path)
        manifest = {
            "report_date": report_day,
            "revision": info["revision"],
            "source": info["source"],
            "source_sha256": info["report_sha256"],
            "display_sha256": sha256(output).hexdigest(),
            "as_of": now.isoformat(),
            "presentation": presentation,
            "crypto_kelly": True,
        }
        if snapshot is not None:
            manifest["manual_events"] = snapshot["event_ids"]
            manifest["manual_snapshot"] = snapshot
        if b'<table class="kelly-stats">' in output:
            manifest["kelly"] = True
        # Preserve authenticated evidence when this evaluation changes nothing.
        # Validate even when the reader equals the frozen original: source-only
        # verification intentionally does not authenticate a display manifest.
        unchanged = False
        try:
            evaluated_at = instant(previous.get("as_of")) if previous else None
            if (
                evaluated_at is not None
                and evaluated_at <= now
                and previous == manifest | {"as_of": previous["as_of"]}
                and private_bytes(reader) == output
                and verified_display(root, info) == output
                and manual_paper(
                    stored_status(
                        root, report_day, evaluated_at, info,
                        selection=source.selection,
                        standalone_holdings=True,
                    ),
                    previous.get("manual_snapshot"),
                    report_day, info["revision"],
                ) == paper
            ):
                unchanged = True
        except (OSError, ValueError, KeyError, TypeError):
            # Regenerate missing/stale/tampered evidence from verified frozen
            # source and the current evaluated durable state.
            pass
        if unchanged:
            manifest = previous
        if not unchanged:
            atomic_private(manifest_path, encode(manifest).encode())
            atomic_private(reader, output)
        if trusted_manual and private_bytes(reader) == output:
            _retain_manual_attestation(root, manifest)
        return manifest


def pending_until(root, report_day, release):
    """Bound host sync to saved outstanding orders across US midnight."""
    from .paper_authority import latest_report
    from .paper_store import transaction

    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    if not database.exists():
        return None
    latest_report(root, report_day, release, source_only=True)
    with transaction(database) as store:
        rows = store.execute(
            "SELECT attempts.item, plans.body FROM attempts JOIN plans "
            "ON plans.id=attempts.plan WHERE plans.report_day=? "
            "AND attempts.state IN ('active', 'unknown')",
            (report_day,),
        )
        deadlines = []
        for row in rows:
            plan = strict_json(row["body"])
            for line in plan["lines"]:
                if line["item"] == row["item"]:
                    closes = instant(line["closes_at"])
                    if closes is not None:
                        deadlines.append(closes)
    return max(deadlines, default=None)
