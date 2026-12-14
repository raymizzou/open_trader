"""The two approved HK inverse ETF routes and their retained visual proof."""

from datetime import datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple
from zoneinfo import ZoneInfo

PARENT = "香港ETF"
SUBPOOL = "香港反向做空ETF"
SIGNAL = "温转热"
HK_ZONE = ZoneInfo("Asia/Hong_Kong")


class InverseProduct(NamedTuple):
    code: str
    factor: int
    entry_fraction: Decimal


# HKEX CT/106/24 and PT/NIS/CCASS/083/2025 identify the inverse products.
PRODUCTS = {
    "7376.HK": InverseProduct("HK.07376", -1, Decimal("0.02")),
    "7399.HK": InverseProduct("HK.07399", -2, Decimal("0.01")),
}
BROKER_CODES = frozenset(product.code for product in PRODUCTS.values())


def observation_product(row):
    product = PRODUCTS.get(row.get("code"))
    if (
        product is not None
        and type(row.get("inverse_factor")) is int
        and row["inverse_factor"] == product.factor
        and (row.get("market"), row.get("instrument_type"), row.get("direction"))
        == ("HK", "etf", "short")
        and row.get("group") == PARENT
        and row.get("identity") == row["code"]
    ):
        return product
    return None


def order_product(row):
    product = PRODUCTS.get(row.get("instrument_id"))
    if (
        product is not None
        and type(row.get("inverse_factor")) is int
        and row["inverse_factor"] == product.factor
        and (row.get("market"), row.get("product"), row.get("direction"))
        == ("HK", "etf", "long")
        and row.get("code") == product.code
        and row.get("currency") == "HKD"
    ):
        return product
    return None


def window_end(line, at, *, planning=False):
    """Return the end of the current supported HK continuous session."""
    from .paper_evidence import instant

    opening, close = instant(line["opens_at"]), instant(line["closes_at"])
    local = at.astimezone(HK_ZONE)
    stamp = local.date()
    if stamp.isoformat() != line["session_date"] or not opening <= at < close:
        return None
    if line.get("action") != "exit-long" and line["session_date"] != "2026-12-14":
        deadline = min(close, opening + timedelta(minutes=30))
        return deadline if at < deadline else None
    lunch = datetime.combine(stamp, time(12), HK_ZONE)
    afternoon = datetime.combine(stamp, time(13), HK_ZONE)
    if at < lunch:
        return min(lunch, close)
    if at >= afternoon or (planning and close > afternoon):
        return close
    return None


def _unique(rows, predicate):
    (row,) = [row for row in rows if predicate(row)]
    return row


def _verified_document(directory, selection, logical_name):
    from .paper_authority import private_bytes, strict_json

    name = logical_name + ".json"
    if selection["sources"][logical_name] != name:
        raise ValueError("unexpected visual source path")
    raw = private_bytes(directory / name)
    digest = sha256(raw).hexdigest()
    if digest != selection["source_sha256"][logical_name]:
        raise ValueError("visual source digest mismatch")
    document = strict_json(raw)
    if any(
        document[key] != value
        for key, value in (
            ("report_date", selection["report_date"]),
            ("revision", selection["revision"]),
            ("source_release", selection["source"]["commit"]),
            ("cutoff", selection["cutoff"]),
        )
    ):
        raise ValueError("visual source identity mismatch")
    path = f"{selection['report_date']}/{selection['revision']}/{name}"
    return document, {"path": path, "sha256": digest}


def _clock(value, earliest, latest):
    from .paper_evidence import instant

    stamp = instant(value)
    if stamp is None or not earliest <= stamp <= latest:
        raise ValueError("visual time is outside the report observation window")
    return stamp


def _frame(directory, originals, reference, earliest, observed):
    from .paper_authority import private_bytes

    name = reference.split("#", 1)[0]
    path = Path(name)
    if path.parts[:1] != ("frames",) or path.as_posix() != name or ".." in path.parts:
        raise ValueError("unexpected visual frame path")
    record = _unique(originals, lambda item: item["path"] == name)
    _clock(record["observed_at"], earliest, observed)
    digest = sha256(private_bytes(directory.parent / path)).hexdigest()
    if record["sha256"] != digest:
        raise ValueError("original frame digest mismatch")
    return {"path": f"{directory.parent.name}/{name}", "sha256": digest}


def _path(reference):
    return reference.split("#", 1)[0]


