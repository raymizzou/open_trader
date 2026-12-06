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
import uuid
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
from itertools import chain
from pathlib import Path
from typing import NamedTuple
from xml.parsers.expat import ExpatError
from zoneinfo import ZoneInfo

SHA = re.compile(r"[0-9a-f]{40}")
SHA_REFERENCE = re.compile(r"(?<![0-9a-fA-F])[0-9a-f]{40}(?![0-9a-fA-F])")
REPORT_REFERENCE = re.compile(r"(?<![\d-])(\d{4}-\d{2}-\d{2})/(v[0-9]+)(?![\w-])")
REPORT_DAY_FIELDS = ("report_day", "report_date", "date", "day")
STATE_REFERENCES = (
    "launch.json",
    "deliveries.json",
    "upload.json",
    "companion.json",
    "paper-handoff.json",
    "legacy-upload.json",
    "paper-handoff-sends.json",
)
TAIPEI = ZoneInfo("Asia/Taipei")
SERVICE = Path("services/trend_v3")
GITHUB_REPO = "repos/raymizzou/open_trader"
BACKUP_MANIFEST = "backup-manifest.json"
TRANSITION_ERROR = "backup does not match the current installed release transition"
SOP_FILE = "daily-report-sop.md"
RELEASE_FILE = "daily_release.py"
LAUNCHER = "run-daily.py"
JOB = "com.ray.trend507-daily"
RELEASE_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    SyntaxError,
    subprocess.SubprocessError,
)
BINDINGS = {
    "snapshot_paths": re.compile(r"skill-releases/([0-9a-f]{40})/"),
    "evidence_source": re.compile(r"raymizzou/open_trader@([0-9a-f]{40})\b"),
}
SHELL_REDIRECT = re.compile(
    r"(?:&>>|&>|(?:[0-9]+)?(?:<<<|<<-|<<|>>|<&|>&|<>|>\||[<>]))"
)
SHELL_OPERATORS = (";;&", ";;", ";&", "&&", "||", "|&", ";", "|", "&", "(", ")", "\n")
SHELL_COMPOUNDS = {
    "if": "fi",
    "for": "done",
    "while": "done",
    "until": "done",
    "case": "esac",
}
SHELL_JOINS = {"&&", "||", "|", "|&"}
ASSIGNMENT_NAME = re.compile(r"[a-zA-Z_][a-zA-Z_0-9]*")
SOP_FENCE = re.compile(r"^[ \t]{0,3}(\x60{3,}|~{3,})(.*)$")
SHELL_FENCES = {"", "sh", "bash", "zsh", "shell", "posix"}
SOP_PROSE_BINDING = re.compile(
    r"""(?<![\w$])(report_sha|trend_python)=("[^"\n]*"|'[^'\n]*'|[^\s\x60<>;。，；：]*)"""
)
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


def valid_revision(value):
    return isinstance(value, str) and REVISION.fullmatch(value) is not None


def require_sha(value):
    if not valid_sha(value):
        raise ReleaseError("expected a full lowercase 40-hex commit SHA")


@contextmanager
def owner_file(path, *, private=False):
    if path.resolve(strict=True) != path:
        raise ReleaseError(f"{path} is not canonical")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        forbidden_mode = 0o077 if private else 0o022
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & forbidden_mode
            or (private and info.st_nlink != 1)
        ):
            raise ReleaseError(f"{path} is not an owner-controlled regular file")
        yield stream


def trusted_bytes(path, limit=1_048_576):
    with owner_file(path) as stream:
        if os.fstat(stream.fileno()).st_size > limit:
            raise ReleaseError(f"{path} exceeds the read limit")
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


def latest_main_run(sha):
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
    return max(eligible, key=lambda run: (run["created_at"], run["id"]))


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
        selected = latest_main_run(sha)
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
        latest = latest_main_run(sha)
        if (latest["id"], latest["run_attempt"]) != (run_id, attempt):
            raise ReleaseError(
                "latest exact-SHA main CI run changed during verification"
            )
    except ReleaseError:
        raise
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as e:
        raise ReleaseError(f"CI verification is unavailable: {e}") from e
    return {"run_id": run_id, "run_attempt": attempt, "check_run_id": check["id"]}


def successful(receipt):
    return receipt["status"] == "completed" and receipt["conclusion"] == "success"


def fsync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_file(path, raw, mode, *, restore_on_sync_error=None):
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), mode)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        try:
            fsync_directory(path.parent)
        except OSError:
            if restore_on_sync_error is not None:
                try:
                    atomic_file(path, restore_on_sync_error, mode)
                except OSError:
                    pass
            raise
    finally:
        Path(temporary).unlink(missing_ok=True)


def launchd_service():
    domain = f"gui/{os.geteuid()}"
    return domain, f"{domain}/{JOB}"


def loaded_launchd(plist):
    _, service = launchd_service()
    reply = process(["launchctl", "print", service], check=False)
    if reply.returncode:
        if "Could not find service" in reply.stderr + reply.stdout:
            return None
        raise ReleaseError(f"launchctl print could not verify {service}")
    loaded = reply.stdout
    if not (
        re.search(rf"(?m)^\s*{re.escape(service)} = \{{", loaded)
        and re.search(rf"(?m)^\s*path = {re.escape(str(plist))}[ \t]*$", loaded)
    ):
        raise ReleaseError(
            "launchd readback does not identify the installed plist and service"
        )
    return loaded


def launchd_readback(loaded, expected):
    block = re.search(r"(?m)^\s*arguments = \{([^{}]*)\}", loaded)
    arguments = (
        [line.strip() for line in block[1].splitlines() if line.strip()]
        if block
        else []
    )
    descriptors = re.findall(
        r"stream = com\.apple\.launchd\.calendarinterval[ \t]*\n"
        r"[^{}]*descriptor = \{([^{}]*)\}",
        loaded,
    )
    calendar = [
        {
            key: int(value)
            for key, value in re.findall(r'"([A-Za-z]+)"\s*=>\s*(\d+)', data)
        }
        for data in descriptors
    ]
    interval = re.findall(r"(?m)^\s*run interval = (\d+) seconds[ \t]*$", loaded)
    if expected is not None:
        if arguments != expected["ProgramArguments"]:
            raise ReleaseError(
                "launchd readback arguments do not match the installed plist"
            )
        scheduled = expected.get("StartCalendarInterval") or []
        if isinstance(scheduled, dict):
            scheduled = [scheduled]
        if sorted(sorted(entry.items()) for entry in calendar) != sorted(
            sorted(entry.items()) for entry in scheduled
        ):
            raise ReleaseError(
                "launchd readback calendar does not match the installed plist"
            )
        expected_interval = expected.get("StartInterval")
        if interval != (
            [] if expected_interval is None else [str(expected_interval)]
        ) or (
            expected_interval is None and re.search(r"(?m)^\s*run interval\b", loaded)
        ):
            raise ReleaseError(
                "launchd readback run interval does not match the installed plist"
            )
    return arguments, calendar


LAUNCHD_SUMMARY = ("ProgramArguments", "StartCalendarInterval", "StartInterval")


def validate_launchd_summary(value):
    if not isinstance(value, dict) or value.keys() != set(LAUNCHD_SUMMARY):
        raise ReleaseError("backup does not identify the target launchd schedule")
    argv, calendar, interval = (value[key] for key in LAUNCHD_SUMMARY)
    entries = [calendar] if isinstance(calendar, dict) else calendar
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(arg, str) and arg for arg in argv)
        or (
            entries is not None
            and (
                not isinstance(entries, list)
                or not all(
                    isinstance(entry, dict)
                    and entry
                    and all(type(number) is int for number in entry.values())
                    for entry in entries
                )
            )
        )
        or (interval is not None and (type(interval) is not int or interval <= 0))
    ):
        raise ReleaseError("backup target launchd schedule is malformed")
    return value


def matches_launchd(loaded, expected):
    try:
        launchd_readback(loaded, expected)
    except ReleaseError:
        return False
    return True


def require_loaded_launchd(plist, expected):
    loaded = loaded_launchd(plist)
    if loaded is None:
        raise ReleaseError("launchd job is not loaded in expected GUI domain")
    return unchanged_launchd_readback(plist, loaded, expected)


def unchanged_launchd_readback(plist, loaded, expected):
    arguments, calendar = launchd_readback(loaded, expected)
    return {
        "service": launchd_service()[1],
        "plist": str(plist),
        "arguments": arguments,
        "calendar": calendar,
        "recovered_from_unloaded": False,
        "reloaded": False,
    }


def reload_launchd(plist, expected, *, before, allow_unloaded=False):
    domain, service = launchd_service()
    loaded = loaded_launchd(plist)
    if loaded is None and not allow_unloaded:
        raise ReleaseError("launchd job is not loaded in expected GUI domain")
    if loaded is not None:
        if not any(matches_launchd(loaded, summary) for summary in before):
            raise ReleaseError("launchd job changed before reload")
        process(["launchctl", "bootout", service])
    process(["launchctl", "bootstrap", domain, str(plist)])
    after = loaded_launchd(plist)
    if after is None:
        raise ReleaseError("launchd readback found an unloaded service after bootstrap")
    arguments, calendar = launchd_readback(after, expected)
    return {
        "service": service,
        "plist": str(plist),
        "arguments": arguments,
        "calendar": calendar,
        "recovered_from_unloaded": loaded is None,
        "reloaded": True,
    }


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


