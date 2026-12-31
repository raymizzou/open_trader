"""Feishu interactive notifications against a private ledger and fake HTTP."""

import json
import sqlite3
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

import pytest
from test_paper_crypto_plan import NOW
from test_paper_entry import DAY, private_input


class FeishuHTTP:
    def __init__(self):
        self.messages = []

    def post(self, url, body, headers, timeout):
        assert timeout == 10
        if url.endswith("/auth/v3/tenant_access_token/internal"):
            assert body == {"app_id": "fixture-app", "app_secret": "fixture-secret"}
            return {"code": 0, "tenant_access_token": "fixture-token"}
        assert url.endswith("/im/v1/messages?receive_id_type=chat_id")
        assert headers == {"Authorization": "Bearer fixture-token"}
        self.messages.append(body)
        return {"code": 0, "data": {"message_id": f"om_{len(self.messages)}"}}


def make_notifier(home, http, **transport):
    from trend_v3.interactive_notify import FeishuReportNotifier
    from trend_v3.paper_approval import ActionSigner, ApprovalConfig

    env = home / "feishu.env"
    env.write_text("FEISHU_APP_ID=fixture-app\nFEISHU_APP_SECRET=fixture-secret\n")
    env.chmod(0o600)
    config = ApprovalConfig(
        home=home, external_base_url="https://report.example.invalid"
    )
    config.feishu_alert_config_path.parent.mkdir(
        mode=0o700, parents=True, exist_ok=True
    )
    private_input(
        config.feishu_alert_config_path.parent,
        config.feishu_alert_config_path.name,
        {
            "type": "feishu_app",
            "receive_id_type": "chat_id",
            "receive_id": "fixture-chat",
            "env_file": str(env),
            "base_url": "https://feishu.example.invalid/open-apis",
        },
    )
    signer = ActionSigner(b"fixture-notification-key" * 2)
    return FeishuReportNotifier(
        config, signer, **(transport or {"post_json": http.post})
    )


def inspection(state):
    return {
        "report_date": DAY,
        "revision": "v02",
        "plan_id": "fixture-plan",
        "items": [
            {
                "code": "CC.BTCUSDT",
                "group_name": "加密币",
                "name": "Bitcoin",
                "plan_id": "fixture-plan",
                "item_id": "fixture-item",
                "approve_token": "fixture-approve",
                "deny_token": "fixture-deny",
                "issued_at": NOW.isoformat(),
                "expires_at": NOW.replace(day=25).isoformat(),
                "opens_at": NOW.replace(hour=0, minute=0).isoformat(),
                "closes_at": NOW.replace(day=25, hour=0, minute=0).isoformat(),
                "is_preopen": False,
                "direction_label": "做多 1x",
                "quantity": "0.0022",
                "route_label": "Binance Demo USDS-M 1x",
                "state": state,
            }
        ],
    }


@pytest.mark.parametrize("expired_click", [False, True])
def test_order_notice_retries_failed_post_with_same_uuid(tmp_path, expired_click):
    from trend_v3.interactive_notify import NotificationError

    class FlakyHTTP(FeishuHTTP):
        def post(self, url, body, headers, timeout):
            reply = super().post(url, body, headers, timeout)
            if len(self.messages) == 1 and "uuid" in body:
                return {"code": 1}
            return reply

    report = inspection("actionable" if expired_click else "blocked")
    [item] = report["items"]
    item["is_exit"] = True
    reason = "同意已过期" if expired_click else "可卖持仓待核"
    if not expired_click:
        item.update(approved_at=NOW.isoformat(), reason_text=reason)
    http = FlakyHTTP()
    notifier = make_notifier(
        tmp_path, http, post_json=http.post, inspect_report=lambda _: report,
        order_receipts=lambda *_, **__: [],
    )

    with pytest.raises(NotificationError):
        if expired_click:
            notifier.notify_rejected_click(
                {"report_date": DAY, "plan_id": report["plan_id"],
                 "item_id": item["item_id"]},
                NOW, reason,
            )
        else:
            notifier.notify_orders(report, now=NOW)
    for _ in range(2):
        notifier.notify_orders(report, now=NOW)

    first, retry = http.messages
    assert first["uuid"] == retry["uuid"]
    card = json.loads(retry["content"])
    assert "没有下单成功" in card["header"]["title"]["content"]
    assert card["elements"][0]["content"] == (
        f"Bitcoin · CC.BTCUSDT · 平仓 · 数量 0.0022 · 原因 {reason}"
    )
    assert not (notifier.store.path.parent / "order-notices").exists()


def test_rejected_click_notice_omits_unavailable_order_details(tmp_path):
    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    notifier.notify_rejected_click(
        {"report_date": DAY, "item_id": "retired-item"}, NOW, "同意已过期",
    )
    [message] = http.messages
    card = json.loads(message["content"])
    assert "委托状态待核" in card["header"]["title"]["content"]
    assert card["elements"][0]["content"] == "原因 同意已过期"


@pytest.mark.parametrize("failure", [None, "post", "confirm"])
def test_daily_readonly_notice_via_supervisor_defers_card_updates_until_plan_inspection(  # noqa: E501
    tmp_path, monkeypatch, failure,
):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import timedelta
    from threading import Barrier, Event
    from types import SimpleNamespace

    from test_paper_approval import approval_case
    from test_paper_crypto_exit import prepare_exits, publish_fixture

    from trend_v3.interactive_web import Supervisor

    evening = (NOW - timedelta(days=1)).replace(hour=16, minute=5)
    clock = SimpleNamespace(now=evening)
    service, _, _ = approval_case(tmp_path, cutoff=evening, clock=lambda: clock.now)

    class Transport(CardHTTP):
        def post(self, url, body, headers, timeout):
            receipt = super().post(url, body, headers, timeout)
            if failure == "post" and len(self.messages) == 1 and "content" in body:
                raise TimeoutError("daily notification response was lost")
            return receipt

    http = Transport()
    notifier = make_notifier(tmp_path, http, request_json=http.request)

    def unavailable(*_args, **_kwargs):
        raise OSError("fixture stage interrupted")

    def tick(current=None):
        supervisor = Supervisor(
            service, startup_pin="test", notifier=current or notifier,
        )
        supervisor.maintenance_wake = Event()
        supervisor.maintenance_wake.wait = lambda _: supervisor.stop()
        supervisor._maintain()

    second = make_notifier(tmp_path, http, request_json=http.request)
    token_barrier = Barrier(2, timeout=5)
    fetch_token = notifier._tenant_token

    def concurrent_token(settings):
        token_barrier.wait()
        return fetch_token(settings)

    with monkeypatch.context() as scoped:
        scoped.setattr(service, "inspect_report", unavailable)
        scoped.setattr(notifier, "_tenant_token", concurrent_token)
        scoped.setattr(second, "_tenant_token", concurrent_token)
        if failure == "confirm":
            scoped.setattr(notifier.store, "confirm_daily_notice", unavailable)
            scoped.setattr(second.store, "confirm_daily_notice", unavailable)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(tick, notifier)
            alternate = pool.submit(tick, second)
            first.result(timeout=10)
            alternate.result(timeout=10)
    [notice] = http.messages
    assert not decision_buttons(json.loads(notice["content"]))
    assert f"/reports/{DAY}?grant=" in notice["content"]
    with sqlite3.connect(notifier.store.path) as db:
        assert db.execute(
            "SELECT report_date, status FROM feishu_daily_report_notices",
        ).fetchall() == [(DAY, "pending" if failure else "confirmed")]

    def decision_cards():
        return [row for row in http.messages if decision_buttons(
            json.loads(row["content"]),
        )]

    clock.now = NOW
    tick()
    # A new Supervisor and notifier reuse the same durable notice reservation.
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    tick()
    assert len(http.messages) == 1
    assert notifier.notify_if_needed(inspection("actionable"), now=NOW) == "om_2"
    assert len(decision_cards()) == 1 and len(http.messages) == 2
    clock.now = NOW + timedelta(minutes=1)
    evidence = prepare_exits(service.config.data_root, clock.now, "v03", [])
    publish_fixture(tmp_path, evidence)
    with monkeypatch.context() as scoped:
        scoped.setattr(service, "inspect_report", unavailable)
        tick()
    assert not http.patches
    tick()
    [(retired_id, retired)] = http.patches
    assert retired_id == "om_2" and "v03" in json.dumps(retired)
    assert not decision_buttons(retired)
    assert len(http.messages) == 2
    clock.now += timedelta(days=1)
    tick()
    assert len(decision_cards()) == 1 and len(http.messages) == 2


def test_actionable_evening_card_posts_at_taipei_16_not_before(tmp_path):
    from datetime import timedelta

    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    start = datetime.fromisoformat("2026-11-23T16:00:00+08:00")
    planned = inspection("actionable")
    [item] = planned["items"]
    item.update(
        code="SH.600001", name="测试股票", group_name="A股",
        route_label="Futu SIMULATE", quantity=None, approved_fraction="0.02",
        is_preopen=True,
        issued_at=(start - timedelta(seconds=1)).isoformat(),
        opens_at=f"{DAY}T09:30:00+08:00", closes_at=f"{DAY}T15:00:00+08:00",
        expires_at=f"{DAY}T15:00:00+08:00",
    )

    assert notifier.notify_if_needed(planned, now=start - timedelta(seconds=1)) is None
    assert http.messages == []
    assert notifier.notify_if_needed(planned, now=start) == "om_1"
    [message] = http.messages
    assert len(decision_buttons(json.loads(message["content"]))) == 2


@pytest.mark.parametrize("dispatch_delay", [3, 600], ids=["within-slack", "deadline"])
def test_preopen_and_crypto_card_buttons_last_until_market_close(  # noqa: E501
    tmp_path, monkeypatch, dispatch_delay,
):
    from contextlib import contextmanager
    from dataclasses import replace
    from datetime import timedelta
    from types import SimpleNamespace

    from test_feishu_ws import ack_toast, action_frame
    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_exec import FilledOpenD

    from trend_v3.feishu_ws import FeishuCardActionHandler
    from trend_v3.paper_approval import ApprovalAuthError

    opens = datetime.fromisoformat(f"{DAY}T09:30:00-05:00")
    clock = SimpleNamespace(now=opens - timedelta(seconds=1))
    sdk = FilledOpenD()
    service, _, _ = approval_case(tmp_path, stock=True, sdk=sdk, cutoff=clock.now,
                                  clock=lambda: clock.now)
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    plan = service.inspect_report(DAY) | {"display_synced": False}
    stock = next(item for item in plan["items"] if item["code"] == "US.ABC")
    crypto = next(item for item in plan["items"] if item["code"] == "CC.BTCUSDT")
    assert notifier.notify_if_needed(plan, now=clock.now) == "om_1"
    card = json.loads(http.messages[0]["content"])

    def text_above_buttons(document, item):
        for index, element in enumerate(document["elements"]):
            if element["tag"] == "action" and any(
                button.get("value", {}).get("item_id") == item["item_id"]
                for button in element["actions"]
            ):
                return document["elements"][index - 1]["content"]
        pytest.fail("approved phase has no decision controls")

    prior = text_above_buttons(card, stock)
    assert all(part in prior for part in (
        "立即发送", "10 分钟", stock["opens_at"], stock["closes_at"],
    ))
    assert "排队" not in prior
    assert stock["expires_at"] == stock["closes_at"]
    assert crypto["expires_at"] == crypto["closes_at"]
    assert all(part in text_above_buttons(card, crypto) for part in (
        "1x", "立即发送", "10 分钟", crypto["closes_at"],
    ))

    after_midnight = datetime.fromisoformat("2026-11-25T00:01:00+08:00")
    service.validate_decision(**request_for(stock, plan), now=after_midnight)
    for item in (stock, crypto):
        with pytest.raises(ApprovalAuthError):
            service.validate_decision(
                **request_for(item, plan),
                now=datetime.fromisoformat(item["closes_at"]),
            )

    clock.now = opens + timedelta(milliseconds=500)
    clicked = clock.now
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    read_proportional = service._read_proportional

    @contextmanager
    def read_after_wake(scope, plan, line, now, read_by):
        assert now == opens + timedelta(milliseconds=500)
        with read_proportional(scope, plan, line, now, read_by) as result:
            clock.now = clicked + timedelta(seconds=dispatch_delay)
            yield result

    monkeypatch.setattr(service, "_read_proportional", read_after_wake)
    acknowledgements = []
    with FeishuCardActionHandler(service, notifier) as handler:
        handler.handle(action_frame(request_for(stock, plan)), acknowledgements.append)
        assert ack_toast(acknowledgements[-1])["type"] == "info"
        assert handler.wait_idle(timeout=5)
    result = next(item for item in service.inspect_report(DAY)["items"]
                  if item["item_id"] == stock["item_id"])
    if dispatch_delay == 600:
        assert result["state"] == "actionable"
        assert result["reason"] == "late_dispatch_deadline"
        assert result["approve_token"] != stock["approve_token"]
        assert sdk.writes == []
        return
    assert result["state"] == "filled"
    assert len(sdk.writes) == 1 and sdk.writes[0]["code"] == "US.ABC"


