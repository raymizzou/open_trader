"""Exercise the release CLI against isolated homes and real Git snapshots."""

import fcntl
import hashlib
import json
import os
import plistlib
import shlex
import sqlite3
import subprocess
import sys
from datetime import datetime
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
        'publish-report "$root" "$capture_revision" \\\n    --release "$report_sha"\n'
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
        put(
            self.config / "run-daily.py",
            f"#!{self.python}\nfrom daily_release import SPACE_ID\n",
            0o700,
        )
        self.schedule([str(self.python), str(self.config / "run-daily.py")])
        fake_launchctl(self, record_reads=False)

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

    def schedule(self, argv, *, calendar=None):
        info = {
            "Label": "com.ray.trend507-daily",
            "ProgramArguments": argv,
            "StartCalendarInterval": calendar
            if calendar is not None
            else {"Hour": 8, "Minute": 30},
        }
        put(self.plist, plistlib.dumps(info))
        put(
            self.home / "launchctl.state",
            json.dumps({"path": str(self.plist), "info": info, "new": False}),
        )

    def run_cli(self, *args, expected=0, now=NOW):
        return self.run_release([str(SCRIPT)], ("--now", now, *args), expected)

    def run(self, *args, expected=0, now=NOW):
        if "--apply" not in args:
            return self.run_cli(*args, expected=expected, now=now)
        # Keep apply in an isolated process while injecting time via Python.
        entry = """
import runpy
import sys
from datetime import datetime
script, instant, *argv = sys.argv[1:]
main = runpy.run_path(script)["main"]
raise SystemExit(main(argv, now=datetime.fromisoformat(instant)))
"""
        return self.run_release(["-c", entry, str(SCRIPT), now], args, expected)

    def run_release(self, entry, args, expected):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                *entry,
                "--home",
                str(self.home),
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
        "publish_release": [sha],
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


