import json
from datetime import datetime, timedelta

import pytest
from test_daily_class_json import crypto_held_row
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


@pytest.mark.parametrize(("raw", "reason"), [
    (None, "missing"), (watch_document([]), "empty"), ({"bad": "format"}, "corrupt"),
    ([SOL], "corrupt"),
    (watch_document([SOL]) | {"schema_version": 2}, "corrupt"),
    (watch_document([SOL]) | {"schema_version": True}, "corrupt"),
    (watch_document([SOL], f"{DAY}T08:05:00"), "corrupt"),
    (watch_document([{"market": "CN", "product_type": "stock", "code": "SZ.300999",
                      "name": "SZ.300999"}]), "unsupported_market"),
])
def test_watch_skips_absent_empty_corrupt_or_stock_lists(
    host,  # noqa: F811
    scheduled_watch, raw, reason,
):
    watch = host.root / "held-watch.json"
    if raw is not None:
        host.write_private(watch, raw)
    assert scheduled_watch() == {"status": "skip", "reason": reason}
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
