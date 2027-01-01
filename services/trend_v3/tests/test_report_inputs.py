import json
import re
from datetime import datetime
from hashlib import sha256
from types import SimpleNamespace

import pytest
from test_crypto_page_tree import (
    BASIS as CRYPTO_BASIS,
)
from test_crypto_page_tree import (
    CAP,
    btc_parent,
    instrument,
    list_row,
    start,
    submit,
    time,
)
from test_crypto_page_tree import (
    DAY as CRYPTO_DAY,
)
from test_daily_class_json import (
    SERVICE,
    crypto_held_row,
    hk_held_row,
    hourly_command,
    stock_held_row,
    submit_boards,
)
from test_daily_tab_schedule import (
    group,
    make_scheduled_host,
    member,
    membership,
    read_pool_fixture,
)
from test_t1_class_drilldown_gate import (
    board_read,
    member_read,
    pool_path,
    replay_args,
)
from test_t1_class_drilldown_gate import (
    visual as visual,
)

from trend_v3.market_calendars import builtin_applicability

DAY = "2026-12-15"
BASIS = "2026-12-14"
CUTOFF = f"{BASIS}T17:40:00+08:00"


@pytest.mark.parametrize(
    ("market", "recorded", "acquired", "expected"),
    [
        ("CN", "absent", "17:39:00", True),
        ("CN", "absent", "17:41:00", False),
        (None, "absent", "17:40:00", True),
        ("CN", "withdrawn", "17:39:00", False),
        ("CN", "conflict", "17:39:00", False),
    ],
    ids=["restores", "future", "composite", "withdrawn", "conflict"],
)
def test_late_calendar(visual, tmp_path, market, recorded, acquired, expected):  # noqa: F811
    name = "测试组合"
    args = replay_args(tmp_path, "17")
    applicability = False
    builtin = builtin_applicability(DAY)
    if recorded == "withdrawn":
        applicability = {
            "targets": {"CN": None},
            "target_evidence": {"CN": {"state": "unknown"}},
        }
    if recorded == "conflict":
        proof = builtin["target_evidence"]["CN"]
        applicability = {
            "targets": {"CN": BASIS, "cn_equity": "2026-12-11"},
            "target_evidence": {
                "CN": proof,
                "cn_equity": proof | {"sessions": ["2026-12-11"]},
            },
        }
    state = {}
    board_read(
        visual,
        state,
        args,
        [
            group(
                name,
                market=market,
                data_date=BASIS,
                temperature="热",
                version="v1",
            )
        ],
        applicability=applicability,
        archive=True,
    )
    member_read(
        visual,
        state,
        args,
        name,
        [
            member(
                "600999.SH",
                market="CN",
                instrument_type="stock",
                data_date=BASIS,
                signals=["温转热"],
                detail_source="fixture/confirmed-stock",
            )
        ],
        class_version="v1",
        archive=True,
    )
    path = pool_path(args)
    pool = read_pool_fixture(path)
    export = SimpleNamespace(
        day=DAY,
        launch=args.launch,
        launched_at=f"{BASIS}T16:00:00+08:00",
        cutoff=CUTOFF,
        pool_input=path,
        input=None,
        output=None,
    )
    base = visual.export_visual_evidence(export, writer_pool=pool)
    assert json.dumps(base, sort_keys=True) == json.dumps(
        visual.export_visual_evidence(export, writer_pool=pool, calendar=None),
        sort_keys=True,
    )
    assert all(
        hit["channel"] == "read_only"
        for hit in base["classes"][name]["drilldown_candidates"]
    )
    if expected and market == "CN":
        # Captured from the same fixture on the pinned pre-change export.
        raw = json.dumps(base, ensure_ascii=False, sort_keys=True).encode()
        assert sha256(raw).hexdigest() == (
            "3b7610232737d073b03b8a2342580ab6ff1c5b9ef39657a111e90f2c95313d35"
        )
    calendar = {
        "targets": {"CN": builtin["targets"]["CN"]},
        "target_evidence": {
            "CN": builtin["target_evidence"]["CN"]
            | {
                "acquired_at": f"{BASIS}T{acquired}+08:00",
            }
        },
    }
    result = visual.export_visual_evidence(export, writer_pool=pool, calendar=calendar)
    assert [
        hit["instrument_id"]
        for hit in result["classes"][name]["drilldown_candidates"]
        if hit["channel"] != "read_only"
    ] == (["600999.SH"] if expected else [])
    assert result["board"].get("calendar_targets", {}) == (
        {"CN": BASIS} if expected else {}
    )
    [scan] = result["member_observations"]
    assert ("CN" in scan.get("target_evidence", {})) is expected
    if market is None:
        assert result["board"]["rows"][0]["member_targets"] == {"CN": BASIS}


def test_committed_capture_builds_deterministic_private_input(visual, tmp_path):  # noqa: F811
    from collection import assess, field_proof_matches
    from render_report import TEMPLATE_PATH, render

    from trend_v3 import daily_class_store, paper_evidence, report_inputs
    from trend_v3.collection_recovery import write_pool_record
    from trend_v3.paper_visual_revision import (
        bound_visual_pair,
        original_index,
        verified_visual_classes,
    )

    reports, run = hourly_command(tmp_path / "capture", DAY, BASIS)
    evidence = reports / "_evidence"
    name = "测试股票"
    submit_boards(
        run,
        group(
            name,
            market="CN",
            data_date=BASIS,
            temperature="热",
            version="v2",
            indicator=None,
        ),
    )
    run(
        "members",
        membership(
            name,
            f"{BASIS}T17:32",
            [
                member(
                    "600999.SH",
                    market="CN",
                    instrument_type="stock",
                    data_date=BASIS,
                    signals=["温转热"],
                    detail_source="fixture/stock",
                )
                | {"code": "600999.SH"}
            ],
            page_timestamp=f"{BASIS}T17:30+08:00",
            class_version="v2",
        ),
    )
    capture = daily_class_store.read_committed_capture(reports, evidence, DAY)
    assert capture["watermark"]["schema_version"] == 2
    assert capture["verified_frames"]
    originals = {
        ref: ((evidence / DAY / ref).read_bytes(), (evidence / DAY / ref).stat())
        for ref in capture["verified_frames"]
        if ref.startswith("capture-frames/")
    }
    assert originals

    def build(label):
        return report_inputs.build_report_inputs(
            reports,
            evidence,
            tmp_path / label,
            day=DAY,
            cutoff=CUTOFF,
            launch="f" * 32,
            launched_at=f"{BASIS}T16:00:00+08:00",
            revision="v01",
            release="a" * 40,
            source_release="b" * 40,
        )

    first = build("first")
    # A valid orphan changes directory contents and traversal order but belongs
    # to no committed watermark. It must have no effect on the capture.
    [unsealed] = capture["pool"]["member_observations"]
    write_pool_record(
        evidence / DAY / "pool",
        DAY,
        "member_observations",
        unsealed | {"observed_at": f"{BASIS}T17:33:00+08:00"},
    )
    second = build("second")
    assert {
        path.relative_to(first.parent): path.read_bytes()
        for path in first.parent.rglob("*")
        if path.is_file()
    } == {
        path.relative_to(second.parent): path.read_bytes()
        for path in second.parent.rglob("*")
        if path.is_file()
    }
    projection = json.loads((first / "reader-projection.json").read_bytes())
    assert [row["name"] for row in projection["long"]] == [name]
    assert projection["board_date"] is None
    parent = projection["collection"]["parent_board"]
    assert parent["data_date"] is None
    assert parent["group"] == "金融资产" and parent["temperature_schema"] == 1
    assert (
        paper_evidence.target(
            projection["collection"],
            "CN",
            paper_evidence.day(DAY),
        ).isoformat()
        == BASIS
    )
    [(path, _, _, _, card)] = list(paper_evidence.bridge_projection(projection))
    proof = projection["collection"]["evidence"][f"{path}/signal_events"]
    assert field_proof_matches(card, "signal_events", proof, BASIS)
    assert "/board_date" not in projection["collection"]["evidence"]
    evidence_fields = projection["collection"]["evidence"]
    assert card["trend"] == "温" and card["watch_eligible"] is True
    assert field_proof_matches(card, "trend", evidence_fields[f"{path}/trend"], BASIS)
    assert evidence_fields[f"{path}/trend"]["observed_at"] == f"{BASIS}T17:32:00+08:00"
    assert all(field.get("observed_at") for field in evidence_fields.values())
    assert not assess(projection)["complete"]  # No global strength was observed.
    markup = render(projection, TEMPLATE_PATH.read_text(encoding="utf-8"))
    assert "600999.SH" in markup and "测试股票" in markup
    draft = json.loads((first / "selection-draft.json").read_bytes())
    assert [instrument["id"] for instrument in draft["instruments"]] == ["600999.SH"]
    assert draft["field_records"] == {}
    [instrument] = draft["instruments"]
    assert (instrument["current"], instrument["labels"], instrument["previous"]) == (
        "温",
        ["温转热"],
        None,
    )
    assert instrument["data_date"] == BASIS
    assert instrument["detail_source"].startswith("frames/")
    assert instrument["state"] == "已触发"
    assert (
        draft["projection_sha256"]
        == sha256(
            (first / "reader-projection.json").read_bytes(),
        ).hexdigest()
    )
    _, manifest = bound_visual_pair(first, draft)
    indexed = original_index(manifest)
    assert set(
        verified_visual_classes(
            first.parent,
            draft,
            paper_evidence.instant(CUTOFF),
            projection["collection"]["parent_board"]["groups"],
        )
    ) == {name}
    component = json.loads((first / "component-observations.json").read_bytes())
    [observed] = component["records"]
    assert (observed["identity"], observed["class_page_position"]) == ("600999.SH", 1)
    for copied in (first.parent / "frames").iterdir():
        info = copied.stat()
        assert info.st_mode & 0o777 == 0o600 and info.st_nlink == 1
        assert all(info.st_ino != original.st_ino for _, original in originals.values())
        entry = indexed[f"frames/{copied.name}"]
        assert sha256(copied.read_bytes()).hexdigest() == entry["sha256"]
    for ref, (raw, original) in originals.items():
        assert (evidence / DAY / ref).read_bytes() == raw
        assert (evidence / DAY / ref).stat() == original