def ci_fixture(mini, target, *, conclusion="success", app_id=15368, newer=None):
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
    runs_path = (
        f"actions/workflows/ci.yml/runs?branch=main&head_sha={target}&per_page=100"
    )
    marker = mini.bin / "main-selected"
    changed = {
        "new-run": run | {"id": 11, "created_at": "2026-12-06T00:10:00Z"},
        "new-attempt": run | {"run_attempt": 2},
    }.get(newer)
    put(
        mini.bin / "gh",
        f"#!{sys.executable}\nimport json, sys\nfrom pathlib import Path\n"
        "assert sys.argv[1] == 'api'\n"
        f"responses = {responses!r}\n"
        'endpoint = sys.argv[-1].removeprefix("repos/raymizzou/open_trader/")\n'
        f"if endpoint == {runs_path!r} and {changed is not None!r}:\n"
        f"    marker = Path({str(marker)!r})\n"
        "    if marker.exists():\n"
        f"        responses[endpoint] = [{{'workflow_runs': [{changed!r}]}}]\n"
        "    marker.touch()\n"
        "print(json.dumps(responses[endpoint]))\n",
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
    put(mini.state / "historical.json", "{}")
    state_before = assert_tree(mini.state)
    data_before = assert_tree(mini.data)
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
    assert assert_tree(mini.state) == state_before
    assert assert_tree(mini.data) == data_before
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

    result = mini.run("prune", "--keep", "1", now=now)
    snapshot = next(row for row in result["snapshots"] if row["sha"] == target)
    assert "daily_state_reference" in snapshot["protect_reasons"]
    assert result["eligible_shas"] == []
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


def fake_launchctl(
    mini, *, fail_once=False, wrong=None, fail_bootout=False, record_reads=True
):
    calls = mini.home / "launchctl.calls"
    script = r"""
import json
import plistlib
import sys
from pathlib import Path

state_file, calls, plist = map(Path, sys.argv[1:4])
fail_once = sys.argv[4] == "True"
wrong = sys.argv[5]
fail_bootout = sys.argv[6] == "True"
record_reads = sys.argv[7] == "True"
command, address, *extra = sys.argv[8:]
service = address if command != "bootstrap" else address + "/com.ray.trend507-daily"

if record_reads or command != "print":
    with calls.open("a") as log:
        log.write(" ".join(sys.argv[8:]) + "\n")

def installed():
    return {
        "path": str(plist), "info": plistlib.loads(plist.read_bytes()), "new": False,
    }

state = json.loads(state_file.read_text())
if command == "bootout":
    assert state is not None
    marker = state_file.with_suffix(".bootout-failed")
    if fail_bootout and not marker.exists():
        marker.touch()
        print("fixture bootout failed", file=sys.stderr)
        sys.exit(17)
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
    inputs = [
        str(state),
        str(calls),
        str(mini.plist),
        str(fail_once),
        wrong or "",
        str(fail_bootout),
        str(record_reads),
    ]
    setup = f"#!{sys.executable}\nimport sys\nsys.argv[1:1] = {inputs!r}\n"
    put(mini.bin / "launchctl", setup + script, 0o700)
    return calls


def test_switch_with_sync_host_uses_prepare_and_guards_launchd_reload(mini):
    target = host_target(mini)
    mini.schedule([str(mini.config / "run-daily.py")])
    calls = fake_launchctl(mini)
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
    assert {line.split()[0] for line in calls.read_text().splitlines()} == {"print"}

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
    assert {line.split()[0] for line in calls.read_text().splitlines()} == {"print"}
    assert mini.run("verify", mini.old, "--replaced-sha", target)["sha"] == mini.old


def test_prune_reports_commands_without_removing_worktrees(mini):
    sha = candidate(mini)
    mini.snapshot(sha)
    before = assert_tree(mini.home)
    registry = git(mini.repo, "worktree", "list", "--porcelain")
    failure = mini.run("prune", "--keep", "1", "--apply", expected=2)
    assert "unrecognized arguments: --apply" in failure["error"]
    preview = mini.run("prune", "--keep", "1")
    assert preview["keep"] == 1
    assert preview["dry_run"] is True
    assert preview["eligible_shas"] == [sha]
    assert [shlex.split(cmd) for cmd in preview["suggested_commands"]] == [
        ["git", "-C", str(mini.repo), "worktree", "remove", str(mini.releases / sha)]
    ]
    assert git(mini.repo, "worktree", "list", "--porcelain") == registry
    assert assert_tree(mini.home) == before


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
    assert dry_run["eligible_shas"] == [clean]
    assert {sha for sha, row in result.items() if row["eligible_for_prune"]} == {clean}
    for sha in (active, recent_first, recent_second):
        assert "recent_keep" in result[sha]["protect_reasons"]
    assert "paper_and_kelly_opening_reference" in result[closed]["protect_reasons"]
    assert "dirty_or_unverified_worktree" in result[dirty]["protect_reasons"]
    assert {path.name for path in mini.releases.iterdir()} == names

    verification.unlink()
    failure = mini.run("prune", "--keep", "3", expected=2)
    assert "report-verification.json" in failure["error"]
    assert {path.name for path in mini.releases.iterdir()} == names
    put(verification, proof)

    original = db.read_bytes()
    put(db, "not SQLite")
    failure = mini.run("prune", "--keep", "3", expected=2)
    assert "state.sqlite3" in failure["error"]
    assert {path.name for path in mini.releases.iterdir()} == names
    put(db, original)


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


def fake_terminal(mini, launch, state, **retained):
    info = {
        "state": "live",
        "created_ms": launch["created_ms"],
        "cwd": launch["root"],
        "argv": launch["argv"],
        "labels": {"herdr.tab": launch["tab"], "herdr.space": launch["space"]},
        "status": {"app": "codex", "state": state},
        "foreground": {"name": "codex", "cwd": launch["root"], "pid": 42},
    }
    if state == "finished":
        info.update(state="finished", status=None, foreground=None)
    info.update(retained)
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


def test_same_day_settled_prior_launch_allows_second_switch(mini):
    launch = active_edition(mini, terminal_state="done")
    handoff_record(mini, TODAY, launch)
    b = candidate(mini, "B")
    assert mini.run("switch", b, "--apply")["applied"]
    c = candidate(mini, "C")
    before = assert_tree(mini.config)
    completion = mini.data / "reports/_evidence" / TODAY / "daily-completion.json"
    put(completion, json.dumps({"launch": launch["launch"], "pending": True}))
    error = mini.run("switch", c, "--apply", expected=2)
    assert any(
        "daily-completion.json" in reason for reason in error["in_flight"]["reasons"]
    )
    completion.unlink()
    fake_terminal(mini, launch, "working")
    error = mini.run("switch", c, "--apply", expected=2)
    assert any("is active" in reason for reason in error["in_flight"]["reasons"])
    assert assert_tree(mini.config) == before
    fake_terminal(mini, launch, "done")
    receipt = mini.run("switch", c, "--apply")
    assert receipt["previous_pin"] == b and receipt["verification"]["sha"] == c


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


@pytest.mark.parametrize("marker", ["attempted", "dispatch-lock", "publisher-lock"])
def test_next_day_dispatch_and_publisher_activity_blocks_before_1600(mini, marker):
    tomorrow = "2026-12-07"
    if marker == "publisher-lock":
        path = mini.data / ".claims" / f".official-publisher-{tomorrow}.lock"
    else:
        suffix = "attempted" if marker == "attempted" else "lock"
        path = mini.data / ".dispatch" / f"trend507-{tomorrow}.{suffix}"
    put(path, "")
    assert not mini.state.exists()
    assert not (mini.data / "reports/_evidence" / tomorrow).exists()
    now = f"{TODAY}T15:00:00+08:00"
    if marker == "attempted":
        flight = mini.run("status", now=now)["in_flight"]
        assert any(
            f"{tomorrow} dispatch was attempted" in reason
            for reason in flight["reasons"]
        )
    else:
        with path.open("rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            flight = mini.run("status", now=now)["in_flight"]
            assert any(f"{path} is held" in reason for reason in flight["reasons"])
    assert flight["blocked"]


def release_entry(mini, monkeypatch, capsys, *args, expected=0):
    import runpy

    monkeypatch.setenv("HOME", str(mini.home))
    monkeypatch.setenv("PATH", str(mini.bin) + os.pathsep + os.environ["PATH"])
    main = runpy.run_path(str(SCRIPT))["main"]
    rc = main(
        ["--home", str(mini.home), "--repo", str(mini.repo), *args],
        now=datetime.fromisoformat(NOW),
    )
    output = capsys.readouterr()
    assert rc == expected, output
    return json.loads(output.out)


def test_producer_pending_manual_delivery_blocks_until_durable_ack(mini, monkeypatch):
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
    verified_report(mini, day, "v01", OTHER_SHA)
    handoff_record(mini, day, revision="v01", release=OTHER_SHA)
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


def test_rollback_rejects_stale_pin_only_backup_after_return_to_same_pin(mini):
    b = candidate(mini, "B")
    ab = mini.run("switch", b, "--apply")["backup_dir"]
    c = candidate(mini, "C")
    mini.run("switch", c, "--apply")
    ci_fixture(mini, b)
    cb = mini.run("switch", b, "--apply")["backup_dir"]
    before = assert_tree(mini.config)
    for flags in ((), ("--apply",)):
        failure = mini.run("rollback", ab, *flags, expected=2)
        assert (
            "backup does not match the current installed release transition"
            in failure["error"]
        )
        assert assert_tree(mini.config) == before
    assert mini.run("rollback", cb, "--apply")["verification"]["sha"] == c
    before = assert_tree(mini.config)
    assert (
        "backup does not match"
        in mini.run("rollback", cb, "--apply", expected=2)["error"]
    )
    assert assert_tree(mini.config) == before


@pytest.mark.parametrize("next_switch", ["pin-write-fails", "sop-write-fails", "no-op"])
def test_unchanged_switch_preserves_latest_applied_rollback(
    mini, monkeypatch, capsys, next_switch
):
    b = candidate(mini, "B")
    backup = mini.run("switch", b, "--apply")["backup_dir"]
    root = Path(backup).parent
    pointer = root / "latest-transition.json"
    before = assert_tree(root)
    prior_files = mini.pin.read_bytes(), mini.sop.read_bytes()
    if next_switch == "no-op":
        result = mini.run("switch", b, "--apply")
        assert assert_tree(root) == before
        assert result["applied"] and result["changed"] is False
        assert result["backup_dir"] is None
    else:
        c = candidate(mini, "C")
        replace = os.replace
        failing = mini.pin if next_switch == "pin-write-fails" else mini.sop

        def fail_install(source, destination, *args, **kwargs):
            if Path(destination) == failing:
                raise OSError("injected installed-file write failure")
            return replace(source, destination, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(os, "replace", fail_install)
            result = release_entry(
                mini, patch, capsys, "switch", c, "--apply", expected=2
            )
        assert "injected installed-file write failure" in result["error"]
        assert (mini.pin.read_bytes(), mini.sop.read_bytes()) == prior_files
    assert pointer.read_bytes() == before[pointer.name][2]
    assert mini.run("rollback", backup)["sha"] == mini.old
    assert mini.run("rollback", backup, "--apply")["verification"]["sha"] == mini.old


@pytest.mark.parametrize("scheduled", [False, True])
def test_rollback_finishes_when_final_transition_write_failed(
    mini, monkeypatch, capsys, scheduled
):
    if scheduled:
        backup, prior = installed_schedule_change(mini)
    else:
        prior = mini.plist.read_bytes()
        backup = mini.run("switch", candidate(mini), "--apply")["backup_dir"]
    flags = ("--reload-launchd",) if scheduled else ()
    pointer = Path(backup).parent / "latest-transition.json"
    applied = json.loads(pointer.read_bytes())["applied"]
    replace = os.replace

    def fail_marker(source, destination, *args, **kwargs):
        if (
            Path(destination) == pointer
            and json.loads(Path(source).read_bytes())["pending"] is None
        ):
            raise OSError("injected rollback marker failure")
        return replace(source, destination, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail_marker)
        failure = release_entry(
            mini, patch, capsys, "rollback", backup, "--apply", *flags, expected=2
        )
    assert "injected rollback marker failure" in failure["error"]
    assert mini.old.encode() in mini.pin.read_bytes()
    assert mini.plist.read_bytes() == prior
    assert json.loads(pointer.read_bytes()) == {"applied": applied, "pending": applied}
    for switch_flags in ((), ("--apply",)):
        blocked = mini.run("switch", applied["target_sha"], *switch_flags, expected=2)
        assert "pending release transition" in blocked["error"]
    assert (
        mini.run("rollback", backup, "--apply", *flags)["verification"]["sha"]
        == mini.old
    )
    assert (
        "backup does not match"
        in mini.run("rollback", backup, "--apply", *flags, expected=2)["error"]
    )


def test_rollback_restores_pending_marker_when_final_directory_sync_fails(
    mini, monkeypatch, capsys
):
    target = candidate(mini)
    backup = mini.run("switch", target, "--apply")["backup_dir"]
    root = Path(backup).parent
    pointer = root / "latest-transition.json"
    applied = json.loads(pointer.read_bytes())["applied"]
    directory = root.stat()
    fsync = os.fsync
    injected = False

    def fail_directory_sync(fd):
        nonlocal injected
        info = os.fstat(fd)
        if (
            not injected
            and (info.st_dev, info.st_ino) == (directory.st_dev, directory.st_ino)
            and json.loads(pointer.read_bytes()) == {"applied": None, "pending": None}
        ):
            injected = True
            raise OSError("injected final transition directory sync failure")
        return fsync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(os, "fsync", fail_directory_sync)
        failure = release_entry(
            mini, patch, capsys, "rollback", backup, "--apply", expected=2
        )
    assert (
        injected
        and "injected final transition directory sync failure" in failure["error"]
    )
    assert mini.old.encode() in mini.pin.read_bytes()
    assert json.loads(pointer.read_bytes()) == {"applied": applied, "pending": applied}
    for switch_flags in ((), ("--apply",)):
        assert (
            "pending release transition"
            in mini.run("switch", target, *switch_flags, expected=2)["error"]
        )
    assert mini.run("rollback", backup, "--apply")["verification"]["sha"] == mini.old
    assert json.loads(pointer.read_bytes()) == {"applied": None, "pending": None}
    assert "backup does not match" in mini.run("rollback", backup, expected=2)["error"]


def test_rollback_recovers_mode_only_plist_after_failed_bootout(mini):
    target = host_target(mini)
    mini.schedule([str(mini.config / "run-daily.py")], calendar=[{"Minute": 0}])
    mini.plist.chmod(0o644)
    original = mini.plist.read_bytes()
    receipt = mini.run(
        "switch",
        target,
        "--sync-host",
        "--with-schedule",
        "--reload-launchd",
        "--apply",
    )
    assert mini.plist.read_bytes() == original
    assert mini.plist.stat().st_mode & 0o777 == 0o600
    backup = receipt["backup_dir"]
    fake_launchctl(mini, fail_bootout=True)
    error = mini.run("rollback", backup, "--reload-launchd", "--apply", expected=2)
    assert "bootout" in error["error"]
    assert mini.plist.stat().st_mode & 0o777 == 0o644
    result = mini.run("rollback", backup, "--reload-launchd", "--apply")
    assert result["verification"]["sha"] == mini.old
    assert mini.plist.read_bytes() == original


def test_interrupted_host_sync_rollback_blocks_switch_and_can_finish(
    mini, monkeypatch, capsys
):
    target = host_target(mini)
    for name in ("daily_sync.py", "daily_paper.py", "daily_handoff.py"):
        put(mini.config / name, f"# old {name}\n")
    paths = (mini.pin, mini.sop, *(mini.config / name for name in HOST_SOURCES))
    prior = {path: path.read_bytes() for path in paths}
    backup = mini.run("switch", target, "--sync-host", "--apply")["backup_dir"]
    candidate_files = {path: path.read_bytes() for path in paths}
    pointer = Path(backup).parent / "latest-transition.json"
    applied = json.loads(pointer.read_bytes())["applied"]
    replace = os.replace

    def interrupt(source, destination, *args, **kwargs):
        if Path(destination) == mini.config / "daily_host.py":
            raise KeyboardInterrupt("injected interruption midway through restoration")
        return replace(source, destination, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt)
        with pytest.raises(KeyboardInterrupt, match="midway through restoration"):
            release_entry(mini, patch, capsys, "rollback", backup, "--apply")
    restored = {mini.pin, mini.sop, mini.config / "daily_sync.py"}
    for path in paths:
        assert (
            path.read_bytes() == (prior if path in restored else candidate_files)[path]
        )
    for switch_flags in ((), ("--apply",)):
        blocked = mini.run("switch", target, "--sync-host", *switch_flags, expected=2)
        assert "pending release transition" in blocked["error"]
    assert json.loads(pointer.read_bytes()) == {"applied": applied, "pending": applied}
    assert mini.run("rollback", backup, "--apply")["verification"]["sha"] == mini.old
    assert {path: path.read_bytes() for path in paths} == prior
    assert json.loads(pointer.read_bytes()) == {"applied": None, "pending": None}
    assert "backup does not match" in mini.run("rollback", backup, expected=2)["error"]


def test_recovering_pending_switch_preserves_applied_backup(mini):
    mini.schedule([str(mini.config / "run-daily.py")])
    b = candidate(mini, "B")
    # Stage the old installed helper before recording the applied transition.
    put(mini.config / "daily_host.py", "# old daily_host.py\n")
    ab = mini.run("switch", b, "--apply")["backup_dir"]
    c = host_target(mini)
    fake_launchctl(mini, fail_once=True)
    failure = mini.run(
        "switch",
        c,
        "--sync-host",
        "--with-schedule",
        "--reload-launchd",
        "--apply",
        expected=2,
    )
    assert "bootstrap" in failure["error"]
    bc = failure["backup_dir"]
    assert "backup does not match" in mini.run("rollback", ab, expected=2)["error"]
    for switch_flags in ((), ("--apply",)):
        assert (
            "pending release transition"
            in mini.run("switch", c, *switch_flags, expected=2)["error"]
        )
    assert (
        mini.run("rollback", bc, "--reload-launchd", "--apply")["verification"]["sha"]
        == b
    )
    assert mini.run("rollback", ab, "--apply")["verification"]["sha"] == mini.old


@pytest.mark.parametrize("problem", ["unloaded", "drifted"])
@pytest.mark.parametrize("command", ["switch", "rollback"])
def test_pin_only_release_requires_matching_loaded_job(mini, problem, command):
    target = candidate(mini)
    calls = fake_launchctl(mini)
    if command == "rollback":
        target = mini.run("switch", target, "--apply")["backup_dir"]
    state_path = mini.home / "launchctl.state"
    state = json.loads(state_path.read_bytes())
    state["info"]["StartCalendarInterval"] = {"Minute": 5}
    put(state_path, json.dumps(None if problem == "unloaded" else state))
    before = assert_tree(mini.config), mini.plist.read_bytes(), state_path.read_bytes()
    for flags in ((), ("--apply",)):
        rejected = mini.run(command, target, *flags, expected=2)
        assert "launchd" in rejected["error"]
        assert (
            assert_tree(mini.config),
            mini.plist.read_bytes(),
            state_path.read_bytes(),
        ) == before
    assert set(line.split()[0] for line in calls.read_text().splitlines()) == {"print"}


@pytest.mark.parametrize(
    "problem,reason",
    [
        ("wrong-root", "SERVICE_ROOT"),
        ("branch", "detached HEAD"),
        ("dirty", "be clean"),
    ],
)
def test_switch_requires_rollback_capable_prior_snapshot(mini, problem, reason):
    target = candidate(mini)
    prior = mini.releases / mini.old
    if problem == "wrong-root":
        put(
            mini.pin,
            mini.pin.read_text().replace(str(prior), str(mini.releases / target)),
        )
    elif problem == "branch":
        git(prior, "checkout", "-b", "moving-snapshot")
    else:
        put(prior / "untracked.txt", "dirty")
    before = assert_tree(mini.config)
    for flags in ((), ("--apply",)):
        error = mini.run("switch", target, *flags, expected=2)
        assert reason in error["error"]
        assert assert_tree(mini.config) == before


@pytest.mark.parametrize("command", ["switch", "rollback"])
def test_cli_clock_override_cannot_be_used_for_mutation(mini, command):
    target = candidate(mini)
    if command == "rollback":
        target = mini.run("switch", target, "--apply")["backup_dir"]
    before = assert_tree(mini.config), mini.plist.read_bytes()
    for clock_args, now in (((), "2026-12-15"), (("--now", "2026-12-15"), NOW)):
        rejected = mini.run_cli(
            command, target, "--apply", *clock_args, now=now, expected=2
        )
        assert rejected["error"] == "--now cannot be used with --apply"
        assert (assert_tree(mini.config), mini.plist.read_bytes()) == before


@pytest.mark.parametrize("command", ["verify", "rollback"])
def test_release_requires_detached_snapshot_for_verify_and_rollback(mini, command):
    target = candidate(mini)
    backup = mini.run("switch", target, "--apply")["backup_dir"]
    snapshot = mini.releases / (target if command == "verify" else mini.old)
    git(snapshot, "checkout", "-b", "attached-snapshot")
    before = assert_tree(mini.config)
    args = (target,) if command == "verify" else (backup, "--apply")
    rejected = mini.run(command, *args, expected=2)
    assert "detached HEAD" in rejected["error"]
    assert assert_tree(mini.config) == before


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
    result = mini.run("prune", "--keep", "1", expected=2)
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
    result = mini.run("prune", "--keep", "1")
    assert result["eligible_shas"] == []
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
    result = mini.run("prune", "--keep", "1", expected=0 if proof == "valid" else 2)
    assert (mini.releases / old).exists()
    if proof == "valid":
        assert result["eligible_shas"] == [extra]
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


def active_edition(mini, day=TODAY, *, terminal_state="done"):
    launch = launch_fixture(mini, day, mini.old)
    fake_terminal(mini, launch, terminal_state)
    uploaded_edition(mini, day, mini.old, launch["launch"])
    return launch


def handoff_record(mini, day, launch=None, **overrides):
    value = {
        "day": day,
        "status": "displayed",
        "phase": "execution",
        "revision": "v02",
        "release": mini.old,
        "source_sha256": "b" * 64,
        **overrides,
    }
    if launch:
        value["launch"] = launch["launch"]
    path = mini.state / f"{day}.paper-handoff.json"
    put(path, json.dumps(value))
    return path


def test_active_launch_waits_for_its_own_completion_record(mini):
    launch = active_edition(mini)
    completion = mini.data / "reports/_evidence" / TODAY / "daily-completion.json"
    put(
        completion,
        json.dumps(
            {
                "launch": "d" * 32,
                "pending": True,
                "collection": "workflow_failed",
            }
        ),
    )
    assert not mini.run("status")["in_flight"]["blocked"]
    done = {"launch": launch["launch"], "pending": False}
    for invalid in (
        {"pending": True},
        {"pending": None},
        {"pending": 0},
        {"collection": "workflow_failed"},
        {"recheck": "pending"},
        {"next_check_execution": "pending"},
        {"sync": "pending"},
    ):
        put(completion, json.dumps(done | invalid))
        flight = mini.run("status")["in_flight"]
        assert flight["blocked"] and any(
            "daily-completion" in r for r in flight["reasons"]
        )
    put(
        completion,
        json.dumps(
            done
            | {
                "collection": "complete",
                "recheck": "not_scheduled",
                "next_check_execution": None,
                "sync": "uploaded",
            }
        ),
    )
    assert not mini.run("status")["in_flight"]["blocked"]


@pytest.mark.parametrize(
    "day,phase,outcome,expect_block",
    [
        (TODAY, "planning", "not_sent", False),
        (TODAY, "planning", "unknown", True),
        (TODAY, "execution", "not_sent", True),
        ("2026-12-07", "planning", "not_sent", True),
    ],
)
def test_release_only_supersedes_historical_planning_not_sent(
    mini, day, phase, outcome, expect_block
):
    launch = active_edition(mini, day)
    token = "e" * 64
    handoff_phase = "planning" if day != TODAY else "execution"
    handoff_record(mini, day, launch, token=token, phase=handoff_phase)
    binding = {
        "day": day,
        "launch": launch["launch"],
        "revision": "v02",
        "release": mini.old,
        "token": token,
    }
    journal = {
        f"{token}:execution": binding
        | {"phase": "execution", "request_outcome": "sent", "completed_at": 1},
        f"{token}:{phase}": binding | {"phase": phase, "request_outcome": outcome},
    }
    path = mini.state / f"{day}.paper-handoff-sends.json"
    put(path, json.dumps(journal))
    flight = mini.run("status", now=f"{TODAY}T17:00:00+08:00")["in_flight"]
    assert flight["blocked"] is expect_block
    if expect_block:
        assert any("unfinished send" in reason for reason in flight["reasons"])
    else:
        journal[f"{token}:execution"].pop("completed_at")
        put(path, json.dumps(journal))
        assert mini.run("status")["in_flight"]["blocked"]


def test_release_allows_displayed_handoff_from_prior_edition(mini):
    launch = active_edition(mini)
    verified_report(mini, TODAY, "v01", mini.old)
    handoff_record(mini, TODAY, launch, revision="v01", phase="planning")
    assert not mini.run("status")["in_flight"]["blocked"]
    handoff_record(mini, TODAY, launch, status="pending", revision="v01")
    assert mini.run("status")["in_flight"]["blocked"]
    handoff_record(mini, TODAY, launch, phase="planning")
    assert mini.run("status")["in_flight"]["blocked"]


@pytest.mark.parametrize(
    "field", ["release", "source_sha256", "projection_sha256", "selection_sha256"]
)
def test_current_handoff_requires_verified_edition_binding(mini, field):
    launch = active_edition(mini)
    evidence = mini.data / "reports/_evidence" / TODAY / "v02/report-verification.json"
    digests = {"projection_sha256": "c" * 64, "selection_sha256": "d" * 64}
    put(evidence, json.dumps(json.loads(evidence.read_bytes()) | digests))
    path = handoff_record(mini, TODAY, launch, **digests)
    assert not mini.run("status")["in_flight"]["blocked"]
    put(
        path,
        json.dumps(
            json.loads(path.read_bytes())
            | {field: "e" * (40 if field == "release" else 64)}
        ),
    )
    assert mini.run("status")["in_flight"]["blocked"]
    target = candidate(mini)
    before = assert_tree(mini.config)
    error = mini.run("switch", target, "--apply", expected=2)
    assert any(
        "paper-handoff.json" in reason and "verified edition" in reason
        for reason in error["in_flight"]["reasons"]
    )
    assert assert_tree(mini.config) == before


@pytest.mark.parametrize("phase", ["planning", "execution"])
@pytest.mark.parametrize("revision", [{}, {"revision": None}, {"revision": "v2"}])
def test_existing_handoff_requires_a_canonical_revision(mini, phase, revision):
    launch = active_edition(mini)
    path = handoff_record(mini, TODAY, launch, phase=phase)
    record = json.loads(path.read_bytes())
    record.pop("revision")
    put(path, json.dumps(record | revision))
    target = candidate(mini)
    before = assert_tree(mini.config)
    flight = mini.run("status")["in_flight"]
    assert flight["blocked"]
    reason = f"{TODAY}.paper-handoff.json lacks a valid revision"
    assert any(reason in item for item in flight["reasons"])
    rejection = mini.run("switch", target, "--apply", expected=2)
    assert any(reason in item for item in rejection["in_flight"]["reasons"])
    assert assert_tree(mini.config) == before


@pytest.mark.parametrize("day", [TODAY, "2026-12-07"])
def test_handoff_requires_matching_launch_and_settled_work(mini, day):
    launch = active_edition(mini, day)
    now = f"{TODAY}T17:00:00+08:00"
    current = {"phase": "execution" if day == TODAY else "planning"}
    for override in (
        {"day": "2026-12-05"},
        {"launch": "f" * 32},
        {"needs_notice": True},
        {"request_outcome": "unknown"},
        {"status": "pending"},
    ):
        path = handoff_record(mini, day, launch, **current)
        put(path, json.dumps(json.loads(path.read_bytes()) | override))
        assert mini.run("status", now=now)["in_flight"]["blocked"]
    handoff_record(mini, day, launch, **current)
    assert not mini.run("status", now=now)["in_flight"]["blocked"]
    sends = mini.state / f"{day}.paper-handoff-sends.json"
    for outcome, end in (("unknown", 1), ("not_sent", 1), ("sent", None)):
        put(
            sends,
            json.dumps(
                {
                    "token:phase": {
                        "day": day,
                        "revision": "v02",
                        "request_outcome": outcome,
                        "completed_at": end,
                    }
                }
            ),
        )
        assert mini.run("status", now=now)["in_flight"]["blocked"]
    put(
        sends,
        json.dumps(
            {
                "token:phase": {
                    "day": day,
                    "revision": "v02",
                    "request_outcome": "sent",
                    "completed_at": 1,
                }
            }
        ),
    )
    assert not mini.run("status", now=now)["in_flight"]["blocked"]


def test_finished_original_tab_retains_launch_identity(mini):
    launch = active_edition(mini, terminal_state="finished")
    assert not mini.run("status")["in_flight"]["blocked"]
    for mismatch in (
        {"argv": ["codex"]},
        {"cwd": str(mini.home)},
        {"created_ms": 10},
        {"labels": {"herdr.tab": launch["tab"], "herdr.space": "different"}},
    ):
        fake_terminal(mini, launch, "finished", **mismatch)
        flight = mini.run("status")["in_flight"]
        assert flight["blocked"] and any(
            "identity" in reason for reason in flight["reasons"]
        )


@pytest.mark.parametrize("name", ["display.lock", "scheduled-danger-unknown.lock"])
def test_status_checks_held_paper_host_lock_without_writing(mini, name):
    lock = mini.data / "reports/_evidence/.paper-entry" / name
    put(lock, "")
    before = assert_tree(mini.home)
    with lock.open("rb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        flight = mini.run("status")["in_flight"]
        assert flight["blocked"] and any(name in r for r in flight["reasons"])
    assert assert_tree(mini.home) == before


@pytest.mark.parametrize(
    "activity", ["publisher-lock", "untrusted-claims", "pending-publication"]
)
def test_release_blocks_active_publication_without_writing(mini, activity):
    target = candidate(mini)
    claims = mini.data / ".claims"
    lock = claims / f".official-publisher-{TODAY}.lock"
    if activity == "pending-publication":
        marker = mini.data / "reports/_evidence" / TODAY / "publication-pending.json"
        put(marker, "{}")
        reason = marker.name
    else:
        put(lock, "")
        reason = lock.name if activity == "publisher-lock" else ".claims"
        if activity == "untrusted-claims":
            claims.chmod(0o777)
    before = assert_tree(mini.home)

    def assert_blocked():
        flight = mini.run("status")["in_flight"]
        assert flight["blocked"] and any(reason in r for r in flight["reasons"])
        error = mini.run("switch", target, "--apply", expected=2)
        assert any(reason in r for r in error["in_flight"]["reasons"])

    if activity == "publisher-lock":
        with lock.open("rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert_blocked()
        assert not mini.run("status")["in_flight"]["blocked"]
    else:
        assert_blocked()
    assert assert_tree(mini.home) == before


def test_mutation_requires_display_proof_for_changed_upload_digest(mini):
    current = candidate(mini, "activated")
    backup = mini.run("switch", current, "--apply")["backup_dir"]
    target = candidate(mini, "next")
    uploaded_edition(mini, TODAY, current, "a" * 32)
    path = mini.state / f"{TODAY}.upload.json"
    receipt = json.loads(path.read_bytes())
    put(path, json.dumps(receipt | {"sha256": "d" * 64}))
    plan = (("switch", target), ("rollback", backup))
    before = assert_tree(mini.config)
    for command in plan:
        error = mini.run(*command, "--apply", expected=2)
        assert any(
            "differs from frozen report without paper-display.json" in reason
            for reason in error["in_flight"]["reasons"]
        )
        assert assert_tree(mini.config) == before
    put(path, json.dumps(receipt))
    for command in plan:
        assert mini.run(*command)["dry_run"]


@pytest.mark.parametrize("revision", [{}, {"revision": "v2"}, {"revision": None}])
def test_terminal_upload_requires_valid_revision_before_switch(mini, revision):
    target = candidate(mini)
    path = mini.state / f"{TODAY}.upload.json"
    put(
        path,
        json.dumps({"day": TODAY, "release": mini.old, "uploaded": True} | revision),
    )
    before = assert_tree(mini.config)
    report = mini.run("status")["in_flight"]
    assert report["blocked"]
    reason = f"{TODAY}.upload.json has missing or invalid revision"
    assert any(reason in item for item in report["reasons"])
    error = mini.run("switch", target, "--apply", expected=2)
    assert any(reason in item for item in error["in_flight"]["reasons"])
    assert assert_tree(mini.config) == before


@pytest.mark.parametrize("kind", ["dangling-pointer", "file", "link"])
def test_release_blocks_missing_or_non_directory_revision(mini, kind):
    evidence = mini.data / "reports/_evidence" / TODAY
    evidence.mkdir(parents=True)
    if kind == "dangling-pointer":
        put(
            evidence / "latest-revision.json",
            json.dumps(
                {
                    "report_date": TODAY,
                    "revision": "v02",
                }
            ),
        )
        expected = "references a missing report revision"
    else:
        if kind == "file":
            put(evidence / "v02", "")
        else:
            other = evidence / "other"
            other.mkdir()
            (evidence / "v02").symlink_to(other, target_is_directory=True)
        expected = "not a report revision directory"
    flight = mini.run("status")["in_flight"]
    assert flight["blocked"] and any(expected in reason for reason in flight["reasons"])


@pytest.mark.parametrize("stored_day", ["2026-12-01", "bad-day"])
def test_unverified_paper_plan_date_cannot_hide_unknown_attempt(mini, stored_day):
    db = paper_fixture(mini)
    paper_attempt(db, TODAY, "unknown", [{"item": "order", "closes_at": NOW}])
    with sqlite3.connect(db) as writer:
        writer.execute("UPDATE plans SET report_day = ?", (stored_day,))
    writer.close()
    flight = mini.run("status")["in_flight"]
    assert flight["blocked"]
    assert any(
        "unresolved active/unknown paper attempt token" in r for r in flight["reasons"]
    )


def test_switch_requires_reload_for_changed_launchd_plist_before_writes(mini):
    target = host_target(mini)
    mini.schedule([str(mini.config / "run-daily.py")])
    before = assert_tree(mini.config), mini.plist.read_bytes()
    for apply in ((), ("--apply",)):
        error = mini.run(
            "switch", target, "--sync-host", "--with-schedule", *apply, expected=2
        )
        assert "changing the launchd plist requires --reload-launchd" == error["error"]
        assert (assert_tree(mini.config), mini.plist.read_bytes()) == before


@pytest.mark.parametrize("loaded", ["unloaded", "foreign", "third-schedule"])
def test_switch_preflights_loaded_launchd_identity_before_writes(mini, loaded):
    target = host_target(mini)
    mini.schedule([str(mini.config / "run-daily.py")])
    calls = fake_launchctl(mini)
    state = (
        None
        if loaded == "unloaded"
        else {
            "path": "/foreign.plist" if loaded == "foreign" else str(mini.plist),
            "info": plistlib.loads(mini.plist.read_bytes()),
            "new": False,
        }
    )
    if loaded == "third-schedule":
        state["info"]["StartCalendarInterval"] = [{"Minute": 5}]
    put(mini.home / "launchctl.state", json.dumps(state))
    before = assert_tree(mini.config), mini.plist.read_bytes()
    error = mini.run(
        "switch",
        target,
        "--sync-host",
        "--with-schedule",
        "--reload-launchd",
        "--apply",
        expected=2,
    )
    assert "launchd" in error["error"]
    assert "backup_dir" not in error
    assert (assert_tree(mini.config), mini.plist.read_bytes()) == before
    assert [line.split()[0] for line in calls.read_text().splitlines()] == ["print"]


def test_switch_skips_reload_when_verified_plist_is_identical(mini):
    target = host_target(mini)
    mini.schedule([str(mini.config / "run-daily.py")], calendar=[{"Minute": 0}])
    calls = fake_launchctl(mini)
    prior = mini.plist.read_bytes(), mini.plist.stat().st_mode
    receipt = mini.run(
        "switch",
        target,
        "--sync-host",
        "--with-schedule",
        "--reload-launchd",
        "--apply",
    )
    assert receipt["verification"]["sha"] == target
    assert {line.split()[0] for line in calls.read_text().splitlines()} == {"print"}
    assert receipt["launchd_readback"]["reloaded"] is False
    assert receipt["launchd_readback"]["calendar"] == [{"Minute": 0}]
    assert receipt["launchd_readback"]["arguments"] == [
        str(mini.config / "run-daily.py")
    ]
    assert (mini.plist.read_bytes(), mini.plist.stat().st_mode) == prior


def test_rollback_unchanged_plist_requires_loaded_job_even_with_reload_flag(mini):
    target = host_target(mini)
    mini.schedule([str(mini.config / "run-daily.py")], calendar=[{"Minute": 0}])
    calls = fake_launchctl(mini)
    receipt = mini.run(
        "switch",
        target,
        "--sync-host",
        "--with-schedule",
        "--reload-launchd",
        "--apply",
    )
    assert receipt["launchd_readback"]["reloaded"] is False
    backup = receipt["backup_dir"]
    state = mini.home / "launchctl.state"
    loaded = state.read_bytes()
    put(state, "null")
    before = assert_tree(mini.config), mini.plist.read_bytes()
    result = mini.run("rollback", backup, "--reload-launchd", "--apply", expected=2)
    assert "not loaded" in result["error"]
    assert (assert_tree(mini.config), mini.plist.read_bytes()) == before
    put(state, loaded)
    assert (
        mini.run("rollback", backup, "--reload-launchd", "--apply")["launchd_reload"]
        is False
    )
    assert {line.split()[0] for line in calls.read_text().splitlines()} == {"print"}


def installed_schedule_change(mini):
    target = host_target(mini)
    mini.schedule([str(mini.config / "run-daily.py")])
    before = mini.plist.read_bytes()
    fake_launchctl(mini)
    result = mini.run(
        "switch",
        target,
        "--sync-host",
        "--with-schedule",
        "--reload-launchd",
        "--apply",
    )
    return result["backup_dir"], before


def test_rollback_schedule_change_requires_reload_before_writes(mini):
    backup, _ = installed_schedule_change(mini)
    before = assert_tree(mini.config), mini.plist.read_bytes()
    for apply in ((), ("--apply",)):
        error = mini.run("rollback", backup, *apply, expected=2)
        assert (
            error["error"]
            == "rolling back a launchd schedule change requires --reload-launchd"
        )
        assert (assert_tree(mini.config), mini.plist.read_bytes()) == before


@pytest.mark.parametrize("disk_has_candidate", [True, False])
def test_rollback_rejects_third_schedule_before_writes(mini, disk_has_candidate):
    backup, _ = installed_schedule_change(mini)
    calls = fake_launchctl(mini, fail_bootout=not disk_has_candidate)
    if not disk_has_candidate:
        failure = mini.run(
            "rollback", backup, "--reload-launchd", "--apply", expected=2
        )
        assert "bootout" in failure["error"]
    state_path = mini.home / "launchctl.state"
    state = json.loads(state_path.read_bytes())
    state["info"]["StartCalendarInterval"] = [{"Minute": 5}]
    put(state_path, json.dumps(state))
    before = assert_tree(mini.config), mini.plist.read_bytes(), state_path.read_bytes()
    previous_calls = calls.read_text()

    failure = mini.run("rollback", backup, "--reload-launchd", "--apply", expected=2)
    assert "backup does not match" in failure["error"]
    assert (
        assert_tree(mini.config),
        mini.plist.read_bytes(),
        state_path.read_bytes(),
    ) == before
    assert [
        line.split()[0]
        for line in calls.read_text().removeprefix(previous_calls).splitlines()
    ] == ["print"]


@pytest.mark.parametrize("still_loaded", ["candidate", "prior", "unrelated"])
def test_rollback_retry_accepts_candidate_or_already_restored_job(mini, still_loaded):
    backup, prior = installed_schedule_change(mini)
    fake_launchctl(mini, fail_bootout=True)
    first = mini.run("rollback", backup, "--reload-launchd", "--apply", expected=2)
    assert "bootout" in first["error"]
    assert mini.plist.read_bytes() == prior
    state_path = mini.home / "launchctl.state"
    state = json.loads(state_path.read_bytes())
    assert state["info"]["StartCalendarInterval"] == [{"Minute": 0}]
    if still_loaded != "candidate":
        if still_loaded == "prior":
            state["info"] = plistlib.loads(prior)
        else:
            state["info"]["StartCalendarInterval"] = [{"Minute": 5}]
        put(state_path, json.dumps(state))

    result = mini.run(
        "rollback",
        backup,
        "--reload-launchd",
        "--apply",
        expected=2 if still_loaded == "unrelated" else 0,
    )
    if still_loaded != "unrelated":
        assert result["launchd_readback"]["calendar"] == [{"Hour": 8, "Minute": 30}]
        assert result["launchd_readback"]["reloaded"] is (still_loaded == "candidate")
        assert json.loads(state_path.read_bytes())["info"] == plistlib.loads(prior)
    else:
        assert (
            "backup does not match the current installed release transition"
            in result["error"]
        )
        assert json.loads(state_path.read_bytes()) == state
    assert mini.plist.read_bytes() == prior


@pytest.mark.parametrize(
    "problem", ["orphaned-paper-attempt", "missing-attested-manual-ledger"]
)
def test_prune_preserves_snapshots_when_retained_ledger_identity_is_broken(
    mini, problem
):
    candidate_sha = candidate(mini)
    mini.snapshot(candidate_sha)
    if problem == "orphaned-paper-attempt":
        db = paper_fixture(mini)
        paper_attempt(db, TODAY, "unknown", [])
        with sqlite3.connect(db) as writer:
            writer.execute("DELETE FROM plans")
            assert writer.execute("PRAGMA quick_check").fetchall() == [("ok",)]
            assert writer.execute("PRAGMA foreign_key_check").fetchall()
        writer.close()
        reason = "SQLite foreign key check failed"
    else:
        assert not (mini.data / "manual-paper").exists()
        put(mini.state / f"manual-display/latest-{TODAY}.json", "{}")
        reason = "trades.sqlite3"
    failure = mini.run("prune", "--keep", "1", expected=2)
    assert reason in failure["error"]
    assert (mini.releases / candidate_sha).exists()


@pytest.mark.parametrize(
    "suffix,revision",
    [
        ("upload.json", "v2"),
        ("legacy-upload.json", "v2"),
        ("upload.json", ""),
        ("upload.json", True),
        ("legacy-upload.json", 0),
        ("deliveries.json", ["v02"]),
    ],
)
def test_prune_rejects_malformed_typed_receipt_revision(mini, suffix, revision):
    old = candidate(mini)
    mini.snapshot(old)
    put(
        mini.state / f"{TODAY}.{suffix}",
        json.dumps({"day": TODAY, "revision": revision}),
    )
    failure = mini.run("prune", "--keep", "1", expected=2)
    assert "report" in failure["error"] and "revision" in failure["error"]
    assert (mini.releases / old).exists()


@pytest.mark.parametrize("suffix", ["upload.json", "paper-handoff-sends.json"])
def test_prune_rejects_receipt_day_different_from_filename(mini, suffix):
    old = candidate(mini)
    mini.snapshot(old)
    other = "2026-12-05"
    verified_report(mini, other, "v02", old)
    record = {"day": other, "revision": "v02"}
    if suffix == "paper-handoff-sends.json":
        record = {"token:execution": record}
    put(mini.state / f"{TODAY}.{suffix}", json.dumps(record))
    failure = mini.run("prune", "--keep", "1", expected=2)
    assert "receipt day" in failure["error"]
    assert (mini.releases / old).exists()


@pytest.mark.parametrize("suffix", ["upload.json", "paper-handoff-sends.json"])
@pytest.mark.parametrize("field", ["report_day", "report_date", "date"])
def test_prune_rejects_conflicting_date_fields_in_receipt(mini, suffix, field):
    sha = candidate(mini)
    mini.snapshot(sha)
    tomorrow = "2026-12-07"
    verified_report(mini, TODAY, "v02", sha)
    receipt = {"day": tomorrow, field: TODAY, "revision": "v02"}
    if suffix == "paper-handoff-sends.json":
        receipt = {"token:execution": receipt}
    put(mini.state / f"{tomorrow}.{suffix}", json.dumps(receipt))
    rejected = mini.run("prune", "--keep", "1", expected=2)
    assert "receipt day does not match filename" in rejected["error"]
    assert (mini.releases / sha).exists()


def test_prune_rejects_conflicting_date_fields_in_ledger(mini):
    sha = candidate(mini)
    mini.snapshot(sha)
    verified_report(mini, TODAY, "v02", sha)
    path = paper_fixture(mini)
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO positions VALUES ('position', ?)",
            (
                json.dumps(
                    {"report_day": TODAY, "date": "2026-12-07", "revision": "v02"}
                ),
            ),
        )
    db.close()
    error = mini.run("prune", "--keep", "1", expected=2)
    assert "conflicting report day fields" in error["error"]
    assert (mini.releases / sha).exists()


@pytest.mark.parametrize("container", ["delivery", "plan", "reply"])
def test_prune_rejects_nested_day_conflicting_with_enclosing_day(mini, container):
    sha = candidate(mini)
    mini.snapshot(sha)
    tomorrow = "2026-12-07"
    verified_report(mini, TODAY, "v02", sha)
    if container == "delivery":
        put(
            mini.state / f"{tomorrow}.deliveries.json",
            json.dumps({"entries": [{"revision": "v02", "report_day": TODAY}]}),
        )
    else:
        path = paper_fixture(mini)
        conflict = json.dumps({"date": TODAY, "report_version": "v02"})
        with sqlite3.connect(path) as db:
            body = conflict if container == "plan" else json.dumps({"date": tomorrow})
            db.execute(
                "INSERT INTO plans VALUES ('plan', ?, ?, ?)", (tomorrow, body, NOW)
            )
            if container == "reply":
                db.execute(
                    "INSERT INTO replies VALUES ('event', 'plan', ?)", (conflict,)
                )
        db.close()
    failure = mini.run("prune", "--keep", "1", expected=2)
    assert (
        f"nested report day conflicts with enclosing day {tomorrow}" in failure["error"]
    )
    assert (mini.releases / sha).exists()


@pytest.mark.parametrize(
    "body",
    [
        {"origin": {"report": "2026-11-18/v2/opening-digest"}},
        {"origin": {"report": "2026-11-18/opening-digest"}},
        {"origin": {"report": ["2026-11-18/v02/opening-digest"]}},
        {"note": "2026-11-18/v2/opening-digest"},
    ],
)
def test_prune_fails_closed_on_malformed_opening_report_reference(mini, body):
    sha = candidate(mini)
    mini.snapshot(sha)
    verified_report(mini, "2026-11-18", "v02", sha)
    path = paper_fixture(mini)
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO position_history VALUES ('closed', ?, ?)",
            (NOW, json.dumps(body)),
        )
    db.close()
    failure = mini.run("prune", "--keep", "1", expected=2)
    assert "invalid stored report" in failure["error"]
    assert (mini.releases / sha).exists()


@pytest.mark.parametrize("suffix", ["legacy-upload.json", "upload.json"])
def test_prune_requires_identity_for_terminal_upload(mini, suffix):
    sha = candidate(mini)
    mini.snapshot(sha)
    path = mini.state / f"{TODAY}.{suffix}"
    put(path, json.dumps({"day": TODAY, "uploaded": False}))
    assert mini.run("prune", "--keep", "1")["eligible_shas"] == [sha]
    for fields in ({}, {"revision": None}, {"identity": {"owner": sha}}):
        terminal = {"day": TODAY, "uploaded": True, **fields}
        put(path, json.dumps(terminal))
        failure = mini.run("prune", "--keep", "1", expected=2)
        assert suffix in failure["error"]
        assert "no release SHA or revision" in failure["error"]
        assert (mini.releases / sha).is_dir()
    put(path, json.dumps(terminal | {"release": sha}))
    assert mini.run("prune", "--keep", "1")["eligible_shas"] == []
    verified_report(mini, TODAY, "v02", sha)
    put(path, json.dumps({"day": TODAY, "uploaded": True, "revision": "v02"}))
    assert mini.run("prune", "--keep", "1")["eligible_shas"] == []


@pytest.mark.parametrize(
    "argument",
    [
        '--release "$capture_sha"',
        "--unrelated",
        "--release '$report_sha'",
        f'--release "$report_sha" --release={OTHER_SHA}',
        f'--release "$report_sha" 2>/dev/null --release={OTHER_SHA}',
        f'--release "$report_sha" 2>&1 --release={OTHER_SHA}',
        f'--release "$report_sha" --favorite-from capture#2 --release={OTHER_SHA}',
        f'--release "$report_sha" --re"lease"={OTHER_SHA}',
        '--release "$report_sha"-candidate',
        "--release='$report_sha'",
        '--release "$report_sha" && "publish-report" "$root" "$capture_revision"',
    ],
)
def test_publish_report_release_binding_rejects_unverified_invocation(mini, argument):
    target = candidate(mini)
    original = mini.sop.read_text()
    put(mini.sop, original.replace('--release "$report_sha"', argument))
    sop = mini.run("status")["sop"]
    assert not sop["matches_pin"] and sop["bindings"]["publish_release"] == []
    assert any(
        "publish_release" in r
        for r in mini.run("verify", mini.old, expected=2)["failures"]
    )
    mini.run("switch", target, expected=2)


def test_publish_report_release_binding_accepts_pinned_arguments(mini):
    original = mini.sop.read_text()
    for argument in (
        '--release "$report_sha"',
        '--release "${report_sha}"',
        f"--release {mini.old}",
        f'--release "{mini.old}"',
        '--release="$report_sha"',
        f'--release "$report_sha" --favorite-from capture#2 # --release={OTHER_SHA}',
    ):
        put(
            mini.sop,
            original.replace('--release "$report_sha"', argument),
        )
        sop = mini.run("verify", mini.old)["sop"]
        assert sop["matches_pin"] and sop["bindings"]["publish_release"] == [mini.old]


@pytest.mark.parametrize(
    "statement",
    [
        'echo report_sha="{pin}"',
        'printf "%s" "report_sha={pin}" >/dev/null',
        'report_sha="{pin}" true',
        '(report_sha="{pin}")',
        'if true; then report_sha="{pin}"; fi',
        'report_sha="{pin}" | cat',
        'false && report_sha="{pin}"',
        '(false) && report_sha="{pin}"',
        '{{ true; }} || report_sha="{pin}"',
        '(true) | report_sha="{pin}"',
        'report_sha="{pin}" &',
        '{{ report_sha="{pin}"; }}',
        "cat <<- 'END'\n\treport_sha=\"{pin}\"\n\tEND",
        'report_sha="{pin}"\nunset report_sha',
        'report_sha="{pin}"\nunset -v report_sha',
    ],
)
def test_publisher_variable_requires_persistent_shell_assignment(mini, statement):
    original = mini.sop.read_text()
    assignment = f'report_sha="{mini.old}"'
    put(mini.sop, original.replace(assignment, statement.format(pin=mini.old)))
    sop = mini.run("status")["sop"]
    assert sop["bindings"]["publish_release"] == []
    assert not sop["matches_pin"]
    assert any(
        "publish_release" in reason
        for reason in mini.run("verify", mini.old, expected=2)["failures"]
    )


@pytest.mark.parametrize(
    "argument",
    [
        f"--favorite-from $(printf capture) --release={OTHER_SHA}",
        f'--favorite-from "$(printf "%s" "a)b")" --release={OTHER_SHA}',
        f"--favorite-from `printf capture` --release={OTHER_SHA}",
        "--favorite-from $(printf capture)",
        "--favorite-from `printf capture`",
        '--favorite-from "$(printf "%s" "$(printf ")")")"',
        "--favorite-from $((1 + (2)))",
        "> $(printf destination)",
    ],
)
def test_publisher_rejects_command_substitution_in_any_argument(mini, argument):
    original = mini.sop.read_text()
    option = '--release "$report_sha"'
    put(mini.sop, original.replace(option, f"{option} {argument}"))
    sop = mini.run("status")["sop"]
    assert sop["bindings"]["publish_release"] == []
    assert not sop["matches_pin"]
    assert any(
        "publish_release" in reason
        for reason in mini.run("verify", mini.old, expected=2)["failures"]
    )


def fenced_sop(mini):
    original = mini.sop.read_text().splitlines()
    return "\n".join(
        [
            "# Mini daily release",
            f"解释器使用 `trend_python={mini.sop_python}`。"
            "调用 `publish-report` 发布。",
            original[3],
            original[-1],
            "```sh",
            *original[:3],
            "```",
            "~~~bash",
            '"$trend_python" "$private_entry_groups_dir/collection.py" "$root"',
            "~~~",
            "```sh",
            '"$trend_python" "$private_entry_groups_dir/generate.py" '
            'held-exit-targets "$root"',
            "```",
            "```sh",
            '"$trend_python" "$private_entry_groups_dir/generate.py" '
            '--service-dir "$service_dir" '
            'publish-report "$root" "$capture_revision" --release "$report_sha"',
            "```",
            "",
        ]
    )


def test_fenced_sop_requires_executable_binding_and_uses_prose_for_drift(mini):
    source = fenced_sop(mini)
    put(mini.sop, source)
    assert mini.run("verify", mini.old)["sop"]["matches_pin"]

    assignment = f'report_sha="{mini.old}"'
    prose_only = source.replace(assignment + "\n", "") + f"\n说明 `{assignment}`\n"
    put(mini.sop, prose_only)
    sop = mini.run("status")["sop"]
    assert sop["bindings"]["report_sha"] == [mini.old]
    assert sop["bindings"]["publish_release"] == []
    assert not sop["matches_pin"]

    put(mini.sop, source + "\n已过期 `trend_python=/usr/bin/false`。\n")
    assert mini.run("status")["sop"]["trend_python"] is None
    mini.run("verify", mini.old, expected=2)

    put(mini.sop, source + "```sh\n# unclosed shell block\n")
    sop = mini.run("status")["sop"]
    assert not sop["matches_pin"]


def test_ordinary_sop_arguments_and_heredocs_do_not_contribute_bindings(mini):
    original = mini.sop.read_text()
    extras = (
        f'printf "%s" "report_sha={OTHER_SHA}" >/dev/null\n'
        f"cat <<'END'\nreport_sha={OTHER_SHA}\n"
        'publish-report "$root" "$capture_revision" --release unmatched\nEND\n'
        "unset -f report_sha\n"
    )
    original = original.replace(
        'publish-report "$root"', extras + 'publish-report "$root"'
    )
    put(mini.sop, original)
    sop = mini.run("verify", mini.old)["sop"]
    assert sop["bindings"]["report_sha"] == [mini.old]
    assert sop["bindings"]["publish_release"] == [mini.old]


PUBLISH = 'publish-report "$root" "$capture_revision" --release "$report_sha"'


def replace_sop_publisher(mini, statement):
    source = mini.sop.read_text()
    start = source.index('publish-report "$root"')
    end = source.index("\n", source.index('--release "$report_sha"', start))
    put(mini.sop, source[:start] + statement + source[end:])


@pytest.mark.parametrize(
    "statement",
    [
        f'printf "%s" {PUBLISH}',
        f"echo {PUBLISH}",
        "python3 -c 'publish-report' --release \"$report_sha\"",
        f"if true; then {PUBLISH}; fi",
        f"({PUBLISH})",
        f"{{ {PUBLISH}; }}",
        f"false && {PUBLISH}",
        f"true || {PUBLISH}",
        f"! {PUBLISH}",
        f"{PUBLISH} &",
        f"{PUBLISH} | cat",
        f'python3 "$private_entry_groups_dir/generate.py" --unknown fake {PUBLISH}',
    ],
)
def test_sop_requires_real_top_level_publisher_invocation(mini, statement):
    replace_sop_publisher(mini, statement)
    sop = mini.run("status")["sop"]
    assert sop["bindings"]["publish_release"] == []
    assert not sop["matches_pin"]
    assert any(
        "publish_release" in problem
        for problem in mini.run("verify", mini.old, expected=2)["failures"]
    )


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        'command -p env -i TEST=value "$trend_python" -B '
        '"$private_entry_groups_dir/generate.py" --service-dir "$service_dir" ',
        'exec -- python3 -u "$private_entry_groups_dir/generate.py" '
        '--service-dir="$service_dir" ',
        "/usr/bin/env -iuRAY_BATCH09_UNUSED TEST=value ",
    ],
)
def test_sop_verifies_direct_and_supported_runner_publishers(mini, prefix):
    replace_sop_publisher(mini, prefix + PUBLISH)
    sop = mini.run("verify", mini.old)["sop"]
    assert sop["bindings"]["publish_release"] == [mini.old]


@pytest.mark.parametrize(
    "nested_release",
    ["", f"--release={OTHER_SHA}", '--release "$report_sha" --release "$report_sha"'],
)
def test_valid_top_level_publisher_does_not_hide_an_invalid_nested_one(
    mini, nested_release
):
    replace_sop_publisher(
        mini, PUBLISH + f"; if false; then publish-report {nested_release}; fi"
    )
    assert mini.run("status")["sop"]["bindings"]["publish_release"] == []


@pytest.mark.parametrize(
    "extra",
    [
        f"--note {{ }} --release={OTHER_SHA}",
        f"--note {{ --release={OTHER_SHA}",
    ],
)
def test_publisher_mid_command_braces_do_not_hide_conflicting_release(mini, extra):
    replace_sop_publisher(mini, f"{PUBLISH} {extra}")
    sop = mini.run("status")["sop"]
    assert sop["bindings"]["publish_release"] == []
    assert not sop["matches_pin"]


@pytest.mark.parametrize(
    "statement",
    [
        f'eval "report_sha={OTHER_SHA}"',
        ". /tmp/override.sh",
        "source /tmp/override.sh",
    ],
)
def test_sop_rejects_dynamic_shell_evaluation(mini, statement):
    put(mini.sop, mini.sop.read_text() + f"\n{statement}\n")
    sop = mini.run("status")["sop"]
    assert not sop["matches_pin"]
    assert sop["bindings"]["publish_release"] == []
    mini.run("verify", mini.old, expected=2)


def test_verify_rejects_plain_string_service_root(mini):
    source = str(mini.releases / mini.old / "services/trend_v3")
    put(mini.pin, mini.pin.read_text().replace(f"Path({source!r})", repr(source)))
    assert "SERVICE_ROOT" in mini.run("verify", mini.old, expected=2)["error"]


@pytest.mark.parametrize(
    "assignment,reason",
    [
        (f"report_sha={OTHER_SHA}", "report_sha"),
        ("export report_sha=invalid", "report_sha"),
        ("trend_python=/usr/bin/false", "interpreters"),
        ("export trend_python=/usr/bin/false", "interpreters"),
        ("export other=value trend_python=/usr/bin/false", "interpreters"),
        (f"other=value report_sha={OTHER_SHA}", "report_sha"),
    ],
)
def test_verify_rejects_conflicting_unquoted_sop_assignments(mini, assignment, reason):
    put(mini.sop, mini.sop.read_text() + f"\n{assignment} # later assignment\n")
    error = mini.run("verify", mini.old, expected=2)
    assert any(reason in detail for detail in error["failures"])


@pytest.mark.parametrize(
    "assignment",
    [
        f"if true; then report_sha={OTHER_SHA}; fi",
        f"readonly report_sha={OTHER_SHA}",
        f'readonly "report_sha={OTHER_SHA}"',
        f'export "report_sha={OTHER_SHA}"',
    ],
)
def test_verify_counts_sop_assignments_after_shell_keywords(mini, assignment):
    original = mini.sop.read_text()
    put(
        mini.sop,
        original.replace(
            'publish-report "$root"', assignment + '\npublish-report "$root"'
        ),
    )
    sop = mini.run("status")["sop"]
    assert sop["bindings"]["report_sha"] == sorted([mini.old, OTHER_SHA])
    assert not sop["matches_pin"]
    assert any(
        "report_sha" in reason
        for reason in mini.run("verify", mini.old, expected=2)["failures"]
    )


@pytest.mark.parametrize("placement", ["after", "inline-prefix"])
def test_verify_requires_report_sha_assignment_before_publisher_expansion(
    mini, placement
):
    original = mini.sop.read_text()
    assignment = f'report_sha="{mini.old}"\n'
    assert assignment in original
    delayed = original.replace(assignment, "")
    if placement == "after":
        delayed += assignment
    else:
        delayed = delayed.replace(
            "publish-report ", assignment.rstrip() + " publish-report "
        )
    put(mini.sop, delayed)
    sop = mini.run("status")["sop"]
    assert sop["bindings"]["report_sha"] == [mini.old]
    assert sop["bindings"]["publish_release"] == []
    assert any(
        "publish_release" in reason
        for reason in mini.run("verify", mini.old, expected=2)["failures"]
    )
    put(mini.sop, delayed.replace('"$report_sha"', mini.old))
    assert mini.run("verify", mini.old)["sop"]["matches_pin"]


def test_sop_comment_backslash_cannot_hide_next_assignment(mini):
    original = mini.sop.read_text()
    conflict = "# A shell comment ending with " + "\\" + f"\nreport_sha={OTHER_SHA}\n"
    put(
        mini.sop,
        original.replace('publish-report "$root"', conflict + 'publish-report "$root"'),
    )
    sop = mini.run("status")["sop"]
    assert sop["bindings"]["report_sha"] == sorted([mini.old, OTHER_SHA])
    assert not sop["matches_pin"]


@pytest.mark.parametrize("late_import", [False, True])
def test_verify_requires_path_import_before_service_root(mini, late_import):
    import_line = "from pathlib import Path\n"
    bindings = mini.pin.read_text().removeprefix(import_line)
    put(mini.pin, bindings + (import_line if late_import else ""))
    error = mini.run("verify", mini.old, expected=2)
    assert "Path must be imported before SERVICE_ROOT" in error["error"]


@pytest.mark.parametrize("form", ["two-arg-missing", "one-arg-non-executable"])
def test_verify_checks_scheduled_launcher_for_each_argv_form(mini, form):
    path = mini.config / "run-daily.py"
    if form == "two-arg-missing":
        if path.exists():
            path.unlink()
    else:
        mini.schedule([str(path)])
        put(path, f"#!{mini.python}\n")
    failure = mini.run("verify", mini.old, expected=2)
    assert "run-daily.py" in failure["error"] or "executable" in failure["error"]


@pytest.mark.parametrize("change", ["new-run", "new-attempt"])
def test_switch_reconfirms_latest_eligible_main_run_at_gate_end(mini, change):
    target = candidate(mini)
    ci_fixture(mini, target, newer=change)
    before = assert_tree(mini.config)
    failure = mini.run("switch", target, "--apply", expected=2)
    assert "CI" in failure["error"] and "latest" in failure["error"]
    assert assert_tree(mini.config) == before


def test_switch_fsyncs_backup_directories_before_installing_pin(
    mini, monkeypatch, capsys
):
    target = candidate(mini)
    synced = set()
    fsync, replace = os.fsync, os.replace
    observed = []

    def record(fd):
        info = os.fstat(fd)
        synced.add((info.st_dev, info.st_ino))
        return fsync(fd)

    def probe(source, destination, *args, **kwargs):
        if Path(destination) == mini.pin:
            backups = mini.config / "release-backups"
            pointer = backups / "latest-transition.json"
            slots = json.loads(pointer.read_bytes())
            assert slots["applied"] is None
            transition = slots["pending"]
            assert pointer.stat().st_mode & 0o777 == 0o600
            directory = backups / transition["backup"]
            manifest = json.loads((directory / "backup-manifest.json").read_bytes())
            assert manifest["transition_id"] == transition["transition_id"]
            paths = [
                backups,
                directory,
                *(d for d in directory.rglob("*") if d.is_dir()),
            ]
            for path in paths:
                info = path.stat()
                assert (info.st_dev, info.st_ino) in synced, path
            observed.append(destination)
        return replace(source, destination, *args, **kwargs)

    monkeypatch.setattr(os, "fsync", record)
    monkeypatch.setattr(os, "replace", probe)
    assert release_entry(mini, monkeypatch, capsys, "switch", target, "--apply")[
        "applied"
    ]
    assert observed == [mini.pin]


@pytest.mark.parametrize("table", ["replies", "exit_receipts"])
def test_prune_inherits_report_day_for_paper_foreign_key_references(mini, table):
    referenced = candidate(mini, "referenced edition")
    mini.snapshot(referenced)
    unreferenced = candidate(mini, "independent snapshot")
    mini.snapshot(unreferenced)
    day = "2026-11-18"
    verified_report(mini, day, "v05", referenced)
    db_path = paper_fixture(mini)
    paper_attempt(db_path, day, "settled", [])
    if table == "replies":
        insert = "INSERT INTO replies VALUES ('event', 'plan', ?)"
    else:
        insert = "INSERT INTO exit_receipts VALUES ('token', 'stamp', ?)"
    valid_body = json.dumps({"report_version": "v05"})
    update = f"UPDATE {table} SET body = ?"
    with sqlite3.connect(db_path) as db:
        db.execute(insert, (valid_body,))
    db.close()

    preview = mini.run("prune", "--keep", "1")
    snapshots = {row["sha"]: row for row in preview["snapshots"]}
    assert (
        "paper_and_kelly_opening_reference" in snapshots[referenced]["protect_reasons"]
    )
    assert preview["eligible_shas"] == [unreferenced]
    assert snapshots[unreferenced]["eligible_for_prune"]
    assert mini.run("status")["snapshot_scan_error"] is None

    with sqlite3.connect(db_path) as db:
        db.execute(update, (json.dumps({"report_version": "v2"}),))
    db.close()
    rejected = mini.run("prune", "--keep", "1", expected=2)
    assert "invalid stored report date or revision" in rejected["error"]
    assert all((mini.releases / sha).is_dir() for sha in (referenced, unreferenced))


@pytest.mark.parametrize("unrelated_parent", [None, "null-plan", "null-attempt"])
def test_prune_rejects_paper_revision_without_day_or_foreign_key(
    mini, unrelated_parent
):
    sha = candidate(mini)
    mini.snapshot(sha)
    day = "2026-11-18"
    verified_report(mini, day, "v05", sha)
    db_path = paper_fixture(mini)
    if unrelated_parent == "null-attempt":
        paper_attempt(db_path, day, "settled", [])
    with sqlite3.connect(db_path) as db:
        if unrelated_parent == "null-plan":
            db.execute("INSERT INTO plans VALUES (NULL, ?, '{}', ?)", (day, NOW))
        elif unrelated_parent == "null-attempt":
            db.execute("UPDATE attempts SET token = NULL")
        db.execute(
            "INSERT INTO positions VALUES ('position', ?)",
            (json.dumps({"report_version": "v05"}),),
        )
    db.close()
    rejected = mini.run("prune", "--keep", "1", expected=2)
    assert "invalid stored report date or revision" in rejected["error"]
    assert (mini.releases / sha).is_dir()
