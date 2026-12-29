"""Private durable paper plans, replies, and submission attempts."""

import fcntl
import json
import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from datetime import date
from hashlib import sha256
from pathlib import Path

from .paper_authority import require_private_dir, strict_json
from .paper_evidence import decimal, instant, quantity_decimal, quantity_value, text

EXIT_RECEIPTS = """CREATE TABLE IF NOT EXISTS exit_receipts (
    token TEXT NOT NULL REFERENCES attempts(token),
    at TEXT NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY (token, at, body)
)"""

DANGER_AUTHORIZATIONS = """CREATE TABLE IF NOT EXISTS danger_authorizations (
    token TEXT PRIMARY KEY REFERENCES attempts(token) ON DELETE CASCADE,
    body TEXT NOT NULL, submitted_at TEXT
)"""

ATTEMPT_BASIS = """CREATE TABLE IF NOT EXISTS attempt_basis (
    token TEXT PRIMARY KEY REFERENCES attempts(token) ON DELETE CASCADE,
    account_scope TEXT NOT NULL, approved_fraction TEXT NOT NULL,
    lot INTEGER NOT NULL, multiplier TEXT NOT NULL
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
        quantity TEXT NOT NULL, at TEXT NOT NULL,
        PRIMARY KEY (plan, item)
    )""",
    """CREATE TABLE IF NOT EXISTS decisions (
        plan TEXT NOT NULL REFERENCES plans(id), item TEXT NOT NULL,
        state TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY (plan, item)
    )""",
    """CREATE TABLE IF NOT EXISTS attempts (
        token TEXT PRIMARY KEY, economic_key TEXT NOT NULL,
        plan TEXT NOT NULL REFERENCES plans(id),
        item TEXT NOT NULL, quantity TEXT NOT NULL, number INTEGER NOT NULL,
        state TEXT NOT NULL, order_id TEXT, filled TEXT, filled_notional TEXT,
        reason TEXT, reconciled TEXT,
        UNIQUE (economic_key, number)
    )""",
    """CREATE TABLE IF NOT EXISTS retries (
        token TEXT PRIMARY KEY REFERENCES attempts(token),
        event_id TEXT NOT NULL REFERENCES replies(event_id),
        quantity TEXT NOT NULL, at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS attempt_dispatches (
        token TEXT PRIMARY KEY REFERENCES attempts(token) ON DELETE CASCADE,
        mode TEXT NOT NULL CHECK(mode IN ('opening', 'late', 'retry')),
        event_id TEXT NOT NULL REFERENCES replies(event_id),
        submitted_at TEXT,
        reference_price TEXT NOT NULL
    )""",
    ATTEMPT_BASIS,
)


def execution_line(store, plan, line, attempt):
    """Resolve immutable approval terms against one committed execution."""
    if "approved_fraction" not in line:
        return plan, line
    if attempt is None or attempt["item"] != line["item"]:
        return None
    basis = store.execute(
        """SELECT b.*, d.reference_price FROM attempt_basis b
           JOIN attempt_dispatches d ON d.token=b.token WHERE b.token=?""",
        (attempt["token"],),
    ).fetchone()
    if basis is None or basis["approved_fraction"] != line["approved_fraction"]:
        return None
    scope = strict_json(basis["account_scope"])
    amount = quantity_decimal(attempt["quantity"])
    price = decimal(basis["reference_price"])
    lot = basis["lot"]
    if (
        not isinstance(scope, dict) or len(scope) != 1
        or type(lot) is not int or lot <= 0
        or amount is None or amount <= 0 or price is None or price <= 0
        or amount % lot != 0 or decimal(basis["multiplier"]) != 1
    ):
        return None
    (alias, account), = scope.items()
    if (
        not text(alias) or not isinstance(account, dict)
        or not text(account.get("identity"))
    ):
        return None
    return plan | {"account_scope": scope}, line | {
        "account": alias, "account_identity": account["identity"],
        "lot": lot, "multiplier": basis["multiplier"],
        "quantity": quantity_value(amount),
        "reference_price": basis["reference_price"],
    }


