"""Offline daily report contracts for Binance Demo perpetual plans."""

import json
from datetime import datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest
from test_paper_binance import account_http, demo_broker, order_receipt, symbol_info
from test_paper_entry import (
    DATA_DAY,
    DAY,
    NATIVE_SESSION,
    PlanningOpenD,
    approval,
    daily_files,
    frozen_bridge,
    offline_reply,
    paper_settings,
    private_input,
    replace_market,
    report,
    run_daily_plan,
    save_bridge_fixture,
    session,
    update_selection,
)

from trend_v3 import paper_cli
from trend_v3.paper_binance import BinanceDemoBroker, binance_route
from trend_v3.paper_broker import CompositePaperBroker, futu_route
from trend_v3.paper_cli import public_plan
from trend_v3.paper_entry import PaperEntry
from trend_v3.paper_facts import (
    produce,
    retained_bridge,
    verify_member_page_strength,
)
from trend_v3.paper_futu import BrokerUnavailable, FutuPaperBroker
from trend_v3.paper_store import transaction

NOW = datetime.fromisoformat(f"{DAY}T01:30:00+08:00")
OPENS = f"{DAY}T00:00:00+08:00"
CLOSES = (datetime.fromisoformat(OPENS) + timedelta(days=1)).isoformat()
FOOTER = (
    "加密永续：7×24 计划窗口内确认后即时复核并提交 U 本位 1x 模拟市价单；"
    "窗口截止后原确认失效。"
)


def crypto_bridge(home, *, btc=True, eth=False, stock=False, cutoff=NOW):
    specs = []
    if stock:
        specs.append(("ABC", "US", "qualified"))
    if btc:
        specs.append(("BTC-USD", "CRYPTO", "qualified"))
    if eth:
        specs.append(("ETH", "CRYPTO", "qualified"))
    root, live, _, revision, selection = frozen_bridge(home, specs, cutoff_at=cutoff)
    report = json.loads((revision / "reader-projection.json").read_bytes())
    collection = report["collection"]
    if btc or eth:
        collection["target_evidence"]["CRYPTO"]["kind"] = "continuous"
    native_path = revision / "bridge-fixture-native.json"
    native = json.loads(native_path.read_bytes())
    group = report["long"][0]
    short_group = group["name"]
    if eth:
        asset = group["direct"].pop()
        if btc:
            short_group = "Short crypto"
            parent_rows = collection["parent_board"]["groups"]
            parent_rows.append(
                parent_rows[0] | {"name": short_group, "strength": 15}
            )
            report["short"] = [
                group | {"name": short_group, "board_strength": 15, "direct": [asset]}
            ]
        else:
            collection["parent_board"]["groups"][0]["strength"] = 15
            report["short"] = [group | {"board_strength": 15, "direct": [asset]}]
    for row, record in zip(
        selection["daily_bridge"]["observations"], native["data"], strict=True
    ):
        if row["code"] == "ETH":
            asset.update(market="加密币", instrument_type="crypto spot", currency=None)
            row.update(
                group=short_group,
                market="加密币",
                instrument_type="crypto spot",
                currency=None,
                direction="short",
                projection_path="/short/0/direct/0",
            )
            record.update(
                asset="加密币",
                trendTemperaturePrev="凉",
                trendTemperatureCurr="寒",
                tickerLabels=["凉转寒"],
                strength=15,
            )
            row["facts"]["current"]["value"] = "寒"
            row["facts"]["labels"]["value"] = ["凉转寒"]
        elif row["code"] == "BTC-USD":
            btc_asset = next(
                item for item in group["direct"] if item["code"] == "BTC-USD"
            )
            btc_asset["instrument_type"] = row["instrument_type"] = "spot"
            record["trendTemperaturePrev"] = "温"
        else:
            continue
        location, _ = row["facts"]["current"]["source"].rsplit("#", 1)
        row["facts"]["previous"] = {
            "value": record["trendTemperaturePrev"],
            "source": f"{location}#trendTemperaturePrev",
        }
    save_crypto_bridge(revision, report, selection, native)
    return root, live, revision, report, selection, native


def save_crypto_bridge(revision, report, selection, native):
    path = private_input(revision, "bridge-fixture-native.json", native)
    digest = sha256(path.read_bytes()).hexdigest()
    for row in selection["daily_bridge"]["observations"]:
        row["sources"][0]["sha256"] = digest
    save_bridge_fixture(revision, report, selection)


def retain_visual_test_frame(root, filename):
    directory = root / "reports/_evidence" / DAY / "frames"
    directory.mkdir(mode=0o700, exist_ok=True)
    path = private_input(directory, filename, {"fixture_frame": filename})
    return {
        "path": f"{DAY}/frames/{filename}",
        "sha256": sha256(path.read_bytes()).hexdigest(),
    }


def market_rules(base, step, minimum, notional, maximum="120"):
    row = symbol_info(symbol=f"{base}USDT", baseAsset=base)
    row["quantityPrecision"] = len(step.partition(".")[2])
    for rule in row["filters"]:
        if rule["filterType"] in {"LOT_SIZE", "MARKET_LOT_SIZE"}:
            rule.update(stepSize=step, minQty=minimum, maxQty=maximum)
        elif rule["filterType"] == "MIN_NOTIONAL":
            rule["notional"] = notional
    return row


def demo_http(*, net="10000", btc_mark="90000", btc_min_notional="50"):
    http = account_http()
    usdt = http.responses["GET", "/fapi/v2/account"]["assets"][0]
    usdt.update(marginBalance=net, availableBalance=net)
    http.responses["GET", "/fapi/v1/exchangeInfo"] = {
        "symbols": [
            market_rules("BTC", "0.0001", "0.0001", btc_min_notional),
            market_rules("ETH", "0.001", "0.001", "20"),
        ],
    }
    http.responses["GET", "/fapi/v1/ticker/price"] = lambda params: {
        "symbol": params["symbol"],
        "price": {"BTCUSDT": "90000", "ETHUSDT": "3000"}[params["symbol"]],
    }
    http.responses["GET", "/fapi/v1/premiumIndex"] = lambda params: {
        "symbol": params["symbol"],
        "markPrice": {"BTCUSDT": btc_mark, "ETHUSDT": "3000"}[params["symbol"]],
    }
    return http


def composite(sdk, http, *, clock=None):
    return CompositePaperBroker(
        [
            futu_route(FutuPaperBroker(paper_settings(), sdk=sdk)),
            binance_route(demo_broker(http, clock=clock)),
        ]
    )


def produced_bridge(fixture, broker, *, now=NOW):
    root, _, revision, report, _, _ = fixture
    selection = json.loads((revision / "selection-evidence.json").read_bytes())
    info = json.loads((revision / "report-verification.json").read_bytes())
    return produce(report, selection, info, root / "reports/_evidence", broker, now)


def bridge_plan(fixture, broker, database, *, now=NOW):
    report, facts = produced_bridge(fixture, broker, now=now)
    return PaperEntry(database, broker, session()).plan(report, facts, now=now)


def test_t1_crypto_long_and_short_produce_formal_perpetual_plan_lines(tmp_path):
    fixture = crypto_bridge(tmp_path, eth=True)
    sdk, http = PlanningOpenD(), demo_http()
    plan = public_plan(
        bridge_plan(fixture, composite(sdk, http), tmp_path / "paper.sqlite")
    )
    assert [
        (
            line["code"],
            line["direction"],
            line["quantity"],
            line["notional"],
            line["currency"],
        )
        for line in plan["lines"]
    ] == [
        ("CC.BTCUSDT", "long", "0.0022", "198.0000", "USDT"),
        ("CC.ETHUSDT", "short", "0.066", "198.000", "USDT"),
    ]
    assert not plan["manual"] and not plan["skipped"]
    for line, step in zip(plan["lines"], ("0.0001", "0.001"), strict=True):
        assert {
            key: line[key]
            for key in (
                "product",
                "contract_type",
                "leverage",
                "opens_at",
                "closes_at",
                "timezone",
                "step_size",
            )
        } == {
            "product": "crypto",
            "contract_type": "PERPETUAL",
            "leverage": 1,
            "opens_at": OPENS,
            "closes_at": CLOSES,
            "timezone": "Asia/Taipei",
            "step_size": step,
        }
    assert f"市价 7×24 窗口 {OPENS} 至 {CLOSES} Asia/Taipei" in plan["display"]
    assert plan["display"].count("U本位1x永续合约") == 2
    assert FOOTER in plan["display"]
    assert all(method == "GET" for method, *_ in http.calls)
    assert sdk.quote_calls == sdk.writes == []
    assert sdk.calls == []


@pytest.mark.parametrize(("side", "position", "status", "price", "expected"), [
    (None, "-3.28", "NEW", "0", "0.0016"),
    ("BUY", "-3.28", "NEW", "0", "0.0016"),
    ("SELL", "3.28", "NEW", "3000", "0.0016"),
    ("SELL", "-3.28", "NEW", "3000", None),
])
def test_crypto_plan_excludes_confirmed_closing_orders_from_gross(
    tmp_path, side, position, status, price, expected,
):
    fixture = crypto_bridge(tmp_path)
    sdk, http = PlanningOpenD(), demo_http()
    http.responses["GET", "/fapi/v2/account"]["positions"] = [{
        "symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": position,
        "entryPrice": "3000", "unrealizedProfit": "0",
    }]
    http.responses["GET", "/fapi/v2/positionRisk"] = [{
        "symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": position,
        "markPrice": "3000",
        "notional": "-9850" if position.startswith("-") else "9850",
    }]
    if side:
        http.responses["GET", "/fapi/v1/openOrders"] = [{
            "symbol": "ETHUSDT", "orderId": 1, "clientOrderId": "external",
            "side": side, "origQty": "0.1", "executedQty": "0", "price": price,
            "status": status,
        }]
    plan = bridge_plan(fixture, composite(sdk, http), tmp_path / "paper.sqlite")
    if expected is None:
        assert plan["lines"] == []
        [skipped] = plan["skipped"]
        assert skipped["reason"] == "account_or_size_unverified"
    else:
        [line] = plan["lines"]
        assert (line["code"], str(line["quantity"])) == ("CC.BTCUSDT", expected)
    assert sdk.writes == [] and all(method == "GET" for method, *_ in http.calls)


@pytest.mark.parametrize("same_token", [False, True], ids=["same-id", "same-token"])
def test_crypto_closing_order_id_conflicts_only_with_same_symbol(tmp_path, same_token):
    fixture = crypto_bridge(tmp_path)
    sdk, http = PlanningOpenD(), demo_http()
    broker = composite(sdk, http)
    alias = "paper-binance-usdm"
    frozen = broker.account_scope()[alias]
    token = "historical-btc-token"
    yesterday = (NOW - timedelta(days=1)).date().isoformat()
    line = {
        "item": "past-bitcoin", "account": alias,
        "account_identity": frozen["identity"], "direction": "long", "multiplier": "1",
        "code": "CC.BTCUSDT", "market": "CC", "product": "crypto", "currency": "USDT",
        "closes_at": (NOW - timedelta(seconds=1)).isoformat(),
    }
    database = tmp_path / "paper.sqlite"
    with transaction(database) as store:
        prior = {"lines": [line], "account_scope": {alias: frozen}}
        store.execute(
            "INSERT INTO plans VALUES ('past', ?, ?, ?)",
            (yesterday, json.dumps(prior), line["closes_at"]),
        )
        store.execute(
            """INSERT INTO attempts
               (token, economic_key, plan, item, quantity, number, state,
                order_id, filled)
               VALUES (?, 'earlier-btc', 'past', ?, '0.001', 1, 'filled', '1', ?)""",
            (token, line["item"], "0.001"),
        )
    http.responses["GET", "/fapi/v2/account"]["positions"] = [{
        "symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": "3.28",
        "entryPrice": "3000", "unrealizedProfit": "0",
    }]
    http.responses["GET", "/fapi/v2/positionRisk"] = [{
        "symbol": "ETHUSDT", "positionSide": "BOTH", "positionAmt": "3.28",
        "markPrice": "3000", "notional": "9850",
    }]
    http.responses["GET", "/fapi/v1/openOrders"] = [{
        "symbol": "ETHUSDT", "orderId": 2 if same_token else 1,
        "clientOrderId": token if same_token else "manual-eth-token",
        "side": "SELL", "origQty": "0.1", "executedQty": "0", "price": "0",
        "status": "NEW",
    }]
    plan = bridge_plan(fixture, broker, database)
    if same_token:
        assert plan["lines"] == []
        [skipped] = plan["skipped"]
        assert skipped["reason"] == "portfolio_exposure_unverified"
    else:
        [opening] = plan["lines"]
        assert (opening["code"], opening["quantity"]) == ("CC.BTCUSDT", "0.0016")
    assert sdk.writes == [] and all(method == "GET" for method, *_ in http.calls)


