"""Inspect and manage the Mini's scheduled Trend V3 release."""

import argparse
import ast
import fcntl
import hashlib
import importlib.util
import json
import os
import plistlib
import re
import shlex
import sqlite3
import stat
import subprocess
import sys
import tempfile
import tomllib
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.parsers.expat import ExpatError
from zoneinfo import ZoneInfo

SHA = re.compile(r"[0-9a-f]{40}")
SHA_REFERENCE = re.compile(r"(?<![0-9a-fA-F])[0-9a-f]{40}(?![0-9a-fA-F])")
REPORT_REFERENCE = re.compile(r"(?<![\d-])(\d{4}-\d{2}-\d{2})/(v[0-9]{2,})(?![\w-])")
STATE_REFERENCES = (
    "launch.json",
    "deliveries.json",
    "upload.json",
    "companion.json",
    "paper-handoff.json",
)
PAPER_TABLES = ("plans", "positions", "position_history", "attempts")
TAIPEI = ZoneInfo("Asia/Taipei")
SERVICE = Path("services/trend_v3")
GITHUB_REPO = "repos/raymizzou/open_trader"
BACKUP_MANIFEST = "backup-manifest.json"
SOP_FILE = "daily-report-sop.md"
RELEASE_FILE = "daily_release.py"
LAUNCHER = "run-daily.py"
JOB = "com.ray.trend507-daily"
BINDINGS = {
    "snapshot_paths": re.compile(r"skill-releases/([0-9a-f]{40})/"),
    "report_sha": re.compile(r"""(?m)^\s*report_sha=["']([0-9a-f]{40})["']"""),
    "evidence_source": re.compile(r"raymizzou/open_trader@([0-9a-f]{40})\b"),
}
SOP_PYTHON = re.compile(r"""(?m)^\s*trend_python=(?:"([^"\n]+)"|'([^'\n]+)')""")
STATE_FILE_CHECKS = {
    "upload.json": lambda value: value.get("uploaded") is True
    and value.get("manual_delivery") != "pending",
    "host-status.json": lambda value: value.get("status") == "uploaded",
    "companion.json": lambda value: value.get("status") == "stopped",
    "paper-handoff.json": lambda value: value.get("status") == "displayed"
    and value.get("needs_notice") is not True
    and value.get("request_outcome") not in ("unknown", "not_sent"),
}
REVISION = re.compile(r"v[0-9]{2,}")
PENDING_PROBE = """
import json
import sqlite3
import sys
from contextlib import closing, nullcontext
from pathlib import Path

root = Path(sys.argv[1])
database = root / "reports/_evidence/.paper-entry/state.sqlite3"
uri = database.as_uri() + "?mode=ro"
with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    active = db.execute(
        "SELECT plans.id FROM attempts LEFT JOIN plans ON plans.id = attempts.plan "
        "WHERE attempts.state IN ('active', 'unknown') "
        "AND (plans.report_day = ? OR plans.id IS NULL)", (sys.argv[2],),
    ).fetchall()
    if any(row[0] is None for row in active):
        raise ValueError("active or unknown attempt has no retained plan")
    deadline = None
    if active:
        import trend_v3.paper_store as paper_store

        def read_only_transaction(path):
            if path != database:
                raise ValueError("unexpected database for previous day's pending work")
            return nullcontext(db)

        # Reuse the active snapshot's time calculation without opening a writer
        # or running its normal paper-store migrations.
        paper_store.transaction = read_only_transaction
        from trend_v3.paper_report import pending_until

        deadline = pending_until(root, sys.argv[2], sys.argv[3])
print(json.dumps(deadline.isoformat() if deadline is not None else None))
"""
PROBE = """
import json
import sys
from importlib.metadata import distribution
from pathlib import Path

requirements = json.loads(sys.argv[1])
if list(sys.version_info[:3]) < requirements["python"]:
    raise SystemExit("Python version is below requires-python")
for name in requirements["dependencies"]:
    distribution(name)
module = None
if requirements["source"] is not None:
    import trend_v3
    path = Path(trend_v3.__file__).resolve(strict=True)
    if not path.is_relative_to(requirements["source"]):
        raise SystemExit("trend_v3 resolved outside the selected snapshot")
    module = str(path)
print(json.dumps({"python": list(sys.version_info[:3]), "module": module}))
"""


class ReleaseError(ValueError):
    def __init__(self, message, **details):
        super().__init__(message)
        self.details = details


def prepare_module():
    spec = importlib.util.spec_from_file_location(
        "trend_host_prepare", Path(__file__).with_name("prepare.py")
    )
    module = importlib.util.module_from_spec(spec)
    # Execute the repository helper without creating bytecode in a release snapshot.
    exec(compile(Path(spec.origin).read_bytes(), spec.origin, "exec"), module.__dict__)
    return module


PREPARE = prepare_module()


def valid_sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def require_sha(value):
    if not valid_sha(value):
        raise ReleaseError("expected a full lowercase 40-hex commit SHA")


def trusted_bytes(path, limit=1_048_576):
    if path.resolve(strict=True) != path:
        raise ReleaseError(f"{path} is not canonical")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
            or info.st_size > limit
        ):
            raise ReleaseError(f"{path} is not an owner-controlled regular file")
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ReleaseError(f"{path} exceeds the read limit")
        return raw


def exists(path):
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def list_directory(path):
    if not exists(path):
        return []
    if path.resolve(strict=True) != path:
        raise ReleaseError(f"{path} is not canonical")
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o022
    ):
        raise ReleaseError(f"{path} is not an owner-controlled directory")
    return sorted(path.iterdir())


def process(argv, *, env=None, check=True):
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        check=check,
        timeout=30,
        env=env,
    )


def git(path, *args, check=True):
    return process(
        ["git", "-C", str(path), *args],
        check=check,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )


def github_api(endpoint, *, collection=None):
    args = ["gh", "api"]
    if collection:
        args.extend(("--paginate", "--slurp"))
    response = json.loads(
        process(
            [*args, f"{GITHUB_REPO}/{endpoint}"],
            env={**os.environ, "GH_NO_UPDATE_NOTIFIER": "1"},
        ).stdout
    )
    if collection:
        return [item for page in response for item in page[collection]]
    return response


