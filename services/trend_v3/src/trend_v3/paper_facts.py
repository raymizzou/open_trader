"""Produce planning facts from retained provider records and read-only OpenD."""

import re
from copy import deepcopy
from datetime import datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from .collection_recovery import (
    leaf_matches_retained_anchor,
    member_supersedes_candidate,
    retained_subpool_anchor,
)
from .paper_authority import private_bytes, strict_json
from .paper_evidence import (
    BRIDGE_MARKETS,
    REPORT_SCHEMA,
    SIGNALS,
    TAIPEI,
    a_share_symbol,
    board_seat_verified,
    board_verified,
    bridge_observations,
    continuous_target,
    day,
    decimal,
    direct_member_strength_field,
    effective_direction,
    field,
    format_quantity,
    identity,
    instant,
    member_page_strength_eligible,
    native_signal,
    observation_signal,
    opening_field_proofs_match,
    option_series_opening_eligible,
    paper_report_projection,
    parent_board_requires_entry_check,
    parent_class_entry_gap,
    product_for,
    quantity_decimal,
    quantity_value,
    receipt,
    same_raw_identity,
    signal_source_fields,
    step_size_for,
    strength_meets_direction,
    strength_score,
    target,
    text,
    tradable_contract,
    verified_direct_member_strength,
)
from .paper_futu import BrokerUnavailable, MissedOpening, integer
from .paper_hk_inverse import BROKER_CODES as HK_INVERSE_CODES
from .paper_hk_inverse import PRODUCTS as HK_INVERSE_PRODUCTS
from .paper_hk_inverse import observation_product as hk_inverse_observation
from .paper_hk_inverse import order_product as hk_inverse_order
from .paper_hk_inverse import verify_proxy
from .paper_report import normalize_field_sources

# Futu reports the session date and day type. Regular exchange hours apply
# only to those exact day types. Unsupported/multi-session products stay pending.
EQUITIES = {
    "US": ("America/New_York", "USD", time(9, 30), time(16), time(13)),
    "HK": ("Asia/Hong_Kong", "HKD", time(9, 30), time(16), time(12)),
    "SH": ("Asia/Shanghai", "CNY", time(9, 30), time(15), None),
    "SZ": ("Asia/Shanghai", "CNY", time(9, 30), time(15), None),
}
ASSETS = {
    ("US", "stock"): {"美国股票", "美股"},
    ("US", "etf"): {"美国ETF", "美股ETF"},
    ("HK", "stock"): {"香港股票", "港股"},
    ("HK", "etf"): {"香港ETF", "港股ETF"},
    ("CN", "stock"): {"A股股票", "A股", "中国A股"},
    ("CN", "etf"): {"A股ETF", "中国ETF"},
    ("US", "future"): {"美国期货", "美国股指期货", "美国商品期货"},
    ("HK", "future"): {"香港期货", "香港股指期货"},
    ("CRYPTO", "crypto"): {"加密现货", "加密货币", "加密币"},
}
CRYPTO_ROUTE_SOURCE = (
    "Binance Demo USDS-M route, quote, precision rules and simulation account readback"
)
OPEND_ROUTE_SOURCE = "OpenD route, product, quote, lot and simulation account readback"
LOCATION = re.compile(r"\$(?:\.[A-Za-z_][A-Za-z0-9_]*|\[[0-9]+\])*")
PATH_PARTS = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)|\[([0-9]+)\]")
HOURLY_MEMBER_LOCATION = re.compile(
    r"\$\.(member_observations|subpool_observations|series_observations)"
    r"\[([0-9]+)\]\.members\[[0-9]+\]"
)
SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.-]{0,30}", re.IGNORECASE | re.ASCII)
HSI_HOURS = "(09:15-12:00),(13:00-16:30),(17:00-03:00)"
HSI_MORNING = (time(9, 15), time(12))
HSI_AFTERNOON = (time(13), time(16, 30))
TEMPERATURES = ("冻", "寒", "凉", "平", "温", "热", "沸")


class FactsMissing(ValueError):
    """A specific evidence gap makes an entry ineligible."""


class ObservationTimeUnverified(FactsMissing):
    def __init__(self):
        super().__init__("observation_time_unverified")


def location_value(document, location):
    if not LOCATION.fullmatch(location or ""):
        raise FactsMissing("raw_signal_unverified")
    for key, index in PATH_PARTS.findall(location):
        document = document[key] if key else document[int(index)]
    if not isinstance(document, dict):
        raise FactsMissing("raw_signal_unverified")
    return document


def checked_member_strength_bytes(root, path, sources):
    digests = {source["sha256"] for source in sources if source["path"] == str(path)}
    if len(digests) != 1:
        raise ValueError("member strength evidence digest unverified")
    original = private_bytes(root / path)
    if digests != {sha256(original).hexdigest()}:
        raise ValueError("member strength evidence digest mismatch")
    return original


def verify_component_strength(report, selection, row, root, cutoff):
    if not member_page_strength_eligible(row):
        return False
    proof = row["class_page_evidence"]
    source, location = proof["evidence_source"].split("#", 1)
    path = Path(source)
    report_date, revision = report["date"], selection["revision"]
    if (
        path.is_absolute() or ".." in path.parts
        or len(path.parts) < 3 or path.parts[:2] != (report_date, revision)
    ):
        return False
    sources = [
        *selection["daily_bridge"].get("display_sources", []), *row["sources"],
    ]
    original = checked_member_strength_bytes(root, path, sources)
    document = strict_json(original)
    record = location_value(
        document, location if location.startswith("$") else "$." + location,
    )
    envelope_times(document, cutoff)
    observation_times(document, ("received_at",), cutoff)
    observation_times(record, OBSERVATION_CLOCKS, cutoff)
    observation_times(proof, OBSERVATION_CLOCKS, cutoff)
    market = record.get("market")
    row_market = row["market"]
    owner, target_day = identity(row["identity"]), day(row["target_day"])
    if not (
        record.get("state") == "verified" and record.get("verified") is not False
        and not observation_removed(record)
        and record.get("withdrawn") is not True
        and record.get("report_date") == report_date
        and (record.get("group"), record.get("direction"))
        == (row["group"], row["direction"])
        and owner and identity(record.get("identity")) == owner
        and record.get("code") == row["code"]
        and BRIDGE_MARKETS.get(market, market)
        == BRIDGE_MARKETS.get(row_market, row_market)
        and product_for(record.get("instrument_type") or "", market or "")
        == product_for(row["instrument_type"], row_market)
        and target_day is not None and day(record.get("data_date")) == target_day
        and (not text(report.get("board_version"))
             or record.get("board_version", document.get("board_version"))
             == report["board_version"])
        and text(proof.get("class_page_version"))
        and record.get("class_page_version") == proof["class_page_version"]
        and strength_score(record.get("class_page_strength"))
        == strength_score(proof["class_page_strength"])
    ):
        return False
    if "class_page_source" in proof or "class_page_source" in record:
        frame_source = record["class_page_source"]
        if not text(frame_source) or proof["class_page_source"] != frame_source:
            return False
        frame = Path(frame_source.split("#", 1)[0])
        if (
            frame.parts[:1] != ("frames",)
            or len(frame.parts) < 2 or ".." in frame.parts
        ):
            return False
        checked_member_strength_bytes(root, Path(report_date) / frame, sources)
    return True


def verify_member_page_strength(report, selection, row, root):
    inverse = hk_inverse_observation(row)
    direction = effective_direction(row.get("direction"), inverse=bool(inverse))
    cutoff = instant(selection.get("cutoff"))
    if (
        direction is None or cutoff is None
        or observation_removed(row) or row.get("withdrawn") is True
    ):
        return False
    try:
        component = row.get("class_page_evidence")
        if component is not None and not verify_component_strength(
            report, selection, row, root, cutoff,
        ):
            return False
        labels = (row.get("facts") or {}).get("labels", {})
        source, _, locator = (labels.get("source") or "").partition("#")
        path = Path(source)
        location = locator.partition("#")[0]
        hourly = hourly_member_location(location)
        if (
            path.is_absolute() or ".." in path.parts or len(path.parts) < 3
            or path.parts[:2] != (report["date"], selection["revision"])
        ):
            return False
        original = checked_member_strength_bytes(root, path, row["sources"])
        document = strict_json(original)
        envelope_times(document, cutoff)
        observation_times(document, ("received_at",), cutoff)
        observation_times(labels, OBSERVATION_CLOCKS, cutoff)
        if inverse:
            verify_proxy(
                root / report["date"] / selection["revision"], report, selection, row,
            )
        else:
            row_sources = {Path(source["path"]): source for source in row["sources"]}
            read_observation_source(
                row, "labels", row_sources, {path: original}, {path: document},
                selection, for_paper=True, require_strength=True,
            )
        record = location_value(
            document, location if location.startswith("$") else "$." + location,
        )
        if record.get("withdrawn") is True:
            return False
        fields = ("strength",) if hourly else (
            "class_page_strength", "strength", "trendStrengthLocalCurr",
        )
        scores = {strength_score(record[field]) for field in fields if field in record}
        if component is not None:
            scores.add(strength_score(component["class_page_strength"]))
        return len(scores) == 1 and strength_meets_direction(
            next(iter(scores)), direction,
        )
    except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError):
        return False


def retained_opening_strengths_verified(plan, lines, artifacts, evidence_root):
    report, selection, info = artifacts
    digest = sha256(
        (info["projection_sha256"] + info["selection_sha256"]).encode()
    ).hexdigest()
    if plan["report_version"] != info["revision"] or plan["report_hash"] != digest:
        return False
    observations = retained_bridge(
        report, selection, info, evidence_root, for_paper=True,
    )
    return plan_opening_strengths_verified(
        report, selection, observations, {"lines": list(lines)}, evidence_root, info,
    )


def plan_opening_strengths_verified(
    report, selection, observations, plan, evidence_root, info,
):
    from .paper_exit import EXIT_ACTIONS

    openings = [
        line for line in plan["lines"] if line.get("action") not in EXIT_ACTIONS
    ]
    if not openings:
        return True
    if observations is None:
        return report.get("selection_mode") != "threshold-v1" or (
            direct_opening_strengths_verified(
                report, selection, openings, evidence_root, info,
            )
        )
    by_path = {row["projection_path"]: row for row in observations}
    for line in openings:
        paths = line.get("observation_paths")
        if not isinstance(paths, list) or not paths or not all(
            isinstance(path, str) and path in by_path
            and by_path[path]["state"] == "qualified"
            and verify_member_page_strength(
                report, selection, by_path[path], evidence_root,
            )
            for path in paths
        ):
            return False
    return True


def direct_opening_code_matches(
    line, asset, *, raw, selected, expected, version, report_day,
):
    market, code = asset["market"], asset["code"]
    if line["product"] == "future":
        contract = future_contract_mapping(
            raw.read_bound(selected, "brokerContract", expected, version),
            asset, report_day,
        )
        owner = identity(asset["instrument_id"])
        return contract["code"] == line["code"] and tradable_contract(
            contract | {
                "contract_root": contract["root"], "underlying_id": owner,
                "tradable_contract_verified": True,
            },
            owner, code, market, report_day,
        )
    if line.get("code") == code:
        return True
    if market in {"CN", "SZ", "SH"}:
        market, code = a_share_symbol(market, code)
    if market == "CRYPTO":
        market = "CC"
    return bool(market and code and line.get("code") == f"{market}.{code}")


