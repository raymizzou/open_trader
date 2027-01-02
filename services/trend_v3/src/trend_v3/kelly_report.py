"""Project verified simulated trades and settlement cohorts for a daily reader."""

import re
import sqlite3
from collections import defaultdict
from contextlib import ExitStack, nullcontext
from datetime import datetime, time, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256

from .kelly_ledger import KellyLedger, has_held_exit_rounds
from .kelly_paper_receipts import require_formal_ledger
from .kelly_paper_source import (
    authorized_attempt,
    frozen_report,
    has_position_history,
    held_exit_attempts,
    opening_group,
    read_execution,
    report_catalog,
    report_execution,
)
from .paper_authority import (
    HEX_DIGEST,
    HEX_SHA,
    REVISION,
    latest_report,
    private_bytes,
    read_json,
    strict_json,
)
from .paper_entry import _average_entry_matches, fingerprint
from .paper_evidence import (
    BRIDGE_MARKETS,
    TAIPEI,
    a_share_symbol,
    day,
    decimal,
    format_quantity,
    hk_symbol,
    identity,
    instant,
    paper_report_projection,
    product_for,
    quantity_decimal,
    quantity_value,
    text,
)
from .paper_facts import crypto_query_code, retained_bridge
from .paper_store import execution_line

HELD_EXIT_KELLY = "trend-v3-held-exit-kelly/v1"
_DISCIPLINE_VERSION = re.compile(r"v[0-9]+(?:\.[0-9]+)*")

_POSITION_FIELDS = ("code", "market", "product", "currency")
_CRYPTO_ROUND_SQL = "(r.currency='USDT' AND r.instrument_key GLOB 'CC.*')"
_UNVERIFIED = (AttributeError, KeyError, OSError, TypeError, ValueError, sqlite3.Error)
_INVALID_DATE = object()


def catalog(report, directory, as_of):
    """Verify the complete board independently of trade or seat eligibility."""
    selection = report.selection
    sources = selection.get("sources", {})
    parent = report.projection.get("collection", {}).get("parent_board", {})
    if "parent_board" in sources:
        source_key = "parent_board"
        board = selection.get("board", {})
        if (
            board.get("coverage") != "complete_visual"
            or board.get("scope") != "金融资产"
        ):
            return None
    elif sources.get("board") == parent.get("source") == "board-acquisition.json":
        source_key = "board"
        if parent.get("state") != "verified" or parent.get("complete") is not True:
            return None
    else:
        observed = instant(parent.get("observed_at"))
        if observed is not None and observed <= as_of:
            return report_catalog(report)["groups"]
        return None

    source = sources[source_key]
    if source != "board-acquisition.json":
        return None
    raw = private_bytes(directory / source)
    if sha256(raw).hexdigest() != selection["source_sha256"][source_key]:
        return None
    proof = strict_json(raw)
    report_day = report.info["report_date"]
    cutoff = instant(report.info.get("cutoff"))
    # At 16:00 Taipei the capture window rolls to the next report.
    window_end = datetime.combine(day(report_day), time(16), TAIPEI)
    observed = instant(proof.get("observed_at"))
    version = proof.get("board_version", proof.get("page_timestamp"))
    rows = proof.get("rows")
    size = proof.get("header_count")
    if not (
        proof.get("mode") == "fresh"
        and proof.get("report_date") == report_day
        and proof.get("attempted") is True
        and (proof.get("app"), proof.get("page"), proof.get("group"))
        == ("趋势动物Pro", "大类资产", "金融资产")
        and proof.get("coverage") == "complete"
        and proof.get("tail_seen") is True
        and type(proof.get("board_api_calls")) is int
        and proof["board_api_calls"] == 0
        and all(text(proof.get(key)) for key in (
            "head_evidence", "tail_evidence", "page_timestamp",
        ))
        and text(version)
        and report.projection.get("board_version") == version
        and observed is not None
        and timedelta(0) < window_end - observed <= timedelta(days=1)
        and cutoff is not None
        and observed <= cutoff
        and observed <= as_of
        and isinstance(rows, list)
        and type(size) is int
        and len(rows) == size > 0
    ):
        return None
    if source_key == "board" and (
        parent.get("version") != version
        or instant(parent.get("observed_at")) != observed
        or parent.get("row_count") != size
        or [{k: row[k] for k in ("name", "strength", "row_date")} for row in rows]
        != [
            {k: row[k] for k in ("name", "strength", "row_date")}
            for row in parent["groups"]
        ]
    ):
        return None
    groups = []
    for row in rows:
        name, strength, row_day = (
            row.get("name"), decimal(row.get("strength")), day(row.get("row_date")),
        )
        if (
            not text(name)
            or name != name.strip()
            or strength is None
            or not 0 <= strength <= 100
            or row_day is None
            or row_day > day(report_day)
        ):
            return None
        groups.append(name)
    return groups if len(set(groups)) == size else None


def _board_rows_map(values, limit_day):
    rows = {}
    if not isinstance(values, list):
        return rows
    for row in values:
        if not isinstance(row, dict):
            continue
        name = row.get("name")
        row_day = day(row.get("row_date"))
        strength = decimal(row.get("strength"))
        if (
            text(name)
            and name == name.strip()
            and row_day is not None
            and row_day <= limit_day
            and strength is not None
            and 0 <= strength <= 100
        ):
            rows.setdefault(name, {
                "name": name,
                "strength": row["strength"],
                "row_date": row["row_date"],
            })
    return rows


def _board_gap_key(row, limit_day):
    if not isinstance(row, dict):
        return None
    name = row.get("name")
    row_day = day(row.get("row_date"))
    if (
        text(name)
        and name == name.strip()
        and row_day is not None
        and row_day <= limit_day
        and row.get("field") == "strength"
    ):
        return name, row["row_date"]
    return None


def _board_api_evidence(proof, observed, version, cutoff, as_of):
    calls = proof.get("board_api_calls")
    fallback = proof.get("fallback")
    if type(calls) is not int or calls <= 0 or not isinstance(fallback, dict):
        return {}
    fb_observed = instant(fallback.get("observed_at"))
    if (
        fallback.get("state") == "verified"
        and fallback.get("group") == "金融资产"
        and text(version)
        and fallback.get("version") == version
        and text(fallback.get("source"))
        and text(fallback.get("authorization"))
        and fb_observed is not None
        and observed <= fb_observed <= cutoff
        and fb_observed <= as_of
    ):
        return fallback
    return {}


def _board_fallback_rows(fallback, gaps, visual_rows, row_dates, limit_day):
    if not fallback or not isinstance(gaps, list):
        return {}
    recorded = {_board_gap_key(gap, limit_day) for gap in gaps} - {None}
    values = fallback.get("rows")
    if not isinstance(values, list) or not values:
        return {}
    accepted = _board_rows_map(values, limit_day)
    if len(accepted) != len(values):
        return {}
    for row in values:
        name = row["name"]
        if (
            _board_gap_key(row, limit_day) not in recorded
            or name in visual_rows
            or row_dates.get(name) not in (None, row["row_date"])
        ):
            return {}
    return accepted


def _unavailable_api_board(proof, observed, cutoff, as_of, limit_day, proj_version):
    version = proof.get("board_version")
    if proj_version is not None and version != proj_version:
        return None
    fallback = _board_api_evidence(proof, observed, version, cutoff, as_of)
    values = fallback.get("rows")
    rows = _board_rows_map(values, limit_day)
    count = fallback.get("row_count")
    if (
        not proof.get("rows")
        and fallback.get("complete") is True
        and text(fallback.get("tail_evidence"))
        and type(count) is int
        and count > 0
        and isinstance(values, list)
        and count == len(rows) == len(values)
    ):
        return rows, instant(fallback["observed_at"]), version, count
    return None


def _board_parent_consistent(parent, version, observed, count, combined, complete):
    if (
        (parent.get("version") is not None and parent.get("version") != version)
        or (
            parent.get("observed_at") is not None
            and instant(parent.get("observed_at")) != observed
        )
        or (
            parent.get("row_count") is not None
            and count is not None
            and parent.get("row_count") != count
        )
    ):
        return False
    parent_groups = parent.get("groups")
    if parent_groups is None:
        return not complete
    if not isinstance(parent_groups, list):
        return False
    normalized = []
    for row in parent_groups:
        if not isinstance(row, dict):
            return False
        normalized.append({
            k: row.get(k) for k in ("name", "strength", "row_date")
        })
    if parent.get("complete") is True or complete:
        return (
            parent.get("state") == "verified"
            and parent.get("version") == version
            and instant(parent.get("observed_at")) == observed
            and parent.get("row_count") == len(combined)
            and normalized == list(combined.values())
        )
    return all(
        row.get("name") in combined and combined[row["name"]] == row
        for row in normalized
    )


