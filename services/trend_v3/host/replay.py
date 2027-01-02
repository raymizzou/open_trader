"""Replay frozen Trend V3 evidence on an isolated macOS host."""

import argparse
import hashlib
import html as markup
import json
import os
import re
import runpy
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import zlib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, redirect_stdout
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from difflib import unified_diff
from functools import cache
from io import StringIO
from itertools import groupby
from pathlib import Path
from tempfile import mkdtemp
from threading import Event
from time import monotonic
from zoneinfo import ZoneInfo

TAIPEI = timezone(timedelta(hours=8))
MINUTE = timedelta(minutes=1)
CONFIG = Path(".config/trend-animals")
DATA = Path(".local/share/trend-animals")
ROOT = Path(".local/share/trend-replay")
PYTHON = "/opt/homebrew/opt/python@3.12/libexec/bin/python3"
RELEASES = ("skill-releases", "private-entry-releases")
LEDGER = Path(".paper-entry/state.sqlite3")
CHECKS = {"completed", "completed_has", "seats", "openable", "candidates",
          "text_has", "not_openable", "watch_only"}
HELD_CHECKPOINTS = (
    ("2026-12-24", "opened"), ("2026-12-25", "clear"),
    *(("2026-12-26", checkpoint) for checkpoint in (
        "pending", "new-edition", "close-card", "closed", "settled", "no-replay",
    )),
)

STOCK_CLOSE_CARD_AT = "2026-12-25T08:05:00+08:00"
STOCK_CHECKPOINTS = (
    ("2026-12-24", "opened"), ("2026-12-24", "clear"),
    *(("2026-12-25", checkpoint) for checkpoint in (
        "pending", "close-card", "approved-preopen", "reissued-card",
        "reapproved-preopen", "opened-session", "intraday", "settled", "no-replay",
    )),
)
HK_STOCK_CHECKPOINTS = (
    ("2026-12-31", "mixed-opened"), ("2027-01-04", "cn-only-card"),
    *(("2027-01-05", checkpoint) for checkpoint in (
        "hk-evening-card", "hk-preopen-once", "hk-flat-one-kelly-round",
    )),
    ("2027-01-06", "cn-evening-card"), ("2027-01-06", "cn-evening-card-settled"),
)
STOCK_TRIM_CHECKPOINTS = (
    ("2026-12-31", "trim-fixture-opened"),
    ("2027-01-02", "stock-trims-filled"),
    ("2027-01-03", "same-data-day"),
    ("2027-01-05", "second-trim-and-small-remainder-flat"),
    ("2027-01-06", "stock-flat-one-kelly-round"),
)


def window(day):
    end = datetime.combine(date.fromisoformat(day), datetime.min.time(), TAIPEI)
    end += timedelta(hours=16)
    return end - timedelta(days=1), end


def schedule(day, observations):
    start, end = window(day)
    rounds = set()
    for at in observations:
        at = at.astimezone(TAIPEI)
        cutoff = at.replace(minute=at.minute - at.minute % 2, second=0, microsecond=0)
        if start <= at < end:
            rounds.add(cutoff + 2 * MINUTE)
    checkpoints = rounds | {at + 44 * MINUTE for at in rounds}
    return {at: at + MINUTE for at in sorted(checkpoints) if at < end}


def reader_view(html, parse):
    document = parse(html).root
    seats = {"short": [], "long": []}
    openable, visible = {}, []
    for panel in document.all("section"):
        direction = panel.attrs.get("id")
        if direction not in seats:
            continue
        for group in panel.all("details", "class-row"):
            name, = group.all(cls="class-name")
            label = name.text().strip()
            seats[direction].append(label)
            visible.extend(title.text().split()[0]
                           for title in group.all("h4", "reader-name"))
            for opening in group.all(cls="entry-positive"):
                cards = openable.setdefault(label, [])
                for title in opening.all("h4", "reader-name"):
                    own = "".join(part for part in title.children if type(part) is str)
                    cards.append(own.split()[0])
    html = re.sub(r"(?is)<(style|script)\b.*?</\1>|<!--.*?-->", "", html)
    text = re.sub(r"(日报 \d{4}-\d{2}-\d{2} )v\d+\b", r"\1v*", html)
    text = re.sub(r"(?<!行情)截至 \d{4}-\d{2}-\d{2}T[\d:.+-]+Z?", "截至 *", text)
    return {"seats": seats, "openable": openable, "visible": visible,
            "text": [" ".join(markup.unescape(part).split())
                     for part in re.split(r"<[^>]+>", text) if part.strip()]}


def match_submission(kind, record, originals):
    if kind == "held_observations":
        from trend_v3.paper_evidence import instant

        fields = ("market", "instrument_type", "instrument_id", "platform_id", "code",
                  "data_date", "temperature", "temperature_unreadable", "strength",
                  "source", "frame_sha256")
        return next((
            source for source in originals
            if isinstance(source.get("observations"), list)
            for row in source["observations"] if isinstance(row, dict)
            and all(row.get(key) == record.get(key) for key in fields)
            and all(instant(row.get(key)) == instant(record.get(key))
                    for key in ("observed_at", "updated_at"))
        ), None)
    field = "rows" if kind == "board_observations" else "members"
    observed = datetime.fromisoformat(record["observed_at"])
    candidates = (
        (sum(record[key] == source[key] for key in record.keys() & source.keys()),
         index, source)
        for index, source in enumerate(originals)
        if field in source and datetime.fromisoformat(source["observed_at"]) == observed
        and all(source.get(key) == record.get(key) for key in ("group", "source"))
    )
    return max(candidates, default=(0, 0, None))[2]


def capture_options(kind, record):
    calendar = kind == "board_observations" and record.get("target_evidence")
    return ["--builtin-calendars"] if calendar else []


def plan_candidates(plan):
    candidates = {row["instrument_id"] for row in plan.get("lines", [])}
    blocked = set()
    for row in plan.get("skipped", []) + (plan.get("observations") or []):
        code, reason = row.get("instrument_id") or row.get("code"), row.get("reason")
        if code and reason:
            blocked.add((code, reason))
    return sorted(candidates), [list(row) for row in sorted(blocked)]


def rejected(points):
    return Counter(
        (row["group"], row["status"], row.get("completed", False))
        for point in points for row in point["submissions"] if not row["accepted"]
    )


def compare(left, right, *, complete=True):
    def differences(pair):
        old, new = pair
        if old is None or new is None:
            return []
        summary = [f"{k}: {old.get(k)!r} -> {new.get(k)!r}"
                   for k in ("completed", "candidates", "blocked")
                   if old.get(k) != new.get(k)]
        text = unified_diff(old["text"], new["text"], "base", "head", lineterm="")
        return [*summary, *text]

    lines = []
    base_points = {row["at"]: row for row in left}
    head_points = {row["at"]: row for row in right}
    times = sorted(base_points.keys() | head_points.keys())
    aligned = ((base_points.get(at), head_points.get(at)) for at in times)
    for changes, runs in groupby(aligned, differences):
        if changes:
            times = [old["at"] for old, _ in runs]
            lines.extend([" — ".join(dict.fromkeys((times[0], times[-1]))), *changes])
    base, head = rejected(left), rejected(right)
    if base == head:
        title = f"Rejected submissions in both: {dict(base)}"
        if complete and not lines:
            lines.append("No differences")
        return [title, *lines]
    counts = {row: [base[row], head[row]] for row in sorted(base.keys() | head.keys())}
    return [*lines, f"Rejected submissions (base/head): {counts}"]


def incomplete(points, *, expected=(), other=None, returncode=0):
    errors = [f"Replay process exited {returncode}"] if returncode else []
    seen, published = set(), False
    for point in points:
        at, status, plan = point["at"], point["publish"], point["plan"]
        errors.extend(f"{at}: {error}" for error in point.get("errors", []))
        if at in seen:
            errors.append(f"{at}: duplicate checkpoint")
        seen.add(at)
        if status not in ("published", "unchanged", "unchanged_facts") and not (
            status == "no_capture" and not published
        ):
            errors.append(f"{at}: publication {status}")
        if plan.get("error"):
            errors.append(f"{at}: {plan['error']}")
        elif plan.get("wave_ready") and plan.get("display_synced") is not True:
            errors.append(f"{at}: display_synced is not true")
        published |= bool(point["text"])
    if not published:
        errors.append("No daily report")
    if not any(row["accepted"] for point in points for row in point["submissions"]):
        errors.append("No collection submissions accepted")
    if missing := sorted(set(expected) - seen):
        errors.append(f"Missing checkpoints: {missing}")
    if other is not None and [r["at"] for r in points] != [r["at"] for r in other]:
        errors.append("Checkpoint tables differ")
    return errors


def read_checkpoints(rows):
    points = [row for row in rows if "at" in row]
    errors = []
    schedule = rows[0].get("schedule") if rows else None
    if not isinstance(schedule, list) or any(
        not isinstance(at, str) for at in schedule
    ):
        errors.append("Missing or invalid checkpoint schedule")
    elif (actual := [row["at"] for row in points]) != schedule:
        missing = sorted(set(schedule) - set(actual))
        unexpected = sorted(set(actual) - set(schedule))
        errors.append(
            f"Checkpoints differ from schedule: missing {missing}, extra {unexpected}"
        )
    if not rows or rows[-1].get("complete") is not True:
        errors.append("Missing completion marker")
    return points, errors


