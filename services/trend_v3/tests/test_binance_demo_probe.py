import json
import ssl
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from types import SimpleNamespace

import pytest

from trend_v3 import binance_demo_probe as probe


def test_host_allowlist_blocks_live_deprecated_http_and_redirects(monkeypatch):
    for host in ("demo-fapi.binance.com", "demo-api.binance.com"):
        for port in ("", ":443"):
            url = f"https://{host}{port}/test?q=1"
            assert probe.validate_demo_url(url) == url

    invalid = [
        "https://fapi.binance.com",
        "https://api.binance.com",
        "https://testnet.binancefuture.com",
        "https://demo-fapi.binance.com.example.org",
        "http://demo-api.binance.com",
        "https://demo-api.binance.com:444",
        "https://demo-api.binance.com:invalid",
        "https://someone:secret@demo-api.binance.com",
        "https://demo-api.binance.com/#fragment",
    ]
    calls = []
    credentials = SimpleNamespace(api_key="demo-key", api_secret="demo-secret")
    for url in invalid:
        with pytest.raises(probe.ProbeSecurityError):
            probe.validate_demo_url(url)
        for base in ("futures_base_url", "spot_base_url"):
            with pytest.raises(probe.ProbeSecurityError):
                probe.BinanceDemoClient(
                    credentials, transport=calls.append, **{base: url}
                )
    assert calls == []

    class RedirectFixture:
        def open(self, request, timeout):
            return redirect.http_error_302(
                request,
                None,
                302,
                "Found",
                {"location": "https://api.binance.com/order"},
            )

    def build_opener(*handlers):
        nonlocal redirect
        redirect = next(
            handler
            for handler in handlers
            if isinstance(handler, probe.urllib.request.HTTPRedirectHandler)
        )
        return RedirectFixture()

    redirect = None
    monkeypatch.setattr(probe.urllib.request, "build_opener", build_opener)
    transport = probe.UrllibTransport()
    with pytest.raises(probe.ProbeSecurityError, match="redirects"):
        transport.request("GET", "https://demo-api.binance.com/api/v3/time")


API_KEY = "demo-key-for-offline-fixtures"
API_SECRET = "demo-secret-with+special/slash"
CREDENTIAL_DATA = {
    "api_key": API_KEY,
    "api_secret": API_SECRET,
    "environment": "SIMULATE",
}
ENV = {
    f"TREND_V3_BINANCE_DEMO_{key.upper()}": value
    for key, value in CREDENTIAL_DATA.items()
}


