"""Freeze verified exit observations independently of opening candidates."""

import os
import re
import stat
from contextlib import nullcontext
from datetime import datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from .market_calendars import builtin_market_calendars, market_component_floor
from .paper_authority import HEX_DIGEST, HEX_SHA, private_bytes, read_json, strict_json
from .paper_calendar import frozen_calendars
from .paper_evidence import (
    SIGNALS,
    TAIPEI,
    bridge_projection,
    continuous_target,
    day,
    decimal,
    format_quantity,
    identity,
    instant,
    native_signal,
    observation_signal,
    opening_field_proofs_match,
    paper_report_projection,
    product_for,
    quantity_decimal,
    quantity_value,
    report_window_start,
    step_size_for,
    target,
    text,
)
from .paper_hk_inverse import BROKER_CODES as HK_INVERSE_CODES
from .paper_hk_inverse import PRODUCTS as HK_INVERSE_PRODUCTS
from .paper_hk_inverse import observation_product as hk_inverse_observation
from .paper_hk_inverse import order_product as hk_inverse_order
from .paper_public import FLAT_REASON
from .paper_store import execution_line

OBSERVATIONS = "held-exit-observations.json"
OBSERVATION_SCHEMA = "trend-v3-held-exit-observations/v1"
SCHEMA = "trend-v3-held-exits/v1"
CAPTURED_SCHEMA = "trend-v3-held-exits/v2"
RECORDED_SCHEMA = "trend-v3-held-exits/v3"
RECORDED_POLICY = "trend-v3-held-stock-recorded/v1"
STOCK_TRIM_POLICY = "trend-v3-held-stock-recorded/v2"
CRYPTO_RECORDED_POLICY = "trend-v3-held-crypto-recorded/v1"
CRYPTO_SMALL_CLOSE_POLICY = "trend-v3-held-crypto-recorded/v2"
HK_INVERSE_RECORDED_POLICY = "trend-v3-held-hk-inverse-recorded/v1"
EXIT_ACTIONS = ("exit-long", "exit-short")
RECORDED_FLAT_REASON = "当期个股温度为平"
LABELS = ("右侧结束", "危险信号")
CRYPTO_LONG_FULL_LABELS = LABELS
CRYPTO_SHORT_FULL_LABELS = ("左侧结束", "反抽警报")
CRYPTO_LABELS = ("右侧结束", "危险信号", "左侧结束", "反抽警报", "开香槟", "上天台")
CRYPTO_LONG_TRIM_LABEL = "开香槟"
CRYPTO_SHORT_TRIM_LABEL = "上天台"
CRYPTO_LONG_EXIT_TEMPS = ("平", "凉", "寒", "冻")
CRYPTO_SHORT_EXIT_TEMPS = ("平", "温", "热", "沸")
TRIM_BELOW_MINIMUM = "exit_trim_below_minimum_size"
SOURCE_NAME = re.compile(r"held-exit-[A-Za-z0-9][A-Za-z0-9._-]*\.json")
FRAME_NAME = re.compile(r"held-exit-[A-Za-z0-9][A-Za-z0-9._-]*\.(?:png|jpg|jpeg)")


def discipline_for_release(release):
    """Read the discipline artifact from the original immutable release."""
    if not HEX_SHA.fullmatch(release):
        raise ValueError("invalid discipline release")
    path = Path.home() / ".config/trend-animals/skill-releases" / release / "纪律.md"
    if path.resolve(strict=True) != path:
        raise ValueError("original discipline path must be canonical")
    for directory in (path.parent.parent, path.parent):
        info = directory.stat()
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("original release is not owner-controlled")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
            or info.st_nlink != 1
            or info.st_size > 1_000_000
        ):
            raise ValueError("original discipline is not an owned release artifact")
        raw = stream.read(1_000_001)
    match = re.search(r"^# 趋势交易纪律 (v[0-9]+(?:\.[0-9]+)*)\b", raw.decode(), re.M)
    if not match:
        raise ValueError("original discipline version is unavailable")
    return {"version": match[1], "release": release, "sha256": sha256(raw).hexdigest()}


def observation_refs(document):
    if document.get("schema") != OBSERVATION_SCHEMA:
        raise ValueError("invalid held exit capture schema")
    if not isinstance(document.get("records"), list):
        raise ValueError("invalid held exit capture records")
    paths = {}
    for entry in document["records"]:
        path = entry["path"]
        digest = entry["sha256"]
        if (
            not SOURCE_NAME.fullmatch(path)
            or path in paths
            or path == OBSERVATIONS
            or not HEX_DIGEST.fullmatch(digest)
        ):
            raise ValueError("invalid held exit capture source")
        paths[path] = digest
    return paths


def frame_reference(row):
    frame = row["frame"]
    path, digest = frame["path"], frame["sha256"]
    if not FRAME_NAME.fullmatch(path) or not HEX_DIGEST.fullmatch(digest):
        raise ValueError("invalid held exit frame reference")
    return path, digest


def _observations(
    directory,
    document,
    projection,
    cutoff,
    *,
    capture_temperature=False,
):
    from .paper_binance import canonical_crypto_code
    from .paper_facts import TEMPERATURES

    observed = {}
    unverified = set()
    complete = True
    collection = projection.get("collection", {})
    calendar_ref = collection.get("held_market_calendar")
    from .paper_held_window import frozen_window

    window_start = frozen_window(directory, projection)
    target_evidence = collection.get("target_evidence", {})
    calendars = frozen_calendars(directory, projection, cutoff) if calendar_ref else {}
    report_day = day(projection["date"])
    for path, digest in observation_refs(document).items():
        key = None
        try:
            raw = private_bytes(directory / path)
            if sha256(raw).hexdigest() != digest:
                raise ValueError("held exit source digest mismatch")
            row = strict_json(raw)
            owner = identity(row["instrument_id"])
            market = row["market"]
            code = row["code"]
            if (
                owner is None
                or not isinstance(code, str)
                or not isinstance(market, str)
            ):
                raise ValueError("held exit instrument identity is unverified")
            crypto_market = market in {"CRYPTO", "CC"}
            key = (code, "CRYPTO" if crypto_market else market, owner)
            instrument_type = row["instrument_type"]
            crypto = (
                crypto_market and isinstance(instrument_type, str)
                and product_for(instrument_type, market) == "crypto"
            )
            inverse = HK_INVERSE_PRODUCTS.get(owner)
            inverse_capture = (
                market == "HK" and instrument_type == "etf"
                and inverse is not None and code == inverse.code
            )
            image, digest_image = frame_reference(row)
            if sha256(private_bytes(directory / image)).hexdigest() != digest_image:
                raise ValueError("held exit frame digest mismatch")
            calendar_market = "CN" if market in {"SH", "SZ"} else market
            expected = (
                continuous_target(collection, "CRYPTO", report_day) if crypto
                else target(collection, calendar_market, report_day)
            )
            calendar = calendars.get(calendar_market)
            timestamp = instant(row["observed_at"])
            updated = instant(row.get("updated_at", row["observed_at"]))
            actual = day(row["data_date"])
            labels = row["labels"]
            if (
                (
                    not crypto and not inverse_capture
                    and (crypto_market or instrument_type != "stock")
                )
                or (crypto and canonical_crypto_code(code) != code)
                or row["surface"] not in {"official-detail", "official-market-row"}
                or not isinstance(labels, list)
                or not all(isinstance(tag, str) for tag in labels)
            ):
                raise ValueError("held exit observation is unverified")
            temperature = row.get("temperature")
            if crypto:
                updated = instant(row.get("updated_at"))
                valid = (
                    actual is not None
                    and actual == expected
                    and timestamp is not None
                    and timestamp <= cutoff
                    and updated is not None
                    and updated <= timestamp
                    and updated
                    >= datetime.combine(actual + timedelta(days=1), time(), TAIPEI)
                    and (
                        timestamp.astimezone(TAIPEI).date() == report_day
                        or (window_start is not None and window_start <= timestamp)
                    )
                )
            else:
                valid = (
                    actual is not None
                    and actual == expected
                    and timestamp is not None
                    and timestamp <= cutoff
                    and (
                        window_start is None
                        or (
                            window_start <= timestamp
                            and instant(row.get("updated_at")) is not None
                        )
                    )
                    and updated is not None
                    and updated <= timestamp
                    and updated.astimezone(TAIPEI).date() >= actual
                    and timestamp.date() >= actual
                    and (
                        timestamp.astimezone(TAIPEI).date() == report_day
                        or (
                            window_start is not None
                            and window_start <= timestamp
                            and calendar is not None
                        )
                        or (
                            window_start is None
                            and calendar_market in {"CN", "HK"}
                            and instrument_type == "stock"
                            and report_window_start(report_day) <= timestamp
                            and timestamp.astimezone(TAIPEI).date() < report_day
                            and "updated_at" in row
                            and updated >= market_component_floor(
                                calendar_market, actual.isoformat(),
                                proof=target_evidence.get(calendar_market),
                            )
                        )
                    )
                    and (
                        not calendar_ref
                        or (
                            calendar is not None
                            and calendar == target_evidence.get(calendar_market)
                            and instant(calendar["acquired_at"]) <= timestamp
                        )
                    )
                )
            observed.setdefault(key, []).append(
                {
                    "data_date": actual.isoformat(),
                    "observed_at": timestamp.isoformat(),
                    "labels": [
                        tag
                        for tag in (
                            CRYPTO_LABELS if crypto else
                            (*LABELS, CRYPTO_LONG_TRIM_LABEL) if (
                                not inverse_capture and calendar_market in {"CN", "HK"}
                            ) else LABELS
                        )
                        if tag in labels
                    ],
                    "source": path,
                    "sha256": digest,
                    "frame": image,
                    "frame_sha256": digest_image,
                    **({"product": "etf"} if inverse_capture else {}),
                    **(
                        {"temperature": temperature}
                        if capture_temperature and temperature in TEMPERATURES
                        else {}
                    ),
                    **(
                        {"calendar_sha256": calendar_ref["sha256"]}
                        if calendar_ref and not crypto else {}
                    ),
                }
                if valid
                else None
            )
        except (KeyError, OSError, TypeError, ValueError):
            if key is None:
                complete = False
            else:
                unverified.add(key)
    return observed, complete, unverified


