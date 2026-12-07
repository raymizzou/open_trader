"""Dispatch simulation operations and receipts to their configured broker."""

from contextlib import suppress
from dataclasses import dataclass, replace

from .paper_evidence import text
from .paper_futu import SECURITIES_MARKETS, SIMULATE, BrokerUnavailable

FUTU_MARKETS = frozenset(
    market for markets in SECURITIES_MARKETS.values() for market in markets
)
FUTU_PRODUCTS = frozenset({"stock", "etf", "future"})
PRODUCT_CATEGORIES = {
    "stock": "securities",
    "etf": "securities",
    "future": "futures",
    "crypto": "crypto",
}
QUOTE_PRODUCTS = {product.upper(): product for product in PRODUCT_CATEGORIES}


@dataclass(frozen=True)
class BrokerRoute:
    name: str
    broker: object
    markets: frozenset[str]
    products: frozenset[str]
    categories: frozenset[str] | None = None

    def __post_init__(self):
        object.__setattr__(self, "markets", frozenset(self.markets))
        object.__setattr__(self, "products", frozenset(self.products))
        categories = self.categories
        if categories is None:
            categories = {
                PRODUCT_CATEGORIES[product]
                for product in self.products
                if product in PRODUCT_CATEGORIES
            }
        object.__setattr__(self, "categories", frozenset(categories))


def futu_route(broker, name="futu"):
    return BrokerRoute(name, broker, FUTU_MARKETS, FUTU_PRODUCTS)


def _index_accounts(accounts, route, aliases, identities):
    if not isinstance(accounts, dict):
        raise BrokerUnavailable("simulation accounts are unverified")
    for alias, account in accounts.items():
        identity = account.get("identity") if isinstance(account, dict) else None
        if not text(alias) or not text(identity):
            raise BrokerUnavailable("simulation account identity is unverified")
        if alias in aliases or identity in identities:
            raise BrokerUnavailable("simulation account alias or identity is ambiguous")
        aliases[alias] = route
        identities[identity] = route


def _scopes(routes):
    aliases, identities, merged = {}, {}, {}
    for route in routes:
        accounts = route.broker.account_scope()
        _index_accounts(accounts, route, aliases, identities)
        merged.update(accounts)
    return merged, aliases, identities


def _within_route(values, allowed):
    return (
        isinstance(values, (list, tuple, set, frozenset))
        and bool(values)
        and all(text(value) and value in allowed for value in values)
    )


def _snapshots(routes):
    aliases, identities, merged = {}, {}, {}
    for route in routes:
        accounts = route.broker.snapshot()
        _index_accounts(accounts, route, aliases, identities)
        for account in accounts.values():
            if (
                account.get("environment") != SIMULATE
                or not _within_route(account.get("markets"), route.markets)
                or not _within_route(account.get("products"), route.products)
            ):
                raise BrokerUnavailable("simulation snapshot exceeds broker route")
        merged.update(accounts)
    return merged, aliases, identities


def _close_all(routes):
    first_error = None
    for route in routes:
        try:
            route.broker.close()
        except BaseException as error:
            if first_error is None:
                first_error = error
    if first_error is not None:
        raise first_error


def _route_for_pair(routes, market, product):
    for route in routes:
        if market in route.markets and product in route.products:
            return route
    raise BrokerUnavailable("no configured simulation broker for market and product")


def _market_choices(market):
    if market in {"CC", "CRYPTO"}:
        return {"CC", "CRYPTO"}
    if market == "CN":
        return {"CN", "SH", "SZ"}
    return {market}


def _code_market(code):
    if not text(code):
        raise BrokerUnavailable("simulation quote code is unverified")
    market, separator, symbol = code.partition(".")
    if not separator or not text(market) or not text(symbol):
        raise BrokerUnavailable("simulation quote code is unverified")
    return market


