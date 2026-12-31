"""HK inverse proxy contracts with synthetic retained evidence and OpenD."""

import json
from datetime import date, datetime, timedelta
from hashlib import sha256

import pytest
from test_paper_approval import request_for
from test_paper_entry import PlanningOpenD, private_input, session

from trend_v3.paper_approval import (
    ActionSigner,
    ApprovalAuthError,
    ApprovalConfig,
    ApprovalService,
    ApprovalStaleError,
)
from trend_v3.paper_entry import PaperEntry
from trend_v3.paper_evidence import BRIDGE_SCHEMA, BRIDGE_SCOPE
from trend_v3.paper_exit import (
    OBSERVATION_SCHEMA,
    OBSERVATIONS,
    retained_exits,
    scheduled_policy,
)
from trend_v3.paper_facts import produce
from trend_v3.paper_futu import FutuPaperBroker
from trend_v3.paper_report import prepare_report_evidence

REPORT_DAY = "2026-12-14"
RELEASE = "3" * 40
REVISION = "v02"
PARENT = "香港ETF"
SUBPOOL = "香港反向做空ETF"
PRODUCTS = (
    ("7376.HK", "FI南方比特币ETF", "HK.07376", "8", 100),
    ("7399.HK", "XI二南策略ETF", "HK.07399", "40", 10),
)


def at(clock, report_day=REPORT_DAY):
    return datetime.fromisoformat(f"{report_day}T{clock}:00+08:00")


class HKOpenD(PlanningOpenD):
    def __init__(self, now):
        super().__init__(market="HK")
        self.snapshot_time = now.isoformat()
        self.terms = {code: (price, lot) for _, _, code, price, lot in PRODUCTS}

    def get_stock_basicinfo(self, **params):
        status, [row] = super().get_stock_basicinfo(**params)
        _, row["lot_size"] = self.terms[row["code"]]
        return status, [row]

    def get_market_snapshot(self, **params):
        status, [row] = super().get_market_snapshot(**params)
        row["last_price"], row["lot_size"] = self.terms[row["code"]]
        return status, [row]


class ExecutingHKOpenD(HKOpenD):
    def __init__(self, now, *, lost_receipt=False):
        super().__init__(now)
        self.lost_receipt = lost_receipt

    def place_order(self, **params):
        status, [ack] = super().place_order(**params)
        if self.lost_receipt:
            return -1, "synthetic lost receipt"
        if params["trd_side"] == "SELL":
            ack.update(order_id="paper-b")
            self.history.append(
                ack
                | {
                    "order_status": "FILLED_ALL",
                    "dealt_qty": 100,
                    "dealt_avg_price": "9.25",
                }
            )
            self.positions = []
            return status, [ack]
        self.history.append(
            ack
            | {
                "order_status": "CANCELLED_PART",
                "dealt_qty": 100,
                "dealt_avg_price": "8.25",
            }
        )
        self.positions = [
            {
                "acc_id": 42,
                "code": params["code"],
                "currency": "HKD",
                "qty": 100,
                "can_sell_qty": 100,
                "market_val": "925",
                "nominal_price": "9.25",
                "cost_price": "8.25",
                "cost_price_valid": True,
                "unrealized_pl": "100",
            }
        ]
        return status, [ack]


def hk_broker(sdk, *, clock=None):
    return FutuPaperBroker(
        {
            "environment": "SIMULATE",
            "port": 11111,
            "accounts": {
                "paper-hk": {
                    "id": 42,
                    "category": "securities",
                    "trade_market": "HK",
                    "currency": "HKD",
                },
            },
        },
        sdk=sdk,
        clock=clock,
    )


