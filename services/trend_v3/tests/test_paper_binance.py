"""Offline contracts for the Binance Demo USDT perpetual paper broker."""

import json
import ssl
import urllib.request
from urllib.parse import parse_qs, urlsplit

import pytest

from trend_v3.binance_demo_probe import (
    DemoCredentials,
    HttpResponse,
    ProbeSecurityError,
)
from trend_v3.paper_futu import BrokerUnavailable, OrderPreflightRejected

KEY = "offline-demo-api-key"
SECRET = "offline-demo-api-secret"
DEMO_URL = "https://demo-fapi.binance.com"
TOKEN = "TV3" + "a" * 25


class DemoHTTP:
    def __init__(self):
        self.responses = {}
        self.calls = []

    def request(self, method, url, *, headers=None, body=None):
        parsed = urlsplit(url)
        assert parsed.hostname == "demo-fapi.binance.com"
        query = parse_qs(body.decode() if body else parsed.query)
        params = {name: values[0] for name, values in query.items()}
        self.calls.append((method, parsed.path, params, headers))
        payload = self.responses[method, parsed.path]
        if callable(payload):
            payload = payload(params)
        if isinstance(payload, BaseException):
            raise payload
        status, data = payload if isinstance(payload, tuple) else (200, payload)
        return HttpResponse(status, json.dumps(data).encode(), {}, 0)


def test_simulation_allowlist_credentials_and_proxy_security(tmp_path, monkeypatch):
    from trend_v3.paper_binance import BinanceDemoBroker, validate_futures_demo_url

    for url in (DEMO_URL, DEMO_URL + ":443/fapi/v1/exchangeInfo?symbol=BTCUSDT"):
        assert validate_futures_demo_url(url) == url
    for url in (
        "http://demo-fapi.binance.com",
        "https://demo-api.binance.com",
        "https://fapi.binance.com",
        "https://api.binance.com",
        "https://testnet.binancefuture.com",
        "https://demo-fapi.binance.com:444",
        "https://demo-fapi.binance.com@fapi.binance.com",
        "https://u:p@demo-fapi.binance.com",
        DEMO_URL + "#",
        DEMO_URL + "/\x7f",
        DEMO_URL + "/\n",
    ):
        with pytest.raises(ProbeSecurityError):
            validate_futures_demo_url(url)
        with pytest.raises(ValueError):
            BinanceDemoBroker(
                {"environment": "SIMULATE", "base_url": url},
                credentials=DemoCredentials(KEY, SECRET),
            )

    with pytest.raises(ValueError):
        BinanceDemoBroker()
    for credentials in (
        DemoCredentials(KEY, SECRET, environment="REAL"),
        DemoCredentials(KEY, ""),
        DemoCredentials("two words", SECRET),
        DemoCredentials(KEY + "\x00", SECRET),
    ):
        with pytest.raises(ValueError):
            BinanceDemoBroker(credentials=credentials)
    for invalid in (
        {"environment": "REAL"},
        {"proxy_url": "https://localhost:1082"},
        {"timeout": float("inf")},
        {"timeout": 0},
        {"recv_window": True},
        {"recv_window": 60001},
        {"account_alias": "invalid alias"},
    ):
        with pytest.raises(ValueError):
            BinanceDemoBroker(
                {"environment": "SIMULATE", **invalid},
                credentials=DemoCredentials(KEY, SECRET),
            )

    config = {"environment": "SIMULATE", "api_key": KEY, "api_secret": SECRET}
    path = tmp_path / "demo.json"
    path.write_text(json.dumps(config))
    path.chmod(0o600)
    for broker in (
        BinanceDemoBroker(path, env={}),
        BinanceDemoBroker.from_credentials_file(path, env={}),
        BinanceDemoBroker(config, env={}),
        BinanceDemoBroker(
            {"environment": "SIMULATE", "use_env": True},
            env={
                f"TREND_V3_BINANCE_DEMO_{name.upper()}": value
                for name, value in config.items()
            },
        ),
    ):
        assert broker.environment == "SIMULATE"
        assert KEY not in repr(broker)
        assert SECRET not in str(broker)

    path.chmod(0o644)
    with pytest.raises(ValueError):
        BinanceDemoBroker.from_credentials_file(path, env={})

    class RedirectingOpener:
        def open(self, req, *, timeout):
            assert req.full_url.startswith(DEMO_URL + "/")
            assert timeout == 15.0
            redirect.redirect_request(
                req, None, 302, "", {}, "https://demo-api.binance.com/fapi/v2/account"
            )

    def build_opener(proxy, https, redirect_handler):
        nonlocal redirect
        redirect = redirect_handler
        assert proxy.proxies == {"https": "http://localhost:1082"}
        assert https._context.verify_mode == ssl.CERT_REQUIRED
        assert https._context.check_hostname
        return RedirectingOpener()

    redirect = None
    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    broker = BinanceDemoBroker(config, env={"HTTPS_PROXY": "http://localhost:1082"})
    with pytest.raises(BrokerUnavailable, match="(?i)redirect"):
        broker.snapshot()


def demo_broker(http, *, clock=None):
    from trend_v3.paper_binance import BinanceDemoBroker

    return BinanceDemoBroker(
        credentials=DemoCredentials(KEY, SECRET),
        transport=http,
        env={},
        clock=clock,
        clock_ms=lambda: 1_765_000_000_000,
    )


def symbol_info(**changes):
    return {
        "symbol": "BTCUSDT",
        "contractType": "PERPETUAL",
        "status": "TRADING",
        "baseAsset": "BTC",
        "quoteAsset": "USDT",
        "marginAsset": "USDT",
        "quantityPrecision": 4,
        "pricePrecision": 1,
        "filters": [
            {
                "filterType": "LOT_SIZE",
                "stepSize": "0.0001",
                "minQty": "0.0001",
                "maxQty": "900",
            },
            {
                "filterType": "MARKET_LOT_SIZE",
                "stepSize": "0.0001",
                "minQty": "0.0001",
                "maxQty": "120",
            },
            {"filterType": "MIN_NOTIONAL", "notional": "50"},
            {"filterType": "PRICE_FILTER", "tickSize": "0.1"},
        ],
        **changes,
    }


