"""Collect verified Binance Demo USDT perpetual receipts using signed GETs."""

import fcntl
import json
import os
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from decimal import Context, Decimal, localcontext
from hashlib import sha256
from pathlib import Path
from stat import S_IMODE

from .binance_demo_probe import (
    DEFAULT_CREDENTIALS_PATH,
    DemoCredentials,
    redact_payload,
)
from .kelly_ledger import _amount, _decimal_text, _timestamp
from .kelly_paper_receipts import (
    DOCUMENT_SCHEMA,
    RECEIPT_SCHEMA,
    _receipt_opening_chain,
)
from .kelly_paper_source import (
    authorized_attempt,
    frozen_report,
    held_exit_attempts,
    read_execution,
    report_execution,
)
from .paper_authority import read_json, require_private_dir, strict_json
from .paper_binance import (
    FUTURES_DEMO_BASE_URL,
    BinanceDemoBroker,
    _order_state,
    canonical_crypto_code,
    normalize_binance_symbol,
    validate_futures_demo_url,
)
from .paper_evidence import quantity_decimal
from .paper_exit import EXIT_ACTIONS
from .paper_report import atomic_private

_PAGE_SIZE = 1000
_MAX_TRADE_WINDOW_MS = 7 * 24 * 60 * 60 * 1000 - 1
_ORDER_STATES = {"active", "filled", "cancelled"}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _utc_now():
    return datetime.now(UTC)


def _utc_ms(ms):
    return (_EPOCH + timedelta(milliseconds=ms)).isoformat(timespec="microseconds")