def test_short_crypto_bridge_plans_with_opening_label_and_no_temperatures(tmp_path):
    fixture = crypto_bridge(tmp_path, btc=False, eth=True)
    _, _, revision, report, selection, native = fixture
    [row] = selection["daily_bridge"]["observations"]
    [record] = native["data"]
    [asset] = report["short"][0]["direct"]
    location, _ = row["facts"]["labels"]["source"].rsplit("#", 1)
    row["facts"]["membership"] = {
        "value": row["market"],
        "source": f"{location}#asset",
    }
    row["observation_route"] = "contract_short"
    del row["facts"]["previous"], row["facts"]["current"], asset["trend"]
    del record["trendTemperaturePrev"], record["trendTemperatureCurr"]
    save_crypto_bridge(revision, report, selection, native)

    sdk, http = PlanningOpenD(), demo_http()
    plan = public_plan(
        bridge_plan(fixture, composite(sdk, http), tmp_path / "paper.sqlite")
    )
    [line] = plan["lines"]
    assert (line["code"], line["direction"], line["signal"], line["quantity"]) == (
        "CC.ETHUSDT", "short", "凉转寒", "0.066",
    )
    assert not plan["manual"] and not plan["skipped"]
    assert all(method == "GET" for method, *_ in http.calls)
    assert sdk.quote_calls == sdk.calls == sdk.writes == []


def test_retained_crypto_bridge_checks_visual_member_signals(tmp_path):
    root, _, revision, report, selection, _ = crypto_bridge(
        tmp_path, btc=False, eth=True,
    )
    [row] = selection["daily_bridge"]["observations"]
    [asset] = report["short"][0]["direct"]
    row["identity"] = asset["instrument_id"] = row["code"]
    del asset["trend"]
    member = {
        "instrument_id": "ETH",
        "market": "加密币",
        "instrument_type": "crypto spot",
        "data_date": DATA_DAY,
        "observed_at": NOW.isoformat(),
        "signals": ["凉转寒"],
        "removed": False,
        "detail_source": "frames/ETH-detail.png",
    }
    visual = {"member_observations": [{"group": row["group"], "members": [member]}]}
    source_path = f"{DAY}/{revision.name}/visual-session.json"
    path = private_input(revision, "visual-session.json", visual)
    source = {"path": source_path, "sha256": sha256(path.read_bytes()).hexdigest()}
    row["sources"] = [source, retain_visual_test_frame(root, "ETH-detail.png")]
    row["facts"] = {
        "labels": {
            "value": ["凉转寒"],
            "source": f"{source_path}#$.member_observations[0].members[0]#signals",
        },
    }
    save_bridge_fixture(revision, report, selection)
    info = json.loads((revision / "report-verification.json").read_bytes())
    evidence = root / "reports/_evidence"
    assert retained_bridge(report, selection, info, evidence, for_paper=True) == [row]

    member["signals"] = ["龙头已死"]
    path = private_input(revision, "visual-session.json", visual)
    with pytest.raises(ValueError, match="daily observation evidence unverified"):
        retained_bridge(report, selection, info, evidence, for_paper=True)
    source["sha256"] = sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="daily observation evidence unverified"):
        retained_bridge(report, selection, info, evidence, for_paper=True)


@pytest.mark.parametrize("frame_location", ["detail_source", "source", "scan", None])
def test_retained_bridge_rechecks_frame_shared_by_strength_and_hourly_signal(
    tmp_path, frame_location,
):
    group, code = "老登资产代表", "600887.SH"
    root, _, _, revision, selection = frozen_bridge(
        tmp_path, [(code, "CN", "qualified")], group_name=group, cutoff_at=NOW,
    )
    report = json.loads((revision / "reader-projection.json").read_bytes())
    [row] = selection["daily_bridge"]["observations"]
    evidence = root / "reports/_evidence"
    frame = retain_visual_test_frame(root, "shared.png")
    frame_ref = "frames/shared.png#class-row"
    strength = {
        "state": "verified", "class_page_source": frame_ref,
        "class_page_strength": 87, "class_page_version": "component-v1",
    }
    component = strength | {
        "report_date": DAY, "group": group, "direction": "long", "code": code,
        "identity": row["identity"], "market": "CN", "instrument_type": "stock",
        "data_date": DATA_DAY, "board_version": report["board_version"],
    }
    component_file = private_input(
        revision, "component-observations.json", {"records": [component]},
    )
    component_path = f"{DAY}/{revision.name}/{component_file.name}"
    row["class_page_evidence"] = strength | {
        "evidence_source": f"{component_path}#records[0]",
    }

    member = {
        "instrument_id": row["identity"], "code": code, "market": "CN",
        "instrument_type": "stock", "data_date": DATA_DAY,
        "signals": ["温转热"], "removed": False,
    }
    scan = {
        "group": group, "version": ["class", "v1"], "row_date": DATA_DAY,
        "complete": True, "observed_at": NOW.isoformat(),
        "page_timestamp": NOW.isoformat(), "members": [member],
    }
    if frame_location == "scan":
        scan["source"] = frame_ref
    elif frame_location is not None:
        member[frame_location] = frame_ref
    visual = {
        "member_observations": [scan],
        "classes": {group: scan | {"status": "complete"}},
    }
    signal_file = private_input(revision, "visual-session.json", visual)
    signal_path = f"{DAY}/{revision.name}/{signal_file.name}"
    row["facts"] = {"labels": {
        "value": ["温转热"],
        "source": f"{signal_path}#$.member_observations[0].members[0]#signals",
    }}
    row["sources"] = [frame, {
        "path": component_path,
        "sha256": sha256(component_file.read_bytes()).hexdigest(),
    }, {
        "path": signal_path,
        "sha256": sha256(signal_file.read_bytes()).hexdigest(),
    }]
    save_bridge_fixture(revision, report, selection)
    info = json.loads((revision / "report-verification.json").read_bytes())
    assert verify_member_page_strength(report, selection, row, evidence)
    assert retained_bridge(report, selection, info, evidence, for_paper=True) == [row]

    (evidence / frame["path"]).write_bytes(b"tampered frame")
    if frame_location is None:
        rows = retained_bridge(report, selection, info, evidence, for_paper=True)
        assert rows == [row]
    else:
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            retained_bridge(report, selection, info, evidence, for_paper=True)


@pytest.mark.parametrize("gap", [
    None, "removed", "isRemoved", "product", "group", "directory", "proxy",
    "target-signal", "scan-after-cutoff", "pending-class", "old-version", "wrong-date",
    "later-removed", "later-signals", "later-date", "later-strength",
    "subpool-later", "series-later",
    "other-manifest", "older-capture",
])
def test_retained_visual_bridge_checks_member_and_active_scan(tmp_path, gap):
    root, _, revision, report, selection, _ = crypto_bridge(
        tmp_path, btc=False, eth=True,
    )
    [row] = selection["daily_bridge"]["observations"]
    member = {
        "instrument_id": row["identity"], "code": row["code"], "market": "CC",
        "instrument_type": "platform_asset", "data_date": DATA_DAY,
        "signals": ["凉转寒"], "removed": False, "strength": "15",
    }
    group_name = row["group"]
    earlier = (NOW - timedelta(minutes=2)).isoformat()
    later = (NOW - timedelta(minutes=1)).isoformat()
    scan = {
        "group": group_name, "version": ["class", "v2"], "row_date": DATA_DAY,
        "observed_at": earlier, "members": [member],
    }
    active = {"status": "partial", "version": scan["version"], "row_date": DATA_DAY}
    bucket = "member_observations"
    if gap in {"subpool-later", "other-manifest"}:
        bucket = "subpool_observations"
        scan.update(subpool="Spot", manifest_observed_at=earlier)
    elif gap == "series-later":
        bucket = "series_observations"
        scan.update(series="Weeklies", manifest_observed_at=earlier)
    visual = {bucket: [scan], "classes": {group_name: active}}
    if gap in {"removed", "isRemoved"}:
        member[gap] = True
    elif gap == "product":
        member["instrument_type"] = "future"
    elif gap == "group":
        scan["group"] = "Other class"
    elif gap == "directory":
        scan["subpool_directory"] = True
    elif gap == "proxy":
        scan["proxy_mode"] = "inverse_long"
    elif gap == "target-signal":
        scan["target_signal"] = "温转热"
    elif gap == "scan-after-cutoff":
        scan["observed_at"] = (NOW + timedelta(minutes=1)).isoformat()
    elif gap == "pending-class":
        active["status"] = "pending_rescan"
    elif gap == "old-version":
        active["version"] = ["class", "v3"]
    elif gap == "wrong-date":
        active["row_date"] = DAY
    elif gap is not None:
        replacement = member | {"removed": True}
        if gap == "later-signals":
            replacement = member | {"signals": []}
        elif gap == "later-date":
            replacement = member | {"data_date": DAY}
        elif gap == "later-strength":
            replacement = member | {"strength": "21"}
        newer = scan | {"observed_at": later, "members": [replacement]}
        if gap == "other-manifest":
            newer["manifest_observed_at"] = later
        elif gap == "older-capture":
            newer["observed_at"] = (NOW - timedelta(minutes=3)).isoformat()
        visual[bucket].append(newer)

    source_path = f"{DAY}/{revision.name}/visual-session.json"
    path = private_input(revision, "visual-session.json", visual)
    row["sources"] = [{
        "path": source_path, "sha256": sha256(path.read_bytes()).hexdigest(),
    }]
    row["facts"] = {
        "labels": {
            "value": ["凉转寒"],
            "source": f"{source_path}#$.{bucket}[0].members[0]#signals",
        },
    }
    save_bridge_fixture(revision, report, selection)
    info = json.loads((revision / "report-verification.json").read_bytes())
    evidence = root / "reports/_evidence"
    if gap == "later-strength":
        from trend_v3.paper_facts import verify_member_page_strength

        rows = retained_bridge(report, selection, info, evidence, for_paper=True)
        assert rows == [row]
        assert not verify_member_page_strength(report, selection, row, evidence)
    elif gap in {None, "other-manifest", "older-capture"}:
        rows = retained_bridge(report, selection, info, evidence, for_paper=True)
        assert rows == [row]
    else:
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            retained_bridge(report, selection, info, evidence, for_paper=True)


@pytest.mark.parametrize(("case", "allowed"), [
    ("complete-omission", False), ("complete-omission-no-classes", False),
    ("partial-merge", True), ("partial-inactive-member", False),
    ("partial-before-window", False),
    ("subpool-complete", True), ("subpool-no-hit", False),
    ("subpool-pending", False), ("subpool-old-manifest", False),
    ("subpool-omission", False),
    ("series-current", True), ("series-replaced", False),
    ("series-reconfirmed", True), ("series-conflict", False),
    ("series-omission", False),
])
def test_retained_visual_bridge_respects_resolved_membership(tmp_path, case, allowed):
    root, _, _, revision, selection = frozen_bridge(
        tmp_path, [("NVDA", "US", "qualified")], cutoff_at=NOW,
    )
    report = json.loads((revision / "reader-projection.json").read_bytes())
    [row] = selection["daily_bridge"]["observations"]
    [asset] = report["long"][0]["direct"]
    group = row["group"]
    start, first, last = (
        (NOW - timedelta(minutes=minutes)).isoformat() for minutes in (3, 2, 1)
    )
    member = {
        "instrument_id": row["identity"], "code": "NVDA", "market": "US",
        "instrument_type": "stock", "data_date": DATA_DAY,
        "signals": ["温转热"], "removed": False,
    }
    other = member | {"instrument_id": "ONLY-B", "code": "ONLY-B"}
    scan = {
        "group": group, "version": ["class", "v2"], "row_date": DATA_DAY,
        "observed_at": first, "page_timestamp": first, "complete": True,
        "members": [member],
    }
    active = scan | {"status": "complete", "first_observed_at": first}
    bucket = "member_observations"
    visual = {"classes": {group: active}, bucket: [scan]}
    if case.startswith("complete-"):
        replacement = scan | {"members": [other]}
        visual[bucket].append(replacement)
        active["members"] = [other]
        if case == "complete-omission-no-classes":
            del visual["classes"]
    elif case.startswith("partial-"):
        scan["complete"] = False
        visual[bucket].append(scan | {
            "observed_at": last, "page_timestamp": last, "members": [other],
        })
        active.update(
            status="partial", complete=False, observed_at=last,
            page_timestamp=last, members=[member, other],
        )
        if case == "partial-inactive-member":
            active["members"] = [other]
        elif case == "partial-before-window":
            active["first_observed_at"] = last
    elif case.startswith("subpool-"):
        bucket = "subpool_observations"
        l2 = {"instrument_id": "s1", "market": "US", "instrument_type": "industry",
              "name": "S1", "removed": False}
        directory = {"directory_group": "Industries", "breadcrumb": "US > Industries"}
        directory_scan = (scan | directory | {
            "members": [l2], "observed_at": last, "page_timestamp": last,
            "subpool_directory": True, "manifest_observed_at": start,
            "manifest_page_timestamp": start,
        })
        visual["member_observations"] = [
            directory_scan | {"observed_at": start, "page_timestamp": start},
            directory_scan,
        ]
        active.update(
            members=[l2], observed_at=last, page_timestamp=last,
            first_observed_at=start,
        )
        coverage = {"completed_subpools": ["S1"], "direct_hits": [member]} | directory
        active["subpool_coverage"] = coverage
        scan.update(
            subpool="S1", subpool_identity=["US", "industry", "s1"],
            manifest_observed_at=start, manifest_page_timestamp=start,
            proxy_mode="direct", target_signal="温转热", **directory,
        )
        visual[bucket] = [scan]
        if case == "subpool-no-hit":
            coverage["direct_hits"] = []
        elif case == "subpool-pending":
            coverage["completed_subpools"] = []
        elif case == "subpool-old-manifest":
            scan["manifest_observed_at"] = (NOW - timedelta(minutes=4)).isoformat()
        elif case == "subpool-omission":
            visual[bucket].append(scan | {"members": [other], "observed_at": last})
    else:
        bucket = "series_observations"
        member["instrument_type"] = row["instrument_type"] = "option"
        asset["instrument_type"] = "option"
        l2 = {"instrument_id": "s2", "market": "US", "instrument_type": "option_series",
              "name": "S2", "removed": False, "strength": 80, "signals": ["温转热"]}
        manifest = scan | {
            "members": [l2], "observed_at": start, "page_timestamp": start,
        }
        active.update(members=[l2], first_observed_at=start)
        visual["member_observations"] = [manifest]
        scan.update(series="S2", series_identity=["US", "option_series", "s2"])
        visual[bucket] = [scan]
        if case == "series-reconfirmed":
            scan.update(manifest_observed_at=start, manifest_page_timestamp=start)
            visual["member_observations"].append(manifest | {
                "observed_at": first, "page_timestamp": first,
                "manifest_observed_at": start, "manifest_page_timestamp": start,
            })
        else:
            active.update(observed_at=start, page_timestamp=start)
            scan.update(manifest_observed_at=start, manifest_page_timestamp=start)
        if case == "series-replaced":
            scan.update(series="S1", series_identity=["US", "option_series", "s1"])
        elif case == "series-conflict":
            visual["member_observations"].insert(0, manifest | {
                "members": [l2 | {"name": "S1", "instrument_id": "s1"}],
            })
        elif case == "series-omission":
            visual[bucket].append(scan | {"members": [other], "observed_at": last})

    path = private_input(revision, "visual-session.json", visual)
    source = f"{DAY}/{revision.name}/{path.name}"
    row["sources"] = [{"path": source, "sha256": sha256(path.read_bytes()).hexdigest()}]
    row["facts"] = {"labels": {
        "value": ["温转热"], "source": f"{source}#$.{bucket}[0].members[0]#signals",
    }}
    save_bridge_fixture(revision, report, selection)
    info = json.loads((revision / "report-verification.json").read_bytes())
    evidence = root / "reports/_evidence"
    if allowed:
        rows = retained_bridge(report, selection, info, evidence, for_paper=True)
        assert rows == [row]
    else:
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            retained_bridge(report, selection, info, evidence, for_paper=True)