def test_symbol_mapping_and_planning_quote_rules():
    from trend_v3.paper_binance import canonical_crypto_code, normalize_binance_symbol

    for raw in ("BTCUSDT", "CC.BTCUSDT", "CRYPTO.BTC-USD", "CC.BTC/USDT"):
        assert normalize_binance_symbol(raw) == "BTCUSDT"
        assert canonical_crypto_code(raw) == "CC.BTCUSDT"
    for invalid in (
        None,
        "",
        "USDT",
        "BTCUSD",
        "BTC-EUR",
        "BTC-USDC",
        "US.BTC-USD",
        "HK.00700",
        " BTCUSDT",
        "BTC USDT",
        "btcusdt",
        "CC.CRYPTO.BTCUSDT",
        "BTCUSDT\x00",
        "ABCDEFGHIJKLMNOPQ-USDT",
    ):
        with pytest.raises(ValueError):
            normalize_binance_symbol(invalid)

    http = DemoHTTP()
    http.responses.update(
        {
            ("GET", "/fapi/v1/exchangeInfo"): {"symbols": [symbol_info()]},
            ("GET", "/fapi/v1/premiumIndex"): {
                "symbol": "BTCUSDT",
                "markPrice": "46637.00000000",
            },
            ("GET", "/fapi/v1/ticker/price"): {
                "symbol": "BTCUSDT",
                "price": "46637.00",
            },
        }
    )
    broker = demo_broker(http)
    quote = broker.planning_quote(code="CRYPTO.BTC-USD", market="CRYPTO")
    assert quote == {
        "code": "CC.BTCUSDT",
        "requested_code": "CRYPTO.BTC-USD",
        "symbol": "BTCUSDT",
        "market": "CRYPTO",
        "product": "crypto",
        "contract_type": "PERPETUAL",
        "base_asset": "BTC",
        "quote_asset": "USDT",
        "currency": "USDT",
        "status": "TRADING",
        "mark_price": "46637",
        "last_price": "46637",
        "reference_price": "46637",
        "step_size": "0.0001",
        "min_qty": "0.0001",
        "max_qty": "120",
        "min_notional": "50",
        "tick_size": "0.1",
        "quantity_precision": 4,
        "price_precision": 1,
        "multiplier": "1",
        "leverage": 1,
    }
    assert broker.planning_quote("symbol_rules", symbol="BTCUSDT") == {
        **quote,
        "requested_code": "BTCUSDT",
    }
    http.calls.clear()
    assert broker.planning_quote(
        "get_market_snapshot",
        code_list=("CRYPTO.BTC-USD", "CC.BTCUSDT"),
        product="crypto",
        stock_type="CRYPTO",
    ) == [quote, {**quote, "requested_code": "CC.BTCUSDT"}]
    assert sum(path == "/fapi/v1/exchangeInfo" for _, path, _, _ in http.calls) == 1
    assert all(method == "GET" and not headers for method, _, _, headers in http.calls)
    assert all(
        params == {"symbol": "BTCUSDT"}
        for _, path, params, _ in http.calls
        if path != "/fapi/v1/exchangeInfo"
    )

    for params in (
        {},
        {"code_list": []},
        {"symbol": "BTCUSDT", "code": "ETHUSDT"},
        {"code": "BTCUSDT", "code_list": ["BTCUSDT"]},
        {"code": "HK.00700"},
        {"code": "BTCUSDT", "product": "future"},
        {"code": "BTCUSDT", "market": "HK"},
        {"code": "BTCUSDT", "stock_type": "FUTURE"},
    ):
        with pytest.raises(BrokerUnavailable):
            broker.planning_quote(**params)
    with pytest.raises(BrokerUnavailable):
        broker.planning_quote("get_future_info", symbol="BTCUSDT")

    negative_minimum = symbol_info()
    negative_minimum["filters"][2]["notional"] = "-1"
    for bad_symbol in (
        negative_minimum,
        symbol_info(status="PENDING_TRADING"),
        symbol_info(contractType="CURRENT_QUARTER"),
        symbol_info(marginAsset="USDC"),
        symbol_info(quoteAsset="USDC"),
        symbol_info(filters=[]),
    ):
        http.responses["GET", "/fapi/v1/exchangeInfo"] = {"symbols": [bad_symbol]}
        with pytest.raises(BrokerUnavailable):
            broker.planning_quote(symbol="BTCUSDT")
    http.responses["GET", "/fapi/v1/exchangeInfo"] = {"symbols": [symbol_info()]}
    for bad_price in (
        {"symbol": "ETHUSDT", "price": "46637"},
        {"symbol": "BTCUSDT", "price": "0"},
        {"symbol": "BTCUSDT", "price": "NaN"},
    ):
        http.responses["GET", "/fapi/v1/ticker/price"] = bad_price
        with pytest.raises(BrokerUnavailable):
            broker.planning_quote(symbol="BTCUSDT")


def test_account_scope_planning_account_and_restore_scope():
    http = DemoHTTP()
    broker = demo_broker(http)
    alias = "paper-binance-usdm"
    digest = "aab4cd01f28eded4a93bd7a7bae9ea77a0b6ff9aeead9e581f6ac0369cc335c4"
    assert broker.account_identity() == digest
    expected = {
        alias: {
            "identity": digest,
            "category": "futures",
            "market": "CRYPTO",
            "currency": "USDT",
            "multipliers": {},
        },
    }
    assert broker.account_scope() == expected
    assert broker.restore_scope(expected) is None
    for invalid in (None, {}, {alias: {**expected[alias], "identity": "changed"}}):
        with pytest.raises(BrokerUnavailable):
            broker.restore_scope(invalid)
    assert broker.planning_account("CC", "crypto", "USDT", "CC.BTCUSDT", "1.0") == alias
    assert broker.planning_account("CRYPTO", "crypto", "USDT", "CC.BTCUSDT", 1) == alias
    for args in (
        ("HK", "crypto", "USDT", "CC.BTCUSDT", 1),
        ("CC", "future", "USDT", "CC.BTCUSDT", 1),
        ("CC", "crypto", "USDC", "CC.BTCUSDT", 1),
        ("CC", "crypto", "USDT", "CC.BTCUSD", 1),
        ("CC", "crypto", "USDT", "CC.BTCUSDT", 2),
        ("CC", "crypto", "USDT", "CC.BTCUSDT", "NaN"),
    ):
        assert broker.planning_account(*args) is None
    for code in ("CC.BTC-USD", "CRYPTO.BTC-USD", "CRYPTO.BTCUSDT", "BTCUSDT"):
        assert broker.planning_account("CRYPTO", "crypto", "USDT", code, 1) is None
    assert http.calls == []


