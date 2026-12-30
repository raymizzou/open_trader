"""Offline trading-day proofs for the Trend V3 report."""

import re
from datetime import date, datetime, timedelta

BUILTIN_MARKETS = ("CN", "CFFEX", "SHFE", "HK", "US", "加密币")

_CHINA_HOLIDAYS = {
    # CSRC 证监办发〔2025〕130号, CFFEX 中金所发〔2025〕55号, and SHFE 2026.
    2026: frozenset({
        "01-01", "01-02", "02-16", "02-17", "02-18", "02-19", "02-20", "02-23",
        "04-06", "05-01", "05-04", "05-05", "06-19", "09-25", "10-01", "10-02",
        "10-05", "10-06", "10-07",
    }),
    # SSE 2026-12-23 notice, CFFEX 中金所发〔2026〕60号, and SHFE〔2026〕302号.
    2027: frozenset({
        "01-01", "02-05", "02-08", "02-09", "02-10", "02-11", "02-12",
        "04-05", "05-03", "05-04", "05-05", "06-09", "09-15", "10-01",
        "10-04", "10-05", "10-06", "10-07",
    }),
}
_HK_HOLIDAYS = {
    # HKEX Circular CT/075/25.
    2026: frozenset({
        "01-01", "02-17", "02-18", "02-19", "04-03", "04-06", "04-07",
        "05-01", "05-25", "06-19", "07-01", "10-01", "10-19", "12-25",
    }),
    # HKEX Circular CT/077/26.
    2027: frozenset({
        "01-01", "02-08", "02-09", "03-26", "03-29", "04-05", "05-13",
        "06-09", "07-01", "09-16", "10-01", "10-08", "12-27",
    }),
}
_US_HOLIDAYS = {
    # NYSE 2026 Holiday Schedule.
    2026: frozenset({
        "01-01", "01-19", "02-16", "04-03", "05-25", "06-19",
        "07-03", "09-07", "11-26", "12-25",
    }),
    # NYSE Holidays & Trading Hours, 2027 column.
    2027: frozenset({
        "01-01", "01-18", "02-15", "03-26", "05-31", "06-18",
        "07-05", "09-06", "11-25", "12-24",
    }),
}

HK_HALF_DAYS_2026 = frozenset({"2026-02-16", "2026-12-24", "2026-12-31"})
_HK_HALF_DAYS = {
    2026: HK_HALF_DAYS_2026,
    # HKEX Circular CT/077/26, page 2.
    2027: frozenset({"2027-02-05", "2027-12-24", "2027-12-31"}),
}

CASH_CALENDAR_MARKET_ALIASES = {
    **dict.fromkeys(
        ("CN", "SH", "SZ", "CN_EQUITY", "A股", "中国A股", "A股股票", "A股ETF",
         "ETF基金", "中国ETF"),
        "CN",
    ),
    **dict.fromkeys(("HK", "HK_EQUITY", "港股", "香港股票", "香港ETF"), "HK"),
    **dict.fromkeys(("US", "US_EQUITY", "美股", "美国股票", "美国ETF"), "US"),
    **dict.fromkeys(("CRYPTO", "加密币", "加密现货", "加密货币", "CC"), "CRYPTO"),
}

_HOLIDAYS = {
    "CN": _CHINA_HOLIDAYS,
    "CFFEX": _CHINA_HOLIDAYS,
    "SHFE": _CHINA_HOLIDAYS,
    "HK": _HK_HOLIDAYS,
    "US": _US_HOLIDAYS,
}


def valid_date(value):
    try:
        return (
            date.fromisoformat(value).isoformat()
            if isinstance(value, str)
            and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value)
            else None
        )
    except ValueError:
        return None


def target_dates(report_day, calendars):
    """Freeze D-1, or the last verified local closing session on/before D-1."""
    previous = date.fromisoformat(report_day) - timedelta(days=1)
    result = {}
    for market, calendar in calendars.items():
        target = None
        if calendar.get("source"):
            if calendar.get("kind") == "continuous":
                target = previous.isoformat()
            elif calendar.get("kind") == "equity":
                through = valid_date(calendar.get("covered_through"))
                sessions = calendar.get("sessions", [])
                if (
                    through
                    and through >= previous.isoformat()
                    and sessions
                    and all(valid_date(value) for value in sessions)
                ):
                    eligible = [
                        value for value in sessions if value <= previous.isoformat()
                    ]
                    target = max(eligible) if eligible else None
        result[market] = target
    return result


