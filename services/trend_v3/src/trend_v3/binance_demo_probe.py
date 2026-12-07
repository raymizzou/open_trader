"""Standalone probe for Binance Demo Spot and USD-M Futures."""

import argparse
import hashlib
import hmac
import http.client
import json
import math
import os
import re
import ssl
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path
from typing import Any

FUTURES_DEMO_BASE_URL = "https://demo-fapi.binance.com"
SPOT_DEMO_BASE_URL = "https://demo-api.binance.com"
ALLOWED_DEMO_HOSTS = frozenset({"demo-fapi.binance.com", "demo-api.binance.com"})
CLIENT_ORDER_ID_RE = re.compile(r"^TV3[0-9a-f]{25}$")
DEFAULT_CREDENTIALS_PATH = (
    Path.home() / ".config/trend-v3/paper-entry/binance-demo.json"
)


class BinanceProbeError(RuntimeError):
    """Base error for the probe."""


class ProbeSecurityError(BinanceProbeError):
    """The URL or transport violates the Demo-only boundary."""


class CredentialError(BinanceProbeError):
    """The explicitly selected Demo credentials could not be loaded."""


class BinanceTransportError(BinanceProbeError):
    """The transport could not complete the request."""


class BinanceApiError(BinanceProbeError):
    def __init__(self, status: int, code: int | None, msg: str, endpoint: str):
        self.status = status
        self.code = code
        self.msg = redact_text(msg)
        self.endpoint = redact_text(endpoint.partition("?")[0])
        super().__init__(
            f"{self.endpoint}: HTTP {status}, Binance code {code}: {self.msg}"
        )


@dataclass(frozen=True)
class DemoCredentials:
    api_key: str
    api_secret: str
    environment: str = "SIMULATE"
    source: str = "file"

    def __repr__(self) -> str:
        return "DemoCredentials(api_key=[REDACTED], api_secret=[REDACTED])"

    __str__ = __repr__


def load_credentials(
    path: Path | str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    use_env: bool = False,
) -> DemoCredentials:
    if use_env:
        if path is not None:
            raise CredentialError(
                "Choose either a credentials file or environment credentials"
            )
        environment = os.environ if env is None else env
        values = {
            key: environment.get(f"TREND_V3_BINANCE_DEMO_{key.upper()}")
            for key in ("api_key", "api_secret", "environment")
        }
    else:
        target = DEFAULT_CREDENTIALS_PATH if path is None else Path(path)
        try:
            fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            try:
                info = os.fstat(fd)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_nlink != 1
                    or info.st_size > 65536
                ):
                    raise CredentialError(
                        "Credentials require an owned, private 0600 regular file"
                    )
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    payload = stream.read(65537)
                if len(payload) > 65536:
                    raise CredentialError("Credentials file exceeds 65536 bytes")
                values = json.loads(payload)
            finally:
                os.close(fd)
        except (OSError, ValueError, RecursionError):
            raise CredentialError(
                "Could not read a private Demo credentials JSON file"
            ) from None
    if not isinstance(values, dict) or values.get("environment") != "SIMULATE":
        raise CredentialError(
            "Credentials must explicitly identify the SIMULATE environment"
        )
    api_key, api_secret = values.get("api_key"), values.get("api_secret")
    if any(
        not isinstance(value, str) or not value or any(char.isspace() for char in value)
        for value in (api_key, api_secret)
    ):
        raise CredentialError(
            "Demo credentials require a non-empty key and secret without spaces"
        )
    return DemoCredentials(api_key, api_secret, source="env" if use_env else "file")


def mask_api_key(api_key: str) -> str:
    return f"{api_key[:4]}...{api_key[-4:]}" if len(api_key) >= 12 else "***"


def redact_text(value: str, secrets: Iterable[str] = ()) -> str:
    patterns = {
        variant
        for secret in secrets
        if secret
        for variant in (
            secret,
            urllib.parse.quote_plus(secret),
            urllib.parse.quote(secret),
        )
    }
    value = re.sub(
        r"signature=(?:[0-9a-f]+|\[REDACTED\])",
        "signature=[REDACTED]",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        r"X-MBX-APIKEY\s*[:=]\s*\S+",
        "X-MBX-APIKEY: [REDACTED]",
        value,
        flags=re.IGNORECASE,
    )
    if patterns:
        pattern = "|".join(
            re.escape(secret) for secret in sorted(patterns, key=len, reverse=True)
        )
        # Leave existing redaction markers intact on repeated passes.
        value = re.sub(r"\[REDACTED\]|" + pattern, "[REDACTED]", value)
    return value


def redact_payload(obj: Any, secrets: Iterable[str] = ()) -> Any:
    secrets = tuple(secrets)
    if isinstance(obj, str):
        return redact_text(obj, secrets)
    if isinstance(obj, dict):
        return {
            redact_payload(key, secrets): redact_payload(val, secrets)
            for key, val in obj.items()
        }
    if isinstance(obj, list):
        return [redact_payload(item, secrets) for item in obj]
    if isinstance(obj, tuple):
        return tuple(redact_payload(item, secrets) for item in obj)
    return obj


def sign_params(
    params: Mapping[str, str] | Sequence[tuple[str, str]],
    api_secret: str,
) -> tuple[str, str]:
    items = list(params.items()) if isinstance(params, Mapping) else params
    query = urllib.parse.urlencode(items)
    signature = hmac.new(
        api_secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256
    )
    digest = signature.hexdigest()
    return f"{query}&signature={digest}", digest


def make_client_order_id(seed: str) -> str:
    return "TV3" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:25]


def validate_client_order_id(value: str) -> str:
    if not isinstance(value, str) or not CLIENT_ORDER_ID_RE.fullmatch(value):
        raise ValueError("Expected a 28-character TV3 client order ID")
    return value


def validate_demo_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url)
        allowed = (
            parsed.scheme == "https"
            and parsed.hostname in ALLOWED_DEMO_HOSTS
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
            and "#" not in url
            and not any(char.isspace() or ord(char) < 32 for char in url)
        )
    except ValueError:
        allowed = False
    if not allowed:
        raise ProbeSecurityError("Only HTTPS Binance Demo URLs are allowed")
    return url


