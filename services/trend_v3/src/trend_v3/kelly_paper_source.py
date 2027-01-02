"""Read the frozen report and the canonical paper store without broker I/O."""

import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .paper_authority import latest_report, read_json, require_private_dir, strict_json
from .paper_broker import valid_frozen_account
from .paper_entry import (
    PaperEntry,
    approval_deadline,
    carried_attempt_plan_ids,
    fingerprint,
    late_deadline,
    late_trade_date,
    line_quantity,
    same_opening_approval_line,
)
from .paper_evidence import (
    board_seat_verified,
    board_verified,
    day,
    decimal,
    identity,
    instant,
    paper_report_projection,
    product_for,
    quantity_decimal,
    quantity_value,
    target,
    text,
)
from .paper_exit import EXIT_ACTIONS
from .paper_facts import crypto_query_code, verify_membership
from .paper_risk import decimal_difference
from .paper_store import (
    ATTEMPT_BASIS,
    DANGER_AUTHORIZATIONS,
    EXIT_RECEIPTS,
    SCHEMA,
    execution_line,
)

_BASIS_TABLE = " ".join(ATTEMPT_BASIS.replace(" IF NOT EXISTS", "").split())
_DISPATCH_SCHEMA = frozenset(
    " ".join(statement.replace(" IF NOT EXISTS", "").split()) for statement in SCHEMA
) - {_BASIS_TABLE}
_CURRENT_SCHEMA = _DISPATCH_SCHEMA | {
    " ".join(EXIT_RECEIPTS.replace(" IF NOT EXISTS", "").split())
}
_HOLDINGS_SCHEMA = frozenset(
    statement
    for statement in _DISPATCH_SCHEMA
    if statement.split()[2] != "attempt_dispatches"
)
# The execution store before feab08de. Holdings added these tables without
# migrating any of the original execution tables.
_LEGACY_SCHEMA = frozenset(
    statement
    for statement in _HOLDINGS_SCHEMA
    if statement.split()[2]
    in {
        "plans",
        "current_plan",
        "replies",
        "approvals",
        "decisions",
        "attempts",
        "retries",
    }
)


_DANGER_TABLE = " ".join(DANGER_AUTHORIZATIONS.replace(" IF NOT EXISTS", "").split())


def has_position_history(schema):
    schema = schema - {_DANGER_TABLE}
    return schema in (_CURRENT_SCHEMA, _DISPATCH_SCHEMA, _HOLDINGS_SCHEMA)


@dataclass(frozen=True)
class FrozenReport:
    projection: dict
    selection: dict
    info: dict

    @property
    def digest(self):
        return sha256(
            (self.info["projection_sha256"] + self.info["selection_sha256"]).encode()
        ).hexdigest()

    @property
    def ref(self):
        return f"{self.info['report_date']}/{self.info['revision']}/{self.digest}"

    def matches(self, plan):
        return (
            plan["date"] == self.info["report_date"]
            and plan["report_version"] == self.info["revision"]
            and plan["revision"] == int(self.info["revision"][1:])
            and plan["report_hash"] == self.digest
        )


def frozen_report(root, date, revision, release):
    return FrozenReport(
        *latest_report(
            root.resolve(strict=True),
            date,
            release,
            frozen_revision=revision,
            source_only=True,
        )
    )


def _private_database(path):
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
        or info.st_nlink != 1
    ):
        raise ValueError("expected a private execution database")


@dataclass(frozen=True)
class ExecutionSnapshot:
    plans: dict
    attempts: list
    approvals: dict
    retries: dict
    replies: list
    orders: dict
    dispatches: dict
    exits: dict | None = None
    execution_terms: dict | None = None


@contextmanager
def read_execution(path: Path):
    path = path.absolute()
    require_private_dir(path.parent)
    _private_database(path)
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            _private_database(path.with_name(path.name + suffix))
        except FileNotFoundError:
            pass
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        schemas = {
            " ".join(row[0].split())
            for row in db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL")
        }
        if _BASIS_TABLE in schemas:
            schemas.remove(_BASIS_TABLE)
            if (
                schemas - {_DANGER_TABLE} not in (_CURRENT_SCHEMA, _DISPATCH_SCHEMA)
                and db.execute("SELECT 1 FROM attempt_basis LIMIT 1").fetchone()
            ):
                raise ValueError("proportional execution basis lacks dispatch schema")
        if schemas not in (
            _CURRENT_SCHEMA, _DISPATCH_SCHEMA, _HOLDINGS_SCHEMA, _LEGACY_SCHEMA,
            _CURRENT_SCHEMA | {_DANGER_TABLE}, _DISPATCH_SCHEMA | {_DANGER_TABLE},
        ):
            raise ValueError("expected the canonical paper execution schema")
        yield db, schemas


