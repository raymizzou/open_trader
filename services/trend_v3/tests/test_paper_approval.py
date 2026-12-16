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
    service, _, http = approval_case(
        tmp_path, root=root, sdk=sdk, clock=lambda: evening,
    )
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
    assert result["waiting_classes"] == ["A股"]
    assert result["ready_classes"] == ["港股"]
    assert wave_allows_class(result, "A股") is False
    assert wave_allows_class(result, "港股") is True

    drill["indicator"] = "flashing_yellow"
    result = service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)
    assert result["wave_ready"] is False
    assert result["openings_ready"] is False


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

    from test_daily_tab_schedule import board, group, record_fixture_originals
    from test_paper_crypto_plan import save_crypto_bridge
    from test_paper_entry import DATA_DAY, NATIVE_LAUNCH, private_input

    from trend_v3.collection_recovery import load_daily_pool, write_pool_record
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
        payload = board(
            f"{DATA_DAY}T{hour:02}:01:00",
            f"{DATA_DAY}T{hour:02}:00:00+08:00", [parent],
            complete=complete, indicator=indicator,
        )
        record_fixture_originals(service.evidence / DAY, payload)
        source = private_input(service.evidence / DAY, "board-input.json", payload)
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
    flashing = load_daily_pool(pool, DAY)["board_observations"][-1]
    assert flashing["page_indicator"] == "flashing_yellow"
    _wave_pool(service, board_observations=[flashing])
    [original] = pool.glob("board_observations-*.json")
    original.unlink()
    write_pool_record(
        pool, DAY, "collection_metrics", {"observed_at": flashing["observed_at"]},
        launch=NATIVE_LAUNCH,
    )
    waiting = service.inspect_report(DAY)
    assert waiting["ready_classes"] == ["A股"]
    assert waiting["openings_ready"] is False and waiting["plan_id"] is None
    assert not broker.calls

    archive(18, "green")
    ready = service.inspect_report(DAY)
    assert ready["wave_ready"] is True and ready["ready_classes"] == ["A股"]
    assert ready["plan_id"]
    green = load_daily_pool(pool, DAY)["board_observations"][-1]
    assert green["page_indicator"] == "green"

    archive(19, None)
    unlabelled = load_daily_pool(pool, DAY)["board_observations"][-1]
    assert unlabelled["page_indicator"] is None

    archive(20, "unrecognized")
    unrecognized = load_daily_pool(pool, DAY)["board_observations"][-1]
    assert "page_indicator" not in unrecognized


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


