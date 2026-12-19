"""Observe exact quantities at simulated planning and execution boundaries."""

import json
import sqlite3
from datetime import date, timedelta
from decimal import Decimal

import pytest
from test_paper_entry import (
    OPEN,
    PREOPEN,
    Broker,
    approval,
    offline_reply,
    report,
    retry_reply,
    session,
)

from host import release
from trend_v3 import kelly_paper, paper_authority, paper_cli, paper_entry, paper_public
from trend_v3.kelly_paper_source import (
    FrozenReport,
    authorized_attempt,
    read_execution,
    report_execution,
)
from trend_v3.paper_risk import Portfolio, existing_reservations
from trend_v3.paper_store import transaction


@pytest.mark.parametrize(
    ("state", "quantity", "filled", "expected"),
    [
        ("filled", "0.003", "0.003", ("filled", "order-1", Decimal("0.003"), None)),
        ("active", "0.003", "0.001", ("active", "order-1", Decimal("0.001"), None)),
        ("filled", "0", "0", ("unknown", None, None, "broker_receipt_unverified")),
    ],
)
def test_broker_result_uses_positive_decimal_ceiling(state, quantity, filled, expected):
    response = {"state": state, "id": "order-1", "filled": filled}
    assert paper_entry.PaperEntry.broker_result(
        response, quantity, integer_only=False
    ) == expected


def crypto_account(*, net="10000", available="10000"):
    return {
        "currency": "USDT",
        "net_value": net,
        "available": available,
        "identity": "fixture-crypto-account",
        "environment": "SIMULATE",
        "markets": ["CRYPTO"],
        "products": ["crypto"],
        "positions": [],
        "orders": [],
    }


def crypto_line(**overrides):
    return {
        "market": "CRYPTO",
        "product": "crypto",
        "account": "paper-crypto",
        "account_identity": "fixture-crypto-account",
        "currency": "USDT",
        "code": "CC.BTCUSDT",
        "reference_price": "64000",
        "multiplier": "1",
        "step_size": "0.001",
        **overrides,
    }


def test_decimal_step_size_budget_floor_and_no_float_drift():
    portfolio = Portfolio({"paper-crypto": crypto_account()})
    assert portfolio.quantity(crypto_line()) == (Decimal("0.003"), None)
    small = Portfolio({"paper-crypto": crypto_account(net="14.5", available="14.5")})
    assert small.quantity(crypto_line(reference_price="1", step_size="0.01")) == (
        Decimal("0.29"),
        None,
    )
    assert portfolio.quantity(
        crypto_line(reference_price="90000", step_size="0.0001")
    ) == (
        Decimal("0.0022"),
        None,
    )

    blocked = (0, "account_or_size_unverified")
    underfunded = Portfolio({"paper-crypto": crypto_account(available="63.9999")})
    assert underfunded.quantity(crypto_line()) == blocked
    for step in (True, 0.001, 0, "-0.001", "1e-3", " 0.001", "00.001", "0.0_01", "NaN"):
        assert portfolio.quantity(crypto_line(step_size=step)) == blocked
    assert portfolio.quantity(crypto_line(lot="0.002")) == blocked
    for previous in (True, 0.001, "-0.001"):
        assert portfolio.quantity(crypto_line(), previous_fills=previous) == blocked
    for approved in (True, 0.001, "0", "0.0011"):
        assert portfolio.quantity(crypto_line(), approved_quantity=approved) == blocked

    account = crypto_account()
    account["products"] = ["stock", "future"]
    integer_portfolio = Portfolio({"paper-crypto": account})
    for product in ("stock", "future"):
        for lot in (True, 1.0, "1", Decimal("1")):
            assert (
                integer_portfolio.quantity(crypto_line(product=product, lot=lot))
                == blocked
            )
        sized, reason = integer_portfolio.quantity(
            crypto_line(product=product, lot=2, step_size="2", reference_price="10")
        )
        assert type(sized) is int and (sized, reason) == (20, None)