@pytest.fixture
def capture_builder(visual, tmp_path):  # noqa: F811
    from trend_v3.report_inputs import build_report_inputs

    reports, run = hourly_command(tmp_path / "capture", DAY, BASIS)
    evidence = reports / "_evidence"

    def build(label="input", **updates):
        options = {
            "day": DAY,
            "cutoff": CUTOFF,
            "launch": "f" * 32,
            "launched_at": f"{BASIS}T16:00:00+08:00",
            "revision": "v01",
            "release": "a" * 40,
            "source_release": "b" * 40,
        }
        return build_report_inputs(
            reports, evidence, tmp_path / label, **(options | updates)
        )

    return reports, evidence, run, build


def _submit_members(run, name, rows, minute=32, **scope):
    run(
        "members",
        membership(
            name,
            f"{BASIS}T17:{minute:02d}",
            rows,
            page_timestamp=f"{BASIS}T17:30+08:00",
            class_version="v2",
            **scope,
        ),
    )


def _stock(code="600999.SH"):
    return member(
        code,
        market="CN",
        instrument_type="stock",
        data_date=BASIS,
        signals=["温转热"],
        detail_source=f"fixture/{code}/detail",
    ) | {"code": code}


def test_committed_crypto_held_maps_detail_and_real_frame_time(capture_builder):
    _, _, run, build = capture_builder
    submit_boards(run, group("测试股票", market="CN", data_date=BASIS))
    frame_at = f"{DAY}T08:05:00+08:00"
    submitted = f"{DAY}T08:06:00+08:00"
    row = crypto_held_row("SOL", frame_at) | {"observed_at": submitted}
    run("held", {"observed_at": submitted, "observations": [row]},
        hour="08", slot_day=DAY, frame_at=frame_at)
    earlier = build("before-crypto-hold", cutoff=f"{DAY}T08:04:00+08:00")
    assert not (earlier / "held-exit-observations.json").exists()
    edition = build("after-crypto-hold", cutoff=f"{DAY}T08:08:00+08:00")
    manifest = json.loads((edition / "held-exit-observations.json").read_bytes())
    [entry] = manifest["records"]
    raw = (edition / entry["path"]).read_bytes()
    proof = json.loads(raw)
    assert manifest["schema"] == "trend-v3-held-exit-observations/v1"
    assert sha256(raw).hexdigest() == entry["sha256"]
    assert proof == {
        "code": "CC.SOLUSDT", "market": "CRYPTO", "instrument_id": "SOL",
        "instrument_type": "crypto", "data_date": BASIS, "surface": "official-detail",
        "updated_at": frame_at, "observed_at": frame_at, "labels": [],
        "temperature": "平",
        "frame": proof["frame"],
    }
    frame = edition / proof["frame"]["path"]
    assert frame.read_bytes() == b"fixture/held-crypto"
    assert proof["frame"]["sha256"] == sha256(frame.read_bytes()).hexdigest()


def test_committed_hk_etf_held_stays_out_of_formal_exit_inputs(capture_builder):
    from trend_v3.daily_class_store import read_committed_capture
    from trend_v3.paper_exit import OBSERVATIONS

    reports, evidence, run, build = capture_builder
    submit_boards(run, group("测试股票", market="CN", data_date=BASIS))
    at = f"{DAY}T08:05:00+08:00"
    etf = hk_held_row(at) | {
        "platform_id": "02800", "instrument_id": "2800.HK", "code": "HK.02800",
        "instrument_type": "etf",
    }
    result = run("held", {"observed_at": at, "observations": [etf]}, hour="08",
                 slot_day=DAY)
    assert result["status"] == "updated"
    capture = read_committed_capture(reports, evidence, DAY)
    [record] = capture["pool"]["held_observations"]
    assert (record["code"], record["instrument_id"], record["instrument_type"]) == (
        "HK.02800", "2800.HK", "etf",
    )
    assert "surface" not in record
    edition = build("after-hk-etf-hold", cutoff=f"{DAY}T08:06:00+08:00")
    assert not (edition / OBSERVATIONS).exists()


@pytest.mark.parametrize(("temperature", "labels", "reason", "hk_calendar"), [
    ("温", ["右侧结束"], "右侧结束", "verified"),
    ("温", ["危险信号"], "危险信号", "verified"),
    ("平", [], "当期个股温度为平", "verified"),
    ("凉", [], None, "verified"),
    ("平", [], None, "missing"),
    ("平", [], None, "changed"),
], ids=["right-side-end", "danger", "flat", "jumps-to-cool", "missing-hk-calendar",
        "non-builtin-hk-calendar"])
def test_hk_held_capture_freezes_stock_exits_independently(
    capture_builder, monkeypatch, temperature, labels, reason, hk_calendar,
):
    from trend_v3 import paper_exit

    _, _, run, build = capture_builder
    submit_boards(run, group("测试股票", market="CN", data_date=BASIS))
    at = f"{DAY}T08:05:00+08:00"
    stock = stock_held_row(at)
    hk = hk_held_row(at) | {"temperature": temperature, "signals": labels}
    for row in (stock, hk):
        run("held", {"observed_at": at, "observations": [row]}, hour="08", slot_day=DAY)
    edition = build("mixed-stock-holdings", cutoff=f"{DAY}T08:06:00+08:00")
    manifest = json.loads((edition / paper_exit.OBSERVATIONS).read_bytes())
    records = {}
    for entry in manifest["records"]:
        raw = (edition / entry["path"]).read_bytes()
        assert sha256(raw).hexdigest() == entry["sha256"]
        row = json.loads(raw)
        records[row["market"]] = row
    assert set(records) == {"CN", "HK"}
    assert records["HK"]["instrument_id"] == "9990.HK"
    assert records["HK"]["observed_at"] == at
    assert (edition / records["HK"]["frame"]["path"]).read_text() == hk["source"]

    origins = [{
        "code": row["code"], "instrument_id": row["instrument_id"],
        "market": row["market"], "state": "pending", "quantity": "100",
        "origin": {"opened_at": f"{BASIS}T09:30:00+08:00", "temperature": "温"},
    } for row in (stock, hk)]
    monkeypatch.setattr(paper_exit, "stock_origins", lambda *_: origins)
    projection = json.loads((edition / "reader-projection.json").read_bytes())
    calendars = projection["collection"]["target_evidence"]
    if hk_calendar == "missing":
        del calendars["HK"]
    elif hk_calendar == "changed":
        calendars["HK"]["source"] = "different-calendar"
    frozen = paper_exit.freeze_exits(
        edition, edition, projection, manifest["revision"], manifest["source_release"],
        capture={key: manifest[key] for key in ("revision", "source_release")},
    )
    cn_row, hk_row = frozen["rows"]
    assert cn_row["state"] == "due"
    if hk_calendar != "verified":
        assert hk_row["state"] == "pending"
        assert hk_row["reason"] == "exit_market_calendar_unverified"
        assert "proof" not in hk_row
    else:
        assert hk_row["state"] == ("due" if reason else "clear")
        assert paper_exit.exit_reasons(hk_row) == ([reason] if reason else [])