def execution_snapshot(path: Path, report: FrozenReport, *, root=None, tokens=()):
    with read_execution(path) as (db, schemas):
        snapshot = report_execution(db, schemas, report)
        if root is None or not tokens:
            return snapshot
        from dataclasses import replace

        return replace(
            snapshot, exits=held_exit_attempts(db, schemas, root, report, tokens),
        )


def _execution_attempt(row):
    return dict(row) | {
        "quantity": quantity_value(row["quantity"]),
        "filled": quantity_value(row["filled"]) if row["filled"] is not None else None,
    }


def report_execution(db, schemas, report):
    plans = {}
    for row in db.execute(
        "SELECT * FROM plans WHERE report_day = ?", (report.info["report_date"],)
    ):
        body = strict_json(row["body"])
        if (
            body["id"] != row["id"]
            or body["date"] != row["report_day"]
            or (
                fingerprint(
                    {
                        k: v
                        for k, v in body.items()
                        if k not in {"id", "content_hash"}
                    }
                )
                != body["content_hash"]
            )
        ):
            raise ValueError("invalid paper plan identity")
        if report.matches(body):
            plans[row["id"]] = body | {"created": row["created"]}
    attempts = []
    orders = {}
    order_plans = plans.copy()
    execution_terms = {}
    for row in db.execute("SELECT * FROM attempts"):
        if row["plan"] in plans:
            attempts.append(_execution_attempt(row))
        if row["order_id"] or row["plan"] in plans:
            if row["plan"] not in order_plans:
                (body,) = db.execute(
                    "SELECT body FROM plans WHERE id=?", (row["plan"],)
                ).fetchone()
                order_plans[row["plan"]] = strict_json(body)
            plan = order_plans[row["plan"]]
            [line] = [item for item in plan["lines"] if item["item"] == row["item"]]
            terms = execution_line(db, plan, line, row)
            if terms is None:
                continue
            if "approved_fraction" in line and row["plan"] in plans:
                execution_terms[row["token"]] = terms
            if row["order_id"]:
                key = (terms[1]["account_identity"], row["order_id"])
                orders.setdefault(key, []).append(row["token"])
    approvals = {
        (row["plan"], row["item"]): dict(row) | {
            "quantity": quantity_value(row["quantity"]),
        }
        for row in db.execute("SELECT * FROM approvals")
        if row["plan"] in plans
    }
    retries = {
        row["token"]: dict(row) | {"quantity": quantity_value(row["quantity"])}
        for row in db.execute("SELECT * FROM retries")
    }
    replies = [
        (row["plan"], row["event_id"], strict_json(row["body"]))
        for row in db.execute("SELECT * FROM replies")
        if row["plan"] in plans
    ]
    dispatches = (
        {
            row["token"]: dict(row)
            for row in db.execute("SELECT * FROM attempt_dispatches")
        }
        if schemas - {_DANGER_TABLE} in (_CURRENT_SCHEMA, _DISPATCH_SCHEMA)
        else {}
    )
    return ExecutionSnapshot(
        plans, attempts, approvals, retries, replies, orders, dispatches,
        execution_terms=execution_terms,
    )


