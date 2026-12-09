"""Acquire and validate the held-market calendar in the daily capture."""

import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256

from .paper_authority import private_bytes, strict_json
from .paper_binance import canonical_crypto_code
from .paper_evidence import TAIPEI, day, instant
from .paper_futu import BrokerUnavailable

CALENDAR_FILE = "held-market-calendar.json"
CALENDAR_SCHEMA = "trend-v3-held-market-calendar/v1"
SOURCE = "OpenD request_trading_days"
CRYPTO_SOURCE = "builtin:crypto-continuous-d-1"
LOOKBACK_DAYS = 31


def market_for_code(code):
    exchange = code.split(".", 1)[0]
    if exchange in {"SH", "SZ"}:
        return "CN"
    return "CRYPTO" if exchange == "CC" else exchange


def _canonical_perpetual(code):
    try:
        return canonical_crypto_code(code) == code
    except ValueError:
        return False


def acquire_calendar(broker, report_day, revision, release, holdings, *, clock=None):
    from .paper_facts import EQUITIES

    clock = clock or (lambda: datetime.now(UTC))
    basis = day(report_day) - timedelta(days=1)
    start = basis - timedelta(days=LOOKBACK_DAYS - 1)
    codes = {}
    crypto = []
    for holding in holdings:
        code = holding["code"]
        exchange = code.split(".", 1)[0]
        holding_market = holding["market"]
        if holding_market in {"SH", "SZ"}:
            holding_market = "CN"
        if exchange in EQUITIES and market_for_code(code) == holding_market:
            codes.setdefault(exchange, code)
        elif exchange == "CC" and holding_market in {"CRYPTO", "CC"}:
            if _canonical_perpetual(code):
                crypto.append(code)
    receipts = []
    for code in sorted(codes.values()):
        requested_at = clock()
        end = min(basis, requested_at.astimezone(TAIPEI).date())
        try:
            rows = broker.planning_quote(
                "request_trading_days",
                code=code,
                start=start.isoformat(),
                end=end.isoformat(),
            )
            days = [
                {key: row[key] for key in ("time", "trade_date_type")} for row in rows
            ]
        except (BrokerUnavailable, KeyError, OSError, TypeError, ValueError):
            days = None
        receipts.append(
            {
                "code": code,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "requested_at": requested_at.isoformat(),
                "acquired_at": clock().isoformat(),
                "rows": days,
            }
        )
    if crypto:
        requested_at = clock()
        end = min(basis, requested_at.astimezone(TAIPEI).date())
        receipts.append({
            "code": min(crypto), "kind": "continuous", "start": start.isoformat(),
            "end": end.isoformat(), "requested_at": requested_at.isoformat(),
            "acquired_at": clock().isoformat(), "rows": None,
        })
    return {
        "schema": CALENDAR_SCHEMA,
        "source": SOURCE,
        "report_date": report_day,
        "source_revision": revision,
        "source_release": release,
        "receipts": receipts,
    }


def verified_calendars(
    document, report_day, revision, release, cutoff, *, window_start=None
):
    """Return independent per-market targets or an unresolved entry for that market."""
    from .paper_facts import EQUITIES

    stamp = day(report_day)
    if (
        not isinstance(document, dict)
        or document.get("schema") != CALENDAR_SCHEMA
        or document.get("source") != SOURCE
        or document.get("report_date") != report_day
        or document.get("source_revision") != revision
        or document.get("source_release") != release
        or cutoff is None
        or (
            cutoff.astimezone(TAIPEI).date() != stamp
            and not (
                window_start is not None
                and window_start <= cutoff
                and cutoff.astimezone(TAIPEI).date() == stamp - timedelta(days=1)
            )
        )
    ):
        return {}
    basis = stamp - timedelta(days=1)
    start = basis - timedelta(days=LOOKBACK_DAYS - 1)
    markets = {}
    exchanges = set()
    for receipt in document["receipts"]:
        code = receipt["code"]
        exchange, _, symbol = code.partition(".")
        if exchange == "CC":
            observed = instant(receipt.get("acquired_at"))
            requested = instant(receipt.get("requested_at"))
            valid = (
                exchange not in exchanges
                and _canonical_perpetual(code)
                and receipt.get("kind") == "continuous"
                and receipt.get("rows") is None
                and observed is not None
                and observed <= cutoff
                and (window_start is None or window_start <= observed)
                and (
                    "requested_at" not in receipt
                    or requested is not None
                    and requested <= observed
                )
                and (
                    observed.astimezone(TAIPEI).date() == stamp
                    or (
                        window_start is not None
                        and observed.astimezone(TAIPEI).date()
                        == stamp - timedelta(days=1)
                    )
                )
                and day(receipt.get("start")) == start
                and day(receipt.get("end")) == basis
            )
            markets.setdefault("CRYPTO", []).append(
                (observed, "continuous") if valid else None
            )
            exchanges.add(exchange)
            continue
        if exchange not in EQUITIES or not re.fullmatch(r"[A-Z0-9.\-]+", symbol):
            continue
        market = market_for_code(code)
        observed = instant(receipt["acquired_at"])
        rows = receipt["rows"]
        sessions = []
        if (
            exchange not in exchanges
            and observed is not None
            and observed <= cutoff
            and (window_start is None or window_start <= observed)
            and (
                "requested_at" not in receipt
                or (
                    instant(receipt["requested_at"]) is not None
                    and instant(receipt["requested_at"]) <= observed
                )
            )
            and (
                observed.astimezone(TAIPEI).date() == stamp
                or (
                    window_start is not None
                    and window_start <= observed
                    and observed.astimezone(TAIPEI).date() == stamp - timedelta(days=1)
                )
            )
            and day(receipt["start"]) == start
            and day(receipt["end"]) == basis
            and isinstance(rows, list)
        ):
            for row in rows:
                session = day(row["time"])
                if (
                    session is None
                    or not start <= session <= basis
                    or session in sessions
                    or row["trade_date_type"]
                    not in (
                        {"WHOLE", "MORNING"} if EQUITIES[exchange][4] else {"WHOLE"}
                    )
                ):
                    sessions = []
                    break
                sessions.append(session)
        markets.setdefault(market, []).append(
            (observed, tuple(sorted(sessions))) if sessions else None
        )
        exchanges.add(exchange)
    return {
        market: None
        if None in candidates or len({row[1] for row in candidates}) != 1
        else {
            "state": "verified",
            "kind": "continuous",
            "source": CRYPTO_SOURCE,
            "report_date": report_day,
            "basis_date": basis.isoformat(),
            "acquired_at": max(row[0] for row in candidates).isoformat(),
        }
        if market == "CRYPTO"
        else {
            "state": "verified",
            "kind": "equity",
            "source": SOURCE,
            "report_date": report_day,
            "basis_date": basis.isoformat(),
            "covered_through": basis.isoformat(),
            "sessions": [value.isoformat() for value in candidates[0][1]],
            "acquired_at": max(row[0] for row in candidates).isoformat(),
        }
        for market, candidates in markets.items()
    }


def frozen_calendars(directory, projection, cutoff):
    reference = projection.get("collection", {}).get("held_market_calendar", {})
    try:
        raw = private_bytes(directory / CALENDAR_FILE)
        digest = sha256(raw).hexdigest()
        if digest != reference.get("sha256"):
            return {}
        from .paper_held_window import frozen_window

        return verified_calendars(
            strict_json(raw),
            projection["date"],
            reference["source_revision"],
            reference["source_release"],
            cutoff,
            window_start=frozen_window(directory, projection),
        )
    except (KeyError, OSError, TypeError, ValueError):
        return {}
