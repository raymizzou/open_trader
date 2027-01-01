"""Size and validate paper entries across the configured simulation accounts."""

import json
import re
from collections import defaultdict
from decimal import Decimal, localcontext

from .paper_evidence import (
    decimal,
    format_quantity,
    instant,
    is_integer_step,
    quantity_decimal,
    step_size_for,
    text,
)
from .paper_hk_inverse import order_product
from .paper_store import execution_line

ENTRY_FRACTION = Decimal("0.02")
EXPOSURE_CODE = re.compile(
    r"(?:(?:SH|SZ)\.[0-9]{6}|HK\.[0-9]{5}|US\.[A-Z0-9]{1,12}(?:[.-][A-Z0-9]{1,6})?)",
)
EXPOSURE_DETAILS = {
    "valuation": "{owner}持仓市值读不到",
    "price": "{subject}有未成交委托没有价格，算不出占用金额",
    "quantity": "{subject}有未成交委托的数量读不到",
    "reservation": "{owner}程序委托记录对不上",
}
PROGRAM_ORDER_TOKEN = re.compile(r"TV3[0-9a-f]{25}")
# Present unresolved orders before verified orders, then existing holdings.
BUSY_REASONS = {
    "orders": "instrument_order_reconciliation_pending",
    "working_order": "instrument_working_order",
    "positions": "instrument_position",
    "confirmed_fill": "instrument_confirmed_fill",
    "reserved": "instrument_reserved",
}


class PortfolioUnknown(ValueError):
    """A budget cannot be proven from the available executions and account data."""

    def __init__(self, reason, *, detail=None, code=None):
        super().__init__(reason)
        self.detail = detail
        self.code = (
            code if isinstance(code, str) and EXPOSURE_CODE.fullmatch(code) else ""
        )


def _exposure(detail, code=None):
    return PortfolioUnknown("portfolio_exposure_unverified", detail=detail, code=code)


def _order_direction(side):
    if side in ("BUY", "BUY_BACK"):
        return "BUY"
    return "SELL" if side == "SELL" else None


def _closing_groups(account):
    holdings, orders = defaultdict(list), defaultdict(list)
    for item in account["positions"]:
        code, amount = item.get("code"), decimal(item.get("quantity"))
        if not text(code) or not amount or item.get("currency") != account["currency"]:
            continue
        side = item.get("position_side")
        if "position_side" not in item and "crypto" in (account.get("products") or ()):
            side = "LONG" if amount > 0 else "SHORT"
        if side == "LONG" and amount > 0:
            holdings[code, "SELL"].append(amount)
        elif side == "SHORT":
            holdings[code, "BUY"].append(amount.copy_abs())
    for item in account["orders"]:
        code, amount = item.get("code"), decimal(item.get("quantity"))
        side = _order_direction(item.get("side"))
        if text(code) and amount is not None and amount > 0 and side in ("BUY", "SELL"):
            orders[code, side].append(amount)
    return {
        key: decimal_difference(decimal_sum(holdings.get(key, ())), decimal_sum(sizes))
        for key, sizes in orders.items()
    }