def _quote_route(routes, method, parameters):
    market, product = parameters.get("market"), parameters.get("product")
    if ("market" in parameters and not text(market)) or (
        "product" in parameters and not text(product)
    ):
        raise BrokerUnavailable("simulation quote route is unverified")
    products = {product} if product else set()
    if method == "get_future_info":
        products.add("future")
    if "stock_type" in parameters:
        stock_type = parameters["stock_type"]
        if not isinstance(stock_type, str) or stock_type not in QUOTE_PRODUCTS:
            raise BrokerUnavailable("simulation quote product is unverified")
        products.add(QUOTE_PRODUCTS[stock_type])
    if len(products) > 1:
        raise BrokerUnavailable("simulation quote products conflict")

    code_market = _code_market(parameters["code"]) if "code" in parameters else None
    markets = []
    if "code_list" in parameters:
        codes = parameters["code_list"]
        if not isinstance(codes, (list, tuple)) or not codes:
            raise BrokerUnavailable("simulation quote codes are unavailable")
        markets.extend(_code_market(code) for code in codes)
    for constraint in (market, code_market):
        if constraint is not None:
            if any(
                not _market_choices(constraint) & _market_choices(m) for m in markets
            ):
                raise BrokerUnavailable("simulation quote markets conflict")
            markets.append(constraint)
    if not markets and not (product or "stock_type" in parameters):
        raise BrokerUnavailable("simulation quote route is unavailable")
    supported = [route for route in routes if products <= route.products]
    choices = (
        [
            [route for route in supported if market in route.markets]
            for market in markets
        ]
        if markets
        else [supported]
    )
    if any(len(matches) != 1 for matches in choices):
        raise BrokerUnavailable("simulation quote route is unavailable or ambiguous")
    route = choices[0][0]
    if any(matches[0] is not route for matches in choices):
        raise BrokerUnavailable("simulation quote codes belong to different brokers")
    return route


def _line_route(routes, line, aliases, identities):
    if not text(line.get("market")) or not text(line.get("product")):
        raise BrokerUnavailable("simulation order route is unverified")
    route = _route_for_pair(routes, line["market"], line["product"])
    alias, identity = line.get("account"), line.get("account_identity")
    if not text(alias) or (identity is not None and not text(identity)):
        raise BrokerUnavailable("simulation order account is unverified")
    if (
        aliases.get(alias, route) is not route
        or identities.get(identity, route) is not route
    ):
        raise BrokerUnavailable(
            "simulation order account belongs to a different broker"
        )
    return route


def _scope_market(account):
    market = account["market"]
    return (
        market.removeprefix("FUTURES_SIMULATE_")
        if account["category"] == "futures"
        else market
    )


def _scope_parts(routes, expected):
    if not expected:
        raise BrokerUnavailable("persisted simulation account scope is unavailable")
    _index_accounts(expected, None, {}, {})
    parts = {}
    for alias, account in expected.items():
        if (
            not text(account.get("market"))
            or not text(account.get("category"))
            or not text(account.get("currency"))
            or not isinstance(account.get("multipliers"), dict)
        ):
            raise BrokerUnavailable("persisted simulation account scope is malformed")
        market = _scope_market(account)
        matching = [
            route
            for route in routes
            if market in route.markets and account["category"] in route.categories
        ]
        if len(matching) != 1:
            raise BrokerUnavailable("persisted simulation account route is unverified")
        parts.setdefault(matching[0].name, {})[alias] = account
    return parts


def _restore_parts(routes, parts):
    for route in routes:
        if route.name in parts:
            route.broker.restore_scope(parts[route.name])