@pytest.mark.parametrize(("case", "want_state"), [
    ("cn-start", "due"), ("hk-half-day-clear", "clear"),
    ("before-start", "pending"), ("no-update", "pending"),
    ("before-half-day-close", "pending"), ("inverse", "pending"), ("us", "pending"),
])
def test_formal_exit_freezes_only_verified_evening_stock_readings(
    tmp_path, monkeypatch, case, want_state,
):
    from test_collection_recovery import private

    from trend_v3 import paper_exit

    report_day, basis = "2026-12-25", "2026-12-24"
    cutoff = f"{basis}T18:08:00+08:00"
    release = "a" * 40
    holding = {"code": "HK.09990", "market": "HK", "instrument_id": "9990.HK"}
    at = f"{basis}T18:05:00+08:00"
    updated = f"{basis}T12:10:00+08:00"
    if case == "cn-start":
        holding = {"code": "SZ.300999", "market": "CN", "instrument_id": "300999.SZ"}
        at, updated = f"{basis}T16:00:00+08:00", f"{basis}T15:00:00+08:00"
    elif case == "inverse":
        holding.update(code="HK.07376", instrument_id="7376.HK", product="etf",
                       inverse_factor=-1, currency="HKD", direction="long")
    elif case == "us":
        holding.update(code="US.ABC", market="US", instrument_id="ABC")
    elif case == "before-start":
        at = f"{basis}T15:59:59+08:00"
    elif case == "before-half-day-close":
        updated = f"{basis}T12:09:59+08:00"
    origin = {"opened_at": f"{basis}T09:30:00+08:00"}
    monkeypatch.setattr(paper_exit, "stock_origins", lambda *_: [
        holding | {"origin": origin, "state": "pending"},
    ])
    frame = tmp_path / "held-exit-evening.png"
    frame.write_bytes(b"synthetic evening detail")
    frame.chmod(0o600)
    observation = {
        "code": holding["code"], "market": holding["market"],
        "instrument_id": holding["instrument_id"],
        "instrument_type": holding.get("product", "stock"),
        "data_date": basis, "surface": "official-detail", "observed_at": at,
        "temperature": "温",
        "labels": [] if case == "hk-half-day-clear" else ["危险信号"],
        "frame": {"path": frame.name, "sha256": sha256(frame.read_bytes()).hexdigest()},
        **({} if case == "no-update" else {"updated_at": updated}),
    }
    name = "held-exit-evening.json"
    private(tmp_path / name, observation)
    proof_digest = sha256((tmp_path / name).read_bytes()).hexdigest()
    private(tmp_path / paper_exit.OBSERVATIONS, {
        "schema": paper_exit.OBSERVATION_SCHEMA, "report_date": report_day,
        "cutoff": cutoff, "revision": "v01", "source_release": release, "records": [
            {"path": name, "sha256": proof_digest},
        ],
    })
    projection = {"date": report_day, "cutoff": cutoff,
                  "collection": builtin_applicability(report_day)}
    frozen = paper_exit.freeze_exits(
        tmp_path, tmp_path, projection, "v01", release,
        capture={"revision": "v01", "source_release": release},
    )
    [row] = frozen["rows"]
    assert row["state"] == want_state
    if want_state == "pending":
        assert "proof" not in row and "reason" not in row
    else:
        assert row["proof"]["observed_at"] == at


def test_missing_held_reading_has_same_reason_in_reader_approval_and_feishu(
    tmp_path, monkeypatch,
):
    from trend_v3 import paper_exit
    from trend_v3.interactive_notify import _build_feishu_card
    from trend_v3.paper_approval import ApprovalService
    from trend_v3.paper_authority import delivery_card
    from trend_v3.paper_public import render_exits

    cutoff = f"{DAY}T08:05:00+08:00"
    text = "持仓详情还没读到，每小时自动重试；收到登录二维码请扫码"
    release = "a" * 40
    reason = "exit_reading_missing"
    holdings = [
        ("SZ.300999", "CN", "300999.SZ", {}),
        ("HK.09990", "HK", "9990.HK", {}),
        ("CC.SOLUSDT", "CRYPTO", "SOL", {"product": "crypto", "direction": "short"}),
        ("SZ.300998", "CN", "300998.SZ", {"origin": None}),
        ("US.ABC", "US", "ABC", {}),
        ("HK.07376", "HK", "7376.HK", {"product": "etf", "inverse_factor": -1,
                                     "direction": "long", "currency": "HKD"}),
    ]

    def origins(*_):
        return [{
            "code": code, "market": market, "instrument_id": instrument,
            "position": code, "state": "pending",
            **({"origin": {"opened_at": f"{BASIS}T09:30:00+08:00"}}
               if extra.get("origin", True) else {}),
            **{key: value for key, value in extra.items() if key != "origin"},
        } for code, market, instrument, extra in holdings]

    def freeze(collection):
        projection = {"date": DAY, "cutoff": cutoff, "collection": collection}
        return paper_exit.freeze_exits(
            tmp_path, tmp_path, projection,
            "v01", release, capture={"revision": "v01", "source_release": release},
        )["rows"]

    monkeypatch.setattr(paper_exit, "stock_origins", origins)
    collection = builtin_applicability(DAY)
    reasons = {row["code"]: row.get("reason") for row in freeze(collection)}
    assert reasons == {
        "SZ.300999": reason, "HK.09990": reason, "CC.SOLUSDT": reason,
        "SZ.300998": None, "US.ABC": None, "HK.07376": None,
    }
    del collection["target_evidence"]["HK"]
    public = paper_exit.public_exits(freeze(collection), include_position=True)
    assert render_exits(public) == (
        '<ul class="paper-exits">'
        f'<li>SZ.300999 · 退出待核 · {text}</li>'
        '<li>HK.09990 · 退出待核 · 缺市场日历</li>'
        f'<li>CC.SOLUSDT · 退出待核 · {text}</li>'
        '<li>SZ.300998 · 退出待核</li>'
        '<li>US.ABC · 退出待核</li><li>HK.07376 · 退出待核</li></ul>'
    )
    plan = {"id": "plan", "lines": [], "report_version": "v01", "held_exits": public}
    printed = delivery_card(plan, historical=True, include_observations=True)
    assert f"SZ.300999 | 退出待核 | {text}" in printed
    assert "HK.09990 | 退出待核 | 缺市场日历" in printed
    items = list(ApprovalService._exit_items(None, None, None, plan, {}, None))
    assert {row["code"] for row in items if row["reason_text"] == text} == {
        "SZ.300999", "CC.SOLUSDT",
    }
    assert next(row["reason_text"] for row in items if row["code"] == "HK.09990") == (
        "原持仓或退出条件待核"
    )
    card = _build_feishu_card(
        {"report_date": DAY, "revision": "v01", "items": items},
        report_link="", window_stage="execution",
    )
    displayed = [element["content"] for element in card["elements"]
                 if element.get("tag") == "markdown" and text in element["content"]]
    assert len(displayed) == 2
    assert any("SZ.300999" in item for item in displayed)
    assert any("CC.SOLUSDT" in item for item in displayed)


