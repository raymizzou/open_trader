"""Manual simulation contracts through the operator CLI and formal report paths."""

import hashlib
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

SERVICE = Path(__file__).resolve().parents[1]


def operator(
    home, trade, *, message=None, source_role="user", session=None, images=None,
    metadata=None,
):
    session = session or str(uuid4())
    base = home / ".codex/sessions/2026/11/03"
    base.mkdir(parents=True, exist_ok=True)
    log = base / f"rollout-{session}.jsonl"
    content = message or "请手工记一笔已成交的示例模拟期货"
    log.write_text(
        json.dumps(
            {
                "type": "session_meta",
                "payload": {"id": session, "cwd": str(SERVICE)},
            }
        )
        + "\n"
        + json.dumps(
            {
                "type": "response_item",
                "timestamp": "2026-11-03T00:02:00Z",
                "payload": {
                    "type": "message",
                    "role": source_role,
                    "content": [
                        {
                            "type": "input_text"
                            if source_role == "user"
                            else "output_text",
                            "text": content,
                        },
                        *(images or ()),
                    ],
                } | (
                    {"internal_chat_message_metadata_passthrough": metadata}
                    if metadata is not None else {}
                ),
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return {
        **trade,
        "source": {
            "session": session,
            "cwd": str(SERVICE),
            "at": "2026-11-03T00:02:00Z",
            "text_sha256": hashlib.sha256(content.encode()).hexdigest(),
        },
    }


def cli(home, *args, body=None, now=None, raw=None):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    module = ["-m", "trend_v3.manual_trade"]
    if now is not None:
        module = [
            "-c",
            "from datetime import datetime; import sys; "
            "from trend_v3.manual_trade import main; "
            "raise SystemExit(main(sys.argv[2:], clock=lambda: "
            "datetime.fromisoformat(sys.argv[1])))",
            now,
        ]
    return subprocess.run(
        [sys.executable, *module, *args],
        input=json.dumps(body, ensure_ascii=False) if body is not None else raw,
        env={**os.environ, "HOME": str(home), "PYTHONPATH": str(SERVICE / "src")},
        capture_output=True,
        text=True,
        cwd=home,
        timeout=10,
    )


def answer(result):
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def record(home, trade, *, now=None, **origin):
    return answer(cli(home, "record", body=operator(home, trade, **origin), now=now))


def trade(**updates):
    return {
        "environment": "SIMULATE",
        "market": "CN",
        "contract": "EX2703",
        "direction": "long",
        "unit": "手",
        "action": "open",
        "trade_day": "2026-11-03",
        "quantity": 1,
        **updates,
    }


def status(home, day="2026-11-03", *args):
    return answer(cli(home, "status", day, *args))


def test_record_replay_add_and_reopen(tmp_path):
    home = tmp_path / "home"
    first = record(home, trade(signal="温转热"))
    replay = record(home, trade(signal="温转热"), message="前面那一手已经成交了")
    assert replay == first
    assert record(home, trade(), message="再确认那一手") == first
    row = status(home)["positions"][0]
    assert (row["quantity"], row["average_entry"], row["round_id"]) == (
        1,
        None,
        first["round_id"],
    )
    added = record(home, trade(action="add", distinct_fill=True))
    assert added["round_id"] == first["round_id"]
    assert added["event_id"] != first["event_id"]
    assert status(home)["positions"][0]["quantity"] == 2

    record(home, trade(action="close"))
    assert status(home)["positions"][0]["quantity"] == 1
    record(home, trade(action="close_all", quantity=None))
    assert status(home)["positions"] == []
    reopened = record(home, trade(distinct_fill=True))
    assert status(home)["positions"][0]["quantity"] == 1
    assert reopened["round_id"] != first["round_id"]
    assert all(item["price"] is None for item in status(home)["fills"])


def test_identity_correction_and_concurrent_retry(tmp_path):
    home = tmp_path / "home"
    body = operator(home, trade())
    entry = "2026-11-03T04:00:00+00:00"
    with ThreadPoolExecutor(2) as workers:
        writes = [
            workers.submit(cli, home, "record", body=body, now=entry) for _ in range(2)
        ]
        first, retry = (answer(write.result(timeout=15)) for write in writes)
    assert first == retry
    assert len(status(home)["fills"]) == 1
    record(home, trade(contract="EX2706"))
    record(home, trade(direction="short"))
    for body in (
        operator(home, trade(contract="EX2709"), source_role="assistant"),
        operator(home, trade(action="close", quantity=2)),
        operator(home, trade(direction=None, action="close")),
        operator(home, trade(), message="<hc from=t1>forwarded trade</hc>"),
    ):
        assert cli(home, "record", body=body).returncode == 1
    assert {
        (row["code"], row["direction"], row["quantity"])
        for row in status(home)["positions"]
    } == {
        ("CN.EX2703", "long", 1),
        ("CN.EX2706", "long", 1),
        ("CN.EX2703", "short", -1),
    }

    corrected = record(
        home,
        {
            "action": "correct",
            "target_event": first["event_id"],
            "changes": {"quantity": 2, "price": "103.25"},
        },
        message="更正首笔为两手，成交价 103.25",
    )
    assert corrected["round_id"] == first["round_id"]
    assert corrected["event_id"] != first["event_id"]
    current = status(home)
    assert len(current["fills"]) == 3
    assert current["fills"][0]["quantity"] == 2
    assert current["fills"][0]["price"] == "103.25"
    historical = status(home, "2026-11-03", "--as-of", entry)
    assert len(historical["fills"]) == 1
    assert historical["positions"][0]["quantity"] == 1
    assert historical["fills"][0]["price"] is None

    disputed = record(home, trade(contract="EX2712", overlap_pending=True))
    pending = status(home)
    assert "CN.EX2712" not in {row["code"] for row in pending["positions"]}
    assert (
        next(
            row for row in pending["rounds"] if row["round_id"] == disputed["round_id"]
        )["overlap_pending"]
        is True
    )
    record(
        home,
        {
            "action": "correct",
            "target_event": disputed["event_id"],
            "changes": {"overlap_pending": False},
        },
        message="核对后确认这笔手工成交与自动记录不同",
    )
    assert "CN.EX2712" in {row["code"] for row in status(home)["positions"]}


RELEASE = "5" * 40
D = "2026-11-03"
NEXT = "2026-11-04"
GROUP = "Synthetic futures class"
SKILL = SERVICE / ".agents/skills/trend-v3-daily-report"


def rooted(home):
    return home / ".local/share/trend-animals"


def private_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    path.chmod(0o600)
    return path


def frozen_input(
    home,
    report_day,
    *,
    revision="v01",
    cutoff=None,
    release=RELEASE,
    rule="v1",
    complete=True,
):
    from trend_v3.paper_report import prepare_report_evidence

    cutoff = cutoff or datetime.fromisoformat(f"{report_day}T09:00:00+08:00")
    root = rooted(home)
    if rule is not None:
        pin = home / ".config/trend-animals/skill-releases" / release
        pin.mkdir(mode=0o700, parents=True, exist_ok=True)
        discipline = pin / "纪律.md"
        if not discipline.exists():
            discipline.write_text(f"# 趋势交易纪律 {rule} 合成\n", encoding="utf-8")
    edition = root / "reports/_evidence" / report_day / revision
    edition.mkdir(mode=0o700, parents=True)
    board_day = (cutoff.date() - timedelta(days=1)).isoformat()
    projection = {
        "date": report_day,
        "cutoff": cutoff.isoformat(),
        "board_date": board_day,
        "board_version": "synthetic-board",
        "long": [],
        "short": [],
        "collection": {
            "parent_board": {
                "state": "verified",
                "complete": complete,
                "source": "synthetic board",
                "data_date": board_day,
                "version": "synthetic-board",
                "row_count": 2,
                "observed_at": cutoff.isoformat(),
                "groups": [
                    {"name": GROUP, "strength": 55},
                    {"name": "Unrelated", "strength": 32},
                ],
            }
        },
    }
    path = private_json(edition / "reader-projection.json", projection)
    private_json(
        edition / "selection-draft.json",
        {
            "report_date": report_day,
            "revision": revision,
            "cutoff": cutoff.isoformat(),
            "source": {"commit": release},
        },
    )
    fees = private_json(edition / "fees.json", {})
    with patch.dict(os.environ, {"HOME": str(home)}):
        binding = prepare_report_evidence(root, report_day, revision, release)
    info = binding | {
        "report_date": report_day,
        "revision": revision,
        "cutoff": cutoff.isoformat(),
        "source": {"commit": release},
        "status": "reader_verified",
        "fees_sha256": hashlib.sha256(fees.read_bytes()).hexdigest(),
        "checks": dict.fromkeys(
            ("template", "privacy", "allowlist", "evidence_consistency"),
            True,
        ),
    }
    return path, info, cutoff


def render_daily(home, path, output, revision="v01", *, verified=False, cwd=None):
    result = subprocess.run(
        [
            sys.executable,
            str(SKILL / "render_report.py"),
            str(path),
            str(output),
            "--report-revision",
            revision,
            *(["--verified-reader"] if verified else []),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        cwd=cwd or home,
        env={**os.environ, "HOME": str(home), "PYTHONPATH": str(SERVICE / "src")},
    )
    assert result.returncode == 0, result.stderr
    return output.read_text(encoding="utf-8")


def edition(
    home, report_day, *, revision="v01", cutoff=None, release=RELEASE, rule="v1",
    complete=True,
):
    from trend_v3.paper_report import atomic_private

    path, info, cutoff = frozen_input(
        home,
        report_day,
        revision=revision,
        cutoff=cutoff,
        release=release,
        rule=rule,
        complete=complete,
    )
    candidate = path.parent / "reader-original.html"
    html = render_daily(home, path, candidate, revision)
    reader = rooted(home) / "reports" / f"{report_day}.html"
    atomic_private(reader, candidate.read_bytes())
    info["report_sha256"] = hashlib.sha256(candidate.read_bytes()).hexdigest()
    private_json(path.parent / "report-verification.json", info)
    private_json(
        path.parent.parent / "latest-revision.json",
        {
            "report_date": report_day,
            "revision": revision,
        },
    )
    return path, reader, info, cutoff, html


def test_today_and_next_day_without_automatic_plan(tmp_path):
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly

    home = tmp_path / "home"
    record(home, trade(), now="2026-11-03T08:55:00+08:00")
    for report_day in (D, NEXT):
        path, _, _, cutoff, html = edition(home, report_day)
        assert html.startswith("<!doctype html>")
        assert "EX2703" in html and "1 手</td><td>—</td><td" in html
        assert status(home, report_day)["positions"][0]["quantity"] == 1
        assert len(status(home, report_day)["positions"]) == 1
        root = rooted(home)
        assert not (root / "reports/_evidence/.paper-entry/state.sqlite3").exists()
        source = frozen_report(root, report_day, "v01", RELEASE)
        assert report_kelly(root, path.parent, source, cutoff)["complete_samples"] in (
            0,
            None,
        )


def test_late_entry_preserves_historical_reader(tmp_path):
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    path, _, _, _, original = edition(home, D)
    before = render_daily(home, path, home / "before.html", verified=True)
    record(home, trade(), now="2026-11-05T08:37:00+08:00")
    after = render_daily(home, path, home / "after.html", verified=True)
    assert before == after and "EX2703" not in after
    assert (path.parent / "reader-original.html").read_bytes() == original.encode()
    for current_day in ("2026-11-05", "2026-11-06"):
        _, _, _, _, html = edition(home, current_day)
        assert "EX2703" in html and "交易日 2026-11-03" in html
    _, _, _, _, revised = edition(
        home,
        D,
        revision="v02",
        cutoff=datetime.fromisoformat("2026-11-05T09:00:00+08:00"),
    )
    assert "EX2703" in revised and "交易日 2026-11-03" in revised
    assert "补录 2026-11-05T08:37:00+08:00" in revised
    assert (path.parent / "reader-original.html").read_bytes() == original.encode()
    archived = render_daily(home, path, home / "archived.html", verified=True)
    assert archived == before


def paper_statistics(home, path, at):
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly

    report_day, revision = path.parent.parent.name, path.parent.name
    root = rooted(home)
    release = json.loads((path.parent / "report-verification.json").read_text())
    source = frozen_report(root, report_day, revision, release["source"]["commit"])
    return report_kelly(root, path.parent, source, datetime.fromisoformat(at))


def automatic_sample(home, path):
    from trend_v3.kelly_ledger import Fill, KellyLedger, RoundIdentity
    from trend_v3.kelly_paper_source import frozen_report

    root = rooted(home)
    folder = root / "kelly-paper"
    folder.mkdir(mode=0o700)
    ledger = KellyLedger.create(folder / "paper-kelly.sqlite")
    source = frozen_report(root, D, "v01", RELEASE)
    identity = RoundIdentity(
        "fixture-paper-account",
        "SIMULATE",
        "CN.SYNTHETIC",
        "long",
        "Unrelated",
        source.ref,
        "CNY",
    )
    rid = ledger.record_fill(
        identity,
        Fill(
            "synthetic-buy",
            D + "T08:35:00+08:00",
            "buy",
            "1",
            "100",
            "entry",
        ),
    )
    ledger.record_fill(
        identity,
        Fill(
            "synthetic-sell",
            D + "T08:36:00+08:00",
            "sell",
            "1",
            "110",
            "exit",
        ),
    )
    ledger.settle(
        rid,
        event_key="synthetic-settle",
        occurred_at=D + "T08:37:00+08:00",
        receipt_ref="settled",
    )
    return paper_statistics(home, path, D + "T09:00:00+08:00")["metrics"]["Unrelated"]


def test_flat_outcome_counts_once_and_enriches_same_round(tmp_path):
    home = tmp_path / "home"
    open_fill = record(
        home,
        trade(
            quantity=2,
            group=GROUP,
            discipline="v1",
            signal="温转热",
        ),
        now=D + "T08:40:00+08:00",
    )
    path, _, _, _, _ = edition(home, D)
    automatic = automatic_sample(home, path)
    attrs = {"round_id": open_fill["round_id"]}
    record(home, trade(action="close", **attrs), now=D + "T09:01:00+08:00")
    assert paper_statistics(home, path, D + "T09:01:30+08:00")["metrics"][GROUP][0] == 0
    record(
        home,
        trade(action="close_all", quantity=None, **attrs),
        now=D + "T09:02:00+08:00",
    )
    waiting = paper_statistics(home, path, D + "T09:03:00+08:00")
    assert waiting["metrics"][GROUP][0] == 0
    assert status(home)["positions"] == []
    result = {"action": "result", "outcome": "win", **attrs}
    saved = record(home, result, now=D + "T09:04:00+08:00", message="这轮手工交易赢了")
    assert (
        record(
            home,
            result,
            now=D + "T09:05:00+08:00",
            message="再确认，前一轮是赢",
        )
        == saved
    )
    only_outcome = paper_statistics(home, path, D + "T09:05:00+08:00")
    assert only_outcome["metrics"][GROUP] == (1, 0, "100.00%", "—", "—", "—")
    enriched = record(
        home,
        {
            "action": "result",
            "net_pnl": "10",
            "return_base": "100",
            **attrs,
        },
        now=D + "T09:06:00+08:00",
        message="这轮净利润 10，收益基数 100",
    )
    assert enriched["round_id"] == saved["round_id"]
    record(
        home,
        {
            "action": "correct",
            "target_event": open_fill["event_id"],
            "changes": {"price": "100"},
        },
        now=D + "T09:07:00+08:00",
    )
    current = paper_statistics(home, path, D + "T09:08:00+08:00")
    assert current["complete_samples"] == 2
    assert current["metrics"][GROUP] == (1, 1, "100.00%", "10.00%", "—", "—")
    assert (
        current["metrics"]["Unrelated"]
        == automatic
        == (1, 1, "100.00%", "10.00%", "—", "—")
    )
    assert status(home)["rounds"][0]["signal"] == "温转热"
    assert status(home)["rounds"][0]["source"] == "manual"
    assert status(home)["fills"][0]["price"] == "100"
    next_path, _, _, _, _ = edition(home, NEXT)
    next_at = NEXT + "T09:00:00+08:00"
    following = paper_statistics(home, next_path, next_at)
    assert following["metrics"][GROUP] == (1, 1, "100.00%", "10.00%", "—", "—")
    assert following["manual_samples"] == 1
    at = D + "T09:09:00+08:00"
    pinned_refresh(home, home, D, at)
    html = render_daily(home, path, home / "delivered-result.html", verified=True)
    assert "平多 · 已成交 1 手 · 赢" in html
    assert "100.00%" in html


def test_outcome_and_return_sample_sets(tmp_path):
    home = tmp_path / "home"
    path, _, _, _, _ = edition(home, D)
    for index, (outcome, value) in enumerate(
        (("win", None), ("win", "0.10"), ("loss", "-0.05"), ("flat", None)),
        1,
    ):
        contract = f"T{index}2703"
        opened = record(
            home,
            trade(
                contract=contract,
                group=GROUP,
                discipline="v1",
            ),
            now=f"{D}T09:{index}0:00+08:00",
        )
        record(
            home,
            trade(
                contract=contract,
                action="close_all",
                quantity=None,
            ),
            now=f"{D}T09:{index}1:00+08:00",
        )
        facts = {"return_rate": value} if value is not None else {}
        record(
            home,
            {
                "action": "result",
                "round_id": opened["round_id"],
                "outcome": outcome,
                **facts,
            },
            now=f"{D}T09:{index}2:00+08:00",
        )
        if index == 2:
            incomplete = paper_statistics(home, path, f"{D}T09:22:00+08:00")
            assert incomplete["metrics"][GROUP] == (2, 1, "100.00%", "10.00%", "—", "—")
    stats = paper_statistics(home, path, D + "T09:45:00+08:00")
    assert stats["complete_samples"] == 4
    assert stats["metrics"][GROUP] == (4, 2, "50.00%", "2.50%", "2", "0.25")
    assert len(set(stats["aggregate_samples"][GROUP])) == 4
    assert all(row.get("net_pnl") is None for row in status(home)["rounds"])


def test_manual_delivery_confirms_after_cloud_verification_without_daily_handoff(
    tmp_path, monkeypatch, capsys,
):
    from test_paper_entry import synthetic_delivery_host

    home = tmp_path / "home"
    read_at = datetime.fromisoformat(D + "T09:30:00+08:00")
    event = record(home, trade(), now=D + "T08:40:00+08:00")
    cloud = home / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
    cloud.mkdir(parents=True)
    edition(home, D)
    config = home / ".config/trend-animals"
    state = config / "daily-state"
    state.mkdir(mode=0o700, parents=True)
    private_json(state / f"{D}.launch.json", {"launch": "2" * 32})
    with synthetic_delivery_host(monkeypatch) as host:
        sync = sys.modules["daily_sync"]
        for module in (host, sync, sys.modules["daily_paper"]):
            monkeypatch.setattr(module, "PIN", RELEASE)
        monkeypatch.setattr(host, "__file__", str(config / "daily_host.py"))
        class Clock(datetime):
            @classmethod
            def now(cls, _):
                return read_at

        monkeypatch.setattr(host, "datetime", Clock)
        monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
        monkeypatch.setattr(sys, "argv", ["daily_host.py", "--manual-delivery"])
        uploaded = False

        def metadata(_):
            return dict(safe=True, icloud=True, shared=True, owner="fixture",
                        role="participant", permission="read-write",
                        uploaded=uploaded, uploading=False, upload_error=False)

        monkeypatch.setattr(host, "metadata", metadata)
        monkeypatch.setattr(sync, "metadata", metadata)
        assert host.main() == 2
        assert status(home)["delivery"][event["event_id"]]["state"] == "pending"
        uploaded = True
        assert host.main() == 0
        capsys.readouterr()
        assert "EX2703" in (cloud / f"{D}.html").read_text()
        assert status(home)["delivery"][event["event_id"]]["state"] == "verified"
        assert not list(state.glob(f"{D}.local-authority.json"))
        assert not list(state.glob(f"{D}.paper-handoff*.json"))


def test_receipt_retry_before_and_after_first_publication(tmp_path, monkeypatch):
    from test_paper_entry import synthetic_delivery_host

    from trend_v3 import paper_authority

    home = tmp_path / "home"
    read_at = datetime.fromisoformat(D + "T09:30:00+08:00")
    launch = "2" * 32
    first = record(home, trade(), now=D + "T08:40:00+08:00")
    cloud = home / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
    cloud.mkdir(parents=True)
    with synthetic_delivery_host(monkeypatch) as host:
        sync = sys.modules["daily_sync"]
        paper = sys.modules["daily_paper"]
        for module in (host, sync, paper):
            monkeypatch.setattr(module, "PIN", RELEASE)
        uploaded = True
        revision_on_readback = False

        def metadata(path):
            nonlocal revision_on_readback
            if str(path).endswith(".html") and revision_on_readback:
                revision_on_readback = False
                edition(home, D, revision="v02", cutoff=read_at + timedelta(minutes=1))
            return dict(
                safe=True,
                icloud=True,
                shared=True,
                owner="fixture",
                role="participant",
                permission="read-write",
                uploaded=uploaded,
                uploading=False,
                upload_error=False,
            )

        monkeypatch.setattr(host, "metadata", metadata)
        monkeypatch.setattr(sync, "metadata", metadata)

        assert (
            host.sync_manual_delivery(home, read_at)["status"]
            == "awaiting first report"
        )
        assert status(home)["delivery"][first["event_id"]]["state"] == "pending"
        edition(home, D)
        state = home / ".config/trend-animals/daily-state"
        state.mkdir(mode=0o700, parents=True)
        private_json(state / f"{D}.launch.json", {"launch": launch})
        receipt = host.host_sync_once(home, D, launch, read_at.timestamp())
        original = Path(receipt["path"])
        assert receipt["uploaded"] and original.name == f"{D}.html"
        assert (
            "<!doctype html>" in original.read_text()
            and "EX2703" in original.read_text()
        )
        assert status(home)["delivery"][first["event_id"]]["state"] == "verified"
        monkeypatch.setattr(
            paper_authority,
            "scheduled_launch",
            lambda *_: {"day": D, "launch": launch},
        )

        second = record(home, trade(contract="EX2706"), now=D + "T09:10:00+08:00")
        uploaded = False
        failed = host.sync_manual_delivery(home, read_at)
        assert not failed["uploaded"]
        assert status(home)["delivery"][second["event_id"]]["state"] == "pending"
        uploaded = True
        recovered = host.sync_manual_delivery(home, read_at)
        assert recovered["path"] == str(original)
        assert original.read_text().count("CN.EX2706 · 做多 · 已成交 1 手") == 1
        assert status(home)["delivery"][second["event_id"]]["state"] == "verified"

        third = record(home, trade(contract="EX2709"), now=D + "T09:15:00+08:00")
        revision_on_readback = True
        import pytest

        with pytest.raises(ValueError, match="changed"):
            host.sync_manual_delivery(home, read_at)
        old = original.read_bytes()
        assert status(home)["delivery"][third["event_id"]]["state"] == "pending"
        final = host.sync_manual_delivery(home, read_at + timedelta(minutes=2))
        assert Path(final["path"]).name == f"{D}-v2.html"
        assert (
            Path(final["path"]).read_text().count("CN.EX2709 · 做多 · 已成交 1 手") == 1
        )
        assert original.read_bytes() == old
        assert status(home)["delivery"][third["event_id"]]["revision"] == "v02"
        assert not (
            rooted(home) / "reports/_evidence/.paper-entry/state.sqlite3"
        ).exists()


def test_import_existing_manual_record_once(tmp_path):
    home = tmp_path / "home"
    fixture = SERVICE / "tests/fixtures/manual-trade-legacy.json"
    legacy = tmp_path / "owner-copy.json"
    legacy.write_bytes(fixture.read_bytes())
    legacy.chmod(0o600)
    other_name = tmp_path / "same-legacy.json"
    other_name.write_bytes(legacy.read_bytes())
    other_name.chmod(0o600)
    refs = [
        operator(home, {}, message="请导入已核对的旧模拟成交一次")["source"]
        for _ in range(2)
    ]
    receipts = [
        answer(
            cli(
                home,
                "import-legacy",
                str(file),
                body={"source": origin},
                now="2026-11-05T08:10:00+08:00",
            )
        )
        for file, origin in zip((legacy, other_name), refs, strict=True)
    ]
    assert receipts[0] == receipts[1]
    report_day = "2026-11-05"
    journal = status(home, report_day)
    assert len(journal["fills"]) == 1
    assert journal["positions"][0]["quantity"] == 1
    fill = journal["fills"][0]
    assert (fill["trade_day"], fill["recorded_at"], fill["price"]) == (
        D,
        "2026-11-05T00:10:00+00:00",
        None,
    )
    assert fill["origin"]["source"] == "synthetic-paper-notebook"
    assert fill["origin"]["record"] == "example-first-fill"
    assert fill["origin"]["sha256"] == hashlib.sha256(legacy.read_bytes()).hexdigest()
    path, _, _, _, _ = edition(home, report_day)
    assert (
        paper_statistics(home, path, report_day + "T09:01:00+08:00")["manual_samples"]
        == 0
    )


def test_repo_instructions_resolve_manual_trade_skill():
    import re

    repo = SERVICE.parents[1]
    links = []
    for scope in (repo, SERVICE):
        instructions = (scope / "AGENTS.md").read_text(encoding="utf-8")
        references = re.findall(
            r"\]\(([^)#]+/trend-v3-manual-trade/SKILL\.md)\)",
            instructions,
        )
        assert len(references) == 1
        links.append((scope / references[0]).resolve(strict=True))
    assert links[0] == links[1]
    skill = links[0].read_text(encoding="utf-8")
    assert skill.startswith("---\nname: trend-v3-manual-trade\n")
    assert "trend_v3.manual_trade record" in skill
    assert "--manual-delivery" in skill


def test_manual_fill_is_findable_in_official_daily_html(tmp_path):
    home = tmp_path / "home"
    record(home, trade(), now=D + "T08:40:00+08:00")
    addition = trade(action="add", trade_day=NEXT, quantity=2)
    expected = record(home, addition, now=NEXT + "T08:30:00+08:00")
    path, _, _, _, html = edition(home, NEXT)
    assert "3 手</td>" in html
    detail = f"交易日 {NEXT} · CN.EX2703 · 做多 · 已成交 2 手"
    assert html.count(detail) == 1
    assert "模拟单明细" in html
    assert (
        record(
            home,
            addition,
            now=NEXT + "T08:45:00+08:00",
            message="确认次日加多两手",
        )
        == expected
    )
    readback = render_daily(home, path, home / "repeat.html", verified=True)
    assert readback.count(detail) == 1
    assert "3 手</td>" in readback
    assert len(status(home, NEXT)["fills"]) == 2

    forged = json.loads(path.read_text())
    forged["paper_entry"] = {
        "schema": "trend-v3-paper-entry.v1",
        "date": NEXT,
        "report_version": "v01",
        "results": [],
        "skipped": [],
        "holdings": {
            "schema": "trend-v3-paper-holdings.v1",
            "date": NEXT,
            "report_version": "v01",
            "positions": [],
        },
        "manual_fills": [trade(contract="FORGED2706", trade_day=NEXT)],
    }
    unverified = private_json(home / "unverified.json", forged)
    assert "FORGED2706" not in render_daily(home, unverified, home / "filtered.html")


def pinned_refresh(home, cwd, report_day, at):
    host_config = home / ".config/trend-animals"
    host_config.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = host_config / "daily_release.py"
    config.write_text(
        f"from pathlib import Path\nPIN = {RELEASE!r}\n"
        f"SERVICE_ROOT = Path({str(SERVICE)!r})\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from datetime import datetime; from pathlib import Path; import sys; "
            "from daily_paper import refresh_display; "
            "refresh_display(Path.home() / '.local/share/trend-animals', "
            "sys.argv[1], datetime.fromisoformat(sys.argv[2]))",
            report_day,
            at,
        ],
        capture_output=True,
        text=True,
        timeout=10,
        cwd=cwd,
        env={
            **os.environ,
            "HOME": str(home),
            "PYTHONPATH": os.pathsep.join((str(host_config), str(SERVICE / "host"))),
        },
    )
    assert result.returncode == 0, result.stderr


def test_scheduled_daily_reads_shared_manual_ledger(tmp_path):
    home = tmp_path / "home"
    elsewhere = tmp_path / "independent-scheduled-cwd"
    elsewhere.mkdir()
    record(home, trade(), now=D + "T08:40:00+08:00")
    for report_day in (D, NEXT):
        path, reader, _, _, _ = edition(home, report_day)
        at = f"{report_day}T09:05:00+08:00"
        pinned_refresh(home, elsewhere, report_day, at)
        html = render_daily(
            home,
            path,
            elsewhere / f"{report_day}.html",
            verified=True,
            cwd=elsewhere,
        )
        assert "EX2703" in html and "1 手</td>" in html
        assert html.encode() == reader.read_bytes()
        assert paper_statistics(home, path, at)["manual_samples"] == 0

    journal = rooted(home) / "manual-paper/trades.sqlite3"
    journal.rename(journal.with_suffix(".missing"))
    failed_day = "2026-11-05"
    _, _, _, _, html = edition(home, failed_day)
    assert "EX2703" in html and "1 手</td>" in html
    assert "持仓证据待核" in html
    assert "头寸已归零" not in html
    missing = cli(home, "record", body=operator(home, trade(contract="EX2709")))
    assert missing.returncode == 1 and "previously verified" in missing.stderr
    journal.with_suffix(".missing").rename(journal)
    journal.chmod(0o644)
    unreadable_day = "2026-11-06"
    _, _, _, _, html = edition(home, unreadable_day)
    assert "EX2703" in html and "持仓证据待核" in html


def test_import_direct_original_legacy_shape_with_distinct_clocks(tmp_path):
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    path, _, _, _, _ = edition(home, D)
    original = render_daily(home, path, home / "before.html", verified=True)
    fixture = SERVICE / "tests/fixtures/manual-trade-legacy-original.json"
    old_file = tmp_path / "operator-original.json"
    old_file.write_bytes(fixture.read_bytes())
    old_file.chmod(0o600)
    origin = operator(home, {}, message="请导入 EX2712，市场确认 CN。")["source"]
    stamp = "2026-11-05T11:30:00+08:00"
    assert (
        cli(
            home,
            "import-legacy",
            str(old_file),
            body={"source": origin},
            now=stamp,
        ).returncode
        == 1
    )
    assert (
        cli(
            home,
            "import-legacy",
            str(old_file),
            body={"source": origin, "market": "US"},
            now=stamp,
        ).returncode
        == 1
    )
    authorization = {"source": origin, "market": "CN"}
    first = answer(
        cli(
            home,
            "import-legacy",
            str(old_file),
            body=authorization,
            now=stamp,
        )
    )
    same_bytes = tmp_path / "copied-original.json"
    same_bytes.write_bytes(old_file.read_bytes())
    same_bytes.chmod(0o600)
    retry = answer(
        cli(
            home,
            "import-legacy",
            str(same_bytes),
            body=authorization,
            now="2026-11-06T11:30:00+08:00",
        )
    )
    assert retry == first
    read = status(home, "2026-11-05")
    [fill] = read["fills"]
    assert fill["recorded_at"] == "2026-11-05T03:30:00+00:00"
    assert (fill["trade_day"], fill["price"], fill["signal"]) == (D, None, "温转热")
    assert fill["origin"]["recorded_at"] == "2026-11-04T10:45:00+08:00"
    assert fill["origin"]["instrument"] == "虚构期货示例"
    assert fill["origin"]["sha256"] == hashlib.sha256(fixture.read_bytes()).hexdigest()
    earlier = status(home, "2026-11-05", "--as-of", "2026-11-05T11:29:00+08:00")
    assert earlier["fills"] == []
    report_day = "2026-11-05"
    later = datetime.fromisoformat("2026-11-05T12:00:00+08:00")
    path_new, _, _, _, report = edition(home, report_day, cutoff=later)
    assert report.count(f"交易日 {D} · CN.EX2712 · 做多 · 已成交 1 手") == 1
    assert "补录 2026-11-05T11:30:00+08:00" in report
    assert paper_statistics(home, path_new, later.isoformat())["manual_samples"] == 0
    assert render_daily(home, path, home / "after.html", verified=True) == original

    sell = json.loads(fixture.read_bytes())
    sell |= {"contract": "EX2709", "opening_side": "卖出开空"}
    sell_path = private_json(tmp_path / "short-original.json", sell)
    sell_origin = operator(home, {}, message="确认导入 EX2709，市场 CN。")["source"]
    answer(
        cli(
            home,
            "import-legacy",
            str(sell_path),
            body={"source": sell_origin, "market": "CN"},
            now=stamp,
        )
    )
    assert status(home, report_day)["fills"][1]["direction"] == "short"

    conflicting = private_json(
        tmp_path / "conflicting.json", sell | {"opening_quantity": 2}
    )
    bad = cli(
        home,
        "import-legacy",
        str(conflicting),
        body={"source": sell_origin, "market": "CN"},
        now=stamp,
    )
    assert bad.returncode == 1
    assert len(status(home, report_day)["fills"]) == 2

    explicit = private_json(
        tmp_path / "explicit-market.json",
        {key: value for key, value in sell.items() if value is not None}
        | {"contract": "EX2710", "market": "CN"},
    )
    explicit_origin = operator(
        home,
        {},
        message="确认导入这份原始模拟成交",
    )["source"]
    answer(
        cli(
            home,
            "import-legacy",
            str(explicit),
            body={"source": explicit_origin},
            now=stamp,
        )
    )
    assert status(home, report_day)["fills"][2]["price"] is None


def test_one_operator_message_atomically_closes_and_records_result(tmp_path):
    home = tmp_path / "home"
    for contract in ("EX2703", "EX2712"):
        record(
            home,
            trade(
                contract=contract,
                quantity=2,
                group=GROUP,
                discipline="v1",
            ),
            now=D + "T08:40:00+08:00",
        )
    path, _, _, _, _ = edition(home, D)

    invalid = operator(home, trade(action="close", quantity=1, outcome="win"))
    assert cli(home, "record", body=invalid, now=D + "T09:13:00+08:00").returncode == 1
    mismatched = operator(home, trade(action="close_all", quantity=1, outcome="win"))
    assert (
        cli(
            home,
            "record",
            body=mismatched,
            now=D + "T09:13:10+08:00",
        ).returncode
        == 1
    )
    assert [row["quantity"] for row in status(home)["positions"]] == [2, 2]

    close_and_win = operator(
        home,
        trade(action="close_all", quantity=None, outcome="win"),
        message="示例合约已全平，这一轮赢了",
    )
    first = answer(
        cli(
            home,
            "record",
            body=close_and_win,
            now=D + "T09:14:00+08:00",
        )
    )
    assert (
        answer(
            cli(
                home,
                "record",
                body=close_and_win,
                now=D + "T09:14:02+08:00",
            )
        )
        == first
    )
    record(
        home,
        trade(
            contract="EX2712",
            action="close_all",
            quantity=None,
            net_pnl="-12.50",
        ),
        message="EX2712 已清仓，这轮净亏 12.50。",
        now=D + "T09:15:00+08:00",
    )
    journal = status(home)
    assert journal["positions"] == []
    closed = [fill for fill in journal["fills"] if fill["action"] == "close_all"]
    assert [fill["quantity"] for fill in closed] == [2, 2]
    assert [row["outcome"] for row in journal["rounds"]] == ["win", "loss"]
    assert [row.get("net_pnl") for row in journal["rounds"]] == [None, "-12.50"]
    at = D + "T09:16:00+08:00"
    summary = paper_statistics(home, path, at)
    assert summary["metrics"][GROUP] == (2, 0, "50.00%", "—", "—", "—")
    pinned_refresh(home, home, D, at)
    visible = render_daily(home, path, home / "joint-close.html", verified=True)
    assert visible.count("CN.EX2703 · 平多 · 已成交 2 手 · 赢") == 1
    assert visible.count("CN.EX2712 · 平多 · 已成交 2 手 · 负") == 1


def test_short_fill_keeps_positive_units_and_negative_report_balance(tmp_path):
    home = tmp_path / "home"
    record(home, trade(direction="short"), now=D + "T08:40:00+08:00")
    initial = status(home)
    assert initial["positions"][0]["quantity"] == -1
    assert initial["fills"][0]["quantity"] == 1
    path, _, _, _, initial_reader = edition(home, D)
    assert "−1 手</td>" in initial_reader
    assert "CN.EX2703 · 开空 · 已成交 1 手" in initial_reader

    record(
        home,
        trade(
            direction="short",
            action="close_all",
            quantity=None,
        ),
        now=D + "T09:05:00+08:00",
    )
    flat = status(home)
    assert flat["positions"] == []
    assert flat["rounds"][0]["remaining"] == 0
    assert flat["fills"][1]["quantity"] == 1
    pinned_refresh(home, home, D, D + "T09:06:00+08:00")
    complete = render_daily(home, path, home / "closed-short.html", verified=True)
    assert "−1 手</td>" not in complete
    assert "CN.EX2703 · 平空 · 已成交 1 手" in complete


def test_manual_statistics_follow_frozen_discipline_and_exclude_overlap(tmp_path):
    from trend_v3.kelly_ledger import Fill, KellyLedger, RoundIdentity
    from trend_v3.kelly_paper_source import frozen_report

    home = tmp_path / "home"
    path, _, _, _, _ = edition(home, D)
    source = frozen_report(rooted(home), D, "v01", RELEASE)
    assert source.selection["held_exit_kelly"]["discipline"]["version"] == "v1"
    for index, (rule, rate) in enumerate(
        (("v1", "0.10"), ("v1", "-0.05"), ("v2", "0.20"), ("v1", "0.30")),
        1,
    ):
        contract = f"EX{index}2703"
        opened = record(
            home,
            trade(
                contract=contract,
                group=GROUP,
                discipline=rule,
            ),
            now=D + "T08:40:00+08:00",
        )
        record(
            home,
            trade(
                contract=contract,
                action="close_all",
                quantity=None,
            ),
            now=f"{D}T09:0{index}:00+08:00",
        )
        record(
            home,
            {
                "action": "result",
                "round_id": opened["round_id"],
                "return_rate": rate,
            },
            now=f"{D}T09:1{index}:00+08:00",
        )
    folder = rooted(home) / "kelly-paper"
    folder.mkdir(mode=0o700)
    ledger = KellyLedger.create(folder / "paper-kelly.sqlite")
    identity = RoundIdentity(
        "synthetic-paper",
        "SIMULATE",
        "CN.EX42703",
        "long",
        GROUP,
        source.ref,
        "CNY",
    )
    rid = ledger.record_fill(
        identity,
        Fill(
            "fixture-buy",
            D + "T08:40:00+08:00",
            "buy",
            "1",
            "100",
            "fixture",
        ),
    )
    ledger.record_fill(
        identity,
        Fill(
            "fixture-close",
            D + "T09:04:00+08:00",
            "sell",
            "1",
            "120",
            "fixture",
        ),
    )
    ledger.settle(
        rid,
        event_key="fixture-settle",
        occurred_at=D + "T09:20:00+08:00",
        receipt_ref="fixture",
    )

    at = D + "T09:22:00+08:00"
    first = paper_statistics(home, path, at)
    assert first["metrics"][GROUP] == (3, 3, "66.67%", "8.33%", "3", "0.55556")
    assert first["manual_samples"] == 2
    assert first["complete_samples"] == 3
    assert first["manual_cohorts"][GROUP] == {
        "v1": (2, 2, "50.00%", "2.50%", "2", "0.25"),
        "v2": (1, 1, "100.00%", "20.00%", "—", "—"),
    }
    following, _, _, _, _ = edition(home, NEXT, release="6" * 40, rule="v2")
    other = paper_statistics(home, following, NEXT + "T09:00:00+08:00")
    assert other["metrics"][GROUP] == (1, 1, "100.00%", "20.00%", "—", "—")
    assert other["manual_samples"] == 1
    assert other["manual_cohorts"][GROUP] == first["manual_cohorts"][GROUP]
    unknown_day = "2026-11-05"
    unknown, _, _, _, _ = edition(home, unknown_day, release="7" * 40, rule=None)
    unbound = paper_statistics(home, unknown, unknown_day + "T09:00:00+08:00")
    assert unbound["manual_samples"] == 0
    assert unbound["manual_cohorts"][GROUP] == first["manual_cohorts"][GROUP]


def test_unavailable_manual_display_requires_independent_prior_evidence(tmp_path):
    import pytest

    from trend_v3.paper_report import refresh_report, verified_display

    home = tmp_path / "home"
    record(home, trade(), now=D + "T08:40:00+08:00")
    path, reader, info, _, _ = edition(home, D)
    pinned_refresh(home, home, D, D + "T09:05:00+08:00")
    current_bytes = reader.read_bytes()
    manifest_path = path.parent / "paper-display.json"
    recorded = json.loads(manifest_path.read_bytes())
    journal = rooted(home) / "manual-paper/trades.sqlite3"
    journal.rename(journal.with_suffix(".missing"))
    assert verified_display(rooted(home), info) == current_bytes

    # A non-rendered attribution still needs proof. Matching reader bytes alone
    # cannot validate a different stored discipline.
    mismatched = json.loads(manifest_path.read_bytes())
    mismatched["manual_snapshot"]["rounds"][0]["discipline"] = "v9"
    with pytest.raises(ValueError, match="manual display"):
        verified_display(rooted(home), info, manifest=mismatched)
    assert reader.read_bytes() == current_bytes
    assert json.loads(manifest_path.read_bytes()) == recorded

    pending_path, pending_reader, pending_info, _, _ = edition(home, NEXT)
    pinned_refresh(home, home, NEXT, NEXT + "T09:05:00+08:00")
    pending_bytes = pending_reader.read_bytes()
    assert "持仓证据待核" in pending_bytes.decode()
    assert "1 手</td>" in pending_bytes.decode()
    assert verified_display(rooted(home), pending_info) == pending_bytes
    snapshot = json.loads((pending_path.parent / "paper-display.json").read_bytes())
    snapshot["manual_snapshot"]["positions"][0]["round_id"] = "7" * 64
    with pytest.raises(ValueError, match="manual display"):
        verified_display(rooted(home), pending_info, manifest=snapshot)
    wrong_cutoff = json.loads((pending_path.parent / "paper-display.json").read_bytes())
    wrong_cutoff["as_of"] = NEXT + "T09:06:00+08:00"
    with pytest.raises(ValueError, match="manual display"):
        verified_display(rooted(home), pending_info, manifest=wrong_cutoff)
    assert pending_reader.read_bytes() == pending_bytes

    untrusted_home = tmp_path / "unattested"
    record(untrusted_home, trade(), now=D + "T08:40:00+08:00")
    frozen_path, _, frozen_info, _, frozen_html = edition(untrusted_home, D)
    record(
        untrusted_home,
        trade(contract="EX2712"),
        now=D + "T09:01:00+08:00",
    )
    untrusted_root = rooted(untrusted_home)
    refresh_report(
        untrusted_root,
        D,
        RELEASE,
        datetime.fromisoformat(D + "T09:05:00+08:00"),
    )
    untrusted_file = untrusted_root / "manual-paper/trades.sqlite3"
    untrusted_file.rename(untrusted_file.with_suffix(".missing"))
    with pytest.raises(ValueError, match="manual display"):
        verified_display(untrusted_root, frozen_info)
    offline = render_daily(
        untrusted_home,
        frozen_path,
        untrusted_home / "frozen.html",
        verified=True,
    )
    assert offline == frozen_html
    _, _, _, _, no_prior = edition(untrusted_home, NEXT)
    assert "持仓证据待核" in no_prior and "1 手</td>" not in no_prior
    assert "头寸已归零" not in no_prior


def test_closed_manual_round_still_binds_next_day_display(tmp_path):
    from trend_v3.paper_report import refresh_report, verified_display

    home = tmp_path / "home"
    record(home, trade(), now=D + "T08:40:00+08:00")
    record(
        home, trade(action="close_all", quantity=None), now=D + "T09:10:00+08:00",
    )
    _, reader, info, cutoff, _ = edition(home, NEXT)
    root = rooted(home)
    manifest = refresh_report(root, NEXT, RELEASE, cutoff + timedelta(minutes=5))
    assert manifest["presentation"] == "kelly-table-v10"
    snapshot = manifest["manual_snapshot"]
    assert len(snapshot["rounds"]) == 1
    assert snapshot["positions"] == snapshot["display_fills"] == []
    assert b'class="manual-fills"' not in reader.read_bytes()
    assert "手</td>" not in reader.read_text()
    assert verified_display(root, info) == reader.read_bytes()

    journal = root / "manual-paper/trades.sqlite3"
    journal.write_bytes(b"corrupt")
    stripped = dict(manifest)
    del stripped["manual_snapshot"], stripped["manual_events"]
    rejected = []
    for candidate in (
        manifest,
        stripped,
        stripped | {"presentation": "kelly-table-v7"},
        stripped | {"presentation": "kelly-table-v5"},
        stripped | {"presentation": None},
        stripped | {"presentation": "kelly-table-v7", "as_of": cutoff.isoformat()},
    ):
        try:
            verified_display(root, info, manifest=candidate)
        except ValueError:
            rejected.append((candidate["presentation"], candidate["as_of"]))
    assert rejected == [
        (manifest["presentation"], manifest["as_of"]),
        ("kelly-table-v10", manifest["as_of"]),
        ("kelly-table-v7", manifest["as_of"]),
        ("kelly-table-v5", manifest["as_of"]),
        (None, manifest["as_of"]),
        ("kelly-table-v7", cutoff.isoformat()),
    ]


def frozen_legacy_manual_reader(home):
    record(home, trade(), now=D + "T08:40:00+08:00")
    path, info, cutoff = frozen_input(home, D)
    original = (
        '<section id="simulation"><h2>模拟盘持仓情况</h2><p>未接入</p></section>'
        '<section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section>'
        '<!-- paper-display: kelly-table-v8 -->'
    ).encode()
    reader = rooted(home) / "reports" / f"{D}.html"
    for artifact in (reader, path.parent / "reader-original.html"):
        artifact.write_bytes(original)
        artifact.chmod(0o600)
    info["report_sha256"] = hashlib.sha256(original).hexdigest()
    private_json(path.parent / "report-verification.json", info)
    private_json(
        path.parent.parent / "latest-revision.json",
        {"report_date": D, "revision": "v01"},
    )
    return path, reader, info, cutoff


def assert_manual_display_downgrades_rejected(root, info, manifest, *times):
    import pytest

    from trend_v3.paper_report import verified_display

    stripped = dict(manifest)
    del stripped["manual_snapshot"], stripped["manual_events"]
    presentations = (None, *(f"kelly-table-v{version}" for version in range(1, 8)))
    for as_of in times:
        for presentation in presentations:
            downgraded = stripped | {
                "presentation": presentation, "as_of": as_of.isoformat(),
            }
            with pytest.raises(ValueError):
                verified_display(root, info, manifest=downgraded)


def test_legacy_manual_display_survives_v8_refresh(tmp_path):
    from trend_v3.paper_report import manual_snapshot, refresh_report, verified_display

    home = tmp_path / "home"
    path, reader, info, cutoff = frozen_legacy_manual_reader(home)
    root = rooted(home)
    legacy_at = cutoff + timedelta(minutes=5)
    snapshot = manual_snapshot(root, D, legacy_at)
    # Captured from c55de86c refresh_report() for this frozen reader and fill.
    legacy_digest = "260a48a907d405a3430d71dd6e5b482fb2246a719727a7403afa4bbd34ed0b9c"
    legacy = {
        "report_date": D,
        "revision": "v01",
        "source": info["source"],
        "source_sha256": info["report_sha256"],
        "display_sha256": legacy_digest,
        "as_of": legacy_at.isoformat(),
        "presentation": "kelly-table-v6",
        "manual_events": snapshot["event_ids"],
        "manual_snapshot": snapshot,
        "kelly": True,
    }
    old_bytes = verified_display(root, info, manifest=legacy)
    assert "CN.EX2703" in old_bytes.decode() and "1 手</td>" in old_bytes.decode()
    frozen_v8 = legacy | {
        "presentation": "kelly-table-v8",
        "display_sha256": (
            "f4e6270fa74bbdc6090a32f8cc482c67ef2eb904c41c78d6bd2b42acb29f614e"
        ),
    }
    v8_bytes = verified_display(root, info, manifest=frozen_v8)
    reader.write_bytes(old_bytes)
    manifest_path = private_json(path.parent / "paper-display.json", legacy)

    refreshed_at = legacy_at + timedelta(minutes=1)
    refreshed = refresh_report(root, D, RELEASE, refreshed_at)
    assert refreshed["presentation"] == "kelly-table-v10"
    new_bytes = reader.read_bytes()
    assert verified_display(root, info, manifest=refreshed) == new_bytes
    assert verified_display(root, info, manifest=legacy) == old_bytes
    # There is already one marker in the frozen source, with no closing body tag.
    marker = b"<!-- paper-display: kelly-table-v8 -->"
    assert old_bytes.count(marker) == 1
    assert v8_bytes == old_bytes + marker
    assert verified_display(root, info, manifest=frozen_v8) == v8_bytes
    assert new_bytes.endswith(b"<!-- paper-display: kelly-table-v10 -->")

    inodes = reader.stat().st_ino, manifest_path.stat().st_ino
    repeated = refresh_report(root, D, RELEASE, refreshed_at + timedelta(minutes=1))
    assert repeated == refreshed
    assert (reader.stat().st_ino, manifest_path.stat().st_ino) == inodes
    journal = root / "manual-paper/trades.sqlite3"
    journal.rename(journal.with_suffix(".missing"))
    assert_manual_display_downgrades_rejected(root, info, refreshed, refreshed_at)


def test_unchanged_auto_display_survives_v8_refresh_after_manual_round(tmp_path):
    from trend_v3.paper_report import refresh_report, verified_display
    from trend_v3.paper_store import transaction

    home = tmp_path / "home"
    cutoff = datetime.fromisoformat(D + "T19:00:00+08:00")
    root = rooted(home)
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    database.parent.mkdir(mode=0o700, parents=True)
    observed = cutoff.isoformat()
    position = {
        "code": "US.EXSTK",
        "market": "US",
        "product": "stock",
        "currency": "USD",
        "quantity": "7",
        "average_entry": "10",
        "unrealized_pnl": "123.45",
        "attribution_verified": True,
        "as_of": observed,
    }
    with transaction(database) as store:
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            ("US.EXSTK", observed, json.dumps(position)),
        )
    _, reader, info, _, html = edition(home, NEXT, cutoff=cutoff)
    original = html.encode()
    assert "<td>EXSTK</td><td>7 股</td>" in html

    auto_at = cutoff + timedelta(minutes=1)
    auto = refresh_report(root, NEXT, RELEASE, auto_at)
    assert auto["presentation"] == "kelly-table-v7"
    assert auto["display_sha256"] == auto["source_sha256"]
    assert verified_display(root, info, manifest=auto) == original
    assert reader.read_bytes() == original

    record(home, trade(), now=D + "T19:05:00+08:00")
    record(home, trade(action="close_all", quantity=None), now=D + "T19:10:00+08:00")
    manual_at = cutoff + timedelta(minutes=11)
    manual = refresh_report(root, NEXT, RELEASE, manual_at)
    assert manual["presentation"] == "kelly-table-v10"
    snapshot = manual["manual_snapshot"]
    assert len(snapshot["rounds"]) == 1
    assert snapshot["positions"] == snapshot["display_fills"] == []
    new_bytes = reader.read_bytes()
    assert verified_display(root, info, manifest=manual) == new_bytes
    assert verified_display(root, info, manifest=auto) == original
    head, tail = original.rsplit(b"</body>", 1)
    assert new_bytes == head + b"<!-- paper-display: kelly-table-v10 --></body>" + tail

    (root / "manual-paper/trades.sqlite3").write_bytes(b"corrupt")
    assert verified_display(root, info, manifest=auto) == original
    assert_manual_display_downgrades_rejected(root, info, manual, manual_at, auto_at)


def test_cold_archive_with_manual_original_keeps_legacy_display(tmp_path, monkeypatch):
    from shutil import copytree

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly
    from trend_v3.paper_entry import fingerprint
    from trend_v3.paper_report import (
        display_bytes,
        refresh_report,
        stored_status,
        verified_display,
    )
    from trend_v3.paper_store import transaction

    home = tmp_path / "home"
    record(home, trade(), now=D + "T08:40:00+08:00")
    path, _, info, cutoff, _ = edition(home, D)
    original = (path.parent / "reader-original.html").read_bytes()
    assert "1 手</td>" in original.decode()

    archive_home = tmp_path / "archive"
    root = rooted(archive_home)
    copytree(rooted(home) / "reports", root / "reports")
    monkeypatch.setenv("HOME", str(archive_home))
    evidence = root / "reports/_evidence" / D / "v01"
    database = evidence.parents[1] / ".paper-entry/state.sqlite3"
    database.parent.mkdir(mode=0o700)
    plan = {
        "date": D,
        "report_version": "v01",
        "report_hash": hashlib.sha256(
            (info["projection_sha256"] + info["selection_sha256"]).encode()
        ).hexdigest(),
        "owner": "owner",
        "session": "session",
        "lines": [],
        "skipped": [],
        "held_exits": [],
    }
    plan_id = "archive-plan"
    body = plan | {"id": plan_id, "content_hash": fingerprint(plan)}
    with transaction(database) as store:
        store.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            (plan_id, D, json.dumps(body), cutoff.isoformat()),
        )
        store.execute("INSERT INTO current_plan VALUES (?, ?)", (D, plan_id))

    source = frozen_report(root, D, "v01", RELEASE)
    as_of = cutoff + timedelta(minutes=5)
    paper = stored_status(root, D, as_of, info, selection=source.selection)
    kelly = report_kelly(root, evidence, source, as_of, allow_fallback=False)
    legacy = display_bytes(
        original, paper, D, "v01", kelly=kelly, presentation="kelly-table-v5",
    )
    legacy_manifest = {
        "report_date": D,
        "revision": "v01",
        "source": info["source"],
        "source_sha256": info["report_sha256"],
        "display_sha256": hashlib.sha256(legacy).hexdigest(),
        "presentation": "kelly-table-v5",
        "as_of": as_of.isoformat(),
    }
    if b'<table class="kelly-stats">' in legacy:
        legacy_manifest["kelly"] = True
    private_json(evidence / "paper-display.json", legacy_manifest)
    assert verified_display(root, info) == legacy
    manifest = refresh_report(root, D, RELEASE, as_of)
    assert manifest["presentation"] == "kelly-table-v7"
    assert verified_display(root, info) == (root / "reports" / f"{D}.html").read_bytes()
    assert verified_display(root, info, manifest=legacy_manifest) == legacy


def test_preseal_render_rejects_draft_in_selection_evidence(tmp_path):
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    path, _, _ = frozen_input(home, D)
    selected = path.parent / "selection-evidence.json"
    prepared_html = render_daily(home, path, home / "prepared.html")
    assert '<table class="kelly-stats">' in prepared_html

    draft = json.loads((path.parent / "selection-draft.json").read_bytes())
    assert "schema" not in draft and "projection_sha256" not in draft
    private_json(selected, draft)
    draft_html = render_daily(home, path, home / "draft.html")
    assert '<table class="kelly-stats">' not in draft_html


def settled(symbol="EXPERPUSDT", **facts):
    return {
        "action": "closed_round",
        "environment": "SIMULATE",
        "symbol": symbol,
        "trade_day": D,
        "group": GROUP,
        "discipline": "v1",
        **facts,
    }


def test_repository_discipline_version_preserves_observation_rules(
    tmp_path, monkeypatch,
):
    from trend_v3.paper_exit import discipline_for_release

    raw = (SERVICE.parents[1] / "纪律.md").read_bytes()
    release = tmp_path / ".config/trend-animals/skill-releases" / RELEASE
    release.mkdir(mode=0o700, parents=True)
    (release / "纪律.md").write_bytes(raw)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert discipline_for_release(RELEASE)["version"] == "v3.3"
    content = raw.decode()
    assert "多级下钻选池" in content
    assert "反向／杠杆 ETF" in content
    assert "2026-12-15 细化：全大类统一逐层强度门槛" in content
    assert "做多 ≥80 且温转热，做空 ≤20 且凉转寒" in content


def record_manual_cohorts(home, *, newer=False):
    rounds = [("EXWIN", "v3.3", "0.10"), ("EXLOSS", "v3.3", "-0.05")]
    if newer:
        rounds.append(("EXNEW", "v3.4", "0.20"))
    return {
        symbol: record(
            home, settled(symbol, market="US", discipline=rule, return_rate=rate),
            now=D + "T08:40:00+08:00",
        )["round_id"]
        for symbol, rule, rate in rounds
    }


def cohort_edition(home, rule):
    from trend_v3.paper_report import atomic_private

    path, info, cutoff = frozen_input(home, D, rule=rule)
    original = (
        '<html><body><section id="simulation"><h2>模拟盘持仓情况</h2>'
        '<p>未接入</p></section><section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section></body></html>'
    ).encode()
    reader = rooted(home) / "reports" / f"{D}.html"
    atomic_private(path.parent / "reader-original.html", original)
    atomic_private(reader, original)
    info["report_sha256"] = hashlib.sha256(original).hexdigest()
    private_json(path.parent / "report-verification.json", info)
    private_json(
        path.parent.parent / "latest-revision.json",
        {"report_date": D, "revision": "v01"},
    )
    return path, reader, info, cutoff


def cohort_ledger(home):
    from trend_v3.kelly_ledger import KellyLedger

    folder = rooted(home) / "kelly-paper"
    folder.mkdir(mode=0o700)
    return KellyLedger.create(folder / "paper-kelly.sqlite")


V33_METRICS = (2, 2, "50.00%", "2.50%", "2", "0.25")
V33_STATS = (
    "确认轮次 2 · 有效收益率样本数 2 · 胜率 50.00% · 平均收益率 2.50%"
    " · 盈亏比 2 · Kelly 0.25"
)
V34_METRICS = (1, 1, "100.00%", "20.00%", "—", "—")
V34_STATS = (
    "确认轮次 1 · 有效收益率样本数 1 · 胜率 100.00% · 平均收益率 20.00%"
    " · 盈亏比 — · Kelly —"
)


@pytest.mark.parametrize(
    ("rule", "newer", "metrics", "manual_count"),
    [
        pytest.param("v3.4", False, (0, 0, "—", "—", "—", "—"), 0,
                     id="historical"),
        pytest.param("v3.3", False, V33_METRICS, 2, id="matching"),
        pytest.param("v3.4", True, V34_METRICS, 1, id="multiple"),
        pytest.param(None, False, (0, 0, "—", "—", "—", "—"), 0, id="unbound"),
    ],
)
def test_manual_cohort_metrics_and_details(
    tmp_path, rule, newer, metrics, manual_count,
):
    from trend_v3.paper_public import UNIVERSAL_KELLY_NOTE, render_kelly

    ids = record_manual_cohorts(tmp_path, newer=newer)
    path, _, _, cutoff = cohort_edition(tmp_path, rule)
    cohort_ledger(tmp_path)
    kelly = paper_statistics(tmp_path, path, cutoff.isoformat())
    assert kelly["held_exit_discipline"] == rule
    assert kelly["metrics"][GROUP] == metrics
    assert kelly["manual_samples"] == manual_count
    cohorts = kelly["manual_cohort_details"][GROUP]
    assert [(cohort["discipline"], cohort["metrics"]) for cohort in cohorts] == (
        [("v3.3", V33_METRICS), ("v3.4", V34_METRICS)] if newer
        else [("v3.3", V33_METRICS)]
    )
    assert set(cohorts[0]["sample_ids"]) == {f"manual:{ids[s]}" for s in (
        "EXWIN", "EXLOSS",
    )}
    assert {row["code"] for row in cohorts[0]["trades"]} == {"US.EXWIN", "US.EXLOSS"}

    html = render_kelly(kelly, D, "v01", table_version=7)
    label = '<p class="kelly-detail-label">纪律 v3.3 · 手工模拟</p>'
    assert label in html and UNIVERSAL_KELLY_NOTE in html
    old_detail = html.split(label, 1)[1]
    if newer:
        old_detail, new_detail = old_detail.split("纪律 v3.4 · 手工模拟", 1)
        assert V34_STATS in new_detail and "US.EXNEW" in new_detail
        assert "US.EXNEW" not in old_detail and "US.EXWIN" not in new_detail
    assert "US.EXWIN" in old_detail and "US.EXLOSS" in old_detail
    assert (V33_STATS in old_detail) == (rule != "v3.3")


def test_mixed_automatic_and_manual_cohorts_show_subset_metrics(
    tmp_path, monkeypatch, capsys,
):
    from test_held_exit import DAY, settle_stock_exit
    from test_paper_entry import RELEASE as STOCK_RELEASE
    from test_paper_entry import synthetic_delivery_host

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly
    from trend_v3.paper_public import render_kelly

    run_process = subprocess.run
    with synthetic_delivery_host(monkeypatch) as host:
        root, at = settle_stock_exit(tmp_path, monkeypatch, capsys, host)
    group = "Verified board group"
    with monkeypatch.context() as cli_env:
        cli_env.setattr(subprocess, "run", run_process)
        for symbol, rate in (("EXWIN", "0.10"), ("EXLOSS", "-0.05")):
            record(
                tmp_path, settled(
                    symbol, market="US", group=group, discipline="v3.3",
                    return_rate=rate,
                ), now=at.isoformat(),
            )

    source = frozen_report(root, DAY, "v03", STOCK_RELEASE)
    kelly = report_kelly(root, root / "reports/_evidence" / DAY / "v03", source, at)
    assert kelly["metrics"][group] == (3, 3, "33.33%", "-0.67%", "1.66667", "-0.06667")
    assert kelly["manual_samples"] == 2
    html = render_kelly(kelly, DAY, "v03", table_version=7)
    auto_detail, manual_detail = html.split("纪律 v3.3 · 手工模拟", 1)
    assert "纪律 v3.3 · 费前平多" in auto_detail
    assert (
        "确认轮次 1 · 有效收益率样本数 1 · 胜率 0.00% · 平均收益率 -7.00%"
        " · 盈亏比 — · Kelly —"
    ) in auto_detail
    assert "US.ABC" in auto_detail
    assert V33_STATS in manual_detail
    assert "US.EXWIN" in manual_detail and "US.EXLOSS" in manual_detail


def test_manual_cohort_shows_for_class_restored_by_historical_exit(
    tmp_path, monkeypatch, capsys,
):
    from test_held_exit import settle_stock_exit
    from test_paper_entry import synthetic_delivery_host

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly
    from trend_v3.paper_public import UNIVERSAL_KELLY_NOTE, render_kelly

    run_process = subprocess.run
    with synthetic_delivery_host(monkeypatch) as host:
        root, at = settle_stock_exit(tmp_path, monkeypatch, capsys, host)
    historical = "Verified board group"
    excluded = "Synthetic class outside the final table"
    report_day = (at.date() + timedelta(days=1)).isoformat()
    release = "6" * 40
    with monkeypatch.context() as cli_env:
        cli_env.setattr(subprocess, "run", run_process)
        for symbol, group, rate in (
            ("EXWIN", historical, "0.10"),
            ("EXLOSS", historical, "-0.05"),
            ("EXOTHER", excluded, "0.20"),
        ):
            record(
                tmp_path, settled(
                    symbol, market="US", group=group, discipline="v3.3",
                    return_rate=rate,
                ), now=at.isoformat(),
            )
        path, _, _, cutoff, _ = edition(
            tmp_path, report_day, release=release, rule="v3.4",
        )

    source = frozen_report(root, report_day, "v01", release)
    board = source.projection["collection"]["parent_board"]
    assert board["complete"] is True
    assert [row["name"] for row in board["groups"]] == [GROUP, "Unrelated"]
    kelly = report_kelly(root, path.parent, source, cutoff)
    assert kelly["held_exit_discipline"] == "v3.4"
    assert kelly["groups"] == [GROUP, "Unrelated", historical]
    assert kelly["metrics"][historical] == (0, 0, "—", "—", "—", "—")
    assert kelly["manual_samples"] == 0
    assert historical not in kelly["manual_details"]
    assert historical not in kelly["manual_cohorts"]
    assert {row["group"] for row in kelly["manual_snapshot"]["rounds"]} >= {
        historical, excluded,
    }

    legacy = render_kelly(kelly, report_day, "v01", table_version=6)
    assert "US.ABC" in legacy and "费前亏损 140.00 USD" in legacy
    for absent in (
        "纪律 v3.3 · 手工模拟", "US.EXWIN", "US.EXLOSS", "US.EXOTHER",
        UNIVERSAL_KELLY_NOTE,
    ):
        assert absent not in legacy

    cohorts = kelly["manual_cohort_details"][historical]
    assert [(row["discipline"], row["metrics"]) for row in cohorts] == [
        ("v3.3", V33_METRICS),
    ]
    assert excluded not in kelly["manual_cohort_details"]

    html = render_kelly(kelly, report_day, "v01", table_version=7)
    detail = html.rsplit("<tbody>", 1)[1]
    assert historical in detail and "<td>0</td><td>0</td>" in detail
    assert "US.ABC" in detail and "费前亏损 140.00 USD" in detail
    assert "纪律 v3.3 · 手工模拟" in detail and V33_STATS in detail
    assert "US.EXWIN" in detail and "US.EXLOSS" in detail
    assert UNIVERSAL_KELLY_NOTE in html
    assert excluded not in html and "US.EXOTHER" not in html


@pytest.mark.parametrize("rule", ["v3.3", "v3.4"])
def test_frozen_v9_display_verifies_and_refreshes_to_v10(tmp_path, rule):
    from trend_v3.kelly_report import offline_verified_reader
    from trend_v3.paper_report import (
        atomic_private,
        display_bytes,
        manual_paper,
        refresh_report,
        verified_display,
    )

    record_manual_cohorts(tmp_path)
    path, reader, info, cutoff = cohort_edition(tmp_path, rule)
    cohort_ledger(tmp_path)
    root = rooted(tmp_path)
    lookup = (path, D, "v01", info["projection_sha256"])
    kelly = paper_statistics(tmp_path, path, cutoff.isoformat())
    snapshot = kelly["manual_snapshot"]
    original = reader.read_bytes()
    legacy = display_bytes(
        original, manual_paper(None, snapshot, D, "v01"), D, "v01",
        kelly=kelly, presentation="kelly-table-v9",
    )
    # Captured from refresh_report on the untouched v9 implementation.
    digest = {
        "v3.3": "5ce5aee1c31faba41d32df84649e5cfdf50ae936789737f0df5345aef4083450",
        "v3.4": "5d0be1ca3e7ed2d1d29bd20936d42fd896ddbb29ed7484ac8a9e30b3cc000245",
    }[rule]
    assert hashlib.sha256(legacy).hexdigest() == digest
    legacy_kelly = legacy.split(b'<section id="kelly"', 1)[1]
    assert (b"US.EXWIN" in legacy_kelly) == (rule == "v3.3")
    assert (b"US.EXLOSS" in legacy_kelly) == (rule == "v3.3")
    frozen_manifest = {
        "report_date": D,
        "revision": "v01",
        "source": info["source"],
        "source_sha256": info["report_sha256"],
        "display_sha256": digest,
        "as_of": cutoff.isoformat(),
        "presentation": "kelly-table-v9",
        "manual_events": snapshot["event_ids"],
        "manual_snapshot": snapshot,
        "kelly": True,
    }
    private_json(path.parent / "paper-display.json", frozen_manifest)
    atomic_private(reader, legacy)
    assert verified_display(root, info) == legacy
    assert offline_verified_reader(*lookup) == legacy

    current = refresh_report(root, D, RELEASE, cutoff + timedelta(minutes=5))
    assert current["presentation"] == "kelly-table-v10"
    rendered = reader.read_bytes()
    rendered_kelly = rendered.split(b'<section id="kelly"', 1)[1]
    assert b"<!-- paper-display: kelly-table-v10 -->" in rendered
    assert "纪律 v3.3 · 手工模拟".encode() in rendered_kelly
    assert b"US.EXWIN" in rendered_kelly and b"US.EXLOSS" in rendered_kelly
    assert verified_display(root, info) == offline_verified_reader(*lookup) == rendered
    assert verified_display(root, info, manifest=frozen_manifest) == legacy
    assert (path.parent / "reader-original.html").read_bytes() == original

    stripped = dict(current)
    del stripped["manual_snapshot"], stripped["manual_events"]
    for presentation in (None, *(f"kelly-table-v{v}" for v in range(1, 11))):
        with pytest.raises(ValueError):
            verified_display(root, info, manifest=stripped | {
                "presentation": presentation,
            })


def test_offline_verified_reader_upgrades_unpresented_manual_snapshot(tmp_path):
    from trend_v3.kelly_report import offline_verified_reader

    record_manual_cohorts(tmp_path)
    path, reader, info, _ = cohort_edition(tmp_path, "v3.4")
    original = reader.read_bytes()
    html = offline_verified_reader(path, D, "v01", info["projection_sha256"]).decode()
    assert "<!-- paper-display: kelly-table-v10 -->" in html
    assert "纪律 v3.3 · 手工模拟" in html and V33_STATS in html
    assert "US.EXWIN" in html and "US.EXLOSS" in html
    assert reader.read_bytes() == original
    assert not (path.parent / "paper-display.json").exists()


def test_offline_renderer_shows_historical_manual_cohort(tmp_path):
    record_manual_cohorts(tmp_path)
    path, _, _, _ = cohort_edition(tmp_path, "v3.4")
    html = render_daily(tmp_path, path, tmp_path / "offline.html")
    kelly = html.split('<section id="kelly"', 1)[1]
    assert "纪律 v3.3 · 手工模拟" in kelly
    assert V33_STATS in kelly
    assert "US.EXWIN" in kelly and "US.EXLOSS" in kelly


def test_manual_cohort_escapes_labels_and_rejects_invalid_codes():
    from trend_v3.paper_public import render_kelly

    discipline = 'v3.3 <b>"escaped"</b>'
    row = {"discipline": discipline, "outcome": "win"}
    kelly = {
        "date": D,
        "revision": "v01",
        "groups": [GROUP],
        "trades": [],
        "manual_details": {GROUP: [row | {"code": "US.OLD"}]},
        "manual_cohort_details": {GROUP: [{
            "discipline": discipline,
            "metrics": V33_METRICS,
            "trades": [row | {"code": "US.EXWIN"}, row | {"code": "US.<bad>"}],
        }]},
    }
    html = render_kelly(kelly, D, "v01", table_version=7)
    assert "纪律 v3.3 &lt;b&gt;&quot;escaped&quot;&lt;/b&gt; · 手工模拟" in html
    assert "US.EXWIN" in html
    assert "US.<bad>" not in html and "US.&lt;bad&gt;" not in html
    assert "US.OLD" not in html
    del kelly["manual_cohort_details"]
    assert "US.OLD" in render_kelly(kelly, D, "v01", table_version=7)


def test_universal_fills_keep_units_and_fractional_balances_across_days(tmp_path):
    home = tmp_path / "home"
    for symbol, product, market, currency, quantity, unit in (
        ("EXSTK", "stock", "US", None, 10, "股"),
        ("EXETF", "etf", "HK", None, 2, "份"),
        ("EX-PERP", "perpetual", "EX_VENUE", "USDT", "0.500", "枚"),
        ("EXCOINUSDC", "crypto", "CRYPTO", "USDC", "0.051", "枚"),
        ("EXOPT2612C100", "option", "GLOBAL", "EUR", 3, "张"),
    ):
        fill = trade(
            symbol=symbol, product=product, market=market, quantity=quantity,
            unit=unit, price="33.25",
        )
        del fill["contract"]
        if currency:
            fill["currency"] = currency
        record(home, fill, now=D + "T08:40:00+08:00")
    perp = trade(
        contract="EX-PERP", product="perpetual", market="EX_VENUE",
        currency="USDT", unit="枚",
    )
    record(home, perp | {"action": "close", "quantity": "0.20"},
           now=D + "T09:00:00+08:00")
    rows = {row["code"]: row for row in status(home, NEXT)["positions"]}
    assert rows["EX_VENUE.EX-PERP"]["quantity"] == "0.3"
    assert rows["US.EXSTK"]["quantity"] == 10
    assert rows["US.EXSTK"]["currency"] == "USD"
    _, _, _, _, html = edition(home, NEXT)
    for display in (
        "0.3 枚", "33.25 USDT", "33.25 USDC", "10 股", "2 份", "3 张",
        "永续合约", "期权",
    ):
        assert display in html
    record(
        home, perp | {"action": "add", "quantity": "0.00000000000000000001"},
        now=NEXT + "T08:50:00+08:00",
    )
    positions = {row["code"]: row for row in status(home, NEXT)["positions"]}
    assert positions["EX_VENUE.EX-PERP"]["quantity"] == "0.30000000000000000001"
    close = perp | {"action": "close_all", "quantity": "0.30000000000000000001"}
    del close["unit"]
    record(home, close, now=NEXT + "T09:00:00+08:00")
    assert len(status(home, NEXT)["positions"]) == 4


def test_closed_rounds_feed_kelly_and_verified_daily_html(tmp_path):
    from trend_v3.paper_report import refresh_report, verified_display

    home = tmp_path / "home"
    path, reader, info, _, _ = edition(home, D)
    at = D + "T09:10:00+08:00"
    winner = settled(return_rate="0.10", product="perpetual")
    receipt = record(home, winner, now=at)
    assert record(home, winner, now=at) == receipt
    conflict = cli(
        home, "record", body=operator(home, winner | {"return_rate": "0.20"}), now=at,
    )
    assert conflict.returncode == 1
    assert record(home, winner | {"distinct_fill": True}, now=at) != receipt
    record(home, settled("EXSTK", market="US", net_pnl="-5", return_base="100"),
           now=at)
    money = record(home, settled("EXCOINUSDC", realized_pnl="20", currency="USDC"),
                   now=at)
    record(home, settled("EXETF", outcome="loss"), now=at)
    journal = status(home)
    assert journal["positions"] == []
    assert len(journal["rounds"]) == 5
    assert all(row["remaining"] == 0 for row in journal["rounds"])
    assert paper_statistics(home, path, at)["metrics"][GROUP] == (
        5, 3, "60.00%", "5.00%", "2", "0.5",
    )
    result = record(home, {
        "action": "result", "round_id": money["round_id"], "return_base": "100",
    }, now=at)
    assert result["round_id"] == money["round_id"]
    assert paper_statistics(home, path, at)["metrics"][GROUP] == (
        5, 4, "60.00%", "8.75%", "2.66667", "0.65625",
    )
    corrected = record(home, {
        "action": "correct", "target_event": money["event_id"],
        "changes": {"fees": "1", "pnl_basis": "gross"},
    }, now=at)
    root = rooted(home)
    manifest = refresh_report(root, D, RELEASE, datetime.fromisoformat(at))
    assert manifest["presentation"] == "kelly-table-v10"
    assert result["event_id"] in manifest["manual_events"]
    assert corrected["event_id"] in manifest["manual_events"]
    assert verified_display(root, info) == reader.read_bytes()
    html = render_daily(home, path, home / "universal.html", verified=True)
    kelly = html.split('<section id="kelly"', 1)[1]
    assert "模拟单明细" in kelly and "手工模拟 · 纪律 v1" in kelly
    assert "EXCOINUSDC" in kelly and "+20.00 USDC" in kelly
    assert "收益率 20.00%" in kelly
    assert "已结盈亏 +20.00 USDC" in html


@pytest.mark.parametrize(("overrides", "error"), [
    ({"environment": "LIVE"}, "SIMULATE"),
    ({"group": "  "}, "group"),
    ({"discipline": None}, "discipline"),
    ({"symbol": "EX<script>"}, "symbol"),
    ({"currency": "US$"}, "currency"),
    ({"quantity": "NaN"}, "quantity"),
    ({"pnl": "-10", "currency": "USDT"}, "outcome conflicts"),
    ({"pnl": "10", "currency": "USDT", "return_rate": "0.2", "return_base": "100"},
     "rate conflicts"),
    ({"pnl": "10"}, "currency"),
    ({"fees": "-1"}, "fees"),
])
def test_closed_round_rejects_invalid_facts(tmp_path, overrides, error):
    home = tmp_path / "home"
    body = operator(home, settled(outcome="win") | overrides)
    rejected = cli(home, "record", body=body)
    assert rejected.returncode == 1 and error in rejected.stderr
    assert status(home)["rounds"] == []


def test_settlement_requires_attribution_from_opening_or_result(tmp_path):
    home = tmp_path / "home"
    opened = record(home, trade(group=GROUP), now=D + "T08:40:00+08:00")
    close = trade(action="close_all", quantity=None)
    closed_with_result = cli(home, "record", body=operator(home, close | {
        "outcome": "win",
    }), now=D + "T09:00:00+08:00")
    assert closed_with_result.returncode == 1
    assert "discipline" in closed_with_result.stderr
    assert status(home)["positions"][0]["quantity"] == 1
    record(home, close, now=D + "T09:00:00+08:00")
    result = {"action": "result", "round_id": opened["round_id"], "outcome": "win"}
    missing = cli(
        home, "record", body=operator(home, result), now=D + "T09:01:00+08:00",
    )
    assert missing.returncode == 1 and "discipline" in missing.stderr
    record(home, result | {"discipline": "v1"}, now=D + "T09:02:00+08:00")
    assert status(home)["rounds"][0]["discipline"] == "v1"


def test_batch_is_atomic_and_binds_the_entire_original_message(tmp_path):
    home = tmp_path / "home"
    items = [
        settled(symbol, currency=currency, pnl="5", product="perpetual")
        for symbol, currency in (
            ("EXPERP1USDT", "USDT"), ("EXCOIN2USDC", "USDC"), ("EXPERP3USDT", "USDT"),
        )
    ]
    body = operator(home, {"action": "batch", "items": items})
    invalid = body | {"items": [items[0], items[1] | {"pnl": "-5", "outcome": "win"}]}
    at = D + "T09:20:00+08:00"
    error = cli(home, "record", body=invalid, now=at)
    assert error.returncode == 1 and "outcome conflicts" in error.stderr
    assert status(home)["rounds"] == []
    receipts = answer(cli(home, "record", body=body, now=at))["items"]
    assert len({row["event_id"] for row in receipts}) == 3
    assert answer(cli(home, "record", body=body, now=at)) == {"items": receipts}
    for changed in (
        [], items[:-1], [*items, settled("EXETF", outcome="win")],
        [items[0] | {"pnl": "10"}, *items[1:]],
    ):
        error = cli(home, "record", body=body | {"items": changed}, now=at)
        assert error.returncode == 1 and "already recorded" in error.stderr
    assert len(status(home)["rounds"]) == 3


def test_manual_source_accepts_user_text_with_user_images_only(tmp_path):
    home = tmp_path / "home"
    images = [{"type": "input_image", "image_url": "data:image/png;base64,AA=="}]
    text = "  请登记这笔示例模拟成交。\n"
    user = {"provenance": {"type": "user"}}
    kinds = ["user.text", "user.image"]
    at = D + "T08:40:00+08:00"
    for role, message, entries in (
        ("assistant", text, [user, user]),
        ("system", text, [user, user]),
        ("user", "<hc from=fixture>示例</hc>", [user, user]),
        ("user", text, [user, {"provenance": {"type": "tool"}}]),
        ("user", text, [user]),
    ):
        attempt = operator(
            home, trade(), message=message, source_role=role, images=images,
            metadata={"content_item_kinds": kinds, "content_item_metadata": entries},
        )
        error = cli(home, "record", body=attempt, now=at)
        assert error.returncode == 1
        assert "operator message is unverified" in error.stderr
    saved = record(
        home, trade(), now=at, message=text, images=images,
        metadata={"content_item_kinds": kinds, "content_item_metadata": [user, user]},
    )
    assert status(home)["event_ids"] == [saved["event_id"]]


def test_closed_stock_round_does_not_duplicate_automatic_holding(tmp_path):
    from trend_v3.paper_store import transaction

    home = tmp_path / "home"
    path, _, _, _, _ = edition(home, D)
    at = D + "T09:25:00+08:00"
    database = rooted(home) / "reports/_evidence/.paper-entry/state.sqlite3"
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    position = {
        "code": "SH.EXSTK",
        "market": "CN",
        "product": "stock",
        "currency": "CNY",
        "quantity": "10",
        "average_entry": "5",
        "attribution_verified": True,
        "as_of": at,
    }
    with transaction(database) as store:
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            (position["code"], at, json.dumps(position)),
        )
    receipt = record(
        home,
        settled("EXSTK", market="CN", product="stock", direction="long", outcome="win"),
        now=at,
    )
    stats = paper_statistics(home, path, at)
    assert stats["manual_samples"] == 0
    assert stats["manual_snapshot"]["rounds"][0]["overlap_pending"]
    record(home, {
        "action": "correct", "target_event": receipt["event_id"],
        "changes": {"overlap_pending": False},
    }, now=at)
    assert paper_statistics(home, path, at)["manual_samples"] == 1