@pytest.mark.parametrize(("field", "bucket", "gap", "allowed"), [
    ("current", "member_observations", None, True),
    ("current", "member_observations", "changed-value", False),
    ("current", "member_observations", "missing-frame", False),
    ("current", "subpool_observations", None, True),
    ("current", "series_observations", None, True),
    ("current", "member_observations", "same-time", True),
    ("current", "subpool_observations", "same-time", True),
    ("current", "series_observations", "same-time", True),
    ("current", "member_observations", "same-time-before-base", False),
    ("current", "subpool_observations", "wrong-manifest", False),
    ("current", "series_observations", "wrong-manifest", False),
    ("eligibility", "member_observations", None, True),
    ("eligibility", "member_observations", "old-source", False),
    ("eligibility", "member_observations", "changed-value", False),
    ("eligibility", "member_observations", "inverse-proxy", False),
    ("eligibility", "member_observations", "missing-frame", False),
    ("eligibility", "member_observations", "missing-scan-frame", False),
    ("eligibility", "member_observations", "scan-frame", True),
    ("labels", "member_observations", "partial-label", False),
    ("labels", "member_observations", "missing-label-frame", False),
])
def test_retained_bridge_checks_supplementary_visual_member_facts(
    tmp_path, field, bucket, gap, allowed,
):
    code = "IVV" if field == "eligibility" else "NVDA"
    root, _, _, revision, selection = frozen_bridge(
        tmp_path, [(code, "US", "qualified")], cutoff_at=NOW,
    )
    report = json.loads((revision / "reader-projection.json").read_bytes())
    report["short"] = report.pop("long")
    [row] = selection["daily_bridge"]["observations"]
    [asset] = report["short"][0]["direct"]
    product = "etf" if field == "eligibility" else "stock"
    if bucket == "series_observations":
        product = "option"
    row.update(direction="short", projection_path="/short/0/direct/0")
    asset["instrument_type"] = row["instrument_type"] = product
    if product == "etf":
        asset["name"] = row["name"] = "合成美国宽基ETF"
    del asset["trend"]
    start, first, later, last = (
        (NOW - timedelta(minutes=minutes)).isoformat() for minutes in (4, 3, 2, 1)
    )
    if gap in {"same-time", "same-time-before-base"}:
        later = first
    member = {
        "instrument_id": row["identity"], "code": code, "market": "US",
        "instrument_type": product, "data_date": DATA_DAY,
        "signals": ["凉转寒"], "removed": False,
    }
    base = {
        "group": row["group"], "version": ["class", "v2"], "row_date": DATA_DAY,
        "complete": True, "observed_at": first, "page_timestamp": first,
        "members": [member],
    }
    active = base | {"status": "complete", "first_observed_at": first}
    visual = {"classes": {row["group"]: active}, bucket: [base]}
    if bucket == "subpool_observations":
        l2 = {"name": "S1", "market": "US", "instrument_type": "industry",
              "instrument_id": "s1", "removed": False}
        directory = {"directory_group": "Industries", "breadcrumb": "US > Industries"}
        active.update(
            observed_at=start, page_timestamp=start, first_observed_at=start,
            members=[l2], subpool_coverage={
                "completed_subpools": ["S1"], "direct_hits": [member], **directory,
            },
        )
        visual["member_observations"] = [active | {"subpool_directory": True}]
        base.update(
            subpool="S1", subpool_identity=["US", "industry", "s1"],
            manifest_observed_at=start, manifest_page_timestamp=start,
            proxy_mode="direct", target_signal="凉转寒", **directory,
        )
    elif bucket == "series_observations":
        l2 = {"name": "S1", "market": "US", "instrument_type": "option_series",
              "instrument_id": "s1", "removed": False, "strength": 20,
              "signals": ["凉转寒"]}
        active.update(
            observed_at=start, page_timestamp=start, first_observed_at=start,
            members=[l2],
        )
        visual["member_observations"] = [active.copy()]
        base.update(
            series="S1", series_identity=["US", "option_series", "s1"],
            manifest_observed_at=start, manifest_page_timestamp=start,
        )

    native_field, value = ("temperature", "冻") if field == "current" else (
        "leveraged", False,
    )
    supplement = member | {native_field: value}
    if product == "etf":
        supplement["name"] = asset["name"]
    partial = base | {
        "complete": False, "observed_at": later, "page_timestamp": later,
        "members": [supplement],
    }
    visual[bucket].append(partial)
    if gap == "same-time-before-base":
        visual[bucket].reverse()
    frame = retain_visual_test_frame(root, "later-detail.png")
    if gap in {"scan-frame", "missing-scan-frame"}:
        partial["source"] = "frames/later-detail.png#page"
    else:
        supplement["detail_source"] = "frames/later-detail.png#row"
    if gap == "changed-value":
        replacement = member | {native_field: "寒" if field == "current" else True}
        visual[bucket].append(partial | {"observed_at": last, "members": [replacement]})
    elif gap == "inverse-proxy":
        replacement = member | {"inverse_proxy": True}
        visual[bucket].append(partial | {"observed_at": last, "members": [replacement]})
    elif gap == "wrong-manifest":
        partial["manifest_page_timestamp"] = first
    elif gap == "missing-label-frame":
        member["detail_source"] = "frames/base-detail.png"

    path = private_input(revision, "visual-session.json", visual)
    source = f"{DAY}/{revision.name}/{path.name}"
    row["sources"] = [{"path": source, "sha256": sha256(path.read_bytes()).hexdigest()}]
    if gap not in {"missing-frame", "missing-scan-frame"}:
        row["sources"].append(frame)
    base_index = 1 if gap in {"partial-label", "same-time-before-base"} else 0
    row["facts"] = {"labels": {
        "value": ["凉转寒"],
        "source": f"{source}#$.{bucket}[{base_index}].members[0]#signals",
    }}
    if field != "labels":
        index = 0 if gap in {"old-source", "same-time-before-base"} else 1
        row["facts"][field] = {
            "value": value if field == "current" else True,
            "source": f"{source}#$.{bucket}[{index}].members[0]",
        }
    save_bridge_fixture(revision, report, selection)
    info = json.loads((revision / "report-verification.json").read_bytes())
    evidence = root / "reports/_evidence"
    if allowed:
        rows = retained_bridge(report, selection, info, evidence, for_paper=True)
        assert rows == [row]
    else:
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            retained_bridge(report, selection, info, evidence, for_paper=True)


@pytest.mark.parametrize(
    ("gap", "reason"),
    [
        ("stale-contradictory-row", None),
        ("stale-t2-target", "market_calendar_unverified"),
        ("missing-proof", "market_calendar_unverified"),
        ("equity-proof", "market_calendar_unverified"),
        ("conflicting-alias", "market_calendar_unverified"),
        ("evening-observation", "platform_close_unverified"),
        ("intraday-update", "platform_close_unverified"),
        ("stale-parent", "parent_market_data_unverified"),
        ("parent-updating", "parent_market_data_unverified"),
        ("forged-qualified-short-without-opening-label", None),
        ("unknown", "observation_unverified"),
        ("currency", "currency_unverified"),
        ("lumped-usd", "crypto_route_unverified"),
        ("tradfi", "route_unverified"),
        ("expired", "missed_open"),
    ],
)
def test_crypto_freshness_currency_and_field_gaps_fail_closed(tmp_path, gap, reason):
    short = "short" in gap
    fixture = crypto_bridge(tmp_path, btc=not short, eth=short)
    _, _, revision, report, selection, native = fixture
    collection = report["collection"]
    proof = collection["target_evidence"]["CRYPTO"]
    parent = collection["parent_board"]["groups"][0]
    [row] = selection["daily_bridge"]["observations"]
    [record] = native["data"]
    asset = report[row["direction"]][0]["direct"][0]
    stale = (datetime.fromisoformat(DATA_DAY) - timedelta(days=1)).date().isoformat()
    if gap in {"stale-contradictory-row", "stale-t2-target"}:
        row.update(target_day=stale, actual_day=stale)
        record["asOfDate"] = asset["data_date"] = stale
        if gap == "stale-t2-target":
            collection["targets"]["CRYPTO"] = stale
    elif gap == "missing-proof":
        del collection["target_evidence"]["CRYPTO"]
    elif gap == "equity-proof":
        proof["kind"] = "equity"
    elif gap == "conflicting-alias":
        collection["targets"]["加密币"] = stale
        collection["target_evidence"]["加密币"] = proof | {
            "kind": "equity",
            "sessions": [stale],
        }
    elif gap == "evening-observation":
        record["observed_at"] = f"{DATA_DAY}T23:30:00+08:00"
    elif gap == "intraday-update":
        record["updated_at"] = f"{DATA_DAY}T22:00:00+08:00"
    elif gap == "stale-parent":
        parent["row_date"] = stale
    elif gap == "parent-updating":
        parent["indicator"] = "flashing_yellow"
    elif short:
        row["facts"]["labels"]["value"] = record["tickerLabels"] = ["龙头已死"]
    elif gap == "unknown":
        row.update(state="unknown", report_action="none", missing_fields=["labels"])
    elif gap == "currency":
        row["currency"] = asset["currency"] = "EUR"
    elif gap == "lumped-usd":
        row["code"] = record["tickerSymbol"] = asset["code"] = "BTCUSD"
    elif gap == "tradfi":
        row["instrument_type"] = asset["instrument_type"] = "crypto_tradfi"
    save_crypto_bridge(revision, report, selection, native)
    sdk, http = PlanningOpenD(), demo_http()
    broker = composite(sdk, http)
    if reason is None:
        with pytest.raises(ValueError, match="daily observation evidence unverified"):
            produced_bridge(fixture, broker)
    elif gap == "expired":
        _, facts = produced_bridge(fixture, broker, now=datetime.fromisoformat(CLOSES))
        [route] = facts["daily_bridge_routes"].values()
        assert route["reason"] == reason
        assert "route" not in route
    else:
        plan = bridge_plan(fixture, broker, tmp_path / "paper.sqlite")
        assert plan["lines"] == []
        assert [item["reason"] for item in plan["skipped"]] == [reason]
    assert http.calls == []
    assert sdk.writes == []