def validate_proxy_url(proxy_url: str) -> str:
    try:
        proxy = urllib.parse.urlsplit(proxy_url)
        allowed = (
            proxy.scheme == "http"
            and bool(proxy.hostname)
            and proxy.port != 0
            and not any(char.isspace() or ord(char) < 32 for char in proxy_url)
        )
    except ValueError:
        allowed = False
    if not allowed:
        raise ProbeSecurityError(
            "Only http:// CONNECT proxies are supported for verified HTTPS tunneling "
            "to Binance Demo"
        )
    return proxy_url


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: dict[str, str]
    elapsed_ms: float


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProbeSecurityError(
            "HTTP redirects are not allowed for Binance Demo API requests"
        )


class UrllibTransport:
    def __init__(
        self,
        *,
        timeout: float = 15.0,
        proxy_url: str | None = None,
        env: Mapping[str, str] | None = None,
    ):
        self.timeout = timeout
        if proxy_url is None:
            proxy_url = (
                urllib.request.getproxies().get("https")
                if env is None
                else env.get("https_proxy", env.get("HTTPS_PROXY"))
            )
        # CONNECT to the proxy is plaintext. TLS authenticates the Demo host.
        proxies = {"https": validate_proxy_url(proxy_url)} if proxy_url else {}
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(proxies),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()),
            _NoRedirectHandler(),
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
    ) -> HttpResponse:
        started = time.monotonic()
        request = urllib.request.Request(
            validate_demo_url(url),
            data=body,
            headers=headers or {},
            method=method,
        )
        try:
            try:
                response = self._opener.open(request, timeout=self.timeout)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                return HttpResponse(
                    response.code,
                    response.read(),
                    dict(response.headers),
                    (time.monotonic() - started) * 1000,
                )
        except (OSError, ValueError, http.client.HTTPException):
            raise BinanceTransportError("Binance Demo HTTPS request failed") from None


class BinanceDemoClient:
    def __init__(
        self,
        credentials: DemoCredentials,
        *,
        futures_base_url: str = FUTURES_DEMO_BASE_URL,
        spot_base_url: str = SPOT_DEMO_BASE_URL,
        transport=None,
        clock_ms=None,
        sleep=None,
        recv_window: int = 5000,
    ):
        self.futures_base_url = validate_demo_url(futures_base_url)
        self.spot_base_url = validate_demo_url(spot_base_url)
        self.credentials = credentials
        self.clock_ms = (
            clock_ms if clock_ms is not None else lambda: int(time.time() * 1000)
        )
        self.recv_window = recv_window
        self.sleep = time.sleep if sleep is None else sleep
        self.transport = UrllibTransport() if transport is None else transport

    @property
    def secrets(self) -> tuple[str, str]:
        return self.credentials.api_key, self.credentials.api_secret

    def public_request(self, method, base_url, path, params=None):
        query = urllib.parse.urlencode(params or ())
        url = self._endpoint_url(base_url, path)
        if query:
            url += f"?{query}"
        return self._request(method, url, path)

    def signed_request(self, method, base_url, path, params=None):
        url = self._endpoint_url(base_url, path)
        items = list(params.items() if isinstance(params, Mapping) else params or ())
        if any(key in {"timestamp", "recvWindow", "signature"} for key, _ in items):
            raise ProbeSecurityError("Signing parameters are set by the Demo client")
        items.extend(
            (("timestamp", str(self.clock_ms())), ("recvWindow", str(self.recv_window)))
        )
        query, signature = sign_params(items, self.credentials.api_secret)
        headers = {"X-MBX-APIKEY": self.credentials.api_key}
        if method == "POST":
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            return self._request(
                method,
                url,
                path,
                headers=headers,
                body=query.encode("utf-8"),
                signature=signature,
            )
        if method in {"GET", "DELETE"}:
            return self._request(
                method, f"{url}?{query}", path, headers=headers, signature=signature
            )
        raise ProbeSecurityError("Unsupported method for Binance Demo signed requests")

    @staticmethod
    def _endpoint_url(base_url: str, path: str) -> str:
        base = urllib.parse.urlsplit(validate_demo_url(base_url))
        if (
            base.path not in ("", "/")
            or "?" in base_url
            or not path.startswith("/")
            or path.startswith("//")
            or "?" in path
            or "#" in path
        ):
            raise ProbeSecurityError(
                "Expected a Demo base URL and a bare endpoint path"
            )
        return base_url.rstrip("/") + path

    def _request(self, method, url, path, *, headers=None, body=None, signature=""):
        secrets = (*self.secrets, signature)
        try:
            response = self.transport.request(
                method,
                validate_demo_url(url),
                headers=headers,
                body=body,
            )
        except BinanceTransportError as error:
            raise BinanceTransportError(redact_text(str(error), secrets)) from None
        endpoint = redact_text(path, secrets)
        try:
            payload = json.loads(response.body)
        except (ValueError, RecursionError):
            message = response.body.decode("utf-8", errors="replace")
            raise BinanceApiError(
                response.status,
                None,
                redact_text(message, secrets),
                endpoint,
            ) from None
        if not 200 <= response.status < 300:
            code = payload.get("code") if isinstance(payload, dict) else None
            message = (
                payload.get("msg", payload) if isinstance(payload, dict) else payload
            )
            raise BinanceApiError(
                response.status,
                code if type(code) is int else None,
                redact_text(str(message), secrets),
                endpoint,
            )
        if signature:
            payload = redact_payload(payload, (signature,))
        return payload, response


class OrderSizingError(BinanceProbeError):
    """Symbol rules, price, or size do not permit the configured order."""


@dataclass(frozen=True)
class SymbolRules:
    symbol: str
    market: str
    status: str
    base_asset: str
    quote_asset: str
    step_size: Decimal
    min_qty: Decimal
    max_qty: Decimal
    min_notional: Decimal
    tick_size: Decimal
    quantity_precision: int
    price_precision: int


@dataclass(frozen=True)
class OrderSizing:
    quantity: Decimal
    quantity_str: str
    reference_price: Decimal
    estimated_notional: Decimal
    max_notional: Decimal


def _finite_decimal(value: Any) -> Decimal:
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise OrderSizingError("Expected a finite decimal") from None
    if not number.is_finite():
        raise OrderSizingError("Expected a finite decimal")
    return number