def _materialize(directory, report, selection, row):
    from .paper_evidence import (
        bridge_projection,
        day,
        decimal,
        instant,
        parent_class_entry_gap,
        parent_temperature_direction_ok,
        target,
    )
    from .paper_facts import manifest_matches_leaf, observation_removed

    product = observation_product(row)
    if product is None or parent_class_entry_gap(report, row):
        raise ValueError("unverified inverse proxy ownership")
    matches = [
        (path, asset)
        for path, _, _, _, asset in bridge_projection(report)
        if asset.get("code") == row["code"]
        or asset.get("instrument_id") == row["identity"]
    ]
    ((path, asset),) = matches
    if (
        path != row["projection_path"]
        or row["section"] != "大类直属"
        or any(
            asset.get(key) != row[key] for key in ("name", "market", "instrument_type")
        )
        or asset.get("instrument_id") != row["identity"]
        or asset.get("code") != row["code"]
        or asset.get("currency") != row["currency"]
        or asset.get("lookup") in {"pending", "miss"}
        or observation_removed(asset)
        or asset.get("withdrawn") is True
    ):
        raise ValueError("unverified inverse proxy projection")
    visual, source = _verified_document(directory, selection, "visual-session")
    originals, receipt = _verified_document(directory, selection, "visual-originals")
    report_day = day(report["date"])
    cutoff = instant(report["cutoff"])
    earliest = datetime.combine(report_day - timedelta(days=1), time(16), HK_ZONE)
    next_day = datetime.combine(report_day + timedelta(days=1), time(), HK_ZONE)
    expected = target(report["collection"], "HK", report_day)
    if (
        type(visual["schema_version"]) is not int
        or visual["schema_version"] != 1
        or cutoff is None
        or not earliest <= cutoff < next_day
        or expected is None
        or row["target_day"] != expected.isoformat()
        or asset.get("data_date") not in (None, row["target_day"])
    ):
        raise ValueError("unverified inverse proxy date")
    board = visual["board"]
    parent = _unique(board["rows"], lambda item: item.get("name") == PARENT)
    active = visual["classes"][PARENT]
    proxy = _unique(
        active["members"],
        lambda item: SUBPOOL in (item.get("name"), item.get("instrument_id")),
    )
    scope = ("HK", "etf_group", SUBPOOL)
    when = row["target_day"]
    version = parent["version_key"]
    coverage = active["subpool_coverage"]
    if (
        parent["market"] != "HK"
        or parent["row_date"] != when
        or parent.get("indicator") == "flashing_yellow"
        or observation_removed(parent)
        or not parent_temperature_direction_ok(parent["temperature"], "short", parent)
        or not Decimal(0) <= decimal(parent["strength"]) <= 20
        or not isinstance(version, list)
        or not version
        or active["version"] != version
        or active["row_date"] != when
        or active["complete"] is not True
        or active["status"] != "complete"
        or active.get("pending_rescan") is True
        or active.get("pending_subpools")
        or coverage.get("pending_subpools")
        or SUBPOOL not in coverage["required_subpools"]
        or SUBPOOL not in coverage["completed_subpools"]
        or proxy["name"] != SUBPOOL
        or (proxy["market"], proxy["instrument_type"], proxy["instrument_id"]) != scope
        or proxy["removed"] is not False
        or observation_removed(proxy)
        or proxy["inverse_proxy"] is not True
        or not parent_temperature_direction_ok(proxy["temperature"], "long", proxy)
        or not Decimal(80) <= decimal(proxy["strength"]) <= 100
    ):
        raise ValueError("unverified inverse proxy class")
    parent_at = _clock(parent["observed_at"], earliest, cutoff)
    class_at = _clock(active["observed_at"], parent_at, cutoff)
    proxy_at = _clock(proxy["observed_at"], parent_at, class_at)
    scans = [
        (_clock(scan["observed_at"], earliest, cutoff), index, scan)
        for index, scan in enumerate(visual["subpool_observations"])
        if scan.get("group") == PARENT and scan.get("subpool") == SUBPOOL
    ]
    latest = max(stamp for stamp, _, _ in scans)
    scan_at, scan_index, scan = _unique(scans, lambda item: item[0] == latest)
    manifest_page = instant(active["page_timestamp"])
    leaf_page = instant(scan["page_timestamp"])
    if (
        manifest_page is None
        or leaf_page is None
        or not manifest_page <= leaf_page <= scan_at
        or manifest_page > class_at
    ):
        raise ValueError("unverified inverse proxy page time")
    bound = manifest_matches_leaf(
        scan,
        active["observed_at"],
        active["page_timestamp"],
        require_fields=True,
    )
    if (
        scan["complete"] is not True
        or scan["tail_seen"] is not True
        or scan["page"] != "subpool_components"
        or scan["market"] != "HK"
        or scan["version"] != version
        or scan["row_date"] != when
        or scan["subpool_identity"] != list(scope)
        or not bound
        or scan.get("directory_group") != coverage.get("directory_group")
        or scan["breadcrumb"] != coverage["breadcrumb"]
        or scan["proxy_mode"] != "inverse_long"
        or scan["target_signal"] != SIGNAL
        or scan["member_count"] != len(scan["members"])
        or target(
            {"targets": {"HK": when}, "target_evidence": scan["target_evidence"]},
            "HK",
            report_day,
        )
        != expected
    ):
        raise ValueError("unverified inverse proxy leaf")

    def own(item):
        return (
            item.get("code") == row["code"]
            or item.get("instrument_id") == row["identity"]
        )

    member_index, member = _unique(
        enumerate(scan["members"]),
        lambda item: own(item[1]),
    )
    hit = _unique(coverage["inverse_proxy_hits"], own)
    other_hits = (*scan.get("stale_members", ()), *coverage["direct_hits"])
    if (
        hit != member
        or any(own(item) for item in other_hits)
        or any(
            member.get(key) != row[key]
            for key in ("code", "name", "market", "instrument_type")
        )
        or member["instrument_id"] != row["identity"]
        or member["data_date"] != when
        or member["removed"] is not False
        or observation_removed(member)
        or member.get("withdrawn") is True
        or member["hit"] is not True
        or member["proxy_mode"] != "inverse_long"
        or member["temperature"] not in {"热", "沸"}
        or not isinstance(member["signals"], list)
        or not all(isinstance(tag, str) and tag.strip() for tag in member["signals"])
        or SIGNAL not in member["signals"]
    ):
        raise ValueError("unverified inverse proxy member")
    member_at = _clock(member["observed_at"], class_at, scan_at)
    contextual_refs = (
        (parent["source"], parent_at),
        (active["source"], class_at),
        (proxy["source"], proxy_at),
        (scan["source"], scan_at),
        (scan["tail_evidence"], scan_at),
        (member["source"], member_at),
    )
    detail = _path(member["detail_source"])
    if any(detail == _path(reference) for reference, _ in contextual_refs) or any(
        index != member_index
        and other.get("detail_source")
        and detail == _path(other["detail_source"])
        for index, other in enumerate(scan["members"])
    ):
        raise ValueError("inverse proxy detail frame ownership is ambiguous")
    frames = {}
    for reference, observed in (*contextual_refs, (member["detail_source"], member_at)):
        frame = _frame(directory, originals["records"], reference, earliest, observed)
        frames[frame["path"]] = frame
    location = (
        f"{source['path']}#$.subpool_observations[{scan_index}].members[{member_index}]"
    )
    return {
        "actual_day": when,
        "state": "qualified",
        "report_action": "first_observation",
        "missing_fields": [],
        "facts": {
            "labels": {"value": member["signals"], "source": f"{location}#signals"},
            "current": {
                "value": member["temperature"],
                "source": f"{location}#temperature",
            },
        },
        "sources": [source, receipt, *frames.values()],
    }


def retain_proxies(directory, report, selection):
    """Fill only the private builder's unqualified slots for these two products."""
    for row in selection["daily_bridge"]["observations"]:
        product = PRODUCTS.get(row["code"])
        if (
            product is None
            or row["state"] != "unknown"
            or row.get("removed") is True
            or row.get("withdrawn") is True
            or any(
                row.get(key)
                for key in (
                    "conflicts",
                    "negative_fields",
                    "identity_gaps",
                    "facts",
                    "sources",
                    "observations",
                )
            )
        ):
            continue
        marked = row | {"inverse_factor": product.factor}
        try:
            evidence = _materialize(directory, report, selection, marked)
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError):
            continue
        row.update(evidence, inverse_factor=product.factor)


def verify_proxy(directory, report, selection, row):
    """Require the frozen proxy to match the currently retained original bytes."""
    if (
        row.get("removed") is True
        or row.get("withdrawn") is True
        or any(
            row.get(key) for key in ("conflicts", "negative_fields", "identity_gaps")
        )
        or any(
            row.get(key) != value
            for key, value in _materialize(directory, report, selection, row).items()
        )
    ):
        raise ValueError("unverified retained inverse proxy")