@pytest.mark.parametrize("has_blocked_etfs", [True, False])
def test_no_decision_no_card(tmp_path, has_blocked_etfs):
    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    state = inspection("blocked")
    item = state["items"][0]
    blocked_etfs = [
        item | {
            "code": code, "name": code, "item_id": code,
            "route_label": "Futu SIMULATE", "group_name": "美股",
        }
        for code in ("US.SPY", "US.QQQ")
    ]
    ready = state | {
        "items": blocked_etfs if has_blocked_etfs else [],
        "ready_classes": ["美股"],
        "wave_ready": True,
    }

    assert notifier.notify_if_needed(ready, now=NOW) is None
    assert http.messages == []


def test_mixed_wave_only_posts_current_decisions(tmp_path):
    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    state = inspection("actionable")
    opening = state["items"][0] | {
        "opens_at": f"{DAY}T00:00:00+08:00",
        "closes_at": f"{DAY}T23:59:59+08:00",
        "is_preopen": False,
    }
    exit_item = opening | {
        "code": "CC.ETHUSDT", "name": "ETH", "item_id": "fixture-exit",
        "direction_label": "平多（全平）", "is_exit": True,
    }
    blocked = opening | {
        "code": "US.SPY", "name": "SPY", "item_id": "blocked", "state": "blocked",
    }
    unsigned = opening | {
        "code": "US.QQQ", "name": "QQQ", "item_id": "unsigned", "deny_token": None,
    }

    assert notifier.notify_if_needed(
        state | {"items": [opening, exit_item, blocked, unsigned]}, now=NOW,
    ) == "om_1"

    [message] = http.messages
    card = json.loads(message["content"])
    assert [
        (button["value"]["item_id"], button["value"]["action"])
        for button in decision_buttons(card)
    ] == [
        ("fixture-item", "approve"), ("fixture-item", "deny"),
        ("fixture-exit", "approve"), ("fixture-exit", "deny"),
    ]
    assert "CC.BTCUSDT" in message["content"] and "CC.ETHUSDT" in message["content"]
    assert "US.SPY" not in message["content"] and "US.QQQ" not in message["content"]


def test_preopen_card_updates_at_each_market_open(tmp_path):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    state = inspection("actionable")
    first_open = NOW.replace(hour=9, minute=0)
    second_open = NOW.replace(hour=9, minute=30)
    item = state["items"][0] | {
        "route_label": "Futu SIMULATE", "closes_at": NOW.replace(hour=15).isoformat(),
    }
    equity = [
        item | {
            "code": code, "name": code, "item_id": code, "opens_at": opens.isoformat(),
        }
        for code, opens in (("SH.600000", first_open), ("HK.00005", second_open))
    ]

    def inspect_at(now):
        return state | {"items": [
            item | {"is_preopen": now < datetime.fromisoformat(item["opens_at"])}
            for item in equity
        ]}

    assert notifier.notify_if_needed(inspect_at(NOW), now=NOW) == "om_1"
    [message] = http.messages
    assert "立即发送" in message["content"]
    assert "排队" not in message["content"]
    assert [
        button["value"]["item_id"]
        for button in decision_buttons(json.loads(message["content"]))
    ] == ["SH.600000"] * 2 + ["HK.00005"] * 2
    assert notifier.notify_if_needed(inspect_at(first_open), now=first_open) is None
    restarted = make_notifier(tmp_path, http, request_json=http.request)
    second_wave = inspect_at(second_open)
    assert restarted.notify_if_needed(second_wave, now=second_open) is None
    assert len(http.messages) == 1
    assert [message_id for message_id, _ in http.patches] == ["om_1", "om_1"]
    first_patch, second_patch = (json.dumps(card, ensure_ascii=False)
                                 for _, card in http.patches)
    assert f"开盘 {second_open.isoformat()}" in first_patch
    assert f"开盘 {first_open.isoformat()}" not in first_patch
    assert "开盘" not in second_patch


def test_later_eligible_item_same_plan(tmp_path):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    state = inspection("actionable")
    [first] = state["items"]
    later = first | {"code": "CC.ETHUSDT", "name": "ETH", "item_id": "later"}
    blocked = state | {"items": [first, later | {"state": "blocked"}]}
    eligible = state | {"items": [first, later]}
    at = NOW.replace(minute=31)

    assert notifier.notify_if_needed(blocked, now=NOW) == "om_1"
    assert notifier.notify_if_needed(eligible, now=at) == "om_2"
    assert make_notifier(tmp_path, http, request_json=http.request).notify_if_needed(
        eligible, now=at,
    ) is None

    first_post, later_post = http.messages
    assert "CC.ETHUSDT" not in first_post["content"]
    assert "CC.BTCUSDT" not in later_post["content"]
    assert [
        button["value"]["item_id"]
        for button in decision_buttons(json.loads(later_post["content"]))
    ] == ["later", "later"]
    assert first_post["uuid"] != later_post["uuid"]
    assert http.patches == []


def test_decided_during_delivery_never_posts_stale_item(tmp_path):
    ready = _four_part_inspection()
    [first, second, third, fourth] = ready["items"]
    current = ready

    class DecisionBeforeSecondPart(CardHTTP):
        def post(self, url, body, headers, timeout):
            nonlocal current
            result = super().post(url, body, headers, timeout)
            if "content" in body and len(self.messages) == 1:
                current = ready | {"items": [
                    first, second | {"state": "denied", "state_text": "已拒绝"},
                    third, fourth,
                ]}
            return result

    http = DecisionBeforeSecondPart()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=lambda date, *, now: current,
    )
    assert notifier.notify_if_needed(ready, now=NOW) == "om_1"
    assert notifier.notify_if_needed(current, now=NOW) is None

    cards = [json.loads(message["content"]) for message in http.messages]
    assert [
        [button["value"]["item_id"] for button in decision_buttons(card)]
        for card in cards
    ] == [["shared"] * 2, ["item-2"] * 2, ["shared"] * 2]
    assert all("已拒绝" not in message["content"] for message in http.messages)
    assert not http.patches


def test_notifier_sends_feishu_app_link_on_first_pending_plan_and_dedupes_same_stage(
    tmp_path,
):
    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    state = inspection("actionable")
    assert notifier.notify_if_needed(state, now=NOW) == "om_1"
    assert make_notifier(tmp_path, http).notify_if_needed(state, now=NOW) is None
    [message] = http.messages
    assert (message["receive_id"], message["msg_type"]) == (
        "fixture-chat",
        "interactive",
    )
    card = json.loads(message["content"])
    assert card["config"]["update_multi"] is True
    assert card["header"]["title"]["content"] == f"{DAY} v02 · 待确认模拟盘交易计划"
    text = "\n".join(
        row["content"] for row in card["elements"] if row["tag"] == "markdown"
    )
    assert "开仓计划" in text and "CC.BTCUSDT" in text and "0.0022" in text
    assert "Binance Demo USDS-M 1x" in text
    approve, deny = decision_buttons(card)
    assert approve["value"] == {
        "report_date": DAY,
        "revision": "v02",
        "plan_id": "fixture-plan",
        "item_id": "fixture-item",
        "action": "approve",
        "signature": "fixture-approve",
        "issued_at": NOW.isoformat(),
        "expires_at": NOW.replace(day=25).isoformat(),
    }
    assert deny["value"] == approve["value"] | {
        "action": "deny",
        "signature": "fixture-deny",
    }
    link = urlsplit(card["elements"][-1]["actions"][0]["url"])
    assert (link.netloc, link.path) == ("report.example.invalid", f"/reports/{DAY}")
    token = parse_qs(link.query)["grant"][0]
    assert notifier.signer.verify_grant(token, now=NOW, report_date=DAY)
    with sqlite3.connect(notifier.store.path) as db:
        assert db.execute(
            "SELECT status, pending_count, feishu_message_id FROM feishu_notifications",
        ).fetchone() == ("sent", 1, "om_1")


def test_notifier_waits_for_actionable_row_then_dedupes_across_midnight(tmp_path):
    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    evening = datetime.fromisoformat("2026-11-23T20:00:00+08:00")
    midnight = datetime.fromisoformat(f"{DAY}T00:00:00+08:00")
    planning = inspection("night_planning_only")
    assert notifier.notify_if_needed(planning, now=evening) is None
    assert notifier.notify_if_needed(planning, now=evening) is None
    assert not http.messages and not notifier.store.path.exists()

    ready = inspection("actionable")
    ready["items"][0]["issued_at"] = midnight.isoformat()
    assert notifier.notify_if_needed(ready, now=midnight) == "om_1"
    assert notifier.notify_if_needed(ready, now=NOW) is None

    [message] = http.messages
    card = json.loads(message["content"])
    assert "待确认模拟盘交易计划" in card["header"]["title"]["content"]
    assert len(decision_buttons(card)) == 2
    with sqlite3.connect(notifier.store.path) as db:
        assert db.execute(
            "SELECT window_stage FROM feishu_notifications ORDER BY created_at",
        ).fetchall() == [("execution",)]


def test_notifier_suppresses_all_denied_items_and_keeps_state_sqlite_schema_clean(
    tmp_path,
):
    from test_paper_approval import approval_case, request_for

    from trend_v3.kelly_paper_source import read_execution

    http = FeishuHTTP()
    paper, _, _ = approval_case(tmp_path)
    pending = paper.inspect_report(DAY, now=NOW)
    [item] = pending["items"]
    paper.decide(**request_for(item, pending, "deny"), now=NOW)
    with read_execution(paper.database) as (_, original_schema):
        pass
    notifier = make_notifier(tmp_path, http)
    assert (
        notifier.notify_if_needed(paper.inspect_report(DAY, now=NOW), now=NOW) is None
    )
    assert http.messages == [] and not notifier.store.path.exists()
    assert notifier.notify_if_needed(inspection("actionable"), now=NOW) == "om_1"
    assert notifier.store.path.stat().st_mode & 0o777 == 0o600
    with read_execution(paper.database) as (db, schema):
        assert schema == original_schema
        assert db.execute("SELECT quantity FROM approvals").fetchone()[0] == "0"


def test_feishu_uncertain_send_is_reserved_across_restart_but_bad_config_can_retry(
    tmp_path,
):
    from datetime import timedelta

    import pytest

    from trend_v3.interactive_notify import NotificationError

    class LostReceipt(FeishuHTTP):
        def post(self, url, body, headers, timeout):
            result = super().post(url, body, headers, timeout)
            if "/im/v1/messages" in url:
                raise OSError("connection reset after send")
            return result

    original_http = LostReceipt()
    original = make_notifier(tmp_path, original_http)
    pending = inspection("actionable")
    with pytest.raises(NotificationError):
        original.notify_if_needed(pending, now=NOW)
    assert len(original_http.messages) == 1
    restarted_http = FeishuHTTP()
    restarted = make_notifier(tmp_path, restarted_http)
    assert restarted.notify_if_needed(pending, now=NOW + timedelta(minutes=65)) is None
    assert restarted_http.messages == []
    with sqlite3.connect(restarted.store.path) as database:
        row = database.execute(
            "SELECT status, feishu_message_id, sent_at FROM feishu_notifications"
        ).fetchone()
        assert row == ("unknown", None, None)
    [uncertain] = pending["items"]
    later_item = uncertain | {"code": "CC.ETHUSDT", "name": "ETH", "item_id": "later"}
    later = NOW + timedelta(minutes=66)
    expanded = pending | {"items": [uncertain, later_item]}
    assert restarted.notify_if_needed(expanded, now=later) == "om_1"
    [later_message] = restarted_http.messages
    assert later_message["uuid"] != original_http.messages[0]["uuid"]
    assert "CC.ETHUSDT" in later_message["content"]
    assert "CC.BTCUSDT" not in later_message["content"]
    assert restarted.notify_if_needed(expanded, now=later) is None

    broken_home = tmp_path / "bad-config"
    broken_home.mkdir()
    recovered_http = FeishuHTTP()
    broken = make_notifier(broken_home, recovered_http)
    (broken_home / "feishu.env").unlink()
    with pytest.raises(NotificationError):
        broken.notify_if_needed(pending, now=NOW)
    assert not broken.store.path.exists() and not recovered_http.messages
    repaired = make_notifier(broken_home, recovered_http)
    assert repaired.notify_if_needed(pending, now=NOW) == "om_1"
    assert len(recovered_http.messages) == 1


def test_feishu_token_timeout_keeps_stage_retryable_without_replaying_sent_message(
    tmp_path,
):
    from datetime import timedelta

    import pytest

    from trend_v3.interactive_notify import NotificationError

    class DelayedToken(FeishuHTTP):
        def __init__(self):
            super().__init__()
            self.auth_requests = 0

        def post(self, url, body, headers, timeout):
            if url.endswith("/auth/v3/tenant_access_token/internal"):
                self.auth_requests += 1
                if self.auth_requests == 1:
                    raise OSError("token timeout")
            return super().post(url, body, headers, timeout)

    http = DelayedToken()
    pending = inspection("actionable")
    notifier = make_notifier(tmp_path, http)
    with pytest.raises(NotificationError):
        notifier.notify_if_needed(pending, now=NOW)
    assert http.auth_requests == 1 and not http.messages
    reserved_after_timeout = notifier.store.path.exists()

    later = NOW + timedelta(minutes=65)
    restarted = make_notifier(tmp_path, http)
    assert restarted.notify_if_needed(pending, now=later) == "om_1"
    assert not reserved_after_timeout
    with sqlite3.connect(restarted.store.path) as db:
        assert db.execute(
            "SELECT status, feishu_message_id, created_at, sent_at "
            "FROM feishu_notifications"
        ).fetchone() == ("sent", "om_1", later.isoformat(), later.isoformat())
    assert restarted.notify_if_needed(pending, now=later) is None
    assert http.auth_requests == 2 and len(http.messages) == 1