def account_http():
    http = DemoHTTP()
    http.responses.update(
        {
            ("GET", "/fapi/v1/positionSide/dual"): {"dualSidePosition": False},
            ("GET", "/fapi/v2/account"): {
                "canTrade": True,
                "multiAssetsMargin": False,
                "assets": [
                    {
                        "asset": "USDT",
                        "marginBalance": "5000",
                        "availableBalance": "5000",
                    },
                    {
                        "asset": "USDC",
                        "marginBalance": "5000",
                        "availableBalance": "5000",
                    },
                    {
                        "asset": "BTC",
                        "marginBalance": "0.01",
                        "availableBalance": "0.01",
                    },
                ],
                "positions": [],
            },
            ("GET", "/fapi/v2/positionRisk"): [
                {
                    "symbol": "BTCUSDT",
                    "positionSide": "BOTH",
                    "positionAmt": "0",
                    "markPrice": "46637.00000000",
                    "notional": "0",
                    "leverage": "1",
                }
            ],
            ("GET", "/fapi/v1/openOrders"): [],
            ("GET", "/fapi/v1/premiumIndex"): {
                "symbol": "BTCUSDT",
                "markPrice": "46637.00000000",
            },
            ("GET", "/fapi/v1/exchangeInfo"): {"symbols": [symbol_info()]},
        }
    )
    return http


def test_snapshot_one_way_usdt_passes_portfolio_validation():
    from decimal import Decimal

    from trend_v3.paper_risk import Portfolio

    http = account_http()
    account = http.responses["GET", "/fapi/v2/account"]
    account["positions"] = [
        {
            "symbol": "BTCUSDT",
            "positionSide": "BOTH",
            "positionAmt": "-0.0011",
            "entryPrice": "46690",
            "unrealizedProfit": "0.0583",
        },
        {"symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": "0"},
    ]
    (risk,) = http.responses["GET", "/fapi/v2/positionRisk"]
    risk.update(positionAmt="-0.0011", notional="-51.3007")
    http.responses["GET", "/fapi/v1/openOrders"] = [
        {
            "symbol": "BTCUSDT",
            "orderId": 28_715_401_763,
            "clientOrderId": TOKEN,
            "origQty": "0.003",
            "executedQty": "0.001",
            "price": "46000",
            "status": "PARTIALLY_FILLED",
            "side": "BUY",
        }
    ]
    broker = demo_broker(http)
    snapshot = broker.snapshot()
    alias = "paper-binance-usdm"
    assert snapshot == {
        alias: {
            "environment": "SIMULATE",
            "markets": ("CRYPTO", "CC"),
            "products": ["crypto"],
            "identity": broker.account_identity(),
            "currency": "USDT",
            "net_value": "5000",
            "available": "5000",
            "positions": [
                {
                    "code": "CC.BTCUSDT",
                    "currency": "USDT",
                    "quantity": Decimal("-0.0011"),
                    "mark": "46637",
                    "average_entry": "46690",
                    "unrealized_pnl": "0.0583",
                    "notional": "51.3007",
                }
            ],
            "orders": [
                {
                    "code": "CC.BTCUSDT",
                    "currency": "USDT",
                    "quantity": Decimal("0.002"),
                    "side": "BUY",
                    "notional": Decimal("92"),
                    "id": "28715401763",
                    "token": TOKEN,
                    "state": "active",
                }
            ],
        },
    }
    portfolio = Portfolio(snapshot)
    assert portfolio.net[alias] == Decimal(5000)
    assert portfolio.gross[alias] == Decimal("143.3007")
    assert not portfolio.currency_gaps
    assert [
        params["symbol"]
        for _, path, params, _ in http.calls
        if path == "/fapi/v2/positionRisk"
    ] == ["BTCUSDT"]
    assert all(method == "GET" for method, *_ in http.calls)

    risk["notional"] = "0"
    assert broker.snapshot()[alias]["positions"][0]["notional"] == "51.3007"
    risk["positionAmt"] = "0.0011"
    with pytest.raises(BrokerUnavailable):
        broker.snapshot()
    risk["positionAmt"] = "-0.0011"
    account["assets"].append(account["assets"][0])
    with pytest.raises(BrokerUnavailable):
        broker.snapshot()
    account["assets"].pop()
    for invalid in ({"canTrade": False}, {"multiAssetsMargin": True}):
        http.responses["GET", "/fapi/v2/account"] = {**account, **invalid}
        with pytest.raises(BrokerUnavailable):
            broker.snapshot()
    http.responses["GET", "/fapi/v1/positionSide/dual"] = {"dualSidePosition": True}
    http.calls.clear()
    with pytest.raises(BrokerUnavailable):
        broker.snapshot()
    assert [path for _, path, _, _ in http.calls] == ["/fapi/v1/positionSide/dual"]


def order_line(broker, **changes):
    return {
        "account": "paper-binance-usdm",
        "account_identity": broker.account_identity(),
        "market": "CRYPTO",
        "product": "crypto",
        "currency": "USDT",
        "code": "CC.BTCUSDT",
        "order_type": "MARKET",
        "direction": "long",
        "multiplier": "1",
        "step_size": "0.0001",
        "reference_price": "46637",
        "quantity": "0.0011",
        **changes,
    }


def test_capacity_market_open_and_exit_inventory():
    from decimal import Decimal, localcontext

    http = account_http()
    broker = demo_broker(http)
    line = order_line(broker)
    assert broker.market_open(line) is True
    assert broker.market_open(line, after_close=True) is True
    assert broker.capacity(line) == Decimal("0.1072")

    account = http.responses["GET", "/fapi/v2/account"]
    account["positions"] = [{"symbol": "BTCUSDT", "maxNotional": "94"}]
    assert broker.capacity(line) == Decimal("0.002")
    account["assets"][0]["availableBalance"] = "51.3006999999999999999999"
    with localcontext() as ctx:
        ctx.prec = 8
        assert broker.capacity(line) == Decimal(0)

    (risk,) = http.responses["GET", "/fapi/v2/positionRisk"]
    risk["positionAmt"] = "0.002"
    long_exit = {**line, "action": "exit-long"}
    short_exit = {**line, "action": "exit-short", "direction": "short"}
    assert broker.exit_inventory(long_exit) == (Decimal("0.002"), None)
    assert broker.exit_inventory(short_exit) == (None, "exit_inventory_unverified")
    assert broker.exit_inventory({**long_exit, "quantity": "0.0021"}) == (
        None,
        "exit_inventory_unverified",
    )
    risk["positionAmt"] = "-0.0021"
    assert broker.exit_inventory(short_exit) == (Decimal("0.0021"), None)

    def pending(params):
        assert params["symbol"] == "BTCUSDT"
        return [{"symbol": "BTCUSDT", "orderId": 1}]

    http.responses["GET", "/fapi/v1/openOrders"] = pending
    assert broker.exit_inventory(short_exit) == (None, "exit_order_pending")
    with pytest.raises(BrokerUnavailable):
        broker.exit_inventory({**line, "action": "exit-short"})
    with pytest.raises(BrokerUnavailable):
        broker.capacity({**line, "step_size": "0.1"})
    with pytest.raises(BrokerUnavailable):
        broker.market_open({**line, "account_identity": "old account"})
    with pytest.raises(BrokerUnavailable):
        broker.capacity({**line, "reference_price": "0"})
    http.responses["GET", "/fapi/v1/exchangeInfo"] = {
        "symbols": [symbol_info(status="BREAK")],
    }
    assert broker.market_open(line) is False
    with pytest.raises(BrokerUnavailable):
        broker.capacity(line)
    assert all(method == "GET" for method, *_ in http.calls)


