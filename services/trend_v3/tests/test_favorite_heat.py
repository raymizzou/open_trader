"""Behavior of the favorites step between reader adjudication and publication."""

from datetime import date

from trend_v3 import favorite_heat

DAY = date(2026, 11, 30)
EDITION = "v08"


def instrument(code, *, market="CN", identity=None, state="qualified"):
    return dict(
        code=code,
        market=market,
        instrument_type="stock",
        identity=identity,
        state=state,
        report_date=DAY.isoformat(),
    )


def positions(*rows):
    return {
        "schema": "trend-v3-paper-holdings.v1",
        "date": DAY.isoformat(),
        "report_version": EDITION,
        "positions": list(rows),
    }


def position(code, quantity="1", market="CN"):
    return dict(code=code, market=market, product="stock", quantity=quantity)


def test_openable_and_held_union():
    rows = [
        instrument("300628.SZ", identity="307745"),
        instrument("000001.SZ", identity="1001"),
        instrument("000001.SZ", identity="1001"),  # Another class.
        instrument("00001.HK", market="HK", identity="2001"),
        instrument("300999.SZ", state="rejected"),
    ]
    assert (
        favorite_heat.target_inventory(
            [
                instrument("300628.SZ", identity="307745"),
                instrument("300628.SZ", identity="different"),
            ],
            [],
            DAY,
            EDITION,
        )[("CN", "stock", "300628.SZ")]
        == favorite_heat.UNKNOWN_IDENTITY
    )
    holdings = positions(
        position("SZ.300628"),
        position("CN.300333.SZ", "-2"),
        position("CN.300999.SZ", "0"),
        {"code": "300111.SZ", "market": "CN", "product": "stock", "remaining": 5},
    )
    foreign = positions(position("300777.SZ")) | {"report_version": "v07"}
    assert favorite_heat.target_inventory(rows, [holdings, foreign], DAY, EDITION) == {
        ("CN", "stock", "300628.SZ"): "307745",
        ("CN", "stock", "000001.SZ"): "1001",
        ("HK", "stock", "00001"): "2001",
        ("CN", "stock", "300333.SZ"): None,
    }


def membership(code, state, at, *, identity="307745"):
    return instrument(code, identity=identity) | {
        "membership": state,
        "tab": "全部",
        "group": "A股",
        "observed_at": f"2026-11-30T15:{at:02d}:00+08:00",
        "surface": "favorites-all" if state == "present" else "detail-star",
    }


def test_uncertain_add_is_read_back_before_retry():
    target = ("CN", "stock", "300628.SZ")
    collection = favorite_heat.Favorites({target: "307745"})
    assert collection.next_action(target, live=True)[0] == "read-membership"
    absent = membership("300628.SZ", "absent", 1)
    assert collection.next_action(target, absent, live=True)[0] == "add-once"
    # Persist the intent before the UI click. The click lands but the agent
    # never sees its response and starts over with the retained intent.
    collection = favorite_heat.Favorites({target: "307745"}, collection.state)
    assert collection.next_action(target, absent, live=True)[0] == "read-membership"
    assert collection.next_action(target, live=True)[0] == "read-membership"
    assert (
        collection.next_action(
            target, membership("300628.SZ", "present", 2), live=True
        )[0]
        == "confirmed"
    )
    assert collection.next_action(target, live=True)[0] == "confirmed"

    other = favorite_heat.Favorites({target: "307745"})
    wrong = membership("300628.SZ", "absent", 1, identity="different")
    assert other.next_action(target, wrong, live=True)[0] == "pending"
    assert (
        other.next_action(target, membership("300628.SZ", "unknown", 2), live=True)[0]
        == "pending"
    )


def test_heat_is_read_after_membership_settles():
    existing = ("CN", "stock", "300628.SZ")
    add_a = ("CN", "stock", "000001.SZ")
    add_b = ("CN", "stock", "300333.SZ")
    collection = favorite_heat.Favorites({existing: "307745", add_a: "A", add_b: "B"})
    collection.next_action(existing, membership("300628.SZ", "present", 1), live=True)
    collection.next_action(
        add_a, membership("000001.SZ", "absent", 2, identity="A"), live=True
    )
    collection.next_action(
        add_b, membership("300333.SZ", "absent", 3, identity="B"), live=True
    )
    assert not collection.seal("2026-11-30T15:04:00+08:00")
    collection.next_action(
        add_a, membership("000001.SZ", "present", 5, identity="A"), live=True
    )
    collection.next_action(
        add_b, membership("300333.SZ", "present", 6, identity="B"), live=True
    )
    assert collection.seal("2026-11-30T15:07:00+08:00")

    assert not collection.snapshot_is_fresh("2026-11-30T15:01:00+08:00")
    assert not collection.snapshot_is_fresh("2026-11-30T15:05:00+08:00")
    assert collection.snapshot_is_fresh("2026-11-30T15:08:00+08:00")
    assert (
        collection.next_action(
            add_b, membership("300333.SZ", "absent", 9, identity="B"), live=True
        )[0]
        == "pending"
    )