def test_credentials_permissions_symlink_env_and_redaction(tmp_path, monkeypatch):
    credentials_file = tmp_path / "demo.json"
    credentials_file.write_text(json.dumps(CREDENTIAL_DATA))
    credentials_file.chmod(0o600)
    credentials = probe.load_credentials(credentials_file)
    assert (credentials.api_key, credentials.api_secret) == (API_KEY, API_SECRET)
    assert API_KEY not in repr(credentials)
    assert API_SECRET not in str(credentials)
    assert probe.mask_api_key(API_KEY) == "demo...ures"
    assert probe.mask_api_key("short") == "***"

    symlink = tmp_path / "symlink"
    symlink.symlink_to(credentials_file)
    with pytest.raises(probe.CredentialError):
        probe.load_credentials(symlink)
    hardlink = tmp_path / "hardlink"
    hardlink.hardlink_to(credentials_file)
    with pytest.raises(probe.CredentialError):
        probe.load_credentials(credentials_file)
    hardlink.unlink()
    credentials_file.chmod(0o644)
    with pytest.raises(probe.CredentialError):
        probe.load_credentials(credentials_file)
    credentials_file.chmod(0o600)
    credentials_file.write_text(json.dumps({**CREDENTIAL_DATA, "environment": "LIVE"}))
    with pytest.raises(probe.CredentialError):
        probe.load_credentials(credentials_file)
    with pytest.raises(probe.CredentialError):
        probe.load_credentials(credentials_file, use_env=True, env=ENV)
    assert probe.load_credentials(use_env=True, env=ENV).source == "env"
    for environment in ("", "LIVE", "simulate"):
        invalid_env = {**ENV, "TREND_V3_BINANCE_DEMO_ENVIRONMENT": environment}
        with pytest.raises(probe.CredentialError):
            probe.load_credentials(use_env=True, env=invalid_env)
    for key in ("", "embedded space", "with\nnewline"):
        with pytest.raises(probe.CredentialError):
            probe.load_credentials(
                use_env=True,
                env={**ENV, "TREND_V3_BINANCE_DEMO_API_KEY": key},
            )

    encoded = urllib.parse.quote_plus(API_SECRET)
    quoted = urllib.parse.quote(API_SECRET)
    unsafe = (
        f"X-MBX-APIKEY={API_KEY} {API_SECRET} {encoded} {quoted} "
        "SIGNATURE=3a5B X-MBX-APIKEY: upstream-key"
    )
    secrets = [API_KEY, API_SECRET]
    clean = probe.redact_text(unsafe, secrets)
    assert clean.count("[REDACTED]") == 6
    assert probe.redact_payload({unsafe: [("ok", unsafe)]}, iter(secrets)) == {
        clean: [("ok", clean)],
    }

    class BadResponse:
        def request(self, method, url, **kwargs):
            return probe.HttpResponse(
                403,
                json.dumps({"code": -2015, "msg": unsafe}).encode(),
                {},
                0.0,
            )

    client = probe.BinanceDemoClient(credentials, transport=BadResponse())
    with pytest.raises(probe.BinanceApiError) as caught:
        client.public_request("GET", probe.SPOT_DEMO_BASE_URL, "/api/v3/time")
    assert (caught.value.status, caught.value.code, caught.value.endpoint) == (
        403,
        -2015,
        "/api/v3/time",
    )
    assert caught.value.msg == clean

    class FailedOpener:
        def open(self, request, timeout):
            raise urllib.error.URLError(unsafe)

    monkeypatch.setattr(
        urllib.request, "build_opener", lambda *handlers: FailedOpener()
    )
    client = probe.BinanceDemoClient(credentials)
    with pytest.raises(probe.BinanceTransportError) as caught:
        client.public_request("GET", probe.SPOT_DEMO_BASE_URL, "/api/v3/time")
    assert all(
        value not in str(caught.value)
        for value in (API_KEY, API_SECRET, encoded, quoted, "3a5B", "upstream-key")
    )


class RecordingTransport:
    def __init__(self, respond):
        self.respond = respond
        self.calls = []

    def request(self, method, url, *, headers, body):
        parsed = urllib.parse.urlsplit(url)
        params = dict(urllib.parse.parse_qsl(body.decode() if body else parsed.query))
        self.calls.append((method, url, headers, body))
        status, payload = self.respond(method, parsed.hostname, parsed.path, params)
        return probe.HttpResponse(status, json.dumps(payload).encode(), {}, 8.5)


def test_hmac_signing_and_tv3_client_order_id():
    # OpenSSL HMAC-SHA256 of the literal form-encoded bytes below.
    digest = "62655e8931f903a35b564c7115cdfe2d53ace1f77ce657300b7126cd159a2a84"
    query = "symbol=BTCUSDT&memo=a+%2B%2F&memo=%E4%B8%AD"
    params = [("symbol", "BTCUSDT"), ("memo", "a +/"), ("memo", "中")]
    assert probe.sign_params(params, "fixture-secret") == (
        f"{query}&signature={digest}",
        digest,
    )
    expected_id = "TV3d1407d999e902e051ef2d0c62"
    assert probe.make_client_order_id("fixture-order") == expected_id
    assert len(expected_id) == 28
    assert probe.validate_client_order_id(expected_id) == expected_id
    for invalid in (
        expected_id.lower(),
        expected_id[:-1],
        expected_id + "\n",
        "TV3" + "G" * 25,
        1,
    ):
        with pytest.raises(ValueError):
            probe.validate_client_order_id(invalid)

    transport = RecordingTransport(lambda *_: (200, {}))
    client = probe.BinanceDemoClient(
        probe.DemoCredentials(API_KEY, API_SECRET),
        transport=transport,
        clock_ms=lambda: 1700000001234,
        recv_window=7000,
    )
    path = "/fapi/v1/order/test"
    for method in ("GET", "POST"):
        client.signed_request(
            method, probe.FUTURES_DEMO_BASE_URL, path, {"symbol": "BTCUSDT"}
        )
    get, post = transport.calls
    assert get[0] == "GET" and get[3] is None and get[2]["X-MBX-APIKEY"] == API_KEY
    signed_query = urllib.parse.urlsplit(get[1]).query
    fields = dict(urllib.parse.parse_qsl(signed_query))
    assert fields.keys() == {"symbol", "timestamp", "recvWindow", "signature"}
    assert fields["symbol"] == "BTCUSDT"
    assert fields["timestamp"] == "1700000001234"
    assert fields["recvWindow"] == "7000"
    assert len(fields["signature"]) == 64
    assert post == (
        "POST",
        probe.FUTURES_DEMO_BASE_URL + path,
        {"X-MBX-APIKEY": API_KEY, "Content-Type": "application/x-www-form-urlencoded"},
        signed_query.encode(),
    )