class CryptoBroker(Broker):
    def __init__(self, *, available="10000"):
        super().__init__()
        self.accounts = {"paper-crypto": crypto_account(available=available)}
        self.lookups = []

    def capacity(self, line):
        return "0.0109"

    def find_order(self, line, token, order_id, quantity):
        self.lookups.append(quantity)
        return super().find_order(line, token, order_id, quantity)


def crypto_report(*symbols, price="64000", step="0.001"):
    data, facts = report(*symbols, product="crypto")
    collection = data["collection"]
    collection["targets"]["CRYPTO"] = collection["targets"].pop("US")
    collection["target_evidence"]["CRYPTO"] = collection["target_evidence"].pop("US")
    facts["sessions"]["CRYPTO"] = facts["sessions"].pop("US") | {"market": "CRYPTO"}
    for proof in collection["evidence"].values():
        if proof["market"] == "US":
            proof["market"] = "CRYPTO"
    for asset in data["long"][0]["direct"]:
        asset.update(market="CRYPTO", currency="USDT")
    for symbol, proofs in facts["instruments"].items():
        for proof in proofs.values():
            proof["market"] = "CRYPTO"
        route = proofs["route"]["value"]
        del route["lot"]
        route.update(
            code=f"CC.{symbol}",
            account="paper-crypto",
            currency="USDT",
            spot_verified=True,
            reference_price=price,
            step_size=step,
        )
    return data, facts


def decimal_service(tmp_path, broker=None):
    return paper_entry.PaperEntry(
        tmp_path / "state.sqlite3",
        broker if broker is not None else CryptoBroker(),
        session(),
        verify_reply=offline_reply,
    )