@pytest.mark.parametrize(
    ("case", "reason", "label"),
    [
        ("reference", "order_below_minimum_notional", "计划金额低于交易所最小名义额"),
        ("quantity", "order_below_minimum_size", "计划数量低于交易所最小下单量"),
        ("mark", "order_below_minimum_notional", "计划金额低于交易所最小名义额"),
    ],
)
def test_crypto_min_qty_and_min_notional_block_undersized_orders(
    tmp_path,
    case,
    reason,
    label,
):
    eth = case == "quantity"
    fixture = crypto_bridge(tmp_path, btc=not eth, eth=eth)
    http = demo_http(
        net="750" if eth else "1000",
        btc_mark="50000" if case == "mark" else "90000",
        btc_min_notional="15" if case == "mark" else "50",
    )
    if eth:
        http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"][1] = market_rules(
            "ETH", "0.001", "0.01", "0"
        )
    plan = public_plan(
        bridge_plan(
            fixture, composite(PlanningOpenD(), http), tmp_path / "paper.sqlite"
        )
    )
    assert plan["lines"] == []
    assert [row["reason"] for row in plan["skipped"]] == [reason]
    assert label in plan["display"]
    assert all(method == "GET" for method, *_ in http.calls)


@pytest.mark.parametrize(
    "case", ["mixed", "binance-outage", "stock-only", "opend-outage"]
)
def test_mixed_futu_and_binance_plan_and_per_route_fault_isolation(tmp_path, case):
    class OfflineOpenD(PlanningOpenD):
        connections = 0

        def OpenSecTradeContext(self, **address):
            self.connections += 1
            raise OSError("synthetic OpenD outage")

        OpenQuoteContext = OpenSecTradeContext

    sdk = OfflineOpenD() if case == "opend-outage" else PlanningOpenD()
    http = demo_http()
    if case == "binance-outage":
        http.responses["GET", "/fapi/v2/account"] = TimeoutError("offline Demo account")
    now = NOW if case == "opend-outage" else NOW.replace(hour=8)
    fixture = crypto_bridge(
        tmp_path, btc=case != "stock-only", stock=case != "opend-outage", cutoff=now
    )
    plan = public_plan(
        bridge_plan(fixture, composite(sdk, http), tmp_path / "paper.sqlite", now=now)
    )
    assert {
        row["code"]: (
            row["currency"], row.get("approved_fraction", row.get("quantity")),
        )
        for row in plan["lines"]
    } == {
        "mixed": {"US.ABC": ("USD", "0.02"), "CC.BTCUSDT": ("USDT", "0.0022")},
        "binance-outage": {"US.ABC": ("USD", "0.02")},
        "stock-only": {"US.ABC": ("USD", "0.02")},
        "opend-outage": {"CC.BTCUSDT": ("USDT", "0.0022")},
    }[case], plan["skipped"]
    assert plan["skipped"] == (
        [{"code": "CC.BTCUSDT", "reason": "paper_account_unavailable"}]
        if case == "binance-outage"
        else []
    )
    if case == "mixed":
        stock = next(row for row in plan["lines"] if row["code"] == "US.ABC")
        number = plan["lines"].index(stock) + 1
        assert (
            f"第{number}项 | {stock['item']} | US.ABC | 温转热 做多 | "
            "账户净资产的 2%"
        ) in plan["display"]
        assert "按比例的证券开仓请在飞书卡片上点同意。" in plan["display"]
        assert "U本位1x永续合约" in plan["display"]
        assert "只确认可用文字批准的项目" in plan["display"]
    elif case == "stock-only":
        assert http.calls == []
    elif case == "opend-outage":
        assert sdk.connections == 0
    assert all(method == "GET" for method, *_ in http.calls)
    assert sdk.writes == []


def offline_demo_transport(monkeypatch, http):
    def broker(config, **options):
        return BinanceDemoBroker(config, transport=http, **options)

    monkeypatch.setattr(paper_cli, "BinanceDemoBroker", broker, raising=False)


def demo_settings(home, *, mode=0o600):
    directory = home / ".config/trend-v3/paper-entry"
    directory.mkdir(parents=True, exist_ok=True)
    credentials = private_input(
        directory,
        "binance-demo.json",
        {
            "environment": "SIMULATE",
            "api_key": "offline-key",
            "api_secret": "offline-secret",
        },
    )
    credentials.chmod(mode)
    return {"environment": "SIMULATE", "proxy_url": "http://127.0.0.1:1082"}


@pytest.mark.parametrize("case", ["absent", "disabled", "missing", "insecure", "valid"])
def test_paper_cli_settings_assembly_security_and_unconfigured_fallback(
    tmp_path,
    monkeypatch,
    capsys,
    case,
):
    _, live, _, _, _, _ = crypto_bridge(
        tmp_path, stock=True, cutoff=NOW.replace(hour=8)
    )
    directory = tmp_path / ".config/trend-v3/paper-entry"
    directory.mkdir(parents=True)
    config, http = paper_settings(), demo_http()
    offline_demo_transport(monkeypatch, http)
    for unsafe in (
        {"environment": "REAL"},
        {"base_url": "https://fapi.binance.com"},
        {"proxy_url": "https://127.0.0.1:1082"},
        {"api_key": "inline"},
        {"api_secret": "inline"},
    ):
        with pytest.raises(ValueError):
            paper_cli.build_broker(
                tmp_path,
                config
                | {
                    "binance": {"environment": "SIMULATE", **unsafe},
                },
            )
    if case == "disabled":
        config["binance"] = {"enabled": False}
    elif case == "missing":
        config["binance"] = {"environment": "SIMULATE"}
    elif case in {"insecure", "valid"}:
        config["binance"] = demo_settings(
            tmp_path, mode=0o644 if case == "insecure" else 0o600
        )
    broker = paper_cli.build_broker(tmp_path, config)
    try:
        if case == "valid":
            assert isinstance(broker, CompositePaperBroker)
            assert set(broker.account_scope()) == {"paper-us", "paper-binance-usdm"}
        else:
            assert isinstance(broker, FutuPaperBroker)
    finally:
        broker.close()
    private_input(directory, "settings.json", config)
    assert (
        run_daily_plan(
            tmp_path, PlanningOpenD(), NOW.replace(hour=8), live, monkeypatch
        )
        == 0
    )
    plan = json.loads(capsys.readouterr().out)
    assert {row["code"] for row in plan["lines"]} == (
        {"US.ABC", "CC.BTCUSDT"} if case == "valid" else {"US.ABC"}
    )
    if case == "valid":
        assert plan["manual"] == []
        assert http.calls and all(method == "GET" for method, *_ in http.calls)
    else:
        assert [row["code"] for row in plan["manual"]] == ["BTC-USD"]
        assert http.calls == []


def accept_btc_entry(http):
    receipts = {}

    def place(params):
        assert (params["symbol"], params["side"], params["quantity"]) == (
            "BTCUSDT", "BUY", "0.0022",
        )
        token = params["newClientOrderId"]
        receipt = order_receipt(
            clientOrderId=token, origQty="0.0022", executedQty="0.0022",
            cumQuote="198.0000", avgPrice="90000",
        )
        receipts[token] = receipt
        return receipt

    http.responses["POST", "/fapi/v1/order"] = place
    http.responses["GET", "/fapi/v1/order"] = lambda params: receipts[
        params["origClientOrderId"]
    ]


@pytest.mark.parametrize("command", ["direct", "approve", "cycle", "submit"])
def test_crypto_execution_requires_approval_across_submit_and_cycle(
    tmp_path,
    monkeypatch,
    capsys,
    command,
):
    now = NOW.replace(hour=8)
    fixture = crypto_bridge(tmp_path, stock=True, cutoff=now)
    root, live, _, _, _, _ = fixture
    sdk, http = PlanningOpenD(), demo_http()
    accept_btc_entry(http)

    if command == "direct":
        broker = composite(sdk, http)
        database = tmp_path / "paper.sqlite"
        service = PaperEntry(
            database,
            broker,
            session(),
            verify_reply=offline_reply,
        )
        report, facts = produced_bridge(fixture, broker, now=now)
        plan = service.plan(report, facts, now=now)
        from test_paper_entry import freeze_legacy_security_terms

        plan = freeze_legacy_security_terms(service, plan, now)
        by_code = {line["code"]: line for line in plan["lines"]}
        crypto, stock = by_code["CC.BTCUSDT"], by_code["US.ABC"]
        reply_at = now + timedelta(seconds=2)
        [unapproved] = service.submit(plan["id"], now=reply_at, item=crypto["item"])
        assert unapproved["state"] == "skipped"
        assert all(method == "GET" for method, *_ in http.calls)
        reply = approval(
            plan, reply_at, delivered_at=now.isoformat(), late_timing_disclosed=True
        )
        assert service.approve(plan["id"], reply, now=reply_at)
        [outcome] = service.submit(
            plan["id"], now=reply_at, item=crypto["item"], late_reply=reply
        )
        assert (outcome["state"], outcome["filled"]) == ("filled", "0.0022")
        [ordinary] = service.submit(plan["id"], now=reply_at, item=crypto["item"])
        assert ordinary == outcome
        stock_open = datetime.fromisoformat(stock["opens_at"])
        [stock_outcome] = service.submit(plan["id"], now=stock_open, item=stock["item"])
        assert stock_outcome["state"] == "active"
        assert [row["code"] for row in sdk.writes] == ["US.ABC"]
    else:
        from test_paper_approval import request_for
        from test_paper_entry import RELEASE

        from trend_v3.paper_approval import (
            ActionSigner,
            ApprovalConfig,
            ApprovalService,
        )

        clock = SimpleNamespace(at=now)
        service = ApprovalService(
            ApprovalConfig(home=tmp_path, data_root=root, release_pin=RELEASE),
            ActionSigner(b"fixture" * 5),
            broker_factory=lambda: composite(sdk, http, clock=lambda: clock.at),
            clock=lambda: clock.at,
        )
        inspection = service.inspect_report(DAY)
        items = {line["code"]: line for line in inspection["items"]}
        crypto, stock = items["CC.BTCUSDT"], items["US.ABC"]
        armed = request_for(crypto, inspection)
        with pytest.raises(SystemExit, match="2"):
            paper_cli.main(
                ["--session", NATIVE_SESSION, command, inspection["plan_id"]],
            )
        assert service.dispatch_due_openings(DAY) == []
        assert not sdk.writes and all(method == "GET" for method, *_ in http.calls)
        clock.at += timedelta(seconds=1)
        denied = service.decide(**request_for(stock, inspection, "deny"))
        assert denied["item"]["state"] == "denied"
        outcome = service.decide(**armed)["item"]
        assert (outcome["state"], outcome.get("filled")) == (
            "filled", "0.0022",
        ), outcome.get("reason")
        assert sdk.writes == []
        database = service.database
        crypto = crypto | {"item": crypto["item_id"]}
    with transaction(database) as store:
        [attempt] = store.execute(
            "SELECT number, state, quantity, filled FROM attempts WHERE item = ?",
            (crypto["item"],),
        ).fetchall()
        assert tuple(attempt) == (1, "filled", "0.0022", "0.0022")
    assert [path for method, path, *_ in http.calls if method == "POST"] == [
        "/fapi/v1/order"
    ]


def test_legacy_non_bridge_v1_report_never_routes_crypto_to_binance(tmp_path):
    data, _ = report("BTC", product="spot")
    replace_market(data, "CRYPTO", "USD")
    data["collection"]["target_evidence"]["CRYPTO"]["kind"] = "continuous"
    root, _, upstream = daily_files(tmp_path, data)
    revision = root / "reports/_evidence" / DAY / "v02"
    selected = json.loads((revision / "selection-evidence.json").read_bytes())
    native = json.loads(upstream.read_bytes())
    native["data"][0]["observed_at"] = f"{DATA_DAY}T23:00:00+08:00"
    path = private_input(upstream.parent, upstream.name, native)
    selected["field_records"]["BTC"]["sha256"] = sha256(path.read_bytes()).hexdigest()
    update_selection(revision, selected)
    info = json.loads((revision / "report-verification.json").read_bytes())
    http = demo_http()
    broker = composite(PlanningOpenD(), http)
    projection, facts = produce(
        data, selected, info, root / "reports/_evidence", broker, NOW
    )
    plan = PaperEntry(tmp_path / "paper.sqlite", broker, session()).plan(
        projection,
        facts,
        now=NOW,
    )
    assert plan["lines"] == []
    assert "crypto_route_unverified" in {item["reason"] for item in plan["skipped"]}
    assert http.calls == []


