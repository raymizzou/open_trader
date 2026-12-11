"""Offline contracts for interactive approvals over retained report evidence."""

import pytest
import test_paper_entry
from test_paper_binance import demo_broker
from test_paper_crypto_exec import demo_execution_http
from test_paper_crypto_plan import NOW, crypto_bridge, market_rules
from test_paper_entry import (
    DAY,
    RELEASE,
    BridgeOpenD,
    PlanningOpenD,
    paper_settings,
    previous_close_bridge,
)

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
    [restored] = offline.inspect_report(DAY, now=NOW)["items"]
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


def test_inspect_report_marks_t_minus_1_evening_as_night_planning_only_and_rejects_early_decide(  # noqa: E501
    tmp_path,
):
    from datetime import timedelta

    import pytest

    from trend_v3.paper_approval import ApprovalWindowError

    root, _, evening, _, _ = previous_close_bridge(tmp_path)
    sdk = BridgeOpenD()
    service, _, http = approval_case(tmp_path, root=root, sdk=sdk)
    from trend_v3.paper_futu import FutuPaperBroker

    service.broker_factory = lambda: FutuPaperBroker(
        {"environment": "SIMULATE", "port": 11111}, sdk=sdk
    )
    inspection = service.inspect_report(DAY, now=evening)
    [item] = inspection["items"]
    assert item["state"] == "night_planning_only"
    assert item["code"] == "SH.600001"
    assert item["quantity"] == 100
    assert item["state_text"] == f"T−1 晚间预检 · 待 {DAY} 00:00 解锁审批"
    assert "approve_token" not in item and "deny_token" not in item
    valid = {
        "report_date": DAY,
        "revision": "v02",
        "plan_id": inspection["plan_id"],
        "item_id": item["item_id"],
        "action": "approve",
        "issued_at": evening,
        "expires_at": evening + timedelta(days=1),
    }
    signature = service.signer.sign_decision(**valid)
    with pytest.raises(ApprovalWindowError):
        service.decide(**valid, signature=signature, now=evening)
    assert not sdk.writes and all(method == "GET" for method, *_ in http.calls)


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


