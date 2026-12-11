"""Offline contracts for interactive approvals over retained report evidence."""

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
