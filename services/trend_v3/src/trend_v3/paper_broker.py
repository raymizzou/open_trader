"""Dispatch simulation operations and receipts to their configured broker."""

from contextlib import ExitStack, contextmanager, nullcontext, suppress
from dataclasses import dataclass, field, replace
from inspect import Parameter, signature

from .paper_evidence import decimal, text
from .paper_futu import FUTURES_MARKETS, SECURITIES_MARKETS, SIMULATE, BrokerUnavailable

FUTU_MARKETS = frozenset(
    market for markets in SECURITIES_MARKETS.values() for market in markets
)
FUTU_PRODUCTS = frozenset({"stock", "etf", "future"})
FUTU_PAIRS = frozenset(
    (market, product) for market in FUTU_MARKETS for product in FUTU_PRODUCTS
)
FUTU_CRYPTO_PAIRS = frozenset({("CC", "crypto"), ("CRYPTO", "crypto")})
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
    markets: frozenset[str] = frozenset()
    products: frozenset[str] = frozenset()
    categories: frozenset[str] | None = None
    pairs: frozenset[tuple[str, str]] | None = None
    scope_pairs: frozenset[tuple[str, str]] = field(init=False)
    _declared_categories: frozenset[str] | None = field(
        init=False, repr=False, compare=False,
    )

    def __post_init__(self):
        if self.pairs is None:
            markets, products = frozenset(self.markets), frozenset(self.products)
            pairs = frozenset(
                (market, product) for market in markets for product in products
            )
        else:
            configured = tuple(self.pairs)
            if not configured or not all(
                isinstance(pair, tuple) and len(pair) == 2 and all(map(text, pair))
                for pair in configured
            ):
                raise ValueError("invalid simulation market/product pairs")
            pairs = frozenset(configured)
            markets = frozenset(market for market, _ in pairs)
            products = frozenset(product for _, product in pairs)
        declared = None if self.categories is None else frozenset(self.categories)
        if declared is None:
            scope_pairs = frozenset(
                (market, PRODUCT_CATEGORIES[product]) for market, product in pairs
                if product in PRODUCT_CATEGORIES
            )
            categories = frozenset(category for _, category in scope_pairs)
        else:
            categories = declared
            scope_pairs = frozenset(
                (market, category) for market in markets for category in categories
            )
        object.__setattr__(self, "markets", markets)
        object.__setattr__(self, "products", products)
        object.__setattr__(self, "categories", categories)
        object.__setattr__(self, "pairs", pairs)
        object.__setattr__(self, "scope_pairs", scope_pairs)
        object.__setattr__(self, "_declared_categories", declared)


def futu_route(broker, name="futu"):
    read_scope = getattr(broker, "account_scope", None)
    pairs = FUTU_PAIRS
    if read_scope is not None and any(
        account.get("category") == "crypto" for account in read_scope().values()
    ):
        pairs |= FUTU_CRYPTO_PAIRS
    return BrokerRoute(name, broker, pairs=pairs)


def _index_accounts(accounts, route, owners, identities):
    if not isinstance(accounts, dict):
        raise BrokerUnavailable("simulation accounts are unverified")
    for alias, account in accounts.items():
        identity = account.get("identity") if isinstance(account, dict) else None
        if not text(alias) or not text(identity):
            raise BrokerUnavailable("simulation account identity is unverified")
        if alias in owners or identity in identities:
            raise BrokerUnavailable("simulation account alias or identity is ambiguous")
        owners[alias] = (route, identity)
        identities.add(identity)


def _scopes(routes):
    owners, identities, merged = {}, set(), {}
    for route in routes:
        accounts = route.broker.account_scope()
        _index_accounts(accounts, route, owners, identities)
        merged.update(accounts)
    return merged, owners


def _within_route(values, allowed):
    return (
        isinstance(values, (list, tuple, set, frozenset))
        and bool(values)
        and all(text(value) and value in allowed for value in values)
    )


def _snapshots(routes, *, approval_accounts=None):
    owners, identities, merged = {}, set(), {}
    for route in routes:
        narrow = getattr(route.broker, "snapshot_for_approval", None)
        accounts = (
            narrow(approval_accounts[route.name])
            if approval_accounts is not None and narrow else route.broker.snapshot()
        )
        _index_accounts(accounts, route, owners, identities)
        for account in accounts.values():
            if (
                account.get("environment") != SIMULATE
                or not _within_route(account.get("markets"), route.markets)
                or not _within_route(account.get("products"), route.products)
                or any(
                    (market, product) not in route.pairs
                    for market in account["markets"]
                    for product in account["products"]
                )
            ):
                raise BrokerUnavailable("simulation snapshot exceeds broker route")
        merged.update(accounts)
    return merged, owners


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
        if (market, product) in route.pairs:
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
            [
                route for route in supported
                if any(
                    (market, product) in route.pairs
                    for product in products or route.products
                )
            ]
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