def exchange_info(market):
    futures = market == "futures"
    return {
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "status": "TRADING",
                "baseAsset": "BTC",
                "quoteAsset": "USDT",
                **(
                    {"quantityPrecision": 3, "pricePrecision": 2}
                    if futures
                    else {"baseAssetPrecision": 8, "quotePrecision": 8}
                ),
                "filters": [
                    {
                        "filterType": "LOT_SIZE",
                        "stepSize": "0.00001",
                        "minQty": "0.00001",
                        "maxQty": "20",
                    },
                    {
                        "filterType": "MARKET_LOT_SIZE",
                        "stepSize": "0.001" if futures else "0",
                        "minQty": "0.001" if futures else "0",
                        "maxQty": "10",
                    },
                    {"filterType": "PRICE_FILTER", "tickSize": "0.10"},
                    {"filterType": "MIN_NOTIONAL", "notional": "100"}
                    if futures
                    else {"filterType": "NOTIONAL", "minNotional": "5"},
                ],
            }
        ]
    }


def test_decimal_symbol_rules_and_min_order_sizing():
    futures = probe.parse_symbol_rules(
        exchange_info("futures"), "BTCUSDT", market="futures"
    )
    assert futures.symbol == "BTCUSDT" and futures.market == "futures"
    assert (futures.base_asset, futures.quote_asset) == ("BTC", "USDT")
    assert (
        futures.step_size,
        futures.min_qty,
        futures.max_qty,
        futures.min_notional,
    ) == (
        Decimal("0.001"),
        Decimal("0.001"),
        Decimal("10"),
        Decimal("100"),
    )
    assert (futures.tick_size, futures.quantity_precision, futures.price_precision) == (
        Decimal("0.10"),
        3,
        2,
    )
    sized = probe.compute_min_order_quantity(futures, Decimal("70000"), Decimal("150"))
    assert (sized.quantity, sized.quantity_str, sized.estimated_notional) == (
        Decimal("0.002"),
        "0.002",
        Decimal("140"),
    )
    with pytest.raises(probe.OrderSizingError):
        probe.compute_min_order_quantity(futures, Decimal("90000"), Decimal("150"))
    spot_info = exchange_info("spot")
    spot = probe.parse_symbol_rules(spot_info, "BTCUSDT", market="spot")
    assert (spot.step_size, spot.min_qty, spot.max_qty, spot.min_notional) == (
        Decimal("0.00001"),
        Decimal("0.00001"),
        Decimal("10"),
        Decimal("5"),
    )
    assert (
        probe.compute_min_order_quantity(
            spot,
            Decimal("100000"),
            Decimal("150"),
        ).quantity_str
        == "0.00005"
    )

    spot_info["symbols"][0]["filters"][0]["minQty"] = "0.00011"
    spot = probe.parse_symbol_rules(spot_info, "BTCUSDT", market="spot")
    assert (
        probe.compute_min_order_quantity(
            spot,
            Decimal("100000"),
            Decimal("150"),
        ).quantity_str
        == "0.00011"
    )
    for price in ("Infinity", "NaN", "0", "-1"):
        with pytest.raises(probe.OrderSizingError):
            probe.compute_min_order_quantity(spot, Decimal(price), Decimal("150"))
    assert probe.format_decimal(Decimal("100.00")) == "100"
    assert probe.format_decimal(Decimal("0")) == "0"
    with pytest.raises(probe.OrderSizingError):
        probe.format_decimal(Decimal("NaN"))