class CompositePaperBroker:
    environment = SIMULATE

    def __init__(self, routes):
        self._routes = tuple(routes)
        names, pairs = set(), set()
        if not self._routes:
            raise ValueError("at least one simulation broker route is required")
        for route in self._routes:
            configured = {
                (market, product)
                for market in route.markets
                for product in route.products
            }
            if (
                not text(route.name)
                or route.name in names
                or getattr(route.broker, "environment", None) != SIMULATE
                or not configured
                or not all(text(m) and text(p) for m, p in configured)
                or pairs & configured
            ):
                raise ValueError("invalid or overlapping simulation broker route")
            names.add(route.name)
            pairs.update(configured)
        try:
            self.account_scope()
        except BrokerUnavailable as error:
            raise ValueError(
                "initial simulation account scope is unverified"
            ) from error

    def planning_quote(self, method, **parameters):
        route = _quote_route(self._routes, method, parameters)
        return route.broker.planning_quote(method, **parameters)

    def planning_account(self, market, product, currency, code, multiplier):
        if not text(market) or not text(product):
            raise BrokerUnavailable("simulation account route is unverified")
        route = _route_for_pair(self._routes, market, product)
        alias = route.broker.planning_account(
            market, product, currency, code, multiplier
        )
        _, aliases, _ = _scopes(self._routes)
        if alias is not None and (not text(alias) or aliases.get(alias) is not route):
            raise BrokerUnavailable("simulation account alias is unverified")
        return alias

    def account_scope(self):
        return _scopes(self._routes)[0]

    def snapshot(self):
        return _snapshots(self._routes)[0]

    def restore_scope(self, expected):
        parts = _scope_parts(self._routes, expected)
        _restore_parts(self._routes, parts)
        merged, aliases, _ = _scopes(self._routes)
        if any(
            {
                alias: merged[alias]
                for alias, route in aliases.items()
                if route.name == name
            }
            != accounts
            for name, accounts in parts.items()
        ):
            raise BrokerUnavailable("persisted simulation account scope changed")

    def _line_broker(self, line):
        _, aliases, identities = _scopes(self._routes)
        return _line_route(self._routes, line, aliases, identities).broker

    def capacity(self, line):
        return self._line_broker(line).capacity(line)

    def market_open(self, line, *, after_close=False):
        broker = self._line_broker(line)
        return (
            broker.market_open(line, after_close=True)
            if after_close
            else broker.market_open(line)
        )

    def exit_inventory(self, line):
        return self._line_broker(line).exit_inventory(line)

    def place_market(self, line, quantity, token, *, deadline=None, on_submit=None):
        return self._line_broker(line).place_market(
            line, quantity, token, deadline=deadline, on_submit=on_submit
        )

    def find_order(self, line, token, known_id, quantity):
        return self._line_broker(line).find_order(line, token, known_id, quantity)

    def receipt_reader(self):
        _, aliases, identities = _scopes(self._routes)
        readers = []
        try:
            for route in self._routes:
                reader = route.broker.receipt_reader()
                if any(reader is item.broker for item in (*self._routes, *readers)):
                    raise BrokerUnavailable(
                        "simulation receipt readers must be independent"
                    )
                readers.append(replace(route, broker=reader))
                if getattr(reader, "environment", None) != SIMULATE or hasattr(
                    reader, "place_market"
                ):
                    raise BrokerUnavailable(
                        "simulation receipt reader must be read-only"
                    )
        except BaseException:
            with suppress(BaseException):
                _close_all(readers)
            raise
        by_name = {route.name: route for route in readers}
        return CompositeReceiptReader(
            readers,
            {alias: by_name[route.name] for alias, route in aliases.items()},
            {identity: by_name[route.name] for identity, route in identities.items()},
        )

    def close(self):
        _close_all(self._routes)


class CompositeReceiptReader:
    """Read receipts through fresh broker adapters without an execution surface."""

    environment = SIMULATE

    def __init__(self, routes, aliases, identities):
        self._routes = tuple(routes)
        self._ownership = aliases, identities

    def snapshot(self):
        accounts, aliases, identities = _snapshots(self._routes)
        self._ownership = aliases, identities
        return accounts

    def restore_scope(self, expected):
        parts = _scope_parts(self._routes, expected)
        routes = tuple(route for route in self._routes if route.name in parts)
        _restore_parts(routes, parts)
        # Individual readers verify the persisted scope, including contract
        # metadata. Their snapshots prove the cross-broker ownership boundary.
        merged, aliases, identities = _snapshots(routes)
        if merged.keys() != expected.keys() or any(
            alias not in parts.get(aliases[alias].name, {})
            or merged[alias]["identity"] != scope["identity"]
            or merged[alias].get("currency") != scope["currency"]
            or _scope_market(scope) not in merged[alias]["markets"]
            or any(
                PRODUCT_CATEGORIES.get(product) != scope["category"]
                for product in merged[alias]["products"]
            )
            for alias, scope in expected.items()
        ):
            raise BrokerUnavailable("persisted simulation receipt scope changed")
        retained = tuple(
            {key: route for key, route in index.items() if route.name not in parts}
            for index in self._ownership
        )
        if (
            aliases.keys() & retained[0].keys()
            or identities.keys() & retained[1].keys()
        ):
            raise BrokerUnavailable("simulation account alias or identity is ambiguous")
        self._ownership = retained[0] | aliases, retained[1] | identities

    def find_order(self, line, token, known_id, quantity):
        # Receipt verification is independent of the availability of balances.
        reader = _line_route(self._routes, line, *self._ownership).broker
        return reader.find_order(line, token, known_id, quantity)

    def close(self):
        _close_all(self._routes)