def _line_route(routes, line, accounts):
    if not text(line.get("market")) or not text(line.get("product")):
        raise BrokerUnavailable("simulation order route is unverified")
    route = _route_for_pair(routes, line["market"], line["product"])
    alias, identity = line.get("account"), line.get("account_identity")
    if not text(alias) or not text(identity) or alias not in accounts:
        raise BrokerUnavailable("simulation order account is unverified")
    owner_route, owner_identity = accounts[alias]
    if owner_route is not route or owner_identity != identity:
        raise BrokerUnavailable("simulation order account does not match the route")
    return route


def _scope_market(account):
    market = account["market"]
    return (
        market.removeprefix("FUTURES_SIMULATE_")
        if account["category"] == "futures"
        else market
    )


def _scope_parts(routes, expected, owners):
    if not expected:
        raise BrokerUnavailable("persisted simulation account scope is unavailable")
    _index_accounts(expected, None, {}, set())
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
            if (market, account["category"]) in route.scope_pairs
        ]
        if len(matching) > 1 and alias in owners:
            owner_route, identity = owners[alias]
            matching = [
                route for route in matching
                if route is owner_route and account["identity"] == identity
            ]
        if len(matching) != 1:
            raise BrokerUnavailable("persisted simulation account route is unverified")
        parts.setdefault(matching[0].name, {})[alias] = account
    return parts


def restore_target_scope(broker, expected):
    restore = (
        getattr(broker, "restore_scope_for", None)
        or getattr(broker, "_restore_scope_for", None)
        or broker.restore_scope
    )
    restore(expected)


def scoped_snapshot(broker):
    return (
        getattr(broker, "snapshot_for", None) or getattr(broker, "_snapshot_for", None)
    )


def attempt_route_reader(broker):
    return (
        getattr(broker, "attempt_route_name", None)
        or getattr(broker, "_attempt_route_name", None)
    )


def broker_deadline(broker, deadline):
    guard = getattr(broker, "request_deadline", None)
    if deadline is not None and guard is not None:
        return guard(deadline)
    return nullcontext()


def invoke_order_preparation(prepare, target, *, deadline=None, before_write=None):
    options = {"deadline": deadline} if deadline is not None else {}
    if before_write is not None:
        try:
            parameters = signature(prepare).parameters
        except (TypeError, ValueError):
            parameters = {}
        if any(
            param.kind is Parameter.VAR_KEYWORD
            or (
                param.name == "before_write"
                and param.kind in (
                    Parameter.POSITIONAL_OR_KEYWORD, Parameter.KEYWORD_ONLY,
                )
            )
            for param in parameters.values()
        ):
            options["before_write"] = before_write
    return prepare(target, **options)


def _restore_parts(routes, parts, *, partial=False):
    for route in routes:
        if route.name in parts:
            if partial:
                restore_target_scope(route.broker, parts[route.name])
            else:
                route.broker.restore_scope(parts[route.name])


def _valid_futures_multiplier(frozen, line) -> bool:
    code = line.get("code")
    if not text(code):
        return False
    frozen_multiplier = decimal(frozen["multipliers"].get(code))
    line_multiplier = decimal(line.get("multiplier"))
    return (
        frozen_multiplier is not None
        and line_multiplier is not None
        and frozen_multiplier > 0
        and frozen_multiplier == line_multiplier
    )


def _compatible_frozen_account(route, plan, line, frozen):
    classify = attempt_route_reader(route.broker)
    if classify is not None:
        return classify(plan, line) is not None
    category, trade_market = frozen["category"], frozen["market"]
    if (
        category == "futures" and line["product"] == "future"
        and not _valid_futures_multiplier(frozen, line)
    ):
        return False
    if route._declared_categories is not None:
        return category in route._declared_categories
    if PRODUCT_CATEGORIES.get(line["product"]) != category:
        return False
    market = line["market"]
    if category == "securities":
        return market in SECURITIES_MARKETS.get(trade_market, ())
    if category == "futures":
        return market in FUTURES_MARKETS.get(trade_market, ())
    return trade_market in {"CC", "CRYPTO"} and market in {"CC", "CRYPTO"}


