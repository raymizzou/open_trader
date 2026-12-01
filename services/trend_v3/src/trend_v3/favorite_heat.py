"""Reader-only selection of instruments for the daily favorites pass."""

import re
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from hashlib import sha256

from .paper_evidence import (
    BRIDGE_MARKETS,
    a_share_symbol,
    day,
    instant,
    product_for,
)

_CODE = re.compile(r"[A-Z0-9][A-Z0-9_.-]{0,39}", re.ASCII)
_MARKETS = {"CRYPTO", "US", "HK", "CN", "JP", "SG", "AU", "CA", "MY"}
_CN_EXCHANGES = {"SH", "SZ", "BJ"}
_PRODUCTS = {"stock", "etf", "future", "crypto"}
UNKNOWN_IDENTITY = ""


def canonical_market(value):
    if not isinstance(value, str):
        return None
    label = value.strip().upper()
    market = "CN" if label in _CN_EXCHANGES else BRIDGE_MARKETS.get(label, label)
    return market if market in _MARKETS else None


def instrument_key(row):
    venue = str(row.get("market", "")).strip().upper()
    market = canonical_market(venue)
    products = {
        product_for(row[field], market)
        for field in ("instrument_type", "product")
        if isinstance(row.get(field), str) and row[field].strip()
    }
    code = row.get("code")
    if market is None or len(products) != 1 or not isinstance(code, str):
        return None
    (product,) = products
    code = code.strip().upper()
    exchange = venue if venue in _CN_EXCHANGES else None

    for prefix in (True, False):
        if "." not in code:
            break
        label, unqualified = code.split(".", 1) if prefix else code.rsplit(".", 1)[::-1]
        code_market = canonical_market(label)
        if code_market is None:
            continue
        if code_market != market:
            return None
        if label in _CN_EXCHANGES:
            if exchange is not None and exchange != label:
                return None
            exchange = label
        code = unqualified

    if market == "CN" and re.fullmatch(r"[0-9]{6}", code):
        inferred, _ = a_share_symbol("CN", code) if product == "stock" else (None, None)
        if inferred and exchange not in (None, inferred):
            return None
        exchange = exchange or inferred
        if exchange:
            code = f"{code}.{exchange}"
    elif (
        market == "HK"
        and product in {"stock", "etf"}
        and re.fullmatch(r"[0-9]{1,5}", code)
    ):
        code = code.zfill(5)

    if product in _PRODUCTS and _CODE.fullmatch(code):
        return market, product, code
    return None


def platform_id(row):
    identities = set()
    for field in ("identity", "tmId", "instrument_id"):
        value = row.get(field)
        if type(value) is int and value >= 0:
            identities.add(str(value))
        elif isinstance(value, str):
            value = value.strip()
            if value.upper() not in ("", "UNKNOWN", "UNVERIFIED"):
                identities.add(value)
    if len(identities) > 1:
        return UNKNOWN_IDENTITY
    return next(iter(identities), None)


def nonzero_position(row):
    try:
        value = Decimal(str(row.get("quantity")))
        return value.is_finite() and value != 0
    except InvalidOperation:
        return False


def target_inventory(adjudications, holdings, day, edition):
    """Deduplicate final qualified rows and authenticated nonzero positions."""
    day = day.isoformat()
    targets = {}
    keys_by_id = {}

    def include(row):
        key = instrument_key(row)
        if key is None:
            return
        identity = platform_id(row)
        current = targets.setdefault(key, identity)
        if identity is not None:
            if identity:
                keys_by_id.setdefault(identity, set()).add(key)
            if current is None:
                targets[key] = identity
            elif current != identity:
                targets[key] = UNKNOWN_IDENTITY

    for row in adjudications:
        if row.get("state") == "qualified" and row.get("report_date") == day:
            include(row)
    for snapshot in holdings:
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("schema") != "trend-v3-paper-holdings.v1"
            or snapshot.get("date") != day
            or snapshot.get("report_version") != edition
        ):
            continue
        for row in snapshot.get("positions", ()):
            if isinstance(row, dict) and nonzero_position(row):
                include(row)
    for keys in keys_by_id.values():
        if len(keys) > 1:
            for key in keys:
                targets[key] = UNKNOWN_IDENTITY
    return targets