def test_decimal_reservations_partial_fills_and_retry_accounting(tmp_path):
    broker = CryptoBroker(available="320")
    service = decimal_service(tmp_path, broker)
    plan = service.plan(*crypto_report("BTCUSDT", "ETHUSDT"), now=PREOPEN)
    assert [(line["code"], line["quantity"]) for line in plan["lines"]] == [
        ("CC.BTCUSDT", "0.003"),
        ("CC.ETHUSDT", "0.002"),
    ]
    first, second = plan["lines"]
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    broker.reply = {
        "state": "active",
        "id": "partial-1",
        "filled": "0.001",
        "filled_notional": "64",
    }
    (active,) = service.submit(plan["id"], now=OPEN, item=first["item"])
    assert (active["filled"], active["remaining"], active["active"]) == (
        "0.001",
        "0.002",
        True,
    )
    alias = "paper-crypto"
    accounts = {alias: crypto_account(available="320")}
    with transaction(service.database) as store:
        pending = Portfolio(accounts)
        existing_reservations(store, pending, OPEN)
    assert (pending.cash[alias], pending.gross[alias]) == (
        Decimal("128"),
        Decimal("192"),
    )
    assert pending.quantity(second) == (Decimal("0.002"), None)
    assert not service.approve(
        plan["id"],
        retry_reply(plan | {"lines": [first]}, active, OPEN, "0.002"),
        now=OPEN,
    )

    broker.reply = TimeoutError()
    (unknown,) = service.submit(plan["id"], now=OPEN, item=second["item"])
    assert unknown["state"] == "unknown" and unknown["filled"] is None
    with transaction(service.database) as store:
        pending = Portfolio(accounts)
        existing_reservations(store, pending, OPEN)
    assert (pending.cash[alias], pending.gross[alias]) == (Decimal(0), Decimal("320"))

    broker.accounts[alias]["positions"] = [
        {
            "code": "CC.BTCUSDT",
            "currency": "USDT",
            "quantity": "0.001",
            "notional": "64",
        }
    ]
    now = OPEN + timedelta(seconds=4)
    broker.reconciled = {"state": "cancelled", "id": "partial-1", "filled": "0.001"}
    (terminal,) = service.reconcile(plan["id"], now=now, items={first["item"]})
    assert terminal["filled_notional"] == "64"
    with transaction(service.database) as store:
        confirmed = Portfolio(accounts)
        existing_reservations(store, confirmed, now)
    assert (confirmed.cash[alias], confirmed.gross[alias]) == (
        Decimal("192"),
        Decimal("192"),
    )

    now += timedelta(seconds=1)
    first_plan = plan | {"lines": [first]}
    for invalid in ("0.003", 0.002, True):
        assert not service.approve(
            plan["id"],
            retry_reply(first_plan, terminal, now, invalid),
            now=now,
        )
    content = f"模拟重试 {plan['id']} {first['item']} 0.002 {terminal['attempt']}"
    scope = session() | {"author": "Ray"}
    retry = paper_authority.reply_from_text(
        content, plan, scope, "retry-1", PREOPEN, now
    )
    assert retry["items"][0]["quantity"] == "0.002"
    integer_plan = plan | {"lines": [first | {"product": "stock", "lot": 1}]}
    assert (
        paper_authority.reply_from_text(
            content,
            integer_plan,
            scope,
            "retry-1",
            PREOPEN,
            now,
        )
        is None
    )
    assert service.approve(
        plan["id"], retry | {"proof": "synthetic-test-authority"}, now=now
    )

    broker.reply = {
        "state": "filled",
        "id": "retry-2",
        "filled": "0.002",
        "filled_notional": "128",
    }
    (filled,) = service.submit(plan["id"], now=now, retry=True, item=first["item"])
    assert (filled["filled"], filled["previous_fills"], filled["remaining"]) == (
        "0.003",
        "0.001",
        0,
    )
    assert [order[:3] for order in broker.orders] == [
        ("CC.BTCUSDT", "long", Decimal("0.003")),
        ("CC.ETHUSDT", "long", Decimal("0.002")),
        ("CC.BTCUSDT", "long", Decimal("0.002")),
    ]
    assert all(type(order[2]) is Decimal for order in broker.orders)
    assert broker.lookups == [Decimal("0.003")] and type(broker.lookups[0]) is Decimal

    broker.accounts[alias]["positions"][0].update(quantity="0.003", notional="192")
    service.freeze_positions(now)
    (holding,) = service.status(now=now)["holdings"]["positions"]
    assert holding["quantity"] == "0.003"
    assert Decimal(holding["average_entry"]) == Decimal("64000")