def capture_gaps(day, points):
    if not points:
        return "Hours without records: unknown; Frames with substituted time: unknown"
    start, _ = window(day)
    hours = [(start + timedelta(hours=n)).strftime("%dT%H") for n in range(24)]
    recorded = set(points[0]["record_hours"])
    missing = [list(span) for seen, span in groupby(hours, recorded.__contains__)
               if not seen]
    ranges = [span[0] if len(span) == 1 else f"{span[0]}-{span[-1]}"
              for span in missing]
    count = sum(point.get("frame_time_replacements", 0) for point in points)
    return f"Hours without records: {', '.join(ranges) or 'none'}; " + (
        f"Frames with substituted time: {count}"
    )


def exit_code(failures, errors):
    return 2 if errors else int(bool(failures))


def load_cases(value):
    cases = value["cases"]
    if not cases:
        raise ValueError("No replay cases")
    case_fields = {"id", "title", "issue", "day", "checks", "trade", "fixture_only"}
    for case in cases:
        if (
            case.keys() - case_fields or not case["checks"]
            or not isinstance(case.get("fixture_only", False), bool)
        ):
            raise ValueError(f"Invalid case: {case!r}")
        for check in case["checks"]:
            fields = check.keys() - {"at"}
            if not fields or fields - CHECKS:
                raise ValueError(f"Invalid checkpoint: {check!r}")
        if "trade" in case:
            trade = case["trade"]
            required = {"at", "codes", "quantity"}
            deny = trade.get("deny", [])
            observe_only = trade.get("observe_only", [])
            if (
                not required <= trade.keys() <= required | {
                    "deny", "pending_exit_codes", "market", "fraction",
                    "short", "manual_exits", "click_price", "retry_price", "offline",
                    "observe_only", "first_wave", "evening_cards",
                }
                or trade.get("market", "CN") not in ("CN", "US", "HK", "mixed")
                or ({"retry_price", "offline", "click_price", "short", "manual_exits"}
                    & trade.keys() and not case.get("fixture_only"))
                or not isinstance(deny, list)
                or any(not isinstance(code, str) or code not in trade["codes"]
                       for code in deny)
                or not isinstance(observe_only, list)
                or any(not isinstance(code, str) or code not in trade["codes"]
                       or code in deny for code in observe_only)
            ):
                raise ValueError(f"Invalid trade: {trade!r}")
            if "first_wave" in trade:
                first = trade["first_wave"]
                if (not case.get("fixture_only") or not trade.get("offline")
                        or not isinstance(first, dict) or first.keys() != {"at", "codes"}
                        or not isinstance(first["codes"], list) or not first["codes"]
                        or not set(first["codes"]) < set(trade["codes"])
                        or datetime.fromisoformat(first["at"])
                        >= datetime.fromisoformat(trade["at"])):
                    raise ValueError(f"Invalid first trade wave: {first!r}")
            if "evening_cards" in trade:
                evenings = trade["evening_cards"]
                if (
                    not case.get("fixture_only") or len(trade["codes"]) != 1
                    or trade.keys() - required - {"evening_cards", "fraction", "market"}
                    or not isinstance(evenings, list) or len(evenings) != 3
                    or any(not isinstance(stamp, str) for stamp in evenings)
                    or len(set(evenings)) != 3
                ):
                    raise ValueError(f"Invalid evening trade: {trade!r}")
                stamps = [datetime.fromisoformat(stamp).astimezone(TAIPEI)
                          for stamp in evenings]
                report_day = date.fromisoformat(case["day"])
                if (stamps != sorted(stamps)
                        or any(stamp.date() != report_day - timedelta(days=1)
                               for stamp in stamps)
                        or datetime.fromisoformat(trade["at"]).astimezone(TAIPEI).date()
                        != report_day):
                    raise ValueError(f"Invalid evening trade timing: {trade!r}")
        start, end = window(case["day"])
        times = map(datetime.fromisoformat, case_times([case]))
        if any(not start <= at < end for at in times):
            raise ValueError(f"Checkpoint outside report day: {case['id']}")
    return cases


def case_times(cases):
    times = {check["at"] for case in cases for check in case["checks"]}
    for case in cases:
        if trade := case.get("trade"):
            times.add(trade["at"])
            times.update(trade.get("evening_cards", ()))
            if first := trade.get("first_wave"):
                times.add(first["at"])
    return times


def check_case(case, points):
    failures, by_time = [], {}
    for point in points:
        point_at = point["at"]
        by_time[datetime.fromisoformat(point_at)] = point
        for row in point["submissions"]:
            if row["status"] == "complete" and not row.get("completed"):
                at = row.get("at", point_at)
                failures.append(
                    f"{case['id']} {at} {row['group']}: complete receipt for an "
                    f"incomplete class, gaps={row.get('gaps', [])!r}"
                )
    for check in case["checks"]:
        at = check["at"]
        if not (point := by_time.get(datetime.fromisoformat(at))):
            continue  # Completeness reports absent checkpoints with exit code 2.
        for key, want in check.items():
            if key == "at":
                continue
            got = point.get(key)
            if key == "completed_has":
                got = point["completed"]
                matches = set(want) <= set(got)
            elif key == "text_has":
                got = sorted(set(want) & set(point["text"]))
                matches = set(want) == set(got)
            elif key == "not_openable":
                got = sorted(set(want) & {
                    code for codes in point["openable"].values() for code in codes
                })
                matches = not got
            elif key == "watch_only":
                visible = set(point.get("visible", ()))
                positive = {code for codes in point["openable"].values() for code in codes}
                buttons = set(point.get("approve_buttons", ()))
                got = sorted(code for code in want if code in visible
                             and code not in positive and broker_code(code) not in buttons)
                matches = "approve_buttons" in point and got == sorted(want)
            elif key == "openable":
                got = {group: (got or {}).get(group) for group in want}
                matches = all(value is not None and sorted(value) == sorted(want[group])
                              for group, value in got.items())
            elif key == "seats":
                matches = got == want
            else:
                matches = got is not None and sorted(got) == sorted(want)
            if not matches:
                failures.append(f"{case['id']} {at} {key}: want {want!r}, got {got!r}")
    return failures


def broker_code(code):
    if re.fullmatch(r"(?:(?:SH|SZ)\.\d{6}|HK\.\d{5}|US\.[A-Z]{1,5})", code):
        return code
    if re.fullmatch(r"[A-Z]{1,5}", code):
        return f"US.{code}"
    if match := re.fullmatch(r"(\d{4,5})\.HK", code):
        return f"HK.{match[1].zfill(5)}"
    match = re.fullmatch(r"(\d{6})\.(SH|SZ)", code)
    if match is None:
        raise ValueError(f"Expected an A-share case code, got {code!r}")
    ticker, market = match.groups()
    return f"{market}.{ticker}"