def test_decide_approve_queues_preopen_equity_and_dispatches_at_market_open(tmp_path):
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
        == "queued_preopen"
    )
    assert service.wake_event.is_set()
    assert service.next_opening_wake(DAY) == opens
    assert service.dispatch_due_openings(DAY) == []
    assert sdk.writes == []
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
            assert item["state"] == "blocked"
            assert "碎单保护" in item["reason_text"]
            assert "approve_token" not in item and not binance_writes(opened.http)
            continue
        assert (item["direction_label"], item["quantity"]) == (
            "1/3 止盈（平多）",
            trim_qty,
        )
        fill_reduction(opened.http, order_id=62103, remaining="0.0013")
        assert (
            service.decide(**request_for(item, inspection))["item"]["state"] == "filled"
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
    from trend_v3.paper_store import handoff_plan, handoff_plan_conflict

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
        scope = {
            "date": DAY,
            "owner": launch["tab"],
            "id": NATIVE_SESSION,
            "prior_owners": (),
        }
        assert handoff_plan_conflict(service.database, scope) is None
        if mode in {"unverified", "ambiguous"}:
            assert not service.database.exists()
            assert inspection["plan_id"] is None
            [preview] = inspection["items"]
            assert preview["state"] == "blocked"
            assert preview["reason_text"] == "原日报会话归属待核"
            assert "approve_token" not in preview and "deny_token" not in preview
        else:
            _, _, verification = service.latest_report(DAY)
            plan, _ = handoff_plan(service.database, scope, verification)
            assert plan["id"] == inspection["plan_id"]
            assert inspection["items"][0]["state"] == "actionable"
        if mode == "ambiguous":
            other.unlink()
            recovered = service.inspect_report(DAY, now=NOW)
            assert recovered["items"][0]["state"] == "actionable"
            assert handoff_plan_conflict(service.database, scope) is None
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
        assert dispatch.result(timeout=5)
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
    service.decide(**request_for(stock, inspection))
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

    from trend_v3.interactive_web import augment_report_html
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
    html = augment_report_html(
        (root / "reports" / f"{DAY}.html").read_bytes(),
        inspection,
        nonce="test-nonce",
    ).decode()
    simulation = html.split('<section id="simulation"', 1)[1].split("</section>", 1)[0]
    assert "【同意】" in simulation and "【拒绝】" in simulation

    clock.at = datetime.fromisoformat(exit_item["closes_at"])
    [closed] = service.inspect_report(DAY)["items"]
    assert closed["state"] == "blocked" and closed["reason_text"] == "已错过本次开盘"
    assert "approve_token" not in closed
    assert len(sdk.writes) == 1  # Only the synthetic opening was submitted.


def test_verified_launch_scans_once_then_dispatches_without_rescanning_archive(
    tmp_path,
    monkeypatch,
):
    from datetime import datetime, timedelta
    from pathlib import Path
    from types import SimpleNamespace
    from uuid import UUID

    from test_paper_crypto_exec import FilledOpenD
    from test_paper_entry import NATIVE_SESSION, private_input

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
    assert len(scans) == 1 and scans[0] == "**/*.jsonl", len(scans)
    scans.clear()

    assert (
        service.decide(**request_for(stock, inspection))["item"]["state"]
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
    assert scans == [f"**/*{NATIVE_SESSION}.jsonl"]
    scans.clear()

    private_input(launch_path.parent, launch_path.name, launch | {"launch": "e" * 32})
    assert service.next_opening_wake(DAY) is None
    assert "**/*.jsonl" in scans
    assert sdk.writes == []
    private_input(launch_path.parent, launch_path.name, launch)
    scans.clear()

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
        "wave_ready": False,
        "openings_ready": False,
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
    assert not service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)[
        "wave_ready"
    ]
    projection["board_version"] = cutoff.isoformat()
    ready["indicator"] = "flashing_yellow"
    result = service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)
    assert not result["wave_ready"] and result["waiting_classes"] == ["A股"]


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
    assert report["wave_ready"] is (latest_indicator == "green")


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