def test_decimal_sqlite_text_persistence_no_float_loss_and_readers(tmp_path):
    broker = CryptoBroker()
    broker.accounts.update(Broker().accounts)
    broker.capacity = lambda line: {
        "US.STOCK": 100,
        "CC.SMALL": "0.0011",
        "CC.PRECISE": "0.10000000000000001",
        "CC.ZERO": "0.0011",
    }[line["code"]]
    service = decimal_service(tmp_path, broker)
    data, facts = crypto_report(
        "SMALL",
        "PRECISE",
        "ZERO",
        price="1000",
        step="0.00000000000000001",
    )
    stock, stock_facts = report("STOCK")
    group = data["long"][0]
    group["coverage"]["instrument_ids"].append("STOCK")
    group["direct"].extend(stock["long"][0]["direct"])
    collection, stock_collection = data["collection"], stock["collection"]
    for field in ("targets", "target_evidence"):
        collection[field]["US"] = stock_collection[field]["US"]
    collection["evidence"]["/long/0/coverage"]["value"] = group["coverage"]
    collection["evidence"].update(
        {
            path.replace("/direct/0/", "/direct/3/"): proof
            for path, proof in stock_collection["evidence"].items()
            if "/direct/" in path
        }
    )
    facts["instruments"].update(stock_facts["instruments"])
    facts["sessions"].update(stock_facts["sessions"])
    frozen = FrozenReport(
        data,
        {},
        {
            "report_date": data["date"],
            "revision": "v01",
            "projection_sha256": "a" * 64,
            "selection_sha256": "b" * 64,
        },
    )
    facts.update(
        report_version="v01",
        report_revision=1,
        daily_evidence_hash=frozen.digest,
    )
    plan = service.plan(data, facts, now=PREOPEN)
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    fills = {
        "US.STOCK": 100,
        "CC.SMALL": "0.0011",
        "CC.PRECISE": "0.10000000000000001",
        "CC.ZERO": "0",
    }
    assert {line["code"] for line in plan["lines"]} == fills.keys()
    for line in plan["lines"]:
        code = line["code"]
        filled = fills[code]
        broker.reply = {
            "state": "active" if code == "CC.ZERO" else "filled",
            "id": code,
            "filled": filled,
            "filled_notional": "100",
        }
        service.submit(plan["id"], now=OPEN, item=line["item"])
        if code != "CC.ZERO":
            broker.accounts[line["account"]]["positions"].append(
                {
                    "code": code,
                    "currency": line["currency"],
                    "quantity": filled,
                    "notional": "100",
                }
            )
    service.freeze_positions(OPEN)
    reopened = decimal_service(tmp_path, broker)
    status = reopened.status(now=OPEN)
    assert {row["code"]: row["filled"] for row in status["results"]} == {
        **fills,
        "CC.ZERO": 0,
    }
    assert {row["code"] for row in status["holdings"]["positions"]} == fills.keys() - {
        "CC.ZERO",
    }
    with sqlite3.connect(service.database) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT *, typeof(quantity) AS quantity_type, "
            "typeof(filled) AS filled_type "
            "FROM attempts ORDER BY order_id"
        ).fetchall()
        assert [(r["order_id"], r["quantity"], r["filled"]) for r in rows] == [
            ("CC.PRECISE", "0.10000000000000001", "0.10000000000000001"),
            ("CC.SMALL", "0.0011", "0.0011"),
            ("CC.ZERO", "0.0011", "0"),
            ("US.STOCK", "100", "100"),
        ]
        assert all(r["quantity_type"] == r["filled_type"] == "text" for r in rows)
        assert (
            db.execute("SELECT DISTINCT typeof(quantity) FROM approvals").fetchall()[0][
                0
            ]
            == "text"
        )
        assert db.execute("SELECT COUNT(*) FROM positions").fetchone()[0] == 3
        zero = dict(rows[2]) | {
            "state": "skipped",
            "order_id": None,
            "reason": "open_dispatch_deadline",
        }
        assert reopened.first_not_submitted(zero)
        assert not reopened.first_not_submitted(zero | {"filled": "0.0011"})

    before = service.database.read_bytes()
    with read_execution(service.database) as (db, schemas):
        snapshot = report_execution(db, schemas, frozen)
        attempts = {row["order_id"]: row for row in snapshot.attempts}
        assert (attempts["US.STOCK"]["quantity"], attempts["US.STOCK"]["filled"]) == (
            100,
            100,
        )
        assert type(attempts["US.STOCK"]["filled"]) is int
        assert attempts["CC.PRECISE"]["filled"] == "0.10000000000000001"
        assert kelly_paper.execution_counts(snapshot) == {
            "plans": 1,
            "approved_lines": 4,
            "attempts": 4,
            "accepted": 4,
            "accepted_without_fills": 1,
            "attempts_reporting_fills": 3,
            "unknown_attempts": 0,
        }
    evidence = tmp_path / "evidence"
    revision = evidence / data["date"] / "v01"
    revision.mkdir(parents=True)
    (revision / "report-verification.json").write_text(
        json.dumps(
            {
                "source": {"commit": "a" * 40},
            }
        )
    )
    refs = list(release.database_refs(service.database, "paper", evidence))
    assert refs.count(("a" * 40, "open paper position")) == 3
    assert refs.count(("a" * 40, "pending paper attempt")) == 1
    assert service.database.read_bytes() == before

    with sqlite3.connect(service.database) as db:
        db.execute("CREATE TABLE alien (x TEXT)")
    with pytest.raises(ValueError, match="canonical paper execution schema"):
        with read_execution(service.database):
            pytest.fail("alien schema was accepted")
    with sqlite3.connect(service.database) as db:
        db.execute("DROP TABLE alien")
        db.execute("DROP TABLE approvals")
    with pytest.raises(ValueError, match="canonical paper execution schema"):
        with read_execution(service.database):
            pytest.fail("incomplete schema was accepted")


