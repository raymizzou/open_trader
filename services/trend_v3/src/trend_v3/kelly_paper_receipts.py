"""Convert corroborated paper order details into atomic Kelly ledger events."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Context, Decimal, localcontext
from hashlib import sha256
from pathlib import Path

from .kelly_demo import PARTIAL_IDENTITY, REPORT_REF
from .kelly_ledger import (
    Fill,
    RoundIdentity,
    _amount,
    _decimal_text,
    _Event,
    _timestamp,
    bind_held_exit_round,
)
from .kelly_paper_source import authorized_attempt, opening_group
from .paper_authority import HEX_DIGEST, private_bytes, strict_json
from .paper_entry import fingerprint
from .paper_evidence import BRIDGE_REPORT_SCHEMA, quantity_decimal, text
from .paper_exit import _opening_fill_chain
from .paper_futu import FutuPaperBroker
from .paper_hk_inverse import order_product

RECEIPT_SCHEMA = "trend-v3-kelly-receipts-v1"
DOCUMENT_SCHEMA = "trend-v3-kelly-document-v1"


def _utc_now():
    return datetime.now(UTC)


class DemoLedgerError(ValueError):
    """A formal paper command targeted the known fabricated fixture."""


def require_formal_ledger(db):
    if db.execute(
        """
        SELECT 1 FROM rounds
        WHERE report_ref = ?
           OR (account_key IN (?, 'fabricated-real') AND instrument_key GLOB 'mock-*')
        LIMIT 1
        """,
        (REPORT_REF, PARTIAL_IDENTITY.account_key),
    ).fetchone():
        raise DemoLedgerError("Select a separate official ledger; this is a demo.")


def _id(value):
    if not text(value) or value.strip() != value or len(value) > 200:
        raise ValueError("invalid broker identifier")
    return value


def _quantity(value, *, signed=False):
    if type(value) is not int or abs(value) > 2**53 or (not signed and value < 0):
        raise ValueError("invalid broker quantity")
    return value


def _binance_amount(value):
    if not isinstance(value, str):
        raise ValueError("Binance receipts require decimal strings")
    return _amount(value)


def _binance_quantity(value, *, signed=False):
    quantity = _binance_amount(value)
    if not signed and quantity < 0:
        raise ValueError("invalid Binance receipt quantity")
    return quantity


def _receipt_quantity(broker, value, *, signed=False):
    parse = _binance_quantity if broker == "Binance" else _quantity
    return parse(value, signed=signed)


def _require_binance_account(row):
    if (
        row["environment"] != "SIMULATE"
        or row["account_market"] != "CRYPTO"
        or row["currency"] != "USDT"
        or not HEX_DIGEST.fullmatch(_id(row["account_id"]))
    ):
        raise ValueError("receipt needs a verified Binance Demo simulation account")


@dataclass(frozen=True)
class ReceiptOrder:
    data: dict
    broker: str
    account: str
    id: str
    side: str
    quantity: int | Decimal
    filled: int | Decimal
    notional: Decimal
    state: str

    @classmethod
    def parse(cls, row):
        if set(row) - {
            "broker",
            "environment",
            "account_id",
            "account_market",
            "order_id",
            "code",
            "product",
            "currency",
            "side",
            "order_quantity",
            "state",
            "filled_quantity",
            "filled_notional",
            "deals",
            "checkpoints",
            "attempt",
            "opening_order_id",
            "position_before",
            "position_after",
        }:
            raise ValueError("unknown order evidence field")
        account_id = _id(row["account_id"])
        broker = row["broker"]
        if broker == "Binance":
            _require_binance_account(row)
            if row["product"] != "crypto":
                raise ValueError("Binance receipt must describe a crypto order")
            account = account_id
        elif (
            broker != "Futu"
            or row["environment"] != "SIMULATE"
            or not account_id.isascii()
            or not account_id.isdecimal()
            or not 0 < int(account_id)
            or str(int(account_id)) != account_id
        ):
            raise ValueError("receipt needs an explicit verified simulation account")
        else:
            account = FutuPaperBroker.account_identity(
                {"id": int(account_id), "trade_market": _id(row["account_market"])}
            )
        side = row["side"]
        quantity = _receipt_quantity(broker, row["order_quantity"])
        filled = _receipt_quantity(broker, row["filled_quantity"])
        notional = _amount(row["filled_notional"])
        state = row["state"]
        if (
            side not in {"buy", "sell"}
            or quantity <= 0
            or filled > quantity
            or (filled == 0 and notional != 0)
            or (filled > 0 and notional <= 0)
            or state not in {"active", "filled", "cancelled"}
            or (state == "filled") != (filled == quantity)
            or ("attempt" not in row and filled == 0)
        ):
            raise ValueError("invalid receipt order totals")
        return cls(
            row, broker, account, _id(row["order_id"]), side,
            quantity, filled, notional, state,
        )

    @property
    def anchor(self):
        return _id(self.data.get("opening_order_id", self.id))

    @property
    def ref(self):
        return f"{self.broker.lower()}-order/" + fingerprint([self.account, self.id])

    def matches_attempt_quantities(self, attempt):
        if self.broker == "Binance":
            return (
                self.quantity == quantity_decimal(attempt["quantity"])
                and self.filled == quantity_decimal(attempt["filled"])
            )
        return self.quantity == attempt["quantity"] and self.filled == attempt["filled"]

    def require_position(self, identity, line):
        if (
            self.account != identity.account_key
            or self.data["code"] != line["code"]
            or self.data["product"] != line["product"]
            or self.data["currency"] != identity.currency
        ):
            raise ValueError("receipt position does not match opening identity")

    def deals(self, multiplier, observed_at):
        if not isinstance(self.data["deals"], list):
            raise ValueError("invalid broker deals")
        fills = {}
        for item in self.data["deals"]:
            fields = set(item)
            if self.broker == "Binance":
                fields.discard("notional")
            if fields != {"deal_id", "quantity", "price", "executed_at"}:
                raise ValueError("invalid deal evidence fields")
            key = f"{self.broker.lower()}-deal/" + fingerprint(
                [self.account, _id(item["deal_id"])]
            )
            quantity = _receipt_quantity(self.broker, item["quantity"])
            price = _amount(item["price"])
            occurred = _timestamp(item["executed_at"])
            if not quantity or price <= 0 or occurred > observed_at:
                raise ValueError("invalid executed deal")
            notional = _amount(price * quantity * multiplier)
            if "notional" in item and _binance_amount(item["notional"]) != notional:
                raise ValueError("deal notional does not match quantity and price")
            fill = Fill(
                key,
                occurred,
                self.side,
                _decimal_text(quantity) if self.broker == "Binance" else str(quantity),
                notional,
                self.ref,
            )
            if fills.setdefault(key, fill) != fill:
                raise ValueError("conflicting broker deal")
        ordered = sorted(
            fills.values(), key=lambda fill: (fill.occurred_at, fill.event_key)
        )
        self.verify_cumulative(ordered)
        return ordered

    def verify_cumulative(self, fills):
        checkpoints = self.data.get("checkpoints", [])
        if not isinstance(checkpoints, list):
            raise ValueError("invalid order checkpoints")
        prefix = {0: Decimal(0)}
        quantity = Decimal(0) if self.broker == "Binance" else 0
        for fill in fills:
            parse = Decimal if self.broker == "Binance" else int
            next_quantity = quantity + parse(fill.quantity)
            prefix[next_quantity] = prefix[quantity] + fill.notional
            quantity = next_quantity
        previous_qty, previous_total = 0, Decimal(0)
        final = {"filled_quantity": self.filled, "filled_notional": self.notional}
        for check in [*checkpoints, final]:
            qty = (
                self.filled if check is final else
                _receipt_quantity(self.broker, check["filled_quantity"])
            )
            total = _amount(check["filled_notional"])
            if (
                qty > self.filled
                or qty < previous_qty
                or (qty == previous_qty and total != previous_total)
                or (qty > previous_qty and total <= previous_total)
                or (fills and prefix.get(qty) != total)
            ):
                raise ValueError(
                    "deal deltas do not match cumulative order checkpoints"
                )
            previous_qty, previous_total = qty, total
        if fills and quantity != self.filled:
            raise ValueError("executed deal quantity does not match broker order")


def _bind_order(order, snapshot):
    attempt, line, scope, earliest = authorized_attempt(order.data["attempt"], snapshot)
    entry = "buy" if line["direction"] == "long" else "sell"
    notional = attempt["filled_notional"]
    if order.broker == "Binance" and notional is None and not order.filled:
        notional = "0"
    if (
        order.id != attempt["order_id"]
        or order.account != scope["identity"]
        or order.data["account_market"] != scope["market"]
        or order.data["currency"] != scope["currency"]
        or order.data["code"] != line["code"]
        or order.data["product"] != line["product"]
        or not order.matches_attempt_quantities(attempt)
        or order.side != entry
        or order.state != attempt["state"]
        or _amount(notional) != order.notional
    ):
        raise ValueError("receipt does not match the official order")
    return attempt, line, earliest


def _receipt_opening_chain(attempt, attempts, plans):
    """Verify the consecutive attempt history through this receipt's order."""
    last = attempt["number"]
    if attempts.get(last) != attempt or last > len(attempts):
        return False
    openings = []
    for number in range(1, last + 1):
        row = attempts.get(number)
        if row is None:
            return False
        lines = plans[row["plan"]]["lines"]
        terms = next(
            (line for line in lines if line["item"] == row["item"]), None,
        )
        if terms is None:
            return False
        openings.append((row, terms))
    return _opening_fill_chain(openings, plans.get)