def market_response(method, host, path, params):
    assert method == "GET"
    market = "futures" if host == "demo-fapi.binance.com" else "spot"
    if path.endswith("/exchangeInfo"):
        assert params == ({} if market == "futures" else {"symbol": "BTCUSDT"})
        return 200, exchange_info(market)
    if path.endswith("/ticker/price"):
        assert params == {"symbol": "BTCUSDT"}
        return 200, {"price": "70000" if market == "futures" else "100000"}
    raise AssertionError(f"Unexpected market endpoint {path}")


def test_readonly_probe_and_margin_graceful_degradation(capsys, tmp_path):
    reads = {
        "/fapi/v1/time": {"serverTime": 1700000000100},
        "/fapi/v1/premiumIndex": {"markPrice": "69999"},
        "/fapi/v1/positionSide/dual": {"dualSidePosition": False},
        "/fapi/v2/account": {"totalWalletBalance": "2000"},
        "/fapi/v2/positionRisk": [{"positionAmt": "0"}],
        "/fapi/v1/userTrades": [{"orderId": 42}],
        "/api/v3/time": {"serverTime": 1700000000200},
        "/api/v3/account": {"canTrade": True},
        "/api/v3/myTrades": [{"orderId": 43}],
    }
    cases = [
        (404, {"code": -1100, "msg": f"{API_KEY} signature=caFE {API_SECRET}"}),
        (200, {"borrowEnabled": False, "tradeEnabled": True}),
    ]
    for status, margin in cases:

        def respond(method, host, path, params):
            assert method == "GET"
            assert host == (
                "demo-fapi.binance.com"
                if path.startswith("/fapi/")
                else "demo-api.binance.com"
            )
            if path in {"/fapi/v1/userTrades", "/api/v3/myTrades", "/fapi/v1/income"}:
                assert params["symbol"] == "BTCUSDT" and params["limit"] == "5"
            if path in {"/fapi/v2/positionRisk", "/fapi/v1/premiumIndex"}:
                assert params["symbol"] == "BTCUSDT"
            if path in {
                "/fapi/v1/positionSide/dual",
                "/fapi/v2/account",
                "/fapi/v2/positionRisk",
                "/fapi/v1/userTrades",
                "/fapi/v1/income",
                "/api/v3/account",
                "/api/v3/myTrades",
                "/sapi/v1/margin/account",
            }:
                assert len(params["signature"]) == 64
            if path == "/sapi/v1/margin/account":
                return status, margin
            if path == "/fapi/v1/income":
                return 200, [{"incomeType": params["incomeType"]}]
            if path in reads:
                return 200, reads[path]
            return market_response(method, host, path, params)

        transport = RecordingTransport(respond)
        output = tmp_path / "read.json"
        assert (
            probe.main(
                ["--credentials-from-env", "--output", str(output)],
                transport=transport,
                env=ENV,
                clock_ms=lambda: 1700000000000,
            )
            == 0
        )
        raw = capsys.readouterr().out
        assert output.read_text() == raw
        assert all(value not in raw for value in (API_KEY, API_SECRET, "caFE"))
        result = json.loads(raw)
        assert result["ok"] is True and result["probe_mode"] == "readonly"

        futures = result["futures"]
        assert (
            futures["time"] == reads["/fapi/v1/time"]
            and futures["time_elapsed_ms"] == 8.5
        )
        assert futures["exchange_info"]["step_size"] == "0.001"
        assert futures["ticker_price"] == {"price": "70000"}
        assert futures["premium_index"] == reads["/fapi/v1/premiumIndex"]
        assert futures["position_mode"] == reads["/fapi/v1/positionSide/dual"]
        assert futures["account"] == reads["/fapi/v2/account"]
        assert futures["positions"] == reads["/fapi/v2/positionRisk"]
        assert futures["user_trades"] == reads["/fapi/v1/userTrades"]
        assert futures["commission_income"] == [{"incomeType": "COMMISSION"}]
        assert futures["funding_fee_income"] == [{"incomeType": "FUNDING_FEE"}]

        spot = result["spot"]
        assert spot["time"] == reads["/api/v3/time"] and spot["time_elapsed_ms"] == 8.5
        assert spot["exchange_info"]["min_notional"] == "5"
        assert spot["ticker_price"] == {"price": "100000"}
        assert spot["account"] == reads["/api/v3/account"]
        assert spot["my_trades"] == reads["/api/v3/myTrades"]
        if status == 404:
            assert spot["margin"] == {
                "supported": False,
                "http_status": 404,
                "binance_code": -1100,
                "message": "[REDACTED] signature=[REDACTED] [REDACTED]",
            }
        else:
            assert spot["margin"] == {
                "supported": True,
                "http_status": 200,
                "binance_code": None,
                "borrow_enabled": False,
                "trade_enabled": True,
            }
        assert len(transport.calls) == 16
        for method, url, headers, _ in transport.calls:
            assert method == "GET"
            if "signature=" in url:
                assert headers["X-MBX-APIKEY"] == API_KEY
                assert (
                    urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)[
                        "signature"
                    ][0]
                    not in raw
                )


