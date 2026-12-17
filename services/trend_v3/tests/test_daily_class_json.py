"""Exercise the offline daily class JSON through its public entry points."""

import fcntl
import json
import os
import select
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from hashlib import sha256
from threading import Barrier, Event
from time import monotonic
from types import SimpleNamespace

import pytest
from test_collection_recovery import (
    COUNTS,
    DAY,
    NAME,
    NEW,
    SLOT,
    STAMP,
    TRADE,
    hk_pool,
    private,
)
from test_daily_tab_schedule import (
    SERVICE,
    board,
    group,
    member,
    membership,
    subpool_row,
)
from test_t1_class_drilldown_gate import visual as visual

from trend_v3 import daily_class_store
from trend_v3.daily_class_store import read_daily_json, upsert_class

SKILL = SERVICE / ".agents/skills/trend-v3-daily-report"
COMMODITIES = "商品期货"


def mark(clock, date=TRADE):
    return f"{date}T{clock}+08:00"


def hourly_command(home, day=DAY, trade_date=TRADE):
    home = home.resolve()
    root = home / ".local/share/trend-animals"
    evidence = root / "reports/_evidence"
    private(home / ".config/trend-animals/daily-state" / f"{day}.launch.json", {
        "home": str(home), "root": str(root), "launch": NEW, "day": day,
        "name": f"trend507-{day}", "terminal": "t1", "argv": ["codex"],
        "tab": "tab", "space": "space",
        "created_ms": int(
            datetime.fromisoformat(mark("16:00", trade_date)).timestamp() * 1000
        ),
    })

    def run(action, payload, *, hour="17", options=()):
        args = [
            sys.executable, str(SKILL / "hourly_visual.py"),
            "--state", str(evidence / ".hourly-visual.json"),
            "--slot", mark(f"{hour}:00", trade_date), "--day", day,
            "--launch", NEW, *options, action,
        ]
        if payload is not None:
            args.append(private(home / f"input-{day}.json", payload))
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=10,
            env=os.environ | {"HOME": str(home)},
        )
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    return root / "reports", run


def submit_boards(run, *rows):
    baseline = [row | {"version": "v1"} for row in rows]
    run("board", board(f"{TRADE}T16:01", mark("16:00"), baseline), hour="16",
        options=("--builtin-calendars",))
    return run("board", board(f"{TRADE}T17:31", STAMP, rows),
               options=("--builtin-calendars",))


def commodity_parent():
    return group(COMMODITIES, market=None, data_date=TRADE, strength=17,
                 temperature="凉", version="v2")


def future(code, market, strength):
    return member(code, market=market, instrument_type="future", data_date=TRADE,
                  strength=strength, signals=["凉转寒"],
                  detail_source=f"frames/{code}-detail.png")


def submit_commodities(run, rows, clock="17:32"):
    return run("members", membership(
        COMMODITIES, f"{TRADE}T{clock}", rows, page_timestamp=STAMP,
        class_version="v2", subpool_directory=False,
    ))


def read_in_new_process(path):
    result = subprocess.run(
        [
            sys.executable, "-c",
            "import pathlib, sys; print(pathlib.Path(sys.argv[1]).read_text())",
            str(path),
        ],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_first_class_persists_immediately_and_independent_session_reads_back(tmp_path):
    reports, run = hourly_command(tmp_path)
    hk = group(NAME, market="HK", data_date=TRADE, strength=83,
               temperature="温", version="v2")
    assert set(submit_boards(run, commodity_parent(), hk)["candidates"]) == {
        COMMODITIES, NAME,
    }
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]

    target = reports / DAY / f"{DAY}.json"
    first = read_in_new_process(target)
    assert first["schema_version"] == 1
    assert first["report_date"] == DAY
    assert first["revision"] == 1
    assert first["updated_at"].endswith("+08:00")
    a = first["classes"][COMMODITIES]
    assert a["class_id"] == COMMODITIES and a["class_revision"] == 1
    assert a["status"] == "complete"
    assert a["data_date"] == TRADE and a["source_version"] == "v2"
    assert a["version_key"] == ["class", "v2"]
    assert datetime.fromisoformat(a["board_page_timestamp"]) == datetime.fromisoformat(
        STAMP
    )
    assert (a["strength"], a["temperature"], a["direction"]) == (17, "凉", "short")
    assert a["path"][-1] == COMMODITIES
    assert a["assets"] == a["gaps"] == []
    assert [row["instrument_id"] for row in a["observations"]] == ["ZN"]
    assert a["evidence_binding"]["record_digests"]
    assert datetime.fromisoformat(a["completed_at"]) == datetime.fromisoformat(
        mark("17:32")
    )

    directory = [
        subpool_row(name, 85, "温", kind="etf_group") for name in COUNTS
    ]
    manifest = run("members", membership(
        NAME, f"{TRADE}T17:33", directory, page_timestamp=STAMP, class_version="v2",
    ))
    assert manifest["pending_subpools"] == list(COUNTS)
    expected = []
    for minute, (subpool, count) in enumerate(COUNTS.items(), start=34):
        rows = [
            member(
                f"{minute}{i:02}.HK", market="HK", data_date=None, strength=52,
                leveraged=False,
            ) | {"code": f"{minute}{i:02}.HK"}
            for i in range(count)
        ]
        if minute < 37:
            rows[0].update(
                signals=["温转热"], strength=86, data_date=TRADE,
                detail_source=f"frames/{minute}00-detail.png",
            )
            expected.append((rows[0]["instrument_id"], [NAME, subpool]))
        result = run("members", membership(
            NAME, f"{TRADE}T17:{minute}", rows, page="subpool_components",
            page_timestamp=STAMP, class_version="v2", subpool=subpool,
            subpool_identity=["HK", "etf_group", subpool],
        ))
    assert result["complete"]
    second = read_in_new_process(target)
    assert second["revision"] > first["revision"]
    assert second["classes"][COMMODITIES] == a
    b = second["classes"][NAME]
    assert b["status"] == "complete"
    assert datetime.fromisoformat(b["completed_at"]) == datetime.fromisoformat(
        mark("17:37")
    )
    assert sorted((row["instrument_id"], row["path"]) for row in b["assets"]) == sorted(
        expected
    )
    assert set(target.parent.iterdir()) == {target}



def class_snapshot(name, *, at=None):
    observed = at or mark("17:32")
    return {
        "class_id": name, "data_date": TRADE, "source_version": "v2",
        "version_key": ["class", "v2"], "board_page_timestamp": STAMP,
        "observed_at": observed, "completed_at": observed, "status": "complete",
        "strength": 17, "temperature": "凉", "direction": "short", "path": [name],
        "assets": [], "observations": [], "gaps": [],
    }


