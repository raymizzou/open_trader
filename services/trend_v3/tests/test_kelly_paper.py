"""Replay synthetic broker documents against the normal paper execution store."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256

import pytest
from test_paper_entry import (
    BRIDGE_SCHEMA,
    BRIDGE_SELECTION,
    DATA_DAY,
    DAY,
    OPEN,
    PREOPEN,
    PRIVATE_RELEASE,
    RELEASE,
    Broker,
    PlanningOpenD,
    approval,
    daily_files,
    frozen_bridge,
    offline_reply,
    report,
    retry_reply,
    session,
    update_selection,
)

from trend_v3 import paper_entry
from trend_v3.kelly_ledger import Fill, KellyLedger, RoundIdentity
from trend_v3.paper_entry import PaperEntry, fingerprint
from trend_v3.paper_futu import FutuPaperBroker

ACCOUNT = FutuPaperBroker.account_identity({"id": 1234, "trade_market": "US"})


class ReceiptBroker(Broker):
    def __init__(self):
        super().__init__()
        self.accounts["paper-us"]["identity"] = ACCOUNT
        self.accounts["paper-us"]["net_value"] = "200000"

    def account_scope(self):
        return {
            "paper-us": {
                "identity": ACCOUNT,
                "category": "securities",
                "market": "US",
                "currency": "USD",
                "multipliers": {},
            }
        }


class Replay:
    def __init__(
        self,
        tmp_path,
        filled=0,
        *,
        submit=True,
        holdings="active",
        ambiguous=False,
        hidden=False,
        late=None,
        conflicting_bridge=False,
        net_value="200000",
    ):
        self.folder = tmp_path.resolve() / "private"
        self.folder.mkdir(mode=0o700, parents=True)
        self.execution = self.folder / "state.sqlite3"
        self.ledger = self.folder / "kelly.sqlite"
        self.package = self.folder / "receipt.json"
        self.document = self.folder / "fixture-broker-export.csv"
        self.document.write_bytes(
            b"synthetic offline fixture, see normalized test values\n"
        )
        self.document.chmod(0o600)
        self.proof = {
            "file": self.document.name,
            "sha256": sha256(self.document.read_bytes()).hexdigest(),
        }
        self.broker = ReceiptBroker()
        self.broker.accounts["paper-us"]["net_value"] = net_value
        self.service = PaperEntry(
            self.execution,
            self.broker,
            session(),
            verify_reply=offline_reply,
        )
        projection, facts = report("FIXTURE" if submit else "UNROUTED")
        if not submit:
            facts["instruments"].clear()
        if ambiguous:
            group = deepcopy(projection["long"][0])
            group.update(name="Second verified group", seat=2)
            projection["long"].append(group)
            evidence = projection["collection"]["evidence"]
            for field in ("coverage", "board_strength"):
                evidence[f"/long/1/{field}"] = evidence[f"/long/0/{field}"] | {
                    "identity": group["name"]
                }
        projection["cutoff"] = PREOPEN.isoformat()
        projection["collection"]["parent_board"] = {
            "state": "verified",
            "complete": True,
            "source": "synthetic independent board",
            "data_date": DATA_DAY,
            "version": "v1",
            "row_count": 2,
            "observed_at": PREOPEN.isoformat(),
            "groups": [
                {"name": "Verified board group", "strength": 85},
                {"name": "Empty class", "strength": 60},
            ],
        }
        root, _, _ = daily_files(self.folder, projection)
        self.root = root
        self.revision = root / "reports/_evidence" / DAY / "v02"
        info = json.loads((self.revision / "report-verification.json").read_bytes())
        if hidden:
            public = deepcopy(projection)
            public["selection_mode"] = "threshold-v1"
            public["long"] = []
            evidence = public["collection"]["evidence"]
            for key in list(evidence):
                if key.startswith("/long/"):
                    del evidence[key]
            selection = json.loads(
                (self.revision / "selection-evidence.json").read_bytes()
            )
            public_raw = json.dumps(public).encode()
            projection_digest = sha256(public_raw).hexdigest()
            selection.update(
                schema="trend-v3-paper-evidence/v1",
                revision="v02",
                source={"commit": RELEASE},
                cutoff=projection["cutoff"],
                projection_sha256=projection_digest,
                paper_projection=projection | {"revision": "v02"},
            )
            selection_raw = json.dumps(selection).encode()
            (self.revision / "reader-projection.json").write_bytes(public_raw)
            (self.revision / "selection-evidence.json").write_bytes(selection_raw)
            info.update(
                projection_sha256=projection_digest,
                selection_sha256=sha256(selection_raw).hexdigest(),
            )
            (self.revision / "report-verification.json").write_text(json.dumps(info))
        if conflicting_bridge:
            # Freeze a valid legacy candidate alongside explicit new-source conflict.
            # Keeping legacy eligibility true makes unsafe fallback observable.
            selection = json.loads(
                (self.revision / "selection-evidence.json").read_bytes()
            )
            scope = {key: info[key] for key in (
                "report_date", "revision", "source", "cutoff", "projection_sha256",
            )}
            sources = []
            for index, temperature in enumerate(("热", "温")):
                native = self.revision / f"conflicting-original-{index}.json"
                native.write_text(json.dumps({"data": [{
                    "tmId": "FIXTURE", "tickerSymbol": "FIXTURE", "asset": "US",
                    "asOfDate": DATA_DAY, "trendTemperatureCurr": temperature,
                    "tickerLabels": ["温转热"],
                }]}))
                native.chmod(0o600)
                sources.append({
                    "path": f"{DAY}/v02/{native.name}",
                    "sha256": sha256(native.read_bytes()).hexdigest(),
                })
            selection.update(schema=BRIDGE_SELECTION, **scope, daily_bridge={
                "schema": BRIDGE_SCHEMA, **scope, "private_version": PRIVATE_RELEASE,
                "observations": [{
                    "projection_path": "/long/0/direct/0", "identity": "FIXTURE",
                    "code": "FIXTURE", "name": "FIXTURE", "market": "US",
                    "instrument_type": "stock", "currency": "USD",
                    "direction": "long", "group": "Verified board group",
                    "section": "大类直属", "target_day": DATA_DAY,
                    "actual_day": DATA_DAY, "state": "conflict", "removed": False,
                    "report_action": "none", "missing_fields": [], "facts": {},
                    "sources": sources,
                }],
            })
            update_selection(self.revision, selection)
            info = json.loads((self.revision / "report-verification.json").read_bytes())
        self.digest = sha256(
            (info["projection_sha256"] + info["selection_sha256"]).encode()
        ).hexdigest()
        self.plan = self.service.plan(
            projection,
            facts
            | {
                "daily_evidence_hash": self.digest,
                "report_version": "v02",
                "report_revision": 2,
            },
            now=PREOPEN,
        )
        if submit:
            if late is None:
                assert self.service.approve(
                    self.plan["id"], approval(self.plan), now=PREOPEN
                )
                dispatch = {"now": OPEN}
            else:
                reply = approval(
                    self.plan,
                    late,
                    event_id="late-fixture-reply",
                    late_timing_disclosed=True,
                )
                assert self.service.approve(self.plan["id"], reply, now=late)
                dispatch = {"now": late + timedelta(seconds=1), "late_reply": reply}
            self.broker.reply = {
                "state": holdings,
                "id": "fixture-open-order",
                "filled": filled,
                "filled_notional": str(filled * 10),
            }
            self.service.submit(self.plan["id"], **dispatch)
            with closing(sqlite3.connect(self.execution)) as db:
                (self.token,) = db.execute("SELECT token FROM attempts").fetchone()

    def cli(self, command, *extra, success=True, ledger=None):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "trend_v3.kelly_paper",
                command,
                "--execution-db",
                str(self.execution),
                "--ledger",
                str(ledger or self.ledger),
                "--root",
                str(self.root),
                "--date",
                DAY,
                "--revision",
                "v02",
                "--release",
                RELEASE,
                *extra,
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if success:
            assert result.returncode == 0, result.stderr
            return json.loads(result.stdout)
        assert result.returncode == 1, result
        assert not result.stdout
        return result.stderr

    def sync(self, orders, *, settlements=(), success=True, **options):
        def document(row, key, **facts):
            name = self.folder / (
                "proof-" + sha256((key + row[key]).encode()).hexdigest() + ".json"
            )
            record = {
                k: v
                for k, v in row.items()
                if k
                not in {
                    "proof",
                    "source",
                    "attempt",
                    "opening_order_id",
                }
            }
            record.update(facts)
            group = "orders" if key == "order_id" else "settlements"
            record[key] = row[key]
            name.write_text(
                json.dumps(
                    {
                        "schema": "trend-v3-kelly-document-v1",
                        "source": row.get("source", "broker_export"),
                        "original": row.get("proof", self.proof),
                        group: [record],
                    }
                )
            )
            name.chmod(0o600)
            binding = {
                key: row[key],
                "proof": {
                    "file": name.name,
                    "sha256": sha256(name.read_bytes()).hexdigest(),
                },
            }
            if group == "orders":
                binding.update(
                    {k: row[k] for k in ("attempt", "opening_order_id") if k in row}
                )
            return binding

        self.package.write_text(
            json.dumps(
                {
                    "schema": "trend-v3-kelly-receipts-v1",
                    "orders": [document(row, "order_id") for row in orders],
                    "settlements": [
                        document(
                            row,
                            "opening_order_id",
                            broker="Futu",
                            environment="SIMULATE",
                            account_id=getattr(self, "account_id", "1234"),
                            account_market="US",
                        )
                        for row in settlements
                    ],
                }
            )
        )
        self.package.chmod(0o600)
        return self.cli(
            "sync", "--receipts", str(self.package), success=success, **options
        )

    def sql(self, query):
        with closing(sqlite3.connect(self.ledger)) as db:
            return db.execute(query).fetchall()


def test_acknowledged_order_without_fills(tmp_path):
    case = Replay(tmp_path)
    before = case.execution.read_bytes()
    case.cli("init")
    audit = case.cli("inspect")
    assert audit["execution"]["accepted"] == 1
    assert audit["execution"]["accepted_without_fills"] == 1
    assert audit["kelly"]["confirmed_samples"] == 0
    assert case.cli("sync")["kelly"]["rounds"] == 0
    assert case.execution.read_bytes() == before
    assert case.sql("SELECT COUNT(*) FROM trade_events") == [(0,)]

    empty = Replay(tmp_path / "empty", submit=False)
    empty.cli("init")
    result = empty.cli("sync")
    assert result["execution"]["plans"] == 1
    assert result["execution"]["accepted"] == 0
    assert result["kelly"]["confirmed_samples"] == 0
    catalog = empty.cli("catalog")
    assert catalog["fabricated"] is False
    assert catalog["groups"] == ["Verified board group", "Empty class"]
    assert catalog["fixed_scope"] == {
        "environment": "SIMULATE",
        "rule": f"{DAY}/v02/{empty.digest}",
        "period": DAY[:7],
    }


def deal(id_, at, qty, price):
    return {"deal_id": id_, "executed_at": at, "quantity": qty, "price": str(price)}


def order(id_, side, qty, filled, notional, deals, **binding):
    return {
        "broker": "Futu",
        "environment": "SIMULATE",
        "account_id": "1234",
        "account_market": "US",
        "order_id": id_,
        "code": "US.FIXTURE",
        "product": "stock",
        "currency": "USD",
        "side": side,
        "order_quantity": qty,
        "state": "filled" if qty == filled else "active",
        "filled_quantity": filled,
        "filled_notional": str(notional),
        "deals": deals,
        **binding,
    }


OPEN_ID = "fixture-open-order"
OPEN_TIME = OPEN.isoformat()
ADD_TIME = OPEN.replace(minute=31).isoformat()
REDUCE_TIME = OPEN.replace(minute=32).isoformat()
CLOSE_TIME = OPEN.replace(minute=33).isoformat()
FEE_TIME = OPEN.replace(minute=34).isoformat()


def opening(case, filled=100, deals=None, **overrides):
    return (
        order(
            OPEN_ID,
            "buy",
            case.plan["lines"][0]["quantity"],
            filled,
            10 * filled,
            [deal("open-deal", OPEN_TIME, 100, 10)] if deals is None else deals,
            attempt=case.token,
        )
        | overrides
    )


def position_action(id_, side, qty, price, at, before, after):
    return order(
        id_,
        side,
        qty,
        qty,
        qty * price,
        [deal(id_ + "-deal", at, qty, price)],
        opening_order_id=OPEN_ID,
        position_before=before,
        position_after=after,
    )


class BridgeReplay(Replay):
    """Replay the frozen bridge with signed approval and an offline Futu SDK."""

    def __init__(self, tmp_path, monkeypatch):
        submitted_before_session = OPEN.replace(hour=0, minute=5) - timedelta(hours=13)
        self.folder = tmp_path.resolve() / "private"
        self.folder.mkdir(mode=0o700, parents=True)
        self.root, _, now, self.revision, _ = frozen_bridge(
            self.folder, [("FIXTURE", "US", "qualified")], late=True,
            cutoff_at=submitted_before_session,
        )
        # Retain a complete synthetic reader board so normal catalog/preview
        # consumers can replay this same frozen scenario without patched metadata.
        projection_path = self.revision / "reader-projection.json"
        projection = json.loads(projection_path.read_bytes())
        projection.update(board_date=DAY, board_version=DAY)
        projection["collection"]["targets"]["BOARD"] = DAY
        projection["collection"]["parent_board"] = {
            "state": "verified", "complete": True, "source": "synthetic board",
            "data_date": DAY, "version": DAY, "row_count": 2,
            "observed_at": now.isoformat(), "groups": [
                {"name": "Verified board group", "strength": 87,
                 "row_date": DATA_DAY, "indicator": "green"},
                {"name": "Empty class", "strength": 60},
            ],
        }
        projection_path.write_text(json.dumps(projection))
        digest = sha256(projection_path.read_bytes()).hexdigest()
        info_path = self.revision / "report-verification.json"
        info = json.loads(info_path.read_bytes())
        info["projection_sha256"] = digest
        info_path.write_text(json.dumps(info))
        selection = json.loads((self.revision / "selection-evidence.json").read_bytes())
        selection["projection_sha256"] = digest
        selection["daily_bridge"]["projection_sha256"] = digest
        update_selection(self.revision, selection)
        self.execution = self.root / "reports/_evidence/.paper-entry/state.sqlite3"
        self.ledger = self.folder / "kelly.sqlite"
        self.package = self.folder / "receipt.json"
        self.document = self.folder / "fixture-broker-export.csv"
        self.document.write_bytes(b"synthetic offline three-order receipt fixture\n")
        self.document.chmod(0o600)
        self.proof = {
            "file": self.document.name,
            "sha256": sha256(self.document.read_bytes()).hexdigest(),
        }
        self.account_id = "42"
        sdk = PlanningOpenD()

        def funds(**params):
            return sdk.query("funds", params, [{
                "currency": "USD", "total_assets": "300000",
                "available_funds": "300000",
            }])

        monkeypatch.setattr(sdk, "accinfo_query", funds)
        from types import SimpleNamespace

        from test_paper_approval import request_for
        from test_paper_entry import paper_settings

        from trend_v3.paper_approval import (
            ActionSigner,
            ApprovalConfig,
            ApprovalService,
        )

        clock = SimpleNamespace(at=now)
        service = ApprovalService(
            ApprovalConfig(home=self.folder, data_root=self.root, release_pin=RELEASE),
            ActionSigner(b"kelly-fixture-signing-key" * 2),
            broker_factory=lambda: FutuPaperBroker(
                paper_settings(), sdk=sdk, clock=lambda: clock.at,
            ),
            clock=lambda: clock.at,
        )
        inspection = service.inspect_report(DAY)
        self.plan = service._current(DAY)[0]
        assert self.plan["lines"][0]["approved_fraction"] == "0.02"
        [stock] = inspection["items"]
        request = request_for(stock, inspection)
        given = service.decide(**request)["item"]
        assert (given["state"], given["quantity"]) == ("active", 300)
        assert service.decide(**request)["idempotent"]
        (submitted,) = sdk.writes
        assert submitted["qty"] == 300
        assert clock.at.date() < OPEN.date()
        clock.at = OPEN + timedelta(seconds=1)
        sdk.snapshot_time = f"{DAY} 09:30:00"
        assert service.dispatch_due_openings(DAY) == []
        sdk.history = [submitted | {
            "order_id": "paper-a", "order_status": "FILLED_ALL",
            "dealt_qty": 300, "dealt_avg_price": "10",
        }]
        history_ranges = []

        def by_submission_date(*, start, end, **params):
            history_ranges.append((start, end))
            placed = submitted_before_session.date().isoformat()
            return sdk.query(
                "history", params, sdk.history if start <= placed <= end else []
            )

        monkeypatch.setattr(sdk, "history_order_list_query", by_submission_date)
        sdk.positions = [{
            "acc_id": 42, "code": "US.FIXTURE", "currency": "USD",
            "qty": 300, "can_sell_qty": 300, "market_val": "3000",
            "nominal_price": "10", "cost_price": "10", "cost_price_valid": True,
        }]
        clock.at += timedelta(seconds=1)
        assert service.reconcile_active_orders(DAY)
        assert history_ranges == [(submitted_before_session.date().isoformat(), DAY)]
        assert len(sdk.writes) == 1
        view = service.inspect_report(DAY)
        [settled] = view["items"]
        assert settled["state"] == "filled" and settled["filled"] == "300"
        with closing(sqlite3.connect(self.execution)) as db:
            (self.token,) = db.execute("SELECT token FROM attempts").fetchone()
        info = json.loads((self.revision / "report-verification.json").read_bytes())
        self.digest = sha256(
            (info["projection_sha256"] + info["selection_sha256"]).encode()
        ).hexdigest()
        self.opened = order(
            "paper-a", "buy", 300, 300, "3000",
            [deal("bridge-buy", clock.at.isoformat(), 300, "10")],
            attempt=self.token, account_id="42",
        )


def test_bridge_opening_receipt_is_visible_before_any_exit(tmp_path, monkeypatch):
    case = BridgeReplay(tmp_path, monkeypatch)
    projection = json.loads((case.revision / "reader-projection.json").read_bytes())
    selection = json.loads((case.revision / "selection-evidence.json").read_bytes())
    assert projection["long"][0]["direct"][0]["watch_eligible"] is False
    assert selection["instruments"][0]["selected_new_position"] is False
    assert len(selection["daily_bridge"]["observations"]) == 1
    assert len(selection["daily_bridge"]["observations"][0]["sources"]) == 1
    with closing(sqlite3.connect(case.execution)) as db:
        (body,) = db.execute("SELECT body FROM plans").fetchone()
    assert json.loads(body)["lines"][0]["observation_paths"] == ["/long/0/direct/0"]
    before = case.execution.read_bytes()
    catalog = case.cli("catalog")
    assert catalog["groups"] == ["Verified board group", "Empty class"]
    assert catalog["fixed_scope"] == {
        "environment": "SIMULATE", "rule": f"{DAY}/v02/{case.digest}",
        "period": DAY[:7],
    }
    case.cli("init")
    assert case.sync([case.opened])["kelly"] == {
        "rounds": 1, "open_rounds": 1, "closed_pending_costs": 0,
        "confirmed_samples": 0,
    }
    assert case.cli("inspect")["kelly"]["confirmed_samples"] == 0
    assert case.sql(
        "SELECT source_group, report_ref, closed_at, net_pnl FROM rounds"
    ) == [
        ("Verified board group", f"{DAY}/v02/{case.digest}", None, None),
    ]
    assert case.sql("SELECT event_type, quantity, notional FROM trade_events") == [
        ("buy", "300", "3000"),
    ]
    assert case.execution.read_bytes() == before


def test_bridge_opening_receipt_rejects_conflicting_source(tmp_path):
    legacy = Replay(tmp_path / "legacy-control", 100)
    legacy.cli("init")
    assert legacy.sync([opening(legacy)])["kelly"]["open_rounds"] == 1

    case = Replay(tmp_path / "conflict", 100, conflicting_bridge=True)
    projection = json.loads((case.revision / "reader-projection.json").read_bytes())
    selection = json.loads((case.revision / "selection-evidence.json").read_bytes())
    assert projection["long"][0]["direct"][0]["watch_eligible"] is True
    assert selection["instruments"][0]["selected_new_position"] is True
    assert selection["daily_bridge"]["observations"][0]["state"] == "conflict"
    assert len(selection["daily_bridge"]["observations"][0]["sources"]) == 2
    before = case.execution.read_bytes()
    case.cli("init")
    case.sync([opening(case)], success=False)
    assert case.cli("inspect")["kelly"] == {
        "rounds": 0, "open_rounds": 0, "closed_pending_costs": 0,
        "confirmed_samples": 0,
    }
    assert case.sql("SELECT COUNT(*) FROM trade_events") == [(0,)]
    assert case.execution.read_bytes() == before


def test_two_supplementary_sales_settle_one_bridge_round(tmp_path, monkeypatch):
    case = BridgeReplay(tmp_path, monkeypatch)
    partial = order(
        "bridge-partial", "sell", 100, 100, "1100",
        [deal("bridge-partial-deal", REDUCE_TIME, 100, "11")],
        account_id="42", opening_order_id="paper-a",
        position_before=300, position_after=200,
    )
    close = order(
        "bridge-close", "sell", 200, 200, "1902",
        [deal("bridge-close-deal", CLOSE_TIME, 200, "9.51")],
        account_id="42", opening_order_id="paper-a",
        position_before=200, position_after=0,
    )
    originals = {path: path.read_bytes() for path in (
        case.execution, case.document,
        *(case.revision / name for name in (
            "reader-projection.json", "selection-evidence.json",
            "report-verification.json", "bridge-fixture-native.json",
        )),
    )}
    case.cli("init")
    round_id = None
    for orders, remaining, closed, expected_events in (
        ([case.opened], 300, None, 1),
        ([case.opened, partial], 200, None, 2),
        ([case.opened, partial, close], 0, "2026-11-24T14:33:00.000000+00:00", 3),
    ):
        assert len({row["order_id"] for row in orders}) == expected_events
        assert case.sync(orders)["kelly"] == {
            "rounds": 1, "open_rounds": int(closed is None),
            "closed_pending_costs": int(closed is not None), "confirmed_samples": 0,
        }
        assert case.cli("inspect")["kelly"]["confirmed_samples"] == 0
        [(current_id, group, report_ref, closed_at, net)] = case.sql(
            "SELECT round_id, source_group, report_ref, closed_at, net_pnl FROM rounds"
        )
        if round_id is None:
            round_id = current_id
        assert current_id == round_id
        assert (group, report_ref, closed_at, net) == (
            "Verified board group", f"{DAY}/v02/{case.digest}", closed, None,
        )
        assert case.sql("""
            SELECT COUNT(*), SUM(CASE WHEN event_type='buy'
                THEN CAST(quantity AS INTEGER) ELSE -CAST(quantity AS INTEGER) END)
            FROM trade_events WHERE event_type IN ('buy','sell')
        """) == [(expected_events, remaining)]

    assert case.sql("""
        SELECT event_type, quantity, notional FROM trade_events ORDER BY occurred_at
    """) == [("buy", "300", "3000"), ("sell", "100", "1100"),
               ("sell", "200", "1902")]
    settlement = {
        "opening_order_id": "paper-a", "currency": "USD", "confirmed_at": FEE_TIME,
        "fees": {"paper-a": "2", "bridge-partial": "1", "bridge-close": "2"},
    }
    # Missing even one order's fee must roll back, keeping the gross +2 uncounted.
    case.sync(orders, settlements=[settlement | {
        "fees": {"paper-a": "2", "bridge-partial": "1"},
    }], success=False)
    assert case.cli("inspect")["kelly"]["confirmed_samples"] == 0
    assert case.sql("SELECT net_pnl FROM rounds") == [(None,)]
    assert case.sql("SELECT COUNT(*) FROM trade_events") == [(3,)]
    assert case.sync(orders, settlements=[settlement])["kelly"] == {
        "rounds": 1, "open_rounds": 0, "closed_pending_costs": 0,
        "confirmed_samples": 1,
    }
    assert case.sql("SELECT net_pnl, return_base FROM rounds") == [("-3", "3000")]
    [(net, base)] = case.sql("SELECT net_pnl, return_base FROM rounds")
    assert Decimal(net) / Decimal(base) * 100 == Decimal("-0.10")
    assert case.sql("""
        SELECT COUNT(*), COUNT(*) FILTER (WHERE CAST(net_pnl AS REAL)>0)
        FROM rounds WHERE net_pnl IS NOT NULL
    """) == [(1, 0)]
    assert case.sql("""
        SELECT event_type, cash_adjustment FROM trade_events
        WHERE event_type IN ('adjustment','settle') ORDER BY event_type
    """) == [("adjustment", "-5"), ("settle", None)]
    # Independent persisted controls must survive replay in this same ledger.
    ledger = KellyLedger(case.ledger)
    for environment, instrument, group, reference in (
        ("REAL", "US.FIXTURE", "Verified board group", f"{DAY}/v02/{case.digest}"),
        ("SIMULATE", "US.OTHER", "Unrelated class", "unrelated-report"),
    ):
        ledger.record_fill(
            RoundIdentity(
                FutuPaperBroker.account_identity({"id": 42, "trade_market": "US"}),
                environment, instrument, "long", group, reference, "USD",
            ),
            Fill(f"control-{environment}", OPEN_TIME, "buy", "7", "70",
                 f"synthetic-control-{environment}"),
        )
    persisted_rounds = case.sql("SELECT * FROM rounds ORDER BY round_id")
    persisted_events = case.sql("SELECT * FROM trade_events ORDER BY event_key")
    for source in ("broker_export", "manual_document", "broker_export"):
        assert case.sync(
            [row | {"source": source} for row in orders],
            settlements=[settlement | {"source": source}],
        )["kelly"]["confirmed_samples"] == 1
        assert case.cli("inspect")["kelly"]["rounds"] == 1
        assert case.sql("SELECT * FROM rounds ORDER BY round_id") == persisted_rounds
        assert case.sql(
            "SELECT * FROM trade_events ORDER BY event_key"
        ) == persisted_events
    assert case.sql(
        "SELECT environment, source_group, round_id FROM rounds "
        "WHERE environment='SIMULATE' AND source_group='Verified board group'"
    ) == [
        ("SIMULATE", "Verified board group", round_id),
    ]
    assert case.sql(
        "SELECT COUNT(DISTINCT e.receipt_ref) FROM trade_events e "
        "JOIN rounds r ON r.round_id=e.round_id "
        "WHERE r.environment='SIMULATE' AND r.source_group='Verified board group' "
        "AND e.event_type IN ('buy','sell')"
    ) == [(3,)]
    assert all(path.read_bytes() == content for path, content in originals.items())


def test_confirmed_fill_binds_opening_report(tmp_path):
    case = Replay(tmp_path, 100, hidden=True)
    case.cli("init")
    before = case.execution.read_bytes()
    opened = opening(case)
    add = position_action("fixture-add", "buy", 50, 12, ADD_TIME, 100, 150)
    reduce = position_action("fixture-reduce", "sell", 50, 13, REDUCE_TIME, 150, 100)
    close = position_action("fixture-close", "sell", 100, 11, CLOSE_TIME, 100, 0)
    assert case.sync([opened])["kelly"]["open_rounds"] == 1
    assert case.sync([opened, add, reduce])["kelly"]["open_rounds"] == 1
    orders = [opened | {"state": "cancelled"}, add, reduce, close]
    case.broker.reconciled = {
        "state": "cancelled",
        "id": OPEN_ID,
        "filled": 100,
        "filled_notional": "1000",
    }
    case.service.reconcile(case.plan["id"], now=OPEN.replace(minute=34))
    before_after_reconcile = case.execution.read_bytes()
    assert before_after_reconcile != before
    assert case.sync(orders)["kelly"]["closed_pending_costs"] == 1
    assert case.cli("inspect")["kelly"]["confirmed_samples"] == 0
    settlement = {
        "opening_order_id": OPEN_ID,
        "currency": "USD",
        "confirmed_at": FEE_TIME,
        "fees": {
            OPEN_ID: "2",
            "fixture-add": "1",
            "fixture-reduce": "1",
            "fixture-close": "1",
        },
    }
    assert (
        case.sync(orders, settlements=[settlement])["kelly"]["confirmed_samples"] == 1
    )
    assert case.cli("inspect")["kelly"]["confirmed_samples"] == 1
    assert case.sql("""
        SELECT environment, direction, source_group, report_ref, net_pnl, return_base
        FROM rounds
    """) == [
        (
            "SIMULATE",
            "long",
            "Verified board group",
            f"{DAY}/v02/{case.digest}",
            "145",
            "1600",
        )
    ]
    assert case.sql(
        "SELECT COUNT(*) FROM trade_events WHERE event_type IN ('buy','sell')"
    ) == [(4,)]
    assert case.execution.read_bytes() == before_after_reconcile


def test_late_first_entry_requires_matching_reply_and_submission_time(tmp_path):
    reply_at = OPEN + timedelta(minutes=30)
    sent_at = reply_at + timedelta(seconds=1)
    case = Replay(tmp_path, 100, late=reply_at)
    case.cli("init")
    valid = opening(case, deals=[deal("late-deal", sent_at.isoformat(), 100, 10)])
    assert case.sync([valid])["kelly"]["open_rounds"] == 1
    early = opening(case, deals=[deal("too-early", reply_at.isoformat(), 100, 10)])
    case.sync([early], success=False)
    assert len(case.broker.orders) == 1

    with closing(sqlite3.connect(case.execution)) as db:
        matches = db.execute(
            "SELECT mode, event_id, submitted_at FROM attempt_dispatches WHERE token=?",
            (case.token,),
        ).fetchone()
        assert matches[0:2] == ("late", "late-fixture-reply")
        assert datetime.fromisoformat(matches[2]) == sent_at
        for field, bad, original in (
            ("event_id", "another-reply", matches[1]),
            ("submitted_at", None, matches[2]),
            ("submitted_at", (reply_at + timedelta(hours=1)).isoformat(), matches[2]),
        ):
            with db:
                db.execute(
                    f"UPDATE attempt_dispatches SET {field}=? WHERE token=?",
                    (bad, case.token),
                )
            case.sync([valid], success=False)
            with db:
                db.execute(
                    f"UPDATE attempt_dispatches SET {field}=? WHERE token=?",
                    (original, case.token),
                )
    assert case.sql("SELECT COUNT(*) FROM trade_events") == [(1,)]


def test_cumulative_and_manual_replay(tmp_path):
    case = Replay(tmp_path, 60)
    case.cli("init")
    first = deal("first", OPEN_TIME, 60, 10)
    first_receipt = opening(case, filled=60, deals=[first])
    assert case.sync([first_receipt])["kelly"]["rounds"] == 1
    case.broker.reconciled = {
        "state": "filled",
        "id": OPEN_ID,
        "filled": 200,
        "filled_notional": "2280",
    }
    case.service.reconcile(case.plan["id"], now=OPEN.replace(minute=32))
    second = deal("second", ADD_TIME, 140, 12)
    checkpoints = [
        {"filled_quantity": 60, "filled_notional": "600"},
        {"filled_quantity": 200, "filled_notional": "2280"},
        {"filled_quantity": 200, "filled_notional": "2280"},
    ]
    final = opening(
        case,
        filled=200,
        deals=[first, second],
        state="filled",
        filled_notional="2280",
        checkpoints=checkpoints,
    )
    bad = final | {
        "checkpoints": [checkpoints[0] | {"filled_notional": "599"}, checkpoints[1]]
    }
    case.sync([bad], success=False)
    assert case.sql("SELECT quantity, notional FROM trade_events") == [("60", "600")]

    assert case.sync([final])["kelly"]["rounds"] == 1
    assert case.sync([final | {"source": "manual_document"}])["kelly"]["rounds"] == 1
    assert case.sync([final])["kelly"]["rounds"] == 1
    assert case.sql(
        "SELECT quantity, notional, occurred_at FROM trade_events ORDER BY occurred_at"
    ) == [
        ("60", "600", "2026-11-24T14:30:00.000000+00:00"),
        ("140", "1680", "2026-11-24T14:31:00.000000+00:00"),
    ]

    empty = Replay(tmp_path / "different-source", 200, holdings="filled")
    empty.cli("init")
    aggregate = opening(empty, filled=200, deals=[])
    result = empty.sync([aggregate])
    assert result["receipt_rounds_pending_deal_details"] == 1
    assert result["kelly"]["rounds"] == 0
    assert empty.sql("SELECT COUNT(*) FROM trade_events") == [(0,)]

    retry = Replay(tmp_path / "retry", holdings="rejected")
    retry.cli("init")
    plan = retry.plan["id"]
    when = OPEN.replace(minute=31)
    retry.broker.reconciled = retry.broker.reply
    (prior,) = retry.service.reconcile(plan, now=when)
    when = when.replace(second=1)
    assert retry.service.approve(
        plan,
        retry_reply(retry.plan, prior, when, 200),
        now=when,
    )
    retry.broker.reply = {
        "state": "active",
        "id": "fixture-retry",
        "filled": 20,
        "filled_notional": "200",
    }
    retry.service.submit(plan, now=when, retry=True)
    with closing(sqlite3.connect(retry.execution)) as db:
        (token,) = db.execute("SELECT token FROM attempts WHERE number=2").fetchone()
    confirmed = order(
        "fixture-retry",
        "buy",
        200,
        20,
        200,
        [deal("retry-deal", when.isoformat(), 20, 10)],
        attempt=token,
    )
    assert retry.sync([confirmed])["kelly"]["open_rounds"] == 1
    assert retry.sql("SELECT quantity FROM trade_events") == [("20",)]


@pytest.mark.parametrize(
    "first_fill", [0, 40], ids=["retry-is-anchor", "retry-supplements-anchor"]
)
def test_receipt_import_follows_same_revision_opening_wave(
    tmp_path, monkeypatch, first_fill
):
    case = Replay(
        tmp_path, first_fill, holdings="cancelled" if first_fill else "rejected",
        net_value="100000",
    )
    case.cli("init")
    assert case.plan["lines"][0]["quantity"] == 100
    at = OPEN + timedelta(seconds=2)
    case.broker.reconciled = case.broker.reply
    [prior] = case.service.reconcile(case.plan["id"], now=at)
    data, facts = report("FIXTURE")
    facts.update(
        report_revision=2, report_version="v02", daily_evidence_hash=case.digest
    )
    candidates = paper_entry.candidates

    def expanded_candidates(*args):
        (row,), skipped = candidates(*args)
        return [row | {"observation_paths": ["/long/0/direct/0"]}], skipped

    with monkeypatch.context() as patch:
        patch.setattr(paper_entry, "candidates", expanded_candidates)
        expanded = case.service.plan(data, facts, now=at, expand_wave=True)
    assert expanded["id"] != case.plan["id"]
    [line] = expanded["lines"]
    assert line == case.plan["lines"][0] | {"observation_paths": ["/long/0/direct/0"]}
    assert case.plan["id"] in expanded["carried_attempt_plans"][line["item"]]

    at += timedelta(seconds=1)
    remaining = 100 - first_fill
    reply = retry_reply(expanded, prior, at, remaining)
    reply["delivered_at"] = at.isoformat()
    assert case.service.approve(expanded["id"], reply, now=at)
    case.broker.reply = {
        "state": "filled",
        "id": "fixture-wave-retry",
        "filled": remaining,
        "filled_notional": str(remaining * 10),
    }
    [retry] = case.service.submit(expanded["id"], now=at, retry=True)
    assert retry["state"] == "filled"
    retry_receipt = order(
        "fixture-wave-retry", "buy", remaining, remaining, remaining * 10,
        [deal("wave-retry-deal", at.isoformat(), remaining, 10)],
        attempt=retry["attempt"],
    )
    receipts = [retry_receipt]
    if first_fill:
        first_receipt = opening(
            case, first_fill, [deal("wave-first-deal", OPEN_TIME, first_fill, 10)],
            state="cancelled",
        )
        receipts = [first_receipt, retry_receipt | {"opening_order_id": OPEN_ID}]
        case.sync([retry_receipt], success=False)
        assert case.sql("SELECT COUNT(*) FROM trade_events") == [(0,)]

        # Rebind the carry to a different item while keeping the plan hash valid.
        with closing(sqlite3.connect(case.execution)) as db, db:
            (saved,) = db.execute(
                "SELECT body FROM plans WHERE id = ?", (expanded["id"],)
            ).fetchone()
            unlinked = json.loads(saved)
            unlinked["carried_attempt_plans"] = {"different-item": [case.plan["id"]]}
            unlinked["content_hash"] = fingerprint({
                key: value for key, value in unlinked.items()
                if key not in {"id", "content_hash"}
            })
            db.execute(
                "UPDATE plans SET body = ? WHERE id = ?",
                (json.dumps(unlinked), expanded["id"]),
            )
        case.sync(receipts, success=False)
        assert case.sql("SELECT COUNT(*) FROM trade_events") == [(0,)]
        with closing(sqlite3.connect(case.execution)) as db, db:
            db.execute(
                "UPDATE plans SET body = ? WHERE id = ?", (saved, expanded["id"])
            )

    expected = [("40", "400"), ("60", "600")] if first_fill else [("100", "1000")]
    for _ in range(2):
        assert case.sync(receipts)["kelly"]["open_rounds"] == 1
        assert case.sql(
            "SELECT quantity, notional FROM trade_events ORDER BY occurred_at"
        ) == expected


def test_rejects_unverified_attribution(tmp_path):
    case = Replay(tmp_path, 100)
    case.cli("init")
    valid = opening(case)
    source = case.execution.read_bytes()
    no_mutation = [
        valid
        | {"opening_order_id": OPEN_ID, "proof": case.proof | {"sha256": "0" * 64}},
        valid | {"environment": "REAL"},
        valid | {"account_id": "55555"},
        valid | {"account_market": "HK"},
        valid | {"order_id": "foreign-sensitive-id"},
        valid | {"attempt": "another-sensitive-id"},
        valid | {"order_quantity": 201},
        valid | {"currency": "HKD"},
        valid | {"filled_notional": "999"},
        opening(case, deals=[deal("preopen", PREOPEN.isoformat(), 100, 10)]),
        opening(case, deals=[deal("no-time", "", 100, 10)]),
    ]
    for receipt in no_mutation:
        error = case.sync([receipt], success=False)
        assert not any(
            secret in error
            for secret in ("55555", "foreign-sensitive-id", "another-sensitive-id")
        )
        assert case.sql("SELECT COUNT(*) FROM rounds") == [(0,)]
    assert case.execution.read_bytes() == source

    bad_close = position_action("bad-close", "sell", 100, 11, CLOSE_TIME, 120, 20)
    case.sync([valid, bad_close], success=False)
    assert case.sql("SELECT COUNT(*) FROM trade_events") == [(0,)]
    bad_close = position_action("bad-close", "sell", 100, 11, CLOSE_TIME, 100, 0)
    settlement = {
        "opening_order_id": OPEN_ID,
        "currency": "USD",
        "confirmed_at": FEE_TIME,
        "fees": {OPEN_ID: "2"},
    }
    case.sync([valid, bad_close], settlements=[settlement], success=False)
    assert case.sql("SELECT COUNT(*) FROM rounds") == [(0,)]

    case.sync([valid], success=False, ledger=case.execution)
    assert case.execution.read_bytes() == source
    foreign = case.folder / "unrelated.sqlite"
    with closing(sqlite3.connect(foreign)) as db:
        db.execute("CREATE TABLE note (body TEXT)")
    foreign.chmod(0o600)
    unrelated = foreign.read_bytes()
    case.sync([valid], success=False, ledger=foreign)
    assert foreign.read_bytes() == unrelated

    with closing(sqlite3.connect(case.execution)) as db, db:
        db.execute("DELETE FROM approvals")
    case.sync([valid], success=False)
    assert case.sql("SELECT COUNT(*) FROM rounds") == [(0,)]

    ambiguous = Replay(tmp_path / "ambiguous", 100, ambiguous=True)
    ambiguous.cli("init")
    ambiguous.sync([opening(ambiguous)], success=False)
    assert ambiguous.sql("SELECT COUNT(*) FROM rounds") == [(0,)]

    # A new projection with unchanged report metadata breaks the digest binding.
    projection = case.revision / "reader-projection.json"
    projection.write_bytes(projection.read_bytes() + b"\n")
    case.sync([valid], success=False)
    assert case.sql("SELECT COUNT(*) FROM rounds") == [(0,)]


def test_legacy_execution_schema_read_only(tmp_path):
    case = Replay(tmp_path, 100)
    # Recreate the schema before holdings and dispatch audit while retaining
    # the original execution tables and the real PaperEntry fixture rows.
    with closing(sqlite3.connect(case.execution)) as db, db:
        db.execute("DROP TABLE attempt_dispatches")
        db.execute("DROP TABLE position_history")
        db.execute("DROP TABLE positions")
    before = case.execution.read_bytes()
    assert case.cli("init")["execution"]["approved_lines"] == 1
    assert case.cli("inspect")["execution"]["accepted"] == 1
    assert case.sync([opening(case)])["kelly"]["open_rounds"] == 1
    assert case.sql("SELECT quantity, notional FROM trade_events") == [("100", "1000")]
    assert case.execution.read_bytes() == before

    for statements in (
        ("CREATE TABLE alien (unexpected TEXT)",),
        ("DROP TABLE alien", "DROP TABLE decisions"),
    ):
        with closing(sqlite3.connect(case.execution)) as db, db:
            for statement in statements:
                db.execute(statement)
        malformed = case.execution.read_bytes()
        case.cli("inspect", success=False)
        assert case.execution.read_bytes() == malformed
    assert case.sql("SELECT quantity FROM trade_events") == [("100",)]


def test_verified_display_board_without_entry_eligibility(tmp_path):
    case = Replay(tmp_path, submit=False, hidden=True)
    projection_path = case.revision / "reader-projection.json"
    selection_path = case.revision / "selection-evidence.json"
    verification_path = case.revision / "report-verification.json"
    projection = json.loads(projection_path.read_bytes())
    selection = json.loads(selection_path.read_bytes())
    verification = json.loads(verification_path.read_bytes())
    selected_before = projection["collection"]["parent_board"]
    # The visible board has its own edition even when member data is older.
    projection.update(board_date=DAY, board_version=DAY)
    projection["collection"]["targets"].pop("BOARD")
    projection["collection"]["evidence"].pop("/board_date")
    projection["collection"]["evidence"].pop("/board_version")
    parent = selected_before | {"data_date": DAY, "version": DAY}
    projection["collection"]["parent_board"] = parent
    assert selection["instruments"][0]["data_day"] == DATA_DAY

    def publish_fixture():
        projection_path.write_text(json.dumps(projection))
        selection["projection_sha256"] = sha256(
            projection_path.read_bytes()
        ).hexdigest()
        selection_path.write_text(json.dumps(selection))
        verification.update(
            projection_sha256=selection["projection_sha256"],
            selection_sha256=sha256(selection_path.read_bytes()).hexdigest(),
        )
        verification_path.write_text(json.dumps(verification))

    publish_fixture()
    catalog = case.cli("catalog")
    assert catalog["date"] == catalog["board_date"] == catalog["board_version"] == DAY
    assert catalog["groups"] == ["Verified board group", "Empty class"]
    assert catalog["group_labels"]["Empty class"] == "Empty class"
    case.cli("init")
    assert case.cli("sync")["kelly"] == {
        "rounds": 0,
        "open_rounds": 0,
        "closed_pending_costs": 0,
        "confirmed_samples": 0,
    }
    assert case.sql("SELECT COUNT(*) FROM trade_events") == [(0,)]

    projection_path.write_bytes(projection_path.read_bytes() + b"\n")
    case.cli("catalog", success=False)
    for override in (
        {"complete": False},
        {"row_count": 3},
        {"version": "another edition"},
        {"data_date": DATA_DAY},
        {"observed_at": OPEN.isoformat()},
        {
            "groups": [{"name": "Unverified class", "strength": "Infinity"}],
            "row_count": 1,
        },
    ):
        projection["collection"]["parent_board"] = parent | override
        publish_fixture()
        case.cli("catalog", success=False)


def test_documented_fee_conversion(tmp_path):
    case = Replay(tmp_path, 100, holdings="cancelled")
    case.cli("init")
    exit_order = position_action("fx-exit", "sell", 100, 11, CLOSE_TIME, 100, 0)
    orders = [opening(case, state="cancelled"), exit_order]
    assert case.sync(orders)["kelly"]["closed_pending_costs"] == 1
    order_rate = {
        "opening_order_id": OPEN_ID,
        "broker": "Futu",
        "environment": "SIMULATE",
        "account_id": "1234",
        "account_market": "US",
        "confirmed_at": FEE_TIME,
        "from_currency": "HKD",
        "to_currency": "USD",
        "rate": "0.125",
    }

    def conversion(**override):
        file = case.folder / "fixture-fx.json"
        file.write_text(
            json.dumps(
                {
                    "schema": "trend-v3-kelly-document-v1",
                    "source": "broker_export",
                    "original": case.proof,
                    "fee_conversions": [
                        order_rate
                        | override
                        | {"order_id": OPEN_ID, "fee_amount": "20"},
                        order_rate
                        | override
                        | {"order_id": "fx-exit", "fee_amount": "-4"},
                    ],
                }
            )
        )
        file.chmod(0o600)
        return {"file": file.name, "sha256": sha256(file.read_bytes()).hexdigest()}

    def settlement(proof):
        charge = {"currency": "HKD", "amount": "20"}
        rebate = {"currency": "HKD", "amount": "-4"}
        if proof is not None:
            charge["fx"] = rebate["fx"] = proof
        return {
            "opening_order_id": OPEN_ID,
            "currency": "USD",
            "confirmed_at": FEE_TIME,
            "fees": {OPEN_ID: charge, "fx-exit": rebate},
        }

    case.sync(orders, settlements=[settlement(None)], success=False)
    for mismatch in (
        {"account_id": "99"},
        {"opening_order_id": "different-round"},
        {"confirmed_at": CLOSE_TIME},
        {"from_currency": "USD", "to_currency": "HKD"},
        {"rate": "0"},
    ):
        case.sync(
            orders, settlements=[settlement(conversion(**mismatch))], success=False
        )
    assert case.sql("SELECT net_pnl FROM rounds") == [(None,)]
    assert case.sql("SELECT COUNT(*) FROM trade_events") == [(2,)]

    verified = settlement(conversion())
    assert case.sync(orders, settlements=[verified])["kelly"]["confirmed_samples"] == 1
    assert case.sync(orders, settlements=[verified])["kelly"]["confirmed_samples"] == 1
    assert case.sql("SELECT net_pnl, return_base, currency FROM rounds") == [
        ("98", "1000", "USD")
    ]
    assert case.sql(
        "SELECT event_type, cash_adjustment FROM trade_events "
        "WHERE cash_adjustment IS NOT NULL"
    ) == [("adjustment", "-2")]
    changed = settlement(conversion(rate="0.25"))
    case.sync(orders, settlements=[changed], success=False)
    assert case.sql("SELECT net_pnl FROM rounds") == [("98",)]


def test_formal_import_refuses_demo(tmp_path):
    case = Replay(tmp_path, 100)
    demo = case.folder / "demo.sqlite"
    command = [sys.executable, "-m", "trend_v3.kelly_demo", "seed", "--db", str(demo)]
    seeded = subprocess.run(
        command, capture_output=True, text=True, timeout=15, check=True
    )
    assert json.loads(seeded.stdout)["fabricated"] is True
    before = demo.read_bytes()

    case.cli("init", success=False, ledger=demo)
    case.cli("inspect", success=False, ledger=demo)
    case.cli("sync", success=False, ledger=demo)
    case.sync([opening(case)], success=False, ledger=demo)
    assert demo.read_bytes() == before
    inspector = command[:3] + ["inspect", "--db", str(demo)]
    after = subprocess.run(
        inspector, capture_output=True, text=True, timeout=15, check=True
    )
    assert json.loads(after.stdout)["totals"] == {"rounds": 7, "trade_events": 20}