def test_order_test_probe_futures_long_short_and_spot_long(capsys):
    placements = []

    def respond(method, host, path, params):
        if method == "GET":
            return market_response(method, host, path, params)
        assert method == "POST"
        assert path in {"/fapi/v1/order/test", "/api/v3/order/test"}
        assert host == (
            "demo-fapi.binance.com"
            if path.startswith("/fapi/")
            else "demo-api.binance.com"
        )
        assert params["symbol"] == "BTCUSDT" and params["type"] == "MARKET"
        assert probe.validate_client_order_id(params["newClientOrderId"])
        assert len(params["signature"]) == 64
        placements.append(
            (path, params["side"], params["quantity"], params["newClientOrderId"])
        )
        return 200, {}

    transport = RecordingTransport(respond)
    assert (
        probe.main(
            ["order-test", "--credentials-from-env"],
            transport=transport,
            env=ENV,
        )
        == 0
    )
    assert [placement[:3] for placement in placements] == [
        ("/fapi/v1/order/test", "BUY", "0.002"),
        ("/fapi/v1/order/test", "SELL", "0.002"),
        ("/api/v3/order/test", "BUY", "0.00005"),
    ]
    assert len({placement[3] for placement in placements}) == 3
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] is True and result["probe_mode"] == "order-test"
    assert [leg["http_status"] for leg in result["legs"]] == [200, 200, 200]
    assert [leg["client_order_id"] for leg in result["legs"]] == [
        p[3] for p in placements
    ]
    assert [leg["sizing"]["estimated_notional"] for leg in result["legs"]] == [
        "140",
        "140",
        "5",
    ]


CONFIRM = ["--execute-roundtrip", "--confirm-demo-order"]


