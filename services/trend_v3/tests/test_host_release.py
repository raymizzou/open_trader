"""Exercise the release CLI against isolated homes and real Git snapshots."""

import fcntl
import hashlib
import json
import os
import plistlib
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "host/release.py"
TODAY = "2026-12-06"
NOW = TODAY + "T01:00:00+08:00"
OTHER_SHA = "a" * 40


def git(path, *args):
    return subprocess.check_output(
        ["git", "-C", str(path), *args],
        text=True,
        stderr=subprocess.PIPE,
    ).strip()


def put(path, content, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    path.chmod(mode)


def sop_text(snapshot, sha, python):
    return (
        f'service_dir="{snapshot}/services/trend_v3"\n'
        f'trend_python="{python}"\n'
        f'report_sha="{sha}"\n'
        f"raymizzou/open_trader@{sha}\n"
        f'运行 git -C "{snapshot}/" 并确认提交为 `{sha}`。\n'
    )


class Mini:
    def __init__(self, root):
        self.home = root.resolve() / "home"
        self.repo = root.resolve() / "repo"
        self.config = self.home / ".config/trend-animals"
        self.releases = self.config / "skill-releases"
        self.sop = self.config / "daily-report-sop.md"
        self.pin = self.config / "daily_release.py"
        self.plist = self.home / "Library/LaunchAgents/com.ray.trend507-daily.plist"
        self.state = self.config / "daily-state"
        self.bin = self.home / "bin"
        self.data = self.home / ".local/share/trend-animals"
        self.python = Path(sys.executable)
        self.sop_python = self.python.with_name("python3")
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "fixture@example.invalid")
        git(self.repo, "config", "user.name", "Fixture")
        self.service = self.repo / "services/trend_v3"
        put(self.service / "pyproject.toml", '[project]\nrequires-python = ">=3.12"\n')
        put(self.service / "src/trend_v3/__init__.py", "")
        self.old = self.commit("old release")
        self.snapshot(self.old)
        self.activate(self.old)
        self.schedule([str(self.python), str(self.config / "run-daily.py")])

    def commit(self, message):
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", message)
        sha = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "update-ref", "refs/remotes/origin/main", sha)
        return sha

    def snapshot(self, sha):
        git(self.repo, "worktree", "add", "--detach", str(self.releases / sha), sha)

    def activate(self, sha):
        snapshot = self.releases / sha
        put(
            self.pin,
            "from pathlib import Path\n"
            f"PIN = {sha!r}\n"
            f"SERVICE_ROOT = Path({str(snapshot / 'services/trend_v3')!r})\n"
            "SPACE_ID = 'sp123'\n",
        )
        put(self.sop, sop_text(snapshot, sha, self.sop_python))

    def schedule(self, argv):
        put(
            self.plist,
            plistlib.dumps(
                {
                    "Label": "com.ray.trend507-daily",
                    "ProgramArguments": argv,
                    "StartCalendarInterval": {"Hour": 8, "Minute": 30},
                }
            ),
        )

    def run(self, *args, expected=0, now=NOW):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(SCRIPT),
                "--home",
                str(self.home),
                "--now",
                now,
                *args,
                "--repo",
                str(self.repo),
            ],
            capture_output=True,
            text=True,
            env={
                **os.environ,
                "HOME": str(self.home),
                "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
            },
            timeout=20,
        )
        assert result.returncode == expected, (result.stdout, result.stderr)
        if expected:
            assert result.stderr.strip()
        return json.loads(result.stdout)


@pytest.fixture
def mini(tmp_path):
    return Mini(tmp_path)


def test_status_and_verify_check_all_sop_pins_and_actual_interpreters(mini):
    sha = mini.old
    snapshot = mini.releases / sha
    module = str(snapshot / "services/trend_v3/src/trend_v3/__init__.py")
    status = mini.run("status")
    assert status["active_release"] == {
        "PIN": sha,
        "SERVICE_ROOT": str(snapshot / "services/trend_v3"),
        "SPACE_ID": "sp123",
    }
    assert status["sop"]["bindings"] == {
        "snapshot_paths": [sha],
        "report_sha": [sha],
        "evidence_source": [sha],
        "git_verify": [sha],
    }
    assert status["sop"]["matches_pin"] is True
    assert status["sop"]["trend_python"] == str(mini.sop_python)
    assert status["launchd"]["interpreter"] == str(mini.python)
    assert status["launchd"]["StartCalendarInterval"] == {"Hour": 8, "Minute": 30}
    assert status["in_flight"] == {"blocked": False, "reasons": []}
    assert status["snapshots"][0]["protected"] is True
    verified = mini.run("verify", sha)
    assert {
        item["interpreter"]: item["module"] for item in verified["interpreters"]
    } == {
        str(mini.python): module,
        str(mini.sop_python): module,
    }

    original = mini.sop.read_text()
    for needle in (f'report_sha="{sha}"', f"提交为 `{sha}`"):
        put(mini.sop, original.replace(needle, needle.replace(sha, OTHER_SHA)))
        failed = mini.run("verify", sha, "--replaced-sha", OTHER_SHA, expected=2)
        assert any("SOP" in failure for failure in failed["failures"])
        assert any("replaced SHA" in failure for failure in failed["failures"])

    put(
        mini.service / "pyproject.toml",
        '[project]\nrequires-python = ">=3.12"\n'
        'dependencies = ["no-such-trend-v3-fixture-dependency"]\n',
    )
    missing = mini.commit("declare an unavailable distribution")
    mini.snapshot(missing)
    mini.activate(missing)
    failed = mini.run("verify", missing, expected=2)
    assert any(
        "no-such-trend-v3-fixture-dependency" in failure
        for failure in failed["failures"]
    )