def format_decimal(value: Decimal) -> str:
    if not value.is_finite():
        raise OrderSizingError("Expected a finite decimal")
    if not value:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def parse_symbol_rules(
    exchange_info: Mapping[str, Any],
    symbol: str,
    *,
    market: str,
) -> SymbolRules:
    try:
        row = next(row for row in exchange_info["symbols"] if row["symbol"] == symbol)
        filters = {item["filterType"]: item for item in row["filters"]}
        lot = filters["LOT_SIZE"]
        market_lot = filters.get("MARKET_LOT_SIZE", {})
        step = _finite_decimal(lot["stepSize"])
        min_qty = _finite_decimal(lot["minQty"])
        max_qty = _finite_decimal(lot["maxQty"])
        market_step = _finite_decimal(market_lot.get("stepSize", 0))
        market_min = _finite_decimal(market_lot.get("minQty", 0))
        market_max = _finite_decimal(market_lot.get("maxQty", 0))
        if market_max > 0:
            max_qty = min(max_qty, market_max) if max_qty > 0 else market_max
        notional = filters.get("MIN_NOTIONAL", {})
        min_notional = max(
            _finite_decimal(notional.get("notional", notional.get("minNotional", 0))),
            _finite_decimal(filters.get("NOTIONAL", {}).get("minNotional", 0)),
        )
        return SymbolRules(
            symbol=symbol,
            market=market,
            status=row["status"],
            base_asset=row["baseAsset"],
            quote_asset=row["quoteAsset"],
            step_size=market_step if market_step > 0 else step,
            min_qty=max(min_qty, market_min),
            max_qty=max_qty,
            min_notional=min_notional,
            tick_size=_finite_decimal(filters["PRICE_FILTER"]["tickSize"]),
            quantity_precision=int(
                row.get("quantityPrecision", row.get("baseAssetPrecision", 0))
            ),
            price_precision=int(
                row.get("pricePrecision", row.get("quotePrecision", 0))
            ),
        )
    except (KeyError, StopIteration, TypeError, ValueError):
        raise OrderSizingError(
            "Exchange info lacks valid rules for the requested symbol"
        ) from None


def compute_min_order_quantity(
    rules: SymbolRules,
    reference_price: Decimal,
    max_notional: Decimal,
) -> OrderSizing:
    if rules.quote_asset != "USDT":
        raise OrderSizingError(
            "Demo max-notional cap in USDT requires a USDT-quoted symbol"
        )
    step = rules.step_size
    if rules.status != "TRADING" or any(
        not value.is_finite() or value <= 0
        for value in (reference_price, max_notional, step)
    ):
        raise OrderSizingError(
            "Sizing requires a trading symbol and positive price, step, and cap"
        )
    raw_min = max(rules.min_qty, rules.min_notional / reference_price, step)
    quantity = (raw_min / step).to_integral_value(rounding=ROUND_CEILING) * step
    estimated_notional = quantity * reference_price
    if estimated_notional < rules.min_notional:
        quantity += step
        estimated_notional = quantity * reference_price
    if rules.max_qty > 0 and quantity > rules.max_qty:
        raise OrderSizingError(
            "Minimum valid quantity exceeds the exchange maximum quantity"
        )
    if estimated_notional > max_notional:
        raise OrderSizingError("Minimum valid notional exceeds the configured cap")
    return OrderSizing(
        quantity,
        format_decimal(quantity),
        reference_price,
        estimated_notional,
        max_notional,
    )


_DEFAULT_SPOT_TAKER_FEE = Decimal("0.001")


def compute_spot_roundtrip_quantity(
    rules: SymbolRules,
    reference_price: Decimal,
    max_notional: Decimal,
    *,
    fee_rate: Decimal = _DEFAULT_SPOT_TAKER_FEE,
) -> OrderSizing:
    if not fee_rate.is_finite() or not 0 <= fee_rate < 1:
        raise OrderSizingError("Spot taker fee rate must be finite and in [0, 1)")
    min_sell = compute_min_order_quantity(rules, reference_price, max_notional)
    if fee_rate == 0:
        return min_sell
    # Round up the exact buy step count even when the fee is below Decimal precision.
    net_per_step = Fraction(rules.step_size) * (1 - Fraction(fee_rate))
    buy_steps = math.ceil(Fraction(min_sell.quantity) / net_per_step)
    buy_qty = buy_steps * rules.step_size
    notional = buy_qty * reference_price
    if (rules.max_qty != 0 and buy_qty > rules.max_qty) or notional > max_notional:
        raise OrderSizingError(
            "Spot round-trip quantity covering base-asset fee and sell minimum "
            "exceeds cap"
        )
    return OrderSizing(
        buy_qty, format_decimal(buy_qty), reference_price, notional, max_notional
    )


def _decimal_fields(values: dict[str, Any]) -> dict[str, Any]:
    return {
        key: format_decimal(val) if isinstance(val, Decimal) else val
        for key, val in values.items()
    }


def _symbol_rules(
    client: BinanceDemoClient, symbol: str, *, market: str
) -> SymbolRules:
    if market == "futures":
        info, _ = client.public_request(
            "GET", client.futures_base_url, "/fapi/v1/exchangeInfo"
        )
    else:
        info, _ = client.public_request(
            "GET",
            client.spot_base_url,
            "/api/v3/exchangeInfo",
            {"symbol": symbol},
        )
    return parse_symbol_rules(info, symbol, market=market)


def _margin_unsupported(error: BinanceApiError) -> bool:
    if error.code in {-2014, -2015, -1022}:
        return False
    if error.status in {404, 405, 501}:
        return True
    if error.status != 400 or (error.code is not None and -1136 <= error.code <= -1100):
        return False
    message = error.msg.casefold()
    return (
        re.search(r"\b(?:endpoint|feature|margin)\b", message) is not None
        and re.search(r"\b(?:unsupported|not supported|not implemented)\b", message)
        is not None
        and re.search(
            r"\b(?:parameters?|auth\w*|permissions?|credentials?|"
            r"api[- ]?key|signature)\b",
            message,
        )
        is None
    )