def direct_opening_cards(report, selection, line, evidence, raw):
    direction = line["direction"]
    if direction not in SIGNALS:
        return
    collection = report["collection"]
    report_day = day(report["date"])
    check_parent = parent_board_requires_entry_check(report)
    for index, group in enumerate(report.get(direction, [])):
        if (
            ("group" in line and group.get("name") != line["group"])
            or not board_seat_verified(report, evidence, direction, index)
        ):
            continue
        group_path = f"/{direction}/{index}"
        for offset, asset in enumerate(group.get("direct", [])):
            market, kind, code = (
                asset.get("market"), asset.get("instrument_type"), asset.get("code"),
            )
            if not (
                market == line["market"] and text(market) and text(kind) and text(code)
                and product_for(kind, market) == line["product"]
                and (owner := identity(asset.get("instrument_id"))) is not None
                and owner == line["instrument_id"]
                and not asset.get("lookup")
                and all(asset.get(flag) is True for flag in (
                    "direct_verified", "platform_match_verified", "watch_eligible",
                ))
            ):
                continue
            expected = target(collection, market, report_day)
            if (
                expected is None or day(asset.get("data_date")) != expected
                or expected.isoformat() != line["signal_date"]
                or (check_parent and parent_class_entry_gap(report, {
                    "group": group["name"], "direction": direction, "market": market,
                    "target_day": asset["data_date"],
                }))
            ):
                continue
            path = f"{group_path}/direct/{offset}"
            if line.get("projection_path", path) != path:
                continue
            signal = native_signal(
                selection, asset, group, expected,
                evidence.get(f"{path}/signal_events") or evidence.get(f"{path}/trend"),
            )
            if signal is None:
                continue
            try:
                verify_membership(report, asset, group, group_path)
                selected = direct_selection(selection, asset, group)
                if direct_opening_code_matches(
                    line, asset, raw=raw, selected=selected, expected=expected,
                    version=signal["version"], report_day=report_day,
                ):
                    yield path, asset, expected, signal["version"], selected
            except (
                AttributeError, IndexError, KeyError, OSError, TypeError, ValueError,
            ):
                continue


def direct_opening_strengths_verified(report, selection, openings, evidence_root, info):
    selection = normalize_field_sources(selection, report["date"])
    report = paper_report_projection(report, selection, info)
    collection = report["collection"]
    evidence = collection["evidence"]
    if not board_verified(report, collection, evidence, day(report["date"])):
        return False
    raw = RawEvidence(evidence_root, selection)
    for line in openings:
        cards = list(direct_opening_cards(report, selection, line, evidence, raw))
        if len(cards) != 1:
            return False
        [(path, asset, expected, version, selected)] = cards
        market, kind = asset["market"], asset["instrument_type"]
        owner, direction = line["instrument_id"], line["direction"]
        try:
            verify_direct_strength(
                asset, evidence, path, owner, market, kind, expected, version,
                direction, raw, selected,
            )
        except FactsMissing:
            return False
    return True


class RawEvidence:
    def __init__(self, root, selection):
        self.root = root
        self.records = selection.get("field_records") or {}
        self.cache = {}

    def read_bound(self, selected, field, expected, version):
        record = self.records.get((selected.get("field_refs") or {}).get(field))
        expected_identity = {
            "tmId": selected["id"], "asset": selected["market"],
            "tickerSymbol": selected["code"], "asOfDate": expected.isoformat(),
        }
        if not (
            isinstance(record, dict)
            and same_raw_identity(record.get("identity"), expected_identity)
            and isinstance(record.get("fields"), list) and field in record["fields"]
            and all(text(record.get(key)) for key in ("source", "location", "sha256"))
            and re.fullmatch(r"[0-9a-f]{64}", record["sha256"])
            and record.get("version") == version
        ):
            raise FactsMissing("raw_signal_unverified")
        return self.read(selected, field)

    def read(self, selected, field):
        proof = self.records.get(selected.get("field_refs", {}).get(field), {})
        source = Path(proof.get("source") or "")
        if (
            source.is_absolute()
            or len(source.parts) < 2
            or ".." in source.parts
            or not day(source.parts[0])
            or field not in proof.get("fields", [])
        ):
            raise FactsMissing("raw_signal_unverified")
        path = self.root / source
        if path not in self.cache:
            data = private_bytes(path)
            self.cache[path] = (sha256(data).hexdigest(), strict_json(data))
        digest, document = self.cache[path]
        if digest != proof.get("sha256"):
            raise FactsMissing("raw_signal_unverified")
        value = location_value(document, proof.get("location"))
        if not same_raw_identity(value, proof["identity"]):
            raise FactsMissing("raw_signal_unverified")
        if field not in value:
            raise FactsMissing("raw_signal_unverified")
        if "record" in proof and (
            field not in proof["record"]
            or type(value[field]) is not type(proof["record"][field])
            or value[field] != proof["record"][field]
        ):
            raise FactsMissing("raw_signal_unverified")
        return value[field]

    def signal(self, selected):
        for key, raw_field in signal_source_fields(
            selected, selected.get("field_refs") or {},
        ):
            if self.read(selected, raw_field) != selected.get(key):
                raise FactsMissing("raw_signal_unverified")


def proof(asset, data_day, version, value, source):
    return {
        "identity": asset["instrument_id"],
        "data_date": data_day.isoformat(),
        "market": asset["market"],
        "instrument_type": asset["instrument_type"],
        "version": version,
        "state": "verified",
        "value": value,
        "source": source,
    }


def direct_selection(selection, asset, group):
    rows = [
        row
        for row in selection.get("instruments", [])
        if identity(row.get("id")) == identity(asset.get("instrument_id"))
        and row.get("code") == asset.get("code")
        and row.get("group") == group.get("name")
    ]
    if len(rows) == 1 and rows[0].get("relationship") == "直属":
        return rows[0]
    raise FactsMissing("membership_unverified")


def group_coverage_verified(report, group, group_path):
    expected = day(report.get("board_date"))
    evidence = report["collection"]["evidence"]
    coverage = group.get("coverage")
    return (
        isinstance(coverage, dict)
        and coverage.get("state") == "complete"
        and isinstance(coverage.get("instrument_ids"), list)
        and all(
            field(
                evidence,
                group_path,
                name,
                group.get(name),
                group.get("name"),
                "BOARD",
                None,
                expected,
            )
            and evidence[f"{group_path}/{name}"]["version"] == report["board_version"]
            for name in ("coverage", "board_strength")
        )
    )


def verify_membership(report, asset, group, group_path):
    if not group_coverage_verified(report, group, group_path) or identity(
        asset["instrument_id"]
    ) not in {identity(member) for member in group["coverage"]["instrument_ids"]}:
        raise FactsMissing("membership_unverified")


def coverage_matches_projection(group):
    sections = [group.get(name, []) for name in ("direct", "searchable", "related")]
    if not all(isinstance(assets, list) for assets in sections):
        return False
    members = [
        identity(asset.get("instrument_id")) if isinstance(asset, dict) else None
        for assets in sections
        for asset in assets
    ]
    covered = [identity(member) for member in group["coverage"]["instrument_ids"]]
    return all(members) and len(set(members)) == len(members) and covered == members


def session_time(
    broker,
    code,
    quote_market,
    report_day,
    data_day,
    now,
    *,
    future=None,
    allow_late=False,
):
    if future is None:
        timezone, currency, opens, closes, half_close = EQUITIES[quote_market]
    else:
        timezone, currency = future["timezone"], future["currency"]
    stamp = report_day.isoformat()
    days = broker.planning_quote(
        "request_trading_days", code=code, start=stamp, end=stamp
    )
    if not days:
        raise FactsMissing("market_no_session")
    if len(days) != 1 or days[0].get("time") != stamp:
        raise FactsMissing("opening_unverified")
    kind = days[0].get("trade_date_type")
    if future is not None:
        sitting = future["sittings"].get(kind)
        if sitting is None:
            raise FactsMissing("future_session_unverified")
        opens, closes = sitting
    elif kind == "MORNING" and half_close:
        closes = half_close
    elif kind != "WHOLE":
        raise FactsMissing("opening_unverified")
    zone = ZoneInfo(timezone)
    opening = datetime.combine(report_day, opens, zone)
    closing = datetime.combine(report_day, closes, zone)
    if opening >= closing:
        raise FactsMissing("opening_unverified")
    session = {
        "state": "verified",
        "source": "OpenD request_trading_days and regular exchange hours",
        "market": quote_market,
        "report_date": stamp,
        "session_date": stamp,
        "data_date": data_day.isoformat(),
        "opens_at": opening.isoformat(),
        "closes_at": closing.isoformat(),
        "timezone": timezone,
        "session": "regular",
    }
    if now >= opening and (not allow_late or now.astimezone(zone).date() != report_day):
        raise FactsMissing("missed_open")
    return session, currency


def exact_row(rows, code, reason):
    if len(rows) != 1 or rows[0].get("code") != code:
        raise FactsMissing(reason)
    return rows[0]


def quotes(
    broker,
    code,
    quote_market,
    product,
    direction,
    when,
    zone,
    now,
    *,
    future=None,
    bridge=False,
    live=False,
):
    kind = {"stock": "STOCK", "etf": "ETF", "future": "FUTURE"}[product]
    basic = exact_row(
        broker.planning_quote(
            "get_stock_basicinfo",
            market=quote_market,
            stock_type=kind,
            code_list=[code],
        ),
        code,
        "product_unverified",
    )
    if (bridge or live) and basic.get("suspension") is True:
        raise FactsMissing("market_halted")
    if (
        basic.get("stock_type") != kind
        or (basic.get("suspension") is not False and basic.get("suspension") != "N/A")
        or basic.get("delisting") is not False
        or (product == "future" and basic.get("main_contract") is not False)
    ):
        raise FactsMissing("product_unverified")
    snapshot = exact_row(
        broker.planning_quote("get_market_snapshot", code_list=[code]),
        code,
        "reference_price_unverified",
    )
    if (bridge or live) and (
        snapshot.get("suspension") is True or snapshot.get("sec_status") == "SUSPENDED"
    ):
        raise FactsMissing("market_halted")
    normal = {"NORMAL"}
    if live:
        normal.update({"AFTER_COMBINATION", "AFTER_TRANSACTION"})
    if (
        snapshot.get("suspension") is not False
        or snapshot.get("sec_status") not in normal
    ):
        raise FactsMissing("market_status_unverified")
    try:
        stamped = datetime.fromisoformat(snapshot.get("update_time") or "")
    except (TypeError, ValueError) as error:
        raise FactsMissing("reference_price_unverified") from error
    local = (
        stamped.replace(tzinfo=zone)
        if stamped.tzinfo is None
        else stamped.astimezone(zone)
    )
    if local > now or local.date() not in {when, now.astimezone(zone).date()}:
        raise FactsMissing("reference_price_unverified")
    price = decimal(snapshot.get("last_price"))
    lot = integer(basic.get("lot_size"))
    if not price or price <= 0:
        raise FactsMissing("reference_price_unverified")
    expiry = None
    if future is not None:
        expiry = verify_future_quote(
            basic, snapshot, lot, future, now.astimezone(zone).date()
        )
        lot = 1
    elif not lot or lot < 1 or lot != integer(snapshot.get("lot_size")):
        raise FactsMissing("reference_price_or_lot_unverified")
    if direction == "short" and product != "future":
        borrow = integer(snapshot.get("short_available_volume"))
        if snapshot.get("enable_short_sell") is not True or not borrow or borrow < lot:
            raise FactsMissing("short_capacity_unverified")
    return price, lot, expiry


