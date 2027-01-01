"""Exchange only the public watch hints for automatic holding observations."""

import json
import os
from datetime import date, timedelta
from stat import S_ISDIR

from .daily_class_store import DailyJsonMissingError, read_capture_watermark
from .favorite_heat import instrument_key, nonzero_position
from .market_calendars import builtin_market_calendars, target_dates
from .paper_authority import private_bytes, strict_json
from .paper_evidence import (
    TAIPEI,
    a_share_symbol,
    hk_symbol,
    instant,
    report_window_start,
)
from .paper_facts import FactsMissing, crypto_query_code
from .paper_hk_inverse import BROKER_CODES as HK_INVERSE_CODES
from .paper_report import atomic_private
from .paper_store import readonly_store

WATCH_FILE = "held-watch.json"
FIELDS = {"code", "market", "product_type", "name"}
WATCH_FIELDS = {"schema_version", "updated_at", "symbols"}
CN_STOCK_MARKETS = {"CN", "SH", "SZ"}


def _watch_symbols(path):
    watch = strict_json(private_bytes(path, reopen_unlinked=True))
    if not (
        isinstance(watch, dict) and watch.keys() == WATCH_FIELDS
        and type(watch["schema_version"]) is int and watch["schema_version"] == 1
        and instant(watch["updated_at"]) is not None
        and isinstance(watch["symbols"], list)
    ):
        raise ValueError("invalid held watch document")
    return watch["symbols"]


def write_held_watch(root, database, now):
    targets = {}
    with readonly_store(database) as db:
        for (raw,) in db.execute("SELECT body FROM positions") if db else ():
            row = strict_json(raw)
            key = instrument_key(row)
            if (
                key is None or row.get("source") is not None
                or not nonzero_position(row)
            ):
                continue
            market, product, _ = key
            code = row["code"]
            name = crypto_query_code(code, "USDT")[1] if product == "crypto" else code
            targets[key] = {
                "code": code, "market": market, "product_type": product, "name": name,
            }

    info = root.lstat()
    if (
        root.resolve() != root or not S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid() or info.st_mode & 0o022
    ):
        raise PermissionError("holding watch directory must be owner-controlled")
    path = root / WATCH_FILE
    symbols = [targets[key] for key in sorted(targets)]
    try:
        if _watch_symbols(path) == symbols:
            return
    except (FileNotFoundError, ValueError):
        pass
    watch = {"schema_version": 1, "updated_at": now.isoformat(), "symbols": symbols}
    atomic_private(path, json.dumps(watch, sort_keys=True).encode())


def held_stock_session(day, market):
    calendars = builtin_market_calendars(day, markets=(market,))
    return target_dates(day, calendars).get(market), calendars.get(market)


def hk_held_symbol(code):
    symbol = hk_symbol(code)
    if (
        len(symbol) == 5 and code == f"HK.{symbol}"
        and code not in HK_INVERSE_CODES
    ):
        return symbol
    return None


def read_held_watch(root, day, now):
    def skip(reason):
        return {"status": "skip", "reason": reason}

    report_day = date.fromisoformat(day)
    if now < report_window_start(report_day):
        return skip("not_due")
    crypto_due = now.astimezone(TAIPEI).date() >= report_day

    try:
        rows = _watch_symbols(root / WATCH_FILE)
        crypto, stocks = {}, {"CN": {}, "HK": {}}
        for row in rows:
            if not isinstance(row, dict) or row.keys() != FIELDS or not all(
                isinstance(value, str) and value for value in row.values()
            ):
                raise ValueError("invalid held watch row")
            if row["market"] == "CRYPTO":
                _, symbol = crypto_query_code(row["code"], "USDT")
                if row != {"code": f"CC.{symbol}USDT", "market": "CRYPTO",
                           "product_type": "crypto", "name": symbol}:
                    raise ValueError("invalid crypto held watch row")
                crypto[row["code"]] = symbol
            elif row["market"] in CN_STOCK_MARKETS and row["product_type"] == "stock":
                prefix, _, number = row["code"].partition(".")
                exchange, symbol = a_share_symbol(row["market"], number)
                if exchange is None or prefix != exchange or number != symbol:
                    raise ValueError("invalid stock held watch row")
                stocks["CN"][row["code"]] = symbol
            elif row["market"] == "HK" and row["product_type"] == "stock":
                symbol = hk_held_symbol(row["code"])
                if symbol is None:
                    raise ValueError("invalid stock held watch row")
                stocks["HK"][row["code"]] = symbol
    except FileNotFoundError:
        return skip("missing")
    except (FactsMissing, OSError, ValueError):
        return skip("corrupt")
    if not rows:
        return skip("empty")
    if not (crypto or any(stocks.values())):
        return skip("unsupported_market")

    reports = root / "reports"
    try:
        watermark = read_capture_watermark(reports, reports / "_evidence", day)
    except DailyJsonMissingError:
        watermark = {}
    observations = watermark.get("held", {}).get("instruments", {}).values()
    collected = {
        row["code"] for row in observations if row["market"] in {"CRYPTO", "CC"}
    }
    basis = (report_day - timedelta(days=1)).isoformat()
    targets = [{"search": crypto[code], "data_date": basis}
               for code in sorted(crypto.keys() - collected)] if crypto_due else []
    calendar_missing = False
    for market, symbols in stocks.items():
        if not symbols:
            continue
        stock_day, _ = held_stock_session(day, market)
        if not stock_day:
            calendar_missing = True
            continue
        stock_collected = {
            row["code"] for row in observations
            if row["market"] == market and row["instrument_type"] == "stock"
            and row["data_date"] == stock_day
        }
        targets.extend(
            {"search": symbols[code], "market": market, "data_date": stock_day}
            for code in sorted(symbols.keys() - stock_collected)
        )
    if not targets:
        if not crypto_due and crypto and not calendar_missing:
            return skip("not_due")
        return skip(
            "calendar_unavailable" if calendar_missing else "already_collected",
        )
    return {"status": "ready", "targets": targets}