def test_concurrent_writes_cli_lock_separation_and_cross_day_isolation(tmp_path):
    reports = tmp_path.resolve() / "storage"
    evidence = reports / "_evidence"
    barrier = Barrier(2, timeout=5)

    def write_class(name):
        barrier.wait()
        return upsert_class(reports, evidence, DAY, class_snapshot(name), pool_files=[])

    with ThreadPoolExecutor(max_workers=2) as pool:
        writes = [pool.submit(write_class, name) for name in ("甲", "乙")]
        for write in writes:
            assert write.result(timeout=10)["changed"]
    document = read_daily_json(reports, evidence, DAY)
    assert set(document["classes"]) == {"甲", "乙"}
    assert document["revision"] == 2

    reports, first = hourly_command(tmp_path / "cli")
    assert submit_boards(first, commodity_parent())["candidates"] == [COMMODITIES]
    evidence = reports / "_evidence"
    lock = evidence / ".daily-json" / f"{DAY}.lock"
    lock.parent.mkdir(mode=0o700, exist_ok=True)
    holder = subprocess.Popen(
        [
            sys.executable, "-u", "-c",
            "import fcntl, os, sys; "
            "f = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600); "
            "fcntl.flock(f, fcntl.LOCK_EX); "
            "print('held'); sys.stdin.read()",
            str(lock),
        ],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            assert select.select([holder.stdout], [], [], 5)[0]
            assert holder.stdout.readline().strip() == "held"
            waiting = pool.submit(first, "members", membership(
                COMMODITIES, f"{TRADE}T17:32", [future("ZN", "SHFE", 6)],
                page_timestamp=STAMP, class_version="v2", subpool_directory=False,
            ))
            deadline = monotonic() + 5
            seen = Event()
            archive = evidence / DAY / "pool"
            while not list(archive.glob("member_observations-*.json")):
                assert monotonic() < deadline
                seen.wait(0.01)
            other = "2026-12-16"
            _, second = hourly_command(tmp_path / "cli", other, DAY)
            trading = commodity_parent() | {"row_date": DAY}
            second("board", board(f"{DAY}T16:01", mark("16:00", DAY),
                                  [trading | {"version": "v1"}]),
                   hour="16", options=("--builtin-calendars",))
            second("board", board(f"{DAY}T17:31", mark("17:30", DAY), [trading]),
                   options=("--builtin-calendars",))
            assert second("members", membership(
                COMMODITIES, f"{DAY}T17:32",
                [future("RB", "SHFE", 15) | {"data_date": DAY}],
                page_timestamp=mark("17:30", DAY), class_version="v2",
                subpool_directory=False,
            ))["complete"]
            assert not waiting.done()
            assert not (reports / DAY / f"{DAY}.json").exists()
        finally:
            holder.stdin.close()
            holder.wait(timeout=5)
            holder.stdout.close()
        assert waiting.result(timeout=10)["complete"]
    a = read_daily_json(reports, evidence, DAY)
    b = read_daily_json(reports, evidence, other)
    assert a["report_date"] == DAY and b["report_date"] == other
    assert a["classes"][COMMODITIES]["observations"][0]["code"] == "ZN"
    assert b["classes"][COMMODITIES]["observations"][0]["code"] == "RB"



def test_idempotency_same_edition_completion_out_of_order_bounce_and_same_timestamp_withdrawal(  # noqa: E501
    tmp_path, visual,  # noqa: F811
):
    reports = tmp_path.resolve() / "storage"
    evidence = reports / "_evidence"
    name = "甲"
    original = class_snapshot(name)
    first_gap = {"scope": name, "reason": "partial_scan", "detected_at": mark("17:32")}
    partial = original | {
        "status": "interrupted", "completed_at": None, "gaps": [first_gap],
    }

    def put(snapshot, **options):
        return upsert_class(reports, evidence, DAY, snapshot, pool_files=[], **options)

    assert put(partial)["changed"]
    before = read_daily_json(reports, evidence, DAY)
    assert put(partial | {
        "observed_at": mark("17:33"),
        "gaps": [first_gap | {"detected_at": mark("17:33")}],
    }) == {"changed": False, "outcome": "unchanged"}
    assert read_daily_json(reports, evidence, DAY) == before
    completed = original | {"observed_at": mark("17:34"), "completed_at": mark("17:34")}
    assert put(completed)["changed"]
    assert put(completed | {
        "observed_at": mark("17:36"), "completed_at": mark("17:36"),
    }) == {"changed": False, "outcome": "unchanged"}
    assert read_daily_json(reports, evidence, DAY)["classes"][name][
        "completed_at"
    ] == mark("17:34")
    assert put(partial)["outcome"] == "stale_ignored"
    assert put(partial | {
        "board_page_timestamp": mark("17:29"), "observed_at": mark("17:49"),
    })["outcome"] == "stale_ignored"
    withdrawn = partial | {"observed_at": completed["observed_at"]}
    assert put(withdrawn)["outcome"] == "stale_ignored"
    assert put(withdrawn, from_projection=True)["changed"]
    later = completed | {
        "source_version": "v3", "version_key": ["class", "v3"],
        "board_page_timestamp": mark("17:40"), "observed_at": mark("17:41"),
        "completed_at": mark("17:41"),
    }
    assert put(later)["changed"]
    bounce = completed | {
        "board_page_timestamp": mark("17:45"), "observed_at": mark("17:46"),
        "completed_at": mark("17:46"),
    }
    assert put(bounce)["changed"]
    corrected = bounce | {
        "data_date": "2026-12-13", "observed_at": mark("17:47"),
        "completed_at": mark("17:47"),
    }
    assert put(corrected)["changed"]
    assert put(corrected | {
        "board_page_timestamp": mark("17:50"), "observed_at": mark("17:51"),
    })["changed"]
    latest = read_daily_json(reports, evidence, DAY)
    assert latest["revision"] == latest["classes"][name]["class_revision"] == 7
    assert latest["classes"][name]["version_key"] == ["class", "v2"]

    reports, run = hourly_command(tmp_path / "reuse")
    evidence = reports / "_evidence"
    _, state = hk_pool(visual, evidence)
    state["active"].update(launch=NEW, observed_at=mark("17:40"))
    private(evidence / ".hourly-visual.json", state | {"slot": SLOT})
    assert run("reuse", {"page_timestamp": STAMP, "observed_at": mark("17:42")},
               options=("--op", "apply"))["applied"] == [NAME]
    retained = read_daily_json(reports, evidence, DAY)
    run("reuse", {"page_timestamp": STAMP, "observed_at": mark("17:43")},
        options=("--op", "apply"))
    assert read_daily_json(reports, evidence, DAY) == retained


@pytest.mark.parametrize("full_reversal", [False, True])
def test_all_four_statuses_invalidation_multi_path_and_unbound_checkpoint(
    tmp_path, full_reversal,
):
    reports, run = hourly_command(tmp_path / "states")
    evidence = reports / "_evidence"
    target = reports / DAY / f"{DAY}.json"
    flat = group("平类", data_date=TRADE, strength=50, temperature="平", version="v2")
    updating = group(
        "待更新", data_date=None, strength=None, indicator="flashing_yellow",
        version="v2",
    )
    commodity = commodity_parent()
    assert submit_boards(run, commodity, flat, updating)["candidates"] == [COMMODITIES]
    classes = read_daily_json(reports, evidence, DAY)["classes"]
    assert classes["平类"]["status"] == "not_selected"
    assert classes["待更新"]["status"] == "pending_update"
    assert classes["待更新"]["data_date"] is None
    assert classes["待更新"]["strength"] is None
    assert classes["待更新"]["temperature"] is None
    assert classes["待更新"]["direction"] is None
    unproven = future("I", "DCE", 12)
    del unproven["detail_source"]
    partial = run("members", membership(
        COMMODITIES, f"{TRADE}T17:32", [unproven],
        page_timestamp=STAMP, class_version="v2", subpool_directory=False,
        complete=False,
    ))
    assert partial["status"] == "partial"
    interrupted = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert interrupted["status"] == "interrupted"
    assert interrupted["gaps"][0]["reason"] == "missing_date_proof_on_signal"
    assert interrupted["assets"] == interrupted["observations"] == []
    assert interrupted["completed_at"] is None

    assert submit_commodities(run, [future("ZN", "SHFE", 6)], "17:33")["complete"]
    complete = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert complete["status"] == "complete"
    assert complete["observations"][0]["code"] == "ZN"
    before = target.read_bytes()
    run("status", None)
    run("probe", board(f"{TRADE}T17:35", STAMP, [commodity]))
    run("reuse", {"page_timestamp": STAMP, "observed_at": mark("17:36")},
        options=("--op", "plan"))
    run("checkpoint", {"reason": "fixture interruption", "observed_at": mark("17:37")},
        options=("--op", "skip", "--scope-key", "unbound"))
    assert run("members", membership(
        "未绑定", f"{TRADE}T17:39", [],
    ))["status"] in {"unverified", "version_unverified"}
    incomplete_board = run("board", board(
        f"{TRADE}T18:01", mark("17:59"),
        [commodity | {"version": None, "row_date": None}],
        complete=False,
    ), hour="18", options=("--builtin-calendars",))
    assert incomplete_board["status"] == "partial"
    assert target.read_bytes() == before

    reversed_parent = commodity | {"strength": 85, "temperature": "热"}
    changed_rows = (
        [reversed_parent, flat, updating] if full_reversal else [reversed_parent]
    )
    reversal = run("board", board(
        f"{TRADE}T19:01", STAMP, changed_rows, complete=full_reversal,
    ), hour="19", options=("--builtin-calendars",))
    if full_reversal:
        assert COMMODITIES in reversal["candidates"]
    changed = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    assert changed["status"] in {"pending_update", "interrupted"}
    assert changed["assets"] == changed["observations"] == []
    assert changed["completed_at"] is None
    assert changed["version_key"] == ["class", "v2"]

    reports, run = hourly_command(tmp_path / "paths")
    evidence = reports / "_evidence"
    option, series = "股指期权", "深证100ETF认沽"
    hk = group(NAME, market="HK", strength=13, temperature="凉",
               data_date=TRADE, version="v2")
    equity_options = group(option, market="CN", data_date=TRADE,
                           temperature="热", version="v2")
    btc = group("BTC", market="加密币", strength=0, temperature="平",
                data_date=TRADE, version="v2", signals=["龙头已死"])
    assert set(submit_boards(run, hk, equity_options, btc)["candidates"]) == {
        NAME, option, "BTC",
    }
    inverse = "香港反向做空ETF"
    wrapper = subpool_row(inverse, 100, "热", kind="etf_group", inverse_proxy=True)
    run("members", membership(
        NAME, f"{TRADE}T17:32", [wrapper], page_timestamp=STAMP, class_version="v2",
    ))
    hit = member("7376.HK", market="HK", data_date=TRADE, signals=["温转热"],
                 detail_source="frames/7376-detail.png") | {"code": "7376.HK"}
    assert run("members", membership(
        NAME, f"{TRADE}T17:33", [hit], page_timestamp=STAMP, class_version="v2",
        page="subpool_components", subpool=inverse,
        subpool_identity=["HK", "etf_group", inverse],
    ))["complete"]
    assets = read_daily_json(reports, evidence, DAY)["classes"][NAME]["assets"]
    assert [(row["code"], row["path"]) for row in assets] == [
        ("7376.HK", [NAME, inverse]),
    ]

    option_wrapper = member(
        "sz100-put", name=series, market="CN", data_date=TRADE,
        instrument_type="option_series", signals=["温转热"],
    )
    run("members", membership(
        option, f"{TRADE}T17:34", [option_wrapper], page_timestamp=STAMP,
        class_version="v2",
    ))
    expiry = "2027年03月"
    contract = member(
        "90007852", market="CN", data_date=TRADE, instrument_type="option",
        signals=["温转热"], expiry_group=expiry,
    )
    assert run("members", membership(
        option, f"{TRADE}T17:35", [contract], page_timestamp=STAMP,
        class_version="v2", page="series_components", series=series,
        series_identity=["CN", "option_series", "sz100-put"],
        expiry_groups=[{"name": expiry, "count": 1}],
    ))["complete"]
    observations = read_daily_json(reports, evidence, DAY)["classes"][option][
        "observations"
    ]
    assert [(row["instrument_id"], row["path"]) for row in observations] == [
        ("90007852", [option, series]),
    ]

    pair = "CC.BTC/USDT" if full_reversal else "CRYPTO.BTC/USDT"
    direct = member(
        pair, name="Fan Token", market="加密币", instrument_type="crypto spot",
        data_date=TRADE,
        temperature="寒", strength=15, signals=["凉转寒"],
        detail_source="frames/BTC-detail.png",
    ) | {"code": pair, "currency": "USDT"}
    assert run("members", membership(
        "BTC", f"{TRADE}T17:36", [direct], page_timestamp=STAMP, class_version="v2",
        subpool_directory=False, directory_group="加密币",
        breadcrumb="金融资产 > 加密币",
    ))["complete"]
    assets = read_daily_json(reports, evidence, DAY)["classes"]["BTC"]["assets"]
    [crypto] = assets
    assert crypto["path"] == ["金融资产", "加密币", "BTC"]
    assert crypto["code"] == crypto["instrument_id"] == pair
    assert crypto["name"] == "Fan Token"
    withdrawal = board(f"{TRADE}T18:01", mark("17:59"), [hk, equity_options, btc])
    withdrawal["applicability"]["targets"]["HK"] = None
    withdrawal["applicability"]["target_evidence"]["HK"] = {"state": "unknown"}
    run("board", withdrawal, hour="18", options=("--builtin-calendars",))
    invalidated = read_daily_json(reports, evidence, DAY)["classes"][NAME]
    assert invalidated["status"] == "pending_update"
    assert invalidated["gaps"][0]["reason"] == "calendar_withdrawn"
    assert invalidated["assets"] == invalidated["observations"] == []
    target = reports / DAY / f"{DAY}.json"
    before = target.read_bytes()
    blocked = run("members", {
        "observed_at": mark("18:02"), "blocker": "login_security",
        "source": "fixture/login",
    }, hour="18")
    assert blocked["status"] == "login_security"
    assert target.read_bytes() == before

    reports, run = hourly_command(tmp_path / "zero")
    evidence = reports / "_evidence"
    submit_boards(run, hk)
    directory = [
        subpool_row(name, 10, "凉", kind="etf_group") for name in COUNTS
    ]
    run("members", membership(
        NAME, f"{TRADE}T17:32", directory, page_timestamp=STAMP, class_version="v2",
    ))
    for minute, (subpool, count) in enumerate(COUNTS.items(), start=33):
        run("members", membership(
            NAME, f"{TRADE}T17:{minute}", [
                member(f"{minute}{i:02}.HK", market="HK", data_date=None, strength=50)
                for i in range(count)
            ], page_timestamp=STAMP, class_version="v2", page="subpool_components",
            subpool=subpool, subpool_identity=["HK", "etf_group", subpool],
        ))
    zero = read_daily_json(reports, evidence, DAY)["classes"][NAME]
    assert zero["status"] == "complete"
    assert zero["assets"] == zero["observations"] == zero["gaps"] == []


def test_commodity_futures_1214_raw_codes_exclude_oi_and_signal_missing_detail_blocks(
    tmp_path,
):
    hits = [
        future("I", "DCE", 12), future("RB", "SHFE", 15), future("ZN", "SHFE", 6),
        future("OI", "CZCE", 39),
    ]
    quiet = [
        future(f"Q{i:02}", "DCE" if i < 56 else "SHFE", 47) | {"signals": []}
        for i in range(73)
    ]
    for row in quiet:
        del row["detail_source"]
    for missing_detail in (False, True):
        home = tmp_path / str(missing_detail)
        reports, run = hourly_command(home)
        evidence = reports / "_evidence"
        parent = commodity_parent() | {"version": mark("17:40")}
        submit_boards(run, parent)
        rows = [row.copy() for row in hits] + quiet
        if missing_detail:
            del rows[0]["detail_source"]
        assert len(rows) == 77
        result = run("members", membership(
            COMMODITIES, f"{TRADE}T17:41", rows, page_timestamp=STAMP,
            class_version=mark("17:40"), subpool_directory=False,
        ))
        assert result["complete"]
        item = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
        assert item["assets"] == []
        assert (item["strength"], item["temperature"], item["direction"]) == (
            17, "凉", "short",
        )
        assert item["data_date"] == TRADE
        assert item["source_version"] == mark("17:40")
        if missing_detail:
            assert item["status"] == "interrupted"
            assert item["observations"] == []
            assert item["completed_at"] is None
            assert [(gap["scope"], gap["reason"]) for gap in item["gaps"]] == [
                (f"{COMMODITIES}/I", "missing_date_proof_on_signal"),
            ]
            correction = membership(
                COMMODITIES, f"{TRADE}T17:42", hits + quiet, page_timestamp=STAMP,
                class_version=mark("17:40"), subpool_directory=False,
            )
            assert run("members", correction)["status"] == "unverified"
            after = read_daily_json(reports, evidence, DAY)
            assert after["classes"][COMMODITIES] == item
            continue
        assert item["status"] == "complete" and item["gaps"] == []
        assert [
            (row["code"], row["instrument_id"], row["market"], row["strength"])
            for row in item["observations"]
        ] == [("ZN", "ZN", "SHFE", 6), ("I", "I", "DCE", 12),
              ("RB", "RB", "SHFE", 15)]
        for row in item["observations"]:
            assert row["path"] == [COMMODITIES]
            assert row["signals"] == ["凉转寒"]
            assert row["instrument_type"] == "future"
            assert (row["direction"], row["action"]) == ("short", "observe_short")


def collection_cli(home, action, day=DAY):
    return subprocess.run(
        [sys.executable, str(SKILL / "collection.py"), action, "--day", day],
        capture_output=True, text=True, timeout=10,
        env=os.environ | {"HOME": str(home.resolve())},
    )


def test_hk_etf_stuck_and_external_render_icloud_broker_failures_do_not_block_completed_class(  # noqa: E501
    tmp_path, monkeypatch,
):
    guard = tmp_path / "guard"
    guard.mkdir()
    calls = tmp_path / "external-calls"
    (guard / "sitecustomize.py").write_text(
        "import pathlib, sys\n"
        "def guard(event, args):\n"
        "    requested = str(args[0]) if args else ''\n"
        "    if event in {'socket.connect', 'subprocess.Popen'} or (event == 'open'\n"
        "        and any(name in requested for name in "
        "('iCloud', 'CloudDocs', 'render_report.py'))):\n"
        f"        pathlib.Path({str(calls)!r}).write_text(event)\n"
        "        raise OSError('Fixture external service unavailable')\n"
        "sys.addaudithook(guard)\n",
        encoding="utf-8",
    )
    paths = [str(guard), str(SERVICE / "src"), os.environ.get("PYTHONPATH")]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, paths)))
    reports, run = hourly_command(tmp_path / "home")
    hk = group(NAME, market="HK", data_date=TRADE, strength=13,
               temperature="凉", version="v2")
    submit_boards(run, commodity_parent(), hk)
    retry = {"step_key": "scroll", "reason": "fixture timeout"}
    for minute in (32, 33):
        checkpoint = run(
            "checkpoint", retry | {"observed_at": mark(f"17:{minute}")},
            options=("--op", "record", "--scope-key", NAME),
        )
    assert checkpoint["retry_cap_reached"]
    assert submit_commodities(run, [
        future("I", "DCE", 12), future("RB", "SHFE", 15), future("ZN", "SHFE", 6),
    ], "17:34")["complete"]
    result = collection_cli(tmp_path / "home", "read-daily-json")
    assert result.returncode == 0, result.stderr
    item = json.loads(result.stdout)["classes"]
    assert item[NAME]["status"] == "interrupted"
    assert item[NAME]["gaps"][0]["reason"] == "retry_cap"
    assert item[NAME]["assets"] == item[NAME]["observations"] == []
    assert item[NAME]["completed_at"] is None
    assert item[COMMODITIES]["status"] == "complete"
    assert [row["code"] for row in item[COMMODITIES]["observations"]] == [
        "ZN", "I", "RB",
    ]
    assert not calls.exists()
    evidence = reports / "_evidence"
    assert (evidence / DAY / "checkpoints").is_dir()