def test_round1_f1_images_require_explicit_user_provenance(tmp_path):
    home = tmp_path / "home"
    images = [{"type": "input_image", "image_url": "data:image/png;base64,AA=="}]
    at = D + "T09:00:00+08:00"
    plain = record(home, settled("EXPLAIN", outcome="win"), now=at)
    rejected = cli(
        home, "record", now=at,
        body=operator(home, settled("EXIMAGE", outcome="win"), images=images),
    )
    assert (rejected.returncode, rejected.stderr.strip()) == (
        1, "original operator message is unverified",
    )
    accepted = record(
        home, settled("EXIMAGE", outcome="win"), now=at, images=images,
        metadata={
            "content_item_kinds": ["user.text", "user.image"],
            "content_item_metadata": [{"provenance": {"type": "user"}}] * 2,
        },
    )
    assert status(home)["event_ids"] == [plain["event_id"], accepted["event_id"]]


def stock_trade(**updates):
    return trade(**({
        "contract": "EXSTK", "market": "US", "product": "stock", "unit": "股",
        "group": GROUP, "discipline": "v1",
    } | updates))


def test_round1_f2_direct_settlement_requires_distinct_fill_after_close(tmp_path):
    home = tmp_path / "home"
    at = NEXT + "T09:05:00+08:00"
    path, _, _, _, _ = edition(home, NEXT)
    record(home, stock_trade(), now=D + "T09:05:00+08:00")
    record(home, stock_trade(
        action="close_all", trade_day=NEXT, return_rate="0.10",
    ), now=at)
    direct = settled(
        "EXSTK", market="US", product="stock", trade_day=NEXT, return_rate="0.10",
    )
    duplicate = cli(home, "record", body=operator(home, direct), now=at)
    assert duplicate.returncode == 1 and "possible replay" in duplicate.stderr
    assert paper_statistics(home, path, at)["manual_samples"] == 1
    record(home, direct | {"distinct_fill": True}, now=at)
    assert paper_statistics(home, path, at)["manual_samples"] == 2