@pytest.mark.parametrize("crypto_rejected", [False, True])
def test_held_report_input_keeps_valid_market_after_other_market_rejected(
    capture_builder, crypto_rejected, monkeypatch,
):
    _, _, run, build = capture_builder
    submit_boards(run, group("测试股票", market="CN", data_date=BASIS))
    at = f"{DAY}T08:05:00+08:00"
    stock = stock_held_row(at)
    crypto = crypto_held_row("SOL", at)
    invalid, valid = (crypto, stock) if crypto_rejected else (stock, crypto)
    with pytest.raises(AssertionError, match="invalid .*held observation"):
        bad = invalid | {"data_date": "2026-12-13"}
        run("held", {"observed_at": at, "observations": [bad]}, hour="08", slot_day=DAY)
    run("held", {"observed_at": at, "observations": [valid]}, hour="08", slot_day=DAY)
    before = build("before-held", cutoff=f"{DAY}T08:04:00+08:00")
    assert not (before / "held-exit-observations.json").exists()
    after = build("after-held", cutoff=f"{DAY}T08:06:00+08:00")
    manifest = json.loads((after / "held-exit-observations.json").read_bytes())
    [entry] = manifest["records"]
    raw = (after / entry["path"]).read_bytes()
    assert sha256(raw).hexdigest() == entry["sha256"]
    record = json.loads(raw)
    assert {key: record[key] for key in (
        "market", "instrument_type", "instrument_id", "code", "data_date",
        "surface", "updated_at", "observed_at", "temperature",
    )} == {key: valid[key] for key in (
        "market", "instrument_type", "instrument_id", "code", "data_date",
        "surface", "updated_at", "observed_at", "temperature",
    )}
    assert record["labels"] == valid["signals"]
    assert (after / record["frame"]["path"]).read_text() == valid["source"]

    from trend_v3 import paper_exit

    # Supply the two verified origins independently of the capture under test.
    origins = [{
        "code": row["code"], "instrument_id": row["instrument_id"],
        "market": row["market"], "state": "pending", "quantity": "100",
        "origin": {"opened_at": f"{BASIS}T09:30:00+08:00"},
    } for row in (stock, crypto)]
    origins[1].update(product="crypto", direction="short")
    monkeypatch.setattr(paper_exit, "stock_origins", lambda *_: origins)
    projection = json.loads((after / "reader-projection.json").read_bytes())
    frozen = paper_exit.freeze_exits(
        after, after, projection, manifest["revision"], manifest["source_release"],
        capture={key: manifest[key] for key in ("revision", "source_release")},
    )
    assert {row["code"]: row["state"] for row in frozen["rows"]} == {
        valid["code"]: "due", invalid["code"]: "pending",
    }


def _read_directory(edition):
    return tuple(
        json.loads((edition / name).read_bytes())
        for name in (
            "reader-projection.json",
            "selection-draft.json",
            "visual-session.json",
        )
    )


@pytest.mark.parametrize(("case", "reason"), [
    ("partial", "partial_coverage"),
    ("unknown", "unknown_class_scope"),
    ("updating", "updating"),
    ("calendar", "market_date_pending"),
])
def test_pending_class_keeps_reader_seat_without_opening(capture_builder, case, reason):
    from collection import dated_projection, reader_directions
    from render_report import TEMPLATE_PATH, render
    from test_daily_tab_schedule import board

    from trend_v3.paper_evidence import instant, parent_class_entry_gap
    from trend_v3.paper_visual_revision import matches_projection

    _, _, run, build = capture_builder
    complete, pending = "成分完整", "成分待核"
    common = {"market": "CN", "data_date": BASIS, "temperature": "热", "version": "v2"}
    ready = group(complete, strength=85, **common)
    waiting = group(pending, strength=95, **common)
    options = {}
    if case == "unknown":
        del waiting["market"]
    if case == "updating":
        waiting["indicator"] = "flashing_yellow"
    if case == "calendar":
        waiting["market"] = "HK"
        run("board", board(f"{BASIS}T17:31", f"{BASIS}T17:30+08:00", [ready, waiting]))
        proof = builtin_applicability(DAY)["target_evidence"]["CN"]
        options["calendar"] = {"targets": {"CN": BASIS}, "target_evidence": {
            "CN": proof | {"acquired_at": CUTOFF},
        }}
    else:
        submit_boards(run, ready, waiting)
    _submit_members(run, complete, [_stock()])
    if case in {"partial", "updating"}:
        _submit_members(run, pending, [_stock("600997.SH")], complete=case != "partial")
    report, draft, session = _read_directory(build(**options))
    collection = report["collection"]
    assert collection["pending_classes"] == {pending: reason}
    entry = {"direction": "long", "target_day": BASIS}
    assert parent_class_entry_gap(report, entry | {"group": pending}) == (
        "parent_market_data_unverified"
    )
    ready_entry = entry | {"group": complete, "market": "CN"}
    assert parent_class_entry_gap(report, ready_entry) is None
    selected = [r["id"] for r in draft["instruments"] if r["selected_new_position"]]
    assert selected == ["600999.SH"]
    rows = {r["name"]: r for r in collection["parent_board"]["groups"]}
    row = rows[pending]
    assert row["state"] == "pending"
    visual_rows = session["board"]["rows"]
    version = next(r["version_key"] for r in visual_rows if r["name"] == pending)
    scope = (waiting.get("market"), BASIS, version, "long")
    window = (instant(f"{BASIS}T16:00:00+08:00"), instant(CUTOFF))
    assert not matches_projection(row, scope, *window)
    if case == "partial":
        assert matches_projection(row | {"state": "verified"}, scope, *window)
    projected, _ = dated_projection(report)
    groups, ranked = reader_directions(projected)
    assert ranked is True
    date_note = f"更新日期 {BASIS}"
    seats = [(g["name"], g["seat"], g["_class_date_note"]) for _, g in groups["long"]]
    assert seats == [(pending, 1, date_note), (complete, 2, date_note)]
    markup = render(report, TEMPLATE_PATH.read_text(encoding="utf-8"))
    pattern = r'<details class="class-row"[^>]*>\s*<summary>(.*?)</summary>'
    summaries = re.findall(pattern, markup, re.S)
    assert len(summaries) == 2
    for summary, name, rank in zip(summaries, (pending, complete), ("01", "02")):
        assert f'<span class="class-name">{name}</span>' in summary
        assert f'组内排名</span><span class="number">{rank}</span>' in summary

    row.pop("board_state")
    rows[complete]["board_state"] = "pending"
    directions, ranked = reader_directions(report)
    assert not directions["long"] and ranked is False


def test_complete_board_hides_pending_class_without_row_source(capture_builder):
    from collection import dated_projection, reader_directions

    from trend_v3.paper_evidence import parent_class_entry_gap

    _, _, run, build = capture_builder
    ready, missing = "来源已核", "缺少行来源"
    common = {"market": "CN", "data_date": BASIS, "temperature": "热", "version": "v2"}
    unverified = group(missing, strength=95, **common)
    del unverified["source"]
    submit_boards(run, group(ready, strength=85, **common), unverified)
    _submit_members(run, ready, [_stock()])
    report, _, _ = _read_directory(build())

    collection = report["collection"]
    parent = collection["parent_board"]
    assert parent["complete"] is True
    row = next(row for row in parent["groups"] if row["name"] == missing)
    assert "source" not in row and row["state"] == "pending"
    assert missing in collection["pending_classes"]
    entry = {"group": missing, "direction": "long", "market": "CN", "target_day": BASIS}
    assert parent_class_entry_gap(report, entry) == "parent_market_data_unverified"
    projected, _ = dated_projection(report)
    groups, ranked = reader_directions(projected)
    assert [row["name"] for _, row in groups["long"]] == [ready]
    assert ranked is False


SCENARIOS = [
    ("composite", ["600999.SH"]),
    ("subpool", ["600999.SH"]),
    ("options", []),
    ("breadcrumb", ["CRYPTO.BTC/USDT"]),
    ("inverse", ["7376.HK"]),
    ("updating", []),
    ("partial", []),
    ("withdrawn", []),
    ("unknown", []),
]