def test_decimal_approval_validation_and_plan_idempotency(tmp_path):
    service = decimal_service(tmp_path)
    data, facts = crypto_report("BTCUSDT", price="80000", step="0.0001")
    facts["report_version"] = "v01"
    plan = service.plan(data, facts, now=PREOPEN)
    assert service.plan(data, facts, now=PREOPEN) == plan
    assert service.current_plan(plan["id"]) == (plan, PREOPEN)
    (line,) = plan["lines"]
    assert line["quantity"] == "0.0025"

    for invalid in ("0.0024", 0.0025, True):
        assert not service.approve(
            plan["id"],
            approval(plan, selection=[line | {"quantity": invalid}]),
            now=PREOPEN,
        )
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    assert service.has_approval(plan["id"])
    status = service.status(now=PREOPEN)
    (approved,) = status["results"]
    assert approved["approved"] == approved["quantity"] == "0.0025"
    status.pop("holdings")
    day = date.fromisoformat(data["date"])
    assert "申请数量 0.0025 · 批准数量 0.0025" in paper_public.render_simulation(
        status,
        day,
        "v01",
    )
    status["results"] = [
        approved
        | {
            "filled": "0.001",
            "remaining": "0.0015",
            "state": "active",
            "active": True,
            "reason": None,
        }
    ]
    assert "部分成交 · 已成交 0.001 · 剩余 0.0015" in paper_public.render_simulation(
        status,
        day,
        "v01",
    )
    status["results"] = [
        approved
        | {
            "filled": 40,
            "remaining": 60,
            "quantity": 100,
            "approved": 100,
            "code": "US.STOCK",
            "state": "active",
            "active": True,
            "reason": None,
        }
    ]
    assert paper_public.render_simulation(status, day, "v01") == (
        '        <p class="positions-note">模拟开仓记录</p>\n'
        '        <ul role="list"><li>US.STOCK · 部分成交 · 已成交 40 · 剩余 60'
        " · 有活动委托 · 做多 · 申请数量 100 · 批准数量 100</li></ul>"
    )

    now = PREOPEN + timedelta(seconds=1)
    assert service.approve(
        plan["id"],
        approval(plan, now, decision="deny", event_id="withdraw"),
        now=now,
    )
    assert not service.has_approval(plan["id"])
    (withdrawn,) = service.status(now=now)["results"]
    assert withdrawn["state"] == "denied" and type(withdrawn["approved"]) is int
    assert withdrawn["approved"] == 0
    with sqlite3.connect(service.database) as db:
        assert db.execute("SELECT quantity FROM approvals").fetchone() == ("0",)

    cancelled = {
        **withdrawn,
        "item": line["item"],
        "attempt": "TV3" + "1" * 25,
        "state": "cancelled",
        "reconciled": True,
    }
    results = paper_cli.public_results(
        plan["id"],
        [
            cancelled | {"remaining": "0"},
            cancelled | {"remaining": "0.0025"},
        ],
    )["results"]
    assert all(row["reconciled"] for row in results)
    assert [row["remaining"] for row in results] == ["0", "0.0025"]
    assert all("retry_reply" not in row for row in results)