@pytest.mark.parametrize(
    "case",
    ["submit", "freeze", "degraded", "degraded-submit", "stock-plan"],
)
def test_futu_submit_reconcile_and_freeze_positions_isolate_binance_outage_and_degradation(  # noqa: E501
    tmp_path,
    case,
):
    now = NOW.replace(hour=8)
    fixture = crypto_bridge(tmp_path, btc=case != "stock-plan", stock=True, cutoff=now)
    sdk, http = PlanningOpenD(), demo_http()
    broker = composite(sdk, http)
    database = tmp_path / "paper.sqlite"
    service = PaperEntry(database, broker, session(), verify_reply=offline_reply)
    data, facts = produced_bridge(fixture, broker, now=now)
    plan = service.plan(data, facts, now=now)
    from test_paper_entry import freeze_legacy_security_terms

    plan = freeze_legacy_security_terms(service, plan, now)
    if case == "stock-plan":
        assert {line["code"] for line in plan["lines"]} == {"US.ABC"}
        assert set(plan["account_scope"]) == {"paper-us"}
        return

    stock = next(line for line in plan["lines"] if line["code"] == "US.ABC")
    assert set(plan["account_scope"]) == {"paper-us", "paper-binance-usdm"}
    assert service.approve(
        plan["id"],
        approval(
            plan,
            now,
            selection=[stock],
            delivered_at=now.isoformat(),
        ),
        now=now,
    )
    opening = datetime.fromisoformat(stock["opens_at"])
    if case == "submit":
        http.responses["GET", "/fapi/v2/account"] = TimeoutError("offline Demo account")
    if case == "degraded-submit":
        service = PaperEntry(
            database, FutuPaperBroker(paper_settings(), sdk=sdk), session()
        )
    http.calls.clear()
    [submitted] = service.submit(plan["id"], item=stock["item"], now=opening)
    assert submitted["state"] == "active"
    [placed] = sdk.writes
    if case in {"submit", "degraded-submit"}:
        assert http.calls == []
        return

    sdk.history = [
        placed
        | {
            "order_id": "paper-a",
            "order_status": "FILLED_ALL",
            "dealt_qty": 100,
            "dealt_avg_price": "20",
        }
    ]
    sdk.positions = [
        {
            "acc_id": 42,
            "code": "US.ABC",
            "qty": 100,
            "market_val": "2013",
            "currency": "USD",
            "cost_price_valid": True,
            "cost_price": "20",
            "unrealized_pl": "13",
        }
    ]
    if case == "degraded":
        service = PaperEntry(
            database, FutuPaperBroker(paper_settings(), sdk=sdk), session()
        )
    else:
        [filled] = service.reconcile(plan["id"], now=opening + timedelta(seconds=1))
        assert (filled["state"], filled["reconciled"]) == ("filled", True)
    http.responses["GET", "/fapi/v2/account"] = TimeoutError("offline Demo account")
    http.calls.clear()
    later = opening + timedelta(seconds=2)
    [filled] = service.reconcile(plan["id"], now=later)
    assert (filled["state"], filled["reconciled"]) == ("filled", True)
    service.freeze_positions(later)
    with transaction(database) as store:
        positions = [
            json.loads(row["body"])
            for row in store.execute("SELECT body FROM positions")
        ]
    assert [
        (pos["code"], pos["attribution_verified"], pos["unrealized_pnl"])
        for pos in positions
    ] == [("US.ABC", True, "13")]
    assert http.calls == []
    assert sdk.writes == [placed]


def futu_unknown_plan(tmp_path):
    class LostAck(PlanningOpenD):
        def place_order(self, **params):
            super().place_order(**params)
            return -1, "lost synthetic acknowledgment"

    database = tmp_path / "paper.sqlite"
    initial = FutuPaperBroker({"port": 11111}, sdk=LostAck())
    assert initial.account_scope() == {}
    assert initial.planning_account("US", "stock", "USD", "US.ABC", "1") == "paper-us"
    earlier = PaperEntry(database, initial, session(), verify_reply=offline_reply)
    data, facts = report("ABC")
    planned_at = NOW.replace(hour=8)
    prior = earlier.plan(data, facts, now=planned_at)
    [stock] = prior["lines"]
    opening = datetime.fromisoformat(stock["opens_at"])
    assert earlier.approve(
        prior["id"],
        approval(
            prior,
            planned_at,
            delivered_at=planned_at.isoformat(),
        ),
        now=planned_at,
    )
    [unknown] = earlier.submit(prior["id"], now=opening)
    assert unknown["state"] == "unknown"
    return database, prior, data, facts, opening


@pytest.mark.parametrize("corrupt", [False, True])
def test_autodiscovered_futu_unknown_attempt_does_not_block_crypto_plan(
    tmp_path, corrupt
):
    database, prior, data, facts, opening = futu_unknown_plan(tmp_path)
    if corrupt:
        with transaction(database) as store:
            store.execute(
                "UPDATE plans SET body=? WHERE id=?",
                (
                    json.dumps(prior | {"account_scope": {}}),
                    prior["id"],
                ),
            )

    sdk, http = PlanningOpenD(), demo_http()
    fresh_futu = FutuPaperBroker({"port": 11111}, sdk=sdk)
    broker = CompositePaperBroker(
        [futu_route(fresh_futu), binance_route(demo_broker(http))]
    )
    assert fresh_futu.account_scope() == {}
    fixture = crypto_bridge(tmp_path)
    now = opening + timedelta(seconds=1)
    btc = bridge_plan(fixture, broker, database, now=now)
    assert sdk.calls == sdk.quote_calls == sdk.writes == []
    assert all(method == "GET" for method, *_ in http.calls)
    if corrupt:
        assert btc["lines"] == []
        assert [row["reason"] for row in btc["skipped"]] == [
            "portfolio_account_unverified"
        ]
        return
    assert [(row["code"], row["quantity"]) for row in btc["lines"]] == [
        ("CC.BTCUSDT", "0.0022"),
    ]
    assert (
        fresh_futu.planning_account("US", "stock", "USD", "US.ABC", "1") == "paper-us"
    )
    service = PaperEntry(database, broker, session())
    next_stock = service.plan(data, facts | {"report_revision": 3}, now=now)
    assert next_stock["lines"] == []
    assert "instrument_order_reconciliation_pending" in {
        row["reason"] for row in next_stock["skipped"]
    }
    assert sdk.writes == []


@pytest.mark.parametrize(
    "case",
    [
        "duplicate",
        "alias-type",
        "alias-code",
        "direction-conflict",
        "stale-parent",
        "status",
    ],
)
def test_duplicate_crypto_observations_reuse_quote_and_confirmed_status_reports_fill(
    tmp_path,
    case,
):
    fixture = crypto_bridge(tmp_path)
    _, _, revision, data, selection, native = fixture
    if case != "status":
        [group] = data["long"]
        direction = "short" if case == "direction-conflict" else "long"
        groups = data.setdefault(direction, [])
        path = f"/{direction}/{len(groups)}/direct/0"
        groups.append(
            group
            | {
                "name": "Second crypto group",
                **(
                    {"board_strength": 15}
                    if direction == "short" else {}
                ),
            }
        )
        parent = data["collection"]["parent_board"]["groups"]
        parent.append(
            parent[0]
            | {
                "name": "Second crypto group",
                "row_date": "2000-01-01" if case == "stale-parent" else DATA_DAY,
                **({"strength": 15} if direction == "short" else {}),
            }
        )
        rows = selection["daily_bridge"]["observations"]
        duplicate = json.loads(json.dumps(rows[0]))
        duplicate.update(
            group="Second crypto group", projection_path=path, direction=direction
        )
        if case == "alias-type":
            groups[-1]["direct"] = [
                group["direct"][0] | {"instrument_type": "crypto spot"}
            ]
            duplicate.update(instrument_type="crypto spot", version="second-evidence")
        if case == "alias-code":
            [asset] = group["direct"]
            asset.update(code="BTC/USDT", currency="USDT")
            rows[0].update(code="BTC/USDT", currency="USDT")
            native["data"][0]["tickerSymbol"] = "BTC/USDT"
            groups[-1]["direct"] = [asset | {"code": "BTCUSDT"}]
            duplicate.update(code="BTCUSDT", currency="USDT", version="second-evidence")
            native["data"].append(native["data"][0] | {"tickerSymbol": "BTCUSDT"})
            for fact in duplicate["facts"].values():
                fact["source"] = fact["source"].replace("data[0]", "data[1]")
        if direction == "short":
            native["data"].append(
                native["data"][0]
                | {
                    "trendTemperaturePrev": "凉",
                    "trendTemperatureCurr": "寒",
                    "tickerLabels": ["凉转寒"],
                    "strength": 15,
                }
            )
            for name, value in (
                ("previous", "凉"),
                ("current", "寒"),
                ("labels", ["凉转寒"]),
            ):
                fact = duplicate["facts"][name]
                fact.update(
                    value=value, source=fact["source"].replace("data[0]", "data[1]")
                )
        rows.append(duplicate)
        save_crypto_bridge(revision, data, selection, native)

    http = demo_http()
    prices = iter(("90000", "90000.1"))
    http.responses["GET", "/fapi/v1/ticker/price"] = lambda params: {
        "symbol": params["symbol"],
        "price": next(prices),
    }
    broker = composite(PlanningOpenD(), http)
    service = PaperEntry(
        tmp_path / "paper.sqlite", broker, session(), verify_reply=offline_reply,
    )
    data, facts = produced_bridge(fixture, broker)
    plan = service.plan(data, facts, now=NOW)
    quotes = [
        path
        for method, path, *_ in http.calls
        if method == "GET" and path == "/fapi/v1/ticker/price"
    ]
    if case == "direction-conflict":
        assert plan["lines"] == []
        assert [row["reason"] for row in plan["skipped"]] == ["identity_conflict"]
        assert len(quotes) == 2
        return

    [line] = plan["lines"]
    assert (line["code"], line["quantity"]) == ("CC.BTCUSDT", "0.0022")
    assert len(quotes) == 1
    if case in {"duplicate", "alias-type", "alias-code"}:
        assert line["observation_paths"] == ["/long/0/direct/0", "/long/1/direct/0"]
        assert plan["skipped"] == []
    if case == "alias-code":
        first, second = facts["daily_bridge_routes"].values()
        assert (first["asset"]["code"], second["asset"]["code"]) == (
            "BTC/USDT",
            "BTCUSDT",
        )
        assert second["route"]["version"] == "second-evidence"
    if case == "alias-type":
        routes = facts["daily_bridge_routes"]
        assert routes["/long/0/direct/0"]["route"]["instrument_type"] == "spot"
        second = routes["/long/1/direct/0"]
        assert second["asset"]["instrument_type"] == "crypto spot"
        assert (second["route"]["instrument_type"], second["route"]["version"]) == (
            "crypto spot",
            "second-evidence",
        )
    if case == "stale-parent":
        assert line["observation_paths"] == ["/long/0/direct/0"]
        assert [row["reason"] for row in plan["skipped"]] == [
            "parent_market_data_unverified"
        ]
    if case == "status":
        accept_btc_entry(http)
        [unapproved] = service.status(now=NOW)["results"]
        assert unapproved["state"] == "pending"
        assert unapproved["approved"] is None
        at = NOW + timedelta(seconds=1)
        reply = approval(
            plan, at, delivered_at=NOW.isoformat(), late_timing_disclosed=True
        )
        assert service.approve(plan["id"], reply, now=at)
        [pending] = service.status(now=at)["results"]
        assert (pending["state"], pending["approved"]) == ("pending", "0.0022")
        assert all(method == "GET" for method, *_ in http.calls)
        [submitted] = service.submit(plan["id"], now=at, late_reply=reply)
        assert (submitted["state"], submitted["filled"]) == ("filled", "0.0022")
        [status] = service.status(now=at)["results"]
        assert (status["state"], status["approved"], status["filled"]) == (
            "filled", "0.0022", "0.0022",
        )
        with transaction(service.database) as store:
            [attempt] = store.execute("SELECT state, filled FROM attempts").fetchall()
            assert tuple(attempt) == ("filled", "0.0022")
        assert [path for method, path, *_ in http.calls if method == "POST"] == [
            "/fapi/v1/order"
        ]
    else:
        assert all(method == "GET" for method, *_ in http.calls)


@pytest.mark.parametrize(
    "case",
    [
        "defaults",
        "numeric-proxy",
        "bool-proxy",
        "null-proxy",
        "numeric-base",
        "legacy-futu",
    ],
)
def test_settings_port_default_nonstring_proxy_and_legacy_futu_crypto_account(
    tmp_path,
    monkeypatch,
    capsys,
    case,
):
    now = NOW.replace(hour=8)
    fixture = crypto_bridge(tmp_path, stock=True, cutoff=now)
    _, live, _, _, _, _ = fixture
    directory = tmp_path / ".config/trend-v3/paper-entry"
    http = demo_http()
    offline_demo_transport(monkeypatch, http)
    binance = demo_settings(tmp_path)
    config = paper_settings() | {"binance": binance}
    if case == "defaults":
        monkeypatch.delenv("OPEN_TRADER_FUTU_HOST", raising=False)
        monkeypatch.delenv("OPEN_TRADER_FUTU_PORT", raising=False)
        config = {"environment": "SIMULATE", "binance": binance}
        private_input(directory, "settings.json", config)
        loaded = paper_cli.settings(tmp_path)
        assert (loaded["host"], loaded["port"]) == ("127.0.0.1", 11111)
        broker = paper_cli.build_broker(tmp_path, loaded)
        assert isinstance(broker, CompositePaperBroker)
        broker.close()
        return

    if case != "legacy-futu":
        key, value = {
            "numeric-proxy": ("proxy_url", 1082),
            "bool-proxy": ("proxy_url", True),
            "null-proxy": ("proxy_url", None),
            "numeric-base": ("base_url", 123),
        }[case]
        binance[key] = value
        with pytest.raises(ValueError, match="invalid binance paper configuration"):
            paper_cli.build_broker(tmp_path, config)
        return

    config["accounts"]["futu-crypto"] = {
        "id": 43,
        "category": "crypto",
        "trade_market": "CRYPTO",
        "currency": "USD",
    }
    private_input(directory, "settings.json", config)
    broker = paper_cli.build_broker(tmp_path, paper_cli.settings(tmp_path))
    assert isinstance(broker, CompositePaperBroker)
    assert set(broker.account_scope()) == {"paper-us", "paper-binance-usdm"}
    broker.close()
    assert run_daily_plan(tmp_path, PlanningOpenD(), now, live, monkeypatch) == 0
    plan = json.loads(capsys.readouterr().out)
    assert {row["code"] for row in plan["lines"]} == {"US.ABC", "CC.BTCUSDT"}