def _crypto_opening(line, scope, direction):
    return (
        line["product"] == "crypto"
        and line.get("contract_type") == "PERPETUAL"
        and line.get("leverage") == 1
        and decimal(line["multiplier"]) == 1
        and line["direction"] == direction
        and direction in {"long", "short"}
        and line.get("action") not in EXIT_ACTIONS
        and scope["category"] == "futures"
        and scope["market"] == "CRYPTO"
        and scope["currency"] == line["currency"] == "USDT"
    )


def _plan_report(root, evidence, plan):
    from .kelly_paper_source import frozen_report

    date, revision = plan["date"], plan["report_version"]
    info = read_json(evidence / date / revision / "report-verification.json")
    return frozen_report(root, date, revision, info["source"]["commit"])


def _verified_prior_exit(token, snapshot, report, row, opening_token, cutoff, store):
    from .kelly_paper_source import authorized_attempt

    attempt, line, scope, earliest = authorized_attempt(token, snapshot)
    filled = quantity_decimal(attempt["filled"])
    requested = quantity_decimal(attempt["quantity"])
    notional = decimal(attempt["filled_notional"])
    settled = instant(attempt["reconciled"])
    kind = line.get("exit_kind")
    valid_reduction = (
        kind == "trim-third" and attempt["state"] in {"filled", "cancelled"}
        or kind == "full-close" and line.get("product") == "crypto"
        and attempt["state"] == "cancelled"
        and filled is not None and requested is not None and filled < requested
    )
    if (
        line.get("action") != f"exit-{row.get('direction', 'long')}"
        or not valid_reduction
        or line["position_key"] != row.get("position", row.get("position_key"))
        or line["origin"]["attempt"] != opening_token
        or scope != line["origin"]["account_scope"]
        or settled is None or not earliest <= settled <= cutoff
        or filled is None or filled <= 0 or notional is None or notional <= 0
        or not any(
            matches_frozen_exit(frozen, line)
            for frozen in report.selection.get("held_exits", {}).get("rows", ())
        )
    ):
        raise ValueError("prior exit attribution is unverified")
    if line["product"] == "stock":
        from .paper_store import exit_receipt

        receipt = exit_receipt(store, token, cutoff)
        if (
            requested is None or requested != quantity_decimal(line["quantity"])
            or filled > requested
            or (filled == requested) != (attempt["state"] == "filled")
            or not receipt
        ) or (
            receipt["order_id"], receipt["state"],
            quantity_decimal(receipt["quantity"]),
            quantity_decimal(receipt["filled"]), decimal(receipt["filled_notional"]),
        ) != (attempt["order_id"], attempt["state"], requested, filled, notional):
            raise ValueError("prior stock exit receipt is unverified")
    return {
        "plan": attempt["plan"], "order": attempt["order_id"],
        "quantity": quantity_value(filled), "notional": str(notional),
        "signal_date": line["signal_date"], "exit_kind": line["exit_kind"],
        "reconciled": settled.isoformat(),
    }


def _opening_fill_chain(openings, load_plan):
    """Check that successive fills belong to one unchanged opening line."""
    from .paper_entry import carried_attempt_plan_ids, same_opening_approval_line

    first, first_terms = openings[0]
    root_plan = load_plan(first["plan"])
    prior_plans = set()
    for attempt, terms in openings:
        plan_id = attempt["plan"]
        plan = load_plan(plan_id)
        frozen = terms
        if plan is not None and "approved_fraction" in terms:
            frozen = next(
                (item for item in plan["lines"] if item["item"] == terms["item"]), None,
            )
        if (
            plan is None or frozen is None
            or attempt["economic_key"] != first["economic_key"]
            or terms["item"] != first_terms["item"]
            or not same_opening_approval_line(plan, frozen, root_plan)
        ):
            return False
        if (
            prior_plans - {plan_id}
            and not prior_plans <= (
                {plan_id} | carried_attempt_plan_ids(plan, frozen, load_plan)
            )
        ):
            return False
        prior_plans.add(plan_id)
    return True


