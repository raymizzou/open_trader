import json
from datetime import datetime, timedelta

import pytest
from test_collection_recovery import private
from test_daily_class_json import (
    crypto_held_row,
    hk_held_row,
    hourly_command,
    stock_held_row,
)
from test_daily_tab_schedule import (
    capture_command,
    run_capture_command,
    tick_visible_wechat,
)
from test_daily_tab_schedule import host as host

from trend_v3.paper_store import transaction

DAY = "2026-12-15"
BASIS = "2026-12-14"
AT = f"{DAY}T08:05:00+08:00"
SOL = {
    "code": "CC.SOLUSDT", "market": "CRYPTO", "product_type": "crypto", "name": "SOL",
}
HK_STOCK = {
    "market": "HK", "product_type": "stock", "code": "HK.09990", "name": "测试股",
}
HK_TARGET = {"search": "09990", "market": "HK", "data_date": BASIS}
CORRUPT = {"status": "skip", "reason": "corrupt"}


def watch_document(symbols, at=AT):
    return {"schema_version": 1, "updated_at": at, "symbols": symbols}


def watch_identity(path):
    state = path.stat()
    return state.st_ino, state.st_mtime_ns, state.st_ctime_ns


def test_watch_file_follows_durable_positions_and_survives_restart(tmp_path):
    from trend_v3.held_watch import write_held_watch

    root = tmp_path / "broker"
    root.mkdir(mode=0o755)
    state = root / "execution"
    state.mkdir(mode=0o700)
    database = state / "state.sqlite3"
    watch = root / "held-watch.json"
    start = datetime.fromisoformat(AT)
    write_held_watch(root, database, start)
    assert json.loads(watch.read_bytes()) == watch_document([])
    line = {"code": "CC.SOLUSDT", "market": "CRYPTO", "product": "crypto"}

    def position(quantity):
        body = line | {"quantity": quantity, "attribution_verified": True, "as_of": AT}
        with transaction(database) as db:
            db.execute("INSERT OR REPLACE INTO positions VALUES (?, ?)",
                       ("synthetic-position", json.dumps(body)))

    position("-2")
    filled_at = start + timedelta(minutes=1)
    write_held_watch(root, database, filled_at)
    filled = watch_document([SOL], filled_at.isoformat())
    assert json.loads(watch.read_bytes()) == filled
    first = watch_identity(watch)
    assert watch.stat().st_mode & 0o777 == 0o600
    write_held_watch(root, database, filled_at + timedelta(minutes=1))
    assert watch_identity(watch) == first
    assert json.loads(watch.read_bytes()) == filled
    position("0")
    closed_at = filled_at + timedelta(minutes=2)
    write_held_watch(root, database, closed_at)
    assert json.loads(watch.read_bytes()) == watch_document([], closed_at.isoformat())


@pytest.fixture
def scheduled_watch(host):  # noqa: F811
    host.tick(f"{BASIS}T16:00:00")
    tick_visible_wechat(host, f"{DAY}T08:00:00")
    command = capture_command(host.actions.events[-1][1])
    return lambda: run_capture_command(host, [*command, "held-watch"], AT)


@pytest.mark.parametrize(("raw", "expected"), [
    (None, {"status": "skip", "reason": "missing"}),
    (watch_document([]), {"status": "skip", "reason": "empty"}),
    ({"bad": "format"}, CORRUPT),
    ([SOL], CORRUPT),
    (watch_document([SOL]) | {"schema_version": 2}, CORRUPT),
    (watch_document([SOL]) | {"schema_version": True}, CORRUPT),
    (watch_document([SOL], f"{DAY}T08:05:00"), CORRUPT),
    (watch_document([HK_STOCK]), {"status": "ready", "targets": [HK_TARGET]}),
])
def test_watch_skips_absent_empty_corrupt_or_stock_lists(
    host,  # noqa: F811
    scheduled_watch, raw, expected,
):
    watch = host.root / "held-watch.json"
    if raw is not None:
        host.write_private(watch, raw)
    assert scheduled_watch() == expected
    assert watch.exists() is (raw is not None)


def test_watch_reuses_only_the_requested_symbols_own_reading(host, scheduled_watch):  # noqa: F811
    watch = host.root / "held-watch.json"
    host.write_private(watch, watch_document([SOL]))
    first = watch_identity(watch)
    expected = {"status": "ready", "targets": [{"search": "SOL", "data_date": BASIS}]}
    assert scheduled_watch() == expected
    for symbol in ("ETH", "SOL"):
        row = crypto_held_row(symbol, AT, source=f"fixture/held-{symbol}")
        host.skill("held", {"observed_at": AT, "observations": [row]})
        result = scheduled_watch()
        assert result == (expected if symbol == "ETH" else {
            "status": "skip", "reason": "already_collected",
        })
    assert watch_identity(watch) == first
    assert json.loads(watch.read_bytes()) == watch_document([SOL])


