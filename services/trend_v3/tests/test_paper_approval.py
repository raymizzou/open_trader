"""Offline contracts for interactive approvals over retained report evidence."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from sqlite3 import connect
from threading import Barrier, Event

import pytest
import test_paper_entry
from test_paper_binance import demo_broker
from test_paper_crypto_exec import demo_execution_http, position_bodies
from test_paper_crypto_plan import NOW, crypto_bridge, market_rules
from test_paper_entry import (
    DAY,
    RELEASE,
    BridgeOpenD,
    PlanningOpenD,
    frozen_bridge,
    paper_settings,
    previous_close_bridge,
    private_input,
    save_bridge_fixture,
)

from trend_v3.paper_store import execution_line, transaction

delivery_host = test_paper_entry.delivery_host


def approval_case(
    home,
    *,
    eth=False,
    stock=False,
    sdk=None,
    cutoff=NOW,
    prepare=None,
    root=None,
    clock=None,
):
    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
    from trend_v3.paper_binance import binance_route
    from trend_v3.paper_broker import CompositePaperBroker, futu_route
    from trend_v3.paper_futu import FutuPaperBroker

    if root is None:
        root, *_ = crypto_bridge(home, eth=eth, stock=stock, cutoff=cutoff)
    (home / ".config/trend-animals/daily-state" / f"{DAY}.upload.json").unlink()
    test_paper_entry.install_paper_cli_release_pin(home)
    http = demo_execution_http(eth=eth)
    if prepare is not None:
        prepare(http)
    config = ApprovalConfig(home=home, data_root=root, release_pin=RELEASE)
    clock = clock or (lambda: cutoff)
    service = ApprovalService(
        config,
        ActionSigner(b"test-key" * 4),
        broker_factory=lambda: CompositePaperBroker(
            [
                futu_route(
                    FutuPaperBroker(
                        paper_settings(), sdk=sdk or PlanningOpenD(), clock=clock
                    )
                ),
                binance_route(demo_broker(http, clock=clock)),
            ]
        ),
        clock=clock,
    )
    return service, root / "reports" / f"{DAY}.html", http


def test_inspect_report_decouples_from_icloud_upload_and_projects_actionable_and_blocked_cards(  # noqa: E501
    tmp_path,
):
    from datetime import timedelta

    def minimum(http):
        http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"][1] = market_rules(
            "ETH",
            "0.001",
            "0.001",
            "500",
        )

    service, reader, http = approval_case(tmp_path, eth=True, prepare=minimum)
    assert not list(tmp_path.rglob("*upload.json"))
    original = reader.read_bytes()
    inspection = service.inspect_report(DAY, now=NOW)
    assert inspection["revision"] == "v02"
    items = {item["code"]: item for item in inspection["items"]}
    btc = items["CC.BTCUSDT"]
    assert (btc["state"], btc["route_label"], btc["quantity"]) == (
        "actionable",
        "Binance Demo USDS-M 1x",
        "0.0022",
    )
    assert btc["observation_paths"] == ["/long/0/direct/0"]
    assert btc["approve_token"] != btc["deny_token"]
    eth = items["ETH"]
    assert eth["state"] == "blocked"
    assert eth["reason_text"] == "计划金额低于交易所最小名义额"
    assert "approve_token" not in eth
    reads = len(http.calls)
    assert service.inspect_report(DAY, now=NOW)["plan_id"] == inspection["plan_id"]
    assert len(http.calls) == reads
    assert reader.read_bytes() == original

    from trend_v3.paper_futu import BrokerUnavailable

    offline_home = tmp_path / "offline"
    offline_home.mkdir()
    offline, _, _ = approval_case(offline_home)
    connect = offline.broker_factory

    def unavailable():
        raise BrokerUnavailable("fixture broker offline")

    offline.broker_factory = unavailable
    [blocked] = offline.inspect_report(DAY, now=NOW)["items"]
    assert blocked["state"] == "blocked" and blocked["reason_text"] == "券商连接中断"
    offline.broker_factory = connect
    [waiting] = offline.inspect_report(DAY, now=NOW + timedelta(seconds=59))["items"]
    assert waiting["state"] == "blocked" and waiting.get("approve_token") is None
    [restored] = offline.inspect_report(DAY, now=NOW + timedelta(minutes=1))["items"]
    assert restored["state"] == "actionable" and restored["code"] == "CC.BTCUSDT"


def request_for(item, inspection, action="approve"):
    return {
        "report_date": inspection["report_date"],
        "revision": inspection["revision"],
        "plan_id": inspection["plan_id"],
        "item_id": item["item_id"],
        "action": action,
        "signature": item[f"{action}_token"],
        "issued_at": item["issued_at"],
        "expires_at": item["expires_at"],
    }


def test_disconnected_futu_stock_opening_card_uses_approved_fraction(tmp_path):
    from trend_v3.interactive_notify import _build_feishu_card

    class OfflineOpenD(PlanningOpenD):
        called = False

        def OpenQuoteContext(self, **kwargs):
            self.called = True
            raise OSError("fixture disconnected")

        def OpenSecTradeContext(self, **kwargs):
            self.called = True
            raise OSError("fixture disconnected")

    sdk = OfflineOpenD()
    service, _, _ = approval_case(tmp_path, stock=True, sdk=sdk)
    inspection = service.inspect_report(DAY, now=NOW)
    [stock] = [item for item in inspection["items"] if item["report_code"] == "ABC"]
    assert stock["state"] == "actionable"
    assert stock["approve_token"]
    assert not sdk.called
    plan, _ = service._current(DAY)
    [line] = [line for line in plan["lines"] if line["item"] == stock["item_id"]]
    assert line["approved_fraction"] == "0.02"
    assert {"quantity", "account", "reference_price"}.isdisjoint(line)
    card = _build_feishu_card(
        inspection | {"items": [stock]},
        report_link="",
        window_stage="preopen",
    )
    body = json.dumps(card, ensure_ascii=False)
    assert "账户净资产的 2%" in body
    assert "参考价" not in body
    assert "数量" not in body
    assert "程序暂不提醒平仓" not in body


def test_collected_us_and_hk_etfs_reach_approval_cards_without_futu(
    tmp_path, monkeypatch
):
    from trend_v3.interactive_notify import _build_feishu_card

    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[1] / "report_entry")
    )
    from build_input import freeze_observations

    root, _, _, revision, selection = frozen_bridge(
        tmp_path,
        [("FBTC", "US", "qualified"), ("2800.HK", "HK", "qualified")],
        instrument_names={
            "FBTC": "Fidelity Wise Origin Bitcoin Fund",
            "2800.HK": "盈富基金",
        },
        cutoff_at=NOW,
        products={"FBTC": "ETF", "2800.HK": "ETF"},
    )
    projection = json.loads((revision / "reader-projection.json").read_bytes())
    [group] = projection["long"]
    coverage = {"state": "complete", "instrument_ids": []}
    projection["collection"]["evidence"]["/long/0/coverage"] = {
        "state": "verified",
        "value": coverage,
    }
    for asset in group["direct"]:
        asset.update(direct_verified=True, data_date=test_paper_entry.DATA_DAY)
        coverage["instrument_ids"].append(asset["instrument_id"])
    native = revision / "bridge-fixture-native.json"
    selection.setdefault("sources", {})["bridge-fixture-native"] = native.name
    selection.setdefault("source_sha256", {})["bridge-fixture-native"] = sha256(
        native.read_bytes()
    ).hexdigest()
    save_bridge_fixture(revision, projection, selection)
    private_input(revision, "selection-draft.json", selection)
    component = private_input(
        revision,
        "commissioned-component-scores.json",
        {
            "schema": "private-visual-observations/v1",
            "board_version": projection["board_version"],
            "records": [
                {
                    "state": "verified",
                    "source": "fixture collection frame",
                    "group": group["name"],
                    "direction": "long",
                    "report_date": DAY,
                    "identity": asset["instrument_id"],
                    "data_date": asset["data_date"],
                    "code": asset["code"],
                    "market": asset["market"],
                    "instrument_type": "ETF",
                    "class_page_strength": 85,
                    "class_page_version": "fixture-component-edition",
                }
                for asset in group["direct"]
            ],
        },
    )
    selection["daily_bridge"] = freeze_observations(
        revision,
        projection,
        selection,
        visual_paths=(component,),
    )
    observations = selection["daily_bridge"]["observations"]
    assert {row["code"]: row["state"] for row in observations} == {
        "FBTC": "qualified",
        "2800.HK": "qualified",
    }, [
        (row["code"], row["missing_fields"], row["negative_fields"])
        for row in observations
    ]
    save_bridge_fixture(revision, projection, selection)

    sdk = PlanningOpenD()
    service, _, _ = approval_case(tmp_path, sdk=sdk, root=root)
    inspection = service.inspect_report(DAY)
    assert {
        item["code"] for item in inspection["items"] if item.get("approve_token")
    } == {
        "US.FBTC",
        "HK.02800",
    }
    card = _build_feishu_card(inspection, report_link="", window_stage="execution")
    assert json.dumps(card, ensure_ascii=False).count("程序暂不提醒平仓") == 2
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


def test_proportional_click_reissues_only_known_unsent_and_sizes_when_clicked(tmp_path):
    class QuoteChangingOpenD(PlanningOpenD):
        price = None
        database = None

        def get_market_snapshot(self, **kwargs):
            status, rows = super().get_market_snapshot(**kwargs)
            return status, [row | {"last_price": self.price} for row in rows]

        def place_order(self, **kwargs):
            with connect(self.database) as ledger:
                reservation = ledger.execute(
                    "SELECT state, quantity FROM attempts WHERE token=?",
                    (kwargs["remark"],),
                ).fetchone()
                assert reservation == ("unknown", "50")
            return super().place_order(**kwargs)

    sdk = QuoteChangingOpenD()
    service, _, _ = approval_case(tmp_path, stock=True, sdk=sdk)
    sdk.database = service.database
    inspection = service.inspect_report(DAY, now=NOW)
    [stock] = [item for item in inspection["items"] if item["report_code"] == "ABC"]
    first = request_for(stock, inspection)
    result = service.decide(**first, now=NOW)
    assert result["item"]["reason"] == "reference_price_unverified"
    assert sdk.writes == []
    second = request_for(result["item"], inspection)
    assert second["signature"] != first["signature"]

    result = service.decide(**second, now=NOW)
    assert result["item"]["reason"] == "reference_price_unverified"
    third = request_for(result["item"], inspection)
    assert len({first["signature"], second["signature"], third["signature"]}) == 3
    assert sdk.writes == []

    sdk.price = "40"
    restarted = type(service)(
        service.config,
        service.signer,
        broker_factory=service.broker_factory,
        clock=lambda: NOW,
    )
    assert restarted.decide(**first, now=NOW)["idempotent"]
    assert restarted.decide(**second, now=NOW)["idempotent"]
    assert sdk.writes == []
    accepted = restarted.decide(**third, now=NOW)["item"]
    assert accepted["quantity"] == 50
    assert accepted["state"] == "active"
    assert restarted.decide(**third, now=NOW)["idempotent"]
    [order] = sdk.writes
    assert (order["code"], order["qty"], order["trd_side"]) == ("US.ABC", 50, "BUY")


@pytest.mark.parametrize(
    ("result", "state_text", "reason_text"),
    [
        ("FAILED", "富途拒单", "富途提示资金不足"),
        ("SUBMIT_FAILED", "富途拒单", "富途提示资金不足"),
        ("TIMEOUT", "结果待核", "富途提示资金不足"),
        ("timeout-wrong-identity", "结果待核", "富途未说明可识别的原因"),
        ("timeout-query", "结果待核", "富途提示资金不足"),
        ("error-only", "结果待核", "富途提示不能做空"),
        ("id-only", "结果待核", "富途未说明可识别的原因"),
        ("blank-query", "结果待核", "富途提示资金不足"),
        ("wrong-identity", "结果待核", "富途未说明可识别的原因"),
        ("failed-with-fill", "结果待核", "富途未说明可识别的原因"),
    ],
)
def test_proportional_order_result_requires_matching_zero_fill_rejection(
    tmp_path,
    result,
    state_text,
    reason_text,
):
    class RejectedOpenD(PlanningOpenD):
        def place_order(self, **order):
            self.writes.append(order)
            if result == "error-only":
                return -1, "不能做空\naccount fixture-private"
            if result == "timeout-query":
                return -1, "fixture lost response"
            if result == "id-only":
                return 0, [{"order_id": "paper-a"}]
            fields = {key: val for key, val in order.items() if key != "acc_id"}
            if result == "blank-query":
                blank = dict.fromkeys(fields | {"order_status": None}, float("nan"))
                return 0, [blank | {"order_id": "paper-a", "trd_env": "SIMULATE"}]
            return 0, [
                fields
                | ({"acc_id": 43} if result.endswith("wrong-identity") else {})
                | {
                    "order_id": "paper-a",
                    "order_status": "FAILED"
                    if result in {"wrong-identity", "failed-with-fill"}
                    else "TIMEOUT" if result == "timeout-wrong-identity" else result,
                    "dealt_qty": 1 if result == "failed-with-fill" else 0,
                    "last_err_msg": "资金不足\naccount fixture-private",
                }
            ]

    sdk = RejectedOpenD()
    service, _, _ = approval_case(tmp_path, stock=True, sdk=sdk)
    inspection = service.inspect_report(DAY, now=NOW)
    stock = next(item for item in inspection["items"] if item["report_code"] == "ABC")
    request = request_for(stock, inspection)
    item = service.decide(**request, now=NOW)["item"]
    if result in {"timeout-query", "blank-query"}:
        fields = {key: val for key, val in sdk.writes[0].items() if key != "acc_id"}
        sdk.history = [fields | {
            "order_id": "paper-a", "order_status": "TIMEOUT", "dealt_qty": 0,
            "last_err_msg": "资金不足\naccount fixture-private",
        }]
        assert service.reconcile_active_orders(DAY, now=NOW)
        item = next(row for row in service.inspect_report(DAY, now=NOW)["items"]
                    if row["report_code"] == "ABC")
    assert item["state_text"] == state_text
    assert item["reason_text"] == reason_text
    receipt_query = "SELECT state, order_id FROM attempts"
    with closing(connect(service.database)) as ledger:
        (receipt,) = ledger.execute(receipt_query).fetchall()
    if result in {"TIMEOUT", "timeout-query", "blank-query"}:
        assert receipt == ("unknown", "paper-a")
    if result == "timeout-wrong-identity":
        assert receipt == ("unknown", None)
    assert "fixture-private" not in str(item)
    assert b"fixture-private" not in service.database.read_bytes()
    assert "approve_token" not in item
    assert service.decide(**request, now=NOW)["idempotent"]
    if result == "blank-query":
        filled = sdk.history[0] | {
            "order_status": "FILLED_ALL", "dealt_qty": 100, "dealt_avg_price": "20",
        }
        for order_id, state in [("paper-b", "unknown"), ("paper-a", "filled")]:
            sdk.history = [filled | {"order_id": order_id}]
            close = datetime.fromisoformat(stock["closes_at"])
            service.reconcile_active_orders(DAY, now=close)
            with closing(connect(service.database)) as ledger:
                assert ledger.execute(receipt_query).fetchone() == (state, "paper-a")
    assert len(sdk.writes) == 1


def proportional_stock_case(tmp_path, sdk, codes=("ABC",), *, direction="long"):
    root, *_ = frozen_bridge(
        tmp_path,
        [(code, "US", "qualified") for code in codes],
        cutoff_at=NOW,
        direction=direction,
    )
    service, _, _ = approval_case(tmp_path, sdk=sdk, root=root)
    inspection = service.inspect_report(DAY)
    items = {item["report_code"]: item for item in inspection["items"]}
    return service, inspection, items


def external_stock_order(
    *, code="US.OLD", currency="USD", side="SELL", qty=100, price="0", **fields,
):
    return {
        "code": code, "currency": currency, "trd_side": side, "qty": qty,
        "price": price, "dealt_qty": 0, "order_id": "external",
        "order_status": "SUBMITTED", **fields,
    }


def seed_pending_stock_attempt(
    service, *, market="US", code="US.OLD", currency="USD",
    action="entry", qty=100, verified=True, settled=False, unknown=False,
    alias=None, account_id=None,
):
    from trend_v3.paper_futu import FutuPaperBroker

    alias = alias or f"paper-{market.lower()}"
    identity = FutuPaperBroker.account_identity({
        "id": account_id or (42 if market == "US" else 43), "trade_market": market,
    })
    plan, _ = service._current(DAY)
    line = plan["lines"][0].copy()
    line.pop("approved_fraction", None)
    line.update({
        "account": alias, "account_identity": identity, "market": market,
        "code": code, "currency": currency, "action": action, "quantity": qty,
        "reference_price": "20", "multiplier": "1", "lot": 1,
    })
    if settled:
        line["closes_at"] = "2026-11-23T16:00:00+08:00"
    scope = {alias: {
        "market": market, "category": "securities", "currency": currency,
        "identity": identity if verified else "unverified", "multipliers": {},
    }}
    token, order_id = "TV3" + "a" * 25, "existing-program-order"
    state = "filled" if settled else "unknown" if unknown else "active"
    with transaction(service.database) as store:
        store.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            ("prior", "2026-11-23", json.dumps(plan | {
                "lines": [line], "account_scope": scope,
            }), NOW.isoformat()),
        )
        store.execute(
            """INSERT INTO attempts
               (token, economic_key, plan, item, quantity, number, state,
                order_id, filled)
               VALUES (?, ?, 'prior', ?, ?, 1, ?, ?, ?)""",
            (
                token, "fixture-prior-order", line["item"], str(qty),
                state, None if unknown else order_id,
                str(qty) if settled else None,
            ),
        )
    return {"remark": token, "order_id": order_id}


@pytest.mark.parametrize(("sibling", "composite"), [
    ("manual-sell", False), ("unavailable", True),
    ("absent", False), ("unverified", False), ("unverified-settled", False),
])
def test_stock_approval_reads_only_target_account(tmp_path, sibling, composite):
    from trend_v3.paper_broker import CompositePaperBroker, futu_route

    class OtherMarketSDK(test_paper_entry.ZeroValueUSOpenD):
        def get_acc_list(self):
            status, rows = super().get_acc_list()
            if sibling in {"absent", "unverified", "unverified-settled"}:
                return status, rows[:1]
            return status, [rows[0], rows[1] | {"trdmarket_auth": ["HK"]}]

        def accinfo_query(self, **params):
            status, rows = super().accinfo_query(**params)
            if params["acc_id"] == 43:
                if sibling == "unavailable":
                    return -1, "synthetic outside account unavailable"
                rows = [row | {"currency": "HKD"} for row in rows]
            return status, rows

        def order_list_query(self, **params):
            rows = [
                external_stock_order(code="HK.00005", currency="HKD"),
            ] if params["acc_id"] == 43 else []
            return self.query("orders", params, rows)

    sdk = OtherMarketSDK()
    sdk.positions = []
    root, _, at, _, _ = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")],
    )
    service = test_paper_entry.interactive_cash_bridge(tmp_path, root, sdk, lambda: at)
    if composite:
        futu_factory = service.broker_factory
        service.broker_factory = lambda: CompositePaperBroker(
            [futu_route(futu_factory())],
        )
    inspection = service.inspect_report(DAY)
    [item] = inspection["items"]
    if sibling in {"absent", "unverified", "unverified-settled"}:
        seed_pending_stock_attempt(
            service, market="HK", code="HK.00005", currency="HKD",
            verified=sibling == "absent", settled=sibling == "unverified-settled",
        )
    request = request_for(item, inspection)
    decided = service.decide(**request)["item"]
    if sibling == "unverified":
        assert decided["reason"] == "portfolio_account_unverified"
        assert decided["state"] == "actionable" and sdk.writes == []
    else:
        assert (decided["state"], decided["quantity"]) == ("active", 100)
        [order] = sdk.writes
        assert (order["code"], order["qty"], order["acc_id"]) == ("SH.600001", 100, 42)
        assert service.decide(**request)["idempotent"] and sdk.writes == [order]
    assert {params["acc_id"] for _, params in sdk.calls} == {42}


@pytest.mark.parametrize(
    "same_identity", [True, False], ids=["renamed", "reused-alias"],
)
def test_stock_approval_classifies_historical_order_by_account_identity(
    tmp_path, same_identity,
):
    sdk = PlanningOpenD()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    if same_identity:
        seed_pending_stock_attempt(service, alias="previous-paper-us", unknown=True)
    else:
        seed_pending_stock_attempt(service, account_id=43, unknown=True)
    item = service.decide(**request_for(items["ABC"], inspection))["item"]
    if same_identity:
        assert item["reason"] == "portfolio_account_unverified"
        assert item["state"] == "actionable" and sdk.writes == []
    else:
        assert (item["state"], item["quantity"]) == ("active", 100)
        [order] = sdk.writes
        assert (order["code"], order["qty"], order["acc_id"]) == ("US.ABC", 100, 42)


class ClosingStockSDK(PlanningOpenD):
    def __init__(self, *, side="LONG", value="98600", cash="1700"):
        super().__init__()
        self.cash = cash
        self.pending = []
        self.positions = [{
            "acc_id": 42, "code": "US.OLD", "currency": "USD", "qty": 100,
            "market_val": value, "position_side": side,
        }]

    def accinfo_query(self, **params):
        status, rows = super().accinfo_query(**params)
        return status, [row | {"available_funds": self.cash} for row in rows]

    def order_list_query(self, **params):
        return self.query("orders", params, self.pending)


@pytest.mark.parametrize(("kind", "position", "side", "price", "cash", "expected"), [
    ("control", "LONG", "SELL", "10", "1700", 70),
    ("manual-market", "LONG", "SELL", "0", "1700", 70),
    ("manual-limit", "LONG", "SELL", "10", "1700", 70),
    ("program-market", "LONG", "SELL", "0", "1700", 70),
    ("program-limit", "LONG", "SELL", "10", "1700", 70),
    ("buy-to-close", "SHORT", "BUY", "10", "1700", 70),
    ("buy-back", "SHORT", "BUY_BACK", "10", "1700", 70),
    ("cash-limit", "LONG", "SELL", "10", "600", 30),
])
def test_closing_order_does_not_reduce_other_stock_size(
    tmp_path, kind, position, side, price, cash, expected,
):
    sdk = ClosingStockSDK(side=position, cash=cash)
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    if kind != "control":
        fields = (
            seed_pending_stock_attempt(service, action="exit-long")
            if kind.startswith("program") else {"remark": "manual-note"}
        )
        sdk.pending = [external_stock_order(side=side, price=price, **fields)]
    result = service.decide(**request_for(items["ABC"], inspection))["item"]
    assert (result["state"], result.get("quantity")) == ("active", expected)
    [order] = sdk.writes
    assert (order["code"], order["qty"], order["trd_side"]) == (
        "US.ABC", expected, "BUY",
    )


@pytest.mark.parametrize(("program_qty", "manual_qty", "blocked"), [
    (100, 60, True), (40, 60, False), (100, None, False),
])
def test_closing_budget_includes_program_order_missing_from_snapshot(
    tmp_path, program_qty, manual_qty, blocked,
):
    sdk = ClosingStockSDK()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    seed_pending_stock_attempt(
        service, action="exit-long", qty=program_qty, unknown=True,
    )
    if manual_qty is not None:
        sdk.pending = [external_stock_order(qty=manual_qty)]
    item = service.decide(**request_for(items["ABC"], inspection))["item"]
    if blocked:
        assert item["reason"] == "portfolio_exposure_unverified"
        assert item["reason_text"] == "美股账户：US.OLD 的程序委托记录对不上"
        assert item["state"] == "actionable" and sdk.writes == []
    else:
        assert (item["state"], item["quantity"]) == ("active", 70)
        [order] = sdk.writes
        assert (order["code"], order["qty"]) == ("US.ABC", 70)


@pytest.mark.parametrize(
    "reverse", [False, True], ids=["unknown-first", "active-first"],
)
@pytest.mark.parametrize(("unknown_price", "active_price"), [
    ("0", "0"), ("0", "1"), ("1", "0"),
], ids=["market", "priced-active", "priced-unknown"])
def test_duplicate_closing_order_in_snapshot_blocks_stock(
    tmp_path, unknown_price, active_price, reverse,
):
    sdk = ClosingStockSDK()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    fields = seed_pending_stock_attempt(service, action="exit-long")
    sdk.pending = [
        external_stock_order(
            qty=60, price=unknown_price, order_status="TIMEOUT", **fields,
        ),
        external_stock_order(qty=40, price=active_price, **fields),
    ]
    if reverse:
        sdk.pending.reverse()
    item = service.decide(**request_for(items["ABC"], inspection))["item"]
    assert item["reason"] == "portfolio_exposure_unverified"
    assert item["reason_text"] == "美股账户：US.OLD 的程序委托记录对不上"
    assert sdk.writes == []


@pytest.mark.parametrize("case", [
    "manual-total", "manual-and-program-total", "unknown-counts-in-total",
    "buy-and-buy-back-total",
    "empty-position", "missing-position-side", "missing-order-side",
    "unknown-state", "sell-short", "program-quantity", "program-token", "program-id",
    "program-unmatched",
])
def test_unverified_closing_orders_still_block_other_stock(tmp_path, case):
    sdk = ClosingStockSDK()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    order = external_stock_order(qty=60)
    if case == "empty-position":
        sdk.positions = []
    if case == "missing-position-side":
        sdk.positions[0].pop("position_side")
    if case == "missing-order-side":
        order.pop("trd_side")
    if case == "unknown-state":
        order["order_status"] = "TIMEOUT"
    if case == "sell-short":
        order["trd_side"] = "SELL_SHORT"
    sdk.pending = [order]
    if case in {"manual-total", "manual-and-program-total", "unknown-counts-in-total"}:
        fields = {"order_id": "larger-other"}
        if case == "manual-and-program-total":
            fields = seed_pending_stock_attempt(service, action="exit-long", qty=60)
        if case == "unknown-counts-in-total":
            fields["order_status"] = "TIMEOUT"
        # Classifying only the first order would let this priced order through.
        sdk.pending.append(external_stock_order(qty=60, price="1", **fields))
    if case == "buy-and-buy-back-total":
        sdk.positions[0]["position_side"] = "SHORT"
        order["trd_side"] = "BUY_BACK"
        sdk.pending.append(external_stock_order(
            side="BUY", qty=60, price="1", order_id="other-buy",
        ))
    if case.startswith("program-"):
        order.update(seed_pending_stock_attempt(
            service, action="exit-long", qty=40 if case == "program-quantity" else 60,
        ))
        if case == "program-token":
            order["remark"] = "wrong-program-token"
        if case == "program-id":
            order["order_id"] = "wrong-program-id"
        if case == "program-unmatched":
            order.update(remark="TV3" + "b" * 25, order_id="other-program-id")
    result = service.decide(**request_for(items["ABC"], inspection))["item"]
    assert result["reason"] == "portfolio_exposure_unverified"
    assert result["state"] == "actionable" and result["approve_token"]
    assert sdk.writes == []


def test_closing_stock_order_still_blocks_reopening_the_same_symbol(tmp_path):
    sdk = ClosingStockSDK()
    sdk.pending = [external_stock_order(price="10")]
    service, inspection, items = proportional_stock_case(tmp_path, sdk, ("OLD",))
    result = service.decide(**request_for(items["OLD"], inspection))["item"]
    assert result["reason"] == "instrument_working_order"
    assert result["state"] == "actionable" and sdk.writes == []


@pytest.mark.parametrize(("case", "expected"), [
    ("holding", "美股账户：US.OLD 的持仓市值读不到"),
    ("holding-quantity", "美股账户：US.OLD 的持仓市值读不到"),
    ("price", "美股账户：US.OLD 有未成交委托没有价格，算不出占用金额"),
    ("quantity", "美股账户：US.OLD 有未成交委托的数量读不到"),
    ("program", "美股账户：US.OLD 的程序委托记录对不上"),
    ("placed-exit", "美股账户：程序委托记录对不上"),
    ("unavailable", "美股账户：模拟账户当前不可用"),
    ("unsafe-code", "美股账户：有未成交委托没有价格，算不出占用金额"),
])
def test_stock_approval_explains_target_account_failure(
    tmp_path, case, expected,
):
    from test_interactive_notify import CardHTTP, make_notifier

    from trend_v3.interactive_notify import _build_feishu_card

    sdk = ClosingStockSDK(value=None if case == "holding" else "98600")
    if case == "holding-quantity":
        sdk.positions[0].pop("qty")
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    if case in {"price", "quantity", "program", "unsafe-code"}:
        fields = (
            seed_pending_stock_attempt(service, action="exit-long", qty=40)
            if case == "program" else {}
        )
        sdk.pending = [external_stock_order(
            code="US.<private-sdk-error>" if case == "unsafe-code" else "US.OLD",
            side="BUY" if case != "program" else "SELL",
            qty=None if case == "quantity" else 60, **fields,
        )]
    elif case == "placed-exit":
        seed_pending_stock_attempt(service, action="exit-long")
        with transaction(service.database) as store:
            store.execute("UPDATE plans SET report_day=? WHERE id='prior'", (DAY,))
            store.execute(
                "UPDATE attempts SET item='fixture-missing' WHERE plan='prior'",
            )
    elif case == "unavailable":
        sdk.accinfo_query = lambda **_: (-1, "private-sdk-error")
    request = request_for(items["ABC"], inspection)
    result = service.decide(**request)["item"]
    reason = ("paper_account_unavailable" if case == "unavailable"
              else "portfolio_exposure_unverified")
    assert result["reason"] == reason and result["state"] == "actionable"
    assert result["approve_token"] != request["signature"] and sdk.writes == []
    message = result["reason_text"]
    assert message == expected
    latest = service.inspect_report(DAY)
    card = _build_feishu_card(latest, report_link="", window_stage="execution")
    assert message in json.dumps(card, ensure_ascii=False)
    feishu = CardHTTP()
    notifier = make_notifier(tmp_path, feishu, request_json=feishu.request)
    notifier.notify_orders(latest, now=NOW)
    [notice] = feishu.messages
    assert "没有下单成功" in notice["content"] and message in notice["content"]
    assert "US.ABC" in notice["content"]


@pytest.mark.parametrize("seam", ["placed_exit_codes", "portfolio"])
def test_stock_approval_keeps_unexpected_exceptions_visible(
    tmp_path, monkeypatch, seam,
):
    from trend_v3 import paper_entry

    sdk = PlanningOpenD()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)

    def malformed_state(*args, **kwargs):
        raise KeyError("fixture malformed ledger")

    owner = paper_entry.PaperEntry if seam == "portfolio" else paper_entry
    monkeypatch.setattr(owner, seam, malformed_state)
    with pytest.raises(KeyError, match="fixture malformed ledger"):
        service.decide(**request_for(items["ABC"], inspection))
    assert sdk.writes == []


def test_submit_failed_market_order_does_not_block_next_stock(tmp_path):
    class RejectedOpenD(PlanningOpenD):
        def place_order(self, **order):
            if self.writes:
                return super().place_order(**order)
            self.writes.append(order)
            self.rejected = order | {
                "order_id": "rejected-a", "order_status": "SUBMIT_FAILED",
                "dealt_qty": 0, "last_err_msg": "资金不足",
            }
            return 0, [self.rejected]

        def order_list_query(self, **params):
            status, rows = super().order_list_query(**params)
            return status, rows + ([self.rejected] if self.writes else [])

    sdk = RejectedOpenD()
    service, inspection, items = proportional_stock_case(tmp_path, sdk, ("ABC", "XYZ"))
    first = service.decide(**request_for(items["ABC"], inspection))["item"]
    assert first["state_text"] == "富途拒单"
    assert sdk.rejected["price"] == 0
    second = service.decide(**request_for(items["XYZ"], inspection))["item"]
    assert second["state"] == "active"
    assert [(row["code"], row["qty"]) for row in sdk.writes] == [
        ("US.ABC", 100), ("US.XYZ", 100),
    ]


@pytest.mark.parametrize(("status", "cash"), [
    (None, "2000"), ("SUBMITTED", "2000"),
    ("TIMEOUT", "2000"), ("TIMEOUT", "4000"), ("blank", "2000"), ("blank", "4000"),
    ("unmatched", "4000"),
])
def test_pending_stock_cash_reservations(tmp_path, status, cash):
    class UnknownOpenD(PlanningOpenD):
        working = None

        def accinfo_query(self, **params):
            status, rows = super().accinfo_query(**params)
            return status, [row | {"available_funds": cash} for row in rows]

        def place_order(self, **order):
            self.writes.append(order)
            if not status:
                return -1, "lost response"
            if status in {"blank", "unmatched"} and len(self.writes) == 1:
                return 0, [{"order_id": "paper-a", "order_status": float("nan")}]
            return 0, [self.order_list_query()[1][0] | order]

        def order_list_query(self, **params):
            if not status or not self.writes:
                return 0, []
            first = self.writes[0]
            order_status, dealt = self.working or (
                status if status == "SUBMITTED" else "TIMEOUT", 0,
            )
            return 0, [first | {
                "order_status": order_status,
                "remark": "foreign" if status == "unmatched" else first["remark"],
                "order_id": "paper-a", "dealt_qty": dealt, "currency": "USD",
            }]

    sdk = UnknownOpenD()
    service, inspection, items = proportional_stock_case(tmp_path, sdk, ("ABC", "XYZ"))
    request = request_for(items["ABC"], inspection)
    first = service.decide(**request)["item"]
    assert first["state"] == ("active" if status == "SUBMITTED" else "unknown")
    assert "approve_token" not in first and service.decide(**request)["idempotent"]
    second = service.decide(**request_for(items["XYZ"], inspection))["item"]
    if status == "unmatched":
        assert second["reason"] == "portfolio_exposure_unverified"
        assert len(sdk.writes) == 1
    elif status == "SUBMITTED" or cash == "4000":
        assert second["quantity"] == 100
        assert [row["code"] for row in sdk.writes] == ["US.ABC", "US.XYZ"]
    else:
        assert second["reason"] == "approved_size_exceeds_available_funds"
        assert second["state"] == "actionable" and len(sdk.writes) == 1
    if (status, cash) == ("blank", "2000"):
        plan, _ = service._current(DAY)
        line = plan["lines"][0]
        with (
            service._live({"date": DAY}, DAY) as entry,
            transaction(service.database) as db,
        ):
            _, sized = execution_line(db, plan, line, entry.attempt(db, line))
            close = datetime.fromisoformat(line["closes_at"])
            before = entry.portfolio(db, close - timedelta(seconds=1))
            after = entry.portfolio(db, close)
            account = sized["account"]
            assert before.cash[account] == 0 and before.quantity(sized)[0] == 0
            assert (after.cash[account], after.gross[account]) == (2000, 0)
            assert after.quantity(sized | {"code": "US.XYZ"}) == (100, None)
            pending = (0, "instrument_order_reconciliation_pending")
            tomorrow = close + timedelta(days=1)
            fresh = sized | {"session_date": tomorrow.date().isoformat()}
            assert entry.attempt(db, fresh) is None
            for broker_status, filled, gross in [
                ("SUBMITTED", 0, 2000), ("FILLED_PART", 40, 1200),
            ]:
                sdk.working = broker_status, filled
                working = entry.portfolio(db, tomorrow)
                assert working.gross[account] == gross and working.cash[account] == 2000
                assert working.quantity(fresh) == (0, "instrument_working_order")
            assert after.quantity(sized) == pending
            sdk.order_list_query = lambda **_: (0, [])
            assert entry.portfolio(db, tomorrow).quantity(fresh) == pending
            assert entry.attempt(db, line)["state"] == "unknown"
            assert len(sdk.writes) == 1


@pytest.mark.parametrize("reply_type", ["approve", "retry"])
def test_text_cannot_authorize_proportional_stock(tmp_path, reply_type):
    from trend_v3.paper_authority import reply_from_text
    from trend_v3.paper_entry import PaperEntry

    sdk = PlanningOpenD()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    plan, _ = service._current(DAY)
    scope = service._plan_scope(DAY, plan, target_revision=plan["report_version"])
    item = items["ABC"]["item_id"]
    content = f"模拟批准 {plan['id']} {item}"
    if reply_type == "retry":
        content = f"模拟重试 {plan['id']} {item} 100 TV3{'1' * 25}"
    reply = reply_from_text(content, plan, scope, "fixture-text", NOW, NOW)
    entry = PaperEntry(
        service.database,
        service._entry(scope, DAY).broker,
        scope,
        verify_reply=lambda candidate: candidate == reply,
    )
    result = entry.record_reply(inspection["plan_id"], reply, now=NOW)
    assert result["recorded"] is False
    assert result["reason_text"] == "请在飞书卡片上点同意"
    with closing(connect(service.database)) as ledger:
        assert ledger.execute("SELECT COUNT(*) FROM approvals").fetchone() == (0,)
        assert ledger.execute("SELECT COUNT(*) FROM attempts").fetchone() == (0,)
    assert sdk.writes == []


def test_text_confirm_all_in_mixed_plan_only_authorizes_text_items(tmp_path):
    from trend_v3.paper_authority import reply_from_text
    from trend_v3.paper_entry import PaperEntry
    from trend_v3.paper_store import readonly_store

    sdk = PlanningOpenD()
    service, _, _ = approval_case(tmp_path, stock=True, sdk=sdk)
    inspection = service.inspect_report(DAY)
    plan, _ = service._current(DAY)
    scope = service._plan_scope(DAY, plan, target_revision=plan["report_version"])
    [crypto] = [line["item"] for line in plan["lines"] if line["product"] == "crypto"]
    assert any("approved_fraction" in line for line in plan["lines"])
    reply = reply_from_text(
        f"模拟批准 {plan['id']} 全部", plan, scope, "fixture-mixed-text", NOW, NOW,
    )
    assert [row["item"] for row in reply["items"]] == [crypto]
    reply["late_timing_disclosed"] = True
    entry = PaperEntry(
        service.database, service._entry(scope, DAY).broker, scope,
        verify_reply=lambda candidate: candidate == reply,
    )
    assert entry.record_reply(inspection["plan_id"], reply, now=NOW)["recorded"]
    with readonly_store(service.database) as db:
        assert [row[0] for row in db.execute("SELECT item FROM approvals")] == [crypto]
    assert sdk.writes == []


@pytest.mark.parametrize("blocker", ["long-position", "working-order", "unknown-order"])
def test_stock_short_does_not_sell_when_same_symbol_is_already_busy(tmp_path, blocker):
    class BusySDK(PlanningOpenD):
        def order_list_query(self, **params):
            if blocker == "working-order":
                return 0, [
                    {
                        "code": "US.ABC",
                        "currency": "USD",
                        "qty": 1,
                        "dealt_qty": 0,
                        "price": "20",
                        "order_id": "external",
                        "order_status": "SUBMITTED",
                    }
                ]
            return super().order_list_query(**params)

        def place_order(self, **order):
            self.writes.append(order)
            return -1, "fixture lost response"

    sdk = BusySDK()
    if blocker == "long-position":
        sdk.positions = [
            {
                "acc_id": 42,
                "code": "US.ABC",
                "currency": "USD",
                "qty": 1,
                "market_val": "0",
                "position_side": "LONG",
            }
        ]
    service, inspection, items = proportional_stock_case(
        tmp_path, sdk, direction="short"
    )
    request = request_for(items["ABC"], inspection)
    if blocker == "unknown-order":
        # Carry a prior-day unknown order across the next day's plan. That avoids
        # exercising only the same click's replay check.
        with closing(connect(service.database)) as ledger:
            current_id = inspection["plan_id"]
            body, created = ledger.execute(
                "SELECT body, created FROM plans WHERE id=?",
                (current_id,),
            ).fetchone()
            prior = json.loads(body)
            [line] = prior["lines"]
            line.update(
                account="paper-us",
                lot=1,
                multiplier="1",
                reference_price="20",
                quantity=100,
                session_date="2026-11-23",
            )
            line.pop("approved_fraction")
            from trend_v3.paper_entry import PaperEntry
            from trend_v3.paper_futu import FutuPaperBroker

            line["account_identity"] = FutuPaperBroker.account_identity(
                {
                    "id": 42,
                    "trade_market": "US",
                }
            )
            ledger.execute(
                "INSERT INTO plans VALUES (?, ?, ?, ?)",
                ("prior", "2026-11-23", json.dumps(prior), created),
            )
            ledger.execute(
                """INSERT INTO attempts
                (token, economic_key, plan, item, quantity, number, state, reason)
                VALUES (?, ?, 'prior', ?, '100', 1, 'unknown', 'broker_timeout')""",
                ("prior-token", PaperEntry.economic_key(line), line["item"]),
            )
            ledger.commit()
    item = service.decide(**request)["item"]
    expected = {
        "long-position": "instrument_position",
        "working-order": "instrument_working_order",
        "unknown-order": "instrument_order_reconciliation_pending",
    }
    assert item["reason"] == expected[blocker]
    assert item["reason_text"]
    assert item["approve_token"] != request["signature"]
    assert sdk.writes == []


def test_simultaneous_stock_clicks_cannot_both_spend_same_cash(tmp_path):
    class LimitedCashSDK(PlanningOpenD):
        def accinfo_query(self, **params):
            status, rows = super().accinfo_query(**params)
            return status, [row | {"available_funds": "2000"} for row in rows]

    sdk = LimitedCashSDK()
    service, inspection, items = proportional_stock_case(tmp_path, sdk, ("ABC", "XYZ"))
    start = Barrier(2, timeout=5)

    def click(item):
        start.wait()
        return service.decide(**request_for(item, inspection))["item"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(click, item) for item in items.values()]
        by_state = {item["state"]: item for item in (r.result(5) for r in results)}
    [order] = sdk.writes
    assert (by_state["active"]["code"], by_state["active"]["quantity"]) == (
        order["code"],
        100,
    )
    assert by_state["actionable"]["code"] != order["code"]
    assert by_state["actionable"]["reason_text"]


@pytest.mark.parametrize("repeated", [False, True])
def test_stock_approval_rereads_if_ledger_changes_during_broker_read(
    tmp_path, repeated
):
    class ChangingSDK(PlanningOpenD):
        quote_reads = 0

        def get_market_snapshot(self, **params):
            self.quote_reads += 1
            if self.quote_reads == 1 or repeated:
                # A different connection commits while the SDK read is running.
                with closing(connect(service.database, timeout=1)) as ledger:
                    ledger.execute(
                        "INSERT INTO positions VALUES (?, '{}')",
                        (f"fixture-change-{self.quote_reads}",),
                    )
                    ledger.commit()
            _, rows = super().get_market_snapshot(**params)
            price = "20" if self.quote_reads == 1 else "50"
            return 0, [row | {"last_price": price} for row in rows]

    sdk = ChangingSDK()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    item = service.decide(**request_for(items["ABC"], inspection))["item"]
    if repeated:
        assert sdk.quote_reads == 3
        assert item["reason"] == "approval_ledger_changed"
        assert item["reason_text"] and sdk.writes == []
    else:
        assert sdk.quote_reads == 2
        [order] = sdk.writes
        assert (item["quantity"], order["qty"]) == (40, 40)


@pytest.mark.parametrize("where", ["before-send", "during-send"])
def test_interrupted_stock_approval_is_unknown_after_restart(
    tmp_path, monkeypatch, where
):
    from trend_v3.paper_entry import PaperEntry

    class Interrupted(BaseException):
        pass

    class InterruptedSDK(PlanningOpenD):
        def place_order(self, **order):
            self.writes.append(order)
            raise Interrupted

    sdk = InterruptedSDK()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    request = request_for(items["ABC"], inspection)

    def interrupted(*args, **kwargs):
        raise Interrupted

    with monkeypatch.context() as scoped:
        if where == "before-send":
            scoped.setattr(PaperEntry, "send", interrupted)
        with pytest.raises(Interrupted):
            service.decide(**request)
    restarted = type(service)(
        service.config,
        service.signer,
        broker_factory=service.broker_factory,
        clock=lambda: NOW,
    )
    [item] = restarted.inspect_report(DAY)["items"]
    assert item["state_text"] == "结果待核"
    assert "approve_token" not in item
    assert restarted.decide(**request)["idempotent"]
    assert len(sdk.writes) == (where == "during-send")


def test_late_stock_quote_cannot_write_after_deadline(tmp_path, monkeypatch):
    from trend_v3 import paper_approval

    entered, release, closed = Event(), Event(), Event()

    class StalledSDK(PlanningOpenD):
        def get_market_snapshot(self, **params):
            entered.set()
            assert release.wait(5)
            return super().get_market_snapshot(**params)

        def close(self):
            if entered.is_set():
                closed.set()

    sdk = StalledSDK()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    request = request_for(items["ABC"], inspection)
    monkeypatch.setattr(paper_approval, "APPROVAL_READ_SECONDS", 0.3)
    with ThreadPoolExecutor(max_workers=1) as pool:
        clicking = pool.submit(service.decide, **request)
        try:
            assert entered.wait(3)
            with closing(connect(service.database, timeout=0.2)) as ledger:
                ledger.execute("INSERT INTO positions VALUES ('other-writer', '{}')")
                ledger.commit()
            item = clicking.result(3)["item"]
            assert item["reason"] == "approval_read_timeout"
            assert item["approve_token"] != request["signature"]
            assert sdk.writes == []
        finally:
            release.set()
    assert closed.wait(3)
    assert sdk.writes == []
    with closing(connect(service.database)) as ledger:
        assert ledger.execute("SELECT COUNT(*) FROM attempts").fetchone() == (0,)


@pytest.mark.parametrize(("message", "reason"), [
    ("不支持市价单", "market_order_unsupported"),
    ("市价单提交超时，暂不支持查询", "futu_reason_unavailable"),
    ("市价单：该股票不支持卖空", "futu_cannot_short"),
])
def test_stock_market_order_refusal_ends_round_without_a_second_order(
    tmp_path, message, reason,
):
    from trend_v3.interactive_notify import _build_feishu_card

    class RefusingSDK(PlanningOpenD):
        def place_order(self, **order):
            self.writes.append(order)
            return -1, message

    sdk = RefusingSDK()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    request = request_for(items["ABC"], inspection)
    item = service.decide(**request)["item"]
    assert (item["state"], item["reason"]) == ("unknown", reason)
    assert item["submitted_at"] and not {"approve_token", "deny_token"} & item.keys()
    card = _build_feishu_card(
        service.inspect_report(DAY), report_link="", window_stage="execution",
    )
    assert "结果待核" in str(card) and item["reason_text"] in str(card)
    assert service.decide(**request)["idempotent"]
    assert [order["order_type"] for order in sdk.writes] == ["MARKET"]
    with closing(connect(service.database)) as ledger:
        assert ledger.execute("SELECT state, reason FROM attempts").fetchall() == [
            ("unknown", reason),
        ]


def test_preopen_stock_short_uses_latest_price_and_sell_direction(tmp_path):
    from trend_v3.interactive_notify import _build_feishu_card

    class PreopenSDK(PlanningOpenD):
        account_reads = 0

        def get_acc_list(self):
            self.account_reads += 1
            return super().get_acc_list()

        def get_market_state(self, *, code_list):
            return 0, [{"code": code_list[0], "market_state": "CLOSED"}]

        def get_market_snapshot(self, **params):
            status, rows = super().get_market_snapshot(**params)
            return status, [row | {"last_price": "40"} for row in rows]

        def place_order(self, **order):
            self.account_reads_at_order = self.account_reads
            return super().place_order(**order)

    sdk = PreopenSDK()
    service, inspection, items = proportional_stock_case(
        tmp_path, sdk, direction="short"
    )
    assert items["ABC"]["state"] == "actionable" and items["ABC"]["is_preopen"]
    card = _build_feishu_card(inspection, report_link="", window_stage="execution")
    assert "程序暂不提醒平仓" in json.dumps(card, ensure_ascii=False)
    assert sdk.writes == []
    stock = service.decide(**request_for(items["ABC"], inspection))["item"]
    [order] = sdk.writes
    assert (order["qty"], order["trd_side"], stock["state"]) == (50, "SELL", "active")
    assert sdk.account_reads_at_order == 1


def test_two_identical_stock_failures_replace_feishu_buttons(tmp_path):
    from test_interactive_notify import CardHTTP, make_notifier

    class MissingQuote(PlanningOpenD):
        def get_market_snapshot(self, **params):
            return 0, []

    def approve_signatures(card):
        if isinstance(card, list):
            return [value for entry in card for value in approve_signatures(entry)]
        if not isinstance(card, dict):
            return []
        if card.get("action") == "approve" and "signature" in card:
            return [card["signature"]]
        return [value for entry in card.values() for value in approve_signatures(entry)]

    sdk = MissingQuote()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    feishu = CardHTTP()
    notifier = make_notifier(tmp_path, feishu, request_json=feishu.request)
    assert notifier.notify_if_needed(inspection, now=NOW) == "om_1"
    [first] = approve_signatures(json.loads(feishu.messages[0]["content"]))
    request = request_for(items["ABC"], inspection)
    assert request["signature"] == first
    for count in (1, 2):
        failed = service.decide(**request)["item"]
        assert failed["reason"] == "reference_price_unverified"
        latest = service.inspect_report(DAY)
        notifier.notify_if_needed(latest, now=NOW)
        assert len(feishu.patches) == count
        message, card = feishu.patches[-1]
        [signature] = approve_signatures(card)
        assert message == "om_1" and signature == failed["approve_token"]
        assert signature != request["signature"]
        request = request_for(failed, latest)
    assert sdk.writes == []


@pytest.mark.parametrize("ack", ["id-only", "error-only"])
@pytest.mark.parametrize(
    "receipt", ["SUBMITTED", "FILLED_PART", "FILLED_ALL", "SUBMIT_FAILED"],
)
def test_stock_readback_after_restart_uses_the_committed_execution_basis(
    tmp_path, ack, receipt,
):
    class DelayedReceiptSDK(PlanningOpenD):
        def place_order(self, **order):
            self.writes.append(order)
            if ack == "id-only":
                return 0, [{"order_id": "stock-attempt"}]
            return -1, "synthetic lost response"

    sdk = DelayedReceiptSDK()
    service, inspection, items = proportional_stock_case(tmp_path, sdk)
    request = request_for(items["ABC"], inspection)
    initial = service.decide(**request)["item"]
    assert initial["state"] == "unknown" and "approve_token" not in initial
    restarted = type(service)(
        service.config, service.signer, broker_factory=service.broker_factory,
        clock=lambda: NOW,
    )
    assert not restarted.reconcile_active_orders(DAY)
    assert restarted.decide(**request)["idempotent"]
    assert not restarted.reconcile_active_orders(DAY)
    [pending] = restarted.inspect_report(DAY)["items"]
    assert pending["state"] == "unknown" and "approve_token" not in pending
    [order] = sdk.writes
    filled = {"FILLED_PART": 40, "FILLED_ALL": 100}.get(receipt, 0)
    sdk.history = [order | {
        "order_id": "stock-attempt", "order_status": receipt, "dealt_qty": filled,
        "dealt_avg_price": "20", "last_err_msg": "资金不足 fixture-private",
    }]
    if filled:
        sdk.positions = [{
            "acc_id": 42, "code": "US.ABC", "currency": "USD", "qty": filled,
            "market_val": str(20 * filled), "nominal_price": "20",
            "cost_price": "20", "cost_price_valid": True, "unrealized_pl": "0",
        }]
    assert restarted.reconcile_active_orders(DAY)
    [result] = restarted.inspect_report(DAY)["items"]
    expected = {
        "SUBMITTED": "active", "FILLED_PART": "active", "FILLED_ALL": "filled",
        "SUBMIT_FAILED": "failed",
    }
    assert result["state"] == expected[receipt]
    assert (result["quantity"], result["filled"], result["order_id"]) == (
        100, str(filled), "stock-attempt",
    )
    assert "approve_token" not in result
    if receipt == "SUBMIT_FAILED":
        assert result["state_text"] == "富途拒单"
        assert result["reason_text"] == "富途提示资金不足"
    elif filled:
        assert result["avg_fill_price"] == "20"
    assert sdk.writes == [order]
    assert b"fixture-private" not in restarted.database.read_bytes()


def test_execution_reader_accepts_existing_schema_without_proportional_basis(tmp_path):
    from trend_v3.kelly_paper_source import read_execution
    from trend_v3.paper_store import transaction

    tmp_path.chmod(0o700)
    database = tmp_path / "state.sqlite3"
    with transaction(database) as store:
        store.execute("DROP TABLE attempt_basis")
        store.execute("INSERT INTO plans VALUES ('fixed', '2026-12-28', '{}', 'date')")
    with read_execution(database) as (store, _):
        assert store.execute("SELECT id FROM plans").fetchone()[0] == "fixed"
        assert not store.execute(
            "SELECT 1 FROM sqlite_schema WHERE name='attempt_basis'"
        ).fetchone()


def test_kelly_checks_proportional_event_and_quantity_in_mixed_plan(tmp_path):
    from dataclasses import replace

    from trend_v3.kelly_paper_source import (
        authorized_attempt,
        execution_snapshot,
        frozen_report,
    )
    from trend_v3.paper_entry import encode, fingerprint
    from trend_v3.paper_store import transaction

    sdk = PlanningOpenD()
    service, inspection, items = proportional_stock_case(
        tmp_path, sdk, codes=("ABC", "XYZ", "MSFT"),
    )
    legacy = request_for(items["ABC"], inspection)
    seed_scheduled_preopen(service, legacy)
    inspection = service.inspect_report(DAY)
    item = next(row for row in inspection["items"] if row["report_code"] == "XYZ")
    assert service.decide(**request_for(item, inspection))["item"]["state"] == "active"
    plan, _ = service._current(DAY)
    fixed = next(line for line in plan["lines"] if line["code"] == "US.ABC")
    fixed = fixed | {"code": "US.OLD", "item": "old-fixed"}
    old_plan = {
        "id": "old-fixed-plan", "date": "2026-12-01", "lines": [fixed],
        "account_scope": plan["account_scope"],
    }
    old_plan["content_hash"] = fingerprint({
        key: value for key, value in old_plan.items() if key != "id"
    })
    with transaction(service.database) as db:
        db.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            (
                old_plan["id"], old_plan["date"], encode(old_plan),
                "2026-12-01T08:00+08:00",
            ),
        )
        db.execute(
            """INSERT INTO attempts VALUES (
                 'old-token', 'old-economic-key', ?, ?, '100', 1, 'filled',
                 'old-order', '100', '2000', NULL, '2026-12-01T08:01+08:00')""",
            (old_plan["id"], fixed["item"]),
        )
    report = frozen_report(service.config.data_root, DAY, "v02", RELEASE)
    snapshot = execution_snapshot(service.database, report)
    [plan] = snapshot.plans.values()
    assert len(plan["lines"]) == 3
    assert any(line.get("quantity") == 100 for line in plan["lines"])
    (placed,) = snapshot.attempts
    token = placed["token"]
    _, sized, scope, at = authorized_attempt(token, snapshot)
    assert (sized["approved_fraction"], sized["quantity"], at) == ("0.02", 100, NOW)
    assert snapshot.orders == {
        (scope["identity"], placed["order_id"]): [token],
        (fixed["account_identity"], "old-order"): ["old-token"],
    }
    for field, value in (("approved_fraction", "0.01"), ("quantity", 200)):
        replies = [
            (key, event_id, body | {"items": [body["items"][0] | {field: value}]})
            if event_id == snapshot.dispatches[token]["event_id"]
            else (key, event_id, body)
            for key, event_id, body in snapshot.replies
        ]
        with pytest.raises(ValueError, match="approval event"):
            authorized_attempt(token, replace(snapshot, replies=replies))
    dispatch = snapshot.dispatches[token] | {"event_id": snapshot.replies[0][1]}
    with pytest.raises(ValueError):
        authorized_attempt(token, replace(snapshot, dispatches={token: dispatch}))

    with transaction(service.database) as db:
        db.execute("DELETE FROM attempt_basis WHERE token=?", (token,))
    assert service.order_receipts(DAY, item_id=placed["item"]) == []
    unverified = next(
        row for row in service.inspect_report(DAY)["items"]
        if row["report_code"] == "XYZ"
    )
    assert unverified["state"] == "unknown"
    assert unverified.get("quantity") is None and "approve_token" not in unverified


@pytest.mark.parametrize(("kind", "direction"), [
    ("stock", "short"), ("etf", "long"), ("stock", "long"),
])
def test_proportional_manual_exit_positions_stay_attributed_until_flat(
    tmp_path, monkeypatch, kind, direction,
):
    from datetime import timedelta
    from threading import current_thread

    from trend_v3.interactive_web import Supervisor
    from trend_v3.paper_exit import stock_origins

    side = direction.upper()

    class PositionSDK(PlanningOpenD):
        def place_order(self, **order):
            _, rows = super().place_order(**order)
            self.positions = [{
                "acc_id": 42, "code": order["code"], "currency": "USD",
                "qty": order["qty"], "market_val": str(order["qty"] * 20),
                "nominal_price": "20", "cost_price": "20", "cost_price_valid": True,
                "unrealized_pl": "0", "position_side": side,
            }]
            return 0, [rows[0] | {
                "order_status": "FILLED_ALL", "dealt_qty": order["qty"],
                "dealt_avg_price": "20",
            }]

    root, *_ = frozen_bridge(
        tmp_path, [("ABC", "US", "qualified"), ("XYZ", "US", "qualified")],
        cutoff_at=NOW, direction=direction, products={"ABC": kind},
        instrument_names={"ABC": "ordinary index ETF" if kind == "etf" else "ABC"},
    )
    sdk = PositionSDK()
    service, reader, _ = approval_case(tmp_path, sdk=sdk, root=root)
    inspection = service.inspect_report(DAY)
    items = {item["report_code"]: item for item in inspection["items"]}
    assert service.decide(**request_for(items["ABC"], inspection))["item"]["state"] == (
        "filled"
    )
    later = NOW + timedelta(seconds=1)
    position = position_bodies(service.database)["US.ABC"]
    assert position["average_entry"] == "20"
    assert Decimal(position["quantity"]) == (-100 if direction == "short" else 100)
    assert "<td>ABC</td><td>" in reader.read_text()
    assert not service.inspect_report(DAY).get("pending_exit_codes")

    service.clock = service.live_clock = lambda: later

    def tick(supervisor):
        supervisor._start_position_refresh(later)
        supervisor.position_workers["futu"].join(2)
        supervisor.maintenance_wake.wait = lambda _: supervisor.stopping.set()
        supervisor._maintain()

    assert bool(stock_origins(root, later)) == (kind == "stock" and direction == "long")
    watch = root / "held-watch.json"
    funds = sdk.accinfo_query
    later += timedelta(seconds=1)
    sdk.accinfo_query = lambda **_: (-1, "fixture disconnected")
    tick(Supervisor(service, startup_pin=RELEASE))
    assert json.loads(watch.read_text())["symbols"]
    after_failure = position_bodies(service.database)["US.ABC"]
    assert after_failure["quantity"] == position["quantity"]
    sdk.accinfo_query = funds
    supervisor = Supervisor(service, startup_pin=RELEASE)
    entered, release = Event(), Event()
    read_positions = sdk.position_list_query

    def delayed(**params):
        result = read_positions(**params)
        if current_thread() is supervisor.position_workers.get("futu"):
            entered.set()
            assert release.wait(5)
        return result

    stale = kind == "stock" and direction == "long"
    if stale:
        monkeypatch.setattr(sdk, "position_list_query", delayed)
        supervisor._start_position_refresh(later)
        assert entered.wait(2)
    sdk.positions = []
    later += timedelta(seconds=1)
    if stale:
        plan, _ = service._current(DAY)
        scope = {"date": DAY, "owner": plan["owner"], "id": plan["session"]}
        with service._live(scope, DAY) as entry:
            entry.reconcile(plan["id"], now=later)
        service._try_refresh_report(DAY, later)
        release.set()
    tick(supervisor)
    assert "<td>ABC</td><td>" not in reader.read_text()
    assert json.loads(watch.read_text())["symbols"] == []
    flat = position_bodies(service.database)["US.ABC"]
    assert Decimal(flat["quantity"]) == 0 and flat["as_of"] == later.isoformat()
    assert not stock_origins(root, later)
    latest = service.inspect_report(DAY)
    other = next(item for item in latest["items"] if item["report_code"] == "XYZ")
    assert service.decide(**request_for(other, latest))["item"]["state"] == "filled"
    assert len(sdk.writes) == 2


def seed_scheduled_preopen(service, request):
    """Use the retained scheduled reply path for tests of old pending work."""
    from uuid import uuid4

    from trend_v3.paper_evidence import instant

    date = request["report_date"]
    plan, created = service._current(date)
    [line] = [row for row in plan["lines"] if row["item"] == request["item_id"]]
    if "approved_fraction" in line:
        plan, created = test_paper_entry.seed_legacy_security_plan(
            service, date, items={request["item_id"]},
        )
        [line] = [row for row in plan["lines"] if row["item"] == request["item_id"]]
    now = (service.live_clock or service.clock)()
    assert now < instant(line["opens_at"])
    scope = service._plan_scope(date, plan, target_revision=plan["report_version"])
    reply = test_paper_entry.approval(
        plan, now, selection=[line], event_id="scheduled-" + uuid4().hex,
        owner=scope["owner"], session=scope["id"], delivered_at=created.isoformat(),
    )
    entry = service._entry(scope, date, reply=reply)
    assert entry.record_reply(plan["id"], reply, now=now)["recorded"]
    return service._decision_result(
        service.latest_report(date, source_only=True), plan, line["item"], now,
    )


def seed_legacy_v01(home, service, reader, now):
    import json

    from test_paper_crypto_exit import publish_fixture
    from test_paper_entry import NATIVE_SESSION, save_bridge_fixture

    from trend_v3.paper_authority import read_json

    frozen = reader.parent / "_evidence" / DAY
    new_directory = frozen / "v02"
    report, selection, info = service.latest_report(DAY)
    old_directory = frozen / "v01"
    new_directory.rename(old_directory)
    old_selection = json.loads(json.dumps(selection).replace("v02", "v01"))
    publish_fixture(home, (report, old_selection, info | {"revision": "v01"},
                               old_directory))
    save_bridge_fixture(old_directory, report, old_selection)
    state = home / ".config/trend-animals/daily-state"
    launch = read_json(state / f"{DAY}.launch.json")
    assert launch["session"] is None
    scope = {"owner": launch["tab"], "id": NATIVE_SESSION, "date": DAY,
             "kind": "scheduled", "author": "Ray", "launch": launch["launch"]}
    artifacts = service.latest_report(DAY, source_only=True)
    readiness = service.evaluate_wave_readiness(DAY, artifacts, None, now)
    service.database.parent.mkdir(mode=0o700, exist_ok=True)
    with service._live(scope, DAY) as entry:
        old_plan = entry.plan(
            *service._planning_inputs(entry, artifacts, now, readiness),
            now=now,
        )

    return old_plan, old_directory, (report, selection, info), launch


def test_independent_service_identity_cutover_v01_to_v02_with_display_failure_and_unknown_reconcile(  # noqa: E501
    tmp_path, monkeypatch,
):
    import json
    from datetime import datetime, timedelta
    from pathlib import Path
    from types import SimpleNamespace

    from test_paper_crypto_exec import FilledOpenD, binance_writes, fill_orders
    from test_paper_crypto_exit import publish_fixture
    from test_paper_entry import NATIVE_SESSION

    from trend_v3 import paper_approval, paper_cli
    from trend_v3.paper_approval import (
        ApprovalService,
        ApprovalStaleError,
    )
    from trend_v3.paper_store import readonly_store

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(minutes=2))
    sdk = FilledOpenD()
    service, reader, http = approval_case(
        tmp_path, stock=True, sdk=sdk, cutoff=clock.now, clock=lambda: clock.now,
    )
    old_plan, old_directory, original, launch = seed_legacy_v01(
        tmp_path, service, reader, clock.now,
    )
    report, selection, info = original
    new_directory = old_directory.with_name("v02")

    def fails(*_args, **_kwargs):
        raise OSError("display write interrupted")

    monkeypatch.setattr(service, "refresh_report", fails)
    reader.write_bytes(b"unverified interrupted display")
    inspection = service.inspect_report(DAY)
    assert inspection["plan_id"] == old_plan["id"]
    stock = next(item for item in inspection["items"] if item["code"] == "US.ABC")
    btc = next(item for item in inspection["items"] if item["code"] == "CC.BTCUSDT")
    approved = seed_scheduled_preopen(service, request_for(stock, inspection))
    assert (approved["status"], approved["item"]["state"]) == ("ok", "queued_preopen")
    assert sdk.writes == []

    fill_orders(http, {"BTCUSDT": (62101, "0.0022", "198")})
    submit_key = ("POST", "/fapi/v1/order")
    find_key = ("GET", "/fapi/v1/order")
    submit, find = http.responses[submit_key], http.responses[find_key]

    def submitted_without_receipt(params):
        submit(params)
        raise TimeoutError("lost original response")

    http.responses[submit_key] = submitted_without_receipt
    http.responses[find_key] = TimeoutError()
    response = service.decide(**request_for(btc, inspection))
    assert response["item"]["state"] == "unknown"
    with readonly_store(service.database) as db:
        old_body = db.execute(
            "SELECT body FROM plans WHERE id = ?", (old_plan["id"],),
        ).fetchone()[0]

    clock.now += timedelta(seconds=5)
    new_directory.mkdir(mode=0o700)
    for name in ("bridge-fixture-native.json", "reader-projection.json",
                 "selection-evidence.json"):
        path = old_directory / name
        target = new_directory / name
        target.write_bytes(path.read_bytes() if name != "selection-evidence.json"
                           else json.dumps(selection).encode())
        target.chmod(0o600)
    publish_fixture(tmp_path, (report, selection, info, new_directory))
    monkeypatch.setattr(Path, "home", classmethod(lambda _: tmp_path))
    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.now)
    with monkeypatch.context() as wave:
        wave.setattr(paper_approval, "wave_readiness", lambda *_: {
            "wave_ready": False,
            "openings_ready": False,
            "ready_classes": [],
            "waiting_classes": ["Verified board group"],
            "pending_drill_classes": [],
        })
        waiting = service.inspect_report(DAY)
    assert waiting["revision"] == "v02" and waiting["wave_ready"] is False
    assert service._current(DAY)[0]["id"] == old_plan["id"]
    database_before = service.database.read_bytes()
    status = paper_cli.read_cli_status(DAY)
    assert status["report_version"] == "v01"
    rows = {row["code"]: row for row in status["results"]}
    assert (rows["US.ABC"]["state"], rows["US.ABC"]["reason"]) == (
        "skipped", "report_revised_or_unverified",
    )
    assert rows["CC.BTCUSDT"]["state"] == "unknown"
    assert rows["CC.BTCUSDT"]["report_version"] == "v01"
    assert service.database.read_bytes() == database_before
    service = ApprovalService(service.config, service.signer,
                              broker_factory=service.broker_factory,
                              clock=service.clock)
    monkeypatch.setattr(service, "refresh_report", fails)
    reader.write_bytes(b"unverified interrupted display on v02")
    updated = service.inspect_report(DAY)
    assert updated["revision"] == "v02"
    assert updated["plan_id"] != old_plan["id"]
    [fresh_stock] = [item for item in updated["items"] if item["code"] == "US.ABC"]
    assert fresh_stock["state"] == "actionable"
    with readonly_store(service.database) as db:
        old, new = (
            db.execute("SELECT body FROM plans WHERE id = ?", (key,)).fetchone()[0]
            for key in (old_plan["id"], updated["plan_id"])
        )
        assert old == old_body
        assert (json.loads(old)["owner"], json.loads(old)["session"]) == (
            launch["tab"], NATIVE_SESSION,
        )
        assert (json.loads(new)["owner"], json.loads(new)["session"]) == (
            f"interactive-{DAY}", f"interactive-session-{DAY}",
        )
        assert not db.execute("SELECT 1 FROM approvals WHERE plan = ?",
                              (updated["plan_id"],)).fetchone()
    with pytest.raises(ApprovalStaleError):
        service.decide(**request_for(stock, inspection))
    denied = service.decide(**request_for(fresh_stock, updated, "deny"))
    assert (denied["status"], denied["item"]["state"]) == ("ok", "denied")
    http.responses[find_key] = find
    assert service.reconcile_active_orders(DAY) is True
    assert [path for path, _ in binance_writes(http)].count("/fapi/v1/order") == 1
    assert not sdk.writes
    assert DAY in service.pending_display_refreshes
    with readonly_store(service.database) as db:
        assert db.execute("SELECT state, order_id, plan FROM attempts").fetchall() == [
            ("filled", "62101", old_plan["id"]),
        ]


def test_inspect_report_makes_previous_evening_proportion_actionable_without_reads(
    tmp_path,
):
    root, _, evening, _, _ = previous_close_bridge(tmp_path)
    sdk = BridgeOpenD()
    service, _, http = approval_case(
        tmp_path, root=root, sdk=sdk, clock=lambda: evening,
    )
    inspection = service.inspect_report(DAY, now=evening)
    [item] = inspection["items"]
    assert item["state"] == "actionable"
    assert item["code"] == "SH.600001"
    assert item["approved_fraction"] == "0.02"
    assert item["quantity"] is item["reference_price"] is None
    for action in ("approve", "deny"):
        service.validate_decision(**request_for(item, inspection, action), now=evening)
    assert sdk.calls == sdk.quote_calls == sdk.writes == []
    assert all(method == "GET" for method, *_ in http.calls)


def test_decide_approve_executes_crypto_1x_immediately_and_persists_kelly_compatible_attempt(  # noqa: E501
    tmp_path,
):
    import re

    from test_paper_crypto_exec import binance_writes, fill_orders

    from trend_v3.kelly_paper_source import (
        FrozenReport,
        authorized_attempt,
        read_execution,
        report_execution,
    )

    def fills(http):
        fill_orders(http, {"BTCUSDT": (62101, "0.0022", "198")})

    service, _, http = approval_case(tmp_path, prepare=fills)
    inspection = service.inspect_report(DAY, now=NOW)
    [item] = inspection["items"]
    response = service.decide(**request_for(item, inspection), now=NOW)
    assert response["status"] == "ok" and not response["idempotent"]
    receipt = response["item"]
    assert (receipt["state"], receipt["order_id"], receipt["avg_fill_price"]) == (
        "filled",
        "62101",
        "90000",
    )
    token = receipt["attempt_token"]
    assert re.fullmatch(r"TV3[0-9a-f]{25}", token)
    [(leverage_path, leverage), (order_path, order)] = binance_writes(http)
    assert leverage_path == "/fapi/v1/leverage" and leverage["leverage"] == "1"
    assert order_path == "/fapi/v1/order"
    assert (order["type"], order["side"], order["newClientOrderId"]) == (
        "MARKET",
        "BUY",
        token,
    )
    with read_execution(service.database) as (database, schemas):
        snapshot = report_execution(
            database, schemas, FrozenReport(*service.latest_report(DAY))
        )
        attempt, line, _, _ = authorized_attempt(token, snapshot)
        assert (attempt["order_id"], line["code"]) == ("62101", "CC.BTCUSDT")
        assert snapshot.replies[0][2]["source"] == "user_reply"


def test_decide_approve_submits_preopen_equity_once_before_market_open(tmp_path):
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    from test_paper_crypto_exec import FilledOpenD

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(seconds=20))
    sdk = FilledOpenD()
    service, _, _ = approval_case(
        tmp_path,
        stock=True,
        sdk=sdk,
        cutoff=clock.now,
        clock=lambda: clock.now,
    )
    inspection = service.inspect_report(DAY)
    item = next(row for row in inspection["items"] if row["code"] == "US.ABC")
    assert item["is_preopen"] and item["route_label"] == "Futu SIMULATE"
    assert (
        service.decide(**request_for(item, inspection))["item"]["state"]
        == "filled"
    )
    assert service.maintenance_wake.is_set()
    assert service.next_opening_wake(DAY) is None
    assert service.dispatch_due_openings(DAY) == []
    assert len(sdk.writes) == 1
    clock.now = opens
    service.dispatch_due_openings(DAY)
    service.dispatch_due_openings(DAY)
    [submitted] = sdk.writes
    assert submitted["code"] == "US.ABC" and submitted["qty"] == 100
    item = next(
        row for row in service.inspect_report(DAY)["items"] if row["code"] == "US.ABC"
    )
    assert (item["state"], item["order_id"]) == ("filled", "paper-a")


def test_first_inspection_after_taipei_midnight_keeps_open_us_session_actionable(
    tmp_path,
):
    from datetime import datetime, timedelta

    overnight = datetime.fromisoformat(f"{DAY}T01:00:00+08:00") + timedelta(days=1)
    service, _, _ = approval_case(tmp_path, stock=True)
    assert not service.database.exists()
    inspection = service.inspect_report(DAY, now=overnight)
    assert inspection["report_date"] == DAY
    stock = next(item for item in inspection["items"] if item["code"] == "US.ABC")
    assert stock["state"] == "actionable" and not stock["is_preopen"]
    assert stock["closes_at"] == f"{DAY}T16:00:00-05:00"
    assert stock["approve_token"] and stock["deny_token"]

    closing = datetime.fromisoformat(stock["closes_at"])
    closed_items = service.inspect_report(DAY, now=closing)["items"]
    closed = next(item for item in closed_items if item["code"] == "US.ABC")
    assert closed["state"] == "blocked" and "approve_token" not in closed

    crypto_home = tmp_path / "crypto-only"
    crypto_home.mkdir()
    crypto, _, _ = approval_case(crypto_home)
    unavailable = crypto.inspect_report(DAY, now=overnight)
    assert unavailable["plan_id"] is None and unavailable["items"] == []
    assert unavailable["unavailable_reason"] == "已错过本次开盘"


def test_decide_held_exit_supports_crypto_trim_third_full_close_and_surfaces_blocked_reasons(  # noqa: E501
    tmp_path,
    monkeypatch,
    capsys,
):
    from datetime import timedelta

    from test_paper_crypto_exec import binance_writes
    from test_paper_crypto_exit import (
        btc_exit_observation,
        fill_reduction,
        open_crypto,
        prepare_exits,
        publish_fixture,
    )

    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
    from trend_v3.paper_futu import BrokerUnavailable

    for mode, position, trim_qty in (
        ("trim", "0.0019", "0.0006"),
        ("dust", "0.0002", None),
    ):
        home = tmp_path / mode
        home.mkdir()
        opened = open_crypto(
            home,
            monkeypatch,
            capsys,
            eth=False,
            partial=("BTCUSDT", position, "20.4") if mode == "dust" else None,
        )
        service = ApprovalService(
            ApprovalConfig(home=home, data_root=opened.root, release_pin=RELEASE),
            ActionSigner(b"test-key" * 4),
            clock=lambda: opened.clock.at,
        )
        opened.http.calls.clear()
        opened.clock.at = NOW + timedelta(minutes=3)
        publish_fixture(
            home,
            prepare_exits(
                opened.root,
                opened.clock.at,
                "v03",
                [btc_exit_observation(opened)],
            ),
        )
        inspection = service.inspect_report(DAY)
        [item] = inspection["items"]
        assert item["is_exit"] and item["position_quantity"] == position
        assert item["group_name"] and "开香槟" in item["exit_trigger"]
        if trim_qty is None:
            assert (item["state"], item["direction_label"], item["quantity"]) == (
                "actionable", "平多（全平）", position,
            )
            assert item["approve_token"] and item["deny_token"]
            assert not binance_writes(opened.http)
            continue
        assert (item["direction_label"], item["quantity"]) == (
            "1/3 止盈（平多）",
            trim_qty,
        )
        fill_reduction(opened.http, order_id=62103, remaining="0.0013")
        def offline_quote(_params):
            raise BrokerUnavailable("synthetic quote outage after approval plan")

        quotes = [
            ("GET", path) for path in ("/fapi/v1/ticker/price", "/fapi/v1/premiumIndex")
        ]
        with monkeypatch.context() as no_quotes:
            for key in quotes:
                no_quotes.setitem(opened.http.responses, key, offline_quote)
            assert (
                service.decide(**request_for(item, inspection))["item"]["state"]
                == "filled"
            )
        opened.clock.at += timedelta(minutes=1)
        publish_fixture(
            home,
            prepare_exits(
                opened.root,
                opened.clock.at,
                "v04",
                [btc_exit_observation(opened, "危险信号")],
            ),
        )
        inspection = service.inspect_report(DAY)
        [item] = inspection["items"]
        assert (item["direction_label"], item["quantity"]) == ("平多（全平）", "0.0013")
        assert item["exit_trigger"] == "危险信号"
        fill_reduction(opened.http, order_id=62104, remaining="0")
        with monkeypatch.context() as no_quotes:
            for key in quotes:
                no_quotes.setitem(opened.http.responses, key, offline_quote)
            assert (
                service.decide(**request_for(item, inspection))["item"]["order_id"]
                == "62104"
            )
        orders = [
            params
            for endpoint, params in binance_writes(opened.http)
            if endpoint == "/fapi/v1/order"
        ]
        assert [(row["quantity"], row["reduceOnly"]) for row in orders] == [
            ("0.0006", "true"),
            ("0.0013", "true"),
        ]


def test_decide_deny_records_terminal_rejection_and_prevents_overwrite(tmp_path):
    from trend_v3.kelly_paper_source import read_execution

    service, _, http = approval_case(tmp_path)
    inspection = service.inspect_report(DAY, now=NOW)
    [item] = inspection["items"]
    result = service.decide(**request_for(item, inspection, "deny"), now=NOW)
    assert result["item"]["state"] == "denied"
    assert result["item"]["state_text"] == "已拒绝 · 本期不再报单"
    reads = len(http.calls)
    opposite = service.decide(**request_for(item, inspection), now=NOW)
    assert (opposite["status"], opposite["idempotent"], opposite["item"]["state"]) == (
        "already_decided",
        True,
        "denied",
    )
    assert len(http.calls) == reads
    with read_execution(service.database) as (db, _):
        assert db.execute("SELECT quantity FROM approvals").fetchone()[0] == "0"
        assert db.execute("SELECT count(*) FROM attempts").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM replies").fetchone()[0] == 1


def test_decide_concurrent_duplicate_clicks_place_at_most_one_broker_order(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from test_paper_crypto_exec import binance_writes, fill_orders

    from trend_v3.kelly_paper_source import read_execution
    from trend_v3.paper_approval import ApprovalService

    def fills(http):
        fill_orders(http, {"BTCUSDT": (62101, "0.0022", "198")})

    service, _, http = approval_case(tmp_path, prepare=fills)
    inspection = service.inspect_report(DAY, now=NOW)
    [item] = inspection["items"]
    barrier = Barrier(4, timeout=5.0)

    def click():
        worker = ApprovalService(
            service.config,
            service.signer,
            broker_factory=service.broker_factory,
            clock=lambda: NOW,
        )
        barrier.wait()
        return worker.decide(**request_for(item, inspection), now=NOW)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(click) for _ in range(4)]
        outcomes = [future.result(timeout=5.0) for future in futures]
    assert sum(path == "/fapi/v1/order" for path, _ in binance_writes(http)) == 1
    assert sum(not result["idempotent"] for result in outcomes) == 1
    assert all(result["status"] == "ok" for result in outcomes)
    assert {
        (
            result["item"]["attempt_token"],
            result["item"]["order_id"],
            result["item"]["state"],
        )
        for result in outcomes
    } == {(outcomes[0]["item"]["attempt_token"], "62101", "filled")}
    with read_execution(service.database) as (db, _):
        assert db.execute("SELECT count(*) FROM attempts").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM replies").fetchone()[0] == 1


def test_decide_rejects_forged_expired_or_superseded_revision_signatures(tmp_path):
    from datetime import timedelta

    import pytest
    from test_paper_crypto_exit import prepare_exits, publish_fixture

    from trend_v3.paper_approval import ApprovalAuthError, ApprovalStaleError

    service, _, http = approval_case(tmp_path, eth=True)
    inspection = service.inspect_report(DAY, now=NOW)
    item, other = inspection["items"]
    good = request_for(item, inspection)
    payload = {
        key: good[key]
        for key in ("report_date", "revision", "plan_id", "item_id", "action")
    }
    with pytest.raises(ApprovalAuthError):
        service.decide(**(good | {"signature": good["signature"] + "a"}), now=NOW)
    with pytest.raises(ApprovalAuthError):
        service.decide(**(good | {"item_id": other["item_id"]}), now=NOW)
    with pytest.raises(ApprovalAuthError):
        service.decide(**good, now=NOW + timedelta(days=2))
    service.decide(**request_for(item, inspection, "deny"), now=NOW)
    wrong_edition = payload | {"revision": "v01"}
    old_token = service.signer.sign_decision(
        **wrong_edition,
        issued_at=NOW,
        expires_at=NOW + timedelta(hours=1),
    )
    with pytest.raises(ApprovalStaleError):
        service.decide(
            **(
                good
                | wrong_edition
                | {
                    "signature": old_token,
                    "expires_at": (NOW + timedelta(hours=1)).isoformat(),
                }
            ),
            now=NOW,
        )
    later = NOW + timedelta(minutes=1)
    publish_fixture(tmp_path, prepare_exits(service.config.data_root, later, "v03", []))
    with pytest.raises(ApprovalStaleError):
        service.decide(**good, now=later)
    assert all(method == "GET" for method, *_ in http.calls)


def test_inspect_report_exclusively_creates_then_reopens_private_decision_lock(
    tmp_path,
    monkeypatch,
):
    import errno
    import os
    import stat
    from pathlib import Path

    service, _, _ = approval_case(tmp_path)
    lock = service.database.with_name(f"interactive-decide-{DAY}.lock")
    real_open = os.open

    def open_with_apfs_create_race(path, flags, *args, **kwargs):
        if (
            Path(path).name == lock.name
            and flags & os.O_CREAT
            and flags & os.O_NOFOLLOW
            and not flags & os.O_EXCL
        ):
            raise FileNotFoundError(errno.ENOENT, "modeled APFS create race", path)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", open_with_apfs_create_race)
    first = service.inspect_report(DAY, now=NOW)
    created = lock.stat()
    assert stat.S_IMODE(created.st_mode) == 0o600
    assert service.inspect_report(DAY, now=NOW)["plan_id"] == first["plan_id"]
    reopened = lock.stat()
    assert (reopened.st_dev, reopened.st_ino) == (created.st_dev, created.st_ino)


def test_interactive_first_plan_resolves_scheduled_launch_before_persisting(tmp_path):
    from test_paper_entry import NATIVE_SESSION, private_input, scheduled_rollout

    from trend_v3.paper_authority import read_json

    for mode in ("scan", "completion", "unverified", "ambiguous"):
        home = tmp_path / mode
        home.mkdir()
        service, _, http = approval_case(home)
        state = home / ".config/trend-animals/daily-state"
        assert not list(state.glob("*upload.json"))
        launch = read_json(state / f"{DAY}.launch.json")
        assert launch["session"] is None
        transcript = scheduled_rollout(home)
        if mode == "unverified":
            transcript.unlink()
        elif mode in {"completion", "ambiguous"}:
            other_id = "00000000-0000-0000-0000-000000000002"
            other = transcript.with_name(f"rollout-{other_id}.jsonl")
            other.write_text(transcript.read_text().replace(NATIVE_SESSION, other_id))
            other.chmod(0o600)
            if mode == "completion":
                private_input(
                    service.evidence / DAY,
                    "daily-completion.json",
                    {
                        "report_date": DAY,
                        "launch": launch["launch"],
                        "session": NATIVE_SESSION,
                    },
                )

        inspection = service.inspect_report(DAY, now=NOW)
        plan, _ = service._current(DAY)
        assert plan["id"] == inspection["plan_id"]
        assert (plan["owner"], plan["session"]) == (
            f"interactive-{DAY}", f"interactive-session-{DAY}",
        )
        assert inspection["items"][0]["state"] == "actionable"
        transcript.unlink(missing_ok=True)
        assert service.inspect_report(DAY, now=NOW)["plan_id"] == plan["id"]
        assert all(method == "GET" for method, *_ in http.calls)


def test_held_exit_controls_belong_to_one_frozen_position(
    tmp_path, monkeypatch, capsys
):
    import json
    from datetime import timedelta

    from test_paper_crypto_exit import (
        btc_exit_observation,
        open_crypto,
        prepare_exits,
        publish_fixture,
    )

    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
    from trend_v3.paper_entry import encode, fingerprint
    from trend_v3.paper_store import transaction

    opened = open_crypto(tmp_path, monkeypatch, capsys, eth=False)
    opened.clock.at = NOW + timedelta(minutes=3)
    publish_fixture(
        tmp_path,
        prepare_exits(
            opened.root,
            opened.clock.at,
            "v03",
            [btc_exit_observation(opened)],
        ),
    )
    service = ApprovalService(
        ApprovalConfig(home=tmp_path, data_root=opened.root, release_pin=RELEASE),
        ActionSigner(b"test-key" * 4),
        clock=lambda: opened.clock.at,
    )
    initial = service.inspect_report(DAY)
    plan_id = initial["plan_id"]
    with transaction(service.database) as store:
        (body,) = store.execute(
            "SELECT body FROM plans WHERE id=?", (plan_id,)
        ).fetchone()
        plan = json.loads(body)
        [due] = plan["held_exits"]
        assert due["state"] == "due"
        assert plan["lines"][0]["position_key"] == due["position"]
        plan["held_exits"].append(
            due
            | {
                "position": fingerprint("independent same-symbol position"),
                "state": "pending",
                "reason": "exit_inventory_unverified",
            }
        )
        plan["content_hash"] = fingerprint(
            {
                key: value
                for key, value in plan.items()
                if key not in {"content_hash", "id"}
            }
        )
        store.execute("UPDATE plans SET body=? WHERE id=?", (encode(plan), plan_id))

    actionable, blocked = service.inspect_report(DAY)["items"]
    assert actionable["code"] == blocked["code"] == "CC.BTCUSDT"
    assert actionable["state"] == "actionable" and actionable["approve_token"]
    assert blocked["state"] == "blocked"
    assert blocked["reason_text"] == "原模拟多头或全量可卖数待核"
    assert not {"approve_token", "deny_token", "item_id"}.intersection(blocked)


def test_preopen_dispatch_submits_while_approval_display_refresh_is_paused(
    tmp_path,
    monkeypatch,
):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timedelta
    from threading import Event
    from types import SimpleNamespace

    from test_paper_crypto_exec import FilledOpenD

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(seconds=1))
    refresh_started, release_refresh, submitted = Event(), Event(), Event()
    sdk = FilledOpenD(on_order=lambda _: submitted.set())
    service, _, _ = approval_case(
        tmp_path,
        stock=True,
        sdk=sdk,
        cutoff=clock.now,
        clock=lambda: clock.now,
    )
    inspection = service.inspect_report(DAY)
    stock = next(row for row in inspection["items"] if row["code"] == "US.ABC")
    actual_refresh = service.refresh_report

    def hold_approval_refresh(report_day, *, now):
        if now < opens:
            refresh_started.set()
            assert release_refresh.wait(10)
        return actual_refresh(report_day, now=now)

    monkeypatch.setattr(service, "refresh_report", hold_approval_refresh)
    with ThreadPoolExecutor(max_workers=2) as pool:
        approved = pool.submit(service.decide, **request_for(stock, inspection))
        try:
            assert refresh_started.wait(5)
            clock.now = opens
            dispatch = pool.submit(service.dispatch_due_openings, DAY, now=opens)
            assert submitted.wait(3), (
                "Order was blocked by the approval display refresh"
            )
        finally:
            release_refresh.set()
        assert approved.result(timeout=5)["status"] == "ok"
        assert dispatch.result(timeout=5) == []
    [order] = sdk.writes
    assert order["code"] == "US.ABC"


def test_unsubmitted_preopen_approval_shows_opening_progress_then_missed_window(
    tmp_path,
):
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(seconds=1))
    service, _, _ = approval_case(
        tmp_path,
        stock=True,
        cutoff=clock.now,
        clock=lambda: clock.now,
    )
    inspection = service.inspect_report(DAY)
    stock = next(row for row in inspection["items"] if row["code"] == "US.ABC")
    seed_scheduled_preopen(service, request_for(stock, inspection))
    clock.now = opens
    at_open = next(
        row for row in service.inspect_report(DAY)["items"] if row["code"] == "US.ABC"
    )
    assert at_open["state"] == "queued_preopen"
    assert at_open["state_text"] == "已同意 · 开盘报单处理中"
    clock.now += timedelta(seconds=3)
    missed = next(
        row for row in service.inspect_report(DAY)["items"] if row["code"] == "US.ABC"
    )
    assert missed["state"] == "blocked"
    assert (
        missed["reason"] == "missed_open" and missed["reason_text"] == "已错过本次开盘"
    )


def test_interactive_broker_accepts_minimal_settings_with_futu_defaults(
    tmp_path,
    monkeypatch,
):
    from test_paper_entry import private_input

    from trend_v3 import paper_cli
    from trend_v3.paper_approval import ApprovalService
    from trend_v3.paper_futu import FutuPaperBroker

    monkeypatch.delenv("OPEN_TRADER_FUTU_HOST", raising=False)
    monkeypatch.delenv("OPEN_TRADER_FUTU_PORT", raising=False)
    supplied = []

    def open_futu(config, *, clock):
        supplied.append((config.get("host"), config.get("port")))
        return FutuPaperBroker(config, sdk=PlanningOpenD(), clock=clock)

    monkeypatch.setattr(paper_cli, "FutuPaperBroker", open_futu)
    prepared, _, _ = approval_case(tmp_path, stock=True)
    path = prepared.config.paper_settings_path
    path.parent.mkdir(mode=0o700, parents=True)
    private_input(path.parent, path.name, {"environment": "SIMULATE"})
    service = ApprovalService(prepared.config, prepared.signer, clock=lambda: NOW)
    state = service.inspect_report(DAY)
    assert (state["report_date"], state["revision"]) == (DAY, "v02")
    assert state["plan_id"]
    assert supplied == [("127.0.0.1", 11111)]


def test_first_overnight_inspection_can_plan_exit_only_us_report(
    tmp_path,
    monkeypatch,
    capsys,
    delivery_host,
):
    from datetime import datetime, timedelta

    from test_held_exit import open_stock, publish_exit_edition
    from test_paper_entry import OPEN

    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
    from trend_v3.paper_futu import FutuPaperBroker

    root, live, sdk, clock, _ = open_stock(tmp_path, monkeypatch, capsys)
    clock.at = OPEN + timedelta(minutes=5)
    publish_exit_edition(
        tmp_path,
        root,
        live,
        clock.at,
        ["危险信号"],
        delivery_host,
        monkeypatch,
        prepare_only=True,
    )
    service = ApprovalService(
        ApprovalConfig(home=tmp_path, data_root=root, release_pin=RELEASE),
        ActionSigner(b"test-key" * 4),
        broker_factory=lambda: FutuPaperBroker(
            paper_settings(), sdk=sdk, clock=lambda: clock.at
        ),
        clock=lambda: clock.at,
    )
    projection, _, info = service.latest_report(DAY)
    assert projection["long"] == projection["short"] == []
    assert info["revision"] == "v03"
    clock.at = datetime.fromisoformat(f"{DAY}T01:00:00+08:00") + timedelta(days=1)
    inspection = service.inspect_report(DAY)
    [exit_item] = inspection["items"]
    assert exit_item["is_exit"] and exit_item["code"] == "US.ABC"
    assert exit_item["state"] == "actionable"
    assert exit_item["approve_token"] and exit_item["deny_token"]

    clock.at = datetime.fromisoformat(exit_item["closes_at"])
    [closed] = service.inspect_report(DAY)["items"]
    assert closed["state"] == "blocked" and closed["reason_text"] == "已错过本次开盘"
    assert "approve_token" not in closed
    assert len(sdk.writes) == 1  # Only the synthetic opening was submitted.


def test_service_never_scans_transcript_archive_even_after_restart(
    tmp_path,
    monkeypatch,
):
    from datetime import datetime, timedelta
    from pathlib import Path
    from types import SimpleNamespace
    from uuid import UUID

    from test_paper_crypto_exec import FilledOpenD
    from test_paper_entry import private_input

    from trend_v3.paper_approval import ApprovalService
    from trend_v3.paper_authority import read_json
    from trend_v3.paper_entry import encode

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(seconds=1))
    sdk = FilledOpenD()
    service, _, _ = approval_case(
        tmp_path,
        stock=True,
        sdk=sdk,
        cutoff=clock.now,
        clock=lambda: clock.now,
    )
    launch_path = tmp_path / ".config/trend-animals/daily-state" / f"{DAY}.launch.json"
    launch = read_json(launch_path)
    assert launch["session"] is None
    assert not (service.evidence / DAY / "daily-completion.json").exists()
    sessions = tmp_path / ".codex/sessions"
    archive = sessions / "2026/12/10"
    archive.mkdir(parents=True)
    wrong_launch = "f" * 32
    wrong_prompt = (
        f"Initialize the scheduled daily session for {DAY} (Asia/Taipei). "
        f"Original immutable host launch ID: {wrong_launch}."
    )
    for number in range(2, 514):
        session = str(UUID(int=number))
        path = archive / f"rollout-{session}.jsonl"
        records = (
            {
                "type": "session_meta",
                "payload": {"id": session, "cwd": str(service.config.data_root)},
            },
            {
                "type": "response_item",
                "payload": {"role": "user", "content": [{"text": wrong_prompt}]},
            },
        )
        path.write_text("\n".join(map(encode, records)) + "\n")
        path.chmod(0o600)

    scans = []
    glob = Path.glob

    def counted_glob(path, pattern):
        if path == sessions:
            scans.append(pattern)
        return glob(path, pattern)

    monkeypatch.setattr(Path, "glob", counted_glob)
    inspection = service.inspect_report(DAY)
    stock = next(item for item in inspection["items"] if item["code"] == "US.ABC")
    assert stock["state"] == "actionable"
    assert scans == []

    assert (
        seed_scheduled_preopen(service, request_for(stock, inspection))["item"]["state"]
        == "queued_preopen"
    )
    assert service.next_opening_wake(DAY) == opens
    assert scans == []

    restarted = ApprovalService(
        service.config,
        service.signer,
        broker_factory=service.broker_factory,
        clock=lambda: clock.now,
    )
    assert restarted.next_opening_wake(DAY) == opens
    assert scans == []

    private_input(launch_path.parent, launch_path.name, launch | {"launch": "e" * 32})
    assert service.next_opening_wake(DAY) == opens
    assert scans == [] and sdk.writes == []

    clock.now = opens
    [outcome] = service.dispatch_due_openings(DAY)
    assert outcome["state"] == "filled"
    assert [order["code"] for order in sdk.writes] == ["US.ABC"]
    assert service.next_opening_wake(DAY) is None
    assert scans == []


def test_feishu_operator_allowlist_preserves_case_and_fails_on_whitespace(tmp_path):
    from trend_v3.paper_approval import ApprovalConfig

    assert ApprovalConfig(home=tmp_path).allowed_feishu_open_ids == ()
    allowlist = ApprovalConfig(home=tmp_path, allowed_feishu_open_ids=["ou_TestA"])
    assert allowlist.allowed_feishu_open_ids == ("ou_TestA",)
    for invalid in ("ou_TestA", [" "], ["ou_ Test"], ["ou_Test\n"], [None], [""]):
        with pytest.raises(ValueError, match="invalid Feishu operator allowlist"):
            ApprovalConfig(home=tmp_path, allowed_feishu_open_ids=invalid)


def test_scheduled_wave_waits_for_board_and_drilldown_at_cutoff(tmp_path):
    from datetime import datetime, timedelta

    from test_paper_entry import DATA_DAY, NATIVE_LAUNCH, private_input

    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_approval import wave_allows_class

    service, _, _ = approval_case(tmp_path)
    cutoff = datetime.fromisoformat(f"{DATA_DAY}T18:00:00+08:00")
    china, hong_kong = (
        builtin_applicability(DAY)["targets"][market] for market in ("CN", "HK")
    )
    ready = {"name": "A股", "market": "CN", "row_date": china, "strength": 50}
    drill = {
        "name": "港股",
        "market": "HK",
        "row_date": hong_kong,
        "strength": 80,
        "temperature": "平",
        "signals": ["龙头已死"],
    }
    projection = {
        "board_version": cutoff.isoformat(),
        "collection": {"parent_board": {"groups": [ready, drill]}},
        "long": [{"name": "港股", "coverage_note": "待完成", "direct": []}],
    }
    info = {"report_date": DAY, "revision": "v02", "cutoff": cutoff.isoformat()}
    artifacts = (projection, {}, info)
    assert service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)["wave_ready"]
    name = f"visual-evidence-pool-{NATIVE_LAUNCH}.json"
    scan = {"group": "港股", "row_date": hong_kong, "complete": True}
    private_input(
        service.evidence / DAY,
        name,
        {
            "member_observations": [
                scan | {"observed_at": (cutoff + timedelta(minutes=1)).isoformat()},
            ]
        },
    )
    attempt = service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)
    assert attempt == {
        "wave_ready": True,
        "openings_ready": True,
        "ready_classes": ["A股"],
        "waiting_classes": [],
        "pending_drill_classes": ["港股"],
    }
    assert service.evaluate_wave_readiness(
        DAY, artifacts, None, cutoff + timedelta(minutes=45)
    )["wave_ready"]
    private_input(
        service.evidence / DAY,
        name,
        {
            "member_observations": [
                scan | {"observed_at": cutoff.isoformat()},
            ]
        },
    )
    assert service.evaluate_wave_readiness(DAY, artifacts, None, cutoff) == {
        "wave_ready": True,
        "openings_ready": True,
        "ready_classes": ["A股", "港股"],
        "waiting_classes": [],
        "pending_drill_classes": [],
    }
    projection["board_version"] = f"{DATA_DAY}T15:50:00+08:00"
    assert service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)[
        "wave_ready"
    ]
    projection["board_version"] = cutoff.isoformat()
    ready["indicator"] = "flashing_yellow"
    result = service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)
    assert result["waiting_classes"] == ["A股"]
    assert result["ready_classes"] == ["港股"]
    assert wave_allows_class(result, "A股") is False
    assert wave_allows_class(result, "港股") is True

    drill["indicator"] = "flashing_yellow"
    result = service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)
    assert result["wave_ready"] is False
    assert result["openings_ready"] is False


@pytest.mark.parametrize(
    ("row_date", "ready"), [("2026-12-25", True), ("2026-12-24", False)],
    ids=["latest-stock-day", "lagging-stock-day"],
)
def test_composite_wave_uses_latest_stock_day(tmp_path, row_date, ready):
    from datetime import datetime

    from test_paper_entry import private_input

    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_approval import wave_allows_class, wave_readiness

    report_day, cutoff = "2026-12-27", "2026-12-27T10:06+08:00"
    name = "跨市场组合"
    targets = {
        "CN": "2026-12-25", "HK": "2026-12-24", "US": "2026-12-24",
        "加密币": "2026-12-26",
    }
    proofs = builtin_applicability(report_day)["target_evidence"]
    projection = {
        "date": report_day, "selection_mode": "threshold-v1", "board_version": cutoff,
        "collection": {
            "targets": targets,
            "target_evidence": {market: proofs[market] for market in targets},
            "parent_board": {"groups": [{
                "name": name, "market": None, "row_date": row_date, "strength": 80,
            }]},
        },
    }
    path = private_input(tmp_path, "visual-pool.json", {"member_observations": [{
        "group": name, "row_date": row_date, "observed_at": cutoff, "complete": True,
    }]})
    wave = wave_readiness(
        report_day, (projection, {}, {"cutoff": cutoff}),
        datetime.fromisoformat(cutoff), [path],
    )
    assert wave["ready_classes"] == ([name] if ready else [])
    assert wave["waiting_classes"] == ([] if ready else [name])
    assert wave_allows_class(wave, name) is ready


def test_incomplete_scheduled_wave_does_not_persist_a_plan(tmp_path):
    from test_paper_entry import NATIVE_LAUNCH, private_input

    service, _, http = approval_case(tmp_path)
    private_input(
        service.evidence / DAY,
        f"visual-evidence-pool-{NATIVE_LAUNCH}.json",
        {
            "member_observations": [],
        },
    )
    result = service.inspect_report(DAY)
    assert result["wave_ready"] is False and result["plan_id"] is None
    assert not service.database.exists() and not http.calls


def test_ready_scheduled_plan_refreshes_display_and_preserves_frozen_reader(tmp_path):
    from test_paper_crypto_plan import save_crypto_bridge
    from test_paper_entry import DATA_DAY, NATIVE_LAUNCH, private_input

    from trend_v3.market_calendars import builtin_applicability

    root, _, revision, report, selection, native = crypto_bridge(tmp_path)
    report["collection"]["parent_board"]["groups"].append(
        {
            "name": "A股",
            "market": "CN",
            "row_date": builtin_applicability(DAY)["targets"]["CN"],
            "strength": 50,
        }
    )
    report["board_version"] = f"{DATA_DAY}T17:00:00+08:00"
    save_crypto_bridge(revision, report, selection, native)
    service, reader, _ = approval_case(tmp_path, root=root)
    original = reader.read_bytes()
    pool = f"visual-evidence-pool-{NATIVE_LAUNCH}.json"
    private_input(service.evidence / DAY, pool, {"member_observations": []})
    inspection = service.inspect_report(DAY)
    assert inspection["wave_ready"] and inspection["ready_classes"] == ["A股"]
    assert inspection["plan_id"]
    assert (revision / "paper-display.json").is_file()
    assert reader.read_bytes() != original
    assert (revision / "reader-original.html").read_bytes() == original
    assert service.inspect_report(DAY)["plan_id"] == inspection["plan_id"]


def test_qualifying_subpools_must_complete_before_frozen_cutoff(tmp_path):
    from datetime import datetime, timedelta

    from test_paper_entry import DATA_DAY, NATIVE_LAUNCH, private_input

    from trend_v3.market_calendars import builtin_applicability

    service, _, _ = approval_case(tmp_path)
    cutoff = datetime.fromisoformat(f"{DATA_DAY}T18:00:00+08:00")
    target = builtin_applicability(DAY)["targets"]["HK"]
    parent = {
        "name": "港股",
        "market": "HK",
        "row_date": target,
        "strength": 20,
        "temperature": "凉",
        "version_key": "fixture-version",
    }
    base = {
        "group": "港股",
        "row_date": target,
        "version": "fixture-version",
        "observed_at": (cutoff - timedelta(minutes=5)).isoformat(),
        "complete": True,
    }
    manifest = base | {
        "subpool_directory": True,
        "page_timestamp": base["observed_at"],
        "members": [
            {"name": "消费", "strength": 10, "temperature": "凉"},
            {"name": "科技", "strength": 20, "temperature": "寒"},
            {"name": "零售", "strength": 21, "temperature": "冻"},
        ],
    }
    leaf = base | {
        "manifest_observed_at": manifest["observed_at"],
        "manifest_page_timestamp": manifest["page_timestamp"],
    }
    pool = f"visual-evidence-pool-{NATIVE_LAUNCH}.json"
    artifacts = (
        {
            "board_version": cutoff.isoformat(),
            "collection": {"parent_board": {"groups": [parent]}},
        },
        {},
        {"revision": "v02", "cutoff": cutoff.isoformat()},
    )
    private_input(
        service.evidence / DAY,
        pool,
        {
            "member_observations": [manifest],
            "subpool_observations": [
                leaf | {"subpool": "消费"},
                leaf
                | {
                    "subpool": "科技",
                    "observed_at": (cutoff + timedelta(minutes=1)).isoformat(),
                },
            ],
        },
    )
    waiting = service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)
    assert not waiting["wave_ready"] and waiting["pending_drill_classes"] == ["港股"]
    private_input(
        service.evidence / DAY,
        pool,
        {
            "member_observations": [manifest],
            "subpool_observations": [
                leaf | {"subpool": "消费"},
                leaf | {"subpool": "科技"},
            ],
        },
    )
    ready = service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)
    assert ready["wave_ready"] and ready["ready_classes"] == ["港股"]


def test_required_series_scan_is_bound_to_the_member_manifest(tmp_path):
    from datetime import datetime, timedelta

    from test_paper_entry import DATA_DAY, NATIVE_LAUNCH, private_input

    from trend_v3.market_calendars import builtin_applicability

    service, _, _ = approval_case(tmp_path)
    cutoff = datetime.fromisoformat(f"{DATA_DAY}T18:00:00+08:00")
    target = builtin_applicability(DAY)["targets"]["HK"]
    parent = {
        "name": "港股期权",
        "market": "HK",
        "row_date": target,
        "strength": 80,
        "temperature": "热",
    }
    manifest_at = (cutoff - timedelta(minutes=5)).isoformat()
    manifest = {
        "group": "港股期权",
        "row_date": target,
        "version": "series-fixture",
        "page_timestamp": manifest_at,
        "observed_at": manifest_at,
        "complete": True,
        "members": [
            {
                "name": "期权组",
                "market": "HK",
                "instrument_type": "option_series",
                "instrument_id": "series-fixture",
                "strength": 80,
                "temperature": "热",
                "signals": ["温转热"],
            }
        ],
    }
    leaf = {
        "group": "港股期权",
        "row_date": target,
        "version": "series-fixture",
        "observed_at": cutoff.isoformat(),
        "manifest_observed_at": manifest_at,
        "manifest_page_timestamp": manifest_at,
        "series": "期权组",
        "series_identity": ["HK", "option_series", "series-fixture"],
        "complete": True,
    }
    pool = f"visual-evidence-pool-{NATIVE_LAUNCH}.json"
    artifacts = (
        {
            "board_version": cutoff.isoformat(),
            "collection": {"parent_board": {"groups": [parent]}},
        },
        {},
        {"revision": "v02", "cutoff": cutoff.isoformat()},
    )
    for leaves, expected in (
        ([], False),
        ([leaf | {"manifest_observed_at": cutoff.isoformat()}], False),
        ([leaf], True),
    ):
        private_input(
            service.evidence / DAY,
            pool,
            {
                "member_observations": [manifest],
                "series_observations": leaves,
            },
        )
        result = service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)
        assert result["wave_ready"] is expected


@pytest.mark.parametrize("latest_indicator", ["green", "flashing_yellow"])
def test_wave_uses_latest_board_indicator_at_frozen_cutoff(tmp_path, latest_indicator):
    from datetime import datetime, timedelta

    from test_paper_entry import DATA_DAY, NATIVE_LAUNCH, private_input

    from trend_v3.market_calendars import builtin_applicability

    service, _, _ = approval_case(tmp_path)
    cutoff = datetime.fromisoformat(f"{DATA_DAY}T18:00:00+08:00")
    parent = {
        "name": "A股",
        "market": "CN",
        "row_date": builtin_applicability(DAY)["targets"]["CN"],
        "strength": 50,
        "indicator": "green",
    }
    projection = {
        "board_version": cutoff.isoformat(),
        "collection": {"parent_board": {"groups": [parent]}},
    }
    info = {"report_date": DAY, "revision": "v02", "cutoff": cutoff.isoformat()}
    other_indicator = "flashing_yellow" if latest_indicator == "green" else "green"
    private_input(
        service.evidence / DAY,
        f"visual-evidence-pool-{NATIVE_LAUNCH}.json",
        {
            "board_observations": [
                {"observed_at": cutoff.isoformat(), "page_indicator": latest_indicator},
                {
                    "observed_at": (cutoff - timedelta(minutes=1)).isoformat(),
                    "page_indicator": other_indicator,
                },
                {
                    "observed_at": (cutoff + timedelta(minutes=1)).isoformat(),
                    "page_indicator": other_indicator,
                },
            ]
        },
    )

    report = service.evaluate_wave_readiness(DAY, (projection, {}, info), None, cutoff)
    assert report["ready_classes"] == ["A股"]
    assert report["wave_ready"] is True


def test_malformed_held_exit_evidence_cannot_unlock_waiting_wave(tmp_path):
    from test_paper_entry import NATIVE_LAUNCH, private_input

    service, _, _ = approval_case(tmp_path)
    info = {"report_date": DAY, "revision": "v02", "cutoff": NOW.isoformat()}
    private_input(
        service.evidence / DAY,
        f"visual-evidence-pool-{NATIVE_LAUNCH}.json",
        {"member_observations": []},
    )
    artifacts = ({}, {"held_exits": {}}, info)

    report = service.evaluate_wave_readiness(DAY, artifacts, None, NOW)
    assert report["wave_ready"] is False


def test_archived_flashing_board_keeps_ready_class_plan(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    from test_daily_tab_schedule import board, group
    from test_paper_crypto_plan import save_crypto_bridge
    from test_paper_entry import DATA_DAY, NATIVE_LAUNCH, private_input

    from trend_v3.collection_recovery import load_daily_pool
    from trend_v3.market_calendars import builtin_applicability

    root, _, revision, report, selection, native = crypto_bridge(tmp_path)
    target = builtin_applicability(DAY)["targets"]["CN"]
    parent = group("A股", strength=50, market="CN", data_date=target)
    report["collection"]["parent_board"]["groups"].append(parent)
    report["board_version"] = f"{DATA_DAY}T17:00:00+08:00"
    save_crypto_bridge(revision, report, selection, native)
    service, _, broker = approval_case(tmp_path, root=root)
    skill = (
        Path(__file__).resolve().parents[1]
        / ".agents/skills/trend-v3-daily-report/hourly_visual.py"
    )
    pool = service.evidence / DAY / "pool"

    def archive(hour, indicator, *, complete=True):
        from test_daily_tab_schedule import register_fixture_frames, run_hourly_fixture

        slot = f"{DATA_DAY}T{hour:02}:00+08:00"
        now = f"{DATA_DAY}T{hour:02}:01+08:00"
        private_input(
            tmp_path / ".config/trend-animals/daily-state", "scheduled-slot.json",
            {"day": DAY, "launch": NATIVE_LAUNCH, "slot": slot, "mode": "normal"},
        )
        command = [
            sys.executable, str(skill), "--state",
            str(service.evidence / ".hourly-visual.json"),
            "--slot", slot, "--day", DAY, "--launch", NATIVE_LAUNCH,
        ]
        payload = board(f"{DATA_DAY}T{hour:02}:01:00", slot, [parent],
                        complete=complete, indicator=indicator)
        payload = register_fixture_frames(tmp_path, command, payload, now)
        source = private_input(service.evidence / DAY, "board-input.json", payload)
        result = run_hourly_fixture(
            tmp_path, [*command, "board", os.fspath(source)], now, subprocess.run,
        )
        assert result.returncode == 0, result.stderr

    archive(17, "flashing_yellow", complete=False)
    waiting = service.inspect_report(DAY)
    assert waiting["ready_classes"] == ["A股"]
    assert waiting["wave_ready"] and waiting["plan_id"]
    assert service.database.exists() and not broker.calls
    flashing = load_daily_pool(pool, DAY)["board_observations"][-1]
    assert flashing["page_indicator"] == "flashing_yellow"

    archive(18, "green")
    ready = service.inspect_report(DAY)
    assert ready["wave_ready"] is True and ready["ready_classes"] == ["A股"]
    assert ready["plan_id"]
    assert (
        load_daily_pool(pool, DAY)["board_observations"][-1]["page_indicator"]
        == "green"
    )

    archive(19, None)
    assert (
        load_daily_pool(pool, DAY)["board_observations"][-1]["page_indicator"] is None
    )

    archive(20, "unrecognized")
    assert "page_indicator" not in load_daily_pool(pool, DAY)["board_observations"][-1]


def _wave_report(home, *, unfinished=False, partial_note=True):
    from test_paper_crypto_plan import save_crypto_bridge
    from test_paper_entry import DATA_DAY

    from trend_v3.market_calendars import builtin_applicability

    root, _, revision, report, selection, native = crypto_bridge(home)
    targets = builtin_applicability(DAY)["targets"]
    parent = report["collection"]["parent_board"]["groups"]
    parent.append(
        {"name": "A股", "market": "CN", "row_date": targets["CN"], "strength": 50}
    )
    if unfinished:
        parent[0].update(
            market="加密币",
            row_date=targets["加密币"],
            temperature="热",
            strength=80,
        )
        if partial_note:
            report["long"][0]["direct_partial_note"] = "等待末页"
    report["board_version"] = f"{DATA_DAY}T17:00:00+08:00"
    report["collection"]["parent_board"]["version"] = report["board_version"]
    if unfinished:
        report["collection"]["targets"]["加密币"] = targets["加密币"]
        report["collection"]["target_evidence"]["加密币"] = report["collection"][
            "target_evidence"
        ]["CRYPTO"]
    save_crypto_bridge(revision, report, selection, native)
    return approval_case(home, root=root)


def _wave_pool(service, **observations):
    from test_paper_entry import NATIVE_LAUNCH, private_input

    return private_input(
        service.evidence / DAY,
        f"visual-evidence-pool-{NATIVE_LAUNCH}.json",
        {"member_observations": [], **observations},
    )


@pytest.mark.parametrize("coverage", ["complete", "pending"])
def test_approval_uses_frozen_equity_class_completion(tmp_path, coverage):
    import json
    from datetime import timedelta

    from test_paper_crypto_plan import save_crypto_bridge
    from test_paper_entry import DATA_DAY

    from trend_v3.paper_store import readonly_store

    cutoff = NOW.replace(hour=9)
    root, _, revision, report, selection, native = crypto_bridge(
        tmp_path, btc=False, stock=True, cutoff=cutoff,
    )
    [group] = report["long"]
    group["coverage"] = {"state": coverage}
    board = report["collection"]["parent_board"]
    [parent] = board["groups"]
    parent.update(market="US", strength=85, temperature="热")
    board["groups"].append(parent | {"name": "Neutral fixture", "strength": 50})
    stamp = report["board_version"] = board["version"] = cutoff.isoformat()
    save_crypto_bridge(revision, report, selection, native)
    now = cutoff + timedelta(minutes=46 if coverage == "pending" else 1)
    service, _, _ = approval_case(tmp_path, root=root, clock=lambda: now)
    reading = {
        "observed_at": stamp,
        "page_timestamp": stamp,
        "complete": True,
        "rows": [row | {"version": "v2"} for row in board["groups"]],
    }
    scan = {
        "group": group["name"],
        "row_date": DATA_DAY,
        "version": ["class", "v2"],
        "observed_at": stamp,
        "complete": coverage == "pending",
    }
    _wave_pool(service, board_observations=[reading], member_observations=[scan])
    inspection = service.inspect_report(DAY)

    if coverage == "pending":
        assert inspection["wave_ready"]
        assert inspection["pending_drill_classes"] == [group["name"]]
        assert group["name"] not in inspection["ready_classes"]
        assert not any(item.get("approve_token") for item in inspection["items"])
        with readonly_store(service.database) as store:
            [body] = store.execute(
                "SELECT body FROM plans WHERE id = ?", (inspection["plan_id"],),
            ).fetchone()
        assert json.loads(body)["lines"] == []
        return

    assert group["name"] in inspection["ready_classes"], inspection
    [item] = inspection["items"]
    assert (item["code"], item["state"]) == ("US.ABC", "actionable"), item
    assert item["approve_token"]
    receipt = service.decide(**request_for(item, inspection))
    assert (receipt["status"], receipt["item"]["state"]) == ("ok", "active")
    now += timedelta(minutes=1)
    refreshed_at = now.isoformat()
    refresh = reading | {"observed_at": refreshed_at, "page_timestamp": refreshed_at}
    _wave_pool(
        service, board_observations=[reading, refresh], member_observations=[scan],
    )
    refreshed = service.inspect_report(DAY)
    assert group["name"] in refreshed["ready_classes"]
    assert (refreshed["revision"], refreshed["plan_id"]) == (
        inspection["revision"], inspection["plan_id"],
    )


def test_revised_report_rejects_old_click_and_does_not_dispatch_queued_order(tmp_path):
    import json
    from datetime import timedelta
    from shutil import copytree

    from test_paper_crypto_exec import FilledOpenD, binance_writes
    from test_paper_crypto_exit import publish_fixture
    from test_paper_crypto_plan import save_crypto_bridge
    from test_paper_entry import OPEN

    from trend_v3.paper_approval import ApprovalStaleError

    now = OPEN - timedelta(minutes=10)
    sdk = FilledOpenD()
    service, _, http = approval_case(
        tmp_path, eth=True, stock=True, sdk=sdk, cutoff=now, clock=lambda: now,
    )
    first = service.inspect_report(DAY)
    items = {item["code"]: item for item in first["items"]}
    assert seed_scheduled_preopen(service, request_for(items["US.ABC"], first))["item"][
        "state"
    ] == ("queued_preopen")
    old_click = request_for(items["CC.ETHUSDT"], first)

    now += timedelta(minutes=2)
    report, selection, info = service.latest_report(DAY, source_only=True)
    initial = service.evidence / DAY / "v02"
    revised = copytree(initial, initial.with_name("v03"))
    native = json.loads((revised / "bridge-fixture-native.json").read_bytes())
    [short] = report["short"]
    report["short"] = []
    for parent in report["collection"]["parent_board"]["groups"]:
        if parent["name"] == short["name"]:
            parent["strength"] = 50
    # ETH is the last native observation in this fixture.
    selection = json.loads(json.dumps(selection).replace("/v02/", "/v03/"))
    bridge = selection["daily_bridge"]
    assert bridge["observations"].pop()["code"] == "ETH"
    assert native["data"].pop()["tickerSymbol"] == "ETH"
    report["cutoff"] = now.isoformat()
    selection.update(revision="v03", cutoff=report["cutoff"])
    bridge.update(revision="v03", cutoff=report["cutoff"])
    info = info | {"revision": "v03", "cutoff": report["cutoff"]}
    save_crypto_bridge(revised, report, selection, native)
    publish_fixture(tmp_path, (report, selection, info, revised))

    with pytest.raises(ApprovalStaleError):
        service.decide(**old_click)
    now = OPEN
    assert service.dispatch_due_openings(DAY) == []
    second = service.inspect_report(DAY)
    assert second["revision"] == "v03"
    assert second["plan_id"] and second["plan_id"] != first["plan_id"]
    assert not any(item["code"] in {"ETH", "CC.ETHUSDT"} for item in second["items"])
    assert not sdk.writes and not binance_writes(http)


def test_neutral_class_can_create_plan_without_actionable_items(tmp_path):
    from test_paper_entry import save_bridge_fixture

    service, _, _ = _wave_report(tmp_path, unfinished=True, partial_note=False)
    projection, selection, info = service.latest_report(DAY)
    [candidate] = projection["long"]
    candidate.pop("coverage")
    edition = service.evidence / DAY / info["revision"]
    save_bridge_fixture(edition, projection, selection)
    parent = projection["collection"]["parent_board"]["groups"][0]
    scan = {
        "group": candidate["name"],
        "row_date": parent["row_date"],
        "observed_at": info["cutoff"],
    }
    _wave_pool(service, member_observations=[scan | {"complete": False}])
    waiting = service.inspect_report(DAY, now=NOW)
    assert waiting["ready_classes"] == ["A股"]
    assert waiting["pending_drill_classes"] == [candidate["name"]]
    assert waiting["plan_id"] and not any(
        item.get("approve_token") for item in waiting["items"]
    )

    _wave_pool(service, member_observations=[scan | {"complete": True}])
    ready = service.inspect_report(DAY, now=NOW)
    assert ready["plan_id"] and ready["openings_ready"]
    assert any(item.get("approve_token") for item in ready["items"])
    assert not list(tmp_path.rglob("*.paper-handoff.json"))


def test_waiting_wave_hides_old_approval_and_refuses_old_signed_click(tmp_path):
    from trend_v3.paper_approval import ApprovalWindowError

    service, _, broker = approval_case(tmp_path)
    initial = service.inspect_report(DAY)
    [item] = initial["items"]
    value = request_for(item, initial)
    assert item["state"] == "actionable"
    _wave_pool(
        service,
        board_observations=[
            {
                "observed_at": NOW.isoformat(),
                "page_indicator": "flashing_yellow",
            }
        ],
    )
    waiting = service.inspect_report(DAY)
    assert not waiting["wave_ready"]
    [blocked] = waiting["items"]
    assert blocked["state"] == "blocked" and blocked["reason"] == "wave_not_ready"
    assert "approve_token" not in blocked and "deny_token" not in blocked
    with pytest.raises(ApprovalWindowError):
        service.decide(**value)
    from test_paper_crypto_exec import binance_writes

    assert not binance_writes(broker)


def test_verified_due_exit_and_ready_opening_are_independent_on_flashing_board(
    tmp_path, monkeypatch
):
    from trend_v3 import paper_approval

    service, _, broker = _wave_report(tmp_path)
    initial = service.inspect_report(DAY)
    [opening] = initial["items"]
    assert opening["state"] == "actionable"
    monkeypatch.setattr(
        paper_approval,
        "retained_exits",
        lambda *args: [{
            "code": "HK.TEST", "market": "HK", "state": "due", "position": "fixture",
            "instrument_id": "fixture-hk", "quantity": "100",
            "proof": {"data_date": "2026-11-23", "labels": ["危险信号"]},
            "origin": {
                "attempt": "fixture-attempt", "plan": "fixture-plan",
                "account": "fixture-account", "account_identity": "fixture-identity",
                "account_scope": {"identity": "fixture-identity"}, "currency": "HKD",
                "economic_instrument": "HK.TEST", "lot": 100, "average_entry": "20",
                "open_fills": {
                    "fixture-attempt": {
                        "order": "1", "quantity": 100, "notional": "2000",
                    },
                },
            },
        }],
    )
    _wave_pool(
        service,
        board_observations=[
            {"observed_at": NOW.isoformat(), "page_indicator": "flashing_yellow"}
        ],
    )

    waiting = service.inspect_report(DAY)
    assert waiting["wave_ready"] and waiting["ready_classes"] == ["A股"]
    assert waiting["openings_ready"]
    [ready] = [item for item in waiting["items"] if not item.get("is_exit")]
    assert ready["state"] == "actionable"
    assert ready.get("approve_token") and ready.get("deny_token")
    assert ready["item_id"] == opening["item_id"]

    from test_paper_crypto_exec import binance_writes

    assert not binance_writes(broker)


def test_service_keeps_ready_class_actionable_on_flashing_board(tmp_path):
    service, _, _ = _wave_report(tmp_path)
    initial = service.inspect_report(DAY, now=NOW)
    assert initial["wave_ready"] and initial["plan_id"]
    _wave_pool(
        service,
        board_observations=[
            {
                "observed_at": NOW.isoformat(),
                "page_indicator": "flashing_yellow",
            }
        ],
    )
    waiting = service.inspect_report(DAY, now=NOW)
    assert waiting["wave_ready"]
    assert any(item.get("approve_token") for item in waiting["items"])
    assert service.dispatch_due_openings(DAY, now=NOW) == []


@pytest.mark.parametrize("new_version", [False, True])
def test_required_scan_follows_current_archived_parent_version_and_changes(
    tmp_path, new_version
):
    from datetime import timedelta

    from trend_v3.market_calendars import builtin_applicability

    service, _, _ = _wave_report(tmp_path)
    target = builtin_applicability(DAY)["targets"]["HK"]
    parent = {
        "name": "港股",
        "market": "HK",
        "row_date": target,
        "strength": 80,
        "temperature": "热",
    }
    older = parent | {"source": "fixture/old", "version": "a"}
    changed = parent | {
        "source": "fixture/new",
        "version": "b" if new_version else "a",
        "strength": 85,
    }
    first_at = NOW - timedelta(minutes=12)
    second_at = NOW - timedelta(minutes=5)
    boards = [
        {"observed_at": at.isoformat(), "page_timestamp": at.isoformat(), "rows": [row]}
        for at, row in ((first_at, older), (second_at, changed))
    ]
    scan = {
        "group": "港股",
        "row_date": target,
        "version": ["class", "a"],
        "observed_at": (first_at + timedelta(minutes=2)).isoformat(),
        "complete": True,
    }
    projection = {
        "collection": {"parent_board": {"groups": [parent]}},
        "board_version": second_at.isoformat(),
    }
    artifacts = (projection, {}, {"revision": "v02", "cutoff": NOW.isoformat()})
    _wave_pool(service, board_observations=boards, member_observations=[scan])
    inspection = service.evaluate_wave_readiness(DAY, artifacts, None, NOW)
    assert inspection["wave_ready"] is (not new_version)
    assert inspection["pending_drill_classes"] == (["港股"] if new_version else [])
    fresh = scan | {
        "observed_at": NOW.isoformat(),
        "version": ["class", changed["version"]],
    }
    _wave_pool(service, board_observations=boards, member_observations=[scan, fresh])
    assert service.evaluate_wave_readiness(DAY, artifacts, None, NOW)["wave_ready"]


def test_partial_archived_parent_reread_preserves_completed_scan(tmp_path):
    from datetime import timedelta

    from trend_v3.market_calendars import builtin_applicability

    service, _, _ = _wave_report(tmp_path)
    target = builtin_applicability(DAY)["targets"]["HK"]
    parent = {
        "name": "港股", "market": "HK", "row_date": target, "version": "a",
        "strength": 85, "temperature": "热", "signals": [],
    }
    first = NOW - timedelta(minutes=12)
    reread = NOW - timedelta(minutes=5)
    boards = [
        {"observed_at": first.isoformat(), "page_timestamp": first.isoformat(),
         "rows": [parent]},
        {"observed_at": reread.isoformat(), "page_timestamp": reread.isoformat(),
         "rows": [{"name": "港股", "strength": None, "temperature": None,
                   "signals": None, "row_date": None, "version": "a"}]},
    ]
    _wave_pool(service, board_observations=boards, member_observations=[{
        "group": "港股", "row_date": target, "version": ["class", "a"],
        "complete": True, "observed_at": (first + timedelta(minutes=2)).isoformat(),
    }])
    projection = {"collection": {"parent_board": {"groups": [parent]}}}
    readiness = service.evaluate_wave_readiness(
        DAY, (projection, {}, {"revision": "v02", "cutoff": NOW.isoformat()}),
        None, NOW,
    )
    assert readiness["wave_ready"] and readiness["ready_classes"] == ["港股"]
    assert readiness["pending_drill_classes"] == []


@pytest.mark.parametrize("board_time", ["11/23 15:50", "11-23 15:50", "unstamped"])
def test_unsettled_display_timestamp_keeps_ready_classes_available(
    tmp_path, board_time
):
    service, _, _ = _wave_report(tmp_path)
    projection, selection, info = service.latest_report(DAY)
    projection["board_version"] = board_time
    _wave_pool(service)
    assert service.evaluate_wave_readiness(
        DAY, (projection, selection, info), None, NOW
    )["wave_ready"]


def test_pending_held_exit_does_not_delay_ready_classes(tmp_path):
    from datetime import timedelta

    from trend_v3.paper_exit import SCHEMA

    service, _, _ = _wave_report(tmp_path)
    projection, selection, info = service.latest_report(DAY)
    selection["held_exits"] = {
        "schema": SCHEMA,
        "date": DAY,
        "revision": info["revision"],
        "release": info["source"]["commit"],
        "cutoff": info["cutoff"],
        "rows": [{"state": "pending", "code": "HK.TEST"}],
    }
    _wave_pool(service)
    artifacts = (projection, selection, info)
    result = service.evaluate_wave_readiness(DAY, artifacts, None, NOW)
    assert result["wave_ready"] and result["pending_exit_codes"] == ["HK.TEST"]
    assert service.evaluate_wave_readiness(
        DAY, artifacts, None, NOW + timedelta(minutes=45)
    )["wave_ready"]


def test_fallback_excludes_pending_class_lines_from_its_plan(tmp_path):
    import json
    import sqlite3
    from datetime import timedelta

    service, _, _ = _wave_report(tmp_path, unfinished=True)
    _wave_pool(service)
    result = service.inspect_report(DAY, now=NOW + timedelta(minutes=45))
    assert result["wave_ready"] and result["pending_drill_classes"]
    [blocked] = result["items"]
    assert blocked["state"] == "blocked" and blocked["reason"] == "wave_not_ready"
    with sqlite3.connect(service.database) as db:
        [body] = db.execute(
            "SELECT body FROM plans WHERE id=?", (result["plan_id"],)
        ).fetchone()
    assert json.loads(body)["lines"] == []


def test_malformed_plan_exit_row_does_not_crash_wave_inspection(tmp_path):
    service, _, _ = _wave_report(tmp_path)
    artifacts = service.latest_report(DAY)
    _wave_pool(service)
    assert service.evaluate_wave_readiness(DAY, artifacts, {"held_exits": [{}]}, NOW)[
        "wave_ready"
    ]


@pytest.mark.parametrize("display_error", ["disk", "sqlite"])
def test_scheduled_inspection_retries_failed_display_for_same_plan(
    tmp_path, monkeypatch, display_error,
):
    import json
    import sqlite3

    from test_interactive_notify import CardHTTP, decision_buttons, make_notifier

    service, reader, _ = _wave_report(tmp_path)
    _wave_pool(service)
    original = reader.read_bytes()
    refresh = service.refresh_report
    attempts = []

    def interrupted_once(report_date, *, now):
        attempts.append(report_date)
        if len(attempts) == 1:
            if display_error == "sqlite":
                raise sqlite3.OperationalError("fixture display projection unavailable")
            raise OSError("fixture display disk write failed")
        return refresh(report_date, now=now)

    monkeypatch.setattr(service, "refresh_report", interrupted_once)
    failed = service.inspect_report(DAY)
    assert failed["display_synced"] is False and reader.read_bytes() == original
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    assert notifier.notify_if_needed(failed, now=NOW) == "om_1"
    assert decision_buttons(json.loads(http.messages[0]["content"]))
    item_id = next(
        item["item_id"] for item in failed["items"] if item.get("approve_token")
    )
    assert notifier.store.confirms_action(
        DAY, failed["revision"], failed["plan_id"], "om_1", item_id,
    )
    assert notifier.sync_latest_card(
        failed, message_id="om_1", now=NOW, feedback={item_id: "fixture receipt"},
    )
    [(message_id, patch)] = http.patches
    assert message_id == "om_1" and "fixture receipt" in json.dumps(patch)
    assert attempts == [DAY] and reader.read_bytes() == original
    recovered = service.inspect_report(DAY)
    assert (
        recovered["display_synced"] is True
        and recovered["plan_id"] == failed["plan_id"]
    )
    assert reader.read_bytes() != original
    assert attempts == [DAY, DAY]


def test_inspection_recovers_interrupted_display_pair(tmp_path, monkeypatch):
    from datetime import timedelta

    from trend_v3 import paper_report

    service, reader, _ = _wave_report(tmp_path)
    _wave_pool(service)
    initial = service.inspect_report(DAY)
    assert initial["display_synced"]
    correct_reader = reader.read_bytes()
    previous_reader = correct_reader + b"\n"
    manifest = service.evidence / DAY / initial["revision"] / "paper-display.json"
    previous_manifest = manifest.read_bytes()
    atomic = paper_report.atomic_private
    atomic(reader, previous_reader)
    later = NOW + timedelta(seconds=1)

    def skip_reader(path, raw):
        if path == reader:
            raise OSError("fixture reader replacement interrupted")
        atomic(path, raw)

    with monkeypatch.context() as patch:
        patch.setattr(paper_report, "atomic_private", skip_reader)
        with pytest.raises(OSError, match="fixture reader replacement interrupted"):
            service.refresh_report(DAY, now=later)
    assert reader.read_bytes() == previous_reader
    assert manifest.read_bytes() != previous_manifest
    with pytest.raises(ValueError):
        service.latest_report(DAY)
    assert reader.read_bytes() == previous_reader

    original = manifest.with_name("reader-original.html")
    frozen_bytes = original.read_bytes()
    atomic(original, frozen_bytes + b"tampered")
    with pytest.raises(ValueError, match="artifact digest does not match"):
        service.inspect_report(DAY, now=later)
    assert reader.read_bytes() == previous_reader
    atomic(original, frozen_bytes)

    recovered = service.inspect_report(DAY, now=later)
    assert recovered["display_synced"] and recovered["plan_id"] == initial["plan_id"]
    assert reader.read_bytes() == correct_reader
    assert service.latest_report(DAY)[2]["revision"] == initial["revision"]


@pytest.mark.parametrize(
    "extra", [{}, {"state": "unrecognized"}, {"state": "due"},
              {"state": "pending", "product": "crypto"}],
)
def test_incomplete_exit_row_stays_unavailable_when_plan_is_formulated(tmp_path, extra):
    import json
    from datetime import timedelta

    from test_interactive_notify import CardHTTP, decision_buttons, make_notifier
    from test_paper_entry import update_selection

    from trend_v3.paper_exit import CAPTURED_SCHEMA

    service, _, _ = _wave_report(tmp_path)
    _, selection, info = service.latest_report(DAY)
    selection["held_exits"] = {
        "schema": CAPTURED_SCHEMA,
        "date": DAY,
        "revision": info["revision"],
        "release": info["source"]["commit"],
        "cutoff": info["cutoff"],
        "records": [],
        "rows": [{"code": "HK.TEST", "position": "fixture-position"} | extra],
    }
    update_selection(service.evidence / DAY / info["revision"], selection)
    _wave_pool(service, board_observations=[{
        "observed_at": NOW.isoformat(), "page_indicator": "flashing_yellow",
    }])
    waiting = service.inspect_report(DAY)
    assert waiting["wave_ready"]
    result = waiting
    assert result["wave_ready"]
    [exit_item] = [item for item in result["items"] if item.get("is_exit")]
    assert exit_item["code"] == "HK.TEST" and exit_item["state"] == "blocked"
    assert "approve_token" not in exit_item and "deny_token" not in exit_item

    assert result["display_synced"]
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    assert notifier.notify_if_needed(result, now=NOW + timedelta(minutes=45)) == "om_1"
    [message] = http.messages
    [opening] = [item for item in result["items"] if not item.get("is_exit")]
    assert {
        button["value"]["item_id"]
        for button in decision_buttons(json.loads(message["content"]))
    } == {opening["item_id"]}


@pytest.mark.parametrize(
    "exit_state", ["actionable", "filled", "denied", "queued_preopen", "cli"]
)
def test_same_revision_wave_expands_without_losing_exit_state(
    tmp_path, monkeypatch, capsys, exit_state,
):
    import json
    from datetime import timedelta
    from hashlib import sha256

    from test_interactive_notify import CardHTTP, decision_buttons, make_notifier
    from test_paper_crypto_exec import binance_writes
    from test_paper_crypto_exit import (
        btc_exit_observation,
        fill_reduction,
        open_crypto,
        prepare_exits,
        publish_fixture,
    )
    from test_paper_entry import NATIVE_SESSION, frozen_bridge, private_input

    from trend_v3 import paper_cli, paper_entry
    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
    from trend_v3.paper_authority import read_json
    from trend_v3.paper_futu import FutuPaperBroker

    original_tab = exit_state == "cli"
    if original_tab:
        exit_state = "actionable"
    cutoff = NOW.replace(hour=1, minute=0)
    opened = open_crypto(
        tmp_path, monkeypatch, capsys, eth=False,
        start_at=cutoff - timedelta(minutes=10),
    )
    opened.clock.at = cutoff
    evidence = prepare_exits(
        opened.root, cutoff, "v03", [btc_exit_observation(opened)]
    )
    _, exit_selection, info, directory = evidence

    input_home = tmp_path / "candidate-fixture"
    input_home.mkdir()
    _, _, _, candidate, selection = frozen_bridge(
        input_home, [("ABC", "US", "qualified")], cutoff_at=cutoff
    )
    # Bind the independent stock candidate's provenance to the exit report.
    native = "bridge-fixture-native.json"
    document = read_json(candidate / native)
    [record] = document["data"]
    record.update(asset="HK", tickerSymbol="00005")
    native_hash = sha256(private_input(directory, native, document).read_bytes())
    projection = read_json(candidate / "reader-projection.json")
    [group] = projection["long"]
    group.pop("coverage")
    group["name"] = "港股"
    [asset] = group["direct"]
    asset.update(market="HK", currency="HKD", code="00005")

    targets = builtin_applicability(DAY)["targets"]
    projection["board_version"] = cutoff.isoformat()
    collection = projection["collection"]
    collection["targets"]["CRYPTO"] = evidence[0]["collection"]["targets"]["CRYPTO"]
    collection["target_evidence"]["CRYPTO"] = evidence[0]["collection"][
        "target_evidence"
    ]["CRYPTO"]
    parent = collection["parent_board"]["groups"][0]
    collection["targets"]["HK"] = collection["targets"]["US"]
    collection["target_evidence"]["HK"] = collection["target_evidence"]["US"]
    collection["parent_board"]["version"] = projection["board_version"]
    parent.update(
        name="港股", market="HK", row_date=targets["HK"], strength=85, temperature="热",
    )
    collection["parent_board"]["groups"].append({
        "name": "A股", "market": "CN", "row_date": targets["CN"],
        "strength": 85, "temperature": "热",
    })
    selection["revision"] = "v03"
    bridge = selection["daily_bridge"]
    bridge["revision"] = "v03"
    [observation] = bridge["observations"]
    observation.update(market="HK", currency="HKD", code="00005", group="港股")
    [source] = observation["sources"]
    source["sha256"] = native_hash.hexdigest()
    source["path"] = source["path"].replace("/v02/", "/v03/")
    for fact in observation["facts"].values():
        fact["source"] = fact["source"].replace("/v02/", "/v03/")
    selection["held_exits"] = exit_selection["held_exits"]
    publish_fixture(tmp_path, evidence)
    test_paper_entry.save_bridge_fixture(directory, projection, selection)

    settings_path = tmp_path / ".config/trend-v3/paper-entry/settings.json"
    settings = read_json(settings_path)
    settings["accounts"]["paper-us"].update(trade_market="HK", currency="HKD")
    private_input(settings_path.parent, settings_path.name, settings)
    sdk = PlanningOpenD(market="HK", lot=100)
    monkeypatch.setattr(
        paper_cli, "FutuPaperBroker",
        lambda settings, **options: FutuPaperBroker(settings, sdk=sdk, **options),
    )

    if exit_state == "queued_preopen":
        plan_exit_line = paper_entry.plan_exit_line
        opens = cutoff.replace(hour=9, minute=30)

        def exit_opening(*args, **kwargs):
            line, reason = plan_exit_line(*args, **kwargs)
            return (line | {"opens_at": opens.isoformat()} if line else None), reason

        monkeypatch.setattr(paper_entry, "plan_exit_line", exit_opening)

    service = ApprovalService(
        ApprovalConfig(home=tmp_path, data_root=opened.root, release_pin=RELEASE),
        ActionSigner(b"test-key" * 4),
        clock=lambda: opened.clock.at,
    )
    hk_scan = {
        "group": "港股", "row_date": targets["HK"], "observed_at": cutoff.isoformat(),
    }
    _wave_pool(service, member_observations=[hk_scan | {"complete": False}])
    opened.http.calls.clear()
    initial = service.inspect_report(DAY)
    assert initial["wave_ready"] and not initial["openings_ready"]
    assert initial["pending_drill_classes"] == ["港股", "A股"]
    [exit_item] = [item for item in initial["items"] if item.get("is_exit")]
    assert exit_item["state"] == "actionable"
    if exit_state in {"filled", "queued_preopen"}:
        fill_reduction(opened.http, order_id=62103, remaining="0.0013")
    if exit_state != "actionable":
        opened.clock.at = cutoff + timedelta(minutes=10)
        initial = service.inspect_report(DAY)
        [exit_item] = [item for item in initial["items"] if item.get("is_exit")]
        action = "deny" if exit_state == "denied" else "approve"
        request = request_for(exit_item, initial, action)
        receipt = (
            seed_scheduled_preopen(service, request)
            if exit_state == "queued_preopen"
            else service.decide(**request)
        )
        assert receipt["item"]["state"] == exit_state

    http = CardHTTP()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=service.inspect_report,
    )
    send_initial = exit_state == "actionable"
    if send_initial:
        assert notifier.notify_if_needed(initial, now=cutoff) == "om_1"

    opened.clock.at = cutoff + timedelta(minutes=45)
    _wave_pool(service, member_observations=[hk_scan | {"complete": True}])
    if original_tab:
        with pytest.raises(SystemExit) as stopped:
            paper_cli.main([
                "--session", NATIVE_SESSION, "--report-date", DAY,
                "plan", "--handoff", "fixture-handoff",
            ])
        assert stopped.value.code == 2
        assert service._current(DAY)[0]["id"] == initial["plan_id"]
    expanded = service.inspect_report(DAY)
    assert expanded["openings_ready"] and expanded["revision"] == initial["revision"]
    assert expanded["plan_id"] != initial["plan_id"]
    [opening] = [item for item in expanded["items"] if not item.get("is_exit")]
    [retained] = [item for item in expanded["items"] if item.get("is_exit")]
    assert (opening["code"], opening["state"]) == (
        "HK.00005", "actionable"
    ), opening.get("reason")
    assert retained["item_id"] == exit_item["item_id"]
    assert retained["state"] == exit_state
    assert retained["quantity"] == exit_item["quantity"]
    if send_initial:
        assert notifier.notify_if_needed(expanded, now=opened.clock.at) == "om_2"
        [(target, previous_card)] = http.patches
        assert target == "om_1" and "已被" not in str(previous_card)
        buttons = [button["value"] for button in decision_buttons(previous_card)]
        assert {button["action"] for button in buttons} == {"approve", "deny"}
        assert {button["item_id"] for button in buttons} == {retained["item_id"]}
        assert {button["plan_id"] for button in buttons} == {expanded["plan_id"]}
        new_card = json.loads(http.messages[1]["content"])
        assert "已被" not in str(new_card)
        new_items = {
            button["value"]["item_id"] for button in decision_buttons(new_card)
        }
        assert new_items == {opening["item_id"]}
    if exit_state == "filled":
        assert retained["order_id"] == "62103"
    if exit_state == "queued_preopen":
        assert service.next_opening_wake(DAY) == opens
        opened.clock.at = opens
        results = service.dispatch_due_openings(DAY)
        [result] = results
        assert result["state"] == "filled", result.get("reason")
        assert not service.dispatch_due_openings(DAY)

        from trend_v3.kelly_paper_source import (
            authorized_attempt,
            execution_snapshot,
            frozen_report,
        )

        report = frozen_report(opened.root, DAY, "v03", RELEASE)
        snapshot = execution_snapshot(service.database, report)
        [attempt] = [
            attempt for attempt in snapshot.attempts
            if attempt["plan"] == expanded["plan_id"]
        ]
        verified, line, _, _ = authorized_attempt(attempt["token"], snapshot)
        assert verified["order_id"] == "62103" and line["item"] == exit_item["item_id"]
    writes = [
        path for path, _ in binance_writes(opened.http) if path == "/fapi/v1/order"
    ]
    assert len(writes) == int(exit_state in {"filled", "queued_preopen"})
    with monkeypatch.context() as patch:
        def unexpected_plan(*args, **kwargs):
            pytest.fail("unchanged readiness incorrectly replanned")

        patch.setattr(service, "_plan_for_inspection", unexpected_plan)
        assert service.inspect_report(DAY)["plan_id"] == expanded["plan_id"]


@pytest.mark.parametrize("expired", [False, True], ids=["dispatch", "expired"])
def test_wave_expansion_preserves_pending_intraday_dispatch(
    tmp_path, monkeypatch, capsys, expired,
):
    import json
    from datetime import timedelta

    from test_paper_crypto_exec import binance_writes, fill_orders

    from trend_v3 import paper_approval, paper_cli
    from trend_v3.paper_entry import late_deadline

    now = NOW
    ready = ["Verified board group"]

    def readiness(*_args):
        return {
            "wave_ready": True,
            "openings_ready": True,
            "ready_classes": ready.copy(),
            "waiting_classes": [],
            "pending_drill_classes": [] if len(ready) == 2 else ["Short crypto"],
        }

    monkeypatch.setattr(paper_approval, "wave_readiness", readiness)
    monkeypatch.setattr(paper_cli, "utc_now", lambda: now)
    service, _, http = approval_case(tmp_path, eth=True, clock=lambda: now)
    initial = service.inspect_report(DAY)
    plan = service._current(DAY)[0]
    [line] = plan["lines"]
    assert line["code"] == "CC.BTCUSDT"
    assert initial["plan_id"] == plan["id"]
    fill_orders(http, {"BTCUSDT": (62101, line["quantity"], "198")})

    now += timedelta(seconds=2)
    reply = test_paper_entry.approval(
        plan, now, owner=plan["owner"], session=plan["session"],
        delivered_at=NOW.isoformat(), late_timing_disclosed=True,
    )
    scope = service._plan_scope(DAY, plan, target_revision=plan["report_version"])
    with service._live(scope, DAY, reply=reply) as entry:
        decision = entry.record_reply(plan["id"], reply, now=now)
        assert decision["late_items"] == [line["item"]]
        ready.append("Short crypto")
        now = late_deadline(line, now) if expired else now + timedelta(seconds=1)
        during = service.inspect_report(DAY)

        paper_cli.submit_late(
            entry, plan, reply, decision, replies=list,
            record=lambda _: pytest.fail("unexpected withdrawal"), seen=set(),
        )
        [receipt] = json.loads(capsys.readouterr().out)["results"]
        writes = [
            path for path, _ in binance_writes(http) if path == "/fapi/v1/order"
        ]
        if expired:
            assert writes == []
            assert during["plan_id"] != plan["id"]
            items = {item["code"]: item for item in during["items"]}
            assert items["CC.BTCUSDT"]["reason"] == "late_dispatch_deadline"
            assert items["CC.ETHUSDT"]["state"] == "actionable"
            return

        assert receipt["state"] == "filled", receipt.get("reason")
        assert writes == ["/fapi/v1/order"]
        assert during["plan_id"] == plan["id"]
        assert next(
            item for item in during["items"] if item["code"] == "CC.BTCUSDT"
        )["state"] == "queued_preopen"

    expanded = service.inspect_report(DAY)
    assert expanded["plan_id"] != plan["id"]
    items = {item["code"]: item for item in expanded["items"]}
    assert items["CC.ETHUSDT"]["state"] == "actionable"
    retained = items["CC.BTCUSDT"]
    assert (retained["state"], retained["order_id"], retained["filled"]) == (
        "filled", "62101", line["quantity"],
    )


def service_wave_case(home, monkeypatch, capsys, *, at=None, make_plan=True):
    import json
    from datetime import timedelta
    from types import SimpleNamespace

    from test_paper_crypto_exec import FilledOpenD

    from trend_v3 import paper_approval

    clock = SimpleNamespace(now=at or test_paper_entry.OPEN - timedelta(seconds=20))
    root, live, *_ = crypto_bridge(home, eth=True, stock=True, cutoff=clock.now)
    upload = home / ".config/trend-animals/daily-state" / f"{DAY}.upload.json"
    receipt = json.loads(upload.read_bytes())
    sdk = FilledOpenD()
    service, _, _ = approval_case(
        home, eth=True, stock=True, root=root, sdk=sdk, clock=lambda: clock.now,
    )
    test_paper_entry.private_input(upload.parent, upload.name, receipt)
    _wave_pool(service)
    wave = SimpleNamespace(ready=True, classes=["Verified board group"])

    def readiness(*_args):
        return {
            "wave_ready": wave.ready,
            "openings_ready": wave.ready,
            "ready_classes": wave.classes.copy(),
            "waiting_classes": [],
            "pending_drill_classes": [] if len(wave.classes) > 1 else ["Short crypto"],
        }

    monkeypatch.setattr(paper_approval, "wave_readiness", readiness)
    plan = None
    if make_plan:
        initial = service.inspect_report(DAY)
        plan = service._current(DAY)[0]
        assert initial["plan_id"] == plan["id"]
        assert {line["code"] for line in plan["lines"]} == {"US.ABC", "CC.BTCUSDT"}

    def decision(code, action="approve"):
        inspection = service.inspect_report(DAY)
        item = next(row for row in inspection["items"] if row["code"] == code)
        return request_for(item, inspection, action)

    return SimpleNamespace(
        service=service, clock=clock, wave=wave, plan=plan, decision=decision, sdk=sdk,
    )


def test_daemon_rechecks_wave_before_dispatching_approved_opening(
    tmp_path, monkeypatch, capsys,
):
    from trend_v3.paper_store import readonly_store

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    initial = case.service.inspect_report(DAY)
    [stock] = [item for item in initial["items"] if item["code"] == "US.ABC"]
    approved = seed_scheduled_preopen(case.service, request_for(stock, initial))
    assert approved["item"]["state"] == "queued_preopen"
    case.wave.ready = False
    case.clock.now = test_paper_entry.OPEN
    [outcome] = case.service.dispatch_due_openings(DAY)
    assert outcome["reason"] == "wave_not_ready"
    assert not case.sdk.writes
    with readonly_store(case.service.database) as store:
        assert store.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
        assert store.execute("SELECT count(*) FROM decisions").fetchone() == (0,)
    case.wave.ready = True
    [outcome] = case.service.dispatch_due_openings(DAY)
    assert outcome["state"] == "filled"
    assert [order["code"] for order in case.sdk.writes] == ["US.ABC"]


def test_service_rejects_waiting_class_without_skipping_approved_opening(
    tmp_path, monkeypatch, capsys,
):
    from trend_v3.paper_approval import ApprovalWindowError
    from trend_v3.paper_store import readonly_store

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    case.wave.classes.append("Short crypto")
    waiting = case.decision("CC.ETHUSDT")
    stock = case.decision("US.ABC")
    assert (
        seed_scheduled_preopen(case.service, stock)["item"]["state"] == "queued_preopen"
    )
    case.wave.classes.remove("Short crypto")
    with pytest.raises(ApprovalWindowError):
        case.service.decide(**waiting)
    case.clock.now = test_paper_entry.OPEN
    [filled] = case.service.dispatch_due_openings(DAY)
    assert filled["state"] == "filled"
    assert [order["code"] for order in case.sdk.writes] == ["US.ABC"]
    with readonly_store(case.service.database) as store:
        assert store.execute("SELECT item FROM approvals").fetchall() == [
            (stock["item_id"],),
        ]
        assert store.execute("SELECT count(*) FROM replies").fetchone() == (1,)
        assert store.execute("SELECT item, state FROM attempts").fetchall() == [
            (stock["item_id"], "filled"),
        ]


@pytest.mark.parametrize("change", ["waiting", "revision"])
def test_initial_wave_lookup_does_not_publish_a_waiting_plan(
    tmp_path, monkeypatch, capsys, change,
):
    from trend_v3 import paper_approval
    from trend_v3.paper_store import readonly_store

    case = service_wave_case(tmp_path, monkeypatch, capsys, make_plan=False)
    produce = paper_approval.produce
    lookups = []

    def lookup(*args, **kwargs):
        result = produce(*args, **kwargs)
        lookups.append(args[2]["revision"])
        if change == "revision" and len(lookups) == 1:
            new_hk_wave_edition(tmp_path, case.service, case.clock.now)
        case.wave.ready = False
        return result

    monkeypatch.setattr(paper_approval, "produce", lookup)
    pending = case.service.inspect_report(DAY)
    assert pending["wave_ready"] is False
    assert pending["plan_id"] is None and pending["items"] == []
    assert pending["unavailable_reason"] == "等待行情核验"
    assert pending["revision"] == ("v02" if change == "waiting" else "v03")
    with readonly_store(case.service.database) as store:
        if store is not None:
            assert store.execute("SELECT count(*) FROM plans").fetchone() == (0,)


def new_hk_wave_edition(home, service, at, *, code="00005", currency="HKD"):
    import json
    from hashlib import sha256

    from test_paper_crypto_exit import publish_fixture
    from test_paper_entry import frozen_bridge, private_input, save_bridge_fixture

    from trend_v3.market_calendars import builtin_applicability

    fixture = home / "hk-source"
    fixture.mkdir()
    _, _, _, source, selection = frozen_bridge(
        fixture, [("ABC", "US", "qualified")], cutoff_at=at, group_name="港股",
    )
    projection = json.loads((source / "reader-projection.json").read_bytes())
    [asset] = projection["long"][0]["direct"]
    asset.update(market="HK", currency=currency, code=code)
    collection = projection["collection"]
    parent = collection["parent_board"]["groups"][0]
    parent.update(market="HK", row_date=builtin_applicability(DAY)["targets"]["HK"])
    collection["targets"]["HK"] = collection["targets"]["US"]
    collection["target_evidence"]["HK"] = collection["target_evidence"]["US"]
    selection = json.loads(json.dumps(selection).replace("/v02/", "/v03/"))
    selection["revision"] = selection["daily_bridge"]["revision"] = "v03"
    [observation] = selection["daily_bridge"]["observations"]
    observation.update(market="HK", currency=currency, code=code)
    directory = service.evidence / DAY / "v03"
    directory.mkdir(mode=0o700)
    native = "bridge-fixture-native.json"
    document = json.loads((source / native).read_bytes())
    [record] = document["data"]
    record.update(asset="HK", tickerSymbol=code)
    observation["sources"][0]["sha256"] = sha256(
        private_input(directory, native, document).read_bytes()
    ).hexdigest()
    info = json.loads((source / "report-verification.json").read_bytes()) | {
        "revision": "v03",
    }
    private_input(directory, "reader-projection.json", projection)
    private_input(directory, "selection-evidence.json", selection)
    publish_fixture(home, (projection, selection, info, directory))
    save_bridge_fixture(directory, projection, selection)


@pytest.mark.parametrize("change", ["waiting", "revision"])
def test_service_wave_expansion_refuses_stale_facts(
    tmp_path, monkeypatch, capsys, change,
):
    from trend_v3 import paper_approval

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    case.wave.classes.append("Short crypto")
    produce = paper_approval.produce
    changed = False

    def lookup(*args, **kwargs):
        nonlocal changed
        result = produce(*args, **kwargs)
        if not changed:
            changed = True
            if change == "revision":
                new_hk_wave_edition(tmp_path, case.service, case.clock.now)
            case.wave.ready = False
        return result

    monkeypatch.setattr(paper_approval, "produce", lookup)
    waiting = case.service.inspect_report(DAY)
    assert not waiting["wave_ready"] and changed
    assert not any(item.get("approve_token") for item in waiting["items"])
    assert case.service._current(DAY)[0]["id"] == case.plan["id"]
    assert not case.sdk.writes


@pytest.mark.parametrize(
    "command", ["approve", "cycle", "retry", "already-approved", "before-send",
                "blocked-class"],
)
def test_service_waiting_wave_blocks_replies_and_order_submission(
    tmp_path, monkeypatch, capsys, command,
):
    from trend_v3 import paper_entry
    from trend_v3.paper_approval import ApprovalWindowError
    from trend_v3.paper_store import readonly_store

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    stock = case.decision("US.ABC")
    plan_id = case.plan["id"]
    if command in {"retry", "already-approved", "before-send"}:
        assert (
            seed_scheduled_preopen(case.service, stock)["item"]["state"]
            == "queued_preopen"
        )
        case.clock.now = test_paper_entry.OPEN
    if command == "retry":
        place = case.sdk.place_order

        def reject(**params):
            status, rows = place(**params)
            rows[0].update(order_status="FAILED", dealt_qty=0)
            case.sdk.positions = []
            return status, rows

        with monkeypatch.context() as patch:
            patch.setattr(case.sdk, "place_order", reject)
            case.service.dispatch_due_openings(DAY)
        assert len(case.sdk.writes) == 1
    before = list(case.sdk.writes)
    with readonly_store(case.service.database) as store:
        [reply_count] = store.execute("SELECT count(*) FROM replies").fetchone()
    if command == "before-send":
        prepare = paper_entry.PaperEntry.prepare_order

        def mark_waiting(*args, **kwargs):
            case.wave.ready = False
            return prepare(*args, **kwargs)

        monkeypatch.setattr(paper_entry.PaperEntry, "prepare_order", mark_waiting)
    elif command == "blocked-class":
        case.wave.classes = ["Short crypto"]
    else:
        case.wave.ready = False
    if command in {"approve", "blocked-class"}:
        with pytest.raises(ApprovalWindowError):
            case.service.decide(**stock)
    elif command == "retry":
        scope = case.service._plan_scope(
            DAY, case.plan, target_revision=case.plan["report_version"],
        )
        with case.service._live(scope, DAY) as entry:
            [outcome] = entry.submit(
                plan_id, now=case.clock.now, opening=case.clock.now,
                item=stock["item_id"],
            )
        assert outcome["state"] in {"rejected", "skipped"}
    else:
        case.clock.now = test_paper_entry.OPEN
        outcomes = case.service.dispatch_due_openings(DAY)
        if command != "cycle":
            [outcome] = outcomes
            assert (outcome["code"], outcome["reason"]) == ("US.ABC", "wave_not_ready")
        else:
            assert outcomes == []
    assert case.sdk.writes == before
    with readonly_store(case.service.database) as store:
        [count] = store.execute("SELECT count(*) FROM replies").fetchone()
        assert count == reply_count
        if command == "before-send":
            assert store.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
            assert store.execute("SELECT count(*) FROM decisions").fetchone() == (0,)


def test_service_waiting_wave_preserves_withdrawal_through_expansion(
    tmp_path, monkeypatch, capsys,
):
    from trend_v3.paper_approval import ApprovalService
    from trend_v3.paper_store import readonly_store

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    plan_id = case.plan["id"]
    assert seed_scheduled_preopen(case.service, case.decision("US.ABC"))["item"][
        "state"
    ] == ("queued_preopen")
    withdraw = case.decision("US.ABC", "withdraw")
    case.wave.ready = False
    result = case.service.decide(**withdraw)
    assert result["item"]["state"] == "withdrawn"
    assert not case.sdk.writes
    with readonly_store(case.service.database) as store:
        assert store.execute(
            "SELECT DISTINCT quantity FROM approvals WHERE plan=?", (plan_id,),
        ).fetchall() == [("0",)]
    case.wave.ready = True
    case.wave.classes.append("Short crypto")
    restarted = ApprovalService(
        case.service.config, case.service.signer,
        broker_factory=case.service.broker_factory, clock=case.service.clock,
    )
    expanded = restarted.inspect_report(DAY)
    assert expanded["plan_id"] != plan_id
    [stock] = [item for item in expanded["items"] if item["code"] == "US.ABC"]
    assert stock["state"] == "withdrawn" and stock["reason"] == "ray_withdrawn"
    case.clock.now = test_paper_entry.OPEN
    assert restarted.dispatch_due_openings(DAY) == [] and not case.sdk.writes


def test_inspection_plans_new_revision_before_sending_feishu_card(
    tmp_path, monkeypatch, capsys,
):
    import json

    from test_interactive_notify import FeishuHTTP, make_notifier

    from trend_v3 import paper_approval
    from trend_v3.paper_futu import FutuPaperBroker

    case = service_wave_case(tmp_path, monkeypatch, capsys, at=NOW.replace(hour=10))
    case.wave.classes.append("Short crypto")
    produce = paper_approval.produce

    def lookup(*args, **kwargs):
        result = produce(*args, **kwargs)
        if args[2]["revision"] == "v02":
            new_hk_wave_edition(tmp_path, case.service, case.clock.now)
            settings = paper_settings()
            settings["accounts"]["paper-us"].update(trade_market="HK", currency="HKD")
            sdk = PlanningOpenD(market="HK", lot=100)
            monkeypatch.setattr(case.service, "broker_factory", lambda: FutuPaperBroker(
                settings, sdk=sdk, clock=lambda: case.clock.now,
            ))
        return result

    monkeypatch.setattr(paper_approval, "produce", lookup)
    inspection = case.service.inspect_report(DAY)
    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    assert notifier.notify_if_needed(inspection, now=case.clock.now) == "om_1"
    assert inspection["revision"] == "v03" and inspection["plan_id"]
    live = [item for item in inspection["items"] if item["state"] == "actionable"]
    assert len(live) == 1, inspection["items"]
    [stock] = live
    assert stock["code"] == "HK.00005"
    [message] = http.messages
    card = json.dumps(json.loads(message["content"]), ensure_ascii=False)
    assert "HK.00005" in card and "均无触发" not in card


def test_service_wave_retry_preserves_concurrent_expansion(
    tmp_path, monkeypatch, capsys,
):
    from trend_v3 import paper_approval
    from trend_v3.paper_store import readonly_store

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    case.wave.classes.append("Short crypto")
    produce = paper_approval.produce
    lookups = []
    expanding = False

    def lookup(*args, **kwargs):
        nonlocal expanding
        result = produce(*args, **kwargs)
        if not expanding:
            expanding = True
            expanded = case.service.inspect_report(DAY)
            assert expanded["plan_id"] != case.plan["id"]
            assert any(item["code"] == "CC.ETHUSDT" for item in expanded["items"])
            lookups.append(expanded["plan_id"])
            quote = case.sdk.get_market_snapshot

            def updated_quote(**params):
                status, rows = quote(**params)
                for row in rows:
                    if row["code"] == "US.ABC":
                        assert row["last_price"] == "20"
                        row["last_price"] = "21"
                return status, rows

            monkeypatch.setattr(case.sdk, "get_market_snapshot", updated_quote)
        return result

    monkeypatch.setattr(paper_approval, "produce", lookup)
    inspection = case.service.inspect_report(DAY)
    assert inspection["plan_id"] == lookups[0]
    returned = case.service._current(DAY)[0]
    [stock] = [line for line in returned["lines"] if line["code"] == "US.ABC"]
    assert stock["approved_fraction"] == "0.02"
    assert "reference_price" not in stock and "quantity" not in stock
    assert case.sdk.quote_calls == []
    assert len(lookups) == 1
    with readonly_store(case.service.database) as store:
        assert store.execute("SELECT count(*) FROM plans").fetchone() == (2,)


@pytest.mark.parametrize("start", ["before-open", "at-open", "finish-in-wake"])
def test_wave_lookup_does_not_take_the_opening_dispatch_window(
    tmp_path, monkeypatch, start,
):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta
    from threading import Event, current_thread
    from types import SimpleNamespace

    from test_paper_crypto_exec import FilledOpenD

    from trend_v3 import paper_approval

    opens = test_paper_entry.OPEN
    clock = SimpleNamespace(now=opens - timedelta(seconds=20))
    sdk = FilledOpenD()
    service, _, _ = approval_case(
        tmp_path, eth=True, stock=True, sdk=sdk, cutoff=clock.now,
        clock=lambda: clock.now,
    )
    ready = ["Verified board group"]

    def readiness(*_args):
        return {
            "wave_ready": True,
            "openings_ready": True,
            "ready_classes": ready.copy(),
            "waiting_classes": [],
            "pending_drill_classes": [] if len(ready) == 2 else ["Short crypto"],
        }

    monkeypatch.setattr(paper_approval, "wave_readiness", readiness)
    initial = service.inspect_report(DAY)
    stock = next(item for item in initial["items"] if item["code"] == "US.ABC")
    assert seed_scheduled_preopen(service, request_for(stock, initial))["item"][
        "state"
    ] == ("queued_preopen")
    ready.append("Short crypto")
    clock.now = opens if start == "at-open" else opens - timedelta(seconds=1)
    lookup_started = Event()
    inspection_ready = Event()
    dispatch_finished = Event()
    lookups = []
    produce = paper_approval.produce

    def lookup(*args, **kwargs):
        if current_thread().name.startswith("wave-inspection"):
            lookups.append(clock.now)
            if len(lookups) == 1:
                if start == "finish-in-wake":
                    clock.now = opens + timedelta(seconds=1)
                else:
                    clock.now = opens
                    lookup_started.set()
                    inspection_ready.set()
                    finished = dispatch_finished.wait(timeout=5)
                    clock.now = opens + timedelta(seconds=3)
                    assert finished, "broker planning blocked opening dispatch"
        return produce(*args, **kwargs)

    def inspect():
        try:
            return service.inspect_report(DAY)
        finally:
            inspection_ready.set()

    def dispatch():
        try:
            return service.dispatch_due_openings(DAY)
        finally:
            dispatch_finished.set()

    monkeypatch.setattr(paper_approval, "produce", lookup)
    with ThreadPoolExecutor(
        max_workers=2, thread_name_prefix="wave-inspection",
    ) as pool:
        inspection = pool.submit(inspect)
        assert inspection_ready.wait(timeout=8)
        if start == "finish-in-wake" or not lookup_started.is_set():
            result = inspection.result(timeout=8)
            assert result["plan_id"] == initial["plan_id"]
        opening = pool.submit(dispatch)
        [outcome] = opening.result(timeout=8)
        assert outcome["state"] == "filled", outcome.get("reason")
        result = inspection.result(timeout=8)

    if start == "at-open":
        assert not lookups
    if start == "before-open":
        assert result["plan_id"] != initial["plan_id"]
    expanded = service.inspect_report(DAY)
    assert expanded["plan_id"] != initial["plan_id"]
    items = {item["code"]: item for item in expanded["items"]}
    assert items["US.ABC"]["order_id"] == "paper-a"
    assert items["CC.ETHUSDT"]["state"] == "actionable"
    assert [order["code"] for order in sdk.writes] == ["US.ABC"]


@pytest.mark.parametrize("complete", [True, False])
def test_readable_board_replaces_archived_class_key_with_current_page_key(
    tmp_path, complete,
):
    from datetime import UTC, timedelta

    from trend_v3.market_calendars import builtin_applicability

    service, _, _ = _wave_report(tmp_path)
    target = builtin_applicability(DAY)["targets"]["HK"]
    parent = {
        "name": "港股", "market": "HK", "row_date": target, "version": "a",
        "source": "fixture/tile", "strength": 85, "temperature": "热", "signals": [],
    }
    first = NOW - timedelta(minutes=12)
    current = NOW - timedelta(minutes=5)
    # The collector's page version contains the original UTC offset.
    page = current.astimezone(UTC).isoformat()
    boards = [
        {"observed_at": first.isoformat(), "page_timestamp": first.isoformat(),
         "complete": True, "rows": [parent]},
        {"observed_at": current.isoformat(), "page_timestamp": page,
         "page_time_iso": current.isoformat(), "complete": complete,
         "rows": [{key: value for key, value in parent.items() if key != "version"}]},
    ]
    old_scan = {
        "group": "港股", "row_date": target, "version": ["class", "a"],
        "complete": True, "observed_at": (first + timedelta(minutes=1)).isoformat(),
    }
    projection = {"collection": {"parent_board": {"groups": [parent]}}}
    artifacts = (projection, {}, {"revision": "v02", "cutoff": NOW.isoformat()})
    _wave_pool(service, board_observations=boards, member_observations=[old_scan])
    waiting = service.evaluate_wave_readiness(DAY, artifacts, None, NOW)
    assert not waiting["wave_ready"] and waiting["pending_drill_classes"] == ["港股"]
    new_scan = old_scan | {"version": ["page", page], "observed_at": NOW.isoformat()}
    _wave_pool(
        service, board_observations=boards, member_observations=[old_scan, new_scan]
    )
    ready = service.evaluate_wave_readiness(DAY, artifacts, None, NOW)
    assert ready["wave_ready"] and ready["ready_classes"] == ["港股"]

    if complete:
        # An unchanged subset of the baseline keeps its exact archived page key.
        same_page = boards[-1] | {
            "complete": False,
            "observed_at": NOW.isoformat(),
            "page_timestamp": current.isoformat(),
        }
        _wave_pool(
            service, board_observations=[*boards, same_page],
            member_observations=[old_scan, new_scan],
        )
        assert service.evaluate_wave_readiness(DAY, artifacts, None, NOW)["wave_ready"]

    # A delayed partial observation from the older page cannot replace the newer row.
    late_old = boards[0] | {"observed_at": NOW.isoformat(), "complete": False}
    _wave_pool(
        service, board_observations=[*boards, late_old],
        member_observations=[old_scan, new_scan],
    )
    assert service.evaluate_wave_readiness(DAY, artifacts, None, NOW)["wave_ready"]


@pytest.mark.parametrize("route", ["cli", "entry"])
def test_original_tab_and_direct_planner_hold_malformed_exit(tmp_path, route):
    from test_paper_entry import update_selection

    from trend_v3 import paper_cli
    from trend_v3.paper_exit import CAPTURED_SCHEMA
    from trend_v3.paper_facts import produce

    service, _, _ = _wave_report(tmp_path)
    _, selection, info = service.latest_report(DAY)
    selection["held_exits"] = {
        "schema": CAPTURED_SCHEMA, "date": DAY, "revision": info["revision"],
        "release": info["source"]["commit"], "cutoff": info["cutoff"], "records": [],
        "rows": [{"code": "HK.TEST", "position": "fixture-position"}],
    }
    update_selection(service.evidence / DAY / info["revision"], selection)
    artifacts = service.latest_report(DAY)
    service.database.parent.mkdir(mode=0o700)
    with service._live(service._service_scope(DAY), DAY) as entry:
        if route == "cli":
            paper_cli.plan_report(entry, artifacts, service.evidence, NOW)
            plan = service._current(DAY)[0]
        else:
            report, facts = produce(*artifacts, service.evidence, entry.broker, NOW)
            facts["held_exits"] = selection["held_exits"]["rows"]
            plan = entry.plan(report, facts, now=NOW)
    [exit_row] = plan["held_exits"]
    assert (exit_row["code"], exit_row["state"]) == ("HK.TEST", "pending")
    assert exit_row["reason"] == "exit_origin_or_order_unverified"
    assert [line["code"] for line in plan["lines"]] == ["CC.BTCUSDT"]


def test_transient_opening_dispatch_leaves_display_lock_free(
    tmp_path, monkeypatch, capsys,
):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    initial = case.service.inspect_report(DAY)
    stock = next(item for item in initial["items"] if item["code"] == "US.ABC")
    assert seed_scheduled_preopen(case.service, request_for(stock, initial))["item"][
        "state"
    ] == ("queued_preopen")
    opens = test_paper_entry.OPEN
    case.clock.now = opens
    case.wave.ready = False
    with ThreadPoolExecutor(max_workers=1) as pool:
        with case.service.refresh_locks[DAY]:
            skipped = pool.submit(
                case.service.dispatch_due_openings, DAY,
            ).result(timeout=3)
            assert [(row["state"], row["reason"]) for row in skipped] == [
                ("skipped", "wave_not_ready"),
            ]
            assert not case.sdk.writes
            case.clock.now = opens + timedelta(seconds=1)
            case.wave.ready = True
        [outcome] = pool.submit(
            case.service.dispatch_due_openings, DAY,
        ).result(timeout=3)
    assert outcome["state"] == "filled"
    assert [order["code"] for order in case.sdk.writes] == ["US.ABC"]


def test_supervisor_dispatches_through_display_lock_and_flushes_on_shutdown(
    tmp_path, monkeypatch, capsys,
):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta

    from trend_v3.interactive_web import Supervisor

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    service = case.service
    initial = service.inspect_report(DAY)
    stock = next(item for item in initial["items"] if item["code"] == "US.ABC")
    assert seed_scheduled_preopen(service, request_for(stock, initial))["item"][
        "state"
    ] == ("queued_preopen")
    reader = service.config.data_root / "reports" / f"{DAY}.html"
    before = reader.read_bytes()
    supervisor = Supervisor(service, startup_pin=RELEASE)
    opens = test_paper_entry.OPEN
    with ThreadPoolExecutor(max_workers=1) as pool:
        with service.refresh_locks[DAY]:
            case.wave.ready = False
            case.clock.now = opens
            pool.submit(supervisor._dispatch, opens).result(timeout=3)
            assert not case.sdk.writes
            case.wave.ready = True
            case.clock.now = opens + timedelta(seconds=1)
            pool.submit(supervisor._dispatch, case.clock.now).result(timeout=3)
            assert [order["code"] for order in case.sdk.writes] == ["US.ABC"]
            assert reader.read_bytes() == before

    supervisor.stop()
    assert supervisor.run() == 0
    assert reader.read_bytes() != before
    items = service.inspect_report(DAY)["items"]
    [stock] = [item for item in items if item["code"] == "US.ABC"]
    assert (stock["state"], stock["order_id"]) == ("filled", "paper-a")


def test_preopen_click_crossing_open_keeps_wave_rejection_without_replay(
    tmp_path, monkeypatch, capsys,
):
    from datetime import timedelta

    from trend_v3.paper_entry import PaperEntry
    from trend_v3.paper_store import readonly_store

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    service = case.service
    initial = service.inspect_report(DAY)
    stock = next(item for item in initial["items"] if item["code"] == "US.ABC")
    opens = test_paper_entry.OPEN
    prepare = PaperEntry.prepare_order

    def prepare_during_wave_change(entry, *args, **kwargs):
        prepare(entry, *args, **kwargs)
        case.wave.ready = False

    with monkeypatch.context() as patch:
        patch.setattr(PaperEntry, "prepare_order", prepare_during_wave_change)
        case.clock.now = opens
        result = service.decide(
            **request_for(stock, initial), now=opens - timedelta(seconds=1),
        )
    assert result["item"]["state"] == "actionable"
    assert result["item"]["reason"] == "wave_not_ready"
    assert result["item"]["approve_token"] != stock["approve_token"]
    assert not case.sdk.writes
    assert service.maintenance_wake.is_set()
    with readonly_store(service.database) as store:
        assert store.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
        assert store.execute("SELECT count(*) FROM decisions").fetchone() == (1,)
    case.wave.ready = True
    case.clock.now = opens + timedelta(seconds=1)
    assert service.dispatch_due_openings(DAY) == []
    assert not case.sdk.writes


def test_late_wave_preflight_records_known_unsent_receipt(
    tmp_path, monkeypatch, capsys,
):
    from datetime import timedelta

    from test_paper_crypto_exec import binance_writes

    from trend_v3 import paper_approval, paper_entry
    from trend_v3.paper_store import readonly_store

    case = service_wave_case(tmp_path, monkeypatch, capsys, at=NOW, make_plan=False)
    case.wave.classes.append("Short crypto")
    service, _, http = approval_case(
        tmp_path, eth=True, root=case.service.config.data_root,
        clock=lambda: case.clock.now,
    )
    initial = service.inspect_report(DAY)
    item = next(row for row in initial["items"] if row["code"] == "CC.BTCUSDT")
    prepare = paper_entry.PaperEntry.prepare_order

    def prepare_during_wave_change(entry, *args, **kwargs):
        prepare(entry, *args, **kwargs)
        case.wave.ready = False

    monkeypatch.setattr(
        paper_entry.PaperEntry, "prepare_order", prepare_during_wave_change,
    )
    request = request_for(item, initial)
    result = service.decide(**request)
    assert not [path for path, _ in binance_writes(http) if path.endswith("/order")]

    def assert_known_unsent(row):
        assert (row["state"], row["state_text"], row["reason"], row["reason_text"]) == (
            "blocked", "暂不可下单", "wave_not_ready", paper_approval.WAVE_WAITING,
        )
        assert not {"approve_token", "deny_token"}.intersection(row)

    assert result["status"] == "ok" and not result["idempotent"]
    assert_known_unsent(result["item"])
    for recovered in (False, True):
        case.wave.ready = recovered
        viewed = service.inspect_report(DAY)
        assert_known_unsent(
            next(row for row in viewed["items"] if row["code"] == "CC.BTCUSDT"),
        )
    case.clock.now += timedelta(seconds=61)
    duplicate = service.decide(**request)
    assert duplicate["status"] == "ok" and duplicate["idempotent"]
    assert_known_unsent(duplicate["item"])
    assert not [path for path, _ in binance_writes(http) if path.endswith("/order")]
    with readonly_store(service.database) as store:
        assert store.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
        assert store.execute("SELECT count(*) FROM approvals").fetchone() == (1,)
        assert store.execute("SELECT reason FROM decisions").fetchall() == [
            ("wave_not_ready",),
        ]


@pytest.mark.parametrize("entrypoint", ["existing-plan", "first-inspection"])
def test_planning_returns_new_ready_edition_on_first_call(
    tmp_path, monkeypatch, capsys, entrypoint,
):
    import json

    from trend_v3 import paper_approval
    from trend_v3.paper_futu import FutuPaperBroker
    from trend_v3.paper_store import readonly_store

    existing_plan = entrypoint == "existing-plan"
    case = service_wave_case(
        tmp_path, monkeypatch, capsys, at=NOW.replace(hour=10), make_plan=existing_plan,
    )
    case.wave.classes.append("港股")

    def publish_new_edition():
        new_hk_wave_edition(tmp_path, case.service, case.clock.now)

    def hk_broker():
        settings = paper_settings()
        settings["accounts"]["paper-us"].update(trade_market="HK", currency="HKD")
        return FutuPaperBroker(
            settings, sdk=PlanningOpenD(market="HK", lot=100),
            clock=lambda: case.clock.now,
        )

    if existing_plan:
        publish_new_edition()
        monkeypatch.setattr(case.service, "broker_factory", hk_broker)
    module = paper_approval
    produce = module.produce
    lookups = []

    def lookup(*args, **kwargs):
        result = produce(*args, **kwargs)
        lookups.append(args[2]["revision"])
        if len(lookups) == 1:
            if existing_plan:
                case.wave.classes.append("Short crypto")
            else:
                publish_new_edition()
                monkeypatch.setattr(case.service, "broker_factory", hk_broker)
        return result

    monkeypatch.setattr(module, "produce", lookup)
    viewed = case.service.inspect_report(DAY)
    assert viewed["revision"] == "v03"
    assert viewed["plan_id"] and not viewed.get("unavailable_reason")
    [item] = viewed["items"]
    assert item["code"] == "HK.00005" and item["state"] == "actionable"
    assert item["approve_token"] and item["deny_token"]
    assert lookups == (["v03", "v03"] if existing_plan else ["v02", "v03"])
    with readonly_store(case.service.database) as store:
        revisions = sorted(
            json.loads(body)["report_version"]
            for (body,) in store.execute("SELECT body FROM plans")
        )
        assert revisions == (["v02", "v03"] if existing_plan else ["v03"])


@pytest.mark.parametrize("wave_changes_again", [False, True])
def test_service_expands_when_class_unlocks_after_plan_commit(
    tmp_path, monkeypatch, capsys, wave_changes_again,
):
    from trend_v3.paper_entry import PaperEntry
    from trend_v3.paper_store import readonly_store

    case = service_wave_case(tmp_path, monkeypatch, capsys, make_plan=False)
    committed = []
    expand = PaperEntry.expand_plan

    def unlock_after_commit(entry, *args, **kwargs):
        plan = expand(entry, *args, **kwargs)
        if not committed:
            with readonly_store(entry.database) as store:
                assert store.execute("SELECT id FROM current_plan").fetchone() == (
                    plan["id"],
                )
            assert {line["code"] for line in plan["lines"]} == {"US.ABC", "CC.BTCUSDT"}
            case.wave.classes.append("Short crypto")
        elif wave_changes_again:
            case.wave.classes.append("Unrelated class")
        committed.append(plan["id"])
        return plan

    monkeypatch.setattr(PaperEntry, "expand_plan", unlock_after_commit)
    viewed = case.service.inspect_report(DAY)
    output = case.service._current(DAY)[0]
    assert viewed["plan_id"] == output["id"]
    assert {line["code"] for line in output["lines"]} == {
        "US.ABC", "CC.BTCUSDT", "CC.ETHUSDT",
    }
    first, expanded = committed
    assert first != expanded and output["id"] == expanded


def test_overnight_miss_does_not_mask_new_edition_with_open_us_session(
    tmp_path, monkeypatch,
):
    import json
    from datetime import datetime, timedelta

    from test_paper_crypto_exit import publish_fixture

    from trend_v3 import paper_approval
    from trend_v3.paper_store import readonly_store

    overnight = datetime.fromisoformat(f"{DAY}T01:00:00+08:00") + timedelta(days=1)
    service, _, _ = approval_case(tmp_path)
    sequel = tmp_path / "us-source"
    sequel.mkdir()
    _, _, _, source, selection = test_paper_entry.frozen_bridge(
        sequel, [("ABC", "US", "qualified")], cutoff_at=NOW.replace(hour=23),
    )
    projection = json.loads((source / "reader-projection.json").read_bytes())
    native = json.loads((source / "bridge-fixture-native.json").read_bytes())
    info = json.loads((source / "report-verification.json").read_bytes())
    selection = json.loads(json.dumps(selection).replace("/v02/", "/v03/"))
    selection["revision"] = selection["daily_bridge"]["revision"] = "v03"
    produce = paper_approval.produce
    looked_up = []

    def publish_during_lookup(*args, **kwargs):
        prepared = produce(*args, **kwargs)
        looked_up.append(args[2]["revision"])
        if looked_up == ["v02"]:
            target = service.evidence / DAY / "v03"
            target.mkdir(mode=0o700)
            test_paper_entry.private_input(target, "bridge-fixture-native.json", native)
            test_paper_entry.private_input(target, "reader-projection.json", projection)
            test_paper_entry.private_input(target, "selection-evidence.json", selection)
            publish_fixture(tmp_path, (projection, selection, info | {
                "revision": "v03",
            }, target))
            test_paper_entry.save_bridge_fixture(target, projection, selection)
        return prepared

    monkeypatch.setattr(paper_approval, "produce", publish_during_lookup)
    inspection = service.inspect_report(DAY, now=overnight)
    assert inspection["revision"] == "v03"
    assert inspection["plan_id"] and not inspection.get("unavailable_reason")
    [stock] = inspection["items"]
    assert (stock["code"], stock["state"], stock["is_preopen"]) == (
        "US.ABC", "actionable", False,
    )
    assert stock["approve_token"] and stock["deny_token"]
    assert looked_up == ["v02", "v03"]
    with readonly_store(service.database) as store:
        assert store.execute("SELECT count(*) FROM plans").fetchone() == (1,)


def test_supervisor_retries_failed_post_fill_display_refresh(
    tmp_path, monkeypatch, capsys,
):
    from types import SimpleNamespace

    from trend_v3 import paper_approval
    from trend_v3.interactive_web import Supervisor

    case = service_wave_case(tmp_path, monkeypatch, capsys)
    service = case.service
    initial = service.inspect_report(DAY)
    stock = next(item for item in initial["items"] if item["code"] == "US.ABC")
    assert seed_scheduled_preopen(service, request_for(stock, initial))["item"][
        "state"
    ] == ("queued_preopen")
    path = service.config.data_root / "reports" / f"{DAY}.html"
    queued_html = path.read_bytes()
    clock = case.clock
    recovery = False
    attempts = []
    receipts = []
    refresh = paper_approval.refresh_report

    def write_display(root, date, release, now):
        attempts.append(date)
        if not recovery:
            raise OSError("fixture post-fill display write failed")
        return refresh(root, date, release, now)

    def sync_card(inspection, *, now):
        item = next(row for row in inspection["items"] if row["code"] == "US.ABC")
        receipts.append((item["state"], inspection["display_synced"]))

    monkeypatch.setattr(paper_approval, "refresh_report", write_display)
    supervisor = Supervisor(
        service, startup_pin=RELEASE,
        notifier=SimpleNamespace(sync_latest_card=sync_card),
    )
    clock.now = test_paper_entry.OPEN
    supervisor._dispatch(clock.now)
    assert [order["code"] for order in case.sdk.writes] == ["US.ABC"]
    supervisor._flush_dispatch_updates()
    assert attempts and path.read_bytes() == queued_html
    assert receipts == [("filled", False)]

    # Do not depend on another inspection or another order to repair the HTML.
    before = len(attempts)
    recovery = True
    supervisor._flush_dispatch_updates()
    assert attempts[before:] == [DAY]
    assert path.read_bytes() != queued_html
    assert receipts[-1] == ("filled", True)
    assert service.inspect_report(DAY)["display_synced"] is True
    supervisor._flush_dispatch_updates()
    assert attempts[before:] == [DAY]


def test_service_expands_after_pending_opening_without_losing_fill(
    tmp_path, monkeypatch, capsys,
):
    case = service_wave_case(tmp_path, monkeypatch, capsys)
    initial = case.service.inspect_report(DAY)
    stock = case.decision("US.ABC")
    assert (
        seed_scheduled_preopen(case.service, stock)["item"]["state"] == "queued_preopen"
    )
    case.wave.classes.append("Short crypto")
    case.clock.now = test_paper_entry.OPEN
    before_fill = case.service.inspect_report(DAY)
    assert before_fill["plan_id"] == initial["plan_id"]
    assert "CC.ETHUSDT" not in {row["code"] for row in before_fill["items"]}
    [fill] = case.service.dispatch_due_openings(DAY)
    assert fill["state"] == "filled"
    expanded = case.service.inspect_report(DAY)
    assert expanded["plan_id"] != initial["plan_id"]
    assert {row["code"] for row in expanded["items"]} >= {"CC.ETHUSDT"}
    [stock] = [row for row in expanded["items"] if row["code"] == "US.ABC"]
    assert stock["state"] == "filled" and stock["order_id"]
    assert stock["filled"] == str(fill["filled"])
    assert [order["code"] for order in case.sdk.writes] == ["US.ABC"]


@pytest.mark.parametrize("change", ["same-edition", "new-edition"])
def test_service_revalidates_cached_plan_after_source_change(
    tmp_path, monkeypatch, capsys, change,
):
    case = service_wave_case(tmp_path, monkeypatch, capsys, make_plan=False)
    case.wave.classes[:] = ["Unselected class"]
    initial = case.service.inspect_report(DAY)
    saved = case.service._current(DAY)[0]
    assert saved["id"] == initial["plan_id"] and saved["lines"] == []
    read = case.service.latest_report
    changed = False

    def read_after_change(*args, **kwargs):
        nonlocal changed
        if kwargs.get("source_only") and not changed:
            changed = True
            if change == "same-edition":
                case.wave.classes.append("Verified board group")
            else:
                new_hk_wave_edition(tmp_path, case.service, case.clock.now)
        return read(*args, **kwargs)

    monkeypatch.setattr(case.service, "latest_report", read_after_change)
    output = case.service.inspect_report(DAY)
    assert changed and output["plan_id"] != saved["id"]
    assert output["revision"] == ("v02" if change == "same-edition" else "v03")
    codes = {item["code"] for item in output["items"]}
    if change == "same-edition":
        assert {"US.ABC", "CC.BTCUSDT"} <= codes
    else:
        assert not {"US.ABC", "CC.BTCUSDT"} & codes
    assert not case.sdk.writes


@pytest.mark.parametrize("wave_change", ["waiting", "unlock"])
def test_cached_service_rechecks_wave_after_source_verification(
    tmp_path, monkeypatch, capsys, wave_change,
):
    case = service_wave_case(tmp_path, monkeypatch, capsys)
    plan_id = case.plan["id"]
    assert {line["code"] for line in case.plan["lines"]} == {"US.ABC", "CC.BTCUSDT"}
    read_latest = case.service.latest_report
    changed = False

    def change_during_source_read(*args, **kwargs):
        nonlocal changed
        artifacts = read_latest(*args, **kwargs)
        if kwargs.get("source_only") and not changed:
            changed = True
            if wave_change == "waiting":
                case.wave.ready = False
            else:
                case.wave.classes.append("Short crypto")
        return artifacts

    monkeypatch.setattr(case.service, "latest_report", change_during_source_read)
    result = case.service.inspect_report(DAY)
    if wave_change == "waiting":
        assert not result["wave_ready"] and result["plan_id"] == plan_id
        assert not any(row.get("approve_token") for row in result["items"])
    else:
        assert result["plan_id"] != plan_id
        assert {line["code"] for line in result["items"]} == {
            "US.ABC", "CC.BTCUSDT", "CC.ETHUSDT",
        }
    assert changed and not case.sdk.writes


def test_revised_fixed_quantity_item_displays_original_order_quantity(tmp_path):
    from test_paper_crypto_exec import fill_orders

    def fills(http):
        fill_orders(http, {"BTCUSDT": (62101, "0.0022", "198")})

    service, _, _ = approval_case(tmp_path, prepare=fills)
    old = service.inspect_report(DAY, now=NOW)
    [item] = old["items"]
    receipt = service.decide(**request_for(item, old), now=NOW)
    assert receipt["item"]["state"] == "filled"
    plan, _ = service._current(DAY)
    [original] = plan["lines"]
    assert original["quantity"] == "0.0022"
    revised = original | {"item": "new-fixture-item", "quantity": "0.0033"}
    latest = plan | {
        "id": "new-fixture-plan", "report_version": "v03", "lines": [revised],
    }
    projection, _, info = service.latest_report(DAY, source_only=True)

    view = service._inspection(
        (projection, None, info | {"revision": "v03"}), latest, NOW,
    )
    [item] = view["items"]
    assert view["revision"] == "v03"
    assert item["item_id"] == revised["item"] and item["plan_id"] == latest["id"]
    assert item["state"] == "filled"
    assert item["quantity"] == "0.0022"
    assert item["order_id"] == "62101" and item["avg_fill_price"] == "90000"
    assert "approve_token" not in item and "deny_token" not in item
