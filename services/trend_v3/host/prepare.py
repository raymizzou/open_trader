"""Prepare trusted-host update candidates without changing any installed file."""

import argparse
import ast
import hashlib
import os
import plistlib
import re
import stat
import subprocess
from pathlib import Path

SOURCES = (
    "daily_sync.py",
    "daily_host.py",
    "daily_publisher.py",
    "run-daily.py",
    "daily_paper.py",
    "daily_owner.py",
    "daily_wechat_probe.py",
)
DAILY_JOB = "com.ray.trend507-daily"
HOURLY_CALENDAR = [{"Minute": 0}]
LEGACY_MORNING = {"Hour": 8, "Minute": 30}
LEGACY_HOURLY = [*HOURLY_CALENDAR, LEGACY_MORNING]


def trusted_config_bytes(path, *, max_bytes=100_000):
    if path.resolve(strict=True) != path:
        raise ValueError("existing host configuration path is not canonical")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or info.st_mode & 0o022
            or (max_bytes is not None and info.st_size > max_bytes)
        ):
            raise ValueError("existing host configuration is not owner controlled")
        return stream.read()


def trusted_config_tree(path, *, max_bytes=100_000):
    return ast.parse(trusted_config_bytes(path, max_bytes=max_bytes)).body


def space_assignments(tree):
    return [
        node.value.value if isinstance(node.value, ast.Constant) else None
        for node in tree
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "SPACE_ID"
            for target in node.targets
        )
    ]


def installed_space(config):
    launcher = trusted_config_tree(config / "run-daily.py", max_bytes=None)
    assignments = space_assignments(launcher)
    imports = [
        node
        for node in launcher
        if isinstance(node, ast.ImportFrom)
        and any((name.asname or name.name) == "SPACE_ID" for name in node.names)
    ]
    if not assignments and len(imports) == 1:
        module = imports[0]
        if (
            module.level == 0
            and module.module == "daily_release"
            and any(
                name.name == "SPACE_ID" and name.asname is None for name in module.names
            )
        ):
            assignments = space_assignments(
                trusted_config_tree(config / "daily_release.py")
            )
    elif imports:
        assignments = []
    if (
        len(assignments) != 1
        or not isinstance(assignments[0], str)
        or not re.fullmatch(r"sp[0-9a-f]+", assignments[0])
    ):
        raise ValueError("existing host space authority is unavailable")
    return assignments[0]


LIFECYCLE_BASE = "3bbb8a9123e1698d50930c095defa34233bb5356826aaf772c1b9559333b798f"
LIFECYCLE_OLD = (
    "    cloud = home/'Library/Mobile Documents/"
    "com~apple~CloudDocs/trend_v3'/report.name"
)
LIFECYCLE_NEW = (
    "    cloud = __import__('daily_sync').receipt_destination("
    "home, receipt['day'], receipt['launch'], host_receipt)"
)


def lifecycle_candidate(config):
    path = config / "daily_lifecycle.py"
    trusted_config_tree(path)
    raw = path.read_bytes()
    # Recognize the exact audited baseline or its one-line compatibility patch.
    old = raw.replace(LIFECYCLE_NEW.encode(), LIFECYCLE_OLD.encode())
    if hashlib.sha256(old).hexdigest() != LIFECYCLE_BASE:
        raise ValueError("installed lifecycle source differs from audited baseline")
    if old.count(LIFECYCLE_OLD.encode()) != 1:
        raise ValueError("lifecycle destination seam is ambiguous")
    candidate = old.replace(LIFECYCLE_OLD.encode(), LIFECYCLE_NEW.encode())
    ast.parse(candidate)
    return candidate