def test_watch_waits_until_the_data_day_ends_at_taipei_midnight(host):  # noqa: F811
    host.tick(f"{BASIS}T16:00:00")
    host.write_private(host.root / "held-watch.json", watch_document([SOL]))
    command = capture_command(host.actions.events[-1][1])
    slot = command.index("--slot") + 1
    command[slot] = f"{BASIS}T23:00+08:00"
    before = run_capture_command(host, [*command, "held-watch"], f"{BASIS}T23:59+08:00")
    assert before == {"status": "skip", "reason": "not_due"}
    command[slot] = f"{DAY}T00:00+08:00"
    midnight = run_capture_command(host, [*command, "held-watch"], f"{DAY}T00:00+08:00")
    assert midnight == {
        "status": "ready", "targets": [{"search": "SOL", "data_date": BASIS}],
    }


STOCK = {"market": "CN", "product_type": "stock", "code": "SZ.300999", "name": "测试股"}
STOCK_TARGET = {"search": "300999", "market": "CN", "data_date": BASIS}
SOL_TARGET = {"search": "SOL", "data_date": BASIS}


def test_evening_watch_opens_stock_collection_at_1600(tmp_path):
    from trend_v3.held_watch import read_held_watch

    reports, run = hourly_command(tmp_path / "evening", DAY, BASIS)
    root = reports.parent
    private(root / "held-watch.json", watch_document([SOL, STOCK, HK_STOCK]))

    def watch(when):
        return read_held_watch(root, DAY, datetime.fromisoformat(when))

    assert watch(f"{BASIS}T15:59:00+08:00") == {"status": "skip", "reason": "not_due"}
    assert watch(f"{BASIS}T16:00:00+08:00") == {
        "status": "ready", "targets": [STOCK_TARGET, HK_TARGET],
    }
    at = f"{BASIS}T18:05:00+08:00"
    for row in (stock_held_row(at), hk_held_row(at)):
        assert run("held", {"observed_at": at, "observations": [row]}, hour="18")[
            "status"
        ] == "updated"
    assert watch(at) == {"status": "skip", "reason": "not_due"}
    assert watch(f"{DAY}T00:00:00+08:00") == {
        "status": "ready", "targets": [SOL_TARGET],
    }


@pytest.mark.parametrize(("day", "evening", "cn_date", "hk_date"), [
    ("2026-12-28", "2026-12-27", "2026-12-25", "2026-12-24"),
    ("2026-10-08", "2026-10-07", "2026-09-30", "2026-10-07"),
])
def test_evening_watch_uses_each_stocks_last_session(
    tmp_path, day, evening, cn_date, hk_date,
):
    from trend_v3.held_watch import read_held_watch

    private(tmp_path / "held-watch.json", watch_document([SOL, STOCK, HK_STOCK]))
    assert read_held_watch(tmp_path, day, datetime.fromisoformat(
        f"{evening}T16:00:00+08:00",
    )) == {"status": "ready", "targets": [
        STOCK_TARGET | {"data_date": cn_date}, HK_TARGET | {"data_date": hk_date},
    ]}


@pytest.mark.parametrize(("day", "expected"), [
    ("2026-12-15", "2026-12-14"),
    ("2026-12-20", "2026-12-18"),
    ("2026-12-21", "2026-12-18"),
    ("2026-10-08", "2026-09-30"),
    ("2028-02-01", None),
])
def test_stock_watch_uses_recent_cn_session(tmp_path, day, expected):
    from trend_v3.held_watch import read_held_watch

    private(tmp_path / "held-watch.json", watch_document([STOCK | {"market": "SZ"}]))
    now = datetime.fromisoformat(f"{day}T08:05+08:00")
    result = read_held_watch(tmp_path, day, now)
    assert result == (
        {"status": "ready", "targets": [STOCK_TARGET | {"data_date": expected}]}
        if expected else {"status": "skip", "reason": "calendar_unavailable"}
    )


@pytest.mark.parametrize("changes", [
    {"code": "SH.300999"}, {"code": "300999.SZ"}, {"market": "SH"},
])
def test_stock_watch_rejects_conflicting_exchange_identity(tmp_path, changes):
    from trend_v3.held_watch import read_held_watch

    private(tmp_path / "held-watch.json", watch_document([STOCK | changes]))
    assert read_held_watch(tmp_path, DAY, datetime.fromisoformat(AT)) == {
        "status": "skip", "reason": "corrupt",
    }