def archive(root, *, report_day=REPORT_DAY, data_day="2026-12-11", clock="11:00"):
    cutoff = at(clock, report_day)
    day_dir = root / "reports/_evidence" / report_day
    revision = day_dir / REVISION
    frames = day_dir / "frames"
    revision.mkdir(parents=True, mode=0o700)
    frames.mkdir(mode=0o700)
    frame_refs = []
    for name in ("parent", "dir", "members", "detail-a", "detail-b"):
        path = private_input(frames, f"{name}.jpg", {"synthetic_capture": name})
        frame_refs.append(
            {
                "path": f"frames/{path.name}",
                "sha256": sha256(path.read_bytes()).hexdigest(),
                "observed_at": (
                    cutoff - timedelta(minutes=10 - len(frame_refs))
                ).isoformat(),
            }
        )
    parent_at, dir_at, leaf_at = (
        frame_refs[0]["observed_at"],
        frame_refs[1]["observed_at"],
        frame_refs[-1]["observed_at"],
    )
    page = f"{data_day}T17:30:00+08:00"
    parent_page = f"{report_day}T08:00:00+08:00"
    version = ["page", parent_page]
    basis = (date.fromisoformat(report_day) - timedelta(days=1)).isoformat()
    calendar = {
        "kind": "equity",
        "state": "verified",
        "source": "synthetic HK calendar",
        "report_date": report_day,
        "basis_date": basis,
        "covered_through": basis,
        "sessions": [data_day],
    }
    envelope = {
        "report_date": report_day,
        "revision": REVISION,
        "source_release": RELEASE,
        "cutoff": cutoff.isoformat(),
    }
    parent = {
        "name": PARENT,
        "market": "HK",
        "row_date": data_day,
        "temperature": "凉",
        "strength": 15,
        "source": "frames/parent.jpg",
        "signals": [],
        "indicator": None,
        "observed_at": parent_at,
        "direction_since": parent_at,
        "first_observed_at": parent_at,
        "page_timestamp": parent_page,
        "version_key": version,
    }
    leaves = [
        {
            "code": code,
            "instrument_id": code,
            "name": name,
            "market": "HK",
            "instrument_type": "etf",
            "data_date": data_day,
            "hit": True,
            "temperature": "热",
            "strength": "96",
            "removed": False,
            "signals": ["活跃", "温转热"],
            "proxy_mode": "inverse_long",
            "source": "frames/members.jpg",
            "detail_source": frame_refs[index + 3]["path"],
            "observed_at": leaf_at,
        }
        for index, (code, name, _, _, _) in enumerate(PRODUCTS)
    ]
    active = {
        "complete": True,
        "status": "complete",
        "pending_rescan": False,
        "pending_subpools": [],
        "source": "frames/dir.jpg",
        "observed_at": dir_at,
        "first_observed_at": dir_at,
        "row_date": data_day,
        "page_timestamp": page,
        "version": version,
        "members": [
            {
                "data_date": None,
                "instrument_id": SUBPOOL,
                "instrument_type": "etf_group",
                "inverse_proxy": True,
                "market": "HK",
                "name": SUBPOOL,
                "signals": [],
                "observed_at": dir_at,
                "removed": False,
                "source": "frames/dir.jpg",
                "strength": "98",
                "temperature": "热",
            }
        ],
        "subpool_coverage": {
            "breadcrumb": "金融资产 > 香港ETF",
            "required_subpools": [SUBPOOL],
            "completed_subpools": [SUBPOOL],
            "pending_subpools": [],
            "direct_hits": [],
            "inverse_proxy_hits": [row.copy() for row in leaves],
            "zero_hit_complete": False,
        },
    }
    scan = {
        "market": "HK",
        "group": PARENT,
        "breadcrumb": "金融资产 > 香港ETF",
        "subpool": SUBPOOL,
        "subpool_identity": ["HK", "etf_group", SUBPOOL],
        "manifest_observed_at": dir_at,
        "manifest_page_timestamp": page,
        "complete": True,
        "page": "subpool_components",
        "page_timestamp": page,
        "row_date": data_day,
        "proxy_mode": "inverse_long",
        "target_signal": "温转热",
        "source": "frames/members.jpg",
        "tail_evidence": "frames/members.jpg",
        "tail_seen": True,
        "target_evidence": {"HK": calendar},
        "version": version,
        "member_count": len(leaves),
        "observed_at": leaf_at,
        "members": leaves,
    }
    visual = envelope | {
        "schema_version": 1,
        "board": {"rows": [parent], "observed_at": parent_at, "complete": True},
        "classes": {PARENT: active},
        "subpool_observations": [scan],
    }
    originals = envelope | {"records": frame_refs}
    assets = [
        {
            key: leaf[key]
            for key in (
                "code",
                "name",
                "market",
                "instrument_id",
                "instrument_type",
                "data_date",
            )
        }
        | {"currency": "HKD"}
        for leaf in leaves
    ]
    projection = {
        "date": report_day,
        "cutoff": envelope["cutoff"],
        "board_date": data_day,
        "board_version": "fixture-board",
        "selection_mode": "threshold-v1",
        "long": [{"name": "合成无交易组", "direct": []}],
        "short": [
            {"name": "合成无交易组", "direct": []},
            {"name": PARENT, "board_strength": 15, "direct": assets},
        ],
        "collection": {
            "targets": {"HK": data_day},
            "target_evidence": {"HK": calendar},
            "parent_board": {
                "state": "verified",
                "source": "synthetic captured parent",
                "data_date": data_day,
                "version": "fixture-board",
                "groups": [parent],
                "observed_at": parent_at,
                "complete": True,
            },
        },
    }
    return revision, projection, visual, originals


def freeze(root, fixture, *, first_row=None):
    revision, projection, visual, originals = fixture
    report_day = projection["date"]
    cutoff = projection["cutoff"]
    source_sha256 = {}
    sources = {
        "visual-session": "visual-session.json",
        "visual-originals": "visual-originals.json",
    }
    for (name, filename), document in zip(
        sources.items(), (visual, originals), strict=True
    ):
        raw = private_input(revision, filename, document).read_bytes()
        source_sha256[name] = sha256(raw).hexdigest()
    raw = private_input(revision, "reader-projection.json", projection).read_bytes()
    draft = {
        "report_date": report_day,
        "cutoff": cutoff,
        "revision": REVISION,
        "source": {"commit": RELEASE},
        "projection_sha256": sha256(raw).hexdigest(),
        "sources": sources,
        "source_sha256": source_sha256,
    }
    private_input(revision, "selection-draft.json", draft)

    def observation_builder(directory, report, selection):
        assert directory == revision and report == projection
        return {
            "schema": BRIDGE_SCHEMA,
            **{key: selection[key] for key in BRIDGE_SCOPE},
            "private_version": "4" * 64,
            "observations": [
                {
                    "projection_path": f"/short/1/direct/{index}",
                    "direction": "short",
                    "group": PARENT,
                    "section": "大类直属",
                    "identity": asset["instrument_id"],
                    **{
                        key: asset[key]
                        for key in (
                            "code",
                            "name",
                            "market",
                            "currency",
                            "instrument_type",
                        )
                    },
                    "target_day": asset["data_date"],
                    "actual_day": None,
                    "report_date": report_day,
                    "version": REVISION,
                    "state": "unknown",
                    "reason": "observation_unverified",
                    "signal": None,
                    "report_action": "none",
                    "removed": False,
                    "withdrawn": False,
                    "sources": [],
                    "observations": [],
                    "facts": {},
                    "negative_fields": [],
                    "conflicts": [],
                    "identity_gaps": [],
                    "missing_fields": ["membership", "eligibility", "labels"],
                    **((first_row or {}) if index == 0 else {}),
                }
                for index, asset in enumerate(report["short"][1]["direct"])
            ],
        }

    binding = prepare_report_evidence(
        root,
        report_day,
        REVISION,
        RELEASE,
        observation_builder=observation_builder,
    )
    selection = json.loads((revision / "selection-evidence.json").read_bytes())
    return selection, (draft | binding)