def test_feishu_concurrent_token_prefetch_reserves_only_one_message(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    both_have_requested_auth = Barrier(2, timeout=5)

    class ConcurrentAuth(FeishuHTTP):
        def post(self, url, body, headers, timeout):
            if url.endswith("/auth/v3/tenant_access_token/internal"):
                both_have_requested_auth.wait()
            else:
                with sqlite3.connect(first.store.path) as db:
                    [status] = db.execute(
                        "SELECT status FROM feishu_notifications"
                    ).fetchone()
                    assert status == "unknown"
            return super().post(url, body, headers, timeout)

    http = ConcurrentAuth()
    first, second = (make_notifier(tmp_path, http) for _ in range(2))
    pending = inspection("actionable")
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [
            pool.submit(notifier.notify_if_needed, pending, now=NOW)
            for notifier in (first, second)
        ]
        assert {attempt.result(timeout=5) for attempt in attempts} == {"om_1", None}
    assert len(http.messages) == 1


def decision_buttons(card):
    return [
        button
        for element in card["elements"]
        if element["tag"] == "action"
        for button in element["actions"]
        if "value" in button
    ]


class CardHTTP(FeishuHTTP):
    def __init__(self):
        super().__init__()
        self.patches = []

    def request(self, url, body, headers, timeout, *, method="POST"):
        if method == "POST":
            return self.post(url, body, headers, timeout)
        assert method == "PATCH" and timeout == 10
        assert headers == {"Authorization": "Bearer fixture-token"}
        assert "/im/v1/messages/" in url
        self.patches.append((url.rsplit("/", 1)[-1], json.loads(body["content"])))
        return {"code": 0}


@pytest.mark.parametrize(
    "updates", [{"plan_id": None}, {"unavailable_reason": "blocked"}],
)
def test_notifier_skips_ready_wave_without_usable_plan(tmp_path, updates):
    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    waiting = inspection("actionable") | {
        "items": [], "wave_ready": True, "ready_classes": ["美股"],
    } | updates
    assert notifier.notify_if_needed(waiting, now=NOW) is None
    assert http.messages == []
    assert not notifier.store.path.exists()


def test_ready_empty_wave_stays_silent_and_retires_prior_buttons(tmp_path):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    first = inspection("actionable") | {"ready_classes": ["A股"], "wave_ready": False}
    assert notifier.notify_if_needed(first, now=NOW) is None
    assert not notifier.store.path.exists()
    assert notifier.notify_if_needed(first | {"wave_ready": True}, now=NOW) == "om_1"

    revision = first | {
        "revision": "v03",
        "plan_id": "fixture-plan-v03",
        "items": [],
        "wave_ready": True,
        "ready_classes": ["A股", "中国国债期货"],
        "waiting_classes": ["美股"],
    }
    assert notifier.notify_if_needed(revision, now=NOW) is None
    assert notifier.notify_if_needed(revision | {"revision": "v04"}, now=NOW) is None
    assert len(http.messages) == 1
    [(message_id, prior)] = http.patches
    assert message_id == "om_1"
    assert prior["header"]["template"] == "grey"
    assert prior["header"]["title"]["content"] == (
        f"Trend V3 交易计划已更新（本卡已被 v03 替代） · {DAY} v02"
    )
    assert not decision_buttons(prior)


def test_maintenance_restores_buttons_on_same_card_and_dedupes_steady_state(tmp_path):
    from datetime import timedelta

    ready = inspection("actionable") | {"wave_ready": True}
    [first] = ready["items"]
    ready["items"].append(first | {"code": "US.ABC", "item_id": "fixture-stock"})
    waiting = ready | {
        "wave_ready": False,
        "items": [
            item | {"state": "blocked", "reason_text": "等待行情核验"}
            for item in ready["items"]
        ],
    }
    current = ready

    class ChangesDuringPost(CardHTTP):
        def post(self, url, body, headers, timeout):
            nonlocal current
            result = super().post(url, body, headers, timeout)
            if "content" in body:
                assert len(decision_buttons(json.loads(body["content"]))) == 4
                current = waiting
            return result

    http = ChangesDuringPost()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=lambda *args, **kwargs: current,
    )
    assert notifier.notify_if_needed(ready, now=NOW) == "om_1"
    [(target, blocked)] = http.patches
    assert target == "om_1" and not decision_buttons(blocked)
    current = ready
    assert notifier.notify_if_needed(current, now=NOW + timedelta(seconds=1)) is None
    assert len(http.messages) == 1 and len(http.patches) == 2
    target, restored = http.patches[-1]
    assert target == "om_1" and len(decision_buttons(restored)) == 4
    current = ready | {
        "items": [
            item | {
                "issued_at": (NOW + timedelta(seconds=2)).isoformat(),
                "expires_at": (NOW.replace(day=25) + timedelta(seconds=2)).isoformat(),
                "approve_token": "fresh approve", "deny_token": "fresh deny",
            }
            for item in ready["items"]
        ],
    }
    assert notifier.notify_if_needed(current, now=NOW + timedelta(seconds=2)) is None
    assert len(http.messages) == 1 and len(http.patches) == 2


@pytest.mark.parametrize("legacy_digest", ["missing-column", "digest-only"])
def test_migrates_digest_on_existing_parts_without_changing_legacy_table(
    tmp_path, legacy_digest,
):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    ready = inspection("actionable")
    assert notifier.notify_if_needed(ready, now=NOW) == "om_1"
    with sqlite3.connect(notifier.store.path) as db:
        legacy = db.execute("PRAGMA table_info(feishu_notifications)").fetchall()
        if legacy_digest == "missing-column":
            db.execute(
                "ALTER TABLE feishu_interactive_cards DROP COLUMN rendered_state"
            )
        else:
            db.execute(
                "UPDATE feishu_interactive_cards "
                "SET rendered_state=substr(rendered_state, 1, 64)"
            )

    assert notifier.notify_if_needed(ready, now=NOW) is None
    assert notifier.notify_if_needed(ready, now=NOW) is None
    assert len(http.messages) == len(http.patches) == 1
    assert len(decision_buttons(http.patches[0][1])) == 2
    with sqlite3.connect(notifier.store.path) as db:
        current = db.execute("PRAGMA table_info(feishu_notifications)").fetchall()
        assert current == legacy
        assert [row[1] for row in legacy] == [
            "report_date", "revision", "plan_id", "window_stage", "status",
            "pending_count", "items_summary", "target_url", "feishu_message_id",
            "created_at", "sent_at",
        ]
        [(rendered_state,)] = db.execute(
            "SELECT rendered_state FROM feishu_interactive_cards"
        )
        digest, _, expires = rendered_state.partition("@")
        assert len(digest) == 64 and expires == ready["items"][0]["expires_at"]


def test_card_sync_shows_exit_trigger_and_committed_receipt(tmp_path):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    opening = inspection("actionable")
    assert not notifier.sync_latest_card(opening, now=NOW)
    assert not notifier.store.path.exists()
    closing = opening["items"][0] | {
        "is_exit": True,
        "code": "CC.ETHUSDT",
        "name": "Ether",
        "direction_label": "1/3 止盈（平多）",
        "exit_trigger": "开香槟",
        "item_id": "fixture-exit",
        "position_quantity": "0.0066",
    }
    original = opening | {"items": [*opening["items"], closing]}
    assert notifier.notify_if_needed(original, now=NOW) == "om_1"
    card = json.loads(http.messages[-1]["content"])
    assert [button["value"]["item_id"] for button in decision_buttons(card)] == [
        "fixture-item",
        "fixture-item",
        "fixture-exit",
        "fixture-exit",
    ]
    updated = original | {
        "items": [
            opening["items"][0],
            closing
            | {
                "state": "filled",
                "state_text": "全部成交",
                "order_id": "fixture-order",
                "filled": "0.0022",
                "avg_fill_price": "2800",
            },
        ]
    }
    assert notifier.sync_latest_card(updated, now=NOW)
    [(message_id, card)] = http.patches
    assert message_id == "om_1"
    text = "\n".join(
        row["content"] for row in card["elements"] if row["tag"] == "markdown"
    )
    for value in (
        "平仓 / 止盈计划",
        "在仓 0.0066",
        "触发：开香槟",
        "全部成交",
        "fixture-order",
        "成交均价 2800",
    ):
        assert value in text
    assert {button["value"]["item_id"] for button in decision_buttons(card)} == {
        "fixture-item"
    }


@pytest.mark.parametrize(
    ("state", "receipt"),
    [
        ("filled", "全部成交"),
        ("queued_preopen", "已入盘前队列"),
        ("active", "已提交"),
        ("denied", "已拒绝"),
        ("blocked", "暂不可下单"),
    ],
)
def test_card_sync_keeps_existing_item_without_empty_wave_note(
    tmp_path, state, receipt
):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    original = inspection("actionable")
    assert notifier.notify_if_needed(original, now=NOW) == "om_1"
    [item] = original["items"]
    updated = original | {"items": [item | {"state": state, "state_text": receipt}]}
    assert notifier.sync_latest_card(updated, now=NOW)

    [(message_id, card)] = http.patches
    assert message_id == "om_1" and not decision_buttons(card)
    body = json.dumps(card["elements"], ensure_ascii=False)
    assert receipt in body and "无触发开仓或平仓/止盈信号" not in body


def test_superseded_card_links_to_current_report_without_new_items(tmp_path):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    original = inspection("actionable")
    assert notifier.notify_if_needed(original, now=NOW) == "om_1"

    [item] = original["items"]
    latest = original | {
        "revision": "v05",
        "ready_classes": ["新版大类"],
        "items": [item | {"code": "CC.NEWUSDT", "name": "新版标的"}],
    }
    assert notifier.notify_if_needed(latest, now=NOW) == "om_2"
    assert "CC.NEWUSDT" in http.messages[-1]["content"]
    [(message_id, card)] = http.patches
    assert message_id == "om_1" and not decision_buttons(card)
    message, divider, link = card["elements"]
    assert message == {
        "tag": "markdown",
        "content": (
            f"本卡片（{DAY} v02）已由新版 v05 更新替代，"
            "旧审批按钮已收起，请以最新卡片或互动日报为准。"
        ),
    }
    assert divider == {"tag": "hr"}
    [button] = link["actions"]
    assert button["text"]["content"] == "查看完整互动日报 HTML"
    assert urlsplit(button["url"]).path == f"/reports/{DAY}"


def test_card_post_reconciles_web_decision_committed_before_send_returns(tmp_path):
    from test_paper_approval import approval_case, request_for

    service, _, _ = approval_case(tmp_path)
    pending = service.inspect_report(DAY)
    [item] = pending["items"]

    class DecisionDuringPost(CardHTTP):
        def post(self, url, body, headers, timeout):
            response = super().post(url, body, headers, timeout)
            if body.get("msg_type") == "interactive":
                service.decide(**request_for(item, pending, "deny"))
                assert not notifier.sync_latest_card(
                    service.inspect_report(DAY), now=NOW
                )
            return response

    http = DecisionDuringPost()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    notifier.inspect_report = service.inspect_report
    assert notifier.notify_if_needed(pending, now=NOW) == "om_1"
    [(message_id, card)] = http.patches
    assert message_id == "om_1" and not decision_buttons(card)
    assert "已拒绝" in json.dumps(card, ensure_ascii=False)

    assert notifier.sync_latest_card(pending, now=NOW)
    assert not decision_buttons(http.patches[-1][1])


def test_large_plan_keeps_matching_items_on_their_original_part(tmp_path):
    from trend_v3.paper_entry import encode

    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    pending = inspection("actionable")
    [template] = pending["items"]
    pending["items"] = [
        template
        | {
            "item_id": f"item-{index}",
            "code": f"US.TEST{index}",
            "approve_token": "A" * 640,
            "deny_token": "D" * 640,
        }
        for index in range(20)
    ]
    assert notifier.notify_if_needed(pending, now=NOW) == "om_1"
    assert len(http.messages) > 1
    expected = {}
    for index, message in enumerate(http.messages, 1):
        assert len(message["content"].encode()) <= 24_000
        assert len(encode(message).encode()) <= 30_000
        card = json.loads(message["content"])
        title = card["header"]["title"]["content"]
        assert f"（{index}/{len(http.messages)}）" in title
        expected[f"om_{index}"] = {
            button["value"]["item_id"] for button in decision_buttons(card)
        }
    assert sum(map(len, expected.values())) == 20
    assert len({message["uuid"] for message in http.messages}) == len(expected)

    first, *rest = pending["items"]
    updated = pending | {"items": [first | {"state": "denied"}, *rest]}
    assert notifier.sync_latest_card(updated, message_id="om_1", now=NOW)
    for message_id, card in http.patches:
        assert {b["value"]["item_id"] for b in decision_buttons(card)} == (
            expected[message_id] - {first["item_id"]}
        )
    assert notifier.sync_latest_card(updated, now=NOW)
    assert [key for key, _ in http.patches] == ["om_1"]
    http.patches.clear()
    assert notifier.notify_if_needed(
        updated | {"revision": "v03", "items": [rest[-1]]}, now=NOW,
    ) is None
    assert len(http.messages) == len(expected)
    assert {key for key, _ in http.patches} == set(expected)
    [retained_id] = [key for key, ids in expected.items() if rest[-1]["item_id"] in ids]
    assert {
        key: {button["value"]["item_id"] for button in decision_buttons(card)}
        for key, card in http.patches
    } == {key: ids & {rest[-1]["item_id"]} for key, ids in expected.items()}
    assert notifier.store.confirms_action(
        DAY, "v03", updated["plan_id"], retained_id, rest[-1]["item_id"],
    )


