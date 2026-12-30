#!/usr/bin/env python3
"""Operate a Trend V3 Mini release during an idle window."""

import argparse
import ast
import fcntl
import hashlib
import json
import os
import plistlib
import re
import secrets
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import tomllib
from collections import Counter, defaultdict
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")
SHA = r"[0-9a-f]{40}"
SHA_WORD = rf"\b{SHA}\b"
RELEASE_REF = rf"skill-releases/({SHA})\b"
CONFIG = Path(".config/trend-animals")
SERVICE = Path("services/trend_v3")
SKILLS = Path(".agents/skills")
SKILL_ROOTS = {"codex": Path(".codex/skills"), "agy": Path(".gemini/config/skills")}
SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
AGENTS = Path("Library/LaunchAgents")
DAILY = "com.ray.trend507-daily"
INTERACTIVE = "com.ray.trend-v3-interactive"
SYNC = "com.ray.trend507-sync"
DAILY_PLIST = f"{DAILY}.plist"
COMPETING_TRIGGERS = (
    "RunAtLoad", "KeepAlive", "WatchPaths", "QueueDirectories", "StartOnMount",
    "Sockets", "MachServices", "LaunchEvents",
)
SOP = "daily-report-sop.md"
PIN_FILE = "daily_release.py"
PUBLISHER = "daily_publisher.py"
HOST_SOURCES = ("run-daily.py", "daily_sync.py", "daily_host.py", "daily_paper.py",
                "daily_owner.py", "daily_wechat_probe.py", PUBLISHER)
RETIRED_HOST_SOURCES = ("daily_handoff.py",)
HOST_FILES = (
    *HOST_SOURCES, *RETIRED_HOST_SOURCES, "daily_lifecycle.py", "daily_support.py",
    PIN_FILE, SOP,
)


class ReleaseError(ValueError):
    """The selected action cannot be verified or completed."""


def command(*argv, check=True, **kwargs):
    result = subprocess.run(argv, capture_output=True, text=True, **kwargs)
    if check and result.returncode:
        raise ReleaseError(f"{argv[0]} {argv[1]}: {result.stderr.strip()}")
    return result


def git(path, *argv):
    return command(
        "git", "-C", path, *argv, env=os.environ | {"GIT_OPTIONAL_LOCKS": "0"},
    ).stdout.strip()


def require_sha(sha):
    if not isinstance(sha, str) or not re.fullmatch(SHA, sha):
        raise ReleaseError("expected a 40-character lowercase release SHA")
    return sha


def installed_pin(config):
    values = {}
    wanted = {"PIN", "SERVICE_ROOT", "SPACE_ID"}
    for node in ast.parse((config / PIN_FILE).read_text()).body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name) or target.id not in wanted:
                continue
            name, value = target.id, node.value
            if name in values:
                raise ReleaseError(f"duplicate {name} in {PIN_FILE}")
            if (name == "SERVICE_ROOT" and isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Name) and value.func.id == "Path"
                    and len(value.args) == 1 and not value.keywords):
                value = value.args[0]
            values[name] = ast.literal_eval(value)
    pin, root, space = (values[key] for key in ("PIN", "SERVICE_ROOT", "SPACE_ID"))
    if not re.fullmatch(r"sp[0-9a-f]+", space):
        raise ReleaseError("invalid SPACE_ID")
    return require_sha(pin), Path(root), space