def _current_board_groups(report, directory, as_of):
    """Return (groups, strict_complete, prior_complete, tampered)."""
    strict = None
    try:
        strict = catalog(report, directory, as_of)
    except _UNVERIFIED:
        strict = None
    if strict:
        return strict, True, True, False

    selection = report.selection
    sources = selection.get("sources", {})
    parent = report.projection.get("collection", {}).get("parent_board", {})
    source_key = None
    if "parent_board" in sources:
        source_key = "parent_board"
    elif sources.get("board") == parent.get("source") == "board-acquisition.json":
        source_key = "board"

    report_day = report.info["report_date"]
    limit_day = day(report_day)
    cutoff = instant(report.info.get("cutoff"))
    if cutoff is None or limit_day is None:
        return [], False, False, False

    if source_key is not None:
        source = sources[source_key]
        if source != "board-acquisition.json":
            return [], False, False, False
        try:
            raw = private_bytes(directory / source)
            expected_sha = selection["source_sha256"][source_key]
        except _UNVERIFIED:
            return [], False, False, True
        if sha256(raw).hexdigest() != expected_sha:
            return [], False, False, True
        try:
            proof = strict_json(raw)
        except _UNVERIFIED:
            return [], False, False, True
        if not isinstance(proof, dict):
            return [], False, False, True

        window_end = datetime.combine(limit_day, time(16), TAIPEI)
        observed = instant(proof.get("observed_at"))
        calls = proof.get("board_api_calls")
        if not (
            proof.get("mode") == "fresh"
            and proof.get("report_date") == report_day
            and type(calls) is int
            and calls >= 0
            and observed is not None
            and timedelta(0) < window_end - observed <= timedelta(days=1)
            and observed <= cutoff
            and observed <= as_of
        ):
            return [], False, False, False

        proj_version = report.projection.get("board_version")
        version = proof.get("board_version", proof.get("page_timestamp"))
        if proof.get("attempted") is not True:
            restriction = proof.get("restriction")
            if not (
                proof.get("attempted") is False
                and isinstance(restriction, dict)
                and restriction.get("applies_to") == "scheduled_daily_financial_board"
                and all(text(restriction.get(key)) for key in ("source", "evidence"))
            ):
                return [], False, False, False
            unavailable = True
        else:
            scope_ok = (
                (proof.get("app"), proof.get("page"), proof.get("group"))
                == ("趋势动物Pro", "大类资产", "金融资产")
                and text(proof.get("page_evidence", proof.get("head_evidence")))
                and text(proof.get("page_timestamp"))
                and text(version)
                and (proj_version is None or proj_version == version)
            )
            if not scope_ok and not (
                text(proof.get("blocking_step")) and proof.get("coverage") != "complete"
            ):
                return [], False, False, False
            unavailable = (
                not scope_ok
                or proof.get("coverage") == "unavailable"
                or proof.get("visual_status") == "unavailable"
            )

        if unavailable:
            board = _unavailable_api_board(
                proof, observed, cutoff, as_of, limit_day, proj_version,
            )
            if board is None:
                return [], False, False, False
            rows, api_observed, api_version, count = board
            if source_key == "board" and not _board_parent_consistent(
                parent, api_version, api_observed, count, rows, True,
            ):
                return [], False, False, False
            return list(rows), False, True, False

        values = proof.get("rows")
        values = values if isinstance(values, list) else []
        visual_rows = _board_rows_map(values, limit_day)
        row_dates = {
            row["name"]: (
                row["row_date"]
                if day(row.get("row_date")) is not None
                else (_INVALID_DATE if row.get("row_date") is not None else None)
            )
            for row in values
            if isinstance(row, dict)
            and text(row.get("name"))
            and row["name"] == row["name"].strip()
        }
        count = proof.get("header_count")
        closed_scope = (
            type(count) is int
            and count > 0
            and len(row_dates) == len(values)
            and proof.get("tail_seen") is True
            and text(proof.get("tail_evidence"))
        )
        visual_complete = closed_scope and count == len(visual_rows) == len(values)
        if visual_complete and calls != 0:
            return [], False, False, False
        fallback_rows = {}
        if not visual_complete:
            evidence = _board_api_evidence(proof, observed, version, cutoff, as_of)
            fallback_rows = _board_fallback_rows(
                evidence, proof.get("gaps"), visual_rows, row_dates, limit_day,
            )
        combined = visual_rows | fallback_rows
        prior_complete = (visual_complete and calls == 0) or (
            bool(fallback_rows)
            and closed_scope
            and count == len(combined)
            and row_dates.keys() <= combined.keys()
            and (proj_version is None or proj_version == version)
        )
        if not prior_complete and proof.get("coverage") == "complete":
            return [], False, False, False
        if source_key == "board" and not _board_parent_consistent(
            parent, version, observed, count, combined, prior_complete,
        ):
            return [], False, False, False
        return list(combined.keys()), False, prior_complete, False

    # Projection-only partial parent_board fallback (no board-acquisition.json bound).
    observed = instant(parent.get("observed_at"))
    board_day = day(report.projection.get("board_date"))
    proj_version = report.projection.get("board_version")
    if (
        isinstance(parent, dict)
        and parent.get("state") == "verified"
        and parent.get("complete") is not True
        and parent.get("group", "金融资产") == "金融资产"
        and text(parent.get("source"))
        and text(proj_version)
        and parent.get("version") == proj_version
        and board_day is not None
        and board_day <= limit_day
        and parent.get("data_date") == report.projection.get("board_date")
        and observed is not None
        and observed <= cutoff
        and observed <= as_of
        and isinstance(parent.get("groups"), list)
    ):
        groups, seen = [], set()
        for row in parent["groups"]:
            if not isinstance(row, dict):
                continue
            name = row.get("name")
            strength = decimal(row.get("strength"))
            row_day_raw = row.get("row_date")
            row_day_ok = row_day_raw is None or (
                (rd := day(row_day_raw)) is not None and rd <= limit_day
            )
            if (
                text(name)
                and name == name.strip()
                and name not in seen
                and row.get("state", "verified") == "verified"
                and strength is not None
                and 0 <= strength <= 100
                and row_day_ok
            ):
                seen.add(name)
                groups.append(name)
        return groups, False, False, False
    return [], False, False, False


def _prior_complete_catalog(root, report_day, revision, cutoff, as_of):
    """Return groups from the most recent authenticated complete board <= cutoff."""
    evidence_root = root / "reports/_evidence"
    if not evidence_root.is_dir() or not REVISION.fullmatch(revision):
        return []
    current_rev_num = int(revision[1:])
    candidates = []
    for day_dir in evidence_root.iterdir():
        cand_day = day_dir.name
        if not day_dir.is_dir() or day(cand_day) is None or cand_day > report_day:
            continue
        for rev_dir in day_dir.iterdir():
            cand_rev = rev_dir.name
            if (
                not rev_dir.is_dir()
                or not REVISION.fullmatch(cand_rev)
                or (cand_day == report_day and int(cand_rev[1:]) >= current_rev_num)
            ):
                continue
            try:
                info = read_json(rev_dir / "report-verification.json")
                cand_cutoff = instant(info.get("cutoff"))
                commit = info.get("source", {}).get("commit")
            except _UNVERIFIED:
                continue
            if (
                cand_cutoff is None
                or cand_cutoff > cutoff
                or cand_cutoff > as_of
                or not isinstance(commit, str)
                or not HEX_SHA.fullmatch(commit)
            ):
                continue
            candidates.append((
                cand_cutoff, cand_day, int(cand_rev[1:]), cand_rev, commit,
                info, rev_dir,
            ))
    candidates.sort(key=lambda item: item[:3], reverse=True)
    for _, cand_day, _, cand_rev, commit, info, rev_dir in candidates:
        try:
            prior = frozen_report(root, cand_day, cand_rev, commit)
            if prior.info != info:
                continue
            prior_groups, _, prior_complete, tampered = _current_board_groups(
                prior, rev_dir, as_of,
            )
            if prior_groups and prior_complete and not tampered:
                return prior_groups
        except _UNVERIFIED:
            continue
    return []


def _ledger_groups(ledger, as_of, *, crypto_kelly=True):
    """Extract verified SIMULATE source groups from paper-kelly.sqlite <= as_of."""
    if ledger is None:
        return set()
    found = set()
    rows = ledger.execute(
        f"""SELECT r.source_group, r.opened_at, r.closed_at, r.net_pnl,
                  MIN(e.occurred_at) AS settled_at
           FROM rounds AS r LEFT JOIN trade_events AS e
               ON e.round_id=r.round_id AND e.event_type='settle'
           WHERE r.environment='SIMULATE'
             AND (? OR NOT {_CRYPTO_ROUND_SQL})
           GROUP BY r.round_id""",
        (crypto_kelly,),
    )
    for row in rows:
        group = row["source_group"]
        if not text(group) or group != group.strip():
            continue
        opened = instant(row["opened_at"])
        closed = instant(row["closed_at"])
        settled = instant(row["settled_at"])
        if opened is not None and opened <= as_of:
            found.add(group)
        elif (
            opened is None
            and closed is not None
            and settled is not None
            and closed <= settled <= as_of
            and decimal(row["net_pnl"]) is not None
        ):
            found.add(group)
    return found


def _manual_attributed_groups(snapshot):
    if not isinstance(snapshot, dict) or snapshot.get("state") != "verified":
        return set()
    groups = set()
    for row in snapshot.get("rounds", ()):
        group = row.get("group")
        if (
            not row.get("overlap_pending")
            and text(group)
            and group == group.strip()
        ):
            groups.add(group)
    return groups