def _spot_margin(client: BinanceDemoClient) -> dict[str, Any]:
    try:
        account, response = client.signed_request(
            "GET",
            client.spot_base_url,
            "/sapi/v1/margin/account",
        )
        if response.status != 200 or not isinstance(account, dict):
            raise BinanceApiError(
                response.status,
                None,
                "Expected a margin account object",
                "/sapi/v1/margin/account",
            )
    except BinanceApiError as error:
        unsupported = _margin_unsupported(error)
        return {
            "supported": False if unsupported else None,
            "status": "unsupported" if unsupported else "unknown",
            "http_status": error.status,
            "binance_code": error.code,
            "message": error.msg,
        }
    except BinanceTransportError as error:
        return {
            "supported": None,
            "status": "unknown",
            "http_status": None,
            "binance_code": None,
            "message": str(error),
        }
    return {
        "supported": True,
        "status": "supported",
        "http_status": response.status,
        "binance_code": None,
        "borrow_enabled": account.get("borrowEnabled"),
        "trade_enabled": account.get("tradeEnabled"),
    }


def run_readonly_probe(
    client: BinanceDemoClient, *, symbol: str = "BTCUSDT"
) -> dict[str, Any]:
    symbol = _normalize_symbol(symbol)
    futures, spot = client.futures_base_url, client.spot_base_url
    pair = {"symbol": symbol}
    recent = {**pair, "limit": "5"}
    futures_time, futures_response = client.public_request(
        "GET", futures, "/fapi/v1/time"
    )
    futures_rules = _symbol_rules(client, symbol, market="futures")
    premium, _ = client.public_request("GET", futures, "/fapi/v1/premiumIndex", pair)
    futures_price, _ = client.public_request(
        "GET", futures, "/fapi/v1/ticker/price", pair
    )
    position_mode, _ = client.signed_request(
        "GET", futures, "/fapi/v1/positionSide/dual"
    )
    futures_account, _ = client.signed_request("GET", futures, "/fapi/v2/account")
    positions, _ = client.signed_request("GET", futures, "/fapi/v2/positionRisk", pair)
    user_trades, _ = client.signed_request(
        "GET", futures, "/fapi/v1/userTrades", recent
    )
    commission, _ = client.signed_request(
        "GET",
        futures,
        "/fapi/v1/income",
        {**recent, "incomeType": "COMMISSION"},
    )
    funding, _ = client.signed_request(
        "GET",
        futures,
        "/fapi/v1/income",
        {**recent, "incomeType": "FUNDING_FEE"},
    )
    spot_time, spot_response = client.public_request("GET", spot, "/api/v3/time")
    spot_rules = _symbol_rules(client, symbol, market="spot")
    spot_price, _ = client.public_request("GET", spot, "/api/v3/ticker/price", pair)
    spot_account, _ = client.signed_request("GET", spot, "/api/v3/account")
    my_trades, _ = client.signed_request("GET", spot, "/api/v3/myTrades", recent)
    return redact_payload(
        {
            "ok": True,
            "probe_mode": "readonly",
            "symbol": symbol,
            "futures": {
                "time": futures_time,
                "time_elapsed_ms": futures_response.elapsed_ms,
                "exchange_info": _decimal_fields(asdict(futures_rules)),
                "premium_index": premium,
                "ticker_price": futures_price,
                "position_mode": position_mode,
                "account": futures_account,
                "positions": positions,
                "user_trades": user_trades,
                "commission_income": commission,
                "funding_fee_income": funding,
            },
            "spot": {
                "time": spot_time,
                "time_elapsed_ms": spot_response.elapsed_ms,
                "exchange_info": _decimal_fields(asdict(spot_rules)),
                "ticker_price": spot_price,
                "account": spot_account,
                "my_trades": my_trades,
                "margin": _spot_margin(client),
            },
        },
        client.secrets,
    )


_ROUNDTRIP_LEGS = ("futures-long", "futures-short", "spot-long")


def _market_endpoint(client: BinanceDemoClient, market: str) -> tuple[str, str]:
    if market == "futures":
        return client.futures_base_url, "/fapi/v1"
    return client.spot_base_url, "/api/v3"


def _market_sizing(
    client: BinanceDemoClient,
    symbol: str,
    market: str,
    max_notional: Decimal,
) -> tuple[SymbolRules, OrderSizing]:
    rules = _symbol_rules(client, symbol, market=market)
    base, prefix = _market_endpoint(client, market)
    price, _ = client.public_request(
        "GET", base, f"{prefix}/ticker/price", {"symbol": symbol}
    )
    if not isinstance(price, dict):
        raise OrderSizingError("Expected a ticker price object")
    return rules, compute_min_order_quantity(
        rules, _finite_decimal(price.get("price")), max_notional
    )


def _order_parameters(symbol: str, side: str, quantity: str) -> dict[str, str]:
    return {
        "symbol": symbol,
        "side": side,
        "type": "MARKET",
        "quantity": quantity,
        "newClientOrderId": make_client_order_id(uuid.uuid4().hex),
    }


def run_order_test_probe(
    client: BinanceDemoClient,
    *,
    symbol: str = "BTCUSDT",
    max_notional: Decimal = Decimal("150"),
) -> dict[str, Any]:
    symbol = _normalize_symbol(symbol)
    futures = _market_sizing(client, symbol, "futures", max_notional)[1]
    spot = _market_sizing(client, symbol, "spot", max_notional)[1]
    legs = []
    for leg, market, side, sizing in zip(
        _ROUNDTRIP_LEGS,
        ("futures", "futures", "spot"),
        ("BUY", "SELL", "BUY"),
        (futures, futures, spot),
        strict=True,
    ):
        base, prefix = _market_endpoint(client, market)
        params = _order_parameters(symbol, side, sizing.quantity_str)
        _, response = client.signed_request(
            "POST", base, f"{prefix}/order/test", params
        )
        legs.append(
            {
                "mode": leg,
                "side": side,
                "sizing": _decimal_fields(asdict(sizing)),
                "client_order_id": params["newClientOrderId"],
                "http_status": response.status,
            }
        )
    return redact_payload(
        {"ok": True, "probe_mode": "order-test", "symbol": symbol, "legs": legs},
        client.secrets,
    )


class ConfirmationRequiredError(BinanceProbeError):
    """The selected mode and confirmation flags do not permit a Demo round trip."""


class PreconditionError(BinanceProbeError):
    """The required account or position state could not be verified."""