def check_trade(trade, observed):
    if "evening_cards" in trade:
        stages = observed.get("evening_cards", [])
        revisions = [revision for _, revision, _ in stages]
        code, quantity = broker_code(trade["codes"][0]), trade["quantity"]
        checks = {
            "three revisions on one original card": (
                True, len(stages) == 3 and len({message for message, _, _ in stages}) == 1
                and all(message and plan for message, _, plan in stages)
                and len({plan for _, _, plan in stages}) == 3
                and all(re.fullmatch(r"v\d+", revision) for revision in revisions)
                and sorted({int(revision[1:]) for revision in revisions})
                == [int(revision[1:]) for revision in revisions],
            ),
            "orders before click": (0, observed.get("orders_before_click")),
            "evening order": (
                [[code, quantity, "BUY", "SIMULATE", "MARKET"]], observed.get("orders"),
            ),
            "orders unchanged after duplicate": (
                True, observed.get("orders_unchanged_after_duplicate"),
            ),
            "orders after midnight": (1, observed.get("orders_after_midnight")),
            "approval messages after midnight": (1, observed.get("messages_after_midnight")),
        }
        return next(
            ((step, want, got) for step, (want, got) in checks.items() if want != got), None,
        )

    codes, qty = sorted(trade["codes"]), trade["quantity"]
    planned = Decimal(trade["fraction"]) if "fraction" in trade else qty
    denied = sorted(set(trade.get("deny", [])))
    observed_only = set(trade.get("observe_only", ()))
    approved = [code for code in codes if code not in denied and code not in observed_only]
    plan = observed.get("plan", [])
    symbols = {code: broker_code(code) for code in codes}
    orders = observed.get("orders", [])
    order_ids = {row[0]: row[4] for row in orders}
    count = len(approved)
    short = set(trade.get("short", ()))
    orders_expected = sorted(
        (symbols[code], qty, "SELL" if code in short else "BUY", "SIMULATE")
        for code in approved
    )
    receipt_rows = observed.get("ledger", [])
    display_rows = sorted(observed.get("display", []))
    reader = observed.get("reader", {})
    card = sorted(observed.get("card", []))
    buttons = sorted(
        [symbol, action, label] for symbol in symbols.values()
        for action, label in (("approve", "【同意】"), ("deny", "【拒绝】"))
    )
    steps = {
        "plan": ([(code, symbols[code], planned, True) for code in codes],
                 sorted((code, symbol, Decimal(str(n)), ready)
                        for code, symbol, n, ready in plan)),
        "reader": ((sorted(symbols.values()), sorted(symbols.values())),
                   (sorted({broker_code(code) for code in reader.get("openable", [])
                            if code in codes or code in symbols.values()} & set(symbols.values())),
                    sorted(reader.get("items", [])))),
        "card": ((buttons, 0), (card, observed.get("before_clicks"))),
        "approval": ([["ok", False]] * (len(codes) - len(observed_only)),
                     observed.get("approvals")),
        "order": (orders_expected, sorted(tuple(row[:4]) for row in orders)),
        "duplicate": (([["ok", True]] * count, count, count),
                      (observed.get("duplicates"), observed.get("after_duplicate"),
                       observed.get("after_dispatch"))),
        "fill": (([], [(code, "filled", qty, order_ids.get(symbols[code]), True)
                       for code in approved]),
                 (observed.get("pending"), sorted(
                     (code, state, Decimal(str(n or 0)), order_id, bool(reconciled))
                     for code, state, n, order_id, reconciled in receipt_rows
                 ))),
        "report": (
            (True, [[code, "全部成交"] for code in approved], denied,
             sorted(symbols[code].split(".")[1] for code in approved)),
            (observed.get("display_synced"), display_rows,
             sorted(observed.get("denied", [])), sorted(observed.get("holdings", []))),
        ),
    }
    if "pending_exit_codes" in trade:
        steps["pending exits"] = (
            trade["pending_exit_codes"], observed.get("pending_exit_codes"),
        )
    if "fraction" in trade:
        steps["plan detail"] = ([], observed.get("proportional_plan_details"))
    if "manual_exits" in trade:
        steps["card manual exit notice"] = (
            sorted(trade["manual_exits"]), observed.get("manual_exits"),
        )
    if "click_price" in trade:
        steps["signed holdings"] = (
            sorted((symbols[code], -qty if code in short else qty,
                    Decimal(str(trade["click_price"]))) for code in approved),
            sorted((code, Decimal(n), Decimal(price))
                   for code, n, price in observed.get("positions", [])),
        )
    if trade.get("offline"):
        steps = {key: steps[key] for key in ("plan", "reader", "card", "plan detail")}
        steps["broker calls during planning"] = (0, observed.get("broker_calls"))
        steps["existing fill history"] = (1, observed.get("prior_fills"))
    if first := trade.get("first_wave"):
        if bad := check_trade(trade | first | {"first_wave": None},
                              observed.get("first", {})):
            step, want, got = bad
            return f"first wave {step}", want, got
        steps["first wave still actionable"] = (
            (True, broker_code(first["codes"][0]), [["ok", False]]),
            tuple(observed.get("first_wave_click", ())),
        )
    if trade.get("retry_price"):
        steps["two failed rounds"] = (
            (["reference_price_unverified"] * 2, 3, 0, True),
            tuple(observed.get("failed_rounds", [])),
        )
    for step, (expected, actual) in steps.items():
        if observed.get("error", [None])[0] == step:
            return step, expected, observed["error"][1]
        if step == "order" and (
            len(set(order_ids.values())) != count or not all(order_ids.values())
        ):
            return step, "one nonempty, unique order ID per code", orders
        if actual != expected:
            return step, expected, actual


FUTU_CONFIG = {"port": 11111, "accounts": {
    "paper-cn": {"id": 42, "category": "securities", "trade_market": "CN",
                 "currency": "CNY"}
}}


class FakeSDK:
    market, account, currency, holdings_label = "CN", 42, "CNH", "A股"
    quote_timezone = TAIPEI
    price = "10"

    def __init__(self, clock):
        self.clock = clock
        self.orders = []

    def OpenSecTradeContext(self, *, filter_trdmarket, **_):
        if filter_trdmarket != self.market:
            raise ValueError(f"fake SDK supports only the {self.market} stock market")
        return self

    def OpenQuoteContext(self, **_):
        return self

    def close(self):
        pass

    @staticmethod
    def stock(code, market=None, stock_type="STOCK"):
        if (
            not re.fullmatch(r"(SH|SZ)\.\d{6}", code)
            or market not in (None, code[:2]) or stock_type != "STOCK"
        ):
            raise ValueError("fake SDK supports only A-share stock codes")
        return code

    def get_acc_list(self):
        return 0, [{"acc_id": self.account, "trd_env": "SIMULATE",
                    "acc_status": "ACTIVE",
                    "trdmarket_auth": [self.market], "sim_acc_type": "STOCK",
                    "acc_type": "CASH"}]

    def request_trading_days(self, *, code, start, end):
        self.stock(code)
        today = self.clock().astimezone(TAIPEI).date()
        if start != end or date.fromisoformat(start) > today:
            raise ValueError("fake SDK requires one day on or before the replay date")
        return 0, [{"time": start, "trade_date_type": "WHOLE"}]

    def get_stock_basicinfo(self, *, market, stock_type, code_list):
        code, = code_list
        return 0, [{"code": self.stock(code, market, stock_type),
                    "stock_type": stock_type, "lot_size": 100,
                    "suspension": False, "delisting": False}]

    def get_market_snapshot(self, *, code_list):
        code, = code_list
        when = self.clock().astimezone(self.quote_timezone).strftime("%F %T")
        return 0, [{"code": self.stock(code), "update_time": when,
                    "last_price": self.price, "lot_size": 100, "suspension": False,
                    "sec_status": "NORMAL"}]

    def get_market_state(self, *, code_list):
        code, = code_list
        return 0, [{"code": self.stock(code), "market_state": "AFTERNOON"}]

    def require_account(self, *, acc_id=None, trd_env=None, **_):
        if acc_id != self.account or trd_env != "SIMULATE":
            raise ValueError("fake SDK requires the synthetic simulation account")

    def accinfo_query(self, **params):
        self.require_account(**params)
        return 0, [{"currency": "N/A", "net_cash_power": "N/A",
                    "total_assets": "1000000", "available_funds": "N/A",
                    "cash": "1000000", "frozen_cash": "0"}]

    def order_list_query(self, *, code=None, **params):
        self.require_account(**params)
        return 0, [order for order in self.orders if not code or order["code"] == code]

    def history_order_list_query(self, **params):
        self.require_account(**params)
        return 0, []

    def position_list_query(self, *, code=None, **params):
        return 0, [
            {"acc_id": self.account, "code": order["code"], "currency": self.currency,
             "qty": order["qty"],
             "can_sell_qty": 0, "nominal_price": self.price,
             "cost_price": order["dealt_avg_price"],
             "cost_price_valid": True, "unrealized_pl": "0",
             "market_val": str(order["qty"] * float(order["dealt_avg_price"])),
             "position_side": "SHORT" if order["trd_side"] == "SELL" else "LONG"}
            for order in self.order_list_query(code=code, **params)[1]
        ]

    def acctradinginfo_query(self, *, code, **params):
        self.require_account(**params)
        self.stock(code)
        return 0, [{"max_cash_buy": 100000}]

    def place_order(self, **order):
        self.require_account(**order)
        self.stock(order["code"])
        order.update(order_id=f"{self.market}-fake-{len(self.orders) + 1}",
                     order_status="FILLED_ALL",
                     dealt_qty=order["qty"], dealt_avg_price=self.price,
                     currency=self.currency)
        self.orders.append(order)
        return 0, [order]


class USFakeSDK(FakeSDK):
    market, account, currency, holdings_label = "US", 43, "USD", "美股"
    quote_timezone = ZoneInfo("America/New_York")

    @staticmethod
    def stock(code, market=None, stock_type="STOCK"):
        if (not re.fullmatch(r"US\.[A-Z]{1,5}", code)
                or market not in (None, "US") or stock_type not in {"STOCK", "ETF"}):
            raise ValueError("fake SDK supports only US stock and ETF codes")
        return code


class HKFakeSDK(FakeSDK):
    market, account, currency, holdings_label = "HK", 44, "HKD", "港股"

    @staticmethod
    def stock(code, market=None, stock_type="STOCK"):
        if (not re.fullmatch(r"HK\.\d{5}", code)
                or market not in (None, "HK") or stock_type not in {"STOCK", "ETF"}):
            raise ValueError("fake SDK supports only HK stock and ETF codes")
        return code