def _opening_label(report, line, evidence_root):
    rows = retained_bridge(
        report.projection, report.selection, report.info, evidence_root,
    )
    if rows is None:
        group = opening_group(report, line)
        projection = paper_report_projection(
            report.projection, report.selection, report.info,
        )
        assets = [
            asset
            for seat in projection[line["direction"]]
            if seat["name"] == group
            for asset in seat["direct"]
            if identity(asset["instrument_id"]) == line["instrument_id"]
        ]
        (asset,) = assets
        return group, asset["name"], asset["code"]

    matching = [
        row for row in rows
        if identity(row.get("identity")) == line["instrument_id"]
    ]
    if any(row["state"] == "conflict" for row in matching):
        raise ValueError("opening source is conflicted")
    (row,) = [row for row in matching if row["state"] == "qualified"]
    code = row["code"]
    market = BRIDGE_MARKETS.get(row["market"], row["market"])
    perpetual = line["product"] == "crypto" and line.get("contract_type") == "PERPETUAL"
    missing_stock_currency = False
    if perpetual:
        _, base = crypto_query_code(code, row.get("currency"))
        order_code = f"CC.{base}USDT"
        currency_matches = (
            line["currency"] == "USDT" and row.get("currency") in (None, "USD", "USDT")
        )
    elif market in {"CN", "SH", "SZ"}:
        exchange, symbol = a_share_symbol(market, code, explicit=True)
        order_code = f"{exchange}.{symbol}"
        code = f"{symbol}.{exchange}"
        missing_stock_currency = (
            exchange is not None and line["product"] == "stock"
            and row["currency"] is None and line["currency"] == "CNY"
        )
    elif line["product"] == "future":
        order_code = (
            line["code"] if line["economic_instrument"] == code.upper() else None
        )
    elif market == "HK" and line["product"] == "stock":
        order_code = f"HK.{hk_symbol(code)}"
        missing_stock_currency = row["currency"] is None and line["currency"] == "HKD"
    else:
        order_code = f"{'CC' if market == 'CRYPTO' else market}.{code}"
    if not perpetual:
        currency_matches = (
            row["currency"] == line["currency"] or missing_stock_currency
        )
    if (
        line.get("observation_paths") != [row["projection_path"]]
        or row["section"] != "大类直属"
        or row["direction"] != line["direction"]
        or row["actual_day"] != line["signal_date"]
        or not currency_matches
        or market != BRIDGE_MARKETS.get(line["market"], line["market"])
        or product_for(row["instrument_type"], market) != line["product"]
        or order_code != line["code"]
    ):
        raise ValueError("opening source is unverified")
    return row["group"], row["name"], code


def _open_positions(db, as_of, *, include_unvalued=False):
    result = {}
    for row in db.execute("SELECT * FROM position_history"):
        at = instant(row["as_of"])
        if at is None:
            raise ValueError("position observation time is unverified")
        key = row["identity"]
        previous = result.get(key)
        if at > as_of or previous is not None and at < previous[0]:
            continue
        position = strict_json(row["body"])
        if instant(position.get("as_of")) != at:
            raise ValueError("position observation identity is unverified")
        if previous is not None and at == previous[0] and previous[1] != position:
            position = None
        result[key] = (at, position)
    return {
        key: (at, position)
        for key, (at, position) in result.items()
        if position is not None
        and position.get("source") is None and decimal(position.get("quantity"))
        # Legacy unattributed reads can carry forward quantity and cost, but
        # remove the only independent broker valuation. Do not revive that row.
        and (
            decimal(position.get("unrealized_pnl")) is not None
            or include_unvalued and (
                position.get("attribution_verified") is True
                or position.get("product") == "stock"
                and position.get("take_profit_attempts")
            )
        )
    }


def _position_attempts(db, positions, as_of, *, include_unreconciled_reductions=False):
    candidates = defaultdict(list)
    for row in db.execute(
        "SELECT attempts.*, plans.body, plans.created FROM attempts "
        "JOIN plans ON attempts.plan = plans.id"
    ):
        filled = quantity_decimal(row["filled"])
        unreconciled_terminal = (
            include_unreconciled_reductions
            and row["state"] in {"cancelled", "rejected"}
            and row["reconciled"] is None
        )
        if (
            not filled
            and row["state"] not in {"active", "unknown"}
            and not unreconciled_terminal
        ):
            continue
        created = instant(row["created"])
        if created is None:
            raise ValueError("opening plan creation time is unverified")
        if created > as_of:
            continue
        plan = strict_json(row["body"])
        (line,) = [line for line in plan["lines"] if line["item"] == row["item"]]
        execution = execution_line(db, plan, line, row)
        if execution is None:
            continue
        _, line = execution
        if not filled and unreconciled_terminal and line["product"] != "crypto" and (
            line.get("exit_kind") != "trim-third"
            or (
                line["product"] == "stock" and row["state"] == "rejected"
                and filled == 0
            )
        ):
            continue
        key = fingerprint([line["account_identity"]] + [
            line[field] for field in (*_POSITION_FIELDS, "multiplier")
        ])
        if key in positions:
            _, position = positions[key]
            flat = quantity_decimal(position["flat_attempts"].get(row["token"], 0))
            if not filled or filled > (flat or 0):
                candidates[key].append((row["token"], plan))
    return candidates


def _ledger_agrees(ledger, source, group, line, attempt, as_of, *, crypto_kelly=True):
    if ledger is None:
        return True
    account = line["account_identity"]
    prefix = (
        "binance-order/" if crypto_kelly and line.get("product") == "crypto"
        else "futu-order/"
    )
    receipt = prefix + fingerprint([account, attempt["order_id"]])
    rounds = ledger.execute(
        """SELECT DISTINCT rounds.* FROM rounds
        JOIN trade_events USING (round_id)
        WHERE receipt_ref=? AND event_type IN ('buy', 'sell')""",
        (receipt,),
    ).fetchall()
    if not rounds:
        return True
    (row,) = rounds
    closed = instant(row["closed_at"])
    return (
        (row["account_key"], row["environment"], row["instrument_key"],
         row["direction"], row["source_group"], row["report_ref"], row["currency"])
        == (account, "SIMULATE", line["code"],
            line["direction"], group, source.ref, line["currency"])
        and (row["closed_at"] is None or closed is not None and as_of < closed)
    )


def _open_trades(root, as_of, groups, ledger, *, crypto_kelly=True):
    evidence_root = root / "reports/_evidence"
    database = evidence_root / ".paper-entry/state.sqlite3"
    if not database.exists():
        return []
    trades, sources, snapshots = [], {}, {}
    trimmed_stocks = None
    with read_execution(database) as (db, schema):
        if not has_position_history(schema):
            return []
        positions = _open_positions(db, as_of)
        for key, candidates in _position_attempts(db, positions, as_of).items():
            position_at, position = positions[key]
            use_crypto = crypto_kelly and position.get("product") == "crypto"
            stock_trim = (
                position.get("product") == "stock"
                and position.get("take_profit_attempts")
            )
            if stock_trim:
                if trimmed_stocks is None:
                    from .paper_exit import stock_origins

                    trimmed_stocks = {
                        row["position"]: row
                        for row in stock_origins(root, as_of, execution=(db, schema))
                    }
                origin = trimmed_stocks.get(key, {}).get("origin")
                if not origin or not origin.get("take_profit_triggered"):
                    continue
                candidates = [row for row in candidates if row[0] == origin["attempt"]]
            if use_crypto:
                if position.get("attribution_verified") is not True:
                    continue
                trims = position.get("take_profit_attempts", ())
                candidates = [row for row in candidates if row[0] not in trims]
            if len(candidates) != 1:
                continue
            [(token, plan)] = candidates
            try:
                date, revision = plan["date"], plan["report_version"]
                if position["flat_attempts"].get(token, 0):
                    continue
                if (date, revision) not in sources:
                    path = evidence_root / date / revision / "report-verification.json"
                    if day(date) is None or not REVISION.fullmatch(revision):
                        continue
                    info = read_json(path)
                    source = frozen_report(
                        root, date, revision, info["source"]["commit"],
                    )
                    source_cutoff = instant(source.info["cutoff"])
                    if source_cutoff is None or source_cutoff > as_of:
                        continue
                    sources[date, revision] = source
                    snapshots[date, revision] = report_execution(db, schema, source)
                source = sources[date, revision]
                attempt, line, _, earliest = authorized_attempt(
                    token, snapshots[date, revision],
                )
                reconciled = instant(attempt["reconciled"])
                multiplier = decimal(line["multiplier"])
                cost = decimal(attempt["filled_notional"])
                if (
                    reconciled is None
                    or not earliest <= reconciled <= position_at
                    or multiplier is None or multiplier <= 0
                    or cost is None or cost <= 0
                    or line["direction"] not in {"long", "short"}
                    or any(
                        position.get(field) != line[field] for field in _POSITION_FIELDS
                    )
                ):
                    continue
                average = decimal(position["average_entry"])
                if use_crypto:
                    shares = quantity_decimal(attempt["filled"])
                    planned = quantity_decimal(attempt["quantity"])
                    remaining = quantity_decimal(position["quantity"])
                    if (
                        shares is None or planned is None or remaining is None
                        or not 0 < shares <= planned
                        or not 0 < abs(remaining) <= shares
                        or (remaining > 0) != (line["direction"] == "long")
                        or average is None or average <= 0
                        or not _average_entry_matches(
                            cost / shares / multiplier, average, line,
                        )
                    ):
                        continue
                    quantity = format_quantity(abs(remaining))
                    price = format_quantity(average)
                else:
                    shares = attempt["filled"]
                    if (
                        type(shares) is not int or not 0 < shares <= attempt["quantity"]
                        or not stock_trim and decimal(position["quantity"]) != (
                            shares if line["direction"] == "long" else -shares
                        )
                    ):
                        continue
                    entry_price = decimal(origin["average_entry"]) if stock_trim else (
                        cost / shares / multiplier
                    )
                    if average != entry_price:
                        continue
                    quantity = (
                        int(decimal(position["quantity"])) if stock_trim else shares
                    )
                    price = format(entry_price, "f")
                group, name, code = _opening_label(source, line, evidence_root)
                if (
                    (groups is not None and group not in groups)
                    or not text(group)
                    or not text(name)
                    or not text(code)
                ):
                    continue
                if not _ledger_agrees(
                    ledger, source, group, line, attempt, as_of,
                    crypto_kelly=crypto_kelly,
                ):
                    continue
            except _UNVERIFIED:
                continue
            trade = {
                "group": group,
                "name": name,
                "code": line["code"] if use_crypto else code,
                "quantity": quantity, "price": price,
                "currency": line["currency"], "product": line["product"],
                "date": date, "revision": revision, "state": attempt["state"],
            }
            if line["product"] == "crypto" and not crypto_kelly:
                trade["legacy_unit"] = True
            trades.append(trade)
    return sorted(trades, key=lambda row: (
        row["group"], row["code"], row["date"], row["revision"], row["quantity"],
        row["price"],
    ))