def test_roundtrip_requires_dual_confirmation_and_flat_precondition(capsys):
    transport = RecordingTransport(
        lambda *_: pytest.fail("HTTP request before confirmation")
    )
    client = probe.BinanceDemoClient(
        probe.DemoCredentials(API_KEY, API_SECRET), transport=transport
    )
    for execute, confirm in ((False, False), (True, False), (False, True), (1, True)):
        with pytest.raises(probe.ConfirmationRequiredError):
            probe.run_roundtrip_probe(
                client,
                execute_roundtrip=execute,
                confirm_demo_order=confirm,
            )
    for mode, flags in (
        ("roundtrip", []),
        ("roundtrip", CONFIRM[:1]),
        ("roundtrip", CONFIRM[1:]),
        ("readonly", CONFIRM[:1]),
        ("order-test", CONFIRM[1:]),
    ):
        assert probe.main([mode, *flags], transport=transport, env={}) == 2
        assert (
            json.loads(capsys.readouterr().out)["error"] == "ConfirmationRequiredError"
        )
    assert transport.calls == []

    for leg, positions, balances, open_orders in (
        ("futures-long", [{"positionAmt": "-0.001"}], [], []),
        ("futures-short", [{"positionAmt": "0"}], [], [{"orderId": 1}]),
        ("spot-long", [], [{"asset": "BTC", "free": "0.00001", "locked": "0"}], []),
        ("spot-long", [], [{"asset": "BTC", "free": "0", "locked": "0.000001"}], []),
        (
            "spot-long",
            [],
            [{"asset": "BTC", "free": "0", "locked": "0"}],
            [{"orderId": 2}],
        ),
    ):

        def respond(method, host, path, params):
            assert method == "GET", "Precondition failure must precede all writes"
            if path.endswith("/positionRisk"):
                return 200, positions
            if path.endswith("/openOrders"):
                return 200, open_orders
            if path == "/api/v3/account":
                return 200, {"balances": balances}
            return market_response(method, host, path, params)

        transport = RecordingTransport(respond)
        client = probe.BinanceDemoClient(
            probe.DemoCredentials(API_KEY, API_SECRET),
            transport=transport,
        )
        with pytest.raises(probe.PreconditionError):
            probe.run_roundtrip_probe(
                client,
                mode=leg,
                execute_roundtrip=True,
                confirm_demo_order=True,
            )
        assert transport.calls
        assert all(method == "GET" for method, *_ in transport.calls)


class RoundtripExchange:
    """Exchange double that updates positions on the poll that fills an order."""

    def __init__(self, *, fee_in_base=True):
        self.fee_in_base = fee_in_base
        self.hedged = True
        self.leverage = 20
        self.position = Decimal(0)
        self.base_free = Decimal(0)
        self.orders = {}
        self.placements = []
        self.trades = {"futures": [], "spot": []}
        self.incomes = []
        self.next_id = 100
        self.position_reads = []
        self.balance_reads = []

    def respond(self, method, host, path, params):
        market = "futures" if host == "demo-fapi.binance.com" else "spot"
        if path == "/api/v3/exchangeInfo":
            status, info = market_response(method, host, path, params)
            info["symbols"][0]["filters"][-1]["minNotional"] = "5.10"
            return status, info
        if path.endswith(("/exchangeInfo", "/ticker/price")):
            return market_response(method, host, path, params)
        assert len(params["signature"]) == 64
        if path.endswith("/positionRisk"):
            self.position_reads.append(self.position)
            return 200, [{"symbol": "BTCUSDT", "positionAmt": str(self.position)}]
        if path.endswith("/openOrders"):
            return 200, []
        if path.endswith("/positionSide/dual"):
            if method == "POST":
                assert params["dualSidePosition"] == "false"
                self.hedged = False
                return 200, {"code": 200}
            return 200, {"dualSidePosition": self.hedged}
        if path.endswith("/leverage"):
            assert method == "POST" and params["symbol"] == "BTCUSDT"
            assert params["leverage"] == "1"
            self.leverage = 1
            return 200, {"leverage": 1}
        if path == "/api/v3/account":
            self.balance_reads.append(self.base_free)
            return 200, {
                "balances": [
                    {"asset": "BTC", "free": str(self.base_free), "locked": "0"}
                ]
            }
        if path.endswith("/order"):
            return self.order(method, market, params)
        if path.endswith(("/userTrades", "/myTrades")):
            rows = self.trades[market] + [{"orderId": 999, "id": 999}]
            if "orderId" in params:
                rows = [row for row in rows if str(row["orderId"]) == params["orderId"]]
            return 200, rows
        if path.endswith("/income"):
            self.incomes.append(params["incomeType"])
            return 200, [{"incomeType": params["incomeType"], "income": "-0.01"}]
        raise AssertionError(f"Unexpected round-trip endpoint {path}")

    def order(self, method, market, params):
        if method == "POST":
            cid = params["newClientOrderId"]
            assert cid not in self.orders and probe.validate_client_order_id(cid) == cid
            assert params["symbol"] == "BTCUSDT" and params["type"] == "MARKET"
            if market == "futures":
                assert not self.hedged and self.leverage == 1
                assert params["newOrderRespType"] == "RESULT"
                assert params.get("reduceOnly") == ("true" if self.position else None)
            else:
                assert params["newOrderRespType"] == "FULL"
                assert "reduceOnly" not in params
            self.next_id += 1
            self.orders[cid] = (self.next_id, market, params)
            self.placements.append((market, params["side"], params["quantity"]))
            return 200, {
                "orderId": self.next_id,
                "clientOrderId": cid,
                "status": "NEW",
                "executedQty": "0",
            }
        assert method == "GET" and params["symbol"] == "BTCUSDT"
        cid = params["origClientOrderId"]
        order_id, placed_market, placed = self.orders[cid]
        assert placed_market == market
        buy = placed["side"] == "BUY"
        qty = Decimal(placed["quantity"])
        # The short entry expires partially filled. Close only the filled quantity.
        partial = market == "futures" and not buy and self.position == 0
        if partial:
            qty = Decimal("0.001")
        trade = {
            "orderId": order_id,
            "id": order_id,
            "commission": "0.01",
            "commissionAsset": "USDT",
            "qty": str(qty),
        }
        if market == "futures":
            self.position += qty if buy else -qty
        elif buy:
            if self.fee_in_base:
                trade.update(commissionAsset="BTC", commission="0.000002")
            self.base_free += qty - (
                Decimal(trade["commission"]) if self.fee_in_base else 0
            )
        else:
            # The market rises after the buy, so the post-fee sell clears $5.10.
            assert qty <= self.base_free and qty * 102000 >= Decimal("5.10")
            self.base_free -= qty
        self.trades[market].append(trade)
        return 200, {
            "orderId": order_id,
            "clientOrderId": cid,
            "status": "EXPIRED" if partial else "FILLED",
            "executedQty": str(qty),
        }


