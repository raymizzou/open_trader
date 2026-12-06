import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, redirect_stdout
from copy import deepcopy
from datetime import datetime, timedelta
from io import StringIO
from itertools import permutations
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

SERVICE = Path(__file__).resolve().parents[1]
PIN = "f" * 40
SPACE = "sp1234"


@pytest.fixture
def host(tmp_path, monkeypatch):
    home = tmp_path.resolve()
    root = home / ".local/share/trend-animals"
    config = home / ".config/trend-animals"
    state = config / "daily-state"
    state.mkdir(mode=0o700, parents=True)
    (config / "daily-report-sop.md").write_text(f"skill-releases/{PIN}/\n")
    codex = home / ".local/bin/codex"
    codex.parent.mkdir(parents=True)
    codex.touch(mode=0o700)
    tabs = []
    launches = {}
    creation_times = {}
    events = []
    actions = SimpleNamespace(
        tabs=tabs, launches=launches, events=events, status="done",
        focus="outside-tab", send_timeout=False, on_send=lambda: None,
        native_wakes=[], send_args=[],
    )

    def write_private(path, value):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.write_text(json.dumps(value))
        path.chmod(0o600)

    def record_launch(home, root, day, launch, tab, terminal, space, proof):
        receipt = dict(
            home=str(home), root=str(root), day=day, launch=launch, tab=tab["id"],
            terminal=terminal, space=space, name=tab["name"],
            created_ms=creation_times[terminal],
            argv=launches[terminal], cloud_identity=proof,
        )
        write_private(state / f"{day}.launch.json", receipt)

    monkeypatch.syspath_prepend(str(SERVICE / "host"))
    for name in ("daily_handoff", "daily_paper", "daily_sync"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    for name, module in {
        "daily_release": SimpleNamespace(PIN=PIN, SERVICE_ROOT=SERVICE, SPACE_ID=SPACE),
        "daily_lifecycle": SimpleNamespace(
            cleanup_old_tabs=lambda *_: None, record_launch=record_launch,
            atomic_json=write_private,
        ),
        "daily_support": SimpleNamespace(
            sync_allowed=lambda *_: False, SyncDenied=ValueError,
        ),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    spec = importlib.util.spec_from_file_location(
        "scheduled_daily_launcher", SERVICE / "host/run-daily.py",
    )
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)

    def external(argv, **_):
        exe, *args = map(str, argv)
        assert exe in {
            str(home / ".local/bin/herdr-app"), str(home / ".local/bin/hc"),
            "/usr/sbin/lsof",
        }, (exe, args)
        reply = {}
        if exe.endswith("/herdr-app"):
            if args == ["ls"]:
                reply = {"spaces": [dict(
                    id=SPACE, name="trend_v3", folder=str(root),
                    machine=None, tabs=tabs,
                )]}
            elif args == ["status"]:
                reply = {"tab": actions.focus}
            else:
                assert args[:2] == ["do", "tab.new"]
                request = json.loads(args[2])
                terminal = f"t{len(tabs) + 1}"
                tab_id = f"tab-{terminal}"
                day = request["name"].removeprefix("trend507-")
                end = datetime.fromisoformat(day + "T16:00:00+08:00")
                opens = end - timedelta(days=1)
                creation_times[terminal] = int(opens.timestamp() * 1000)
                tabs.append(dict(
                    id=tab_id, name=request["name"],
                    terminals=[{"terminal": terminal, "pane": f"pane-{terminal}"}],
                ))
                launches[terminal] = request["argv"]
                events.append((terminal, request["argv"][-1]))
                session = f"00000000-0000-0000-0000-{len(tabs):012d}"
                target = home / f".codex/sessions/rollout-{session}.jsonl"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("\n".join(json.dumps(value) for value in (
                    {"type": "session_meta", "payload": {
                        "id": session, "cwd": str(root),
                    }},
                    {"type": "response_item", "payload": {"role": "user", "content": [
                        {"text": request["argv"][-1]},
                    ]}},
                )))
                tabs[-1]["session_path"] = target
        elif exe.endswith("/hc"):
            if args[0] == "exec":
                assert args == [
                    "exec", "--timeout", "50", "--cwd", str(config), "--",
                    "/opt/homebrew/opt/python@3.12/libexec/bin/python3",
                    str(config / "run-daily.py"), "--native-host",
                ]
                output = StringIO()
                actions.native_wakes.append(launcher.datetime.now(launcher.TAIPEI))
                with monkeypatch.context() as nested, redirect_stdout(output):
                    nested.setattr(sys, "argv", args[-2:])
                    code = launcher.main()
                return subprocess.CompletedProcess(
                    argv, code, stdout=output.getvalue().encode(),
                )
            elif args[0] == "get":
                terminal = args[1]
                tab = next(
                    tab for tab in tabs if tab["terminals"][0]["terminal"] == terminal
                )
                reply = dict(
                    state="live", status={"app": "codex", "state": actions.status},
                    created_ms=creation_times[terminal], cwd=str(root),
                    argv=launches[terminal],
                    address=terminal, turn=len(events),
                    labels={"herdr.tab": tab["id"], "herdr.space": SPACE},
                    foreground={
                        "name": "codex", "cwd": str(root), "pid": int(terminal[1:]),
                    },
                )
            else:
                assert args[0] == "send"
                actions.send_args.append(args)
                terminal, message = args[-2:]
                events.append((terminal, message))
                actions.on_send()
                if actions.send_timeout:
                    raise subprocess.TimeoutExpired(argv, 8)
                reply = {"started": True}
        else:
            index = int(args[2]) - 1
            return subprocess.CompletedProcess(
                argv, 0, stdout=f"n{tabs[index]['session_path']}\n".encode(),
            )
        return subprocess.CompletedProcess(
            argv, 0, stdout=json.dumps(reply, default=str).encode(),
        )

    offline = subprocess.run
    last_board = {}
    monkeypatch.setattr(subprocess, "run", external)

    def skill(action, payload, *, slot=None, extra=(), expected_error=None):
        _, prompt = events[-1]
        entry = re.search(r"^小时命令: (.+)$", prompt, re.M)
        assert entry is not None, prompt
        if action == "board":
            last_board.clear()
            last_board.update(payload)
        elif action == "members":
            group_version = next(
                (row.get("version") for row in last_board["rows"]
                 if row["name"] == payload["group"]), None,
            )
            payload = {
                "page_timestamp": last_board["page_timestamp"],
                "class_version": group_version,
            } | payload
        evidence = root / "private-observation.json"
        write_private(evidence, payload)
        command = [*shlex.split(entry[1]), *extra, action, str(evidence)]
        if slot:
            command[command.index("--slot") + 1] = slot
        result = offline(
            command, capture_output=True, text=True, timeout=10,
            env=os.environ | {"HOME": str(home)},
        )
        if expected_error is not None:
            assert result.returncode != 0
            assert expected_error in result.stderr
            return None
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def tick(at):
        return launcher.scheduled(home, datetime.fromisoformat(at + "+08:00"))

    def native_tick(at, *, via_launchd=False, expected_code=0):
        class Clock(datetime):
            @classmethod
            def now(cls, _zone):
                return datetime.fromisoformat(at + "+08:00")

        with monkeypatch.context() as native:
            native.setattr(launcher, "datetime", Clock)
            native.setattr(launcher, "__file__", str(config / "run-daily.py"))
            argv = ["run-daily.py"]
            if not via_launchd:
                argv.append("--native-host")
            native.setattr(sys, "argv", argv)
            native.setattr(Path, "home", classmethod(lambda _: home))
            native.setattr(launcher.os, "umask", lambda _: None)
            assert launcher.main() == expected_code

    def closeout(
        day, evidence, *, completed_at=..., omit_completed_at=False, reason=None,
    ):
        launch = json.loads((state / f"{day}.launch.json").read_bytes())["launch"]
        path = root / "reports/_evidence" / day
        proof = path / "board-acquisition.json"
        context = path / "closeout-context.json"
        write_private(proof, evidence | {
            "mode": "fresh", "report_date": day, "launch": launch,
            "attempted": True, "board_api_calls": evidence.get("board_api_calls", 0),
        })
        context_value = {
            "mode": "fresh",
            "session": "00000000-0000-0000-0000-000000000001",
        }
        if not omit_completed_at:
            context_value["completed_at"] = (
                f"{day}T23:59+08:00" if completed_at is ... else completed_at
            )
        write_private(context, context_value)
        result = offline([
            sys.executable,
            str(SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"),
            "closeout", str(context), "--proof", str(proof), "--day", day,
            "--launch", launch, "--launched-at",
            f"{datetime.fromisoformat(day).date() - timedelta(days=1)}T16:00+08:00",
            "--state", str(path / "daily-completion.json"),
        ], capture_output=True, text=True, timeout=10)
        expected_code = int(reason is not None)
        assert result.returncode == expected_code, result.stdout + result.stderr
        if reason is not None:
            saved = json.loads((path / "daily-completion.json").read_bytes())
            assert saved["collection"] == "workflow_failed"
            assert saved["acquisition"]["reason"] == reason

    def diagnostics(day, *, uploaded, from_revision=False):
        import daily_handoff

        from trend_v3.paper_authority import scheduled_launch

        launch = scheduled_launch(home, root, day)
        session, _ = daily_handoff.original_owner(home, root, launch)
        verification = {
            "revision": "v01", "source": {"commit": PIN},
            "cutoff": f"{day}T09:12+08:00",
            "report_sha256": "a" * 64, "projection_sha256": "b" * 64,
            "selection_sha256": "c" * 64,
        }
        upload = dict(
            day=day, launch=launch["launch"], uploaded=uploaded, revision="v01",
            basename=f"{day}.html", path=f"/virtual/cloud/{day}.html",
            source_sha256=verification["report_sha256"],
            timestamp=datetime.fromisoformat(f"{day}T09:15+08:00").timestamp(),
        )
        if from_revision:
            write_private(
                root / "reports/_evidence" / day / "v01/report-verification.json",
                verification,
            )
        result = daily_handoff.delivery_diagnostics(
            root, launch, session, upload, None if from_revision else verification,
        )
        daily_handoff.check_handoff(
            home, root, launch, upload, verification, lambda: True,
        )
        return result

    return SimpleNamespace(
        tick=tick, native_tick=native_tick, root=root, config=config, actions=actions,
        skill=skill, closeout=closeout, diagnostics=diagnostics, run=offline,
    )


@pytest.mark.parametrize(("observed", "error"), [
    ("08:35:00", None),
    ("08:59:00", None),
    ("09:00:00", "visual evidence is outside its slot"),
])
def test_0800_observation_uses_the_whole_hour(host, observed, error):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-02T08:00:00")
    host.skill("board", board(
        f"2026-12-02T{observed}", "2026-12-02T08:00+08:00", [],
    ), expected_error=error)


def test_hourly_visual_rejects_formal_option(host):
    host.tick("2026-12-01T16:00:00")
    host.skill(
        "status", {}, slot="2026-12-02T08:30+08:00", extra=("--formal",),
        expected_error="unrecognized arguments: --formal",
    )


def test_hourly_visual_rejects_half_hour_slot(host):
    host.tick("2026-12-01T16:00:00")
    host.skill(
        "status", {}, slot="2026-12-02T08:30+08:00",
        expected_error="invalid original report day, slot or launch",
    )


def test_previous_day_1600_opens_one_report_tab_and_sends_first_ui_action(host):
    host.tick("2026-12-01T08:00:00")
    before = len(host.actions.events)
    host.tick("2026-12-01T15:59:00")
    assert len(host.actions.events) == before
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T16:00:10")
    [tab] = host.actions.tabs[1:]
    assert tab["name"] == "trend507-2026-12-02"
    assert tab["terminals"][0]["terminal"] == "t2"
    [(terminal, first_action)] = host.actions.events[before:]
    assert terminal == "t2"
    assert "小时视觉观察" in first_action and "金融资产" in first_action
    assert "核对版次基准" in first_action
    assert all(term not in first_action for term in (
        "paper_cli", "board-data API fallback",
    ))
    assert list(host.root.glob("reports/*.html")) == []



@pytest.mark.parametrize(("first", "next_wake"), [
    ("2026-12-01T17:00:00", "2026-12-01T18:00:00"),
    ("2026-12-02T00:00:00", "2026-12-02T01:00:00"),
    ("2026-12-02T08:00:00", "2026-12-02T09:00:00"),
    ("2026-12-02T09:00:00", "2026-12-02T10:00:00"),
    ("2026-12-02T11:00:00", "2026-12-02T12:00:00"),
    ("2026-12-02T15:00:00", None),
])
def test_missing_tab_starts_once_at_next_whole_hour(host, first, next_wake):
    host.native_tick(first, via_launchd=True)
    [tab] = host.actions.tabs
    assert tab["name"] == "trend507-2026-12-02"
    receipt = host.config / "daily-state/2026-12-02.launch.json"
    original = receipt.read_bytes()
    launch = json.loads(original)
    assert (launch["day"], launch["name"], launch["terminal"], launch["tab"]) == (
        "2026-12-02", "trend507-2026-12-02", "t1", tab["id"],
    )
    [(terminal, prompt)] = host.actions.events
    assert terminal == "t1"
    assert f"小时视觉观察 {first[:16]}+08:00。" in prompt
    assert "先读小时暂停状态" in prompt
    assert all(term not in prompt for term in ("paper_cli", "board-data API fallback"))
    host.native_tick(first, via_launchd=True)
    assert len(host.actions.events) == 1
    if next_wake:
        host.native_tick(next_wake, via_launchd=True)
        assert len(host.actions.events) == 2
        terminal, prompt = host.actions.events[-1]
        assert terminal == "t1" and f"小时视觉观察 {next_wake[:16]}+08:00。" in prompt
    assert host.actions.tabs == [tab]
    assert receipt.read_bytes() == original
    assert list(host.root.glob("reports/*.html")) == []


@pytest.mark.parametrize(
    "uncertainty", ["attempted", "orphan", "unverifiable", "corrupt"],
)
def test_uncertain_launch_does_not_create_replacement(host, uncertainty):
    receipt = host.config / "daily-state/2026-12-02.launch.json"
    attempted = host.root / ".dispatch/trend507-2026-12-02.attempted"
    if uncertainty == "attempted":
        attempted.parent.mkdir(parents=True)
        attempted.write_text("prior unknown dispatch")
    else:
        host.native_tick("2026-12-01T16:00:00", via_launchd=True)
        if uncertainty == "orphan":
            receipt.unlink()
            attempted.unlink()  # Inventory alone must still prevent replacement.
        elif uncertainty == "unverifiable":
            launch = json.loads(receipt.read_bytes())
            launch["created_ms"] += 1000  # Stale receipt cannot identify live t1.
            receipt.write_text(json.dumps(launch))
        else:
            receipt.write_text("{broken receipt")
    before = list(host.actions.events)
    tabs = list(host.actions.tabs)
    reservation = attempted.read_bytes() if attempted.exists() else None
    code = 0 if uncertainty == "orphan" else 1
    host.native_tick("2026-12-01T17:00:00", via_launchd=True, expected_code=code)
    host.native_tick("2026-12-01T17:00:10", via_launchd=True)
    host.native_tick("2026-12-02T11:00:00", via_launchd=True, expected_code=code)
    assert host.actions.tabs == tabs and host.actions.events == before
    assert host.actions.send_args == []
    assert (attempted.read_bytes() if attempted.exists() else None) == reservation
    slot = json.loads((host.config / "daily-state/scheduled-slot.json").read_bytes())
    assert slot == {"slot": "2026-12-02T11:00+08:00"}

def board(observed, updated, rows, *, complete=True, indicator="green"):
    # This fixture models an independently verified continuous board-day rule.
    # Equity/holiday cases below supply their own literal exchange calendars.
    wall = datetime.fromisoformat(observed)
    report_day = wall.date() + timedelta(days=int(wall.hour >= 16))
    target = (report_day - timedelta(days=1)).isoformat()
    return {
        "applicability": {
            "targets": {"BOARD": target},
            "target_evidence": {"BOARD": {
                "state": "verified", "kind": "continuous",
                "report_date": report_day.isoformat(), "basis_date": target,
                "source": "fixture/independently-verified-board-day-rule",
            }},
        },
        "app": "趋势动物Pro", "page": "大类资产", "group": "金融资产",
        "page_timestamp": updated, "page_indicator": indicator,
        "observed_at": observed + "+08:00", "source": "fixture/visible-page",
        "header_count": len(rows) + (not complete),
        "tail_seen": complete, "tail_evidence": "fixture/tail" if complete else None,
        "rows": rows,
    }


def group(name, *, strength=80, indicator="green", data_date="2026-12-01", **extra):
    return dict(
        name=name, indicator=indicator, strength=strength, row_date=data_date,
        source=f"fixture/{name}", **({"market": "BOARD"} | extra),
    )


def member(code, *, data_date="2026-12-01", strength=83, **extra):
    return dict(
        instrument_id=code, market="US", instrument_type="ETF", data_date=data_date,
        temperature="温", strength=strength, signals=[], removed=False,
        source=f"fixture/{code}",
    ) | extra


def membership(name, observed, members, *, complete=True, **extra):
    return dict(
        group=name, page="class_components", observed_at=observed + "+08:00",
        member_count=len(members) + (not complete), members=members,
        source="fixture/members", tail_seen=complete,
        tail_evidence="fixture/member-tail" if complete else None,
    ) | extra


def test_hourly_board_version_triggers_scoped_member_check_without_history(host):
    host.tick("2026-12-01T16:00:00")
    assert host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T09:30:00+08:00",
        [group("美元", data_date="2026-11-30"),
         group("英镑", data_date="2026-12-01", version="gbp-unchanged")],
    ))["candidates"] == []
    host.tick("2026-12-02T08:00:00")
    host.tick("2026-12-02T11:00:00")
    observed = board(
        "2026-12-02T11:01:00", "2026-12-02T10:30:00+08:00",
        [
            group("美元"), group("油", indicator="flashing_yellow"),
            group("黄金", version="v01"), group("日元"),
            group("英镑", version="gbp-unchanged"),
        ],
    )
    result = host.skill("board", observed)
    assert result["candidates"] == ["美元", "黄金", "日元"]
    assert host.skill("members", membership(
        "美元", "2026-12-02T11:02:00", [member("UUP")],
    ))["complete"] is True
    assert host.skill("members", membership(
        "日元", "2026-12-02T11:02:00", [member("FXY")], complete=False,
    ))["complete"] is False
    assert host.skill("members", membership(
        "黄金", "2026-12-02T11:02:00", [member("GLD")], class_version="different",
    ))["status"] == "version_unverified"
    stale = host.skill("members", membership(
        "黄金", "2026-12-02T11:02:00", [member("GLD", data_date="2026-11-30")],
    ))
    assert stale["complete"] is True
    assert stale["members"] == []
    assert stale["stale_members"][0]["instrument_id"] == "GLD"
    assert stale["stale_members"][0]["status"] == "stale_date"
    assert host.skill("members", membership(
        "日元", "2026-12-02T11:03:00", [member("FXY", data_date="2026-12-03")],
    ))["complete"] is False
    sent = len(host.actions.events)
    host.tick("2026-12-02T11:00:10")
    assert len(host.actions.events) == sent

    host.tick("2026-12-02T12:00:00")
    observed["observed_at"] = "2026-12-02T12:01:00+08:00"
    observed["rows"][1]["indicator"] = "green"
    assert host.skill("board", observed)["candidates"] == ["油", "日元"]
    host.tick("2026-12-02T13:00:00")
    observed["observed_at"] = "2026-12-02T13:01:00+08:00"
    observed["page_timestamp"] = "2026-12-02T09:30:00+08:00"
    assert host.skill("board", observed)["candidates"] == []
    host.tick("2026-12-02T14:00:00")
    observed["observed_at"] = "2026-12-02T14:01:00+08:00"
    observed["page_timestamp"] = "更新时刻不明"
    assert host.skill("board", observed)["candidates"] == []
    host.tick("2026-12-02T15:00:00")
    observed["observed_at"] = "2026-12-02T15:01:00+08:00"
    observed["page_timestamp"] = "2026-12-02T14:30+08:00"
    observed["tail_seen"] = False
    assert host.skill("board", observed)["status"] == "partial"
    assert len(list(host.root.rglob("*hourly*.json"))) == 1


def test_stale_date_member_completes_scan_without_hourly_loop_or_current_signal(host):
    host.tick("2026-12-01T08:00:00")
    host.closeout("2026-12-01", board(
        "2026-12-01T15:14:00", "2026-12-01T09:30+08:00",
        [group("黄金", data_date="2026-11-30")],
    ) | {
        "page_evidence": "fixture/screen",
        "hourly_comparison_members": [membership(
            "黄金", "2026-12-01T15:15:00", [member("HOLIDAY", data_date="2026-11-30")],
        )],
    })
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-02T11:00:00")
    payload = board(
        "2026-12-02T11:01:00", "2026-12-02T10:30+08:00",
        [group("黄金", version="v01")],
    )
    assert host.skill("board", payload)["candidates"] == ["黄金"]
    current = [member(f"ETF{i}") for i in range(9)]
    holiday = member("HOLIDAY", data_date="2026-11-30", signals=["温转热"])
    result = host.skill("members", membership(
        "黄金", "2026-12-02T11:02:00", [*current, holiday],
    ))
    assert result["status"] == "complete"
    assert result["complete"] is True
    assert len(result["members"]) == 9
    assert all(row["instrument_id"] != "HOLIDAY" for row in result["members"])
    assert all(row["instrument_id"] != "HOLIDAY" for row in result["changes"])
    assert result["stale_members"] == [{
        "market": "US", "instrument_type": "ETF", "instrument_id": "HOLIDAY",
        "data_date": "2026-11-30", "status": "stale_date", "applicable": False,
        "removed": False, "temperature": "温", "strength": "83", "signals": ["温转热"],
    }]
    state = host.root / "reports/_evidence/.hourly-visual.json"
    assert json.loads(state.read_bytes())["completed"]["黄金"] == ["class", "v01"]

    host.tick("2026-12-02T12:00:00")
    payload["observed_at"] = "2026-12-02T12:01:00+08:00"
    assert host.skill("board", payload)["candidates"] == []
    host.tick("2026-12-02T13:00:00")
    payload["observed_at"] = "2026-12-02T13:01:00+08:00"
    payload["rows"][0]["version"] = "v02"
    assert host.skill("board", payload)["candidates"] == ["黄金"]
    for rows, tail in (
        ([member("FUTURE", data_date="2026-12-03")], {}),
        ([current[0], current[0] | {"data_date": "2026-11-30"}], {}),
        (current, {"tail_seen": False}),
        (current, {"tail_evidence": ""}),
    ):
        partial = host.skill("members", membership(
            "黄金", "2026-12-02T13:02:00", rows, **tail,
        ))
        assert partial["status"] == "partial"
        assert partial["complete"] is False


def test_board_and_members_reconcile_removed_or_tail_count_differences(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T09:30+08:00",
        [group("美元"), group("黄金")],
    ))
    removed = {"removed_count": 1, "removed_evidence": "fixture/removed-row.png"}
    tail = {
        "tail_reconciled": True, "reconciliation_evidence": "fixture/overlap-tail.png",
    }
    for hour, proof, duplicate in (
        (0, {}, False),
        (1, {"removed_count": 1}, False),
        (2, {"tail_reconciled": True}, False),
        (3, tail | {"tail_seen": False}, False),
        (4, tail | {"tail_evidence": ""}, False),
        (5, tail, True),
    ):
        slot = f"2026-12-02T{hour:02d}"
        host.tick(slot + ":00:00")
        result = host.skill("board", board(
            slot + ":01:00", "2026-12-02T00:00+08:00",
            [group("美元"), group("美元" if duplicate else "黄金")],
        ) | {"header_count": 3} | proof)
        assert result["status"] == "partial"
        assert result["candidates"] == []

    for hour, proof in ((6, removed), (7, tail)):
        slot = f"2026-12-02T{hour:02d}"
        host.tick(slot + ":00:00")
        result = host.skill("board", board(
            slot + ":01:00", slot + ":00+08:00", [group("美元"), group("黄金")],
        ) | {"header_count": 3} | proof)
        assert result["status"] == "current"
        assert result["candidates"] == ["美元", "黄金"]

    for name, proof in (
        ("美元", {
            "removed_count": 1, "removed_evidence": "fixture/member-removed.png",
        }),
        ("黄金", {
            "tail_reconciled": True,
            "reconciliation_evidence": "fixture/member-overlap.png",
        }),
    ):
        members = membership(
            name, "2026-12-02T07:02:00", [member("A"), member("B")], member_count=3,
        )
        for incomplete in ({"removed_count": 1}, {"tail_reconciled": True},
                           proof | {"tail_seen": False}):
            assert host.skill("members", members | incomplete)["complete"] is False
        assert host.skill("members", members | proof)["complete"] is True


def export_visual_pool(
    host, pool, cutoff, *, day="2026-12-02", launch=None,
    launched_at="2026-12-01T16:00:00+08:00", extra=(),
):
    if launch is None:
        receipt = host.config / "daily-state/2026-12-02.launch.json"
        launch = json.loads(receipt.read_bytes())["launch"]
    script = SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"
    command = [
        sys.executable, str(script), "export-visual-evidence", str(pool),
        "--day", day, "--launch", launch, "--cutoff", cutoff,
    ]
    if launched_at is not None:
        command.extend(("--launched-at", launched_at))
    return host.run([*command, *extra], capture_output=True, text=True, timeout=10)


def visual_pool_path(host):
    return host.root / "reports/_evidence/2026-12-02/visual-evidence-pool.json"


def equity_board_target(payload, target, *, market="US"):
    scope = payload["applicability"]
    scope["targets"][market] = target
    scope["target_evidence"][market] = scope["target_evidence"]["BOARD"] | {
        "kind": "equity", "sessions": [target], "covered_through": "2026-12-01",
    }
    return payload


@pytest.mark.parametrize(
    "receipt_kind", ["exported-calendar", "formal-calendar", "legacy"],
)
def test_recovered_daily_baseline_requires_verified_applicability(host, receipt_kind):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    rows = [
        group("A", version="v1", strength=83, market="CN", data_date="2026-11-30"),
        group("B", version="v1", strength=85),
    ]
    baseline = equity_board_target(board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", rows,
    ), "2026-12-01", market="CN")
    first = host.skill("board", baseline)
    assert first["status"] == "baseline"
    assert first["publishable_classes"] == ["B"]
    pool = visual_pool_path(host)
    exported = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert exported.returncode == 0, exported.stderr
    acquisition = json.loads(exported.stdout)["board_acquisition"]
    if receipt_kind == "exported-calendar":
        assert acquisition["applicability"] == baseline["applicability"]
    elif receipt_kind == "formal-calendar":
        acquisition["applicability"] = baseline["applicability"]
    else:
        acquisition.pop("applicability", None)
    host.closeout("2026-12-02", acquisition)
    # Exercise the receipt as the only available baseline.
    pool.unlink()
    (pool.parent.parent / ".hourly-visual.json").unlink()

    host.tick("2026-12-01T22:00:00")
    current = host.skill("board", equity_board_target(board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", rows,
    ), "2026-11-30", market="CN"))
    assert current["publishable_classes"] == ["A", "B"]
    assert current["candidates"] == (["A", "B"] if receipt_kind == "legacy" else ["A"])
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW", data_date="2026-11-30")],
    ))["complete"] is True


@pytest.mark.parametrize(("strength", "indicator"), [
    pytest.param(50, "green", id="midrange"),
    pytest.param(None, "green", id="unreadable"),
    pytest.param(85, "flashing_yellow", id="non-green"),
])
def test_recovered_daily_baseline_only_dedupes_eligible_classes(
    host, strength, indicator,
):
    host.tick("2026-12-01T16:00:00")
    legacy_row = group("C", version="v1", strength=85)
    del legacy_row["indicator"]
    host.closeout("2026-12-02", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A", version="v1", strength=strength, indicator=indicator),
         group("B", version="v1", strength=85), legacy_row],
    ) | {"page_evidence": "fixture/formal-daily-baseline"})
    state = visual_pool_path(host).parent.parent / ".hourly-visual.json"
    assert not state.exists()

    host.tick("2026-12-01T22:00:00")
    current = host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00",
        [group("A", version="v1", strength=83),
         group("B", version="v1", strength=85),
         group("C", version="v1", strength=85)],
    ))
    assert current["candidates"] == ["A", "C"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))["complete"] is True


@pytest.mark.parametrize("recover", [False, True], ids=["live", "recovered"])
def test_same_page_baseline_does_not_certify_new_version(host, recover):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30+08:00"
    unchanged = group("B", version="v1")
    baseline = board("2026-12-01T21:01:00", page, [group("A", version="v1"), unchanged])
    assert host.skill("board", baseline)["status"] == "baseline"
    state = visual_pool_path(host).parent.parent / ".hourly-visual.json"
    if recover:
        host.closeout("2026-12-02", baseline | {"page_evidence": "fixture/formal"})
        state.unlink()

    rows = [group("A", version="v2"), unchanged]
    host.tick("2026-12-01T22:00:00")
    same_page = host.skill("board", board("2026-12-01T22:01:00", page, rows))
    assert same_page["status"] == "baseline"
    assert same_page["candidates"] == []
    watermarks = json.loads(state.read_bytes())["class_versions"]
    assert watermarks == {"B": ["v1", "2026-12-01"]}

    host.tick("2026-12-01T23:00:00")
    current = host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T21:30+08:00", rows,
    ))
    assert current["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("NEW")],
    ))
    assert scan["complete"] is True
    assert [row["instrument_id"] for row in scan["members"]] == ["NEW"]


def test_stale_live_baseline_does_not_suppress_first_fresh_scan(host):
    host.tick("2026-12-01T16:00:00")
    row_a = group("A", version="v1", strength=83)
    host.tick("2026-12-02T00:00:00")
    stale = host.skill("board", board(
        "2026-12-02T00:01:00", "2026-12-01T23:30+08:00", [row_a],
    ))
    assert stale["status"] == "baseline"
    assert stale["publishable_classes"] == stale["candidates"] == []

    host.tick("2026-12-02T01:00:00")
    fresh = host.skill("board", board(
        "2026-12-02T01:01:00", "2026-12-02T00:30+08:00", [row_a],
    ))
    assert fresh["publishable_classes"] == fresh["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-02T01:02:00", [member("NEW")],
    ))["complete"] is True


def test_same_board_page_at_another_offset_does_not_advance_baseline(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30+08:00"
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", version="v1")],
    ))["status"] == "baseline"
    path = visual_pool_path(host).parent.parent / ".hourly-visual.json"
    state = json.loads(path.read_bytes())
    state["page_timestamp"] = "2026-12-01T12:30:00+00:00"
    path.write_text(json.dumps(state))

    host.tick("2026-12-01T22:00:00")
    same_page = host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v2")],
    ))
    assert same_page["status"] == "baseline"
    assert same_page["candidates"] == []


def test_hourly_member_scan_accepts_equivalent_slot_offsets(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    local = "2026-12-01T21:00:00+08:00"
    utc = "2026-12-01T13:00:00+00:00"
    current = host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A", version="v1")],
    ), slot=local)
    assert current["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X")],
    ), slot=utc)
    assert scan["complete"] is True
    assert [row["instrument_id"] for row in scan["members"]] == ["X"]
    pool = visual_pool_path(host)
    archived = json.loads(pool.read_bytes())
    assert archived["board_observations"][-1]["slot"] == local
    assert archived["member_observations"][-1]["slot"] == utc
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["classes"]["A"]["complete"] is True


@pytest.mark.parametrize(
    "intervening_strength", [None, 50], ids=["unreadable", "midrange"],
)
def test_new_version_is_scanned_when_strength_first_qualifies(
    host, intervening_strength,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A", version="v1", strength=85), group("B", version="same")],
    ))["candidates"] == ["A", "B"]
    for name in ("A", "B"):
        assert host.skill("members", membership(
            name, "2026-12-01T21:02:00", [member("OLD")],
        ))["complete"] is True

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00",
        [group("A", version="v2", strength=intervening_strength),
         group("B", version="same")],
    ))["candidates"] == []
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00",
        [group("A", version="v2", strength=83), group("B", version="same")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("NEW")],
    ))["complete"] is True
    exported = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T23:30:00+08:00",
    )
    assert exported.returncode == 0, exported.stderr
    classes = json.loads(exported.stdout)["classes"]
    assert classes["A"]["complete"] is classes["B"]["complete"] is True
    assert classes["A"]["version_key"] == ["class", "v2"]
    assert [row["instrument_id"] for row in classes["A"]["members"]] == ["NEW"]
    assert [row["instrument_id"] for row in classes["B"]["members"]] == ["OLD"]


@pytest.mark.parametrize(
    "scenario", ["date-change", "same-page-date-change", "partial"],
)
def test_hourly_rechecks_class_until_current_version_and_date_are_scanned(
    host, scenario,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    initial_complete = scenario != "partial"
    first_date = "2026-11-30" if initial_complete else "2026-12-01"
    first_page = "2026-12-01T20:30:00+08:00"
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", equity_board_target(board(
        "2026-12-01T21:01:00", first_page,
        [group("A", version="v1", market="US", data_date=first_date)],
    ), first_date))["candidates"] == ["A"]
    first = host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD", data_date=first_date)],
        complete=initial_complete,
    ))
    assert first["complete"] is initial_complete

    host.tick("2026-12-01T22:00:00")
    next_page = first_page if scenario == "same-page-date-change" else (
        "2026-12-01T21:30:00+08:00"
    )
    result = host.skill("board", equity_board_target(board(
        "2026-12-01T22:01:00", next_page, [group("A", version="v1", market="US")],
    ), "2026-12-01"))
    assert result["candidates"] == ["A"]
    latest = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))
    assert latest["complete"] is True
    pool = visual_pool_path(host)
    state = json.loads((pool.parent.parent / ".hourly-visual.json").read_bytes())
    assert state["completed"]["A"] == ["class", "v1"]
    assert state["completed_dates"]["A"] == "2026-12-01"
    assert state["class_versions"]["A"] == ["v1", "2026-12-01"]
    exported = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert exported.returncode == 0, exported.stderr
    scan = json.loads(exported.stdout)["classes"]["A"]
    assert scan["complete"] is True
    assert scan["row_date"] == "2026-12-01"
    assert [(row["instrument_id"], row["data_date"]) for row in scan["members"]] == [
        ("NEW", "2026-12-01"),
    ]


@pytest.mark.parametrize("opaque_first", [False, True], ids=["page", "version-omitted"])
def test_same_page_unversioned_class_rechecks_changed_date(host, opaque_first):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    previous_date = "2026-11-30"
    page = "2026-12-01T20:30:00+08:00"
    version = {"version": "v1"} if opaque_first else {}
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", equity_board_target(board(
        "2026-12-01T21:01:00", page,
        [group("A", market="US", data_date=previous_date, **version)],
    ), previous_date))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD", data_date=previous_date)],
    ))["complete"] is True
    host.tick("2026-12-01T22:00:00")
    repeated = host.skill("board", equity_board_target(board(
        "2026-12-01T22:01:00", page,
        [group("A", market="US", data_date=previous_date)],
    ), previous_date))
    assert repeated["candidates"] == []

    host.tick("2026-12-01T23:00:00")
    current_date = "2026-12-01"
    advanced = host.skill("board", equity_board_target(board(
        "2026-12-01T23:01:00", page, [group("A", market="US")],
    ), current_date))
    assert advanced["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("NEW")],
    ))["complete"] is True
    result = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T23:30:00+08:00",
    )
    assert result.returncode == 0, result.stderr
    scan = json.loads(result.stdout)["classes"]["A"]
    assert scan["complete"] is True
    assert scan["version_key"] == ["page", page]
    assert [(row["instrument_id"], row["data_date"]) for row in scan["members"]] == [
        ("NEW", current_date),
    ]


@pytest.mark.parametrize("legacy_marker", ["prior", "completed"])
def test_dateless_hourly_state_cannot_certify_current_member_date(host, legacy_marker):
    host.tick("2026-12-01T22:00:00")
    pool = visual_pool_path(host)
    path = pool.parent.parent / ".hourly-visual.json"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    clock = "2026-12-01T20:30:00+08:00"
    legacy_state = {
        "slot": "2026-12-01T21:00:00+08:00",
        "page_timestamp": clock,
        "advanced": True,
        "class_versions": {"A": "v1"},
        "prior_classes": {"A": "v1"} if legacy_marker == "prior" else {},
        "completed": {"A": ["class", "v1"]} if legacy_marker == "completed" else {},
    }
    path.write_text(json.dumps(legacy_state))
    path.chmod(0o600)

    result = host.skill("board", board(
        "2026-12-01T22:01:00", clock, [group("A", version="v1")],
    ))
    assert result["candidates"] == ["A"]
    before_scan = json.loads(path.read_bytes())
    assert before_scan["class_versions"].get("A") != ["v1", "2026-12-01"]
    assert "A" not in before_scan["completed_dates"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))["complete"] is True
    after_scan = json.loads(path.read_bytes())
    assert after_scan["class_versions"]["A"] == ["v1", "2026-12-01"]
    assert after_scan["completed_dates"]["A"] == "2026-12-01"


def test_class_scan_loses_applicability_when_parent_calendar_changes(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    row = group("A", version="v1", market="US", data_date="2026-11-30")
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", equity_board_target(board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [row],
    ), "2026-11-30"))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00",
        [member("X", data_date="2026-11-30", signals=["温转热"])],
    ))["complete"] is True
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", equity_board_target(board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [row],
    ), "2026-12-01"))["candidates"] == []

    pool = visual_pool_path(host)
    earlier = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert earlier.returncode == 0, earlier.stderr
    earlier_scan = json.loads(earlier.stdout)["classes"]["A"]
    assert earlier_scan["complete"] is True
    assert earlier_scan["members"][0]["signals"] == ["温转热"]

    later = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert later.returncode == 0, later.stderr
    exported = json.loads(later.stdout)
    assert exported["board"]["rows"][0]["applicable"] is False
    scan = exported["classes"]["A"]
    assert scan["complete"] is False
    assert scan["status"] == "parent_not_applicable"
    assert scan["applicable"] is False
    assert scan["members"] == scan["stale_members"] == []
    old, = scan["prior_version_members"]
    assert old["instrument_id"] == "X"
    assert old["signals"] == ["温转热"]
    assert old["observed_at"] == "2026-12-01T21:02:00+08:00"


def test_closed_roster_removal_survives_unreadable_strength_and_partial_rescan(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    row_a = group("A", version="v1")
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [row_a],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD", signals=["温转热"])],
    ))["complete"] is True
    host.tick("2026-12-01T22:00:00")
    host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("B", strength=None)],
    ))
    pool = visual_pool_path(host)
    removed = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert removed.returncode == 0, removed.stderr
    exported = json.loads(removed.stdout)
    assert exported["board"]["complete"] is False
    for field in ("rows", "partial_rows"):
        assert all(row["name"] != "A" for row in exported["board"][field])
    assert "A" not in exported["classes"]
    history = exported["historical_classes"]["A"]
    assert history["status"] == "removed_from_board"
    assert history["removed_by_board_at"] == "2026-12-01T22:01:00+08:00"
    assert [row["instrument_id"] for row in history["prior_version_members"]] == ["OLD"]
    saved = json.loads(pool.read_bytes())["board_observations"][-1]
    assert (saved["complete"], saved["roster_complete"], saved["roster_names"]) == (
        False, True, ["B"],
    )
    assert saved["rows"] == []
    acquisition = exported["board_acquisition"]
    assert acquisition["observed_at"] == "2026-12-01T22:01:00+08:00"
    assert acquisition["coverage"] == "partial"
    assert acquisition["rows"] == []

    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", page, [row_a],
    ))["candidates"] == ["A"]
    pending = export_visual_pool(host, pool, "2026-12-01T23:01:30+08:00")
    assert pending.returncode == 0, pending.stderr
    scan = json.loads(pending.stdout)["classes"]["A"]
    assert scan["status"] == "pending_rescan"
    assert scan["members"] == []
    assert [row["instrument_id"] for row in scan["prior_version_members"]] == ["OLD"]

    assert host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("NEW", signals=["缩量"])], complete=False,
    ))["complete"] is False
    partial = export_visual_pool(host, pool, "2026-12-01T23:30:00+08:00")
    assert partial.returncode == 0, partial.stderr
    scan = json.loads(partial.stdout)["classes"]["A"]
    assert scan["complete"] is False
    assert [(row["instrument_id"], row["signals"]) for row in scan["members"]] == [
        ("NEW", ["缩量"]),
    ]
    old, = scan["prior_version_members"]
    assert old["instrument_id"] == "OLD"
    assert old["observed_at"] == old["first_observed_at"] == "2026-12-01T21:02:00+08:00"


@pytest.mark.parametrize("later_roster", ["changed", "returned", "unclosed"])
def test_exported_board_closeout_does_not_recycle_scores_after_roster_change(
    host, later_roster,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board("2026-12-01T21:01:00", page, [group("A")]))
    host.tick("2026-12-01T22:00:00")
    host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("B", strength=None)],
        complete=later_roster != "unclosed",
    ))
    if later_roster == "returned":
        host.tick("2026-12-01T23:00:00")
        host.skill("board", board(
            "2026-12-01T23:01:00", page, [group("A", strength=None)],
        ))
    cutoff_hour = "23" if later_roster == "returned" else "22"
    pool = visual_pool_path(host)
    exported = export_visual_pool(
        host, pool, f"2026-12-01T{cutoff_hour}:30:00+08:00",
    )
    assert exported.returncode == 0, exported.stderr
    acquisition = json.loads(exported.stdout)["board_acquisition"]
    host.closeout("2026-12-02", acquisition)
    receipt = json.loads(pool.with_name("daily-completion.json").read_bytes())
    if later_roster == "unclosed":
        assert receipt["collection"] == acquisition["coverage"] == "complete"
        assert [row["name"] for row in acquisition["rows"]] == ["A"]
        assert acquisition["observed_at"] == "2026-12-01T21:01:00+08:00"
    else:
        assert receipt["collection"] == acquisition["coverage"] == "partial"
        assert acquisition["rows"] == receipt["acquisition"]["rows"] == []
        assert acquisition["observed_at"] == f"2026-12-01T{cutoff_hour}:01:00+08:00"


def test_acquisition_uses_latest_observation_after_roster_change(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A", version="v1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD")],
    ))["complete"] is True
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:59+08:00", [group("A")],
        complete=False,
    ))["status"] == "partial"
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T21:30+08:00", [group("B", strength=None)],
    ))["status"] == "current"

    pool = visual_pool_path(host)
    result = export_visual_pool(host, pool, "2026-12-01T23:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert "A" not in exported["classes"]
    assert exported["historical_classes"]["A"]["status"] == "removed_from_board"
    acquisition = exported["board_acquisition"]
    host.closeout("2026-12-02", acquisition)
    receipt = json.loads(pool.with_name("daily-completion.json").read_bytes())
    assert receipt["collection"] == acquisition["coverage"] == "partial"
    assert acquisition["observed_at"] == "2026-12-01T23:01:00+08:00"
    assert receipt["acquisition"]["rows"] == acquisition["rows"] == []


def test_unreadable_class_reenters_closed_roster_pending_rescan(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30:00+08:00"
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", version="v1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD", signals=["温转热"])],
    ))["complete"] is True
    host.tick("2026-12-01T22:00:00")
    host.skill("board", board("2026-12-01T22:01:00", page, [group("B")]))
    host.tick("2026-12-01T23:00:00")
    display = "更新时间：12/01 20:30"
    assert host.skill("board", board(
        "2026-12-01T23:01:00", display, [group("A", strength=None)],
    ) | {"page_time_iso": page})["candidates"] == []

    pool = visual_pool_path(host)
    result = export_visual_pool(host, pool, "2026-12-01T23:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert "A" not in exported["historical_classes"]
    scan = exported["classes"]["A"]
    assert scan["status"] == "pending_rescan"
    assert scan["complete"] is False
    assert scan["board_row_pending"] is True
    assert scan["page_timestamp"] == page
    assert scan["page_timestamp_display"] == display
    assert scan["removed_by_board_at"] == "2026-12-01T22:01:00+08:00"
    assert scan["board_observed_at"] == "2026-12-01T23:01:00+08:00"
    assert scan["members"] == []
    old, = scan["prior_version_members"]
    assert old["instrument_id"] == "OLD"
    assert old["signals"] == ["温转热"]
    assert old["observed_at"] == old["first_observed_at"] == "2026-12-01T21:02:00+08:00"

    host.tick("2026-12-02T00:00:00")
    host.skill("board", board("2026-12-02T00:01:00", page, [group("B")]))
    result = export_visual_pool(host, pool, "2026-12-02T00:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert "A" not in exported["classes"]
    scan = exported["historical_classes"]["A"]
    assert scan["status"] == "removed_from_board"
    assert scan["removed_by_board_at"] == "2026-12-02T00:01:00+08:00"


@pytest.mark.parametrize("changes", [
    pytest.param({"tail_seen": False}, id="tail-not-verified"),
    pytest.param({"header_count": 3}, id="mismatched-count"),
    pytest.param(
        {"header_count": 3, "removed_count": 1, "removed_evidence": "fixture/removed"},
        id="reconciliation-with-incomplete-scores",
    ),
    pytest.param({"roster_names": ["X", "B"]}, id="missing-observed-row"),
    pytest.param({"roster_complete": False}, id="names-on-incomplete-roster"),
])
def test_visual_export_rejects_inconsistent_closed_roster(host, changes):
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A"), group("B", strength=None)],
    ))
    pool = visual_pool_path(host)
    contents = json.loads(pool.read_bytes())
    entry, = contents["board_observations"]
    assert entry["complete"] is False
    entry.update(roster_complete=True, roster_names=["A", "B"])
    entry.update(changes)
    pool.write_text(json.dumps(contents))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode != 0
    assert "invalid visual board roster" in result.stderr


@pytest.mark.parametrize("bad_date", ["2099-01-01", "2026-11-31"])
def test_bad_exact_count_row_date_cannot_close_hourly_roster(host, bad_date):
    host.tick("2026-12-01T21:00:00")
    result = host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A"), group("B", data_date=bad_date)],
    ))
    assert result["status"] == "partial"
    pool = visual_pool_path(host)
    entry, = json.loads(pool.read_bytes())["board_observations"]
    assert entry["roster_complete"] is False
    assert "roster_names" not in entry
    assert [row["name"] for row in entry["rows"]] == ["A"]


def test_board_reentry_requires_fresh_members_even_with_same_class_version(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    row_a = group("A", version="v1")
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [row_a],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD")],
    ))["complete"] is True
    row_b = group("B", version="other")
    host.tick("2026-12-01T22:00:00")
    host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [row_b],
    ))
    pool = visual_pool_path(host)
    removed = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert removed.returncode == 0, removed.stderr
    history = json.loads(removed.stdout)["historical_classes"]["A"]
    assert history["status"] == "removed_from_board"

    host.tick("2026-12-01T23:00:00")
    reopened = host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [row_a, row_b],
    ))
    assert "A" in reopened["candidates"]
    pending = export_visual_pool(host, pool, "2026-12-01T23:30:00+08:00")
    assert pending.returncode == 0, pending.stderr
    scan = json.loads(pending.stdout)["classes"]["A"]
    assert scan["complete"] is False
    assert scan["status"] == "pending_rescan"
    assert scan["removed_by_board_at"] == "2026-12-01T22:01:00+08:00"
    assert scan["board_observed_at"] == "2026-12-01T23:01:00+08:00"
    assert scan["members"] == scan["stale_members"] == []
    old, = scan["prior_version_members"]
    assert old["instrument_id"] == "OLD"
    assert old["observed_at"] == "2026-12-01T21:02:00+08:00"

    assert host.skill("members", membership(
        "A", "2026-12-01T23:31:00", [member("NEW")], complete=False,
    ))["complete"] is False
    partial = export_visual_pool(host, pool, "2026-12-01T23:33:00+08:00")
    assert partial.returncode == 0, partial.stderr
    scan = json.loads(partial.stdout)["classes"]["A"]
    assert scan["complete"] is False
    assert [row["instrument_id"] for row in scan["members"]] == ["NEW"]
    prior, = scan["prior_version_members"]
    assert prior["instrument_id"] == "OLD"
    assert prior["observed_at"] == "2026-12-01T21:02:00+08:00"

    assert host.skill("members", membership(
        "A", "2026-12-01T23:35:00", [member("NEW")],
    ))["complete"] is True
    rescanned = export_visual_pool(host, pool, "2026-12-01T23:40:00+08:00")
    assert rescanned.returncode == 0, rescanned.stderr
    scan = json.loads(rescanned.stdout)["classes"]["A"]
    assert scan["complete"] is True
    assert [row["instrument_id"] for row in scan["members"]] == ["NEW"]


@pytest.mark.parametrize("advanced", [False, True], ids=["same-page", "new-page"])
def test_closed_board_prunes_removed_class_watermarks_for_reentry(host, advanced):
    row_b = group("B", version="other")
    row_c = group("C", version="unrelated", strength=50)
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00",
        [group("A", version="v0"), row_b],
    ))
    page = "2026-12-01T20:30+08:00"
    row_a = group("A", version="v1")
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [row_a, row_b],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD")],
    ))["complete"] is True
    path = visual_pool_path(host).parent.parent / ".hourly-visual.json"
    scanned_watermarks = ("completed", "completed_dates", "class_versions")
    prior_watermarks = ("prior_classes", "class_versions")
    initial_state = json.loads(path.read_bytes())
    assert all("A" in initial_state[key] for key in scanned_watermarks)
    assert "A" not in initial_state["prior_classes"]
    assert all("B" in initial_state[key] for key in prior_watermarks)

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [row_c], complete=False,
    ))["status"] == "partial"
    partial_state = json.loads(path.read_bytes())
    for key in (*scanned_watermarks, "prior_classes"):
        assert partial_state[key] == initial_state[key]
    assert host.skill("board", board(
        "2026-12-01T22:02:00", page, [row_c],
    ))["status"] == "current"
    closed_state = json.loads(path.read_bytes())

    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00" if advanced else page,
        [row_a, row_b, row_c],
    ))["candidates"] == ["A", "B"]
    for key in (*scanned_watermarks, "prior_classes"):
        assert {"A", "B"}.isdisjoint(closed_state[key])
    scan = host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("NEW")],
    ))
    assert scan["complete"] is True
    assert [row["instrument_id"] for row in scan["members"]] == ["NEW"]


@pytest.mark.parametrize(
    "closed_tail", [True, False], ids=["closed-tail", "partial-only"],
)
def test_conflicting_member_batch_replaces_earlier_members_only_if_tail_closed(
    host, closed_tail,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A", version="v1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:01:30", [member("EARLIER1"), member("EARLIER2")],
        complete=False,
    ))["complete"] is False
    tied_at = "2026-12-01T21:02:00"
    assert host.skill("members", membership(
        "A", tied_at, [member("X", strength=90)], complete=False,
    ))["complete"] is False
    hourly = host.skill("members", membership(
        "A", tied_at, [member("X", strength=80), member("Y", strength=85)],
        complete=closed_tail,
    ))
    assert hourly["complete"] is False
    assert [row["instrument_id"] for row in hourly["members"]] == ["Y"]

    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    earlier, first, second = value["member_observations"]
    assert second["complete"] is closed_tail
    for tied in ([first, second], [second, first]):
        pool.write_text(json.dumps(value | {"member_observations": [earlier, *tied]}))
        exported = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert exported.returncode == 0, exported.stderr
        current = json.loads(exported.stdout)["classes"]["A"]
        assert current["complete"] is False
        assert current["status"] == "partial"
        expected = ["Y"] if closed_tail else ["EARLIER1", "EARLIER2", "Y"]
        assert [row["instrument_id"] for row in current["members"]] == expected
        assert current["conflicting_members"] == hourly["conflicting_members"]
        assert [row["instrument_id"] for row in current["conflicting_members"]] == ["X"]


@pytest.mark.parametrize(
    "scenario",
    ["same-scope", "new-page", "new-date", "intervening-version", "new-version"],
)
def test_hourly_and_export_share_completed_class_scope(host, scenario):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    first_page = "2026-12-01T20:30+08:00"
    first_date = "2026-11-30" if scenario == "new-date" else "2026-12-01"
    first_version = {} if scenario == "new-version" else {"version": "v1"}
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", equity_board_target(board(
        "2026-12-01T21:01:00", first_page,
        [group("A", market="US", data_date=first_date, **first_version)],
    ), first_date))["candidates"] == ["A"]
    old = member("OLD", data_date=first_date, signals=["温转热"])
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [old],
    ))["complete"] is True

    host.tick("2026-12-01T22:00:00")
    observation_hour = "22"
    if scenario == "intervening-version":
        assert host.skill("board", equity_board_target(board(
            "2026-12-01T22:01:00", first_page,
            [group("A", market="US", version="v2")],
        ), "2026-12-01"))["candidates"] == ["A"]
        observation_hour = "23"
        host.tick("2026-12-01T23:00:00")

    current_page = "2026-12-01T21:30+08:00" if scenario == "new-page" else first_page
    current_version = {"version": "v1"} if scenario == "new-version" else {}
    current = host.skill("board", equity_board_target(board(
        f"2026-12-01T{observation_hour}:01:00", current_page,
        [group("A", market="US", **current_version)],
    ), "2026-12-01"))
    assert current["publishable_classes"] == ["A"]
    if scenario == "same-scope":
        assert current["candidates"] == []
        assert host.skill("members", membership(
            "A", "2026-12-01T22:02:00", [member("UNREQUESTED")],
        ))["status"] == "unverified"

    result = export_visual_pool(
        host, visual_pool_path(host), f"2026-12-01T{observation_hour}:30:00+08:00",
    )
    assert result.returncode == 0, result.stderr
    scope = json.loads(result.stdout)["classes"]["A"]
    if scenario == "same-scope":
        assert scope["complete"] is True
        assert [(row["instrument_id"], row["signals"]) for row in scope["members"]] == [
            ("OLD", ["温转热"]),
        ]
        assert scope["prior_version_members"] == []
    else:
        assert current["candidates"] == ["A"]
        assert scope["status"] == "pending_rescan"
        assert scope["complete"] is False
        assert scope["members"] == []
        prior, = scope["prior_version_members"]
        assert prior["instrument_id"] == "OLD"
        assert prior["observed_at"] == "2026-12-01T21:02:00+08:00"


@pytest.mark.parametrize(
    "scenario", ["new-page-version", "new-page-unversioned", "same-page-version"],
)
def test_partial_rescan_after_closed_board_scope_change_keeps_old_members_prior(
    host, scenario,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    first_page = "2026-12-01T20:30+08:00"
    next_page = (
        first_page if scenario == "same-page-version" else "2026-12-01T21:30+08:00"
    )
    row_a = group("A", version="v1")
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", first_page, [row_a],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD", signals=["温转热"])],
    ))["complete"] is True

    host.tick("2026-12-01T22:00:00")
    intervening = (
        group("A") if scenario == "new-page-unversioned" else group("A", version="v2")
    )
    assert host.skill("board", board(
        "2026-12-01T22:01:00", next_page, [intervening],
    ))["candidates"] == ["A"]
    host.tick("2026-12-01T23:00:00")
    current = host.skill("board", board("2026-12-01T23:01:00", next_page, [row_a]))
    pool = visual_pool_path(host)
    result = export_visual_pool(host, pool, "2026-12-01T23:01:30+08:00")
    assert result.returncode == 0, result.stderr
    pending = json.loads(result.stdout)["classes"]["A"]
    assert pending["status"] == "pending_rescan"
    assert pending["complete"] is False
    assert pending["members"] == []
    prior, = pending["prior_version_members"]
    assert prior["instrument_id"] == "OLD"
    assert current["candidates"] == ["A"]

    assert host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("NEW", signals=["缩量"])], complete=False,
    ))["complete"] is False
    result = export_visual_pool(host, pool, "2026-12-01T23:30:00+08:00")
    assert result.returncode == 0, result.stderr
    scan = json.loads(result.stdout)["classes"]["A"]
    assert scan["complete"] is False
    assert [(row["instrument_id"], row["signals"]) for row in scan["members"]] == [
        ("NEW", ["缩量"]),
    ]
    assert scan["prior_version_members"] == [prior]
    assert prior["observed_at"] == prior["first_observed_at"] == (
        "2026-12-01T21:02:00+08:00"
    )


def test_closed_board_with_unreadable_strength_preserves_completed_scope(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", version="v1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD", signals=["温转热"])],
    ))["complete"] is True

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v2", strength=None)],
    ))["candidates"] == []
    pool = visual_pool_path(host)
    saved = json.loads(pool.read_bytes())["board_observations"][-1]
    assert saved["roster_complete"] is True
    assert saved["roster_names"] == ["A"]
    assert saved["rows"] == []

    host.tick("2026-12-01T23:00:00")
    current = host.skill("board", board(
        "2026-12-01T23:01:00", page, [group("A", strength=85)],
    ))
    result = export_visual_pool(host, pool, "2026-12-01T23:30:00+08:00")
    assert result.returncode == 0, result.stderr
    scan = json.loads(result.stdout)["classes"]["A"]
    assert scan["complete"] is True
    assert [(row["instrument_id"], row["signals"]) for row in scan["members"]] == [
        ("OLD", ["温转热"]),
    ]
    assert scan["prior_version_members"] == []
    assert current["candidates"] == []


@pytest.mark.parametrize(
    "change",
    ["opaque-version-omitted", "removed", "intervening-version", "page", "date"],
)
def test_partial_scans_merge_only_through_compatible_closed_board_scope(host, change):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    first_date = "2026-11-30" if change == "date" else "2026-12-01"
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", equity_board_target(board(
        "2026-12-01T21:01:00", page,
        [group("A", market="US", data_date=first_date, version="v1")],
    ), first_date))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00",
        [member("AAA", data_date=first_date, signals=["温转热"])], complete=False,
    ))["complete"] is False

    if change in ("removed", "intervening-version"):
        intervening = group("B") if change == "removed" else group("A", version="v2")
        host.tick("2026-12-01T22:00:00")
        assert host.skill("board", board(
            "2026-12-01T22:01:00", page, [intervening],
        ))["status"] == "current"

    if change == "page":
        page = "2026-12-01T22:30+08:00"
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", page, [group("A")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("BBB", signals=["缩量"])], complete=False,
    ))["complete"] is False
    exported = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T23:30:00+08:00",
    )
    assert exported.returncode == 0, exported.stderr
    scan = json.loads(exported.stdout)["classes"]["A"]
    assert scan["complete"] is False
    facts = {row["instrument_id"]: row["signals"] for row in scan["members"]}
    if change == "opaque-version-omitted":
        assert facts == {"AAA": ["温转热"], "BBB": ["缩量"]}
        assert scan["prior_version_members"] == []
    else:
        assert facts == {"BBB": ["缩量"]}
        prior, = scan["prior_version_members"]
        assert prior["instrument_id"] == "AAA"
        assert prior["signals"] == ["温转热"]
        assert prior["observed_at"] == "2026-12-01T21:02:00+08:00"


@pytest.mark.parametrize("status", [
    "pending_rescan", "parent_not_applicable", "removed_from_board",
])
def test_class_scope_change_keeps_real_scan_metadata_separate(host, status):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    old_day = "2026-11-30"
    old_iso = "2026-12-01T20:30:00+08:00"
    old_display = "更新日期：12/01 20:30"
    host.tick("2026-12-01T21:00:00")
    first = board(
        "2026-12-01T21:01:00", old_display,
        [group("A", market="US", data_date=old_day, version="v1")],
    ) | {"page_time_iso": old_iso}
    initial = host.skill("board", equity_board_target(first, old_day))
    assert initial["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X", data_date=old_day)],
        page_time_iso=old_iso, member_count=2, removed_count=1,
        removed_evidence="fixture/removed-member",
    ))["complete"] is True
    host.tick("2026-12-01T22:00:00")
    new_iso = "2026-12-01T21:30:00+08:00"
    new_display = "更新时间：12/01 21:30"
    rows = [group("A", market="US", data_date=old_day, version="v2")]
    target = old_day if status == "pending_rescan" else "2026-12-01"
    if status == "removed_from_board":
        rows = [group("B")]
    latest = board("2026-12-01T22:01:00", new_display, rows) | {
        "page_time_iso": new_iso,
    }
    host.skill("board", equity_board_target(latest, target))

    result = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T22:30:00+08:00",
    )
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    section = "historical_classes" if status == "removed_from_board" else "classes"
    scope = exported[section]["A"]
    assert scope["status"] == status
    assert scope["complete"] is False
    assert scope["members"] == scope["stale_members"] == []
    scan_fields = {"tail_seen", "tail_evidence", "member_count", "source", "slot"}
    assert scan_fields.isdisjoint(scope)
    actual = scope["last_scan"]
    assert actual == {
        "slot": actual["slot"], "observed_at": "2026-12-01T21:02:00+08:00",
        "page_timestamp": old_iso, "page_timestamp_display": old_display,
        "row_date": old_day, "version_key": ["class", "v1"], "class_version": "v1",
        "source": "fixture/members", "member_count": 2, "tail_seen": True,
        "tail_evidence": "fixture/member-tail", "complete": True, "removed_count": 1,
        "removed_evidence": "fixture/removed-member",
    }
    assert datetime.fromisoformat(actual["slot"]) == datetime.fromisoformat(
        "2026-12-01T21:00:00+08:00",
    )
    assert scope["observed_at"] == actual["observed_at"]
    assert scope["last_complete_observed_at"] == actual["observed_at"]

    script = SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"
    spec = importlib.util.spec_from_file_location("visual_collection", script)
    collection = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collection)
    assert collection.visual_page_time(
        actual["page_timestamp_display"], actual["page_timestamp"],
    ) == datetime.fromisoformat(old_iso)
    if status == "removed_from_board":
        assert "page_timestamp" not in scope
        assert "page_timestamp_display" not in scope
    else:
        assert scope["page_timestamp"] == new_iso
        assert scope["page_timestamp_display"] == new_display
        assert collection.visual_page_time(
            scope["page_timestamp_display"], scope["page_timestamp"],
        ) == datetime.fromisoformat(new_iso)
        assert exported["board"]["rows"][0]["page_timestamp_display"] == new_display


@pytest.mark.parametrize("change", ["class", "page", "date", "partial", "removed"])
def test_class_exports_follow_cutoff_effective_parent_board(host, change):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    old_day = "2026-11-30" if change == "date" else "2026-12-01"
    version = {} if change == "page" else {"version": "v1"}
    initial = board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A", data_date=old_day, **version), group("B", version="b1")],
    )
    if change == "date":
        initial["rows"][0]["market"] = "US"
        scope = initial["applicability"]
        scope["targets"]["US"] = old_day
        scope["target_evidence"]["US"] = scope["target_evidence"]["BOARD"] | {
            "kind": "equity", "sessions": [old_day], "covered_through": "2026-12-01",
        }
    assert host.skill("board", initial)["candidates"] == ["A", "B"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD", data_date=old_day)],
    ))["complete"] is True
    assert host.skill("members", membership(
        "B", "2026-12-01T21:03:00", [member("B-MEMBER")],
    ))["complete"] is True

    host.tick("2026-12-01T22:00:00")
    next_version = {"version": "v2"} if change in ("class", "partial") else version
    next_board = [group("A", **next_version), group("B", version="b1")]
    if change == "removed":
        next_board = next_board[1:]
    complete = change != "partial"
    result = host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", next_board,
        complete=complete,
    ))
    assert result["status"] == ("current" if complete else "partial")

    pool = visual_pool_path(host)
    earlier = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert earlier.returncode == 0, earlier.stderr
    earlier_export = json.loads(earlier.stdout)
    earlier_scan = earlier_export["classes"]["A"]
    assert earlier_scan["complete"] is True
    assert [row["instrument_id"] for row in earlier_scan["members"]] == ["OLD"]

    later = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert later.returncode == 0, later.stderr
    exported = json.loads(later.stdout)
    assert exported["classes"]["B"]["complete"] is True
    if change == "removed":
        assert "A" not in exported["classes"]
        scan = exported["historical_classes"]["A"]
        assert scan["status"] == "removed_from_board"
        assert scan["removed_by_board_at"] == "2026-12-01T22:01:00+08:00"
    else:
        scan = exported["classes"]["A"]
        assert scan["complete"] is False
        assert scan["status"] == "pending_rescan"
        assert scan["board_observed_at"] == "2026-12-01T22:01:00+08:00"
        assert scan["page_timestamp"] == "2026-12-01T21:30:00+08:00"
        expected = (
            ["page", "2026-12-01T21:30:00+08:00"] if change == "page"
            else ["class", next_version["version"]]
        )
        assert scan["version_key"] == expected
        assert scan["row_date"] == "2026-12-01"
        assert exported["historical_classes"] == {}
    assert scan["complete"] is False
    assert scan["members"] == scan["stale_members"] == []
    assert scan["observed_at"] == scan["last_complete_observed_at"] == (
        "2026-12-01T21:02:00+08:00"
    )
    old, = scan["prior_version_members"]
    assert old["instrument_id"] == "OLD"
    assert old["row_date"] == old_day
    assert old["class_version"] == version.get("version")
    assert old["prior_kind"] == "members"
    assert old["observed_at"] == old["first_observed_at"] == "2026-12-01T21:02:00+08:00"


@pytest.mark.parametrize(
    "earlier_complete", [False, True], ids=["empty", "last-closed"],
)
def test_zero_valid_board_rows_are_retained_as_partial_observations(
    host, earlier_complete,
):
    if earlier_complete:
        host.tick("2026-12-01T21:00:00")
        host.skill("board", board(
            "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A"), group("B")],
        ))
    host.tick("2026-12-01T22:00:00")
    result = host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [], complete=False,
    ))
    assert result["status"] == "partial"
    assert result["candidates"] == []
    pool = visual_pool_path(host)
    assert pool.is_file()
    latest = json.loads(pool.read_bytes())["board_observations"][-1]
    assert (latest["observed_at"], latest["complete"], latest["rows"]) == (
        "2026-12-01T22:01:00+08:00", False, [],
    )
    result = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    merged = exported["board"]
    assert merged["complete"] is False
    assert merged["status"] == "partial"
    expected_rows = ["A", "B"] if earlier_complete else []
    assert [row["name"] for row in merged["rows"]] == expected_rows
    assert merged["partial_rows"] == []
    if earlier_complete:
        assert merged["last_complete_observed_at"] == "2026-12-01T21:01:00+08:00"
        acquisition = exported["board_acquisition"]
        assert acquisition["coverage"] == "complete"
        assert acquisition["observed_at"] == "2026-12-01T21:01:00+08:00"


@pytest.mark.parametrize("version", ["v1", "v2"], ids=["same", "new"])
def test_zero_valid_member_rows_are_retained_as_partial_observations(host, version):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    clock = "2026-12-01T20:30+08:00"
    assert host.skill("board", board(
        "2026-12-01T21:01:00", clock, [group("A", version="v1")],
    ))["candidates"] == ["A"]
    initial_complete = version == "v2"
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD")], complete=initial_complete,
    ))["complete"] is initial_complete
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", clock, [group("A", version=version)],
    ))["candidates"] == ["A"]
    partial = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("UNVERIFIED", strength=150)],
        complete=False,
    ))
    assert partial["status"] == "partial"
    assert partial["members"] == []

    pool = visual_pool_path(host)
    latest = json.loads(pool.read_bytes())["member_observations"][-1]
    assert (latest["observed_at"], latest["complete"], latest["members"]) == (
        "2026-12-01T22:02:00+08:00", False, [],
    )
    result = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert result.returncode == 0, result.stderr
    scan = json.loads(result.stdout)["classes"]["A"]
    assert scan["version_key"] == ["class", version]
    assert scan["observed_at"] == "2026-12-01T22:02:00+08:00"
    assert scan["complete"] is False
    current, prior = scan["members"], scan["prior_version_members"]
    current_codes = [row["instrument_id"] for row in current]
    prior_codes = [row["instrument_id"] for row in prior]
    assert current_codes == ([] if initial_complete else ["OLD"])
    assert prior_codes == (["OLD"] if initial_complete else [])
    assert (current or prior)[0]["observed_at"] == "2026-12-01T21:02:00+08:00"


@pytest.mark.parametrize("old_day", ["2026-11-30", "2026-12-01"])
def test_partial_class_scan_keeps_older_version_members_historical(host, old_day):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    original = board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A", data_date=old_day, version="v1")],
    )
    scope = original["applicability"]
    scope["targets"]["BOARD"] = old_day
    scope["target_evidence"]["BOARD"].update(
        kind="equity", sessions=[old_day], covered_through="2026-12-01",
    )
    assert host.skill("board", original)["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00",
        [member("X", data_date=old_day), member("Y", data_date=old_day)],
    ))["complete"] is True

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00",
        [group("A", version="v2")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("Y")], complete=False,
    ))["complete"] is False
    pool = visual_pool_path(host)
    result = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert result.returncode == 0, result.stderr
    scan = json.loads(result.stdout)["classes"]["A"]
    assert scan["row_date"] == "2026-12-01"
    assert scan["version_key"] == ["class", "v2"]
    assert [(row["instrument_id"], row["data_date"]) for row in scan["members"]] == [
        ("Y", "2026-12-01"),
    ]
    assert scan["stale_members"] == []
    assert scan["members"][0]["first_observed_at"] == "2026-12-01T21:02:00+08:00"
    retired, = scan["prior_version_members"]
    assert retired == member("X", data_date=old_day, strength="83") | {
        "row_date": old_day, "class_version": "v1", "version_key": ["class", "v1"],
        "observed_at": "2026-12-01T21:02:00+08:00", "prior_kind": "members",
        "first_observed_at": "2026-12-01T21:02:00+08:00",
    }

    assert host.skill("members", membership(
        "A", "2026-12-01T22:35:00", [member("Y")],
    ))["complete"] is True
    result = export_visual_pool(host, pool, "2026-12-01T22:40:00+08:00")
    assert result.returncode == 0, result.stderr
    scan = json.loads(result.stdout)["classes"]["A"]
    assert scan["prior_version_members"] == []
    assert [row["instrument_id"] for row in scan["members"]] == ["Y"]
    assert scan["members"][0]["first_observed_at"] == "2026-12-01T21:02:00+08:00"


@pytest.mark.parametrize(
    "restore_tail", [False, True], ids=["exported", "explicit-partial"],
)
def test_partial_member_comparison_proof_cannot_confirm_membership_changes(
    host, restore_tail,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A", version="v1")],
    ))["candidates"] == ["A"]
    reconciliation = {
        "tail_reconciled": True, "reconciliation_evidence": "fixture/member-overlap",
    }
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD"), member("UNCLEAR", strength=150)],
        **reconciliation,
    ))["complete"] is False

    result = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T21:30:00+08:00",
    )
    assert result.returncode == 0, result.stderr
    acquisition = json.loads(result.stdout)["board_acquisition"]
    comparison, = acquisition["hourly_comparison_members"]
    assert comparison["complete"] is False
    if restore_tail:
        # Some retained receipts may still include the original tail metadata.
        comparison.update(reconciliation, tail_seen=True)
    else:
        assert comparison["tail_seen"] is False
        assert not reconciliation.keys() & comparison.keys()
    host.closeout("2026-12-02", acquisition)

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    current = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))
    assert current["complete"] is True
    assert current["changes"] == [{"instrument_id": "NEW", "kind": "current"}]


@pytest.mark.parametrize(
    "later_partial", [False, True], ids=["complete", "later-partial"],
)
def test_board_export_keeps_last_closed_scope_separate_from_partial_rows(
    host, later_partial,
):
    for hour, names in ((21, ["A", "RETIRED"]), (22, ["A", "B"])):
        host.tick(f"2026-12-01T{hour}:00:00")
        host.skill("board", board(
            f"2026-12-01T{hour}:01:00", f"2026-12-01T{hour}:00+08:00",
            [group(name) for name in names],
        ))
    if later_partial:
        host.tick("2026-12-01T23:00:00")
        assert host.skill("board", board(
            "2026-12-01T23:01:00", "2026-12-01T23:00+08:00",
            [group("D")], complete=False,
        ))["status"] == "partial"
    result = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T23:30:00+08:00",
    )
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    merged, acquisition = exported["board"], exported["board_acquisition"]
    assert merged["complete"] is (not later_partial)
    assert merged["status"] == ("partial" if later_partial else "complete")
    assert [row["name"] for row in merged["rows"]] == ["A", "B"]
    assert [row["name"] for row in acquisition["rows"]] == ["A", "B"]
    assert acquisition["coverage"] == "complete"
    assert merged["last_complete_observed_at"] == "2026-12-01T22:01:00+08:00"
    assert merged["rows"][0]["first_applicable_at"] == "2026-12-01T21:01:00+08:00"
    if later_partial:
        new, = merged["partial_rows"]
        assert new["name"] == "D"
        assert new["observed_at"] == "2026-12-01T23:01:00+08:00"
        assert new["first_observed_at"] == new["observed_at"]
    else:
        assert merged["partial_rows"] == []


def test_archive_rejects_corrupted_pool_without_advancing_hourly_state(host):
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T21:00+08:00", [group("A")],
    ))
    pool = visual_pool_path(host)
    tampered = json.loads(pool.read_bytes())
    tampered["board_observations"][0]["rows"][0]["strength"] = 150
    corrupted = json.dumps(tampered).encode()
    pool.write_bytes(corrupted)
    state = pool.parent.parent / ".hourly-visual.json"
    saved_state = state.read_bytes()

    host.tick("2026-12-01T22:00:00")
    host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T22:00+08:00", [group("B")],
    ), expected_error="invalid visual board observation")
    assert pool.read_bytes() == corrupted
    assert state.read_bytes() == saved_state


@pytest.mark.parametrize("operation", ["export", "write"])
def test_visual_pool_rejects_observation_outside_claimed_slot(host, operation):
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:03:00", "2026-12-01T21:00+08:00", [group("A")],
    ))
    pool = visual_pool_path(host)
    contents = json.loads(pool.read_bytes())
    contents["board_observations"][0]["slot"] = "2026-12-01T22:00:00+08:00"
    corrupted = json.dumps(contents).encode()
    pool.write_bytes(corrupted)
    if operation == "write":
        host.tick("2026-12-01T22:00:00")
        host.skill("board", board(
            "2026-12-01T22:01:00", "2026-12-01T22:00+08:00", [group("B")],
        ), expected_error="outside its slot")
        assert pool.read_bytes() == corrupted
    else:
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode != 0
        assert "outside its slot" in result.stderr


@pytest.mark.parametrize("invalid_launch", ["missing", "prelaunch", "mismatch"])
def test_visual_export_checks_actual_launch(host, invalid_launch):
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T21:00+08:00", [group("A")],
    ))
    pool = visual_pool_path(host)
    contents = json.loads(pool.read_bytes())
    actual_launch = "2026-12-01T19:00:00+08:00"
    contents["launched_at"] = actual_launch
    export_launch = actual_launch
    if invalid_launch == "missing":
        export_launch = None
    elif invalid_launch == "prelaunch":
        contents["board_observations"][0].update(
            slot="2026-12-01T18:00:00+08:00", observed_at="2026-12-01T18:01:00+08:00",
            page_timestamp="2026-12-01T18:00:00+08:00",
            page_timestamp_display="2026-12-01T18:00:00+08:00",
        )
    else:
        export_launch = "2026-12-01T19:05:00+08:00"
    pool.write_text(json.dumps(contents))
    result = export_visual_pool(
        host, pool, "2026-12-01T21:30:00+08:00", launched_at=export_launch,
    )
    assert result.returncode != 0


def test_hourly_observation_respects_and_archives_host_launch(host):
    host.tick("2026-12-01T19:00:00")
    actual_launch = "2026-12-01T19:00:00+08:00"
    receipt = host.config / "daily-state/2026-12-02.launch.json"
    contents = json.loads(receipt.read_bytes())
    created = datetime.fromisoformat(actual_launch)
    contents["created_ms"] = int(created.timestamp() * 1000)
    receipt.write_text(json.dumps(contents))
    pool = visual_pool_path(host)
    host.skill("board", board(
        "2026-12-01T18:01:00", "2026-12-01T18:00+08:00", [group("A")],
    ), slot="2026-12-01T18:00:00+08:00", expected_error="falls outside host launch")
    assert not pool.exists()
    assert not (pool.parent.parent / ".hourly-visual.json").exists()
    assert host.skill("board", board(
        "2026-12-01T19:01:00", "2026-12-01T19:00+08:00", [group("A")],
    ))["status"] == "baseline"
    assert json.loads(pool.read_bytes())["launched_at"] == actual_launch
    result = export_visual_pool(
        host, pool, "2026-12-01T19:30:00+08:00", launched_at=actual_launch,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("invalid_launch", [
    "2026-11-30T15:59:00+08:00", "2026-12-02T16:01:00+08:00",
])
def test_hourly_observation_rejects_launch_outside_report_window(host, invalid_launch):
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T21:00+08:00", [group("A")],
    ))
    pool = visual_pool_path(host)
    state = pool.parent.parent / ".hourly-visual.json"
    original_pool, original_state = pool.read_bytes(), state.read_bytes()
    host.tick("2026-12-01T22:00:00")
    receipt = host.config / "daily-state/2026-12-02.launch.json"
    contents = json.loads(receipt.read_bytes())
    created = datetime.fromisoformat(invalid_launch)
    contents["created_ms"] = int(created.timestamp() * 1000)
    receipt.write_text(json.dumps(contents))

    host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T22:00+08:00", [group("B")],
    ), expected_error="falls outside host launch")
    assert pool.read_bytes() == original_pool
    assert state.read_bytes() == original_state


@pytest.mark.parametrize("tamper", [
    "indicator", "missing-calendar", "mismatched-calendar", "group", "class-version",
    "row-date", "different-slot", "applicable-false",
])
def test_visual_pool_rejects_unverified_applicability_or_member_parent(
    host, tmp_path, tamper,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A", version="v1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X")],
    ))["complete"] is True

    pool = visual_pool_path(host)
    cutoff = "2026-12-01T23:30:00+08:00"
    result = export_visual_pool(host, pool, cutoff)
    assert result.returncode == 0, result.stderr
    contents = json.loads(pool.read_bytes())
    parent = contents["board_observations"][-1]
    scan, = contents["member_observations"]
    if tamper == "indicator":
        parent["rows"][0]["indicator"] = "flashing_yellow"
    elif tamper == "applicable-false":
        assert parent["rows"][0]["applicable"] is True
        parent["rows"][0]["applicable"] = False
        contents["member_observations"] = []
    elif tamper == "missing-calendar":
        parent.pop("applicability", None)
    elif tamper == "mismatched-calendar":
        parent["applicability"] = {
            "targets": {"BOARD": "2026-11-30"},
            "target_evidence": {"BOARD": {
                "state": "verified", "kind": "equity",
                "report_date": "2026-12-02", "basis_date": "2026-12-01",
                "sessions": ["2026-11-30"], "covered_through": "2026-12-01",
                "source": "fixture/equity-calendar",
            }},
        }
    elif tamper == "group":
        scan["group"] = "UNLISTED"
    elif tamper == "class-version":
        scan["class_version"] = "FORGED"
    elif tamper == "row-date":
        scan["row_date"] = scan["members"][0]["data_date"] = "2026-11-30"
    else:
        scan.update(
            slot="2026-12-01T22:00:00+08:00", observed_at="2026-12-01T22:02:00+08:00",
        )
    modified = tmp_path / "modified-pool.json"
    modified.write_text(json.dumps(contents))
    modified.chmod(0o600)
    result = export_visual_pool(host, modified, cutoff)
    assert result.returncode != 0
    reason = (
        "unverified applicable board row"
        if tamper in (
            "indicator", "missing-calendar", "mismatched-calendar", "applicable-false",
        )
        else "member observation lacks verified parent board"
    )
    assert reason in result.stderr


@pytest.mark.parametrize("field", ["strength", "row_date", "source"])
def test_reconciled_hourly_board_requires_complete_verified_rows(host, field):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    incomplete = group("B") | {"strength": None}
    if field == "row_date":
        incomplete = group("B")
        del incomplete["row_date"]
    elif field == "source":
        incomplete = group("B") | {"source": ""}
    host.tick("2026-12-01T21:00:00")
    result = host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A"), incomplete],
    ) | {"header_count": 3, "removed_count": 1, "removed_evidence": "fixture/removed"})
    assert result["status"] == "partial"
    assert result["candidates"] == []


@pytest.mark.parametrize("future_day", ["2026-12-02", "2099-01-01"])
def test_reconciled_hourly_board_rejects_rows_newer_than_page(host, future_day):
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-02T00:00:00")
    observed = host.skill("board", board(
        "2026-12-02T00:01:00", "2026-12-01T23:30+08:00",
        [group("A"), group("FUTURE", data_date=future_day)],
    ) | {"header_count": 3, "removed_count": 1, "removed_evidence": "fixture/removed"})
    assert observed["status"] == "partial"
    assert observed["candidates"] == []

    pool = visual_pool_path(host)
    contents = json.loads(pool.read_bytes())
    latest = contents["board_observations"][-1]
    assert latest["complete"] is False
    assert [row["name"] for row in latest["rows"]] == ["A"]
    result = export_visual_pool(host, pool, "2026-12-02T00:30:00+08:00")
    assert result.returncode == 0, result.stderr
    partial_rows = json.loads(result.stdout)["board"]["partial_rows"]
    assert [row["name"] for row in partial_rows] == ["A"]
    latest["rows"].append(group("FUTURE", data_date=future_day) | {"applicable": False})
    pool.write_text(json.dumps(contents))
    result = export_visual_pool(host, pool, "2026-12-02T00:30:00+08:00")
    assert result.returncode != 0
    assert "invalid visual board observation" in result.stderr


def test_partial_acquisition_proves_only_selected_scans_rows(host):
    latest_row = group("B", version="b1")
    for hour, row in ((21, group("A", version="a1")), (22, latest_row)):
        host.tick(f"2026-12-01T{hour}:00:00")
        assert host.skill("board", board(
            f"2026-12-01T{hour}:01:00", f"2026-12-01T{hour}:00+08:00",
            [row], complete=False,
        ))["status"] == "partial"
    pool = visual_pool_path(host)
    result = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert [(row["name"], row["observed_at"]) for row in exported["board"]["rows"]] == [
        ("A", "2026-12-01T21:01:00+08:00"), ("B", "2026-12-01T22:01:00+08:00"),
    ]
    acquisition = exported["board_acquisition"]
    assert acquisition["coverage"] == "partial"
    assert acquisition["observed_at"] == "2026-12-01T22:01:00+08:00"
    assert acquisition["rows"] == [latest_row]

    host.closeout("2026-12-02", acquisition)
    receipt = json.loads((pool.parent / "daily-completion.json").read_bytes())
    assert receipt["collection"] == "partial"
    assert receipt["acquisition"]["rows"] == [
        {"name": "B", "strength": 80, "row_date": "2026-12-01"},
    ]


@pytest.mark.parametrize("tamper", [False, True], ids=["input-null", "stored-null"])
def test_visual_board_version_normalizes_null_before_storage(host, tamper):
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "更新日期：12/01 21:00", [group("A")],
    ) | {
        "page_time_iso": "2026-12-01T21:00:00+08:00",
        "board_version": "explicit-v1" if tamper else None,
    })["status"] == "baseline"
    pool = visual_pool_path(host)
    if tamper:
        contents = json.loads(pool.read_bytes())
        contents["board_observations"][0]["board_version"] = None
        pool.write_text(json.dumps(contents))

    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    if tamper:
        assert result.returncode != 0
        assert "invalid visual board observation" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        acquisition = json.loads(result.stdout)["board_acquisition"]
        assert acquisition["page_timestamp"] == "更新日期：12/01 21:00"
        assert acquisition["board_version"] == "2026-12-01T21:00:00+08:00"
        host.closeout("2026-12-02", acquisition)
        receipt = json.loads((pool.parent / "daily-completion.json").read_bytes())
        assert receipt["collection"] == "complete"
        assert receipt["acquisition"]["board_api_calls"] == 0


@pytest.mark.parametrize("displayed, expected", [
    ("12-01 20:00", "baseline"), ("12-01 21:00", "unknown_version"),
])
def test_hourly_board_verifies_hyphenated_page_display(host, displayed, expected):
    host.tick("2026-12-01T21:00:00")
    page_iso = "2026-12-01T20:00:00+08:00"
    result = host.skill("board", board(
        "2026-12-01T21:01:00", displayed, [group("A")],
    ) | {"page_time_iso": page_iso})
    assert result["status"] == expected
    pool = visual_pool_path(host)
    if expected == "unknown_version":
        assert not pool.exists()
    else:
        exported = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert exported.returncode == 0, exported.stderr
        acquisition = json.loads(exported.stdout)["board_acquisition"]
        assert acquisition["coverage"] == "complete"
        assert acquisition["page_timestamp"] == displayed
        assert acquisition["page_time_iso"] == page_iso


@pytest.mark.parametrize("observation", ["board_observations", "member_observations"])
@pytest.mark.parametrize("operation", ["export", "write"])
def test_visual_pool_rejects_contradictory_display_timestamp(
    host, observation, operation,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "更新时间：12/01 21:00", [group("A")],
    ) | {"page_time_iso": "2026-12-01T21:00:00+08:00"})["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X")],
        page_time_iso="2026-12-01T21:00:00+08:00",
    ))["complete"] is True
    pool = visual_pool_path(host)
    contents = json.loads(pool.read_bytes())
    assert contents[observation][-1]["page_timestamp"] == "2026-12-01T21:00:00+08:00"
    contents[observation][-1]["page_timestamp_display"] = "2026-12-01T23:00:00+08:00"
    corrupted = json.dumps(contents).encode()
    pool.write_bytes(corrupted)
    if operation == "export":
        result = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
        assert result.returncode != 0
        assert "inconsistent page_timestamp_display" in result.stderr
    else:
        state = pool.parent.parent / ".hourly-visual.json"
        saved_state = state.read_bytes()
        host.tick("2026-12-01T22:00:00")
        host.skill("board", board(
            "2026-12-01T22:01:00", "2026-12-01T22:00+08:00", [group("B")],
        ), expected_error="inconsistent page_timestamp_display")
        assert pool.read_bytes() == corrupted
        assert state.read_bytes() == saved_state


def test_hourly_tail_reconciliation_requires_its_own_evidence(host):
    host.tick("2026-12-01T21:00:00")
    result = host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T21:00+08:00", [group("A"), group("B")],
    ) | {
        "header_count": 90,
        "tail_reconciled": True,
        "removed_evidence": "fixture/removed",
    })
    assert result["status"] == "partial"
    assert result["candidates"] == []


@pytest.mark.parametrize("opaque_version", [True, False], ids=["class", "page"])
def test_comparison_members_match_selected_board_version(host, opaque_version):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    v1 = {"version": "v1"} if opaque_version else {}
    v2 = {"version": "v2"} if opaque_version else {}
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A", **v1), group("B", strength=50)],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD")],
    ))["complete"] is True

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00",
        [group("A", **v2), group("B", strength=None)],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))["complete"] is True

    result = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T22:30:00+08:00",
    )
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    acquisition = exported["board_acquisition"]
    assert exported["board"]["complete"] is False
    assert acquisition["coverage"] == "complete"
    assert acquisition["observed_at"] == "2026-12-01T21:01:00+08:00"
    scans = acquisition["hourly_comparison_members"]
    assert [scan["observed_at"] for scan in scans] == ["2026-12-01T21:02:00+08:00"]
    assert [row["instrument_id"] for row in scans[0]["members"]] == ["OLD"]
    assert scans[0]["version_key"] == (
        ["class", "v1"] if opaque_version else ["page", "2026-12-01T20:30:00+08:00"]
    )
    active = exported["classes"]["A"]
    assert active["complete"] is True
    assert [row["instrument_id"] for row in active["members"]] == ["NEW"]
    assert active["version_key"] == (
        ["class", "v2"] if opaque_version else ["page", "2026-12-01T21:30:00+08:00"]
    )


@pytest.mark.parametrize("redirected", ["_evidence", "reports"])
def test_visual_archive_rejects_symlinked_evidence_ancestor(host, tmp_path, redirected):
    host.tick("2026-12-01T21:00:00")
    directory = host.root / "reports"
    if redirected == "_evidence":
        directory /= "_evidence"
    directory.parent.mkdir(parents=True, exist_ok=True)
    target = tmp_path / "redirected"
    if directory.exists():
        directory.rename(target)
    else:
        target.mkdir(mode=0o700)
    directory.symlink_to(target, target_is_directory=True)
    original = set(target.rglob("*"))
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T21:00+08:00", [group("A")],
    ), expected_error="symlink")
    assert set(target.rglob("*")) == original


@pytest.mark.parametrize("redirected", ["input", "parent", "lock", "output"])
def test_visual_export_rejects_symlinked_paths(host, tmp_path, redirected):
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T21:00+08:00", [group("A")],
    ))
    pool = visual_pool_path(host)
    extra = ()
    if redirected == "input":
        alias = tmp_path / "alias.json"
        alias.symlink_to(pool)
        pool = alias
    elif redirected == "parent":
        alias = tmp_path / "alias"
        alias.symlink_to(pool.parent, target_is_directory=True)
        pool = alias / pool.name
    else:
        target = tmp_path / "target"
        target.write_bytes(b"preserve")
        if redirected == "lock":
            lock = pool.with_suffix(".json.lock")
            lock.unlink()
            lock.symlink_to(target)
        else:
            alias = tmp_path / "output.json"
            alias.symlink_to(target)
            extra = ("--output", str(alias))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00", extra=extra)
    assert result.returncode != 0
    assert "symlink" in result.stderr


@pytest.mark.parametrize("redirected", ["input", "output-parent", "output-grandparent"])
def test_visual_export_rejects_symlinked_ancestors(host, tmp_path, redirected):
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T21:00+08:00", [group("A")],
    ))
    pool = visual_pool_path(host)
    target = tmp_path / "actual"
    (target / "nested").mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(target, target_is_directory=True)
    extra = ()
    if redirected == "input":
        (target / "nested" / pool.name).write_bytes(pool.read_bytes())
        pool = alias / "nested" / pool.name
    else:
        destination = alias if redirected == "output-parent" else alias / "nested"
        extra = ("--output", os.path.relpath(destination / "output.json"))
    before = set(target.rglob("*"))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00", extra=extra)
    assert result.returncode != 0
    assert "symlink" in result.stderr
    assert set(target.rglob("*")) == before


@pytest.mark.parametrize("target", ["input", "lock", "output"])
def test_visual_export_requires_regular_files(host, target):
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T21:00+08:00", [group("A")],
    ))
    pool = visual_pool_path(host)
    extra = ()
    if target == "output":
        invalid = pool.with_name("output.json")
        os.mkfifo(invalid, 0o600)
        extra = ("--output", str(invalid))
    else:
        invalid = pool if target == "input" else pool.with_suffix(".json.lock")
        invalid.unlink()
        invalid.mkdir()
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00", extra=extra)
    assert result.returncode != 0
    assert "regular file" in result.stderr
    assert invalid.is_fifo() if target == "output" else invalid.is_dir()


@pytest.mark.parametrize("target", ["lock", "lock-alias"])
def test_visual_export_paths_must_be_distinct_from_pool_lock(host, monkeypatch, target):
    pool, value = archived_class_scan(host)
    lock = pool.with_suffix(".json.lock")
    output = lock
    if target == "lock-alias":
        output = lock.with_name("other.json")
        os.link(lock, output)
    before = lock.stat()
    script = SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"
    spec = importlib.util.spec_from_file_location("visual_collection", script)
    collection = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collection)
    writes = []
    monkeypatch.setattr(collection, "save_in_dir", lambda *args: writes.append(args))
    args = SimpleNamespace(
        day=value["report_date"], launch=value["launch"],
        launched_at=value["launched_at"],
        cutoff="2026-12-01T21:30:00+08:00", input=pool, output=output,
    )

    with pytest.raises(ValueError, match="must differ"):
        collection.export_visual_evidence(args)
    assert writes == []
    assert os.path.samestat(before, lock.stat())
    assert os.path.samestat(before, output.stat())
    assert lock.read_bytes() == b""


def test_hourly_observation_input_must_be_distinct_from_state_lock(host):
    pool, value = archived_class_scan(host)
    state = pool.parent.parent / ".hourly-visual.json"
    lock = state.with_suffix(".json.lock")
    snapshot = state.read_bytes()
    before = lock.stat()
    script = SERVICE / ".agents/skills/trend-v3-daily-report/hourly_visual.py"
    result = host.run([
        sys.executable, str(script), "--state", str(state),
        "--slot", "2026-12-01T21:00:00+08:00", "--day", value["report_date"],
        "--launch", value["launch"], "board", str(lock),
    ], capture_output=True, text=True, timeout=10,
        env=os.environ | {"HOME": str(host.root.parents[2])},
    )
    assert result.returncode != 0
    assert "must differ" in result.stderr
    assert os.path.samestat(before, lock.stat())
    assert lock.read_bytes() == b""
    assert state.read_bytes() == snapshot


@pytest.mark.parametrize("target", ["missing", "ancestor", "state", "nonregular"])
def test_hourly_status_checks_evidence_path_without_creating_it(host, target):
    host.tick("2026-12-01T21:00:00")
    evidence = visual_pool_path(host).parent.parent
    state = evidence / ".hourly-visual.json"
    assert not evidence.exists()
    if target == "missing":
        assert host.skill("status", {})["status"] == "ready"
        assert not evidence.exists()
        return

    evidence.parent.mkdir(parents=True, exist_ok=True)
    destination = host.root / "fixture-target"
    if target == "ancestor":
        destination.mkdir()
        evidence.symlink_to(destination, target_is_directory=True)
    else:
        evidence.mkdir()
        if target == "state":
            destination.write_text("{}")
            state.symlink_to(destination)
        else:
            state.mkdir()
    expected_error = "regular file" if target == "nonregular" else "symlink"
    host.skill("status", {}, expected_error=expected_error)


def test_incremental_visual_pool_survives_login_stop_for_cutoff_export(host, tmp_path):
    host.tick("2026-12-01T16:00:00")
    # Use a closed baseline with its own class to establish the page watermark.
    assert host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))["status"] == "baseline"
    host.tick("2026-12-01T21:00:00")
    rows = [group("大类A", version="a1"), group("大类B", version="b1")]
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", rows,
    ))["candidates"] == ["大类A", "大类B"]
    assert host.skill("members", membership(
        "大类A", "2026-12-01T21:02:00", [member("AAA")],
    ))["complete"] is True
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T20:30+08:00", rows,
    ))["candidates"] == ["大类B"]
    assert host.skill("members", membership(
        "大类B", "2026-12-01T22:02:00", [member("BBB")],
    ))["complete"] is True
    host.tick("2026-12-02T01:00:00")
    assert host.skill("board", {
        "observed_at": "2026-12-02T01:01:00+08:00", "blocker": "login_security",
        "source": "fixture/login",
    })["status"] == "login_security"

    pool = host.root / "reports/_evidence/2026-12-02/visual-evidence-pool.json"
    assert pool.is_file()
    assert len(list(host.root.rglob("*hourly*.json"))) == 1
    cutoff = "2026-12-02T08:30:00+08:00"
    result = export_visual_pool(host, pool, cutoff)
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert exported["board_api_calls"] == 0
    assert exported["board"]["complete"] is True
    rows = {row["name"]: row for row in exported["board"]["rows"]}
    for name, code, at in (
        ("大类A", "AAA", "2026-12-01T21:02:00+08:00"),
        ("大类B", "BBB", "2026-12-01T22:02:00+08:00"),
    ):
        assert rows[name]["first_observed_at"] == "2026-12-01T21:01:00+08:00"
        scan = exported["classes"][name]
        assert scan["observed_at"] == at
        assert [row["instrument_id"] for row in scan["members"]] == [code]

    acquisition = exported["board_acquisition"]
    skill = SERVICE / ".agents/skills/trend-v3-daily-report"
    context = tmp_path / "context.json"
    context.write_text(json.dumps({"mode": "fresh", "completed_at": cutoff}))
    proof = tmp_path / "board.json"
    proof.write_text(json.dumps(acquisition))
    receipt = tmp_path / "completion.json"
    result = host.run([
        sys.executable, str(skill / "collection.py"), "closeout", str(context),
        "--proof", str(proof), "--day", "2026-12-02", "--launch", exported["launch"],
        "--launched-at", "2026-12-01T16:00:00+08:00", "--state", str(receipt),
    ], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    closed = json.loads(receipt.read_bytes())
    assert closed["collection"] == "complete"
    assert closed["acquisition"]["board_api_calls"] == 0
    projected_rows = closed["acquisition"]["rows"]

    projection = tmp_path / "reader-projection.json"
    projection.write_text(json.dumps({
        "date": "2026-12-02", "board_date": "2026-12-01", "cutoff": cutoff,
        "board_version": acquisition["board_version"], "selection_mode": "threshold-v1",
        "collection": {"parent_board": {
            "state": "verified", "complete": True,
            "source": acquisition["page_evidence"],
            "data_date": "2026-12-01",
            "version": acquisition["board_version"],
            "observed_at": acquisition["observed_at"],
                "row_count": len(projected_rows), "groups": projected_rows,
        }},
        "short": [],
        "long": [
            {
                "name": name, "seat": seat, "board_strength": rows[name]["strength"],
                "data_date": scan["row_date"],
                "direct": [
                    {"code": row["instrument_id"], "name": row["instrument_id"],
                     "trend": row["temperature"], "direct_verified": True, **row}
                    for row in scan["members"]
                ],
                "coverage": {
                    "state": "complete",
                    "instrument_ids": [row["instrument_id"] for row in scan["members"]],
                },
            }
            for seat, (name, scan) in enumerate(exported["classes"].items(), 1)
        ],
    }))
    result = host.run([
        sys.executable, str(skill / "collection.py"), "assess", str(projection),
    ], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    pending = json.loads(result.stdout)["pending"]
    assert "完整独立母榜待核" not in pending
    assert all("成分及查询覆盖待核" not in reason for reason in pending)
    html = tmp_path / "report.html"
    result = host.run([
        sys.executable, str(skill / "render_report.py"), str(projection), str(html),
    ], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert all(name in html.read_text() for name in ("大类A", "大类B"))


def test_incremental_visual_pool_enforces_cutoff_day_launch_and_tamper_guards(
    host, tmp_path,
):
    host.tick("2026-12-01T16:00:00")
    assert host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))["status"] == "baseline"
    evening_rows = [
        group("大类A", strength=82, version="a1"), group("大类B", version="b1"),
    ]
    for hour, name, code in ((21, "大类A", "AAA"), (22, "大类B", "BBB")):
        slot = f"2026-12-01T{hour}:"
        host.tick(slot + "00:00")
        assert name in host.skill("board", board(
            slot + "01:00", "2026-12-01T20:30+08:00", evening_rows,
        ))["candidates"]
        assert host.skill("members", membership(
            name, slot + "02:00", [member(code, strength=80)],
        ))["complete"] is True

    latest = board(
        "2026-12-02T10:01:00", "2026-12-02T09:30+08:00",
        [group("大类A", strength=91, version="a2"), evening_rows[1]],
    )
    host.tick("2026-12-02T10:00:00")
    assert host.skill("board", latest)["candidates"] == ["大类A"]
    assert host.skill("members", membership(
        "大类A", "2026-12-02T10:02:00", [member("AAA", strength=92)],
    ))["complete"] is True

    pool = host.root / "reports/_evidence/2026-12-02/visual-evidence-pool.json"
    morning = "2026-12-02T08:30:00+08:00"
    later = "2026-12-02T11:00:00+08:00"
    earlier = "2026-12-01T21:30:00+08:00"
    for cutoff, board_strength, member_strength, version, at, has_b in (
        (morning, 82, "80", "a1", "2026-12-01T21:02:00+08:00", True),
        (later, 91, "92", "a2", "2026-12-02T10:02:00+08:00", True),
        (earlier, 82, "80", "a1", "2026-12-01T21:02:00+08:00", False),
    ):
        result = export_visual_pool(host, pool, cutoff)
        assert result.returncode == 0, result.stderr
        exported = json.loads(result.stdout)
        rows = {row["name"]: row for row in exported["board"]["rows"]}
        assert rows["大类A"]["strength"] == board_strength
        expected_board_at = {
            morning: "2026-12-01T22:01:00+08:00",
            later: "2026-12-02T10:01:00+08:00",
            earlier: "2026-12-01T21:01:00+08:00",
        }[cutoff]
        assert rows["大类A"]["observed_at"] == expected_board_at
        classes = exported["classes"]
        assert set(classes) == ({"大类A", "大类B"} if has_b else {"大类A"})
        assert classes["大类A"]["observed_at"] == at
        assert classes["大类A"]["class_version"] == version
        assert classes["大类A"]["first_observed_at"] == "2026-12-01T21:02:00+08:00"
        assert classes["大类A"]["members"][0]["strength"] == member_strength
        if has_b:
            assert classes["大类B"]["observed_at"] == "2026-12-01T22:02:00+08:00"

    assert export_visual_pool(
        host, pool, "2026-12-03T08:30:00+08:00", day="2026-12-03",
        extra=("--launched-at", "2026-12-02T16:00:00+08:00"),
    ).returncode != 0
    assert export_visual_pool(host, pool, morning, launch="b" * 32).returncode != 0
    original = pool.read_bytes()
    tampered = tmp_path / "tampered-pool.json"
    for field, invalid in (
        ("launch", "b" * 32),
        ("observed_at", "2026-12-02T16:00:00+08:00"),
        ("rows", [latest["rows"][0] | {"strength": 150, "applicable": True}]),
    ):
        contents = json.loads(original)
        contents["board_observations"][-1][field] = invalid
        tampered.write_text(json.dumps(contents))
        tampered.chmod(0o600)
        result = export_visual_pool(host, tampered, morning)
        assert result.returncode != 0, f"accepted tampered {field}"

    different_launch = json.loads(original) | {"launch": "b" * 32}
    encoded = json.dumps(different_launch).encode()
    pool.write_bytes(encoded)
    host.tick("2026-12-02T12:00:00")
    host.skill("board", latest | {"observed_at": "2026-12-02T12:01:00+08:00"},
               expected_error="pool identity or schema mismatch")
    assert pool.read_bytes() == encoded


def test_hourly_member_collection_respects_class_strength_boundaries(host):
    host.tick("2026-12-01T16:00:00")
    baseline = [group("美元", data_date="2026-11-30")]
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T09:30+08:00", baseline,
    ))
    host.tick("2026-12-02T08:00:00")
    host.tick("2026-12-02T11:00:00")
    rows = [
        group("A", strength=82), group("B", strength=80), group("C", strength=19),
        group("D", strength=0), group("E", strength=77), group("F", strength=20),
        group("G", strength=None), group("H", strength=80, indicator="flashing_yellow"),
    ]
    result = host.skill("board", board(
        "2026-12-02T11:01:00", "2026-12-02T10:30+08:00", rows,
    ))
    assert result["candidates"] == ["A", "B", "C", "D"]
    for name in result["candidates"]:
        assert host.skill("members", membership(
            name, "2026-12-02T11:02:00", [member(name)],
        ))["complete"] is True
    for name in ("E", "F", "G", "H"):
        assert host.skill("members", membership(
            name, "2026-12-02T11:02:00", [member(name)],
        ))["complete"] is False


@pytest.mark.parametrize(
    "tie", ["compatible", "null-row-date", "different-sources", "strength-conflict",
            "signal-conflict",
            "extra-partial", "stale-conflict", "all-partial"],
)
def test_member_changes_resolve_same_time_daily_comparisons(host, tie):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A", version="v1")],
    ))["candidates"] == ["A"]
    first = [member(
        "X", strength="80.00",
        data_date="2026-11-30" if tie == "stale-conflict" else "2026-12-01",
    )]
    if tie == "different-sources":
        first[0]["source"] = "fixture/screenshot-partial"
    if tie == "extra-partial":
        first.append(member("W"))
    first_scan = host.skill("members", membership(
        "A", "2026-12-01T21:02:00", first, complete=False,
    ))
    assert first_scan["complete"] is False
    second_complete = tie != "all-partial"
    strength_x = 90 if tie in ("strength-conflict", "stale-conflict") else 80
    second = [member("Y", strength=85)]
    if second_complete:
        second.insert(0, member("X", strength=strength_x))
        if tie == "different-sources":
            second[0]["source"] = "fixture/screenshot-complete"
        if tie == "signal-conflict":
            second[0]["signals"] = ["温转热"]
    second_scan = host.skill("members", membership(
        "A", "2026-12-01T21:02:00", second, complete=second_complete,
    ))
    comparable = tie in ("compatible", "null-row-date", "different-sources")
    assert second_scan["complete"] is comparable
    result = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T21:30:00+08:00",
    )
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)["board_acquisition"]
    proofs = receipt["hourly_comparison_members"]
    assert [scan["complete"] for scan in proofs] == [False, comparable]
    assert [scan["tail_seen"] for scan in proofs] == [False, second_complete]
    if tie == "null-row-date":
        receipt["hourly_comparison_members"][0]["row_date"] = None
    host.closeout("2026-12-02", receipt)

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    current = host.skill("members", membership(
        "A", "2026-12-01T22:02:00",
        [member("X", strength=(
            90 if tie in ("extra-partial", "different-sources", "signal-conflict")
            else strength_x
         )),
         member("Y", strength=91 if tie == "all-partial" else 85), member("Z")],
    ))
    assert current["complete"] is True
    expected = [
        {"instrument_id": "X", "kind": "current"},
        {"instrument_id": "Y", "kind": "current"},
        {"instrument_id": "Z", "kind": "current"},
    ]
    if comparable:
        expected[2]["kind"] = "added"
        if tie == "different-sources":
            expected[0].update(kind="changed", fields=["strength"])
    elif tie == "all-partial":
        expected[1].update(kind="changed", fields=["strength"])
    assert current["changes"] == expected


@pytest.mark.parametrize(
    "reverse", [False, True], ids=["partial-first", "complete-first"],
)
def test_unversioned_hourly_board_detects_tied_scan_conflict_in_either_order(
    host, reverse,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A")],
    ))["candidates"] == ["A"]
    at = "2026-12-01T21:02:00"
    partial = membership("A", at, [member("X", strength=80)], complete=False)
    complete = membership("A", at, [member("X", strength=90)], class_version="v1")
    first, second = (complete, partial) if reverse else (partial, complete)
    assert host.skill("members", first)["complete"] is reverse
    result = host.skill("members", second)
    assert result["status"] == "partial"
    assert result["complete"] is False
    assert result["members"] == result["changes"] == []
    assert result["conflicting_members"] == [{
        "market": "US", "instrument_type": "ETF", "instrument_id": "X",
        "observed_at": at + "+08:00", "status": "conflicting",
    }]
    state_path = visual_pool_path(host).parent.parent / ".hourly-visual.json"
    state = json.loads(state_path.read_bytes())
    for field in ("completed", "completed_dates", "class_versions"):
        assert "A" not in state[field]
    assert "A" in state["active"]["candidates"]

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v1")],
    ))["candidates"] == ["A"]


@pytest.mark.parametrize(
    "case", ["missing-map", "missing-class", "scope-break", "legacy-scope-break"],
)
def test_hourly_recheck_handles_missing_or_interrupted_completion(host, case):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A")],
    ))["candidates"] == ["A"]
    at = "2026-12-01T21:02:00"
    assert host.skill("members", membership(
        "A", at, [member("X")], class_version="v1",
    ))["complete"] is True
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    state = json.loads(state_path.read_bytes())
    assert state["completed"]["A"] == ["class", "v1"]
    scope_break = case in ("scope-break", "legacy-scope-break")
    if case == "legacy-scope-break":
        completions = state["active"].pop("completions")
        del completions["A"]["previous_class_version"]
        state["active"]["page_completions"] = completions
        state_path.write_text(json.dumps(state))
    if scope_break:
        value = json.loads(pool.read_bytes())
        earlier = value["board_observations"][-1]
        value["board_observations"].append(earlier | {
            "observed_at": "2026-12-01T21:10:00+08:00",
            "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
        })
        pool.write_text(json.dumps(value))
    else:
        if case == "missing-map":
            del state["completed"]
        else:
            del state["completed"]["A"]
        state_path.write_text(json.dumps(state))

    tied = host.skill("members", membership("A", at, [member("X")], complete=False))
    if not scope_break:
        assert tied == {"status": "unverified", "complete": False}
        return
    assert tied["status"] == "partial"
    assert tied["complete"] is False
    assert tied["members"] == tied["changes"] == tied["stale_members"] == []
    saved = json.loads(state_path.read_bytes())
    for field in ("completed", "completed_dates", "class_versions"):
        assert "A" not in saved[field]
    for field in ("completions", "page_completions"):
        assert "A" not in saved["active"].get(field, {})
    assert "A" in saved["active"]["candidates"]


def start_hourly_candidate(host, version=None, *, roster_extra=()):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30:00+08:00"
    result = host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", version=version), *roster_extra],
    ))
    assert result["candidates"] == ["A"]
    return page


@pytest.mark.parametrize(
    "reverse", [False, True], ids=["partial-first", "complete-first"],
)
@pytest.mark.parametrize("case", ["explicit-conflict", "incompatible", "page-complete"])
def test_hourly_reconciles_exact_time_batch_in_either_order(host, case, reverse):
    board_version = "v1" if case == "explicit-conflict" else None
    page = start_hourly_candidate(host, board_version)
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    if board_version:
        state = json.loads(state_path.read_bytes())
        state["class_versions"]["A"] = ["v0", "2026-12-01"]
        state_path.write_text(json.dumps(state))
    at = "2026-12-01T21:02:00"
    partial = membership(
        "A", at, [member("X", strength=90 if case == "page-complete" else 80)],
        class_version="v2" if case == "incompatible" else "v1", complete=False,
    )
    complete = membership(
        "A", at, [member("X", strength=90)],
        class_version=None if case == "page-complete" else "v1",
    )
    first, second = (complete, partial) if reverse else (partial, complete)
    assert host.skill("members", first)["complete"] is reverse
    if board_version:
        wrong = host.skill("members", membership(
            "A", at, [member("WRONG")], class_version="v2",
        ))
    result = host.skill("members", second)
    reconciled = case == "page-complete"
    assert result["status"] == ("complete" if reconciled else "partial")
    assert result["complete"] is reconciled
    assert [row["instrument_id"] for row in result["members"]] == (
        ["X"] if reconciled else []
    )
    assert [row["instrument_id"] for row in result.get("conflicting_members", [])] == (
        ["X"] if board_version else []
    )
    archived = json.loads(pool.read_bytes())["member_observations"]
    if board_version:
        assert wrong == {"status": "version_unverified", "complete": False}
    assert len(archived) == 2
    assert {scan.get("class_version") for scan in archived} == {
        first["class_version"], second["class_version"],
    }
    if case == "incompatible":
        assert [scan["class_version"] for scan in archived] == ["v1", "v2"]
    state = json.loads(state_path.read_bytes())
    if reconciled:
        assert state["completed"]["A"] == ["page", page]
        assert "A" not in state["class_versions"]
        assert state["active"]["candidates"] == {}
    else:
        assert "A" not in state["completed"]
        assert "A" not in state["completed_dates"]
        assert state["class_versions"].get("A") == (
            ["v0", "2026-12-01"] if board_version else None
        )
        assert list(state["active"]["candidates"]) == ["A"]
    exported = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert exported.returncode == 0, exported.stderr
    assert json.loads(exported.stdout)["classes"]["A"]["complete"] is reconciled

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v1")],
    ))["candidates"] == ["A"]
    if reconciled:
        exported = export_visual_pool(host, pool, "2026-12-01T22:01:30+08:00")
        assert exported.returncode == 0, exported.stderr
        assert json.loads(exported.stdout)["classes"]["A"]["status"] == "pending_rescan"
    else:
        assert host.skill("members", membership(
            "A", "2026-12-01T22:02:00", [member("X", strength=90)],
        ))["complete"] is True


@pytest.mark.parametrize(
    "case", ["reconfirmed", "removed-before", "stale-companion", "later-live"],
)
def test_recovered_exact_time_submission_respects_remaining_completion(host, case):
    page = start_hourly_candidate(host)
    at = "2026-12-01T21:02:00"
    assert host.skill("members", membership(
        "A", at, [member("X", strength=90)], class_version="v1",
    ))["complete"] is True
    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    earlier = value["board_observations"][-1]
    explicit = earlier | {"rows": [earlier["rows"][0] | {"version": "v1"}]}
    if case == "reconfirmed":
        extra = explicit | {"observed_at": "2026-12-01T21:05:00+08:00"}
    elif case == "removed-before":
        extra = earlier | {
            "observed_at": "2026-12-01T21:01:30+08:00",
            "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
        }
    else:
        extra = explicit | {"observed_at": "2026-12-01T21:00:30+08:00"}
    value["board_observations"].append(extra)
    if case == "later-live":
        scan, = value["member_observations"]
        value["member_observations"].append(scan | {
            "observed_at": "2026-12-01T21:20:00+08:00", "complete": False,
            "tail_seen": False, "tail_evidence": None, "member_count": 2,
            "members": [member("X", strength=80)],
        })
    pool.write_text(json.dumps(value))
    tied = host.skill("members", membership(
        "A", at, [member("X", strength=90)], complete=False,
        class_version="v2" if case in ("stale-companion", "later-live") else None,
    ))
    assert tied["status"] == ("complete" if case == "reconfirmed" else "partial")
    assert tied["complete"] is (case == "reconfirmed")
    state_path = pool.parent.parent / ".hourly-visual.json"
    state = json.loads(state_path.read_bytes())
    if case in ("removed-before", "later-live"):
        assert "A" not in state["completed"]
        assert "A" not in state["completed_dates"]
        assert "A" not in state["class_versions"]
        assert "A" not in state["active"]["completions"]
        assert "A" in state["active"]["candidates"]
        host.tick("2026-12-01T22:00:00")
        assert host.skill("board", board(
            "2026-12-01T22:01:00", page, [group("A", version="v1")],
        ))["candidates"] == ["A"]
    else:
        assert state["completed"]["A"] == ["class", "v1"]
        assert state["class_versions"]["A"] == ["v1", "2026-12-01"]
        assert state["active"]["candidates"] == {}
        if case == "stale-companion":
            assert tied["members"] == tied["changes"] == []


@pytest.mark.parametrize(
    "versions", [("v1", "v2"), ("v2", "v1")], ids=["v1-first", "v2-first"],
)
def test_unresolved_hourly_tie_uses_later_live_batch_in_either_order(host, versions):
    start_hourly_candidate(host)
    assert host.skill("members", membership(
        "A", "2026-12-01T21:20:00", [member("LATER_V1")],
        class_version="v1", complete=False,
    ))["complete"] is False
    for version in versions:
        tied = host.skill("members", membership(
            "A", "2026-12-01T21:03:00", [member(f"EARLY_{version}")],
            class_version=version, complete=False,
        ))
    assert tied["status"] == "partial"
    assert tied["complete"] is False
    assert [row["instrument_id"] for row in tied["members"]] == ["LATER_V1"]
    assert tied["changes"] == [{"instrument_id": "LATER_V1", "kind": "current"}]


def test_hourly_archive_orders_tied_explicit_scans_across_equivalent_offsets(host):
    start_hourly_candidate(host)
    at = "2026-12-01T21:03:00"
    assert host.skill("members", membership(
        "A", at, [member("X", strength=80)], class_version="v2", complete=False,
    ))["complete"] is False
    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    scan, = value["member_observations"]
    scan.update(
        observed_at="2026-12-01T13:03:00+00:00",
        page_timestamp="2026-12-01T12:30:00+00:00",
        page_timestamp_display="2026-12-01T12:30:00+00:00",
    )
    pool.write_text(json.dumps(value))
    tied = host.skill("members", membership(
        "A", at, [member("X", strength=90)], class_version="v1",
    ))
    assert tied["status"] == "partial"
    assert tied["complete"] is False
    assert tied["members"] == []
    archived = json.loads(pool.read_bytes())["member_observations"]
    assert [scan["class_version"] for scan in archived] == ["v1", "v2"]
    assert archived[1]["observed_at"] == "2026-12-01T13:03:00+00:00"
    assert archived[1]["page_timestamp"] == "2026-12-01T12:30:00+00:00"


def test_backfilled_explicit_scan_does_not_borrow_later_page_scan_after_scope_change(
    host,
):
    start_hourly_candidate(host)
    assert host.skill("members", membership(
        "A", "2026-12-01T21:20:00", [member("LATER_V1")], complete=False,
    ))["complete"] is False
    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    earlier = value["board_observations"][-1]
    value["board_observations"].extend([
        earlier | {
            "observed_at": "2026-12-01T21:05:00+08:00",
            "rows": [earlier["rows"][0] | {"version": "v1"}],
        },
        earlier | {"observed_at": "2026-12-01T21:10:00+08:00"},
    ])
    pool.write_text(json.dumps(value))
    result = host.skill("members", membership(
        "A", "2026-12-01T21:03:00", [member("BACKFILL_V2")], class_version="v2",
    ))
    assert result["status"] == "partial"
    assert result["complete"] is False
    assert result["members"] == result["changes"] == []


def test_incompatible_comparison_versions_leave_prior_members_unknown(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A")],
    ))["candidates"] == ["A"]
    for version, code, strength in (("v1", "X", 80), ("v2", "Y", 95)):
        assert host.skill("members", membership(
            "A", "2026-12-01T21:02:00", [member(code, strength=strength)],
            class_version=version, complete=False,
        ))["complete"] is False

    pool = visual_pool_path(host)
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    current = exported["classes"]["A"]
    assert current["status"] == "partial"
    assert current["complete"] is False
    assert current["members"] == []
    acquisition = exported["board_acquisition"]
    assert {
        (scan["class_version"], scan["members"][0]["instrument_id"])
        for scan in acquisition["hourly_comparison_members"]
    } == {("v1", "X"), ("v2", "Y")}
    host.closeout("2026-12-02", acquisition)

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v3")],
    ))["candidates"] == ["A"]
    latest = host.skill("members", membership(
        "A", "2026-12-01T22:02:00",
        [member("X", strength=83), member("Y", strength=84)],
    ))
    assert latest["complete"] is True
    assert latest["changes"] == [
        {"instrument_id": "X", "kind": "current"},
        {"instrument_id": "Y", "kind": "current"},
    ]


def test_backdated_complete_scan_cannot_close_newer_member_conflict(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    row_a = group("A", version="v1")
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [row_a],
    ))["candidates"] == ["A"]
    for strength in (80, 90):
        assert host.skill("members", membership(
            "A", "2026-12-01T21:20:00", [member("X", strength=strength)],
            complete=False,
        ))["complete"] is False

    result = host.skill("members", membership(
        "A", "2026-12-01T21:03:00",
        [member("X", strength=85), member("Y", strength=85)],
    ))
    assert result["status"] == "partial"
    assert result["complete"] is False
    assert result["conflicting_members"] == [{
        "market": "US", "instrument_type": "ETF", "instrument_id": "X",
        "observed_at": "2026-12-01T21:20:00+08:00", "status": "conflicting",
    }]
    pool = visual_pool_path(host)
    saved = json.loads(pool.read_bytes())["member_observations"]
    assert saved[-1]["observed_at"] == "2026-12-01T21:03:00+08:00"
    assert saved[-1]["complete"] is True
    state = json.loads((pool.parent.parent / ".hourly-visual.json").read_bytes())
    assert "A" not in state["completed"]
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [row_a],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X", strength=92), member("Y")],
    ))["complete"] is True
    exported = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert exported.returncode == 0, exported.stderr
    current = json.loads(exported.stdout)["classes"]["A"]
    assert current["complete"] is True
    assert current["conflicting_members"] == []
    assert [(row["instrument_id"], row["strength"]) for row in current["members"]] == [
        ("X", "92"), ("Y", "83"),
    ]


@pytest.mark.parametrize("disputed", ["X", "W"], ids=["fact-conflict", "extra-member"])
def test_hourly_tied_conflict_keeps_class_pending_until_clean_rescan(host, disputed):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    row_a = group("A", version="v1")
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [row_a],
    ))["candidates"] == ["A"]
    tied_at = "2026-12-01T21:02:00"
    assert host.skill("members", membership(
        "A", tied_at, [member(disputed, strength=80)], complete=False,
    ))["complete"] is False
    result = host.skill("members", membership(
        "A", tied_at, [member("X", strength=90), member("Y", strength=90)],
    ))
    assert result["status"] == "partial"
    assert result["complete"] is False
    expected = ["Y"] if disputed == "X" else ["X", "Y"]
    assert [row["instrument_id"] for row in result["members"]] == expected
    assert [row["instrument_id"] for row in result["changes"]] == expected
    assert result["conflicting_members"] == [{
        "market": "US", "instrument_type": "ETF", "instrument_id": disputed,
        "observed_at": tied_at + "+08:00", "status": "conflicting",
    }]
    pool = visual_pool_path(host)
    saved = json.loads(pool.read_bytes())["member_observations"]
    assert [scan["complete"] for scan in saved] == [False, True]
    state = json.loads((pool.parent.parent / ".hourly-visual.json").read_bytes())
    assert "A" not in state["completed"]

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [row_a],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00",
        [member("X", strength=92), member("Y", strength=90)],
    ))["complete"] is True
    exported = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert exported.returncode == 0, exported.stderr
    scan = json.loads(exported.stdout)["classes"]["A"]
    assert scan["complete"] is True
    assert scan["conflicting_members"] == []
    assert [(row["instrument_id"], row["strength"]) for row in scan["members"]] == [
        ("X", "92"), ("Y", "90"),
    ]
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", page, [row_a],
    ))["candidates"] == []


@pytest.mark.parametrize(
    "scenario",
    ["conflict", "compatible", "ratio", "extra", "scope",
     "scope-date", "scope-unknown"],
)
def test_export_reconciles_tied_member_scans_in_either_order(host, scenario):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    first_date = "2026-11-30" if scenario == "scope-date" else "2026-12-01"
    row_a = group("A", version="v1", market="US", data_date=first_date)
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", equity_board_target(board(
        "2026-12-01T21:01:00", page, [row_a],
    ), first_date))["candidates"] == ["A"]
    tied_at = "2026-12-01T21:02:00"
    first_x = member("X", strength=80, source="fixture/partial-screenshot")
    second_x = member("X", strength="80.00", source="fixture/other-screenshot")
    if scenario == "ratio":
        first_x["strength"] = second_x["strength"] = "83"
    row_y = member("Y", strength=85, signals=["s"])
    if scenario == "conflict":
        assert host.skill("members", membership(
            "A", "2026-12-01T21:01:30", [first_x], complete=False,
        ))["complete"] is False
        first = [first_x, row_y]
        second = [second_x | {"strength": 90, "signals": ["温转热"]}, row_y]
    elif scenario == "extra":
        first, second = [member("W")], [second_x]
    elif scenario.startswith("scope"):
        if scenario == "scope-unknown":
            assert host.skill("members", membership(
                "A", "2026-12-01T21:01:30", [member("EARLIER_OLD")], complete=False,
            ))["complete"] is False
        first = [member("OLD", data_date=first_date, signals=["温转热"])]
        second = [member("NEW", data_date=first_date)]
    else:
        first, second = [first_x], [second_x, row_y]
    assert host.skill("members", membership(
        "A", tied_at, first, complete=False,
    ))["complete"] is False
    second_complete = scenario not in ("conflict", "scope-unknown")
    assert host.skill("members", membership(
        "A", tied_at, second, complete=second_complete,
    ))["complete"] is (scenario in ("compatible", "ratio"))

    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    scans = value["member_observations"]
    if scenario == "ratio":
        scans[0]["members"][0]["strength"] = "83 / 100"
    if scenario.startswith("scope"):
        # The exporter accepts separately sourced scans with verified parents.
        parent = value["board_observations"][-1]
        new_row = parent["rows"][0] | {"version": "v2", "row_date": "2026-12-01"}
        new_parent = equity_board_target(
            deepcopy(parent) | {
                "rows": [new_row], "observed_at": "2026-12-01T21:01:20+08:00",
            },
            "2026-12-01",
        )
        if scenario == "scope-unknown":
            new_parent["observed_at"] = parent["observed_at"]
        value["board_observations"].append(new_parent)
        scans[-1].update(
            class_version="v2", version_key=["class", "v2"], row_date="2026-12-01",
        )
        scans[-1]["members"][0]["data_date"] = "2026-12-01"
        if scenario == "scope-unknown":
            # Retained v1 proof wins the metadata tie without settling the scope.
            complete_old = membership("A", tied_at, first)
            scans[-2].update(
                complete=True,
                member_count=complete_old["member_count"],
                tail_seen=complete_old["tail_seen"],
                tail_evidence=complete_old["tail_evidence"],
            )
            script = SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"
            spec = importlib.util.spec_from_file_location("visual_collection", script)
            collection = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(collection)
            tied = scans[-2:]
            for ordered in (tied, list(reversed(tied))):
                entry, merged, _, _, scope_resolved, _ = (
                    collection.reconcile_class_scans(ordered, target_row=None)
                )
                assert entry["complete"] is False
                assert scope_resolved is False
                assert merged == {}

    snapshots = []
    for ordered in (scans, list(reversed(scans))):
        pool.write_text(json.dumps(value | {"member_observations": ordered}))
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode == 0, result.stderr
        snapshots.append(json.loads(result.stdout)["classes"]["A"])
    assert snapshots[0] == snapshots[1]
    scan = snapshots[0]
    # A complete scan of the verified parent stays complete after old-scope
    # evidence at the same instant moves to prior membership.
    complete = scenario in ("compatible", "ratio", "scope", "scope-date")
    assert scan["complete"] is complete
    if scenario == "scope-unknown":
        assert scan["status"] == "pending_rescan"
        assert scan["board_scope_conflict"] is True
    elif not complete:
        assert scan["status"] == "partial"
    if scenario == "conflict":
        assert [row["instrument_id"] for row in scan["members"]] == ["Y"]
        assert scan["conflicting_members"] == [{
            "market": "US", "instrument_type": "ETF", "instrument_id": "X",
            "observed_at": tied_at + "+08:00", "status": "conflicting",
        }]
        assert scan["stale_members"] == scan["prior_version_members"] == []
        host.tick("2026-12-01T22:00:00")
        assert host.skill("board", equity_board_target(board(
            "2026-12-01T22:01:00", page, [row_a],
        ), first_date))["candidates"] == ["A"]
        assert host.skill("members", membership(
            "A", "2026-12-01T22:02:00",
            [member("X", strength=93, signals=["缩量"])], complete=False,
        ))["complete"] is False
        result = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
        assert result.returncode == 0, result.stderr
        scan = json.loads(result.stdout)["classes"]["A"]
        assert scan["conflicting_members"] == []
        assert {row["instrument_id"]: row["signals"] for row in scan["members"]} == {
            "X": ["缩量"], "Y": ["s"],
        }
        x = next(row for row in scan["members"] if row["instrument_id"] == "X")
        assert x["observed_at"] == "2026-12-01T22:02:00+08:00"
        assert x["first_observed_at"] == "2026-12-01T21:01:30+08:00"
    elif scenario == "extra":
        assert [row["instrument_id"] for row in scan["members"]] == ["X"]
        assert scan["conflicting_members"] == [{
            "market": "US", "instrument_type": "ETF", "instrument_id": "W",
            "observed_at": tied_at + "+08:00", "status": "conflicting",
        }]
    elif scenario.startswith("scope"):
        assert scan["conflicting_members"] == []
        prior = {row["instrument_id"]: row for row in scan["prior_version_members"]}
        if scenario == "scope-unknown":
            assert scan["last_scan"]["version_key"] == ["class", "v1"]
            assert scan["members"] == []
            assert set(prior) == {"EARLIER_OLD", "OLD", "NEW"}
            earlier = prior["EARLIER_OLD"]
            assert earlier["version_key"] == ["class", "v1"]
            assert earlier["class_version"] == "v1"
            assert earlier["row_date"] == first_date
            assert earlier["observed_at"] == earlier["first_observed_at"] == (
                "2026-12-01T21:01:30+08:00"
            )
            assert prior["NEW"]["version_key"] == ["class", "v2"]
            assert prior["NEW"]["class_version"] == "v2"
            assert prior["NEW"]["row_date"] == "2026-12-01"
            assert prior["NEW"]["observed_at"] == prior["NEW"]["first_observed_at"] == (
                tied_at + "+08:00"
            )
        else:
            assert [row["instrument_id"] for row in scan["members"]] == ["NEW"]
            assert scan["row_date"] == "2026-12-01"
            assert scan["version_key"] == ["class", "v2"]
            assert set(prior) == {"OLD"}
        assert prior["OLD"]["row_date"] == first_date
        assert prior["OLD"]["class_version"] == "v1"
        assert prior["OLD"]["version_key"] == ["class", "v1"]
        assert prior["OLD"]["signals"] == ["温转热"]
        assert prior["OLD"]["observed_at"] == prior["OLD"]["first_observed_at"] == (
            tied_at + "+08:00"
        )
    else:
        assert scan["conflicting_members"] == []
        assert {row["instrument_id"] for row in scan["members"]} == {"X", "Y"}
        if scenario in ("compatible", "ratio"):
            assert [row["instrument_id"] for row in scan["members"]] == ["X", "Y"]
            assert scan["members"][0]["source"] == "fixture/other-screenshot"
            assert scan["member_count"] == 2


@pytest.mark.parametrize("removed", [False, True], ids=["new-version", "removed"])
def test_single_member_scan_cannot_override_newer_parent_already_observed(
    host, removed,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A", version="v1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD", signals=["温转热"])],
    ))["complete"] is True
    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    earlier = value["board_observations"][-1]
    row = group("B") if removed else group("A", version="v2")
    value["board_observations"].append(earlier | {
        "observed_at": "2026-12-01T21:01:20+08:00",
        "rows": [row | {"applicable": True}],
        "roster_names": [row["name"]],
    })
    pool.write_text(json.dumps(value))

    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    if removed:
        assert "A" not in exported["classes"]
        current = exported["historical_classes"]["A"]
        assert current["status"] == "removed_from_board"
        assert current["removed_by_board_at"] == "2026-12-01T21:01:20+08:00"
    else:
        current = exported["classes"]["A"]
        assert current["status"] == "pending_rescan"
        assert current["version_key"] == ["class", "v2"]
    assert current["complete"] is False
    assert current["members"] == []
    old, = current["prior_version_members"]
    assert (old["instrument_id"], old["version_key"], old["signals"]) == (
        "OLD", ["class", "v1"], ["温转热"],
    )


@pytest.mark.parametrize(
    "tied_members", [True, False], ids=["tied-scans", "single-scan"],
)
def test_same_instant_parent_scope_conflict_is_order_independent(host, tied_members):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A", version="v1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("V1")],
    ))["complete"] is True
    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    parent = value["board_observations"][-1]
    other_parent = parent | {"rows": [parent["rows"][0] | {"version": "v2"}]}
    parents = [*value["board_observations"], other_parent]
    scans = value["member_observations"]
    if tied_members:
        scans.append(scans[0] | {
            "class_version": "v2", "version_key": ["class", "v2"],
            "members": [member("V2")],
        })

    snapshots = []
    for parent_order in (parents, list(reversed(parents))):
        for scan_order in (scans, list(reversed(scans))):
            pool.write_text(json.dumps(value | {
                "board_observations": parent_order, "member_observations": scan_order,
            }))
            result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
            assert result.returncode == 0, result.stderr
            entry = json.loads(result.stdout)["classes"]["A"]
            snapshots.append(json.dumps(entry, ensure_ascii=False))
    first_snapshot, *rest = snapshots
    assert rest == [first_snapshot] * 3
    first = json.loads(first_snapshot)
    assert first["complete"] is False
    assert first["status"] == "pending_rescan"
    assert first["board_scope_conflict"] is True
    assert first["board_observed_at"] == "2026-12-01T21:01:00+08:00"
    assert first["members"] == []
    expected = {"V1": "v1", "V2": "v2"} if tied_members else {"V1": "v1"}
    assert {
        row["instrument_id"]: row["class_version"]
        for row in first["prior_version_members"]
    } == expected

    parents.append(other_parent | {"observed_at": "2026-12-01T21:05:00+08:00"})
    pool.write_text(json.dumps(value | {"board_observations": parents}))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["classes"]["A"]
    assert not current.get("board_scope_conflict")
    assert current["version_key"] == ["class", "v2"]
    assert [row["instrument_id"] for row in current["members"]] == (
        ["V2"] if tied_members else []
    )
    old, = current["prior_version_members"]
    assert (old["instrument_id"], old["class_version"]) == ("V1", "v1")


def archived_class_scan(
    host, code="OLD", *, observed="21:02:00", extra_rows=(), version="v1",
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("A", version=version, strength=83), *extra_rows],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", f"2026-12-01T{observed}", [member(code, signals=["温转热"])],
    ))["complete"] is True
    pool = visual_pool_path(host)
    return pool, json.loads(pool.read_bytes())


@pytest.mark.parametrize(
    "reverse", [False, True], ids=["explicit-first", "explicit-last"],
)
def test_complete_acquisition_keeps_reconciled_explicit_version(host, reverse):
    pool, value = archived_class_scan(host)
    explicit = value["board_observations"].pop()
    row = explicit["rows"][0].copy()
    del row["version"]
    unversioned = explicit | {"rows": [row]}
    tied_boards = [explicit, unversioned]
    if reverse:
        tied_boards.reverse()
    value["board_observations"].extend(tied_boards)
    pool.write_text(json.dumps(value))

    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    acquisition = json.loads(result.stdout)["board_acquisition"]
    assert acquisition["coverage"] == "complete"
    row, = acquisition["rows"]
    assert (row["name"], row.get("version")) == ("A", "v1")
    scan, = acquisition["hourly_comparison_members"]
    assert scan["version_key"] == ["class", "v1"]
    assert [member["instrument_id"] for member in scan["members"]] == ["OLD"]


def test_disputed_board_rows_do_not_enter_acquisition_or_baseline(host):
    row_b = group("B", strength=50)
    pool, value = archived_class_scan(host, extra_rows=[row_b])
    last_board = value["board_observations"][-1]
    row_a, _ = last_board["rows"]
    changed = last_board | {"rows": [row_a | {"version": "v2", "strength": 99},
                                     last_board["rows"][1]]}
    parents = [*value["board_observations"], changed]
    scan = value["member_observations"][0]
    value["member_observations"].append(scan | {
        "class_version": "v2", "version_key": ["class", "v2"],
        "members": [member("NEW")],
    })
    proofs = []
    for ordering in (parents, list(reversed(parents))):
        pool.write_text(json.dumps(value | {"board_observations": ordering}))
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode == 0, result.stderr
        exported = json.loads(result.stdout)
        acquisition = exported["board_acquisition"]
        host.closeout("2026-12-02", acquisition)
        receipt = json.loads(pool.with_name("daily-completion.json").read_bytes())
        proofs.append((
            exported["board"], acquisition, receipt, exported["classes"]["A"],
        ))
        assert receipt["collection"] == acquisition["coverage"] == "partial"
        assert [row["name"] for row in acquisition["rows"]] == ["B"]
        assert [row["name"] for row in receipt["acquisition"]["rows"]] == ["B"]
        assert acquisition["hourly_comparison_members"] == []
        current = exported["board"]
        assert current["complete"] is False
        assert current["status"] == "partial"
        visible = {row["name"] for row in current["rows"] + current["partial_rows"]}
        assert "B" in visible and "A" not in visible
        a_scan = exported["classes"]["A"]
        assert a_scan["board_scope_conflict"] is True
        assert a_scan["members"] == []

        # Check the receipt in isolation. The full archive can now recover v1
        # member evidence independently when the following board confirms v1.
        pool.unlink()
        (pool.parent.parent / ".hourly-visual.json").unlink()
        host.tick("2026-12-01T22:00:00")
        assert host.skill("board", board(
            "2026-12-01T22:01:00", "2026-12-01T21:30+08:00",
            [group("A", version="v1", strength=83), row_b],
        ))["candidates"] == ["A"]
    assert proofs[0] == proofs[1]

    parents.append(changed | {"observed_at": "2026-12-01T21:05:00+08:00"})
    pool.write_text(json.dumps(value | {"board_observations": parents}))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    acquisition = exported["board_acquisition"]
    assert acquisition["coverage"] == "complete"
    assert [(row["name"], row["strength"]) for row in acquisition["rows"]] == [
        ("A", 99), ("B", 50),
    ]
    host.closeout("2026-12-02", acquisition)
    assert json.loads(pool.with_name("daily-completion.json").read_bytes())[
        "collection"
    ] == "complete"
    assert [row["instrument_id"] for row in exported["classes"]["A"]["members"]] == [
        "NEW",
    ]


@pytest.mark.parametrize("scenario", ["membership", "same-page-unversioned"])
def test_disputed_parent_requires_disambiguating_board_evidence(host, scenario):
    pool, value = archived_class_scan(host)
    last_board = value["board_observations"][-1]
    if scenario == "membership":
        value["board_observations"].append(last_board | {
            "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
        })
    else:
        row_a = last_board["rows"][0]
        value["board_observations"].extend([
            last_board | {"rows": [row_a | {"version": "v2"}]},
            last_board | {
                "rows": [{key: val for key, val in row_a.items() if key != "version"}],
                "observed_at": "2026-12-01T21:05:00+08:00",
            },
        ])
    entries = value["board_observations"]
    snapshots = []
    for ordering in (entries, list(reversed(entries))):
        pool.write_text(json.dumps(value | {"board_observations": ordering}))
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode == 0, result.stderr
        exported = json.loads(result.stdout)
        assert exported["board"]["complete"] is False
        assert exported["board_acquisition"]["coverage"] == "partial"
        assert all(row["name"] != "A" for row in exported["board_acquisition"]["rows"])
        current = exported["classes"]["A"]
        assert current["status"] == "pending_rescan"
        assert current["complete"] is False
        assert current["board_scope_conflict"] is True
        assert current["board_observed_at"] == "2026-12-01T21:01:00+08:00"
        assert current["members"] == []
        old, = current["prior_version_members"]
        assert (old["instrument_id"], old["version_key"]) == ("OLD", ["class", "v1"])
        snapshots.append(current)
    assert snapshots[0] == snapshots[1]


def test_unversioned_roster_dispute_resolves_on_the_same_page(host):
    pool, value = archived_class_scan(host, version=None)
    last_board = value["board_observations"][-1]
    value["board_observations"].append(last_board | {
        "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:03:00+08:00")
    assert result.returncode == 0, result.stderr
    disputed = json.loads(result.stdout)["classes"]["A"]
    assert disputed["board_scope_conflict"] is True
    assert disputed["members"] == []

    value["board_observations"].append(last_board | {
        "observed_at": "2026-12-01T21:05:00+08:00",
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    current = exported["classes"]["A"]
    assert current["complete"] is True
    assert "board_scope_conflict" not in current
    assert [row["instrument_id"] for row in current["members"]] == ["OLD"]
    assert exported["board"]["complete"] is True
    assert [row["name"] for row in exported["board_acquisition"]["rows"]] == ["A"]
    assert exported["board_acquisition"]["coverage"] == "complete"


def test_stale_scan_does_not_replace_a_verified_new_scope(host):
    pool, value = archived_class_scan(host, "STALE_V1", observed="21:04:00")
    last_board = value["board_observations"][-1]
    value["board_observations"].append(last_board | {
        "observed_at": "2026-12-01T21:01:20+08:00",
        "rows": [last_board["rows"][0] | {"version": "v2"}],
    })
    stale, = value["member_observations"]
    stale["members"].append(member("VALID_V2", strength=80))
    stale["member_count"] = 2
    value["member_observations"].append(stale | {
        "observed_at": "2026-12-01T21:03:00+08:00",
        "class_version": "v2", "version_key": ["class", "v2"],
        "member_count": 1, "members": [member("VALID_V2", strength=90)],
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["classes"]["A"]
    assert current["complete"] is True
    assert current["version_key"] == ["class", "v2"]
    assert [(row["instrument_id"], row["strength"]) for row in current["members"]] == [
        ("VALID_V2", 90),
    ]
    old, = current["prior_version_members"]
    assert old["instrument_id"] == "STALE_V1"
    assert old["version_key"] == ["class", "v1"]
    assert old["observed_at"] == old["first_observed_at"] == "2026-12-01T21:04:00+08:00"


def test_scan_during_removal_stays_historical_after_reentry(host):
    pool, value = archived_class_scan(host)
    last_board = value["board_observations"][-1]
    value["board_observations"].append(last_board | {
        "observed_at": "2026-12-01T21:01:20+08:00",
        "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:03:00+08:00")
    assert result.returncode == 0, result.stderr
    removed = json.loads(result.stdout)["historical_classes"]["A"]
    assert removed["status"] == "removed_from_board"
    assert removed["last_scan"]["complete"] is True

    value["board_observations"].append(last_board | {
        "observed_at": "2026-12-01T21:05:00+08:00",
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["classes"]["A"]
    assert current["status"] == "pending_rescan"
    assert current["complete"] is False
    assert current["members"] == []
    assert current["removed_by_board_at"] == "2026-12-01T21:01:20+08:00"
    old, = current["prior_version_members"]
    assert old["instrument_id"] == "OLD"
    assert old["observed_at"] == "2026-12-01T21:02:00+08:00"

    value["member_observations"].append(value["member_observations"][0] | {
        "observed_at": "2026-12-01T21:06:00+08:00", "members": [member("FRESH")],
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["classes"]["A"]
    assert current["complete"] is True
    assert [row["instrument_id"] for row in current["members"]] == ["FRESH"]
    assert current["prior_version_members"] == []


def test_removed_class_history_reports_latest_raw_scan(host):
    pool, value = archived_class_scan(host)
    last_board = value["board_observations"][-1]
    value["board_observations"].append(last_board | {
        "observed_at": "2026-12-01T21:03:00+08:00",
        "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
    })
    old, = value["member_observations"]
    value["member_observations"].append(old | {
        "observed_at": "2026-12-01T21:04:00+08:00",
        "complete": False, "member_count": 2,
        "tail_seen": False, "tail_evidence": None, "members": [member("LATE")],
    })
    pool.write_text(json.dumps(value))

    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    removed = json.loads(result.stdout)["historical_classes"]["A"]
    assert removed["status"] == "removed_from_board"
    assert removed["complete"] is False
    assert removed["members"] == []
    assert removed["last_scan"]["observed_at"] == "2026-12-01T21:04:00+08:00"
    assert removed["last_scan"]["complete"] is False
    assert removed["observed_at"] == "2026-12-01T21:04:00+08:00"
    assert removed["first_observed_at"] == "2026-12-01T21:02:00+08:00"
    assert removed["last_complete_observed_at"] == "2026-12-01T21:02:00+08:00"
    assert {row["instrument_id"] for row in removed["prior_version_members"]} == {
        "OLD", "LATE",
    }


@pytest.mark.parametrize(
    "mix_scopes", [False, True], ids=["single-scope", "mixed-scopes"],
)
def test_removed_class_keeps_raw_scan_coverage_separate_from_conflicts(
    host, mix_scopes,
):
    pool, value = archived_class_scan(host)
    parent = value["board_observations"][-1]
    if mix_scopes:
        row, = parent["rows"]
        value["board_observations"].append(parent | {
            "observed_at": "2026-12-01T21:02:30+08:00",
            "rows": [row | {"version": "v2"}],
        })
    value["board_observations"].append(parent | {
        "observed_at": "2026-12-01T21:03:00+08:00",
        "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
    })
    old, = value["member_observations"]
    at = "2026-12-01T21:04:00+08:00"
    tied = [
        old | {"observed_at": at, "members": [member("X", strength=strength)]}
        for strength in (80, 90)
    ]
    if mix_scopes:
        tied.append(old | {
            "observed_at": at, "version_key": ["class", "v2"], "class_version": "v2",
            "tail_seen": False, "tail_evidence": None, "member_count": 2,
            "complete": False, "members": [member("Y")], "source": "fixture/other",
        })
    snapshots = []
    for ordered in permutations(tied):
        pool.write_text(json.dumps(value | {"member_observations": [old, *ordered]}))
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode == 0, result.stderr
        snapshots.append(json.loads(result.stdout)["historical_classes"]["A"])
    history = snapshots[0]
    assert all(snapshot == history for snapshot in snapshots)
    assert history["status"] == "removed_from_board"
    assert history["complete"] is False
    assert history["last_scan"]["observed_at"] == at
    assert history["last_scan"]["tail_seen"] is True
    assert history["last_scan"]["complete"] is True
    assert history["last_scan"]["class_version"] == "v1"
    assert history["last_scan"]["source"] == old["source"]
    assert history["last_scan_conflicts"] == [{
        "market": "US", "instrument_type": "ETF", "instrument_id": "X",
        "observed_at": at, "status": "conflicting",
    }]
    assert history["last_complete_observed_at"] == "2026-12-01T21:02:00+08:00"


@pytest.mark.parametrize(
    ("scan_after_removal", "mixed"),
    [(False, False), (False, True), (True, False), (True, True)],
    ids=["confirmed", "confirmed-mixed", "removed-single", "removed-mixed"],
)
def test_historical_page_scan_conflicts_follow_comparable_version(
    host, scan_after_removal, mixed,
):
    pool, value = archived_class_scan(host)
    board_entries = value["board_observations"]
    initial = board_entries[-1]
    row, = initial["rows"]
    unversioned = row.copy()
    del unversioned["version"]
    page = initial["page_timestamp"]
    if mixed:
        board_entries.insert(-1, initial | {
            "observed_at": "2026-12-01T21:00:30+08:00",
            "rows": [row | {"version": "v2"}],
        })
    board_entries.extend([
        initial | {"observed_at": "2026-12-01T21:01:30+08:00", "rows": [unversioned]},
        initial | {
            "observed_at": "2026-12-01T21:03:00+08:00",
            "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
        },
    ])
    template, = value["member_observations"]
    time = "21:04:00" if scan_after_removal else "21:02:00"
    at = f"2026-12-01T{time}+08:00"
    page_scan = template | {
        "observed_at": at, "class_version": None, "version_key": ["page", page],
        "members": [member("X", strength=90)],
    }
    partial = template | {
        "observed_at": at, "complete": False, "tail_seen": False,
        "tail_evidence": None, "member_count": 2,
    }
    scans = [page_scan, partial | {"members": [member("X", strength=80)]}]
    if mixed:
        scans.append(partial | {
            "class_version": "v2", "version_key": ["class", "v2"],
            "members": [member("Y")],
        })
    conflicts = [{
        "market": "US", "instrument_type": "ETF", "instrument_id": "X",
        "observed_at": at, "status": "conflicting",
    }]
    snapshots = []
    for ordered in permutations(scans):
        pool.write_text(json.dumps(value | {"member_observations": ordered}))
        if not scan_after_removal:
            before = export_visual_pool(host, pool, "2026-12-01T21:02:30+08:00")
            assert before.returncode == 0, before.stderr
            current = json.loads(before.stdout)["classes"]["A"]
            assert current["conflicting_members"] == conflicts
        after = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert after.returncode == 0, after.stderr
        history = json.loads(after.stdout)["historical_classes"]["A"]
        assert history["status"] == "removed_from_board"
        assert history["last_scan"]["complete"] is True
        assert history["last_scan"]["version_key"] == ["page", page]
        if scan_after_removal and mixed:
            assert "last_scan_conflicts" not in history
        else:
            assert history["last_scan_conflicts"] == conflicts
        snapshots.append(history)
    assert all(snapshot == snapshots[0] for snapshot in snapshots)


def test_historical_explicit_scan_excludes_page_scan_inherited_from_other_version(host):
    pool, value = archived_class_scan(host)
    original = value["board_observations"][-1]
    row, = original["rows"]
    unversioned = row.copy()
    del unversioned["version"]
    value["board_observations"].extend([
        original | {"observed_at": "2026-12-01T21:01:30+08:00", "rows": [unversioned]},
        original | {
            "observed_at": "2026-12-01T21:03:00+08:00",
            "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
        },
    ])
    original_scan, = value["member_observations"]
    page = original["page_timestamp"]
    tied = [
        original_scan | {
            "version_key": ["page", page], "class_version": None, "complete": False,
            "member_count": 2, "tail_seen": False, "tail_evidence": None,
            "members": [member("X", strength=80)],
        },
        original_scan | {
            "version_key": ["page", page], "class_version": "v2",
            "members": [member("X", strength=90)],
        },
    ]
    snapshots = []
    for ordered in permutations(tied):
        pool.write_text(json.dumps(value | {"member_observations": ordered}))
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode == 0, result.stderr
        history = json.loads(result.stdout)["historical_classes"]["A"]
        assert history["status"] == "removed_from_board"
        assert history["last_scan"]["class_version"] == "v2"
        assert history["last_scan"]["complete"] is True
        assert "last_scan_conflicts" not in history
        snapshots.append(history)
    assert snapshots[0] == snapshots[1]


@pytest.mark.parametrize("page_complete", [False, True], ids=["explicit", "page"])
def test_historical_conflicts_exclude_superseded_version_after_reentry(
    host, page_complete,
):
    pool, value = archived_class_scan(host)
    initial = value["board_observations"][-1]
    row, = initial["rows"]
    unversioned = row.copy()
    del unversioned["version"]
    removal = initial | {
        "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
    }
    value["board_observations"].extend([
        initial | {
            "observed_at": "2026-12-01T21:02:00+08:00",
            "rows": [row | {"version": "v2"}],
        },
        removal | {"observed_at": "2026-12-01T21:02:30+08:00"},
        initial | {"observed_at": "2026-12-01T21:03:00+08:00", "rows": [unversioned]},
        removal | {"observed_at": "2026-12-01T21:05:00+08:00"},
    ])
    scan, = value["member_observations"]
    page = initial["page_timestamp"]
    at = "2026-12-01T21:04:00+08:00"
    tied = [
        scan | {
            "observed_at": at, "version_key": key, "class_version": version,
            "complete": complete, "tail_seen": complete,
            "member_count": 1 if complete else 2,
            "tail_evidence": scan["tail_evidence"] if complete else None,
            "members": [member("X", strength=strength)],
        }
        for key, version, complete, strength in (
            (["page", page], None, page_complete, 80),
            (["class", "v1"], "v1", not page_complete, 90),
        )
    ]
    snapshots = []
    for scans in permutations(tied):
        pool.write_text(json.dumps(value | {"member_observations": scans}))
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode == 0, result.stderr
        history = json.loads(result.stdout)["historical_classes"]["A"]
        assert history["last_scan"]["observed_at"] == at
        expected_version = None if page_complete else "v1"
        assert history["last_scan"]["class_version"] == expected_version
        assert "last_scan_conflicts" not in history
        snapshots.append(history)
    assert snapshots[0] == snapshots[1]


def test_recovery_does_not_complete_a_scan_from_before_reentry(host):
    pool, value = archived_class_scan(host, observed="21:03:00")
    baseline, original = value["board_observations"]
    value["board_observations"].extend([
        original | {
            "observed_at": "2026-12-01T21:10:00+08:00",
            "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
        },
        original | {"observed_at": "2026-12-01T21:20:00+08:00"},
    ])
    pool.write_text(json.dumps(value))
    host.closeout("2026-12-02", baseline)
    state_path = pool.parent.parent / ".hourly-visual.json"
    state_path.unlink()
    row = group("A", version="v1", strength=83)
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [row],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T21:03:00", [member("OLD", signals=["温转热"])],
    ))
    assert scan["status"] == "partial"
    assert scan["complete"] is False
    assert scan["members"] == scan["changes"] == scan["stale_members"] == []
    state = json.loads(state_path.read_bytes())
    for field in ("completed", "completed_dates", "class_versions"):
        assert "A" not in state[field]
    assert list(state["active"]["candidates"]) == ["A"]

    cutoff = export_visual_pool(host, pool, "2026-12-01T21:05:00+08:00")
    assert cutoff.returncode == 0, cutoff.stderr
    early = json.loads(cutoff.stdout)["classes"]["A"]
    assert early["complete"] is True
    assert [member["instrument_id"] for member in early["members"]] == ["OLD"]
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [row],
    ))["candidates"] == ["A"]


@pytest.mark.parametrize("fresh_version", ["v2", None], ids=["explicit", "omitted"])
def test_unversioned_hourly_board_does_not_hide_superseded_component_version(
    host, fresh_version,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    for hour, version in (("21", "v1"), ("22", "v2"), ("23", None)):
        host.tick(f"2026-12-01T{hour}:00:00")
        current = host.skill("board", board(
            f"2026-12-01T{hour}:01:00", page, [group("A", version=version)],
        ))
        assert current["candidates"] == ["A"]
    old = host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("OLD")], class_version="v1",
    ))
    assert old["status"] == "partial"
    assert old["complete"] is False
    assert old["members"] == old["changes"] == []
    pool = visual_pool_path(host)
    state = json.loads((pool.parent.parent / ".hourly-visual.json").read_bytes())
    assert list(state["active"]["candidates"]) == ["A"]
    result = export_visual_pool(host, pool, "2026-12-01T23:03:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    active = exported["classes"]["A"]
    assert active["status"] == "pending_rescan"
    assert active["complete"] is False
    assert active["members"] == []
    prior, = active["prior_version_members"]
    assert (prior["instrument_id"], prior["class_version"]) == ("OLD", "v1")
    assert exported["board_acquisition"]["hourly_comparison_members"] == []
    fresh = host.skill("members", membership(
        "A", "2026-12-01T23:04:00", [member("NEW")], class_version=fresh_version,
    ))
    assert fresh["complete"] is True
    assert [row["instrument_id"] for row in fresh["members"]] == ["NEW"]


@pytest.mark.parametrize(
    "prior_version", [None, "v2"], ids=["unversioned", "inherited"],
)
def test_acquisition_keeps_explicit_scan_from_unversioned_board(host, prior_version):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    if prior_version:
        host.tick("2026-12-01T21:00:00")
        host.skill("board", board(
            "2026-12-01T21:01:00", page, [group("A", version=prior_version)],
        ))
    hour = "22" if prior_version else "21"
    host.tick(f"2026-12-01T{hour}:00:00")
    current = host.skill("board", board(
        f"2026-12-01T{hour}:01:00", page, [group("A")],
    ))
    assert current["candidates"] == ["A"]
    at = f"2026-12-01T{hour}:02:00"
    scan_version = prior_version or "v1"
    scan = host.skill("members", membership(
        "A", at, [member("X", strength=90)], class_version=scan_version,
    ))
    assert scan["complete"] is True
    pool = visual_pool_path(host)
    result = export_visual_pool(host, pool, f"2026-12-01T{hour}:30:00+08:00")
    assert result.returncode == 0, result.stderr
    acquisition = json.loads(result.stdout)["board_acquisition"]
    assert acquisition["coverage"] == "complete"
    assert acquisition["rows"][0].get("version") is None
    comparison, = acquisition["hourly_comparison_members"]
    assert comparison["class_version"] == scan_version
    assert comparison["observed_at"] == at + "+08:00"
    assert [row["instrument_id"] for row in comparison["members"]] == ["X"]

    host.closeout("2026-12-02", acquisition)
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00",
        [group("A", version="v3")],
    ))["candidates"] == ["A"]
    latest = host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("X", strength=92), member("Y")],
    ))
    assert latest["complete"] is True
    assert latest["changes"] == [
        {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "Y", "kind": "added"},
    ]


@pytest.mark.parametrize("case", [
    "later-other-version", "explicit-same-page", "explicit-new-page",
    "complete-other-version", "reconfirmed-version",
])
def test_recovered_hourly_scan_uses_explicit_scope(host, case):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    at = "21:02:00" if case == "reconfirmed-version" else "21:01:00"
    unversioned = board(f"2026-12-01T{at}", page, [group("A")])
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", unversioned)["candidates"] == ["A"]
    pool = visual_pool_path(host)
    later_complete = case == "complete-other-version"
    if case != "reconfirmed-version":
        assert host.skill("members", membership(
            "A", "2026-12-01T21:20:00", [member("LATER_V1")],
            class_version="v1", complete=later_complete,
        ))["complete"] is later_complete
    value = json.loads(pool.read_bytes())
    baseline, earlier = value["board_observations"]
    if case == "reconfirmed-version":
        explicit = earlier | {"rows": [earlier["rows"][0] | {"version": "v2"}]}
        value["board_observations"].extend([
            explicit | {"observed_at": "2026-12-01T21:01:00+08:00"},
            explicit | {"observed_at": "2026-12-01T21:05:00+08:00"},
        ])
        pool.write_text(json.dumps(value))
    host.closeout("2026-12-02", baseline)
    (pool.parent.parent / ".hourly-visual.json").unlink()
    assert host.skill("board", unversioned)["candidates"] == ["A"]

    recovered = host.skill("members", membership(
        "A", "2026-12-01T21:03:00", [member("VALID_V2")], class_version="v2",
    ))
    assert recovered["complete"] is True
    assert [row["instrument_id"] for row in recovered["members"]] == ["VALID_V2"]
    assert recovered["changes"] == [{"instrument_id": "VALID_V2", "kind": "current"}]
    if case != "reconfirmed-version":
        exported = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert exported.returncode == 0, exported.stderr
        current = json.loads(exported.stdout)["classes"]["A"]
        assert current["complete"] is later_complete
        assert [row["instrument_id"] for row in current["members"]] == ["LATER_V1"]
        next_page = "2026-12-01T21:30:00+08:00" if case == "explicit-new-page" else page
        version = "v2" if case.startswith("explicit-") or later_complete else None
        host.tick("2026-12-01T22:00:00")
        assert host.skill("board", board(
            "2026-12-01T22:01:00", next_page, [group("A", version=version)],
        ))["candidates"] == ["A"]
        if version:
            exported = export_visual_pool(host, pool, "2026-12-01T22:05:00+08:00")
            assert exported.returncode == 0, exported.stderr
            current = json.loads(exported.stdout)["classes"]["A"]
            assert current["status"] == "pending_rescan"
            assert current["complete"] is False
            assert current["members"] == []


@pytest.mark.parametrize("new_page", [False, True], ids=["same-page", "new-page"])
@pytest.mark.parametrize("next_version", ["v2", "v3"], ids=["unchanged", "changed"])
def test_hourly_completion_preserves_verified_component_version(
    host, new_page, next_version,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    host.tick("2026-12-01T21:00:00")
    host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", version="v2")],
    ))
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X")], class_version="v2",
    ))["complete"] is True
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    state = json.loads(state_path.read_bytes())
    assert state["completed"]["A"] == ["class", "v2"]
    assert state["class_versions"]["A"] == ["v2", "2026-12-01"]
    assert json.loads(pool.read_bytes())["board_observations"][-1]["rows"][0].get(
        "version",
    ) is None

    host.tick("2026-12-01T23:00:00")
    current = host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00" if new_page else page,
        [group("A", version=next_version)],
    ))
    assert current["candidates"] == ([] if next_version == "v2" else ["A"])


@pytest.mark.parametrize("submit", ["valid", "ineligible", "no-restoration"])
def test_recovered_member_submission_requires_eligible_parent_at_scan(host, submit):
    page = "2026-12-01T20:30+08:00"
    pool, value = archived_class_scan(host, "VALID", observed="21:03:00")
    baseline, eligible = value["board_observations"]
    value["board_observations"].append(eligible | {
        "observed_at": "2026-12-01T21:10:00+08:00",
        "rows": [eligible["rows"][0] | {
            "indicator": "flashing_yellow", "applicable": False,
        }],
    })
    valid, = value["member_observations"]
    value["member_observations"].append(valid | {
        "observed_at": "2026-12-01T21:20:00+08:00", "members": [member("INELIGIBLE")],
    })
    if submit != "no-restoration":
        value["board_observations"].append(
            eligible | {"observed_at": "2026-12-01T21:25:00+08:00"},
        )
    else:
        value["member_observations"].remove(valid)
    pool.write_text(json.dumps(value))
    host.closeout("2026-12-02", baseline)
    (pool.parent.parent / ".hourly-visual.json").unlink()
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", version="v1", strength=83)],
    ))["candidates"] == ["A"]

    if submit == "ineligible":
        rejected = host.skill("members", membership(
            "A", "2026-12-01T21:20:00", [member("INELIGIBLE")],
        ))
        assert rejected["status"] == "partial"
        assert rejected["complete"] is False
        assert rejected["members"] == rejected["stale_members"] == []
        assert rejected["changes"] == []

    accepted = host.skill("members", membership(
        "A", "2026-12-01T21:03:00", [member("VALID", signals=["温转热"])],
    ))
    if submit == "no-restoration":
        assert accepted["status"] == "partial"
        assert accepted["complete"] is False
        assert accepted["members"] == accepted["stale_members"] == []
        assert accepted["changes"] == []
        saved = json.loads((pool.parent.parent / ".hourly-visual.json").read_bytes())
        assert "A" not in saved["completed"]
        for cutoff, complete in (("21:04:00", True), ("21:21:00", False)):
            exported = export_visual_pool(host, pool, f"2026-12-01T{cutoff}+08:00")
            assert exported.returncode == 0, exported.stderr
            current = json.loads(exported.stdout)["classes"]["A"]
            assert current["complete"] is complete
            if complete:
                assert [row["instrument_id"] for row in current["members"]] == ["VALID"]
            else:
                assert current["status"] == "parent_not_applicable"
                assert current["members"] == []
        return
    assert accepted["complete"] is True
    assert [row["instrument_id"] for row in accepted["members"]] == ["VALID"]
    assert accepted["changes"] == [{"instrument_id": "VALID", "kind": "current"}]


def test_recovery_ignores_later_scan_from_a_different_class_scope(host):
    pool, _ = archived_class_scan(host, "OLD_V1", observed="21:20:00")
    result = export_visual_pool(host, pool, "2026-12-01T21:21:00+08:00")
    assert result.returncode == 0, result.stderr
    host.closeout("2026-12-02", json.loads(result.stdout)["board_acquisition"])
    (pool.parent.parent / ".hourly-visual.json").unlink()
    assert host.skill("board", board(
        "2026-12-01T21:02:00", "2026-12-01T21:00+08:00",
        [group("A", version="v2")],
    ))["candidates"] == ["A"]
    result = host.skill("members", membership(
        "A", "2026-12-01T21:03:00", [member("NEW_V2")],
    ))
    assert result["complete"] is True
    assert [(row["instrument_id"], row["signals"]) for row in result["members"]] == [
        ("NEW_V2", []),
    ]
    assert [row["instrument_id"] for row in result["changes"]] == ["NEW_V2"]


@pytest.mark.parametrize("projection", ["hourly", "export"])
def test_verified_partial_board_scope_change_requires_rescan(host, projection):
    pool, _ = archived_class_scan(host, "X")
    page = "2026-12-01T20:30+08:00"
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v2")], complete=False,
    ))["status"] == "partial"
    host.tick("2026-12-01T23:00:00")
    current = host.skill("board", board(
        "2026-12-01T23:01:00", page, [group("A", version="v1")],
    ))
    if projection == "hourly":
        assert current["candidates"] == ["A"]
    else:
        result = export_visual_pool(host, pool, "2026-12-01T23:30:00+08:00")
        assert result.returncode == 0, result.stderr
        entry = json.loads(result.stdout)["classes"]["A"]
        assert entry["status"] == "pending_rescan"
        assert entry["complete"] is False
        assert entry["members"] == []
        old, = entry["prior_version_members"]
        assert old["instrument_id"] == "X"


def test_unanimous_roster_removal_survives_unrelated_class_dispute(host):
    pool, value = archived_class_scan(host)
    last_board = value["board_observations"][-1]
    partial = last_board | {
        "observed_at": "2026-12-01T21:05:00+08:00",
        "complete": False, "roster_complete": False,
        "tail_seen": False, "tail_evidence": None,
    }
    del partial["roster_names"]
    value["board_observations"].append(partial)
    for version in ("v1", "v2"):
        value["board_observations"].append(last_board | {
            "observed_at": "2026-12-01T22:01:00+08:00",
            "slot": "2026-12-01T22:00:00+08:00",
            "header_count": 2, "roster_names": ["B", "C"],
            "rows": [group("B", version=version) | {"applicable": True},
                     group("C") | {"applicable": True}],
        })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert "A" not in exported["classes"]
    removed = exported["historical_classes"]["A"]
    assert removed["status"] == "removed_from_board"
    assert removed["removed_by_board_at"] == "2026-12-01T22:01:00+08:00"
    visible = {row["name"] for row in
               exported["board"]["rows"] + exported["board"]["partial_rows"]}
    assert "A" not in visible
    assert "B" not in visible and "C" in visible


@pytest.mark.parametrize(
    ("indicator", "strength"), [("flashing_yellow", 90), ("green", 50)],
)
def test_scan_during_ineligible_parent_observation_stays_in_history(
    host, indicator, strength,
):
    pool, value = archived_class_scan(host)
    last_board = value["board_observations"][-1]
    value["board_observations"].extend([
        last_board | {
            "observed_at": "2026-12-01T21:01:20+08:00",
            "rows": [group("A", version="v1", strength=strength, indicator=indicator)
                     | {"applicable": indicator == "green"}],
        },
        last_board | {
            "observed_at": "2026-12-01T21:05:00+08:00",
            "rows": [group("A", version="v1", strength=90) | {"applicable": True}],
        },
    ])
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["classes"]["A"]
    assert current["status"] == "pending_rescan"
    assert current["complete"] is False
    assert current["members"] == []
    old, = current["prior_version_members"]
    assert old["instrument_id"] == "OLD"


@pytest.mark.parametrize("remove", [False, True], ids=["continuous", "reentry"])
def test_comparison_receipt_carries_continuous_scan_across_reconfirmed_board(
    host, remove,
):
    pool, value = archived_class_scan(host, "X", version="v2")
    scan, = value["member_observations"]
    scan["members"] = [member("X", strength=90)]
    if remove:
        previous = value["board_observations"][-1]
        value["board_observations"].append(previous | {
            "observed_at": "2026-12-01T21:30:00+08:00",
            "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
        })
    pool.write_text(json.dumps(value))

    host.tick("2026-12-01T22:00:00")
    reconfirmed = host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))
    if not remove:
        assert reconfirmed["candidates"] == []
    result = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert result.returncode == 0, result.stderr
    acquisition = json.loads(result.stdout)["board_acquisition"]
    assert acquisition["observed_at"] == "2026-12-01T22:01:00+08:00"
    comparisons = acquisition["hourly_comparison_members"]
    if remove:
        assert comparisons == []
        return
    comparison, = comparisons
    assert comparison["observed_at"] == "2026-12-01T21:02:00+08:00"
    assert comparison["scope_continuous"] is True
    assert [row["instrument_id"] for row in comparison["members"]] == ["X"]

    host.closeout("2026-12-02", acquisition)
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A", version="v3")],
    ))["candidates"] == ["A"]
    latest = host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("X", strength=92), member("Y")],
    ))
    assert latest["complete"] is True
    assert latest["changes"] == [
        {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "Y", "kind": "added"},
    ]


@pytest.mark.parametrize("epoch", ["inherited", "unique", "ambiguous"])
def test_comparison_receipt_preserves_scope_of_selected_unversioned_board(host, epoch):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
    ))
    page = "2026-12-01T20:30+08:00"
    row_b = group("B", strength=50)
    if epoch == "inherited":
        host.tick("2026-12-01T20:00:00")
        host.skill("board", board(
            "2026-12-01T20:55:00", page, [group("A", version="v1"), row_b],
        ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A"), row_b],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X", strength=90)], class_version="v1",
    ))["complete"] is True

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page,
        [group("A", version="v2"), group("B", strength=None)],
        complete=False,
    ))["status"] == "partial"
    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    scan, = value["member_observations"]
    if epoch == "ambiguous":
        value["member_observations"].append(scan | {
            "observed_at": "2026-12-01T21:03:00+08:00",
            "class_version": "other-v", "members": [member("Z")],
        })
    value["member_observations"].append(scan | {
        "observed_at": "2026-12-01T22:02:00+08:00", "slot": "2026-12-01T22:00:00+08:00",
        "class_version": "v2", "version_key": ["class", "v2"], "members": [member("Y")],
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert result.returncode == 0, result.stderr
    acquisition = json.loads(result.stdout)["board_acquisition"]
    assert acquisition["observed_at"] == "2026-12-01T21:01:00+08:00"
    comparisons = acquisition["hourly_comparison_members"]
    expected = [("v1", "X")]
    if epoch == "ambiguous":
        expected.append(("other-v", "Z"))
    assert [
        (proof["class_version"], proof["members"][0]["instrument_id"])
        for proof in comparisons
    ] == expected
    comparison = comparisons[0]
    assert comparison["observed_at"] == "2026-12-01T21:02:00+08:00"
    assert comparison["class_version"] == "v1"
    assert [row["instrument_id"] for row in comparison["members"]] == ["X"]

    host.closeout("2026-12-02", acquisition)
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A", version="v3")],
    ))["candidates"] == ["A"]
    latest = host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("X", strength=92)],
    ))
    assert latest["complete"] is True
    assert latest["changes"] == [
        {"instrument_id": "X", "kind": "current"} if epoch == "ambiguous"
        else {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
    ]


@pytest.mark.parametrize(
    "case", ["wrong-version", "contradictory-version", "no-continuity", "other-page",
             "bad-page", "bad-page-iso", "future-page", "bad-date", "wrong-page-key",
             "wrong-launch", "wrong-day", "null-launch", "null-day",
             "earlier-legacy-identity", "early-slot", "null-slot", "half-hour-slot",
             "other-day-slot", "earlier-missing-slot"],
)
def test_prior_members_rejects_proof_outside_receipt_scope(host, case):
    host.tick("2026-12-01T16:00:00")
    page = "2026-12-01T20:30:00+08:00"
    board_version = None if case in ("other-page", "wrong-page-key") else "v2"
    if case == "contradictory-version":
        board_version = "v1"
    payload = board(
        "2026-12-01T21:01:00", page, [group("A", version=board_version)],
    ) | {"page_evidence": "fixture/formal"}
    earlier = case in ("wrong-version", "no-continuity", "other-page",
                       "earlier-legacy-identity", "earlier-missing-slot")
    at = "2026-12-01T20:32:00" if earlier else "2026-12-01T21:02:00"
    proof = membership(
        "A", at, [member("OLD")], class_version=board_version,
        page_timestamp=page, row_date="2026-12-01",
    )
    if case == "wrong-version":
        proof.update(class_version="v1", scope_continuous=True)
    elif case == "contradictory-version":
        proof["version_key"] = ["class", "v2"]
    elif case in ("other-page", "wrong-page-key"):
        proof.update(page_timestamp="2026-12-01T20:20:00+08:00", scope_continuous=True)
        if case == "wrong-page-key":
            proof["version_key"] = ["page", page]
    elif case == "bad-page":
        proof["page_timestamp"] = "invalid"
    elif case == "bad-page-iso":
        proof["page_time_iso"] = "invalid"
    elif case == "future-page":
        proof["page_timestamp"] = "2026-12-01T21:15:00+08:00"
    elif case == "bad-date":
        proof["row_date"] = "invalid"
    elif case in ("wrong-launch", "null-launch"):
        proof["launch"] = "f" * 32 if case == "wrong-launch" else None
    elif case in ("wrong-day", "null-day"):
        proof["report_date"] = "2026-12-01" if case == "wrong-day" else None
    elif case == "earlier-legacy-identity":
        proof["scope_continuous"] = True
    elif case == "earlier-missing-slot":
        launch_path = host.config / "daily-state/2026-12-02.launch.json"
        launch = json.loads(launch_path.read_bytes())
        proof.update(
            launch=launch["launch"], report_date="2026-12-02", scope_continuous=True,
        )
    elif case.endswith("-slot"):
        proof["slot"] = {
            "early-slot": "2026-12-01T20:00:00+08:00",
            "null-slot": None,
            "half-hour-slot": "2026-12-01T20:30:00+08:00",
            "other-day-slot": "2026-12-01T15:00:00+08:00",
        }[case]
    host.closeout("2026-12-02", payload | {"hourly_comparison_members": [proof]})

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v3")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [{"instrument_id": "NEW", "kind": "current"}]


def test_comparison_receipt_excludes_scan_after_verified_partial_scope_change(host):
    pool, value = archived_class_scan(host, observed="21:03:00")
    last_board = value["board_observations"][-1]
    partial = last_board | {
        "observed_at": "2026-12-01T21:02:00+08:00",
        "complete": False, "roster_complete": False,
        "tail_seen": False, "tail_evidence": None,
        "rows": [last_board["rows"][0] | {"version": "v2"}],
    }
    del partial["roster_names"]
    value["board_observations"].append(partial)
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    acquisition = json.loads(result.stdout)["board_acquisition"]
    assert acquisition["coverage"] == "complete"
    assert acquisition["hourly_comparison_members"] == []

    host.closeout("2026-12-02", acquisition)
    (pool.parent.parent / ".hourly-visual.json").unlink()
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    live = host.skill("members", membership("A", "2026-12-01T22:02:00", [member("X")]))
    assert live["complete"] is True
    assert live["changes"] == [{"instrument_id": "X", "kind": "current"}]


def test_first_partial_board_invalidates_only_changed_daily_watermark(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T21:00:00")
    rows = [group("A", version="v1"), group("B", version="v1")]
    baseline = board("2026-12-01T21:01:00", "2026-12-01T20:30+08:00", rows)
    assert host.skill("board", baseline)["status"] == "baseline"
    host.closeout("2026-12-02", baseline | {"page_evidence": "fixture/formal-b12b"})
    (visual_pool_path(host).parent.parent / ".hourly-visual.json").unlink()

    host.tick("2026-12-01T22:00:00")
    partial = host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00",
        [group("A", version="v2")], complete=False,
    ))
    assert partial["status"] == "partial"

    host.tick("2026-12-01T23:00:00")
    recovery = host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", rows,
    ))
    assert recovery["candidates"] == ["A"]


@pytest.mark.parametrize("scan_now", [False, True], ids=["deferred", "immediate"])
def test_same_page_recovery_from_partial_receipt_allows_member_scan(host, scan_now):
    host.tick("2026-12-01T16:00:00")
    page = "2026-12-01T20:30+08:00"
    row_b = group("B", strength=50)
    host.closeout("2026-12-02", board(
        "2026-12-01T21:01:00", page, [row_b], complete=False,
    ) | {"page_evidence": "fixture/partial-receipt"})
    row_a = group("A", version="v2")
    host.tick("2026-12-01T22:00:00")
    current = host.skill("board", board("2026-12-01T22:01:00", page, [row_a, row_b]))
    assert current["status"] == "current"
    assert current["candidates"] == ["A"]
    state = visual_pool_path(host).parent.parent / ".hourly-visual.json"
    assert "A" not in json.loads(state.read_bytes())["class_versions"]
    if scan_now:
        assert host.skill("members", membership(
            "A", "2026-12-01T22:02:00", [member("X")],
        ))["complete"] is True
    else:
        host.tick("2026-12-01T23:00:00")
        assert host.skill("board", board(
            "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [row_a, row_b],
        ))["candidates"] == ["A"]


@pytest.mark.parametrize("old_at", ["21:03:00", "21:20:00"], ids=["tied", "later"])
def test_same_page_unversioned_scan_cannot_supply_explicit_candidate_members(
    host, old_at,
):
    pool, _ = archived_class_scan(host, "UNVERSIONED", observed=old_at, version=None)
    host.closeout("2026-12-02", board(
        "2026-12-01T20:01:00", "2026-12-01T19:30+08:00", [group("B", strength=50)],
    ) | {"page_evidence": "fixture/baseline"})
    (pool.parent.parent / ".hourly-visual.json").unlink()
    assert host.skill("board", board(
        "2026-12-01T21:02:00", "2026-12-01T20:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    live = host.skill("members", membership(
        "A", "2026-12-01T21:03:00", [member("VERSIONED")],
    ))
    assert live["complete"] is True
    assert [(row["instrument_id"], row["signals"]) for row in live["members"]] == [
        ("VERSIONED", []),
    ]


def test_tied_cross_page_partial_boards_keep_acquisition_on_its_own_page(host):
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A")],
        complete=False,
    ))["status"] == "partial"
    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    earlier, = value["board_observations"]
    later_page = "2026-12-01T21:00:00+08:00"
    later = earlier | {
        "page_timestamp": later_page, "page_timestamp_display": later_page,
        "page_evidence": "fixture/newer-page",
        "rows": [group("B") | {"applicable": True}],
    }
    snapshots = []
    for ordering in ([earlier, later], [later, earlier]):
        pool.write_text(json.dumps(value | {"board_observations": ordering}))
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode == 0, result.stderr
        exported = json.loads(result.stdout)
        snapshots.append(exported)
        pages = {
            row["name"]: row["page_timestamp"] for row in exported["board"]["rows"]
        }
        assert pages == {
            "A": "2026-12-01T20:30:00+08:00", "B": later_page,
        }
        acquisition = exported["board_acquisition"]
        assert acquisition["coverage"] == "partial"
        assert acquisition["page_time_iso"] == later_page
        assert [row["name"] for row in acquisition["rows"]] == ["B"]
    assert snapshots[0] == snapshots[1]


@pytest.mark.parametrize(
    "reverse", [False, True], ids=["selected-first", "selected-last"],
)
def test_tied_cross_page_acquisition_keeps_agreeing_version(host, reverse):
    pool, value = archived_class_scan(host)
    first = value["board_observations"][-1]
    selected = first | {
        "complete": False, "header_count": 2, "roster_names": ["A", "B"],
    }
    later_page = "2026-12-01T21:00:00+08:00"
    later = first | {
        "complete": False, "roster_complete": False,
        "tail_seen": False, "tail_evidence": None,
        "page_timestamp": later_page, "page_timestamp_display": later_page,
    }
    del later["roster_names"]
    tied = [selected, later]
    if reverse:
        tied.reverse()
    value["board_observations"] = tied
    pool.write_text(json.dumps(value))

    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    acquisition = exported["board_acquisition"]
    assert acquisition["coverage"] == "partial"
    assert acquisition["page_time_iso"] == "2026-12-01T20:30:00+08:00"
    row, = acquisition["rows"]
    assert (row["name"], row["version"]) == ("A", "v1")
    scan, = acquisition["hourly_comparison_members"]
    assert scan["version_key"] == ["class", "v1"]
    assert [row["instrument_id"] for row in scan["members"]] == ["OLD"]
    visible, = exported["board"]["rows"]
    assert visible["name"] == "A"
    assert visible["page_timestamp"] == later_page


@pytest.mark.parametrize("reverse", [False, True], ids=["local-first", "utc-first"])
def test_equivalent_page_offsets_preserve_complete_board_and_comparison(host, reverse):
    pool, value = archived_class_scan(host, version=None)
    initial = value["board_observations"].pop()
    local = "2026-12-01T21:00:00+08:00"
    utc = "2026-12-01T13:00:00+00:00"
    tied = [
        initial | {"page_timestamp": page, "page_timestamp_display": page}
        for page in ((utc, local) if reverse else (local, utc))
    ]
    value["board_observations"].extend(tied)
    scan, = value["member_observations"]
    scan.update(
        page_timestamp=utc, page_timestamp_display=utc, version_key=["page", utc],
    )
    pool.write_text(json.dumps(value))

    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert exported["board"]["complete"] is True
    assert [row["name"] for row in exported["board"]["rows"]] == ["A"]
    acquisition = exported["board_acquisition"]
    assert acquisition["coverage"] == "complete"
    assert [row["name"] for row in acquisition["rows"]] == ["A"]
    comparison, = acquisition["hourly_comparison_members"]
    assert comparison["page_timestamp"] == utc
    assert [row["instrument_id"] for row in comparison["members"]] == ["OLD"]


@pytest.mark.parametrize("offset", ["+08:00", "+00:00"])
def test_latest_tied_scan_source_uses_page_instant(host, offset):
    pool, value = archived_class_scan(host)
    first = value["board_observations"][-1]
    old_page = "2026-12-01T21:00:00+08:00"
    newer_hour = "21" if offset == "+08:00" else "13"
    new_page = f"2026-12-01T{newer_hour}:15:00{offset}"
    older = first | {
        "observed_at": "2026-12-01T21:16:00+08:00",
        "page_timestamp": old_page, "page_timestamp_display": old_page,
    }
    newer = first | {
        "observed_at": "2026-12-01T21:17:00+08:00",
        "page_timestamp": new_page, "page_timestamp_display": new_page,
    }
    removed = newer | {
        "observed_at": "2026-12-01T21:18:00+08:00",
        "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
    }
    value["board_observations"][-1:] = [older, newer, removed]
    template, = value["member_observations"]
    tied = [
        template | {
            "observed_at": "2026-12-01T21:19:00+08:00", "source": f"fixture/{label}",
            "page_timestamp": page, "page_timestamp_display": page,
        } for page, label in ((old_page, "older"), (new_page, "newer"))
    ]
    for order in permutations(tied):
        pool.write_text(json.dumps(value | {"member_observations": order}))
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode == 0, result.stderr
        last = json.loads(result.stdout)["historical_classes"]["A"]["last_scan"]
        assert last["source"] == "fixture/newer"
        assert last["page_timestamp_display"] == new_page


def test_later_unversioned_dispute_keeps_prior_version_conflict_open(host):
    pool, value = archived_class_scan(host)
    first = value["board_observations"][-1]
    versioned = first | {"rows": [first["rows"][0] | {"version": "v2"}]}
    unversioned = first | {
        "observed_at": "2026-12-01T21:03:00+08:00",
        "rows": [group("A") | {"applicable": True}],
    }
    other_roster = unversioned | {
        "roster_names": ["B"], "rows": [group("B") | {"applicable": True}],
    }
    value["board_observations"].extend([
        versioned, unversioned, other_roster,
        unversioned | {"observed_at": "2026-12-01T21:05:00+08:00"},
        versioned | {"observed_at": "2026-12-01T21:06:00+08:00"},
    ])
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:05:30+08:00")
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["classes"]["A"]
    assert current["board_scope_conflict"] is True
    assert current["complete"] is False
    assert current["members"] == []
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    current = exported["classes"]["A"]
    assert "board_scope_conflict" not in current
    assert current["version_key"] == ["class", "v2"]
    assert current["status"] == "pending_rescan"
    assert exported["board_acquisition"]["coverage"] == "complete"


def test_resolved_ambiguous_epoch_keeps_earlier_matching_scan(host):
    pool, value = archived_class_scan(host, observed="21:03:00")
    first = value["board_observations"][-1]
    versioned = first | {"rows": [first["rows"][0] | {"version": "v2"}]}
    value["board_observations"].append(versioned)
    old, = value["member_observations"]
    value["member_observations"].append(old | {
        "observed_at": "2026-12-01T21:02:00+08:00",
        "class_version": "v2", "version_key": ["class", "v2"],
        "members": [member("NEW")],
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:04:00+08:00")
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["classes"]["A"]
    assert current["board_scope_conflict"] is True
    assert current["members"] == []
    assert {row["instrument_id"] for row in current["prior_version_members"]} == {
        "NEW", "OLD",
    }

    value["board_observations"].append(versioned | {
        "observed_at": "2026-12-01T21:05:00+08:00",
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    current = exported["classes"]["A"]
    assert current["complete"] is True
    assert [row["instrument_id"] for row in current["members"]] == ["NEW"]
    assert [row["instrument_id"] for row in current["prior_version_members"]] == ["OLD"]
    comparison, = exported["board_acquisition"]["hourly_comparison_members"]
    assert comparison["observed_at"] == "2026-12-01T21:02:00+08:00"
    assert comparison["class_version"] == "v2"
    assert [row["instrument_id"] for row in comparison["members"]] == ["NEW"]


def test_ambiguous_parent_resolved_below_strength_keeps_scan_in_history(host):
    pool, value = archived_class_scan(host)
    eligible = value["board_observations"][-1]
    row, = eligible["rows"]
    disputed_at = "2026-12-01T21:01:30+08:00"
    low_strength = eligible | {"rows": [row | {"strength": 50}]}
    value["board_observations"].extend([
        low_strength | {"observed_at": disputed_at},
        eligible | {"observed_at": disputed_at, "rows": [row | {"version": "v2"}]},
        low_strength | {"observed_at": "2026-12-01T21:05:00+08:00"},
    ])
    pool.write_text(json.dumps(value))

    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["classes"]["A"]
    assert current["complete"] is False
    assert current["status"] == "pending_rescan"
    assert current["members"] == []
    old, = current["prior_version_members"]
    assert old["instrument_id"] == "OLD"
    assert old["observed_at"] == "2026-12-01T21:02:00+08:00"


@pytest.mark.parametrize("other_strength", [50, 83], ids=["neither", "other-only"])
def test_ambiguity_resolution_requires_eligible_matching_observation(
    host, other_strength,
):
    pool, value = archived_class_scan(host)
    prior = value["board_observations"][-1]
    row, = prior["rows"]
    disputed_at = "2026-12-01T21:01:30+08:00"
    value["board_observations"].extend([
        prior | {"observed_at": disputed_at, "rows": [row | {"strength": 50}]},
        prior | {
            "observed_at": disputed_at,
            "rows": [row | {"strength": other_strength, "version": "v2"}],
        },
        prior | {"observed_at": "2026-12-01T21:05:00+08:00"},
    ])
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert exported["board_acquisition"]["hourly_comparison_members"] == []
    current = exported["classes"]["A"]
    assert current["status"] == "pending_rescan"
    assert current["complete"] is False
    assert current["members"] == []
    old, = current["prior_version_members"]
    assert old["instrument_id"] == "OLD"
    assert old["observed_at"] == "2026-12-01T21:02:00+08:00"


@pytest.mark.parametrize("remove", [False, True], ids=["continuity", "reentry"])
def test_same_page_unversioned_parent_cannot_revive_superseded_scan(host, remove):
    pool, value = archived_class_scan(host, observed="21:04:00")
    first = value["board_observations"][-1]
    row = first["rows"][0].copy()
    del row["version"]
    value["board_observations"].append(first | {
        "observed_at": "2026-12-01T21:02:00+08:00", "rows": [row | {"version": "v2"}],
    })
    if remove:
        value["board_observations"].append(first | {
            "observed_at": "2026-12-01T21:02:30+08:00",
            "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
        })
    value["board_observations"].append(first | {
        "observed_at": "2026-12-01T21:03:00+08:00", "rows": [row],
    })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["classes"]["A"]
    assert current["status"] == "pending_rescan"
    assert current["complete"] is False
    assert current["members"] == []
    expected = ["page", "2026-12-01T20:30:00+08:00"] if remove else ["class", "v2"]
    assert current["version_key"] == expected
    old, = current["prior_version_members"]
    assert (old["instrument_id"], old["version_key"]) == ("OLD", ["class", "v1"])


@pytest.mark.parametrize(
    "initial", [False, True], ids=["tied-first", "confirmed-first"],
)
def test_version_supersession_survives_conflict_and_removal(host, initial):
    pool, value = archived_class_scan(host, observed="21:04:00")
    original = value["board_observations"][-1]
    old_row, = original["rows"]
    unversioned = old_row.copy()
    del unversioned["version"]
    tied_at = "2026-12-01T21:01:30+08:00"
    tied = [
        original | {"observed_at": tied_at, "rows": [old_row | {"version": version}]}
        for version in ("v1", "v2")
    ]
    boards = value["board_observations"]
    before = boards if initial else boards[:-1]
    after = [
        original | {
            "observed_at": "2026-12-01T21:02:00+08:00",
            "rows": [old_row | {"version": "v2"}],
        },
        original | {
            "observed_at": "2026-12-01T21:02:30+08:00",
            "rows": [group("B") | {"applicable": True}], "roster_names": ["B"],
        },
        original | {"observed_at": "2026-12-01T21:03:00+08:00", "rows": [unversioned]},
    ]
    observed = []
    for order in permutations(tied):
        timeline = [*before, *order, *after]
        pool.write_text(json.dumps(value | {"board_observations": timeline}))
        result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert result.returncode == 0, result.stderr
        current = json.loads(result.stdout)["classes"]["A"]
        observed.append(current)
        assert current["complete"] is False
        assert current["status"] == "pending_rescan"
        assert current["members"] == []
        prior, = current["prior_version_members"]
        assert prior["instrument_id"] == "OLD"
        assert prior["version_key"] == ["class", "v1"]
    assert observed[0] == observed[1]


def test_tied_board_rows_with_different_verified_markets_conflict(host):
    pool, value = archived_class_scan(host)
    original = value["board_observations"].pop()
    dual = equity_board_target(deepcopy(original), "2026-12-01", market="US")
    equity_board_target(dual, "2026-12-01", market="CN")
    for market in ("CN", "US"):
        value["board_observations"].append(dual | {
            "rows": [original["rows"][0] | {"market": market}],
        })
    pool.write_text(json.dumps(value))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode == 0, result.stderr
    exported = json.loads(result.stdout)
    assert exported["board"]["complete"] is False
    assert exported["board_acquisition"]["coverage"] == "partial"
    assert exported["board_acquisition"]["rows"] == []
    assert exported["classes"]["A"]["board_scope_conflict"] is True


def test_member_changes_use_comparable_daily_evidence(host):
    host.tick("2026-12-01T08:00:00")
    host.closeout("2026-12-01", board(
        "2026-12-01T15:14:00", "2026-12-01T09:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ) | {
        "page_evidence": "fixture/screen",
        "hourly_comparison_members": [membership(
            "美元", "2026-12-01T15:15:00",
            [member("UUP", data_date="2026-11-30", strength=81),
             member("UDN", data_date="2026-11-30")],
        )],
    })
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T09:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ))
    host.tick("2026-12-02T08:00:00")
    host.tick("2026-12-02T11:00:00")
    host.skill("board", board(
        "2026-12-02T11:01:00", "2026-12-02T10:30+08:00", [group("美元")],
    ))
    partial = host.skill("members", membership(
        "美元", "2026-12-02T11:02:00",
        [member("UUP"), member("BIL")], complete=False,
    ))
    assert partial["changes"] == [
        {"instrument_id": "UUP", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "BIL", "kind": "current"},
    ]
    assert partial["complete"] is False
    complete = host.skill("members", membership(
        "美元", "2026-12-02T11:03:00", [member("UUP"), member("BIL")],
    ))
    assert complete["changes"] == [
        {"instrument_id": "UUP", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "BIL", "kind": "added"},
        {"instrument_id": "UDN", "kind": "removed"},
    ]
    assert complete["complete"] is True


def test_hourly_indicators_distinguish_page_update_class_update_and_row_date(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T09:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ))
    host.tick("2026-12-02T00:00:00")
    stale = host.skill("board", board(
        "2026-12-02T00:01:00", "2026-12-01T23:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ))
    assert stale["page_update"] == "stale"
    assert stale["candidates"] == []
    host.tick("2026-12-02T08:00:00")
    host.tick("2026-12-02T10:00:00")
    observed = host.skill("board", board(
        "2026-12-02T10:01:00", "更新日期：12/02 09:30",
        [group("美元"), group("黄金", indicator="flashing_yellow"),
         group("油", indicator=None)],
    ) | {"page_time_iso": "2026-12-02T09:30+08:00"})
    assert observed["page_update"] == "updated"
    assert observed["page_timestamp"] == "2026-12-02T09:30:00+08:00"
    assert observed["page_timestamp_display"] == "更新日期：12/02 09:30"
    assert observed["classes"] == [
        {"name": "美元", "update": "updated", "data_date": "2026-12-01"},
        {"name": "黄金", "update": "updating", "data_date": "2026-12-01"},
        {"name": "油", "update": "unknown", "data_date": "2026-12-01"},
    ]
    assert observed["candidates"] == ["美元"]


def test_midnight_and_next_1600_preserve_one_hourly_owner(host):
    host.native_tick("2026-12-01T16:00:00")
    host.native_tick("2026-12-01T23:00:00")
    host.native_tick("2026-12-02T00:00:00")
    host.native_tick("2026-12-02T16:00:00")
    assert [tab["name"] for tab in host.actions.tabs] == [
        "trend507-2026-12-02", "trend507-2026-12-03",
    ]
    assert [terminal for terminal, _ in host.actions.events] == ["t1", "t1", "t1", "t2"]


def test_hourly_runs_in_selected_idle_original_tab_once(host):
    host.native_tick("2026-12-01T16:00:00", via_launchd=True)
    [tab] = host.actions.tabs
    host.actions.focus = tab["id"]
    host.actions.status = "idle"

    host.native_tick("2026-12-01T17:00:00", via_launchd=True)
    host.native_tick("2026-12-01T17:00:10", via_launchd=True)
    host.native_tick("2026-12-01T18:00:00", via_launchd=True)
    host.native_tick("2026-12-01T18:00:20", via_launchd=True)
    assert host.actions.tabs == [tab]
    assert [terminal for terminal, _ in host.actions.events] == ["t1", "t1", "t1"]
    for hour, (_, prompt) in zip((17, 18), host.actions.events[1:], strict=True):
        assert f"小时视觉观察 2026-12-01T{hour}:00+08:00" in prompt

    host.actions.status = "working"
    host.native_tick("2026-12-01T19:00:00", via_launchd=True)
    host.actions.status = "idle"
    host.native_tick("2026-12-01T19:00:10", via_launchd=True)
    assert len(host.actions.events) == 3
    assert [args[:-1] for args in host.actions.send_args] == [
        ["send", "--json", "--if", "idle", "t1"],
        ["send", "--json", "--if", "idle", "t1"],
    ]


def test_hourly_restart_skips_duplicate_busy_and_unknown_slots(host):
    host.tick("2026-12-01T16:00:00")
    entered = Event()
    settle = Event()

    def send_in_progress():
        entered.set()
        assert settle.wait(timeout=3)

    host.actions.on_send = send_in_progress
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(host.tick, "2026-12-01T17:00:00")
        try:
            assert entered.wait(timeout=3)
            host.tick("2026-12-01T17:00:01")
            assert len(host.actions.events) == 2
        finally:
            settle.set()
        first.result(timeout=3)
    host.actions.on_send = lambda: None
    host.tick("2026-12-01T17:00:11")
    assert len(host.actions.events) == 2

    host.actions.status = "working"
    host.tick("2026-12-01T18:00:00")
    host.actions.status = "done"
    host.tick("2026-12-01T18:00:30")
    host.actions.focus = None
    host.tick("2026-12-01T19:00:00")
    host.actions.focus = "outside-tab"
    host.tick("2026-12-01T19:00:25")
    host.tick("2026-12-01T20:07:00")
    assert len(host.actions.events) == 2

    host.actions.send_timeout = True
    assert "unknown" in host.tick("2026-12-01T21:00:00")
    host.actions.send_timeout = False
    host.native_tick("2026-12-01T21:00:30")
    host.native_tick("2026-12-01T20:00:00")
    assert len(host.actions.events) == 3


@pytest.mark.parametrize("at", ["08:30:00", "08:32:00"])
@pytest.mark.parametrize("has_original", [False, True])
def test_half_hour_never_dispatches(host, at, has_original):
    if has_original:
        host.tick("2026-12-01T16:00:00")
    tabs, events = list(host.actions.tabs), list(host.actions.events)
    timestamp = f"2026-12-02T{at}"
    host.native_tick(timestamp, via_launchd=True)
    assert host.actions.native_wakes == []
    assert host.tick(timestamp) == "outside scheduled slot"
    assert host.actions.tabs == tabs and host.actions.events == events


def test_login_stop_survives_handoff_and_reports_in_plain_chinese(host):
    host.tick("2026-12-01T16:00:00")
    blocked = host.skill("board", {
        "observed_at": "2026-12-01T16:01+08:00",
        "blocker": "login_security", "source": "fixture/actual-security-prompt",
    })
    assert blocked["status"] == "login_security" and blocked["candidates"] == []
    assert blocked["notice"] == (
        "微信出现登录或安全验证，趋势动物读榜已暂停。"
        "请在官方微信手动处理，恢复后在原日报 tab 告知。"
    )
    host.tick("2026-12-01T17:00:00")
    assert len(host.actions.events) == 1

    assert host.tick("2026-12-02T08:00:00") == "visual checks paused"
    assert host.tick("2026-12-02T11:00:00") == "visual checks paused"
    assert len(host.actions.events) == 1
    host.tick("2026-12-02T16:00:00")
    assert "先读小时暂停状态" in host.actions.events[-1][1]
    again = host.skill("status", {})
    assert again["status"] == "login_security" and "notice" not in again
    # The pause also prevents recovery of a missing tab on a later report day.
    assert host.tick("2026-12-03T17:00:00") == "visual checks paused"
    assert len(host.actions.tabs) == len(host.actions.events) == 2
    host.tick("2026-12-04T16:00:00")
    assert host.skill("status", {})["status"] == "login_security"
    assert host.tick("2026-12-04T17:00:00") == "visual checks paused"
    assert len(host.actions.events) == 3
    recovery = board(
        "2026-12-04T17:03:00", "2026-12-04T16:30+08:00", [group("美元")],
    )
    slot = "2026-12-04T17:00+08:00"
    assert host.skill("recover", recovery, slot=slot)["status"] == "recovery_unverified"
    assert host.skill("recover", recovery | {
        "manual_confirmation": True,
    }, slot=slot)["status"] == "recovered"
    host.tick("2026-12-04T18:00:00")
    assert len(host.actions.events) == 4


def test_late_board_and_sync_status_are_reported_separately(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-02T08:00:00")
    host.closeout(
        "2026-12-02",
        {
            "observed_at": "2026-12-02T09:11+08:00",
            "blocking_step": "WeChat login prompt",
            "blocking_kind": "login_security",
        },
    )
    blocked = host.diagnostics("2026-12-02", uploaded=False)
    assert "登录或安全验证" in blocked["board"]
    assert "本轮未完整读到" in blocked["board"] and "手动" in blocked["board"]
    assert "上传待确认" in blocked["sync"]
    assert "上传" not in blocked["board"] and "母榜" not in blocked["sync"]
    assert len(host.actions.events) == 2

    host.closeout(
        "2026-12-02",
        board(
            "2026-12-02T09:11:00",
            "2026-12-02T08:55+08:00",
            [group("美元")],
            complete=False,
        )
        | {"page_evidence": "fixture/screen"},
    )
    partial = host.diagnostics("2026-12-02", uploaded=False)
    assert partial["board"].startswith("本轮未核实完整")
    assert "登录" not in partial["board"]
    assert partial["sync"] == blocked["sync"]
    assert len(host.actions.events) == 2

    host.closeout(
        "2026-12-02",
        board("2026-12-02T09:11:00", "2026-12-02T08:55+08:00", [group("美元")])
        | {"page_evidence": "fixture/screen"},
    )
    assert host.diagnostics("2026-12-02", uploaded=False) == {"sync": blocked["sync"]}

    host.closeout(
        "2026-12-02",
        board(
            "2026-12-02T09:13:00",
            "2026-12-02T08:55+08:00",
            [group("美元")],
        )
        | {"page_evidence": "fixture/screen"},
    )
    late = host.diagnostics("2026-12-02", uploaded=True)
    assert late["board"] == (
        "金融资产母榜于 09:13 读全，晚于本版截至时间（09:12）。"
        "请按原报告日核对适用数据，符合条件后再作正式修订。"
    )
    assert host.diagnostics("2026-12-02", uploaded=False, from_revision=True) == {
        "board": late["board"], "sync": blocked["sync"],
    }
    assert "登录" not in late["board"] and "sync" not in late
    terminal, notice = host.actions.events[-1]
    assert terminal == "t1"
    instruction, placement, detail = notice.splitlines()
    assert detail == late["board"]
    assert "在卡片前紧邻的一条普通中文消息单独说明" in placement
    assert "独立最终回复逐字显示正式计划卡" in placement
    receipt = host.config / "daily-state/2026-12-02.paper-handoff.json"
    token = json.loads(receipt.read_bytes())["token"]
    plan_command = f"paper_cli plan --handoff {token}"
    policy_command = f"paper_cli scheduled-danger --handoff {token}"
    assert instruction.index(plan_command) < instruction.index(policy_command)
    assert (
        "for authenticated danger signals, a current instrument temperature of 平, "
        "or an explicit right-side-end on attributed simulated stock longs"
        in instruction
    )
    assert "show the exact plan display by itself in a final reply" in instruction
    assert (
        "Openings still require an explicit original-tab user decision"
    ) in instruction


def test_unreadable_pause_state_blocks_recovery(host):
    state = host.root / "reports/_evidence/.hourly-visual.json"
    state.parent.mkdir(parents=True)
    state.write_text("{broken pause state")
    assert host.tick("2026-12-02T11:00:00") == "visual checks paused"
    assert host.actions.tabs == host.actions.events == []


def test_recovery_accepts_current_verified_displayed_page_time(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", {
        "observed_at": "2026-12-01T16:04+08:00",
        "blocker": "login_security", "source": "fixture/actual-security-prompt",
    })
    recovery = board(
        "2026-12-01T16:07:00", "12/01 09:30", [group("美元", data_date="2026-11-30")],
    ) | {"page_time_iso": "2026-12-01T09:30+08:00", "manual_confirmation": True}
    assert host.skill("recover", recovery | {
        "manual_confirmation": False,
    })["status"] == "recovery_unverified"
    assert host.skill("recover", recovery | {
        "group": "全国房产",
    })["status"] == "recovery_unverified"
    assert host.skill("recover", recovery | {
        "page_time_iso": "2026-12-01T10:30+08:00",
    })["status"] == "recovery_unverified"
    assert host.skill("recover", recovery | {
        "observed_at": "2026-12-01T16:03+08:00",
    })["status"] == "recovery_unverified"
    assert host.skill("recover", recovery)["status"] == "recovered"
    host.tick("2026-12-01T17:00:00")
    host.skill("board", board(
        "2026-12-01T17:02:00", "2026-12-01T09:30+08:00",
        [group("美元", data_date="2026-11-30")],
    ))
    assert host.skill("recover", recovery, slot="2026-12-01T16:00+08:00")[
        "status"
    ] == "stale_slot"


def test_held_pass_runs_once_on_first_eligible_report_day_wake(host):
    host.tick("2026-12-01T16:00:00")
    host.tick("2026-12-01T16:00:10")
    assert len(host.actions.tabs) == len(host.actions.events) == 1
    prompt = host.actions.events[0][1]
    assert "held-exit-targets" in prompt
    assert "逐只等待持仓指标更新" in prompt
    host.tick("2026-12-01T17:00:00")
    host.tick("2026-12-01T17:00:10")
    assert len(host.actions.events) == 2
    assert "只补未解决标的" in host.actions.events[-1][1]
    host.actions.status = "working"
    host.tick("2026-12-01T18:00:00")
    assert len(host.actions.events) == 2


def test_held_pass_independent_of_board_and_0800(host):
    host.tick("2026-12-01T16:00:00")
    host.skill(
        "board",
        board(
            "2026-12-01T16:01:00",
            "2026-12-01T09:30+08:00",
            [group("美元", strength=50, data_date="2026-11-30")],
        ),
    )
    host.tick("2026-12-01T23:00:00")
    host.tick("2026-12-02T00:00:00")
    for _, prompt in host.actions.events:
        assert "held-exit-targets" in prompt
        assert "独立于母榜阈值" in prompt
    assert len(host.actions.tabs) == 1


def test_evening_formal_pass_selects_only_newly_ready_classes(host):
    host.tick("2026-12-03T19:00:00")
    applicability = {
        "targets": {"CN": "2026-12-03", "HK": "2026-11-27"},
        "target_evidence": {
            "CN": {"state": "verified", "report_date": "2026-12-04",
                   "basis_date": "2026-12-03", "kind": "equity",
                   "sessions": ["2026-12-02", "2026-12-03"],
                   "covered_through": "2026-12-03", "source": "fixture/CN-calendar"},
            "HK": {"state": "verified", "report_date": "2026-12-04",
                   "basis_date": "2026-12-03", "kind": "equity",
                   "sessions": ["2026-11-27"], "covered_through": "2026-12-03",
                   "source": "fixture/verified-holiday-calendar"},
        },
    }
    rows = [
        group("甲", version="a1", market="CN", data_date="2026-12-03"),
        group("旧父类", version="b1", market="CN", data_date="2026-11-27",
              member_data_date="2026-12-03"),
        group("假日", version="h1", market="HK", data_date="2026-11-27"),
        group("未知归属", version="u1", market=None, data_date="2026-12-03"),
        group("美股", version="us1", market="US", data_date="2026-12-03"),
    ]
    observed = board("2026-12-03T19:01:00", "2026-12-03T17:30:00+08:00", rows)
    observed["applicability"] = applicability
    result = host.skill("board", observed)
    assert result["publishable_classes"] == ["甲", "假日"]
    assert result["candidates"] == []  # no comparison needed for first publication
    assert "publish-report" in host.actions.events[-1][1]

    host.tick("2026-12-03T20:00:00")
    advanced = observed | {"observed_at": "2026-12-03T20:01:00+08:00",
                           "page_timestamp": "2026-12-03T19:30:00+08:00",
                           "rows": [row | {"version": row["version"] + "-new"}
                                    for row in rows]}
    result = host.skill("board", advanced)
    assert result["publishable_classes"] == result["candidates"] == ["甲", "假日"]
    assert host.skill("members", membership(
        "旧父类", "2026-12-03T20:02:00",
        [member("fresh-child", data_date="2026-12-03")],
    ))["complete"] is False

    # Old observation-only inputs remain readable, but cannot authorize actions.
    host.tick("2026-12-03T21:00:00")
    legacy = advanced | {"observed_at": "2026-12-03T21:01:00+08:00",
                         "page_timestamp": "2026-12-03T20:30:00+08:00"}
    legacy.pop("applicability")
    result = host.skill("board", legacy)
    assert result.get("publishable_classes", []) == result["candidates"] == []
    assert len(result["classes"]) == len(rows)
    host.tick("2026-12-03T22:00:00")
    empty = board("2026-12-03T22:01:00", "2026-12-03T22:00:00+08:00", [])
    assert host.skill("board", empty).get("publishable_classes", []) == []
    host.tick("2026-12-03T23:00:00")
    wrong_day = advanced | {
        "observed_at": "2026-12-03T23:01:00+08:00",
        "page_timestamp": "2026-12-03T22:30:00+08:00", "tail_seen": False,
        "applicability": applicability | {"target_evidence": {
            **applicability["target_evidence"],
            "CN": applicability["target_evidence"]["CN"] | {
                "report_date": "2026-12-03",
            },
        }},
    }
    partial = host.skill("board", wrong_day)
    assert partial["status"] == "partial"
    assert partial["publishable_classes"] == ["假日"]
    assert partial["candidates"] == []


@pytest.mark.parametrize(
    "interruption", ["removed", "version-change", "board-conflict"],
)
def test_b19_board_rescan_after_pool_write_without_state_save(host, interruption):
    pool, _ = archived_class_scan(host, "X")
    state_path = pool.parent.parent / ".hourly-visual.json"
    saved = state_path.read_bytes()
    rows = {
        "removed": [group("B", strength=50)],
        "version-change": [group("A", version="v2")],
        "board-conflict": [group("A", version="v1"), group("A", version="v2")],
    }[interruption]
    page = "2026-12-01T20:30:00+08:00"
    host.tick("2026-12-01T22:00:00")
    host.skill("board", board("2026-12-01T22:01:00", page, rows))
    clean_state = state_path.read_bytes()
    host.tick("2026-12-01T23:00:00")
    next_board = board("2026-12-01T23:01:00", page, [group("A", version="v1")])
    state_path.write_bytes(saved)
    assert host.skill("board", next_board)["candidates"] == ["A"]
    state_path.write_bytes(clean_state)
    assert host.skill("board", next_board)["candidates"] == ["A"]
    exported = export_visual_pool(host, pool, "2026-12-01T23:02:00+08:00")
    assert exported.returncode == 0, exported.stderr
    current = json.loads(exported.stdout)["classes"]["A"]
    assert current["status"] == "pending_rescan"
    assert current["members"] == []


@pytest.mark.parametrize(
    "reverse", [False, True], ids=["partial-first", "complete-first"],
)
@pytest.mark.parametrize("retained", ["v1", "v0"], ids=["disputed", "unrelated"])
def test_b19_incomplete_hourly_scan_clears_only_disputed_markers(
    host, reverse, retained,
):
    start_hourly_candidate(host)
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    original = json.loads(state_path.read_bytes())
    marker = [retained, "2026-12-01"]
    marker_at = "2026-12-01T20:55:00+08:00"
    for field in ("class_versions", "prior_classes"):
        original[field]["A"] = marker
    for field in ("watermark_at", "prior_watermark_at"):
        original[field] = {"A": marker_at}
    state_path.write_text(json.dumps(original))

    at = "2026-12-01T21:02:00"
    partial = membership("A", at, [member("X", strength=80)], class_version="v1",
                         complete=False)
    complete = membership("A", at, [member("X", strength=90)], class_version="v1")
    first, second = (complete, partial) if reverse else (partial, complete)
    assert host.skill("members", first)["complete"] is reverse
    result = host.skill("members", second)
    assert result["complete"] is False
    assert result["members"] == result["changes"] == []
    saved = json.loads(state_path.read_bytes())
    assert "A" not in saved["completed"]
    assert "A" not in saved.get("completed_at", {})
    persisted = [saved.get(field, {}).get("A") for field in (
        "class_versions", "prior_classes", "watermark_at", "prior_watermark_at",
    )]
    expected = [None] * 4 if retained == "v1" else [marker] * 2 + [marker_at] * 2
    assert persisted == expected
    host.tick("2026-12-01T22:00:00")
    result = host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v1")],
    ))
    assert result["candidates"] == ["A"]


@pytest.mark.parametrize(
    "include_later_v2", [False, True], ids=["control", "mixed-scope"],
)
def test_b19_recovered_scan_checks_reconciled_later_batch_scope(host, include_later_v2):
    start_hourly_candidate(host)
    at = "2026-12-01T21:20:00"
    for version in ("v1", "v2") if include_later_v2 else ("v1",):
        result = host.skill("members", membership(
            "A", at, [member(f"LATER_{version}")],
            class_version=version, complete=False,
        ))
        assert result["complete"] is False
    pool = visual_pool_path(host)
    value = json.loads(pool.read_bytes())
    earlier = value["board_observations"][-1]
    value["board_observations"].append(earlier | {
        "observed_at": "2026-12-01T21:25:00+08:00",
        "rows": [earlier["rows"][0] | {"version": "v1"}],
    })
    pool.write_text(json.dumps(value))
    recovered = host.skill("members", membership(
        "A", "2026-12-01T21:03:00", [member("VALID_V2")], class_version="v2",
    ))
    assert recovered["status"] == "partial"
    assert recovered["complete"] is False
    assert recovered["members"] == recovered["stale_members"] == []
    assert recovered["changes"] == []


def test_b19_cutoff_parent_inapplicability_reopens_completed_scan(host):
    pool, value = archived_class_scan(host, "VALID", observed="21:03:00")
    eligible = value["board_observations"][-1]
    value["board_observations"].append(eligible | {
        "observed_at": "2026-12-01T21:10:00+08:00",
        "rows": [eligible["rows"][0] | {
            "indicator": "flashing_yellow", "applicable": False,
        }],
    })
    pool.write_text(json.dumps(value))
    result = host.skill("members", membership(
        "A", "2026-12-01T21:03:00", [member("VALID", signals=["温转热"])],
    ))
    assert result["status"] == "partial"
    assert result["complete"] is False
    assert result["members"] == result["changes"] == result["stale_members"] == []
    saved = json.loads((pool.parent.parent / ".hourly-visual.json").read_bytes())
    assert "A" not in saved["completed"]
    assert "A" not in saved["active"].get("completions", {})
    assert "A" in saved["active"]["candidates"]
    for cutoff, complete in (("21:04:00", True), ("21:11:00", False)):
        exported = export_visual_pool(host, pool, f"2026-12-01T{cutoff}+08:00")
        assert exported.returncode == 0, exported.stderr
        current = json.loads(exported.stdout)["classes"]["A"]
        assert current["complete"] is complete
        if complete:
            assert [row["instrument_id"] for row in current["members"]] == ["VALID"]
        else:
            assert current["status"] == "parent_not_applicable"
            assert current["members"] == []


@pytest.mark.parametrize("duplicate_strength", [80, 90], ids=["different", "identical"])
def test_b19_intra_scan_member_duplicates_dispute_tied_complete_scan(
    host, duplicate_strength,
):
    start_hourly_candidate(host, "v1")
    at = "2026-12-01T21:02:00"
    result = host.skill("members", membership(
        "A", at, [member("X", strength=duplicate_strength), member("X", strength=90)],
        complete=False,
    ))
    assert result["complete"] is False
    result = host.skill("members", membership("A", at, [member("X", strength=90)]))
    assert result["complete"] is False
    assert result["members"] == result["changes"] == []
    assert [row["instrument_id"] for row in result["conflicting_members"]] == ["X"]

    pool = visual_pool_path(host)
    first, _ = json.loads(pool.read_bytes())["member_observations"]
    assert first["conflicting_members"] == [
        {"instrument_id": "X", "market": "US", "instrument_type": "ETF"},
    ]
    exported = export_visual_pool(host, pool, "2026-12-01T21:15:00+08:00")
    assert exported.returncode == 0, exported.stderr
    current = json.loads(exported.stdout)["classes"]["A"]
    assert current["complete"] is False
    assert current["members"] == []
    assert [row["instrument_id"] for row in current["conflicting_members"]] == ["X"]


def test_b19_single_board_scan_preserves_duplicate_class_scope_conflict(host):
    pool, _ = archived_class_scan(host, "X")
    host.tick("2026-12-01T22:00:00")
    result = host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00",
        [group("A", version="v1"), group("A", version="v2")],
    ))
    assert result["status"] == "partial"
    exported = export_visual_pool(host, pool, "2026-12-01T22:15:00+08:00")
    assert exported.returncode == 0, exported.stderr
    current = json.loads(exported.stdout)["classes"]["A"]
    assert current["status"] == "pending_rescan"
    assert current["complete"] is False
    assert current["board_scope_conflict"] is True
    assert current["members"] == []
    assert [row["instrument_id"] for row in current["prior_version_members"]] == ["X"]
    saved = json.loads((pool.parent.parent / ".hourly-visual.json").read_bytes())
    assert all("A" not in saved.get(field, {}) for field in (
        "completed", "completed_dates", "completed_at", "class_versions",
        "watermark_at", "prior_classes", "prior_watermark_at",
    ))
    last = json.loads(pool.read_bytes())["board_observations"][-1]
    assert last["conflicting_classes"] == ["A"]
    conflicts = last["conflicting_rows"]
    assert [(row["version"], row["applicable"]) for row in conflicts] == [
        ("v1", False), ("v2", False),
    ]


@pytest.mark.parametrize(
    "later_complete", [False, True], ids=["partial-update", "complete-replacement"],
)
def test_b19_daily_comparison_replays_continuous_scans(host, later_complete):
    page = start_hourly_candidate(host, "v1")
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X", strength=80)], complete=False,
    ))["complete"] is False
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v1")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("Y", strength=85)], complete=later_complete,
    ))["complete"] is later_complete
    exported = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T22:15:00+08:00",
    )
    assert exported.returncode == 0, exported.stderr
    receipt = json.loads(exported.stdout)["board_acquisition"]
    assert [scan["members"][0]["instrument_id"]
            for scan in receipt["hourly_comparison_members"]] == ["X", "Y"]
    host.closeout("2026-12-02", receipt)

    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T23:02:00",
        [member("X", strength=90), member("Y", strength=86), member("Z")],
    ))
    x = {"instrument_id": "X", "kind": "added"}
    if not later_complete:
        x.update(kind="changed", fields=["strength"])
    assert scan["changes"] == [
        x, {"instrument_id": "Y", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "Z", "kind": "added" if later_complete else "current"},
    ]


@pytest.mark.parametrize(
    "earlier_partial", [False, True], ids=["single-batch", "replaces-earlier-partial"],
)
def test_b19_comparison_receipt_preserves_raw_tail_but_uses_reconciled_coverage(
    host, earlier_partial,
):
    page = start_hourly_candidate(host)
    if earlier_partial:
        assert host.skill("members", membership(
            "A", "2026-12-01T21:01:30", [member("OLD", strength=80)],
            class_version="v1", complete=False,
        ))["complete"] is False
    at = "2026-12-01T21:02:00"
    host.skill("members", membership(
        "A", at, [member("Z", strength=80)], class_version="v2", complete=False,
    ))
    host.skill("members", membership(
        "A", at, [member("X", strength=90)], class_version="v1",
    ))
    host.tick("2026-12-01T22:00:00")
    host.skill("board", board("2026-12-01T22:01:00", page, [group("A", version="v1")]))
    exported = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T22:15:00+08:00",
    )
    assert exported.returncode == 0, exported.stderr
    value = json.loads(exported.stdout)
    current = value["classes"]["A"]
    assert current["complete"] is False
    assert [row["instrument_id"] for row in current["members"]] == ["X"]
    receipt = value["board_acquisition"]
    *earlier, proof = receipt["hourly_comparison_members"]
    assert [scan["members"][0]["instrument_id"] for scan in earlier] == (
        ["OLD"] if earlier_partial else []
    )
    assert proof["class_version"] == "v1"
    assert proof["tail_seen"] is True
    assert proof["tail_evidence"] == "fixture/member-tail"
    assert proof["member_count"] == 1
    assert proof["complete"] is False
    assert proof["roster_closed"] is True
    host.closeout("2026-12-02", receipt)

    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A", version="v3")],
    ))["candidates"] == ["A"]
    members = [member("X", strength=92), member("Y", strength=85)]
    expected = [
        {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "Y", "kind": "current"},
    ]
    if earlier_partial:
        members.insert(0, member("OLD", strength=95))
        expected.insert(0, {"instrument_id": "OLD", "kind": "current"})
    scan = host.skill("members", membership("A", "2026-12-01T23:02:00", members))
    assert scan["complete"] is True
    assert scan["changes"] == expected


@pytest.mark.parametrize("restore", [False, True], ids=["normal", "interrupted-write"])
def test_board_recovers_first_baseline_from_archived_pool(host, restore):
    host.tick("2026-12-01T16:00:00")
    unchanged = group("B", version="v0")
    first = host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [unchanged],
    ))
    assert first["status"] == "baseline"
    assert first["candidates"] == []
    pool = visual_pool_path(host)
    state = pool.parent.parent / ".hourly-visual.json"
    if restore:
        state.unlink()
    assert len(json.loads(pool.read_bytes())["board_observations"]) == 1

    rows = [group("A", version="v1"), unchanged]
    for hour, page in ((21, "20:30"), (22, "21:30")):
        host.tick(f"2026-12-01T{hour}:00:00")
        result = host.skill("board", board(
            f"2026-12-01T{hour}:01:00", f"2026-12-01T{page}+08:00", rows,
        ))
        assert (result["status"], result["candidates"]) == ("current", ["A"])


@pytest.mark.parametrize("new_page", [False, True], ids=["same-page", "next-page"])
def test_board_recovery_does_not_promote_unscanned_post_baseline_class(host, new_page):
    host.tick("2026-12-01T16:00:00")
    unchanged = group("B", version="v0")
    assert host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [unchanged],
    ))["status"] == "baseline"
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30+08:00"
    rows = [group("A", version="v2"), unchanged]
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, rows,
    ))["candidates"] == ["A"]
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    state_path.unlink()
    if new_page:
        host.tick("2026-12-01T22:00:00")
        at, page = "2026-12-01T22:01:00", "2026-12-01T21:30+08:00"
    else:
        at = "2026-12-01T21:02:00"
    current = host.skill("board", board(at, page, rows))
    assert current["status"] == "current"
    assert current["candidates"] == ["A"]
    state = json.loads(state_path.read_bytes())
    assert state["class_versions"] == state["prior_classes"] == {
        "B": ["v0", "2026-12-01"],
    }


def test_board_recovery_replays_partial_scope_changes_without_advancing_page(host):
    host.tick("2026-12-01T16:00:00")
    baseline_page = "2026-12-01T15:30:00+08:00"
    assert host.skill("board", board(
        "2026-12-01T16:01:00", baseline_page,
        [group("A", version="v1"), group("B", version="v0")],
    ))["status"] == "baseline"
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30+08:00"
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", version="v2")], complete=False,
    ))["status"] == "partial"
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    state_path.unlink()
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [], complete=False,
    ))["status"] == "partial"
    state = json.loads(state_path.read_bytes())
    assert state["page_timestamp"] == baseline_page
    assert state["advanced"] is False
    assert state["class_versions"] == {"B": ["v0", "2026-12-01"]}
    assert state["prior_classes"] == {}


@pytest.mark.parametrize("new_version", [None, "v1"], ids=["unresolved", "reconfirmed"])
def test_hourly_board_preview_gates_publication_after_duplicate_classes(
    host, new_version,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
    ))
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30+08:00"
    conflict = host.skill("board", board(
        "2026-12-01T21:01:00", page,
        [group("A", version="v1"), group("A", version="v2")],
    ))
    assert conflict["status"] == "partial"
    host.tick("2026-12-01T22:00:00")
    result = host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version=new_version)],
    ))
    expected = ["A"] if new_version else []
    assert result["publishable_classes"] == result["candidates"] == expected
    exported = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T22:05:00+08:00",
    )
    assert exported.returncode == 0, exported.stderr
    value = json.loads(exported.stdout)
    for output in ("board", "board_acquisition"):
        assert [row["name"] for row in value[output]["rows"]] == expected


@pytest.mark.parametrize("complete", [False, True], ids=["partial", "full"])
def test_hourly_board_preview_reconciles_conflicting_same_instant_boards(
    host, complete,
):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
    ))
    pool = visual_pool_path(host)
    state = pool.parent.parent / ".hourly-visual.json"
    saved = state.read_bytes()
    host.tick("2026-12-01T21:00:00")
    at, page = "2026-12-01T21:01:00", "2026-12-01T20:30+08:00"
    initial = host.skill("board", board(at, page, [group("A", version="v1")]))
    assert initial["publishable_classes"] == initial["candidates"] == ["A"]

    state.write_bytes(saved)
    current = host.skill("board", board(
        at, page, [group("A", version="v2")], complete=complete,
    ))
    assert current["publishable_classes"] == current["candidates"] == []
    latest = json.loads(pool.read_bytes())["board_observations"][-1]
    assert latest["rows"][0]["applicable"] is True
    markers = json.loads(state.read_bytes())["class_versions"]
    assert "A" not in markers


@pytest.mark.parametrize("restore", [False, True], ids=["normal", "interrupted-write"])
def test_board_restores_member_completion_from_archived_pool(host, restore):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    saved = state_path.read_bytes()
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X")],
    ))["complete"] is True
    if restore:
        state_path.write_bytes(saved)
    host.tick("2026-12-01T22:00:00")
    result = host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v1")],
    ))
    assert result["candidates"] == []
    state = json.loads(state_path.read_bytes())
    assert state["completed"]["A"] == ["class", "v1"]
    assert state["completed_dates"]["A"] == "2026-12-01"
    assert state["completed_at"]["A"] == "2026-12-01T21:02:00+08:00"
    if restore:
        assert state["watermark_at"]["A"] == state["completed_at"]["A"]


@pytest.mark.parametrize(
    "previous_receipt", [False, True], ids=["fresh", "with-history"],
)
def test_prior_members_rejects_other_launch_on_same_report_day(host, previous_receipt):
    if previous_receipt:
        host.tick("2026-12-01T08:00:00")
        host.closeout("2026-12-01", board(
            "2026-12-01T15:14:00", "2026-12-01T09:30+08:00",
            [group("A", data_date="2026-11-30")],
        ) | {
            "page_evidence": "fixture/formal",
            "hourly_comparison_members": [membership(
                "A", "2026-12-01T15:15:00",
                [member("NEW", strength=75, data_date="2026-11-30")],
            )],
        })
    host.tick("2026-12-01T16:00:00")
    host.closeout("2026-12-02", board(
        "2026-12-01T20:01:00", "2026-12-01T19:30+08:00", [group("A", version="v1")],
    ) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T20:02:00", [member("OLD")], class_version="v1",
        )],
    })
    host.tick("2026-12-01T21:00:00")
    launch_path = host.config / "daily-state/2026-12-02.launch.json"
    original = json.loads(launch_path.read_bytes())
    new_launch = "b" * 32 if original["launch"] != "b" * 32 else "c" * 32
    launch_path.write_text(json.dumps(original | {"launch": new_launch}))
    assert not visual_pool_path(host).exists()
    new_scope = ("--launch", new_launch)
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00",
        [group("B", strength=50), group("A", strength=50, data_date="2026-11-30")],
    ), extra=new_scope)
    slot = "2026-12-01T22:00:00+08:00"
    result = host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ), slot=slot, extra=new_scope)
    assert result["candidates"] == ["A"]
    scanned = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ), slot=slot, extra=new_scope)
    assert scanned["complete"] is True
    assert scanned["changes"] == [
        {"instrument_id": "NEW", "kind": "changed", "fields": ["strength"]}
        if previous_receipt else {"instrument_id": "NEW", "kind": "current"},
    ]


@pytest.mark.parametrize("prelaunch_receipt", [False, True], ids=["scan", "receipt"])
def test_prior_members_rejects_evidence_from_before_actual_launch(
    host, prelaunch_receipt,
):
    host.tick("2026-12-01T20:00:00")
    host.tick("2026-12-01T22:00:00")
    launch_path = host.config / "daily-state/2026-12-02.launch.json"
    launch = json.loads(launch_path.read_bytes())
    created = datetime.fromisoformat("2026-12-01T20:00:00+08:00")
    launch["created_ms"] = int(created.timestamp() * 1000)
    launch_path.write_text(json.dumps(launch))
    at = "2026-12-01T19:50:00" if prelaunch_receipt else "2026-12-01T21:01:00"
    page = "2026-12-01T19:30+08:00"
    host.closeout("2026-12-02", board(
        at, page, [group("A", version="v1")],
    ) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T19:45:00", [member("OLD")],
            launch=launch["launch"], report_date="2026-12-02",
            class_version="v1", row_date="2026-12-01", page_timestamp=page,
            scope_continuous=True, slot="2026-12-01T19:00:00+08:00",
        )],
    })
    host.skill("board", board(
        "2026-12-01T20:01:00", "2026-12-01T19:30+08:00", [group("B", strength=50)],
    ), slot="2026-12-01T20:00:00+08:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [{"instrument_id": "NEW", "kind": "current"}]


def test_legacy_partial_receipt_with_a_tail_keeps_earlier_facts(host):
    page = start_hourly_candidate(host, "v1")
    host.closeout("2026-12-02", board(
        "2026-12-01T21:01:00", page, [group("A", version="v1")],
    ) | {"page_evidence": "fixture/formal", "hourly_comparison_members": [
        membership(
            "A", "2026-12-01T21:02:00", [member("X", strength=80)],
            class_version="v1", complete=False,
        ),
        membership(
            "A", "2026-12-01T21:03:00", [member("Y", strength=85)],
            class_version="v1", tail_reconciled=True,
            reconciliation_evidence="fixture/tail-reconciled",
        ) | {"complete": False},
    ]})
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00",
        [member("X", strength=90), member("Y", strength=85)],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [
        {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "Y", "kind": "current"},
    ]


@pytest.mark.parametrize(
    "case", ["wrong-page", "empty-source", "wrong-members", "wrong-complete",
             "empty-partial"],
)
def test_malformed_daily_comparison_does_not_downgrade_prior_coverage(host, case):
    page = start_hourly_candidate(host, "v1")
    invalid = {
        "wrong-page": {"page": "search"},
        "empty-source": {"source": ""},
        "wrong-members": {"members": {}},
        "wrong-complete": {"complete": "false"},
        "empty-partial": {},
    }[case]
    prior = membership(
        "A", "2026-12-01T21:02:00", [member("X")], class_version="v1",
    )
    later = membership(
        "A", "2026-12-01T21:03:00", [], class_version="v1", complete=False,
    ) | {"complete": False} | invalid
    host.closeout("2026-12-02", board(
        "2026-12-01T21:01:00", page, [group("A", version="v1")],
    ) | {
        "page_evidence": "fixture/formal", "hourly_comparison_members": [prior, later],
    })
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X"), member("Y")],
    ))
    assert scan["complete"] is True
    expected_y = "current" if case == "empty-partial" else "added"
    assert scan["changes"] == [
        {"instrument_id": "X", "kind": "current"},
        {"instrument_id": "Y", "kind": expected_y},
    ]


def test_unbounded_private_pool_read_preserves_file_guards(tmp_path):
    script = SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"
    spec = importlib.util.spec_from_file_location("visual_collection", script)
    collection = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collection)
    pool = tmp_path / "visual-evidence-pool.json"
    content = b'{"valid": true}'
    pool.write_bytes(content)
    pool.chmod(0o600)
    symlink = tmp_path / "symlink-pool.json"
    symlink.symlink_to(pool)
    with collection.open_nofollow_dir(tmp_path) as fd:
        with pytest.raises(ValueError, match="exceeds the supported size"):
            collection.read_nofollow_bytes(fd, pool.name, private=True, max_bytes=4)
        assert collection.read_nofollow_bytes(
            fd, pool.name, private=True, max_bytes=None,
        ) == content
        with pytest.raises(ValueError, match="symlink"):
            collection.read_nofollow_bytes(
                fd, symlink.name, private=True, max_bytes=None,
            )
        pool.chmod(0o644)
        with pytest.raises(PermissionError, match="ownership, type or permissions"):
            collection.read_nofollow_bytes(fd, pool.name, private=True, max_bytes=None)
        pool.chmod(0o600)
        os.link(pool, tmp_path / "hardlink-pool.json")
        with pytest.raises(PermissionError, match="ownership, type or permissions"):
            collection.read_nofollow_bytes(fd, pool.name, private=True, max_bytes=None)


def test_member_archive_refuses_pool_without_private_permissions(host):
    start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    original = pool.read_bytes()
    pool.chmod(0o644)
    host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X")],
    ), expected_error="visual input ownership, type or permissions")
    assert pool.read_bytes() == original


@pytest.mark.parametrize(
    "mode", ["live", "archive-only", "tied-receipt", "later-receipt"],
)
def test_later_formal_board_does_not_promote_unscanned_classes(host, mode):
    host.tick("2026-12-01T16:00:00")
    b = group("B", version="v0")
    host.skill("board", board("2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [b]))
    host.tick("2026-12-01T21:00:00")
    rows = [group("A", version="v1"), b]
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", rows,
    ))["candidates"] == ["A"]
    pool = visual_pool_path(host)
    if mode.endswith("-receipt"):
        exported = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
        assert exported.returncode == 0, exported.stderr
        acquisition = json.loads(exported.stdout)["board_acquisition"]
        assert acquisition["coverage"] == "complete"
        assert acquisition["hourly_comparison_members"] == []
        if mode == "later-receipt":
            later_page = "2026-12-01T21:15:00+08:00"
            acquisition.update(
                observed_at="2026-12-01T21:29:00+08:00",
                page_timestamp=later_page, page_time_iso=later_page,
                board_version=later_page,
            )
        host.closeout("2026-12-02", acquisition)
    if mode != "live":
        (pool.parent.parent / ".hourly-visual.json").unlink()
    if mode == "later-receipt":
        stale = host.skill("board", board(
            "2026-12-01T21:31:00", "2026-12-01T20:30+08:00", rows,
        ))
        assert (stale["status"], stale["candidates"]) == ("older_version", [])
    for hour, page in ((22, "21:30"), (23, "22:30")):
        host.tick(f"2026-12-01T{hour}:00:00")
        current = host.skill("board", board(
            f"2026-12-01T{hour}:01:00", f"2026-12-01T{page}+08:00", rows,
        ))
        assert (current["status"], current["candidates"]) == ("current", ["A"])


@pytest.mark.parametrize("control_state", ["missing", "stale"])
def test_older_board_is_rejected_after_recovering_archive_clock(host, control_state):
    start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    checkpoint = state_path.read_bytes()
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00",
        [group("A", strength=95, version="v2")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))["complete"] is True
    saved = pool.read_bytes()
    if control_state == "stale":
        state_path.write_bytes(checkpoint)
    else:
        state_path.unlink()

    host.tick("2026-12-01T23:00:00")
    result = host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T20:30+08:00",
        [group("A", strength=81, version="v1")],
    ))
    assert result["status"] == "older_version"
    assert result["candidates"] == []
    assert "publishable_classes" not in result
    assert pool.read_bytes() == saved
    exported = export_visual_pool(host, pool, "2026-12-01T23:05:00+08:00")
    assert exported.returncode == 0, exported.stderr
    value = json.loads(exported.stdout)
    row, = value["board"]["rows"]
    assert (row["version"], row["strength"]) == ("v2", 95)
    assert [entry["instrument_id"] for entry in value["classes"]["A"]["members"]] == [
        "NEW",
    ]


@pytest.mark.parametrize("recover", [False, True], ids=["live", "recovered"])
def test_board_replay_prunes_unanimous_absence_from_disputed_rosters(host, recover):
    host.tick("2026-12-01T16:00:00")
    a = group("A", version="v1")
    host.skill("board", board("2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [a]))
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    checkpoint = state_path.read_bytes()
    host.tick("2026-12-01T20:00:00")
    for name in ("B", "C"):
        state_path.write_bytes(checkpoint)
        host.skill("board", board(
            "2026-12-01T20:01:00", "2026-12-01T19:30+08:00",
            [group(name, strength=50)],
        ))
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [a],
    ))["candidates"] == ["A"]
    if recover:
        state_path.unlink()
    host.tick("2026-12-01T22:00:00")
    result = host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [a],
    ))
    assert result["candidates"] == ["A"]


@pytest.mark.parametrize("recover", [False, True], ids=["live", "recovered"])
def test_board_replay_retains_marker_while_same_version_becomes_applicable(
    host, recover,
):
    host.tick("2026-12-01T16:00:00")
    a = group("A", version="v1")
    host.skill("board", board("2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [a]))
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30+08:00"
    flashing = host.skill("board", board(
        "2026-12-01T21:01:00", page, [a | {"indicator": "flashing_yellow"}],
    ))
    assert flashing["publishable_classes"] == flashing["candidates"] == []
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    if recover:
        state_path.unlink()
    host.tick("2026-12-01T22:00:00")
    result = host.skill("board", board("2026-12-01T22:01:00", page, [a]))
    assert result["status"] == "current"
    assert result["publishable_classes"] == ["A"]
    assert result["candidates"] == []
    assert json.loads(state_path.read_bytes())["class_versions"] == {
        "A": ["v1", "2026-12-01"],
    }


@pytest.mark.parametrize(
    "mode", ["at-cutoff", "after-cutoff", "invalid-time", "not-a-list"],
)
def test_closeout_verifies_comparison_cutoff(host, mode):
    pool, _ = archived_class_scan(host, "OLD", observed="21:39:00")
    exported = export_visual_pool(host, pool, "2026-12-01T21:40:00+08:00")
    assert exported.returncode == 0, exported.stderr
    acquisition = json.loads(exported.stdout)["board_acquisition"]
    proof, = acquisition["hourly_comparison_members"]
    assert proof["observed_at"] == "2026-12-01T21:39:00+08:00"
    cutoff = (
        proof["observed_at"] if mode == "at-cutoff" else "2026-12-01T21:15:00+08:00"
    )
    reason = None if mode == "at-cutoff" else "comparison_after_cutoff"
    if mode == "invalid-time":
        proof["observed_at"] = "bad-time"
    if mode == "not-a-list":
        acquisition["hourly_comparison_members"] = proof
        reason = "invalid_comparison_members"
    host.closeout("2026-12-02", acquisition, completed_at=cutoff, reason=reason)


def test_prior_members_ignores_comparison_after_saved_receipt_cutoff(host):
    pool, _ = archived_class_scan(host, "OLD", observed="21:39:00")
    exported = export_visual_pool(host, pool, "2026-12-01T21:40:00+08:00")
    assert exported.returncode == 0, exported.stderr
    acquisition = json.loads(exported.stdout)["board_acquisition"]
    host.closeout("2026-12-02", acquisition)
    pool.with_name("formal-board-history.json").unlink()
    path = pool.with_name("daily-completion.json")
    saved = json.loads(path.read_bytes())
    saved["completed_at"] = "2026-12-01T21:15:00+08:00"
    path.write_text(json.dumps(saved))

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [{"instrument_id": "NEW", "kind": "current"}]


@pytest.mark.parametrize("kind", ["public-mode", "hardlink"])
def test_visual_export_rejects_nonprivate_pool(host, kind):
    pool, _ = archived_class_scan(host)
    if kind == "public-mode":
        pool.chmod(0o644)
    else:
        os.link(pool, pool.with_name("hardlinked-pool.json"))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode != 0
    assert "visual input ownership, type or permissions" in result.stderr


@pytest.mark.parametrize("last", [None, "v1"], ids=["omitted-last", "explicit-last"])
def test_tied_board_preview_uses_reconciled_version_for_dedup(host, last):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("A", version="v1")],
    ))
    host.tick("2026-12-01T21:00:00")
    at, page = "2026-12-01T21:01:00", "2026-12-01T20:30+08:00"
    first = None if last else "v1"
    host.skill("board", board(at, page, [group("A", version=first)]))
    pool = visual_pool_path(host)
    (pool.parent.parent / ".hourly-visual.json").unlink()
    result = host.skill("board", board(at, page, [group("A", version=last)]))
    assert result["publishable_classes"] == ["A"]
    assert result["candidates"] == []
    recent, most_recent = json.loads(pool.read_bytes())["board_observations"][-2:]
    assert [entry["rows"][0].get("version") for entry in (recent, most_recent)] == [
        first, last,
    ]
    exported = export_visual_pool(host, pool, "2026-12-01T21:02:00+08:00")
    assert exported.returncode == 0, exported.stderr
    row, = json.loads(exported.stdout)["board_acquisition"]["rows"]
    assert row["version"] == "v1"


@pytest.mark.parametrize("conflict", [False, True], ids=["agrees", "conflicts"])
def test_board_preview_restores_same_instant_archived_completion(host, conflict):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
    ))
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    checkpoint = state_path.read_bytes()
    host.tick("2026-12-01T21:00:00")
    at, page = "2026-12-01T21:01:00", "2026-12-01T20:30+08:00"
    assert host.skill("board", board(at, page, [group("A", version="v1")]))[
        "candidates"
    ] == ["A"]
    assert host.skill("members", membership(
        "A", at, [member("X", strength=90)],
    ))["complete"] is True
    state_path.write_bytes(checkpoint)
    new_version = "v2" if conflict else "v1"
    result = host.skill("board", board(at, page, [group("A", version=new_version)]))
    assert result["candidates"] == []
    assert result["publishable_classes"] == ([] if conflict else ["A"])
    state = json.loads(state_path.read_bytes())
    assert state["completed"].get("A") == (None if conflict else ["class", "v1"])
    exported = export_visual_pool(host, pool, "2026-12-01T21:01:00+08:00")
    assert exported.returncode == 0, exported.stderr
    current = json.loads(exported.stdout)["classes"]["A"]
    assert current["complete"] is (not conflict)
    if conflict:
        assert current["status"] == "pending_rescan"
        assert current["members"] == []
        return

    checked = host.skill("members", membership("A", at, [member("X", strength=80)]))
    assert checked["status"] == "partial"
    assert checked["complete"] is False
    assert checked["members"] == checked["changes"] == []
    assert [row["instrument_id"] for row in checked["conflicting_members"]] == ["X"]
    assert len(json.loads(pool.read_bytes())["member_observations"]) == 2
    state = json.loads(state_path.read_bytes())
    assert "A" not in state["completed"]
    assert "A" not in state["class_versions"]
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v1")],
    ))["candidates"] == ["A"]


@pytest.mark.parametrize("mode", ["stateful", "previous-receipt-only", "both-receipts"])
def test_receipt_recovery_replays_previous_day_before_first_hourly_board(host, mode):
    host.tick("2026-12-01T08:00:00")
    b = group("B", strength=50, data_date="2026-11-30")
    host.closeout("2026-12-01", board(
        "2026-12-01T15:02:00", "2026-12-01T14:30+08:00", [b],
    ) | {"page_evidence": "fixture/previous-report"})
    host.tick("2026-12-01T16:00:00")
    rows = [group("A", version="v1"), b]
    baseline = board("2026-12-01T16:01:00", "2026-12-01T15:30+08:00", rows)
    assert host.skill("board", baseline)["candidates"] == ["A"]
    if mode == "both-receipts":
        host.closeout("2026-12-02", baseline | {"page_evidence": "fixture/formal"})
    if mode != "stateful":
        (visual_pool_path(host).parent.parent / ".hourly-visual.json").unlink()
    host.tick("2026-12-01T21:00:00")
    result = host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", rows,
    ))
    assert result["candidates"] == ["A"]


def test_same_instant_formal_closed_roster_reconciles_hourly_partial_board(host):
    host.tick("2026-12-01T16:00:00")
    a = group("A", version="v1")
    host.skill("board", board("2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [a]))
    host.tick("2026-12-01T20:00:00")
    b = group("B", strength=50)
    at, page = "2026-12-01T20:01:00", "2026-12-01T19:30+08:00"
    result = host.skill("board", board(at, page, [b], complete=False))
    assert result["status"] == "partial"
    host.closeout("2026-12-02", board(at, page, [b]) | {
        "page_evidence": "fixture/formal",
    }, completed_at="2026-12-01T20:02:00+08:00")
    host.tick("2026-12-01T21:00:00")
    result = host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [a],
    ))
    assert result["candidates"] == ["A"]
    export = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T20:05:00+08:00",
    )
    assert export.returncode == 0, export.stderr
    value = json.loads(export.stdout)["board"]
    assert value["complete"] is True
    assert [row["name"] for row in value["rows"]] == ["B"]


def test_formal_board_removal_withholds_hourly_scan_and_requires_rescan(host):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    checkpoint = state_path.read_bytes()
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("PRE_REMOVAL")],
    ))["complete"] is True
    state_path.write_bytes(checkpoint)
    host.closeout("2026-12-02", board(
        "2026-12-01T21:15:00", page, [group("B", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:15:30+08:00")

    result = host.skill("members", membership(
        "A", "2026-12-01T21:16:00", [member("AFTER_REMOVAL")],
    ))
    assert result["status"] == "partial"
    assert result["complete"] is False
    assert result["members"] == result["changes"] == result["stale_members"] == []
    for clock, active in (("21:10", True), ("21:30", False)):
        export = export_visual_pool(host, pool, f"2026-12-01T{clock}:00+08:00")
        assert export.returncode == 0, export.stderr
        value = json.loads(export.stdout)
        assert ("A" in value["classes"]) is active
        if active:
            members = value["classes"]["A"]["members"]
            assert [row["instrument_id"] for row in members] == ["PRE_REMOVAL"]
        else:
            assert value["historical_classes"]["A"]["status"] == "removed_from_board"
            assert value["historical_classes"]["A"]["members"] == []
    host.tick("2026-12-01T22:00:00")
    result = host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v1")],
    ))
    assert result["candidates"] == ["A"]
    assert "A" not in json.loads(state_path.read_bytes())["completed"]


@pytest.mark.parametrize("control_state", ["missing", "existing"])
def test_newer_formal_board_supplies_verified_page_clock(host, control_state):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    original = pool.read_bytes()
    host.closeout("2026-12-02", board(
        "2026-12-01T21:29:00", "2026-12-01T21:15+08:00",
        [group("A", version="v2", strength=95)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:30:00+08:00")
    if control_state == "missing":
        (pool.parent.parent / ".hourly-visual.json").unlink()
    host.tick("2026-12-01T22:00:00")
    result = host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v1")],
    ))
    assert result["status"] == "older_version"
    assert result["candidates"] == []
    assert "publishable_classes" not in result
    assert pool.read_bytes() == original


@pytest.mark.parametrize("mode", ["live", "missing", "stale", "different-pages"])
def test_disputed_closed_boards_advance_clock_only_with_page_agreement(host, mode):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    state_path = pool.parent.parent / ".hourly-visual.json"
    checkpoint = state_path.read_bytes()
    host.tick("2026-12-01T22:00:00")
    at, newer = "2026-12-01T22:01:00", "2026-12-01T21:30+08:00"
    first_page = "2026-12-01T21:00+08:00" if mode == "different-pages" else newer
    host.skill("board", board(at, first_page, [group("A", version="v2")]))
    state_path.write_bytes(checkpoint)
    disputed = host.skill("board", board(at, newer, [group("A", version="v3")]))
    assert disputed["publishable_classes"] == []
    assert disputed["candidates"] == []

    if mode == "missing":
        state_path.unlink()
    elif mode in ("stale", "different-pages"):
        state_path.write_bytes(checkpoint)
    archived = pool.read_bytes()
    host.tick("2026-12-01T23:00:00")
    result = host.skill("board", board(
        "2026-12-01T23:01:00", page, [group("A", version="v1")],
    ))
    if mode == "different-pages":
        assert result["status"] == "current"
        assert result["candidates"] == ["A"]
    else:
        assert (result["status"], result["candidates"]) == ("older_version", [])
        assert "publishable_classes" not in result
        assert pool.read_bytes() == archived


@pytest.mark.parametrize(
    ("kind", "completed_at"), [
        ("explicit-null", None), ("naive", "2026-12-01T21:15:00"), ("omitted", None),
    ],
)
def test_closeout_requires_valid_completed_at_with_comparison(host, kind, completed_at):
    pool, _ = archived_class_scan(host, "OLD")
    exported = export_visual_pool(host, pool, "2026-12-01T21:10:00+08:00")
    assert exported.returncode == 0, exported.stderr
    acquisition = json.loads(exported.stdout)["board_acquisition"]
    assert len(acquisition["hourly_comparison_members"]) == 1
    host.closeout(
        "2026-12-02", acquisition, completed_at=completed_at,
        omit_completed_at=kind == "omitted", reason="invalid_comparison_cutoff",
    )


@pytest.mark.parametrize(
    "explicit_null", [False, True], ids=["omitted", "explicit-null"],
)
def test_closeout_keeps_legacy_omitted_cutoff_without_comparison(host, explicit_null):
    start_hourly_candidate(host, "v1")
    evidence = board(
        "2026-12-01T21:15:00", "2026-12-01T20:30+08:00", [group("A", version="v1")],
    ) | {"page_evidence": "fixture/formal"}
    host.closeout(
        "2026-12-02", evidence, completed_at=None, omit_completed_at=not explicit_null,
        reason="observation_outside_launch" if explicit_null else None,
    )


@pytest.mark.parametrize("mode", [
    "workflow-failed", "collection-only", "acquisition-only", "visual-only",
    "null-cutoff", "naive-cutoff", "legacy-missing",
])
def test_formal_receipt_consumers_require_success_and_valid_present_cutoff(host, mode):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    cutoff = "2026-12-01T21:17:00+08:00"
    host.closeout("2026-12-02", board(
        "2026-12-01T21:15:00", page, [group("A", version="v1", strength=95)],
    ) | {
        "page_evidence": "fixture/formal",
        "board_api_calls": int(mode == "workflow-failed"),
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T21:16:00", [member("OLD")], class_version="v1",
        )],
    }, completed_at=cutoff, reason=(
        "invalid_complete_visual_call_count" if mode == "workflow-failed" else None
    ))
    if mode != "workflow-failed":
        pool.with_name("formal-board-history.json").unlink()
    path = pool.with_name("daily-completion.json")
    receipt = json.loads(path.read_bytes())
    if mode == "collection-only":
        receipt["collection"] = "workflow_failed"
    elif mode in ("acquisition-only", "visual-only"):
        field = "status" if mode == "acquisition-only" else "visual_status"
        receipt["acquisition"][field] = "workflow_failed"
    elif mode == "null-cutoff":
        receipt["completed_at"] = None
    elif mode == "naive-cutoff":
        receipt["completed_at"] = "2026-12-01T21:17:00"
    elif mode == "legacy-missing":
        receipt.pop("completed_at")
    path.write_text(json.dumps(receipt))

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    current = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))
    assert current["complete"] is True
    trusted = mode == "legacy-missing"
    assert current["changes"] == (
        [{"instrument_id": "NEW", "kind": "added"},
         {"instrument_id": "OLD", "kind": "removed"}]
        if trusted else [{"instrument_id": "NEW", "kind": "current"}]
    )
    result = export_visual_pool(host, pool, "2026-12-01T21:20:00+08:00")
    assert result.returncode == 0, result.stderr
    row, = json.loads(result.stdout)["board"]["rows"]
    assert row["strength"] == (95 if trusted else 80)


@pytest.mark.parametrize("later_closeout", ["complete", "failed"])
def test_formal_history_preserves_removal_across_later_closeouts(host, later_closeout):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("OLD")],
    ))["complete"] is True
    b = group("B", strength=50)
    host.closeout("2026-12-02", board("2026-12-01T21:15:00", page, [b]) | {
        "page_evidence": "fixture/formal",
    }, completed_at="2026-12-01T21:16:00+08:00")
    cutoff = "2026-12-01T21:30:00+08:00"
    earlier = export_visual_pool(host, pool, cutoff)
    assert earlier.returncode == 0, earlier.stderr
    assert "A" in json.loads(earlier.stdout)["historical_classes"]
    failed = later_closeout == "failed"
    host.closeout("2026-12-02", board(
        "2026-12-01T22:15:00", "2026-12-01T21:30+08:00",
        [group("A", version="v1"), b],
    ) | {"page_evidence": "fixture/formal", "board_api_calls": int(failed)},
        completed_at="2026-12-01T22:16:00+08:00",
        reason="invalid_complete_visual_call_count" if failed else None)
    repeated = export_visual_pool(host, pool, cutoff)
    assert repeated.returncode == 0, repeated.stderr
    assert json.loads(repeated.stdout) == json.loads(earlier.stdout)
    latest = export_visual_pool(host, pool, "2026-12-01T22:30:00+08:00")
    assert latest.returncode == 0, latest.stderr
    value = json.loads(latest.stdout)
    current = value["historical_classes" if failed else "classes"]["A"]
    assert current["status"] == ("removed_from_board" if failed else "pending_rescan")
    assert [row["instrument_id"] for row in current["prior_version_members"]] == ["OLD"]
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A", version="v1"), b],
    ))["candidates"] == ["A"]


@pytest.mark.parametrize("conflict", [False, True], ids=["verified", "conflicted"])
def test_export_keeps_formal_only_comparison_through_recloseout(host, conflict):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    observations = [member("X", strength=80)]
    if conflict:
        observations.append(member("X", strength=81))
    host.closeout("2026-12-02", board(
        "2026-12-01T21:01:00", page, [group("A", version="v1")],
    ) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T21:02:00", observations, class_version="v1",
        )],
    }, completed_at="2026-12-01T21:10:00+08:00")
    result = export_visual_pool(host, pool, "2026-12-01T21:20:00+08:00")
    assert result.returncode == 0, result.stderr
    acquisition = json.loads(result.stdout)["board_acquisition"]
    evidence, = acquisition["hourly_comparison_members"]
    assert evidence["observed_at"] == "2026-12-01T21:02:00+08:00"
    assert evidence["members"] == observations
    if conflict:
        assert evidence["complete"] is False
    host.closeout("2026-12-02", acquisition, completed_at="2026-12-01T21:21:00+08:00")
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X", strength=90), member("Y")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == (
        [{"instrument_id": "X", "kind": "current"},
         {"instrument_id": "Y", "kind": "current"}]
        if conflict else
        [{"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
         {"instrument_id": "Y", "kind": "added"}]
    )


@pytest.mark.parametrize(
    "same_hour", [True, False], ids=["same-hour", "different-hour"],
)
def test_formal_parent_allows_members_only_in_verified_hour(host, same_hour):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
    ))
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30+08:00"
    formal_at = "2026-12-01T21:01:00" if same_hour else "2026-12-01T20:59:00"
    host.closeout("2026-12-02", board(formal_at, page, [group("A", version="v1")]) | {
        "page_evidence": "fixture/formal",
    }, completed_at="2026-12-01T21:01:30+08:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A")],
    ))["candidates"] == ["A"]
    pool = visual_pool_path(host)
    path = pool.parent.parent / ".hourly-visual.json"
    saved = json.loads(path.read_bytes())
    candidate = saved["active"]["candidates"]["A"]
    payload = membership("A", "2026-12-01T21:02:00", [member("X")], class_version="v1")
    if not same_hour:
        assert candidate["version"][0] == "page"
        candidate["version"] = ["class", "v1"]
        path.write_text(json.dumps(saved))
        host.skill("members", payload, expected_error="lacks verified parent board")
        return
    assert candidate["version"] == ["class", "v1"]
    assert host.skill("members", payload)["complete"] is True
    result = export_visual_pool(host, pool, "2026-12-01T21:15:00+08:00")
    assert result.returncode == 0, result.stderr
    observed = json.loads(result.stdout)["classes"]["A"]
    assert observed["complete"] is True
    assert [row["instrument_id"] for row in observed["members"]] == ["X"]
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v1")],
    ))["candidates"] == []


def test_formal_roundtrip_does_not_upgrade_missing_indicator(host):
    host.tick("2026-12-01T21:00:00")
    row = group("A", version="v1")
    del row["indicator"]
    host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [row],
    ))
    pool = visual_pool_path(host)
    cutoff = "2026-12-01T21:10:00+08:00"
    first = export_visual_pool(host, pool, cutoff)
    assert first.returncode == 0, first.stderr
    host.closeout("2026-12-02", json.loads(first.stdout)["board_acquisition"],
                  completed_at=cutoff)
    result = export_visual_pool(host, pool, cutoff)
    assert result.returncode == 0, result.stderr
    current = json.loads(result.stdout)["board"]
    assert current["complete"] is True
    archived, = current["rows"]
    assert archived["name"] == "A"
    assert "indicator" not in archived
    assert archived["applicable"] is False


def test_sourceless_formal_parent_supersedes_hourly_scope_without_authorizing_scan(
    host,
):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    target = group("A", version="v2", strength=95)
    del target["source"]
    host.closeout("2026-12-02", board(
        "2026-12-01T21:15:00", page, [target],
    ) | {"head_evidence": "fixture/verified-head"},
        completed_at="2026-12-01T21:16:00+08:00")
    withheld = host.skill("members", membership(
        "A", "2026-12-01T21:17:00", [member("OLD")],
    ))
    assert withheld["status"] == "partial"
    assert withheld["members"] == []
    result = export_visual_pool(host, pool, "2026-12-01T21:20:00+08:00")
    assert result.returncode == 0, result.stderr
    projected = json.loads(result.stdout)
    row, = projected["board"]["rows"]
    assert (row["version"], row["strength"], row["applicable"]) == ("v2", 95, False)
    assert projected["classes"]["A"]["complete"] is False
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v2", strength=95)],
    ))["candidates"] == ["A"]


@pytest.mark.parametrize("style", ["iso", "short", "cross-year"])
def test_formal_display_page_time_preserves_removal_and_page_clock(host, style):
    cross_year = style == "cross-year"
    data_date = "2026-12-31" if cross_year else "2026-12-01"
    report_day = "2027-01-01" if cross_year else "2026-12-02"
    launch_time = f"{data_date}T16:00:00+08:00"
    if cross_year:
        host.tick("2026-12-31T16:00:00")
        host.skill("board", board(
            "2026-12-31T16:01:00", "2026-12-31T15:30+08:00", [group("B")],
        ))
        host.tick("2026-12-31T23:00:00")
        old_page = "2026-12-31T22:30+08:00"
        assert host.skill("board", board(
            "2026-12-31T23:01:00", old_page,
            [group("A", version="v1", data_date=data_date)],
        ))["candidates"] == ["A"]
        assert host.skill("members", membership(
            "A", "2026-12-31T23:02:00", [member("OLD", data_date=data_date)],
        ))["complete"] is True
        formal_at, completed = "2027-01-01T00:15:00", "2027-01-01T00:16:00+08:00"
        displayed = "12/31 23:55"
    else:
        old_page = start_hourly_candidate(host, "v1")
        formal_at, completed = "2026-12-01T21:15:00", "2026-12-01T21:16:00+08:00"
        displayed = "12/01 21:10" if style == "short" else "2026-12-01T21:10+08:00"
    pool = host.root / "reports/_evidence" / report_day / "visual-evidence-pool.json"
    host.closeout(report_day, board(
        formal_at, displayed, [group("B", strength=50, data_date=data_date)],
    ) | {"page_evidence": "fixture/formal"}, completed_at=completed)
    if not cross_year:
        result = host.skill("members", membership(
            "A", "2026-12-01T21:17:00", [member("WITHHELD")],
        ))
        assert result["status"] == "partial"
        assert result["members"] == []
    cutoff = completed if cross_year else "2026-12-01T21:20:00+08:00"
    exported = export_visual_pool(
        host, pool, cutoff, day=report_day, launched_at=launch_time,
        launch=json.loads(pool.read_bytes())["launch"],
    )
    assert exported.returncode == 0, exported.stderr
    value = json.loads(exported.stdout)
    assert "A" not in value["classes"]
    assert value["historical_classes"]["A"]["status"] == "removed_from_board"
    assert value["board_acquisition"]["page_timestamp"] == displayed
    at = "2027-01-01T01" if cross_year else "2026-12-01T22"
    host.tick(at + ":00:00")
    stale = host.skill("board", board(
        at + ":01:00", old_page, [group("A", version="v1", data_date=data_date)],
    ))
    assert stale["status"] == "older_version"


@pytest.mark.parametrize("mode", [
    "early-first", "late-first", "recovered",
    "unseeded-live", "unseeded-recovered",
])
def test_live_page_clock_reconciles_tied_cross_page_boards(host, mode):
    host.tick("2026-12-01T16:00:00")
    baseline = None
    if not mode.startswith("unseeded"):
        host.skill("board", board(
            "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
        ))
        host.tick("2026-12-01T21:00:00")
        baseline = "2026-12-01T20:00:00+08:00"
        host.skill("board", board(
            "2026-12-01T21:01:00", baseline, [group("B", strength=50)],
        ))
    pool = visual_pool_path(host)
    path = pool.parent.parent / ".hourly-visual.json"
    host.tick("2026-12-01T22:00:00")
    pages = ["2026-12-01T21:00+08:00", "2026-12-01T21:30+08:00"]
    if mode == "late-first":
        pages.reverse()
    results = []
    for page, version in zip(pages, ("v2", "v3"), strict=True):
        result = host.skill("board", board(
            "2026-12-01T22:01:00", page, [group("A", version=version)],
        ))
        results.append(result["status"])
    assert results == ["current" if baseline else "baseline", "partial"]
    assert result["publishable_classes"] == result["candidates"] == []
    archived = json.loads(pool.read_bytes())["board_observations"]
    assert len([entry for entry in archived if entry["observed_at"].endswith(
        "22:01:00+08:00",
    )]) == 2
    assert json.loads(path.read_bytes()).get("page_timestamp") == baseline
    if mode.endswith("recovered"):
        path.unlink()
    host.tick("2026-12-01T23:00:00")
    latest = host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T21:15+08:00", [group("A", version="v4")],
    ))
    assert (latest["status"], latest["candidates"]) == ("current", ["A"])


def formal_api_board(page, row, *, fallback_name="B", fallback_at="21:18:00"):
    gap = {"name": fallback_name, "row_date": "2026-12-01", "field": "strength"}
    return board("2026-12-01T21:15:00", page, [row]) | {
        "header_count": 2, "board_api_calls": 1, "board_version": "fixture/edition",
        "coverage": "partial", "page_evidence": "fixture/formal",
        "gaps": [gap],
        "fallback": {
            "state": "verified", "group": "金融资产", "version": "fixture/edition",
            "observed_at": f"2026-12-01T{fallback_at}+08:00",
            "source": "fixture/api-evidence", "authorization": "fixture/free-approval",
            "rows": [gap | {"strength": 85}],
        },
    }


def test_export_preserves_formal_api_fallback_only_at_eligible_cutoff(host):
    page = start_hourly_candidate(host, "v1")
    acquisition = formal_api_board(page, group("A", version="v1"))
    fallback = acquisition["fallback"]
    host.closeout("2026-12-02", acquisition, completed_at="2026-12-01T21:20:00+08:00")
    pool = visual_pool_path(host)
    for clock, complete in (("21:16", False), ("21:21", True)):
        result = export_visual_pool(host, pool, f"2026-12-01T{clock}:00+08:00")
        assert result.returncode == 0, result.stderr
        value = json.loads(result.stdout)
        assert value["board_api_calls"] == 0
        proof = value["board_acquisition"]
        assert proof["board_api_calls"] == int(complete)
        assert proof["coverage"] == ("complete" if complete else "partial")
        if complete:
            assert proof["gaps"] == acquisition["gaps"]
            assert proof["fallback"] == fallback
            host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:22:00+08:00")
            receipt = json.loads(pool.with_name("daily-completion.json").read_bytes())
            assert receipt["collection"] == "complete"
            assert receipt["acquisition"]["method"] == "visual_api"
            assert receipt["acquisition"]["board_api_calls"] == 1
            assert [row["name"] for row in receipt["acquisition"]["rows"]] == ["A", "B"]
        else:
            assert "fallback" not in proof


@pytest.mark.parametrize("defect", ["missing-fallback", "forged-rows", "forged-calls"])
def test_export_reverifies_current_formal_api_receipt(host, defect):
    page = start_hourly_candidate(host, "v1")
    row = group("X", version="v1")
    proof = (
        board("2026-12-01T21:15:00", page, [row]) | {"page_evidence": "fixture/formal"}
        if defect != "forged-rows" else formal_api_board(page, row)
    )
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    pool = visual_pool_path(host)
    pool.with_name("formal-board-history.json").unlink()
    path = pool.with_name("daily-completion.json")
    receipt = json.loads(path.read_bytes())
    if defect == "forged-rows":
        receipt["acquisition"]["rows"].append({"name": "FORGED"})
    else:
        receipt["acquisition"]["board_api_calls"] = 1
        if defect == "missing-fallback":
            receipt["acquisition"]["method"] = "visual_api"
    path.write_text(json.dumps(receipt))

    exported = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert exported.returncode == 0, exported.stderr
    acquisition = json.loads(exported.stdout)["board_acquisition"]
    assert acquisition["board_api_calls"] == 0
    assert [row["name"] for row in acquisition["rows"]] == ["A"]


def test_export_reverifies_legacy_formal_api_receipt_with_comparisons(host):
    page = start_hourly_candidate(host, "v1")
    proof = formal_api_board(page, group("A", version="v1")) | {
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T21:15:00", [member("X")], class_version="v1",
        )],
    }
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    pool = visual_pool_path(host)
    path = pool.with_name("daily-completion.json")
    receipt = json.loads(path.read_bytes())
    receipt.pop("completed_at")
    path.write_text(json.dumps(receipt))

    exported = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert exported.returncode == 0, exported.stderr
    acquisition = json.loads(exported.stdout)["board_acquisition"]
    assert acquisition["board_api_calls"] == 1
    assert acquisition["fallback"] == proof["fallback"]
    comparison, = acquisition["hourly_comparison_members"]
    assert comparison["members"] == proof["hourly_comparison_members"][0]["members"]


@pytest.mark.parametrize("clock", ["21:18:00", "21:26:00"])
def test_live_board_respects_formal_fallback_cutoff(host, clock):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
    ))
    host.tick("2026-12-01T20:00:00")
    page = "2026-12-01T19:30+08:00"
    row = group("A", version="v1")
    initial = host.skill("board", board("2026-12-01T20:01:00", page, [row]))
    assert initial["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T20:02:00", [member("X")],
    ))["complete"] is True
    proof = formal_api_board(
        page, group("B", strength=50), fallback_name="C", fallback_at="21:25:00",
    )
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")

    host.tick("2026-12-01T21:00:00")
    result = host.skill("board", board(f"2026-12-01T{clock}", page, [row]))
    assert result["status"] == "current"
    assert result["candidates"] == ([] if clock == "21:18:00" else ["A"])


@pytest.mark.parametrize("across_receipts", [False, True], ids=["one", "two"])
def test_export_downgrades_tied_formal_comparison_proofs(host, across_receipts):
    page = start_hourly_candidate(host, "v1")
    proofs = [
        membership(
            "A", "2026-12-01T21:03:00", [member("X", strength=strength)],
            class_version="v1",
        )
        for strength in (80, 90)
    ]
    receipts = [proofs[:1], proofs[1:]] if across_receipts else [proofs]
    for at, batch in zip(("21:01:00", "21:02:00"), receipts):
        host.closeout("2026-12-02", board(
            f"2026-12-01T{at}", page, [group("A", version="v1")],
        ) | {
            "page_evidence": "fixture/formal",
            "hourly_comparison_members": batch,
        }, completed_at="2026-12-01T21:10:00+08:00")
    result = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T21:15:00+08:00",
    )
    assert result.returncode == 0, result.stderr
    acquisition = json.loads(result.stdout)["board_acquisition"]
    comparisons = acquisition["hourly_comparison_members"]
    assert {item["members"][0]["strength"] for item in comparisons} == {80, 90}
    assert all(
        item["complete"] is False and item["roster_closed"] is True
        for item in comparisons
    )


@pytest.mark.parametrize("seeded", [False, True], ids=["unseeded", "seeded"])
@pytest.mark.parametrize("version", [None, "v1"], ids=["unversioned", "versioned"])
def test_live_tied_board_state_is_independent_of_page_order(host, seeded, version):
    host.tick("2026-12-01T16:00:00")
    if seeded:
        host.skill("board", board(
            "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
        ))
    host.tick("2026-12-01T22:00:00")
    pool = visual_pool_path(host)
    path = pool.parent.parent / ".hourly-visual.json"
    saved = {p: p.read_bytes() for p in (pool, path) if p.exists()}
    pages = ("2026-12-01T21:00+08:00", "2026-12-01T21:30+08:00")
    outcomes = []
    for order in (pages, pages[::-1]):
        for file in (pool, path):
            if file in saved:
                file.write_bytes(saved[file])
            else:
                file.unlink(missing_ok=True)
        for page in order:
            result = host.skill("board", board(
                "2026-12-01T22:01:00", page, [group("A", version=version)],
            ))
        state = json.loads(path.read_bytes())
        outcomes.append((result["status"], result["candidates"], state))
    assert [outcome[:2] for outcome in outcomes] == [("partial", [])] * 2
    assert outcomes[0][2] == outcomes[1][2]
    assert "active" not in outcomes[0][2]


@pytest.mark.parametrize("member_at, complete", [
    ("21:01:00", True), ("21:02:00", True), ("21:02:00", False), ("21:01:00", False),
], ids=["tied-complete", "later-complete", "later-partial", "tied-partial"])
def test_hourly_board_rejects_retroactive_same_slot_after_member_scan(
    host, member_at, complete,
):
    page = start_hourly_candidate(host, "v1")
    result = host.skill("members", membership(
        "A", f"2026-12-01T{member_at}", [member("X")], complete=complete,
    ))
    assert result["status"] == ("complete" if complete else "partial")
    pool = visual_pool_path(host)
    path = pool.parent.parent / ".hourly-visual.json"
    saved = path.read_bytes(), pool.read_bytes()

    replay = host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A", version="v2")],
    ))
    assert replay["status"] == "board_already_observed"
    assert replay["candidates"] == []
    assert (path.read_bytes(), pool.read_bytes()) == saved


@pytest.mark.parametrize("name", [
    "board-acquisition.json", "daily-completion.json", "formal-board-history.json",
])
@pytest.mark.parametrize("defect", ["mode", "hardlink"])
def test_formal_receipt_files_require_private_handles(host, name, defect):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    host.closeout("2026-12-02", board(
        "2026-12-01T21:15:00", page, [group("B", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:16:00+08:00")
    path = pool.with_name(name)
    if name != "formal-board-history.json":
        pool.with_name("formal-board-history.json").unlink()
    if name == "formal-board-history.json" and not path.exists():
        receipt = json.loads(pool.with_name("daily-completion.json").read_bytes())
        proof = json.loads(pool.with_name("board-acquisition.json").read_bytes())
        path.write_text(json.dumps({
            "schema_version": 1, "launch": receipt["launch"],
            "report_date": "2026-12-02",
            "receipts": [receipt | {
                "proof": proof, "proof_sha256": receipt["acquisition"]["proof_sha256"],
            }],
        }))
        path.chmod(0o600)
    if defect == "mode":
        path.chmod(0o644)
    else:
        os.link(path, path.with_name("receipt-alias.json"))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    if name == "formal-board-history.json":
        assert result.returncode != 0
        assert "ownership, type or permissions" in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        current = json.loads(result.stdout)["board"]["rows"]
        assert [row["name"] for row in current] == ["A"]


@pytest.mark.parametrize("reserved", [
    "board-acquisition.json", "daily-completion.json", "daily-completion.json.lock",
    "formal-board-history.json", "formal-board-history.json.lock",
])
@pytest.mark.parametrize("alias", [False, True], ids=["direct", "hardlink"])
def test_visual_export_cannot_replace_formal_receipt_or_lock(host, reserved, alias):
    pool, _ = archived_class_scan(host)
    target = pool.with_name(reserved)
    target.write_bytes(b"original")
    target.chmod(0o600)
    output = target
    if alias:
        output = target.with_name("reserved-alias.json")
        os.link(target, output)
    result = export_visual_pool(
        host, pool, "2026-12-01T21:30:00+08:00", extra=("--output", str(output)),
    )
    assert result.returncode != 0
    assert "must differ" in result.stderr
    assert target.read_bytes() == output.read_bytes() == b"original"


@pytest.mark.parametrize("retry", ["same-digest", "private-history", "legacy-pair"])
def test_formal_parent_survives_failed_closeout_retry(host, retry):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
    ))
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30+08:00"
    proof = board("2026-12-01T21:01:00", page, [group("A", version="v1")]) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T21:05:00", [member("X")], class_version="v1",
        )],
    }
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:06:00+08:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A")],
    ))["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:05:00", [member("X")], class_version="v1",
    ))["complete"]
    pool = visual_pool_path(host)
    history = pool.with_name("formal-board-history.json")
    if retry == "private-history":
        pool.with_name("daily-completion.json").chmod(0o644)
    else:
        if retry == "legacy-pair":
            history.unlink()
        host.closeout(
            "2026-12-02", proof, completed_at="2026-12-01T21:03:00+08:00",
            reason="comparison_after_cutoff",
        )
    for cutoff in ("16:30", "21:10"):
        exported = export_visual_pool(host, pool, f"2026-12-01T{cutoff}:00+08:00")
        assert exported.returncode == 0, exported.stderr
        if cutoff == "21:10":
            assert json.loads(exported.stdout)["classes"]["A"]["complete"]


@pytest.mark.parametrize("formal_first", [False, True])
def test_formal_member_conflicts_reach_live_and_exported_classes(host, formal_first):
    page = start_hourly_candidate(host, "v1")
    at = "2026-12-01T21:03:00"
    proof = board("2026-12-01T21:01:00", page, [group("A", version="v1")]) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [
            membership("A", at, [member("X", strength=90)], class_version="v1"),
        ],
    }
    if formal_first:
        host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:06:00+08:00")
    payload = membership("A", at, [member("X", strength=80)])
    result = host.skill("members", payload)
    if not formal_first:
        assert result["complete"] is True
        host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:06:00+08:00")
        result = host.skill("members", payload)
    exported = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T21:10:00+08:00",
    )
    assert exported.returncode == 0, exported.stderr
    value = json.loads(exported.stdout)
    current = value["classes"]["A"]
    assert current["complete"] is False and current["status"] == "partial"
    assert current["members"] == []
    assert [item["instrument_id"] for item in current["conflicting_members"]] == ["X"]
    assert result["status"] == "partial" and result["members"] == []
    comparisons = value["board_acquisition"]["hourly_comparison_members"]
    assert len(comparisons) == 2 and all(not item["complete"] for item in comparisons)
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A", version="v1")],
    ))["candidates"] == ["A"]


@pytest.mark.parametrize("recover", [False, True], ids=["live", "recovered"])
def test_late_formal_page_tie_rolls_back_saved_live_clock(host, recover):
    start_hourly_candidate(host, "v1")
    host.tick("2026-12-01T22:00:00")
    row = group("A", version="v2")
    tied = "2026-12-01T22:01:00"
    assert host.skill("board", board(
        tied, "2026-12-01T21:30+08:00", [row],
    ))["status"] == "current"
    if recover:
        path = visual_pool_path(host).parent.parent / ".hourly-visual.json"
        path.unlink()
        assert host.skill("board", board(
            "2026-12-01T22:30:00", "2026-12-01T20:59+08:00", [row],
        ))["status"] == "older_version"
        recovered = json.loads(path.read_bytes())
        assert recovered["page_timestamp"] == "2026-12-01T21:30:00+08:00"
    host.closeout("2026-12-02", board(
        tied, "2026-12-01T21:00+08:00", [row],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T22:10:00+08:00")
    host.tick("2026-12-01T23:00:00")
    result = host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T21:15+08:00", [row],
    ))
    assert (result["status"], result["candidates"]) == ("current", ["A"])


@pytest.mark.parametrize("clock", ["21:18:00", "21:26:00"])
def test_formal_fallback_closes_member_roster_at_its_own_time(host, clock):
    page = start_hourly_candidate(host, "v1")
    proof = formal_api_board(
        page, group("B", strength=50), fallback_name="C", fallback_at="21:25:00",
    )
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    before_fallback = clock == "21:18:00"
    scan = host.skill("members", membership(
        "A", f"2026-12-01T{clock}", [member("X")],
    ))
    assert scan["complete"] is before_fallback
    assert [item["instrument_id"] for item in scan["members"]] == (
        ["X"] if before_fallback else []
    )
    pool = visual_pool_path(host)
    exported = export_visual_pool(host, pool, f"2026-12-01T{clock}+08:00")
    assert exported.returncode == 0, exported.stderr
    result = json.loads(exported.stdout)
    if before_fallback:
        assert result["classes"]["A"]["complete"] is True
        exported = export_visual_pool(host, pool, "2026-12-01T21:26:00+08:00")
        assert exported.returncode == 0, exported.stderr
        result = json.loads(exported.stdout)
    assert result["historical_classes"]["A"]["removed_by_board_at"] == (
        "2026-12-01T21:25:00+08:00"
    )
    assert result["board_acquisition"]["observed_at"] == "2026-12-01T21:15:00+08:00"


def test_prior_members_replays_partial_scan_across_formal_closeouts(host):
    page = start_hourly_candidate(host, "v1")
    for clock, comparison in [
        ("21:03:00", membership(
            "A", "2026-12-01T21:04:00", [member("X", strength=80)],
        )),
        ("21:13:00", membership(
            "A", "2026-12-01T21:14:00", [member("Y")], complete=False,
        )),
    ]:
        host.closeout("2026-12-02", board(
            f"2026-12-01T{clock}", page, [group("A", version="v1")],
        ) | {
            "page_evidence": "fixture/formal",
            "hourly_comparison_members": [comparison | {"class_version": "v1"}],
        }, completed_at="2026-12-01T21:15:00+08:00")
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X", strength=90), member("Y")],
    ))
    assert scan["changes"] == [
        {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "Y", "kind": "current"},
    ]


def test_tied_formal_api_fallback_conflict_withholds_combined_acquisition(host):
    page = start_hourly_candidate(host, "v1")
    for strength in (80, 95):
        proof = formal_api_board(page, group("A", version="v1"), fallback_at="21:25:00")
        proof["fallback"]["rows"][0]["strength"] = strength
        host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    exported = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T21:30:00+08:00",
    )
    assert exported.returncode == 0, exported.stderr
    result = json.loads(exported.stdout)
    assert result["board"]["complete"] is False
    assert result["board_acquisition"]["coverage"] == "partial"
    assert result["board_acquisition"]["board_api_calls"] == 1
    assert [row["name"] for row in result["board_acquisition"]["rows"]] == ["A"]
    assert "fallback" not in result["board_acquisition"]


def test_tied_sourceless_formal_row_preserves_sourced_hourly_row(host):
    page = start_hourly_candidate(host, "v1")
    row = group("A", version="v1")
    del row["source"]
    host.closeout("2026-12-02", board("2026-12-01T21:01:00", page, [row]) | {
        "head_evidence": "fixture/formal",
    }, completed_at="2026-12-01T21:03:00+08:00")
    exported = export_visual_pool(
        host, visual_pool_path(host), "2026-12-01T21:10:00+08:00",
    )
    assert exported.returncode == 0, exported.stderr
    current = json.loads(exported.stdout)["board"]
    assert current["complete"] is True
    row, = current["rows"]
    assert row["name"] == "A" and row["source"] == "fixture/A"
    assert row["applicable"] is True and "_applicable_without_source" not in row


@pytest.mark.parametrize("damaged", [False, True], ids=["exact-bytes", "modified"])
def test_formal_history_binds_original_proof_bytes(host, damaged):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    host.closeout("2026-12-02", board(
        "2026-12-01T21:15:00", page, [group("B", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:16:00+08:00")
    original = pool.with_name("board-acquisition.json").read_bytes()
    host.closeout("2026-12-02", board(
        "2026-12-01T21:25:00", page, [group("C", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:26:00+08:00")
    path = pool.with_name("formal-board-history.json")
    history = json.loads(path.read_bytes())
    archived = history["receipts"][0]
    if not damaged:
        assert archived.get("proof_raw", "").encode("utf-8") == original
        return
    modified = json.loads(original)
    modified["rows"][0]["strength"] = 95
    archived.update(proof=modified, proof_raw=json.dumps(modified))
    path.write_text(json.dumps(history))
    exported = export_visual_pool(host, pool, "2026-12-01T21:20:00+08:00")
    assert exported.returncode != 0
    assert "formal board history digest mismatch" in exported.stderr


def load_collection_for_closeout_test():
    script = SERVICE / ".agents/skills/trend-v3-daily-report/collection.py"
    spec = importlib.util.spec_from_file_location("visual_collection", script)
    collection = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(collection)
    return collection


def closeout_fixture_args(host, page):
    pool = visual_pool_path(host)
    identity = json.loads(pool.read_bytes())
    args = SimpleNamespace(
        day=identity["report_date"], launch=identity["launch"],
        launched_at=identity["launched_at"],
        state=pool.with_name("daily-completion.json"),
        input=pool.with_name("closeout-context.json"),
        proof=pool.with_name("board-acquisition.json"),
    )
    proof = board("2026-12-01T21:17:00", page, [group("B", strength=50)]) | {
        "mode": "fresh", "attempted": True, "report_date": args.day,
        "launch": args.launch, "board_api_calls": 0, "page_evidence": "fixture/formal",
    }
    args.proof.write_text(json.dumps(proof))
    args.proof.chmod(0o600)
    args.input.write_text(json.dumps({
        "mode": "fresh", "completed_at": "2026-12-01T21:21:00+08:00",
    }))
    return args


@pytest.mark.parametrize("failed", [
    "formal-board-history.json", "daily-completion.json",
])
def test_closeout_persists_formal_history_before_completion(host, monkeypatch, failed):
    collection = load_collection_for_closeout_test()
    args = closeout_fixture_args(host, start_hourly_candidate(host, "v1"))
    assert collection.closeout(args)["collection"] == "complete"
    history = args.state.with_name("formal-board-history.json")
    old_receipt, old_history = args.state.read_bytes(), history.read_bytes()
    proof = json.loads(args.proof.read_bytes())
    proof["observed_at"] = "2026-12-01T21:18:00+08:00"
    args.proof.write_text(json.dumps(proof))
    save = collection.save_in_dir
    writes = []

    def fail_one_write(fd, name, value):
        writes.append(name)
        if name == failed and writes.count(name) == 1:
            raise OSError("injected write failure")
        return save(fd, name, value)

    monkeypatch.setattr(collection, "save_in_dir", fail_one_write)
    with pytest.raises(OSError, match="injected write failure"):
        collection.closeout(args)
    assert writes[0] == "formal-board-history.json"
    assert (args.state.read_bytes(), history.read_bytes()) == (old_receipt, old_history)


@pytest.mark.parametrize(
    "tampered", [False, True], ids=["preserved", "proof-only-positive"],
)
def test_partial_visual_formal_receipt_accounts_for_positive_calls(host, tampered):
    host.tick("2026-12-01T21:00:00")
    page = "2026-12-01T20:30+08:00"
    host.skill("board", board(
        "2026-12-01T21:01:00", page, [group("A")], complete=False,
    ))
    pool = visual_pool_path(host)
    host.closeout("2026-12-02", board(
        "2026-12-01T21:15:00", page, [group("B")], complete=False,
    ) | {"page_evidence": "fixture/formal", "board_api_calls": 1},
        completed_at="2026-12-01T21:16:00+08:00")
    if tampered:
        pool.with_name("formal-board-history.json").unlink()
        path = pool.with_name("daily-completion.json")
        receipt = json.loads(path.read_bytes())
        receipt["acquisition"]["board_api_calls"] = 0
        path.write_text(json.dumps(receipt))
    exported = export_visual_pool(host, pool, "2026-12-01T21:20:00+08:00")
    assert exported.returncode == 0, exported.stderr
    value = json.loads(exported.stdout)
    assert value["board_api_calls"] == 0
    acquisition = value["board_acquisition"]
    assert acquisition["board_api_calls"] == int(not tampered)
    assert [row["name"] for row in acquisition["rows"]] == (
        ["A"] if tampered else ["B"]
    )


def test_private_formal_proof_and_receipt_use_unbounded_input(host, monkeypatch):
    collection = load_collection_for_closeout_test()
    args = closeout_fixture_args(host, start_hourly_candidate(host, "v1"))
    assert collection.closeout(args)["collection"] == "complete"
    read = collection.read_visual_bytes

    def small_default(stream, info, *, private=False, max_bytes=32):
        return read(stream, info, private=private, max_bytes=max_bytes)

    monkeypatch.setattr(collection, "read_visual_bytes", small_default)
    read_path = collection.read_nofollow_bytes

    def small_path_default(fd, name, *, missing_ok=False, private=False, max_bytes=32):
        return read_path(
            fd, name, missing_ok=missing_ok, private=private, max_bytes=max_bytes,
        )

    monkeypatch.setattr(collection, "read_nofollow_bytes", small_path_default)
    with collection.open_nofollow_dir(args.state.parent) as fd:
        receipt, _ = collection.read_private_formal_file(fd, args.state.name)
        assert receipt["collection"] == "complete"
    assert collection.closeout(args)["collection"] == "complete"


@pytest.mark.parametrize("removed", [False, True], ids=["continuous", "removed"])
def test_prior_members_respects_cross_day_formal_removal(host, removed):
    host.tick("2026-12-01T08:00:00")
    previous = group("A", version="v1", data_date="2026-11-30", market="CN")
    yesterday = equity_board_target(board(
        "2026-12-01T14:40:00", "2026-12-01T09:30+08:00", [previous],
    ), "2026-11-30", market="CN")
    host.closeout("2026-12-01", yesterday | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T14:41:00",
            [member("X", strength=75, data_date="2026-11-30")],
            version_key=["class", "v1"], class_version="v1",
        )],
    }, completed_at="2026-12-01T14:42:00+08:00")
    host.tick("2026-12-01T16:00:00")
    page = "2026-12-01T19:30+08:00"
    if removed:
        removal = board(
            "2026-12-01T20:01:00", page, [group("B", strength=50)],
        ) | {"page_evidence": "fixture/formal"}
        host.closeout("2026-12-02", removal, completed_at="2026-12-01T20:02:00+08:00")
    today = equity_board_target(
        board("2026-12-01T20:10:00", page, [previous]), "2026-11-30", market="CN",
    )
    host.closeout("2026-12-02", today | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T20:11:00", [member("Y", data_date="2026-11-30")],
            complete=False, version_key=["class", "v1"], class_version="v1",
        )],
    }, completed_at="2026-12-01T20:12:00+08:00")
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(
        "2026-12-01T21:01:00", "2026-12-01T20:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X"), member("Y")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [
        {"instrument_id": "X", "kind": "current"} if removed else
        {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "Y", "kind": "current"},
    ]


def test_prior_members_rejects_disagreeing_scopes_behind_page_only_latest(host):
    page = start_hourly_candidate(host)
    launch = json.loads(visual_pool_path(host).read_bytes())["launch"]
    day = "2026-12-02"
    for minute, name, version in [(2, "X", "v1"), (3, "Y", "v2"), (4, "Z", None)]:
        scope = (
            {
                "version_key": ["page", page], "class_version": version,
                "page_timestamp": page, "report_date": day, "launch": launch,
                "slot": "2026-12-01T21:00:00+08:00",
                "row_date": "2026-12-01", "scope_continuous": True,
            }
            if version else {}
        )
        owner_minute = minute + 6 if version else minute
        host.closeout(day, board(
            f"2026-12-01T21:{owner_minute:02}:00", page, [group("A", version=version)],
        ) | {
            "page_evidence": "fixture/formal",
            "hourly_comparison_members": [membership(
                "A", f"2026-12-01T21:{minute:02}:30",
                [member(name, strength=75)], complete=False, **scope,
            )],
        }, completed_at="2026-12-01T21:10:00+08:00")
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v3")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member(name) for name in ("X", "Y", "Z")],
    ))
    assert scan["complete"] is True
    assert {"current"} == {change["kind"] for change in scan["changes"]}


@pytest.mark.parametrize("newer_read", [False, True], ids=["original", "newer-visual"])
def test_delayed_fallback_preserves_visual_board_row_and_timestamp(host, newer_read):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
    ))
    host.tick("2026-12-01T20:00:00")
    page = "2026-12-01T19:30+08:00"
    row = group("A", version="v1")
    initial = host.skill("board", board("2026-12-01T20:01:00", page, [row]))
    assert initial["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T20:02:00", [member("X")],
    ))["complete"] is True
    proof = formal_api_board(
        page, group("B", strength=70), fallback_name="C", fallback_at="21:25:00",
    )
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    if newer_read:
        host.tick("2026-12-01T21:00:00")
        host.skill("board", board(
            "2026-12-01T21:20:00", page, [row, group("B", strength=90)],
        ))
    pool = visual_pool_path(host)
    exported = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert exported.returncode == 0, exported.stderr
    value = json.loads(exported.stdout)
    result = {
        item["name"]: item for key in ("rows", "partial_rows")
        for item in value["board"][key]
    }
    assert (result["B"]["strength"], result["B"]["observed_at"]) == (
        (90, "2026-12-01T21:20:00+08:00") if newer_read else
        (70, "2026-12-01T21:15:00+08:00")
    )
    assert value["historical_classes"]["A"]["removed_by_board_at"] == (
        "2026-12-01T21:25:00+08:00"
    )
    acquisition = value["board_acquisition"]
    assert acquisition["observed_at"] == "2026-12-01T21:15:00+08:00"
    assert acquisition["rows"] == [group("B", strength=70)]
    host.closeout("2026-12-02", acquisition, completed_at="2026-12-01T21:31:00+08:00")
    receipt = json.loads(pool.with_name("daily-completion.json").read_bytes())
    assert receipt["collection"] == "complete"
    assert receipt["acquisition"]["method"] == "visual_api"
    assert receipt["acquisition"]["board_api_calls"] == 1


def test_delayed_fallback_cannot_supply_next_hour_visual_parent(host):
    pool, evidence = archived_class_scan(host)
    page = "2026-12-01T20:30+08:00"
    proof = formal_api_board(
        page, group("B", version="v1"), fallback_name="C", fallback_at="22:05:00",
    ) | {"observed_at": "2026-12-01T21:55:00+08:00"}
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T22:06:00+08:00")
    scan, = evidence["member_observations"]
    evidence["member_observations"].append(scan | {
        "group": "B", "observed_at": "2026-12-01T22:06:00+08:00",
        "slot": "2026-12-01T22:00:00+08:00",
    })
    pool.write_text(json.dumps(evidence))
    exported = export_visual_pool(host, pool, "2026-12-01T22:07:00+08:00")
    assert exported.returncode != 0
    assert "member observation lacks verified parent board" in exported.stderr


@pytest.mark.parametrize("encoding", ["utf-16", "utf-8-sig"])
def test_closeout_rejects_non_utf8_formal_proof_cleanly(host, encoding):
    collection = load_collection_for_closeout_test()
    args = closeout_fixture_args(host, start_hourly_candidate(host, "v1"))
    args.proof.write_bytes(args.proof.read_text().encode(encoding))
    assert collection.closeout(args) == {
        "collection": "workflow_failed", "reason": "invalid_acquisition_proof",
    }
    assert not args.state.with_name("formal-board-history.json").exists()


def archived_scan_before_formal_fallback(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
    ))
    host.tick("2026-12-01T20:00:00")
    page = "2026-12-01T19:30+08:00"
    initial = host.skill("board", board(
        "2026-12-01T20:01:00", page, [group("A", version="v1")],
    ))
    assert initial["candidates"] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T20:02:00", [member("OLD")],
    ))["complete"] is True
    return visual_pool_path(host), page


def exported_visual_at(host, pool, clock):
    result = export_visual_pool(host, pool, f"2026-12-01T{clock}+08:00")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_b25_history_preserves_both_cutoffs_for_same_proof(host):
    pool, page = archived_scan_before_formal_fallback(host)
    proof = formal_api_board(
        page, group("B", strength=50), fallback_name="C", fallback_at="21:25:00",
    )
    for cutoff in ("21:26:00", "21:18:00"):
        host.closeout("2026-12-02", proof, completed_at=f"2026-12-01T{cutoff}+08:00")
    early = exported_visual_at(host, pool, "21:18:00")
    early_proof = early["board_acquisition"]
    assert early_proof["coverage"] == "partial" and "fallback" not in early_proof
    assert [row["name"] for row in early_proof["rows"]] == ["B"]
    latest = exported_visual_at(host, pool, "21:30:00")
    assert latest["historical_classes"]["A"]["removed_by_board_at"] == (
        "2026-12-01T21:25:00+08:00"
    )
    assert latest["board_acquisition"]["fallback"] == proof["fallback"]
    records = json.loads(pool.with_name("formal-board-history.json").read_bytes())
    assert {item["completed_at"] for item in records["receipts"]} == {
        "2026-12-01T21:26:00+08:00", "2026-12-01T21:18:00+08:00",
    }
    assert all(item["committed"] for item in records["receipts"])


@pytest.mark.parametrize("fallback", [False, True], ids=["visual-only", "with-api"])
def test_b25_visual_roster_closes_before_fallback_strength(host, fallback):
    pool, page = archived_scan_before_formal_fallback(host)
    proof = formal_api_board(
        page, group("B", strength=80), fallback_name="C", fallback_at="21:25:00",
    )
    proof["rows"].append(group("C", strength=None))
    if not fallback:
        del proof["fallback"]
        del proof["gaps"]
        proof["board_api_calls"] = 0
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    result = exported_visual_at(host, pool, "21:18:00")
    assert result["historical_classes"]["A"]["removed_by_board_at"] == (
        "2026-12-01T21:15:00+08:00"
    )


def test_b25_older_fallback_cannot_remove_class_from_newer_page(host):
    pool, page = archived_scan_before_formal_fallback(host)
    proof = formal_api_board(
        page, group("B", strength=50), fallback_name="C", fallback_at="21:25:00",
    )
    proof["rows"].append(group("C", strength=None))
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    host.tick("2026-12-01T21:00:00")
    newer = "2026-12-01T21:19:00+08:00"
    rows = [group("A", version="v2"), group("B", strength=50)]
    assert host.skill("board", board("2026-12-01T21:20:00", newer, rows))[
        "candidates"
    ] == ["A"]
    assert host.skill("members", membership(
        "A", "2026-12-01T21:21:00", [member("NEW")],
    ))["complete"] is True
    result = exported_visual_at(host, pool, "21:30:00")
    observed = result["classes"]["A"]
    assert observed["complete"] is True
    assert [row["instrument_id"] for row in observed["members"]] == ["NEW"]
    assert "A" not in result["historical_classes"]
    assert result["board_acquisition"]["page_time_iso"] == newer
    assert [row["name"] for row in result["board"]["rows"]] == ["A", "B"]
    before_newer = exported_visual_at(host, pool, "21:18:00")
    assert "A" in before_newer["historical_classes"]


@pytest.mark.parametrize("same_hour_parent", [False, True], ids=["absent", "present"])
def test_b25_formal_completion_requires_same_hour_parent(host, same_hour_parent):
    page = start_hourly_candidate(host, "v1")
    row = group("A", version="v1")
    proof = board("2026-12-01T21:02:00", page, [row]) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T22:10:00", [member("F")], class_version="v1",
        )],
    }
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T22:11:00+08:00")
    if same_hour_parent:
        host.tick("2026-12-01T22:00:00")
        host.skill("board", board("2026-12-01T22:01:00", page, [row]))
    result = exported_visual_at(host, visual_pool_path(host), "22:15:00")
    assert result["classes"].get("A", {}).get("complete", False) is same_hour_parent
    comparisons = result["board_acquisition"]["hourly_comparison_members"]
    if same_hour_parent:
        comparison, = comparisons
        assert comparison["complete"] is True
        assert [row["instrument_id"] for row in comparison["members"]] == ["F"]
    else:
        assert comparisons == []
    host.tick("2026-12-01T23:00:00")
    scan = host.skill("board", board("2026-12-01T23:01:00", page, [row]))
    assert scan["candidates"] == ([] if same_hour_parent else ["A"])


def test_b25_tied_hourly_member_conflict_invalidates_formal_comparison_baseline(host):
    page = start_hourly_candidate(host, "v1")
    at = "2026-12-01T21:03:00"
    assert host.skill("members", membership(
        "A", at, [member("X", strength=80)],
    ))["complete"] is True
    host.closeout("2026-12-02", board(
        "2026-12-01T21:02:00", page, [group("A", version="v1")],
    ) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", at, [member("X", strength=90)], class_version="v1",
        )],
    }, completed_at="2026-12-01T21:05:00+08:00")
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X", strength=80)],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [{"instrument_id": "X", "kind": "current"}]


@pytest.mark.parametrize("mode", ["between", "after", "continuous"])
def test_b25_hourly_removal_breaks_formal_comparison_baseline(host, mode):
    page = start_hourly_candidate(host, "v1")
    row = group("A", version="v1")
    host.closeout("2026-12-02", board("2026-12-01T21:03:00", page, [row]) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T21:04:00", [member("OLD", strength=75)],
            class_version="v1",
        )],
    }, completed_at="2026-12-01T21:05:00+08:00")
    if mode != "continuous":
        host.tick("2026-12-01T22:00:00")
        host.skill("board", board(
            "2026-12-01T22:01:00", page, [group("B", strength=50)],
        ))
    if mode == "between":
        host.closeout("2026-12-02", board("2026-12-01T22:13:00", page, [row]) | {
            "page_evidence": "fixture/formal",
            "hourly_comparison_members": [membership(
                "A", "2026-12-01T22:14:00", [member("Y")],
                complete=False, class_version="v1",
            )],
        }, completed_at="2026-12-01T22:15:00+08:00")
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("OLD" if mode == "between" else "NEW")],
    ))
    assert scan["complete"] is True
    if mode == "continuous":
        assert scan["changes"] == [
            {"instrument_id": "NEW", "kind": "added"},
            {"instrument_id": "OLD", "kind": "removed"},
        ]
    else:
        name = "OLD" if mode == "between" else "NEW"
        assert scan["changes"] == [{"instrument_id": name, "kind": "current"}]


def test_b25_tied_board_merges_sourced_row_with_sourceless_version(host):
    host.tick("2026-12-01T16:00:00")
    host.skill("board", board(
        "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("B", strength=50)],
    ))
    page, at = "2026-12-01T20:30+08:00", "2026-12-01T21:01:00"
    row = group("A", version="v1")
    del row["source"]
    host.closeout("2026-12-02", board(at, page, [row]) | {
        "head_evidence": "fixture/formal",
    }, completed_at="2026-12-01T21:02:00+08:00")
    host.tick("2026-12-01T21:00:00")
    assert host.skill("board", board(at, page, [group("A")]))["candidates"] == ["A"]
    pool = visual_pool_path(host)
    state = json.loads((pool.parent.parent / ".hourly-visual.json").read_bytes())
    assert state["active"]["candidates"]["A"]["version"] == ["class", "v1"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X")], class_version="v1",
    ))
    assert scan["complete"] is True
    result = exported_visual_at(host, pool, "21:10:00")
    row, = result["board"]["rows"]
    assert row["applicable"] is True
    assert (row["source"], row["version"]) == ("fixture/A", "v1")
    assert result["classes"]["A"]["complete"] is True


def test_b25_fallback_conflict_preserves_agreeing_zero_strength(host):
    page = start_hourly_candidate(host, "v1")
    for strength in (80, 95):
        proof = formal_api_board(page, group("A", version="v1"), fallback_at="21:25:00")
        zero_gap = proof["gaps"][0] | {"name": "C"}
        proof["header_count"] = 3
        proof["gaps"].append(zero_gap)
        proof["fallback"]["rows"][0]["strength"] = strength
        proof["fallback"]["rows"].append(zero_gap | {"strength": 0})
        host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    result = exported_visual_at(host, visual_pool_path(host), "21:30:00")
    acquisition = result["board_acquisition"]
    assert acquisition["coverage"] == "partial" and acquisition["tail_seen"] is False
    assert acquisition["board_api_calls"] == 1
    assert acquisition["gaps"] == [zero_gap]
    assert acquisition["fallback"]["rows"] == [zero_gap | {"strength": 0}]


def test_b25_migrates_private_completion_after_original_proof_overwrite(host):
    pool, _ = archived_class_scan(host)
    page = "2026-12-01T20:30+08:00"
    host.closeout("2026-12-02", board(
        "2026-12-01T21:15:00", page, [group("B", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:16:00+08:00")
    path = pool.with_name("formal-board-history.json")
    path.unlink()
    saved = pool.with_name("daily-completion.json").read_text()
    host.closeout("2026-12-02", board(
        "2026-12-01T22:15:00", "2026-12-01T21:30+08:00",
        [group("A", version="v1"), group("B", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T22:16:00+08:00")
    result = exported_visual_at(host, pool, "21:30:00")
    assert result["historical_classes"]["A"]["removed_by_board_at"] == (
        "2026-12-01T21:15:00+08:00"
    )
    summary, = [
        record for record in json.loads(path.read_bytes())["receipts"]
        if record.get("kind") == "legacy_completion_summary"
    ]
    assert summary["completion_raw"] == saved and summary["committed"] is True
    history = json.loads(path.read_bytes())
    history["receipts"][0]["completion_raw"] += " "
    path.write_text(json.dumps(history))
    result = export_visual_pool(host, pool, "2026-12-01T21:30:00+08:00")
    assert result.returncode != 0 and "history digest mismatch" in result.stderr


def test_b25_history_v1_uses_only_matching_private_proof_and_upgrades_on_closeout(host):
    collection = load_collection_for_closeout_test()
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    args = closeout_fixture_args(host, page)
    first = json.loads(args.proof.read_bytes())
    assert collection.closeout(args)["collection"] == "complete"
    args.proof.write_text(json.dumps(first | {
        "rows": [group("C", strength=50)], "observed_at": "2026-12-01T21:19:00+08:00",
    }))
    assert collection.closeout(args)["collection"] == "complete"
    path = pool.with_name("formal-board-history.json")
    legacy = json.loads(path.read_bytes())
    legacy["schema_version"] = 1
    for record in legacy["receipts"]:
        record["proof"] = json.loads(record.pop("proof_raw"))
        record.pop("committed", None)
    path.write_text(json.dumps(legacy))
    early = exported_visual_at(host, pool, "21:18:00")
    assert [row["name"] for row in early["board"]["rows"]] == ["A"]
    current = exported_visual_at(host, pool, "21:25:00")
    assert [row["name"] for row in current["board"]["rows"]] == ["C"]
    assert collection.closeout(args)["collection"] == "complete"
    updated = json.loads(path.read_bytes())
    assert updated["schema_version"] == 2
    record, = updated["receipts"]
    assert record["proof_raw"] == args.proof.read_text() and record["committed"] is True


def test_b25_overlapping_closeout_removes_only_failed_attempt(host, monkeypatch):
    collection = load_collection_for_closeout_test()
    args = closeout_fixture_args(host, start_hourly_candidate(host, "v1"))
    pool = visual_pool_path(host)
    first = json.loads(args.proof.read_bytes())
    second_at = "2026-12-01T21:19:00+08:00"
    args.proof.write_text(json.dumps(first | {
        "observed_at": second_at, "rows": [group("C", strength=50)],
    }))
    assert collection.closeout(args)["collection"] == "complete"
    prior_save = collection.save_in_dir
    history_path = pool.with_name("formal-board-history.json")

    def interrupt_before_completion(fd, filename, value):
        if filename == args.state.name:
            raise RuntimeError("interrupted before saving completion")
        return prior_save(fd, filename, value)

    with monkeypatch.context() as fault:
        fault.setattr(collection, "save_in_dir", interrupt_before_completion)
        args.proof.write_text(json.dumps(first | {
            "observed_at": "2026-12-01T21:20:00+08:00",
            "rows": [group("D", strength=50)],
        }))
        with pytest.raises(RuntimeError, match="interrupted before saving completion"):
            collection.closeout(args)
    before = json.loads(history_path.read_bytes())
    committed, other_attempt = before["receipts"]
    assert committed["committed"] is True and other_attempt["committed"] is False
    assert [row["name"] for row in exported_visual_at(
        host, pool, "21:25:00",
    )["board"]["rows"]] == ["C"]
    pending_receipts, staged_attempt = None, None

    def fail_first(fd, filename, value):
        nonlocal pending_receipts, staged_attempt
        if filename == args.state.name:
            records = json.loads(history_path.read_bytes())["receipts"]
            saved, staged_attempt = records
            assert saved == committed
            assert staged_attempt["committed"] is False
            assert staged_attempt["attempt_id"] != other_attempt["attempt_id"]
            pending_receipts = collection.read_formal_board_receipts(
                fd, args.day, args.launch,
            )
            raise OSError("first attempt could not write completion")
        return prior_save(fd, filename, value)

    args.proof.write_text(json.dumps(first))
    monkeypatch.setattr(collection, "save_in_dir", fail_first)
    with pytest.raises(OSError, match="first attempt could not write completion"):
        collection.closeout(args)
    early = exported_visual_at(host, pool, "21:18:00")
    assert [row["name"] for row in early["board"]["rows"]] == ["A"]
    visible, = pending_receipts
    assert visible.observed.isoformat() == second_at
    assert [row["name"] for row in exported_visual_at(
        host, pool, "21:25:00",
    )["board"]["rows"]] == ["C"]
    remaining = json.loads(history_path.read_bytes())["receipts"]
    assert remaining == [committed]
    assert all(
        record.get("attempt_id") not in (
            staged_attempt["attempt_id"], other_attempt["attempt_id"],
        )
        for record in remaining
    )


@pytest.mark.parametrize("duplicate_pending", [False, True], ids=["one", "duplicate"])
def test_b25b_closeout_promotes_full_record_after_phase_two_crash(
    host, monkeypatch, duplicate_pending,
):
    collection = load_collection_for_closeout_test()
    args = closeout_fixture_args(host, start_hourly_candidate(host, "v1"))
    original = args.proof.read_text()

    def fail_commit(*args, **kwargs):
        raise OSError("interrupted before committing staged history")

    with monkeypatch.context() as fault:
        fault.setattr(collection, "finish_formal_receipt", fail_commit)
        with pytest.raises(OSError, match="interrupted before committing"):
            collection.closeout(args)
    assert json.loads(args.state.read_bytes())["collection"] == "complete"
    path = args.state.with_name("formal-board-history.json")
    staged = json.loads(path.read_bytes())
    first, = staged["receipts"]
    assert first["committed"] is False and first["proof_raw"] == original
    if duplicate_pending:
        staged["receipts"].append(first | {"attempt_id": "f" * 32})
        path.write_text(json.dumps(staged))
    args.proof.write_text(json.dumps(json.loads(original) | {
        "observed_at": "2026-12-01T21:19:00+08:00", "rows": [group("C", strength=50)],
    }))
    assert collection.closeout(args)["collection"] == "complete"
    history = json.loads(path.read_bytes())
    old, new = history["receipts"]
    assert old["proof_raw"] == original
    assert new["proof_raw"] == args.proof.read_text()
    assert all(
        entry["committed"] is True and "attempt_id" not in entry
        and entry.get("kind") != "legacy_completion_summary"
        for entry in history["receipts"]
    )


@pytest.mark.parametrize("omit_cutoff", [False, True], ids=["equal", "omitted"])
def test_b25b_same_time_summary_closure_retains_original_visual_row(host, omit_cutoff):
    pool, page = archived_scan_before_formal_fallback(host)
    first = formal_api_board(
        page, group("B", strength=80), fallback_name="C", fallback_at="21:15:00",
    )
    host.closeout(
        "2026-12-02", first, completed_at="2026-12-01T21:15:00+08:00",
        omit_completed_at=omit_cutoff,
    )
    pool.with_name("formal-board-history.json").unlink()
    host.closeout("2026-12-02", board(
        "2026-12-01T21:30:00", page, [group("D", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:31:00+08:00")
    result = exported_visual_at(host, pool, "21:20:00")
    assert [row["name"] for row in result["board_acquisition"]["rows"]] == ["B"]
    if omit_cutoff:
        assert result["board_acquisition"]["coverage"] == "partial"
        assert "A" in result["classes"] and "A" not in result["historical_classes"]
    else:
        assert result["historical_classes"]["A"]["removed_by_board_at"] == (
            "2026-12-01T21:15:00+08:00"
        )
    collection = load_collection_for_closeout_test()
    with collection.open_nofollow_dir(pool.parent) as fd:
        receipts = collection.read_formal_board_receipts(fd, "2026-12-02")
    summary, = [item for item in receipts if item.summary_only]
    (_, _, observation), = collection.formal_board_observations(summary)
    if omit_cutoff:
        assert not observation.get("roster_complete")
        assert [row["name"] for row in observation["rows"]] == ["B"]
    else:
        assert observation["roster_complete"] is True
        assert set(observation["roster_names"]) == {"B", "C"}


@pytest.mark.parametrize("anchored", [False, True], ids=["live-hourly", "stale-hourly"])
def test_b25b_prior_members_disputes_only_live_hourly_version_ties(host, anchored):
    page = start_hourly_candidate(host)
    at = "2026-12-01T21:03:00"
    assert host.skill("members", membership(
        "A", at, [member("X", strength=80)], class_version="v2",
    ))["complete"] is True
    row = group("A", **({"version": "v1"} if anchored else {}))
    host.closeout("2026-12-02", board("2026-12-01T21:02:00", page, [row]) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", at, [member("X", strength=90)], class_version="v1",
        )],
    }, completed_at="2026-12-01T21:05:00+08:00")
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v3")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X", strength=80)],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [
        {"instrument_id": "X", "kind": "changed", "fields": ["strength"]}
        if anchored else {"instrument_id": "X", "kind": "current"},
    ]


@pytest.mark.parametrize("strength", [80, 90], ids=["agrees", "disputes"])
def test_b25b_tied_formal_scan_without_parent_cannot_certify_completion(host, strength):
    page = start_hourly_candidate(host)
    at = "2026-12-01T22:10:00"
    host.closeout("2026-12-02", board(
        "2026-12-01T21:02:00", page, [group("A")],
    ) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", at, [member("X", strength=strength)], class_version="v1",
        )],
    }, completed_at="2026-12-01T22:11:00+08:00")
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A")],
    ))["candidates"] == ["A"]
    result = host.skill("members", membership(
        "A", at, [member("X", strength=80)], class_version="v1", complete=False,
    ))
    exported = exported_visual_at(host, visual_pool_path(host), "22:15:00")
    for scan in (result, exported["classes"]["A"]):
        assert scan["complete"] is False
        assert scan["status"] == "partial"
        assert [item["instrument_id"] for item in scan["members"]] == (
            ["X"] if strength == 80 else []
        )
        conflicts = scan.get("conflicting_members", [])
        assert [item["instrument_id"] for item in conflicts] == (
            [] if strength == 80 else ["X"]
        )
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", page, [group("A")],
    ))["candidates"] == ["A"]


@pytest.mark.parametrize("clock", ["21:24:59", "21:25:00", "21:25:01"])
def test_b26_direct_newer_board_wins_at_delayed_fallback_boundary(host, clock):
    pool, page = archived_scan_before_formal_fallback(host)
    proof = formal_api_board(
        page, group("B", strength=50), fallback_name="C", fallback_at="21:25:00",
    )
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    host.tick("2026-12-01T21:00:00")
    newer = "2026-12-01T21:19:00+08:00"
    rows = [group("A", version="v2"), group("B", strength=50)]
    latest = host.skill("board", board(f"2026-12-01T{clock}", newer, rows))
    assert (latest["status"], latest["candidates"]) == ("current", ["A"])
    value = exported_visual_at(host, pool, "21:30:00")
    assert value["board"]["complete"] is True
    assert [row["name"] for row in value["board"]["rows"]] == ["A", "B"]
    assert value["board_acquisition"]["page_time_iso"] == newer


def test_b26_later_direct_older_formal_page_cannot_remove_newer_roster(host):
    pool, page = archived_scan_before_formal_fallback(host)
    host.tick("2026-12-01T21:00:00")
    newer = "2026-12-01T21:19:00+08:00"
    rows = [group("A", version="v2"), group("B", strength=50)]
    host.skill("board", board("2026-12-01T21:20:00", newer, rows))
    assert host.skill("members", membership(
        "A", "2026-12-01T21:21:00", [member("NEW")],
    ))["complete"] is True
    host.closeout("2026-12-02", board(
        "2026-12-01T21:25:00", page, [group("B", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:26:00+08:00")
    result = exported_visual_at(host, pool, "21:30:00")
    assert result["board"]["complete"] is True
    assert result["board_acquisition"]["page_time_iso"] == newer
    assert result["classes"]["A"]["complete"] is True
    assert "A" not in result["historical_classes"]


@pytest.mark.parametrize("closed_claim", [False, True], ids=["new-member", "closed"])
def test_b26_unparented_formal_scan_only_challenges_observed_facts(host, closed_claim):
    page = start_hourly_candidate(host)
    at = "2026-12-01T22:10:00"
    rows = [member("X")] if closed_claim else [member("X"), member("F")]
    formal = membership(
        "A", at, rows, complete=closed_claim, class_version="v1",
    ) | {"complete": False, "roster_closed": closed_claim}
    host.closeout("2026-12-02", board(
        "2026-12-01T21:02:00", page, [group("A")],
    ) | {
        "page_evidence": "fixture/formal", "hourly_comparison_members": [formal],
    }, completed_at="2026-12-01T22:11:00+08:00")
    host.tick("2026-12-01T22:00:00")
    host.skill("board", board("2026-12-01T22:01:00", page, [group("A")]))
    if closed_claim:
        host.skill("members", membership(
            "A", "2026-12-01T22:05:00", [member("X"), member("Y")],
            class_version="v1", complete=False,
        ))
    scan = host.skill("members", membership(
        "A", at, [member("X")], class_version="v1", complete=False,
    ))
    assert scan["complete"] is False and scan["status"] == "partial"
    assert [row["instrument_id"] for row in scan["members"]] == ["X"]
    result = exported_visual_at(host, visual_pool_path(host), "22:15:00")
    projected = result["classes"]["A"]
    assert projected["complete"] is False and projected["status"] == "partial"
    assert [row["instrument_id"] for row in projected["members"]] == (
        ["X", "Y"] if closed_claim else ["X"]
    )
    assert projected["prior_version_members"] == projected["conflicting_members"] == []


@pytest.mark.parametrize("removal", [None, "21:14:00", "21:15:00", "21:16:00"])
def test_b26_prior_comparison_requires_live_same_hour_parent(host, removal):
    page = start_hourly_candidate(host, "v1")
    comparison_at = "22:10:00" if removal is None else "21:15:00"
    host.closeout("2026-12-02", board(
        "2026-12-01T21:02:00", page, [group("A", version="v1")],
    ) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", f"2026-12-01T{comparison_at}", [member("OLD")], class_version="v1",
        )],
    }, completed_at="2026-12-01T22:11:00+08:00")
    if removal is None:
        info = exported_visual_at(host, visual_pool_path(host), "22:15:00")
        assert not info["classes"].get("A", {}).get("complete")
    else:
        removed = board(
            f"2026-12-01T{removal}", page, [group("B", strength=50)],
        ) | {"page_evidence": "fixture/formal"}
        host.closeout("2026-12-02", removed, completed_at="2026-12-01T21:17:00+08:00")
    host.tick("2026-12-01T23:00:00")
    host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A", version="v2")],
    ))
    scan = host.skill("members", membership(
        "A", "2026-12-01T23:02:00", [member("NEW")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [{"instrument_id": "NEW", "kind": "current"}]


@pytest.mark.parametrize("change_page", [False, True], ids=["same-page", "new-page"])
def test_b26_later_version_never_refutes_confirmed_tied_facts(host, change_page):
    page = start_hourly_candidate(host, "v1")
    at = "2026-12-01T21:03:00"
    assert host.skill("members", membership(
        "A", at, [member("X", strength=80)],
    ))["complete"] is True
    host.closeout("2026-12-02", board(
        "2026-12-01T21:02:00", page, [group("A", version="v1")],
    ) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", at, [member("X", strength=90)], class_version="v1",
        )],
    }, completed_at="2026-12-01T21:05:00+08:00")
    host.closeout("2026-12-02", board(
        "2026-12-01T21:13:00", "2026-12-01T21:10+08:00" if change_page else page,
        [group("A", version="v2")],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:15:00+08:00")
    host.tick("2026-12-01T22:00:00")
    host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X", strength=80), member("Y")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [
        {"instrument_id": "X", "kind": "current"},
        {"instrument_id": "Y", "kind": "current"},
    ]


def test_b26_migrated_summary_does_not_backdate_untimed_fallback(host):
    pool, page = archived_scan_before_formal_fallback(host)
    proof = formal_api_board(
        page, group("B", strength=80), fallback_name="C", fallback_at="21:25:00",
    )
    host.closeout("2026-12-02", proof, omit_completed_at=True)
    assert "A" in exported_visual_at(host, pool, "21:18:00")["classes"]
    pool.with_name("formal-board-history.json").unlink()
    host.closeout("2026-12-02", board(
        "2026-12-01T21:31:00", page, [group("D", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:32:00+08:00")
    result = exported_visual_at(host, pool, "21:18:00")
    assert "A" in result["classes"] and "A" not in result["historical_classes"]


def test_b26_migrated_summary_cannot_create_a_complete_visual_proof(host):
    pool, page = archived_scan_before_formal_fallback(host)
    original = board("2026-12-01T21:15:00", page, [group("B", strength=80)]) | {
        "page_evidence": "fixture/formal", "header_count": 2,
        "removed_count": 1, "removed_evidence": "fixture/verified-removal",
    }
    host.closeout("2026-12-02", original, completed_at="2026-12-01T21:17:00+08:00")
    pool.with_name("formal-board-history.json").unlink()
    host.closeout("2026-12-02", board(
        "2026-12-01T21:31:00", page, [group("D", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:32:00+08:00")
    result = exported_visual_at(host, pool, "21:20:00")
    proof = result["board_acquisition"]
    assert proof["coverage"] == "partial" and proof["tail_seen"] is False
    assert proof["summary_only"] is True
    assert not ({"header_count", "tail_evidence", "page_evidence"} & proof.keys())
    host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:25:00+08:00",
                  reason="visual_page_unverified")


@pytest.mark.parametrize("strength", [80, 90], ids=["agrees", "disputes"])
def test_b26_summary_compares_only_proven_fields_at_same_instant(host, strength):
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    host.closeout("2026-12-02", board(
        "2026-12-01T21:01:00", page, [group("A", strength=strength, version="v1")],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:04:00+08:00")
    pool.with_name("formal-board-history.json").unlink()
    host.closeout("2026-12-02", board(
        "2026-12-01T21:31:00", page, [group("D", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:32:00+08:00")
    result = exported_visual_at(host, pool, "21:20:00")["board"]
    assert result["complete"] is (strength == 80)
    if strength == 80:
        row, = result["rows"]
        assert (row["name"], row["version"], row["source"]) == ("A", "v1", "fixture/A")
        assert row["applicable"] is True and "_summary_only" not in row
    else:
        assert all(row["name"] != "A" for row in result["rows"])


@pytest.mark.parametrize("tamper", ["rows", "board_api_calls"])
@pytest.mark.parametrize(
    "replaced", [False, True], ids=["matching-proof", "replaced-proof"],
)
def test_b26_reader_recovers_phase_two_proof_after_file_replacement(
    host, monkeypatch, tamper, replaced,
):
    collection = load_collection_for_closeout_test()
    args = closeout_fixture_args(host, start_hourly_candidate(host, "v1"))

    def interrupt(*args, **kwargs):
        raise OSError("interrupted after saving completion")

    monkeypatch.setattr(collection, "finish_formal_receipt", interrupt)
    with pytest.raises(OSError, match="interrupted after saving completion"):
        collection.closeout(args)
    if replaced:
        proof = json.loads(args.proof.read_text())
        args.proof.write_text(json.dumps(proof | {"rows": [group("C", strength=50)]}))
    pool = visual_pool_path(host)
    assert [row["name"] for row in exported_visual_at(
        host, pool, "21:20:00",
    )["board"]["rows"]] == ["B"]
    completion = json.loads(args.state.read_bytes())
    completion["acquisition"][tamper] = [] if tamper == "rows" else False
    args.state.write_text(json.dumps(completion))
    assert [row["name"] for row in exported_visual_at(
        host, pool, "21:20:00",
    )["board"]["rows"]] == ["A"]
    args.state.unlink()
    assert [row["name"] for row in exported_visual_at(
        host, pool, "21:20:00",
    )["board"]["rows"]] == ["A"]


def test_b26_closeout_serializes_both_threads_across_all_phases(host, monkeypatch):
    collection = load_collection_for_closeout_test()
    args = closeout_fixture_args(host, start_hourly_candidate(host, "v1"))
    first_raw = args.proof.read_text()
    second_raw = json.dumps(json.loads(first_raw) | {
        "observed_at": "2026-12-01T21:19:00+08:00", "rows": [group("C", strength=50)],
    })
    proof_b = args.proof.with_name("second-board-proof.json")
    proof_b.write_text(second_raw)
    proof_b.chmod(0o600)
    args_b = SimpleNamespace(**(vars(args) | {"proof": proof_b}))
    holding, contended = Event(), Event()
    original_finish = collection.finish_formal_receipt
    original_lock = collection.locked_file_dir
    original_save = collection.save_in_dir
    phases = []

    @contextmanager
    def observe_contention(fd, filename, *, blocking=False):
        second = filename == args.state.name + ".lock" and holding.is_set()
        if second:
            # Probe the real lock while A is held before saving the completion.
            with pytest.raises(BlockingIOError) as busy, original_lock(fd, filename):
                pytest.fail("the first closeout lost its completion lock")
            phases.append("B contended")
            contended.set()
            if not blocking:
                raise busy.value
            with original_lock(fd, filename, blocking=True) as info:
                phases.append("B acquired")
                yield info
        else:
            options = {"blocking": True} if blocking else {}
            with original_lock(fd, filename, **options) as info:
                yield info

    def save(fd, filename, value):
        if filename == args.state.name and not holding.is_set():
            holding.set()
            assert contended.wait(timeout=5)
            original_save(fd, filename, value)
            phases.append("A saved")
        else:
            original_save(fd, filename, value)

    def finish(fd, args, attempt_id, *, committed):
        if args.proof == original_proof:
            phases.append("A faulted")
            raise OSError("first commit interrupted")
        return original_finish(fd, args, attempt_id, committed=committed)

    def first():
        with pytest.raises(OSError, match="first commit interrupted"):
            collection.closeout(args)

    def second():
        assert holding.wait(timeout=5)
        return collection.closeout(args_b)

    original_proof = args.proof
    monkeypatch.setattr(collection, "locked_file_dir", observe_contention)
    monkeypatch.setattr(collection, "save_in_dir", save)
    monkeypatch.setattr(collection, "finish_formal_receipt", finish)
    with ThreadPoolExecutor(max_workers=2) as workers:
        a, b = workers.submit(first), workers.submit(second)
        a.result(timeout=6)
        assert b.result(timeout=6)["collection"] == "complete"
    assert phases == ["B contended", "A saved", "A faulted", "B acquired"]
    history_path = args.state.with_name("formal-board-history.json")
    records = json.loads(history_path.read_bytes())["receipts"]
    assert {item["proof_raw"] for item in records} == {first_raw, second_raw}
    assert all(item["committed"] is True for item in records)
    pool = visual_pool_path(host)
    for clock, name in (("21:18:00", "B"), ("21:20:00", "C")):
        result = exported_visual_at(host, pool, clock)
        assert [row["name"] for row in result["board"]["rows"]] == [name]


def test_b26_full_proof_replaces_matching_legacy_summary(host):
    pool, page = archived_scan_before_formal_fallback(host)
    first = board("2026-12-01T21:15:00", page, [group("B", strength=50)]) | {
        "page_evidence": "fixture/original-header",
    }
    host.closeout("2026-12-02", first, completed_at="2026-12-01T21:16:00+08:00")
    original = pool.with_name("board-acquisition.json").read_text()
    history_path = pool.with_name("formal-board-history.json")
    history_path.unlink()
    host.closeout("2026-12-02", board(
        "2026-12-01T21:31:00", page, [group("D", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:32:00+08:00")
    host.closeout("2026-12-02", first, completed_at="2026-12-01T21:16:00+08:00")
    assert pool.with_name("board-acquisition.json").read_text() == original
    host.closeout("2026-12-02", board(
        "2026-12-01T21:41:00", page, [group("E", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:42:00+08:00")
    history = json.loads(history_path.read_bytes())
    recovered, = [record for record in history["receipts"]
                  if record["completed_at"] == "2026-12-01T21:16:00+08:00"]
    assert recovered.get("proof_raw") == original
    assert recovered["committed"] is True
    result = exported_visual_at(host, pool, "21:20:00")
    assert result["board"]["complete"] is True
    assert result["board_acquisition"]["page_evidence"] == "fixture/original-header"


@pytest.mark.parametrize(
    "extra", ["80", "95", "both"], ids=["first", "second", "mixed"],
)
def test_b26_combines_undisputed_fallback_sources(host, extra):
    page = start_hourly_candidate(host, "v1")
    expected = {}
    for strength in ("80", "95"):
        proof = formal_api_board(page, group("A", version="v1"), fallback_at="21:25:00")
        proof["tail_seen"] = False
        fallback = proof["fallback"]
        fallback["rows"][0]["strength"] = int(strength)
        fallback["source"] = f"fixture/api-{strength}"
        if extra == strength or extra == "both":
            name = "D" if extra == "both" and strength == "95" else "C"
            gap = proof["gaps"][0] | {"name": name}
            proof["header_count"] = 3
            proof["gaps"].append(gap)
            fallback["rows"].append(gap | {"strength": 0 if name == "C" else 85})
            expected[name] = (fallback["source"], fallback["rows"][-1], gap)
        host.closeout("2026-12-02", proof, completed_at="2026-12-01T21:26:00+08:00")
    result = exported_visual_at(host, visual_pool_path(host), "21:30:00")
    proof = result["board_acquisition"]
    assert proof["coverage"] == "partial" and proof["board_api_calls"] == 1
    assert proof["gaps"] == [record[2] for record in expected.values()]
    fallback = proof["fallback"]
    if extra == "both":
        assert fallback["rows"] == [
            row | {"source": source, "authorization": "fixture/free-approval"}
            for source, row, _ in expected.values()
        ]
    else:
        (source, row, _), = expected.values()
        assert fallback["source"] == source and fallback["rows"] == [row]


@pytest.mark.parametrize(
    ("closed_first", "closed_second"),
    [(True, True), (True, False), (False, False)],
    ids=["both-closed", "first-closed", "both-partial"],
)
def test_b26b_closed_api_roster_withholds_absent_fallback_class(
    host, closed_first, closed_second,
):
    page = start_hourly_candidate(host, "v1")
    first = formal_api_board(page, group("A", version="v1"), fallback_at="21:25:00")
    first["tail_seen"] = closed_first
    first["fallback"]["rows"][0]["strength"] = 80
    host.closeout("2026-12-02", first, completed_at="2026-12-01T21:26:00+08:00")

    second = formal_api_board(page, group("A", version="v1"), fallback_at="21:25:00")
    second.update(header_count=3, tail_seen=closed_second)
    second["fallback"]["rows"][0]["strength"] = 95
    zero_gap = {"name": "C", "row_date": "2026-12-01", "field": "strength"}
    second["gaps"].append(zero_gap)
    second["fallback"]["rows"].append(zero_gap | {"strength": 0})
    host.closeout("2026-12-02", second, completed_at="2026-12-01T21:26:00+08:00")
    result = exported_visual_at(host, visual_pool_path(host), "21:30:00")
    proof = result["board_acquisition"]
    assert proof["coverage"] == "partial" and proof["board_api_calls"] == 1
    if closed_first:
        assert "fallback" not in proof
    else:
        assert proof["gaps"] == [zero_gap]
        assert proof["fallback"]["rows"] == [zero_gap | {"strength": 0}]


def test_b26b_summary_migration_keys_include_completion_time(host):
    pool, page = archived_scan_before_formal_fallback(host)
    first = formal_api_board(page, group("B", strength=80), fallback_name="C")
    original_time = "2026-12-01T21:19:00+08:00"
    legacy_time = "2026-12-01T21:20:00+08:00"
    host.closeout("2026-12-02", first, completed_at=original_time)
    completion_path = pool.with_name("daily-completion.json")
    # Model an older writer saving the same proof at a different completion time.
    legacy = json.loads(completion_path.read_bytes()) | {"completed_at": legacy_time}
    completion_path.write_text(json.dumps(legacy))
    host.closeout("2026-12-02", board(
        "2026-12-01T21:31:00", page, [group("D", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:32:00+08:00")
    history_path = pool.with_name("formal-board-history.json")
    records = json.loads(history_path.read_bytes())["receipts"]
    same_proof = [item for item in records
                  if item["proof_sha256"] == legacy["acquisition"]["proof_sha256"]]
    assert [item["completed_at"] for item in same_proof] == [original_time, legacy_time]
    full, summary = same_proof
    assert full["committed"] is True and "proof_raw" in full
    assert summary["kind"] == "legacy_completion_summary"
    assert json.loads(summary["completion_raw"]) == legacy


@pytest.mark.parametrize("formal_strength", [80, 90], ids=["agrees", "conflicts"])
def test_b26b_same_version_tie_survives_unversioned_epoch_resolution(
    host, formal_strength,
):
    day = "2026-12-02"
    page = start_hourly_candidate(host)
    pool = visual_pool_path(host)
    launch = json.loads(pool.read_bytes())["launch"]
    at = "2026-12-01T21:03:00"
    assert host.skill("members", membership(
        "A", at, [member("X", strength=80)], class_version="v1",
    ))["complete"] is True
    resolved = board("2026-12-01T21:08:00", page, [group("A", version="v2")])
    host.closeout(day, resolved | {
        "page_evidence": "fixture/explicit-resolution",
    }, completed_at="2026-12-01T21:09:00+08:00")
    host.closeout(day, board("2026-12-01T21:13:00", page, [group("A")]) | {
        "page_evidence": "fixture/unversioned-receipt",
        "hourly_comparison_members": [membership(
            "A", at, [member("X", strength=formal_strength)], class_version="v1",
        ) | {
            "version_key": ["page", page], "page_timestamp": page, "report_date": day,
            "launch": launch, "slot": "2026-12-01T21:00:00+08:00",
            "row_date": "2026-12-01", "scope_continuous": True,
        }],
    }, completed_at="2026-12-01T21:15:00+08:00")

    host.tick("2026-12-01T22:00:00")
    host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v3")],
    ))
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X", strength=92), member("Y")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == (
        [
            {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
            {"instrument_id": "Y", "kind": "added"},
        ] if formal_strength == 80 else [
            {"instrument_id": "X", "kind": "current"},
            {"instrument_id": "Y", "kind": "current"},
        ]
    )


@pytest.mark.parametrize("earlier_parent", [False, True], ids=["dropped", "earlier"])
def test_b27_obsolete_formal_page_cannot_complete_member_scan(host, earlier_parent):
    day = "2026-12-02"
    old_page = "2026-12-01T20:30:00+08:00"
    new_page = "2026-12-01T21:19:00+08:00"
    if earlier_parent:
        assert start_hourly_candidate(host, "v1") == old_page
    else:
        host.tick("2026-12-01T16:00:00")
        host.skill("board", board(
            "2026-12-01T16:01:00", "2026-12-01T15:30+08:00", [group("基线")],
        ))
        host.tick("2026-12-01T21:00:00")
    current = board("2026-12-01T21:20:00", new_page, [group("A", version="v1")])
    host.closeout(
        day, current | {"page_evidence": "fixture/current-page"},
        completed_at="2026-12-01T21:21:00+08:00",
    )
    host.closeout(day, board(
        "2026-12-01T21:25:00", old_page, [group("A", version="v1")],
    ) | {
        "page_evidence": "fixture/obsolete-page",
        "hourly_comparison_members": [membership(
            "A", "2026-12-01T21:26:00", [member("F")], class_version="v1",
        )],
    }, completed_at="2026-12-01T21:27:00+08:00")
    result = exported_visual_at(host, visual_pool_path(host), "21:30:00")
    assert result["board_acquisition"]["page_time_iso"] == new_page
    assert result["board_acquisition"]["hourly_comparison_members"] == []
    assert not result["classes"].get("A", {}).get("complete", False)
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [{"instrument_id": "NEW", "kind": "current"}]


@pytest.mark.parametrize("strength", [80, 90], ids=["agrees", "disputes"])
def test_b27_export_unparented_comparison_only_disputes_hourly_facts(host, strength):
    day = "2026-12-02"
    page = start_hourly_candidate(host)
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", page, [group("A")],
    ))["candidates"] == ["A"]
    at = "2026-12-01T22:10:00"
    assert host.skill("members", membership(
        "A", at, [member("X", strength=80)], class_version="v1",
    ))["complete"] is True
    host.closeout(day, board(
        "2026-12-01T21:02:00", page, [group("A")],
    ) | {
        "page_evidence": "fixture/formal",
        "hourly_comparison_members": [membership(
            "A", at, [member("X", strength=strength), member("F", strength=85)],
            class_version="v1", complete=False,
        )],
    }, completed_at="2026-12-01T22:11:00+08:00")
    exported = exported_visual_at(host, visual_pool_path(host), "22:15:00")
    proof = exported["board_acquisition"]
    comparison, = proof["hourly_comparison_members"]
    facts = [(row["instrument_id"], row["strength"]) for row in comparison["members"]]
    assert facts == [("X", "80")]
    assert comparison["complete"] is (strength == 80)
    if strength == 90:
        assert comparison["roster_closed"] is True
    host.closeout(day, proof, completed_at="2026-12-01T22:16:00+08:00")
    host.tick("2026-12-01T23:00:00")
    assert host.skill("board", board(
        "2026-12-01T23:01:00", "2026-12-01T22:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T23:02:00",
        [member("X", strength=80), member("Y", strength=85)],
    ))
    assert scan["complete"] is True
    assert {"instrument_id": "Y", "kind": "added" if strength == 80 else "current"} in (
        scan["changes"]
    )


def test_b27_explicit_scan_keeps_page_key_across_receipt_round_trips(host):
    day = "2026-12-02"
    page = start_hourly_candidate(host)
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X", strength=80)], class_version="v1",
    ))["complete"] is True
    pool = visual_pool_path(host)
    proof = exported_visual_at(host, pool, "21:10:00")["board_acquisition"]
    original, = proof["hourly_comparison_members"]
    assert original["version_key"] == ["page", page]
    assert original["class_version"] == "v1" and original["complete"] is True
    host.closeout(day, proof, completed_at="2026-12-01T21:11:00+08:00")

    # Re-export from the formal receipt when only the archived board is available.
    archive = json.loads(pool.read_bytes())
    archive["member_observations"] = []
    pool.write_text(json.dumps(archive))
    for cutoff, finish in (("21:12:00", "21:13:00"), ("21:14:00", "21:15:00")):
        proof = exported_visual_at(host, pool, cutoff)["board_acquisition"]
        scan, = proof["hourly_comparison_members"]
        assert scan["version_key"] == ["page", page]
        assert scan["class_version"] == "v1" and scan["complete"] is True
        host.closeout(day, proof, completed_at=f"2026-12-01T{finish}+08:00")
    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X", strength=90), member("Y")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [
        {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
        {"instrument_id": "Y", "kind": "added"},
    ]


@pytest.mark.parametrize(
    "resolution", [None, "v2", "v3"], ids=["none", "kept", "third"],
)
def test_b27_only_formal_scope_can_resolve_earlier_version_tie(host, resolution):
    day = "2026-12-02"
    page = start_hourly_candidate(host)
    launch = json.loads(visual_pool_path(host).read_bytes())["launch"]
    at = "2026-12-01T21:03:00"
    assert host.skill("members", membership(
        "A", at, [member("X", strength=80)], class_version="v1",
    ))["complete"] is True
    if resolution:
        exact = board("2026-12-01T21:08:00", page, [group("A", version=resolution)])
        host.closeout(day, exact | {
            "page_evidence": "fixture/version-resolution",
        }, completed_at="2026-12-01T21:09:00+08:00")
    host.closeout(day, board("2026-12-01T21:13:00", page, [group("A")]) | {
        "page_evidence": "fixture/unversioned-owner",
        "hourly_comparison_members": [membership(
            "A", at, [member("X", strength=90)], class_version="v2",
        ) | {
            "version_key": ["page", page], "page_timestamp": page, "report_date": day,
            "launch": launch, "slot": "2026-12-01T21:00:00+08:00",
            "row_date": "2026-12-01", "scope_continuous": True,
        }],
    }, completed_at="2026-12-01T21:15:00+08:00")

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v4")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("X", strength=92), member("Y")],
    ))
    assert scan["complete"] is True
    if resolution == "v2":
        assert scan["changes"] == [
            {"instrument_id": "X", "kind": "changed", "fields": ["strength"]},
            {"instrument_id": "Y", "kind": "added"},
        ]
    else:
        assert scan["changes"] == [
            {"instrument_id": "X", "kind": "current"},
            {"instrument_id": "Y", "kind": "current"},
        ]


@pytest.mark.parametrize("reverse", [False, True], ids=["v1-first", "v2-first"])
def test_b27_fallback_merge_keeps_only_representative_version(host, reverse):
    day = "2026-12-02"
    page = start_hourly_candidate(host, "v1")
    receipts = []
    for version, strength, extra in (("v1", 95, "D"), ("v2", 80, "C")):
        proof = formal_api_board(page, group("A", version="v1"), fallback_at="21:25:00")
        proof.update(board_version=version, header_count=3, tail_seen=False)
        fallback = proof["fallback"]
        fallback.update(
            version=version, source=f"api/{version}", authorization=f"auth-{version}",
        )
        fallback["rows"][0]["strength"] = strength
        gap = proof["gaps"][0] | {"name": extra}
        proof["gaps"].append(gap)
        fallback["rows"].append(gap | {"strength": 95 if extra == "D" else 0})
        receipts.append(proof)
    for proof in reversed(receipts) if reverse else receipts:
        host.closeout(day, proof, completed_at="2026-12-01T21:26:00+08:00")
    pool = visual_pool_path(host)
    proof = exported_visual_at(host, pool, "21:30:00")["board_acquisition"]
    assert proof["coverage"] == "partial"
    fallback = proof["fallback"]
    assert proof["board_version"] == fallback["version"] == "v2"
    assert (fallback["source"], fallback["authorization"]) == ("api/v2", "auth-v2")
    gap = {"name": "C", "row_date": "2026-12-01", "field": "strength"}
    assert proof["gaps"] == [gap]
    assert fallback["rows"] == [gap | {"strength": 0}]

    host.closeout(day, proof, completed_at="2026-12-01T21:31:00+08:00")
    receipt = json.loads(pool.with_name("daily-completion.json").read_bytes())
    assert receipt["acquisition"]["method"] == "visual_api"
    assert [row["name"] for row in receipt["acquisition"]["rows"]] == ["A", "C"]


@pytest.mark.parametrize(
    "shared_source", [False, True], ids=["distinct-api", "distinct-auth"],
)
def test_b27_merges_compatible_partial_fallbacks_without_conflict(host, shared_source):
    day = "2026-12-02"
    page = start_hourly_candidate(host, "v1")
    source_d = "api/1" if shared_source else "api/2"
    for name, strength, source, calls in (("C", 0, "api/1", 1), ("D", 95, source_d, 2)):
        proof = formal_api_board(
            page, group("A", version="v1"), fallback_name=name, fallback_at="21:25:00",
        )
        proof.update(tail_seen=False, board_api_calls=calls)
        proof["fallback"].update(source=source, authorization=f"auth-{calls}")
        proof["fallback"]["rows"][0]["strength"] = strength
        host.closeout(day, proof, completed_at="2026-12-01T21:26:00+08:00")
    exported = exported_visual_at(host, visual_pool_path(host), "21:30:00")
    proof = exported["board_acquisition"]
    assert proof["coverage"] == "partial" and proof["board_api_calls"] == 2
    c = {"name": "C", "row_date": "2026-12-01", "field": "strength"}
    d = c | {"name": "D"}
    assert proof["gaps"] == [c, d]
    assert proof["fallback"]["rows"] == [
        c | {"strength": 0, "source": "api/1", "authorization": "auth-1"},
        d | {"strength": 95, "source": source_d, "authorization": "auth-2"},
    ]


@pytest.mark.parametrize("fallback", [False, True], ids=["direct-only", "also-delayed"])
def test_b27_delayed_fallback_cannot_undercut_both_closed_direct_pages(host, fallback):
    day = "2026-12-02"
    row_b = group("B", version="b1", strength=50)
    page = start_hourly_candidate(host, "v1", roster_extra=[row_b])
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X")],
    ))["complete"] is True
    if fallback:
        delayed = formal_api_board(
            page, group("A", version="v1"), fallback_name="C", fallback_at="21:25:00",
        )
        host.closeout(day, delayed, completed_at="2026-12-01T21:26:00+08:00")
    for minute in (18, 19):
        direct = board(
            "2026-12-01T21:25:00", f"2026-12-01T21:{minute}:00+08:00",
            [group("A", version="v1"), row_b],
        ) | {"page_evidence": "fixture/direct"}
        host.closeout(day, direct, completed_at="2026-12-01T21:26:00+08:00")
    result = exported_visual_at(host, visual_pool_path(host), "21:30:00")
    assert result["board"]["complete"] is False
    assert [row["name"] for row in result["board"]["rows"]] == ["A", "B"]
    assert result["classes"]["A"]["complete"] is True
    assert [row["instrument_id"] for row in result["classes"]["A"]["members"]] == ["X"]


def test_b27_agreeing_later_summary_preserves_applicable_member_parent(host):
    day = "2026-12-02"
    page = start_hourly_candidate(host, "v1")
    pool = visual_pool_path(host)
    assert host.skill("members", membership(
        "A", "2026-12-01T21:02:00", [member("X")],
    ))["complete"] is True
    host.closeout(day, board(
        "2026-12-01T21:15:00", page, [group("A", version="v1")],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:16:00+08:00")
    pool.with_name("formal-board-history.json").unlink()
    host.closeout(day, board(
        "2026-12-01T21:31:00", page, [group("D", strength=50)],
    ) | {"page_evidence": "fixture/formal"}, completed_at="2026-12-01T21:32:00+08:00")
    result = exported_visual_at(host, pool, "21:20:00")
    scan = result["classes"]["A"]
    assert scan["complete"] is True and scan["class_version"] == "v1"
    assert [row["instrument_id"] for row in scan["members"]] == ["X"]


@pytest.mark.parametrize(
    ("comparison", "prior_mode"), [(False, 0o644), (True, 0o644), (False, 0o600)],
    ids=["no-comparison", "with-comparison", "irrelevant-malformed-pool"],
)
def test_b27_members_fall_back_to_current_when_prior_pool_is_unreadable(
    host, comparison, prior_mode,
):
    day = "2026-12-02"
    page = start_hourly_candidate(host, "v1")
    proof = board("2026-12-01T21:01:30", page, [group("A", version="v1")]) | {
        "page_evidence": "fixture/prior-board",
    }
    if comparison:
        proof["hourly_comparison_members"] = [membership(
            "A", "2026-12-01T21:02:00", [member("OLD")], class_version="v1",
        )]
    host.closeout(day, proof, completed_at="2026-12-01T21:03:00+08:00")
    pool = visual_pool_path(host)
    previous = pool.parent.parent / "2026-12-01" / pool.name
    previous.parent.mkdir(mode=0o700, exist_ok=True)
    previous.write_text("malformed JSON")
    previous.chmod(prior_mode)

    host.tick("2026-12-01T22:00:00")
    assert host.skill("board", board(
        "2026-12-01T22:01:00", "2026-12-01T21:30+08:00", [group("A", version="v2")],
    ))["candidates"] == ["A"]
    scan = host.skill("members", membership(
        "A", "2026-12-01T22:02:00", [member("NEW")],
    ))
    assert scan["complete"] is True
    assert scan["changes"] == [{"instrument_id": "NEW", "kind": "current"}]
    assert json.loads(pool.read_bytes())["member_observations"][-1]["complete"] is True


def test_b27_serialized_closeout_reaps_abandoned_phase_one_records(host, monkeypatch):
    collection = load_collection_for_closeout_test()
    args = closeout_fixture_args(host, start_hourly_candidate(host, "v1"))
    base = json.loads(args.proof.read_bytes())
    original_save = collection.save_in_dir

    def interrupted(fd, filename, value):
        if filename == args.state.name:
            raise RuntimeError("phase one interruption")
        return original_save(fd, filename, value)

    history = args.state.with_name("formal-board-history.json")
    with monkeypatch.context() as fault:
        fault.setattr(collection, "save_in_dir", interrupted)
        for minute in (16, 17):
            args.proof.write_text(json.dumps(base | {
                "observed_at": f"2026-12-01T21:{minute}:00+08:00",
            }))
            with pytest.raises(RuntimeError, match="phase one interruption"):
                collection.closeout(args)
            assert not args.state.exists()
        before = json.loads(history.read_bytes())["receipts"]
        assert before[-1]["committed"] is False
    expected = []
    for minute in (18, 19):
        raw = json.dumps(base | {"observed_at": f"2026-12-01T21:{minute}:00+08:00"})
        args.proof.write_text(raw)
        assert collection.closeout(args)["collection"] == "complete"
        expected.append(raw)
    records = json.loads(history.read_bytes())["receipts"]
    assert [record["proof_raw"] for record in records] == expected
    assert all(record["committed"] is True and "attempt_id" not in record
               for record in records)