class TwoMarketOpenD(PlanningOpenD):
    """Offline OpenD inventory with independent USD and HKD simulation accounts."""

    def get_acc_list(self):
        status, (us,) = super().get_acc_list()
        return status, [us, us | {"acc_id": 43, "trdmarket_auth": ["HK"]}]

    def query(self, kind, params, rows):
        assert params.get("trd_env") == "SIMULATE"
        assert params.get("acc_id") in {42, 43}
        self.calls.append((kind, params))
        return 0, rows

    def accinfo_query(self, **params):
        currency = {42: "USD", 43: "HKD"}[params["acc_id"]]
        return self.query(
            "funds",
            params,
            [
                {
                    "currency": currency,
                    "total_assets": "100000",
                    "available_funds": "100000",
                }
            ],
        )


def test_plain_futu_multi_account_submit_restores_accounts_without_snapshot(tmp_path):
    sdk = TwoMarketOpenD()
    broker = FutuPaperBroker({"port": 11111}, sdk=sdk)
    assert broker.account_scope() == {}
    assert broker.planning_account("US", "stock", "USD", "US.ABC", "1") == "paper-us"
    assert broker.planning_account("HK", "stock", "HKD", "HK.00700", "1") == "paper-hk"
    data, facts = report("ABC", "00700")
    collection = data["collection"]
    collection["targets"]["HK"] = DATA_DAY
    collection["target_evidence"]["HK"] = collection["target_evidence"]["US"]
    data["long"][0]["direct"][1].update(market="HK", currency="HKD")
    for path, proof in collection["evidence"].items():
        if path.startswith("/long/0/direct/1/"):
            proof["market"] = "HK"
    for proof in facts["instruments"]["00700"].values():
        proof["market"] = "HK"
    facts["instruments"]["00700"]["route"]["value"].update(
        code="HK.00700",
        account="paper-hk",
        currency="HKD",
    )
    # Give the two offline markets one synthetic opening to exercise one dispatch.
    us = facts["sessions"]["US"]
    opening = datetime.fromisoformat(us["opens_at"])
    facts["sessions"]["HK"] = us | {
        "market": "HK",
        "timezone": "Asia/Taipei",
        "opens_at": opening.astimezone(NOW.tzinfo).isoformat(),
        "closes_at": (opening + timedelta(hours=1)).astimezone(NOW.tzinfo).isoformat(),
    }
    service = PaperEntry(
        tmp_path / "paper.sqlite", broker, session(), verify_reply=offline_reply
    )
    plan = service.plan(data, facts, now=NOW)
    assert set(plan["account_scope"]) == {"paper-us", "paper-hk"}
    assert service.approve(
        plan["id"],
        approval(plan, NOW, delivered_at=NOW.isoformat()),
        now=NOW,
    )
    sdk.calls.clear()
    outcomes = service.submit(plan["id"], now=opening)
    assert {row["code"]: row["state"] for row in outcomes} == {
        "US.ABC": "active",
        "HK.00700": "active",
    }
    assert not [params for kind, params in sdk.calls if kind == "funds"]
    assert {(row["code"], row["acc_id"]) for row in sdk.writes} == {
        ("US.ABC", 42),
        ("HK.00700", 43),
    }


def test_freeze_positions_uses_scope_from_selected_filled_line(tmp_path):
    sdk = PlanningOpenD()
    config = paper_settings()
    original = FutuPaperBroker(config, sdk=sdk)
    renamed_config = config | {"accounts": {"new-us": config["accounts"]["paper-us"]}}
    renamed = FutuPaperBroker(renamed_config, sdk=sdk)
    database = tmp_path / "paper.sqlite"
    service = PaperEntry(database, original, session())
    projection, facts = report("ABC")
    first = service.plan(projection, facts, now=NOW)
    facts["instruments"]["ABC"]["route"]["value"]["account"] = "new-us"
    second = PaperEntry(database, renamed, session()).plan(
        projection,
        facts,
        now=NOW + timedelta(seconds=1),
    )
    first_line, second_line = first["lines"][0], second["lines"][0]
    assert first_line["account_identity"] == second_line["account_identity"]
    assert set(first["account_scope"]) == {"paper-us"}
    assert set(second["account_scope"]) == {"new-us"}

    # Seed the history left by two fills for the original broker account.
    with transaction(database) as store:
        for number, plan in enumerate((first, second), 1):
            [line] = plan["lines"]
            store.execute(
                """INSERT INTO attempts
                   (token, economic_key, plan, item, quantity, number,
                    state, order_id, filled, filled_notional)
                   VALUES (?, ?, ?, ?, '100', ?, 'filled', ?, '100', '2000')""",
                (
                    f"fill-{number}",
                    service.economic_key(line),
                    plan["id"],
                    line["item"],
                    number,
                    f"paper-{number}",
                ),
            )
    sdk.positions = [
        {
            "acc_id": 42,
            "code": "US.ABC",
            "qty": 200,
            "market_val": "4013",
            "currency": "USD",
            "cost_price_valid": True,
            "cost_price": "20",
            "unrealized_pl": "13",
        }
    ]
    service.freeze_positions(NOW + timedelta(minutes=1))
    with transaction(database) as store:
        [position] = [
            json.loads(row["body"])
            for row in store.execute("SELECT body FROM positions")
        ]
    assert (
        position["code"],
        position["quantity"],
        position["attribution_verified"],
        position["unrealized_pnl"],
    ) == ("US.ABC", "200", True, "13")


def test_partial_receipt_scope_restore_retains_sibling_futu_account():
    config = paper_settings()
    config["accounts"]["paper-hk"] = {
        "id": 43,
        "category": "securities",
        "trade_market": "HK",
        "currency": "HKD",
    }
    sdk, http = TwoMarketOpenD(), demo_http()
    futu = FutuPaperBroker(config, sdk=sdk)
    broker = CompositePaperBroker(
        [
            futu_route(futu),
            binance_route(demo_broker(http)),
        ]
    )
    reader = broker.receipt_reader()
    try:
        scope = broker.account_scope()
        reader._restore_scope_for({"paper-us": scope["paper-us"]})
        accounts = reader._snapshot_for({"paper-hk"})
        assert accounts["paper-hk"]["identity"] == scope["paper-hk"]["identity"]
        assert accounts["paper-hk"]["currency"] == "HKD"
        assert http.calls == []
        with pytest.raises(BrokerUnavailable, match="scope changed"):
            reader._restore_scope_for(
                {
                    "paper-us": scope["paper-us"] | {"identity": "wrong-frozen-owner"},
                }
            )
    finally:
        reader.close()
        broker.close()


@pytest.mark.parametrize("configured", [True, False, "invalid-null"])
def test_explicit_legacy_futu_crypto_only_accounts_never_autodiscover_stocks_when_binance_enabled(  # noqa: E501
    tmp_path,
    monkeypatch,
    configured,
):
    now = NOW.replace(hour=8)
    fixture = crypto_bridge(tmp_path, stock=True, cutoff=now)
    sdk, http = PlanningOpenD(), demo_http()
    offline_demo_transport(monkeypatch, http)
    monkeypatch.setattr(
        paper_cli,
        "FutuPaperBroker",
        lambda config, **options: (FutuPaperBroker(config, sdk=sdk, **options)),
    )
    config = {
        "environment": "SIMULATE",
        "port": 11111,
        "binance": demo_settings(tmp_path),
    }
    if configured == "invalid-null":
        with pytest.raises(ValueError, match="invalid futu paper configuration"):
            paper_cli.build_broker(tmp_path, config | {"accounts": None})
        assert sdk.calls == sdk.quote_calls == sdk.writes == []
        assert http.calls == []
        return
    if configured:
        config["accounts"] = {
            "futu-crypto": {
                "id": 43,
                "category": "crypto",
                "trade_market": "CRYPTO",
                "currency": "USD",
            }
        }
    broker = paper_cli.build_broker(tmp_path, config)
    try:
        assert set(broker.account_scope()) == {"paper-binance-usdm"}
        plan = bridge_plan(fixture, broker, tmp_path / "paper.sqlite", now=now)
        assert {row["code"] for row in plan["lines"]} == {"CC.BTCUSDT", "US.ABC"}
        if configured:
            assert sdk.calls == sdk.quote_calls == []
            from test_paper_approval import approval_case, request_for

            service, _, _ = approval_case(
                tmp_path, root=fixture[0], cutoff=now, sdk=sdk,
            )
            service.broker_factory = lambda: paper_cli.build_broker(tmp_path, config)
            inspection = service.inspect_report(DAY)
            [stock] = [item for item in inspection["items"] if item["code"] == "US.ABC"]
            failed = service.decide(**request_for(stock, inspection))["item"]
            assert failed["reason"] in {
                "simulate_account_unavailable", "paper_account_unavailable",
            }
            assert failed["reason_text"] and "approve_token" in failed
            assert sdk.calls == sdk.quote_calls == []
        assert sdk.writes == []
        assert all(method == "GET" for method, *_ in http.calls)
    finally:
        broker.close()


class StockAndFutureOpenD(PlanningOpenD):
    class FutureAccount(TwoMarketOpenD):
        def get_acc_list(self):
            return 0, [
                {
                    "acc_id": 43,
                    "trd_env": "SIMULATE",
                    "acc_status": "ACTIVE",
                    "trdmarket_auth": ["FUTURES_SIMULATE_US"],
                    "sim_acc_type": "FUTURES",
                }
            ]

        def accinfo_query(self, **params):
            return self.query(
                "funds",
                params,
                [
                    {
                        "currency": "USD",
                        "total_assets": "100000",
                        "available_funds": "100000",
                    }
                ],
            )

        def acctradinginfo_query(self, **params):
            return self.query("capacity", params, [{"max_cash_and_margin_buy": 6}])

    def __init__(self):
        super().__init__()
        self.futures = self.FutureAccount()

    def OpenFutureTradeContext(self, **_address):
        return self.futures

    def get_market_state(self, *, code_list):
        code = code_list[0]
        state = "FUTURE_DAY_OPEN" if code == "US.MES2612" else "MORNING"
        return 0, [{"code": code, "market_state": state}]


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("selector", ["item", "opening"])
def test_staggered_item_or_opening_submit_restores_full_same_broker_plan_scope(
    tmp_path,
    wrapped,
    selector,
):
    now = NOW.replace(hour=8)
    fixture = crypto_bridge(tmp_path, stock=True, btc=wrapped, cutoff=now)
    http = demo_http()

    def make_broker(sdk):
        futu = FutuPaperBroker({"port": 11111}, sdk=sdk)
        if wrapped:
            return CompositePaperBroker(
                [futu_route(futu), binance_route(demo_broker(http))]
            )
        return futu

    sdk = StockAndFutureOpenD()
    broker = make_broker(sdk)
    projection, facts = produced_bridge(fixture, broker, now=now)
    rows = facts["daily_bridge_routes"]
    stock = next(row for row in rows.values() if row["asset"]["code"] == "ABC")
    future_data, future_facts = report("MESmain", product="future")
    [asset] = future_data["long"][0]["direct"]
    route = future_facts["instruments"]["MESmain"]["route"]
    route["value"].update(
        code="US.MES2612",
        contract_root="MES",
        delivery_month="2026-12",
        underlying_id="MESmain",
        tradable_contract_verified=True,
        multiplier="5",
        account=broker.planning_account("US", "future", "USD", "US.MES2612", "5"),
    )
    future_open = datetime.fromisoformat(stock["session"]["opens_at"]) - timedelta(
        minutes=2
    )
    rows["synthetic-future"] = {
        "asset": asset,
        "observation": stock["observation"] | {"code": "MESmain"},
        "session": stock["session"] | {"opens_at": future_open.isoformat()},
        "route": route,
    }
    database = tmp_path / "paper.sqlite"
    service = PaperEntry(database, broker, session(), verify_reply=offline_reply)
    plan = service.plan(projection, facts, now=now)
    from test_paper_entry import freeze_legacy_security_terms

    plan = freeze_legacy_security_terms(service, plan, now)
    by_code = {line["code"]: line for line in plan["lines"]}
    assert set(by_code) == (
        {"US.ABC", "US.MES2612", "CC.BTCUSDT"} if wrapped else {"US.ABC", "US.MES2612"}
    )
    future, stock = by_code["US.MES2612"], by_code["US.ABC"]
    reply = approval(plan, now, selection=[stock, future], delivered_at=now.isoformat())
    assert service.approve(plan["id"], reply, now=now)

    def submit_one(entry, line):
        opening = datetime.fromisoformat(line["opens_at"])
        args = {"item": line["item"]} if selector == "item" else {"opening": opening}
        [outcome] = entry.submit(plan["id"], now=opening, **args)
        return outcome

    http.responses["GET", "/fapi/v2/account"] = TimeoutError("offline Demo account")
    http.calls.clear()
    assert submit_one(service, future)["state"] == "active"
    assert [row["code"] for row in sdk.futures.writes] == ["US.MES2612"]
    fresh_sdk = StockAndFutureOpenD()
    fresh = PaperEntry(database, make_broker(fresh_sdk), session())
    assert submit_one(fresh, stock)["state"] == "active"
    assert [row["code"] for row in fresh_sdk.writes] == ["US.ABC"]
    assert http.calls == []


