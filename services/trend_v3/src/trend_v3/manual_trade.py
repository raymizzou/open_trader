"""Private, append-only journal of operator-reported simulated trades."""

import argparse
import ast
import json
import os
import re
import sqlite3
import stat
import sys
import unicodedata
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
from pathlib import Path

from .kelly_paper_source import frozen_report
from .kelly_report import _UNVERIFIED, _current_board_groups, _held_exit_cohort
from .paper_authority import (
    HEX_DIGEST,
    HEX_SHA,
    REVISION,
    SESSION_ID,
    operator_message_text,
    private_bytes,
    read_json,
    session_records,
    strict_json,
)
from .paper_evidence import TAIPEI, a_share_symbol, day, decimal, instant
from .paper_public import CURRENCY, MARKET, PRODUCTS, SYMBOL, instrument_code

JOURNAL = "manual-paper/trades.sqlite3"
JOURNAL_MARKER = ".initialized"
MAX_INPUT_CHARS = 65_536
CONTRACT = re.compile(r"[A-Z][A-Z0-9.-]{0,28}[0-9]{2,6}", re.ASCII)
FUTURE_UNITS = {"手": "手", "张": "手", "contract": "手"}
MARKETS = dict(
    CN="CNY", US="USD", HK="HKD", JP="JPY", SG="SGD", AU="AUD", CA="CAD", MY="MYR"
)
FILL_ACTIONS = {"open", "add", "close", "close_all"}
PRICES = {"price", "fees"}
ROUND_FACTS = {"signal", "group", "discipline"}
RESULT_FACTS = {"outcome", "net_pnl", "return_rate"}
RESULT_FIELDS = RESULT_FACTS | {"return_base", "multiplier"}
PNL_NAMES = ("net_pnl", "pnl", "realized_pnl")
SETTLEMENT_FIELDS = RESULT_FIELDS | {"fees", "pnl_basis"}
ROUND_AMOUNTS = {"buy_total", "sell_total", "buy_average", "sell_average"}
_POSSIBLE_REPLAY = "possible replay; identify the original fill or confirm another"
INSTRUMENT_FIELDS = {
    "market", "contract", "symbol", "direction", "unit", "product", "currency",
}
TRADE_FIELDS = INSTRUMENT_FIELDS | PRICES | ROUND_FACTS | {
    "environment", "action", "trade_day", "trade_at", "quantity",
    "distinct_fill", "overlap_pending",
}


def home_root(home):
    return home / ".local/share/trend-animals"


def _read_release_artifact(path, limit):
    if path.resolve(strict=True) != path:
        raise ValueError("release artifact must have a canonical path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
            or info.st_nlink != 1
            or info.st_size > limit
        ):
            raise ValueError("release artifact is not owner-controlled")
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("release artifact exceeds the supported size")
    return raw.decode()


def _installed_pin(home):
    if home is None:
        return None
    try:
        path = home / ".config/trend-animals/daily_release.py"
        assignments = [
            node.value
            for node in ast.parse(_read_release_artifact(path, 65_536)).body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "PIN"
                for target in node.targets
            )
        ]
    except (OSError, RuntimeError, SyntaxError, ValueError):
        return None
    if len(assignments) == 1 and isinstance(assignments[0], ast.Constant):
        value = assignments[0].value
        if isinstance(value, str) and HEX_SHA.fullmatch(value):
            return value
    return None


def _read_release_discipline(home, pin):
    path = home / ".config/trend-animals/skill-releases" / pin / "纪律.md"
    try:
        for directory in (path.parent.parent, path.parent):
            info = directory.lstat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o022
            ):
                return None
        raw = _read_release_artifact(path, 1_000_000)
    except (OSError, RuntimeError, ValueError):
        return None
    match = re.search(r"^# 趋势交易纪律 (v[0-9]+(?:\.[0-9]+)*)\b", raw, re.M)
    return match[1] if match else None


def _context_revisions(directory):
    if not directory.is_dir():
        return []
    return sorted(
        (path for path in directory.iterdir()
         if REVISION.fullmatch(path.name) and path.is_dir()),
        key=lambda path: (int(path.name[1:]), path.name),
        reverse=True,
    )


def _context_info(directory):
    try:
        return read_json(directory / "report-verification.json")
    except _UNVERIFIED:
        return {}


def _edition_cutoff(directory, info):
    cutoff = instant(info.get("cutoff"))
    if cutoff is None:
        return None
    try:
        projection = read_json(directory / "reader-projection.json")
        selection = read_json(directory / "selection-evidence.json")
    except _UNVERIFIED:
        return None
    if (
        instant(projection.get("cutoff")) != cutoff
        or instant(selection.get("cutoff")) != cutoff
    ):
        return None
    return cutoff


def _today_context_revision(revisions, as_of):
    unreadable = (None, {})
    for index, revision in enumerate(revisions):
        info = _context_info(revision)
        cutoff = _edition_cutoff(revision, info)
        if cutoff is None:
            if index == 0:
                return revision, info
            if unreadable[0] is None:
                unreadable = revision, info
        elif cutoff <= as_of:
            return revision, info
    return unreadable


def _context_pointer(pointer, revisions, revision, as_of):
    """Return the named edition and whether the present pointer is consistent."""
    try:
        selected = read_json(pointer)
    except _UNVERIFIED:
        return None, False
    name = selected.get("revision")
    if not isinstance(name, str) or not REVISION.fullmatch(name):
        return None, False
    pointed = next((path for path in revisions if path.name == name), None)
    if pointed is None or selected.get("report_date") != pointer.parent.name:
        return name, False
    if pointed == revision:
        return name, True
    cutoff = _edition_cutoff(pointed, _context_info(pointed))
    return name, (
        (revision is None or int(name[1:]) > int(revision.name[1:]))
        and cutoff is not None and cutoff > as_of
    )


def _context_commit(info):
    source = info.get("source")
    commit = source.get("commit") if isinstance(source, dict) else None
    return commit if isinstance(commit, str) and HEX_SHA.fullmatch(commit) else None


def _context_frozen(root, directory, info, as_of):
    cutoff = instant(info.get("cutoff"))
    commit = _context_commit(info)
    if cutoff is None or cutoff > as_of or commit is None:
        raise ValueError("report has no verified release or cutoff")
    report = frozen_report(root, directory.parent.name, directory.name, commit)
    if report.info != info:
        raise ValueError("report verification changed while reading context")
    if (
        instant(report.projection.get("cutoff")) != cutoff
        or instant(report.selection.get("cutoff")) != cutoff
    ):
        raise ValueError("frozen report cutoffs disagree")
    return report


def _context_discipline(report):
    try:
        return _held_exit_cohort(report)[1]
    except _UNVERIFIED:
        return None


def _prior_context_reports(root, report_day, today_revision, as_of):
    evidence = root / "reports/_evidence"
    if not evidence.is_dir():
        return
    candidates = []
    for directory in evidence.iterdir():
        candidate_day = directory.name
        if day(candidate_day) is None or candidate_day > report_day:
            continue
        for revision in _context_revisions(directory):
            number = int(revision.name[1:])
            if candidate_day == report_day and (
                today_revision is None or number >= int(today_revision[1:])
            ):
                continue
            info = _context_info(revision)
            cutoff = instant(info.get("cutoff"))
            if cutoff is not None and cutoff <= as_of:
                candidates.append((cutoff, candidate_day, number, revision, info))
    for _, _, _, revision, info in sorted(
        candidates, key=lambda item: item[:3], reverse=True,
    ):
        try:
            report = _context_frozen(root, revision, info, as_of)
        except _UNVERIFIED:
            continue
        yield revision, report