def _held_exit_cohort(report):
    """Read the publication-bound rule, leaving previous editions unchanged."""
    marker = report.selection.get("held_exit_kelly")
    if marker is None:
        return False, None
    if not isinstance(marker, dict) or marker.get("schema") != HELD_EXIT_KELLY:
        raise ValueError("invalid held exit history policy")
    rule = marker.get("discipline")
    if rule is None:
        return True, None
    if (
        rule["release"] != report.info["source"]["commit"]
        or not HEX_DIGEST.fullmatch(rule["sha256"])
        or not _DISCIPLINE_VERSION.fullmatch(rule["version"])
    ):
        raise ValueError("unverified held exit history discipline")
    return True, rule["version"]


def _settled_held_exits(ledger, as_of, *, crypto_only=False, crypto_kelly=True):
    """Read only imported, fee-settled official held exits."""
    if ledger is None or not has_held_exit_rounds(ledger):
        return []
    rows = ledger.execute(
        f"""SELECT r.round_id, r.instrument_key, r.source_group, r.report_ref,
                  r.currency, r.direction, r.opened_at, r.closed_at, r.net_pnl,
                  r.return_base,
                  h.discipline_version, h.discipline_release, h.discipline_sha256,
                  MIN(e.occurred_at) AS settled_at
           FROM held_exit_rounds h JOIN rounds r USING (round_id)
           JOIN trade_events e USING (round_id)
           WHERE r.environment='SIMULATE' AND r.direction IN ('long', 'short')
             AND e.event_type='settle' AND r.net_pnl IS NOT NULL
             AND (NOT ? OR {_CRYPTO_ROUND_SQL})
             AND (? OR NOT {_CRYPTO_ROUND_SQL})
           GROUP BY r.round_id
           ORDER BY r.closed_at, r.instrument_key, r.round_id""",
        (crypto_only, crypto_kelly),
    )
    settled = []
    with localcontext(prec=64):
        for row in rows:
            closed, confirmed = instant(row["closed_at"]), instant(row["settled_at"])
            if confirmed is not None and confirmed > as_of:
                continue
            net, base = decimal(row["net_pnl"]), decimal(row["return_base"])
            date, revision, digest = row["report_ref"].split("/")
            version = row["discipline_version"]
            is_crypto = (
                row["currency"] == "USDT" and row["instrument_key"].startswith("CC.")
            )
            if (
                closed is None or confirmed is None or confirmed < closed or net is None
                or day(date) is None or not REVISION.fullmatch(revision)
                or not HEX_DIGEST.fullmatch(digest) or not text(row["source_group"])
                or not _DISCIPLINE_VERSION.fullmatch(version)
                or not HEX_SHA.fullmatch(row["discipline_release"])
                or not HEX_DIGEST.fullmatch(row["discipline_sha256"])
                or not is_crypto and (
                    row["direction"] != "long"
                    or row["currency"] not in {"USD", "HKD", "CNY"}
                )
            ):
                raise ValueError("unverified held exit settlement")
            net = _net_as_of(ledger, row["round_id"], net, as_of)
            trade = {
                "group": row["source_group"], "discipline": version,
                "code": row["instrument_key"], "currency": row["currency"],
                "net": net, "base": base, "date": date, "revision": revision,
                "closed_at": closed.astimezone(TAIPEI).date().isoformat(),
            }
            if is_crypto:
                trade.update(_crypto_settled_details(ledger, row))
            settled.append(trade)
    return settled


def _crypto_settled_details(ledger, row):
    quantities = dict.fromkeys(("buy", "sell"), Decimal(0))
    notionals = dict.fromkeys(quantities, Decimal(0))
    for side, quantity, notional in ledger.execute(
        """SELECT event_type, quantity, notional FROM trade_events
           WHERE round_id=? AND event_type IN ('buy', 'sell')""",
        (row["round_id"],),
    ):
        quantities[side] += Decimal(quantity)
        notionals[side] += Decimal(notional)
    opened = instant(row["opened_at"])
    if not quantities["buy"] == quantities["sell"] > 0 or opened is None:
        raise ValueError("unverified crypto exit fills")
    return {
        "product": "crypto", "direction": row["direction"],
        "sample_id": "ledger:" + row["round_id"],
        "quantity": format_quantity(quantities["buy"]),
        "buy_average": format_quantity(notionals["buy"] / quantities["buy"]),
        "sell_average": format_quantity(notionals["sell"] / quantities["sell"]),
        "opened_at": opened.astimezone(TAIPEI).date().isoformat(),
    }


def _gross_held_exits(root, as_of, *, execution=None):
    """Count flat rounds, borrowing the caller's validated snapshot when supplied."""
    from .paper_exit import retained_right_side

    evidence = root / "reports/_evidence"
    database = evidence / ".paper-entry/state.sqlite3"
    if not database.exists():
        return None
    rounds, conflicts = {}, set()
    reader = (
        nullcontext(execution) if execution is not None
        else read_execution(database)
    )
    with localcontext(prec=64), reader as (db, schema):
        if not has_position_history(schema):
            return None
        candidates = defaultdict(list)
        for row in db.execute(
            "SELECT attempts.token, attempts.item, plans.body FROM attempts "
            "JOIN plans ON plans.id=attempts.plan"
        ):
            plan = strict_json(row["body"])
            for line in plan["lines"]:
                if (
                    line["item"] == row["item"] and line.get("action") == "exit-long"
                    and line.get("product") == "stock"
                    and line.get("exit_kind") != "trim-third"
                ):
                    origin = line["origin"]
                    round_key = origin["attempt"] if origin.get("prior_exits") else None
                    candidates[(origin["report"], round_key)].append(row["token"])
        for (reference, _), tokens in candidates.items():
            try:
                date, revision, _ = reference.split("/")
                info = read_json(
                    evidence / date / revision / "report-verification.json"
                )
                opening = frozen_report(root, date, revision, info["source"]["commit"])
                exits = held_exit_attempts(db, schema, root, opening, tokens)
                for token, values in exits.items():
                    attempt, line, scope, earliest, flat_at, _ = values
                    origin = line["origin"]
                    opened = instant(origin.get("opened_at"))
                    if (opening.ref != reference or flat_at is None or flat_at > as_of
                        or not earliest <= flat_at
                        or "opened_at" in origin
                        and (opened is None or opened > earliest)
                        or line["product"] != "stock"
                        or decimal(line["multiplier"]) != 1
                        or line["currency"] != origin["currency"]
                        or line["account_identity"] != origin["account_identity"]):
                        continue
                    # Frozen origin carries the opening observation time. Repeated
                    # reconciliation can advance the mutable attempt's read time.
                    fills = origin["open_fills"]
                    recheck = as_of
                    for opening_token, fill in fills.items():
                        row = db.execute(
                            "SELECT reconciled FROM attempts WHERE plan=? AND token=?",
                            (fill.get("plan", origin["plan"]), opening_token),
                        ).fetchone()
                        reconciled = instant(row[0]) if row is not None else None
                        if reconciled is not None:
                            recheck = max(recheck, reconciled)
                    if not retained_right_side(
                        root, line, recheck, recorded=True, execution=(db, schema),
                    ):
                        continue
                    quantity = sum(fill["quantity"] for fill in fills.values())
                    base = sum(decimal(fill["notional"]) for fill in fills.values())
                    reductions = origin.get("prior_exits", {})
                    closing_quantity = line["quantity"]
                    if quantity != closing_quantity + sum(
                        fill["quantity"] for fill in reductions.values()
                    ) or base <= 0:
                        continue
                    # Legacy frozen origins lack opened_at. The authenticated
                    # held snapshot is independent proof that the verified fills
                    # were already a complete position before the exit began.
                    positions = [dict(row) for row in db.execute(
                        "SELECT as_of, body FROM position_history WHERE identity=?",
                        (line["position_key"],),
                    )]
                    opening_at = instant(opening.info["cutoff"])
                    opened_snapshot, flat_marks = None, None
                    for position in positions:
                        body = strict_json(position["body"])
                        observed = instant(position["as_of"])
                        if (observed is None or instant(body.get("as_of")) != observed
                            or body.get("attribution_verified") is not True
                            or any(body.get(field) != line[field]
                                   for field in _POSITION_FIELDS)):
                            continue
                        if (opening_at <= observed <= earliest
                            and decimal(body["quantity"]) == quantity
                            and decimal(body["average_entry"]) == base / quantity
                            and not any(body["flat_attempts"].get(token)
                                        for token in fills)):
                            if opened_snapshot is None or observed > opened_snapshot[0]:
                                opened_snapshot = (observed, body["flat_attempts"])
                        if observed == flat_at and decimal(body["quantity"]) == 0:
                            flat_marks = body["flat_attempts"]
                    if opened_snapshot is None or flat_marks is None:
                        continue
                    if reductions and any(
                        amount != opened_snapshot[1].get(key)
                        for key, amount in flat_marks.items()
                        if key not in {*fills, *reductions, token}
                    ):
                        continue
                    # First complete cumulative receipt fixes proceeds permanently;
                    # partial observations are never added to later totals.
                    complete = []
                    for row in db.execute(
                        "SELECT at, body FROM exit_receipts WHERE token=?", (token,)
                    ):
                        at, receipt = instant(row["at"]), strict_json(row["body"])
                        proceeds = decimal(receipt["filled_notional"])
                        if (at is not None and earliest <= at <= as_of
                            and receipt["state"] in {"filled", "cancelled"}
                            and receipt["order_id"] == attempt["order_id"]
                            and closing_quantity == receipt["quantity"]
                            == receipt["filled"]
                            and proceeds is not None and proceeds > 0):
                            complete.append((at, proceeds))
                    if not complete:
                        continue
                    at = min(at for at, _ in complete)
                    amounts = {
                        amount for observed, amount in complete if observed == at
                    }
                    if len(amounts) != 1:
                        continue
                    (proceeds,) = amounts
                    if reductions:
                        proceeds += sum(decimal(fill["notional"])
                                        for fill in reductions.values())
                    key = (scope["identity"], reference, origin["attempt"])
                    snapshot = report_execution(db, schema, opening)
                    verified_fills = [
                        authorized_attempt(token, snapshot) for token in fills
                    ]
                    terms = verified_fills[0][1]
                    _, name, _ = _opening_label(opening, terms, evidence)
                    # A later held snapshot proves quantity, not trade date.
                    # Bound every original fill by authenticated submission and
                    # first terminal observation; only a single day is exact.
                    dates = {
                        at.astimezone(TAIPEI).date().isoformat()
                        for attempt, _, _, submitted in verified_fills
                        for at in (submitted, instant(attempt["reconciled"]))
                    }
                    row = {
                        "sample_id": fingerprint(key),
                        "name": name, "quantity": quantity,
                        "buy_average": base / quantity,
                        "sell_average": proceeds / quantity,
                        **({"opened_at": next(iter(dates))} if len(dates) == 1 else {}),
                        "group": origin["group"],
                        "discipline": origin["discipline"]["version"],
                        "code": line["code"], "currency": line["currency"],
                        "net": proceeds - base, "base": base, "date": date,
                        "revision": revision,
                        "closed_at": (
                            max(at, flat_at).astimezone(TAIPEI).date().isoformat()
                        ),
                        "basis": "gross",
                        "execution": {
                            "position": line["position_key"], "origin": origin,
                            "instrument_id": line["instrument_id"],
                            "market": line["market"], "product": line["product"],
                            "quantity": quantity, "exit_attempt": token,
                            **(
                                {"exit_quantity": closing_quantity}
                                if reductions else {}
                            ),
                            "signal": line["signal"],
                        },
                    }
                    if key in rounds and rounds[key] != row:
                        conflicts.add(key)
                    rounds[key] = row
            except _UNVERIFIED:
                continue
    return [row for key, row in rounds.items() if key not in conflicts]


