"""Exercise simulated broker routing with offline adapters."""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_paper_entry import (
    OPEN,
    PREOPEN,
    OpenD,
    approval,
    offline_reply,
    paper_settings,
    prepare,
    session,
)

from trend_v3 import paper_broker, paper_entry
from trend_v3.paper_futu import BrokerUnavailable, FutuPaperBroker
from trend_v3.paper_risk import Portfolio
from trend_v3.paper_store import DANGER_AUTHORIZATIONS, transaction


class FakeBroker:
    environment = "SIMULATE"

    def __init__(self, alias, market, category, currency, products):
        self.alias = alias
        self.accounts = {
            alias: dict(
                identity=f"{alias}-id",
                market=market,
                category=category,
                currency=currency,
                multipliers={},
            )
        }
        self.balances = {
            alias: dict(
                identity=f"{alias}-id",
                currency=currency,
                environment="SIMULATE",
                markets=[market],
                products=products,
                net_value="10000",
                available="10000",
                positions=[],
                orders=[],
            )
        }
        self.calls = []
        self.orders = []
        self.close_error = None

    def account_scope(self):
        return deepcopy(self.accounts)

    def planning_account(self, *terms):
        self.calls.append(("account", terms))
        return self.alias

    def planning_quote(self, method, **parameters):
        self.calls.append((method, parameters))
        return self.alias

    def snapshot(self):
        return deepcopy(self.balances)

    def close(self):
        self.calls.append(("close",))
        if self.close_error is not None:
            raise self.close_error

    def restore_scope(self, expected):
        self.calls.append(("restore_scope", deepcopy(expected)))
        if expected != self.accounts:
            raise BrokerUnavailable("child scope changed")

    def receipt_reader(self):
        return FakeReader(self)

    def capacity(self, line):
        self.calls.append(("capacity", line["code"]))
        return 100

    def market_open(self, line, **kwargs):
        self.calls.append(("market_open", line["code"], kwargs))
        return True

    def exit_inventory(self, line):
        self.calls.append(("exit_inventory", line["code"]))
        return self.alias

    def place_market(self, line, quantity, token, *, deadline=None, on_submit=None):
        self.orders.append((line["code"], quantity, token, deadline, on_submit))
        return self.alias

    def find_order(self, line, token, known_id, quantity):
        self.calls.append(("find_order", line["code"], token, known_id, quantity))
        return self.alias


class FakeReader:
    environment = "SIMULATE"

    def __init__(self, broker):
        self.broker = broker
        self.closed = False

    def restore_scope(self, expected):
        self.broker.restore_scope(expected)

    def snapshot(self):
        return self.broker.snapshot()

    def find_order(self, line, token, known_id, quantity):
        return self.broker.find_order(line, token, known_id, quantity)

    def close(self):
        self.closed = True


def fake_routes():
    futu = FakeBroker("paper-us", "US", "securities", "USD", ["stock", "etf"])
    crypto = FakeBroker("paper-crypto", "CRYPTO", "crypto", "USDT", ["crypto"])
    return (
        futu,
        crypto,
        [
            paper_broker.futu_route(futu),
            paper_broker.BrokerRoute("crypto", crypto, {"CRYPTO", "CC"}, {"crypto"}),
        ],
    )


def trading_line(**overrides):
    return {
        "market": "US",
        "product": "stock",
        "code": "US.STOCK",
        "account": "paper-us",
        "account_identity": "paper-us-id",
        "currency": "USD",
        "lot": 1,
        "reference_price": "20",
        "multiplier": "1",
        **overrides,
    }