def approval_round(store, plan_id, item):
    return store.execute(
        """SELECT COUNT(*) FROM replies WHERE plan=?
           AND json_extract(body, '$.approval_item')=?""", (plan_id, item),
    ).fetchone()[0]


def has_danger_authorizations(store):
    return store.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='danger_authorizations'"
    ).fetchone() is not None


@contextmanager
def day_owner_lock(root, report_day, *, exclusive=False):
    """Keep scheduled paper writes and tab ownership transfers mutually exclusive."""
    if date.fromisoformat(report_day).isoformat() != report_day:
        raise ValueError("invalid report date")
    directory = root / "reports/_evidence/.paper-entry"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    require_private_dir(directory)
    path = directory / f"day-owner-{report_day}.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or info.st_nlink != 1 or info.st_mode & 0o077
        ):
            raise PermissionError("daily owner lock must be owned and private")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB if exclusive else fcntl.LOCK_SH)
        current = path.lstat()
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise PermissionError("daily owner lock identity changed")
        yield
    finally:
        os.close(fd)



@contextmanager
def readonly_store(path, *, snapshot=True):
    try:
        info = path.lstat()
    except FileNotFoundError:
        yield None
        return
    require_private_dir(path.parent)
    if (
        path.resolve() != path or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
        or info.st_uid != os.geteuid() or info.st_mode & 0o077
    ):
        raise PermissionError("paper state must be owned by the caller and private")
    database = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)
    try:
        if snapshot:
            database.execute("BEGIN")
        yield database
    finally:
        database.close()


def orphaned_paper_record(store, tables, report_day):
    if "current_plan" in tables:
        missing = (
            "AND NOT EXISTS (SELECT 1 FROM plans WHERE plans.id = current_plan.id "
            "AND plans.report_day = current_plan.report_day)"
            if "plans" in tables else ""
        )
        if store.execute(
            f"SELECT 1 FROM current_plan WHERE report_day = ? {missing} LIMIT 1",
            (report_day,),
        ).fetchone():
            return "corrupt_paper_plan"
    for table, column, parent, target in (
        ("attempts", "plan", "plans", "id"),
        ("approvals", "plan", "plans", "id"),
        ("replies", "plan", "plans", "id"),
        ("decisions", "plan", "plans", "id"),
        ("danger_authorizations", "token", "attempts", "token"),
        ("retries", "token", "attempts", "token"),
        ("attempt_dispatches", "token", "attempts", "token"),
    ):
        if table not in tables:
            continue
        missing = (
            f"WHERE NOT EXISTS (SELECT 1 FROM {parent} "
            f"WHERE {parent}.{target} = {table}.{column})"
            if parent in tables else ""
        )
        if store.execute(f"SELECT 1 FROM {table} {missing} LIMIT 1").fetchone():
            return "dangling_paper_execution_record"
    return None


