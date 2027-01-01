"""Paper broker for Binance Demo USDT-margined perpetual futures."""

import hashlib
import http.client
import math
import os
import re
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from trend_v3.binance_demo_probe import (
    DEFAULT_CREDENTIALS_PATH,
    BinanceApiError,
    BinanceDemoClient,
    BinanceProbeError,
    BinanceTransportError,
    DemoCredentials,
    HttpResponse,
    OrderSizingError,
    ProbeSecurityError,
    format_decimal,
    load_credentials,
    parse_symbol_rules,
    validate_client_order_id,
    validate_demo_url,
    validate_proxy_url,
)
from trend_v3.binance_demo_probe import (
    FUTURES_DEMO_BASE_URL as FUTURES_DEMO_BASE_URL,
)
from trend_v3.paper_broker import BrokerRoute
from trend_v3.paper_evidence import (
    decimal,
    format_quantity,
    is_integer_step,
    quantity_decimal,
    step_size_for,
)
from trend_v3.paper_futu import (
    SIMULATE,
    BrokerUnavailable,
    MissedOpening,
    OrderPreflightRejected,
    integer,
    order_id,
)
from trend_v3.paper_risk import (
    decimal_difference,
    decimal_product,
    is_step_multiple,
    step_count,
)

FUTURES_DEMO_HOST = "demo-fapi.binance.com"
DEFAULT_ACCOUNT_ALIAS = "paper-binance-usdm"
BINANCE_PAIRS = frozenset({("CRYPTO", "crypto"), ("CC", "crypto")})
BINANCE_CATEGORIES = frozenset({"futures"})
BINANCE_MARKETS = ("CRYPTO", "CC")
BINANCE_PRODUCTS = ("crypto",)


_ORDER_NOT_FOUND = object()
_PAIR = re.compile(r"([A-Z0-9]{1,16})[-/](?:USD|USDT)")
_USDT_SYMBOL = re.compile(r"[A-Z0-9]{1,16}USDT")


def normalize_binance_symbol(raw_code: str) -> str:
    if not _valid_atom(raw_code):
        raise ValueError("Invalid Binance Demo symbol")
    if "." in raw_code:
        market, _, raw_code = raw_code.partition(".")
        if market not in BINANCE_MARKETS:
            raise ValueError("Invalid Binance Demo market prefix")
    if pair := _PAIR.fullmatch(raw_code):
        return f"{pair[1]}USDT"
    if not _USDT_SYMBOL.fullmatch(raw_code):
        raise ValueError("Expected a USDT Binance Demo symbol")
    return raw_code


def canonical_crypto_code(symbol: str) -> str:
    return f"CC.{normalize_binance_symbol(symbol)}"


def binance_route(broker, name: str = "binance") -> BrokerRoute:
    return BrokerRoute(name, broker, pairs=BINANCE_PAIRS, categories=BINANCE_CATEGORIES)


def validate_futures_demo_url(url: str) -> str:
    if (
        not isinstance(url, str)
        or "\x7f" in url
        or urlsplit(validate_demo_url(url)).netloc.lower()
        not in {FUTURES_DEMO_HOST, f"{FUTURES_DEMO_HOST}:443"}
    ):
        raise ProbeSecurityError("Only HTTPS Binance Demo Futures URLs are allowed")
    return url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProbeSecurityError("Binance Demo redirects are forbidden")


class _FuturesDemoTransport:
    def __init__(self, *, timeout, proxy_url, transport):
        self.timeout = timeout
        self.delegate = transport
        self.opener = None
        if transport is None:
            proxies = {"https": proxy_url} if proxy_url else {}
            self.opener = urllib.request.build_opener(
                urllib.request.ProxyHandler(proxies),
                urllib.request.HTTPSHandler(context=ssl.create_default_context()),
                _NoRedirect(),
            )

    def request(self, method, url, *, headers=None, body=None):
        validate_futures_demo_url(url)
        try:
            if self.delegate is not None:
                return self.delegate.request(method, url, headers=headers, body=body)
            return self._open(method, url, headers=headers, body=body)
        except ProbeSecurityError:
            failure = ProbeSecurityError(
                "Binance Demo redirect or unsafe request blocked"
            )
        except BinanceProbeError:
            failure = BinanceTransportError("Binance Demo HTTPS request failed")
        except Exception as error:
            reason = error.reason if isinstance(error, urllib.error.URLError) else error
            if isinstance(reason, TimeoutError):
                failure = TimeoutError("Binance Demo HTTPS request timed out")
            elif isinstance(reason, ConnectionError):
                failure = ConnectionError("Binance Demo HTTPS connection failed")
            else:
                failure = BinanceTransportError("Binance Demo HTTPS request failed")
        # Raising outside the handler keeps signed request details out of __context__.
        raise failure from None

    def close(self):
        # Injected transports belong to the caller and can be shared by readers.
        close = getattr(self.opener, "close", None)
        if close is not None:
            close()

    def _open(self, method, url, *, headers, body):
        started = time.monotonic()
        request = urllib.request.Request(
            url, data=body, headers=headers or {}, method=method
        )
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            return HttpResponse(
                response.code,
                response.read(),
                dict(response.headers),
                (time.monotonic() - started) * 1000,
            )