class OpeningFakeSDK:
    def __init__(self, market, clock, *, offline=False):
        self.adapters = {
            adapter.market: adapter(clock) for adapter in (FakeSDK, USFakeSDK, HKFakeSDK)
            if market in ("mixed", adapter.market)
        }
        self.broker_calls = 0
        self.offline = offline
        self.price = "10"

    @property
    def orders(self):
        return [row for adapter in self.adapters.values() for row in adapter.orders]

    def settings(self):
        return {"port": 11111, "accounts": {
            f"paper-{adapter.market.lower()}": {
                "id": adapter.account, "category": "securities",
                "trade_market": adapter.market,
                "currency": "CNY" if adapter.market == "CN" else adapter.currency,
            }
            for adapter in self.adapters.values()
        }}

    def OpenSecTradeContext(self, *, filter_trdmarket, **kwargs):
        self.connect()
        adapter = self.adapters[filter_trdmarket]
        adapter.price = self.price
        return adapter.OpenSecTradeContext(filter_trdmarket=filter_trdmarket, **kwargs)

    def OpenQuoteContext(self, **_):
        self.connect()
        return self

    def connect(self):
        from trend_v3.paper_futu import BrokerUnavailable

        self.broker_calls += 1
        if self.offline:
            raise BrokerUnavailable("constructed disconnected replay")

    def close(self):
        pass

    def __getattr__(self, name):
        if name not in {"get_stock_basicinfo", "get_market_snapshot", "get_market_state"}:
            raise AttributeError(name)

        def read_quote(*, code_list, **kwargs):
            code, = code_list
            market = code.split(".")[0]
            adapter = self.adapters["CN" if market in ("SH", "SZ") else market]
            adapter.price = self.price
            return getattr(adapter, name)(code_list=code_list, **kwargs)

        return read_quote


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False))


def clone(source, destination):
    if sys.platform == "darwin":
        subprocess.run(["/bin/cp", "-cRp", source, destination], check=True)
    else:
        shutil.copytree(source, destination, symlinks=True)


def cleanup(path):
    for directory, _, _ in os.walk(path):
        owned = Path(directory)
        if not owned.stat().st_mode & 0o200:
            owned.chmod(owned.stat().st_mode | 0o200)
    shutil.rmtree(path)


def originals(inbox):
    files = sorted(inbox.glob("*.json"), key=lambda p: (p.stat().st_mtime_ns, p.name))
    for path in files:
        data = read(path)
        if isinstance(data, dict) and data.get("observed_at") and (
            {"rows", "members", "observations"} & data.keys()
        ):
            yield data


def freeze_day(root, config, source, day, now, copy=clone):
    if now < window(day)[1]:
        raise ValueError(f"{day} has not ended")
    target = root / "days" / day
    target.mkdir(mode=0o700, parents=True)
    try:
        if not any(originals(source / "reports/_evidence" / day / "inbox")):
            raise ValueError(f"{day} has no original submissions")
        for name in ("reports", ".claims", "manual-paper", "kelly-paper"):
            if (source / name).exists():
                copy(source / name, target / name)
        launch = config / "daily-state" / f"{day}.launch.json"
        output = target / "launch.json"
        write(output, read(launch))
        output.chmod(0o600)
    except BaseException:
        cleanup(target)
        raise
    return target


def replay_days(root):
    days = (root / "days").glob("????-??-??")
    return sorted(day.name for day in days if day.is_dir())


def clear_current_plans(database, day):
    if database.exists():
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("DELETE FROM current_plan WHERE report_day >= ?", (day,))


def seed_disconnected_history(database, day, at, scope):
    """Place one constructed earlier fill in the isolated replay database."""
    from trend_v3.paper_entry import encode, fingerprint
    from trend_v3.paper_store import transaction

    earlier = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    stamp = (at - timedelta(days=1)).isoformat()
    plan = {"id": "offline-history", "date": earlier, "lines": [{
        "item": "historical", "code": "US.ABCD", "market": "US", "product": "stock",
        "currency": "USD", "direction": "long", "quantity": 100, "reference_price": "10",
        "account": "paper-us", "account_identity": scope["paper-us"]["identity"],
        "multiplier": "1", "lot": 100, "closes_at": stamp,
    }], "account_scope": {"paper-us": scope["paper-us"]}}
    plan["content_hash"] = fingerprint({k: v for k, v in plan.items() if k != "id"})
    with transaction(database) as db:
        db.execute("INSERT INTO plans VALUES (?, ?, ?, ?)",
                   (plan["id"], earlier, encode(plan), stamp))
        db.execute(
            """INSERT INTO attempts VALUES (
                'fixture-history', 'fixture-history', ?, 'historical', '100', 1,
                'filled', 'fixture-history-order', '100', '1000', NULL, ?)""",
            (plan["id"], stamp),
        )