@pytest.mark.parametrize("sha_before_command", [True, False])
def test_verify_accepts_sop_sha_on_either_side_of_git_c(mini, sha_before_command):
    original = mini.sop.read_text()
    snapshot = mini.releases / mini.old
    for binding in (mini.old, OTHER_SHA):
        if sha_before_command:
            line = (
                f"用于 Git 核验的检出目录是 {mini.repo}，"
                f"指定的完整提交为 `{binding}`，用 `git -C` 从这个提交取内容"
            )
        else:
            line = f'运行 git -C "{snapshot}/" 并确认提交为 `{binding}`。'
        put(mini.sop, original.rsplit("\n", 2)[0] + f"\n{line}\n")
        sop = mini.run("status")["sop"]
        assert sop["bindings"]["git_verify"] == [binding]
        assert sop["matches_pin"] is (binding == mini.old)
        if binding == mini.old:
            assert mini.run("verify", mini.old)["sha"] == mini.old
        else:
            failure = mini.run("verify", mini.old, expected=2)
            assert any("git_verify" in message for message in failure["failures"])


def ci_fixture(mini, target, *, conclusion="success", app_id=15368):
    run = {
        "id": 10,
        "head_sha": target,
        "head_branch": "main",
        "event": "push",
        "created_at": "2026-12-06T00:00:00Z",
        "run_attempt": 1,
        "check_suite_id": 20,
        "status": "completed",
        "conclusion": conclusion,
        "path": ".github/workflows/ci.yml",
    }
    api = "https://api.github.com/repos/raymizzou/open_trader"
    responses = {
        "git/ref/heads/main": {
            "ref": "refs/heads/main",
            "object": {"sha": OTHER_SHA},
        },
        f"compare/{target}...{OTHER_SHA}": {
            "status": "ahead",
            "merge_base_commit": {"sha": target},
        },
        f"actions/workflows/ci.yml/runs?branch=main&head_sha={target}&per_page=100": [
            {"workflow_runs": [run]},
        ],
        "actions/runs/10": run,
        "actions/runs/10/attempts/1/jobs?per_page=100": [
            {
                "jobs": [
                    {
                        "name": "required",
                        "run_id": 10,
                        "head_sha": target,
                        "status": "completed",
                        "conclusion": conclusion,
                        "check_run_url": api + "/check-runs/30",
                    }
                ]
            }
        ],
        "check-suites/20/check-runs?filter=latest&per_page=100": [
            {
                "check_runs": [
                    {
                        "id": 30,
                        "name": "required",
                        "head_sha": target,
                        "status": "completed",
                        "conclusion": conclusion,
                        "app": {"id": app_id},
                        "check_suite": {"id": 20},
                    }
                ]
            }
        ],
    }
    put(
        mini.bin / "gh",
        f"#!{sys.executable}\nimport json, sys\n"
        "assert sys.argv[1] == 'api'\n"
        f"responses = {responses!r}\n"
        'print(json.dumps(responses[sys.argv[-1].removeprefix("repos/raymizzou/open_trader/")]))\n',
        mode=0o700,
    )


def assert_tree(directory):
    return {
        path.relative_to(directory).as_posix(): (
            path.stat().st_mtime_ns,
            path.stat().st_mode,
            path.read_bytes() if path.is_file() else None,
        )
        for path in directory.rglob("*")
    }