def automatic_close(home, closing_day, *, code="US.EXSTK", currency="USD"):
    from trend_v3.kelly_ledger import Fill, KellyLedger, RoundIdentity
    from trend_v3.kelly_paper_source import frozen_report

    opened_path, _, _, _, _ = edition(home, D)
    path = opened_path if closing_day == D else edition(home, closing_day)[0]
    root = rooted(home)
    folder = root / "kelly-paper"
    folder.mkdir(mode=0o700)
    ledger = KellyLedger.create(folder / "paper-kelly.sqlite")
    source = frozen_report(root, D, "v01", RELEASE)
    identity = RoundIdentity(
        "fixture-paper-account", "SIMULATE", code, "long",
        GROUP, source.ref, currency,
    )
    rid = ledger.record_fill(
        identity, Fill("buy-exstk", D + "T08:35:00+08:00", "buy", "1", "100", "entry"),
    )
    ledger.record_fill(
        identity,
        Fill("sell-exstk", closing_day + "T08:36:00+08:00", "sell", "1", "110", "exit"),
    )
    ledger.settle(
        rid, event_key="settle-exstk", occurred_at=closing_day + "T08:37:00+08:00",
        receipt_ref="settled",
    )
    return path


@pytest.mark.parametrize(
    ("closing_day", "direction"), [(NEXT, "long"), (D, None)],
    ids=["overnight", "unknown-direction"],
)
def test_round1_f3_direct_rounds_overlap_automatic_closes(
    tmp_path, closing_day, direction,
):
    home = tmp_path / "home"
    path = automatic_close(home, closing_day)
    at = closing_day + "T09:05:00+08:00"
    receipt = record(home, settled(
        "EXSTK", market="US", product="stock", trade_day=closing_day,
        direction=direction, return_rate="0.10",
    ), now=at)
    stats = paper_statistics(home, path, at)
    assert stats["manual_snapshot"]["rounds"][0]["overlap_pending"]
    assert stats["manual_samples"] == 0
    assert status(home, closing_day)["rounds"][0].get("direction") == direction
    record(home, {
        "action": "correct", "target_event": receipt["event_id"],
        "changes": {"overlap_pending": False},
    }, now=at)
    assert paper_statistics(home, path, at)["manual_samples"] == 1