def test_roundtrip_futures_long_short_and_spot_long_close_to_flat(capsys):
    for fee_in_base in (True, False):
        exchange = RoundtripExchange(fee_in_base=fee_in_base)
        transport = RecordingTransport(exchange.respond)
        sleeps = []
        assert (
            probe.main(
                ["roundtrip", "--credentials-from-env", *CONFIRM],
                transport=transport,
                env=ENV,
                sleep=sleeps.append,
                clock_ms=lambda: 1700000000000,
            )
            == 0
        )
        raw = capsys.readouterr().out
        assert API_KEY not in raw and API_SECRET not in raw and "signature=" not in raw
        result = json.loads(raw)
        assert result["ok"] is True
        assert [leg["mode"] for leg in result["legs"]] == [
            "futures-long",
            "futures-short",
            "spot-long",
        ]
        assert all(leg["status"] == "CLOSED_FLAT" for leg in result["legs"])
        spot_sell = "0.00005" if fee_in_base else "0.00006"
        assert exchange.placements == [
            ("futures", "BUY", "0.002"),
            ("futures", "SELL", "0.002"),
            ("futures", "SELL", "0.002"),
            ("futures", "BUY", "0.001"),
            ("spot", "BUY", "0.00006"),
            ("spot", "SELL", spot_sell),
        ]
        assert sleeps == [0.5] * 6
        assert exchange.position == 0 and exchange.position_reads == [0, 0, 0, 0]
        assert exchange.base_free == Decimal("0.000008" if fee_in_base else "0")
        assert result["legs"][2]["residual_dust"] == (
            "0.000008" if fee_in_base else "0"
        )
        assert exchange.incomes == ["COMMISSION", "FUNDING_FEE"] * 2
        expected_fills = [[101, 102], [103, 104], [105, 106]]
        for leg, orders in zip(result["legs"], expected_fills, strict=True):
            assert [trade["orderId"] for trade in leg["trades"]] == orders
            for stage, order_id in zip(("entry", "close"), orders, strict=True):
                assert leg[stage]["order_id"] == order_id
                assert leg[stage]["client_order_id"] in exchange.orders
        assert len(exchange.orders) == 6