def test_composite_broker_fail_closed_construction_and_missing_routes():
    futu, crypto, routes = fake_routes()
    route, crypto_route = routes
    for invalid in (
        [],
        [route, paper_broker.BrokerRoute(route.name, crypto, {"CC"}, {"crypto"})],
        [route, paper_broker.BrokerRoute("overlap", crypto, {"US"}, {"stock"})],
        [paper_broker.BrokerRoute("empty-markets", futu, set(), {"stock"})],
        [paper_broker.BrokerRoute("empty-products", futu, {"US"}, set())],
    ):
        with pytest.raises(ValueError):
            paper_broker.CompositePaperBroker(invalid)

    crypto.environment = "REAL"
    with pytest.raises(ValueError):
        paper_broker.CompositePaperBroker(routes)
    crypto.environment = "SIMULATE"
    crypto.accounts[futu.alias] = crypto.accounts.pop(crypto.alias)
    with pytest.raises(ValueError):
        paper_broker.CompositePaperBroker(routes)
    crypto.accounts[crypto.alias] = crypto.accounts.pop(futu.alias)
    crypto.accounts[crypto.alias]["identity"] = futu.accounts[futu.alias]["identity"]
    with pytest.raises(ValueError):
        paper_broker.CompositePaperBroker(routes)
    crypto.accounts[crypto.alias]["identity"] = "paper-crypto-id"

    broker = paper_broker.CompositePaperBroker(routes)
    assert broker.environment == "SIMULATE"
    for params in (
        {},
        {"code_list": []},
        {"code": "UNKNOWN.STOCK"},
        {"market": "HK", "code": "US.STOCK"},
        {"code_list": ["US.STOCK", "CC.BTCUSDT"]},
        {"product": "stock", "stock_type": "FUTURE", "market": "US"},
        {"market": "US", "product": "crypto"},
    ):
        with pytest.raises(BrokerUnavailable):
            broker.planning_quote("quote", **params)
    with pytest.raises(BrokerUnavailable):
        broker.planning_account("XX", "stock", "USD", "XX.STOCK", "1")

    for line in (
        trading_line(market="XX"),
        trading_line(account=crypto.alias),
        trading_line(account_identity="paper-crypto-id"),
    ):
        for method in (broker.capacity, broker.market_open, broker.exit_inventory):
            with pytest.raises(BrokerUnavailable):
                method(line)
        with pytest.raises(BrokerUnavailable):
            broker.place_market(line, 1, "token")
        with pytest.raises(BrokerUnavailable):
            broker.find_order(line, "token", None, 1)
    assert not futu.calls and not crypto.calls
    assert not futu.orders and not crypto.orders

    with pytest.raises(BrokerUnavailable):
        broker.planning_quote("get_future_info", code="CC.BTCUSDT")
    split_securities = [
        paper_broker.BrokerRoute("stocks", futu, {"US"}, {"stock"}),
        paper_broker.BrokerRoute("funds", crypto_route.broker, {"US"}, {"etf"}),
    ]
    with pytest.raises(BrokerUnavailable):
        paper_broker.CompositePaperBroker(split_securities).planning_quote(
            "quote",
            code="US.STOCK",
        )

    def discover_collision(*args):
        crypto.accounts[futu.alias] = {"identity": "new-discovery"}
        return futu.alias

    crypto.planning_account = discover_collision
    with pytest.raises(BrokerUnavailable):
        broker.planning_account("CRYPTO", "crypto", "USDT", "CC.BTCUSDT", "1")
    with pytest.raises(BrokerUnavailable):
        broker.account_scope()