def test_neutral_class_cannot_trigger_empty_pending_handoff(tmp_path, delivery_host):
    from trend_v3.paper_authority import scheduled_launch

    service, _, _ = _wave_report(tmp_path, unfinished=True, partial_note=False)
    root = service.config.data_root
    artifacts = service.latest_report(DAY)
    projection, _, info = artifacts
    [candidate] = projection["long"]
    parent = projection["collection"]["parent_board"]["groups"][0]
    owner = scheduled_launch(tmp_path, root, DAY)
    assert delivery_host.report_day_edition(info, DAY)

    scan = {
        "group": candidate["name"],
        "row_date": parent["row_date"],
        "observed_at": info["cutoff"],
    }
    _wave_pool(service, member_observations=[scan | {"complete": False}])
    waiting = service.inspect_report(DAY, now=NOW)
    assert waiting["ready_classes"] == ["A股"]
    assert waiting["pending_drill_classes"] == [candidate["name"]]
    assert waiting["plan_id"] is None and waiting["items"] == []
    assert not service.database.exists()
    assert (
        delivery_host.handoff_phase(tmp_path, root, owner, info, NOW, frozen=artifacts)
        is None
    )

    _wave_pool(service, member_observations=[scan | {"complete": True}])
    ready = service.inspect_report(DAY, now=NOW)
    assert ready["plan_id"] and ready["openings_ready"]
    assert any(item.get("approve_token") for item in ready["items"])
    assert (
        delivery_host.handoff_phase(tmp_path, root, owner, info, NOW, frozen=artifacts)
        == "execution"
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
    assert not waiting["wave_ready"]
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


@pytest.mark.parametrize(
    "exit_state", ["actionable", "filled", "denied", "queued_preopen", "cli"]
)
def test_same_revision_wave_expands_without_losing_exit_state(
    tmp_path, monkeypatch, capsys, exit_state,
):
    from datetime import timedelta
    from hashlib import sha256

    from test_interactive_notify import CardHTTP, make_notifier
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
        receipt = service.decide(**request_for(exit_item, initial, action))
        assert receipt["item"]["state"] == exit_state

    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    send_initial = exit_state == "actionable"
    if send_initial:
        assert notifier.notify_if_needed(initial, now=cutoff) == "om_1"

    opened.clock.at = cutoff + timedelta(minutes=45)
    _wave_pool(service, member_observations=[hk_scan | {"complete": True}])
    if original_tab:
        def verify_handoff(home, scope, info, token, *, fresh, execution):
            assert home == tmp_path and info["revision"] == "v03"
            assert token == "fixture-handoff" and fresh and not execution

        monkeypatch.setattr(paper_cli, "verify_host_handoff", verify_handoff)
        assert paper_cli.main([
            "--session", NATIVE_SESSION, "--report-date", DAY,
            "plan", "--handoff", "fixture-handoff",
        ]) == 0
        import json

        shown = json.loads(capsys.readouterr().out)
        assert shown["id"] != initial["plan_id"]
        assert {line["code"] for line in shown["lines"]} == {"HK.00005", "CC.BTCUSDT"}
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
        assert target == "om_1" and "已被" in str(previous_card)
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
    with service._live(service._scope(DAY, plan), DAY, reply=reply) as entry:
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


def cli_wave_case(home, monkeypatch, capsys, *, at=None, make_plan=True,
                  ready_board=False):
    import json
    from datetime import timedelta
    from types import SimpleNamespace

    from test_paper_crypto_exec import FilledOpenD
    from test_paper_crypto_plan import save_crypto_bridge

    from trend_v3 import paper_approval, paper_cli
    from trend_v3.market_calendars import builtin_applicability

    clock = SimpleNamespace(now=at or test_paper_entry.OPEN - timedelta(seconds=20))
    root, live, revision, report, selection, native = crypto_bridge(
        home, eth=True, stock=True, cutoff=clock.now,
    )
    if ready_board:
        report["collection"]["parent_board"]["groups"].append({
            "name": "A股", "market": "CN", "strength": 50,
            "row_date": builtin_applicability(DAY)["targets"]["CN"],
        })
        save_crypto_bridge(revision, report, selection, native)
    upload = home / ".config/trend-animals/daily-state" / f"{DAY}.upload.json"
    receipt = json.loads(upload.read_bytes())
    sdk = FilledOpenD()
    service, _, _ = approval_case(
        home, eth=True, stock=True, root=root, sdk=sdk, clock=lambda: clock.now,
    )
    test_paper_entry.private_input(upload.parent, upload.name, receipt)
    assert test_paper_entry.run_daily_plan(
        home, sdk, clock.now, live, monkeypatch,
        command=("--report-date", DAY, "status"),
    ) == 0
    capsys.readouterr()
    monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.now)
    monkeypatch.setattr(
        paper_cli, "sleep_open",
        lambda seconds: setattr(clock, "now", clock.now + timedelta(seconds=seconds)),
    )
    monkeypatch.setattr(
        paper_cli, "build_broker", lambda *a, **k: service.broker_factory(),
    )
    monkeypatch.setattr(paper_cli, "verify_host_handoff", lambda *a, **k: None)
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

    def cli(*args):
        return paper_cli.main(
            ["--session", test_paper_entry.NATIVE_SESSION, "--report-date", DAY, *args]
        )

    return SimpleNamespace(
        service=service, clock=clock, wave=wave, plan=plan, cli=cli, sdk=sdk,
    )


def test_daemon_rechecks_wave_before_dispatching_approved_opening(
    tmp_path, monkeypatch, capsys,
):
    from trend_v3.paper_store import readonly_store

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    initial = case.service.inspect_report(DAY)
    [stock] = [item for item in initial["items"] if item["code"] == "US.ABC"]
    approved = case.service.decide(**request_for(stock, initial))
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


def test_daily_pool_metadata_preserves_legacy_flashing_opening_block(
    tmp_path, monkeypatch, capsys,
):
    from test_daily_tab_schedule import board, group, record_fixture_originals

    from trend_v3 import paper_approval
    from trend_v3.collection_recovery import write_pool_record

    readiness = paper_approval.wave_readiness
    case = cli_wave_case(tmp_path, monkeypatch, capsys, ready_board=True)
    initial = case.service.inspect_report(DAY)
    [stock] = [item for item in initial["items"] if item["code"] == "US.ABC"]
    assert case.service.decide(**request_for(stock, initial))["item"]["state"] == (
        "queued_preopen"
    )
    monkeypatch.setattr(paper_approval, "wave_readiness", readiness)
    updated = f"{test_paper_entry.DATA_DAY}T17:00:00+08:00"
    flashing = {
        "page_indicator": "flashing_yellow", "page_timestamp": updated,
        "observed_at": updated, "rows": [], "complete": False,
    }
    legacy = _wave_pool(case.service, board_observations=[flashing])
    assert case.service.inspect_report(DAY)["openings_ready"] is False
    pool = legacy.parent / "pool"
    write_pool_record(pool, DAY, "collection_metrics", {"observed_at": updated})
    assert case.service.inspect_report(DAY)["openings_ready"] is False
    future = f"{test_paper_entry.DATA_DAY}T17:05:00+08:00"
    parent = group("A股", market="CN", strength=50, data_date=DAY)
    proof = board(future[:19], future, [parent]) | {"complete": True}
    record_fixture_originals(pool.parent, proof)
    write_pool_record(pool, DAY, "board_observations", proof)
    assert case.service.inspect_report(DAY)["openings_ready"] is False
    case.clock.now = test_paper_entry.OPEN
    [outcome] = case.service.dispatch_due_openings(DAY)
    assert outcome["reason"] == "wave_not_ready"
    assert not case.sdk.writes
    green = f"{test_paper_entry.DATA_DAY}T17:06:00+08:00"
    parent = group(
        "A股", market="CN", strength=50, data_date=test_paper_entry.DATA_DAY,
    )
    proof = board(green[:19], green, [parent]) | {"complete": True}
    record_fixture_originals(pool.parent, proof)
    write_pool_record(pool, DAY, "board_observations", proof)
    restored = case.service.inspect_report(DAY)
    assert restored["openings_ready"] is True, restored


