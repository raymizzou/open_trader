"""Verify paper candidates against the daily report and its private evidence."""

import re
from copy import deepcopy
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .freshness import is_opening_data_fresh
from .market_calendars import cash_calendar_market
from .paper_hk_inverse import SIGNAL as HK_INVERSE_SIGNAL
from .paper_hk_inverse import observation_product as hk_inverse_observation
from .paper_public import format_quantity as format_quantity
from .paper_public import quantity_decimal as quantity_decimal

SIGNALS = {"long": ("温", "热", "温转热"), "short": ("凉", "寒", "凉转寒")}
TEMPERATURES = ("冻", "寒", "凉", "平", "温", "热", "沸")
PARENT_DIRECTION_TEMPERATURES = {
    "long": ("温", "热", "沸"),
    "short": ("凉", "寒", "冻"),
}
LEADER_DEAD_SIGNAL = "龙头已死"
BOARD_SEATS = (1, 2)
LONG_STRENGTH_MIN = Decimal("80")
SHORT_STRENGTH_MAX = Decimal("20")
SELECTION_RULE_VERSION = "unified-strength-v1"
STRENGTH_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
TAIPEI = ZoneInfo("Asia/Taipei")
INTEGER_PRODUCTS = {"stock", "etf", "future"}
REPORT_SCHEMA = "trend-v3-paper-evidence/v1"
BRIDGE_REPORT_SCHEMA = "trend-v3-paper-evidence/v2"
BRIDGE_SCHEMA = "trend-v3-daily-observations/v1"
UNAVAILABLE_REASONS = {
    "account_or_size_unverified",
    "broker_disconnected",
    "paper_account_unavailable",
    "paper_market_facts_unavailable",
    "simulate_account_unavailable",
}
QUOTE_RETRY_REASONS = UNAVAILABLE_REASONS | {"reference_price_unverified"}
BRIDGE_SCOPE = ("report_date", "revision", "cutoff", "source", "projection_sha256")
BRIDGE_SECTIONS = {
    "direct": "大类直属",
    "searchable": "趋势动物里面能够查到",
    "related": "相关的标的",
}
BRIDGE_MARKETS = {
    "美股": "US",
    "美国股票": "US",
    "美国ETF": "US",
    "美国股指期货": "US",
    "美国期货": "US",
    "美国商品期货": "US",
    "港股": "HK",
    "香港股票": "HK",
    "香港ETF": "HK",
    "香港股指期货": "HK",
    "香港期货": "HK",
    "A股": "CN",
    "中国A股": "CN",
    "A股股票": "CN",
    "A股ETF": "CN",
    "ETF基金": "CN",
    "中国ETF": "CN",
    "加密币": "CRYPTO",
    "加密现货": "CRYPTO",
    "加密货币": "CRYPTO",
    "CC": "CRYPTO",
}

ETF_RISK_WORDS = re.compile(r"倍|杠杆|反向|做空|做多|2X|3X", re.IGNORECASE)


def ordinary_etf(member, market, *groups):
    name = member.get("name")
    return (
        text(name)
        and not any(
            ETF_RISK_WORDS.search(value) for value in (name, *groups) if text(value)
        )
        and not (
            market == "HK" and name.strip().upper().startswith(("XL", "FL", "XI", "FI"))
        )
        and member.get("leveraged") is not True
        and member.get("inverse_proxy") is not True
        and member.get("inverse_factor") in (None, 1)
    )


def bridge_projection(report):
    for direction in SIGNALS:
        for index, group in enumerate(report.get(direction, [])):
            for section, label in BRIDGE_SECTIONS.items():
                for offset, asset in enumerate(group.get(section, [])):
                    yield (
                        f"/{direction}/{index}/{section}/{offset}",
                        direction,
                        group,
                        label,
                        asset,
                    )


def strength_score(value) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        return None
    if isinstance(value, str):
        value = value.removesuffix(" / 100")
        if not STRENGTH_NUMBER.fullmatch(value):
            return None
    try:
        score = Decimal(str(value))
    except InvalidOperation:
        return None
    if not score.is_finite() or score.is_signed() or score > 100:
        return None
    return score


def effective_direction(direction, *, proxy_mode="direct", inverse=False) -> str | None:
    if direction == "inverse_long" or proxy_mode == "inverse_long" or inverse:
        return "long"
    return direction if direction in ("long", "short") else None


def strength_meets_direction(
    value, direction, *, proxy_mode="direct", inverse=False,
) -> bool:
    score = strength_score(value)
    target = effective_direction(direction, proxy_mode=proxy_mode, inverse=inverse)
    return score is not None and (
        (target == "long" and score >= LONG_STRENGTH_MIN)
        or (target == "short" and score <= SHORT_STRENGTH_MAX)
    )


def opening_signal_with_strength(row, direction=None):
    directions = SIGNALS if direction is None else (direction,)
    return any(
        SIGNALS[target][2] in (row.get("signals") or ())
        and strength_meets_direction(row.get("strength"), target)
        for target in directions if target in SIGNALS
    )


def class_member_strength_threshold(group_name, direction):
    """Return the verified class-page threshold for a named group."""
    if text(group_name):
        target = effective_direction(direction)
        if target == "long":
            return LONG_STRENGTH_MIN
        if target == "short":
            return SHORT_STRENGTH_MAX
    return None


def member_page_strength_eligible(row):
    target = effective_direction(
        row.get("direction"), inverse=bool(hk_inverse_observation(row)),
    )
    proof = row.get("class_page_evidence")
    if (
        not isinstance(proof, dict) or proof.get("state") != "verified"
        or proof.get("withdrawn") is True
    ):
        return False
    return strength_meets_direction(proof.get("class_page_strength"), target)


