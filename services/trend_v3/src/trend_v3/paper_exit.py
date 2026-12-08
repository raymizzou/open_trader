"""Freeze verified stock-long signals independently of opening candidates."""

import os
import re
import stat
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path

from .paper_authority import HEX_DIGEST, HEX_SHA, private_bytes, read_json, strict_json
from .paper_calendar import frozen_calendars
from .paper_evidence import (
    SIGNALS,
    TAIPEI,
    bridge_projection,
    day,
    decimal,
    identity,
    instant,
    native_signal,
    observation_signal,
    paper_report_projection,
    quantity_decimal,
    target,
)
from .paper_public import FLAT_REASON

OBSERVATIONS = "held-exit-observations.json"
OBSERVATION_SCHEMA = "trend-v3-held-exit-observations/v1"
SCHEMA = "trend-v3-held-exits/v1"
CAPTURED_SCHEMA = "trend-v3-held-exits/v2"
RECORDED_SCHEMA = "trend-v3-held-exits/v3"
RECORDED_POLICY = "trend-v3-held-stock-recorded/v1"
RECORDED_FLAT_REASON = "当期个股温度为平"
LABELS = ("右侧结束", "危险信号")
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
            key = (code, market, owner)
            image, digest_image = frame_reference(row)
            if sha256(private_bytes(directory / image)).hexdigest() != digest_image:
                raise ValueError("held exit frame digest mismatch")
            calendar_market = "CN" if market in {"SH", "SZ"} else market
            expected = target(collection, calendar_market, day(projection["date"]))
            calendar = calendars.get(calendar_market)
            timestamp = instant(row["observed_at"])
            updated = instant(row.get("updated_at", row["observed_at"]))
            actual = day(row["data_date"])
            labels = row["labels"]
            if (
                row["instrument_type"] != "stock"
                or row["surface"] not in {"official-detail", "official-market-row"}
                or not isinstance(labels, list)
                or not all(isinstance(tag, str) for tag in labels)
            ):
                raise ValueError("held exit observation is unverified")
            temperature = row.get("temperature")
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
                    timestamp.astimezone(TAIPEI).date() == day(projection["date"])
                    or (
                        window_start is not None
                        and window_start <= timestamp
                        and calendar is not None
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
                    "labels": [tag for tag in LABELS if tag in labels],
                    "source": path,
                    "sha256": digest,
                    "frame": image,
                    "frame_sha256": digest_image,
                    **(
                        {"temperature": temperature}
                        if capture_temperature and temperature in TEMPERATURES
                        else {}
                    ),
                    **(
                        {"calendar_sha256": calendar_ref["sha256"]}
                        if calendar_ref else {}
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


def stock_origins(root, cutoff, *, flat_candidates=()):
    """Recover only single attributed economic origins from official execution."""
    from .kelly_paper_source import (
        authorized_attempt,
        frozen_report,
        has_position_history,
        read_execution,
        report_execution,
    )
    from .kelly_report import _open_positions, _opening_label, _position_attempts

    evidence = root / "reports/_evidence"
    database = evidence / ".paper-entry/state.sqlite3"
    if not database.exists():
        return []
    results = []
    with read_execution(database) as (db, schema):
        if not has_position_history(schema):
            return []
        positions = _open_positions(db, cutoff, include_unvalued=True)
        for key, attempts in _position_attempts(db, positions, cutoff).items():
            position_at, position = positions[key]
            quantity = decimal(position["quantity"])
            if position["product"] != "stock" or quantity is None or quantity <= 0:
                continue
            row = {
                "position": key,
                "code": position["code"],
                "market": position["market"],
                "quantity": str(quantity),
                "state": "pending",
            }
            results.append(row)
            plans = {plan["id"]: plan for _, plan in attempts}
            if len(plans) != 1:
                continue
            (plan,) = plans.values()
            try:
                date, revision = plan["date"], plan["report_version"]
                info = read_json(
                    evidence / date / revision / "report-verification.json"
                )
                release = info["source"]["commit"]
                report = frozen_report(root, date, revision, release)
                snapshot = report_execution(db, schema, report)
                verified = sorted(
                    (authorized_attempt(token, snapshot) for token, _ in attempts),
                    key=lambda item: item[0]["number"],
                )
                opening, line, scope, _ = verified[0]
                open_fills = {}
                opening_times = []
                total_cost = decimal(0)
                for attempt, terms, account_scope, earliest in verified:
                    observed = instant(attempt["reconciled"])
                    notional = decimal(attempt["filled_notional"])
                    if (
                        terms != line
                        or account_scope != scope
                        or line["direction"] != "long"
                        or line.get("action") == "exit-long"
                        or decimal(line["multiplier"]) != 1
                        or attempt["state"] not in {"filled", "cancelled"}
                        or type(attempt["filled"]) is not int
                        or attempt["filled"] <= 0
                        or observed is None
                        or not earliest <= observed <= position_at
                        or notional is None
                        or notional <= 0
                    ):
                        raise ValueError("opening fill attribution is unverified")
                    open_fills[attempt["token"]] = {
                        "order": attempt["order_id"],
                        "quantity": attempt["filled"],
                        "notional": str(notional),
                    }
                    opening_times.append(observed)
                    total_cost += notional
                if (
                    sum(fill["quantity"] for fill in open_fills.values()) != quantity
                    or decimal(position["average_entry"]) != total_cost / quantity
                ):
                    continue
                group, _, _ = _opening_label(report, line, evidence)
                discipline = discipline_for_release(release)
                if not original_signal_consistent(report, line, evidence):
                    continue
            except (KeyError, OSError, TypeError, ValueError):
                continue
            row.update(
                instrument_id=line["instrument_id"],
                origin={
                    "plan": plan["id"],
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
        signal = native_signal(
            selection, asset, group_row, day(line["signal_date"]),
            projection["collection"]["evidence"].get(path + "/trend"),
        )
        if signal is None:
            return False
        observation = direct_selection(selection, asset, group_row)
        RawEvidence(evidence, selection).signal(observation)
        return observation_signal(
            "long", observation["previous"], observation["current"],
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
        first, line, scope, _ = authorized_attempt(origin["attempt"], snapshot)
        if (
            (first["plan"], first["order_id"]) != (origin["plan"], origin["order"])
            or (line["code"], line["market"], line["instrument_id"])
            != (row["code"], row["market"], row["instrument_id"])
            or line["direction"] != "long"
            or line["product"] != "stock"
            or line.get("action") == "exit-long"
            or line["account"] != origin["account"]
            or scope != origin["account_scope"]
            or scope["identity"] != origin["account_identity"]
            or scope["category"] != "securities"
        ):
            return False
        fills = origin["open_fills"]
        if origin["attempt"] not in fills:
            return False
        for token, fill in fills.items():
            attempt, terms, account, earliest = authorized_attempt(token, snapshot)
            settled = instant(attempt["reconciled"])
            if (
                attempt["plan"] != origin["plan"]
                or terms != line or account != scope
                or attempt["state"] not in {"filled", "cancelled"}
                or settled is None or not earliest <= settled <= cutoff
                or (attempt["order_id"], attempt["filled"],
                    decimal(attempt["filled_notional"]))
                != (fill["order"], fill["quantity"], decimal(fill["notional"]))
            ):
                return False
        group, _, _ = _opening_label(report, line, evidence)
        return group == origin["group"] and (
            original_signal_consistent(report, line, evidence)
            if recorded
            else right_side_opening(report, line, group, evidence)
        )
    except (KeyError, IndexError, OSError, TypeError, ValueError):
                return False


def exit_reasons(row):
    labels = row["proof"]["labels"]
    if row.get("flat_exit"):
        return [
            *labels,
            RECORDED_FLAT_REASON if row.get("recorded_policy") else FLAT_REASON,
        ]
    return labels


def scheduled_policy(row):
    if row["market"] in {"CN", "SH", "SZ"} and not row["proof"].get("calendar_sha256"):
        return None
    if row.get("recorded_policy") == RECORDED_POLICY:
        if (
            any(label in LABELS for label in row["proof"]["labels"])
            or row["proof"].get("temperature") == "平"
        ):
            return RECORDED_POLICY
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


def freeze_exits(root, directory, projection, revision, release, *, capture=None):
    path = directory / OBSERVATIONS
    if not path.exists() and capture is None:
        return None
    cutoff = instant(projection["cutoff"])
    formal_capture = capture is not None
    capture = capture or {"revision": revision, "source_release": release}
    collection = projection.get("collection", {})
    calendar_ref = collection.get("held_market_calendar")
    target_evidence = collection.get("target_evidence", {})
    calendars = frozen_calendars(directory, projection, cutoff) if calendar_ref else {}
    observations = {}
    references = []
    if path.exists():
        try:
            document = read_json(path)
            if (
                document.get("report_date") != projection["date"]
                or document.get("revision") != capture["revision"]
                or document.get("source_release") != capture["source_release"]
                or instant(document.get("cutoff")) != cutoff
            ):
                raise ValueError("held exit capture identity does not match")
            observations, _, _ = _observations(
                directory, document, projection, cutoff, capture_temperature=True
            )
            references = document["records"]
        except (KeyError, OSError, TypeError, ValueError):
            observations = {}
    rows = stock_origins(root, cutoff)
    if not rows and not path.exists():
        return None
    for row in rows:
        market = "CN" if row["market"] in {"SH", "SZ"} else row["market"]
        calendar = calendars.get(market)
        if (calendar_ref or (formal_capture and market == "CN")) and (
            not calendar or calendar != target_evidence.get(market)
        ):
            row["reason"] = "exit_market_calendar_unverified"
        row.pop("right_side", None)
        key = (row["code"], row["market"], row.get("instrument_id"))
        values = observations.get(key, ())
        if (
            len(values) == 1
            and values[0] is not None
            and "origin" in row
            and "reason" not in row
            and instant(values[0]["observed_at"]) >= instant(row["origin"]["opened_at"])
        ):
            row["proof"] = values[0]
            row["recorded_policy"] = RECORDED_POLICY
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
    proofs = {
        row["proof"]["source"]: row["proof"]["sha256"]
        for row in rows
        if row["state"] == "due"
    }
    references = (
        document["records"] if captured
        else [{"path": path, "sha256": digest} for path, digest in proofs.items()]
    )
    if not references:
        return [
            row | {"state": "pending"} if recorded and row["state"] == "due" else row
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
        if row["state"] == "due" and observed.get(key) != [row["proof"]]:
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
    return (
        row["state"] == "due"
        and row["origin"] == line["origin"]
        and row["position"] == line["position_key"]
        and row["code"] == line["code"]
        and row["market"] == line["market"]
        and row["instrument_id"] == line["instrument_id"]
        and decimal(row["quantity"]) == line["quantity"]
        and row.get("flat_exit") == line.get("flat_exit")
        and row["proof"]["data_date"] == line["signal_date"]
        and "、".join(exit_reasons(row)) == line["signal"]
    )


def danger_authorization(plan, line, row, info, launch):
    """Identity of the policy decision, derived solely from frozen evidence."""
    if (
        row["state"] != "due"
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


def public_exits(rows, *, include_position=False):
    return [
        {
            "code": row["code"],
            "state": row["state"],
            **({"position": row["position"]} if include_position else {}),
            "labels": exit_reasons(row) if "proof" in row else [],
            "quantity": row.get("quantity") if row["state"] == "due" else None,
            **({"reason": row["reason"]} if "reason" in row else {}),
        }
        for row in rows
        if row["state"] != "clear"
    ]


def exit_line(broker, row, report_day, now):
    from zoneinfo import ZoneInfo

    from .paper_entry import fingerprint
    from .paper_facts import EQUITIES, FactsMissing, quotes, session_time
    from .paper_futu import BrokerUnavailable

    origin = row["origin"]
    exchange = row["code"].split(".")[0]
    if exchange not in EQUITIES:
        return None
    try:
        account = broker.planning_account(
            exchange,
            "stock",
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
            "stock",
            "long",
            day(row["proof"]["data_date"]),
            ZoneInfo(session["timezone"]),
            now,
            bridge=True,
        )
        quantity = decimal(row["quantity"])
        if (
            quantity is None
            or not 0 < quantity == int(quantity)
            or lot != origin["lot"]
        ):
            return None
        line = {
            "item": fingerprint(
                ["exit-long", row["position"], origin["attempt"], report_day]
            )[:24],
            "code": row["code"],
            "direction": "long",
            "action": "exit-long",
            "instrument_id": row["instrument_id"],
            "market": row["market"],
            "product": "stock",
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
        }
        available, _ = broker.exit_inventory(line)
        line["sellable"] = available
        if available == quantity:
            return line
        if (
            now < instant(session["opens_at"])
            and scheduled_policy(row) is not None
        ):
            # Broker sellable quantity may not be available in the premarket.
            # The scheduled policy rechecks the full current inventory at dispatch.
            return line
        return None
    except (BrokerUnavailable, FactsMissing, KeyError, OSError, TypeError, ValueError):
        return None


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
    if (
        decimal(position["quantity"]) != line["quantity"]
        or not position.get("attribution_verified", True)
        or decimal(position["average_entry"]) != decimal(origin["average_entry"])
    ):
        return False
    for token, fill in origin["open_fills"].items():
        opening = store.execute(
            "SELECT * FROM attempts WHERE token=? AND plan=?",
            (token, origin["plan"]),
        ).fetchone()
        if (
            not opening
            or opening["order_id"] != fill["order"]
            or opening["state"] not in {"filled", "cancelled"}
            or quantity_decimal(opening["filled"]) != quantity_decimal(fill["quantity"])
            or decimal(opening["filled_notional"]) != decimal(fill["notional"])
            or position["flat_attempts"].get(token, 0)
        ):
            return False
    for attempt in store.execute(
        """SELECT attempts.*, plans.body FROM attempts
           JOIN plans ON plans.id=attempts.plan
           WHERE attempts.state IN ('active', 'unknown') AND token<>?""",
        (reservation or "",),
    ):
        plan = strict_json(attempt["body"])
        (other,) = [item for item in plan["lines"] if item["item"] == attempt["item"]]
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
        if key == line["position_key"]:
            return False
    return True


def placed_exit_codes(store, report_day):
    """Keep a symbol out of new entry plans for its exit session."""
    rows = store.execute(
        """SELECT attempts.item, plans.body FROM attempts
           JOIN plans ON plans.id=attempts.plan
           WHERE plans.report_day=? AND attempts.state != 'skipped'""",
        (report_day,),
    )
    codes = set()
    for row in rows:
        plan = strict_json(row["body"])
        (line,) = [item for item in plan["lines"] if item["item"] == row["item"]]
        if line.get("action") == "exit-long":
            codes.add(line["code"])
    return codes