def test_switch_dry_run_ci_gate_and_atomic_pin_switch_without_launchd(mini):
    put(mini.service / "src/trend_v3/__init__.py", 'VERSION = "new"\n')
    target = mini.commit("new release")
    old_sop = mini.sop.read_bytes()
    old_pin = mini.pin.read_bytes()
    old_plist = mini.plist.read_bytes()
    ci_fixture(mini, target)
    initial = assert_tree(mini.config)
    dry_run = mini.run("switch", target)
    assert dry_run["applied"] is False
    assert dry_run["dry_run"] is True
    assert dry_run["sop_replacements_count"] == old_sop.count(mini.old.encode())
    assert dry_run["host_sync"] is False
    assert dry_run["launchd_reload"] is False
    assert assert_tree(mini.config) == initial

    ci_fixture(mini, target, conclusion="failure")
    failure = mini.run("switch", target, "--apply", expected=2)
    assert "CI" in failure["error"]
    assert assert_tree(mini.config) == initial

    ci_fixture(mini, target, app_id=1)
    failure = mini.run("switch", target, "--apply", expected=2)
    assert "CI required check" in failure["error"]
    assert assert_tree(mini.config) == initial

    ci_fixture(mini, target)
    receipt = mini.run("switch", target, "--apply")
    assert receipt["applied"] is True
    assert receipt["launchd_reload"] is False
    backup = Path(receipt["backup_dir"])
    manifest = json.loads((backup / "backup-manifest.json").read_bytes())
    assert (manifest["previous_pin"], manifest["target_sha"]) == (mini.old, target)
    for path, raw in ((mini.pin, old_pin), (mini.sop, old_sop)):
        relative = path.relative_to(mini.home)
        assert (backup / relative).read_bytes() == raw
        assert manifest["files"][str(relative)]["mode"] == 0o600
    assert mini.sop.read_bytes() == old_sop.replace(mini.old.encode(), target.encode())
    assert mini.plist.read_bytes() == old_plist
    snapshot = mini.releases / target
    assert git(snapshot, "rev-parse", "HEAD") == target
    assert git(snapshot, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
    assert git(snapshot, "status", "--porcelain") == ""
    assert mini.run("verify", target, "--replaced-sha", mini.old)["sha"] == target


def test_switch_blocks_on_in_flight_work_and_corrupt_state(mini):
    put(mini.service / "src/trend_v3/__init__.py", 'VERSION = "next"\n')
    target = mini.commit("candidate release")
    ci_fixture(mini, target)
    old_pin = mini.pin.read_bytes()
    old_sop = mini.sop.read_bytes()

    def assert_blocked(reason):
        failure = mini.run("switch", target, "--apply", expected=2)
        assert failure["in_flight"]["blocked"] is True
        assert any(reason in item for item in failure["in_flight"]["reasons"])
        assert mini.pin.read_bytes() == old_pin
        assert mini.sop.read_bytes() == old_sop
        assert not (mini.releases / target).exists()

    for name, raw in (
        ("upload.json", '{"uploaded": false}'),
        ("companion.json", '{"status": "waiting"}'),
        ("paper-handoff.json", '{"status": "pending"}'),
        ("upload.json", "{"),
    ):
        path = mini.state / f"{TODAY}.{name}"
        put(path, raw)
        assert_blocked(name)
        path.unlink()

    lock = mini.state / f"{TODAY}.host.lock"
    put(lock, "")
    with lock.open("rb") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert_blocked("host.lock")

    db = paper_fixture(mini)
    paper_attempt(
        db,
        "2026-12-05",
        "unknown",
        [{"item": "order", "closes_at": "2026-12-05T16:00:00-05:00"}],
    )
    previous = assert_tree(mini.data)
    assert_blocked("2026-12-05 paper attempt token pending until")
    assert assert_tree(mini.data) == previous

    with sqlite3.connect(db) as connection:
        connection.execute("UPDATE attempts SET state = 'settled'")
    connection.close()
    assert mini.run("status")["in_flight"] == {"blocked": False, "reasons": []}


@pytest.mark.parametrize("hour", ["15", "17"])
def test_tomorrow_upload_blocks_switch_and_delivery_reference_protects_prune(
    mini, hour
):
    tomorrow = "2026-12-07"
    now = f"{TODAY}T{hour}:00:00+08:00"
    put(mini.service / "src/trend_v3/__init__.py", 'VERSION = "next"\n')
    target = mini.commit("evening candidate")
    mini.snapshot(target)
    ci_fixture(mini, target)
    before = mini.pin.read_bytes(), mini.sop.read_bytes()

    verified_report(mini, tomorrow, "v01", mini.old)
    evidence_gate = mini.run("status", now=now)["in_flight"]
    assert any(
        f"{tomorrow}/v01 is verified" in reason for reason in evidence_gate["reasons"]
    )

    put(mini.state / f"{tomorrow}.upload.json", '{"uploaded": false}')
    put(mini.state / f"{tomorrow}.deliveries.json", json.dumps({"release": target}))

    blocked = mini.run("switch", target, "--apply", now=now, expected=2)
    assert any(
        f"{tomorrow}.upload.json" in reason
        for reason in blocked["in_flight"]["reasons"]
    )
    assert (mini.pin.read_bytes(), mini.sop.read_bytes()) == before

    result = mini.run("prune", "--keep", "1", "--apply", now=now)
    snapshot = next(row for row in result["snapshots"] if row["sha"] == target)
    assert "daily_state_reference" in snapshot["protect_reasons"]
    assert result["pruned"] == []
    assert (mini.releases / target).is_dir()


def test_yesterday_unfinished_uploads_require_proven_settled_prior_release(mini):
    yesterday = "2026-12-05"
    put(mini.service / "src/trend_v3/__init__.py", 'VERSION = "next"\n')
    target = mini.commit("candidate after rollover")
    ci_fixture(mini, target)
    put(mini.state / f"{yesterday}.upload.json", '{"uploaded": false}')
    put(mini.state / f"{yesterday}.host-status.json", '{"status": "pending"}')
    before = mini.pin.read_bytes(), mini.sop.read_bytes()

    def verified(revision, commit):
        verified_report(mini, yesterday, revision, commit)

    def assert_blocked():
        result = mini.run("switch", target, "--apply", expected=2)
        assert any(
            f"{yesterday}.upload.json indicates unfinished work" == reason
            for reason in result["in_flight"]["reasons"]
        )
        assert (mini.pin.read_bytes(), mini.sop.read_bytes()) == before
        assert not (mini.releases / target).exists()

    assert_blocked()
    verified("v01", mini.old)
    verified("v02", OTHER_SHA)
    assert_blocked()
    verified("v01", "unverified-commit")
    assert_blocked()
    verified("v01", OTHER_SHA)

    for suffix, state in (
        ("deliveries.json", json.dumps({"history": [{"release": mini.old}]})),
        ("deliveries.json", "{"),
        ("paper-handoff.json", json.dumps({"status": "displayed", "sha": mini.old})),
        ("companion.json", '{"status": "waiting"}'),
    ):
        path = mini.state / f"{yesterday}.{suffix}"
        put(path, state)
        assert_blocked()
        path.unlink()

    state_before = assert_tree(mini.state)
    receipt = mini.run("switch", target, "--apply")
    assert receipt["applied"] is True
    assert receipt["verification"]["active_release"]["PIN"] == target
    assert {
        name: version
        for name, version in assert_tree(mini.state).items()
        if name in state_before
    } == state_before


HOST_SOURCES = (
    "run-daily.py",
    "daily_sync.py",
    "daily_host.py",
    "daily_paper.py",
    "daily_handoff.py",
)


def host_target(mini):
    for name in HOST_SOURCES:
        source = f"# new {name}\n"
        if name == "run-daily.py":
            source = f"#!{mini.python}\nfrom daily_release import SPACE_ID\n" + source
        put(mini.service / "host" / name, source)
    put(
        mini.config / "run-daily.py",
        f"#!{mini.python}\nfrom daily_release import SPACE_ID\n",
        0o700,
    )
    put(mini.config / "daily_host.py", "# old daily_host.py\n")
    target = mini.commit("new host sources")
    ci_fixture(mini, target)
    return target


def fake_launchctl(mini, *, fail_once=False, wrong=None):
    calls = mini.home / "launchctl.calls"
    script = r"""
import json
import plistlib
import sys
from pathlib import Path

state_file, calls, plist = map(Path, sys.argv[1:4])
fail_once = sys.argv[4] == "True"
wrong = sys.argv[5]
command, address, *extra = sys.argv[6:]
service = address if command != "bootstrap" else address + "/com.ray.trend507-daily"

with calls.open("a") as log:
    log.write(" ".join(sys.argv[6:]) + "\n")

def installed():
    return {
        "path": str(plist), "info": plistlib.loads(plist.read_bytes()), "new": False,
    }

state = json.loads(state_file.read_text()) if state_file.exists() else installed()
if command == "bootout":
    assert state is not None
    state_file.write_text("null")
elif command == "bootstrap":
    assert state is None and extra == [str(plist)]
    marker = state_file.with_suffix(".failed")
    if fail_once and not marker.exists():
        marker.touch()
        print("fixture bootstrap failed", file=sys.stderr)
        sys.exit(17)
    state_file.write_text(json.dumps(installed() | {"new": True}))
else:
    assert command == "print"
    if state is None:
        print('Could not find service "com.ray.trend507-daily"', file=sys.stderr)
        sys.exit(113)
    info = state["info"]
    damage = wrong if state["new"] else ""
    location = "/foreign.plist" if damage == "path" else state["path"]
    args = ["/wrong"] if damage == "argv" else info["ProgramArguments"]
    calendars = info.get("StartCalendarInterval", [])
    interval = 120 if damage == "interval" else info.get("StartInterval")
    print(f"{service} = {{\n    path = {location}\n    arguments = {{")
    for arg in args:
        print(f"        {arg}")
    print("    }\n    event triggers = {")
    for entry in [calendars] if isinstance(calendars, dict) else calendars:
        print("        trigger => {")
        print("            stream = com.apple.launchd.calendarinterval")
        print("            descriptor = {")
        for key, value in entry.items():
            print(f'                "{key}" => {5 if damage == "calendar" else value}')
        print("            }\n        }")
    print("    }")
    if interval is not None:
        print(f"    run interval = {interval} seconds")
    print("}")
"""
    state = mini.home / "launchctl.state"
    inputs = [str(state), str(calls), str(mini.plist), str(fail_once), wrong or ""]
    setup = f"#!{sys.executable}\nimport sys\nsys.argv[1:1] = {inputs!r}\n"
    put(mini.bin / "launchctl", setup + script, 0o700)
    return calls


def test_switch_with_sync_host_uses_prepare_and_guards_launchd_reload(mini):
    target = host_target(mini)
    calls = fake_launchctl(mini)
    mini.schedule([str(mini.config / "run-daily.py")])
    before = mini.plist.read_bytes()
    prior_host = (mini.config / "daily_host.py").read_bytes()

    failure = mini.run("switch", target, "--reload-launchd", expected=2)
    assert "--with-schedule" in failure["error"]
    assert not (mini.releases / target).exists()

    receipt = mini.run("switch", target, "--apply", "--sync-host")
    assert receipt["host_sync"] is True
    backup = Path(receipt["backup_dir"])
    manifest = json.loads((backup / "backup-manifest.json").read_bytes())
    host = mini.config / "daily_host.py"
    host_key = str(host.relative_to(mini.home))
    assert host.read_bytes() == b"# new daily_host.py\n"
    assert (backup / host_key).read_bytes() == prior_host
    assert (
        manifest["files"][host_key]["sha256"] == hashlib.sha256(prior_host).hexdigest()
    )
    assert manifest["files"][".config/trend-animals/daily_handoff.py"] == {
        "absent": True
    }
    assert mini.plist.read_bytes() == before
    assert not calls.exists()

    receipt = mini.run(
        "switch",
        target,
        "--apply",
        "--sync-host",
        "--with-schedule",
        "--reload-launchd",
    )
    assert receipt["launchd_reload"] is True
    plist = plistlib.loads(mini.plist.read_bytes())
    assert plist["StartCalendarInterval"] == [{"Minute": 0}]
    commands = [line.split()[0] for line in calls.read_text().splitlines()]
    assert commands.count("bootout") == commands.count("bootstrap") == 1
    assert commands[-1] == "print"


def test_rollback_restores_backup_blocks_in_flight_and_removes_absent_files(
    mini, tmp_path
):
    pin = mini.pin.read_bytes()
    sop = mini.sop.read_bytes()
    target = host_target(mini)
    calls = fake_launchctl(mini)
    receipt = mini.run("switch", target, "--apply", "--sync-host")
    backup = Path(receipt["backup_dir"])
    new_file = mini.config / "daily_handoff.py"
    installed = assert_tree(mini.config)

    planned = mini.run("rollback", str(backup))
    assert planned["dry_run"] is True
    assert assert_tree(mini.config) == installed

    uploading = mini.state / f"{TODAY}.upload.json"
    put(uploading, '{"uploaded": false}')
    failure = mini.run("rollback", str(backup), "--apply", expected=2)
    assert any("upload.json" in reason for reason in failure["in_flight"]["reasons"])
    assert new_file.is_file()
    uploading.unlink()

    copy = backup / mini.sop.relative_to(mini.home)
    put(copy, sop + b"# tampered\n")
    failure = mini.run("rollback", str(backup), "--apply", expected=2)
    assert "digest" in failure["error"]
    assert mini.old.encode() not in mini.pin.read_bytes()
    put(copy, sop)

    incompatible_root = tmp_path / "incompatible"
    incompatible_root.mkdir()
    incompatible = Mini(incompatible_root)
    put(
        incompatible.service / "pyproject.toml",
        '[project]\nrequires-python = ">=99.0"\n',
    )
    previous = incompatible.commit("old release with unsupported Python minimum")
    incompatible.snapshot(previous)
    incompatible.activate(previous)
    put(
        incompatible.service / "pyproject.toml",
        '[project]\nrequires-python = ">=3.12"\n',
    )
    newer = host_target(incompatible)
    receipt = incompatible.run("switch", newer, "--apply", "--sync-host")
    rejected = incompatible.run(
        "rollback", receipt["backup_dir"], "--apply", expected=2
    )
    assert any("requires-python" in failure for failure in rejected["failures"])
    assert newer.encode() in incompatible.pin.read_bytes()
    assert (incompatible.config / "daily_handoff.py").is_file()

    receipt = mini.run("rollback", str(backup), "--apply", "--reload-launchd")
    assert receipt["launchd_reload"] is False
    assert receipt["applied"] is True
    assert receipt["sha"] == mini.old
    assert mini.pin.read_bytes() == pin
    assert mini.sop.read_bytes() == sop
    assert not new_file.exists()
    assert not calls.exists()
    assert mini.run("verify", mini.old, "--replaced-sha", target)["sha"] == mini.old


def test_prune_protects_recent_active_open_and_closed_kelly_snapshots_fail_closed(mini):
    snapshots = [mini.old]
    for index in range(2, 7):
        put(mini.service / "src/trend_v3/__init__.py", f"VERSION = {index}\n")
        sha = mini.commit(f"release {index}")
        mini.snapshot(sha)
        snapshots.append(sha)
    active, recent_first, recent_second, closed, dirty, clean = snapshots
    put(mini.releases / dirty / "untracked.txt", "retain this file")
    for index, sha in enumerate(snapshots):
        os.utime(mini.releases / sha, (1000 - index, 1000 - index))

    db = paper_fixture(mini)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "INSERT INTO position_history VALUES (?, ?, ?)",
            (
                "closed-stock",
                "2026-11-20T12:00:00+08:00",
                json.dumps(
                    {
                        "status": "closed",
                        "quantity": "0",
                        "origin": {"report": "2026-11-18/v02/opening-digest"},
                    }
                ),
            ),
        )
    connection.close()
    db.chmod(0o600)
    verification = verified_report(mini, "2026-11-18", "v02", closed)
    proof = verification.read_bytes()
    names = set(snapshots)

    dry_run = mini.run("prune", "--keep", "3")
    result = {row["sha"]: row for row in dry_run["snapshots"]}
    assert set(result) == names
    assert dry_run["pruned"] == []
    assert {sha for sha, row in result.items() if row["eligible_for_prune"]} == {clean}
    for sha in (active, recent_first, recent_second):
        assert "recent_keep" in result[sha]["protect_reasons"]
    assert "paper_and_kelly_opening_reference" in result[closed]["protect_reasons"]
    assert "dirty_or_unverified_worktree" in result[dirty]["protect_reasons"]
    assert {path.name for path in mini.releases.iterdir()} == names

    verification.unlink()
    failure = mini.run("prune", "--keep", "3", "--apply", expected=2)
    assert "report-verification.json" in failure["error"]
    assert {path.name for path in mini.releases.iterdir()} == names
    put(verification, proof)

    original = db.read_bytes()
    put(db, "not SQLite")
    failure = mini.run("prune", "--keep", "3", "--apply", expected=2)
    assert "state.sqlite3" in failure["error"]
    assert {path.name for path in mini.releases.iterdir()} == names
    put(db, original)

    receipt = mini.run("prune", "--keep", "3", "--apply")
    assert receipt["pruned"] == [clean]
    assert {path.name for path in mini.releases.iterdir()} == names - {clean}
    assert str(mini.releases / clean) not in git(
        mini.repo, "worktree", "list", "--porcelain"
    )