def held_exit_attempts(db, schemas, root, opening, tokens, *, crypto_history=None):
    """Follow only independently authorized exits pointing back to this opening."""
    from .paper_exit import (
        EXIT_ACTIONS,
        danger_authorization,
        discipline_for_release,
        matches_frozen_exit,
        retained_exits,
        verified_crypto_flat_at,
    )

    results = {}
    evidence = root / "reports/_evidence"
    query = """SELECT attempts.*, plans.body FROM attempts
               JOIN plans ON plans.id=attempts.plan
               WHERE attempts.state IN ('active', 'filled', 'cancelled')
                 AND order_id IS NOT NULL"""
    if crypto_history is None:
        rows = db.execute(query)
    else:
        placeholders = ",".join("?" for _ in tokens)
        rows = db.execute(
            f"{query} AND attempts.token IN ({placeholders})", tuple(tokens)
        )
    checked = {}
    for row in rows:
        if row["token"] not in tokens:
            continue
        plan = strict_json(row["body"])
        (line,) = [item for item in plan["lines"] if item["item"] == row["item"]]
        if (
            line.get("action") not in EXIT_ACTIONS
            or line["origin"]["report"] != opening.ref
        ):
            continue
        date, revision = plan["date"], plan["report_version"]
        if (date, revision) not in checked:
            directory = evidence / date / revision
            info = read_json(directory / "report-verification.json")
            report = frozen_report(root, date, revision, info["source"]["commit"])
            applicable = retained_exits(
                report.projection, report.selection, report.info, directory,
                execution=(db, schemas),
            )
            checked[date, revision] = (
                report, report_execution(db, schemas, report), applicable
            )
        report, snapshot, applicable = checked[date, revision]
        authorization = (
            db.execute(
                "SELECT body, submitted_at FROM danger_authorizations WHERE token=?",
                (row["token"],),
            ).fetchone()
            if _DANGER_TABLE in schemas else None
        )
        if authorization is None:
            attempt, bound, scope, earliest = authorized_attempt(row["token"], snapshot)
        else:
            stored = strict_json(authorization["body"])
            at = instant(stored.get("authorized_at"))
            earliest = instant(authorization["submitted_at"])
            expected = [
                proof for frozen in applicable
                if (proof := danger_authorization(
                    plan, line, frozen, report.info, stored.get("launch")
                )) is not None
            ]
            if (
                len(expected) != 1
                or at is None
                or earliest is None
                or not isinstance(stored.get("launch"), str)
                or len(stored["launch"]) != 32
                or instant(snapshot.plans[plan["id"]]["created"]) > at
                or at < instant(report.info["cutoff"])
                or not late_trade_date(line, at)
                or not at <= earliest < late_deadline(line, at)
                or stored != expected[0] | {"authorized_at": at.isoformat()}
                or row["number"] != 1
                or (quantity := quantity_decimal(row["quantity"])) is None
                or quantity != quantity_decimal(line["quantity"])
                or row["economic_key"] != PaperEntry.economic_key(line)
                or row["token"] != "TV3" + fingerprint([row["economic_key"], 1])[:25]
                or row["token"] in snapshot.dispatches
                or snapshot.orders[(line["account_identity"], row["order_id"])]
                != [row["token"]]
            ):
                raise ValueError("official danger authorization is unverified")
            attempt, bound = _execution_attempt(row), line
            scope = plan["account_scope"][line["account"]]
        if (
            bound != line
            or scope != line["origin"]["account_scope"]
            or line["origin"]["discipline"]
            != discipline_for_release(opening.info["source"]["commit"])
            or not any(matches_frozen_exit(row, line) for row in applicable)
        ):
            raise ValueError("exit report, rule or authorization does not match")
        flat_at = None
        if (
            has_position_history(schemas)
            and line.get("product") == "crypto"
            and line.get("exit_kind") == "full-close"
            and attempt["state"] == "filled"
        ):
            flat_at = verified_crypto_flat_at(
                db,
                line,
                row["token"],
                quantity_decimal(attempt["filled"]),
                earliest=earliest,
                history=crypto_history.get(line["position_key"], ())
                if crypto_history is not None else None,
            )
        elif (
            has_position_history(schemas) and line.get("product") != "crypto"
            and line.get("exit_kind") != "trim-third"
        ):
            origin = line["origin"]
            earlier_fills = origin["open_fills"] | origin.get("prior_exits", {})
            values = []
            for position in db.execute(
                "SELECT body FROM position_history WHERE identity=?",
                (line["position_key"],),
            ):
                body = strict_json(position["body"])
                watermarks = body["flat_attempts"]
                at = instant(body["as_of"])
                if (
                    at is not None and at >= earliest and body["quantity"] == "0"
                    and body.get("attribution_verified") is True
                    and quantity_decimal(watermarks.get(row["token"]))
                    == quantity_decimal(line["quantity"])
                    and all(
                        quantity_decimal(watermarks.get(token))
                        == quantity_decimal(fill["quantity"])
                        for token, fill in earlier_fills.items()
                    )
                ):
                    values.append(at)
            flat_at = min(values, default=None)
        results[row["token"]] = (attempt, line, scope, earliest, flat_at, report.ref)
    return results