def _late_crypto_terms(broker, line, now):
    try:
        opens, closes = instant(line.get("opens_at")), instant(line.get("closes_at"))
        zone = ZoneInfo(line["timezone"])
        if (
            opens is None or closes is None or not opens <= now < closes
            or now.astimezone(zone).date().isoformat() != line.get("session_date")
        ):
            return None, "opening_unverified"
        expected_step = step_size_for(line)
        if (
            line.get("currency") != "USDT"
            or line.get("direction") not in {"long", "short"}
            or type(line.get("leverage")) is not int
            or line["leverage"] != 1
            or decimal(line.get("multiplier")) != 1
            or expected_step is None
        ):
            return None, "crypto_route_unverified"
        try:
            quote = broker.planning_quote(
                "quote", code=line["code"], market="CRYPTO", product="crypto"
            )
        except BrokerUnavailable:
            market_open = getattr(broker, "market_open", None)
            if callable(market_open) and market_open(line) is False:
                return None, "market_not_open"
            return None, "execution_conditions_unverified"
        if not isinstance(quote, dict):
            return None, "crypto_route_unverified"
        if quote.get("status") != "TRADING":
            return None, "market_not_open"
        if (
            quote.get("contract_type") != "PERPETUAL"
            or quote.get("code") != line["code"]
            or quote.get("currency") != "USDT"
            or quote.get("quote_asset") != "USDT"
            or type(quote.get("leverage")) is not int
            or quote["leverage"] != 1
            or decimal(quote.get("multiplier")) != 1
        ):
            return None, "crypto_route_unverified"
        price = decimal(quote.get("reference_price"))
        mark = decimal(quote.get("mark_price"))
        if price is None or price <= 0 or mark is None or mark <= 0:
            return None, "reference_price_unverified"
        step = quantity_decimal(quote.get("step_size"))
        if step is None or step != expected_step:
            return None, "reference_price_or_lot_unverified"
        minimum = quantity_decimal(quote.get("min_qty"))
        maximum = quantity_decimal(quote.get("max_qty"))
        min_notional = decimal(quote.get("min_notional"))
        if (
            minimum is None or minimum <= 0
            or maximum is None or maximum < 0 or (0 < maximum < minimum)
            or min_notional is None or min_notional < 0
        ):
            return None, "crypto_route_unverified"
        account = broker.planning_account("CRYPTO", "crypto", "USDT", line["code"], "1")
        if account != line.get("account"):
            return None, "simulate_account_unavailable"
    except MissedOpening:
        raise
    except (KeyError, OSError, RuntimeError, TypeError, ValueError):
        return None, "execution_conditions_unverified"
    return (
        line | {
            "reference_price": str(price),
            "mark_price": str(mark),
            "min_qty": format_quantity(minimum),
            "max_qty": format_quantity(maximum),
            "min_notional": str(min_notional),
        },
        None,
    )


def late_execution_terms(broker, line, now):
    """Recheck the frozen instrument and price the full approved quantity today."""
    if line.get("product") == "crypto" and line.get("contract_type") == "PERPETUAL":
        return _late_crypto_terms(broker, line, now)
    code, product = line["code"], line["product"]
    market = code.split(".", 1)[0]
    trade_date = day(line["session_date"])
    zone = ZoneInfo(line["timezone"])
    normal_equity = (
        line.get("action") == "exit-long" or hk_inverse_order(line) is not None
    )
    future = None
    try:
        if product == "future":
            info = exact_row(
                broker.planning_quote("get_future_info", code_list=[code]),
                code,
                "future_contract_unverified",
            )
            expected_owner = line.get("contract_owner") or (
                "HK.800000" if market == "HK" else line["economic_instrument"]
            )
            size = decimal(info.get("size"))
            if (
                not isinstance(info.get("owner"), str)
                or info["owner"].upper() != expected_owner.upper()
                or size != decimal(line["multiplier"])
            ):
                raise FactsMissing("future_specification_unverified")
            currency, zone_name, sittings, native_lot = future_session_terms(
                info,
                market,
                "HSI" if market == "HK" and code.startswith("HK.HSI") else "",
                size,
            )
            if currency != line["currency"] or zone_name != line["timezone"]:
                raise FactsMissing("future_session_unverified")
            future = {
                "timezone": zone_name,
                "currency": currency,
                "sittings": sittings,
                "native_lot": native_lot,
                "last_trade_time": info.get("last_trade_time"),
            }
        session, currency = session_time(
            broker,
            code,
            market,
            trade_date,
            day(line["signal_date"]),
            now,
            future=future,
            allow_late=True,
        )
        price, lot, expiry = quotes(
            broker,
            code,
            market,
            product,
            line["direction"],
            trade_date,
            zone,
            now,
            future=future,
            live=not normal_equity,
            bridge=normal_equity,
        )
        closes = instant(session["closes_at"])
        if future and expiry == trade_date:
            if market == "HK":
                closes = min(closes, datetime.combine(trade_date, time(16), zone))
            last = datetime.fromisoformat(future["last_trade_time"])
            if now >= min(
                closes, last.replace(tzinfo=zone) if last.tzinfo is None else last
            ):
                raise FactsMissing("future_expiry_unverified")
        if (
            currency != line["currency"]
            or instant(session["opens_at"]) != instant(line["opens_at"])
            or closes != instant(line["closes_at"])
        ):
            raise FactsMissing("opening_unverified")
        if lot != line["lot"]:
            raise FactsMissing("reference_price_or_lot_unverified")
    except FactsMissing as error:
        return None, str(error)
    except (BrokerUnavailable, KeyError, OSError, TypeError, ValueError):
        return None, "execution_conditions_unverified"
    return line | {"reference_price": str(price)}, None


def verify_future_quote(basic, snapshot, native_lot, future, report_day):
    expiry_dates = {
        day(value[:10])
        for value in (
            future["last_trade_time"],
            basic.get("last_trade_time"),
            snapshot.get("future_last_trade_time"),
        )
        if isinstance(value, str) and value not in {"", "N/A"}
    }
    if len(expiry_dates) != 1:
        raise FactsMissing("future_expiry_unverified")
    (expiry,) = expiry_dates
    if expiry is None or expiry < report_day:
        raise FactsMissing("future_expiry_unverified")
    expected = future["native_lot"]
    if native_lot != expected or integer(snapshot.get("lot_size")) != expected:
        raise FactsMissing("future_quantity_unit_unverified")
    return expiry


def future_session_terms(info, market, root, size):
    currency = info.get("price_currency")
    trade_time = info.get("trade_time") or ""
    zone = info.get("time_zone")
    if market == "HK" and root == "HSI" and info.get("type") == "股指期货":
        if size != 50:
            raise FactsMissing("future_quantity_unit_unverified")
        if currency not in {"HKD", "港币", "港幣"}:
            raise FactsMissing("future_currency_unverified")
        if (
            zone not in {"CCT", "Asia/Hong_Kong"}
            or re.sub(r"\s+", "", trade_time) != HSI_HOURS
        ):
            raise FactsMissing("future_session_unverified")
        return (
            "HKD",
            "Asia/Hong_Kong",
            {
                "WHOLE": HSI_MORNING,
                "MORNING": HSI_MORNING,
                "AFTERNOON": HSI_AFTERNOON,
            },
            size,
        )
    if market != "US":
        raise FactsMissing("future_session_unverified")
    if currency != "USD":
        raise FactsMissing("future_currency_unverified")
    trading = re.fullmatch(r"([0-9]{2}:[0-9]{2})\s*-\s*([0-9]{2}:[0-9]{2})", trade_time)
    if not trading or zone != "America/New_York":
        raise FactsMissing("future_session_unverified")
    return (
        "USD",
        zone,
        {
            "WHOLE": (time.fromisoformat(trading[1]), time.fromisoformat(trading[2])),
        },
        1,
    )


def future_contract_mapping(mapped, asset, report_day):
    if not isinstance(mapped, dict):
        raise FactsMissing("future_contract_unverified")
    code, root, month = (mapped.get(key) for key in ("code", "root", "delivery_month"))
    market = asset["market"]
    if (
        not isinstance(code, str)
        or not code.startswith(market + ".")
        or not text(root)
        or not text(month) or day(month + "-01") is None
        or mapped.get("underlying") != asset["code"]
        or day(mapped.get("as_of")) != report_day
    ):
        raise FactsMissing("future_contract_unverified")
    return mapped


def read_future_mapping(raw, selected, asset, report_day):
    try:
        mapped = raw.read(selected, "brokerContract")
    except ObservationTimeUnverified:
        raise
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise FactsMissing("future_contract_unverified") from error
    return future_contract_mapping(mapped, asset, report_day)


def actual_future(broker, raw, selected, asset, report_day, *, mapping=None):
    mapped = mapping if mapping is not None else read_future_mapping(
        raw, selected, asset, report_day,
    )
    code, root, month = (mapped[key] for key in ("code", "root", "delivery_month"))
    market = asset["market"]
    info = exact_row(
        broker.planning_quote("get_future_info", code_list=[code]),
        code,
        "future_contract_unverified",
    )
    size = decimal(info.get("size"))
    if not size or size <= 0:
        raise FactsMissing("future_specification_unverified")
    expected_owner = mapped.get("broker_owner", mapped["underlying"])
    if (
        not isinstance(expected_owner, str)
        or info.get("owner") != expected_owner
        or (market == "HK" and root == "HSI" and expected_owner != "HK.800000")
    ):
        raise FactsMissing("future_underlying_unverified")
    currency, timezone, sittings, native_lot = future_session_terms(
        info, market, root, size
    )
    return {
        "code": code,
        "multiplier": str(size),
        "currency": currency,
        "timezone": timezone,
        "sittings": sittings,
        "native_lot": native_lot,
        "last_trade_time": info.get("last_trade_time"),
        "route": {
            "contract_root": root,
            "contract_owner": expected_owner,
            "delivery_month": month,
            "underlying_id": asset["instrument_id"],
            "tradable_contract_verified": True,
        },
    }


def has_crypto_perpetual_broker(broker):
    try:
        read_scope = getattr(broker, "account_scope", None)
        if not callable(read_scope):
            return False
        return any(
            isinstance(account, dict)
            and account.get("category") == "futures"
            and account.get("market") in ("CRYPTO", "CC")
            and account.get("currency") == "USDT"
            for account in read_scope().values()
        )
    except Exception:
        return False


def crypto_query_code(raw_code, currency):
    if currency not in (None, "USD", "USDT"):
        raise FactsMissing("currency_unverified")
    if not isinstance(raw_code, str):
        raise FactsMissing("crypto_route_unverified")
    prefix, dot, symbol = raw_code.rpartition(".")
    if dot and prefix not in {"CRYPTO", "CC"}:
        raise FactsMissing("crypto_route_unverified")
    if pair := re.fullmatch(r"([A-Z0-9]{1,16})[-/]([A-Z0-9]{1,16})", symbol):
        base, quote = pair.groups()
        if quote not in {"USD", "USDT"} or currency not in (None, quote):
            raise FactsMissing("currency_unverified")
        return f"CRYPTO.{base}-{quote}", base
    if contract := re.fullmatch(r"([A-Z0-9]{1,16})USDT", symbol):
        if currency not in (None, "USDT"):
            raise FactsMissing("currency_unverified")
        return f"CRYPTO.{symbol}", contract[1]
    if (
        re.fullmatch(r"[A-Z0-9]{1,16}", symbol)
        and symbol != "USDT"
        and not symbol.endswith(("USD", "USDC", "EUR", "FDUSD", "BUSD"))
    ):
        return f"CRYPTO.{symbol}-USDT", symbol
    raise FactsMissing("crypto_route_unverified")