def bridge_observations(report, selection, info):
    """Return the complete frozen inventory, or None for historical reports."""
    if (
        selection.get("schema") != BRIDGE_REPORT_SCHEMA
        and "daily_bridge" not in selection
    ):
        return None
    payload = selection.get("daily_bridge")
    cutoff = instant(info.get("cutoff"))
    report_day = day(report.get("date"))
    if (
        selection.get("schema") != BRIDGE_REPORT_SCHEMA
        or not isinstance(payload, dict)
        or payload.get("schema") != BRIDGE_SCHEMA
        or cutoff is None
        or report_day is None
        or instant(report.get("cutoff")) != cutoff
        or any(
            payload.get(key) != info.get(key) or payload.get(key) != selection.get(key)
            for key in BRIDGE_SCOPE
        )
        or not re.fullmatch(r"[0-9a-f]{64}", payload.get("private_version") or "")
        or not isinstance(payload.get("observations"), list)
    ):
        raise ValueError("daily observation evidence unverified")

    projected = {item[0]: item[1:] for item in bridge_projection(report)}
    for row in payload["observations"]:
        path = row.get("projection_path")
        if path not in projected:
            raise ValueError("daily observation evidence unverified")
        direction, group, section, asset = projected.pop(path)
        state = row.get("state")
        if (
            (row.get("direction"), row.get("group"), row.get("section"))
            != (direction, group.get("name"), section)
            or row.get("code") != asset.get("code")
            or row.get("name") != asset.get("name")
            or state
            not in {"qualified", "unknown", "rejected", "conflict", "withdrawn"}
            or row.get("report_action")
            != ("first_observation" if state == "qualified" else "none")
            or (row.get("removed") is True and state == "qualified")
            or not isinstance(row.get("sources"), list)
        ):
            raise ValueError("daily observation evidence unverified")
        if state != "qualified":
            continue
        market, kind = row.get("market"), row.get("instrument_type")
        owner = identity(row.get("identity"))
        date = day(row.get("target_day"))
        latest_allowed = report_day - timedelta(days=1)
        collection = report.get("collection") or {}
        market_day = collection.get("targets", {}).get(asset.get("market"))
        expected = target(collection, asset.get("market"), report_day)
        own_facts = row["facts"]
        previous = own_facts.get("previous", {}).get("value")
        current = own_facts.get("current", {}).get("value")
        labels = own_facts.get("labels", {}).get("value")
        if (
            not owner
            or owner != identity(asset.get("instrument_id"))
            or not text(market)
            or not text(kind)
            or not text(row.get("code"))
            or BRIDGE_MARKETS.get(market, market)
            != BRIDGE_MARKETS.get(asset.get("market"), asset.get("market"))
            or not text(asset.get("instrument_type"))
            or product_for(kind, market)
            != product_for(asset["instrument_type"], market)
            or row.get("currency") != asset.get("currency")
            or date is None
            or date > latest_allowed
            or (market_day is not None and day(market_day) != date)
            or (expected is not None and date != expected)
            or day(row.get("actual_day")) != date
            or (asset.get("data_date") is not None and day(asset["data_date"]) != date)
            or asset.get("lookup") in {"pending", "miss"}
            or ("previous" in own_facts and previous not in TEMPERATURES)
            or ("current" in own_facts and current not in TEMPERATURES)
            or not observation_signal(
                "long" if hk_inverse_observation(row) else direction,
                previous, current, labels,
            )
            or not row["sources"]
        ):
            raise ValueError("daily observation evidence unverified")
    if projected:
        raise ValueError("daily observation evidence unverified")
    return payload["observations"]


def a_share_symbol(market, raw_code, *, explicit=False):
    """Accept an exchange suffix only when it agrees with the security code."""
    match = re.fullmatch(r"([0-9]{6})(?:\.(SH|SZ))?", raw_code)
    if not match:
        return None, None
    symbol, suffix = match.groups()
    exchange = "SH" if symbol.startswith("6") else "SZ" if symbol[0] in "03" else None
    if (
        exchange is None
        or suffix not in (None, exchange)
        or market not in ("CN", exchange)
        or (explicit and market == "CN" and suffix is None)
    ):
        return None, None
    return exchange, symbol


def hk_symbol(raw_code):
    """Reduce 0300.HK, HK.00300 and 300 to OpenD's five digits."""
    match = re.fullmatch(r"(?:HK\.([0-9]{1,5})|([0-9]{1,5})(?:\.HK)?)", raw_code)
    return (match[1] or match[2]).zfill(5) if match else raw_code


def observation_signal(direction, previous, current, labels):
    """Match the opening label and validate any supplied temperature values."""
    _, _, event = SIGNALS[direction]
    return (
        (previous is None or previous in TEMPERATURES)
        and (current is None or current in TEMPERATURES)
        and isinstance(labels, list)
        and all(text(item) for item in labels)
        and event in labels
    )


def decimal(value):
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        return None
    return (
        result
        if result.is_finite() and (not result or abs(result.adjusted()) <= 18)
        else None
    )


def quantity_value(value):
    amount = quantity_decimal(value)
    if amount is None:
        raise ValueError("quantity unverified")
    if amount == amount.to_integral_value():
        return int(amount)
    return format_quantity(amount)


def step_size_for(row):
    lot = row.get("lot")
    if row.get("product") in INTEGER_PRODUCTS:
        if type(lot) is not int or lot < 1:
            return None
        step = quantity_decimal(lot)
        if "step_size" in row and quantity_decimal(row["step_size"]) != step:
            return None
        return step
    raw_step = row.get("step_size")
    step = quantity_decimal(lot if raw_step is None else raw_step)
    if not step or step <= 0:
        return None
    if raw_step is not None and lot is not None and quantity_decimal(lot) != step:
        return None
    return step


def is_integer_step(row):
    if row.get("product") in INTEGER_PRODUCTS:
        return True
    step = step_size_for(row)
    return step is not None and step == step.to_integral_value()


