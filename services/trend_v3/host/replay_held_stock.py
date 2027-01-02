"""Replay A-share and Hong Kong exits using synthetic positions and details."""

import base64
import json
import sys
from datetime import datetime, time, timedelta
from hashlib import sha256
from pathlib import Path

from replay import (
    CONFIG,
    DATA,
    FUTU_CONFIG,
    LEDGER,
    STOCK_CLOSE_CARD_AT,
    FakeSDK,
    HKFakeSDK,
    OpeningFakeSDK,
    placeholder_png,
    read,
    replay_submission,
)
from replay_held import (
    OPERATOR,
    FeishuHTTP,
    MaintenanceTick,
    capture_day,
    click_feishu_button,
    configure_feishu,
    exit_rows,
    holding_rows,
    maintenance_tick,
    rows,
)

OPEN_DAY, CLOSE_DAY = "2026-12-24", "2026-12-25"
CODES = ("SH.601298", "SH.600704", "SH.600060", "SZ.000683")
DENIED = ("SH.601816", "SH.601098")
REASONS = dict(zip(
    CODES[:3], ("当期个股温度为平", "危险信号", "右侧结束"), strict=True,
))
QUANTITY = 2000
MIXED_OPEN_DAY, CN_ONLY_DAY, HK_ONLY_DAY = "2026-12-31", "2027-01-04", "2027-01-05"
EVENING_EXIT_DAY = "2027-01-06"
MIXED_CN, MIXED_HK = "SH.699998", "HK.09990"


class StockSDK(FakeSDK):
    prior_close = f"{OPEN_DAY} 15:00:00"

    def __init__(self, clock):
        super().__init__(clock)
        self.sellable = True
        self.prices = {}

    def request_trading_days(self, *, code, start, end):
        tomorrow = (self.clock().date() + timedelta(days=1)).isoformat()
        if start == end == tomorrow:
            self.stock(code)
            return 0, [{"time": start, "trade_date_type": "WHOLE"}]
        return super().request_trading_days(code=code, start=start, end=end)

    def get_market_snapshot(self, *, code_list):
        result, [row] = super().get_market_snapshot(code_list=code_list)
        if self.clock().time() < time(9, 30):
            row["update_time"] = self.prior_close
        row["last_price"] = self.prices.get(row["code"], "10")
        return result, [row]

    def get_market_state(self, *, code_list):
        code, = code_list
        now = self.clock().time()
        state = "CLOSED" if now < time(9, 30) else (
            "MORNING" if now < time(11, 30) else "AFTERNOON"
        )
        return 0, [{"code": self.stock(code), "market_state": state}]

    def position_list_query(self, *, code=None, **params):
        quantities = {}
        for order in self.order_list_query(code=code, **params)[1]:
            sign = 1 if order["trd_side"] == "BUY" else -1
            symbol = order["code"]
            quantities[symbol] = quantities.get(symbol, 0) + sign * order["dealt_qty"]
        return 0, [
            {"acc_id": self.account, "code": symbol, "currency": self.currency, "qty": quantity,
             "can_sell_qty": quantity if self.sellable else 0,
             "nominal_price": self.prices.get(symbol, "10"), "cost_price": "10",
             "cost_price_valid": True, "position_side": "LONG",
             "market_val": str(quantity * 10), "unrealized_pl": "0"}
            for symbol, quantity in quantities.items() if quantity
        ]

    def place_order(self, **order):
        assert order["trd_side"] in {"BUY", "SELL"}, order
        if order["trd_side"] == "SELL":
            _, [position] = self.position_list_query(
                code=order["code"], acc_id=order["acc_id"], trd_env=order["trd_env"],
            )
            assert position["can_sell_qty"] == order["qty"], "unexpected sale quantity"
        result, [filled] = super().place_order(**order)
        filled["dealt_avg_price"] = self.prices.get(order["code"], "10")
        if order["trd_side"] == "SELL" and self.clock().time() < time(9, 30):
            filled.update(order_status="SUBMITTED", dealt_qty=0, dealt_avg_price="0")
        return result, [filled]