def plan_for(root, fixture, selection, info, broker, now):
    revision, projection, _, _ = fixture
    report, facts = produce(
        projection,
        selection,
        info,
        revision.parents[1],
        broker,
        now,
        allow_late=True,
    )
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    database.parent.mkdir(mode=0o700, exist_ok=True)
    entry = PaperEntry(
        database,
        broker,
        session() | {"date": projection["date"]},
    )
    return entry.plan(report, facts, now=now)


@pytest.mark.parametrize(
    "conflict",
    [None, {"version": "v03"}, {"report_date": "2026-12-15"}],
)
def test_hk_proxy_freeze_supplies_verified_display_events(tmp_path, conflict):
    fixture = archive(tmp_path)
    revision, _, visual, _ = fixture
    signals = ["活跃", "右侧开始", "温转热"]
    scan = visual["subpool_observations"][0]
    hits = visual["classes"][PARENT]["subpool_coverage"]["inverse_proxy_hits"]
    for member, hit in zip(scan["members"], hits, strict=True):
        member["signals"] = hit["signals"] = signals
    selection, info = freeze(tmp_path, fixture, first_row=conflict)
    rows = selection["daily_bridge"]["observations"]
    if conflict:
        assert rows[0]["state"] == "unknown" and not rows[0]["facts"]
    for index, row in enumerate(rows):
        if index == 0 and conflict:
            continue
        expected = {
            "state": "verified",
            "identity": PRODUCTS[index][0],
            "market": "HK",
            "instrument_type": "etf",
            "version": REVISION,
            "data_date": "2026-12-11",
        }
        location = (
            f"{REPORT_DAY}/{revision.name}/visual-session.json"
            f"#$.subpool_observations[0].members[{index}]"
        )
        assert row["version"] == REVISION and row["report_date"] == REPORT_DAY
        assert row["state"] == "qualified" and row["signal"] == "温转热"
        assert row.get("reason") is None
        assert row["actual_day"] == row["target_day"] == "2026-12-11"
        assert row["facts"]["display_events"] == expected | {
            "value": ["温转热"],
            "source": f"{location}#signals",
        }
        assert row["facts"]["labels"] == expected | {
            "value": signals,
            "source": f"{location}#signals",
        }
        assert row["facts"]["current"] == expected | {
            "value": "热",
            "source": f"{location}#temperature",
        }

    rows[-1]["facts"]["display_events"]["value"] = ["右侧开始"]
    now = at("11:01")
    sdk = HKOpenD(now)
    with pytest.raises(ValueError, match="daily observation evidence unverified"):
        plan_for(tmp_path, fixture, selection, info, hk_broker(sdk), now)
    assert sdk.quote_calls == []


def test_verified_hk_proxy_plan(tmp_path):
    fixture = archive(tmp_path)
    selection, info = freeze(tmp_path, fixture)
    now = at("11:01")
    sdk = HKOpenD(now)
    plan = plan_for(tmp_path, fixture, selection, info, hk_broker(sdk), now)

    assert {
        (
            line["code"],
            line["product"],
            line["direction"],
            line["order_type"],
            line["signal"],
            line["signal_date"],
            line["group"],
            line["inverse_factor"],
            line["approved_fraction"],
        )
        for line in plan["lines"]
    } == {
        ("HK.07376", "etf", "long", "MARKET", "温转热", "2026-12-11",
         PARENT, -1, "0.02"),
        ("HK.07399", "etf", "long", "MARKET", "温转热", "2026-12-11",
         PARENT, -2, "0.01"),
    }
    assert [row["direction"] for row in selection["daily_bridge"]["observations"]] == [
        "short",
        "short",
    ]
    for line in plan["lines"]:
        assert {"quantity", "reference_price"}.isdisjoint(line)
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