@pytest.mark.parametrize("composite", [False, True])
def test_daily_pool_metadata_preserves_legacy_calendar_and_scope(tmp_path, composite):
    from datetime import datetime

    from test_daily_tab_schedule import board, group, record_fixture_originals
    from test_paper_entry import DATA_DAY, NATIVE_LAUNCH

    from trend_v3.collection_recovery import write_pool_record
    from trend_v3.market_calendars import builtin_applicability
    from trend_v3.paper_approval import wave_readiness

    service, _, _ = approval_case(tmp_path)
    parent = group(
        "组合" if composite else "港股", market=None if composite else "HK",
        version="v2", strength=86, temperature="热", data_date=DATA_DAY,
    )
    name = parent["name"]
    market = "CN" if composite else "HK"
    calendars = builtin_applicability(DAY)
    targets = {market: DATA_DAY}

    def reading(clock):
        stamp = f"{DATA_DAY}T{clock}:00+08:00"
        return board(stamp[:19], stamp, [parent]) | {
            "complete": True, "member_targets": targets,
            "target_evidence": {market: calendars["target_evidence"][market]},
        }

    def scan(clock, page, scope):
        return {
            "group": name, "version": ["class", "v2"], "direction": "long",
            "market": parent["market"], "row_date": DATA_DAY, "complete": True,
            "page": "class_components", "members": [{
                "market": market, "data_date": DATA_DAY, "instrument_type": "ETF",
                "instrument_id": "00005", "source": "fixture/member",
            }],
            "source": "fixture/member", "member_targets": scope,
            "observed_at": f"{DATA_DAY}T{clock}:00+08:00",
            "page_timestamp": f"{DATA_DAY}T{page}:00+08:00",
        }

    legacy = _wave_pool(
        service, board_observations=[reading("17:00")],
        member_observations=[scan(
            "17:02", "16:30" if composite else "12:10",
            targets | ({"HK": DATA_DAY} if composite else {}),
        )],
    )
    pool = legacy.parent / "pool"
    cutoff = f"{DATA_DAY}T18:00+08:00"
    projection = {
        "board_version": cutoff,
        "collection": {"parent_board": {"groups": [parent]}},
    }

    def verify(paths, *, ready):
        wave = wave_readiness(
            DAY, (projection, {}, {"cutoff": cutoff}), datetime.fromisoformat(cutoff),
            paths,
        )
        assert wave["ready_classes"] == ([name] if ready else [])
        assert wave["pending_drill_classes"] == ([] if ready else [name])

    verify([legacy], ready=False)
    write_pool_record(pool, DAY, "collection_metrics", {
        "observed_at": f"{DATA_DAY}T17:10:00+08:00",
    }, launch=NATIVE_LAUNCH)
    verify([pool, legacy], ready=False)
    for clock in ("18:05", "17:20"):
        daily = reading(clock)
        record_fixture_originals(legacy.parent, daily)
        write_pool_record(pool, DAY, "board_observations", daily, launch=NATIVE_LAUNCH)
        if clock == "18:05":
            verify([pool, legacy], ready=False)
    fresh = scan("17:22", "16:30", targets)
    record_fixture_originals(legacy.parent, fresh)
    write_pool_record(pool, DAY, "member_observations", fresh, launch=NATIVE_LAUNCH)
    verify([pool, legacy], ready=True)