def frozen_high_precision_v8(home):
    from trend_v3.paper_report import manual_snapshot
    from trend_v3.paper_store import transaction

    _, _, info, cutoff = frozen_legacy_manual_reader(home)
    root = rooted(home)
    at = cutoff + timedelta(minutes=5)
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    database.parent.mkdir(mode=0o700, parents=True)
    position = {
        "code": "US.EXSTK", "market": "US", "product": "stock", "currency": "USD",
        "quantity": "7", "average_entry": "10",
        "unrealized_pnl": "1.00500000000000000000000000001",
        "attribution_verified": True, "as_of": at.isoformat(),
    }
    with transaction(database) as store:
        store.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            (position["code"], at.isoformat(), json.dumps(position)),
        )
    snapshot = manual_snapshot(root, D, at)
    manifest = {
        "report_date": D, "revision": "v01", "source": info["source"],
        "source_sha256": info["report_sha256"], "as_of": at.isoformat(),
        "presentation": "kelly-table-v8", "manual_events": snapshot["event_ids"],
        "manual_snapshot": snapshot,
    }
    return root, info, manifest


def test_round1_f4_frozen_v8_preserves_decimal_context_rounding(tmp_path):
    from trend_v3.paper_report import verified_display

    root, info, manifest = frozen_high_precision_v8(tmp_path / "home")
    # SHA-256 captured with the holdings renderer from base 1f85534d.
    manifest["display_sha256"] = (
        "0073081017dd1612b9ddf8e820bff0c4d43764d958c61caa424e9529c1970544"
    )
    display = verified_display(root, info, manifest=manifest)
    assert b"+US$1.00" in display
    assert hashlib.sha256(display).hexdigest() == manifest["display_sha256"]