def test_redaction_separates_raw_evidence_and_preserves_single_commit_binding_chain(
    tmp_path,
):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    trade = commodity_parent()
    unrelated = group(
        "另一个大类", data_date=TRADE, strength=50, temperature="平", version="v2",
    )
    submit_boards(run, trade, unrelated)
    first = future("ZN", "SHFE", 6) | {
        "detail_source": "frames/7500-detail.png", "name": "锌",
    }
    assert submit_commodities(run, [first])["complete"]
    document = read_daily_json(reports, evidence, DAY)
    old = document["classes"][COMMODITIES]
    path = reports / DAY / f"{DAY}.json"
    assert all(word not in path.read_text() for word in (
        "frames/", "detail_source", "fixture/", "board_observations-",
    ))
    assert old["observations"][0]["name"] == "锌"
    pool = evidence / DAY / "pool"
    [first_record] = pool.glob("member_observations-*.json")
    raw = first_record.read_bytes()
    assert b"frames/7500-detail.png" in raw and b"fixture/" in raw
    assert set(pool.parent.iterdir()) == {pool}
    dates = evidence / ".daily-json/bindings" / DAY
    binding_id = old["evidence_binding"]["binding_id"]
    before = path.read_bytes()
    binding_files = set(dates.iterdir())
    candidate = old["observations"][0]
    forbidden = [
        candidate | {"name": "/Users/example/credentials.json"},
        *(candidate | {"name": f"{key}=demo12345"}
          for key in ("token", "api_token", "my_secret", "auth_token")),
        *(candidate | {"instrument_id": identity, "market": "CRYPTO",
                       "code": "BTC/USDT"}
          for identity in (".ssh/id_rsa", "../BTC/USDT", "foo.bar/baz")),
        candidate | {"signals": ["session_token=demo12345"]},
        candidate | {"code": "Bearer fixture-sensitive-token"},
        candidate | {"path": ["商品期货", "frames/7500-detail.png"]},
        candidate | {"signals": ["api_key=fixture-sensitive-token"]},
        candidate | {"token": "fixture-sensitive-token"},
    ]
    for row in forbidden:
        with pytest.raises(ValueError):
            upsert_class(
                reports, evidence, DAY, class_snapshot(COMMODITIES) | {
                    "observations": [row],
                }, pool_files=[],
            )
        assert set(dates.iterdir()) == binding_files
        assert path.read_bytes() == before
    with pytest.raises(ValueError):
        upsert_class(reports, evidence, DAY, class_snapshot(COMMODITIES) | {
            "status": "interrupted", "completed_at": None, "gaps": [
                {"scope": COMMODITIES, "reason": "uncaught external error",
                 "detected_at": mark("17:32")},
            ],
        }, pool_files=[])
    assert set(dates.iterdir()) == binding_files
    assert path.read_bytes() == before

    trade = trade | {"version": "v3"}
    run("board", board(f"{TRADE}T18:01", mark("17:59"), [trade, unrelated]),
        hour="18", options=("--builtin-calendars",))
    assert run("members", membership(
        COMMODITIES, f"{TRADE}T18:02", [future("RB", "SHFE", 15)],
        page_timestamp=mark("17:59"), class_version="v3", subpool_directory=False,
    ), hour="18")["complete"]
    newest = read_daily_json(reports, evidence, DAY)["classes"][COMMODITIES]
    ids = [newest["evidence_binding"]["binding_id"]]
    history = []
    while ids[-1] is not None:
        record_bytes = (dates / f"{ids[-1]}.json").read_bytes()
        assert sha256(record_bytes).hexdigest() == ids[-1]
        record = json.loads(record_bytes)
        history.append(record)
        for ref in record["pool_files"]:
            digest = sha256((pool / ref["file"]).read_bytes()).hexdigest()
            assert digest == ref["sha256"]
        ids.append(record["previous_binding_id"])
    assert binding_id in ids
    assert history[-1]["class_revision"] == 1
    assert first_record.name in {ref["file"] for ref in history[-1]["pool_files"]}
    latest_members = [
        ref["file"] for ref in history[0]["pool_files"]
        if ref["kind"] == "member_observations"
    ]
    assert len(latest_members) == 1
    assert "RB" == json.loads((pool / latest_members[0]).read_bytes())[
        "record"
    ]["members"][0]["instrument_id"]
    held = first_record.with_name(".tmp-held-historical")
    first_record.rename(held)
    path.write_bytes(b"{")
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    assert path.read_bytes() == b"{"
    held.rename(first_record)
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode == 0


