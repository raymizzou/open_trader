"""Offline trading-day proofs for the Trend V3 report."""

import re
from datetime import date, datetime, timedelta

BUILTIN_MARKETS = ("CN", "CFFEX", "SHFE", "HK", "US", "加密币")

# CSRC 证监办发〔2025〕130号, CFFEX 中金所发〔2025〕55号, and SHFE 2026.
_CHINA_HOLIDAYS = frozenset({
    "01-01", "01-02", "02-16", "02-17", "02-18", "02-19", "02-20", "02-23",
    "04-06", "05-01", "05-04", "05-05", "06-19", "09-25", "10-01", "10-02",
    "10-05", "10-06", "10-07",
})
# HKEX Circular CT/075/25.
_HK_HOLIDAYS = frozenset({
    "01-01", "02-17", "02-18", "02-19", "04-03", "04-06", "04-07",
    "05-01", "05-25", "06-19", "07-01", "10-01", "10-19", "12-25",
})
# NYSE 2026 Holiday Schedule.
_US_HOLIDAYS = frozenset({
    "01-01", "01-19", "02-16", "04-03", "05-25", "06-19",
    "07-03", "09-07", "11-26", "12-25",
})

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


def _verified_sessions(basis, holidays):
    sessions = []
    while basis.year == 2026 and len(sessions) < 10:
        day = basis.isoformat()
        if basis.weekday() < 5 and day[5:] not in holidays:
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
                "source": f"builtin:2026-exchange-holidays/{market}",
            }
            if sessions else {"state": "unknown", "kind": "equity", "source": None}
        )
    return calendars


def builtin_applicability(report_day: str, *, overrides: dict | None = None) -> dict:
    calendars = builtin_market_calendars(report_day)
    if overrides is not None:
        calendars.update(overrides)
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
    }


def market_component_floor(
    market: str | None, target_day: str, *, group: str | None = None,
) -> datetime | None:
    """Earliest component page for a daytime exchange's target session."""
    if market in ("CN", "SHFE"):
        close = "15:00"
    elif market == "CFFEX":
        close = "15:00" if group == "股指期货" else "15:15"
    elif market == "HK":
        close = "12:00" if target_day in (
            "2026-02-16", "2026-12-24", "2026-12-31",
        ) else "16:00"
    else:
        return None
    return datetime.fromisoformat(f"{target_day}T{close}:00+08:00")