def verify_main_ci(sha):
    """Bind the required check to the latest eligible main workflow attempt."""
    try:
        ref = github_api("git/ref/heads/main")
        tip = ref["object"]["sha"]
        if ref["ref"] != "refs/heads/main" or not valid_sha(tip):
            raise ReleaseError("CI could not establish the live GitHub main branch")
        if tip != sha:
            comparison = github_api(f"compare/{sha}...{tip}")
            if (
                comparison["status"] != "ahead"
                or comparison["merge_base_commit"]["sha"] != sha
            ):
                raise ReleaseError("CI target is not on GitHub main")
        runs = github_api(
            f"actions/workflows/ci.yml/runs?branch=main&head_sha={sha}&per_page=100",
            collection="workflow_runs",
        )
        eligible = [
            run
            for run in runs
            if run["event"] in ("push", "workflow_dispatch")
            and run["head_branch"] == "main"
            and run["head_sha"] == sha
            and run["path"] == ".github/workflows/ci.yml"
        ]
        if not eligible:
            raise ReleaseError("CI has no eligible exact-SHA GitHub main run")
        selected = max(eligible, key=lambda run: (run["created_at"], run["id"]))
        run_id = selected["id"]
        endpoint = f"actions/runs/{run_id}"
        run = github_api(endpoint)
        identity = (
            "id",
            "head_sha",
            "head_branch",
            "event",
            "path",
            "run_attempt",
            "check_suite_id",
        )
        if any(run[key] != selected[key] for key in identity) or not successful(run):
            raise ReleaseError(
                "latest exact-SHA main CI run is changing or unsuccessful"
            )
        attempt = run["run_attempt"]
        if type(attempt) is not int or attempt < 1:
            raise ReleaseError("CI run attempt was not identified")
        jobs = github_api(
            f"{endpoint}/attempts/{attempt}/jobs?per_page=100",
            collection="jobs",
        )
        suite = run["check_suite_id"]
        checks = github_api(
            f"check-suites/{suite}/check-runs?filter=latest&per_page=100",
            collection="check_runs",
        )
        jobs = [job for job in jobs if job["name"] == "required"]
        checks = [item for item in checks if item["name"] == "required"]
        if len(jobs) != 1 or len(checks) != 1:
            raise ReleaseError("CI required job or check is missing or ambiguous")
        job, check = jobs[0], checks[0]
        expected_url = f"https://api.github.com/{GITHUB_REPO}/check-runs/{check['id']}"
        if (
            not all(
                item["head_sha"] == sha and successful(item) for item in (job, check)
            )
            or check["app"]["id"] != 15368
            or check["check_suite"]["id"] != suite
            or job["run_id"] != run_id
            or job["check_run_url"] != expected_url
            or github_api(endpoint) != run
        ):
            raise ReleaseError(
                "CI required check does not prove this exact main run succeeded"
            )
    except ReleaseError:
        raise
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as e:
        raise ReleaseError(f"CI verification is unavailable: {e}") from e
    return {"run_id": run_id, "run_attempt": attempt, "check_run_id": check["id"]}


def successful(receipt):
    return receipt["status"] == "completed" and receipt["conclusion"] == "success"


def atomic_file(path, raw, mode):
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def reload_launchd(plist):
    domain = f"gui/{os.geteuid()}"
    service = f"{domain}/{JOB}"

    def require_loaded_path():
        loaded = process(["launchctl", "print", service]).stdout
        if not re.search(rf"(?m)^\s*path = {re.escape(str(plist))}\s*$", loaded):
            raise ReleaseError("launchd readback does not identify the installed plist")

    require_loaded_path()
    process(["launchctl", "bootout", service])
    process(["launchctl", "bootstrap", domain, str(plist)])
    require_loaded_path()
    return {"service": service, "plist": str(plist)}


def release_bytes(sha, service, space):
    return (
        "from pathlib import Path\n"
        f"PIN = {sha!r}\nSERVICE_ROOT = Path({str(service)!r})\nSPACE_ID = {space!r}\n"
    ).encode()


def file_version(path):
    if not exists(path):
        return None
    raw = trusted_bytes(path)
    return raw, stat.S_IMODE(path.lstat().st_mode)


def install_version(path, version):
    if version is None:
        path.unlink(missing_ok=True)
    else:
        atomic_file(path, *version)


def update_files(updates, prior):
    touched = []
    try:
        for path, version in updates.items():
            if file_version(path) != prior[path]:
                raise ReleaseError(
                    f"installed file changed during release operation: {path}"
                )
            install_version(path, version)
            touched.append(path)
    except (OSError, ValueError) as error:
        problems = []
        for path in reversed(touched):
            try:
                if file_version(path) != updates[path]:
                    raise ReleaseError(f"{path} changed after installation")
                install_version(path, prior[path])
            except (OSError, ValueError) as recovery:
                problems.append(str(recovery))
        if problems:
            raise ReleaseError(str(error), recovery_failures=problems) from error
        raise


def parse_release(raw):
    values = {}
    for node in ast.parse(raw).body:
        if isinstance(node, ast.ImportFrom) and (
            node.level == 0
            and node.module == "pathlib"
            and [(item.name, item.asname) for item in node.names] == [("Path", None)]
        ):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            raise ReleaseError("daily_release.py has an unsupported binding")
        target = node.targets[0]
        if not isinstance(target, ast.Name) or target.id in values:
            raise ReleaseError("daily_release.py has an ambiguous binding")
        value = node.value
        if (
            target.id == "SERVICE_ROOT"
            and isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id == "Path"
            and len(value.args) == 1
            and not value.keywords
        ):
            value = value.args[0]
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            raise ReleaseError(f"daily_release.py has invalid {target.id}")
        values[target.id] = value.value
    if values.keys() != {"PIN", "SERVICE_ROOT", "SPACE_ID"}:
        raise ReleaseError("daily_release.py bindings are incomplete or unrecognized")
    require_sha(values["PIN"])
    if not re.fullmatch(r"sp[0-9a-f]+", values["SPACE_ID"]):
        raise ReleaseError("daily_release.py has an invalid SPACE_ID")
    return values