def _normalize_symbol(symbol: str) -> str:
    normalized = symbol.strip().upper() if isinstance(symbol, str) else ""
    if not re.fullmatch(r"[A-Z0-9]{4,20}", normalized):
        raise PreconditionError("Symbol must contain 4 to 20 letters or digits")
    return normalized


def _require_confirmation(execute_roundtrip: bool, confirm_demo_order: bool) -> None:
    if execute_roundtrip is not True or confirm_demo_order is not True:
        raise ConfirmationRequiredError(
            "Round trips require both explicit confirmation flags"
        )


def _futures_position(client: BinanceDemoClient, symbol: str) -> Decimal:
    rows, _ = client.signed_request(
        "GET",
        client.futures_base_url,
        "/fapi/v2/positionRisk",
        {"symbol": symbol},
    )
    if (
        not isinstance(rows, list)
        or not rows
        or any(not isinstance(row, dict) or row.get("symbol") != symbol for row in rows)
    ):
        raise PreconditionError(
            "Could not verify futures position rows for the requested symbol"
        )
    try:
        amounts = [_finite_decimal(row["positionAmt"]) for row in rows]
    except (KeyError, TypeError, OrderSizingError):
        raise PreconditionError("Could not verify futures position amounts") from None
    # Opposite hedge positions must not cancel each other during the flatness check.
    nonzero = [amount for amount in amounts if amount != 0]
    if len(nonzero) > 1:
        raise PreconditionError(
            "Multiple nonzero futures positions exist for the symbol"
        )
    return nonzero[0] if nonzero else Decimal(0)


def _spot_account(client: BinanceDemoClient) -> dict[str, Any]:
    account, _ = client.signed_request("GET", client.spot_base_url, "/api/v3/account")
    if not isinstance(account, dict):
        raise PreconditionError("Could not verify the spot account")
    return account


def _spot_balance(account: dict[str, Any], base_asset: str) -> tuple[Decimal, Decimal]:
    try:
        balances = account["balances"]
        if not isinstance(balances, list):
            raise TypeError
        row = next(row for row in balances if row["asset"] == base_asset)
        free, locked = _finite_decimal(row["free"]), _finite_decimal(row["locked"])
        if min(free, locked) < 0:
            raise ValueError
    except (KeyError, StopIteration, TypeError, ValueError, OrderSizingError):
        raise PreconditionError(
            "Could not verify the spot base asset balance"
        ) from None
    return free, locked


def _require_flat(
    client: BinanceDemoClient,
    rules: SymbolRules,
) -> tuple[dict[str, Any], Decimal] | None:
    base, prefix = _market_endpoint(client, rules.market)
    if rules.market == "futures" and _futures_position(client, rules.symbol) != 0:
        raise PreconditionError("The futures position must be flat before entry")
    orders, _ = client.signed_request(
        "GET",
        base,
        f"{prefix}/openOrders",
        {"symbol": rules.symbol},
    )
    if not isinstance(orders, list) or orders:
        raise PreconditionError(
            "The symbol must have a verified empty open-orders list before entry"
        )
    if rules.market == "futures":
        return None
    account = _spot_account(client)
    free, locked = _spot_balance(account, rules.base_asset)
    if locked > 0 or free >= rules.step_size:
        raise PreconditionError("The spot base balance must be flat before entry")
    return account, free


def _spot_buy_fee_rate(account: dict[str, Any]) -> Decimal:
    if "commissionRates" in account:
        rates = account["commissionRates"]
        if not isinstance(rates, dict) or "taker" not in rates:
            raise OrderSizingError(
                "Spot commissionRates requires a verifiable taker rate"
            )
        taker = _finite_decimal(rates["taker"])
        buyer = _finite_decimal(rates.get("buyer", 0))
        if not (0 <= taker < 1 and 0 <= buyer < 1):
            raise OrderSizingError("Spot taker and buyer fee rates must be in [0, 1)")
        rate = taker + buyer
    elif "takerCommission" in account:
        taker_bps = account["takerCommission"]
        buyer_bps = account.get("buyerCommission", 0)
        if any(type(value) is not int or value < 0 for value in (taker_bps, buyer_bps)):
            raise OrderSizingError(
                "Spot commission basis points must be non-negative integers"
            )
        rate = Decimal(taker_bps + buyer_bps) / Decimal("10000")
    else:
        raise OrderSizingError(
            "Spot account response lacks verifiable commission rates "
            "for exit-safe sizing"
        )
    if rate >= 1:
        raise OrderSizingError(
            "Combined spot taker and buyer fee rate must be less than 1"
        )
    return rate


@dataclass(frozen=True)
class _Polling:
    attempts: int
    interval_s: float


@dataclass(frozen=True)
class _Order:
    client_order_id: str
    order_id: int
    status: str
    executed_qty: Decimal
    fills: list[dict[str, Any]]

    def evidence(self) -> dict[str, Any]:
        return {
            "client_order_id": self.client_order_id,
            "order_id": self.order_id,
            "status": self.status,
            "executed_qty": format_decimal(self.executed_qty),
        }


_UNKNOWN_EXECUTION_CODES = frozenset({-1006, -1007})


_TERMINAL_ORDER_STATUSES = {
    "FILLED",
    "CANCELED",
    "REJECTED",
    "EXPIRED",
    "EXPIRED_IN_MATCH",
}


def _ensure_futures_setup(client: BinanceDemoClient, symbol: str) -> None:
    base = client.futures_base_url
    mode_path = "/fapi/v1/positionSide/dual"
    mode, _ = client.signed_request("GET", base, mode_path)
    if isinstance(mode, dict) and mode.get("dualSidePosition") is True:
        client.signed_request("POST", base, mode_path, {"dualSidePosition": "false"})
        mode, _ = client.signed_request("GET", base, mode_path)
    if not isinstance(mode, dict) or mode.get("dualSidePosition") is not False:
        raise PreconditionError("Could not verify futures One-Way mode")
    leverage, _ = client.signed_request(
        "POST",
        base,
        "/fapi/v1/leverage",
        {"symbol": symbol, "leverage": "1"},
    )
    value = leverage.get("leverage") if isinstance(leverage, dict) else None
    if type(value) is not int or value != 1:
        raise PreconditionError("Could not verify 1x futures leverage")