def instant(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return result if result.utcoffset() is not None else None


def day(value):
    try:
        result = date.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return result if result.isoformat() == value else None


def report_window_start(report_day):
    return datetime.combine(report_day - timedelta(days=1), time(16), TAIPEI)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def parse_row_signals(row):
    """Distinguish an absent legacy field from verified or invalid labels."""
    signals = None
    for key in ("signals", "labels"):
        if key not in row:
            continue
        raw = row[key]
        if not isinstance(raw, list) or not all(text(item) for item in raw):
            return False, None
        normalized = sorted({item.strip() for item in raw})
        if signals is not None and signals != normalized:
            return False, None
        signals = normalized
    return True, signals


def count_reconciled(
    proof, expected_count, visible_count, *,
    allow_zero_visible=False, visual_count=None,
):
    minimum = 0 if allow_zero_visible else 1
    if (
        not isinstance(proof, dict)
        or type(expected_count) is not int or expected_count < minimum
        or type(visible_count) is not int or visible_count < minimum
        or proof.get("tail_seen") is not True
        or not text(proof.get("tail_evidence"))
        or not any(text(proof.get(key)) for key in (
            "head_evidence", "page_evidence", "source",
        ))
    ):
        return False
    removed = proof.get("removed_count")
    if removed is not None and (type(removed) is not int or removed < 0):
        return False
    reconciliation = text(proof.get("reconciliation_evidence"))
    non_instrument = proof.get("non_instrument_count", 0)
    if type(non_instrument) is not int or non_instrument < 0:
        return False
    if non_instrument:
        removed_proven = text(proof.get("removed_evidence")) or reconciliation
        return (
            visible_count + (removed or 0) + non_instrument == expected_count
            and (text(proof.get("non_instrument_evidence")) or reconciliation)
            and (not removed or removed_proven)
        )
    actual_visual = visible_count if visual_count is None else visual_count
    return (
        visible_count == expected_count and removed in (None, 0)
    ) or (
        bool(removed) and visible_count + removed == expected_count
        and (text(proof.get("removed_evidence")) or reconciliation)
    ) or (
        actual_visual > 0 and visible_count > 0
        and proof.get("tail_reconciled") is True and reconciliation
    )


def group_counts(groups):
    if not isinstance(groups, list) or not groups:
        return None
    counts = {}
    for group in groups:
        if not isinstance(group, dict):
            return None
        name, count = group.get("name"), group.get("count")
        if (
            not text(name) or name in counts
            or type(count) is not int or count < 0
        ):
            return None
        counts[name] = count
    return counts


def section_index_matches(proof, counts):
    """Compare constituent totals, excluding the class row and related navigation."""
    index = proof.get("section_index")
    if not counts or not isinstance(index, dict) or not text(index.get("source")):
        return False
    listed = group_counts(index.get("groups"))
    if listed is None:
        return False
    name = proof.get("group")
    if text(name) and listed.get(name) == 1:
        del listed[name]
    listed.pop("关联品种", None)
    return listed == counts


def sections_read_to_threshold(proof, counts, rows):
    """Verify the section coverage for a long class that stopped early."""
    member_count = proof.get("member_count")
    if (
        proof.get("direction") != "long" or proof.get("subpool_directory") is not False
        or proof.get("tail_seen") is not False
        or not counts or type(member_count) is not int
        or member_count != sum(counts.values())
    ):
        return False
    if not section_index_matches(proof, counts):
        return False

    scores = {name: [] for name in counts}
    for row in rows:
        score = strength_score(row.get("strength"))
        section = row.get("section_group")
        if score is None or section not in scores:
            return False
        scores[section].append(score)
    if all(len(scores[name]) == count for name, count in counts.items()):
        return False  # A full read still needs tail evidence.
    return all(
        len(scores[name]) == count
        or (0 < len(scores[name]) < count and min(scores[name]) < LONG_STRENGTH_MIN)
        for name, count in counts.items()
    )


def row_has_leader_dead(row):
    valid, signals = parse_row_signals(row)
    return bool(valid and signals and LEADER_DEAD_SIGNAL in signals)


def parent_temperature_direction_ok(temperature, direction, row):
    if direction not in PARENT_DIRECTION_TEMPERATURES:
        return False
    valid, signals = parse_row_signals(row)
    return valid and (
        temperature in PARENT_DIRECTION_TEMPERATURES[direction]
        or (temperature == "平" and LEADER_DEAD_SIGNAL in (signals or ()))
    )


def option_series_opening_eligible(row, direction=None):
    directions = SIGNALS if direction is None else (direction,)
    return row.get("withdrawn") is not True and any(
        opening_signal_with_strength(row, target)
        and parent_temperature_direction_ok(row.get("temperature"), target, row)
        for target in directions
    )


def identity(value):
    if text(value) or (type(value) is int and value >= 0):
        return str(value).strip()
    return None


def receipt(proof, owner, market, kind, expected):
    return (
        isinstance(proof, dict)
        and proof.get("state") == "verified"
        and text(proof.get("source"))
        and text(proof.get("version"))
        and identity(proof.get("identity")) == owner
        and proof.get("market", market if market == "BOARD" else None) == market
        and proof.get("instrument_type") == kind
        and day(proof.get("data_date")) == expected
        and expected is not None
        and "value" in proof
    )


def target(collection, market, report_day):
    """Resolve one verified target per market, rejecting conflicting aliases."""
    dates = collection.get("targets")
    proofs = collection.get("target_evidence")
    if not (isinstance(dates, dict) and isinstance(proofs, dict) and report_day):
        return None
    basis = report_day - timedelta(days=1)
    canonical = cash_calendar_market(market)
    verified = set()
    for label, value in dates.items():
        if cash_calendar_market(label) != canonical:
            continue
        proof = proofs.get(label)
        if value is None and (
            proof is None
            or isinstance(proof, dict) and proof.get("state") in (None, "unknown")
        ):
            return None
        if expected := _verified_target(value, proof, report_day, basis):
            verified.add(expected)
    return verified.pop() if len(verified) == 1 else None


def _crypto_target_keys(collection):
    targets = collection.get("targets") or {}
    evidence = collection.get("target_evidence") or {}
    return {
        key for key in targets.keys() | evidence.keys()
        if cash_calendar_market(key) == "CRYPTO"
    }


def continuous_target(collection, market, report_day):
    expected = target(collection, market, report_day)
    basis = report_day - timedelta(days=1) if report_day else None
    proofs = collection.get("target_evidence") or {}
    dates = collection.get("targets") or {}
    keys = _crypto_target_keys(collection)
    if expected == basis and keys and all(
        isinstance(proofs.get(key), dict)
        and proofs[key].get("kind") == "continuous"
        and _verified_target(dates.get(key), proofs[key], report_day, basis) == expected
        for key in keys
    ):
        return expected
    return None


def _verified_target(value, proof, report_day, basis):
    expected = day(value)
    if (
        not expected
        or expected > basis
        or not isinstance(proof, dict)
        or proof.get("state") != "verified"
        or not text(proof.get("source"))
        or day(proof.get("report_date")) != report_day
        or day(proof.get("basis_date")) != basis
    ):
        return None
    if proof.get("kind") == "continuous":
        return expected if expected == basis else None
    raw_sessions = proof.get("sessions")
    if proof.get("kind") != "equity" or not isinstance(raw_sessions, list):
        return None
    covered = day(proof.get("covered_through"))
    sessions = [day(value) for value in raw_sessions]
    if not covered or covered < basis or not sessions:
        return None
    if any(value is None or value > basis for value in sessions):
        return None
    return expected if max(sessions) == expected else None


def _observed_by_cutoff(record, cutoff):
    observed = instant(record.get("observed_at"))
    return observed is not None and (cutoff is None or observed <= cutoff)


def parent_board_has_temperature(report):
    if report.get("selection_mode") != "threshold-v1":
        return False
    parent = (report.get("collection") or {}).get("parent_board")
    if not isinstance(parent, dict):
        return False
    if parent.get("temperature_schema") == 1:
        return True
    groups = parent.get("groups")
    return isinstance(groups, list) and any(
        isinstance(group, dict) and "temperature" in group for group in groups
    )


def parent_board_requires_entry_check(report):
    if parent_board_has_temperature(report):
        return True
    if report.get("selection_mode") != "threshold-v1":
        return False
    parent = (report.get("collection") or {}).get("parent_board")
    if not isinstance(parent, dict):
        return False
    groups = parent.get("groups")
    return isinstance(groups, list) and any(
        isinstance(group, dict) and ("signals" in group or "labels" in group)
        for group in groups
    )


def parent_class_entry_gap(report, row):
    """Return the first missing or ineligible parent fact for a threshold entry."""
    if report.get("selection_mode") != "threshold-v1":
        return None
    collection = report.get("collection") or {}
    report_day = day(report.get("date"))
    member_market = row.get("market")
    if report_day is not None and text(member_market) and target(
        collection, member_market, report_day,
    ) is None:
        return "market_calendar_unverified"

    parent = collection.get("parent_board")
    if not isinstance(parent, dict):
        return "parent_market_data_unverified"
    groups = parent.get("groups")
    strict = parent.get("temperature_schema") == 1
    cutoff = instant(report.get("cutoff"))
    if (
        parent.get("state") != "verified" or not text(parent.get("source"))
        or parent.get("version") != report.get("board_version")
        or not isinstance(groups, list)
        or (
            ("observed_at" in parent or (strict and cutoff is not None))
            and not _observed_by_cutoff(parent, cutoff)
        )
    ):
        return "parent_market_data_unverified"
    matches = [group for group in groups
               if isinstance(group, dict) and group.get("name") == row.get("group")]
    direction = row.get("direction")
    if len(matches) != 1 or direction not in PARENT_DIRECTION_TEMPERATURES:
        return "parent_market_data_unverified"
    [parent_row] = matches
    if parent.get("complete") is False and (
        "indicator" not in parent_row
        or parent_row["indicator"] not in (None, "green")
    ):
        return "parent_market_data_unverified"
    if (
        ("state" in parent_row and parent_row["state"] != "verified")
        or (
            "version" in parent_row
            and parent_row["version"] != report.get("board_version")
        )
        or ("observed_at" in parent_row and not _observed_by_cutoff(parent_row, cutoff))
    ):
        return "parent_market_data_unverified"
    if gap := _parent_class_date_gap(collection, parent, parent_row, report_day, row):
        return gap
    strength = parent_row.get("strength")
    if "strength" not in parent_row and not strict:
        strength = next((
            group["board_strength"] for group in report.get(direction, [])
            if isinstance(group, dict) and group.get("name") == row.get("group")
            and group.get("board_strength") is not None
        ), None)
    if not strength_meets_direction(strength, direction):
        return "parent_class_strength_ineligible"

    valid_signals, _ = parse_row_signals(parent_row)
    if not valid_signals:
        return "parent_class_temperature_unverified"
    if parent_board_has_temperature(report):
        temperature = parent_row.get("temperature")
        if temperature not in TEMPERATURES:
            return "parent_class_temperature_unverified"
        if not parent_temperature_direction_ok(temperature, direction, parent_row):
            return "parent_class_temperature_ineligible"
    return None


def _parent_class_date_gap(collection, parent, parent_row, report_day, row):
    if parent_row.get("indicator") == "flashing_yellow":
        return "parent_market_data_unverified"
    if "row_date" in parent_row or parent.get("temperature_schema") == 1:
        parent_day = day(parent_row.get("row_date"))
    elif "data_date" in parent:
        parent_day = day(parent["data_date"])
    else:
        parent_day = target(collection, "BOARD", report_day)
    if parent_day is None or (report_day and parent_day >= report_day):
        return "parent_market_data_unverified"

    member_day = day(row.get("target_day"))
    market = parent_row.get("market")
    if text(market):
        if parent_day != target(collection, market, report_day):
            return "parent_market_data_unverified"
    elif market is None:
        targets = collection.get("targets")
        names = targets if isinstance(targets, dict) else ()
        verified_days = {
            when for name in names if name != "BOARD"
            and cash_calendar_market(name) != "CRYPTO"
            and (when := target(collection, name, report_day)) is not None
        }
        latest = max(verified_days, default=None) or target(
            collection, "BOARD", report_day,
        )
        if (
            (member_day and parent_day < member_day)
            or (latest and parent_day != latest)
        ):
            return "parent_market_data_unverified"
    else:
        return "parent_market_data_unverified"
    return None


def opening(facts, market, report_day, expected):
    session = facts.get("sessions", {}).get(market, {})
    opens, closes = instant(session.get("opens_at")), instant(session.get("closes_at"))
    continuous = (
        market in {"CRYPTO", "CC"} and session.get("session") == "continuous"
    )
    session_markets = (market, "CRYPTO") if continuous else (market,)
    try:
        zone = ZoneInfo(session.get("timezone", ""))
    except (ValueError, ZoneInfoNotFoundError):
        return None
    if (
        session.get("state") != "verified"
        or not text(session.get("source"))
        or session.get("market") not in session_markets
        or (not continuous and session.get("session") != "regular")
        or day(session.get("report_date")) != report_day
        or day(session.get("data_date")) != expected
        or opens is None
        or closes is None
        or opens >= closes
        or opens.astimezone(zone).date() != day(session.get("session_date"))
        or opens.astimezone(zone).utcoffset() != opens.utcoffset()
        or closes.astimezone(zone).utcoffset() != closes.utcoffset()
        or opens.astimezone(TAIPEI).date() != report_day
    ):
        return None
    return session


def field(evidence, prefix, name, value, owner, market, kind, expected):
    proof = evidence.get(f"{prefix}/{name}")
    return receipt(proof, owner, market, kind, expected) and (
        type(proof["value"]) is type(value) and proof["value"] == value
    )


def direct_member_strength_field(asset, evidence, prefix):
    if "local_strength" in asset or f"{prefix}/local_strength" in evidence:
        return "local_strength"
    return "strength"


def verified_direct_member_strength(
    asset, evidence, prefix, owner, market, kind, expected, version, direction,
):
    name = direct_member_strength_field(asset, evidence, prefix)
    value = asset.get(name)
    return (
        strength_meets_direction(value, direction)
        and field(evidence, prefix, name, value, owner, market, kind, expected)
        and evidence[f"{prefix}/{name}"]["version"] == version
    )


def opening_field_proofs_match(asset, observation, evidence, prefix, when, version):
    trend = asset.get("trend")
    current = observation.get("current")
    fields = ["signal_events"]
    if trend is not None or current is not None or f"{prefix}/trend" in evidence:
        if trend != current:
            return False
        fields.append("trend")
    owner = identity(asset.get("instrument_id"))
    market, kind = asset.get("market"), asset.get("instrument_type")
    return all(
        field(evidence, prefix, name, asset.get(name), owner, market, kind, when)
        and evidence[f"{prefix}/{name}"]["version"] == version
        for name in fields
    )


def tradable_contract(route, owner, raw_code, market, report_day):
    month, root = route.get("delivery_month"), route.get("contract_root")
    if not text(month) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
        return False
    delivery = day(month + "-01")
    if (
        delivery is None
        or delivery < report_day.replace(day=1)
        or not text(root)
        or not re.fullmatch(r"[A-Z0-9]+", root)
        or route.get("tradable_contract_verified") is not True
        or identity(route.get("underlying_id")) != owner
    ):
        return False
    year_code = month[2:4]
    month_code = "FGHJKMNQUVXZ"[delivery.month - 1]
    code = route["code"]
    return code != f"{market}.{raw_code}" and code in {
        f"{market}.{root}{year_code}{month[-2:]}",
        f"{market}.{root}{month_code}{year_code}",
        f"{market}.{root}{month_code}{year_code[-1:]}",
    }


def board_verified(report, collection, evidence, report_day):
    expected = day(collection.get("targets", {}).get("BOARD"))
    return (
        expected is not None
        and expected < report_day
        and day(report.get("board_date")) == expected
        and text(report.get("board_version"))
        and all(
            field(
                evidence, "", name, report.get(name), "board", "BOARD", None, expected
            )
            and evidence[f"/{name}"]["version"] == report["board_version"]
            for name in ("board_date", "board_version")
        )
    )


def legacy_parent_seat(report, direction, group):
    """Discovery may grow; paper eligibility remains the original two extremes."""
    mode = report.get("selection_mode", "legacy-two-seat")
    if mode == "legacy-two-seat":
        return True
    if mode != "threshold-v1":
        return False
    parent = report.get("collection", {}).get("parent_board", {})
    rows = parent.get("groups", [])
    observed, cutoff = instant(parent.get("observed_at")), instant(report.get("cutoff"))
    if (
        parent.get("state") != "verified"
        or parent.get("complete") is not True
        or not text(parent.get("source"))
        or not rows
        or parent.get("row_count") != len(rows)
        or day(parent.get("data_date")) != day(report.get("board_date"))
        or parent.get("version") != report.get("board_version")
        or observed is None
        or cutoff is None
        or observed > cutoff
        or len({r.get("name") for r in rows}) != len(rows)
        or any(
            not text(r.get("name"))
            or decimal(r.get("strength")) is None
            or not 0 <= decimal(r["strength"]) <= 100
            for r in rows
        )
    ):
        return False
    ordered = sorted(
        rows, key=lambda row: decimal(row["strength"]), reverse=direction == "long"
    )[:2]
    seat = group.get("seat")
    return (
        type(seat) is int
        and 1 <= seat <= len(ordered)
        and group.get("name") == ordered[seat - 1]["name"]
        and decimal(group.get("board_strength"))
        == decimal(ordered[seat - 1]["strength"])
    )


def board_seat_verified(report, evidence, direction, index):
    groups = report.get(direction, [])
    group = groups[index]
    seat, name = group.get("seat"), group.get("name")
    return (
        type(seat) is int
        and seat in BOARD_SEATS
        and legacy_parent_seat(report, direction, group)
        and text(name)
        and sum(other.get("seat") == seat for other in groups) == 1
        and field(
            evidence,
            f"/{direction}/{index}",
            "board_strength",
            group.get("board_strength"),
            name,
            "BOARD",
            None,
            day(report["board_date"]),
        )
    )


def paper_report_projection(report, selection, binding):
    """Read original seats from the existing same-revision hashed selection only.

    This projection is private input for the existing producer/candidate pipeline;
    it never changes the public report or invents members from the parent ranks.
    """
    if report.get("selection_mode") != "threshold-v1" or not isinstance(
        selection, dict
    ):
        return report
    private = selection.get("paper_projection")
    if not isinstance(private, dict) or not isinstance(binding, dict):
        return report
    collection = report.get("collection") or {}
    retained = private.get("collection") or {}
    if not isinstance(collection, dict) or not isinstance(retained, dict):
        return report
    if (
        selection.get("schema") != REPORT_SCHEMA
        or selection.get("report_date") != report.get("date")
        or selection.get("revision") != binding.get("revision")
        or private.get("revision") != binding.get("revision")
        or selection.get("source") != binding.get("source")
        or not isinstance(binding.get("projection_sha256"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", binding["projection_sha256"])
        or selection.get("projection_sha256") != binding["projection_sha256"]
        or selection.get("cutoff") != report.get("cutoff")
        or any(
            private.get(key) != report.get(key)
            for key in ("date", "board_date", "board_version", "cutoff")
        )
        or any(
            retained.get(key) != collection.get(key)
            for key in ("targets", "target_evidence", "parent_board")
        )
    ):
        return report
    result = deepcopy(report)
    evidence = result.setdefault("collection", {}).setdefault("evidence", {})
    proofs = retained.get("evidence", {})
    if not isinstance(proofs, dict):
        return report
    for direction in SIGNALS:
        groups = result.setdefault(direction, [])
        hidden = private.get(direction, [])
        if not isinstance(hidden, list) or not all(isinstance(g, dict) for g in hidden):
            continue
        for index, group in enumerate(hidden):
            seat = group.get("seat")
            if (
                any(g.get("seat") == seat for g in groups)
                or sum(g.get("seat") == seat for g in hidden) != 1
                or not legacy_parent_seat(report, direction, group)
            ):
                continue
            old_prefix, new_prefix = (
                f"/{direction}/{index}/",
                f"/{direction}/{len(groups)}/",
            )
            mapped = {
                new_prefix + path[len(old_prefix) :]: proof
                for path, proof in proofs.items()
                if path.startswith(old_prefix)
            }
            if any(
                path in evidence and evidence[path] != proof
                for path, proof in mapped.items()
            ):
                continue
            groups.append(deepcopy(group))
            evidence.update(deepcopy(mapped))
    return result


def signal_source_fields(row, refs):
    yield "labels", "tickerLabels"
    for key, raw_field in (
        ("previous", "trendTemperaturePrev"),
        ("current", "trendTemperatureCurr"),
    ):
        if row.get(key) is not None or raw_field in refs:
            yield key, raw_field


def native_signal(selection, asset, group, when, proof, *, entry=True):
    """Read the existing selection-evidence row and its field references."""
    matching = [
        row
        for row in selection.get("instruments", [])
        if identity(row.get("id")) == identity(asset["instrument_id"])
        and row.get("code") == asset["code"]
        and row.get("group") == group["name"]
    ]
    if len(matching) != 1:
        return None
    (row,) = matching
    expected_day = when.isoformat()
    actual_days = row.get("actual_data_days", [row.get("data_day")])
    if (
        row.get("selected_new_position") is not entry
        or row.get("state") != ("已触发" if entry else "核实后未触发")
        or row.get("relationship") != "直属"
        or not text(row.get("market"))
        or actual_days != [expected_day]
        or row.get("data_day", expected_day) != expected_day
        or row.get("expected_day", row.get("expected_data_day")) != expected_day
        or row.get("expected_data_day", expected_day) != expected_day
        or not isinstance(proof, dict)
        or not text(proof.get("version"))
    ):
        return None
    refs, records = row.get("field_refs", {}), selection.get("field_records", {})
    if not isinstance(refs, dict) or not isinstance(records, dict):
        return None
    expected_identity = {
        "tmId": row["id"],
        "asset": row["market"],
        "tickerSymbol": row["code"],
        "asOfDate": when.isoformat(),
    }
    for _, field in signal_source_fields(row, refs):
        record = records.get(refs.get(field), {})
        if (
            not isinstance(record, dict)
            or not same_raw_identity(record.get("identity"), expected_identity)
            or not isinstance(record.get("fields"), list)
            or field not in record["fields"]
            or not text(record.get("source"))
            or not text(record.get("location"))
            or not text(record.get("sha256"))
            or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"])
            or (
                ("version" in record or selection.get("schema") == REPORT_SCHEMA)
                and record.get("version") != proof["version"]
            )
        ):
            return None
    labels = row.get("labels")
    if isinstance(labels, str):
        labels = [
            label.strip()
            for label in re.split(r"[,，、;；\s]+", labels)
            if label.strip()
        ]
    return {
        "state": "verified",
        "identity": asset["instrument_id"],
        "market": asset["market"],
        "instrument_type": asset["instrument_type"],
        "data_date": when.isoformat(),
        "version": proof["version"],
        "source": "selection-evidence:field_records",
        "value": {
            "previous": row.get("previous"),
            "current": row.get("current"),
            "labels": labels,
            "action": "entry" if entry else "no_signal",
        },
    }


def same_raw_identity(actual, expected):
    return isinstance(actual, dict) and all(
        type(actual.get(key)) is type(value) and actual.get(key) == value
        for key, value in expected.items()
    )


def product_for(kind, market):
    product = kind.strip().lower()
    if product in {"spot", "crypto spot"} and BRIDGE_MARKETS.get(
        market, market,
    ) in {"CRYPTO", "CC"}:
        return "crypto"
    return product


def read_candidate(
    asset, group, prefix, direction, report_day, collection, evidence, facts, *,
    threshold_mode=False,
):
    """Return a routed entry or its best established reason for skipping."""
    if prefix in facts.get("gaps", {}):
        return None, facts["gaps"][prefix]
    market, kind = asset.get("market"), asset.get("instrument_type")
    owner = identity(asset.get("instrument_id"))
    raw_code = asset.get("code")
    if (
        not owner
        or not text(raw_code)
        or not text(market)
        or not text(kind)
        or asset.get("lookup")
        or asset.get("direct_verified") is not True
        or asset.get("platform_match_verified") is not True
        or asset.get("watch_eligible") is not True
    ):
        return None, "eligibility_unverified"
    expected = target(collection, market, report_day)
    if expected is None or not is_opening_data_fresh(
        day(asset.get("data_date")), expected
    ):
        return None, "data_date_unverified"

    board_day = day(collection["targets"]["BOARD"])
    supplement = facts.get("instruments", {}).get(owner, {})
    member = supplement.get("membership")
    if not receipt(member, owner, market, kind, board_day):
        return None, "membership_unverified"
    membership = member["value"]
    if (
        not isinstance(membership, dict)
        or membership.get("direct") is not True
        or type(membership.get("seat")) is not int
        or (
            membership.get("group"),
            membership.get("seat"),
            membership.get("direction"),
        )
        != (group["name"], group["seat"], direction)
        or member["version"] != facts["board_version"]
    ):
        return None, "membership_unverified"

    selection = facts.get("selection")
    signal = (
        native_signal(
            selection, asset, group, expected,
            evidence.get(f"{prefix}/signal_events") or evidence.get(f"{prefix}/trend"),
        )
        if selection is not None
        else supplement.get("signal")
    )
    if not receipt(signal, owner, market, kind, expected):
        return None, "signal_unverified"
    event = SIGNALS[direction][2]
    observation = signal["value"]
    events = asset.get("signal_events")
    if (
        not isinstance(observation, dict)
        or observation.get("action") != "entry"
        or not observation_signal(
            direction, observation.get("previous"), observation.get("current"),
            observation.get("labels"),
        )
        or not isinstance(events, list)
        or event not in events
        or not opening_field_proofs_match(
            asset, observation, evidence, prefix, expected, signal["version"],
        )
    ):
        return None, "signal_unverified"

    if threshold_mode and not verified_direct_member_strength(
        asset, evidence, prefix, owner, market, kind, expected, signal["version"],
        direction,
    ):
        return None, "member_strength_ineligible"
    strength = decimal(asset.get("strength"))
    if not field(
        evidence,
        prefix,
        "strength",
        asset.get("strength"),
        owner,
        market,
        kind,
        expected,
    ):
        strength = None
    candidate, gap = routed_candidate(
        asset, direction, report_day, expected, supplement, facts, strength=strength
    )
    if candidate is not None and threshold_mode:
        candidate.update(group=group["name"], projection_path=prefix)
    return candidate, gap


def routed_candidate(
    asset,
    direction,
    report_day,
    expected,
    supplement,
    facts,
    *,
    strength=None,
    bridge=False,
    inverse=None,
):
    market, kind, raw_code = (
        asset[name] for name in ("market", "instrument_type", "code")
    )
    owner = identity(asset["instrument_id"])
    product = product_for(kind, market)
    event = SIGNALS[direction][2]
    route = supplement.get("route")
    if not receipt(route, owner, market, kind, expected) or not isinstance(
        route["value"], dict
    ):
        return None, "route_unverified"
    route = route["value"]
    if route.get("order_type") != "MARKET":
        return None, "market_order_unsupported"
    price, multiplier = (
        decimal(route.get("reference_price")),
        decimal(route.get("multiplier")),
    )
    lot, code, currency = route.get("lot"), route.get("code"), route.get("currency")
    step = step_size_for({**route, "product": product})
    prefix_code = "CC" if market == "CRYPTO" else market
    if market in {"CN", "SH", "SZ"} and (bridge or market == "CN"):
        if bridge:
            prefix_code, raw_code = a_share_symbol(market, raw_code, explicit=True)
            if raw_code is None:
                return None, "route_unverified"
        else:
            prefix_code = route.get("quote_market")
        if prefix_code not in {"SH", "SZ"} or route.get("quote_market") != prefix_code:
            return None, "route_unverified"
    elif market == "HK" and product == "stock":
        raw_code = hk_symbol(raw_code)
    if "approved_fraction" in route:
        return proportional_candidate(
            asset, owner, product, direction, report_day, expected,
            supplement, route, prefix_code, raw_code, strength, inverse,
        )
    if (
        route.get("environment") != "SIMULATE"
        or not text(route.get("account"))
        or not text(code)
        or not code.startswith(f"{prefix_code}.")
        or not text(currency)
        or currency != asset.get("currency")
        or step is None
        or not price
        or price <= 0
        or not multiplier
        or multiplier <= 0
    ):
        return None, "route_unverified"
    if product not in {"stock", "etf", "future", "crypto"}:
        return None, "route_unverified"
    if product == "etf":
        if inverse is None:
            if type(route.get("leverage")) is not int or route["leverage"] != 1:
                return None, "etf_exposure_unverified"
        elif (
            market != "HK" or direction != "long" or currency != "HKD"
            or code != inverse.code or route.get("inverse_factor") != inverse.factor
        ):
            return None, "etf_exposure_unverified"
    perpetual_terms = {}
    if product == "crypto":
        if market not in {"CC", "CRYPTO"} or multiplier != 1:
            return None, "crypto_route_unverified"
        if route.get("perpetual_verified") is True:
            perpetual_terms = _perpetual_terms(route, currency, direction)
            if not perpetual_terms:
                return None, "crypto_route_unverified"
        elif route.get("spot_verified") is not True or direction != "long":
            return None, "crypto_route_unverified"
    if market in {"CN", "SH", "SZ"}:
        if direction == "short":
            return None, "short_route_unsupported"
        if product == "etf" and route.get("simulated_a_share_etf_verified") is not True:
            return None, "etf_route_unverified"
    if product in {"stock", "etf"} and (
        multiplier != 1
        or (inverse is None and code != f"{prefix_code}.{raw_code}")
    ):
        return None, "route_unverified"
    if product == "crypto" and (
        code != f"{prefix_code}.{raw_code}"
        and (
            route.get("ticker_mapping_verified") is not True
            or identity(route.get("underlying_id")) != owner
        )
    ):
        return None, "crypto_route_unverified"
    if product == "future" and not tradable_contract(
        route, owner, raw_code, market, report_day
    ):
        return None, "future_contract_unverified"

    sessions = (
        {"sessions": {market: supplement["session"]}}
        if "session" in supplement
        else facts
    )
    session = opening(sessions, market, report_day, expected)
    if session is None:
        return None, "opening_unverified"
    return {
        "code": code,
        "instrument_id": owner,
        "market": market,
        "product": product,
        "economic_instrument": raw_code.upper() if product == "future" else code,
        "direction": direction,
        "signal": event,
        "signal_date": expected.isoformat(),
        "reference_price": str(price),
        "multiplier": str(multiplier),
        "lot": quantity_value(step) if product == "crypto" else lot,
        **(
            {"step_size": format_quantity(step)}
            if product == "crypto" and "step_size" in route
            else {}
        ),
        "account": route["account"],
        "currency": currency,
        "order_type": "MARKET",
        "opens_at": session["opens_at"],
        "closes_at": session["closes_at"],
        "timezone": session["timezone"],
        "session_date": session["session_date"],
        "strength": strength,
        **perpetual_terms,
        **({"inverse_factor": inverse.factor} if inverse else {}),
        **(
            {"contract_owner": route["contract_owner"]}
            if product == "future" and text(route.get("contract_owner"))
            else {}
        ),
    }, None


def proportional_candidate(
    asset, owner, product, direction, report_day, expected,
    supplement, route, prefix_code, raw_code, strength, inverse,
):
    market = asset["market"]
    code = route.get("code")
    currency = route.get("currency")
    fraction = str(inverse.entry_fraction) if inverse else "0.02"
    if market == "HK":
        raw_code = hk_symbol(raw_code)
    expected_code = inverse.code if inverse else f"{prefix_code}.{raw_code}"
    if (
        product not in {"stock", "etf"}
        or route.get("environment") != "SIMULATE"
        or route.get("approved_fraction") != fraction
        or not text(currency) or currency != asset.get("currency")
        or not raw_code or code != expected_code
        or (direction == "short" and market != "US")
        or (product == "etf" and prefix_code in {"SH", "SZ"})
    ):
        return None, "route_unverified"
    session = opening(
        {"sessions": {market: supplement["session"]}}, market, report_day, expected,
    )
    if session is None:
        return None, "opening_unverified"
    return {
        "code": code, "instrument_id": owner, "market": market, "product": product,
        "economic_instrument": code, "direction": direction,
        "signal": SIGNALS[direction][2], "signal_date": expected.isoformat(),
        "currency": currency, "order_type": "MARKET", "approved_fraction": fraction,
        "opens_at": session["opens_at"], "closes_at": session["closes_at"],
        "timezone": session["timezone"], "session_date": session["session_date"],
        "strength": strength,
        **({"inverse_factor": inverse.factor} if inverse else {}),
    }, None


def _perpetual_terms(route, currency, direction):
    min_qty = quantity_decimal(route.get("min_qty"))
    max_qty = quantity_decimal(route.get("max_qty"))
    min_notional = decimal(route.get("min_notional"))
    mark_price = decimal(route.get("mark_price"))
    if (
        route.get("contract_type") != "PERPETUAL"
        or type(route.get("leverage")) is not int
        or route["leverage"] != 1
        or currency != "USDT"
        or direction not in {"long", "short"}
        or min_qty is None or min_qty <= 0
        or max_qty is None or max_qty < 0 or (0 < max_qty < min_qty)
        or min_notional is None or min_notional < 0
        or mark_price is None or mark_price <= 0
    ):
        return {}
    return {
        "contract_type": "PERPETUAL",
        "leverage": 1,
        "min_qty": format_quantity(min_qty),
        "max_qty": format_quantity(max_qty),
        "min_notional": str(min_notional),
        "mark_price": str(mark_price),
    }


def bridge_candidates(report, facts):
    rows, skipped, conflicts = {}, [], set()
    for path, preflight in facts["daily_bridge_routes"].items():
        observation = preflight["observation"]
        gap = {
            "code": observation["code"],
            "market": observation["market"],
            "observation_paths": [path],
            "observation_state": observation["state"],
            "observation_missing": observation["missing_fields"],
        }
        if reason := preflight.get("reason"):
            skipped.append(gap | {"reason": reason})
            continue
        asset = preflight["asset"]
        inverse = hk_inverse_observation(observation)
        item, reason = routed_candidate(
            asset,
            "long" if inverse else observation["direction"],
            day(report["date"]),
            day(observation["target_day"]),
            preflight,
            facts,
            bridge=True,
            inverse=inverse,
        )
        if reason:
            skipped.append(gap | {"reason": reason})
        else:
            item.pop("strength")
            if inverse:
                item.update(group=observation["group"], signal=HK_INVERSE_SIGNAL)
            market = "CN" if item["market"] in {"SH", "SZ"} else item["market"]
            key = (market, item["product"], item["economic_instrument"])
            if key not in rows:
                rows[key] = item, [path]
            else:
                prior, paths = rows[key]
                paths.append(path)
                if item != prior:
                    conflicts.add(key)
    for key in sorted(conflicts):
        item, paths = rows[key]
        skipped.append(
            candidate_gap(item | {"observation_paths": paths}, "identity_conflict")
        )
    return [
        item | {"observation_paths": sorted(paths)}
        for key, (item, paths) in rows.items()
        if key not in conflicts
    ], skipped


def candidate_gap(row, reason):
    info = {"code": row["code"], "reason": reason}
    if "observation_paths" in row:
        info.update(market=row["market"], observation_paths=row["observation_paths"])
    return info


def candidates(report, facts):
    if reason := facts.get("report_gap"):
        return [], [{"reason": reason}]
    if "daily_bridge_routes" in facts:
        rows, skipped = bridge_candidates(report, facts)
        if reason := facts.get("daily_bridge_coverage_gap"):
            skipped.append({"reason": reason})
        return rows, skipped
    report = paper_report_projection(
        report, facts.get("selection"), facts.get("paper_binding")
    )
    report_day = day(report.get("date"))
    collection = report.get("collection") or {}
    evidence = collection.get("evidence") or {}
    if not report_day or not board_verified(report, collection, evidence, report_day):
        return [], [{"reason": "board_unverified"}]
    facts = {**facts, "board_version": report["board_version"]}
    rows, skipped = [], []
    daily = "daily_evidence_hash" in facts
    sections = ("direct",) if daily else ("direct", "searchable", "related")
    check_parent = parent_board_requires_entry_check(report)
    for direction in SIGNALS:
        groups = report.get(direction, [])
        verified_seats = set()
        for index, group in enumerate(groups):
            if not board_seat_verified(report, evidence, direction, index):
                if not daily:
                    skipped.append({"reason": "board_seat_unverified"})
                continue
            verified_seats.add(group["seat"])
            if f"/{direction}/{index}" in facts.get("coverage_gaps", ()):
                skipped.append({"reason": "coverage_unverified"})
            for section in sections:
                for offset, asset in enumerate(group.get(section, [])):
                    if check_parent and (gap := parent_class_entry_gap(report, {
                        "group": group.get("name"), "direction": direction,
                        "market": asset.get("market"),
                        "target_day": asset.get("data_date"),
                    })):
                        skipped.append({"code": asset.get("code"), "reason": gap})
                        continue
                    item, reason = read_candidate(
                        asset,
                        group,
                        f"/{direction}/{index}/{section}/{offset}",
                        direction,
                        report_day,
                        collection,
                        evidence,
                        facts,
                        threshold_mode=report.get("selection_mode") == "threshold-v1",
                    )
                    if item is None:
                        skipped.append({"code": asset.get("code"), "reason": reason})
                    else:
                        rows.append(item)
        if daily:
            skipped.extend(
                {
                    "reason": "board_seat_unverified",
                    "direction": direction,
                    "seat": seat,
                }
                for seat in BOARD_SEATS
                if seat not in verified_seats
            )
    rows.sort(
        key=lambda row: (
            row["direction"],
            row["strength"] is None,
            (1 if row["direction"] == "short" else -1) * (row["strength"] or 0),
            row["code"],
        )
    )
    unique = {}
    conflicts = set()
    for row in rows:
        row.pop("strength")
        key = (row["market"], row["product"], row["code"])
        if key in unique and unique[key] != row:
            conflicts.add(key)
        unique.setdefault(key, row)
    for key in conflicts:
        skipped.append({"code": key[-1], "reason": "identity_conflict"})
    return [row for key, row in unique.items() if key not in conflicts], skipped