def inspect_snapshot(path):
    if not path.is_dir() or Path(git(path, "rev-parse", "--show-toplevel")) != path:
        return {"head": None, "clean": False, "detached": False}
    return {"head": git(path, "rev-parse", "HEAD"),
            "clean": not git(path, "status", "--porcelain"),
            "detached": git(path, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"}


def normalize_sop_newlines(text):
    """Match the universal newlines used to read the installed SOP."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def verify_sop(text, sha, prior=None):
    if "private-entry-releases" in text:
        raise ReleaseError("SOP contains a private-entry-releases reference")
    if set(re.findall(RELEASE_REF, text)) != {sha}:
        raise ReleaseError("SOP skill-releases bindings do not match the release")

    shell = re.sub(r"\\\n", " ", text)
    for kind, pattern in (
        ("open_trader@", rf"open_trader@({SHA})\b"),
        ("specified commit", rf"指定的完整提交为\s*`?({SHA})\b"),
        ("git -C", r"\bgit\s+-C\b[^\n;]+"),
    ):
        if any(ref != sha for match in re.findall(pattern, shell)
               for ref in re.findall(SHA_WORD, match)):
            raise ReleaseError(f"SOP {kind} binding does not match the release")

    value = r"""(?:"([^"\n]*)"|'([^'\n]*)'|([^\s"'`;]*))"""
    assignments = re.findall(r"\breport_sha\s*=[^\S\n]*" + value, shell)
    if any((double or single or bare) != sha for double, single, bare in assignments):
        raise ReleaseError("SOP report_sha does not match the release")
    allowed = {sha, "$report_sha", "${report_sha}"} if assignments else {sha}
    for line in re.findall(r"\bpublish-report\b[^\n`;]*", shell):
        option = r"\s--release(?=\s|=|$)"
        args = re.findall(option + r"(?:\s+|=)" + value, line)
        if len(args) != len(re.findall(option, line)) or any(
            single != sha if single else (double or bare) not in allowed
            for double, single, bare in args
        ):
            raise ReleaseError("SOP publish-report --release mismatch")
    if prior and prior != sha and prior in text:
        raise ReleaseError("SOP still contains the prior SHA")
    if set(re.findall(SHA_WORD, text)) != {sha}:
        raise ReleaseError("SOP contains an unexpected SHA")

def sha256(data):
    return hashlib.sha256(data).hexdigest()


def file_info(path):
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return {"present": False}
    data = path.read_bytes()
    return {"present": True, "mode": f"{stat.S_IMODE(mode):04o}",
            "size": len(data), "sha256": sha256(data)}


def read_object(path):
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ReleaseError(f"{path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise ReleaseError(f"{path.name} must contain a JSON object")
    return value


def active_report_day(at):
    return at.date() + timedelta(days=int(at.hour >= 16))


def report_cutoff_day():
    return (active_report_day(datetime.now(TAIPEI)) - timedelta(days=1)).isoformat()


def within_report_window(name, cutoff):
    prefix = re.match(r"(\d{4}-\d{2}-\d{2})\.", name)
    return prefix is None or prefix[1] >= cutoff


def delivery_revision(entry):
    revision = entry.get("revision")
    if isinstance(revision, str) and re.fullmatch(r"v[0-9]{2,}", revision):
        number = int(revision[1:])
        if number >= 1:
            return number
    return None


def deliveries_pending(value):
    entries = value["entries"]
    if not isinstance(entries, list):
        raise ReleaseError("delivery entries must be a list")
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("status") not in (
            "reserved", "pending", "uploaded",
        ):
            raise ReleaseError("delivery status is unknown")

    if value.get("staging") is not None:
        return True

    pending = []
    uploaded = []
    for entry in entries:
        if entry["status"] == "reserved":
            return True
        if entry["status"] == "pending":
            pending.append(entry)
        else:
            uploaded.append(entry)
    if not pending:
        return False

    pending_revisions = [delivery_revision(entry) for entry in pending]
    uploaded_revisions = [delivery_revision(entry) for entry in uploaded]
    if None in pending_revisions or None in uploaded_revisions:
        return True
    return not uploaded_revisions or max(pending_revisions) >= max(uploaded_revisions)


def host_lock_blocker(path):
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path, flags), "rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(lock, fcntl.LOCK_UN)
    except FileNotFoundError:
        return None
    except BlockingIOError:
        return "lock"
    except OSError:
        return "unknown"
    return None


def read_blocker_bytes(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as source:
        if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
            raise ReleaseError(f"blocker is not a regular file: {path.name}")
        return source.read()


def handoff_pending(entry):
    status = entry["status"]
    if not isinstance(status, str):
        raise ReleaseError("handoff status must be a string")
    request = entry.get("request_outcome")
    return (
        status == "pending"
        or (status == "requested" and request in (None, "pending", "unknown"))
        or request == "unknown"
        or entry.get("alert_outcome") in ("pending", "unknown")
    )


def inflight(config, *, captured_files=None, strict_files=False):
    specs = {
        "deliveries": deliveries_pending,
        "host-status": lambda entry: entry["status"] == "pending",
        "upload": lambda entry: entry.get("manual_delivery") == "pending",
        "paper-handoff": handoff_pending,
        "paper-handoff-sends": lambda journal: any(
            handoff_pending(entry) for entry in journal.values()
        ),
        "companion": lambda entry: entry["status"] != "stopped",
        "replace-intent": lambda entry: True,
    }
    state = config / "daily-state"
    if not state.exists():
        return []
    blockers = []
    cutoff = report_cutoff_day()
    for path in sorted(state.iterdir()):
        if path.name == "hourly.lock" or (
            path.name.endswith((".sync.lock", ".host.lock"))
            and within_report_window(path.name, cutoff)
        ):
            blocker = host_lock_blocker(path)
            if blocker:
                blockers.append({"file": path.name, "kind": blocker})
            continue
        kind = next((name for name in specs if path.name.endswith(f".{name}.json")),
                    None)
        if not kind:
            continue
        if kind not in {"companion", "replace-intent"} and not within_report_window(
            path.name, cutoff
        ):
            continue
        try:
            data = read_blocker_bytes(path)
        except FileNotFoundError:
            continue
        except (OSError, ReleaseError) as exc:
            if strict_files or captured_files is not None:
                raise ReleaseError(f"{path.name}: blocker file is unverified") from exc
            blockers.append({"file": path.name, "kind": "unknown"})
            continue
        try:
            value = json.loads(data.decode())
            if not isinstance(value, dict):
                raise ReleaseError("blocker must contain a JSON object")
            if kind in {"host-status", "paper-handoff", "companion"} and not isinstance(
                value.get("status"), str
            ):
                raise ReleaseError(f"{kind} status must be a string")
            if not specs[kind](value):
                continue
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            kind = "unknown"
        blockers.append({"file": path.name, "kind": kind})
        if captured_files is not None:
            captured_files[path.name] = data
    return blockers


def job_target(label=DAILY):
    return f"gui/{os.getuid()}/{label}"


def host_paths(home):
    config = home / CONFIG
    paths = {name: config / name for name in HOST_FILES}
    for label in (DAILY, SYNC):
        name = f"{label}.plist"
        paths[name] = home / AGENTS / name
    return paths


def path_stat(path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def snapshot_skills(service):
    if service.is_symlink() or service.parent.is_symlink() or not service.is_dir():
        raise ReleaseError(f"missing or unsafe snapshot service directory: {service}")
    directory = service / SKILLS
    if directory.parent.is_symlink():
        raise ReleaseError(f"invalid snapshot skills parent: {directory.parent}")
    info = path_stat(directory)
    if info is None:
        return {}
    if not stat.S_ISDIR(info.st_mode):
        raise ReleaseError(f"invalid snapshot skills directory: {directory}")
    result = {}
    for entry in sorted(directory.iterdir()):
        if not SKILL_NAME.fullmatch(entry.name) or not stat.S_ISDIR(
            entry.lstat().st_mode
        ):
            raise ReleaseError(f"invalid snapshot skill: {entry}")
        document = path_stat(entry / "SKILL.md")
        if document is None or not stat.S_ISREG(document.st_mode):
            raise ReleaseError(f"expected a regular SKILL.md in {entry}")
        result[entry.name] = entry
    return result


def git_tree_entries(repo, tree, *pathspec):
    entries = {}
    for entry in git(repo, "ls-tree", "-z", tree, "--", *pathspec).split("\0"):
        if entry:
            metadata, name = entry.split("\t", 1)
            mode, kind, _ = metadata.split()
            entries[name] = (mode, kind)
    return entries


def repo_skills(repo, sha, service):
    skills_path = SERVICE / SKILLS
    for parent in reversed(skills_path.parents):
        if parent == Path("."):
            continue
        prefix = str(parent)
        entry = git_tree_entries(repo, sha, prefix).get(prefix)
        if entry is None:
            return {}
        if entry != ("040000", "tree"):
            raise ReleaseError(f"invalid snapshot skills parent: {prefix}")
    directory = str(skills_path)
    entry = git_tree_entries(repo, sha, directory).get(directory)
    if entry is None:
        return {}
    if entry != ("040000", "tree"):
        raise ReleaseError(f"invalid snapshot skills directory: {directory}")
    result = {}
    tree = f"{sha}:{directory}"
    for name, entry in sorted(git_tree_entries(repo, tree).items()):
        if entry != ("040000", "tree") or not SKILL_NAME.fullmatch(name):
            raise ReleaseError(f"invalid snapshot skill: {name}")
        document = git_tree_entries(repo, f"{tree}/{name}", "SKILL.md").get(
            "SKILL.md"
        )
        if document not in {("100644", "blob"), ("100755", "blob")}:
            raise ReleaseError(f"expected a regular SKILL.md in {name}")
        result[name] = service / SKILLS / name
    return result


def validate_skill_root(root, home):
    parent = home
    for name in root.relative_to(home).parts:
        parent /= name
        info = path_stat(parent)
        if info is None:
            return
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) & 0o022):
            raise ReleaseError(f"unsafe interactive skill root component: {parent}")


def check_exact_skill_entry(root, name):
    if path_stat(root / name) is not None and not any(
        entry.name == name for entry in root.iterdir()
    ):
        raise ReleaseError(f"case-only skill name collision in {root} for {name}")


def release_skill_target(raw, releases_dir):
    target = Path(raw)
    if not target.is_absolute() or str(target) != raw:
        return None
    if not target.is_relative_to(releases_dir):
        return None
    parts = target.relative_to(releases_dir).parts
    if (len(parts) == 6 and re.fullmatch(SHA, parts[0])
            and parts[1:-1] == (*SERVICE.parts, *SKILLS.parts)
            and SKILL_NAME.fullmatch(parts[-1])):
        return parts[0], parts[-1]
    return None


def release_skill_ref(link_path, releases_dir):
    if link_path.is_symlink():
        return release_skill_target(os.readlink(link_path), releases_dir)
    return None


def verify_skills(home, sha):
    releases = home / CONFIG / "skill-releases"
    snapshot = releases / sha
    if snapshot.is_symlink() or not snapshot.is_dir():
        raise ReleaseError(f"missing or unsafe skill snapshot: {snapshot}")
    skills = snapshot_skills(snapshot / SERVICE)
    roots = {key: home / root for key, root in SKILL_ROOTS.items()}
    for root in roots.values():
        validate_skill_root(root, home)
        for name, expected in skills.items():
            check_exact_skill_entry(root, name)
            link = root / name
            if (not link.is_symlink() or os.readlink(link) != str(expected)
                    or not (link / "SKILL.md").is_file()):
                raise ReleaseError(f"interactive skill link does not match: {link}")
        if root.exists():
            for entry in root.iterdir():
                ref = release_skill_ref(entry, releases)
                if ref is not None and (ref != (sha, entry.name)
                                        or entry.name not in skills):
                    raise ReleaseError(f"stale interactive skill link: {entry}")
    return {"skills_ok": True, "managed_skills": sorted(skills),
            "skill_roots": {key: str(root) for key, root in roots.items()}}


def status(home):
    config = home / CONFIG
    pin, root, space = installed_pin(config)
    try:
        verify_sop((config / SOP).read_text(), pin)
        sop = {"sop_ok": True}
    except (OSError, ValueError) as exc:
        sop = {"sop_ok": False, "sop_error": str(exc)}
    try:
        skills = verify_skills(home, pin)
    except (OSError, ValueError) as exc:
        skills = {"skills_ok": False, "skills_error": str(exc)}
    paths = host_paths(home)
    launchd = {"available": bool(shutil.which("launchctl"))}
    if launchd["available"]:
        result = command("launchctl", "print", job_target(), check=False)
        launchd.update(loaded=result.returncode == 0)
    return {"pin": pin, "service_root": str(root), "space_id": space, **sop, **skills,
            "snapshot": inspect_snapshot(config / "skill-releases" / pin),
            "host_files": {name: file_info(path) for name, path in paths.items()},
            "launchd": launchd, "blockers": inflight(config)}



def require_snapshot(path, sha):
    info = inspect_snapshot(path)
    if info != {"head": sha, "clean": True, "detached": True}:
        raise ReleaseError(f"expected a clean detached snapshot for {sha}: {info}")
    return info


def daily_plist(home):
    return home / AGENTS / DAILY_PLIST


def scheduled_python(config, plist, launcher_bytes=None):
    argv = plist.get("ProgramArguments", [])
    if not isinstance(argv, list) or any(not isinstance(v, str) for v in argv):
        raise ReleaseError("invalid daily job ProgramArguments")
    if len(argv) >= 2:
        return (argv[0],)
    if not argv or Path(argv[0]) != config / "run-daily.py":
        raise ReleaseError("scheduled launcher is unavailable")
    data = Path(argv[0]).read_bytes() if launcher_bytes is None else launcher_bytes
    first = data.split(b"\n", 1)[0].decode()
    if not first.startswith("#!"):
        raise ReleaseError("scheduled launcher has no interpreter shebang")
    interpreter = tuple(shlex.split(first[2:]))
    if not interpreter:
        raise ReleaseError("scheduled launcher has an empty interpreter shebang")
    return interpreter


def minimum_runtime(metadata):
    project = tomllib.loads(metadata)["project"]
    requirement = project["requires-python"]
    minimum = re.fullmatch(r">=\s*(\d+)\.(\d+)(?:\.(\d+))?", requirement)
    if not minimum or project.get("dependencies"):
        raise ReleaseError("unsupported Python requirement or runtime dependencies")
    return tuple(int(part or 0) for part in minimum.groups())


def check_runtime(service, metadata, interpreters):
    minimum = minimum_runtime(metadata)
    source = service / "src" if service else None
    script = "import json, sys; print(json.dumps(list(sys.version_info[:3])))"
    if source:
        script += (
            "; import trend_v3; from pathlib import Path; "
            "print(Path(trend_v3.__file__).resolve())"
        )
    env = os.environ | {
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": str(source) if source else "",
    }
    reports = []
    for interpreter in dict.fromkeys(interpreters):
        version, _, module = command(
            *interpreter, "-B", "-c", script, env=env, cwd=service,
        ).stdout.strip().partition("\n")
        version = json.loads(version)
        wrong_source = source and not Path(module).is_relative_to(source)
        if tuple(version) < minimum or wrong_source:
            raise ReleaseError(f"runtime mismatch for {shlex.join(interpreter)}")
        reports.append({"interpreter": list(interpreter), "version": version,
                        "module": module or None})
    if not reports:
        raise ReleaseError("no scheduled or SOP Python interpreter was found")
    return reports


def runtime_inputs(home, sop, files=None):
    interpreters = []
    plist = daily_plist(home)
    files = files or {}
    plist_data = files.get(plist.name)
    if plist_data is None and plist.exists():
        plist_data = plist.read_bytes()
    if plist_data is not None:
        interpreters.append(scheduled_python(
            home / CONFIG, plistlib.loads(plist_data), files.get("run-daily.py"),
        ))
    pattern = r'''(?m)^\s*trend_python\s*=\s*("[^"\n]+"|'[^'\n]+'|[^\s;]+)'''
    for value in re.findall(pattern, sop):
        interpreters.append(tuple(shlex.split(value)))
    return interpreters


def verify(home, sha=None, prior=None, check_launchd=False, check_skills=True):
    config = home / CONFIG
    pin, root, space = installed_pin(config)
    sha = pin if sha is None else require_sha(sha)
    if prior is not None:
        require_sha(prior)
    snapshot = config / "skill-releases" / sha
    service = snapshot / SERVICE
    info = require_snapshot(snapshot, sha)
    if pin != sha or root != service:
        raise ReleaseError("installed PIN or SERVICE_ROOT does not match the release")
    sop = (config / SOP).read_text()
    verify_sop(sop, sha, prior)
    report = {"pin": pin, "service_root": str(root), "space_id": space,
              "snapshot": info, "sop_ok": True, "interpreters": check_runtime(
                service, (service / "pyproject.toml").read_text(),
                runtime_inputs(home, sop),
            )}
    if (service / "host" / PUBLISHER).is_file():
        from prepare import require_report_entry

        require_report_entry(service)
        for name in HOST_SOURCES:
            if (config / name).read_bytes() != (service / "host" / name).read_bytes():
                raise ReleaseError(f"installed {name} differs from the release")
    if check_launchd:
        report["launchd"] = verify_launchd(home, strict=True)
    if check_skills:
        report.update(verify_skills(home, sha))
    else:
        report.update(skills_ok=None, skills_checked=False)
    return report




def atomic_write(path, data, mode=0o600):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        pending = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)