def order_receipt(**changes):
    return {
        "orderId": 28_715_401_763,
        "clientOrderId": TOKEN,
        "symbol": "BTCUSDT",
        "side": "BUY",
        "type": "MARKET",
        "positionSide": "BOTH",
        "reduceOnly": False,
        "origQty": "0.0011",
        "executedQty": "0.0011",
        "status": "FILLED",
        "cumQuote": "51.362080",
        "avgPrice": "46692.8",
        **changes,
    }


def test_place_market_rejects_unusable_reference_price_before_order():
    http = account_http()
    broker = demo_broker(http)
    line = order_line(broker, reference_price="0")
    with pytest.raises(OrderPreflightRejected) as rejected:
        broker.place_market(line, "0.0022", TOKEN)
    assert rejected.value.reason == "execution_conditions_unverified"
    assert all(method == "GET" for method, *_ in http.calls)


def test_place_market_long_short_and_reduce_only_exits():
    from datetime import UTC, datetime, timedelta
    from decimal import Decimal

    from trend_v3.paper_binance import BinanceDemoBroker
    from trend_v3.paper_futu import MissedOpening

    http = account_http()
    now = datetime(2026, 12, 8, 1, tzinfo=UTC)
    deadline = now + timedelta(seconds=1)
    broker = BinanceDemoBroker(
        credentials=DemoCredentials(KEY, SECRET),
        env={},
        transport=http,
        clock=lambda: now,
        clock_ms=lambda: 1_765_000_000_000,
    )
    line = order_line(broker)
    qty = Decimal("0.0011")
    (risk,) = http.responses["GET", "/fapi/v2/positionRisk"]
    risk["leverage"] = "20"

    def set_leverage(params):
        assert params["symbol"] == "BTCUSDT"
        assert params["leverage"] == "1"
        risk["leverage"] = "1"
        return {"symbol": "BTCUSDT", "leverage": 1}

    http.responses["POST", "/fapi/v1/leverage"] = set_leverage
    stamped = []

    def on_submit(at):
        assert http.calls[-1][1] != "/fapi/v1/order"
        stamped.append(at)

    def submit(params):
        assert stamped[-1] == now
        assert params["recvWindow"] == "5000"
        assert params["timestamp"] == "1765000000000"
        assert len(params["signature"]) == 64
        assert params["symbol"] == "BTCUSDT"
        assert params["type"] == "MARKET"
        assert params["quantity"] == "0.0011"
        assert params["newClientOrderId"] == TOKEN
        assert params["newOrderRespType"] == "RESULT"
        assert params.get("reduceOnly") in (None, "true")
        return order_receipt(
            side=params["side"],
            reduceOnly=params.get("reduceOnly") == "true",
        )

    http.responses["POST", "/fapi/v1/order"] = submit
    for changes in (
        {},
        {"action": "exit-long"},
        {"action": "exit-short", "direction": "short"},
    ):
        with pytest.raises(BrokerUnavailable, match="leverage must be 1x"):
            broker.place_market({**line, **changes}, qty, TOKEN, on_submit=on_submit)
    assert all(method == "GET" for method, *_ in http.calls)
    assert stamped == []

    for invalid in (
        {"leverage": True},
        {"leverage": 5},
        {"leverage": 1, "symbol": "ETHUSDT"},
    ):
        http.responses["POST", "/fapi/v1/leverage"] = invalid
        with pytest.raises(BrokerUnavailable):
            broker.configure_leverage_1x("CC.BTCUSDT")

    http.responses["POST", "/fapi/v1/leverage"] = set_leverage
    http.calls.clear()
    assert broker.configure_leverage_1x("CC.BTCUSDT") == 1
    assert broker.configure_leverage_1x("CRYPTO.BTC-USD") == 1
    assert [path for method, path, *_ in http.calls if method == "POST"] == [
        "/fapi/v1/leverage",
    ]
    reader = broker.receipt_reader()
    assert not hasattr(reader, "configure_leverage_1x")
    reader.close()

    for direction, action, side, reduce_only in (
        ("long", "entry", "BUY", None),
        ("short", "entry", "SELL", None),
        ("long", "exit-long", "SELL", "true"),
        ("short", "exit-short", "BUY", "true"),
    ):
        http.calls.clear()
        assert broker.place_market(
            {**line, "direction": direction, "action": action},
            qty,
            TOKEN,
            deadline=deadline,
            on_submit=on_submit,
        ) == {
            "id": "28715401763",
            "state": "filled",
            "filled": Decimal("0.0011"),
            "filled_notional": Decimal("51.362080"),
        }
        writes = [
            (path, params) for method, path, params, _ in http.calls if method == "POST"
        ]
        assert [path for path, _ in writes] == ["/fapi/v1/order"]
        assert writes[-1][1]["side"] == side
        assert writes[-1][1].get("reduceOnly") == reduce_only
    assert stamped == [now] * 4

    http.calls.clear()
    with pytest.raises(MissedOpening):
        broker.place_market(line, qty, TOKEN, deadline=now, on_submit=on_submit)
    for invalid_qty in ("0", "0.00115", "0.001", "120.0001"):
        with pytest.raises(BrokerUnavailable):
            broker.place_market(line, invalid_qty, TOKEN)
    with pytest.raises(BrokerUnavailable):
        broker.place_market(line, qty, "not-a-tv3-token")
    with pytest.raises(BrokerUnavailable):
        broker.place_market({**line, "action": "exit-short"}, qty, TOKEN)
    assert all(method == "GET" for method, *_ in http.calls)

    http.responses["GET", "/fapi/v1/positionSide/dual"] = {"dualSidePosition": True}
    with pytest.raises(BrokerUnavailable):
        broker.place_market(line, qty, TOKEN)
    with pytest.raises(BrokerUnavailable):
        broker.configure_leverage_1x("BTCUSDT")
    assert all(method == "GET" for method, *_ in http.calls)
    assert stamped == [now] * 4