def test_composite_broker_dual_fake_routing_and_account_isolation():
    futu, crypto, routes = fake_routes()
    broker = paper_broker.CompositePaperBroker(routes)
    stock = trading_line()
    coin = trading_line(
        market="CRYPTO",
        product="crypto",
        code="CC.BTCUSDT",
        account=crypto.alias,
        account_identity="paper-crypto-id",
        currency="USDT",
        lot="0.001",
        step_size="0.001",
        reference_price="64000",
    )
    assert (
        broker.planning_quote(
            "get_stock_basicinfo",
            market="US",
            stock_type="STOCK",
            code_list=["US.STOCK"],
        )
        == futu.alias
    )
    assert (
        broker.planning_quote("get_future_info", code_list=["US.MES2612"]) == futu.alias
    )
    assert (
        broker.planning_quote(
            "get_market_snapshot",
            code_list=["US.STOCK", "HK.00700"],
        )
        == futu.alias
    )
    assert broker.planning_quote("quote", market="CN", code="SH.600000") == futu.alias
    assert (
        broker.planning_quote(
            "quote",
            market="CRYPTO",
            product="crypto",
            code="CC.BTCUSDT",
        )
        == crypto.alias
    )
    assert (
        broker.planning_account("US", "stock", "USD", stock["code"], "1") == futu.alias
    )
    assert (
        broker.planning_account("CRYPTO", "crypto", "USDT", coin["code"], "1")
        == crypto.alias
    )
    assert broker.account_scope() == futu.accounts | crypto.accounts

    futu.balances[futu.alias].update(
        net_value="100000",
        available="1500",
        positions=[dict(code="US.OTHER", quantity=10, notional="1200", currency="USD")],
    )
    crypto.balances[crypto.alias].update(
        net_value="10000",
        available="130",
        orders=[
            dict(code="CC.OTHER", quantity="0.001", notional="80", currency="USDT")
        ],
    )
    accounts = broker.snapshot()
    assert accounts == futu.balances | crypto.balances
    portfolio = Portfolio(accounts)
    assert portfolio.quantity(stock) == (75, None)
    assert portfolio.quantity(coin) == (Decimal("0.002"), None)
    assert portfolio.gross == {futu.alias: Decimal("1200"), crypto.alias: Decimal("80")}

    for line, child, quantity in ((stock, futu, 75), (coin, crypto, Decimal("0.002"))):
        assert broker.capacity(line) == 100
        assert broker.market_open(line)
        assert broker.market_open(line, after_close=True)
        assert broker.exit_inventory(line) == child.alias
        def callback():
            pass
        assert (
            broker.place_market(
                line,
                quantity,
                "token",
                deadline="deadline",
                on_submit=callback,
            )
            == child.alias
        )
        assert broker.find_order(line, "token", "known", quantity) == child.alias
        assert child.calls[-5:] == [
            ("capacity", line["code"]),
            ("market_open", line["code"], {}),
            ("market_open", line["code"], {"after_close": True}),
            ("exit_inventory", line["code"]),
            ("find_order", line["code"], "token", "known", quantity),
        ]
        assert child.orders == [(line["code"], quantity, "token", "deadline", callback)]

    original = crypto.balances
    for malformed in (
        {crypto.alias: original[crypto.alias] | {"environment": "REAL"}},
        {futu.alias: original[crypto.alias]},
        {crypto.alias: original[crypto.alias] | {"identity": "paper-us-id"}},
        {crypto.alias: original[crypto.alias] | {"markets": ["CRYPTO", "US"]}},
        {crypto.alias: original[crypto.alias] | {"products": ["crypto", "stock"]}},
    ):
        crypto.balances = malformed
        with pytest.raises(BrokerUnavailable):
            broker.snapshot()
    crypto.balances = original

    broker.close()
    assert futu.calls[-1] == crypto.calls[-1] == ("close",)
    futu.close_error = RuntimeError("first close failed")
    crypto.close_error = RuntimeError("second close failed")
    with pytest.raises(RuntimeError, match="first close failed"):
        broker.close()
    assert futu.calls[-2:] == crypto.calls[-2:] == [("close",), ("close",)]


def test_composite_broker_restore_scope_and_readonly_receipt_reader():
    futu, crypto, routes = fake_routes()
    futures_alias = "paper-us-futures"
    futu.accounts[futures_alias] = {
        "identity": "futures-id",
        "category": "futures",
        "market": "FUTURES_SIMULATE_US",
        "currency": "USD",
        "multipliers": {"US.MES2612": "5"},
    }
    futu.balances[futures_alias] = futu.balances[futu.alias] | {
        "identity": "futures-id",
        "products": ["future"],
    }
    broker = paper_broker.CompositePaperBroker(routes)
    scope = broker.account_scope()
    broker.restore_scope(scope)
    assert futu.calls == [("restore_scope", futu.accounts)]
    assert crypto.calls == [("restore_scope", crypto.accounts)]
    broker.restore_scope(futu.accounts)
    assert futu.calls == [("restore_scope", futu.accounts)] * 2
    assert crypto.calls == [("restore_scope", crypto.accounts)]
    for bad in (
        {},
        {"missing": {"identity": "incomplete"}},
        scope | {crypto.alias: scope[crypto.alias] | {"market": "US"}},
        scope | {crypto.alias: scope[crypto.alias] | {"identity": "changed"}},
        scope | {crypto.alias: scope[crypto.alias] | {"identity": "paper-us-id"}},
        scope
        | {futures_alias: scope[futures_alias] | {"multipliers": {"US.MES2612": "50"}}},
        {alias: account for alias, account in scope.items() if alias != futu.alias},
    ):
        with pytest.raises(BrokerUnavailable):
            broker.restore_scope(bad)

    real_restore = crypto.restore_scope
    crypto.restore_scope = lambda expected: None
    with pytest.raises(BrokerUnavailable):
        broker.restore_scope(
            scope | {crypto.alias: scope[crypto.alias] | {"identity": "changed"}}
        )
    crypto.restore_scope = real_restore

    futu_reader, crypto_reader = FakeReader(futu), FakeReader(crypto)
    futu.receipt_reader = lambda: futu_reader
    crypto.receipt_reader = lambda: crypto_reader
    reader = broker.receipt_reader()
    assert reader.environment == "SIMULATE"
    assert {attr for attr in dir(reader) if not attr.startswith("_")} == {
        "environment",
        "snapshot",
        "restore_scope",
        "find_order",
        "close",
    }
    reader.restore_scope(scope)
    reader.restore_scope(futu.accounts)
    assert reader.snapshot() == futu.balances | crypto.balances
    assert reader.find_order(trading_line(), "token", "known", 1) == futu.alias
    with pytest.raises(BrokerUnavailable):
        reader.find_order(trading_line(account=crypto.alias), "token", "known", 1)
    reader.close()
    assert futu_reader.closed and crypto_reader.closed
    assert futu.calls[-1] != ("close",) and crypto.calls[-1] != ("close",)

    def broken_reader():
        raise BrokerUnavailable("reader creation failed")

    for invalid_reader in (broken_reader, lambda: futu):
        futu_reader = FakeReader(futu)
        crypto.receipt_reader = invalid_reader
        with pytest.raises(BrokerUnavailable):
            broker.receipt_reader()
        assert futu_reader.closed
    for invalid_attr in ("environment", "place_market"):
        futu_reader = FakeReader(futu)
        crypto_reader = FakeReader(crypto)
        setattr(crypto_reader, invalid_attr, "REAL")
        crypto.receipt_reader = lambda: crypto_reader
        with pytest.raises(BrokerUnavailable):
            broker.receipt_reader()
        assert futu_reader.closed and crypto_reader.closed