def new_directory(parent, name):
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    number = 0
    while True:
        path = parent / (f"{name}-{number}" if number else name)
        try:
            path.mkdir(mode=0o700)
            return path
        except FileExistsError:
            number += 1


def skill_kind(path):
    info = path_stat(path)
    if info is None:
        return "absent"
    if stat.S_ISLNK(info.st_mode):
        return "symlink"
    if stat.S_ISDIR(info.st_mode):
        return "directory"
    raise ReleaseError(f"unsafe interactive skill entry: {path}")


def read_skill_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        mode = os.fstat(stream.fileno()).st_mode
        if not stat.S_ISREG(mode):
            raise ReleaseError(f"unsafe static skill file: {path}")
        return stream.read(), f"{stat.S_IMODE(mode):04o}"


def inspect_skill_directory(directory):
    mode = directory.lstat().st_mode
    if not stat.S_ISDIR(mode):
        raise ReleaseError(f"expected a real skill directory: {directory}")
    dirs, files = {}, {}

    def inspect(parent):
        for path in sorted(parent.iterdir()):
            name = str(path.relative_to(directory))
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                dirs[name] = f"{stat.S_IMODE(mode):04o}"
                inspect(path)
            elif stat.S_ISREG(mode):
                data, permissions = read_skill_file(path)
                files[name] = {
                    "mode": permissions, "size": len(data), "sha256": sha256(data),
                }
            else:
                raise ReleaseError(f"unsafe static skill entry: {path}")

    inspect(directory)
    return {"mode": f"{stat.S_IMODE(mode):04o}", "dirs": dirs, "files": files}


def plan_skill_links(home, skills, releases):
    plan = {}
    for key, relative in SKILL_ROOTS.items():
        root = home / relative
        validate_skill_root(root, home)
        entries = plan[key] = {}
        for name, expected in skills.items():
            check_exact_skill_entry(root, name)
            dst = root / name
            kind = skill_kind(dst)
            if kind == "directory":
                inspect_skill_directory(dst)
            action = {
                "absent": "create", "symlink": "update",
                "directory": "replace_directory",
            }[kind]
            if kind == "symlink" and os.readlink(dst) == str(expected):
                action = "unchanged"
            entries[name] = {"action": action, "target": str(expected)}
        if root.exists():
            for entry in sorted(root.iterdir()):
                ref = release_skill_ref(entry, releases)
                if entry.name not in skills and ref is not None:
                    if ref[1] != entry.name:
                        raise ReleaseError(f"invalid release skill link name: {entry}")
                    entries[entry.name] = {"action": "remove"}
    return plan


def verify_skill_directory(directory, spec, *, check_modes):
    actual = inspect_skill_directory(directory)
    if actual["dirs"].keys() != spec["dirs"].keys():
        raise ReleaseError(f"skill directory layout mismatch: {directory}")
    if actual["files"].keys() != spec["files"].keys():
        raise ReleaseError(f"skill directory file list mismatch: {directory}")
    for name, info in actual["files"].items():
        expected = spec["files"][name]
        if any(info[key] != expected[key] for key in ("sha256", "size")):
            raise ReleaseError(
                f"skill file SHA-256 or size mismatch: {directory / name}"
            )
    if check_modes and any(actual[key] != spec[key] for key in actual):
        raise ReleaseError(f"skill directory modes do not match: {directory}")


def copy_skill_directory(source, dst, spec, *, restore_modes=False):
    dst.mkdir(parents=True, mode=0o700)
    for name in sorted(spec["dirs"]):
        (dst / name).mkdir(mode=0o700)
    for name, info in spec["files"].items():
        data, _ = read_skill_file(source / name)
        path = dst / name
        atomic_write(path, data)
        if restore_modes:
            path.chmod(int(info["mode"], 8))
    if restore_modes:
        for name, mode in sorted(spec["dirs"].items(), reverse=True):
            (dst / name).chmod(int(mode, 8))
        dst.chmod(int(spec["mode"], 8))
    verify_skill_directory(dst, spec, check_modes=restore_modes)


def backup_skills(home, backup, skill_plan):
    saved = {}
    releases = home / CONFIG / "skill-releases"
    for key, entries in skill_plan.items():
        root = home / SKILL_ROOTS[key]
        validate_skill_root(root, home)
        saved[key] = {}
        for name, entry in entries.items():
            check_exact_skill_entry(root, name)
            dst = root / name
            kind = skill_kind(dst)
            spec = {"kind": kind}
            if kind == "symlink":
                spec["target"] = os.readlink(dst)
            elif kind == "directory":
                if entry["action"] != "replace_directory":
                    raise ReleaseError(f"skill changed during planning: {dst}")
                relative = f"managed-skills/{key}/{name}"
                spec.update(backup=relative, **inspect_skill_directory(dst))
                copy_skill_directory(dst, backup / relative, spec)
            if entry["action"] == "remove":
                ref = (release_skill_target(spec["target"], releases)
                       if kind == "symlink" else None)
                if ref is None or ref[1] != name:
                    raise ReleaseError(f"stale skill link changed before backup: {dst}")
            saved[key][name] = spec
    return saved


def backup_release(
    home, files, prior, sha, skill_plan, *, retired=(), recovery=False,
    prior_sync_loaded=None,
):
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    directory = home / CONFIG / "release-backups"
    if recovery:
        directory /= "rollback-recovery"
    backup = new_directory(directory, f"pre-{sha[:12]}-{stamp}")
    changed, unchanged = {}, {}
    for name, path in host_paths(home).items():
        info = file_info(path)
        if name not in files and name not in retired:
            unchanged[name] = info
            continue
        changed[name] = info
        if info["present"]:
            permissions = int(info["mode"], 8) if name in retired else (
                0o700 if name == "run-daily.py" else 0o600
            )
            atomic_write(backup / name, path.read_bytes(), permissions)
            if file_info(backup / name)["sha256"] != info["sha256"]:
                raise ReleaseError(f"backup SHA-256 mismatch for {name}")
    prior_skills_synced = False
    if (home / CONFIG / "skill-releases" / prior).is_dir():
        try:
            verify_skills(home, prior)
        except (OSError, ValueError):
            pass
        else:
            prior_skills_synced = True
    manifest = {"prior_pin": prior, "target_pin": sha, "prior_changed_files": changed,
                "unchanged_baseline": unchanged, "launchd_reloaded": False,
                "prior_skills_synced": prior_skills_synced,
                "prior_managed_skills": backup_skills(home, backup, skill_plan)}
    if prior_sync_loaded is not None:
        manifest["prior_sync_loaded"] = prior_sync_loaded
    atomic_write(backup / "backup-manifest.json", json.dumps(manifest).encode())
    return backup, manifest