def test_archived_flashing_board_waits_until_green_observation(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    from test_daily_tab_schedule import board, group
    from test_paper_crypto_plan import save_crypto_bridge
    from test_paper_entry import DATA_DAY, NATIVE_LAUNCH, private_input

    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_authority import read_json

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
    pool = service.evidence / DAY / f"visual-evidence-pool-{NATIVE_LAUNCH}.json"

    def archive(hour, indicator, *, complete=True):
        source = private_input(
            service.evidence / DAY,
            "board-input.json",
            board(
                f"{DATA_DAY}T{hour:02}:01:00",
                f"{DATA_DAY}T{hour:02}:00:00+08:00",
                [parent],
                complete=complete,
                indicator=indicator,
            ),
        )
        result = subprocess.run(
            [
                sys.executable,
                str(skill),
                "--state",
                str(service.evidence / ".hourly-visual.json"),
                "--slot",
                f"{DATA_DAY}T{hour:02}:00+08:00",
                "--day",
                DAY,
                "--launch",
                NATIVE_LAUNCH,
                "board",
                str(source),
            ],
            env=os.environ | {"HOME": str(tmp_path)},
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr

    archive(17, "flashing_yellow", complete=False)
    waiting = service.inspect_report(DAY)
    assert waiting["ready_classes"] == ["A股"]
    assert waiting["wave_ready"] is False and waiting["plan_id"] is None
    assert not service.database.exists() and not broker.calls
    flashing = read_json(pool)["board_observations"][-1]
    assert flashing["page_indicator"] == "flashing_yellow"

    archive(18, "green")
    ready = service.inspect_report(DAY)
    assert ready["wave_ready"] is True and ready["ready_classes"] == ["A股"]
    assert ready["plan_id"]
    assert read_json(pool)["board_observations"][-1]["page_indicator"] == "green"

    archive(19, None)
    assert read_json(pool)["board_observations"][-1]["page_indicator"] is None

    archive(20, "unrecognized")
    assert "page_indicator" not in read_json(pool)["board_observations"][-1]


def _wave_report(home, *, unfinished=False):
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


def test_verified_due_exit_does_not_unlock_opening_on_flashing_board(
    tmp_path, monkeypatch
):
    from trend_v3 import paper_approval
    from trend_v3.paper_approval import ApprovalWindowError

    service, _, broker = _wave_report(tmp_path)
    initial = service.inspect_report(DAY)
    [opening] = initial["items"]
    assert opening["state"] == "actionable"
    monkeypatch.setattr(
        paper_approval,
        "retained_exits",
        lambda *args: [{"code": "HK.TEST", "state": "due", "position": "fixture"}],
    )
    _wave_pool(
        service,
        board_observations=[
            {"observed_at": NOW.isoformat(), "page_indicator": "flashing_yellow"}
        ],
    )

    waiting = service.inspect_report(DAY)
    assert waiting["wave_ready"] and waiting["ready_classes"] == ["A股"]
    assert not waiting["openings_ready"]
    [blocked] = [item for item in waiting["items"] if not item.get("is_exit")]
    assert blocked["state"] == "blocked"
    assert "approve_token" not in blocked and "deny_token" not in blocked
    with pytest.raises(ApprovalWindowError):
        service.decide(**request_for(opening, initial))

    from test_paper_crypto_exec import binance_writes

    assert not binance_writes(broker)


def test_daily_host_withholds_execution_handoff_on_waiting_wave(
    tmp_path, delivery_host
):
    from trend_v3.paper_authority import scheduled_launch

    service, _, _ = _wave_report(tmp_path)
    root = service.config.data_root
    artifacts = service.latest_report(DAY)
    owner = scheduled_launch(tmp_path, root, DAY)
    assert (
        delivery_host.handoff_phase(
            tmp_path, root, owner, artifacts[2], NOW, frozen=artifacts
        )
        == "execution"
    )
    _wave_pool(
        service,
        board_observations=[
            {
                "observed_at": NOW.isoformat(),
                "page_indicator": "flashing_yellow",
            }
        ],
    )
    assert (
        delivery_host.handoff_phase(
            tmp_path, root, owner, artifacts[2], NOW, frozen=artifacts
        )
        is None
    )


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
    assert not inspection["wave_ready"] and inspection["pending_drill_classes"] == [
        "港股"
    ]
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
def test_unsettled_display_timestamp_holds_wave(tmp_path, board_time):
    service, _, _ = _wave_report(tmp_path)
    projection, selection, info = service.latest_report(DAY)
    projection["board_version"] = board_time
    _wave_pool(service)
    assert not service.evaluate_wave_readiness(
        DAY, (projection, selection, info), None, NOW
    )["wave_ready"]


def test_pending_held_exit_holds_wave_until_fallback(tmp_path):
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
    assert not result["wave_ready"] and result["pending_exit_codes"] == ["HK.TEST"]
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


def test_scheduled_inspection_retries_failed_display_for_same_plan(
    tmp_path, monkeypatch
):
    service, reader, _ = _wave_report(tmp_path)
    _wave_pool(service)
    original = reader.read_bytes()
    refresh = service.refresh_report
    attempts = []

    def interrupted_once(report_date, *, now):
        attempts.append(report_date)
        if len(attempts) == 1:
            raise OSError("fixture display disk write failed")
        return refresh(report_date, now=now)

    monkeypatch.setattr(service, "refresh_report", interrupted_once)
    failed = service.inspect_report(DAY)
    assert failed["display_synced"] is False and reader.read_bytes() == original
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
        service.inspect_report(DAY, now=later, expected_reader=previous_reader)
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


@pytest.mark.parametrize("extra", [{}, {"state": "unrecognized"}])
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
    _wave_pool(service)

    result = service.inspect_report(DAY, now=NOW + timedelta(minutes=45))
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
