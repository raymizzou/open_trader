"""Exchange only the public watch hints for automatic holding observations."""

import json
import os
from datetime import date, timedelta
from stat import S_ISDIR

from .daily_class_store import DailyJsonMissingError, read_capture_watermark
from .favorite_heat import instrument_key, nonzero_position
from .paper_authority import private_bytes, strict_json
from .paper_evidence import TAIPEI, instant
from .paper_facts import FactsMissing, crypto_query_code
from .paper_report import atomic_private
from .paper_store import readonly_store

WATCH_FILE = "held-watch.json"
FIELDS = {"code", "market", "product_type", "name"}
WATCH_FIELDS = {"schema_version", "updated_at", "symbols"}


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


def read_held_watch(root, day, now):
    def skip(reason):
        return {"status": "skip", "reason": reason}

    report_day = date.fromisoformat(day)
    if now.astimezone(TAIPEI).date() < report_day:
        return skip("not_due")

    try:
        rows = _watch_symbols(root / WATCH_FILE)
        crypto = {}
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
    except FileNotFoundError:
        return skip("missing")
    except (FactsMissing, OSError, ValueError):
        return skip("corrupt")
    if not rows:
        return skip("empty")
    if not crypto:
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
               for code in sorted(crypto.keys() - collected)]
    if not targets:
        return skip("already_collected")
    return {"status": "ready", "targets": targets}