def replace_skill_link(dst, target, *, directory_spec=None):
    suffix = f"{dst.name}-{os.getpid()}-{secrets.token_hex(4)}"
    replaced = dst.with_name(f".release-replaced-{suffix}")
    moved = False
    with tempfile.TemporaryDirectory(prefix=".release-stage-", dir=dst.parent) as stage:
        pending = Path(stage) / "link"
        pending.symlink_to(target)
        try:
            if directory_spec is not None:
                os.rename(dst, replaced)
                moved = True
            os.replace(pending, dst)
            if os.readlink(dst) != target:
                raise ReleaseError(f"skill link readback mismatch: {dst}")
        except (OSError, ValueError):
            if moved:
                if dst.is_symlink():
                    dst.unlink()
                os.rename(replaced, dst)
            raise
    if moved:
        try:
            verify_skill_directory(replaced, directory_spec, check_modes=True)
        except (OSError, ValueError) as exc:
            raise ReleaseError(
                f"displaced static skill changed after backup; preserved at {replaced}"
            ) from exc
        directory_modes = {"": directory_spec["mode"], **directory_spec["dirs"]}
        for name, mode in sorted(directory_modes.items()):
            path = replaced / name
            if not os.access(path, os.W_OK | os.X_OK):
                path.chmod(int(mode, 8) | 0o700)
        shutil.rmtree(replaced)


def apply_skill_links(home, plan, saved, releases):
    for key, entries in plan.items():
        root = home / SKILL_ROOTS[key]
        validate_skill_root(root, home)
        if any("target" in entry for entry in entries.values()):
            root.mkdir(mode=0o755, parents=True, exist_ok=True)
            validate_skill_root(root, home)
        for name, entry in entries.items():
            check_exact_skill_entry(root, name)
            dst = root / name
            spec = saved[key][name]
            kind = skill_kind(dst)
            if kind != spec["kind"] or (
                kind == "symlink" and os.readlink(dst) != spec["target"]
            ):
                raise ReleaseError(f"skill changed after backup: {dst}")
            if entry["action"] == "remove":
                if release_skill_ref(dst, releases) is None:
                    raise ReleaseError(f"expected a stale release link at {dst}")
                dst.unlink()
            elif entry["action"] != "unchanged":
                directory_spec = spec if kind == "directory" else None
                if directory_spec is not None:
                    verify_skill_directory(dst, spec, check_modes=True)
                replace_skill_link(dst, entry["target"], directory_spec=directory_spec)


def skill_restore_kind(dst, spec):
    check_exact_skill_entry(dst.parent, dst.name)
    kind = skill_kind(dst)
    if kind == "directory" and spec["kind"] == "directory":
        verify_skill_directory(dst, spec, check_modes=True)
    elif kind not in {"absent", "symlink"}:
        raise ReleaseError(f"unsafe skill rollback destination: {dst}")
    return kind


def skill_restore_plan(
    home, backup, saved, target_skills, prior_skills, prior_skills_synced,
):
    restore, remove = {}, {}
    if not isinstance(saved, dict) or saved.keys() != SKILL_ROOTS.keys():
        raise ReleaseError("prior_managed_skills must cover both skill roots")
    releases = home / CONFIG / "skill-releases"
    required = target_skills.keys() | prior_skills.keys()
    for key, entries in saved.items():
        if not isinstance(entries, dict):
            raise ReleaseError(f"invalid backup skill root: {key}")
        if missing := required - entries.keys():
            raise ReleaseError(f"backup skill root {key} is missing {sorted(missing)}")
        root = home / SKILL_ROOTS[key]
        validate_skill_root(root, home)
        if prior_skills_synced and root.exists():
            for entry in root.iterdir():
                if entry.name not in entries and release_skill_ref(entry, releases):
                    raise ReleaseError(f"unmanaged release skill link: {entry}")
        for name, spec in entries.items():
            if not SKILL_NAME.fullmatch(name):
                raise ReleaseError(f"invalid backup skill name: {name}")
            if not isinstance(spec, dict):
                raise ReleaseError(f"invalid backup entry for skill {key}/{name}")
            dst = root / name
            kind = spec["kind"]
            if name in prior_skills and (
                kind != "symlink" or spec.get("target") != str(prior_skills[name])
            ):
                raise ReleaseError(f"backup skill does not match prior: {key}/{name}")
            source = None
            ref = None
            if kind == "directory":
                relative = Path("managed-skills") / key / name
                source = backup / relative
                if (spec["backup"] != str(relative)
                        or any(skill_kind(path) != "directory" for path in
                               (source.parent.parent, source.parent, source))):
                    raise ReleaseError(f"invalid backup path for skill {key}/{name}")
                verify_skill_directory(source, spec, check_modes=False)
                modes = [spec["mode"], *spec["dirs"].values(),
                         *(info["mode"] for info in spec["files"].values())]
                if any(not re.fullmatch(r"[0-7]{4}", mode) for mode in modes):
                    raise ReleaseError(f"invalid backup mode for skill {key}/{name}")
            elif kind == "symlink":
                raw = spec["target"]
                if not isinstance(raw, str) or not raw or "\0" in raw:
                    raise ReleaseError(f"invalid backup link for skill {key}/{name}")
                os.fsencode(raw)
                ref = release_skill_target(raw, releases)
            elif kind != "absent":
                raise ReleaseError(f"invalid backup entry for skill {key}/{name}")
            if prior_skills_synced:
                if name not in prior_skills and (
                    name not in target_skills or ref is not None
                ):
                    raise ReleaseError(f"unexpected backup skill {key}/{name}")
            elif name not in target_skills and (ref is None or ref[1] != name):
                raise ReleaseError(f"unexpected backup skill {key}/{name}")
            skill_restore_kind(dst, spec)
            if kind == "absent":
                remove[f"{key}/{name}"] = dst
            else:
                restore[f"{key}/{name}"] = (dst, spec, source)
    return restore, remove


def restore_skill_entries(home, restore, remove):
    for dst in remove.values():
        validate_skill_root(dst.parent, home)
        check_exact_skill_entry(dst.parent, dst.name)
        if skill_kind(dst) == "symlink":
            dst.unlink()
        if skill_kind(dst) != "absent":
            raise ReleaseError(f"skill should be absent after rollback: {dst}")
    for dst, spec, source in restore.values():
        validate_skill_root(dst.parent, home)
        dst.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        validate_skill_root(dst.parent, home)
        kind = skill_restore_kind(dst, spec)
        if kind == "directory":
            continue
        if source is None:
            replace_skill_link(dst, spec["target"])
            continue
        with tempfile.TemporaryDirectory(
            prefix=".release-restore-", dir=dst.parent,
        ) as stage:
            candidate = Path(stage) / "skill"
            copy_skill_directory(source, candidate, spec, restore_modes=True)
            target = None
            if kind == "symlink":
                target = os.readlink(dst)
                dst.unlink()
            try:
                os.rename(candidate, dst)
            except OSError:
                if target is not None:
                    replace_skill_link(dst, target)
                raise
        verify_skill_directory(dst, spec, check_modes=True)



def calendar_entries(plist):
    calendar = plist.get("StartCalendarInterval", [])
    return [calendar] if isinstance(calendar, dict) else calendar


def calendar_counts(entries):
    return Counter(tuple(sorted(entry.items())) for entry in entries)


def require_hourly_schedule(plist):
    if any(plist.get(trigger) for trigger in COMPETING_TRIGGERS):
        raise ReleaseError("daily launchd plist has a competing trigger")
    if calendar_entries(plist) != [{"Minute": 0}] or "StartInterval" in plist:
        raise ReleaseError("daily launchd plist must use only the minute-00 calendar")


def verify_launchd(home, *, strict):
    path = daily_plist(home)
    command("plutil", "-lint", path)
    plist = plistlib.loads(path.read_bytes())
    expected_argv = plist.get("ProgramArguments", [])
    launcher = str(home / CONFIG / "run-daily.py")
    expected_calendar = calendar_entries(plist)
    expected_interval = plist.get("StartInterval")
    if (plist.get("Label") != DAILY or not expected_argv
            or expected_argv[-1] != launcher
            or plist.get("EnvironmentVariables", {}).get("TZ") != "Asia/Taipei"):
        raise ReleaseError("daily launchd plist identity, launcher argv or TZ mismatch")
    if strict:
        require_hourly_schedule(plist)

    output = command("launchctl", "print", job_target()).stdout
    if strict:
        properties = re.findall(r"(?m)^\s*properties\s*=\s*(.+)$", output)
        streams = re.findall(r"(?m)^\s*stream\s*=\s*(\S+)\s*$", output)
        competing_property = r"\b(?:keepalive|runatload)\b"
        if (
            any(re.search(competing_property, line, re.I) for line in properties)
            or re.search(r"(?m)^\s*keepalive\s*=\s*1\s*$", output)
            or any(stream != "com.apple.launchd.calendarinterval" for stream in streams)
            or re.search(r"(?m)^\s*(?:sockets|endpoints)\s*=\s*\{", output)
        ):
            raise ReleaseError("loaded daily launchd job has a competing trigger")
    argv = re.search(r"(?m)^\s*arguments = \{\n([^}]+)\}", output)
    env = re.search(r"(?m)^\s*environment = \{\n([^}]+)\}", output)
    calendar = [
        {key: int(value) for key, value in re.findall(r'"(\w+)"\s*=>\s*(\d+)', entry)}
        for entry in re.findall(
            r"stream = com\.apple\.launchd\.calendarinterval\s+"
            r"(?:[^\n]+\n\s*)*?descriptor = \{([^}]+)\}", output,
        )
    ]
    intervals = re.findall(r"(?m)^\s*run interval = (\d+)(?: seconds)?\s*$", output)
    argv_lines = argv[1].strip().splitlines() if argv else []
    loaded_argv = [line.strip() for line in argv_lines]
    tz = env and re.search(r"(?m)^\s*TZ\s*=>\s*Asia/Taipei\s*$", env[1])
    required_intervals = [] if expected_interval is None else [str(expected_interval)]
    if (not output.startswith(f"{job_target()} = {{") or loaded_argv != expected_argv
            or not tz or calendar_counts(calendar) != calendar_counts(expected_calendar)
            or intervals != required_intervals):
        raise ReleaseError("loaded daily launchd job differs from its plist")
    return {"loaded": True, "job": job_target()}


