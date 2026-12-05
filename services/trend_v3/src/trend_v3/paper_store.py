"""Private durable paper plans, replies, and submission attempts."""

import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from hashlib import sha256

from .paper_authority import require_private_dir, strict_json
from .paper_evidence import decimal, instant, text

EXIT_RECEIPTS = """CREATE TABLE IF NOT EXISTS exit_receipts (
    token TEXT NOT NULL REFERENCES attempts(token),
    at TEXT NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY (token, at, body)
)"""

DANGER_AUTHORIZATIONS = """CREATE TABLE IF NOT EXISTS danger_authorizations (
    token TEXT PRIMARY KEY REFERENCES attempts(token) ON DELETE CASCADE,
    body TEXT NOT NULL, submitted_at TEXT
)"""

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS position_history (identity TEXT, as_of TEXT,
        body TEXT NOT NULL, PRIMARY KEY(identity, as_of))""",
    """CREATE TABLE IF NOT EXISTS positions (identity TEXT PRIMARY KEY,
        body TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS plans (
        id TEXT PRIMARY KEY, report_day TEXT NOT NULL, body TEXT NOT NULL,
        created TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS current_plan (
        report_day TEXT PRIMARY KEY, id TEXT NOT NULL REFERENCES plans(id)
    )""",
    """CREATE TABLE IF NOT EXISTS replies (
        event_id TEXT PRIMARY KEY, plan TEXT NOT NULL REFERENCES plans(id),
        body TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS approvals (
        plan TEXT NOT NULL REFERENCES plans(id), item TEXT NOT NULL,
        quantity INTEGER NOT NULL, at TEXT NOT NULL,
        PRIMARY KEY (plan, item)
    )""",
    """CREATE TABLE IF NOT EXISTS decisions (
        plan TEXT NOT NULL REFERENCES plans(id), item TEXT NOT NULL,
        state TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY (plan, item)
    )""",
    """CREATE TABLE IF NOT EXISTS attempts (
        token TEXT PRIMARY KEY, economic_key TEXT NOT NULL,
        plan TEXT NOT NULL REFERENCES plans(id),
        item TEXT NOT NULL, quantity INTEGER NOT NULL, number INTEGER NOT NULL,
        state TEXT NOT NULL, order_id TEXT, filled INTEGER, filled_notional TEXT,
        reason TEXT, reconciled TEXT,
        UNIQUE (economic_key, number)
    )""",
    """CREATE TABLE IF NOT EXISTS retries (
        token TEXT PRIMARY KEY REFERENCES attempts(token),
        event_id TEXT NOT NULL REFERENCES replies(event_id),
        quantity INTEGER NOT NULL, at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS attempt_dispatches (
        token TEXT PRIMARY KEY REFERENCES attempts(token) ON DELETE CASCADE,
        mode TEXT NOT NULL CHECK(mode IN ('opening', 'late', 'retry')),
        event_id TEXT NOT NULL REFERENCES replies(event_id),
        submitted_at TEXT,
        reference_price TEXT NOT NULL
    )""",
)


def has_danger_authorizations(store):
    return store.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='danger_authorizations'"
    ).fetchone() is not None



def handoff_plan(path, scope, verification):
    """Read the currently saved plan only when the owner and evidence still match."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None, None
    require_private_dir(path.parent)
    if (
        path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
        or info.st_uid != os.geteuid() or info.st_mode & 0o077
    ):
        raise PermissionError("paper state must be owned by the caller and private")
    with closing(
        sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)
    ) as database:
        row = database.execute(
            "SELECT body, created FROM plans "
            "JOIN current_plan ON plans.id = current_plan.id "
            "WHERE current_plan.report_day = ?", (scope["date"],),
        ).fetchone()
    if row is None:
        return None, None
    plan = strict_json(row[0])
    digest = sha256(
        (verification["projection_sha256"] + verification["selection_sha256"]).encode()
    ).hexdigest()
    if (
        plan["date"] != scope["date"] or plan["owner"] != scope["owner"]
        or plan["session"] != scope["id"] or plan["report_hash"] != digest
        or plan["report_version"] != verification["revision"]
    ):
        return None, None
    return plan, instant(row[1])


@contextmanager
def transaction(path):
    # SQLite must never create the main database with the host's ambient umask.
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o077
        ):
            raise PermissionError("paper state must be owned by the caller and private")
    finally:
        os.close(fd)

    connection = sqlite3.connect(path, timeout=10, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA synchronous=FULL")
        connection.execute("BEGIN IMMEDIATE")
        for statement in SCHEMA:
            connection.execute(statement)
        yield connection
        connection.commit()
    finally:
        connection.close()


def project_holdings(rows, report_day, revision, now):
    """Project the latest durable position at or before the given instant."""
    fields = (
        "code",
        "market",
        "product",
        "currency",
        "quantity",
        "average_entry",
        "unrealized_pnl",
    )
    latest = {}
    for row in rows:
        body = json.loads(row["body"])
        at = instant(body["as_of"])
        if at <= now and (
            row["identity"] not in latest
            or at >= instant(latest[row["identity"]]["as_of"])
        ):
            latest[row["identity"]] = body
    values = list(latest.values())
    return {
        "schema": "trend-v3-paper-holdings.v1",
        "date": report_day,
        "report_version": revision,
        "verified_flat": bool(values)
        and all(row.get("quantity") == "0" for row in values),
        "positions": [
            {field: row.get(field) for field in fields}
            for row in values
            if row.get("quantity") != "0"
        ],
    }


def project_verified_holdings(rows, report_day, revision, now):
    """Project only independently verified latest positions at or before now."""
    fields = (
        "code",
        "market",
        "product",
        "currency",
        "quantity",
        "average_entry",
        "unrealized_pnl",
    )
    latest = {}
    for row in rows:
        at = instant(row["as_of"])
        if at is None:
            raise ValueError("position observation time is unverified")
        if at > now:
            continue
        key = row["identity"]
        previous = latest.get(key)
        if previous is not None and at < previous[0]:
            continue
        body = strict_json(row["body"])
        if not isinstance(body, dict) or instant(body.get("as_of")) != at:
            raise ValueError("position observation identity is unverified")
        if previous is not None and at == previous[0] and previous[1] != body:
            body = None
        latest[key] = (at, body)
    positions = []
    all_verified_zero = bool(latest)
    has_verified_zero = False
    for _, body in latest.values():
        if body is None:
            all_verified_zero = False
            continue
        qty = decimal(body.get("quantity"))
        source = body.get("source")
        if source == "manual":
            verified = (
                body.get("market") == "CRYPTO"
                and body.get("product") == "crypto"
                and text(body.get("source_session"))
                and text(body.get("source_event"))
                and qty is not None
                and qty >= 0
            )
        elif source is None:
            if "attribution_verified" in body:
                verified = body.get("attribution_verified") is True and qty is not None
            else:
                verified = qty is not None and (
                    qty == 0 or decimal(body.get("unrealized_pnl")) is not None
                )
        else:
            verified = False
        if not verified:
            all_verified_zero = False
            continue
        if qty == 0:
            has_verified_zero = True
            continue
        all_verified_zero = False
        positions.append({field: body.get(field) for field in fields})
    return (
        {
            "schema": "trend-v3-paper-holdings.v1",
            "date": report_day,
            "report_version": revision,
            "verified_flat": all_verified_zero,
            "positions": positions,
        },
        has_verified_zero,
    )


def retained_holdings(root, report_day, revision, cutoff, *, verified_only=True):
    """Read the verified position observations as of the report cutoff."""
    path = root / "reports/_evidence/.paper-entry/state.sqlite3"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    require_private_dir(path.parent)
    if (
        path.resolve() != path or not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1 or info.st_uid != os.geteuid() or info.st_mode & 0o077
    ):
        raise PermissionError("paper state must be owned by the caller and private")
    connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)
    with closing(connection) as db:
        db.row_factory = sqlite3.Row
        if db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='position_history'"
        ).fetchone() is None:
            return None
        if verified_only:
            holdings, _ = project_verified_holdings(
                db.execute("SELECT identity, as_of, body FROM position_history"),
                report_day, revision, cutoff,
            )
            return holdings
        return project_holdings(
            db.execute("SELECT * FROM position_history"), report_day, revision, cutoff
        )


def exit_receipt(store, token, now):
    """Earliest published attempts and later reconciliations retain event time."""
    if store.execute(
        "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='exit_receipts'"
    ).fetchone() is None:
        return None
    found = None
    for row in store.execute(
        "SELECT at, body FROM exit_receipts WHERE token=? ORDER BY rowid", (token,)
    ):
        at = instant(row["at"])
        if at <= now and (found is None or found[0] <= at):
            found = (at, json.loads(row["body"]))
    return found[1] if found else None


def save_exit_receipt(store, token, now):
    store.execute(EXIT_RECEIPTS)
    current = dict(store.execute(
        "SELECT state, order_id, quantity, filled, filled_notional, reason "
        "FROM attempts WHERE token=?", (token,)
    ).fetchone())
    if exit_receipt(store, token, now) != current:
        store.execute(
            "INSERT OR IGNORE INTO exit_receipts VALUES (?, ?, ?)",
            (token, now.isoformat(), json.dumps(current, sort_keys=True)),
        )