def _valid_atom(value):
    return (
        isinstance(value, str)
        and bool(value)
        and not any(
            char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value
        )
    )


def _configured_credentials(options, credentials, env):
    path = options.get("credentials_path")
    use_env = options.get("use_env", False)
    inline = "api_key" in options or "api_secret" in options
    if (
        type(use_env) is not bool
        or (path is not None and not isinstance(path, (str, Path)))
        or sum((path is not None, use_env, inline, credentials is not None)) != 1
    ):
        raise ValueError("Select one explicit Binance Demo credentials source")
    if inline:
        credentials = DemoCredentials(options.get("api_key"), options.get("api_secret"))
    elif credentials is None:
        credentials = load_credentials(path, env=env, use_env=use_env)
    if (
        not isinstance(credentials, DemoCredentials)
        or credentials.environment != SIMULATE
        or not _valid_atom(credentials.api_key)
        or not _valid_atom(credentials.api_secret)
    ):
        raise ValueError("Invalid Binance Demo simulation credentials")
    return credentials


def _symbol_row(exchange_info, symbol):
    rows = exchange_info.get("symbols") if isinstance(exchange_info, dict) else None
    matches = [row for row in _rows(rows) if row.get("symbol") == symbol]
    if len(matches) > 1:
        raise BrokerUnavailable("Binance Demo symbol is ambiguous")
    return matches[0] if matches else None


def _trading_perpetual(row):
    return row is not None and (
        row.get("status"),
        row.get("contractType"),
        row.get("marginAsset"),
        row.get("quoteAsset"),
    ) == ("TRADING", "PERPETUAL", "USDT", "USDT")


def _parse_rules(exchange_info, symbol, *, approved_order=False):
    row = _symbol_row(exchange_info, symbol)
    if row is None or (
        row.get("contractType"),
        row.get("marginAsset"),
        row.get("quoteAsset"),
    ) != (
        "PERPETUAL",
        "USDT",
        "USDT",
    ):
        raise BrokerUnavailable("Binance Demo symbol is not a USDT perpetual")
    if not approved_order and row.get("status") != "TRADING":
        raise OrderPreflightRejected(
            "Binance Demo symbol is not trading", reason="market_not_open"
        )
    filters = _rows(row.get("filters"))
    notional_types = {"MIN_NOTIONAL", "NOTIONAL"}
    if approved_order:
        # Binance applies the notional filters when it receives the frozen order.
        quantity_rules = [
            item for item in filters if item.get("filterType") not in notional_types
        ]
        exchange_info = {"symbols": [row | {"filters": quantity_rules}]}
    else:
        # The probe parser floors missing minimums to zero.
        for item in filters:
            kind = item.get("filterType")
            if kind in notional_types:
                minimum = item.get("minNotional", 0)
                if kind == "MIN_NOTIONAL":
                    minimum = item.get("notional", minimum)
                amount = decimal(minimum)
                if amount is None or amount < 0:
                    raise BrokerUnavailable(
                        "Binance Demo minimum notional is unverified",
                    )
    try:
        rules = parse_symbol_rules(exchange_info, symbol, market="futures")
    except (OrderSizingError, OverflowError):
        raise BrokerUnavailable("Binance Demo symbol rules are unverified") from None
    if (
        not _valid_atom(rules.base_asset)
        or min(rules.step_size, rules.min_qty, rules.tick_size) <= 0
        or min(rules.min_notional, rules.max_qty) < 0
    ):
        raise BrokerUnavailable("Binance Demo symbol rules are unverified")
    return rules


def _quote_price(payload, symbol, field):
    if isinstance(payload, dict) and payload.get("symbol") == symbol:
        price = decimal(payload.get(field))
        if price is not None and price > 0:
            return price
    raise BrokerUnavailable("Binance Demo quote price is unverified")


def _rows(value):
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise BrokerUnavailable("Binance Demo response rows are unverified")
    return value