def stock_origins(root, cutoff, *, flat_candidates=(), execution=None):
    """Recover only single attributed economic origins from official execution."""
    from .kelly_paper_source import (
        authorized_attempt,
        has_position_history,
        read_execution,
        report_execution,
    )
    from .kelly_report import _open_positions, _opening_label, _position_attempts
    from .paper_entry import _average_entry_matches
    from .paper_risk import decimal_difference, decimal_sum

    evidence = root / "reports/_evidence"
    database = evidence / ".paper-entry/state.sqlite3"
    if not database.exists():
        return []
    results = []
    reader = (
        nullcontext(execution) if execution is not None else read_execution(database)
    )
    with reader as (db, schema):
        if not has_position_history(schema):
            return []
        positions = _open_positions(db, cutoff, include_unvalued=True)
        attempts_by_position = _position_attempts(
            db, positions, cutoff, include_unreconciled_reductions=True,
        )
        for key, attempts in attempts_by_position.items():
            position_at, position = positions[key]
            quantity = decimal(position["quantity"])
            crypto = position["product"] == "crypto"
            inverse = (
                position["product"] == "etf"
                and position["market"] == "HK"
                and position["code"] in HK_INVERSE_CODES
            )
            if quantity is None or not quantity or (
                not crypto and (
                    quantity < 0 or (not inverse and position["product"] != "stock")
                )
            ):
                continue
            direction = "long" if quantity > 0 else "short"
            stock = (
                position["product"] == "stock"
                and position["market"] in {"CN", "SH", "SZ", "HK"}
            )
            row = {
                "position": key,
                "code": position["code"],
                "market": position["market"],
                "quantity": format_quantity(quantity.copy_abs())
                if crypto
                else str(quantity),
                "state": "pending",
                **({"product": "crypto", "direction": direction} if crypto else {}),
            }
            if inverse:
                row.update(product="etf", direction=direction, currency="HKD")
            results.append(row)
            if ((crypto or inverse or stock and position.get("take_profit_attempts"))
                    and position.get("attribution_verified") is not True):
                continue
            try:
                opening_attempts, exit_attempts = attempts, []
                if crypto or stock:
                    opening_attempts = []
                    for token, plan in attempts:
                        attempt = db.execute(
                            "SELECT item, state, reconciled FROM attempts "
                            "WHERE token=?",
                            (token,),
                        ).fetchone()
                        if _unresolved_crypto_attempt(attempt):
                            raise ValueError("position has an unresolved attempt")
                        (terms,) = [
                            line
                            for line in plan["lines"]
                            if line["item"] == attempt["item"]
                        ]
                        group = (
                            exit_attempts
                            if terms.get("action") in EXIT_ACTIONS
                            else opening_attempts
                        )
                        group.append((token, plan))
                if not opening_attempts:
                    continue
                plan = opening_attempts[0][1]
                report = _plan_report(root, evidence, plan)
                release = report.info["source"]["commit"]
                snapshot = report_execution(db, schema, report)
                verified = sorted(
                    (
                        authorized_attempt(token, snapshot)
                        for token, _ in opening_attempts
                    ),
                    key=lambda item: item[0]["number"],
                )
                opening, line, scope, _ = verified[0]
                if not _opening_fill_chain(
                    [(attempt, terms) for attempt, terms, _, _ in verified],
                    snapshot.plans.get,
                ):
                    continue
                if crypto and (
                    not _crypto_opening(line, scope, direction)
                    or step_size_for(line) is None
                ):
                    continue
                open_fills = {}
                opening_times = []
                total_cost = decimal(0)
                for attempt, terms, account_scope, earliest in verified:
                    observed = instant(attempt["reconciled"])
                    notional = decimal(attempt["filled_notional"])
                    filled = (
                        quantity_decimal(attempt["filled"])
                        if crypto
                        else attempt["filled"]
                    )
                    if (
                        account_scope != scope
                        or line["direction"] != direction
                        or line.get("action") in EXIT_ACTIONS
                        or decimal(line["multiplier"]) != 1
                        or attempt["state"] not in {"filled", "cancelled"}
                        or (not crypto and type(filled) is not int)
                        or filled is None or filled <= 0
                        or observed is None
                        or not earliest <= observed <= position_at
                        or notional is None
                        or notional <= 0
                    ):
                        raise ValueError("opening fill attribution is unverified")
                    open_fills[attempt["token"]] = {
                        "order": attempt["order_id"],
                        "quantity": quantity_value(filled) if crypto else filled,
                        "notional": str(notional),
                    }
                    if attempt["plan"] != opening["plan"]:
                        open_fills[attempt["token"]]["plan"] = attempt["plan"]
                    opening_times.append(observed)
                    total_cost = (
                        decimal_sum((total_cost, notional))
                        if crypto
                        else total_cost + notional
                    )
                average = decimal(position["average_entry"])
                prior_exits = {}
                if crypto or exit_attempts:
                    for token, exit_plan in exit_attempts:
                        prior_report = _plan_report(root, evidence, exit_plan)
                        prior_snapshot = report_execution(db, schema, prior_report)
                        prior_exits[token] = _verified_prior_exit(
                            token,
                            prior_snapshot,
                            prior_report,
                            row,
                            opening["token"],
                            position_at,
                            db,
                        )
                    open_total = decimal_sum(
                        quantity_decimal(fill["quantity"])
                        for fill in open_fills.values()
                    )
                    exit_total = decimal_sum(
                        quantity_decimal(fill["quantity"])
                        for fill in prior_exits.values()
                    )
                    remaining = decimal_difference(open_total, exit_total)
                    if (
                        remaining <= 0
                        or remaining != quantity.copy_abs()
                        or average is None
                        or (
                            not _average_entry_matches(
                                total_cost / open_total, average, line,
                            )
                            if crypto else total_cost / open_total != average
                        )
                    ):
                        continue
                elif (
                    sum(fill["quantity"] for fill in open_fills.values()) != quantity
                    or average != total_cost / quantity
                ):
                    continue
                if inverse:
                    group = _inverse_opening_group(report, line, evidence)
                    if group is None:
                        continue
                else:
                    group, _, _ = _opening_label(report, line, evidence)
                    if not original_signal_consistent(report, line, evidence):
                        continue
                discipline = discipline_for_release(release)
            except (KeyError, OSError, TypeError, ValueError):
                continue
            row.update(
                instrument_id=line["instrument_id"],
                **({"inverse_factor": line["inverse_factor"]} if inverse else {}),
                origin={
                    "plan": opening["plan"],
                    "attempt": opening["token"],
                    "order": opening["order_id"],
                    "open_fills": open_fills,
                    "report": report.ref,
                    "group": group,
                    "discipline": discipline,
                    "account": line["account"],
                    "account_identity": scope["identity"],
                    "account_scope": scope,
                    "currency": line["currency"],
                    "average_entry": position["average_entry"],
                    "opened_at": max(opening_times).isoformat(),
                    "lot": line["lot"],
                    "economic_instrument": line["economic_instrument"],
                    **(
                        {
                            "product": "crypto",
                            "direction": direction,
                            "contract_type": "PERPETUAL",
                            "leverage": 1,
                            "step_size": format_quantity(step_size_for(line)),
                        }
                        if crypto
                        else {}
                    ),
                    **(
                        {
                            "prior_exits": prior_exits,
                            **(
                                {"take_profit_triggered": True}
                                if _has_trim(prior_exits)
                                else {}
                            ),
                            "last_activity_at": max(
                                *opening_times,
                                *(
                                    instant(trim["reconciled"])
                                    for trim in prior_exits.values()
                                ),
                            ).isoformat(),
                        }
                        if prior_exits
                        else {}
                    ),
                },
            )
            instrument = (row["code"], row["market"], row["instrument_id"])
            if (
                instrument in flat_candidates
                and scope.get("category") == "securities"
                and right_side_opening(report, line, group, evidence)
            ):
                row["right_side"] = True
    return results


def _inverse_opening_group(report, line, evidence):
    from .paper_facts import retained_bridge

    product = hk_inverse_order(line)
    if (
        not product or line.get("action") in EXIT_ACTIONS
        or line["signal"] != SIGNALS["long"][2]
    ):
        return None
    rows = retained_bridge(report.projection, report.selection, report.info, evidence)
    (row,) = [
        row for row in rows or ()
        if row["state"] == "qualified"
        and hk_inverse_observation(row) == product
        and [row["projection_path"]] == line.get("observation_paths")
        and row["identity"] == line["instrument_id"]
        and row["actual_day"] == line["signal_date"]
        and row["group"] == line["group"]
        and line["signal"] in row["facts"]["labels"]["value"]
    ]
    return row["group"]


def original_signal_consistent(report, line, evidence):
    """Check a certified source's signal without classifying the opening subtype."""
    from .paper_facts import retained_bridge

    rows = retained_bridge(report.projection, report.selection, report.info, evidence)
    if rows is not None:
        matches = [
            row
            for row in rows
            if [row["projection_path"]] == line.get("observation_paths")
            and row["state"] == "qualified"
        ]
        return (
            len(matches) == 1
            and line["signal"] in matches[0]["facts"]["labels"]["value"]
        )
    # The legacy native schema explicitly certifies its transition signal.
    from .kelly_paper_source import opening_group

    return right_side_opening(report, line, opening_group(report, line), evidence)


def right_side_opening(report, line, group, evidence):
    """Verify the original first observation against its own raw sources."""
    from .paper_facts import RawEvidence, direct_selection, retained_bridge
    from .paper_report import normalize_field_sources

    if line["signal"] != SIGNALS["long"][2]:
        return False
    try:
        bridge = retained_bridge(
            report.projection, report.selection, report.info, evidence
        )
        if bridge is not None:
            # The retained bridge has already checked the rule and raw own-row facts.
            return any(
                [row["projection_path"]] == line.get("observation_paths")
                and row["state"] == "qualified"
                for row in bridge
            )
        selection = normalize_field_sources(
            report.selection, report.info["report_date"]
        )
        projection = paper_report_projection(report.projection, selection, report.info)
        ((path, group_row, asset),) = [
            (path, group_row, asset)
            for path, direction, group_row, section, asset
            in bridge_projection(projection)
            if direction == "long" and section == "大类直属"
            and group_row["name"] == group
            and identity(asset.get("instrument_id")) == line["instrument_id"]
        ]
        field_evidence = projection["collection"]["evidence"]
        when = day(line["signal_date"])
        signal = native_signal(
            selection, asset, group_row, when,
            field_evidence.get(f"{path}/signal_events")
            or field_evidence.get(f"{path}/trend"),
        )
        if signal is None or not opening_field_proofs_match(
            asset, signal["value"], field_evidence, path, when, signal["version"],
        ):
            return False
        observation = direct_selection(selection, asset, group_row)
        RawEvidence(evidence, selection).signal(observation)
        return observation_signal(
            "long", observation.get("previous"), observation.get("current"),
            observation["labels"],
        )
    except (KeyError, IndexError, OSError, TypeError, ValueError):
        return False