def test_composite_broker_single_futu_equivalence(tmp_path):
    class ReceiptOpenD(OpenD):
        balances_available = True

        def accinfo_query(self, **params):
            if not self.balances_available:
                return -1, "balance snapshot unavailable"
            return super().accinfo_query(**params)

    def lifecycle(path, wrap):
        path.mkdir()
        sdk = ReceiptOpenD()
        futu = FutuPaperBroker(paper_settings(), sdk=sdk)
        broker = (
            paper_broker.CompositePaperBroker([paper_broker.futu_route(futu)])
            if wrap
            else futu
        )
        service = paper_entry.PaperEntry(
            path / "state.sqlite3", broker, session(), verify_reply=offline_reply
        )
        plan = prepare(service, "STOCK")
        assert service.approve(plan["id"], approval(plan), now=PREOPEN)
        submitted = service.submit(plan["id"], now=OPEN)
        assert submitted[0]["state"] == "active"
        (write,) = sdk.writes
        receipt = write | {
            "order_id": "paper-a",
            "order_status": "SUBMITTED",
            "dealt_qty": 0,
        }
        sdk.history = [receipt]
        first_read = service.reconcile(plan["id"], now=OPEN + timedelta(seconds=1))

        reader = broker.receipt_reader()
        assert not hasattr(reader, "place_market")
        receipt_service = paper_entry.PaperEntry(service.database, reader, session())
        sdk.history = [
            receipt
            | {
                "order_status": "FILLED_ALL",
                "dealt_qty": 100,
                "dealt_avg_price": "20",
            }
        ]
        sdk.positions = [
            {
                "acc_id": 42,
                "code": "US.STOCK",
                "qty": 100,
                "market_val": "2000",
                "currency": "USD",
                "cost_price_valid": True,
                "cost_price": "20",
            }
        ]
        # An independently verifiable receipt remains readable even when balances
        # needed for the holdings projection are unavailable.
        sdk.balances_available = False
        later = OPEN + timedelta(seconds=2)
        final_read = receipt_service.reconcile(plan["id"], now=later)
        failed_balance_status = service.status(now=later)
        sdk.balances_available = True
        later += timedelta(seconds=1)
        final_status_read = receipt_service.reconcile(plan["id"], now=later)
        final_status = service.status(now=later)
        reader.close()
        broker.close()
        return (
            plan,
            broker.account_scope(),
            submitted,
            first_read,
            final_read,
            failed_balance_status,
            final_status_read,
            final_status,
            sdk.writes,
        )

    direct = lifecycle(tmp_path / "direct", False)
    routed = lifecycle(tmp_path / "routed", True)
    assert direct == routed
    assert direct[4][0]["filled"] == 100
    (position,) = direct[7]["holdings"]["positions"]
    assert position["quantity"] == "100" and Decimal(position["average_entry"]) == 20