def completed_held_exits(root, selection, as_of, *, execution=None):
    """Match flat rounds within one validated snapshot, owned by its opener."""
    frozen = selection.get("held_exits", {}).get("rows", [])
    cutoff = instant(selection.get("cutoff"))
    if not frozen or cutoff is None or as_of < cutoff:
        return {}
    try:
        database = root / "reports/_evidence/.paper-entry/state.sqlite3"
        result = {}
        reader = (
            nullcontext(execution) if execution is not None
            else read_execution(database)
        )
        with reader as (db, schema):
            rounds = _gross_held_exits(root, as_of, execution=(db, schema)) or []
            crypto_rows = defaultdict(list)
            for row in frozen:
                if (
                    row.get("state") not in {"due", "pending"}
                    or row.get("exit_kind") == "trim-third"
                ):
                    continue
                if row.get("product") == "crypto":
                    crypto_rows[row["position"]].append(row)
                    continue
                matches = []
                for trade in rounds:
                    execution = trade["execution"]
                    origin = execution["origin"]
                    if (row.get("position") != execution["position"]
                        or row.get("code") != trade["code"]
                        or row.get("market") != execution["market"]
                        or row.get("instrument_id", execution["instrument_id"])
                        != execution["instrument_id"]):
                        continue
                    if "origin" in row and any(
                        row["origin"].get(field) != origin.get(field)
                        for field in ("plan", "attempt", "report", "order",
                                      "open_fills", "account_identity", "account_scope",
                                      "currency", "economic_instrument", "discipline")
                    ):
                        continue
                    observations = []
                    for position in db.execute(
                        "SELECT as_of, body FROM position_history WHERE identity=?",
                        (execution["position"],),
                    ):
                        at = instant(position["as_of"])
                        body = strict_json(position["body"])
                        if (at is not None and at <= as_of
                            and instant(body.get("as_of")) == at):
                            observations.append((at, body))
                    held_at = max(
                        (at for at, _ in observations if at <= cutoff), default=None,
                    )
                    latest_at = max((at for at, _ in observations), default=None)
                    held = [body for at, body in observations if at == held_at]
                    latest = [body for at, body in observations if at == latest_at]
                    if len(held) != 1 or len(latest) != 1:
                        continue
                    before, now = held[0], latest[0]
                    fills = origin["open_fills"]
                    reductions = origin.get("prior_exits", {})
                    closing = execution.get("exit_quantity", execution["quantity"])
                    observed = before.get("observed_attempts", {})
                    sold = sum(
                        observed.get(token, 0)
                        for token in (*reductions, execution["exit_attempt"])
                    ) if reductions else 0
                    if (
                        any(
                            body.get("attribution_verified") is not True
                            or any(
                                body.get(field) != execution[field]
                                for field in ("market", "product")
                            )
                            or body.get("code") != trade["code"]
                            or body.get("currency") != trade["currency"]
                            for body in (before, now)
                        )
                        or decimal(before.get("quantity"))
                        != execution["quantity"] - sold
                        or decimal(before.get("average_entry"))
                        != trade["base"] / execution["quantity"]
                        or any(
                            before.get("flat_attempts", {}).get(token)
                            for token in fills
                        )
                        or decimal(now.get("quantity")) != 0
                        or now.get("flat_attempts", {}).get(execution["exit_attempt"])
                        != closing
                        or any(
                            now.get("flat_attempts", {}).get(token) != fill["quantity"]
                            for token, fill in (fills | reductions).items()
                        )
                        or any(
                            amount > before.get("flat_attempts", {}).get(token, 0)
                            for token, amount in now.get("flat_attempts", {}).items()
                            if token not in {
                                *fills, *reductions, execution["exit_attempt"],
                            }
                        )
                    ):
                        continue
                    matches.append(
                        {
                            "exit_attempt": execution["exit_attempt"],
                            "state": "filled",
                            "closed_at": trade["closed_at"],
                            "filled": closing,
                            "remaining": 0,
                            "labels": execution["signal"].split("、"),
                        }
                    )
                if len(matches) == 1:
                    result[row["position"]] = matches[0]
            positions = {
                key: rows[0] for key, rows in crypto_rows.items() if len(rows) == 1
            }
            if positions:
                completed = defaultdict(list)
                for key, close in _completed_crypto_exits(
                    root,
                    db,
                    schema,
                    None,
                    as_of,
                    positions=positions,
                    cutoff=cutoff,
                ):
                    completed[key].append(close)
                for key, matches in completed.items():
                    if len(matches) == 1:
                        result[key] = matches[0]
        return result
    except _UNVERIFIED:
        return {}


def _snapshot_at(history, cutoff):
    at = max((at for at, _ in history if at <= cutoff), default=None)
    bodies = [body for observed, body in history if observed == at]
    return (at, bodies[0]) if len(bodies) == 1 else (None, None)


def _matches_frozen_crypto_close(row, line, token, cutoff, history, latest):
    from .paper_risk import decimal_difference, decimal_sum

    origin = line["origin"]
    if (
        row.get("position") != line["position_key"]
        or row.get("code") != line["code"] or row.get("market") != line["market"]
        or row.get("instrument_id", line["instrument_id"]) != line["instrument_id"]
        or row.get("direction", line["direction"]) != line["direction"]
        or ("origin" in row and any(
            row["origin"].get(field) != origin.get(field)
            for field in (
                "plan", "attempt", "report", "order", "open_fills", "account_identity",
                "account_scope", "currency", "economic_instrument", "discipline",
            )
        ))
    ):
        return False
    held_at, before = _snapshot_at(history, cutoff)
    if before is None:
        return False
    opened_at = instant(origin["opened_at"])
    opening = origin["open_fills"]
    reductions = origin.get("prior_exits", {})
    observed = before.get("observed_attempts", {})
    if not isinstance(observed, dict):
        return False
    close_filled = quantity_decimal(observed.get(token, 0))
    close_quantity = quantity_decimal(line["quantity"])
    if (
        close_filled is None
        or close_quantity is None
        or not 0 <= close_filled < close_quantity
    ):
        return False
    cutoff_reductions = [close_filled]
    for key, exit_ in reductions.items():
        reconciled = instant(exit_["reconciled"])
        quantity = quantity_decimal(exit_["quantity"])
        if reconciled is None or quantity is None:
            return False
        filled = (
            quantity
            if reconciled <= held_at
            else quantity_decimal(observed.get(key, 0))
        )
        if filled is None or not 0 <= filled <= quantity:
            return False
        cutoff_reductions.append(filled)
    remaining = decimal_difference(
        decimal_sum(quantity_decimal(fill["quantity"]) for fill in opening.values()),
        decimal_sum(cutoff_reductions),
    )
    if remaining <= 0:
        return False
    signed = remaining.copy_negate() if line["direction"] == "short" else remaining
    previous_marks = before.get("flat_attempts", {})
    round_tokens = {*opening, *reductions, token}
    return (
        opened_at is not None and opened_at <= held_at
        and instant(before.get("as_of")) == held_at
        and before.get("attribution_verified") is True
        and all(before.get(field) == line[field] for field in _POSITION_FIELDS)
        and quantity_decimal(before.get("quantity")) == signed
        and decimal(before.get("average_entry")) == decimal(origin["average_entry"])
        and not any(previous_marks.get(key) for key in opening)
        and not any(
            quantity_decimal(amount) > quantity_decimal(previous_marks.get(key, 0))
            for key, amount in latest["flat_attempts"].items()
            if key not in round_tokens
        )
    )