def test_find_order_reconciliation_statuses_and_conflicts():
    from decimal import Decimal

    http = DemoHTTP()
    broker = demo_broker(http)
    line = order_line(broker)
    known = "28715401763"
    quantity = "0.0011"
    endpoint = ("GET", "/fapi/v1/order")
    conflict = {"state": "unknown", "conflict": True}

    for status, filled, state, notional in (
        ("NEW", "0", "active", None),
        ("PARTIALLY_FILLED", "0.0003", "active", Decimal("13.8")),
        ("FILLED", "0.0011", "filled", Decimal("51.362080")),
        ("CANCELED", "0.0003", "cancelled", Decimal("13.8")),
        ("EXPIRED", "0", "cancelled", None),
        ("EXPIRED_IN_MATCH", "0", "cancelled", None),
        ("REJECTED", "0", "rejected", None),
    ):
        http.responses[endpoint] = order_receipt(
            status=status,
            executedQty=filled,
            cumQuote="51.362080" if status == "FILLED" else "0",
            avgPrice="0" if filled == "0" else "46000",
        )
        assert broker.find_order(line, TOKEN, known, quantity) == {
            "id": known,
            "state": state,
            "filled": Decimal(filled),
            "filled_notional": notional,
        }
        assert http.calls[-1][2]["origClientOrderId"] == TOKEN
        assert "orderId" not in http.calls[-1][2]

    for wrong in (
        {"orderId": 0},
        {"orderId": "different"},
        {"orderId": 5},
        {"clientOrderId": "different"},
        {"side": "SELL"},
        {"symbol": "ETHUSDT"},
        {"type": "LIMIT"},
        {"positionSide": "LONG"},
        {"reduceOnly": True},
        {"reduceOnly": "false"},
        {"origQty": "0.0012"},
        {"executedQty": "-0.0011"},
        {"executedQty": "0.001"},
        {"status": "PENDING"},
        {"status": "PARTIALLY_FILLED"},
        {"status": "NEW"},
        {"status": "REJECTED"},
        {"status": "CANCELED"},
    ):
        http.responses[endpoint] = order_receipt(**wrong)
        assert broker.find_order(line, TOKEN, known, quantity) == conflict
    http.responses[endpoint] = order_receipt(side="SELL", reduceOnly=True)
    assert (
        broker.find_order({**line, "action": "exit-long"}, TOKEN, known, quantity)[
            "state"
        ]
        == "filled"
    )
    http.responses[endpoint].pop("reduceOnly")
    assert (
        broker.find_order(
            {**line, "action": "exit-long"},
            TOKEN,
            known,
            quantity,
        )
        == conflict
    )

    not_found = (400, {"code": -2013, "msg": "Order does not exist."})
    http.responses[endpoint] = not_found
    assert broker.find_order(line, TOKEN, None, quantity) is None
    http.calls.clear()
    for bad_id in (0, known + " ", "+1", "0", "-1", 28_715_401_763, ""):
        assert broker.find_order(line, TOKEN, bad_id, quantity) == conflict
    assert http.calls == []
    assert broker.find_order(line, TOKEN, known, quantity) is None
    assert [p.get("orderId") for _, _, p, _ in http.calls] == [None, known]
    assert all(p["symbol"] == "BTCUSDT" for _, _, p, _ in http.calls)

    def other_lookup(params):
        return not_found if "origClientOrderId" in params else order_receipt()

    http.responses[endpoint] = other_lookup
    assert broker.find_order(line, TOKEN, known, quantity) == conflict
    http.responses[endpoint] = None
    assert broker.find_order(line, TOKEN, None, quantity) == conflict

    for api_error in (
        (404, {"code": -2013}),
        (400, {"code": -2011}),
        (503, {"code": -2013}),
        (429, {"code": -1003}),
        (400, {"code": "-2013"}),
    ):
        http.responses[endpoint] = api_error
        with pytest.raises(BrokerUnavailable):
            broker.find_order(line, TOKEN, known, quantity)
    assert all(method == "GET" for method, *_ in http.calls)


def test_error_handling_timeouts_api_errors_and_redaction(monkeypatch):
    from urllib.error import URLError

    from trend_v3.binance_demo_probe import BinanceTransportError
    from trend_v3.paper_binance import BinanceDemoBroker

    http = DemoHTTP()
    broker = demo_broker(http)
    line = order_line(broker)
    signature = "b" * 64
    leak = f"{KEY} {SECRET} signature={signature}"
    order = ("GET", "/fapi/v1/order")

    def assert_safe(error, message):
        assert str(error) == message
        pending = [error]
        seen = set()
        while pending:
            item = pending.pop()
            if item is None or item in seen:
                continue
            seen.add(item)
            assert all(
                value not in rendering
                for value in (KEY, SECRET, "signature", leak)
                for rendering in (str(item), repr(item))
            )
            pending.extend((item.__cause__, item.__context__))
        assert error.__cause__ is None
        assert error.__context__ is None

    class FailingDelegate:
        def __init__(self, kind):
            self.kind = kind

        def request(self, method, url, *, headers=None, body=None):
            raise self.kind(f"boom {leak} {url} {headers}")

    for kind, message in (
        (BinanceTransportError, "Binance Demo request failed"),
        (ProbeSecurityError, "Binance Demo redirect or unsafe request blocked"),
        (RuntimeError, "Binance Demo request failed"),
    ):
        broker_with_failing_delegate = demo_broker(FailingDelegate(kind))
        with pytest.raises(BrokerUnavailable) as exc:
            broker_with_failing_delegate.snapshot()
        assert_safe(exc.value, message)

    for failure, expected, message in (
        (TimeoutError(leak), TimeoutError, "Binance Demo HTTPS request timed out"),
        (
            URLError(TimeoutError(leak)),
            TimeoutError,
            "Binance Demo HTTPS request timed out",
        ),
        (
            ConnectionResetError(leak),
            ConnectionError,
            "Binance Demo HTTPS connection failed",
        ),
        (
            URLError(ConnectionRefusedError(leak)),
            ConnectionError,
            "Binance Demo HTTPS connection failed",
        ),
        (URLError(leak), BrokerUnavailable, "Binance Demo request failed"),
        (
            (503, {"code": -1000, "msg": leak}),
            BrokerUnavailable,
            "Binance Demo API request failed",
        ),
    ):
        http.responses[order] = failure
        with pytest.raises(expected) as exc:
            broker.find_order(line, TOKEN, None, "0.0011")
        assert_safe(exc.value, message)

    broker.base_url = "https://demo-api.binance.com"
    http.calls.clear()
    with pytest.raises(BrokerUnavailable) as exc:
        broker.snapshot()
    assert_safe(exc.value, "Binance Demo redirect or unsafe request blocked")
    assert http.calls == []

    class FailingOpener:
        def open(self, req, *, timeout):
            raise failure

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: FailingOpener())
    real_transport_broker = BinanceDemoBroker(
        credentials=DemoCredentials(KEY, SECRET),
        env={},
    )
    for failure, expected, message in (
        (
            URLError(TimeoutError(leak)),
            TimeoutError,
            "Binance Demo HTTPS request timed out",
        ),
        (
            ConnectionResetError(leak),
            ConnectionError,
            "Binance Demo HTTPS connection failed",
        ),
        (OSError(leak), BrokerUnavailable, "Binance Demo request failed"),
    ):
        with pytest.raises(expected) as exc:
            real_transport_broker.snapshot()
        assert_safe(exc.value, message)