@pytest.mark.parametrize(
    "line",
    [
        trading_line(account="unknown-account"),
        trading_line(account="paper-removed", account_identity="paper-removed-id"),
        trading_line(account_identity="expired-id"),
        trading_line(account_identity="paper-us-secondary-id"),
        trading_line(account_identity=None),
    ],
    ids=["unknown-alias", "removed-alias", "expired-id", "unpaired-id", "missing-id"],
)
@pytest.mark.parametrize(
    "operation",
    [
        "capacity",
        "market_open",
        "exit_inventory",
        "place_market",
        "find_order",
        "receipt",
    ],
)
def test_composite_rejects_unverified_account_pairs(line, operation):
    futu, crypto, routes = fake_routes()
    for alias in ("paper-us-secondary", "paper-removed"):
        futu.accounts[alias] = futu.accounts[futu.alias] | {"identity": f"{alias}-id"}
    broker = paper_broker.CompositePaperBroker(routes)
    del futu.accounts["paper-removed"]
    reader = broker.receipt_reader()
    arg_lists = {"place_market": (1, "token"), "find_order": ("token", None, 1)}
    if operation == "receipt":
        method, args = reader.find_order, arg_lists["find_order"]
    else:
        method, args = getattr(broker, operation), arg_lists.get(operation, ())
    with pytest.raises(BrokerUnavailable):
        method(line, *args)
    assert not futu.calls and not crypto.calls
    assert not futu.orders and not crypto.orders
    reader.close()


def test_restore_scope_disambiguates_shared_market_and_category():
    stocks = FakeBroker("paper-us", "US", "securities", "USD", ["stock"])
    funds = FakeBroker("paper-etf", "US", "securities", "USD", ["etf"])
    broker = paper_broker.CompositePaperBroker(
        [
            paper_broker.BrokerRoute("stocks", stocks, {"US"}, {"stock"}),
            paper_broker.BrokerRoute("funds", funds, {"US"}, {"etf"}),
        ]
    )
    scope = broker.account_scope()
    reader = broker.receipt_reader()
    for adapter in (broker, reader):
        adapter.restore_scope(scope)
        adapter.restore_scope(funds.accounts)
        assert (
            adapter.find_order(trading_line(), "stock-token", "stock-order", 1)
            == stocks.alias
        )
        fund = trading_line(
            product="etf",
            account=funds.alias,
            account_identity="paper-etf-id",
        )
        assert adapter.find_order(fund, "fund-token", "fund-order", 1) == funds.alias
        with pytest.raises(BrokerUnavailable):
            adapter.restore_scope({"unknown": scope[stocks.alias]})
        with pytest.raises(BrokerUnavailable):
            adapter.restore_scope({stocks.alias: scope[funds.alias]})
    reader.close()


@pytest.mark.parametrize("failed_route", ["futu", "crypto"])
def test_composite_receipt_restore_does_not_fetch_child_balances(
    failed_route, monkeypatch
):
    futu, crypto, routes = fake_routes()
    broker = paper_broker.CompositePaperBroker(routes)
    reader = broker.receipt_reader()
    balance_queries = []

    def unavailable():
        balance_queries.append(failed_route)
        raise BrokerUnavailable("balance snapshot unavailable")

    child = futu if failed_route == "futu" else crypto
    monkeypatch.setattr(child, "snapshot", unavailable)
    reader.restore_scope(broker.account_scope())
    assert (
        reader.find_order(trading_line(), "stock-token", "stock-order", 1) == futu.alias
    )
    coin = trading_line(
        market="CRYPTO",
        product="crypto",
        code="CC.COIN",
        account=crypto.alias,
        account_identity="paper-crypto-id",
    )
    assert (
        reader.find_order(coin, "coin-token", "coin-order", Decimal("0.001"))
        == crypto.alias
    )
    assert balance_queries == []
    reader.close()