def schedule_candidate(home):
    name = f"{DAILY_JOB}.plist"
    prior = plistlib.loads(trusted_config_bytes(home / "Library/LaunchAgents" / name))
    if not isinstance(prior, dict):
        raise ValueError("installed daily job must be a dictionary")
    script = str(home / ".config/trend-animals/run-daily.py")
    python = "/opt/homebrew/opt/python@3.12/libexec/bin/python3"
    argv = prior.get("ProgramArguments", [])
    calendar = prior.get("StartCalendarInterval")
    calendar_entries = [calendar] if isinstance(calendar, dict) else calendar
    interval = prior.get("StartInterval")
    if (
        prior.get("Label") != DAILY_JOB
        or argv not in ([script], [python, script])
        or prior.get("Program", argv[0]) != argv[0]
        or calendar not in (
            HOURLY_CALENDAR[0], HOURLY_CALENDAR, LEGACY_MORNING,
            [LEGACY_MORNING], LEGACY_HOURLY,
        )
        or any(
            type(value) is not int
            for entry in calendar_entries for value in entry.values()
        )
        or (
            "StartInterval" in prior and (
                type(interval) is not int or interval != 120
                or calendar != LEGACY_HOURLY
            )
        )
        or any(prior.get(trigger) for trigger in (
            "RunAtLoad", "KeepAlive", "WatchPaths", "QueueDirectories",
            "StartOnMount", "Sockets", "MachServices", "LaunchEvents",
        ))
    ):
        raise ValueError("installed daily job identity or trigger does not match")
    prior.pop("StartInterval", None)
    prior["StartCalendarInterval"] = HOURLY_CALENDAR
    return plistlib.dumps(prior)


def require_private_entry(config, pin):
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{40}", pin):
        raise ValueError("--private-entry-pin requires a 40-character lowercase SHA")
    entry = config / "private-entry-releases" / pin / "generate.py"
    try:
        trusted_config_bytes(entry, max_bytes=None)
    except OSError as error:
        raise ValueError("pinned private entry generate.py is unavailable") from error
    return pin


def prepare(release, output, *, private_entry_pin=None, with_lifecycle=False,
            with_schedule=False):
    release = release.resolve(strict=True)
    pin = release.name
    if not re.fullmatch(r"[0-9a-f]{40}", pin):
        raise ValueError("release directory must be named by its full commit")
    expected_parent = Path.home() / ".config/trend-animals/skill-releases"
    if release.parent != expected_parent.resolve(strict=True):
        raise ValueError("release is outside the trusted scheduled release directory")
    # Select authority from Git and immutable checkout location, not request data.
    actual = subprocess.check_output(
        ["git", "-C", str(release), "rev-parse", "HEAD"], text=True
    ).strip()
    dirty = subprocess.check_output(
        ["git", "-C", str(release), "status", "--porcelain"], text=True
    )
    if actual != pin or dirty:
        raise ValueError("selected host release is not a clean exact-SHA checkout")
    service = release / "services/trend_v3"
    config = Path.home() / ".config/trend-animals"
    publisher = (service / "host/daily_publisher.py").is_file()
    if publisher:
        require_private_entry(config, private_entry_pin)
    space = installed_space(config)
    lifecycle = (
        lifecycle_candidate(Path.home() / ".config/trend-animals")
        if with_lifecycle
        else None
    )
    schedule = schedule_candidate(Path.home()) if with_schedule else None
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    if lifecycle is not None:
        (output / "daily_lifecycle.py").write_bytes(lifecycle)
    if schedule is not None:
        (output / f"{DAILY_JOB}.plist").write_bytes(schedule)
    for name in SOURCES:
        if name == "daily_publisher.py" and not publisher:
            continue
        (output / name).write_bytes((service / "host" / name).read_bytes())
    (output / "daily_release.py").write_text(
        "from pathlib import Path\n"
        f"PIN = {pin!r}\nSERVICE_ROOT = Path({str(service)!r})\n"
        f"SPACE_ID = {space!r}\n"
        + (f"PRIVATE_ENTRY_PIN = {private_entry_pin!r}\n" if publisher else "")
    )
    # The candidate launcher refuses an old SOP pin. The separately authorized
    # installer must update/check that existing SOP and verify all helper pins.
    return pin


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--private-entry-pin")
    parser.add_argument("--with-lifecycle", action="store_true")
    parser.add_argument("--with-schedule", action="store_true")
    args = parser.parse_args()
    print(prepare(
        args.release, args.output,
        private_entry_pin=args.private_entry_pin,
        with_lifecycle=args.with_lifecycle, with_schedule=args.with_schedule,
    ))