def _round_events(db, report, snapshot, orders, anchor, observed_at, evidence_root):
    root = orders[anchor]
    attempt, line, _ = _bind_order(root, snapshot)
    if "approved_fraction" in line and (
        line["direction"] == "short"
        or (line["product"] == "etf" and order_product(line) is None)
    ):
        raise ValueError("proportional opening requires manual settlement")
    earlier = {
        row["number"]: row
        for row in snapshot.attempts
        if row["economic_key"] == attempt["economic_key"]
        and row["item"] == attempt["item"]
    }
    filled = {
        number: quantity_decimal(row["filled"])
        if root.broker == "Binance" else row["filled"]
        for number, row in earlier.items()
    }
    if not _receipt_opening_chain(attempt, earlier, snapshot.plans) or any(
        filled[number] != 0
        or earlier[number]["state"] not in {"cancelled", "rejected"}
        for number in range(1, attempt["number"])
    ):
        raise ValueError(
            "opening receipt must cover the first filled authorized attempt"
        )
    exit_bindings = (snapshot.exits or {})
    links = [
        exit_bindings[order.data["attempt"]]
        for order in orders.values() if order.data.get("attempt") in exit_bindings
    ]
    if links:
        documented = {order.data.get("attempt") for order in orders.values()}
        for _, exit_line, *_ in links:
            origin = exit_line["origin"]
            required = (
                origin["open_fills"].keys() | origin.get("prior_exits", {}).keys()
            )
            if not required <= documented:
                raise ValueError(
                    "held exit receipt lacks verified entry or prior exits"
                )
    if (
        links or report.selection.get("schema") == BRIDGE_REPORT_SCHEMA
        or "daily_bridge" in report.selection
    ):
        from .kelly_report import _opening_label

        group, _, _ = _opening_label(report, line, evidence_root)
    else:
        group = opening_group(report, line)
    identity = RoundIdentity(
        root.account,
        "SIMULATE",
        line["code"],
        line["direction"],
        group,
        report.ref,
        line["currency"],
    )
    entries = []
    pending = False
    for order in orders.values():
        if order.broker != root.broker:
            raise ValueError("receipt round mixes brokers")
        order.require_position(identity, line)
        fills = order.deals(_amount(line["multiplier"]), observed_at)
        exit_binding = exit_bindings.get(order.data.get("attempt"))
        if exit_binding is not None:
            other, exit_line, scope, earliest, _, _ = exit_binding
            origin = exit_line["origin"]
            expected_side = "sell" if line["direction"] == "long" else "buy"
            if (
                origin["report"] != report.ref or origin["plan"] != attempt["plan"]
                or origin["attempt"] != attempt["token"] or origin["order"] != anchor
                or origin["group"] != group or order.anchor != anchor
                or other["order_id"] != order.id or other["state"] != order.state
                or not order.matches_attempt_quantities(other)
                or _amount(other["filled_notional"] or "0") != order.notional
                or order.side != expected_side or scope["identity"] != order.account
                or order.data["account_market"] != scope["market"]
                or any(
                    not _timestamp(earliest.isoformat()) <= f.occurred_at
                    <= _timestamp(exit_line["closes_at"]) for f in fills
                )
            ):
                raise ValueError("official exit receipt does not match the opening")
        elif "attempt" in order.data:
            other, _, earliest = _bind_order(order, snapshot)
            if (
                other["number"] < attempt["number"]
                or not _receipt_opening_chain(other, earlier, snapshot.plans)
                or any(
                    filled[number] is None
                    or (
                        filled[number] > 0
                        and (
                            earlier[number]["order_id"] not in orders
                            or orders[earlier[number]["order_id"]].data.get("attempt")
                            != earlier[number]["token"]
                        )
                    )
                    for number in range(attempt["number"], other["number"])
                )
            ):
                raise ValueError("additional attempt does not belong to the opening")
            closes = _timestamp(line["closes_at"])
            earliest = earliest.isoformat(timespec="microseconds")
            if fills and any(
                not _timestamp(earliest) <= f.occurred_at <= closes for f in fills
            ):
                raise ValueError("deal is outside the authorized execution window")
        elif (order.account, order.id) in snapshot.orders:
            raise ValueError("official order cannot act as a supplementary document")
        if order.filled and not fills:
            pending = True
        if fills:
            entries.append((fills[0].occurred_at, order, fills))
    if pending:
        return identity, [], True, links
    entries.sort(key=lambda item: item[0])
    if entries and entries[0][1] != root:
        raise ValueError("first deal does not belong to the opening order")

    position = Decimal(0) if root.broker == "Binance" else 0
    previous_time = None
    seen = set()
    for first_time, order, fills in entries:
        if previous_time and (not position or first_time <= previous_time):
            raise ValueError("position sequence is ambiguous or the position is closed")
        previous_time = fills[-1].occurred_at
        after = position + order.filled * (1 if order.side == "buy" else -1)
        if "attempt" not in order.data and (
            _receipt_quantity(root.broker, order.data["position_before"], signed=True)
            != position
            or _receipt_quantity(root.broker, order.data["position_after"], signed=True)
            != after
        ):
            raise ValueError("supplementary receipt does not prove position movement")
        if after < 0 if identity.direction == "long" else after > 0:
            raise ValueError("receipt crosses the opening position")
        keys = {fill.event_key for fill in fills}
        previous = {
            row[0]
            for row in db.execute(
                "SELECT event_key FROM trade_events WHERE receipt_ref=? "
                "AND event_type IN ('buy','sell')",
                (order.ref,),
            )
        }
        if keys & seen or not previous <= keys:
            raise ValueError("reused deal or stale order history")
        seen.update(keys)
        position = after
    return identity, entries, False, links