def test_wrapped_futu_receipt_restores_scope_during_balance_outage(
    tmp_path, monkeypatch
):
    sdk = OpenD()
    futu = FutuPaperBroker(paper_settings(), sdk=sdk)
    broker = paper_broker.CompositePaperBroker([paper_broker.futu_route(futu)])
    service = paper_entry.PaperEntry(
        tmp_path / "state.sqlite3",
        broker,
        session(),
        verify_reply=offline_reply,
    )
    plan = prepare(service, "STOCK")
    (line,) = plan["lines"]
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    (submitted,) = service.submit(plan["id"], now=OPEN)
    assert submitted["state"] == "active"
    (write,) = sdk.writes
    sdk.history = [
        write
        | {
            "order_id": "paper-a",
            "order_status": "FILLED_ALL",
            "dealt_qty": 100,
            "dealt_avg_price": "20",
        }
    ]
    balance_queries = []

    def unavailable(**params):
        balance_queries.append(params)
        return -1, "balance snapshot unavailable"

    monkeypatch.setattr(sdk, "accinfo_query", unavailable)
    reader = broker.receipt_reader()
    reader.restore_scope(plan["account_scope"])
    receipt = reader.find_order(line, submitted["attempt"], "paper-a", 100)
    assert receipt["state"] == "filled" and receipt["filled"] == 100
    assert balance_queries == []
    reader.close()
    broker.close()


def stock_and_crypto_futu():
    class CryptoContext(OpenD):
        def get_acc_list(self):
            _, (account,) = super().get_acc_list()
            return 0, [account | {"acc_id": 43, "trdmarket_auth": ["CRYPTO"]}]

        def query(self, kind, params, rows):
            assert params["trd_env"] == "SIMULATE" and params["acc_id"] == 43
            return 0, rows

        def accinfo_query(self, **params):
            return self.query(
                "funds",
                params,
                [
                    {
                        "currency": "USDT",
                        "total_assets": "3000",
                        "available_funds": "2000",
                    }
                ],
            )

    class StocksAndCryptoOpenD(OpenD):
        def OpenCryptoTradeContext(self, **address):
            return CryptoContext()

    config = paper_settings()
    config["accounts"]["paper-futu-crypto"] = {
        "id": 43,
        "category": "crypto",
        "trade_market": "CRYPTO",
        "currency": "USDT",
    }
    return FutuPaperBroker(config, sdk=StocksAndCryptoOpenD())


def test_futu_route_preserves_explicit_simulated_crypto_scope():
    direct = stock_and_crypto_futu()
    child = stock_and_crypto_futu()
    route = paper_broker.futu_route(child)
    wrapped = paper_broker.CompositePaperBroker([route])
    scope = direct.account_scope()
    assert wrapped.account_scope() == scope
    assert wrapped.snapshot() == direct.snapshot()
    assert wrapped.restore_scope(scope) == direct.restore_scope(scope)
    reader = wrapped.receipt_reader()
    reader.restore_scope(scope)
    assert reader.snapshot() == direct.snapshot()
    reader.close()

    _, _, (_, other_crypto) = fake_routes()
    with pytest.raises(ValueError, match="overlapping"):
        paper_broker.CompositePaperBroker([route, other_crypto])
    wrapped.close()
    direct.close()


def test_reconcile_restores_autodiscovered_futu_scope_after_restart(tmp_path):
    class ReceiptOpenD(OpenD):
        def accinfo_query(self, **params):
            self.query("balance-outage", params, [])
            return -1, "balance snapshot unavailable"

    results = []
    for wrap in (False, True):
        initial_sdk = OpenD()
        initial_futu = FutuPaperBroker({"port": 11111}, sdk=initial_sdk)
        initial = initial_futu
        if wrap:
            initial = paper_broker.CompositePaperBroker(
                [paper_broker.futu_route(initial)]
            )
        assert (
            initial.planning_account("US", "stock", "USD", "US.STOCK", "1")
            == "paper-us"
        )
        database = tmp_path / f"state-{wrap}.sqlite3"
        service = paper_entry.PaperEntry(
            database,
            initial,
            session(),
            verify_reply=offline_reply,
        )
        plan = prepare(service, "STOCK")
        assert service.approve(plan["id"], approval(plan), now=PREOPEN)
        (submitted,) = service.submit(plan["id"], now=OPEN)
        assert submitted["state"] == "active" and submitted["filled"] == 0
        (write,) = initial_sdk.writes
        initial.close()

        restarted_sdk = ReceiptOpenD()
        restarted_sdk.history = [
            write
            | {
                "order_id": "paper-a",
                "order_status": "FILLED_ALL",
                "dealt_qty": 100,
                "dealt_avg_price": "20",
            }
        ]
        restarted_futu = FutuPaperBroker({"port": 11111}, sdk=restarted_sdk)
        restarted = restarted_futu
        if wrap:
            restarted = paper_broker.CompositePaperBroker(
                [paper_broker.futu_route(restarted)]
            )
        assert restarted.account_scope() == {}
        resumed = paper_entry.PaperEntry(database, restarted, session())
        now = OPEN + timedelta(seconds=1)

        if wrap:
            restarted_sdk.environment = "REAL"
            (unverified,) = resumed.reconcile(plan["id"], now=now)
            assert unverified["state"] == "active" and unverified["filled"] == 0
            assert restarted_sdk.calls == []
            restarted_sdk.environment = "SIMULATE"

        (filled,) = resumed.reconcile(plan["id"], now=now)
        assert (filled["state"], filled["filled"]) == ("filled", 100), wrap
        assert restarted.account_scope() == plan["account_scope"]
        assert restarted_sdk.calls[0][0] == "orders"
        assert not restarted_sdk.writes
        if wrap:
            restarted_sdk.calls.clear()
            (line,) = plan["lines"]
            for changed in (
                line | {"account": "removed"},
                line | {"account_identity": "stale"},
            ):
                with pytest.raises(BrokerUnavailable):
                    restarted.find_order(changed, submitted["attempt"], "paper-a", 100)
            assert restarted_sdk.calls == [] and not restarted_sdk.writes
        results.append(filled)
        restarted.close()
    assert results[0] == results[1]