@pytest.mark.parametrize("status", ["sent", "unknown"])
def test_legacy_text_stage_upgrades_only_confirmed_delivery(tmp_path, status):
    from uuid import NAMESPACE_URL, uuid5

    from trend_v3.paper_entry import encode

    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    pending = inspection("actionable")
    key = (DAY, pending["revision"], pending["plan_id"], "execution")
    notifier.store.path.parent.mkdir(mode=0o700, parents=True)
    notifier.store.path.touch(mode=0o600)
    with sqlite3.connect(notifier.store.path) as db:
        db.execute("""
            CREATE TABLE feishu_notifications (
                report_date TEXT, revision TEXT, plan_id TEXT, window_stage TEXT,
                status TEXT, pending_count INTEGER, items_summary TEXT,
                target_url TEXT, feishu_message_id TEXT, created_at TEXT, sent_at TEXT,
                PRIMARY KEY (report_date, revision, plan_id, window_stage)
            )
        """)
        db.execute(
            "INSERT INTO feishu_notifications "
            "VALUES (?, ?, ?, ?, ?, 1, '', '', ?, '', '')",
            (*key, status, "om_legacy" if status == "sent" else None),
        )
    assert not notifier.sync_latest_card(pending, now=NOW)
    message_id = notifier.notify_if_needed(pending, now=NOW)
    if status == "unknown":
        assert message_id is None and not http.messages
        return
    assert message_id == "om_1"
    [message] = http.messages
    assert message["msg_type"] == "interactive"
    assert message["uuid"] != str(
        uuid5(
            NAMESPACE_URL,
            encode([*key, "fixture-app", "chat_id", "fixture-chat"]),
        )
    )
    assert notifier.notify_if_needed(pending, now=NOW) is None
    assert not http.patches


def _four_part_inspection():
    pending = inspection("actionable")
    [item] = pending["items"]
    pending["items"] = [
        item | {
            "item_id": "shared" if index in (0, 3) else f"item-{index}",
            "group_name": f"fixture-group-{index}",
            "approve_token": "A" * 6500,
            "deny_token": "D" * 6500,
        }
        for index in range(4)
    ]
    return pending


def test_multipart_poll_sends_only_parts_never_attempted(tmp_path):
    from trend_v3.interactive_notify import NotificationError

    class LoseSecondReceipt(CardHTTP):
        def post(self, url, body, headers, timeout):
            response = super().post(url, body, headers, timeout)
            if not url.endswith("/internal") and len(self.messages) == 2:
                raise OSError("fixture lost second receipt")
            return response

    http = LoseSecondReceipt()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    pending = _four_part_inspection()
    with pytest.raises(NotificationError):
        notifier.notify_if_needed(pending, now=NOW)
    assert len(http.messages) == 2

    restarted = make_notifier(tmp_path, http, request_json=http.request)
    restarted.notify_if_needed(pending, now=NOW)
    titles = [
        json.loads(message["content"])["header"]["title"]["content"]
        for message in http.messages
    ]
    assert len(titles) == 4
    assert all(f"（{index}/4）" in title for index, title in enumerate(titles, 1))
    assert len({message["uuid"] for message in http.messages}) == 4
    assert restarted.notify_if_needed(pending, now=NOW) is None
    with sqlite3.connect(restarted.store.path) as db:
        assert db.execute(
            "SELECT status, feishu_message_id FROM feishu_interactive_cards "
            "ORDER BY part_index"
        ).fetchall() == [("sent", "om_1"), ("unknown", None),
                         ("sent", "om_3"), ("sent", "om_4")]
        assert db.execute(
            "SELECT status, feishu_message_id FROM feishu_notifications"
        ).fetchall() == [("unknown", None)]


def test_callback_card_sync_patches_all_confirmed_parts_with_shared_item(tmp_path):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    pending = _four_part_inspection()
    assert notifier.notify_if_needed(pending, now=NOW) == "om_1"
    assert len(http.messages) == 4
    assert not notifier.sync_latest_card(pending, message_id="om_wrong", now=NOW)
    assert not notifier.sync_latest_card(
        pending | {"plan_id": "other-plan"}, message_id="om_1", now=NOW
    )
    assert not http.patches
    decided = pending | {"items": [
        item | {"state": "denied"} if item["item_id"] == "shared" else item
        for item in pending["items"]
    ]}
    assert notifier.sync_latest_card(decided, message_id="om_1", now=NOW)
    assert {message_id for message_id, _ in http.patches} == {"om_1", "om_4"}
    assert all(
        button["value"]["item_id"] != "shared"
        for _, card in http.patches
        for button in decision_buttons(card)
    )


def test_legacy_release_can_reserve_another_stage_after_interactive_send(tmp_path):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    assert notifier.notify_if_needed(inspection("actionable"), now=NOW) == "om_1"
    with sqlite3.connect(notifier.store.path) as db:
        db.execute(
            "INSERT INTO feishu_notifications VALUES "
            "(?, ?, ?, ?, 'unknown', ?, ?, ?, NULL, ?, NULL)",
            (DAY, "v03", "legacy-plan", "execution", 1, "[]", "", NOW.isoformat()),
        )
        assert db.execute(
            "SELECT status, feishu_message_id FROM feishu_notifications "
            "ORDER BY revision"
        ).fetchall() == [("sent", "om_1"), ("unknown", None)]


def test_https_transport_classifies_truncated_protocol_response(monkeypatch):
    from http.client import IncompleteRead
    from types import SimpleNamespace

    from trend_v3 import interactive_notify

    class TruncatedResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self, limit):
            raise IncompleteRead(b"fixture partial JSON")

    monkeypatch.setattr(
        interactive_notify, "build_opener",
        lambda *args: SimpleNamespace(open=lambda *args, **kwargs: TruncatedResponse()),
    )
    with pytest.raises(interactive_notify.NotificationError):
        interactive_notify.request_json_https("https://example.invalid/", {}, {}, 10)


def test_expanded_preview_schema_migrates_confirmed_and_uncertain_parts(tmp_path):
    from trend_v3.interactive_notify import _item_key

    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    pending = _four_part_inspection()
    key = (DAY, pending["revision"], pending["plan_id"], "execution")
    notifier.store.path.parent.mkdir(mode=0o700, parents=True)
    notifier.store.path.touch(mode=0o600)
    with sqlite3.connect(notifier.store.path) as db:
        db.execute("""
            CREATE TABLE feishu_notifications (
                report_date TEXT, revision TEXT, plan_id TEXT, window_stage TEXT,
                status TEXT, pending_count INTEGER, items_summary TEXT,
                target_url TEXT, feishu_message_id TEXT, created_at TEXT, sent_at TEXT,
                ready_classes_json TEXT, superseded_by TEXT,
                feishu_message_ids_json TEXT, part_items_json TEXT, msg_type TEXT,
                PRIMARY KEY (report_date, revision, plan_id, window_stage)
            )
        """)
        db.execute(
            "INSERT INTO feishu_notifications "
            "VALUES (?, ?, ?, ?, 'unknown', 4, '[]', '', 'om_preview', ?, NULL, "
            "'[]', NULL, ?, ?, 'interactive')",
            (*key, NOW.isoformat(), json.dumps(["om_preview"]),
             json.dumps([[_item_key(item)] for item in pending["items"]])),
        )

    assert notifier.sync_latest_card(pending, message_id="om_preview", now=NOW)
    assert [target for target, _ in http.patches] == ["om_preview"]
    assert notifier.notify_if_needed(pending, now=NOW) == "om_1"
    assert len(http.messages) == 2
    with sqlite3.connect(notifier.store.path) as db:
        columns = db.execute("PRAGMA table_info(feishu_notifications)").fetchall()
        assert len(columns) == 11
        assert db.execute(
            "SELECT status, feishu_message_id FROM feishu_interactive_cards "
            "ORDER BY part_index"
        ).fetchall() == [("sent", "om_preview"), ("unknown", None),
                         ("sent", "om_1"), ("sent", "om_2")]


@pytest.mark.parametrize("patch_unavailable", [False, True])
def test_replacement_retires_prior_card_despite_unknown_final_part(
    tmp_path, patch_unavailable
):
    from trend_v3.interactive_notify import NotificationError

    class InterruptedReplacement(CardHTTP):
        fail_patch = patch_unavailable

        def post(self, url, body, headers, timeout):
            response = super().post(url, body, headers, timeout)
            if not url.endswith("/internal") and len(self.messages) == 3:
                raise OSError("fixture lost final receipt")
            return response

        def request(self, url, body, headers, timeout, *, method="POST"):
            if method == "PATCH" and self.fail_patch:
                raise OSError("fixture retirement temporarily unavailable")
            return super().request(url, body, headers, timeout, method=method)

    http = InterruptedReplacement()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    prior = inspection("actionable") | {"revision": "v01"}
    assert notifier.notify_if_needed(prior, now=NOW) == "om_1"
    replacement = _four_part_inspection()
    replacement["items"] = replacement["items"][:2]
    with pytest.raises(NotificationError):
        notifier.notify_if_needed(replacement, now=NOW)
    assert len(http.messages) == 3
    if patch_unavailable:
        assert not http.patches
    else:
        assert [message for message, _ in http.patches] == ["om_1"]
    http.fail_patch = False
    restarted = make_notifier(tmp_path, http, request_json=http.request)
    assert restarted.notify_if_needed(replacement, now=NOW) is None
    [(target, card)] = http.patches
    assert target == "om_1" and not decision_buttons(card)
    assert len(http.messages) == 3
    assert restarted.notify_if_needed(replacement, now=NOW) is None
    assert len(http.patches) == 1


@pytest.mark.parametrize("refresh", ["denied", "failed", "unavailable", "new-edition"])
def test_maintenance_cannot_restore_buttons_after_synchronized_denial(
    tmp_path, refresh,
):
    ready = inspection("actionable")
    denied = inspection("denied")
    current = ready
    http = CardHTTP()

    def inspect_latest(date, *, now):
        if current is None:
            raise RuntimeError("fixture inspection failed")
        return current

    notifier = make_notifier(
        tmp_path, http, request_json=http.request, inspect_report=inspect_latest,
    )
    assert notifier.notify_if_needed(current, now=NOW) == "om_1"
    stale_poll = current
    current = denied
    assert notifier.sync_latest_card(current, message_id="om_1", now=NOW)
    assert len(http.patches) == 1 and not decision_buttons(http.patches[-1][1])

    current = {
        "denied": denied,
        "failed": None,
        "unavailable": ready | {"unavailable_reason": "fixture unavailable"},
        "new-edition": ready | {"revision": "v03"},
    }[refresh]
    assert notifier.notify_if_needed(stale_poll, now=NOW) is None
    assert len(http.messages) == 1
    if refresh == "new-edition":
        assert len(http.patches) == 2
        assert http.patches[-1][0] == "om_1"
        assert "v03" in http.patches[-1][1]["header"]["title"]["content"]
        assert len(decision_buttons(http.patches[-1][1])) == 2
    else:
        assert len(http.patches) == 1
        assert not decision_buttons(http.patches[-1][1])


@pytest.mark.parametrize("suppression", ["wave_ready", "display_synced"])
def test_suppressed_multipart_poll_still_patches_confirmed_part(tmp_path, suppression):
    from trend_v3.interactive_notify import NotificationError

    class LoseSecondReceipt(CardHTTP):
        def post(self, url, body, headers, timeout):
            response = super().post(url, body, headers, timeout)
            if not url.endswith("/internal") and len(self.messages) == 2:
                raise OSError("fixture lost second receipt")
            return response

    http = LoseSecondReceipt()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    ready = _four_part_inspection()
    with pytest.raises(NotificationError):
        notifier.notify_if_needed(ready, now=NOW)
    assert len(decision_buttons(json.loads(http.messages[0]["content"]))) == 2
    suppressed = ready | {
        suppression: False,
        "items": [
            item | {"state": "blocked", "reason_text": "等待行情核验"}
            for item in ready["items"]
        ],
    }
    assert notifier.notify_if_needed(suppressed, now=NOW) is None
    assert len(http.messages) == 2
    [(target, card)] = http.patches
    assert target == "om_1" and not decision_buttons(card)
    with sqlite3.connect(notifier.store.path) as db:
        assert db.execute(
            "SELECT status, feishu_message_id FROM feishu_interactive_cards "
            "ORDER BY part_index"
        ).fetchall() == [
            ("sent", "om_1"), ("unknown", None), ("pending", None), ("pending", None),
        ]