def sop_details(path, content, pin):
    bindings = {
        key: sorted(set(pattern.findall(content))) for key, pattern in BINDINGS.items()
    }
    snapshot_path = BINDINGS["snapshot_paths"]
    bindings["git_verify"] = sorted(
        {
            sha
            for line in content.splitlines()
            if "git -C" in line
            for sha in SHA_REFERENCE.findall(snapshot_path.sub("", line))
        }
    )
    interpreters = {first or second for first, second in SOP_PYTHON.findall(content)}
    return {
        "path": str(path),
        "present": exists(path),
        "bindings": bindings,
        "trend_python": next(iter(interpreters)) if len(interpreters) == 1 else None,
        "matches_pin": all(shas == [pin] for shas in bindings.values()),
    }


def launchd_details(path, raw, launcher, launcher_raw=None):
    try:
        plist = plistlib.loads(raw)
    except (ValueError, ExpatError) as e:
        raise ReleaseError("launchd plist could not be parsed") from e
    if not isinstance(plist, dict) or plist.get("Label") != JOB:
        raise ReleaseError("launchd daily job label does not match")
    argv = plist.get("ProgramArguments", [])
    if argv == [str(launcher)]:
        if launcher_raw is None:
            launcher_raw = PREPARE.trusted_config_bytes(launcher)
        shebang = launcher_raw.splitlines()[0].decode() if launcher_raw else ""
        words = shlex.split(shebang[2:]) if shebang.startswith("#!") else []
        if len(words) != 1 or words[0] in ("/usr/bin/env", "/bin/env"):
            raise ReleaseError(
                "launchd launcher must have a direct interpreter shebang"
            )
        interpreter = words[0]
    elif (
        isinstance(argv, list)
        and len(argv) == 2
        and isinstance(argv[0], str)
        and argv[1] == str(launcher)
    ):
        interpreter = argv[0]
    else:
        raise ReleaseError(
            "launchd ProgramArguments do not identify the scheduled launcher"
        )
    if plist.get("Program", argv[0]) != argv[0]:
        raise ReleaseError("launchd Program disagrees with ProgramArguments")
    return {
        "path": str(path),
        "ProgramArguments": argv,
        "interpreter": interpreter,
        "StartCalendarInterval": plist.get("StartCalendarInterval"),
    }


def reject_duplicate_keys(pairs):
    data = {}
    for name, value in pairs:
        if name in data:
            raise ReleaseError(f"duplicate JSON key: {name}")
        data[name] = value
    return data


def json_object(raw):
    def reject_constant(name):
        raise ReleaseError(f"invalid JSON constant: {name}")

    value = json.loads(
        raw, object_pairs_hook=reject_duplicate_keys, parse_constant=reject_constant
    )
    if not isinstance(value, dict):
        raise ReleaseError("JSON must be an object")
    return value


def read_json(path):
    return json_object(trusted_bytes(path))


def validate_readonly_database(path):
    if path.resolve(strict=True) != path:
        raise ReleaseError(f"{path} is not canonical")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
        ):
            raise ReleaseError(f"{path} is not an owner-controlled database")
        header = stream.read(100)
    if header[:16] != b"SQLite format 3\x00":
        raise ReleaseError(f"{path} has an invalid SQLite header")
    # The ledgers use rollback journals. WAL readers can write shared memory.
    if header[18:20] != b"\x01\x01" or exists(path.with_name(path.name + "-wal")):
        raise ReleaseError(f"{path} cannot be inspected without SQLite WAL state")


def trusted_report_reference(report_day, revision):
    if (
        not isinstance(report_day, str)
        or not isinstance(revision, str)
        or not REVISION.fullmatch(revision)
        or date.fromisoformat(report_day).isoformat() != report_day
    ):
        raise ReleaseError("invalid stored report date or revision")
    return report_day, revision


def scan_references(value, commits, reports, report_day=None):
    if isinstance(value, str):
        commits.update(SHA_REFERENCE.findall(value))
        for day, revision in REPORT_REFERENCE.findall(value):
            reports.add(trusted_report_reference(day, revision))
    elif isinstance(value, list):
        for item in value:
            scan_references(item, commits, reports, report_day)
    elif isinstance(value, dict):
        day = next(
            (
                value[key]
                for key in ("report_day", "report_date", "date")
                if key in value
            ),
            report_day,
        )
        for field in ("report_version", "revision", "report_revision"):
            revision = value.get(field)
            if day and isinstance(revision, str) and REVISION.fullmatch(revision):
                reports.add(trusted_report_reference(day, revision))
            elif day and type(revision) is int and revision > 0:
                reports.add(trusted_report_reference(day, f"v{revision:02d}"))
        for key, item in value.items():
            scan_references(key, commits, reports)
            scan_references(item, commits, reports, day)


def sqlite_references(path, tables=None):
    commits, reports = set(), set()
    try:
        validate_readonly_database(path)
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            if [row[0] for row in db.execute("PRAGMA quick_check")] != ["ok"]:
                raise ReleaseError("SQLite integrity check failed")
            present = {
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_schema "
                    "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            for table in sorted(
                present if tables is None else present.intersection(tables)
            ):
                identifier = '"' + table.replace('"', '""') + '"'
                for record in db.execute(f"SELECT * FROM {identifier}"):
                    values = dict(record)
                    for key, value in values.items():
                        if key == "body":
                            values[key] = json_object(value)
                        elif isinstance(value, str) and value.lstrip().startswith(
                            ("{", "[")
                        ):
                            values[key] = json.loads(
                                value, object_pairs_hook=reject_duplicate_keys
                            )
                    scan_references(values, commits, reports)
    except (OSError, ValueError, TypeError, sqlite3.Error) as e:
        raise ReleaseError(f"{path}: {e}") from e
    return commits, reports


def held_lock(path):
    if path.resolve(strict=True) != path:
        raise ReleaseError(f"{path} is not canonical")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
        ):
            raise ReleaseError(f"{path} is not an owner-controlled lock")
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def verified_report_commits(evidence, after=-1):
    for child in list_directory(evidence):
        if not REVISION.fullmatch(child.name) or int(child.name[1:]) <= after:
            continue
        verification = child / "report-verification.json"
        if not exists(verification):
            continue
        info = read_json(verification)
        if info.get("status") != "reader_verified":
            continue
        source = info.get("source")
        commit = source.get("commit") if isinstance(source, dict) else None
        if not valid_sha(commit):
            raise ReleaseError(f"{verification} lacks a verified source commit")
        yield child.name, commit