def candidate(mini, message="candidate release"):
    put(mini.service / "src/trend_v3/__init__.py", f"# {message}\n")
    target = mini.commit(message)
    ci_fixture(mini, target)
    return target


def verified_report(mini, day, revision, pin, *, digest="b" * 64):
    file = mini.data / "reports/_evidence" / day / revision / "report-verification.json"
    put(
        file,
        json.dumps(
            {
                "report_date": day,
                "revision": revision,
                "status": "reader_verified",
                "source": {"commit": pin},
                "report_sha256": digest,
                "checks": {
                    name: True
                    for name in (
                        "template",
                        "privacy",
                        "allowlist",
                        "evidence_consistency",
                    )
                },
            }
        ),
    )
    return file


def launch_fixture(mini, day, pin):
    argv = ["codex", str(mini.releases / pin / "services/trend_v3")]
    launch = {
        "day": day,
        "name": f"trend507-{day}",
        "home": str(mini.home),
        "root": str(mini.data),
        "launch": "a" * 32,
        "terminal": "t19",
        "created_ms": 42,
        "argv": argv,
        "tab": "tb1",
        "space": "sp1",
    }
    put(mini.state / f"{day}.launch.json", json.dumps(launch))
    return launch


def fake_terminal(mini, launch, state):
    info = {
        "state": "live",
        "created_ms": launch["created_ms"],
        "cwd": launch["root"],
        "argv": launch["argv"],
        "labels": {"herdr.tab": launch["tab"], "herdr.space": launch["space"]},
        "status": {"app": "codex", "state": state},
        "foreground": {"name": "codex", "cwd": launch["root"], "pid": 42},
    }
    body = (
        'print(\'{"error":{"kind":"not_found"}}\', file=sys.stderr)\nsys.exit(3)\n'
        if state is None
        else f"print(json.dumps({info!r}))\n"
    )
    put(
        mini.home / ".local/bin/hc",
        f"#!{sys.executable}\nimport json, sys\n"
        f'assert sys.argv[1:] == ["get", {launch["terminal"]!r}, "--json"]\n' + body,
        0o700,
    )