@pytest.mark.parametrize("clock_source", ["bound", "optional-now"])
def test_delayed_feishu_poll_keeps_midnight_expired_buttons_removed(
    tmp_path, clock_source,
):
    from datetime import timedelta

    late = NOW.replace(hour=23, minute=59, second=59)
    closed_at = late + timedelta(seconds=1)
    current_time = late
    ready = inspection("actionable")
    closed = inspection("blocked")

    class Report:
        def clock(self):
            return current_time

        def inspect(self, date, *, now):
            return ready if now < closed_at else closed

    def inspect_optional(date, *, now=None):
        at = current_time if now is None else now
        return ready if at < closed_at else closed

    http = CardHTTP()
    inspect_report = Report().inspect if clock_source == "bound" else inspect_optional
    notifier = make_notifier(
        tmp_path, http, request_json=http.request, inspect_report=inspect_report,
    )
    assert notifier.notify_if_needed(ready, now=late) == "om_1"
    assert len(decision_buttons(json.loads(http.messages[0]["content"]))) == 2

    # The older poll is delayed until the current receipt has updated the card.
    current_time = closed_at
    assert notifier.sync_latest_card(closed, now=closed_at)
    assert len(http.patches) == 1 and not decision_buttons(http.patches[-1][1])
    assert notifier.notify_if_needed(ready, now=late) is None
    assert len(http.messages) == 1 and len(http.patches) == 1
    assert not decision_buttons(http.patches[-1][1])


def test_next_day_maintenance_patches_execution_card_without_posting(tmp_path):
    from datetime import timedelta

    late = NOW.replace(hour=23, minute=59, second=59)
    closed_at = late + timedelta(seconds=1)
    ready = inspection("actionable")
    closed = inspection("blocked")
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    assert notifier.notify_if_needed(ready, now=late) == "om_1"
    assert notifier.notify_if_needed(closed, now=closed_at) is None
    assert len(http.messages) == 1
    [(message_id, updated)] = http.patches
    assert message_id == "om_1" and not decision_buttons(updated)

    new_plan = ready | {"plan_id": "never-posted", "ready_classes": ["Short crypto"]}
    assert notifier.notify_if_needed(new_plan, now=closed_at) is None
    assert len(http.messages) == 1


@pytest.mark.parametrize("revision", ["v02", "v03"])
def test_next_day_maintenance_retires_card_when_plan_was_replaced(tmp_path, revision):
    from datetime import timedelta

    late = NOW.replace(hour=23, minute=59, second=59)
    after_midnight = late + timedelta(seconds=1)
    old = inspection("actionable")
    [item] = old["items"]
    replacement = old | {
        "revision": revision,
        "plan_id": "replacement-plan",
        "items": [item | {"code": "US.ABC", "plan_id": "replacement-plan"}],
    }
    current = old
    http = CardHTTP()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=lambda date, *, now: current,
    )
    assert notifier.notify_if_needed(old, now=late) == "om_1"
    assert len(decision_buttons(json.loads(http.messages[0]["content"]))) == 2

    current = replacement
    assert notifier.notify_if_needed(replacement, now=after_midnight) is None
    assert notifier.notify_if_needed(replacement, now=after_midnight) is None
    assert len(http.messages) == 1
    [(message_id, retired)] = http.patches
    assert message_id == "om_1" and not decision_buttons(retired)
    assert retired["header"]["template"] == "grey"
    assert notifier.store.sent_parts(DAY) == []


def test_confirmed_card_dedupes_unchanged_receipt_updates(tmp_path):
    from datetime import timedelta

    class CountingCardHTTP(CardHTTP):
        token_requests = 0

        def post(self, url, body, headers, timeout):
            if url.endswith("/internal"):
                self.token_requests += 1
            return super().post(url, body, headers, timeout)

    http = CountingCardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    ready = inspection("actionable")
    assert notifier.notify_if_needed(ready, now=NOW) == "om_1"
    [item] = ready["items"]
    filled = ready | {"items": [item | {
        "state": "filled", "order_id": "filled-once", "filled": "0.0022",
        "avg_fill_price": "90001",
    }]}
    assert notifier.sync_latest_card(filled, now=NOW)
    token_count = http.token_requests
    for retry in range(1, 4):
        assert notifier.sync_latest_card(filled, now=NOW + timedelta(seconds=retry))
    assert len(http.messages) == 1
    assert [target for target, _ in http.patches] == ["om_1"]
    assert http.token_requests == token_count
    assert not decision_buttons(http.patches[0][1])


@pytest.mark.parametrize("sync", ["maintenance", "initial", "callback"])
def test_lost_patch_response_reconciles_confirmed_card(tmp_path, sync):
    from trend_v3.interactive_notify import NotificationError

    ready = inspection("actionable") | {"wave_ready": True}
    [item] = ready["items"]
    ready["items"].append(item | {"code": "US.ABC", "item_id": "stock"})
    waiting = ready | {
        "wave_ready": False,
        "items": [item | {"state": "blocked"} for item in ready["items"]],
    }
    current = ready

    class LostPatchReceipt(CardHTTP):
        lose_next_patch = True

        def request(self, url, body, headers, timeout, *, method="POST"):
            nonlocal current
            response = super().request(url, body, headers, timeout, method=method)
            if method == "POST" and "content" in body and sync == "initial":
                current = waiting
            if method == "PATCH" and self.lose_next_patch:
                self.lose_next_patch = False
                raise OSError("fixture response lost after applying the update")
            return response

    http = LostPatchReceipt()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=lambda date, *, now: current,
    )
    assert notifier.notify_if_needed(ready, now=NOW) == "om_1"
    current = waiting
    if sync == "maintenance":
        assert notifier.notify_if_needed(waiting, now=NOW) is None
    elif sync == "callback":
        with pytest.raises(NotificationError):
            notifier.sync_latest_card(waiting, now=NOW)
    assert len(http.patches) == 1 and not decision_buttons(http.patches[0][1])

    current = ready
    if sync == "callback":
        assert notifier.sync_latest_card(ready, now=NOW)
    else:
        assert notifier.notify_if_needed(ready, now=NOW) is None
    assert len(http.messages) == 1
    assert [target for target, _ in http.patches] == ["om_1", "om_1"]
    assert len(decision_buttons(http.patches[-1][1])) == 4
    assert notifier.notify_if_needed(ready, now=NOW) is None
    assert len(http.patches) == 2


@pytest.mark.parametrize("stage", ["execution", "planning_only"])
@pytest.mark.parametrize("crossing", ["token", "post"])
def test_multipart_posts_stop_at_taipei_cutoff(tmp_path, stage, crossing):
    from datetime import timedelta

    from trend_v3.interactive_notify import build_feishu_cards

    midnight = datetime.fromisoformat(f"{DAY}T00:00:00+08:00")
    cutoff = midnight + timedelta(days=stage == "execution")
    start = cutoff - timedelta(seconds=1)
    after_cutoff = cutoff + timedelta(seconds=1)
    now = start
    ready = _four_part_inspection()
    if stage == "planning_only":
        ready["items"] = [
            item | {"state": "night_planning_only", "name": "N" * 13000}
            for item in ready["items"]
        ]
    closed = ready | {
        "items": [item | {"state": "blocked"} for item in ready["items"]],
    }
    assert len(build_feishu_cards(
        ready, report_link="https://report.example.invalid", window_stage=stage,
    )) == 4
    started = []

    class CrossesCutoff(CardHTTP):
        def post(self, url, body, headers, timeout):
            nonlocal now
            result = super().post(url, body, headers, timeout)
            is_card = "content" in body
            if is_card:
                started.append(now)
            if (crossing == "post") == is_card:
                now = after_cutoff
            return result

    http = CrossesCutoff()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request, clock=lambda: now,
        inspect_report=lambda date, *, now: ready if now < cutoff else closed,
    )
    if stage == "planning_only" or crossing == "token":
        assert notifier.notify_if_needed(ready, now=start) is None
        assert not started and not notifier.store.path.exists()
    else:
        assert notifier.notify_if_needed(ready, now=start) == "om_1"
        assert started == [start]
        with sqlite3.connect(notifier.store.path) as db:
            assert db.execute(
                "SELECT status, feishu_message_id, sent_at "
                "FROM feishu_interactive_cards ORDER BY part_index"
            ).fetchall() == [
                ("sent", "om_1", after_cutoff.isoformat()),
                ("pending", None, None),
                ("pending", None, None),
                ("pending", None, None),
            ]
        assert len(decision_buttons(json.loads(http.messages[0]["content"]))) == 2
        [(target, reconciled)] = http.patches
        assert target == "om_1" and not decision_buttons(reconciled)


@pytest.mark.parametrize("reservation", ["begin", "reserve"])
def test_cutoff_after_reservation_leaves_unsent_part_pending(
    tmp_path, monkeypatch, reservation,
):
    from datetime import timedelta

    start = NOW.replace(hour=23, minute=59, second=59)
    now = start
    http = CardHTTP()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request, clock=lambda: now,
    )
    reserve_part = getattr(notifier.store, reservation)

    def reserve_at_cutoff(*args, **kwargs):
        nonlocal now
        reserved = reserve_part(*args, **kwargs)
        if reserved:
            now = start + timedelta(seconds=1)
        return reserved

    monkeypatch.setattr(notifier.store, reservation, reserve_at_cutoff)
    result = notifier.notify_if_needed(_four_part_inspection(), now=start)
    sent_first = reservation == "reserve"
    assert result == ("om_1" if sent_first else None)
    assert len(http.messages) == int(sent_first)
    with sqlite3.connect(notifier.store.path) as db:
        expected = ([("sent", "om_1")] if sent_first else [])
        assert db.execute(
            "SELECT status, feishu_message_id FROM feishu_interactive_cards "
            "ORDER BY part_index"
        ).fetchall() == expected + [("pending", None)] * (4 - int(sent_first))


def test_multipart_delivery_refreshes_unsent_part_after_decision(tmp_path):
    ready = _four_part_inspection()
    current = ready

    class DecisionAfterFirstPart(CardHTTP):
        def post(self, url, body, headers, timeout):
            nonlocal current
            result = super().post(url, body, headers, timeout)
            if "content" in body and len(self.messages) == 1:
                current = ready | {
                    "items": [
                        item | {"state": "denied"}
                        if item["item_id"] == "item-1" else item
                        for item in ready["items"]
                    ],
                }
            return result

    http = DecisionAfterFirstPart()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=lambda date, *, now: current,
    )
    assert notifier.notify_if_needed(ready, now=NOW) == "om_1"
    restarted = make_notifier(tmp_path, http, request_json=http.request)
    assert restarted.notify_if_needed(current, now=NOW) is None
    assert len(http.messages) == 3
    cards = [json.loads(message["content"]) for message in http.messages]
    assert [len(decision_buttons(card)) for card in cards] == [2, 2, 2]
    assert [
        card["header"]["title"]["content"].rsplit("（", 1)[1]
        for card in cards
    ] == ["1/4）", "3/4）", "4/4）"]
    assert not http.patches


@pytest.mark.parametrize("reservation", ["pending", "unknown"])
def test_legacy_planning_reservation_does_not_trigger_or_block_execution(
    tmp_path, reservation,
):
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    evening = datetime.fromisoformat("2026-11-23T20:00:00+08:00")
    ready = inspection("actionable") | {"ready_classes": ["美股"]}
    with notifier.store.transaction() as database:
        database.execute(
            "INSERT INTO feishu_notifications VALUES "
            "(?, ?, ?, 'planning_only', ?, 0, '[]', '', NULL, ?, NULL)",
            (
                DAY, ready["revision"], ready["plan_id"], reservation,
                evening.isoformat(),
            ),
        )

    empty = ready | {"items": []}
    assert notifier.notify_if_needed(empty, now=evening) is None
    assert notifier.notify_if_needed(empty, now=NOW) is None
    assert not http.messages
    assert notifier.notify_if_needed(ready, now=NOW) == "om_1"
    assert notifier.notify_if_needed(ready, now=NOW) is None
    assert len(http.messages) == 1 and not http.patches
    assert len(decision_buttons(json.loads(http.messages[0]["content"]))) == 2
    with sqlite3.connect(notifier.store.path) as db:
        assert db.execute(
            "SELECT window_stage, status FROM feishu_notifications ORDER BY created_at",
        ).fetchall() == [("planning_only", reservation), ("execution", "sent")]