def _attempt_route_name(routes, plan, line):
    market, product, alias = (line.get(key) for key in ("market", "product", "account"))
    scope = plan.get("account_scope")
    frozen = scope.get(alias) if isinstance(scope, dict) and text(alias) else None
    if (
        not isinstance(frozen, dict)
        or not all(text(frozen.get(key)) for key in ("market", "category", "currency"))
        or not isinstance(frozen.get("multipliers"), dict)
        or not text(frozen.get("identity"))
        or frozen["identity"] != line.get("account_identity")
        or frozen["currency"] != line.get("currency")
        or not text(market)
        or not text(product)
    ):
        return None
    matches = [
        route.name for route in routes if (
            (market, product) in route.pairs
            and (_scope_market(frozen), frozen["category"]) in route.scope_pairs
            and _compatible_frozen_account(route, plan, line, frozen)
        )
    ]
    return matches[0] if len(matches) == 1 else None


def valid_frozen_account(plan, line) -> bool:
    """Verify historical account evidence without consulting mounted brokers."""
    scope, alias = plan.get("account_scope"), line.get("account")
    frozen = scope.get(alias) if isinstance(scope, dict) and text(alias) else None
    market, product = line.get("market"), line.get("product")
    if (
        not isinstance(frozen, dict)
        or not all(text(frozen.get(key)) for key in (
            "market", "category", "currency", "identity",
        ))
        or not isinstance(frozen.get("multipliers"), dict)
        or frozen["identity"] != line.get("account_identity")
        or frozen["currency"] != line.get("currency")
        or not text(market)
        or not text(product)
    ):
        return False
    category, trade_market = frozen["category"], frozen["market"]
    if category == "securities":
        return (
            product in {"stock", "etf"}
            and market in SECURITIES_MARKETS.get(trade_market, ())
        )
    if category == "futures" and product == "future":
        return (
            market in FUTURES_MARKETS.get(trade_market, ())
            and _valid_futures_multiplier(frozen, line)
        )
    if product != "crypto" or market not in {"CC", "CRYPTO"}:
        return False
    if category == "crypto":
        return trade_market in {"CC", "CRYPTO"}
    return (
        category == "futures"
        and trade_market == "CRYPTO"
        and frozen["currency"] == "USDT"
        and line.get("contract_type") == "PERPETUAL"
        and frozen["multipliers"] == {}
    )