class Portfolio:
    def __init__(self, accounts):
        if not isinstance(accounts, dict) or not accounts:
            raise PortfolioUnknown("account_or_size_unverified")
        self.accounts = accounts
        self.net = {}
        self.cash = {}
        self.footprints = defaultdict(list)
        self.order_ids = set()
        self.active_orders = set()
        self.unpriced_orders = {}
        self.closing_orders = {}
        self.priced_orders = set()
        self.closing_capacity = {}
        self.gross = defaultdict(Decimal)
        self.currency_gaps = set()
        for name, account in accounts.items():
            net, cash = (
                decimal(account.get("net_value")),
                decimal(account.get("available")),
            )
            currency = account.get("currency")
            if (
                account.get("environment") != "SIMULATE"
                or not text(currency)
                or not text(account.get("identity"))
                or net is None
                or net <= 0
                or cash is None
                or cash < 0
                or not isinstance(account.get("positions"), list)
                or not isinstance(account.get("orders"), list)
            ):
                raise PortfolioUnknown("account_or_size_unverified")
            self.net[name] = net
            self.cash[name] = cash
            for item in account["positions"]:
                self.observe(name, item, "positions")
            closing = _closing_groups(account)
            for item in account["orders"]:
                self.observe(name, item, "orders", closing=closing)

    def observe(self, name, item, kind, *, closing=None):
        value, amount = decimal(item.get("notional")), decimal(item.get("quantity"))
        currency, code = item.get("currency"), item.get("code")
        if amount is None or (amount <= 0 and kind == "orders"):
            raise _exposure("valuation" if kind == "positions" else "quantity", code)
        if not text(code):
            raise _exposure("valuation" if kind == "positions" else "reservation")
        if not amount and kind == "positions":
            return
        active = kind == "orders" and item.get("state") == "active"
        token, order = item.get("token"), item.get("id")
        key = (name, order, code, token if text(token) else None)
        group = (code, _order_direction(item.get("side")))
        remaining = closing.get(group, -1) if closing else -1
        closes = active and remaining >= 0
        priced = value is not None and (value > 0 or kind == "positions" and value == 0)
        if key in self.closing_orders or key in self.unpriced_orders or (
            key in self.priced_orders and (closes or not priced)
        ):
            raise _exposure("reservation", code)
        if currency != self.accounts[name]["currency"]:
            self.currency_gaps.add(name)
        elif closes:
            self.closing_orders[key] = (currency, amount, value)
            self.closing_capacity[(self.accounts[name]["identity"], *group)] = remaining
            # A program market order still needs a matching stored attempt.
            if not priced and text(token) and PROGRAM_ORDER_TOKEN.fullmatch(token):
                self.unpriced_orders[key] = (currency, amount, False)
        elif priced:
            # A known zero valuation contributes no exposure but remains a holding.
            self.gross[name] = decimal_sum((self.gross[name], value))
            if kind == "orders":
                self.priced_orders.add(key)
        elif kind == "orders" and text(token) and text(order):
            self.unpriced_orders[key] = (currency, amount, not active)
        else:
            raise _exposure("price" if kind == "orders" else "valuation", code)
        footprint = "working_order" if active else kind
        self.footprints[code].append((name, amount.copy_abs(), footprint))
        if kind == "orders" and order:
            self.order_ids.add((name, order, code))
            if active and text(token):
                self.active_orders.add(key)

    def reserve(self, row, quantity, kind="reserved", *, debit=True):
        name, code = row["account"], row["code"]
        quantity = quantity_decimal(quantity)
        if (
            name not in self.accounts
            or row["currency"] != self.accounts[name]["currency"]
            or self.accounts[name]["identity"] != row["account_identity"]
        ):
            raise PortfolioUnknown("portfolio_account_unverified")
        if quantity is None or quantity <= 0:
            raise PortfolioUnknown("account_or_size_unverified")
        value = decimal_product(unit_notional(row), quantity)
        if debit:
            self.cash[name] = decimal_difference(self.cash[name], value)
        self.gross[name] = decimal_sum((self.gross[name], value))
        self.footprints[code].append((name, quantity, kind))

    def quantity(
        self, row, *, previous_fills=0, previous_notional=None, approved_quantity=None
    ):
        name, code = row["account"], row["code"]
        account = self.accounts.get(name, {})
        previous = quantity_decimal(previous_fills)
        step = step_size_for(row)
        approved = quantity_decimal(approved_quantity)
        spent = decimal(previous_notional) if previous_notional is not None else None
        if (
            row["market"] not in account.get("markets", [])
            or row["product"] not in account.get("products", [])
            or account.get("currency") != row["currency"]
            or row["account_identity"] != account.get("identity")
            or previous is None
            or previous < 0
            or step is None
            or (
                previous_notional is not None
                and (isinstance(previous_notional, bool) or spent is None or spent < 0)
            )
            or (
                approved_quantity is not None
                and (
                    approved is None or approved <= 0
                    or not is_step_multiple(approved, step)
                )
            )
        ):
            return 0, "account_or_size_unverified"
        if name in self.currency_gaps:
            return 0, "portfolio_currency_unverified"
        holdings = self.footprints.get(code, [])
        position_size = decimal_sum(
            amount for _, amount, kind in holdings if kind == "positions"
        )
        if (
            any(
                alias != name or kind not in {"positions", "confirmed_fill"}
                for alias, _, kind in holdings
            )
            or position_size > previous
            or (holdings and previous == 0)
        ):
            kinds = {kind for _, _, kind in holdings}
            reason = next(
                (label for kind, label in BUSY_REASONS.items() if kind in kinds),
                "instrument_busy",
            )
            return 0, reason
        unit = unit_notional(row)
        inverse = order_product(row)
        entry_fraction = inverse.entry_fraction if inverse else ENTRY_FRACTION
        spent_notional = spent if spent is not None else decimal_product(previous, unit)
        limits = (
            decimal_difference(
                decimal_product(self.net[name], entry_fraction),
                spent_notional,
            ),
            self.cash[name],
            decimal_difference(self.net[name], self.gross[name]),
        )
        if approved is not None:
            required = decimal_product(unit, approved)
            for limit, reason in zip(
                limits,
                (
                    "approved_size_exceeds_entry_budget",
                    "approved_size_exceeds_available_funds",
                    "approved_size_exceeds_exposure",
                ),
                strict=True,
            ):
                if limit < required:
                    return 0, reason
        budget = min(limits)
        step_cost = decimal_product(unit, step)
        if budget < step_cost:
            if "approved_fraction" in row:
                if limits[1] < step_cost:
                    return 0, "approved_size_exceeds_available_funds"
                if limits[2] < step_cost:
                    return 0, "approved_size_exceeds_exposure"
                return 0, "approval_below_round_lot"
            return 0, "account_or_size_unverified"
        steps = min(step_count(budget, step_cost), step_count(Decimal(2**53), step))
        sized = decimal_product(Decimal(steps), step)
        return (
            int(sized) if is_integer_step(row) else Decimal(format_quantity(sized)),
            None,
        )