@pytest.mark.parametrize("token_format", ["hex", "signed"])
def test_card_partition_leaves_room_for_restored_approval_buttons(
    tmp_path, token_format,
):
    from datetime import timedelta

    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    ready = inspection("actionable") | {"plan_id": "1" * 64, "wave_ready": True}
    [template] = ready["items"]
    issued = NOW.replace(microsecond=123456)
    expiry = NOW.replace(day=25, microsecond=654321)
    ready["items"] = []
    for index in range(16):
        item = template | {
            "plan_id": ready["plan_id"],
            "item_id": f"{index:024x}",
            "code": f"US.TEST{index}",
            "name": "Fixture instrument " * 24,
            "state_text": "待确认模拟盘计划",
            "approve_token": "a" * 64,
            "deny_token": "b" * 64,
            "issued_at": issued.isoformat(),
            "expires_at": expiry.isoformat(),
        }
        if token_format == "signed":
            for action in ("approve", "deny"):
                item[f"{action}_token"] = notifier.signer.sign_decision(
                    report_date=DAY, revision=ready["revision"],
                    plan_id=ready["plan_id"], item_id=item["item_id"], action=action,
                    issued_at=issued, expires_at=expiry,
                )
        ready["items"].append(item)
    assert notifier.notify_if_needed(ready, now=issued) == "om_1"
    sent = [json.loads(message["content"]) for message in http.messages]
    assert len(sent) > 1
    assert sum(len(decision_buttons(card)) for card in sent) == 32

    blocked = ready | {"items": [
        item | {"state": "blocked", "state_text": "等待行情核验"}
        for item in ready["items"]
    ]}
    assert notifier.notify_if_needed(blocked, now=issued) is None
    assert len(http.patches) == len(sent)
    assert all(not decision_buttons(card) for _, card in http.patches)
    http.patches.clear()

    restored_at = issued + timedelta(microseconds=1)
    assert notifier.notify_if_needed(ready, now=restored_at) is None
    assert len(http.patches) == len(sent)
    restored = [
        button["value"]["item_id"]
        for _, card in http.patches
        for button in decision_buttons(card)
    ]
    expected = [item["item_id"] for item in ready["items"]]
    assert sorted(restored) == sorted(expected * 2)
    assert len(http.messages) == len(sent)


def test_card_partition_accounts_for_escaped_post_envelope(tmp_path):
    from trend_v3.paper_entry import encode

    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    report = inspection("actionable")
    [item] = report["items"]
    report["items"] = [
        item | {
            "item_id": f"item-{index}", "code": f"US.TEST{index}", "name": '"' * 2160,
        }
        for index in range(4)
    ]
    assert notifier.notify_if_needed(report, now=NOW) == "om_1"
    assert len(http.messages) > 1
    assert all(len(encode(message).encode()) <= 30_000 for message in http.messages)
    cards = [json.loads(message["content"]) for message in http.messages]
    assert sum(len(decision_buttons(card)) for card in cards) == 8


@pytest.mark.parametrize("sync", ["maintenance", "callback", "initial"])
@pytest.mark.parametrize("write_error", [sqlite3.OperationalError, OSError])
def test_confirmed_patch_survives_failed_digest_commit(
    tmp_path, monkeypatch, sync, write_error,
):
    from trend_v3.interactive_notify import NotificationError

    ready = inspection("actionable")
    [item] = ready["items"]
    ready["items"].append(item | {"code": "US.ABC", "item_id": "stock"})
    waiting = ready | {
        "wave_ready": False,
        "items": [item | {"state": "blocked"} for item in ready["items"]],
    }
    live = ready
    storage_outage = True

    class WaitingDuringPost(CardHTTP):
        def post(self, url, body, headers, timeout):
            nonlocal live
            response = super().post(url, body, headers, timeout)
            if "content" in body and sync == "initial":
                live = waiting
            return response

    http = WaitingDuringPost()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=lambda date, *, now: live,
    )
    record = notifier.store.record_state

    def fail_after_patch(key, index, message_id, rendered_state, **kwargs):
        if storage_outage and rendered_state is not None and http.patches:
            raise write_error("fixture digest write unavailable")
        return record(key, index, message_id, rendered_state, **kwargs)

    monkeypatch.setattr(notifier.store, "record_state", fail_after_patch)
    assert notifier.notify_if_needed(ready, now=NOW) == "om_1"
    live = waiting
    if sync == "maintenance":
        assert notifier.notify_if_needed(waiting, now=NOW) is None
    elif sync == "callback":
        with pytest.raises(NotificationError):
            notifier.sync_latest_card(waiting, now=NOW)
    assert len(http.patches) == 1 and not decision_buttons(http.patches[0][1])
    with sqlite3.connect(notifier.store.path) as db:
        assert db.execute(
            "SELECT status, rendered_state FROM feishu_interactive_cards",
        ).fetchone() == ("sent", None)

    storage_outage = False
    live = ready
    assert notifier.notify_if_needed(ready, now=NOW) is None
    assert len(http.messages) == 1
    assert [target for target, _ in http.patches] == ["om_1", "om_1"]
    assert len(decision_buttons(http.patches[-1][1])) == 4


@pytest.mark.parametrize("other_actionable", [False, True])
def test_first_post_reflects_decision_committed_during_token_fetch(
    tmp_path, other_actionable,
):
    from test_paper_approval import approval_case, request_for

    service, _, _ = approval_case(tmp_path, eth=other_actionable)
    pending = service.inspect_report(DAY)
    item = next(item for item in pending["items"] if item["code"] == "CC.BTCUSDT")
    assert item["state"] == "actionable"

    class DenyDuringToken(CardHTTP):
        def post(self, url, body, headers, timeout):
            response = super().post(url, body, headers, timeout)
            if url.endswith("/internal"):
                result = service.decide(**request_for(item, pending, "deny"))
                assert result["item"]["state"] == "denied"
            return response

    http = DenyDuringToken()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=service.inspect_report,
    )
    if other_actionable:
        assert notifier.notify_if_needed(pending, now=NOW) == "om_1"
        [message] = http.messages
        card = json.loads(message["content"])
        remaining = next(
            item for item in pending["items"] if item["code"] == "CC.ETHUSDT"
        )
        assert [button["value"]["item_id"] for button in decision_buttons(card)] == [
            remaining["item_id"], remaining["item_id"],
        ]
        assert "已拒绝" not in message["content"]
        assert "CC.BTCUSDT" not in message["content"]
    else:
        assert notifier.notify_if_needed(pending, now=NOW) is None
        assert not http.messages and not notifier.store.path.exists()
    assert not http.patches


@pytest.mark.parametrize(
    "suppression",
    ["notice", "wave", "display", "notice-after-token", "wave-after-token",
     "display-after-token"],
)
def test_suppressed_replacement_does_not_post_matching_items(tmp_path, suppression):
    old = inspection("actionable")
    [item] = old["items"]
    old["items"] = [
        item | {"item_id": f"prior-{index}", "code": f"US.TEST{index}"}
        for index in range(3)
    ]
    replacement = old | {
        "revision": "v02" if "wave" in suppression else "v03",
        "plan_id": "replacement-plan",
        "items": [item | {"plan_id": "replacement-plan"} for item in old["items"]],
    }
    if suppression.startswith("notice"):
        suppressed = replacement | {"items": []}
    elif suppression.startswith("wave"):
        suppressed = replacement | {"wave_ready": False}
    else:
        suppressed = replacement | {"display_synced": False}
    current = old

    class ReplacementDuringToken(CardHTTP):
        token_requests = 0

        def post(self, url, body, headers, timeout):
            nonlocal current
            response = super().post(url, body, headers, timeout)
            if url.endswith("/internal"):
                self.token_requests += 1
                if current is replacement:
                    current = suppressed
            return response

    http = ReplacementDuringToken()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=lambda date, *, now: current,
    )
    assert notifier.notify_if_needed(old, now=NOW) == "om_1"
    assert len(decision_buttons(json.loads(http.messages[0]["content"]))) == 6

    current = replacement if suppression.endswith("after-token") else suppressed
    assert notifier.notify_if_needed(current, now=NOW) is None
    tokens_after_update = http.token_requests
    assert notifier.notify_if_needed(suppressed, now=NOW) is None
    assert http.token_requests == tokens_after_update
    assert len(http.messages) == 1
    assert all(message_id == "om_1" for message_id, _ in http.patches)
    assert len(decision_buttons(http.patches[-1][1])) == (
        6 if suppression.startswith("display") else 0
    )


@pytest.mark.parametrize("sync", ["maintenance", "callback"])
def test_confirmed_card_refreshes_still_actionable_buttons_at_expiry(tmp_path, sync):
    from dataclasses import replace
    from datetime import timedelta

    from test_paper_approval import approval_case

    now = NOW
    service, _, _ = approval_case(tmp_path, clock=lambda: now)
    service.config = replace(service.config, action_ttl_seconds=900)
    initial = service.inspect_report(DAY)
    http = CardHTTP()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=service.inspect_report,
    )
    assert notifier.notify_if_needed(initial, now=NOW) == "om_1"
    old = decision_buttons(json.loads(http.messages[0]["content"]))[0]["value"]

    def reconcile():
        if sync == "callback":
            assert notifier.sync_latest_card(initial, now=now)
        else:
            assert notifier.notify_if_needed(initial, now=now) is None

    now = NOW + timedelta(seconds=899)
    reconcile()
    assert not http.patches

    now = NOW + timedelta(seconds=900)
    reconcile()
    [(target, renewed)] = http.patches
    assert target == "om_1" and len(decision_buttons(renewed)) == 2
    fresh = decision_buttons(renewed)[0]["value"]
    for button, valid in ((old, False), (fresh, True)):
        verified = service.signer.verify_decision(
            button["signature"], report_date=DAY, revision=button["revision"],
            plan_id=button["plan_id"], item_id=button["item_id"],
            action=button["action"], now=now,
        )
        assert (verified is not None) is valid
    assert datetime.fromisoformat(fresh["expires_at"]) == now + timedelta(seconds=900)
    now += timedelta(seconds=1)
    reconcile()
    assert len(http.messages) == len(http.patches) == 1


@pytest.mark.parametrize("patch_confirmed", [True, False])
def test_class_patch_confirmation_does_not_enable_no_signal_notice(
    tmp_path, patch_confirmed,
):
    class ClassPatch(CardHTTP):
        def request(self, url, body, headers, timeout, *, method="POST"):
            response = super().request(url, body, headers, timeout, method=method)
            if method == "PATCH" and not patch_confirmed and len(self.patches) == 1:
                raise OSError("fixture class PATCH has no receipt")
            return response

    http = ClassPatch()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    initial = inspection("actionable") | {"ready_classes": ["A股"]}
    updated = initial | {"ready_classes": ["A股", "中国国债期货"]}
    assert notifier.notify_if_needed(initial, now=NOW) == "om_1"
    assert notifier.notify_if_needed(updated, now=NOW) is None
    [(target, card)] = http.patches
    assert target == "om_1" and "中国国债期货" in json.dumps(card, ensure_ascii=False)

    next_edition = updated | {
        "revision": "v03", "plan_id": "new-edition-plan", "items": [],
    }
    assert notifier.notify_if_needed(next_edition, now=NOW) is None
    assert len(http.messages) == 1
    target, retired = http.patches[-1]
    assert target == "om_1" and not decision_buttons(retired)
    assert retired["header"]["template"] == "grey"
    with sqlite3.connect(notifier.store.path) as db:
        [(classes,)] = db.execute(
            "SELECT ready_classes_json FROM feishu_interactive_cards WHERE revision=?",
            ("v02",),
        ).fetchall()
    expected = ["A股", "中国国债期货"] if patch_confirmed else ["A股"]
    assert json.loads(classes) == expected


def test_partition_leaves_room_for_waiting_class_header(tmp_path):
    from trend_v3.paper_entry import encode

    now = NOW.replace(microsecond=123456)
    expiry = now.replace(day=25)
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    ready = inspection("actionable") | {
        "plan_id": "1" * 64,
        "ready_classes": [
            "A股", "港股", "美股", "加密货币", "大宗商品", "中国国债期货",
        ],
    }
    [template] = ready["items"]
    ready["items"] = []
    for index in range(4):
        item = template | {
            "plan_id": ready["plan_id"], "item_id": f"{index:024x}",
            "name": "N" * 3778, "state_text": "待确认模拟盘计划",
            "issued_at": now.isoformat(), "expires_at": expiry.isoformat(),
        }
        for action in ("approve", "deny"):
            item[f"{action}_token"] = notifier.signer.sign_decision(
                report_date=DAY, revision=ready["revision"], plan_id=ready["plan_id"],
                item_id=item["item_id"], action=action, issued_at=now,
                expires_at=expiry,
            )
        ready["items"].append(item)
    waiting = ready | {
        "ready_classes": [name for name in ready["ready_classes"] if name != "港股"],
        "waiting_classes": ["港股"],
    }
    assert notifier.notify_if_needed(ready, now=now) == "om_1"
    initial_messages = len(http.messages)
    assert notifier.notify_if_needed(waiting, now=now) is None
    assert len(http.patches) == initial_messages
    assert len(http.messages) == initial_messages and initial_messages > 1
    assert sum(len(decision_buttons(card)) for _, card in http.patches) == 8
    assert all(
        "**待更新大类**：港股" in encode(card) and len(encode(card).encode()) <= 24_000
        for _, card in http.patches
    )