def build_crypto_route(broker, asset, direction, report_day, when, now):
    if (
        not has_crypto_perpetual_broker(broker)
        or asset["market"] not in {"CRYPTO", "CC"}
        or direction not in {"long", "short"}
    ):
        raise FactsMissing("crypto_route_unverified")
    if when != report_day - timedelta(days=1):
        raise FactsMissing("data_date_unverified")
    query_code, expected_base = crypto_query_code(asset["code"], asset.get("currency"))
    opening = datetime.combine(report_day, time(0), TAIPEI)
    closing = datetime.combine(report_day + timedelta(days=1), time(0), TAIPEI)
    if now >= closing:
        raise FactsMissing("missed_open")
    quote = broker.planning_quote(
        "quote", code=query_code, market="CRYPTO", product="crypto",
    )
    code = f"CC.{expected_base}USDT"
    if not isinstance(quote, dict) or (
        quote.get("contract_type") != "PERPETUAL"
        or quote.get("status") != "TRADING"
        or quote.get("currency") != "USDT"
        or quote.get("quote_asset") != "USDT"
        or quote.get("base_asset") != expected_base
        or quote.get("code") != code
        or type(quote.get("leverage")) is not int
        or quote["leverage"] != 1
        or decimal(quote.get("multiplier")) != 1
    ):
        raise FactsMissing("crypto_route_unverified")
    price = decimal(quote.get("reference_price"))
    mark = decimal(quote.get("mark_price"))
    if price is None or price <= 0 or mark is None or mark <= 0:
        raise FactsMissing("reference_price_unverified")
    step = quantity_decimal(quote.get("step_size"))
    minimum = quantity_decimal(quote.get("min_qty"))
    maximum = quantity_decimal(quote.get("max_qty"))
    notional = decimal(quote.get("min_notional"))
    if (
        step is None or step <= 0
        or minimum is None or minimum <= 0
        or maximum is None or maximum < 0 or (0 < maximum < minimum)
        or notional is None or notional < 0
    ):
        raise FactsMissing("crypto_route_unverified")
    account = broker.planning_account("CRYPTO", "crypto", "USDT", code, "1")
    if not account:
        raise FactsMissing("simulate_account_unavailable")
    return {
        "code": code,
        "currency": "USDT",
        "account": account,
        "step_size": quantity_value(step),
        "lot": quantity_value(step),
        "min_qty": quantity_value(minimum),
        "max_qty": quantity_value(maximum),
        "min_notional": str(notional),
        "mark_price": str(mark),
        "multiplier": "1",
        "leverage": 1,
        "contract_type": "PERPETUAL",
        "perpetual_verified": True,
        "ticker_mapping_verified": True,
        "underlying_id": asset["instrument_id"],
        "reference_price": str(price),
        "order_type": "MARKET",
        "environment": "SIMULATE",
    }, {
        "state": "verified",
        "source": "Binance Demo USDS-M 7x24 perpetual session",
        "market": "CRYPTO",
        "report_date": report_day.isoformat(),
        "session_date": report_day.isoformat(),
        "data_date": when.isoformat(),
        "opens_at": opening.isoformat(),
        "closes_at": closing.isoformat(),
        "timezone": "Asia/Taipei",
        "session": "continuous",
    }


def build_route(
    broker,
    raw,
    selected,
    asset,
    product,
    direction,
    report_day,
    when,
    now,
    *,
    bridge=False,
    allow_late=False,
    future=None,
    future_mapping=None,
    inverse=None,
    verified_session=None,
):
    market = asset["market"]
    symbol = asset["code"]
    extra = {}
    if product == "crypto":
        return build_crypto_route(broker, asset, direction, report_day, when, now)
    if product not in {"stock", "etf", "future"} or not SYMBOL.fullmatch(symbol):
        raise FactsMissing("route_unverified")
    if product == "future":
        if future is None:
            future = actual_future(
                broker, raw, selected, asset, report_day, mapping=future_mapping,
            )
        extra = future["route"]
    quote_market = market
    if market == "CN" or (bridge and market in {"SH", "SZ"}):
        if direction == "short":
            raise FactsMissing("short_route_unsupported")
        if product == "etf":
            raise FactsMissing("a_share_etf_route_unverified")
        if bridge:
            quote_market, symbol = a_share_symbol(market, symbol, explicit=True)
            if quote_market is None:
                raise FactsMissing("route_unverified")
        elif re.fullmatch(r"6[0-9]{5}", symbol):
            quote_market = "SH"
        elif re.fullmatch(r"[03][0-9]{5}", symbol):
            quote_market = "SZ"
        else:
            raise FactsMissing("route_unverified")
        extra["quote_market"] = quote_market
    if inverse is not None:
        if (market, product, direction) != ("HK", "etf", "long"):
            raise FactsMissing("etf_exposure_unverified")
        extra["inverse_factor"] = inverse.factor
    elif product == "etf":
        if (
            type(leverage := raw.read(selected, "etfLeverage")) is not int
            or leverage != 1
        ):
            raise FactsMissing("etf_exposure_unverified")
        extra["leverage"] = 1
    if future is None and quote_market not in EQUITIES:
        raise FactsMissing("opening_unverified")
    code = future["code"] if future else f"{quote_market}.{symbol}"
    if inverse is not None:
        code = inverse.code
    elif market == "HK" and (code in HK_INVERSE_CODES or symbol in HK_INVERSE_PRODUCTS):
        raise FactsMissing("etf_exposure_unverified")
    if bridge and future is None:
        timezone, _, usual_open, _, _ = EQUITIES[quote_market]
        # Supported whole and half sessions share their opening time.
        zone = ZoneInfo(timezone)
        if now >= datetime.combine(report_day, usual_open, zone) and (
            not allow_late or now.astimezone(zone).date() != report_day
        ):
            raise FactsMissing("missed_open")
    session, currency = verified_session or session_time(
        broker,
        code,
        quote_market,
        report_day,
        when,
        now,
        future=future,
        allow_late=allow_late,
    )
    session["market"] = market
    zone = ZoneInfo(session["timezone"])
    price, lot, expiry = quotes(
        broker,
        code,
        quote_market,
        product,
        direction,
        when,
        zone,
        now,
        future=future,
        bridge=bridge,
    )
    if expiry == report_day and market == "HK":
        close = datetime.fromisoformat(session["closes_at"])
        expiry_close = datetime.combine(report_day, time(16), zone)
        session["closes_at"] = min(close, expiry_close).isoformat()
    if asset.get("currency") not in (None, currency):
        raise FactsMissing("currency_unverified")
    multiplier = future["multiplier"] if future else "1"
    account = broker.planning_account(quote_market, product, currency, code, multiplier)
    if not account:
        raise FactsMissing("simulate_account_unavailable")
    route = {
        **extra,
        "code": code,
        "currency": currency,
        "account": account,
        "lot": lot,
        "multiplier": multiplier,
        "reference_price": str(price),
        "order_type": "MARKET",
        "environment": "SIMULATE",
    }
    return route, session


def produce(report, selection, info, evidence_root, broker, now, *, allow_late=False):
    """Only ask OpenD about assets with report, membership and raw signal evidence."""
    report = deepcopy(report)
    selection = normalize_field_sources(selection, report["date"])
    digest = sha256(
        (info["projection_sha256"] + info["selection_sha256"]).encode()
    ).hexdigest()
    facts = {
        "report_version": info["revision"],
        "report_revision": int(info["revision"][1:]),
        "selection": selection,
        "paper_binding": {
            key: info.get(key) for key in ("revision", "source", "projection_sha256")
        },
        "instruments": {},
        "gaps": {},
        "coverage_gaps": [],
        "daily_evidence_hash": digest,
    }
    observations = retained_bridge(
        report, selection, info, evidence_root, for_paper=True
    )
    if observations is not None:
        if now < instant(info["cutoff"]):
            raise ValueError("daily observation evidence unverified")
        facts["previous_close_planning"] = (
            instant(info["cutoff"]).astimezone(TAIPEI).date()
            == day(report["date"]) - timedelta(days=1)
        )
        facts["report_context"] = {
            "release": info["source"]["commit"], "cutoff": info["cutoff"],
        }
        facts["daily_bridge_routes"] = preflight_observations(
            observations,
            report,
            selection,
            evidence_root,
            broker,
            now,
            allow_late=allow_late,
        )
        if all(row["state"] == "rejected" for row in observations):
            facts["daily_bridge_coverage_gap"] = bridge_coverage_gap(
                report, observations
            )
        return report, facts
    report = paper_report_projection(report, selection, info)
    collection = report.get("collection") or {}
    evidence = collection.get("evidence") or {}
    report_day = day(report["date"])
    board = selection.get("board")
    if (
        not board_verified(report, collection, evidence, report_day)
        or (
            "board" in selection
            and (
                not isinstance(board, dict)
                or board.get("board_date") != report["board_date"]
                or board.get("edition") != report["board_version"]
            )
        )
        or (
            selection.get("schema") == REPORT_SCHEMA
            and target(collection, "BOARD", report_day) != day(report["board_date"])
        )
    ):
        facts["report_gap"] = "board_unverified"
        return report, facts
    check_parent = parent_board_requires_entry_check(report)
    raw = RawEvidence(evidence_root, selection)
    for direction in SIGNALS:
        groups = report.get(direction, [])
        for number, group in enumerate(groups):
            if not board_seat_verified(report, evidence, direction, number):
                continue
            group_path = f"/{direction}/{number}"
            if group_coverage_verified(report, group, group_path):
                coverage_gap = not coverage_matches_projection(group)
            else:
                # Direct cards already report their unverified membership individually.
                coverage_gap = not group.get("direct")
            if coverage_gap:
                facts["coverage_gaps"].append(group_path)
            for offset, asset in enumerate(group.get("direct", [])):
                if (
                    not all(
                        asset.get(flag) is True
                        for flag in ("direct_verified", "platform_match_verified")
                    )
                    or type(asset.get("watch_eligible")) is not bool
                    or asset.get("lookup")
                    or not identity(asset.get("instrument_id"))
                    or not all(
                        text(asset.get(name))
                        for name in ("code", "market", "instrument_type")
                    )
                ):
                    continue
                path = f"{group_path}/direct/{offset}"
                if check_parent and (gap := parent_class_entry_gap(report, {
                    "group": group.get("name"), "direction": direction,
                    "market": asset.get("market"), "target_day": asset.get("data_date"),
                })):
                    facts["gaps"][path] = gap
                    continue
                try:
                    record_facts(
                        report,
                        facts,
                        raw,
                        broker,
                        group,
                        asset,
                        path,
                        direction,
                        now,
                        allow_late=allow_late,
                    )
                except FactsMissing as error:
                    facts["gaps"][path] = str(error)
                except (OSError, KeyError, IndexError, ValueError, TypeError):
                    facts["gaps"][path] = "raw_or_route_evidence_unavailable"
                except BrokerUnavailable:
                    facts["gaps"][path] = "paper_market_facts_unavailable"
    return report, facts


