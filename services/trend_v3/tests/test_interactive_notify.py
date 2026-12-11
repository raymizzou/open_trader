"""Feishu text notifications against a private ledger and fake HTTP."""

import json
import sqlite3
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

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


def make_notifier(home, http):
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
    return FeishuReportNotifier(config, signer, post_json=http.post)


def inspection(state):
    return {
        "report_date": DAY,
        "revision": "v02",
        "plan_id": "fixture-plan",
        "items": [
            {
                "code": "CC.BTCUSDT",
                "direction_label": "做多 1x",
                "quantity": "0.0022",
                "route_label": "Binance Demo USDS-M 1x",
                "state": state,
            }
        ],
    }


def test_notifier_sends_feishu_app_link_on_first_pending_plan_and_dedupes_same_stage(
    tmp_path,
):
    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    state = inspection("actionable")
    assert notifier.notify_if_needed(state, now=NOW) == "om_1"
    assert make_notifier(tmp_path, http).notify_if_needed(state, now=NOW) is None
    [message] = http.messages
    assert (message["receive_id"], message["msg_type"]) == ("fixture-chat", "text")
    lines = json.loads(message["content"])["text"].splitlines()
    assert lines[0] == f"{DAY} v02 · 待确认模拟盘计划"
    assert lines[1] == "CC.BTCUSDT · 做多 1x · Binance Demo USDS-M 1x · 0.0022"
    link = urlsplit(lines[-1])
    assert (link.netloc, link.path) == ("report.example.invalid", f"/reports/{DAY}")
    token = parse_qs(link.query)["grant"][0]
    assert notifier.signer.verify_grant(token, now=NOW, report_date=DAY)
    with sqlite3.connect(notifier.store.path) as db:
        assert db.execute(
            "SELECT status, pending_count, feishu_message_id FROM feishu_notifications",
        ).fetchone() == ("sent", 1, "om_1")


def test_notifier_sends_once_again_when_t_day_midnight_unlocks_execution_stage(
    tmp_path,
):
    http = FeishuHTTP()
    notifier = make_notifier(tmp_path, http)
    evening = datetime.fromisoformat("2026-11-23T20:00:00+08:00")
    midnight = datetime.fromisoformat(f"{DAY}T00:00:00+08:00")
    assert (
        notifier.notify_if_needed(inspection("night_planning_only"), now=evening)
        == "om_1"
    )
    assert (
        notifier.notify_if_needed(inspection("night_planning_only"), now=evening)
        is None
    )
    assert notifier.notify_if_needed(inspection("actionable"), now=midnight) == "om_2"
    assert notifier.notify_if_needed(inspection("actionable"), now=NOW) is None
    first, second = [json.loads(row["content"])["text"] for row in http.messages]
    assert "T−1 晚间预检提醒（待 00:00 解锁）" in first
    assert "待确认模拟盘计划" in second
    with sqlite3.connect(notifier.store.path) as db:
        assert db.execute(
            "SELECT window_stage FROM feishu_notifications ORDER BY created_at",
        ).fetchall() == [("planning_only",), ("execution",)]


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