@pytest.mark.parametrize(("scenario", "openable"), SCENARIOS)
def test_scenario(capture_builder, scenario, openable, *, carry=False):
    from test_daily_tab_schedule import board

    _, _, run, build = capture_builder
    names = {"inverse": "香港ETF", "breadcrumb": "测试加密大类"}
    name = names.get(scenario, "测试组合")
    market = {
        "composite": None,
        "inverse": "HK",
        "breadcrumb": "加密币",
    }.get(scenario, "CN")
    short = scenario in {"inverse", "breadcrumb"}
    parent = group(
        name,
        market=market,
        strength=12 if short else 80,
        data_date=BASIS,
        temperature="凉" if short else "热",
        version="v2",
    )
    if scenario == "unknown":
        del parent["market"]
    submit_boards(run, parent)
    if scenario in ("subpool", "inverse", "partial"):
        inverse = scenario == "inverse"
        kind, child = (
            ("etf_group", "香港反向做空ETF") if inverse else ("industry", "行业甲")
        )
        first = member(
            child,
            market=market,
            instrument_type=kind,
            name=child,
            data_date=BASIS,
            temperature="热",
            inverse_proxy=inverse,
            signals=["温转热"],
        )
        second = first | {"name": "行业乙", "instrument_id": "行业乙"}
        scope = {"breadcrumb": "金融资产 > 香港ETF"} if inverse else {}
        _submit_members(
            run,
            name,
            [first, second] if scenario == "partial" else [first],
            subpool_directory=True,
            **scope,
        )
        hits = [_stock("600998.SH") | {"signals": [], "strength": 75}, _stock()]
        if inverse:
            hits = [
                member(
                    token,
                    market="HK",
                    instrument_type="etf",
                    name=f"测试反向ETF {token}",
                    data_date=BASIS,
                    temperature="热",
                    signals=["温转热"],
                    inverse_factor=-1,
                    currency="HKD",
                    detail_source=f"fixture/{token}/detail",
                )
                | {"code": token}
                for token in ("7376.HK", "9999.HK")
            ]
        _submit_members(
            run,
            name,
            hits,
            33,
            page="subpool_components",
            subpool=child,
            subpool_identity=[market, kind, child],
            **scope,
        )
    elif scenario == "options":
        series = member(
            "TEST-SERIES",
            market="CN",
            name="测试期权系列",
            instrument_type="option_series",
            data_date=BASIS,
            temperature="热",
            signals=["温转热"],
        )
        _submit_members(run, name, [series])
        contract = member(
            "TEST-OPTION",
            market="CN",
            instrument_type="option",
            data_date=BASIS,
            signals=["温转热"],
            expiry_group="2027年03月",
        )
        _submit_members(
            run,
            name,
            [contract],
            33,
            page="series_components",
            series=series["name"],
            series_identity=["CN", "option_series", series["instrument_id"]],
            expiry_groups=[{"name": "2027年03月", "count": 1}],
        )
    elif scenario == "breadcrumb":
        btc = member(
            "CRYPTO.BTC/USDT",
            market=market,
            instrument_type="crypto spot",
            data_date=BASIS,
            strength=15,
            temperature="寒",
            signals=["凉转寒"],
            detail_source="fixture/btc/detail",
        ) | {"code": "CRYPTO.BTC/USDT", "currency": "USDT"}
        _submit_members(
            run,
            name,
            [
                btc
                | {
                    "instrument_id": "CRYPTO.ETH/USDT",
                    "code": "CRYPTO.ETH/USDT",
                    "signals": [],
                    "strength": 25,
                },
                btc,
            ],
            subpool_directory=False,
            directory_group="加密币",
            breadcrumb="金融资产 > 加密币",
        )
    elif scenario != "unknown":
        _submit_members(run, name, [_stock(), _stock("600998.SH") | {"strength": 79}])
    options = {}
    if scenario in {"updating", "withdrawn"}:
        rows = (
            [parent | {"indicator": "flashing_yellow"}]
            if scenario == "updating"
            else [
                group(
                    "另一类", market="CN", data_date=BASIS, strength=50, version="v2"
                ),
            ]
        )
        run(
            "board",
            board(f"{BASIS}T18:01", f"{BASIS}T17:59+08:00", rows),
            hour="18",
            options=("--builtin-calendars",),
        )
        options["cutoff"] = f"{BASIS}T18:02+08:00"
    edition = build(**options)
    report, draft, session = _read_directory(edition)
    assert [
        row["id"] for row in draft["instruments"] if row["selected_new_position"]
    ] == openable
    if scenario == "withdrawn" and not carry:
        assert not report["long"]
        assert report["collection"]["pending_classes"][name] == "board_withdrawn"
        return
    [section] = report["short" if short else "long"]
    if scenario == "partial":
        assert section["subpool_coverage"]["pending_subpools"] == ["行业乙"]
    if scenario == "options":
        assert [row["instrument_id"] for row in section["direct"]] == ["TEST-OPTION"]
        assert session["series_observations"][0]["series_identity"][-1] == "TEST-SERIES"
    if scenario == "breadcrumb":
        assert draft["instruments"][0]["path"] == ["金融资产", "加密币", name]
    if scenario in {"breadcrumb", "subpool"}:
        [page] = report["signal_search"]["component_pages"]
        [unverified, verified] = page["members"]
        assert (unverified["state"], unverified["class_page_position"]) == (
            "pending",
            1,
        )
        assert unverified["class_page_strength"] is None
        assert (verified["state"], verified["class_page_position"]) == ("verified", 2)
        [score] = json.loads((edition / "component-observations.json").read_bytes())[
            "records"
        ]
        assert score["identity"] == openable[0] and score["class_page_position"] == 2
    if scenario == "inverse":
        from collection import verified_inverse_etf_card

        assert section["direct"][0]["currency"] == "HKD"
        assert verified_inverse_etf_card(section, section["direct"][0], "short")
        assert section["coverage"]["state"] == "complete"
        assert "/short/0/coverage" not in report["collection"]["evidence"]
        [page] = report["signal_search"]["component_pages"]
        [inverse_row] = [row for row in page["members"] if row["code"] == "7376.HK"]
        assert inverse_row["state"] == "pending"
        assert inverse_row["class_page_strength"] is None
        assert not (edition / "component-observations.json").exists()
        [raw] = [
            row for observation in session["subpool_observations"]
            for row in observation["raw_members"] if row["code"] == "7376.HK"
        ]
        assert raw["strength"] == "83"
        from trend_v3.paper_hk_inverse import retain_proxies

        [leaf] = session["subpool_observations"]
        hk_proof = report["collection"]["target_evidence"]["HK"]
        assert leaf["target_evidence"]["HK"] == hk_proof
        observations = [
            card | {"identity": card["code"], "group": name, "state": "unknown",
                    "direction": "short", "section": "大类直属", "target_day": BASIS,
                    "projection_path": f"/short/0/direct/{index}"}
            for index, card in enumerate(section["direct"])
        ]
        selection = draft | {"daily_bridge": {"observations": observations}}
        retain_proxies(edition, report, selection)
        assert {row["code"]: row["state"] for row in observations} == {
            "7376.HK": "qualified", "9999.HK": "unknown",
        }
    if scenario in {"updating", "partial", "unknown"} and not carry:
        from trend_v3.paper_evidence import parent_class_entry_gap

        assert section["coverage"]["state"] == "pending"
        assert (
            parent_class_entry_gap(
                report,
                {
                    "group": name,
                    "market": "CN",
                    "direction": "long",
                    "target_day": BASIS,
                },
            )
            == "parent_market_data_unverified"
        )
    if scenario in {"updating", "withdrawn"} and carry:
        assert section["coverage"]["state"] == "complete"
        assert name not in report["collection"]["pending_classes"]
    if scenario == "updating":
        [card] = section["direct"]
        assert (
            card["instrument_id"],
            card["signal_events"],
            card["watch_eligible"],
        ) == (
            "600999.SH",
            ["温转热"],
            carry,
        )


@pytest.mark.parametrize(("scenario", "openable"), SCENARIOS)
def test_scenario_with_late_calendar(capture_builder, scenario, openable):
    reports, evidence, run, build = capture_builder
    builtin = builtin_applicability(DAY)
    late = builtin | {"target_evidence": {
        key: proof | {"acquired_at": CUTOFF}
        for key, proof in builtin["target_evidence"].items()
    }}

    def bare(action, payload, *, options=(), **kwargs):
        if action == "board":
            payload.pop("applicability", None)
        options = tuple(option for option in options if option != "--builtin-calendars")
        return run(action, payload, options=options, **kwargs)

    def with_calendar(**kwargs):
        return build(calendar=late, **kwargs)

    carry = scenario in {"updating", "withdrawn"}
    test_scenario(
        (reports, evidence, bare, with_calendar), scenario,
        ["600999.SH"] if carry else openable, carry=carry,
    )