def newer_evidence(evidence, pin, uploaded):
    uploaded_revision = (
        uploaded.get("revision") if uploaded.get("uploaded") is True else None
    )
    sequence = (
        int(uploaded_revision[1:])
        if isinstance(uploaded_revision, str) and REVISION.fullmatch(uploaded_revision)
        else -1
    )
    return next(
        (
            revision
            for revision, commit in verified_report_commits(evidence, sequence)
            if commit == pin
        ),
        None,
    )


def prior_release_receipts(evidence, pin, state):
    commits = {commit for _, commit in verified_report_commits(evidence)}
    if not commits or pin in commits:
        return False
    references = set()
    for key in (
        "deliveries.json",
        "paper-handoff.json",
        "upload.json",
        "host-status.json",
    ):
        scan_references(state.get(key), references, set())
    return pin not in references


def inspect_snapshot(path):
    if path.is_symlink() or path.resolve(strict=True) != path:
        raise ReleaseError(f"{path} is not a canonical Git snapshot")
    if Path(git(path, "rev-parse", "--show-toplevel").stdout.strip()) != path:
        raise ReleaseError(f"{path} is not the root of a Git snapshot")
    head = git(path, "rev-parse", "HEAD").stdout.strip()
    status = git(
        path,
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--ignore-submodules=none",
    )
    return head == path.name, not status.stdout


def require_snapshot(path):
    head_matches, clean = inspect_snapshot(path)
    if not head_matches or not clean:
        raise ReleaseError(
            f"snapshot {path.name} must have the expected HEAD and be clean"
        )


def require_detached_snapshot(path):
    require_snapshot(path)
    branch = git(path, "symbolic-ref", "-q", "HEAD", check=False)
    if branch.returncode != 1:
        raise ReleaseError(f"snapshot {path.name} must have a detached HEAD")


def validate_source(source):
    if source.resolve(strict=True) != source or not source.is_dir():
        raise ReleaseError("snapshot source directory is not canonical")
    return source


def interpreters(project_text, launchd_python, sop_python, source):
    project = tomllib.loads(project_text)["project"]
    requirement = project.get("requires-python", "")
    match = (
        re.fullmatch(r">=\s*(\d+)\.(\d+)(?:\.(\d+))?", requirement)
        if isinstance(requirement, str)
        else None
    )
    if not match:
        raise ReleaseError("unsupported requires-python declaration")
    dependencies = project.get("dependencies", [])
    if not isinstance(dependencies, list):
        raise ReleaseError("dependencies must be an array")
    names = []
    for item in dependencies:
        name = (
            re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", item)
            if isinstance(item, str)
            else None
        )
        if not name:
            raise ReleaseError("invalid runtime dependency declaration")
        names.append(name.group())
    if not launchd_python or not sop_python:
        raise ReleaseError("both actual launchd and SOP interpreters are required")
    requirements = {
        "python": [int(part or 0) for part in match.groups()],
        "dependencies": names,
        "source": str(validate_source(source)) if source else None,
    }
    results = []
    failures = []
    for interpreter in dict.fromkeys((launchd_python, sop_python)):
        path = Path(interpreter)
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            failures.append(f"interpreter is not executable: {interpreter}")
            continue
        child = process(
            [interpreter, "-B", "-s", "-P", "-c", PROBE, json.dumps(requirements)],
            env={
                **os.environ,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": requirements["source"] or "",
            },
            check=False,
        )
        if child.returncode:
            detail = child.stderr.strip().splitlines()[-1:] or [
                "probe exited unsuccessfully"
            ]
            failures.append(f"{interpreter}: {detail[0]}")
        else:
            results.append({"interpreter": interpreter, **json.loads(child.stdout)})
    if failures:
        raise ReleaseError("interpreter verification failed", failures=failures)
    return results