@pytest.mark.parametrize(
    ("category", "market"),
    [
        ("futures", "FUTURES_SIMULATE_US"),
        ("securities", "HK"),
    ],
)
def test_contradictory_frozen_account_category_or_market_blocks_crypto_plan(
    tmp_path,
    category,
    market,
):
    database, prior, _, _, opening = futu_unknown_plan(tmp_path)
    [stock] = prior["lines"]
    frozen = prior["account_scope"][stock["account"]]
    tampered = prior | {
        "account_scope": {
            stock["account"]: frozen | {"category": category, "market": market},
        }
    }
    with transaction(database) as store:
        store.execute(
            "UPDATE plans SET body=? WHERE id=?", (json.dumps(tampered), prior["id"])
        )
    sdk, http = PlanningOpenD(), demo_http()
    broker = CompositePaperBroker(
        [
            futu_route(FutuPaperBroker({"port": 11111}, sdk=sdk)),
            binance_route(demo_broker(http)),
        ]
    )
    assert broker.attempt_route_name(prior, stock) == "futu"
    assert broker.attempt_route_name(tampered, stock) is None
    plan = bridge_plan(
        crypto_bridge(tmp_path), broker, database, now=opening + timedelta(seconds=1)
    )
    assert plan["lines"] == []
    assert [row["reason"] for row in plan["skipped"]] == [
        "portfolio_account_unverified"
    ]
    assert sdk.calls == sdk.quote_calls == sdk.writes == []


def filled_futu_position(service, sdk):
    day_at = NOW.replace(hour=8)
    plan = service.plan(*report("ABC"), now=day_at)
    assert service.approve(
        plan["id"],
        approval(plan, day_at, delivered_at=day_at.isoformat()),
        now=day_at,
    )
    [line] = plan["lines"]
    opening = datetime.fromisoformat(line["opens_at"])
    [submitted] = service.submit(plan["id"], now=opening)
    assert submitted["state"] == "active"
    [placed] = sdk.writes
    sdk.history = [
        placed
        | {
            "order_id": "paper-a",
            "order_status": "FILLED_ALL",
            "dealt_qty": 100,
            "dealt_avg_price": "20",
        }
    ]
    sdk.positions = [
        {
            "acc_id": 42,
            "code": "US.ABC",
            "qty": 100,
            "market_val": "2013",
            "currency": "USD",
            "cost_price_valid": True,
            "cost_price": "20",
            "unrealized_pl": "13",
        }
    ]
    earlier = opening + timedelta(seconds=1)
    [filled] = service.reconcile(plan["id"], now=earlier)
    assert (filled["state"], filled["reconciled"]) == ("filled", True)
    return plan, earlier


def frozen_position(database):
    with transaction(database) as store:
        [row] = store.execute("SELECT body FROM positions")
    return json.loads(row["body"])


def saturday_btc_facts(tmp_path, broker, saturday):
    # The planner accepts already-verified route facts. Give the crypto fixture
    # a Saturday report window while retaining the original broker proof.
    report_day = saturday.date().isoformat()
    prior_day = (saturday.date() - timedelta(days=1)).isoformat()
    projection, facts = produced_bridge(crypto_bridge(tmp_path), broker)
    projection["date"] = report_day
    facts["report_context"]["cutoff"] = saturday.isoformat()
    [btc] = facts["daily_bridge_routes"].values()
    btc["observation"]["target_day"] = prior_day
    btc["route"]["data_date"] = prior_day
    weekend_open = saturday.replace(hour=0, minute=0)
    btc["session"].update(
        report_date=report_day,
        session_date=report_day,
        data_date=prior_day,
        opens_at=weekend_open.isoformat(),
        closes_at=(weekend_open + timedelta(days=1)).isoformat(),
    )
    return projection, facts


def test_weekend_crypto_only_plan_does_not_read_opend_for_historical_futu_positions(
    tmp_path,
):
    sdk, http = PlanningOpenD(), demo_http()
    broker = composite(sdk, http)
    database = tmp_path / "paper.sqlite"
    prior = PaperEntry(database, broker, session(), verify_reply=offline_reply)
    filled_futu_position(prior, sdk)
    position = frozen_position(database)
    assert (
        position["code"],
        position["attribution_verified"],
        position["unrealized_pnl"],
    ) == (
        "US.ABC",
        True,
        "13",
    )
    sdk.calls.clear()
    sdk.quote_calls.clear()
    sdk.writes.clear()

    saturday = NOW.replace(month=12, day=12)
    projection, facts = saturday_btc_facts(tmp_path, broker, saturday)
    weekend = PaperEntry(database, broker, session() | {"date": projection["date"]})
    plan = weekend.plan(projection, facts, now=saturday)
    assert [row["code"] for row in plan["lines"]] == ["CC.BTCUSDT"]
    assert sdk.calls == sdk.quote_calls == sdk.writes == []
    assert frozen_position(database) == position


def test_corrupted_historical_account_scope_clears_verified_holding_on_scoped_plan(
    tmp_path,
):
    sdk, http = PlanningOpenD(), demo_http()
    database = tmp_path / "paper.sqlite"
    service = PaperEntry(
        database, composite(sdk, http), session(), verify_reply=offline_reply
    )
    previous, earlier = filled_futu_position(service, sdk)
    with transaction(database) as store:
        [holding] = service.read_status(store, earlier, verified_holdings=True)[
            "holdings"
        ]["positions"]
        assert (holding["code"], holding["quantity"], holding["unrealized_pnl"]) == (
            "US.ABC",
            "100",
            "13",
        )
        del previous["account_scope"]
        store.execute(
            "UPDATE plans SET body=? WHERE id=?", (json.dumps(previous), previous["id"])
        )
    sdk.positions.clear()
    http.calls.clear()
    now = earlier + timedelta(seconds=1)
    plan = service.plan(*report("XYZ"), now=now)
    assert [line["code"] for line in plan["lines"]] == ["US.XYZ"]
    position = frozen_position(database)
    assert (
        position["code"],
        position["attribution_verified"],
        position["unrealized_pnl"],
    ) == ("US.ABC", False, None)
    with transaction(database) as store:
        status = service.read_status(store, now, verified_holdings=True)
    assert status["holdings"]["positions"] == []
    assert http.calls == []


def test_pending_only_reconcile_skips_find_order_when_scope_restore_crosses_close(
    tmp_path,
):
    sdk = PlanningOpenD()
    config = paper_settings()
    database = tmp_path / "paper.sqlite"
    service = PaperEntry(
        database,
        FutuPaperBroker(config, sdk=sdk),
        session(),
        verify_reply=offline_reply,
    )
    plan = service.plan(*report("ABC"), now=NOW)
    assert service.approve(
        plan["id"],
        approval(plan, NOW, delivered_at=NOW.isoformat()),
        now=NOW,
    )
    [line] = plan["lines"]
    [submitted] = service.submit(
        plan["id"], now=datetime.fromisoformat(line["opens_at"])
    )
    assert submitted["state"] == "active"
    [placed] = sdk.writes
    sdk.history = [
        placed
        | {
            "order_id": "paper-a",
            "order_status": "FILLED_ALL",
            "dealt_qty": 100,
            "dealt_avg_price": "20",
        }
    ]
    closes = datetime.fromisoformat(line["closes_at"])
    before = closes - timedelta(seconds=1)
    after = closes + timedelta(seconds=1)
    clock = SimpleNamespace(at=before)

    class SlowScopeFutu(FutuPaperBroker):
        def _restore_scope_for(self, expected):
            super()._restore_scope_for(expected)
            clock.at = after

    observer = PaperEntry(
        database, SlowScopeFutu(config, sdk=sdk), session(), clock=lambda: clock.at
    )
    sdk.calls.clear()
    [pending] = observer.reconcile(plan["id"], now=before, pending_only=True)
    assert clock.at == after
    assert not any(kind in {"orders", "history"} for kind, _ in sdk.calls)
    assert pending["state"] == "active"

    [filled] = observer.reconcile(plan["id"], now=after, pending_only=False)
    assert (filled["state"], filled["reconciled"]) == ("filled", True)
    assert any(kind == "history" for kind, _ in sdk.calls)


def offline_binance_only_broker(tmp_path, monkeypatch, sdk, http):
    offline_demo_transport(monkeypatch, http)
    monkeypatch.setattr(
        paper_cli,
        "FutuPaperBroker",
        lambda config, **options: (FutuPaperBroker(config, sdk=sdk, **options)),
    )
    config = paper_settings() | {
        "accounts": {
            "futu-crypto": {
                "id": 43,
                "category": "crypto",
                "trade_market": "CRYPTO",
                "currency": "USD",
            }
        },
        "binance": demo_settings(tmp_path),
    }
    return paper_cli.build_broker(tmp_path, config)


@pytest.mark.parametrize("corrupt", [False, "missing", "contradictory"])
def test_binance_only_weekend_plan_preserves_valid_futu_holding_and_invalidates_corrupt_scope(  # noqa: E501
    tmp_path,
    monkeypatch,
    corrupt,
):
    sdk, http = PlanningOpenD(), demo_http()
    database = tmp_path / "paper.sqlite"
    prior_broker = composite(sdk, http)
    prior_service = PaperEntry(
        database, prior_broker, session(), verify_reply=offline_reply
    )
    prior, earlier = filled_futu_position(prior_service, sdk)
    original = frozen_position(database)
    assert (
        original["code"],
        original["quantity"],
        original["attribution_verified"],
        original["unrealized_pnl"],
        original["as_of"],
    ) == (
        "US.ABC",
        "100",
        True,
        "13",
        earlier.isoformat(),
    )
    if corrupt:
        if corrupt == "missing":
            del prior["account_scope"]
        else:
            prior["account_scope"]["paper-us"].update(
                category="futures",
                market="FUTURES_SIMULATE_US",
            )
        with transaction(database) as store:
            store.execute(
                "UPDATE plans SET body=? WHERE id=?", (json.dumps(prior), prior["id"])
            )
    prior_broker.close()
    sdk.calls.clear()
    sdk.quote_calls.clear()
    sdk.writes.clear()
    http.calls.clear()

    broker = offline_binance_only_broker(tmp_path, monkeypatch, sdk, http)
    try:
        assert set(broker.account_scope()) == {"paper-binance-usdm"}
        saturday = NOW.replace(month=12, day=12)
        projection, facts = saturday_btc_facts(tmp_path, broker, saturday)
        service = PaperEntry(database, broker, session() | {"date": projection["date"]})
        plan = service.plan(projection, facts, now=saturday)
        assert [line["code"] for line in plan["lines"]] == ["CC.BTCUSDT"]
        assert sdk.calls == sdk.quote_calls == sdk.writes == []
        assert http.calls and all(method == "GET" for method, *_ in http.calls)

        with transaction(database) as store:
            holdings = service.read_status(store, saturday, verified_holdings=True)[
                "holdings"
            ]["positions"]
        position = frozen_position(database)
        if corrupt:
            assert (position["attribution_verified"], position["unrealized_pnl"]) == (
                False,
                None,
            )
            assert position["as_of"] == saturday.isoformat()
            assert holdings == []
        else:
            assert position == original
            assert [
                (row["code"], row["quantity"], row["unrealized_pnl"])
                for row in holdings
            ] == [("US.ABC", "100", "13")]
    finally:
        broker.close()


