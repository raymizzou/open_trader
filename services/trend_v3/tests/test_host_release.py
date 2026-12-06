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
        put(self.service / "src/trend_v3/paper_store.py", "transaction = None\n")
        put(
            self.service / "src/trend_v3/paper_report.py",
            "from datetime import datetime\n"
            "from .paper_store import transaction\n"
            "def pending_until(root, report_day, release):\n"
            "    path = root / 'reports/_evidence/.paper-entry/state.sqlite3'\n"
            "    with transaction(path) as db:\n"
            "        query = ('SELECT plans.close FROM plans JOIN attempts '\n"
            "                 'ON attempts.plan = plans.id WHERE report_day=? '\n"
            "                 'AND pin=? AND attempts.state = ?')\n"
            "        row = db.execute(query, (report_day, release, 'unknown'))\n"
            "        row = row.fetchone()\n"
            "    if row is None:\n"
            "        raise ValueError('no matching old report evidence')\n"
            "    return datetime.fromisoformat(row[0])\n",
        )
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
        'dependencies = ["no-such-trend-v3-fixture-dependency>=1"]\n',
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

    db = mini.data / "reports/_evidence/.paper-entry/state.sqlite3"
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as connection:
        connection.execute("CREATE TABLE plans(id, report_day, pin, close)")
        connection.execute("CREATE TABLE attempts(plan, state)")
        connection.execute(
            "INSERT INTO plans VALUES(?, ?, ?, ?)",
            ("plan", "2026-12-05", mini.old, "2026-12-05T16:00:00-05:00"),
        )
        connection.execute("INSERT INTO attempts VALUES('plan', 'unknown')")
    connection.close()
    db.chmod(0o600)
    previous = assert_tree(mini.data)
    assert_blocked("2026-12-05 pending_until")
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

    put(
        mini.data / "reports/_evidence" / tomorrow / "v01/report-verification.json",
        json.dumps({"status": "reader_verified", "source": {"commit": mini.old}}),
    )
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
    evidence = mini.data / "reports/_evidence" / yesterday
    before = mini.pin.read_bytes(), mini.sop.read_bytes()

    def verified(revision, commit):
        put(
            evidence / revision / "report-verification.json",
            json.dumps({"status": "reader_verified", "source": {"commit": commit}}),
        )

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
    assert assert_tree(mini.state) == state_before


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


def fake_launchctl(mini):
    calls = mini.home / "launchctl.calls"
    put(
        mini.bin / "launchctl",
        f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
        f'with Path({str(calls)!r}).open("a") as log:\n'
        '    log.write(" ".join(sys.argv[1:]) + "\\n")\n'
        f'print(sys.argv[-1] + " = {{}}\\npath = {mini.plist}")\n',
        0o700,
    )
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

    evidence = mini.data / "reports/_evidence"
    db = evidence / ".paper-entry/state.sqlite3"
    db.parent.mkdir(parents=True)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "CREATE TABLE position_history("
            "identity TEXT, as_of TEXT, body TEXT NOT NULL)"
        )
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
    verification = evidence / "2026-11-18/v02/report-verification.json"
    proof = json.dumps({"source": {"commit": closed}})
    put(verification, proof)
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