@pytest.mark.parametrize(
    ("change", "eligible"),
    [
        ("board_reprobe", True),
        ("same_directory_reconfirmed", True),
        ("direction_reversed", False),
        ("missing_epoch", False),
        ("superseded_manifest", False),
        ("mismatched_anchor", False),
    ],
)
def test_hk_reobserved_parent_preserves_current_proxy(tmp_path, change, eligible):
    fixture = archive(tmp_path)
    revision, _, visual, originals = fixture
    [parent] = visual["board"]["rows"]
    active = visual["classes"][PARENT]
    [leaf] = visual["subpool_observations"]

    def retain_frame(name, observed_at):
        frame = private_input(revision.parent / "frames", name, {"synthetic": name})
        path = f"frames/{name}"
        originals["records"].append(
            {
                "path": path,
                "sha256": sha256(frame.read_bytes()).hexdigest(),
                "observed_at": observed_at,
            }
        )
        return path

    later_at = at("10:58").isoformat()
    parent.update(
        observed_at=later_at,
        source=retain_frame("board-reprobe.jpg", later_at),
    )
    visual["board"]["observed_at"] = later_at
    if change == "direction_reversed":
        parent["direction_since"] = at("10:56").isoformat()
    elif change == "missing_epoch":
        parent.pop("direction_since")
    elif change in {
        "same_directory_reconfirmed",
        "superseded_manifest",
        "mismatched_anchor",
    }:
        manifest_at = at("10:57").isoformat()
        manifest_frame = retain_frame("dir-reconfirmed.jpg", manifest_at)
        anchor = {
            **{
                key: active[key]
                for key in (
                    "complete",
                    "version",
                    "row_date",
                    "page_timestamp",
                    "observed_at",
                    "members",
                    "source",
                )
            },
            "group": PARENT,
            "subpool_directory": True,
            "direction": "short",
            "breadcrumb": leaf["breadcrumb"],
        }
        refresh = anchor | {
            "observed_at": manifest_at,
            "source": manifest_frame,
            "members": [
                proxy | {"observed_at": manifest_at, "source": manifest_frame}
                for proxy in anchor["members"]
            ],
        }
        if change != "superseded_manifest":
            refresh.update(
                manifest_observed_at=leaf["manifest_observed_at"],
                manifest_page_timestamp=leaf["manifest_page_timestamp"],
            )
        if change == "mismatched_anchor":
            anchor["breadcrumb"] = "金融资产 > 其他"
        visual["member_observations"] = [anchor, refresh]
        active.update(
            observed_at=manifest_at,
            source=manifest_frame,
            members=refresh["members"],
        )

    selection, info = freeze(tmp_path, fixture)
    now = at("11:01")
    sdk = HKOpenD(now)
    plan = plan_for(tmp_path, fixture, selection, info, hk_broker(sdk), now)
    assert [line["code"] for line in plan["lines"]] == (
        ["HK.07376", "HK.07399"] if eligible else []
    )
    assert sdk.writes == []


@pytest.mark.parametrize(
    ("updated_at", "eligible"),
    [(None, True), ("16:10", True), ("15:59", False)],
)
def test_hk_proxy_previous_close_uses_canonical_code(tmp_path, updated_at, eligible):
    previous_day = "2026-12-11"
    fixture = archive(tmp_path, data_day=previous_day, clock="09:20")
    _, _, visual, _ = fixture
    if updated_at is not None:
        rows = visual["subpool_observations"][0]["members"]
        hits = visual["classes"][PARENT]["subpool_coverage"]["inverse_proxy_hits"]
        for row, hit in zip(rows, hits, strict=True):
            row["updated_at"] = hit["updated_at"] = at(
                updated_at, previous_day
            ).isoformat()
    selection, info = freeze(tmp_path, fixture)
    now = at("09:25")

    class ExactCalendarHKOpenD(HKOpenD):
        def request_trading_days(self, **params):
            status, days = super().request_trading_days(**params)
            return status, days if params["code"] in self.terms else []

    sdk = ExactCalendarHKOpenD(now)
    plan = plan_for(tmp_path, fixture, selection, info, hk_broker(sdk), now)
    assert sdk.quote_calls == sdk.calls == []
    assert [line["code"] for line in plan["lines"]] == (
        ["HK.07376", "HK.07399"] if eligible else []
    )
    assert sdk.writes == []


@pytest.mark.parametrize(
    ("report_day", "data_day", "close"),
    [("2026-12-24", "2026-12-23", "12:00"), ("2026-12-25", "2026-12-24", None)],
)
def test_hk_calendar_half_day_and_holiday_do_not_query_broker(
    tmp_path, report_day, data_day, close,
):
    fixture = archive(tmp_path, report_day=report_day, data_day=data_day, clock="09:20")
    selection, info = freeze(tmp_path, fixture)
    now = at("09:25", report_day)
    sdk = HKOpenD(now)
    plan = plan_for(tmp_path, fixture, selection, info, hk_broker(sdk), now)
    if close:
        assert {line["code"] for line in plan["lines"]} == {"HK.07376", "HK.07399"}
        assert {line["closes_at"] for line in plan["lines"]} == {
            at(close, report_day).isoformat(),
        }
    else:
        assert plan["lines"] == []
        assert {line["reason"] for line in plan["skipped"]} == {"market_no_session"}
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


@pytest.mark.parametrize(
    ("gap", "other_allowed"),
    [
        ("wrong_market", True),
        ("other_etf", True),
        ("removed", True),
        ("conflicting_hit", True),
        ("missing_frame", True),
        ("substituted_frame", True),
        ("ambiguous_detail_owner", False),
        ("missing_date", True),
        ("missing_label", True),
        ("wrong_manifest", False),
        ("forged_proxy", False),
        ("stale_directory", False),
        ("tampered_frozen", False),
    ],
)
def test_invalid_proxy_evidence_never_opens(tmp_path, gap, other_allowed):
    fixture = archive(tmp_path)
    revision, projection, visual, originals = fixture
    scan = visual["subpool_observations"][0]
    active = visual["classes"][PARENT]
    first, second = scan["members"]
    projected = projection["short"][1]["direct"][0]
    hits = active["subpool_coverage"]["inverse_proxy_hits"]
    if gap == "wrong_market":
        projected["market"] = first["market"] = hits[0]["market"] = "US"
    elif gap == "other_etf":
        for row in (projected, first, hits[0]):
            row.update(code="7500.HK", instrument_id="7500.HK")
    elif gap == "removed":
        first["removed"] = hits[0]["removed"] = True
    elif gap == "conflicting_hit":
        hits.append(hits[0] | {"signals": ["凉转寒"]})
    elif gap == "missing_frame":
        (revision.parent / first["detail_source"]).unlink()
    elif gap == "substituted_frame":
        first["detail_source"] = hits[0]["detail_source"] = scan["source"]
    elif gap == "ambiguous_detail_owner":
        first["detail_source"] = hits[0]["detail_source"] = second["detail_source"]
    elif gap == "missing_date":
        first.pop("data_date")
        hits[0].pop("data_date")
    elif gap == "missing_label":
        first["signals"] = hits[0]["signals"] = ["活跃"]
    elif gap == "wrong_manifest":
        scan["manifest_observed_at"] = scan["observed_at"]
    elif gap == "forged_proxy":
        active["members"][0]["inverse_proxy"] = False
    elif gap == "stale_directory":
        active["row_date"] = "2026-12-10"

    selection, info = freeze(tmp_path, fixture)
    now = at("11:01")
    sdk = HKOpenD(now)
    if gap == "tampered_frozen":
        originals["records"][-2]["sha256"] = "a" * 64
        private_input(revision, "visual-originals.json", originals)
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            plan_for(tmp_path, fixture, selection, info, hk_broker(sdk), now)
        assert sdk.quote_calls == []
    else:
        plan = plan_for(tmp_path, fixture, selection, info, hk_broker(sdk), now)
        assert [line["code"] for line in plan["lines"]] == (
            ["HK.07399"] if other_allowed else []
        )
        assert not any("HK.07376" in str(options) for _, options in sdk.quote_calls)
    assert sdk.writes == []