def _verified_crypto_flat(body):
    return (
        isinstance(body, dict) and body.get("product") == "crypto"
        and body.get("quantity") == "0" and body.get("attribution_verified") is True
        and isinstance(body.get("flat_attempts"), dict)
    )


def _crypto_closure_candidates(db, report_day, as_of, positions, cutoff):
    history = defaultdict(list)
    latest = {}
    earliest_flat = {}
    if positions is None:
        observations = db.execute("SELECT identity, as_of, body FROM position_history")
    elif positions:
        placeholders = ",".join("?" for _ in positions)
        observations = db.execute(
            "SELECT identity, as_of, body FROM position_history "
            f"WHERE identity IN ({placeholders})", tuple(positions),
        )
    else:
        return {}, {}, {}
    for observation in observations:
        at = instant(observation["as_of"])
        if at is None or at > as_of:
            continue
        try:
            body = strict_json(observation["body"])
            if body.get("product") != "crypto" or instant(body.get("as_of")) != at:
                body = None
        except _UNVERIFIED:
            body = None
        identity = observation["identity"]
        previous = latest.get(identity)
        if previous is None or at > previous[0]:
            latest[identity] = (at, body)
        elif at == previous[0]:
            latest[identity] = (at, None)
        flat = _verified_crypto_flat(body)
        if positions is not None or flat:
            history[identity].append((at, body))
        if flat:
            for token, amount in body["flat_attempts"].items():
                if (quantity_decimal(amount) or 0) > 0:
                    key = (identity, token)
                    earliest_flat[key] = min(earliest_flat.get(key, at), at)
    eligible = {}
    for identity, (_, body) in latest.items():
        if not _verified_crypto_flat(body):
            continue
        tokens = set()
        for token in body["flat_attempts"]:
            first_at = earliest_flat.get((identity, token))
            if (
                first_at is not None
                and (
                    report_day is None
                    or first_at.astimezone(TAIPEI).date().isoformat() == report_day
                )
                and (cutoff is None or cutoff < first_at)
            ):
                tokens.add(token)
        if tokens:
            eligible[identity] = tokens
    return history, latest, eligible


def _completed_crypto_exits(
    root, db, schema, report_day, as_of, *, positions=None, cutoff=None
):
    """Project completed perpetual closes for display without a Kelly settlement."""
    from .paper_exit import EXIT_ACTIONS
    from .paper_store import exit_receipt

    if not has_position_history(schema):
        return
    history, latest_by_pos, candidates = _crypto_closure_candidates(
        db, report_day, as_of, positions, cutoff,
    )
    tokens = set().union(*candidates.values())
    if not tokens:
        return
    evidence = root / "reports/_evidence"
    openings = {}
    placeholders = ",".join("?" for _ in tokens)
    rows = db.execute(
        f"""SELECT attempts.token, attempts.item, plans.body FROM attempts
           JOIN plans ON plans.id=attempts.plan
           WHERE attempts.state='filled' AND attempts.token IN ({placeholders})""",
        tuple(tokens),
    )
    for row in rows:
        try:
            plan = strict_json(row["body"])
            (line,) = [line for line in plan["lines"] if line["item"] == row["item"]]
            token = row["token"]
            if (
                line.get("product") != "crypto"
                or line.get("action") not in EXIT_ACTIONS
                or line.get("exit_kind") != "full-close"
                or token not in candidates.get(line["position_key"], ())
            ):
                continue
            position_key = line["position_key"]
            filled = quantity_decimal(line["quantity"])
            receipt = exit_receipt(db, token, as_of)
            if (
                filled is None or filled <= 0 or receipt is None
                or receipt["state"] != "filled"
                or quantity_decimal(receipt["quantity"]) != filled
                or quantity_decimal(receipt["filled"]) != filled
            ):
                continue
            origin = line["origin"]
            reference = origin["report"]
            if reference not in openings:
                date, revision, digest = reference.split("/")
                if (
                    day(date) is None
                    or not REVISION.fullmatch(revision)
                    or not HEX_DIGEST.fullmatch(digest)
                ):
                    continue
                info = read_json(
                    evidence / date / revision / "report-verification.json"
                )
                openings[reference] = frozen_report(
                    root, date, revision, info["source"]["commit"]
                )
            exits = held_exit_attempts(
                db, schema, root, openings[reference], {token}, crypto_history=history,
            )
            if token not in exits:
                continue
            # held_exit_attempts checks the frozen proof and its retained opening.
            attempt, _, _, _, flat_at, _ = exits[token]
            closed_day = (
                flat_at.astimezone(TAIPEI).date().isoformat() if flat_at else None
            )
            if (
                flat_at is None
                or flat_at > as_of
                or (report_day is not None and closed_day != report_day)
                or (cutoff is not None and flat_at <= cutoff)
                or attempt["order_id"] != receipt["order_id"]
                or quantity_decimal(attempt["filled"]) != filled
            ):
                continue
            latest_at, latest = latest_by_pos[position_key]
            watermarks = latest["flat_attempts"]
            fills = origin["open_fills"] | origin.get("prior_exits", {})
            if (
                latest_at < flat_at
                or any(latest.get(field) != line[field] for field in _POSITION_FIELDS)
                or quantity_decimal(watermarks.get(token)) != filled
                or any(
                    quantity_decimal(watermarks.get(key))
                    != quantity_decimal(fill["quantity"])
                    for key, fill in fills.items()
                )
            ):
                continue
            if positions is not None and not _matches_frozen_crypto_close(
                positions[position_key],
                line,
                token,
                cutoff,
                history[position_key],
                latest,
            ):
                continue
            yield (
                position_key,
                {
                    **{
                        field: line[field]
                        for field in (
                            *_POSITION_FIELDS,
                            "direction",
                            "action",
                            "exit_kind",
                        )
                    },
                    "quantity": quantity_value(filled),
                    "exit_attempt": token,
                    "state": "filled",
                    "closed_at": closed_day,
                    "filled": quantity_value(filled),
                    "remaining": 0,
                    "labels": line["signal"].split("、"),
                    **({"reason": None} if positions is not None else {}),
                },
            )
        except _UNVERIFIED:
            continue


def standalone_completed_exits(root, report_day, as_of, *, execution=None):
    """Read verified flat exits closed on report_day independently of selection."""
    if day(report_day) is None:
        return {}
    try:
        database = root / "reports/_evidence/.paper-entry/state.sqlite3"
        result = {}
        reader = (
            nullcontext(execution) if execution is not None
            else read_execution(database)
        )
        with reader as (db, schema):
            rounds = _gross_held_exits(root, as_of, execution=(db, schema)) or []
            by_position = defaultdict(list)
            for position, exit_row in _completed_crypto_exits(
                root, db, schema, report_day, as_of
            ):
                by_position[position].append(exit_row)
            for trade in rounds:
                if trade.get("closed_at") != report_day:
                    continue
                exec_info = trade["execution"]
                origin = exec_info["origin"]
                fills = origin["open_fills"] | origin.get("prior_exits", {})
                closing = exec_info.get("exit_quantity", exec_info["quantity"])
                observations = []
                for position in db.execute(
                    "SELECT as_of, body FROM position_history WHERE identity=?",
                    (exec_info["position"],),
                ):
                    at = instant(position["as_of"])
                    body = strict_json(position["body"])
                    if (
                        at is not None
                        and at <= as_of
                        and instant(body.get("as_of")) == at
                    ):
                        observations.append((at, body))
                latest_at = max((at for at, _ in observations), default=None)
                latest = [body for at, body in observations if at == latest_at]
                if len(latest) != 1:
                    continue
                now_pos = latest[0]
                if (
                    now_pos.get("attribution_verified") is not True
                    or any(
                        now_pos.get(field) != exec_info[field]
                        for field in ("market", "product")
                    )
                    or now_pos.get("code") != trade["code"]
                    or now_pos.get("currency") != trade["currency"]
                    or decimal(now_pos.get("quantity")) != 0
                    or now_pos.get("flat_attempts", {}).get(exec_info["exit_attempt"])
                    != closing
                    or any(
                        now_pos.get("flat_attempts", {}).get(token) != fill["quantity"]
                        for token, fill in fills.items()
                    )
                ):
                    continue
                by_position[exec_info["position"]].append({
                    "code": trade["code"],
                    "market": exec_info["market"],
                    "product": exec_info["product"],
                    "currency": trade["currency"],
                    "quantity": closing,
                    "exit_attempt": exec_info["exit_attempt"],
                    "state": "filled",
                    "closed_at": trade["closed_at"],
                    "filled": closing,
                    "remaining": 0,
                    "labels": exec_info["signal"].split("、"),
                })
            for position_key, matches in by_position.items():
                if len(matches) == 1:
                    result[position_key] = matches[0]
        return result
    except _UNVERIFIED:
        return {}


def _net_as_of(ledger, round_id, net, as_of):
    # A later fee adjustment must not change an authenticated earlier reader.
    for event_at, amount in ledger.execute(
        """SELECT occurred_at, cash_adjustment FROM trade_events
           WHERE round_id=? AND event_type='adjustment'""",
        (round_id,),
    ):
        at, cash = instant(event_at), decimal(amount)
        if at is None or cash is None:
            raise ValueError("unverified cash adjustment")
        if at > as_of:
            net -= cash
    return net