def test_decimal_reply_quantities_round_trip_as_authorization(tmp_path):
    class ScopedCryptoBroker(CryptoBroker):
        def account_scope(self):
            return {
                "paper-crypto": {
                    "identity": "fixture-crypto-account",
                    "market": "CRYPTO",
                    "category": "crypto",
                    "currency": "USDT",
                    "multipliers": {},
                }
            }

    broker = ScopedCryptoBroker()
    service = decimal_service(tmp_path, broker)
    data, facts = crypto_report("COIN", price="20000000000", step="0.00000001")
    frozen = FrozenReport(
        data,
        {},
        {
            "report_date": data["date"],
            "revision": "v01",
            "projection_sha256": "a" * 64,
            "selection_sha256": "b" * 64,
        },
    )
    facts.update(
        report_version="v01", report_revision=1, daily_evidence_hash=frozen.digest
    )
    plan = service.plan(data, facts, now=PREOPEN)
    (line,) = plan["lines"]
    assert line["quantity"] == "0.00000001"
    quantity = Decimal("0.00000001")
    reply = approval(plan, selection=[line | {"quantity": quantity}])
    assert service.approve(plan["id"], reply, now=PREOPEN)

    (submitted,) = service.submit(plan["id"], now=OPEN)
    assert submitted["state"] == "active"
    assert broker.orders[0][2] == quantity
    with read_execution(service.database) as (db, schema):
        snapshot = report_execution(db, schema, frozen)
        attempt, _, _, _ = authorized_attempt(submitted["attempt"], snapshot)
        assert attempt["quantity"] == "0.00000001"

    now = OPEN + timedelta(seconds=2)
    broker.reconciled = {"state": "cancelled", "id": "order-1", "filled": "0"}
    (cancelled,) = service.reconcile(plan["id"], now=now)
    now += timedelta(seconds=1)
    reply = retry_reply(plan, cancelled, now, quantity)
    assert service.approve(plan["id"], reply, now=now)
    broker.reply = {"state": "filled", "id": "order-2", "filled": "0.00000001"}
    (retried,) = service.submit(plan["id"], now=now, retry=True)
    assert retried["state"] == "filled"
    assert [order[2] for order in broker.orders] == [quantity, quantity]
    with read_execution(service.database) as (db, schema):
        snapshot = report_execution(db, schema, frozen)
        attempt, _, _, _ = authorized_attempt(retried["attempt"], snapshot)
        assert attempt["filled"] == "0.00000001"
        bodies = [
            json.loads(row["body"]) for row in db.execute("SELECT body FROM replies")
        ]
        assert [body["items"][0]["quantity"] for body in bodies] == ["0.00000001"] * 2


def test_canonical_late_reply_preserves_integer_authorization(tmp_path):
    service = decimal_service(tmp_path, Broker())
    service.recheck_late = lambda line, now: (line, None)
    plan = service.plan(*report("STOCK"), now=PREOPEN)
    now = OPEN + timedelta(seconds=1)
    reply = approval(plan, now, late_timing_disclosed=True)
    assert service.approve(plan["id"], reply, now=now)

    for invalid in ("100", 100.0, True, None):
        changed = reply | {"items": [reply["items"][0] | {"quantity": invalid}]}
        (rejected,) = service.submit(plan["id"], now=now, late_reply=changed)
        assert rejected["reason"] == "late_not_authorized"
        assert not service.broker.orders

    (submitted,) = service.submit(plan["id"], now=now, late_reply=reply)
    assert submitted["state"] == "active"
    assert [order[2] for order in service.broker.orders] == [100]
    with sqlite3.connect(service.database) as db:
        (body,) = db.execute("SELECT body FROM replies").fetchone()
        assert type(json.loads(body)["items"][0]["quantity"]) is int