def version_binding(version):
    if version is None:
        return {"absent": True}
    raw, mode = version
    return {"sha256": hashlib.sha256(raw).hexdigest(), "mode": mode}


def absent_binding(binding):
    return (
        isinstance(binding, dict)
        and binding.keys() == {"absent"}
        and binding["absent"] is True
    )


def validate_binding(binding, name):
    if absent_binding(binding):
        return
    if not isinstance(binding, dict) or binding.keys() != {"sha256", "mode"}:
        raise ReleaseError(f"backup record is malformed: {name}")
    mode = binding["mode"]
    digest = binding["sha256"]
    if (
        type(mode) is not int
        or not 0 <= mode <= 0o777
        or mode & 0o022
        or not isinstance(digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
    ):
        raise ReleaseError(f"backup mode or digest is invalid: {name}")


def install_version(path, version):
    if version is None:
        if exists(path):
            path.unlink()
            fsync_directory(path.parent)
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
            if version != prior[path]:
                touched.append(path)
                install_version(path, version)
    except (OSError, ValueError) as error:
        problems = []
        for path in reversed(touched):
            try:
                current = file_version(path)
                if current == prior[path]:
                    continue
                if current != updates[path]:
                    raise ReleaseError(f"{path} changed after installation")
                install_version(path, prior[path])
            except (OSError, ValueError) as recovery:
                problems.append(str(recovery))
        if problems:
            raise ReleaseError(str(error), recovery_failures=problems) from error
        raise


def parse_release(raw):
    values = {}
    path_imported = False
    for node in ast.parse(raw).body:
        if isinstance(node, ast.ImportFrom) and (
            node.level == 0
            and node.module == "pathlib"
            and [(item.name, item.asname) for item in node.names] == [("Path", None)]
        ):
            path_imported = True
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            raise ReleaseError("daily_release.py has an unsupported binding")
        target = node.targets[0]
        if not isinstance(target, ast.Name) or target.id in values:
            raise ReleaseError("daily_release.py has an ambiguous binding")
        value = node.value
        if target.id == "SERVICE_ROOT":
            if not path_imported:
                raise ReleaseError("Path must be imported before SERVICE_ROOT")
            if not (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id == "Path"
                and len(value.args) == 1
                and not value.keywords
            ):
                raise ReleaseError("daily_release.py SERVICE_ROOT must use Path(...)")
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


def unquote(word):
    if len(word) >= 2 and word[0] in ("'", '"') and word[-1] == word[0]:
        return word[1:-1]
    return word


def shell_word(raw):
    try:
        words = shlex.split(raw, comments=False)
    except ValueError:
        return ""
    return words[0] if len(words) == 1 else ""


def publisher_releases(args, report_shas):
    releases = set()
    words = iter(args)
    for raw in words:
        word = shell_word(raw)
        if word == "--":
            break
        if word == "--release":
            value = next(words, "")
        elif word.startswith("--release="):
            # Preserve the quote on the value, including when it wraps the flag.
            whole = unquote(raw)
            if not whole.startswith("--release="):
                return set()
            value = raw.partition("=")[2]
            if raw != whole:
                value = raw[0] + value
        else:
            continue
        if releases:
            return set()
        sha = unquote(value)
        if valid_sha(sha):
            releases.add(sha)
        elif report_shas and value in (
            "$report_sha",
            "${report_sha}",
            '"$report_sha"',
            '"${report_sha}"',
        ):
            releases.update(report_shas)
        else:
            return set()
    return releases


class ShellWord(NamedTuple):
    raw: str
    expands: bool
    invalid: bool
    has_subst: bool = False


class ShellCommand(NamedTuple):
    words: list[ShellWord]
    redirect_words: list[ShellWord]
    unconditional: bool


def sop_sections(content):
    chunks, prose, block = [], [], []
    fence = None
    language = ""
    fenced = False
    for line in content.splitlines(keepends=True):
        marker = SOP_FENCE.fullmatch(line.rstrip("\r\n"))
        if fence is None:
            if marker:
                fence, language = marker.groups()
                language = language.strip().lower()
                fenced = True
            else:
                prose.append(line)
        elif marker and marker[1].startswith(fence) and not marker[2].strip():
            if language in SHELL_FENCES:
                chunks.append("".join(block))
            block = []
            fence = None
        else:
            block.append(line)
    if fence is not None:
        raise ReleaseError("SOP has an unclosed code fence")
    return (chunks, "".join(prose)) if fenced else ([content], "")


def shell_substitution_end(source, start):
    backtick = "`"
    close = backtick if source[start] == backtick else ")"
    position = start + (1 if close == backtick else 2)
    depth = 1
    quote = None
    word_start = True
    while position < len(source):
        char = source[position]
        if char == "\\" and quote != "'":
            position += 2
            word_start = False
            continue
        if char == quote:
            quote = None
        elif quote is None and char in ("'", '"'):
            quote = char
        elif quote != "'" and char == backtick and close == backtick:
            return position + 1
        elif quote != "'" and (source.startswith("$(", position) or char == backtick):
            position = shell_substitution_end(source, position)
            word_start = False
            continue
        elif quote is None and close == ")":
            if char == "#" and word_start:
                end = source.find("\n", position)
                position = end if end != -1 else len(source)
                continue
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    return position + 1
        word_start = quote is None and char in " \t\n;&|()<>"
        position += 1
    raise ReleaseError("SOP has an unclosed shell substitution")


def read_shell_word(source, position):
    raw = []
    quote = None
    expands = False
    invalid = False
    has_subst = False
    while position < len(source):
        char = source[position]
        if quote is None and char in " \t\n;&|()<>":
            break
        if char == "\\" and quote != "'":
            pair = source[position : position + 2]
            if len(pair) == 1:
                invalid = True
            if pair != "\\\n":
                raw.append(pair)
            position += len(pair)
            continue
        if quote != "'" and (source.startswith("$(", position) or char == "`"):
            end = shell_substitution_end(source, position)
            raw.append(source[position:end])
            position = end
            has_subst = True
            continue
        if char == quote:
            quote = None
        elif quote is None and char in ("'", '"'):
            quote = char
        elif char == "$" and quote != "'":
            expands = True
        raw.append(char)
        position += 1
    return ShellWord(
        "".join(raw), expands, invalid or quote is not None, has_subst
    ), position


def heredoc_end(source, position, delimiter, strip_tabs):
    while position < len(source):
        end = source.find("\n", position)
        if end == -1:
            end = len(source)
        line = source[position:end]
        if (line.lstrip("\t") if strip_tabs else line) == delimiter:
            return min(end + 1, len(source))
        position = end + 1
    raise ReleaseError("SOP has an unclosed here-document")


def shell_tokens(source):
    source = source.replace("\r\n", "\n")
    position = 0
    heredocs = []
    here = None
    while position < len(source):
        char = source[position]
        if char in " \t":
            position += 1
            continue
        if source.startswith("\\\n", position):
            position += 2
            continue
        if char == "#":
            end = source.find("\n", position)
            position = end if end != -1 else len(source)
            continue
        redirect = SHELL_REDIRECT.match(source, position)
        operator = (
            redirect[0]
            if redirect
            else next(
                (op for op in SHELL_OPERATORS if source.startswith(op, position)), None
            )
        )
        if operator is not None:
            if here is not None:
                raise ReleaseError("SOP here-document lacks a delimiter")
            position += len(operator)
            if redirect and operator.lstrip("0123456789") in ("<<", "<<-"):
                here = operator.endswith("-")
            if operator == "\n":
                for delimiter, strip_tabs in heredocs:
                    position = heredoc_end(source, position, delimiter, strip_tabs)
                heredocs.clear()
            yield operator
            continue
        word, position = read_shell_word(source, position)
        if here is not None:
            if word.invalid:
                raise ReleaseError("SOP has an invalid here-document delimiter")
            heredocs.append((shell_word(word.raw), here))
            here = None
        if word.raw:
            yield word
    if heredocs or here is not None:
        raise ReleaseError("SOP has an unclosed here-document")


def shell_command_prefix(words, compounds, groups):
    conditional = False
    index = 0
    while index < len(words):
        raw = words[index].raw
        if raw in SHELL_COMPOUNDS:
            compounds.append(SHELL_COMPOUNDS[raw])
        elif raw == "{":
            groups.append("}")
        elif raw == "}":
            if not groups or groups.pop() != "}":
                raise ReleaseError("SOP shell group is unbalanced")
            conditional = True
        elif raw in ("fi", "done", "esac"):
            if not compounds or compounds.pop() != raw:
                raise ReleaseError("SOP shell compound is unbalanced")
            conditional = True
        elif raw in ("then", "do", "else", "elif"):
            if not compounds:
                raise ReleaseError("SOP shell compound has a clause without an opener")
        elif raw == "!":
            conditional = True
        else:
            break
        index += 1
    return words[index:], conditional


def sop_commands(content):
    words, operands = [], []
    groups, compounds = [], []
    joined = redirected = False
    for token in chain(shell_tokens(content), ("\n",)):
        if isinstance(token, ShellWord):
            (operands if redirected else words).append(token)
            redirected = False
            continue
        if SHELL_REDIRECT.fullmatch(token):
            if redirected:
                raise ReleaseError("SOP shell redirection lacks an operand")
            redirected = True
            continue
        if redirected:
            raise ReleaseError("SOP shell redirection lacks an operand")

        argv, conditional = shell_command_prefix(words, compounds, groups)
        top = not groups and not compounds
        if argv:
            yield ShellCommand(
                argv,
                operands,
                top
                and not conditional
                and not joined
                and token not in SHELL_JOINS | {"&"},
            )
        if words or token in SHELL_JOINS:
            joined = token in SHELL_JOINS
        words, operands = [], []
        if token == "(":
            groups.append(")")
        elif token == ")":
            if (
                compounds
                and compounds[-1] == "esac"
                and (not groups or groups[-1] != ")")
            ):
                continue
            if not groups or groups.pop() != ")":
                raise ReleaseError("SOP shell group is unbalanced")
    if groups or compounds:
        raise ReleaseError("SOP shell compound or group is unclosed")


def posix_assignment(word):
    name, separator, _ = word.raw.partition("=")
    return bool(separator and ASSIGNMENT_NAME.fullmatch(name))


def command_assignments(words):
    index = 0
    while index < len(words) and posix_assignment(words[index]):
        index += 1
    prefix, argv = words[:index], words[index:]
    if not argv:
        return prefix, prefix, argv
    command = shell_word(argv[0].raw)
    if command not in ("export", "readonly", "declare", "typeset", "local"):
        return prefix, [], argv

    arguments = argv[1:]
    if arguments and shell_word(arguments[0].raw) == "--":
        arguments = arguments[1:]
    declared = [
        word
        for word in arguments
        if ASSIGNMENT_NAME.fullmatch(shell_word(word.raw).partition("=")[0])
        and "=" in shell_word(word.raw)
    ]
    proof = (
        declared
        if not prefix
        and command in ("export", "readonly")
        and all(
            ASSIGNMENT_NAME.fullmatch(shell_word(word.raw).partition("=")[0])
            for word in arguments
        )
        else []
    )
    return prefix + declared, proof, argv


def unsets_report_sha(argv):
    args = [shell_word(word.raw) for word in argv[1:]]
    if args and args[0] == "-f":
        return False
    if args and args[0] == "-v":
        args = args[1:]
    if args and args[0] == "--":
        args = args[1:]
    return "report_sha" in args


LAUNCHER_FLAGS = {
    "exec": {"-c", "-l"},
    "command": {"-p"},
    "env": {"-", "-i", "--ignore-environment", "-v", "--debug"},
}
LAUNCHER_VALUE_FLAGS = {
    "exec": {"-a"},
    "command": set(),
    "env": {"-u", "--unset", "-C", "--chdir", "-P"},
}
PYTHON_FLAGS = {"-B", "-u", "-E", "-s", "-S", "-I", "-O", "-OO", "-P"}
TREND_PYTHON_WORDS = {
    "$trend_python",
    "${trend_python}",
    '"$trend_python"',
    '"${trend_python}"',
}


def launcher_command_index(words):
    index = 0
    while index < len(words):
        launcher = words[index]
        if Path(launcher).name == "env":
            launcher = "env"
        if launcher not in LAUNCHER_FLAGS:
            break
        index += 1
        while index < len(words) and words[index].startswith("-"):
            flag = words[index]
            index += 1
            if flag == "--":
                break
            if flag == "-" or flag.startswith("--"):
                option, equals, _ = flag.partition("=")
                if not equals and option in LAUNCHER_FLAGS[launcher]:
                    continue
                if option not in LAUNCHER_VALUE_FLAGS[launcher]:
                    return None
                if not equals:
                    if index == len(words):
                        return None
                    index += 1
                continue

            short_options = iter(flag[1:])
            for short in short_options:
                option = "-" + short
                if launcher == "command" and option in ("-v", "-V"):
                    return len(words)
                if option in LAUNCHER_VALUE_FLAGS[launcher]:
                    if next(short_options, None) is None:
                        if index == len(words):
                            return None
                        index += 1
                    break
                if option not in LAUNCHER_FLAGS[launcher]:
                    return None
        if launcher == "env":
            while index < len(words):
                name, equals, _ = words[index].partition("=")
                if not equals or not ASSIGNMENT_NAME.fullmatch(name):
                    break
                index += 1
    return index


def publisher_arguments(argv):
    words = [shell_word(word.raw) for word in argv]
    index = launcher_command_index(words)
    if index is None:
        # An unsupported launcher option cannot prove a publisher or hide a
        # possible invocation from verification.
        return [] if any("publish-report" in word for word in words) else None
    if index == len(words):
        return None
    executable = Path(words[index]).name
    if executable == "publish-report":
        return argv[index + 1 :]
    if argv[index].raw not in TREND_PYTHON_WORDS and not executable.startswith(
        "python"
    ):
        return None

    index += 1
    while index < len(words) and words[index] in PYTHON_FLAGS:
        index += 1
    if index == len(words):
        return None
    if Path(words[index]).name != "generate.py":
        possible_runner = (
            words[index].startswith("-")
            and "publish-report" in words[index + 1 :]
            and any(Path(word).name == "generate.py" for word in words[index + 1 :])
        )
        return [] if possible_runner else None

    index += 1
    while index < len(words):
        if words[index] == "--service-dir":
            index += 2
        elif words[index].startswith("--service-dir="):
            index += 1
        else:
            break
    if index >= len(words):
        return None
    if words[index] == "publish-report":
        return argv[index + 1 :]
    if words[index].startswith("-") and "publish-report" in words[index + 1 :]:
        return []
    return None


def sop_shell_bindings(content, pin):
    chunks, prose = sop_sections(content)
    assignments = {"report_sha": set(), "trend_python": set()}
    for name, raw in SOP_PROSE_BINDING.findall(prose):
        assignments[name].add(shell_word(raw))

    bound_report = set()
    top_level_publisher = False
    publisher_invalid = False
    for chunk in chunks:
        for command in sop_commands(chunk):
            conflicts, proof, argv = command_assignments(command.words)
            if argv:
                decoded = [shell_word(word.raw) for word in argv]
                target = launcher_command_index(decoded)
                if decoded[0] in ("eval", ".", "source") or (
                    target is not None
                    and target < len(decoded)
                    and decoded[target] in ("eval", ".", "source")
                ):
                    raise ReleaseError(
                        "SOP contains unsupported dynamic shell evaluation"
                    )
            for word in conflicts:
                name, _, value = shell_word(word.raw).partition("=")
                if name in assignments:
                    assignments[name].add(value if not word.invalid else "")

            words = command.words + command.redirect_words
            args = publisher_arguments(argv)
            if args is not None:
                releases = publisher_releases((word.raw for word in args), bound_report)
                if releases != {pin} or any(
                    word.invalid or word.has_subst for word in words
                ):
                    publisher_invalid = True
                elif command.unconditional:
                    top_level_publisher = True

            if argv and shell_word(argv[0].raw) == "unset" and unsets_report_sha(argv):
                bound_report.clear()
            if command.unconditional and not any(
                word.invalid or word.expands or word.has_subst for word in words
            ):
                for word in proof:
                    name, _, value = shell_word(word.raw).partition("=")
                    if name == "report_sha":
                        bound_report = {value} if valid_sha(value) else set()

    return assignments, [pin] if top_level_publisher and not publisher_invalid else []


def sop_details(path, content, pin):
    bindings = {
        key: sorted(set(pattern.findall(content))) for key, pattern in BINDINGS.items()
    }
    try:
        assignments, publish_release = sop_shell_bindings(content, pin)
    except (ReleaseError, RecursionError):
        assignments = {"report_sha": set(), "trend_python": set()}
        publish_release = []
    bindings["report_sha"] = sorted(assignments["report_sha"])
    snapshot_path = BINDINGS["snapshot_paths"]
    bindings["git_verify"] = sorted(
        {
            sha
            for line in content.splitlines()
            if "git -C" in line
            for sha in SHA_REFERENCE.findall(snapshot_path.sub("", line))
        }
    )
    bindings["publish_release"] = publish_release
    interpreters = assignments["trend_python"]
    return {
        "path": str(path),
        "present": exists(path),
        "bindings": bindings,
        "trend_python": next(iter(interpreters)) if len(interpreters) == 1 else None,
        "matches_pin": all(shas == [pin] for shas in bindings.values()),
    }


def launchd_details(path, raw, launcher, launcher_raw=None, launcher_mode=None):
    try:
        plist = plistlib.loads(raw)
    except (ValueError, ExpatError) as e:
        raise ReleaseError("launchd plist could not be parsed") from e
    if not isinstance(plist, dict) or plist.get("Label") != JOB:
        raise ReleaseError("launchd daily job label does not match")
    argv = plist.get("ProgramArguments", [])
    if launcher_raw is None:
        launcher_raw = PREPARE.trusted_config_bytes(launcher)
        launcher_mode = launcher.lstat().st_mode
    if argv == [str(launcher)]:
        if launcher_mode is None or not launcher_mode & 0o100:
            raise ReleaseError(f"scheduled launcher {launcher} is not owner-executable")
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
        "StartInterval": plist.get("StartInterval"),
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


# The installed release CLI cannot import a snapshot to define the schema it trusts.
# These normalized declarations mirror paper_store.py and kelly_paper_source.py.
PAPER_DDL = {
    "CREATE TABLE position_history (identity TEXT, as_of TEXT, body TEXT NOT "
    "NULL, PRIMARY KEY(identity, as_of))",
    "CREATE TABLE positions (identity TEXT PRIMARY KEY, body TEXT NOT NULL)",
    "CREATE TABLE plans ( id TEXT PRIMARY KEY, report_day TEXT NOT NULL, body "
    "TEXT NOT NULL, created TEXT NOT NULL )",
    "CREATE TABLE current_plan ( report_day TEXT PRIMARY KEY, id TEXT NOT NULL "
    "REFERENCES plans(id) )",
    "CREATE TABLE replies ( event_id TEXT PRIMARY KEY, plan TEXT NOT NULL "
    "REFERENCES plans(id), body TEXT NOT NULL )",
    "CREATE TABLE approvals ( plan TEXT NOT NULL REFERENCES plans(id), item TEXT "
    "NOT NULL, quantity INTEGER NOT NULL, at TEXT NOT NULL, PRIMARY KEY (plan, "
    "item) )",
    "CREATE TABLE decisions ( plan TEXT NOT NULL REFERENCES plans(id), item TEXT "
    "NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY (plan, "
    "item) )",
    "CREATE TABLE attempts ( token TEXT PRIMARY KEY, economic_key TEXT NOT NULL, "
    "plan TEXT NOT NULL REFERENCES plans(id), item TEXT NOT NULL, quantity "
    "INTEGER NOT NULL, number INTEGER NOT NULL, state TEXT NOT NULL, order_id "
    "TEXT, filled INTEGER, filled_notional TEXT, reason TEXT, reconciled TEXT, "
    "UNIQUE (economic_key, number) )",
    "CREATE TABLE retries ( token TEXT PRIMARY KEY REFERENCES attempts(token), "
    "event_id TEXT NOT NULL REFERENCES replies(event_id), quantity INTEGER NOT "
    "NULL, at TEXT NOT NULL )",
    "CREATE TABLE attempt_dispatches ( token TEXT PRIMARY KEY REFERENCES "
    "attempts(token) ON DELETE CASCADE, mode TEXT NOT NULL CHECK(mode IN "
    "('opening', 'late', 'retry')), event_id TEXT NOT NULL REFERENCES "
    "replies(event_id), submitted_at TEXT, reference_price TEXT NOT NULL )",
    "CREATE TABLE exit_receipts ( token TEXT NOT NULL REFERENCES attempts(token), "
    "at TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (token, at, body) )",
    "CREATE TABLE danger_authorizations ( token TEXT PRIMARY KEY REFERENCES "
    "attempts(token) ON DELETE CASCADE, body TEXT NOT NULL, submitted_at TEXT )",
}


def paper_schema_without(*removed):
    return frozenset(ddl for ddl in PAPER_DDL if ddl.split()[2] not in removed)


PAPER_SCHEMAS = (
    paper_schema_without(
        "danger_authorizations",
        "exit_receipts",
        "attempt_dispatches",
        "positions",
        "position_history",
    ),
    paper_schema_without(
        "danger_authorizations", "exit_receipts", "attempt_dispatches"
    ),
    paper_schema_without("danger_authorizations", "exit_receipts"),
    paper_schema_without("danger_authorizations"),
    paper_schema_without("exit_receipts"),
    frozenset(PAPER_DDL),
)


MANUAL_SCHEMA = frozenset(
    {
        "CREATE TABLE events ( seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL UNIQUE, "
        "source_id TEXT NOT NULL UNIQUE, fingerprint TEXT NOT NULL, "
        "recorded_at TEXT NOT NULL, "
        "body TEXT NOT NULL )",
        "CREATE TABLE source_replays ( source_id TEXT PRIMARY KEY, "
        "event_id TEXT NOT NULL, "
        "fingerprint TEXT NOT NULL )",
        "CREATE TABLE deliveries ( event_id TEXT PRIMARY KEY, "
        "report_day TEXT NOT NULL, "
        "revision TEXT NOT NULL, digest TEXT NOT NULL, basename TEXT NOT NULL )",
    }
)


@contextmanager
def read_ledger(path, supported_schemas):
    list_directory(path.parent)
    if path.parent.lstat().st_mode & 0o077:
        raise ReleaseError(f"{path.parent} is not private")
    validate_readonly_database(path)
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        # Keep schema and row reads consistent. Callers close this before writing.
        db.execute("BEGIN")
        if [row[0] for row in db.execute("PRAGMA quick_check")] != ["ok"]:
            raise ReleaseError(f"{path}: SQLite integrity check failed")
        if db.execute("PRAGMA foreign_key_check").fetchall():
            raise ReleaseError(f"{path}: SQLite foreign key check failed")
        schema = {
            " ".join(row[0].split())
            for row in db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL")
        }
        if schema not in supported_schemas:
            raise ReleaseError(f"{path}: canonical SQLite schema is unavailable")
        yield db


def validate_readonly_database(path):
    with owner_file(path, private=True) as stream:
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
        origin = value.get("origin")
        if isinstance(origin, dict) and "report" in origin:
            report = origin["report"]
            if not isinstance(report, str) or not REPORT_REFERENCE.search(report):
                raise ReleaseError("invalid stored report origin reference")
        days = [value[field] for field in REPORT_DAY_FIELDS if field in value]
        day = days[0] if days else report_day
        if any(other != day for other in days[1:]):
            raise ReleaseError("conflicting report day fields in stored record")
        if report_day is not None and day != report_day:
            raise ReleaseError(
                f"nested report day conflicts with enclosing day {report_day}"
            )
        for field in ("report_version", "revision", "report_revision"):
            revision = value.get(field)
            if revision is None:
                continue
            if type(revision) is int and revision > 0:
                revision = f"v{revision:02d}"
            if not isinstance(revision, str):
                raise ReleaseError("invalid stored report revision")
            reports.add(trusted_report_reference(day, revision))
        for key, item in value.items():
            scan_references(key, commits, reports)
            scan_references(item, commits, reports, day)


def sqlite_references(path, schemas):
    commits, reports = set(), set()
    try:
        with read_ledger(path, schemas) as db:
            tables = [
                row[0]
                for row in db.execute(
                    "SELECT name FROM sqlite_schema "
                    "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
                )
            ]
            # Child rows can inherit the plan's report day through a real foreign key.
            # A missing foreign key must not match an unrelated NULL primary key.
            plan_days = {}
            if "plans" in tables:
                plan_days = {
                    row["id"]: row["report_day"]
                    for row in db.execute("SELECT id, report_day FROM plans")
                    if row["id"] is not None
                }
            attempt_days = {}
            if "attempts" in tables:
                attempt_days = {
                    row["token"]: plan_days.get(row["plan"])
                    for row in db.execute("SELECT token, plan FROM attempts")
                    if row["token"] is not None
                }
            for table in tables:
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
                    default_day = (
                        values.get("report_day")
                        or plan_days.get(values.get("plan"))
                        or attempt_days.get(values.get("token"))
                    )
                    scan_references(
                        values,
                        commits,
                        reports,
                        default_day if isinstance(default_day, str) else None,
                    )
    except (OSError, ValueError, TypeError, sqlite3.Error) as e:
        raise ReleaseError(f"{path}: {e}") from e
    return commits, reports


def held_lock(path):
    with owner_file(path) as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def verified_edition(evidence, day, revision):
    trusted_report_reference(day, revision)
    path = evidence / revision / "report-verification.json"
    try:
        info = read_json(path)
    except (OSError, ValueError) as e:
        raise ReleaseError(f"{path} could not be verified: {e}") from e
    source = info.get("source")
    checks = info.get("checks")
    digest = info.get("report_sha256")
    if (
        (info.get("report_date"), info.get("revision"), info.get("status"))
        != (day, revision, "reader_verified")
        or not isinstance(source, dict)
        or not valid_sha(source.get("commit"))
        or not isinstance(digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", digest)
        or not isinstance(checks, dict)
        or any(
            checks.get(flag) is not True
            for flag in ("template", "privacy", "allowlist", "evidence_consistency")
        )
    ):
        raise ReleaseError(f"{path} does not verify the edition")
    return info


def report_revisions(evidence):
    names = []
    for path in list_directory(evidence):
        if not REVISION.fullmatch(path.name):
            continue
        if path.is_symlink() or not path.is_dir():
            raise ReleaseError(f"{path} is not a report revision directory")
        names.append(path.name)
    if len({int(name[1:]) for name in names}) != len(names):
        raise ReleaseError(f"{evidence} contains ambiguous report revisions")
    return sorted(names, key=lambda name: int(name[1:]))


def latest_edition(evidence, day, revisions):
    pointer = evidence / "latest-revision.json"
    if not revisions:
        if exists(pointer):
            raise ReleaseError(f"{pointer} references a missing report revision")
        return None
    newest = revisions[-1]
    if exists(pointer):
        selected = read_json(pointer)
        if (selected.get("report_date"), selected.get("revision")) != (day, newest):
            raise ReleaseError(f"{pointer} does not match newest revision {newest}")
    return verified_edition(evidence, day, newest)


def upload_matches_edition(day, pin, revision, verification, upload, launch=None):
    digest = verification.get("report_sha256")
    return (
        isinstance(digest, str)
        and re.fullmatch(r"[0-9a-f]{64}", digest)
        and upload.get("uploaded") is True
        and upload.get("day") == day
        and upload.get("revision") == revision
        and upload.get("source_sha256", upload.get("sha256")) == digest
        and (
            upload["release"] == pin
            if "release" in upload
            else not {"basename", "path"} & upload.keys()
            and upload.get("sha256") == digest
        )
        and (launch is None or upload.get("launch") == launch["launch"])
    )


def prior_release_receipts(evidence, pins, state, revisions, latest):
    day = evidence.name
    if latest is None or any(
        verified_edition(evidence, day, revision)["source"]["commit"] in pins
        for revision in revisions
    ):
        return False
    references = set()
    for key in (*STATE_REFERENCES, "host-status.json"):
        if key != "companion.json":
            scan_references(state.get(key), references, set(), day)
    return not pins.intersection(references)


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
            re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", item.strip())
            if isinstance(item, str)
            else None
        )
        if not name:
            raise ReleaseError(
                f"unsupported runtime dependency specifier or marker: {item}"
            )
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
    def __init__(self, options, *, ci_verifier=None):
        self.options = options
        self.ci_verifier = ci_verifier or verify_main_ci
        self.home = options.home.resolve(strict=True)
        self.repo = options.repo.resolve(strict=False)
        self.config = self.home / ".config/trend-animals"
        self.backups = self.config / "release-backups"
        self.latest_transition = self.backups / "latest-transition.json"
        self.releases = self.config / "skill-releases"
        self.sop = self.config / SOP_FILE
        self.pin = self.config / RELEASE_FILE
        self.plist = self.home / "Library/LaunchAgents" / (JOB + ".plist")
        self.launcher = self.config / LAUNCHER
        self.state = self.config / "daily-state"
        self.data = self.home / ".local/share/trend-animals"
        self.evidence = self.data / "reports/_evidence"
        self.dispatch = self.data / ".dispatch"
        self.claims = self.data / ".claims"
        self.paper_state = self.evidence / ".paper-entry"
        self.paper_database = self.paper_state / "state.sqlite3"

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

    def paper_host_locks(self):
        return [
            path
            for path in list_directory(self.paper_state)
            if path.name == "display.lock" or path.match("scheduled-danger-*.lock")
        ]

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
            "in_flight": self.in_flight(active["PIN"]),
            "snapshots": self.snapshot_status(snapshots, pins, registered),
            "snapshot_scan_error": scan_error,
        }

    def report_days(self, state_entries):
        today = self.options.now.date()
        yesterday = (today - timedelta(days=1)).isoformat()
        tomorrow = (today + timedelta(days=1)).isoformat()
        dispatch = self.dispatch / f"trend507-{tomorrow}"
        days = [today.isoformat(), yesterday]
        if (
            self.options.now.hour >= 16
            or any(path.name.startswith(f"{tomorrow}.") for path in state_entries)
            or exists(self.evidence / tomorrow)
            or exists(dispatch.with_suffix(".attempted"))
            or exists(dispatch.with_suffix(".lock"))
            or exists(self.claims / f".official-publisher-{tomorrow}.lock")
        ):
            days.append(tomorrow)
        return days

    def paper_attempt_blockers(self, days, yesterday):
        path = self.paper_database
        if not exists(path):
            return []
        reasons = []
        with read_ledger(path, PAPER_SCHEMAS) as db:
            rows = db.execute(
                "SELECT attempts.token, attempts.item, plans.id AS plan_id, "
                "plans.report_day, plans.body FROM attempts LEFT JOIN plans "
                "ON plans.id=attempts.plan "
                "WHERE attempts.state IN ('active', 'unknown')"
            )
            for row in rows:
                token, day, plan_id = row["token"], row["report_day"], row["plan_id"]
                if plan_id is None:
                    reasons.append(f"orphaned active/unknown paper attempt {token}")
                    continue
                try:
                    if (
                        not isinstance(day, str)
                        or date.fromisoformat(day).isoformat() != day
                    ):
                        raise ValueError("retained report day is invalid")
                    plan = json_object(row["body"])
                    if (plan.get("id"), plan.get("date")) != (plan_id, day):
                        raise ValueError("retained plan identity differs")
                    if day not in days:
                        continue
                    if not isinstance(plan.get("lines"), list):
                        raise ValueError("retained plan lines are unavailable")
                    matches = [
                        line
                        for line in plan["lines"]
                        if isinstance(line, dict) and line.get("item") == row["item"]
                    ]
                    if len(matches) != 1:
                        raise ValueError("attempt does not identify one plan line")
                    close = datetime.fromisoformat(matches[0]["closes_at"])
                    if close.utcoffset() is None:
                        raise ValueError("market close has no timezone")
                except (ValueError, KeyError, TypeError) as e:
                    reasons.append(
                        f"unresolved active/unknown paper attempt {token} on {day}: {e}"
                    )
                    continue
                if day != yesterday:
                    reasons.append(f"{day} has active/unknown paper attempt {token}")
                elif close > self.options.now:
                    reasons.append(
                        f"{day} paper attempt {token} pending until {close.isoformat()}"
                    )
        return reasons

    def in_flight(self, pin, *, extra_pins=()):
        reasons = []
        try:
            entries = list_directory(self.state)
        except (OSError, ValueError) as e:
            entries = []
            reasons.append(f"daily-state cannot be read: {e}")
        host_locks = [
            path
            for path in entries
            if path.name == "hourly.lock"
            or path.name.endswith((".host.lock", ".sync.lock"))
        ]
        try:
            host_locks.extend(self.paper_host_locks())
        except (OSError, ValueError) as e:
            reasons.append(f"paper host locks cannot be read: {e}")
        for path in host_locks:
            try:
                if held_lock(path):
                    reasons.append(f"{path.name} is held")
            except (OSError, ValueError) as e:
                reasons.append(f"{path.name}: {e}")
        days = self.report_days(entries)
        yesterday = days[1]
        try:
            reasons.extend(self.paper_attempt_blockers(days, yesterday))
        except (OSError, ValueError, sqlite3.Error) as e:
            reasons.append(f"paper attempt state is unverifiable: {e}")
        prior_settled = not reasons
        for day in days:
            reasons.extend(
                self.report_day_blockers(
                    day,
                    entries,
                    {pin, *extra_pins},
                    allow_prior_receipts=day == yesterday and prior_settled,
                )
            )
        return {"blocked": bool(reasons), "reasons": reasons}

    def launch_owner(self, day, launch):
        if (
            launch.get("day") != day
            or launch.get("name") != f"trend507-{day}"
            or launch.get("home") != str(self.home)
            or launch.get("root") != str(self.data)
            or not re.fullmatch(r"[0-9a-f]{32}", launch.get("launch") or "")
            or not re.fullmatch(r"t[0-9a-z]+", launch.get("terminal") or "")
            or type(launch.get("created_ms")) is not int
            or not isinstance(launch.get("argv"), list)
            or not launch["argv"]
            or not all(isinstance(arg, str) and arg for arg in launch["argv"])
            or not all(
                isinstance(launch.get(key), str) and launch[key]
                for key in ("tab", "space")
            )
        ):
            raise ReleaseError(f"{day} scheduled launch receipt is invalid")
        terminal = launch["terminal"]
        result = process(
            [str(self.home / ".local/bin/hc"), "get", terminal, "--json"],
            check=False,
        )
        if result.returncode:
            if result.returncode == 3:
                error = json_object(result.stderr).get("error")
                if isinstance(error, dict) and error.get("kind") == "not_found":
                    return
            raise ReleaseError(f"{day} original tab {terminal} could not be inspected")
        info = json_object(result.stdout)
        labels = info.get("labels") or {}
        unverified = f"{day} original tab {terminal} identity is unverified"
        if (
            info.get("created_ms") != launch["created_ms"]
            or info.get("cwd") != launch["root"]
            or info.get("argv") != launch["argv"]
            or labels.get("herdr.tab") != launch["tab"]
            or labels.get("herdr.space") != launch["space"]
        ):
            raise ReleaseError(unverified)
        if info.get("state") == "finished":
            return
        status = info.get("status") or {}
        foreground = info.get("foreground") or {}
        if (
            info.get("state") != "live"
            or status.get("app") != "codex"
            or foreground.get("name") != "codex"
            or foreground.get("cwd") != launch["root"]
            or type(foreground.get("pid")) is not int
            or foreground["pid"] <= 0
        ):
            raise ReleaseError(unverified)
        if status.get("state") not in ("idle", "done"):
            raise ReleaseError(f"{day} original tab {terminal} is active")

    def check_launch_completion(self, day, launch):
        completion = self.evidence / day / "daily-completion.json"
        if not exists(completion):
            return
        record = read_json(completion)
        ident = launch["launch"]
        if record.get("launch") == ident and (
            record.get("pending") is not False
            or record.get("collection", "complete") != "complete"
            or record.get("recheck", "not_scheduled")
            not in ("complete", "not_scheduled")
            or record.get("next_check_execution") not in (None, "complete")
            or record.get("sync", "uploaded") != "uploaded"
        ):
            raise ReleaseError(f"{completion} is pending for launch {ident}")

    def check_handoff(self, day, latest, state, pins):
        handoff = state.get("paper-handoff.json", {})
        launch = state.get("launch.json", {}).get("launch")
        today = self.options.now.date().isoformat()
        if handoff and (
            handoff.get("day") != day
            or (launch is not None and handoff.get("launch") != launch)
            or not STATE_FILE_CHECKS["paper-handoff.json"](handoff)
        ):
            raise ReleaseError(f"{day}.paper-handoff.json is unfinished or unverified")
        revision = handoff.get("revision")
        if handoff and not valid_revision(revision):
            raise ReleaseError(f"{day}.paper-handoff.json lacks a valid revision")
        current = latest is not None and revision == latest["revision"]
        proof = None
        if revision is not None:
            proof = (
                latest
                if current
                else verified_edition(self.evidence / day, day, revision)
            )
            if (
                handoff.get("release") != proof["source"]["commit"]
                or handoff.get("source_sha256") != proof["report_sha256"]
                or any(
                    handoff.get(key) != proof[key]
                    for key in ("projection_sha256", "selection_sha256")
                    if key in proof
                )
            ):
                raise ReleaseError(
                    f"{day}.paper-handoff.json disagrees with its verified edition"
                )
        if day == today and current and handoff.get("phase") == "planning":
            raise ReleaseError(
                f"{day}.paper-handoff.json has an unfinished execution phase"
            )

        identity = ("token", "launch", "revision")
        for entry in state.get("paper-handoff-sends.json", {}).values():
            if not isinstance(entry, dict):
                raise ReleaseError(
                    f"{day}.paper-handoff-sends.json has a malformed entry"
                )
            if (
                entry.get("day") not in (None, day)
                or (launch is not None and entry.get("launch") not in (None, launch))
                or (entry.get("release") is not None and entry["release"] not in pins)
            ):
                continue
            outcome = entry.get("request_outcome")
            if outcome == "sent" and entry.get("completed_at") is not None:
                continue
            if (
                outcome == "not_sent"
                and day <= today
                and entry.get("phase") == "planning"
                and handoff.get("phase") == "execution"
                and proof is not None
                and proof["source"]["commit"] in pins
                and all(
                    entry.get(key) and entry[key] == handoff.get(key)
                    for key in identity
                )
            ):
                # The producer omits completed_at on not_sent. Any unfinished
                # execution entry is still checked by this loop.
                continue
            raise ReleaseError(f"{day}.paper-handoff-sends.json has an unfinished send")

    def check_manual_delivery(self, evidence, day, upload, *, prior_release=False):
        if upload.get("uploaded") is not True:
            return
        revision = upload.get("revision")
        if not valid_revision(revision):
            if prior_release:
                return
            raise ReleaseError(f"{day}.upload.json has missing or invalid revision")
        proof = verified_edition(evidence, day, revision)
        path = evidence / revision / "paper-display.json"
        if not exists(path):
            if upload.get("sha256") != proof["report_sha256"]:
                raise ReleaseError(
                    f"{day}/{revision} uploaded display differs from frozen report "
                    "without paper-display.json"
                )
            return
        manifest = read_json(path)
        if (
            manifest.get("report_date") != day
            or manifest.get("revision") != revision
            or manifest.get("source", {}).get("commit") != proof["source"]["commit"]
            or manifest.get("source_sha256") != proof["report_sha256"]
            or manifest.get("display_sha256") != upload.get("sha256")
        ):
            raise ReleaseError(
                f"{day}/{revision} manual display does not match the upload"
            )
        events = manifest.get("manual_events", [])
        if not isinstance(events, list) or not all(
            isinstance(x, str) and x for x in events
        ):
            raise ReleaseError(
                f"{day}/{revision} manual delivery event list is invalid"
            )
        if not events:
            return
        error = f"{day}/{revision} has unacknowledged manual delivery events"
        try:
            with read_ledger(
                self.data / "manual-paper/trades.sqlite3",
                (MANUAL_SCHEMA,),
            ) as db:
                if any(
                    db.execute(
                        "SELECT 1 FROM deliveries WHERE event_id=?", (event,)
                    ).fetchone()
                    is None
                    for event in events
                ):
                    raise ReleaseError(error)
        except (OSError, sqlite3.Error, ValueError) as e:
            raise ReleaseError(error if str(e) == error else f"{error}: {e}") from e

    def report_day_blockers(self, day, entries, pins, *, allow_prior_receipts):
        evidence = self.evidence / day
        dispatch = self.dispatch / f"trend507-{day}"
        reasons = [
            f"{path} exists"
            for path in (
                self.state / f"{day}.stage",
                evidence / "publication-pending.json",
            )
            if exists(path)
        ]
        state = {}
        prefix = f"{day}."
        for path in entries:
            if path.name.startswith(prefix) and path.suffix == ".json":
                try:
                    state[path.name.removeprefix(prefix)] = read_json(path)
                except (OSError, ValueError) as e:
                    reasons.append(f"{path.name} cannot be verified: {e}")

        launch = state.get("launch.json")
        try:
            list_directory(self.dispatch)
            list_directory(self.claims)
            for lock in (
                dispatch.with_suffix(".lock"),
                self.claims / f".official-publisher-{day}.lock",
                evidence / "daily-completion.json.lock",
            ):
                if exists(lock) and held_lock(lock):
                    reasons.append(f"{lock} is held")
            if launch is not None:
                self.launch_owner(day, launch)
                self.check_launch_completion(day, launch)
            elif exists(dispatch.with_suffix(".attempted")):
                reasons.append(f"{day} dispatch was attempted without a launch receipt")
        except (*RELEASE_ERRORS, AttributeError) as e:
            reasons.append(f"{day} launch state cannot be verified: {e}")

        unfinished = {
            name
            for name, finished in STATE_FILE_CHECKS.items()
            if name in state and not finished(state[name])
        }
        try:
            upload = state.get("upload.json", {})
            revisions = report_revisions(evidence)
            latest = latest_edition(evidence, day, revisions)
            edition_pin = latest["source"]["commit"] if latest is not None else None
            refs = {
                ref
                for arg in (launch["argv"] if launch is not None else ())
                for ref in SHA_REFERENCE.findall(arg)
            }
            active_edition = edition_pin in pins
            prior_launch = (
                edition_pin is not None and refs == {edition_pin} and not active_edition
            )
            matched_upload = (
                active_edition or prior_launch
            ) and upload_matches_edition(
                day,
                edition_pin,
                latest["revision"],
                latest,
                upload,
                launch,
            )
            if active_edition and not matched_upload:
                reasons.append(
                    f"{day}/{latest['revision']} is verified but the upload binding "
                    "is unverified"
                )

            launch_pins = pins | {edition_pin} if prior_launch else pins
            self.check_handoff(day, latest, state, launch_pins)
            # Yesterday's clearly settled prior release may still have incomplete
            # upload receipts. A prior launch must also identify a different pin.
            prior = (
                allow_prior_receipts
                and not reasons
                and (launch is not None or unfinished or upload.get("uploaded") is True)
                and prior_release_receipts(evidence, pins, state, revisions, latest)
            )
            self.check_manual_delivery(evidence, day, upload, prior_release=prior)
            if launch is not None:
                if not (prior and refs and pins.isdisjoint(refs)):
                    ident = launch["launch"]
                    host = state.get("host-status.json", {})
                    if (
                        not matched_upload
                        or host.get("launch") != ident
                        or host.get("status") != "uploaded"
                    ):
                        reasons.append(
                            f"{day} launch has no verified completion for {ident}"
                        )
                    companion = state.get("companion.json")
                    if companion is not None and (
                        companion.get("day"),
                        companion.get("launch"),
                    ) != (day, ident):
                        reasons.append(
                            f"{day}.companion.json does not prove completion "
                            f"of launch {ident}"
                        )
            if (
                prior
                and not reasons
                and unfinished <= {"upload.json", "host-status.json"}
            ):
                unfinished.clear()
        except (*RELEASE_ERRORS, AttributeError) as e:
            reasons.append(f"{day} report verification is unavailable: {e}")
        reasons.extend(
            f"{day}.{name} indicates unfinished work" for name in sorted(unfinished)
        )
        return reasons

    def require_settled(self, pin, *, extra_pins=()):
        result = self.in_flight(pin, extra_pins=extra_pins)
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
        require_detached_snapshot(snapshot)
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

    def managed_paths(self):
        return (
            self.pin,
            self.sop,
            self.plist,
            *(self.config / name for name in (*PREPARE.SOURCES, "daily_lifecycle.py")),
        )

    def manifest_bindings(self, versions):
        return {
            str(path.relative_to(self.home)): version_binding(version)
            for path, version in versions.items()
        }

    def write_transitions(self, slots, *, restore_on_sync_error=None):
        raw = json.dumps(slots).encode()
        recovery = (
            json.dumps(restore_on_sync_error).encode()
            if restore_on_sync_error is not None
            else None
        )
        atomic_file(self.latest_transition, raw, 0o600, restore_on_sync_error=recovery)

    def read_transitions(self):
        slots = {"applied": None, "pending": None}
        if not exists(self.latest_transition):
            return slots
        with owner_file(self.latest_transition, private=True) as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            raise ReleaseError(TRANSITION_ERROR)
        latest = json_object(raw)
        if latest.keys() == slots.keys():
            slots = latest
        else:
            # Existing backups used one flat record and a state field.
            state = latest.pop("state", None)
            if isinstance(state, str) and state in slots:
                slots[state] = latest
            elif state != "rolled_back":
                raise ReleaseError(TRANSITION_ERROR)
        for record in slots.values():
            if record is not None and (
                not isinstance(record, dict)
                or record.keys()
                != {"backup", "transition_id", "previous_pin", "target_sha"}
                or not isinstance(record["backup"], str)
                or not record["backup"].startswith("pre-")
                or "/" in record["backup"]
                or not isinstance(record["transition_id"], str)
                or not re.fullmatch(r"[0-9a-f]{32}", record["transition_id"])
                or not valid_sha(record["previous_pin"])
                or not valid_sha(record["target_sha"])
            ):
                raise ReleaseError(TRANSITION_ERROR)
        return slots

    def require_transition(self, directory, binding):
        slots = self.read_transitions()
        active = slots["pending"] or slots["applied"]
        if directory.parent != self.backups or active != binding:
            raise ReleaseError(TRANSITION_ERROR)
        return slots

    def backup(
        self, previous, sha, original, versions, updates, installed, target_launchd
    ):
        root = self.backups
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
        for path, version in original.items():
            if version is not None:
                entry = directory / path.relative_to(self.home)
                entry.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                atomic_file(entry, version[0], 0o600)
        binding = {
            "transition_id": uuid.uuid4().hex,
            "previous_pin": previous,
            "target_sha": sha,
        }
        manifest = {
            **binding,
            "created_at": self.options.now.isoformat(),
            "interpreters": versions,
            "files": self.manifest_bindings(original),
            "target_files": self.manifest_bindings(updates),
            "installed_state": self.manifest_bindings(installed | updates),
        }
        if self.plist in updates:
            manifest["target_launchd"] = {
                key: target_launchd[key] for key in LAUNCHD_SUMMARY
            }
        atomic_file(
            directory / BACKUP_MANIFEST, json.dumps(manifest, indent=2).encode(), 0o600
        )
        subdirectories = [path for path in directory.rglob("*") if path.is_dir()]
        for path in sorted(
            subdirectories, key=lambda entry: (-len(entry.parts), entry)
        ):
            fsync_directory(path)
        for path in (directory, root, root.parent):
            fsync_directory(path)
        transition = binding | {"backup": directory.name}
        return directory, transition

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

    def prepare_updates(self, snapshot, paths, updates):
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
            if file_version(candidate)[0] != updates[self.pin][0]:
                raise ReleaseError("prepare.py produced inconsistent release bindings")
            for name, target in paths.items():
                mode = 0o700 if name == LAUNCHER else 0o600
                updates[target] = (trusted_bytes(output / name), mode)

    def switch(self):
        args = self.options
        slots = self.read_transitions()
        if slots["pending"] is not None:
            raise ReleaseError(
                "roll back the pending release transition before switching"
            )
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
        prior_snapshot = self.releases / old
        if active["SERVICE_ROOT"] != str(prior_snapshot / SERVICE):
            raise ReleaseError("active SERVICE_ROOT does not identify the PIN snapshot")
        require_detached_snapshot(prior_snapshot)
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
        self.require_settled(old)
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
        schedule_changed = False
        if args.with_schedule:
            planned_plist = (PREPARE.schedule_candidate(self.home), 0o600)
            schedule_changed = planned_plist != file_version(self.plist)
            if schedule_changed and not args.reload_launchd:
                raise ReleaseError(
                    "changing the launchd plist requires --reload-launchd"
                )
        reload_required = args.reload_launchd and schedule_changed
        plan = {
            "sha": sha,
            "previous_pin": old,
            "ci": ci,
            "applied": False,
            "dry_run": not args.apply,
            "sop_replacements_count": count,
            "host_sync": args.sync_host,
            "launchd_reload": reload_required,
            "actions": [
                *(["create_detached_snapshot"] if not present else []),
                "back_up_installed_files",
                *(["prepare_host_candidates"] if args.sync_host else []),
                "update_pin_and_sop",
                *(["install_host_candidates"] if args.sync_host else []),
                *(["reload_launchd"] if reload_required else []),
                "verify_release",
            ],
            "files": [str(path) for path in (self.pin, self.sop, *paths.values())],
            "interpreters": versions,
        }
        require_loaded_launchd(self.plist, launchd)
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
        if (
            active != parse_release(original[self.pin][0])
            or content.encode() != original[self.sop][0]
        ):
            raise ReleaseError("active release changed during planning")
        candidate_launchd = None
        if args.sync_host:
            self.prepare_updates(snapshot, paths, updates)
            candidate_launchd = launchd_details(
                self.plist,
                updates[self.plist][0]
                if self.plist in updates
                else PREPARE.trusted_config_bytes(self.plist),
                self.launcher,
                launcher_raw=updates[self.launcher][0],
                launcher_mode=updates[self.launcher][1],
            )
            if candidate_launchd["interpreter"] != launchd["interpreter"]:
                interpreters(
                    project,
                    candidate_launchd["interpreter"],
                    sop["trend_python"],
                    source / "src",
                )
        self.require_settled(old)
        installed = {path: file_version(path) for path in self.managed_paths()}
        if any(installed[path] != version for path, version in original.items()):
            raise ReleaseError("installed files changed during switch planning")
        if args.with_schedule and (
            updates[self.plist] != planned_plist
            or schedule_changed != (updates[self.plist] != original[self.plist])
        ):
            raise ReleaseError("launchd plist changed during switch planning")
        skip_reload = args.reload_launchd and not reload_required
        live_readback = require_loaded_launchd(
            self.plist, candidate_launchd if skip_reload else launchd
        )
        if updates == original:
            return {
                **plan,
                "applied": True,
                "changed": False,
                "backup_dir": None,
                "launchd_readback": live_readback if skip_reload else None,
                "verification": self.verify(sha),
            }
        backup, transition = self.backup(
            old,
            sha,
            original,
            versions,
            updates,
            installed,
            candidate_launchd,
        )
        return self.install_release(
            plan | {"changed": True},
            updates,
            original,
            backup,
            {"applied": transition, "pending": None},
            replaced=old,
            schedule=candidate_launchd if reload_required else None,
            loaded_schedules=(launchd,),
            readback=live_readback if skip_reload else None,
            starting_slots=slots,
            pending_transition=transition,
        )

    def install_release(
        self,
        plan,
        updates,
        original,
        backup,
        completed_slots,
        *,
        replaced,
        schedule,
        loaded_schedules,
        allow_unloaded=False,
        readback=None,
        starting_slots=None,
        pending_transition=None,
    ):
        files_installed = False
        pending_written = False
        pending_slots = starting_slots
        try:
            if (
                starting_slots is not None
                and starting_slots["pending"] != pending_transition
            ):
                pending_slots = starting_slots | {"pending": pending_transition}
                self.write_transitions(
                    pending_slots, restore_on_sync_error=starting_slots
                )
                pending_written = True
            update_files(updates, original)
            files_installed = True
            readback = (
                reload_launchd(
                    self.plist,
                    schedule,
                    before=loaded_schedules,
                    allow_unloaded=allow_unloaded,
                )
                if schedule is not None
                else readback
            )
            sha = plan["sha"]
            verified = self.verify(sha, replaced if sha != replaced else None)
            self.write_transitions(completed_slots, restore_on_sync_error=pending_slots)
        except RELEASE_ERRORS as e:
            details = dict(getattr(e, "details", {}))
            details["backup_dir"] = str(backup)
            if (
                pending_written
                and not files_installed
                and not details.get("recovery_failures")
            ):
                try:
                    if all(
                        file_version(path) == version
                        for path, version in original.items()
                    ):
                        self.write_transitions(starting_slots)
                except RELEASE_ERRORS as cleanup:
                    details["transition_cleanup_error"] = str(cleanup)
            raise ReleaseError(str(e), **details) from e
        return {
            **plan,
            "applied": True,
            "backup_dir": str(backup),
            "launchd_readback": readback,
            "verification": verified,
        }

    def read_backup(self, directory):
        if directory.parent != self.backups:
            raise ReleaseError(TRANSITION_ERROR)
        list_directory(directory)
        if directory.lstat().st_mode & 0o077:
            raise ReleaseError("backup directory must be private to the current owner")
        manifest = read_json(directory / BACKUP_MANIFEST)
        previous, target_sha = manifest["previous_pin"], manifest["target_sha"]
        require_sha(previous)
        require_sha(target_sha)
        transition = {
            "backup": directory.name,
            "transition_id": manifest.get("transition_id"),
            "previous_pin": previous,
            "target_sha": target_sha,
        }
        self.require_transition(directory, transition)
        allowed = {
            str(path.relative_to(self.home)): path for path in self.managed_paths()
        }
        files, targets, installed = (
            manifest.get("files"),
            manifest.get("target_files"),
            manifest.get("installed_state"),
        )
        if (
            not all(isinstance(group, dict) for group in (files, targets, installed))
            or files.keys() - allowed.keys()
            or targets.keys() != files.keys()
            or installed.keys() != allowed.keys()
        ):
            raise ReleaseError(
                "backup manifest does not identify a complete installed transition"
            )
        for group in (files, targets, installed):
            for name, binding in group.items():
                validate_binding(binding, name)
        if any(installed[name] != binding for name, binding in targets.items()):
            raise ReleaseError("backup manifest has conflicting target file bindings")
        updates = {}
        for name, record in files.items():
            if absent_binding(record):
                updates[allowed[name]] = None
                continue
            raw = trusted_bytes(directory / name)
            if hashlib.sha256(raw).hexdigest() != record["sha256"]:
                raise ReleaseError(f"backup digest does not match: {name}")
            updates[allowed[name]] = (raw, record["mode"])
        if any(updates.get(path) is None for path in (self.pin, self.sop)):
            raise ReleaseError("backup requires both prior release bindings and SOP")
        if self.plist in updates and updates[self.plist] is None:
            raise ReleaseError("backup does not contain a prior launchd plist")
        target_launchd = (
            validate_launchd_summary(manifest.get("target_launchd"))
            if self.plist in updates
            else None
        )
        return transition, updates, targets, installed, target_launchd

    def transition_state(
        self,
        directory,
        transition,
        updates,
        targets,
        installed,
        reload,
        prior_launchd,
        target_launchd,
    ):
        slots = self.require_transition(directory, transition)
        previous, target = transition["previous_pin"], transition["target_sha"]
        message = TRANSITION_ERROR
        if self.active()["PIN"] not in (previous, target):
            raise ReleaseError(message)
        actual = {path: file_version(path) for path in self.managed_paths()}
        bindings = self.manifest_bindings(actual)
        prior = self.manifest_bindings(updates)
        for name, current in bindings.items():
            accepted = (
                (prior[name], targets[name]) if name in prior else (installed[name],)
            )
            if current not in accepted:
                raise ReleaseError(message)
        original = {path: actual[path] for path in updates}
        readback = None
        if reload:
            loaded = loaded_launchd(self.plist)
            if loaded is not None:
                if matches_launchd(loaded, prior_launchd):
                    if original == updates:
                        readback = unchanged_launchd_readback(
                            self.plist, loaded, prior_launchd
                        )
                elif not matches_launchd(loaded, target_launchd):
                    raise ReleaseError(message)
        else:
            require_loaded_launchd(self.plist, prior_launchd)
        return original, slots, readback

    def rollback(self):
        args = self.options
        directory = args.backup_dir.absolute()
        transition, updates, targets, installed, target_launchd = self.read_backup(
            directory
        )
        previous, target = transition["previous_pin"], transition["target_sha"]
        active = self.active()
        pin = active["PIN"]
        plist_changed = False
        if self.plist in updates:
            name = str(self.plist.relative_to(self.home))
            prior_plist = version_binding(updates[self.plist])
            plist_changed = (
                prior_plist != targets[name]
                or file_version(self.plist) != updates[self.plist]
            )
        if plist_changed and not args.reload_launchd:
            raise ReleaseError(
                "rolling back a launchd schedule change requires --reload-launchd"
            )
        reload = args.reload_launchd and plist_changed

        snapshot = self.releases / previous
        require_detached_snapshot(snapshot)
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
        if not sop["matches_pin"] or (previous != target and target in prior_content):
            raise ReleaseError(
                "backup SOP does not consistently identify only the prior release"
            )
        plist = (
            updates[self.plist][0]
            if self.plist in updates
            else PREPARE.trusted_config_bytes(self.plist)
        )
        launcher = updates.get(self.launcher)
        if self.launcher in updates and launcher is None:
            raise ReleaseError("rollback would remove the launcher required by launchd")
        launchd = launchd_details(
            self.plist,
            plist,
            self.launcher,
            launcher_raw=launcher[0] if launcher else None,
            launcher_mode=launcher[1] if launcher else None,
        )
        versions = interpreters(
            trusted_bytes(service / "pyproject.toml").decode(),
            launchd["interpreter"],
            sop["trend_python"],
            service / "src",
        )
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
        self.require_settled(pin, extra_pins=(previous, target))
        original, slots, readback = self.transition_state(
            directory,
            transition,
            updates,
            targets,
            installed,
            reload,
            launchd,
            target_launchd,
        )
        if not args.apply:
            return plan
        completed = {
            "applied": (
                slots["applied"]
                if slots["pending"] is not None and slots["applied"] != transition
                else None
            ),
            "pending": None,
        }
        return self.install_release(
            plan,
            updates,
            original,
            directory,
            completed,
            replaced=target,
            schedule=launchd if reload and readback is None else None,
            loaded_schedules=(target_launchd, launchd),
            allow_unloaded=True,
            readback=readback,
            starting_slots=slots,
            pending_transition=transition,
        )

    def manual_ledger(self):
        directory = self.data / "manual-paper"
        database = directory / "trades.sqlite3"
        if exists(directory):
            list_directory(directory)
            if directory.lstat().st_mode & 0o077:
                raise ReleaseError(f"{directory} is not private")
            if exists(database):
                return database
        attestations = self.state / "manual-display"
        if exists(directory / ".initialized") or any(
            path.match("latest-*.json") for path in list_directory(attestations)
        ):
            raise ReleaseError(
                f"{database} is missing after initialization or display attestation"
            )
        return None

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

        daily_commits, daily_reports = set(), set()
        state_entries = list_directory(self.state)
        for day in self.report_days(state_entries):
            for suffix in STATE_REFERENCES:
                path = self.state / f"{day}.{suffix}"
                if exists(path):
                    try:
                        state = read_json(path)
                        records = [state]
                        if suffix == "paper-handoff-sends.json":
                            records.extend(
                                value
                                for value in state.values()
                                if isinstance(value, dict)
                            )
                        if any(
                            record[field] != day
                            for record in records
                            for field in REPORT_DAY_FIELDS
                            if field in record
                        ):
                            raise ReleaseError(
                                f"receipt day does not match filename day {day}"
                            )
                        scan_references(state, daily_commits, daily_reports, day)
                        if (
                            suffix in ("upload.json", "legacy-upload.json")
                            and state.get("uploaded") is True
                            and not valid_sha(state.get("release"))
                            and not valid_revision(state.get("revision"))
                        ):
                            raise ReleaseError(
                                "terminal upload has no release SHA or revision"
                            )
                    except (OSError, ValueError, TypeError) as e:
                        raise ReleaseError(f"{path}: {e}") from e
        protect(
            daily_commits | self.resolve_report_commits(daily_reports),
            "daily_state_reference",
        )

        for path, schemas, reason in (
            (
                self.paper_database,
                PAPER_SCHEMAS,
                "paper_and_kelly_opening_reference",
            ),
            (
                self.manual_ledger(),
                (MANUAL_SCHEMA,),
                "manual_paper_reference",
            ),
        ):
            if path is None or not exists(path):
                continue
            commits, reports = sqlite_references(path, schemas)
            protect(commits | self.resolve_report_commits(reports), reason)
        return protected

    def resolve_report_commits(self, reports):
        return {
            verified_edition(self.evidence / day, day, revision)["source"]["commit"]
            for day, revision in sorted(reports)
        }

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
        eligible = [row["sha"] for row in rows if row["eligible_for_prune"]]
        return {
            "dry_run": True,
            "keep": args.keep,
            "snapshots": rows,
            "eligible_shas": eligible,
            "suggested_commands": [
                shlex.join(
                    [
                        "git",
                        "-C",
                        str(self.repo),
                        "worktree",
                        "remove",
                        str(self.releases / sha),
                    ]
                )
                for sha in eligible
            ],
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
    args = parser.parse_args(argv)
    args.home = getattr(args, "home", None) or Path.home()
    args.repo = getattr(args, "repo", Path("/Users/ray/projects/open_trader"))
    args.now = getattr(args, "now", None)
    args.now_explicit = args.now is not None
    return args


def main(argv=None, *, ci_verifier=None, now=None):
    try:
        args = options(argv)
        apply = getattr(args, "apply", False)
        if apply and args.now_explicit:
            raise ReleaseError("--now cannot be used with --apply")
        if args.now_explicit:
            now = datetime.fromisoformat(args.now)
        elif now is None:
            now = datetime.now(TAIPEI)
        if now.tzinfo is None:
            now = now.replace(tzinfo=TAIPEI)
        args.now = now.astimezone(TAIPEI)
        release = Release(args, ci_verifier=ci_verifier)
        command = "verify_command" if args.command == "verify" else args.command
        action = getattr(release, command)
        if apply:
            with release.mutation_lock():
                result = action()
        else:
            result = action()
    except RELEASE_ERRORS as e:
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