def bootout(label=DAILY):
    target = job_target(label)
    result = command("launchctl", "bootout", target, check=False)
    if result.returncode:
        loaded = command("launchctl", "print", target, check=False)
        if loaded.returncode != 113 and "Could not find service" not in loaded.stderr:
            raise ReleaseError(f"launchctl bootout: {result.stderr.strip()}")


def bootstrap(home):
    command("launchctl", "bootstrap", f"gui/{os.getuid()}", daily_plist(home))


def prepare_files(home, snapshot, stage, args):
    flags = [f"--{name}" for name in ("with-lifecycle", "with-schedule")
             if getattr(args, name.replace("-", "_"))]
    command(
        sys.executable, "-B", snapshot / SERVICE / "host/prepare.py", snapshot, stage,
        *flags, env=os.environ | {"HOME": str(home), "GIT_OPTIONAL_LOCKS": "0"},
    )
    if args.with_schedule:
        command("plutil", "-lint", stage / daily_plist(home).name)
    return {path.name: path.read_bytes() for path in stage.iterdir()}


@contextmanager
def mutation_lock(config):
    path = config / ".release.lock"
    with os.fdopen(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ReleaseError("release mutation lock is held") from exc
        yield


def mutate(home, apply, action, *args, force=False):
    config = home / CONFIG
    blockers = inflight(config, strict_files=force)
    if blockers and not force:
        return {"error": "in-flight work must settle", "blockers": blockers}
    if not apply:
        overrides = {"overridden_blockers": blockers} if force else {}
        return action(home, *args, **overrides)
    with mutation_lock(config):
        blockers = inflight(config, strict_files=force)
        if blockers and not force:
            return {"error": "in-flight work must settle", "blockers": blockers}
        overrides = {"overridden_blockers": blockers} if force else {}
        return action(home, *args, **overrides)


def backup_blockers(backup, files):
    if not files:
        return
    folder = backup / "daily-state"
    folder.mkdir(mode=0o700)
    for name, data in files.items():
        atomic_write(folder / name, data)


def lock_cutover_companions(stack, state, blockers, *, create=True):
    if create:
        state.mkdir(mode=0o700, exist_ok=True)
    elif not state.exists():
        return
    at = datetime.now(TAIPEI)
    days = {at.date().isoformat(), (at.date() + timedelta(days=1)).isoformat()}
    names = [path.name for path in state.iterdir()
             if path.name.endswith((".host.lock", ".companion.json"))]
    names.extend(blocker["file"] for blocker in blockers)
    for name in names:
        if match := re.match(r"(\d{4}-\d{2}-\d{2})\.", name):
            days.add(match[1])
    for day in sorted(days):
        path = state / f"{day}.host.lock"
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        if create:
            flags |= os.O_CREAT
        try:
            fd = os.open(path, flags, 0o600)
        except FileNotFoundError:
            if create:
                raise
            continue
        lock = stack.enter_context(os.fdopen(fd, "rb"))
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ReleaseError(f"companion lock is not a regular file: {path.name}")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # A receipt does not prove that its PID owns the kernel lock.
            raise ReleaseError(
                f"active companion lock prevents force switch: {day}",
            ) from None


def require_no_boot_writer(home, *, other_writers=False):
    from daily_wechat_probe import host_boot_running

    try:
        active = host_boot_running(home, other_writers=other_writers)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ReleaseError("daily host boot writer could not be verified") from None
    if active:
        raise ReleaseError("active daily host boot writer prevents force switch")


def job_loaded(label):
    result = command("launchctl", "print", job_target(label), check=False)
    if result.returncode == 0:
        return True
    if result.returncode == 113 or "Could not find service" in result.stderr:
        return False
    raise ReleaseError(f"launchd job state is unverified: {label}")


def set_sync_job(home, loaded):
    if job_loaded(SYNC) == loaded:
        return
    if loaded:
        command(
            "launchctl", "bootstrap", f"gui/{os.getuid()}",
            home / AGENTS / f"{SYNC}.plist",
        )
    else:
        bootout(SYNC)
    if job_loaded(SYNC) != loaded:
        raise ReleaseError("sync launchd job state did not change")


def require_publisher_idle(home):
    require_no_boot_writer(home, other_writers=True)
    evidence = home / ".local/share/trend-animals/reports/_evidence"
    if evidence.resolve() != evidence:
        raise ReleaseError("publication journal directory is unverified")
    try:
        days = list(evidence.iterdir())
    except FileNotFoundError:
        return
    for day in days:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day.name):
            continue
        if day.is_symlink():
            raise ReleaseError("publication journal directory is unverified")
        try:
            (day / "publication-pending.json").lstat()
        except FileNotFoundError:
            continue
        raise ReleaseError(f"unresolved publication-pending.json for {day.name}")


def restore_cutover(home, backup, manifest):
    paths = host_paths(home)
    changed = manifest["prior_changed_files"]
    for name in sorted(changed, key=lambda name: (name == PIN_FILE, name)):
        info = changed[name]
        if info["present"]:
            atomic_write(
                paths[name], (backup / name).read_bytes(), int(info["mode"], 8),
            )
        else:
            paths[name].unlink(missing_ok=True)
        if file_info(paths[name]) != info:
            raise ReleaseError(f"cutover recovery could not verify {name}")
    restore, remove = {}, {}
    for key, entries in manifest["prior_managed_skills"].items():
        for name, spec in entries.items():
            dst = home / SKILL_ROOTS[key] / name
            if spec["kind"] == "absent":
                remove[f"{key}/{name}"] = dst
            else:
                source = (
                    backup / spec["backup"] if spec["kind"] == "directory" else None
                )
                restore[f"{key}/{name}"] = (dst, spec, source)
    restore_skill_entries(home, restore, remove)


def reopen_tab_plan(config, day, force, interpreter):
    argv = [
        *interpreter, str(config / "run-daily.py"), "--replace-tab", "--result-json",
    ]
    if force:
        argv.append("--force")
    return {"day": day, "force": force, "command": [*argv, "--day", day]}