class Favorites:
    """Plan one visible UI action at a time, recording intent before an add."""

    def __init__(self, targets, state=None):
        self.targets = targets
        self.state = deepcopy(state) if state is not None else {"membership": {}}

    def next_action(self, key, observation=None, *, live, now=None):
        if not live:
            return "pending", None
        if key not in self.targets or "sealed_at" in self.state:
            return "pending", None
        identity = self.targets[key]
        if identity == UNKNOWN_IDENTITY:
            return "pending", None
        entries = self.state["membership"]
        token = "|".join(key)
        entry = entries.get(token, {})
        if entry.get("membership") == "present":
            return "confirmed", entry
        if observation is None:
            return "read-membership", None
        observed_at = instant(observation.get("observed_at"))
        for marker in ("intent_at", "observed_at"):
            prior = instant(entry.get(marker))
            if prior is not None and (observed_at is None or observed_at <= prior):
                return "read-membership", None

        observed_identity = platform_id(observation)
        expected = identity or entry.get("identity")
        state = observation.get("membership")
        group = official_group(key)
        # The exact detail star proves absence. Only an actual row in the
        # all-favorites view proves presence after a possible toggle.
        verified = (
            observed_at is not None
            and instrument_key(observation) == key
            and observed_identity != UNKNOWN_IDENTITY
            and (expected is None or observed_identity == expected)
            and (state, observation.get("surface"))
            in {("present", "favorites-all"), ("absent", "detail-star")}
            and (
                state == "absent"
                or (
                    observation.get("tab") == "全部"
                    and group is not None
                    and observation.get("group") == group
                )
            )
        )
        attempts = entry.get("attempts", 0)
        updated = {
            "observed_at": observation.get("observed_at") if observed_at else None,
            "attempts": attempts,
            "identity": expected or (observed_identity if verified else None),
            "membership": state if verified else "unknown",
        }
        for field in ("intent_at", "intent_source"):
            if field in entry:
                updated[field] = entry[field]
        if verified and "source" in observation:
            updated["source"] = observation["source"]
        entries[token] = updated
        if not verified:
            return "pending", updated
        if state == "present":
            return "confirmed", updated
        if attempts >= 1:
            return "pending", updated
        updated["attempts"] += 1
        updated["intent_at"] = now or observation["observed_at"]
        if "source" in updated:
            updated["intent_source"] = updated["source"]
        return "add-once", updated

    def seal(self, at, *, allow_pending=False):
        if "sealed_at" in self.state:
            return True
        timestamp = instant(at)
        if timestamp is None:
            return False
        entries = self.state["membership"]
        for key, identity in self.targets.items():
            if identity == UNKNOWN_IDENTITY:
                continue
            entry = entries.get("|".join(key), {})
            if not allow_pending and entry.get("membership") != "present":
                return False
            for marker in ("observed_at", "intent_at"):
                last_read = instant(entry.get(marker))
                if last_read is not None and last_read >= timestamp:
                    return False
        self.state["sealed_at"] = at
        return True

    def snapshot_is_fresh(self, at):
        sealed_at = instant(self.state.get("sealed_at"))
        observed_at = instant(at)
        return bool(sealed_at and observed_at and sealed_at < observed_at)


_MARKET_GROUPS = {
    "CN": "A股",
    "HK": "港股",
    "US": "美股",
    "CRYPTO": "加密货币",
    "JP": "日股",
    "SG": "新加坡股票",
    "AU": "澳股",
    "CA": "加拿大股票",
    "MY": "马股",
}
_FUTURE_GROUPS = {"HK": "香港期货", "US": "美国期货", "JP": "日本期货"}


def official_group(key):
    market, product, _ = key
    if product == "future":
        return _FUTURE_GROUPS.get(market)
    return _MARKET_GROUPS.get(market)


def source_filename(name):
    return isinstance(name, str) and bool(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name)
    )


def retained_payload(source, read_frame):
    if not isinstance(source, dict) or not source_filename(source.get("path")):
        return None
    try:
        payload = read_frame(source["path"])
    except (OSError, ValueError):
        return None
    if payload and sha256(payload).hexdigest() == source.get("sha256"):
        return payload
    return None


def retained_source(record, read_frame):
    return retained_payload(record.get("source"), read_frame) is not None


def heat_field(record):
    metric = record.get("metric")
    surface, field = record.get("surface"), record.get("field")
    if surface == "favorites-all" and record.get("tab") == "全部":
        if (metric, field) == ("relative_heat", "page-strength"):
            return 0
        if (metric, field) == ("instrument_heat", "category-strength"):
            return 1
    if (metric, surface, field) == (
        "instrument_heat",
        "detail",
        "detail-trend-relative-strength",
    ):
        return 1
    return None


