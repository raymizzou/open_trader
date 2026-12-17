"""Observe the paper-entry service through its operator commands."""

import errno
import importlib
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from textwrap import indent
from threading import Event, current_thread
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from test_component_observations import collect as collect_component_observations

from trend_v3 import (
    manual_trade,
    paper_authority,
    paper_cli,
    paper_entry,
    paper_evidence,
    paper_facts,
    paper_held_window,
)
from trend_v3.paper_futu import BrokerUnavailable, FutuPaperBroker

DAY = "2026-11-24"
DATA_DAY = "2026-11-23"
PREOPEN = datetime.fromisoformat(f"{DAY}T09:20:00-05:00")
OPEN = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")


def receipt(identity, value, *, market="US", kind="stock", day=DATA_DAY, version="v1"):
    return {
        "identity": identity,
        "value": value,
        "state": "verified",
        "market": market,
        "instrument_type": kind,
        "data_date": day,
        "version": version,
        "source": "fixed-offline-provider-record",
    }


def report(*codes, short=False, product="stock", order_type="MARKET"):
    direction = "short" if short else "long"
    prev, curr, event = ("凉", "寒", "凉转寒") if short else ("温", "热", "温转热")
    members = list(codes)
    group = dict(
        name="Verified board group",
        seat=1,
        direct=[],
        board_strength=85,
        coverage={"state": "complete", "instrument_ids": members},
    )
    evidence = {}
    data = {
        "date": DAY,
        "board_date": DATA_DAY,
        "board_version": "v1",
        direction: [group],
        "collection": {
            "targets": {"BOARD": DATA_DAY, "US": DATA_DAY},
            "evidence": evidence,
            "target_evidence": {
                "US": {
                    "state": "verified",
                    "kind": "equity",
                    "report_date": DAY,
                    "basis_date": DATA_DAY,
                    "sessions": [DATA_DAY],
                    "covered_through": DATA_DAY,
                    "source": "exchange calendar",
                },
            },
        },
    }
    facts = {"sessions": {}, "instruments": {}, "report_version": "v1"}
    facts["sessions"]["US"] = {
        "state": "verified",
        "source": "exchange calendar",
        "market": "US",
        "report_date": DAY,
        "session_date": DAY,
        "data_date": DATA_DAY,
        "opens_at": OPEN.isoformat(),
        "closes_at": f"{DAY}T16:00:00-05:00",
        "timezone": "America/New_York",
        "session": "regular",
    }
    for field in ("board_date", "board_version"):
        evidence[f"/{field}"] = receipt("board", data[field], market="BOARD", kind=None)
    for field in ("coverage", "board_strength"):
        evidence[f"/{direction}/0/{field}"] = receipt(
            group["name"],
            group[field],
            market="BOARD",
            kind=None,
        )
    for index, code in enumerate(codes):
        asset = {
            "instrument_id": code,
            "code": code,
            "name": code,
            "currency": "USD",
            "market": "US",
            "instrument_type": product,
            "data_date": DATA_DAY,
            "direct_verified": True,
            "platform_match_verified": True,
            "watch_eligible": True,
            "strength": 85 - index,
            "trend": curr,
            "signal_events": [event],
        }
        group["direct"].append(asset)
        for field in ("trend", "signal_events", "strength"):
            evidence[f"/{direction}/0/direct/{index}/{field}"] = receipt(
                code,
                asset[field],
                kind=product,
            )
        facts["instruments"][code] = {
            "signal": receipt(
                code,
                {
                    "previous": prev,
                    "current": curr,
                    "labels": [event],
                    "action": "entry",
                },
                kind=product,
            ),
            "membership": receipt(
                code,
                {
                    "group": group["name"],
                    "seat": 1,
                    "direction": direction,
                    "direct": True,
                },
                kind=product,
            ),
            "route": receipt(
                code,
                {
                    "code": f"US.{code}",
                    "account": "paper-us",
                    "currency": "USD",
                    "lot": 1,
                    "multiplier": "1",
                    "reference_price": "20",
                    "order_type": order_type,
                    "environment": "SIMULATE",
                },
                kind=product,
            ),
        }
    return data, facts


class Broker:
    environment = "SIMULATE"

    def __init__(self):
        self.accounts = {
            "paper-us": {
                "currency": "USD",
                "net_value": "100000",
                "available": "100000",
                "identity": "fixture-us-account",
                "environment": "SIMULATE",
                "markets": ["US"],
                "products": ["stock", "etf"],
                "positions": [],
                "orders": [],
            }
        }
        self.calls = []
        self.orders = []
        self.borrow = 1000
        self.open = True
        self.reply = {"state": "active", "id": "order-1", "filled": 0}
        self.reconciled = None

    def snapshot(self):
        self.calls.append("snapshot")
        return deepcopy(self.accounts)

    def capacity(self, line):
        self.calls.append("capacity")
        return self.borrow if line["direction"] == "short" else 100000

    def market_open(self, line):
        self.calls.append("market_open")
        return self.open

    def place_market(self, line, quantity, token, *, deadline=None, on_submit=None):
        if on_submit is not None:
            on_submit()
        self.orders.append((line["code"], line["direction"], quantity, token))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def find_order(self, line, token, order_id, quantity):
        self.calls.append("find_order")
        return self.reconciled


def session():
    return {
        "owner": "scheduled-tab-7",
        "date": DAY,
        "id": "daily-run-7",
        "kind": "scheduled",
    }


def offline_reply(event):
    return event.get("proof") == "synthetic-test-authority"


def make_service(tmp_path):
    return paper_entry.PaperEntry(
        tmp_path / "paper.sqlite",
        Broker(),
        session(),
        verify_reply=offline_reply,
    )


def prepare(service, *codes, **options):
    data, facts = report(*codes, **options)
    return service.plan(data, facts, now=PREOPEN)


def test_confirmed_long_opens_once(tmp_path):
    service = make_service(tmp_path)

    plan = prepare(service, "ABC", "ABC")
    displayed_again = prepare(service, "ABC", "ABC")

    assert plan == displayed_again
    assert len(plan["lines"]) == 1
    (line,) = plan["lines"]
    assert (line["code"], line["direction"], line["quantity"], line["currency"]) == (
        "US.ABC",
        "long",
        100,
        "USD",
    )
    assert line["opens_at"] == OPEN.isoformat()
    assert not service.broker.orders


def test_short_requires_simulated_borrow(tmp_path):
    service = make_service(tmp_path)
    allowed = prepare(service, "ABC", short=True)
    assert [(line["direction"], line["quantity"]) for line in allowed["lines"]] == [
        ("short", 100),
    ]

    for capacity in (None, 0):
        service.broker.borrow = capacity
        denied = prepare(service, "ABC", short=True)
        assert denied["lines"] == []
        assert denied["skipped"] == [
            {"code": "US.ABC", "reason": "short_capacity_unverified"}
        ]
    assert service.broker.orders == []


def approval(plan, at=PREOPEN, *, selection=None, **overrides):
    items = plan["lines"] if selection is None else selection
    return {
        "event_id": "reply-1",
        "author": "Ray",
        "owner": session()["owner"],
        "session": session()["id"],
        "decision": "approve",
        "at": at.isoformat(),
        "source": "user_reply",
        "proof": "synthetic-test-authority",
        "delivered_at": PREOPEN.isoformat(),
        "plan": plan["id"],
        "report_version": plan["report_version"],
        "items": [
            {
                "item": line["item"],
                "quantity": line["quantity"],
                "open": line["opens_at"],
            }
            for line in items
        ],
        **overrides,
    }


@pytest.mark.parametrize("broker_open", [False, True])
def test_preopen_approval_submits_market_once_at_open(tmp_path, broker_open):
    service = make_service(tmp_path)
    plan = prepare(service, "ABC")
    assert service.approve(plan["id"], approval(plan), now=PREOPEN) is True

    service.submit(plan["id"], now=OPEN - timedelta(seconds=1))
    assert service.broker.orders == []
    service.broker.open = broker_open
    outcome = service.submit(plan["id"], now=OPEN)
    service.submit(plan["id"], now=OPEN)

    if broker_open:
        assert outcome[0]["state"] == "active"
        assert [row[:3] for row in service.broker.orders] == [("US.ABC", "long", 100)]
    else:
        assert outcome[0]["reason"] == "market_not_open"
        assert service.broker.orders == []


def test_no_open_time_signal_refresh(tmp_path):
    service = make_service(tmp_path)
    data, facts = report("ABC")
    plan = service.plan(data, facts, now=PREOPEN)
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)

    # Reconstruct from only the saved plan, session identity, and execution broker.
    resumed = paper_entry.PaperEntry(
        service.database, service.broker, session(), verify_reply=offline_reply
    )
    data.clear()
    facts.clear()
    assert resumed.submit(plan["id"], now=OPEN)[0]["state"] == "active"
    assert len(service.broker.orders) == 1


def test_late_plan_or_approval_does_not_submit(tmp_path):
    service = make_service(tmp_path)
    data, facts = report("ABC")
    at = OPEN + timedelta(minutes=1)
    late = service.plan(data, facts, now=at)
    assert [(row["code"], row["quantity"]) for row in late["lines"]] == [
        ("US.ABC", 100)
    ]
    assert late["skipped"] == []
    assert service.submit(late["id"], now=at)[0]["reason"] == "missed_open"
    assert service.broker.orders == []

    other_path = tmp_path / "other"
    other_path.mkdir()
    other = make_service(other_path)
    early = prepare(other, "ABC")
    assert not other.approve(early["id"], approval(early, at), now=at)
    assert other.approve(early["id"], approval(early), now=PREOPEN)
    assert other.submit(early["id"], now=at)[0]["reason"] == "missed_open"
    assert (
        other.submit(early["id"], now=OPEN + timedelta(days=1))[0]["state"] == "skipped"
    )
    assert not other.broker.orders


def test_limit_only_route_reported_preopen(tmp_path):
    service = make_service(tmp_path)
    plan = prepare(service, "ABC", order_type="NORMAL")

    assert plan["lines"] == []
    assert plan["skipped"] == [{"code": "ABC", "reason": "market_order_unsupported"}]
    assert service.submit(plan["id"], now=OPEN) == []
    assert service.broker.calls == []
    assert service.broker.orders == []


def retry_reply(plan, status, when, quantity):
    (line,) = plan["lines"]
    return approval(
        plan,
        when,
        decision="retry",
        event_id="retry-1",
        items=[
            {
                "item": line["item"],
                "quantity": quantity,
                "open": line["opens_at"],
                "after_attempt": status["attempt"],
            }
        ],
    )


def test_reject_requires_explicit_retry(tmp_path):
    service = make_service(tmp_path)
    broker = service.broker
    plan = prepare(service, "ABC")
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    broker.reply = {
        "state": "rejected",
        "id": "rejected-1",
        "filled": 0,
        "reason": "broker_rejected",
    }
    (rejected,) = service.submit(plan["id"], now=OPEN)
    assert rejected["state"] == "rejected"
    assert rejected["remaining"] == 100

    now = OPEN + timedelta(minutes=1)
    assert service.submit(plan["id"], now=now) == [rejected]
    reply = retry_reply(plan, rejected, now, 100)
    assert not service.approve(plan["id"], reply, now=now)
    broker.reconciled = broker.reply
    assert service.reconcile(plan["id"], now=now)[0]["state"] == "rejected"
    now += timedelta(seconds=1)
    assert service.approve(plan["id"], retry_reply(plan, rejected, now, 100), now=now)
    broker.reply = {"state": "active", "id": "new-1", "filled": 0}

    assert service.submit(plan["id"], now=now, retry=True)[0]["state"] == "active"
    service.submit(plan["id"], now=now, retry=True)
    assert [row[2] for row in broker.orders] == [100, 100]
    assert broker.orders[0][3] != broker.orders[1][3]


def test_partial_or_unknown_requires_reconciliation(tmp_path):
    partial_path = tmp_path / "partial"
    partial_path.mkdir()
    partial = make_service(partial_path)
    plan = prepare(partial, "ABC")
    assert partial.approve(plan["id"], approval(plan), now=PREOPEN)
    partial.broker.reply = {"state": "active", "id": "partial-1", "filled": 40}
    (observed,) = partial.submit(plan["id"], now=OPEN)
    assert (observed["filled"], observed["remaining"], observed["active"]) == (
        40,
        60,
        True,
    )
    now = OPEN + timedelta(seconds=4)
    assert not partial.approve(
        plan["id"], retry_reply(plan, observed, now, 60), now=now
    )
    partial.broker.reconciled = {"state": "cancelled", "id": "partial-1", "filled": 40}
    (terminal,) = partial.reconcile(plan["id"], now=now)
    assert (terminal["filled"], terminal["remaining"], terminal["active"]) == (
        40,
        60,
        False,
    )
    now += timedelta(seconds=1)
    assert not partial.approve(
        plan["id"], retry_reply(plan, terminal, now, 100), now=now
    )
    assert partial.approve(plan["id"], retry_reply(plan, terminal, now, 60), now=now)
    partial.broker.reply = {"state": "active", "id": "partial-2", "filled": 0}
    assert partial.submit(plan["id"], now=now, retry=True)[0]["filled"] == 40
    assert [row[2] for row in partial.broker.orders] == [100, 60]

    unknown = make_service(tmp_path)
    plan = prepare(unknown, "XYZ")
    assert unknown.approve(plan["id"], approval(plan), now=PREOPEN)
    unknown.broker.reply = TimeoutError()
    (observed,) = unknown.submit(plan["id"], now=OPEN)
    assert (observed["state"], observed["reason"], observed["active"]) == (
        "unknown",
        "broker_timeout",
        None,
    )
    assert unknown.reconcile(plan["id"], now=now) == [observed]
    assert not unknown.approve(
        plan["id"], retry_reply(plan, observed, now, 100), now=now
    )
    unknown.broker.reconciled = {"state": "filled", "id": "lost-1", "filled": 100}
    (terminal,) = unknown.reconcile(plan["id"], now=now)
    assert (terminal["state"], terminal["filled"], terminal["remaining"]) == (
        "filled",
        100,
        0,
    )
    now += timedelta(seconds=1)
    assert not unknown.approve(
        plan["id"], retry_reply(plan, terminal, now, 100), now=now
    )
    unknown.submit(plan["id"], now=now, retry=True)
    assert len(unknown.broker.orders) == 1


def test_repeat_and_unknown_do_not_resubmit(tmp_path):
    entered, release, retry_entered = Event(), Event(), Event()

    class InterruptedBroker(Broker):
        def place_market(self, line, quantity, token, *, deadline=None, on_submit=None):
            if on_submit is not None:
                on_submit()
            self.orders.append((line["code"], line["direction"], quantity, token))
            entered.set()
            if not release.wait(timeout=5):
                raise AssertionError("test watchdog interrupted the broker")
            raise SystemExit("simulated death after write and before durable receipt")

    broker = InterruptedBroker()
    service = paper_entry.PaperEntry(
        tmp_path / "paper.sqlite", broker, session(), verify_reply=offline_reply
    )
    plan = prepare(service, "ABC")
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)

    def repeat():
        restarted = paper_entry.PaperEntry(
            service.database, broker, session(), verify_reply=offline_reply
        )
        retry_entered.set()
        return restarted.submit(plan["id"], now=OPEN)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(service.submit, plan["id"], now=OPEN)
        try:
            assert entered.wait(timeout=5)
            second = pool.submit(repeat)
            assert retry_entered.wait(timeout=5)
        finally:
            release.set()
        with pytest.raises(SystemExit, match="simulated death"):
            first.result(timeout=5)
        (status,) = second.result(timeout=5)

    assert status["state"] == "unknown"
    assert status["active"] is None
    assert len(broker.orders) == 1

    revised_time = OPEN + timedelta(seconds=20)
    data, facts = report("ABC")
    facts["report_version"] = "v2"
    facts["sessions"]["US"]["opens_at"] = revised_time.isoformat()
    revised_at = OPEN + timedelta(seconds=5)
    revised = service.plan(data, facts, now=revised_at)
    assert revised["id"] != plan["id"]
    assert revised["lines"] == []
    assert revised["skipped"] == [
        {"code": "US.ABC", "reason": "instrument_order_reconciliation_pending"},
    ]
    assert service.submit(revised["id"], now=revised_time) == []
    assert len(broker.orders) == 1


def footprint(code, value, *, currency="USD", quantity=1):
    return {
        "code": f"US.{code}",
        "currency": currency,
        "notional": str(value),
        "quantity": quantity,
    }


@pytest.mark.parametrize("existing_count", [10, 11])
@pytest.mark.parametrize("opening_condition", ["funded", "cash", "capacity", "closed"])
def test_asset_funded_first_entry_above_ten(
    tmp_path, existing_count, opening_condition
):
    service = make_service(tmp_path)
    broker = service.broker
    account = broker.accounts["paper-us"]
    account["positions"] = [
        footprint(f"POS{i}", 100) for i in range(existing_count - 1)
    ]
    account["orders"] = [footprint("PENDING", 100)]

    # Position/order count does not impose a cap when assets fund the entry.
    plan = prepare(service, "ABC")
    assert [(line["code"], line["quantity"]) for line in plan["lines"]] == [
        ("US.ABC", 100)
    ]
    assert plan["skipped"] == []
    assert broker.orders == []
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)

    if opening_condition == "cash":
        account["available"] = "19"  # Below one $20 lot at the opening check.
    elif opening_condition == "capacity":
        broker.capacity = lambda line: 0
    elif opening_condition == "closed":
        broker.open = False
    (outcome,) = service.submit(plan["id"], now=OPEN)
    assert outcome["state"] == (
        "active" if opening_condition == "funded" else "skipped"
    )
    if opening_condition == "funded":
        assert [row[:3] for row in broker.orders] == [("US.ABC", "long", 100)]
    else:
        assert outcome["reason"] == {
            "cash": "account_or_size_unverified",
            "capacity": "approved_size_unavailable",
            "closed": "market_not_open",
        }[opening_condition]
        assert broker.orders == []

    # Restored funds/market conditions never replay a completed opening decision.
    account["available"] = "100000"
    broker.capacity = lambda line: 100000
    broker.open = True
    assert service.submit(plan["id"], now=OPEN + timedelta(seconds=1)) == [outcome]
    assert len(broker.orders) == (1 if opening_condition == "funded" else 0)


def test_notional_lot_and_portfolio_limits(tmp_path):
    service = make_service(tmp_path)
    broker = service.broker
    data, facts = report("ABC")
    route = facts["instruments"]["ABC"]["route"]["value"]
    route.update(lot=10, reference_price="30")
    broker.accounts["paper-us"]["available"] = "1250"
    plan = service.plan(data, facts, now=PREOPEN)
    assert [(line["quantity"], line["notional"]) for line in plan["lines"]] == [
        (40, "1200")
    ]
    broker.accounts["paper-us"]["available"] = "299"
    assert service.plan(data, facts, now=PREOPEN)["skipped"] == [
        {"code": "US.ABC", "reason": "account_or_size_unverified"},
    ]
    broker.accounts["paper-us"]["available"] = "1250"

    account = broker.accounts["paper-us"]
    account["positions"] = [footprint(f"POS{i}", 100) for i in range(9)]
    account["orders"] = [footprint("OPEN", 100)]
    plan = service.plan(data, facts, now=PREOPEN)
    assert [(line["quantity"], line["notional"]) for line in plan["lines"]] == [
        (40, "1200"),
    ]
    assert plan["skipped"] == []

    account["positions"] = [footprint("POS", 99500)]
    account["orders"] = []
    plan = service.plan(data, facts, now=PREOPEN)
    assert [(line["quantity"], line["notional"]) for line in plan["lines"]] == [
        (10, "300")
    ]

    broker.accounts["paper-hk"] = {
        "currency": "HKD",
        "net_value": "80000",
        "available": "80000",
        "identity": "fixture-hk-account",
        "environment": "SIMULATE",
        "markets": ["HK"],
        "products": ["stock"],
        "positions": [],
        "orders": [],
    }
    assert service.plan(data, facts, now=PREOPEN)["lines"][0]["quantity"] == 10
    account["positions"] = [footprint("POS", 99500, currency="HKD")]
    assert service.plan(data, facts, now=PREOPEN)["skipped"] == [
        {"code": "US.ABC", "reason": "portfolio_currency_unverified"},
    ]

    del broker.accounts["paper-hk"]
    account["positions"] = [footprint(f"POS{i}", 100) for i in range(9)]
    data, facts = report("ABC", "XYZ")
    facts["instruments"]["ABC"]["route"]["value"].update(
        lot=10, reference_price="30"
    )
    plan = service.plan(data, facts, now=PREOPEN)
    # ABC reserves $1200 of this account's $1250; XYZ gets only $40 (two lots).
    assert [(line["code"], line["quantity"]) for line in plan["lines"]] == [
        ("US.ABC", 40),
        ("US.XYZ", 2),
    ]
    assert plan["skipped"] == []
    assert service.approve(
        plan["id"], approval(plan, selection=plan["lines"][:1]), now=PREOPEN
    )
    broker.reply = TimeoutError()
    assert service.submit(plan["id"], now=OPEN)[0]["state"] == "unknown"
    later = OPEN + timedelta(seconds=4)
    facts["report_version"] = "v2"
    facts["sessions"]["US"]["opens_at"] = (OPEN + timedelta(seconds=20)).isoformat()
    plan = service.plan(data, facts, now=later)
    assert [(line["code"], line["quantity"]) for line in plan["lines"]] == [
        ("US.XYZ", 2),
    ]
    assert plan["skipped"] == [
        {"code": "US.ABC", "reason": "instrument_order_reconciliation_pending"},
    ]
    assert len(broker.orders) == 1


def test_only_entry_actions_submit(tmp_path):
    service = make_service(tmp_path)
    for action in ("watch", "exit", "add", "UNKNOWN"):
        data, facts = report("ABC")
        facts["instruments"]["ABC"]["signal"]["value"]["action"] = action
        assert not service.plan(data, facts, now=PREOPEN)["lines"]
    data, facts = report("ABC")
    asset = data["long"][0]["direct"][0]
    asset["data_date"] = "2026-11-22"
    assert not service.plan(data, facts, now=PREOPEN)["lines"]
    data, facts = report("ABC")
    data["collection"]["evidence"]["/long/0/direct/0/signal_events"]["identity"] = (
        "OTHER"
    )
    assert not service.plan(data, facts, now=PREOPEN)["lines"]

    data, facts = report("ABC")
    member = facts["instruments"]["ABC"]["membership"]["value"]
    member["direct"] = (
        1  # A numerically equal input is not an affirmative membership receipt.
    )
    assert not service.plan(data, facts, now=PREOPEN)["lines"]

    data, facts = report("ABC", product="option")
    assert not service.plan(data, facts, now=PREOPEN)["lines"]
    data, facts = report("ABC", product="etf")
    assert not service.plan(data, facts, now=PREOPEN)["lines"]
    facts["instruments"]["ABC"]["route"]["value"]["leverage"] = 1
    assert service.plan(data, facts, now=PREOPEN)["lines"][0]["code"] == "US.ABC"
    assert service.broker.orders == []


def test_submit_requires_current_plan_approval(tmp_path):
    service = make_service(tmp_path)
    plan = prepare(service, "ABC")
    service.broker.calls.clear()
    assert service.submit(plan["id"], now=OPEN)[0]["reason"] == "not_approved"
    for invalid in (
        {"owner": "another-tab"},
        {"session": "older-run"},
        {"author": "report-agent"},
        {"source": "report"},
        {"source": "smoke"},
        {"report_version": "previous-version"},
        {"decision": "yes"},
        {"proof": None},
    ):
        assert not service.approve(plan["id"], approval(plan, **invalid), now=PREOPEN)
    assert not service.approve(plan["id"], "yes", now=PREOPEN)
    forged = approval(plan)
    forged["items"][0]["quantity"] = 101
    assert not service.approve(plan["id"], forged, now=PREOPEN)
    assert service.submit(plan["id"], now=OPEN)[0]["reason"] == "not_approved"
    assert service.broker.calls == []
    assert service.broker.orders == []


def test_subset_approval_only_submits_selected(tmp_path):
    service = make_service(tmp_path)
    plan = prepare(service, "ABC", "XYZ")
    assert service.approve(
        plan["id"],
        approval(plan, selection=plan["lines"][:1]),
        now=PREOPEN,
    )
    outcomes = service.submit(plan["id"], now=OPEN)

    assert [(row["code"], row["state"], row["reason"]) for row in outcomes] == [
        ("US.ABC", "active", None),
        ("US.XYZ", "skipped", "not_approved"),
    ]
    assert [row[:3] for row in service.broker.orders] == [("US.ABC", "long", 100)]


def test_expired_or_superseded_approval_skips(tmp_path):
    service = make_service(tmp_path)
    original_data, original_facts = report("ABC")
    original_facts["report_revision"] = 1
    original = service.plan(original_data, original_facts, now=PREOPEN)
    assert service.approve(original["id"], approval(original), now=PREOPEN)
    changed_data, changed_facts = report("ABC")
    changed_facts.update(report_version="v2", report_revision=2)
    changed_facts["instruments"]["ABC"]["signal"]["state"] = "withdrawn"
    changed_at = PREOPEN + timedelta(minutes=1)
    withdrawn = service.plan(changed_data, changed_facts, now=changed_at)
    assert withdrawn["lines"] == []

    replay_at = PREOPEN + timedelta(minutes=2)
    with pytest.raises(ValueError, match="older report"):
        service.plan(original_data, original_facts, now=replay_at)
    (old_outcome,) = service.submit(original["id"], now=OPEN)
    assert old_outcome["reason"] == "plan_superseded"
    assert service.submit(withdrawn["id"], now=OPEN) == []
    assert service.broker.orders == []


def test_future_requires_verified_month(tmp_path):
    service = make_service(tmp_path)
    service.broker.accounts["paper-us"]["products"] = ["future"]
    data, facts = report("MESmain", product="future")
    route = facts["instruments"]["MESmain"]["route"]["value"]
    route.update(multiplier="5", reference_price="195")
    assert not service.plan(data, facts, now=PREOPEN)["lines"]
    assert service.broker.calls == []

    route.update(
        code="US.MES2612",
        contract_root="MES",
        delivery_month="2026-12",
        underlying_id="MESmain",
        tradable_contract_verified=True,
    )
    plan = service.plan(data, facts, now=PREOPEN)
    assert [(x["code"], x["quantity"], x["notional"]) for x in plan["lines"]] == [
        ("US.MES2612", 2, "1950"),
    ]
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    assert service.submit(plan["id"], now=OPEN)[0]["state"] == "active"
    assert [item[:3] for item in service.broker.orders] == [("US.MES2612", "long", 2)]


def test_crypto_requires_simulated_route(tmp_path):
    service = make_service(tmp_path)
    data, facts = report("BTCUSD", product="crypto", order_type="NORMAL")
    assert service.plan(data, facts, now=PREOPEN)["skipped"] == [
        {"code": "BTCUSD", "reason": "market_order_unsupported"},
    ]
    assert service.broker.calls == []
    route = facts["instruments"]["BTCUSD"]["route"]["value"]
    route.update(order_type="MARKET", spot_verified=True)
    plan = service.plan(data, facts, now=PREOPEN)
    assert plan["lines"] == []
    assert plan["skipped"] == [{"code": "BTCUSD", "reason": "crypto_route_unverified"}]
    assert service.submit(plan["id"], now=OPEN) == []
    assert not service.broker.orders


def native_selection(data):
    records, instruments = {}, []
    for group in data["long"]:
        for asset in group["direct"]:
            code = asset["code"]
            fields = ("trendTemperaturePrev", "trendTemperatureCurr", "tickerLabels")
            records[code] = {
                "identity": {
                    "tmId": asset["instrument_id"],
                    "asset": "美国股票",
                    "tickerSymbol": code,
                    "asOfDate": DATA_DAY,
                },
                "fields": list(fields),
                "source": "fixed-offline-acquisition.json",
                "location": "records[0]",
                "sha256": "1" * 64,
            }
            instruments.append(
                {
                    "id": asset["instrument_id"],
                    "code": code,
                    "group": group["name"],
                    "market": "美国股票",
                    "selected_new_position": True,
                    "state": "已触发",
                    "relationship": "直属",
                    "current": "热",
                    "previous": "温",
                    "labels": "温转热",
                    "data_day": DATA_DAY,
                    "expected_day": DATA_DAY,
                    "field_refs": dict.fromkeys(fields, code),
                }
            )
    return {"report_date": DAY, "instruments": instruments, "field_records": records}


def test_native_selection_reference_must_match(tmp_path):
    data, facts = report("ABC")
    facts["selection"] = native_selection(data)
    service = make_service(tmp_path)
    assert service.plan(data, facts, now=PREOPEN)["lines"][0]["quantity"] == 100

    reference = facts["selection"]["field_records"]["ABC"]
    reference["identity"]["tickerSymbol"] = "WRONG"
    plan = service.plan(data, facts, now=PREOPEN)
    assert plan["lines"] == []
    assert plan["skipped"] == [{"code": "ABC", "reason": "signal_unverified"}]
    assert service.broker.orders == []


def test_open_revalidates_account_identity_and_does_not_catch_up(tmp_path):
    service = make_service(tmp_path)
    plan = prepare(service, "ABC")
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    account = service.broker.accounts["paper-us"]
    account["identity"] = "another-sim-account"
    (outcome,) = service.submit(plan["id"], now=OPEN)
    assert outcome["state"] == "skipped"
    account["identity"] = "fixture-us-account"
    assert service.submit(plan["id"], now=OPEN + timedelta(seconds=1)) == [outcome]
    assert service.broker.orders == []


class OpenD:
    def __init__(self):
        self.calls = []
        self.writes = []
        self.history = []
        self.positions = []
        self.environment = "SIMULATE"
        self.status = "ACTIVE"
        self.markets = ["US"]

    def OpenSecTradeContext(self, *, filter_trdmarket, **address):
        assert filter_trdmarket in {"US", "HK", "CN", "N/A"}
        return self

    def OpenQuoteContext(self, **address):
        return self

    def get_acc_list(self):
        return 0, [
            {
                "acc_id": 42,
                "trd_env": self.environment,
                "acc_status": self.status,
                "trdmarket_auth": self.markets,
                "sim_acc_type": "STOCK",
                "acc_type": "MARGIN",
            }
        ]

    def query(self, kind, params, rows):
        assert params.get("trd_env") == "SIMULATE"
        assert params.get("acc_id") == 42
        self.calls.append((kind, params))
        return 0, rows

    def accinfo_query(self, **params):
        return self.query(
            "funds",
            params,
            [
                {
                    "currency": "USD",
                    "total_assets": "100000",
                    "available_funds": "100000",
                }
            ],
        )

    def position_list_query(self, **params):
        return self.query("positions", params, self.positions)

    def order_list_query(self, **params):
        return self.query("orders", params, [])

    def history_order_list_query(self, **params):
        return self.query("history", params, self.history)

    def acctradinginfo_query(self, **params):
        return self.query(
            "capacity", params, [{"max_cash_buy": 1000, "max_sell_short": 100}]
        )

    def get_market_state(self, *, code_list):
        return 0, [{"code": code_list[0], "market_state": "MORNING"}]

    def place_order(self, **params):
        self.writes.append(params)
        return self.query(
            "write",
            params,
            [
                {
                    **params,
                    "order_id": "paper-a",
                    "order_status": "SUBMITTED",
                    "dealt_qty": 0,
                }
            ],
        )

    def close(self):
        pass


def private_input(directory, name, data):
    path = directory / name
    path.write_text(paper_entry.encode(data), encoding="utf-8")
    path.chmod(0o600)
    return path


def paper_settings():
    return {
        "environment": "SIMULATE",
        "release": "3" * 40,
        "port": 11111,
        "accounts": {
            "paper-us": {
                "id": 42,
                "category": "securities",
                "trade_market": "US",
                "currency": "USD",
            }
        },
    }


def test_futu_lost_ack_reconciles_only_matching_simulate_order(tmp_path):
    class LostAck(OpenD):
        def place_order(self, **params):
            super().place_order(**params)
            return -1, "timeout"

    opend = LostAck()
    broker = FutuPaperBroker(paper_settings(), sdk=opend)
    service = paper_entry.PaperEntry(
        tmp_path / "state.sqlite3",
        broker,
        session(),
        verify_reply=offline_reply,
    )
    opend.environment = "REAL"
    assert prepare(service, "ABC")["lines"] == []
    assert opend.calls == []
    opend.environment = "SIMULATE"
    opend.markets = ["HK"]
    assert prepare(service, "ABC")["lines"] == []
    assert opend.calls == []

    opend.markets = ["US"]
    plan = prepare(service, "ABC")
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    (result,) = service.submit(plan["id"], now=OPEN)
    assert result["state"] == "unknown"
    (write,) = opend.writes
    opend.history = [
        {
            **write,
            "order_id": "unrelated",
            "order_status": "FILLED_ALL",
            "remark": "different-attempt",
            "dealt_qty": 100,
        }
    ]
    later = OPEN + timedelta(seconds=4)
    assert service.reconcile(plan["id"], now=later)[0]["state"] == "unknown"
    matched = opend.history[0] | {"remark": write["remark"], "order_id": "matched"}
    opend.history.append(matched)
    assert service.reconcile(plan["id"], now=later)[0]["state"] == "filled"
    service.submit(plan["id"], now=later, retry=True)
    assert len(opend.writes) == 1


def test_daily_cli_execution_requires_original_scheduled_session(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(paper_cli.Path, "home", staticmethod(lambda: tmp_path))

    def no_broker(*args, **kwargs):
        pytest.fail("broker opened without an original scheduled session")

    monkeypatch.setattr(paper_cli, "FutuPaperBroker", no_broker)
    with pytest.raises(SystemExit) as stopped:
        paper_cli.main(["--session", "other-session", "submit", "plan-id"])
    assert stopped.value.code == 2
    assert "original scheduled Codex session is unavailable" in capsys.readouterr().err


NATIVE_SESSION = "00000000-0000-0000-0000-000000000001"
NATIVE_LAUNCH = "2" * 32
RELEASE = "3" * 40


class PlanningOpenD(OpenD):
    def __init__(self, *, market="US", day_type="WHOLE", lot=1, snapshot_offset=0):
        super().__init__()
        self.markets = [market]
        self.denomination = "HKD" if market == "HK" else "USD"
        self.day_type = day_type
        self.lot = lot
        self.snapshot_offset = snapshot_offset
        self.quote_calls = []
        self.basic_suspension = False
        self.snapshot_suspension = False
        self.security_status = "NORMAL"
        self.snapshot_time = f"{DATA_DAY} 16:00:00"

    def request_trading_days(self, **params):
        self.quote_calls.append(("calendar", params))
        rows = [{"time": params["start"], "trade_date_type": self.day_type}]
        return 0, rows if self.day_type else []

    def get_stock_basicinfo(self, **params):
        self.quote_calls.append(("basic", params))
        return 0, [
            {
                "code": params["code_list"][0],
                "stock_type": params["stock_type"],
                "lot_size": self.lot,
                "suspension": self.basic_suspension,
                "delisting": False,
            }
        ]

    def get_market_snapshot(self, **params):
        self.quote_calls.append(("quote", params))
        return 0, [
            {
                "code": params["code_list"][0],
                "update_time": self.snapshot_time,
                "last_price": "20",
                "lot_size": self.lot + self.snapshot_offset,
                "suspension": self.snapshot_suspension,
                "sec_status": self.security_status,
            }
        ]

    def accinfo_query(self, **params):
        return self.query(
            "funds",
            params,
            [
                {
                    "currency": self.denomination,
                    "total_assets": "100000",
                    "available_funds": "100000",
                }
            ],
        )


def replace_market(data, market, denomination):
    (group,) = data["long"]
    for asset in group["direct"]:
        asset["market"] = market
        asset["currency"] = denomination
    collection = data["collection"]
    for kind in ("targets", "target_evidence"):
        collection[kind][market] = collection[kind].pop("US")
    for proof in collection["evidence"].values():
        if proof["market"] == "US":
            proof["market"] = market


def daily_files(home, data, *, supplemental=None):
    root = home / ".local/share/trend-animals"
    index = root / "reports/_evidence" / DAY
    revision = index / "v02"
    revision.mkdir(parents=True)
    selected = native_selection(data)
    fields = ["trendTemperaturePrev", "trendTemperatureCurr", "tickerLabels"]
    source = f"{DAY}/snapshot.json"
    raw = []
    for i, row in enumerate(selected["instruments"]):
        asset = next(
            asset for asset in data["long"][0]["direct"] if asset["code"] == row["code"]
        )
        if asset["market"] == "HK":
            row["market"] = "香港股票"
        if asset["instrument_type"] == "future":
            row["market"] = "香港股指期货" if asset["market"] == "HK" else "美国期货"
        if asset["market"] == "CRYPTO":
            row["market"] = "加密现货"
        additional = (supplemental or {}).get(row["code"], {})
        row["field_refs"].update(dict.fromkeys(additional, row["code"]))
        identity = {
            "tmId": row["id"],
            "asset": row["market"],
            "tickerSymbol": row["code"],
            "asOfDate": row["data_day"],
        }
        raw.append(
            {
                **identity,
                "trendTemperaturePrev": row["previous"],
                "trendTemperatureCurr": row["current"],
                "tickerLabels": row["labels"],
                **additional,
            }
        )
        selected["field_records"][row["code"]].update(
            identity=identity,
            source=source,
            location=f"$.data[{i}]",
            fields=fields + list(additional),
        )
    upstream = private_input(index, "snapshot.json", {"data": raw})
    raw_hash = sha256(upstream.read_bytes()).hexdigest()
    for record in selected["field_records"].values():
        record["sha256"] = raw_hash
    html = root / "reports" / f"{DAY}.html"
    html.write_text(
        '<html><title>Fixed current daily fixture</title>'
        '<section id="simulation"><h2>模拟盘持仓情况</h2>'
        '<p>未接入</p></section></html>', encoding="utf-8"
    )
    html.chmod(0o600)
    verification = {
        "report_date": DAY,
        "revision": "v02",
        "status": "reader_verified",
        "source": {"commit": RELEASE},
        "cutoff": PREOPEN.isoformat(),
        "report_sha256": sha256(html.read_bytes()).hexdigest(),
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"), True
        ),
    }
    for field, name, body in (
        ("projection_sha256", "reader-projection.json", data),
        ("selection_sha256", "selection-evidence.json", selected),
        ("fees_sha256", "fees.json", {}),
    ):
        path = private_input(revision, name, body)
        verification[field] = sha256(path.read_bytes()).hexdigest()
    private_input(revision, "report-verification.json", verification)
    private_input(
        index, "latest-revision.json", {"report_date": DAY, "revision": "v02"}
    )

    state = home / ".config/trend-animals/daily-state"
    state.mkdir(mode=0o700, parents=True)
    prompt = (
        f"Initialize the scheduled daily session for {DAY} (Asia/Taipei). "
        f"Original immutable host launch ID: {NATIVE_LAUNCH}."
    )
    command = ["codex", "--no-daemon", "--cd", str(root), prompt]
    launch = {
        "day": DAY,
        "name": f"trend507-{DAY}",
        "tab": "official-tab",
        "terminal": "t1",
        "space": "official-space",
        "home": str(home),
        "root": str(root),
        "launch": NATIVE_LAUNCH,
        "created_ms": 123,
        "session": None,
        "argv": command,
    }
    private_input(state, f"{DAY}.launch.json", launch)
    private_input(
        state,
        f"{DAY}.upload.json",
        {
            "day": DAY,
            "launch": NATIVE_LAUNCH,
            "revision": "v02",
            # Projection of the current versioned host receipt. Legacy unbound
            # receipts are covered by the explicit upgrade-negative regression.
            "uploaded": True,
            "basename": f"{DAY}.html",
            "path": str(
                home
                / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
                / f"{DAY}.html"
            ),
            "sha256": verification["report_sha256"],
        },
    )
    transcripts = home / ".codex/sessions"
    transcripts.mkdir(parents=True)
    transcript = transcripts / f"rollout-{NATIVE_SESSION}.jsonl"
    transcript.write_text(
        "\n".join(
            map(
                paper_entry.encode,
                (
                    {
                        "type": "session_meta",
                        "payload": {"id": NATIVE_SESSION, "cwd": str(root)},
                    },
                    {
                        "type": "response_item",
                        "payload": {
                            "role": "user",
                            "content": [{"text": "# AGENTS.md instructions"}],
                        },
                    },
                    {
                        "type": "response_item",
                        "payload": {
                            "role": "user",
                            "content": [{"text": prompt}],
                        },
                    },
                ),
            )
        )
        + "\n",
        encoding="utf-8",
    )
    transcript.chmod(0o600)
    live = {
        "state": "live",
        "cwd": str(root),
        "created_ms": 123,
        "argv": command,
        "labels": {"herdr.tab": "official-tab", "herdr.space": "official-space"},
        "status": {"app": "codex", "state": "working"},
        "foreground": {"pid": os.getpid(), "name": "codex", "cwd": str(root)},
    }
    return root, live, upstream


def run_daily_plan(home, broker, now, live, monkeypatch, *, command=("plan",)):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    release_dir = home / ".config/trend-animals/skill-releases" / RELEASE
    monkeypatch.setattr(
        paper_authority,
        "__file__",
        str(release_dir / "services/trend_v3/src/trend_v3/paper_authority.py"),
    )
    monkeypatch.setattr(
        paper_authority, "native_terminal", lambda _home, _terminal: live
    )
    monkeypatch.setattr(paper_cli, "utc_now", lambda: now)
    monkeypatch.setattr(
        paper_cli,
        "FutuPaperBroker",
        lambda config, **options: FutuPaperBroker(config, sdk=broker, **options),
    )
    return paper_cli.main(["--session", NATIVE_SESSION, *command])


def scheduled_rollout(home):
    return home / f".codex/sessions/rollout-{NATIVE_SESSION}.jsonl"


def append_large_rollout(transcript):
    with transcript.open("a", encoding="utf-8") as stream:
        stream.write('{"type":"event_msg","payload":{"type":"task_started"}}\n')
        for index in range(65):
            payload = {
                "type": "function_call_output",
                "call_id": f"call-{index}",
                "output": "private fixture screenshot data\n" * 32_000,
            }
            stream.write(
                paper_entry.encode({"type": "response_item", "payload": payload}) + "\n"
            )
    assert transcript.stat().st_size > 64_000_000


def held_rollout_window(home, live, start):
    live["created_ms"] = int(start.timestamp() * 1000)
    state = home / ".config/trend-animals/daily-state"
    path = state / f"{DAY}.launch.json"
    launch = json.loads(path.read_bytes()) | {
        "created_ms": live["created_ms"], "session": NATIVE_SESSION,
    }
    private_input(state, path.name, launch)
    window = {
        "schema": "trend-v3-held-window/v1",
        "report_date": DAY,
        "source_revision": "v02",
        "source_release": RELEASE,
        "session": NATIVE_SESSION,
        "launch": launch,
    }
    return private_input(state, "held-exit-window.json", window)


def test_over_64mb_legitimate_transcript_passes_scope_window_and_tail_consumers(
    tmp_path, monkeypatch, capsys,
):
    home = tmp_path.resolve()
    data, _ = report("ABC")
    root, live, _ = daily_reader(home, data)
    taipei = ZoneInfo("Asia/Taipei")
    start = datetime(2026, 11, 23, 16, tzinfo=taipei)
    window = held_rollout_window(home, live, start)
    sdk = PlanningOpenD()
    assert run_daily_plan(home, sdk, PREOPEN, live, monkeypatch) == 0
    initial_plan = json.loads(capsys.readouterr().out)

    rollout = scheduled_rollout(home)
    append_large_rollout(rollout)
    shown_at = PREOPEN + timedelta(seconds=1)
    approved_at = PREOPEN + timedelta(seconds=2)
    trade_at = PREOPEN + timedelta(seconds=4)
    now = PREOPEN + timedelta(seconds=5)
    show_plan(home, initial_plan, shown_at)
    tab_record(home, "user", "确认全部", approved_at)
    holdings = {
        "schema": "trend-v3-manual-holdings.v1",
        "strategy": "trend-v3",
        "environment": "SIMULATE",
        "date": DAY,
        "report_version": "v02",
        "account": "manual-crypto",
        "positions": [{
            "code": "BTC", "market": "CRYPTO", "product": "crypto", "currency": "USD",
            "quantity": "0.025", "average_entry": "64000", "unrealized_pnl": None,
        }],
    }
    snapshot = private_input(root, "manual.json", holdings)
    tab_record(
        home, "user", "模拟持仓 " + paper_entry.encode(holdings),
        PREOPEN + timedelta(seconds=3),
    )
    operator = "请手工记一笔已成交的模拟期货，CN EX2703 开多 1 手"
    tab_record(home, "user", operator, trade_at)
    with rollout.open("a", encoding="utf-8") as stream:
        stream.write('{"type":"event_msg","payload":{"type":"task_complete"}}\n')

    scope = paper_authority.scheduled_scope(home, root, DAY, NATIVE_SESSION)
    assert scope == {
        "owner": "official-tab", "id": NATIVE_SESSION, "date": DAY,
        "kind": "scheduled", "launch": NATIVE_LAUNCH, "author": "scheduled_tab_user",
    }
    assert paper_held_window.verified_window(
        json.loads(window.read_bytes()), DAY, "v02", RELEASE, current=True, root=root,
    ) == start
    assert paper_cli.main(["--session", NATIVE_SESSION, "plan"]) == 0
    repeated_plan = json.loads(capsys.readouterr().out)
    (line,) = repeated_plan["lines"]
    assert (line["code"], line["quantity"], line["order_type"]) == (
        "US.ABC", 100, "MARKET",
    )
    assert repeated_plan["execution"] == "awaiting_scheduled_tab_approval"
    assert repeated_plan["id"] == initial_plan["id"]
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    service = paper_entry.PaperEntry(database, paper_cli.OfflineBroker(), scope)
    plan, created = service.current_plan(repeated_plan["id"])
    reply, holdings_reply, trade_reply = paper_authority.transcript_replies(
        home, root, scope, plan, created, now,
    )
    assert holdings_reply is trade_reply is None
    assert reply["decision"] == "approve"
    assert reply["plan"] == initial_plan["id"]
    assert (reply["owner"], reply["session"]) == ("official-tab", NATIVE_SESSION)
    assert (reply["delivered_at"], reply["at"]) == (
        shown_at.isoformat(), approved_at.isoformat(),
    )
    assert reply["items"] == [{
        "item": line["item"], "quantity": 100, "open": OPEN.isoformat(),
    }]

    before = (list(sdk.calls), list(sdk.quote_calls))
    monkeypatch.setattr(paper_cli, "utc_now", lambda: now)
    assert paper_cli.main(
        ["--session", NATIVE_SESSION, "manual-holdings", str(snapshot)]
    ) == 0
    assert json.loads(capsys.readouterr().out) == {"recorded": True}
    assert "0.025 BTC" in (root / "reports" / f"{DAY}.html").read_text()
    assert (sdk.calls, sdk.quote_calls) == before
    assert sdk.writes == []

    receipt = manual_trade.record(root, home, {
        "environment": "SIMULATE", "market": "CN", "contract": "EX2703",
        "direction": "long", "unit": "手", "action": "open",
        "trade_day": DAY, "quantity": 1,
        "source": {
            "session": NATIVE_SESSION, "cwd": str(root), "at": trade_at.isoformat(),
            "text_sha256": sha256(operator.encode()).hexdigest(),
        },
    }, now)
    (position,) = manual_trade.read_snapshot(root, DAY, now)["positions"]
    assert (position["code"], position["quantity"], position["round_id"]) == (
        "CN.EX2703", 1, receipt["round_id"],
    )

    service_root = Path(__file__).resolve().parents[1]
    monkeypatch.setitem(
        sys.modules, "daily_lifecycle",
        SimpleNamespace(cleanup_old_tabs=None, record_launch=None),
    )
    monkeypatch.setitem(
        sys.modules, "daily_release",
        SimpleNamespace(
            PIN=RELEASE, SERVICE_ROOT=service_root, SPACE_ID="official-space",
        ),
    )
    host = service_root / "host"
    monkeypatch.syspath_prepend(str(host))
    spec = importlib.util.spec_from_file_location(
        "large_rollout_launcher", host / "run-daily.py",
    )
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)
    assert launcher.idle_transcript(
        paper_authority.session_records(home, NATIVE_SESSION, root)
    ) is True


@pytest.mark.parametrize(("violation", "error_type", "message"), [
    ("group-writable", PermissionError,
     "paper input ownership, type or permissions do not match"),
    ("writable-directory", PermissionError,
     "native transcript directory is not owner-controlled"),
    ("symlink", OSError, None),
    ("hardlink", PermissionError,
     "paper input ownership, type or permissions do not match"),
    ("wrong-launch", ValueError,
     "native scheduled tab or original launch prompt is unverified"),
    ("bad-meta", ValueError,
     "native scheduled tab or original launch prompt is unverified"),
    ("duplicate", ValueError,
     "native scheduled tab or original launch prompt is unverified"),
])
def test_over_64mb_transcript_still_rejects_security_and_launch_violations(
    tmp_path, monkeypatch, violation, error_type, message,
):
    home = tmp_path.resolve()
    data, _ = report("ABC")
    root, live, _ = daily_files(home, data)
    rollout = scheduled_rollout(home)
    original = rollout.read_text().splitlines()
    if violation == "bad-meta":
        original[0] = '{"type":"session_meta","payload":[]}'
    if violation == "wrong-launch":
        original[-1] = original[-1].replace(NATIVE_LAUNCH, "9" * 32)
    rollout.write_text("\n".join(original) + "\n")
    append_large_rollout(rollout)
    if violation == "group-writable":
        rollout.chmod(0o664)
    if violation == "writable-directory":
        rollout.parent.chmod(0o775)
    if violation == "symlink":
        target = rollout.rename(home / "other.jsonl")
        rollout.symlink_to(target)
    if violation == "hardlink":
        os.link(rollout, home / "other.jsonl")
    if violation == "duplicate":
        duplicate = rollout.with_name(f"second-{NATIVE_SESSION}.jsonl")
        duplicate.write_text("\n".join(original) + "\n")
        duplicate.chmod(0o600)

    monkeypatch.setattr(paper_authority, "native_terminal", lambda *_: live)
    with pytest.raises(error_type) as rejected:
        paper_authority.scheduled_scope(home, root, DAY, NATIVE_SESSION)
    assert type(rejected.value) is error_type
    if message is not None:
        assert str(rejected.value) == message
    sdk = PlanningOpenD()
    with pytest.raises(SystemExit) as exited:
        run_daily_plan(home, sdk, PREOPEN, live, monkeypatch)
    assert exited.value.code == 2
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


@pytest.mark.parametrize("boundary", ["private", "transcript", "line", "growth"])
def test_oversized_private_bytes_and_transcript_report_distinguishable_size_errors(
    tmp_path, monkeypatch, capsys, boundary,
):
    home = tmp_path.resolve()
    if boundary == "private":
        path = home / "private-input"
        path.write_bytes(b"x" * 129)
        path.chmod(0o600)
        with pytest.raises(ValueError) as rejected:
            paper_authority.private_bytes(path, limit=128)
        assert str(rejected.value) == "paper input exceeds the supported size"
        return

    data, _ = report("ABC")
    root, live, _ = daily_files(home, data)
    start = datetime(2026, 11, 23, 16, tzinfo=ZoneInfo("Asia/Taipei"))
    window = held_rollout_window(home, live, start)
    rollout = scheduled_rollout(home)
    transcript_error = "native session transcript exceeds the supported size"
    line_error = "native session transcript line exceeds the supported size"

    if boundary == "growth":
        monkeypatch.setattr(
            paper_authority, "SESSION_TRANSCRIPT_MAX_BYTES", rollout.stat().st_size,
        )
        records = paper_authority.session_records(home, NATIVE_SESSION, root)
        assert next(records)["payload"]["content"] == [
            {"text": "# AGENTS.md instructions"}
        ]
        with rollout.open("ab") as stream:
            stream.write(b'{"type":"event_msg","payload":{"type":"task_complete"}}\n')
        with pytest.raises(ValueError) as rejected:
            list(records)
        assert str(rejected.value) == transcript_error
        return

    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setattr(paper_authority, "native_terminal", lambda *_: live)
    if boundary == "transcript":
        with rollout.open("r+b") as stream:
            stream.truncate(1_000_000_001)
        with pytest.raises(ValueError) as rejected:
            paper_held_window.verified_window(
                json.loads(window.read_bytes()), DAY, "v02", RELEASE,
                current=True, root=root,
            )
        assert str(rejected.value) == transcript_error
        rollout.chmod(0o664)
        with pytest.raises(PermissionError) as insecure:
            paper_authority.scheduled_scope(home, root, DAY, NATIVE_SESSION)
        assert str(insecure.value) == (
            "paper input ownership, type or permissions do not match"
        )
        rollout.chmod(0o600)
        expected = transcript_error
    else:
        oversized_line = b'{"output":"' + b"x" * 32_000_000 + b'"}\n'
        with rollout.open("ab") as stream:
            stream.write(oversized_line)
        with pytest.raises(ValueError) as rejected:
            list(paper_authority.session_records(home, NATIVE_SESSION, root))
        assert str(rejected.value) == line_error
        rollout.write_bytes(oversized_line)
        expected = line_error

    with pytest.raises(ValueError) as rejected:
        paper_authority.scheduled_scope(home, root, DAY, NATIVE_SESSION)
    assert str(rejected.value) == expected
    sdk = PlanningOpenD()
    with pytest.raises(SystemExit) as exited:
        run_daily_plan(home, sdk, PREOPEN, live, monkeypatch)
    assert exited.value.code == 2
    assert capsys.readouterr().err == f"Paper planning stopped: {expected}.\n"
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


def test_original_tab_direct_parent_plans_without_process_listing(
    tmp_path, monkeypatch, capsys
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)
    live["foreground"]["pid"] = os.getppid()
    listings = []

    def deny_listing(*args, **kwargs):
        listings.append(args)
        raise PermissionError("process listing denied")

    monkeypatch.setattr(paper_authority.subprocess, "run", deny_listing)
    opend = PlanningOpenD()
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    planned = json.loads(capsys.readouterr().out)
    (line,) = planned["lines"]
    assert (line["code"], line["quantity"], line["order_type"]) == (
        "US.ABC",
        100,
        "MARKET",
    )
    assert planned["execution"] == "awaiting_scheduled_tab_approval"
    assert opend.quote_calls and opend.calls
    assert opend.writes == []
    assert listings == []


@pytest.mark.parametrize("caller", ["unrelated", "missing", "deeper-unavailable"])
@pytest.mark.parametrize(
    "command",
    [
        ("plan",),
        ("approve", "plan-id"),
        ("submit", "plan-id"),
        ("status",),
        ("reconcile", "plan-id"),
    ],
)
def test_original_tab_unavailable_ancestry_rejects_before_broker(
    tmp_path, monkeypatch, capsys, caller, command
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)
    live["foreground"]["pid"] = os.getppid() + 10_000_000
    if caller == "missing":
        live["foreground"].pop("pid")
    elif caller == "deeper-unavailable":
        monkeypatch.setattr(paper_authority.os, "getpid", lambda: 31_004)
        monkeypatch.setattr(paper_authority.os, "getppid", lambda: 31_000)
        live["foreground"]["pid"] = 31_001
    listings = []

    def deny_listing(*args, **kwargs):
        listings.append(args)
        raise PermissionError("process listing denied")

    def no_broker(**kwargs):
        pytest.fail("broker opened without proven original process ancestry")

    monkeypatch.setattr(paper_authority.subprocess, "run", deny_listing)
    opend = PlanningOpenD()
    monkeypatch.setattr(opend, "OpenQuoteContext", no_broker)
    monkeypatch.setattr(opend, "OpenSecTradeContext", no_broker)
    with pytest.raises(SystemExit) as stopped:
        run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch, command=command)
    assert stopped.value.code == 2
    assert "native scheduled tab or original launch prompt is unverified" in (
        capsys.readouterr().err
    )
    assert bool(listings) == (caller != "missing")
    assert opend.quote_calls == opend.calls == opend.writes == []


@pytest.mark.parametrize("guard", ["session", "launch"])
def test_original_tab_matching_parent_preserves_session_and_launch_guards(
    tmp_path, monkeypatch, capsys, guard
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)
    live["foreground"]["pid"] = os.getppid()
    if guard == "session":
        state = tmp_path / ".config/trend-animals/daily-state"
        launch = json.loads((state / f"{DAY}.launch.json").read_bytes())
        launch["session"] = "00000000-0000-0000-0000-000000000002"
        private_input(state, f"{DAY}.launch.json", launch)
        reason = "scheduled launch receipt does not match this day and session"
    else:
        transcript = tmp_path / f".codex/sessions/rollout-{NATIVE_SESSION}.jsonl"
        transcript.write_bytes(
            transcript.read_bytes().replace(NATIVE_LAUNCH.encode(), b"6" * 32)
        )
        reason = "native scheduled tab or original launch prompt is unverified"

    def no_listing(*args, **kwargs):
        pytest.fail("matching kernel parent should not need a process listing")

    def no_broker(**kwargs):
        pytest.fail("broker opened without matching session and launch")

    monkeypatch.setattr(paper_authority.subprocess, "run", no_listing)
    opend = PlanningOpenD()
    monkeypatch.setattr(opend, "OpenQuoteContext", no_broker)
    monkeypatch.setattr(opend, "OpenSecTradeContext", no_broker)
    with pytest.raises(SystemExit) as stopped:
        run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch)
    assert stopped.value.code == 2
    assert reason in capsys.readouterr().err
    assert opend.quote_calls == opend.calls == opend.writes == []


@pytest.mark.parametrize("related", [True, False])
def test_original_tab_deeper_ancestry_requires_traversal_proof(
    tmp_path, monkeypatch, capsys, related
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)
    live["foreground"]["pid"] = 31_002 if related else 31_003
    monkeypatch.setattr(paper_authority.os, "getpid", lambda: 31_004)
    monkeypatch.setattr(paper_authority.os, "getppid", lambda: 31_000)
    parents = {31_000: 31_001, 31_001: 31_002, 31_002: 1}

    def list_parent(command, **kwargs):
        assert command[:4] == ["/bin/ps", "-o", "ppid=", "-p"]
        return SimpleNamespace(stdout=str(parents[int(command[4])]).encode())

    monkeypatch.setattr(paper_authority.subprocess, "run", list_parent)
    opend = PlanningOpenD()
    if related:
        assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
        planned = json.loads(capsys.readouterr().out)
        (line,) = planned["lines"]
        assert (line["code"], line["quantity"]) == ("US.ABC", 100)
        assert planned["execution"] == "awaiting_scheduled_tab_approval"
    else:
        with pytest.raises(SystemExit) as stopped:
            run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch)
        assert stopped.value.code == 2
        assert "native scheduled tab or original launch prompt is unverified" in (
            capsys.readouterr().err
        )
        assert opend.quote_calls == opend.calls == []
    assert opend.writes == []


def update_selection(revision, selection):
    path = private_input(revision, "selection-evidence.json", selection)
    verification = revision / "report-verification.json"
    info = json.loads(verification.read_bytes())
    info["selection_sha256"] = sha256(path.read_bytes()).hexdigest()
    private_input(revision, verification.name, info)


def project_verified_no_signal(data):
    evidence = data["collection"]["evidence"]
    for index, asset in enumerate(data["long"][0]["direct"]):
        asset.update(watch_eligible=False, trend="温", signal_events=[])
        evidence[f"/long/0/direct/{index}/trend"]["value"] = "温"
        evidence[f"/long/0/direct/{index}/signal_events"]["value"] = []


def retain_verified_no_signal(selection, upstream):
    raw = json.loads(upstream.read_bytes())
    for row, record in zip(selection["instruments"], raw["data"], strict=True):
        row.update(
            current="温", labels="", state="核实后未触发", selected_new_position=False
        )
        record.update(trendTemperatureCurr="温", tickerLabels="")
    private_input(upstream.parent, upstream.name, raw)
    digest = sha256(upstream.read_bytes()).hexdigest()
    for record in selection["field_records"].values():
        record["sha256"] = digest


@pytest.mark.parametrize(
    ("dates", "mixed", "valid"),
    [
        ({"report_date": DAY}, False, True),
        ({"date": DAY}, True, True),
        ({"date": DAY, "report_date": DAY}, True, True),
        ({}, True, False),
        ({"date": DATA_DAY}, True, False),
        ({"date": DAY, "report_date": DATA_DAY}, True, False),
        ({"date": DAY, "report_date": None}, True, False),
        ({"date": DAY, "source": {"commit": "0" * 40}}, True, False),
    ],
)
def test_frozen_selection_date_variants_preserve_verified_report_identity(
    tmp_path, capsys, dates, mixed, valid
):
    data, _ = report(*(("ABC",) if mixed else ()))
    if mixed:
        data.pop("collection")
    root, _, _ = daily_files(tmp_path, data)
    revision = root / "reports/_evidence" / DAY / "v02"
    verification = revision / "report-verification.json"
    info = json.loads(verification.read_bytes())
    path = revision / "selection-evidence.json"
    selection = json.loads(path.read_bytes())
    selection.pop("report_date")
    selection.update(dates)
    selection["projection_sha256"] = info["projection_sha256"]
    if mixed:
        selection.pop("field_records")
        selection["field_sources"] = {}
        selection["new_positions"] = []
        selection["cutoff"] = info.pop("cutoff")
        private_input(revision, verification.name, info)
    update_selection(revision, selection)
    paths = [*revision.iterdir(), root / "reports" / f"{DAY}.html"]
    before = {file: file.read_bytes() for file in paths}
    args = ["rehearse", str(root), DAY, "v02", "--release", RELEASE]
    if valid:
        assert paper_cli.main(args) == 0
        planned = json.loads(capsys.readouterr().out)
        assert (planned["date"], planned["report_version"]) == (DAY, "v02")
        assert planned["lines"] == []
        assert planned["broker_io"] == planned["order_writes"] == 0
        with pytest.raises(SystemExit) as stopped:
            paper_cli.main([*args[:-1], "0" * 40])
        assert stopped.value.code == 2
        assert "does not match its verification" in capsys.readouterr().err
    else:
        with pytest.raises(SystemExit) as stopped:
            paper_cli.main(args)
        assert stopped.value.code == 2
        assert "does not match" in capsys.readouterr().err
    assert {file: file.read_bytes() for file in paths} == before


@pytest.mark.parametrize(
    ("gap", "reason"),
    [
        (None, None),
        ("board", "board_unverified"),
        ("coverage", "coverage_unverified"),
        ("references", "signal_unverified"),
        ("eligibility", "eligibility_unverified"),
        ("verified_negative", "verified_no_signal"),
    ],
)
def test_legacy_evidence_gap_is_visible_without_broker_calls(
    tmp_path, monkeypatch, capsys, gap, reason
):
    data, _ = report(*(("ABC",) if gap not in (None, "coverage") else ()))
    add_verified_empty_board_seats(data)
    if gap == "board":
        data.pop("collection")
    if gap == "coverage":
        data["long"][0].pop("coverage")
    if gap == "eligibility":
        data["long"][0]["direct"][0].pop("watch_eligible")
    if gap == "verified_negative":
        project_verified_no_signal(data)
    root, live, upstream = daily_files(tmp_path, data)
    revision = root / "reports/_evidence" / DAY / "v02"
    if gap:
        selection = json.loads((revision / "selection-evidence.json").read_bytes())
        selection["date"] = selection.pop("report_date")
        if gap == "references":
            selection.pop("field_records")
            selection["field_sources"] = {}
        if gap == "verified_negative":
            retain_verified_no_signal(selection, upstream)
        update_selection(revision, selection)

    opend = PlanningOpenD()

    def unexpected_connection(**_):
        pytest.fail("inconclusive or empty trend evidence must not open OpenD")

    opend.OpenQuoteContext = opend.OpenSecTradeContext = unexpected_connection
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["lines"] == []
    empty = gap in (None, "verified_negative")
    assert plan["execution"] == (
        "verified_no_candidates" if empty else "evidence_incomplete"
    )
    assert {item["reason"] for item in plan["skipped"]} == (
        {reason} if reason else set()
    )
    assert "approve_all" not in plan
    assert opend.quote_calls == opend.calls == opend.writes == []


@pytest.mark.parametrize(
    ("membership", "positive", "execution"),
    [
        ("missing", False, "evidence_incomplete"),
        ("complete", False, "verified_no_candidates"),
        ("missing", True, "awaiting_scheduled_tab_approval"),
        ("duplicate", False, "evidence_incomplete"),
        ("malformed", False, "evidence_incomplete"),
    ],
)
def test_partially_represented_members_keep_empty_plan_unverified(
    tmp_path, monkeypatch, capsys, membership, positive, execution
):
    data, _ = report("ABC", "XYZ")
    (group,) = data["long"]
    add_verified_empty_board_seats(data)
    if membership != "complete":
        second = group["direct"].pop()
        if membership == "duplicate":
            group["searchable"] = [second, deepcopy(second)]
            group["coverage"]["instrument_ids"].append("XYZ")
        if membership == "malformed":
            group["related"] = [None]
    if not positive:
        project_verified_no_signal(data)
    root, live, upstream = daily_files(tmp_path, data)
    if not positive:
        revision = root / "reports/_evidence" / DAY / "v02"
        selection = json.loads((revision / "selection-evidence.json").read_bytes())
        retain_verified_no_signal(selection, upstream)
        update_selection(revision, selection)

    opend = PlanningOpenD()
    if not positive:

        def unexpected_connection(**_):
            pytest.fail("an empty plan must not connect to OpenD")

        opend.OpenQuoteContext = opend.OpenSecTradeContext = unexpected_connection
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["execution"] == execution
    if positive:
        (line,) = plan["lines"]
        assert (line["code"], line["quantity"]) == ("US.ABC", 100)
    else:
        assert plan["lines"] == []
        assert "approve_all" not in plan
        assert opend.quote_calls == opend.calls == []
        expected_codes = {"ABC", "XYZ"} if membership == "complete" else {"ABC"}
        assert {
            entry["code"]
            for entry in plan["skipped"]
            if entry["reason"] == "verified_no_signal"
        } == expected_codes
    assert sum(
        entry["reason"] == "coverage_unverified" for entry in plan["skipped"]
    ) == (0 if membership == "complete" else 1)
    assert opend.writes == []


def add_verified_empty_board_seats(data):
    evidence = data["collection"]["evidence"]
    for direction in ("long", "short"):
        groups = data.setdefault(direction, [])
        for seat in (1, 2):
            if any(group["seat"] == seat for group in groups):
                continue
            group = {
                "seat": seat,
                "name": f"{direction} control group {seat}",
                "board_strength": 80 - seat,
                "coverage": {"state": "complete", "instrument_ids": []},
                "direct": [],
            }
            index = len(groups)
            groups.append(group)
            for name in ("board_strength", "coverage"):
                evidence[f"/{direction}/{index}/{name}"] = receipt(
                    group["name"], group[name], market="BOARD", kind=None
                )


@pytest.mark.parametrize(
    ("gap", "positive", "missing_seats"),
    [
        ("side", False, {("short", 1), ("short", 2)}),
        ("seat", False, {("long", 2)}),
        ("duplicate", False, {("long", 2)}),
        ("identity", False, {("long", 2)}),
        ("withdrawn", False, {("long", 2)}),
        ("side", True, {("short", 1), ("short", 2)}),
        (None, False, set()),
    ],
)
def test_missing_required_seat_keeps_empty_plan_unverified(
    tmp_path, monkeypatch, capsys, gap, positive, missing_seats
):
    data, _ = report("ABC")
    add_verified_empty_board_seats(data)
    evidence = data["collection"]["evidence"]
    asset = data["long"][0]["direct"][0]
    if not positive:
        project_verified_no_signal(data)
        asset.pop("strength")
        evidence.pop("/long/0/direct/0/strength")

    if gap == "side":
        data.pop("short")
    elif gap == "seat":
        data["long"].pop()
    elif gap == "duplicate":
        data["long"].append(deepcopy(data["long"][1]))
        for field in ("board_strength", "coverage"):
            evidence[f"/long/2/{field}"] = deepcopy(evidence[f"/long/1/{field}"])
    elif gap == "identity":
        data["long"][1].pop("name")
    elif gap == "withdrawn":
        evidence["/long/1/board_strength"]["state"] = "withdrawn"

    root, live, upstream = daily_files(tmp_path, data)
    opend = PlanningOpenD()
    if not positive:
        revision = root / "reports/_evidence" / DAY / "v02"
        selection = json.loads((revision / "selection-evidence.json").read_bytes())
        retain_verified_no_signal(selection, upstream)
        update_selection(revision, selection)

        def unexpected_connection(**_):
            pytest.fail("an empty plan must not connect to OpenD")

        opend.OpenQuoteContext = opend.OpenSecTradeContext = unexpected_connection
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    if positive:
        assert plan["execution"] == "awaiting_scheduled_tab_approval"
        (line,) = plan["lines"]
        assert (line["code"], line["quantity"]) == ("US.ABC", 100)
    else:
        status = "evidence_incomplete" if missing_seats else "verified_no_candidates"
        assert plan["execution"] == status
        assert plan["lines"] == opend.quote_calls == opend.calls == []
        assert "approve_all" not in plan
        assert {"code": "ABC", "reason": "verified_no_signal"} in plan["skipped"]
    assert {
        (item.get("direction"), item.get("seat"))
        for item in plan["skipped"]
        if item["reason"] == "board_seat_unverified"
    } == missing_seats
    assert opend.writes == []


def pending_daily_evidence(tmp_path):
    data, _ = report("ABC")
    add_verified_empty_board_seats(data)
    data["collection"]["target_evidence"]["BOARD"] = {
        "state": "verified",
        "kind": "continuous",
        "report_date": DAY,
        "basis_date": DATA_DAY,
        "source": "original board receipt",
    }
    root, live, upstream = daily_files(tmp_path, data)
    revision = root / "reports/_evidence" / DAY / "v02"
    revision.chmod(0o700)
    verified = revision / "report-verification.json"
    info = json.loads(verified.read_bytes())
    verified.unlink()
    final = revision / "selection-evidence.json"
    draft = json.loads(final.read_bytes())
    final.unlink()
    draft["date"] = draft.pop("report_date")
    draft["cutoff"] = PREOPEN.isoformat()
    record = draft.pop("field_records")["ABC"]
    draft["field_sources"] = {
        "ABC": {
            "path": upstream.name,
            "sha256": record["sha256"],
            "location": record["location"],
            "version": "v1",
            "record": json.loads(upstream.read_bytes())["data"][0],
        }
    }
    private_input(revision, "selection-draft.json", draft)
    return root, live, upstream, revision, info


def test_daily_producer_verified_signal_reaches_preopen_plan(
    tmp_path, monkeypatch, capsys
):
    root, live, upstream, revision, info = pending_daily_evidence(tmp_path)
    args = ["prepare-report-evidence", str(root), DAY, "v02", "--release", RELEASE]
    inputs = (
        upstream,
        revision / "selection-draft.json",
        revision / "reader-projection.json",
        root / "reports" / f"{DAY}.html",
    )
    original = {file: file.read_bytes() for file in inputs}
    assert paper_cli.main(args) == 0
    receipt = json.loads(capsys.readouterr().out)
    final = revision / "selection-evidence.json"
    canonical_bytes = final.read_bytes()
    canonical = json.loads(canonical_bytes)
    assert canonical["schema"] == "trend-v3-paper-evidence/v1"
    assert (canonical["report_date"], canonical["revision"]) == (DAY, "v02")
    assert canonical["source"]["commit"] == RELEASE
    assert canonical["projection_sha256"] == info["projection_sha256"]
    assert receipt["selection_sha256"] == sha256(canonical_bytes).hexdigest()
    assert final.stat().st_mode & 0o777 == 0o600
    info["selection_sha256"] = receipt["selection_sha256"]
    private_input(revision, "report-verification.json", info)

    opend = PlanningOpenD()
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    (line,) = plan["lines"]
    assert (line["code"], line["quantity"], line["reference_price"]) == (
        "US.ABC",
        100,
        "20",
    )
    assert line["direction"] == "long" and line["signal"] == "温转热"
    assert opend.writes == []
    with pytest.raises(SystemExit) as stopped:
        paper_cli.main(args)
    assert stopped.value.code == 2
    assert final.read_bytes() == canonical_bytes
    reader = root / "reports" / f"{DAY}.html"
    assert {file: file.read_bytes() for file in inputs if file != reader} == {
        file: raw for file, raw in original.items() if file != reader
    }
    assert (revision / "reader-original.html").read_bytes() == original[reader]


@pytest.mark.parametrize(
    ("conflict", "reason"),
    [
        ("digest", "raw_signal_unverified"),
        ("source", "raw_signal_unverified"),
        ("identity", "signal_unverified"),
        ("raw_version", "signal_unverified"),
        ("raw_value", "raw_signal_unverified"),
        ("membership_version", "membership_unverified"),
        ("board_date", "board_unverified"),
        ("board_target", "board_unverified"),
        ("instrument_target", "data_date_unverified"),
    ],
)
def test_conflicting_raw_field_or_identity_prevents_opening(
    tmp_path, monkeypatch, capsys, conflict, reason
):
    root, live, _, revision, info = pending_daily_evidence(tmp_path)
    draft = json.loads((revision / "selection-draft.json").read_bytes())
    data = json.loads((revision / "reader-projection.json").read_bytes())
    raw = draft["field_sources"]["ABC"]
    collection = data["collection"]
    if conflict == "digest":
        raw["sha256"] = "1" * 64
    elif conflict == "source":
        raw["path"] = "../another-source.json"
    elif conflict == "identity":
        raw["record"]["tmId"] = "other"
    elif conflict == "raw_version":
        raw["version"] = "other"
    elif conflict == "raw_value":
        raw["record"]["trendTemperatureCurr"] = "寒"
    elif conflict == "membership_version":
        collection["evidence"]["/long/0/coverage"]["version"] = "other"
    elif conflict == "board_date":
        draft["board"] = {"board_date": DAY, "edition": data["board_version"]}
    elif conflict == "board_target":
        collection["target_evidence"]["BOARD"]["report_date"] = DATA_DAY
    else:
        collection["target_evidence"]["US"]["report_date"] = DATA_DAY
    projection = private_input(revision, "reader-projection.json", data)
    private_input(revision, "selection-draft.json", draft)

    assert (
        paper_cli.main(
            ["prepare-report-evidence", str(root), DAY, "v02", "--release", RELEASE]
        )
        == 0
    )
    receipt = json.loads(capsys.readouterr().out)
    info["projection_sha256"] = sha256(projection.read_bytes()).hexdigest()
    info["selection_sha256"] = receipt["selection_sha256"]
    private_input(revision, "report-verification.json", info)

    opend = PlanningOpenD()
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["lines"] == []
    assert plan["execution"] == "evidence_incomplete"
    assert {item["reason"] for item in plan["skipped"]} == {reason}
    assert opend.quote_calls == opend.calls == opend.writes == []


def test_daily_cli_plans_from_host_receipt_and_retained_sources(
    tmp_path, monkeypatch, capsys
):
    data, _ = report("ABC")
    add_verified_empty_board_seats(data)
    root, live, upstream = daily_files(tmp_path, data)
    opend = PlanningOpenD()
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    planned = json.loads(capsys.readouterr().out)
    (line,) = planned["lines"]
    actual = (line["code"], line["quantity"], line["order_type"], line["opens_at"])
    assert actual == ("US.ABC", 100, "MARKET", OPEN.isoformat())
    assert planned["report_version"] == "v02"
    assert planned["execution"] == "awaiting_scheduled_tab_approval"
    assert "account" not in line
    assert opend.writes == []
    assert (root / "reports/_evidence/.paper-entry/state.sqlite3").is_file()

    opend.quote_calls.clear()
    opend.calls.clear()
    upstream.write_bytes(upstream.read_bytes().replace(b"ABC", b"OTHER"))
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    rejected = json.loads(capsys.readouterr().out)
    assert rejected["lines"] == []
    assert rejected["skipped"] == [{"code": "ABC", "reason": "raw_signal_unverified"}]
    assert opend.quote_calls == opend.calls == opend.writes == []

    live["labels"]["herdr.tab"] = "other-tab"
    with pytest.raises(SystemExit) as stopped:
        run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch)
    assert stopped.value.code == 2
    assert "original launch prompt is unverified" in capsys.readouterr().err
    assert opend.quote_calls == []


@pytest.mark.parametrize(
    ("day_type", "code", "reason"),
    [
        ("MORNING", "HK.00005", None),
        (None, None, "market_no_session"),
    ],
)
def test_daily_cli_hk_calendar_and_round_lot(
    tmp_path,
    monkeypatch,
    capsys,
    day_type,
    code,
    reason,
):
    data, _ = report("00005")
    replace_market(data, "HK", "HKD")
    add_verified_empty_board_seats(data)
    _, live, _ = daily_files(tmp_path, data)
    opend = PlanningOpenD(market="HK", day_type=day_type, lot=100)
    at = datetime.fromisoformat(f"{DAY}T09:20:00+08:00")
    assert run_daily_plan(tmp_path, opend, at, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert opend.writes == []
    if code is None:
        assert plan["lines"] == []
        assert plan["skipped"] == [{"code": "00005", "reason": reason}]
        assert [method for method, _ in opend.quote_calls] == ["calendar"]
    else:
        (line,) = plan["lines"]
        assert (line["code"], line["quantity"], line["currency"], line["opens_at"]) == (
            code,
            100,
            "HKD",
            f"{DAY}T09:30:00+08:00",
        )


def test_daily_cli_derives_verified_futures_multiplier_from_opend(
    tmp_path, monkeypatch, capsys
):
    data, _ = report("MESmain", product="future")
    metadata = {
        "code": "US.MES2612",
        "root": "MES",
        "delivery_month": "2026-12",
        "underlying": "MESmain",
        "as_of": DAY,
    }
    _, live, _ = daily_files(
        tmp_path,
        data,
        supplemental={
            "MESmain": {"brokerContract": metadata},
        },
    )

    class FutureAccount(PlanningOpenD):
        def get_acc_list(self):
            return 0, [
                {
                    "acc_id": 42,
                    "trd_env": "SIMULATE",
                    "acc_status": "ACTIVE",
                    "trdmarket_auth": ["FUTURES_SIMULATE_US"],
                    "sim_acc_type": "FUTURES",
                }
            ]

        def acctradinginfo_query(self, **params):
            return self.query("capacity", params, [{"max_cash_and_margin_buy": 6}])

    class FutureOpenD(PlanningOpenD):
        futures = FutureAccount()

        def get_acc_list(self):
            return 0, []

        def OpenFutureTradeContext(self, **address):
            return self.futures

        def get_stock_basicinfo(self, **params):
            status, rows = super().get_stock_basicinfo(**params)
            rows[0]["main_contract"] = False
            return status, rows

        def get_future_info(self, **params):
            return 0, [
                {
                    "code": params["code_list"][0],
                    "owner": "MESmain",
                    "size": "5",
                    "price_currency": "USD",
                    "trade_time": "09:30-16:00",
                    "time_zone": "America/New_York",
                    "last_trade_time": "2026-12-18 09:30:00",
                }
            ]

    broker = FutureOpenD()
    assert run_daily_plan(tmp_path, broker, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    (line,) = plan["lines"]
    assert (line["code"], line["quantity"], line["notional"]) == (
        "US.MES2612",
        6,
        "600",
    )
    assert broker.writes == broker.futures.writes == []


def test_daily_cli_flags_unverified_crypto_route_without_broker_access(
    tmp_path,
    monkeypatch,
    capsys,
):
    data, _ = report("BTC", product="spot")
    replace_market(data, "CRYPTO", "USD")
    add_verified_empty_board_seats(data)
    _, live, _ = daily_files(tmp_path, data)
    broker = PlanningOpenD()
    assert run_daily_plan(tmp_path, broker, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["lines"] == []
    assert plan["skipped"] == [{"code": "BTC", "reason": "crypto_route_unverified"}]
    assert broker.quote_calls == broker.calls == broker.writes == []


def test_daily_cli_plan_rehearses_subset_and_lost_ack_offline(
    tmp_path, monkeypatch, capsys
):
    data, _ = report("ABC", "XYZ")
    _, live, _ = daily_files(tmp_path, data)

    class LostAck(PlanningOpenD):
        def place_order(self, **params):
            super().place_order(**params)
            return -1, "lost synthetic acknowledgement"

    sdk = LostAck()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    assert [line["code"] for line in plan["lines"]] == ["US.ABC", "US.XYZ"]
    item = plan["lines"][0]["item"]
    clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", f"模拟批准 {plan['id']} {item}", clock.at)
    assert invoke("approve", plan["id"]) == 0
    capsys.readouterr()
    assert sdk.writes == []
    assert invoke("submit", plan["id"]) == 0
    submitted, _ = map(json.loads, capsys.readouterr().out.splitlines())
    assert [(row["code"], row["state"]) for row in submitted["results"]] == [
        ("US.ABC", "unknown"),
        ("US.XYZ", "skipped"),
    ]
    assert invoke("submit", plan["id"]) == 0
    capsys.readouterr()
    (placed,) = sdk.writes
    assert (placed["code"], placed["qty"], placed["trd_env"]) == (
        "US.ABC",
        100,
        "SIMULATE",
    )
    sdk.history = [
        placed
        | {
            "order_id": "synthetic-receipt",
            "order_status": "FILLED_ALL",
            "dealt_qty": 100,
        }
    ]
    clock.at += timedelta(seconds=10)
    assert invoke("reconcile", plan["id"]) == 0
    (confirmed,) = json.loads(capsys.readouterr().out)["results"]
    assert (confirmed["state"], confirmed["filled"], confirmed["remaining"]) == (
        "filled",
        100,
        0,
    )
    assert invoke("submit", plan["id"], "--retry-item", item) == 2
    assert len(sdk.writes) == 1


@pytest.mark.parametrize(
    "variant",
    [
        "host-modes",
        "group-writable",
        "other-writable",
        "writable-directory",
        "symlink",
        "wrong-launch",
        "duplicate",
        "readable-receipt",
    ],
)
def test_daily_cli_accepts_owner_controlled_native_transcript_only(
    tmp_path,
    monkeypatch,
    capsys,
    variant,
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)
    sessions = tmp_path / ".codex/sessions"
    (transcript,) = sessions.glob("*.jsonl")
    dated = sessions / "2026/11/24"
    dated.mkdir(parents=True)
    transcript = transcript.rename(dated / transcript.name)
    transcript.chmod(0o644)
    for directory in (sessions.parent, sessions, *reversed(dated.parents[:3]), dated):
        directory.chmod(0o755)

    if variant == "group-writable":
        transcript.chmod(0o664)
    elif variant == "other-writable":
        transcript.chmod(0o646)
    elif variant == "writable-directory":
        dated.parent.chmod(0o775)
    elif variant == "symlink":
        original = transcript.rename(dated / "unmatched.jsonl")
        transcript.symlink_to(original)
    elif variant == "wrong-launch":
        transcript.write_bytes(
            transcript.read_bytes().replace(
                NATIVE_LAUNCH.encode(),
                ("6" * 32).encode(),
            )
        )
    elif variant == "duplicate":
        duplicate = dated / f"other-{NATIVE_SESSION}.jsonl"
        duplicate.write_bytes(transcript.read_bytes())
        duplicate.chmod(0o644)
    elif variant == "readable-receipt":
        receipt = tmp_path / f".config/trend-animals/daily-state/{DAY}.launch.json"
        receipt.chmod(0o644)

    opend = PlanningOpenD()
    if variant == "host-modes":
        assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
        planned = json.loads(capsys.readouterr().out)
        (line,) = planned["lines"]
        assert (line["code"], line["quantity"]) == ("US.ABC", 100)
        assert not opend.writes
    else:
        with pytest.raises(SystemExit) as stopped:
            run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch)
        assert stopped.value.code == 2
        assert not opend.quote_calls
        assert not opend.calls
        assert not opend.writes


@pytest.mark.parametrize(
    ("basic_status", "snapshot_status", "security_status", "eligible"),
    [
        ("N/A", False, "NORMAL", True),
        ("N/A", False, "N/A", False),
        ("N/A", True, "NORMAL", False),
        (True, False, "NORMAL", False),
    ],
)
def test_daily_cli_requires_active_native_security_snapshot(
    tmp_path,
    monkeypatch,
    capsys,
    basic_status,
    snapshot_status,
    security_status,
    eligible,
):
    data, _ = report("AAPL")
    _, live, _ = daily_files(tmp_path, data)
    opend = PlanningOpenD()
    opend.basic_suspension = basic_status
    opend.snapshot_suspension = snapshot_status
    opend.security_status = security_status
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [line["code"] for line in plan["lines"]] == (["US.AAPL"] if eligible else [])
    assert opend.writes == []
    if not eligible:
        assert opend.calls == []


class NativeHKFutureOpenD(PlanningOpenD):
    def __init__(self):
        super().__init__(market="HK", lot=50)
        self.basic_suspension = "N/A"
        self.contract_owner = "HK.800000"
        self.contract_currency = "港币"
        self.trade_hours = "(09:15 - 12:00), (13:00 - 16:30), (17:00 - 03:00)"
        self.last_trade_time = "2026-11-27 16:00:00"

    def get_acc_list(self):
        return 0, []

    def OpenFutureTradeContext(self, **address):
        class FutureAccount(PlanningOpenD):
            def get_acc_list(self):
                return 0, [
                    {
                        "acc_id": 42,
                        "trd_env": "SIMULATE",
                        "acc_status": "ACTIVE",
                        "trdmarket_auth": ["FUTURES_SIMULATE_HK"],
                        "sim_acc_type": "FUTURES",
                    }
                ]

            def accinfo_query(self, **params):
                return self.query(
                    "funds",
                    params,
                    [
                        {
                            "currency": "HKD",
                            "total_assets": "100000000",
                            "available_funds": "3000000",
                        }
                    ],
                )

            def acctradinginfo_query(self, **params):
                return self.query("capacity", params, [{"max_cash_and_margin_buy": 10}])

        self.future_account = FutureAccount(market="HK")
        return self.future_account

    def get_stock_basicinfo(self, **params):
        status, rows = super().get_stock_basicinfo(**params)
        rows[0].update(main_contract=False, last_trade_time=self.last_trade_time)
        return status, rows

    def get_market_snapshot(self, **params):
        status, rows = super().get_market_snapshot(**params)
        rows[0].update(last_price="20000")
        return status, rows

    def get_future_info(self, **params):
        return 0, [
            {
                "code": params["code_list"][0],
                "owner": self.contract_owner,
                "type": "股指期货",
                "size": 50.0,
                "price_currency": self.contract_currency,
                "trade_time": self.trade_hours,
                "time_zone": "CCT",
            }
        ]


@pytest.mark.parametrize(
    ("variant", "reason"),
    [
        ("verified", None),
        ("afternoon-only", None),
        ("wrong-underlying", "future_underlying_unverified"),
        ("unknown-currency", "future_currency_unverified"),
        ("unknown-session", "future_session_unverified"),
        ("wrong-lot", "future_quantity_unit_unverified"),
        ("expired", "future_expiry_unverified"),
    ],
)
def test_daily_cli_native_hk_futures_prices_one_multiplier_per_contract(
    tmp_path,
    monkeypatch,
    capsys,
    variant,
    reason,
):
    data, _ = report("HSImain", product="future")
    replace_market(data, "HK", "HKD")
    add_verified_empty_board_seats(data)
    _, live, _ = daily_files(
        tmp_path,
        data,
        supplemental={
            "HSImain": {
                "brokerContract": {
                    "code": "HK.HSI2611",
                    "root": "HSI",
                    "delivery_month": "2026-11",
                    "underlying": "HSImain",
                    "broker_owner": "HK.800000",
                    "as_of": DAY,
                }
            }
        },
    )
    sdk = NativeHKFutureOpenD()
    if variant == "wrong-underlying":
        sdk.contract_owner = "HK.800001"
    elif variant == "unknown-currency":
        sdk.contract_currency = "N/A"
    elif variant == "unknown-session":
        sdk.trade_hours = "(17:00 - 03:00)"
    elif variant == "wrong-lot":
        sdk.snapshot_offset = 1
    elif variant == "expired":
        sdk.last_trade_time = f"{DATA_DAY} 16:00:00"
    elif variant == "afternoon-only":
        sdk.day_type = "AFTERNOON"
    at = datetime.fromisoformat(f"{DAY}T09:08:00+08:00")
    assert run_daily_plan(tmp_path, sdk, at, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert sdk.writes == []
    if reason:
        assert plan["lines"] == []
        assert plan["skipped"] == [{"code": "HSImain", "reason": reason}]
        return
    (line,) = plan["lines"]
    assert (line["code"], line["quantity"], line["currency"]) == (
        "HK.HSI2611",
        2,
        "HKD",
    )
    expected_open = "13:00" if variant == "afternoon-only" else "09:15"
    assert line["opens_at"] == f"{DAY}T{expected_open}:00+08:00"
    assert line["notional"] == "2000000.0"
    assert sdk.future_account.writes == []


@pytest.mark.parametrize(
    ("market", "currency", "api_currency", "symbol"),
    [
        ("US", "USD", "USD", "US.AAPL"),
        ("HK", "HKD", "HKD", "HK.00700"),
        ("CN", "CNY", "CNH", "SH.600000"),
    ],
)
@pytest.mark.parametrize("power", [None, 0, -1, 1, 750, 100000, "NaN"])
def test_futu_native_stock_account_funds_are_cash_limited(
    market,
    currency,
    api_currency,
    symbol,
    power,
):
    class NativeStockFunds(PlanningOpenD):
        reported_currency = "N/A"
        funds_override = {}

        def accinfo_query(self, **params):
            assert params["currency"] == api_currency
            return self.query(
                "funds",
                params,
                [
                    {
                        "currency": self.reported_currency,
                        "available_funds": "N/A",
                        "net_cash_power": "N/A",
                        "total_assets": 100000,
                        "cash": 1100,
                        "frozen_cash": 100,
                        **({"power": power} if power is not None else {}),
                        **self.funds_override,
                    }
                ],
            )

        def position_list_query(self, **params):
            assert params["currency"] == api_currency
            return self.query(
                "positions",
                params,
                [
                    {
                        "acc_id": 42,
                        "code": symbol,
                        "currency": api_currency,
                        "market_val": 200,
                        "qty": 2,
                    }
                ],
            )

    opend = NativeStockFunds(market=market)
    config = paper_settings()
    config["accounts"]["paper-us"].update(trade_market=market, currency=currency)
    broker = FutuPaperBroker(config, sdk=opend)
    funds = broker.snapshot()["paper-us"]
    assert (funds["currency"], funds["net_value"], funds["available"]) == (
        currency,
        100000,
        1000,
    )
    assert funds["positions"][0]["currency"] == currency
    opend.reported_currency = "JPY"
    with pytest.raises(BrokerUnavailable, match="simulation account balance currency"):
        broker.snapshot()
    opend.reported_currency = "N/A"
    # Invalid cash/holds remain unknown; overdrawn cash cannot become credit.
    for override in (
        {"cash": None}, {"cash": "NaN"}, {"cash": "Infinity"},
        {"frozen_cash": None}, {"frozen_cash": "NaN"},
        {"frozen_cash": "Infinity"}, {"frozen_cash": -1},
    ):
        opend.funds_override = override
        with pytest.raises(BrokerUnavailable, match="usable cash is unverified"):
            broker.snapshot()
    for override in ({"cash": -1}, {"frozen_cash": 1200}):
        opend.funds_override = override
        assert broker.snapshot()["paper-us"]["available"] == 0
    # Explicit denominated balances keep their existing, separate meanings.
    opend.reported_currency = currency
    opend.funds_override = {"available_funds": 123, "power": 0}
    assert broker.snapshot()["paper-us"]["available"] == 123
    opend.funds_override = {"net_cash_power": 456, "power": 0}
    assert broker.snapshot()["paper-us"]["available"] == 456
    assert opend.writes == []


@pytest.mark.parametrize("mixed_currency", [False, True])
def test_daily_cli_uses_native_cash_and_never_guesses_fx(
    tmp_path,
    monkeypatch,
    capsys,
    mixed_currency,
):
    data, _ = report("AAPL")
    _, live, _ = daily_files(tmp_path, data)

    class NativeOpenD(PlanningOpenD):
        def get_acc_list(self):
            markets = (("US", 42), ("HK", 43)) if mixed_currency else (("US", 42),)
            return 0, [
                {
                    "acc_id": account,
                    "trd_env": "SIMULATE",
                    "acc_status": "ACTIVE",
                    "trdmarket_auth": [market],
                    "sim_acc_type": "STOCK",
                    "acc_type": "CASH",
                }
                for market, account in markets
            ]

        def query(self, kind, params, rows):
            assert params["trd_env"] == "SIMULATE"
            assert params["acc_id"] in {42, 43}
            self.calls.append((kind, params))
            return 0, rows

        def accinfo_query(self, **params):
            return self.query(
                "funds",
                params,
                [
                    {
                        "currency": "N/A",
                        "available_funds": "N/A",
                        "net_cash_power": "N/A",
                        "total_assets": 100000,
                        "cash": 1100,
                        "frozen_cash": 100,
                        "power": 750,
                    }
                ],
            )

        def acctradinginfo_query(self, **params):
            return self.query("capacity", params, [{"max_cash_buy": 30}])

    sdk = NativeOpenD()
    assert run_daily_plan(tmp_path, sdk, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert sdk.writes == []
    (line,) = plan["lines"]
    assert (line["code"], line["quantity"], line["notional"]) == (
        "US.AAPL",
        30,
        "600",
    )
    assert [kind for kind, _ in sdk.calls].count("funds") == (
        2 if mixed_currency else 1
    )
    assert any(kind == "capacity" for kind, _ in sdk.calls)
    assert not any(
        code.startswith("FX.")
        for _, args in sdk.quote_calls
        for code in args.get("code_list", [])
    )


def tab_record(
    home,
    role,
    content,
    at,
    *,
    phase=None,
    kind="response_item",
    recipient=None,
    include_id=True,
):
    (transcript,) = (home / ".codex/sessions").rglob(f"*{NATIVE_SESSION}.jsonl")
    identifier = f"fixture-message-{len(transcript.read_bytes().splitlines())}"
    item = {
        "type": "message",
        "role": role,
        "content": [
            {"type": "input_text" if role == "user" else "output_text", "text": content}
        ],
    }
    if include_id:
        item["id"] = identifier
    if phase:
        item["phase"] = phase
    if recipient:
        item["recipient"] = recipient
    record = {"type": kind, "timestamp": at.isoformat(), "payload": item}
    with transcript.open("a", encoding="utf-8") as stream:
        stream.write(paper_entry.encode(record) + "\n")


def tab_cli(home, monkeypatch, sdk, live, *, start=PREOPEN):
    clock = SimpleNamespace(at=start)

    def invoke(*args):
        return paper_cli.main(
            ["--session", NATIVE_SESSION, "--report-date", DAY, *args]
        )

    def wait(seconds):
        clock.at += timedelta(seconds=seconds)

    monkeypatch.setattr(paper_cli, "sleep_open", wait, raising=False)
    run_daily_plan(home, sdk, start, live, monkeypatch)
    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)
    return clock, invoke


def show_plan(home, plan, when):
    tab_record(home, "assistant", plan["delivery"], when, phase="final_answer")


@pytest.mark.parametrize(
    ("display", "reply", "authorized"),
    [
        ("{card}", "同意", True),
        ("```\n{card}\n```", "同意", True),
        ("```text\n{card}\n```", "同意", True),
        ("```plaintext\n{card}\n```", "同意", True),
        (" \n  ~~~~ txt \t\n{card}\n ~~~~~\t\n ", "同意", True),
        ("  ```text\n{two_spaces}\n  ```", "同意", True),
        ("{four_spaces}", "同意", True),
        ("```text/plain\n{card}\n```", "同意", True),
        ('```text title="计划"\n{card}\n```', "同意", True),
        ("  ~~~\tplain note=`两地`\r\n{crlf_indent}\r\n ~~~~", "同意", True),
        ("```text\r\n{crlf}\r\n```", "同意", True),
        ("```text\r{cr}\r```", "同意", True),
        ("   ~~~ text\n{mixed_indent}\n ~~~", "确认第1项", True),
        ("\n{tabs}\n\t", "同意", True),
        ("````text\n{card}\n```", "同意", False),
        ("```text\n{card}\n~~~", "同意", False),
        ("```text\n{card}", "同意", True),
        ("```text\n{card}\n```\n\n```\n别的话题\n```", "同意", False),
        ("```text\n{changed_card}\n```", "同意", False),
        ('```text title="`计划`"\n{card}\n```', "同意", False),
        ('~~~text title="计划"\n{card}', "同意", True),
        ("  ~~~text\r\n{crlf_indent}\r\n", "同意", True),
        ("```text\n{truncated_card}", "同意", False),
        ("```text\n{card}\n", "同意", True),
        ("```text\n{card}\n\n", "同意", False),
        ("```text\n{card}\n```text", "同意", False),
        ("```text\n{card}\n换个字号？", "同意", False),
        ("```text\n{card}\n```\n换个字号？\n```", "同意", False),
        ("```text\n{changed_card}", "模拟批准 {plan_id} {item}", False),
        ('```text title="计划"\n{card}\n```\n换个字号？', "同意", False),
        ('```text title="计划"\n{changed_card}\n```', "同意", False),
        ('```text title="同意"\n{card}\n```', "查看状态", False),
        (" ```text\n{two_spaces}\n ```", "同意", False),
        ("<pre>\n{card}\n</pre>", "同意", False),
        ("{four_spaces}\n\n    另一个代码块", "同意", False),
        ("```plaintext\n{card}\n```", "> 同意", False),
    ],
)
def test_unambiguous_single_card_fence_preserves_same_day_agreement(
    tmp_path, monkeypatch, capsys, display, reply, authorized
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    card = plan["delivery"]
    tab_record(
        tmp_path,
        "assistant",
        display.format(
            card=card,
            changed_card=card.replace("数量 100", "数量 101"),
            truncated_card=card[:-8],
            two_spaces=indent(card, "  "),
            four_spaces=indent(card, "    "),
            mixed_indent="\n".join(
                prefix + line
                for prefix, line in zip(
                    ("", " ", "  "), card.split("\n"), strict=True
                )
            ),
            tabs=indent(card, "\t"),
            crlf=card.replace("\n", "\r\n"),
            crlf_indent=indent(card, "  ").replace("\n", "\r\n"),
            cr=card.replace("\n", "\r"),
        ),
        PREOPEN + timedelta(seconds=1),
        phase="final_answer",
    )
    if authorized:
        clock.at = PREOPEN + timedelta(seconds=2)
        sdk.lot = 7
        assert invoke("plan") == 0
        assert json.loads(capsys.readouterr().out) == plan
        sdk.lot = 1
    clock.at = OPEN + timedelta(minutes=30)
    sdk.snapshot_time = f"{DAY} 09:59:00"
    tab_record(
        tmp_path,
        "user",
        reply.format(plan_id=plan["id"], item=plan["lines"][0]["item"]),
        clock.at,
    )
    assert invoke("approve", plan["id"]) == (0 if authorized else 2)
    expected = [("US.ABC", 100)] if authorized else []
    assert [(row["code"], row["qty"]) for row in sdk.writes] == expected
    assert invoke("submit", plan["id"]) == 0
    assert [(row["code"], row["qty"]) for row in sdk.writes] == expected


@pytest.mark.parametrize("context_change", ["assistant", "user", "same-message"])
def test_bare_agreement_requires_immediately_unambiguous_order_context(
    tmp_path, monkeypatch, capsys, context_change
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    prompt = "要把这份日报的文字调大一点吗？"
    if context_change == "same-message":
        tab_record(
            tmp_path,
            "assistant",
            plan["delivery"] + "\n" + prompt,
            PREOPEN + timedelta(seconds=1),
            phase="final_answer",
        )
    else:
        show_plan(tmp_path, plan, PREOPEN + timedelta(seconds=1))
    clock.at = OPEN + timedelta(minutes=30)
    sdk.snapshot_time = f"{DAY} 09:59:00"
    if context_change != "same-message":
        tab_record(
            tmp_path, context_change, prompt, clock.at - timedelta(seconds=2),
            phase="final_answer" if context_change == "assistant" else None,
        )
    tab_record(tmp_path, "user", "同意", clock.at)
    assert (invoke("approve", plan["id"]), len(sdk.writes)) == (2, 0)
    ambiguous = json.loads(capsys.readouterr().out)
    assert ambiguous["reason"] == "approval_clarification_required"

    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "确认第1项", clock.at)
    assert (invoke("approve", plan["id"]), len(sdk.writes)) == (0, 1)
    (order,) = sdk.writes
    assert (order["code"], order["qty"]) == ("US.ABC", 100)


def test_original_plan_accepts_first_reply_after_open(tmp_path, monkeypatch, capsys):
    data, _ = report("ABC", "XYZ")
    _, live, _ = daily_files(tmp_path, data)
    sdk = PlanningOpenD()
    morning = datetime.fromisoformat(f"{DAY}T08:30:00+08:00")
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live, start=morning)
    original = json.loads(capsys.readouterr().out)
    show_plan(tmp_path, original, morning + timedelta(seconds=1))
    clock.at += timedelta(seconds=2)
    sdk.lot = 7
    assert invoke("plan") == 0
    assert json.loads(capsys.readouterr().out)["lines"] == original["lines"]
    sdk.lot = 1
    confirmed_at = OPEN + timedelta(minutes=30)
    clock.at = confirmed_at

    assert invoke("plan") == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed["id"] == original["id"]
    assert resumed["lines"] == original["lines"]
    assert resumed["delivery"] == original["delivery"]
    assert invoke("status") == 0
    before = json.loads(capsys.readouterr().out)
    assert [(row["code"], row["state"]) for row in before["results"]] == [
        ("US.ABC", "pending"),
        ("US.XYZ", "pending"),
    ]
    assert sdk.writes == []

    placed_at = []
    place = sdk.place_order

    def place_order(**params):
        placed_at.append(clock.at)
        result, rows = place(**params)
        if params["code"] == "US.XYZ":
            rows[0]["order_id"] = "fixture-second-order"
        return result, rows

    monkeypatch.setattr(sdk, "place_order", place_order)
    sdk.snapshot_time = f"{DAY} 09:59:00"
    tab_record(tmp_path, "user", "只确认第1项", confirmed_at)
    assert invoke("cycle", original["id"]) == 0
    assert placed_at == [confirmed_at]
    assert [(row["code"], row["qty"]) for row in sdk.writes] == [("US.ABC", 100)]
    assert invoke("status") == 0
    after = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (
        next(row for row in after["results"] if row["code"] == "US.XYZ")["state"]
        == "pending"
    )

    clock.at = datetime.fromisoformat(f"{DAY}T16:01:00-05:00")
    sdk.snapshot_time = f"{DAY} 16:00:00"
    monkeypatch.setattr(
        sdk,
        "get_market_state",
        lambda *, code_list: (
            0, [{"code": code_list[0], "market_state": "AFTER_HOURS_BEGIN"}]
        ),
    )
    tab_record(tmp_path, "user", "只确认第2项", clock.at)
    assert invoke("approve", original["id"]) == 0
    assert placed_at == [confirmed_at, clock.at]
    assert [(row["code"], row["qty"]) for row in sdk.writes] == [
        ("US.ABC", 100), ("US.XYZ", 100)
    ]


@pytest.mark.parametrize(
    ("broker_status", "expected"), [("SUBMITTED", "active"), ("FAILED", "rejected")]
)
def test_same_day_postclose_confirmation_submits_once_and_reads_broker_outcome(
    tmp_path, monkeypatch, capsys, broker_status, expected
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)

    class AfterClose(PlanningOpenD):
        def get_market_state(self, *, code_list):
            return 0, [{"code": code_list[0], "market_state": "AFTER_HOURS_BEGIN"}]

        def place_order(self, **params):
            assert clock.at == confirmed_at
            result, rows = super().place_order(**params)
            rows[0]["order_status"] = broker_status
            return result, rows

    sdk = AfterClose()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    show_plan(tmp_path, plan, PREOPEN + timedelta(seconds=1))

    confirmed_at = datetime.fromisoformat(f"{DAY}T16:01:00-05:00")
    clock.at = confirmed_at
    sdk.snapshot_time = f"{DAY} 16:00:00"
    tab_record(tmp_path, "user", "同意", confirmed_at)
    assert invoke("cycle", plan["id"]) == 0
    output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    dispatched = output[1]["results"][0]
    assert (dispatched["state"], dispatched["filled"], dispatched["remaining"]) == (
        expected,
        0,
        100,
    )
    assert len(sdk.writes) == 1
    (order,) = sdk.writes
    assert (order["code"], order["qty"], order["session"], order["time_in_force"]) == (
        "US.ABC",
        100,
        "RTH",
        "DAY",
    )
    assert order["fill_outside_rth"] is False
    assert invoke("cycle", plan["id"]) in {0, 2}
    assert invoke("status") == 0
    status = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert [(row["state"], row["filled"]) for row in status["results"]] == [
        (expected, 0)
    ]
    assert len(sdk.writes) == 1


def test_daily_tab_approval_places_selected_market_order_at_open(
    tmp_path, monkeypatch, capsys
):
    data, _ = report("ABC", "XYZ")
    _, live, _ = daily_files(tmp_path, data)
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    selected = plan["lines"][0]
    assert (selected["code"], selected["quantity"]) == ("US.ABC", 100)
    clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", f"模拟批准 {plan['id']} {selected['item']}", clock.at)
    assert invoke("approve", plan["id"]) == 0
    assert sdk.writes == []

    assert invoke("submit", plan["id"]) == 0
    (submitted,) = sdk.writes
    assert (submitted["code"], submitted["qty"], submitted["order_type"]) == (
        "US.ABC",
        100,
        "MARKET",
    )
    assert submitted["trd_env"] == "SIMULATE"
    assert clock.at == OPEN
    assert invoke("submit", plan["id"]) == 0
    assert len(sdk.writes) == 1


@pytest.mark.parametrize(
    "case",
    [
        "wrong-tab",
        "no-message",
        "early",
        "stale-after-open",
        "unrelated",
        "quoted",
        "tool-recipient",
        "withdrawn",
        "new-revision",
    ],
)
def test_daily_tab_approval_excludes_other_or_stale_replies(
    tmp_path, monkeypatch, capsys, case
):
    data, _ = report("ABC")
    root, live, _ = daily_files(tmp_path, data)
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    approve = "确认全部"
    clock.at += timedelta(seconds=1)
    if case == "early":
        tab_record(tmp_path, "user", approve, clock.at)
        clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)

    if case == "wrong-tab":
        live["labels"]["herdr.tab"] = "other-tab"
        with pytest.raises(SystemExit):
            invoke("approve", plan["id"])
        assert sdk.writes == []
        return
    if case == "stale-after-open":
        clock.at = OPEN + timedelta(seconds=1)
        tab_record(tmp_path, "user", approve, clock.at)
        clock.at += timedelta(hours=1)
    elif case == "unrelated":
        tab_record(tmp_path, "user", "看一下计划", clock.at)
    elif case == "quoted":
        tab_record(tmp_path, "user", f"> {approve}", clock.at)
    elif case == "tool-recipient":
        tab_record(tmp_path, "user", approve, clock.at, recipient="functions.exec")
    elif case in {"withdrawn", "new-revision"}:
        tab_record(tmp_path, "user", approve, clock.at)
        assert invoke("approve", plan["id"]) == 0
        clock.at += timedelta(seconds=1)
        if case == "withdrawn":
            tab_record(tmp_path, "user", f"模拟撤回 {plan['id']} 全部", clock.at)
        else:
            index = root / "reports/_evidence" / DAY
            latest = index / "v03"
            latest.mkdir()
            for path in (index / "v02").iterdir():
                (latest / path.name).write_bytes(path.read_bytes())
                (latest / path.name).chmod(0o600)
            verification = latest / "report-verification.json"
            info = json.loads(verification.read_bytes()) | {"revision": "v03"}
            verification.write_text(paper_entry.encode(info), encoding="utf-8")
            (index / "latest-revision.json").write_text(
                paper_entry.encode({"report_date": DAY, "revision": "v03"}),
                encoding="utf-8",
            )
            upload = tmp_path / f".config/trend-animals/daily-state/{DAY}.upload.json"
            upload.write_text(
                paper_entry.encode(
                    json.loads(upload.read_bytes()) | {"revision": "v03"}
                ),
                encoding="utf-8",
            )
            tab_record(tmp_path, "user", approve, clock.at)
            capsys.readouterr()
            assert invoke("approve", plan["id"]) == 2
            assert json.loads(capsys.readouterr().out)["reason"] == (
                "report_revised_or_unverified"
            )

    if case not in {"withdrawn", "new-revision"}:
        assert invoke("approve", plan["id"]) == 2
    assert invoke("submit", plan["id"]) == (2 if case == "new-revision" else 0)
    assert sdk.writes == []


@pytest.mark.parametrize(
    ("initial_status", "overnight"),
    [("FILLED_PART", False), ("FAILED", False), ("FILLED_PART", True)],
)
def test_daily_retry_requires_fresh_reply_for_reconciled_remainder(
    tmp_path,
    monkeypatch,
    capsys,
    initial_status,
    overnight,
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)
    filled = 40 if initial_status == "FILLED_PART" else 0

    class RetryOpenD(PlanningOpenD):
        def place_order(self, **params):
            status, rows = super().place_order(**params)
            if len(self.writes) == 1:
                rows[0].update(order_status=initial_status, dealt_qty=filled)
            else:
                rows[0].update(order_id="paper-retry")
            return status, rows

    sdk = RetryOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    plan_id = plan["id"]
    item = plan["lines"][0]["item"]
    clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", f"模拟批准 {plan_id} 全部", clock.at)
    assert invoke("approve", plan_id) == 0
    capsys.readouterr()
    assert invoke("submit", plan_id) == 0
    initial, _ = map(json.loads, capsys.readouterr().out.splitlines())
    (result,) = initial["results"]
    assert result["state"] == ("active" if filled else "rejected")
    assert result["filled"] == filled
    assert "retry_reply" not in result
    (first,) = sdk.writes
    clock.at += timedelta(seconds=1)
    if overnight:
        clock.at = OPEN + timedelta(hours=2)
        same_day_invoke = invoke

        def invoke(*args):
            return same_day_invoke("--report-date", DAY, *args)

    assert invoke("submit", plan_id, "--retry-item", item) == 2
    capsys.readouterr()

    explicit = f"模拟重试 {plan_id} {item} {100 - filled} {first['remark']}"
    tab_record(tmp_path, "user", explicit, clock.at)
    assert invoke("submit", plan_id, "--retry-item", item) == 2
    assert len(sdk.writes) == 1
    capsys.readouterr()

    terminal = "CANCELLED_PART" if filled else "FAILED"
    sdk.history = [
        first
        | {
            "order_id": "paper-a",
            "order_status": terminal,
            "dealt_qty": filled,
        }
    ]
    clock.at += timedelta(seconds=1)
    assert invoke("reconcile", plan_id) == 0
    (reconciled,) = json.loads(capsys.readouterr().out)["results"]
    assert reconciled["remaining"] == 100 - filled
    assert reconciled["retry_reply"] == explicit
    assert invoke("submit", plan_id, "--retry-item", item) == 2
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", explicit, clock.at)
    assert invoke("submit", plan_id, "--retry-item", item) == 0
    assert [order["qty"] for order in sdk.writes] == [100, 100 - filled]
    assert len({order["remark"] for order in sdk.writes}) == 2
    assert invoke("submit", plan_id, "--retry-item", item) == 2
    assert len(sdk.writes) == 2


def two_market_inputs(*extra):
    data, facts = report("ABC", "00005", *extra)
    hk_asset = data["long"][0]["direct"][1]
    hk_asset.update(market="HK", currency="HKD")
    targets = data["collection"]
    targets["targets"]["HK"] = DATA_DAY
    targets["target_evidence"]["HK"] = deepcopy(targets["target_evidence"]["US"])
    for path, item in targets["evidence"].items():
        if path.startswith("/long/0/direct/1/"):
            item["market"] = "HK"
    for item in facts["instruments"]["00005"].values():
        item["market"] = "HK"
    facts["instruments"]["00005"]["route"]["value"].update(
        code="HK.00005",
        account="paper-hk",
        currency="HKD",
        reference_price="25",
        lot=100,
    )
    facts["sessions"]["HK"] = facts["sessions"]["US"] | {
        "market": "HK",
        "opens_at": f"{DAY}T09:30:00+08:00",
        "closes_at": f"{DAY}T16:00:00+08:00",
        "timezone": "Asia/Hong_Kong",
    }
    return data, facts


@pytest.mark.parametrize("independent_command", [False, True])
def test_mixed_markets_late_subset_waits_for_remaining_open(
    tmp_path, monkeypatch, capsys, independent_command
):
    data, _ = two_market_inputs("XYZ")
    _, live, _ = daily_files(tmp_path, data)
    placements = []

    class TwoMarketOpenD(PlanningOpenD):
        def get_acc_list(self):
            return 0, [
                {
                    "acc_id": account,
                    "trd_env": "SIMULATE",
                    "acc_status": "ACTIVE",
                    "trdmarket_auth": [market],
                    "sim_acc_type": "STOCK",
                    "acc_type": "CASH",
                }
                for market, account in (("US", 42), ("HK", 43))
            ]

        def query(self, kind, params, rows):
            assert params["trd_env"] == "SIMULATE"
            assert params["acc_id"] in {42, 43}
            self.calls.append((kind, params))
            return 0, rows

        def accinfo_query(self, **params):
            return self.query(
                "funds",
                params,
                [
                    {
                        "currency": "USD" if params["acc_id"] == 42 else "HKD",
                        "total_assets": 100000,
                        "available_funds": 100000,
                    }
                ],
            )

        def place_order(self, **params):
            placements.append((params["code"], params["qty"], clock.at))
            return super().place_order(**params)

    sdk = TwoMarketOpenD()
    hk_open = datetime.fromisoformat(f"{DAY}T09:30:00+08:00")
    clock, invoke = tab_cli(
        tmp_path, monkeypatch, sdk, live, start=hk_open - timedelta(minutes=1)
    )
    plan = json.loads(capsys.readouterr().out)
    items = {line["code"]: line for line in plan["lines"]}
    assert set(items) == {"HK.00005", "US.ABC", "US.XYZ"}
    show_plan(tmp_path, plan, clock.at + timedelta(seconds=1))
    clock.at = hk_open
    reply_at = hk_open + timedelta(seconds=30)
    already_replied = False

    def wait(seconds):
        nonlocal already_replied
        clock.at += timedelta(seconds=seconds)
        if not already_replied and clock.at >= reply_at:
            already_replied = True
            sdk.snapshot_time = f"{DAY} 09:30:00"
            selected = ",".join(items[code]["item"] for code in ("HK.00005", "US.ABC"))
            tab_record(tmp_path, "user", f"模拟批准 {plan['id']} {selected}", clock.at)
            if independent_command:
                assert invoke("approve", plan["id"]) == 0
        elif already_replied and clock.at < OPEN - timedelta(minutes=1):
            assert [(code, qty) for code, qty, _ in placements] == [
                ("HK.00005", items["HK.00005"]["quantity"])
            ]
            clock.at = OPEN - timedelta(minutes=1)

    monkeypatch.setattr(paper_cli, "sleep_open", wait)
    assert invoke("submit", plan["id"]) == 0
    assert [(code, qty) for code, qty, _ in placements] == [
        (code, items[code]["quantity"]) for code in ("HK.00005", "US.ABC")
    ]
    assert reply_at <= placements[0][2] < reply_at + timedelta(seconds=30)
    assert placements[1][2] == OPEN
    assert invoke("status") == 0
    status = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert (
        next(row for row in status["results"] if row["code"] == "US.XYZ")["state"]
        == "pending"
    )


@pytest.mark.parametrize("indented_history", [False, True])
def test_unconfirmed_late_items_survive_restart_without_replay(
    tmp_path, monkeypatch, capsys, indented_history
):
    data, _ = report("ABC", "XYZ", "QRS")
    _, live, _ = daily_files(tmp_path, data)
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    plan_id = plan["id"]
    first, second, third = plan["lines"]
    legacy_card = plan["delivery"].rsplit("\n", 1)[0]
    if indented_history:
        legacy_card = indent(legacy_card, "    ")
    tab_record(
        tmp_path,
        "assistant",
        legacy_card,
        PREOPEN + timedelta(seconds=1),
        phase="final_answer",
    )
    clock.at = PREOPEN + timedelta(seconds=2)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    assert invoke("approve", plan_id) == 0

    clock.at = OPEN + timedelta(minutes=30)
    assert invoke("submit", plan_id) == 0
    tab_record(tmp_path, "user", "只确认第2项", clock.at)
    assert invoke("approve", plan_id) == 2
    assert sdk.writes == []
    clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第2项", clock.at)
    clock.at += timedelta(hours=2)
    assert invoke("submit", plan_id) == 0
    assert sdk.writes == []
    assert invoke("status") == 0
    status = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert {row["state"] for row in status["results"]} == {"pending"}

    tab_record(tmp_path, "user", f"模拟撤回 {plan_id} {first['item']}", clock.at)
    assert invoke("approve", plan_id) == 0
    assert json.loads(capsys.readouterr().out)["recorded"] is True
    clock.at += timedelta(seconds=1)
    sdk.snapshot_time = f"{DAY} 11:59:00"
    tab_record(tmp_path, "user", "确认第1、2项", clock.at)
    assert invoke("approve", plan_id) == 0
    assert [(row["code"], row["qty"]) for row in sdk.writes] == [
        (second["code"], second["quantity"])
    ]
    assert invoke("submit", plan_id) == 0

    clock.at = datetime.fromisoformat(f"{DAY}T00:01:00-05:00") + timedelta(days=1)
    tab_record(tmp_path, "user", "只确认第3项", clock.at)
    assert invoke("cycle", plan_id) in {0, 2}
    assert len(sdk.writes) == 1
    assert invoke("status") == 0
    status = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert {row["code"]: row["state"] for row in status["results"]} == {
        first["code"]: "denied",
        second["code"]: "active",
        third["code"]: "skipped",
    }


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        ("funds", "approved_size_exceeds_available_funds"),
        ("price", "approved_size_exceeds_entry_budget"),
        ("halted", "market_halted"),
        ("external", "instrument_order_reconciliation_pending"),
        ("timeout", "broker_timeout"),
    ],
)
def test_late_confirmation_rechecks_account_and_unknown_orders(
    tmp_path, monkeypatch, capsys, condition, expected
):
    data, _ = report("ABC")
    _, live, _ = daily_files(tmp_path, data)

    class CurrentAccount(PlanningOpenD):
        changed = False

        def accinfo_query(self, **params):
            result, rows = super().accinfo_query(**params)
            if self.changed and condition == "funds":
                rows[0]["available_funds"] = "1000"
            return result, rows

        def get_market_snapshot(self, **params):
            result, rows = super().get_market_snapshot(**params)
            if self.changed and condition == "price":
                rows[0]["last_price"] = "25"
            return result, rows

        def order_list_query(self, **params):
            if self.changed and condition == "external":
                return self.query(
                    "orders",
                    params,
                    [
                        {
                            "code": "US.ABC",
                            "currency": "USD",
                            "qty": 5,
                            "dealt_qty": 0,
                            "price": 20,
                            "order_id": "isolated-external-order",
                            "order_status": "UNRECOGNIZED",
                        }
                    ],
                )
            return super().order_list_query(**params)

        def place_order(self, **params):
            result = super().place_order(**params)
            if condition == "timeout":
                raise TimeoutError
            return result

    sdk = CurrentAccount()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    assert plan["lines"][0]["quantity"] == 100
    show_plan(tmp_path, plan, PREOPEN + timedelta(seconds=1))
    clock.at = OPEN + timedelta(minutes=30)
    sdk.changed = True
    sdk.snapshot_time = f"{DAY} 09:59:00"
    sdk.snapshot_suspension = condition == "halted"
    tab_record(tmp_path, "user", "同意", clock.at)
    assert invoke("approve", plan["id"]) == 0
    output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    (outcome,) = output[-1]["results"]
    assert outcome["reason"] == expected
    assert outcome["quantity"] == 100
    assert outcome["state"] == ("unknown" if condition == "timeout" else "skipped")
    assert len(sdk.writes) == (1 if condition == "timeout" else 0)
    if condition == "timeout":
        clock.at += timedelta(seconds=1)
        tab_record(tmp_path, "user", "同意", clock.at)
        assert invoke("approve", plan["id"]) == 2
        assert invoke("submit", plan["id"]) == 0
        assert len(sdk.writes) == 1


def test_native_account_budget_without_portfolio_fx(tmp_path):
    service = make_service(tmp_path)
    data, facts = two_market_inputs()
    broker = service.broker
    broker.accounts["paper-hk"] = {
        "identity": "fixture-hk",
        "currency": "HKD",
        "net_value": "500000",
        "available": "500000",
        "environment": "SIMULATE",
        "markets": ["HK"],
        "products": ["stock"],
        "positions": [],
        "orders": [],
    }
    morning = datetime.fromisoformat(f"{DAY}T08:30:00+08:00")
    plan = service.plan(data, facts, now=morning)
    assert {line["code"]: line["quantity"] for line in plan["lines"]} == {
        "US.ABC": 100,
        "HK.00005": 400,
    }
    broker.accounts["paper-us"]["positions"] = [footprint("EXP", 99500)]
    tighter = service.plan(data, facts, now=morning)
    assert {line["code"]: line["quantity"] for line in tighter["lines"]} == {
        "US.ABC": 25,
        "HK.00005": 400,
    }
    broker.accounts["paper-us"]["positions"] = []
    broker.accounts["paper-hk"]["available"] = "2499"
    low = service.plan(data, facts, now=morning)
    assert [line["code"] for line in low["lines"]] == ["US.ABC"]
    broker.accounts["paper-hk"]["available"] = "500000"
    plan = service.plan(data, facts, now=morning)
    reply = approval(plan, morning, delivered_at=morning.isoformat())
    assert service.approve(plan["id"], reply, now=morning)

    hk_open = datetime.fromisoformat(f"{DAY}T09:30:00+08:00")
    service.submit(plan["id"], now=hk_open)
    broker.accounts["paper-us"]["net_value"] = "50000"
    outcomes = service.submit(plan["id"], now=OPEN)
    assert (
        next(result for result in outcomes if result["code"] == "US.ABC")["state"]
        == "skipped"
    )
    service.submit(plan["id"], now=OPEN)
    assert [(code, quantity) for code, _, quantity, _ in broker.orders] == [
        ("HK.00005", 400)
    ]


@pytest.mark.parametrize(
    ("miss_us_wake", "capacity_latency"), [(False, 2), (True, 2), (False, 10)]
)
def test_scheduled_cli_executes_multi_item_groups_without_catchup(
    tmp_path,
    monkeypatch,
    capsys,
    miss_us_wake,
    capacity_latency,
):
    data, _ = two_market_inputs("XYZ", "QRS")
    _, live, _ = daily_files(tmp_path, data)

    class LatentOpenD(PlanningOpenD):
        controlled = None
        inject_latency = True
        sends = []

        def get_acc_list(self):
            return 0, [
                {
                    "acc_id": account,
                    "trd_env": "SIMULATE",
                    "acc_status": "ACTIVE",
                    "trdmarket_auth": [market],
                    "sim_acc_type": "STOCK",
                    "acc_type": "CASH",
                }
                for market, account in (("US", 42), ("HK", 43))
            ]

        def query(self, kind, params, rows):
            assert params["trd_env"] == "SIMULATE"
            assert params["acc_id"] in {42, 43}
            self.calls.append((kind, params))
            if self.controlled is not None and self.inject_latency:
                latency = {"funds": 3, "capacity": capacity_latency, "write": 1}.get(
                    kind, 0
                )
                self.controlled.at += timedelta(seconds=latency)
            return 0, rows

        def accinfo_query(self, **params):
            return self.query(
                "funds",
                params,
                [
                    {
                        "currency": "USD" if params["acc_id"] == 42 else "HKD",
                        "total_assets": "100000"
                        if params["acc_id"] == 42
                        else "500000",
                        "available_funds": "100000",
                    }
                ],
            )

        def get_stock_basicinfo(self, **params):
            status, rows = super().get_stock_basicinfo(**params)
            if rows[0]["code"].startswith("HK."):
                rows[0]["lot_size"] = 100
            return status, rows

        def get_market_snapshot(self, **params):
            status, rows = super().get_market_snapshot(**params)
            if rows[0]["code"].startswith("HK."):
                rows[0].update(lot_size=100, last_price="25")
            return status, rows

        def place_order(self, **params):
            self.sends.append((params["code"], self.controlled.at))
            return super().place_order(**params)

    sdk = LatentOpenD()
    hk_open = datetime.fromisoformat(f"{DAY}T09:30:00+08:00")
    clock, invoke = tab_cli(
        tmp_path, monkeypatch, sdk, live, start=hk_open - timedelta(minutes=10)
    )
    plan = json.loads(capsys.readouterr().out)
    assert len(plan["lines"]) == 4
    clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", f"模拟批准 {plan['id']} 全部", clock.at)
    assert invoke("approve", plan["id"]) == 0
    sdk.calls.clear()
    sdk.controlled = clock
    if miss_us_wake:

        def wake_late(seconds):
            clock.at += timedelta(seconds=seconds)
            if clock.at == OPEN:
                clock.at += timedelta(seconds=3)

        monkeypatch.setattr(paper_cli, "sleep_open", wake_late)
    capsys.readouterr()
    assert invoke("submit", plan["id"]) == 0
    hk, us, _ = map(json.loads, capsys.readouterr().out.splitlines())
    assert [row["code"] for row in hk["results"]] == ["HK.00005"]
    assert sdk.sends[0] == (
        "HK.00005",
        hk_open + timedelta(seconds=6 + capacity_latency),
    )
    if miss_us_wake:
        assert len(sdk.sends) == 1
        assert all(result["reason"] == "missed_open" for result in us["results"])
    elif capacity_latency == 10:
        assert [write[0] for write in sdk.sends] == ["HK.00005", "US.ABC", "US.XYZ"]
        assert [result["state"] for result in us["results"]] == [
            "active",
            "active",
            "skipped",
        ]
        assert us["results"][-1]["reason"] == "open_dispatch_deadline"
    else:
        assert [write[0] for write in sdk.sends] == [
            "HK.00005",
            "US.ABC",
            "US.XYZ",
            "US.QRS",
        ]
        assert all(result["state"] == "active" for result in us["results"])
        assert sdk.sends[-1][1] == OPEN + timedelta(seconds=14)
    expected_reads = 2 if miss_us_wake else 4
    assert len([kind for kind, _ in sdk.calls if kind == "funds"]) == expected_reads
    sent = len(sdk.writes)
    assert invoke("submit", plan["id"]) == 0
    assert len(sdk.writes) == sent
    if miss_us_wake or capacity_latency == 10:
        missed = "US.ABC" if miss_us_wake else "US.QRS"
        (selected,) = [line for line in plan["lines"] if line["code"] == missed]
        sdk.inject_latency = False
        sdk.snapshot_time = f"{DAY} 09:30:00"
        clock.at = OPEN + timedelta(minutes=1)
        tab_record(
            tmp_path, "user", f"模拟批准 {plan['id']} {selected['item']}", clock.at
        )
        assert invoke("approve", plan["id"]) == 0
        assert len(sdk.writes) == sent + 1
        assert (sdk.writes[-1]["code"], sdk.writes[-1]["qty"]) == (
            missed,
            selected["quantity"],
        )


@pytest.mark.parametrize(
    ("reply", "competing_plan", "items"),
    [
        ("确认全部", False, [1, 2, 3]),
        ("只确认第1项", False, [1]),
        ("确认第1、3项", False, [1, 3]),
        ("确认第4项", False, []),
        ("确认第1、1项", False, []),
        ("我看到有人说确认全部", False, []),
        ("确认全部", True, []),
        ("确认全部", "indented", []),
    ],
)
def test_daily_cli_accepts_unambiguous_numbered_chinese_approval(
    tmp_path,
    monkeypatch,
    capsys,
    reply,
    competing_plan,
    items,
):
    data, _ = report("ABC", "QRS", "XYZ")
    _, live, _ = daily_files(tmp_path, data)
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    clock.at += timedelta(seconds=1)
    if competing_plan:
        other = plan["delivery"].replace(plan["id"], "a" * 64)
        if competing_plan == "indented":
            other = indent(other, "    ")
        tab_record(tmp_path, "assistant", other, clock.at, phase="final_answer")
        clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", reply, clock.at, include_id=False)
    assert invoke("approve", plan["id"]) == (0 if items else 2)
    confirmation = json.loads(capsys.readouterr().out)
    if not items:
        assert confirmation["reason"] == "approval_clarification_required"
    assert invoke("submit", plan["id"]) == 0
    assert [order["code"] for order in sdk.writes] == [
        plan["lines"][index - 1]["code"] for index in items
    ]
    assert all(
        row.startswith(f"第{index}项 | {plan['lines'][index - 1]['item']} | ")
        for index, row in enumerate(plan["delivery"].splitlines()[1:-1], 1)
    )
    assert len(plan["delivery"].splitlines()[1:-1]) == len(plan["lines"])


@pytest.mark.parametrize("process_withdrawal", ["interactive", "waiter"])
def test_mixed_openings_withdraw_all_preserves_past_and_cancels_future(
    tmp_path,
    monkeypatch,
    capsys,
    process_withdrawal,
):
    data, _ = two_market_inputs()
    _, live, _ = daily_files(tmp_path, data)

    class TwoMarketOpenD(PlanningOpenD):
        def get_acc_list(self):
            return 0, [
                {
                    "acc_id": account,
                    "trd_env": "SIMULATE",
                    "acc_status": "ACTIVE",
                    "trdmarket_auth": [market],
                    "sim_acc_type": "STOCK",
                    "acc_type": "CASH",
                }
                for market, account in (("US", 42), ("HK", 43))
            ]

        def query(self, kind, params, rows):
            assert params["trd_env"] == "SIMULATE"
            assert params["acc_id"] in {42, 43}
            self.calls.append((kind, params))
            return 0, rows

        def accinfo_query(self, **params):
            return self.query(
                "funds",
                params,
                [
                    {
                        "currency": "USD" if params["acc_id"] == 42 else "HKD",
                        "total_assets": 100000,
                        "available_funds": 100000,
                    }
                ],
            )

    sdk = TwoMarketOpenD()
    hk_open = datetime.fromisoformat(f"{DAY}T09:30:00+08:00")
    clock, invoke = tab_cli(
        tmp_path, monkeypatch, sdk, live, start=hk_open - timedelta(minutes=1)
    )
    plan = json.loads(capsys.readouterr().out)
    plan_id = plan["id"]
    items = {line["code"]: line["item"] for line in plan["lines"]}
    assert set(items) == {"HK.00005", "US.ABC"}
    clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert invoke("approve", plan_id) == 0
    capsys.readouterr()
    withdrawn = False

    def wait(seconds):
        nonlocal withdrawn
        clock.at += timedelta(seconds=seconds)
        if not withdrawn and hk_open < clock.at < OPEN:
            withdrawn = True
            assert [write["code"] for write in sdk.writes] == ["HK.00005"]
            tab_record(tmp_path, "user", "确认全部", clock.at)
            assert invoke("approve", plan_id) == 0
            confirmation = [
                json.loads(row) for row in capsys.readouterr().out.splitlines()
            ][-1]
            assert confirmation["items"] == [items["US.ABC"]]
            assert [write["code"] for write in sdk.writes] == ["HK.00005"]
            clock.at += timedelta(seconds=1)
            tab_record(tmp_path, "user", plan["withdraw_all"], clock.at)
            if process_withdrawal == "interactive":
                assert invoke("approve", plan_id) == 0

    monkeypatch.setattr(paper_cli, "sleep_open", wait)
    assert invoke("submit", plan_id) == 0
    messages = [json.loads(row) for row in capsys.readouterr().out.splitlines()]
    (decision,) = (row for row in messages if row.get("decision") == "deny")
    assert decision["recorded"] is True
    assert decision["items"] == [items["US.ABC"]]
    assert decision["ignored_opened_items"] == [items["HK.00005"]]
    assert [write["code"] for write in sdk.writes] == ["HK.00005"]
    assert {row["code"]: row["state"] for row in messages[-1]["status"]["results"]} == {
        "HK.00005": "active",
        "US.ABC": "denied",
    }

    before = messages[-1]["status"]
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", plan["withdraw_all"], clock.at)
    assert invoke("approve", plan_id) == 0
    no_op = json.loads(capsys.readouterr().out)
    assert no_op["recorded"] is False
    assert no_op["decision"] == "deny"
    assert no_op["reason"] == "no_withdrawable_items"
    assert set(no_op["ignored_opened_items"]) == set(items.values())
    assert invoke("status") == 0
    assert json.loads(capsys.readouterr().out) == before
    assert [write["code"] for write in sdk.writes] == ["HK.00005"]


def test_report_discovery_does_not_expand_paper_candidates(tmp_path):
    for name in [
        "original",
        "extended",
        "missing-parent",
        "parent-mismatch",
        "identity",
    ]:
        (tmp_path / name).mkdir()
    data, facts = report("ABC")
    data.update(selection_mode="threshold-v1", cutoff=f"{DAY}T08:30:00+08:00")
    data["collection"]["parent_board"] = dict(
        state="verified",
        complete=True,
        source="independent-parent",
        data_date=DATA_DAY,
        version="v1",
        observed_at=f"{DAY}T08:00:00+08:00",
        row_count=5,
        groups=[
            dict(name="Verified board group", strength=85),
            dict(name="Second", strength=83),
            dict(name="New threshold group", strength=80),
            dict(name="Weak", strength=20),
            dict(name="Weakest", strength=0),
        ],
    )
    service = make_service(tmp_path / "original")
    baseline = service.plan(data, facts, now=PREOPEN)
    assert [x["code"] for x in baseline["lines"]] == ["US.ABC"]
    extended = deepcopy(data)
    extra = deepcopy(extended["long"][0])
    extra.update(name="New threshold group", seat=3, board_strength=80)
    extended["long"].append(extra)
    for field in ["board_strength", "coverage"]:
        extended["collection"]["evidence"][f"/long/1/{field}"] = receipt(
            extra["name"], extra[field], market="BOARD", kind=None
        )
    signal_only = deepcopy(extended["long"][0]["direct"][0])
    signal_only.update(
        code="SIGNAL-ONLY", instrument_id="SIGNAL-ONLY", watch_eligible=False
    )
    extended["long"][0]["direct"].append(signal_only)
    plan = make_service(tmp_path / "extended").plan(extended, facts, now=PREOPEN)
    assert [x["code"] for x in plan["lines"]] == ["US.ABC"]
    for change in ["missing-parent", "parent-mismatch", "identity"]:
        invalid = deepcopy(extended)
        invalid_facts = deepcopy(facts)
        if change == "missing-parent":
            invalid["collection"].pop("parent_board")
        elif change == "parent-mismatch":
            invalid["collection"]["parent_board"]["groups"][0]["name"] = "Other"
        else:
            invalid_facts["instruments"]["ABC"]["signal"]["identity"] = "Other"
        rejected = make_service(tmp_path / change).plan(
            invalid, invalid_facts, now=PREOPEN
        )
        assert rejected["lines"] == [], change


def test_original_second_seat_outside_threshold_keeps_its_verified_candidate(
    tmp_path, monkeypatch, capsys
):
    """Run the real immutable-artifact producer and candidate path with fake OpenD."""
    expected = None
    for variant in [
        "legacy",
        "threshold",
        "absent",
        "wrong-day",
        "wrong-revision",
        "raw-mismatch",
        "wrong-parent",
        "spurious-third",
    ]:
        home = tmp_path / variant
        data, _ = report("ABC")
        root, live, upstream = daily_files(home, data)
        directory = root / "reports/_evidence" / DAY / "v02"
        directory.chmod(0o700)
        selection = json.loads((directory / "selection-evidence.json").read_bytes())
        info = json.loads((directory / "report-verification.json").read_bytes())
        # Literal full original universe: long 85,79 and short 0,21.
        candidate = deepcopy(data["long"][0])
        candidate.update(seat=2, board_strength="79")
        first = dict(
            name="Top empty",
            seat=1,
            board_strength="85",
            direct=[],
            coverage={"state": "complete", "instrument_ids": []},
        )
        data["long"] = [first, candidate]
        evidence = data["collection"]["evidence"]
        originals = deepcopy(evidence)
        for path in list(evidence):
            if path.startswith("/long/"):
                evidence.pop(path)
        for path, proof in originals.items():
            if path.startswith("/long/0/"):
                evidence[path.replace("/long/0/", "/long/1/")] = proof
        evidence["/long/1/board_strength"]["value"] = "79"
        for field in ["coverage", "board_strength"]:
            evidence["/long/0/" + field] = receipt(
                first["name"], first[field], market="BOARD", kind=None
            )
        add_verified_empty_board_seats(data)
        for i, score in enumerate([0, 21]):
            data["short"][i]["board_strength"] = str(score)
            evidence[f"/short/{i}/board_strength"]["value"] = str(score)
        data["collection"]["target_evidence"]["BOARD"] = dict(
            state="verified",
            kind="continuous",
            report_date=DAY,
            basis_date=DATA_DAY,
            source="original-board-calendar",
        )
        data["cutoff"] = PREOPEN.isoformat()
        data["collection"]["parent_board"] = dict(
            state="verified",
            complete=True,
            source="independent-parent",
            data_date=DATA_DAY,
            version="v1",
            row_count=4,
            observed_at=f"{DAY}T08:00:00+08:00",
            groups=[
                dict(name=first["name"], strength=85),
                dict(name=candidate["name"], strength=79),
                dict(name=data["short"][1]["name"], strength=21),
                dict(name=data["short"][0]["name"], strength=0),
            ],
        )
        private = deepcopy(data)
        private["revision"] = "v02"
        if variant != "legacy":
            data["selection_mode"] = "threshold-v1"
            data["long"] = [first]
            data["short"] = data["short"][:1]
            for path in list(evidence):
                if path.startswith(("/long/1/", "/short/1/")):
                    evidence.pop(path)
            assert candidate["name"] not in [g["name"] for g in data["long"]]
            if variant != "absent":
                selection["paper_projection"] = private
        if variant == "wrong-day":
            selection["paper_projection"]["board_date"] = "2026-11-20"
        if variant == "wrong-revision":
            selection["paper_projection"]["revision"] = "v01"
        if variant == "wrong-parent":
            selection["paper_projection"]["collection"]["parent_board"]["groups"][0][
                "strength"
            ] = 99
        if variant == "raw-mismatch":
            raw = json.loads(upstream.read_bytes())
            raw["data"][0]["tickerSymbol"] = "WRONG"
            private_input(upstream.parent, upstream.name, raw)
        if variant == "spurious-third":
            spurious = deepcopy(candidate)
            spurious.update(name="Spurious third", seat=3, board_strength="80")
            spurious["direct"][0].update(instrument_id="EVIL", code="EVIL", name="EVIL")
            spurious["coverage"]["instrument_ids"] = ["EVIL"]
            data["long"].append(spurious)
            for field in ["trend", "signal_events", "strength"]:
                evidence["/long/1/direct/0/" + field] = receipt(
                    "EVIL", spurious["direct"][0][field]
                )
            selected = dict(
                selection["instruments"][0],
                id="EVIL",
                code="EVIL",
                group="Spurious third",
                field_refs=dict.fromkeys(
                    ["trendTemperaturePrev", "trendTemperatureCurr", "tickerLabels"],
                    "EVIL",
                ),
            )
            selection["instruments"].append(selected)
            raw = json.loads(upstream.read_bytes())
            raw["data"].append(dict(raw["data"][0], tmId="EVIL", tickerSymbol="EVIL"))
            private_input(upstream.parent, upstream.name, raw)
            selection["field_records"]["EVIL"] = dict(
                selection["field_records"]["ABC"],
                identity=dict(
                    selection["field_records"]["ABC"]["identity"],
                    tmId="EVIL",
                    tickerSymbol="EVIL",
                ),
                location="$.data[1]",
                version="v1",
            )
            for record in selection["field_records"].values():
                record["sha256"] = sha256(upstream.read_bytes()).hexdigest()
            for field in ["coverage", "board_strength"]:
                evidence["/long/1/" + field] = receipt(
                    spurious["name"], spurious[field], market="BOARD", kind=None
                )
        if variant != "legacy":
            from test_daily_report_layout import render
            html = render(home, data, "threshold-public")
            assert candidate["name"] not in html
        selection["cutoff"] = PREOPEN.isoformat()
        selection["field_records"]["ABC"]["version"] = "v1"
        # Existing canonical hashes bind the public and private inputs.
        (directory / "selection-evidence.json").unlink()
        (directory / "report-verification.json").unlink()
        private_input(directory, "selection-draft.json", selection)
        projection = private_input(directory, "reader-projection.json", data)
        assert (
            paper_cli.main(
                ["prepare-report-evidence", str(root), DAY, "v02", "--release", RELEASE]
            )
            == 0
        )
        hashes = json.loads(capsys.readouterr().out)
        info.update(
            hashes, projection_sha256=sha256(projection.read_bytes()).hexdigest()
        )
        private_input(directory, "report-verification.json", info)
        opend = PlanningOpenD()
        assert run_daily_plan(home, opend, PREOPEN, live, monkeypatch) == 0
        plan = json.loads(capsys.readouterr().out)
        if variant in ["legacy", "threshold", "spurious-third"]:
            actual = [
                (line["code"], line["direction"], line["quantity"])
                for line in plan["lines"]
            ]
            if expected is None:
                expected = actual
                assert expected == [("US.ABC", "long", 100)]
            assert actual == expected, variant
            assert opend.quote_calls and opend.writes == []
            assert all("EVIL" not in str(call) for call in opend.quote_calls)
            if variant == "threshold":
                from trend_v3.paper_evidence import candidates
                from trend_v3.paper_facts import produce

                public, retained, verified = paper_authority.latest_report(
                    root, DAY, RELEASE
                )
                original = deepcopy(public)
                produced, facts = produce(
                    public,
                    retained,
                    verified,
                    root / "reports/_evidence",
                    FutuPaperBroker(paper_settings(), sdk=PlanningOpenD()),
                    PREOPEN,
                )
                assert [row["code"] for row in candidates(public, facts)[0]] == [
                    "US.ABC"
                ]
                assert [row["code"] for row in candidates(produced, facts)[0]] == [
                    "US.ABC"
                ]
                assert public == original and len(public["long"]) == 1

            if variant == "threshold":
                assert run_daily_plan(home, opend, PREOPEN, live, monkeypatch) == 0
                assert json.loads(capsys.readouterr().out)["id"] == plan["id"]
        else:
            assert plan["lines"] == [] and plan["execution"] == "evidence_incomplete", (
                variant
            )
            assert opend.quote_calls == opend.calls == opend.writes == []


@pytest.mark.parametrize(
    ("previous", "current", "labels", "stale", "allowed"),
    [("凉", "冻", ["凉转寒"], False, True),
     ("凉", "寒", ["凉转寒"], False, True),
     ("凉", "冻", [], False, False),
     ("凉", "冻", ["寒转冻"], False, False),
     ("寒", "冻", ["凉转寒"], False, True),
     (None, None, ["凉转寒"], False, True),
     ("平", "凉", ["凉转寒"], False, True),
     ("凉", "冻", ["凉转寒"], True, False)],
)
def test_short_cooling_observation_signal(
    tmp_path, monkeypatch, capsys, previous, current, labels, stale, allowed
):
    root, live, upstream, revision, info = pending_daily_evidence(tmp_path)
    draft = json.loads((revision / "selection-draft.json").read_bytes())
    data = json.loads((revision / "reader-projection.json").read_bytes())
    data["long"], data["short"] = data["short"], data["long"]
    data["collection"]["evidence"] = {
        key.replace("/long/", "/swap/").replace("/short/", "/long/")
        .replace("/swap/", "/short/"): value
        for key, value in data["collection"]["evidence"].items()
    }
    evidence = data["collection"]["evidence"]
    asset = data["short"][0]["direct"][0]
    asset.update(trend=current, signal_events=labels)
    for name in ("trend", "signal_events"):
        evidence["/short/0/direct/0/" + name]["value"] = asset[name]
    row = draft["instruments"][0]
    row.update(direction="short", previous=previous, current=current, labels=labels)
    raw = draft["field_sources"]["ABC"]
    record = raw["record"]
    record.update(trendTemperaturePrev=previous, trendTemperatureCurr=current,
                  tickerLabels=labels)
    if previous is None:
        del row["previous"], row["field_refs"]["trendTemperaturePrev"]
        del record["trendTemperaturePrev"]
    if current is None:
        del asset["trend"], evidence["/short/0/direct/0/trend"]
        del row["current"], row["field_refs"]["trendTemperatureCurr"]
        del record["trendTemperatureCurr"]
    if stale:
        row["data_day"] = record["asOfDate"] = "2026-11-20"
    upstream.write_text(json.dumps({"data": [record]}))
    raw["sha256"] = sha256(upstream.read_bytes()).hexdigest()
    projection = private_input(revision, "reader-projection.json", data)
    private_input(revision, "selection-draft.json", draft)
    assert paper_cli.main(["prepare-report-evidence", str(root), DAY, "v02",
                           "--release", RELEASE]) == 0
    result = json.loads(capsys.readouterr().out)
    info.update(projection_sha256=sha256(projection.read_bytes()).hexdigest(),
                selection_sha256=result["selection_sha256"])
    private_input(revision, "report-verification.json", info)

    class ShortOpenD(PlanningOpenD):
        def get_market_snapshot(self, **params):
            status, rows = super().get_market_snapshot(**params)
            rows[0].update(enable_short_sell=True, short_available_volume=1000)
            return status, rows

    opend = ShortOpenD()
    assert run_daily_plan(tmp_path, opend, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    if allowed:
        (line,) = plan["lines"]
        assert (line["direction"], line["signal"], line["quantity"]) == (
            "short", "凉转寒", 100)
        assert line["reference_price"] == "20"  # 100000 * 2% / 20
    else:
        assert plan["lines"] == []
        assert plan["execution"] == "evidence_incomplete"
        assert opend.quote_calls == opend.calls == []
    assert opend.writes == []


def test_daily_cycle_submits_verified_entry_once(tmp_path, monkeypatch, capsys):
    data, _ = report("ABC", "XYZ")
    _, live, _ = daily_files(tmp_path, data)
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    show_plan(tmp_path, plan, clock.at + timedelta(seconds=1))
    clock.at += timedelta(seconds=2)
    assert invoke("cycle", plan["id"]) == 2
    assert sdk.writes == []
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    assert invoke("cycle", plan["id"]) == 0
    assert [(r["code"], r["qty"], r["trd_env"]) for r in sdk.writes] == [
        ("US.ABC", 100, "SIMULATE")
    ]
    assert clock.at >= OPEN
    assert invoke("cycle", plan["id"]) == 0
    assert len(sdk.writes) == 1


@pytest.mark.parametrize(
    "during_read", [False, True], ids=["before-open", "during-read"],
)
def test_same_revision_refresh_preserves_pre_submit_plan(
    tmp_path, monkeypatch, capsys, during_read,
):
    root, live, now, _, _ = frozen_bridge(
        tmp_path, [("309987.SZ", "CN", "qualified")],
    )

    class CashOpenD(BridgeOpenD):
        def accinfo_query(self, **params):
            return self.query("funds", params, [{
                "currency": "CNY", "total_assets": "700000",
                "available_funds": "700000",
            }])

    sdk = CashOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live, start=now)
    plan = json.loads(capsys.readouterr().out)
    (line,) = plan["lines"]
    assert (plan["report_version"], line["code"], line["quantity"]) == (
        "v02", "SZ.309987", 700,
    )
    opening = datetime.fromisoformat(line["opens_at"])
    closing = opening.replace(hour=15, minute=0)
    holdings = {
        "schema": "trend-v3-manual-holdings.v1", "strategy": "trend-v3",
        "environment": "SIMULATE", "date": DAY, "report_version": "v02",
        "account": "manual-crypto",
        "positions": [{
            "code": "BTC", "market": "CRYPTO", "product": "crypto",
            "currency": "USD", "quantity": "0.25", "average_entry": "64000",
            "unrealized_pnl": None,
        }],
    }
    snapshot = private_input(tmp_path, "manual.json", holdings)
    tab_record(tmp_path, "user", "模拟持仓 " + paper_entry.encode(holdings), now)
    show_plan(tmp_path, plan, now + timedelta(seconds=1))
    tab_record(tmp_path, "user", "只确认第1项", now + timedelta(seconds=2))
    clock.at = opening - timedelta(seconds=1)

    reader = root / "reports" / f"{DAY}.html"
    database = reader.parent / "_evidence/.paper-entry/state.sqlite3"
    prior_display = reader.read_bytes()
    directory_inode = reader.parent.stat().st_ino
    publication_ready, release_publication, observer_started = Event(), Event(), Event()
    dispatched_reads = 0
    receipt_observer = None
    placement = current_thread()
    open_file, replace_file = os.open, os.replace

    def coordinate_publication(source, destination):
        if destination != reader or publication_ready.is_set():
            return replace_file(source, destination)
        publication_ready.set()
        assert release_publication.wait(5), "publisher did not get released"
        replace_file(source, destination)

    def coordinate_reader(path, flags, *args, dir_fd=None, **kwargs):
        nonlocal dispatched_reads, receipt_observer
        fd = open_file(path, flags, *args, dir_fd=dir_fd, **kwargs)
        if (
            path == database and current_thread() is not placement
            and publication_ready.is_set()
        ):
            receipt_observer = current_thread()
            observer_started.set()
        if (
            during_read and current_thread() is placement and clock.at == opening
            and path == reader.name and dir_fd is not None
            and os.fstat(dir_fd).st_ino == directory_inode
        ):
            dispatched_reads += 1
            if dispatched_reads == 2:
                # The CLI checks the report once before reserving and again before
                # sending. Let the publisher finish replacing this open file.
                release_publication.set()
                try:
                    assert publisher.result(timeout=5) == 0
                except BaseException:
                    os.close(fd)
                    raise
        return fd

    def advance_clock(_seconds):
        if clock.at >= opening:
            clock.at = closing
            return
        assert observer_started.wait(5), "receipt observer did not start"
        if not during_read:
            release_publication.set()
            assert publisher.result(timeout=5) == 0
        clock.at = opening

    with monkeypatch.context() as hooks:
        hooks.setattr(os, "open", coordinate_reader)
        hooks.setattr(os, "replace", coordinate_publication)
        hooks.setattr(paper_cli, "sleep_open", advance_clock)
        with ThreadPoolExecutor(max_workers=1) as executor:
            publisher = executor.submit(invoke, "manual-holdings", str(snapshot))
            try:
                assert publication_ready.wait(5), "holdings refresh was not ready"
                assert invoke("cycle", plan["id"]) == 0
            finally:
                release_publication.set()
                if receipt_observer is not None:
                    receipt_observer.join(timeout=5)
                    assert not receipt_observer.is_alive(), "observer did not exit"
            assert publisher.result(timeout=5) == 0

    records = [json.loads(record) for record in capsys.readouterr().out.splitlines()]
    assert {"recorded": True} in records
    display = reader.read_bytes()
    assert display != prior_display and b"<td>0.25 BTC</td>" in display
    assert any(
        record.get("plan") == plan["id"] and result["item"] == line["item"]
        and result["state"] == "active"
        for record in records for result in record.get("results", [])
    ), records
    assert [(row["code"], row["qty"], row["trd_env"]) for row in sdk.writes] == [
        ("SZ.309987", 700, "SIMULATE"),
    ]
    assert invoke("cycle", plan["id"]) == 0
    assert len(sdk.writes) == 1


def daily_reader(home, data):
    import subprocess
    import sys

    root, live, upstream = daily_files(home, data)
    skill = Path(__file__).resolve().parents[1] / ".agents/skills/trend-v3-daily-report"
    reader = root / "reports" / f"{DAY}.html"
    display = deepcopy(data)
    for group in display.get("long", []) + display.get("short", []):
        group["board_strength"] = str(group["board_strength"])
    source = private_input(root, "display-fixture.json", display)
    subprocess.run(
        [
            sys.executable,
            str(skill / "render_report.py"),
            str(source),
            str(root / "rendered.html"),
            "--report-revision",
            "v02",
        ],
        check=True,
    )
    reader.write_bytes((root / "rendered.html").read_bytes())
    verification = root / "reports/_evidence" / DAY / "v02/report-verification.json"
    info = json.loads(verification.read_bytes())
    info["report_sha256"] = sha256(reader.read_bytes()).hexdigest()
    private_input(verification.parent, verification.name, info)
    upload = home / f".config/trend-animals/daily-state/{DAY}.upload.json"
    private_input(
        upload.parent,
        upload.name,
        json.loads(upload.read_bytes()) | {"sha256": info["report_sha256"]},
    )
    return root, live, upstream


def test_daily_cycle_reports_evidence_gap_without_broker(tmp_path, monkeypatch, capsys):
    data, _ = report("ABC")
    data["collection"]["evidence"].pop("/board_date")
    data["collection"]["evidence"].pop("/board_version")
    root, live, _ = daily_reader(tmp_path, data)
    sdk = PlanningOpenD()
    assert run_daily_plan(tmp_path, sdk, PREOPEN, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["execution"] == "evidence_incomplete"
    assert plan["lines"] == []
    assert sdk.calls == sdk.quote_calls == sdk.writes == []
    html = (root / "reports" / f"{DAY}.html").read_text()
    assert "持仓证据待核" in html
    assert any(row["reason"] == "board_unverified" for row in plan["skipped"])
    assert "已核实无开仓信号" not in html


def test_published_order_refresh_preserves_report_binding(
    tmp_path, monkeypatch, capsys
):
    data, _ = report("ABC")
    root, live, _ = daily_reader(tmp_path, data)
    evidence = root / "reports/_evidence" / DAY / "v02"
    originals = {
        name: (evidence / name).read_bytes()
        for name in (
            "reader-projection.json",
            "selection-evidence.json",
            "fees.json",
            "report-verification.json",
        )
    }
    reader = root / "reports" / f"{DAY}.html"
    source_bytes = reader.read_bytes()
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    plan = json.loads(capsys.readouterr().out)
    clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert invoke("cycle", plan["id"]) == 0
    # Exercise the actual trusted-host verifier, with only external share helpers faked.
    import importlib.util
    import sys
    import types

    from trend_v3.paper_report import pending_until

    host = Path(__file__).resolve().parents[1] / "host"
    monkeypatch.syspath_prepend(str(host))
    monkeypatch.setitem(
        sys.modules,
        "daily_release",
        types.SimpleNamespace(
            PIN=RELEASE, SERVICE_ROOT=host.parent, SPACE_ID="sp00000000"
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "daily_support",
        types.SimpleNamespace(
            retry_sync=None, sync_allowed=None, SyncDenied=ValueError
        ),
    )
    for name in ("daily_sync", "daily_paper"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    spec = importlib.util.spec_from_file_location("daily_sync", host / "daily_sync.py")
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    import daily_paper

    assert daily_paper.continuing(root, DAY, OPEN + timedelta(hours=3)) is True
    assert pending_until(root, DAY, RELEASE) == OPEN.replace(hour=16, minute=0)
    write = sdk.writes[0]
    sdk.history = [
        {
            **write,
            "order_id": "paper-a",
            "order_status": "FILLED_ALL",
            "dealt_qty": 100,
            "dealt_avg_price": "20",
        }
    ]
    sdk.positions = [
        {
            "acc_id": 42,
            "code": "US.ABC",
            "currency": "USD",
            "qty": 100,
            "market_val": "2100",
            "nominal_price": "21",
            "cost_price": "20",
            "cost_price_valid": True,
        }
    ]
    clock.at = OPEN + timedelta(seconds=10)
    assert invoke("reconcile", plan["id"]) == 0
    html = reader.read_text()
    assert "<td>ABC</td><td>100 股</td>" in html
    assert "+US$100.00" in html
    assert "paper-a" not in html and "TV3" not in html
    assert {name: (evidence / name).read_bytes() for name in originals} == originals
    assert (evidence / "reader-original.html").read_bytes() == source_bytes
    manifest = json.loads((evidence / "paper-display.json").read_bytes())
    assert manifest["source_sha256"] == sha256(source_bytes).hexdigest()
    assert manifest["display_sha256"] == sha256(reader.read_bytes()).hexdigest()
    assert manifest["source"] == {"commit": RELEASE}
    assert paper_authority.latest_report(root, DAY, RELEASE)[2]["revision"] == "v02"
    assert invoke("cycle", plan["id"]) == 0
    assert len(sdk.writes) == 1
    observed = {p: p.read_bytes() for p in evidence.iterdir() if p.is_file()}
    reader_before, broker_before = reader.read_bytes(), list(sdk.calls)
    assert invoke("status") == 0
    assert reader.read_bytes() == reader_before
    assert sdk.calls == broker_before
    assert {p: p.read_bytes() for p in observed} == observed
    assert daily_paper.continuing(root, DAY, OPEN + timedelta(hours=3)) is False
    # Previous-day sync stops once the saved order is terminal.
    assert sync.verified_report(root, DAY, "v02") == (
        reader,
        sha256(reader_before).hexdigest(),
    )
    destination = tmp_path / "fake-cloud"
    destination.mkdir()
    copied = destination / reader.name
    copied.write_bytes(source_bytes)
    old_copied = copied
    copied = destination / f"{DAY}-v2.html"
    copy = sync.VersionedCopy(
        reader,
        destination,
        lambda: sync.verified_report(root, DAY, "v02")[1]
        == sha256(reader_before).hexdigest(),
        lambda path: path.read_bytes() == reader_before,
        {
            "basename": copied.name,
            "sha256": sha256(reader_before).hexdigest(),
            "status": "reserved",
        },
        lambda: None,
        staging_path=tmp_path / "private.stage",
        history={"entries": []},
        expected=sha256(reader_before).hexdigest(),
        invalidate_receipt=lambda: None,
    )
    assert copy.copy_verified() == sha256(reader_before).hexdigest()
    assert copy.upload(sha256(reader_before).hexdigest())
    assert old_copied.read_bytes() == source_bytes
    copied.write_bytes(b"foreign destination")
    with pytest.raises(ValueError):
        copy.copy_verified()
    broker_before = list(sdk.calls)
    assert (
        paper_cli.main(["rehearse", str(root), DAY, "v02", "--release", RELEASE]) == 0
    )
    assert sdk.calls == broker_before
    assert reader.read_bytes() == reader_before
    # A tampered display cannot become authority through its own claimed hash.
    reader.write_text(html.replace("100 股", "999 股"))
    with pytest.raises(ValueError):
        paper_authority.latest_report(root, DAY, RELEASE)
    forged = json.loads((evidence / "paper-display.json").read_bytes())
    forged["display_sha256"] = sha256(reader.read_bytes()).hexdigest()
    private_input(evidence, "paper-display.json", forged)
    with pytest.raises(ValueError):
        sync.verified_report(root, DAY, "v02")

    # Prepare candidates against a fake immutable release; Git is the external
    # authority boundary, never a caller-supplied source.commit field.
    spec = importlib.util.spec_from_file_location("host_prepare", host / "prepare.py")
    preparation = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(preparation)
    release = tmp_path / ".config/trend-animals/skill-releases" / RELEASE
    source = release / "services/trend_v3/host"
    source.mkdir(parents=True)
    for name in preparation.SOURCES:
        (source / name).write_bytes((host / name).read_bytes())
    launcher = tmp_path / ".config/trend-animals/run-daily.py"
    launcher.write_text('SPACE_ID = "sp00000000"\n')
    identity = {"head": RELEASE, "dirty": ""}

    def git_identity(command, **kwargs):
        assert command[:3] == ["git", "-C", str(release)]
        return (
            identity["head"] + "\n" if command[3] == "rev-parse" else identity["dirty"]
        )

    monkeypatch.setattr(preparation.subprocess, "check_output", git_identity)
    output = tmp_path / "host-candidates"
    assert preparation.prepare(release, output) == RELEASE
    generated = (output / "daily_release.py").read_text()
    assert RELEASE in generated and str(release / "services/trend_v3") in generated
    identity["head"] = "0" * 40
    with pytest.raises(ValueError):
        preparation.prepare(release, tmp_path / "wrong-head")
    assert not (tmp_path / "wrong-head").exists()


@pytest.mark.parametrize("slow_reader", [False, True])
def test_daily_cycle_updates_first_market_before_next_open(
    tmp_path, monkeypatch, slow_reader
):
    from time import monotonic

    from trend_v3.paper_report import display_bytes

    hk_open = datetime.fromisoformat(f"{DAY}T09:30:00+08:00")
    clock = SimpleNamespace(at=hk_open - timedelta(minutes=1))
    started, release, closed = Event(), Event(), Event()
    partial_visible, full_visible = Event(), Event()
    observer_timed_out = Event()
    signaled_at = {}
    reads = []
    placements = []
    service = make_service(tmp_path)
    broker = service.broker
    broker.accounts["paper-hk"] = deepcopy(broker.accounts["paper-us"])
    broker.accounts["paper-hk"].update(
        currency="HKD",
        identity="fixture-hk-account",
        markets=["HK"],
        net_value="500000",
    )

    class Reader:
        environment = "SIMULATE"
        blocked = False

        def find_order(self, line, token, order_id, quantity):
            reads.append((line["code"], clock.at))
            if line["code"] == "HK.00005":
                # A read begun before the order ID is stored can be discarded.
                if slow_reader and partial_visible.is_set():
                    self.blocked = True
                    signaled_at.setdefault(started, monotonic())
                    started.set()
                    if not release.wait(5):
                        observer_timed_out.set()
                        raise AssertionError("independent observer watchdog expired")
                filled = quantity if clock.at >= hk_open + timedelta(minutes=1) else 7
                placement.accounts["paper-hk"]["positions"] = [
                    {
                        "code": line["code"],
                        "currency": "HKD",
                        "quantity": str(filled),
                        "notional": str(filled * 25),
                        "mark": "25",
                    }
                ]
                return {
                    "state": "filled" if filled == quantity else "active",
                    "id": order_id,
                    "filled": filled,
                    "filled_notional": str(filled * 25),
                }
            return {"state": "filled", "id": order_id, "filled": quantity}

        def snapshot(self):
            return deepcopy(placement.accounts)

        def close(self):
            if self.blocked:
                closed.set()

    class PlacementBroker(Broker):
        def receipt_reader(self):
            return Reader()

        def place_market(self, line, quantity, token, *, deadline=None, on_submit=None):
            if on_submit is not None:
                on_submit()
            placements.append((line["code"], clock.at))
            return {"state": "active", "id": line["code"], "filled": 0}

    placement = PlacementBroker()
    placement.accounts = broker.accounts
    service.broker = placement
    data, facts = two_market_inputs()
    facts["report_version"] = "v02"
    plan = service.plan(data, facts, now=clock.at)
    assert len(plan["lines"]) == 2
    assert service.approve(
        plan["id"],
        approval(plan, at=clock.at, delivered_at=clock.at.isoformat()),
        now=clock.at,
    )
    reader = tmp_path / "reader.html"
    original = b'<section id="simulation"><h2>Paper</h2><p>Pending</p></section>'
    snapshots = []

    def refresh():
        html = display_bytes(original, service.status(now=clock.at), DAY, "v02")
        reader.write_bytes(html)
        snapshots.append((clock.at, html))
        if b"<td>00005</td>" in html:
            if "7 股".encode() in html:
                signaled_at.setdefault(partial_visible, monotonic())
                partial_visible.set()
            if "400 股".encode() in html:
                signaled_at.setdefault(full_visible, monotonic())
                full_visible.set()

    milestone = started if slow_reader else full_visible
    observer_deadlines = {}

    def window_event():
        if hk_open < clock.at < hk_open + timedelta(minutes=1):
            return partial_visible
        if hk_open + timedelta(minutes=1) < clock.at < hk_open + timedelta(minutes=2):
            return milestone
        return None

    def assert_signaled_on_time(event, deadline):
        observed_at = signaled_at.get(event)
        assert observed_at is not None and observed_at <= deadline, (
            f"receipt observer milestone timed out at {clock.at}"
        )

    def wait(seconds):
        pending = window_event()
        if pending is not None:
            deadline = observer_deadlines.setdefault(pending, monotonic() + 1.0)
            if not pending.is_set():
                remaining = deadline - monotonic()
                if remaining > 0:
                    pending.wait(min(0.005, remaining))
                now = monotonic()
                if not pending.is_set():
                    assert now < deadline, (
                        f"receipt observer milestone missing at {clock.at}"
                    )
                    # Keep business time fixed and let wait_for_open poll again.
                    return
            assert_signaled_on_time(pending, deadline)

        clock.at += timedelta(seconds=seconds)
        pending = window_event()
        if pending is not None:
            observer_deadlines.setdefault(pending, monotonic() + 1.0)
        if hk_open + timedelta(minutes=2) < clock.at < OPEN - timedelta(seconds=30):
            assert milestone.wait(1)
            if milestone in observer_deadlines:
                assert_signaled_on_time(milestone, observer_deadlines[milestone])
            clock.at = OPEN - timedelta(seconds=30)
        if clock.at == OPEN:
            if not slow_reader:
                assert any(
                    at < OPEN
                    and "400 股".encode() in html
                    and "<td>00005</td>".encode() in html
                    for at, html in snapshots
                )
            else:
                assert started.is_set() and not release.is_set()

    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)
    monkeypatch.setattr(paper_cli, "sleep_open", wait)
    try:
        paper_cli.wait_for_open(service, plan, lambda: [], lambda reply: None, refresh)
        assert placements == [("HK.00005", hk_open), ("US.ABC", OPEN)]
        assert len(reads) > 1
        if not slow_reader:
            assert any("7 股".encode() in html for _, html in snapshots)
        else:
            assert signaled_at[partial_visible] <= signaled_at[started]
    finally:
        release.set()
        if slow_reader and started.is_set():
            assert closed.wait(5), "observer did not finish after release"
            assert not observer_timed_out.is_set(), (
                "independent observer watchdog expired"
            )


def test_attributed_position_uses_filled_quantity_and_weighted_entry(tmp_path):
    service = make_service(tmp_path)
    plan = prepare(service, "ABC")
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    service.broker.reply = {
        "state": "cancelled",
        "id": "first",
        "filled": 40,
        "filled_notional": "400",
    }
    service.submit(plan["id"], now=OPEN)
    service.broker.accounts["paper-us"]["positions"] = [
        {
            "code": "US.ABC",
            "currency": "USD",
            "quantity": "40",
            "mark": "12",
            "notional": "480",
        }
    ]
    service.broker.reconciled = service.broker.reply
    (terminal,) = service.reconcile(plan["id"], now=OPEN + timedelta(seconds=1))
    at = OPEN + timedelta(seconds=2)
    assert service.approve(plan["id"], retry_reply(plan, terminal, at, 60), now=at)
    service.broker.reply = {
        "state": "filled",
        "id": "second",
        "filled": 60,
        "filled_notional": "720",
    }
    assert service.submit(plan["id"], now=at, retry=True)[0]["state"] == "filled"
    service.broker.accounts["paper-us"]["positions"][0]["quantity"] = "100"
    service.broker.reconciled = service.broker.reply
    service.reconcile(plan["id"], now=at)
    positions = service.status(now=at)["holdings"]["positions"]
    assert len(positions) == 1
    assert (
        positions[0]["quantity"],
        positions[0]["average_entry"],
        positions[0]["unrealized_pnl"],
    ) == ("100", "11.2", "80.0")
    service.reconcile(plan["id"], now=at)
    assert service.status(now=at)["holdings"]["positions"] == positions


def test_open_positions_survive_report_revision_and_clear_on_verified_flat(tmp_path):
    service = make_service(tmp_path)
    plan = prepare(service, "ABC")
    service.approve(plan["id"], approval(plan), now=PREOPEN)
    service.broker.reply = {
        "state": "filled",
        "id": "first",
        "filled": 100,
        "filled_notional": "2000",
    }
    service.submit(plan["id"], now=OPEN)
    service.broker.accounts["paper-us"]["positions"] = [
        {"code": "US.ABC", "currency": "USD", "quantity": "100", "notional": "2000"}
    ]
    service.broker.reconciled = service.broker.reply
    service.reconcile(plan["id"], now=OPEN)
    tomorrow = service.session | {"date": "2026-11-25", "id": "next-day"}
    other = paper_entry.PaperEntry(service.database, service.broker, tomorrow)
    data, facts = report()
    data["date"] = "2026-11-25"
    # Empty frozen new-day evidence does not invent a new entry.
    at = PREOPEN + timedelta(days=1)
    next_plan = other.plan(data, facts | {"report_version": "v03"}, now=at)
    assert other.status(now=at)["holdings"]["positions"][0]["quantity"] == "100"
    service.broker.accounts["paper-us"]["positions"] = None
    other.reconcile(next_plan["id"], now=at)
    assert other.status(now=at)["holdings"]["positions"][0]["quantity"] == "100"
    service.broker.accounts["paper-us"]["positions"] = []
    other.reconcile(next_plan["id"], now=at)
    assert other.status(now=at)["holdings"]["positions"] == []
    assert service.status(now=OPEN)["holdings"]["positions"][0]["quantity"] == "100"
    service.broker.accounts["paper-us"]["positions"] = None
    other.reconcile(next_plan["id"], now=at)
    assert other.status(now=at)["holdings"]["verified_flat"] is False
    # An unrelated later account position cannot resurrect the old V3 fill.
    service.broker.accounts["paper-us"]["positions"] = [
        {"code": "US.ABC", "currency": "USD", "quantity": "100", "notional": "2000"}
    ]
    other.reconcile(next_plan["id"], now=at)
    assert all(
        p["quantity"] is None for p in other.status(now=at)["holdings"]["positions"]
    )


@pytest.mark.parametrize("case", ["unavailable-snapshot", "additional-fill"])
def test_reconcile_legacy_open_evidence_only_retires_observed_fills(tmp_path, case):
    from trend_v3.paper_store import transaction

    service = make_service(tmp_path)
    broker = service.broker
    plan = prepare(service, "ABC")
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    partial = case == "additional-fill"
    initial = 50 if partial else 100
    broker.reply = {
        "state": "cancelled" if partial else "filled",
        "id": "first",
        "filled": initial,
        "filled_notional": str(initial * 20),
    }
    [submitted] = service.submit(plan["id"], now=OPEN)
    assert submitted["filled"] == initial
    account = broker.accounts["paper-us"]
    position = {
        "code": "US.ABC",
        "currency": "USD",
        "quantity": str(initial),
        "average_entry": "20",
        "notional": str(initial * 20),
    }
    account["positions"] = [position]
    broker.reconciled = broker.reply
    at = OPEN + timedelta(seconds=1)
    [reconciled] = service.reconcile(plan["id"], now=at)

    def current_position():
        with transaction(service.database) as store:
            [row] = store.execute("SELECT body FROM positions")
        return json.loads(row["body"])

    # Retain the old persisted schema across the simulated upgrade.
    legacy = current_position()
    assert (legacy["quantity"], legacy["attribution_verified"]) == (str(initial), True)
    legacy.pop("observed_attempts", None)
    with transaction(service.database) as store:
        body = json.dumps(legacy)
        store.execute("UPDATE positions SET body=?", (body,))
        store.execute(
            "UPDATE position_history SET body=? WHERE as_of=?",
            (body, legacy["as_of"]),
        )

    at += timedelta(seconds=1)
    if partial:
        assert service.approve(
            plan["id"], retry_reply(plan, reconciled, at, 50), now=at
        )
        broker.reply = {
            "state": "filled",
            "id": "second",
            "filled": 50,
            "filled_notional": "1000",
        }
        [retried] = service.submit(plan["id"], now=at, retry=True)
        assert retried["state"] == "filled"
        broker.reconciled = broker.reply
    else:
        account["positions"] = None
        service.reconcile(plan["id"], now=at)
        unavailable = current_position()
        assert (unavailable["quantity"], unavailable["attribution_verified"]) == (
            "100",
            False,
        )

    at += timedelta(seconds=1)
    account["positions"] = []
    service.reconcile(plan["id"], now=at)
    flat = current_position()
    if partial:
        assert (
            flat["quantity"],
            flat["attribution_verified"],
            flat["flat_attempts"],
        ) == (
            None,
            False,
            {},
        )
    else:
        assert (
            flat["quantity"],
            flat["attribution_verified"],
            flat["flat_attempts"],
        ) == (
            "0",
            True,
            {submitted["attempt"]: 100},
        )

    at += timedelta(seconds=1)
    account["positions"] = [position | {"quantity": "100", "notional": "2000"}]
    service.reconcile(plan["id"], now=at)
    later = current_position()
    assert (later["quantity"], later["attribution_verified"]) == (
        ("100", True) if partial else (None, False)
    )


def test_unknown_or_mixed_account_valuation_is_not_attributed(tmp_path):
    service = make_service(tmp_path)
    plan = prepare(service, "ABC")
    service.approve(plan["id"], approval(plan), now=PREOPEN)
    service.broker.reply = {
        "state": "filled",
        "id": "own",
        "filled": 100,
        "filled_notional": "2000",
    }
    service.submit(plan["id"], now=OPEN)
    position = {
        "code": "US.ABC",
        "currency": "USD",
        "quantity": "100",
        "notional": "2000",
        "unrealized_pnl": "999",
        "average_entry": "10",
        "mark": "12",
    }
    service.broker.accounts["paper-us"]["positions"] = [position]
    service.broker.reconciled = service.broker.reply
    service.reconcile(plan["id"], now=OPEN)
    row = service.status(now=OPEN)["holdings"]["positions"][0]
    assert row["unrealized_pnl"] is None
    position.update(average_entry="20", unrealized_pnl="0", mark="20")
    service.reconcile(plan["id"], now=OPEN)
    assert service.status(now=OPEN)["holdings"]["positions"][0]["unrealized_pnl"] == "0"
    position["quantity"] = "200"
    service.reconcile(plan["id"], now=OPEN)
    assert (
        service.status(now=OPEN)["holdings"]["positions"][0]["unrealized_pnl"] is None
    )
    # Entirely synthetic account/position values. The broker's pl_val fallback
    # is not a verified loss when its exact PnL and mark are unavailable.
    raw = {
        "acc_id": 123,
        "code": "US.ABC",
        "currency": "USD",
        "qty": 100,
        "cost_price": "20",
        "cost_price_valid": True,
        "nominal_price": "0",
        "market_val": "0",
        "unrealized_pl": "N/A",
        "pl_val_valid": True,
        "pl_val": "-2000",
    }
    account = {
        "id": 123,
        "category": "securities",
        "currency": "USD",
        "trade_market": "US",
    }
    service.broker.accounts["paper-us"]["positions"] = [
        FutuPaperBroker.position(raw, account)
    ]
    service.reconcile(plan["id"], now=OPEN)
    assert (
        service.status(now=OPEN)["holdings"]["positions"][0]["unrealized_pnl"] is None
    )
    from trend_v3.paper_report import simulation_section
    paper = service.status(now=OPEN)
    paper["report_version"] = paper["holdings"]["report_version"] = "v02"
    html = simulation_section(paper, DAY, "v02")
    assert '<td class="">—</td>' in html
    assert "−US$2,000.00" not in html
    raw["unrealized_pl"] = "-12.50"
    service.broker.accounts["paper-us"]["positions"] = [
        FutuPaperBroker.position(raw, account)
    ]
    service.reconcile(plan["id"], now=OPEN)
    assert (
        service.status(now=OPEN)["holdings"]["positions"][0]["unrealized_pnl"]
        == "-12.50"
    )
    raw["unrealized_pl"] = "0"
    service.broker.accounts["paper-us"]["positions"] = [
        FutuPaperBroker.position(raw, account)
    ]
    service.reconcile(plan["id"], now=OPEN)
    assert service.status(now=OPEN)["holdings"]["positions"][0]["unrealized_pnl"] == "0"
    raw.update(unrealized_pl="N/A", nominal_price="21", market_val="2100")
    service.broker.accounts["paper-us"]["positions"] = [
        FutuPaperBroker.position(raw, account)
    ]
    service.reconcile(plan["id"], now=OPEN)
    assert (
        service.status(now=OPEN)["holdings"]["positions"][0]["unrealized_pnl"] == "100"
    )
    manual = {
        "schema": "trend-v3-manual-holdings.v1",
        "strategy": "trend-v3",
        "environment": "SIMULATE",
        "date": DAY,
        "report_version": "v1",
        "account": "manual-crypto",
        "positions": [
            {
                "code": "BTC",
                "market": "CRYPTO",
                "product": "crypto",
                "currency": "USD",
                "quantity": "0.025",
                "average_entry": "64000",
                "unrealized_pnl": None,
            }
        ],
    }
    assert not service.record_manual_holdings(manual, {}, now=OPEN)
    assert service.record_manual_holdings(
        manual, {"proof": "synthetic-test-authority"}, now=OPEN
    )
    assert any(
        p["quantity"] == "0.025" and p["unrealized_pnl"] is None
        for p in service.status(now=OPEN)["holdings"]["positions"]
    )


def test_manual_holdings_requires_matching_original_user_snapshot(
    tmp_path, monkeypatch, capsys
):
    data, _ = report()
    root, live, _ = daily_reader(tmp_path, data)
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live)
    capsys.readouterr()
    snapshot = {
        "schema": "trend-v3-manual-holdings.v1",
        "strategy": "trend-v3",
        "environment": "SIMULATE",
        "date": DAY,
        "report_version": "v02",
        "account": "manual-crypto",
        "positions": [
            {
                "code": "BTC",
                "market": "CRYPTO",
                "product": "crypto",
                "currency": "USD",
                "quantity": "0.025",
                "average_entry": "64000",
                "unrealized_pnl": None,
            }
        ],
    }
    path = private_input(root, "manual.json", snapshot)
    assert invoke("manual-holdings", str(path)) == 2
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "模拟持仓 " + paper_entry.encode(snapshot), clock.at)
    assert invoke("manual-holdings", str(path)) == 0
    html = (root / "reports" / f"{DAY}.html").read_text()
    assert "0.025 BTC" in html and "US$64,000.00" in html
    assert sdk.calls == sdk.quote_calls == sdk.writes == []
    snapshot["positions"][0]["quantity"] = "0"
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "模拟持仓 " + paper_entry.encode(snapshot), clock.at)
    private_input(root, "manual.json", snapshot)
    assert invoke("manual-holdings", str(path)) == 0
    snapshot["positions"][0]["quantity"] = "0.025"
    private_input(root, "manual.json", snapshot)
    assert invoke("manual-holdings", str(path)) == 2
    assert "0.025 BTC" not in (root / "reports" / f"{DAY}.html").read_text()
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


BRIDGE_SCHEMA = "trend-v3-daily-observations/v1"
BRIDGE_SELECTION = "trend-v3-paper-evidence/v2"
PRIVATE_RELEASE = "a" * 64
DEC8 = "2026-12-08"
DEC7 = "2026-12-07"
DEC8_BOARD_VERSION = "12/08 09:10"
DEC8_COMPONENT_VERSION = "12/08 07:50"
LAODENG = "老登资产代表"
DEC8_STOCKS = (
    ("600887.SH", "伊利股份", 99, "热"),
    ("601838.SH", "成都银行", 95, "热"),
    ("000538.SZ", "云南白药", 94, "沸"),
    ("603766.SH", "隆鑫通用", 93, "热"),
    ("600132.SH", "重庆啤酒", 91, "沸"),
    ("600018.SH", "上港集团", 89, "热"),
    ("603345.SH", "安井食品", 88, "热"),
    ("600642.SH", "申能股份", 85, "热"),
    ("601766.SH", "中国中车", 83, "热"),
    ("600926.SH", "杭州银行", 83, "热"),
    ("000423.SZ", "东阿阿胶", 81, "热"),
)


def dec8_bridge(
    root, groups, *, original_scores=None, cutoff=None, report_day=DEC8, data_day=None,
):
    """Freeze synthetic native observations and their prior-day close."""
    report_date = datetime.fromisoformat(report_day).date()
    data_day = data_day or (report_date - timedelta(days=1)).isoformat()
    cutoff = cutoff or f"{report_day}T08:30:00+08:00"
    info = {
        "report_date": report_day, "revision": "v02", "cutoff": cutoff,
        "source": {"commit": RELEASE}, "projection_sha256": "b" * 64,
        "selection_sha256": "c" * 64,
    }
    binding = {field: info[field] for field in paper_evidence.BRIDGE_SCOPE}
    projection = {
        "date": report_day, "cutoff": cutoff, "board_version": DEC8_BOARD_VERSION,
        "board_date": None,
        "selection_mode": "threshold-v1", "long": [],
    }
    collection = projection["collection"] = {
        "targets": {"CN": data_day, "参考汇率": None},
        "target_evidence": {"CN": {
            "state": "verified", "kind": "equity", "report_date": report_day,
            "basis_date": data_day, "covered_through": data_day, "sessions": [data_day],
            "source": "fixture verified CN calendar",
        }},
        "evidence": {},
    }
    parents = []
    collection["parent_board"] = {
        "state": "verified", "complete": True, "observed_at": cutoff,
        "version": DEC8_BOARD_VERSION,
        "source": "fixture board", "groups": parents, "row_count": len(groups),
    }
    observations, records, components = [], [], []
    native_path = f"{report_day}/v02/bridge-native.json"
    components_path = f"{report_day}/v02/component-observations.json"
    frame = "frames/laodeng.png#row"
    for index, (group, board_strength, indicator, members) in enumerate(groups):
        parents.append({
            "name": group, "indicator": indicator, "market": None,
            "strength": board_strength, "row_date": data_day,
        })
        direct = []
        coverage = {"state": "complete", "instrument_ids": []}
        projection["long"].append({
            "name": group, "board_strength": board_strength, "direct": direct,
            "coverage": coverage,
        })
        collection["evidence"][f"/long/{index}/coverage"] = receipt(
            group, coverage, market="BOARD", kind=None, day=data_day,
            version=DEC8_BOARD_VERSION,
        )
        for offset, member in enumerate(members):
            code, name, strength, current, kind, labels, state = member
            owner = f"CN-{code}"
            coverage["instrument_ids"].append(owner)
            direct.append({
                "code": code, "name": name, "market": "CN", "currency": "CNY",
                "instrument_type": kind, "instrument_id": owner, "data_date": data_day,
            })
            where = f"{native_path}#$.data[{len(records)}]"
            records.append({
                "tmId": owner, "tickerSymbol": code, "asset": "CN",
                "asOfDate": data_day,
                "trendTemperaturePrev": "温", "trendTemperatureCurr": current,
                "tickerLabels": labels, "indicator": None,
            })
            row = {
                "projection_path": f"/long/{index}/direct/{offset}", "identity": owner,
                "code": code, "name": name, "market": "CN", "instrument_type": kind,
                "currency": "CNY", "direction": "long", "group": group,
                "section": "大类直属", "target_day": data_day, "actual_day": data_day,
                "state": state, "removed": False,
                "report_action": (
                    "first_observation" if state == "qualified" else "none"
                ),
                "missing_fields": [],
                "facts": {
                    "previous": {
                        "value": "温", "source": where + "#trendTemperaturePrev",
                    },
                    "current": {
                        "value": current, "source": where + "#trendTemperatureCurr",
                    },
                    "labels": {"value": labels, "source": where + "#tickerLabels"},
                },
            }
            if strength is not None:
                row["class_page_evidence"] = {
                    "state": "verified", "class_page_strength": strength,
                    "evidence_source": f"{components_path}#records[{len(components)}]",
                    "class_page_source": frame,
                    "class_page_version": DEC8_COMPONENT_VERSION,
                }
                components.append({
                    "group": group, "direction": "long", "report_date": report_day,
                    "identity": owner, "code": code, "market": "CN",
                    "instrument_type": kind, "data_date": data_day, "state": "verified",
                    "class_page_version": DEC8_COMPONENT_VERSION,
                    "class_page_source": frame,
                    "class_page_strength": (original_scores or {}).get(code, strength),
                })
            observations.append(row)
    directory = root / report_day / "v02"
    directory.mkdir(parents=True, mode=0o700)
    native = private_input(
        directory, "bridge-native.json", {"data": records, "observed_at": cutoff},
    )
    source = {"path": native_path, "sha256": sha256(native.read_bytes()).hexdigest()}
    for row in observations:
        row["sources"] = [source]
    component_file = private_input(
        directory, "component-observations.json",
        {"board_version": DEC8_BOARD_VERSION, "records": components},
    )
    frame_file = root / report_day / frame.split("#")[0]
    frame_file.parent.mkdir(mode=0o700)
    frame_file.write_bytes(b"synthetic component-page frame")
    frame_file.chmod(0o600)
    selection = binding | {
        "schema": BRIDGE_SELECTION,
        "daily_bridge": binding | {
            "schema": BRIDGE_SCHEMA, "private_version": PRIVATE_RELEASE,
            "observations": observations,
            "display_sources": [
                {"path": str(path.relative_to(root)),
                 "sha256": sha256(path.read_bytes()).hexdigest()}
                for path in (component_file, frame_file)
            ],
        },
    }
    return projection, selection, info


@pytest.mark.parametrize(
    "cutoff", ["2026-12-08T21:05:00+08:00", "2026-12-09T09:35:00+08:00"]
)
def test_lagging_composite_parent_excluded_from_plan_and_handoff_until_updated(
    tmp_path,
    delivery_host,
    cutoff,
):
    report_day = "2026-12-09"
    evidence = tmp_path / "reports/_evidence"
    bundle = dec8_bridge(
        evidence,
        [
            (
                LAODENG,
                83,
                "green",
                [
                    (
                        "600566.SH",
                        "济川药业",
                        85,
                        "热",
                        "stock",
                        ["温转热"],
                        "qualified",
                    ),
                ],
            ),
        ],
        cutoff=cutoff,
        report_day=report_day,
    )
    projection, selection, info = bundle
    collection = projection["collection"]
    add_mixed_parent_targets(collection, report_day, DEC8, DEC8)
    [parent] = collection["parent_board"]["groups"]
    parent.update(row_date=DEC7, temperature="温")
    [row] = paper_facts.retained_bridge(
        projection, selection, info, evidence, for_paper=True
    )
    assert row["state"] == "qualified"
    now = datetime.fromisoformat(cutoff) + timedelta(minutes=5)
    sdk = BridgeOpenD()
    sdk.snapshot_time = f"{DEC8} 15:00:00"
    config = paper_settings()
    config["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    broker = FutuPaperBroker(config, sdk=sdk)

    def preflight():
        [item] = paper_facts.preflight_observations(
            [row],
            projection,
            selection,
            evidence,
            broker,
            now,
            allow_late=True,
        ).values()
        return item

    def plan(db):
        service = paper_entry.PaperEntry(
            tmp_path / db, broker, session() | {"date": report_day}
        )
        return paper_cli.plan_report(service, bundle, evidence, now)

    def phase():
        created = datetime.fromisoformat(f"{DEC8}T20:00:00+08:00")
        owner = {"day": report_day, "created_ms": int(created.timestamp() * 1000)}
        return delivery_host.handoff_phase(
            tmp_path, tmp_path, owner, info, now, frozen=bundle
        )

    assert preflight().get("reason") == "parent_market_data_unverified"
    blocked = plan("blocked.sqlite")
    assert blocked["lines"] == []
    assert blocked["skipped"] == [
        {"code": "600566.SH", "reason": "parent_market_data_unverified"}
    ]
    assert "父类行情日期或观察证据待核" in str(blocked["display"])
    assert sdk.quote_calls == []
    if cutoff.startswith(DEC8):
        assert phase() is None

    parent["row_date"] = DEC8
    if not cutoff.startswith(DEC8):
        sdk.snapshot_time = f"{report_day} 09:40:00"
    assert "route" in preflight()
    assert [line["code"] for line in plan("updated.sqlite")["lines"]] == ["SH.600566"]
    if cutoff.startswith(DEC8):
        assert phase() == "planning"

    mixed = deepcopy(projection)
    mixed["date"] = "2026-11-27"
    add_mixed_parent_targets(
        mixed["collection"], mixed["date"], "2026-11-26", "2026-11-25"
    )
    [mixed_parent] = mixed["collection"]["parent_board"]["groups"]
    members = [
        row | {"market": market, "target_day": day}
        for market, day in (("CN", "2026-11-26"), ("US", "2026-11-25"))
    ]
    mixed_parent["row_date"] = "2026-11-25"
    for member in members:
        assert (
            paper_evidence.parent_class_entry_gap(mixed, member)
            == "parent_market_data_unverified"
        )
    mixed_parent["row_date"] = "2026-11-26"
    for member in members:
        assert paper_evidence.parent_class_entry_gap(mixed, member) is None


def add_mixed_parent_targets(collection, report_day, basis, us_day):
    for market, expected in (("CN", basis), ("HK", basis), ("US", us_day)):
        collection["targets"][market] = expected
        collection["target_evidence"][market] = {
            "state": "verified",
            "kind": "equity",
            "report_date": report_day,
            "basis_date": basis,
            "covered_through": basis,
            "sessions": [expected],
            "source": f"fixture verified {market} calendar",
        }


def test_parent_class_temperature_and_strength_gate_blocks_flat_or_mismatched_entries(
    tmp_path,
    delivery_host,
):
    cutoff = f"{DEC7}T21:05:00+08:00"
    evidence = tmp_path / "reports/_evidence"
    bundle = dec8_bridge(
        evidence,
        [
            (
                LAODENG,
                83,
                "green",
                [
                    (
                        "600566.SH",
                        "济川药业",
                        85,
                        "热",
                        "stock",
                        ["温转热"],
                        "qualified",
                    ),
                ],
            ),
            (
                "股指期权",
                83,
                "green",
                [
                    (
                        "90007852",
                        "深证100ETF沽3月4100",
                        83,
                        "热",
                        "option",
                        ["温转热"],
                        "qualified",
                    ),
                ],
            ),
        ],
        cutoff=cutoff,
    )
    projection, selection, info = bundle
    board = projection["collection"]["parent_board"]
    parent, option = board["groups"]
    parent.update(strength=77, temperature="平")
    option["temperature"] = "平"
    rows = paper_facts.retained_bridge(
        projection, selection, info, evidence, for_paper=True
    )
    now = datetime.fromisoformat(cutoff) + timedelta(minutes=5)
    sdk = BridgeOpenD()
    sdk.snapshot_time = f"{DEC7} 15:00:00"
    config = paper_settings()
    config["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    broker = FutuPaperBroker(config, sdk=sdk)

    def reasons():
        facts = paper_facts.preflight_observations(
            rows,
            projection,
            selection,
            evidence,
            broker,
            now,
            allow_late=True,
        )
        return {
            item["observation"]["group"]: item.get("reason") for item in facts.values()
        }

    assert reasons() == {
        LAODENG: "parent_class_strength_ineligible",
        "股指期权": "parent_class_temperature_ineligible",
    }
    parent["strength"] = 83
    assert reasons() == dict.fromkeys(
        (LAODENG, "股指期权"),
        "parent_class_temperature_ineligible",
    )
    service = paper_entry.PaperEntry(
        tmp_path / "flat.sqlite",
        broker,
        session() | {"date": DEC8},
    )
    plan = paper_cli.plan_report(service, bundle, evidence, now)
    assert plan["lines"] == []
    assert "大类当前温度不符合该方向开仓纪律（大类为平或反向）" in str(plan["display"])
    owner = {
        "day": DEC8,
        "created_ms": int(datetime.fromisoformat(cutoff).timestamp() * 1000),
    }
    assert (
        delivery_host.handoff_phase(tmp_path, tmp_path, owner, info, now, frozen=bundle)
        is None
    )
    assert sdk.quote_calls == []

    collection = projection["collection"]
    collection["targets"]["HK"] = DEC7
    collection["target_evidence"]["HK"] = {
        "state": "verified", "kind": "equity", "report_date": DEC8,
        "basis_date": DEC7, "covered_through": DEC7, "sessions": [DEC7],
        "source": "fixture verified HK calendar",
    }
    short = {"group": "港股", "direction": "short", "target_day": DEC7}
    short_parent = {"name": "港股", "market": "HK", "row_date": DEC7, "strength": 20}
    board["groups"].append(short_parent)
    for value in ("平", "温"):
        short_parent["temperature"] = value
        assert (
            paper_evidence.parent_class_entry_gap(
                projection,
                short,
            )
            == "parent_class_temperature_ineligible"
        )
    short_parent["temperature"] = "凉"
    assert paper_evidence.parent_class_entry_gap(projection, short) is None

    del short_parent["temperature"]
    assert (
        paper_evidence.parent_class_entry_gap(
            projection,
            short,
        )
        == "parent_class_temperature_unverified"
    )
    del parent["temperature"]
    del option["temperature"]
    assert paper_evidence.parent_class_entry_gap(projection, short) is None
    board["temperature_schema"] = 1
    for value in (None, "不可辨认"):
        short_parent["temperature"] = value
        assert (
            paper_evidence.parent_class_entry_gap(
                projection,
                short,
            )
            == "parent_class_temperature_unverified"
        )


def test_long_observation_signal_includes_boiling():
    assert paper_evidence.observation_signal("long", "温", "沸", ["温转热"])
    assert paper_evidence.observation_signal("long", "平", "沸", ["温转热"])
    assert paper_evidence.observation_signal("long", None, None, ["温转热"])
    assert paper_evidence.observation_signal("short", None, None, ["凉转寒"])
    assert not paper_evidence.observation_signal("long", "温", "沸", ["开香槟"])
    assert not paper_evidence.observation_signal("long", None, None, [])
    assert not paper_evidence.observation_signal("long", 123, "热", ["温转热"])
    assert not paper_evidence.observation_signal("long", "温", True, ["温转热"])
    assert not paper_evidence.observation_signal("long", "温", "热", ["温转热", ""])


@pytest.mark.parametrize("option_score", [79, 80])
def test_dec8_bridge_qualifies_all_verified_laodeng_hits(tmp_path, option_score):
    stocks = [
        (code, name, score, current, "stock",
         ["温转热", "开香槟"] if code == "600887.SH" else ["温转热"], "qualified")
        for code, name, score, current in DEC8_STOCKS
    ]
    stocks.append(("fixture-80", "80边界", 80, "热", "stock", ["温转热"], "qualified"))
    projection, selection, info = dec8_bridge(tmp_path, [
        (LAODENG, 80, "green", stocks),
        ("股指期权", 87, None, [
            ("90007852", "深证100ETF沽3月4100", option_score,
             "热", "option", ["温转热"], "qualified"),
        ]),
    ])
    rows = paper_evidence.bridge_observations(projection, selection, info)
    expected_codes = [stock[0] for stock in stocks] + ["90007852"]
    assert [row["code"] for row in rows] == expected_codes
    assert all(paper_evidence.member_page_strength_eligible(row) for row in rows[:-1])
    option = rows[-1]
    assert paper_evidence.member_page_strength_eligible(option) is (option_score == 80)
    assert paper_facts.verify_member_page_strength(
        projection, selection, option, tmp_path,
    ) is (option_score == 80)


@pytest.mark.parametrize(("member", "state"), [
    (("000651.SZ", "格力电器", 75, "热", ["温转热"]), "verified"),
    (("fixture-79", "79边界", 79, "热", ["温转热"]), "verified"),
    (("fixture-hk", "港股", 79, "热", ["温转热"]), "verified"),
    (("001872.SZ", "招商港口", 80, "温", []), "verified"),
    (("fixture-missing", "缺证明", None, "热", ["温转热"]), None),
    (("fixture-invalid", "强度无效", "NaN", "热", ["温转热"]), "verified"),
    (("fixture-boolean", "布尔强度", True, "热", ["温转热"]), "verified"),
    (("fixture-high", "越界强度", 101, "热", ["温转热"]), "verified"),
    (("fixture-withdrawn", "撤回证明", 99, "热", ["温转热"]), "withdrawn"),
    (("fixture-no-state", "缺核实状态", 99, "热", ["温转热"]), None),
])
def test_dec8_bridge_rejects_laodeng_without_own_verified_strength(
    tmp_path, member, state,
):
    code, name, score, current, labels = member
    projection, selection, info = dec8_bridge(tmp_path, [
        (LAODENG, 80, "green", [
            (code, name, score, current, "stock", labels, "qualified"),
        ]),
    ])
    [row] = selection["daily_bridge"]["observations"]
    if state is not None:
        row["class_page_evidence"]["state"] = state
    elif score is not None:
        del row["class_page_evidence"]["state"]
    if not labels:
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            paper_evidence.bridge_observations(projection, selection, info)
    else:
        assert not paper_evidence.member_page_strength_eligible(row)


@pytest.mark.parametrize("tampered_row_source", [False, True])
def test_dec8_paper_plan_isolates_mismatched_component_strength(
    tmp_path, tampered_row_source,
):
    projection, selection, info = dec8_bridge(tmp_path, [
        (LAODENG, 80, "green", [
            ("000651.SZ", "格力电器", 80, "热", "stock", ["温转热"], "qualified"),
            ("600887.SH", "伊利股份", 99, "热", "stock", ["温转热"], "qualified"),
        ]),
    ], original_scores={"000651.SZ": 79})
    if tampered_row_source:
        bridge = selection["daily_bridge"]
        row = bridge["observations"][0]
        path = f"{DEC8}/v02/component-card.json"
        original = b'{"records":[]}'
        row["sources"].append({"path": path, "sha256": sha256(original).hexdigest()})
        row["class_page_evidence"]["evidence_source"] = path + "#records[0]"
        (tmp_path / path).write_bytes(b'{"records":[{}]}')
        (tmp_path / path).chmod(0o600)
    sdk = BridgeOpenD()
    sdk.snapshot_time = f"{DEC7} 15:00:00"
    config = paper_settings()
    config["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    service = paper_entry.PaperEntry(
        tmp_path / "paper.sqlite", FutuPaperBroker(config, sdk=sdk),
        session() | {"date": DEC8},
    )
    plan = paper_cli.plan_report(
        service, (projection, selection, info), tmp_path,
        datetime.fromisoformat(f"{DEC8}T08:32:00+08:00"),
    )
    assert [line["code"] for line in plan["lines"]] == ["SH.600887"]
    assert plan["skipped"] == [
        {"code": "000651.SZ", "reason": "observation_unverified"},
    ]
    assert "第1项 | " in plan["display"]
    assert all("000651" not in str(params) for _, params in sdk.quote_calls)
    assert sdk.writes == []


@pytest.mark.parametrize("option_only", [True, False])
def test_dec8_evening_handoff_checks_paper_entry_eligibility(
    tmp_path, delivery_host, option_only,
):
    evidence = tmp_path / "reports/_evidence"
    cutoff = datetime.fromisoformat(f"{DEC7}T20:00:00+08:00")
    groups = (
        [("股指期权", 87, None, [
            ("90007852", "深证100ETF沽3月4100", None,
             "热", "option", ["温转热"], "qualified"),
        ])] if option_only else [(LAODENG, 80, "green", [
            ("000651.SZ", "格力电器", 80, "热", "stock", ["温转热"], "qualified"),
        ])]
    )
    projection, selection, info = dec8_bridge(
        evidence, groups, original_scores={"000651.SZ": 79}, cutoff=cutoff.isoformat(),
    )
    owner = {"day": DEC8, "created_ms": int(cutoff.timestamp() * 1000)}
    assert delivery_host.handoff_phase(
        tmp_path, tmp_path, owner, info, cutoff + timedelta(seconds=1),
        frozen=(projection, selection, info),
    ) is None


def dec8_preflight_plan(root, bundle, now):
    sdk = BridgeOpenD()
    sdk.snapshot_time = f"{DEC7} 15:00:00"
    config = paper_settings()
    config["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    service = paper_entry.PaperEntry(
        root / "paper.sqlite", FutuPaperBroker(config, sdk=sdk),
        session() | {"date": DEC8},
    )
    plan = paper_cli.plan_report(service, bundle, root, now)
    assert sdk.writes == []
    return plan


def retain_dec8_component(root, selection, document):
    name = "component-observations.json"
    path = f"{DEC8}/v02/{name}"
    evidence = private_input(root / DEC8 / "v02", name, document)
    bridge = selection["daily_bridge"]
    sources = [source for source in bridge["display_sources"] if source["path"] != path]
    sources.append({"path": path, "sha256": sha256(evidence.read_bytes()).hexdigest()})
    bridge["display_sources"] = sources
    return path


@pytest.mark.parametrize(
    "version_gap", [None, "board", "component", "missing-component"],
)
def test_dec8_producer_versions_bind_independently_for_plan_and_handoff(
    tmp_path, delivery_host, version_gap,
):
    root = tmp_path / "reports/_evidence"
    cutoff = datetime.fromisoformat(f"{DEC7}T20:00:00+08:00")
    bundle = dec8_bridge(root, [(LAODENG, 80, "green", [
        ("600887.SH", "伊利股份", 99, "热", "stock", ["温转热"], "qualified"),
    ])], cutoff=cutoff.isoformat())
    report, selection, info = bundle
    component_version = DEC8_COMPONENT_VERSION
    [row] = selection["daily_bridge"]["observations"]
    proof = row["class_page_evidence"]
    proof["class_page_version"] = component_version
    [asset] = report["long"][0]["direct"]
    report["signal_search"] = {"component_pages": [{
        "group": LAODENG, "state": "verified", "version": report["board_version"],
        "observed_at": cutoff.isoformat(), "source": proof["class_page_source"],
        "component_page": {
            "kind": "class_components", "group": LAODENG, "direction": "long",
            "version": component_version, "report_date": DEC8, "column": "强度",
        },
        "members": [asset | {
            "state": "verified", "removed": False, "class_page_strength": 99,
            "class_page_position": 1, "class_page_version": component_version,
            "class_page_source": proof["class_page_source"],
        }],
    }]}
    document = collect_component_observations(tmp_path, report)
    [component] = document["records"]
    if version_gap == "board":
        document["board_version"] = "different board"
    elif version_gap == "component":
        proof["class_page_version"] = "different components"
    elif version_gap == "missing-component":
        del component["class_page_version"]
    retain_dec8_component(root, selection, document)
    expected = version_gap is None
    eligible = paper_facts.verify_member_page_strength(report, selection, row, root)
    assert eligible is expected
    now = cutoff + timedelta(seconds=1)
    owner = {"day": DEC8, "created_ms": int(cutoff.timestamp() * 1000)}
    assert delivery_host.handoff_phase(
        tmp_path, tmp_path, owner, info, now, frozen=bundle,
    ) == ("planning" if expected else None)
    plan = dec8_preflight_plan(root, bundle, now)
    expected_codes = ["SH.600887"] if expected else []
    assert [line["code"] for line in plan["lines"]] == expected_codes
    if not expected:
        assert plan["skipped"] == [
            {"code": "600887.SH", "reason": "observation_unverified"},
        ]


def dec8_component_isolation_fixture(root):
    bundle = dec8_bridge(root, [
        (LAODENG, 80, "green", [
            ("000651.SZ", "格力电器", 89, "热", "stock", ["温转热"], "qualified"),
        ]),
        ("另一大类", 87, None, [
            ("600887.SH", "伊利股份", 92, "热", "stock",
             ["温转热"], "qualified"),
        ]),
    ])
    _, selection, _ = bundle
    bridge = selection["daily_bridge"]
    _, sibling = bridge["observations"]
    proof = sibling["class_page_evidence"]
    relative, _ = proof["evidence_source"].split("#", 1)
    document = json.loads((root / relative).read_bytes())
    first, second = document["records"]
    retain_dec8_component(root, selection, document | {"records": [first]})

    frame = private_input(root / DEC8 / "frames", "sibling.png", {"sibling": True})
    proof["class_page_source"] = second["class_page_source"] = "frames/sibling.png#row"
    independent = root / DEC8 / "v02" / "sibling"
    independent.mkdir(mode=0o700)
    source = private_input(independent, "component-observations.json", {
        **document, "records": [second],
    })
    proof["evidence_source"] = f"{source.relative_to(root)}#records[0]"
    for path in (source, frame):
        bridge["display_sources"].append({
            "path": str(path.relative_to(root)),
            "sha256": sha256(path.read_bytes()).hexdigest(),
        })
    return bundle


@pytest.mark.parametrize(("place", "clock"), [
    ("envelope", "observed_at"), ("envelope", "received_at"),
    ("record", "observed_at"), ("proof", "received_at"),
])
def test_dec8_component_post_cutoff_proof_skips_only_affected_row(
    tmp_path, place, clock,
):
    bundle = dec8_component_isolation_fixture(tmp_path)
    _, selection, _ = bundle
    [row, _] = selection["daily_bridge"]["observations"]
    proof = row["class_page_evidence"]
    path = proof["evidence_source"].split("#", 1)[0]
    document = json.loads((tmp_path / path).read_bytes())
    holder = {"envelope": document, "record": document["records"][0], "proof": proof}
    holder[place][clock] = f"{DEC8}T09:30:00+08:00"
    retain_dec8_component(tmp_path, selection, document)
    plan = dec8_preflight_plan(
        tmp_path, bundle, datetime.fromisoformat(f"{DEC8}T08:32:00+08:00"),
    )
    assert [line["code"] for line in plan["lines"]] == ["SH.600887"]
    assert plan["skipped"] == [
        {"code": "000651.SZ", "reason": "observation_unverified"},
    ]


@pytest.mark.parametrize("corrupt_signal_frame", [False, True])
def test_dec8_certified_intersection_keeps_strength_frame_isolated(
    tmp_path, corrupt_signal_frame,
):
    bundle = dec8_component_isolation_fixture(tmp_path)
    _, selection, info = bundle
    [row, _] = selection["daily_bridge"]["observations"]
    native = json.loads((tmp_path / row["sources"][0]["path"]).read_bytes())
    certified = native["data"][0] | {"observed_at": info["cutoff"]}
    frame_fields = ("detail_source", "class_page_source", "signal_row_source",
                    "exact_search_source")
    for field in frame_fields:
        frame = f"frames/signal-{field}.png"
        file = tmp_path / DEC8 / frame
        file.write_bytes(field.encode())
        file.chmod(0o600)
        certified[field] = frame
        row["sources"].append({
            "path": f"{DEC8}/{frame}", "sha256": sha256(file.read_bytes()).hexdigest(),
        })
    strength_frame = row["class_page_evidence"]["class_page_source"]
    if corrupt_signal_frame:
        certified["class_page_source"] = strength_frame
    path = f"{DEC8}/v02/signal-evidence-index.json"
    index = private_input(
        tmp_path / DEC8 / "v02", "signal-evidence-index.json",
        {"certified_intersections": [certified]},
    )
    row["sources"].append({
        "path": path, "sha256": sha256(index.read_bytes()).hexdigest(),
    })
    strength = f"{DEC8}/frames/laodeng.png"
    row["sources"].append({"path": strength, "sha256": sha256(
        (tmp_path / strength).read_bytes(),
    ).hexdigest()})
    row["report_date"] = DEC8
    for fact in row["facts"].values():
        native_field = fact["source"].rsplit("#", 1)[-1]
        fact["source"] = f"{path}#$.certified_intersections[0]#{native_field}"
    now = datetime.fromisoformat(f"{DEC8}T08:32:00+08:00")
    if corrupt_signal_frame:
        (tmp_path / strength).write_bytes(b"tampered shared signal frame")
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            dec8_preflight_plan(tmp_path, bundle, now)
    else:
        (tmp_path / strength).write_bytes(b"tampered strength")
        plan = dec8_preflight_plan(tmp_path, bundle, now)
        assert [line["code"] for line in plan["lines"]] == ["SH.600887"]
        assert plan["skipped"] == [
            {"code": "000651.SZ", "reason": "observation_unverified"},
        ]


def test_dec8_mixed_bridge_skips_option_and_numbers_stock_lines(tmp_path):
    projection, selection, info = dec8_bridge(tmp_path, [
        ("股指期权", 87, None, [
            ("90007852", "深证100ETF沽3月4100", 80,
             "热", "option", ["温转热"], "qualified"),
        ]),
        (LAODENG, 80, "green", [
            ("600887.SH", "伊利股份", 99,
             "热", "stock", ["温转热", "开香槟"], "qualified"),
            ("000538.SZ", "云南白药", 94, "沸", "stock", ["温转热"], "qualified"),
        ]),
    ])
    sdk = BridgeOpenD()
    sdk.snapshot_time = f"{DEC7} 15:00:00"
    config = paper_settings()
    config["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    broker = FutuPaperBroker(config, sdk=sdk)
    service = paper_entry.PaperEntry(
        tmp_path / "paper.sqlite", broker, session() | {"date": DEC8},
    )
    now = datetime.fromisoformat(f"{DEC8}T08:32:00+08:00")
    report, facts = paper_facts.produce(
        projection, selection, info, tmp_path, broker, now,
    )
    plan = paper_cli.public_plan(service.plan(report, facts, now=now))
    assert plan["execution"] == "awaiting_scheduled_tab_approval"
    assert {line["code"] for line in plan["lines"]} == {"SH.600887", "SZ.000538"}
    assert plan["skipped"] == [
        {"code": "90007852", "reason": "option_paper_unsupported"},
    ]
    assert [
        row["state"] for row in plan["observations"] if row["code"] != "90007852"
    ] == ["awaiting_approval", "awaiting_approval"]
    assert "第1项 | " in plan["display"] and "第2项 | " in plan["display"]
    assert "模拟盘暂不支持期权下单（日报已保留可开仓）" in plan["display"]
    assert all("90007852" not in str(params) for _, params in sdk.quote_calls)
    assert sdk.writes == []


def test_dec8_zero_candidate_coverage_ignores_unrelated_null_target(tmp_path):
    projection, selection, info = dec8_bridge(tmp_path, [
        ("股指期权", 87, None, []),
        (LAODENG, 80, "green", [
            ("001872.SZ", "招商港口", 80, "温", "stock", [], "rejected"),
        ]),
    ])
    collection = projection["collection"]
    collection["parent_board"]["groups"].append({
        "name": "未上市公司", "market": None, "strength": 50, "row_date": None,
    })
    collection["parent_board"]["row_count"] += 1
    rows = paper_evidence.bridge_observations(projection, selection, info)
    assert paper_facts.bridge_coverage_gap(projection, rows) is None
    assert paper_facts.bridge_coverage_gap(projection, [rows[0] | {
        "actual_day": "2026-12-04",
    }]) == "daily_target_coverage_unverified"

    # Keep the parent dates verifiable through another market while the real
    # rejected member loses its own required calendar.
    collection["targets"]["HK"] = DEC7
    collection["target_evidence"]["HK"] = collection["target_evidence"].pop("CN")
    assert paper_facts.bridge_coverage_gap(projection, rows) == (
        "daily_target_coverage_unverified"
    )


@pytest.mark.parametrize(("board_proved", "explicit_unknown", "expected"), [
    (False, False, "daily_target_coverage_unverified"),
    (True, False, None),
    (True, True, "daily_target_coverage_unverified"),
])
def test_dec8_composite_coverage_inherits_only_verified_parent_date(
    tmp_path, board_proved, explicit_unknown, expected,
):
    report, _, _ = dec8_bridge(tmp_path, [("股指期权", 87, None, [])])
    collection = report["collection"]
    parent = collection["parent_board"]
    parent["data_date"] = DEC7
    [row] = parent["groups"]
    if explicit_unknown:
        row["row_date"] = None
    else:
        del row["row_date"]
    if board_proved:
        report["board_date"] = collection["targets"]["BOARD"] = DEC7
        collection["target_evidence"]["BOARD"] = {
            "state": "verified", "source": "fixture verified BOARD date",
            "kind": "continuous", "report_date": DEC8, "basis_date": DEC7,
        }
    assert paper_facts.bridge_coverage_gap(report, []) == expected


def frozen_bridge(
    home, specifications, *, late=False, instrument_names=None, group_name=None,
    cutoff_at=None,
):
    """Retain synthetic report artifacts at the ordinary CLI's real file seam."""
    codes = [item[0] for item in specifications]
    data, _ = report(*codes)
    root, live, upstream = daily_files(home, data)
    today = root / "reports/_evidence" / DAY
    revision = today / "v02"
    current = cutoff_at or (
        PREOPEN if late else datetime.fromisoformat(f"{DAY}T09:20:00+08:00")
    )
    selection = json.loads((revision / "selection-evidence.json").read_bytes())
    verification = json.loads((revision / "report-verification.json").read_bytes())
    group = data["long"][0]
    group.update(seat=4, board_strength=87, coverage={"state": "pending"})
    if group_name is not None:
        group["name"] = group_name
    data.update(
        board_date=None, cutoff=current.isoformat(), selection_mode="threshold-v1"
    )
    data["collection"]["targets"]["BOARD"] = None
    basis = (datetime.fromisoformat(DAY).date() - timedelta(days=1)).isoformat()
    case_records = []
    for offset, (code, market, state) in enumerate(specifications):
        currency, kind = {
            "CN": ("CNY", "stock"),
            "US": ("USD", "stock"),
            "CRYPTO": ("USD", "crypto"),
        }[market]
        asset = group["direct"][offset]
        asset.update(
            code=code,
            market=market,
            currency=currency,
            instrument_type=kind,
            watch_eligible=False,
            instrument_id=f"exact-{market}-{code}",
        )
        if instrument_names and code in instrument_names:
            asset["name"] = instrument_names[code]
        data["collection"]["targets"][market] = DATA_DAY
        data["collection"]["target_evidence"][market] = (
            data["collection"]["target_evidence"]["US"]
            | {"basis_date": basis, "covered_through": basis}
        )
        selected = selection["instruments"][offset]
        selected.update(previous=None, selected_new_position=False)
        case_records.append(
            {
                "tmId": asset["instrument_id"],
                "tickerSymbol": code,
                "asset": market,
                "asOfDate": DATA_DAY,
                "trendTemperatureCurr": "热",
                "strength": 85,
                "tickerLabels": ["温转热"] if state == "qualified" else [],
            }
        )
    data["collection"]["parent_board"] = {
        "state": "verified",
        "observed_at": current.isoformat(),
        "data_date": DATA_DAY,
        "source": "offline native parent board",
        "version": data["board_version"],
        "groups": [{"name": group["name"], "row_date": DATA_DAY, "indicator": "green"}],
    }
    digest = sha256(
        private_input(revision, "reader-projection.json", data).read_bytes()
    ).hexdigest()
    native = private_input(
        revision, "bridge-fixture-native.json",
        {"data": case_records, "observed_at": current.isoformat()},
    )
    native_hash = sha256(native.read_bytes()).hexdigest()
    cutoff = current.isoformat()
    binding = dict(
        report_date=DAY,
        revision="v02",
        cutoff=cutoff,
        source={"commit": RELEASE},
        projection_sha256=digest,
        private_version=PRIVATE_RELEASE,
    )
    observations = []
    for offset, ((code, market, state), asset) in enumerate(
        zip(
            specifications,
            group["direct"],
            strict=True,
        )
    ):
        native_location = f"{DAY}/v02/{native.name}#$.data[{offset}]"
        observations.append(
            {
                "projection_path": f"/long/0/direct/{offset}",
                "identity": asset["instrument_id"],
                "code": code,
                "name": asset["name"],
                "market": market,
                "instrument_type": asset["instrument_type"],
                "currency": asset["currency"],
                "direction": "long",
                "group": group["name"],
                "section": "大类直属",
                "target_day": DATA_DAY,
                "actual_day": DATA_DAY,
                "state": state,
                "removed": state == "withdrawn",
                "report_action": "first_observation"
                if state == "qualified"
                else "none",
                "missing_fields": [] if state == "qualified" else ["labels"],
                "facts": {
                    "current": {
                        "value": "热",
                        "source": f"{native_location}#trendTemperatureCurr",
                    },
                    "labels": {
                        "value": case_records[offset]["tickerLabels"],
                        "source": f"{native_location}#tickerLabels",
                    },
                },
                "sources": [
                    {
                        "path": f"{DAY}/v02/{native.name}",
                        "sha256": native_hash,
                    }
                ],
            }
        )
    selection.update(
        {key: value for key, value in binding.items() if key != "private_version"}
    )
    selection.update(
        schema=BRIDGE_SELECTION,
        field_records={},
        daily_bridge={"schema": BRIDGE_SCHEMA, **binding, "observations": observations},
    )
    verification.update(cutoff=cutoff, projection_sha256=digest)
    private_input(revision, "report-verification.json", verification)
    update_selection(revision, selection)
    return root, live, current, revision, selection


@contextmanager
def single_order_idle_clock(monkeypatch, root, clock, sdk, plan):
    """Skip only empty receipt waits in these single-order entry fixtures."""
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with paper_entry.transaction(database) as store:
        stored = json.loads(store.execute(
            "SELECT body FROM plans WHERE id = ?", (plan["id"],),
        ).fetchone()["body"])
    [line] = stored["lines"]
    opens = datetime.fromisoformat(line["opens_at"])
    closes = datetime.fromisoformat(line["closes_at"])
    ordinary_wait = paper_cli.sleep_open
    observed_pending = False

    def wait(seconds):
        nonlocal observed_pending
        if not sdk.writes or clock.at < opens:
            ordinary_wait(seconds)
            return
        # The first receipt-loop sleep follows real reconciliation and refresh.
        # Keep that wait too; no receipt or other fixture event arrives until
        # the caller publishes it after cycle returns at the stored close.
        assert len(sdk.writes) == 1 and not sdk.history
        assert sdk.writes[0]["code"] == line["code"]
        if observed_pending:
            assert clock.at < closes
            clock.at = closes
        else:
            observed_pending = True
            ordinary_wait(seconds)

    with monkeypatch.context() as scoped:
        scoped.setattr(paper_cli, "sleep_open", wait)
        yield
    assert observed_pending
    assert clock.at == closes


def kelly_report_capture(tmp_path, monkeypatch, capsys, *, ambiguous=False, minute=45):
    """Create a synthetic opening, then freeze a different day's reader board."""
    specifications = [("309987.SZ", "CN", "qualified")]
    if ambiguous:
        specifications *= 2
    root, live, now, prior, selection = frozen_bridge(
        tmp_path, specifications,
        instrument_names={"309987.SZ": "虚构样本科技"},
        group_name="合成制造类",
    )
    if ambiguous:
        projection = json.loads((prior / "reader-projection.json").read_bytes())
        (first,) = projection["long"]
        projection["long"].append(first | {
            "name": "Verified board group",
            "seat": 5,
            "direct": [first["direct"].pop()],
        })
        parent_groups = projection["collection"]["parent_board"]["groups"]
        parent_groups.append(parent_groups[0] | {"name": "Verified board group"})
        raw = private_input(prior, "reader-projection.json", projection).read_bytes()
        digest = sha256(raw).hexdigest()
        selection["projection_sha256"] = digest
        bridge = selection["daily_bridge"]
        bridge["projection_sha256"] = digest
        bridge["observations"][1].update(
            group="Verified board group", projection_path="/long/1/direct/0",
        )
        info = json.loads((prior / "report-verification.json").read_bytes())
        private_input(
            prior, "report-verification.json", info | {"projection_sha256": digest},
        )
        update_selection(prior, selection)

    class CashOpenD(BridgeOpenD):
        def accinfo_query(self, **params):
            return self.query("funds", params, [{
                "currency": "CNY", "total_assets": "700000",
                "available_funds": "700000",
            }])

    sdk = CashOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live, start=now)
    plan = json.loads(capsys.readouterr().out)
    assert [(line["code"], line["quantity"]) for line in plan["lines"]] == [
        ("SZ.309987", 700),
    ]
    clock.at += timedelta(seconds=1)
    show_plan(tmp_path, plan, clock.at)
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    with single_order_idle_clock(monkeypatch, root, clock, sdk, plan):
        assert invoke("cycle", plan["id"]) == 0
    capsys.readouterr()
    [placed] = sdk.writes
    sdk.history = [{
        **placed, "order_id": "paper-a", "order_status": "FILLED_ALL",
        "dealt_qty": 700, "dealt_avg_price": "27.35",
    }]
    sdk.positions = [{
        "acc_id": 42, "code": "SZ.309987", "currency": "CNY", "qty": 700,
        "market_val": "19740", "nominal_price": "28.20",
        "cost_price": "27.35", "cost_price_valid": True,
    }]
    clock.at += timedelta(seconds=1)
    assert invoke("reconcile", plan["id"]) == 0
    [result] = json.loads(capsys.readouterr().out)["results"]
    assert (result["state"], result["filled"]) == ("filled", 700)

    shown = (now + timedelta(days=1)).replace(hour=8, minute=minute)
    report_day = shown.date().isoformat()
    edition = root / "reports/_evidence" / report_day / "v01"
    edition.mkdir(mode=0o700, parents=True)
    projection = {
        "date": report_day, "revision": "v01",
        "cutoff": shown.isoformat(), "board_date": None, "board_version": "08:32",
        "collection": {}, "short": [], "long": [],
    }
    input_file = private_input(edition, "reader-projection.json", projection)
    board = private_input(edition, "board-acquisition.json", {
        "report_date": report_day, "mode": "fresh", "attempted": True,
        "group": "金融资产", "app": "趋势动物Pro", "page": "大类资产",
        "observed_at": shown.replace(minute=32).isoformat(),
        "coverage": "complete", "header_count": 3, "tail_seen": True,
        "head_evidence": "fixed-head", "tail_evidence": "fixed-tail",
        "page_timestamp": "08:32", "board_api_calls": 0,
        "rows": [
            {"name": "合成制造类", "strength": "87", "row_date": DAY},
            {"name": "Verified board group", "strength": "60", "row_date": DATA_DAY},
            {"name": "Empty class", "strength": "0", "row_date": DAY},
        ],
    })
    selection = {
        "schema": "trend-v3-paper-evidence/v1",
        "report_date": report_day, "revision": "v01",
        "cutoff": shown.isoformat(), "source": {"commit": RELEASE},
        "projection_sha256": sha256(input_file.read_bytes()).hexdigest(),
        "board": {
            "scope": "金融资产", "coverage": "complete_visual",
            "state": "partial", "uniform_data_date": None,
        },
        "sources": {"parent_board": board.name},
        "source_sha256": {"parent_board": sha256(board.read_bytes()).hexdigest()},
    }
    selected = private_input(edition, "selection-evidence.json", selection)
    fees = private_input(edition, "fees.json", {})
    reader = root / "reports" / f"{report_day}.html"
    reader.write_text('<section id="long"><h2>做多</h2>'
                      '<div class="entry-positive"><h3>可开仓</h3></div>'
                      '<div class="entry-watch"><h3>观察中</h3></div></section>'
                      '<section id="simulation"><h2>模拟盘持仓情况</h2>'
                      '<table><tr><td>309987</td><td>700 股</td></tr></table></section>'
                      '<section id="kelly"><h2>当前凯利胜率</h2>'
                      '<dl><div><dt>模拟盘</dt><dd>未接入</dd></div></dl></section>')
    reader.chmod(0o600)
    private_input(edition, "report-verification.json", {
        "report_date": report_day, "revision": "v01", "cutoff": shown.isoformat(),
        "source": {"commit": RELEASE}, "status": "reader_verified",
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"), True,
        ),
        "projection_sha256": selection["projection_sha256"],
        "selection_sha256": sha256(selected.read_bytes()).hexdigest(),
        "fees_sha256": sha256(fees.read_bytes()).hexdigest(),
        "report_sha256": sha256(reader.read_bytes()).hexdigest(),
    })
    return root, edition, reader, shown, sdk, clock, invoke, plan


@pytest.mark.parametrize("evidence", ["ambiguous", "unknown", "flat", "reopened"])
def test_report_kelly_omits_unverified_or_flat_opening(
    tmp_path, monkeypatch, capsys, evidence,
):
    from test_daily_report_layout import RENDERER

    _, edition, _, shown, sdk, clock, invoke, plan = kelly_report_capture(
        tmp_path, monkeypatch, capsys, ambiguous=evidence == "ambiguous",
    )
    if evidence != "ambiguous":
        holding = sdk.positions[0]
        sdk.positions = [holding | {"qty": 800}] if evidence == "unknown" else []
        # Keep the original owner/day for the reconciliation that creates the
        # observation. The next day's reader must use the later retained fact.
        clock.at += timedelta(minutes=10)
        assert clock.at < shown
        assert invoke("reconcile", plan["id"]) == 0
        capsys.readouterr()
        if evidence == "reopened":
            sdk.positions = [holding]
            clock.at += timedelta(minutes=1)
            assert invoke("reconcile", plan["id"]) == 0
            capsys.readouterr()
    output = tmp_path / "negative-kelly.html"
    result = subprocess.run(
        [sys.executable, str(RENDERER), str(edition / "reader-projection.json"),
         str(output), "--report-revision", "v01"],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    kelly = output.read_text().split('<section id="kelly"', 1)[1].split(
        "</section>", 1,
    )[0]
    assert re.search(r'<summary aria-controls="[^"]+">合成制造类</summary>', kelly)
    assert "309987.SZ" not in kelly and ("<td>—</td>" * 6) in kelly
    assert "此范围无交易轮次" not in kelly
    assert len(sdk.writes) == 1


def test_report_kelly_refresh_reuses_verified_open_trade(
    tmp_path, monkeypatch, capsys,
):
    from test_daily_report_layout import RENDERER

    from trend_v3.kelly_ledger import Fill, KellyLedger, RoundIdentity
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.paper_report import refresh_report, verified_display

    root, edition, reader, cutoff, sdk, clock, _, plan = kelly_report_capture(
        tmp_path, monkeypatch, capsys, minute=33,
    )
    report_day = cutoff.date().isoformat()
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    prior_reader = root / "reports" / f"{DAY}.html"
    historical = prior_reader.read_bytes()
    frozen = reader.read_bytes()
    info = json.loads((edition / "report-verification.json").read_bytes())
    before = database.read_bytes()
    ledger_path = root / "kelly-paper/paper-kelly.sqlite"
    ledger_path.parent.mkdir(mode=0o700)
    ledger = KellyLedger.create(ledger_path)

    before_observation = cutoff - timedelta(minutes=2)
    initial = refresh_report(root, report_day, RELEASE, before_observation)
    assert initial["revision"] == "v01" and "kelly" not in initial
    assert '<table class="kelly-stats">' not in reader.read_text()
    assert (edition / "reader-original.html").read_bytes() == frozen
    after_observation = cutoff + timedelta(minutes=15)
    first = refresh_report(root, report_day, RELEASE, after_observation)
    assert first is not None
    display = reader.read_bytes()
    assert display.count("虚构样本科技（309987.SZ）".encode()) == 1
    assert verified_display(root, info) == display

    origin = frozen_report(root, DAY, "v02", RELEASE)
    with paper_entry.transaction(database) as store:
        [body] = store.execute("SELECT body FROM plans WHERE id=?", (plan["id"],))
        [line] = json.loads(body["body"])["lines"]
    account = line["account_identity"]
    receipt = "futu-order/" + paper_entry.fingerprint([account, "paper-a"])
    ledger.record_fill(
        RoundIdentity(account, "SIMULATE", "SZ.309987", "long",
                      "合成制造类", origin.ref, "CNY"),
        Fill("fixture-fill", clock.at.isoformat(), "buy", "700", "19145.00", receipt),
    )
    imported = ledger_path.read_bytes()
    second = refresh_report(
        root, report_day, RELEASE, after_observation + timedelta(seconds=1),
    )
    assert second == first and second["revision"] == "v01"
    assert reader.read_bytes() == verified_display(root, info) == display
    assert (edition / "reader-original.html").read_bytes() == frozen
    assert prior_reader.read_bytes() == historical
    assert database.read_bytes() == before and ledger_path.read_bytes() == imported
    assert len(sdk.writes) == 1
    assert paper_authority.latest_report(
        root, report_day, RELEASE, expected_reader=display,
    )[2] == info
    grouped = tmp_path / "verified-grouped-reader.html"
    result = subprocess.run(
        [sys.executable, str(RENDERER), str(edition / "reader-projection.json"),
         str(grouped), "--report-revision", "v01", "--verified-reader"],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert grouped.read_bytes() == display
    assert "可开仓" in grouped.read_text() and "观察中" in grouped.read_text()
    assert "<td>309987</td><td>700 股</td>" in grouped.read_text()
    assert (
        refresh_report(root, report_day, RELEASE, before_observation)["revision"]
        == "v01"
    )
    assert reader.read_bytes() == verified_display(root, info)
    assert '<p class="positions-note">未接入</p>' in reader.read_text()
    assert '<table class="kelly-stats">' not in reader.read_text()
    assert (edition / "reader-original.html").read_bytes() == frozen


@pytest.mark.parametrize("target", [
    "absent", "malformed", "commented-slot", "duplicate", "two-sections", "two-ids",
])
def test_report_kelly_validates_target_in_frozen_reader(
    tmp_path, monkeypatch, capsys, target,
):
    from test_daily_report_layout import RENDERER

    from trend_v3.paper_report import refresh_report, verified_display

    root, edition, reader, cutoff, _, _, _, _ = kelly_report_capture(
        tmp_path, monkeypatch, capsys,
    )
    day = cutoff.date().isoformat()
    legacy, opening, section = reader.read_text().partition('<section id="kelly">')
    slot = "<div><dt>模拟盘</dt><dd>未接入</dd></div>"
    assert opening and section.count(slot) == 1
    body = {
        "absent": legacy,
        "malformed": legacy + opening + section.replace("</dd>", ""),
        "commented-slot": legacy + opening + section.replace(slot, f"<!-- {slot} -->"),
        "duplicate": legacy + opening + section.replace(slot, slot + slot),
        "two-sections": legacy + (opening + section) * 2,
        "two-ids": legacy + '<section id="kelly" id="other">' + section,
    }[target]
    reader.write_text(body)
    path = edition / "report-verification.json"
    digest = sha256(reader.read_bytes()).hexdigest()
    info = json.loads(path.read_bytes()) | {"report_sha256": digest}
    private_input(edition, path.name, info)

    output = tmp_path / "checked-reader.html"
    command = [
        sys.executable, str(RENDERER), str(edition / "reader-projection.json"),
        str(output), "--report-revision", "v01", "--verified-reader",
    ]
    if target == "absent":
        refreshed = refresh_report(root, day, RELEASE, cutoff)
        assert refreshed is not None and "kelly" not in refreshed
        assert '<section id="kelly"' not in reader.read_text()
        assert '<table class="kelly-stats">' not in reader.read_text()
        assert "<td>309987</td><td>700 股</td>" in reader.read_text()
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        assert output.read_bytes() == reader.read_bytes()
        assert '<section id="kelly"' not in output.read_text()
        assert (edition / "reader-original.html").read_text() == body
        assert verified_display(root, info) == reader.read_bytes()
        with pytest.raises(ValueError, match="daily reader Kelly section"):
            verified_display(root, info, manifest={
                "report_date": day, "revision": "v01", "source": info["source"],
                "source_sha256": digest, "display_sha256": digest,
                "as_of": cutoff.isoformat(), "kelly": True,
            })
    else:
        with pytest.raises(ValueError, match="daily reader Kelly section"):
            refresh_report(root, day, RELEASE, cutoff)
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        assert result.returncode == 2
        assert "daily reader Kelly section" in result.stderr
        assert not output.exists()
        assert reader.read_text() == body
        assert not (edition / "paper-display.json").exists()


class BridgeOpenD(PlanningOpenD):
    def __init__(self, *, halted=None):
        super().__init__(market="CN", lot=100)
        self.denomination = "CNY"
        self.halted = halted

    def get_stock_basicinfo(self, **params):
        status, rows = super().get_stock_basicinfo(**params)
        if rows[0]["code"] == self.halted:
            rows[0]["suspension"] = True
        return status, rows


BRIDGE_CN_CODES = (
    "600001.SH",
    "600002.SH",
    "600003.SH",
    "600004.SH",
    "000001.SZ",
    "000002.SZ",
    "300001.SZ",
)


def cn_bridge(home):
    return frozen_bridge(
        home,
        [(code, "CN", "qualified") for code in BRIDGE_CN_CODES]
        + [("600005.SH", "CN", "unknown")],
    )


@pytest.fixture
def delivery_host(monkeypatch):
    with synthetic_delivery_host(monkeypatch) as host:
        yield host


@contextmanager
def synthetic_delivery_host(monkeypatch):
    from trend_v3.paper_report import atomic_private

    service = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(service / "host"))
    monkeypatch.setitem(
        sys.modules, "daily_release",
        SimpleNamespace(PIN=RELEASE, SERVICE_ROOT=service, SPACE_ID="official-space"),
    )
    monkeypatch.setitem(
        sys.modules, "daily_lifecycle",
        SimpleNamespace(
            atomic_json=lambda path, data: atomic_private(
                path, paper_entry.encode(data).encode()
            ),
        ),
    )
    monkeypatch.setitem(
        sys.modules, "daily_support",
        SimpleNamespace(
            SyncDenied=type("SyncDenied", (ValueError,), {}),
            sync_allowed=lambda identity, *_: identity["permission"] == "read-write",
            retry_sync=lambda copier, **_: {
                "sha256": (digest := copier.copy_verified()),
                "bytes_verified": True,
                "uploaded": copier.upload(digest),
            },
        ),
    )
    names = ("daily_host", "daily_sync", "daily_paper", "daily_handoff")
    for name in names:
        monkeypatch.delitem(sys.modules, name, raising=False)
    try:
        yield importlib.import_module("daily_host")
    finally:
        for name in names:
            sys.modules.pop(name, None)


def delivery_boundaries(home, root, live, host, monkeypatch):
    state = home / ".config/trend-animals/daily-state"
    (state / f"{DAY}.upload.json").unlink()
    cloud = home / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
    cloud.mkdir(parents=True)

    boundary = SimpleNamespace(cloud=cloud, wakes=[], uploaded=True, tab="official-tab")
    monkeypatch.setattr(
        "daily_sync.metadata",
        lambda path: dict(
            safe=True, icloud=True, shared=True, owner="rui xie", role="participant",
            permission="read-write", uploaded=boundary.uploaded,
            uploading=False, upload_error=False,
        ),
    )
    monkeypatch.setattr(host, "metadata", sys.modules["daily_sync"].metadata)
    transcript, = (home / ".codex/sessions").glob("*.jsonl")

    def host_process(argv, **_):
        if argv[0] == "/usr/sbin/lsof":
            value = f"n{transcript}\n".encode()
        elif argv[1:] == ["get", "t1", "--json"]:
            value = paper_entry.encode(live | {"address": "t1", "turn": 1}).encode()
        elif argv[1:] == ["ls"]:
            value = paper_entry.encode({"spaces": [{
                "id": "official-space", "name": "trend_v3", "machine": None,
                "folder": str(root), "tabs": [{
                    "id": boundary.tab, "name": f"trend507-{DAY}",
                    "terminals": [{"pane": "official-pane", "terminal": "t1"}],
                }],
            }]}).encode()
        else:
            assert "send" in argv and argv[-2] == "t1"
            boundary.wakes.append(argv[-1])
            value = b"{}"
        return subprocess.CompletedProcess(argv, 0, value, b"")

    monkeypatch.setattr(subprocess, "run", host_process)
    live["status"]["state"] = "done"
    return boundary


@pytest.mark.parametrize("entry", ["once", "boot", "companion", "host_sync_once"])
def test_local_handoff_and_paper_plan_succeed_when_icloud_sync_fails(
    tmp_path, monkeypatch, capsys, delivery_host, entry,
):
    import fcntl

    home = tmp_path.resolve()
    root, live, now, revision, _ = cn_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    boundary.cloud.rmdir()
    state = home / ".config/trend-animals/daily-state"
    handoff = state / f"{DAY}.paper-handoff.json"
    authority = state / f"{DAY}.local-authority.json"
    upload = state / f"{DAY}.upload.json"
    clock = SimpleNamespace(at=now)
    real_send = subprocess.run

    def check_lock(argv, **kwargs):
        if "send" in argv:
            with (state / f"{DAY}.sync.lock").open("a") as other:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return real_send(argv, **kwargs)

    class HostDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.at.astimezone(tz)

    monkeypatch.setattr(subprocess, "run", check_lock)
    monkeypatch.setattr(delivery_host, "datetime", HostDatetime)
    monkeypatch.setattr(delivery_host, "time", SimpleNamespace(
        time=lambda: clock.at.timestamp(), monotonic=lambda: 1, sleep=lambda _: None,
    ))
    if entry == "once":
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
        installed = state.parent / "daily_host.py"
        monkeypatch.setattr(delivery_host, "__file__", str(installed))
        monkeypatch.setattr(sys, "argv", ["daily_host.py", "--once", "--day", DAY])
        assert delivery_host.main() == 1
        capsys.readouterr()
    elif entry == "boot":
        assert delivery_host.boot_sync(home, clock.at)[1] == 1
    elif entry == "companion":
        # The companion must stop after this iteration at the frozen cutoff.
        ticks = iter((1, 1, 3, 3))
        monkeypatch.setattr(delivery_host.time, "monotonic", lambda: next(ticks))
        assert delivery_host.companion(home, DAY, NATIVE_LAUNCH, window=1) == "stopped"
    else:
        with pytest.raises((OSError, ValueError)):
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, now.timestamp())
    [wake] = boundary.wakes
    notice = json.loads(handoff.read_bytes())
    assert notice["revision"] == revision.name
    assert notice["status"] == "requested"
    assert "host receipt" not in wake
    stamp = json.loads(authority.read_bytes())
    assert stamp["verified_at"] == now.timestamp()
    assert stamp["fees_sha256"] == json.loads(
        (revision / "report-verification.json").read_bytes()
    )["fees_sha256"]

    upload.unlink()
    sdk = BridgeOpenD(halted="SH.600003")
    args = ("plan", "--handoff", notice["token"])

    def invoke(at, command=args):
        with monkeypatch.context() as tab:
            return run_daily_plan(home, sdk, at, live, tab, command=command)

    assert invoke(now + timedelta(seconds=1)) == 0
    plan = json.loads(capsys.readouterr().out)
    tab_record(home, "assistant", plan["display"], now + timedelta(seconds=2),
               phase="final_answer")
    clock.at = now + timedelta(minutes=1)
    with pytest.raises((OSError, ValueError)):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, clock.at.timestamp())
    assert json.loads(handoff.read_bytes())["status"] == "displayed"
    clock.at = now + timedelta(hours=1)
    with pytest.raises((OSError, ValueError)):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, clock.at.timestamp())
    assert invoke(clock.at) == 0
    assert invoke(clock.at, ("scheduled-danger", "--handoff", notice["token"])) == 0
    record_test_holdings(home, sdk, live, monkeypatch, revision.name, "0.1", clock.at)
    assert sdk.writes == []
    assert boundary.wakes == [wake]

    fresh = json.loads(authority.read_bytes())
    for at in (clock.at + timedelta(seconds=301), clock.at - timedelta(seconds=1)):
        with pytest.raises(SystemExit, match="2"):
            invoke(at)
    authority.unlink()
    private_input(state, upload.name, {
        "uploaded": True, "timestamp": clock.at.timestamp(),
    })
    with pytest.raises(SystemExit, match="2"):
        invoke(clock.at)
    assert fresh["verified_at"] == clock.at.timestamp()


@pytest.mark.parametrize("previously_delivered", [False, True])
def test_local_handoff_never_rebinds_older_launch_revision_under_same_pin(
    tmp_path, monkeypatch, delivery_host, previously_delivered,
):
    home = tmp_path.resolve()
    root, live, now, _, _ = cn_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    authority = state / f"{DAY}.local-authority.json"
    if previously_delivered:
        assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, now.timestamp())[
            "uploaded"
        ]
    old_stamp = authority.read_bytes() if authority.exists() else None
    boundary.wakes.clear()
    launch_path = state / f"{DAY}.launch.json"
    prior = json.loads(launch_path.read_bytes())
    new_launch = "4" * 32
    started_at = now + timedelta(minutes=1)
    argv = [part.replace(NATIVE_LAUNCH, new_launch) for part in prior["argv"]]
    live.update(argv=argv, created_ms=int(started_at.timestamp() * 1000))
    live["labels"]["herdr.tab"] = boundary.tab = "replacement-tab"
    transcript = scheduled_rollout(home)
    transcript.write_bytes(transcript.read_bytes().replace(
        NATIVE_LAUNCH.encode(), new_launch.encode(),
    ))
    private_input(state, launch_path.name, prior | {
        "launch": new_launch, "argv": argv, "tab": boundary.tab,
        "created_ms": live["created_ms"], "prior_launches": [{
            "launch": NATIVE_LAUNCH, "tab": prior["tab"], "terminal": "t1",
            "session": None, "replaced_at": started_at.isoformat(),
        }],
    })
    if previously_delivered:
        ledger = state / f"{DAY}.deliveries.json"
        history = json.loads(ledger.read_bytes())
        private_input(state, ledger.name, history | {
            "launch": new_launch, "prior_launches": [NATIVE_LAUNCH],
        })
        retained = delivery_host.host_sync_once(
            home, DAY, new_launch, started_at.timestamp(),
        )
        assert retained["launch"] == NATIVE_LAUNCH
    else:
        boundary.cloud.rmdir()
        with pytest.raises((OSError, ValueError)):
            delivery_host.host_sync_once(home, DAY, new_launch, started_at.timestamp())
    assert not boundary.wakes
    assert (authority.read_bytes() if authority.exists() else None) == old_stamp
    sdk = BridgeOpenD()
    with monkeypatch.context() as tab, pytest.raises(SystemExit, match="2"):
        run_daily_plan(home, sdk, started_at, live, tab)
    assert not (root / "reports/_evidence/.paper-entry/state.sqlite3").exists()
    assert not sdk.writes

    cutoff = started_at + timedelta(minutes=1)
    versioned_edition(root, cutoff=cutoff)
    boundary.cloud.mkdir(exist_ok=True)
    assert delivery_host.host_sync_once(home, DAY, new_launch, cutoff.timestamp())[
        "revision"
    ] == "v03"
    assert len(boundary.wakes) == 1
    stamp = json.loads(authority.read_bytes())
    assert (stamp["launch"], stamp["revision"]) == (new_launch, "v03")


@pytest.mark.parametrize("foreign_evidence", [False, True])
def test_unverified_first_launch_reservation_never_grants_authority(
    tmp_path, monkeypatch, delivery_host, foreign_evidence,
):
    home = tmp_path.resolve()
    root, live, now, revision, _ = cn_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    launch = state / f"{DAY}.launch.json"
    owner = json.loads(launch.read_bytes())
    assert not owner.get("prior_launches")
    if foreign_evidence:
        private_input(revision, "visual-session.json", {"launch": "5" * 32})
    else:
        live["created_ms"] = int(now.timestamp() * 1000) + 1
        private_input(
            state, launch.name, owner | {"created_ms": live["created_ms"]},
        )
    for at in (now + timedelta(seconds=1), now + timedelta(seconds=2)):
        try:
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
        except ValueError as error:
            assert str(error) == "report revision ownership is unverified"
        assert not boundary.wakes
        assert not (state / f"{DAY}.local-authority.json").exists()


def simulate_cloud_eviction(sync, monkeypatch, target):
    """Inject only the file-system behavior of a macOS evicted cloud inode."""
    inode = target.stat().st_ino
    parent = target.parent.stat()

    class EvictedFile:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *exception):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self):
            raise OSError(fake_os.read_error, "simulated cloud read failure")

    class CloudOS:
        evicted = True
        flag = 0x40000000
        read_error = errno.EDEADLK
        readable_opens = 0

        def open(self, path, flags, *args, **kwargs):
            directory_fd = kwargs.get("dir_fd")
            if (
                self.open_error is not None and path == target.name
                and directory_fd is not None
                and os.path.samestat(os.fstat(directory_fd), parent)
            ):
                raise OSError(self.open_error, "simulated cloud open failure")
            return os.open(path, flags, *args, **kwargs)

        open_error = None

        def __getattr__(self, name):
            return getattr(os, name)

        def fdopen(self, fd, mode):
            stream = os.fdopen(fd, mode)
            if mode == "rb" and self.evicted and os.fstat(fd).st_ino == inode:
                if self.readable_opens:
                    self.readable_opens -= 1
                    return stream
                return EvictedFile(stream)
            return stream

        def fstat(self, fd):
            return self.stat_flags(os.fstat(fd))

        def stat(self, *args, **kwargs):
            return self.stat_flags(os.stat(*args, **kwargs))

        def stat_flags(self, info):
            if not self.evicted or info.st_ino != inode:
                return info
            return SimpleNamespace(
                **{name: getattr(info, name) for name in dir(info)
                   if name.startswith("st_") and name != "st_flags"},
                st_flags=getattr(info, "st_flags", 0) | self.flag,
            )

    fake_os = CloudOS()
    monkeypatch.setattr(sync, "os", fake_os)
    return fake_os


def test_dataless_uploaded_report_preserves_receipt_without_sync_denied_or_fake_bytes(
    tmp_path, monkeypatch, delivery_host,
):
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    at = PREOPEN.timestamp()
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at)
    state = home / ".config/trend-animals/daily-state"
    upload = state / f"{DAY}.upload.json"
    ledger = state / f"{DAY}.deliveries.json"
    status = state / f"{DAY}.host-status.json"
    receipt = upload.read_bytes()
    target = Path(first["path"])
    sync = sys.modules["daily_sync"]
    simulate_cloud_eviction(sync, monkeypatch, target)
    monkeypatch.setattr(sync.time, "time", lambda: at + 360)
    second = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at + 360)
    assert second["cloud_state"] == "dataless"
    assert second["uploaded"] is True and second["bytes_verified"] is False
    assert second["timestamp"] == at and upload.read_bytes() == receipt
    [entry] = json.loads(ledger.read_bytes())["entries"]
    assert entry["confirmed_at"] == entry["timestamp"] == at
    assert json.loads(status.read_bytes())["status"] != "denied"
    assert sync.delivery_release(
        boundary.cloud, entry, active_release="9" * 40, active_launch=NATIVE_LAUNCH,
    ) == RELEASE
    readback = sync.sync_report(home, DAY, "v02", None, NATIVE_LAUNCH)
    assert readback["uploaded"] is True and readback["bytes_verified"] is False
    assert readback["cloud_state"] == "dataless"
    assert readback["path"] == readback["last_confirmed_path"] == str(target)
    assert sync.receipt_destination(
        home, DAY, NATIVE_LAUNCH, json.loads(receipt),
    ) == target

    versioned_edition(root, revision="v04")
    new = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at + 361)
    assert new["uploaded"] is True and new["bytes_verified"] is True
    assert new["revision"] == "v04" and Path(new["path"]).name == f"{DAY}-v2.html"
    assert target.exists() and target.stat().st_nlink == 1


@pytest.mark.parametrize("event", [
    "mid-read-eviction", "post-upload-eviction", "tamper", "read-error",
    "overwrite-and-evict",
])
def test_confirmed_cloud_target_changes_during_upload_verification(
    tmp_path, monkeypatch, delivery_host, event,
):
    home = tmp_path.resolve()
    versioned_setup(home, delivery_host, monkeypatch)
    stamp = PREOPEN.timestamp()
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)
    state = home / ".config/trend-animals/daily-state"
    upload = state / f"{DAY}.upload.json"
    receipt = upload.read_bytes()
    target = Path(first["path"])
    sync = sys.modules["daily_sync"]
    cloud_fs = simulate_cloud_eviction(sync, monkeypatch, target)
    cloud_fs.evicted = False
    metadata = delivery_host.metadata
    retry = delivery_host.retry_sync

    def query(path):
        if path == target:
            if event in {"tamper", "overwrite-and-evict"}:
                target.write_bytes(b"tampered bytes")
            if event not in {"tamper", "post-upload-eviction"}:
                cloud_fs.evicted = True
                if event == "read-error":
                    cloud_fs.read_error = errno.EACCES
        return metadata(path)

    def final_poll(copier, **options):
        result = retry(copier, **options)
        if event == "post-upload-eviction":
            cloud_fs.evicted = True
        return result

    monkeypatch.setattr(delivery_host, "metadata", query)
    monkeypatch.setattr(delivery_host, "retry_sync", final_poll)
    if event in {"tamper", "read-error"}:
        with pytest.raises(sync.SyncDenied):
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 1)
        assert json.loads(upload.read_bytes())["uploaded"] is False
        return
    with pytest.raises(sync.CloudDatalessError):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 1)
    assert upload.read_bytes() == receipt
    status = json.loads((state / f"{DAY}.host-status.json").read_bytes())
    assert (status["status"], status["reason"]) == ("pending", "CloudDatalessError")
    if event == "overwrite-and-evict":
        assert target.read_bytes() == b"tampered bytes"
        return
    result = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 2)
    assert result["uploaded"] is True and result["bytes_verified"] is False
    assert result["cloud_state"] == "dataless" and upload.read_bytes() == receipt


def test_sync_reader_never_resamples_after_observing_cold_target_mutation(
    tmp_path, monkeypatch, delivery_host,
):
    home = tmp_path.resolve()
    versioned_setup(home, delivery_host, monkeypatch)
    stamp = PREOPEN.timestamp()
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)
    target = Path(first["path"])
    sync = sys.modules["daily_sync"]
    simulate_cloud_eviction(sync, monkeypatch, target)
    meta = sync.metadata
    queries = []

    def mutate_once(path):
        if path == target:
            if not queries:
                target.write_bytes(b"retained mutated inode")
            queries.append(path)
        return meta(path)

    monkeypatch.setattr(sync, "metadata", mutate_once)
    monkeypatch.setattr(sync.time, "time", lambda: stamp + 1)
    with pytest.raises(sync.SyncDenied, match="current delivery changed"):
        sync.sync_report(home, DAY, "v02", None, NATIVE_LAUNCH)
    assert queries == [target]


@pytest.mark.parametrize("condition", [
    "ordinary-refresh", "manual-refresh", "no-dataless-flag", "different-bytes",
    "mutation-during-metadata", "different-inode", "hardlink", "symlink",
    "eacces", "enoent", "reserved", "pending",
])
def test_refresh_checks_dataless_before_invalidation_and_denies_real_violations(
    tmp_path, monkeypatch, delivery_host, condition,
):
    home = tmp_path.resolve()
    root, live, boundary = versioned_setup(home, delivery_host, monkeypatch)
    current = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp(),
    )
    target = Path(current["path"])
    original = target.read_bytes()
    state = home / ".config/trend-animals/daily-state"
    upload = state / f"{DAY}.upload.json"
    receipt = upload.read_bytes()
    sync = sys.modules["daily_sync"]
    at = PREOPEN + timedelta(seconds=121)
    cloud_fs = simulate_cloud_eviction(sync, monkeypatch, target)
    cloud_fs.evicted = False
    if condition.endswith("-refresh"):
        sdk = PlanningOpenD()
        with monkeypatch.context() as tab:
            assert run_daily_plan(home, sdk, PREOPEN, live, tab) == 0
        record_test_holdings(home, sdk, live, monkeypatch, "v02", "0.025", at)
        assert b"0.025 BTC" in (root / "reports" / f"{DAY}.html").read_bytes()
        cloud_fs.evicted = True
        cloud_fs.readable_opens = 1
        wakes = boundary.wakes.copy()
        journal = state / f"{DAY}.paper-handoff-sends.json"
        journal_before = journal.read_bytes()
        with pytest.raises(OSError) as denied:
            delivery_host.host_sync_once(
                home, DAY, NATIVE_LAUNCH, at.timestamp(),
                manual_only=condition == "manual-refresh",
            )
        assert type(denied.value).__name__ == "CloudDatalessError"
        status = json.loads((state / f"{DAY}.host-status.json").read_bytes())
        assert (status["status"], status["reason"]) == ("pending", "CloudDatalessError")
        assert upload.read_bytes() == receipt
        assert boundary.wakes == wakes and journal.read_bytes() == journal_before
        assert target.read_bytes() == original
        assert set(boundary.cloud.iterdir()) == {target}
        return

    if condition == "no-dataless-flag":
        cloud_fs.evicted = True
        cloud_fs.flag = 0
    elif condition == "different-bytes":
        target.write_bytes(b"altered" + original)
    elif condition == "mutation-during-metadata":
        cloud_fs.evicted = True
        metadata = sync.metadata

        def change_while_querying(path):
            if path == target:
                target.write_bytes(b"altered" + original)
            return metadata(path)

        monkeypatch.setattr(sync, "metadata", change_while_querying)
    elif condition == "different-inode":
        target.rename(home / "old.html")
        target.write_bytes(original)
    elif condition == "hardlink":
        os.link(target, home / "alias.html")
    elif condition == "symlink":
        renamed = target.rename(home / "old.html")
        target.symlink_to(renamed)
    elif condition in {"eacces", "enoent"}:
        cloud_fs.open_error = errno.EACCES if condition == "eacces" else errno.ENOENT
    else:
        cloud_fs.evicted = True
        ledger = state / f"{DAY}.deliveries.json"
        history = json.loads(ledger.read_bytes())
        history["entries"][0]["status"] = condition
        private_input(state, ledger.name, history)
    with pytest.raises(sync.SyncDenied):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    modified = condition in {"different-bytes", "mutation-during-metadata"}
    assert target.read_bytes() == (b"altered" + original if modified else original)


def test_private_bytes_rejects_hardlinked_frame_png(tmp_path):
    frames = tmp_path.resolve() / "frames"
    frames.mkdir(mode=0o700)
    frame = frames / "observation.png"
    image = bytes.fromhex("89504e470d0a1a0a")
    frame.write_bytes(image)
    frame.chmod(0o600)
    assert paper_authority.private_bytes(frame) == image
    alias = frames / "alias.png"
    os.link(frame, alias)
    assert frame.stat().st_nlink == 2
    with pytest.raises(PermissionError):
        paper_authority.private_bytes(frame)
    alias.unlink()
    frame.chmod(0o644)
    with pytest.raises(PermissionError):
        paper_authority.private_bytes(frame)


def test_delivered_rerun_hands_all_seven_to_paper_plan(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    home = tmp_path.resolve()
    root, live, now, revision, _ = cn_bridge(home)
    current_reader = root / "reports" / f"{DAY}.html"
    newer = current_reader.read_bytes().replace(b"Fixed current", b"Revised")
    verification = json.loads((revision / "report-verification.json").read_bytes())
    verification["report_sha256"] = sha256(newer).hexdigest()
    private_input(revision, "report-verification.json", verification)
    staged = home / "independent-rerun-input"
    revision.rename(staged)
    first = revision.with_name("v01")
    first.mkdir(mode=0o700)
    first_cutoff = f"{DAY}T08:30:00+08:00"
    current_reader.write_bytes(newer.replace(b"Revised", b"Initial"))
    early_info = verification | {
        "revision": "v01", "cutoff": first_cutoff,
        "report_sha256": sha256(current_reader.read_bytes()).hexdigest(),
    }
    for key, name, data in (
        ("projection_sha256", "reader-projection.json", {"date": DAY}),
        ("selection_sha256", "selection-evidence.json", {"date": DAY}),
        ("fees_sha256", "fees.json", {}),
    ):
        raw = private_input(first, name, data).read_bytes()
        early_info[key] = sha256(raw).hexdigest()
    private_input(first, "report-verification.json", early_info)
    private_input(first.parent, "latest-revision.json", {"report_date": DAY,
                                                        "revision": "v01"})
    sdk = BridgeOpenD(halted="SH.600003")
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    initial_at = datetime.fromisoformat(first_cutoff) + timedelta(seconds=1)
    receipt = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, initial_at.timestamp()
    )
    assert receipt["uploaded"] is True and receipt["revision"] == "v01"
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, initial_at, live, tab) == 0
    prior = json.loads(capsys.readouterr().out)
    assert prior["lines"] == [] and prior["execution"] == "evidence_incomplete"
    assert not sdk.quote_calls and not sdk.writes

    staged.rename(revision)
    current_reader.write_bytes(newer)
    private_input(first.parent, "latest-revision.json", {"report_date": DAY,
                                                        "revision": revision.name})
    # The revision appears at the official boundary only after its own verified copy.
    result = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, now.timestamp())
    assert result["uploaded"] is True and result["revision"] == revision.name
    assert Path(result["path"]).read_bytes() == newer
    assert Path(result["path"]).name == f"{DAY}-v2.html"
    old_cloud = (boundary.cloud / current_reader.name).read_bytes()
    assert sha256(old_cloud).hexdigest() == receipt["sha256"]
    [initial_wake, wake] = boundary.wakes
    assert "v01" in initial_wake
    assert DAY in wake and revision.name in wake and "plan" in wake
    assert run_daily_plan(home, sdk, now, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["report_version"] == revision.name
    assert [(row["code"], row["state"]) for row in plan["observations"][:7]] == [
        (code, "blocked" if code == "600003.SH" else "awaiting_approval")
        for code in BRIDGE_CN_CODES
    ]
    assert "600003.SH | 暂不可确认 | 标的已停牌" in plan["display"]
    assert len(plan["lines"]) == 6
    assert sdk.writes == []


def test_revision_handoff_resumes_once_after_upload_and_restart(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    home = tmp_path.resolve()
    root, live, now, revision, _ = cn_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    sdk = BridgeOpenD(halted="SH.600003")
    handoff = home / f".config/trend-animals/daily-state/{DAY}.paper-handoff.json"

    def sync(seconds):
        return delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, now.timestamp() + seconds,
        )

    boundary.uploaded = False
    boundary.tab = "unrelated-tab"
    assert sync(0)["uploaded"] is False
    assert json.loads(handoff.read_bytes())["status"] == "pending"
    assert not boundary.wakes
    boundary.tab = "official-tab"
    assert sync(2)["uploaded"] is False
    [wake] = boundary.wakes
    boundary.uploaded = True
    pending = json.loads(handoff.read_bytes())
    assert pending["status"] == "requested" and pending["revision"] == revision.name
    assert sync(3)["uploaded"] is True and boundary.wakes == [wake]
    args = ("plan", "--handoff", pending["token"])
    authority = handoff.with_name(f"{DAY}.local-authority.json")
    genuine = json.loads(authority.read_bytes())
    for changed in (
        {"source_sha256": "f" * 64}, {"verified_at": now.timestamp() - 301},
    ):
        private_input(authority.parent, authority.name, genuine | changed)
        with monkeypatch.context() as tab, pytest.raises(SystemExit) as blocked:
            run_daily_plan(
                home, sdk, now + timedelta(seconds=4), live, tab, command=args
            )
        assert blocked.value.code == 2
    private_input(authority.parent, authority.name, genuine)
    assert not sdk.quote_calls and not sdk.writes
    capsys.readouterr()
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, now + timedelta(seconds=4), live, tab,
                              command=args) == 0
    first = json.loads(capsys.readouterr().out)
    tab_record(home, "assistant", first["display"], now + timedelta(seconds=5),
               phase="commentary")
    assert sync(6)["uploaded"] is True
    assert json.loads(handoff.read_bytes())["status"] == "requested"
    calls = list(sdk.quote_calls)
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, now + timedelta(seconds=7), live, tab,
                              command=args) == 0
    assert json.loads(capsys.readouterr().out) == first
    assert sdk.quote_calls == calls and sdk.writes == []
    tab_record(home, "assistant", f"```text\n{first['display']}\n```",
               now + timedelta(seconds=8), phase="final_answer")
    assert sync(9)["uploaded"] is True and boundary.wakes == [wake]
    delivered = json.loads(handoff.read_bytes())
    assert (delivered["status"], delivered["plan"], delivered["session"]) == (
        "displayed", first["id"], NATIVE_SESSION,
    )


def test_approved_item_from_delivered_rerun_submits_once(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    home = tmp_path.resolve()
    root, live, now, _, _ = cn_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)

    class AfterClose(BridgeOpenD):
        def get_market_state(self, *, code_list):
            return 0, [{"code": code_list[0], "market_state": "AFTER_HOURS_BEGIN"}]

        def order_list_query(self, **params):
            return self.query("orders", params, [{
                "code": "SH.600004", "currency": "CNY", "qty": 100,
                "dealt_qty": 0, "price": 20, "order_id": "unrelated-existing-order",
                "order_status": "SUBMITTED",
            }])

    sdk = AfterClose()
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, now.timestamp())[
        "uploaded"
    ] is True
    [wake] = boundary.wakes
    token = wake.split()[6].removesuffix(".")
    clock = SimpleNamespace(at=now + timedelta(seconds=1))
    assert run_daily_plan(home, sdk, clock.at, live, monkeypatch,
                          command=("plan", "--handoff", token)) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["report_version"] == "v02"
    assert "SH.600004" not in {line["code"] for line in plan["lines"]}
    old_id = "1" * 64
    before = plan["delivery"].replace(plan["id"], old_id)
    tab_record(
        home, "assistant", before.replace("日报 v02", "日报 v01"),
        now - timedelta(seconds=2), phase="final_answer",
    )
    tab_record(home, "user", f"模拟批准 {old_id} 全部", now - timedelta(seconds=1))
    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)

    def invoke():
        return paper_cli.main(["--session", NATIVE_SESSION, "cycle", plan["id"]])

    assert invoke() == 2 and sdk.writes == []
    capsys.readouterr()
    clock.at += timedelta(seconds=1)
    tab_record(home, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at = datetime.fromisoformat(f"{DAY}T15:05:00+08:00")
    sdk.snapshot_time = f"{DAY} 15:00:00"
    tab_record(home, "user", "只确认第1项", clock.at)
    assert invoke() == 0
    output = [json.loads(row) for row in capsys.readouterr().out.splitlines()]
    result = next(row["results"][0] for row in output if row.get("results"))
    assert result["state"] == "active"
    assert (result["filled"], result["remaining"]) == (0, 100)
    (placed,) = sdk.writes
    assert (placed["code"], placed["qty"], placed["trd_env"]) == (
        "SH.600001", 100, "SIMULATE",
    )
    clock.at += timedelta(seconds=1)
    tab_record(home, "user", "只确认第1项", clock.at)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert set(pool.map(lambda _: invoke(), range(2))) <= {0, 2}
    assert sdk.writes == [placed]


class ZeroValueUSOpenD(BridgeOpenD):
    """Two SDK stock accounts, including a nonempty US position ledger."""

    def __init__(self):
        super().__init__()
        self.positions = [{
            "acc_id": 43, "code": "US.ZERO", "currency": "USD",
            "qty": 7, "market_val": 0,
        }]
        self.position_reads = []

    def get_acc_list(self):
        status, rows = super().get_acc_list()
        return status, rows + [{**rows[0], "acc_id": 43, "trdmarket_auth": ["US"]}]

    def query(self, kind, params, rows):
        assert params.get("trd_env") == "SIMULATE"
        assert params.get("acc_id") in {42, 43}
        self.calls.append((kind, params))
        return 0, rows

    def accinfo_query(self, **params):
        if params["acc_id"] == 43:
            return self.query("funds", params, [{
                "currency": "USD", "total_assets": "100000",
                "available_funds": "100000",
            }])
        return super().accinfo_query(**params)

    def position_list_query(self, **params):
        rows = [row for row in self.positions if row["acc_id"] == params["acc_id"]]
        self.position_reads.append(deepcopy(rows))
        return self.query("positions", params, rows)


def test_daily_cn_plan_and_execution_with_zero_value_us_position(
    tmp_path, monkeypatch, capsys,
):
    _, live, now, _, _ = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")],
    )
    sdk = ZeroValueUSOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live, start=now)
    plan = json.loads(capsys.readouterr().out)
    # CNY 100,000 * 2% / CNY 20 = 100 shares, one round lot.
    assert [(row["code"], row["quantity"], row["notional"])
            for row in plan["lines"]] == [("SH.600001", 100, "2000")]
    assert sdk.positions in sdk.position_reads
    assert "SH.600001" in plan["display"]
    assert "数量 100 | 参考价 20 | 估算 2000 CNY" in plan["display"]
    assert sdk.writes == []
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    assert invoke("cycle", plan["id"]) == 2
    assert sdk.writes == []
    capsys.readouterr()
    sdk.position_reads.clear()
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    assert invoke("cycle", plan["id"]) == 0
    capsys.readouterr()
    assert sdk.positions in sdk.position_reads
    [placed] = sdk.writes
    assert (placed["code"], placed["qty"], placed["trd_env"], placed["acc_id"]) == (
        "SH.600001", 100, "SIMULATE", 42,
    )
    sdk.history = [{
        **placed, "order_id": "paper-a", "order_status": "FILLED_ALL",
        "dealt_qty": 100, "dealt_avg_price": "20",
    }]
    assert invoke("reconcile", plan["id"]) == 0
    [result] = json.loads(capsys.readouterr().out)["results"]
    assert (result["state"], result["filled"], result["remaining"]) == (
        "filled", 100, 0,
    )
    assert invoke("cycle", plan["id"]) == 0
    assert sdk.writes == [placed]


@pytest.mark.parametrize(
    ("power", "fresh_capacity"),
    [(None, 1000), (0, 1000), (-1, 1000), (1, 1000), (750, 1000),
     (100000, 1000), (0, 99), (0, 0), (0, None)],
)
def test_daily_native_cash_order_ignores_account_power(
    tmp_path, monkeypatch, capsys, power, fresh_capacity,
):
    root, live, now, _, _ = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")],
    )

    class NativeCashOpenD(BridgeOpenD):
        cash_capacity = 1000

        def accinfo_query(self, **params):
            assert params["currency"] == "CNH"
            return self.query("funds", params, [{
                "currency": "N/A", "available_funds": "N/A",
                "net_cash_power": "N/A", "total_assets": 150000,
                "cash": 10100, "frozen_cash": 100,
                **({"power": power} if power is not None else {}),
            }])

        def acctradinginfo_query(self, **params):
            assert params["code"] == "SH.600001"
            return self.query("capacity", params, [{
                "max_cash_buy": self.cash_capacity,
            }])

    sdk = NativeCashOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live, start=now)
    plan = json.loads(capsys.readouterr().out)
    # 150,000 CNY * 2% = 3,000 CNY; /20 = 150 shares -> one 100-share lot.
    # Usable cash is 10,000 CNY; generic account power has no role.
    assert [(row["code"], row["quantity"], row["notional"], row["currency"])
            for row in plan["lines"]] == [("SH.600001", 100, "2000", "CNY")]
    assert sdk.writes == []
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    assert invoke("cycle", plan["id"]) == 2
    assert sdk.writes == []
    capsys.readouterr()
    sdk.cash_capacity = fresh_capacity
    sdk.calls.clear()
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    if fresh_capacity == 1000:
        with single_order_idle_clock(monkeypatch, root, clock, sdk, plan):
            assert invoke("cycle", plan["id"]) == 0
    else:
        assert invoke("cycle", plan["id"]) == 0
    output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    [result] = next(row["results"] for row in output if row.get("results"))
    assert any(kind == "funds" for kind, _ in sdk.calls)
    assert any(kind == "capacity" for kind, _ in sdk.calls)
    if fresh_capacity != 1000:
        assert (result["state"], result["reason"]) == (
            "skipped", "approved_size_unavailable",
        )
        assert sdk.writes == []
        return
    [placed] = sdk.writes
    assert (placed["code"], placed["qty"], placed["trd_env"], placed["acc_id"]) == (
        "SH.600001", 100, "SIMULATE", 42,
    )
    sdk.history = [{
        **placed, "order_id": "paper-a", "order_status": "FILLED_ALL",
        "dealt_qty": 100, "dealt_avg_price": "20",
    }]
    assert invoke("reconcile", plan["id"]) == 0
    [result] = json.loads(capsys.readouterr().out)["results"]
    assert (result["state"], result["filled"], result["remaining"]) == (
        "filled", 100, 0,
    )
    assert invoke("cycle", plan["id"]) == 0
    assert sdk.writes == [placed]


@pytest.mark.parametrize("stage", ["plan", "submit"])
@pytest.mark.parametrize(
    "valuation", ["held-zero", "missing", "malformed", "nan", "infinity"],
)
def test_zero_value_position_keeps_holding_and_unknown_valuation_guard(
    tmp_path, monkeypatch, capsys, stage, valuation,
):
    _, live, now, _, _ = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")],
    )
    sdk = ZeroValueUSOpenD()
    position = deepcopy(sdk.positions[0])
    if valuation == "held-zero":
        position.update(acc_id=42, code="SH.600001", currency="CNY")
    elif valuation == "missing":
        del position["market_val"]
    else:
        position["market_val"] = {
            "malformed": "N/A", "nan": "NaN", "infinity": "Infinity",
        }[valuation]
    reason = ("instrument_position" if valuation == "held-zero"
              else "portfolio_exposure_unverified")
    if stage == "plan":
        sdk.positions = [position]
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live, start=now)
    plan = json.loads(capsys.readouterr().out)
    if stage == "plan":
        assert plan["lines"] == []
        assert {item["reason"] for item in plan["skipped"]} == {reason}
    else:
        assert [(row["code"], row["quantity"]) for row in plan["lines"]] == [
            ("SH.600001", 100),
        ]
        clock.at += timedelta(seconds=1)
        tab_record(
            tmp_path, "assistant", plan["display"], clock.at, phase="final_answer",
        )
        clock.at = datetime.fromisoformat(f"{DAY}T10:00:00+08:00")
        sdk.snapshot_time = f"{DAY} 09:59:00"
        sdk.positions = [position]
        sdk.position_reads.clear()
        tab_record(tmp_path, "user", "只确认第1项", clock.at)
        assert invoke("cycle", plan["id"]) == 0
        output = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        [result] = next(row["results"] for row in output if row.get("results"))
        assert (result["state"], result["reason"]) == (
            "skipped", reason if valuation == "held-zero"
            else "execution_conditions_unverified",
        )
    assert [position] in sdk.position_reads
    assert position["qty"] == 7
    assert sdk.writes == []


def test_daily_bridge_preflights_seven_qualified_items_outside_legacy_seats(
    tmp_path,
    monkeypatch,
    capsys,
):
    _, live, now, _, _ = cn_bridge(tmp_path)
    sdk = BridgeOpenD()
    assert run_daily_plan(tmp_path, sdk, now, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["execution"] == "awaiting_scheduled_tab_approval"
    assert {r["code"]: r["quantity"] for r in plan["lines"]} == {
        "SH.600001": 100,
        "SH.600002": 100,
        "SH.600003": 100,
        "SH.600004": 100,
        "SZ.000001": 100,
        "SZ.000002": 100,
        "SZ.300001": 100,
    }
    assert "600005" not in plan["delivery"]
    assert all("600005" not in str(item) for item in sdk.quote_calls)
    assert sdk.writes == []


def test_display_only_class_preserves_paper_inputs(tmp_path, monkeypatch, capsys):
    def read_plan(home, *, include_board):
        root, live, now, revision, selection = frozen_bridge(
            home,
            [("600001.SH", "CN", "qualified"), ("600005.SH", "CN", "unknown")],
        )
        if include_board:
            projection_path = revision / "reader-projection.json"
            projection = json.loads(projection_path.read_bytes())
            group = projection["long"][0]
            projection["collection"]["parent_board"] = {
                "state": "verified", "complete": True,
                "version": projection["board_version"],
                "source": "frozen financial-assets mother board",
                "observed_at": projection["cutoff"], "row_count": 3,
                "groups": [
                    {"name": group["name"], "strength": 87, "row_date": DATA_DAY},
                    {"name": "Display-only stale class", "strength": 96,
                     "row_date": "2026-11-22"},
                    {"name": "Display-only undated class", "strength": 0},
                ],
            }
            digest = sha256(
                private_input(revision, projection_path.name, projection).read_bytes()
            ).hexdigest()
            selection["projection_sha256"] = digest
            selection["daily_bridge"]["projection_sha256"] = digest
            verification = revision / "report-verification.json"
            info = json.loads(verification.read_bytes())
            private_input(
                revision, verification.name, info | {"projection_sha256": digest}
            )
            update_selection(revision, selection)

        _, selection, _ = paper_authority.latest_report(
            root, DAY, RELEASE, frozen_revision="v02"
        )
        inventory = [
            (row["projection_path"], row["identity"], row["group"],
             row["direction"], row["state"])
            for row in selection["daily_bridge"]["observations"]
        ]
        broker = BridgeOpenD()
        assert run_daily_plan(home, broker, now, live, monkeypatch) == 0
        plan = json.loads(capsys.readouterr().out)
        assert plan["execution"] == "awaiting_scheduled_tab_approval"
        assert broker.writes == []
        return inventory, [
            (line["code"], line["direction"], line["quantity"])
            for line in plan["lines"]
        ]

    baseline = read_plan(tmp_path / "original", include_board=False)
    enriched = read_plan(tmp_path / "display-rows", include_board=True)
    assert baseline == enriched == (
        [
            ("/long/0/direct/0", "exact-CN-600001.SH", "Verified board group",
             "long", "qualified"),
            ("/long/0/direct/1", "exact-CN-600005.SH", "Verified board group",
             "long", "unknown"),
        ],
        [("SH.600001", "long", 100)],
    )


def test_daily_bridge_halted_item_does_not_block_other_six(
    tmp_path, monkeypatch, capsys
):
    _, live, now, _, _ = cn_bridge(tmp_path)
    sdk = BridgeOpenD(halted="SH.600003")
    assert run_daily_plan(tmp_path, sdk, now, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert {row["code"] for row in plan["lines"]} == {
        "SH.600001",
        "SH.600002",
        "SH.600004",
        "SZ.000001",
        "SZ.000002",
        "SZ.300001",
    }
    assert {"code": "600003.SH", "reason": "market_halted"} in plan["skipped"]
    assert sdk.writes == []


@pytest.mark.parametrize("all_blocked", [False, True], ids=["mixed", "all-blocked"])
def test_daily_card_explains_distinct_opening_blockers(
    tmp_path, monkeypatch, capsys, all_blocked,
):
    _, live, now, _, _ = cn_bridge(tmp_path)

    class ExistingExposure(BridgeOpenD):
        def get_market_state(self, *, code_list):
            return 0, [{"code": code_list[0], "market_state": "AFTER_HOURS_BEGIN"}]

        def order_list_query(self, **params):
            return self.query("orders", params, [
                {"code": code, "currency": "CNY", "qty": 100,
                 "dealt_qty": 40 if state == "FILLED_PART" else 0,
                 "price": 20, "order_id": f"private-id-{index}", "order_status": state}
                for index, (code, state) in enumerate((
                    ("SH.600002", "SUBMITTED"),
                    ("SH.600003", "UNRECOGNIZED"),
                    ("SH.600004", "FILLED_PART"),
                    ("SZ.000001", "SUBMITTED"),
                    ("SZ.000001", "UNRECOGNIZED"),
                ))
            ])

    sdk = ExistingExposure(halted="SZ.300001")
    held = ["SH.600001", "SH.600004", "SZ.000001"]
    if all_blocked:
        held.append("SZ.000002")
    sdk.positions = [
        {"acc_id": 42, "code": code, "currency": "CNY", "qty": 100, "market_val": 2000}
        for code in held
    ]
    clock, call = tab_cli(tmp_path, monkeypatch, sdk, live, start=now)
    output = capsys.readouterr().out
    plan = json.loads(output)
    display = plan["display"]
    skipped = {
        "SH.600001": "instrument_position",
        "SH.600002": "instrument_working_order",
        "SH.600003": "instrument_order_reconciliation_pending",
        "SH.600004": "instrument_working_order",
        "SZ.000001": "instrument_order_reconciliation_pending",
        "300001.SZ": "market_halted",
        "600005.SH": "observation_unverified",
    }
    if all_blocked:
        skipped["SZ.000002"] = "instrument_position"
    assert {item["code"]: item["reason"] for item in plan["skipped"]} == skipped
    for code, reason in {
        "600001.SH": "已有持仓",
        "600002.SH": "已有挂单",
        "600003.SH": "委托状态待核，需对账",
        "600004.SH": "已有挂单",
        "000001.SZ": "委托状态待核，需对账",
        "300001.SZ": "标的已停牌",
    }.items():
        assert f"{code} | 暂不可确认 | {reason}" in display.splitlines()
    assert "private-id-" not in output
    assert sdk.writes == []
    assert [(line["code"], line["quantity"]) for line in plan["lines"]] == (
        [] if all_blocked else [("SZ.000002", 100)]
    )

    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert call("cycle", plan["id"]) == 2
    assert sdk.writes == []
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", display, clock.at, phase="final_answer")
    clock.at = datetime.fromisoformat(f"{DAY}T15:05:00+08:00")
    sdk.snapshot_time = f"{DAY} 15:00:00"
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert call("cycle", plan["id"]) == (2 if all_blocked else 0)
    assert [(order["code"], order["qty"]) for order in sdk.writes] == (
        [] if all_blocked else [("SZ.000002", 100)]
    )
    if all_blocked:
        assert "000002.SZ | 暂不可确认 | 已有持仓" in display.splitlines()
        assert "delivery" not in plan and "回复「" not in display


def test_daily_card_keeps_already_displayed_legacy_reason_and_approval(
    tmp_path, monkeypatch, capsys,
):
    root, live, now, _, _ = frozen_bridge(tmp_path, [
        ("600001.SH", "CN", "qualified"), ("600002.SH", "CN", "qualified"),
    ])

    class AfterClose(BridgeOpenD):
        def get_market_state(self, *, code_list):
            return 0, [{"code": code_list[0], "market_state": "AFTER_HOURS_BEGIN"}]

    sdk = AfterClose()
    sdk.positions = [{
        "acc_id": 42, "code": "SH.600001", "currency": "CNY", "qty": 100,
        "market_val": 2000,
    }]
    clock, call = tab_cli(tmp_path, monkeypatch, sdk, live, start=now)
    candidate = json.loads(capsys.readouterr().out)
    plan_id = candidate["id"]
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with paper_entry.transaction(database) as store:
        body = store.execute("SELECT body FROM plans WHERE id=?", (plan_id,)).fetchone()
        legacy = json.loads(body["body"])
        legacy.pop("display_reason_version", None)
        legacy["observations"][0]["reason"] = "instrument_busy"
        legacy["skipped"][0]["reason"] = "instrument_busy"
        legacy["content_hash"] = paper_entry.fingerprint({
            key: value for key, value in legacy.items()
            if key not in {"id", "content_hash"}
        })
        store.execute("UPDATE plans SET body=? WHERE id=?",
                      (paper_entry.encode(legacy), plan_id))

    header, approval_line, timing = candidate["delivery"].splitlines()
    former_display = "\n".join([
        header, f"trend_v3 / trend507-{DAY} | 来源 {RELEASE} | 截至 {now.isoformat()}",
        "600001.SH | 暂不可确认 | instrument_busy", approval_line,
        "回复「确认全部」「只确认第1项」或「确认第1、3项」。",
        "若紧接此卡且期间没有其他对话，也可回复「同意」。", timing,
    ])
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "assistant", former_display, clock.at, phase="final_answer")
    assert call("plan") == 0
    recovered = json.loads(capsys.readouterr().out)
    assert recovered["id"] == plan_id and recovered["display"] == former_display
    clock.at = datetime.fromisoformat(f"{DAY}T15:05:00+08:00")
    sdk.snapshot_time = f"{DAY} 15:00:00"
    tab_record(tmp_path, "user", "同意", clock.at)
    assert call("cycle", plan_id) == 0
    assert [(order["code"], order["qty"]) for order in sdk.writes] == [
        ("SH.600002", 100),
    ]
    capsys.readouterr()
    assert call("status") == 0
    [skipped] = json.loads(capsys.readouterr().out)["skipped"]
    assert skipped["reason"] == "instrument_busy"


@pytest.mark.parametrize(
    "damage",
    ["missing", "rev", "date", "cutoff", "identity", "event", "source", "bytes"],
)
def test_daily_bridge_rejects_mixed_revision_cutoff_and_identity(
    tmp_path,
    monkeypatch,
    capsys,
    damage,
):
    root, live, now, revision, selection = cn_bridge(tmp_path)
    sdk = BridgeOpenD()
    assert run_daily_plan(tmp_path, sdk, now, live, monkeypatch) == 0
    assert len(json.loads(capsys.readouterr().out)["lines"]) == 7
    state = root / "reports/_evidence/.paper-entry/state.sqlite3"
    original_state = state.read_bytes()
    payload = selection["daily_bridge"]
    row = payload["observations"][0]
    sdk.calls.clear()
    sdk.quote_calls.clear()
    if damage == "missing":
        selection.pop("daily_bridge")
    elif damage == "rev":
        payload["revision"] = "v01"
    elif damage == "date":
        payload["report_date"] = DATA_DAY
    elif damage == "cutoff":
        payload["cutoff"] = (now - timedelta(minutes=1)).isoformat()
    elif damage == "identity":
        row["identity"] = "different-instrument"
    elif damage == "event":
        row["facts"]["labels"]["value"] = []
    elif damage == "source":
        private_input(revision, "bridge-fixture-native.json", {"data": []})
    elif damage == "bytes":
        private_input(
            revision, "selection-evidence.json", selection | {"daily_bridge": {}}
        )
    if damage != "bytes":
        update_selection(revision, selection)
    with pytest.raises(SystemExit, match="2"):
        run_daily_plan(tmp_path, sdk, now, live, monkeypatch)
    assert capsys.readouterr().err in {
        "Paper planning stopped: daily observation evidence unverified.\n",
        "Paper planning stopped: daily report artifact digest does not match.\n",
    }
    assert state.read_bytes() == original_state
    assert sdk.quote_calls == sdk.calls == sdk.writes == []


def test_daily_bridge_links_verified_item_once_and_keeps_gaps(
    tmp_path, monkeypatch, capsys
):
    root, live, now, revision, selection = frozen_bridge(
        tmp_path,
        [
            ("600001.SH", "CN", "qualified"),
            ("600001.SH", "CN", "qualified"),
            ("600002.SH", "CN", "unknown"),
            ("600003.SZ", "CN", "qualified"),
            ("600001.SH", "US", "qualified"),
            ("600004.SH", "CN", "withdrawn"),
        ],
    )
    projection_path = revision / "reader-projection.json"
    data = json.loads(projection_path.read_bytes())
    first = data["long"][0]
    second = deepcopy(first) | {"name": "Separate qualifying group", "seat": 5}
    second["direct"] = [first["direct"].pop(1)]
    data["long"].append(second)
    parent_groups = data["collection"]["parent_board"]["groups"]
    parent_groups.append(parent_groups[0] | {"name": second["name"]})
    digest = sha256(
        private_input(revision, projection_path.name, data).read_bytes()
    ).hexdigest()
    selection["projection_sha256"] = digest
    selection["daily_bridge"]["projection_sha256"] = digest
    for index, row in enumerate(selection["daily_bridge"]["observations"]):
        if index == 1:
            row.update(group=second["name"], projection_path="/long/1/direct/0")
        elif index > 1:
            row["projection_path"] = f"/long/0/direct/{index - 1}"
    verification = json.loads((revision / "report-verification.json").read_bytes())
    private_input(
        revision,
        "report-verification.json",
        verification | {"projection_sha256": digest},
    )
    update_selection(revision, selection)
    sdk = BridgeOpenD()
    assert run_daily_plan(tmp_path, sdk, now, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [(r["code"], r["quantity"]) for r in plan["lines"]] == [("SH.600001", 100)]
    assert {
        ("600002.SH", "observation_unverified"),
        ("600003.SZ", "route_unverified"),
        ("600001.SH", "simulate_account_unavailable"),
        ("600004.SH", "observation_withdrawn"),
    } <= {(row["code"], row["reason"]) for row in plan["skipped"]}
    scope = {
        "id": NATIVE_SESSION,
        "owner": "official-tab",
        "date": DAY,
        "kind": "scheduled",
    }
    service = paper_entry.PaperEntry(
        root / "reports/_evidence/.paper-entry/state.sqlite3",
        Broker(),
        scope,
    )
    stored, _ = service.current_plan(plan["id"])
    assert stored["lines"][0]["observation_paths"] == [
        "/long/0/direct/0",
        "/long/1/direct/0",
    ]
    assert sdk.writes == []


def test_daily_bridge_cycle_replays_partial_fills_as_verified_holdings(
    tmp_path,
    monkeypatch,
    capsys,
):
    historical = tmp_path / "previous-isolated-run"
    old_root, _, _, _, _ = frozen_bridge(
        historical,
        [("600001.SH", "CN", "qualified")],
        late=True,
    )
    assert (
        paper_cli.main(["rehearse", str(old_root), DAY, "v02", "--release", RELEASE])
        == 0
    )
    replay = json.loads(capsys.readouterr().out)
    assert replay["lines"] == [] and replay["order_writes"] == replay["broker_io"] == 0
    assert replay["skipped"] == [{"code": "600001.SH", "reason": "missed_open"}]

    first_late = tmp_path / "scheduled-after-open"
    _, late_owner, late_at, _, _ = frozen_bridge(
        first_late,
        [("600001.SH", "CN", "qualified")],
        late=True,
    )
    cn_sdk = BridgeOpenD()
    assert run_daily_plan(first_late, cn_sdk, late_at, late_owner, monkeypatch) == 0
    late_plan = json.loads(capsys.readouterr().out)
    assert [(row["code"], row["quantity"]) for row in late_plan["lines"]] == [
        ("SH.600001", 100)
    ]
    assert cn_sdk.writes == []

    root, live, now, _, _ = frozen_bridge(
        tmp_path / "scheduled",
        [("ABC", "US", "qualified"), ("XYZ", "US", "qualified")],
        late=True,
    )
    home = tmp_path / "scheduled"
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(home, monkeypatch, sdk, live, start=now)
    plan = json.loads(capsys.readouterr().out)
    assert [(r["code"], r["quantity"]) for r in plan["lines"]] == [
        ("US.ABC", 100),
        ("US.XYZ", 100),
    ]
    reader = root / "reports" / f"{DAY}.html"

    def positions():
        capsys.readouterr()
        assert invoke("status") == 0
        return json.loads(capsys.readouterr().out)["holdings"]["positions"]

    show_plan(home, plan, clock.at + timedelta(seconds=1))
    clock.at += timedelta(seconds=2)
    assert invoke("cycle", plan["id"]) == 2
    tab_record(home, "user", "只确认第1项", clock.at, recipient="other-tab")
    assert invoke("cycle", plan["id"]) == 2
    assert sdk.writes == []
    clock.at += timedelta(seconds=1)
    tab_record(home, "user", "只确认第1项", clock.at)
    assert invoke("approve", plan["id"]) == 0
    assert positions() == []
    assert invoke("cycle", plan["id"]) == 0
    (order,) = sdk.writes
    assert (order["code"], order["qty"], order["trd_env"]) == (
        "US.ABC",
        100,
        "SIMULATE",
    )
    assert positions() == []
    assert "ABC</td>" not in reader.read_text()

    def report_fill(quantity, state):
        sdk.history = [
            {
                **order,
                "order_id": "paper-a",
                "order_status": state,
                "dealt_qty": quantity,
                "dealt_avg_price": "20",
            }
        ]
        sdk.positions = [
            {
                "acc_id": 42,
                "code": "US.ABC",
                "currency": "USD",
                "qty": quantity,
                "market_val": str(quantity * 21),
                "nominal_price": "21",
                "cost_price": "20",
                "cost_price_valid": True,
            }
        ]
        clock.at += timedelta(seconds=1)
        assert invoke("reconcile", plan["id"]) == 0
        assert [p["quantity"] for p in positions()] == [str(quantity)]
        assert f"<td>ABC</td><td>{quantity} 股</td>" in reader.read_text()

    report_fill(40, "FILLED_PART")
    report_fill(40, "FILLED_PART")
    report_fill(100, "FILLED_ALL")
    assert invoke("cycle", plan["id"]) == 0
    assert len(sdk.writes) == 1
    sdk.positions = []
    assert invoke("reconcile", plan["id"]) == 0
    assert positions() == []


def test_daily_bridge_keeps_manual_crypto_outside_approval_items(
    tmp_path, monkeypatch, capsys
):
    root, live, now, _, _ = frozen_bridge(
        tmp_path,
        [
            ("ABC", "US", "qualified"),
            ("BTC-USD", "CRYPTO", "qualified"),
            ("ETH-USD", "CRYPTO", "unknown"),
        ],
        late=True,
    )
    sdk = PlanningOpenD()
    clock, invoke = tab_cli(tmp_path, monkeypatch, sdk, live, start=now)
    plan = json.loads(capsys.readouterr().out)
    assert [row["code"] for row in plan["lines"]] == ["US.ABC"]
    assert "BTC" not in plan["delivery"] and "ETH" not in plan["delivery"]
    (manual,) = plan["manual"]
    assert (
        manual["code"],
        manual["direction"],
        manual["currency"],
        manual["state"],
    ) == (
        "BTC-USD",
        "long",
        "USD",
        "pending_verification",
    )
    assert set(manual["missing"]) == {
        "funds",
        "exposure",
        "limit_price",
        "quantity_precision",
    }
    assert "quantity" not in manual and "item" not in manual
    assert all("BTC" not in str(params) for _, params in sdk.quote_calls)

    show_plan(tmp_path, plan, clock.at + timedelta(seconds=1))
    clock.at += timedelta(seconds=2)
    tab_record(tmp_path, "user", "完成了", clock.at)
    assert invoke("cycle", plan["id"]) == 2
    assert sdk.writes == []
    capsys.readouterr()
    assert invoke("plan") == 0
    assert json.loads(capsys.readouterr().out) == plan
    assert invoke("status") == 0
    assert json.loads(capsys.readouterr().out)["holdings"]["positions"] == []
    assert "BTC" not in (root / "reports" / f"{DAY}.html").read_text()


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("pending-board", "daily_board_coverage_unverified"),
        ("missing-class", "daily_class_coverage_unverified"),
        ("pending-members", "daily_member_coverage_unverified"),
        ("pending-target", "daily_target_coverage_unverified"),
        ("verified-empty", None),
        ("verified-empty-group", None),
        ("mixed-applicable-board-days", None),
        ("qualified-with-unrelated-pending", None),
    ],
)
def test_daily_bridge_incomplete_empty_report_is_not_verified_no_candidates(
    tmp_path,
    monkeypatch,
    capsys,
    case,
    reason,
):
    positive = case == "qualified-with-unrelated-pending"
    if positive:
        _, live, now, revision, selection = cn_bridge(tmp_path)
    else:
        _, live, now, revision, selection = frozen_bridge(tmp_path, ())
    projection = json.loads((revision / "reader-projection.json").read_bytes())
    collection = projection["collection"]
    group = projection["long"][0]
    group_name = group["name"]
    other = {"name": "Other direction coverage pending", "seat": 1, "direct": []}
    group_required = case in {
        "missing-class",
        "pending-members",
        "pending-target",
        "verified-empty-group",
    }
    board_rows = [
        {
            "name": group_name,
            "strength": 87 if group_required or positive else 50,
            "row_date": DATA_DAY,
            "indicator": "green",
        },
    ]
    collection["parent_board"] = {
        "state": "pending" if case == "pending-board" else "verified",
        "complete": case not in {"pending-board", "qualified-with-unrelated-pending"},
        "source": "independent retained board",
        "version": projection["board_version"],
        "observed_at": (now - timedelta(minutes=5)).isoformat(),
        "row_count": len(board_rows),
        "groups": board_rows,
    }
    if case == "pending-board":
        collection["parent_board"].update(row_count=0, groups=[])
    if positive:
        projection["short"] = [other]
    elif case in {"pending-members", "pending-target", "verified-empty-group"}:
        if case != "pending-members":
            group["coverage"] = {"state": "complete", "instrument_ids": []}
            collection["evidence"]["/long/0/coverage"] = receipt(
                group_name,
                group["coverage"],
                market="BOARD",
                kind=None,
            )
    else:
        projection["long"] = []

    if case == "mixed-applicable-board-days":
        earlier = (
            (datetime.fromisoformat(DATA_DAY) - timedelta(days=3)).date().isoformat()
        )
        board_rows[0]["market"] = "US"
        board_rows.append(
            {
                "name": "Other market",
                "strength": 51,
                "row_date": earlier,
                "market": "HK",
            }
        )
        collection["parent_board"]["row_count"] = 2
        collection["targets"]["HK"] = earlier
        collection["target_evidence"]["HK"] = deepcopy(
            collection["target_evidence"]["US"]
        ) | {"sessions": [earlier]}
    elif case not in {"pending-board", "qualified-with-unrelated-pending"}:
        projection["board_date"] = DATA_DAY
        collection["targets"]["BOARD"] = DATA_DAY
        collection["target_evidence"]["BOARD"] = {
            "state": "verified",
            "kind": "continuous",
            "report_date": DAY,
            "basis_date": DATA_DAY,
            "source": "frozen board calendar",
        }
        collection["parent_board"]["data_date"] = DATA_DAY
    if case == "pending-target":
        collection["targets"]["US"] = None

    projection_path = private_input(revision, "reader-projection.json", projection)
    digest = sha256(projection_path.read_bytes()).hexdigest()
    selection["projection_sha256"] = digest
    selection["daily_bridge"]["projection_sha256"] = digest
    info = json.loads((revision / "report-verification.json").read_bytes())
    private_input(
        revision,
        "report-verification.json",
        info | {"projection_sha256": digest},
    )
    update_selection(revision, selection)

    sdk = BridgeOpenD()
    assert run_daily_plan(tmp_path, sdk, now, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert sdk.writes == []
    if positive:
        assert len(plan["lines"]) == 7
        assert plan["execution"] == "awaiting_scheduled_tab_approval"
    else:
        assert plan["lines"] == []
        assert "delivery" not in plan and "approve_all" not in plan
        assert sdk.quote_calls == sdk.calls == []
        if reason:
            assert plan["execution"] == "evidence_incomplete"
            assert {"reason": reason} in plan["skipped"]
        else:
            assert plan["execution"] == "verified_no_candidates"
            assert plan["skipped"] == []


def versioned_edition(root, revision="v03", body=None, release=RELEASE, *, cutoff=None):
    reader = root / "reports" / f"{DAY}.html"
    body = (
        body
        or b'<html>New edition<section id="simulation"><h2>paper</h2></section></html>'
    )
    reader.write_bytes(body)
    evidence = root / "reports/_evidence" / DAY / revision
    evidence.mkdir(mode=0o700)
    info = {
        "report_date": DAY,
        "revision": revision,
        "source": {"commit": release},
        "status": "reader_verified",
        "report_sha256": sha256(body).hexdigest(),
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"), True
        ),
    }
    if cutoff is not None:
        info["cutoff"] = cutoff.isoformat()
    for field, name, value in (
        ("projection_sha256", "reader-projection.json", {"date": DAY}),
        ("selection_sha256", "selection-evidence.json", {"date": DAY}),
        ("fees_sha256", "fees.json", {}),
    ):
        info[field] = sha256(
            private_input(evidence, name, value).read_bytes()
        ).hexdigest()
    private_input(evidence, "report-verification.json", info)
    private_input(
        evidence.parent,
        "latest-revision.json",
        {"report_date": DAY, "revision": revision},
    )
    return body, info


def versioned_setup(home, host, monkeypatch):
    data, _ = report("ABC")
    root, live, _ = daily_files(home, data)
    boundary = delivery_boundaries(home, root, live, host, monkeypatch)
    return root, live, boundary


def read_delivery(host, home, revision, monkeypatch):
    sync = sys.modules["daily_sync"]
    monkeypatch.setattr(sync.time, "time", lambda: PREOPEN.timestamp() + 2)
    return sync.sync_report(home, DAY, revision, None, NATIVE_LAUNCH)


@pytest.mark.parametrize("failure", ["pending", "verification", "permission"])
def test_versioned_reports_preserve_previous_link_on_pending_upload(
    tmp_path,
    monkeypatch,
    delivery_host,
    failure,
):
    home = tmp_path.resolve()
    root, live, boundary = versioned_setup(home, delivery_host, monkeypatch)
    old = (root / "reports" / f"{DAY}.html").read_bytes()
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    original = boundary.cloud / f"{DAY}.html"
    assert first["uploaded"] is True and original.read_bytes() == old
    new_release = "a" * 40
    new, info = versioned_edition(root, release=new_release, cutoff=PREOPEN)
    for name in ("daily_release", "daily_host", "daily_paper", "daily_sync"):
        monkeypatch.setattr(sys.modules[name], "PIN", new_release)
    wakes = list(boundary.wakes)
    state = home / ".config/trend-animals/daily-state"
    authority = state / f"{DAY}.local-authority.json"
    previous_authority = authority.read_bytes()
    # Only cloud failures use a busy tab to separate publication from wake timing.
    if failure != "verification":
        live["status"]["state"] = "working"
    boundary.uploaded = False
    if failure == "verification":
        target = root / "reports/_evidence" / DAY / "v03/report-verification.json"
        saved = target.read_bytes()
        target.write_bytes(b"broken")
        with pytest.raises(ValueError):
            delivery_host.host_sync_once(
                home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1
            )
        target.write_bytes(saved)
    elif failure == "permission":
        with monkeypatch.context() as denied:
            denied.setattr(
                delivery_host, "folder_identity", lambda _: {"permission": "read-only"}
            )
            with pytest.raises(ValueError):
                delivery_host.host_sync_once(
                    home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1
                )
    else:
        pending = delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1
        )
        assert pending["uploaded"] is False
    assert original.read_bytes() == old
    assert boundary.wakes == wakes
    if failure == "verification":
        assert live["status"]["state"] == "done"
        assert authority.read_bytes() == previous_authority
    pending = read_delivery(delivery_host, home, "v03", monkeypatch)
    assert pending["uploaded"] is False and pending["path"] == str(original)
    with pytest.raises(ValueError, match="upload receipt"):
        paper_authority.upload_receipt(
            home, {"date": DAY, "launch": NATIVE_LAUNCH}, info
        )
    # A distinct host process reads persisted state, including the old release.
    live["status"]["state"] = "done"
    boundary.uploaded = True
    ok, result = restarted_versioned_sync(home, PREOPEN.timestamp() + 2)
    assert ok, result
    second = boundary.cloud / f"{DAY}-v2.html"
    assert result["uploaded"] is True and result["path"] == str(second)
    assert original.read_bytes() == old and second.read_bytes() == new
    assert read_delivery(delivery_host, home, "v03", monkeypatch)["path"] == str(second)
    handoff = json.loads((state / f"{DAY}.paper-handoff.json").read_bytes())
    assert handoff["revision"] == "v03" and handoff["status"] == "requested"


def restarted_versioned_sync(home, at):
    """Fork starts a distinct host process, exercising only durable receipt state."""
    import multiprocessing

    context = multiprocessing.get_context("fork")
    receiver, sender = context.Pipe(duplex=False)

    def run():
        try:
            host = importlib.reload(sys.modules["daily_host"])
            sender.send((True, host.host_sync_once(home, DAY, NATIVE_LAUNCH, at)))
        except Exception as error:
            sender.send((False, type(error).__name__ + ": " + str(error)))
        finally:
            sender.close()

    process = context.Process(target=run)
    process.start()
    sender.close()
    try:
        assert receiver.poll(15), "host child did not complete"
        result = receiver.recv()
        process.join(5)
        assert process.exitcode == 0
        return result
    finally:
        if process.is_alive():
            process.terminate()
            process.join(5)
        receiver.close()


def report_content(body):
    before, simulation = body.split(b'<section id="simulation">', 1)
    simulation, after = simulation.split(b"</section>", 1)
    return (before, after), simulation


def record_test_holdings(home, sdk, live, monkeypatch, revision, quantity, at):
    snapshot = {
        "schema": "trend-v3-manual-holdings.v1",
        "strategy": "trend-v3",
        "environment": "SIMULATE",
        "date": DAY,
        "report_version": revision,
        "account": "manual-crypto",
        "positions": [{
            "code": "BTC", "market": "CRYPTO", "product": "crypto",
            "currency": "USD", "quantity": quantity,
            "average_entry": "64000", "unrealized_pnl": None,
        }],
    }
    path = private_input(home, "manual.json", snapshot)
    tab_record(home, "user", "模拟持仓 " + paper_entry.encode(snapshot), at)
    with monkeypatch.context() as tab:
        assert run_daily_plan(
            home, sdk, at, live, tab, command=("manual-holdings", str(path))
        ) == 0


def followup_planning_edition(root, prior, revision, body, cutoff):
    _, info = versioned_edition(root, revision=revision, body=body, cutoff=cutoff)
    edition = root / "reports/_evidence" / DAY / revision
    for key, filename in (
        ("projection_sha256", "reader-projection.json"),
        ("selection_sha256", "selection-evidence.json"),
    ):
        retained = json.loads((edition.with_name(prior) / filename).read_bytes())
        if filename == "reader-projection.json":
            retained["cutoff"] = cutoff.isoformat()
        path = private_input(edition, filename, retained)
        info[key] = sha256(path.read_bytes()).hexdigest()
    private_input(edition, "report-verification.json", info)


@pytest.mark.parametrize("legacy", [False, True])
def test_versioned_report_retry_and_display_refresh(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
    legacy,
):
    home = tmp_path.resolve()
    root, live, boundary = versioned_setup(home, delivery_host, monkeypatch)
    original = boundary.cloud / f"{DAY}.html"
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    old = original.read_bytes()
    state = home / ".config/trend-animals/daily-state"
    current = "v03" if legacy else "v02"
    following = "v04" if legacy else "v03"
    original_wakes = 2 if legacy else 1
    if legacy:
        # The authentic historical receipt format has no release or path field.
        for key in ("release", "path", "basename", "last_confirmed_path"):
            first.pop(key, None)
        first["identity"]["uploaded"] = False  # transient flags are not identity
        private_input(state, f"{DAY}.upload.json", first)
        (state / f"{DAY}.deliveries.json").unlink()
        with pytest.raises(ValueError, match="no trusted destination"):
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
        archived = root / "reports/_evidence" / DAY / "v02/reader-original.html"
        archived.write_bytes(old)
        archived.chmod(0o600)
        followup_planning_edition(root, "v02", current, old, PREOPEN)
        upgraded = delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp()
        )
        assert upgraded["uploaded"] and upgraded["revision"] == current
    ok, replay = restarted_versioned_sync(home, PREOPEN.timestamp() + 1)
    published = boundary.cloud / (f"{DAY}-v2.html" if legacy else f"{DAY}.html")
    first_names = {original.name, published.name}
    assert ok and replay["path"] == str(published)
    assert {p.name for p in boundary.cloud.glob("*.html")} == first_names

    # Loss of a fresh upload acknowledgement must not erase unchanged success.
    boundary.uploaded = False
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1)
    assert read_delivery(delivery_host, home, current, monkeypatch)["path"] == str(
        published
    )
    boundary.uploaded = True
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 2)

    sdk = PlanningOpenD()
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, PREOPEN, live, tab) == 0
    plan = json.loads(capsys.readouterr().out)
    tab_record(home, "assistant", plan["display"], PREOPEN, phase="final_answer")
    old_handoff = json.loads((state / f"{DAY}.paper-handoff.json").read_bytes())
    record_test_holdings(
        home, sdk, live, monkeypatch, current, "0.025", PREOPEN + timedelta(seconds=1)
    )
    capsys.readouterr()
    reader = root / "reports" / f"{DAY}.html"
    displayed = reader.read_bytes()
    before, simulation = report_content(displayed)
    assert before == report_content(old)[0] and b"0.025 BTC" in simulation

    boundary.uploaded = False
    pending = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 2
    )
    assert pending["path"] == str(published) and pending["uploaded"] is False
    assert published.read_bytes() == displayed
    assert {p.name for p in boundary.cloud.glob("*.html")} == first_names
    assert read_delivery(delivery_host, home, current, monkeypatch)["uploaded"] is False
    ok, retry = restarted_versioned_sync(home, PREOPEN.timestamp() + 2)
    assert ok and retry["path"] == str(published) and retry["uploaded"] is False
    assert {p.name for p in boundary.cloud.glob("*.html")} == first_names

    boundary.uploaded = True
    confirmed = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 2
    )
    assert confirmed["source_sha256"] == first["source_sha256"]
    assert confirmed["sha256"] == sha256(displayed).hexdigest()
    assert read_delivery(delivery_host, home, current, monkeypatch)["path"] == str(
        published
    )
    handoff = json.loads((state / f"{DAY}.paper-handoff.json").read_bytes())
    assert handoff["token"] == old_handoff["token"] and handoff["status"] == "displayed"
    assert len(boundary.wakes) == original_wakes

    # A new report binding with identical bytes still needs a separate delivery.
    followup_planning_edition(
        root, current, following, displayed, PREOPEN + timedelta(seconds=1)
    )
    next_report = boundary.cloud / (f"{DAY}-v3.html" if legacy else f"{DAY}-v2.html")
    rerun = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 2
    )
    assert rerun["path"] == rerun["last_confirmed_path"] == str(next_report)
    assert next_report.read_bytes() == published.read_bytes() == displayed
    ok, replay = restarted_versioned_sync(home, PREOPEN.timestamp() + 2)
    assert ok and replay["path"] == str(next_report)
    assert {p.name for p in boundary.cloud.glob("*.html")} == first_names | {
        next_report.name
    }
    assert len(boundary.wakes) == original_wakes + 1

    later = PREOPEN + timedelta(seconds=2)
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, later, live, tab) == 0
    new_plan = json.loads(capsys.readouterr().out)
    assert new_plan["report_version"] == following
    tab_record(home, "assistant", new_plan["display"], later, phase="final_answer")
    record_test_holdings(home, sdk, live, monkeypatch, following, "0.05", later)
    capsys.readouterr()
    latest = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 2
    )
    assert latest["path"] == str(next_report) and latest["uploaded"]
    received = read_delivery(delivery_host, home, following, monkeypatch)
    assert received["uploaded"] and received["path"] == str(next_report)
    assert next_report.read_bytes() == reader.read_bytes()
    before, simulation = report_content(next_report.read_bytes())
    assert before == report_content(old)[0]
    assert b"0.05 BTC" in simulation and b"0.025 BTC" not in simulation
    assert published.read_bytes() == displayed
    if legacy:
        assert original.read_bytes() == old
    assert {p.name for p in boundary.cloud.glob("*.html")} == first_names | {
        next_report.name
    }
    assert len(boundary.wakes) == original_wakes + 1
    refreshed = next_report.read_bytes()
    third_revision = "v05" if legacy else "v04"
    candidate, _ = versioned_edition(root, revision=third_revision, cutoff=later)
    later_report = boundary.cloud / (f"{DAY}-v4.html" if legacy else f"{DAY}-v3.html")
    third = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, later.timestamp())
    assert third["uploaded"] and third["path"] == str(later_report)
    assert later_report.read_bytes() == reader.read_bytes()
    assert (
        root / "reports/_evidence" / DAY / third_revision / "reader-original.html"
    ).read_bytes() == candidate
    later_before, later_sim = report_content(later_report.read_bytes())
    assert later_before == report_content(candidate)[0]
    assert b"0.05 BTC" in later_sim
    assert next_report.read_bytes() == refreshed and published.read_bytes() == displayed
    assert {p.name for p in boundary.cloud.iterdir()} == first_names | {
        next_report.name, later_report.name,
    }
    assert len(boundary.wakes) == original_wakes + 2
    assert sdk.writes == [] and plan["execution"] == "awaiting_scheduled_tab_approval"



def test_legacy_display_refresh_updates_latest_trusted_delivery_only(
    tmp_path, monkeypatch, capsys, delivery_host
):
    home = tmp_path.resolve()
    root, live, boundary = versioned_setup(home, delivery_host, monkeypatch)
    current = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp()
    )
    old_path = Path(current["path"])
    old_bytes = old_path.read_bytes()
    sdk = PlanningOpenD()
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, PREOPEN, live, tab) == 0
    plan = json.loads(capsys.readouterr().out)
    tab_record(home, "assistant", plan["display"], PREOPEN, phase="final_answer")
    at = PREOPEN + timedelta(seconds=1)
    record_test_holdings(home, sdk, live, monkeypatch, "v02", "0.025", at)
    capsys.readouterr()
    reader = root / "reports" / f"{DAY}.html"

    # Recreate the earlier host ledger with two uploads for the same revision.
    state = home / ".config/trend-animals/daily-state"
    ledger_path = state / f"{DAY}.deliveries.json"
    ledger = json.loads(ledger_path.read_bytes())
    latest = boundary.cloud / f"{DAY}-v2.html"
    earlier_display = reader.read_bytes()
    latest.write_bytes(earlier_display)
    latest.chmod(0o600)
    st = latest.stat()
    ledger["entries"].append(
        ledger["entries"][0] | {
            "basename": latest.name,
            "sha256": sha256(earlier_display).hexdigest(),
            "file_identity": [st.st_dev, st.st_ino],
            "confirmed_at": at.timestamp(),
        }
    )
    ledger["last_confirmed"] = latest.name
    private_input(state, ledger_path.name, ledger)
    os.utime(old_path, (at.timestamp() + 60, at.timestamp() + 60))

    at += timedelta(seconds=1)
    record_test_holdings(home, sdk, live, monkeypatch, "v02", "0.05", at)
    capsys.readouterr()
    result = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert result["uploaded"] and result["path"] == str(latest)
    expected = reader.read_bytes()
    assert latest.read_bytes() == expected
    assert b"0.05 BTC" in report_content(expected)[1]
    assert old_path.read_bytes() == old_bytes
    assert read_delivery(delivery_host, home, "v02", monkeypatch)["path"] == str(latest)
    with monkeypatch.context() as expired:
        expired.setattr("daily_sync.time.time", lambda: at.timestamp() + 301)
        historical = sys.modules["daily_sync"].sync_report(
            home, DAY, "v02", None, NATIVE_LAUNCH
        )
    assert historical["uploaded"] is False and historical["path"] == str(latest)

    # A delayed prior receipt cannot speak for the latest file's new bytes.
    private_input(state, f"{DAY}.upload.json", current)
    assert read_delivery(delivery_host, home, "v02", monkeypatch)["uploaded"] is False
    sync = sys.modules["daily_sync"]
    with pytest.raises(ValueError):
        sync.receipt_destination(home, DAY, NATIVE_LAUNCH, current)
    private_input(state, f"{DAY}.upload.json", result)

    # Same bytes with a different inode are foreign, even with a good old ledger.
    record_test_holdings(home, sdk, live, monkeypatch, "v02", "0.075", at)
    capsys.readouterr()
    foreign = boundary.cloud / "foreign"
    foreign.write_bytes(expected)
    foreign.replace(latest)
    foreign_inode = latest.stat().st_ino
    with pytest.raises(ValueError):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert latest.stat().st_ino == foreign_inode and latest.read_bytes() == expected
    assert old_path.read_bytes() == old_bytes

    # A pre-ledger receipt alone is historical, including a receipt marked uploaded.
    ledger_path.unlink()
    legacy = {
        key: value for key, value in result.items()
        if key not in ("basename", "path", "last_confirmed_path", "release")
    }
    private_input(state, f"{DAY}.upload.json", legacy)
    with pytest.raises(ValueError):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert {p.name: p.read_bytes() for p in boundary.cloud.iterdir()} == {
        old_path.name: old_bytes, latest.name: expected,
    }
    assert len(boundary.wakes) == 1 and sdk.writes == []




def test_ordinary_sync_of_existing_source_cannot_increment_version(
    tmp_path, monkeypatch, capsys, delivery_host
):
    home = tmp_path.resolve()
    root, live, boundary = versioned_setup(home, delivery_host, monkeypatch)
    original = boundary.cloud / f"{DAY}.html"
    source = root / "reports" / original.name
    original_bytes = source.read_bytes()
    original.write_bytes(original_bytes)
    foreign_inode = original.stat().st_ino
    with pytest.raises(ValueError, match="destination"):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    assert original.stat().st_ino == foreign_inode
    assert original.read_bytes() == original_bytes
    assert list(boundary.cloud.iterdir()) == [original]
    [wake] = boundary.wakes

    original.unlink()  # Test owns the synthetic file and clears the collision.
    initial = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp()
    )
    initial_inode = original.stat().st_ino
    state = home / ".config/trend-animals/daily-state"
    ledger = state / f"{DAY}.deliveries.json"
    upload = state / f"{DAY}.upload.json"
    ledger.unlink()
    legacy = {
        key: value for key, value in initial.items()
        if key not in ("basename", "path", "last_confirmed_path", "release")
    }
    private_input(state, upload.name, legacy)
    # The source revision and bytes are unchanged. No old inode can be adopted.
    assert initial["sha256"] == initial["source_sha256"]
    with pytest.raises(ValueError, match="destination"):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    ok, _ = restarted_versioned_sync(home, PREOPEN.timestamp() + 1)
    assert not ok
    assert original.read_bytes() == original_bytes
    assert original.stat().st_ino == initial_inode
    assert list(boundary.cloud.iterdir()) == [original]
    assert not ledger.exists()
    assert json.loads(upload.read_bytes())["uploaded"] is False
    sdk = PlanningOpenD()
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, PREOPEN, live, tab) == 0
    assert json.loads(capsys.readouterr().out)["report_version"] == "v02"
    assert sdk.writes == [] and boundary.wakes == [wake]

    # A distinct formal revision can advance the sequence even when the earlier
    # source is known only from the pre-ledger receipt and frozen evidence.
    prior = root / "reports/_evidence" / DAY / "v02/reader-original.html"
    prior.write_bytes(original_bytes)
    prior.chmod(0o600)
    versioned_edition(root, body=original_bytes, cutoff=PREOPEN)
    published = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 2
    )
    rerun = boundary.cloud / f"{DAY}-v2.html"
    assert published["uploaded"] and published["path"] == str(rerun)
    assert rerun.read_bytes() == original_bytes
    assert original.stat().st_ino == initial_inode
    assert {p.name for p in boundary.cloud.iterdir()} == {original.name, rerun.name}
    assert read_delivery(delivery_host, home, "v03", monkeypatch)["path"] == str(rerun)
    assert len(boundary.wakes) == 2 and sdk.writes == []


def test_interrupted_first_reservation_refuses_changed_display_without_new_path(
    tmp_path, monkeypatch, capsys, delivery_host
):
    home = tmp_path.resolve()
    data, _ = report("ABC")
    root, live, _ = daily_files(home, data)
    state = home / ".config/trend-animals/daily-state"
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)

    def stop_before_link(*args, **kwargs):
        raise OSError("interrupted before first link")

    with monkeypatch.context() as interruption:
        interruption.setattr(os, "link", stop_before_link)
        with pytest.raises(OSError, match="interrupted before first link"):
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    assert not list(boundary.cloud.iterdir())
    [wake] = boundary.wakes
    assert "v02" in wake

    # The original tab can update its local display even without a proven cloud target.
    sdk = PlanningOpenD()
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, PREOPEN, live, tab) == 0
    capsys.readouterr()
    at = PREOPEN + timedelta(seconds=1)
    record_test_holdings(home, sdk, live, monkeypatch, "v02", "0.025", at)
    capsys.readouterr()
    reader = root / "reports" / f"{DAY}.html"
    assert b"0.025 BTC" in report_content(reader.read_bytes())[1]

    with pytest.raises(ValueError, match="cannot prove current report destination"):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert not read_delivery(delivery_host, home, "v02", monkeypatch)["uploaded"]
    assert not list(boundary.cloud.iterdir())
    ledger = json.loads((state / f"{DAY}.deliveries.json").read_bytes())
    assert [entry["basename"] for entry in ledger["entries"]] == [f"{DAY}.html"]
    assert boundary.wakes == [wake] and not sdk.writes


def test_interrupted_holdings_refresh_keeps_version_and_verifies_upload(
    tmp_path, monkeypatch, capsys, delivery_host
):
    import multiprocessing

    home = tmp_path.resolve()
    root, live, boundary = versioned_setup(home, delivery_host, monkeypatch)
    at = PREOPEN + timedelta(seconds=121)
    initial = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp()
    )
    target = Path(initial["path"])
    initial_bytes = target.read_bytes()
    sdk = PlanningOpenD()
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, PREOPEN, live, tab) == 0
    plan = json.loads(capsys.readouterr().out)
    record_test_holdings(home, sdk, live, monkeypatch, "v02", "0.025", at)
    capsys.readouterr()
    reader = root / "reports" / f"{DAY}.html"
    new_bytes = reader.read_bytes()
    assert b"0.025 BTC" in report_content(new_bytes)[1]
    assert report_content(new_bytes)[0] == report_content(initial_bytes)[0]

    sync = sys.modules["daily_sync"]
    exchange = sync.exchange_files

    def crash_after_exchange(*args):
        exchange(*args)
        os._exit(23)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(sync, "exchange_files", crash_after_exchange)
        process = multiprocessing.get_context("fork").Process(
            target=delivery_host.host_sync_once,
            args=(home, DAY, NATIVE_LAUNCH, at.timestamp()),
        )
        process.start()
        try:
            process.join(15)
            assert process.exitcode == 23, "host did not reach the exchange boundary"
        finally:
            if process.is_alive():
                process.terminate()
                process.join(5)
    assert list(boundary.cloud.iterdir()) == [target]
    assert target.read_bytes() == new_bytes
    pending = read_delivery(delivery_host, home, "v02", monkeypatch)
    assert pending["uploaded"] is False and pending["path"] is None
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, at, live, tab) == 0
    assert json.loads(capsys.readouterr().out)["id"] == plan["id"]
    assert sdk.writes == []

    boundary.uploaded = False
    ok, restored = restarted_versioned_sync(home, at.timestamp())
    assert ok and not restored["uploaded"] and restored["path"] == str(target)
    assert list(boundary.cloud.iterdir()) == [target]
    assert target.read_bytes() == new_bytes
    assert read_delivery(delivery_host, home, "v02", monkeypatch)["path"] is None

    boundary.uploaded = True
    at += timedelta(seconds=1)
    confirmed = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert confirmed["uploaded"] and confirmed["path"] == str(target)
    assert confirmed["sha256"] == sha256(new_bytes).hexdigest()
    assert sync.receipt_destination(home, DAY, NATIVE_LAUNCH, confirmed) == target
    assert len(boundary.wakes) == 1
    tab_record(home, "assistant", plan["display"], at, phase="final_answer")

    record_test_holdings(home, sdk, live, monkeypatch, "v02", "0.05", at)
    capsys.readouterr()
    previous_reader = reader.read_bytes()
    assert previous_reader != new_bytes
    # Even a last-moment name replacement must leave the foreign inode intact.
    retained = home / "retained-owned.html"
    foreign = home / "foreign.html"
    foreign.write_bytes(b"concurrent reader-owned bytes")
    foreign_inode = foreign.stat().st_ino

    with monkeypatch.context() as collided:
        def replace_during_exchange(*args):
            collided.setattr(sync, "exchange_files", exchange)
            target.rename(retained)
            foreign.rename(target)
            exchange(*args)

        collided.setattr(sync, "exchange_files", replace_during_exchange)
        with pytest.raises(ValueError, match="destination changed during report"):
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert target.stat().st_ino == foreign_inode
    assert target.read_bytes() == b"concurrent reader-owned bytes"
    assert list(boundary.cloud.iterdir()) == [target]
    # Put the known host inode back to exercise the next independent race.
    retained.replace(target)

    new_edition = (
        b'<html>Later report<section id="simulation"><h2>paper</h2></section></html>'
    )

    def publish_revision_during_exchange(*args):
        exchange(*args)
        assert target.read_bytes() == previous_reader
        with pytest.raises(BlockingIOError):
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
        versioned_edition(root, body=new_edition, cutoff=at)

    with monkeypatch.context() as interleaved:
        def exchange_once(*args):
            interleaved.setattr(sync, "exchange_files", exchange)
            publish_revision_during_exchange(*args)

        interleaved.setattr(sync, "exchange_files", exchange_once)
        with pytest.raises(ValueError):
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert target.read_bytes() == new_bytes
    assert list(boundary.cloud.iterdir()) == [target]
    rerun = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    latest = boundary.cloud / f"{DAY}-v2.html"
    assert rerun["uploaded"] and rerun["path"] == str(latest)
    latest_bytes = latest.read_bytes()
    assert target.read_bytes() == new_bytes and latest_bytes == reader.read_bytes()
    assert (
        root / "reports/_evidence" / DAY / "v03/reader-original.html"
    ).read_bytes() == new_edition
    latest_before, latest_sim = report_content(latest_bytes)
    assert latest_before == report_content(new_edition)[0]
    assert b"0.05 BTC" in latest_sim

    # The source may still be verified when a shared-file actor replaces the
    # target after Foundation's positive upload observation.
    metadata = sync.metadata
    folder_probes = -1

    def change_after_upload(path):
        nonlocal folder_probes
        if path == latest:
            folder_probes = 0
        elif path == boundary.cloud and folder_probes >= 0:
            folder_probes += 1
            if folder_probes == 2:
                foreign = home / "foreign"
                foreign.write_bytes(latest_bytes)
                foreign.replace(latest)
        return metadata(path)

    with monkeypatch.context() as raced:
        raced.setattr(sync, "metadata", change_after_upload)
        raced.setattr(delivery_host, "metadata", change_after_upload)
        with pytest.raises(ValueError):
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert folder_probes >= 2
    assert {p.name: p.read_bytes() for p in boundary.cloud.iterdir()} == {
        target.name: new_bytes, latest.name: latest_bytes,
    }
    receipt_path = home / f".config/trend-animals/daily-state/{DAY}.upload.json"
    assert json.loads(receipt_path.read_bytes())["uploaded"] is False
    assert not sync.sync_report(home, DAY, "v03", None, NATIVE_LAUNCH)["uploaded"]
    assert len(boundary.wakes) == 2 and sdk.writes == []


@pytest.mark.parametrize(
    "intrusion",
    ["same-bytes", "changed-bytes", "permissions", "path", "identity", "missing"],
)
def test_versioned_report_refuses_foreign_destination(
    tmp_path,
    monkeypatch,
    delivery_host,
    intrusion,
):
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    original = boundary.cloud / f"{DAY}.html"
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    assert first["path"] == str(original)
    old = original.read_bytes()
    new, _ = versioned_edition(root, cutoff=PREOPEN)
    boundary.uploaded = False
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1)
    candidate = boundary.cloud / f"{DAY}-v2.html"
    assert candidate.read_bytes() == new
    state = home / ".config/trend-animals/daily-state"
    if intrusion in ("same-bytes", "changed-bytes"):
        replacement = boundary.cloud / "external"
        replacement.write_bytes(new if intrusion == "same-bytes" else b"external bytes")
        os.replace(replacement, candidate)
    elif intrusion == "permissions":
        candidate.chmod(0o666)
    elif intrusion == "path":
        path = state / f"{DAY}.deliveries.json"
        ledger = json.loads(path.read_bytes())
        ledger["entries"][-1]["basename"] = "../../outside.html"
        private_input(state, path.name, ledger)
    elif intrusion == "missing":
        candidate.unlink()
    else:
        path = state / f"{DAY}.share.json"
        anchor = json.loads(path.read_bytes())
        private_input(state, path.name, anchor | {"inode": -1})
    foreign = candidate.read_bytes() if candidate.exists() else None
    wakes = list(boundary.wakes)
    boundary.uploaded = True
    with pytest.raises((ValueError, PermissionError)):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 2)
    ok, _ = restarted_versioned_sync(home, PREOPEN.timestamp() + 3)
    assert ok is False
    assert original.read_bytes() == old
    assert (candidate.read_bytes() if candidate.exists() else None) == foreign
    assert boundary.wakes == wakes
    assert json.loads((state / f"{DAY}.upload.json").read_bytes())["uploaded"] is False


@pytest.mark.parametrize("point", ["before-link", "after-link", "collision"])
def test_versioned_report_recovers_interrupted_publication(
    tmp_path,
    monkeypatch,
    delivery_host,
    point,
):
    import multiprocessing

    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    original = boundary.cloud / f"{DAY}.html"
    old = original.read_bytes()
    new, _ = versioned_edition(root)
    target = boundary.cloud / f"{DAY}-v2.html"
    real_link = os.link

    def interrupt(src, dst, **kwargs):
        assert dst == target.name
        if point == "collision":
            target.write_bytes(new)  # same content still has foreign identity
            return real_link(src, dst, **kwargs)
        if point == "after-link":
            real_link(src, dst, **kwargs)
        os._exit(19)

    if point == "collision":
        with monkeypatch.context() as race:
            race.setattr(os, "link", interrupt)
            with pytest.raises(FileExistsError):
                delivery_host.host_sync_once(
                    home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1
                )
        ok, _ = restarted_versioned_sync(home, PREOPEN.timestamp() + 2)
        assert ok is False
        assert target.read_bytes() == new and original.read_bytes() == old
        return
    context = multiprocessing.get_context("fork")
    with monkeypatch.context() as crash:
        crash.setattr(os, "link", interrupt)
        process = context.Process(
            target=delivery_host.host_sync_once,
            args=(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1),
        )
        process.start()
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join(5)
            pytest.fail("publication child did not finish")
        assert process.exitcode == 19
    assert original.read_bytes() == old
    if point == "after-link":
        assert target.read_bytes() == new
    else:
        assert not target.exists()
    ok, result = restarted_versioned_sync(home, PREOPEN.timestamp() + 2)
    assert ok, result
    assert result["path"] == str(target) and result["uploaded"] is True
    assert target.read_bytes() == new and original.read_bytes() == old
    assert not list(boundary.cloud.glob(".trend-sync-*"))
    assert len(list(boundary.cloud.glob("*.html"))) == 2


@pytest.mark.parametrize(
    "invalid", ["false", "partial", "foreign", "malformed", "permissions"]
)
def test_versioned_report_does_not_adopt_untrusted_legacy_receipt(
    tmp_path,
    monkeypatch,
    delivery_host,
    invalid,
):
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    original = boundary.cloud / f"{DAY}.html"
    old = original.read_bytes()
    original_inode = original.stat().st_ino
    wakes = list(boundary.wakes)
    state = home / ".config/trend-animals/daily-state"
    (state / f"{DAY}.deliveries.json").unlink()
    for key in ("release", "basename", "path", "last_confirmed_path"):
        first.pop(key, None)
    if invalid == "false":
        first["uploaded"] = False
    elif invalid == "partial":
        first.pop("bytes_verified")
    elif invalid == "foreign":
        first["launch"] = "different-launch"
    path = private_input(state, f"{DAY}.upload.json", first)
    if invalid == "malformed":
        path.write_bytes(b"broken")
    elif invalid == "permissions":
        path.chmod(0o644)
    ok, _ = restarted_versioned_sync(home, PREOPEN.timestamp() + 1)
    assert not ok
    assert original.read_bytes() == old and original.stat().st_ino == original_inode
    assert list(boundary.cloud.iterdir()) == [original]
    assert not (state / f"{DAY}.deliveries.json").exists()
    with pytest.raises((OSError, ValueError)):
        read_delivery(delivery_host, home, "v02", monkeypatch)
    assert boundary.wakes == wakes


def test_versioned_report_serializes_delivery_reservations(
    tmp_path,
    monkeypatch,
    delivery_host,
):
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    original = boundary.cloud / f"{DAY}.html"
    old = original.read_bytes()
    new, _ = versioned_edition(root)
    real_link = os.link
    collisions = []

    def link(src, dst, **kwargs):
        with pytest.raises(BlockingIOError):
            delivery_host.host_sync_once(
                home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1
            )
        collisions.append(dst)
        return real_link(src, dst, **kwargs)

    with monkeypatch.context() as simultaneous:
        simultaneous.setattr(os, "link", link)
        result = delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1
        )
    assert collisions == [f"{DAY}-v2.html"] and result["uploaded"] is True
    assert original.read_bytes() == old and Path(result["path"]).read_bytes() == new
    assert len(list(boundary.cloud.glob("*.html"))) == 2


@pytest.mark.parametrize("original_is_display", [False, True])
def test_repeated_host_sync_keeps_unchanged_paper_display_stable(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
    original_is_display,
):
    home = tmp_path.resolve()
    root, live, boundary = versioned_setup(home, delivery_host, monkeypatch)
    reader = root / "reports" / f"{DAY}.html"
    evidence = root / "reports/_evidence" / DAY / "v02"
    if original_is_display:
        # Freeze this content before the initial upload and plan. The real
        # refresh authenticates it even when the two digests are equal.
        reader.write_text(reader.read_text().replace(
            "<p>未接入</p>",
            '\n<p class="positions-note">持仓证据待核</p>\n      ',
        ))
        info = json.loads((evidence / "report-verification.json").read_bytes())
        info["report_sha256"] = sha256(reader.read_bytes()).hexdigest()
        private_input(evidence, "report-verification.json", info)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    sdk = PlanningOpenD()
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, PREOPEN, live, tab) == 0
    plan = json.loads(capsys.readouterr().out)
    tab_record(home, "assistant", plan["display"], PREOPEN, phase="final_answer")
    clock = SimpleNamespace(at=PREOPEN + timedelta(seconds=1))

    class HostClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.at.astimezone(tz)

    monkeypatch.setattr(sys.modules["daily_paper"], "datetime", HostClock)
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, clock.at.timestamp())
    assert first["uploaded"] is True and Path(first["path"]).name == f"{DAY}.html"
    assert (
        reader.read_bytes() == (evidence / "reader-original.html").read_bytes()
    ) == original_is_display

    def monitors():
        # The real retirement monitor covers all JSON artifacts, not just HTML.
        paths = [*evidence.parent.glob("*.json"), *evidence.glob("*.json")]
        return {str(p): p.read_bytes() for p in paths}

    before = monitors()
    body = reader.read_bytes()
    manifest = evidence / "paper-display.json"
    inode = manifest.stat().st_ino, reader.stat().st_ino
    clock.at += timedelta(seconds=2)
    second = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, clock.at.timestamp()
    )
    assert second["path"] == first["path"] and second["uploaded"] is True
    assert monitors() == before
    assert (manifest.stat().st_ino, reader.stat().st_ino) == inode
    # Crossing a business deadline changes the evaluated paper status even if
    # the holdings-only reader remains identical. Do not retain its old as_of.
    clock.at = OPEN + timedelta(seconds=1)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, clock.at.timestamp())
    assert manifest.read_bytes() != before[str(manifest)]
    assert (
        datetime.fromisoformat(json.loads(manifest.read_bytes())["as_of"]) == clock.at
    )
    assert reader.read_bytes() == body
    later = manifest.read_bytes()
    # A clock rollback must evaluate the earlier state, not reuse the later one.
    clock.at = PREOPEN + timedelta(seconds=4)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, clock.at.timestamp())
    assert manifest.read_bytes() != later
    assert (
        datetime.fromisoformat(json.loads(manifest.read_bytes())["as_of"]) == clock.at
    )
    assert sdk.writes == []

    # A hash or source claim cannot make a tampered manifest reusable, including
    # the source-equals-display case above. Existing refresh repairs it normally.
    from trend_v3.paper_report import verified_display

    info = json.loads((evidence / "report-verification.json").read_bytes())
    forged = json.loads(manifest.read_bytes()) | {"source_sha256": "f" * 64}
    private_input(evidence, "paper-display.json", forged)
    with pytest.raises(ValueError, match="source binding"):
        verified_display(root, info)
    clock.at += timedelta(seconds=1)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, clock.at.timestamp())
    assert verified_display(root, info) == reader.read_bytes()
    assert json.loads(manifest.read_bytes())["source_sha256"] == info["report_sha256"]
    # Broken frozen source cannot be repaired from a display claim.
    original = evidence / "reader-original.html"
    original.write_bytes(b"tampered frozen source")
    cloud_before = {p.name: p.read_bytes() for p in boundary.cloud.glob("*.html")}
    with pytest.raises(ValueError):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, clock.at.timestamp())
    assert {
        p.name: p.read_bytes() for p in boundary.cloud.glob("*.html")
    } == cloud_before


@pytest.mark.parametrize("target", ["original", "replaced", "different-bytes"])
@pytest.mark.parametrize("attempt", ["pending", "source-failure", "identity-failure"])
def test_unbound_legacy_upload_never_authenticates_replaced_inode(
    tmp_path,
    monkeypatch,
    delivery_host,
    target,
    attempt,
):
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    state = home / ".config/trend-animals/daily-state"
    original = boundary.cloud / f"{DAY}.html"
    retained = boundary.cloud / "retained-original"
    old = original.read_bytes()
    original_stat = original.stat()
    # Exactly the prior host format: successful upload with directory identity,
    # frozen/display hashes and time, but no original target file identity.
    legacy = {
        key: value
        for key, value in first.items()
        if key not in ("basename", "path", "last_confirmed_path", "release")
    }
    (state / f"{DAY}.deliveries.json").unlink()
    if target != "original":
        original.rename(retained)
        original.write_bytes(old if target == "replaced" else b"external changed bytes")
        os.utime(original, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        assert original.stat().st_ino != original_stat.st_ino
    private_input(state, f"{DAY}.upload.json", legacy)
    sync = sys.modules["daily_sync"]
    monkeypatch.setattr(sync.time, "time", lambda: PREOPEN.timestamp())
    # Every direct reader must refuse unbound current proof, even before upgrade.
    with pytest.raises((ValueError, OSError)):
        sync.receipt_destination(home, DAY, NATIVE_LAUNCH, legacy)
    with pytest.raises((ValueError, OSError)):
        read_delivery(delivery_host, home, "v02", monkeypatch)
    info_path = root / "reports/_evidence" / DAY / "v02/report-verification.json"
    info = json.loads(info_path.read_bytes())
    handoff = state / f"{DAY}.paper-handoff.json"
    handoff.unlink(missing_ok=True)
    owner = json.loads((state / f"{DAY}.launch.json").read_bytes())
    sys.modules["daily_handoff"].check_handoff(
        home, root, owner, legacy, info, lambda: True
    )
    assert not handoff.exists()
    with pytest.raises(ValueError, match="upload receipt"):
        paper_authority.upload_receipt(
            home, {"date": DAY, "launch": NATIVE_LAUNCH}, info
        )
    boundary.uploaded = False
    if attempt == "source-failure":
        raw = info_path.read_bytes()
        info_path.write_bytes(b"broken")
        with pytest.raises(ValueError):
            delivery_host.host_sync_once(
                home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1
            )
        info_path.write_bytes(raw)
    elif attempt == "identity-failure":
        with monkeypatch.context() as denied:
            denied.setattr(
                delivery_host, "folder_identity", lambda _: {"permission": "read-only"}
            )
            with pytest.raises(ValueError):
                delivery_host.host_sync_once(
                    home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1
                )
    with pytest.raises(ValueError, match="no trusted destination"):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 2)
    before = original.read_bytes()
    before_inode = original.stat().st_ino
    assert list(boundary.cloud.glob("*.html")) == [original]
    assert not (state / f"{DAY}.deliveries.json").exists()
    assert not boundary.wakes[1:]

    # The previous receipt proves source history only. A genuinely newer
    # verified revision can now reserve -v2 without adopting the old target.
    prior = info_path.with_name("reader-original.html")
    prior.write_bytes(old)
    prior.chmod(0o600)
    newer, _ = versioned_edition(root)
    pending = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 2
    )
    assert pending["uploaded"] is False and pending["last_confirmed_path"] is None
    assert pending["path"] == str(boundary.cloud / f"{DAY}-v2.html")
    history = json.loads((state / f"{DAY}.deliveries.json").read_bytes())
    assert [row["basename"] for row in history["entries"]] == [f"{DAY}-v2.html"]
    assert read_delivery(delivery_host, home, "v03", monkeypatch)["path"] is None
    assert not boundary.wakes[1:]
    boundary.uploaded = True
    ok, success = restarted_versioned_sync(home, PREOPEN.timestamp() + 2)
    assert ok and success["uploaded"] is True and success["path"] == pending["path"]
    ok, replay = restarted_versioned_sync(home, PREOPEN.timestamp() + 2)
    assert ok and replay["path"] == success["path"]
    assert original.read_bytes() == before and original.stat().st_ino == before_inode
    assert Path(success["path"]).read_bytes() == newer
    assert len(list(boundary.cloud.glob("*.html"))) == 2
    archived = json.loads((state / f"{DAY}.legacy-upload.json").read_bytes())
    assert archived == legacy  # historical record retained, never upgraded to ownership


@pytest.mark.parametrize(
    "point", ["reserved", "created", "partial", "flushed", "published"]
)
@pytest.mark.parametrize("supersede", [False, True])
def test_host_crash_before_staging_identity_leaves_no_shared_copy(
    tmp_path,
    monkeypatch,
    delivery_host,
    point,
    supersede,
):
    import multiprocessing
    import stat

    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    original = boundary.cloud / f"{DAY}.html"
    old = original.read_bytes()
    new, _ = versioned_edition(root)
    candidate_bytes = new
    state = home / ".config/trend-animals/daily-state"
    handoff = state / f"{DAY}.paper-handoff.json"
    handoff_before = handoff.read_bytes()
    context = multiprocessing.get_context("fork")
    real_open, real_fdopen, real_fsync, real_link = (
        os.open,
        os.fdopen,
        os.fsync,
        os.link,
    )

    real_replace = os.replace

    def crash():
        stage_fds = set()

        def replace(src, dst, **kwargs):
            real_replace(src, dst, **kwargs)
            if point == "reserved" and str(dst).endswith(".deliveries.json"):
                os._exit(74)

        def opening(path, flags, *args, **kwargs):
            fd = real_open(path, flags, *args, **kwargs)
            name = str(path)
            if flags & (os.O_WRONLY | os.O_RDWR) and (
                ".trend-sync-" in name or name.endswith(".stage")
            ):
                stage_fds.add(fd)
                if point == "created":
                    os._exit(74)
            return fd

        class Partial:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return self.stream.__exit__(*args)

            def __getattr__(self, name):
                return getattr(self.stream, name)

            def write(self, body):
                self.stream.write(body[: len(body) // 2])
                self.stream.flush()
                real_fsync(self.stream.fileno())
                os._exit(74)

        def fdopen(fd, *args, **kwargs):
            stream = real_fdopen(fd, *args, **kwargs)
            return Partial(stream) if fd in stage_fds and point == "partial" else stream

        def fsync(fd):
            real_fsync(fd)
            if (
                point == "flushed"
                and fd in stage_fds
                and stat.S_ISREG(os.fstat(fd).st_mode)
            ):
                os._exit(74)

        def link(*args, **kwargs):
            real_link(*args, **kwargs)
            if point == "published":
                os._exit(74)

        os.open, os.fdopen, os.fsync, os.link = opening, fdopen, fsync, link
        os.replace = replace
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1)

    for _ in range(1 if point == "published" else 2):
        process = context.Process(target=crash)
        process.start()
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join(5)
            pytest.fail("staging crash process did not finish")
        assert process.exitcode == 74
        assert original.read_bytes() == old
        files = {p.name: p.read_bytes() for p in boundary.cloud.iterdir()}
        allowed = {original.name: old}
        if point == "published":
            allowed[f"{DAY}-v2.html"] = new
        assert files == allowed
        stages = list(state.glob("*.stage"))
        assert len(stages) <= 1
        if stages and stages[0].stat().st_size:
            journal = json.loads((state / f"{DAY}.deliveries.json").read_bytes())
            assert journal["staging"]["identity"] == [
                stages[0].stat().st_dev,
                stages[0].stat().st_ino,
            ]
        assert read_delivery(delivery_host, home, "v03", monkeypatch)["path"] == str(
            original
        )
        assert handoff.read_bytes() == handoff_before
    if supersede:
        new, _ = versioned_edition(root, revision="v04", body=new + b"<!--new-->")
    ok, result = restarted_versioned_sync(home, PREOPEN.timestamp() + 2)
    assert ok, result
    assert result["uploaded"] is True and Path(result["path"]).read_bytes() == new
    expected = f"{DAY}-v3.html" if supersede else f"{DAY}-v2.html"
    assert Path(result["path"]).name == expected
    ok, retry = restarted_versioned_sync(home, PREOPEN.timestamp() + 3)
    assert ok and retry["path"] == result["path"]
    assert original.read_bytes() == old
    assert not list(boundary.cloud.glob(".trend-sync-*"))
    assert not list((home / ".config/trend-animals/daily-state").glob("*.stage"))
    expected_files = {original.name: old, expected: new}
    if supersede and point == "published":
        expected_files[f"{DAY}-v2.html"] = candidate_bytes
    assert {p.name: p.read_bytes() for p in boundary.cloud.iterdir()} == expected_files
    assert first["path"] == str(original)


@pytest.mark.parametrize(
    "intrusion", ["private-file", "private-symlink", "unbound", "final"]
)
def test_private_staging_rejects_foreign_files_without_sweeping(
    tmp_path,
    monkeypatch,
    delivery_host,
    intrusion,
):
    import multiprocessing

    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    original = boundary.cloud / f"{DAY}.html"
    old = original.read_bytes()
    new, _ = versioned_edition(root)
    stage = home / f".config/trend-animals/daily-state/{DAY}.stage"
    final = boundary.cloud / f"{DAY}-v2.html"
    foreign = home / "foreign"
    foreign.write_bytes(new)
    if intrusion == "unbound":
        stage.write_bytes(new)
    else:

        def crash(*args, **kwargs):
            os._exit(74)

        with monkeypatch.context() as fault:
            fault.setattr(os, "link", crash)
            proc = multiprocessing.get_context("fork").Process(
                target=delivery_host.host_sync_once,
                args=(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1),
            )
            proc.start()
            proc.join(15)
            if proc.is_alive():
                proc.terminate()
                proc.join(5)
                pytest.fail("staging crash did not finish")
            assert proc.exitcode == 74
        if intrusion == "private-file":
            stage.rename(stage.with_suffix(".retained"))
            os.replace(foreign, stage)
        elif intrusion == "private-symlink":
            stage.rename(stage.with_suffix(".retained"))
            stage.symlink_to(foreign)
        else:
            final.write_bytes(new)
    before = stage.lstat()
    ok, _ = restarted_versioned_sync(home, PREOPEN.timestamp() + 2)
    assert ok is False
    if intrusion != "final":
        assert stage.lstat().st_ino == before.st_ino and stage.read_bytes() == new
    else:
        assert final.read_bytes() == new
    assert original.read_bytes() == old
    assert not list(boundary.cloud.glob(".trend-sync-*"))


def test_private_staging_refuses_cross_volume_without_copy_fallback(
    tmp_path,
    monkeypatch,
    delivery_host,
):
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    original = boundary.cloud / f"{DAY}.html"
    old = original.read_bytes()
    versioned_edition(root)
    state = home / ".config/trend-animals/daily-state"
    state_inode = state.stat().st_ino
    real_stat = os.fstat

    def other_volume(fd):
        result = real_stat(fd)
        if result.st_ino == state_inode:
            fields = list(result)
            fields[2] += 1  # st_dev is the filesystem boundary, not a copied file.
            return os.stat_result(fields)
        return result

    with monkeypatch.context() as volume:
        volume.setattr(os, "fstat", other_volume)
        with pytest.raises(ValueError, match="target volume"):
            delivery_host.host_sync_once(
                home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp() + 1
            )
    assert {p.name: p.read_bytes() for p in boundary.cloud.iterdir()} == {
        original.name: old
    }
    assert not list(state.glob("*.stage"))


def previous_close_bridge(home, specifications=None):
    """Real retained evening observation, target calendar and original launch."""
    root, live, _, revision, selection = frozen_bridge(
        home, specifications or [("600001.SH", "CN", "qualified")],
    )
    observed = datetime.fromisoformat(f"{DATA_DAY}T16:25:00+08:00")
    cutoff = observed + timedelta(minutes=5)
    native = revision / "bridge-fixture-native.json"
    document = json.loads(native.read_bytes())
    document.update(report_date=DAY, observed_at=observed.isoformat())
    for row in document["data"]:
        row.update(observed_at=observed.isoformat(), indicator="green",
                   updated_at=f"{DATA_DAY}T16:20:00+08:00")
    private_input(revision, native.name, document)
    for row in selection["daily_bridge"]["observations"]:
        row["sources"][0]["sha256"] = sha256(native.read_bytes()).hexdigest()
    projection = json.loads((revision / "reader-projection.json").read_bytes())
    projection["cutoff"] = cutoff.isoformat()
    # Parent and child were both read after the platform's actual close update.
    projection["collection"]["parent_board"] = {
        "state": "verified", "observed_at": observed.isoformat(),
        "data_date": DATA_DAY, "source": "offline native parent board",
        "version": "v1", "groups": [{
            "name": projection["long"][0]["name"], "market": "CN",
            "row_date": DATA_DAY, "strength": 87, "indicator": "green",
        }],
    }
    digest = sha256(private_input(
        revision, "reader-projection.json", projection,
    ).read_bytes()).hexdigest()
    binding = {"cutoff": cutoff.isoformat(), "projection_sha256": digest}
    selection.update(binding)
    selection["daily_bridge"].update(binding)
    info = json.loads((revision / "report-verification.json").read_bytes())
    private_input(revision, "report-verification.json", info | binding)
    update_selection(revision, selection)
    state = home / ".config/trend-animals/daily-state"
    owner = json.loads((state / f"{DAY}.launch.json").read_bytes())
    owner["created_ms"] = int(datetime.fromisoformat(
        f"{DATA_DAY}T16:00:00+08:00"
    ).timestamp() * 1000)
    private_input(state, f"{DAY}.launch.json", owner)
    live["created_ms"] = owner["created_ms"]
    return root, live, cutoff + timedelta(minutes=5), revision, selection


def test_previous_close_a_share_plans_for_next_report_and_submits_once(
    tmp_path, monkeypatch, capsys,
):
    root, live, evening, _, _ = previous_close_bridge(tmp_path)

    class LostAck(BridgeOpenD):
        def place_order(self, **params):
            super().place_order(**params)
            return -1, "lost synthetic acknowledgement"

    sdk = LostAck()
    assert run_daily_plan(
        tmp_path, sdk, evening, live, monkeypatch,
        command=("--report-date", DAY, "plan"),
    ) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [(line["code"], line["quantity"]) for line in plan["lines"]] == [
        ("SH.600001", 100),
    ]
    assert plan["execution"] == "awaiting_scheduled_tab_approval"
    assert sdk.writes == []
    clock = SimpleNamespace(at=evening + timedelta(seconds=1))
    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)
    monkeypatch.setattr(paper_cli, "sleep_open", lambda seconds: setattr(
        clock, "at", clock.at + timedelta(seconds=seconds),
    ))

    def invoke(*args):
        return paper_cli.main([
            "--session", NATIVE_SESSION, "--report-date", DAY, *args,
        ])

    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    for command in ("approve", "cycle"):
        with pytest.raises(SystemExit, match="2"):
            invoke(command, plan["id"])
        error = capsys.readouterr().err
        assert "original scheduled report date is unavailable" in error
    assert sdk.writes == []
    clock.at = datetime.fromisoformat(f"{DAY}T09:30:00+08:00")
    assert invoke("cycle", plan["id"]) == 2
    capsys.readouterr()
    assert sdk.writes == []  # Last evening's reply cannot carry across midnight.
    clock.at += timedelta(seconds=1)
    sdk.snapshot_time = f"{DAY} 09:30:00"
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    with single_order_idle_clock(monkeypatch, root, clock, sdk, plan):
        assert invoke("cycle", plan["id"]) == 0
    capsys.readouterr()
    assert len(sdk.writes) == 1
    [placed] = sdk.writes
    assert (placed["code"], placed["qty"], placed["trd_env"]) == (
        "SH.600001", 100, "SIMULATE",
    )
    # Every CLI invocation reconstructs the service from its durable database.
    for command in ("cycle", "reconcile", "cycle"):
        assert invoke(command, plan["id"]) == 0
        capsys.readouterr()
    assert sdk.writes == [placed]  # UNKNOWN is not permission to replay.


@pytest.mark.parametrize(("code", "market", "before_open", "market_open"), [
    ("600001.SH", "CN", "09:00+08:00", "09:30+08:00"),
    ("ABC", "US", "10:00+08:00", "09:30-05:00"),
])
@pytest.mark.parametrize(("gap", "reason"), [
    ("stale-parent", "parent_market_data_unverified"),
    ("missing-calendar", "market_calendar_unverified"),
    ("intraday-update", "platform_close_unverified"),
])
def test_preopen_bridge_gaps_apply_through_each_market_open(
    tmp_path, code, market, before_open, market_open, gap, reason,
):
    from trend_v3.paper_facts import previous_close_gap

    cutoff = datetime.fromisoformat(f"{DAY}T{before_open}")
    root, _, _, revision, selection = frozen_bridge(
        tmp_path, [(code, market, "qualified")], cutoff_at=cutoff,
    )
    projection = json.loads((revision / "reader-projection.json").read_bytes())
    [row] = selection["daily_bridge"]["observations"]
    sdk = BridgeOpenD() if market == "CN" else PlanningOpenD()
    broker = FutuPaperBroker(paper_settings(), sdk=sdk)
    evidence = root / "reports/_evidence"
    assert previous_close_gap(projection, row, evidence, broker=broker) is None
    if gap == "stale-parent":
        projection["collection"]["parent_board"]["groups"][0]["row_date"] = "2026-11-20"
    elif gap == "missing-calendar":
        del projection["collection"]["target_evidence"][market]
    else:
        path = revision / "bridge-fixture-native.json"
        document = json.loads(path.read_bytes())
        document["data"][0]["updated_at"] = f"{DATA_DAY}T11:00:00+08:00"
        private_input(revision, path.name, document)
    assert previous_close_gap(projection, row, evidence, broker=broker) == reason
    projection["cutoff"] = f"{DAY}T{market_open}"
    assert previous_close_gap(projection, row, evidence, broker=broker) is None


@pytest.mark.parametrize("field", ["observed_at", "received_at"])
@pytest.mark.parametrize("stamp", ["future", "naive", None])
def test_paper_rechecks_present_timestamps_on_report_day(tmp_path, field, stamp):
    from trend_v3.paper_facts import retained_bridge

    root, _, cutoff, revision, selection = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")],
    )
    report = json.loads((revision / "reader-projection.json").read_bytes())
    verification = json.loads((revision / "report-verification.json").read_bytes())
    native = revision / "bridge-fixture-native.json"
    document = json.loads(native.read_bytes())
    stamp = {
        "future": (cutoff + timedelta(seconds=1)).isoformat(),
        "naive": cutoff.replace(tzinfo=None).isoformat(),
        None: None,
    }[stamp]
    target = document if field == "observed_at" else document.setdefault("received", {})
    target[field] = stamp
    private_input(revision, native.name, document)
    [row] = selection["daily_bridge"]["observations"]
    row["sources"][0]["sha256"] = sha256(native.read_bytes()).hexdigest()
    evidence = root / "reports/_evidence"
    assert retained_bridge(report, selection, verification, evidence)
    with pytest.raises(ValueError, match="daily observation evidence unverified"):
        retained_bridge(report, selection, verification, evidence, for_paper=True)


@pytest.mark.parametrize(("market", "underlying", "contract", "before", "opens"), [
    ("HK", "HSImain", "HK.HSI2611", "10:00+08:00", "13:00+08:00"),
    ("US", "MESmain", "US.MES2612", "09:45-05:00", "10:00-05:00"),
])
def test_futures_preopen_bridge_checks_the_verified_contract_session(
    tmp_path, market, underlying, contract, before, opens,
):
    from trend_v3.paper_facts import preflight_observations, previous_close_gap

    is_hk = market == "HK"
    currency = "HKD" if is_hk else "USD"
    sdk = NativeHKFutureOpenD()
    sdk.day_type = "AFTERNOON" if is_hk else "WHOLE"
    if not is_hk:
        sdk.lot = 1
        sdk.contract_owner = underlying
    mapping = {
        "code": contract, "root": underlying.removesuffix("main"),
        "delivery_month": "2026-11" if is_hk else "2026-12",
        "underlying": underlying, "broker_owner": sdk.contract_owner, "as_of": DAY,
    }
    revision = tmp_path / DAY / "v02"
    revision.mkdir(parents=True)
    source = private_input(revision, "future-source.json", {
        "tmId": "synthetic-future", "tickerSymbol": underlying,
        "asset": market, "asOfDate": DATA_DAY, "brokerContract": mapping,
        "tickerLabels": ["温转热"], "strength": 85,
    })
    source_path = f"{DAY}/v02/{source.name}"
    row = {
        "state": "qualified", "market": market, "direction": "long",
        "instrument_type": "future", "identity": "synthetic-future",
        "code": underlying, "target_day": DATA_DAY, "currency": currency,
        "projection_path": "/long/0/direct/0",
        "sources": [{
            "path": source_path, "sha256": sha256(source.read_bytes()).hexdigest(),
        }],
        "facts": {
            "brokerContract": {
                "value": mapping, "source": f"{source_path}#$#brokerContract",
            },
            "labels": {"value": ["温转热"], "source": f"{source_path}#$#tickerLabels"},
        },
    }

    class ContractBroker:
        def planning_quote(self, method, **params):
            _, rows = getattr(sdk, method)(**params)
            if method == "get_future_info" and not is_hk:
                rows[0].update(
                    size="5", price_currency="USD", time_zone="America/New_York",
                    trade_time="10:00-16:00", last_trade_time=sdk.last_trade_time,
                )
            return rows

        def planning_account(self, market, product, currency, code, multiplier):
            return "synthetic-account"

    broker = ContractBroker()
    report = {"date": DAY, "cutoff": f"{DAY}T{before}"}
    routes = preflight_observations(
        [row], report, {"revision": "v02", "cutoff": report["cutoff"]},
        tmp_path, broker,
        datetime.fromisoformat(report["cutoff"]), allow_late=True,
    )
    active = routes[row["projection_path"]]
    assert active["reason"] == "market_calendar_unverified"
    assert "route" not in active and "session" not in active
    assert previous_close_gap(report, row, tmp_path) == "market_calendar_unverified"

    report["cutoff"] = f"{DAY}T{opens}"
    routes = preflight_observations(
        [row], report, {"revision": "v02", "cutoff": report["cutoff"]},
        tmp_path, broker,
        datetime.fromisoformat(report["cutoff"]), allow_late=True,
    )
    active = routes[row["projection_path"]]
    assert active["route"]["value"]["code"] == contract
    assert active["session"]["opens_at"] == datetime.fromisoformat(
        report["cutoff"],
    ).isoformat()
    assert "reason" not in active
    assert sdk.writes == []


class BridgeRouteBroker(PlanningOpenD):
    """Broker boundary for retained ETF and dated futures route evidence."""

    def __init__(self, market, *, future_close="16:00", prior_kind="WHOLE"):
        super().__init__(market=market)
        self.future_close = future_close
        self.prior_kind = prior_kind

    def planning_quote(self, method, **params):
        if method == "get_future_info":
            return [{
                "code": "US.MES2612", "owner": "MESmain", "size": "5",
                "price_currency": "USD", "time_zone": "America/New_York",
                "trade_time": f"10:00-{self.future_close}",
                "last_trade_time": "2026-12-18 09:30:00",
            }]
        _, rows = getattr(self, method)(**params)
        if method == "get_stock_basicinfo" and params["stock_type"] == "FUTURE":
            rows[0]["main_contract"] = False
        if (
            method == "request_trading_days" and params["start"] == DATA_DAY
            and params["code"] == "US.MES2612"
        ):
            if self.prior_kind is None:
                return []
            rows[0]["trade_date_type"] = self.prior_kind
        return rows

    def planning_account(self, market, product, currency, code, multiplier):
        return "synthetic-account"


def separate_bridge_route_evidence(root, product, at, *, details=None, update_at=None):
    cutoff = at.isoformat()
    if product == "etf":
        market, code, currency, field, value = "HK", "02800", "HKD", "etfLeverage", 1
    else:
        market, code, currency, field = "US", "MESmain", "USD", "brokerContract"
        value = {
            "code": "US.MES2612", "root": "MES", "delivery_month": "2026-12",
            "underlying": code, "as_of": DAY,
        }
    revision = root / DAY / "v02"
    revision.mkdir(parents=True)
    identity = {
        "tmId": "separate-source", "tickerSymbol": code, "asset": market,
        "asOfDate": DATA_DAY,
    }
    signal = identity | {
        "observed_at": cutoff, "trendTemperatureCurr": "热",
        "tickerLabels": ["温转热"], "strength": 85,
    }
    if update_at:
        signal["updated_at"] = update_at
    signal_path = private_input(revision, "signal.json", {"data": [signal]})
    route_path = private_input(
        revision, "route.json", [identity | {field: value} | (details or {})],
    )
    signal_ref = str(signal_path.relative_to(root))
    route_ref = str(route_path.relative_to(root))
    row = {
        "state": "qualified", "market": market, "instrument_type": product,
        "direction": "long", "code": code, "currency": currency, "target_day": DATA_DAY,
        "identity": identity["tmId"], "projection_path": "/long/0/direct/0",
        "group": "Synthetic class",
        "facts": {
            "current": {
                "source": f"{signal_ref}#$.data[0]#trendTemperatureCurr", "value": "热",
            },
            "labels": {
                "source": f"{signal_ref}#$.data[0]#tickerLabels", "value": ["温转热"],
            },
            field: {"source": f"{route_ref}#$[0]#{field}", "value": value},
        },
        "sources": [
            {
                "path": str(path.relative_to(root)),
                "sha256": sha256(path.read_bytes()).hexdigest(),
            }
            for path in (signal_path, route_path)
        ],
    }
    report = {
        "date": DAY, "cutoff": cutoff, "board_version": "v1",
        "collection": {
            "targets": {market: DATA_DAY},
            "target_evidence": {market: {
                "state": "verified", "kind": "equity", "report_date": DAY,
                "basis_date": DATA_DAY, "sessions": [DATA_DAY],
                "covered_through": DATA_DAY, "source": "synthetic-calendar",
            }},
            "parent_board": {
                "state": "verified", "source": "synthetic-board", "version": "v1",
                "observed_at": cutoff,
                "groups": [{
                    "name": row["group"], "row_date": DATA_DAY, "indicator": "green",
                }],
            },
        },
    }
    return report, row


@pytest.mark.parametrize(("product", "time"), [
    ("etf", "09:00+08:00"), ("etf", "10:00+08:00"), ("future", "09:45-05:00"),
])
@pytest.mark.parametrize("scenario", ["absent", "at-cutoff", "late", "null"])
def test_paper_bridge_checks_cutoff_on_separate_route_rows(
    tmp_path, product, time, scenario,
):
    from trend_v3.paper_facts import preflight_observations

    at = datetime.fromisoformat(f"{DAY}T{time}")
    details = {} if scenario == "absent" else {"observed_at": {
        "at-cutoff": at.isoformat(), "late": (at + timedelta(minutes=25)).isoformat(),
        "null": None,
    }[scenario]}
    report, row = separate_bridge_route_evidence(tmp_path, product, at, details=details)
    broker = BridgeRouteBroker(row["market"])
    routes = preflight_observations(
        [row], report, {"revision": "v02", "cutoff": report["cutoff"]},
        tmp_path, broker, at, allow_late=True,
    )
    route = routes[row["projection_path"]]
    if scenario in {"absent", "at-cutoff"}:
        assert route["route"]["value"]["code"] == (
            "HK.02800" if product == "etf" else "US.MES2612"
        )
    else:
        assert "route" not in route and "session" not in route
        assert route["reason"] == "observation_time_unverified"
    assert broker.writes == []


@pytest.mark.parametrize(("close", "update", "prior_kind", "reason"), [
    ("17:00", "16:05", "WHOLE", "platform_close_unverified"),
    ("17:00", "17:05", "WHOLE", None),
    ("15:00", "15:05", "WHOLE", None),
    ("17:00", "17:05", None, "market_calendar_unverified"),
])
def test_bridge_futures_platform_update_uses_dated_contract_close(
    tmp_path, close, update, prior_kind, reason,
):
    from trend_v3.paper_facts import preflight_observations

    at = datetime.fromisoformat(f"{DAY}T09:45-05:00")
    report, row = separate_bridge_route_evidence(
        tmp_path, "future", at, update_at=f"{DATA_DAY}T{update}-05:00",
    )
    broker = BridgeRouteBroker("US", future_close=close, prior_kind=prior_kind)
    routes = preflight_observations(
        [row], report, {"revision": "v02", "cutoff": report["cutoff"]},
        tmp_path, broker, at, allow_late=True,
    )
    route = routes[row["projection_path"]]
    assert route.get("reason") == reason
    if reason:
        assert "route" not in route and "session" not in route
    else:
        assert route["route"]["value"]["code"] == "US.MES2612"
        assert route["session"]["opens_at"] == f"{DAY}T10:00:00-05:00"
        assert set(route["session"]) == {
            "state", "source", "market", "report_date", "session_date",
            "data_date", "opens_at", "closes_at", "timezone", "session",
        }
    assert [
        (params["code"], params["start"], params["end"])
        for method, params in broker.quote_calls if method == "calendar"
    ] == [("US.MES2612", DAY, DAY), ("US.MES2612", DATA_DAY, DATA_DAY)]
    assert broker.writes == []


@pytest.mark.parametrize("hour", ["09:00", "10:00"])
def test_paper_plans_with_array_shaped_bridge_source(
    tmp_path, monkeypatch, capsys, hour,
):
    cutoff = datetime.fromisoformat(f"{DAY}T{hour}+08:00")
    _, live, _, revision, selection = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")], cutoff_at=cutoff,
    )
    path = revision / "bridge-fixture-native.json"
    [record] = json.loads(path.read_bytes())["data"]
    if hour == "09:00":
        record["observed_at"] = cutoff.isoformat()
    private_input(revision, path.name, [record])
    [row] = selection["daily_bridge"]["observations"]
    row["sources"][0]["sha256"] = sha256(path.read_bytes()).hexdigest()
    for field in row["facts"].values():
        field["source"] = field["source"].replace("#$.data[0]#", "#$[0]#")
    update_selection(revision, selection)
    sdk = BridgeOpenD()
    assert run_daily_plan(tmp_path, sdk, cutoff, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [line["code"] for line in plan["lines"]] == ["SH.600001"]
    assert sdk.writes == []


@pytest.mark.parametrize(("holder", "clock", "bad"), [
    ("row", "observed_at", "future"),
    ("row", "observed_at", "null"),
    ("row", "received_at", "naive"),
    ("row", "received_at", "invalid"),
    ("received", "received_at", "future"),
    ("response", "observed_at", "future"),
    ("received", "observed_at", "future"),
])
def test_paper_rejects_every_late_or_invalid_source_clock(
    tmp_path, monkeypatch, capsys, holder, clock, bad,
):
    cutoff = datetime.fromisoformat(f"{DAY}T10:00+08:00")
    _, live, _, revision, selection = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")], cutoff_at=cutoff,
    )
    path = revision / "bridge-fixture-native.json"
    document = json.loads(path.read_bytes())
    [record] = document["data"]
    document["response"] = {"received_at": cutoff.isoformat()}
    document["received"] = {"received_at": cutoff.isoformat()}
    bad_value = {
        "future": f"{DAY}T10:25+08:00", "null": None,
        "naive": f"{DAY}T10:00", "invalid": "unknown",
    }[bad]
    target = record if holder == "row" else document[holder]
    target[clock] = bad_value
    private_input(revision, path.name, document)
    [row] = selection["daily_bridge"]["observations"]
    row["sources"][0]["sha256"] = sha256(path.read_bytes()).hexdigest()
    update_selection(revision, selection)
    sdk = BridgeOpenD()
    with pytest.raises(SystemExit, match="2"):
        run_daily_plan(tmp_path, sdk, cutoff, live, monkeypatch)
    assert "daily observation evidence unverified" in capsys.readouterr().err
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


def test_preopen_bridge_checks_all_clocks_against_the_observation_window(
    tmp_path, monkeypatch, capsys,
):
    cutoff = datetime.fromisoformat(f"{DAY}T09:00+08:00")
    _, live, _, revision, selection = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")], cutoff_at=cutoff,
    )
    path = revision / "bridge-fixture-native.json"
    document = json.loads(path.read_bytes())
    document["response"] = {"observed_at": cutoff.isoformat()}
    document["received"] = {"received_at": f"{DATA_DAY}T15:59+08:00"}
    private_input(revision, path.name, document)
    [row] = selection["daily_bridge"]["observations"]
    row["sources"][0]["sha256"] = sha256(path.read_bytes()).hexdigest()
    update_selection(revision, selection)
    sdk = BridgeOpenD()
    assert run_daily_plan(tmp_path, sdk, cutoff, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["lines"] == []
    assert plan["skipped"][0]["reason"] == "observation_time_unverified"
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


def test_paper_early_cutoff_fails_closed(tmp_path):
    from trend_v3.paper_facts import retained_bridge

    root, _, _, revision, selection = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")],
        cutoff_at=datetime.fromisoformat(f"{DATA_DAY}T15:59+08:00"),
    )
    report = json.loads((revision / "reader-projection.json").read_bytes())
    verification = json.loads((revision / "report-verification.json").read_bytes())
    evidence = root / "reports/_evidence"
    assert retained_bridge(report, selection, verification, evidence)
    with pytest.raises(ValueError, match="daily observation evidence unverified"):
        retained_bridge(report, selection, verification, evidence, for_paper=True)


def test_report_day_plan_allows_original_created_after_cutoff(
    tmp_path, monkeypatch, capsys,
):
    cutoff = datetime.fromisoformat(f"{DAY}T00:02+08:00")
    _, live, _, _, _ = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")], cutoff_at=cutoff,
    )
    state = tmp_path / ".config/trend-animals/daily-state"
    path = state / f"{DAY}.launch.json"
    owner = json.loads(path.read_bytes())
    owner["created_ms"] = int((cutoff + timedelta(minutes=1)).timestamp() * 1000)
    private_input(state, path.name, owner)
    live["created_ms"] = owner["created_ms"]
    sdk = BridgeOpenD()
    assert run_daily_plan(
        tmp_path, sdk, cutoff + timedelta(minutes=3), live, monkeypatch,
        command=("--report-date", DAY, "plan"),
    ) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [line["code"] for line in plan["lines"]] == ["SH.600001"]
    assert sdk.writes == []


@pytest.mark.parametrize("gap", [
    "holiday", "old-quote", "stale-parent", "missing-calendar",
    "future-observation", "before-window-observation", "unconfirmed-update",
])
@pytest.mark.parametrize("cutoff_scope", ["evening", "midnight"])
def test_previous_close_plan_uses_verified_market_session(
    tmp_path, monkeypatch, capsys, gap, cutoff_scope,
):
    root, live, evening, revision, selection = previous_close_bridge(tmp_path, [
        ("600001.SH", "CN", "qualified"), ("600002.SH", "CN", "qualified"),
    ])
    projection = json.loads((revision / "reader-projection.json").read_bytes())
    if cutoff_scope == "midnight":
        cutoff = f"{DAY}T00:03:00+08:00"
        evening = datetime.fromisoformat(f"{DAY}T00:08:00+08:00")
        projection["cutoff"] = cutoff
        selection["cutoff"] = cutoff
        selection["daily_bridge"]["cutoff"] = cutoff
        info = json.loads((revision / "report-verification.json").read_bytes())
        private_input(revision, "report-verification.json", info | {"cutoff": cutoff})
    group = projection["long"][0]
    good = deepcopy(group)
    good["name"] = "Independent verified class"
    good["direct"] = [group["direct"].pop()]
    projection["long"].append(good)
    rows = selection["daily_bridge"]["observations"]
    rows[1].update(projection_path="/long/1/direct/0", group=good["name"])
    parent = projection["collection"]["parent_board"]
    parent["groups"].append(parent["groups"][0] | {"name": good["name"]})
    native = revision / "bridge-fixture-native.json"
    document = json.loads(native.read_bytes())
    expected_day = "2026-11-20" if gap == "holiday" else DATA_DAY
    collection = projection["collection"]
    collection["targets"]["CN"] = expected_day
    calendar = collection["target_evidence"]["CN"]
    calendar["sessions"] = [expected_day]
    for group_row in parent["groups"]:
        group_row["row_date"] = expected_day
    for asset, row, raw in zip(
        [group["direct"][0], good["direct"][0]], rows, document["data"], strict=True,
    ):
        asset["data_date"] = expected_day
        row.update(target_day=expected_day, actual_day=expected_day)
        raw["asOfDate"] = expected_day
    if gap == "old-quote":
        # A stale row falsely marked qualified is an inconsistent artifact.
        rows[0].update(target_day="2026-11-20", actual_day="2026-11-20")
        group["direct"][0]["data_date"] = "2026-11-20"
        document["data"][0]["asOfDate"] = "2026-11-20"
    elif gap == "stale-parent":
        parent["groups"][0]["row_date"] = "2026-11-20"
    elif gap == "missing-calendar":
        del collection["target_evidence"]["CN"]
    elif gap == "future-observation":
        document["data"][0]["observed_at"] = (evening + timedelta(days=1)).isoformat()
    elif gap == "before-window-observation":
        document["data"][0]["observed_at"] = f"{DATA_DAY}T15:59+08:00"
    elif gap == "unconfirmed-update":
        # The normal publisher keeps an unverified update as an unknown row.
        rows[0].update(
            state="unknown", report_action="none", missing_fields=["current"],
        )
        document["data"][0]["state"] = "unverified"
    private_input(revision, native.name, document)
    for row in rows:
        row["sources"][0]["sha256"] = sha256(native.read_bytes()).hexdigest()
    digest = sha256(private_input(
        revision, "reader-projection.json", projection,
    ).read_bytes()).hexdigest()
    selection["projection_sha256"] = digest
    selection["daily_bridge"]["projection_sha256"] = digest
    info = json.loads((revision / "report-verification.json").read_bytes())
    private_input(
        revision, "report-verification.json", info | {"projection_sha256": digest},
    )
    update_selection(revision, selection)
    sdk = BridgeOpenD()
    if gap == "holiday":
        # The exchange is closed on Monday 23; Friday 20 is its last quote.
        sdk.snapshot_time = f"{expected_day} 16:00:00"
    if gap in {"old-quote", "future-observation"}:
        with pytest.raises(SystemExit, match="2"):
            run_daily_plan(tmp_path, sdk, evening, live, monkeypatch,
                           command=("--report-date", DAY, "plan"))
        assert "daily observation evidence unverified" in capsys.readouterr().err
        assert sdk.calls == sdk.quote_calls == sdk.writes == []
        return
    assert run_daily_plan(
        tmp_path, sdk, evening, live, monkeypatch,
        command=("--report-date", DAY, "plan"),
    ) == 0
    plan = json.loads(capsys.readouterr().out)
    expected = (["SH.600001", "SH.600002"] if gap == "holiday"
                else [] if gap == "missing-calendar" else ["SH.600002"])
    assert [line["code"] for line in plan["lines"]] == expected
    reasons = {
        "missing-calendar": "市场适用交易日日历待核",
        "stale-parent": "父类行情日期或观察证据待核",
        "before-window-observation": "标的实际观察时间待核或晚于截至",
    }
    if gap in reasons:
        assert reasons[gap] in plan["display"]
    assert sdk.writes == []


@pytest.mark.parametrize(("cutoff", "at", "expected"), [
    (None, "00:00", "execution"),
    ("", "00:00", None),
    (f"{DAY}T00:00", "00:00", None),
    (f"{DAY}T00:05+08:00", "00:00", None),
    (f"{DAY}T00:05+08:00", "00:05", "execution"),
    (f"{DATA_DAY}T16:00+00:00", "00:00", "execution"),
])
def test_report_day_edition_handoff_uses_taipei_midnight(
    tmp_path, delivery_host, cutoff, at, expected,
):
    verification = {} if cutoff is None else {"cutoff": cutoff}
    at = datetime.fromisoformat(f"{DAY}T{at}+08:00")
    created = datetime.fromisoformat(f"{DATA_DAY}T16:00+08:00")
    assert delivery_host.handoff_phase(
        tmp_path, tmp_path,
        {"day": DAY, "created_ms": int(created.timestamp() * 1000)}, verification, at,
    ) == expected


@pytest.mark.parametrize(("notice_retained", "execution_at"), [
    (True, "00:00"), (False, "00:05"),
])
def test_evening_delivery_hands_off_planning_only(
    tmp_path, monkeypatch, capsys, delivery_host, notice_retained, execution_at,
):
    home = tmp_path.resolve()
    root, live, evening, _, _ = previous_close_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, evening.timestamp())
    assert first["uploaded"] is True
    assert len(boundary.wakes) == 1
    assert "planning-only" in boundary.wakes[0]
    assert "scheduled-danger" not in boundary.wakes[0]
    state = home / ".config/trend-animals/daily-state"
    notice_path = state / f"{DAY}.paper-handoff.json"
    notice = json.loads(notice_path.read_bytes())
    assert notice["phase"] == "planning"
    # No visible display yet: a later rescan must not replay a sent/unknown notice.
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH,
                                 (evening + timedelta(minutes=3)).timestamp())
    assert len(boundary.wakes) == 1
    sdk = BridgeOpenD()
    assert run_daily_plan(
        home, sdk, evening + timedelta(minutes=3), live, monkeypatch,
        command=("--report-date", DAY, "plan", "--handoff", notice["token"]),
    ) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [line["code"] for line in plan["lines"]] == ["SH.600001"]
    tab_record(
        home, "assistant", plan["display"], evening + timedelta(minutes=3, seconds=1),
        phase="final_answer",
    )
    live["status"]["state"] = "done"
    last_evening = datetime.fromisoformat(f"{DATA_DAY}T23:55:00+08:00")
    for at in (evening + timedelta(minutes=6), last_evening):
        assert delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, at.timestamp(),
        )["uploaded"]
    assert len(boundary.wakes) == 1 and sdk.writes == []
    assert json.loads(notice_path.read_bytes())["status"] == "displayed"
    with pytest.raises(SystemExit, match="2"):
        run_daily_plan(home, sdk, last_evening, live, monkeypatch, command=(
            "--report-date", DAY, "scheduled-danger", "--handoff", notice["token"],
        ))
    assert "original scheduled report date is unavailable" in capsys.readouterr().err
    assert sdk.writes == []

    # A fresh T-day upload leaves the planning receipt insufficient on its own.
    t_day = datetime.fromisoformat(f"{DAY}T00:01:00+08:00")
    upload = state / f"{DAY}.upload.json"
    private_input(state, upload.name, json.loads(upload.read_bytes()) | {
        "timestamp": t_day.timestamp(),
    })
    assert json.loads(notice_path.read_bytes())["phase"] == "planning"
    with pytest.raises(SystemExit, match="2"):
        run_daily_plan(home, sdk, t_day, live, monkeypatch, command=(
            "--report-date", DAY, "scheduled-danger", "--handoff", notice["token"],
        ))
    assert "matching host planning notice is unavailable" in capsys.readouterr().err
    assert sdk.writes == []

    if not notice_retained:
        notice_path.unlink()  # A saved evening plan still requires an execution notice.
    execution = datetime.fromisoformat(f"{DAY}T{execution_at}:00+08:00")
    live["status"]["state"] = "working"
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, execution.timestamp())
    assert len(boundary.wakes) == 1  # Busy original cannot be interrupted.
    pending = json.loads(notice_path.read_bytes())
    assert pending["phase"] == "execution" and pending["needs_notice"] is True
    live["status"]["state"] = "done"
    for at in (execution + timedelta(minutes=3), execution + timedelta(minutes=4)):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert len(boundary.wakes) == 2
    assert "plan --handoff " in boundary.wakes[-1]
    assert "paper_cli scheduled-danger --handoff" not in boundary.wakes[-1]
    assert sdk.writes == []
    assert json.loads(notice_path.read_bytes())["phase"] == "execution"
    assert run_daily_plan(
        home, sdk, execution + timedelta(minutes=4), live, monkeypatch,
        command=(
            "--report-date", DAY, "scheduled-danger", "--handoff", notice["token"],
        ),
    ) == 0
    assert json.loads(capsys.readouterr().out)["results"] == [] and sdk.writes == []
    assert run_daily_plan(home, sdk, execution, live, monkeypatch,
                          command=("--report-date", DAY, "plan")) == 0
    assert json.loads(capsys.readouterr().out)["id"] == plan["id"]
    genuine = json.loads(notice_path.read_bytes())
    private_input(state, notice_path.name, genuine | {"revision": "v03"})
    with pytest.raises(SystemExit, match="2"):
        run_daily_plan(
            home, sdk, execution + timedelta(minutes=6), live, monkeypatch,
            command=("--report-date", DAY, "plan", "--handoff", notice["token"]),
        )
    assert "matching host planning notice is unavailable" in capsys.readouterr().err
    private_input(state, notice_path.name, genuine)
    # A forged revision binding and a foreign visible tab grant no wake or order.
    boundary.tab = "foreign-tab"
    from trend_v3.paper_authority import handoff_identity
    info = json.loads((root / "reports/_evidence" / DAY / "v02" /
                       "report-verification.json").read_bytes())
    forged = info | {"revision": "v03"}
    assert handoff_identity(DAY, NATIVE_LAUNCH, forged)["token"] != notice["token"]
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH,
                                 (execution + timedelta(minutes=9)).timestamp())
    assert len(boundary.wakes) == 2 and sdk.writes == []


def interrupt_handoff_receipt_update(monkeypatch, path, phase):
    """Lose the settled receipt write once while leaving the journal intact."""
    handoff = sys.modules["daily_handoff"]
    write = handoff.atomic_json
    interrupted = False

    def write_receipt(destination, data):
        nonlocal interrupted
        if (
            not interrupted and destination == path
            and data.get("phase") == phase
            and data.get("request_outcome") in ("sent", "not_sent")
        ):
            interrupted = True
            raise OSError("synthetic interruption after settling the journal")
        write(destination, data)

    monkeypatch.setattr(handoff, "atomic_json", write_receipt)


@pytest.mark.parametrize("delivery", [
    "sent", "unknown", "not_sent", "receipt_lost",
    "lost_not_sent_plan", "lost_not_sent_execution", "split_not_sent", "split_sent",
])
def test_midnight_planning_card_cannot_complete_execution_handoff(
    tmp_path, monkeypatch, capsys, delivery_host, delivery,
):
    home = tmp_path.resolve()
    root, live, evening, _, _ = previous_close_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    path = state / f"{DAY}.paper-handoff.json"

    def at(minute, second=0):
        return datetime.fromisoformat(f"{DAY}T00:{minute:02d}:{second:02d}+08:00")

    def scan(when):
        assert delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, when.timestamp(),
        )["uploaded"]
        return json.loads(path.read_bytes())

    notice = scan(evening)
    assert notice["phase"] == "planning"
    [planning] = boundary.wakes
    tab_record(home, "user", planning, evening)
    authority = state / f"{DAY}.local-authority.json"
    private_input(state, authority.name, json.loads(authority.read_bytes()) | {
        "verified_at": at(0).timestamp(),
    })
    sdk = BridgeOpenD()
    assert run_daily_plan(home, sdk, at(1), live, monkeypatch, command=(
        "--report-date", DAY, "plan", "--handoff", notice["token"],
    )) == 0
    plan = json.loads(capsys.readouterr().out)
    tab_record(home, "assistant", plan["display"], at(2), phase="final_answer")
    path.unlink()

    ordinary_process = subprocess.run
    attempts = []
    rejected_command = {
        "lost_not_sent_plan": "plan",
        "lost_not_sent_execution": "plan",
    }.get(delivery)
    first_unsent = (
        rejected_command is not None or delivery in {"not_sent", "split_not_sent"}
    )
    split = delivery in {"split_not_sent", "split_sent"}
    if split:
        interrupt_handoff_receipt_update(monkeypatch, path, "execution")

    def send_boundary(argv, **kwargs):
        if "send" in argv:
            attempts.append(argv[-1])
            if first_unsent and len(attempts) == 1:
                raise FileNotFoundError("synthetic command did not start")
            if delivery == "unknown":
                ordinary_process(argv, **kwargs)
                raise subprocess.TimeoutExpired(argv, 8)
        return ordinary_process(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", send_boundary)
    request = scan(at(3))
    assert (request["phase"], request["status"]) == ("execution", "requested")
    [notice_text] = attempts
    assert "plan --handoff " in notice_text
    assert "paper_cli scheduled-danger --handoff" not in notice_text
    expected_outcome = (
        "not_sent" if first_unsent else "unknown" if delivery == "unknown" else "sent"
    )
    journal = path.with_name(f"{DAY}.paper-handoff-sends.json")
    assert json.loads(journal.read_bytes())[f"{request['token']}:execution"][
        "request_outcome"
    ] == expected_outcome
    assert request["request_outcome"] == ("unknown" if split else expected_outcome)
    if delivery == "receipt_lost":
        tab_record(home, "user", notice_text, at(3))
    if delivery == "receipt_lost" or rejected_command is not None:
        path.unlink()
    if first_unsent:
        # A card later than the first attempt cannot complete an unsent notice.
        tab_record(home, "assistant", plan["display"], at(3, 30), phase="final_answer")
    current = scan(at(4))
    assert current["status"] == "requested" and len(attempts) == 1
    assert current["request_outcome"] == expected_outcome
    assert current["requested_at"] == at(3).timestamp()
    if rejected_command is not None:
        before = list(sdk.calls), list(sdk.quote_calls)
        with pytest.raises(SystemExit, match="2"):
            run_daily_plan(
                home, sdk, at(4), live, monkeypatch,
                command=(rejected_command, "--handoff", request["token"]),
            )
        assert "matching host planning notice is unavailable" in capsys.readouterr().err
        assert (sdk.calls, sdk.quote_calls) == before and sdk.writes == []
    if delivery == "unknown":
        assert scan(at(5))["request_outcome"] == "unknown" and len(attempts) == 1
    elif first_unsent:
        assert scan(at(4, 59))["request_outcome"] == "not_sent" and len(attempts) == 1
        assert scan(at(5))["request_outcome"] == "sent" and len(attempts) == 2
        if rejected_command is not None:
            assert run_daily_plan(
                home, sdk, at(5), live, monkeypatch,
                command=("scheduled-danger", "--handoff", request["token"]),
            ) == 0
            assert json.loads(capsys.readouterr().out)["results"] == []

    tab_record(home, "assistant", plan["display"], at(5, 1), phase="final_answer")
    displayed = scan(at(5, 2))
    assert (displayed["phase"], displayed["status"]) == ("execution", "displayed")
    assert displayed["displayed_at"] == at(5, 1).isoformat()
    assert scan(at(8)) == displayed
    assert len(attempts) == (2 if first_unsent else 1)
    assert sdk.writes == []


@pytest.mark.parametrize("delivery", ["sent", "unknown", "split_not_sent"])
def test_planning_handoff_reconciles_lost_or_unsettled_receipt(
    tmp_path, monkeypatch, delivery_host, delivery,
):
    home = tmp_path.resolve()
    root, live, evening, _, _ = previous_close_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    path = state / f"{DAY}.paper-handoff.json"
    native = subprocess.run
    attempts = []
    split = delivery == "split_not_sent"
    if split:
        interrupt_handoff_receipt_update(monkeypatch, path, "planning")

    def send_boundary(argv, **kwargs):
        if "send" not in argv:
            return native(argv, **kwargs)
        attempts.append(argv[-1])
        if split and len(attempts) == 1:
            raise FileNotFoundError("synthetic command did not start")
        result = native(argv, **kwargs)
        if delivery == "unknown":
            raise subprocess.TimeoutExpired(argv, 8)
        return result

    def scan(seconds):
        at = evening + timedelta(seconds=seconds)
        assert delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, at.timestamp(),
        )["uploaded"]
        return json.loads(path.read_bytes())

    monkeypatch.setattr(subprocess, "run", send_boundary)
    requested = scan(0)
    assert requested["status"] == "requested" and requested["phase"] == "planning"
    assert "planning-only" in attempts[0]
    if split:
        assert requested["request_outcome"] == "unknown"
    else:
        path.unlink()
    recovered = scan(60)
    expected_outcome = "not_sent" if split else delivery
    assert (recovered["status"], recovered["request_outcome"]) == (
        "requested", expected_outcome,
    )
    assert recovered["requested_at"] == evening.timestamp()
    assert scan(119) == recovered and len(attempts) == 1
    if split:
        assert scan(120)["request_outcome"] == "sent"
        assert len(attempts) == 2 and len(boundary.wakes) == 1
    else:
        assert scan(240) == recovered
        assert len(attempts) == len(boundary.wakes) == 1


@pytest.mark.parametrize("phase", ["planning", "execution"])
@pytest.mark.parametrize("retry_outcome", ["sent", "unknown", "invalid-proof"])
def test_holdings_refresh_preserves_known_unsent_handoff_retry(
    tmp_path, monkeypatch, capsys, delivery_host, phase, retry_outcome,
):
    home = tmp_path.resolve()
    midnight = datetime.fromisoformat(f"{DAY}T00:00+08:00")
    if phase == "planning":
        root, live, send_at, _, _ = previous_close_bridge(home)
    else:
        root, live, send_at, _, _ = frozen_bridge(
            home, [("600001.SH", "CN", "qualified")], cutoff_at=midnight,
        )
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    path = state / f"{DAY}.paper-handoff.json"
    native = subprocess.run
    attempts = []

    def attempt_send(argv, **kwargs):
        if "send" not in argv:
            return native(argv, **kwargs)
        attempts.append(argv[-1])
        if len(attempts) == 1:
            raise FileNotFoundError("synthetic command did not start")
        result = native(argv, **kwargs)
        if retry_outcome == "unknown":
            raise subprocess.TimeoutExpired(argv, 8)
        return result

    def scan(seconds):
        at = send_at + timedelta(seconds=seconds)
        assert delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, at.timestamp(),
        )["uploaded"]
        return json.loads(path.read_bytes())

    monkeypatch.setattr(subprocess, "run", attempt_send)
    unsent = scan(0)
    assert (unsent["phase"], unsent["status"], unsent["request_outcome"]) == (
        phase, "requested", "not_sent",
    )
    assert not unsent.get("needs_notice") and boundary.wakes == []
    reserve = delivery_host.reserve_delivery

    def refreshed_delivery(*args):
        entry = reserve(*args)
        entry["holdings_refreshed"] = True
        return entry

    monkeypatch.setattr(delivery_host, "reserve_delivery", refreshed_delivery)
    if retry_outcome == "invalid-proof":
        path.with_name(f"{DAY}.paper-handoff-sends.json").unlink()
        damaged = unsent | {"message_sha256": "invalid"}
        private_input(state, path.name, damaged)
        assert scan(480) == damaged
        assert len(attempts) == 1 and boundary.wakes == []
        return
    assert scan(119) == unsent and len(attempts) == 1
    live["status"]["state"] = "working"
    assert scan(120) == unsent and len(attempts) == 1
    live["status"]["state"] = "done"
    retry = scan(121)
    assert retry["request_outcome"] == retry_outcome
    assert retry["requested_at"] == (send_at + timedelta(seconds=121)).timestamp()
    assert len(attempts) == 2 and len(boundary.wakes) == 1
    assert scan(242) == retry and len(attempts) == 2
    if retry_outcome == "sent":
        sdk = BridgeOpenD()
        assert run_daily_plan(
            home, sdk, send_at + timedelta(seconds=243), live, monkeypatch,
            command=("--report-date", DAY, "plan", "--handoff", retry["token"]),
        ) == 0
        plan = json.loads(capsys.readouterr().out)
        tab_record(
            home, "assistant", plan["display"], send_at + timedelta(seconds=244),
            phase="final_answer",
        )
        retry = scan(245)
        assert retry["status"] == "displayed" and sdk.writes == []
    assert scan(480) == retry and len(attempts) == 2 and len(boundary.wakes) == 1


@pytest.mark.parametrize("saved_plan", [False, True])
@pytest.mark.parametrize("outcome", ["sent", "unknown"])
def test_lost_execution_notice_is_recovered_on_report_day(
    tmp_path, monkeypatch, capsys, delivery_host, saved_plan, outcome,
):
    home = tmp_path.resolve()
    midnight = datetime.fromisoformat(f"{DAY}T00:00+08:00")
    root, live, _, _, _ = frozen_bridge(
        home, [("600001.SH", "CN", "qualified")], cutoff_at=midnight,
    )
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    sdk = BridgeOpenD()
    assert delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, midnight.timestamp(), manual_only=True,
    )["uploaded"]
    state = home / ".config/trend-animals/daily-state"
    upload = state / f"{DAY}.upload.json"
    early_upload = json.loads(upload.read_bytes())
    path = state / f"{DAY}.paper-handoff.json"
    journal_path = state / f"{DAY}.paper-handoff-sends.json"
    ordinary_process = subprocess.run

    def send_boundary(argv, **kwargs):
        if "send" in argv:
            intent = json.loads(path.read_bytes())
            key = f"{intent['token']}:execution"
            record = json.loads(journal_path.read_bytes())[key]
            assert journal_path.stat().st_mode & 0o077 == 0
            assert all(intent[key] == value for key, value in record.items())
            assert record["message_sha256"] == sha256(argv[-1].encode()).hexdigest()
            assert record["request_outcome"] == "unknown"
            assert "completed_at" not in record
        result = ordinary_process(argv, **kwargs)
        if outcome == "unknown" and "send" in argv:
            raise subprocess.TimeoutExpired(argv, 8)
        return result

    monkeypatch.setattr(subprocess, "run", send_boundary)
    sent_at = midnight + timedelta(minutes=3)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, sent_at.timestamp())
    [notice] = boundary.wakes
    request = json.loads(path.read_bytes())
    assert request["request_outcome"] == outcome
    assert request["message_sha256"] == sha256(notice.encode()).hexdigest()
    journal_key = f"{request['token']}:execution"
    record = json.loads(journal_path.read_bytes())[journal_key]
    assert record["request_outcome"] == outcome
    if outcome == "sent":
        assert record["completed_at"] == sent_at.timestamp()
    else:
        assert "completed_at" not in record
    path.unlink()
    if saved_plan:
        private_input(state, upload.name, early_upload)
        assert run_daily_plan(
            home, sdk, midnight + timedelta(minutes=1), live, monkeypatch,
        ) == 0
        plan = json.loads(capsys.readouterr().out)
        # Recover with a plan and card from before the host send boundary.
        tab_record(
            home, "assistant", plan["display"], midnight + timedelta(minutes=2),
            phase="final_answer",
        )
    # A relay can acknowledge later than the recorded host send boundary.
    notice_at = sent_at + timedelta(seconds=7)
    if outcome == "sent":
        tab_record(home, "user", notice, notice_at)
    recover_at = sent_at + timedelta(minutes=3)
    delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, recover_at.timestamp(),
    )
    recovered = json.loads(path.read_bytes())
    assert (recovered["status"], recovered["request_outcome"]) == ("requested", outcome)
    assert recovered["requested_at"] == sent_at.timestamp()
    assert recovered["message_sha256"] == request["message_sha256"]
    assert boundary.wakes == [notice] and sdk.writes == []
    if outcome == "unknown":
        delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, (recover_at + timedelta(seconds=1)).timestamp(),
        )
        assert json.loads(path.read_bytes()) == recovered
        assert boundary.wakes == [notice] and sdk.writes == []
    if saved_plan:
        displayed_at = sent_at + timedelta(minutes=4)
        tab_record(
            home, "assistant", plan["display"], displayed_at, phase="final_answer",
        )
        quoted = (
            f"Trend V3 host delivery {DAY} v02 {request['token']}. "
            f"Quoted: paper_cli scheduled-danger --handoff {request['token']}."
        )
        tab_record(home, "user", quoted, displayed_at + timedelta(seconds=1))
        delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, (displayed_at + timedelta(seconds=2)).timestamp(),
        )
        done = json.loads(path.read_bytes())
        assert done["status"] == "displayed"
        assert done["displayed_at"] == displayed_at.isoformat()
        assert boundary.wakes == [notice] and sdk.writes == []


@pytest.mark.parametrize(("verbatim", "proof"), [
    (False, "absent"), (True, "absent"), (True, "wrong-session"),
    (True, "invalid-digest"), (True, "completion-before-request"),
    (True, "public-file"), (True, "symlink"),
])
def test_operator_transcript_quotation_cannot_promote_execution_handoff(
    tmp_path, monkeypatch, capsys, delivery_host, verbatim, proof,
):
    home = tmp_path.resolve()
    midnight = datetime.fromisoformat(f"{DAY}T00:00+08:00")
    root, live, _, _, _ = frozen_bridge(
        home, [("600001.SH", "CN", "qualified")], cutoff_at=midnight,
    )
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    sdk = BridgeOpenD()
    path = home / ".config/trend-animals/daily-state" / f"{DAY}.paper-handoff.json"

    def scan(minutes):
        at = midnight + timedelta(minutes=minutes)
        assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, at.timestamp())[
            "uploaded"
        ]
        return json.loads(path.read_bytes())

    # Capture the real body using the synthetic host. The scenario starts with
    # an operator quoting that body and no retained host send proof.
    token = scan(0)["token"]
    [emitted] = boundary.wakes
    path.unlink()
    journal_path = path.with_name(f"{DAY}.paper-handoff-sends.json")
    if proof == "absent":
        journal_path.unlink(missing_ok=True)
    elif proof == "public-file":
        journal_path.chmod(0o644)
    elif proof == "symlink":
        journal_path.rename(journal_path.with_suffix(".original"))
        journal_path.symlink_to(journal_path.with_suffix(".original"))
    else:
        journal = json.loads(journal_path.read_bytes())
        key = f"{token}:execution"
        if proof == "wrong-session":
            journal[key]["session"] = "11111111-1111-1111-1111-111111111111"
        elif proof == "completion-before-request":
            journal[key]["completed_at"] = journal[key]["requested_at"] - 1
        else:
            journal[key]["message_sha256"] = "not a digest"
        private_input(path.parent, journal_path.name, journal)
    boundary.wakes.clear()
    assert run_daily_plan(
        home, sdk, midnight + timedelta(minutes=1), live, monkeypatch,
    ) == 0
    plan = json.loads(capsys.readouterr().out)
    message = emitted if verbatim else (
        f"Trend V3 host delivery {DAY} v02 {token}. "
        f"Run paper_cli scheduled-danger --handoff {token} in this tab."
    )
    tab_record(home, "user", message, midnight + timedelta(minutes=2))
    tab_record(
        home, "assistant", plan["display"], midnight + timedelta(minutes=3),
        phase="final_answer",
    )

    live["status"]["state"] = "working"
    assert scan(4)["status"] == "pending"
    assert boundary.wakes == []
    with pytest.raises(SystemExit, match="2"):
        run_daily_plan(
            home, sdk, midnight + timedelta(minutes=4), live, monkeypatch,
            command=("scheduled-danger", "--handoff", token),
        )
    assert "matching host planning notice is unavailable" in capsys.readouterr().err
    assert sdk.writes == []

    live["status"]["state"] = "done"
    if proof != "absent":
        # Unverified journal evidence must be cleared before a fresh request.
        assert scan(4)["status"] == "pending"
        assert boundary.wakes == []
        journal_path.unlink()
    assert scan(5)["status"] == "requested"
    assert boundary.wakes == [emitted]
    assert scan(6)["status"] == "requested"
    assert boundary.wakes == [emitted] and sdk.writes == []


@pytest.mark.parametrize("case", [
    "recorded", "missing", "early-quote", "slow-send",
    "completion-before-request", "completion-not-numeric",
])
def test_execution_display_uses_host_send_completion(
    tmp_path, monkeypatch, capsys, delivery_host, case,
):
    home = tmp_path.resolve()
    root, live, _, _, _ = previous_close_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    sdk = BridgeOpenD()
    midnight = datetime.fromisoformat(f"{DAY}T00:00+08:00")
    assert delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, midnight.timestamp(), manual_only=True,
    )["uploaded"]
    with monkeypatch.context() as tab:
        assert run_daily_plan(
            home, sdk, midnight + timedelta(minutes=1), live, tab,
        ) == 0
    plan = json.loads(capsys.readouterr().out)
    path = home / ".config/trend-animals/daily-state" / f"{DAY}.paper-handoff.json"

    clock = SimpleNamespace(at=midnight)

    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            return clock.at.astimezone(zone)

    monkeypatch.setattr(delivery_host, "datetime", Clock)
    monkeypatch.setattr(delivery_host, "time", SimpleNamespace(
        time=lambda: clock.at.timestamp(), sleep=delivery_host.time.sleep,
    ))
    native = subprocess.run

    def send_with_delay(argv, **kwargs):
        result = native(argv, **kwargs)
        if case == "slow-send" and "send" in argv:
            clock.at += timedelta(seconds=5)
        return result

    monkeypatch.setattr(subprocess, "run", send_with_delay)

    def scan(at):
        clock.at = at
        assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH)["uploaded"]
        return json.loads(path.read_bytes())

    send_at = midnight + timedelta(minutes=3)
    receipt = scan(send_at)
    assert receipt["request_outcome"] == "sent"
    assert receipt["requested_at"] == send_at.timestamp()
    completed_at = send_at + timedelta(seconds=5 if case == "slow-send" else 0)
    assert receipt["completed_at"] == completed_at.timestamp()
    [notice] = boundary.wakes
    if case.startswith("completion-"):
        receipt["completed_at"] = (
            send_at.timestamp() - 1
            if case == "completion-before-request" else "unknown"
        )
        private_input(path.parent, path.name, receipt)
        tab_record(
            home, "assistant", plan["display"], send_at + timedelta(seconds=2),
            phase="final_answer",
        )
        assert scan(send_at + timedelta(seconds=6)) == receipt
        assert boundary.wakes == [notice] and sdk.writes == []
        return
    if case == "slow-send":
        tab_record(
            home, "assistant", plan["display"], send_at + timedelta(seconds=2),
            phase="final_answer",
        )
        assert scan(completed_at)["status"] == "requested"
        card_at = send_at + timedelta(seconds=6)
        quote_at = send_at + timedelta(seconds=8)
        checked_at = send_at + timedelta(seconds=9)
    else:
        if case == "recorded":
            tab_record(home, "user", notice, send_at)
        card_at = send_at + timedelta(seconds=2)
        quote_at = send_at + timedelta(seconds=5 if case == "early-quote" else 90)
        checked_at = send_at + timedelta(seconds=121)
    tab_record(home, "assistant", plan["display"], card_at, phase="final_answer")
    tab_record(home, "user", notice, quote_at)
    displayed = scan(checked_at)
    assert displayed["status"] == "displayed"
    assert displayed["displayed_at"] == card_at.isoformat()
    assert boundary.wakes == [notice] and sdk.writes == []


@pytest.mark.parametrize("via_boot", [False, True])
def test_execution_receipt_uses_send_time_after_upload(
    tmp_path, monkeypatch, capsys, delivery_host, via_boot,
):
    home = tmp_path.resolve()
    midnight = datetime.fromisoformat(f"{DAY}T00:00+08:00")
    root, live, evening, _, _ = previous_close_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    sdk = BridgeOpenD()
    assert delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, evening.timestamp(),
    )["uploaded"]
    assert run_daily_plan(
        home, sdk, midnight + timedelta(minutes=1), live, monkeypatch,
    ) == 0
    plan = json.loads(capsys.readouterr().out)
    upload_at = midnight + timedelta(minutes=3)
    send_at = upload_at + timedelta(seconds=7)
    completed_at = send_at + timedelta(seconds=2)
    tab_record(
        home, "assistant", plan["display"], upload_at + timedelta(seconds=2),
        phase="final_answer",
    )

    clock = SimpleNamespace(at=upload_at)

    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            return clock.at.astimezone(zone)

    monkeypatch.setattr(delivery_host, "datetime", Clock)
    monkeypatch.setattr(
        delivery_host, "time", SimpleNamespace(
            time=lambda: clock.at.timestamp(), sleep=delivery_host.time.sleep,
        ),
    )
    ordinary_process = subprocess.run
    native_reads = 0

    def advance_at_final_read(argv, **kwargs):
        nonlocal native_reads
        if argv[1:] == ["get", "t1", "--json"]:
            native_reads += 1
            if native_reads == 3:
                clock.at = send_at
        result = ordinary_process(argv, **kwargs)
        if "send" in argv:
            tab_record(home, "user", argv[-1], clock.at)
            clock.at = completed_at
        return result

    monkeypatch.setattr(subprocess, "run", advance_at_final_read)
    if via_boot:
        monkeypatch.setattr(
            delivery_host, "__file__",
            str(home / ".config/trend-animals/daily_host.py"),
        )
        monkeypatch.setattr(sys, "argv", ["daily_host.py", "--boot"])
        assert delivery_host.main() == 0
        result = json.loads(capsys.readouterr().out)
    else:
        result = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH)
    assert result["timestamp"] == upload_at.timestamp() and len(boundary.wakes) == 2
    path = home / ".config/trend-animals/daily-state" / f"{DAY}.paper-handoff.json"
    receipt = json.loads(path.read_bytes())
    assert receipt["requested_at"] == send_at.timestamp()
    assert receipt["completed_at"] == completed_at.timestamp()
    journal = path.with_name(f"{DAY}.paper-handoff-sends.json")
    assert json.loads(journal.read_bytes())[f"{receipt['token']}:execution"][
        "completed_at"
    ] == completed_at.timestamp()
    clock.at = completed_at
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH)
    assert json.loads(path.read_bytes())["status"] == "requested"
    displayed_at = completed_at + timedelta(seconds=1)
    tab_record(home, "assistant", plan["display"], displayed_at, phase="final_answer")
    clock.at = displayed_at + timedelta(seconds=1)
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH)
    done = json.loads(path.read_bytes())
    assert done["status"] == "displayed"
    assert done["displayed_at"] == displayed_at.isoformat()
    assert len(boundary.wakes) == 2 and sdk.writes == []


@pytest.mark.parametrize("case", [
    "green", "late-update", "stale-parent", "native-omitted",
    "parent-null", "parent-yellow", "observation-null", "observation-yellow",
])
def test_futures_only_evening_handoff_defers_dated_broker_close(
    tmp_path, monkeypatch, delivery_host, case,
):
    from trend_v3.paper_authority import latest_report, scheduled_launch
    from trend_v3.paper_facts import (
        preflight_observations,
        previous_close_gap,
        retained_bridge,
    )

    home = tmp_path.resolve()
    cutoff = datetime.fromisoformat(f"{DATA_DAY}T23:54+08:00")
    root, live, _, revision, selection = frozen_bridge(
        home, [("MESmain", "US", "qualified")], cutoff_at=cutoff,
    )
    evidence = root / "reports/_evidence"
    state = home / ".config/trend-animals/daily-state"
    launch_file = state / f"{DAY}.launch.json"
    launch = json.loads(launch_file.read_bytes())
    created = datetime.fromisoformat(f"{DATA_DAY}T16:00+08:00")
    launch["created_ms"] = live["created_ms"] = int(created.timestamp() * 1000)
    private_input(state, launch_file.name, launch)

    # The frozen target calendar has no Monday session, so the prior close is Friday.
    prior = "2026-11-20"
    projection = json.loads((revision / "reader-projection.json").read_bytes())
    [asset] = projection["long"][0]["direct"]
    asset.update(instrument_type="future", data_date=prior)
    collection = projection["collection"]
    collection["targets"]["US"] = prior
    collection["target_evidence"]["US"]["sessions"] = [prior]
    [parent] = collection["parent_board"]["groups"]
    parent["row_date"] = DATA_DAY if case == "stale-parent" else prior
    native = revision / "bridge-fixture-native.json"
    document = json.loads(native.read_bytes())
    [record] = document["data"]
    contract = {
        "code": "US.MES2612", "root": "MES", "delivery_month": "2026-12",
        "underlying": "MESmain", "as_of": DAY,
    }
    record.update(
        asOfDate=prior, indicator="green", brokerContract=contract,
        updated_at=(
            (cutoff + timedelta(seconds=1)).isoformat() if case == "late-update"
            else f"{prior}T16:05-05:00"
        ),
    )
    if case == "native-omitted":
        # Native dated facts can omit the field. Visual reads record it explicitly.
        del parent["indicator"]
        del record["indicator"]
    elif case.endswith(("-null", "-yellow")):
        visual = parent if case.startswith("parent-") else record
        visual["indicator"] = None if case.endswith("-null") else "flashing_yellow"
    [row] = selection["daily_bridge"]["observations"]
    row.update(instrument_type="future", target_day=prior, actual_day=prior)
    row["facts"]["brokerContract"] = {
        "value": contract,
        "source": f"{DAY}/v02/{native.name}#$.data[0]#brokerContract",
    }
    row["sources"][0]["sha256"] = sha256(
        private_input(revision, native.name, document).read_bytes()
    ).hexdigest()
    save_bridge_fixture(revision, projection, selection)

    owner = scheduled_launch(home, root, DAY)
    report, selected, info = latest_report(root, DAY, RELEASE)
    [retained] = retained_bridge(report, selected, info, evidence, for_paper=True)
    assert retained["state"] == "qualified" and "held_exits" not in selected
    broker = BridgeRouteBroker("US", future_close="17:00")
    broker.snapshot_time = f"{prior} 17:05:00"
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    evening = cutoff + timedelta(minutes=1)
    midnight = datetime.fromisoformat(f"{DAY}T00:05+08:00")
    phases = [
        delivery_host.handoff_phase(home, root, owner, info, at)
        for at in (evening, midnight)
    ]
    eligible = case in {"green", "native-omitted", "parent-null", "observation-null"}
    assert phases == (["planning", "execution"] if eligible else [None, None])
    for at in (evening, midnight):
        assert delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, at.timestamp(),
        )["uploaded"]
    assert broker.calls == broker.quote_calls == broker.writes == []
    if not eligible:
        assert boundary.wakes == []
        return
    planning, execution = boundary.wakes
    assert "planning-only" in planning and "scheduled-danger" not in planning
    assert "plan --handoff " in execution
    assert "paper_cli scheduled-danger --handoff" not in execution

    assert previous_close_gap(report, retained, evidence) == "platform_close_unverified"
    routes = preflight_observations(
        [retained], report, info, evidence, broker, midnight, allow_late=True,
    )
    blocked = routes[retained["projection_path"]]
    assert blocked["reason"] == "platform_close_unverified"
    assert "route" not in blocked and "session" not in blocked
    assert [
        (params["code"], params["start"], params["end"])
        for method, params in broker.quote_calls if method == "calendar"
    ] == [("US.MES2612", DAY, DAY), ("US.MES2612", prior, prior)]
    assert broker.writes == []


def save_bridge_fixture(revision, projection, selection):
    digest = sha256(private_input(
        revision, "reader-projection.json", projection,
    ).read_bytes()).hexdigest()
    selection["projection_sha256"] = digest
    selection["daily_bridge"]["projection_sha256"] = digest
    info = json.loads((revision / "report-verification.json").read_bytes())
    private_input(revision, "report-verification.json", info | {
        "projection_sha256": digest,
    })
    update_selection(revision, selection)


@pytest.mark.parametrize("bad_first", [True, False])
@pytest.mark.parametrize("gap", ["stale-parent", "wrong-market", "conflict"])
def test_previous_close_shared_stock_preserves_each_parent_evidence(
    tmp_path, monkeypatch, capsys, bad_first, gap,
):
    root, live, evening, revision, selection = previous_close_bridge(tmp_path, [
        ("600001.SH", "CN", "qualified"), ("600001.SH", "CN", "qualified"),
    ])
    projection = json.loads((revision / "reader-projection.json").read_bytes())
    first = projection["long"][0]
    second = deepcopy(first)
    second["direct"] = [first["direct"].pop()]
    projection["long"].append(second)
    bad = 0 if bad_first else 1
    parents = projection["collection"]["parent_board"]["groups"]
    parents.append(deepcopy(parents[0]))
    for index, group in enumerate((first, second)):
        name = "Pending parent" if index == bad else "Verified parent"
        group["name"] = parents[index]["name"] = name
        selection["daily_bridge"]["observations"][index].update(
            projection_path=f"/long/{index}/direct/0", group=name,
        )
    if gap == "stale-parent":
        parents[bad]["row_date"] = "2026-11-20"
    elif gap == "wrong-market":
        parents[bad]["market"] = "US"
    else:
        selection["daily_bridge"]["observations"][bad].update(
            state="conflict", report_action="none",
        )
    save_bridge_fixture(revision, projection, selection)
    sdk = BridgeOpenD()
    assert run_daily_plan(tmp_path, sdk, evening, live, monkeypatch,
                          command=("--report-date", DAY, "plan")) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [(line["code"], line["quantity"]) for line in plan["lines"]] == [
        ("SH.600001", 100),
    ]
    assert [row["state"] for row in plan["observations"]] == (
        ["blocked", "awaiting_approval"] if bad_first
        else ["awaiting_approval", "blocked"]
    )
    assert sdk.writes == []
    clock = SimpleNamespace(at=datetime.fromisoformat(f"{DAY}T09:20:00+08:00"))
    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)
    monkeypatch.setattr(paper_cli, "sleep_open", lambda seconds: setattr(
        clock, "at", clock.at + timedelta(seconds=seconds),
    ))
    tab_record(tmp_path, "assistant", plan["display"], clock.at, phase="final_answer")
    clock.at += timedelta(seconds=1)
    tab_record(tmp_path, "user", "只确认第1项", clock.at)
    with single_order_idle_clock(monkeypatch, root, clock, sdk, plan):
        assert paper_cli.main([
            "--session", NATIVE_SESSION, "--report-date", DAY, "cycle", plan["id"],
        ]) == 0
    capsys.readouterr()
    assert len(sdk.writes) == 1


@pytest.mark.parametrize("platform_fact", ["intraday", "updating", "future-update"])
def test_previous_close_observation_does_not_certify_platform_close(
    tmp_path, monkeypatch, capsys, platform_fact,
):
    _, live, evening, revision, selection = previous_close_bridge(tmp_path, [
        ("600001.SH", "CN", "qualified"), ("600002.SH", "CN", "qualified"),
    ])
    native = revision / "bridge-fixture-native.json"
    document = json.loads(native.read_bytes())
    for row in document["data"]:
        row.update(indicator="green", updated_at=f"{DATA_DAY}T16:20:00+08:00")
    if platform_fact == "intraday":
        document["data"][0]["updated_at"] = f"{DATA_DAY}T14:30:00+08:00"
    elif platform_fact == "updating":
        document["data"][0]["indicator"] = "flashing_yellow"
    else:
        document["data"][0]["updated_at"] = (evening + timedelta(minutes=1)).isoformat()
    private_input(revision, native.name, document)
    for row in selection["daily_bridge"]["observations"]:
        row["sources"][0]["sha256"] = sha256(native.read_bytes()).hexdigest()
    update_selection(revision, selection)
    sdk = BridgeOpenD()
    assert run_daily_plan(tmp_path, sdk, evening, live, monkeypatch,
                          command=("--report-date", DAY, "plan")) == 0
    plan = json.loads(capsys.readouterr().out)
    assert [line["code"] for line in plan["lines"]] == ["SH.600002"]
    assert [row["state"] for row in plan["observations"]] == [
        "blocked", "awaiting_approval",
    ]
    assert sdk.writes == []


@pytest.mark.parametrize("delivery", ["sent", "not-sent", "unknown"])
def test_morning_handoff_recovers_known_request_without_replaying_unknown(
    tmp_path, monkeypatch, capsys, delivery_host, delivery,
):
    home = tmp_path.resolve()
    root, live, now, _, _ = cn_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    ordinary_process = subprocess.run
    attempts = []

    def send_boundary(argv, **kwargs):
        if "send" in argv:
            attempts.append(argv[-1])
            if len(attempts) == 1 and delivery == "not-sent":
                raise FileNotFoundError("synthetic executable was not started")
            if len(attempts) == 1 and delivery == "unknown":
                ordinary_process(argv, **kwargs)  # Sent, but the receipt was lost.
                raise subprocess.TimeoutExpired(argv, 8)
        return ordinary_process(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", send_boundary)
    notice_path = home / ".config/trend-animals/daily-state" / (
        f"{DAY}.paper-handoff.json"
    )
    for seconds in (0, 60, 121):
        assert delivery_host.host_sync_once(
            home, DAY, NATIVE_LAUNCH, now.timestamp() + seconds,
        )["uploaded"]
    assert len(attempts) == (1 if delivery == "unknown" else 2)
    assert len(boundary.wakes) == (2 if delivery == "sent" else 1)
    sdk = BridgeOpenD()
    if delivery == "unknown":
        assert json.loads(notice_path.read_bytes())["request_outcome"] == "unknown"
        assert sdk.writes == []
        return
    # A real final display completes the morning request; later sweeps stay silent.
    notice = json.loads(notice_path.read_bytes())
    at = now + timedelta(seconds=122)
    assert run_daily_plan(home, sdk, at, live, monkeypatch,
                          command=("plan", "--handoff", notice["token"])) == 0
    plan = json.loads(capsys.readouterr().out)
    tab_record(home, "assistant", plan["display"], at + timedelta(seconds=1),
               phase="final_answer")
    live["status"]["state"] = "done"
    delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, now.timestamp() + 244)
    assert json.loads(notice_path.read_bytes())["status"] == "displayed"
    assert len(attempts) == 2 and sdk.writes == []


def test_previous_evening_display_does_not_authorize_order(
    tmp_path, monkeypatch, capsys
):
    from trend_v3.paper_authority import latest_report

    root, live, _, revision, selection = previous_close_bridge(tmp_path)
    now = datetime.fromisoformat(f"{DAY}T09:20:00+08:00")
    cutoff = f"{DATA_DAY}T19:11:55+08:00"
    # The original is from the following morning, after this claimed freeze.
    native = revision / "bridge-fixture-native.json"
    original = json.loads(native.read_bytes()) | {"observed_at": now.isoformat()}
    private_input(revision, native.name, original)
    selection["daily_bridge"]["observations"][0]["sources"][0]["sha256"] = (
        sha256(native.read_bytes()).hexdigest()
    )
    projection_path = revision / "reader-projection.json"
    projection = json.loads(projection_path.read_bytes()) | {"cutoff": cutoff}
    source = private_input(revision, projection_path.name, projection)
    digest = sha256(source.read_bytes()).hexdigest()
    binding = {"projection_sha256": digest, "cutoff": cutoff}
    selection.update(binding)
    selection["daily_bridge"].update(binding)
    info_path = revision / "report-verification.json"
    info = json.loads(info_path.read_bytes()) | binding
    private_input(revision, info_path.name, info)
    update_selection(revision, selection)

    # It remains a valid reader revision, including its one verified signal.
    _, frozen, _ = latest_report(root, DAY, RELEASE)
    assert frozen["daily_bridge"]["observations"][0]["state"] == "qualified"
    sdk = BridgeOpenD()
    with pytest.raises(SystemExit, match="2"):
        run_daily_plan(tmp_path, sdk, now, live, monkeypatch)
    assert "daily observation evidence unverified" in capsys.readouterr().err
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


def test_evening_boot_sync_recovers_report_without_early_order_authority(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    from zoneinfo import ZoneInfo

    home = tmp_path.resolve()
    root, live, _, _, _ = previous_close_bridge(home)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    # Existing source is tomorrow's trusted report, opened this evening.
    launch_path = state / f"{DAY}.launch.json"
    owner = json.loads(launch_path.read_bytes())
    owner["created_ms"] = int(
        datetime.fromisoformat(f"{DATA_DAY}T16:00+08:00").timestamp() * 1000
    )
    private_input(state, launch_path.name, owner)
    live["created_ms"] = owner["created_ms"]
    edition = root / "reports/_evidence" / DAY / "v02"
    cutoff = f"{DATA_DAY}T19:03:00+08:00"
    projection = json.loads((edition / "reader-projection.json").read_bytes())
    projection["cutoff"] = cutoff
    digest = sha256(private_input(
        edition, "reader-projection.json", projection,
    ).read_bytes()).hexdigest()
    selected = json.loads((edition / "selection-evidence.json").read_bytes())
    selected.update(cutoff=cutoff, projection_sha256=digest)
    if "daily_bridge" in selected:
        selected["daily_bridge"].update(cutoff=cutoff, projection_sha256=digest)
    info = json.loads((edition / "report-verification.json").read_bytes())
    info.update(cutoff=cutoff, projection_sha256=digest,
                selection_sha256=sha256(private_input(
                    edition, "selection-evidence.json", selected,
                ).read_bytes()).hexdigest())
    private_input(edition, "report-verification.json", info)
    old = (root / "reports" / f"{DAY}.html").read_bytes()
    current = DATA_DAY
    (root / "reports/_evidence" / current).mkdir(mode=0o700)
    with monkeypatch.context() as today:
        today.setattr(sys.modules[__name__], "DAY", current)
        versioned_edition(root, "v02", b"<html>Today's retained report</html>")
    (root / "reports" / f"{current}.html").chmod(0o600)
    current_bytes = (root / "reports" / f"{current}.html").read_bytes()
    current_owner = dict(owner, day=current, name=f"trend507-{current}")
    private_input(state, f"{current}.launch.json", current_owner)

    clock = SimpleNamespace(at=datetime.fromisoformat(f"{DATA_DAY}T19:05+08:00"))
    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            return clock.at.astimezone(zone or ZoneInfo("Asia/Taipei"))
    monkeypatch.setattr(delivery_host, "datetime", Clock)
    monkeypatch.setattr(delivery_host.time, "time", lambda: clock.at.timestamp())
    monkeypatch.setattr(
        delivery_host, "__file__", str(home / ".config/trend-animals/daily_host.py")
    )
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
    monkeypatch.setattr(sys, "argv", ["daily_host.py", "--boot"])
    for bad in (dict(owner, launch="foreign"), dict(owner, created_ms=0)):
        private_input(state, launch_path.name, bad)
        assert delivery_host.main() == 0  # today's valid delivery still recovers
        capsys.readouterr()
        assert not (boundary.cloud / f"{DAY}.html").exists()
        assert (root / "reports" / f"{DAY}.html").read_bytes() == old
    private_input(state, launch_path.name, owner)
    assert delivery_host.main() == 0
    boot = json.loads(capsys.readouterr().out)
    assert boot["uploaded"] is True and boot["day"] == current
    assert boot["additional_deliveries"][0]["uploaded"] is True
    assert boot["additional_deliveries"][0]["day"] == DAY
    assert (boundary.cloud / f"{current}.html").read_bytes() == current_bytes
    target = boundary.cloud / f"{DAY}.html"
    assert target.read_bytes() == old
    first = target.stat().st_ino
    assert len(boundary.wakes) == 1 and "planning-only" in boundary.wakes[0]
    # Midnight recovery reuses the report and sends the independent execution notice.
    clock.at = datetime.fromisoformat(f"{DAY}T00:05+08:00")
    assert delivery_host.main() == 0
    result = json.loads(capsys.readouterr().out)
    assert target.read_bytes() == old and target.stat().st_ino == first
    assert len(boundary.wakes) == 2
    assert "plan --handoff " in boundary.wakes[-1]
    assert "paper_cli scheduled-danger --handoff" not in boundary.wakes[-1]
    notice = json.loads((state / f"{DAY}.paper-handoff.json").read_bytes())
    assert notice["phase"] == "execution"
    assert result["uploaded"] is True and result["day"] == DAY
    clock.at += timedelta(minutes=1)
    assert delivery_host.main() == 0
    capsys.readouterr()
    assert target.stat().st_ino == first and target.read_bytes() == old
    assert len(boundary.wakes) == 2
    # Pending upload retains the existing top-level return contract.
    boundary.uploaded = False
    assert delivery_host.main() == 2
    assert json.loads(capsys.readouterr().out)["uploaded"] is False
    boundary.uploaded = True
    for arguments in (
        ["--once", "--day", DAY],
        ["--boot", "--day", DAY],
        ["--boot", "--launch", NATIVE_LAUNCH],
        ["--once", "--day", DAY, "--launch", NATIVE_LAUNCH],
        ["--boot", "--once"],
    ):
        monkeypatch.setattr(sys, "argv", ["daily_host.py", *arguments])
        assert delivery_host.main() == 0
        explicit = json.loads(capsys.readouterr().out)
        assert explicit["uploaded"] is True and explicit["day"] == DAY
        assert "additional_deliveries" not in explicit
    monkeypatch.setattr(sys, "argv", ["daily_host.py", "--boot"])
    assert len(boundary.wakes) == 2
    assert "plan --handoff " in boundary.wakes[-1]
    assert "paper_cli scheduled-danger --handoff" not in boundary.wakes[-1]
    notice = json.loads((state / f"{DAY}.paper-handoff.json").read_bytes())
    assert notice["phase"] == "execution"
    # A foreign destination remains untouched on restart.
    target.unlink()
    target.write_bytes(b"foreign")
    assert delivery_host.main() == 1
    assert json.loads(capsys.readouterr().out)["status"] == "sync pending"
    assert target.read_bytes() == b"foreign"


def test_evening_publication_preserves_first_edition_and_only_adds_new_class(
    tmp_path, monkeypatch, delivery_host,
):
    """Host delivery contract; paired private test executes the real publish CLI."""
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    evening = datetime.fromisoformat(f"{DATA_DAY}T19:05+08:00").timestamp()
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, evening)
    target = Path(first["path"])
    original = target.read_bytes()
    newer, _ = versioned_edition(
        root, body=b"<html>Class A and newly ready Class B</html>"
    )
    second = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, evening + 3600)
    assert second["path"].endswith(f"{DAY}-v2.html")
    assert Path(second["path"]).read_bytes() == newer
    assert target.read_bytes() == original
    repeated = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, evening + 7200)
    assert repeated["path"] == second["path"]
    assert len(list(boundary.cloud.glob("*.html"))) == 2
    assert boundary.wakes == []


def test_cross_day_holdings_render_without_same_revision_plan_or_opend(
    tmp_path, monkeypatch, capsys,
):
    import test_manual_trade as manual_fixture
    from test_daily_report_layout import RENDERER

    from trend_v3 import paper_futu
    from trend_v3.paper_report import (
        KELLY_PRESENTATION,
        display_bytes,
        refresh_report,
        verified_display,
    )

    root, _, _, cutoff, sdk, _, _, _ = kelly_report_capture(
        tmp_path, monkeypatch, capsys, minute=45,
    )
    report_day = cutoff.date().isoformat()
    sdk.writes.clear()

    def forbid_broker(*args, **kwargs):
        raise AssertionError("read-only holdings projection must never touch OpenD")

    monkeypatch.setattr(paper_futu, "FutuPaperBroker", forbid_broker)

    # Build a new v02 revision on report_day WITHOUT running paper_cli plan.
    edition_v2 = root / "reports/_evidence" / report_day / "v02"
    edition_v2.mkdir(mode=0o700, parents=True)
    v2_cutoff = cutoff + timedelta(minutes=30)
    projection = {
        "date": report_day,
        "revision": "v02",
        "cutoff": v2_cutoff.isoformat(),
        "board_date": None,
        "board_version": "09:10",
        "collection": {},
        "short": [],
        "long": [],
    }
    proj_path = private_input(edition_v2, "reader-projection.json", projection)
    board = private_input(
        edition_v2,
        "board-acquisition.json",
        {
            "report_date": report_day,
            "mode": "fresh",
            "attempted": True,
            "group": "金融资产",
            "app": "趋势动物Pro",
            "page": "大类资产",
            "observed_at": (v2_cutoff - timedelta(minutes=2)).isoformat(),
            "coverage": "complete",
            "header_count": 2,
            "tail_seen": True,
            "head_evidence": "fixed-head",
            "tail_evidence": "fixed-tail",
            "page_timestamp": "09:10",
            "board_api_calls": 0,
            "rows": [
                {"name": "合成制造类", "strength": "87", "row_date": DAY},
                {"name": "Empty class", "strength": "10", "row_date": DAY},
            ],
        },
    )
    selection = {
        "schema": "trend-v3-paper-evidence/v1",
        "report_date": report_day,
        "revision": "v02",
        "cutoff": v2_cutoff.isoformat(),
        "source": {"commit": RELEASE},
        "projection_sha256": sha256(proj_path.read_bytes()).hexdigest(),
        "board": {
            "scope": "金融资产",
            "coverage": "complete_visual",
            "state": "partial",
            "uniform_data_date": None,
        },
        "sources": {"parent_board": board.name},
        "source_sha256": {"parent_board": sha256(board.read_bytes()).hexdigest()},
    }
    selected = private_input(edition_v2, "selection-evidence.json", selection)
    fees = private_input(edition_v2, "fees.json", {})

    # Path A: Initial formal render BEFORE report-verification.json exists.
    initial_out = tmp_path / "v02-initial.html"
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
    }
    res_initial = subprocess.run(
        [
            sys.executable, str(RENDERER), str(proj_path), str(initial_out),
            "--report-revision", "v02",
        ],
        capture_output=True, text=True, timeout=10, env=env,
    )
    assert res_initial.returncode == 0, res_initial.stderr
    initial_html = initial_out.read_text(encoding="utf-8")
    sim_initial = initial_html.split('<section id="simulation"', 1)[1].split(
        "</section>", 1,
    )[0]
    assert "未接入" not in sim_initial
    assert re.findall(r'<th scope="col">([^<]+)</th>', sim_initial) == [
        "标的", "持仓数量", "开仓均价", "持仓盈亏",
    ]
    assert "<td>309987</td><td>700 股</td>" in sim_initial
    assert "¥27.35" in sim_initial

    # Seal v02 with a raw placeholder reader to verify post-seal and refresh paths.
    placeholder_reader = (
        '<section id="simulation"><h2>模拟盘持仓情况</h2>'
        '<p class="positions-note">未接入</p></section>'
        '<section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section>'
    ).encode("utf-8")
    reader_path = root / "reports" / f"{report_day}.html"
    reader_path.write_bytes(placeholder_reader)
    reader_path.chmod(0o600)
    info_v2 = {
        "report_date": report_day,
        "revision": "v02",
        "cutoff": v2_cutoff.isoformat(),
        "source": {"commit": RELEASE},
        "status": "reader_verified",
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"), True,
        ),
        "projection_sha256": selection["projection_sha256"],
        "selection_sha256": sha256(selected.read_bytes()).hexdigest(),
        "fees_sha256": sha256(fees.read_bytes()).hexdigest(),
        "report_sha256": sha256(placeholder_reader).hexdigest(),
    }
    private_input(edition_v2, "report-verification.json", info_v2)

    # AC-5: A previously sealed historical kelly-table-v5 manifest (without
    # standalone holdings) must remain byte-for-byte verifiable.
    v5_original = edition_v2 / "reader-original.html"
    v5_original.write_bytes(placeholder_reader)
    v5_original.chmod(0o600)
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly

    source_v2 = frozen_report(root, report_day, "v02", RELEASE)
    v5_kelly = report_kelly(root, edition_v2, source_v2, v2_cutoff)
    v5_bytes = display_bytes(
        placeholder_reader, None, report_day, "v02",
        kelly=v5_kelly, presentation=KELLY_PRESENTATION,
    )
    assert b"<p class=\"positions-note\">" in v5_bytes
    v5_manifest = {
        "report_date": report_day,
        "revision": "v02",
        "source": info_v2["source"],
        "source_sha256": info_v2["report_sha256"],
        "display_sha256": sha256(v5_bytes).hexdigest(),
        "as_of": v2_cutoff.isoformat(),
        "presentation": KELLY_PRESENTATION,
        "kelly": True,
    }
    assert verified_display(root, info_v2, manifest=v5_manifest) == v5_bytes
    v5_original.unlink()

    # Path B: Post-verification render_report.py --report-revision v02.
    post_out = tmp_path / "v02-post.html"
    res_post = subprocess.run(
        [
            sys.executable, str(RENDERER), str(proj_path), str(post_out),
            "--report-revision", "v02",
        ],
        capture_output=True, text=True, timeout=10, env=env,
    )
    assert res_post.returncode == 0, res_post.stderr
    sim_post = post_out.read_text(encoding="utf-8").split(
        '<section id="simulation"', 1,
    )[1].split("</section>", 1)[0]
    assert "未接入" not in sim_post and "<td>309987</td><td>700 股</td>" in sim_post

    # Path C: Host refresh_report() without same-revision plan, then with manual trade.
    refreshed = refresh_report(
        root, report_day, RELEASE, v2_cutoff + timedelta(minutes=5),
    )
    assert refreshed is not None and refreshed["revision"] == "v02"
    refreshed_html = reader_path.read_text(encoding="utf-8")
    sim_refreshed = refreshed_html.split('<section id="simulation"', 1)[1].split(
        "</section>", 1,
    )[0]
    assert "未接入" not in sim_refreshed
    assert "<td>309987</td><td>700 股</td>" in sim_refreshed
    assert verified_display(root, info_v2) == reader_path.read_bytes()

    # Add a manual futures position and re-refresh: automatic + manual merge once.
    manual_fixture.record(
        tmp_path,
        manual_fixture.trade(trade_day=DAY, contract="EX2703", quantity=2),
        now=(v2_cutoff + timedelta(minutes=6)).isoformat(),
    )
    merged_manifest = refresh_report(
        root, report_day, RELEASE, v2_cutoff + timedelta(minutes=10),
    )
    assert merged_manifest is not None
    merged_html = reader_path.read_text(encoding="utf-8")
    sim_merged = merged_html.split('<section id="simulation"', 1)[1].split(
        "</section>", 1,
    )[0]
    assert sim_merged.count("<td>309987</td><td>700 股</td>") == 1
    assert "EX2703" in sim_merged and "2 手</td>" in sim_merged
    assert verified_display(root, info_v2) == reader_path.read_bytes()

    # Zero OpenD requests/writes and no plan created for report_day.
    assert sdk.writes == []
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with paper_entry.transaction(database) as store:
        assert store.execute(
            "SELECT 1 FROM current_plan WHERE report_day=?", (report_day,),
        ).fetchone() is None


def test_standalone_holdings_review_invariants_and_fail_closed(
    tmp_path, monkeypatch, capsys,
):
    import copy
    import importlib.util

    import test_manual_trade as manual_fixture

    from trend_v3 import paper_futu
    from trend_v3.kelly_paper_source import FrozenReport
    from trend_v3.kelly_report import report_kelly
    from trend_v3.paper_report import (
        DECOUPLED_PRESENTATION,
        prepare_report_evidence,
        refresh_report,
        stored_status,
        verified_display,
    )

    service_root = Path(__file__).resolve().parents[1]
    renderer = service_root / ".agents/skills/trend-v3-daily-report/render_report.py"
    monkeypatch.syspath_prepend(str(renderer.parent))
    spec = importlib.util.spec_from_file_location("trend_render_rev", renderer)
    render_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(render_mod)

    root, _, _, open_at, sdk, _, _, _ = kelly_report_capture(
        tmp_path, monkeypatch, capsys, minute=45,
    )
    sdk.writes.clear()
    monkeypatch.setattr(
        paper_futu,
        "FutuPaperBroker",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("OpenD must not run")),
    )
    report_day = open_at.date().isoformat()
    v2_cutoff = open_at + timedelta(minutes=30)
    edition_v2 = root / "reports/_evidence" / report_day / "v02"
    edition_v2.mkdir(mode=0o700, parents=True)
    proj_doc = {
        "date": report_day,
        "revision": "v02",
        "cutoff": v2_cutoff.isoformat(),
        "board_date": DAY,
        "board_version": f"{report_day} 08:30",
        "collection": {
            "parent_board": {
                "state": "verified",
                "complete": True,
                "source": "private/board.json",
                "data_date": DAY,
                "version": f"{report_day} 08:30",
                "row_count": 1,
                "observed_at": v2_cutoff.isoformat(),
                "groups": [{"name": "Verified board group", "strength": 62}],
            },
        },
        "short": [],
        "long": [],
    }
    proj_path = private_input(edition_v2, "reader-projection.json", proj_doc)
    private_input(
        edition_v2,
        "selection-draft.json",
        {
            "report_date": report_day,
            "revision": "v02",
            "cutoff": v2_cutoff.isoformat(),
            "source": {"commit": RELEASE},
            "sources": {},
            "source_sha256": {},
        },
    )
    fees = private_input(edition_v2, "fees.json", {})
    env = {**os.environ, "HOME": str(tmp_path), "PYTHONPATH": str(service_root / "src")}

    # P1-1 (unsealed missing selection-evidence.json): must fail closed.
    missing_sel_out = tmp_path / "missing-sel.html"
    res_missing = subprocess.run(
        [
            sys.executable, str(renderer), str(proj_path), str(missing_sel_out),
            "--report-revision", "v02",
        ],
        capture_output=True, text=True, timeout=10, env=env,
    )
    assert res_missing.returncode == 0, res_missing.stderr
    missing_html = missing_sel_out.read_text(encoding="utf-8")
    assert "309987" not in missing_html
    assert '<table class="kelly-stats">' not in missing_html

    # Prepare selection-evidence.json and verify P1-4 (publish_report bridge):
    # direct render(..., kelly=report_kelly(...)) without paper_status renders holdings.
    selection = prepare_report_evidence(root, report_day, "v02", RELEASE)
    selected = edition_v2 / "selection-evidence.json"
    frozen_sel = json.loads(selected.read_text(encoding="utf-8"))
    pre_scope = FrozenReport(
        proj_doc,
        frozen_sel,
        selection | {
            "report_date": report_day,
            "revision": "v02",
            "cutoff": v2_cutoff.isoformat(),
            "source": {"commit": RELEASE},
            "report_sha256": None,
        },
    )
    bridge_kelly = report_kelly(root, edition_v2, pre_scope, v2_cutoff)
    bridge_html = render_mod.render(
        copy.deepcopy(proj_doc),
        render_mod.TEMPLATE_PATH.read_text(encoding="utf-8"),
        report_revision="v02",
        kelly=bridge_kelly,
    )
    sim_bridge = bridge_html.split('<section id="simulation"', 1)[1].split(
        "</section>", 1,
    )[0]
    assert "<td>309987</td><td>700 股</td>" in sim_bridge
    assert "¥595.00" in sim_bridge

    # Seal v02 using the ACTUAL generated initial HTML containing 700 shares.
    reader_path = root / "reports" / f"{report_day}.html"
    reader_path.write_text(bridge_html, encoding="utf-8")
    reader_path.chmod(0o600)
    info_v2 = {
        "report_date": report_day,
        "revision": "v02",
        "cutoff": v2_cutoff.isoformat(),
        "source": {"commit": RELEASE},
        "status": "reader_verified",
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"), True,
        ),
        "projection_sha256": selection["projection_sha256"],
        "selection_sha256": sha256(selected.read_bytes()).hexdigest(),
        "fees_sha256": sha256(fees.read_bytes()).hexdigest(),
        "report_sha256": sha256(reader_path.read_bytes()).hexdigest(),
    }
    private_input(edition_v2, "report-verification.json", info_v2)

    # P1-1 (sealed tampered selection-evidence.json): ordinary CLI must fail closed.
    orig_sel_bytes = selected.read_bytes()
    selected.write_bytes(orig_sel_bytes + b"\n")
    tampered_out = tmp_path / "tampered-sealed.html"
    res_tampered = subprocess.run(
        [
            sys.executable, str(renderer), str(proj_path), str(tampered_out),
            "--report-revision", "v02",
        ],
        capture_output=True, text=True, timeout=10, env=env,
    )
    assert res_tampered.returncode == 0, res_tampered.stderr
    tampered_html = tampered_out.read_text(encoding="utf-8")
    assert "309987" not in tampered_html
    assert '<table class="kelly-stats">' not in tampered_html
    selected.write_bytes(orig_sel_bytes)

    # P2-12: Unattributed / mixed rows alongside verified 700 shares must NOT leak.
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    at_mixed = v2_cutoff + timedelta(minutes=2)
    with paper_entry.transaction(database) as store:
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            (
                "mixed-unattr",
                at_mixed.isoformat(),
                json.dumps({
                    "code": "US.MIX",
                    "market": "US",
                    "product": "stock",
                    "currency": "USD",
                    "quantity": None,
                    "average_entry": None,
                    "unrealized_pnl": None,
                    "attribution_verified": False,
                    "as_of": at_mixed.isoformat(),
                }),
            ),
        )
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            (
                "stale-unconf",
                at_mixed.isoformat(),
                json.dumps({
                    "code": "US.OLD",
                    "market": "US",
                    "product": "stock",
                    "currency": "USD",
                    "quantity": "5",
                    "average_entry": "10",
                    "unrealized_pnl": None,
                    "attribution_verified": False,
                    "as_of": at_mixed.isoformat(),
                }),
            ),
        )
    mixed_status = stored_status(
        root, report_day, at_mixed, info_v2, selection=frozen_sel,
        standalone_holdings=True,
    )
    assert mixed_status is not None
    assert [row["code"] for row in mixed_status["holdings"]["positions"]] == [
        "SZ.309987",
    ]
    assert mixed_status["holdings"]["verified_flat"] is False

    # P1-3 (negative): Lost/unconfirmed snapshot for 309987 must NOT claim flat.
    at_lost = v2_cutoff + timedelta(minutes=4)
    with paper_entry.transaction(database) as store:
        (pos_key, pos_body) = store.execute(
            "SELECT identity, body FROM position_history "
            "WHERE identity NOT IN ('mixed-unattr', 'stale-unconf') "
            "ORDER BY as_of DESC LIMIT 1",
        ).fetchone()
        base_pos = json.loads(pos_body)
        lost_pos = base_pos | {
            "unrealized_pnl": None,
            "attribution_verified": False,
            "as_of": at_lost.isoformat(),
        }
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            (pos_key, at_lost.isoformat(), json.dumps(lost_pos)),
        )
    lost_status = stored_status(
        root, report_day, at_lost, info_v2, selection=frozen_sel,
        standalone_holdings=True,
    )
    assert lost_status is not None
    assert lost_status["holdings"]["positions"] == []
    assert lost_status["holdings"]["verified_flat"] is False
    lost_manifest = refresh_report(root, report_day, RELEASE, at_lost)
    assert lost_manifest is not None
    lost_html = reader_path.read_text(encoding="utf-8")
    assert "700 股" not in lost_html and "¥595.00" not in lost_html
    assert "持仓证据待核" in lost_html
    assert "已核实的 V3 头寸已归零" not in lost_html
    assert verified_display(root, info_v2, manifest=lost_manifest) == (
        reader_path.read_bytes()
    )

    # P1-3 (positive): Verified flat clears the frozen 700 shares on refresh_report().
    at_flat = v2_cutoff + timedelta(minutes=6)
    with paper_entry.transaction(database) as store:
        store.execute(
            "DELETE FROM position_history "
            "WHERE identity IN ('mixed-unattr', 'stale-unconf')",
        )
        flat_pos = base_pos | {
            "quantity": "0",
            "unrealized_pnl": None,
            "attribution_verified": True,
            "as_of": at_flat.isoformat(),
        }
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            (pos_key, at_flat.isoformat(), json.dumps(flat_pos)),
        )
    flat_manifest = refresh_report(root, report_day, RELEASE, at_flat)
    assert flat_manifest is not None
    flat_html = reader_path.read_text(encoding="utf-8")
    sim_flat = flat_html.split('<section id="simulation"', 1)[1].split(
        "</section>", 1,
    )[0]
    assert "700 股" not in sim_flat
    assert "已核实的 V3 头寸已归零；其他市场待核" in sim_flat
    assert verified_display(root, info_v2, manifest=flat_manifest) == (
        reader_path.read_bytes()
    )

    # P2-11: Creating a same-revision plan AFTER at_flat must NOT invalidate
    # the earlier v7 manifest verified at as_of=at_flat.
    at_plan = at_flat + timedelta(minutes=2)
    with paper_entry.transaction(database) as store:
        plan_body = {
            "id": "later-plan-v02",
            "date": report_day,
            "report_version": "v02",
            "report_hash": sha256(
                (info_v2["projection_sha256"] + info_v2["selection_sha256"]).encode()
            ).hexdigest(),
            "owner": "owner",
            "session": "sess-v02",
            "lines": [],
            "skipped": [],
        }
        plan_body["content_hash"] = paper_entry.fingerprint(
            {key: value for key, value in plan_body.items() if key != "id"}
        )
        store.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            ("later-plan-v02", report_day, json.dumps(plan_body), at_plan.isoformat()),
        )
        store.execute(
            "INSERT OR REPLACE INTO current_plan VALUES (?, ?)",
            (report_day, "later-plan-v02"),
        )
    assert verified_display(root, info_v2, manifest=flat_manifest) == (
        reader_path.read_bytes()
    )

    # P2-13: Embedded mismatched v01 paper_entry must not mask standalone manual trade.
    at_manual = at_plan + timedelta(minutes=2)
    manual_fixture.record(
        tmp_path,
        manual_fixture.trade(trade_day=report_day, contract="EX2703", quantity=2),
        now=at_manual.isoformat(),
    )
    from trend_v3.paper_report import manual_snapshot

    snap_manual = manual_snapshot(root, report_day, at_manual)
    proj_with_old = copy.deepcopy(proj_doc)
    proj_with_old["paper_entry"] = {
        "schema": "trend-v3-paper-entry.v1",
        "date": report_day,
        "report_version": "v01",
        "results": [],
        "skipped": [],
    }
    html_old = render_mod.render(
        proj_with_old,
        render_mod.TEMPLATE_PATH.read_text(encoding="utf-8"),
        report_revision="v02",
        kelly={"manual_snapshot": snap_manual},
    )
    sim_old = html_old.split('<section id="simulation"', 1)[1].split(
        "</section>", 1,
    )[0]
    assert "EX2703" in sim_old and "2 手" in sim_old and "未接入" not in sim_old

    # P1-2: Stripping manual_snapshot and manual_events (even if downgraded to v7)
    # must fail verified_display when the manual journal is unavailable.
    manual_manifest = refresh_report(root, report_day, RELEASE, at_manual)
    assert manual_manifest is not None and "manual_snapshot" in manual_manifest
    # Corrupt manual journal so it becomes unavailable (no host attestation saved).
    journal_db = root / "manual-paper/trades.sqlite3"
    journal_db.write_bytes(b"corrupt")
    with pytest.raises(ValueError):
        verified_display(root, info_v2, manifest=manual_manifest)
    stripped = {
        k: v for k, v in manual_manifest.items()
        if k not in ("manual_snapshot", "manual_events")
    }
    with pytest.raises(ValueError):
        verified_display(root, info_v2, manifest=stripped)
    downgraded = stripped | {"presentation": DECOUPLED_PRESENTATION}
    with pytest.raises(ValueError):
        verified_display(root, info_v2, manifest=downgraded)


def test_standalone_holdings_round2_invariants(tmp_path, monkeypatch, capsys):
    import test_manual_trade as manual_fixture

    from trend_v3 import paper_futu
    from trend_v3.paper_report import (
        DECOUPLED_PRESENTATION,
        KELLY_PRESENTATION,
        prepare_report_evidence,
        refresh_report,
        stored_status,
        verified_display,
    )
    from trend_v3.paper_store import retained_holdings

    service_root = Path(__file__).resolve().parents[1]
    renderer = service_root / ".agents/skills/trend-v3-daily-report/render_report.py"

    root, _, _, open_at, sdk, _, _, _ = kelly_report_capture(
        tmp_path, monkeypatch, capsys, minute=45,
    )
    sdk.writes.clear()
    monkeypatch.setattr(
        paper_futu,
        "FutuPaperBroker",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("OpenD must not run")),
    )
    report_day = open_at.date().isoformat()
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    env = {**os.environ, "HOME": str(tmp_path), "PYTHONPATH": str(service_root / "src")}

    # Round-2 #12a: retained_holdings() (used by publish-report when optional
    # files exist and by manual merge) must filter out unattributed rows.
    at_mix = open_at + timedelta(minutes=10)
    with paper_entry.transaction(database) as store:
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            (
                "unattr-5",
                at_mix.isoformat(),
                json.dumps({
                    "code": "US.OLD",
                    "market": "US",
                    "product": "stock",
                    "currency": "USD",
                    "quantity": "5",
                    "average_entry": "10",
                    "unrealized_pnl": None,
                    "attribution_verified": False,
                    "as_of": at_mix.isoformat(),
                }),
            ),
        )
    filtered = retained_holdings(root, report_day, "v02", at_mix)
    assert [row["code"] for row in filtered["positions"]] == ["SZ.309987"]

    # Round-2 #11 (reverse): v01 with valid bound plan -> verified manifest ->
    # authentic v02 with its own bound plan in current_plan -> v01 manifest MUST
    # still verify cleanly!
    v1_dir = root / "reports/_evidence" / report_day / "v01"
    v1_info = json.loads(
        (v1_dir / "report-verification.json").read_text(encoding="utf-8")
    )
    v1_refresh_at = open_at + timedelta(minutes=12)
    v1_manifest = refresh_report(root, report_day, RELEASE, v1_refresh_at)
    assert v1_manifest is not None and v1_manifest["revision"] == "v01"
    v1_bytes = (root / "reports" / f"{report_day}.html").read_bytes()
    assert verified_display(root, v1_info, manifest=v1_manifest) == v1_bytes

    # Publish authentic v02 and replace current_plan with a v02-bound plan.
    v2_cutoff = open_at + timedelta(minutes=20)
    ed_v2 = root / "reports/_evidence" / report_day / "v02"
    ed_v2.mkdir(mode=0o700, parents=True)
    proj_v2_doc = {
        "date": report_day,
        "revision": "v02",
        "cutoff": v2_cutoff.isoformat(),
        "board_date": DAY,
        "board_version": f"{report_day} 09:10",
        "collection": {},
        "short": [],
        "long": [],
        "paper_entry": {
            "schema": "trend-v3-paper-entry.v1",
            "date": report_day,
            "report_version": "v02",
            "results": [],
            "skipped": [],
            "holdings": {
                "schema": "trend-v3-paper-holdings.v1",
                "date": report_day,
                "report_version": "v02",
                "verified_flat": False,
                "positions": [
                    {
                        "code": "US.OLD",
                        "market": "US",
                        "product": "stock",
                        "currency": "USD",
                        "quantity": "5",
                        "average_entry": "10",
                        "unrealized_pnl": None,
                    },
                ],
            },
        },
    }
    proj_v2 = private_input(ed_v2, "reader-projection.json", proj_v2_doc)
    private_input(
        ed_v2,
        "selection-draft.json",
        {
            "report_date": report_day,
            "revision": "v02",
            "cutoff": v2_cutoff.isoformat(),
            "source": {"commit": RELEASE},
            "sources": {},
            "source_sha256": {},
        },
    )
    fees_v2 = private_input(ed_v2, "fees.json", {})
    sel_v2 = prepare_report_evidence(root, report_day, "v02", RELEASE)
    reader_path = root / "reports" / f"{report_day}.html"
    orig_v2_html = (
        '<section id="simulation"><h2>模拟盘持仓情况</h2>'
        '<div class="holdings"><h3>A股</h3><table><tbody>'
        "<tr><td>309987</td><td>700 股</td><td>¥27.35</td><td>—</td></tr>"
        "</tbody></table></div></section>"
        '<section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section>'
    ).encode("utf-8")
    reader_path.write_bytes(orig_v2_html)
    reader_path.chmod(0o600)
    info_v2 = {
        "report_date": report_day,
        "revision": "v02",
        "cutoff": v2_cutoff.isoformat(),
        "source": {"commit": RELEASE},
        "status": "reader_verified",
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"), True,
        ),
        "projection_sha256": sel_v2["projection_sha256"],
        "selection_sha256": sel_v2["selection_sha256"],
        "fees_sha256": sha256(fees_v2.read_bytes()).hexdigest(),
        "report_sha256": sha256(orig_v2_html).hexdigest(),
    }
    ver_v2 = private_input(ed_v2, "report-verification.json", info_v2)

    # Round-2 #1: Sealed edition with mismatched projection digest and embedded
    # matching paper_entry must NOT render embedded US.OLD; also missing
    # report-verification.json with reader-original.html trace must fail closed.
    raw_proj_bytes = proj_v2.read_bytes()
    proj_v2.write_bytes(raw_proj_bytes + b"\n")
    tampered_emb = tmp_path / "tampered-embedded.html"
    res_emb = subprocess.run(
        [
            sys.executable, str(renderer), str(proj_v2), str(tampered_emb),
            "--report-revision", "v02",
        ],
        capture_output=True, text=True, timeout=10, env=env,
    )
    assert res_emb.returncode == 0, res_emb.stderr
    assert "US.OLD" not in tampered_emb.read_text(encoding="utf-8")
    assert "309987" not in tampered_emb.read_text(encoding="utf-8")
    proj_v2.write_bytes(raw_proj_bytes)

    # Round-2 #3 (mixed verified zero + unattributed row): must clear stale
    # 700 shares with 持仓证据待核 (not return None leaving stale 700 shares).
    at_mixed_flat = v2_cutoff + timedelta(minutes=2)
    with paper_entry.transaction(database) as store:
        (pos_key, pos_body) = store.execute(
            "SELECT identity, body FROM position_history "
            "WHERE identity != 'unattr-5' ORDER BY as_of DESC LIMIT 1",
        ).fetchone()
        flat_pos = json.loads(pos_body) | {
            "quantity": "0",
            "unrealized_pnl": None,
            "attribution_verified": True,
            "as_of": at_mixed_flat.isoformat(),
        }
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            (pos_key, at_mixed_flat.isoformat(), json.dumps(flat_pos)),
        )
    mixed_flat_manifest = refresh_report(root, report_day, RELEASE, at_mixed_flat)
    assert mixed_flat_manifest is not None
    assert mixed_flat_manifest["presentation"] == DECOUPLED_PRESENTATION
    mixed_flat_html = reader_path.read_text(encoding="utf-8")
    assert "700 股" not in mixed_flat_html
    assert "持仓证据待核" in mixed_flat_html
    assert "已核实的 V3 头寸已归零" not in mixed_flat_html
    assert verified_display(root, info_v2, manifest=mixed_flat_manifest) == (
        reader_path.read_bytes()
    )

    # Round-2 #1 (missing report-verification.json while reader-original.html &
    # paper-display.json exist): ordinary CLI must NOT treat as fresh draft.
    ver_v2_bytes = ver_v2.read_bytes()
    ver_v2.unlink()
    missing_ver = tmp_path / "missing-ver-with-trace.html"
    res_mv = subprocess.run(
        [
            sys.executable, str(renderer), str(proj_v2), str(missing_ver),
            "--report-revision", "v02",
        ],
        capture_output=True, text=True, timeout=10, env=env,
    )
    assert res_mv.returncode == 0, res_mv.stderr
    assert "US.OLD" not in missing_ver.read_text(encoding="utf-8")
    assert "309987" not in missing_ver.read_text(encoding="utf-8")
    ver_v2.write_bytes(ver_v2_bytes)
    ver_v2.chmod(0o600)

    # Round-2 N2: Pure-auto v7 manifest created BEFORE any manual journal exists
    # must stay verifiable even after a later manual trade is recorded AND the
    # manual journal subsequently becomes unavailable/corrupted!
    at_later_manual = at_mixed_flat + timedelta(minutes=10)
    manual_fixture.record(
        tmp_path,
        manual_fixture.trade(trade_day=report_day, contract="EX2703", quantity=2),
        now=at_later_manual.isoformat(),
    )
    assert verified_display(root, info_v2, manifest=mixed_flat_manifest) == (
        mixed_flat_html.encode("utf-8")
    )
    journal_db = root / "manual-paper/trades.sqlite3"
    saved_journal = journal_db.read_bytes()
    journal_db.write_bytes(b"corrupt")
    assert verified_display(root, info_v2, manifest=mixed_flat_manifest) == (
        mixed_flat_html.encode("utf-8")
    )
    journal_db.write_bytes(saved_journal)

    # Round-2 #11: Replace current_plan with a v02 plan and re-verify v01!
    at_v2_plan = at_later_manual + timedelta(minutes=2)
    with paper_entry.transaction(database) as store:
        v2_plan = {
            "id": "plan-v02-replaces-v01",
            "date": report_day,
            "report_version": "v02",
            "report_hash": sha256(
                (info_v2["projection_sha256"] + info_v2["selection_sha256"]).encode()
            ).hexdigest(),
            "owner": "owner",
            "session": "sess-v02",
            "lines": [],
            "skipped": [],
        }
        v2_plan["content_hash"] = paper_entry.fingerprint(
            {key: value for key, value in v2_plan.items() if key != "id"}
        )
        store.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            (v2_plan["id"], report_day, json.dumps(v2_plan), at_v2_plan.isoformat()),
        )
        store.execute(
            "INSERT OR REPLACE INTO current_plan VALUES (?, ?)",
            (report_day, v2_plan["id"]),
        )
    assert verified_display(root, v1_info, manifest=v1_manifest) == v1_bytes

    # Round-2 #2: Manual display whose reader-original.html already embeds
    # manual futures MUST reject v5 downgrade when manual journal is unavailable.
    v3_cutoff = at_v2_plan + timedelta(minutes=5)
    ed_v3 = root / "reports/_evidence" / report_day / "v03"
    ed_v3.mkdir(mode=0o700, parents=True)
    proj_v3 = private_input(
        ed_v3,
        "reader-projection.json",
        {
            "date": report_day,
            "revision": "v03",
            "cutoff": v3_cutoff.isoformat(),
            "board_date": DAY,
            "board_version": f"{report_day} 09:30",
            "collection": {},
            "short": [],
            "long": [],
        },
    )
    private_input(
        ed_v3,
        "selection-draft.json",
        {
            "report_date": report_day,
            "revision": "v03",
            "cutoff": v3_cutoff.isoformat(),
            "source": {"commit": RELEASE},
            "sources": {},
            "source_sha256": {},
        },
    )
    fees_v3 = private_input(ed_v3, "fees.json", {})
    sel_v3 = prepare_report_evidence(root, report_day, "v03", RELEASE)
    v3_html_path = tmp_path / "v03-init.html"
    res_v3 = subprocess.run(
        [
            sys.executable, str(renderer), str(proj_v3), str(v3_html_path),
            "--report-revision", "v03",
        ],
        capture_output=True, text=True, timeout=10, env=env,
    )
    assert res_v3.returncode == 0, res_v3.stderr
    v3_init_html = v3_html_path.read_text(encoding="utf-8")
    # Round-2 #12b: unattributed US.OLD 5 shares must NOT leak into manual merge!
    assert "US.OLD" not in v3_init_html
    assert "EX2703" in v3_init_html and "2 手" in v3_init_html
    reader_path.write_bytes(v3_html_path.read_bytes())
    reader_path.chmod(0o600)
    info_v3 = {
        "report_date": report_day,
        "revision": "v03",
        "cutoff": v3_cutoff.isoformat(),
        "source": {"commit": RELEASE},
        "status": "reader_verified",
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"), True,
        ),
        "projection_sha256": sel_v3["projection_sha256"],
        "selection_sha256": sel_v3["selection_sha256"],
        "fees_sha256": sha256(fees_v3.read_bytes()).hexdigest(),
        "report_sha256": sha256(reader_path.read_bytes()).hexdigest(),
    }
    private_input(ed_v3, "report-verification.json", info_v3)
    v3_manifest = refresh_report(
        root, report_day, RELEASE, v3_cutoff + timedelta(minutes=1),
    )
    assert v3_manifest is not None
    # Corrupt manual journal (no host attestation) and try v5 downgrade shape.
    journal_db.write_bytes(b"corrupt")
    v5_forged = {
        k: v for k, v in v3_manifest.items()
        if k not in ("manual_snapshot", "manual_events")
    } | {"presentation": KELLY_PRESENTATION}
    with pytest.raises(ValueError):
        verified_display(root, info_v3, manifest=v5_forged)
    v2_with_plan = stored_status(
        root, report_day, at_v2_plan, info_v2, standalone_holdings=True,
    )
    assert v2_with_plan is not None
    assert v2_with_plan["holdings"]["positions"] == []
    assert v2_with_plan["holdings"]["verified_flat"] is False


@pytest.mark.parametrize("field", ["content_hash", "id"])
def test_replaced_display_plan_rejects_corrupt_identity(tmp_path, monkeypatch, field):
    import test_manual_trade as manual_fixture

    from trend_v3.paper_report import refresh_report, verified_display

    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    monkeypatch.setenv("HOME", str(home))
    report_day = manual_fixture.D
    release = manual_fixture.RELEASE
    _, reader, info, cutoff, _ = manual_fixture.edition(home, report_day)
    root = manual_fixture.rooted(home)
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    database.parent.mkdir(mode=0o700)

    def plan_for(binding):
        return {
            "date": report_day,
            "report_version": binding["revision"],
            "report_hash": sha256(
                (binding["projection_sha256"] + binding["selection_sha256"]).encode()
            ).hexdigest(),
            "owner": "owner",
            "session": "session",
            "lines": [],
            "skipped": [],
            "held_exits": [],
        }

    def save_current(plan, plan_id, created):
        body = plan | {"id": plan_id, "content_hash": paper_entry.fingerprint(plan)}
        with paper_entry.transaction(database) as store:
            store.execute(
                "INSERT INTO plans VALUES (?, ?, ?, ?)",
                (plan_id, report_day, json.dumps(body), created.isoformat()),
            )
            store.execute(
                "INSERT OR REPLACE INTO current_plan VALUES (?, ?)",
                (report_day, plan_id),
            )
        return body

    v1 = save_current(plan_for(info), "v01-plan", cutoff)
    manifest = refresh_report(root, report_day, release, cutoff + timedelta(minutes=1))
    assert verified_display(root, info, manifest=manifest) == reader.read_bytes()
    with paper_entry.transaction(database) as store:
        store.execute(
            "UPDATE plans SET body=? WHERE id=?",
            (json.dumps(v1 | {field: "f" * 64}), v1["id"]),
        )
    binding_error = "daily display evidence binding does not match"
    with pytest.raises(ValueError, match=binding_error):
        verified_display(root, info, manifest=manifest)

    later = cutoff + timedelta(minutes=5)
    _, _, info_v2, _, _ = manual_fixture.edition(
        home, report_day, revision="v02", cutoff=later,
    )
    save_current(plan_for(info_v2), "v02-plan", later)
    with pytest.raises(ValueError, match=binding_error):
        verified_display(root, info, manifest=manifest)


@pytest.mark.parametrize("blocker", [
    None, "foreign_owner", "foreign_session", "actionable", "approvals",
    "replies", "decisions", "active", "unknown",
])
def test_replaced_tab_supersedes_empty_plan_without_weakening_guards(
    tmp_path, monkeypatch, capsys, blocker,
):
    from trend_v3.kelly_paper_source import read_execution
    from trend_v3.paper_store import transaction

    data, _ = report("ABC")
    add_verified_empty_board_seats(data)
    root, live, _ = daily_files(tmp_path, data)
    old_session = "00000000-0000-0000-0000-000000000003"
    old_owner = "prior-tab"
    prior = {
        "launch": "a" * 32, "tab": old_owner, "terminal": "t0",
        "session": old_session, "replaced_at": PREOPEN.isoformat(),
    }
    if blocker == "foreign_owner":
        prior["tab"] = "unrelated-tab"
    if blocker == "foreign_session":
        prior["session"] = "00000000-0000-0000-0000-000000000002"
    launch_path = (
        tmp_path / ".config/trend-animals/daily-state" / f"{DAY}.launch.json"
    )
    launch = json.loads(launch_path.read_bytes())
    private_input(
        launch_path.parent, launch_path.name, launch | {"prior_launches": [prior]},
    )
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    database.parent.mkdir(mode=0o700)
    plan = {
        "date": DAY, "owner": old_owner, "session": old_session,
        "lines": [{"item": "old"}] if blocker == "actionable" else [],
        "report_hash": "b" * 64, "revision": 1, "report_version": "v01",
    }
    plan.update(id="old-empty-plan", content_hash=paper_entry.fingerprint(plan))
    with transaction(database) as store:
        store.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            (plan["id"], DAY, paper_entry.encode(plan), PREOPEN.isoformat()),
        )
        store.execute("INSERT INTO current_plan VALUES (?, ?)", (DAY, plan["id"]))
        if blocker == "approvals":
            store.execute(
                "INSERT INTO approvals VALUES (?, 'old', 1, ?)",
                (plan["id"], PREOPEN.isoformat()),
            )
        elif blocker == "replies":
            store.execute(
                "INSERT INTO replies VALUES ('event', ?, '{}')", (plan["id"],),
            )
        elif blocker == "decisions":
            store.execute(
                "INSERT INTO decisions VALUES (?, 'old', 'denied', 'fixture')",
                (plan["id"],),
            )
        elif blocker in ("active", "unknown"):
            store.execute(
                "INSERT INTO attempts (token, economic_key, plan, item, quantity, "
                "number, state) VALUES ('attempt', 'key', ?, 'old', 1, 1, ?)",
                (plan["id"], blocker),
            )

    sdk = PlanningOpenD()
    if blocker:
        for command in ("status", "plan"):
            with pytest.raises(SystemExit) as stopped:
                run_daily_plan(
                    tmp_path, sdk, PREOPEN, live, monkeypatch, command=(command,),
                )
            assert stopped.value.code == 2
            assert (
                "this report date already has a different scheduled owner or session"
                in capsys.readouterr().err
            )
    else:
        assert run_daily_plan(
            tmp_path, sdk, PREOPEN, live, monkeypatch, command=("status",),
        ) == 0
        assert json.loads(capsys.readouterr().out) is None
        assert run_daily_plan(tmp_path, sdk, PREOPEN, live, monkeypatch) == 0
        planned = json.loads(capsys.readouterr().out)
        assert planned["report_version"] == "v02"
        assert planned["id"] != plan["id"]
    assert sdk.writes == []
    with read_execution(database) as (store, _schemas):
        assert json.loads(store.execute(
            "SELECT body FROM plans WHERE id = ?", (plan["id"],),
        ).fetchone()[0]) == plan
        current_id = store.execute(
            "SELECT id FROM current_plan WHERE report_day = ?", (DAY,),
        ).fetchone()[0]
        if blocker:
            assert current_id == plan["id"]
        else:
            assert current_id == planned["id"]
            current = json.loads(store.execute(
                "SELECT body FROM plans WHERE id = ?", (current_id,),
            ).fetchone()[0])
            assert (current["owner"], current["session"]) == (
                "official-tab", NATIVE_SESSION,
            )


def test_intraday_upgrade_verifies_v1_and_formal_rerun_publishes_v2(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    home = tmp_path.resolve()
    host = delivery_host
    root, live, boundary = versioned_setup(home, host, monkeypatch)
    sync = sys.modules["daily_sync"]
    paper = sys.modules["daily_paper"]
    state = home / ".config/trend-animals/daily-state"
    evidence = root / "reports/_evidence" / DAY
    reader = root / "reports" / f"{DAY}.html"
    first_edition = evidence / "v01"
    (evidence / "v02").rename(first_edition)
    old_release = "1" * 40
    old_info = json.loads((first_edition / "report-verification.json").read_bytes())
    old_info.update(revision="v01", source={"commit": old_release})
    private_input(first_edition, "report-verification.json", old_info)
    private_input(
        evidence, "latest-revision.json", {"report_date": DAY, "revision": "v01"},
    )
    stamp = PREOPEN.timestamp()
    with monkeypatch.context() as old:
        for module in (host, sync, paper):
            old.setattr(module, "PIN", old_release)
        first = host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp, manual_only=True)
    v1 = boundary.cloud / f"{DAY}.html"
    assert first["uploaded"] is True and first["release"] == old_release
    bytes_v1, inode_v1 = v1.read_bytes(), v1.stat().st_ino
    monkeypatch.setattr(sync.time, "time", lambda: stamp + 2)

    ordinary = host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 1)
    assert ordinary["uploaded"] is True and ordinary["release"] == old_release
    assert sync.sync_report(home, DAY, "v01", None, NATIVE_LAUNCH)["uploaded"] is True
    assert (v1.read_bytes(), v1.stat().st_ino) == (bytes_v1, inode_v1)
    assert {path.name for path in boundary.cloud.iterdir()} == {v1.name}

    new_launch = "4" * 32
    launch_path = state / f"{DAY}.launch.json"
    old_launch = json.loads(launch_path.read_bytes())
    new_argv = [*old_launch["argv"][:-1],
                old_launch["argv"][-1].replace(NATIVE_LAUNCH, new_launch)]
    live["argv"] = new_argv
    live["labels"]["herdr.tab"] = boundary.tab = "replacement-tab"
    (transcript,) = (home / ".codex/sessions").glob("*.jsonl")
    transcript.write_bytes(transcript.read_bytes().replace(
        NATIVE_LAUNCH.encode(), new_launch.encode(),
    ))
    private_input(state, launch_path.name, old_launch | {
        "launch": new_launch, "tab": boundary.tab, "argv": new_argv,
        "prior_launches": [{
            "launch": NATIVE_LAUNCH, "tab": old_launch["tab"], "terminal": "t1",
            "session": None, "replaced_at": PREOPEN.isoformat(),
        }],
    })
    history_path = state / f"{DAY}.deliveries.json"
    history = json.loads(history_path.read_bytes())
    history["entries"][0].setdefault("launch", NATIVE_LAUNCH)
    private_input(state, history_path.name, history | {
        "launch": new_launch, "prior_launches": [NATIVE_LAUNCH],
    })
    after_replacement = host.host_sync_once(home, DAY, new_launch, stamp + 2)
    assert after_replacement["uploaded"] is True
    assert after_replacement["launch"] == NATIVE_LAUNCH
    assert sync.sync_report(home, DAY, "v01", None, new_launch)["path"] == str(v1)
    assert sync.receipt_destination(home, DAY, new_launch, after_replacement) == v1
    assert not boundary.wakes
    assert (v1.read_bytes(), v1.stat().st_ino) == (bytes_v1, inode_v1)

    # Changes to either the old frozen release binding or its reader bytes fail.
    good_reader = reader.read_bytes()
    reader.write_bytes(b"tampered old reader")
    assert not sync.sync_report(home, DAY, "v01", None, new_launch)["uploaded"]
    reader.write_bytes(good_reader)
    private_input(first_edition, "report-verification.json", old_info | {
        "source": {"commit": RELEASE},
    })
    assert not sync.sync_report(home, DAY, "v01", None, new_launch)["uploaded"]
    private_input(first_edition, "report-verification.json", old_info)

    next_body = (
        b'<html>V2<section id="simulation"><h2>paper</h2>'
        b'<p>pending paper display</p></section></html>'
    )
    followup_planning_edition(root, "v01", "v02", next_body, PREOPEN)
    next_edition = evidence / "v02"
    next_info = json.loads((next_edition / "report-verification.json").read_bytes())
    private_input(next_edition, "report-verification.json", next_info | {
        "source": {"commit": old_release},
    })
    with pytest.raises(ValueError):
        host.host_sync_once(home, DAY, new_launch, stamp + 2)
    v2 = boundary.cloud / f"{DAY}-v2.html"
    assert not v2.exists()
    private_input(next_edition, "report-verification.json", next_info)
    private_input(state, f"{DAY}.upload.json", after_replacement)
    assert not sync.sync_report(home, DAY, "v02", None, new_launch)["uploaded"]
    with pytest.raises(ValueError):
        sync.receipt_destination(home, DAY, new_launch, after_replacement)

    next_receipt = host.host_sync_once(home, DAY, new_launch, stamp + 2)
    assert (next_receipt["release"], next_receipt["launch"]) == (RELEASE, new_launch)
    assert next_receipt["uploaded"] is True and next_receipt["path"] == str(v2)
    initial_v2 = v2.read_bytes()
    sdk = PlanningOpenD()
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, PREOPEN, live, tab) == 0
    capsys.readouterr()
    record_test_holdings(
        home, sdk, live, monkeypatch, "v02", "0.025", PREOPEN + timedelta(seconds=1),
    )
    capsys.readouterr()
    refreshed = host.host_sync_once(home, DAY, new_launch, stamp + 2)
    assert refreshed["path"] == str(v2) and refreshed["uploaded"] is True
    assert v2.read_bytes() != initial_v2 and b"0.025 BTC" in v2.read_bytes()
    assert sync.sync_report(home, DAY, "v02", None, new_launch)["path"] == str(v2)
    assert (v1.read_bytes(), v1.stat().st_ino) == (bytes_v1, inode_v1)
    assert {path.name for path in boundary.cloud.iterdir()} == {v1.name, v2.name}


@pytest.mark.parametrize(
    "outcome", [
        "sent", "not_sent", "unknown", "holdings_refresh", "unknown_reminder",
        "unknown_reminder_then_corruption",
    ],
)
def test_handoff_backoff_cap_and_one_time_blocked_reminder(
    tmp_path, monkeypatch, capsys, delivery_host, outcome,
):
    from trend_v3.paper_store import transaction

    home = tmp_path.resolve()
    holdings_refresh = outcome == "holdings_refresh"
    corrupt_after_recovery = outcome == "unknown_reminder_then_corruption"
    unknown_reminder = outcome == "unknown_reminder" or corrupt_after_recovery
    if holdings_refresh or unknown_reminder:
        outcome = "sent"
    host = delivery_host
    root, live, boundary = versioned_setup(home, host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    notice_path = state / f"{DAY}.paper-handoff.json"
    sends_path = state / f"{DAY}.paper-handoff-sends.json"
    stamp = PREOPEN.timestamp()
    attempts = []
    clock = SimpleNamespace(offset=0)
    system_process = subprocess.run

    def send_process(argv, **kwargs):
        if "send" in argv and argv[-1].startswith("Trend V3 host delivery "):
            attempts.append(clock.offset)
            if outcome == "not_sent":
                raise FileNotFoundError(argv[0])
            if outcome == "unknown":
                raise subprocess.TimeoutExpired(argv, 8)
        if unknown_reminder and "send" in argv and argv[-1].startswith("多次请求后"):
            system_process(argv, **kwargs)
            raise subprocess.TimeoutExpired(argv, 8)
        return system_process(argv, **kwargs)

    monkeypatch.setattr(subprocess, "run", send_process)

    def scan(offset, *, busy=False):
        clock.offset = offset
        live["status"]["state"] = "working" if busy else "done"
        assert host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + offset)["uploaded"]
        return json.loads(notice_path.read_bytes())

    assert scan(0, busy=True)["status"] == "pending"
    assert attempts == []
    assert scan(0)["request_outcome"] == outcome
    for offset in (60, 120, 240, 419, 420, 539):
        notice = scan(offset)
        assert notice["status"] == "requested"

    if outcome == "sent":
        assert attempts == [0, 120, 420]
        if holdings_refresh:
            history = state / f"{DAY}.deliveries.json"
            ledger = json.loads(history.read_bytes())
            ledger["entries"][0]["holdings_refreshed"] = True
            private_input(state, history.name, ledger)
        assert scan(540, busy=True)["status"] == "requested"
        assert len(boundary.wakes) == 3
        notice = scan(540)
        assert notice["status"] == "blocked"
        assert notice["blocked_reason"] == "undisplayed_after_max_attempts"
        assert notice["sent_attempts"] == 3
        assert notice["alert_outcome"] == ("unknown" if unknown_reminder else "sent")
        assert len(boundary.wakes) == 4
        reminder = boundary.wakes[-1]
        assert re.search(r"[\u4e00-\u9fff]", reminder)
        assert "Trend V3 host delivery" not in reminder
        assert "scheduled-danger" not in reminder
        send = json.loads(sends_path.read_bytes())[f"{notice['token']}:execution"]
        for key in (
            "sent_attempts", "unsent_attempts", "blocked_reason", "blocked_at",
            "alert_outcome", "alert_requested_at",
        ):
            assert send[key] == notice[key]
        monkeypatch.setattr(
            paper_cli, "utc_now", lambda: PREOPEN + timedelta(seconds=540),
        )
        scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
        info = json.loads((
            root / "reports/_evidence" / DAY / "v02/report-verification.json"
        ).read_bytes())
        with pytest.raises(ValueError, match="matching host planning notice"):
            paper_cli.verify_host_handoff(
                home, scope, info, notice["token"], fresh=True, execution=True,
            )
        notice_path.unlink()
        recovered = scan(900)
        assert recovered["status"] == "blocked" and recovered["sent_attempts"] == 3
        assert scan(1500)["status"] == "blocked"
        assert attempts == [0, 120, 420] and len(boundary.wakes) == 4

        sdk = PlanningOpenD()
        later = PREOPEN + timedelta(seconds=1501)
        with monkeypatch.context() as tab:
            assert run_daily_plan(home, sdk, later, live, tab) == 0
        plan = json.loads(capsys.readouterr().out)
        tab_record(home, "assistant", plan["display"], later, phase="final_answer")
        displayed = scan(1502)
        assert displayed["status"] == "displayed"
        assert displayed["request_outcome"] == "sent"
        recovered = json.loads(sends_path.read_bytes())[f"{notice['token']}:execution"]
        assert recovered["status"] == "displayed"
        assert recovered["request_outcome"] == "sent"
        assert "blocked_reason" not in recovered
        if unknown_reminder:
            for record in (displayed, recovered):
                assert record["alert_outcome"] == "unknown"
                assert record["alert_requested_at"] == stamp + 540

            lifecycle = sys.modules["daily_lifecycle"]
            monkeypatch.setattr(lifecycle, "cleanup_old_tabs", None, raising=False)
            monkeypatch.setattr(lifecycle, "record_launch", None, raising=False)
            spec = importlib.util.spec_from_file_location(
                "replacement_handoff_guard",
                Path(host.__file__).with_name("run-daily.py"),
            )
            launcher = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(launcher)
            with pytest.raises(
                launcher.DispatchError, match="handoff outcome is unknown",
            ):
                launcher.require_known_handoff(state, DAY, NATIVE_LAUNCH)
        checked = PREOPEN + timedelta(seconds=1502)
        monkeypatch.setattr(paper_cli, "utc_now", lambda: checked)
        assert paper_cli.verify_host_handoff(
            home, scope, info, notice["token"], fresh=True, execution=True,
        )["token"] == notice["token"]
        with monkeypatch.context() as tab:
            assert run_daily_plan(
                home, sdk, checked, live, tab,
                command=("plan", "--handoff", notice["token"]),
            ) == 0
        assert len(boundary.wakes) == 4
        if corrupt_after_recovery:
            database = root / "reports/_evidence/.paper-entry/state.sqlite3"
            with transaction(database) as store:
                store.execute("UPDATE plans SET body='{' WHERE id = ?", (plan["id"],))
            with pytest.raises(ValueError):
                host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 1503)
            assert len(boundary.wakes) == 4
            receipt = json.loads(notice_path.read_bytes())
            entry = json.loads(sends_path.read_bytes())[f"{notice['token']}:execution"]
            for record in (receipt, entry):
                assert record["status"] == "blocked"
                assert record["blocked_reason"] == "corrupt_paper_plan"
                assert record["alert_outcome"] == "unknown"
                assert record["alert_requested_at"] == stamp + 540
            with pytest.raises(
                launcher.DispatchError, match="handoff outcome is unknown",
            ):
                launcher.require_known_handoff(state, DAY, NATIVE_LAUNCH)
            return
        versioned_edition(
            root, revision="v03", cutoff=PREOPEN + timedelta(seconds=1503),
        )
        fresh = scan(1503, busy=True)
        assert fresh["status"] == "pending" and fresh["token"] != notice["token"]
        assert scan(1503)["status"] == "requested"
        assert len(boundary.wakes) == 5
    elif outcome == "not_sent":
        for offset in (540, 900, 1019):
            assert scan(offset)["status"] == "requested"
        scan(1020)
        notice = scan(1500)
        assert attempts == [0, 120, 420, 1020]
        assert notice["status"] == "blocked" and notice["unsent_attempts"] == 4
        assert notice["blocked_reason"] == "send_unavailable_after_max_attempts"
        sdk = PlanningOpenD()
        later = PREOPEN + timedelta(seconds=1501)
        with monkeypatch.context() as tab:
            assert run_daily_plan(home, sdk, later, live, tab) == 0
        plan = json.loads(capsys.readouterr().out)
        tab_record(home, "assistant", plan["display"], later, phase="final_answer")
        displayed = scan(1502)
        assert displayed["status"] == "displayed"
        assert displayed["request_outcome"] == "not_sent"
        recovered = json.loads(sends_path.read_bytes())[f"{notice['token']}:execution"]
        assert recovered["status"] == "displayed"
        assert recovered["request_outcome"] == "not_sent"
        assert "blocked_reason" not in recovered
        info = json.loads((
            root / "reports/_evidence" / DAY / "v02/report-verification.json"
        ).read_bytes())
        scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
        checked = PREOPEN + timedelta(seconds=1502)
        monkeypatch.setattr(paper_cli, "utc_now", lambda: checked)
        with pytest.raises(ValueError, match="matching host planning notice"):
            paper_cli.verify_host_handoff(
                home, scope, info, notice["token"], fresh=True, execution=True,
            )
        assert boundary.wakes == []
    else:
        for offset in (540, 900, 1500):
            assert scan(offset)["request_outcome"] == "unknown"
        assert attempts == [0] and boundary.wakes == []


@pytest.mark.parametrize("prior_owner", [False, True, "corrupt"])
def test_handoff_immediately_blocks_unrecoverable_plan_owner_conflict(
    tmp_path, monkeypatch, delivery_host, prior_owner,
):
    from trend_v3.paper_store import transaction

    home = tmp_path.resolve()
    host = delivery_host
    root, _, boundary = versioned_setup(home, host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    old_session = "00000000-0000-0000-0000-000000000003"
    if prior_owner is True:
        launch_path = state / f"{DAY}.launch.json"
        launch = json.loads(launch_path.read_bytes())
        private_input(state, launch_path.name, launch | {
            "prior_launches": [{
                "launch": "9" * 32, "tab": "old-tab", "terminal": "t0",
                "session": old_session, "replaced_at": PREOPEN.isoformat(),
            }],
        })
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    database.parent.mkdir(mode=0o700)
    plan = {
        "date": DAY, "owner": "old-tab", "session": old_session,
        "report_version": "v01", "report_hash": "a" * 64,
        "lines": [{"item": "unapproved-item"}] if prior_owner else [],
    }
    plan.update(id="old-plan", content_hash=paper_entry.fingerprint(plan))
    body = "{" if prior_owner == "corrupt" else paper_entry.encode(plan)
    with transaction(database) as store:
        store.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            (plan["id"], DAY, body, PREOPEN.isoformat()),
        )
        store.execute("INSERT INTO current_plan VALUES (?, ?)", (DAY, plan["id"]))

    stamp = PREOPEN.timestamp()
    uploaded = host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)
    assert uploaded["uploaded"] is True
    path = state / f"{DAY}.paper-handoff.json"
    blocked = json.loads(path.read_bytes())
    assert blocked["status"] == "blocked"
    reason = "corrupt_paper_plan" if prior_owner == "corrupt" else "plan_owner_conflict"
    assert blocked["blocked_reason"] == reason
    assert blocked["request_outcome"] == "not_sent"
    assert blocked["sent_attempts"] == blocked["unsent_attempts"] == 0
    [reminder] = boundary.wakes
    assert re.search(r"[\u4e00-\u9fff]", reminder)
    assert "Trend V3 host delivery" not in reminder
    assert "scheduled-danger" not in reminder
    path.unlink()
    host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 300)
    assert json.loads(path.read_bytes()) == blocked and boundary.wakes == [reminder]
    monkeypatch.setattr(paper_cli, "utc_now", lambda: PREOPEN + timedelta(seconds=300))
    scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
    info = json.loads((
        root / "reports/_evidence" / DAY / "v02/report-verification.json"
    ).read_bytes())
    with pytest.raises(ValueError, match="matching host planning notice"):
        paper_cli.verify_host_handoff(
            home, scope, info, blocked["token"], fresh=True, execution=True,
        )


def test_blocked_send_journal_revokes_previous_requested_handoff(
    tmp_path, monkeypatch, delivery_host,
):
    home = tmp_path.resolve()
    root, _, _ = versioned_setup(home, delivery_host, monkeypatch)
    assert delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp(),
    )["uploaded"]
    state = home / ".config/trend-animals/daily-state"
    notice_path = state / f"{DAY}.paper-handoff.json"
    notice = json.loads(notice_path.read_bytes())
    assert notice["status"] == "requested" and notice["request_outcome"] == "sent"
    journal_path = state / f"{DAY}.paper-handoff-sends.json"
    journal = json.loads(journal_path.read_bytes())
    journal[f"{notice['token']}:execution"].update(status="blocked")
    private_input(state, journal_path.name, journal)
    info = json.loads((
        root / "reports/_evidence" / DAY / "v02/report-verification.json"
    ).read_bytes())
    scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
    monkeypatch.setattr(paper_cli, "utc_now", lambda: PREOPEN)
    with pytest.raises(ValueError, match="matching host planning notice"):
        paper_cli.verify_host_handoff(
            home, scope, info, notice["token"], fresh=True, execution=True,
        )
    assert json.loads(notice_path.read_bytes()) == notice


@pytest.mark.parametrize("published", ["confirmed", "denied", "absent"])
def test_historical_upload_verification_does_not_renew_execution_authority(
    tmp_path, monkeypatch, delivery_host, published,
):
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    stamp = PREOPEN.timestamp()
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)
    assert first["uploaded"] and len(boundary.wakes) == 1
    state = home / ".config/trend-animals/daily-state"
    upload = state / f"{DAY}.upload.json"
    handoff = json.loads((state / f"{DAY}.paper-handoff.json").read_bytes())
    scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
    info = json.loads((
        root / "reports/_evidence" / DAY / "v02/report-verification.json"
    ).read_bytes())
    monkeypatch.setattr(paper_cli, "utc_now", lambda: PREOPEN + timedelta(seconds=600))
    with pytest.raises(ValueError, match="matching host planning notice"):
        paper_cli.verify_host_handoff(
            home, scope, info, handoff["token"], fresh=True, execution=True,
        )
    sync = sys.modules["daily_sync"]
    ledger_path = state / f"{DAY}.deliveries.json"
    ledger = json.loads(ledger_path.read_bytes())
    ledger["entries"][0]["confirmed_at"] = stamp + 500
    private_input(state, ledger_path.name, ledger)
    if published == "denied":
        private_input(state, upload.name, first | {"uploaded": False})
    elif published == "absent":
        upload.unlink()
    for module in (delivery_host, sync, sys.modules["daily_paper"]):
        monkeypatch.setattr(module, "PIN", "9" * 40)
    monkeypatch.setattr(sync.time, "time", lambda: stamp + 600)
    historical_sync = delivery_host.host_sync_once(
        home, DAY, NATIVE_LAUNCH, stamp + 600,
    )
    assert historical_sync["uploaded"]
    assert sync.sync_report(home, DAY, "v02", None, NATIVE_LAUNCH)["uploaded"]
    historical = json.loads(upload.read_bytes())
    assert historical["timestamp"] == (stamp if published == "confirmed" else 0)
    assert historical["verified_at"] == stamp + 600
    with pytest.raises(ValueError, match="matching host planning notice"):
        paper_cli.verify_host_handoff(
            home, scope, info, handoff["token"], fresh=True, execution=True,
        )
    assert len(boundary.wakes) == 1


def test_paper_cli_waits_for_ownership_transfer(tmp_path, monkeypatch, capsys):
    import fcntl

    home = tmp_path.resolve()
    data, _ = report("ABC")
    root, live, _ = daily_files(home, data)
    directory = root / "reports/_evidence/.paper-entry"
    directory.mkdir(mode=0o700)
    lock = directory / f"day-owner-{DAY}.lock"
    state = home / ".config/trend-animals/daily-state"
    receipt = state / f"{DAY}.launch.json"
    old = json.loads(receipt.read_bytes())
    waiting = Event()
    actual_flock = fcntl.flock
    sdk = PlanningOpenD()

    def record_wait(fd, operation):
        if os.fstat(fd).st_ino == lock.stat().st_ino and operation == fcntl.LOCK_SH:
            waiting.set()
        return actual_flock(fd, operation)

    with ThreadPoolExecutor(max_workers=1) as pool, lock.open("x") as held:
        lock.chmod(0o600)
        actual_flock(held, fcntl.LOCK_EX)
        monkeypatch.setattr(fcntl, "flock", record_wait)
        future = pool.submit(run_daily_plan, home, sdk, PREOPEN, live, monkeypatch)
        try:
            assert waiting.wait(2), "paper CLI did not wait on the held ownership lock"
            assert not future.done()
            private_input(state, receipt.name, old | {
                "launch": "9" * 32, "session": "00000000-0000-0000-0000-000000000003",
            })
        finally:
            actual_flock(held, fcntl.LOCK_UN)
        with pytest.raises(SystemExit, match="2"):
            future.result(timeout=5)
    assert "scheduled launch receipt does not match" in capsys.readouterr().err
    assert not (directory / "state.sqlite3").exists()
    assert sdk.writes == []


@pytest.mark.parametrize("transition", ["older_release", "superseded_launch"])
def test_upgrade_rejects_unpublished_older_release_reservation(
    tmp_path, monkeypatch, delivery_host, transition,
):
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    stamp = PREOPEN.timestamp()
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)["uploaded"]
    original = boundary.cloud / f"{DAY}.html"
    original_bytes = original.read_bytes()
    _, info = versioned_edition(root, revision="v03")
    sync = sys.modules["daily_sync"]
    identity = sync.folder_identity(boundary.cloud)
    history = sync.delivery_history(home, DAY, NATIVE_LAUNCH, identity)
    entry = sync.reserve_delivery(home, boundary.cloud, history, {
        "revision": "v03", "release": RELEASE, "sha256": info["report_sha256"],
        "source_sha256": info["report_sha256"],
        **{
            key: info[key]
            for key in ("projection_sha256", "selection_sha256", "fees_sha256")
        },
    })
    assert entry["status"] == "reserved"
    pending = boundary.cloud / f"{DAY}-v2.html"
    assert not pending.exists()
    launch = NATIVE_LAUNCH
    state = home / ".config/trend-animals/daily-state"
    if transition == "older_release":
        for module in (delivery_host, sync, sys.modules["daily_paper"]):
            monkeypatch.setattr(module, "PIN", "9" * 40)
    else:
        launch = "8" * 32
        path = state / f"{DAY}.launch.json"
        owner = json.loads(path.read_bytes())
        private_input(state, path.name, owner | {"launch": launch})
        history.update(launch=launch, prior_launches=[NATIVE_LAUNCH])
        private_input(state, f"{DAY}.deliveries.json", history)

    with pytest.raises(ValueError, match="interrupted older-release.* delivery"):
        delivery_host.host_sync_once(home, DAY, launch, stamp + 1)
    assert not pending.exists()
    assert not (state / f"{DAY}.stage").exists()
    assert original.read_bytes() == original_bytes


def test_stale_host_sync_cannot_write_current_launch_state(
    tmp_path, monkeypatch, delivery_host,
):
    home = tmp_path.resolve()
    versioned_setup(home, delivery_host, monkeypatch)
    state = home / ".config/trend-animals/daily-state"
    launch_path = state / f"{DAY}.launch.json"
    new_launch = "6" * 32
    old = json.loads(launch_path.read_bytes())
    private_input(state, launch_path.name, old | {"launch": new_launch})
    upload = private_input(state, f"{DAY}.upload.json", {"launch": new_launch})
    status = private_input(state, f"{DAY}.host-status.json", {"launch": new_launch})
    before = {path: path.read_bytes() for path in (upload, status)}
    with pytest.raises(ValueError, match="stale host launch caller"):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    assert not (state / f"{DAY}.deliveries.json").exists()
    assert {path: path.read_bytes() for path in before} == before
    result = delivery_host.host_sync_once(home, DAY, new_launch, PREOPEN.timestamp())
    assert result["uploaded"] and result["launch"] == new_launch


@pytest.mark.parametrize("entry_launch", [None, "8" * 32])
def test_replaced_delivery_ledger_rejects_unbound_entries(
    tmp_path, monkeypatch, delivery_host, entry_launch,
):
    home = tmp_path.resolve()
    _, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    stamp = PREOPEN.timestamp()
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)["uploaded"]
    path = home / ".config/trend-animals/daily-state" / f"{DAY}.deliveries.json"
    ledger = json.loads(path.read_bytes())
    ledger["prior_launches"] = ["7" * 32]
    if entry_launch is None:
        del ledger["entries"][0]["launch"]
    else:
        ledger["entries"][0]["launch"] = entry_launch
    private_input(path.parent, path.name, ledger)

    original = boundary.cloud / f"{DAY}.html"
    before = original.read_bytes(), original.stat().st_ino
    with pytest.raises(ValueError, match="invalid host delivery launch"):
        delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 1)
    assert (original.read_bytes(), original.stat().st_ino) == before


@pytest.mark.parametrize("corruption", [
    "absent_journal", "missing_outcome", "bogus_outcome", "bogus_status",
    "digest", "reversed_completion", "negative_attempts", "nonnumeric_attempts",
    "zero_sent_attempts", "invalid_clock", "blocked_reason",
    "future_request", "future_completion", "different_request", "different_digest",
    "different_completion", "legitimate_split",
])
def test_host_handoff_requires_complete_present_send_journal(
    tmp_path, monkeypatch, delivery_host, corruption,
):
    home = tmp_path.resolve()
    root, _, _ = versioned_setup(home, delivery_host, monkeypatch)
    stamp = PREOPEN.timestamp()
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)["uploaded"]
    state = home / ".config/trend-animals/daily-state"
    notice_path = state / f"{DAY}.paper-handoff.json"
    notice = json.loads(notice_path.read_bytes())
    journal_path = state / f"{DAY}.paper-handoff-sends.json"
    journal = json.loads(journal_path.read_bytes())
    entry = journal[f"{notice['token']}:execution"]
    if corruption == "absent_journal":
        journal_path.unlink()
    else:
        if corruption == "missing_outcome":
            del entry["request_outcome"]
        elif corruption == "future_request":
            entry.update(requested_at=stamp + 4, completed_at=stamp + 5)
        elif corruption == "legitimate_split":
            notice["request_outcome"] = "unknown"
            notice.pop("completed_at")
            entry["completed_at"] = stamp + 1
            private_input(state, notice_path.name, notice)
        else:
            field, value = {
                "bogus_outcome": ("request_outcome", "bogus"),
                "bogus_status": ("status", "bogus"),
                "digest": ("message_sha256", "bogus"),
                "reversed_completion": ("completed_at", stamp - 1),
                "negative_attempts": ("sent_attempts", -1),
                "nonnumeric_attempts": ("sent_attempts", "1"),
                "zero_sent_attempts": ("sent_attempts", 0),
                "invalid_clock": ("requested_at", 10**50),
                "future_completion": ("completed_at", stamp + 3),
                "different_request": ("requested_at", stamp - 1),
                "different_digest": ("message_sha256", "c" * 64),
                "different_completion": ("completed_at", stamp + 1),
                "blocked_reason": ("blocked_reason", "corrupt_paper_plan"),
            }[corruption]
            entry[field] = value
        private_input(state, journal_path.name, journal)
    info = json.loads((
        root / "reports/_evidence" / DAY / "v02/report-verification.json"
    ).read_bytes())
    scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
    monkeypatch.setattr(paper_cli, "utc_now", lambda: PREOPEN + timedelta(seconds=2))
    if corruption in ("absent_journal", "legitimate_split"):
        assert paper_cli.verify_host_handoff(
            home, scope, info, notice["token"], fresh=True, execution=True,
        )["token"] == notice["token"]
    else:
        with pytest.raises(ValueError, match="matching host planning notice"):
            paper_cli.verify_host_handoff(
                home, scope, info, notice["token"], fresh=True, execution=True,
            )


@pytest.mark.parametrize("phase", ["execution", "planning"])
def test_displayed_handoff_is_blocked_if_saved_plan_becomes_corrupt(
    tmp_path, monkeypatch, capsys, delivery_host, phase,
):
    from trend_v3.paper_store import transaction

    home = tmp_path.resolve()
    if phase == "planning":
        root, live, start, revision, _ = previous_close_bridge(home)
        boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
        sdk = BridgeOpenD()
    else:
        root, live, boundary = versioned_setup(home, delivery_host, monkeypatch)
        start, revision = PREOPEN, "v02"
        sdk = PlanningOpenD()
    state = home / ".config/trend-animals/daily-state"
    path = state / f"{DAY}.paper-handoff.json"
    sends = state / f"{DAY}.paper-handoff-sends.json"
    stamp = start.timestamp()
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)["uploaded"]
    requested = json.loads(path.read_bytes())
    assert requested["phase"] == phase
    later = start + timedelta(seconds=1)
    command = ("--report-date", DAY, "plan", "--handoff", requested["token"])
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, later, live, tab, command=command) == 0
    plan = json.loads(capsys.readouterr().out)
    tab_record(home, "assistant", plan["display"], later, phase="final_answer")
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 2)["uploaded"]
    displayed = json.loads(path.read_bytes())
    assert displayed["status"] == "displayed" and len(boundary.wakes) == 1
    upload_path = state / f"{DAY}.upload.json"
    published = json.loads(upload_path.read_bytes())
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    with transaction(database) as store:
        (body,) = store.execute(
            "SELECT body FROM plans WHERE id = ?", (plan["id"],),
        ).fetchone()
        store.execute("UPDATE plans SET body='{' WHERE id = ?", (plan["id"],))

    for offset in (3, 4):
        with pytest.raises(ValueError):
            delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + offset)
        receipt = json.loads(path.read_bytes())
        journal = json.loads(sends.read_bytes())[f"{displayed['token']}:{phase}"]
        for record in (receipt, journal):
            assert record["status"] == "blocked"
            assert record["blocked_reason"] == "corrupt_paper_plan"
            assert record["request_outcome"] == "not_sent"
        assert len(boundary.wakes) == 2
        assert re.search(r"[一-鿿]", boundary.wakes[-1])
        assert "scheduled-danger" not in boundary.wakes[-1]
    info = json.loads((
        root / "reports/_evidence" / DAY / revision / "report-verification.json"
    ).read_bytes())
    scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
    private_input(state, upload_path.name, published)
    monkeypatch.setattr(paper_cli, "utc_now", lambda: start + timedelta(seconds=4))
    with pytest.raises(ValueError, match="matching host planning notice"):
        paper_cli.verify_host_handoff(
            home, scope, info, receipt["token"], fresh=True,
            execution=phase == "execution",
        )

    with transaction(database) as store:
        store.execute("UPDATE plans SET body = ? WHERE id = ?", (body, plan["id"]))
    tab_record(
        home, "assistant", plan["display"], start + timedelta(seconds=5),
        phase="final_answer",
    )
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 6)["uploaded"]
    assert json.loads(path.read_bytes()) == receipt
    assert json.loads(sends.read_bytes())[f"{displayed['token']}:{phase}"] == journal
    assert len(boundary.wakes) == 2


def test_manual_delivery_stays_pending_against_historical_report(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    home = tmp_path.resolve()
    versioned_setup(home, delivery_host, monkeypatch)
    stamp = PREOPEN.timestamp()
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)["uploaded"]
    sync = sys.modules["daily_sync"]
    for module in (delivery_host, sync, sys.modules["daily_paper"]):
        monkeypatch.setattr(module, "PIN", "9" * 40)
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
    installed = home / ".config/trend-animals/daily_host.py"
    monkeypatch.setattr(delivery_host, "__file__", str(installed))

    class Clock(datetime):
        @classmethod
        def now(cls, zone=None):
            return (PREOPEN + timedelta(seconds=10)).astimezone(zone)

    monkeypatch.setattr(delivery_host, "datetime", Clock)
    monkeypatch.setattr(sys, "argv", [str(installed), "--manual-delivery"])
    assert delivery_host.main() == 2
    result = json.loads(capsys.readouterr().out)
    assert result["uploaded"] and result["manual_delivery"] == "pending"
    ordinary = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 12)
    assert ordinary["uploaded"] and "manual_delivery" not in ordinary


def test_historical_sync_cannot_repair_authority_of_foreign_receipt_path(
    tmp_path, monkeypatch, delivery_host,
):
    home = tmp_path.resolve()
    root, _, boundary = versioned_setup(home, delivery_host, monkeypatch)
    stamp = PREOPEN.timestamp()
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)
    state = home / ".config/trend-animals/daily-state"
    notice = json.loads((state / f"{DAY}.paper-handoff.json").read_bytes())
    info = json.loads((
        root / "reports/_evidence" / DAY / "v02/report-verification.json"
    ).read_bytes())
    scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
    authority = state / f"{DAY}.local-authority.json"
    original_authority = authority.read_bytes()
    private_input(
        state, f"{DAY}.upload.json", first | {"path": str(home / "other.html")},
    )
    with pytest.raises(ValueError, match="matching host report upload receipt"):
        paper_authority.upload_receipt(home, scope, info)
    sync = sys.modules["daily_sync"]
    for module in (delivery_host, sync, sys.modules["daily_paper"]):
        monkeypatch.setattr(module, "PIN", "9" * 40)
    result = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 301)
    assert authority.read_bytes() == original_authority
    assert result["uploaded"] and result["path"] == str(boundary.cloud / f"{DAY}.html")
    assert result["timestamp"] == 0
    monkeypatch.setattr(paper_cli, "utc_now", lambda: PREOPEN + timedelta(seconds=301))
    with pytest.raises(ValueError, match="matching host planning notice"):
        paper_cli.verify_host_handoff(
            home, scope, info, notice["token"], fresh=True, execution=True,
        )


@pytest.mark.parametrize(("field", "value"), [
    ("plan", "other-plan"),
    ("displayed_at", "2026-11-27T11:00:00+08:00"),
    ("display_sha256", "d" * 64),
])
def test_host_handoff_requires_matching_journal_display(
    tmp_path, monkeypatch, capsys, delivery_host, field, value,
):
    home = tmp_path.resolve()
    root, live, _ = versioned_setup(home, delivery_host, monkeypatch)
    stamp = PREOPEN.timestamp()
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp)["uploaded"]
    sdk = PlanningOpenD()
    later = PREOPEN + timedelta(seconds=1)
    with monkeypatch.context() as tab:
        assert run_daily_plan(home, sdk, later, live, tab) == 0
    plan = json.loads(capsys.readouterr().out)
    tab_record(home, "assistant", plan["display"], later, phase="final_answer")
    assert delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, stamp + 2)["uploaded"]
    state = home / ".config/trend-animals/daily-state"
    notice = json.loads((state / f"{DAY}.paper-handoff.json").read_bytes())
    journal_path = state / f"{DAY}.paper-handoff-sends.json"
    journal = json.loads(journal_path.read_bytes())
    entry = journal[f"{notice['token']}:execution"]
    assert entry["status"] == notice["status"] == "displayed"
    info = json.loads((
        root / "reports/_evidence" / DAY / "v02/report-verification.json"
    ).read_bytes())
    scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
    monkeypatch.setattr(paper_cli, "utc_now", lambda: PREOPEN + timedelta(seconds=2))
    assert paper_cli.verify_host_handoff(
        home, scope, info, notice["token"], fresh=True, execution=True,
    )["token"] == notice["token"]
    entry[field] = value
    private_input(state, journal_path.name, journal)
    with pytest.raises(ValueError, match="matching host planning notice"):
        paper_cli.verify_host_handoff(
            home, scope, info, notice["token"], fresh=True, execution=True,
        )


@pytest.fixture
def manual_delivery_case(tmp_path, monkeypatch, capsys, delivery_host):
    home = tmp_path.resolve()
    data, _ = report("EXSTK")
    data["cutoff"] = PREOPEN.isoformat()
    data["collection"]["parent_board"] = {
        "state": "verified", "complete": True, "source": "synthetic board",
        "data_date": DATA_DAY, "version": "v1", "row_count": 1,
        "observed_at": PREOPEN.isoformat(),
        "groups": [{"name": "Verified board group", "strength": 85}],
    }
    root, live, _ = daily_files(home, data)
    revision = root / "reports/_evidence" / DAY / "v02"
    reader = root / "reports" / f"{DAY}.html"
    reader.write_text(reader.read_text().replace(
        "</html>", '<section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section></html>',
    ))
    verification = revision / "report-verification.json"
    info = json.loads(verification.read_bytes())
    info["report_sha256"] = sha256(reader.read_bytes()).hexdigest()
    private_input(revision, verification.name, info)
    selection = json.loads((revision / "selection-evidence.json").read_bytes())
    selection.update(cutoff=PREOPEN.isoformat(), held_exit_kelly={
        "schema": "trend-v3-held-exit-kelly/v1",
        "discipline": {"release": RELEASE, "sha256": "a" * 64, "version": "v3.3"},
    })
    update_selection(revision, selection)
    boundary = delivery_boundaries(home, root, live, delivery_host, monkeypatch)
    first = delivery_host.host_sync_once(home, DAY, NATIVE_LAUNCH, PREOPEN.timestamp())
    assert first["uploaded"] and len(boundary.wakes) == 1
    state = home / ".config/trend-animals/daily-state"
    upload = state / f"{DAY}.upload.json"

    sync, paper = sys.modules["daily_sync"], sys.modules["daily_paper"]
    for module in (delivery_host, sync, paper):
        monkeypatch.setattr(module, "PIN", "9" * 40)
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
    installed = home / ".config/trend-animals/daily_host.py"
    monkeypatch.setattr(delivery_host, "__file__", str(installed))
    monkeypatch.setattr(sys, "argv", [str(installed), "--manual-delivery"])

    def invoke(at):
        class Clock(datetime):
            @classmethod
            def now(cls, zone=None):
                return at.astimezone(zone)

        monkeypatch.setattr(delivery_host, "datetime", Clock)
        code = delivery_host.main()
        return code, json.loads(capsys.readouterr().out)

    return SimpleNamespace(
        home=home, root=root, boundary=boundary, first=first, state=state,
        upload=upload, verification=verification, invoke=invoke, reader=reader,
    )


def record_manual_delivery_round(case, at, symbol):
    text = f"登记虚构模拟成交 {symbol}"
    tab_record(case.home, "user", text, at)
    return manual_trade.record(case.root, case.home, {
        "action": "closed_round", "environment": "SIMULATE", "trade_day": DAY,
        "symbol": symbol, "group": "Verified board group", "discipline": "v3.3",
        "pnl": "20", "currency": "USDC", "return_base": "100",
        "source": {
            "session": NATIVE_SESSION, "cwd": str(case.root), "at": at.isoformat(),
            "text_sha256": sha256(text.encode()).hexdigest(),
        },
    }, at)["event_id"]


@pytest.mark.parametrize("authorized", [True, False])
def test_cross_pin_manual_display_waits_only_for_verified_pending_cold_refresh(
    manual_delivery_case, delivery_host, monkeypatch, authorized,
):
    from trend_v3.paper_report import refresh_report

    case = manual_delivery_case
    target = Path(case.first["path"])
    original = target.read_bytes()
    receipt = case.upload.read_bytes()
    stamp = PREOPEN + timedelta(seconds=600)
    sync = sys.modules["daily_sync"]
    simulate_cloud_eviction(sync, monkeypatch, target)
    if authorized:
        event = record_manual_delivery_round(case, stamp, "EXPERPUSDC")
        with pytest.raises(delivery_host.CloudDatalessError):
            delivery_host.host_sync_once(
                case.home, DAY, NATIVE_LAUNCH, stamp.timestamp(), manual_only=True,
            )
        assert b"EXPERPUSDC" in case.reader.read_bytes()
        pending = manual_trade.read_snapshot(case.root, DAY, stamp, delivery=True)
        assert pending["delivery"][event]["state"] == "pending"
        assert case.upload.read_bytes() == receipt
    else:
        store_manual_delivery_case_holding(case, stamp, "17")
        assert refresh_report(case.root, DAY, RELEASE, stamp) is not None
        assert case.reader.read_bytes() != original
    with pytest.raises(
        delivery_host.CloudDatalessError if authorized else sync.SyncDenied,
    ):
        delivery_host.host_sync_once(
            case.home, DAY, NATIVE_LAUNCH, stamp.timestamp() + 1,
        )
    assert target.read_bytes() == original
    if authorized:
        assert case.upload.read_bytes() == receipt
    else:
        assert json.loads(case.upload.read_bytes())["uploaded"] is False


@pytest.mark.parametrize("foreign_receipt", [False, True])
def test_manual_delivery_refreshes_same_launch_after_pin_switch(
    manual_delivery_case, delivery_host, monkeypatch, foreign_receipt,
):
    case = manual_delivery_case
    target = Path(case.first["path"])
    frozen = case.verification.read_bytes()
    original = target.read_bytes()
    original_notice = case.state / f"{DAY}.paper-handoff.json"
    notice = original_notice.read_bytes()
    at = PREOPEN + timedelta(seconds=600)
    event = record_manual_delivery_round(case, at, "EXPERPUSDC")
    before = delivery_host.host_sync_once(case.home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert before["uploaded"] and target.read_bytes() == original
    if foreign_receipt:
        private_input(case.state, case.upload.name, before | {"path": str(case.home)})
    code, result = case.invoke(at)
    assert code == 0 and result["uploaded"] and "manual_delivery" not in result
    assert result["path"] == str(target)
    html = target.read_text()
    assert "EXPERPUSDC" in html and "kelly-table-v10" in html
    assert '<table class="kelly-stats">' in html and "收益率 20.00%" in html
    assert case.verification.read_bytes() == frozen
    assert case.verification.with_name("reader-original.html").read_bytes() == original
    assert (result["release"], result["source_sha256"], result["revision"]) == (
        RELEASE, sha256(original).hexdigest(), "v02",
    )
    confirmed = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert confirmed["delivery"][event]["state"] == "verified"
    digest = sha256(target.read_bytes()).hexdigest()
    assert confirmed["delivery"][event]["digest"] == digest
    prior_stamp = 0 if foreign_receipt else PREOPEN.timestamp()
    assert json.loads(case.upload.read_bytes())["timestamp"] == prior_stamp
    assert original_notice.read_bytes() == notice and len(case.boundary.wakes) == 1
    info = json.loads(frozen)
    scope = {"date": DAY, "launch": NATIVE_LAUNCH, "id": NATIVE_SESSION}
    monkeypatch.setattr(paper_cli, "utc_now", lambda: at)
    with pytest.raises(ValueError, match="matching host planning notice"):
        paper_cli.verify_host_handoff(
            case.home, scope, info, json.loads(notice)["token"],
            fresh=True, execution=True,
        )

    at += timedelta(seconds=1)
    second = record_manual_delivery_round(case, at, "EXPERPUSDT")
    code, again = case.invoke(at)
    assert code == 0 and again["uploaded"] and again["timestamp"] == prior_stamp
    updated = target.read_bytes()
    assert updated != html.encode() and b"EXPERPUSDT" in updated
    confirmed = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert confirmed["delivery"][second]["digest"] == sha256(updated).hexdigest()
    assert case.invoke(at + timedelta(seconds=1))[0] == 0
    assert target.read_bytes() == updated and len(case.boundary.wakes) == 1


def test_manual_delivery_keeps_superseded_launch_bytes(
    manual_delivery_case,
):
    case = manual_delivery_case
    at = PREOPEN + timedelta(seconds=600)
    event = record_manual_delivery_round(case, at, "EXPERPUSDC")
    new_launch = "8" * 32
    for ending in ("launch", "deliveries"):
        path = case.state / f"{DAY}.{ending}.json"
        value = json.loads(path.read_bytes()) | {"launch": new_launch}
        if ending == "deliveries":
            value["prior_launches"] = [NATIVE_LAUNCH]
        private_input(case.state, path.name, value)
    original = Path(case.first["path"]).read_bytes()
    code, result = case.invoke(at)
    assert code == 2 and result["uploaded"] and result["manual_delivery"] == "pending"
    assert Path(result["path"]).read_bytes() == original == case.reader.read_bytes()
    assert len(case.boundary.wakes) == 1
    pending = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert pending["delivery"] == {event: {"state": "pending"}}


@pytest.mark.parametrize("foreign_receipt", [False, True])
@pytest.mark.parametrize(
    "interruption", ["upload_pending", "exchange_crash", "ordinary_retry"],
)
def test_manual_delivery_recovers_interrupted_same_launch_refresh(
    manual_delivery_case, delivery_host, monkeypatch, interruption, foreign_receipt,
):
    import multiprocessing

    case = manual_delivery_case
    target = Path(case.first["path"])
    original = target.read_bytes()
    at = PREOPEN + timedelta(seconds=600)
    event = record_manual_delivery_round(case, at, "EXPERPUSDC")
    if foreign_receipt:
        private_input(
            case.state, case.upload.name, case.first | {"path": str(case.home)},
        )
    if interruption == "exchange_crash":
        sync = sys.modules["daily_sync"]
        exchange = sync.exchange_files

        def crash_after_exchange(*args):
            exchange(*args)
            os._exit(23)

        with monkeypatch.context() as interrupted:
            interrupted.setattr(sync, "exchange_files", crash_after_exchange)
            process = multiprocessing.get_context("fork").Process(
                target=delivery_host.host_sync_once,
                args=(case.home, DAY, NATIVE_LAUNCH, at.timestamp()),
                kwargs={"manual_only": True},
            )
            process.start()
            try:
                process.join(15)
                assert process.exitcode == 23
            finally:
                if process.is_alive():
                    process.terminate()
                    process.join(5)
    else:
        case.boundary.uploaded = False
        code, pending = case.invoke(at)
        assert code == 2 and not pending["uploaded"]
        case.boundary.uploaded = True

    pending_bytes = target.read_bytes()
    assert pending_bytes != original and b"EXPERPUSDC" in pending_bytes
    pending = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert pending["delivery"] == {event: {"state": "pending"}}
    at += timedelta(seconds=1)
    expected_stamp = 0 if foreign_receipt else PREOPEN.timestamp()
    if interruption == "ordinary_retry":
        ordinary = delivery_host.host_sync_once(
            case.home, DAY, NATIVE_LAUNCH, at.timestamp(),
        )
        assert ordinary["uploaded"] and ordinary["timestamp"] == expected_stamp
        at += timedelta(seconds=1)
    code, result = case.invoke(at)
    assert code == 0 and result["uploaded"]
    assert result["timestamp"] == expected_stamp
    assert set(case.boundary.cloud.iterdir()) == {target}
    ordinary = delivery_host.host_sync_once(
        case.home, DAY, NATIVE_LAUNCH, (at + timedelta(seconds=1)).timestamp(),
    )
    assert ordinary["uploaded"] and target.read_bytes() == pending_bytes
    assert not (case.state / f"{DAY}.stage").exists()
    assert len(case.boundary.wakes) == 1
    confirmed = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert confirmed["delivery"][event]["digest"] == sha256(pending_bytes).hexdigest()


def test_manual_delivery_denies_journal_lost_at_display_lock(
    manual_delivery_case, monkeypatch,
):
    import fcntl

    case = manual_delivery_case
    target = Path(case.first["path"])
    original = target.read_bytes()
    manifest = case.verification.with_name("paper-display.json")
    original_manifest = manifest.read_bytes() if manifest.exists() else None
    at = PREOPEN + timedelta(seconds=600)
    record_manual_delivery_round(case, at, "EXPERPUSDC")
    journal = case.root / manual_trade.JOURNAL
    display_lock = case.verification.parent.parent.parent / ".paper-entry/display.lock"
    flock = fcntl.flock
    lock_seen = []

    def remove_journal_at_display_lock(fd, op):
        result = flock(fd, op)
        descriptor = fd if isinstance(fd, int) else fd.fileno()
        if display_lock.is_file() and os.path.samestat(
            os.fstat(descriptor), display_lock.stat(),
        ):
            if journal.exists():
                journal.rename(journal.with_suffix(".unavailable"))
                lock_seen.append(True)
        return result

    monkeypatch.setattr(fcntl, "flock", remove_journal_at_display_lock)
    code, result = case.invoke(at)
    assert lock_seen == [True]
    assert code == 2 and result["manual_delivery"] == "pending"
    assert target.read_bytes() == case.reader.read_bytes() == original
    assert (manifest.read_bytes() if manifest.exists() else None) == original_manifest


def store_manual_delivery_case_holding(case, at, quantity):
    path = case.root / "reports/_evidence/.paper-entry/state.sqlite3"
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with paper_entry.transaction(path) as store:
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            ("fictional-holding", at.isoformat(), json.dumps({
                "code": "US.EXHOLD", "market": "US", "product": "stock",
                "currency": "USD", "quantity": quantity, "average_entry": "20",
                "unrealized_pnl": "1", "attribution_verified": True,
                "as_of": at.isoformat(),
            })),
        )


def test_manual_delivery_confirmed_events_leave_existing_display_unchanged(
    manual_delivery_case,
):
    case = manual_delivery_case
    target = Path(case.first["path"])
    at = PREOPEN + timedelta(seconds=600)
    store_manual_delivery_case_holding(case, at - timedelta(seconds=1), "7")
    event = record_manual_delivery_round(case, at, "EXPERPUSDC")
    assert case.invoke(at)[0] == 0
    snapshot = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert snapshot["delivery"][event]["state"] == "verified"
    manifest = case.verification.with_name("paper-display.json")
    before = {path: (path.stat().st_ino, path.read_bytes())
              for path in (target, case.reader, manifest)}
    at += timedelta(seconds=1)
    store_manual_delivery_case_holding(case, at, "17")
    code, result = case.invoke(at)
    assert code == 0 and result["uploaded"]
    for path, expected in before.items():
        assert (path.stat().st_ino, path.read_bytes()) == expected, path.name


def test_older_release_denies_pending_ordinary_exchange_after_manual_refresh(
    manual_delivery_case, delivery_host, monkeypatch,
):
    case = manual_delivery_case
    sync = sys.modules["daily_sync"]
    paper = sys.modules["daily_paper"]
    target = Path(case.first["path"])
    at = PREOPEN + timedelta(seconds=600)
    store_manual_delivery_case_holding(case, at - timedelta(seconds=1), "7")
    record_manual_delivery_round(case, at, "EXPERPUSDC")
    assert case.invoke(at)[0] == 0
    manual_display = target.read_bytes()
    history = case.state / f"{DAY}.deliveries.json"
    assert json.loads(history.read_bytes())["entries"][0]["manual_refreshed"] is True

    for module in (delivery_host, sync, paper):
        monkeypatch.setattr(module, "PIN", RELEASE)
    at += timedelta(seconds=1)
    store_manual_delivery_case_holding(case, at, "17")
    case.boundary.uploaded = False
    pending = delivery_host.host_sync_once(
        case.home, DAY, NATIVE_LAUNCH, at.timestamp(),
    )
    assert not pending["uploaded"]
    assert target.read_bytes() != manual_display
    assert json.loads(history.read_bytes())["entries"][0]["status"] == "pending"

    for module in (delivery_host, sync, paper):
        monkeypatch.setattr(module, "PIN", "9" * 40)
    case.boundary.uploaded = True
    at += timedelta(seconds=1)
    with pytest.raises(sync.SyncDenied, match="interrupted older-release"):
        delivery_host.host_sync_once(case.home, DAY, NATIVE_LAUNCH, at.timestamp())
    entry = json.loads(history.read_bytes())["entries"][0]
    assert "manual_refreshed" not in entry and "preserved_confirmation" not in entry


def test_manual_delivery_does_not_replace_cloud_from_local_refresh(
    manual_delivery_case,
):
    from trend_v3.paper_report import refresh_report

    case = manual_delivery_case
    target = Path(case.first["path"])
    at = PREOPEN + timedelta(seconds=600)
    store_manual_delivery_case_holding(case, at - timedelta(seconds=1), "7")
    record_manual_delivery_round(case, at, "EXPERPUSDC")
    assert case.invoke(at)[0] == 0
    uploaded = target.read_bytes()
    at += timedelta(seconds=1)
    store_manual_delivery_case_holding(case, at, "17")
    assert refresh_report(case.root, DAY, RELEASE, at) is not None
    local = case.reader.read_bytes()
    assert local != uploaded and b"17 " in local

    code, _ = case.invoke(at)
    assert code == 2
    assert target.read_bytes() == uploaded
    assert case.reader.read_bytes() == local


def prepare_manual_delivery_next_edition(
    case, delivery_host, monkeypatch, previous_display,
):
    from trend_v3.manual_trade import manual_host_evidence

    at = PREOPEN + timedelta(seconds=600)
    event = record_manual_delivery_round(case, at, "EXPERPUSDC")
    assert case.invoke(at)[0] == 0
    first_receipt = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    first_receipt = first_receipt["delivery"][event]
    assert first_receipt["state"] == "verified" and first_receipt["revision"] == "v02"
    original = case.verification.with_name("reader-original.html").read_bytes()

    at += timedelta(seconds=1)
    _, info = versioned_edition(case.root, revision="v03", body=original)
    edition = case.verification.parent.with_name("v03")
    info["cutoff"] = at.isoformat()
    for field, filename in (
        ("projection_sha256", "reader-projection.json"),
        ("selection_sha256", "selection-evidence.json"),
    ):
        body = json.loads(case.verification.with_name(filename).read_bytes())
        body["cutoff"] = at.isoformat()
        path = private_input(edition, filename, body)
        info[field] = sha256(path.read_bytes()).hexdigest()
    private_input(edition, "report-verification.json", info)
    if previous_display == "automatic":
        store_manual_delivery_case_holding(case, at, "7")
    dirs = [(case.root / manual_trade.JOURNAL).parent, manual_host_evidence(case.root)]
    if previous_display == "missing":
        dirs.append(edition.parent.parent / ".paper-entry")
    for path in dirs:
        path.rename(path.with_name(path.name + "-unavailable"))
    try:
        with monkeypatch.context() as old:
            for module in (delivery_host, sys.modules["daily_sync"],
                           sys.modules["daily_paper"]):
                old.setattr(module, "PIN", RELEASE)
            edition_upload = delivery_host.host_sync_once(
                case.home, DAY, NATIVE_LAUNCH, at.timestamp(), manual_only=True,
            )
    finally:
        for path in dirs:
            path.with_name(path.name + "-unavailable").rename(path)
    assert edition_upload["uploaded"] and edition_upload["revision"] == "v03"
    manifest = edition / "paper-display.json"
    assert manifest.exists() == (previous_display == "automatic")
    if manifest.exists():
        assert "manual_events" not in json.loads(manifest.read_bytes())
    target = Path(edition_upload["path"])
    assert b"EXPERPUSDC" not in target.read_bytes()

    at += timedelta(seconds=1)
    if previous_display == "missing":
        store_manual_delivery_case_holding(case, at, "7")
    return event, at, target, manifest


@pytest.mark.parametrize("previous_display", ["missing", "automatic"])
def test_manual_delivery_covers_earlier_confirmed_event_in_new_edition(
    manual_delivery_case, delivery_host, monkeypatch, previous_display,
):
    case = manual_delivery_case
    event, at, target, manifest = prepare_manual_delivery_next_edition(
        case, delivery_host, monkeypatch, previous_display,
    )
    code, result = case.invoke(at)
    assert code == 0 and result["revision"] == "v03"
    delivered = target.read_bytes()
    assert b"EXPERPUSDC" in delivered and b"kelly-table-v10" in delivered
    evidence = json.loads(manifest.read_bytes())
    assert evidence["manual_events"] == [event]
    at += timedelta(seconds=1)
    store_manual_delivery_case_holding(case, at, "17")
    assert case.invoke(at)[0] == 0
    assert target.read_bytes() == case.reader.read_bytes() == delivered
    assert json.loads(manifest.read_bytes()) == evidence


@pytest.mark.parametrize("through_cli", [False, True])
def test_manual_delivery_rejects_valid_local_display_changed_before_copy(
    manual_delivery_case, delivery_host, monkeypatch, through_cli,
):
    from trend_v3.paper_report import refresh_report

    case = manual_delivery_case
    target = Path(case.first["path"])
    original = target.read_bytes()
    at = PREOPEN + timedelta(seconds=600)
    store_manual_delivery_case_holding(case, at - timedelta(seconds=1), "7")
    record_manual_delivery_round(case, at, "EXPERPUSDC")
    latest_report = delivery_host.latest_report
    digests = []

    def refresh_before_host_verification(*args, **kwargs):
        if not digests:
            digests.append(sha256(case.reader.read_bytes()).hexdigest())
            later = at + timedelta(seconds=1)
            store_manual_delivery_case_holding(case, later, "17")
            manifest = refresh_report(case.root, DAY, RELEASE, later)
            digests.append(manifest["display_sha256"])
        return latest_report(*args, **kwargs)

    monkeypatch.setattr(
        delivery_host, "latest_report", refresh_before_host_verification,
    )
    if through_cli:
        assert case.invoke(at)[0] == 2
    else:
        denied = sys.modules["daily_sync"].SyncDenied
        with pytest.raises(denied, match="manual display changed before publication"):
            delivery_host.host_sync_once(
                case.home, DAY, NATIVE_LAUNCH, at.timestamp(), manual_only=True,
            )
    assert len(digests) == 2 and digests[0] != digests[1]
    assert sha256(case.reader.read_bytes()).hexdigest() == digests[1]
    assert target.read_bytes() == original


def crash_manual_delivery_case(case, delivery_host, at):
    import multiprocessing

    process = multiprocessing.get_context("fork").Process(
        target=delivery_host.host_sync_once,
        args=(case.home, DAY, NATIVE_LAUNCH, at.timestamp()),
        kwargs={"manual_only": True},
    )
    process.start()
    try:
        process.join(15)
        assert process.exitcode == 23
    finally:
        if process.is_alive():
            process.terminate()
            process.join(5)


@pytest.mark.parametrize("through_cli", [False, True])
@pytest.mark.parametrize("interruption", ["upload_pending", "exchange_crash"])
@pytest.mark.parametrize("uploaded", [False, True])
@pytest.mark.parametrize("foreign_field", ["path", "launch"])
def test_manual_refresh_recovery_does_not_restore_authority_from_foreign_receipt(
    manual_delivery_case, delivery_host, monkeypatch, through_cli, interruption,
    uploaded, foreign_field,
):
    case = manual_delivery_case
    target = Path(case.first["path"])
    at = PREOPEN + timedelta(seconds=600)
    record_manual_delivery_round(case, at, "EXPERPUSDC")
    if interruption == "exchange_crash":
        sync = sys.modules["daily_sync"]
        exchange = sync.exchange_files

        def crash_after_exchange(*args):
            exchange(*args)
            os._exit(23)

        with monkeypatch.context() as interrupted:
            interrupted.setattr(sync, "exchange_files", crash_after_exchange)
            crash_manual_delivery_case(case, delivery_host, at)
    if interruption == "upload_pending" or not through_cli:
        # An ordinary sync can finish an upload once the staged exchange has
        # been reconciled by manual delivery.
        case.boundary.uploaded = False
        assert case.invoke(at)[0] == 2
        case.boundary.uploaded = True

    history = json.loads((case.state / f"{DAY}.deliveries.json").read_bytes())
    pending = history.get("staging") or history["entries"][0]
    assert pending["preserved_confirmation"] == PREOPEN.timestamp()
    swapped = target.read_bytes()
    assert b"EXPERPUSDC" in swapped
    foreign = case.first | {"uploaded": uploaded, "sha256": sha256(swapped).hexdigest()}
    foreign[foreign_field] = (
        "/synthetic/foreign.html" if foreign_field == "path" else "8" * 32
    )
    private_input(case.state, case.upload.name, foreign)

    at += timedelta(seconds=1)
    if through_cli:
        code, result = case.invoke(at)
        assert code == 0
    else:
        result = delivery_host.host_sync_once(
            case.home, DAY, NATIVE_LAUNCH, at.timestamp(),
        )
    assert result["uploaded"] and result["timestamp"] == 0
    assert target.read_bytes() == swapped


@pytest.mark.parametrize("through_cli", [False, True])
def test_manual_refresh_recovers_crash_after_uploaded_history_before_receipt(
    manual_delivery_case, delivery_host, monkeypatch, through_cli,
):
    case = manual_delivery_case
    target = Path(case.first["path"])
    at = PREOPEN + timedelta(seconds=600)
    record_manual_delivery_round(case, at, "EXPERPUSDC")
    save_history = delivery_host.save_history

    def crash_after_uploaded_history(home, history):
        save_history(home, history)
        [entry] = history["entries"]
        if entry["status"] == "uploaded" and entry["sha256"] != case.first["sha256"]:
            os._exit(23)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(delivery_host, "save_history", crash_after_uploaded_history)
        crash_manual_delivery_case(case, delivery_host, at)
    path = case.state / f"{DAY}.deliveries.json"
    [interrupted_entry] = json.loads(path.read_bytes())["entries"]
    assert interrupted_entry["status"] == "uploaded"
    assert json.loads(case.upload.read_bytes())["uploaded"] is False
    swapped = target.read_bytes()
    assert b"EXPERPUSDC" in swapped

    at += timedelta(seconds=1)
    if through_cli:
        code, result = case.invoke(at)
        assert code == 0
    else:
        result = delivery_host.host_sync_once(
            case.home, DAY, NATIVE_LAUNCH, at.timestamp(),
        )
    assert result["uploaded"] and result["timestamp"] == PREOPEN.timestamp()
    assert interrupted_entry["preserved_confirmation"] == PREOPEN.timestamp()
    assert json.loads(case.upload.read_bytes())["timestamp"] == PREOPEN.timestamp()
    assert "preserved_confirmation" not in json.loads(path.read_bytes())["entries"][0]
    assert target.read_bytes() == swapped
    assert len(case.boundary.wakes) == 1


@pytest.mark.parametrize("foreign_field", ["path", "launch"])
def test_manual_exchange_recovery_ignores_generic_error_after_foreign_receipt(
    manual_delivery_case, delivery_host, monkeypatch, foreign_field,
):
    case = manual_delivery_case
    at = PREOPEN + timedelta(seconds=600)
    record_manual_delivery_round(case, at, "EXPERPUSDC")
    sync = sys.modules["daily_sync"]
    exchange = sync.exchange_files

    def crash_after_exchange(*args):
        exchange(*args)
        os._exit(23)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(sync, "exchange_files", crash_after_exchange)
        crash_manual_delivery_case(case, delivery_host, at)
    history = json.loads((case.state / f"{DAY}.deliveries.json").read_bytes())
    assert history["staging"]["preserved_confirmation"] == PREOPEN.timestamp()
    foreign = case.first | {"uploaded": False}
    foreign[foreign_field] = (
        "/synthetic/foreign.html" if foreign_field == "path" else "8" * 32
    )
    private_input(case.state, case.upload.name, foreign)

    at += timedelta(seconds=1)
    with pytest.raises(sync.SyncDenied, match="interrupted older-release"):
        delivery_host.host_sync_once(case.home, DAY, NATIVE_LAUNCH, at.timestamp())
    assert json.loads(case.upload.read_bytes()) == {
        "day": DAY, "launch": NATIVE_LAUNCH, "uploaded": False,
        "timestamp": at.timestamp(),
    }

    code, result = case.invoke(at + timedelta(seconds=1))
    assert code == 0 and result["uploaded"] and result["timestamp"] == 0
    assert "manual_refresh_exchange" not in json.loads(case.upload.read_bytes())


def test_manual_delivery_retries_rendered_but_unstaged_new_edition(
    manual_delivery_case, delivery_host, monkeypatch,
):
    case = manual_delivery_case
    event, at, target, manifest = prepare_manual_delivery_next_edition(
        case, delivery_host, monkeypatch, "missing",
    )
    uploaded = target.read_bytes()

    def stop_before_copy(_copier):
        os._exit(23)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(
            delivery_host.VersionedCopy, "copy_verified", stop_before_copy,
        )
        crash_manual_delivery_case(case, delivery_host, at)
    history_path = case.state / f"{DAY}.deliveries.json"
    assert "staging" not in json.loads(history_path.read_bytes())
    assert json.loads(manifest.read_bytes())["manual_events"] == [event]
    assert b"EXPERPUSDC" in case.reader.read_bytes()
    assert target.read_bytes() == uploaded

    code, result = case.invoke(at + timedelta(seconds=1))
    assert code == 0 and result["uploaded"]
    assert b"EXPERPUSDC" in target.read_bytes()
    entry = json.loads(history_path.read_bytes())["entries"][-1]
    assert entry["revision"] == "v03" and entry["manual_events"] == [event]


def interrupt_manual_delivery_case(case, delivery_host, monkeypatch, at, interruption):
    if interruption == "exchange_crash":
        sync = sys.modules["daily_sync"]
        exchange = sync.exchange_files

        def stop_after_exchange(*args):
            exchange(*args)
            os._exit(23)

        with monkeypatch.context() as interrupted:
            interrupted.setattr(sync, "exchange_files", stop_after_exchange)
            crash_manual_delivery_case(case, delivery_host, at)
    else:
        case.boundary.uploaded = False
        code, pending = case.invoke(at)
        assert code == 2 and not pending["uploaded"]
        case.boundary.uploaded = True


@pytest.mark.parametrize("interruption", ["upload_pending", "exchange_crash"])
@pytest.mark.parametrize("local_change", ["automatic", "unchanged", "new_manual"])
def test_manual_delivery_recovers_only_authorized_pending_display(
    manual_delivery_case, delivery_host, monkeypatch, interruption, local_change,
):
    from trend_v3.paper_report import refresh_report

    case = manual_delivery_case
    event, at, target, _ = prepare_manual_delivery_next_edition(
        case, delivery_host, monkeypatch, "missing",
    )
    interrupt_manual_delivery_case(case, delivery_host, monkeypatch, at, interruption)
    pending_bytes = target.read_bytes()
    assert b"EXPERPUSDC" in pending_bytes

    at += timedelta(seconds=1)
    events = [event]
    if local_change == "automatic":
        store_manual_delivery_case_holding(case, at, "17")
        assert refresh_report(case.root, DAY, RELEASE, at) is not None
        assert case.reader.read_bytes() != pending_bytes
    elif local_change == "new_manual":
        events.append(record_manual_delivery_round(case, at, "EXPERPUSDT"))

    code, result = case.invoke(at)
    if local_change == "automatic":
        assert code == 2
        assert target.read_bytes() == pending_bytes
    else:
        assert code == 0 and result["uploaded"]
        assert target.read_bytes() == case.reader.read_bytes()
        assert (b"EXPERPUSDT" in target.read_bytes()) == (local_change == "new_manual")
    history = json.loads((case.state / f"{DAY}.deliveries.json").read_bytes())
    if local_change == "automatic" and interruption == "exchange_crash":
        assert history["staging"]["manual_events"] == events
    else:
        assert history["entries"][-1]["manual_events"] == events


@pytest.mark.parametrize("interruption", ["upload_pending", "exchange_crash"])
@pytest.mark.parametrize("local_change", ["automatic", "unchanged", "new_manual"])
def test_manual_first_delivery_recovers_only_authorized_pending_display(
    manual_delivery_case, delivery_host, monkeypatch, interruption, local_change,
):
    from trend_v3.paper_report import refresh_report

    case = manual_delivery_case
    target = Path(case.first["path"])
    at = PREOPEN + timedelta(seconds=600)
    store_manual_delivery_case_holding(case, at - timedelta(seconds=1), "7")
    event = record_manual_delivery_round(case, at, "EXPERPUSDC")
    interrupt_manual_delivery_case(case, delivery_host, monkeypatch, at, interruption)
    pending_bytes = target.read_bytes()
    assert b"EXPERPUSDC" in pending_bytes
    snapshot = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert snapshot["delivery"] == {event: {"state": "pending"}}

    at += timedelta(seconds=1)
    if local_change == "automatic":
        store_manual_delivery_case_holding(case, at, "17")
        refreshed = refresh_report(case.root, DAY, RELEASE, at)
        assert refreshed["manual_events"] == [event]
        assert case.reader.read_bytes() != pending_bytes
    elif local_change == "new_manual":
        second = record_manual_delivery_round(case, at, "EXPERPUSDT")

    code, result = case.invoke(at)
    if local_change == "automatic":
        assert code == 2 and target.read_bytes() == pending_bytes
    else:
        assert code == 0 and result["uploaded"]
        assert target.read_bytes() == case.reader.read_bytes()
        snapshot = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
        assert snapshot["delivery"][event]["state"] == "verified"
        if local_change == "new_manual":
            assert b"EXPERPUSDT" in target.read_bytes()
            assert snapshot["delivery"][second]["state"] == "verified"
        else:
            assert target.read_bytes() == pending_bytes


@pytest.mark.parametrize("cloud_covers_event", [False, True])
def test_manual_delivery_keeps_legacy_cloud_unless_missing_coverage_is_proven(
    manual_delivery_case, delivery_host, monkeypatch, cloud_covers_event,
):
    from trend_v3.paper_report import refresh_report

    case = manual_delivery_case
    event, at, target, manifest = prepare_manual_delivery_next_edition(
        case, delivery_host, monkeypatch, "automatic",
    )
    if cloud_covers_event:
        assert case.invoke(at)[0] == 0
    uploaded = target.read_bytes()
    assert (b"EXPERPUSDC" in uploaded) == cloud_covers_event
    history_path = case.state / f"{DAY}.deliveries.json"
    history = json.loads(history_path.read_bytes())
    entry = history["entries"][-1]
    assert entry["revision"] == "v03"
    del entry["manual_events"]
    private_input(case.state, history_path.name, history)

    at += timedelta(seconds=1)
    if cloud_covers_event:
        store_manual_delivery_case_holding(case, at, "17")
        assert refresh_report(case.root, DAY, RELEASE, at)["manual_events"] == [event]
        assert case.reader.read_bytes() != uploaded
    else:
        evidence = json.loads(manifest.read_bytes())
        assert not evidence.get("manual_events")
        assert evidence["display_sha256"] == sha256(uploaded).hexdigest()
        assert case.reader.read_bytes() == uploaded
    snapshot = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert snapshot["delivery"][event]["revision"] == "v02"

    code, result = case.invoke(at)
    if cloud_covers_event:
        assert code == 2 and target.read_bytes() == uploaded
        entry = json.loads(history_path.read_bytes())["entries"][-1]
        assert "manual_events" not in entry
    else:
        assert code == 0 and result["uploaded"]
        assert b"EXPERPUSDC" in target.read_bytes()


def test_ordinary_decline_preserves_genuine_manual_exchange_receipt(
    manual_delivery_case, delivery_host, monkeypatch,
):
    case = manual_delivery_case
    at = PREOPEN + timedelta(seconds=600)
    record_manual_delivery_round(case, at, "EXPERPUSDC")
    interrupt_manual_delivery_case(
        case, delivery_host, monkeypatch, at, "exchange_crash",
    )
    genuine = case.upload.read_bytes()
    assert json.loads(genuine)["manual_refresh_exchange"]["basename"] == f"{DAY}.html"

    at += timedelta(seconds=1)
    sync = sys.modules["daily_sync"]
    with pytest.raises(sync.SyncDenied, match="interrupted older-release"):
        delivery_host.host_sync_once(case.home, DAY, NATIVE_LAUNCH, at.timestamp())
    after_decline = case.upload.read_bytes()
    status = json.loads((case.state / f"{DAY}.host-status.json").read_bytes())
    assert status["status"] == "denied"

    code, result = case.invoke(at + timedelta(seconds=1))
    assert code == 0 and result["uploaded"]
    assert result["timestamp"] == PREOPEN.timestamp()
    assert after_decline == genuine


def test_manual_delivery_leaves_legacy_edition_pending_without_coverage_proof(
    manual_delivery_case, delivery_host, monkeypatch,
):
    case = manual_delivery_case
    event, at, target, manifest = prepare_manual_delivery_next_edition(
        case, delivery_host, monkeypatch, "missing",
    )
    original = target.read_bytes()
    assert not manifest.exists() and b"EXPERPUSDC" not in original
    history_path = case.state / f"{DAY}.deliveries.json"
    history = json.loads(history_path.read_bytes())
    del history["entries"][-1]["manual_events"]
    private_input(case.state, history_path.name, history)

    for retry_at in (at, at + timedelta(seconds=1)):
        code, result = case.invoke(retry_at)
        assert code == 2 and result["uploaded"]
        assert result["manual_delivery"] == "pending"
        assert target.read_bytes() == case.reader.read_bytes() == original
        assert not manifest.exists()
        entry = json.loads(history_path.read_bytes())["entries"][-1]
        assert entry["revision"] == "v03" and "manual_events" not in entry
        snapshot = manual_trade.read_snapshot(case.root, DAY, retry_at, delivery=True)
        assert snapshot["delivery"][event]["revision"] == "v02"


def test_manual_delivery_keeps_legacy_edition_with_verified_cloud_coverage(
    manual_delivery_case, delivery_host, monkeypatch,
):
    case = manual_delivery_case
    event, at, target, manifest = prepare_manual_delivery_next_edition(
        case, delivery_host, monkeypatch, "automatic",
    )
    assert case.invoke(at)[0] == 0
    uploaded = target.read_bytes()
    evidence = manifest.read_bytes()
    assert json.loads(evidence)["manual_events"] == [event]
    history_path = case.state / f"{DAY}.deliveries.json"
    history = json.loads(history_path.read_bytes())
    del history["entries"][-1]["manual_events"]
    private_input(case.state, history_path.name, history)

    code, result = case.invoke(at + timedelta(seconds=1))
    assert code == 0 and result["uploaded"]
    assert target.read_bytes() == case.reader.read_bytes() == uploaded
    assert manifest.read_bytes() == evidence


@pytest.mark.parametrize("scenario", ["first_delivery", "earlier_edition"])
@pytest.mark.parametrize("damage", ["none", "reader", "manifest"])
def test_manual_delivery_recovers_interrupted_manifest_reader_pair(
    manual_delivery_case, delivery_host, monkeypatch, scenario, damage,
):
    from trend_v3 import paper_report

    case = manual_delivery_case
    if scenario == "first_delivery":
        at = PREOPEN + timedelta(seconds=600)
        event = record_manual_delivery_round(case, at, "EXPERPUSDC")
        target = Path(case.first["path"])
        verification = case.verification
        manifest = verification.with_name("paper-display.json")
    else:
        event, at, target, manifest = prepare_manual_delivery_next_edition(
            case, delivery_host, monkeypatch, "automatic",
        )
        verification = manifest.with_name("report-verification.json")
    prior_reader = target.read_bytes()
    assert b"EXPERPUSDC" not in prior_reader
    atomic_private = paper_report.atomic_private

    def stop_after_manifest(path, raw):
        atomic_private(path, raw)
        if path == manifest:
            os._exit(23)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(paper_report, "atomic_private", stop_after_manifest)
        crash_manual_delivery_case(case, delivery_host, at)
    info = json.loads(verification.read_bytes())
    manifest_data = json.loads(manifest.read_bytes())
    assert manifest_data["manual_events"] == [event]
    assert manifest_data["display_sha256"] != sha256(prior_reader).hexdigest()
    assert case.reader.read_bytes() == target.read_bytes() == prior_reader
    if damage == "reader":
        atomic_private(case.reader, b"synthetic tampered reader")
    elif damage == "manifest":
        private_input(manifest.parent, manifest.name, manifest_data | {
            "display_sha256": "a" * 64,
        })
    interrupted_pair = case.reader.read_bytes(), manifest.read_bytes()

    at += timedelta(seconds=1)
    code, result = case.invoke(at)
    if damage != "none":
        assert code == 2 and target.read_bytes() == prior_reader
        assert (case.reader.read_bytes(), manifest.read_bytes()) == interrupted_pair
        return
    assert code == 0 and result["uploaded"]
    assert b"EXPERPUSDC" in target.read_bytes()
    assert target.read_bytes() == case.reader.read_bytes()
    assert target.read_bytes() == paper_report.verified_display(case.root, info)
    snapshot = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert snapshot["delivery"][event]["state"] == "verified"
    assert snapshot["delivery"][event]["revision"] == "v02"
    history = json.loads((case.state / f"{DAY}.deliveries.json").read_bytes())
    assert history["entries"][-1]["manual_events"] == [event]


def test_manual_delivery_denies_incomplete_pair_when_cloud_already_covers_event(
    manual_delivery_case, monkeypatch,
):
    from trend_v3 import paper_report

    case = manual_delivery_case
    target = Path(case.first["path"])
    at = PREOPEN + timedelta(seconds=600)
    store_manual_delivery_case_holding(case, at - timedelta(seconds=1), "7")
    event = record_manual_delivery_round(case, at, "EXPERPUSDC")
    assert case.invoke(at)[0] == 0
    uploaded = target.read_bytes()
    manifest = case.verification.with_name("paper-display.json")
    at += timedelta(seconds=1)
    store_manual_delivery_case_holding(case, at, "17")
    atomic_private = paper_report.atomic_private

    def stop_after_manifest(path, raw):
        atomic_private(path, raw)
        if path == manifest:
            raise OSError("synthetic interruption after manifest")

    with monkeypatch.context() as interrupted:
        interrupted.setattr(paper_report, "atomic_private", stop_after_manifest)
        with pytest.raises(OSError, match="synthetic interruption"):
            paper_report.refresh_report(case.root, DAY, RELEASE, at)
    before = manifest.read_bytes()
    manifest_data = json.loads(before)
    assert manifest_data["manual_events"] == [event]
    assert manifest_data["display_sha256"] != sha256(uploaded).hexdigest()
    assert case.reader.read_bytes() == uploaded

    code, _ = case.invoke(at + timedelta(seconds=1))
    assert code == 2
    assert target.read_bytes() == case.reader.read_bytes() == uploaded
    assert manifest.read_bytes() == before


@pytest.mark.parametrize("new_manual_event", [False, True])
def test_manual_delivery_keeps_legacy_coverage_after_render_before_staging(
    manual_delivery_case, delivery_host, monkeypatch, new_manual_event,
):
    case = manual_delivery_case
    event, at, target, manifest = prepare_manual_delivery_next_edition(
        case, delivery_host, monkeypatch, "automatic",
    )
    old_cloud = target.read_bytes()
    prior = json.loads(manifest.read_bytes())
    assert prior["display_sha256"] == sha256(old_cloud).hexdigest()
    assert not prior.get("manual_events")
    history_path = case.state / f"{DAY}.deliveries.json"
    history = json.loads(history_path.read_bytes())
    del history["entries"][-1]["manual_events"]
    private_input(case.state, history_path.name, history)
    events = [event]
    if new_manual_event:
        events.append(record_manual_delivery_round(case, at, "EXPERPUSDT"))

    def stop_before_copy(_copier):
        os._exit(23)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(
            delivery_host.VersionedCopy, "copy_verified", stop_before_copy,
        )
        crash_manual_delivery_case(case, delivery_host, at)
    interrupted_history = json.loads(history_path.read_bytes())
    assert "staging" not in interrupted_history
    assert json.loads(manifest.read_bytes())["manual_events"] == events
    assert b"EXPERPUSDC" in case.reader.read_bytes()
    assert target.read_bytes() == old_cloud

    code, result = case.invoke(at + timedelta(seconds=1))
    assert code == 0 and result["uploaded"]
    assert interrupted_history["entries"][-1]["manual_events"] == []
    assert b"EXPERPUSDC" in target.read_bytes()
    assert (b"EXPERPUSDT" in target.read_bytes()) == new_manual_event
    entry = json.loads(history_path.read_bytes())["entries"][-1]
    assert entry["revision"] == "v03" and entry["manual_events"] == events


def test_manual_delivery_ignores_unvalidated_legacy_kelly_event_ids(
    manual_delivery_case, delivery_host, monkeypatch,
):
    from trend_v3 import paper_report

    case = manual_delivery_case
    event, at, target, manifest_path = prepare_manual_delivery_next_edition(
        case, delivery_host, monkeypatch, "automatic",
    )
    info = json.loads(manifest_path.with_name("report-verification.json").read_bytes())
    original = manifest_path.with_name("reader-original.html").read_bytes()
    historical = paper_report.display_bytes(
        original, None, DAY, "v03", presentation=paper_report.KELLY_PRESENTATION,
    )
    manifest = {
        "report_date": DAY, "revision": "v03", "source": info["source"],
        "source_sha256": info["report_sha256"],
        "display_sha256": sha256(historical).hexdigest(),
        "as_of": at.isoformat(), "presentation": paper_report.KELLY_PRESENTATION,
    }
    assert (
        paper_report.verified_display(case.root, info, manifest=manifest) == historical
    )
    paper_report.atomic_private(case.reader, historical)
    private_input(manifest_path.parent, manifest_path.name, manifest)
    sync, paper = sys.modules["daily_sync"], sys.modules["daily_paper"]
    with monkeypatch.context() as old_host:
        for module in (delivery_host, sync, paper):
            old_host.setattr(module, "PIN", RELEASE)
        old_host.setattr(delivery_host, "refresh_display", lambda *_: manifest)
        delivered = delivery_host.host_sync_once(
            case.home, DAY, NATIVE_LAUNCH, at.timestamp(), manual_only=True,
        )
    assert delivered["uploaded"] and target.read_bytes() == historical
    assert b"EXPERPUSDC" not in historical

    history_path = case.state / f"{DAY}.deliveries.json"
    history = json.loads(history_path.read_bytes())
    del history["entries"][-1]["manual_events"]
    private_input(case.state, history_path.name, history)
    manifest["manual_events"] = [event]
    private_input(manifest_path.parent, manifest_path.name, manifest)
    # The historical verifier authenticates the rendered bytes without
    # authenticating the unexpected manual field.
    assert (
        paper_report.verified_display(case.root, info, manifest=manifest) == historical
    )
    snapshot = manual_trade.read_snapshot(case.root, DAY, at, delivery=True)
    assert snapshot["delivery"][event]["revision"] == "v02"

    code, result = case.invoke(at + timedelta(seconds=1))
    assert code == 0 and result["uploaded"]
    assert b"EXPERPUSDC" in target.read_bytes()
    assert b"kelly-table-v10" in target.read_bytes()
    entry = json.loads(history_path.read_bytes())["entries"][-1]
    assert entry["manual_events"] == [event]


def test_threshold_opening_without_parent_board_stops_before_broker(tmp_path):
    cutoff = f"{DEC8}T09:35:00+08:00"
    projection, selection, info = dec8_bridge(
        tmp_path,
        [
            (
                LAODENG,
                83,
                "green",
                [
                    (
                        "600566.SH",
                        "济川药业",
                        85,
                        "热",
                        "stock",
                        ["温转热"],
                        "qualified",
                    ),
                ],
            ),
        ],
        cutoff=cutoff,
    )
    projection["collection"].pop("parent_board")
    [row] = paper_facts.retained_bridge(
        projection, selection, info, tmp_path, for_paper=True
    )
    sdk = BridgeOpenD()
    sdk.snapshot_time = f"{DEC8} 09:38:00"
    config = paper_settings()
    config["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    broker = FutuPaperBroker(config, sdk=sdk)
    [result] = paper_facts.preflight_observations(
        [row],
        projection,
        selection,
        tmp_path,
        broker,
        datetime.fromisoformat(f"{DEC8}T09:38:00+08:00"),
        allow_late=True,
    ).values()
    assert result.get("reason") == "parent_market_data_unverified"
    assert sdk.calls == sdk.quote_calls == []
    del projection["collection"]["target_evidence"]["CN"]
    assert (
        paper_evidence.parent_class_entry_gap(
            projection,
            row,
        )
        == "market_calendar_unverified"
    )


@pytest.mark.parametrize(
    ("case", "reason"),
    [
        ("missing-row-date", "parent_market_data_unverified"),
        ("missing-strength", "parent_class_strength_ineligible"),
        ("invalid-historical-strength", "parent_class_strength_ineligible"),
        ("unverified-row", "parent_market_data_unverified"),
        ("late-row", "parent_market_data_unverified"),
        ("wrong-row-version", "parent_market_data_unverified"),
        ("no-named-calendar", "parent_market_data_unverified"),
    ],
)
def test_threshold_parent_requires_verified_row_specific_evidence(case, reason):
    projection, _ = report("ABC")
    [group] = projection["long"]
    projection.update(selection_mode="threshold-v1", cutoff=f"{DAY}T08:30:00+08:00")
    parent = {
        "name": group["name"],
        "row_date": DATA_DAY,
        "strength": 85,
        "temperature": "温",
    }
    board = {
        "state": "verified",
        "source": "fixture financial board",
        "version": projection["board_version"],
        "groups": [parent],
        "data_date": DATA_DAY,
        "temperature_schema": 1,
        "observed_at": f"{DAY}T08:00:00+08:00",
    }
    projection["collection"]["parent_board"] = board
    row = {
        "group": group["name"],
        "direction": "long",
        "market": "US",
        "target_day": DATA_DAY,
    }
    assert paper_evidence.parent_class_entry_gap(projection, row) is None
    if case == "missing-row-date":
        del parent["row_date"]
    elif case == "missing-strength":
        del parent["strength"]
        group["board_strength"] = "invalid"
    elif case == "invalid-historical-strength":
        del parent["strength"]
        del board["temperature_schema"]
        group["board_strength"] = 101
    elif case == "unverified-row":
        parent["state"] = "unknown"
    elif case == "late-row":
        parent["observed_at"] = f"{DAY}T08:31:00+08:00"
    elif case == "wrong-row-version":
        parent["version"] = "unbound"
    elif case == "no-named-calendar":
        parent["market"] = "HK"
    assert paper_evidence.parent_class_entry_gap(projection, row) == reason


@pytest.mark.parametrize("member_market", ["CRYPTO", "加密币"])
def test_crypto_preflight_resolves_alias_and_rejects_conflicting_calendars(
    tmp_path,
    member_market,
):
    from trend_v3.market_calendars import builtin_applicability

    _, _, now, edition, selection = frozen_bridge(
        tmp_path,
        [("BTC-USD", "CRYPTO", "qualified")],
        late=True,
    )
    projection = json.loads((edition / "reader-projection.json").read_bytes())
    collection = projection["collection"]
    builtins = builtin_applicability(DAY)
    collection["targets"] = {"加密币": DATA_DAY, "HK": DATA_DAY}
    collection["target_evidence"] = {
        "加密币": builtins["target_evidence"]["加密币"],
        "HK": None,
    }
    [native_row] = selection["daily_bridge"]["observations"]
    row = native_row | {"market": member_market}

    def reason():
        [result] = paper_facts.preflight_observations(
            [row],
            projection,
            selection,
            edition.parents[1],
            None,
            now,
            allow_late=True,
        ).values()
        return result.get("reason")

    assert reason() == "manual_crypto_preflight_required"
    earlier = "2026-11-20"
    collection["targets"]["CRYPTO"] = earlier
    collection["target_evidence"]["CRYPTO"] = {
        "kind": "equity",
        "state": "verified",
        "source": "fixture alternate calendar",
        "report_date": DAY,
        "basis_date": DATA_DAY,
        "sessions": [earlier],
        "covered_through": DATA_DAY,
    }
    assert reason() == "market_calendar_unverified"
    assert paper_evidence.target(collection, "HK", paper_evidence.day(DAY)) is None


def test_historical_temperature_board_gates_openings_before_routes(tmp_path):
    projection, _ = report("ABC")
    [group] = projection["long"]
    parent = {
        "name": group["name"],
        "strength": 85,
        "temperature": "平",
        "row_date": DATA_DAY,
    }
    projection.update(selection_mode="threshold-v1", cutoff=f"{DAY}T08:30:00+08:00")
    projection["collection"]["parent_board"] = {
        "state": "verified",
        "complete": True,
        "source": "fixture parent board",
        "data_date": DATA_DAY,
        "version": "v1",
        "row_count": 1,
        "groups": [parent],
        "temperature_schema": 1,
        "observed_at": f"{DAY}T08:00:00+08:00",
    }
    root, _, _ = daily_files(tmp_path, projection)
    evidence = root / "reports/_evidence"
    edition = evidence / DAY / "v02"
    selection = json.loads((edition / "selection-evidence.json").read_bytes())
    info = json.loads((edition / "report-verification.json").read_bytes())
    sdk = PlanningOpenD()
    broker = FutuPaperBroker(paper_settings(), sdk=sdk)

    def produce():
        report_data, route_facts = paper_facts.produce(
            projection,
            selection,
            info,
            evidence,
            broker,
            PREOPEN,
        )
        return report_data, route_facts

    blocked_report, blocked_facts = produce()
    assert blocked_facts["gaps"] == {
        "/long/0/direct/0": "parent_class_temperature_ineligible"
    }
    blocked, skipped = paper_evidence.candidates(blocked_report, blocked_facts)
    assert blocked == []
    assert {"code": "ABC", "reason": "parent_class_temperature_ineligible"} in skipped
    assert sdk.calls == sdk.quote_calls == []

    parent["temperature"] = "温"
    verified_report, verified_facts = produce()
    candidates, _ = paper_evidence.candidates(verified_report, verified_facts)
    assert [candidate["code"] for candidate in candidates] == ["US.ABC"]
    assert sdk.quote_calls

    # A caller with previously built route facts must still recheck the current parent.
    verified_report["collection"]["parent_board"]["groups"][0]["temperature"] = "平"
    blocked, skipped = paper_evidence.candidates(verified_report, verified_facts)
    assert blocked == []
    assert {"code": "ABC", "reason": "parent_class_temperature_ineligible"} in skipped


@pytest.mark.parametrize(
    "invalid",
    [{"signals": None}, {"signals": "龙头已死"},
     {"signals": ["龙头已死"], "labels": ["平转热"]}],
    ids=["unreadable", "string", "conflict"],
)
@pytest.mark.parametrize("stage", ["produce", "candidates"])
def test_temperatureless_parent_signals_gate_both_paper_paths(tmp_path, invalid, stage):
    report_data, _ = report("ABC")
    [group] = report_data["long"]
    parent = {"name": group["name"], "strength": 85, "row_date": DATA_DAY}
    report_data.update(selection_mode="threshold-v1", cutoff=f"{DAY}T08:30+08:00")
    report_data["collection"]["parent_board"] = {
        "state": "verified", "complete": True, "source": "fixture parent board",
        "data_date": DATA_DAY, "version": "v1", "row_count": 1, "groups": [parent],
        "observed_at": f"{DAY}T08:00+08:00",
    }
    root, _, _ = daily_files(tmp_path, report_data)
    evidence = root / "reports/_evidence"
    edition = evidence / DAY / "v02"
    selection = json.loads((edition / "selection-evidence.json").read_bytes())
    info = json.loads((edition / "report-verification.json").read_bytes())
    sdk = PlanningOpenD()
    broker = FutuPaperBroker(paper_settings(), sdk=sdk)

    def produce():
        return paper_facts.produce(
            report_data, selection, info, evidence, broker, PREOPEN,
        )

    for signals in ({}, {"signals": []}):
        parent.update(signals)
        clean, facts = produce()
        allowed, _ = paper_evidence.candidates(clean, facts)
        assert [row["code"] for row in allowed] == ["US.ABC"]

    expected = "parent_class_temperature_unverified"
    if stage == "produce":
        parent.update(invalid)
        sdk.calls.clear()
        sdk.quote_calls.clear()
        denied, gaps = produce()
        assert gaps["gaps"] == {"/long/0/direct/0": expected}
        assert sdk.calls == sdk.quote_calls == []
    else:
        denied, gaps = clean, facts
        denied["collection"]["parent_board"]["groups"][0].update(invalid)
    blocked, skipped = paper_evidence.candidates(denied, gaps)
    assert blocked == []
    assert {"code": "ABC", "reason": expected} in skipped


def test_flat_leader_dead_btc_parent_allows_crypto_perpetual_candidates():
    from trend_v3.market_calendars import builtin_applicability

    codes = ("SOXL", "ONDO", "NVDA")
    projection, facts = report(*codes, short=True, product="crypto spot")
    [group] = projection["short"]
    group.update(name="BTC", board_strength=0)
    parent = dict(
        name="BTC", strength=0, temperature="平", row_date=DATA_DAY,
        market="加密币", signals=["龙头已死"],
    )
    collection = projection["collection"]
    collection.update(builtin_applicability(DAY))
    collection["targets"]["BOARD"] = DATA_DAY
    projection.update(selection_mode="threshold-v1", cutoff=f"{DAY}T08:30+08:00")
    collection["parent_board"] = dict(
        state="verified", complete=True, source="fixture/board", version="v1",
        data_date=DATA_DAY, groups=[parent], row_count=1, temperature_schema=1,
        observed_at=f"{DAY}T08:00+08:00",
    )
    evidence = collection["evidence"]
    evidence["/short/0/board_strength"].update(identity="BTC", value=0)
    facts["sessions"]["CRYPTO"] = dict(
        state="verified", source="fixture/crypto-session", market="CRYPTO",
        report_date=DAY, session_date=DAY, data_date=DATA_DAY,
        opens_at=f"{DAY}T00:00+08:00", closes_at=f"{DAY}T23:59+08:00",
        timezone="Asia/Taipei", session="continuous",
    )
    for index, asset in enumerate(group["direct"]):
        code = asset["code"]
        asset.update(market="CRYPTO", currency="USDT", strength=15)
        evidence[f"/short/0/direct/{index}/strength"]["value"] = 15
        for field in ("trend", "signal_events", "strength"):
            evidence[f"/short/0/direct/{index}/{field}"]["market"] = "CRYPTO"
        instrument = facts["instruments"][code]
        for proof in instrument.values():
            proof["market"] = "CRYPTO"
        instrument["membership"]["value"]["group"] = "BTC"
        instrument["route"]["value"].update(
            code=f"CC.{code}USDT", account="binance-demo", currency="USDT",
            perpetual_verified=True, contract_type="PERPETUAL", leverage=1,
            ticker_mapping_verified=True, underlying_id=code,
            step_size="1", min_qty="1", max_qty="100", min_notional="5",
            mark_price="20",
        )
    candidates, skipped = paper_evidence.candidates(projection, facts)
    assert skipped == []
    assert {
        (row["code"], row["market"], row["product"], row["direction"], row["account"])
        for row in candidates
    } == {
        (f"CC.{code}USDT", "CRYPTO", "crypto", "short", "binance-demo")
        for code in codes
    }

    for temperature, signals, reason in (
        ("平", [], "parent_class_temperature_ineligible"),
        ("平", "龙头已死", "parent_class_temperature_unverified"),
        ("凉", [" "], "parent_class_temperature_unverified"),
    ):
        parent.update(temperature=temperature, signals=signals)
        denied, skipped = paper_evidence.candidates(projection, facts)
        assert denied == []
        assert skipped == [{"code": code, "reason": reason} for code in codes]


def test_cash_and_derivative_calendar_targets_are_independent():
    report_day = paper_evidence.day("2026-12-26")
    basis = "2026-12-25"
    targets = {"HK": "2026-12-24", "香港期货": "2026-12-25"}
    proofs = {
        market: {
            "state": "verified",
            "kind": "equity",
            "report_date": report_day.isoformat(),
            "basis_date": basis,
            "covered_through": basis,
            "sessions": [session],
            "source": f"fixture verified {market} calendar",
        }
        for market, session in targets.items()
    }
    collection = {"targets": targets, "target_evidence": proofs}
    assert paper_evidence.target(collection, "HK", report_day) == paper_evidence.day(
        "2026-12-24"
    )
    assert paper_evidence.target(
        collection, "香港期货", report_day
    ) == paper_evidence.day("2026-12-25")
    del collection["targets"]["HK"]
    del collection["target_evidence"]["HK"]
    assert paper_evidence.target(collection, "HK", report_day) is None


@pytest.mark.parametrize("parent_market", ["", "   ", 123, []])
def test_malformed_parent_market_cannot_bypass_post_open_date_gate(
    tmp_path, parent_market
):
    report_day = "2026-12-09"
    cutoff = f"{report_day}T09:35:00+08:00"
    projection, selection, info = dec8_bridge(
        tmp_path,
        [
            (
                LAODENG,
                83,
                "green",
                [
                    (
                        "600566.SH",
                        "济川药业",
                        85,
                        "热",
                        "stock",
                        ["温转热"],
                        "qualified",
                    ),
                ],
            ),
        ],
        cutoff=cutoff,
        report_day=report_day,
    )
    [parent] = projection["collection"]["parent_board"]["groups"]
    parent.update(row_date=DEC7, market=parent_market, temperature="温")
    [row] = paper_facts.retained_bridge(
        projection, selection, info, tmp_path, for_paper=True
    )
    sdk = BridgeOpenD()
    sdk.snapshot_time = f"{report_day} 09:36:00"
    config = paper_settings()
    config["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    broker = FutuPaperBroker(config, sdk=sdk)
    [result] = paper_facts.preflight_observations(
        [row],
        projection,
        selection,
        tmp_path,
        broker,
        datetime.fromisoformat(f"{report_day}T09:36:00+08:00"),
        allow_late=True,
    ).values()
    assert result.get("reason") == "parent_market_data_unverified"
    assert sdk.calls == sdk.quote_calls == []


def alias_calendar_preflight(tmp_path, report_day, calendars):
    cutoff = f"{report_day}T09:35:00+08:00"
    groups = [("中国A股", 83, "green", [
        ("600566.SH", "济川药业", 85, "热", "stock", ["温转热"], "qualified"),
    ])]
    projection, selection, info = dec8_bridge(
        tmp_path, groups, cutoff=cutoff, report_day=report_day,
    )
    collection = projection["collection"]
    [parent] = collection["parent_board"]["groups"]
    parent.update(market="CN", temperature="温")
    [row] = paper_facts.retained_bridge(
        projection, selection, info, tmp_path, for_paper=True,
    )
    collection.update(calendars)
    corrected = paper_evidence.target(collection, "CN", paper_evidence.day(report_day))
    corrected_root = tmp_path / "corrected"
    corrected_selection = None
    if corrected is not None and corrected.isoformat() != row["target_day"]:
        _, corrected_selection, _ = dec8_bridge(
            corrected_root, groups, cutoff=cutoff, report_day=report_day,
            data_day=corrected.isoformat(),
        )

    def preflight(observation):
        sdk = BridgeOpenD()
        sdk.snapshot_time = f"{report_day} 09:36:00"
        settings = paper_settings()
        settings["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
        broker = FutuPaperBroker(settings, sdk=sdk)
        evidence_root, bound = tmp_path, selection
        if (
            corrected_selection is not None
            and observation["target_day"] == corrected.isoformat()
            and observation["market"] == row["market"]
        ):
            [replacement] = corrected_selection["daily_bridge"]["observations"]
            observation = observation | {
                key: replacement[key]
                for key in ("facts", "sources", "class_page_evidence")
            }
            evidence_root, bound = corrected_root, corrected_selection
        [result] = paper_facts.preflight_observations(
            [observation], projection, bound, evidence_root, broker,
            datetime.fromisoformat(f"{report_day}T09:36:00+08:00"),
            allow_late=True,
        ).values()
        return result, sdk

    return projection, parent, row, preflight


def test_paper_2026_calendar_alias_rejects_stale_parent_and_accepts_corrected(tmp_path):
    from test_market_calendars import alias_equity_calendar, run_calendar_override_cli

    report_day, basis, corrected = "2026-12-09", "2026-12-08", "2026-12-07"
    proof = alias_equity_calendar(report_day, basis, corrected)
    calendars = run_calendar_override_cli(tmp_path, report_day, {"cn_equity": proof})
    projection, parent, row, preflight = alias_calendar_preflight(
        tmp_path, report_day, calendars,
    )
    collection = projection["collection"]
    report_date = paper_evidence.day(report_day)
    for label in ("CN", "cn_equity"):
        assert paper_evidence.target(collection, label, report_date) == (
            paper_evidence.day(corrected)
        )
    stale, sdk = preflight(row)
    assert stale["reason"] == "parent_market_data_unverified"
    assert sdk.calls == sdk.quote_calls == []
    assert paper_evidence.parent_class_entry_gap(projection, row) == stale["reason"]
    parent["row_date"] = corrected
    accepted = row | {"target_day": corrected, "actual_day": corrected}
    assert paper_evidence.parent_class_entry_gap(projection, accepted) is None
    result, sdk = preflight(accepted)
    assert "route" in result and sdk.quote_calls


def test_paper_2027_calendar_alias_reaches_cn_sdk_and_keeps_hk_closed(tmp_path):
    from test_market_calendars import alias_equity_calendar, run_calendar_override_cli

    report_day, basis = "2027-01-05", "2027-01-04"
    proof = alias_equity_calendar(report_day, basis, basis)
    calendars = run_calendar_override_cli(tmp_path, report_day, {"cn_equity": proof})
    projection, _, row, preflight = alias_calendar_preflight(
        tmp_path, report_day, calendars,
    )
    collection = projection["collection"]
    report_date = paper_evidence.day(report_day)
    for label in ("CN", "cn_equity"):
        assert paper_evidence.target(collection, label, report_date) == (
            paper_evidence.day(basis)
        )
    assert paper_evidence.parent_class_entry_gap(projection, row) is None
    accepted, sdk = preflight(row)
    assert "route" in accepted and sdk.quote_calls
    assert paper_evidence.target(collection, "HK", report_date) is None
    blocked, sdk = preflight(row | {"market": "HK"})
    assert blocked["reason"] == "market_calendar_unverified"
    assert sdk.calls == sdk.quote_calls == []


@pytest.mark.parametrize("withdraw", [True, False], ids=["withdrawn", "conflicting"])
def test_paper_operator_calendar_alias_veto_blocks_preflight(tmp_path, withdraw):
    from test_market_calendars import alias_equity_calendar, run_calendar_override_cli

    report_day, basis, earlier = "2026-12-09", "2026-12-08", "2026-12-07"
    overrides = {"cn_equity": {"state": "unknown"}} if withdraw else {
        "CN": alias_equity_calendar(report_day, basis, basis),
        "cn_equity": alias_equity_calendar(report_day, basis, earlier),
    }
    calendars = run_calendar_override_cli(tmp_path, report_day, overrides)
    projection, _, row, preflight = alias_calendar_preflight(
        tmp_path, report_day, calendars,
    )
    for label in ("CN", "cn_equity"):
        assert paper_evidence.target(
            projection["collection"], label, paper_evidence.day(report_day),
        ) is None
    result, sdk = preflight(row)
    assert result["reason"] == "market_calendar_unverified"
    assert sdk.calls == sdk.quote_calls == []


def test_rejected_paper_coverage_resolves_cn_calendar_alias(tmp_path):
    from test_market_calendars import alias_equity_calendar, run_calendar_override_cli

    report_day, basis, earlier = "2026-12-09", "2026-12-08", "2026-12-07"
    projection, selection, info = dec8_bridge(
        tmp_path,
        [("中国A股", 83, "green", [
            ("001872.SZ", "招商港口", 80, "温", "stock", [], "rejected"),
        ])],
        report_day=report_day,
    )
    collection = projection["collection"]
    [parent] = collection["parent_board"]["groups"]
    parent["market"] = "CN"
    rows = paper_evidence.bridge_observations(projection, selection, info)
    assert [row["state"] for row in rows] == ["rejected"]
    assert paper_facts.bridge_coverage_gap(projection, rows) is None
    proof = alias_equity_calendar(report_day, basis, basis)
    collection.update(run_calendar_override_cli(
        tmp_path, report_day, {"cn_equity": proof},
    ))
    assert paper_facts.bridge_coverage_gap(projection, rows) is None

    # Prove that the rejected member still needs a calendar even if the composite
    # parent can independently establish that date through an unrelated market.
    parent["market"] = None
    targets, proofs = collection["targets"], collection["target_evidence"]
    proofs.pop("cn_equity")
    assert paper_facts.bridge_coverage_gap(projection, rows) == (
        "daily_target_coverage_unverified"
    )
    targets["CN"], proofs["CN"] = basis, proof
    for alias_target, alias_proof in (
        (None, {"state": "unknown"}),
        (earlier, alias_equity_calendar(report_day, basis, earlier)),
    ):
        targets["cn_equity"], proofs["cn_equity"] = alias_target, alias_proof
        assert paper_facts.bridge_coverage_gap(projection, rows) == (
            "daily_target_coverage_unverified"
        )


def test_post_open_cash_alias_withdrawal_blocks_preflight_before_sdk_calls(tmp_path):
    report_day = "2026-12-09"
    cutoff = f"{report_day}T09:35:00+08:00"
    projection, selection, info = dec8_bridge(
        tmp_path,
        [(LAODENG, 83, "green", [
            ("600566.SH", "济川药业", 85, "热", "stock", ["温转热"], "qualified"),
        ])],
        cutoff=cutoff,
        report_day=report_day,
    )
    collection = projection["collection"]
    [parent] = collection["parent_board"]["groups"]
    parent.update(market="CN", temperature="温")
    [row] = paper_facts.retained_bridge(
        projection, selection, info, tmp_path, for_paper=True,
    )
    assert paper_evidence.parent_class_entry_gap(projection, row) is None
    collection["targets"]["cn_equity"] = None
    sdk = BridgeOpenD()
    sdk.snapshot_time = f"{report_day} 09:36:00"
    config = paper_settings()
    config["accounts"]["paper-us"].update(trade_market="CN", currency="CNY")
    broker = FutuPaperBroker(config, sdk=sdk)
    [result] = paper_facts.preflight_observations(
        [row], projection, selection, tmp_path, broker,
        datetime.fromisoformat(f"{report_day}T09:36:00+08:00"),
        allow_late=True,
    ).values()
    assert result.get("reason") == "market_calendar_unverified"
    assert paper_evidence.parent_class_entry_gap(projection, row) == result["reason"]
    assert sdk.calls == sdk.quote_calls == []


def test_preopen_hk_future_uses_its_own_verified_calendar(tmp_path):
    market, underlying, contract = "香港期货", "HSImain", "HK.HSI2611"
    cutoff = f"{DAY}T09:00:00+08:00"
    opens = f"{DAY}T13:00:00+08:00"
    sdk = NativeHKFutureOpenD()
    sdk.day_type = "AFTERNOON"
    sdk.snapshot_time = f"{DATA_DAY} 16:30:00"
    mapping = {
        "code": contract,
        "root": "HSI",
        "delivery_month": "2026-11",
        "underlying": underlying,
        "broker_owner": sdk.contract_owner,
        "as_of": DAY,
    }
    revision = tmp_path / DAY / "v02"
    revision.mkdir(parents=True)
    native = private_input(
        revision,
        "derivative.json",
        {
            "tmId": "synthetic-hk-future",
            "tickerSymbol": underlying,
            "asset": market,
            "asOfDate": DATA_DAY,
            "brokerContract": mapping,
            "trendTemperatureCurr": "热",
            "tickerLabels": ["温转热"],
            "observed_at": cutoff,
            "strength": 85,
        },
    )
    source = str(native.relative_to(tmp_path))
    row = {
        "state": "qualified",
        "market": market,
        "direction": "long",
        "group": market,
        "instrument_type": "future",
        "identity": "synthetic-hk-future",
        "code": underlying,
        "target_day": DATA_DAY,
        "currency": "HKD",
        "projection_path": "/long/0/direct/0",
        "sources": [
            {"path": source, "sha256": sha256(native.read_bytes()).hexdigest()}
        ],
        "facts": {
            "current": {"source": f"{source}#$#trendTemperatureCurr", "value": "热"},
            "labels": {"source": f"{source}#$#tickerLabels", "value": ["温转热"]},
            "brokerContract": {
                "source": f"{source}#$#brokerContract",
                "value": mapping,
            },
        },
    }
    parent = {"name": market, "market": market, "strength": 83, "row_date": DATA_DAY}
    projection = {
        "date": DAY,
        "cutoff": cutoff,
        "selection_mode": "threshold-v1",
        "board_version": "v1",
        "collection": {
            "targets": {market: DATA_DAY},
            "target_evidence": {
                market: {
                    "state": "verified",
                    "kind": "equity",
                    "report_date": DAY,
                    "basis_date": DATA_DAY,
                    "covered_through": DATA_DAY,
                    "sessions": [DATA_DAY],
                    "source": "fixture verified futures calendar",
                }
            },
            "parent_board": {
                "state": "verified",
                "source": "fixture board",
                "version": "v1",
                "observed_at": cutoff,
                "complete": True,
                "groups": [parent],
            },
        },
    }

    class ContractBroker:
        def planning_quote(self, method, **params):
            _, rows = getattr(sdk, method)(**params)
            return rows

        def planning_account(self, market, product, currency, code, multiplier):
            return "synthetic-account"

    assert paper_evidence.parent_class_entry_gap(projection, row) is None
    assert (
        paper_facts.previous_close_gap(projection, row, tmp_path, opens_at=opens)
        is None
    )
    [result] = paper_facts.preflight_observations(
        [row],
        projection,
        {"revision": "v02", "cutoff": cutoff},
        tmp_path,
        ContractBroker(),
        datetime.fromisoformat(cutoff),
        allow_late=True,
    ).values()
    assert result["route"]["value"]["code"] == contract
    assert result["session"]["opens_at"] == opens
    assert sdk.writes == []

    wrong_day = row | {"target_day": "2026-11-20"}
    assert (
        paper_facts.previous_close_gap(
            projection,
            wrong_day,
            tmp_path,
            opens_at=opens,
        )
        == "market_calendar_unverified"
    )
    parent["row_date"] = "2026-11-20"
    assert (
        paper_evidence.parent_class_entry_gap(projection, row)
        == "parent_market_data_unverified"
    )
    assert (
        paper_facts.previous_close_gap(
            projection,
            row,
            tmp_path,
            opens_at=opens,
        )
        == "parent_market_data_unverified"
    )


@pytest.mark.parametrize(
    "reservation", [
        "preopen", "at_wake_deadline", "missed_open", "active", "retry",
        "expired_retry", "late", "expired_late", "late_after_missed_open",
    ],
)
def test_wave_expansion_sizes_new_opening_after_carried_commitments(
    tmp_path, reservation
):
    service = make_service(tmp_path)
    broker = service.broker
    account = broker.accounts["paper-us"]
    account["available"] = "4000" if reservation == "active" else "2000"

    def plan(*codes, now, expand=False):
        data, facts = report(*codes)
        facts.update(
            report_revision=2, report_version="v02", daily_evidence_hash="a" * 64,
        )
        return service.plan(data, facts, now=now, expand_wave=expand)

    first = plan("AAA", now=PREOPEN)
    [approved] = first["lines"]
    assert approved["notional"] == "2000"
    approved_at = OPEN + timedelta(seconds=1) if reservation in {
        "late", "expired_late",
    } else PREOPEN
    assert service.approve(
        first["id"], approval(first, approved_at, late_timing_disclosed=True),
        now=approved_at,
    )
    at = PREOPEN + timedelta(minutes=1)
    if reservation == "at_wake_deadline":
        at = OPEN + paper_entry.OPEN_WAKE_SLACK
    elif reservation == "missed_open":
        at = OPEN + timedelta(minutes=3)
        assert not service.approved_openings(first["id"], now=at)
    elif reservation == "late_after_missed_open":
        at = OPEN + timedelta(seconds=3)
        [missed] = service.submit(first["id"], now=at)
        assert missed["reason"] == "missed_open"
        at += timedelta(seconds=1)
        reply = approval(
            first, at, event_id="new-late-reply", late_timing_disclosed=True,
        )
        assert service.approve(first["id"], reply, now=at)
        at += timedelta(seconds=1)
    elif reservation in {"late", "expired_late"}:
        at = approved_at + timedelta(seconds=1)
        if reservation == "expired_late":
            at = paper_entry.late_deadline(approved, approved_at)
    if reservation == "active":
        [active] = service.submit(first["id"], now=OPEN)
        assert active["state"] == "active"
        account["available"] = "2000"
        account["orders"] = [{
            "id": broker.reply["id"], "token": active["attempt"], "code": "US.AAA",
            "currency": "USD", "quantity": 100, "notional": "2000", "state": "active",
        }]
        at = OPEN + timedelta(seconds=1)
    elif reservation in {"retry", "expired_retry"}:
        broker.reply = broker.reconciled = {
            "state": "rejected", "id": "rejected-1", "filled": 0,
        }
        [rejected] = service.submit(first["id"], now=OPEN)
        at = OPEN + timedelta(seconds=2)
        service.reconcile(first["id"], now=at - timedelta(seconds=1))
        assert service.approve(
            first["id"], retry_reply(first, rejected, at, 100), now=at,
        )
        if reservation == "expired_retry":
            at += paper_entry.RETRY_EXPIRY + timedelta(seconds=1)
    second = plan("AAA", "BBB", now=at, expand=True)
    if reservation == "at_wake_deadline":
        [opened] = service.submit(first["id"], now=at)
        assert opened["state"] == "active", opened.get("reason")
        assert second["id"] == first["id"]
        assert [order[0] for order in broker.orders] == ["US.AAA"]
        next_plan = plan("AAA", "BBB", now=at, expand=True)
        assert next_plan["id"] != first["id"]
        assert first["id"] in next_plan["carried_attempt_plans"][approved["item"]]
        return
    if reservation in {"late", "late_after_missed_open", "retry"}:
        assert second["id"] == first["id"]
        return
    assert second["id"] != first["id"]
    if reservation in {"active", "expired_retry", "missed_open", "expired_late"}:
        assert {line["code"] for line in second["lines"]} == {"US.AAA", "US.BBB"}
        if reservation == "missed_open":
            outcomes = service.submit(second["id"], now=at, item=approved["item"])
            assert [outcome["reason"] for outcome in outcomes] == ["missed_open"]
            assert not broker.orders
        if reservation == "expired_late":
            [unlocked] = [line for line in second["lines"] if line["code"] == "US.BBB"]
            assert unlocked["notional"] == "2000"
        return
    assert second["lines"] == [approved]
    assert any(
        gap.get("code") == "US.BBB" and gap["reason"] == "account_or_size_unverified"
        for gap in second["skipped"]
    ), second["skipped"]
    if reservation == "preopen":
        assert service.submit(second["id"], now=OPEN)[0]["state"] == "active"
        assert [order[0] for order in broker.orders] == ["US.AAA"]


def dispatch_wave_fixture(tmp_path, *, clock=None):
    service = make_service(tmp_path)
    planner = paper_entry.PaperEntry(
        service.database, service.broker, service.session, clock=clock,
    )

    def plan(*codes, now, expand=False):
        data, facts = report(*codes)
        facts.update(
            report_revision=2, report_version="v02", daily_evidence_hash="a" * 64,
        )
        return planner.plan(data, facts, now=now, expand_wave=expand)

    return service, plan


@pytest.mark.parametrize("changes_again", [False, True])
def test_wave_planner_rechecks_broker_cash_after_concurrent_opening(
    tmp_path, monkeypatch, changes_again,
):
    now = OPEN - timedelta(seconds=1)
    service, plan = dispatch_wave_fixture(tmp_path, clock=lambda: now)
    account = service.broker.accounts["paper-us"]
    account["available"] = "2000"
    first = plan("AAA", now=PREOPEN)
    assert service.approve(first["id"], approval(first), now=PREOPEN)
    service.broker.reply = {
        "state": "filled", "id": "wave-opening", "filled": 100,
        "filled_notional": "2000",
    }
    lookup_started = Event()
    dispatch_finished = Event()
    snapshot = service.broker.snapshot
    calls = []

    def planning_snapshot():
        nonlocal now
        data = snapshot()
        if current_thread().name.startswith("wave-planner"):
            calls.append(data["paper-us"]["available"])
            if len(calls) == 1:
                now = OPEN
                lookup_started.set()
                finished = dispatch_finished.wait(timeout=5)
                now = OPEN + timedelta(seconds=3)
                assert finished, "SQLite planning blocked opening dispatch"
            elif len(calls) == 2 and changes_again:
                with paper_entry.transaction(service.database) as store:
                    store.execute(
                        "UPDATE attempts SET reconciled=? WHERE order_id=?",
                        (now.isoformat(), "wave-opening"),
                    )
        return data

    def dispatch():
        try:
            [outcome] = service.submit(first["id"], now=now)
            assert outcome["state"] == "filled", outcome.get("reason")
            account["available"] = "0"
            return outcome
        finally:
            dispatch_finished.set()

    monkeypatch.setattr(service.broker, "snapshot", planning_snapshot)
    with (
        ThreadPoolExecutor(max_workers=1, thread_name_prefix="wave-planner") as pool,
        ThreadPoolExecutor(max_workers=1) as dispatcher,
    ):
        expansion = pool.submit(plan, "AAA", "BBB", now=now, expand=True)
        assert lookup_started.wait(timeout=8)
        filled = dispatcher.submit(dispatch).result(timeout=12)
        expanded = expansion.result(timeout=8)
    assert calls[:2] == ["2000", "0"]
    if changes_again:
        assert expanded["id"] == first["id"]
        assert len(calls) == 2
    else:
        assert expanded["id"] != first["id"]
        assert any(
            row.get("code") == "US.BBB"
            and row["reason"] == "account_or_size_unverified"
            for row in expanded["skipped"]
        )
    assert {line["code"] for line in expanded["lines"]} == {"US.AAA"}
    [retained] = service.submit(expanded["id"], now=now)
    assert retained["attempt"] == filled["attempt"]
    assert [order[0] for order in service.broker.orders] == ["US.AAA"]


def reject_and_reconcile_for_retry(service, plan):
    service.broker.reply = service.broker.reconciled = {
        "state": "rejected", "id": "rejected-opening", "filled": 0,
    }
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    [rejected] = service.submit(plan["id"], now=OPEN)
    assert rejected["state"] == "rejected"
    service.reconcile(plan["id"], now=OPEN + timedelta(seconds=1))
    return rejected


@pytest.mark.parametrize("mode", ["opening", "late", "retry", "expired", "session-cap"])
def test_wave_expansion_during_committed_order_reservation(tmp_path, monkeypatch, mode):
    service, plan = dispatch_wave_fixture(tmp_path)
    first = plan("AAA", now=PREOPEN)
    [line] = first["lines"]
    expired = mode in {"expired", "session-cap"}
    service.broker.accounts["paper-us"]["available"] = "2000" if expired else "4000"
    service.recheck_late = lambda terms, at: (terms, None)
    now = OPEN
    approved_at = PREOPEN
    options = {}
    if mode == "session-cap":
        service.session["expires_at"] = (OPEN + timedelta(seconds=10)).isoformat()
    if mode == "retry":
        rejected = reject_and_reconcile_for_retry(service, first)
        approved_at = now = OPEN + timedelta(seconds=2)
        reply = retry_reply(first, rejected, now, line["quantity"])
        options["retry"] = True
    else:
        if mode == "late":
            approved_at = now = OPEN + timedelta(seconds=3)
        reply = approval(first, approved_at, late_timing_disclosed=True)
        if mode == "late":
            options["late_reply"] = reply
    assert service.approve(first["id"], reply, now=now)
    service.clock = lambda: now
    service.broker.reply = {
        "state": "filled", "id": "reserved-dispatch", "filled": 100,
        "filled_notional": "2000",
    }
    orders_before = list(service.broker.orders)
    send = service.send
    expanded = None
    token = None

    class DispatcherStopped(Exception):
        pass

    def reserved_rows(order_token):
        with paper_entry.transaction(service.database) as store:
            attempt = store.execute(
                "SELECT * FROM attempts WHERE token=?", (order_token,)
            ).fetchone()
            stamp = store.execute(
                "SELECT mode, submitted_at FROM attempt_dispatches WHERE token=?",
                (order_token,),
            ).fetchone()
        return dict(attempt), tuple(stamp)

    def pause(plan_id, terms, order_token, quantity, deadline, **kwargs):
        nonlocal now, expanded, token
        token = order_token
        before = reserved_rows(token)
        attempt, stamp = before
        assert (attempt["state"], attempt["reason"]) == (
            "unknown", "awaiting_broker_receipt",
        )
        assert stamp == ("opening" if expired else mode, None)
        if mode == "session-cap":
            assert deadline == OPEN + timedelta(seconds=10)
        now = deadline if expired else deadline - timedelta(seconds=1)
        expanded = plan("AAA", "BBB", now=now, expand=True)
        assert reserved_rows(token) == before
        if expired:
            raise DispatcherStopped
        return send(plan_id, terms, token, quantity, deadline, **kwargs)

    monkeypatch.setattr(service, "send", pause)
    if expired:
        with pytest.raises(DispatcherStopped):
            service.submit(first["id"], now=now, **options)
        assert expanded["id"] != first["id"]
        assert {line["code"] for line in expanded["lines"]} == {"US.AAA"}
        assert any(
            gap.get("code") == "US.BBB"
            and gap["reason"] == "account_or_size_unverified"
            for gap in expanded["skipped"]
        )
        assert first["id"] in expanded["carried_attempt_plans"][line["item"]]
        before = reserved_rows(token)
        [unknown] = service.submit(expanded["id"], now=now, retry=True)
        assert unknown["state"] == "unknown" and unknown["attempt"] == token
        assert reserved_rows(token) == before
        assert service.broker.orders == orders_before
        return

    [filled] = service.submit(first["id"], now=now, **options)
    assert filled["state"] == "filled", filled.get("reason")
    assert expanded["id"] == first["id"]
    assert service.broker.orders == [*orders_before, ("US.AAA", "long", 100, token)]
    replacement = plan("AAA", "BBB", now=now, expand=True)
    assert replacement["id"] != first["id"]
    assert first["id"] in replacement["carried_attempt_plans"][line["item"]]
    [retained] = service.submit(replacement["id"], now=now, item=line["item"])
    assert retained["state"] == "filled" and retained["attempt"] == token
    assert len(service.broker.orders) == len(orders_before) + 1


@pytest.mark.parametrize("expired", [False, True], ids=["dispatch", "expired"])
def test_wave_expansion_after_recording_retry_before_reservation(tmp_path, expired):
    service, plan = dispatch_wave_fixture(tmp_path)
    first = plan("AAA", now=PREOPEN)
    [line] = first["lines"]
    rejected = reject_and_reconcile_for_retry(service, first)
    now = OPEN + timedelta(seconds=2)
    reply = retry_reply(first, rejected, now, line["quantity"])
    assert service.record_reply(first["id"], reply, now=now)["recorded"]
    if expired:
        now += paper_entry.RETRY_EXPIRY
        assert plan("AAA", "BBB", now=now, expand=True)["id"] == first["id"]
    now += timedelta(seconds=1)
    during = plan("AAA", "BBB", now=now, expand=True)
    service.broker.reply = {
        "state": "filled", "id": "proved-retry", "filled": 100,
        "filled_notional": "2000",
    }
    [attempt] = service.submit(first["id"], now=now, retry=True)
    if expired:
        assert during["id"] != first["id"]
        [no_retry] = service.submit(
            during["id"], now=now, item=line["item"], retry=True,
        )
        assert no_retry["attempt"] == rejected["attempt"]
        assert len(service.broker.orders) == 1
        return
    assert attempt["state"] == "filled", attempt.get("reason")
    assert during["id"] == first["id"]
    assert service.broker.orders[-1] == ("US.AAA", "long", 100, attempt["attempt"])
    assert len(service.broker.orders) == 2
    replacement = plan("AAA", "BBB", now=now, expand=True)
    assert replacement["id"] != first["id"]
    assert {line["code"] for line in replacement["lines"]} == {"US.AAA", "US.BBB"}
    assert first["id"] in replacement["carried_attempt_plans"][line["item"]]


@pytest.mark.parametrize("retry_on_predecessor", [False, True])
def test_wave_expansion_allows_exact_carried_reconciled_opening_retry(
    tmp_path, monkeypatch, retry_on_predecessor
):
    from trend_v3.kelly_paper_source import (
        FrozenReport,
        authorized_attempt,
        execution_snapshot,
    )

    service = make_service(tmp_path)
    broker = service.broker
    broker.account_scope = lambda: {
        "paper-us": {"identity": "fixture-us-account", "currency": "USD"}
    }
    frozen = FrozenReport({}, {}, {
        "report_date": DAY, "revision": "v02",
        "projection_sha256": "a" * 64, "selection_sha256": "b" * 64,
    })

    def plan(*codes, now, expand=False):
        data, facts = report(*codes)
        facts.update(
            report_revision=2, report_version="v02", daily_evidence_hash=frozen.digest,
        )
        return service.plan(data, facts, now=now, expand_wave=expand)

    first = plan("AAA", now=PREOPEN)
    [line] = first["lines"]
    assert service.approve(first["id"], approval(first), now=PREOPEN)
    broker.reply = broker.reconciled = {
        "state": "rejected", "id": "rejected-1", "filled": 0,
    }
    [rejected] = service.submit(first["id"], now=OPEN)
    assert rejected["state"] == "rejected" and rejected["remaining"] == 100
    at = OPEN + timedelta(seconds=1)
    service.reconcile(first["id"], now=at)
    at += timedelta(seconds=1)
    if retry_on_predecessor:
        assert service.approve(
            first["id"], retry_reply(first, rejected, at, 100), now=at,
        )
    with monkeypatch.context() as patch:
        if retry_on_predecessor:
            # Recreate a plan carried by a release that expanded during a retry.
            patch.setattr(service, "authorized_retry", lambda *args: None)
        expanded = plan("AAA", "BBB", now=at, expand=True)
        expanded = plan("AAA", "BBB", "CCC", now=at, expand=True)
    assert expanded["id"] != first["id"] and line in expanded["lines"]
    assert len(broker.orders) == 1
    at += timedelta(seconds=1)
    if not retry_on_predecessor:
        reply = retry_reply(expanded | {"lines": [line]}, rejected, at, 100)
        reply["delivered_at"] = at.isoformat()
        assert not service.approve(
            expanded["id"],
            reply | {"items": [reply["items"][0] | {"quantity": 99}]},
            now=at,
        )
        assert service.approve(expanded["id"], reply, now=at)
    broker.reply = {
        "state": "filled", "id": "retry-2", "filled": 100, "filled_notional": "2000",
    }
    [filled] = service.submit(expanded["id"], now=at, retry=True, item=line["item"])
    assert filled["state"] == "filled" and len(broker.orders) == 2
    service.submit(expanded["id"], now=at, retry=True, item=line["item"])
    assert len(broker.orders) == 2
    snapshot = execution_snapshot(service.database, frozen)
    attempt, terms, _, _ = authorized_attempt(filled["attempt"], snapshot)
    assert attempt["order_id"] == "retry-2" and terms["item"] == line["item"]