def _settle(db, ledger, round_id, identity, orders, settlement, anchor, observed_at):
    root = orders[anchor]
    if root.broker == "Binance":
        _settle_binance(db, ledger, round_id, identity, orders, settlement, observed_at)
        return
    if (
        settlement["currency"] != identity.currency
        or settlement["broker"] != "Futu"
        or settlement["environment"] != "SIMULATE"
        or settlement["account_id"] != root.data["account_id"]
        or settlement["account_market"] != root.data["account_market"]
        or not isinstance(settlement["fees"], dict)
    ):
        raise ValueError("settlement currency or fees are unverified")
    refs = {
        row[0]
        for row in db.execute(
            "SELECT DISTINCT receipt_ref FROM trade_events WHERE round_id=? "
            "AND event_type IN ('buy','sell')",
            (round_id,),
        )
    }
    fee_orders = {orders[id_].ref: orders[id_] for id_ in settlement["fees"]}
    if (
        refs != set(fee_orders)
        or not refs
        or any(order.state == "active" for order in fee_orders.values())
    ):
        raise ValueError("settlement lacks complete fees for the executed orders")
    total = _amount(sum(charge for charge, _ in settlement["fees"].values()))
    at = _timestamp(settlement["confirmed_at"])
    if at > observed_at:
        raise ValueError("settlement confirmation is in the future")
    fee_ref = "futu-fees/" + fingerprint(
        sorted((id_, identity) for id_, (_, identity) in settlement["fees"].items())
    )
    ledger._save_cash_event(
        db,
        round_id,
        _Event(
            "futu-cost/" + round_id,
            at,
            "adjustment",
            None,
            None,
            _decimal_text(-total),
            fee_ref,
        ),
    )
    ledger._save_cash_event(
        db,
        round_id,
        _Event("futu-settle/" + round_id, at, "settle", None, None, None, fee_ref),
    )