def retained_right_side(root, row, cutoff, *, recorded=False, execution=None):
    """Recheck the opening, borrowing a caller-owned validated execution snapshot."""
    from .kelly_paper_source import (
        authorized_attempt,
        frozen_report,
        read_execution,
        report_execution,
    )
    from .kelly_report import _opening_label

    evidence = root / "reports/_evidence"
    try:
        origin = row["origin"]
        crypto = row.get("product") == "crypto" or origin.get("product") == "crypto"
        inverse = hk_inverse_order(row)
        date, revision, _ = origin["report"].split("/")
        discipline = origin["discipline"]
        report = frozen_report(root, date, revision, discipline["release"])
        if (
            report.ref != origin["report"]
            or instant(report.info["cutoff"]) > cutoff
            or discipline_for_release(discipline["release"]) != discipline
        ):
            return False
        reader = (
            nullcontext(execution) if execution is not None
            else read_execution(evidence / ".paper-entry/state.sqlite3")
        )
        with reader as (db, schema):
            snapshot = report_execution(db, schema, report)
            if crypto or origin.get("prior_exits"):
                for token, trim in origin.get("prior_exits", {}).items():
                    (raw,) = db.execute(
                        "SELECT body FROM plans WHERE id=?", (trim["plan"],)
                    ).fetchone()
                    prior_report = _plan_report(root, evidence, strict_json(raw))
                    prior_snapshot = report_execution(db, schema, prior_report)
                    if trim != _verified_prior_exit(
                        token,
                        prior_snapshot,
                        prior_report,
                        row,
                        origin["attempt"],
                        cutoff,
                        db,
                    ):
                        return False
        first, line, scope, _ = authorized_attempt(origin["attempt"], snapshot)
        valid_opening = (
            _crypto_opening(line, scope, origin["direction"])
            and row["direction"] == origin["direction"]
            and origin["product"] == "crypto"
            and origin["contract_type"] == "PERPETUAL"
            and origin["leverage"] == 1
            and quantity_decimal(origin["step_size"]) == step_size_for(line)
            if crypto else (
                line["direction"] == "long"
                and (
                    hk_inverse_order(line) == inverse
                    if inverse else line["product"] == "stock"
                )
                and line.get("action") != "exit-long"
                and scope["category"] == "securities"
            )
        )
        if (
            (first["plan"], first["order_id"]) != (origin["plan"], origin["order"])
            or (line["code"], line["market"], line["instrument_id"])
            != (row["code"], row["market"], row["instrument_id"])
            or not valid_opening
            or line["account"] != origin["account"]
            or scope != origin["account_scope"]
            or scope["identity"] != origin["account_identity"]
        ):
            return False
        fills = origin["open_fills"]
        if origin["attempt"] not in fills:
            return False
        verified = sorted(
            (authorized_attempt(token, snapshot) for token in fills),
            key=lambda item: item[0]["number"],
        )
        if (
            verified[0][0]["token"] != origin["attempt"]
            or not _opening_fill_chain(
                [(attempt, terms) for attempt, terms, _, _ in verified],
                snapshot.plans.get,
            )
        ):
            return False
        opening_times = []
        for attempt, _, account, earliest in verified:
            fill = fills[attempt["token"]]
            settled = instant(attempt["reconciled"])
            observed = (attempt["filled"], fill["quantity"])
            if crypto:
                observed = tuple(quantity_decimal(value) for value in observed)
                if observed[0] is None or observed[0] <= 0:
                    return False
            if (
                attempt["plan"] != fill.get("plan", origin["plan"])
                or account != scope
                or attempt["state"] not in {"filled", "cancelled"}
                or settled is None or not earliest <= settled <= cutoff
                or observed[0] != observed[1]
                or (attempt["order_id"], decimal(attempt["filled_notional"]))
                != (fill["order"], decimal(fill["notional"]))
            ):
                return False
            opening_times.append(settled)
        recorded_stock = row.get("recorded_policy") == STOCK_TRIM_POLICY
        if recorded_stock and (
            instant(row["proof"]["observed_at"]) < max(opening_times)
            or origin["lot"] != line["lot"]
        ):
            return False
        if crypto or recorded_stock or origin.get("prior_exits"):
            from .paper_risk import decimal_difference, decimal_sum

            trims = origin.get("prior_exits", {})
            if (
                (
                    (crypto or trims or "opened_at" in origin)
                    and instant(origin.get("opened_at")) != max(opening_times)
                )
                or _has_trim(trims) != (origin.get("take_profit_triggered") is True)
                or (
                    trims
                    and instant(origin.get("last_activity_at"))
                    != max(
                        *opening_times,
                        *(instant(trim["reconciled"]) for trim in trims.values()),
                    )
                )
                or quantity_decimal(row["quantity"])
                != decimal_difference(
                    decimal_sum(
                        quantity_decimal(fill["quantity"]) for fill in fills.values()
                    ),
                    decimal_sum(
                        quantity_decimal(trim["quantity"]) for trim in trims.values()
                    ),
                )
                or not crypto and (
                    decimal(origin["average_entry"])
                    != sum(decimal(fill["notional"]) for fill in fills.values())
                    / sum(quantity_decimal(fill["quantity"]) for fill in fills.values())
                )
            ):
                return False
        if inverse:
            total_quantity = sum(
                quantity_decimal(fill["quantity"]) for fill in fills.values()
            )
            total_cost = sum(decimal(fill["notional"]) for fill in fills.values())
            return (
                total_quantity == quantity_decimal(row["quantity"])
                and total_cost / total_quantity == decimal(origin["average_entry"])
                and instant(origin["opened_at"]) == max(opening_times)
                and _inverse_opening_group(report, line, evidence) == origin["group"]
            )
        group, _, _ = _opening_label(report, line, evidence)
        return group == origin["group"] and (
            original_signal_consistent(report, line, evidence)
            if recorded or crypto
            else right_side_opening(report, line, group, evidence)
        )
    except (KeyError, IndexError, OSError, TypeError, ValueError):
                return False


def exit_reasons(row):
    labels = row["proof"]["labels"]
    if row.get("product") == "crypto":
        long = row["direction"] == "long"
        trim = CRYPTO_LONG_TRIM_LABEL if long else CRYPTO_SHORT_TRIM_LABEL
        if row.get("exit_kind") == "trim-third":
            return [trim]
        if row.get("exit_kind") == "full-close":
            triggers = CRYPTO_LONG_FULL_LABELS if long else CRYPTO_SHORT_FULL_LABELS
            reasons = [tag for tag in triggers if tag in labels]
            if row.get("flat_exit"):
                reasons.append(
                    "当期温度为平" if row["proof"].get("temperature") == "平"
                    else "当期温度离开右侧" if long else "当期温度离开左侧"
                )
            if not reasons and row.get("recorded_policy") == CRYPTO_SMALL_CLOSE_POLICY:
                return [trim] if trim in labels else []
            return reasons
        return labels
    if row.get("recorded_policy") == STOCK_TRIM_POLICY:
        full_reasons = [label for label in labels if label in LABELS]
        if (
            not full_reasons and not row.get("flat_exit")
            and CRYPTO_LONG_TRIM_LABEL in labels
        ):
            return [CRYPTO_LONG_TRIM_LABEL]
        labels = full_reasons
    if row.get("flat_exit"):
        if row.get("product") == "etf":
            return [*labels, "当期标的温度为平"]
        return [
            *labels,
            RECORDED_FLAT_REASON if row.get("recorded_policy") else FLAT_REASON,
        ]
    return labels


def _trimmed_on_data_day(row):
    return any(
        previous["exit_kind"] == "trim-third"
        and previous["signal_date"] == row["proof"]["data_date"]
        for previous in row["origin"].get("prior_exits", {}).values()
    )


def _take_profit_kind(row, step):
    position = quantity_decimal(row.get("quantity"))
    step = quantity_decimal(step)
    if position is None or position <= 0 or step is None or step <= 0:
        return None
    quantity = _exit_order_quantity(position, step, "trim-third")
    return "trim-third" if quantity else "full-close"


def _crypto_exit_state(row):
    long = row["direction"] == "long"
    proof = row["proof"]
    action = f"exit-{row['direction']}"
    full = CRYPTO_LONG_FULL_LABELS if long else CRYPTO_SHORT_FULL_LABELS
    trim = CRYPTO_LONG_TRIM_LABEL if long else CRYPTO_SHORT_TRIM_LABEL
    exit_temperatures = CRYPTO_LONG_EXIT_TEMPS if long else CRYPTO_SHORT_EXIT_TEMPS
    temp_exit = proof.get("temperature") in exit_temperatures
    if temp_exit or any(tag in proof["labels"] for tag in full):
        return {
            "state": "due",
            "action": action,
            "exit_kind": "full-close",
            **({"flat_exit": True} if temp_exit else {}),
        }
    if trim in proof["labels"] and not _trimmed_on_data_day(row):
        kind = (
            _take_profit_kind(row, row["origin"].get("step_size"))
            if row.get("recorded_policy") == CRYPTO_SMALL_CLOSE_POLICY else "trim-third"
        )
        if kind is None:
            return {"state": "pending"}
        return {"state": "due", "action": action, "exit_kind": kind}
    return {"state": "clear"}