class _OrderLookup:
    def __init__(self, params: dict[str, str]):
        self.symbol = params["symbol"]
        self.client_id = params["newClientOrderId"]
        self.evidence: dict[str, Any] = {"client_order_id": self.client_id}
        self.fills: list[dict[str, Any]] = []

    def observe(self, response: Any, *, reconciled: bool = False) -> _Order | None:
        known_id = self.evidence.get("order_id")
        if not isinstance(response, dict) or (
            response.get("clientOrderId", self.client_id) != self.client_id
            or response.get("symbol", self.symbol) != self.symbol
            or (known_id is not None and response.get("orderId") != known_id)
            or (reconciled and known_id is None and "clientOrderId" not in response)
        ):
            raise BinanceTransportError(
                f"Unverified order identity for {self.client_id}"
            )
        order_id = response.get("orderId")
        if type(order_id) is int and order_id > 0:
            self.evidence["order_id"] = order_id
        if isinstance(response.get("fills"), list) and response["fills"]:
            self.fills = response["fills"]
        status = response.get("status")
        if not isinstance(status, str) or status not in _TERMINAL_ORDER_STATUSES:
            return None
        try:
            qty = _finite_decimal(response.get("executedQty"))
        except OrderSizingError:
            raise BinanceTransportError(
                f"Unverified executed quantity for {self.client_id}"
            ) from None
        if type(order_id) is not int or order_id <= 0 or qty < 0:
            raise BinanceTransportError(
                f"Unverified terminal order details for {self.client_id}"
            )
        return _Order(self.client_id, order_id, status, qty, self.fills)


def _poll_order(
    client: BinanceDemoClient,
    base: str,
    path: str,
    lookup: _OrderLookup,
    polling: _Polling,
    *,
    reconcile: bool = False,
) -> _Order:
    query = {"symbol": lookup.symbol, "origClientOrderId": lookup.client_id}
    for _ in range(polling.attempts):
        client.sleep(polling.interval_s)
        try:
            response, _ = client.signed_request("GET", base, path, query)
        except (BinanceTransportError, BinanceApiError):
            if not reconcile:
                raise
            continue
        order = lookup.observe(response, reconciled=reconcile)
        if order is not None:
            return order
    raise BinanceTransportError(
        f"Order {lookup.client_id} did not reach a verified terminal status"
    )


def _execute_order(
    client: BinanceDemoClient,
    base: str,
    path: str,
    params: dict[str, str],
    polling: _Polling,
) -> _Order:
    lookup = _OrderLookup(params)
    response, _ = client.signed_request("POST", base, path, params)
    return lookup.observe(response) or _poll_order(client, base, path, lookup, polling)


def _order_trades(
    client: BinanceDemoClient,
    rules: SymbolRules,
    *order_ids: int,
) -> list[dict[str, Any]]:
    base, prefix = _market_endpoint(client, rules.market)
    endpoint = f"{prefix}/" + (
        "userTrades" if rules.market == "futures" else "myTrades"
    )
    pair = {"symbol": rules.symbol}
    if rules.market == "spot" and len(order_ids) == 1:
        pair["orderId"] = str(order_ids[0])
    rows, _ = client.signed_request("GET", base, endpoint, pair)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise BinanceTransportError(
            "Trade response did not contain verified trade rows"
        )
    return [row for row in rows if row.get("orderId") in order_ids]


def _trades_cover_orders(
    trades: list[dict[str, Any]],
    entry: _Order,
    close: _Order,
) -> bool:
    totals = {entry.order_id: Decimal(0), close.order_id: Decimal(0)}
    if len(totals) != 2:
        return False
    seen_trade_ids = set()
    try:
        for trade in trades:
            order_id, trade_id = trade["orderId"], trade["id"]
            asset = trade["commissionAsset"]
            if (
                type(order_id) is not int
                or order_id not in totals
                or type(trade_id) is not int
                or trade_id < 0
                or trade_id in seen_trade_ids
                or not isinstance(asset, str)
                or not asset.strip()
            ):
                return False
            qty = _finite_decimal(trade["qty"])
            if qty <= 0 or _finite_decimal(trade["price"]) <= 0:
                return False
            _finite_decimal(trade["commission"])
            seen_trade_ids.add(trade_id)
            totals[order_id] += qty
    except (KeyError, OrderSizingError):
        return False
    return (
        totals[entry.order_id] == entry.executed_qty
        and totals[close.order_id] == close.executed_qty
        and close.executed_qty > 0
    )


def _spot_sell_quantity(
    client: BinanceDemoClient, rules: SymbolRules, entry: _Order
) -> Decimal:
    try:
        fills = entry.fills
        if sum(_finite_decimal(fill["qty"]) for fill in fills) != entry.executed_qty:
            fills = _order_trades(client, rules, entry.order_id)
            if (
                sum(_finite_decimal(fill["qty"]) for fill in fills)
                != entry.executed_qty
            ):
                raise BinanceTransportError(
                    "Spot fills do not cover the executed buy quantity"
                )
        fees = sum(
            _finite_decimal(fill["commission"])
            for fill in fills
            if fill["commissionAsset"] == rules.base_asset
        )
    except (KeyError, TypeError, OrderSizingError):
        raise BinanceTransportError(
            "Could not verify spot base-asset commissions"
        ) from None
    free, _ = _spot_balance(_spot_account(client), rules.base_asset)
    net = min(entry.executed_qty - fees, free)
    return (net / rules.step_size).to_integral_value(
        rounding=ROUND_FLOOR
    ) * rules.step_size


