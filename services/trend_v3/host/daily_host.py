"""Trusted date-bound display sync and original-tab planning notifications."""

import argparse
import fcntl
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from daily_handoff import check_handoff
from daily_lifecycle import atomic_json
from daily_paper import continuing, refresh_display
from daily_support import SyncDenied, retry_sync, sync_allowed
from daily_sync import (
    PIN,
    VersionedCopy,
    delivery_history,
    directory,
    folder_identity,
    latest_report,
    metadata,
    previous_delivery,
    read_file,
    reserve_delivery,
    retain_legacy_receipt,
    save_history,
    target_matches,
)

TAIPEI = ZoneInfo("Asia/Taipei")


def host_sync_once(home, day, launch, now=None):
    # Validate date before constructing any path.
    if datetime.fromisoformat(day).date().isoformat() != day:
        raise ValueError("invalid date")
    root = home / ".local/share/trend-animals"
    state = home / ".config/trend-animals/daily-state"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / f"{day}.sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        retain_legacy_receipt(home, day, launch)
        try:
            if not (root / "reports" / f"{day}.html").is_file():
                raise ValueError("daily report is unavailable")
            folder = home / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
            identity = folder_identity(folder)
            if not sync_allowed(identity, None, day, launch):
                raise SyncDenied("fresh host share identity/permission denied")
            keys = ("path", "device", "inode", "owner", "role")
            pinned = state / f"{day}.share.json"
            launch_path = state / f"{day}.launch.json"
            anchor = None
            if launch_path.exists():
                record = json.loads(read_file(launch_path))
                anchor = record.get("cloud_identity")
            if pinned.exists():
                anchor = json.loads(read_file(pinned))
            if anchor and any(identity.get(k) != anchor.get(k) for k in keys):
                raise SyncDenied("approved share identity changed")
            if not pinned.exists():
                atomic_json(pinned, {k: identity[k] for k in keys})

            history = delivery_history(home, day, launch, identity)
            refresh_display(root, day)
            source, digest, revision = latest_report(root, day)

            def authorize():
                current = folder_identity(folder)
                return (
                    sync_allowed(current, None, day, launch)
                    and all(
                        current.get(k) == identity[k]
                        for k in ("path", "device", "inode", "owner", "role")
                    )
                    and latest_report(root, day)[1:] == (digest, revision)
                )

            def uploaded(path):
                value = metadata(path)
                return (
                    value.get("uploaded") is True
                    and value.get("uploading") is False
                    and value.get("upload_error") is False
                )

            verification = json.loads(
                read_file(
                    root
                    / "reports/_evidence"
                    / day
                    / revision
                    / "report-verification.json"
                )
            )
            binding = dict(
                revision=revision,
                release=PIN,
                source_sha256=verification["report_sha256"],
                sha256=digest,
            )
            binding.update(
                {
                    key: verification[key]
                    for key in ("projection_sha256", "selection_sha256", "fees_sha256")
                }
            )
            entry = reserve_delivery(home, folder, history, binding)

            def invalidate_receipt():
                atomic_json(
                    state / f"{day}.upload.json",
                    dict(day=day, launch=launch, uploaded=False),
                )
                with directory(state) as fd:
                    os.fsync(fd)

            result = retry_sync(
                VersionedCopy(
                    source,
                    folder,
                    authorize,
                    uploaded,
                    entry,
                    lambda: save_history(home, history),
                    staging_path=state / f"{day}.stage",
                    history=history,
                    expected=digest,
                    invalidate_receipt=invalidate_receipt,
                ),
                sleep=time.sleep,
            )
            if not authorize() or not target_matches(folder, entry):
                raise SyncDenied("report/share/destination changed after upload check")
            if result["uploaded"]:
                entry["status"] = "uploaded"
                history["last_confirmed"] = entry["basename"]
                entry["confirmed_at"] = time.time() if now is None else now
            elif entry["status"] != "uploaded":
                entry["status"] = "pending"
            entry["timestamp"] = time.time() if now is None else now
            save_history(home, history)
            result.update(
                release=PIN,
                basename=entry["basename"],
                path=str(folder / entry["basename"]),
                last_confirmed_path=previous_delivery(folder, history),
                source_sha256=verification["report_sha256"],
                day=day,
                launch=launch,
                revision=revision,
                identity=identity,
                timestamp=time.time() if now is None else now,
                source="host Foundation",
                other_device_receipt="UNVERIFIED",
            )
            atomic_json(state / f"{day}.upload.json", result)
            atomic_json(
                state / f"{day}.host-status.json",
                dict(
                    status="uploaded" if result["uploaded"] else "pending",
                    day=day,
                    launch=launch,
                    timestamp=result["timestamp"],
                ),
            )
            if result["uploaded"] and (
                datetime.fromtimestamp(result["timestamp"], TAIPEI).date().isoformat()
                == day
            ):
                try:
                    from trend_v3.paper_authority import scheduled_launch

                    owner = scheduled_launch(home, root, day)
                    if owner["launch"] == launch:
                        check_handoff(
                            home,
                            root,
                            owner,
                            result,
                            verification,
                            lambda: authorize() and target_matches(folder, entry),
                            wake=entry.get("holdings_refreshed") is not True,
                        )
                except (
                    KeyError,
                    OSError,
                    TypeError,
                    ValueError,
                    subprocess.SubprocessError,
                ):
                    # Native notification and upload have independent outcomes.
                    pass
            return result
        except Exception as error:
            stamp = time.time() if now is None else now
            atomic_json(
                state / f"{day}.upload.json",
                dict(day=day, launch=launch, uploaded=False, timestamp=stamp),
            )
            atomic_json(
                state / f"{day}.host-status.json",
                dict(
                    day=day,
                    launch=launch,
                    status="denied" if isinstance(error, SyncDenied) else "pending",
                    reason=type(error).__name__,
                    timestamp=stamp,
                ),
            )
            raise