def opening_group(report, line):
    projection = paper_report_projection(
        report.projection, report.selection, report.info
    )
    collection = projection["collection"]
    evidence = collection["evidence"]
    report_day = day(projection["date"])
    if not board_verified(projection, collection, evidence, report_day):
        raise ValueError("board attribution is unverified")
    market = line["market"]
    expected = target(collection, market, report_day)
    if expected is None or expected.isoformat() != line["signal_date"]:
        raise ValueError("opening source date is unverified")
    direction = line["direction"]
    matches = []
    for index, group in enumerate(projection.get(direction, [])):
        for asset in group.get("direct", []):
            if identity(asset.get("instrument_id")) != line["instrument_id"]:
                continue
            prefix = f"/{direction}/{index}"
            kind = asset["instrument_type"]
            currencies = (
                (None, "USD", "USDT") if line["product"] == "crypto"
                else (None, line["currency"])
            )
            if (
                not board_seat_verified(projection, evidence, direction, index)
                or asset.get("market") != market
                or product_for(kind, market) != line["product"]
                or asset.get("currency") not in currencies
                or not all(
                    asset.get(flag) is True
                    for flag in (
                        "direct_verified",
                        "platform_match_verified",
                        "watch_eligible",
                    )
                )
                or asset.get("lookup")
            ):
                raise ValueError("opening membership is unverified")
            verify_membership(projection, asset, group, prefix)
            code = asset["code"]
            if line["product"] == "future":
                matches_code = line["economic_instrument"] == code.upper()
            elif line["product"] == "crypto":
                _, base = crypto_query_code(code, asset.get("currency"))
                matches_code = line["code"] == f"CC.{base}USDT"
            else:
                prefix = (
                    market
                    if market != "CN"
                    else ("SH" if code.startswith("6") else "SZ")
                )
                matches_code = line["code"] == f"{prefix}.{code}"
            if not matches_code:
                raise ValueError("opening instrument does not match")
            selection = [
                row
                for row in report.selection["instruments"]
                if identity(row.get("id")) == line["instrument_id"]
                and row.get("code") == code
                and row.get("group") == group["name"]
                and row.get("relationship") == "直属"
                and row.get("selected_new_position") is True
                and row.get("state") == "已触发"
                and row.get("actual_data_days", [row.get("data_day")])
                == [expected.isoformat()]
            ]
            if len(selection) != 1:
                raise ValueError("opening selection is unverified")
            matches.append(group["name"])
    if len(matches) != 1:
        raise ValueError("opening group is missing or ambiguous")
    return matches[0]