def _close_roundtrip(
    client: BinanceDemoClient,
    rules: SymbolRules,
    side: str,
    entry: _Order,
    polling: _Polling,
    leg: dict[str, Any],
) -> _Order:
    futures = rules.market == "futures"
    quantity = (
        entry.executed_qty if futures else _spot_sell_quantity(client, rules, entry)
    )
    if quantity <= 0:
        raise BinanceTransportError("No sellable base quantity after spot commissions")
    params = _order_parameters(rules.symbol, side, format_decimal(quantity))
    params["newOrderRespType"] = "RESULT" if futures else "FULL"
    if futures:
        params["reduceOnly"] = "true"
    base, prefix = _market_endpoint(client, rules.market)
    leg["close"] = {"client_order_id": params["newClientOrderId"]}
    close = _execute_order(client, base, f"{prefix}/order", params, polling)
    leg["close"] = close.evidence()
    if close.status != "FILLED":
        raise BinanceTransportError(f"Closing order ended with status {close.status}")

    if futures:
        position = _futures_position(client, rules.symbol)
        leg["remaining_position_amt"] = format_decimal(position)
        if position != 0:
            raise BinanceTransportError(
                "Futures position is still open after closing order"
            )
    else:
        free, locked = _spot_balance(_spot_account(client), rules.base_asset)
        leg.update(
            remaining_base_free=format_decimal(free),
            remaining_base_locked=format_decimal(locked),
        )
        if locked != 0 or free >= rules.step_size:
            raise BinanceTransportError(
                "Spot base balance is still open after closing order"
            )
        leg["residual_dust"] = format_decimal(free)
    leg.update(status="CLOSED_FLAT", position_flat=True)
    return close


def _refresh_remaining(
    client: BinanceDemoClient,
    rules: SymbolRules,
    leg: dict[str, Any],
) -> bool | None:
    """Record fresh remaining amounts and return whether exposure was observed."""
    if rules.market == "futures":
        leg["remaining_position_amt"] = None
        try:
            position = _futures_position(client, rules.symbol)
        except BinanceProbeError:
            return None
        leg["remaining_position_amt"] = format_decimal(position)
        return position != 0

    leg.update(remaining_base_free=None, remaining_base_locked=None)
    try:
        free, locked = _spot_balance(_spot_account(client), rules.base_asset)
    except BinanceProbeError:
        return None
    leg.update(
        remaining_base_free=format_decimal(free),
        remaining_base_locked=format_decimal(locked),
    )
    return free != 0 or locked != 0


def _record_unknown_entry(
    client: BinanceDemoClient,
    rules: SymbolRules,
    leg: dict[str, Any],
    error: BinanceProbeError,
) -> None:
    warning = f"Entry exposure remains unverified: {error}"
    leg.update(status="ENTRY_UNKNOWN_EXPOSURE", exposure_warning=warning)
    if _refresh_remaining(client, rules, leg) is not False:
        leg["close_warning"] = warning


def _enter_roundtrip(
    client: BinanceDemoClient,
    rules: SymbolRules,
    params: dict[str, str],
    polling: _Polling,
    leg: dict[str, Any],
) -> _Order | None:
    base, prefix = _market_endpoint(client, rules.market)
    path = f"{prefix}/order"
    lookup = _OrderLookup(params)
    leg["entry"] = lookup.evidence
    try:
        try:
            response, _ = client.signed_request("POST", base, path, params)
        except BinanceApiError as error:
            if (
                400 <= error.status < 500
                and error.status not in {408, 429}
                and error.code not in _UNKNOWN_EXECUTION_CODES
            ):
                leg.update(status="ENTRY_REJECTED", error=str(error))
                return None
            raise
        entry = lookup.observe(response) or _poll_order(
            client, base, path, lookup, polling
        )
    except ProbeSecurityError as error:
        _record_unknown_entry(client, rules, leg, error)
        return None
    except (BinanceApiError, BinanceTransportError):
        try:
            entry = _poll_order(client, base, path, lookup, polling, reconcile=True)
        except BinanceProbeError as error:
            _record_unknown_entry(client, rules, leg, error)
            return None

    leg["entry"] = entry.evidence()
    if entry.executed_qty == 0:
        _refresh_remaining(client, rules, leg)
        leg["status"] = "ENTRY_NOT_FILLED"
        return None
    return entry


def _roundtrip_leg(
    client: BinanceDemoClient,
    rules: SymbolRules,
    sizing: OrderSizing,
    mode: str,
    polling: _Polling,
) -> dict[str, Any]:
    futures = rules.market == "futures"
    entry_side, close_side = (
        ("SELL", "BUY") if mode == "futures-short" else ("BUY", "SELL")
    )
    params = _order_parameters(rules.symbol, entry_side, sizing.quantity_str)
    params["newOrderRespType"] = "RESULT" if futures else "FULL"
    base, prefix = _market_endpoint(client, rules.market)
    leg = {"mode": mode, "sizing": _decimal_fields(asdict(sizing))}
    entry = _enter_roundtrip(client, rules, params, polling, leg)
    if entry is None:
        return leg
    try:
        close = _close_roundtrip(client, rules, close_side, entry, polling, leg)
    except BinanceProbeError as error:
        leg.update(status="CLOSE_FAILED_POSITION_OPEN", close_warning=str(error))
        if not {"remaining_position_amt", "remaining_base_free"} & leg.keys():
            _refresh_remaining(client, rules, leg)
        return leg

    try:
        leg["trades"] = _order_trades(client, rules, entry.order_id, close.order_id)
        complete = _trades_cover_orders(leg["trades"], entry, close)
        warning = "Trade evidence does not cover both executed order quantities"
    except (BinanceApiError, BinanceTransportError) as error:
        complete = False
        warning = str(error)
    leg["trade_evidence_complete"] = complete
    if not complete:
        leg.update(status="CLOSED_FLAT_EVIDENCE_INCOMPLETE", evidence_warning=warning)
        return leg
    if futures:
        try:
            for kind, key in (
                ("COMMISSION", "commission_income"),
                ("FUNDING_FEE", "funding_fee_income"),
            ):
                leg[key], _ = client.signed_request(
                    "GET",
                    base,
                    "/fapi/v1/income",
                    {"symbol": rules.symbol, "incomeType": kind},
                )
        except (BinanceApiError, BinanceTransportError) as error:
            leg.update(
                income_evidence_complete=False,
                status="CLOSED_FLAT_EVIDENCE_INCOMPLETE",
                evidence_warning=str(error),
            )
            return leg
        leg["income_evidence_complete"] = True
    return leg