class HKStockSDK(StockSDK, HKFakeSDK):
    def __init__(self, clock, database):
        super().__init__(clock)
        self.database = database

    def request_trading_days(self, *, code, start, end):
        result, [session] = super().request_trading_days(code=code, start=start, end=end)
        if start == MIXED_OPEN_DAY:
            session["trade_date_type"] = "MORNING"
        return result, [session]

    def place_order(self, **order):
        if order["trd_side"] == "SELL":
            reserved = rows(self.database, "SELECT token, quantity, state FROM attempts")
            assert len([
                token for token, quantity, state in reserved
                if token == order["remark"] and int(quantity) == order["qty"] and state == "unknown"
            ]) == 1, reserved
        return super().place_order(**order)


class MixedStockSDK(OpeningFakeSDK):
    def request_trading_days(self, *, code, start, end):
        market = "HK" if code.startswith("HK.") else "CN"
        return self.adapters[market].request_trading_days(code=code, start=start, end=end)


def card_buttons(feishu, inspection):
    """Read the live card and retain its original message ID for each button."""
    codes = {item.get("item_id"): item["code"] for item in inspection["items"]}
    found = {}
    for message, card in feishu.messages.items():
        for index, element in enumerate(card["elements"]):
            for button in element.get("actions", ()):
                value = button.get("value", {})
                if (
                    value.get("plan_id") != inspection["plan_id"]
                    or value.get("revision") != inspection["revision"]
                    or value.get("action") not in {"approve", "deny"}
                ):
                    continue
                code = codes[value["item_id"]]
                assert code in card["elements"][index - 1]["content"], code
                key = code, value["action"]
                assert key not in found, key
                found[key] = message, value, card["elements"][index - 1]["content"]
    return found