def bridge_coverage_gap(report, observations):
    """Prove the discovery scope only when reporting an absence of candidates."""
    collection = report.get("collection") or {}
    parent = collection.get("parent_board") or {}
    rows = parent.get("groups")
    report_day = day(report.get("date"))
    observed, cutoff = instant(parent.get("observed_at")), instant(report.get("cutoff"))
    edition = report.get("board_version")
    if (
        parent.get("state") != "verified"
        or parent.get("complete") is not True
        or not text(parent.get("source"))
        or not text(edition)
        or parent.get("version") != edition
        or observed is None
        or cutoff is None
        or observed > cutoff
        or observed.astimezone(TAIPEI).date() != report_day
        or not isinstance(rows, list)
        or not rows
        or type(parent.get("row_count")) is not int
        or parent["row_count"] != len(rows)
    ):
        return "daily_board_coverage_unverified"
    if report.get("selection_mode") != "threshold-v1":
        return "daily_class_coverage_unverified"

    expected_classes = {"short": {}, "long": {}}
    common_day = target(collection, "BOARD", report_day)
    if common_day != day(parent.get("data_date")) or common_day != day(
        report.get("board_date")
    ):
        common_day = None
    target_proofs = collection.get("target_evidence", {})
    calendar_targets = {
        market: target(collection, market, report_day)
        for market, value in collection.get("targets", {}).items()
        if value is not None
        or (target_proofs.get(market) or {}).get("state") == "verified"
    }
    verified_days = {when for when in calendar_targets.values() if when is not None}
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            return "daily_board_coverage_unverified"
        name, score = row.get("name"), decimal(row.get("strength"))
        if not text(name) or name in seen or score is None or not 0 <= score <= 100:
            return "daily_board_coverage_unverified"
        seen.add(name)
        market = row.get("market")
        expected_day = (
            target(collection, market, report_day) if text(market) else common_day
        )
        actual_day = day(row["row_date"]) if "row_date" in row else common_day
        if market is None and expected_day is None:
            # A composite parent has no single exchange. Non-threshold parents
            # do not contribute to coverage of the candidate classes.
            if 20 < score < 80 and (actual_day is None or actual_day < report_day):
                continue
            valid_day = actual_day in verified_days
        else:
            valid_day = expected_day is not None and actual_day == expected_day
        if not valid_day:
            return "daily_target_coverage_unverified"
        if score >= 80:
            expected_classes["long"][name] = (score, actual_day)
        elif score <= 20:
            expected_classes["short"][name] = (score, actual_day)

    evidence = collection.get("evidence") or {}
    for direction, expected in expected_classes.items():
        groups = report.get(direction, [])
        actual = {
            group.get("name"): decimal(group.get("board_strength")) for group in groups
        }
        if len(actual) != len(groups) or actual != {
            name: value[0] for name, value in expected.items()
        }:
            return "daily_class_coverage_unverified"
        for index, group in enumerate(groups):
            name = group["name"]
            _, when = expected[name]
            coverage = group.get("coverage")
            path = f"/{direction}/{index}/coverage"
            if (
                not isinstance(coverage, dict)
                or coverage.get("state") != "complete"
                or not isinstance(coverage.get("instrument_ids"), list)
                or not coverage_matches_projection(group)
                or not field(
                    evidence,
                    f"/{direction}/{index}",
                    "coverage",
                    coverage,
                    name,
                    "BOARD",
                    None,
                    when,
                )
                or evidence[path]["version"] != edition
            ):
                return "daily_member_coverage_unverified"
            members = [
                asset
                for section in ("direct", "searchable", "related")
                for asset in group.get(section, [])
            ]
            for asset in members:
                market = asset.get("market")
                expected_day = (
                    target(collection, market, report_day) if text(market) else None
                )
                if expected_day is None or day(asset.get("data_date")) != expected_day:
                    return "daily_target_coverage_unverified"
            if any(
                when is None for market, when in calendar_targets.items()
                if market != "BOARD"
            ):
                return "daily_target_coverage_unverified"
    if any(
        day(row.get("target_day")) is None
        or day(row.get("actual_day")) != day(row["target_day"])
        for row in observations
    ):
        return "daily_target_coverage_unverified"
    return None


OBSERVATION_CLOCKS = ("observed_at", "received_at")
CERTIFIED_FRAME_FIELDS = (
    "detail_source", "class_page_source", "signal_row_source", "exact_search_source",
)


def observation_times(holder, keys, cutoff, *, start=None):
    times = []
    for key in keys:
        if key in holder:
            at = instant(holder[key])
            if at is None or at > cutoff or (start is not None and at < start):
                raise ObservationTimeUnverified()
            times.append(at)
    return times


def envelope_times(document, cutoff, *, start=None):
    if not isinstance(document, dict):
        return []
    times = observation_times(document, ("observed_at",), cutoff, start=start)
    for key in ("response", "received"):
        envelope = document.get(key)
        if envelope is None:
            continue
        if not isinstance(envelope, dict):
            raise ObservationTimeUnverified()
        times.extend(
            observation_times(envelope, OBSERVATION_CLOCKS, cutoff, start=start)
        )
    return times


def member_strength_only_paths(row, report_date):
    """Defer class-page files that do not also prove the historical signal."""
    proof = row.get("class_page_evidence")
    if not isinstance(proof, dict):
        return set()
    strength_source = proof.get("evidence_source")
    paths = {Path(strength_source.split("#", 1)[0])} if text(strength_source) else set()
    raw_sources = {
        fact["source"] for fact in (row.get("facts") or {}).values()
        if isinstance(fact, dict) and text(fact.get("source"))
    }
    frame_source = proof.get("class_page_source")
    if text(frame_source):
        paths.add(Path(report_date) / frame_source.split("#", 1)[0])
    return paths - {Path(source.split("#", 1)[0]) for source in raw_sources}


def certified_signal_frames(row, row_sources, originals, documents):
    """Read the signal frame references from the authenticated JSON sources."""
    frames = set()
    for fact in (row.get("facts") or {}).values():
        source = fact.get("source") if isinstance(fact, dict) else None
        if not text(source):
            continue
        file, _, locator = source.partition("#")
        location = locator.split("#", 1)[0].removeprefix("$.")
        hourly_match = hourly_member_location(location)
        if hourly_match is None and not location.startswith("certified_intersections["):
            continue
        path = Path(file)
        if path not in row_sources:
            raise ValueError("own observation source is unavailable")
        if path not in documents:
            documents[path] = strict_json(originals[path])
        document = documents[path]
        record = location_value(document, "$." + location)
        if hourly_match is None:
            frames.update(
                Path(row["report_date"]) / record[key].split("#", 1)[0]
                for key in CERTIFIED_FRAME_FIELDS
            )
        else:
            bucket, scan_index = hourly_match.groups()
            scan = location_value(document, f"$.{bucket}[{scan_index}]")
            report_date = Path(row.get("report_date", path.parts[0]))
            for ref in hourly_member_frame_refs(record, scan):
                if isinstance(ref, str):
                    frame = Path(ref.split("#", 1)[0])
                    if frame.parts[:1] == ("frames",):
                        frames.add(report_date / frame)
    return frames


def retained_bridge(report, selection, info, root, *, for_paper=False):
    """Recheck the raw sources before using the frozen decision."""
    try:
        rows = bridge_observations(report, selection, info)
        if rows is None:
            return None
        cutoff = instant(info["cutoff"])
        report_day = day(report["date"])
        start = datetime.combine(report_day - timedelta(days=1), time(16), TAIPEI)
        next_day = datetime.combine(report_day + timedelta(days=1), time(0), TAIPEI)
        if for_paper and not start <= cutoff < next_day:
            raise ValueError("daily observation evidence unverified")
        checked = {}
        originals, documents = {}, {}
        for row in rows:
            if "inverse_factor" in row:
                verify_proxy(
                    root / report["date"] / info["revision"], report, selection, row,
                    require_strength=False,
                )
                continue
            row_sources = {}
            strength_only = member_strength_only_paths(row, report["date"])
            sources = sorted(
                row["sources"],
                key=lambda item: Path(item["path"]).parts[1:2] == ("frames",),
            )
            for source in sources:
                path = Path(source["path"])
                if path in strength_only and (
                    path.parts[1:2] != ("frames",)
                    or path not in certified_signal_frames(
                        row, row_sources, originals, documents,
                    )
                ):
                    continue
                if (
                    path.is_absolute()
                    or ".." in path.parts
                    or len(path.parts) < 3
                    or path.parts[0] != report["date"]
                    or path.parts[1] not in {info["revision"], "frames"}
                ):
                    raise ValueError("invalid observation source path")
                if path not in checked:
                    original = private_bytes(root / path)
                    checked[path] = sha256(original).hexdigest()
                    originals[path] = original
                    if for_paper and path.parts[1] != "frames":
                        document = strict_json(original)
                        documents[path] = document
                        envelope_times(document, cutoff)
                if checked[path] != source["sha256"]:
                    raise ValueError("observation source digest mismatch")
                row_sources[path] = source
            if row["state"] == "qualified":
                facts = row["facts"]
                fields = ("labels", "current", "previous")
                eligibility = facts.get("eligibility")
                if isinstance(eligibility, dict) and isinstance(
                    source := eligibility.get("source"), str,
                ):
                    _, _, locator = source.partition("#")
                    if hourly_member_location(locator.partition("#")[0]):
                        fields += ("eligibility",)
                for field in fields:
                    if field != "labels" and field not in facts:
                        continue
                    read_observation_source(
                        row, field, row_sources, originals, documents, info,
                        for_paper=for_paper,
                    )
        return rows
    except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError):
        raise ValueError("daily observation evidence unverified") from None


def observation_product(kind, market):
    if not text(kind):
        return None
    product = product_for(kind, market)
    if product in ("platform_asset", "crypto_tradfi") and (
        BRIDGE_MARKETS.get(market, market) == "CRYPTO"
    ):
        return "crypto"
    return "future" if product == "futures" else product


def observation_removed(record):
    return record.get("removed") is True or record.get("isRemoved") is True


def hourly_member_identity(member, market):
    source_market = member.get("market")
    return (
        identity(member.get("instrument_id")),
        BRIDGE_MARKETS.get(source_market, source_market),
        observation_product(member.get("instrument_type"), market),
    )


def hourly_member_location(location):
    if location and not location.startswith(("$", "/")):
        location = "$." + location
    return HOURLY_MEMBER_LOCATION.fullmatch(location)


def hourly_member_frame_refs(record, scan):
    refs = [record[key] for key in ("source", "detail_source")
            if record.get(key) is not None]
    if not refs and scan.get("source") is not None:
        refs.append(scan["source"])
    return refs


def verify_hourly_member_frames(row, record, scan, path, row_sources):
    for ref in hourly_member_frame_refs(record, scan):
        if not isinstance(ref, str):
            raise ValueError("own observation frame is unverified")
        frame = Path(ref.split("#", 1)[0])
        if (
            frame.parts[:1] != ("frames",)
            or Path(row.get("report_date", path.parts[0])) / frame not in row_sources
        ):
            raise ValueError("own observation frame is unavailable")


def active_window_contains(scan, active):
    observed = instant(scan.get("observed_at"))
    first = instant(active.get("first_observed_at"))
    last = instant(active.get("observed_at"))
    return (
        (first is None or (observed is not None and observed >= first))
        and (last is None or (observed is not None and observed <= last))
    )


def active_manifest_scans(document, scan, active, *, directory):
    readings = document.get("member_observations")
    if not isinstance(readings, list):
        return []
    return [
        entry for entry in readings
        if isinstance(entry, dict) and entry.get("complete") is True
        and (entry.get("subpool_directory") is True) == directory
        and entry.get("group") == scan["group"]
        and entry.get("version") == active.get("version")
        and entry.get("row_date") == active.get("row_date")
        and (directory or active_window_contains(entry, active))
    ]


def resolved_manifest(candidates, active):
    return next((
        entry for entry in reversed(candidates)
        if entry.get("observed_at") == active.get("observed_at")
        and entry.get("page_timestamp") == active.get("page_timestamp")
    ), active)


def manifest_matches_leaf(scan, manifest_at, manifest_page, *, require_fields):
    default_anchor = None if require_fields else manifest_at
    default_page = None if require_fields else scan.get("page_timestamp")
    if manifest_page is not None and scan.get(
        "manifest_page_timestamp", default_page,
    ) != manifest_page:
        return False
    if manifest_at is None:
        return True
    observed, anchor = instant(scan.get("observed_at")), instant(manifest_at)
    return (
        scan.get("manifest_observed_at", default_anchor) == manifest_at
        and observed is not None and anchor is not None and observed >= anchor
    )