class Release:
    def __init__(self, options, *, ci_verifier=None, launcher=None):
        self.options = options
        self.ci_verifier = ci_verifier or verify_main_ci
        self.reload_launchd = launcher or reload_launchd
        self.home = options.home.resolve(strict=True)
        self.repo = options.repo.resolve(strict=False)
        self.config = self.home / ".config/trend-animals"
        self.releases = self.config / "skill-releases"
        self.sop = self.config / SOP_FILE
        self.pin = self.config / RELEASE_FILE
        self.plist = self.home / "Library/LaunchAgents" / (JOB + ".plist")
        self.launcher = self.config / LAUNCHER
        self.state = self.config / "daily-state"
        self.data = self.home / ".local/share/trend-animals"
        self.evidence = self.data / "reports/_evidence"

    @contextmanager
    def mutation_lock(self):
        if self.config.resolve(strict=True) != self.config:
            raise ReleaseError("release configuration directory is not canonical")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
        fd = os.open(self.config, flags)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or info.st_mode & 0o022:
                raise ReleaseError(
                    "release configuration directory is not owner controlled"
                )
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise ReleaseError("another release CLI operation is active") from e
            yield
        finally:
            os.close(fd)

    def active(self):
        return parse_release(PREPARE.trusted_config_bytes(self.pin))

    def sop_content(self):
        return trusted_bytes(self.sop).decode()

    def launchd(self):
        return launchd_details(
            self.plist,
            PREPARE.trusted_config_bytes(self.plist),
            self.launcher,
        )

    def snapshots(self):
        return [
            path
            for path in list_directory(self.releases)
            if valid_sha(path.name) and not path.is_symlink() and path.is_dir()
        ]

    def registered_worktrees(self):
        listing = git(self.repo, "worktree", "list", "--porcelain", "-z").stdout
        return {
            Path(item[9:])
            for item in listing.split("\0")
            if item.startswith("worktree ")
        }

    def snapshot_status(self, snapshots, protected, registered):
        result = []
        for path in snapshots:
            reasons = list(protected.get(path.name, ()))
            try:
                head_matches, clean = inspect_snapshot(path)
            except (OSError, ValueError, subprocess.SubprocessError):
                head_matches, clean = False, False
            if not head_matches or not clean:
                reasons.append("dirty_or_unverified_worktree")
            if path not in registered:
                reasons.append("unregistered_worktree")
            result.append(
                {
                    "sha": path.name,
                    "clean": clean,
                    "head_matches": head_matches,
                    "protected": bool(reasons),
                    "protect_reasons": reasons,
                    "eligible_for_prune": not reasons,
                }
            )
        return result

    def status(self):
        active = self.active()
        content = self.sop_content() if exists(self.sop) else ""
        snapshots = self.snapshots()
        scan_error = None
        try:
            if not exists(self.sop):
                raise ReleaseError("SOP is absent")
            pins = self.protected_snapshots(active["PIN"], content, snapshots, keep=3)
            registered = self.registered_worktrees() if snapshots else set()
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            scan_error = str(e)
            pins = {path.name: ["unverified_protection_sources"] for path in snapshots}
            pins.setdefault(active["PIN"], []).append("active_pin")
            registered = set()
        launchd = self.launchd()
        sop = sop_details(self.sop, content, active["PIN"])
        return {
            "active_release": active,
            "sop": sop,
            "launchd": launchd,
            "in_flight": self.in_flight(active["PIN"], sop["trend_python"]),
            "snapshots": self.snapshot_status(snapshots, pins, registered),
            "snapshot_scan_error": scan_error,
        }

    def report_days(self, state_entries):
        today = self.options.now.date()
        yesterday = (today - timedelta(days=1)).isoformat()
        tomorrow = (today + timedelta(days=1)).isoformat()
        days = [today.isoformat(), yesterday]
        if (
            self.options.now.hour >= 16
            or any(path.name.startswith(f"{tomorrow}.") for path in state_entries)
            or exists(self.evidence / tomorrow)
        ):
            days.append(tomorrow)
        return days

    def pending_deadline(self, pin, yesterday, python):
        database = self.evidence / ".paper-entry/state.sqlite3"
        if not exists(database):
            return None
        snapshot = self.releases / pin
        require_snapshot(snapshot)
        source = validate_source(snapshot / SERVICE / "src")
        validate_readonly_database(database)
        if not python or not Path(python).is_absolute():
            raise ReleaseError("active SOP interpreter is unavailable")
        probe = process(
            [
                python,
                "-B",
                "-s",
                "-P",
                "-c",
                PENDING_PROBE,
                str(self.data),
                yesterday,
                pin,
            ],
            env={
                **os.environ,
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": str(source),
            },
            check=False,
        )
        if probe.returncode:
            detail = probe.stderr.strip().splitlines()[-1:] or [
                "probe exited unsuccessfully"
            ]
            raise ReleaseError(detail[0])
        result = json.loads(probe.stdout)
        if result is None:
            return None
        deadline = datetime.fromisoformat(result)
        if deadline.tzinfo is None:
            raise ReleaseError("paper close time is missing a timezone")
        return deadline

    def in_flight(self, pin, python):
        reasons = []
        try:
            entries = list_directory(self.state)
        except (OSError, ValueError) as e:
            entries = []
            reasons.append(f"daily-state cannot be read: {e}")
        for path in entries:
            if path.name != "hourly.lock" and not path.name.endswith(
                (".host.lock", ".sync.lock")
            ):
                continue
            try:
                if held_lock(path):
                    reasons.append(f"{path.name} is held")
            except (OSError, ValueError) as e:
                reasons.append(f"{path.name}: {e}")
        days = self.report_days(entries)
        yesterday = days[1]
        try:
            deadline = self.pending_deadline(pin, yesterday, python)
            if deadline and deadline > self.options.now:
                reasons.append(f"{yesterday} pending_until {deadline.isoformat()}")
        except (OSError, ValueError, TypeError, subprocess.SubprocessError) as e:
            reasons.append(f"{yesterday} pending_until is unverifiable: {e}")
        prior_settled = not reasons
        for day in days:
            reasons.extend(
                self.report_day_blockers(
                    day,
                    entries,
                    pin,
                    allow_prior_receipts=day == yesterday and prior_settled,
                )
            )
        return {"blocked": bool(reasons), "reasons": reasons}

    def report_day_blockers(self, day, entries, pin, *, allow_prior_receipts):
        reasons = []
        if exists(self.state / f"{day}.stage"):
            reasons.append(f"{day}.stage exists")
        state = {}
        prefix = f"{day}."
        for path in entries:
            if path.name.startswith(prefix) and path.suffix == ".json":
                try:
                    state[path.name.removeprefix(prefix)] = read_json(path)
                except (OSError, ValueError) as e:
                    reasons.append(f"{path.name} cannot be verified: {e}")
        unfinished = {
            name
            for name, finished in STATE_FILE_CHECKS.items()
            if name in state and not finished(state[name])
        }
        receipt_files = {"upload.json", "host-status.json"}
        try:
            evidence = self.evidence / day
            revision = newer_evidence(evidence, pin, state.get("upload.json", {}))
            if revision:
                reasons.append(
                    f"{day}/{revision} is verified but is newer than the upload"
                )
            if (
                allow_prior_receipts
                and not reasons
                and unfinished
                and unfinished <= receipt_files
                and prior_release_receipts(evidence, pin, state)
            ):
                unfinished.clear()
        except (OSError, ValueError, TypeError) as e:
            reasons.append(f"{day} report verification is unavailable: {e}")
        reasons.extend(
            f"{day}.{name} indicates unfinished work" for name in sorted(unfinished)
        )
        return reasons

    def require_settled(self, pin, python):
        result = self.in_flight(pin, python)
        if result["blocked"]:
            raise ReleaseError(
                "active release has in-flight or unverified work", in_flight=result
            )

    def verify_command(self):
        return self.verify(self.options.sha, self.options.replaced_sha)

    def verify(self, sha, replaced_sha=None):
        require_sha(sha)
        if replaced_sha is not None:
            require_sha(replaced_sha)
        snapshot = self.releases / sha
        require_snapshot(snapshot)
        service = snapshot / SERVICE
        active = self.active()
        content = self.sop_content()
        sop = sop_details(self.sop, content, sha)
        failures = []
        if active["PIN"] != sha or active["SERVICE_ROOT"] != str(service):
            failures.append("daily_release.py PIN or SERVICE_ROOT differs from target")
        failures.extend(
            f"SOP {family} does not consistently identify {sha}"
            for family, values in sop["bindings"].items()
            if values != [sha]
        )
        if replaced_sha and replaced_sha in content:
            failures.append("SOP still contains the replaced SHA")
        if failures:
            raise ReleaseError(
                "installed release verification failed", failures=failures
            )
        launchd = self.launchd()
        return {
            "sha": sha,
            "active_release": active,
            "sop": sop,
            "launchd": launchd,
            "interpreters": interpreters(
                trusted_bytes(service / "pyproject.toml").decode(),
                launchd["interpreter"],
                sop["trend_python"],
                service / "src",
            ),
        }

    def backup(self, previous, sha, original, versions):
        root = self.config / "release-backups"
        if exists(root):
            list_directory(root)
        else:
            root.mkdir(mode=0o700)
        name = f"pre-{sha[:12]}-{self.options.now:%Y%m%d%H%M%S}"
        directory = root / name
        suffix = 0
        while True:
            try:
                directory.mkdir(mode=0o700)
                break
            except FileExistsError:
                suffix += 1
                directory = root / f"{name}-{suffix}"
        files = {}
        for path, version in original.items():
            relative = path.relative_to(self.home)
            if version is None:
                files[str(relative)] = {"absent": True}
            else:
                raw, mode = version
                entry = directory / relative
                entry.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                atomic_file(entry, raw, 0o600)
                files[str(relative)] = {
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "mode": mode,
                }
        manifest = {
            "previous_pin": previous,
            "target_sha": sha,
            "created_at": self.options.now.isoformat(),
            "interpreters": versions,
            "files": files,
        }
        atomic_file(
            directory / BACKUP_MANIFEST, json.dumps(manifest, indent=2).encode(), 0o600
        )
        return directory

    def candidate_paths(self):
        args = self.options
        paths = (
            {name: self.config / name for name in PREPARE.SOURCES}
            if args.sync_host
            else {}
        )
        if args.with_lifecycle:
            paths["daily_lifecycle.py"] = self.config / "daily_lifecycle.py"
        if args.with_schedule:
            paths[self.plist.name] = self.plist
        return paths

    def validate_candidate_inputs(self, snapshot, sha, paths, space):
        if PREPARE.installed_space(self.config) != space:
            raise ReleaseError(
                "installed launcher SPACE_ID disagrees with the active release"
            )
        for name in PREPARE.SOURCES:
            source = SERVICE / "host" / name
            if exists(snapshot):
                trusted_bytes(snapshot / source)
            else:
                git(self.repo, "cat-file", "-e", f"{sha}:{source}")
        if "daily_lifecycle.py" in paths:
            PREPARE.lifecycle_candidate(self.config)
        if self.plist.name in paths:
            PREPARE.schedule_candidate(self.home)

    def prepare_updates(self, snapshot, paths, updates, space):
        args = self.options
        with tempfile.TemporaryDirectory(
            prefix=".release-stage-", dir=self.config
        ) as stage:
            output = Path(stage) / "candidate"
            command = [
                sys.executable,
                "-B",
                PREPARE.__file__,
                str(snapshot),
                str(output),
            ]
            if args.with_lifecycle:
                command.append("--with-lifecycle")
            if args.with_schedule:
                command.append("--with-schedule")
            prepared = process(
                command,
                env={**os.environ, "HOME": str(self.home), "GIT_OPTIONAL_LOCKS": "0"},
            )
            if prepared.stdout.strip() != snapshot.name:
                raise ReleaseError("prepare.py did not confirm the expected SHA")
            candidate = output / RELEASE_FILE
            if (
                parse_release(PREPARE.trusted_config_bytes(candidate))["SPACE_ID"]
                != space
            ):
                raise ReleaseError("prepare.py changed the active SPACE_ID")
            if file_version(candidate)[0] != updates[self.pin][0]:
                raise ReleaseError("prepare.py produced inconsistent release bindings")
            for name, target in paths.items():
                mode = 0o700 if name == LAUNCHER else 0o600
                updates[target] = (trusted_bytes(output / name), mode)

    def switch(self):
        args = self.options
        sha = args.sha
        if args.reload_launchd and not args.with_schedule:
            raise ReleaseError("--reload-launchd requires --with-schedule")
        if (args.with_lifecycle or args.with_schedule) and not args.sync_host:
            raise ReleaseError(
                "--with-lifecycle and --with-schedule require --sync-host"
            )
        require_sha(sha)
        if (
            git(self.repo, "cat-file", "-t", sha).stdout.strip() != "commit"
            or git(
                self.repo,
                "merge-base",
                "--is-ancestor",
                sha,
                "origin/main",
                check=False,
            ).returncode
            != 0
        ):
            raise ReleaseError("CI target is not a commit reachable from origin/main")
        ci = self.ci_verifier(sha)
        if not ci:
            raise ReleaseError("CI gate did not establish exact-SHA main success")

        active = self.active()
        old = active["PIN"]
        snapshot = self.releases / sha
        source = snapshot / SERVICE
        present = exists(snapshot)
        if present:
            require_detached_snapshot(snapshot)
        elif args.no_create_snapshot:
            raise ReleaseError("target snapshot is missing and creation is disabled")
        content = self.sop_content()
        sop = sop_details(self.sop, content, old)
        launchd = self.launchd()
        project = (
            trusted_bytes(source / "pyproject.toml").decode()
            if present
            else git(self.repo, "show", f"{sha}:{SERVICE}/pyproject.toml").stdout
        )
        versions = interpreters(
            project,
            launchd["interpreter"],
            sop["trend_python"],
            source / "src" if present else None,
        )
        self.require_settled(old, sop["trend_python"])
        count = content.count(old)
        if not count or not sop["matches_pin"]:
            raise ReleaseError(
                "current SOP release bindings do not consistently identify active PIN"
            )
        new_content = content.replace(old, sha)
        if sha != old and (old in new_content or new_content.count(sha) != count):
            raise ReleaseError(
                "SOP replacement count does not account for all SHA references"
            )
        paths = self.candidate_paths()
        if args.sync_host:
            self.validate_candidate_inputs(snapshot, sha, paths, active["SPACE_ID"])
        plan = {
            "sha": sha,
            "previous_pin": old,
            "ci": ci,
            "applied": False,
            "dry_run": not args.apply,
            "sop_replacements_count": count,
            "host_sync": args.sync_host,
            "launchd_reload": args.reload_launchd,
            "actions": [
                *(["create_detached_snapshot"] if not present else []),
                "back_up_installed_files",
                *(["prepare_host_candidates"] if args.sync_host else []),
                "update_pin_and_sop",
                *(["install_host_candidates"] if args.sync_host else []),
                *(["reload_launchd"] if args.reload_launchd else []),
                "verify_release",
            ],
            "files": [str(path) for path in (self.pin, self.sop, *paths.values())],
            "interpreters": versions,
        }
        if not args.apply:
            return plan
        if not present:
            if exists(self.releases):
                list_directory(self.releases)
            else:
                self.releases.mkdir(mode=0o700)
            git(self.repo, "worktree", "add", "--detach", str(snapshot), sha)
            require_detached_snapshot(snapshot)
            versions = interpreters(
                trusted_bytes(source / "pyproject.toml").decode(),
                launchd["interpreter"],
                sop["trend_python"],
                source / "src",
            )
        updates = {
            self.pin: (release_bytes(sha, source, active["SPACE_ID"]), 0o600),
            self.sop: (new_content.encode(), 0o600),
        }
        original = {
            path: file_version(path) for path in (self.pin, self.sop, *paths.values())
        }
        if original[self.pin] is None or original[self.sop] is None:
            raise ReleaseError("active release files disappeared during planning")
        if active != self.active() or content.encode() != original[self.sop][0]:
            raise ReleaseError("active release changed during planning")
        backup = self.backup(old, sha, original, versions)
        launchd_readback = None
        try:
            if args.sync_host:
                self.prepare_updates(snapshot, paths, updates, active["SPACE_ID"])
                candidate_launchd = launchd_details(
                    self.plist,
                    updates[self.plist][0]
                    if self.plist in updates
                    else PREPARE.trusted_config_bytes(self.plist),
                    self.launcher,
                    launcher_raw=updates[self.launcher][0],
                )
                if candidate_launchd["interpreter"] != launchd["interpreter"]:
                    interpreters(
                        project,
                        candidate_launchd["interpreter"],
                        sop["trend_python"],
                        source / "src",
                    )
            self.require_settled(old, sop["trend_python"])
            update_files(updates, original)
            if args.reload_launchd:
                launchd_readback = self.reload_launchd(self.plist)
            verified = self.verify(sha, old if sha != old else None)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            SyntaxError,
            subprocess.SubprocessError,
        ) as e:
            raise ReleaseError(
                str(e), **getattr(e, "details", {}), backup_dir=str(backup)
            ) from e
        return {
            **plan,
            "applied": True,
            "backup_dir": str(backup),
            "launchd_readback": launchd_readback,
            "verification": verified,
        }

    def read_backup(self, directory):
        list_directory(directory)
        if directory.lstat().st_mode & 0o077:
            raise ReleaseError("backup directory must be private to the current owner")
        manifest = read_json(directory / BACKUP_MANIFEST)
        previous = manifest["previous_pin"]
        require_sha(previous)
        require_sha(manifest["target_sha"])
        allowed = {
            str(path.relative_to(self.home)): path
            for path in (
                self.pin,
                self.sop,
                self.plist,
                *(
                    self.config / name
                    for name in (*PREPARE.SOURCES, "daily_lifecycle.py")
                ),
            )
        }
        files = manifest["files"]
        if not isinstance(files, dict) or files.keys() - allowed.keys():
            raise ReleaseError("backup manifest contains unrecognized installed paths")
        updates = {}
        for name, record in files.items():
            target = allowed[name]
            if record == {"absent": True}:
                updates[target] = None
                continue
            if not isinstance(record, dict) or record.keys() != {"sha256", "mode"}:
                raise ReleaseError(f"backup record is malformed: {name}")
            mode = record["mode"]
            if type(mode) is not int or mode < 0 or mode > 0o777 or mode & 0o022:
                raise ReleaseError(f"backup mode is unsafe: {name}")
            raw = trusted_bytes(directory / name)
            if hashlib.sha256(raw).hexdigest() != record["sha256"]:
                raise ReleaseError(f"backup digest does not match: {name}")
            updates[target] = (raw, mode)
        if any(updates.get(path) is None for path in (self.pin, self.sop)):
            raise ReleaseError("backup requires both prior release bindings and SOP")
        if self.plist in updates and updates[self.plist] is None:
            raise ReleaseError("backup does not contain a prior launchd plist")
        return previous, updates

    def rollback(self):
        args = self.options
        directory = args.backup_dir.absolute()
        previous, updates = self.read_backup(directory)
        active = self.active()
        pin = active["PIN"]
        current = sop_details(self.sop, self.sop_content(), pin)
        self.require_settled(pin, current["trend_python"])

        snapshot = self.releases / previous
        require_snapshot(snapshot)
        service = snapshot / SERVICE
        prior_release = parse_release(updates[self.pin][0])
        if (prior_release["PIN"], prior_release["SERVICE_ROOT"]) != (
            previous,
            str(service),
        ):
            raise ReleaseError(
                "backup release bindings do not identify the prior snapshot"
            )
        prior_content = updates[self.sop][0].decode()
        sop = sop_details(self.sop, prior_content, previous)
        if not sop["matches_pin"] or (previous != pin and pin in prior_content):
            raise ReleaseError(
                "backup SOP does not consistently identify only the prior release"
            )
        plist = (
            updates[self.plist][0]
            if self.plist in updates
            else PREPARE.trusted_config_bytes(self.plist)
        )
        launcher = updates.get(self.launcher)
        if (
            self.launcher in updates
            and launcher is None
            and (plistlib.loads(plist).get("ProgramArguments") == [str(self.launcher)])
        ):
            raise ReleaseError("rollback would remove the launcher required by launchd")
        launchd = launchd_details(
            self.plist,
            plist,
            self.launcher,
            launcher_raw=launcher[0] if launcher else None,
        )
        versions = interpreters(
            trusted_bytes(service / "pyproject.toml").decode(),
            launchd["interpreter"],
            sop["trend_python"],
            service / "src",
        )
        reload = args.reload_launchd and self.plist in updates
        plan = {
            "sha": previous,
            "previous_pin": pin,
            "backup_dir": str(directory),
            "applied": False,
            "dry_run": not args.apply,
            "launchd_reload": reload,
            "restore": [
                str(path) for path, version in updates.items() if version is not None
            ],
            "remove": [
                str(path) for path, version in updates.items() if version is None
            ],
            "interpreters": versions,
        }
        if not args.apply:
            return plan
        original = {path: file_version(path) for path in updates}
        if active != self.active():
            raise ReleaseError("active release changed during rollback planning")
        self.require_settled(pin, current["trend_python"])
        try:
            update_files(updates, original)
            readback = self.reload_launchd(self.plist) if reload else None
            verified = self.verify(previous, pin if previous != pin else None)
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            SyntaxError,
            subprocess.SubprocessError,
        ) as e:
            raise ReleaseError(
                str(e),
                **getattr(e, "details", {}),
                backup_dir=str(directory),
            ) from e
        return {
            **plan,
            "applied": True,
            "launchd_readback": readback,
            "verification": verified,
        }

    def protected_snapshots(self, active, content, snapshots, keep):
        protected = {active: ["active_pin"]}

        def protect(commits, reason):
            for commit in sorted(commits):
                protected.setdefault(commit, []).append(reason)

        protect(set(SHA_REFERENCE.findall(content)), "sop_reference")
        recent = sorted(
            (path for path in snapshots if path.name != active),
            key=lambda path: (-path.stat().st_mtime_ns, path.name),
        )
        protect({active, *(path.name for path in recent[: keep - 1])}, "recent_keep")

        state_entries = list_directory(self.state)
        for day in self.report_days(state_entries):
            for suffix in STATE_REFERENCES:
                path = self.state / f"{day}.{suffix}"
                if exists(path):
                    try:
                        commits = set()
                        scan_references(read_json(path), commits, set())
                    except (OSError, ValueError, TypeError) as e:
                        raise ReleaseError(f"{path}: {e}") from e
                    for commit in sorted(commits):
                        reasons = protected.setdefault(commit, [])
                        if "daily_state_reference" not in reasons:
                            reasons.append("daily_state_reference")

        for path, tables, reason in (
            (
                self.evidence / ".paper-entry/state.sqlite3",
                PAPER_TABLES,
                "paper_and_kelly_opening_reference",
            ),
            (
                self.data / "manual-paper/trades.sqlite3",
                None,
                "manual_paper_reference",
            ),
        ):
            if not exists(path):
                continue
            commits, reports = sqlite_references(path, tables)
            for day, revision in sorted(reports):
                verification = (
                    self.evidence / day / revision / "report-verification.json"
                )
                source = read_json(verification).get("source")
                commit = source.get("commit") if isinstance(source, dict) else None
                if not valid_sha(commit):
                    raise ReleaseError(f"{verification} lacks a verified source commit")
                commits.add(commit)
            protect(commits, reason)
        return protected

    def prune(self):
        args = self.options
        if args.keep < 1:
            raise ReleaseError("--keep must be at least 1")
        active = self.active()["PIN"]
        content = self.sop_content()
        snapshots = self.snapshots()
        protected = self.protected_snapshots(active, content, snapshots, args.keep)
        registered = self.registered_worktrees() if snapshots else set()
        rows = self.snapshot_status(snapshots, protected, registered)
        pruned = []
        if args.apply:
            for snapshot in rows:
                if not snapshot["eligible_for_prune"]:
                    continue
                sha = snapshot["sha"]
                try:
                    path = self.releases / sha
                    require_snapshot(path)
                    git(self.repo, "worktree", "remove", str(path))
                except (OSError, ValueError, subprocess.SubprocessError) as e:
                    raise ReleaseError(
                        f"could not remove worktree {sha}: {e}",
                        pruned=pruned,
                    ) from e
                pruned.append(sha)
        return {
            "applied": args.apply,
            "dry_run": not args.apply,
            "snapshots": [row for row in rows if row["sha"] not in pruned],
            "pruned": pruned,
        }


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ReleaseError(message)