def test_receipt_reader_is_readonly_and_independent(monkeypatch):
    from trend_v3.paper_binance import BinanceDemoBroker

    http = account_http()
    http.responses["GET", "/fapi/v1/order"] = order_receipt()
    broker = demo_broker(http)
    line = order_line(broker)
    reader = broker.receipt_reader()
    other = broker.receipt_reader()
    assert {name for name in dir(reader) if not name.startswith("_")} == {
        "environment",
        "account_scope",
        "snapshot",
        "restore_scope",
        "find_order",
        "close",
    }
    assert reader.environment == "SIMULATE"
    assert reader.account_scope() == broker.account_scope()
    reader.restore_scope(broker.account_scope())
    assert http.calls == []
    assert reader.find_order(line, TOKEN, None, "0.0011")["state"] == "filled"
    reader.close()
    reader.close()
    with pytest.raises(BrokerUnavailable, match="closed"):
        reader.snapshot()
    assert broker.snapshot()["paper-binance-usdm"]["net_value"] == "5000"
    broker.close()
    with pytest.raises(BrokerUnavailable, match="closed"):
        broker.snapshot()
    assert other.snapshot()["paper-binance-usdm"]["net_value"] == "5000"
    assert all(method == "GET" for method, *_ in http.calls)
    other.close()

    class Opener:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    openers = []

    def build_opener(*_handlers):
        opener = Opener()
        openers.append(opener)
        return opener

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    parent = BinanceDemoBroker(credentials=DemoCredentials(KEY, SECRET), env={})
    child = parent.receipt_reader()
    assert len(openers) == 2
    child.close()
    assert not openers[0].closed
    assert openers[1].closed
    parent.close()
    assert openers[0].closed


def test_composite_broker_integration_with_futu_and_paper_entry(tmp_path):
    from datetime import timedelta
    from decimal import Decimal

    from test_paper_decimal import crypto_report
    from test_paper_entry import (
        OPEN,
        PREOPEN,
        OpenD,
        approval,
        offline_reply,
        paper_settings,
        session,
    )

    from trend_v3.paper_binance import binance_route
    from trend_v3.paper_broker import CompositePaperBroker, futu_route
    from trend_v3.paper_entry import PaperEntry
    from trend_v3.paper_futu import FutuPaperBroker

    http = account_http()
    sdk = OpenD()
    futu = FutuPaperBroker(paper_settings(), sdk=sdk)
    binance = demo_broker(http)
    route = binance_route(binance, name="demo")
    assert route.name == "demo"
    assert route.pairs == frozenset({("CRYPTO", "crypto"), ("CC", "crypto")})
    assert route.categories == frozenset({"futures"})
    broker = CompositePaperBroker([futu_route(futu), route])
    assert broker.planning_account("US", "stock", "USD", "US.STOCK", 1) == "paper-us"
    assert (
        broker.planning_account(
            "CC",
            "crypto",
            "USDT",
            "CC.BTCUSDT",
            1,
        )
        == "paper-binance-usdm"
    )
    assert set(broker.snapshot()) == {"paper-us", "paper-binance-usdm"}
    assert broker.market_open(
        {
            **order_line(binance),
            "account": "paper-us",
            "market": "US",
            "product": "stock",
            "account_identity": broker.account_scope()["paper-us"]["identity"],
            "code": "US.STOCK",
            "currency": "USD",
        }
    )

    def plan_entry(database, *, price, step):
        service = PaperEntry(database, broker, session(), verify_reply=offline_reply)
        report, facts = crypto_report("BTCUSDT", price=price, step=step)
        facts["instruments"]["BTCUSDT"]["route"]["value"]["account"] = (
            "paper-binance-usdm"
        )
        plan = service.plan(report, facts, now=PREOPEN)
        assert service.approve(plan["id"], approval(plan), now=PREOPEN)
        return service, plan

    service, plan = plan_entry(tmp_path / "paper.sqlite3", price="46637", step="0.0001")
    (line,) = plan["lines"]
    assert line["quantity"] == "0.0021"
    assert line["account_identity"] == binance.account_identity()
    assert broker.capacity(line) == Decimal("0.1072")

    http.responses["POST", "/fapi/v1/order"] = TimeoutError("lost receipt")
    (unknown,) = service.submit(plan["id"], now=OPEN)
    assert unknown["state"] == "unknown"
    assert unknown["reason"] == "broker_timeout"
    token = unknown["attempt"]
    (repeated,) = service.submit(plan["id"], now=OPEN + timedelta(seconds=1))
    assert repeated["state"] == "unknown"
    assert repeated["attempt"] == token
    writes = [(path, p) for method, path, p, _ in http.calls if method == "POST"]
    ((path, params),) = writes
    assert path == "/fapi/v1/order"
    assert params["newClientOrderId"] == token and params["quantity"] == "0.0021"
    assert not sdk.writes

    def reconcile(params):
        assert params["origClientOrderId"] == token
        return order_receipt(
            clientOrderId=token,
            origQty="0.0021",
            executedQty="0.0021",
            cumQuote="97.9377",
        )

    http.responses["GET", "/fapi/v1/order"] = reconcile
    reader = broker.receipt_reader()
    try:
        observer = PaperEntry(service.database, reader, session())
        (filled,) = observer.reconcile(plan["id"], now=OPEN + timedelta(seconds=2))
        assert filled["state"] == "filled"
        assert filled["filled"] == "0.0021"
        assert filled["filled_notional"] == "97.9377"
        assert filled["reconciled"] is True
    finally:
        reader.close()
    assert sum(method == "POST" for method, *_ in http.calls) == 1

    row = symbol_info()
    for rule in row["filters"][:2]:
        rule.update(stepSize="1", minQty="1")
    http.responses["GET", "/fapi/v1/exchangeInfo"] = {"symbols": [row]}
    http.responses["GET", "/fapi/v1/premiumIndex"]["markPrice"] = "40"
    service, plan = plan_entry(tmp_path / "integer.sqlite3", price="40", step="1")
    assert plan["lines"][0]["quantity"] == 2

    def integer_fill(params):
        assert params["quantity"] == "2"
        return order_receipt(
            clientOrderId=params["newClientOrderId"],
            origQty="2",
            executedQty="2",
            cumQuote="80",
        )

    http.responses["POST", "/fapi/v1/order"] = integer_fill
    (filled,) = service.submit(plan["id"], now=OPEN)
    assert filled["state"] == "filled"
    assert type(filled["filled"]) is int and filled["filled"] == 2
    assert not sdk.writes
    broker.close()