def play(saved, pin, output):
    home = Path.home()
    config_path = home / CONFIG
    root = home / DATA
    reports = root / "reports"
    evidence = reports / "_evidence"
    database = evidence / LEDGER
    service_path = config_path / "skill-releases" / pin / "services/trend_v3"
    skill = service_path / ".agents/skills/trend-v3-daily-report"
    sys.path[:0] = list(map(str, (config_path, service_path / "src",
                                service_path / "report_entry", skill)))

    import hourly_visual
    from daily_publisher import publish_day
    from html_dom import Parser

    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.interactive_notify import FeishuReportNotifier
    from trend_v3.interactive_web import Supervisor
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
    from trend_v3.paper_broker import CompositePaperBroker, futu_route
    from trend_v3.paper_exit import OBSERVATIONS
    from trend_v3.paper_futu import FutuPaperBroker

    assert hourly_visual.collector_release_identity() == pin
    fixture = read(saved)
    assert [scene["day"] for scene in fixture["days"]] == [OPEN_DAY, CLOSE_DAY]
    database.parent.mkdir(parents=True)
    now = datetime.fromisoformat(fixture["days"][0]["submissions"][0]["observed_at"])

    def clock():
        return now

    sdk = StockSDK(clock)
    feishu = FeishuHTTP()
    config = ApprovalConfig(
        home, release_pin=pin, external_base_url="https://reports.example.invalid",
        allowed_feishu_open_ids=(OPERATOR,),
    )
    configure_feishu(config)

    def supervisor_for_stock():
        def broker():
            adapter = FutuPaperBroker(FUTU_CONFIG, sdk=sdk, clock=clock)
            return CompositePaperBroker([futu_route(adapter)])

        signer = ActionSigner(b"0" * 32)
        service = ApprovalService(config, signer, broker_factory=broker, clock=clock)
        notifier = FeishuReportNotifier(
            config, signer, request_json=feishu.request,
            inspect_report=service.inspect_report, clock=clock,
        )
        supervisor = Supervisor(service, startup_pin=pin, notifier=notifier)
        supervisor.maintenance_wake = MaintenanceTick()
        return supervisor

    supervisor = supervisor_for_stock()

    def capture(scene):
        nonlocal now
        day = scene["day"]
        owner, inbox, command = capture_day(home, day, clock)
        for entry in scene["submissions"]:
            now = datetime.fromisoformat(entry["observed_at"])
            slot = now.replace(minute=0, second=0, microsecond=0)
            status = replay_submission(entry, None, inbox, now, slot, command,
                                       {"frame_time_replacements": 0})
            assert status in {"baseline", "current", "partial", "complete"}, (
                day, status, entry["observed_at"], entry["kind"],
            )
        return owner, inbox, command

    def capture_details(inbox, command):
        at = now.isoformat()
        watch = {row["search"]: row for row in command("held-watch")["targets"]}
        readings = fixture["detail_readings"][at]
        for code, (temperature, labels) in readings.items():
            exchange, search = code.split(".")
            target = watch[search]
            assert target["market"] == "CN"
            expected = "2026-12-23" if now.date().isoformat() == OPEN_DAY else OPEN_DAY
            assert target["data_date"] == expected, (code, target)
            frame = inbox / f"{search}-detail.png"
            frame.write_bytes(placeholder_png(f"{search}-{at}"))
            digest = sha256(frame.read_bytes()).hexdigest()
            [image] = command("capture-frames", {"records": [{
                "path": frame.name, "sha256": digest, "observed_at": at,
            }]})["records"]
            assert command("held", {"observed_at": at, "observations": [{
                "market": "CN", "instrument_type": "stock", "code": code,
                "instrument_id": f"{search}.{exchange}", "platform_id": search,
                "surface": "official-detail", "data_date": target["data_date"],
                "updated_at": f"{expected}T15:40:00+08:00", "observed_at": at,
                "temperature": temperature, "signals": labels, "source": image["path"],
                "frame_sha256": digest,
            }]})["status"] == "updated", code

    def callback(button):
        message, value, _ = button
        with FeishuCardActionHandler(
            supervisor.service, supervisor.notifier,
        ) as handler:
            [ack] = click_feishu_button(handler, message, value)
        payload = json.loads(ack.payload)
        assert payload["code"] == 200, payload
        return json.loads(base64.b64decode(payload["data"]))["toast"]

    def approve(button):
        assert callback(button)["type"] == "info", "live button rejected"

    def publish(day, owner, before=None):
        result = publish_day(home, day, now, pin=pin, service=service_path, owner=owner)
        assert result["status"] == "published", (day, result)
        revision = result["revision"]
        if before:
            assert int(revision[1:]) == int(before[1:]) + 1, (before, revision)
        return revision

    def check_exits(day, revision, expected):
        report = frozen_report(root, day, revision, pin)
        exits = report.selection["held_exits"]["rows"]
        assert {row["code"]: row["state"] for row in exits} == expected, exits

    def check_holdings_html(day, pending):
        dom = Parser((reports / f"{day}.html").read_text()).root
        # The symbol is the direct cell text. An optional child displays heat.
        symbols = [
            "".join(part for part in cells[0].children if isinstance(part, str)).strip()
            for cells in holding_rows(dom)
        ]
        assert sorted(symbols) == sorted(code.split(".")[1] for code in CODES), (
            day, "HTML holdings", symbols,
        )
        pending_codes = set()
        for row in exit_rows(dom):
            code, _, status = row.text().partition(" · ")
            if status.startswith("退出待核"):
                pending_codes.add(code)
        assert pending_codes == set(pending), (
            day, "HTML 退出待核", pending_codes, pending,
        )

    def check_no_exit_card(day):
        count = len(feishu.sent)
        maintenance_tick(supervisor)
        visible = [item for item in inspect(day)["items"] if item.get("is_exit")]
        assert all(item["state"] == "blocked" and not item.get("approve_token")
                   for item in visible), visible
        assert not any(
            "【平仓/止盈】" in element.get("content", "")
            for _, card in feishu.sent[count:] for element in card["elements"]
        )

    def inspect(day):
        return supervisor.service.inspect_report(day)

    def check_orders(side, expected):
        orders = [row for row in sdk.orders if row["trd_side"] == side]
        actual = [(row["code"], row["qty"], row["trd_env"]) for row in orders]
        assert sorted(actual) == sorted(
            (code, QUANTITY, "SIMULATE") for code in expected
        ), (side, actual)
        assert len({row["order_id"] for row in orders}) == len(orders)

    def watch_codes():
        return {row["code"] for row in read(root / "held-watch.json")["symbols"]}

    def kelly_stats():
        dom = Parser((reports / f"{CLOSE_DAY}.html").read_text()).root
        [group] = [row for row in dom.all("tr", "kelly-group-row")
                   if row.all("summary")[0].text().strip() == "老登资产代表"]
        return [cell.text() for cell in group.all("td")][:4]

    with output.open("x") as stream:
        def check(day, checkpoint, **fields):
            print(json.dumps({"day": day, "checkpoint": checkpoint} | fields),
                  file=stream, flush=True)

        owner, inbox, command = capture(fixture["days"][0])
        now = datetime.fromisoformat(f"{OPEN_DAY}T13:52:00+08:00")
        revision = publish(OPEN_DAY, owner)
        opening = frozen_report(root, OPEN_DAY, revision, pin).selection["daily_bridge"]
        opening_rows = {str(row["identity"]): row for row in opening["observations"]}
        for code in (*CODES, *DENIED):
            exchange, number = code.split(".")
            assert opening_rows[f"{number}.{exchange}"]["currency"] is None, code
        maintenance_tick(supervisor)
        opening_buttons = card_buttons(feishu, inspect(OPEN_DAY))
        assert set(opening_buttons) == {
            (code, action)
            for code in (*CODES, *DENIED) for action in ("approve", "deny")
        }, opening_buttons.keys()
        check_orders("BUY", ())
        for code in (*CODES, *DENIED):
            action = "approve" if code in CODES else "deny"
            approve(card_buttons(feishu, inspect(OPEN_DAY))[code, action])
        maintenance_tick(supervisor)
        check_orders("BUY", CODES)
        check_orders("SELL", ())
        assert watch_codes() == set(CODES)
        assert {item["code"] for item in inspect(OPEN_DAY)["items"]
                if item["state"] == "denied"} == set(DENIED)
        check(OPEN_DAY, "opened")

        now = datetime.fromisoformat(f"{OPEN_DAY}T13:54:00+08:00")
        capture_details(inbox, command)
        revision = publish(OPEN_DAY, owner, revision)
        check_exits(OPEN_DAY, revision, dict.fromkeys(CODES, "clear"))
        check_no_exit_card(OPEN_DAY)
        check_holdings_html(OPEN_DAY, ())
        check_orders("BUY", CODES)
        check_orders("SELL", ())
        check(OPEN_DAY, "clear")

        owner, inbox, command = capture(fixture["days"][1])
        sdk.sellable = False
        now = datetime.fromisoformat(f"{CLOSE_DAY}T08:04:00+08:00")
        revision = publish(CLOSE_DAY, owner)
        check_exits(CLOSE_DAY, revision, dict.fromkeys(CODES, "pending"))
        check_no_exit_card(CLOSE_DAY)
        check_holdings_html(CLOSE_DAY, CODES)
        check_orders("SELL", ())
        check(CLOSE_DAY, "pending")

        now = datetime.fromisoformat(STOCK_CLOSE_CARD_AT)
        capture_details(inbox, command)
        revision = publish(CLOSE_DAY, owner, revision)
        assert (evidence / CLOSE_DAY / revision / OBSERVATIONS).is_file()
        states = dict.fromkeys(CODES[:3], "due") | {CODES[3]: "pending"}
        check_exits(CLOSE_DAY, revision, states)
        count = len(feishu.sent)
        maintenance_tick(supervisor)
        inspection = inspect(CLOSE_DAY)
        check_holdings_html(CLOSE_DAY, CODES[3:])
        buttons = card_buttons(feishu, inspection)
        assert inspection["revision"] == revision
        assert set(buttons) == {
            (code, action) for code in REASONS for action in ("approve", "deny")
        }, buttons.keys()
        sent = dict(feishu.sent[count:])
        for code, reason in REASONS.items():
            message, _, text = buttons[code, "approve"]
            assert message in sent, code
            assert reason in text and f"数量 {QUANTITY}" in text, text
            assert CODES[3] not in json.dumps(sent[message], ensure_ascii=False)
        check_orders("SELL", ())
        check(CLOSE_DAY, "close-card", at=now.isoformat())

        first = CODES[0]
        old_button = buttons[first, "approve"]
        approve(old_button)
        assert any(item["code"] == first and item["state"] == "blocked"
                   and item["reason"] == "exit_inventory_unverified"
                   for item in inspect(CLOSE_DAY)["items"])
        check_orders("SELL", ())
        check(CLOSE_DAY, "approved-preopen")

        now = datetime.fromisoformat(f"{CLOSE_DAY}T09:05:00+08:00")
        capture_details(inbox, command)
        revision = publish(CLOSE_DAY, owner, revision)
        check_exits(CLOSE_DAY, revision, states | {CODES[3]: "clear"})
        count = len(feishu.sent)
        maintenance_tick(supervisor)
        inspection = inspect(CLOSE_DAY)
        check_holdings_html(CLOSE_DAY, ())
        new_buttons = card_buttons(feishu, inspection)
        replacement = new_buttons[first, "approve"]
        assert replacement[0] == old_button[0]
        assert not any(
            button.get("value", {}).get("action") in {"approve", "deny", "withdraw"}
            for _, card in feishu.sent[count:]
            for element in card["elements"]
            for button in element.get("actions", ())
        )
        assert replacement[1]["revision"] == revision
        updated_card = feishu.messages[old_button[0]]
        assert old_button[1] not in [
            button.get("value") for element in updated_card["elements"]
            for button in element.get("actions", ())
        ]
        assert all(item["state"] == "actionable" for item in inspection["items"]
                   if item.get("is_exit"))
        rejected = callback(old_button)
        assert rejected["type"] == "error" and rejected["content"], rejected
        assert any(item["code"] == first and item["state"] == "actionable"
                   for item in inspect(CLOSE_DAY)["items"])
        check_orders("SELL", ())
        check(CLOSE_DAY, "reissued-card")

        sdk.sellable = True
        sdk.prices.update(zip(CODES[:3], ("9", "11", "10.5"), strict=True))
        approve(replacement)
        assert any(item["code"] == first and item["state"] == "active"
                   for item in inspect(CLOSE_DAY)["items"])
        check_orders("SELL", (first,))
        check(CLOSE_DAY, "reapproved-preopen")

        now = datetime.fromisoformat(f"{CLOSE_DAY}T09:30:00+08:00")
        [pending] = [order for order in sdk.orders if order["trd_side"] == "SELL"]
        pending.update(order_status="FILLED_ALL", dealt_qty=pending["qty"],
                       dealt_avg_price=sdk.prices[first])
        supervisor._dispatch(now)
        check_orders("SELL", (first,))
        maintenance_tick(supervisor)
        check(CLOSE_DAY, "opened-session")

        now = datetime.fromisoformat(f"{CLOSE_DAY}T09:31:00+08:00")
        maintenance_tick(supervisor)
        for index, code in enumerate(CODES[1:3], start=2):
            button = card_buttons(feishu, inspect(CLOSE_DAY))[code, "approve"]
            assert button[0] == new_buttons[code, "approve"][0], code
            approve(button)
            check_orders("SELL", CODES[:index])
        check(CLOSE_DAY, "intraday")

        maintenance_tick(supervisor)
        assert watch_codes() == {CODES[3]}
        assert kelly_stats() == ["3", "3", "66.67%", "1.67%"], kelly_stats()
        check(CLOSE_DAY, "settled")

        callback(button)
        supervisor = supervisor_for_stock()
        maintenance_tick(supervisor)
        check_orders("BUY", CODES)
        check_orders("SELL", CODES[:3])
        assert rows(database, "SELECT token FROM attempts WHERE state='unknown'") == []
        assert watch_codes() == {CODES[3]}
        assert kelly_stats() == ["3", "3", "66.67%", "1.67%"]
        check(CLOSE_DAY, "no-replay")
        print(json.dumps({"complete": True}), file=stream, flush=True)


