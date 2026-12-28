"""Replay a synthetic SOL short using public board text and offline HTTP."""

import hashlib
import json
import sqlite3
import sys
from contextlib import closing, redirect_stdout, suppress
from datetime import datetime, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from threading import Event
from urllib.parse import parse_qsl, urlsplit

from replay import (
    CONFIG,
    DATA,
    HELD_CHECKPOINTS,
    LEDGER,
    launch_receipt,
    placeholder_png,
    read,
    reader_view,
    replay_submission,
    write,
)

SYMBOL = "SOLUSDT"
CODE = "CC.SOLUSDT"
OPERATOR = "ou_replay"


def rows(database, query):
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as db:
        return db.execute(query).fetchall()


class BinanceHTTP:
    def __init__(self, clock):
        self.clock = clock
        self.price = "50.00"
        self.position = "0"
        self.order_requests = []
        self.orders = []
        self.commissions = False

    def request(self, method, url, *, headers, body):
        from trend_v3.binance_demo_probe import HttpResponse

        parsed = urlsplit(url)
        if method == "POST" and parsed.path == "/fapi/v1/order":
            self.order_requests.append((url, body))
        assert parsed.hostname == "demo-fapi.binance.com", parsed.hostname
        params = dict(parse_qsl(body.decode() if body else parsed.query))
        payload = self.dispatch(method, parsed.path, params)
        return HttpResponse(200, json.dumps(payload).encode(), {}, 0)

    def dispatch(self, method, path, params):
        now = int(self.clock().timestamp() * 1000)
        quote = {"symbol": SYMBOL, "markPrice": self.price, "price": self.price}
        risk = {
            **quote, "positionSide": "BOTH", "positionAmt": self.position,
            "entryPrice": "50.00", "unrealizedProfit": "0", "leverage": "1",
            "notional": str(Decimal(self.position) * Decimal(self.price)),
        }
        if symbol := params.get("symbol"):
            assert symbol == SYMBOL, symbol
        if method == "GET":
            simple = {
                "/fapi/v1/time": {"serverTime": now},
                "/fapi/v1/positionSide/dual": {"dualSidePosition": False},
                "/fapi/v2/account": {
                    "canTrade": True, "multiAssetsMargin": False,
                    "assets": [{"asset": "USDT", "marginBalance": "5000",
                                "availableBalance": "5000"}],
                    "positions": [risk] if Decimal(self.position) else [],
                },
                "/fapi/v2/positionRisk": [risk], "/fapi/v1/openOrders": [],
                "/fapi/v1/premiumIndex": quote, "/fapi/v1/ticker/price": quote,
                "/fapi/v1/exchangeInfo": {"symbols": [{
                    "symbol": SYMBOL, "contractType": "PERPETUAL", "status": "TRADING",
                    "baseAsset": "SOL", "quoteAsset": "USDT", "marginAsset": "USDT",
                    "quantityPrecision": 2, "pricePrecision": 2,
                    "filters": [
                        {"filterType": kind, "stepSize": "0.01", "minQty": "0.01",
                         "maxQty": "120"} for kind in ("LOT_SIZE", "MARKET_LOT_SIZE")
                    ] + [{"filterType": "MIN_NOTIONAL", "notional": "5"},
                         {"filterType": "PRICE_FILTER", "tickSize": "0.01"}],
                }]},
            }
            if path in simple:
                return simple[path]
            if path == "/fapi/v1/order":
                return next(row for _, row in self.orders if (
                    params.get("orderId") == str(row["orderId"])
                    or params.get("origClientOrderId") == row["clientOrderId"]
                ))
            if path == "/fapi/v1/userTrades":
                return [self.trade(row) for _, row in self.orders
                        if str(row["orderId"]) == params["orderId"]]
            if path == "/fapi/v1/income":
                return self.income(params)
        if method == "POST" and path == "/fapi/v1/leverage":
            assert params["leverage"] == "1"
            return {"symbol": SYMBOL, "leverage": 1, "maxNotionalValue": "100000"}
        if method == "POST" and path == "/fapi/v1/order":
            count = len(self.orders)
            assert count < 2, "unexpected extra order"
            closing = count == 1
            assert params["side"] == ("BUY" if closing else "SELL")
            assert Decimal(params["quantity"]) == Decimal("2.00")
            assert params["type"] == "MARKET"
            assert (params.get("reduceOnly") == "true") is closing, "missing reduceOnly"
            self.position = "0" if closing else "-2.00"
            row = {
                "orderId": count + 101, "clientOrderId": params["newClientOrderId"],
                "symbol": SYMBOL, "side": params["side"], "type": "MARKET",
                "positionSide": "BOTH", "reduceOnly": closing, "origQty": "2.00",
                "executedQty": "2.00", "cumQuote": str(2 * Decimal(self.price)),
                "avgPrice": self.price, "status": "FILLED",
                "time": now, "updateTime": now,
            }
            self.orders.append((params, row))
            return row
        raise AssertionError(f"unexpected Binance request {method} {path}")

    def trade(self, row):
        return {
            "id": row["orderId"] + 100, "orderId": row["orderId"], "symbol": SYMBOL,
            "side": row["side"], "positionSide": "BOTH", "quoteQty": row["cumQuote"],
            "price": row["avgPrice"], "qty": row["executedQty"], "time": row["time"],
            "commission": "0.05" if row["side"] == "SELL" else "0.045",
            "commissionAsset": "USDT",
        }

    def income(self, params):
        def window(row):
            return int(params["startTime"]) <= row["time"] <= int(params["endTime"])

        match params["incomeType"]:
            case "COMMISSION":
                return [
                    {"symbol": SYMBOL, "asset": "USDT", "incomeType": "COMMISSION",
                     "tradeId": str(deal["id"]), "tranId": deal["id"] + 100,
                     "income": "-" + deal["commission"],
                     "time": deal["time"] // 1000 * 1000}
                    for _, row in self.orders if window(deal := self.trade(row))
                    and (self.commissions or row["side"] == "SELL")
                ]
            case "FUNDING_FEE":
                at = self.orders[0][1]["time"] // 1000 * 1000 + 3600000
                fee = {"symbol": SYMBOL, "asset": "USDT", "incomeType": "FUNDING_FEE",
                       "tranId": 501, "income": "0.035", "time": at}
                return [fee] if window(fee) else []
        raise AssertionError("unexpected Binance income type")


class FeishuHTTP:
    def __init__(self):
        self.messages = {}
        self.sent = []

    def request(self, url, body, _headers, _timeout, *, method="POST"):
        parsed = urlsplit(url)
        assert parsed.hostname == "feishu.example.invalid"
        path = parsed.path
        if method == "POST" and path.endswith("/tenant_access_token/internal"):
            return {"code": 0, "tenant_access_token": "replay-token", "expire": 3600}
        if method == "POST" and path.endswith("/im/v1/messages"):
            message = f"om_replay_{len(self.sent) + 1}"
            card = json.loads(body["content"])
            self.sent.append((message, card))
            self.messages[message] = card
            return {"code": 0, "data": {"message_id": message}}
        if method == "PATCH" and "/im/v1/messages/" in path:
            message = path.rsplit("/", 1)[1]
            assert message in self.messages
            self.messages[message] = json.loads(body["content"])
            return {"code": 0}
        raise AssertionError(f"unexpected Feishu request {method} {path}")

    def approvals(self, day):
        return [
            (message, card, value)
            for message, card in self.sent for item in card.get("elements", [])
            for button in item.get("actions", []) if (value := button.get("value", {}))
            and value.get("action") == "approve" and value["report_date"] == day
        ]


def configure_feishu(config):
    notification = config.feishu_alert_config_path
    notification.parent.mkdir(parents=True, exist_ok=True)
    env_file = notification.with_name("replay.env")
    env_file.write_text("FEISHU_APP_ID=replay\nFEISHU_APP_SECRET=replay\n")
    write(notification, {"type": "feishu_app", "receive_id_type": "chat_id",
                         "receive_id": "replay-chat", "env_file": str(env_file),
                         "base_url": "https://feishu.example.invalid/open-apis"})


def click_feishu_button(handler, message, value):
    from trend_v3.feishu_ws import Frame

    payload = {"open_id": OPERATOR, "open_message_id": message,
               "action": {"value": value}}
    frame = Frame(1, 1, 1, 1, headers=[("type", "card")],
                  payload=json.dumps(payload).encode())
    acks = []
    handler.handle(frame, acks.append)
    assert handler.wait_idle(timeout=20), "approval callback did not finish"
    return acks


class TickComplete(Exception):
    pass


class MaintenanceTick(Event):
    def wait(self, timeout=None):
        # Run through the real maintenance body with a controlled clock.
        raise TickComplete


def maintenance_tick(supervisor):
    with suppress(TickComplete):
        supervisor._maintain()
    worker = supervisor.kelly_sync.worker
    if worker is not None:
        worker.join(5)
        assert not worker.is_alive(), "Kelly sync did not finish"


def holding_rows(dom):
    return [
        cells for table in dom.all("div", "holdings") for row in table.all("tr")
        if (cells := row.all("td"))
    ]


def exit_rows(dom):
    return [row for exits in dom.all("ul", "paper-exits") for row in exits.all("li")]


def capture_day(home, day, clock):
    import hourly_visual

    config = home / CONFIG
    evidence = home / DATA / "reports/_evidence"
    owner = launch_receipt(home, day, {
        "launch": f"{int(day[-2:]):032x}", "day": day, "name": f"trend507-{day}",
        "session": "replay", "tab": "replay", "space": "sp0", "terminal": "t1",
        "argv": ["replay"], "prior_launches": [],
    })
    inbox = evidence / day / "inbox"
    inbox.mkdir(parents=True)

    def command(action, payload=None, options=()):
        slot = clock().replace(minute=0, second=0, microsecond=0)
        write(config / "daily-state/scheduled-slot.json", {
            "day": day, "launch": owner["launch"], "mode": "normal",
            "slot": slot.isoformat(timespec="minutes"),
        })
        state = evidence / ".hourly-visual.json"
        sys.argv = [
            "hourly_visual.py", "--state", str(state),
            "--slot", slot.isoformat(timespec="minutes"), "--day", day,
            "--launch", owner["launch"], *options, action,
        ]
        if payload is not None:
            request = inbox / "synthetic-input.json"
            write(request, payload)
            sys.argv.append(str(request))
        hourly_visual.current_time = clock
        with redirect_stdout(StringIO()) as response:
            assert hourly_visual.main() == 0, f"collection rejected {day} {action}"
        return json.loads(response.getvalue())

    return owner, inbox, command


def play(saved, pin, output, *, opening_only=False):
    home = Path.home()
    config = home / CONFIG
    root = home / DATA
    reports = root / "reports"
    evidence = reports / "_evidence"
    database = evidence / LEDGER
    ledger = root / "kelly-paper/paper-kelly.sqlite"
    service_path = config / "skill-releases" / pin / "services/trend_v3"
    skill = service_path / ".agents/skills/trend-v3-daily-report"
    imports = (config, service_path / "src", service_path / "report_entry", skill)
    sys.path[:0] = list(map(str, imports))

    import hourly_visual
    from daily_publisher import publish_day
    from html_dom import Parser

    from trend_v3 import kelly_binance_receipts, kelly_paper, kelly_paper_receipts
    from trend_v3.daily_class_store import read_capture_watermark
    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.interactive_notify import FeishuReportNotifier
    from trend_v3.interactive_web import Supervisor
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
    from trend_v3.paper_binance import (
        BinanceDemoBroker,
        _FuturesDemoTransport,
        binance_route,
    )
    from trend_v3.paper_broker import CompositePaperBroker

    assert hourly_visual.collector_release_identity() == pin
    fixture = read(saved)["days"]
    expected_days = list(dict.fromkeys(day for day, _ in HELD_CHECKPOINTS))
    if [day["day"] for day in fixture] != expected_days:
        raise ValueError("held replay requires all three ordered report days")
    database.parent.mkdir(parents=True)
    ledger.parent.mkdir(mode=0o700)
    now = datetime.fromisoformat(fixture[0]["submissions"][0]["observed_at"])

    def clock():
        return now

    kelly_binance_receipts._utc_now = kelly_paper_receipts._utc_now = clock
    binance = BinanceHTTP(clock)

    def offline_binance(_transport, *args, **kwargs):
        return binance.request(*args, **kwargs)

    _FuturesDemoTransport._open = offline_binance

    service_config = ApprovalConfig(
        home, release_pin=pin, external_base_url="https://reports.example.invalid",
        allowed_feishu_open_ids=(OPERATOR,),
    )
    settings = service_config.paper_settings_path
    settings.parent.mkdir(parents=True)
    credentials = settings.with_name("binance-demo.json")
    write(credentials, {"environment": "SIMULATE", "api_key": "replay-key",
                        "api_secret": "replay-secret"})
    write(settings, {"environment": "SIMULATE", "binance": {"environment": "SIMULATE"}})
    configure_feishu(service_config)

    def new_service():
        def broker():
            return CompositePaperBroker([binance_route(BinanceDemoBroker(
                credentials, clock=clock, transport=binance,
            ))])

        signer = ActionSigner(b"0" * 32)
        service = ApprovalService(
            service_config, signer, broker_factory=broker, clock=clock,
        )
        notifier = FeishuReportNotifier(
            service_config, signer, request_json=feishu.request,
            inspect_report=service.inspect_report, clock=clock,
        )
        supervisor = Supervisor(service, startup_pin=pin, notifier=notifier)
        supervisor.maintenance_wake = MaintenanceTick()
        return supervisor

    feishu = FeishuHTTP()
    supervisor = new_service()

    def tick():
        maintenance_tick(supervisor)

    def callback(message, value):
        with FeishuCardActionHandler(
            supervisor.service, supervisor.notifier,
        ) as handler:
            click_feishu_button(handler, message, value)

    def held(temperature, day, inbox, command, *, symbol="SOL"):
        [target] = command("held-watch")["targets"]
        assert target["search"] == "SOL"
        frame = inbox / f"{symbol.lower()}-detail.png"
        frame.write_bytes(placeholder_png(f"{symbol}-{day}"))
        digest = hashlib.sha256(frame.read_bytes()).hexdigest()
        at = now.isoformat()
        [original] = command("capture-frames", {"records": [
            {"path": frame.name, "sha256": digest, "observed_at": at},
        ]})["records"]
        assert command("held", {"observed_at": at, "observations": [{
            "market": "CRYPTO", "instrument_type": "crypto", "instrument_id": symbol,
            "platform_id": symbol, "code": f"CC.{symbol}USDT",
            "surface": "official-detail",
            "data_date": target["data_date"], "updated_at": at, "observed_at": at,
            "temperature": temperature, "signals": [], "source": original["path"],
            "frame_sha256": digest,
        }]})["status"] == "updated"
        watch = command("held-watch")
        if symbol == "SOL":
            assert watch["reason"] == "already_collected"
        else:
            assert watch["targets"] == [target]

    def publish(day, owner):
        result = publish_day(home, day, now, pin=pin, service=service_path, owner=owner)
        assert result["status"] == "published", (day, result)
        return result["revision"]

    def frozen(day, revision):
        return frozen_report(root, day, revision, pin).selection

    def round_state():
        fields = "instrument_key, source_group, closed_at, net_pnl"
        return rows(ledger, f"SELECT {fields} FROM rounds")

    def check_sol_holding(day, *, pending):
        dom = Parser((reports / f"{day}.html").read_text()).root
        [sol] = [cells for cells in holding_rows(dom) if cells[0].text() == SYMBOL]
        assert sol[1].text() == "−2 SOL"
        pending_exits = [
            row for row in exit_rows(dom) if row.text().startswith(f"{CODE} · 退出待核")
        ]
        assert bool(pending_exits) == pending, f"SOL exit pending expected {pending}"

    def check_orders(count):
        assert len(binance.order_requests) == count, (
            f"expected {count} order POSTs, got {len(binance.order_requests)}"
        )
        assert rows(database, "SELECT token FROM attempts WHERE state='unknown'") == []

    history = {}
    with output.open("x") as stream:
        def check(day, checkpoint):
            mark = {"day": day, "checkpoint": checkpoint}
            print(json.dumps(mark), file=stream, flush=True)

        for scene in fixture[:1] if opening_only else fixture:
            day = scene["day"]
            owner, inbox, command = capture_day(home, day, clock)
            for entry in scene["submissions"]:
                now = datetime.fromisoformat(entry["observed_at"])
                slot = now.replace(minute=0, second=0, microsecond=0)
                status = replay_submission(entry, None, inbox, now, slot, command,
                                           {"frame_time_replacements": 0})
                assert status in {
                    "baseline", "current", "partial", "complete", "subpools_pending",
                }, (day, status, entry["observed_at"], entry["kind"])
            now += timedelta(minutes=2)
            if day == expected_days[0]:
                watermark = read_capture_watermark(reports, evidence, day)
                assert "BTC" in watermark["completed_classes"]
                revision = publish(day, owner)
                reader = reports / f"{day}.html"
                candidates = reader_view(reader.read_text(), Parser)["openable"]
                inspection = supervisor.service.inspect_report(day)
                items = [(item["code"], item["state"], item.get("reason"))
                         for item in inspection["items"]]
                assert items == [(CODE, "actionable", None)], (candidates, items)
                assert candidates["BTC"] == ["SOL"], candidates
                with redirect_stdout(StringIO()):
                    kelly_paper.main([
                        "init", "--root", str(root), "--date", day,
                        "--revision", revision, "--release", pin,
                        "--execution-db", str(database), "--ledger", str(ledger),
                    ])
                tick()
                [(message, card, approve)] = feishu.approvals(day)
                assert "开空" in json.dumps(card, ensure_ascii=False)
                callback(message, approve)
                assert len(binance.orders) == 1
                assert binance.orders[0][1]["side"] == "SELL"
                assert binance.position == "-2.00"
                tick()
                assert command("held-watch")["targets"][0]["search"] == "SOL"
                assert round_state() == [(CODE, "BTC", None, None)], "Kelly opening"
                check(day, "opened")
            elif day == expected_days[1]:
                held("平", day, inbox, command, symbol="ETH")
                now += timedelta(minutes=1)
                revision = publish(day, owner)
                [position] = frozen(day, revision)["held_exits"]["rows"]
                assert position["code"] == CODE and position["state"] == "pending"
                tick()
                assert feishu.approvals(day) == [] and len(binance.orders) == 1
                check_sol_holding(day, pending=True)
                held("凉", day, inbox, command)
                now += timedelta(minutes=1)
                revision = publish(day, owner)
                [position] = frozen(day, revision)["held_exits"]["rows"]
                assert position["state"] == "clear"
                assert Decimal(position["quantity"]) == 2
                tick()
                assert feishu.approvals(day) == [] and len(binance.orders) == 1
                check_sol_holding(day, pending=False)
                check(day, "clear")
            else:
                revision = publish(day, owner)
                [position] = frozen(day, revision)["held_exits"]["rows"]
                assert position["state"] == "pending"
                tick()
                assert feishu.approvals(day) == [] and len(binance.orders) == 1
                check(day, "pending")

                now += timedelta(minutes=1)
                held("平", day, inbox, command)
                now += timedelta(minutes=1)
                newer = publish(day, owner)
                assert int(newer[1:]) == int(revision[1:]) + 1
                revision = newer
                [position] = frozen(day, revision)["held_exits"]["rows"]
                assert position["state"] == "due"
                assert position["exit_kind"] == "full-close"
                check(day, "new-edition")

                binance.price = "45.00"
                tick()
                [(message, card, approve)] = feishu.approvals(day)
                text = json.dumps(card, ensure_ascii=False)
                for fact in (CODE, "平空", "当期温度为平"):
                    assert fact in text, f"missing close card fact: {fact}"
                [item] = supervisor.service.inspect_report(day)["items"]
                assert Decimal(item["quantity"]) == 2 and "2 SOL" in text
                check(day, "close-card")

                check_orders(1)
                callback(message, approve)
                check_orders(2)
                assert len(binance.orders) == 2 and binance.position == "0"
                params, _ = binance.orders[-1]
                assert params["side"] == "BUY" and params["type"] == "MARKET"
                assert params["reduceOnly"] == "true"
                assert Decimal(params["quantity"]) == 2
                tick()
                assert read(root / "held-watch.json")["symbols"] == []
                [closed_body] = rows(database, "SELECT body FROM positions")
                closed = json.loads(closed_body[0])
                assert closed["quantity"] == "0"
                assert closed["attribution_verified"] is True
                check(day, "closed")

                [(code, group, closed_at, pnl)] = round_state()
                assert (code, group, pnl) == (CODE, "BTC", None) and closed_at
                binance.commissions = True
                now += timedelta(minutes=10)
                tick()
                tick()
                assert round_state() == [(CODE, "BTC", closed_at, "9.94")]
                latest = read(evidence / day / "latest-revision.json")
                assert latest["revision"] == revision
                dom = Parser((reports / f"{day}.html").read_text()).root
                [btc] = [row for row in dom.all("tr", "kelly-group-row")
                         if row.all("summary")[0].text().strip() == "BTC"]
                assert [cell.text() for cell in btc.all("td")][:4] == [
                    "1", "1", "100.00%", "9.94%",
                ]
                [details] = btc.parent.all("tr", "kelly-order-row")
                assert "9.94 USDT" in details.text()
                for previous, (previous_rev, selection) in history.items():
                    assert frozen(previous, previous_rev) == selection
                check(day, "settled")

                callback(message, approve)
                check_orders(2)
                supervisor = new_service()
                tick()
                check_orders(2)
                assert len(binance.orders) == 2
                assert round_state() == [(CODE, "BTC", closed_at, "9.94")]
                check(day, "no-replay")
            history[day] = revision, frozen(day, revision)
        print(json.dumps({"complete": True}), file=stream, flush=True)