@pytest.mark.parametrize("delivery", ["lost-receipt", "confirmed"])
def test_multipart_reservation_preserves_refreshed_and_previously_seen_classes(
    tmp_path, delivery,
):
    from trend_v3.interactive_notify import NotificationError

    initial = _four_part_inspection() | {"ready_classes": ["美股"]}
    refreshed = initial | {
        "ready_classes": ["美股", "港股"] if delivery == "lost-receipt" else ["港股"],
    }
    current = initial
    inspections_after_first = 0

    class PartDelivery(CardHTTP):
        def post(self, url, body, headers, timeout):
            response = super().post(url, body, headers, timeout)
            if (
                "content" in body and len(self.messages) == 2
                and delivery == "lost-receipt"
            ):
                raise OSError("fixture second POST was received but lost its response")
            return response

    http = PartDelivery()

    def inspect_latest(date, *, now):
        nonlocal current, inspections_after_first
        if len(http.messages) == 1:
            inspections_after_first += 1
            # The first confirmation sees the original classes.
            if inspections_after_first == 2:
                current = refreshed
        return current

    notifier = make_notifier(
        tmp_path, http, request_json=http.request, inspect_report=inspect_latest,
    )
    if delivery == "lost-receipt":
        with pytest.raises(NotificationError):
            notifier.notify_if_needed(initial, now=NOW)
        assert len(http.messages) == 2
    else:
        assert notifier.notify_if_needed(initial, now=NOW) == "om_1"
        assert len(http.messages) == 4

    assert "港股" not in http.messages[0]["content"]
    assert "港股" in http.messages[1]["content"]
    if delivery == "lost-receipt":
        current = initial | {
            "revision": "v03", "plan_id": "no-signal-revision", "items": [],
            "ready_classes": ["美股", "港股"],
        }
        assert notifier.notify_if_needed(current, now=NOW) is None
        assert notifier.notify_if_needed(current, now=NOW) is None
        assert len(http.messages) == 2
    with sqlite3.connect(notifier.store.path) as db:
        status, classes = db.execute(
            "SELECT status, ready_classes_json FROM feishu_interactive_cards "
            "WHERE revision=? AND part_index=?", ("v02", 1),
        ).fetchone()
    assert status == ("unknown" if delivery == "lost-receipt" else "sent")
    assert set(json.loads(classes)) == {"美股", "港股"}


def test_legacy_evening_partition_leaves_room_for_waiting_class_header(tmp_path):
    from datetime import timedelta

    from trend_v3.interactive_notify import _item_key, build_feishu_cards
    from trend_v3.paper_entry import encode

    now = datetime.fromisoformat(f"{DAY}T20:00:00+08:00") - timedelta(days=1)
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    ready = inspection("night_planning_only") | {
        "ready_classes": [
            "A股", "港股", "美股", "加密货币", "大宗商品", "中国国债期货",
        ],
    }
    [template] = ready["items"]
    ready["items"] = [
        template | {
            "item_id": f"fixture-{index}",
            "code": f"US.TEST{index}",
            "name": "N" * 5634,
        }
        for index in range(4)
    ]
    assert notifier.notify_if_needed(ready, now=now) is None
    assert not http.messages
    cards = build_feishu_cards(
        ready, report_link="https://report.example.invalid",
        window_stage="planning_only",
    )
    assert len(cards) > 1
    assert all(not decision_buttons(card) for card in cards)
    with notifier.store.transaction() as db:
        for index, card in enumerate(cards):
            keys = [
                _item_key(item) for item in ready["items"]
                if item["code"] in encode(card)
            ]
            db.execute(
                "INSERT INTO feishu_interactive_cards VALUES "
                "(?, ?, ?, 'planning_only', ?, ?, 'sent', ?, ?, ?, NULL, ?, ?, NULL)",
                (DAY, ready["revision"], ready["plan_id"], index, len(cards),
                 f"om_{index + 1}", encode(keys), encode(ready["ready_classes"]),
                 now.isoformat(), now.isoformat()),
            )

    waiting = ready | {
        "ready_classes": [name for name in ready["ready_classes"] if name != "港股"],
        "waiting_classes": ["港股"],
    }
    assert notifier.sync_latest_card(waiting, now=now)
    assert len(http.patches) == len(cards) and not http.messages
    assert {target for target, _ in http.patches} == {
        f"om_{index}" for index in range(1, len(cards) + 1)
    }
    assert all(
        "**待更新大类**：港股" in encode(card) and len(encode(card).encode()) <= 24_000
        and not decision_buttons(card)
        for _, card in http.patches
    )


@pytest.mark.parametrize("failure", [None, "before-patch", "lost-response"])
def test_revision_patches_original_before_rebinding_and_posts_only_new_items(
    tmp_path, failure
):
    class RevisionHTTP(CardHTTP):
        outage = failure

        def request(self, url, body, headers, timeout, *, method="POST"):
            if method == "PATCH":
                assert notifier.store.confirms_action(
                    DAY, "v02", "fixture-plan", "om_1", "fixture-item"
                )
                assert not notifier.store.confirms_action(
                    DAY, "v03", "v03-plan", "om_1", "changed-item"
                )
                if self.outage == "before-patch":
                    raise OSError("fixture PATCH did not land")
            reply = super().request(url, body, headers, timeout, method=method)
            if method == "PATCH" and self.outage == "lost-response":
                raise OSError("fixture PATCH landed but response was lost")
            return reply

        def post(self, url, body, headers, timeout):
            if self.messages and not url.endswith("/internal"):
                assert notifier.store.confirms_action(
                    DAY, "v03", "v03-plan", "om_1", "changed-item"
                ) is (self.outage is None)
            return super().post(url, body, headers, timeout)

    original = inspection("actionable")
    [old] = original["items"]
    old["card_match_key"] = ["CC.BTCUSDT", "long", DAY]
    revised = old | {
        "item_id": "changed-item",
        "plan_id": "v03-plan",
        "quantity": "0.0033",
        "approve_token": "v03-signature",
    }
    fresh = revised | {
        "item_id": "new-item",
        "code": "CC.NEWUSDT",
        "card_match_key": ["CC.NEWUSDT", "long", DAY],
    }
    latest = original | {
        "revision": "v03",
        "plan_id": "v03-plan",
        "items": [revised, fresh],
    }
    http = RevisionHTTP()

    def make():
        notifier = make_notifier(tmp_path, http, request_json=http.request)
        notifier.card_plan_items = lambda *_args, **_kwargs: original["items"]
        return notifier

    notifier = make()
    assert notifier.notify_if_needed(original, now=NOW) == "om_1"
    assert notifier.notify_if_needed(latest, now=NOW) == "om_2"
    if failure:
        assert len(http.messages) == 2
        assert notifier.store.confirms_action(
            DAY, "v02", "fixture-plan", "om_1", "fixture-item"
        )
        assert not notifier.store.confirms_action(
            DAY, "v03", "v03-plan", "om_1", "changed-item"
        )
        notifier = make()
        http.outage = None
        assert notifier.notify_if_needed(latest, now=NOW) is None
    message_id, card = http.patches[-1]
    assert message_id == "om_1" and "v03" in card["header"]["title"]["content"]
    assert "0.0033" in json.dumps(card)
    [approve, deny] = decision_buttons(card)
    assert approve["value"]["signature"] == "v03-signature"
    assert {row["value"]["item_id"] for row in (approve, deny)} == {"changed-item"}
    assert not notifier.store.confirms_action(
        DAY, "v02", "fixture-plan", "om_1", "fixture-item"
    )
    assert notifier.store.confirms_action(
        DAY, "v03", "v03-plan", "om_1", "changed-item"
    )
    new_card = json.loads(http.messages[-1]["content"])
    assert {button["value"]["item_id"] for button in decision_buttons(new_card)} == {
        "new-item",
    }
    assert notifier.notify_if_needed(latest, now=NOW) is None
    assert len(http.messages) == 2


def test_failed_revision_patch_retries_only_original_while_other_cards_continue(
    tmp_path,
):
    class PartialOutage(CardHTTP):
        fail_first = True
        first_attempts = 0

        def request(self, url, body, headers, timeout, *, method="POST"):
            if method == "PATCH" and url.endswith("/om_1"):
                self.first_attempts += 1
                if self.fail_first:
                    raise OSError("fixture first card cannot be updated")
            return super().request(url, body, headers, timeout, method=method)

    original = inspection("actionable")
    [template] = original["items"]
    a, b, c = [
        template | {
            "item_id": label, "code": f"CC.{label}USDT",
            "card_match_key": [label, "long", DAY],
        }
        for label in "ABC"
    ]
    original = original | {"items": [a, b]}
    latest = original | {
        "revision": "v03", "plan_id": "v03-plan",
        "items": [
            row | {"item_id": f"new-{row['item_id']}", "plan_id": "v03-plan"}
            for row in (a, b, c)
        ],
    }
    http = PartialOutage()
    current = original | {"items": [a]}

    def make():
        notifier = make_notifier(
            tmp_path, http, request_json=http.request,
            inspect_report=lambda _date, *, now: current,
        )
        notifier.card_plan_items = lambda *_args, **_kwargs: original["items"]
        return notifier

    notifier = make()
    assert notifier.notify_if_needed(current, now=NOW) == "om_1"
    current = original
    assert notifier.notify_if_needed(current, now=NOW) == "om_2"
    current = latest
    assert notifier.notify_if_needed(latest, now=NOW) == "om_3"
    assert len(http.messages) == 3
    [patched] = http.patches
    assert patched[0] == "om_2" and "v03" in patched[1]["header"]["title"]["content"]
    assert notifier.store.confirms_action(DAY, "v02", "fixture-plan", "om_1", "A")
    assert not notifier.store.confirms_action(DAY, "v03", "v03-plan", "om_1", "new-A")
    latest = latest | {"items": [
        item | {"quantity": "0.0044"} if item["item_id"] == "new-B" else item
        for item in latest["items"]
    ]}
    current = latest
    assert notifier.notify_if_needed(current, now=NOW) is None
    assert len(http.messages) == 3 and http.first_attempts == 2
    assert [target for target, _ in http.patches] == ["om_2", "om_2"]
    assert "0.0044" in json.dumps(http.patches[-1][1])

    restarted = make()
    http.fail_first = False
    assert restarted.notify_if_needed(latest, now=NOW) is None
    assert restarted.notify_if_needed(latest, now=NOW) is None
    assert len(http.messages) == 3 and http.first_attempts == 3
    assert [target for target, _ in http.patches] == ["om_2", "om_2", "om_1"]
    cards = {
        f"om_{index}": json.loads(message["content"])
        for index, message in enumerate(http.messages, 1)
    }
    cards.update(http.patches)
    expected = {"om_1": {"new-A"}, "om_2": {"new-B"}, "om_3": {"new-C"}}
    assert {
        message: {button["value"]["item_id"] for button in decision_buttons(card)}
        for message, card in cards.items()
    } == expected
    for message, [item_id] in expected.items():
        assert restarted.store.confirms_action(DAY, "v03", "v03-plan", message, item_id)
    assert not restarted.store.confirms_action(DAY, "v02", "fixture-plan", "om_1", "A")


def test_revision_preserves_other_items_when_only_some_leave_the_card(tmp_path):
    original = inspection("actionable")
    [template] = original["items"]
    labels = ("REMAIN", "GONE", "DENIED", "SUBMITTED")
    original["items"] = [
        template | {"item_id": label, "code": f"CC.{label}USDT"} for label in labels
    ]
    remaining, gone, denied, submitted = original["items"]
    historical = [
        remaining,
        gone,
        denied | {"state": "denied", "state_text": "已拒绝 · 本期不再报单"},
        submitted
        | {"state": "active", "state_text": "已提交", "attempt_token": "fixture"},
    ]
    latest = original | {
        "revision": "v03",
        "plan_id": "v03-plan",
        "items": [
            remaining | {"plan_id": "v03-plan"},
        ],
    }
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    notifier.card_plan_items = lambda *_args, **_kwargs: historical
    assert notifier.notify_if_needed(original, now=NOW) == "om_1"
    assert notifier.notify_if_needed(latest, now=NOW) is None
    [(message_id, card)] = http.patches
    assert message_id == "om_1"
    assert {button["value"]["item_id"] for button in decision_buttons(card)} == {
        "REMAIN"
    }
    for code, status in (
        ("GONE", "新版已无此项"),
        ("DENIED", "已拒绝"),
        ("SUBMITTED", "已提交"),
    ):
        [line] = [
            row["content"]
            for row in card["elements"]
            if f"CC.{code}USDT" in row.get("content", "")
        ]
        assert status in line
    assert not notifier.store.confirms_action(DAY, "v03", "v03-plan", "om_1", "GONE")

    restarted = make_notifier(tmp_path, http, request_json=http.request)
    restarted.card_plan_items = notifier.card_plan_items
    assert restarted.sync_latest_card(latest, now=NOW)
    assert len(http.messages) == len(http.patches) == 1