def authorized_attempt(token, snapshot):
    matching = [row for row in snapshot.attempts if row["token"] == token]
    if len(matching) != 1:
        raise ValueError("order lacks a matching official attempt")
    (attempt,) = matching
    plan = snapshot.plans[attempt["plan"]]
    (line,) = [row for row in plan["lines"] if row["item"] == attempt["item"]]
    if (
        line.get("product") == "crypto" and line.get("action") in EXIT_ACTIONS
        and line.get("report_version") is not None
        and line["report_version"] != plan["report_version"]
    ):
        raise ValueError("crypto exit report revision is unverified")
    economic_key = PaperEntry.economic_key(line)
    number = attempt["number"]
    if (
        type(number) is not int
        or number <= 0
        or attempt["token"] != "TV3" + fingerprint([economic_key, number])[:25]
        or economic_key != attempt["economic_key"]
        or attempt["state"] not in {"active", "filled", "cancelled"}
    ):
        raise ValueError("official attempt is unverified or declined")
    if "approved_fraction" in line:
        return proportional_authorization(snapshot, plan, line, attempt)
    opens, closes = instant(line["opens_at"]), instant(line["closes_at"])
    approval = snapshot.approvals[(plan["id"], line["item"])]
    dispatch = snapshot.dispatches.get(token)
    late = number == 1 and dispatch is not None and dispatch["mode"] == "late"
    approval_plans = {plan["id"]: plan}
    if number == 1:
        inherited = plan.get("opening_approval_plans", {}).get(line["item"])
        source = snapshot.plans.get(inherited)
        if (
            dispatch is not None and dispatch["mode"] == "opening"
            and same_opening_approval_line(plan, line, source)
            and (earlier := snapshot.approvals.get((inherited, line["item"])))
            is not None
            and earlier["quantity"] == approval["quantity"]
            and instant(earlier["at"]) == instant(approval["at"])
        ):
            approval_plans[inherited] = source
        proof, upper = approval, opens
        lower = min(instant(p["created"]) for p in approval_plans.values())
        earliest = opens
        if late:
            at, sent = instant(proof["at"]), instant(dispatch["submitted_at"])
            if not (
                at is not None
                and sent is not None
                and late_trade_date(line, at)
                and at <= sent < late_deadline(line, at)
            ):
                raise ValueError("late submission time is unverified")
            lower, upper, earliest = opens, late_deadline(line, at), sent
        elif dispatch is not None and dispatch["mode"] != "opening":
            raise ValueError("opening dispatch mode is unverified")
    else:
        approval_plans.update({
            source_id: snapshot.plans[source_id]
            for source_id in carried_attempt_plan_ids(plan, line, snapshot.plans.get)
        })
        (previous,) = [
            row
            for row in snapshot.attempts
            if row["plan"] in approval_plans
            and row["economic_key"] == economic_key
            and row["number"] == number - 1
            and row["item"] == attempt["item"]
        ]
        proof, lower, upper = snapshot.retries[previous["token"]], opens, closes
        earliest = instant(proof["at"])
        previous_quantity = quantity_decimal(previous["quantity"])
        previous_filled = quantity_decimal(previous["filled"])
        if (
            previous["state"] not in {"cancelled", "rejected"}
            or not previous["reconciled"]
            or instant(previous["reconciled"]) >= instant(proof["at"])
            or previous_quantity is None
            or previous_filled is None
            or decimal_difference(previous_quantity, previous_filled)
            != quantity_decimal(proof["quantity"])
            or dispatch is not None
            and dispatch["mode"] != "retry"
        ):
            raise ValueError("retry proof does not match the earlier attempt")
    decision = "approve" if number == 1 else "retry"
    at = instant(proof["at"])
    approved = quantity_decimal(proof["quantity"])
    planned = quantity_decimal(line["quantity"])
    if not (
        at is not None
        and lower <= at < upper
        and approved is not None
        and planned is not None
        and 0 < approved <= planned
        and approved == quantity_decimal(attempt["quantity"])
        and any(
            key in approval_plans
            and event_id == reply.get("event_id")
            and reply.get("plan") == key
            and reply.get("owner") == plan["owner"]
            and reply.get("session") == plan["session"]
            and reply.get("report_version") == plan["report_version"]
            and reply.get("source") == "user_reply"
            and text(reply.get("author"))
            and reply.get("decision") == decision
            and (not late or reply.get("late_timing_disclosed") is True)
            and instant(reply.get("at")) == at
            and (
                instant(approval_plans[key]["created"])
                <= instant(reply.get("delivered_at")) <= at
            )
            and (number == 1 or event_id == proof["event_id"])
            and (dispatch is None or event_id == dispatch["event_id"])
            and any(
                selected.get("item") == line["item"]
                and line_quantity(line, selected.get("quantity")) == approved
                and selected.get("open") == line["opens_at"]
                and (number == 1 or selected.get("after_attempt") == previous["token"])
                for selected in reply["items"]
            )
            for key, event_id, reply in snapshot.replies
        )
    ):
        raise ValueError("official authorization is unverified")
    scope = plan["account_scope"][line["account"]]
    if (
        scope["identity"] != line["account_identity"]
        or not attempt["order_id"]
        or snapshot.orders[(scope["identity"], attempt["order_id"])] != [token]
        or (
            line["product"] == "future"
            and decimal(scope["multipliers"].get(line["code"]))
            != decimal(line["multiplier"])
        )
    ):
        raise ValueError("official account is unverified")
    return attempt, line, scope, earliest