def test_row_heat_is_independently_scoped():
    import hashlib

    key = ("CN", "stock", "300628.SZ")
    held = ("CN", "stock", "300333.SZ")
    group_frame = b"retained official group frame"
    detail_frame = b"retained official detail frame"
    frames = {"row.jpg": group_frame, "detail.jpg": detail_frame}
    cutoff = "2026-11-30T15:15:00+08:00"
    scope = {"date": DAY.isoformat(), "edition": EDITION, "cutoff": cutoff}
    base = (
        instrument("300628.SZ", identity="307745")
        | scope
        | {
            "surface": "favorites-all",
            "tab": "全部",
            "group": "A股",
            "data_date": "2026-11-27",
            "snapshot_at": "2026-11-30T15:08:00+08:00",
            "observed_at": "2026-11-30T15:09:00+08:00",
            "source": {
                "path": "row.jpg",
                "sha256": hashlib.sha256(group_frame).hexdigest(),
            },
        }
    )
    asset = base | {
        "metric": "instrument_heat",
        "field": "category-strength",
        "value": 99,
    }
    relative = base | {"metric": "relative_heat", "field": "page-strength", "value": 84}
    targets = {key: "307745", held: None}
    collection = favorite_heat.Favorites(targets)
    assert collection.seal("2026-11-30T15:07:00+08:00", allow_pending=True)

    def read(*records):
        evidence = scope | {
            "snapshot_at": "2026-11-30T15:08:00+08:00",
            "records": list(records),
        }
        return favorite_heat.read_heat(
            collection, evidence, scope, frames.get, target_days={key: "2026-11-27"}
        )

    assert read(relative, asset) == {key: (84, 99), held: (None, None)}
    assert read(relative | {"value": 0})[key] == (0, None)
    assert read(asset)[key] == (None, 99)
    for wrong in (
        {"group": "港股"},
        {"tab": "近期收藏"},
        {"market": "HK"},
        {"edition": "v07"},
        {"date": "2026-11-29"},
        {"data_date": DAY.isoformat()},
        {"cutoff": "2026-11-30T15:10:00+08:00"},
        {"observed_at": "2026-11-30T15:16:00+08:00"},
        {"observed_at": "2026-11-30T15:05:00+08:00"},
        {"snapshot_at": "2026-11-30T15:03:00+08:00"},
        {"field": "global-strength"},
        {"source": {"path": "missing.jpg", "sha256": "0" * 64}},
    ):
        assert read(relative | wrong, asset)[key] == (None, 99)
    assert read(
        relative,
        asset
        | {
            "tab": None,
            "surface": "detail",
            "field": "detail-trend-relative-strength",
            "source": {
                "path": "detail.jpg",
                "sha256": hashlib.sha256(detail_frame).hexdigest(),
            },
        },
    )[key] == (84, 99)


def test_offline_replay_has_no_favorite_writes():
    target = ("CN", "stock", "300628.SZ")
    collection = favorite_heat.Favorites({target: "307745"})
    evidence = membership("300628.SZ", "absent", 1)
    assert collection.next_action(target, evidence, live=False)[0] == "pending"
    assert collection.state == {"membership": {}}
    assert collection.next_action(target, evidence, live=True)[0] == "add-once"
    restarted = favorite_heat.Favorites({target: "307745"}, collection.state)
    assert restarted.next_action(target, evidence, live=False)[0] == "pending"
    assert restarted.next_action(target, evidence, live=True)[0] == "read-membership"
    assert (
        restarted.next_action(target, membership("300628.SZ", "absent", 2), live=True)[
            0
        ]
        == "pending"
    )


def test_heat_uses_each_targets_verified_market_date():
    from hashlib import sha256

    cn = ("CN", "stock", "300628.SZ")
    us = ("US", "stock", "AAPL")
    unknown = ("HK", "stock", "00700")
    targets = {cn: "307745", us: "100", unknown: None}
    run = favorite_heat.Favorites(targets)
    assert run.seal("2026-11-27T15:06:00+08:00", allow_pending=True)
    scope = {
        "date": "2026-11-27",
        "edition": EDITION,
        "cutoff": "2026-11-27T15:15:00+08:00",
    }
    snapshot_at = "2026-11-27T15:08:00+08:00"
    frame = b"separately retained fixture frame"
    base = scope | {
        "snapshot_at": snapshot_at,
        "observed_at": "2026-11-27T15:09:00+08:00",
        "surface": "favorites-all",
        "tab": "全部",
        "metric": "relative_heat",
        "field": "page-strength",
        "source": {"path": "row.jpg", "sha256": sha256(frame).hexdigest()},
    }
    cn_record = (
        base
        | instrument("300628.SZ", identity="307745")
        | {
            "group": "A股",
            "data_date": "2026-11-26",
            "value": 84,
        }
    )
    us_record = (
        base
        | instrument("US.AAPL", market="美国股票", identity="100")
        | {
            "group": "美股",
            "data_date": "2026-11-25",
            "value": 0,
        }
    )
    holding = (
        base
        | instrument("0700.HK", market="港股")
        | {
            "group": "港股",
            "data_date": "2026-11-26",
            "value": 41,
        }
    )
    detail = cn_record | {
        "surface": "detail",
        "tab": None,
        "metric": "instrument_heat",
        "field": "detail-trend-relative-strength",
        "value": 99,
    }
    target_days = {cn: "2026-11-26", us: "2026-11-25", unknown: None}

    def read(*records):
        return favorite_heat.read_heat(
            run,
            scope | {"snapshot_at": snapshot_at, "records": list(records)},
            scope,
            {"row.jpg": frame}.get,
            target_days=target_days,
        )

    assert read(cn_record, us_record, detail, holding) == {
        cn: (84, 99),
        us: (0, None),
        unknown: (None, None),
    }
    for invalid in ("2026-11-27", "2026-11-25", None):
        assert read(cn_record | {"data_date": invalid}, detail)[cn] == (None, 99)
    assert read(cn_record, detail | {"identity": "wrong"})[cn] == (84, None)