def test_old_click_already_queued_cannot_execute_after_card_rebind(
    tmp_path, monkeypatch
):
    from dataclasses import replace
    from datetime import timedelta
    from shutil import copytree
    from threading import Event
    from types import SimpleNamespace

    from test_feishu_ws import ack_toast, action_frame
    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_exec import binance_writes
    from test_paper_crypto_exit import publish_fixture
    from test_paper_crypto_plan import save_crypto_bridge

    from trend_v3.feishu_ws import FeishuCardActionHandler

    clock = SimpleNamespace(now=NOW)
    service, reader, broker = approval_case(tmp_path, clock=lambda: clock.now)
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    archive = service.evidence / DAY / "v02" / "reader-original.html"
    archive.write_bytes(reader.read_bytes())
    archive.chmod(0o600)
    old = service.inspect_report(DAY)
    [item] = old["items"]
    http = CardHTTP()
    notifier = make_notifier(
        tmp_path,
        http,
        request_json=http.request,
        inspect_report=service.inspect_report,
    )
    assert notifier.notify_if_needed(old, now=NOW) == "om_1"
    dequeued, release = Event(), Event()
    calls, acks = [], []
    monkeypatch.setattr(service, "decide", lambda **value: calls.append(value))
    with FeishuCardActionHandler(service, notifier) as handler:
        decide = handler._decide

        def after_rebind(*args):
            dequeued.set()
            assert release.wait(5)
            decide(*args)

        monkeypatch.setattr(handler, "_decide", after_rebind)
        handler.handle(action_frame(request_for(item, old)), acks.append)
        try:
            assert ack_toast(acks[0])["type"] == "info" and dequeued.wait(5)
            clock.now += timedelta(minutes=1)
            report, selection, info = service.latest_report(DAY, source_only=True)
            previous = service.evidence / DAY / "v02"
            revised = copytree(previous, previous.with_name("v03"))
            selection = json.loads(json.dumps(selection).replace("/v02/", "/v03/"))
            native = json.loads((revised / "bridge-fixture-native.json").read_bytes())
            cutoff = clock.now.isoformat()
            report["cutoff"] = cutoff
            selection.update(revision="v03", cutoff=cutoff)
            selection["daily_bridge"].update(revision="v03", cutoff=cutoff)
            info = info | {"revision": "v03", "cutoff": cutoff}
            save_crypto_bridge(revised, report, selection, native)
            publish_fixture(tmp_path, (report, selection, info, revised))
            latest = service.inspect_report(DAY)
            assert latest["plan_id"] != old["plan_id"]
            assert notifier.notify_if_needed(latest, now=clock.now) is None
            [new_item] = latest["items"]
            assert (
                request_for(new_item, latest)["signature"]
                != request_for(item, old)["signature"]
            )
            assert notifier.store.confirms_action(
                DAY,
                "v03",
                latest["plan_id"],
                "om_1",
                new_item["item_id"],
            )
        finally:
            release.set()
        assert handler.wait_idle(timeout=5)
    assert calls == [] and binance_writes(broker) == []


@pytest.mark.parametrize("already_moved", [False, True])
def test_unreadable_card_history_does_not_block_new_items(tmp_path, already_moved):
    original = inspection("actionable")
    [old] = original["items"]
    gone = old | {"item_id": "gone", "code": "US.GONE"}
    original["items"].append(gone)
    latest = original | {"revision": "v03", "plan_id": "v03-plan", "items": [
        old | {"plan_id": "v03-plan"},
    ]}
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    notifier.card_plan_items = lambda *_args, **_kwargs: original["items"]
    assert notifier.notify_if_needed(original, now=NOW) == "om_1"
    if already_moved:
        assert notifier.notify_if_needed(latest, now=NOW) is None
        assert [message for message, _ in http.patches] == ["om_1"]

    def unavailable(*_args, **_kwargs):
        raise OSError("fixture archived plan is unreadable")

    notifier.card_plan_items = unavailable
    [remaining] = latest["items"]
    fresh = remaining | {"item_id": "new", "code": "US.NEW"}
    assert notifier.notify_if_needed(
        latest | {"items": [remaining, fresh]}, now=NOW,
    ) == "om_2"
    assert [message for message, _ in http.patches] == ["om_1"]
    old_controls = {
        button["value"]["item_id"] for button in decision_buttons(http.patches[0][1])
    }
    assert old_controls == ({remaining["item_id"]} if already_moved else set())
    new_card = json.loads(http.messages[-1]["content"])
    assert {button["value"]["item_id"] for button in decision_buttons(new_card)} == (
        {"new"} if already_moved else {remaining["item_id"], "new"}
    )


@pytest.mark.parametrize("reason", ["等待行情核验", "日报交易计划生成中"])
def test_supervisor_retires_older_card_only_when_no_class_is_ready(
    tmp_path, monkeypatch, reason,
):
    from threading import Event

    from test_paper_approval import approval_case

    from trend_v3.interactive_web import Supervisor

    service, _, _ = approval_case(tmp_path)
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    old = service.inspect_report(DAY)
    assert notifier.notify_if_needed(old, now=NOW) == "om_1"
    monkeypatch.setattr(service, "inspect_report", lambda *_args, **_kwargs: {
        "report_date": DAY, "revision": "v03", "plan_id": None, "items": [],
        "unavailable_reason": reason, "wave_ready": reason != "等待行情核验",
    })
    supervisor = Supervisor(service, startup_pin="test", notifier=notifier)
    supervisor.maintenance_wake = Event()
    supervisor.maintenance_wake.wait = lambda _: supervisor.stop()
    supervisor._maintain()
    if reason == "等待行情核验":
        [(message_id, card)] = http.patches
        assert message_id == "om_1" and not decision_buttons(card)
        assert not notifier.store.sent_parts(DAY)
    else:
        assert not http.patches
        assert len(notifier.store.sent_parts(DAY)) == 1


def test_revised_card_keeps_original_filled_stock_receipt_after_item_changes(tmp_path):
    from datetime import timedelta
    from shutil import copytree
    from types import SimpleNamespace

    from test_paper_approval import approval_case, request_for
    from test_paper_crypto_exec import FilledOpenD
    from test_paper_crypto_exit import publish_fixture
    from test_paper_crypto_plan import save_crypto_bridge
    from test_paper_entry import OPEN

    clock = SimpleNamespace(now=OPEN - timedelta(minutes=2))
    sdk = FilledOpenD()
    service, reader, _ = approval_case(
        tmp_path, stock=True, sdk=sdk, cutoff=clock.now, clock=lambda: clock.now,
    )
    initial = service.evidence / DAY / "v02"
    original = initial / "reader-original.html"
    original.write_bytes(reader.read_bytes())
    original.chmod(0o600)
    http = CardHTTP()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=service.inspect_report,
    )
    first = service.inspect_report(DAY)
    old = next(item for item in first["items"] if item["code"] == "US.ABC")
    assert notifier.notify_if_needed(first, now=clock.now) == "om_1"
    initial_card = json.loads(http.messages[0]["content"])
    [buy] = [
        button["value"] for button in decision_buttons(initial_card)
        if button["value"]["item_id"] == old["item_id"]
        and button["value"]["action"] == "approve"
    ]
    assert buy["signature"] == request_for(old, first)["signature"]
    assert service.decide(**buy)["item"]["state"] == "filled"
    [order] = sdk.writes
    assert order["qty"] == 100

    clock.now += timedelta(minutes=1)
    report, selection, info = service.latest_report(DAY, source_only=True)
    revised = copytree(initial, initial.with_name("v03"))
    selection = json.loads(json.dumps(selection).replace("/v02/", "/v03/"))
    native = json.loads((revised / "bridge-fixture-native.json").read_bytes())
    report["long"][0]["direct"].reverse()
    for row in selection["daily_bridge"]["observations"]:
        row["projection_path"] = f"/long/0/direct/{int(row['code'] == 'ABC')}"
    cutoff = clock.now.isoformat()
    report["cutoff"] = cutoff
    selection.update(revision="v03", cutoff=cutoff)
    selection["daily_bridge"].update(revision="v03", cutoff=cutoff)
    info = info | {"revision": "v03", "cutoff": cutoff}
    save_crypto_bridge(revised, report, selection, native)
    publish_fixture(tmp_path, (report, selection, info, revised))

    view = service.inspect_report(DAY)
    stock = next(item for item in view["items"] if item["code"] == "US.ABC")
    assert view["revision"] == "v03"
    assert stock["observation_paths"] == ["/long/0/direct/1"]
    assert view["plan_id"] != first["plan_id"] and stock["item_id"] != old["item_id"]
    assert notifier.notify_if_needed(view, now=clock.now) is None
    [(message, card)] = http.patches
    assert message == "om_1" and len(http.messages) == 1
    assert "v03" in card["header"]["title"]["content"]
    [receipt] = [
        element["content"] for element in card["elements"]
        if "US.ABC" in element.get("content", "")
    ]
    for term in ("全部成交", "数量 100", "订单 paper-a", "成交均价 20"):
        assert term in receipt
    button_items = {button["value"]["item_id"] for button in decision_buttons(card)}
    assert not button_items & {old["item_id"], stock["item_id"]}
    assert sdk.writes == [order]


@pytest.mark.parametrize("original_plan_available", [True, False])
def test_requoted_crypto_card_uses_only_verified_order_amounts(
    tmp_path, original_plan_available,
):
    from datetime import timedelta
    from shutil import copytree
    from types import SimpleNamespace

    from test_paper_approval import approval_case, request_for
    from test_paper_binance import order_receipt
    from test_paper_crypto_exec import binance_writes
    from test_paper_crypto_exit import publish_fixture
    from test_paper_crypto_plan import save_crypto_bridge

    from trend_v3.interactive_notify import build_feishu_card

    clock = SimpleNamespace(now=NOW)
    service, reader, broker = approval_case(tmp_path, clock=lambda: clock.now)
    prior = service.evidence / DAY / "v02"
    archive = prior / "reader-original.html"
    archive.write_bytes(reader.read_bytes())
    archive.chmod(0o600)
    receipts = {}

    def reject(params):
        token = params["newClientOrderId"]
        receipts[token] = order_receipt(
            orderId=62101, clientOrderId=token, origQty=params["quantity"],
            status="REJECTED", executedQty="0", cumQuote="0", avgPrice="0",
        )
        return receipts[token]

    broker.responses["POST", "/fapi/v1/order"] = reject
    broker.responses["GET", "/fapi/v1/order"] = lambda params: receipts[
        params["origClientOrderId"]
    ]
    http = CardHTTP()
    notifier = make_notifier(
        tmp_path, http, request_json=http.request,
        inspect_report=service.inspect_report,
    )
    first = service.inspect_report(DAY)
    [old] = first["items"]
    assert notifier.notify_if_needed(first, now=clock.now) == "om_1"
    rejected = service.decide(**request_for(old, first))["item"]
    assert (rejected["state_text"], rejected["order_id"], rejected["filled"]) == (
        "拒单", "62101", "0",
    )

    clock.now += timedelta(minutes=1)
    projection, selection, info = service.latest_report(DAY, source_only=True)
    revised = copytree(prior, prior.with_name("v03"))
    selection = json.loads(json.dumps(selection).replace("/v02/", "/v03/"))
    native = json.loads((revised / "bridge-fixture-native.json").read_bytes())
    cutoff = clock.now.isoformat()
    projection["cutoff"] = cutoff
    selection.update(revision="v03", cutoff=cutoff)
    selection["daily_bridge"].update(revision="v03", cutoff=cutoff)
    info = info | {"revision": "v03", "cutoff": cutoff}
    save_crypto_bridge(revised, projection, selection, native)
    publish_fixture(tmp_path, (projection, selection, info, revised))
    broker.responses["GET", "/fapi/v1/ticker/price"] = {
        "symbol": "BTCUSDT", "price": "91000",
    }
    broker.responses["GET", "/fapi/v1/premiumIndex"] = {
        "symbol": "BTCUSDT", "markPrice": "91000",
    }

    latest = service.inspect_report(DAY)
    plan, _ = service._current(DAY)
    [line] = plan["lines"]
    [item] = latest["items"]
    assert latest["revision"] == "v03" and latest["plan_id"] != first["plan_id"]
    assert item["item_id"] == line["item"] and item["item_id"] != old["item_id"]
    assert (line["quantity"], line["reference_price"], line["notional"]) == (
        "0.0021", "91000", "191.1000",
    )
    if original_plan_available:
        assert notifier.notify_if_needed(latest, now=clock.now) is None
        [(message, card)] = http.patches
        assert message == "om_1" and len(http.messages) == 1
        expected = ("拒单", "数量 0.0022", "参考价 90000", "名义额 198.0000 USDT")
    else:
        # Simulate a missing historical plan with the recorded attempt still present.
        with sqlite3.connect(service.database) as db:
            db.execute("DELETE FROM plans WHERE id=?", (first["plan_id"],))
        latest = service.inspect_report(DAY)
        [item] = latest["items"]
        assert item["state"] == "unknown"
        card = build_feishu_card(latest, report_link="", window_stage="execution")
        expected = ("结果待核",)

    card_text = json.dumps(card, ensure_ascii=False)
    assert not decision_buttons(card)
    assert [path for path, _ in binance_writes(broker)].count("/fapi/v1/order") == 1
    for term in expected:
        assert term in card_text
    for new_value in ("数量 0.0021", "参考价 91000", "名义额 191.1000"):
        assert new_value not in card_text
    if not original_plan_available:
        assert all(item[field] is None for field in (
            "quantity", "position_quantity", "reference_price", "notional",
        ))