def test_interrupted_first_and_update_writes_post_replace_crash_and_retry(
    tmp_path, monkeypatch,
):
    reports = tmp_path.resolve() / "reports"
    evidence = reports / "_evidence"
    target = reports / DAY / f"{DAY}.json"
    watermark = evidence / ".daily-json" / f"{DAY}.commit-meta.json"
    replace = os.replace
    fsync = os.fsync

    def put(name):
        return upsert_class(reports, evidence, DAY, class_snapshot(name), pool_files=[])

    def break_before(failure_path):
        def interrupted(source, destination):
            if failure_path(destination):
                raise OSError("pre-replace failure")
            replace(source, destination)
        return interrupted

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", break_before(lambda path: path == target))
        with pytest.raises(OSError, match="pre-replace failure"):
            put("甲")
    assert not watermark.exists()
    assert not target.exists()
    missing = read_in_new_process_status(reports, evidence)
    assert missing == {"status": "missing", "report_date": DAY}

    assert put("甲")["changed"]
    first = target.read_bytes()
    for failure in (
        lambda path: path.parent.parent.name == "bindings",
        lambda path: path == target,
    ):
        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", break_before(failure))
            with pytest.raises(OSError, match="pre-replace failure"):
                put("乙")
        assert target.read_bytes() == first
        assert set(read_in_new_process(target)["classes"]) == {"甲"}

    published = False

    def record_replace(source, destination):
        nonlocal published
        replace(source, destination)
        if destination == target:
            published = True

    def interrupt_directory_sync(fd):
        if published:
            raise OSError("post-replace failure")
        fsync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", record_replace)
        patch.setattr(os, "fsync", interrupt_directory_sync)
        with pytest.raises(OSError, match="post-replace failure"):
            put("乙")
    after = read_in_new_process(target)
    assert set(after["classes"]) == {"甲", "乙"} and after["revision"] == 2
    assert put("乙") == {"changed": False, "outcome": "unchanged"}
    assert read_in_new_process(target) == after
    assert json.loads(watermark.read_bytes())["revision"] == 2

    published = False
    open_file = os.open

    def interrupt_readback(path, *args, **kwargs):
        if published and path == target.name:
            raise OSError("readback failure")
        return open_file(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", record_replace)
        patch.setattr(os, "open", interrupt_readback)
        with pytest.raises(daily_class_store.DailyJsonCorruptError):
            put("丙")
    newest = read_in_new_process(target)
    assert set(newest["classes"]) == {"甲", "乙", "丙"} and newest["revision"] == 3
    assert put("丙") == {"changed": False, "outcome": "unchanged"}
    assert read_in_new_process(target) == newest
    assert set(target.parent.iterdir()) == {target}


def read_in_new_process_status(reports, evidence):
    proc = subprocess.run(
        [
            sys.executable, "-c",
            "import json, pathlib, sys; "
            "from trend_v3.daily_class_store import inspect_daily_json; "
            "print(json.dumps(inspect_daily_json(*map(pathlib.Path, sys.argv[1:3]), "
            "sys.argv[3])))",
            str(reports), str(evidence), DAY,
        ],
        capture_output=True, text=True, timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)



@pytest.mark.parametrize("defect", [
    "truncated", "duplicate", "nan", "infinity", "schema", "day", "symlink", "deleted",
])
def test_corrupt_and_post_commit_missing_json_fail_fast_and_controlled_pool_rebuild(
    tmp_path, defect,
):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    target = reports / DAY / f"{DAY}.json"
    submit_boards(run, commodity_parent())
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    document = read_daily_json(reports, evidence, DAY)
    original = target.read_bytes()
    if defect == "symlink":
        link_target = tmp_path / "do-not-touch"
        link_target.write_bytes(original)
        target.unlink()
        target.symlink_to(link_target)
    elif defect == "deleted":
        target.unlink()
    else:
        bad = {
            "truncated": b"{",
            "duplicate": b'{"revision": 77, ' + original[1:],
            "nan": original.replace(b'"strength": 17.0', b'"strength": NaN'),
            "infinity": original.replace(b'"strength": 17.0', b'"strength": Infinity'),
            "schema": json.dumps(dict(
                (key, value) for key, value in document.items() if key != "classes"
            )).encode(),
            "day": original.replace(b'"report_date": "2026-12-15"',
                                    b'"report_date": "2026-12-16"'),
        }[defect]
        assert bad != original
        target.write_bytes(bad)

    result = collection_cli(tmp_path, "read-daily-json")
    assert result.returncode != 0
    assert json.loads(result.stdout) == {
        "status": "needs_verification", "report_date": DAY,
    }
    with pytest.raises(daily_class_store.DailyJsonCorruptError):
        read_daily_json(reports, evidence, DAY)
    with pytest.raises(daily_class_store.DailyJsonCorruptError):
        upsert_class(reports, evidence, DAY, class_snapshot("新类"), pool_files=[])
    if defect == "deleted":
        assert not target.exists()
    elif defect == "symlink":
        assert target.is_symlink() and link_target.read_bytes() == original
    else:
        assert target.read_bytes() == bad

    pool = evidence / DAY / "pool"
    failed = pool.with_name("test-held-pool")
    pool.rename(failed)
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    failed.rename(pool)
    corrupt_pool = pool / "corrupt.json"
    corrupt_pool.write_text("{", encoding="utf-8")
    corrupt_pool.chmod(0o600)
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    corrupt_pool.unlink()
    [member_file] = pool.glob("member_observations-*.json")
    held_member = member_file.with_name(".tmp-test-held-member")
    member_file.rename(held_member)
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    held_member.rename(member_file)
    assert collection_cli(tmp_path, "read-daily-json").returncode != 0

    rebuilt = collection_cli(tmp_path, "rebuild-daily-json")
    assert rebuilt.returncode == 0, rebuilt.stderr
    repaired = json.loads(rebuilt.stdout)
    assert repaired == read_daily_json(reports, evidence, DAY)
    assert repaired["revision"] == document["revision"] + 1
    assert repaired["classes"][COMMODITIES]["status"] == "complete"
    assert repaired["classes"][COMMODITIES]["observations"][0]["code"] == "ZN"
    assert set(pool.parent.iterdir()) == {pool}
    isolated = list((evidence / ".daily-json").glob(f"{DAY}.corrupt-*.json"))
    if defect == "deleted":
        assert isolated == []
    else:
        [saved] = isolated
        if defect == "symlink":
            assert saved.is_symlink() and link_target.read_bytes() == original
        else:
            assert saved.read_bytes() == bad


def test_multi_path_same_instrument_and_missing_asset_code_rules(tmp_path):
    hk = group(NAME, market="HK", data_date=TRADE, strength=86,
               temperature="温", version="v2")
    subpools = ["乙基金", "甲基金"]
    expected_paths = sorted([NAME, child] for child in subpools)
    for omit_code in (False, True):
        reports, run = hourly_command(tmp_path / str(omit_code))
        submit_boards(run, hk)
        directory = [
            subpool_row(child, 85, "温", kind="etf_group") for child in subpools
        ]
        run("members", membership(
            NAME, f"{TRADE}T17:32", directory, class_version="v2", page_timestamp=STAMP,
        ))
        hit = member(
            "3032.HK", market="HK", data_date=TRADE, strength=91,
            signals=["温转热"], leveraged=False, detail_source="frames/3032-detail.png",
        )
        if not omit_code:
            hit["code"] = "3032.HK"
        for minute, child in enumerate(subpools, start=33):
            result = run("members", membership(
                NAME, f"{TRADE}T17:{minute}", [hit], class_version="v2",
                page_timestamp=STAMP, page="subpool_components", subpool=child,
                subpool_identity=["HK", "etf_group", child],
            ))
        assert result["complete"]
        saved = read_daily_json(reports, reports / "_evidence", DAY)["classes"][NAME]
        if omit_code:
            assert saved["status"] == "interrupted"
            assert saved["assets"] == saved["observations"] == []
            assert saved["completed_at"] is None
            assert {gap["reason"] for gap in saved["gaps"]} == {
                "missing_candidate_code",
            }
            continue
        assert saved["status"] == "complete"
        [asset] = saved["assets"]
        assert asset["name"] is None
        assert asset["code"] == "3032.HK"
        assert asset["path"] == expected_paths[0]
        assert asset["paths"] == expected_paths
        assert saved["observations"] == [] and saved["gaps"] == []


def test_rejects_whole_board_before_writing_a_binding(tmp_path):
    reports, run = hourly_command(tmp_path)
    parent = commodity_parent()
    submit_boards(run, parent)
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    target = reports / DAY / f"{DAY}.json"
    bindings = reports / "_evidence/.daily-json/bindings" / DAY
    before = target.read_bytes(), set(bindings.iterdir())
    rows = [
        group(name, strength=50, data_date=TRADE, version=version)
        for name, version in (("A", "v3"), ("Z", "/Users/example/secret"))
    ]
    with pytest.raises(AssertionError, match="sensitive"):
        run("board", board(f"{TRADE}T18:01", mark("17:59"), rows), hour="18")
    assert (target.read_bytes(), set(bindings.iterdir())) == before


def test_same_class_withdrawal_observes_concurrent_completion(tmp_path):
    reports = tmp_path.resolve()
    evidence = reports / "_evidence"
    projected, entered = Event(), Event()
    snapshot = class_snapshot(COMMODITIES)

    def complete(previous):
        assert previous == {}
        with (evidence / ".daily-json" / f"{DAY}.lock").open() as lock:
            with pytest.raises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        projected.set()
        assert entered.wait(timeout=5)
        yield snapshot, []

    def withdraw(previous):
        assert previous[COMMODITIES]["status"] == "complete"
        yield snapshot | {"status": "interrupted", "completed_at": None}, []

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(daily_class_store.sync_classes, reports, evidence, DAY,
                            complete, from_projection=True)
        assert projected.wait(timeout=5)
        second = pool.submit(daily_class_store.sync_classes, reports, evidence, DAY,
                             withdraw, from_projection=True)
        entered.set()
        assert first.result(timeout=10)[COMMODITIES]["changed"]
        assert second.result(timeout=10)[COMMODITIES]["changed"]
    saved = read_daily_json(reports, evidence, DAY)
    assert saved["classes"][COMMODITIES]["status"] == "interrupted"


def test_checkpoint_scope_and_old_retry_cap(tmp_path):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    parent = group(NAME, market="HK", data_date=TRADE, strength=86,
                   temperature="温", version="v2")
    submit_boards(run, parent)
    rows = [subpool_row(child, 85, "温", kind="etf_group") for child in ("A", "B")]

    def scan(clock, members, **extra):
        return run("members", membership(
            NAME, f"{TRADE}T{clock}", members, **extra,
        ), hour=clock[:2])

    scan("17:32", rows, page_timestamp=STAMP, class_version="v2")
    scan("17:33", [member("3032.HK", market="HK", data_date=None, strength=50)],
         page_timestamp=STAMP, class_version="v2", page="subpool_components",
         subpool="A", subpool_identity=["HK", "etf_group", "A"])

    def retry(scope, clock):
        return run("checkpoint", {
            "step_key": "scroll", "reason": "fixture timeout",
            "observed_at": mark(clock),
        }, hour=clock[:2], options=("--op", "record", "--scope-key", scope))

    def saved():
        return read_daily_json(reports, evidence, DAY)["classes"][NAME]

    before = saved()
    assert not retry(f"{NAME}/A", "17:34")["retry_cap_reached"]
    assert retry(f"{NAME}/A", "17:35")["retry_cap_reached"]
    assert saved() == before
    for scope in (f"/{NAME}", f"{NAME}/", f"{NAME}/../B", f"{NAME}//B"):
        with pytest.raises(AssertionError, match="invalid checkpoint scope"):
            retry(scope, "17:36")
    assert not retry(f"{NAME}/B", "17:37")["retry_cap_reached"]
    assert retry(f"{NAME}/B", "17:38")["retry_cap_reached"]
    assert saved()["gaps"][0]["scope"] == f"{NAME}/B"
    assert saved()["gaps"][0]["reason"] == "retry_cap"
    listed = run("checkpoint", None, options=("--op", "status"))
    assert listed["scopes"] == [f"{NAME}/A", f"{NAME}/B"]
    checkpoint_dir = evidence / DAY / "checkpoints"
    assert len(list(checkpoint_dir.glob("*.json"))) == 2

    page = mark("17:59")
    run("board", board(f"{TRADE}T18:01", page, [parent | {"version": "v3"}]),
        hour="18", options=("--builtin-calendars",))
    scan("18:02", rows, page_timestamp=page, class_version="v3")
    before = saved()
    fresh = retry(f"{NAME}/B", "18:03")
    assert not fresh["retry_cap_reached"] and len(fresh["retries"]) == 1
    assert saved() == before and saved()["source_version"] == "v3"


def test_late_checkpoint_retains_active_hard_stop(tmp_path):
    reports, run = hourly_command(tmp_path)
    submit_boards(run, commodity_parent())
    opts = ("--scope-key", COMMODITIES)
    retry = {"step_key": "scroll", "reason": "timeout", "observed_at": mark("17:31")}
    run("checkpoint", retry, options=(*opts, "--op", "record"))
    run("checkpoint", retry | {"observed_at": mark("17:32"), "hard_stop": True},
        options=(*opts, "--op", "skip"))
    checkpoint, = (reports / "_evidence" / DAY / "checkpoints").glob("*.json")
    before = checkpoint.read_bytes()
    late = run("checkpoint", retry | {"observed_at": mark("17:30")},
               options=(*opts, "--op", "record"))
    assert late["hard_stop"] and late["skipped"] and len(late["retries"]) == 1
    assert checkpoint.read_bytes() == before


def test_same_time_checkpoint_cannot_replace_completed_class(
    tmp_path, visual,  # noqa: F811
):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    submit_boards(run, commodity_parent())
    path = evidence / ".hourly-visual.json"
    state = json.loads(path.read_bytes())
    args = SimpleNamespace(
        state=path, action="checkpoint", day=DAY, launch=NEW, slot=SLOT, op="skip",
        scope_key=COMMODITIES,
    )
    event = {"observed_at": mark("17:32"), "reason": "timeout"}
    result = visual.checkpoint_command(args, event, state)
    assert result["skipped"] and args.checkpoint_failure
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    target = reports / DAY / f"{DAY}.json"
    before = target.read_bytes()
    visual.sync_daily_json_from_hourly(args, event, result, state)
    assert target.read_bytes() == before


@pytest.mark.parametrize("flag", ["withdrawn", "removed"])
def test_withdrawn_child_interrupts_completed_projection(tmp_path, flag):
    reports, run = hourly_command(tmp_path)
    parent = group(NAME, market="HK", data_date=TRADE, strength=86,
                   temperature="温", version="v2")
    submit_boards(run, parent)
    first, second = [
        subpool_row(child, 85, "温", kind="etf_group") for child in ("A", "B")
    ]

    def scan(clock, rows, **extra):
        return run("members", membership(
            NAME, f"{TRADE}T{clock}", rows, page_timestamp=STAMP,
            class_version="v2", **extra,
        ))

    scan("17:32", [first, second])
    scan("17:33", [member("3032.HK", market="HK", data_date=None, strength=50)],
         page="subpool_components", subpool="A",
         subpool_identity=["HK", "etf_group", "A"])
    scan("17:34", [first | {flag: True}], complete=False)
    leaf = member("3033.HK", market="HK", data_date=None, strength=50)
    result = scan("17:35", [leaf], page="subpool_components", subpool="B",
                  subpool_identity=["HK", "etf_group", "B"])
    assert result["complete"]
    saved = read_daily_json(reports, reports / "_evidence", DAY)["classes"][NAME]
    assert saved["status"] == "interrupted"
    assert [gap["reason"] for gap in saved["gaps"]] == ["member_withdrawn"]


def test_rebuild_rejects_omitting_an_entire_committed_class(tmp_path):
    reports, run = hourly_command(tmp_path)
    submit_boards(run, commodity_parent())
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    run("board", board(f"{TRADE}T18:01", mark("17:59"), [
        group("B", strength=50, data_date=TRADE, version="v3"),
    ]), hour="18")
    target = reports / DAY / f"{DAY}.json"
    assert set(read_in_new_process(target)["classes"]) == {COMMODITIES, "B"}
    target.write_bytes(b"{")
    assert collection_cli(tmp_path, "rebuild-daily-json").returncode != 0
    assert target.read_bytes() == b"{"



def test_rebuild_projects_while_holding_day_lock(tmp_path, visual):  # noqa: F811
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    submit_boards(run, commodity_parent())
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    (reports / DAY / f"{DAY}.json").write_bytes(b"{")

    def project():
        with (evidence / ".daily-json" / f"{DAY}.lock").open() as lock:
            with pytest.raises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return visual.project_daily_class_snapshots(evidence, DAY)

    rebuilt = daily_class_store.commit_rebuilt_daily_json(
        reports, evidence, DAY, project,
    )
    assert rebuilt["classes"][COMMODITIES]["status"] == "complete"



@pytest.mark.parametrize("identity", [".ssh/id_rsa", "etc/passwd"])
def test_member_gap_rejects_path_before_writing_daily_report(tmp_path, identity):
    reports, run = hourly_command(tmp_path)
    evidence = reports / "_evidence"
    flat = group("平类", data_date=TRADE, strength=50, temperature="平", version="v2")
    submit_boards(run, commodity_parent(), flat)
    target = reports / DAY / f"{DAY}.json"
    bindings = evidence / ".daily-json/bindings" / DAY
    before = target.read_bytes(), set(bindings.iterdir())
    row = future(identity, "DCE", 12)
    del row["detail_source"]
    with pytest.raises(AssertionError, match="invalid or sensitive daily class gap"):
        submit_commodities(run, [row])
    assert (target.read_bytes(), set(bindings.iterdir())) == before
    if identity.startswith("."):
        snapshot = class_snapshot(COMMODITIES) | {
            "status": "interrupted", "completed_at": None, "gaps": [{
                "scope": f"{COMMODITIES}/{identity}",
                "reason": "missing_date_proof_on_signal", "detected_at": mark("17:32"),
            }],
        }
        with pytest.raises(ValueError, match="invalid or sensitive daily class gap"):
            upsert_class(reports, evidence, DAY, snapshot, pool_files=[])
        assert (target.read_bytes(), set(bindings.iterdir())) == before


def test_partial_board_revokes_only_verified_disqualification(tmp_path):
    reports, run = hourly_command(tmp_path)
    parent = commodity_parent()
    submit_boards(run, parent)
    assert submit_commodities(run, [future("ZN", "SHFE", 6)])["complete"]
    target = reports / DAY / f"{DAY}.json"
    before = target.read_bytes()
    for hour, change in enumerate((
        {"row_date": None}, {"source": None}, {"strength": None},
        {"temperature": None}, {}, {"strength": 50, "temperature": "平"},
    ), start=18):
        result = run("board", board(
            f"{TRADE}T{hour}:01", STAMP, [parent | change], complete=False,
        ), hour=str(hour), options=("--builtin-calendars",))
        assert result["status"] == "partial"
        if hour < 23:
            assert target.read_bytes() == before
    saved = read_in_new_process(target)["classes"][COMMODITIES]
    assert saved["status"] == "interrupted"
    assert saved["assets"] == saved["observations"] == []
    assert saved["completed_at"] is None
    assert saved["gaps"][0]["reason"] == "pending_rescan"


def test_late_unbound_retry_leaves_active_checkpoint_unchanged(tmp_path):
    reports, run = hourly_command(tmp_path)
    submit_boards(run, commodity_parent())
    opts = ("--scope-key", COMMODITIES, "--op", "record")
    retry = {"step_key": "open", "reason": "timeout", "observed_at": mark("17:32")}
    assert not run("checkpoint", retry, options=opts)["retry_cap_reached"]
    checkpoint, = (reports / "_evidence" / DAY / "checkpoints").glob("*.json")
    before = checkpoint.read_bytes()
    retry["step_key"] = "scroll"
    late = run("checkpoint", retry | {"observed_at": mark("17:30")}, options=opts)
    assert len(late["retries"]) == 1 and checkpoint.read_bytes() == before
    active = run("checkpoint", retry | {"observed_at": mark("17:33")}, options=opts)
    assert len(active["retries"]) == 2 and not active["retry_cap_reached"]
    assert not (reports / DAY / f"{DAY}.json").exists()


@pytest.mark.parametrize("pair", ["BTC/USDT", "CC.BTC/USDT", "CRYPTO.BTC/USDT"])
def test_crypto_pair_survives_missing_code_gap(tmp_path, pair):
    reports, run = hourly_command(tmp_path)
    parent = group("BTC", market="加密币", data_date=TRADE, strength=13,
                   temperature="寒", version="v2")
    submit_boards(run, parent)
    row = member(pair, market="加密币", instrument_type="crypto spot", data_date=TRADE,
                 strength=15, signals=["凉转寒"], detail_source="frames/BTC-detail.png")
    assert run("members", membership(
        "BTC", f"{TRADE}T17:32", [row], page_timestamp=STAMP, class_version="v2",
        subpool_directory=False,
    ))["complete"]
    saved = read_in_new_process(reports / DAY / f"{DAY}.json")["classes"]["BTC"]
    assert saved["status"] == "interrupted"
    assert [(g["scope"], g["reason"]) for g in saved["gaps"]] == [
        (f"BTC/{pair}", "missing_candidate_code"),
    ]