def trade_day(config, signer, day, at, database, trade, parse, *, wave=None):
    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.interactive_notify import FeishuReportNotifier
    from trend_v3.paper_approval import ApprovalService
    from trend_v3.paper_broker import CompositePaperBroker, futu_route
    from trend_v3.paper_futu import FutuPaperBroker

    if wave is not None:
        wave["at"] = at

    def clock():
        return wave["at"] if wave is not None else at

    sdk = wave["sdk"] if wave and "sdk" in wave else OpeningFakeSDK(
        trade.get("market", "CN"), clock, offline=trade.get("offline", False),
    )
    futu_config = sdk.settings()
    decisions = [] if not wave else wave.setdefault("decisions", [])

    class RecordedApprovalService(ApprovalService):
        def decide(self, **request):
            answer = super().decide(**request)
            decisions.append([answer["status"], answer.get("idempotent", False)])
            return answer

    def service():
        def factory():
            adapter = FutuPaperBroker(futu_config, sdk=sdk, clock=clock)
            return CompositePaperBroker([futu_route(adapter)])
        return RecordedApprovalService(config, signer, broker_factory=factory,
                                       clock=clock)

    actual, step = {}, "plan"
    try:
        continuing = wave is not None and "broker" in wave
        if continuing:
            broker = wave["broker"]
        else:
            if "pending_exit_codes" in trade:
                clear_current_plans(database, day)
            else:
                for path in database.parent.glob("state.sqlite3*"):
                    path.unlink()
            if trade.get("offline"):
                evidence = FutuPaperBroker(futu_config, sdk=sdk).account_scope()
                seed_disconnected_history(database, day, at, evidence)
            broker = service()
        try:
            if continuing:
                from unittest.mock import patch

                from trend_v3 import paper_approval

                readiness = paper_approval.wave_readiness

                def first_classes(*args):
                    ready = readiness(*args)
                    return ready | {
                        "ready_classes": sorted(set(ready["ready_classes"]) & wave["classes"]),
                        "pending_drill_classes": sorted(
                            set(ready["pending_drill_classes"])
                            | (set(ready["ready_classes"]) - wave["classes"])
                        ),
                    }

                # The final publication is frozen. Exercise its two readiness
                # stages without issuing another report revision between them.
                with patch.object(paper_approval, "wave_readiness", first_classes):
                    partial = broker.inspect_report(day)
                    wave["notifier"].notify_if_needed(partial, now=at)
                before = sorted(item["report_code"] for item in partial["items"]
                                if item.get("approve_token"))
                if before != sorted(trade["first_wave"]["codes"]):
                    raise ValueError(f"first wave on {partial['revision']}: {before!r}")
            report = broker.inspect_report(day)
        except Exception as error:
            return {"incomplete": f"initial trade inspection failed: {error}"}
        if report.get("wave_ready") is not True or (
            not report.get("plan_id") and "display_synced" not in report
        ):
            return {"plan": []}
        if report.get("display_synced") is not True:
            return {"incomplete": "initial trade display_synced is not true"}
        if "pending_exit_codes" in trade:
            actual["pending_exit_codes"] = report.get("pending_exit_codes", [])
        plan = broker._current(day)
        lines = plan[0]["lines"] if plan else []
        if not lines:
            return {"plan": []}
        identity = {line["item"]: line["instrument_id"] for line in lines}
        items = {row.get("item_id"): row for row in report["items"]}
        actual["plan"] = [
            [identity[line["item"]], line["code"],
             str(line.get("approved_fraction", line.get("quantity"))),
             bool(items.get(line["item"], {}).get("approve_token"))] for line in lines
        ]
        actual["proportional_plan_details"] = [
            line["code"] for line in lines
            if "approved_fraction" in line and {"quantity", "reference_price"} & line.keys()
        ]
        step = "reader"
        reader = config.data_root / "reports" / f"{day}.html"
        view = reader_view(reader.read_text(), parse)
        actual["reader"] = {
            "openable": [code for group in view["openable"].values() for code in group],
            "items": [row["code"] for item, row in items.items() if item in identity],
        }

        step = "card"
        from replay_held import FeishuHTTP, click_feishu_button, configure_feishu

        configure_feishu(config)
        feishu = wave["feishu"] if continuing else FeishuHTTP()

        def notifier(service):
            return FeishuReportNotifier(
                config, signer, request_json=feishu.request,
                inspect_report=service.inspect_report, clock=clock,
            )

        notifications = wave["notifier"] if continuing else notifier(broker)
        notifications.notify_if_needed(report, now=at)
        actual["before_clicks"] = len(sdk.orders)
        actual["card"] = []
        warnings = set()
        requests = []
        deny = set(trade.get("deny", []))
        observed_only = set(trade.get("observe_only", []))
        cards = feishu.messages.items() if wave is not None else feishu.sent
        for message, card in cards:
            elements = card["elements"]
            for index, element in enumerate(elements):
                for button in element.get("actions", []):
                    value = button.get("value", {})
                    item, action = value.get("item_id"), value.get("action")
                    if (button.get("tag") != "button"
                            or action not in ("approve", "deny")):
                        continue
                    code = items.get(item, {}).get("code", "")
                    preceding = elements[index - 1].get("content", "") if index else ""
                    visible = code and re.search(rf"\b{re.escape(code)}\b", preceding)
                    if visible and "程序暂不提醒平仓" in preceding:
                        warnings.add(identity[item])
                    actual["card"].append([code if visible else "", action,
                                           button.get("text", {}).get("content", "")])
                    if (item in identity and identity[item] not in observed_only
                            and action == ("deny" if identity[item] in deny
                                           else "approve")):
                        requests.append((message, value))

        actual["manual_exits"] = sorted(warnings)
        if trade.get("offline"):
            actual["broker_calls"] = sdk.broker_calls
            with closing(sqlite3.connect(database)) as db:
                actual["prior_fills"] = db.execute(
                    "SELECT count(*) FROM attempts WHERE state='filled'",
                ).fetchone()[0]
            if wave is not None:
                if continuing:
                    old = wave["first"]
                    actual["first"] = old
                    code = trade["first_wave"]["codes"][0]
                    [(message, callback)] = [
                        (msg, val) for msg, val in requests
                        if identity[val["item_id"]] == code
                    ]
                    sdk.offline = False
                    decisions.clear()
                    with FeishuCardActionHandler(broker, notifications) as handler:
                        click_feishu_button(handler, message, callback)
                    [order] = sdk.orders
                    actual["first_wave_click"] = [
                        partial["revision"] == report["revision"]
                        and partial["plan_id"] != report["plan_id"],
                        order["code"], decisions.copy(),
                    ]
                else:
                    wave.update(broker=broker, notifier=notifications, sdk=sdk,
                                feishu=feishu, first=actual, classes={
                                    row["group_name"] for row in report["items"]
                                    if row.get("approve_token")
                                })
            return actual

        if trade.get("click_price"):
            sdk.price = str(trade["click_price"])
        if trade.get("retry_price"):
            original = [(message, value) for message, value in requests
                        if value["action"] == "approve"]
            [(message, first)] = original
            latest = first
            signatures = {first["signature"]}
            reasons = []
            sdk.price = None
            for _ in range(2):
                at += timedelta(seconds=1)
                with FeishuCardActionHandler(broker, notifications) as handler:
                    click_feishu_button(handler, message, latest)
                refreshed = broker.inspect_report(day)
                result = next(row for row in refreshed["items"]
                              if row["item_id"] == latest["item_id"])
                reasons.append(result.get("reason"))
                [latest] = [
                    button["value"] for element in feishu.messages[message]["elements"]
                    for button in element.get("actions", [])
                    if button.get("value", {}).get("action") == "approve"
                    and button["value"]["item_id"] == first["item_id"]
                ]
                signatures.add(latest["signature"])
                broker = service()
                notifications = notifier(broker)
            sdk.price = str(trade["retry_price"])
            decisions.clear()
            with FeishuCardActionHandler(broker, notifications) as handler:
                click_feishu_button(handler, message, first)
            actual["failed_rounds"] = [
                reasons, len(signatures), len(sdk.orders), decisions == [["ok", True]],
            ]
            requests = [(msg, value) for msg, value in requests if value["action"] == "deny"]
            requests.append((message, latest))

        with closing(sqlite3.connect(database)) as db:
            prior_tokens = {token for (token,) in db.execute("SELECT token FROM attempts")}
        for step, key in (("approval", "approvals"), ("duplicate", "duplicates")):
            if step == "duplicate":
                broker = service()
                notifications = notifier(broker)
            decisions.clear()
            with FeishuCardActionHandler(broker, notifications) as handler:
                for message, value in requests:
                    if step == "duplicate" and value["action"] != "approve":
                        continue
                    at += timedelta(seconds=1)
                    click_feishu_button(handler, message, value)
            actual[key] = decisions.copy()
            if step == "approval":
                fields = ("code", "qty", "trd_side", "trd_env", "order_id")
                actual["orders"] = [[row[key] for key in fields] for row in sdk.orders]
        actual["after_duplicate"] = len(sdk.orders)
        broker.dispatch_due_openings(day)
        actual["after_dispatch"] = len(sdk.orders)
        step = "fill"
        broker.reconcile_active_orders(day)
        actual["pending"] = list(broker.pending_receipt_days())
        with closing(sqlite3.connect(database)) as db:
            sql = "SELECT token, item, state, filled, order_id, reconciled FROM attempts"
            actual["ledger"] = [
                [identity[item], *rest] for token, item, *rest in db.execute(sql)
                if token not in prior_tokens
            ]
            actual["positions"] = [
                [row["code"], row["quantity"], row["average_entry"]]
                for (raw,) in db.execute("SELECT body FROM positions")
                if (row := json.loads(raw)).get("quantity") is not None
            ] if "click_price" in trade else []
        step = "report"
        report = broker.inspect_report(day)
        recorded = {identity[row["item_id"]]: row for row in report["items"]
                    if row.get("item_id") in identity}
        actual["display"] = [[code, row["state_text"]]
                             for code, row in recorded.items()
                             if code not in deny and code not in observed_only]
        actual["denied"] = [
            code for code, row in recorded.items() if row["state"] == "denied"
        ]
        actual["display_synced"] = report.get("display_synced")
        actual["holdings"] = [
            cells[0].text().strip().split()[0]
            for panel in parse(reader.read_text()).root.all("section")
            if panel.attrs.get("id") == "simulation"
            for holdings in panel.all("div", "holdings")
            if any(title.text() in {route.holdings_label for route in sdk.adapters.values()}
                   for title in holdings.all("h3"))
            for row in holdings.all("tr") if (cells := row.all("td"))
        ]
    except Exception as error:
        actual["error"] = [step, f"{type(error).__name__}: {error}"]
    return actual


def evening_trade(config, signer, day, at, trade, state):
    from replay_held import FeishuHTTP, click_feishu_button, configure_feishu
    from replay_held_stock import card_buttons

    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.interactive_notify import FeishuReportNotifier
    from trend_v3.paper_approval import ApprovalService
    from trend_v3.paper_futu import FutuPaperBroker

    state["at"] = at

    def clock():
        return state["at"]

    if "service" not in state:
        sdk = OpeningFakeSDK(trade.get("market", "CN"), clock)
        service = ApprovalService(
            config, signer, clock=clock,
            broker_factory=lambda: FutuPaperBroker(sdk.settings(), sdk=sdk, clock=clock),
        )
        http = FeishuHTTP()
        configure_feishu(config)
        notifier = FeishuReportNotifier(
            config, signer, request_json=http.request, inspect_report=service.inspect_report,
        )
        state.update(service=service, notifier=notifier, http=http, sdk=sdk,
                     actual={"evening_cards": []})
    service, notifier, http, sdk, actual = (
        state[name] for name in ("service", "notifier", "http", "sdk", "actual")
    )
    view = service.inspect_report(day)
    notifier.notify_if_needed(view, now=at)
    if at.astimezone(TAIPEI).date().isoformat() == day:
        actual["orders_after_midnight"] = len(sdk.orders)
        actual["messages_after_midnight"] = sum(
            any(button.get("value", {}).get("action") == "approve"
                for element in card["elements"] for button in element.get("actions", ()))
            for _, card in http.sent
        )
        return actual

    code = broker_code(trade["codes"][0])
    message, callback, _ = card_buttons(http, view)[code, "approve"]
    actual["evening_cards"].append([message, view["revision"], view["plan_id"]])
    if len(actual["evening_cards"]) == 3:
        actual["orders_before_click"] = len(sdk.orders)
        with FeishuCardActionHandler(service, notifier) as handler:
            click_feishu_button(handler, message, callback)
            orders = deepcopy(sdk.orders)
            assert len(orders) == 1, "E5 first click must place exactly one order"
            assert orders[0]["order_type"] == "MARKET", "E5 requires a MARKET order"
            click_feishu_button(handler, message, callback)
            unchanged = sdk.orders == orders
            actual["orders_unchanged_after_duplicate"] = unchanged
            assert unchanged, "E5 duplicate click changed orders"
        fields = ("code", "qty", "trd_side", "trd_env", "order_type")
        actual["orders"] = [[row[field] for field in fields] for row in orders]
    return actual