def uploaded_edition(mini, day, pin, launch, *, revision="v02"):
    verified_report(mini, day, revision, pin)
    put(
        mini.state / f"{day}.upload.json",
        json.dumps(
            {
                "day": day,
                "revision": revision,
                "release": pin,
                "sha256": "b" * 64,
                "source_sha256": "b" * 64,
                "launch": launch,
                "uploaded": True,
            }
        ),
    )
    put(
        mini.state / f"{day}.host-status.json",
        json.dumps(
            {
                "day": day,
                "launch": launch,
                "status": "uploaded",
            }
        ),
    )


@pytest.mark.parametrize("day", [TODAY, "2026-12-07"])
def test_original_launch_blocks_mutation_until_matching_completion(mini, day):
    now = f"{TODAY}T17:00:00+08:00"
    current = candidate(mini)
    first = mini.run("switch", current, "--apply")["backup_dir"]
    next_sha = candidate(mini, "next release")
    launch = launch_fixture(mini, day, current)
    fake_terminal(mini, launch, "idle" if day == TODAY else "working")
    before = assert_tree(mini.config)
    for command in (("switch", next_sha), ("rollback", first)):
        failed = mini.run(*command, "--apply", now=now, expected=2)
        assert any(
            day in reason and "launch" in reason or "original tab" in reason
            for reason in failed["in_flight"]["reasons"]
        )
        assert assert_tree(mini.config) == before

    uploaded_edition(mini, day, current, launch["launch"])
    fake_terminal(mini, launch, "working")
    result = mini.run("switch", next_sha, "--apply", now=now, expected=2)
    assert any(
        "original tab t19 is active" in reason
        for reason in result["in_flight"]["reasons"]
    )
    fake_terminal(mini, launch, "done" if day == TODAY else None)
    assert mini.run("switch", next_sha, "--apply", now=now)["applied"]