class CompositePaperBroker:
    environment = SIMULATE

    def __init__(self, routes):
        self._routes = tuple(routes)
        names, pairs = set(), set()
        if not self._routes:
            raise ValueError("at least one simulation broker route is required")
        for route in self._routes:
            configured = route.pairs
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
        _, accounts = _scopes(self._routes)
        if alias is not None and (
            not text(alias) or alias not in accounts or accounts[alias][0] is not route
        ):
            raise BrokerUnavailable("simulation account alias is unverified")
        return alias

    def account_scope(self):
        return _scopes(self._routes)[0]

    def snapshot(self):
        return _snapshots(self._routes)[0]

    def route_groups(self, account_names):
        _, owners = _scopes(self._routes)
        groups = {}
        for alias in account_names:
            if alias not in owners:
                raise BrokerUnavailable("simulation account route is unverified")
            route, _ = owners[alias]
            groups.setdefault(route.name, set()).add(alias)
        return groups

    def snapshot_for(self, account_names):
        groups = self.route_groups(account_names)
        routes = [route for route in self._routes if route.name in groups]
        return _snapshots(routes)[0]

    def snapshot_for_approval(self, account_names):
        groups = self.route_groups(account_names)
        routes = [route for route in self._routes if route.name in groups]
        return _snapshots(routes, approval_accounts=groups)[0]

    def attempt_route_name(self, plan, line):
        return _attempt_route_name(self._routes, plan, line)

    def restore_scope_for(self, expected):
        _, owners = _scopes(self._routes)
        parts = _scope_parts(self._routes, expected, owners)
        _restore_parts(self._routes, parts, partial=True)
        actual, owners = _scopes(self._routes)
        if any(
            actual.get(alias) != frozen or owners[alias][0].name != route
            for route, scope in parts.items() for alias, frozen in scope.items()
        ):
            raise BrokerUnavailable("persisted simulation account scope changed")

    def restore_scope(self, expected):
        _, owners = _scopes(self._routes)
        parts = _scope_parts(self._routes, expected, owners)
        _restore_parts(self._routes, parts)
        merged, accounts = _scopes(self._routes)
        if any(
            {
                alias: merged[alias]
                for alias, (route, _) in accounts.items()
                if route.name == name
            }
            != expected_accounts
            for name, expected_accounts in parts.items()
        ):
            raise BrokerUnavailable("persisted simulation account scope changed")

    def _line_broker(self, line):
        _, accounts = _scopes(self._routes)
        return _line_route(self._routes, line, accounts).broker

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

    def prepare_order(self, line, *, deadline=None, before_write=None):
        broker = self._line_broker(line)
        if line.get("action") not in (None, "entry"):
            return None
        prepare = getattr(broker, "prepare_order", None)
        if callable(prepare):
            return invoke_order_preparation(
                prepare, line, deadline=deadline, before_write=before_write,
            )
        if (
            line.get("product") == "crypto"
            and line.get("contract_type") == "PERPETUAL"
            and hasattr(broker, "configure_leverage_1x")
        ):
            return invoke_order_preparation(
                broker.configure_leverage_1x, line["code"],
                deadline=deadline, before_write=before_write,
            )
        return None

    @contextmanager
    def request_deadline(self, deadline):
        with ExitStack() as guards:
            for route in self._routes:
                guards.enter_context(broker_deadline(route.broker, deadline))
            yield

    def place_market(self, line, quantity, token, *, deadline=None, on_submit=None):
        return self._line_broker(line).place_market(
            line, quantity, token, deadline=deadline, on_submit=on_submit
        )

    def find_order(self, line, token, known_id, quantity):
        return self._line_broker(line).find_order(line, token, known_id, quantity)

    def receipt_reader(self):
        _, accounts = _scopes(self._routes)
        readers = []
        try:
            for route in self._routes:
                reader = route.broker.receipt_reader()
                if any(reader is item.broker for item in (*self._routes, *readers)):
                    raise BrokerUnavailable(
                        "simulation receipt readers must be independent"
                    )
                # Derived categories stay tied to exact pairs on the reader route.
                readers.append(
                    replace(route, broker=reader, categories=route._declared_categories)
                )
                if (
                    getattr(reader, "environment", None) != SIMULATE
                    or hasattr(reader, "place_market")
                    or hasattr(reader, "configure_leverage_1x")
                    or hasattr(reader, "prepare_order")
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
            {
                alias: (by_name[route.name], identity)
                for alias, (route, identity) in accounts.items()
            },
        )

    def close(self):
        _close_all(self._routes)


class CompositeReceiptReader:
    """Read receipts through fresh broker adapters without an execution surface."""

    environment = SIMULATE

    def __init__(self, routes, accounts):
        self._routes = tuple(routes)
        self._accounts = accounts

    def snapshot(self):
        snapshot, self._accounts = _snapshots(self._routes)
        return snapshot

    def _attempt_route_name(self, plan, line):
        return _attempt_route_name(self._routes, plan, line)

    def _snapshot_for(self, account_names):
        try:
            names = {self._accounts[alias][0].name for alias in account_names}
        except KeyError as error:
            raise BrokerUnavailable("simulation account route is unverified") from error
        return _snapshots(route for route in self._routes if route.name in names)[0]

    def _restore_scope_for(self, expected):
        self._restore_scope(expected, partial=True)

    def restore_scope(self, expected):
        self._restore_scope(expected, partial=False)

    def _restore_scope(self, expected, *, partial):
        parts = _scope_parts(self._routes, expected, self._accounts)
        routes = tuple(route for route in self._routes if route.name in parts)
        _restore_parts(routes, parts, partial=partial)
        accounts = {
            alias: (route, identity)
            for alias, (route, identity) in self._accounts.items()
            if route.name not in parts
        }
        identities = {identity for _, identity in accounts.values()}
        for route in routes:
            scope = parts[route.name]
            read_scope = getattr(route.broker, "account_scope", None)
            restored = scope
            if read_scope is not None:
                restored = read_scope()
                actual = (
                    {alias: restored.get(alias) for alias in scope}
                    if partial else restored
                )
                if actual != scope:
                    raise BrokerUnavailable(
                        "persisted simulation receipt scope changed"
                    )
            # Minimal readers verify the supplied scope inside restore_scope().
            _index_accounts(restored, route, accounts, identities)
        self._accounts = accounts

    def find_order(self, line, token, known_id, quantity):
        # Receipt verification is independent of the availability of balances.
        reader = _line_route(self._routes, line, self._accounts).broker
        return reader.find_order(line, token, known_id, quantity)

    def close(self):
        _close_all(self._routes)