def paper_service(database, broker, *, clock=None):
    from test_paper_entry import offline_reply, session

    from trend_v3.paper_entry import PaperEntry

    return PaperEntry(
        database,
        broker,
        session(),
        verify_reply=offline_reply,
        clock=clock,
    )


def plan_btc(service, **route_changes):
    from test_paper_decimal import crypto_report
    from test_paper_entry import PREOPEN

    report, facts = crypto_report("BTCUSDT", price="46637", step="0.0001")
    route = facts["instruments"]["BTCUSDT"]["route"]["value"]
    route.update(account="paper-binance-usdm", **route_changes)
    return service.plan(report, facts, now=PREOPEN)


def test_execution_rejects_symbol_aliases_against_existing_exposure(tmp_path):
    from test_paper_entry import OPEN, PREOPEN, approval

    from trend_v3.paper_risk import Portfolio

    http = account_http()
    broker = demo_broker(http)
    account = http.responses["GET", "/fapi/v2/account"]
    account["positions"] = [
        {
            "symbol": "BTCUSDT",
            "positionSide": "BOTH",
            "positionAmt": "0.0011",
            "entryPrice": "46637",
            "unrealizedProfit": "0",
        }
    ]
    (risk,) = http.responses["GET", "/fapi/v2/positionRisk"]
    risk.update(positionAmt="0.0011", notional="51.3007")
    canonical = order_line(broker)
    assert Portfolio(broker.snapshot()).quantity(canonical) == (
        0,
        "instrument_position",
    )

    service = paper_service(tmp_path / "alias.sqlite3", broker)
    plan = plan_btc(
        service,
        code="CC.BTC-USD",
        ticker_mapping_verified=True,
        underlying_id="BTCUSDT",
    )
    assert plan["lines"] == []
    assert not service.approve(plan["id"], approval(plan), now=PREOPEN)
    assert service.submit(plan["id"], now=OPEN) == []

    for code in ("CC.BTC-USD", "CRYPTO.BTC-USD", "CRYPTO.BTCUSDT", "BTCUSDT"):
        line = {**canonical, "code": code}
        assert broker.planning_account("CRYPTO", "crypto", "USDT", code, 1) is None
        with pytest.raises(BrokerUnavailable):
            broker.capacity(line)
        with pytest.raises(BrokerUnavailable):
            broker.market_open(line)
        with pytest.raises(BrokerUnavailable):
            broker.place_market(line, "0.0011", TOKEN)
        with pytest.raises(BrokerUnavailable):
            broker.find_order(line, TOKEN, None, "0.0011")
        with pytest.raises(BrokerUnavailable):
            broker.exit_inventory({**line, "action": "exit-long"})
    assert all(method == "GET" for method, *_ in http.calls)


def test_contradictory_zero_fill_quote_blocks_retry(tmp_path):
    from datetime import timedelta

    from test_paper_entry import OPEN, PREOPEN, approval, retry_reply

    from trend_v3 import paper_cli

    http = account_http()
    broker = demo_broker(http)
    placement = ("POST", "/fapi/v1/order")
    lookup = ("GET", "/fapi/v1/order")
    service = paper_service(tmp_path / "conflict.sqlite3", broker)
    plan = plan_btc(service)
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)

    def clean_cancellation(params):
        return order_receipt(
            clientOrderId=params["newClientOrderId"],
            origQty=params["quantity"],
            executedQty="0",
            status="CANCELED",
            cumQuote="0",
            avgPrice="0",
        )

    http.responses[placement] = clean_cancellation
    (cancelled,) = service.submit(plan["id"], now=OPEN)
    assert cancelled["state"] == "cancelled"
    assert not cancelled["reconciled"]

    def contradictory_lookup(params):
        return order_receipt(
            clientOrderId=params["origClientOrderId"],
            origQty="0.0021",
            executedQty="0",
            status="CANCELED",
            cumQuote="51.362080",
            avgPrice="0",
        )

    http.responses[lookup] = contradictory_lookup
    (unknown,) = service.reconcile(plan["id"], now=OPEN + timedelta(seconds=1))
    assert unknown["state"] == "unknown"
    assert unknown["reason"] == "broker_receipt_conflict"
    assert not unknown["reconciled"]
    [visible] = paper_cli.public_results(plan["id"], [unknown])["results"]
    assert not visible["reconciled"] and "retry_reply" not in visible
    assert visible["remaining"] == unknown["remaining"]
    when = OPEN + timedelta(seconds=2)
    assert not service.approve(
        plan["id"],
        retry_reply(plan, unknown, when, "0.0021"),
        now=when,
    )
    service.submit(plan["id"], now=when, retry=True)
    assert sum(method == "POST" for method, *_ in http.calls) == 1

    line = order_line(broker)
    for status, filled, evidence in (
        ("CANCELED", "0", {"cumQuote": "51.362080"}),
        ("NEW", "0", {"cumQuote": "-1"}),
        ("EXPIRED", "0", {"cumQuote": "NaN"}),
        ("EXPIRED", "0", {"avgPrice": "46000"}),
        ("CANCELED", "0", {"avgPrice": "-1"}),
        ("NEW", "0", {"avgPrice": "NaN"}),
        ("FILLED", "0.0011", {"cumQuote": "-1"}),
        ("FILLED", "0.0011", {"cumQuote": "NaN"}),
        ("FILLED", "0.0011", {"avgPrice": "-1"}),
        ("FILLED", "0.0011", {"avgPrice": "NaN"}),
    ):
        receipt = order_receipt(
            status=status,
            executedQty=filled,
            **({"cumQuote": "0", "avgPrice": "0"} | evidence),
        )
        http.responses[placement] = receipt
        http.responses[lookup] = receipt
        assert broker.place_market(line, "0.0011", TOKEN) is None
        assert broker.find_order(line, TOKEN, None, "0.0011") == {
            "state": "unknown",
            "conflict": True,
        }