def decimal_product(left, right):
    with localcontext() as context:
        context.prec = len(left.as_tuple().digits) + len(right.as_tuple().digits)
        return left * right


def decimal_sum(amounts):
    values = [value for value in amounts if value != 0]
    if not values:
        return Decimal(0)
    # Allocate room for all fractional digits and a carry across the terms.
    places = min(value.as_tuple().exponent for value in values)
    highest = max(value.adjusted() for value in values)
    with localcontext() as context:
        context.prec = highest - places + 1 + len(str(len(values)))
        return sum(values, Decimal(0))


def decimal_difference(left, right):
    return decimal_sum((left, right.copy_negate()))


def _step_ratio(amount, step):
    numerator, denominator = amount.as_integer_ratio()
    step_numerator, step_denominator = step.as_integer_ratio()
    return numerator * step_denominator, denominator * step_numerator


def step_count(amount, step):
    numerator, denominator = _step_ratio(amount, step)
    return numerator // denominator


def is_step_multiple(amount, step):
    numerator, denominator = _step_ratio(amount, step)
    return numerator % denominator == 0


def unit_notional(row):
    return decimal_product(Decimal(row["reference_price"]), Decimal(row["multiplier"]))


def existing_reservations(
    store, portfolio, now, *, ignored_accounts=(), ignore_attempt=None,
):
    rows = store.execute(
        """SELECT attempts.*, plans.body, attempt_dispatches.reference_price
           FROM attempts
           JOIN plans ON plans.id = attempts.plan
           LEFT JOIN attempt_dispatches ON attempt_dispatches.token = attempts.token
           WHERE attempts.state IN ('active', 'unknown')
           OR attempts.filled IS NOT NULL"""
    )
    for attempt in rows:
        pending = attempt["state"] in {"active", "unknown"}
        raw_filled = attempt["filled"]
        filled = Decimal(0) if raw_filled is None else quantity_decimal(raw_filled)
        quantity = quantity_decimal(attempt["quantity"])
        invalid_size = (
            quantity is None or quantity <= 0
            or filled is None or not 0 <= filled <= quantity
        )
        if not invalid_size and not pending and filled == 0:
            continue
        if invalid_size and not ignored_accounts and ignore_attempt is None:
            raise _exposure("reservation")
        plan = json.loads(attempt["body"])
        matching = [line for line in plan["lines"] if line["item"] == attempt["item"]]
        if len(matching) != 1:
            raise _exposure("reservation")
        (row,) = matching
        execution = execution_line(store, plan, row, attempt)
        if execution is None:
            raise _exposure("reservation", row.get("code"))
        plan, row = execution
        if row["account"] in ignored_accounts or (
            ignore_attempt is not None and ignore_attempt(plan, row)
        ):
            continue
        if invalid_size:
            raise _exposure("reservation", row.get("code"))
        if attempt["reference_price"] is not None:
            row["reference_price"] = attempt["reference_price"]
        positions = portfolio.footprints.get(row["code"], [])
        has_position = any(
            alias == row["account"] and kind == "positions"
            for alias, _, kind in positions
        )
        has_order = (
            row["account"],
            attempt["order_id"],
            row["code"],
        ) in portfolio.order_ids
        key = (row["account"], attempt["order_id"], row["code"], attempt["token"])
        closing = portfolio.closing_orders.get(key)
        if any(
            other != key and other[0] == key[0] and (
                (key[1] is not None and other[1:3] == key[1:3]) or other[3] == key[3]
            )
            for other in portfolio.closing_orders
        ):
            raise _exposure("reservation", row["code"])
        unpriced = portfolio.unpriced_orders.pop(key, None)
        if record := (unpriced or closing):
            currency, amount, _ = record
            if currency != row["currency"] or not 0 < amount <= quantity:
                raise _exposure("reservation", row["code"])
        action = row.get("action")
        if action in ("exit-long", "exit-short"):
            if pending and not has_order:
                remaining = decimal_difference(quantity, filled)
                close_side = "SELL" if action == "exit-long" else "BUY"
                group = (row.get("account_identity"), row["code"], close_side)
                if group in portfolio.closing_capacity:
                    spare = decimal_difference(
                        portfolio.closing_capacity[group], remaining,
                    )
                    if spare < 0:
                        raise _exposure("reservation", row["code"])
                    portfolio.closing_capacity[group] = spare
                portfolio.footprints[row["code"]].append((
                    row["account"], remaining, "orders",
                ))
            continue
        expired = (
            attempt["state"] == "unknown" and "approved_fraction" in row
            and row["product"] in {"stock", "etf"} and now >= instant(row["closes_at"])
            and key not in portfolio.active_orders
        )
        if closing and closing[2] is not None and closing[2] > 0:
            name = row["account"]
            portfolio.gross[name] = decimal_sum((portfolio.gross[name], closing[2]))
        elif unpriced or closing:
            if not expired:
                portfolio.reserve(row, amount, debit=bool(unpriced and unpriced[2]))
        if expired and not has_order:
            portfolio.footprints[row["code"]].append((
                row["account"], decimal_difference(quantity, filled), "orders",
            ))
        if pending and not has_order and not expired:
            remaining = (
                decimal_difference(quantity, filled) if has_position else quantity
            )
            if remaining:
                portfolio.reserve(row, remaining, "orders")
            else:
                portfolio.footprints[row["code"]].append(
                    (row["account"], remaining, "orders")
                )
        elif filled and not has_position and (
            expired or now < instant(row["closes_at"])
        ):
            portfolio.reserve(row, filled, "confirmed_fill", debit=False)
    if portfolio.unpriced_orders:
        _, _, code, token = next(iter(portfolio.unpriced_orders))
        detail = "reservation" if PROGRAM_ORDER_TOKEN.fullmatch(token) else "price"
        raise _exposure(detail, code)