def test_round1_f5_explicit_products_distinguish_same_symbol_and_day(tmp_path):
    home = tmp_path / "home"
    at = D + "T09:05:00+08:00"
    spot = settled("EXCOINUSDT", market="CRYPTO", product="crypto", return_rate="0.10")
    perp = spot | {"product": "perpetual", "return_rate": "-0.05"}
    receipts = record(home, {"action": "batch", "items": [spot, perp]}, now=at)
    assert len({item["round_id"] for item in receipts["items"]}) == 2
    for product in ("perpetual", None, "other"):
        facts = perp | {"return_rate": "-0.10"}
        if product is None:
            del facts["product"]
        else:
            facts["product"] = product
        refused = cli(home, "record", body=operator(home, facts), now=at)
        assert refused.returncode == 1 and "possible replay" in refused.stderr
    assert len(status(home)["rounds"]) == 2


@pytest.mark.parametrize("boundary", ["cli", "python"])
def test_round1_f6_unquoted_decimals_are_rejected(tmp_path, boundary):
    from trend_v3.manual_trade import record as record_event

    home = tmp_path / "home"
    at = D + "T09:05:00+08:00"
    fill = stock_trade(quantity="0.30000000000000000001")
    body = operator(home, {"action": "batch", "items": [fill]})
    if boundary == "cli":
        raw = json.dumps(body).replace(
            '"0.30000000000000000001"', "0.30000000000000000001",
        )
        rejected = cli(home, "record", raw=raw, now=at)
        assert rejected.returncode == 1 and "quoted strings" in rejected.stderr
    else:
        floated = body | {"items": [fill | {"quantity": 0.3}]}
        with pytest.raises(ValueError, match="quoted strings"):
            record_event(rooted(home), home, floated, datetime.fromisoformat(at))
    first = answer(cli(home, "record", body=body, now=at))
    assert answer(cli(home, "record", body=body, now=at)) == first
    changed = body | {"items": [fill | {"quantity": "0.30000000000000000002"}]}
    refused = cli(home, "record", body=changed, now=at)
    assert refused.returncode == 1 and "already recorded" in refused.stderr
    assert status(home)["positions"][0]["quantity"] == "0.30000000000000000001"