def resolved_subpool_hits(document, scan, active, *, supplementary=False):
    coverage = active.get("subpool_coverage")
    name = scan.get("subpool")
    if (
        not isinstance(coverage, dict)
        or (not supplementary and scan.get("complete") is not True)
        or scan.get("proxy_mode") != "direct"
        or any(scan.get(key) != coverage.get(key) for key in (
            "directory_group", "breadcrumb",
        ))
    ):
        return None
    candidates = active_manifest_scans(document, scan, active, directory=True)
    manifest = resolved_manifest(candidates, active)
    board = document.get("board") or {}
    epoch = next((
        instant(row.get("direction_since")) for row in board.get("rows", ())
        if row.get("name") == manifest.get("group")
    ), None)
    binding = retained_subpool_anchor(
        manifest, document.get("member_observations", ()), name,
        manifest.get("direction"), since=epoch,
    )
    if binding is None or scan.get("member_targets") != manifest.get("member_targets"):
        return None
    manifest_at, manifest_page = binding
    if not (
        leaf_matches_retained_anchor(scan, manifest, binding)
        and manifest_matches_leaf(scan, manifest_at, manifest_page, require_fields=True)
    ):
        return None
    completed = name in (coverage.get("completed_subpools") or ())
    if not completed:
        if name not in (coverage.get("pending_subpools") or ()):
            return None
        if scan.get("complete") is not True:
            observed = instant(scan.get("observed_at"))
            scope = hourly_scan_scope("subpool_observations") + (
                "subpool_identity", "directory_group", "breadcrumb", "proxy_mode",
            )
            if observed is None or not any(
                isinstance(base, dict) and base.get("complete") is True
                and all(base.get(key) == scan.get(key) for key in scope)
                and (base_at := instant(base.get("observed_at"))) is not None
                and base_at <= observed
                and leaf_matches_retained_anchor(base, manifest, binding)
                and manifest_matches_leaf(
                    base, manifest_at, manifest_page, require_fields=True,
                )
                for base in (document.get("subpool_observations") or ())
            ):
                return None
    members = active.get("members")
    if isinstance(members, list):
        directory_row = next((
            member for member in members if isinstance(member, dict)
            and not observation_removed(member) and member.get("name") == name
        ), None)
        if (
            directory_row is None or directory_row.get("inverse_proxy") is True
            or directory_row.get("withdrawn") is True
            or (
                (not supplementary or not completed or "subpool_identity" in scan)
                and [directory_row.get(key) for key in (
                    "market", "instrument_type", "instrument_id",
                )] != scan.get("subpool_identity")
            )
        ):
            return None
    return coverage.get("direct_hits")


def is_option_manifest_member(member):
    return isinstance(member, dict) and not observation_removed(member) and (
        member.get("instrument_type") == "option_series"
        or member.get("requires_series_drilldown") is True
    )


OPTION_SERIES_IDENTITY = ("market", "instrument_type", "instrument_id")


def canonical_option_series_identity(parts):
    market, kind, owner = parts
    market = BRIDGE_MARKETS.get(market, market)
    return market, observation_product(kind, market), identity(owner)


def hourly_option_series(members, direction=None, *, require_strength=True):
    series = {}
    for member in members:
        if not is_option_manifest_member(member):
            continue
        eligible = (
            option_series_opening_eligible(member, direction) if require_strength
            else {"温转热", "凉转寒"}.intersection(member.get("signals") or ())
        )
        if eligible:
            name = member.get("name", member.get("instrument_id"))
            if name in series:
                raise ValueError("own observation option-series manifest is ambiguous")
            parts = [member.get(key) for key in OPTION_SERIES_IDENTITY]
            series[name] = (
                canonical_option_series_identity(parts) if require_strength else parts
            )
    return series


def later_option_series_withdrawal(
    document, manifest, name, series_identity, direction,
):
    readings = document.get("member_observations")
    observed = instant(manifest.get("observed_at"))
    if not isinstance(readings, list) or observed is None:
        return False
    base_index = next(
        (index for index, entry in enumerate(readings) if entry is manifest),
        len(readings),
    )
    for index, entry in enumerate(readings):
        if (
            not isinstance(entry, dict) or entry.get("subpool_directory") is True
            or any(entry.get(key) != manifest.get(key) for key in (
                "group", "version", "row_date", "member_targets",
            ))
            or (later := instant(entry.get("observed_at"))) is None
            or not hourly_scan_is_later(later, index, observed, base_index)
        ):
            continue
        for bucket in ("members", "stale_members", "missing_date_proof_members"):
            for member in entry.get(bucket, ()):
                parts = (member.get(key) for key in OPTION_SERIES_IDENTITY)
                if canonical_option_series_identity(parts) != series_identity:
                    continue
                if (
                    bucket != "members" or not is_option_manifest_member(member)
                    or member.get("name", member.get("instrument_id")) != name
                    or not option_series_opening_eligible(member, direction)
                ):
                    return True
    return False


def resolved_option_series_matches(document, scan, active, direction, require_strength):
    from .collection_recovery import series_leaf_scope_matches
    from .paper_visual_revision import series_manifest_anchor

    def series(entry):
        return hourly_option_series(
            entry["members"], direction, require_strength=require_strength,
        )

    identities = series(active)
    name = scan.get("series")
    leaf_identity = scan.get("series_identity")
    if require_strength and isinstance(leaf_identity, list) and len(leaf_identity) == 3:
        leaf_identity = canonical_option_series_identity(leaf_identity)
    if name not in identities or leaf_identity != identities[name]:
        return False
    candidates = active_manifest_scans(document, scan, active, directory=False)
    manifest = resolved_manifest(candidates, active)
    if not series_leaf_scope_matches(scan, manifest):
        return False
    manifest_at = manifest.get("observed_at")
    manifest_page = manifest.get("page_timestamp")
    observed_at = instant(manifest_at)
    retained = manifest.get("retained_series_anchors", {})
    if not isinstance(retained, dict):
        return False
    if name in retained:
        history = [
            entry for entry in document.get("member_observations", ())
            if isinstance(entry, dict)
        ]
        binding = series_manifest_anchor(manifest, history, name, direction)
        if binding is None:
            return False
        manifest_at, manifest_page = binding
    anchor_at = instant(manifest.get("manifest_observed_at"))
    anchor_page = manifest.get("manifest_page_timestamp")
    if (
        name not in retained and anchor_at is not None and observed_at is not None
        and anchor_at < observed_at
    ):
        anchor_scans = [
            entry for entry in candidates
            if instant(entry.get("observed_at")) == anchor_at
        ]
        if any(
            entry.get("observed_at") == manifest["manifest_observed_at"]
            and entry.get("page_timestamp") == anchor_page
            for entry in anchor_scans
        ) and all(
            series(entry) == identities
            for entry in anchor_scans
        ):
            manifest_at, manifest_page = manifest["manifest_observed_at"], anchor_page
    if any(
        instant(entry.get("observed_at")) == observed_at
        and series(entry) != identities
        for entry in candidates
    ):
        return False
    if require_strength and later_option_series_withdrawal(
        document, manifest, name, identities[name], direction,
    ):
        return False
    return manifest_matches_leaf(
        scan, manifest_at, manifest_page, require_fields=name in retained,
    )


def resolved_series_matches(
    document, scan, active, product, *, supplementary=False, direction=None,
    require_strength=True,
):
    members, name = active.get("members"), scan.get("series")
    if (
        "subpool_coverage" in active or not isinstance(members, list)
        or (not supplementary and scan.get("complete") is not True)
        or name in (active.get("pending_series") or ())
    ):
        return False
    series_identity = scan.get("series_identity")
    if (
        product == "option"
        or (
            isinstance(series_identity, list) and len(series_identity) == 3
            and series_identity[1] == "option_series"
        )
        or any(is_option_manifest_member(member) for member in members)
    ):
        return resolved_option_series_matches(
            document, scan, active, direction, require_strength,
        )
    if text(name) and not any(
        isinstance(member, dict) and not observation_removed(member)
        and member.get("instrument_type") == "futures_series"
        and (member.get("name") or member.get("instrument_id")) == name
        for member in members
    ):
        return False
    active_page = active.get("page_timestamp")
    if active_page is not None and scan.get(
        "manifest_page_timestamp", scan.get("page_timestamp"),
    ) != active_page:
        return False
    if active.get("observed_at") is not None and "manifest_observed_at" in scan:
        anchor = instant(scan["manifest_observed_at"])
        active_at = instant(active["observed_at"])
        observed = instant(scan.get("observed_at"))
        return (
            anchor is not None and active_at is not None and observed is not None
            and anchor <= min(active_at, observed)
        )
    return True


def matches_resolved_member(member, expected_identity, row, record):
    return (
        isinstance(member, dict) and not observation_removed(member)
        and hourly_member_identity(member, expected_identity[1]) == expected_identity
        and (member.get("code") or member.get("instrument_id")) == row["code"]
        and member.get("data_date") == record.get("data_date")
        and member.get("signals") == record.get("signals")
    )


def resolved_hourly_member_matches(
    document, bucket, scan, active, row, record, *, supplementary=False,
    require_strength=True,
):
    market = BRIDGE_MARKETS.get(row["market"], row["market"])
    product = observation_product(row["instrument_type"], market)
    if bucket == "series_observations":
        return resolved_series_matches(
            document, scan, active, product, supplementary=supplementary,
            direction=row["direction"], require_strength=require_strength,
        )
    if bucket == "subpool_observations":
        candidates = resolved_subpool_hits(
            document, scan, active, supplementary=supplementary,
        )
    else:
        if "subpool_coverage" in active or (
            not supplementary and not active_window_contains(scan, active)
        ):
            return False
        if not supplementary and active.get("complete") is True and (
            scan.get("complete") is not True
            or scan.get("observed_at") != active.get("observed_at")
            or scan.get("page_timestamp") != active.get("page_timestamp")
        ):
            return False
        candidates = active.get("members")
    expected_identity = (identity(row["identity"]), market, product)
    return isinstance(candidates, list) and any(
        matches_resolved_member(member, expected_identity, row, record)
        for member in candidates
    )


def hourly_scan_scope(bucket):
    scope = ("group", "version", "row_date")
    if bucket != "member_observations":
        scope += (
            "subpool" if bucket == "subpool_observations" else "series",
            "manifest_observed_at", "manifest_page_timestamp",
        )
    if bucket == "subpool_observations":
        scope += ("member_targets",)
    return scope


def hourly_scan_is_later(observed, index, base_at, base_index):
    if observed is not None and base_at is not None and observed != base_at:
        return observed > base_at
    return index > base_index


def resolved_hourly_supplement_matches(
    document, bucket, scan_index, scan, active, row, record, *, require_strength=True,
):
    observed = instant(scan.get("observed_at"))
    if scan.get("complete") is True or observed is None or not (
        resolved_hourly_member_matches(
            document, bucket, scan, active, row, record, supplementary=True,
            require_strength=require_strength,
        )
    ):
        return False
    if bucket == "member_observations":
        first = instant(active.get("first_observed_at", active.get("observed_at")))
        if active.get("complete") is not True or (
            first is not None and observed < first
        ):
            return False

    scope = hourly_scan_scope(bucket)
    market = BRIDGE_MARKETS.get(row["market"], row["market"])
    product = observation_product(row["instrument_type"], market)
    expected_identity = (identity(row["identity"]), market, product)
    return any(
        base.get("complete") is True
        and all(base.get(key) == scan.get(key) for key in scope)
        and (base_at := instant(base.get("observed_at"))) is not None
        and hourly_scan_is_later(observed, scan_index, base_at, base_index)
        and resolved_hourly_member_matches(
            document, bucket, base, active, row, record,
            require_strength=require_strength,
        )
        and any(
            matches_resolved_member(member, expected_identity, row, record)
            for member in base.get("members", ())
        )
        for base_index, base in enumerate(document[bucket])
    )