@pytest.mark.parametrize("case", ["both", "cn-only", "withdrawn"])
def test_late_calendar_resolves_each_composite_member(capture_builder, case):
    from test_daily_tab_schedule import board

    reports, evidence, run, build = capture_builder
    name, holiday = "测试组合", "2026-12-11"
    parent = group(name, market=None, data_date=BASIS, temperature="热", version="v2")
    reading = board(f"{BASIS}T17:31", f"{BASIS}T17:30+08:00", [parent])
    del reading["applicability"]
    builtin = builtin_applicability(DAY)["target_evidence"]
    if case == "withdrawn":
        reading["applicability"] = {
            "targets": {"CN": BASIS, "HK": holiday},
            "target_evidence": {"CN": builtin["CN"],
                                "HK": builtin["HK"] | {"sessions": [holiday]}},
        }
    run("board", reading)
    hk = _stock("09999.HK") | {"market": "HK", "data_date": holiday}
    rows = [_stock(), hk]
    if case == "withdrawn":
        rows.append(member("SERIES", name="SERIES", market="CN", data_date=BASIS,
                           instrument_type="option_series", signals=["温转热"]))
    _submit_members(run, name, rows)
    if case == "withdrawn":
        from trend_v3.daily_class_store import read_daily_json

        _submit_members(run, name, [hk | {"withdrawn": True}], 33, complete=False)
        contract = member("OPTION", market="CN", instrument_type="option",
                          data_date=BASIS, expiry_group="2027年03月")
        _submit_members(run, name, [contract], 34, page="series_components",
                        series="SERIES",
                        series_identity=["CN", "option_series", "SERIES"],
                        expiry_groups=[{"name": "2027年03月", "count": 1}])
        gaps = read_daily_json(reports, evidence, DAY)["classes"][name]["gaps"]
        assert "member_withdrawn" in {gap["reason"] for gap in gaps}
    days = {"CN": BASIS} if case == "cn-only" else {"CN": BASIS, "HK": holiday}
    calendar = {"targets": days, "target_evidence": {
        market: builtin[market] | {"sessions": [target], "acquired_at": CUTOFF}
        for market, target in days.items()
    }}
    report, draft, _ = _read_directory(build(calendar=calendar))
    pending = report["collection"]["pending_classes"]
    opened = [row["id"] for row in draft["instruments"] if row["selected_new_position"]]
    if case == "both":
        assert name not in pending and set(opened) == {"600999.SH", "09999.HK"}
    else:
        assert pending[name] == "capture_pending" and not opened


def test_threshold_and_stable_ties(capture_builder):
    from collection import threshold_groups

    _, _, run, build = capture_builder
    rows = [
        ("只差一点", 79.99),
        ("并列乙", 80),
        ("高", 95),
        ("并列甲", 80),
        ("边界", 20),
        ("略高", 20.01),
        ("零", 0),
        ("同为零", 0),
    ]
    submit_boards(
        run,
        *(
            group(
                name,
                market="CN",
                data_date=BASIS,
                strength=strength,
                version="v2",
                temperature="热" if strength >= 80 else "凉",
            )
            for name, strength in rows
        ),
    )
    report, draft, _ = _read_directory(build())
    with pytest.raises(ValueError, match="Independent complete parent board pending"):
        threshold_groups(report)
    for direction, expected in (
        ("long", ["高", "并列乙", "并列甲"]),
        ("short", ["零", "同为零", "边界"]),
    ):
        assert [row["name"] for row in report[direction]] == expected
    assert draft["instruments"] == []


@pytest.mark.parametrize("kind", ["pool", "frame_digest", "frame_mode", "frame_links"])
def test_damaged_committed_capture_leaves_no_output(capture_builder, tmp_path, kind):
    from trend_v3.daily_class_store import DailyJsonCorruptError, read_committed_capture

    reports, evidence, run, build = capture_builder
    submit_boards(run, group("测试股票", market="CN", data_date=BASIS, version="v2"))
    capture = read_committed_capture(reports, evidence, DAY)
    if kind == "pool":
        pool = (
            evidence
            / DAY
            / "pool"
            / capture["watermark"]["committed_pool_files"][0]["file"]
        )
        pool.write_bytes(pool.read_bytes() + b" ")
    else:
        ref = next(
            ref
            for ref in capture["verified_frames"]
            if ref.startswith("capture-frames/")
        )
        frame = evidence / DAY / ref
        if kind == "frame_digest":
            frame.write_bytes(frame.read_bytes() + b"x")
        elif kind == "frame_mode":
            frame.chmod(0o640)
        else:
            (tmp_path / "hardlink").hardlink_to(frame)
    with pytest.raises((ValueError, PermissionError, DailyJsonCorruptError)):
        build()
    assert not (tmp_path / "input").exists()
    assert not list(tmp_path.glob(".report-inputs-*"))


def test_cutoff_excludes_future_observation(capture_builder):
    _, _, run, build = capture_builder
    name = "测试股票"
    submit_boards(
        run, group(name, market="CN", data_date=BASIS, temperature="热", version="v2")
    )
    _submit_members(run, name, [_stock()], minute=45)
    report, draft, session = _read_directory(build())
    assert draft["instruments"] == report["long"][0]["direct"] == []
    assert "member_observations" not in session


def test_report_uses_same_late_calendar_for_projection_and_candidates(capture_builder):
    from test_daily_tab_schedule import board

    _, _, run, build = capture_builder
    name = "测试组合"
    parent = group(name, market=None, data_date=BASIS, temperature="热", version="v2")
    reading = board(f"{BASIS}T17:31", f"{BASIS}T17:30+08:00", [parent])
    del reading["applicability"]
    run("board", reading)
    _submit_members(run, name, [_stock()])
    before, draft, _ = _read_directory(build("before"))
    assert before["collection"]["pending_classes"][name] == "market_date_pending"
    assert not any(row["selected_new_position"] for row in draft["instruments"])

    builtin = builtin_applicability(DAY)
    proof = builtin["target_evidence"]["CN"] | {"acquired_at": CUTOFF}
    late = {"targets": {"CN": BASIS}, "target_evidence": {"CN": proof}}
    after, draft, session = _read_directory(build("after", calendar=late))
    assert after["collection"]["target_evidence"] == session["board"]["calendar_proofs"]
    assert after["collection"]["targets"] == session["board"]["calendar_targets"]
    assert after["collection"]["target_evidence"]["CN"] == proof
    assert before["long"][0]["data_date"] == after["long"][0]["data_date"] == BASIS
    assert [
        row["id"] for row in draft["instruments"] if row["selected_new_position"]
    ] == [
        "600999.SH",
    ]


def test_publisher_late_calendar_applies_hk_half_day_close(
    visual, tmp_path, monkeypatch,  # noqa: F811
):
    from test_daily_tab_schedule import board

    monkeypatch.syspath_prepend(str(SERVICE / "host"))
    from daily_publisher import _build, _calendar

    day, target = "2027-02-06", "2027-02-05"
    reports, run = hourly_command(tmp_path / "capture", day, target)
    names = {"到收盘": ("09999.HK", "12:10"), "早于收盘": ("09998.HK", "12:09")}
    parents = [
        group(name, market="HK", data_date=target, temperature="热", version="v2")
        for name in names
    ]
    reading = board(f"{target}T17:31", f"{target}T17:30+08:00", parents)
    del reading["applicability"]
    run("board", reading)
    for name, (code, clock) in names.items():
        result = run("members", membership(
            name,
            f"{target}T17:32",
            [member(
                code, market="HK", data_date=target, instrument_type="stock",
                signals=["温转热"], detail_source=f"fixture/{code}/detail",
            ) | {"code": code}],
            page_timestamp=f"{target}T{clock}+08:00",
            class_version="v2",
        ))
        assert result["raw_complete"] is True
        assert result["members"] == []

    cutoff = datetime.fromisoformat(f"{target}T17:40:00+08:00")
    calendar = _calendar(day, {}, cutoff, cutoff)
    assert calendar["targets"].get("HK") == target
    proof = builtin_applicability(day)["target_evidence"]["HK"]
    acquired_proof = proof | {"acquired_at": cutoff.isoformat()}
    assert calendar["target_evidence"]["HK"] == acquired_proof
    edition = _build(
        SERVICE, reports, reports / "_evidence", tmp_path / "input",
        day=day, cutoff=cutoff.isoformat(), launch="f" * 32,
        launched_at=f"{target}T16:00:00+08:00", revision="v01",
        release="a" * 40, source_release="a" * 40, calendar=calendar,
    )
    report, draft, session = _read_directory(edition)
    assert report["collection"]["target_evidence"]["HK"] == acquired_proof
    scans = {scan["group"]: scan for scan in session["member_observations"]}
    accepted = scans["到收盘"]
    assert accepted["complete"] is True
    assert [row["instrument_id"] for row in accepted["members"]] == ["09999.HK"]
    early = scans["早于收盘"]
    assert early["raw_complete"] is True and early["complete"] is False
    assert early["members"] == []
    [rejected] = early["missing_date_proof_members"]
    assert rejected["instrument_id"] == "09998.HK"
    assert rejected["calendar_invalidation_reason"] == "close_floor_not_met"
    assert [
        row["id"] for row in draft["instruments"] if row["selected_new_position"]
    ] == ["09999.HK"]