@pytest.mark.parametrize(("legacy_indicator", "daily_clock", "daily_kind", "ready"), [
    ("green", "17:05", "flashing", False),
    ("flashing_yellow", "16:59", "valid", False),
    ("flashing_yellow", "17:05", "empty", False),
    ("flashing_yellow", "17:05", "no-scope", False),
    ("flashing_yellow", "17:05", "missing-original", False),
    ("flashing_yellow", "17:05", "future-row-date", False),
    ("flashing_yellow", "17:05", "valid", True),
])
def test_wave_requires_newer_qualified_daily_board_to_supersede_legacy(
    tmp_path, legacy_indicator, daily_clock, daily_kind, ready,
):
    from datetime import datetime

    from test_daily_tab_schedule import board, group, record_fixture_originals
    from test_paper_entry import DATA_DAY

    from trend_v3.collection_recovery import write_pool_record
    from trend_v3.market_calendars import builtin_applicability

    service, _, _ = approval_case(tmp_path)
    cutoff = datetime.fromisoformat(f"{DATA_DAY}T18:00+08:00")
    parent = group(
        "A股", market="CN", strength=50,
        data_date=builtin_applicability(DAY)["targets"]["CN"],
    )
    old = f"{DATA_DAY}T17:00:00+08:00"
    legacy = _wave_pool(service, board_observations=[board(
        old[:19], old, [parent], indicator=legacy_indicator,
    ) | {"complete": True}])
    pool = legacy.parent / "pool"
    clock = f"{DATA_DAY}T{daily_clock}:00+08:00"
    indicator = "flashing_yellow" if daily_kind == "flashing" else "green"
    proof = board(clock[:19], clock, [parent], indicator=indicator) | {
        "complete": daily_kind != "flashing",
    }
    if daily_kind == "future-row-date":
        proof["rows"] = [parent | {"row_date": DAY}]
    if daily_kind == "empty":
        proof["rows"] = []
    if daily_kind == "no-scope":
        del proof["page"]
    if daily_kind != "missing-original":
        record_fixture_originals(pool.parent, proof)
    write_pool_record(pool, DAY, "board_observations", proof)
    artifacts = (
        {"board_version": old, "collection": {"parent_board": {"groups": [parent]}}},
        {}, {"cutoff": cutoff.isoformat()},
    )
    result = service.evaluate_wave_readiness(DAY, artifacts, None, cutoff)
    assert result["openings_ready"] is ready


@pytest.mark.parametrize("invalid", ["file", "dangling", "unreadable", "corrupt"])
def test_invalid_daily_pool_refuses_inspection_and_execution(
    tmp_path, monkeypatch, capsys, invalid,
):
    from trend_v3 import paper_approval

    readiness = paper_approval.wave_readiness
    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    initial = case.service.inspect_report(DAY)
    [stock] = [item for item in initial["items"] if item["code"] == "US.ABC"]
    assert case.service.decide(**request_for(stock, initial))["item"]["state"] == (
        "queued_preopen"
    )
    monkeypatch.setattr(paper_approval, "wave_readiness", readiness)
    directory = case.service.evidence / DAY
    for legacy in directory.glob("visual-evidence-pool-*.json"):
        legacy.unlink()
    pool = directory / "pool"
    if invalid == "file":
        test_paper_entry.private_input(directory, "pool", {})
    elif invalid == "dangling":
        pool.symlink_to(directory / "missing")
    else:
        pool.mkdir(mode=0o700)
        if invalid == "unreadable":
            pool.chmod(0o300)
        else:
            test_paper_entry.private_input(pool, "corrupt.json", {})
    try:
        with pytest.raises(ValueError, match="pool"):
            case.service.inspect_report(DAY)
        case.clock.now = test_paper_entry.OPEN
        [outcome] = case.service.dispatch_due_openings(DAY)
        assert outcome["reason"] == "wave_not_ready"
        assert not case.sdk.writes
    finally:
        if invalid == "unreadable":
            pool.chmod(0o700)


@pytest.mark.parametrize("command", ["cycle", "submit"])
def test_cli_rejects_unrelated_waiting_reply_without_skipping_approved_opening(
    tmp_path, monkeypatch, capsys, command,
):
    from datetime import timedelta

    from trend_v3.paper_cli import public_plan
    from trend_v3.paper_store import readonly_store

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    case.wave.classes.append("Short crypto")
    case.service.inspect_report(DAY)
    plan = case.service._current(DAY)[0]
    by_code = {line["code"]: line["item"] for line in plan["lines"]}
    case.clock.now += timedelta(seconds=1)
    test_paper_entry.show_plan(tmp_path, public_plan(plan), case.clock.now)
    case.clock.now += timedelta(seconds=1)
    test_paper_entry.tab_record(
        tmp_path, "user", f"模拟批准 {plan['id']} {by_code['US.ABC']}", case.clock.now,
    )
    assert case.cli("approve", plan["id"]) == 0
    capsys.readouterr()
    case.wave.classes.remove("Short crypto")
    case.clock.now += timedelta(seconds=1)
    test_paper_entry.tab_record(
        tmp_path, "user",
        f"模拟批准 {plan['id']} {by_code['CC.ETHUSDT']}", case.clock.now,
    )
    case.clock.now = test_paper_entry.OPEN
    assert case.cli(command, plan["id"]) == 0
    assert [order["code"] for order in case.sdk.writes] == ["US.ABC"]
    with readonly_store(case.service.database) as store:
        assert store.execute("SELECT item FROM approvals").fetchall() == [
            (by_code["US.ABC"],),
        ]
        assert store.execute("SELECT count(*) FROM replies").fetchone() == (1,)
        assert store.execute("SELECT item, state FROM attempts").fetchall() == [
            (by_code["US.ABC"], "filled"),
        ]