def _settle_binance(db, ledger, round_id, identity, orders, settlement, observed_at):
    account = identity.account_key
    anchor = settlement["opening_order_id"]
    if (
        settlement["broker"] != "Binance"
        or settlement["account_id"] != orders[anchor].account
        or settlement["account_id"] != account
        or identity.currency != "USDT"
    ):
        raise ValueError("settlement does not match the Binance round account")
    fill_times = dict(db.execute(
        "SELECT receipt_ref, MAX(occurred_at) FROM trade_events "
        "WHERE round_id=? AND event_type IN ('buy','sell') GROUP BY receipt_ref",
        (round_id,),
    ))
    fees = settlement["fees"]
    if (
        not fill_times
        or fill_times.keys() != {orders[order_id].ref for order_id in fees}
        or any(order.state == "active" for order in orders.values())
    ):
        raise ValueError("settlement lacks complete fees for the executed orders")
    opened_at, closed_at = db.execute(
        "SELECT opened_at, closed_at FROM rounds WHERE round_id=?", (round_id,),
    ).fetchone()
    at = _timestamp(settlement["confirmed_at"])
    if closed_at is None or not closed_at <= at <= observed_at:
        raise ValueError("settlement requires a confirmed closed round")
    settle_key = "binance-settle/" + round_id
    settle_row = db.execute(
        "SELECT occurred_at FROM trade_events WHERE round_id=? AND event_key=?",
        (round_id, settle_key),
    ).fetchone()
    settle_at = settle_row[0] if settle_row is not None else observed_at
    if not closed_at <= settle_at <= observed_at:
        raise ValueError("stored Binance settlement is outside the observed interval")
    existing_adj = dict(db.execute(
        "SELECT event_key, occurred_at FROM trade_events "
        "WHERE round_id=? AND event_type='adjustment'",
        (round_id,),
    ))
    adjustments = [
        _Event(
            "binance-commission/" + fingerprint([account, order_id]),
            fill_times[orders[order_id].ref], "adjustment", None, None,
            _decimal_text(-charge),
            "binance-fees/" + fingerprint([account, anchor, order_id]),
        )
        for order_id, charge in fees.items()
    ]
    for tran_id, occurred, amount, exchange_at in settlement["funding_fees"]:
        if (
            not opened_at <= occurred <= observed_at
            or occurred > at and settle_row is None
            or exchange_at is not None and (
                not opened_at < exchange_at <= closed_at or exchange_at > occurred
            )
        ):
            raise ValueError("invalid Binance funding timestamp")
        fund_key = "binance-funding/" + fingerprint([account, tran_id])
        first_seen = (
            observed_at if settle_row is not None and exchange_at is not None
            else occurred
        )
        adj_at = existing_adj.get(fund_key, first_seen)
        adjustments.append(_Event(
            fund_key, adj_at, "adjustment", None, None, _decimal_text(amount),
            "binance-funding-ref/" + fingerprint([account, anchor, tran_id]),
        ))
    if not existing_adj.keys() <= {event.event_key for event in adjustments}:
        raise ValueError(
            "settlement omits previously imported adjustments for this round"
        )
    for event in adjustments:
        ledger._save_cash_event(db, round_id, event)
    ledger._save_cash_event(db, round_id, _Event(
        settle_key, settle_at, "settle", None, None, None,
        "binance-settlement/" + fingerprint([account, anchor]),
    ))