def play_hk(saved, pin, output):
    """Open two long stocks, miss one market at a time, then close the HK round."""
    home = Path.home()
    config_path = home / CONFIG
    service_path = config_path / "skill-releases" / pin / "services/trend_v3"
    skill = service_path / ".agents/skills/trend-v3-daily-report"
    sys.path[:0] = list(map(str, (config_path, service_path / "src",
                                service_path / "report_entry", skill)))

    import hourly_visual
    from daily_publisher import publish_day
    from html_dom import Parser

    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.interactive_notify import FeishuReportNotifier
    from trend_v3.interactive_web import Supervisor
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.paper_approval import ActionSigner, ApprovalConfig, ApprovalService
    from trend_v3.paper_broker import CompositePaperBroker, futu_route
    from trend_v3.paper_futu import FutuPaperBroker

    assert hourly_visual.collector_release_identity() == pin
    scene = read(saved)
    assert scene["day"] == MIXED_OPEN_DAY
    root = home / DATA
    reports = root / "reports"
    database = reports / "_evidence" / LEDGER
    database.parent.mkdir(parents=True)
    now = datetime.fromisoformat(scene["submissions"][0]["observed_at"])

    def clock():
        return now

    sdk = MixedStockSDK("mixed", clock)
    cn = sdk.adapters["CN"] = StockSDK(clock)
    hk = sdk.adapters["HK"] = HKStockSDK(clock, database)
    config = ApprovalConfig(
        home, release_pin=pin, external_base_url="https://reports.example.invalid",
        allowed_feishu_open_ids=(OPERATOR,),
    )
    configure_feishu(config)
    feishu = FeishuHTTP()

    def supervisor_for_stock():
        def broker():
            adapter = FutuPaperBroker(sdk.settings(), sdk=sdk, clock=clock)
            return CompositePaperBroker([futu_route(adapter)])

        signer = ActionSigner(b"0" * 32)
        service = ApprovalService(config, signer, broker_factory=broker, clock=clock)
        notifier = FeishuReportNotifier(
            config, signer, request_json=feishu.request,
            inspect_report=service.inspect_report, clock=clock,
        )
        supervisor = Supervisor(service, startup_pin=pin, notifier=notifier)
        supervisor.maintenance_wake = MaintenanceTick()
        return supervisor

    supervisor = supervisor_for_stock()

    def callback(button):
        message, value, _ = button
        with FeishuCardActionHandler(supervisor.service, supervisor.notifier) as handler:
            [ack] = click_feishu_button(handler, message, value)
        payload = json.loads(ack.payload)
        assert payload["code"] == 200, payload
        return json.loads(base64.b64decode(payload["data"]))["toast"]

    def publish(day, owner):
        result = publish_day(home, day, now, pin=pin, service=service_path, owner=owner)
        assert result["status"] == "published", (day, result)
        return frozen_report(root, day, result["revision"], pin)

    def watch_codes():
        return {row["code"] for row in read(root / "held-watch.json")["symbols"]}

    def kelly_stats():
        dom = Parser((reports / f"{HK_ONLY_DAY}.html").read_text()).root
        [group] = [row for row in dom.all("tr", "kelly-group-row")
                   if row.all("summary")[0].text().strip() == "港股科技"]
        return [cell.text() for cell in group.all("td")][:4]

    def sale_orders():
        return [order for order in sdk.orders if order["trd_side"] == "SELL"]

    def capture_detail(inbox, command, market, code, basis, close, labels):
        exchange, search = code.split(".")
        at = now.isoformat()
        frame = inbox / f"{market}-detail.png"
        frame.write_bytes(placeholder_png(f"{market}-{at}"))
        digest = sha256(frame.read_bytes()).hexdigest()
        [image] = command("capture-frames", {"records": [{
            "path": frame.name, "sha256": digest, "observed_at": at,
        }]})["records"]
        assert command("held", {"observed_at": at, "observations": [{
            "market": market, "instrument_type": "stock", "code": code,
            "instrument_id": f"{search[1:] if market == 'HK' else search}.{exchange}",
            "platform_id": search, "surface": "official-detail", "data_date": basis,
            "updated_at": f"{basis}T{close}+08:00", "observed_at": at,
            "temperature": "温", "signals": labels, "source": image["path"],
            "frame_sha256": digest,
        }]})["status"] == "updated"

    def capture_close_board(inbox, command, basis):
        board = scene["submissions"][0]
        at = now.isoformat()
        board_rows = [
            row | {"row_date": basis, "strength": 55, "temperature": "温"}
            for row in board["payload"]["rows"] if row["name"] in replacements
        ]
        board = board | {"payload": board["payload"] | {
            "observed_at": at, "page_time_iso": at, "page_timestamp": f"{now:%m/%d %H:%M}",
            "header_count": len(board_rows), "rows": board_rows,
        }}
        status = replay_submission(board, None, inbox, now, now.replace(minute=0), command,
                                   {"frame_time_replacements": 0})
        assert status in {"baseline", "current"}, status

    with output.open("x") as stream:
        def check(day, checkpoint):
            print(json.dumps({"day": day, "checkpoint": checkpoint}), file=stream, flush=True)

        owner, inbox, command = capture_day(home, MIXED_OPEN_DAY, clock)
        replacements = {"老登资产代表": "699998.SH", "港股科技": "9990.HK"}
        for entry in scene["submissions"]:
            if symbol := replacements.get(entry["group"]):
                [member] = entry["payload"]["members"]
                member["instrument_id"] = symbol
            now = datetime.fromisoformat(entry["observed_at"])
            slot = now.replace(minute=0, second=0, microsecond=0)
            status = replay_submission(entry, None, inbox, now, slot, command,
                                       {"frame_time_replacements": 0})
            assert status in {"baseline", "current", "partial", "complete"}, (entry, status)
        now = datetime.fromisoformat(f"{MIXED_OPEN_DAY}T09:32:00+08:00")
        publish(MIXED_OPEN_DAY, owner)
        maintenance_tick(supervisor)
        for code in (MIXED_CN, MIXED_HK):
            buttons = card_buttons(feishu, supervisor.service.inspect_report(MIXED_OPEN_DAY))
            assert callback(buttons[code, "approve"])["type"] == "info"
        maintenance_tick(supervisor)
        assert {(order["code"], order["trd_side"], order["qty"]) for order in sdk.orders} == {
            (MIXED_CN, "BUY", QUANTITY), (MIXED_HK, "BUY", QUANTITY),
        }
        assert len(sdk.orders) == 2 and watch_codes() == {MIXED_CN, MIXED_HK}
        check(MIXED_OPEN_DAY, "mixed-opened")

        hk.sellable = False
        for day, market, code, missing, basis, close in (
            (CN_ONLY_DAY, "CN", MIXED_CN, MIXED_HK, MIXED_OPEN_DAY, "15:00:00"),
            (HK_ONLY_DAY, "HK", MIXED_HK, MIXED_CN, CN_ONLY_DAY, "16:10:00"),
        ):
            capture_at = f"{basis}T18:05:00" if market == "HK" else f"{day}T08:05:00"
            now = datetime.fromisoformat(f"{capture_at}+08:00")
            cn.prior_close = hk.prior_close = f"{basis} {close}"
            owner, inbox, command = capture_day(home, day, clock)
            capture_close_board(inbox, command, basis)
            targets = command("held-watch")
            assert targets == {"status": "ready", "targets": [
                {"market": "CN", "search": "699998", "data_date": basis},
                {"market": "HK", "search": "09990", "data_date": basis},
            ]}, targets
            capture_detail(inbox, command, market, code, basis, close, ["危险信号"])
            frozen = publish(day, owner)
            exits = frozen.selection["held_exits"]["rows"]
            assert {row["code"]: row["state"] for row in exits} == {
                missing: "pending", code: "due",
            }, exits
            sent_before = len(feishu.sent)
            maintenance_tick(supervisor)
            buttons = card_buttons(feishu, supervisor.service.inspect_report(day))
            assert set(buttons) == {(code, "approve"), (code, "deny")}, buttons
            assert buttons[code, "approve"][0] in dict(feishu.sent[sent_before:])
            assert not sale_orders()
            check(day, "hk-evening-card" if market == "HK" else "cn-only-card")

        evening_button = buttons[MIXED_HK, "approve"]
        now = datetime.fromisoformat(f"{HK_ONLY_DAY}T08:05:00+08:00")
        assert command("held-watch") == {"status": "ready", "targets": [
            {"market": "CN", "search": "699998", "data_date": CN_ONLY_DAY},
        ]}
        maintenance_tick(supervisor)
        buttons = card_buttons(feishu, supervisor.service.inspect_report(HK_ONLY_DAY))
        old_button = buttons[MIXED_HK, "approve"]
        assert old_button[0] == evening_button[0]
        for field in ("plan_id", "item_id", "revision"):
            assert old_button[1][field] == evening_button[1][field], field
        assert not sale_orders()

        before = kelly_stats()
        assert before[1] == "0", before
        assert "危险信号" in old_button[2] and f"数量 {QUANTITY}" in old_button[2]
        assert callback(old_button)["type"] == "info"
        [blocked] = [item for item in supervisor.service.inspect_report(HK_ONLY_DAY)["items"]
                     if item["code"] == MIXED_HK]
        assert (blocked["state"], blocked["reason"]) == ("blocked", "exit_inventory_unverified")
        assert not sale_orders()

        now = now.replace(minute=7)
        capture_detail(inbox, command, "CN", MIXED_CN, CN_ONLY_DAY, "15:00:00", [])
        publish(HK_ONLY_DAY, owner)
        hk.sellable = True
        maintenance_tick(supervisor)
        buttons = card_buttons(feishu, supervisor.service.inspect_report(HK_ONLY_DAY))
        button = buttons[MIXED_HK, "approve"]
        assert button[0] == old_button[0] and button[1]["revision"] != old_button[1]["revision"]
        assert callback(old_button)["type"] == "error"
        assert not sale_orders()
        assert callback(button)["type"] == "info"
        assert len(sale_orders()) == 1, supervisor.service.inspect_report(HK_ONLY_DAY)["items"]
        [sale] = sale_orders()
        assert (sale["code"], sale["qty"], sale["order_type"], sale["trd_env"]) == (
            MIXED_HK, QUANTITY, "MARKET", "SIMULATE",
        )
        assert sale["order_status"] == "SUBMITTED" and sale["dealt_qty"] == 0
        assert watch_codes() == {MIXED_CN, MIXED_HK}
        callback(button)
        supervisor = supervisor_for_stock()
        maintenance_tick(supervisor)
        assert sale_orders() == [sale]
        check(HK_ONLY_DAY, "hk-preopen-once")

        now = datetime.fromisoformat(f"{HK_ONLY_DAY}T09:30:00+08:00")
        # Buy at HKD 10, sell at HKD 12. Gross gain HKD 4,000 on HKD 20,000.
        sale.update(order_status="FILLED_ALL", dealt_qty=QUANTITY, dealt_avg_price="12")
        supervisor._dispatch(now)
        maintenance_tick(supervisor)
        assert watch_codes() == {MIXED_CN}
        assert kelly_stats() == ["1", "1", "100.00%", "20.00%"], kelly_stats()
        assert not rows(database, "SELECT token FROM attempts WHERE state='unknown'")
        callback(button)
        supervisor = supervisor_for_stock()
        maintenance_tick(supervisor)
        assert sale_orders() == [sale]
        assert kelly_stats() == ["1", "1", "100.00%", "20.00%"]
        check(HK_ONLY_DAY, "hk-flat-one-kelly-round")

        now = datetime.fromisoformat(f"{HK_ONLY_DAY}T18:05:00+08:00")
        cn.prior_close = f"{HK_ONLY_DAY} 15:00:00"
        owner, inbox, command = capture_day(home, EVENING_EXIT_DAY, clock)
        capture_close_board(inbox, command, HK_ONLY_DAY)
        assert command("held-watch") == {"status": "ready", "targets": [
            {"market": "CN", "search": "699998", "data_date": HK_ONLY_DAY},
        ]}
        capture_detail(inbox, command, "CN", MIXED_CN, HK_ONLY_DAY, "15:00:00", ["危险信号"])
        frozen = publish(EVENING_EXIT_DAY, owner)
        [exit_row] = frozen.selection["held_exits"]["rows"]
        assert (exit_row["code"], exit_row["state"]) == (MIXED_CN, "due")
        maintenance_tick(supervisor)
        evening_buttons = card_buttons(feishu, supervisor.service.inspect_report(EVENING_EXIT_DAY))
        evening = evening_buttons[MIXED_CN, "approve"]
        assert "危险信号" in evening[2] and sale_orders() == [sale]
        check(EVENING_EXIT_DAY, "cn-evening-card")

        now = datetime.fromisoformat(f"{EVENING_EXIT_DAY}T08:05:00+08:00")
        assert command("held-watch") == {"status": "skip", "reason": "already_collected"}
        assert sale_orders() == [sale]
        now = now.replace(hour=9, minute=31)
        maintenance_tick(supervisor)
        day_buttons = card_buttons(feishu, supervisor.service.inspect_report(EVENING_EXIT_DAY))
        current = day_buttons[MIXED_CN, "approve"]
        assert current[0] == evening[0]
        for field in ("plan_id", "item_id", "revision"):
            assert current[1][field] == evening[1][field], field
        assert callback(current)["type"] == "info"
        closed_orders = sale_orders()
        assert len(closed_orders) == 2, closed_orders
        by_code = {order["code"]: order for order in closed_orders}
        assert by_code[MIXED_HK] == sale
        cn_sale = by_code[MIXED_CN]
        assert (cn_sale["code"], cn_sale["qty"], cn_sale["order_type"], cn_sale["trd_env"]) == (
            MIXED_CN, QUANTITY, "MARKET", "SIMULATE",
        )
        maintenance_tick(supervisor)
        assert watch_codes() == set()
        check(EVENING_EXIT_DAY, "cn-evening-card-settled")
        print(json.dumps({"complete": True}), file=stream, flush=True)