@pytest.mark.parametrize("entrypoint", ["cli", "cli-revision", "inspection"])
def test_initial_wave_lookup_does_not_publish_a_waiting_plan(
    tmp_path, monkeypatch, capsys, entrypoint,
):
    from trend_v3 import paper_approval, paper_cli
    from trend_v3.paper_store import readonly_store

    case = cli_wave_case(tmp_path, monkeypatch, capsys, make_plan=False)
    module = paper_approval if entrypoint == "inspection" else paper_cli
    produce = module.produce

    def lookup(*args, **kwargs):
        result = produce(*args, **kwargs)
        if entrypoint == "cli-revision":
            new_hk_wave_edition(tmp_path, case.service, case.clock.now)
        else:
            case.wave.ready = False
        return result

    monkeypatch.setattr(module, "produce", lookup)
    if entrypoint != "inspection":
        with pytest.raises(SystemExit) as stopped:
            case.cli("plan", "--handoff", "fixture-handoff")
        assert stopped.value.code == 2
        output = capsys.readouterr()
        expected = (
            "daily report revision changed during planning"
            if entrypoint == "cli-revision" else "当前波次"
        )
        assert expected in output.err
        assert output.out == ""
    else:
        pending = case.service.inspect_report(DAY)
        assert pending["wave_ready"] is False
        assert pending["plan_id"] is None and pending["items"] == []
        assert pending["unavailable_reason"] == "等待行情核验"
    with readonly_store(case.service.database) as store:
        if store is not None:
            assert store.execute("SELECT count(*) FROM plans").fetchone() == (0,)


def new_hk_wave_edition(home, service, at):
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
    asset.update(market="HK", currency="HKD", code="00005")
    collection = projection["collection"]
    parent = collection["parent_board"]["groups"][0]
    parent.update(market="HK", row_date=builtin_applicability(DAY)["targets"]["HK"])
    collection["targets"]["HK"] = collection["targets"]["US"]
    collection["target_evidence"]["HK"] = collection["target_evidence"]["US"]
    selection = json.loads(json.dumps(selection).replace("/v02/", "/v03/"))
    selection["revision"] = selection["daily_bridge"]["revision"] = "v03"
    [observation] = selection["daily_bridge"]["observations"]
    observation.update(market="HK", currency="HKD", code="00005")
    directory = service.evidence / DAY / "v03"
    directory.mkdir(mode=0o700)
    native = "bridge-fixture-native.json"
    document = json.loads((source / native).read_bytes())
    [record] = document["data"]
    record.update(asset="HK", tickerSymbol="00005")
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
def test_cli_wave_expansion_refuses_stale_handoff(
    tmp_path, monkeypatch, capsys, change,
):
    from trend_v3 import paper_cli

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    case.wave.classes.append("Short crypto")
    produce = paper_cli.produce

    def lookup(*args, **kwargs):
        result = produce(*args, **kwargs)
        if change == "waiting":
            case.wave.ready = False
        else:
            new_hk_wave_edition(tmp_path, case.service, case.clock.now)
        return result

    monkeypatch.setattr(paper_cli, "produce", lookup)
    with pytest.raises(SystemExit) as stopped:
        case.cli("plan", "--handoff", "fixture-handoff")
    assert stopped.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert (
        "当前波次" if change == "waiting" else "daily report revision changed"
    ) in output.err
    assert not case.sdk.writes