def verify_reader(root, fixture, info):
    revision, projection, _, _ = fixture
    reader = root / "reports" / f"{projection['date']}.html"
    reader.write_text(
        "<html><title>Synthetic daily snapshot</title>"
        '<section id="simulation"><h2>模拟盘持仓情况</h2></section></html>',
        encoding="utf-8",
    )
    reader.chmod(0o600)
    fees = private_input(revision, "fees.json", {})
    private_input(
        revision,
        "report-verification.json",
        info
        | {
            "status": "reader_verified",
            "checks": dict.fromkeys(
                ("template", "privacy", "allowlist", "evidence_consistency"),
                True,
            ),
            "report_sha256": sha256(reader.read_bytes()).hexdigest(),
            "fees_sha256": sha256(fees.read_bytes()).hexdigest(),
        },
    )
    return reader


def approval_service(root, sdk, clock):
    (root / "reports/_evidence/.paper-entry").mkdir(mode=0o700, exist_ok=True)
    return ApprovalService(
        ApprovalConfig(home=root, data_root=root, release_pin=RELEASE),
        ActionSigner(b"synthetic test key " * 3),
        broker_factory=lambda: hk_broker(sdk, clock=clock),
        clock=clock,
    )


def mixed_hk_archive(home):
    from trend_v3.market_calendars import builtin_applicability

    fixture = archive(home)
    revision, projection, visual, _ = fixture
    target = builtin_applicability(REPORT_DAY)["targets"]["CN"]
    pending = {
        "name": "A股",
        "market": "CN",
        "row_date": target,
        "strength": 90,
        "temperature": "热",
    }
    projection["board_version"] = visual["board"]["rows"][0]["page_timestamp"]
    projection["collection"]["parent_board"]["version"] = projection["board_version"]
    projection["collection"]["parent_board"]["groups"].append(pending)
    projection["long"].append(
        {"name": "A股", "direct": [], "direct_partial_note": "等待末页"}
    )
    directory = visual["classes"][PARENT]
    leaf = visual["subpool_observations"][0]
    private_input(
        revision.parent,
        f"visual-evidence-pool-{'2' * 32}.json",
        {
            "member_observations": [
                directory
                | {
                    "group": PARENT,
                    "subpool_directory": True,
                    "manifest_observed_at": directory["observed_at"],
                    "manifest_page_timestamp": directory["page_timestamp"],
                },
            ],
            "subpool_observations": [leaf],
        },
    )
    _, info = freeze(home, fixture)
    return verify_reader(home, fixture, info)


def test_ready_hk_card_while_other_classes_pending(tmp_path):
    from dataclasses import replace

    from test_feishu_ws import ack_toast, action_frame
    from test_interactive_notify import CardHTTP, decision_buttons, make_notifier

    from trend_v3.feishu_ws import FeishuCardActionHandler

    reader = mixed_hk_archive(tmp_path)
    now = at("11:01")
    sdk = ExecutingHKOpenD(now)
    service = approval_service(tmp_path, sdk, lambda: now)
    service.config = replace(service.config, allowed_feishu_open_ids=("ou_Fixture",))
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    inspection = service.inspect_report(REPORT_DAY, now=now)
    assert inspection["ready_classes"] == [PARENT]
    assert inspection["pending_drill_classes"] == ["A股"]
    items = {item["code"]: item for item in inspection["items"]}
    assert set(items) == {"HK.07376", "HK.07399"}, {
        code: item.get("reason") for code, item in items.items()
    }
    assert notifier.notify_if_needed(inspection, now=now) == "om_1"
    assert (
        notifier.notify_if_needed(service.inspect_report(REPORT_DAY, now=now), now=now)
        is None
    )
    [message] = http.messages
    assert "【开仓】A股" not in message["content"]
    buttons = {
        (button["value"]["item_id"], button["value"]["action"]): button["value"]
        for button in decision_buttons(json.loads(message["content"]))
    }
    assert set(buttons) == {
        (item["item_id"], action)
        for item in items.values()
        for action in ("approve", "deny")
    }
    deny = buttons[items["HK.07399"]["item_id"], "deny"]
    approve = buttons[items["HK.07376"]["item_id"], "approve"]
    acks = []
    with FeishuCardActionHandler(service, notifier) as handler:
        for value in (deny, approve, approve):
            handler.handle(action_frame(value), lambda ack: acks.append(ack_toast(ack)))
            assert handler.wait_idle(timeout=5)
            if value is deny:
                assert not sdk.writes
    assert len(acks) == 3
    [order] = sdk.writes
    assert (
        order["code"],
        order["trd_env"],
        order["trd_side"],
        order["order_type"],
    ) == ("HK.07376", "SIMULATE", "BUY", "MARKET")
    assert "<td>07376</td><td>100 股</td><td>HK$8.25</td>" in reader.read_text()