def test_futu_route_rejects_unconfigured_market_product_pairs(monkeypatch):
    futu = stock_and_crypto_futu()
    broker = paper_broker.CompositePaperBroker([paper_broker.futu_route(futu)])
    scope = broker.account_scope()
    broker.restore_scope(scope)
    balances = broker.snapshot()
    assert set(balances) == {"paper-us", "paper-futu-crypto"}
    assert broker.planning_account("US", "stock", "USD", "US.STOCK", "1") == "paper-us"
    calls = []

    def unexpected(*args, **kwargs):
        calls.append((args, kwargs))

    for method in (
        "planning_account",
        "planning_quote",
        "place_market",
        "restore_scope",
    ):
        monkeypatch.setattr(futu, method, unexpected)
    for market, product in (("US", "crypto"), ("CRYPTO", "stock")):
        with pytest.raises(BrokerUnavailable):
            broker.planning_account(market, product, "USD", "US.STOCK", "1")
        with pytest.raises(BrokerUnavailable):
            broker.planning_quote("quote", market=market, product=product)
        line = trading_line(
            market=market,
            product=product,
            account_identity=scope["paper-us"]["identity"],
        )
        with pytest.raises(BrokerUnavailable):
            broker.place_market(line, 1, "token")
    broken_scope = {"paper-us": scope["paper-us"] | {"category": "crypto"}}
    with pytest.raises(BrokerUnavailable):
        broker.restore_scope(broken_scope)
    assert calls == [] and not futu.sdk.writes

    broken_snapshot = balances | {
        "paper-us": balances["paper-us"] | {"products": ["stock", "crypto"]},
    }
    monkeypatch.setattr(futu, "snapshot", lambda: broken_snapshot)
    with pytest.raises(BrokerUnavailable):
        broker.snapshot()
    broker.close()