def run_roundtrip_probe(
    client: BinanceDemoClient,
    *,
    symbol: str = "BTCUSDT",
    mode: str = "all",
    max_notional: Decimal = Decimal("150"),
    execute_roundtrip: bool = False,
    confirm_demo_order: bool = False,
    max_poll_attempts: int = 10,
    poll_interval_s: float = 0.5,
) -> dict[str, Any]:
    _require_confirmation(execute_roundtrip, confirm_demo_order)
    symbol = _normalize_symbol(symbol)
    if mode not in (*_ROUNDTRIP_LEGS, "all"):
        raise PreconditionError("Unknown Demo round-trip mode")
    if (
        max_poll_attempts < 1
        or not math.isfinite(poll_interval_s)
        or poll_interval_s < 0
    ):
        raise PreconditionError(
            "Polling requires at least one attempt and a finite interval"
        )
    legs = []
    polling = _Polling(max_poll_attempts, poll_interval_s)
    for leg_mode in _ROUNDTRIP_LEGS if mode == "all" else (mode,):
        market = leg_mode.split("-")[0]
        try:
            rules, sizing = _market_sizing(client, symbol, market, max_notional)
            spot_state = _require_flat(client, rules)
            if spot_state is None:
                _ensure_futures_setup(client, symbol)
            else:
                spot_account, initial_free = spot_state
                fee_rate = _spot_buy_fee_rate(spot_account)
                sizing = compute_spot_roundtrip_quantity(
                    rules,
                    sizing.reference_price,
                    max_notional,
                    fee_rate=fee_rate,
                )
                step = Fraction(rules.step_size)
                net_bought = Fraction(sizing.quantity) * (1 - Fraction(fee_rate))
                sellable = math.floor(net_bought / step) * step
                if Fraction(initial_free) + net_bought - sellable >= step:
                    raise PreconditionError(
                        "Existing spot dust plus projected round-trip remainder "
                        "reaches step_size; clear dust before running again"
                    )
        except (
            PreconditionError,
            OrderSizingError,
            BinanceApiError,
            BinanceTransportError,
        ) as error:
            if not legs:
                raise
            legs.append(
                {
                    "mode": leg_mode,
                    "status": "FAILED_BEFORE_ENTRY",
                    "error": type(error).__name__,
                    "message": str(error),
                }
            )
            break
        leg = _roundtrip_leg(client, rules, sizing, leg_mode, polling)
        legs.append(leg)
        if leg["status"] != "CLOSED_FLAT":
            break
    return redact_payload(
        {
            "ok": legs[-1]["status"] == "CLOSED_FLAT",
            "probe_mode": "roundtrip",
            "symbol": symbol,
            "legs": legs,
        },
        client.secrets,
    )


class _CliError(BinanceProbeError):
    """Invalid CLI arguments."""


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise _CliError(
            "Invalid arguments. Use --help for the supported modes and options."
        )


def build_parser() -> argparse.ArgumentParser:
    parser = _JsonArgumentParser(
        description=__doc__, allow_abbrev=False, add_help=False
    )
    parser.add_argument(
        "-h", "--help", action="store_true", help="Show supported modes and options"
    )
    parser.add_argument(
        "probe_mode",
        nargs="?",
        choices=("readonly", "order-test", "roundtrip"),
        default="readonly",
    )
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--credentials", type=Path)
    parser.add_argument("--credentials-from-env", action="store_true")
    parser.add_argument("--proxy")
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--max-notional", default="150", help="Order cap in USDT")
    parser.add_argument(
        "--mode",
        choices=("futures-long", "futures-short", "spot-long", "all"),
        default="all",
    )
    parser.add_argument("--execute-roundtrip", action="store_true")
    parser.add_argument("--confirm-demo-order", action="store_true")
    parser.add_argument("--output", type=Path)
    return parser


def _run_cli(args: argparse.Namespace, client: BinanceDemoClient) -> dict[str, Any]:
    if args.probe_mode == "readonly":
        return run_readonly_probe(client, symbol=args.symbol)
    cap = _finite_decimal(args.max_notional)
    if args.probe_mode == "order-test":
        return run_order_test_probe(client, symbol=args.symbol, max_notional=cap)
    return run_roundtrip_probe(
        client,
        symbol=args.symbol,
        mode=args.mode,
        max_notional=cap,
        execute_roundtrip=args.execute_roundtrip,
        confirm_demo_order=args.confirm_demo_order,
    )


def main(argv=None, *, transport=None, clock_ms=None, sleep=None, env=None) -> int:
    secrets = ()
    args = argparse.Namespace(output=None)
    parser = build_parser()
    try:
        parser.parse_args(argv, namespace=args)
        if args.help:
            result = {"ok": True, "help": parser.format_help()}
        else:
            if args.probe_mode == "roundtrip":
                _require_confirmation(args.execute_roundtrip, args.confirm_demo_order)
            elif args.execute_roundtrip or args.confirm_demo_order:
                raise ConfirmationRequiredError(
                    "The confirmation flags are only valid for roundtrip",
                )
            try:
                args.symbol = _normalize_symbol(args.symbol)
            except PreconditionError as error:
                raise _CliError(str(error)) from None
            if not math.isfinite(args.timeout) or args.timeout <= 0:
                raise _CliError("--timeout must be positive and finite")
            proxy_url = None if args.proxy is None else validate_proxy_url(args.proxy)
            credentials = load_credentials(
                args.credentials,
                use_env=args.credentials_from_env,
                env=env,
            )
            secrets = (credentials.api_key, credentials.api_secret)
            if transport is None:
                transport = UrllibTransport(
                    timeout=args.timeout, proxy_url=proxy_url, env=env
                )
            client = BinanceDemoClient(
                credentials,
                transport=transport,
                clock_ms=clock_ms,
                sleep=sleep,
            )
            result = _run_cli(args, client)
        exit_code = 0 if result["ok"] else 1
    except BinanceProbeError as error:
        result = {"ok": False, "error": type(error).__name__, "message": str(error)}
        if isinstance(error, BinanceApiError):
            result.update(
                http_status=error.status,
                binance_code=error.code,
                endpoint=error.endpoint,
            )
        exit_code = (
            1 if isinstance(error, (BinanceApiError, BinanceTransportError)) else 2
        )

    result = redact_payload(result, secrets)
    serialized = json.dumps(result, indent=2) + "\n"
    if args.output is not None:
        try:
            args.output.write_text(serialized, encoding="utf-8")
        except (OSError, ValueError):
            result.update(ok=False, output_error="Could not write --output")
            serialized = json.dumps(result, indent=2) + "\n"
            exit_code = exit_code or 2
    print(serialized, end="")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