def companion(home, day, launch, window=86400, interval=60):
    state = home / ".config/trend-animals/daily-state"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = home / ".local/share/trend-animals"
    with (state / f"{day}.host.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "already running"
        deadline = time.monotonic() + window
        while time.monotonic() < deadline:
            launch_path = state / f"{day}.launch.json"
            if launch_path.exists():
                launch = json.loads(read_file(launch_path))["launch"]
            try:
                host_sync_once(home, day, launch)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pass
            # Copy the last terminal update before stopping after midnight.
            # The original report identity and launch remain fixed.
            if not continuing(root, day, datetime.now(TAIPEI)):
                break
            atomic_json(
                state / f"{day}.companion.json",
                dict(
                    day=day,
                    launch=launch,
                    pid=os.getpid(),
                    status="waiting",
                    next_check=time.time() + interval,
                    deadline=deadline,
                ),
            )
            time.sleep(min(interval, max(0, deadline - time.monotonic())))
        atomic_json(
            state / f"{day}.companion.json",
            dict(day=day, launch=launch, status="stopped", timestamp=time.time()),
        )
    return "stopped"


def ensure_companion(home, day, launch):
    helper = home / ".config/trend-animals/daily_host.py"
    if not helper.is_file():
        raise ValueError("trusted host helper is missing")
    # Always fixed executable and trusted source; never execute a report/request path.
    return subprocess.Popen(
        [
            "/opt/homebrew/opt/python@3.12/libexec/bin/python3",
            str(helper),
            "--day",
            day,
            "--launch",
            launch,
        ],
        cwd=str(helper.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    ).pid


def main():
    home = Path.home()
    if Path(__file__).resolve().parent != home / ".config/trend-animals":
        print(
            "host helper must be installed in trusted config directory", file=sys.stderr
        )
        return 1
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day")
    parser.add_argument("--launch")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--boot", action="store_true")
    args = parser.parse_args()
    day = args.day or datetime.now(TAIPEI).date().isoformat()
    launch = args.launch
    if not launch:
        path = home / ".config/trend-animals/daily-state" / f"{day}.launch.json"
        launch = (
            json.loads(read_file(path))["launch"]
            if path.exists()
            else "host-recovery-" + day
        )
    try:
        if args.once or args.boot:
            result = host_sync_once(home, day, launch)
            print(json.dumps(result, sort_keys=True))
            return 0 if result["uploaded"] else 2
        companion(home, day, launch)
        return 0
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        print(json.dumps(dict(day=day, status="sync pending")))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