def test_round1_f7_legacy_import_remains_bound_to_operator_message(tmp_path):
    home = tmp_path / "home"
    at = NEXT + "T09:05:00+08:00"
    legacy = private_json(
        tmp_path / "legacy.json",
        json.loads((SERVICE / "tests/fixtures/manual-trade-legacy.json").read_bytes()),
    )
    batch = operator(home, {
        "action": "batch", "items": [settled("EXOTHER", outcome="win")],
    })
    authorization = {"source": batch["source"]}
    original = answer(cli(
        home, "import-legacy", str(legacy), body=authorization, now=at,
    ))
    reused = cli(home, "record", body=batch, now=at)
    assert reused.returncode == 1 and "already recorded" in reused.stderr
    assert answer(cli(
        home, "import-legacy", str(legacy), body=authorization, now=at,
    )) == original

    # A different operator message may repeat the same facts through record.
    repeated = operator(home, trade(signal="温转热"))
    assert answer(cli(home, "record", body=repeated, now=at)) == original
    assert answer(cli(home, "record", body=repeated, now=at)) == original

    other = operator(home, {
        "action": "batch", "items": [settled("EXBATCH", outcome="win")],
    })
    answer(cli(home, "record", body=other, now=at))
    blocked = cli(
        home, "import-legacy", str(legacy), body={"source": other["source"]}, now=at,
    )
    assert blocked.returncode == 1 and "already recorded" in blocked.stderr
    assert len(status(home, NEXT)["rounds"]) == 2


@pytest.mark.parametrize("field", ["group", "discipline"])
def test_round1_f8_correction_cannot_clear_settled_attribution(tmp_path, field):
    home = tmp_path / "home"
    path, _, _, _, _ = edition(home, D)
    at = D + "T09:05:00+08:00"
    opened = record(home, stock_trade(), now=at)
    record(home, stock_trade(action="close_all", return_rate="0.10"), now=at)
    correction = operator(home, {
        "action": "correct", "target_event": opened["event_id"],
        "changes": {field: None},
    })
    blocked = cli(home, "record", body=correction, now=at)
    assert blocked.returncode == 1 and field in blocked.stderr
    assert paper_statistics(home, path, at)["manual_samples"] == 1


@pytest.mark.parametrize("case", ["relabel", "opening-default", "fill-unknown"])
def test_round1_f9_result_preserves_or_completes_currency(tmp_path, case):
    home = tmp_path / "home"
    at = D + "T09:05:00+08:00"
    if case == "opening-default":
        first = record(home, stock_trade(), now=at)
        record(home, stock_trade(action="close_all"), now=at)
    elif case == "relabel":
        first = record(home, settled("EXSTK", market="US", pnl="10"), now=at)
    else:
        first = record(home, settled("EXUNKNOWN", outcome="win"), now=at)
    result = {"action": "result", "round_id": first["round_id"]}
    if case == "relabel":
        blocked = cli(home, "record", body=operator(home, result | {"currency": "JPY"}),
                      now=at)
        assert blocked.returncode == 1 and "currency must match" in blocked.stderr
        assert status(home)["rounds"][0]["currency"] == "USD"
    else:
        currency = "USD" if case == "opening-default" else "USDT"
        record(home, result | {"currency": currency, "pnl": "50"}, now=at)
        row = status(home)["rounds"][0]
        assert (row["currency"], row["net_pnl"]) == (currency, "50")


@pytest.mark.parametrize("action", ["close_all", "result", "correct"])
def test_round1_f10_group_is_canonical_in_settlement_and_correction(tmp_path, action):
    home = tmp_path / "home"
    path, _, _, _, _ = edition(home, D)
    at = D + "T09:05:00+08:00"
    padded = f" {GROUP} "
    first = record(
        home, stock_trade(group=GROUP if action == "correct" else None), now=at,
    )
    close = stock_trade(action="close_all", group=None)
    if action == "close_all":
        record(home, close | {"group": padded, "return_rate": "0.10"}, now=at)
    elif action == "result":
        record(home, close, now=at)
        record(home, {
            "action": "result", "round_id": first["round_id"],
            "group": padded, "return_rate": "0.10",
        }, now=at)
    else:
        record(home, close | {"return_rate": "0.10"}, now=at)
        record(home, {
            "action": "correct", "target_event": first["event_id"],
            "changes": {"group": padded},
        }, now=at)
    assert status(home)["rounds"][0]["group"] == GROUP
    assert paper_statistics(home, path, at)["manual_samples"] == 1


@pytest.mark.parametrize("market", [None, "US"], ids=["implicit", "redundant"])
def test_round2_r1_prefixed_direct_round_cannot_bypass_fill_replay(tmp_path, market):
    home = tmp_path / "home"
    at = D + "T09:06:00+08:00"
    opened = record(home, stock_trade(), now=at)
    record(home, stock_trade(action="close_all", return_rate="0.10"), now=at)
    direct = settled("US.EXSTK", market=market, product="stock", return_rate="0.10")
    rejected = cli(home, "record", body=operator(home, direct), now=at)
    assert rejected.returncode == 1 and "possible replay" in rejected.stderr
    assert len(status(home)["rounds"]) == 1
    confirmed = record(home, direct | {"distinct_fill": True}, now=at)
    assert confirmed["round_id"] != opened["round_id"]
    row = status(home)["rounds"][1]
    assert (row.get("market"), row["contract"]) == (market, "US.EXSTK")


def test_round2_r1_prefixed_direct_round_overlaps_overnight_automatic(tmp_path):
    home = tmp_path / "home"
    path = automatic_close(home, NEXT)
    at = NEXT + "T09:06:00+08:00"
    record(home, settled(
        "US.EXSTK", trade_day=NEXT, direction="long", product="stock",
        return_rate="0.10",
    ), now=at)
    stats = paper_statistics(home, path, at)
    assert stats["manual_snapshot"]["rounds"][0]["overlap_pending"]
    assert stats["manual_samples"] == 0

    record(home, settled(
        "EXCH.EXSTK", trade_day=NEXT, direction="long", product="stock",
        return_rate="0.10",
    ), now=at)
    stats = paper_statistics(home, path, at)
    assert not stats["manual_snapshot"]["rounds"][1]["overlap_pending"]
    assert stats["manual_samples"] == 1


@pytest.mark.parametrize(
    "order", ["direct-last", "close-all-last", "result-last"],
)
def test_round2_r2_replay_guard_is_symmetric_and_preserves_enrichment(tmp_path, order):
    home = tmp_path / "home"
    path, _, _, _, _ = edition(home, D)
    at = D + "T09:06:00+08:00"
    direct = settled("EXSTK", market="US", product="stock", return_rate="0.10")
    closing = stock_trade(action="close_all", return_rate="0.10")
    if order == "close-all-last":
        record(home, direct, now=at)
    opened = record(home, stock_trade(), now=at)
    rid = opened["round_id"]
    if order == "direct-last":
        record(home, closing, now=at)
        second = direct
    elif order == "close-all-last":
        second = closing
    else:
        record(home, stock_trade(action="close_all"), now=at)
        record(home, direct, now=at)
        second = {"action": "result", "round_id": rid, "return_rate": "0.10"}
    attempt = cli(home, "record", body=operator(home, second), now=at)
    assert attempt.returncode == 1 and "possible replay" in attempt.stderr
    assert paper_statistics(home, path, at)["manual_samples"] == 1
    explicit = operator(home, second | {"distinct_fill": True})
    first = answer(cli(home, "record", body=explicit, now=at))
    assert answer(cli(home, "record", body=explicit, now=at)) == first
    assert paper_statistics(home, path, at)["manual_samples"] == 2

    record(home, {
        "action": "result", "round_id": rid, "pnl": "10", "return_base": "100",
    }, now=at)
    assert paper_statistics(home, path, at)["metrics"][GROUP][:4] == (
        2, 2, "100.00%", "10.00%",
    )


@pytest.mark.parametrize("order", ["direct-last", "close-all-last", "result-last"])
def test_round2_r2_exact_different_settlement_times_remain_distinct(tmp_path, order):
    home = tmp_path / "home"
    path, _, _, _, _ = edition(home, D)
    at = D + "T09:06:00+08:00"
    close = stock_trade(action="close_all", trade_at=D + "T08:55:00+08:00")
    opened = record(home, stock_trade(quantity=2), now=at)
    earlier = D + "T08:54:00+08:00"
    record(home, stock_trade(action="close", trade_at=earlier), now=at)
    if order == "direct-last":
        record(home, close | {"return_rate": "0.10"}, now=at)
    elif order == "result-last":
        record(home, close, now=at)
    record(home, settled(
        "EXSTK", market="US", product="stock", return_rate="0.10",
        trade_at=earlier,
    ), now=at)
    if order == "close-all-last":
        record(home, close | {"return_rate": "0.10"}, now=at)
    elif order == "result-last":
        record(home, {
            "action": "result", "round_id": opened["round_id"], "return_rate": "0.10",
        }, now=at)
    assert paper_statistics(home, path, at)["manual_samples"] == 2


@pytest.mark.parametrize("shape", ["original", "v1"])
def test_round2_r3_legacy_numeric_price_preserves_receipt(tmp_path, shape):
    home = tmp_path / "home"
    at = "2026-11-05T11:30:00+08:00"
    if shape == "original":
        fixture = SERVICE / "tests/fixtures/manual-trade-legacy-original.json"
        body = json.loads(fixture.read_bytes()) | {
            "opening_price": "33.25", "market": "CN",
        }
    else:
        fixture = SERVICE / "tests/fixtures/manual-trade-legacy.json"
        body = json.loads(fixture.read_bytes())
        body["fill"]["price"] = "33.25"
    quoted = private_json(tmp_path / "quoted.json", body)
    numeric = tmp_path / "numeric.json"
    numeric.write_bytes(quoted.read_bytes().replace(b'"33.25"', b"33.25"))
    numeric.chmod(0o600)
    origin = {"source": operator(home, {}, message="请导入已核对的虚构成交")["source"]}
    first, retried, by_text = [
        answer(cli(home, "import-legacy", str(path), body=origin, now=at))
        for path in (numeric, numeric, quoted)
    ]
    assert first == retried == by_text
    journal = status(home, "2026-11-05")
    assert len(journal["fills"]) == 1
    assert journal["fills"][0]["price"] == "33.25"


def restore_historical_fill(home, opening, **historical_fields):
    """Set up the exact event shape that earlier recorders retained."""
    import sqlite3
    from contextlib import closing

    journal = rooted(home) / "manual-paper/trades.sqlite3"
    with closing(sqlite3.connect(journal)) as db, db:
        (raw,) = db.execute(
            "SELECT body FROM events WHERE event_id=?", (opening["event_id"],),
        ).fetchone()
        historical = json.loads(raw) | historical_fields
        request = {key: value for key, value in historical.items()
                   if key not in {"event_id", "round_id", "origin"}}
        digest = hashlib.sha256(
            json.dumps(request, ensure_ascii=False, sort_keys=True).encode(),
        ).hexdigest()
        db.execute(
            "UPDATE events SET body=?, fingerprint=? WHERE event_id=?",
            (json.dumps(historical, ensure_ascii=False, sort_keys=True),
             digest, opening["event_id"]),
        )