def verify_hourly_member_scope(
    document, match, row, record, cutoff, *, field="labels", require_strength=True,
):
    bucket, locator_index = match.groups()
    scan_index = int(locator_index)
    scan = location_value(document, f"$.{bucket}[{scan_index}]")
    if (
        scan.get("group") != row.get("group")
        or scan.get("subpool_directory") is True
        or scan.get("proxy_mode") not in (None, "direct")
        or (
            "target_signal" in scan
            and scan["target_signal"] != SIGNALS[row["direction"]][2]
        )
    ):
        raise ValueError("own observation scan is unverified")
    if cutoff is not None:
        observation_times(scan, OBSERVATION_CLOCKS, cutoff)
    classes = document.get("classes")
    if isinstance(classes, dict):
        active = classes.get(row["group"])
        if (
            not isinstance(active, dict)
            or active.get("status") not in ("complete", "partial")
            or not scan.get("version") or day(scan.get("row_date")) is None
            or scan["version"] != active.get("version")
            or scan["row_date"] != active.get("row_date")
        ):
            raise ValueError("own observation class is inactive")
        if ("members" in active or "subpool_coverage" in active) and not (
            resolved_hourly_member_matches(
                document, bucket, scan, active, row, record,
                require_strength=require_strength,
            )
            or (field in ("current", "previous", "eligibility")
                and resolved_hourly_supplement_matches(
                    document, bucket, scan_index, scan, active, row, record,
                    require_strength=require_strength,
                ))
        ):
            raise ValueError("own observation member is not in the resolved class")

    scope = hourly_scan_scope(bucket)
    source_time = instant(scan.get("observed_at"))
    market = BRIDGE_MARKETS.get(row["market"], row["market"])
    product = observation_product(row["instrument_type"], market)
    owner = identity(row["identity"])
    ordinary = bucket == "member_observations"
    for index, later in enumerate(document[bucket]):
        if any(later.get(key) != scan.get(key) for key in scope):
            continue
        later_time = instant(later.get("observed_at"))
        same_time = (
            ordinary and index != scan_index
            and source_time is not None and later_time == source_time
        )
        if not same_time and not hourly_scan_is_later(
            later_time, index, source_time, scan_index,
        ):
            continue
        members = later.get("members", ())
        stale_members = later.get("stale_members", ())
        if any(
            hourly_member_identity(member, market) == (owner, market, product)
            for member in later.get("missing_date_proof_members", ())
        ):
            raise ValueError("own observation member was superseded")
        found_active = False
        for member_index, member in enumerate((*members, *stale_members)):
            if hourly_member_identity(member, market) != (owner, market, product):
                continue
            if (
                observation_removed(member)
                or (ordinary and member.get("withdrawn") is True)
                or (same_time and member_supersedes_candidate(member, record))
                or member.get("status") == "conflicting_identity"
                or member.get("signals") != record.get("signals")
                or member.get("data_date") != record.get("data_date")
                or (
                    require_strength and ("strength" in member or "strength" in record)
                    and strength_score(member.get("strength"))
                    != strength_score(record.get("strength"))
                )
                or (
                    field == "current" and member.get("temperature") is not None
                    and member["temperature"] != record.get("temperature")
                )
                or (
                    field == "eligibility" and (
                        member.get("leveraged") is True
                        or member.get("inverse_proxy") is True
                    )
                )
            ):
                raise ValueError("own observation member was superseded")
            found_active |= member_index < len(members)
        if later.get("complete") is True and not found_active:
            raise ValueError("own observation member was superseded")


def read_observation_source(
    row, field, row_sources, originals, documents, info=None, *, for_paper=False,
    require_strength=False,
):
    proof = row["facts"][field]
    source, locator = proof["source"].split("#", 1)
    path = Path(source)
    if path not in row_sources:
        raise ValueError("own observation source is unavailable")
    if (
        "locations" in row_sources[path]
        and locator not in row_sources[path]["locations"]
    ):
        raise ValueError("own observation location is unavailable")
    location, _, native_field = locator.partition("#")
    if not location.startswith("$"):
        location = "$." + location
    if path.parts[1] == "frames":
        raise ValueError("a frame cannot supply a structured field directly")
    if path not in documents:
        documents[path] = strict_json(originals[path])
    document = documents[path]
    record = location_value(document, location)
    cutoff = instant(info["cutoff"]) if for_paper and info is not None else None
    if cutoff is not None:
        observation_times(record, OBSERVATION_CLOCKS, cutoff)
    subject = record.get("tmId", record.get("identity", record.get("instrument_id")))
    market = record.get("asset", record.get("market"))
    code = record.get("tickerSymbol", record.get("code", record.get("instrument_id")))
    quote_day = record.get("asOfDate", record.get("data_date"))
    if (
        identity(subject) != identity(row["identity"])
        or BRIDGE_MARKETS.get(market, market)
        != BRIDGE_MARKETS.get(row["market"], row["market"])
        or code != row["code"]
        or quote_day != row["target_day"]
        or record.get("state", "verified") != "verified"
        or record.get("verified") is False
        or observation_removed(record)
        or (
            "instrument_type" in record
            and observation_product(record["instrument_type"], row["market"])
            != observation_product(row["instrument_type"], row["market"])
        )
    ):
        raise ValueError("own observation identity is unverified")
    if match := hourly_member_location(location):
        bucket, scan_index = match.groups()
        scan = location_value(document, f"$.{bucket}[{scan_index}]")
        verify_hourly_member_frames(row, record, scan, path, row_sources)
        verify_hourly_member_scope(
            document, match, row, record, cutoff, field=field,
            require_strength=require_strength,
        )
        if field == "eligibility":
            if proof.get("value") is not True or (
                observation_product(row["instrument_type"], row["market"]) == "etf"
                and (record.get("leveraged") is not False
                     or record.get("inverse_proxy") is True)
            ):
                raise ValueError("own observation eligibility is unverified")
            return True
    if location.startswith("$.certified_intersections["):
        observed = instant(record.get("observed_at"))
        if (
            path.name != "signal-evidence-index.json"
            or observed is None
            or info is None
            or observed > instant(info["cutoff"])
        ):
            raise ValueError("the visual intersection is outside the report scope")
        for kind in CERTIFIED_FRAME_FIELDS:
            frame = Path(record[kind].split("#", 1)[0])
            if (
                frame.parts[:1] != ("frames",)
                or Path(row["report_date"]) / frame not in row_sources
            ):
                raise ValueError("the visual intersection frame is unavailable")
    fields = {
        "previous": ("trendTemperaturePrev", "previous"),
        "current": ("trendTemperatureCurr", "temperature", "current"),
        "labels": ("tickerLabels", "labels", "signals"),
        "etfLeverage": ("etfLeverage", "leverage"),
        "brokerContract": ("brokerContract",),
    }[field]
    if native_field and native_field not in fields:
        raise ValueError("own observation field is unverified")
    reported = [
        record[key]
        for key in fields
        if key in record and (not native_field or key == native_field)
    ]
    if field == "labels":
        reported = [
            [label for label in re.split(r"[,，;；、\s]+", value) if label]
            if isinstance(value, str)
            else value
            for value in reported
        ]
    if not reported or any(
        type(value) is not type(proof["value"]) or value != proof["value"]
        for value in reported
    ):
        raise ValueError("own observation field is unverified")
    return proof["value"]


class ObservationRouteFacts:
    """Execution specifications retained alongside the observation."""

    def __init__(self, root, row, info=None, *, for_paper=True):
        self.root = root
        self.row = row
        self.info = info
        self.for_paper = for_paper

    def read(self, _selected, field):
        if field not in self.row["facts"]:
            raise FactsMissing(
                "etf_exposure_unverified"
                if field == "etfLeverage"
                else "future_contract_unverified"
            )
        proof = self.row["facts"][field]
        path = Path(proof["source"].split("#", 1)[0])
        sources = {Path(source["path"]): source for source in self.row["sources"]}
        if path not in sources:
            raise FactsMissing("route_source_unverified")
        original = private_bytes(self.root / path)
        if sha256(original).hexdigest() != sources[path]["sha256"]:
            raise FactsMissing("route_source_unverified")
        document = strict_json(original)
        if self.for_paper and self.info is not None and path.parts[1] != "frames":
            envelope_times(document, instant(self.info["cutoff"]))
        return read_observation_source(
            self.row, field, sources, {path: original}, {path: document},
            info=self.info, for_paper=self.for_paper,
        )


def future_closing_update_gap(future, expected, updated, broker):
    if future is None or broker is None:
        return "platform_close_unverified"
    stamp = expected.isoformat()
    days = broker.planning_quote(
        "request_trading_days", code=future["code"], start=stamp, end=stamp,
    )
    if len(days) != 1 or days[0].get("time") != stamp:
        return "market_calendar_unverified"
    kind = days[0].get("trade_date_type")
    sittings = future["sittings"]
    if kind == "WHOLE" and "AFTERNOON" in sittings:
        kind = "AFTERNOON"
    sitting = sittings.get(kind)
    if sitting is None:
        return "market_calendar_unverified"
    closes_at = datetime.combine(expected, sitting[1], ZoneInfo(future["timezone"]))
    return "platform_close_unverified" if updated < closes_at else None


def closing_update_gap(
    row, expected, updated, broker, *, future=None, defer_broker_close=False,
):
    """Compare an explicit platform update with the verified market session."""
    market = BRIDGE_MARKETS.get(row["market"], row["market"])
    product = product_for(row.get("instrument_type") or "", market)
    if product == "crypto":
        closed = datetime.combine(expected + timedelta(days=1), time(0), TAIPEI)
        return "platform_close_unverified" if updated < closed else None
    if product == "future":
        if broker is None and defer_broker_close:
            return None
        return future_closing_update_gap(future, expected, updated, broker)
    if product not in {"stock", "etf"}:
        return None
    symbol = row["code"]
    if market in {"CN", "SH", "SZ"}:
        market, symbol = a_share_symbol(market, symbol, explicit=True)
    if market not in EQUITIES:
        return None  # Other products retain their existing verified route rules.
    timezone, _, _, closes, half_close = EQUITIES[market]
    if broker is not None:
        stamp = expected.isoformat()
        inverse = hk_inverse_observation(row)
        days = broker.planning_quote(
            "request_trading_days",
            code=inverse.code if inverse else f"{market}.{symbol}",
            start=stamp,
            end=stamp,
        )
        if len(days) != 1 or days[0].get("time") != stamp:
            return "market_calendar_unverified"
        kind = days[0].get("trade_date_type")
        if kind == "MORNING" and half_close:
            closes = half_close
        elif kind != "WHOLE":
            return "market_calendar_unverified"
    elif market not in {"SH", "SZ"}:
        # The trusted sync adapter never queries a broker. Exact exchange/half-day
        # verification belongs to the planner, before a line can be eligible.
        return None
    return (
        "platform_close_unverified"
        if updated < datetime.combine(expected, closes, ZoneInfo(timezone)) else None
    )


def market_opens_at(report_day, row):
    market = BRIDGE_MARKETS.get(row["market"], row["market"])
    kind = row.get("instrument_type")
    if not isinstance(kind, str) or product_for(kind, market) not in {"stock", "etf"}:
        return None
    equity = EQUITIES.get("SH" if market == "CN" else market)
    if equity is not None:
        timezone, _, opens, _, _ = equity
        return datetime.combine(report_day, opens, ZoneInfo(timezone))
    return None