def _pinned_bytes(proof, directory, checked):
    if set(proof) != {"file", "sha256"}:
        raise ValueError("receipt needs a pinned private document")
    name = _id(proof["file"])
    path = Path(name)
    if path.name != name or name in {".", ".."}:
        raise ValueError("receipt documents must be adjacent private files")
    if name not in checked:
        raw = private_bytes(directory / path)
        checked[name] = (sha256(raw).hexdigest(), raw)
    digest, raw = checked[name]
    if digest != proof["sha256"] or not raw:
        raise ValueError("receipt document digest does not match")
    return raw


def _document_row(binding, group, key, directory, checked):
    allowed = (
        {"proof", key, "attempt", "opening_order_id"}
        if group == "orders"
        else {"proof", key}
    )
    if set(binding) - allowed:
        raise ValueError("receipt bindings cannot supply broker facts")
    proof = binding["proof"]
    document = strict_json(_pinned_bytes(proof, directory, checked))
    if (
        document["schema"] != DOCUMENT_SCHEMA
        or document["source"] not in {"broker_export", "manual_document"}
        or document["original"]["file"] == proof["file"]
        or not isinstance(document[group], list)
    ):
        raise ValueError("invalid verified document")
    _pinned_bytes(document["original"], directory, checked)
    (row,) = [r for r in document[group] if r[key] == binding[key]]
    return row