def _stock_exit_state(row):
    proof = row["proof"]
    if proof.get("temperature") == "平":
        return {"state": "due", "exit_kind": "full-close", "flat_exit": True}
    if any(label in LABELS for label in proof["labels"]):
        return {"state": "due", "exit_kind": "full-close"}
    if CRYPTO_LONG_TRIM_LABEL in proof["labels"] and not _trimmed_on_data_day(row):
        if kind := _take_profit_kind(row, row["origin"].get("lot")):
            return {"state": "due", "exit_kind": kind}
        return {"state": "pending"}
    return {"state": "clear"}


def scheduled_policy(row):
    policy = row.get("recorded_policy")
    if (
        row.get("product") in {"crypto", "etf"}
        or policy in {CRYPTO_RECORDED_POLICY, CRYPTO_SMALL_CLOSE_POLICY}
        or row.get("exit_kind") == "trim-third"
    ):
        return None
    calendar_required = row["market"] in {"CN", "SH", "SZ"} or (
        row["market"] == "HK" and policy in {RECORDED_POLICY, STOCK_TRIM_POLICY}
    )
    if calendar_required and not row["proof"].get("calendar_sha256"):
        return None
    if policy in {RECORDED_POLICY, STOCK_TRIM_POLICY}:
        if (
            any(label in LABELS for label in row["proof"]["labels"])
            or row["proof"].get("temperature") == "平"
        ):
            return policy
        return None
    if "危险信号" in row["proof"]["labels"]:
        return "trend-v3-held-stock-danger/v1"
    if row.get("flat_exit") is True and row["proof"].get("temperature") == "平":
        return "trend-v3-held-stock-flat/v1"
        return None


def flat_candidates(observations, collection, complete, unverified):
    if not complete:
        return set()
    return {
        instrument
        for instrument, values in observations.items()
        if instrument not in unverified
        and len(values) == 1
        and (proof := values[0]) is not None
        and proof.get("temperature") == "平"
        and "危险信号" not in proof["labels"]
        and (
            proof.get("calendar_sha256")
            if instrument[1] in {"CN", "SH", "SZ"}
            else collection.get("target_evidence", {}).get(
                instrument[1], {}
            ).get("kind") == "equity"
        )
    }


def _verified_builtin_calendar(collection, market, report_date, cutoff):
    proof = collection.get("target_evidence", {}).get(market)
    if not isinstance(proof, dict) or not target(collection, market, day(report_date)):
        return False
    content = {key: value for key, value in proof.items()
               if key not in {"acquired_at", "observed_at"}}
    builtin = builtin_market_calendars(report_date, markets=(market,))[market]
    if content != builtin:
        return False
    if "acquired_at" not in proof:
        return True
    acquired_at = instant(proof["acquired_at"])
    return acquired_at is not None and acquired_at <= cutoff


def freeze_exits(root, directory, projection, revision, release, *, capture=None):
    path = directory / OBSERVATIONS
    has_readings = path.exists()
    if not has_readings and capture is None:
        return None
    cutoff = instant(projection["cutoff"])
    formal_capture = capture is not None
    capture = capture or {"revision": revision, "source_release": release}
    collection = projection.get("collection", {})
    calendar_ref = collection.get("held_market_calendar")
    target_evidence = collection.get("target_evidence", {})
    calendars = frozen_calendars(directory, projection, cutoff) if calendar_ref else {}
    observations = {}
    complete = False
    unverified = set()
    references = []
    if has_readings:
        try:
            document = read_json(path)
            if (
                document.get("report_date") != projection["date"]
                or document.get("revision") != capture["revision"]
                or document.get("source_release") != capture["source_release"]
                or instant(document.get("cutoff")) != cutoff
            ):
                raise ValueError("held exit capture identity does not match")
            observations, complete, unverified = _observations(
                directory, document, projection, cutoff, capture_temperature=True
            )
            references = document["records"]
        except (KeyError, OSError, TypeError, ValueError):
            observations = {}
    rows = stock_origins(root, cutoff)
    if not rows and not has_readings:
        return None
    for row in rows:
        crypto = row.get("product") == "crypto"
        inverse = hk_inverse_order(row)
        market = "CN" if row["market"] in {"SH", "SZ"} else row["market"]
        calendar = calendars.get(market)
        if crypto:
            if continuous_target(collection, "CRYPTO", day(projection["date"])) is None:
                row["reason"] = "exit_market_calendar_unverified"
        elif calendar_ref:
            if not calendar or calendar != target_evidence.get(market):
                row["reason"] = "exit_market_calendar_unverified"
        elif (
            formal_capture and market in {"CN", "HK"} and not inverse
            and not _verified_builtin_calendar(
                collection, market, projection["date"], cutoff,
            )
        ):
            row["reason"] = "exit_market_calendar_unverified"
        row.pop("right_side", None)
        key = (row["code"], row["market"], row.get("instrument_id"))
        values = observations.get(key, ())
        if (
            formal_capture and (crypto or (
                market in {"CN", "HK"} and row.get("product", "stock") == "stock"
            ))
            and "origin" in row and "reason" not in row
            and not values and key not in unverified and (not has_readings or complete)
        ):
            row["reason"] = "exit_reading_missing"
        if (
            len(values) == 1
            and values[0] is not None
            and key not in unverified
            and (not crypto or complete)
            and (not inverse or (complete and values[0].get("product") == "etf"))
            and "origin" in row
            and "reason" not in row
            and instant(values[0]["observed_at"]) >= instant(row["origin"]["opened_at"])
        ):
            row["proof"] = values[0]
            if crypto:
                row["recorded_policy"] = CRYPTO_SMALL_CLOSE_POLICY
                row.update(_crypto_exit_state(row))
                continue
            if not inverse and market in {"CN", "HK"}:
                row.update(recorded_policy=STOCK_TRIM_POLICY, **_stock_exit_state(row))
                continue
            row["recorded_policy"] = (
                HK_INVERSE_RECORDED_POLICY if inverse else RECORDED_POLICY
            )
            if values[0].get("temperature") == "平":
                row["flat_exit"] = True
            row["state"] = "due" if exit_reasons(row) else "clear"
    return {
        "schema": RECORDED_SCHEMA,
        "date": projection["date"],
        "revision": revision,
        "cutoff": projection["cutoff"],
        "release": release,
        "rows": rows,
        "records": references,
    }