def switch(home, repo, args, sop=None, *, overridden_blockers=None):
    config = home / CONFIG
    sha = require_sha(args.sha)
    if args.reload_launchd and not args.with_schedule:
        require_hourly_schedule(plistlib.loads(daily_plist(home).read_bytes()))
    releases = config / "skill-releases"
    snapshot = releases / sha
    service = snapshot / SERVICE
    publisher_path = str(SERVICE / "host" / PUBLISHER)
    publisher = ((service / "host" / PUBLISHER).is_file() if snapshot.exists()
                 else publisher_path in git_tree_entries(repo, sha, publisher_path))
    installed_publisher = (config / PUBLISHER).is_file()
    cutover = publisher or installed_publisher
    if publisher and not installed_publisher and args.reopen_tab:
        raise ReleaseError("Publisher cutover requires the idle window before 16:00")
    if overridden_blockers is not None and (not cutover or not args.apply):
        require_no_boot_writer(home)
        with ExitStack() as preview_locks:
            lock_cutover_companions(
                preview_locks, config / "daily-state", overridden_blockers,
                create=False,
            )
    prior, _, space = installed_pin(config)
    if sop is None:
        sop = re.sub(
            SHA_WORD, lambda match: sha if match[0] == prior else match[0],
            (config / SOP).read_text(),
        )
    verify_sop(normalize_sop_newlines(sop), sha, prior)
    files = {
        PIN_FILE: (
            "from pathlib import Path\n"
            f"PIN = {sha!r}\nSERVICE_ROOT = Path({str(service)!r})\n"
            f"SPACE_ID = {space!r}\n"
        ).encode(),
        SOP: sop.encode(),
    }
    checkout = None
    if not snapshot.exists():
        if args.skip_checkout:
            raise ReleaseError("--skip-checkout requires an existing target snapshot")
        if git(repo, "rev-parse", "--verify", f"{sha}^{{commit}}") != sha:
            raise ReleaseError("target SHA does not name a commit")
        checkout = ["git", "-C", str(repo), "worktree", "add", "--detach",
                    str(snapshot), sha]
        skills = repo_skills(repo, sha, service)
    else:
        require_snapshot(snapshot, sha)
        skills = snapshot_skills(service)
    skill_plan = plan_skill_links(home, skills, releases)
    if checkout and args.apply:
        command(*checkout)
        require_snapshot(snapshot, sha)
        if snapshot_skills(service) != skills:
            raise ReleaseError("checked-out skills do not match the release plan")
    prepare = publisher or args.sync_host or args.with_lifecycle or args.with_schedule
    retired = RETIRED_HOST_SOURCES if prepare else ()
    if cutover and not publisher:
        raise ReleaseError("use rollback to restore a release without the Publisher")
    planned_files = set(files)
    if prepare:
        planned_files.update(
            name for name in HOST_SOURCES if name != PUBLISHER or publisher
        )
    if args.with_lifecycle:
        planned_files.add("daily_lifecycle.py")
    if args.with_schedule:
        planned_files.add(daily_plist(home).name)
    if checkout is None or args.apply:
        if prepare and args.apply:
            parent = config / "release-staging"
            parent.mkdir(mode=0o700, exist_ok=True)
            stage = parent / f"{sha}-{datetime.now():%Y%m%d%H%M%S%f}"
            files.update(prepare_files(home, snapshot, stage, args))
        elif prepare:
            with tempfile.TemporaryDirectory(dir="/tmp") as trial:
                stage = Path(trial) / "files"
                files.update(prepare_files(home, snapshot, stage, args))
        runtime = check_runtime(
            service, (service / "pyproject.toml").read_text(),
            runtime_inputs(home, sop, files),
        )
    else:
        metadata = git(repo, "show", f"{sha}:{SERVICE}/pyproject.toml")
        runtime = {"import_probe": "checkout pending", "interpreters": check_runtime(
            None, metadata, runtime_inputs(home, sop),
        )}
    plan = {"dry_run": not args.apply, "target_pin": sha, "prior_pin": prior,
            "checkout": checkout, "runtime": runtime, "files": sorted(planned_files),
            "retired_files": list(retired),
            "reload_launchd": args.reload_launchd, "skills": skill_plan}
    if overridden_blockers is not None:
        plan["overridden_blockers"] = overridden_blockers
    if args.reopen_tab:
        day = active_report_day(datetime.now(TAIPEI)).isoformat()
        interpreters = runtime if isinstance(runtime, list) else runtime["interpreters"]
        plan["reopen_tab"] = reopen_tab_plan(
            config, day, args.force, interpreters[0]["interpreter"],
        )
    if not args.apply:
        return plan
    paths = host_paths(home)
    companion_locks = ExitStack()
    backup = None
    sync_loaded = daily_loaded = None
    try:
        if cutover:
            sync_loaded = job_loaded(SYNC)
            set_sync_job(home, False)
            require_publisher_idle(home)
        if overridden_blockers is not None:
            captured_files = {}
            plan["overridden_blockers"] = inflight(
                config, captured_files=captured_files,
            )
            lock_cutover_companions(
                companion_locks, config / "daily-state", plan["overridden_blockers"],
            )
            if not cutover:
                require_no_boot_writer(home)
        backup, manifest = backup_release(
            home, files, prior, sha, skill_plan, retired=retired,
            prior_sync_loaded=sync_loaded,
        )
        if overridden_blockers is not None:
            backup_blockers(backup, captured_files)
        if args.reload_launchd:
            # Rollback must reload even if this switch stops during launchd work.
            manifest["launchd_reloaded"] = True
            atomic_write(backup / "backup-manifest.json", json.dumps(manifest).encode())
            if cutover:
                daily_loaded = job_loaded(DAILY)
            bootout()
        for name in sorted(files.keys() - {PIN_FILE}):
            mode = 0o700 if name == "run-daily.py" else 0o600
            atomic_write(paths[name], files[name], mode)
        for name in retired:
            paths[name].unlink(missing_ok=True)
        apply_skill_links(home, skill_plan, manifest["prior_managed_skills"], releases)
        atomic_write(paths[PIN_FILE], files[PIN_FILE])
        if args.reload_launchd and (not cutover or daily_loaded):
            bootstrap(home)
        plan["verification"] = verify(
            home, sha, prior, args.reload_launchd and (not cutover or daily_loaded),
        )
        if cutover:
            set_sync_job(home, sync_loaded)
            plan["sync_loaded"] = sync_loaded
        if args.reopen_tab:
            companion_locks.close()
            plan["switched"] = True
            day = active_report_day(datetime.now(TAIPEI)).isoformat()
            reopen = plan["reopen_tab"] = reopen_tab_plan(
                config, day, args.force,
                plan["verification"]["interpreters"][0]["interpreter"],
            )
            try:
                result = command(
                    *reopen["command"], check=False, timeout=120,
                    env=os.environ | {
                        "HOME": str(home), "PYTHONDONTWRITEBYTECODE": "1",
                    },
                )
            except subprocess.TimeoutExpired as exc:
                reopen.update(
                    stdout=os.fsdecode(exc.stdout or ""),
                    stderr=os.fsdecode(exc.stderr or ""),
                    hourly_delivery="unknown",
                )
                raise ReleaseError(f"tab reopening failed: {exc}") from exc
            except OSError as exc:
                raise ReleaseError(f"tab reopening failed: {exc}") from exc
            reopen.update(returncode=result.returncode, stdout=result.stdout,
                          stderr=result.stderr)
            try:
                completion = json.loads(result.stdout)
            except ValueError:
                completion = None
            reopen["completion"] = completion
            details = completion if isinstance(completion, dict) else {}
            reopen["hourly_delivery"] = details.get("hourly_delivery", "unverified")
            allowed = ("sent", "skipped_expired")
            if args.force:
                allowed += ("skipped_paused", "deferred_incident_recovery")
            if (
                details.get("complete") is not True
                or details.get("old_tab_closed") is not True
                or reopen["hourly_delivery"] not in allowed
            ):
                reason = details.get(
                    "message", "launcher completion status unavailable",
                )
                raise ReleaseError(f"tab reopening incomplete: {reason}")
            if result.returncode:
                raise ReleaseError(f"tab reopening failed (exit {result.returncode})")
    except (OSError, ValueError) as exc:
        plan["error"] = str(exc)
        if cutover and sync_loaded is not None and not plan.get("switched"):
            try:
                if backup is not None:
                    set_sync_job(home, False)
                    if daily_loaded is not None:
                        bootout()
                    restore_cutover(home, backup, manifest)
                    if daily_loaded:
                        bootstrap(home)
                set_sync_job(home, sync_loaded)
                plan["sync_loaded"] = sync_loaded
            except (OSError, ValueError) as recovery:
                plan["recovery_error"] = str(recovery)
                plan["sync_loaded"] = "unverified"
    finally:
        companion_locks.close()
    if backup is not None:
        plan["backup_dir"] = str(backup)
    return plan



def latest_backup(home):
    root = home / CONFIG / "release-backups"
    candidates = [path for path in root.iterdir()
                  if path.is_dir() and (path / "backup-manifest.json").is_file()]
    if not candidates:
        raise ReleaseError("no release backup manifest was found")
    return max(candidates, key=lambda path: (path.stat().st_mtime_ns, path.name))


def is_legacy_approval_release(service):
    try:
        retired = service / "host/daily_handoff.py"
        owner = service / "host/daily_owner.py"
        if path_stat(retired) is not None or not owner.is_file() or owner.is_symlink():
            return True
        web = service / "src/trend_v3/interactive_web.py"
        if web.is_symlink():
            return True
        source = web.read_text()
        if not source.strip():
            return True
        ast.parse(source)
    except (OSError, SyntaxError, ValueError):
        return True
    return any(marker in source for marker in (
        "/api/approvals/decide", "augment_report_html",
    ))