def _exposure_symbol(symbol):
    if isinstance(symbol, str) and (
        match := re.fullmatch(r"[A-Z0-9]{1,16}(USDT|USDC|FDUSD|BUSD)", symbol)
    ):
        return f"CC.{symbol}", match[1]
    raise BrokerUnavailable("Binance Demo exposure currency is unverified")


def _binance_order_id(value):
    found = order_id(value)
    if found is not None and re.fullmatch(r"[0-9]*[1-9][0-9]*", found):
        return found
    return None


def _open_order(row):
    code, currency = _exposure_symbol(row.get("symbol"))
    total = decimal(row.get("origQty"))
    filled = decimal(row.get("executedQty"))
    outstanding = (
        decimal_difference(total, filled)
        if total is not None and filled is not None and filled >= 0
        else None
    )
    found = _binance_order_id(row.get("orderId"))
    price = decimal(row.get("price"))
    status = row.get("status")
    side = row.get("side")
    working = (
        found is not None
        and outstanding is not None
        and outstanding > 0
        and (
            status == "NEW"
            and filled == 0
            or status == "PARTIALLY_FILLED"
            and filled > 0
        )
    )
    return {
        "code": code,
        "currency": currency,
        "quantity": outstanding,
        "side": side if side in ("BUY", "SELL") else None,
        "notional": decimal_product(price, outstanding)
        if price is not None
        and price > 0
        and outstanding is not None
        and outstanding > 0
        else None,
        "id": found,
        "token": row.get("clientOrderId"),
        "state": "active" if working else "unknown",
    }


def _order_size_allowed(quantity, rules):
    return (
        quantity is not None
        and quantity >= rules.min_qty
        and (rules.max_qty <= 0 or quantity <= rules.max_qty)
        and is_step_multiple(quantity, rules.step_size)
    )


def _order_state(status, filled, quantity):
    if filled is None or not 0 <= filled <= quantity:
        return None
    if status == "FILLED" and filled == quantity:
        return "filled"
    if status == "NEW" and filled == 0:
        return "active"
    if status == "PARTIALLY_FILLED" and 0 < filled < quantity:
        return "active"
    if status == "REJECTED" and filled == 0:
        return "rejected"
    if status in ("CANCELED", "EXPIRED", "EXPIRED_IN_MATCH") and filled < quantity:
        return "cancelled"
    return None


@dataclass(frozen=True)
class _OrderIntent:
    symbol: str
    token: str
    quantity: Decimal
    side: str
    reduce_only: bool
    integer_only: bool

    def receipt(self, row):
        if not isinstance(row, dict):
            return None
        found = _binance_order_id(row.get("orderId"))
        if (
            found is None
            or row.get("clientOrderId") != self.token
            or row.get("symbol") != self.symbol
            or row.get("side") != self.side
            or row.get("type") != "MARKET"
            or row.get("reduceOnly", False) is not self.reduce_only
            or row.get("positionSide") != "BOTH"
            or quantity_decimal(row.get("origQty")) != self.quantity
        ):
            return None
        filled = quantity_decimal(row.get("executedQty"))
        state = _order_state(row.get("status"), filled, self.quantity)
        if state is None or (
            self.integer_only and filled != filled.to_integral_value()
        ):
            return None
        cumulative = decimal(row.get("cumQuote", 0))
        average = decimal(row.get("avgPrice", 0))
        if (
            cumulative is None
            or cumulative < 0
            or average is None
            or average < 0
            or (not filled and (cumulative or average))
        ):
            return None
        notional = cumulative or (
            decimal_product(average, filled) if filled and average else None
        )
        return {
            "id": found,
            "state": state,
            "filled": int(filled) if self.integer_only else filled,
            "filled_notional": notional,
        }