def read_heat(
    collection, evidence, scope, read_frame, *, target_days, publication_cutoff=None
):
    """Project independently verified facts from one post-membership snapshot."""
    result = dict.fromkeys(collection.targets, (None, None))
    if not isinstance(evidence, dict) or any(
        evidence.get(k) != v for k, v in scope.items()
    ):
        return result
    acquisition_cutoff = instant(scope.get("cutoff"))
    cutoff = publication_cutoff or acquisition_cutoff
    snapshot_at = instant(evidence.get("snapshot_at"))
    records = evidence.get("records")
    if (
        acquisition_cutoff is None
        or cutoff is None
        or snapshot_at is None
        or (publication_cutoff is not None and snapshot_at <= acquisition_cutoff)
        or snapshot_at > cutoff
        or day(scope.get("date")) is None
        or not collection.snapshot_is_fresh(evidence["snapshot_at"])
        or not isinstance(records, list)
    ):
        return result
    seen = {}
    ids = {}
    for record in records:
        if not isinstance(record, dict) or any(
            record.get(k) != v for k, v in scope.items()
        ):
            continue
        key = instrument_key(record)
        if key not in result:
            continue
        known = collection.targets[key]
        known = (
            known
            if known is not None
            else collection.state["membership"].get("|".join(key), {}).get("identity")
        )
        identity = platform_id(record)
        if identity == UNKNOWN_IDENTITY or known == UNKNOWN_IDENTITY:
            continue
        if known is not None and identity != known:
            continue
        applicable = day(target_days.get(key))
        group = official_group(key)
        field = heat_field(record)
        score = record.get("value")
        at = instant(record.get("observed_at"))
        if (
            group is None
            or record.get("group") != group
            or applicable is None
            or day(record.get("data_date")) != applicable
            or record.get("snapshot_at") != evidence["snapshot_at"]
            or at is None
            or not snapshot_at <= at <= cutoff
            or field is None
            or type(score) is not int
            or not 0 <= score <= 100
            or not retained_source(record, read_frame)
        ):
            continue
        if identity is not None:
            ids.setdefault(key, set()).add(identity)
        seen.setdefault((key, field), set()).add(score)

    for key in result:
        if len(ids.get(key, ())) > 1:
            continue
        relative = seen.get((key, 0), ())
        instrument = seen.get((key, 1), ())
        result[key] = (
            next(iter(relative)) if len(relative) == 1 else None,
            next(iter(instrument)) if len(instrument) == 1 else None,
        )
    return result


def read_retained_heat(evidence, targets, target_days, read_frame):
    """Project only preexisting, read-only favorites from original row receipts."""
    from .paper_authority import strict_json

    cutoff = instant(evidence.get("cutoff"))
    documents = evidence.get("retained_rows")
    if cutoff is None or not isinstance(documents, list):
        return {}
    scores = {}
    identities = {}
    for source in documents:
        try:
            raw = retained_payload(source, read_frame)
            row = strict_json(raw) if raw else None
        except ValueError:
            continue
        if not isinstance(row, dict) or any(
            row.get(field, evidence[scope]) != evidence[scope]
            for field, scope in (
                ("report_date", "date"),
                ("revision", "edition"),
                ("edition", "edition"),
                ("cutoff", "cutoff"),
            )
        ):
            continue
        at = instant(row.get("observed_at"))
        path = row.get("path")
        parts = (
            [item.strip() for item in path.split("/")] if isinstance(path, str) else []
        )
        if (
            row.get("app") != "趋势动物 Pro"
            or len(parts) != 3
            or parts[:2] != ["收藏夹", "全部"]
            or row.get("confirmed_existing_favorite") is not True
            or type(row.get("write_attempts")) is not int
            or row["write_attempts"] != 0
            or at is None
            or at > cutoff
            or not retained_payload(
                {"path": row.get("frame"), "sha256": row.get("sha256")}, read_frame
            )
        ):
            continue
        group = parts[2]
        header = row.get("header_date")
        data_day = day(header.replace("/", "-")) if isinstance(header, str) else None
        group_day = row.get("group_date")
        if (
            data_day is None
            or row.get("data_date", data_day.isoformat()) != data_day.isoformat()
            or group_day
            not in (f"{data_day.month}/{data_day.day}", data_day.strftime("%m/%d"))
        ):
            continue
        identity = platform_id(row)
        if identity == UNKNOWN_IDENTITY:
            continue
        code = row.get("code")
        matches = [
            key
            for key, known in targets.items()
            if known != UNKNOWN_IDENTITY
            and (identity is None or known is None or identity == known)
            and official_group(key) == group
            and day(target_days.get(key)) == data_day
            and (
                instrument_key({"code": code, "market": key[0], "product": key[1]})
                == key
                or (
                    code is None
                    and identity == known
                    and identity
                    and identity.isdecimal()
                )
            )
        ]
        if len(matches) != 1:
            continue
        (key,) = matches
        if identity is not None:
            identities.setdefault(key, set()).add(identity)
        relative, own = scores.setdefault(key, (set(), set()))
        value = row.get("relative_heat")
        if type(value) is int and 0 <= value <= 100:
            relative.add(value)
        value = row.get("instrument_heat")
        label = row.get("under_label")
        if (
            type(value) is int
            and 0 <= value <= 100
            and isinstance(label, str)
            and "".join(label.split()) == f"{group}内{value}"
        ):
            own.add(value)
    return {
        key: tuple(
            next(iter(values)) if len(values) == 1 else None for values in fields
        )
        for key, fields in scores.items()
        if len(identities.get(key, ())) <= 1
    }


HEAT_LABELS = ("相对热度", "标的热度")


def display_values(row, heat, *, holding=False):
    if not heat or (entry := heat.get(instrument_key(row))) is None:
        return None
    identity, relative, instrument = entry
    actual = platform_id(row)
    if identity == UNKNOWN_IDENTITY:
        return ("待核", "待核")
    if identity is not None and identity != actual and not (holding and actual is None):
        return None
    return tuple(
        str(score) if score is not None else "待核" for score in (relative, instrument)
    )