def _cohort_details(settled):
    cohorts = {}
    for row in settled:
        key = (row["group"], row["discipline"])
        cohorts.setdefault(key, []).append(row)
    result = {}
    for (group, version), rows in sorted(cohorts.items()):
        with localcontext(prec=64):
            metrics = _group_metrics([(row["net"], row["base"]) for row in rows])
        is_gross = all(row.get("basis") == "gross" for row in rows)
        result.setdefault(group, []).append({
            "discipline": version,
            **({"basis": "gross"} if is_gross else {}),
            "metrics": metrics,
            "sample_ids": [row["sample_id"] for row in rows if "sample_id" in row],
            "trades": [
                {key: row[key] for key in (
                    "code", "currency", "date", "revision", "closed_at",
                )} | {
                    key: str(row[key]) for key in (
                    "name", "quantity", "buy_average", "sell_average", "opened_at",
                    "product", "direction",
                    ) if key in row and row[key] is not None
                } | ({"return": f"{row['net'] / row['base']:.2%}"}
                     if row["base"] is not None and row["base"] > 0 else {})
                | {("gross_pnl" if row.get("basis") == "gross" else "net_pnl"):
                     format(
                         row["net"].normalize()
                         if row.get("basis") == "gross" else row["net"], "f",
                     )} for row in rows
            ],
        })
    return result


def _settled_count(ledger, report, groups, as_of, held=(), *, crypto_kelly=True):
    """Count the same frozen simulation scope as the formal Kelly preview."""
    if ledger is None:
        return None
    count = len(held)
    scope, params = _sample_scope(ledger, report)
    rows = ledger.execute(
        f"""SELECT r.source_group, r.closed_at, r.net_pnl, MIN(e.occurred_at)
        FROM rounds AS r LEFT JOIN trade_events AS e
            ON e.round_id=r.round_id AND e.event_type='settle'
        WHERE r.environment='SIMULATE' AND ({scope}) AND r.net_pnl IS NOT NULL
          AND (? OR NOT {_CRYPTO_ROUND_SQL})
        GROUP BY r.round_id""",
        (*params, crypto_kelly),
    )
    for group, closed_at, net_pnl, settled_at in rows:
        if group not in groups:
            continue
        closed, settled = instant(closed_at), instant(settled_at)
        if (
            closed is None or settled is None or settled < closed
            or decimal(net_pnl) is None
        ):
            return None
        count += settled <= as_of
    return count


def _sample_scope(ledger, report):
    if report.selection.get("held_exit_kelly") and has_held_exit_rounds(ledger):
        return (
            "r.report_ref=? AND NOT EXISTS (SELECT 1 FROM held_exit_rounds h "
            "WHERE h.round_id=r.round_id)",
            (report.ref,),
        )
    if "held_exits" in report.selection and has_held_exit_rounds(ledger):
        return (
            "r.report_ref=? OR EXISTS (SELECT 1 FROM held_exit_rounds h "
            "WHERE h.round_id=r.round_id AND h.exit_report_ref=?)",
            (report.ref, report.ref),
        )
    return "r.report_ref=?", (report.ref,)


def _group_metrics(rounds, manual=()):
    """The accepted mock's statistics for confirmed rounds in a single class."""
    valid = [net / base for net, base in rounds if base is not None and base > 0]
    valid.extend(row["return"] for row in manual if row["return"] is not None)
    outcomes = len(rounds) + len(manual)
    total_wins = sum(net > 0 for net, _ in rounds) + sum(
        row["outcome"] == "win" for row in manual
    )
    wins = [value for value in valid if value > 0]
    losses = [-value for value in valid if value < 0]
    payoff = None
    kelly = None
    if wins and losses:
        payoff = (sum(wins) / len(wins)) / (sum(losses) / len(losses))
        chance = Decimal(len(wins)) / (len(wins) + len(losses))
        kelly = chance - (1 - chance) / payoff
    return (
        outcomes,
        len(valid),
        f"{Decimal(total_wins) / outcomes:.2%}" if outcomes else "—",
        f"{sum(valid) / len(valid):.2%}" if valid else "—",
        format(payoff, ".5f").rstrip("0").rstrip(".") if payoff is not None else "—",
        format(kelly, ".5f").rstrip("0").rstrip(".") if kelly is not None else "—",
    )


def _scoped_metrics(
    ledger, report, groups, as_of, held=(), *, with_samples=False, manual=None,
    crypto_kelly=True,
):
    if ledger is None:
        return ({}, {}) if with_samples else {}
    manual = manual or {}
    confirmed = {group: [] for group in groups}
    sample_ids = {
        group: ["manual:" + row["round_id"] for row in manual.get(group, ())]
        for group in groups
    }
    for row in held:
        confirmed[row["group"]].append((row["net"], row["base"]))
        if "sample_id" in row:
            sample_ids[row["group"]].append(row["sample_id"])
    unverified = set()
    scope, params = _sample_scope(ledger, report)
    rounds = ledger.execute(
        f"""SELECT r.round_id, r.source_group, r.closed_at, r.net_pnl, r.return_base,
                  MIN(e.occurred_at) AS settled_at
        FROM rounds AS r LEFT JOIN trade_events AS e
            ON e.round_id=r.round_id AND e.event_type='settle'
        WHERE r.environment='SIMULATE' AND ({scope}) AND r.net_pnl IS NOT NULL
          AND (? OR NOT {_CRYPTO_ROUND_SQL})
        GROUP BY r.round_id""",
        (*params, crypto_kelly),
    )
    with localcontext(prec=64):
        for row in rounds:
            group = row["source_group"]
            if group not in confirmed:
                continue
            closed, settled = instant(row["closed_at"]), instant(row["settled_at"])
            net, base = decimal(row["net_pnl"]), decimal(row["return_base"])
            if closed is None or settled is None or settled < closed or net is None:
                unverified.add(group)
                continue
            if settled > as_of:
                continue
            try:
                net = _net_as_of(ledger, row["round_id"], net, as_of)
            except ValueError:
                unverified.add(group)
                continue
            confirmed[group].append((net, base))
            sample_ids[group].append("ledger:" + row["round_id"])
        metrics = {
            group: _group_metrics(rows, manual.get(group, ()))
            for group, rows in confirmed.items() if group not in unverified
        }
        return (
            metrics, {group: sample_ids[group] for group in metrics},
        ) if with_samples else metrics


def _manual_groups(snapshot, verified_groups):
    result = defaultdict(list)
    for row in (snapshot or {}).get("rounds", ()):
        if (
            row["remaining"] or row["overlap_pending"]
            or row.get("group") not in verified_groups
            or not row.get("discipline") or not row.get("outcome")
        ):
            continue
        net = decimal(row.get("pnl", row.get("net_pnl")))
        base = decimal(row.get("return_base"))
        value = decimal(row.get("return_rate"))
        if value is None and net is not None and base is not None and base > 0:
            with localcontext(prec=64):
                value = net / base
        result[(row["group"], row["discipline"])].append(row | {"return": value})
    return result


_READ_MANUAL = object()
_READ_STANDALONE = object()


def _fallback_payload(manual, standalone_paper):
    payload = {}
    if manual is not None:
        payload["manual_snapshot"] = manual
    if standalone_paper is not None:
        payload["standalone_paper"] = standalone_paper
    return payload or None


