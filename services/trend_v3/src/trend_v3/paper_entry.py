"""Human-approved first paper entries from the Trend V3 daily report."""

import hashlib
import json
from contextlib import nullcontext
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from sqlite3 import Row
from zoneinfo import ZoneInfo

from .paper_broker import (
    attempt_route_reader,
    broker_deadline,
    invoke_order_preparation,
    restore_target_scope,
    scoped_snapshot,
    valid_frozen_account,
)
from .paper_evidence import (
    INTEGER_PRODUCTS,
    QUOTE_RETRY_REASONS,
    TAIPEI,
    candidate_gap,
    candidates,
    day,
    decimal,
    format_quantity,
    instant,
    is_integer_step,
    quantity_decimal,
    quantity_value,
    step_size_for,
    text,
)
from .paper_evidence import report_window_start as feishu_approval_start
from .paper_exit import (
    EXIT_ACTIONS,
    TRIM_BELOW_MINIMUM,
    discipline_for_release,
    normalize_exit_rows,
    placed_exit_codes,
    plan_exit_line,
    public_exits,
    same_round_available,
    verified_crypto_flat_at,
)
from .paper_futu import (
    FUTU_REASON_PATTERNS,
    BrokerUnavailable,
    MissedOpening,
    OrderPreflightRejected,
)
from .paper_hk_inverse import order_product as hk_inverse_order
from .paper_hk_inverse import window_end as hk_inverse_window_end
from .paper_public import PAPER_REASONS, WAVE_REASON
from .paper_risk import (
    EXPOSURE_CODE,
    EXPOSURE_DETAILS,
    Portfolio,
    PortfolioUnknown,
    decimal_difference,
    decimal_product,
    decimal_sum,
    existing_reservations,
    is_step_multiple,
    step_count,
    unit_notional,
)
from .paper_store import (
    DANGER_AUTHORIZATIONS,
    day_replacement_blocker,
    execution_line,
    exit_receipt,
    has_danger_authorizations,
    prior_owner_matches,
    project_holdings,
    project_verified_holdings,
    readonly_store,
    save_exit_receipt,
    transaction,
)

OPEN_WAKE_SLACK = timedelta(seconds=2)
OPEN_DISPATCH_SLACK = timedelta(seconds=30)
LATE_DISPATCH_SLACK = timedelta(seconds=30)
CRYPTO_DISPATCH_SLACK = timedelta(seconds=120)
RETRY_EXPIRY = timedelta(minutes=1)
RETRYABLE = {"rejected", "cancelled"}


class DangerAuthorizationExpired(Exception):
    """The original handoff changed before scheduled dispatch."""


FIRST_NOT_SUBMITTED = {
    "open_dispatch_deadline",
    "late_dispatch_deadline",
    "late_not_authorized",
    "plan_superseded",
    "report_revised_or_unverified",
}


def encode(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        allow_nan=False,
    )