def rollback(home, repo, args):
    paths = host_paths(home)
    backup = args.backup.resolve() if args.backup else latest_backup(home)
    manifest = read_object(backup / "backup-manifest.json")
    prior_sync_loaded = manifest.get("prior_sync_loaded")
    if "prior_sync_loaded" in manifest and type(prior_sync_loaded) is not bool:
        raise ReleaseError("backup sync job state is unverified")
    prior = require_sha(manifest["prior_pin"])
    target = require_sha(manifest["target_pin"])
    try:
        active, _, _ = installed_pin(home / CONFIG)
    except FileNotFoundError as exc:
        raise ReleaseError(f"{PIN_FILE} is missing during rollback") from exc
    if active not in {prior, target}:
        raise ReleaseError("installed PIN does not match either release in the backup")
    for name, baseline in manifest.get("unchanged_baseline", {}).items():
        if name in paths and file_info(paths[name]) != baseline:
            raise ReleaseError(f"installed {name} differs from the backup baseline")
    changed = manifest["prior_changed_files"]
    allowed = {
        *HOST_SOURCES, *RETIRED_HOST_SOURCES, "daily_lifecycle.py", SOP, PIN_FILE,
        DAILY_PLIST,
    }
    if not {PIN_FILE, SOP} <= changed.keys() <= allowed:
        raise ReleaseError("backup manifest contains invalid restore paths")
    restore, remove = {}, []
    for name, info in changed.items():
        if info["present"] is False:
            remove.append(name)
        elif info["present"] is True:
            data = (backup / name).read_bytes()
            if sha256(data) != info["sha256"]:
                raise ReleaseError(f"backup SHA-256 mismatch for {name}")
            mode = int(info["mode"], 8)
            if not 0 <= mode <= 0o777:
                raise ReleaseError(f"invalid backup mode for {name}")
            restore[name] = (data, mode)
        else:
            raise ReleaseError(f"invalid backup entry for {name}")
    releases = home / CONFIG / "skill-releases"
    snapshot = releases / prior
    require_snapshot(snapshot, prior)
    service = snapshot / SERVICE
    cutover = (
        prior_sync_loaded is not None or paths[PUBLISHER].is_file()
        or (service / "host" / PUBLISHER).is_file()
    )
    legacy = is_legacy_approval_release(service)
    restore_skills, remove_skills, prior_skills_synced = {}, {}, False
    if "prior_managed_skills" in manifest or "prior_skills_synced" in manifest:
        prior_skills_synced = manifest.get("prior_skills_synced")
        if "prior_managed_skills" not in manifest or not isinstance(
            prior_skills_synced, bool
        ):
            raise ReleaseError("incomplete or invalid backup skill metadata")
        prior_skills = snapshot_skills(service) if prior_skills_synced else {}
        for candidate in (snapshot, repo):
            try:
                commit = git(candidate, "rev-parse", "--verify", f"{target}^{{commit}}")
            except ReleaseError:
                continue
            if commit == target:
                break
        else:
            raise ReleaseError(f"outgoing release commit is unavailable: {target}")
        target_skills = repo_skills(candidate, target, releases / target / SERVICE)
        restore_skills, remove_skills = skill_restore_plan(
            home, backup, manifest["prior_managed_skills"],
            target_skills, prior_skills, prior_skills_synced,
        )
    reload_job = (args.reload_launchd or DAILY_PLIST in changed
                  or bool(manifest.get("launchd_reloaded")))
    if not {PIN_FILE, SOP} <= restore.keys():
        raise ReleaseError("backup is missing the original pin or SOP")
    files = {name: data for name, (data, _) in restore.items()}
    sop = files[SOP].decode()
    verify_sop(sop, prior)
    check_runtime(service, (service / "pyproject.toml").read_text(),
                  runtime_inputs(home, sop, files))
    plan = {"dry_run": not args.apply, "backup_dir": str(backup), "prior_pin": prior,
            "restore": sorted(restore), "remove": sorted(remove),
            "restore_skills": sorted(restore_skills),
            "remove_skills": sorted(remove_skills),
            "reload_launchd": reload_job}
    if not args.apply:
        return plan
    sync_loaded = daily_loaded = interactive_loaded = None
    recovery_backup = None
    try:
        if cutover:
            sync_loaded = job_loaded(SYNC)
            set_sync_job(home, False)
            require_publisher_idle(home)
            if inflight(home / CONFIG):
                raise ReleaseError("in-flight work remains after stopping sync")
            skill_plan = {key: {} for key in SKILL_ROOTS}
            for identifier in restore_skills.keys() | remove_skills.keys():
                key, name = identifier.split("/")
                skill_plan[key][name] = {"action": "replace_directory"}
            recovery_backup, recovery_manifest = backup_release(
                home, files, active, prior, skill_plan, retired=remove, recovery=True,
                prior_sync_loaded=sync_loaded or prior_sync_loaded is True,
            )
            plan["recovery_backup_dir"] = str(recovery_backup)
            if legacy:
                interactive_loaded = job_loaded(INTERACTIVE)
                bootout(INTERACTIVE)
                plan["legacy_services_stopped"] = [INTERACTIVE, SYNC, DAILY]
            if legacy or reload_job:
                daily_loaded = job_loaded(DAILY)
                bootout()
        elif legacy:
            for label in (INTERACTIVE, SYNC, DAILY):
                bootout(label)
            require_no_boot_writer(home)
            if inflight(home / CONFIG):
                raise ReleaseError("in-flight work remains after stopping legacy jobs")
            plan["legacy_services_stopped"] = [INTERACTIVE, SYNC, DAILY]
        elif reload_job:
            bootout()
        plan["launchd_bootstrapped"] = reload_job and not legacy and (
            not cutover or daily_loaded
        )
        for name in remove:
            paths[name].unlink(missing_ok=True)
        for name in sorted(restore.keys() - {PIN_FILE}):
            atomic_write(paths[name], *restore[name])
        restore_skill_entries(home, restore_skills, remove_skills)
        atomic_write(paths[PIN_FILE], *restore[PIN_FILE])
        if plan["launchd_bootstrapped"] and not cutover:
            bootstrap(home)
        for name, info in changed.items():
            if file_info(paths[name]) != info:
                raise ReleaseError(f"restored file does not match its manifest: {name}")
        verification = verify(home, prior, check_skills=prior_skills_synced)
        if plan["launchd_bootstrapped"]:
            if cutover:
                bootstrap(home)
            verification["launchd"] = verify_launchd(home, strict=False)
        if cutover:
            desired_sync = (sync_loaded or prior_sync_loaded is True) and not legacy
            set_sync_job(home, desired_sync)
            plan["sync_loaded"] = desired_sync
        return plan | {"verification": verification}
    except (OSError, ValueError) as exc:
        plan["error"] = str(exc)
        if cutover and sync_loaded is not None:
            try:
                if recovery_backup is not None:
                    set_sync_job(home, False)
                    if daily_loaded is not None:
                        bootout()
                    restore_cutover(home, recovery_backup, recovery_manifest)
                    if daily_loaded:
                        bootstrap(home)
                    if interactive_loaded:
                        command(
                            "launchctl", "bootstrap", f"gui/{os.getuid()}",
                            home / AGENTS / f"{INTERACTIVE}.plist",
                        )
                set_sync_job(home, sync_loaded)
                plan["sync_loaded"] = sync_loaded
            except (OSError, ValueError) as recovery:
                plan["recovery_error"] = str(recovery)
                plan["sync_loaded"] = "unverified"
        return plan



def launch_shas(path, record):
    argv = record.get("argv")
    refs = re.findall(RELEASE_REF, " ".join(argv)) if isinstance(argv, list) else []
    if not refs:
        raise ReleaseError(f"{path.name} has no verified launch release")
    return refs


def companion_launch_shas(path, launch, state_files):
    day = path.name.removesuffix(".companion.json")
    shas = set()
    for receipt in state_files:
        if (receipt.name != f"{day}.launch.json"
                and not receipt.name.startswith(f"{day}.launch.replaced-")):
            continue
        try:
            record = read_object(receipt)
            if launch and record.get("launch") == launch:
                shas.update(launch_shas(receipt, record))
        except (ValueError, TypeError):
            # An unrelated receipt need not resolve the companion's launch.
            continue
    if not shas:
        raise ReleaseError(f"{path.name}: active companion release is unknown")
    return shas


def state_references(state):
    if not state.exists():
        return
    state_files = sorted(p for p in state.iterdir() if p.suffix == ".json")
    cutoff = report_cutoff_day()
    windowed = (".launch.json", ".deliveries.json", ".paper-handoff.json")
    for path in state_files:
        name = path.name
        if ".launch.replaced-" in name:
            continue  # Archived receipts matter only for a named active companion.
        if name.endswith(windowed) and not within_report_window(name, cutoff):
            continue
        record = read_object(path)
        if name.endswith(".launch.json"):
            yield from ((sha, "daily launch") for sha in launch_shas(path, record))
        elif name.endswith(".deliveries.json"):
            for entry in record["entries"]:
                yield entry["release"], "daily delivery"
        elif name.endswith(".paper-handoff.json"):
            yield record["release"], "paper handoff"
        elif name.endswith(".companion.json") and record["status"] != "stopped":
            shas = companion_launch_shas(path, record.get("launch"), state_files)
            yield from ((sha, "active companion") for sha in sorted(shas))


def frozen_references(evidence, day, revision, reason, *, optional=False):
    if not (re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)
            and re.fullmatch(r"v\d{2,}", revision)):
        raise ReleaseError("invalid frozen report day or revision")
    root = evidence / day / revision
    sources, disciplines = set(), set()
    found = False
    for name in ("selection-evidence.json", "report-verification.json"):
        path = root / name
        if path.exists():
            found = True
            record = read_object(path)
            source = record.get("source", {}).get("commit")
            if source is not None:
                sources.add(require_sha(source))
            discipline = record.get("held_exit_kelly", {}).get("discipline", {})
            if "release" in discipline:
                disciplines.add(require_sha(discipline["release"]))
    if len(sources) != 1 and (found or not optional):
        raise ReleaseError(f"opening source.commit is unknown for {day}/{revision}")
    yield from ((sha, reason) for sha in sources)
    yield from ((sha, "frozen held-exit discipline") for sha in disciplines)


def close_origin_refs(line):
    if line.get("action") != "exit-long" and "origin" not in line:
        return
    try:
        origin = line["origin"]
        if not isinstance(origin, dict):
            raise ValueError("origin must be an object")
        day, revision = round_scope(origin["report"])
        discipline = require_sha(origin["discipline"]["release"])
    except (ValueError, KeyError, TypeError) as exc:
        raise ReleaseError(f"pending paper close origin is invalid: {exc}") from exc
    yield day, revision, "pending paper close opening report"
    yield discipline, None, "pending paper close discipline"