def retained_exits(report, selection, info, directory, *, execution=None):
    """Validate frozen exits; an existing execution snapshot remains caller-owned."""
    document = selection.get("held_exits")
    if document is None:
        return []
    if (
        document["schema"] not in (SCHEMA, CAPTURED_SCHEMA, RECORDED_SCHEMA)
        or document["date"] != info["report_date"]
        or document["revision"] != info["revision"]
        or document["release"] != info["source"]["commit"]
        or instant(document["cutoff"]) != instant(info["cutoff"])
    ):
        raise ValueError("held exit evidence identity does not match")
    rows = document["rows"]
    recorded = document["schema"] == RECORDED_SCHEMA
    captured = document["schema"] in (CAPTURED_SCHEMA, RECORDED_SCHEMA)
    if captured:
        references = document["records"]
    else:
        proofs = {
            row["proof"]["source"]: row["proof"]["sha256"]
            for row in rows
            if row["state"] == "due"
        }
        references = [
            {"path": path, "sha256": digest} for path, digest in proofs.items()
        ]
    if not references:
        return [
            row | {"state": "pending"}
            if recorded and (
                row["state"] == "due" or row.get("product") == "crypto"
                or row.get("recorded_policy") == STOCK_TRIM_POLICY
            )
            else row
            for row in rows
        ]
    cutoff = instant(info["cutoff"])
    observed, complete, unverified = _observations(
        directory,
        {"schema": OBSERVATION_SCHEMA, "records": references},
        report,
        cutoff,
        capture_temperature=captured,
    )
    candidates = flat_candidates(
        observed, report.get("collection", {}), complete, unverified
    )
    result = []
    for row in rows:
        key = (row["code"], row["market"], row.get("instrument_id"))
        if row.get("product") == "crypto":
            if row["state"] != "pending":
                proof = row.get("proof")
                if (
                    not recorded
                    or not complete
                    or key in unverified
                    or row.get("recorded_policy") not in {
                        CRYPTO_RECORDED_POLICY, CRYPTO_SMALL_CLOSE_POLICY,
                    }
                    or not isinstance(proof, dict)
                    or observed.get(key) != [proof]
                    or not retained_right_side(
                        directory.parents[3],
                        row,
                        cutoff,
                        recorded=True,
                        execution=execution,
                    )
                    or instant(proof["observed_at"])
                    < instant(row["origin"]["opened_at"])
                ):
                    row = row | {"state": "pending"}
                else:
                    expected = _crypto_exit_state(row)
                    if any(
                        row.get(field) != expected.get(field)
                        for field in (
                            "state",
                            "action",
                            "exit_kind",
                            "flat_exit",
                        )
                    ):
                        row = row | {"state": "pending"}
            result.append(row)
            continue
        if row.get("product") == "etf":
            if row["state"] != "pending":
                proof = row.get("proof")
                if (
                    not recorded or not complete or key in unverified
                    or not hk_inverse_order(row)
                    or row.get("recorded_policy") != HK_INVERSE_RECORDED_POLICY
                    or not isinstance(proof, dict) or proof.get("product") != "etf"
                    or observed.get(key) != [proof]
                    or not retained_right_side(
                        directory.parents[3], row, cutoff,
                        recorded=True, execution=execution,
                    )
                    or instant(proof["observed_at"])
                    < instant(row["origin"]["opened_at"])
                    or bool(row.get("flat_exit")) != (proof.get("temperature") == "平")
                    or row["state"] != ("due" if exit_reasons(row) else "clear")
                ):
                    row = row | {"state": "pending"}
            result.append(row)
            continue
        readings = observed.get(key, ())
        if row.get("recorded_policy") == STOCK_TRIM_POLICY:
            if row["state"] != "pending" and (
                not recorded or key in unverified
                or row["market"] not in {"CN", "SH", "SZ", "HK"}
                or readings != [row.get("proof")]
                or not _usable_exit_proof(row.get("proof"))
                or not retained_right_side(
                    directory.parents[3], row, cutoff,
                    recorded=True, execution=execution,
                )
            ):
                row = row | {"state": "pending"}
            elif row["state"] != "pending":
                expected = _stock_exit_state(row)
                if any(row.get(field) != expected.get(field)
                       for field in ("state", "exit_kind", "flat_exit")):
                    row = row | {"state": "pending"}
            result.append(row)
            continue
        legacy_readings = [
            value | {"labels": [label for label in value["labels"] if label in LABELS]}
            if value is not None else None
            for value in readings
        ]
        if row["state"] == "due" and legacy_readings != [row["proof"]]:
            row = row | {"state": "pending"}
        elif recorded:
            if (
                row.get("recorded_policy") != RECORDED_POLICY
                or key in unverified
                or not retained_right_side(
                    directory.parents[3], row, cutoff, recorded=True,
                    execution=execution,
                )
            ):
                row = row | {"state": "pending"}
        elif row.get("flat_exit"):
            if (
                not captured or key not in candidates
                or not retained_right_side(
                    directory.parents[3], row, cutoff, execution=execution,
                )
            ):
                row = {key: value for key, value in row.items() if key != "flat_exit"}
                if not row["proof"]["labels"]:
                    row["state"] = "pending"
        result.append(row)
    return result


def matches_frozen_exit(row, line):
    if row.get("product") == "crypto":
        from .paper_risk import is_step_multiple

        position = quantity_decimal(row.get("quantity"))
        step = step_size_for(line)
        minimum = quantity_decimal(line.get("min_qty"))
        if (
            position is None
            or position <= 0
            or step is None
            or minimum is None
            or minimum <= 0
            or not is_step_multiple(position, step)
            or position
            != quantity_decimal(line.get("position_quantity", line["quantity"]))
            or line.get("product") != "crypto"
            or line.get("contract_type") != "PERPETUAL"
            or any(
                row.get(field) != line.get(field)
                for field in ("action", "exit_kind", "direction")
            )
        ):
            return False
        expected = _exit_order_quantity(position, step, row["exit_kind"])
        size_matches = (
            expected >= minimum
            and expected == quantity_decimal(line["quantity"])
            and not trim_below_minimum(row["exit_kind"], position, expected, minimum)
        )
    elif row.get("recorded_policy") == STOCK_TRIM_POLICY:
        position = quantity_decimal(row["quantity"])
        lot = row["origin"]["lot"]
        kind = row.get("exit_kind")
        if (
            line.get("product") != "stock" or line.get("direction") != "long"
            or line.get("action") != "exit-long" or line.get("order_type") != "MARKET"
            or kind not in {"full-close", "trim-third"} or line.get("exit_kind") != kind
            or position is None or not 0 < position == int(position)
            or type(lot) is not int or lot <= 0 or line.get("lot") != lot
            or quantity_decimal(line.get("position_quantity", line["quantity"]))
            != position
            or kind == "trim-third" and "position_quantity" not in line
        ):
            return False
        expected = _exit_order_quantity(position, Decimal(lot), kind)
        size_matches = 0 < expected == line["quantity"]
    else:
        if line.get("exit_kind") == "trim-third":
            return False
        size_matches = decimal(row["quantity"]) == line["quantity"]
        if row.get("product") == "etf":
            inverse = hk_inverse_order(row)
            if (
                inverse is None or hk_inverse_order(line) != inverse
                or line.get("action") != "exit-long"
                or line.get("order_type") != "MARKET"
            ):
                return False
    return (
        row["state"] == "due"
        and row["origin"] == line["origin"]
        and row["position"] == line["position_key"]
        and row["code"] == line["code"]
        and row["market"] == line["market"]
        and row["instrument_id"] == line["instrument_id"]
        and size_matches
        and row.get("flat_exit") == line.get("flat_exit")
        and row["proof"]["data_date"] == line["signal_date"]
        and "、".join(exit_reasons(row)) == line["signal"]
    )


def danger_authorization(plan, line, row, info, launch):
    """Identity of the policy decision, derived solely from frozen evidence."""
    if (
        row["state"] != "due"
        or line.get("exit_kind") == "trim-third"
        or line.get("action") != "exit-long"
        or line["direction"] != "long"
        or line["product"] != "stock"
        or line["order_type"] != "MARKET"
        or line["session_date"] != plan["date"]
        or not matches_frozen_exit(row, line)
        or line["account_identity"] != line["origin"]["account_identity"]
        or plan["account_scope"].get(line["account"]) != line["origin"]["account_scope"]
        or (policy := scheduled_policy(row)) is None
    ):
        return None
    return {
        "policy": policy,
        "report_date": plan["date"],
        "revision": plan["report_version"],
        "release": info["source"]["commit"],
        "reader": info["report_sha256"],
        "report_hash": plan["report_hash"],
        "launch": launch,
        "owner": plan["owner"],
        "session": plan["session"],
        "plan": plan["id"],
        "item": line["item"],
        "account_identity": line["account_identity"],
        "position": line["position_key"],
        "origin_attempt": line["origin"]["attempt"],
        "proof": row["proof"],
        "session_date": line["session_date"],
        "quantity": line["quantity"],
    }


def _usable_exit_proof(proof):
    return (
        isinstance(proof, dict) and isinstance(proof.get("labels"), list)
        and all(text(label) for label in proof["labels"])
    )


def _complete_due_exit(row):
    from .paper_facts import EQUITIES

    origin, proof = row.get("origin"), row.get("proof")
    position = quantity_decimal(row.get("quantity"))
    if not (
        isinstance(origin, dict)
        and all(text(origin.get(key)) for key in (
            "account", "account_identity", "attempt", "currency",
            "economic_instrument", "plan",
        ))
        and isinstance(origin.get("account_scope"), dict)
        and isinstance(origin.get("open_fills"), dict)
        and origin["attempt"] in origin["open_fills"]
        and all(
            isinstance(fill, dict) and text(fill.get("order"))
            and (quantity_decimal(fill.get("quantity")) or 0) > 0
            and (decimal(fill.get("notional")) or 0) > 0
            for fill in origin["open_fills"].values()
        )
        and (decimal(origin.get("average_entry")) or 0) > 0
        and _usable_exit_proof(proof) and day(proof.get("data_date")) is not None
        and position is not None and position > 0
        and identity(row.get("instrument_id")) is not None and text(row.get("market"))
    ):
        return False
    if row.get("product") == "crypto":
        return (
            (row.get("action"), row.get("direction"))
            in (("exit-long", "long"), ("exit-short", "short"))
            and row.get("exit_kind") in ("trim-third", "full-close")
            and (quantity_decimal(origin.get("step_size")) or 0) > 0
        )
    exchange, _, symbol = row["code"].partition(".")
    return (
        exchange in EQUITIES and text(symbol)
        and position == position.to_integral_value()
        and type(origin.get("lot")) is int and origin["lot"] > 0
    )