@pytest.mark.parametrize("action", ["close_all", "result"])
def test_round2_r4_new_settlement_canonicalizes_historical_group(tmp_path, action):
    home = tmp_path / "home"
    at = D + "T09:06:00+08:00"
    path, _, _, _, _ = edition(home, D)
    request = operator(home, trade(group=f" {GROUP} ", discipline="v1"))
    opening = answer(cli(home, "record", body=request, now=at))
    restore_historical_fill(home, opening, group=request["group"])
    assert answer(cli(home, "record", body=request, now=at)) == opening
    if action == "close_all":
        record(home, trade(action="close_all", return_rate="0.10"), now=at)
    else:
        record(home, trade(action="close_all"), now=at)
        record(home, {
            "action": "result", "round_id": opening["round_id"], "return_rate": "0.10",
        }, now=at)
    journal = status(home)
    assert journal["fills"][0]["group"] == f" {GROUP} "
    assert journal["rounds"][0]["group"] == GROUP
    assert paper_statistics(home, path, at)["manual_samples"] == 1


@pytest.mark.parametrize("order", ["direct-last", "result-last", "close-all-last"])
@pytest.mark.parametrize(
    "first_close_timed", [True, False], ids=["backfill", "unknown"],
)
def test_round3_r1_effective_close_uses_latest_trade_time(
    tmp_path, order, first_close_timed,
):
    home = tmp_path / "home"
    path, _, _, _, _ = edition(home, D)
    final_time = D + "T10:00:00+08:00"
    earlier_time = D + "T09:30:00+08:00"
    at = D + "T10:10:00+08:00"
    opening = record(
        home, stock_trade(quantity=2, trade_at=D + "T09:00:00+08:00"), now=at,
    )
    record(home, stock_trade(
        action="close", trade_at=final_time if first_close_timed else None,
    ), now=at)
    if order != "close-all-last":
        record(home, stock_trade(
            action="close", trade_at=earlier_time, distinct_fill=not first_close_timed,
        ), now=at)
    direct = settled(
        "EXSTK", market="US", product="stock", trade_at=final_time, return_rate="0.10",
    )
    result = {
        "action": "result", "round_id": opening["round_id"], "return_rate": "0.10",
    }
    if order == "direct-last":
        first, second = result, direct
    elif order == "result-last":
        first, second = direct, result
    else:
        first, second = direct, stock_trade(
            action="close_all", trade_at=earlier_time, return_rate="0.10",
        )
    record(home, first, now=at)
    blocked = cli(home, "record", body=operator(home, second), now=at)
    assert blocked.returncode == 1 and "possible replay" in blocked.stderr
    assert paper_statistics(home, path, at)["manual_samples"] == 1
    record(home, second | {"distinct_fill": True}, now=at)
    assert paper_statistics(home, path, at)["manual_samples"] == 2


@pytest.mark.parametrize(
    ("security", "alias", "market", "product"), [
        ("699999", "SH.699999", None, "stock"),
        ("699999", "699999.SH", "CN", "stock"),
        ("699999", "699999.SH", None, "stock"),
        ("099999", "SZ.099999", None, "stock"),
        ("099999", "CN.099999", None, "stock"),
        ("EX2703", "CN.EX2703", None, "future"),
    ],
)
def test_round3_r2_a_share_exchange_alias_cannot_duplicate_settlement(
    tmp_path, security, alias, market, product,
):
    home = tmp_path / "home"
    at = D + "T09:06:00+08:00"
    fill = (stock_trade(contract=security, market="CN") if product == "stock"
            else trade(group=GROUP, discipline="v1"))
    opened = record(home, fill, now=at)
    record(home, fill | {"action": "close_all", "return_rate": "0.10"}, now=at)
    direct = settled(alias, market=market, product=product, return_rate="0.10")
    blocked = cli(home, "record", body=operator(home, direct), now=at)
    assert blocked.returncode == 1 and "possible replay" in blocked.stderr
    assert len(status(home)["rounds"]) == 1
    distinct = record(home, direct | {"distinct_fill": True}, now=at)
    assert distinct["round_id"] != opened["round_id"]
    assert status(home)["rounds"][1]["contract"] == alias


def test_round3_r3_exact_legacy_alias_recovers_base_prices_fees_and_group(tmp_path):
    home = tmp_path / "home"
    at = "2026-11-05T11:30:00+08:00"
    fixture = SERVICE / "tests/fixtures/manual-trade-legacy.json"
    body = json.loads(fixture.read_bytes())
    padded = f" {GROUP} "
    body["fill"].update(price=33.250, fees=1.50, group=padded)
    path = private_json(tmp_path / "legacy.json", body)
    path.write_bytes(
        path.read_bytes().replace(b"33.25", b"33.250").replace(b"1.5", b"1.50"),
    )
    original = operator(home, {}, message="确认导入旧的虚构期货开仓")
    origin = {"source": original["source"]}
    receipt = answer(cli(home, "import-legacy", str(path), body=origin, now=at))
    [fresh] = status(home, "2026-11-05")["fills"]
    assert (fresh["price"], fresh["fees"]) == ("33.250", "1.50")
    restore_historical_fill(home, receipt, price="33.25", fees="1.5", group=padded)
    assert answer(cli(home, "import-legacy", str(path), body=origin, now=at)) == receipt
    journal = status(home, "2026-11-05")
    [opening] = journal["fills"]
    assert (opening["price"], opening["fees"], opening["group"]) == (
        "33.25", "1.5", padded,
    )

    # A different file with changed facts must fail even with the original source.
    changed = tmp_path / "changed-legacy.json"
    changed.write_bytes(path.read_bytes().replace(b"1.50", b"2.50"))
    changed.chmod(0o600)
    refused = cli(home, "import-legacy", str(changed), body=origin, now=at)
    assert refused.returncode == 1 and "already recorded" in refused.stderr


@pytest.mark.parametrize("shape,field", [
    ("v1", "source"), ("v1", "record"), ("v1", "signal"), ("v1", "group"),
    ("original", "source"), ("original", "instrument"),
])
def test_round3_r4_legacy_schema_rejects_numeric_text_fields(tmp_path, shape, field):
    home = tmp_path / "home"
    at = "2026-11-05T11:30:00+08:00"
    name = "manual-trade-legacy-original.json" if shape == "original" else (
        "manual-trade-legacy.json"
    )
    body = json.loads((SERVICE / "tests/fixtures" / name).read_bytes())
    if shape == "original":
        body.update(market="CN", opening_price=33.25)
    else:
        body["fill"].update(price=33.25, fees=1.50)
    target = body["fill"] if field in ("signal", "group") else body
    target[field] = 123.5
    malformed = private_json(tmp_path / "legacy.json", body)
    origin = {"source": operator(home, {}, message="确认导入虚构成交")["source"]}
    blocked = cli(home, "import-legacy", str(malformed), body=origin, now=at)
    assert blocked.returncode == 1
    assert status(home, "2026-11-05")["rounds"] == []


@pytest.mark.parametrize(
    "order", ["direct-last", "close-all-last", "result-last", "two-direct"],
)
def test_round3_r5_unknown_market_cannot_bypass_settlement_replay(tmp_path, order):
    home = tmp_path / "home"
    at = D + "T09:06:00+08:00"
    unknown = settled("EXSTK", product="stock", return_rate="0.10")
    closing = stock_trade(action="close_all", return_rate="0.10")
    if order == "two-direct":
        record(home, unknown | {"market": "US"}, now=at)
        later = unknown
    else:
        opening = record(home, stock_trade(), now=at)
        if order == "direct-last":
            record(home, closing, now=at)
            later = unknown
        else:
            if order == "result-last":
                record(home, stock_trade(action="close_all"), now=at)
            record(home, unknown, now=at)
            later = closing if order == "close-all-last" else {
                "action": "result", "round_id": opening["round_id"],
                "return_rate": "0.10",
            }
    blocked = cli(home, "record", body=operator(home, later), now=at)
    assert blocked.returncode == 1 and "possible replay" in blocked.stderr
    record(home, later | {"distinct_fill": True}, now=at)
    journal = status(home)
    assert len(journal["rounds"]) == 2
    assert sum("market" not in row for row in journal["rounds"]) == 1


def test_round3_r5_distinct_explicit_markets_share_a_symbol(tmp_path):
    home = tmp_path / "home"
    first = settled("EXSTK", market="US", product="stock", return_rate="0.10")
    second = first | {"market": "HK"}
    receipts = record(home, {"action": "batch", "items": [first, second]},
                      now=D + "T09:06:00+08:00")
    assert len({row["round_id"] for row in receipts["items"]}) == 2
    assert {row["market"] for row in status(home)["rounds"]} == {"US", "HK"}


@pytest.mark.parametrize("proof", ["holding", "settlement"])
@pytest.mark.parametrize("market", [None, "HK"], ids=["unknown-market", "other-market"])
def test_round4_r1_unknown_market_overlaps_automatic_stock_only_when_compatible(
    tmp_path, market, proof,
):
    from trend_v3.paper_store import transaction

    home = tmp_path / "home"
    at = D + "T09:25:00+08:00"
    if proof == "settlement":
        path = automatic_close(home, D)
    else:
        path, _, _, _, _ = edition(home, D)
        database = rooted(home) / "reports/_evidence/.paper-entry/state.sqlite3"
        database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        position = {
            "code": "US.EXSTK", "market": "US", "product": "stock", "currency": "USD",
            "quantity": "10", "average_entry": "5", "attribution_verified": True,
            "as_of": at,
        }
        with transaction(database) as store:
            store.execute(
                "INSERT INTO position_history VALUES (?, ?, ?)",
                (position["code"], at, json.dumps(position)),
            )

    record(home, settled(
        "EXSTK", market=market, product="stock", direction="long", return_rate="0.10",
    ), now=at)
    stats = paper_statistics(home, path, at)
    assert stats["manual_snapshot"]["rounds"][0]["overlap_pending"] is (market is None)
    assert stats["manual_samples"] == (0 if market is None else 1)
    assert status(home)["rounds"][0].get("market") == market


CRYPTO_ALIASES = [
    ("CRYPTO", "CC.EXCOIN"), (None, "CC.EXCOIN"),
    ("CC", "EXCOIN"), ("CC", "CC.EXCOIN"),
]


@pytest.mark.parametrize(("market", "symbol"), CRYPTO_ALIASES)
def test_round4_r2_crypto_aliases_cannot_duplicate_manual_round(
    tmp_path, market, symbol,
):
    home = tmp_path / "home"
    at = D + "T09:25:00+08:00"
    path, _, _, _, _ = edition(home, D)
    trade = {"product": "crypto", "direction": "long", "return_rate": "0.10"}
    first = record(home, settled("EXCOIN", market="CRYPTO", **trade), now=at)
    alias = settled(symbol, market=market, **trade)
    blocked = cli(home, "record", body=operator(home, alias), now=at)
    assert blocked.returncode == 1 and "possible replay" in blocked.stderr
    assert paper_statistics(home, path, at)["manual_samples"] == 1
    confirmed = record(home, alias | {"distinct_fill": True}, now=at)
    assert confirmed["round_id"] != first["round_id"]
    [_, row] = status(home)["rounds"]
    assert (row.get("market"), row["contract"]) == (market, symbol)
    assert paper_statistics(home, path, at)["manual_samples"] == 2


@pytest.mark.parametrize(("market", "symbol"), [("CRYPTO", "EXCOIN"), *CRYPTO_ALIASES])
def test_round4_r2_crypto_aliases_overlap_automatic_crypto(tmp_path, market, symbol):
    home = tmp_path / "home"
    path = automatic_close(home, D, code="CC.EXCOIN")
    at = D + "T09:25:00+08:00"
    record(home, settled(
        symbol, market=market, product="crypto", direction="long", return_rate="0.10",
    ), now=at)
    stats = paper_statistics(home, path, at)
    assert stats["manual_snapshot"]["rounds"][0]["overlap_pending"]
    assert stats["manual_samples"] == 0


@pytest.mark.parametrize("shape", ["original", "v1"])
def test_round4_r3_exact_legacy_file_reuses_float_rounded_receipt(tmp_path, shape):
    home = tmp_path / "home"
    at = "2026-11-05T11:30:00+08:00"
    price = "33.1234567890123456"
    fees = "1.234567890123456789"
    if shape == "original":
        fixture = SERVICE / "tests/fixtures/manual-trade-legacy-original.json"
        body = json.loads(fixture.read_bytes()) | {
            "market": "CN", "opening_price": price,
        }
    else:
        fixture = SERVICE / "tests/fixtures/manual-trade-legacy.json"
        body = json.loads(fixture.read_bytes())
        body["fill"].update(price=price, fees=fees)
    path = private_json(tmp_path / "legacy.json", body)
    raw = path.read_bytes()
    for number in (price, fees):
        raw = raw.replace(f'"{number}"'.encode(), number.encode())
    path.write_bytes(raw)
    source = operator(home, {}, message="确认导入虚构期货成交")["source"]
    authorization = {"source": source}
    original = answer(cli(home, "import-legacy", str(path), body=authorization, now=at))
    # Independent expected values from the original float-to-decimal import path.
    historical = {"price": "33.123456789012344"}
    if shape == "v1":
        historical["fees"] = "1.2345678901234567"
    restore_historical_fill(home, original, **historical)
    retry = cli(home, "import-legacy", str(path), body=authorization, now=at)
    assert answer(retry) == original
    [saved] = status(home, "2026-11-05")["fills"]
    assert {key: saved[key] for key in historical} == historical

    # Both prices round to the same old float. A changed file cannot use that replay.
    changed = tmp_path / "changed.json"
    changed.write_bytes(raw.replace(price.encode(), b"33.1234567890123457"))
    changed.chmod(0o600)
    refused = cli(home, "import-legacy", str(changed), body=authorization, now=at)
    assert refused.returncode == 1 and "already recorded" in refused.stderr
    assert len(status(home, "2026-11-05")["fills"]) == 1


def installed_pin(home, pin):
    path = home / ".config/trend-animals/daily_release.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'PIN = "{pin}"\nraise RuntimeError("must never execute")\n')
    path.chmod(0o644)
    return path


@pytest.mark.parametrize("pin", [RELEASE, "6" * 40])
def test_context_uses_verified_today_report_without_writing_ledger(tmp_path, pin):
    home = tmp_path / "home"
    _, _, _, cutoff, _ = edition(home, D, rule="v3.3")
    installed_pin(home, pin)
    now = D + "T01:10:00+00:00"
    context = answer(cli(home, "context", now=now))
    assert context == {
        "report_day": D,
        "as_of": now,
        "board_groups": [GROUP, "Unrelated"],
        "board_source_day": D,
        "board_revision": "v01",
        "active_discipline": "v3.3",
        "discipline_source": "today_report",
        "pin": pin,
        "today_report": {
            "exists": True, "verified": True, "revision": "v01",
            "release": RELEASE, "cutoff": cutoff.isoformat(),
            "discipline": "v3.3", "matches_pin": pin == RELEASE,
        },
    }
    assert not (rooted(home) / "manual-paper").exists()
    midnight = D + "T00:10:00+08:00"
    utc_prior_day = datetime.fromisoformat(midnight).astimezone(UTC).isoformat()
    assert answer(cli(home, "context", now=utc_prior_day))["report_day"] == D
    assert not (rooted(home) / "manual-paper").exists()


@pytest.mark.parametrize(
    "today", ["missing", "partial", "partial-with-earlier-revision"],
)
def test_context_falls_back_to_complete_board_and_preserves_discipline(tmp_path, today):
    home = tmp_path / "home"
    edition(home, D, rule="v3.1")
    pin = "6" * 40
    installed_pin(home, pin)
    pinned_discipline = home / ".config/trend-animals/skill-releases" / pin / "纪律.md"
    pinned_discipline.parent.mkdir(parents=True)
    pinned_discipline.write_text("# 趋势交易纪律 v3.3\n")
    if today == "partial-with-earlier-revision":
        edition(home, NEXT, release=pin, rule="v3.3")
    if today != "missing":
        edition(
            home, NEXT, revision="v02", release="7" * 40, rule="v3.2", complete=False,
        )
    ctx = answer(cli(home, "context", NEXT, now=NEXT + "T09:30:00+08:00"))
    assert ctx["board_groups"] == [GROUP, "Unrelated"]
    assert ctx["board_revision"] == "v01"
    assert ctx["board_source_day"] == (
        NEXT if today == "partial-with-earlier-revision" else D
    )
    assert ctx["today_report"]["exists"] == (today != "missing")
    assert (ctx["active_discipline"], ctx["discipline_source"]) == (
        ("v3.3", "pinned_release") if today == "missing" else ("v3.2", "today_report")
    )