def _verified_sessions(basis, holidays_by_year):
    sessions = []
    while basis.year in holidays_by_year and len(sessions) < 10:
        day = basis.isoformat()
        if basis.weekday() < 5 and day[5:] not in holidays_by_year[basis.year]:
            sessions.append(day)
        basis -= timedelta(days=1)
    return list(reversed(sessions))


def builtin_market_calendars(report_day: str, *, markets=None) -> dict[str, dict]:
    """Return verified calendar coverage and fail closed outside supported sessions."""
    if valid_date(report_day) is None or report_day == date.min.isoformat():
        raise ValueError("Report day must have a preceding ISO calendar date")
    basis = date.fromisoformat(report_day) - timedelta(days=1)
    common = {
        "state": "verified",
        "report_date": report_day,
        "basis_date": basis.isoformat(),
    }
    calendars = {}
    for market in BUILTIN_MARKETS if markets is None else markets:
        if market == "加密币":
            calendars[market] = common | {
                "kind": "continuous",
                "source": "builtin:crypto-continuous-d-1",
            }
            continue
        holidays = _HOLIDAYS.get(market)
        sessions = _verified_sessions(basis, holidays) if holidays is not None else []
        calendars[market] = (
            common | {
                "kind": "equity",
                "sessions": sessions,
                "covered_through": basis.isoformat(),
                "source": f"builtin:{basis.year}-exchange-holidays/{market}",
            }
            if sessions else {"state": "unknown", "kind": "equity", "source": None}
        )
        if market == "HK" and sessions:
            first_year = int(sessions[0][:4])
            calendars[market]["half_days"] = sorted(
                day
                for year in range(first_year, basis.year + 1)
                for day in _HK_HALF_DAYS.get(year, ())
            )
    return calendars


def builtin_applicability(report_day: str, *, overrides: dict | None = None) -> dict:
    calendars = builtin_market_calendars(report_day)
    overrides = overrides or {}
    override_families = {
        cash_calendar_market(market) for market in overrides
        if isinstance(market, str) and market.strip()
    }
    calendars = {
        market: proof for market, proof in calendars.items()
        if cash_calendar_market(market) not in override_families
    } | overrides
    # Preserve caller-supplied proof even when its shape cannot resolve a date.
    targets = target_dates(report_day, {
        market: proof if isinstance(proof, dict) and (
            proof.get("kind") != "equity" or isinstance(proof.get("sessions"), list)
        ) else {}
        for market, proof in calendars.items()
    })
    return {
        "date": report_day,
        "calendars": calendars,
        "targets": targets,
        "target_evidence": calendars.copy(),
        "explicit_withdrawals": sorted(
            market for market, proof in overrides.items()
            if isinstance(market, str) and market.strip() and market != "BOARD"
            and targets.get(market) is None
            and (
                proof is None
                or isinstance(proof, dict) and proof.get("state") in (None, "unknown")
            )
        ),
    }


def cash_calendar_market(market):
    """Resolve cash aliases while keeping distinct derivative markets separate."""
    if not isinstance(market, str):
        return None
    label = market.strip().upper()
    return CASH_CALENDAR_MARKET_ALIASES.get(label, label)


def cash_session_kind(market, session_day):
    market = cash_calendar_market(market)
    holidays = _HOLIDAYS.get(market, {}).get(session_day.year)
    if holidays is None:
        return None
    stamp = session_day.isoformat()
    if session_day.weekday() >= 5 or stamp[5:] in holidays:
        return "CLOSED"
    if market == "HK" and stamp in _HK_HALF_DAYS.get(session_day.year, ()):
        return "MORNING"
    return "WHOLE"


def _hk_cash_close(target_day, proof):
    if isinstance(proof, dict) and proof.get("state") == "verified":
        closes = proof.get("session_closes")
        close = closes.get(target_day) if isinstance(closes, dict) else None
        if isinstance(close, str) and re.fullmatch(
            r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", close,
        ):
            return close
        half_days = proof.get("half_days")
        if isinstance(half_days, (list, tuple)) and target_day in half_days:
            return "12:10"
    return "12:10" if target_day in HK_HALF_DAYS_2026 else "16:10"


def market_component_floor(
    market: str | None, target_day: str, *, group: str | None = None,
    proof: dict | None = None,
) -> datetime | None:
    """Earliest component page for a daytime exchange's target session."""
    label = cash_calendar_market(market)
    if label in ("CN", "SHFE"):
        close = "15:00"
    elif label == "CFFEX":
        close = "15:00" if group == "股指期货" else "15:15"
    elif label == "HK":
        close = _hk_cash_close(target_day, proof)
    else:
        return None
    return datetime.fromisoformat(f"{target_day}T{close}:00+08:00")