def normalize_exit_rows(rows, *, verified=True):
    if not isinstance(rows, (list, tuple)):
        return []
    return [
        row
        if (
            verified
            and row.get("state") in ("due", "pending", "clear")
            and text(row.get("position"))
            and (
                row.get("product") != "crypto"
                or row.get("direction") in ("long", "short")
            )
            and (row["state"] != "due" or _complete_due_exit(row))
        )
        else {
            "code": row["code"],
            "position": (
                row["position"] if isinstance(row.get("position"), str) else None
            ),
            "state": "pending",
            "reason": "exit_origin_or_order_unverified",
        }
        for row in rows
        if isinstance(row, dict) and isinstance(row.get("code"), str) and row["code"]
    ]


def public_exits(rows, *, include_position=False):
    return [
        {
            "code": row["code"],
            "state": row["state"],
            **({"position": row["position"]} if include_position else {}),
            "labels": (
                exit_reasons(row)
                if _usable_exit_proof(row.get("proof")) and (
                    row.get("product") != "crypto"
                    or row.get("direction") in ("long", "short")
                ) else []
            ),
            "quantity": (
                row.get("order_quantity") if (
                    row.get("product") == "crypto"
                    or row.get("exit_kind") == "trim-third"
                )
                else row.get("quantity")
            ) if row["state"] == "due" else None,
            **({"reason": row["reason"]} if "reason" in row else {}),
            **({
                "exit_kind": "trim-third",
                "position_quantity": quantity_value(position),
            } if row.get("recorded_policy") == STOCK_TRIM_POLICY
                 and row.get("exit_kind") == "trim-third"
                 and (position := quantity_decimal(row.get("quantity"))) is not None
                 else {}),
            **({
                "product": "crypto", "currency": "USDT", "direction": row["direction"],
                "position_quantity": row.get("quantity"),
                **{key: row[key] for key in ("action", "exit_kind") if key in row},
            } if row.get("product") == "crypto"
                 and row.get("direction") in ("long", "short") else {}),
        }
        for row in rows
        if row["state"] != "clear"
    ]


def exit_line(broker, row, report_day, now):
    return plan_exit_line(broker, row, report_day, now)[0]


def plan_exit_line(broker, row, report_day, now, *, report_version=None):
    if row.get("product") == "crypto":
        return _crypto_exit_line(
            broker, row, report_day, now, report_version=report_version
        )
    return _security_exit_line(broker, row, report_day, now), None