def options(argv):
    common = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--home", type=Path)
    common.add_argument("--repo", type=Path)
    common.add_argument("--now")
    parser = Parser(description=__doc__, parents=[common])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", parents=[common])
    verify = commands.add_parser("verify", parents=[common])
    verify.add_argument("sha")
    verify.add_argument("--replaced-sha")
    switch = commands.add_parser("switch", parents=[common])
    switch.add_argument("sha")
    switch.add_argument("--apply", action="store_true")
    switch.add_argument("--no-create-snapshot", action="store_true")
    switch.add_argument("--sync-host", action="store_true")
    switch.add_argument("--with-lifecycle", action="store_true")
    switch.add_argument("--with-schedule", action="store_true")
    switch.add_argument("--reload-launchd", action="store_true")
    rollback = commands.add_parser("rollback", parents=[common])
    rollback.add_argument("backup_dir", type=Path)
    rollback.add_argument("--apply", action="store_true")
    rollback.add_argument("--reload-launchd", action="store_true")
    prune = commands.add_parser("prune", parents=[common])
    prune.add_argument("--keep", type=int, default=3)
    prune.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    args.home = getattr(args, "home", None) or Path.home()
    args.repo = getattr(args, "repo", Path("/Users/ray/projects/open_trader"))
    now = getattr(args, "now", None)
    args.now = datetime.fromisoformat(now) if now is not None else datetime.now(TAIPEI)
    if args.now.tzinfo is None:
        args.now = args.now.replace(tzinfo=TAIPEI)
    args.now = args.now.astimezone(TAIPEI)
    return args


def main(argv=None, *, ci_verifier=None, launcher=None):
    try:
        args = options(argv)
        release = Release(args, ci_verifier=ci_verifier, launcher=launcher)
        command = "verify_command" if args.command == "verify" else args.command
        action = getattr(release, command)
        if getattr(args, "apply", False):
            with release.mutation_lock():
                result = action()
        else:
            result = action()
    except (
        OSError,
        ValueError,
        SyntaxError,
        TypeError,
        KeyError,
        subprocess.SubprocessError,
    ) as e:
        message = str(e)
        details = getattr(e, "details", {})
        print(
            json.dumps(
                {"ok": False, "error": message, "failures": [message], **details}
            )
        )
        print(message, file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, **result}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