def test_attempted_dispatch_without_launch_receipt_blocks_switch(mini):
    target = candidate(mini)
    marker = mini.data / ".dispatch" / f"trend507-{TODAY}.attempted"
    put(marker, "")
    failed = mini.run("switch", target, "--apply", expected=2)
    assert (
        f"{TODAY} dispatch was attempted without a launch receipt"
        in (failed["in_flight"]["reasons"])
    )
    assert not (mini.releases / target).exists()


def release_entry(mini, monkeypatch, capsys, *args, expected=0):
    import runpy

    monkeypatch.setenv("HOME", str(mini.home))
    monkeypatch.setenv("PATH", str(mini.bin) + os.pathsep + os.environ["PATH"])
    main = runpy.run_path(str(SCRIPT))["main"]
    rc = main(["--home", str(mini.home), "--repo", str(mini.repo), "--now", NOW, *args])
    output = capsys.readouterr()
    assert rc == expected, output
    return json.loads(output.out)


def assert_external_lock_holder(paths):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            """
import fcntl
import sys
from pathlib import Path
for path in sys.argv[1:]:
    with Path(path).open("rb") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            continue
        raise SystemExit(f"lock is free: {path}")
""",
            *map(str, paths),
        ],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("action", ["switch", "rollback"])
def test_apply_holds_host_locks_at_installed_file_boundary(
    mini, monkeypatch, capsys, action
):
    target = candidate(mini)
    if action == "rollback":
        backup = mini.run("switch", target, "--apply")["backup_dir"]
        args = ("rollback", backup)
    else:
        args = ("switch", target)
    locks = [
        mini.state / "hourly.lock",
        mini.state / f"{TODAY}.sync.lock",
        mini.state / f"{TODAY}.host.lock",
        mini.data / ".dispatch" / f"trend507-{TODAY}.lock",
    ]
    for lock in locks:
        if not lock.exists():
            put(lock, "")
    replace = os.replace
    observed = []

    def probe(source, destination, *args, **kwargs):
        if Path(destination) == mini.pin:
            assert_external_lock_holder(locks)
            observed.append(destination)
        return replace(source, destination, *args, **kwargs)

    monkeypatch.setattr(os, "replace", probe)
    assert release_entry(mini, monkeypatch, capsys, *args, "--apply")["applied"]
    assert len(observed) == 1
    for lock in locks:
        with lock.open("rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.parametrize("insert_reference", [False, True])
def test_prune_holds_host_locks_and_rechecks_ledger(
    mini, monkeypatch, capsys, insert_reference
):
    sha = candidate(mini)
    mini.snapshot(sha)
    snapshot = mini.releases / sha
    paper = mini.data / "reports/_evidence/.paper-entry"
    paper.mkdir(mode=0o700, parents=True)
    locks = [
        mini.state / "hourly.lock",
        mini.state / f"{TODAY}.sync.lock",
        paper / "display.lock",
    ]
    for lock in locks:
        put(lock, "")
    manual = mini.data / "manual-paper/trades.sqlite3"
    manual.parent.mkdir(mode=0o700)
    run = subprocess.run
    status_reads = 0

    def boundary(argv, *args, **kwargs):
        nonlocal status_reads
        if argv[:4] == ["git", "-C", str(snapshot), "status"]:
            status_reads += 1
            if insert_reference and status_reads == 2:
                assert_external_lock_holder(locks)
                manual_event(mini, sha)
        if argv[:5] == ["git", "-C", str(mini.repo), "worktree", "remove"]:
            assert_external_lock_holder(locks)
            assert not insert_reference, "referenced worktree reached removal"
        return run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", boundary)
    result = release_entry(
        mini,
        monkeypatch,
        capsys,
        "prune",
        "--keep",
        "1",
        "--apply",
        expected=2 if insert_reference else 0,
    )
    assert snapshot.exists() is insert_reference
    assert result["pruned"] == ([] if insert_reference else [sha])


def test_producer_pending_manual_delivery_blocks_until_durable_ack(mini, monkeypatch):
    from datetime import datetime

    from test_manual_trade import D, edition, record, trade
    from test_paper_entry import synthetic_delivery_host

    put(mini.repo / "纪律.md", "# 趋势交易纪律 v1 合成\n")
    current = candidate(mini)
    backup = mini.run("switch", current, "--apply")["backup_dir"]
    target = candidate(mini, "next release")
    event = record(mini.home, trade(), now="2026-11-03T08:40:00+08:00")["event_id"]
    edition(mini.home, D, release=current)
    cloud = mini.home / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
    cloud.mkdir(parents=True)
    launch = "a" * 32
    now = datetime.fromisoformat(D + "T10:00:00+08:00")
    with synthetic_delivery_host(monkeypatch) as host:
        sync = sys.modules["daily_sync"]
        paper = sys.modules["daily_paper"]
        for module in (host, sync, paper):
            monkeypatch.setattr(module, "PIN", current)

        def metadata(_):
            return dict(
                safe=True,
                icloud=True,
                shared=True,
                owner="fixture",
                role="participant",
                permission="read-write",
                uploaded=True,
                uploading=False,
                upload_error=False,
            )

        monkeypatch.setattr(host, "metadata", metadata)
        monkeypatch.setattr(sync, "metadata", metadata)
        confirm = paper.confirm_delivery

        def fail_delivery(*args):
            raise sqlite3.OperationalError("fixture cannot commit delivery")

        monkeypatch.setattr(paper, "confirm_delivery", fail_delivery)
        result = host.host_sync_once(
            mini.home, D, launch, now.timestamp(), manual_only=True
        )
        assert result["uploaded"] and result["manual_delivery"] == "pending"
        persisted = json.loads((mini.state / f"{D}.upload.json").read_bytes())
        assert persisted["uploaded"] is True and "manual_delivery" not in persisted
        manifest = mini.data / "reports/_evidence" / D / "v01/paper-display.json"
        assert event in json.loads(manifest.read_bytes())["manual_events"]

        for command in (("switch", target), ("rollback", backup)):
            rejected = mini.run(*command, "--apply", now=now.isoformat(), expected=2)
            assert any(
                "unacknowledged manual delivery events" in reason
                for reason in rejected["in_flight"]["reasons"]
            )
        monkeypatch.setattr(paper, "confirm_delivery", confirm)
        assert host.host_sync_once(
            mini.home,
            D,
            launch,
            now.timestamp(),
            manual_only=True,
        )["uploaded"]
        assert mini.run("rollback", backup, now=now.isoformat())["dry_run"]
        assert mini.run("switch", target, now=now.isoformat())["dry_run"]


@pytest.mark.parametrize(
    "problem", ["release", "digest", "latest", "missing", "pending"]
)
def test_upload_requires_latest_verified_edition(mini, problem):
    target = candidate(mini)
    day = "2026-12-05" if problem in ("missing", "pending") else TODAY
    evidence = mini.data / "reports/_evidence" / day
    upload = mini.state / f"{day}.upload.json"
    if day != TODAY:
        verified_report(mini, day, "v01", OTHER_SHA)
        (evidence / "v02").mkdir()
        if problem == "pending":
            put(evidence / "v02/report-verification.json", '{"status": "pending"}')
        put(upload, '{"uploaded": false}')
    else:
        uploaded_edition(mini, day, mini.old, "a" * 32)
        receipt = json.loads(upload.read_bytes())
        if problem == "release":
            receipt["release"] = OTHER_SHA
        elif problem == "digest":
            receipt["source_sha256"] = "d" * 64
        else:
            put(
                evidence / "latest-revision.json",
                json.dumps({"report_date": day, "revision": "v01"}),
            )
        put(upload, json.dumps(receipt))
    blocked = mini.run("switch", target, "--apply", expected=2)
    assert any(day in reason for reason in blocked["in_flight"]["reasons"])
    assert not (mini.releases / target).exists()

    if day != TODAY:
        verified_report(mini, day, "v02", OTHER_SHA)
    else:
        uploaded_edition(mini, day, mini.old, "a" * 32)
        (evidence / "latest-revision.json").unlink(missing_ok=True)
    assert mini.run("switch", target)["dry_run"]


def paper_fixture(mini, *, legacy=False, danger=False):
    from trend_v3 import paper_store

    path = mini.data / "reports/_evidence/.paper-entry/state.sqlite3"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        for ddl in paper_store.SCHEMA:
            if legacy and any(
                x in ddl
                for x in (
                    "position_history",
                    "positions",
                    "attempt_dispatches",
                )
            ):
                continue
            db.execute(ddl)
        if not legacy:
            db.execute(paper_store.EXIT_RECEIPTS)
        if danger:
            db.execute(paper_store.DANGER_AUTHORIZATIONS)
    db.close()
    path.chmod(0o600)
    return path


def paper_attempt(path, day, state, lines):
    plan = {"id": "plan", "date": day, "lines": lines}
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO plans VALUES (?, ?, ?, ?)",
            ("plan", day, json.dumps(plan), NOW),
        )
        db.execute(
            "INSERT INTO attempts(token,economic_key,plan,item,quantity,number,state) "
            "VALUES ('token','key','plan','order',1,1,?)",
            (state,),
        )
    db.close()