@pytest.mark.parametrize(
    "command", ["approve", "cycle", "retry", "already-approved", "before-send",
                "blocked-class"],
)
def test_cli_waiting_wave_blocks_replies_and_order_submission(
    tmp_path, monkeypatch, capsys, command,
):
    import json
    from datetime import timedelta

    from trend_v3 import paper_cli, paper_entry
    from trend_v3.paper_store import readonly_store

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    [stock] = [line for line in case.plan["lines"] if line["code"] == "US.ABC"]
    shown = paper_cli.public_plan(case.plan)
    case.clock.now += timedelta(seconds=1)
    test_paper_entry.show_plan(tmp_path, shown, case.clock.now)
    case.clock.now += timedelta(seconds=1)
    selection = f"模拟批准 {case.plan['id']} {stock['item']}"
    test_paper_entry.tab_record(tmp_path, "user", selection, case.clock.now)
    plan_id = case.plan["id"]
    if command in {"retry", "already-approved", "before-send"}:
        assert case.cli("approve", plan_id) == 0
        capsys.readouterr()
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
            assert case.cli("submit", plan_id) == 0
        capsys.readouterr()
        case.clock.now += timedelta(seconds=1)
        assert case.cli("reconcile", plan_id) == 0
        [outcome] = json.loads(capsys.readouterr().out)["results"]
        case.clock.now += timedelta(seconds=1)
        test_paper_entry.tab_record(
            tmp_path, "user", outcome["retry_reply"], case.clock.now,
        )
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
    argv = (
        ("submit", plan_id, "--retry-item", stock["item"]) if command == "retry"
        else (
            {"already-approved": "submit", "before-send": "submit",
             "blocked-class": "approve"}.get(command, command),
            plan_id,
        )
    )
    try:
        result = case.cli(*argv)
    except SystemExit as stopped:
        result = stopped.code
    assert result == 2
    assert case.sdk.writes == before
    with readonly_store(case.service.database) as store:
        [count] = store.execute("SELECT count(*) FROM replies").fetchone()
        assert count == reply_count
        if command == "before-send":
            assert store.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
            assert store.execute("SELECT count(*) FROM decisions").fetchone() == (0,)
    output = capsys.readouterr()
    assert "wave_not_ready" in output.out or "当前波次" in output.err
    if command == "before-send":
        [dispatch, _status] = map(json.loads, output.out.splitlines())
        [outcome] = dispatch["results"]
        assert (outcome["code"], outcome["reason"]) == ("US.ABC", "wave_not_ready")


def test_cli_waiting_wave_still_allows_original_tab_withdrawal(
    tmp_path, monkeypatch, capsys,
):
    from datetime import timedelta

    from trend_v3 import paper_cli
    from trend_v3.paper_store import readonly_store

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    plan_id = case.plan["id"]
    case.clock.now += timedelta(seconds=1)
    test_paper_entry.show_plan(
        tmp_path, paper_cli.public_plan(case.plan), case.clock.now,
    )
    case.clock.now += timedelta(seconds=1)
    test_paper_entry.tab_record(tmp_path, "user", "只确认第1项", case.clock.now)
    assert case.cli("approve", plan_id) == 0
    case.wave.ready = False
    case.clock.now += timedelta(seconds=1)
    test_paper_entry.tab_record(
        tmp_path, "user", f"模拟撤回 {plan_id} 全部", case.clock.now,
    )
    assert case.cli("approve", plan_id) == 0
    assert not case.sdk.writes
    with readonly_store(case.service.database) as store:
        assert store.execute(
            "SELECT DISTINCT quantity FROM approvals WHERE plan=?", (plan_id,),
        ).fetchall() == [("0",)]


def test_inspection_plans_new_revision_before_sending_feishu_card(
    tmp_path, monkeypatch, capsys,
):
    import json

    from test_interactive_notify import FeishuHTTP, make_notifier

    from trend_v3 import paper_approval
    from trend_v3.paper_futu import FutuPaperBroker

    case = cli_wave_case(tmp_path, monkeypatch, capsys, at=NOW.replace(hour=10))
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


def test_cli_wave_retry_preserves_concurrent_expansion(tmp_path, monkeypatch, capsys):
    import json

    from trend_v3 import paper_cli
    from trend_v3.paper_store import readonly_store

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    case.wave.classes.append("Short crypto")
    produce = paper_cli.produce
    lookups = []

    def lookup(*args, **kwargs):
        result = produce(*args, **kwargs)
        if not lookups:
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
        else:
            lookups.append(None)
        return result

    monkeypatch.setattr(paper_cli, "produce", lookup)
    assert case.cli("plan", "--handoff", "fixture-handoff") == 0
    returned = json.loads(capsys.readouterr().out)
    assert returned["id"] == lookups[0]
    [stock] = [line for line in returned["lines"] if line["code"] == "US.ABC"]
    assert stock["reference_price"] == "20"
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
    assert service.decide(**request_for(stock, initial))["item"]["state"] == (
        "queued_preopen"
    )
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
    with service._live(service._scope(DAY), DAY) as entry:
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

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    initial = case.service.inspect_report(DAY)
    stock = next(item for item in initial["items"] if item["code"] == "US.ABC")
    assert case.service.decide(**request_for(stock, initial))["item"]["state"] == (
        "queued_preopen"
    )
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

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    service = case.service
    initial = service.inspect_report(DAY)
    stock = next(item for item in initial["items"] if item["code"] == "US.ABC")
    assert service.decide(**request_for(stock, initial))["item"]["state"] == (
        "queued_preopen"
    )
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