def test_place_market_rechecks_deadline_after_on_submit(tmp_path):
    from datetime import timedelta

    from test_paper_entry import OPEN, PREOPEN, approval

    from trend_v3.paper_futu import MissedOpening

    http = account_http()

    def fill(params):
        return order_receipt(
            clientOrderId=params["newClientOrderId"],
            origQty=params["quantity"],
            executedQty=params["quantity"],
        )

    http.responses["POST", "/fapi/v1/order"] = fill
    deadline = OPEN + timedelta(seconds=1)
    current = OPEN
    broker = demo_broker(http, clock=lambda: current)

    def on_submit(at):
        nonlocal current
        assert at == OPEN
        current = deadline

    with pytest.raises(MissedOpening):
        broker.place_market(
            order_line(broker),
            "0.0011",
            TOKEN,
            deadline=deadline,
            on_submit=on_submit,
        )
    assert all(method == "GET" for method, *_ in http.calls)

    dispatch_times = iter((OPEN, OPEN + timedelta(seconds=30)))
    broker = demo_broker(http, clock=lambda: next(dispatch_times))
    service = paper_service(tmp_path / "deadline.sqlite3", broker, clock=lambda: OPEN)
    plan = plan_btc(service)
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    (skipped,) = service.submit(plan["id"], now=OPEN)
    assert (skipped["state"], skipped["reason"]) == (
        "skipped",
        "open_dispatch_deadline",
    )
    assert all(method == "GET" for method, *_ in http.calls)


def test_min_notional_uses_live_mark_price_on_both_sides():
    from decimal import Decimal

    http = account_http()
    broker = demo_broker(http)
    line = order_line(broker)
    premium = ("GET", "/fapi/v1/premiumIndex")

    def fill(params):
        return order_receipt(
            side=params["side"],
            reduceOnly=params.get("reduceOnly") == "true",
        )

    http.responses["POST", "/fapi/v1/order"] = fill
    http.responses[premium] = {"symbol": "BTCUSDT", "markPrice": "45000"}
    with pytest.raises(BrokerUnavailable):
        broker.place_market(line, "0.0011", TOKEN)
    assert all(method == "GET" for method, *_ in http.calls)

    http.responses[premium]["markPrice"] = "46000"
    assert (
        broker.place_market(
            {**line, "reference_price": "45000"},
            "0.0011",
            TOKEN,
        )["state"]
        == "filled"
    )
    assert any(
        (method, path) == premium and params == {"symbol": "BTCUSDT"}
        for method, path, params, _ in http.calls
    )

    http.calls.clear()
    for invalid in (
        {"symbol": "BTCUSDT"},
        {"symbol": "BTCUSDT", "markPrice": "0"},
        {"symbol": "BTCUSDT", "markPrice": "Inf"},
        {"symbol": "ETHUSDT", "markPrice": "46000"},
    ):
        http.responses[premium] = invalid
        with pytest.raises(BrokerUnavailable):
            broker.place_market(line, "0.0011", TOKEN)
    assert all(method == "GET" for method, *_ in http.calls)

    http.calls.clear()
    http.responses[premium] = {"symbol": "BTCUSDT", "markPrice": "45000"}
    for action, direction in (("exit-long", "long"), ("exit-short", "short")):
        assert (
            broker.place_market(
                {**line, "action": action, "direction": direction},
                "0.0011",
                TOKEN,
            )["state"]
            == "filled"
        )
    assert all((method, path) != premium for method, path, *_ in http.calls)

    account = http.responses["GET", "/fapi/v2/account"]
    account["assets"][0]["availableBalance"] = "51.5"
    unfrozen = {key: value for key, value in line.items() if key != "quantity"}
    for reference, mark, expected in (
        ("46637", "45000", Decimal(0)),
        ("45000", "46000", Decimal("0.0011")),
    ):
        http.responses[premium] = {"symbol": "BTCUSDT", "markPrice": mark}
        for candidate in (unfrozen, line):
            http.calls.clear()
            assert (
                broker.capacity({**candidate, "reference_price": reference}) == expected
            )
            requests = [
                params
                for method, path, params, _ in http.calls
                if (method, path) == premium
            ]
            assert requests == [{"symbol": "BTCUSDT"}]

    http.responses[premium]["markPrice"] = "45000"
    http.calls.clear()
    assert broker.capacity(
        {
            **line,
            "reference_price": "45000",
            "action": "exit-long",
        }
    ) == Decimal("0.0011")
    assert all((method, path) != premium for method, path, *_ in http.calls)


def test_broker_receives_frozen_order_below_planning_notional_minimum(tmp_path):
    from decimal import Decimal

    from test_paper_entry import OPEN, PREOPEN, approval

    from trend_v3.paper_store import transaction

    http = account_http()
    broker = demo_broker(http)
    account = http.responses["GET", "/fapi/v2/account"]
    usdt = account["assets"][0]
    usdt.update(marginBalance="2000", availableBalance="2000")
    service = paper_service(tmp_path / "minimum.sqlite3", broker)
    plan = plan_btc(service)
    (line,) = plan["lines"]
    assert line["quantity"] == "0.0008"
    assert service.approve(plan["id"], approval(plan), now=PREOPEN)
    orders = []

    def accepted(params):
        orders.append(params)
        return order_receipt(
            clientOrderId=params["newClientOrderId"], origQty=params["quantity"],
            status="NEW", executedQty="0", cumQuote="0", avgPrice="0",
        )

    http.responses["POST", "/fapi/v1/order"] = accepted
    first_call = len(http.calls)
    (submitted,) = service.submit(plan["id"], now=OPEN)
    assert submitted["state"] == "active"
    [order] = orders
    assert order["quantity"] == "0.0008"
    with transaction(service.database) as store:
        assert store.execute("SELECT COUNT(*) FROM attempts").fetchone()[0] == 1
    assert not any(
        path == "/fapi/v1/premiumIndex" for _, path, *_ in http.calls[first_call:]
    )
    assert broker.capacity(line) == Decimal(0)

    usdt.update(marginBalance="5000", availableBalance="5000")
    unfrozen = {field: value for field, value in line.items() if field != "quantity"}
    assert broker.capacity(unfrozen) == Decimal("0.1072")
    for quantity in (None, "0", "0.00115", "120.0001"):
        assert broker.capacity({**line, "quantity": quantity}) == Decimal(0)

    premium = http.responses["GET", "/fapi/v1/premiumIndex"]
    premium["markPrice"] = "45000"
    assert broker.capacity({**line, "quantity": "0.0011"}) == Decimal(0)
    assert broker.capacity(
        {
            **line,
            "quantity": "0.0011",
            "action": "exit-long",
        }
    ) == Decimal("0.1072")