def read_context(root, report_day, as_of, *, home=None):
    """Read the board and discipline available at the requested report cutoff."""
    if day(report_day) is None or as_of is None:
        raise ValueError("context requires a valid report day and cutoff")
    if home is None and root.parts[-3:] == (".local", "share", "trend-animals"):
        home = root.parents[2]
    pin = _installed_pin(home)
    context = {
        "report_day": report_day,
        "as_of": as_of.isoformat(),
        "board_groups": [],
        "board_source_day": None,
        "board_revision": None,
        "active_discipline": None,
        "discipline_source": None,
        "pin": pin,
        "today_report": {
            "exists": False, "verified": False, "revision": None, "release": None,
            "cutoff": None, "discipline": None, "matches_pin": None,
        },
    }
    directory = root / "reports/_evidence" / report_day
    revisions = _context_revisions(directory)
    today = context["today_report"]
    revision, info = _today_context_revision(revisions, as_of)
    if revision is not None:
        commit = _context_commit(info)
        today.update(
            exists=True, revision=revision.name, release=commit,
            cutoff=info.get("cutoff") if isinstance(info.get("cutoff"), str) else None,
            matches_pin=(commit == pin if commit and pin else None),
        )
    pointer = directory / "latest-revision.json"
    if os.path.lexists(pointer):
        pointed, consistent = _context_pointer(pointer, revisions, revision, as_of)
        if not consistent:
            today.update(exists=True, revision=today["revision"] or pointed)
            return context
    if revision is not None:
        try:
            report = _context_frozen(root, revision, info, as_of)
            groups, _, complete, tampered = _current_board_groups(
                report, revision, as_of,
            )
        except _UNVERIFIED:
            return context
        discipline = _context_discipline(report)
        today.update(verified=not tampered, discipline=discipline)
        if tampered:
            return context
        if groups and complete:
            context.update(
                board_groups=list(groups), board_source_day=report_day,
                board_revision=revision.name,
            )
        if discipline is not None:
            context.update(
                active_discipline=discipline, discipline_source="today_report",
            )

    cutoff_day = as_of.astimezone(TAIPEI).date().isoformat()
    if not today["exists"] and pin and report_day >= cutoff_day:
        discipline = _read_release_discipline(home, pin)
        if discipline is not None:
            context.update(
                active_discipline=discipline, discipline_source="pinned_release",
            )

    needs_discipline = not today["exists"] and context["active_discipline"] is None
    if needs_discipline or not context["board_groups"]:
        for revision, report in _prior_context_reports(
            root, report_day, today["revision"], as_of,
        ):
            if not context["board_groups"]:
                try:
                    groups, _, complete, tampered = _current_board_groups(
                        report, revision, as_of,
                    )
                except _UNVERIFIED:
                    pass
                else:
                    if groups and complete and not tampered:
                        context.update(
                            board_groups=list(groups),
                            board_source_day=revision.parent.name,
                            board_revision=revision.name,
                        )
            if needs_discipline:
                discipline = _context_discipline(report)
                if discipline is not None:
                    context.update(
                        active_discipline=discipline, discipline_source="prior_report",
                    )
                    needs_discipline = False
            if context["board_groups"] and not needs_discipline:
                break
    return context


def manual_host_evidence(root):
    """Use the existing host-owned state, never a report workspace sidecar."""
    if root.parts[-3:] != (".local", "share", "trend-animals"):
        return None
    return root.parents[2] / ".config/trend-animals/daily-state/manual-display"


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _digest(value):
    return sha256(_encoded(value).encode()).hexdigest()


def _source(home, source, now, *, legacy_mapping=None):
    if not isinstance(source, dict) or set(source) != {
        "session",
        "cwd",
        "at",
        "text_sha256",
    }:
        raise ValueError("an original operator message is required")
    session, cwd, digest = (
        source.get(key) for key in ("session", "cwd", "text_sha256")
    )
    at = instant(source.get("at"))
    if (
        not isinstance(session, str)
        or not SESSION_ID.fullmatch(session)
        or not isinstance(cwd, str)
        or not Path(cwd).is_absolute()
        or not isinstance(digest, str)
        or not HEX_DIGEST.fullmatch(digest)
        or at is None
        or at > now
    ):
        raise ValueError("original operator message reference is invalid")
    matches = []
    for record in session_records(home, session, Path(cwd)):
        if (
            record.get("type") != "response_item"
            or instant(record.get("timestamp")) != at
        ):
            continue
        item = record.get("payload")
        if not isinstance(item, dict):
            continue
        text = operator_message_text(item)
        if (
            not text
            or text.lstrip().startswith(
                (
                    "# AGENTS.md instructions",
                    "<environment_context>",
                    "<hc ",
                )
            )
            or sha256(text.encode()).hexdigest() != digest
        ):
            continue
        if legacy_mapping is not None:
            contract, market = legacy_mapping
            words = {
                word.rstrip(".")
                for word in re.findall(r"[A-Z0-9][A-Z0-9.-]*", text.upper(), re.ASCII)
            }
            if contract not in words or words & MARKETS.keys() != {market}:
                continue
        matches.append(item.get("id"))
    if len(matches) != 1:
        raise ValueError("original operator message is unverified")
    return _digest(["operator", session, matches[0], at.isoformat(), digest])