def test_preopen_click_crossing_open_wakes_dispatch_after_wave_skip(
    tmp_path, monkeypatch, capsys,
):
    from datetime import timedelta

    from trend_v3.paper_entry import PaperEntry
    from trend_v3.paper_store import readonly_store

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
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
    assert result["item"]["state"] == "queued_preopen"
    assert not case.sdk.writes
    assert service.wake_event.is_set()
    with readonly_store(service.database) as store:
        assert store.execute("SELECT count(*) FROM attempts").fetchone() == (0,)
        assert store.execute("SELECT count(*) FROM decisions").fetchone() == (0,)
    case.wave.ready = True
    case.clock.now = opens + timedelta(seconds=1)
    [sent] = service.dispatch_due_openings(DAY)
    assert sent["state"] == "filled"
    assert [order["code"] for order in case.sdk.writes] == ["US.ABC"]


def test_late_wave_preflight_records_known_unsent_receipt(
    tmp_path, monkeypatch, capsys,
):
    from datetime import timedelta

    from test_paper_crypto_exec import binance_writes

    from trend_v3 import paper_approval, paper_entry
    from trend_v3.paper_store import readonly_store

    case = cli_wave_case(tmp_path, monkeypatch, capsys, at=NOW, make_plan=False)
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


@pytest.mark.parametrize("entrypoint", ["cli-handoff", "first-inspection"])
def test_planning_returns_new_ready_edition_on_first_call(
    tmp_path, monkeypatch, capsys, entrypoint,
):
    import json

    from trend_v3 import paper_approval, paper_cli
    from trend_v3.paper_futu import FutuPaperBroker
    from trend_v3.paper_store import readonly_store

    cli = entrypoint == "cli-handoff"
    case = cli_wave_case(
        tmp_path, monkeypatch, capsys, at=NOW.replace(hour=10), make_plan=cli,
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

    if cli:
        publish_new_edition()
        monkeypatch.setattr(case.service, "broker_factory", hk_broker)
    module = paper_cli if cli else paper_approval
    produce = module.produce
    lookups = []

    def lookup(*args, **kwargs):
        result = produce(*args, **kwargs)
        lookups.append(args[2]["revision"])
        if len(lookups) == 1:
            if cli:
                case.wave.classes.append("Short crypto")
            else:
                publish_new_edition()
                monkeypatch.setattr(case.service, "broker_factory", hk_broker)
        return result

    monkeypatch.setattr(module, "produce", lookup)
    if cli:
        assert case.cli("plan", "--handoff", "fixture-handoff") == 0
        output = json.loads(capsys.readouterr().out)
        assert output["report_version"] == "v03"
        assert output["approve_all"] == "确认全部"
        assert [line["code"] for line in output["lines"]] == ["HK.00005"]
        assert lookups == ["v03", "v03"]
    else:
        viewed = case.service.inspect_report(DAY)
        assert viewed["revision"] == "v03"
        assert viewed["plan_id"] and not viewed.get("unavailable_reason")
        [item] = viewed["items"]
        assert item["code"] == "HK.00005" and item["state"] == "actionable"
        assert item["approve_token"] and item["deny_token"]
        assert lookups == ["v02", "v03"]
    with readonly_store(case.service.database) as store:
        revisions = sorted(
            json.loads(body)["report_version"]
            for (body,) in store.execute("SELECT body FROM plans")
        )
        assert revisions == (["v02", "v03"] if cli else ["v03"])


@pytest.mark.parametrize("wave_changes_again", [False, True])
def test_cli_expands_when_class_unlocks_after_plan_commit(
    tmp_path, monkeypatch, capsys, wave_changes_again,
):
    import json

    from trend_v3.paper_entry import PaperEntry
    from trend_v3.paper_store import readonly_store

    case = cli_wave_case(tmp_path, monkeypatch, capsys, make_plan=False)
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
    assert case.cli("plan", "--handoff", "fixture-handoff") == 0
    output = json.loads(capsys.readouterr().out)
    assert {line["code"] for line in output["lines"]} == {
        "US.ABC", "CC.BTCUSDT", "CC.ETHUSDT",
    }
    first, expanded = committed
    assert first != expanded and output["id"] == expanded
    assert output["approve_all"] == "确认全部"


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

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    service = case.service
    initial = service.inspect_report(DAY)
    stock = next(item for item in initial["items"] if item["code"] == "US.ABC")
    assert service.decide(**request_for(stock, initial))["item"]["state"] == (
        "queued_preopen"
    )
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


def test_cli_checks_current_plan_after_final_wave_read(tmp_path, monkeypatch, capsys):
    import json

    from trend_v3 import paper_cli
    from trend_v3.paper_entry import PaperEntry

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    initial = case.service.inspect_report(DAY)
    stock = next(item for item in initial["items"] if item["code"] == "US.ABC")
    assert case.service.decide(**request_for(stock, initial))["item"]["state"] == (
        "queued_preopen"
    )
    case.wave.classes.append("Short crypto")
    case.clock.now = test_paper_entry.OPEN
    expand = PaperEntry.expand_plan
    latest_report = paper_cli.latest_report
    final_read = False
    fired = False
    replacement = None

    def expand_then_read(entry, *args, **kwargs):
        nonlocal final_read
        plan = expand(entry, *args, **kwargs)
        if not fired:
            assert plan["id"] == initial["plan_id"]
            final_read = True
        return plan

    def read_during_concurrent_expansion(*args, **kwargs):
        nonlocal final_read, fired, replacement
        artifacts = latest_report(*args, **kwargs)
        if final_read:
            final_read = False
            fired = True
            assert kwargs["source_only"]
            [fill] = case.service.dispatch_due_openings(DAY)
            assert fill["state"] == "filled"
            replacement = case.service.inspect_report(DAY)
            assert replacement["plan_id"] != initial["plan_id"]
            assert {row["code"] for row in replacement["items"]} >= {"CC.ETHUSDT"}
        return artifacts

    monkeypatch.setattr(PaperEntry, "expand_plan", expand_then_read)
    monkeypatch.setattr(paper_cli, "latest_report", read_during_concurrent_expansion)
    assert case.cli("plan", "--handoff", "fixture-handoff") == 0
    returned = json.loads(capsys.readouterr().out)
    assert replacement is not None and returned["id"] == replacement["plan_id"]
    assert {line["code"] for line in returned["lines"]} >= {"CC.ETHUSDT"}
    assert returned["approve_all"] == "确认全部"
    assert [order["code"] for order in case.sdk.writes] == ["US.ABC"]


@pytest.mark.parametrize("change", ["same-edition", "new-edition"])
def test_cached_cli_handoff_revalidates_plan_after_wave_read(
    tmp_path, monkeypatch, capsys, change,
):
    import json

    from trend_v3 import paper_approval, paper_cli

    case = cli_wave_case(tmp_path, monkeypatch, capsys, make_plan=False)
    case.wave.classes[:] = ["Unselected class"]
    initial = case.service.inspect_report(DAY)
    saved = case.service._current(DAY)[0]
    assert saved["id"] == initial["plan_id"] and saved["lines"] == []
    readiness = paper_approval.wave_readiness
    changed = False
    replacement_id = None

    def read_during_change(*args, **kwargs):
        nonlocal changed, replacement_id
        result = readiness(*args, **kwargs)
        if not changed:
            changed = True
            if change == "same-edition":
                case.wave.classes.append("Verified board group")
                replacement = case.service.inspect_report(DAY)
                replacement_id = replacement["plan_id"]
                assert replacement_id != saved["id"]
                assert {item["code"] for item in replacement["items"]} >= {"US.ABC"}
            else:
                new_hk_wave_edition(tmp_path, case.service, case.clock.now)
        return result

    def unexpected_broker(*args, **kwargs):
        pytest.fail("the cached handoff should not open a broker")

    monkeypatch.setattr(paper_approval, "wave_readiness", read_during_change)
    monkeypatch.setattr(paper_cli, "build_broker", unexpected_broker)
    if change == "same-edition":
        assert case.cli("plan", "--handoff", "fixture-handoff") == 0
        output = json.loads(capsys.readouterr().out)
        assert output["id"] == replacement_id
        current = case.service._current(DAY)[0]
        codes = {line["code"] for line in output["lines"]}
        assert {"US.ABC", "CC.BTCUSDT"} <= codes
        assert codes == {line["code"] for line in current["lines"]}
    else:
        with pytest.raises(SystemExit) as stopped:
            case.cli("plan", "--handoff", "fixture-handoff")
        assert stopped.value.code == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "daily report revision changed during planning" in captured.err


@pytest.mark.parametrize("wave_change", ["waiting", "unlock"])
def test_cached_cli_rechecks_wave_after_source_verification(
    tmp_path, monkeypatch, capsys, wave_change,
):
    import json

    from trend_v3 import paper_cli

    case = cli_wave_case(tmp_path, monkeypatch, capsys)
    plan_id = case.plan["id"]
    assert {line["code"] for line in case.plan["lines"]} == {"US.ABC", "CC.BTCUSDT"}
    read_latest = paper_cli.latest_report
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

    monkeypatch.setattr(paper_cli, "latest_report", change_during_source_read)
    if wave_change == "waiting":
        with pytest.raises(SystemExit) as stopped:
            case.cli("plan", "--handoff", "fixture-handoff")
        assert stopped.value.code == 2
        captured = capsys.readouterr()
        assert captured.out == "" and "当前波次" in captured.err
        assert case.service._current(DAY)[0]["id"] == plan_id
    else:
        assert case.cli("plan", "--handoff", "fixture-handoff") == 0
        result = json.loads(capsys.readouterr().out)
        assert result["id"] != plan_id
        assert {line["code"] for line in result["lines"]} == {
            "US.ABC", "CC.BTCUSDT", "CC.ETHUSDT",
        }
    assert changed and not case.sdk.writes