@pytest.mark.parametrize(
    ("row_date", "reason"),
    [("2026-12-25", None), ("2026-12-24", "market_date_pending")],
    ids=["latest-stock-day", "lagging-stock-day"],
)
def test_composite_class_date_uses_latest_stock_day(visual, row_date, reason):  # noqa: F811
    from trend_v3.report_inputs import _class_reason

    parent = group("测试组合", market=None, data_date=row_date, temperature="热")
    targets = {
        "CN": "2026-12-25", "HK": "2026-12-24", "US": "2026-12-24",
        "加密币": "2026-12-26",
    }
    assert _class_reason(parent, {"complete": True}, "complete", [], targets) == reason


def test_composite_retains_actual_lagging_date_without_openings(capture_builder):
    from test_daily_tab_schedule import board

    _, _, run, build = capture_builder
    name, actual = "测试组合", "2026-12-11"
    parent = group(name, market=None, data_date=actual, temperature="热", version="v2")
    reading = board(f"{BASIS}T17:31", f"{BASIS}T17:30+08:00", [parent])
    del reading["applicability"]
    run("board", reading)
    hk = member(
        "09999.HK",
        market="HK",
        instrument_type="stock",
        data_date=actual,
        signals=["温转热"],
        detail_source="fixture/hk-detail",
    ) | {"code": "09999.HK"}
    _submit_members(run, name, [hk])
    proofs = builtin_applicability(DAY)["target_evidence"]
    late = {
        "targets": {"HK": actual, "CN": BASIS},
        "target_evidence": {
            "CN": proofs["CN"] | {"acquired_at": CUTOFF},
            "HK": proofs["HK"] | {"acquired_at": CUTOFF, "sessions": [actual]},
        },
    }
    report, draft, session = _read_directory(build(calendar=late))
    assert session["member_observations"][0]["lagging_composite"] is True
    assert report["long"][0]["data_date"] == actual
    assert report["collection"]["pending_classes"][name] == "market_date_pending"
    assert not any(row["selected_new_position"] for row in draft["instruments"])


@pytest.fixture
def btc_capture_builder(visual, tmp_path, monkeypatch):  # noqa: F811
    from trend_v3.report_inputs import build_report_inputs

    host = make_scheduled_host(tmp_path / "btc-capture", monkeypatch)
    reports = host.root / "reports"
    evidence = reports / "_evidence"

    def build(label="btc-input", **updates):
        options = {
            "day": CRYPTO_DAY,
            "cutoff": time("09:40:00"),
            "launch": "f" * 32,
            "launched_at": f"{CRYPTO_BASIS}T16:00:00+08:00",
            "revision": "v01",
            "release": "a" * 40,
            "source_release": "b" * 40,
        }
        return build_report_inputs(
            reports, evidence, tmp_path / label, **(options | updates)
        )

    return host, build


def btc_late_calendar():
    calendar = builtin_applicability(CRYPTO_DAY)
    return calendar | {
        "target_evidence": {
            key: value | {"acquired_at": time("09:39")}
            for key, value in calendar["target_evidence"].items()
        }
    }


def test_btc_group_uses_daily_class_json_with_frozen_snapshot_proofs(
    btc_capture_builder,
):
    from collection import dated_projection, field_proof_matches

    from trend_v3.daily_class_store import read_committed_capture
    from trend_v3.paper_facts import location_value

    host, build = btc_capture_builder
    start(host)
    assert submit(
        host, "BTC", [instrument("RSR", 20), instrument("XRP", 15, hit=False)]
    )["complete"]
    edition = build()
    projection, draft, visuals = _read_directory(edition)
    [group] = projection["short"]
    assert group.get("class_source") == "daily_class_json"
    [card] = group["direct"]
    assert card["class_source"] == "daily_class_json"
    assert (card["code"], card["data_date"], card["watch_eligible"]) == (
        "RSR",
        CRYPTO_BASIS,
        True,
    )
    assert group["coverage"] == {"state": "complete", "instrument_ids": ["RSR"]}
    frozen_path = edition / "class-snapshots.json"
    frozen = json.loads(frozen_path.read_bytes())
    captured = read_committed_capture(
        host.root / "reports",
        host.root / "reports/_evidence",
        CRYPTO_DAY,
    )
    assert frozen == {
        "report_date": CRYPTO_DAY,
        "revision": "v01",
        "cutoff": time("09:40:00"),
        "classes": {"BTC": captured["daily_json"]["classes"]["BTC"]},
    }
    assert draft["sources"]["class-snapshots.json"] == "class-snapshots.json"
    assert (
        draft["source_sha256"]["class-snapshots.json"]
        == sha256(frozen_path.read_bytes()).hexdigest()
    )
    proofs = projection["collection"]["evidence"]
    for field, value in (("board_strength", 0), ("coverage", group["coverage"])):
        proof = proofs[f"/short/0/{field}"]
        file, _, locator = proof["source"].partition("#")
        assert (file, locator.partition("#")[0], proof["value"]) == (
            "class-snapshots.json",
            "$.classes.BTC",
            value,
        )
    for field in ("local_strength", "signal_events", "trend"):
        proof = proofs[f"/short/0/direct/0/{field}"]
        assert field_proof_matches(card, field, proof, CRYPTO_BASIS)
        file, _, locator = proof["source"].partition("#")
        assert file == "class-snapshots.json"
        record = location_value(frozen, locator.partition("#")[0])
        assert record["instrument_id"] == "RSR"
        assert record["observed_at"] == proof["observed_at"] == time("09:31:00")
    dated, _ = dated_projection(projection)
    [dated_btc] = dated["short"]
    assert dated_btc["_coverage_pending"] is False
    [dated_card] = dated_btc["direct"]
    assert (
        dated_card["trend"],
        dated_card["signal_events"],
        dated_card["local_strength"],
    ) == (
        "寒",
        ["凉转寒"],
        20,
    )
    assert dated_card["watch_eligible"] is True
    assert "BTC" not in visuals["classes"]
    assert projection["signal_search"]["component_pages"] == []
    assert not (edition / "component-observations.json").exists()
    originals = json.loads((edition / "visual-originals.json").read_bytes())
    assert {
        (edition.parent / row["path"]).read_bytes() for row in originals["records"]
    }.isdisjoint(
        {
            b"fixture/BTC-page",
            b"fixture/RSR-detail",
            "fixture/BTC-关联品种-tail".encode(),
        }
    )


def test_btc_incomplete_snapshot_keeps_group_pending(btc_capture_builder):
    host, build = btc_capture_builder
    start(host)
    assert not submit(host, "BTC", [list_row(CAP), instrument("RSR", 20)])["complete"]
    edition = build()
    report, draft, _ = _read_directory(edition)
    [group] = report["short"]
    assert group.get("class_source") == "daily_class_json"
    assert group["coverage"]["state"] == "pending"
    assert group["coverage_note"] == "成分覆盖待核"
    assert group["direct"] == draft["instruments"] == []
    frozen = json.loads((edition / "class-snapshots.json").read_bytes())
    assert frozen["classes"]["BTC"]["status"] == "interrupted"


def test_btc_zero_hit_complete_snapshot_is_complete(btc_capture_builder):
    host, build = btc_capture_builder
    start(host)
    assert submit(host, "BTC", [instrument("XRP", 15, hit=False)])["complete"]
    report, draft, _ = _read_directory(build())
    [group] = report["short"]
    assert group["coverage"] == {"state": "complete", "instrument_ids": []}
    assert "BTC" not in report["collection"]["pending_classes"]
    assert group["direct"] == draft["instruments"] == []