def proportional_authorization(snapshot, plan, line, attempt):
    token = attempt["token"]
    terms = (snapshot.execution_terms or {}).get(token)
    if terms is None or attempt["number"] != 1:
        raise ValueError("proportional execution basis is unverified")
    execution_plan, sized = terms
    plan_id, item = plan["id"], line["item"]
    dispatch = snapshot.dispatches.get(token)
    approval = snapshot.approvals.get((plan_id, item))
    if dispatch is None or approval is None:
        raise ValueError("proportional dispatch or approval is missing")
    at, sent = instant(approval["at"]), instant(dispatch["submitted_at"])
    opens = instant(line["opens_at"])
    mode = dispatch["mode"]
    amount = quantity_decimal(approval["quantity"])
    if (
        amount is None or amount <= 0
        or amount != quantity_decimal(sized["quantity"])
        or amount != quantity_decimal(attempt["quantity"])
        or line["approved_fraction"] != sized["approved_fraction"]
        or at is None or sent is None or not at <= sent < approval_deadline(line, at)
        or opens is None or mode not in {"opening", "late"}
        or (mode == "opening" and at >= opens)
        or (mode == "late" and sent < opens)
    ):
        raise ValueError("proportional quantity or submission time is unverified")
    [reply] = [
        body for key, event_id, body in snapshot.replies
        if key == plan_id and event_id == dispatch["event_id"]
    ]
    [selected] = reply["items"]
    delivered = instant(reply.get("delivered_at"))
    expires = instant(reply.get("expires_at"))
    if (
        reply.get("event_id") != dispatch["event_id"] or reply.get("plan") != plan_id
        or reply.get("approval_item") != item or reply.get("decision") != "approve"
        or reply.get("owner") != plan["owner"]
        or reply.get("session") != plan["session"]
        or reply.get("report_version") != plan["report_version"]
        or reply.get("source") != "user_reply" or not text(reply.get("author"))
        or reply.get("interactive_immediate") is not True
        or type(reply.get("round")) is not int or reply["round"] < 0
        or instant(reply.get("at")) != at
        or delivered is None or expires is None
        or not instant(plan["created"]) <= delivered <= at < expires
        or selected.get("item") != item or selected.get("open") != line["opens_at"]
        or selected.get("approved_fraction") != line["approved_fraction"]
        or line_quantity(sized, selected.get("quantity")) != amount
    ):
        raise ValueError("proportional approval event is unverified")
    scope = execution_plan["account_scope"][sized["account"]]
    if (
        not valid_frozen_account(execution_plan, sized)
        or scope["category"] != "securities" or not attempt["order_id"]
        or snapshot.orders.get((scope["identity"], attempt["order_id"])) != [token]
    ):
        raise ValueError("proportional account is unverified")
    return attempt, sized, scope, sent


def report_catalog(report):
    projection = report.projection
    collection = projection["collection"]
    parent = collection["parent_board"]
    rows = parent["groups"]
    observed = instant(parent.get("observed_at"))
    cutoff = instant(projection.get("cutoff"))
    report_day = day(projection["date"])
    board_day = day(projection.get("board_date"))
    if not (
        report_day is not None
        and board_day is not None
        and board_day <= report_day
        and text(projection.get("board_version"))
        and parent.get("complete") is True
        and parent.get("state") == "verified"
        and text(parent.get("source"))
        and isinstance(rows, list)
        and rows
        and type(parent.get("row_count")) is int
        and parent["row_count"] == len(rows)
        and parent.get("data_date") == projection["board_date"]
        and parent.get("version") == projection["board_version"]
        and observed is not None
        and cutoff is not None
        and observed <= cutoff
    ):
        raise ValueError("complete frozen class list is unverified")
    groups = [row["name"] for row in rows]
    if (
        len(set(groups)) != len(groups)
        or not all(text(name) for name in groups)
        or any(
            (strength := decimal(row.get("strength"))) is None
            or not 0 <= strength <= 100
            for row in rows
        )
    ):
        raise ValueError("invalid frozen class list")
    day_ = projection["date"]
    return {
        "fabricated": False,
        "context": "模拟盘",
        "date": day_,
        "version": report.info["revision"],
        "board_date": projection["board_date"],
        "board_version": projection["board_version"],
        "source_sha256": report.info["report_sha256"],
        "groups": groups,
        "group_labels": {name: name for name in groups},
        "reports": {report.ref: day_[:7]},
        "fixed_scope": {
            "environment": "SIMULATE",
            "rule": report.ref,
            "period": day_[:7],
        },
    }