def _verified_fee(order_id, fee, settlement, directory, checked):
    if isinstance(fee, str):
        charge = _amount(fee)
        if charge < 0:
            raise ValueError("invalid verified fee")
        return charge, _decimal_text(charge)
    if set(fee) != {"amount", "currency", "fx"}:
        raise ValueError("foreign fee requires documented FX")
    source, target = fee["currency"], settlement["currency"]
    if (
        source == target
        or not isinstance(source, str)
        or len(source) != 3
        or not source.isascii()
        or not source.isalpha()
        or not source.isupper()
    ):
        raise ValueError("foreign fee currency is unverified")
    amount = _amount(fee["amount"])
    conversion = _document_row(
        {"order_id": order_id, "proof": fee["fx"]},
        "fee_conversions",
        "order_id",
        directory,
        checked,
    )
    expected = {
        key: settlement[key]
        for key in (
            "opening_order_id",
            "broker",
            "environment",
            "account_id",
            "account_market",
        )
    } | {"order_id": order_id, "from_currency": source, "to_currency": target}
    if (
        set(conversion) != set(expected) | {"confirmed_at", "fee_amount", "rate"}
        or any(conversion[key] != value for key, value in expected.items())
        or _timestamp(conversion["confirmed_at"])
        != _timestamp(settlement["confirmed_at"])
        or _amount(conversion["fee_amount"]) != amount
    ):
        raise ValueError("FX document does not match the fee settlement")
    rate = _amount(conversion["rate"])
    if rate <= 0:
        raise ValueError("FX rate must be positive")
    with localcontext(Context(prec=80)):
        charge = _amount(_decimal_text(amount * rate))
    return charge, (source, target, _decimal_text(amount), _decimal_text(rate))


def _verified_settlement(settlement, directory, checked):
    expected = {
        "opening_order_id", "broker", "environment", "account_id", "account_market",
        "currency", "confirmed_at", "fees",
    }
    is_binance = settlement["broker"] == "Binance"
    if is_binance:
        expected.add("funding_fees")
    if set(settlement) != expected or not isinstance(settlement["fees"], dict):
        raise ValueError("invalid settlement evidence fields")
    if not is_binance:
        return settlement | {
            "fees": {
                id_: _verified_fee(id_, fee, settlement, directory, checked)
                for id_, fee in settlement["fees"].items()
            }
        }
    _require_binance_account(settlement)
    if not isinstance(settlement["funding_fees"], list):
        raise ValueError("invalid Binance funding evidence")
    funding = {}
    funding_fields = {"tran_id", "occurred_at", "amount"}
    for item in settlement["funding_fees"]:
        if not isinstance(item, dict) or set(item) - {"exchange_at"} != funding_fields:
            raise ValueError("invalid Binance funding event")
        tran_id = _id(item["tran_id"])
        if tran_id in funding:
            raise ValueError("duplicate Binance funding event")
        funding[tran_id] = (
            tran_id, _timestamp(item["occurred_at"]), _binance_amount(item["amount"]),
            _timestamp(item["exchange_at"]) if "exchange_at" in item else None,
        )
    return settlement | {
        "fees": {id_: _binance_amount(fee) for id_, fee in settlement["fees"].items()},
        "funding_fees": list(funding.values()),
    }