@pytest.mark.parametrize("multiplier_case", ["matching", "mismatched", "missing"])
def test_binance_only_weekend_plan_validates_frozen_futures_multiplier(
    tmp_path,
    monkeypatch,
    multiplier_case,
):
    sdk, http = StockAndFutureOpenD(), demo_http()
    database = tmp_path / "paper.sqlite"
    futu = FutuPaperBroker({"port": 11111}, sdk=sdk)
    mounted = CompositePaperBroker([futu_route(futu)])
    projection, facts = report("MESmain", product="future")
    route = facts["instruments"]["MESmain"]["route"]["value"]
    route.update(
        code="US.MES2612",
        contract_root="MES",
        delivery_month="2026-12",
        underlying_id="MESmain",
        tradable_contract_verified=True,
        multiplier="5",
        account=futu.planning_account("US", "future", "USD", "US.MES2612", "5"),
    )
    service = PaperEntry(database, mounted, session(), verify_reply=offline_reply)
    prior = service.plan(projection, facts, now=NOW)
    [line] = prior["lines"]
    assert (line["code"], line["quantity"], line["multiplier"]) == (
        "US.MES2612",
        6,
        "5",
    )
    assert service.approve(
        prior["id"],
        approval(prior, NOW, delivered_at=NOW.isoformat()),
        now=NOW,
    )
    opening = datetime.fromisoformat(line["opens_at"])
    [placed] = service.submit(prior["id"], now=opening)
    assert placed["state"] == "active"
    [order] = sdk.futures.writes
    sdk.futures.history = [
        order
        | {
            "order_id": "paper-a",
            "order_status": "FILLED_ALL",
            "dealt_qty": 6,
            "dealt_avg_price": "20",
        }
    ]
    sdk.futures.positions = [
        {
            "acc_id": 43,
            "code": "US.MES2612",
            "qty": 6,
            "nominal_price": "21",
            "currency": "USD",
            "cost_price_valid": True,
            "cost_price": "20",
            "unrealized_pl": "30",
        }
    ]
    earlier = opening + timedelta(seconds=1)
    [filled] = service.reconcile(prior["id"], now=earlier)
    assert (filled["state"], filled["reconciled"]) == ("filled", True)
    original = frozen_position(database)
    assert (
        original["code"],
        original["quantity"],
        original["attribution_verified"],
        original["unrealized_pnl"],
        original["as_of"],
    ) == (
        "US.MES2612",
        "6",
        True,
        "30",
        earlier.isoformat(),
    )

    scope = prior["account_scope"][line["account"]]
    if multiplier_case == "mismatched":
        scope["multipliers"]["US.MES2612"] = "50"
    elif multiplier_case == "missing":
        del scope["multipliers"]["US.MES2612"]
    with transaction(database) as store:
        store.execute(
            "UPDATE plans SET body=? WHERE id=?", (json.dumps(prior), prior["id"])
        )

    mounted.close()
    for adapter in (sdk, sdk.futures):
        adapter.calls.clear()
        adapter.quote_calls.clear()
        adapter.writes.clear()
    broker = offline_binance_only_broker(tmp_path, monkeypatch, sdk, http)
    try:
        assert set(broker.account_scope()) == {"paper-binance-usdm"}
        saturday = NOW.replace(month=12, day=12)
        projection, facts = saturday_btc_facts(tmp_path, broker, saturday)
        weekend = PaperEntry(database, broker, session() | {"date": projection["date"]})
        plan = weekend.plan(projection, facts, now=saturday)
        assert [(row["code"], row["quantity"]) for row in plan["lines"]] == [
            ("CC.BTCUSDT", "0.0022"),
        ]
        for adapter in (sdk, sdk.futures):
            assert adapter.calls == adapter.quote_calls == adapter.writes == []
        assert http.calls and all(method == "GET" for method, *_ in http.calls)

        with transaction(database) as store:
            holdings = weekend.read_status(store, saturday, verified_holdings=True)[
                "holdings"
            ]["positions"]
        position = frozen_position(database)
        if multiplier_case == "matching":
            assert position == original
            assert [
                (row["code"], row["quantity"], row["unrealized_pnl"])
                for row in holdings
            ] == [("US.MES2612", "6", "30")]
        else:
            assert (position["attribution_verified"], position["unrealized_pnl"]) == (
                False,
                None,
            )
            assert holdings == []
    finally:
        broker.close()

    target_route = "futu" if multiplier_case == "matching" else None
    assert futu._attempt_route_name(prior, line) == target_route
    assert mounted.attempt_route_name(prior, line) == target_route
    scope_only = SimpleNamespace(
        environment=futu.environment,
        account_scope=futu.account_scope,
    )
    fallback = CompositePaperBroker([futu_route(scope_only)])
    assert fallback.attempt_route_name(prior, line) == target_route


def daily_json_btc_bridge(
    home, *, name="BTC", marked=True, coverage="complete", hit=True,
):
    root, live, _, revision, selection = frozen_bridge(
        home,
        [("RSR", "CRYPTO", "qualified")],
        group_name=name,
        cutoff_at=NOW,
    )
    report = json.loads((revision / "reader-projection.json").read_bytes())
    [group] = report.pop("long")
    [asset] = group["direct"]
    [row] = selection["daily_bridge"]["observations"]
    asset.update(
        instrument_id="RSR",
        data_date=DATA_DAY,
        trend="寒",
        local_strength=20,
        signal_events=["凉转寒"],
        watch_eligible=True,
    )
    collection = report["collection"]
    [parent] = collection["parent_board"]["groups"]
    parent.update(
        market="CRYPTO",
        temperature="凉",
        strength=20,
        version=report["board_version"],
    )
    collection["target_evidence"]["CRYPTO"]["kind"] = "continuous"
    report["short"] = [group]
    report["long"] = []
    group.update(
        board_strength=20,
        coverage={
            "state": coverage,
            "instrument_ids": ["RSR"] if hit else [],
        },
    )
    row.update(identity="RSR", direction="short", projection_path="/short/0/direct/0")
    scope = f"{DAY}/{revision.name}/class-snapshots.json"
    locator = f"{scope}#$.classes.BTC.assets[0]"
    row["facts"] = {
        "labels": {"value": ["凉转寒"], "source": f"{locator}#signals"},
        "current": {"value": "寒", "source": f"{locator}#temperature"},
    }
    row["class_page_evidence"] = {
        "state": "verified",
        "class_page_strength": 20,
        "source": f"{locator}#strength",
        "version": "v2",
    }
    if marked:
        for entry in (row, asset, group):
            entry["class_source"] = "daily_class_json"
    if not hit:
        group["direct"] = []
        selection["daily_bridge"]["observations"] = []
    entry = {
        "path": ["BTC"],
        "name": asset["name"],
        "signals": ["凉转寒"],
        "channel": "binance_demo",
        "instrument_id": "RSR",
        "market": "CRYPTO",
        "code": "RSR",
        "instrument_type": "crypto",
        "data_date": DATA_DAY,
        "direction": "short",
        "action": "open_short",
        "reason": "connected_crypto",
        "strength": 20,
        "temperature": "寒",
        "currency": "USD",
        "observed_at": (NOW - timedelta(minutes=1)).isoformat(),
    }
    snapshot = {
        "class_id": "BTC",
        "data_date": DATA_DAY,
        "status": coverage,
        "assets": [entry] if hit else [],
        "observations": [],
    }
    frozen = {
        "report_date": DAY,
        "revision": revision.name,
        "cutoff": NOW.isoformat(),
        "classes": {"BTC": snapshot},
    }
    path = private_input(revision, "class-snapshots.json", frozen)
    row["sources"] = [{"path": scope, "sha256": sha256(path.read_bytes()).hexdigest()}]
    save_bridge_fixture(revision, report, selection)
    return root, live, revision, report, selection, frozen


def daily_json_bridge_info(revision):
    return json.loads((revision / "report-verification.json").read_bytes())


def test_daily_json_btc_candidate_skips_source_rereading(tmp_path):
    root, _, revision, report, selection, _ = daily_json_btc_bridge(tmp_path)
    evidence = root / "reports/_evidence"
    [row] = selection["daily_bridge"]["observations"]
    assert retained_bridge(
        report,
        selection,
        daily_json_bridge_info(revision),
        evidence,
        for_paper=True,
    ) == [row]
    assert verify_member_page_strength(report, selection, row, evidence)
    for bad in (21, None, True):
        wrong = row | {
            "class_page_evidence": row["class_page_evidence"]
            | {
                "class_page_strength": bad,
            }
        }
        assert not verify_member_page_strength(report, selection, wrong, evidence)


@pytest.mark.parametrize(
    ("group_name", "marked"),
    [
        ("BTC", False),
        ("Other crypto", True),
    ],
    ids=["unmarked", "non-btc"],
)
def test_untagged_or_non_btc_candidates_are_still_reverified(
    tmp_path, group_name, marked
):
    root, _, revision, report, selection, frozen = daily_json_btc_bridge(
        tmp_path,
        name=group_name,
        marked=marked,
    )
    evidence = root / "reports/_evidence"
    [row] = selection["daily_bridge"]["observations"]
    frozen["classes"]["BTC"]["assets"][0]["signals"] = ["龙头已死"]
    changed = private_input(revision, "class-snapshots.json", frozen)
    row["sources"][0]["sha256"] = sha256(changed.read_bytes()).hexdigest()
    save_bridge_fixture(revision, report, selection)
    with pytest.raises(ValueError, match="daily observation evidence unverified"):
        retained_bridge(
            report,
            selection,
            daily_json_bridge_info(revision),
            evidence,
            for_paper=True,
        )
    assert not verify_member_page_strength(report, selection, row, evidence)


def test_tampered_class_snapshot_digest_is_rejected(tmp_path):
    root, _, revision, report, selection, frozen = daily_json_btc_bridge(tmp_path)
    evidence = root / "reports/_evidence"
    info = daily_json_bridge_info(revision)
    assert retained_bridge(report, selection, info, evidence, for_paper=True)
    frozen["classes"]["BTC"]["assets"][0]["temperature"] = "沸"
    private_input(revision, "class-snapshots.json", frozen)
    with pytest.raises(ValueError, match="daily observation evidence unverified"):
        retained_bridge(report, selection, info, evidence, for_paper=True)


def test_daily_json_btc_candidate_passes_previous_close_gap_with_item_time(tmp_path):
    from trend_v3.paper_facts import previous_close_gap

    root, _, revision, report, selection, frozen = daily_json_btc_bridge(tmp_path)
    evidence = root / "reports/_evidence"
    [row] = retained_bridge(
        report,
        selection,
        daily_json_bridge_info(revision),
        evidence,
        for_paper=True,
    )
    assert previous_close_gap(report, row, evidence) is None
    del frozen["classes"]["BTC"]["assets"][0]["observed_at"]
    private_input(revision, "class-snapshots.json", frozen)
    assert previous_close_gap(report, row, evidence) == "observation_time_unverified"


def test_daily_json_btc_opening_binds_kelly_receipt_and_frozen_exit(
    tmp_path,
    monkeypatch,
    capsys,
):
    from test_kelly_binance import collect_and_sync, new_ledger, sql
    from test_paper_crypto_exec import (
        binance_writes,
        configure_tab,
        demo_execution_http,
        fill_orders,
        positions_on_fill,
        tab_command,
    )
    from test_paper_crypto_exit import prepare_exits
    from test_paper_entry import RELEASE, tab_record

    from trend_v3.paper_exit import retained_exits

    fixture = daily_json_btc_bridge(tmp_path)
    root = fixture[0]
    symbol = "RSRUSDT"
    http = demo_execution_http()
    risk = http.responses["GET", "/fapi/v2/positionRisk"]({"symbol": "BTCUSDT"})[0]
    risk.update(symbol=symbol, markPrice="1", leverage="1")
    http.responses["GET", "/fapi/v2/positionRisk"] = lambda params: [risk]
    http.responses["GET", "/fapi/v1/exchangeInfo"]["symbols"].append(
        market_rules("RSR", "1", "1", "5", maximum="100000"),
    )
    http.responses["GET", "/fapi/v1/ticker/price"] = {"symbol": symbol, "price": "1"}
    http.responses["GET", "/fapi/v1/premiumIndex"] = {
        "symbol": symbol,
        "markPrice": "1",
    }
    plan, database, clock = configure_tab(tmp_path, fixture, http, monkeypatch, capsys)
    [line] = plan["lines"]
    assert (line["code"], line["direction"]) == ("CC.RSRUSDT", "short")
    quantity = str(line["quantity"])
    fill_orders(http, {symbol: (73601, quantity, quantity)})
    positions_on_fill(http, {symbol: ("-" + quantity, "1", "0")})
    tab_record(tmp_path, "user", "确认全部", clock.at)
    assert tab_command("cycle", plan["id"]) == 0
    cycle = capsys.readouterr().out
    requests = [
        payload
        for endpoint, payload in binance_writes(http)
        if endpoint == "/fapi/v1/order"
    ]
    assert len(requests) == 1, cycle
    [request] = requests
    order = http.responses["GET", "/fapi/v1/order"](
        {"origClientOrderId": request["newClientOrderId"]},
    )
    opened = SimpleNamespace(root=root, database=database, clock=clock, home=tmp_path)
    ledger = new_ledger(opened, capsys)
    receipts = tmp_path / "marked-btc-receipts"
    receipts.mkdir(mode=0o700)
    result = collect_and_sync(
        opened,
        monkeypatch,
        capsys,
        receipts,
        ledger,
        [(order, clock.at, "0.05")],
    )
    assert result["open_rounds"] == 1
    assert sql(
        ledger, "SELECT instrument_key, direction, source_group FROM rounds"
    ) == [
        ("CC.RSRUSDT", "short", "BTC"),
    ]
    release = tmp_path / ".config/trend-animals/skill-releases" / RELEASE
    release.mkdir(parents=True, exist_ok=True)
    discipline = release / "纪律.md"
    discipline.write_text("# 趋势交易纪律 v3.3（测试）\n")
    discipline.chmod(0o600)
    frozen = prepare_exits(
        root,
        clock.at + timedelta(minutes=3),
        "v03",
        [
            {
                "code": "CC.RSRUSDT",
                "instrument_id": "RSR",
                "temperature": "寒",
            }
        ],
    )
    [exit_row] = retained_exits(*frozen)
    assert "origin" in exit_row, exit_row
    assert (exit_row["instrument_id"], exit_row["state"]) == ("RSR", "clear")
    assert exit_row["origin"]["attempt"] == request["newClientOrderId"]
    assert exit_row["origin"]["group"] == "BTC"