def _exit_order_quantity(position, step, kind):
    from .paper_risk import decimal_product, step_count

    if kind == "trim-third":
        return decimal_product(Decimal(step_count(position, step) // 3), step)
    return position


def trim_below_minimum(kind, position, quantity, minimum):
    from .paper_risk import decimal_difference

    return kind == "trim-third" and (
        quantity < minimum or decimal_difference(position, quantity) < minimum
    )


def _crypto_exit_line(broker, row, report_day, now, *, report_version=None):
    from .paper_entry import fingerprint
    from .paper_futu import BrokerUnavailable
    from .paper_risk import decimal_product, is_step_multiple

    try:
        origin, code = row["origin"], row["code"]
        action, direction, kind = row["action"], row["direction"], row["exit_kind"]
        if (
            (action, direction) not in (("exit-long", "long"), ("exit-short", "short"))
            or kind not in {"trim-third", "full-close"}
        ):
            return None, None
        opens = datetime.combine(day(report_day), time(), TAIPEI)
        closes = opens + timedelta(days=1)
        if now >= closes:
            return None, None
        account = broker.planning_account("CRYPTO", "crypto", "USDT", code, "1")
        if (
            account != origin["account"]
            or broker.account_scope().get(account) != origin["account_scope"]
        ):
            return None, None
        quote = broker.planning_quote(
            "quote", code=code, market="CRYPTO", product="crypto"
        )
        if (
            not isinstance(quote, dict)
            or quote.get("contract_type") != "PERPETUAL"
            or quote.get("status") != "TRADING"
            or quote.get("currency") != "USDT"
            or quote.get("quote_asset") != "USDT"
            or quote.get("code") != code
            or type(quote.get("leverage")) is not int
            or quote["leverage"] != 1
            or decimal(quote.get("multiplier")) != 1
        ):
            return None, None
        price, mark = (
            decimal(quote.get(key)) for key in ("reference_price", "mark_price")
        )
        step, minimum, maximum = (
            quantity_decimal(quote.get(key))
            for key in ("step_size", "min_qty", "max_qty")
        )
        min_notional = decimal(quote.get("min_notional"))
        position = quantity_decimal(row["quantity"])
        if (
            price is None
            or price <= 0
            or mark is None
            or mark <= 0
            or step is None
            or step <= 0
            or step != quantity_decimal(origin["step_size"])
            or minimum is None
            or minimum <= 0
            or maximum is None
            or maximum < 0
            or 0 < maximum < minimum
            or min_notional is None
            or min_notional < 0
            or position is None
            or position <= 0
            or not is_step_multiple(position, step)
        ):
            return None, None
        quantity = _exit_order_quantity(position, step, kind)
        if trim_below_minimum(kind, position, quantity, minimum):
            return None, TRIM_BELOW_MINIMUM
        if quantity < minimum or (maximum and quantity > maximum):
            return None, None
        signal_date = row["proof"]["data_date"]
        item = [action, row["position"], origin["attempt"], report_day]
        if kind == "trim-third":
            item.insert(1, "trim")
            item.append(signal_date)
        line = {
            "item": fingerprint(item)[:24],
            "code": code,
            "direction": direction,
            "action": action,
            "exit_kind": kind,
            "instrument_id": row["instrument_id"],
            "market": "CRYPTO",
            "product": "crypto",
            "contract_type": "PERPETUAL",
            "leverage": 1,
            "currency": "USDT",
            "order_type": "MARKET",
            "quantity": quantity_value(quantity),
            "position_quantity": quantity_value(position),
            "reference_price": str(price),
            "mark_price": str(mark),
            "notional": format(decimal_product(price, quantity), "f"),
            "signal": "、".join(exit_reasons(row)),
            "signal_date": signal_date,
            "multiplier": "1",
            "lot": quantity_value(step),
            "step_size": format_quantity(step),
            "min_qty": format_quantity(minimum),
            "max_qty": format_quantity(maximum),
            "min_notional": str(min_notional),
            "account": account,
            "account_identity": origin["account_identity"],
            "economic_instrument": origin["economic_instrument"],
            "opens_at": opens.isoformat(),
            "closes_at": closes.isoformat(),
            "session_date": report_day,
            "timezone": "Asia/Taipei",
            "origin": origin,
            "position_key": row["position"],
            **(
                {"report_version": report_version} if report_version is not None else {}
            ),
            **({"flat_exit": True} if row.get("flat_exit") else {}),
        }
        available, reason = broker.exit_inventory(line)
        if reason is None and quantity_decimal(available) == position:
            return line | {"sellable": quantity_value(available)}, None
    except (BrokerUnavailable, KeyError, OSError, TypeError, ValueError):
        return None, None
    return None, None


def _security_exit_line(broker, row, report_day, now):
    from zoneinfo import ZoneInfo

    from .paper_entry import fingerprint
    from .paper_facts import EQUITIES, FactsMissing, quotes, session_time
    from .paper_futu import BrokerUnavailable

    try:
        origin = row["origin"]
        exchange = row["code"].split(".")[0]
        if exchange not in EQUITIES:
            return None
        inverse = hk_inverse_order(row)
        if row.get("product") == "etf" and inverse is None:
            return None
        product = "etf" if inverse else "stock"
        account = broker.planning_account(
            exchange,
            product,
            origin["currency"],
            row["code"],
            "1",
        )
        if (
            account != origin["account"]
            or broker.account_scope().get(account) != origin["account_scope"]
        ):
            return None
        session, currency = session_time(
            broker,
            row["code"],
            exchange,
            day(report_day),
            day(row["proof"]["data_date"]),
            now,
            allow_late=True,
        )
        if currency != origin["currency"] or now >= instant(session["closes_at"]):
            return None
        price, lot, _ = quotes(
            broker,
            row["code"],
            exchange,
            product,
            "long",
            day(row["proof"]["data_date"]),
            ZoneInfo(session["timezone"]),
            now,
            bridge=True,
        )
        position = decimal(row["quantity"])
        if (
            position is None
            or not 0 < position == int(position)
            or lot != origin["lot"]
        ):
            return None
        kind = (
            row.get("exit_kind") if row.get("recorded_policy") == STOCK_TRIM_POLICY
            else None
        )
        quantity = _exit_order_quantity(position, Decimal(lot), kind)
        line = {
            "item": fingerprint(
                ["exit-long", row["position"], origin["attempt"], report_day]
            )[:24],
            "code": row["code"],
            "direction": "long",
            "action": "exit-long",
            "instrument_id": row["instrument_id"],
            "market": row["market"],
            "product": product,
            "currency": currency,
            "quantity": int(quantity),
            "reference_price": str(price),
            "notional": str(price * quantity),
            "order_type": "MARKET",
            "signal": "、".join(exit_reasons(row)),
            "signal_date": row["proof"]["data_date"],
            "multiplier": "1",
            "account": account,
            "account_identity": origin["account_identity"],
            "economic_instrument": origin["economic_instrument"],
            "opens_at": session["opens_at"],
            "closes_at": session["closes_at"],
            "session_date": session["session_date"],
            "timezone": session["timezone"],
            "lot": lot,
            "origin": origin,
            "position_key": row["position"],
            **({"flat_exit": True} if row.get("flat_exit") else {}),
            **({"exit_kind": kind} if kind else {}),
            **({"position_quantity": int(position)} if kind == "trim-third" else {}),
        }
        if inverse:
            line.update(inverse_factor=inverse.factor, group=origin["group"])
        available, _ = broker.exit_inventory(line)
        line["sellable"] = available
        if available == position:
            return line
        if (
            now < instant(session["opens_at"])
            and (
                scheduled_policy(row) is not None
                or (
                    row.get("recorded_policy") in {RECORDED_POLICY, STOCK_TRIM_POLICY}
                    and product == "stock"
                )
            )
        ):
            # Dispatch rechecks the full inventory before submitting an order.
            return line
        return None
    except (BrokerUnavailable, FactsMissing, KeyError, OSError, TypeError, ValueError):
        return None


def _has_trim(exits):
    return any(exit_["exit_kind"] == "trim-third" for exit_ in exits.values())


def _unresolved_crypto_attempt(attempt):
    return attempt["state"] in {"active", "unknown"} or (
        attempt["state"] in {"cancelled", "rejected"} and attempt["reconciled"] is None
    )


def _stored_opening_fill_chain(store, openings, origin):
    from .paper_entry import plan_identity_matches

    plans = {}
    for plan_id in {attempt["plan"] for attempt in openings}:
        raw = store.execute("SELECT body FROM plans WHERE id=?", (plan_id,)).fetchone()
        if raw is None:
            return False
        plan = strict_json(raw["body"])
        if not plan_identity_matches(plan, plan_id, plan["date"]):
            return False
        plans[plan_id] = plan
    fills = []
    for attempt in sorted(openings, key=lambda row: row["number"]):
        terms = next(
            (line for line in plans[attempt["plan"]]["lines"]
             if line["item"] == attempt["item"]),
            None,
        )
        if terms is None:
            return False
        fills.append((attempt, terms))
    first = fills[0][0]
    return (
        (first["token"], first["plan"]) == (origin["attempt"], origin["plan"])
        and _opening_fill_chain(fills, plans.get)
    )


def same_round_available(store, line, *, reservation=None):
    """Check the durable opening, quantity and other unresolved local orders."""
    from .paper_entry import fingerprint

    origin = line["origin"]
    position = store.execute(
        "SELECT body FROM positions WHERE identity=?",
        (line["position_key"],),
    ).fetchone()
    if not position:
        return False
    position = strict_json(position["body"])
    expected = line.get("position_quantity", line["quantity"])
    crypto = line.get("product") == "crypto"
    if crypto:
        expected = quantity_decimal(line["position_quantity"])
        if expected is None or expected <= 0:
            return False
        if line["direction"] == "short":
            expected = expected.copy_negate()
    if (
        decimal(position["quantity"]) != expected
        or not position.get("attribution_verified", True)
        or (
            (crypto or hk_inverse_order(line))
            and position.get("attribution_verified") is not True
        )
        or decimal(position["average_entry"]) != decimal(origin["average_entry"])
    ):
        return False
    fills = origin["open_fills"] | origin.get("prior_exits", {})
    openings = []
    for token, fill in fills.items():
        attempt = store.execute(
            "SELECT * FROM attempts WHERE token=? AND plan=?",
            (token, fill.get("plan", origin["plan"])),
        ).fetchone()
        if (
            not attempt
            or attempt["order_id"] != fill["order"]
            or attempt["state"] not in {"filled", "cancelled"}
            or quantity_decimal(attempt["filled"]) != quantity_decimal(fill["quantity"])
            or decimal(attempt["filled_notional"]) != decimal(fill["notional"])
            or position["flat_attempts"].get(token, 0)
            or (
                "reconciled" in fill
                and instant(attempt["reconciled"]) != instant(fill["reconciled"])
            )
        ):
            return False
        if token in origin["open_fills"]:
            openings.append(attempt)
    if any(attempt["plan"] != origin["plan"] for attempt in openings):
        try:
            if not _stored_opening_fill_chain(store, openings, origin):
                return False
        except (AttributeError, KeyError, TypeError, ValueError):
            return False
    for attempt in store.execute(
        """SELECT attempts.*, plans.body FROM attempts
           JOIN plans ON plans.id=attempts.plan
           WHERE token<>? AND (
               attempts.state IN ('active', 'unknown')
               OR (? AND (filled IS NOT NULL
                          OR (state IN ('cancelled', 'rejected')
                              AND reconciled IS NULL)))
           )""",
        (reservation or "", crypto or "exit_kind" in line),
    ):
        plan = strict_json(attempt["body"])
        (other,) = [item for item in plan["lines"] if item["item"] == attempt["item"]]
        execution = execution_line(store, plan, other, attempt)
        if execution is None:
            if (other["code"], other["market"]) == (line["code"], line["market"]):
                return False
            continue
        _, other = execution
        key = fingerprint(
            [
                other["account_identity"],
                other["code"],
                other["market"],
                other["product"],
                other["currency"],
                other["multiplier"],
            ]
        )
        if key != line["position_key"]:
            continue
        if (
            other["product"] == "stock"
            and other.get("exit_kind") == "trim-third"
            and attempt["state"] == "rejected"
            and quantity_decimal(attempt["filled"]) == 0
        ):
            continue
        if attempt["state"] in {"active", "unknown"} or (
            (crypto or other.get("exit_kind") == "trim-third")
            and _unresolved_crypto_attempt(attempt)
        ):
            return False
        if not crypto and not quantity_decimal(attempt["filled"]):
            continue
        token = attempt["token"]
        watermarked = quantity_decimal(position["flat_attempts"].get(token, 0))
        if token not in fills:
            filled = quantity_decimal(attempt["filled"])
            if filled is None or watermarked is None or filled > watermarked:
                return False
    return True


def verified_crypto_flat_at(
    store, line, token, filled, cutoff=None, *, earliest=None, history=None,
):
    """Return the first verified zero snapshot that accounts for the entire round."""
    if filled is None or filled <= 0 or filled != quantity_decimal(line["quantity"]):
        return None
    origin = line["origin"]
    fills = origin["open_fills"] | origin.get("prior_exits", {})
    confirmed = []
    if history is None:
        history = (
            (instant(position["as_of"]), strict_json(position["body"]))
            for position in store.execute(
                "SELECT as_of, body FROM position_history WHERE identity=?",
                (line["position_key"],),
            )
        )
    for at, body in history:
        flat = body.get("flat_attempts") if isinstance(body, dict) else None
        if not isinstance(flat, dict):
            continue
        if (
            at is not None
            and (cutoff is None or at <= cutoff)
            and (earliest is None or at >= earliest)
            and at == instant(body["as_of"])
            and all(
                body.get(field) == line[field]
                for field in ("code", "market", "product", "currency")
            )
            and body["quantity"] == "0"
            and body.get("attribution_verified") is True
            and quantity_decimal(flat.get(token)) == filled
            and all(
                quantity_decimal(flat.get(token)) == quantity_decimal(fill["quantity"])
                for token, fill in fills.items()
            )
        ):
            confirmed.append(at)
    return min(confirmed, default=None)


def placed_exit_codes(store, report_day):
    """Keep a symbol out of new entry plans for its exit session."""
    from .paper_risk import PortfolioUnknown

    rows = store.execute(
        """SELECT attempts.item, plans.body FROM attempts
           JOIN plans ON plans.id=attempts.plan
           WHERE plans.report_day=? AND attempts.state != 'skipped'""",
        (report_day,),
    )
    codes = set()
    for row in rows:
        plan = strict_json(row["body"])
        matching = [item for item in plan["lines"] if item["item"] == row["item"]]
        if len(matching) != 1:
            raise PortfolioUnknown("portfolio_exposure_unverified")
        (line,) = matching
        if line.get("action") in EXIT_ACTIONS:
            codes.add(line["code"])
    return codes