def test_context_historical_cutoff_excludes_future_revision_and_pin_discipline(
    tmp_path,
):
    from trend_v3.manual_trade import read_context

    home = tmp_path / "home"
    edition(home, D, rule="v3.1")
    future = datetime.fromisoformat(NEXT + "T10:00:00+08:00")
    pin = "6" * 40
    edition(home, NEXT, revision="v02", cutoff=future, release=pin, rule="v3.3")
    pin_path = installed_pin(home, pin)
    cutoff = NEXT + "T08:59:00+08:00"
    ctx = answer(cli(home, "context", NEXT, "--as-of", cutoff, now=future.isoformat()))
    assert not ctx["today_report"]["exists"]
    assert (ctx["board_source_day"], ctx["board_revision"]) == (D, "v01")
    assert ctx["pin"] == pin
    assert ctx["active_discipline"] == "v3.3"

    # On an earlier report day the current pin cannot supply a historical rule.
    date = "2026-11-05"
    edition(home, date, rule="v3.1")
    historical = read_context(rooted(home), "2026-11-06", datetime.fromisoformat(
        "2026-11-07T09:00:00+08:00"
    ))
    assert historical["pin"] == pin
    assert historical["active_discipline"] == "v3.1"
    assert historical["discipline_source"] == "prior_report"

    pin_path.chmod(0o664)
    ctx = answer(cli(home, "context", NEXT, "--as-of", cutoff, now=future.isoformat()))
    assert ctx["pin"] is None
    assert ctx["active_discipline"] == "v3.1"
    assert ctx["discipline_source"] == "prior_report"


@pytest.mark.parametrize(
    "damage", ["projection", "pointer", "verification", "no-board"],
)
def test_context_fails_closed_without_trusted_today_evidence(tmp_path, damage):
    home = tmp_path / "home"
    if damage != "no-board":
        edition(home, D, rule="v3.1")
        edition(home, NEXT, rule="v3.1")
        path, _, _, _, _ = edition(
            home, NEXT, revision="v02", release="6" * 40, rule="v3.3",
        )
        if damage == "projection":
            path.write_text("{}")
        elif damage == "pointer":
            private_json(path.parent.parent / "latest-revision.json", {
                "report_date": NEXT, "revision": "v01",
            })
        else:
            (path.parent / "report-verification.json").write_text("{")
        installed_pin(home, "6" * 40)
    ctx = answer(cli(home, "context", NEXT, now=NEXT + "T09:30:00+08:00"))
    assert ctx["today_report"]["exists"] == (damage != "no-board")
    assert ctx["today_report"]["revision"] == ("v02" if damage != "no-board" else None)
    assert not ctx["today_report"]["verified"]
    assert ctx["board_groups"] == []
    assert ctx["board_source_day"] is ctx["board_revision"] is None
    assert ctx["active_discipline"] is ctx["discipline_source"] is None


def test_context_does_not_replace_today_unbound_discipline(tmp_path):
    home = tmp_path / "home"
    edition(home, D, rule="v3.1")
    edition(home, NEXT, release="6" * 40, rule=None)
    installed_pin(home, RELEASE)
    ctx = answer(cli(home, "context", NEXT, now=NEXT + "T09:30:00+08:00"))
    assert ctx["today_report"]["verified"]
    assert ctx["today_report"]["discipline"] is None
    assert ctx["board_source_day"] == NEXT
    assert ctx["active_discipline"] is ctx["discipline_source"] is None


@pytest.mark.parametrize(("invalid", "error"), [
    (
        {"group": "FakeGroup"},
        f"group 'FakeGroup' is not in verified board_groups: {GROUP}",
    ),
    ({"discipline": "v1"}, "discipline 'v1' does not match active_discipline 'v3.3'"),
])
def test_strict_record_validates_labels_and_keeps_opt_out(tmp_path, invalid, error):
    home = tmp_path / "home"
    edition(home, D, rule="v3.3")
    at = D + "T09:30:00+08:00"
    valid = settled(outcome="win", group=f" {GROUP} ", discipline="v3.3")
    body = operator(home, valid | invalid)
    denied = cli(home, "record", "--strict-context", body=body, now=at)
    assert denied.returncode == 1 and error in denied.stderr
    assert status(home)["event_ids"] == []
    legacy = answer(cli(home, "record", body=body, now=at))
    valid["symbol"] = "EXPERPUSDC"
    accepted = answer(cli(
        home, "record", "--strict-context", body=operator(home, valid), now=at,
    ))
    assert status(home)["event_ids"] == [legacy["event_id"], accepted["event_id"]]


@pytest.mark.parametrize("context_missing", ["board_groups", "active_discipline"])
def test_strict_record_requires_verified_context(tmp_path, context_missing):
    from trend_v3.manual_trade import record as record_manual

    home = tmp_path / "home"
    if context_missing == "active_discipline":
        edition(home, D, rule=None)
    body = operator(home, settled(outcome="win"))
    error = rf"strict context requires .*{context_missing}"
    with pytest.raises(ValueError, match=error):
        record_manual(
            rooted(home), home, body, datetime.fromisoformat(D + "T09:30:00+08:00"),
            strict_context=True,
        )
    assert status(home)["state"] == "missing"


@pytest.mark.parametrize(("invalid", "field"), [
    ({"group": "FakeGroup"}, "board_groups"),
    ({"discipline": "v1"}, "active_discipline"),
])
def test_strict_record_batch_rolls_back_all_items_and_original_message(
    tmp_path, invalid, field,
):
    import sqlite3
    from contextlib import closing

    from trend_v3.manual_trade import record as record_manual

    home = tmp_path / "home"
    edition(home, D, rule="v3.3")
    at = datetime.fromisoformat(D + "T09:30:00+08:00")
    first = settled(outcome="win", discipline="v3.3")
    second = settled("EXPERPUSDC", outcome="loss", discipline="v3.3")
    body = operator(home, {"action": "batch", "items": [first, second | invalid]})
    with pytest.raises(ValueError, match=field):
        record_manual(rooted(home), home, body, at, strict_context=True)
    with closing(sqlite3.connect(rooted(home) / "manual-paper/trades.sqlite3")) as db:
        assert db.execute("SELECT COUNT(*) FROM events").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM batches").fetchone() == (0,)
    saved = record_manual(
        rooted(home), home, body | {"items": [first, second]}, at, strict_context=True,
    )
    assert status(home)["event_ids"] == [item["event_id"] for item in saved["items"]]


@pytest.mark.parametrize("action", ["result", "close_all"])
@pytest.mark.parametrize(("labels", "error"), [
    ({"group": "FakeGroup", "discipline": "v3.3"}, "verified board_groups"),
    ({"group": GROUP, "discipline": "v1"}, "active_discipline"),
])
def test_strict_record_rejects_inherited_settlement_labels(
    tmp_path, action, labels, error,
):
    home = tmp_path / "home"
    edition(home, D, rule="v3.3")
    at = D + "T09:30:00+08:00"
    opening = record(home, trade(**labels), now=at)
    if action == "result":
        record(home, trade(action="close_all"), now=at)
        settlement = {"action": action, "round_id": opening["round_id"]}
    else:
        settlement = trade(action=action)
    before = status(home)["event_ids"]
    denied = cli(home, "record", "--strict-context",
                 body=operator(home, settlement | {"return_rate": "0.10"}), now=at)
    assert denied.returncode == 1 and error in denied.stderr
    assert status(home)["event_ids"] == before


def test_strict_correction_repairs_earlier_round_attribution(tmp_path):
    home = tmp_path / "home"
    edition(home, D, rule="v3.3")
    at = D + "T09:30:00+08:00"
    first = record(
        home, settled(outcome="win", group="FakeGroup", discipline="v3.3"), now=at,
    )
    correction = {"action": "correct", "target_event": first["event_id"]}
    denied = cli(
        home, "record", "--strict-context", now=at,
        body=operator(home, correction | {"changes": {"signal": "温转热"}}),
    )
    assert denied.returncode == 1 and "FakeGroup" in denied.stderr
    answer(cli(
        home, "record", "--strict-context", now=at,
        body=operator(home, correction | {"changes": {"group": f" {GROUP} "}}),
    ))
    [corrected] = status(home)["rounds"]
    assert corrected["group"] == GROUP


def test_correct_closed_round_screenshot_amounts(tmp_path):
    home = tmp_path / "home"
    at = D + "T09:30:00+08:00"
    amounts = {"buy_total": "182.50", "sell_total": "200.00",
               "buy_average": "18.25", "sell_average": "20.00"}
    opening = record(home, trade(), now=at)
    closed = record(home, settled(outcome="win"), now=at)
    correct = {"action": "correct", "target_event": closed["event_id"]}
    for bad in ("0", "-1", None):
        denied = cli(home, "record", now=at, body=operator(
            home, correct | {"changes": {"buy_total": bad}},
        ))
        assert denied.returncode == 1 and "buy_total" in denied.stderr
    denied = cli(home, "record", now=at, body=operator(home, correct | {
        "target_event": opening["event_id"], "changes": amounts,
    }))
    assert denied.returncode == 1 and "requires a direct closed round" in denied.stderr
    record(home, correct | {"changes": amounts}, now=at)
    rounds = {row["round_id"]: row for row in status(home)["rounds"]}
    assert {key: rounds[closed["round_id"]][key] for key in amounts} == amounts
    assert not amounts.keys() & rounds[opening["round_id"]].keys()


def test_context_uses_highest_eligible_revision_before_future_pointer(tmp_path):
    home = tmp_path / "home"
    edition(home, D, rule="v3.1")
    unreadable, _, _, _, _ = edition(home, D, revision="v02", rule="v3.1")
    (unreadable.parent / "report-verification.json").write_text("{")
    future = datetime.fromisoformat(D + "T10:00:00+08:00")
    edition(home, D, revision="v03", cutoff=future, release="6" * 40, rule="v3.3")
    ctx = answer(cli(
        home, "context", D, "--as-of", D + "T09:30:00+08:00", now=future.isoformat(),
    ))
    assert ctx["today_report"]["verified"]
    assert ctx["today_report"]["revision"] == ctx["board_revision"] == "v01"
    assert ctx["active_discipline"] == "v3.1"


def test_context_verifies_prior_discipline_independently_of_board(tmp_path):
    home = tmp_path / "home"
    edition(home, D, rule="v3.1")
    path, _, info, _, _ = edition(home, NEXT, release="6" * 40, rule="v3.3")
    selection_path = path.with_name("selection-evidence.json")
    selection = json.loads(selection_path.read_bytes())
    selection["sources"] = {"parent_board": "board-acquisition.json"}
    selection["source_sha256"] = {"parent_board": "e" * 64}
    private_json(selection_path, selection)
    private_json(path.with_name("report-verification.json"), info | {
        "selection_sha256": hashlib.sha256(selection_path.read_bytes()).hexdigest(),
    })
    private_json(path.with_name("board-acquisition.json"), {"tampered": True})

    current = answer(cli(home, "context", NEXT, now=NEXT + "T09:30:00+08:00"))
    assert not current["today_report"]["verified"]
    assert current["today_report"]["discipline"] == "v3.3"
    assert current["active_discipline"] is None and current["board_groups"] == []

    prior = answer(cli(home, "context", "2026-11-05", now="2026-11-05T09:30:00+08:00"))
    assert prior["board_source_day"] == D
    assert prior["active_discipline"] == "v3.3"
    assert prior["discipline_source"] == "prior_report"


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize("later", ["missing", "changed"])
def test_strict_exact_retry_ignores_later_context(tmp_path, batch, later):
    home = tmp_path / "home"
    edition(home, D, rule="v3.3")
    item = settled(outcome="win", discipline="v3.3")
    body = operator(home, {"action": "batch", "items": [item]} if batch else item)
    receipt = answer(cli(home, "record", "--strict-context", body=body,
                         now=D + "T09:30:00+08:00"))
    if later == "changed":
        edition(home, NEXT, release="6" * 40, rule="v4")
    else:
        (rooted(home) / "reports").rename(home / "retained-reports")
    at = NEXT + "T09:30:00+08:00"
    assert answer(cli(home, "record", "--strict-context", body=body, now=at)) == receipt

    changed = item | {"outcome": "loss"}
    conflicting = body | ({"items": [changed]} if batch else changed)
    result = cli(home, "record", "--strict-context", body=conflicting, now=at)
    assert result.returncode == 1
    assert "original message already recorded with different facts" in result.stderr
    assert len(status(home, NEXT)["event_ids"]) == 1


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize(("labels", "error"), [
    ({"group": "OldGroup", "discipline": "v3.3"}, "verified board_groups"),
    ({"group": GROUP, "discipline": "v1"}, "active_discipline"),
    ({"group": GROUP, "discipline": "v3.3"}, None),
])
def test_strict_new_source_replay_checks_settled_round(tmp_path, batch, labels, error):
    import sqlite3
    from contextlib import closing

    home = tmp_path / "home"
    edition(home, D, rule="v3.3")
    at = D + "T09:30:00+08:00"
    opening = record(home, trade(**labels), now=at)
    record(home, trade(action="close_all"), now=at)
    result = {
        "action": "result", "round_id": opening["round_id"], "return_rate": "0.10",
    }
    receipt = record(home, result, now=at)
    sibling = settled(outcome="win", discipline="v3.3")
    body = operator(
        home, {"action": "batch", "items": [sibling, result]} if batch else result,
        message="重新报告虚构回合的收益率",
    )
    replay = cli(home, "record", "--strict-context", body=body, now=at)
    if error is None:
        response = answer(replay)
        assert (response["items"][1] if batch else response) == receipt
        (rooted(home) / "reports").rename(home / "retained-reports")
        assert answer(cli(home, "record", "--strict-context", body=body,
                          now=NEXT + "T09:30:00+08:00")) == response
    else:
        assert replay.returncode == 1 and error in replay.stderr
        journal = rooted(home) / "manual-paper/trades.sqlite3"
        with closing(sqlite3.connect(journal)) as db:
            assert db.execute("SELECT COUNT(*) FROM events").fetchone() == (3,)
            assert db.execute("SELECT COUNT(*) FROM batches").fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM source_replays").fetchone() == (0,)


def test_strict_missing_context_leaves_new_journal_absent(tmp_path):
    home = tmp_path / "home"
    body = operator(home, settled(outcome="win"))
    result = cli(
        home, "record", "--strict-context", body=body, now=D + "T09:30:00+08:00",
    )
    assert result.returncode == 1 and "verified board_groups" in result.stderr
    assert not (rooted(home) / "manual-paper/trades.sqlite3").exists()


@pytest.mark.parametrize(
    "shape", ["no-reader", "reader-only", "missing-latest", "future"],
)
def test_context_denies_dangling_latest_pointer(tmp_path, shape):
    home = tmp_path / "home"
    edition(home, D, rule="v3.1")
    day_dir = rooted(home) / "reports/_evidence" / NEXT
    day_dir.mkdir()
    if shape == "reader-only":
        (rooted(home) / "reports" / f"{NEXT}.html").write_text("Synthetic reader")
    if shape in {"missing-latest", "future"}:
        edition(home, NEXT, rule="v3.1")
    if shape == "future":
        future = datetime.fromisoformat(NEXT + "T10:00:00+08:00")
        edition(home, NEXT, revision="v02", cutoff=future, rule="v3.1")
    pointer_rev = {
        "no-reader": "v01", "reader-only": "v01",
        "missing-latest": "v02", "future": "v03",
    }[shape]
    private_json(day_dir / "latest-revision.json", {
        "report_date": NEXT, "revision": pointer_rev,
    })
    ctx = answer(cli(home, "context", NEXT, now=NEXT + "T09:30:00+08:00"))
    assert ctx["today_report"]["exists"] and not ctx["today_report"]["verified"]
    if shape in {"no-reader", "reader-only"}:
        assert ctx["today_report"]["revision"] == "v01"
    assert ctx["board_groups"] == [] and ctx["active_discipline"] is None


def test_context_rejects_inconsistent_frozen_cutoffs_today_and_prior(tmp_path):
    home = tmp_path / "home"
    path, _, info, _, _ = edition(home, D, rule="v3.3")
    private_json(path.with_name("report-verification.json"), info | {
        "cutoff": D + "T10:00:00+08:00",
    })
    today = answer(cli(home, "context", D, now=D + "T10:30:00+08:00"))
    assert today["today_report"]["exists"] and not today["today_report"]["verified"]
    assert today["board_groups"] == [] and today["active_discipline"] is None
    prior = answer(cli(home, "context", NEXT, now=NEXT + "T10:30:00+08:00"))
    assert not prior["today_report"]["exists"]
    assert prior["board_groups"] == [] and prior["active_discipline"] is None


@pytest.mark.parametrize("has_earlier_revision", [False, True])
def test_context_rejects_inconsistent_cutoff_before_claimed_future_time(
    tmp_path, has_earlier_revision,
):
    home = tmp_path / "home"
    edition(home, D, rule="v3.1")
    if has_earlier_revision:
        edition(home, NEXT, rule="v3.1")
    revision = "v02" if has_earlier_revision else "v01"
    path, _, info, _, _ = edition(home, NEXT, revision=revision, rule="v3.1")
    private_json(path.with_name("report-verification.json"), info | {
        "cutoff": NEXT + "T10:00:00+08:00",
    })
    ctx = answer(cli(home, "context", NEXT, now=NEXT + "T09:30:00+08:00"))
    assert ctx["today_report"]["exists"] and not ctx["today_report"]["verified"]
    assert ctx["today_report"]["revision"] == revision
    assert ctx["board_groups"] == []
    assert ctx["active_discipline"] is None