def frozen_submissions(saved, day, *, strict=True):
    from trend_v3.daily_class_store import (
        _capture_frame_references,
        load_committed_pool,
    )

    evidence = saved / "reports/_evidence" / day
    pool, _ = load_committed_pool(evidence / "pool", day)
    inbox = list(originals(evidence / "inbox"))
    versions = sorted(evidence.glob("v[0-9]*"))
    paths = {}

    @cache
    def frame_metadata(ref):
        candidates = (path / ref for path in [evidence, *versions])
        path = next((path for path in candidates if path.is_file()), None)
        if path is None:
            raise FileNotFoundError(f"missing frame: {ref}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        sidecar = path.with_name(path.name + ".meta.json")
        proofs = (item for version in versions
                  if (manifest := version / "visual-originals.json").is_file()
                  for item in read(manifest)["records"] if item["sha256"] == digest)
        proof = read(sidecar) if sidecar.is_file() else next(proofs, {})
        paths[ref] = path
        return dict(id=digest[:24], suffix=path.suffix.lower(),
                    observed_at=proof.get("observed_at"))

    records = sorted(
        (datetime.fromisoformat(row["observed_at"]).astimezone(TAIPEI),
         kind, index, row)
        for kind, rows in pool.items() if isinstance(rows, list)
        for index, row in enumerate(rows)
    )
    submissions = []
    held_batches = set()
    for observed, kind, _, row in records:
        entry = dict(observed_at=observed.isoformat(), kind=kind,
                     group=row.get("group"), options=capture_options(kind, row))
        try:
            payload = match_submission(kind, row, inbox)
            if payload is None:
                raise ValueError(f"missing original submission at {observed}")
            if kind == "held_observations":
                if id(payload) in held_batches:
                    continue
                entry["observed_at"] = datetime.fromisoformat(
                    payload["observed_at"],
                ).astimezone(TAIPEI).isoformat()
                held_batches.add(id(payload))
            refs = sorted(set(_capture_frame_references(payload)))
            frames = {ref: frame_metadata(ref) for ref in refs
                      if ref.startswith(("frames/", "capture-frames/"))}
            if not frames:
                raise ValueError("missing frame references in original submission")
            entry.update(frames=frames, payload=payload)
        except (OSError, ValueError, KeyError) as error:
            if strict:
                raise
            entry["error"] = str(error)
        submissions.append(entry)
    submissions.sort(key=lambda entry: datetime.fromisoformat(entry["observed_at"]))
    return submissions, paths


def export_day(saved, day, directory):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("Expected an ISO report day")
    path = directory / f"{day}.json"
    if os.path.lexists(path):
        raise FileExistsError(path)
    submissions, _ = frozen_submissions(saved, day)
    if not submissions:
        raise ValueError(f"{day} has no committed submissions to export")
    data = dict(day=day, submissions=submissions)
    text = json.dumps(data, ensure_ascii=False, indent=1)
    directory.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as output:
        output.write(text)
    return path


def placeholder_png(identifier):
    def chunk(tag, data):
        return (struct.pack(">I4s", len(data), tag) + data
                + struct.pack(">I", zlib.crc32(tag + data)))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + b"".join((
        chunk(b"IHDR", header), chunk(b"tEXt", b"id\0" + identifier.encode("ascii")),
        chunk(b"IDAT", zlib.compress(b"\0" * 4)), chunk(b"IEND", b""),
    ))


def replay_submission(entry, paths, inbox, observed, slot, command, point):
    if "error" in entry:
        raise ValueError(entry["error"])
    held = entry["kind"] == "held_observations"
    records, names, replacements = [], {}, 0
    for ref, frame in entry["frames"].items():
        if paths is None:
            raw, suffix = placeholder_png(frame["id"]), ".png"
        else:
            raw, suffix = paths[ref].read_bytes(), frame["suffix"]
        digest = hashlib.sha256(raw).hexdigest()
        seen = frame["observed_at"]
        when = datetime.fromisoformat(seen) if seen else observed
        replaced = not seen or not slot <= when <= observed
        if replaced:
            when = observed
        name = digest[:24] + suffix
        (inbox / name).write_bytes(raw)
        if name not in names.values():
            replacements += replaced
            records.append(dict(path=name, sha256=digest, observed_at=when.isoformat()))
        names[ref] = name
    if not records:
        raise ValueError("missing frame references in original submission")
    mapping = command("capture-frames", {"records": records})["mapping"]
    point["frame_time_replacements"] += replacements
    body = json.dumps(entry["payload"], ensure_ascii=False)
    for ref, name in sorted(names.items(), key=lambda pair: -len(pair[0])):
        body = body.replace(ref, mapping[name])
    payload = json.loads(body)
    if held:
        digests = {mapping[row["path"]]: row["sha256"] for row in records}
        for row in payload["observations"]:
            row["frame_sha256"] = digests[row["source"].partition("#")[0]]
        return command("held", payload, entry["options"])["status"]
    action = "board" if entry["kind"] == "board_observations" else "members"
    return command(action, payload, entry["options"])["status"]


def launch_receipt(home, day, launch):
    start, _ = window(day)
    launch.update(home=str(home), root=str(home / DATA),
                  created_ms=int(start.timestamp() * 1000), _from=start.isoformat())
    write(home / CONFIG / "daily-state" / f"{day}.launch.json", launch)
    return launch


def replay_worker(saved, pin, day, cases, output):
    saved, cases, output = Path(saved), json.loads(cases), Path(output)
    home = Path.home()
    config = home / CONFIG
    service = config / "skill-releases" / pin / "services/trend_v3"
    tools = Path(__file__).resolve().parents[1]
    parse = runpy.run_path(str(tools / "report_entry/html_dom.py"))["Parser"]
    skill = service / ".agents/skills/trend-v3-daily-report"
    imports = (config, service / "src", service / "report_entry", skill, tools / "host")
    sys.path[:0] = list(map(str, imports))
    import hourly_visual
    from daily_publisher import publish_day
    from replay_held import OPERATOR

    from trend_v3.daily_class_store import (
        DailyJsonMissingError,
        read_capture_watermark,
        read_daily_json,
    )
    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
    from trend_v3.paper_cli import OfflineBroker

    if getattr(hourly_visual, "collector_release_identity", lambda: pin)() != pin:
        raise ValueError("Wrong collector release")
    reports = home / DATA / "reports"
    evidence = reports / "_evidence"
    if saved.suffix == ".json":
        stream = read(saved)
        if stream["day"] != day:
            raise ValueError("Fixture day does not match the replay day")
        submissions, paths = stream["submissions"], None
        launch_data = dict(
            launch="0" * 31 + "1", day=day, name=f"trend507-{day}", session="replay",
            tab="replay", space="sp0", terminal="t1", argv=["replay"],
            cloud_identity=None, prior_launches=[],
        )
        (evidence / LEDGER).parent.mkdir(parents=True, exist_ok=True)
    else:
        for path in (evidence / day, reports / day, reports / f"{day}.html",
                     evidence / f".daily-json/{day}.commit-meta.json",
                     evidence / f".daily-json/{day}.lock",
                     evidence / ".daily-json/bindings" / day,
                     evidence / ".hourly-visual.json"):
            if path.is_dir() and not path.is_symlink():
                cleanup(path)
            else:
                path.unlink(missing_ok=True)
        clear_current_plans(evidence / LEDGER, day)
        submissions, paths = frozen_submissions(saved, day, strict=False)
        launch_data = read(saved / "launch.json")
    records = [(datetime.fromisoformat(entry["observed_at"]), entry)
               for entry in submissions]
    launch = launch_receipt(home, day, launch_data)
    owner = {key: launch[key] for key in ("launch", "created_ms")}
    inbox = evidence / day / "inbox"
    inbox.mkdir(parents=True)
    signer = ActionSigner(b"0" * 32)
    offline = ApprovalService(ApprovalConfig(home=home, release_pin=pin), signer,
                              broker_factory=OfflineBroker, clock=lambda: plan_at)
    request = inbox / "replay-input.json"
    reader = reports / f"{day}.html"

    def completed():
        try:
            watermark = read_capture_watermark(reports, evidence, day)
        except DailyJsonMissingError:
            return []
        return sorted(row if isinstance(row, str) else row["name"]
                      for row in watermark["completed_classes"])

    def command(action, payload, options=()):
        write(request, payload)
        state = str(evidence / ".hourly-visual.json")
        sys.argv = ["hourly_visual.py", "--state", state,
                    "--slot", slot.isoformat(timespec="minutes"), "--day", day,
                    "--launch", launch["launch"], *options, action, str(request)]
        hourly_visual.current_time = lambda: observed + timedelta(seconds=1)
        with redirect_stdout(StringIO()) as response:
            if code := hourly_visual.main():
                raise ValueError(f"collection command {action} exited {code}")
        return json.loads(response.getvalue())

    waves = {}
    with output.open("x") as stream:
        pending = iter(records)
        record = next(pending, None)
        checkpoints = schedule(day, (row[0] for row in records))
        for case in cases:
            if case.get("trade", {}).get("evening_cards"):
                for stamp in case_times([case]):
                    at = datetime.fromisoformat(stamp)
                    checkpoints.setdefault(at, at + MINUTE)
        checkpoints = dict(sorted(checkpoints.items()))
        times = [at.isoformat(timespec="minutes") for at in checkpoints]
        print(json.dumps({"schedule": times}), file=stream, flush=True)
        first = next(iter(checkpoints), None)
        for at, plan_at in checkpoints.items():
            point = dict(at=at.isoformat(timespec="minutes"), submissions=[], errors=[],
                         frame_time_replacements=0)
            if at == first:
                point["record_hours"] = sorted(
                    {row[0].strftime("%dT%H") for row in records}
                )
            while record and record[0] < at:
                observed, entry = record
                slot = observed.replace(minute=0, second=0, microsecond=0)
                write(config / "daily-state/scheduled-slot.json",
                      dict(day=day, launch=launch["launch"], mode="normal",
                           slot=slot.isoformat(timespec="minutes")))
                held = entry["kind"] == "held_observations"
                group = "held" if held else entry["group"] or "board"
                try:
                    status = replay_submission(
                        entry, paths, inbox, observed, slot, command, point,
                    )
                    accepted_statuses = {"updated", "unchanged"} if held else {
                        "baseline", "current", "partial", "complete",
                        "series_pending", "subpools_pending", "class_pending",
                    }
                    submission = dict(
                        at=observed.isoformat(), group=group, status=status,
                        completed=group in completed(),
                        accepted=status in accepted_statuses,
                    )
                    if cases and status == "complete" and not submission["completed"]:
                        try:
                            daily = read_daily_json(reports, evidence, day)
                        except DailyJsonMissingError:
                            daily = {"classes": {}}
                        snapshot = daily["classes"].get(group, {})
                        submission["gaps"] = snapshot.get("gaps", [])
                    point["submissions"].append(submission)
                except (OSError, ValueError, KeyError) as error:
                    point["errors"].append(f"{observed.isoformat()} {group}: {error}")
                record = next(pending, None)
            point["publish"] = publish_day(home, day, at, pin=pin, service=service,
                                           owner=owner)["status"]
            point["completed"] = completed()
            for index, case in enumerate(cases):
                trade = case.get("trade")
                if not trade:
                    continue
                first = trade.get("first_wave")
                first_stage = first and datetime.fromisoformat(first["at"]) == at
                evenings = trade.get("evening_cards", ())
                evening_stage = at in map(datetime.fromisoformat, evenings)
                final_stage = datetime.fromisoformat(trade["at"]) == at
                if not (first_stage or evening_stage or final_stage):
                    continue
                copy = home.parent / f"trade-{index}"
                if (first or evenings) and copy.is_dir():
                    copied_reports = copy / DATA / "reports"
                    shutil.copytree(evidence / day, copied_reports / "_evidence" / day,
                                    dirs_exist_ok=True)
                    shutil.copy2(reader, copied_reports / reader.name)
                else:
                    clone(home, copy)
                    launch_receipt(copy, day, dict(launch))
                trade_config = ApprovalConfig(
                    home=copy, release_pin=pin,
                    external_base_url="https://reports.example.invalid",
                    allowed_feishu_open_ids=(OPERATOR,),
                )
                if evenings:
                    outcome = evening_trade(trade_config, signer, day, plan_at, trade,
                                            waves.setdefault(case["id"], {}))
                else:
                    outcome = trade_day(
                        trade_config, signer, day, plan_at,
                        copy / DATA / "reports/_evidence" / LEDGER,
                        trade | first if first_stage else trade, parse,
                        wave=waves.setdefault(case["id"], {}) if first else None,
                    )
                if final_stage:
                    point.setdefault("trades", {})[case["id"]] = outcome
                    cleanup(copy)
            point["plan"], plan, inspection = {}, {}, None
            if reader.is_file():
                try:
                    inspection = offline.inspect_report(day)
                    point["plan"] = {key: inspection.get(key)
                                     for key in ("wave_ready", "display_synced")}
                    if inspection.get("plan_id"):
                        plan = offline._current(day)[0]
                except Exception as error:
                    point["plan"]["error"] = f"plan inspection failed: {error}"
            point["candidates"], point["blocked"] = plan_candidates(plan)
            html = reader.read_text() if reader.is_file() else ""
            point.update(reader_view(html, parse))
            if inspection is not None and any(
                "watch_only" in check and check["at"] == point["at"]
                for case in cases for check in case.get("checks", ())
            ):
                from trend_v3.interactive_notify import _build_feishu_card

                card = _build_feishu_card(
                    inspection, report_link="", window_stage="execution",
                )
                symbols = {item.get("item_id"): item["code"]
                           for item in inspection["items"]}
                point["approve_buttons"] = [
                    symbols[value["item_id"]]
                    for element in card["elements"] for button in element.get("actions", ())
                    if (value := button.get("value", {})).get("action") == "approve"
                ]
            print(json.dumps(point, ensure_ascii=False), file=stream, flush=True)
        print(json.dumps({"complete": True}), file=stream, flush=True)


def git(repo, *arguments):
    env = {
        "PATH": "/usr/bin:/bin", "GIT_OPTIONAL_LOCKS": "0",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    return subprocess.check_output(
        ["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "-C", repo, *arguments],
        env=env, text=True,
    ).strip()


def sandbox_profile(work):
    return ('(version 1)(allow default)(deny network*)'
            f'(deny file-write* (require-not (subpath {json.dumps(str(work))})))'
            '(deny process-exec (literal "/bin/launchctl")'
            ' (literal "/usr/bin/launchctl"))')


def held_replay_problems(points, code, *, kind="crypto"):
    checkpoints = {
        "crypto": HELD_CHECKPOINTS, "stock": STOCK_CHECKPOINTS, "stock-hk": HK_STOCK_CHECKPOINTS,
        "stock-trim": STOCK_TRIM_CHECKPOINTS,
    }[kind]
    expected = [
        {"day": day, "checkpoint": checkpoint} for day, checkpoint in checkpoints
    ] + [{"complete": True}]
    if kind == "stock":
        expected[3]["at"] = STOCK_CLOSE_CARD_AT
    if code or points != expected:
        observed = [row.get("checkpoint", "complete") for row in points]
        return [f"held {kind} replay incomplete (exit {code}, checkpoints {observed})"]
    return []


def held_replay_worker(saved, pin, day, _cases, output):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    if day == "held-stock":
        from replay_held_stock import play
    elif day in {"held-stock-hk", "held-stock-trim"}:
        from replay_held_stock import play_hk

        return play_hk(Path(saved), pin, Path(output), trim=day == "held-stock-trim")
    else:
        from replay_held import play

    play(Path(saved), pin, Path(output))


def isolated_run(repo, run, source, saved, side, pin, day, cases, private_pin, stop,
                 *, held=None):
    start = monotonic()
    work = Path(mkdtemp(prefix=f".{side}-{day}-", dir=run))
    home, tmp, output = work / "home", work / "tmp", work / "points.jsonl"
    stem = run / f"{side}-{day}"
    try:
        with stem.with_suffix(".stderr.log").open("x") as stderr:
            try:
                config = home / CONFIG
                (config / "daily-state").mkdir(parents=True)
                tmp.mkdir()
                if source is not None:
                    (home / DATA).parent.mkdir(parents=True)
                    clone(saved, home / DATA)
                    for name in RELEASES:
                        if (source / name).is_dir():
                            clone(source / name, config / name)
                release = config / "skill-releases" / pin
                if not release.is_dir():
                    release.parent.mkdir(exist_ok=True)
                    if release.parent.resolve() != release.parent:
                        raise ValueError("Release parent points outside replay HOME")
                    checkout = work / "repo"
                    git(repo, "clone", "--no-hardlinks", "--no-checkout", ".", checkout)
                    git(checkout, "worktree", "add", "--detach", release, pin)
                service = release / "services/trend_v3"
                if service.resolve(strict=True) != service:
                    raise ValueError("Release points outside replay HOME")
                for path in (service / "host").glob("daily_*.py"):
                    shutil.copyfile(path, config / path.name)
                (config / "daily_release.py").write_text(
                    f"from pathlib import Path\nPIN = {pin!r}\n"
                    f"PRIVATE_ENTRY_PIN = {private_pin!r}\nSPACE_ID = 'sp0'\n"
                    f"SERVICE_ROOT = Path({str(service)!r})\n"
                )
                env = {"HOME": str(home), "TMPDIR": str(tmp), "TZ": "Asia/Taipei",
                       "PATH": "/opt/homebrew/bin:/usr/bin:/bin",
                       "PYTHONDONTWRITEBYTECODE": "1"}
                worker = "held_replay_worker" if held else "replay_worker"
                boot = ("import runpy, sys; "
                        f"runpy.run_path(sys.argv[1])[{worker!r}](*sys.argv[2:])")
                prefix, python = [], sys.executable
                if sys.platform == "darwin":
                    prefix = ["/usr/bin/sandbox-exec", "-p", sandbox_profile(work)]
                    python = os.getenv("TREND_REPLAY_PYTHON", PYTHON)
                command = [*prefix, python, "-I", "-B", "-c", boot,
                           Path(__file__).resolve(), saved, pin, day,
                           json.dumps(cases), output]
                if stop.is_set():
                    raise ValueError("Interrupted")
                with subprocess.Popen(command, env=env, start_new_session=True,
                                      stderr=stderr, stdout=stderr,
                                      stdin=subprocess.DEVNULL) as process:
                    while not stop.wait(0.2) and process.poll() is None:
                        pass
                    if process.poll() is None:
                        os.killpg(process.pid, signal.SIGKILL)
                    code = process.wait()
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                print(f"{type(error).__name__}: {error}", file=stderr)
                code = 2
        points = []
        if output.is_file() and not output.is_symlink():
            output.rename(stem.with_suffix(".jsonl"))
            with stem.with_suffix(".jsonl").open() as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                        if not isinstance(row, dict):
                            raise ValueError("checkpoint row must be an object")
                        points.append(row)
                    except ValueError:
                        code = 2
        if held:
            problems = held_replay_problems(points, code, kind=held)
        else:
            points, problems = read_checkpoints(points)
        return points, code, monotonic() - start, problems
    finally:
        cleanup(work)


def run_batch(repo, root, run, source, days, sides, cases, private_pin,
              *, held_input=None, stock_input=None):
    stop = Event()
    filtered = {day: [case for case in cases if case["day"] == day] for day in days}
    inputs = {day: root / f"{day}.json" if source is None else root / "days" / day
              for day in days}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {(day, side): pool.submit(
            isolated_run, repo, run, source, inputs[day], side, pin, day,
            filtered[day], private_pin, stop,
        ) for day in days for side, pin in sides.items()}
        held_jobs = {
            kind: pool.submit(
                isolated_run, repo, run, None, fixture, "head", sides["head"],
                name, [], None, stop, held=kind,
            )
            for kind, name, fixture in (
                ("crypto", "held", held_input), ("stock", "held-stock", stock_input),
                ("stock-hk", "held-stock-hk",
                 stock_input.parent / "replay_days/2026-12-31.json" if stock_input else None),
                ("stock-trim", "held-stock-trim",
                 stock_input.parent / "replay_days/2026-12-31.json" if stock_input else None),
            )
            if fixture is not None
        }
        try:
            results = {key: job.result() for key, job in jobs.items()}
            held_results = {kind: job.result() for kind, job in held_jobs.items()}
        except KeyboardInterrupt:
            stop.set()
            for job in (*jobs.values(), *held_jobs.values()):
                job.cancel()
            return [], [], ["Interrupted"]

    report, failures, errors = [], [], []
    for kind, (points, _, seconds, problems) in held_results.items():
        errors.extend(problems)
        report.append(f"Held {kind} replay: {seconds:.1f}s")
        report.extend(f"{row['day']} {row['checkpoint']}" for row in points
                      if "day" in row and "checkpoint" in row)
    problems_by_side = {}
    for (day, side), (points, code, _, journal_errors) in results.items():
        other = results[day, "base"][0] if side == "head" and "base" in sides else None
        problems_by_side[day, side] = journal_errors + incomplete(
            points, expected=case_times(filtered[day]), other=other, returncode=code,
        )
    for day in days:
        points, code, _, journal_errors = results[day, "head"]
        if (code or journal_errors) and "base" in sides:
            points, code, _, journal_errors = results[day, "base"]
        gaps = capture_gaps(day, [] if code or journal_errors else points)
        report.append(f"{day}: {gaps}")
    for (day, side), (points, _, seconds, _) in results.items():
        report.append(f"{day} {side} {sides[side]}: {seconds:.1f}s")
        problems = problems_by_side[day, side]
        errors.extend(f"{day} {side}: {problem}" for problem in problems)
        if side == "head" and "base" in sides:
            complete = not problems and not problems_by_side[day, "base"]
            base = results[day, "base"][0]
            report.extend([day, *compare(base, points, complete=complete)])
        if "base" in sides:
            continue
        report.append(f"Rejected submissions: {dict(rejected(points))}")
        for case in filtered[day]:
            case_incomplete = bool(problems)
            case_errors = check_case(case, points)
            if trade := case.get("trade"):
                row = next((row for row in points if row["at"] == trade["at"]), None)
                if row is not None:
                    actual = row.get("trades", {}).get(case["id"])
                    label = f"{case['id']} {trade['at']}"
                    reason = (
                        "missing trade result" if actual is None
                        else actual.get("incomplete")
                    )
                    if reason:
                        errors.append(f"{label}: {reason}")
                        case_incomplete = True
                    elif bad := check_trade(trade, actual):
                        step, want, got = bad
                        label += f" {step}"
                        case_errors.append(f"{label}: want {want!r}, got {got!r}")
            failures.extend(case_errors)
            status = "FAIL" if case_errors else (
                "INCOMPLETE" if case_incomplete else "PASS"
            )
            report.append(f"{case['id']}: {status}")
    return report, failures, errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--add", metavar="DAY")
    modes.add_argument("--export", metavar="DAY")
    modes.add_argument("--fixtures", action="store_true")
    modes.add_argument("--compare", nargs="?", const="", metavar="SHA")
    parser.add_argument("--head", default="HEAD", metavar="SHA")
    parser.add_argument("--case", metavar="ID")
    parser.add_argument("--day", metavar="DAY")
    parser.add_argument("--private-entry", metavar="SHA")
    args = parser.parse_args()
    os.umask(0o077)
    script = Path(__file__).resolve()
    repo, fixture_directory = script.parents[3], script.with_name("replay_days")
    start = monotonic()
    run, report, failures, errors = None, [], [], []
    try:
        if sys.platform != "darwin" and not args.fixtures:
            raise ValueError("On non-macOS platforms, replay requires --fixtures")
        if args.fixtures:
            root, source = fixture_directory, None
            if args.private_entry:
                raise ValueError("--private-entry requires a frozen Mini replay")
        else:
            home = Path.home().resolve()
            root, source = home / ROOT, home / CONFIG
            if any(p.resolve() != p for p in (root, root / "days", root / "runs")):
                raise ValueError("Replay paths must stay inside the replay directory")
        if args.export:
            if sys.version_info < (3, 12):
                if os.getenv("TREND_REPLAY_EXPORT_REEXEC"):
                    raise ValueError("Replay export requires Python 3.12 or later")
                python = os.getenv("TREND_REPLAY_PYTHON", PYTHON)
                env = dict(os.environ, TREND_REPLAY_EXPORT_REEXEC="1")
                os.execvpe(python, [python, str(script), *sys.argv[1:]], env)
            if date.fromisoformat(args.export).isoformat() != args.export:
                raise ValueError("Expected an ISO report day")
            sys.path.insert(0, str(script.parents[1] / "src"))
            saved = root / "days" / args.export
            print(export_day(saved, args.export, fixture_directory))
            return 0
        if git(repo, "status", "--porcelain"):
            raise ValueError("Commit working-tree changes before running replay")
        if args.add:
            print(freeze_day(root, source, home / DATA, args.add, datetime.now(TAIPEI)))
            return 0
        resolve = ("rev-parse", "--verify", "--end-of-options")
        sides = {"head": git(repo, *resolve, args.head + "^{commit}")}
        cases = []
        if args.compare is not None:
            if args.case:
                raise ValueError("--case is only for case mode")
            sides["base"] = (
                git(repo, *resolve, args.compare + "^{commit}")
                if args.compare else git(repo, "merge-base", "origin/main", "HEAD")
            )
            days = [args.day] if args.day else replay_days(root)
        else:
            if args.day:
                raise ValueError("--day requires --compare")
            cases = load_cases(read(script.with_name("replay_cases.json")))
            cases = [
                case for case in cases
                if (args.fixtures or not case.get("fixture_only"))
                and (not args.case or case["id"] == args.case)
            ]
            days = sorted({case["day"] for case in cases})
        if not days or any(date.fromisoformat(day).isoformat() != day for day in days):
            raise ValueError("No matching replay days or cases")
        if args.private_entry and not re.fullmatch(r"[0-9a-f]{40}", args.private_entry):
            raise ValueError("--private-entry requires a full SHA")
        if args.fixtures:
            run = Path(mkdtemp(prefix="trend-replay-")).resolve()
        else:
            (root / "runs").mkdir(mode=0o700, parents=True, exist_ok=True)
            run = Path(mkdtemp(prefix=datetime.now(TAIPEI).strftime("%Y%m%d-%H%M%S-"),
                               dir=root / "runs"))
        report, failures, errors = run_batch(
            repo, root, run, source, days, sides, cases, args.private_entry,
            held_input=script.with_name("replay_held.json")
            if args.fixtures and not args.case else None,
            stock_input=script.with_name("replay_held_stock.json")
            if args.fixtures and not args.case else None,
        )
    except KeyboardInterrupt:
        errors.append("Interrupted")
    except (OSError, ValueError, KeyError, TypeError,
            subprocess.SubprocessError) as exc:
        errors.append(f"{type(exc).__name__}: {exc}")
    report.extend(f"FAIL {failure}" for failure in failures)
    report.extend(f"INCOMPLETE {error}" for error in errors)
    report.extend([
        f"Total: {monotonic() - start:.1f}s",
        "Offline candidates use local market calendars. Quote, account and quantity "
        "checks are exercised only in the synthetic broker trades.",
        "C1, C5, C6 and C7 exercise offline Feishu opening cards and Futu simulation. "
        "The constructed E cases exercise securities openings. "
        "The held fixtures exercise offline Feishu, Futu simulation and Binance Demo. "
        "Live screen reading, board probes, intraday release changes, the Web UI "
        "and live broker requests are outside replay coverage.",
    ])
    result = "\n".join(report)
    print(result)
    if run and args.fixtures:
        try:
            if failures or errors:
                for log in sorted(run.glob("*.stderr.log")):
                    tail = log.read_text(errors="replace").splitlines()[-30:]
                    if tail:
                        print(f"{log.name} (tail)", *tail, sep="\n", file=sys.stderr)
        finally:
            cleanup(run)
    elif run:
        (run / "report.txt").write_text(result + "\n")
        print(run / "report.txt")
    return exit_code(failures, errors)


if __name__ == "__main__":
    raise SystemExit(main())