class FailedCloseExchange(RoundtripExchange):
    def __init__(self, failure):
        super().__init__()
        self.failure = failure
        self.close_attempts = []

    def order(self, method, market, params):
        closing = params.get("reduceOnly") == "true" or (
            market == "spot" and params.get("side") == "SELL"
        )
        if method == "POST" and closing:
            self.close_attempts.append(market)
            if self.failure == "rejected":
                return 400, {
                    "code": -2010,
                    "msg": f"Close rejected {API_KEY} signature=faCE",
                }
        if method == "GET":
            cid = params["origClientOrderId"]
            order_id, _, placed = self.orders[cid]
            if placed.get("reduceOnly") == "true":
                if self.failure == "not-flat":
                    return 200, {
                        "orderId": order_id,
                        "clientOrderId": cid,
                        "status": "FILLED",
                        "executedQty": placed["quantity"],
                    }
                if self.failure == "timeout":
                    return 200, {
                        "orderId": order_id,
                        "clientOrderId": cid,
                        "status": "NEW",
                        "executedQty": "0",
                    }
        return super().order(method, market, params)


def test_roundtrip_close_failure_reports_open_position_warning_and_stops(capsys):
    for mode, failure in (
        ("all", "rejected"),
        ("all", "not-flat"),
        ("all", "timeout"),
        ("spot-long", "rejected"),
    ):
        exchange = FailedCloseExchange(failure)
        transport = RecordingTransport(exchange.respond)
        sleeps = []
        assert (
            probe.main(
                ["roundtrip", "--mode", mode, "--credentials-from-env", *CONFIRM],
                transport=transport,
                env=ENV,
                sleep=sleeps.append,
            )
            == 1
        )
        raw = capsys.readouterr().out
        assert API_KEY not in raw and API_SECRET not in raw and "faCE" not in raw
        result = json.loads(raw)
        assert result["ok"] is False and len(result["legs"]) == 1
        leg = result["legs"][0]
        assert leg["status"] == "CLOSE_FAILED_POSITION_OPEN"
        assert leg["close_warning"]
        assert "client_order_id" in leg["close"]
        if mode == "spot-long":
            assert exchange.close_attempts == ["spot"]
            assert exchange.placements == [("spot", "BUY", "0.00006")]
            assert leg["remaining_base_free"] == "0.000058"
            assert leg["remaining_base_locked"] == "0"
        else:
            assert exchange.close_attempts == ["futures"]
            assert leg["mode"] == "futures-long"
            assert leg["remaining_position_amt"] == "0.002"
            assert all(
                "demo-api.binance.com" not in url for _, url, *_ in transport.calls
            )
            assert [order for order in exchange.placements if order[1] == "BUY"] == [
                ("futures", "BUY", "0.002"),
            ]
        if failure == "timeout":
            assert len(sleeps) == 11  # One entry poll plus the ten-attempt close bound.


def test_urllib_transport_proxy_keeps_tls_verification_and_blocks_bad_proxy(
    monkeypatch,
):
    opener_handlers = []

    def build_opener(*handlers):
        opener_handlers.append(handlers)
        return object()

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    for url in ("http://proxy.example:8080", "https://proxy.example:8443"):
        assert probe.validate_proxy_url(url) == url
        probe.UrllibTransport(proxy_url=url)
        handlers = opener_handlers[-1]
        proxy_handler = next(
            h for h in handlers if isinstance(h, urllib.request.ProxyHandler)
        )
        https_handler = next(
            h for h in handlers if isinstance(h, urllib.request.HTTPSHandler)
        )
        redirect_handler = next(
            h for h in handlers if isinstance(h, urllib.request.HTTPRedirectHandler)
        )
        assert proxy_handler.proxies == {"https": url}
        assert isinstance(https_handler._context, ssl.SSLContext)
        assert https_handler._context.check_hostname is True
        assert https_handler._context.verify_mode == ssl.CERT_REQUIRED
        with pytest.raises(probe.ProbeSecurityError, match="redirects"):
            redirect_handler.redirect_request(
                None,
                None,
                307,
                "Redirect",
                {},
                "https://demo-api.binance.com/alternate",
            )

    for url in ("file:///tmp/proxy", "ftp://proxy.example", "https:///missing-host"):
        with pytest.raises(probe.ProbeSecurityError):
            probe.UrllibTransport(proxy_url=url)
    assert len(opener_handlers) == 2