class BinanceDemoBroker:
    environment = SIMULATE

    def __init__(
        self,
        config=None,
        *,
        credentials=None,
        transport=None,
        clock=None,
        clock_ms=None,
        env=None,
    ):
        if isinstance(config, (Path, str)):
            config = {"environment": SIMULATE, "credentials_path": config}
        if config is None:
            config = {"environment": SIMULATE}
        if not isinstance(config, Mapping) or config.get("environment") != SIMULATE:
            raise ValueError("Binance Demo requires explicit SIMULATE configuration")

        env = os.environ if env is None else env
        self.base_url = config.get("base_url", FUTURES_DEMO_BASE_URL)
        self.account_alias = config.get("account_alias", DEFAULT_ACCOUNT_ALIAS)
        self._recv_window = config.get("recv_window", 5000)
        self._proxy_url = config.get("proxy_url")
        if self._proxy_url is None:
            self._proxy_url = env.get("https_proxy", env.get("HTTPS_PROXY"))
        try:
            if isinstance(config.get("timeout"), bool):
                raise ValueError
            self._timeout = float(config.get("timeout", 15.0))
            base = urlsplit(validate_futures_demo_url(self.base_url))
            if base.path not in {"", "/"} or "?" in self.base_url:
                raise ValueError
            if self._proxy_url is not None:
                validate_proxy_url(self._proxy_url)
            self.credentials = _configured_credentials(config, credentials, env)
        except (BinanceProbeError, TypeError, ValueError, OverflowError):
            raise ValueError("Invalid Binance Demo broker configuration") from None
        if (
            not math.isfinite(self._timeout)
            or self._timeout <= 0
            or type(self._recv_window) is not int
            or not 1 <= self._recv_window <= 60000
            or not _valid_atom(self.account_alias)
        ):
            raise ValueError("Invalid Binance Demo timeout, receive window, or alias")

        self._closed = False
        self.clock = clock
        self._active_deadline = ContextVar("binance_request_deadline", default=None)
        self._transport = _FuturesDemoTransport(
            timeout=self._timeout, proxy_url=self._proxy_url, transport=transport
        )
        self._client = BinanceDemoClient(
            self.credentials,
            futures_base_url=self.base_url,
            transport=self._transport,
            clock_ms=clock_ms,
            recv_window=self._recv_window,
        )

    def __repr__(self):
        return "BinanceDemoBroker(environment='SIMULATE')"

    __str__ = __repr__

    @classmethod
    def from_credentials_file(
        cls,
        path=DEFAULT_CREDENTIALS_PATH,
        *,
        proxy_url=None,
        timeout=15.0,
        account_alias=DEFAULT_ACCOUNT_ALIAS,
        recv_window=5000,
        base_url=FUTURES_DEMO_BASE_URL,
        env=None,
        transport=None,
        clock=None,
        clock_ms=None,
    ):
        return cls(
            {
                "environment": SIMULATE,
                "credentials_path": path,
                "proxy_url": proxy_url,
                "timeout": timeout,
                "account_alias": account_alias,
                "recv_window": recv_window,
                "base_url": base_url,
            },
            env=env,
            transport=transport,
            clock=clock,
            clock_ms=clock_ms,
        )

    @contextmanager
    def request_deadline(self, deadline):
        current = self._active_deadline.get()
        if current is not None:
            deadline = min(current, deadline)
        token = self._active_deadline.set(deadline)
        try:
            yield
        finally:
            self._active_deadline.reset(token)

    def _request(self, method, path, params=None, *, signed=True, order_lookup=False):
        if self._closed:
            raise BrokerUnavailable("Binance Demo broker is closed")
        deadline = self._active_deadline.get()
        if deadline is not None and (method, path) != ("POST", "/fapi/v1/order"):
            self._admission_time(deadline)
        request = self._client.signed_request if signed else self._client.public_request
        try:
            data, _ = request(method, self.base_url, path, params)
        except BinanceApiError as error:
            if order_lookup and (error.status, error.code) == (400, -2013):
                return _ORDER_NOT_FOUND
            failure = BrokerUnavailable("Binance Demo API request failed")
        except ProbeSecurityError:
            failure = BrokerUnavailable(
                "Binance Demo redirect or unsafe request blocked"
            )
        except (TimeoutError, ConnectionError):
            raise
        except (BinanceProbeError, OSError, ValueError, http.client.HTTPException):
            failure = BrokerUnavailable("Binance Demo request failed")
        else:
            return data
        raise failure from None

    def account_identity(self) -> str:
        scope = (
            f"BinanceDemo:{SIMULATE}:{self.base_url}:{self.credentials.api_key}"
            ":USDM_FUTURES"
        )
        return hashlib.sha256(scope.encode("utf-8")).hexdigest()

    def account_scope(self) -> dict:
        return {
            self.account_alias: {
                "identity": self.account_identity(),
                "category": "futures",
                "market": "CRYPTO",
                "currency": "USDT",
                "multipliers": {},
            }
        }

    def restore_scope(self, expected) -> None:
        if not expected or expected != self.account_scope():
            raise BrokerUnavailable("Binance Demo account scope changed")

    def planning_account(
        self, market, product, currency, code, multiplier
    ) -> str | None:
        if (
            market not in BINANCE_MARKETS
            or product != "crypto"
            or currency != "USDT"
            or decimal(multiplier) != 1
        ):
            return None
        try:
            canonical = canonical_crypto_code(code)
        except ValueError:
            return None
        return self.account_alias if code == canonical else None

    def planning_quote(self, method="quote", **parameters):
        if (
            method not in ("quote", "get_market_snapshot", "symbol_rules")
            or parameters.get("market", "CRYPTO") not in BINANCE_MARKETS
            or parameters.get("product", "crypto") != "crypto"
            or parameters.get("stock_type", "CRYPTO") != "CRYPTO"
        ):
            raise BrokerUnavailable("Binance Demo quote route is unverified")
        inputs = [key for key in ("code", "symbol", "code_list") if key in parameters]
        if len(inputs) != 1:
            raise BrokerUnavailable(
                "Binance Demo quote codes are missing or conflicting"
            )
        multiple = inputs[0] == "code_list"
        codes = parameters[inputs[0]] if multiple else [parameters[inputs[0]]]
        if not isinstance(codes, (list, tuple)) or not codes:
            raise BrokerUnavailable("Binance Demo quote codes are unverified")
        try:
            symbols = [normalize_binance_symbol(code) for code in codes]
        except ValueError:
            raise BrokerUnavailable("Binance Demo quote code is unverified") from None
        exchange_info = self._exchange_info()
        quotes = [
            self._quote(exchange_info, requested, symbol)
            for requested, symbol in zip(codes, symbols, strict=True)
        ]
        return quotes if multiple else quotes[0]

    def _exchange_info(self):
        return self._request("GET", "/fapi/v1/exchangeInfo", signed=False)

    def _mark_price(self, symbol):
        quote = self._request(
            "GET", "/fapi/v1/premiumIndex", {"symbol": symbol}, signed=False
        )
        return _quote_price(quote, symbol, "markPrice")

    def _meets_min_notional(self, symbol, quantity, minimum):
        return (
            minimum == 0
            or decimal_product(quantity, self._mark_price(symbol)) >= minimum
        )

    def _quote(self, exchange_info, requested, symbol):
        rules = _parse_rules(exchange_info, symbol)
        params = {"symbol": symbol}
        mark_price = format_decimal(self._mark_price(symbol))
        last = self._request("GET", "/fapi/v1/ticker/price", params, signed=False)
        last_price = format_decimal(_quote_price(last, symbol, "price"))
        return {
            "code": canonical_crypto_code(symbol),
            "requested_code": requested,
            "symbol": symbol,
            "market": "CRYPTO",
            "product": "crypto",
            "contract_type": "PERPETUAL",
            "base_asset": rules.base_asset,
            "quote_asset": rules.quote_asset,
            "currency": "USDT",
            "status": rules.status,
            "mark_price": mark_price,
            "last_price": last_price,
            "reference_price": last_price,
            "step_size": format_decimal(rules.step_size),
            "min_qty": format_decimal(rules.min_qty),
            "max_qty": format_decimal(rules.max_qty),
            "min_notional": format_decimal(rules.min_notional),
            "tick_size": format_decimal(rules.tick_size),
            "quantity_precision": rules.quantity_precision,
            "price_precision": rules.price_precision,
            "multiplier": "1",
            "leverage": 1,
        }

    def _one_way(self):
        mode = self._request("GET", "/fapi/v1/positionSide/dual")
        if isinstance(mode, dict) and mode.get("dualSidePosition") is True:
            raise OrderPreflightRejected(
                "Binance Demo account must be in one-way mode",
                reason="execution_conditions_unverified",
            )
        if not isinstance(mode, dict) or mode.get("dualSidePosition") is not False:
            raise BrokerUnavailable("Binance Demo one-way mode is unverified")

    def _account(self):
        account = self._request("GET", "/fapi/v2/account")
        if (
            not isinstance(account, dict)
            or account.get("canTrade") is not True
            or account.get("multiAssetsMargin") is not False
        ):
            raise BrokerUnavailable("Binance Demo USDT trading account is unverified")
        assets = [
            row for row in _rows(account.get("assets")) if row.get("asset") == "USDT"
        ]
        if len(assets) != 1:
            raise BrokerUnavailable("Binance Demo USDT asset balance is unverified")
        return account, assets[0]

    def _position_risk(self, symbol):
        rows = _rows(self._request("GET", "/fapi/v2/positionRisk", {"symbol": symbol}))
        if len(rows) == 1:
            row = rows[0]
            if row.get("symbol") == symbol and row.get("positionSide") == "BOTH":
                return row
        return None

    def _open_orders(self, params=None):
        return _rows(self._request("GET", "/fapi/v1/openOrders", params))

    def _snapshot_position(self, row, quantity):
        symbol = row.get("symbol")
        code, currency = _exposure_symbol(symbol)
        risk = (
            self._position_risk(symbol) if row.get("positionSide") == "BOTH" else None
        )
        if risk is None or decimal(risk.get("positionAmt")) != quantity:
            raise BrokerUnavailable("Binance Demo position size or side is unverified")
        mark = decimal(risk.get("markPrice"))
        pnl = decimal(row.get("unrealizedProfit"))
        if mark is None or mark <= 0 or pnl is None:
            raise BrokerUnavailable("Binance Demo position valuation is unverified")
        entry = decimal(row.get("entryPrice"))
        notional = decimal(risk.get("notional"))
        return {
            "code": code,
            "currency": currency,
            "quantity": quantity,
            "mark": format_decimal(mark),
            "average_entry": format_decimal(entry)
            if entry is not None and entry > 0
            else None,
            "unrealized_pnl": format_decimal(pnl),
            "notional": format_decimal(
                notional.copy_abs()
                if notional
                else decimal_product(quantity.copy_abs(), mark)
            ),
        }

    def snapshot(self) -> dict:
        self._one_way()
        account, usdt = self._account()
        net = decimal(usdt.get("marginBalance"))
        available = decimal(usdt.get("availableBalance"))
        if net is None or net <= 0 or available is None or available < 0:
            raise BrokerUnavailable("Binance Demo USDT asset balance is unverified")
        positions = []
        seen = set()
        for row in _rows(account.get("positions")):
            quantity = decimal(row.get("positionAmt"))
            if quantity is None:
                raise BrokerUnavailable("Binance Demo position size is unverified")
            if quantity:
                position = self._snapshot_position(row, quantity)
                if position["code"] in seen:
                    raise BrokerUnavailable("Binance Demo position is ambiguous")
                seen.add(position["code"])
                positions.append(position)
        return {
            self.account_alias: {
                "environment": SIMULATE,
                "markets": BINANCE_MARKETS,
                "products": list(BINANCE_PRODUCTS),
                "identity": self.account_identity(),
                "currency": "USDT",
                "net_value": format_decimal(net),
                "available": format_decimal(available),
                "positions": positions,
                "orders": [_open_order(row) for row in self._open_orders()],
            }
        }

    def _route(self, line):
        if (
            not isinstance(line, Mapping)
            or line.get("account") != self.account_alias
            or line.get("account_identity") != self.account_identity()
            or line.get("order_type") != "MARKET"
        ):
            raise BrokerUnavailable("Binance Demo order account or type is unverified")
        code = line.get("code")
        if (
            self.planning_account(
                line.get("market"),
                line.get("product"),
                line.get("currency"),
                code,
                line.get("multiplier"),
            )
            is None
        ):
            raise BrokerUnavailable("Binance Demo order route is unverified")
        return normalize_binance_symbol(code)

    def _line_rules(self, line, symbol):
        rules = _parse_rules(
            self._exchange_info(),
            symbol,
            approved_order=line.get("approved_order") is True,
        )
        if step_size_for(line) != rules.step_size:
            raise OrderPreflightRejected("Binance Demo quantity step changed")
        return rules

    def capacity(self, line) -> Decimal | int:
        symbol = self._route(line)
        price = decimal(line.get("reference_price"))
        if price is None or price <= 0 or step_size_for(line) is None:
            raise BrokerUnavailable(
                "Binance Demo reference price or size is unverified"
            )
        rules = self._line_rules(line, symbol)
        self._one_way()
        account, usdt = self._account()
        available = decimal(usdt.get("availableBalance"))
        if available is None or available < 0:
            raise BrokerUnavailable("Binance Demo available balance is unverified")
        positions = _rows(account.get("positions", []))
        limits = [
            decimal(row["maxNotional"])
            for row in positions
            if row.get("symbol") == symbol and "maxNotional" in row
        ]
        if limits:
            if len(limits) != 1 or limits[0] is None:
                raise BrokerUnavailable("Binance Demo notional limit is unverified")
            if limits[0] > 0:
                available = min(available, limits[0])
        # Count whole steps against their exact 1x cost to avoid rounded division.
        steps = step_count(available, decimal_product(price, rules.step_size))
        if rules.max_qty > 0:
            steps = min(steps, step_count(rules.max_qty, rules.step_size))
        sized = decimal_product(Decimal(steps), rules.step_size)
        minimum_quantity = sized
        if "quantity" in line:
            requested = quantity_decimal(line["quantity"])
            # If the smaller quantity clears the mark-price minimum, both do.
            minimum_quantity = (
                min(sized, requested)
                if _order_size_allowed(requested, rules)
                else Decimal(0)
            )
        if minimum_quantity < rules.min_qty or (
            line.get("action") not in ("exit-long", "exit-short")
            and not self._meets_min_notional(
                symbol, minimum_quantity, rules.min_notional
            )
        ):
            sized = Decimal(0)
        return int(sized) if is_integer_step(line) else Decimal(format_quantity(sized))

    def market_open(self, line, *, after_close=False) -> bool:
        symbol = self._route(line)
        return _trading_perpetual(_symbol_row(self._exchange_info(), symbol))

    def exit_inventory(self, line) -> tuple[Decimal | int | None, str | None]:
        symbol = self._route(line)
        direction = line.get("direction")
        action = line.get("action")
        if (action, direction) not in (("exit-long", "long"), ("exit-short", "short")):
            raise BrokerUnavailable("Binance Demo exit direction is unverified")
        requested = quantity_decimal(line.get("quantity"))
        self._one_way()
        risk = self._position_risk(symbol)
        available = self._verified_exit_available(line, risk, requested)
        if available is None:
            return None, "exit_inventory_unverified"
        if self._open_orders({"symbol": symbol}):
            return None, "exit_order_pending"
        return (int(available) if is_integer_step(line) else available), None

    def _verified_exit_available(self, line, risk, requested):
        position = decimal(risk.get("positionAmt")) if risk is not None else None
        if position is None or requested is None or requested <= 0:
            return None
        available = position if line["direction"] == "long" else position.copy_negate()
        if available < requested:
            return None
        if "origin" in line:
            from .paper_entry import _average_entry_matches

            expected = quantity_decimal(line.get("position_quantity", line["quantity"]))
            entry = decimal(risk.get("entryPrice"))
            average = decimal(line["origin"].get("average_entry"))
            if (
                expected is None
                or available != expected
                or integer(risk.get("leverage")) != 1
                or entry is None
                or entry <= 0
                or average is None
                or average <= 0
                or not _average_entry_matches(average, entry, line)
            ):
                return None
        return available

    def _order_intent(self, line, token, quantity):
        symbol = self._route(line)
        try:
            validate_client_order_id(token)
        except ValueError:
            raise BrokerUnavailable("Binance Demo order token is unverified") from None
        qty = quantity_decimal(quantity)
        if qty is None or qty <= 0:
            raise BrokerUnavailable("Binance Demo order quantity is unverified")
        action, direction = line.get("action"), line.get("direction")
        if action in (None, "entry") and direction in ("long", "short"):
            side, reduce_only = ("BUY" if direction == "long" else "SELL"), False
        elif (action, direction) == ("exit-long", "long"):
            side, reduce_only = "SELL", True
        elif (action, direction) == ("exit-short", "short"):
            side, reduce_only = "BUY", True
        else:
            raise BrokerUnavailable("Binance Demo order side is unverified")
        return _OrderIntent(
            symbol, token, qty, side, reduce_only, is_integer_step(line)
        )

    def _admission_time(self, deadline):
        active_deadline = self._active_deadline.get()
        if active_deadline is not None and (
            deadline is None or active_deadline < deadline
        ):
            deadline = active_deadline
        now = self.clock() if self.clock is not None else datetime.now(UTC)
        if deadline is not None and now >= deadline:
            raise MissedOpening("Binance Demo admission deadline expired")
        return now

    def configure_leverage_1x(
        self, code: str, *, deadline=None, before_write=None, line=None,
    ) -> int:
        """Prepare a Demo perpetual symbol separately from order admission."""
        self._admission_time(deadline)
        try:
            symbol = normalize_binance_symbol(code)
        except ValueError:
            raise BrokerUnavailable("Binance Demo symbol is unverified") from None
        if line is None:
            _parse_rules(self._exchange_info(), symbol)
        else:
            self._line_rules(line, symbol)
        self._one_way()
        risk = self._position_risk(symbol)
        if risk is None:
            raise BrokerUnavailable("Binance Demo symbol leverage is unverified")
        if integer(risk.get("leverage")) == 1:
            return 1
        self._admission_time(deadline)
        if before_write is not None:
            before_write()
            self._admission_time(deadline)
        result = self._request(
            "POST", "/fapi/v1/leverage", {"symbol": symbol, "leverage": "1"}
        )
        if (
            not isinstance(result, dict)
            or type(result.get("leverage")) is not int
            or result["leverage"] != 1
            or result.get("symbol", symbol) != symbol
        ):
            raise BrokerUnavailable("Binance Demo 1x leverage update is unverified")
        return 1

    def prepare_order(self, line, *, deadline=None, before_write=None):
        return self.configure_leverage_1x(
            line["code"], deadline=deadline, before_write=before_write,
            line=line,
        )

    def place_market(
        self, line, quantity, token, *, deadline=None, on_submit=None
    ) -> dict | None:
        intent = self._order_intent(line, token, quantity)
        rules = self._line_rules(line, intent.symbol)
        qty = intent.quantity
        if intent.reduce_only and line.get("exit_kind") == "trim-third":
            from .paper_exit import TRIM_BELOW_MINIMUM, trim_below_minimum

            position = quantity_decimal(line.get("position_quantity"))
            if position is not None and trim_below_minimum(
                line.get("exit_kind"), position, qty, rules.min_qty,
            ):
                raise OrderPreflightRejected(reason=TRIM_BELOW_MINIMUM)
        if not _order_size_allowed(qty, rules):
            raise OrderPreflightRejected(
                "Binance Demo order size is outside symbol rules"
            )
        if not intent.reduce_only and line.get("approved_order") is not True:
            price = decimal(line.get("reference_price"))
            if price is None or price <= 0:
                raise OrderPreflightRejected(
                    "Binance Demo reference price is unverified",
                    reason="execution_conditions_unverified",
                )
            if not self._meets_min_notional(intent.symbol, qty, rules.min_notional):
                raise OrderPreflightRejected(
                    "Binance Demo order is below minimum notional"
                )

        self._one_way()
        risk = self._position_risk(intent.symbol)
        if (
            intent.reduce_only and "origin" in line
            and self._verified_exit_available(line, risk, qty) is None
        ):
            raise OrderPreflightRejected(
                "Binance Demo exit inventory is unverified",
                reason="exit_inventory_unverified",
            )
        if risk is None or integer(risk.get("leverage")) != 1:
            raise OrderPreflightRejected(
                "Binance Demo symbol leverage must be 1x",
                reason="execution_conditions_unverified",
            )

        params = {
            "symbol": intent.symbol,
            "side": intent.side,
            "type": "MARKET",
            "quantity": format_decimal(qty),
            "newClientOrderId": token,
            "newOrderRespType": "RESULT",
        }
        if intent.reduce_only:
            params["reduceOnly"] = "true"
        now = self._admission_time(deadline)
        if on_submit is not None:
            on_submit(now)
        self._admission_time(deadline)
        return intent.receipt(self._request("POST", "/fapi/v1/order", params))

    def find_order(self, line, token, known_id, quantity) -> dict | None:
        intent = self._order_intent(line, token, quantity)
        conflict = {"state": "unknown", "conflict": True}
        if known_id is not None and (
            not isinstance(known_id, str) or _binance_order_id(known_id) is None
        ):
            return conflict

        row = self._request(
            "GET",
            "/fapi/v1/order",
            {"symbol": intent.symbol, "origClientOrderId": token},
            order_lookup=True,
        )
        if row is _ORDER_NOT_FOUND:
            if known_id is None:
                return None
            row = self._request(
                "GET",
                "/fapi/v1/order",
                {"symbol": intent.symbol, "orderId": known_id},
                order_lookup=True,
            )
            return None if row is _ORDER_NOT_FOUND else conflict

        receipt = intent.receipt(row)
        if receipt is None or (known_id is not None and receipt["id"] != known_id):
            return conflict
        return receipt

    def receipt_reader(self):
        broker = BinanceDemoBroker(
            {
                "environment": SIMULATE,
                "base_url": self.base_url,
                "proxy_url": self._proxy_url,
                "timeout": self._timeout,
                "account_alias": self.account_alias,
                "recv_window": self._recv_window,
            },
            credentials=self.credentials,
            transport=self._transport.delegate,
            clock_ms=self._client.clock_ms,
            env={},
        )
        return _ReceiptReader(broker)

    def close(self):
        if not self._closed:
            self._closed = True
            self._transport.close()


class _ReceiptReader:
    environment = SIMULATE

    def __init__(self, broker):
        self._broker = broker

    def account_scope(self):
        return self._broker.account_scope()

    def snapshot(self):
        return self._broker.snapshot()

    def restore_scope(self, expected):
        return self._broker.restore_scope(expected)

    def find_order(self, line, token, known_id, quantity):
        return self._broker.find_order(line, token, known_id, quantity)

    def close(self):
        self._broker.close()