def test_unsupported_stock_markets_are_skipped_in_mixed_watch(tmp_path):
    from trend_v3.held_watch import read_held_watch

    watch = tmp_path / "held-watch.json"
    unsupported = [
        STOCK | {"market": "US", "code": "US.EXAMPLE"},
        HK_STOCK | {"product_type": "etf", "code": "HK.02800"},
        HK_STOCK | {"product_type": "etf", "code": "HK.07376"},
    ]
    now = datetime.fromisoformat(AT)
    private(watch, watch_document(unsupported))
    assert read_held_watch(tmp_path, DAY, now) == {
        "status": "skip", "reason": "unsupported_market",
    }
    private(watch, watch_document([*unsupported, STOCK, HK_STOCK]))
    assert read_held_watch(tmp_path, DAY, now) == {
        "status": "ready", "targets": [STOCK_TARGET, HK_TARGET],
    }


def test_mixed_watch_includes_hk_stock_without_leading_zero(tmp_path):
    from trend_v3.held_watch import read_held_watch

    hk = HK_STOCK | {"code": "HK.80001"}
    hk_target = HK_TARGET | {"search": "80001"}
    private(tmp_path / "held-watch.json", watch_document([SOL, STOCK, hk]))
    assert read_held_watch(tmp_path, DAY, datetime.fromisoformat(AT)) == {
        "status": "ready", "targets": [SOL_TARGET, STOCK_TARGET, hk_target],
    }


@pytest.mark.parametrize(("missing", "no_proof"), [
    ("CN", False), ("HK", False), ("HK", True),
])
def test_stock_watch_missing_calendar_leaves_other_market_and_crypto(
    tmp_path, monkeypatch, missing, no_proof,
):
    from trend_v3 import held_watch

    day = "2026-12-26"
    calendar = held_watch.builtin_market_calendars

    def with_missing(day, *, markets):
        proofs = calendar(day, markets=markets)
        if missing in proofs:
            if no_proof:
                del proofs[missing]
            else:
                proofs[missing] = {"state": "unknown", "kind": "equity", "source": None}
        return proofs

    monkeypatch.setattr(held_watch, "builtin_market_calendars", with_missing)
    private(tmp_path / "held-watch.json", watch_document([SOL, STOCK, HK_STOCK]))
    other = (HK_TARGET | {"data_date": "2026-12-24"} if missing == "CN"
             else STOCK_TARGET | {"data_date": "2026-12-25"})
    assert held_watch.read_held_watch(tmp_path, day, datetime.fromisoformat(
        f"{day}T08:05:00+08:00",
    )) == {"status": "ready", "targets": [
        SOL_TARGET | {"data_date": "2026-12-25"}, other,
    ]}


@pytest.mark.parametrize("first", ["CN", "HK"])
def test_watch_stops_each_stock_market_after_own_reading(
    host, scheduled_watch, first,  # noqa: F811
):
    watch = host.root / "held-watch.json"
    host.write_private(watch, watch_document([SOL, STOCK, HK_STOCK]))
    assert scheduled_watch() == {
        "status": "ready", "targets": [SOL_TARGET, STOCK_TARGET, HK_TARGET],
    }
    readings = {
        "CN": (stock_held_row(AT), STOCK_TARGET),
        "HK": (hk_held_row(AT), HK_TARGET),
    }
    for market in (first, "HK" if first == "CN" else "CN"):
        reading, target = readings.pop(market)
        host.skill("held", {"observed_at": AT, "observations": [reading]})
        remaining = [SOL_TARGET, *(target for _, target in readings.values())]
        assert scheduled_watch() == {"status": "ready", "targets": remaining}, target
    sol = crypto_held_row("SOL", AT)
    host.skill("held", {"observed_at": AT, "observations": [sol]})
    assert scheduled_watch() == {"status": "skip", "reason": "already_collected"}


@pytest.mark.parametrize("stock_first", [False, True])
def test_stock_and_crypto_watch_each_stop_after_own_reading(
    host,  # noqa: F811
    scheduled_watch, stock_first,
):
    host.write_private(host.root / "held-watch.json", watch_document([SOL, STOCK]))
    result = scheduled_watch()
    assert result["status"] == "ready"
    assert sorted(result["targets"], key=lambda row: row["search"]) == [
        STOCK_TARGET, SOL_TARGET,
    ]
    stock = (stock_held_row(AT), STOCK_TARGET)
    crypto = (crypto_held_row("SOL", AT), SOL_TARGET)
    first, second = (stock, crypto) if stock_first else (crypto, stock)
    host.skill("held", {"observed_at": AT, "observations": [first[0]]})
    assert scheduled_watch() == {"status": "ready", "targets": [second[1]]}
    host.skill("held", {"observed_at": AT, "observations": [second[0]]})
    assert scheduled_watch() == {"status": "skip", "reason": "already_collected"}