@contextmanager
def _database(root, *, write=False, create=False):
    path = root / JOURNAL
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Validate every path component, inode, owner and mode before SQLite opens it.
    with closing(_checked_connect(path, write, create)) as db:
        db.row_factory = sqlite3.Row
        with db:
            if write:
                db.execute("""
                    CREATE TABLE IF NOT EXISTS events (
                        seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE,
                        source_id TEXT NOT NULL UNIQUE, fingerprint TEXT NOT NULL,
                        recorded_at TEXT NOT NULL, body TEXT NOT NULL
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS source_replays (
                        source_id TEXT PRIMARY KEY, event_id TEXT NOT NULL,
                        fingerprint TEXT NOT NULL
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS batches (
                        operator_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL
                    )
                """)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS deliveries (
                        event_id TEXT PRIMARY KEY, report_day TEXT NOT NULL,
                        revision TEXT NOT NULL, digest TEXT NOT NULL,
                        basename TEXT NOT NULL
                    )
                """)
                db.execute("BEGIN IMMEDIATE")
            yield db
        if create:
            try:
                marker = os.open(
                    path.with_name(JOURNAL_MARKER),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                )
            except FileExistsError:
                pass
            else:
                os.close(marker)


def _checked_connect(path, write, create):
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("manual journal path must be absolute and canonical")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open("/", flags | os.O_DIRECTORY)
    try:
        for name in path.parts[1:-1]:
            child = os.open(name, flags | os.O_DIRECTORY, dir_fd=fd)
            os.close(fd)
            fd = child
        directory = os.fstat(fd)
        if directory.st_uid != os.geteuid() or directory.st_mode & 0o077:
            raise PermissionError(
                "manual journal directory must be private to its owner"
            )
        if create and not path.exists():
            evidence = manual_host_evidence(path.parents[1])
            if os.path.lexists(path.with_name(JOURNAL_MARKER)) or (
                evidence is not None and any(evidence.glob("latest-*.json"))
            ):
                raise FileNotFoundError("previously verified manual journal is missing")
            try:
                journal = os.open(
                    path.name,
                    os.O_WRONLY | os.O_EXCL | os.O_CREAT | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=fd,
                )
            except FileExistsError:
                pass
            else:
                os.close(journal)
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                value = os.stat(path.name + suffix, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                if not suffix:
                    raise
                continue
            if (
                not stat.S_ISREG(value.st_mode)
                or value.st_uid != os.geteuid()
                or value.st_mode & 0o077
                or value.st_nlink != 1
            ):
                raise PermissionError(
                    "manual journal files must be private to their owner"
                )
    finally:
        os.close(fd)
    mode = "rw" if write else "ro"
    return sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True)


def _quantity_value(value):
    return int(value) if value == value.to_integral_value() else (
        format(value, "f").rstrip("0")
    )


def _reject_fractional_number(_value):
    raise ValueError("fractional numbers must be quoted strings")


def _check_exact_numbers(value):
    if isinstance(value, float):
        _reject_fractional_number(value)
    if isinstance(value, dict):
        for item in value.values():
            _check_exact_numbers(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _check_exact_numbers(item)


def _quantity(value):
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        amount = None
    if (
        amount is None or not amount.is_finite() or not 0 < amount <= 10**9
        or amount.as_tuple().exponent < -MAX_INPUT_CHARS
    ):
        raise ValueError("a positive finite quantity up to 10**9 is required")
    return _quantity_value(amount)


def _balance_after(balance, delta):
    exponent = min(balance.as_tuple().exponent, delta.as_tuple().exponent)
    digits = max(balance.adjusted(), delta.adjusted()) - exponent + 2
    with localcontext(prec=max(64, digits)):
        return balance + delta


def _numbers(body, fields, *, signed=()):
    for key in fields & body.keys():
        if body[key] is None:
            continue
        value = decimal(body[key])
        if value is None or (key not in signed and value < 0):
            raise ValueError(f"invalid {key}")
        body[key] = format(value, "f")


def _instrument(body, *, settled=False, legacy=False):
    contract = body.get("contract")
    symbol = body.pop("symbol", contract)
    pattern = CONTRACT if legacy else SYMBOL
    if (
        not isinstance(symbol, str) or not pattern.fullmatch(symbol)
        or contract not in (None, symbol)
    ):
        raise ValueError("invalid symbol or mismatched contract")
    body["contract"] = symbol
    market = body.get("market")
    if not (settled and market is None) and (
        not isinstance(market, str) or not MARKET.fullmatch(market)
        or (legacy and market not in MARKETS)
    ):
        raise ValueError("invalid market")
    product = body.get("product", "other" if settled else "future")
    if (
        not isinstance(product, str) or product not in PRODUCTS
        or (legacy and product != "future")
        or ("product" not in body and not settled and not CONTRACT.fullmatch(symbol))
    ):
        raise ValueError("invalid product or missing product for undated symbol")
    currency = body.get("currency", MARKETS.get(market))
    if currency is None:
        if not settled or "net_pnl" in body:
            raise ValueError("currency is required for this market and amount")
    elif not isinstance(currency, str) or not CURRENCY.fullmatch(currency):
        raise ValueError("invalid currency")
    direction = body.get("direction")
    if direction not in ("long", "short") and not (settled and direction is None):
        raise ValueError("invalid direction")
    unit = body.get("unit")
    if unit is not None or not (settled or body["action"] == "close_all"):
        if product == "future":
            unit = FUTURE_UNITS.get(unit) if isinstance(unit, str) else None
        if (
            not isinstance(unit, str) or not unit.strip() or len(unit.strip()) > 16
            or any(unicodedata.category(char).startswith("C") for char in unit)
        ):
            raise ValueError("invalid unit")
        body["unit"] = unit.strip()

    # Keep the normalized historical futures request shape for journal replays.
    classic = (
        not settled and product == "future" and CONTRACT.fullmatch(symbol)
        and market in MARKETS and currency == MARKETS[market]
        and type(body.get("quantity")) in (int, type(None))
    )
    body["product"] = None if classic else product
    body["currency"] = None if classic else currency
    for key in ("product", "currency", "market", "unit", "direction"):
        if body.get(key) is None:
            body.pop(key, None)


def _trade_time(body, now):
    occurred = day(body.get("trade_day"))
    at = body.get("trade_at")
    if (
        occurred is None
        or occurred > now.astimezone(TAIPEI).date()
        or (
            at is not None
            and (
                (at := instant(at)) is None
                or at > now
                or at.astimezone(TAIPEI).date() != occurred
            )
        )
    ):
        raise ValueError(
            "a valid trade day and optional timezone-aware time are required"
        )
    if at is not None:
        body["trade_at"] = at.astimezone(UTC).isoformat()


def _trade_values(body):
    for key in ("distinct_fill", "overlap_pending"):
        if key in body and type(body[key]) is not bool:
            raise ValueError(f"invalid {key}")
    _numbers(body, PRICES)
    _labels(body)
    for key in PRICES | ROUND_FACTS | {"trade_at", "round_id", "quantity"}:
        if body.get(key) is None:
            body.pop(key, None)


def _fill(body, now, *, legacy=False):
    close_all = body["action"] == "close_all"
    if set(body) - (
        TRADE_FIELDS | {"round_id"}
        | (SETTLEMENT_FIELDS | set(PNL_NAMES) if close_all else set())
    ):
        raise ValueError("unrecognized fill field")
    if body.get("environment") != "SIMULATE":
        raise ValueError("manual fills require SIMULATE")
    if legacy and type(body.get("quantity")) is not int:
        raise ValueError("legacy opening quantity must be a positive integer")
    if not close_all or body.get("quantity") is not None:
        body["quantity"] = _quantity(body.get("quantity"))
    _instrument(body, legacy=legacy)
    ref = body.get("round_id")
    if ref is not None and (not isinstance(ref, str) or not HEX_DIGEST.fullmatch(ref)):
        raise ValueError("invalid manual round identity")
    _trade_time(body, now)
    _trade_values(body)
    if close_all:
        _normalize_result(body)


def _closed_round(body, now):
    if set(body) - (TRADE_FIELDS | (SETTLEMENT_FIELDS - {"multiplier"})
                    | set(PNL_NAMES) | ROUND_AMOUNTS):
        raise ValueError("unrecognized closed round field")
    if body.get("environment") != "SIMULATE":
        raise ValueError("manual closed rounds require SIMULATE")
    _trade_time(body, now)
    _trade_values(body)
    _normalize_result(body)
    if not RESULT_FACTS & body.keys():
        raise ValueError("closed round requires pnl, return_rate or outcome")
    _require_attribution(body)
    if "quantity" in body:
        body["quantity"] = _quantity(body["quantity"])
    _instrument(body, settled=True)
    _positive_round_amounts(body)


def _positive_round_amounts(body):
    _numbers(body, ROUND_AMOUNTS)
    for key in ROUND_AMOUNTS & body.keys():
        if body[key] is None or Decimal(body[key]) <= 0:
            raise ValueError(f"{key} must be positive")


def _require_attribution(body):
    for key in ("group", "discipline"):
        if not body.get(key):
            raise ValueError(f"round settlement requires {key}")


def _labels(body):
    if body.get("discipline") is not None and (
        not isinstance(body["discipline"], str)
        or not re.fullmatch(r"v[0-9]+(?:\.[0-9]+)*", body["discipline"])
    ):
        raise ValueError("invalid discipline version")
    for key in ROUND_FACTS & body.keys():
        if body[key] is not None and (
            not isinstance(body[key], str)
            or not body[key].strip()
            or len(body[key]) > 120
        ):
            raise ValueError(f"invalid {key}")
    if body.get("group") is not None:
        body["group"] = body["group"].strip()


def _rows(db):
    return [
        strict_json(row["body"]) | {"recorded_at": row["recorded_at"]}
        for row in db.execute("SELECT body, recorded_at FROM events ORDER BY seq")
    ]


def _visible(rows, report_day, as_of):
    return [
        row
        for row in rows
        if instant(row["recorded_at"]) <= as_of
        and row["trade_day"] <= report_day
        and (not row.get("trade_at") or instant(row["trade_at"]) <= as_of)
    ]


def _project(rows, report_day, as_of):
    rows = _visible(rows, report_day, as_of)
    rounds, fills = {}, {}
    for row in rows:
        action, event_id, round_id = (
            row[key] for key in ("action", "event_id", "round_id")
        )
        if action in FILL_ACTIONS or action == "closed_round":
            fills[event_id] = dict(row)
            if round_id not in rounds:
                rounds[round_id] = dict(row)
        # Subsequent changes are interpreted against original immutable IDs.
    for row in rows:
        if row["action"] == "close_all":
            fields = RESULT_FIELDS | {"pnl_basis"}
            rounds[row["round_id"]].update(
                {key: row[key] for key in fields & row.keys()}
            )
            rounds[row["round_id"]].update(row.get("settlement_attribution", {}))
        if row["action"] in {"correct", "result"}:
            if row["round_id"] not in rounds:
                continue
            if row["action"] == "correct":
                target = fills.get(row["target_event"])
                if target is not None:
                    target.update(row["changes"])
                    target.setdefault("updates", []).append(
                        [row["event_id"], row["recorded_at"]]
                    )
                    if target["event_id"] == rounds[row["round_id"]]["event_id"]:
                        rounds[row["round_id"]].update(row["changes"])
                        if "overlap_pending" in row["changes"]:
                            rounds[row["round_id"]]["overlap_confirmed_distinct"] = (
                                row["changes"]["overlap_pending"] is False
                            )
            elif row["action"] == "result":
                fields = SETTLEMENT_FIELDS | {"group", "discipline", "currency"}
                rounds[row["round_id"]].update(
                    {key: row[key] for key in fields & row.keys()}
                )
                closes = [
                    fill
                    for fill in fills.values()
                    if fill["round_id"] == row["round_id"]
                    and fill["action"] in {"close", "close_all", "closed_round"}
                ]
                if closes:
                    closes[-1].setdefault("updates", []).append(
                        [row["event_id"], row["recorded_at"]]
                    )
                    if "outcome" in row:
                        closes[-1]["outcome"] = row["outcome"]
    totals = dict.fromkeys(rounds, Decimal(0))
    averages = dict.fromkeys(rounds)
    entered = set()
    for fill in sorted(fills.values(), key=lambda row: row["trade_day"]):
        if fill.get("overlap_pending") or fill["action"] == "closed_round":
            continue
        rid = fill["round_id"]
        qty = Decimal(fill["quantity"])
        if fill["action"] in {"open", "add"}:
            if rid in entered and totals[rid] == 0:
                raise ValueError("an addition cannot reopen a fully closed round")
            price = decimal(fill.get("price"))
            previous = averages[rid]
            with localcontext(prec=48):
                averages[rid] = (
                    price
                    if not totals[rid]
                    else (previous * totals[rid] + price * qty) / (totals[rid] + qty)
                    if previous is not None and price is not None
                    else None
                )
            totals[rid] = _balance_after(totals[rid], qty)
            entered.add(rid)
        else:
            totals[rid] = _balance_after(totals[rid], qty.copy_negate())
            if rid not in entered or totals[rid] < 0:
                raise ValueError("manual close exceeds the available quantity")
    for rid, opening in rounds.items():
        if not totals[rid] and (outcome := _checked_outcome(opening)) is not None:
            opening["outcome"] = outcome
        if opening["action"] == "closed_round":
            _check_closed_currency(opening)
            fills[opening["event_id"]].update(opening)
        opening["average_entry"] = (
            format(averages[rid], "f") if averages[rid] is not None else None
        )
    return rounds, list(fills.values()), totals


def _same_instrument(request, saved):
    return (
        all(request.get(key) == saved.get(key) for key in ("market", "contract"))
        and request.get("product", "future") == saved.get("product", "future")
        and _currency(request) == _currency(saved)
    )


def _currency(row):
    return row.get("currency", MARKETS.get(row.get("market")))


def _select_round(body, rounds, totals, distinct):
    candidates = [
        key
        for key, remaining in totals.items()
        if remaining > 0
        and _same_instrument(body, rounds[key])
        and body["direction"] == rounds[key]["direction"]
        and body.get("unit") in (None, rounds[key]["unit"])
    ]
    ref = body.get("round_id")
    if ref is not None:
        candidates = [key for key in candidates if key == ref]
        if not candidates:
            raise ValueError("manual fill does not match an open round")
    if len(candidates) > 1:
        raise ValueError("manual fill has an ambiguous round")
    if body["action"] == "open":
        if candidates:
            if not distinct:
                raise ValueError("a matching round exists; identify the addition")
            body["action"] = "add"
            return candidates[0]
        return _digest(["round", body["event_id"]])
    if not candidates:
        raise ValueError("manual fill requires a matching open round")
    rid = candidates[0]
    if body["action"] == "close_all":
        quantity = _quantity_value(totals[rid])
        if body.get("quantity") not in (None, quantity):
            raise ValueError("full close quantity must match the open balance")
        body["quantity"] = quantity
        body.setdefault("unit", rounds[rid]["unit"])
        if RESULT_FACTS & body.keys():
            opening = rounds[rid]
            _settlement_attribution(body, opening)
            if supplied := {
                key: body[key]
                for key in ("group", "discipline")
                if key in body and body[key] != opening.get(key)
            }:
                body["settlement_attribution"] = supplied
    return rid


def _same_occurrence(request, saved):
    openings = {"open", "add"}
    return (
        (
            request["action"] == saved["action"]
            or (request["action"] in openings and saved["action"] in openings)
        )
        and _same_instrument(request, saved)
        and request.get("direction") == saved.get("direction")
        and request["trade_day"] == saved["trade_day"]
        and request.get("unit") in (None, saved.get("unit"))
        and request.get("round_id") in (None, saved["round_id"])
        and request.get("quantity") in (None, saved.get("quantity"))
        and not (
            request.get("trade_at")
            and saved.get("trade_at")
            and request["trade_at"] != saved["trade_at"]
        )
    )


def _reported_product(row):
    if row.get("explicit_future"):
        return "future"
    product = row.get("product")
    if product == "future" and row["action"] != "closed_round":
        return None
    return product


def canonical_instrument(market, symbol):
    """Compare known market prefixes without changing the recorded identity."""
    if market is not None:
        symbol = symbol.removeprefix(market + ".")
    else:
        prefix, _, rest = symbol.partition(".")
        if rest and (prefix in MARKETS or prefix in ("CC", "CRYPTO", "SH", "SZ")):
            market, symbol = prefix, rest
    if market in ("CC", "CRYPTO"):
        return "CRYPTO", symbol.removeprefix("CC.")
    if market == "CN":
        prefix, dot, rest = symbol.partition(".")
        if dot and prefix in ("SH", "SZ"):
            exchange, equity = a_share_symbol(prefix, rest)
            return (exchange, equity) if equity is not None else (market, rest)
    if market in ("CN", "SH", "SZ") or (
        market is None and symbol.endswith((".SH", ".SZ"))
    ):
        exchange, equity = a_share_symbol(market or "CN", symbol)
        if equity is not None:
            return exchange, equity
    return market, symbol


def _matching_settlement_instrument(request, saved):
    requested_market, requested_symbol = canonical_instrument(
        request.get("market"), request["contract"],
    )
    saved_market, saved_symbol = canonical_instrument(
        saved.get("market"), saved["contract"],
    )
    requested_product = _reported_product(request)
    saved_product = _reported_product(saved)
    return (
        requested_symbol == saved_symbol
        and (
            requested_market == saved_market
            or requested_market is None
            or saved_market is None
        )
        and (
            requested_product == saved_product
            or requested_product in (None, "other")
            or saved_product in (None, "other")
        )
    )


def _matching_settlement_time(first, second):
    first_at, second_at = first.get("trade_at"), second.get("trade_at")
    return first["trade_day"] == second["trade_day"] and (
        not first_at or not second_at or first_at == second_at
    )


def _effective_settlement_close(fills):
    closes = [
        fill for fill in fills
        if fill["action"] in {"close", "close_all"} and not fill.get("overlap_pending")
    ]
    if not closes:
        return None
    final_day = max(fill["trade_day"] for fill in closes)
    timed = [
        (instant(fill.get("trade_at")), fill)
        for fill in closes
        if fill["trade_day"] == final_day
    ]
    if any(at is None for at, _ in timed):
        return {"trade_day": final_day, "trade_at": None}
    return max(timed, key=lambda entry: entry[0])[1]


def _possible_settlement_replay(request, rows, now):
    date = request["trade_day"]
    rounds, fills, totals = _project(rows, date, now)
    closing_fills = {}
    for fill in fills:
        action = fill["action"]
        if action not in {"close", "close_all", "closed_round"}:
            continue
        rid = fill["round_id"]
        opening = rounds[rid]
        if not _matching_settlement_instrument(request, opening):
            continue
        if action == "closed_round":
            if _matching_settlement_time(request, fill):
                return True
        elif not totals[rid] and RESULT_FACTS & opening.keys():
            closing_fills.setdefault(rid, []).append(fill)
    return any(
        close is not None and _matching_settlement_time(request, close)
        for close in map(_effective_settlement_close, closing_fills.values())
    )


def _require_distinct_settlement(body, opening, close, rounds, distinct):
    if (
        distinct or opening["action"] == "closed_round"
        or RESULT_FACTS & opening.keys() or not RESULT_FACTS & body.keys()
    ):
        return
    if any(
        row["action"] == "closed_round"
        and not row.get("overlap_pending")
        and _matching_settlement_time(close, row)
        and _matching_settlement_instrument(opening, row)
        for row in rounds.values()
    ):
        raise ValueError(_POSSIBLE_REPLAY)


def _same_legacy_file_replay(request, saved, origin, fingerprint):
    # Older imports rounded JSON numbers through float before hashing the fill.
    if (
        origin["kind"] != "legacy"
        or saved["origin"]["kind"] != "legacy"
        or origin.get("sha256") is None
        or origin["sha256"] != saved["origin"].get("sha256")
    ):
        return False
    candidate = dict(request)
    for key in PRICES & request.keys() & saved.keys():
        current, previous = decimal(request[key]), decimal(saved[key])
        if current is not None and (
            current == previous
            or format(Decimal(str(float(current))), "f") == saved[key]
        ):
            candidate[key] = saved[key]
    group, old_group = request.get("group"), saved.get("group")
    if (
        group is not None
        and old_group is not None
        and group.strip() == old_group.strip()
    ):
        candidate["group"] = old_group
    return _digest(candidate) == fingerprint


def _source_replay(db, source_id, request, fingerprints, origin):
    row = db.execute(
        "SELECT e.body, COALESCE(r.fingerprint, e.fingerprint) fingerprint "
        "FROM events e LEFT JOIN source_replays r "
        "ON r.event_id=e.event_id AND r.source_id=? "
        "WHERE e.source_id=? OR r.source_id IS NOT NULL",
        (source_id, source_id),
    ).fetchone()
    if row is not None:
        saved = strict_json(row["body"])
        if row["fingerprint"] not in fingerprints and not _same_legacy_file_replay(
            request, saved, origin, row["fingerprint"],
        ):
            raise ValueError("original message already recorded with different facts")
        return saved


def _content_replay(db, request, fingerprints, distinct, now):
    if distinct:
        return None
    exact = list(
        db.execute(
            "SELECT body FROM events WHERE fingerprint IN (?, ?) ORDER BY seq",
            fingerprints,
        )
    )
    if len(exact) > 1:
        raise ValueError("more than one matching fill; identify the original event")
    if exact:
        result = strict_json(exact[0]["body"])
    elif request["action"] == "closed_round":
        if _possible_settlement_replay(request, _rows(db), now):
            raise ValueError(_POSSIBLE_REPLAY)
        return None
    elif request["action"] in FILL_ACTIONS:
        possible = [row for row in _rows(db) if _same_occurrence(request, row)]
        if not possible:
            return None
        if len(possible) != 1 or any(
            request.get(key) is not None and request[key] != possible[0].get(key)
            for key in PRICES | ROUND_FACTS | SETTLEMENT_FIELDS | {"overlap_pending"}
        ):
            raise ValueError(_POSSIBLE_REPLAY)
        result = possible[0]
    else:
        return None
    return result


def _correction(body):
    target, changes = body.get("target_event"), body.get("changes")
    if (
        set(body) != {"action", "target_event", "changes"}
        or not isinstance(target, str)
        or not HEX_DIGEST.fullmatch(target)
        or not isinstance(changes, dict)
        or not changes
        or set(changes) - (PRICES | ROUND_FACTS | SETTLEMENT_FIELDS | set(PNL_NAMES)
                           | ROUND_AMOUNTS
                           | {"quantity", "overlap_pending", "currency"})
    ):
        raise ValueError("correction requires the original fill and supported changes")
    changes = body["changes"] = dict(changes)
    if "quantity" in changes:
        changes["quantity"] = _quantity(changes["quantity"])
    if "overlap_pending" in changes and type(changes["overlap_pending"]) is not bool:
        raise ValueError("invalid overlap status")
    _numbers(changes, PRICES)
    _positive_round_amounts(changes)
    _labels(changes)
    _normalize_result(changes)


def _result(body):
    rid = body.get("round_id")
    facts = SETTLEMENT_FIELDS | set(PNL_NAMES) | {"currency"}
    fields = facts | {"action", "round_id", "group", "discipline", "distinct_fill"}
    if (
        set(body) - fields
        or not facts & body.keys()
        or not isinstance(rid, str)
        or not HEX_DIGEST.fullmatch(rid)
    ):
        raise ValueError("round result requires a matching round and confirmed facts")
    if "distinct_fill" in body and type(body["distinct_fill"]) is not bool:
        raise ValueError("invalid distinct_fill")
    _normalize_result(body)
    _labels(body)
    for key in ("group", "discipline"):
        if body.get(key) is None:
            body.pop(key, None)


def _normalize_result(body):
    for alias in PNL_NAMES[1:]:
        if alias in body:
            val = decimal(body.pop(alias))
            if val is None or ("net_pnl" in body and val != decimal(body["net_pnl"])):
                raise ValueError("invalid or conflicting pnl")
            body.setdefault("net_pnl", format(val, "f"))
    fields = RESULT_FIELDS & body.keys()
    if ("outcome" in body and body["outcome"] not in ("win", "loss", "flat")) or any(
        body[key] is None for key in fields
    ):
        raise ValueError("round result requires confirmed facts")
    _numbers(body, (fields | {"fees"}) - {"outcome"}, signed={"net_pnl", "return_rate"})
    for key in {"return_base", "multiplier"} & fields:
        if Decimal(body[key]) <= 0:
            raise ValueError(f"{key} must be positive")
    if "pnl_basis" in body and body["pnl_basis"] not in ("gross", "net"):
        raise ValueError("invalid pnl_basis")
    if (outcome := _checked_outcome(body)) is not None:
        body["outcome"] = outcome


def _settlement_attribution(body, opening):
    for key in ("group", "discipline"):
        recorded = opening.get(key)
        if key == "group" and recorded:
            recorded = recorded.strip()
        if recorded and body.get(key) not in (None, recorded):
            raise ValueError(f"round settlement conflicts with opening {key}")
    attributed = opening | body
    _require_attribution(attributed)
    if (group := attributed["group"].strip()) != opening.get("group"):
        body["group"] = group


def _check_closed_currency(body):
    currency = _currency(body)
    if (
        (currency is None and "net_pnl" in body)
        or (currency is not None and (
            not isinstance(currency, str) or not CURRENCY.fullmatch(currency)
        ))
    ):
        raise ValueError("invalid or missing currency for round settlement")


def _checked_outcome(facts):
    signs = set()
    for key in ("net_pnl", "return_rate"):
        if (value := decimal(facts.get(key))) is not None:
            signs.add("win" if value > 0 else "loss" if value < 0 else "flat")
    if (explicit := facts.get("outcome")) is not None:
        signs.add(explicit)
    if len(signs) > 1:
        raise ValueError("round outcome conflicts with reported settlement")
    net, base, rate = (
        decimal(facts.get(key))
        for key in (
            "net_pnl",
            "return_base",
            "return_rate",
        )
    )
    if net is not None and base is not None and rate is not None:
        with localcontext(prec=64):
            if net != base * rate:
                raise ValueError(
                    "reported rate conflicts with reported amount and base"
                )
    return next(iter(signs), None)


def _result_close(body, rounds, fills, totals):
    rid = body["round_id"]
    opening = rounds.get(rid)
    if opening is None or totals[rid]:
        raise ValueError("round result requires a fully closed round")
    close = opening if opening["action"] == "closed_round" else (
        _effective_settlement_close(fill for fill in fills if fill["round_id"] == rid)
    )
    if close is None:
        raise ValueError("round result requires a fully closed round")
    _settlement_attribution(body, opening)
    if "currency" in body:
        effective = opening.get("currency") or MARKETS.get(opening.get("market"))
        currency = body["currency"]
        if (
            not isinstance(currency, str) or not CURRENCY.fullmatch(currency)
            or (effective is not None and currency != effective)
        ):
            raise ValueError("result currency must match the round currency")
    if (outcome := _checked_outcome(opening | body)) is not None:
        body["outcome"] = outcome
    return close


def _strict_labels(labels, context, *, settled=False):
    group, discipline = labels.get("group"), labels.get("discipline")
    if (settled or group is not None) and group not in context["board_groups"]:
        raise ValueError(
            f"group {group!r} is not in verified board_groups: "
            + ", ".join(context["board_groups"])
        )
    active = context["active_discipline"]
    if (settled or discipline is not None) and discipline != active:
        raise ValueError(
            f"discipline {discipline!r} does not match active_discipline {active!r}"
        )


def _check_strict_settlement(round_id, projected, totals, context):
    if round_id not in projected:
        raise ValueError("round is unavailable at the strict context cutoff")
    if not totals[round_id] and RESULT_FACTS & projected[round_id].keys():
        _strict_labels(projected[round_id], context, settled=True)


def _record_item(db, body, source_id, origin, now, *, require_context=None):
    body = dict(body)
    action = body.get("action")
    if not isinstance(action, str):
        raise ValueError("unrecognized manual trade action")
    labels = body.get("changes") if action == "correct" else body
    reported_group = labels.get("group") if isinstance(labels, dict) else None
    explicit_future = action in FILL_ACTIONS and body.get("product") == "future"
    if action in FILL_ACTIONS:
        _fill(body, now, legacy=origin["kind"] == "legacy")
    elif action == "closed_round":
        _closed_round(body, now)
    elif action == "correct":
        _correction(body)
    elif action == "result":
        _result(body)
    else:
        raise ValueError("unrecognized manual trade action")
    distinct = body.pop("distinct_fill", False)
    fingerprint = _digest(body)
    previous_fingerprint = fingerprint
    # Before group normalization, an exact retry could include padded attribution.
    if (
        action != "closed_round" and isinstance(reported_group, str)
        and reported_group != reported_group.strip()
    ):
        previous_labels = {"group": reported_group}
        previous_body = (
            body | {"changes": body["changes"] | previous_labels}
            if action == "correct" else body | previous_labels
        )
        previous_fingerprint = _digest(previous_body)
    fingerprints = (fingerprint, previous_fingerprint)
    result = _source_replay(db, source_id, body, fingerprints, origin)
    if result is not None:
        return _receipt(result)
    context = require_context() if require_context is not None else None
    if context is not None:
        labels = body["changes"] if action == "correct" else body
        _strict_labels(labels, context)
    report_day = now.astimezone(TAIPEI).date().isoformat()
    result = _content_replay(db, body, fingerprints, distinct, now)
    if result is not None:
        if context is not None:
            projected, _, totals = _project(_rows(db), report_day, now)
            _check_strict_settlement(result["round_id"], projected, totals, context)
        db.execute(
            "INSERT INTO source_replays VALUES (?, ?, ?)",
            (source_id, result["event_id"], fingerprint),
        )
        return _receipt(result)
    rows = _rows(db)
    body["event_id"] = _digest(["event", source_id])
    body["origin"] = origin
    if explicit_future:
        body["explicit_future"] = True
    if action == "correct":
        _, fills, _ = _project(rows, report_day, now)
        target = next(
            (fill for fill in fills if fill["event_id"] == body["target_event"]),
            None,
        )
        if target is None:
            raise ValueError("correction requires an existing fill")
        if target["action"] != "closed_round" and set(body["changes"]) - (
            PRICES | ROUND_FACTS | {"quantity", "overlap_pending"}
        ):
            raise ValueError("settlement correction requires a direct closed round")
        if set(body["changes"]) & ROUND_FACTS and target["action"] not in (
            "open", "closed_round",
        ):
            raise ValueError("opening attribution requires the original opening fill")
        body.update(round_id=target["round_id"], trade_day=target["trade_day"])
    elif action == "result":
        rounds, fills, totals = _project(rows, report_day, now)
        close = _result_close(body, rounds, fills, totals)
        body["trade_day"] = close["trade_day"]
        _require_distinct_settlement(
            body, rounds[body["round_id"]], close, rounds, distinct,
        )
    elif action == "closed_round":
        body["round_id"] = _digest(["round", body["event_id"]])
    else:
        rounds, fills, totals = _project(rows, body["trade_day"], now)
        body["round_id"] = _select_round(body, rounds, totals, distinct)
        opening = rounds.get(body["round_id"], {})
        if action == "close_all":
            close = body
            if RESULT_FACTS & body.keys() and not body.get("overlap_pending"):
                round_fills = [
                    fill for fill in fills if fill["round_id"] == body["round_id"]
                ]
                close = _effective_settlement_close([*round_fills, body])
            _require_distinct_settlement(body, opening, close, rounds, distinct)
        if (
            body.get("trade_at")
            and opening.get("trade_at")
            and (instant(body["trade_at"]) < instant(opening["trade_at"]))
        ):
            raise ValueError("manual fill predates the round opening")
    recorded_at = now.astimezone(UTC).isoformat()
    projected, _, totals = _project(
        rows + [body | {"recorded_at": recorded_at}], report_day, now,
    )
    rid = body["round_id"]
    if context is not None:
        _check_strict_settlement(rid, projected, totals, context)
    if action == "correct" and not totals[rid] and RESULT_FACTS & projected[rid].keys():
        _require_attribution(projected[rid])
    db.execute(
        "INSERT INTO events (event_id, source_id, fingerprint, recorded_at, body)"
        " VALUES (?, ?, ?, ?, ?)",
        (body["event_id"], source_id, fingerprint, recorded_at, _encoded(body)),
    )
    return _receipt(body)


def _legacy_operator_id(operator_id):
    return _digest(["legacy-operator", operator_id])


def _operator_event(db, operator_id):
    return db.execute("""
        SELECT e.event_id, CASE
            WHEN r.source_id = :legacy_alias THEN 'legacy'
            WHEN r.source_id = :operator OR e.source_id = :operator THEN 'operator'
            ELSE json_extract(e.body, '$.origin.kind')
        END AS kind
        FROM events e
        LEFT JOIN source_replays r ON r.event_id = e.event_id
            AND r.source_id IN (:operator, :legacy_alias)
        WHERE e.source_id = :operator OR r.source_id IS NOT NULL
           OR json_extract(e.body, '$.origin.operator_message') = :operator
        ORDER BY e.seq
        LIMIT 1
    """, {"operator": operator_id, "legacy_alias": _legacy_operator_id(operator_id)}
    ).fetchone()


def _record_batch(db, body, operator_id, origin, now, saved, *, require_context=None):
    items = body.get("items")
    expected_fields = {"action", "items"}
    if saved is not None and (
        set(body) != expected_fields or saved["fingerprint"] != _digest(items)
    ):
        raise ValueError("original message already recorded with different facts")
    if (
        set(body) != expected_fields
        or not isinstance(items, list) or not 1 <= len(items) <= 100
        or any(
            not isinstance(item, dict)
            or "source" in item
            or item.get("action") == "batch"
            for item in items
        )
    ):
        raise ValueError(
            "batch requires 1 to 100 trade items without their own sources"
        )
    if saved is None:
        if _operator_event(db, operator_id) is not None:
            raise ValueError("original message already recorded with different facts")
        if require_context is not None:
            require_context()
        db.execute("INSERT INTO batches VALUES (?, ?)", (operator_id, _digest(items)))
    return {
        "items": [
            _record_item(
                db, item, _digest(["operator-item", operator_id, index]),
                origin, now, require_context=require_context,
            )
            for index, item in enumerate(items)
        ],
    }


def record(root, home, body, now, *, legacy=None, clock=None, strict_context=False):
    if not isinstance(body, dict):
        raise ValueError("manual trade input must be an object")
    _check_exact_numbers(body)
    body = dict(body)
    reference = body.pop("source", None)
    mapping = (
        (body["contract"], body["market"])
        if legacy is not None and legacy.get("market_mapping") == "operator"
        else None
    )
    operator_id = _source(home, reference, now, legacy_mapping=mapping)
    source_id = (
        _digest(["legacy", legacy["source"], legacy["record"]])
        if legacy
        else operator_id
    )
    origin = (legacy or {}) | {
        "kind": "operator" if legacy is None else "legacy",
        "operator_source": reference,
        "operator_message": operator_id,
    }
    context = None
    context_at = None

    def current_context():
        nonlocal context, context_at
        if context_at != now:
            report_day = now.astimezone(TAIPEI).date().isoformat()
            context = read_context(root, report_day, now, home=home)
            if not context["board_groups"]:
                raise ValueError(
                    "strict context requires verified board_groups; "
                    "run context to inspect"
                )
            if not context["active_discipline"]:
                raise ValueError(
                    "strict context requires a verified active_discipline; "
                    "run context to inspect"
                )
            context_at = now
        return context

    if strict_context and not os.path.lexists(root / JOURNAL):
        current_context()
    require_context = current_context if strict_context else None
    with _database(root, write=True, create=True) as db:
        now = clock() if clock else now
        saved = db.execute(
            "SELECT fingerprint FROM batches WHERE operator_id=?", (operator_id,),
        ).fetchone()
        if body.get("action") == "batch":
            return _record_batch(
                db, body, operator_id, origin, now, saved,
                require_context=require_context,
            )
        if saved is not None:
            raise ValueError("original message already recorded with different facts")
        previous = _operator_event(db, operator_id)
        if previous is not None and previous["kind"] != origin["kind"]:
            raise ValueError("original message already recorded with different facts")
        receipt = _record_item(
            db, body, source_id, origin, now, require_context=require_context,
        )
        if legacy:
            if previous is not None and previous["event_id"] != receipt["event_id"]:
                raise ValueError(
                    "original message already recorded with different facts"
                )
            db.execute("""
                INSERT OR IGNORE INTO source_replays
                SELECT ?, event_id, fingerprint FROM events WHERE event_id = ?
            """, (_legacy_operator_id(operator_id), receipt["event_id"]))
        return receipt


def _original_legacy(item, market, now):
    required = {
        "source",
        "environment",
        "instrument",
        "contract",
        "product",
        "open_date",
        "opening_side",
        "opening_quantity",
        "quantity_unit",
        "status",
        "recorded_at",
    }
    closing = {"close_date", "closing_price", "realized_pnl", "outcome"}
    fields = required | closing | {"entry_signal_reported", "opening_price", "market"}
    if (
        required - item.keys()
        or item.keys() - fields
        or item["product"] != "期货"
        or item["status"] != "待平仓回报"
        or any(item.get(key) is not None for key in closing)
    ):
        raise ValueError("legacy file must describe one unresolved simulated opening")
    direction = {
        "买入开多": "long",
        "买入开仓": "long",
        "卖出开空": "short",
        "卖出开仓": "short",
    }.get(item["opening_side"])
    original_at = instant(item["recorded_at"])
    opened = day(item["open_date"])
    if (
        direction is None
        or original_at is None
        or opened is None
        or original_at > now
        or original_at.astimezone(TAIPEI).date() < opened
        or any(
            not isinstance(item[key], str)
            or not item[key].strip()
            or len(item[key]) > 120
            for key in ("source", "instrument")
        )
        or not isinstance(item["contract"], str)
        or not CONTRACT.fullmatch(item["contract"])
    ):
        raise ValueError("legacy opening identity or registration date is unverified")
    fill = {
        "environment": item["environment"],
        "market": market,
        "contract": item["contract"],
        "direction": direction,
        "unit": item["quantity_unit"],
        "action": "open",
        "trade_day": item["open_date"],
        "quantity": item["opening_quantity"],
        "signal": item.get("entry_signal_reported"),
        "price": item.get("opening_price"),
    }
    original = {
        "source": item["source"],
        "instrument": item["instrument"],
        "recorded_at": item["recorded_at"],
        "market_mapping": "legacy" if item.get("market") is not None else "operator",
        "record": _digest(
            [
                item["contract"],
                item["open_date"],
                direction,
                original_at.astimezone(UTC).isoformat(),
            ]
        ),
    }
    return fill, original


def _legacy_fill_numbers(fill):
    result = dict(fill)
    for key, value in fill.items():
        if isinstance(value, Decimal):
            if key not in PRICES:
                raise ValueError("legacy decimal numbers require a price or fees field")
            result[key] = str(value)
    return result


def import_legacy(root, home, path, authorization, now, *, clock=None):
    if (
        not isinstance(authorization, dict)
        or "source" not in authorization
        or set(authorization) - {"source", "market"}
    ):
        raise ValueError("legacy import requires an original operator message")
    raw = private_bytes(path.absolute(), limit=65_536)
    item = strict_json(raw, parse_float=Decimal)
    if isinstance(item, dict) and "schema" not in item:
        recorded_market = item.get("market")
        proposed_market = authorization.get("market")
        if recorded_market is not None and proposed_market not in (
            None,
            recorded_market,
        ):
            raise ValueError("confirmed market conflicts with the original legacy file")
        market = recorded_market if recorded_market is not None else proposed_market
        if not isinstance(market, str) or market not in MARKETS:
            raise ValueError("confirm the legacy contract's market before importing")
        fill, origin = _original_legacy(item, market, now)
        return record(
            root,
            home,
            _legacy_fill_numbers(fill) | {"source": authorization["source"]},
            now,
            legacy=origin | {"sha256": sha256(raw).hexdigest()},
            clock=clock,
        )
    if "market" in authorization:
        raise ValueError("the prepared legacy fill already specifies a market")
    if (
        not isinstance(item, dict)
        or set(item) != {"schema", "source", "record", "fill"}
        or item["schema"] != "trend-v3-manual-trade-legacy.v1"
        or any(
            not isinstance(item[key], str)
            or not item[key].strip()
            or len(item[key]) > 120
            for key in ("source", "record")
        )
        or not isinstance(item["fill"], dict)
        or item["fill"].get("action") != "open"
        or ("source" in item["fill"] or "distinct_fill" in item["fill"])
    ):
        raise ValueError(
            "legacy import requires an identified owner-reviewed opening fill"
        )
    origin = {key: item[key] for key in ("source", "record")} | {
        "sha256": sha256(raw).hexdigest()
    }
    return record(
        root, home, _legacy_fill_numbers(item["fill"]) | authorization,
        now, legacy=origin, clock=clock,
    )


def _receipt(body):
    return {key: body[key] for key in ("event_id", "round_id")}


def backfill_at(trade_day, recorded_at):
    recorded = instant(recorded_at).astimezone(TAIPEI)
    return recorded.isoformat() if recorded.date().isoformat() > trade_day else None


def _public_facts(row):
    if "product" not in row:
        return row
    result = row | {"symbol": row["contract"], "code": instrument_code(row)}
    if "net_pnl" in row:
        result["pnl"] = row["net_pnl"]
    return result


def read_snapshot(root, report_day, as_of, *, delivery=False):
    try:
        with _database(root) as db:
            if delivery:
                db.execute("BEGIN")
            rows = _visible(_rows(db), report_day, as_of)
            receipts = (
                {
                    row["event_id"]: dict(row)
                    for row in db.execute("SELECT * FROM deliveries")
                }
                if delivery
                else {}
            )
    except FileNotFoundError:
        return {
            "state": "missing",
            "positions": [],
            "fills": [],
            "rounds": [],
            "previously_initialized": os.path.lexists(
                (root / JOURNAL).with_name(JOURNAL_MARKER)
            ),
        }
    rounds, fills, totals = _project(rows, report_day, as_of)
    positions = [
        {
            "round_id": key,
            "code": instrument_code(opening),
            "market": opening["market"],
            "currency": _currency(opening),
            "quantity": _quantity_value(
                totals[key].copy_negate()
                if opening["direction"] == "short"
                else totals[key]
            ),
            "trade_day": opening["trade_day"],
            "direction": opening["direction"],
            "unit": opening["unit"],
            "product": opening.get("product", "future"),
            "average_entry": opening["average_entry"],
            "unrealized_pnl": None,
            "source": "manual",
            "backfill_at": backfill_at(opening["trade_day"], opening["recorded_at"]),
        }
        for key, opening in rounds.items()
        if totals[key] > 0
    ]
    pending = {fill["round_id"] for fill in fills if fill.get("overlap_pending")}
    result = {
        "state": "verified",
        "positions": positions,
        "event_ids": [row["event_id"] for row in rows],
        "rounds": [
            _public_facts(opening)
            | {
                "remaining": _quantity_value(totals[rid]),
                "source": "manual",
                "overlap_pending": rid in pending,
            }
            for rid, opening in rounds.items()
        ],
        "fills": [_public_facts(fill) | {"price": fill.get("price")} for fill in fills],
    }

    if delivery:
        result["delivery"] = {
            key: {"state": "verified", **receipts[key]}
            if key in receipts
            else {"state": "pending"}
            for key in result["event_ids"]
        }
    return result


def confirm_delivery(root, event_ids, day, revision, digest, basename):
    """Retain the first verified host copy that included each event."""
    if not event_ids:
        return
    with _database(root, write=True) as db:
        db.executemany(
            "INSERT OR IGNORE INTO deliveries "
            "SELECT event_id, ?, ?, ?, ? FROM events WHERE event_id=?",
            [(day, revision, digest, basename, key) for key in event_ids],
        )


def main(argv=None, *, clock=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    record_command = commands.add_parser("record")
    record_command.add_argument("--strict-context", action="store_true")
    legacy = commands.add_parser("import-legacy")
    legacy.add_argument("input", type=Path)
    status = commands.add_parser("status")
    status.add_argument("report_day")
    status.add_argument("--as-of")
    context = commands.add_parser("context")
    context.add_argument("report_day", nargs="?")
    context.add_argument("--as-of")
    args = parser.parse_args(argv)
    home = Path.home()
    root = home_root(home)
    if clock is None:

        def clock():
            return datetime.now(UTC)

    now = clock()
    try:
        if args.command in ("record", "import-legacy"):
            raw = sys.stdin.read(MAX_INPUT_CHARS + 1)
            if len(raw) > MAX_INPUT_CHARS:
                raise ValueError("manual trade input exceeds the supported size")
            body = strict_json(raw, parse_float=_reject_fractional_number)
            result = (
                record(
                    root, home, body, now, clock=clock,
                    strict_context=args.strict_context,
                )
                if args.command == "record"
                else import_legacy(root, home, args.input, body, now, clock=clock)
            )
        else:
            as_of = instant(args.as_of) if args.as_of else now
            report_day = args.report_day
            if args.command == "context" and report_day is None:
                report_day = now.astimezone(TAIPEI).date().isoformat()
            if day(report_day) is None or as_of is None or as_of > now:
                raise ValueError(
                    f"{args.command} requires a valid report day and past cutoff"
                )
            result = (
                read_context(root, report_day, as_of, home=home)
                if args.command == "context"
                else read_snapshot(root, report_day, as_of, delivery=True)
            )
    except (OSError, sqlite3.Error, TypeError, ValueError) as error:
        print(str(error), file=sys.stderr)
        return 1
    print(_encoded(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