def sync_receipts(ledger, report, snapshot, payload, directory, *, evidence_root=None):
    if (
        set(payload) != {"schema", "orders", "settlements"}
        or payload["schema"] != RECEIPT_SCHEMA
        or not isinstance(payload["orders"], list)
        or not isinstance(payload["settlements"], list)
    ):
        raise ValueError("invalid receipt package")
    rounds = {}
    settlements = {}
    checked = {}
    for binding in payload["orders"]:
        row = _document_row(binding, "orders", "order_id", directory, checked)
        if set(row) & {"attempt", "opening_order_id"}:
            raise ValueError("broker document cannot supply report bindings")
        order = ReceiptOrder.parse(
            row
            | {k: binding[k] for k in ("attempt", "opening_order_id") if k in binding}
        )
        orders = rounds.setdefault(order.anchor, {})
        if orders.setdefault(order.id, order) != order:
            raise ValueError("conflicting order in receipt package")
    for binding in payload["settlements"]:
        settlement = _document_row(
            binding, "settlements", "opening_order_id", directory, checked
        )
        anchor = _id(settlement["opening_order_id"])
        settlement = _verified_settlement(settlement, directory, checked)
        if (
            anchor not in rounds
            or settlements.setdefault(anchor, settlement) != settlement
        ):
            raise ValueError("unbound or conflicting settlement")
    pending = 0
    observed_at = _timestamp(_utc_now().isoformat())
    with localcontext(Context(prec=64)), ledger._write() as db:
        require_formal_ledger(db)
        prepared = []
        for anchor, orders in rounds.items():
            identity, entries, missing, links = _round_events(
                db, report, snapshot, orders, anchor, observed_at, evidence_root
            )
            if missing:
                if anchor in settlements:
                    raise ValueError("settlement requires confirmed deals")
                pending += 1
            if entries:
                prepared.append((entries[0][0], anchor, identity, entries, links))
            elif anchor in settlements:
                raise ValueError("settlement requires a confirmed round")
        prepared.sort(key=lambda item: (item[0], item[1]))
        for _, anchor, identity, entries, links in prepared:
            round_id = None
            for _, _, fills in entries:
                for fill in fills:
                    actual = ledger._save_fill(db, identity, fill)
                    if round_id is not None and round_id != actual:
                        raise ValueError("deal does not belong to the opening round")
                    round_id = actual
            if {f.event_key for _, _, fills in entries for f in fills} != {
                row[0]
                for row in db.execute(
                    "SELECT event_key FROM trade_events WHERE round_id=? "
                    "AND event_type IN ('buy','sell')",
                    (round_id,),
                )
            }:
                raise ValueError(
                    "package omits previously imported deals for this round"
                )
            closes = [
                link for link in links
                if not (
                    link[1].get("product") == "crypto" and (
                        link[1].get("exit_kind") == "trim-third"
                        or link[0]["state"] == "cancelled" and link[4] is None
                    )
                )
            ]
            if len(closes) > 1:
                raise ValueError("conflicting official exit bindings")
            if closes:
                (attempt, line, _, _, flat_at, exit_report), = closes
                if anchor in settlements and (
                    flat_at is None
                    or _timestamp(flat_at.isoformat())
                    > _timestamp(settlements[anchor]["confirmed_at"])
                ):
                    raise ValueError("held exit requires verified flat inventory")
                if line.get("product") != "crypto" or db.execute(
                    "SELECT closed_at FROM rounds WHERE round_id=?", (round_id,),
                ).fetchone()[0] is not None:
                    bind_held_exit_round(
                        db, round_id, line, attempt["token"], exit_report,
                    )
            elif links and anchor in settlements:
                raise ValueError("held exit requires verified flat inventory")
            if anchor in settlements:
                _settle(
                    db,
                    ledger,
                    round_id,
                    identity,
                    rounds[anchor],
                    settlements[anchor],
                    anchor,
                    observed_at,
                )
    return pending