def test_integer_odd_lot_retry_preserves_baseline_contract(tmp_path):
    broker = Broker()
    broker.capacity = lambda line: 50
    service = decimal_service(tmp_path, broker)
    data, facts = report("STOCK")
    facts["instruments"]["STOCK"]["route"]["value"]["lot"] = 10
    plan = service.plan(data, facts, now=PREOPEN)
    assert plan["lines"][0]["quantity"] == 50
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    broker.reply = {"state": "active", "id": "stock-1", "filled": 1}
    (submitted,) = service.submit(plan["id"], now=OPEN)
    assert submitted["remaining"] == 49
    now = OPEN + timedelta(seconds=2)
    broker.reconciled = {"state": "cancelled", "id": "stock-1", "filled": 1}
    (cancelled,) = service.reconcile(plan["id"], now=now)
    now += timedelta(seconds=1)
    assert service.approve(plan["id"], retry_reply(plan, cancelled, now, 49), now=now)
    broker.reply = {"state": "filled", "id": "stock-2", "filled": 49}
    (retried,) = service.submit(plan["id"], now=now, retry=True)
    assert retried["state"] == "filled"
    assert [order[2] for order in broker.orders] == [50, 49]
    assert all(type(order[2]) is int for order in broker.orders)


def test_fractional_retry_still_requires_a_step_multiple(tmp_path):
    service = decimal_service(tmp_path)
    plan = service.plan(*crypto_report("COIN"), now=PREOPEN)
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    service.broker.reply = {"state": "active", "id": "coin-1", "filled": "0.0005"}
    service.submit(plan["id"], now=OPEN)
    now = OPEN + timedelta(seconds=2)
    service.broker.reconciled = {
        "state": "cancelled",
        "id": "coin-1",
        "filled": "0.0005",
    }
    (cancelled,) = service.reconcile(plan["id"], now=now)
    assert cancelled["remaining"] == "0.0025"
    now += timedelta(seconds=1)
    assert not service.approve(
        plan["id"],
        retry_reply(plan, cancelled, now, "0.0025"),
        now=now,
    )
    service.submit(plan["id"], now=now, retry=True)
    assert len(service.broker.orders) == 1


def test_plan_notional_preserves_integer_fingerprint_and_exact_fractional_text(
    tmp_path,
):
    stock_path, coin_path = tmp_path / "stock", tmp_path / "coin"
    stock_path.mkdir()
    coin_path.mkdir()
    stock_broker = Broker()
    stock_broker.capacity = lambda line: 50
    stock = decimal_service(stock_path, stock_broker)
    data, facts = report("STOCK")
    facts["instruments"]["STOCK"]["route"]["value"]["reference_price"] = "2E+1"
    (stock_line,) = stock.plan(data, facts, now=PREOPEN)["lines"]
    assert (stock_line["quantity"], stock_line["notional"]) == (50, "1.00E+3")

    coin_broker = CryptoBroker()
    coin_broker.capacity = lambda line: "0.00000001"
    coin = decimal_service(coin_path, coin_broker)
    (coin_line,) = coin.plan(
        *crypto_report("COIN", price="1", step="0.00000001"),
        now=PREOPEN,
    )["lines"]
    assert (coin_line["quantity"], coin_line["notional"]) == (
        "0.00000001",
        "0.00000001",
    )


@pytest.mark.parametrize(("filled", "allowed"), [(1, False), (5, True)])
def test_integer_step_crypto_retry_still_requires_a_step_multiple(
    tmp_path, filled, allowed
):
    broker = CryptoBroker()
    broker.capacity = lambda line: 20
    service = decimal_service(tmp_path, broker)
    plan = service.plan(*crypto_report("COIN", price="20", step="5"), now=PREOPEN)
    (line,) = plan["lines"]
    assert line["quantity"] == 10 and line["step_size"] == "5"
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    broker.reply = {"state": "active", "id": "coin-1", "filled": filled}
    (submitted,) = service.submit(plan["id"], now=OPEN)
    assert submitted["state"] == "active"
    now = OPEN + timedelta(seconds=2)
    broker.reconciled = {"state": "cancelled", "id": "coin-1", "filled": filled}
    (cancelled,) = service.reconcile(plan["id"], now=now)
    assert cancelled["remaining"] == 10 - filled
    now += timedelta(seconds=1)
    retry = retry_reply(plan, cancelled, now, 10 - filled)
    assert service.approve(plan["id"], retry, now=now) is allowed