def paper_report_refs(db, tables):
    positions = {}
    if "position_history" in tables:
        positions.update(db.execute(
            "SELECT identity, body FROM position_history ORDER BY as_of"
        ))
    if "positions" in tables:
        positions.update(db.execute("SELECT identity, body FROM positions"))
    unresolved = {}
    for identity, body in positions.items():
        row = json.loads(body)
        if row["quantity"] is None:
            raise ReleaseError("paper position quantity is unknown")
        if Decimal(str(row["quantity"])) == 0:
            continue
        if "report_day" in row or "date" in row:
            yield (row.get("report_day") or row["date"],
                   row.get("revision") or row["report_version"], "open paper position")
        else:
            unresolved[identity] = row
    if "current_plan" in tables:
        for body, day in db.execute(
            "SELECT plans.body, current_plan.report_day FROM current_plan "
            "LEFT JOIN plans ON plans.id=current_plan.id "
            "AND plans.report_day=current_plan.report_day"
        ):
            plan = json.loads(body)
            yield day, plan["report_version"], "current paper plan"
            for line in plan["lines"]:
                yield from close_origin_refs(line)
    resolved = set()
    if "attempts" in tables:
        for token, item, state, filled, body, day in db.execute(
            "SELECT attempts.token, item, state, filled, body, report_day "
            "FROM attempts LEFT JOIN plans ON plans.id=attempts.plan"
        ):
            filled_qty = Decimal(str(filled)) if filled is not None else Decimal(0)
            check_close = state not in {"rejected", "cancelled"}
            if not check_close and not (filled_qty > 0 and unresolved):
                continue
            plan = json.loads(body)
            matches = [line for line in plan["lines"] if line["item"] == item]
            if len(matches) != 1:
                raise ReleaseError("paper attempt plan line is missing or ambiguous")
            (line,) = matches
            if check_close:
                yield from close_origin_refs(line)
                if state != "filled":
                    yield day, plan["report_version"], "pending paper attempt"
            if filled_qty > 0 and unresolved:
                if "approved_fraction" in line:
                    basis = db.execute(
                        "SELECT account_scope, approved_fraction, multiplier "
                        "FROM attempt_basis WHERE token = ?", (token,),
                    ).fetchone() if "attempt_basis" in tables else None
                    if basis is None or basis[1] != line["approved_fraction"]:
                        raise ReleaseError("paper attempt execution basis is missing")
                    scope, multiplier = json.loads(basis[0]), basis[2]
                    if not isinstance(scope, dict) or len(scope) != 1:
                        raise ReleaseError("paper attempt execution basis is invalid")
                    (account,) = scope.values()
                    identity = account.get("identity") if isinstance(account, dict) else None
                    if not isinstance(identity, str) or not identity or multiplier != "1":
                        raise ReleaseError("paper attempt execution basis is invalid")
                    line = line | {"account_identity": identity, "multiplier": multiplier}
                identity = sha256(json.dumps([
                    line[field] for field in (
                        "account_identity", "code", "market", "product", "currency",
                        "multiplier",
                    )
                ], ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())
                flat = unresolved.get(identity, {}).get("flat_attempts", {})
                if (identity in unresolved
                        and filled_qty > Decimal(str(flat.get(token, 0)))):
                    resolved.add(identity)
                    yield day, plan["report_version"], "open paper position"
    if "danger_authorizations" in tables and db.execute(
        "SELECT 1 FROM danger_authorizations AS d LEFT JOIN attempts AS a "
        "ON d.token=a.token WHERE a.token IS NULL LIMIT 1"
    ).fetchone():
        raise ReleaseError("paper danger authorization has no associated attempt")
    if unresolved.keys() - resolved:
        raise ReleaseError("opening report for a paper position is unknown")


def database_refs(path, kind, evidence, *, config=None):
    if not path.exists():
        if kind == "manual" and (
            os.path.lexists(path.with_name(".initialized"))
            or (config is not None
                and any(config.glob("daily-state/manual-display/latest-*.json")))
        ):
            raise ReleaseError("previously initialized manual paper ledger is missing")
        return
    uri = f"{path.as_uri()}?mode=ro"
    with path.open("rb") as header:
        is_wal = header.read(20)[18:20] == b"\x02\x02"
    if is_wal and not path.with_name(f"{path.name}-shm").exists():
        if path.with_name(f"{path.name}-wal").exists():
            raise ReleaseError("WAL ledger has no shared state for a read-only query")
        uri += "&immutable=1"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        tables = {name for (name,) in db.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        )}
        if kind == "paper":
            reports = list(paper_report_refs(db, tables))
            refs = []
        elif kind == "kelly":
            reports = [
                (*round_scope(ref), "Kelly round opening report")
                for (ref,) in db.execute("SELECT report_ref FROM rounds")
            ]
            refs = []
            if "held_exit_rounds" in tables:
                query = "SELECT discipline_release FROM held_exit_rounds"
                refs = list(db.execute(query))
        else:
            reports = [(day, rev, "manual paper delivery") for day, rev in db.execute(
                "SELECT report_day, revision FROM deliveries"
            )]
            refs = []
    yield from ((sha, "Kelly held-exit discipline") for (sha,) in refs)
    for day, revision, reason in reports:
        if revision is None and kind == "paper":
            yield day, reason
        else:
            yield from frozen_references(evidence, day, revision, reason,
                                         optional=kind == "manual")


def round_scope(ref):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}/v\d{2,}/[0-9a-f]{64}", ref):
        raise ReleaseError("Kelly round report_ref is invalid")
    return ref.split("/")[:2]


def prune(home, repo, keep):
    if keep < 1:
        raise ReleaseError("--keep must be at least 1")
    config = home / CONFIG
    releases = config / "skill-releases"
    snapshots = sorted(
        (path for path in releases.iterdir()
         if path.is_dir() and not path.is_symlink() and re.fullmatch(SHA, path.name)),
        key=lambda path: (path.stat().st_mtime_ns, path.name), reverse=True,
    )
    protected = defaultdict(set)
    pin, _, _ = installed_pin(config)
    protected[pin].add("active pin")
    for sha in re.findall(RELEASE_REF, (config / SOP).read_text()):
        protected[sha].add("scheduled SOP")
    prior_snapshots = [path for path in snapshots if path.name != pin]
    for path in prior_snapshots[:keep - 1]:
        protected[path.name].add("recent snapshot")
    data = home / ".local/share/trend-animals"
    evidence = data / "reports/_evidence"
    unknown = []
    for key, relative in SKILL_ROOTS.items():
        root = home / relative
        try:
            validate_skill_root(root, home)
            if root.exists():
                for entry in root.iterdir():
                    if ref := release_skill_ref(entry, releases):
                        protected[ref[0]].add(
                            f"managed skill symlink ({key}/{entry.name})"
                        )
        except (OSError, ValueError) as exc:
            unknown.append(f"{key} skill root: {exc}")
    for label, references in (
        ("daily-state", state_references(config / "daily-state")),
        ("state.sqlite3",
         database_refs(evidence / ".paper-entry/state.sqlite3", "paper", evidence)),
        ("paper-kelly.sqlite",
         database_refs(data / "kelly-paper/paper-kelly.sqlite", "kelly", evidence)),
        ("trades.sqlite3",
         database_refs(data / "manual-paper/trades.sqlite3", "manual", evidence,
                       config=config)),
    ):
        try:
            for sha, reason in references:
                protected[require_sha(sha)].add(reason)
        except (OSError, ValueError, KeyError, TypeError, AttributeError,
                sqlite3.Error, InvalidOperation) as exc:
            unknown.append(f"{label}: {exc}")
    eligible = [] if unknown else [p for p in snapshots if p.name not in protected]
    result = {"error": "unknown release references prevent pruning"} if unknown else {}
    return result | {
        "kept_shas": [path.name for path in snapshots if path.name in protected],
        "protected_reasons": {sha: sorted(why) for sha, why in protected.items()},
        "unknown_references": unknown,
        "eligible_shas": [path.name for path in eligible],
        "suggested_commands": [
            shlex.join(["git", "-C", str(repo), "worktree", "remove", str(path)])
            for path in eligible
        ],
    }


class ReleaseParser(argparse.ArgumentParser):
    def error(self, message):
        raise ReleaseError(message)


def main(argv=None):
    parser = ReleaseParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home())
    repo_default = Path("/Users/ray/projects/open_trader")
    parser.add_argument("--repo", type=Path, default=repo_default)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    verify_args = commands.add_parser("verify")
    verify_args.add_argument("--sha")
    verify_args.add_argument("--prior-sha")
    switch_args = commands.add_parser("switch")
    switch_args.add_argument("sha")
    switch_args.add_argument("--apply", action="store_true")
    switch_args.add_argument("--sop-file", type=Path)
    verify_args.add_argument("--check-launchd", action="store_true")
    for flag in ("sync-host", "with-lifecycle", "with-schedule", "reload-launchd",
                 "skip-checkout", "force", "reopen-tab"):
        switch_args.add_argument(f"--{flag}", action="store_true")
    rollback_args = commands.add_parser("rollback")
    rollback_args.add_argument("backup", type=Path, nargs="?")
    rollback_args.add_argument("--apply", action="store_true")
    rollback_args.add_argument("--reload-launchd", action="store_true")
    prune_args = commands.add_parser("prune")
    prune_args.add_argument("--keep", type=int, default=3)
    try:
        args = parser.parse_args(argv)
        home = args.home.resolve()
        if args.command == "status":
            report = status(home)
        elif args.command == "verify":
            report = verify(home, args.sha, args.prior_sha, args.check_launchd)
        elif args.command == "switch":
            sop = None
            if args.sop_file is not None:
                sop = args.sop_file.read_bytes().decode("utf-8")
                prior, _, _ = installed_pin(home / CONFIG)
                verify_sop(normalize_sop_newlines(sop), require_sha(args.sha), prior)
            report = mutate(
                home, args.apply, switch, args.repo.resolve(), args, sop, force=args.force,
            )
        elif args.command == "rollback":
            report = mutate(home, args.apply, rollback, args.repo.resolve(), args)
        else:
            report = prune(home, args.repo.resolve(), args.keep)
        result = int("error" in report)
    except (OSError, ValueError, SyntaxError, KeyError, TypeError,
            AttributeError) as exc:
        report, result = {"error": str(exc)}, 1
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return result


if __name__ == "__main__":
    raise SystemExit(main())