@pytest.mark.parametrize(
    "day,state,close,reason",
    [
        (
            TODAY,
            "active",
            "2026-12-06T04:00:00+08:00",
            "has active/unknown paper attempt",
        ),
        (
            TODAY,
            "unknown",
            "2026-12-06T04:00:00+08:00",
            "has active/unknown paper attempt",
        ),
        ("2026-12-05", "unknown", None, "unresolved active/unknown paper attempt"),
        ("2026-12-05", "active", "2026-12-05T16:00:00-05:00", "pending until"),
        ("2026-12-05", "active", "2026-12-05T23:00:00+08:00", None),
    ],
)
def test_active_window_paper_attempts_require_verified_close(
    mini, day, state, close, reason
):
    target = candidate(mini)
    db = paper_fixture(mini)
    paper_attempt(
        db, day, state, [{"item": "order", "closes_at": close}] if close else []
    )
    put(mini.state / f"{day}.companion.json", '{"status": "stopped"}')
    put(mini.state / f"{day}.paper-handoff.json", '{"status": "displayed"}')
    before = assert_tree(mini.data)
    ret = mini.run("switch", target, expected=2 if reason else 0)
    if reason:
        assert any(reason in x and "token" in x for x in ret["in_flight"]["reasons"])
    else:
        assert ret["dry_run"]
    assert assert_tree(mini.data) == before


def test_launchd_rollback_recovers_unloaded_service_after_failed_bootstrap(mini):
    target = host_target(mini)
    mini.schedule([str(mini.config / "run-daily.py")])
    prior = mini.plist.read_bytes()
    calls = fake_launchctl(mini, fail_once=True)
    failed = mini.run(
        "switch",
        target,
        "--sync-host",
        "--with-schedule",
        "--reload-launchd",
        "--apply",
        expected=2,
    )
    assert json.loads((mini.home / "launchctl.state").read_bytes()) is None
    result = mini.run("rollback", failed["backup_dir"], "--reload-launchd", "--apply")
    readback = result["launchd_readback"]
    assert readback["recovered_from_unloaded"] is True
    assert readback["plist"] == str(mini.plist)
    assert readback["arguments"] == [str(mini.config / "run-daily.py")]
    assert readback["calendar"] == [{"Hour": 8, "Minute": 30}]
    assert mini.plist.read_bytes() == prior
    assert json.loads((mini.home / "launchctl.state").read_bytes())["info"] == (
        plistlib.loads(prior)
    )
    commands = [line.split()[0] for line in calls.read_text().splitlines()]
    assert commands.count("bootout") == 1
    assert commands.count("bootstrap") == 2


@pytest.mark.parametrize("wrong", ["path", "argv", "calendar", "interval"])
def test_launchd_full_readback_rejects_mismatch(mini, wrong):
    target = host_target(mini)
    mini.schedule([str(mini.config / "run-daily.py")])
    fake_launchctl(mini, wrong=wrong)
    rejected = mini.run(
        "switch",
        target,
        "--sync-host",
        "--with-schedule",
        "--reload-launchd",
        "--apply",
        expected=2,
    )
    assert "launchd readback" in rejected["error"]
    assert Path(rejected["backup_dir"]).is_dir()