def test_hk_inverse_card_discloses_execution_cutoff_and_market_close(tmp_path):
    from test_interactive_notify import CardHTTP, decision_buttons, make_notifier

    report_day = "2026-12-15"
    fixture = archive(
        tmp_path, report_day=report_day, data_day=REPORT_DAY, clock="09:20",
    )
    _, info = freeze(tmp_path, fixture)
    verify_reader(tmp_path, fixture, info)
    now = at("09:59", report_day)
    service = approval_service(tmp_path, HKOpenD(now), lambda: now)
    inspection = service.inspect_report(report_day, now=now)
    http = CardHTTP()
    notifier = make_notifier(tmp_path, http, request_json=http.request)
    assert notifier.notify_if_needed(inspection, now=now) == "om_1"
    [message] = http.messages
    card = json.loads(message["content"])
    assert decision_buttons(card)
    content = "\n".join(
        element["content"] for element in card["elements"]
        if element["tag"] == "markdown"
    )
    assert f"报单窗口截止 {at('10:00', report_day).isoformat()}" in content
    assert f"收市 {at('16:00', report_day).isoformat()}" in content
    assert "程序暂不提醒平仓" not in content


def test_existing_hk_holding_never_reopens(tmp_path):
    mixed_hk_archive(tmp_path)
    now = at("11:01")
    sdk = HKOpenD(now)
    sdk.positions = [
        {
            "acc_id": 42,
            "code": "HK.07376",
            "currency": "HKD",
            "qty": 100,
            "can_sell_qty": 100,
            "market_val": "800",
        }
    ]
    service = approval_service(tmp_path, sdk, lambda: now)
    inspection = service.inspect_report(REPORT_DAY, now=now)
    items = {
        item["code"]: item for item in inspection["items"] if "approve_token" in item
    }
    assert set(items) == {"HK.07376", "HK.07399"}
    held = service.decide(**request_for(items["HK.07376"], inspection), now=now)["item"]
    assert held["reason"] == "instrument_position" and held["reason_text"] == "已有持仓"
    assert held["approve_token"] != items["HK.07376"]["approve_token"]
    assert sdk.writes == []


def test_hk_lunch_replan_preserves_denial(tmp_path):
    fixture = archive(tmp_path, clock="10:00")
    selection, info = freeze(tmp_path, fixture)
    verify_reader(tmp_path, fixture, info)
    now = at("10:01")
    sdk = HKOpenD(now)
    initial = plan_for(tmp_path, fixture, selection, info, hk_broker(sdk), now)
    service = approval_service(tmp_path, sdk, lambda: now)
    morning = service.inspect_report(REPORT_DAY, now=now)
    denied = next(item for item in morning["items"] if item["code"] == "HK.07376")
    old_approve = request_for(denied, morning)
    assert (
        service.decide(**request_for(denied, morning, "deny"), now=now)["item"]["state"]
        == "denied"
    )
    now = at("12:15")
    sdk.snapshot_time = now.isoformat()
    sdk.terms["HK.07376"] = ("9.25", 100)
    lunch_plan = plan_for(tmp_path, fixture, selection, info, hk_broker(sdk), now)
    lunch = service.inspect_report(REPORT_DAY, now=now)
    assert not any("approve_token" in item for item in lunch["items"])
    now = at("13:00")
    afternoon = service.inspect_report(REPORT_DAY, now=now)
    items = {item["code"]: item for item in afternoon["items"]}
    assert items["HK.07376"]["state"] == "denied"
    assert "approve_token" not in items["HK.07376"]
    assert items["HK.07399"]["state"] == "actionable"
    with pytest.raises(ApprovalAuthError):
        service.decide(**old_approve, now=now)
    [still_denied] = [
        item for item in service.inspect_report(REPORT_DAY, now=now)["items"]
        if item["code"] == "HK.07376"
    ]
    assert still_denied["state"] == "denied"
    assert "approve_token" not in still_denied
    assert sdk.writes == []
    assert lunch_plan["id"] == initial["id"] == afternoon["plan_id"]