def report_kelly(
    root,
    directory,
    report,
    as_of,
    *,
    gross=True,
    manual=_READ_MANUAL,
    allow_fallback=True,
    standalone=_READ_STANDALONE,
    crypto_kelly=True,
):
    """Return only allowlisted facts from the selected report and read-only store."""
    cutoff = instant(report.info.get("cutoff"))
    report_day = report.info["report_date"]
    if manual is _READ_MANUAL:
        from .paper_report import manual_snapshot

        manual = manual_snapshot(root, report_day, as_of, universal=True)
    if (
        cutoff is None
        or cutoff != instant(report.projection.get("cutoff"))
        or cutoff != instant(report.selection.get("cutoff"))
        or as_of < cutoff
    ):
        return None
    standalone_paper = None
    if allow_fallback and standalone is _READ_STANDALONE:
        from .paper_report import stored_status

        try:
            info_arg = (
                report.info if report.info.get("report_sha256") is not None else None
            )
            standalone_paper = stored_status(
                root,
                report_day,
                as_of,
                info_arg,
                selection=report.selection,
                standalone_holdings=True,
                revision=report.info["revision"],
                crypto_kelly=crypto_kelly,
            )
        except _UNVERIFIED:
            standalone_paper = None
    elif standalone is not _READ_STANDALONE:
        standalone_paper = standalone
    if allow_fallback:
        current_groups, strict_complete, _, tampered = _current_board_groups(
            report, directory, as_of,
        )
        if tampered:
            return _fallback_payload(manual, standalone_paper)
    else:
        try:
            current_groups = catalog(report, directory, as_of) or []
        except _UNVERIFIED:
            return _fallback_payload(manual, None)
        strict_complete = bool(current_groups)
        if not strict_complete:
            return _fallback_payload(manual, None)

    policy_error = None
    try:
        cumulative, rule = _held_exit_cohort(report)
    except _UNVERIFIED as error:
        cumulative, rule, policy_error = False, None, error

    samples, trades, metrics, cohorts = None, [], {}, {}
    aggregate_samples = {}
    manual_groups, manual_cohorts, manual_count = {}, defaultdict(dict), 0
    path = root / "kelly-paper/paper-kelly.sqlite"
    with ExitStack() as stack:
        ledger = None
        ledger_ok = True
        try:
            ledger = (
                stack.enter_context(KellyLedger(path).read()) if path.exists() else None
            )
            if ledger is not None:
                require_formal_ledger(ledger)
        except _UNVERIFIED:
            ledger = None
            ledger_ok = False

        cached_open_trades = None
        cached_gross_rows = None
        gross_loaded = False
        if strict_complete:
            groups = list(current_groups)
        else:
            prior_groups = _prior_complete_catalog(
                root, report_day, report.info["revision"], cutoff, as_of,
            )
            fallback_ledger_groups = set()
            if ledger_ok:
                try:
                    fallback_ledger_groups |= _ledger_groups(
                        ledger, as_of, crypto_kelly=crypto_kelly,
                    )
                except _UNVERIFIED:
                    pass
                try:
                    cached_open_trades = _open_trades(
                        root, as_of, None, ledger, crypto_kelly=crypto_kelly,
                    )
                    fallback_ledger_groups |= {
                        row["group"] for row in cached_open_trades
                    }
                except _UNVERIFIED:
                    pass
                if cumulative and gross and policy_error is None:
                    try:
                        cached_gross_rows = _gross_held_exits(root, as_of)
                        gross_loaded = True
                        fallback_ledger_groups |= {
                            row["group"] for row in (cached_gross_rows or [])
                        }
                    except _UNVERIFIED:
                        pass
            fallback_ledger_groups |= _manual_attributed_groups(manual)
            ordered = list(dict.fromkeys([*prior_groups, *current_groups]))
            ordered_set = set(ordered)
            groups = [*ordered, *sorted(fallback_ledger_groups - ordered_set)]

        if not groups:
            return _fallback_payload(manual, standalone_paper)

        reported_cohorts = _manual_groups(manual, set(groups))
        manual_groups = {
            group: rows for (group, version), rows in reported_cohorts.items()
            if version == rule
        }
        for (group, version), rows in sorted(reported_cohorts.items()):
            manual_cohorts[group][version] = _group_metrics((), rows)
        manual_count = sum(map(len, manual_groups.values()))

        if ledger_ok:
            try:
                if policy_error is not None:
                    raise policy_error
                gross_rows = (
                    cached_gross_rows
                    if gross_loaded
                    else (
                        _gross_held_exits(root, as_of)
                        if cumulative and gross
                        else None
                    )
                )
                settled = (
                    _settled_held_exits(
                        ledger, as_of, crypto_only=gross, crypto_kelly=crypto_kelly,
                    )
                    if cumulative else []
                )
                if gross_rows:
                    settled = [*gross_rows, *settled]
                cohorts = _cohort_details(settled)
                historical_groups = sorted(cohorts.keys() - set(groups))
                current = [row for row in settled if row["discipline"] == rule]
                samples = _settled_count(
                    ledger, report, groups, as_of, current, crypto_kelly=crypto_kelly,
                )
                if samples is not None:
                    samples += manual_count
                metrics, aggregate_samples = _scoped_metrics(
                    ledger, report, groups, as_of,
                    [row for row in current if row["group"] in groups],
                    with_samples=True, manual=manual_groups, crypto_kelly=crypto_kelly,
                )
                if ledger is None and (gross_rows is not None or manual_groups):
                    visible = groups if gross_rows is not None else manual_groups
                    for group in visible:
                        automatic = [row for row in current if row["group"] == group]
                        reported = manual_groups.get(group, ())
                        aggregate_samples[group] = [
                            row["sample_id"] for row in automatic if "sample_id" in row
                        ] + ["manual:" + row["round_id"] for row in reported]
                        metrics[group] = _group_metrics(
                            [(row["net"], row["base"]) for row in automatic], reported,
                        )
                    samples = len(current) + manual_count
                if cached_open_trades is not None:
                    group_set = set(groups)
                    trades = [
                        row for row in cached_open_trades if row["group"] in group_set
                    ]
                else:
                    trades = _open_trades(
                        root, as_of, groups, ledger, crypto_kelly=crypto_kelly,
                    )
                if rule is None and cohorts:
                    samples = None
                    metrics = {
                        group: values for group, values in metrics.items()
                        if group not in cohorts
                    }
                else:
                    for group in historical_groups:
                        metrics[group] = next(
                            (
                                cohort["metrics"] for cohort in cohorts[group]
                                if cohort["discipline"] == rule
                            ),
                            _group_metrics(()),
                        )
                for group in historical_groups:
                    aggregate_samples[group] = [
                        row["sample_id"] for row in current
                        if row["group"] == group and "sample_id" in row
                    ]
                groups = [*groups, *historical_groups]
            except _UNVERIFIED:
                pass

    manual_cohort_details = defaultdict(list)
    if manual is not None:
        final_cohorts = _manual_groups(manual, set(groups))
        for (group, version), rows in sorted(final_cohorts.items()):
            manual_cohort_details[group].append({
                "discipline": version,
                "metrics": _group_metrics((), rows),
                "sample_ids": ["manual:" + row["round_id"] for row in rows],
                "trades": rows,
            })
    return {
        "date": report_day,
        "revision": report.info["revision"],
        "groups": groups,
        "trades": trades,
        "complete_samples": samples,
        "metrics": metrics,
        "held_exit_cohorts": cohorts,
        "aggregate_samples": aggregate_samples,
        "held_exit_discipline": rule,
        "board_date": report.projection.get("board_date"),
        "board_version": report.projection.get("board_version"),
    } | ({
        "manual_snapshot": manual, "manual_samples": manual_count,
        "manual_cohorts": dict(manual_cohorts),
        "manual_cohort_details": dict(manual_cohort_details),
        "manual_details": manual_groups,
    } if manual is not None else {}) | ({
        "standalone_paper": standalone_paper,
    } if standalone_paper is not None else {})


def _offline_report(path, report_day, revision, input_sha256):
    """Capture the exact projection and a reader authenticated for its edition."""
    from .paper_report import verified_display

    if (
        not isinstance(revision, str) or not REVISION.fullmatch(revision)
        or day(report_day) is None
        or path.name != "reader-projection.json"
        or tuple(path.parts[-5:-1]) != ("reports", "_evidence", report_day, revision)
    ):
        return None
    directory = path.parent
    root = path.parents[4]
    try:
        info = read_json(directory / "report-verification.json")
        if info.get("projection_sha256") != input_sha256:
            return None
        report = frozen_report(root, report_day, revision, info["source"]["commit"])
        if report.info != info:
            return None
        as_of = instant(info["cutoff"])
        if as_of is None:
            return None
        reader_path = root / "reports" / f"{report_day}.html"
        try:
            current = private_bytes(reader_path)
            manifest = read_json(directory / "paper-display.json")
            displayed_at = instant(manifest["as_of"])
            if (
                displayed_at is not None and displayed_at >= as_of
                and latest_report(
                    root, report_day, info["source"]["commit"], source_only=True,
                    expected_reader=current,
                )[2] == info
                and verified_display(root, info, manifest=manifest) == current
            ):
                return root, report, displayed_at, current, manifest.get("presentation")
        except _UNVERIFIED:
            pass
        for frozen in (
            directory / "reader-original.html",
            directory / "history" / reader_path.name,
            reader_path,
        ):
            try:
                reader = private_bytes(frozen)
            except _UNVERIFIED:
                continue
            if sha256(reader).hexdigest() == info["report_sha256"]:
                return root, report, as_of, reader, None
    except _UNVERIFIED:
        pass
    return None


def offline_kelly(path, report_day, revision, input_sha256):
    captured = _offline_report(path, report_day, revision, input_sha256)
    if captured is None:
        return None
    root, report, as_of, _, _ = captured
    return report_kelly(root, path.parent, report, as_of)


def offline_render_context(path, report_day, revision, input_sha256):
    """Read authenticated Kelly and standalone paper holdings for render_report."""
    from .paper_report import stored_status

    captured = _offline_report(path, report_day, revision, input_sha256)
    if captured is None:
        return False, None, None
    root, report, as_of, _, _ = captured
    kelly = report_kelly(root, path.parent, report, as_of, standalone=None)
    try:
        paper = stored_status(
            root, report_day, as_of, report.info, selection=report.selection,
            standalone_holdings=True,
        )
    except _UNVERIFIED:
        paper = None
    return True, kelly, paper


def offline_verified_reader(path, report_day, revision, input_sha256):
    """Read the full grouped reader and project Kelly through the host formatter."""
    from .paper_report import (
        DECOUPLED_MANUAL_PRESENTATION,
        DECOUPLED_PRESENTATION,
        MANUAL_COHORT_PRESENTATION,
        MANUAL_PRESENTATION,
        UNIVERSAL_MANUAL_PRESENTATION,
        display_bytes,
        manual_paper,
        read_favorite_display,
        stored_status,
    )

    captured = _offline_report(path, report_day, revision, input_sha256)
    if captured is None:
        raise ValueError("verified full reader is unavailable")
    root, report, as_of, reader, presentation = captured
    if presentation in (
        MANUAL_PRESENTATION,
        DECOUPLED_PRESENTATION,
        DECOUPLED_MANUAL_PRESENTATION,
        UNIVERSAL_MANUAL_PRESENTATION,
        MANUAL_COHORT_PRESENTATION,
    ):
        return reader
    kelly = report_kelly(root, path.parent, report, as_of, standalone=None)
    snapshot = (kelly or {}).get("manual_snapshot")
    if (snapshot or {}).get("state") == "unavailable":
        return reader
    paper = stored_status(
        root, report_day, as_of, report.info, selection=report.selection,
        standalone_holdings=True,
    )
    target_presentation = (
        MANUAL_COHORT_PRESENTATION
        if snapshot is not None
        else DECOUPLED_PRESENTATION
    )
    return display_bytes(
        reader, manual_paper(paper, snapshot, report_day, revision),
        report_day, revision,
        favorite_heat=read_favorite_display(path.parent, report.info),
        kelly=kelly, presentation=target_presentation,
    )