def fingerprint(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def _planning_edition(report, facts):
    return facts.get("report_revision"), (
        facts.get("daily_evidence_hash") or fingerprint([report, facts])
    )


def canonical_reply(reply):
    return {
        **reply,
        "items": [
            {**item, "quantity": quantity_value(item["quantity"])}
            for item in reply["items"]
        ],
    }


def line_quantity(line, value):
    """Validate a quantity at an operator or broker boundary."""
    if is_integer_step(line) and type(value) is not int:
        return None
    return quantity_decimal(value)


def broker_quantity(line, value):
    """Convert an exact stored amount to the routed broker's numeric type."""
    amount = quantity_decimal(value)
    if amount is None or amount <= 0:
        raise ValueError("quantity unverified")
    if is_integer_step(line):
        if amount != amount.to_integral_value():
            raise ValueError("integer quantity unverified")
        return int(amount)
    return amount


def remaining_quantity(quantity, filled):
    if filled is None:
        return None
    remaining = decimal_difference(quantity, filled)
    # A difference can be smaller than the minimum supported input quantity.
    if remaining == remaining.to_integral_value():
        return int(remaining)
    return format_quantity(remaining)


def plan_identity_matches(plan, plan_id, report_day):
    return (
        isinstance(plan_id, str)
        and bool(plan_id)
        and plan.get("id") == plan_id
        and plan.get("date") == report_day
        and plan.get("content_hash") == fingerprint({
            key: value for key, value in plan.items()
            if key not in {"id", "content_hash"}
        })
    )


def same_opening_approval_line(plan, line, source):
    """Bind inherited authority to the same frozen edition, owner and terms."""
    return (
        source is not None
        and all(
            plan[key] == source[key]
            for key in ("date", "owner", "session", "revision",
                        "report_version", "report_hash")
        )
        and plan.get("account_scope", {}).get(line.get("account"))
        == source.get("account_scope", {}).get(line.get("account"))
        and any(
            {key: value for key, value in prior.items() if key != "observation_paths"}
            == {key: value for key, value in line.items() if key != "observation_paths"}
            for prior in source["lines"]
            if prior["item"] == line["item"]
        )
    )


def carried_attempt_plan_ids(plan, line, load_plan):
    return {
        source_id
        for source_id in plan.get("carried_attempt_plans", {}).get(line["item"], ())
        if same_opening_approval_line(plan, line, load_plan(source_id))
    }


def late_trade_date(line, at):
    if hk_inverse_order(line):
        return hk_inverse_window_end(line, at) is not None
    if line["product"] == "crypto":
        return (
            instant(line["opens_at"]) <= at < instant(line["closes_at"])
            and at.astimezone(ZoneInfo(line["timezone"])).date().isoformat()
            == line["session_date"]
        )
    return (
        line["product"] in {"stock", "etf", "future"}
        and at >= instant(line["opens_at"])
        and (line.get("action") not in EXIT_ACTIONS or at < instant(line["closes_at"]))
        and at.astimezone(ZoneInfo(line["timezone"])).date().isoformat()
        == line["session_date"]
    )


def _within_planning_session(line, at):
    if hk_inverse_order(line):
        return hk_inverse_window_end(line, at, planning=True) is not None
    return late_trade_date(line, at)


def late_deadline(line, at):
    zone = ZoneInfo(line["timezone"])
    tomorrow = at.astimezone(zone).date() + timedelta(days=1)
    deadline = min(at + timedelta(minutes=10), datetime.combine(tomorrow, time(), zone))
    if hk_inverse_order(line):
        return min(deadline, hk_inverse_window_end(line, at) or at)
    if line.get("action") in EXIT_ACTIONS or line["product"] == "crypto":
        deadline = min(deadline, instant(line["closes_at"]))
    return deadline


def card_line_key(line):
    if line.get("action") in EXIT_ACTIONS:
        kind = line.get("exit_kind")
        if line.get("product") != "crypto" and kind == "trim-third":
            return [
                line["position_key"], line["origin"]["attempt"],
                kind, line["signal_date"],
            ]
        return [
            line["position_key"], line["origin"]["attempt"],
            kind if line.get("product") == "crypto" and kind else line["action"],
        ]
    return [line["economic_instrument"], line["direction"], line["session_date"]]


def approval_deadline(line, at):
    if at >= instant(line["opens_at"]):
        return min(late_deadline(line, at), instant(line["closes_at"]))
    return min(at + timedelta(minutes=10), instant(line["closes_at"]))


def _average_entry_matches(average, broker_average, line):
    if broker_average == average:
        return True
    if line.get("product") == "crypto" and line.get("contract_type") == "PERPETUAL":
        return abs(average - broker_average) <= max(
            Decimal("1e-8"), abs(average) * Decimal("1e-8")
        )
    return False


def size_with_exchange_limits(row, quantity, step):
    if "max_qty" in row:
        maximum = quantity_decimal(row["max_qty"])
        if maximum is None or maximum < 0:
            return 0, "account_or_size_unverified"
        if maximum > 0:
            maximum_steps = Decimal(step_count(maximum, step))
            quantity = min(quantity, decimal_product(maximum_steps, step))
    if "min_qty" in row:
        minimum = quantity_decimal(row["min_qty"])
        if minimum is None or minimum <= 0:
            return 0, "account_or_size_unverified"
        if quantity < minimum:
            return 0, "order_below_minimum_size"
    if "min_notional" in row:
        minimum = decimal(row["min_notional"])
        if minimum is None or minimum < 0:
            return 0, "account_or_size_unverified"
        if minimum > 0:
            notional = decimal_product(unit_notional(row), Decimal(quantity))
            if "mark_price" in row:
                mark = decimal(row["mark_price"])
                if mark is None or mark <= 0:
                    return 0, "account_or_size_unverified"
                mark_unit = decimal_product(mark, Decimal(row["multiplier"]))
                notional = min(notional, decimal_product(mark_unit, Decimal(quantity)))
            if notional < minimum:
                return 0, "order_below_minimum_notional"
    return quantity, None


def observation_status(related, lines, skipped, manual):
    by_path = {
        path: {"state": "blocked", "reason": row["reason"]}
        for row in skipped
        for path in row.get("observation_paths", ())
    }
    for row in manual:
        for path in row["observation_paths"]:
            by_path[path] = {
                "state": "manual", "reason": "、".join(row["missing"]) or row["state"],
                "task_id": row["task_id"],
            }
    for number, row in enumerate(lines, 1):
        for path in row.get("observation_paths", ()):
            by_path[path] = {
                "state": "awaiting_approval", "item": row["item"], "number": number,
            }
    rows = []
    for path, entry in related.items():
        observation = entry["observation"]
        status = by_path[path]
        row = {"code": observation["code"], "market": observation["market"]} | status
        if status.get("reason") == "observation_unverified":
            row["missing_fields"] = observation["missing_fields"]
        rows.append(row)
    return rows + [
        {"state": "blocked", "reason": row["reason"]}
        for row in skipped if not row.get("observation_paths")
    ]


class PaperEntry:
    def __init__(
        self,
        database,
        broker,
        session,
        *,
        verify_reply=None,
        feishu_reply=False,
        clock=None,
        check_plan=None,
        check_opening_lines=None,
        allow_wave=None,
    ):
        if broker.environment != "SIMULATE":
            raise ValueError("paper entry requires a simulation broker")
        self.database = Path(database)
        self.broker = broker
        self.session = session
        self.verify_reply = verify_reply
        self.feishu_reply = feishu_reply
        self.clock = clock
        self.check_plan = check_plan
        self.check_opening_lines = check_opening_lines
        self.allow_wave = allow_wave
        self.late_authorizations = set()

    def plan(self, report, facts, *, now, was_delivered=None, expand_wave=False):
        if expand_wave:
            return self.expand_plan(
                lambda _: (report, facts), now=now, was_delivered=was_delivered,
            )
        with transaction(self.database) as store:
            plan, commitments = self._prepare_plan(
                store, report, facts, now, was_delivered, expand_wave=False,
            )
            if commitments is None:
                return plan
            self._save_plan(store, plan, commitments, now)
        self._freeze_plan_positions(plan, now)
        return plan

    def expand_plan(
        self, lookup, *, now, was_delivered=None, edition=None, commit_guard=None,
        expansion_needed=None, expand_wave=True,
    ):
        """Prepare outside the writer lock and commit against the checked ledger."""
        target_edition = edition

        def matching_saved_plan(store):
            target = target_edition[0] if target_edition is not None else None
            saved, inherited = self._planning_base(store, target_revision=target)
            if saved is not None and not inherited and (
                saved["revision"], saved["report_hash"]
            ) == target_edition:
                return saved
            return None

        if not self.database.exists():
            with transaction(self.database):
                pass
        # Autocommit reads leave SQLite's writer available during broker calls.
        # A second connection checks the observed data version with the writer held.
        with readonly_store(self.database, snapshot=False) as observed:
            observed.row_factory = Row
            for _ in range(2):
                (version,) = observed.execute("PRAGMA data_version").fetchone()
                now = max(now, self.clock()) if self.clock else now
                target = target_edition[0] if target_edition is not None else None
                previous, inherited = self._planning_base(
                    observed, target_revision=target,
                )
                if (
                    expand_wave and not inherited and previous is not None
                    and edition is not None
                ):
                    prior_version = (previous["revision"], previous["report_hash"])
                    if prior_version != edition:
                        return None
                    if self._wave_commitments(observed, previous, now) is None:
                        return previous
                if (
                    previous is not None and not inherited and expansion_needed
                    and not expansion_needed(previous)
                ):
                    return previous
                try:
                    report, facts = lookup(now)
                    if expand_wave and edition is None:
                        target_edition = _planning_edition(report, facts)
                    plan, commitments = self._prepare_plan(
                        observed, report, facts, now, was_delivered,
                        expand_wave=expand_wave,
                    )
                except ValueError:
                    if observed.execute("PRAGMA data_version").fetchone()[0] != version:
                        continue
                    raise
                verified = self.check_plan is None or self.check_plan(plan)
                commit_now = max(now, self.clock()) if self.clock else now
                guard = (
                    commit_guard(commit_now, plan)
                    if commit_guard else nullcontext(True)
                )
                with guard as valid:
                    if not valid or not verified:
                        return matching_saved_plan(observed)
                    with transaction(self.database) as store:
                        current, inherited = self._planning_base(
                            store, target_revision=plan["revision"],
                        )
                        if self.clock:
                            commit_now = max(commit_now, self.clock())
                        if any(
                            now < instant(line["closes_at"]) <= commit_now
                            for line in plan["lines"]
                            if line.get("action") not in EXIT_ACTIONS
                        ):
                            continue
                        expanding = (
                            expand_wave and not inherited and current is not None
                            and current["revision"] == facts.get("report_revision")
                            and current["report_hash"] == plan["report_hash"]
                        )
                        if expanding:
                            if expansion_needed and not expansion_needed(current):
                                return current
                            live = self._wave_commitments(store, current, commit_now)
                            if live is None:
                                return current
                            if commitments is not None and live[1] != commitments[1]:
                                continue
                        (live_version,) = observed.execute(
                            "PRAGMA data_version"
                        ).fetchone()
                        if live_version != version:
                            continue
                        if commitments is None:
                            return plan
                        self._save_plan(store, plan, commitments, commit_now)
                break
            else:
                return matching_saved_plan(observed)
        self._freeze_plan_positions(plan, commit_now)
        return plan

    def wave_dispatch_pending(self, plan, now):
        with readonly_store(self.database) as store:
            if store is None:
                return False
            store.row_factory = Row
            current, _ = self.current(store, plan["id"])
            return (
                current is not None
                and self._wave_commitments(store, current, now) is None
            )

    def _planning_base(self, store, *, target_revision=None):
        if self.session.get("service_identity_cutover") and target_revision is not None:
            report_day = self.session["date"]
            row = store.execute(
                "SELECT plans.id, plans.body FROM current_plan "
                "JOIN plans ON current_plan.id = plans.id "
                "WHERE current_plan.report_day = ?",
                (report_day,),
            ).fetchone()
            if row is not None:
                plan = json.loads(row["body"])
                if not plan_identity_matches(plan, row["id"], report_day):
                    raise ValueError("current paper plan identity is unverified")
                if plan["revision"] is not None and target_revision > plan["revision"]:
                    return plan, True
        inherited = self.supersedable_prior_plan(store)
        return (inherited[0], True) if inherited else (self.latest_plan(store), False)

    def _prepare_plan(self, store, report, facts, now, was_delivered, *, expand_wave):
        rows, skipped = candidates(report, facts)
        skipped.extend(facts.get("wave_withheld", ()))
        held_exits = normalize_exit_rows(facts.get("held_exits"))
        if report.get("date") != self.session["date"]:
            raise ValueError("report date must match the current scheduled report")
        report_day = day(report["date"])
        taipei_day = now.astimezone(TAIPEI).date()
        same_taipei_day = taipei_day == report_day
        scheduled = self.session["kind"] == "scheduled"
        previous_close = (
            scheduled and facts.get("previous_close_planning") is True
            and taipei_day + timedelta(days=1) == report_day
        )

        def within_planning_window(line):
            return (
                (same_taipei_day or previous_close) and now < instant(line["opens_at"])
            ) or (scheduled and _within_planning_session(line, now))

        eligible = []
        planned_before_close = set()
        if any(now >= instant(row["closes_at"]) for row in rows):
            planned_before_close = {
                tuple(card_line_key(line))
                for body, created in store.execute(
                    "SELECT body, created FROM plans WHERE report_day=?",
                    (report["date"],),
                )
                for line in json.loads(body)["lines"]
                if line.get("action") not in EXIT_ACTIONS
                and instant(created) < instant(line["closes_at"])
            }
        for row in rows:
            if now >= instant(row["closes_at"]):
                reason = (
                    "missed_open" if tuple(card_line_key(row)) in planned_before_close
                    else "planned_after_close"
                )
                skipped.append(candidate_gap(row, reason))
            elif within_planning_window(row):
                eligible.append(row)
            else:
                skipped.append(candidate_gap(row, "missed_open"))
        revision, report_hash = _planning_edition(report, facts)
        previous, inherited = self._planning_base(store, target_revision=revision)
        expanding = (
            expand_wave and previous is not None and not inherited
            and previous["revision"] == revision
            and previous["report_hash"] == report_hash
        )
        if previous is not None:
            self.check_revision(previous, revision, report_hash)
            if (
                not expanding and previous["report_hash"] == report_hash
                and previous["lines"]
            ):
                still_open_to_confirmation = scheduled and any(
                    _within_planning_session(line, now) for line in previous["lines"]
                )
                _, created = self.stored_plan(store, previous["id"])
                if still_open_to_confirmation or previous_close or (
                    same_taipei_day
                    and was_delivered is not None
                    and was_delivered(previous, created)
                ):
                    return previous, None
        exit_only = not same_taipei_day and not previous_close and not eligible
        evening_exit = (
            report_day is not None
            and feishu_approval_start(report_day) <= now and taipei_day < report_day
        )
        if exit_only and not (
            scheduled and held_exits and report_day is not None
            and (evening_exit or taipei_day == report_day + timedelta(days=1))
        ):
            raise ValueError("report date must match the current scheduled report")
        commitments = self._wave_commitments(
            store, previous, now
        ) if expanding else ({}, {}, [])
        if commitments is None:
            return previous, None
        approvals, decisions, preserved = commitments
        if expanding:
            # Keep unchanged opening quantities and receipts when another class joins.
            seen = {line["item"] for line in preserved}
            still_eligible = {self.economic_key(row) for row in eligible}
            quote_gaps = {
                path for row in skipped if row["reason"] in QUOTE_RETRY_REASONS
                for path in row.get("observation_paths", ())
            }
            retained_paths = set()
            for line in previous["lines"]:
                if line.get("action") in EXIT_ACTIONS or line["item"] in seen:
                    continue
                paths = set(line.get("observation_paths", ()))
                if self.economic_key(line) in still_eligible:
                    preserved.append(dict(line))
                elif (
                    paths and paths <= quote_gaps and within_planning_window(line)
                    and self.check_opening_lines is not None
                    and self.check_opening_lines(previous, (line,))
                ):
                    preserved.append(dict(line))
                    retained_paths.update(paths)
            skipped = [
                row for row in skipped if not (
                    row["reason"] in QUOTE_RETRY_REASONS
                    and row.get("observation_paths")
                    and set(row["observation_paths"]) <= retained_paths
                )
            ]
        saved_openings = {
            self.economic_key(line): line
            for line in preserved if line.get("action") not in EXIT_ACTIONS
        }
        if saved_openings:
            new_openings = []
            for row in eligible:
                if (line := saved_openings.get(self.economic_key(row))) is None:
                    new_openings.append(row)
                elif paths := row.get("observation_paths"):
                    line["observation_paths"] = sorted(
                        set(line.get("observation_paths", ())).union(paths)
                    )
            eligible = new_openings
        reservations = self._carried_opening_reservations(
            store, previous, saved_openings.values(), approvals, decisions, now
        )
        lines = self.size_candidates(
            store, eligible, skipped, now, reservations=reservations
        )
        lines.extend(saved_openings.values())
        content = {
            "date": report.get("date"),
            "report_version": facts.get("report_version"),
            "revision": revision,
            "report_hash": report_hash,
            "lines": lines,
            "skipped": skipped,
            "owner": self.session["owner"],
            "session": self.session["id"],
            "display_reason_version": 1,
        }
        if "daily_bridge_routes" in facts:
            content["manual"] = self.manual_candidates(facts["daily_bridge_routes"])
            content["report_context"] = facts["report_context"]
            content["observations"] = observation_status(
                facts["daily_bridge_routes"], lines, skipped, content["manual"]
            )
        saved_exit_lines = [
            line for line in preserved if line.get("action") in EXIT_ACTIONS
        ]
        saved_positions = {
            (line["code"], line["position_key"]) for line in saved_exit_lines
        }
        if held_exits or saved_positions:
            exits = []
            for row in held_exits:
                if (row["code"], row.get("position")) in saved_positions:
                    continue
                if row["state"] == "due":
                    line, skip_reason = plan_exit_line(
                        self.broker, row, report["date"], now,
                        report_version=facts.get("report_version"),
                    )
                    if (
                        exit_only and line is not None
                        and not (
                            evening_exit and now < instant(line["opens_at"])
                            or late_trade_date(line, now)
                        )
                    ):
                        line = None
                    if skip_reason == TRIM_BELOW_MINIMUM:
                        row = row | {"state": "skipped", "reason": skip_reason}
                        skipped.append({"code": row["code"], "reason": skip_reason})
                    elif (
                        line is not None
                        and line.get("exit_kind") == "trim-third"
                        and (previous_trim := self.attempt(store, line)) is not None
                        and previous_trim["state"] != "skipped"
                    ):
                        row = row | {"state": "clear"}
                    elif line is not None and same_round_available(store, line):
                        lines.append(line)
                        if (
                            row.get("product") == "crypto"
                            or line.get("exit_kind") == "trim-third"
                        ):
                            row = row | {"order_quantity": line["quantity"]}
                    else:
                        row = row | {"state": "pending"}
                exits.append(row)
            saved_exits = [
                row for row in (previous or {}).get("held_exits", ())
                if (row["code"], row.get("position")) in saved_positions
            ]
            content["held_exits"] = [
                *public_exits(exits, include_position=True), *saved_exits,
            ]
            content["report_context"] = facts["report_context"]
        lines.extend(saved_exit_lines)
        if exit_only and not lines:
            raise ValueError("report date must match the current scheduled report")
        bound_lines = [line for line in lines if "approved_fraction" not in line]
        scope = getattr(self.broker, "account_scope", dict)() if bound_lines else {}
        content["account_scope"] = {
            line["account"]: scope[line["account"]]
            for line in bound_lines if line["account"] in scope
        }
        if preserved:
            frozen_scope = previous.get("account_scope", {})
            for alias in {line["account"] for line in preserved if "account" in line}:
                if (
                    alias in content["account_scope"]
                    and content["account_scope"][alias] != frozen_scope.get(alias)
                ):
                    raise BrokerUnavailable(
                        "paper account scope changed during expansion"
                    )
                if alias in frozen_scope:
                    content["account_scope"][alias] = frozen_scope[alias]
            carried_plans = {}
            for line in saved_openings.values():
                if (attempt := self.attempt(store, line)) is None:
                    continue
                sources = self._attempt_plan_ids(store, previous, line)
                if (
                    attempt["plan"] in sources
                    and same_opening_approval_line(content, line, previous)
                ):
                    carried_plans[line["item"]] = sorted(sources)
            if carried_plans:
                content["carried_attempt_plans"] = carried_plans
            approval_sources = {}
            for line in preserved:
                approval = approvals.get(line["item"])
                if (
                    approval is not None
                    and quantity_decimal(approval["quantity"]) > 0
                    and instant(approval["at"]) < instant(line["opens_at"])
                    and (proof := self.opening_event(
                        store, previous, line, approval["at"]
                    )) is not None
                ):
                    approval_sources[line["item"]] = proof[1]
            if approval_sources:
                content["opening_approval_plans"] = approval_sources
        content_hash = fingerprint(content)
        if previous and previous["content_hash"] == content_hash:
            return previous, None
        plan = {
            "id": fingerprint([content_hash, previous["id"] if previous else None]),
            "content_hash": content_hash,
            **content,
        }
        newer_revision = (
            scheduled and previous is not None and previous["revision"] is not None
            and revision is not None and previous["revision"] < revision
        )
        refusal_lines = lines if newer_revision else []
        if scheduled and expanding and revision is not None:
            prior_keys = {tuple(card_line_key(line)) for line in previous["lines"]}
            refusal_lines = [
                line for line in lines if tuple(card_line_key(line)) not in prior_keys
                and line["item"] not in approvals and line["item"] not in decisions
            ]
        return plan, (approvals, decisions, preserved, refusal_lines)

    def _save_plan(self, store, plan, commitments, now):
        store.execute(
            "INSERT OR IGNORE INTO plans VALUES (?, ?, ?, ?)",
            (plan["id"], plan["date"], encode(plan), now.isoformat()),
        )
        approvals, decisions, preserved, refusal_lines = commitments
        if preserved:
            self._copy_wave_commitments(
                store, plan["id"], preserved, approvals, decisions
            )
        if refusal_lines:
            self._carry_refusals(store, plan, refusal_lines)
        store.execute(
            "INSERT OR REPLACE INTO current_plan VALUES (?, ?)",
            (plan["date"], plan["id"]),
        )

    def _freeze_plan_positions(self, plan, now):
        lines = [line for line in plan["lines"] if "approved_fraction" not in line]
        if not lines:
            return
        if attempt_route_reader(self.broker) is not None:
            active_routes = {
                self.frozen_route_key(plan, line) for line in lines
            } - {None}
            self.freeze_positions(now, routes=active_routes)
        else:
            self.freeze_positions(now)

    def _wave_commitments(self, store, previous, now):
        """Preserve settled commitments and defer an opening with dispatch due."""
        plan_id = previous["id"]
        approvals = self.approvals(store, plan_id)
        decisions = {
            row["item"]: row
            for row in store.execute("SELECT * FROM decisions WHERE plan=?", (plan_id,))
        }
        preserved = []
        for line in previous["lines"]:
            item = line["item"]
            approval = approvals.get(item)
            attempt = self.attempt(store, line)
            if approval is None and item not in decisions and attempt is None:
                continue
            preserved.append(dict(line))
            if attempt is not None and (
                attempt["plan"] == plan_id and self._reserved_dispatch_pending(
                    store, line, attempt, approval, now,
                )
                or self.authorized_retry(store, previous, line, attempt, now, True)
                is not None
            ):
                return None
            if (
                item in decisions or approval is None
                or (quantity_decimal(approval["quantity"]) or 0) <= 0
            ):
                continue
            opens, approved_at = instant(line["opens_at"]), instant(approval["at"])
            if approved_at is None:
                continue
            if approved_at < opens:
                if attempt is not None:
                    continue
                if now < opens:
                    continue
                if now <= opens + OPEN_WAKE_SLACK:
                    return None
                reason = "missed_open"
            else:
                if attempt is not None and not self.first_not_submitted(attempt):
                    continue
                if now < late_deadline(line, approved_at):
                    if (
                        late_trade_date(line, approved_at)
                        and late_trade_date(line, now)
                    ):
                        return None
                    continue
                reason = "late_dispatch_deadline"
            decisions[item] = {"state": "skipped", "reason": reason}
        return approvals, decisions, preserved

    def _reserved_dispatch_pending(self, store, line, attempt, approval, now):
        if (attempt["state"], attempt["reason"]) != (
            "unknown", "awaiting_broker_receipt",
        ):
            return False
        expires = instant(self.session.get("expires_at"))
        if expires is not None and now >= expires:
            return False
        token = attempt["token"]
        dispatch = store.execute(
            "SELECT mode, event_id, submitted_at FROM attempt_dispatches WHERE token=?",
            (token,),
        ).fetchone()
        if dispatch is None:
            if not has_danger_authorizations(store):
                return False
            danger = store.execute(
                "SELECT body, submitted_at FROM danger_authorizations WHERE token=?",
                (token,),
            ).fetchone()
            if danger is None or danger["submitted_at"] is not None:
                return False
            authorized_at = instant(json.loads(danger["body"]).get("authorized_at"))
            return (
                authorized_at is not None
                and late_trade_date(line, now)
                and now < late_deadline(line, authorized_at)
            )
        if dispatch["submitted_at"] is not None:
            return False
        closes = instant(line["closes_at"])
        if dispatch["mode"] == "opening":
            return now < min(instant(line["opens_at"]) + OPEN_DISPATCH_SLACK, closes)
        if dispatch["mode"] == "retry":
            retry = store.execute(
                "SELECT at FROM retries WHERE event_id=?", (dispatch["event_id"],),
            ).fetchone()
            retry_at = instant(retry["at"]) if retry else None
            return retry_at is not None and now < min(retry_at + RETRY_EXPIRY, closes)
        reply = store.execute(
            "SELECT body FROM replies WHERE event_id=?", (dispatch["event_id"],),
        ).fetchone()
        reply_at = instant(json.loads(reply["body"]).get("at")) if reply else None
        if reply_at is None and approval is not None:
            reply_at = instant(approval["at"])
        return (
            reply_at is not None
            and late_trade_date(line, now)
            and now < late_deadline(line, reply_at)
        )

    def _carried_opening_reservations(
        self, store, plan, lines, approvals, decisions, now
    ):
        reservations = []
        for line in lines:
            if "approved_fraction" in line:
                continue
            item = line["item"]
            if item in decisions or now >= instant(line["closes_at"]):
                continue
            approval = approvals.get(item)
            attempt = self.attempt(store, line)
            if attempt is None or self.first_not_submitted(attempt):
                approved_at = instant(approval["at"]) if approval else None
                if approved_at is None:
                    if attempt is None:
                        reservations.append((line, quantity_decimal(line["quantity"])))
                    continue
                opens = instant(line["opens_at"])
                if approved_at < opens:
                    if (
                        attempt is not None or now > opens + OPEN_WAKE_SLACK
                        or now >= opens + OPEN_DISPATCH_SLACK
                    ):
                        continue
                elif not (
                    late_trade_date(line, approved_at) and late_trade_date(line, now)
                    and now < late_deadline(line, approved_at)
                ):
                    continue
                quantity = quantity_decimal(approval["quantity"])
            else:
                retry = self.authorized_retry(store, plan, line, attempt, now, True)
                quantity = quantity_decimal(retry["quantity"]) if retry else None
            if quantity is not None and quantity > 0:
                reservations.append((line, quantity))
        return reservations

    @staticmethod
    def _carry_refusals(store, plan, lines):
        targets = {tuple(card_line_key(line)): line["item"] for line in lines}
        refusals, decisions = {}, {}
        for row in store.execute(
            """SELECT p.body, a.item, a.quantity, a.at, d.state, d.reason
               FROM approvals a JOIN plans p ON p.id = a.plan
               LEFT JOIN decisions d ON d.plan = a.plan AND d.item = a.item
               WHERE p.report_day = ? AND p.id != ?
               ORDER BY a.at DESC, p.rowid DESC""",
            (plan["date"], plan["id"]),
        ):
            old = json.loads(row["body"])
            if old["revision"] is None or old["revision"] >= plan["revision"]:
                continue
            for line in old["lines"]:
                if line["item"] != row["item"]:
                    continue
                target = targets.pop(tuple(card_line_key(line)), None)
                if (
                    target is not None and quantity_decimal(row["quantity"]) == 0
                    and row["reason"] != "ray_withdrawn"
                ):
                    refusals[target] = row
                    if row["reason"] is not None:
                        decisions[target] = row
                break
        PaperEntry._copy_wave_commitments(
            store, plan["id"], lines, refusals, decisions,
        )

    @staticmethod
    def _copy_wave_commitments(store, plan_id, lines, approvals, decisions):
        items = {line["item"] for line in lines}
        store.executemany(
            "INSERT OR IGNORE INTO approvals (plan, item, quantity, at) "
            "VALUES (?, ?, ?, ?)",
            (
                (plan_id, item, row["quantity"], row["at"])
                for item, row in approvals.items() if item in items
            ),
        )
        store.executemany(
            "INSERT OR IGNORE INTO decisions (plan, item, state, reason) "
            "VALUES (?, ?, ?, ?)",
            (
                (plan_id, item, row["state"], row["reason"])
                for item, row in decisions.items() if item in items
            ),
        )

    def manual_candidates(self, preflight):
        candidates = {}
        for path, entry in preflight.items():
            if "manual" not in entry:
                continue
            row, asset = entry["manual"], entry["asset"]
            pair = row["code"].replace("/", "-")
            task = {
                **row,
                "code": pair,
                "instrument_id": asset["instrument_id"],
                "observation_paths": [path],
            }
            if pair not in candidates:
                candidates[pair] = task
            elif candidates[pair]["instrument_id"] == task["instrument_id"]:
                candidates[pair]["observation_paths"].append(path)
            else:
                candidates[pair]["state"] = "identity_conflict"
        return [
            row
            | {
                "task_id": fingerprint(
                    [self.session["date"], self.session["owner"], pair]
                )[:24]
            }
            for pair, row in sorted(candidates.items())
            if row["state"] != "identity_conflict"
        ]

    @staticmethod
    def check_revision(previous, revision, report_hash):
        if previous["revision"] is None:
            return
        if type(revision) is not int or revision < previous["revision"]:
            raise ValueError("an older report cannot replace the current paper plan")
        if revision == previous["revision"] and previous["report_hash"] != report_hash:
            raise ValueError("changed evidence requires a new report revision")

    def latest_plan(self, store):
        row = store.execute(
            "SELECT id FROM current_plan WHERE report_day = ?",
            (self.session["date"],),
        ).fetchone()
        if row is None:
            return None
        plan, _ = self.current(store, row["id"])
        if plan is None:
            raise ValueError(
                "this report date already has a different scheduled owner or session"
            )
        return plan

    def supersedable_prior_plan(self, store):
        prior_owners = self.session.get("prior_owners")
        if self.session.get("kind") != "scheduled" or not prior_owners:
            return None
        day = self.session["date"]
        row = store.execute(
            "SELECT plans.id, plans.body, plans.created FROM current_plan "
            "JOIN plans ON current_plan.id = plans.id "
            "WHERE current_plan.report_day = ?",
            (day,),
        ).fetchone()
        if row is None or day_replacement_blocker(store, day) is not None:
            return None
        plan = json.loads(row["body"])
        if (
            not plan_identity_matches(plan, row["id"], day)
            or (plan["owner"], plan["session"])
            == (self.session["owner"], self.session["id"])
            or not prior_owner_matches(self.session, plan)
        ):
            return None
        return plan, instant(row["created"])

    def size_candidates(self, store, rows, skipped, now, *, reservations=()):
        proportional = [
            row | {"item": fingerprint(row)[:24]}
            for row in rows if "approved_fraction" in row
        ]
        rows = [row for row in rows if "approved_fraction" not in row]
        if not rows:
            return proportional
        accounts = {row["account"] for row in rows} | {
            line["account"] for line, _ in reservations
        }
        try:
            closed = placed_exit_codes(store, self.session["date"])
            if hasattr(self.broker, "snapshot_for"):
                portfolios, gaps = self.route_portfolios(store, accounts, now)
            else:
                portfolio = self.portfolio(store, now)
                portfolios = dict.fromkeys(accounts, portfolio)
                gaps = {}
        except PortfolioUnknown as error:
            skipped.extend(candidate_gap(row, str(error)) for row in rows)
            return proportional

        for line, quantity in reservations:
            if (portfolio := portfolios.get(line["account"])) is not None:
                try:
                    portfolio.reserve(line, quantity)
                except PortfolioUnknown as error:
                    gaps.update(dict.fromkeys(portfolio.accounts, str(error)))

        lines = []
        for row in rows:
            if reason := gaps.get(row["account"]):
                skipped.append(candidate_gap(row, reason))
                continue
            portfolio = portfolios[row["account"]]
            if row["code"] in closed:
                skipped.append(candidate_gap(row, "exit_same_session"))
                continue
            row["account_identity"] = portfolio.accounts.get(row["account"], {}).get(
                "identity"
            )
            quantity, reason = portfolio.quantity(row)
            if quantity:
                try:
                    capacity = self.broker.capacity(row)
                except (OSError, RuntimeError):
                    capacity = None
                step = step_size_for(row)
                capacity = line_quantity(row, capacity)
                if capacity is None or capacity < step:
                    reason = (
                        "short_capacity_unverified"
                        if row["direction"] == "short"
                        else "market_capacity_unverified"
                    )
                    quantity = 0
                else:
                    capacity_steps = Decimal(step_count(capacity, step))
                    quantity = min(quantity, decimal_product(capacity_steps, step))
                    quantity, reason = size_with_exchange_limits(row, quantity, step)
            if not quantity:
                skipped.append(candidate_gap(row, reason))
                continue
            notional = decimal_product(unit_notional(row), Decimal(quantity))
            lines.append(
                {
                    **row,
                    "item": fingerprint(row)[:24],
                    "quantity": quantity_value(quantity),
                    "notional": (
                        str(notional) if is_integer_step(row) else format(notional, "f")
                    ),
                }
            )
            portfolio.reserve(row, quantity)
        return proportional + lines

    def route_portfolios(self, store, required, now):
        try:
            known = set(self.broker.account_scope())
            groups = self.broker.route_groups(known)
        except (OSError, RuntimeError) as error:
            raise PortfolioUnknown("paper_account_unavailable") from error
        portfolios = {}
        gaps = dict.fromkeys(required - known, "account_or_size_unverified")
        for route, aliases in groups.items():
            if aliases.isdisjoint(required):
                continue
            try:
                accounts = self.broker.snapshot_for(aliases)
                portfolio = self.portfolio(store, now, accounts, route=route)
            except (OSError, RuntimeError):
                gaps.update(dict.fromkeys(aliases, "paper_account_unavailable"))
            except PortfolioUnknown as error:
                gaps.update(dict.fromkeys(aliases, str(error)))
            else:
                portfolios.update(dict.fromkeys(aliases, portfolio))
        return portfolios, gaps

    def account_snapshot(self):
        try:
            return self.broker.snapshot()
        except (OSError, RuntimeError) as error:
            raise PortfolioUnknown("paper_account_unavailable") from error

    def portfolio(self, store, now, accounts=None, *, route=None, target_identity=None):
        result = Portfolio(self.account_snapshot() if accounts is None else accounts)
        name_for_attempt = attempt_route_reader(self.broker)
        if route is None or name_for_attempt is None:
            existing_reservations(store, result, now)
        else:
            def belongs_to_other_route(plan, line):
                if target_identity is None and line["account"] in result.accounts:
                    return False
                name = name_for_attempt(plan, line)
                if target_identity is not None:
                    return (
                        name is not None and line["account_identity"] != target_identity
                    )
                return name not in (None, route)

            existing_reservations(
                store, result, now, ignore_attempt=belongs_to_other_route,
            )
        return result

    def frozen_route_key(self, plan, line):
        if not hasattr(self.broker, "restore_scope"):
            return ""
        scope, alias = plan.get("account_scope"), line.get("account")
        account = scope.get(alias) if isinstance(scope, dict) and text(alias) else None
        if (
            not isinstance(account, dict)
            or not text(account.get("identity"))
            or account["identity"] != line.get("account_identity")
            or account.get("currency") != line.get("currency")
        ):
            return None
        route_name = attempt_route_reader(self.broker)
        return route_name(plan, line) if route_name is not None else ""

    def frozen_scopes_by_route(self, references):
        scopes = {}
        if not hasattr(self.broker, "restore_scope"):
            return scopes
        for plan, line in references:
            route = self.frozen_route_key(plan, line)
            if route is not None:
                alias = line["account"]
                scopes.setdefault(route, {})[alias] = plan["account_scope"][alias]
        return scopes

    def stored_plan(self, store, plan_id):
        row = store.execute(
            "SELECT body, created FROM plans WHERE id = ?",
            (plan_id,),
        ).fetchone()
        if row is None:
            return None, None
        plan = json.loads(row["body"])
        if "held_exits" in plan and not plan_identity_matches(
            plan, plan_id, self.session["date"],
        ):
            return None, None
        if (plan["date"], plan["owner"], plan["session"]) != (
            self.session["date"],
            self.session["owner"],
            self.session["id"],
        ):
            return None, None
        return plan, instant(row["created"])

    def current(self, store, plan_id):
        if store.execute(
            "SELECT id FROM current_plan WHERE id = ?", (plan_id,)
        ).fetchone():
            return self.stored_plan(store, plan_id)
        return None, None

    def current_plan(self, plan_id):
        with transaction(self.database) as store:
            return self.current(store, plan_id)

    def approve(self, plan_id, reply, *, now):
        result = self.record_reply(plan_id, reply, now=now)
        return bool(result and result["recorded"])

    def record_reply(self, plan_id, reply, *, now):
        result = self._record_reply(plan_id, reply, now)
        if result:
            self.late_authorizations.update(
                (plan_id, item, reply["event_id"])
                for item in result.get("late_items", ())
            )
        return result

    def _record_reply(self, plan_id, reply, now):
        if (
            not isinstance(reply, dict)
            or self.verify_reply is None
            or not self.verify_reply(reply)
        ):
            return None
        with transaction(self.database) as store:
            plan, created = self.current(store, plan_id)
            if plan is None or not self.valid_reply(reply, plan, created, now):
                return None
            if self.check_plan is not None and not self.check_plan(plan):
                return None
            items = {line["item"]: line for line in plan["lines"]}
            decision = reply["decision"]
            selected = [item["item"] for item in reply["items"]]
            if any("approved_fraction" in items.get(item, {}) for item in selected):
                reason = "approval_requires_feishu"
                return {
                    "recorded": False, "reason": reason,
                    "reason_text": PAPER_REASONS[reason],
                }
            if decision in {"approve", "retry"}:
                lines = [items[item] for item in selected if item in items]
                openings = [
                    line for line in lines if line.get("action") not in EXIT_ACTIONS
                ]
                if (
                    openings and self.check_opening_lines is not None
                    and not self.check_opening_lines(plan, openings)
                ):
                    return None
                if self.allow_wave is not None and not self.allow_wave(plan, lines):
                    return None
            result = {"decision": decision, "items": selected, "recorded": True}
            if decision == "retry":
                return (
                    result
                    if self.approve_retry(store, plan, items, reply, now)
                    else None
                )
            if not reply["items"] or any(
                not self.valid_selection(
                    selected,
                    items.get(selected.get("item")),
                )
                for selected in reply["items"]
            ):
                return None
            if len(set(selected)) != len(selected):
                return None
            at = instant(reply["at"])
            if decision == "withdraw":
                if len(selected) != 1:
                    return None
                line = items[selected[0]]
                if not self._withdraw_preopen(store, plan_id, line, reply, now):
                    return None
                return result
            opened = [
                item for item in selected if at >= instant(items[item]["opens_at"])
            ]
            existing = self.approvals(store, plan_id)
            if decision == "approve":
                if opened and reply.get("late_timing_disclosed") is not True:
                    return None
                selected = [
                    item
                    for item in selected
                    if (
                        (attempt := self.attempt(store, items[item])) is None
                        or item in opened
                        and self.first_not_submitted(attempt)
                    )
                    and (
                        item not in existing
                        or (quantity_decimal(existing[item]["quantity"]) or 0) > 0
                    )
                    and (
                        reply.get("interactive_immediate") is True
                        and now < approval_deadline(items[item], at)
                        or item not in opened
                        or (
                            late_trade_date(items[item], at)
                            and late_trade_date(items[item], now)
                            and now < late_deadline(items[item], at)
                        )
                    )
                ]
            if decision == "deny":

                def withdrawable(item):
                    line = items[item]
                    if (
                        item in existing
                        and quantity_decimal(existing[item]["quantity"]) == 0
                    ):
                        return False
                    attempt = self.attempt(store, line)
                    if (
                        attempt
                        and attempt["reason"] != "awaiting_broker_receipt"
                        and not self.first_not_submitted(attempt)
                    ):
                        return False
                    return item not in opened or (
                        late_trade_date(line, at) and late_trade_date(line, now)
                    )

                opened = [item for item in selected if not withdrawable(item)]
                selected = [item for item in selected if item not in opened]
                result.update(items=selected, ignored_opened_items=opened)
                if not selected:
                    return result | {
                        "recorded": False,
                        "reason": "no_withdrawable_items",
                    }
            at = at.astimezone(UTC).isoformat()
            newer = {
                row["item"]
                for row in store.execute(
                    "SELECT item FROM approvals WHERE plan = ? AND "
                    "(at > ? OR (at = ? AND ? = 'approve'))",
                    (plan_id, at, at, decision),
                )
            }
            selected = [item for item in selected if item not in newer]
            if not selected:
                return None
            inserted = store.execute(
                "INSERT OR IGNORE INTO replies VALUES (?, ?, ?)",
                (reply["event_id"], plan_id, encode(canonical_reply(reply))),
            )
            if not inserted.rowcount:
                return None
            store.executemany(
                """INSERT INTO approvals VALUES (?, ?, ?, ?)
                   ON CONFLICT(plan, item) DO UPDATE SET
                   quantity=excluded.quantity, at=excluded.at""",
                (
                    (
                        plan_id,
                        item,
                        format_quantity(quantity_decimal(items[item]["quantity"]))
                        if decision == "approve" else "0",
                        at,
                    )
                    for item in selected
                ),
            )
            result["items"] = selected
            if reply.get("interactive_immediate") is True:
                opened = selected
            if decision == "approve" and (late := set(opened).intersection(selected)):
                result["late_items"] = [item for item in selected if item in late]
                store.executemany(
                    "DELETE FROM decisions WHERE plan=? AND item=?",
                    [(plan_id, item) for item in result["late_items"]],
                )
            return result

    @staticmethod
    def preopen_withdrawable(approved, opens, now, attempt, decision):
        return (
            approved is not None and quantity_decimal(approved["quantity"]) > 0
            and instant(approved["at"]) < opens and now < opens
            and attempt is None and decision is None
        )

    def _withdraw_preopen(self, store, plan_id, line, reply, now):
        item = line["item"]
        approved = self.approvals(store, plan_id).get(item)
        now = max(now, self.clock()) if self.clock is not None else now
        if not self.preopen_withdrawable(
            approved, instant(line["opens_at"]), now, self.attempt(store, line),
            self.decision(store, plan_id, line),
        ) or instant(reply["at"]) < instant(approved["at"]):
            return False
        inserted = store.execute(
            "INSERT OR IGNORE INTO replies VALUES (?, ?, ?)",
            (reply["event_id"], plan_id, encode(canonical_reply(reply))),
        )
        if not inserted.rowcount:
            return False
        store.execute(
            "UPDATE approvals SET quantity='0', at=? WHERE plan=? AND item=?",
            (instant(reply["at"]).astimezone(UTC).isoformat(), plan_id, item),
        )
        self.finalize(store, plan_id, line, "ray_withdrawn", state="withdrawn")
        return True

    @staticmethod
    def approvals(store, plan_id):
        return {
            row["item"]: row
            for row in store.execute("SELECT * FROM approvals WHERE plan=?", (plan_id,))
        }

    def valid_reply(self, reply, plan, created, now):
        at = instant(reply.get("at"))
        delivered = instant(reply.get("delivered_at"))
        report_day = day(plan["date"])
        earliest = (
            feishu_approval_start(report_day)
            if self.feishu_reply and reply.get("decision") in {"approve", "deny"}
            else datetime.combine(report_day, time(), TAIPEI)
        )
        return (
            isinstance(reply.get("items"), list)
            and all(
                isinstance(item, dict) and text(item.get("item"))
                for item in reply["items"]
            )
            and text(reply.get("event_id"))
            and reply.get("author") == self.session.get("author", "Ray")
            and reply.get("source") == "user_reply"
            and self.session.get("kind") == "scheduled"
            and reply.get("owner") == plan["owner"]
            and reply.get("session") == plan["session"]
            and reply.get("decision") in {"approve", "deny", "retry", "withdraw"}
            and reply.get("plan") == plan["id"]
            and reply.get("report_version") == plan["report_version"]
            and at is not None
            and at >= earliest
            and delivered is not None
            and created <= delivered <= at <= now
        )

    @staticmethod
    def valid_selection(selected, line):
        return (
            line is not None
            and (amount := line_quantity(line, selected.get("quantity"))) is not None
            and amount == quantity_decimal(line["quantity"])
            and selected.get("open") == line["opens_at"]
        )

    def approve_retry(self, store, plan, items, reply, now):
        if len(reply["items"]) != 1:
            return False
        (selected,) = reply["items"]
        line = items.get(selected.get("item"))
        if line is None or line.get("action") in EXIT_ACTIONS:
            return False
        attempt = self.attempt(store, line)
        at = instant(reply["at"])
        quantity = line_quantity(line, selected.get("quantity"))
        step = step_size_for(line)
        if (
            attempt is None
            or attempt["state"] not in RETRYABLE
            or attempt["plan"] not in self._attempt_plan_ids(store, plan, line)
            or attempt["reconciled"] is None
            or instant(attempt["reconciled"]) >= at
            or selected.get("after_attempt") != attempt["token"]
            or selected.get("open") != line["opens_at"]
            or quantity is None
            or quantity <= 0
            or (
                line.get("product") not in INTEGER_PRODUCTS
                and (step is None or not is_step_multiple(quantity, step))
            )
            or (attempt_qty := quantity_decimal(attempt["quantity"])) is None
            or (filled := quantity_decimal(attempt["filled"])) is None
            or quantity != decimal_difference(attempt_qty, filled)
            or not instant(line["opens_at"]) <= at <= now < instant(line["closes_at"])
            or now > at + RETRY_EXPIRY
        ):
            return False
        inserted = store.execute(
            "INSERT OR IGNORE INTO replies VALUES (?, ?, ?)",
            (reply["event_id"], plan["id"], encode(canonical_reply(reply))),
        )
        if not inserted.rowcount:
            return False
        store.execute(
            "INSERT OR REPLACE INTO retries VALUES (?, ?, ?, ?)",
            (
                attempt["token"], reply["event_id"],
                format_quantity(quantity), reply["at"],
            ),
        )
        return True

    def submit(
        self, plan_id, *, now, retry=False, item=None, opening=None, late_reply=None,
        deadline_cap=None, wake_now=None,
    ):
        with transaction(self.database) as store:
            plan, _ = self.stored_plan(store, plan_id)
        if plan is None:
            return []
        lines = [
            line
            for line in plan["lines"]
            if "approved_fraction" not in line
            and (item is None or line["item"] == item)
            and (opening is None or instant(line["opens_at"]) == opening)
        ]
        return [
            self.submit_line(
                plan_id, line, now, retry, late_reply,
                deadline_cap=deadline_cap, wake_now=wake_now,
            )
            for line in lines
        ]

    def approve_proportional(self, store, plan, line, reply, execution, *, now):
        """Check live evidence and commit a sizing decision without broker I/O."""
        if self.check_plan is not None and not self.check_plan(plan):
            return "report_revised_or_unverified"
        if self.check_opening_lines is not None and not self.check_opening_lines(
            plan, (line,),
        ):
            return "report_revised_or_unverified"
        if self.allow_wave is not None and not self.allow_wave(plan, (line,)):
            return WAVE_REASON
        if self.attempt(store, line) is not None:
            return "instrument_order_reconciliation_pending"
        sized, scope, accounts = execution
        try:
            if line["code"] in placed_exit_codes(store, plan["date"]):
                return "exit_same_session"
            route = self.frozen_route_key(plan | {"account_scope": scope}, sized)
            if route is None:
                return "account_or_size_unverified"
            portfolio = self.portfolio(
                store, now, accounts, route=route,
                target_identity=sized["account_identity"],
            )
            amount, reason = portfolio.quantity(sized)
        except PortfolioUnknown as error:
            reason = str(error)
            if reason == "portfolio_exposure_unverified":
                return f"{reason}:{error.detail or 'reservation'}:{error.code}"
            return reason
        if not amount:
            return reason
        token = "TV3" + fingerprint([self.economic_key(line), 1])[:25]
        self.store_proportional_reply(store, plan, line, reply, amount=amount)
        store.execute(
            """INSERT INTO attempts
               (token, economic_key, plan, item, quantity, number, state, reason)
               VALUES (?, ?, ?, ?, ?, 1, 'unknown', 'awaiting_broker_receipt')""",
            (token, self.economic_key(line), plan["id"], line["item"], str(amount)),
        )
        store.execute(
            "INSERT INTO attempt_dispatches VALUES (?, ?, ?, NULL, ?)",
            (token, "opening" if now < instant(line["opens_at"]) else "late",
             reply["event_id"], sized["reference_price"]),
        )
        store.execute(
            "INSERT INTO attempt_basis VALUES (?, ?, ?, ?, ?)",
            (token, encode(scope), line["approved_fraction"],
             sized["lot"], sized["multiplier"]),
        )
        return token, sized | {"quantity": amount}, amount

    @staticmethod
    def store_proportional_reply(store, plan, line, reply, *, amount=None):
        if amount is not None and amount > 0:
            (selection,) = reply["items"]
            reply = reply | {"items": [selection | {"quantity": amount}]}
        store.execute(
            "INSERT INTO replies VALUES (?, ?, ?)",
            (reply["event_id"], plan["id"], encode(reply)),
        )
        if amount is not None:
            store.execute(
                "INSERT INTO approvals VALUES (?, ?, ?, ?)",
                (plan["id"], line["item"], str(amount), reply["at"]),
            )
        store.execute(
            "DELETE FROM decisions WHERE plan=? AND item=?", (plan["id"], line["item"]),
        )

    def submit_line(
        self, plan_id, line, now, retry, late_reply, *,
        deadline_cap=None, wake_now=None,
    ):
        immediate = (late_reply or {}).get("interactive_immediate") is True
        with transaction(self.database) as store:
            plan, created = self.current(store, plan_id)
            if plan is None:
                return self.outcome(line, "skipped", reason="plan_superseded")
            if self.check_plan is not None and not self.check_plan(plan):
                return self.outcome(
                    line, "skipped", reason="report_revised_or_unverified"
                )
            attempt = self.attempt(store, line)
            unsent = None
            if late_reply is not None and self.first_not_submitted(attempt):
                unsent, attempt = attempt, None
            if attempt:
                pending_retry = self.authorized_retry(
                    store, plan, line, attempt, now, retry
                )
                if pending_retry is None:
                    return self.attempt_outcome(store, line, attempt)
                quantity = quantity_decimal(pending_retry["quantity"])
                number = attempt["number"] + 1
                deadline = min(
                    instant(pending_retry["at"]) + RETRY_EXPIRY,
                    instant(line["closes_at"]),
                )
                mode, event_id = "retry", pending_retry["event_id"]
                if hk_inverse_order(line):
                    deadline = min(deadline, hk_inverse_window_end(line, now) or now)
            else:
                if retry:
                    return self.outcome(line, "skipped", reason="retry_not_authorized")
                opens = instant(line["opens_at"])
                if now < opens and not immediate:
                    return self.outcome(line, "pending", reason="waiting_for_open")
                approved = store.execute(
                    "SELECT quantity, at FROM approvals WHERE plan = ? AND item = ?",
                    (plan_id, line["item"]),
                ).fetchone()
                if late_reply is not None:
                    authorization = (plan_id, line["item"], late_reply.get("event_id"))
                    if (
                        authorization in self.late_authorizations
                        and approved is not None
                        and quantity_decimal(approved["quantity"]) == 0
                    ):
                        self.late_authorizations.remove(authorization)
                        return self.outcome(line, "denied", reason="ray_denied")
                    reply_at = instant(late_reply.get("at"))
                    by_item = {planned["item"]: planned for planned in plan["lines"]}
                    event = store.execute(
                        "SELECT body FROM replies WHERE event_id=? AND plan=?",
                        (late_reply.get("event_id"), plan_id),
                    ).fetchone()
                    if not (
                        authorization in self.late_authorizations
                        and approved
                        and quantity_decimal(approved["quantity"])
                        == quantity_decimal(line["quantity"])
                        and reply_at == instant(approved["at"])
                        and event
                        and self.valid_reply(late_reply, plan, created, now)
                        and late_reply.get("late_timing_disclosed") is True
                        and late_reply.get("decision") == "approve"
                        and all(
                            self.valid_selection(item, by_item.get(item["item"]))
                            for item in late_reply["items"]
                        )
                        and any(
                            item["item"] == line["item"] for item in late_reply["items"]
                        )
                        and event["body"] == encode(canonical_reply(late_reply))
                        and reply_at <= now
                        and (
                            now < approval_deadline(line, reply_at) if immediate
                            else now < late_deadline(line, reply_at)
                            and late_trade_date(line, reply_at)
                            and late_trade_date(line, now)
                        )
                    ):
                        return self.outcome(
                            line, "skipped", reason="late_not_authorized"
                        )
                    self.late_authorizations.remove(authorization)
                    dispatch_deadline = (
                        approval_deadline if immediate else late_deadline
                    )
                    deadline = dispatch_deadline(line, reply_at)
                    mode = "opening" if immediate and reply_at < opens else "late"
                    event_id = late_reply["event_id"]
                else:
                    decision = self.decision(store, plan_id, line)
                    if decision:
                        return decision
                    wake = now if wake_now is None else wake_now
                    if wake > opens + OPEN_WAKE_SLACK:
                        return self.finalize(store, plan_id, line, "missed_open")
                    if approved and instant(approved["at"]) >= opens:
                        return self.outcome(line, "pending", reason="waiting_for_ray")
                    deadline = min(
                        opens + OPEN_DISPATCH_SLACK, instant(line["closes_at"])
                    )
                    if now >= deadline:
                        return self.finalize(
                            store, plan_id, line, "open_dispatch_deadline",
                        )
                if approved is None:
                    return self.finalize(store, plan_id, line, "not_approved")
                quantity = quantity_decimal(approved["quantity"])
                if quantity == 0:
                    return self.finalize(
                        store, plan_id, line, "ray_denied", state="denied"
                    )
                number = 1
                if late_reply is None:
                    mode = "opening"
                    proof = self.opening_event(store, plan, line, approved["at"])
                    if proof is None:
                        return self.outcome(
                            line, "skipped", reason="approval_evidence_unavailable"
                        )
                    event_id = proof[0]
            if (
                line.get("action") not in EXIT_ACTIONS
                and self.check_opening_lines is not None
                and not self.check_opening_lines(plan, (line,))
            ):
                return self.outcome(
                    line, "skipped", reason="report_revised_or_unverified",
                )
            try:
                quantity = broker_quantity(line, quantity)
            except ValueError:
                return self.outcome(line, "skipped", reason="approved_size_unavailable")
            expires = instant(self.session.get("expires_at"))
            if expires is not None:
                deadline = min(deadline, expires)
            if deadline_cap is not None:
                deadline = min(deadline, deadline_cap)
            expired_reason = {
                "opening": "open_dispatch_deadline",
                "late": "late_dispatch_deadline",
                "retry": "retry_deadline",
            }[mode]
            if self.clock is not None and self.clock() >= deadline:
                if retry:
                    return self.outcome(line, "skipped", reason=expired_reason)
                return self.finalize(store, plan_id, line, expired_reason)
            if self.allow_wave is not None and not self.allow_wave(plan, (line,)):
                if mode == "late" or immediate:
                    return self.finalize(store, plan_id, line, WAVE_REASON)
                return self.outcome(line, "skipped", reason=WAVE_REASON)
            request_deadline = deadline if self.clock is not None else None
            reason = None
            if line.get("action") not in EXIT_ACTIONS:
                try:
                    with broker_deadline(self.broker, request_deadline):
                        self.restore_order_scope(plan, line)
                except MissedOpening:
                    reason = expired_reason
                except (OSError, RuntimeError, ValueError):
                    reason = "execution_conditions_unverified"
            if reason:
                if retry:
                    return self.outcome(line, "skipped", reason=reason)
                return self.finalize(store, plan_id, line, reason)
            economic_key = self.economic_key(line)
            token = "TV3" + fingerprint([economic_key, number])[:25]
            if unsent is not None:
                store.execute("DELETE FROM attempts WHERE token=?", (unsent["token"],))
            store.execute(
                """INSERT INTO attempts
                   (token, economic_key, plan, item, quantity, number, state, reason)
                   VALUES (?, ?, ?, ?, ?, ?, 'unknown', 'awaiting_broker_receipt')""",
                (
                    token, economic_key, plan_id, line["item"],
                    format_quantity(quantity), number,
                ),
            )
            store.execute(
                "INSERT INTO attempt_dispatches VALUES (?, ?, ?, NULL, ?)",
                (token, mode, event_id, line["reference_price"]),
            )
        with broker_deadline(self.broker, request_deadline):
            return self.send(
                plan_id,
                line,
                token,
                quantity,
                deadline,
                now=now,
                mode=mode,
                late_reply=late_reply,
            )

    def submit_danger(self, plan_id, item, verify_policy, *, now):
        with transaction(self.database) as store:
            plan, _ = self.current(store, plan_id)
            if plan is None:
                return None
            (line,) = [line for line in plan["lines"] if line["item"] == item]
            proof = verify_policy(plan, line)
            if proof is None:
                return self.outcome(line, "skipped", reason="exit_policy_unverified")
            attempt = self.attempt(store, line)
            if attempt:
                return self.attempt_outcome(store, line, attempt)
            if not late_trade_date(line, now):
                return self.outcome(line, "skipped", reason="market_not_open")
            quantity = broker_quantity(line, line["quantity"])
            key = self.economic_key(line)
            token = "TV3" + fingerprint([key, 1])[:25]
            store.execute(
                """INSERT INTO attempts
                   (token, economic_key, plan, item, quantity, number, state, reason)
                   VALUES (?, ?, ?, ?, ?, 1, 'unknown', 'awaiting_broker_receipt')""",
                (token, key, plan_id, item, format_quantity(quantity)),
            )
            store.execute(DANGER_AUTHORIZATIONS)
            store.execute(
                "INSERT INTO danger_authorizations VALUES (?, ?, NULL)",
                (token, encode(proof | {"authorized_at": now.isoformat()})),
            )
        return self.send(
            plan_id, line, token, quantity, late_deadline(line, now),
            now=now, mode="danger", late_reply=None, verify_policy=verify_policy,
        )

    def opening_event(self, store, plan, line, approved_at):
        sources = [plan["id"]]
        inherited = plan.get("opening_approval_plans", {}).get(line["item"])
        if inherited is not None:
            source, _ = self.stored_plan(store, inherited)
            if same_opening_approval_line(plan, line, source):
                sources.append(inherited)
        for source_id in sources:
            rows = store.execute("SELECT * FROM replies WHERE plan=?", (source_id,))
            for row in rows:
                reply = json.loads(row["body"])
                if (
                    reply["decision"] == "approve"
                    and reply.get("interactive_immediate") is not True
                    and instant(reply["at"]) == instant(approved_at)
                    and any(
                        item["item"] == line["item"]
                        and self.valid_selection(item, line)
                        for item in reply["items"]
                    )
                ):
                    return row["event_id"], source_id
        return None

    def restore_order_scope(self, plan, line):
        route = self.frozen_route_key(plan, line)
        if route is None:
            raise BrokerUnavailable("persisted simulation account scope is unavailable")
        scope = self.frozen_scopes_by_route([(plan, line)]).get(route)
        if scope is not None:
            restore_target_scope(self.broker, scope)

    def decision(self, store, plan_id, line):
        row = store.execute(
            "SELECT state, reason FROM decisions WHERE plan = ? AND item = ?",
            (plan_id, line["item"]),
        ).fetchone()
        if row is None:
            return None
        reason = row["reason"]
        base, sep, detail = (reason or "").partition(":")
        if base == "portfolio_exposure_unverified" and sep:
            kind, _, code = detail.partition(":")
            detail = EXPOSURE_DETAILS.get(kind)
            reason = base
            if detail:
                code = code if EXPOSURE_CODE.fullmatch(code) else ""
                return self.outcome(line, row["state"], reason=reason) | {
                    "exposure_detail": detail.format(
                        subject=f"{code} " if code else "",
                        owner=f"{code} 的" if code else "",
                    ),
                }
        return self.outcome(line, row["state"], reason=reason)

    def finalize(self, store, plan_id, line, reason, *, state="skipped"):
        store.execute(
            "INSERT OR REPLACE INTO decisions VALUES (?, ?, ?, ?)",
            (plan_id, line["item"], state, reason),
        )
        return self.outcome(line, state, reason=reason)

    def _attempt_plan_ids(self, store, plan, line):
        def load_plan(source_id):
            source, _ = self.stored_plan(store, source_id)
            if source is not None and plan_identity_matches(
                source, source_id, plan["date"]
            ):
                return source
            return None

        return {plan["id"]} | carried_attempt_plan_ids(plan, line, load_plan)

    def authorized_retry(self, store, plan, line, attempt, now, retry):
        if (
            line.get("action") in EXIT_ACTIONS or not retry
            or attempt["state"] not in RETRYABLE
        ):
            return None
        plans = self._attempt_plan_ids(store, plan, line)
        if attempt["plan"] not in plans:
            return None
        approved = store.execute(
            "SELECT retries.*, replies.plan FROM retries JOIN replies USING (event_id) "
            "WHERE retries.token=?",
            (attempt["token"],),
        ).fetchone()
        if approved is None or approved["plan"] not in plans:
            return None
        at = instant(approved["at"])
        reconciled = instant(attempt["reconciled"])
        quantity = quantity_decimal(approved["quantity"])
        planned = quantity_decimal(attempt["quantity"])
        filled = quantity_decimal(attempt["filled"])
        if (
            at is not None and reconciled is not None and reconciled < at
            and at <= now <= at + RETRY_EXPIRY and now < instant(line["closes_at"])
            and (
                not hk_inverse_order(line)
                or (
                    late_trade_date(line, at)
                    and now < (hk_inverse_window_end(line, at) or at)
                )
            )
            and planned is not None and filled is not None
            and quantity is not None
            and 0 <= filled < planned
            and quantity == decimal_difference(planned, filled)
        ):
            return approved
        return None

    def prepare_order(self, line, *, deadline=None, before_write=None):
        if not (
            line.get("product") == "crypto"
            and line.get("contract_type") == "PERPETUAL"
            and line.get("action") in (None, "entry")
        ):
            return
        prepare = getattr(self.broker, "prepare_order", None)
        if prepare is not None:
            invoke_order_preparation(
                prepare, line, deadline=deadline, before_write=before_write,
            )
        elif hasattr(self.broker, "configure_leverage_1x"):
            invoke_order_preparation(
                self.broker.configure_leverage_1x, line["code"],
                deadline=deadline, before_write=before_write,
            )

    def send(
        self, plan_id, line, token, quantity, deadline, *, now, mode, late_reply,
        verify_policy=None,
    ):
        immediate = (late_reply or {}).get("interactive_immediate") is True
        # The committed reservation survives process death. The second transaction
        # serializes dispatch against plan withdrawal and broker reconciliation.
        with transaction(self.database) as store:
            current, _ = self.current(store, plan_id)
            attempt = self.attempt(store, line)
            if (
                attempt["token"] != token
                or attempt["reason"] != "awaiting_broker_receipt"
            ):
                return self.attempt_outcome(store, line, attempt)
            response = None
            unsent_before_order = False
            expired = {
                "opening": "open_dispatch_deadline",
                "late": "late_dispatch_deadline",
                "retry": "retry_deadline",
                "danger": "exit_policy_dispatch_deadline",
            }[mode]
            retry = mode == "retry"
            approval = None
            if not retry and verify_policy is None:
                approval = store.execute(
                    "SELECT quantity, at FROM approvals WHERE plan = ? AND item = ?",
                    (plan_id, line["item"]),
                ).fetchone()
            if current is None:
                result = ("skipped", None, 0, "plan_superseded")
            elif verify_policy is not None and not self.current_danger(
                store, current, line, token, now, verify_policy
            ):
                result = ("skipped", None, 0, "exit_policy_unverified")
            elif verify_policy is None and not retry and (
                approval is None or quantity_decimal(approval["quantity"]) != quantity
            ):
                result = ("denied", None, 0, "ray_denied")
            elif late_reply is not None and (
                instant(approval["at"]) != instant(late_reply["at"])
                or not immediate and self.clock is not None
                and not late_trade_date(line, self.clock())
            ):
                result = ("skipped", None, 0, "late_not_authorized")
            elif self.check_plan is not None and not self.check_plan(current):
                result = ("skipped", None, 0, "report_revised_or_unverified")
            elif self.clock is not None and self.clock() >= deadline:
                result = ("skipped", None, 0, expired)
            elif line.get("action") in EXIT_ACTIONS and (
                exit_reason := self.exit_blocker(store, current, line, token)
            ):
                result = ("skipped", None, 0, exit_reason)
            elif (
                verify_policy is None and line.get("action") not in EXIT_ACTIONS
                and self.check_opening_lines is not None
                and not self.check_opening_lines(current, (line,))
            ):
                result = ("skipped", None, 0, "report_revised_or_unverified")
                unsent_before_order = True
            else:

                def verify_opening_strength():
                    if (
                        line.get("action") not in EXIT_ACTIONS
                        and self.check_opening_lines is not None
                        and not self.check_opening_lines(current, (line,))
                    ):
                        raise OrderPreflightRejected(
                            reason="report_revised_or_unverified",
                        )

                submitting = False

                def mark_submission(at=None):
                    nonlocal submitting
                    if verify_policy is None:
                        verify_opening_strength()
                        if self.allow_wave is not None:
                            if not self.allow_wave(current, (line,)):
                                raise OrderPreflightRejected(reason=WAVE_REASON)
                            if self.clock is not None:
                                at = self.clock()
                                if at >= deadline:
                                    raise MissedOpening
                        stamped = (
                            at or (self.clock() if self.clock else now)
                        ).isoformat()
                        store.execute(
                            "UPDATE attempt_dispatches "
                            "SET submitted_at=COALESCE(submitted_at, ?) "
                            "WHERE token=?",
                            (stamped, token),
                        )
                    else:
                        if not self.current_danger(
                            store, current, line, token, now, verify_policy,
                            allow_submitted=submitting,
                        ):
                            raise DangerAuthorizationExpired
                        verified_at = self.clock() if self.clock else now
                        if verified_at >= deadline:
                            raise MissedOpening
                        stamped = verified_at.isoformat()
                        store.execute(
                            "UPDATE danger_authorizations "
                            "SET submitted_at=COALESCE(submitted_at, ?) "
                            "WHERE token=?",
                            (stamped, token),
                        )
                    submitting = True

                try:
                    before_write = (
                        verify_opening_strength if verify_policy is None else None
                    )
                    approved_line = line | {"approved_order": True}
                    self.prepare_order(
                        approved_line, deadline=deadline if self.clock else None,
                        before_write=before_write,
                    )
                except MissedOpening:
                    result = ("skipped", None, 0, expired)
                    unsent_before_order = True
                except OrderPreflightRejected as error:
                    result = ("skipped", None, 0, error.reason)
                    unsent_before_order = True
                except Exception:
                    result = ("skipped", None, 0, "execution_conditions_unverified")
                    unsent_before_order = True
                if (
                    not unsent_before_order
                    and self.clock is not None
                    and self.clock() >= deadline
                ):
                    result = ("skipped", None, 0, expired)
                    unsent_before_order = True
                if not unsent_before_order:
                    try:
                        response = self.broker.place_market(
                            approved_line,
                            quantity,
                            token,
                            deadline=deadline if self.clock else None,
                            on_submit=mark_submission,
                        )
                        result = self.broker_result(
                            response, quantity, integer_only=is_integer_step(line)
                        )
                    except DangerAuthorizationExpired:
                        result = (
                            "rejected" if submitting else "skipped",
                            None, 0, "exit_policy_unverified",
                        )
                        unsent_before_order = not submitting
                    except MissedOpening:
                        result = ("skipped", None, 0, expired)
                        unsent_before_order = True
                    except OrderPreflightRejected as error:
                        unsent_before_order = not submitting
                        result = (
                            "skipped" if unsent_before_order else "rejected",
                            None, 0, error.reason,
                        )
                        if not unsent_before_order and "approved_fraction" in line:
                            result = ("unknown", None, None, error.reason)
                    except TimeoutError:
                        result = ("unknown", None, None, "broker_timeout")
                    except ConnectionError:
                        result = ("unknown", None, None, "broker_disconnected")
                    except Exception:
                        result = ("unknown", None, None, "broker_receipt_unverified")
                    if result[0] == "unknown" and not submitting:
                        result = ("skipped", None, 0, result[3])
                        unsent_before_order = True
            if result[0] in {"skipped", "denied"} and (
                not retry or unsent_before_order
            ):
                # Reservation ended before the broker call. Preserve the reason
                # as a decision without claiming that an order was attempted.
                store.execute("DELETE FROM attempts WHERE token=?", (token,))
                if "approved_fraction" in line:
                    store.execute(
                        "DELETE FROM approvals WHERE plan=? AND item=?",
                        (plan_id, line["item"]),
                    )
                if retry or (
                    not immediate and mode == "opening" and result[3] == WAVE_REASON
                ):
                    return self.outcome(line, "skipped", reason=result[3])
                return self.finalize(store, plan_id, line, result[3], state=result[0])
            state, order_id, filled, reason = result
            store.execute(
                """UPDATE attempts SET state=?, order_id=?, filled=?, reason=?,
                   filled_notional=? WHERE token=?""",
                (
                    state,
                    order_id,
                    format_quantity(filled) if filled is not None else None,
                    reason,
                    self.filled_notional(response, filled),
                    token,
                ),
            )
            if line.get("action") in EXIT_ACTIONS:
                save_exit_receipt(store, token, self.clock() if self.clock else now)
            return self.attempt_outcome(store, line, self.attempt(store, line))

    def current_danger(
        self, store, plan, line, token, now, verify_policy, *, allow_submitted=False,
    ):
        proof = verify_policy(plan, line)
        row = store.execute(
            "SELECT body, submitted_at FROM danger_authorizations WHERE token=?",
            (token,),
        ).fetchone()
        return (
            proof is not None
            and row is not None
            and (row["submitted_at"] is None or allow_submitted)
            and row["body"] == encode(proof | {"authorized_at": now.isoformat()})
            and late_trade_date(line, self.clock() if self.clock else now)
        )

    def exit_blocker(self, store, plan, line, token):
        if not same_round_available(store, line, reservation=token):
            return "exit_origin_or_order_unverified"
        try:
            discipline = line["origin"]["discipline"]
            if discipline_for_release(discipline["release"]) != discipline:
                return "exit_origin_or_order_unverified"
            self.restore_order_scope(plan, line)
            available, reason = self.broker.exit_inventory(line)
            if (
                (line.get("product") == "crypto" or "position_quantity" in line)
                and reason is None
                and (
                    quantity_decimal(available)
                    != quantity_decimal(line.get("position_quantity", line["quantity"]))
                )
            ):
                return "exit_inventory_unverified"
            return reason
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            return "execution_conditions_unverified"

    def reconcile_danger(self, *, now):
        """Follow the original policy attempts across same-day plan revisions."""
        pending = {}
        with transaction(self.database) as store:
            if not has_danger_authorizations(store):
                return []
            rows = store.execute(
                """SELECT attempts.plan, attempts.item FROM danger_authorizations
                   JOIN attempts USING (token) JOIN plans ON plans.id=attempts.plan
                   WHERE plans.report_day=?
                   AND attempts.state IN ('active', 'unknown')""",
                (self.session["date"],),
            )
            for row in rows:
                pending.setdefault(row["plan"], set()).add(row["item"])
            tracked = [
                (plan, items)
                for plan_id, items in pending.items()
                if (plan := self.stored_plan(store, plan_id)[0]) is not None
            ]
        results = []
        for plan, items in tracked:
            results.extend(
                self.reconcile(
                    plan["id"], now=now, pending_only=True, items=items,
                    _strict_scope=True,
                )
            )
        return results

    def reconcile(
        self, plan_id, *, now, pending_only=False, include_post_close=False,
        items=None, _strict_scope=False,
    ):
        # Receipt I/O must never hold the SQLite placement lock. Keep a snapshot
        # and discard a late response if another observer/retry changed it.
        isolate_routes = attempt_route_reader(self.broker) is not None
        with transaction(self.database) as store:
            plan, _ = self.stored_plan(store, plan_id)
            if plan is None:
                return []
            pending = []
            attempted_lines = []
            for line in plan["lines"]:
                if items is not None and line["item"] not in items:
                    continue
                attempt = self.attempt(store, line)
                if attempt is None or attempt["plan"] not in self._attempt_plan_ids(
                    store, plan, line
                ):
                    continue
                execution = execution_line(store, plan, line, attempt)
                if execution is None:
                    continue
                execution_plan, line = execution
                attempted_lines.append((execution_plan, line))
                follow = attempt["state"] in {"active", "unknown"} or (
                    attempt["state"] == "filled" and attempt["reconciled"] is None
                )
                if attempt["state"] == "skipped" or (
                    pending_only
                    and (not follow or (
                        not include_post_close and now >= instant(line["closes_at"])
                    ))
                ):
                    continue
                dispatch = store.execute(
                    """SELECT d.submitted_at, r.body FROM attempt_dispatches d
                       LEFT JOIN replies r USING (event_id) WHERE d.token=?""",
                    (attempt["token"],),
                ).fetchone()
                submitted_at = dispatch[0] if dispatch else None
                if (
                    dispatch and dispatch[1] and submitted_at is None
                    and "approved_fraction" in line
                ):
                    # A crash can leave the order without a local send timestamp.
                    # The original approval still bounds the search for its token.
                    submitted_at = json.loads(dispatch[1]).get("at")
                pending.append((execution_plan, line, dict(attempt), submitted_at))
        scopes = self.frozen_scopes_by_route(
            (terms, line) for terms, line, _, _ in pending
        )
        restored = {"": True}
        latest_scope = None
        for terms, line, snapshot, submitted_at in pending:
            route = self.frozen_route_key(terms, line)
            if route is None:
                if _strict_scope:
                    raise BrokerUnavailable(
                        "persisted simulation account scope is unavailable"
                    )
                continue
            if route not in restored or (
                route in scopes and not isolate_routes
                and latest_scope != route and restored[route]
            ):
                try:
                    restore_target_scope(self.broker, scopes[route])
                except Exception:
                    if _strict_scope:
                        raise
                    restored[route] = False
                else:
                    restored[route] = True
                    latest_scope = route
            if not restored[route]:
                continue
            observed = self.clock() if self.clock else now
            if (
                pending_only and not include_post_close
                and observed >= instant(line["closes_at"])
            ):
                continue
            try:
                response = self.broker.find_order(
                    line | {"submitted_at": submitted_at},
                    snapshot["token"], snapshot["order_id"],
                    broker_quantity(line, snapshot["quantity"]),
                )
            except Exception:
                continue
            with transaction(self.database) as store:
                current = self.attempt(store, line)
                if current is not None and dict(current) == snapshot:
                    self.reconcile_attempt(store, line, current, now, response)
        if isolate_routes and (plan["lines"] or items is not None):
            route_lines = attempted_lines or [
                (plan, line) for line in plan["lines"]
                if "approved_fraction" not in line
                and (items is None or line["item"] in items)
            ]
            active_routes = {
                self.frozen_route_key(terms, line) for terms, line in route_lines
            } - {None}
            self.freeze_positions(
                self.clock() if self.clock else now, routes=active_routes
            )
        else:
            self.freeze_positions(self.clock() if self.clock else now)
        with transaction(self.database) as store:
            return [
                self.attempt_outcome(store, execution[1], attempt)
                for line in plan["lines"]
                if (attempt := self.attempt(store, line)) is not None
                and (items is None or line["item"] in items)
                and attempt["plan"] in self._attempt_plan_ids(store, plan, line)
                and (execution := execution_line(store, plan, line, attempt))
                is not None
            ]

    def reconcile_attempt(self, store, line, attempt, now, response):
        state, order_id, filled, reason = self.broker_result(
            response, broker_quantity(line, attempt["quantity"]),
            integer_only=is_integer_step(line),
        )
        previous = quantity_decimal(attempt["filled"])
        explicit_conflict = (
            isinstance(response, dict) and response.get("conflict") is True
        ) or (
            order_id is not None and attempt["order_id"] not in {None, order_id}
        )
        if state == "unknown" and not explicit_conflict:
            if (
                "approved_fraction" in line and order_id
                and attempt["state"] in {"active", "unknown"}
            ):
                store.execute(
                    """UPDATE attempts SET state='unknown',
                       order_id=COALESCE(order_id, ?), reason=?
                       WHERE token=?""",
                    (order_id, reason, attempt["token"]),
                )
            return
        conflicting = explicit_conflict or (
            filled < (previous or 0)
            or (
                attempt["reconciled"] is not None
                and attempt["state"] in RETRYABLE | {"filled"}
                and (attempt["state"], previous) != (state, filled)
            )
        )
        if conflicting:
            store.execute(
                """UPDATE attempts SET state='unknown',
                   reason='broker_receipt_conflict', reconciled=NULL WHERE token=?""",
                (attempt["token"],),
            )
            store.execute("DELETE FROM retries WHERE token=?", (attempt["token"],))
            if line.get("action") in EXIT_ACTIONS:
                save_exit_receipt(
                    store, attempt["token"], self.clock() if self.clock else now
                )
            return
        next_notional = self.filled_notional(response, filled)
        if next_notional is None and previous == filled:
            next_notional = attempt["filled_notional"]
        store.execute(
            """UPDATE attempts SET state=?, order_id=?, filled=?, reason=?,
               filled_notional=?,
               reconciled=COALESCE(reconciled, ?) WHERE token=?""",
            (
                state,
                order_id,
                format_quantity(filled),
                reason,
                next_notional,
                (self.clock() if self.clock else now).isoformat()
                if state != "active"
                else None,
                attempt["token"],
            ),
        )
        if line.get("action") in EXIT_ACTIONS:
            save_exit_receipt(
                store, attempt["token"], self.clock() if self.clock else now
            )

    @staticmethod
    def broker_result(response, quantity, *, integer_only=True):
        ceiling = (
            quantity_decimal(quantity)
            if not integer_only or type(quantity) is int else None
        )
        if isinstance(response, dict) and ceiling is not None and ceiling > 0:
            state = response.get("state")
            order_id = response.get("id")
            reason = response.get("reason")
            safe_reason = (
                reason if isinstance(reason, str) and (
                    reason in FUTU_REASON_PATTERNS
                    or reason == "futu_reason_unavailable"
                ) else None
            )
            if state == "unknown" and (safe_reason or text(order_id)):
                unknown_reason = safe_reason or "broker_receipt_unverified"
                return "unknown", order_id, None, unknown_reason
            filled = response.get("filled")
            if not integer_only:
                filled = quantity_decimal(filled)
            if text(order_id) and (
                type(filled) is int if integer_only else filled is not None
            ) and 0 <= filled <= ceiling:
                if state == "filled" and filled == ceiling:
                    return state, order_id, filled, None
                if state in {"active", "cancelled", "rejected"} and filled < ceiling:
                    return state, order_id, filled, safe_reason or (
                        state if state != "active" else None
                    )
        return "unknown", None, None, "broker_receipt_unverified"

    @staticmethod
    def filled_notional(response, filled):
        if filled is None:
            return None
        if filled == 0:
            return "0"
        reported = (
            decimal(response.get("filled_notional"))
            if isinstance(response, dict)
            else None
        )
        return str(reported) if reported is not None and reported > 0 else None

    @staticmethod
    def economic_key(line):
        if line.get("action") in EXIT_ACTIONS:
            key = [line["action"], line["position_key"], line["origin"]["attempt"]]
            if line.get("exit_kind") == "trim-third":
                key.insert(1, "trim")
                key.append(line["signal_date"])
            if line.get("product") == "crypto" and line.get("report_version"):
                if line.get("exit_kind") == "full-close":
                    key.append(line["session_date"])
                key.append(line["report_version"])
            return encode(key)
        return encode(
            [
                line["market"],
                line["product"],
                line["economic_instrument"],
                line["session_date"],
            ]
        )

    def attempt(self, store, line):
        return store.execute(
            """SELECT * FROM attempts WHERE economic_key = ?
               ORDER BY number DESC LIMIT 1""",
            (self.economic_key(line),),
        ).fetchone()

    @staticmethod
    def first_not_submitted(attempt):
        return (
            attempt is not None
            and attempt["number"] == 1
            and attempt["state"] == "skipped"
            and attempt["order_id"] is None
            and quantity_decimal(attempt["filled"]) == 0
            and attempt["reason"] in FIRST_NOT_SUBMITTED
        )

    def attempt_outcome(self, store, line, attempt):
        previous_fills = self.previous_fills(store, line, before=attempt["number"])
        filled = quantity_decimal(attempt["filled"])
        outcome = self.outcome(
            line,
            attempt["state"],
            decimal_sum((quantity_decimal(previous_fills), filled))
            if filled is not None else None,
            attempt["reason"],
        )
        outcome["attempt"] = attempt["token"]
        outcome["reconciled"] = attempt["reconciled"] is not None
        outcome["previous_fills"] = previous_fills
        outcome["filled_notional"] = attempt["filled_notional"]
        if filled is not None:
            outcome["remaining"] = remaining_quantity(
                quantity_decimal(attempt["quantity"]), filled
            )
        return outcome

    @staticmethod
    def outcome(line, state, filled=None, reason=None):
        quantity = quantity_decimal(line.get("quantity"))
        filled = quantity_decimal(filled)
        return {
            "item": line["item"],
            "code": line["code"],
            "direction": line["direction"],
            **({"action": line["action"]} if "action" in line else {}),
            "quantity": quantity_value(quantity) if quantity is not None else None,
            "state": state,
            "filled": quantity_value(filled) if filled is not None else None,
            "remaining": (
                remaining_quantity(quantity, filled) if quantity is not None else None
            ),
            "active": None if state == "unknown" else state == "active",
            "reason": reason,
        }

    def previous_fills(self, store, line, *, before=None):
        fills = store.execute(
            """SELECT filled FROM attempts WHERE economic_key = ?
               AND (? IS NULL OR number < ?) AND filled IS NOT NULL""",
            (self.economic_key(line), before, before),
        )
        total = decimal_sum(quantity_decimal(row["filled"]) for row in fills)
        return quantity_value(total)

    def has_approval(self, plan_id):
        with transaction(self.database) as store:
            plan, _ = self.current(store, plan_id)
            return plan is not None and any(
                (quantity_decimal(row["quantity"]) or 0) > 0
                for row in store.execute(
                    "SELECT quantity FROM approvals WHERE plan=?", (plan_id,)
                )
            )

    def openings(self, plan_id):
        with transaction(self.database) as store:
            plan, _ = self.current(store, plan_id)
            if plan is None:
                return []
        return sorted({
            instant(line["opens_at"]) for line in plan["lines"]
            if "approved_fraction" not in line
        })

    def approved_openings(self, plan_id, *, now=None):
        with transaction(self.database) as store:
            plan, _ = self.current(store, plan_id)
            if plan is None:
                return []
            approvals = self.approvals(store, plan_id)
            openings = set()
            for line in plan["lines"]:
                if "approved_fraction" in line:
                    continue
                approval = approvals.get(line["item"])
                if (
                    approval is None
                    or (quantity_decimal(approval["quantity"]) or 0) <= 0
                ):
                    continue
                opening = instant(line["opens_at"])
                at = instant(approval["at"])
                if (
                    at is None or opening is None or at >= opening
                    or self.decision(store, plan_id, line) is not None
                    or self.opening_event(store, plan, line, approval["at"]) is None
                ):
                    continue
                attempt = self.attempt(store, line)
                if attempt is None:
                    if now is None or now <= opening + OPEN_WAKE_SLACK:
                        openings.add(opening)
                elif (
                    attempt["reason"] == "awaiting_broker_receipt"
                    and (now is None or now < opening + OPEN_DISPATCH_SLACK)
                ):
                    openings.add(opening)
        return sorted(openings)

    def status(self, *, now):
        """Read the current and prior-order summaries for the scheduled report."""
        with transaction(self.database) as store:
            return self.read_status(store, now)

    def read_status(
        self,
        store,
        now,
        *,
        has_position_history=True,
        plan=None,
        plan_id=None,
        verified_holdings=False,
    ):
        """Project status from an already-open state snapshot."""
        explicit_plan = plan is not None
        if explicit_plan and not plan_identity_matches(
            plan, plan_id, self.session["date"],
        ):
            raise ValueError("daily display evidence binding does not match")
        if plan is None:
            if self.supersedable_prior_plan(store) is not None:
                return None
            plan = self.latest_plan(store)
        if plan is None:
            return None
        results = []
        pending_codes = set()
        replaced = set()
        verified = self.check_plan is None or self.check_plan(plan)
        for line in plan["lines"]:
            attempt = self.attempt(store, line)
            if attempt is not None:
                if not (
                    self.first_not_submitted(attempt) and late_trade_date(line, now)
                ):
                    continue
                replaced.add(attempt["token"])
            result = self.decision(store, plan["id"], line)
            if not verified:
                result = self.outcome(
                    line, "skipped", reason="report_revised_or_unverified"
                )
            elif result is None or (
                late_trade_date(line, now)
                and result.get("reason") not in {
                    TRIM_BELOW_MINIMUM, "ray_withdrawn", "late_dispatch_deadline",
                }
            ):
                result = self.unsubmitted_status(store, plan["id"], line, now)
            approval = store.execute(
                "SELECT quantity FROM approvals WHERE plan=? AND item=?",
                (plan["id"], line["item"]),
            ).fetchone()
            result["approved"] = (
                quantity_value(approval["quantity"]) if approval else None
            )
            results.append(self.public_outcome(result))
            pending_codes.add(line["code"])
        has_danger = has_danger_authorizations(store)
        history = store.execute(
            """SELECT attempts.*, plans.body, plans.created AS plan_created
               FROM attempts
               JOIN plans ON plans.id = attempts.plan
               WHERE plans.report_day = ? ORDER BY plans.created, attempts.rowid""",
            (self.session["date"],),
        )
        for ordinal, attempt in enumerate(history, 1):
            if explicit_plan:
                plan_created = instant(attempt["plan_created"])
                if plan_created is not None and plan_created > now:
                    continue
            if attempt["token"] in replaced:
                continue
            old_plan = json.loads(attempt["body"])
            line = next(
                line
                for line in old_plan["lines"]
                if line["item"] == attempt["item"]
            )
            execution = execution_line(store, old_plan, line, attempt)
            if execution is None:
                results.append(self.public_outcome(self.outcome(
                    line, "unknown", reason="approval_evidence_unavailable",
                )))
                pending_codes.add(line["code"])
                continue
            _, line = execution
            # Each row is one actual order, not cumulative fills collapsed by code.
            result = self.outcome(
                line if "approved_fraction" in line else
                {**line, "quantity": attempt["quantity"]},
                attempt["state"], attempt["filled"], attempt["reason"],
            )
            policy = has_danger and store.execute(
                "SELECT 1 FROM danger_authorizations WHERE token=?", (attempt["token"],)
            ).fetchone()
            result["approved"] = None if policy else result["quantity"]
            result["reconciled"] = attempt["reconciled"] is not None
            results.append(
                self.public_outcome(result)
                | {
                    "record": ordinal,
                    "report_version": old_plan["report_version"],
                    "session_date": line["session_date"],
                }
            )
            pending_codes.add(line["code"])
        exits = [dict(row) for row in plan.get("held_exits", ())]
        for line in plan["lines"]:
            if line.get("action") not in EXIT_ACTIONS:
                continue
            (detail,) = [
                row for row in exits if row["position"] == line["position_key"]
            ]
            attempt = self.attempt(store, line)
            decision = self.decision(store, plan["id"], line)
            receipt = exit_receipt(store, attempt["token"], now) if attempt else None
            if receipt is not None:
                filled = quantity_decimal(receipt["filled"])
                detail.update(
                    state=(
                        "partial" if receipt["state"] == "active" and filled
                        else receipt["state"]
                    ),
                    filled=quantity_value(filled) if filled is not None else None,
                    remaining=remaining_quantity(
                        quantity_decimal(receipt["quantity"]), filled
                    ),
                )
                if (
                    has_position_history
                    and line.get("product") == "crypto"
                    and line.get("exit_kind") == "full-close"
                    and receipt["state"] == "filled"
                    and detail["remaining"] == 0
                    and filled is not None
                    and filled > 0
                    and (
                        flat_at := verified_crypto_flat_at(
                            store, line, attempt["token"], filled, now
                        )
                    )
                ):
                    detail["closed_at"] = flat_at.astimezone(TAIPEI).date().isoformat()
            elif attempt is not None and attempt["state"] == "unknown":
                detail["state"] = "unknown"
            elif (
                verified and decision is not None and line.get("product") == "crypto"
                and decision.get("state") == "skipped"
                and decision.get("reason") == TRIM_BELOW_MINIMUM
            ):
                detail.update(state="skipped", reason=TRIM_BELOW_MINIMUM)
            elif decision is not None or not verified:
                detail["state"] = "pending"
            else:
                detail["sellable"] = line["sellable"]
        for row in exits:
            row.pop("position", None)
        return {
            **({"held_exits": exits} if exits else {}),
            "schema": "trend-v3-paper-entry.v1",
            "date": plan["date"],
            "report_version": plan["report_version"],
            "holdings": (
                (
                    project_verified_holdings(
                        store.execute(
                            "SELECT identity, as_of, body FROM position_history"
                        ),
                        plan["date"],
                        plan["report_version"],
                        now,
                    )[0]
                    if verified_holdings
                    else self.holdings_projection(store, plan, now)
                )
                if has_position_history
                else project_holdings([], plan["date"], plan["report_version"], now)
            ),
            "results": results,
            "skipped": [
                item
                for item in plan["skipped"]
                if item.get("code") not in pending_codes
            ],
        }

    def freeze_positions(self, now, *, routes=None, side=None):
        """Freeze attributed positions. Return False for an unreadable route."""
        if not hasattr(self.broker, "snapshot"):
            return
        with transaction(self.database) as store:
            history = []
            for attempt in store.execute(
                "SELECT attempts.*, plans.body FROM attempts "
                "JOIN plans ON plans.id=attempts.plan"
            ):
                filled = quantity_decimal(attempt["filled"])
                if not filled or filled < 0:
                    continue
                plan = json.loads(attempt["body"])
                line = next(
                    row for row in plan["lines"] if row["item"] == attempt["item"]
                )
                execution = execution_line(store, plan, line, attempt)
                if execution is not None:
                    history.append((execution, attempt, filled))
            previous = {
                row["identity"]: json.loads(row["body"])
                for row in store.execute("SELECT * FROM positions")
            }
        groups = {}
        for (plan, line), attempt, filled in history:
            route = self.frozen_route_key(plan, line)
            invalid = route is None and not valid_frozen_account(plan, line)
            if routes is not None and route not in routes and not invalid:
                continue
            expected = route or ("binance" if line["product"] == "crypto" else "futu")
            if side is not None and expected != side:
                continue
            key = fingerprint(
                [
                    line["account_identity"],
                    line["code"],
                    line["market"],
                    line["product"],
                    line["currency"],
                    line["multiplier"],
                ]
            )
            group = groups.setdefault(key, {"line": line, "plan": plan, "attempts": []})
            group["attempts"].append(
                dict(attempt)
                | {
                    "filled": filled,
                    "direction": line["direction"],
                    "action": line.get("action"),
                    "exit_kind": line.get("exit_kind"),
                }
            )
        if not groups:
            return
        scopes = self.frozen_scopes_by_route(
            (group["plan"], group["line"]) for group in groups.values()
        )
        accounts_by_route = {}
        snapshot_for = scoped_snapshot(self.broker)
        updates = {}
        for key, group in groups.items():
            line, attempts = group["line"], group["attempts"]
            route = self.frozen_route_key(group["plan"], line)
            if route is None:
                if side is not None and valid_frozen_account(group["plan"], line):
                    accounts_by_route[None] = {}
            elif route not in accounts_by_route:
                try:
                    scope = scopes.get(route)
                    if scope is not None:
                        restore_target_scope(self.broker, scope)
                    accounts_by_route[route] = (
                        snapshot_for(scope)
                        if scope is not None and snapshot_for is not None
                        else self.broker.snapshot()
                    )
                except (OSError, RuntimeError, ValueError):
                    accounts_by_route[route] = {}
            old = previous.get(key, {})
            flat = old.get("flat_attempts", {})
            observed = dict(old.get("observed_attempts") or {})
            observed_quantity = decimal(old.get("observed_quantity"))
            if (
                "observed_quantity" not in old
                and "observed_attempts" not in old
                and old.get("attribution_verified") is True
                and old.get("quantity") not in (None, "0")
            ):
                observed_quantity = decimal(old["quantity"])
            all_open_attempts_observed = True
            quantity, cost, known_cost = Decimal(0), Decimal(0), True
            signed_quantity = long_reductions = short_reductions = Decimal(0)
            directions = set()
            take_profit_tokens = []
            for attempt in attempts:
                consumed = quantity_decimal(flat.get(attempt["token"], 0)) or Decimal(0)
                unaccounted = decimal_difference(attempt["filled"], consumed)
                amount = max(Decimal(0), unaccounted)
                if attempt["action"] in EXIT_ACTIONS:
                    if attempt["action"] == "exit-long":
                        long_reductions = decimal_sum((long_reductions, amount))
                    else:
                        short_reductions = decimal_sum((short_reductions, amount))
                    if amount and attempt["exit_kind"] == "trim-third":
                        take_profit_tokens.append(attempt["token"])
                    continue
                quantity = decimal_sum((quantity, amount))
                if amount:
                    seen = quantity_decimal(
                        observed.get(attempt["token"], 0)
                    ) or Decimal(0)
                    if seen < attempt["filled"]:
                        all_open_attempts_observed = False
                    direction = -1 if attempt["direction"] == "short" else 1
                    signed_amount = amount.copy_negate() if direction < 0 else amount
                    signed_quantity = decimal_sum((signed_quantity, signed_amount))
                    directions.add(direction)
                notional = decimal(attempt["filled_notional"])
                if amount:
                    if notional is None or consumed:
                        known_cost = False
                    else:
                        cost = decimal_sum((cost, notional))
            if (
                directions == {1}
                and not short_reductions
                and signed_quantity >= long_reductions
            ):
                expected = decimal_difference(signed_quantity, long_reductions)
            elif (
                directions == {-1}
                and not long_reductions
                and signed_quantity.copy_abs() >= short_reductions
            ):
                expected = decimal_sum((signed_quantity, short_reductions))
            elif not directions and not long_reductions and not short_reductions:
                expected = Decimal(0)
            else:
                expected = None
            account = accounts_by_route.get(route, {}).get(line["account"], {})
            positions = account.get("positions")
            valid = (
                account.get("environment") == "SIMULATE"
                and account.get("identity") == line["account_identity"]
                and account.get("currency") == line["currency"]
                and line["market"] in account.get("markets", [])
                and line["product"] in account.get("products", [])
                and isinstance(positions, list)
            )
            matches = (
                [p for p in positions if p.get("code") == line["code"]] if valid else []
            )
            actual = (
                decimal(matches[0].get("quantity"))
                if len(matches) == 1
                else decimal(0)
                if valid and not matches
                else None
            )
            position = matches[0] if len(matches) == 1 else {}
            if position and position.get("currency") != line["currency"]:
                actual = None
            body = {
                "code": line["code"],
                "market": line["market"],
                "product": line["product"],
                "currency": line["currency"],
                "quantity": None,
                "average_entry": None,
                "unrealized_pnl": None,
                "flat_attempts": flat,
                "observed_attempts": observed,
                "attribution_verified": False,
                "as_of": now.isoformat(),
            }
            if observed_quantity is not None:
                body["observed_quantity"] = str(observed_quantity)
            stock_trim = line["product"] == "stock" and bool(take_profit_tokens)
            if actual == 0:
                # An empty snapshot can precede a new fill reaching account balances.
                exact_crypto_flat = line["product"] == "crypto" and (
                    long_reductions > 0 or short_reductions > 0
                )
                if (
                    expected == 0
                    or not exact_crypto_flat and (
                        all_open_attempts_observed
                        or (
                            observed_quantity is not None
                            and observed_quantity == expected
                        )
                    )
                ):
                    body["attribution_verified"] = True
                    body["quantity"] = "0"
                    body["flat_attempts"] = {
                        a["token"]: quantity_value(a["filled"]) for a in attempts
                    }
                    body.pop("observed_quantity", None)
            elif actual is not None and actual == expected:
                body["attribution_verified"] = True
                body["quantity"] = (
                    str(actual) if is_integer_step(line) else format_quantity(actual)
                )
                multiplier = decimal(line["multiplier"])
                average = (
                    cost / quantity / multiplier if known_cost and quantity else None
                )
                body["average_entry"] = str(average) if average is not None else None
                broker_average = decimal(position.get("average_entry"))
                pnl = None
                if (
                    not stock_trim
                    and average is not None and broker_average is not None
                ):
                    if not _average_entry_matches(average, broker_average, line):
                        # Equal quantity cannot establish attribution when the
                        # verified cost contradicts the V3 fill ledger.
                        body.update(
                            quantity=None, average_entry=None, unrealized_pnl=None,
                            attribution_verified=False,
                        )
                        updates[key] = body
                        continue
                    pnl = decimal(position.get("unrealized_pnl"))
                mark = decimal(position.get("mark"))
                if (
                    pnl is None
                    and mark is not None
                    and mark > 0
                    and average is not None
                ):
                    pnl = (mark - average) * actual * multiplier
                body["unrealized_pnl"] = str(pnl) if pnl is not None else None
                body["observed_attempts"] = {
                    a["token"]: quantity_value(a["filled"]) for a in attempts
                }
                if take_profit_tokens:
                    body["take_profit_triggered"] = True
                    body["take_profit_attempts"] = take_profit_tokens
                body.pop("observed_quantity", None)
            elif stock_trim and actual is not None and actual > 0:
                body.update(
                    quantity=str(actual), take_profit_attempts=take_profit_tokens,
                )
            elif actual is None and old:
                body.update(
                    quantity=old.get("quantity")
                    if old.get("quantity") != "0"
                    else None,
                    average_entry=old.get("average_entry"),
                )
                if stock_trim:
                    body["take_profit_attempts"] = take_profit_tokens
            updates[key] = body
        with transaction(self.database) as store:
            for key, body in updates.items():
                current = store.execute(
                    "SELECT body FROM positions WHERE identity=?", (key,)
                ).fetchone()
                if current and instant(json.loads(current["body"])["as_of"]) > now:
                    continue
                store.execute(
                    "INSERT OR REPLACE INTO positions VALUES (?, ?)",
                    (key, encode(body)),
                )
                store.execute(
                    "INSERT OR REPLACE INTO position_history VALUES (?, ?, ?)",
                    (key, body["as_of"], encode(body)),
                )
        return all(accounts_by_route.values()) if updates else None

    def record_manual_holdings(self, snapshot, reply, *, now):
        """Only the original tab's explicit structured user report is authority."""
        from .paper_public import PAPER_CODE

        if self.verify_reply is None or not self.verify_reply(reply):
            return False
        if (
            snapshot.get("schema") != "trend-v3-manual-holdings.v1"
            or snapshot.get("strategy") != "trend-v3"
            or snapshot.get("environment") != "SIMULATE"
            or snapshot.get("date") != self.session["date"]
            or not text(snapshot.get("account"))
            or not isinstance(snapshot.get("positions"), list)
        ):
            return False
        reported_at = instant(reply.get("timestamp")) or now
        if reported_at > now:
            return False
        prepared = []
        for row in snapshot["positions"]:
            qty, average = (
                decimal(row.get("quantity")),
                decimal(row.get("average_entry")),
            )
            if (
                row.get("market") != "CRYPTO"
                or row.get("product") != "crypto"
                or not isinstance(row.get("code"), str)
                or not PAPER_CODE.fullmatch(row["code"])
                or row.get("currency") not in {"USD", "HKD", "CNY"}
                or qty is None
                or qty < 0
                or average is not None
                and average < 0
            ):
                return False
            pnl = decimal(row.get("unrealized_pnl"))
            if (row.get("average_entry") is not None and average is None) or (
                row.get("unrealized_pnl") is not None and pnl is None
            ):
                return False
            row = row | {
                "quantity": str(qty),
                "average_entry": str(average) if average is not None else None,
                "unrealized_pnl": str(pnl) if pnl is not None else None,
            }
            key = fingerprint(
                ["manual", snapshot["account"], row["code"], row["currency"]]
            )
            prepared.append(
                (
                    key,
                    {
                        field: row.get(field)
                        for field in (
                            "code",
                            "market",
                            "product",
                            "currency",
                            "quantity",
                            "average_entry",
                            "unrealized_pnl",
                        )
                    }
                    | {
                        "source": "manual",
                        "source_session": self.session["id"],
                        "source_event": fingerprint(reply),
                        "as_of": reported_at.isoformat(),
                    },
                )
            )
        if len({key for key, body in prepared}) != len(prepared):
            return False
        with transaction(self.database) as store:
            plan = self.latest_plan(store)
            if plan is None or snapshot.get("report_version") != plan["report_version"]:
                return False
            for key, body in prepared:
                current = store.execute(
                    "SELECT body FROM positions WHERE identity=?", (key,)
                ).fetchone()
                if (
                    current
                    and instant(json.loads(current["body"])["as_of"]) > reported_at
                ):
                    return False
            for key, body in prepared:
                store.execute(
                    "INSERT OR REPLACE INTO positions VALUES (?, ?)",
                    (key, encode(body)),
                )
                store.execute(
                    "INSERT OR REPLACE INTO position_history VALUES (?, ?, ?)",
                    (key, body["as_of"], encode(body)),
                )
        return True

    def holdings_projection(self, store, plan, now):
        return project_holdings(
            store.execute("SELECT * FROM position_history"),
            plan["date"],
            plan["report_version"],
            now,
        )

    def unsubmitted_status(self, store, plan_id, line, now):
        approved = store.execute(
            "SELECT quantity FROM approvals WHERE plan = ? AND item = ?",
            (plan_id, line["item"]),
        ).fetchone()
        amount = quantity_decimal(approved["quantity"]) if approved else None
        if amount == 0:
            decision = self.decision(store, plan_id, line)
            if decision is not None and decision["reason"] == "ray_withdrawn":
                return self.outcome(line, "withdrawn", reason="ray_withdrawn")
            return self.outcome(line, "denied", reason="ray_denied")
        if now < instant(line["opens_at"]):
            reason = "waiting_for_open" if approved else "waiting_for_ray"
            return self.outcome(line, "pending", reason=reason)
        if late_trade_date(line, now):
            return self.outcome(line, "pending", reason="awaiting_late_confirmation")
        reason = "missed_open" if approved else "not_approved"
        return self.outcome(line, "skipped", reason=reason)

    @staticmethod
    def public_outcome(result):
        fields = ("code", "state", "filled", "remaining", "active", "reason")
        return {field: result[field] for field in fields} | {
            field: result[field]
            for field in ("direction", "action", "quantity", "approved")
            if field in result
        } | {"reconciled": result.get("reconciled")}