@pytest.mark.parametrize("outcome", ["filled", "unknown", "tampered"])
def test_signed_decision_places_hk_buy_once_and_displays_fill(tmp_path, outcome):
    fixture = archive(tmp_path)
    _, info = freeze(tmp_path, fixture)
    reader = verify_reader(tmp_path, fixture, info)
    now = at("11:01")
    sdk = ExecutingHKOpenD(now, lost_receipt=outcome == "unknown")
    service = approval_service(tmp_path, sdk, lambda: now)
    inspection = service.inspect_report(REPORT_DAY, now=now)
    assert service.dispatch_due_openings(REPORT_DAY, now=now) == []
    assert sdk.writes == []
    items = {item["code"]: item for item in inspection["items"]}
    first, second = items["HK.07376"], items["HK.07399"]
    assert first["direction"] == "long" and first["group_name"] == PARENT
    assert first["direction_label"] == "买入反向 ETF（每日 −1 倍）"
    assert second["direction_label"] == "买入反向 ETF（每日 −2 倍）"
    approved = request_for(first, inspection)
    denied = request_for(second, inspection, "deny")
    assert service.decide(**denied, now=now)["item"]["state"] == "denied"
    assert service.decide(**request_for(second, inspection), now=now)["idempotent"]
    assert sdk.writes == []
    if outcome == "tampered":
        revision = fixture[0]
        private_input(revision.parent / "frames", "detail-a.jpg", {"substituted": True})
        with pytest.raises(ApprovalStaleError):
            service.decide(**approved, now=now)
        assert sdk.writes == []
        return

    result = service.decide(**approved, now=now)["item"]
    [order] = sdk.writes
    assert (
        order["code"],
        order["trd_env"],
        order["trd_side"],
        order["order_type"],
        order["qty"],
    ) == ("HK.07376", "SIMULATE", "BUY", "MARKET", 200)
    assert service.decide(**approved, now=now)["idempotent"]
    assert sdk.writes == [order]
    service.refresh_report(REPORT_DAY, now=now)
    display = reader.read_text(encoding="utf-8")
    if outcome == "filled":
        assert result["filled"] == "100" and result["avg_fill_price"] == "8.25"
        assert "<td>07376</td><td>100 股</td><td>HK$8.25</td>" in display
        assert "+HK$100.00" in display
    else:
        assert result["state"] == "unknown" and result["filled"] is None
        assert "<td>07376</td><td>100 股</td>" not in display


@pytest.mark.parametrize(
    "gap",
    ["price", "lot", "capacity", "account", "working_order", "gross", "quote"],
)
def test_hk_proxy_budget_rechecked(tmp_path, gap, monkeypatch):
    fixture = archive(tmp_path, clock="09:20")
    _, info = freeze(tmp_path, fixture)
    verify_reader(tmp_path, fixture, info)
    now = at("09:25")
    sdk = HKOpenD(now)
    service = approval_service(tmp_path, sdk, lambda: now)
    inspection = service.inspect_report(REPORT_DAY, now=now)
    item = next(item for item in inspection["items"] if item["code"] == "HK.07399")
    assert item["quantity"] is None and item["approved_fraction"] == "0.01"
    assert sdk.calls == sdk.quote_calls == sdk.writes == []

    now = at("09:30")
    sdk.snapshot_time = now.isoformat()
    if gap == "price":
        sdk.terms["HK.07399"] = ("55", 10)
    elif gap == "lot":
        sdk.terms["HK.07399"] = ("40", 100)
    elif gap == "capacity":
        sdk.acctradinginfo_query = lambda **params: sdk.query(
            "capacity",
            params,
            [{"max_cash_buy": 10}],
        )
    elif gap == "account":
        sdk.environment = "REAL"
    elif gap == "gross":
        sdk.positions = [
            {
                "acc_id": 42,
                "code": "HK.00001",
                "currency": "HKD",
                "qty": 100,
                "market_val": "99400",
            }
        ]
    elif gap == "quote":
        monkeypatch.setattr(sdk, "get_market_snapshot", lambda **_: (-1, "unavailable"))
    elif gap == "working_order":
        sdk.order_list_query = lambda **params: sdk.query(
            "orders",
            params,
            [
                {
                    "acc_id": 42,
                    "currency": "HKD",
                    "code": "HK.07399",
                    "qty": 10,
                    "dealt_qty": 0,
                    "price": "40",
                    "order_status": "SUBMITTED",
                    "order_id": "different-synthetic-order",
                    "remark": "external-simulation",
                }
            ],
        )
    current = service.inspect_report(REPORT_DAY, now=now)
    click = next(item for item in current["items"] if item["code"] == "HK.07399")
    first_quote = len(sdk.quote_calls)
    result = service.decide(**request_for(click, current), now=now)
    reasons = {
        "account": "paper_account_unavailable", "lot": "approval_below_round_lot",
        "working_order": "instrument_working_order",
        "quote": "reference_price_unverified",
    }
    if gap in reasons:
        assert sdk.writes == []
        assert result["item"]["state"] == "actionable"
        assert result["item"]["reason"] == reasons[gap]
        assert result["item"]["approve_token"] != click["approve_token"]
    else:
        [order] = sdk.writes
        # HKD 1,000 approval, one 10-share lot after either repricing or gross cap.
        size = 20 if gap == "capacity" else 10
        assert (order["code"], order["qty"], order["order_type"]) == (
            "HK.07399",
            size,
            "MARKET",
        )
        assert ("ETF", ("HK.07399",)) in {
            (request["stock_type"], tuple(request["code_list"]))
            for label, request in sdk.quote_calls[first_quote:] if label == "basic"
        }
        assert result["item"]["state"] == "active"