def _natural(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    raise ValueError("invalid Binance receipt identifier or time")


def _order_attempts(execution_db, root, report, account):
    openings = defaultdict(list)
    history = defaultdict(dict)
    with read_execution(execution_db) as (db, schemas):
        snapshot = report_execution(db, schemas, report)
        for attempt in snapshot.attempts:
            key = (attempt["economic_key"], attempt["item"])
            history[key][attempt["number"]] = attempt
            if not attempt["order_id"] or attempt["state"] not in _ORDER_STATES:
                continue
            plan = snapshot.plans[attempt["plan"]]
            (line,) = [
                line for line in plan["lines"] if line["item"] == attempt["item"]
            ]
            if (
                line.get("product") == "crypto"
                and line["account_identity"] == account
                and line.get("action") not in EXIT_ACTIONS
            ):
                authorized_attempt(attempt["token"], snapshot)
                openings[key].append((attempt, line))

        tokens = set()
        for row in db.execute(
            """SELECT attempts.token, attempts.item, plans.body FROM attempts
               JOIN plans ON plans.id=attempts.plan
               WHERE attempts.state IN ('active', 'filled', 'cancelled')
                 AND attempts.order_id IS NOT NULL"""
        ):
            (line,) = [
                line
                for line in strict_json(row["body"])["lines"]
                if line["item"] == row["item"]
            ]
            if (
                line.get("product") == "crypto"
                and line.get("action") in EXIT_ACTIONS
                and line["account_identity"] == account
                and line["origin"]["report"] == report.ref
            ):
                tokens.add(row["token"])
        exits = held_exit_attempts(db, schemas, root.resolve(), report, tokens)

    rounds = {}
    for key, entries in openings.items():
        entries.sort(key=lambda entry: entry[0]["number"])
        if not _receipt_opening_chain(entries[-1][0], history[key], snapshot.plans):
            raise ValueError("Binance opening attempts do not share a verified chain")
        anchor = None
        for attempt, line in entries:
            order_id = attempt["order_id"]
            if anchor is None and (quantity_decimal(attempt["filled"]) or 0) > 0:
                anchor = order_id
            rounds.setdefault(anchor or order_id, []).append((attempt, line, None))
    for attempt, line, _scope, _earliest, flat_at, _report_ref in exits.values():
        if line["origin"]["order"] not in rounds:
            raise ValueError("exit receipt has no collected opening order")
        rounds[line["origin"]["order"]].append((attempt, line, flat_at))
    return rounds


class _ReceiptReader:
    def __init__(self, client):
        self.client = client
        self.base = validate_futures_demo_url(FUTURES_DEMO_BASE_URL)
        self.responses = []

    def sync_clock(self):
        local_clock = self.client.clock_ms
        before = local_clock()
        response, _ = self.client.public_request("GET", self.base, "/fapi/v1/time")
        offset = _natural(response["serverTime"]) - (before + local_clock()) // 2
        self.client.clock_ms = lambda: local_clock() + offset
        self.responses.append({"endpoint": "/fapi/v1/time", "response": response})

    def get(self, endpoint, params):
        response, _ = self.client.signed_request("GET", self.base, endpoint, params)
        self.responses.append({"endpoint": endpoint, "response": response})
        return response

    def page(self, endpoint, params):
        rows = self.get(endpoint, params | {"limit": str(_PAGE_SIZE)})
        if (
            not isinstance(rows, list)
            or len(rows) > _PAGE_SIZE
            or not all(isinstance(row, dict) for row in rows)
        ):
            raise ValueError("invalid Binance receipt page")
        return rows

    def window(self, endpoint, params, start, end):
        rows = self.page(
            endpoint,
            params
            | {
                "startTime": str(start),
                "endTime": str(end),
            },
        )
        if len(rows) < _PAGE_SIZE:
            for row in rows:
                yield row, start, end
            return
        # Subdivide without losing timestamps that appear more than once.
        if start == end:
            raise ValueError("Binance receipt page is truncated within a millisecond")
        middle = (start + end) // 2
        yield from self.window(endpoint, params, start, middle)
        yield from self.window(endpoint, params, middle + 1, end)

    def trades(self, symbol, order_id, start, end):
        params = {"symbol": symbol, "orderId": order_id}
        deals = {}
        while start <= end:
            last = min(start + _MAX_TRADE_WINDOW_MS, end)
            for row, first_ms, last_ms in self.window(
                "/fapi/v1/userTrades",
                params,
                start,
                last,
            ):
                trade_id = _natural(row["id"])
                if (
                    str(_natural(row["orderId"])) != order_id
                    or row["symbol"] != symbol
                    or row["commissionAsset"] != "USDT"
                    or not first_ms <= _natural(row["time"]) <= last_ms
                    or deals.setdefault(trade_id, row) != row
                ):
                    raise ValueError("Binance deal identity does not match the order")
            start = last + 1
        return list(deals.values())

    def income(self, symbol, kind, start, end):
        return [
            row
            for row, _, _ in self.window(
                "/fapi/v1/income",
                {"symbol": symbol, "incomeType": kind},
                start,
                end,
            )
        ]

    def order(self, attempt, line, account):
        symbol = normalize_binance_symbol(line["code"])
        order_id = attempt["order_id"]
        row = self.get("/fapi/v1/order", {"symbol": symbol, "orderId": order_id})
        quantity = _amount(row["origQty"])
        executed = _amount(row["executedQty"])
        notional = _amount(row["cumQuote"])
        state = _order_state(row["status"], executed, quantity)
        created_ms = _natural(row["time"])
        updated_ms = _natural(row.get("updateTime", created_ms))
        is_exit = line.get("action") in EXIT_ACTIONS
        side = "SELL" if (line["direction"] == "long") == is_exit else "BUY"
        if (
            canonical_crypto_code(symbol) != line["code"]
            or str(_natural(row["orderId"])) != order_id
            or row["clientOrderId"] != attempt["token"]
            or row["symbol"] != symbol
            or row["side"] != side
            or row.get("type") != "MARKET"
            or row.get("positionSide") != "BOTH"
            or row.get("reduceOnly", False) is not is_exit
            or updated_ms < created_ms
            or state != attempt["state"]
            or executed != quantity_decimal(attempt["filled"])
            or quantity != quantity_decimal(attempt["quantity"])
            or quantity <= 0
            or notional != _amount(attempt["filled_notional"] or "0")
        ):
            raise ValueError(
                "Binance order receipt does not match the official attempt"
            )

        trades = self.trades(
            symbol,
            order_id,
            max(0, created_ms - 60_000),
            updated_ms + 60_000,
        )
        deals = []
        filled = Decimal(0)
        cumulative = Decimal(0)
        for fill in trades:
            price, qty = _amount(fill["price"]), _amount(fill["qty"])
            quote = price * qty
            if (
                price <= 0
                or qty <= 0
                or fill.get("side") != side
                or fill.get("positionSide") != "BOTH"
                or _amount(fill.get("quoteQty")) != quote
            ):
                raise ValueError("invalid Binance One-Way trade receipt")
            filled += qty
            cumulative += quote
            deals.append(
                {
                    "deal_id": str(_natural(fill["id"])),
                    "executed_at": _utc_ms(_natural(fill["time"])),
                    "quantity": _decimal_text(qty),
                    "price": _decimal_text(price),
                }
            )
        if filled != executed or cumulative != notional:
            raise ValueError("Binance trades do not reconcile to the order totals")
        deals.sort(key=lambda fill: (fill["executed_at"], fill["deal_id"]))
        return {
            "broker": "Binance",
            "environment": "SIMULATE",
            "account_id": account,
            "account_market": "CRYPTO",
            "order_id": order_id,
            "code": line["code"],
            "product": "crypto",
            "currency": "USDT",
            "side": side.lower(),
            "order_quantity": _decimal_text(quantity),
            "state": state,
            "filled_quantity": _decimal_text(executed),
            "filled_notional": _decimal_text(notional),
            "deals": deals,
        }, trades


def _commissions(trades, income, symbol):
    matched = {
        str(_natural(fill["id"])): [] for fills in trades.values() for fill in fills
    }
    unique = {}
    for row in income:
        trade_id = str(row.get("tradeId"))
        if trade_id not in matched:
            continue
        tran_id = str(_natural(row["tranId"]))
        if (
            row.get("symbol") != symbol
            or row.get("incomeType") != "COMMISSION"
            or row.get("asset") != "USDT"
        ):
            raise ValueError("invalid Binance commission transaction")
        if tran_id in unique:
            if unique[tran_id] != row:
                raise ValueError("conflicting Binance commission transaction")
            continue
        unique[tran_id] = row
        matched[trade_id].append(_amount(row["income"]))
    fees = {}
    for order_id, fills in trades.items():
        if not fills:
            continue
        total = Decimal(0)
        for fill in fills:
            charge = _amount(fill["commission"])
            records = matched[str(_natural(fill["id"]))]
            if (not records and charge != 0) or (records and records != [-charge]):
                raise ValueError("Binance trade commission could not be corroborated")
            total += charge
        fees[order_id] = _decimal_text(total)
    return fees


def _funding_fees(income, symbol, first, last):
    transactions = {}
    for row in income:
        occurred = _natural(row["time"])
        if not first < occurred <= last:
            continue
        if not row.get("symbol"):
            raise ValueError("Binance funding currency pair is missing")
        if row["symbol"] != symbol:
            continue
        if row.get("asset") != "USDT" or row.get("incomeType") != "FUNDING_FEE":
            raise ValueError("invalid Binance funding currency or type")
        tran_id = str(_natural(row["tranId"]))
        if transactions.setdefault(tran_id, row) != row:
            raise ValueError("conflicting Binance funding transaction")
    return [
        {
            "tran_id": tran_id,
            "exchange_at": _utc_ms(_natural(row["time"])),
            "amount": _decimal_text(_amount(row["income"])),
        }
        for tran_id, row in sorted(
            transactions.items(),
            key=lambda item: (_natural(item[1]["time"]), item[0]),
        )
    ]


def _settlement(reader, anchor, symbol, trades, account, flat_at, observed):
    times = [_natural(fill["time"]) for fills in trades.values() for fill in fills]
    first, last = min(times), max(times)
    min_confirmed = max(
        _utc_ms(last),
        _timestamp(flat_at.isoformat()) if flat_at else "",
    )
    if min_confirmed > observed:
        raise ValueError("Binance flat observation is in the future")
    commissions = reader.income(symbol, "COMMISSION", max(0, first - 5000), last + 5000)
    funding = reader.income(symbol, "FUNDING_FEE", first, last)
    try:
        fees = _commissions(trades, commissions, symbol)
        funding_fees = _funding_fees(funding, symbol, first, last)
    except (KeyError, TypeError, ValueError):
        # Preserve the verified fills even when financial evidence is incomplete.
        return None
    return {
        "opening_order_id": anchor,
        "broker": "Binance",
        "environment": "SIMULATE",
        "account_id": account,
        "account_market": "CRYPTO",
        "currency": "USDT",
        "confirmed_at": observed,
        "min_confirmed": min_confirmed,
        "fees": fees,
        "funding_fees": funding_fees,
    }


def _prior_settlements(path, account):
    try:
        previous = read_json(path)
    except FileNotFoundError:
        return {}
    if previous["schema"] != DOCUMENT_SCHEMA or previous["source"] != "broker_export":
        raise ValueError("invalid prior Binance receipt document")
    return {
        row["opening_order_id"]: row
        for row in previous["settlements"]
        if row["broker"] == "Binance" and row["account_id"] == account
    }


def _bind_observation(row, prior, observed):
    min_confirmed = row.pop("min_confirmed")
    funding = {item["tran_id"]: item for item in row["funding_fees"]}
    if prior is None:
        for item in funding.values():
            item["occurred_at"] = item["exchange_at"]
        return

    confirmed = _timestamp(prior["confirmed_at"])
    if not min_confirmed <= confirmed <= observed:
        raise ValueError("prior Binance confirmation is outside the verified interval")
    prior_funding = {item["tran_id"]: item for item in prior["funding_fees"]}
    if not prior_funding.keys() <= funding.keys():
        raise ValueError("Binance collection omits previously observed funding")
    row["confirmed_at"] = confirmed
    for tran_id, item in funding.items():
        old = prior_funding.get(tran_id)
        if old is None:
            item["occurred_at"] = observed
            continue
        if (
            _amount(old["amount"]) != _amount(item["amount"])
            or "exchange_at" in old
            and _timestamp(old["exchange_at"]) != item["exchange_at"]
        ):
            raise ValueError("Binance collection changes previously observed funding")
        item["occurred_at"] = old["occurred_at"]


def _encode(value):
    return (
        json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n"
    ).encode()


def _write_package(directory, reader, orders, settlements, bindings, observed, account):
    # Serialize publishers while reading the prior confirmation and replacing the
    # pinned files. A reader that straddles publication must fail the digest check.
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        stat = os.fstat(fd)
        if stat.st_uid != os.geteuid() or S_IMODE(stat.st_mode) != 0o700:
            raise PermissionError(
                "Binance receipt output requires an owned 0700 directory"
            )
        return _publish_package(
            directory,
            reader,
            orders,
            settlements,
            bindings,
            observed,
            account,
        )
    finally:
        os.close(fd)


def _publish_package(
    directory, reader, orders, settlements, bindings, observed, account
):
    normalized = directory / "binance-normalized.json"
    previous = _prior_settlements(normalized, account)
    collected = {
        binding.get("opening_order_id", binding["order_id"]) for binding in bindings
    }
    settled = {row["opening_order_id"] for row in settlements}
    if (previous.keys() & collected) - settled:
        raise ValueError("Binance collection cannot reverify a previous settlement")
    for row in settlements:
        _bind_observation(row, previous.get(row["opening_order_id"]), observed)
    raw_path = directory / "binance-raw.json"
    raw = _encode(redact_payload(reader.responses, reader.client.secrets))
    document = _encode(
        {
            "schema": DOCUMENT_SCHEMA,
            "source": "broker_export",
            "original": {"file": raw_path.name, "sha256": sha256(raw).hexdigest()},
            "orders": orders,
            "settlements": settlements,
        }
    )
    proof = {"file": normalized.name, "sha256": sha256(document).hexdigest()}
    manifest = directory / "binance-manifest.json"
    atomic_private(raw_path, raw)
    atomic_private(normalized, document)
    atomic_private(
        manifest,
        _encode(
            {
                "schema": RECEIPT_SCHEMA,
                "orders": [binding | {"proof": proof} for binding in bindings],
                "settlements": [
                    {"opening_order_id": row["opening_order_id"], "proof": proof}
                    for row in settlements
                ],
            }
        ),
    )
    return manifest


def collect_binance(
    execution_db: Path,
    root: Path,
    date: str,
    revision: str,
    release: str,
    output_dir: Path,
    *,
    credentials_path: Path | None = None,
    credentials: DemoCredentials | None = None,
    proxy_url: str | None = None,
    transport=None,
    now: datetime | None = None,
    broker_config=None,
):
    """Write a private, importable package for the frozen report's official orders."""
    output_dir = output_dir.absolute()
    require_private_dir(output_dir)
    if S_IMODE(output_dir.stat().st_mode) != 0o700:
        raise PermissionError("Binance receipt output requires mode 0700")
    report = frozen_report(root, date, revision, release)
    config = broker_config
    if config is None:
        config = {"environment": "SIMULATE", "proxy_url": proxy_url}
        if credentials_path is not None or credentials is None:
            config["credentials_path"] = credentials_path or DEFAULT_CREDENTIALS_PATH
    broker = BinanceDemoBroker(config, credentials=credentials, transport=transport)
    try:
        account = broker.account_identity()
        rounds = _order_attempts(execution_db, root, report, account)
        reader = _ReceiptReader(broker._client)
        if rounds:
            reader.sync_clock()
        orders, bindings, settlements = [], [], []
        pending = 0
        observed = _timestamp((now if now is not None else _utc_now()).isoformat())
        with localcontext(Context(prec=64)):
            for anchor, entries in rounds.items():
                trades = {}
                position = Decimal(0)
                active = False
                exits = False
                flat_at = None
                for attempt, line, verified_at in entries:
                    order, fills = reader.order(attempt, line, account)
                    order_id = order["order_id"]
                    orders.append(order)
                    bindings.append(
                        {
                            "order_id": order_id,
                            "attempt": attempt["token"],
                            **(
                                {"opening_order_id": anchor}
                                if order_id != anchor
                                else {}
                            ),
                        }
                    )
                    trades[order_id] = fills
                    if any(deal["executed_at"] > observed for deal in order["deals"]):
                        raise ValueError("Binance trade receipt is in the future")
                    quantity = _amount(order["filled_quantity"])
                    position += quantity if order["side"] == "buy" else -quantity
                    active |= order["state"] == "active"
                    exits |= line.get("action") in EXIT_ACTIONS
                    if (
                        line.get("exit_kind") == "full-close"
                        and verified_at is not None
                    ):
                        flat_at = verified_at
                if (
                    any(trades.values())
                    and not position
                    and not active
                    and (not exits or flat_at)
                ):
                    settlement = _settlement(
                        reader,
                        anchor,
                        normalize_binance_symbol(entries[0][1]["code"]),
                        trades,
                        account,
                        flat_at,
                        observed,
                    )
                    if settlement is None:
                        pending += 1
                    else:
                        settlements.append(settlement)
        manifest = _write_package(
            output_dir,
            reader,
            orders,
            settlements,
            bindings,
            observed,
            account,
        )
        return {
            "manifest": str(manifest),
            "orders": len(orders),
            "deals": sum(len(order["deals"]) for order in orders),
            "settlements": len(settlements),
            "funding_events": sum(len(row["funding_fees"]) for row in settlements),
            "rounds_pending_costs": pending,
        }
    finally:
        broker.close()