def test_reconcile_danger_restores_scope_once(tmp_path):
    class DiscoveryOpenD(OpenD):
        discoveries = 0

        def OpenSecTradeContext(self, *, filter_trdmarket, **address):
            if filter_trdmarket == "N/A":
                return SimpleNamespace(get_acc_list=self.discover, close=self.close)
            return super().OpenSecTradeContext(
                filter_trdmarket=filter_trdmarket, **address
            )

        def discover(self):
            self.discoveries += 1
            if self.discoveries > 1:
                return -1, "second discovery unavailable"
            return self.get_acc_list()

    def wrapped(sdk):
        futu = FutuPaperBroker({"port": 11111}, sdk=sdk)
        return paper_broker.CompositePaperBroker([paper_broker.futu_route(futu)])

    initial = wrapped(OpenD())
    assert initial.planning_account("US", "stock", "USD", "US.STOCK", "1") == "paper-us"
    database = tmp_path / "state.sqlite3"
    opening = prepare(paper_entry.PaperEntry(database, initial, session()), "STOCK")
    (line,) = opening["lines"]
    line = line | {
        "action": "exit-long",
        "position_key": "position-1",
        "origin": {"attempt": "opening-attempt"},
    }
    content = {
        key: value
        for key, value in opening.items()
        if key not in {"id", "content_hash"}
    } | {"held_exits": [], "lines": [line]}
    content_hash = paper_entry.fingerprint(content)
    plan_id = paper_entry.fingerprint([content_hash, opening["id"]])
    plan = content | {"id": plan_id, "content_hash": content_hash}
    economic_key = paper_entry.PaperEntry.economic_key(line)
    token = "TV3" + paper_entry.fingerprint([economic_key, 1])[:25]
    # Seed the durable records left by an already-submitted simulated exit.
    with transaction(database) as store:
        store.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            (plan_id, plan["date"], paper_entry.encode(plan), PREOPEN.isoformat()),
        )
        store.execute(
            """INSERT INTO attempts
               (token, economic_key, plan, item, quantity, number,
                state, order_id, filled)
               VALUES (?, ?, ?, ?, '100', 1, 'active', 'paper-exit', '0')""",
            (token, economic_key, plan_id, line["item"]),
        )
        store.execute(DANGER_AUTHORIZATIONS)
        store.execute(
            "INSERT INTO danger_authorizations VALUES (?, ?, ?)",
            (
                token,
                paper_entry.encode({"authorized_at": OPEN.isoformat()}),
                OPEN.isoformat(),
            ),
        )
    initial.close()

    def restarted(environment):
        sdk = DiscoveryOpenD()
        sdk.environment = environment
        sdk.history = [
            {
                "acc_id": 42,
                "trd_env": "SIMULATE",
                "code": "US.STOCK",
                "qty": 100,
                "order_id": "paper-exit",
                "order_status": "CANCELLED_ALL",
                "dealt_qty": 0,
                "order_type": "MARKET",
                "trd_side": "SELL",
                "remark": token,
            }
        ]
        broker = wrapped(sdk)
        assert broker.account_scope() == {}
        return sdk, paper_entry.PaperEntry(database, broker, session())

    now = OPEN + timedelta(seconds=1)
    denied_sdk, denied = restarted("REAL")
    with pytest.raises(BrokerUnavailable):
        denied.reconcile_danger(now=now)
    assert denied_sdk.discoveries == 1
    assert denied_sdk.calls == [] and denied_sdk.writes == []
    denied.broker.close()

    sdk, resumed = restarted("SIMULATE")
    (outcome,) = resumed.reconcile_danger(now=now)
    assert (outcome["state"], outcome["filled"]) == ("cancelled", 0)
    assert sdk.discoveries == 1
    assert [kind for kind, _ in sdk.calls] == ["orders", "history"]
    assert not sdk.writes
    resumed.broker.close()


def test_explicit_route_categories_restore_broker_and_receipt_scope():
    child = FakeBroker("paper-perp", "CRYPTO", "futures", "USDT", ["crypto"])
    route = paper_broker.BrokerRoute(
        "crypto-futures",
        child,
        pairs={("CRYPTO", "crypto")},
        categories={"futures"},
    )
    broker = paper_broker.CompositePaperBroker([route])
    reader = broker.receipt_reader()
    scope = broker.account_scope()
    assert scope == child.accounts
    assert broker.snapshot() == reader.snapshot() == child.balances

    for adapter in (broker, reader):
        adapter.restore_scope(scope)
        child.calls.clear()
        for changed in ({"market": "US"}, {"category": "crypto"}):
            invalid = {child.alias: scope[child.alias] | changed}
            with pytest.raises(BrokerUnavailable):
                adapter.restore_scope(invalid)
        assert child.calls == []
        assert child.orders == []
    reader.close()
    broker.close()


def test_derived_futu_scope_categories_follow_exact_market_product_pairs(monkeypatch):
    futu = stock_and_crypto_futu()
    broker = paper_broker.CompositePaperBroker([paper_broker.futu_route(futu)])
    scope = broker.account_scope()
    child_reader = futu.receipt_reader()
    calls = []

    def unexpected(expected):
        calls.append(expected)

    monkeypatch.setattr(futu, "restore_scope", unexpected)
    monkeypatch.setattr(child_reader, "restore_scope", unexpected)
    monkeypatch.setattr(futu, "receipt_reader", lambda: child_reader)
    reader = broker.receipt_reader()
    for adapter in (broker, reader):
        for alias, category in (
            ("paper-us", "crypto"),
            ("paper-futu-crypto", "securities"),
        ):
            with pytest.raises(BrokerUnavailable):
                adapter.restore_scope({alias: scope[alias] | {"category": category}})
        assert calls == []
    assert not futu.sdk.writes
    reader.close()
    broker.close()