def test_btc_upgraded_by_late_calendar(btc_capture_builder):
    host, build = btc_capture_builder
    start(host, calendar=False)
    assert submit(host, "BTC", [instrument("RSR", 20)])["complete"]
    report, draft, _ = _read_directory(build(calendar=btc_late_calendar()))
    [group] = report["short"]
    assert report["collection"]["targets"]["加密币"] == CRYPTO_BASIS
    assert [(card["code"], card["watch_eligible"]) for card in group["direct"]] == [
        ("RSR", True),
    ]
    [row] = draft["instruments"]
    assert row["channel"] == "binance_demo" and row["selected_new_position"] is True


@pytest.mark.parametrize(
    ("code", "data_date", "has_calendar", "risk", "kind", "channel", "reason"),
    [
        pytest.param(
            "XPL", CRYPTO_BASIS, True, False, "crypto spot",
            "binance_demo", "connected_crypto",
            id="current",
        ),
        pytest.param(
            "RSR", "2026-12-20", True, False, "crypto spot", "read_only",
            "unverified_market_calendar_read_only", id="stale",
        ),
        pytest.param(
            "XPL", CRYPTO_BASIS, False, False, "crypto spot", "read_only",
            "unverified_market_calendar_read_only", id="no-calendar",
        ),
        pytest.param(
            "SOXL", CRYPTO_BASIS, True, True, "crypto spot", "read_only",
            "unsupported_channel_read_only", id="leveraged",
        ),
        pytest.param(
            "SOXL", CRYPTO_BASIS, True, False, "crypto_tradfi",
            "binance_demo", "connected_crypto", id="crypto-tradfi",
        ),
    ],
)
def test_btc_publication_resolves_only_current_calendar_observations(
    btc_capture_builder, code, data_date, has_calendar, risk, kind, channel, reason,
):
    host, build = btc_capture_builder
    start(host, btc_parent(row_date=data_date), calendar=False)
    row = instrument(
        code, 20, data_date=data_date, leveraged=risk, instrument_type=kind,
    )
    assert submit(host, "BTC", [row])["complete"]
    path = host.root / "reports" / CRYPTO_DAY / f"{CRYPTO_DAY}.json"
    input_bytes = path.read_bytes()
    source = json.loads(input_bytes)["classes"]["BTC"]
    assert source["assets"] == []
    [original] = source["observations"]
    assert original["channel"] == "read_only"
    capture_reason = (
        "unsupported_channel_read_only" if risk
        else "unverified_market_calendar_read_only"
    )
    assert original["reason"] == capture_reason

    edition = build(calendar=btc_late_calendar() if has_calendar else None)
    assert path.read_bytes() == input_bytes
    document = json.loads((edition / "class-snapshots.json").read_bytes())
    frozen = document["classes"]["BTC"]
    openable = channel == "binance_demo"
    selected, other = (
        ("assets", "observations") if openable else ("observations", "assets")
    )
    assert frozen[other] == []
    [item] = frozen[selected]
    assert item == original | {
        "channel": channel,
        "reason": reason,
        "action": "open_short" if openable else "observe_short",
    }
    assert frozen == source | {selected: [item], other: []}
    report, draft, visuals = _read_directory(edition)
    assert visuals["board"]["calendar_targets"].get("加密币") == (
        CRYPTO_BASIS if has_calendar else None
    )
    [group] = report["short"]
    [card] = group["direct"]
    [row] = draft["instruments"]
    assert (card["code"], card["data_date"], card["watch_eligible"]) == (
        item["code"], item["data_date"], openable,
    )
    assert (card["local_strength"], card["signal_events"]) == (
        item["strength"], item["signals"],
    )
    assert (row["channel"], row["selected_new_position"]) == (item["channel"], openable)
    assert row["detail_source"] == f"class-snapshots.json#$.classes.BTC.{selected}[0]"


def test_legacy_btc_crypto_tradfi_snapshot_stays_read_only(btc_capture_builder):
    from test_crypto_page_tree import snapshot

    from trend_v3.report_inputs import _apply_btc_publication_calendar

    host, _ = btc_capture_builder
    start(host, calendar=False)
    assert submit(host, "BTC", [instrument("SOXL", 20)])["complete"]
    saved = snapshot(host)
    [row] = saved["observations"]
    legacy_row = row | {"instrument_type": "crypto_tradfi"}
    legacy = saved | {"observations": [legacy_row]}
    calendar = btc_late_calendar()
    board = {
        "calendar_targets": calendar["targets"],
        "calendar_proofs": calendar["target_evidence"],
    }
    result = _apply_btc_publication_calendar(legacy, board, CRYPTO_DAY)
    assert result["assets"] == []
    assert result["observations"] == [
        legacy_row | {"channel": "read_only", "reason": "unsupported_channel_read_only"}
    ]


def test_other_classes_keep_visual_projection_and_late_calendar(btc_capture_builder):
    host, build = btc_capture_builder
    sibling = group(
        "测试股票",
        market="CN",
        data_date=CRYPTO_BASIS,
        strength=86,
        temperature="温",
        version="v2",
    )
    start(host, calendar=False, siblings=[sibling])
    assert submit(host, "BTC", [instrument("RSR", 20)])["complete"]
    assert host.skill(
        "members",
        membership(
            sibling["name"],
            f"{CRYPTO_DAY}T09:32",
            [_stock() | {"data_date": CRYPTO_BASIS}],
        ),
    )["complete"]
    before, _, _ = _read_directory(build("without-calendar"))
    assert before["long"][0]["direct"][0]["watch_eligible"] is False
    report, draft, visuals = _read_directory(
        build("with-calendar", calendar=btc_late_calendar())
    )
    [stock] = report["long"]
    assert stock["direct"][0]["watch_eligible"] is True
    assert stock["direct"][0]["code"] == "600999.SH"
    assert "class_source" not in stock and stock["name"] in visuals["classes"]
    assert {
        row["id"] for row in draft["instruments"] if row["selected_new_position"]
    } == {
        "600999.SH",
        "RSR",
    }
    assert [card["code"] for card in report["short"][0]["direct"]] == ["RSR"]


@pytest.mark.parametrize(
    ("target_date", "strength", "direction"),
    [
        (CRYPTO_DAY, 0, "short"),
        (CRYPTO_BASIS, 85, "long"),
    ],
    ids=["date-advance", "direction-change"],
)
def test_btc_snapshot_requires_current_parent_date_and_direction(
    btc_capture_builder,
    target_date,
    strength,
    direction,
):
    from test_crypto_page_tree import btc_parent, goto, snapshot
    from test_daily_tab_schedule import board

    host, build = btc_capture_builder
    sibling = group(
        "测试股票",
        market="CN",
        data_date=CRYPTO_BASIS,
        strength=86,
        temperature="温",
        version="v2",
    )
    start(host, siblings=[sibling])
    assert submit(host, "BTC", [instrument("RSR", 20)])["complete"]
    assert host.skill(
        "members",
        membership(
            sibling["name"],
            f"{CRYPTO_DAY}T09:32",
            [_stock() | {"data_date": CRYPTO_BASIS}],
        ),
    )["complete"]
    before, _, _ = _read_directory(build("matching-parent"))
    assert [card["code"] for card in before["short"][0]["direct"]] == ["RSR"]

    changed = btc_parent(strength, row_date=target_date, version="v3")
    del changed["temperature"]
    goto(host, "10:00")
    result = host.skill(
        "board",
        board(f"{CRYPTO_DAY}T10:01", time("09:59"), [changed], complete=False),
        extra=("--builtin-calendars",),
    )
    assert result["status"] == "partial"
    assert snapshot(host)["status"] == "complete"
    edition = build("changed-parent", cutoff=time("10:02"))
    report, draft, _ = _read_directory(edition)
    [btc] = [row for row in report[direction] if row["name"] == "BTC"]
    assert btc["coverage"]["state"] == "pending" and btc["direct"] == []
    assert btc["data_date"] == target_date
    assert not (edition / "class-snapshots.json").exists()
    assert [
        row["id"] for row in draft["instruments"] if row["selected_new_position"]
    ] == [
        "600999.SH",
    ]