def day_replacement_blocker(source, report_day):
    """Reject replacement when any saved plan for the day has trading state."""
    from .paper_entry import plan_identity_matches

    if isinstance(source, Path):
        with readonly_store(source) as database:
            return day_replacement_blocker(database, report_day) if database else None
    tables = {
        row[0] for row in source.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )
    }
    if blocker := orphaned_paper_record(source, tables, report_day):
        return blocker
    if "plans" not in tables:
        return None
    actionable = False
    for plan_id, raw in source.execute(
        "SELECT id, body FROM plans WHERE report_day = ?", (report_day,),
    ):
        try:
            plan = strict_json(raw)
            if (
                not isinstance(plan, dict)
                or not plan_identity_matches(plan, plan_id, report_day)
                or not isinstance(plan.get("lines"), list)
            ):
                return "corrupt_paper_plan"
        except (TypeError, ValueError):
            return "corrupt_paper_plan"
        actionable = actionable or bool(plan["lines"])
    if actionable:
        return "actionable_paper_plan_exists"

    for table, reason in (
        ("danger_authorizations", "danger_authorizations_exist"),
        ("retries", "paper_dispatches_exist"),
        ("attempt_dispatches", "paper_dispatches_exist"),
        ("attempts", "paper_attempts_exist"),
        ("approvals", "paper_approvals_exist"),
        ("replies", "paper_replies_exist"),
        ("decisions", "paper_decisions_exist"),
    ):
        if table not in tables:
            continue
        if table in ("danger_authorizations", "retries", "attempt_dispatches"):
            if "attempts" not in tables:
                continue
            relation = f"{table} JOIN attempts ON {table}.token = attempts.token"
            plan_ref = "attempts.plan"
        else:
            relation = table
            plan_ref = f"{table}.plan"
        if source.execute(
            f"SELECT 1 FROM {relation} JOIN plans ON {plan_ref} = plans.id "
            "WHERE plans.report_day = ? LIMIT 1", (report_day,),
        ).fetchone():
            return reason
    return None


def prior_owner_matches(scope, plan):
    return any(
        tab == plan["owner"] and session in (None, plan["session"])
        for tab, session in scope.get("prior_owners", ())
    )


def handoff_plan_conflict(path, scope):
    """Detect a current plan whose slot cannot safely pass to this tab."""
    from .paper_entry import plan_identity_matches

    with readonly_store(path) as database:
        if database is None or database.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='current_plan'"
        ).fetchone() is None:
            return None
        row = database.execute(
            "SELECT current_plan.id, plans.body FROM current_plan "
            "LEFT JOIN plans ON plans.id = current_plan.id "
            "WHERE current_plan.report_day = ?", (scope["date"],),
        ).fetchone()
        if row is None:
            return None
        try:
            plan = strict_json(row[1])
            if not isinstance(plan, dict) or not plan_identity_matches(
                plan, row[0], scope["date"],
            ):
                return "corrupt_paper_plan"
            if (plan["owner"], plan["session"]) == (scope["owner"], scope["id"]):
                return None
            if prior_owner_matches(scope, plan):
                return day_replacement_blocker(database, scope["date"])
        except (KeyError, TypeError, ValueError):
            return "corrupt_paper_plan"
        return "plan_owner_conflict"


def handoff_plan(path, scope, verification):
    """Read the currently saved plan only when the owner and evidence still match."""
    plan, created, _ = handoff_plan_snapshot(path, scope, verification)
    return plan, created


def handoff_plan_snapshot(path, scope, verification):
    """Read the matching handoff and the current slot ID in one snapshot."""
    with readonly_store(path) as database:
        if database is None:
            return None, None, None
        row = database.execute(
            "SELECT body, created, current_plan.id FROM plans "
            "JOIN current_plan ON plans.id = current_plan.id "
            "WHERE current_plan.report_day = ?", (scope["date"],),
        ).fetchone()
    if row is None:
        return None, None, None
    plan = strict_json(row[0])
    digest = sha256(
        (verification["projection_sha256"] + verification["selection_sha256"]).encode()
    ).hexdigest()
    if (
        plan["id"] != row[2]
        or plan["date"] != scope["date"] or plan["owner"] != scope["owner"]
        or plan["session"] != scope["id"] or plan["report_hash"] != digest
        or plan["report_version"] != verification["revision"]
    ):
        return None, None, row[2]
    return plan, instant(row[1]), row[2]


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
    """Return verified holdings and whether any observations existed by now."""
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
        bool(latest),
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
    current["quantity"] = quantity_value(current["quantity"])
    if current["filled"] is not None:
        current["filled"] = quantity_value(current["filled"])
    if exit_receipt(store, token, now) != current:
        store.execute(
            "INSERT OR IGNORE INTO exit_receipts VALUES (?, ?, ?)",
            (token, now.isoformat(), json.dumps(current, sort_keys=True)),
        )