def previous_close_gap(
    report, row, root, *, broker=None, opens_at=None, future=None,
    defer_broker_close=False,
):
    """Fail an early candidate closed without discarding independent classes."""
    cutoff = instant(report["cutoff"])
    report_day = day(report["date"])
    opens = (
        instant(opens_at) if opens_at is not None else market_opens_at(report_day, row)
    )
    if opens is not None and cutoff >= opens:
        return None
    collection = report.get("collection") or {}
    market = quote_market_for_source(BRIDGE_MARKETS.get(row["market"], row["market"]))
    crypto = product_for(row.get("instrument_type") or "", market) == "crypto"
    expected = (
        continuous_target(collection, market, report_day)
        if crypto else target(collection, row["market"], report_day)
    )
    if (
        expected is None or expected != day(row["target_day"])
        or (crypto and "actual_day" in row and day(row["actual_day"]) != expected)
    ):
        return "market_calendar_unverified"
    parent = collection.get("parent_board") or {}
    window_start = datetime.combine(
        report_day - timedelta(days=1), time(16), TAIPEI,
    )
    observed = instant(parent.get("observed_at"))
    classes = [item for item in parent.get("groups", [])
               if item.get("name") == row["group"]]
    if (
        parent.get("state") != "verified" or not text(parent.get("source"))
        or parent.get("version") != report.get("board_version")
        or observed is None or not window_start <= observed <= cutoff
        or len(classes) != 1 or day(classes[0].get("row_date")) != expected
        or classes[0].get("indicator") == "flashing_yellow"
        or (
            classes[0].get("market") is not None
            and quote_market_for_source(BRIDGE_MARKETS.get(
                classes[0]["market"], classes[0]["market"],
            )) != market
        )
    ):
        return "parent_market_data_unverified"
    checked = set()
    fields = ["labels"]
    if "current" in row["facts"]:
        fields.append("current")
    if crypto and "previous" in row["facts"]:
        fields.append("previous")
    for name in fields:
        source, locator = row["facts"][name]["source"].split("#", 1)
        if (source, locator.split("#", 1)[0]) in checked:
            continue
        checked.add((source, locator.split("#", 1)[0]))
        document = strict_json(private_bytes(root / source))
        location = locator.split("#", 1)[0]
        if not location.startswith("$"):
            location = "$." + location
        record = location_value(document, location)
        try:
            stamps = observation_times(
                record, OBSERVATION_CLOCKS, cutoff, start=window_start,
            ) + envelope_times(document, cutoff, start=window_start)
        except ValueError:
            return "observation_time_unverified"
        if not stamps:
            return "observation_time_unverified"
        if record.get("indicator") == "flashing_yellow":
            return "platform_close_unverified"
        # Missing clocks remain compatible with authenticated native dated facts
        # and visual intersections. Explicit platform clocks cannot contradict them.
        holders = (record, document) if isinstance(document, dict) else (record,)
        earliest = min(stamps)
        if crypto and earliest < datetime.combine(
            expected + timedelta(days=1), time(0), TAIPEI,
        ):
            return "platform_close_unverified"
        for holder in holders:
            if "updated_at" not in holder:
                continue
            updated = instant(holder["updated_at"])
            if updated is None or updated > earliest:
                return "platform_close_unverified"
            if gap := closing_update_gap(
                row, expected, updated, broker, future=future,
                defer_broker_close=defer_broker_close,
            ):
                return gap
    return None


def preflight_observations(rows, report, selection, root, broker, now, *, allow_late):
    result = {}
    stock_routes = {}
    crypto_routes = {}
    report_day = day(report["date"])
    for row in rows:
        path = row["projection_path"]
        result[path] = item = {"observation": row}
        if row["state"] != "qualified":
            item["reason"] = {
                "unknown": "observation_unverified",
                "conflict": "observation_conflict",
                "withdrawn": "observation_withdrawn",
                "rejected": "verified_no_signal",
            }[row["state"]]
            continue
        if gap := parent_class_entry_gap(report, row):
            item["reason"] = gap
            continue
        market = BRIDGE_MARKETS.get(row["market"], row["market"])
        kind = row["instrument_type"]
        asset = {
            "instrument_id": row["identity"],
            "code": row["code"],
            "market": market,
            "instrument_type": kind,
            "currency": row["currency"],
        }
        when = day(row["target_day"])
        item["asset"] = asset
        product = product_for(kind, market)
        inverse = hk_inverse_observation(row)
        route_key = (
            market,
            row["identity"],
            row["code"],
            row["direction"],
            row["currency"],
            row["target_day"],
            kind,
        )
        raw = ObservationRouteFacts(root, row, info={"cutoff": report["cutoff"]})
        mapping = None
        try:
            if product == "etf" and inverse is None and "etfLeverage" in row["facts"]:
                raw.read({}, "etfLeverage")
            if product == "future":
                mapping = read_future_mapping(raw, {}, asset, report_day)
            if product not in {"future", "crypto", "option"} and (
                gap := previous_close_gap(report, row, root, defer_broker_close=True)
            ):
                item["reason"] = gap
                continue
        except FactsMissing as error:
            item["reason"] = str(error)
            continue
        except (OSError, KeyError, IndexError, ValueError, TypeError):
            item["reason"] = "raw_or_route_evidence_unavailable"
            continue
        if not verify_member_page_strength(report, selection, row, root):
            item["reason"] = "observation_unverified"
            continue
        if product == "crypto" and not has_crypto_perpetual_broker(broker):
            item["reason"] = manual_crypto(item, asset, row)
            continue
        if product == "option":
            item["reason"] = "option_paper_unsupported"
            continue
        try:
            if product != "future" and (
                gap := previous_close_gap(report, row, root, broker=broker)
            ) is not None:
                item["reason"] = gap
                continue
            if route_key in stock_routes:
                item.update(stock_routes[route_key], observation=row)
                continue
            if product == "crypto":
                _, base = crypto_query_code(asset["code"], asset["currency"])
                crypto_key = (market, row["identity"], row["direction"], when, base)
                if crypto_key not in crypto_routes:
                    crypto_routes[crypto_key] = build_crypto_route(
                        broker, asset, row["direction"], report_day, when, now,
                    )
                route, session = crypto_routes[crypto_key]
            else:
                future = (
                    actual_future(broker, raw, {}, asset, report_day, mapping=mapping)
                    if product == "future" else None
                )
                verified_session = None
                if future is not None:
                    verified_session = session_time(
                        broker, future["code"], market, report_day, when, now,
                        future=future, allow_late=allow_late,
                    )
                    if gap := previous_close_gap(
                        report, row, root, broker=broker, future=future,
                        opens_at=verified_session[0]["opens_at"],
                    ):
                        item["reason"] = gap
                        continue
                route, session = build_route(
                    broker,
                    raw,
                    {},
                    asset,
                    product,
                    "long" if inverse else row["direction"],
                    report_day,
                    when,
                    now,
                    bridge=True,
                    allow_late=allow_late,
                    future=future,
                    inverse=inverse,
                    verified_session=verified_session,
                )
        except FactsMissing as error:
            item["reason"] = str(error)
        except (OSError, KeyError, IndexError, ValueError, TypeError):
            item["reason"] = "raw_or_route_evidence_unavailable"
        except BrokerUnavailable:
            item["reason"] = "paper_market_facts_unavailable"
        else:
            asset["currency"] = route["currency"]
            item["route"] = proof(
                asset,
                when,
                row.get("version") or selection["revision"],
                route,
                CRYPTO_ROUTE_SOURCE if product == "crypto" else OPEND_ROUTE_SOURCE,
            )
            item["session"] = session
        if product == "stock":
            stock_routes[route_key] = item
    return result


def manual_crypto(item, asset, row):
    currency, code = asset["currency"], asset["code"]
    if (
        asset["market"] != "CRYPTO"
        or row["direction"] != "long"
        or not text(currency)
        or not re.fullmatch(r"[A-Z0-9]{1,20}[-/]" + re.escape(currency), code)
    ):
        return "crypto_route_unverified"
    item["manual"] = {
        "code": code,
        "direction": "long",
        "currency": currency,
        "state": "pending_verification",
        "missing": ["funds", "exposure", "limit_price", "quantity_precision"],
    }
    return "manual_crypto_preflight_required"


def verify_direct_strength(
    asset, evidence, path, owner, market, kind, expected, version, direction, raw,
    selected,
):
    if not verified_direct_member_strength(
        asset, evidence, path, owner, market, kind, expected, version, direction,
    ):
        raise FactsMissing("member_strength_ineligible")
    field = direct_member_strength_field(asset, evidence, path)
    raw_fields = (
        ("trendStrengthLocalCurr",) if field == "local_strength"
        else (
            "trendStrengthLocalCurr", "trendStrengthGlobalCurr",
            "trendStrengthCurr", "strength",
        )
    )
    score = strength_score(asset[field])
    refs = selected.get("field_refs") or {}
    for key in raw_fields:
        if key not in refs:
            continue
        try:
            original = raw.read_bound(selected, key, expected, version)
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError):
            raise FactsMissing("member_strength_ineligible") from None
        raw_local = field == "strength" and key == "trendStrengthLocalCurr"
        if not strength_meets_direction(original, direction) or (
            not raw_local and strength_score(original) != score
        ):
            raise FactsMissing("member_strength_ineligible")


def record_facts(
    report, facts, raw, broker, group, asset, path, direction, now, *, allow_late
):
    collection, report_day = report["collection"], day(report["date"])
    evidence = collection["evidence"]
    verify_membership(report, asset, group, path.split("/direct/")[0])
    selected = direct_selection(facts["selection"], asset, group)
    market, kind = asset["market"], asset["instrument_type"]
    product = product_for(kind, market)
    source_market = "CRYPTO" if product == "crypto" else quote_market_for_source(market)
    if selected.get("market") not in ASSETS.get((source_market, product), set()):
        raise FactsMissing("identity_market_unverified")
    when = target(collection, market, report_day)
    if when is None or day(asset.get("data_date")) != when:
        raise FactsMissing("data_date_unverified")
    owner = identity(asset["instrument_id"])
    entry = asset["watch_eligible"]
    signal = native_signal(
        facts["selection"],
        asset,
        group,
        when,
        evidence.get(f"{path}/signal_events") or evidence.get(f"{path}/trend"),
        entry=entry,
    )
    if not receipt(signal, owner, market, kind, when):
        raise FactsMissing("signal_unverified")
    event = SIGNALS[direction][2]
    observation = signal["value"]
    actual = (observation.get("previous"), observation.get("current"))
    labels, events = observation["labels"], asset.get("signal_events")
    if (
        any(value is not None and value not in TEMPERATURES for value in actual)
        or not opening_field_proofs_match(
            asset, observation, evidence, path, when, signal["version"],
        )
        or not isinstance(labels, list)
        or not all(text(label) for label in labels)
        or not isinstance(events, list)
        or observation_signal(direction, *actual, labels) != entry
        or (event in events) != entry
    ):
        raise FactsMissing("signal_unverified")
    raw.signal(selected)
    if not entry:
        facts["gaps"][path] = "verified_no_signal"
        return
    mapping = None
    if report.get("selection_mode") == "threshold-v1":
        verify_direct_strength(
            asset, evidence, path, owner, market, kind, when, signal["version"],
            direction, raw, selected,
        )
        if product == "future":
            try:
                mapped = raw.read_bound(
                    selected, "brokerContract", when, signal["version"],
                )
            except (OSError, KeyError, IndexError, ValueError, TypeError) as error:
                raise FactsMissing("future_contract_unverified") from error
            mapping = future_contract_mapping(mapped, asset, report_day)
    if product == "crypto":
        raise FactsMissing("crypto_route_unverified")
    route, session = build_route(
        broker,
        raw,
        selected,
        asset,
        product,
        direction,
        report_day,
        when,
        now,
        allow_late=allow_late,
        future_mapping=mapping,
    )
    member = {
        "group": group["name"],
        "seat": group["seat"],
        "direction": direction,
        "direct": True,
    }
    asset["currency"] = route["currency"]
    facts["instruments"][owner] = {
        "membership": proof(
            asset,
            day(report["board_date"]),
            report["board_version"],
            member,
            "verified daily direct card and original coverage proof",
        ),
        "route": proof(
            asset,
            when,
            signal["version"],
            route,
            OPEND_ROUTE_SOURCE,
        ),
        "session": session,
    }


def quote_market_for_source(market):
    if market in {"SH", "SZ"}:
        return "CN"
    if market == "CC":
        return "CRYPTO"
    return market