@pytest.mark.parametrize("return_to_b", [False, True])
def test_rollback_rejects_stale_backup_after_new_host_helpers(mini, return_to_b):
    b = candidate(mini, "B")
    backup = mini.run("switch", b, "--apply")["backup_dir"]
    c = host_target(mini)
    mini.run("switch", c, "--sync-host", "--apply")
    if return_to_b:
        ci_fixture(mini, b)
        mini.run("switch", b, "--apply")
    before = assert_tree(mini.config), mini.plist.read_bytes()
    failure = mini.run("rollback", backup, "--apply", expected=2)
    assert (
        "backup does not match the current installed release transition"
        in failure["error"]
    )
    assert (assert_tree(mini.config), mini.plist.read_bytes()) == before


@pytest.mark.parametrize("partial_file", ["sop", "pin"])
def test_rollback_recovers_identifiable_partial_transition(mini, partial_file):
    b = candidate(mini, "B")
    original = {"pin": mini.pin.read_bytes(), "sop": mini.sop.read_bytes()}
    backup = Path(mini.run("switch", b, "--apply")["backup_dir"])
    manifest = json.loads((backup / "backup-manifest.json").read_bytes())
    assert manifest["previous_pin"] == mini.old and manifest["target_sha"] == b
    assert manifest["target_files"].keys() == manifest["files"].keys()
    assert ".config/trend-animals/daily_handoff.py" in manifest["installed_state"]
    put(getattr(mini, partial_file), original[partial_file])
    assert mini.run("rollback", str(backup), "--apply")["applied"]
    assert {name: getattr(mini, name).read_bytes() for name in original} == original


def manual_event(mini, sha):
    from trend_v3.manual_trade import _database

    with _database(mini.data, write=True, create=True) as db:
        db.execute(
            "INSERT INTO events(event_id,source_id,fingerprint,recorded_at,body) "
            "VALUES ('event','source','fingerprint',?,?)",
            (NOW, json.dumps({"sha": sha})),
        )


@pytest.mark.parametrize(
    "problem",
    [
        "paper-empty",
        "manual-empty",
        "manual-unrecognized",
        "manual-initialized-missing",
    ],
)
def test_prune_rejects_unverified_ledger_schema_or_missing_initialized_journal(
    mini, problem
):
    sha = candidate(mini)
    mini.snapshot(sha)
    db = mini.data / (
        "reports/_evidence/.paper-entry/state.sqlite3"
        if problem == "paper-empty"
        else "manual-paper/trades.sqlite3"
    )
    db.parent.mkdir(mode=0o700, parents=True)
    if problem == "manual-initialized-missing":
        put(db.parent / ".initialized", "")
    else:
        with sqlite3.connect(db) as connection:
            connection.execute("PRAGMA user_version=1")
            if problem == "manual-unrecognized":
                connection.execute("CREATE TABLE unrelated(id)")
        connection.close()
        db.chmod(0o600)
    result = mini.run("prune", "--keep", "1", "--apply", expected=2)
    assert db.name in result["error"]
    assert (mini.releases / sha).is_dir()


@pytest.mark.parametrize("legacy", [True, False])
def test_prune_reads_references_from_all_canonical_paper_tables(mini, legacy):
    sha = candidate(mini)
    mini.snapshot(sha)
    path = paper_fixture(mini, legacy=legacy, danger=not legacy)
    paper_attempt(path, TODAY, "settled", [])
    with sqlite3.connect(path) as db:
        body = json.dumps({"release": sha})
        if legacy:
            db.execute("INSERT INTO replies VALUES ('event', 'plan', ?)", (body,))
        else:
            db.execute(
                "INSERT INTO danger_authorizations VALUES ('token', ?, NULL)", (body,)
            )
    db.close()
    result = mini.run("prune", "--keep", "1", "--apply")
    assert result["pruned"] == []
    assert (mini.releases / sha).is_dir()
    row = next(row for row in result["snapshots"] if row["sha"] == sha)
    assert "paper_and_kelly_opening_reference" in row["protect_reasons"]


@pytest.mark.parametrize(
    "suffix", ["legacy-upload.json", "upload.json", "paper-handoff-sends.json"]
)
@pytest.mark.parametrize("proof", ["valid", "missing", "mismatched"])
def test_prune_resolves_indirect_active_window_receipts(mini, suffix, proof):
    old = candidate(mini, "otherwise unreferenced")
    mini.snapshot(old)
    extra = candidate(mini, "unreferenced")
    mini.snapshot(extra)
    day = "2026-12-07"
    path = mini.state / f"{day}.{suffix}"
    put(path, json.dumps({"day": day, "revision": "v02", "sha256": "b" * 64}))
    if proof != "missing":
        verification = verified_report(mini, day, "v02", old)
        if proof == "mismatched":
            info = json.loads(verification.read_bytes())
            info["revision"] = "v01"
            put(verification, json.dumps(info))
    result = mini.run(
        "prune", "--keep", "1", "--apply", expected=0 if proof == "valid" else 2
    )
    assert (mini.releases / old).exists()
    if proof == "valid":
        assert result["pruned"] == [extra]
        row = next(row for row in result["snapshots"] if row["sha"] == old)
        assert "daily_state_reference" in row["protect_reasons"]
    else:
        assert (mini.releases / extra).is_dir()
        assert "report-verification.json" in result["error"]


@pytest.mark.parametrize("dependency", ["pip<0", "pip; python_version < '3.0'"])
def test_release_rejects_runtime_dependency_constraints_and_markers(mini, dependency):
    put(
        mini.service / "pyproject.toml",
        '[project]\nrequires-python = ">=3.12"\n'
        f"dependencies = [{json.dumps(dependency)}]\n",
    )
    target = candidate(mini)
    mini.snapshot(target)
    message = f"unsupported runtime dependency specifier or marker: {dependency}"
    before = assert_tree(mini.config)
    assert mini.run("switch", target, "--apply", expected=2)["error"] == message
    assert assert_tree(mini.config) == before
    mini.activate(target)
    assert mini.run("verify", target, expected=2)["error"] == message