@pytest.mark.parametrize(
    ("report_day", "clock", "day_type", "allowed"),
    [
        ("2026-12-15", "09:30", "WHOLE", True),
        ("2026-12-15", "10:00", "WHOLE", False),
        (REPORT_DAY, "11:00", "WHOLE", True),
        (REPORT_DAY, "12:00", "WHOLE", False),
        (REPORT_DAY, "12:30", "WHOLE", False),
        (REPORT_DAY, "13:00", "WHOLE", True),
        (REPORT_DAY, "16:00", "WHOLE", False),
        (REPORT_DAY, "next_day", "WHOLE", False),
        ("2026-12-24", "09:45", "MORNING", True),
        ("2026-12-24", "13:00", "MORNING", False),
    ],
)
def test_hk_proxy_session_limits(tmp_path, report_day, clock, day_type, allowed):
    data_day = {
        REPORT_DAY: "2026-12-11", "2026-12-15": "2026-12-14",
        "2026-12-24": "2026-12-23",
    }[report_day]
    fixture = archive(tmp_path, report_day=report_day, data_day=data_day, clock="09:20")
    _, info = freeze(tmp_path, fixture)
    verify_reader(tmp_path, fixture, info)
    now = at("09:25", report_day)
    sdk = HKOpenD(now)
    sdk.day_type = day_type
    service = approval_service(tmp_path, sdk, lambda: now)
    inspection = service.inspect_report(report_day, now=now)
    early = next(item for item in inspection["items"] if item["code"] == "HK.07376")
    request = request_for(early, inspection)
    assert sdk.writes == []
    if clock == "next_day":
        now = at("09:30", report_day) + timedelta(days=1)
    else:
        now = at(clock, report_day)
    sdk.snapshot_time = now.isoformat()
    covers_open = allowed and clock != "13:00"
    if not covers_open:
        with pytest.raises(ApprovalAuthError):
            service.decide(**request, now=now)
        assert sdk.writes == []
    current = service.inspect_report(report_day, now=now)
    if allowed:
        fresh = next(item for item in current["items"] if item["code"] == "HK.07376")
        assert not fresh["is_preopen"]
        selected = request if covers_open else request_for(fresh, current)
        service.decide(**selected, now=now)
        [order] = sdk.writes
        assert order["code"] == "HK.07376"
        if covers_open:
            assert service.decide(**request, now=now)["idempotent"] is True
            assert sdk.writes == [order]
    else:
        assert not any("approve_token" in item for item in current["items"])
        assert sdk.writes == []


@pytest.mark.parametrize("inventory", ["available", "insufficient", "ambiguous"])
def test_hk_proxy_exit_is_manual_sell(tmp_path, monkeypatch, inventory):
    monkeypatch.setenv("HOME", str(tmp_path))
    release_dir = tmp_path / ".config/trend-animals/skill-releases" / RELEASE
    release_dir.mkdir(parents=True, mode=0o700)
    (release_dir / "纪律.md").write_text("# 趋势交易纪律 v1\n", encoding="utf-8")
    opening = archive(tmp_path)
    _, info = freeze(tmp_path, opening)
    verify_reader(tmp_path, opening, info)
    now = at("11:01")
    sdk = ExecutingHKOpenD(now)
    service = approval_service(tmp_path, sdk, lambda: now)
    initial = service.inspect_report(REPORT_DAY, now=now)
    first = next(item for item in initial["items"] if item["code"] == "HK.07376")
    assert (
        service.decide(**request_for(first, initial), now=now)["item"]["filled"]
        == "100"
    )
    assert [order["trd_side"] for order in sdk.writes] == ["BUY"]

    close_day = "2026-12-15"
    closing = archive(tmp_path, report_day=close_day, data_day=REPORT_DAY)
    directory, projection, _, _ = closing
    frame = private_input(directory, "held-exit-proxy.jpg", {"synthetic": "exit"})
    capture = private_input(
        directory,
        "held-exit-proxy.json",
        {
            "instrument_id": "7376.HK",
            "market": "HK",
            "code": "HK.07376",
            "instrument_type": "etf",
            "surface": "official-detail",
            "data_date": REPORT_DAY,
            "labels": ["危险信号"],
            "temperature": "平",
            "observed_at": at("10:55", close_day).isoformat(),
            "frame": {
                "path": frame.name,
                "sha256": sha256(frame.read_bytes()).hexdigest(),
            },
        },
    )
    private_input(
        directory,
        OBSERVATIONS,
        {
            "schema": OBSERVATION_SCHEMA,
            "report_date": close_day,
            "revision": REVISION,
            "source_release": RELEASE,
            "cutoff": projection["cutoff"],
            "records": [
                {
                    "path": capture.name,
                    "sha256": sha256(capture.read_bytes()).hexdigest(),
                }
            ],
        },
    )
    selection, info = freeze(tmp_path, closing)
    verify_reader(tmp_path, closing, info)
    [held] = retained_exits(projection, selection, info, directory)
    assert held["state"] == "due"
    assert held["code"] == "HK.07376" and held["quantity"] == "100"
    assert held["proof"]["labels"] == ["危险信号"] and scheduled_policy(held) is None
    now = at("11:01", close_day)
    sdk.snapshot_time = now.isoformat()
    review = service.inspect_report(close_day, now=now)
    [exit_item] = [item for item in review["items"] if item["state"] == "actionable"]
    assert exit_item["code"] == "HK.07376" and exit_item["quantity"] == 100
    assert exit_item["direction_label"] == "反向 ETF 市价卖出"
    assert service.dispatch_due_openings(close_day, now=now) == []
    assert len(sdk.writes) == 1
    if inventory == "insufficient":
        sdk.positions[0]["can_sell_qty"] = 50
    elif inventory == "ambiguous":
        sdk.positions.append(sdk.positions[0].copy())
    monkeypatch.setattr(sdk, "get_market_snapshot", lambda **_: (-1, "unavailable"))
    approved = request_for(exit_item, review)
    result = service.decide(**approved, now=now)["item"]
    assert service.decide(**approved, now=now)["idempotent"]
    if inventory == "available":
        _, sell = sdk.writes
        assert (
            sell["code"],
            sell["trd_env"],
            sell["trd_side"],
            sell["order_type"],
            sell["qty"],
        ) == ("HK.07376", "SIMULATE", "SELL", "MARKET", 100)
        assert result["state"] == "filled"
    else:
        assert len(sdk.writes) == 1
        assert result["reason"] == "exit_inventory_unverified"
