"""Fixed private sync helper; install in config, outside daily workspace/add-dir."""

import argparse
import ctypes
import errno
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from daily_paper import display_digest, source_digest
from daily_release import PIN
from daily_support import SyncDenied


class LegacyAdoptionError(OSError):
    pass


class CloudDatalessError(OSError):
    """A confirmed delivery must be readable before a refresh can replace it."""


@contextmanager
def directory(path):
    """Walk from / using descriptors; reject symlinks at every component."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("noncanonical directory")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(
                part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd
            )
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def read_at(fd, name):
    file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(file, "rb") as stream:
        st = os.fstat(stream.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("not a single regular file")
        return stream.read()


def read_file(path):
    with directory(path.parent) as fd:
        return read_at(fd, path.name)


def metadata(path):
    bridge = Path(__file__).with_name("cloud-metadata")
    try:
        result = subprocess.run(
            [str(bridge), str(path)], capture_output=True, timeout=10
        )
    except subprocess.TimeoutExpired:
        raise TimeoutError("Foundation metadata timed out") from None
    if result.returncode:
        raise ConnectionError("Foundation metadata unavailable")
    return json.loads(result.stdout)


def folder_identity(folder):
    v = metadata(folder)
    with directory(folder) as fd:
        st = os.fstat(fd)
        v.update(
            path=str(folder),
            device=st.st_dev,
            inode=st.st_ino,
            writable=os.access(folder, os.R_OK | os.W_OK | os.X_OK),
        )
    v["safe"] = (
        v.get("safe") is True and v.get("icloud") is True and v.get("shared") is True
    )
    return v


def verified_report(root, day, revision, *, release=None):
    release = PIN if release is None else release
    if date.fromisoformat(day).isoformat() != day or not re.fullmatch(
        r"v[0-9]{2,}", revision
    ):
        raise ValueError("invalid date/revision")
    report = root / "reports" / f"{day}.html"
    body = read_file(report)
    digest = hashlib.sha256(body).hexdigest()
    evidence = root / "reports/_evidence" / day / revision
    verification = json.loads(read_file(evidence / "report-verification.json"))
    original_digest = source_digest(
        root, day, revision, verification, body, release=release,
    )
    if (
        verification.get("report_date") != day
        or verification.get("revision") != revision
        or verification.get("status") != "reader_verified"
        or verification.get("source", {}).get("commit") != release
        or verification.get("report_sha256") != original_digest
        or any(
            verification.get("checks", {}).get(k) is not True
            for k in ("template", "privacy", "allowlist", "evidence_consistency")
        )
    ):
        raise ValueError("current report verification missing or stale")
    for field, filename in [
        ("projection_sha256", "reader-projection.json"),
        ("selection_sha256", "selection-evidence.json"),
        ("fees_sha256", "fees.json"),
    ]:
        if hashlib.sha256(
            read_file(evidence / filename)
        ).hexdigest() != verification.get(field):
            raise ValueError("evidence hash mismatch")
    display_digest(root, day, revision, verification, body, release=release)
    return report, digest


def latest_revision_name(root, day):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("invalid report date")
    evidence = root / "reports/_evidence" / day
    revisions = [
        p.name
        for p in evidence.iterdir()
        if re.fullmatch(r"v[0-9]{2,}", p.name)
    ]
    if not revisions:
        raise ValueError("no verified revision")
    revision = max(revisions, key=lambda r: int(r[1:]))
    pointer = evidence / "latest-revision.json"
    if pointer.exists():
        current = json.loads(read_file(pointer))
        if current.get("report_date") != day or current.get("revision") != revision:
            raise ValueError("latest revision pointer not current")
    return revision


def latest_report(root, day, *, release=None):
    revision = latest_revision_name(root, day)
    report, digest = verified_report(root, day, revision, release=release)
    return report, digest, revision


IDENTITY_KEYS = ("path", "device", "inode", "owner", "role")
LEGACY_RECOVERY_LAUNCH_ID = "0" * 32


def stable_identity(value):
    return {key: value[key] for key in IDENTITY_KEYS}


def delivery_name(day, number):
    return f"{day}.html" if number == 1 else f"{day}-v{number}.html"


def delivery_pattern(day):
    return re.escape(day) + r"(?:-v([2-9]|[1-9][0-9]+))?\.html"


def delivery_number(day, name):
    match = re.fullmatch(delivery_pattern(day), name or "")
    if not match:
        raise ValueError("invalid host delivery basename")
    return int(match[1] or "1")


def native_launch_id(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None


def valid_confirmation(value):
    return (
        type(value) in (int, float)
        and 0 <= value <= sys.float_info.max
        and math.isfinite(value)
    )


def _valid_manual_events(value):
    return isinstance(value, list) and all(
        isinstance(item, str) and re.fullmatch(r"[0-9a-f]{64}", item)
        for item in value
    )


def delivery_history(home, day, launch, identity, *, adopt_legacy=False):
    from trend_v3.paper_authority import read_json

    if launch == LEGACY_RECOVERY_LAUNCH_ID:
        raise SyncDenied("legacy delivery launch cannot be current")
    state = home / ".config/trend-animals/daily-state"
    with directory(state) as fd:
        info = os.fstat(fd)
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise PermissionError("host delivery state is not owner-controlled")
    path = state / f"{day}.deliveries.json"
    if not path.exists():
        return dict(
            schema=1,
            day=day,
            launch=launch,
            identity=stable_identity(identity),
            entries=[],
        )
    history = read_json(path)
    legacy = f"host-recovery-{day}"
    if adopt_legacy and native_launch_id(launch) and history.get("launch") == legacy:
        from trend_v3.paper_authority import scheduled_launch

        # Only callers holding the day's sync lock can transfer this ledger.
        root = home / ".local/share/trend-animals"
        owner = scheduled_launch(home, root, day)
        if (
            owner["launch"] != launch or owner.get("prior_launches")
            or "prior_launches" in history
            or os.path.lexists(state / f"{day}.replace-intent.json")
            or history.get("legacy_recovery_launch", legacy) != legacy
            or not isinstance(history.get("entries"), list)
        ):
            raise SyncDenied("legacy delivery ownership is unverified")
        entries = []
        for entry in history["entries"]:
            if (
                not isinstance(entry, dict)
                or entry.get("launch", legacy) != legacy
                or entry.get("legacy_recovery_launch", legacy) != legacy
            ):
                raise SyncDenied("legacy delivery ownership is unverified")
            # Older readers use the launch field to separate historical delivery.
            entries.append(entry | {
                "launch": LEGACY_RECOVERY_LAUNCH_ID, "legacy_recovery_launch": legacy,
            })
        history |= {
            "launch": launch, "prior_launches": [LEGACY_RECOVERY_LAUNCH_ID],
            "legacy_recovery_launch": legacy, "entries": entries,
        }
        validate_delivery_history(history, day, launch, identity)
        # Publish the receipt first so a retry can still adopt the old ledger.
        receipt_path = state / f"{day}.upload.json"
        migrated = None
        try:
            try:
                receipt = read_json(receipt_path)
            except FileNotFoundError:
                receipt = None
            if receipt is not None and receipt.get("day") == day and (
                receipt.get("launch") == legacy
            ):
                migrated = receipt | {"launch": LEGACY_RECOVERY_LAUNCH_ID}
                save_delivery_state(receipt_path, migrated)
            save_history(home, history)
        except OSError as error:
            if migrated is not None:
                try:
                    # A history sync error can also follow a successful rename.
                    if read_json(path).get("launch") == legacy and (
                        read_json(receipt_path) == migrated
                    ):
                        save_delivery_state(receipt_path, receipt)
                except (OSError, ValueError):
                    # Both receipt forms retain the original confirmation evidence.
                    pass
            raise LegacyAdoptionError(str(error)) from error
        return history
    validate_delivery_history(history, day, launch, identity)
    return history


def validate_delivery_history(history, day, launch, identity):
    if launch == LEGACY_RECOVERY_LAUNCH_ID:
        raise SyncDenied("legacy delivery launch cannot be current")
    if (
        history.get("schema") != 1
        or history.get("day") != day
        or history.get("launch") != launch
        or history.get("identity") != stable_identity(identity)
        or not isinstance(history.get("entries"), list)
    ):
        raise SyncDenied("host delivery history scope changed")
    prior = history.get("prior_launches", [])
    legacy = f"host-recovery-{day}"
    if not isinstance(prior, list) or not all(native_launch_id(item) for item in prior):
        raise ValueError("invalid host delivery launch history")
    if "legacy_recovery_launch" in history and (
        history["legacy_recovery_launch"] != legacy or not native_launch_id(launch)
    ):
        raise ValueError("invalid legacy delivery launch history")
    has_legacy_origin = history.get("legacy_recovery_launch") == legacy
    if LEGACY_RECOVERY_LAUNCH_ID in prior and not has_legacy_origin:
        raise ValueError("invalid legacy delivery launch history")
    allowed_launches = (launch, *prior)
    names = set()
    for entry in history["entries"]:
        if not isinstance(entry, dict):
            raise ValueError("invalid host delivery entry")
        entry_launch = entry.get("launch")
        if (
            "launch" in entry and not native_launch_id(entry_launch)
            or prior and entry_launch not in allowed_launches
        ):
            raise ValueError("invalid host delivery launch")
        if (
            "legacy_recovery_launch" in entry
            or entry_launch == LEGACY_RECOVERY_LAUNCH_ID
        ) and (
            entry.get("legacy_recovery_launch") != legacy
            or not has_legacy_origin
            or entry_launch != LEGACY_RECOVERY_LAUNCH_ID
            or entry_launch not in prior
        ):
            raise ValueError("invalid legacy delivery entry launch")
        name = entry.get("basename")
        delivery_number(day, name)
        if name in names or entry.get("origin") != "host Foundation":
            raise ValueError("invalid host delivery history")
        names.add(name)
        for field, length in (
            ("sha256", 64),
            ("source_sha256", 64),
            ("release", 40),
            ("projection_sha256", 64),
            ("selection_sha256", 64),
            ("fees_sha256", 64),
        ):
            if not re.fullmatch("[0-9a-f]{" + str(length) + "}", entry.get(field, "")):
                raise ValueError("invalid host delivery binding")
        if (
            not re.fullmatch(r"v[0-9]{2,}", entry.get("revision", ""))
            or entry.get("status") not in ("reserved", "pending", "uploaded")
            or type(entry.get("origin_verified", True)) is not bool
            or type(entry.get("manual_refreshed", False)) is not bool
            or not valid_confirmation(entry.get("preserved_confirmation", 0))
            or not _valid_manual_events(entry.get("manual_events", []))
        ):
            raise ValueError("invalid host delivery state")


def save_delivery_state(path, record):
    from daily_lifecycle import atomic_json

    atomic_json(path, record)
    with directory(path.parent) as fd:
        os.fsync(fd)


def save_history(home, history):
    path = (
        home / ".config/trend-animals/daily-state" / f"{history['day']}.deliveries.json"
    )
    save_delivery_state(path, history)


def file_identity(info):
    return [info.st_dev, info.st_ino]


def named_identity(fd, name):
    return file_identity(os.stat(name, dir_fd=fd, follow_symlinks=False))


def target_snapshot(st):
    return (
        st.st_dev, st.st_ino, st.st_nlink, st.st_size, st.st_ctime_ns,
        st.st_mtime_ns, st.st_mode, st.st_uid, getattr(st, "st_flags", 0),
    )


def checked_target_at(fd, name, entry):
    try:
        handle = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd
        )
        with os.fdopen(handle, "rb") as stream:
            st = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_nlink != 1
                or st.st_uid != os.geteuid()
                or st.st_mode & 0o022
                or entry.get("file_identity") != file_identity(st)
            ):
                return "mismatch", None
            try:
                digest = hashlib.sha256(stream.read()).hexdigest()
            except OSError as error:
                if error.errno != errno.EDEADLK or not (
                    getattr(st, "st_flags", 0) & 0x40000000  # Darwin SF_DATALESS
                ):
                    return "mismatch", None
                status = "dataless"
            else:
                status = "matched" if digest == entry["sha256"] else "mismatch"
            before = target_snapshot(st)
            current = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if before != target_snapshot(current):
                return "conflict", None
            return status, before
    except (OSError, ValueError):
        return "mismatch", None


def target_status_at(fd, name, entry):
    return checked_target_at(fd, name, entry)[0]


def target_matches_at(fd, name, entry):
    return target_status_at(fd, name, entry) == "matched"


def verified_cloud_target(folder, entry, meta_fn=None):
    meta_fn = metadata if meta_fn is None else meta_fn
    name = entry["basename"]
    try:
        with directory(folder) as fd:
            status, before = checked_target_at(fd, name, entry)
            if status != "dataless":
                return status, before
            if entry.get("status") != "uploaded":
                return "mismatch", None
            cloud = meta_fn(folder / name)
            try:
                with directory(folder) as after:
                    stable = (
                        file_identity(os.fstat(fd)) == file_identity(os.fstat(after))
                        and before == target_snapshot(
                            os.stat(name, dir_fd=after, follow_symlinks=False)
                        )
                    )
            except OSError:
                return "conflict", None
            if not stable:
                return "conflict", None
            if (
                cloud.get("uploaded") is True
                and cloud.get("uploading") is False
                and cloud.get("upload_error") is False
            ):
                return "dataless", before
    except (OSError, ValueError):
        pass
    return "mismatch", None


def target_confirmed_cold(folder, entry, meta_fn=None):
    return (
        entry.get("status") == "uploaded"
        and verified_cloud_target(folder, entry, meta_fn)[0] == "dataless"
    )


def target_matches(folder, entry):
    try:
        with directory(folder) as fd:
            return target_matches_at(fd, entry["basename"], entry)
    except (OSError, ValueError):
        return False


def exchange_files(private, stage, shared, target):
    """Exchange names atomically and retain both inodes for verification."""
    library = ctypes.CDLL(None, use_errno=True)
    symbol = {"darwin": "renameatx_np", "linux": "renameat2"}.get(sys.platform)
    exchange = getattr(library, symbol, None) if symbol else None
    if exchange is None:
        raise SyncDenied("atomic report exchange is unavailable")
    exchange.argtypes = (
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    )
    # RENAME_SWAP on macOS and RENAME_EXCHANGE on Linux both have value 2.
    if exchange(private, os.fsencode(stage), shared, os.fsencode(target), 2) != 0:
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number))


def delivery_target_verified(folder, entry):
    return verified_cloud_target(folder, entry)[0] in ("matched", "dataless")


def previous_delivery(folder, history, *, target_verified=delivery_target_verified):
    entries = list(reversed(history["entries"]))
    confirmed = history.get("last_confirmed")
    entries.sort(key=lambda entry: entry["basename"] != confirmed)
    for entry in entries:
        if entry["status"] == "uploaded" and target_verified(folder, entry):
            return str(folder / entry["basename"])
    return None


def retain_legacy_receipt(home, day, launch):
    """Archive historical evidence only; it cannot prove a target file's identity."""
    from daily_lifecycle import atomic_json

    from trend_v3.paper_authority import read_json

    state = home / ".config/trend-animals/daily-state"
    archive = state / f"{day}.legacy-upload.json"
    if archive.exists():
        return
    try:
        old = read_json(state / f"{day}.upload.json")
    except (OSError, ValueError):
        return
    if (
        old.get("day") == day
        and old.get("launch") == launch
        and old.get("uploaded") is True
        and old.get("bytes_verified") is True
        and old.get("source") == "host Foundation"
        and "basename" not in old
        and "path" not in old
    ):
        atomic_json(archive, old)
        with directory(state) as fd:
            os.fsync(fd)


def legacy_source_revision(home, history):
    """A pre-ledger receipt can corroborate an older frozen source only."""
    from trend_v3.paper_authority import latest_report as frozen_report
    from trend_v3.paper_authority import read_json

    day = history["day"]
    state = home / ".config/trend-animals/daily-state"
    root = home / ".local/share/trend-animals"
    try:
        receipt = read_json(state / f"{day}.legacy-upload.json")
        revision = receipt["revision"]
        if (
            not re.fullmatch(r"v[0-9]{2,}", revision)
            or receipt.get("day") != day
            or receipt.get("launch") != history["launch"]
            or receipt.get("source") != "host Foundation"
            or receipt.get("bytes_verified") is not True
            or receipt.get("uploaded") is not True
            or "basename" in receipt
            or "path" in receipt
            or stable_identity(receipt["identity"]) != history["identity"]
        ):
            return None
        verification = read_json(
            root / "reports/_evidence" / day / revision / "report-verification.json"
        )
        release = verification["source"]["commit"]
        _, _, frozen = frozen_report(
            root, day, release, frozen_revision=revision, source_only=True
        )
        if (
            frozen == verification
            and receipt.get("release", release) == release
            and receipt.get("source_sha256", receipt["sha256"])
            == verification["report_sha256"]
        ):
            return int(revision[1:])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def current_delivery(history, revision):
    related = [entry for entry in history["entries"] if entry["revision"] == revision]
    if not related:
        return None
    # Legacy ledgers may include a later unconfirmed duplicate. Once our
    # chosen file changes bytes, it stays current while awaiting upload again.
    return max(
        related,
        key=lambda entry: (
            entry["status"] == "uploaded" or entry.get("holdings_refreshed") is True,
            delivery_number(history["day"], entry["basename"]),
        ),
    )


def delivery_origin_launch(entry, active_launch):
    if entry is None:
        return active_launch
    return entry.get("launch", active_launch)


def delivery_release(
    folder, entry, *, active_release, active_launch=None, staging=None,
    allow_staged_manual=False, target_verified=delivery_target_verified,
):
    if entry is None:
        return active_release
    same_release = entry["release"] == active_release
    same_launch = (
        active_launch is None
        or delivery_origin_launch(entry, active_launch) == active_launch
    )
    if same_release and same_launch:
        return active_release
    status = entry["status"]
    can_verify = status == "uploaded" or (
        same_launch and status == "pending" and entry.get("manual_refreshed") is True
    )
    staged_manual = (
        same_launch
        and allow_staged_manual
        and isinstance(staging, dict)
        and staging.get("manual_refresh") is True
        and staging.get("basename") == entry["basename"]
        and "refresh_sha256" in staging
        and status in ("uploaded", "pending")
    )
    # Staging only selects the release. Recovery still verifies both files.
    if not (can_verify and target_verified(folder, entry)) and not staged_manual:
        raise SyncDenied(
            "interrupted older-release or superseded-launch delivery requires "
            "active-release revision or reconciliation"
        )
    return entry["release"]


def reserve_delivery(home, folder, history, binding):
    entries = history["entries"]
    revision = int(binding["revision"][1:])
    if any(int(entry["revision"][1:]) > revision for entry in entries):
        raise SyncDenied("report revision is older than host delivery history")
    entry = current_delivery(history, binding["revision"])
    if entry is not None:
        if any(
            entry.get(key) != value
            for key, value in binding.items()
            if key != "sha256"
        ):
            raise SyncDenied("frozen report binding changed within a revision")
        return entry
    with directory(folder) as fd:
        if entries:
            number = max(
                delivery_number(history["day"], entry["basename"]) for entry in entries
            ) + 1
        else:
            legacy = legacy_source_revision(home, history)
            occupied = [
                name for name in os.listdir(fd)
                if re.fullmatch(delivery_pattern(history["day"]), name)
            ]
            if legacy is None and not occupied:
                number = 1
            elif legacy is not None and legacy < revision and all(
                name == delivery_name(history["day"], 1) for name in occupied
            ):
                number = 2
            else:
                raise SyncDenied("no trusted destination or evidence of a new revision")
        name = delivery_name(history["day"], number)
        try:
            os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise SyncDenied("formal report destination is already occupied")
    entry = dict(binding, basename=name, origin="host Foundation", status="reserved")
    # Preserve the older non-native host recovery route without a native label.
    if native_launch_id(history["launch"]):
        entry["launch"] = history["launch"]
    history["entries"].append(entry)
    save_history(home, history)
    return entry


class VersionedCopy:
    """Publish complete files from a private journaled staging slot."""

    def __init__(
        self,
        source,
        folder,
        authorize,
        uploaded,
        entry,
        remember,
        *,
        staging_path,
        history,
        expected,
        invalidate_receipt,
        allow_publish=True,
        manual_refresh=False,
        preserved_confirmation=None,
        manual_events=None,
    ):
        self.source, self.dest = source, folder / entry["basename"]
        self.authorize, self.uploaded = authorize, uploaded
        self.expected = expected
        self.cloud_state = None
        self.invalidate_receipt = invalidate_receipt
        self.entry, self.remember = entry, remember
        self.stage, self.history = staging_path, history
        self.allow_publish = allow_publish
        self.manual_refresh = manual_refresh
        self.preserved_confirmation = preserved_confirmation
        self.manual_events = list(manual_events) if manual_events is not None else None

    def clear_stage(self, fd):
        """Remove only the recorded private inode; never scan the shared folder."""
        intent = self.history.get("staging")
        try:
            st = os.stat(self.stage.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            if intent is not None:
                self.history.pop("staging")
                self.remember()
            return
        if (
            intent is None
            or not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.geteuid()
            or st.st_mode & (0o022 if intent.get("displaced") is True else 0o077)
            or st.st_nlink not in (1, 2)
        ):
            raise SyncDenied("private staging file is not host-owned")
        identity = intent.get("identity")
        if identity is None:
            # A reserved, owner-private zero-byte slot may survive creation before
            # inode journaling. No bytes were written without a durable identity.
            # Keep this bounded empty slot; do not unlink or adopt foreign content.
            if st.st_size != 0 or st.st_nlink != 1:
                raise SyncDenied("unbound staging file has content or links")
            return
        if identity != [st.st_dev, st.st_ino]:
            raise SyncDenied("private staging identity changed")
        os.unlink(self.stage.name, dir_fd=fd)
        os.fsync(fd)
        self.history.pop("staging")
        self.remember()

    def check_source(self, fd, body):
        if not self.authorize() or read_file(self.source) != body:
            raise SyncDenied("source/folder changed before publication")
        with directory(self.dest.parent) as current:
            if file_identity(os.fstat(fd)) != file_identity(os.fstat(current)):
                raise SyncDenied("folder changed before publication")

    def recover_exchange(self, fd, private, body):
        intent = self.history.get("staging")
        if intent is None or "refresh_sha256" not in intent:
            return
        manual_refresh = intent.get("manual_refresh") is True
        if manual_refresh:
            if not valid_confirmation(intent.get("preserved_confirmation", 0)):
                raise SyncDenied("invalid preserved confirmation in report exchange")
            if not _valid_manual_events(intent.get("manual_events", [])):
                raise SyncDenied("invalid manual events in report exchange")
        name = intent["basename"]
        [prior] = [e for e in self.history["entries"] if e["basename"] == name]
        incoming = prior | {
            "file_identity": intent["identity"],
            "sha256": intent["refresh_sha256"],
        }
        if target_matches_at(private, self.stage.name, incoming):
            # Before the exchange, or after a completed rollback.
            return
        if not target_matches_at(fd, name, incoming):
            raise SyncDenied("cannot verify interrupted report exchange")

        current = self.entry is prior and self.expected == incoming["sha256"]
        retained = target_matches_at(private, self.stage.name, prior)
        if current and retained:
            try:
                self.check_source(fd, body)
            except (OSError, ValueError, KeyError, TypeError):
                self.restore_exchange(fd, private, name, incoming)
                raise
            os.fsync(fd)
            os.fsync(private)
            if not (
                target_matches_at(fd, name, incoming)
                and target_matches_at(private, self.stage.name, prior)
            ):
                raise SyncDenied("report exchange lost its verified files")
            old = prior.copy()
            self.history["staging"] = {
                "basename": name,
                "identity": old["file_identity"],
                "displaced": True,
            }
            prior.update(
                sha256=incoming["sha256"],
                file_identity=incoming["file_identity"],
                status="pending",
                holdings_refreshed=True,
            )
            if manual_refresh:
                prior["manual_refreshed"] = True
                if "preserved_confirmation" in intent:
                    prior["preserved_confirmation"] = intent["preserved_confirmation"]
            else:
                prior.pop("manual_refreshed", None)
                prior.pop("preserved_confirmation", None)
            if manual_refresh and "manual_events" in intent:
                prior["manual_events"] = list(intent["manual_events"])
            else:
                prior.pop("manual_events", None)
            try:
                self.remember()
            except Exception:
                # Preserve the displaced bytes if the durable ledger update
                # failed or its outcome is uncertain.
                self.history["staging"] = intent
                prior.update(old)
                for field in (
                    "holdings_refreshed", "manual_refreshed", "preserved_confirmation",
                    "manual_events",
                ):
                    if field not in old:
                        prior.pop(field, None)
                raise
            return

        # The exchange retains even a racing foreign inode. Restore it rather
        # than accepting it as the previous delivery or deleting it.
        self.restore_exchange(fd, private, name, incoming)
        if not retained:
            raise SyncDenied("destination changed during report exchange")

    def restore_exchange(self, fd, private, name, incoming):
        displaced = named_identity(private, self.stage.name)
        if (
            not target_matches_at(fd, name, incoming)
            or named_identity(private, self.stage.name) != displaced
        ):
            raise SyncDenied("cannot restore interrupted report exchange")
        exchange_files(private, self.stage.name, fd, name)
        os.fsync(fd)
        os.fsync(private)
        if (
            named_identity(fd, name) != displaced
            or not target_matches_at(private, self.stage.name, incoming)
        ):
            raise SyncDenied("destination changed during exchange recovery")

    def check_refresh_target(self, fd):
        status = target_status_at(fd, self.dest.name, self.entry)
        if status == "matched":
            return
        if status == "dataless" and target_confirmed_cold(self.dest.parent, self.entry):
            raise CloudDatalessError("existing cloud report is dataless")
        raise SyncDenied("cannot prove current report destination")

    def publish(self, fd, private, body, refresh):
        self.history["staging"] = {"basename": self.entry["basename"]}
        self.remember()  # reserve the controlled private slot before creation
        try:
            handle = os.open(
                self.stage.name,
                os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=private,
            )
        except FileExistsError:
            handle = os.open(
                self.stage.name,
                os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=private,
            )
        with os.fdopen(handle, "wb") as stream:
            st = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_nlink != 1
                or st.st_uid != os.geteuid()
                or st.st_mode & 0o077
                or st.st_size != 0
            ):
                raise SyncDenied("reserved staging slot is not empty/private")
            identity = file_identity(st)
            intent = self.history["staging"]
            intent["identity"] = identity
            if not refresh:
                self.entry["file_identity"] = identity
            self.remember()  # durable inode before writing any report bytes
            os.fsync(private)
            try:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
                self.check_source(fd, body)
                if named_identity(private, self.stage.name) != identity:
                    raise SyncDenied("staging file changed before publication")
                if refresh:
                    if not self.manual_refresh:
                        self.check_refresh_target(fd)
                        self.invalidate_receipt()
                    intent["refresh_sha256"] = self.expected
                    if self.manual_refresh:
                        intent["manual_refresh"] = True
                        if self.manual_events is not None:
                            intent["manual_events"] = list(self.manual_events)
                        if self.preserved_confirmation is not None:
                            intent["preserved_confirmation"] = (
                                self.preserved_confirmation
                            )
                    self.remember()
                    if self.manual_refresh:
                        # Persist the old confirmation before revoking the old receipt.
                        self.check_refresh_target(fd)
                        self.invalidate_receipt()
                    self.check_source(fd, body)
                    if not target_matches_at(fd, self.dest.name, self.entry):
                        raise SyncDenied("cannot prove current report destination")
                    exchange_files(private, self.stage.name, fd, self.dest.name)
                    self.recover_exchange(fd, private, body)
                else:
                    os.link(
                        self.stage.name,
                        self.dest.name,
                        src_dir_fd=private,
                        dst_dir_fd=fd,
                        follow_symlinks=False,
                    )
                    os.fsync(fd)
            finally:
                current = self.history["staging"]
                if "refresh_sha256" not in current or target_matches_at(
                    private,
                    self.stage.name,
                    {"file_identity": identity, "sha256": self.expected},
                ):
                    self.clear_stage(private)

    def copy_verified(self):
        if not self.authorize():
            raise SyncDenied("folder identity/permission denied")
        body = read_file(self.source)
        if hashlib.sha256(body).hexdigest() != self.expected:
            raise ValueError("report changed after verification")
        if self.allow_publish:
            self.copy_current_delivery(body)
        elif self.expected != self.entry["sha256"]:
            raise SyncDenied("retained report delivery bytes changed")
        if (
            not (
                target_matches(self.dest.parent, self.entry)
                or target_confirmed_cold(self.dest.parent, self.entry)
            )
            or read_file(self.source) != body
            or not self.authorize()
        ):
            raise SyncDenied("host destination identity/bytes changed")
        return self.expected

    def copy_current_delivery(self, body):
        with directory(self.dest.parent) as fd, directory(self.stage.parent) as private:
            owner = os.fstat(private)
            if (
                owner.st_uid != os.geteuid()
                or owner.st_mode & 0o022
                or owner.st_dev != os.fstat(fd).st_dev
            ):
                raise SyncDenied(
                    "private staging must be owner-controlled on target volume"
                )
            self.recover_exchange(fd, private, body)
            self.clear_stage(private)
            refresh = self.expected != self.entry["sha256"]
            if refresh:
                self.check_refresh_target(fd)
                self.publish(fd, private, body, refresh=True)
            else:
                try:
                    os.stat(self.dest.name, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    if self.entry["status"] != "reserved":
                        raise SyncDenied("published host file is missing") from None
                    self.publish(fd, private, body, refresh=False)

    def upload(self, digest):
        self.cloud_state = None
        started_hot = target_matches(self.dest.parent, self.entry)
        if started_hot:
            if not self.uploaded(self.dest):
                return False
            try:
                current = hashlib.sha256(read_file(self.dest)).hexdigest()
            except OSError as error:
                if error.errno != errno.EDEADLK:
                    raise SyncDenied("current host destination changed") from error
            else:
                if current != digest:
                    raise SyncDenied("current host destination changed")
                if self.authorize() and target_matches(self.dest.parent, self.entry):
                    return True
        if (
            self.entry["sha256"] != digest
            or not target_confirmed_cold(self.dest.parent, self.entry)
            or not self.authorize()
        ):
            raise SyncDenied("current host destination changed")
        if started_hot:
            raise CloudDatalessError("existing cloud report is dataless")
        self.cloud_state = "dataless"
        return True


def receipt_destination(home, day, launch, receipt):
    """Resolve a current host receipt for native retirement without guessing a name."""
    from trend_v3.paper_authority import read_json

    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("invalid report date")
    root = home / ".local/share/trend-animals"
    folder = home / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
    state = home / ".config/trend-animals/daily-state"
    if read_json(state / f"{day}.upload.json") != receipt:
        raise SyncDenied("host receipt changed")
    identity = folder_identity(folder)
    from daily_support import sync_allowed

    if not sync_allowed(identity, None, day, launch):
        raise SyncDenied("fresh folder permission denied")
    history = delivery_history(home, day, launch, identity)
    revision = latest_revision_name(root, day)
    entry = current_delivery(history, revision)
    expected_release = delivery_release(
        folder, entry, active_release=PIN, active_launch=launch,
    )
    _, digest, latest = latest_report(root, day, release=expected_release)
    if (
        receipt.get("day") != day
        or latest != revision
        or receipt.get("uploaded") is not True
        or receipt.get("bytes_verified") is not True
        or receipt.get("source") != "host Foundation"
        or receipt.get("revision") != latest
        or receipt.get("sha256") != digest
        or stable_identity(receipt.get("identity", {})) != stable_identity(identity)
    ):
        raise SyncDenied("current host delivery receipt mismatch")
    if "basename" not in receipt:
        raise SyncDenied("legacy receipt has no original target file identity")
    name = receipt["basename"]
    delivery_number(day, name)
    if (
        entry is None
        or entry["basename"] != name
        or entry["status"] != "uploaded"
        or entry["sha256"] != digest
        or entry["source_sha256"] != receipt.get("source_sha256")
        or not entry["release"] == expected_release == receipt.get("release")
        or receipt.get("launch") != delivery_origin_launch(entry, launch)
        or receipt.get("path") != str(folder / name)
        or not (target_matches(folder, entry) or target_confirmed_cold(folder, entry))
        or read_json(state / f"{day}.upload.json") != receipt
    ):
        raise SyncDenied("current host destination changed")
    return folder / name


def sync_report(home, day, revision, proof, launch):
    """Sandbox reader: never copy on unavailable metadata or execute host work."""
    from trend_v3.paper_authority import read_json

    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("invalid report date")
    root = home / ".local/share/trend-animals"
    folder = home / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
    receipt_path = home / ".config/trend-animals/daily-state" / f"{day}.upload.json"
    receipt = read_json(receipt_path)
    current = metadata(folder)
    if (
        current.get("safe") is not True
        or current.get("icloud") is not True
        or current.get("shared") is False
        or current.get("permission") not in (None, "read-write")
        or current.get("role") not in (None, "unknown", "participant")
    ):
        raise SyncDenied("current folder explicitly denied/changed")
    with directory(folder) as fd:
        st = os.fstat(fd)
        identity = dict(
            path=str(folder),
            device=st.st_dev,
            inode=st.st_ino,
            owner=current.get("owner"),
            role=current.get("role"),
        )
        anchor = read_json(receipt_path.with_name(f"{day}.deliveries.json"))["identity"]
        for key, missing in (("owner", (None, "")), ("role", (None, "unknown"))):
            if identity[key] in missing:
                identity[key] = anchor[key]
        if not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
            raise SyncDenied("folder access denied")
    history = delivery_history(home, day, launch, identity)
    samples = {}

    def sample(folder, entry):
        name = entry["basename"]
        if name not in samples:
            samples[name] = verified_cloud_target(folder, entry)
        return samples[name]

    def target_verified(folder, entry):
        return sample(folder, entry)[0] in ("matched", "dataless")

    previous = previous_delivery(folder, history, target_verified=target_verified)
    pending = dict(
        bytes_verified=False,
        uploaded=False,
        path=previous,
        last_confirmed_path=previous,
        other_device_receipt="UNVERIFIED",
        source="trusted host receipt",
        status="pending",
    )
    try:
        selected = latest_revision_name(root, day)
        entry = current_delivery(history, selected)
    except (OSError, ValueError, KeyError, TypeError):
        return pending
    if entry is not None and sample(folder, entry)[0] == "conflict":
        raise SyncDenied("current delivery changed")
    try:
        expected_release = delivery_release(
            folder, entry, active_release=PIN, active_launch=launch,
            target_verified=target_verified,
        )
        _, digest, latest = latest_report(root, day, release=expected_release)
    except (OSError, ValueError, KeyError, TypeError):
        return pending
    if selected != latest:
        return pending
    if revision != latest:
        raise ValueError("requested revision is stale")
    entry_launch = delivery_origin_launch(entry, launch)
    stamp = receipt.get("timestamp", 0)
    verified_at = (
        receipt.get("verified_at", stamp)
        if expected_release != PIN or entry_launch != launch else stamp
    )
    if (
        receipt.get("day") != day
        or receipt.get("launch") != entry_launch
        or receipt.get("revision") != latest
        or receipt.get("sha256") != digest
        or receipt.get("uploaded") is not True
        or type(stamp) not in (int, float)
        or type(verified_at) not in (int, float)
        or not stamp <= verified_at
        or not 0 <= time.time() - verified_at
    ):
        return pending
    name = receipt.get("basename")
    delivery_number(day, name)
    if entry is None or entry["basename"] != name:
        raise SyncDenied("unrecognized current host delivery")
    info = json.loads(
        read_file(
            root / "reports/_evidence" / day / latest / "report-verification.json"
        )
    )
    if (
        entry["status"] != "uploaded"
        or entry["sha256"] != digest
        or entry["revision"] != latest
        or not entry["release"] == expected_release == info["source"]["commit"]
        or entry["source_sha256"] != info["report_sha256"]
        or receipt.get("source_sha256") != entry["source_sha256"]
        or receipt.get("release") != entry["release"]
        or receipt.get("bytes_verified") is not True
        or receipt.get("source") != "host Foundation"
        or any(
            entry.get(key) != info[key]
            for key in ("projection_sha256", "selection_sha256", "fees_sha256")
        )
        or stable_identity(receipt["identity"]) != history["identity"]
        or receipt.get("path") != str(folder / name)
    ):
        raise SyncDenied("current delivery changed")
    target, snapshot = sample(folder, entry)
    cold = target == "dataless"
    if not cold:
        if time.time() - verified_at > 300:
            return pending
        if target != "matched":
            raise SyncDenied("current delivery changed")
    if read_json(receipt_path) != receipt:
        return pending | {"path": None, "last_confirmed_path": None}
    try:
        with directory(folder) as fd:
            if (
                file_identity(os.fstat(fd)) != [identity["device"], identity["inode"]]
                or target_snapshot(os.stat(name, dir_fd=fd, follow_symlinks=False))
                != snapshot
            ):
                raise SyncDenied("current delivery changed")
    except OSError as error:
        raise SyncDenied("current delivery changed") from error
    result = dict(
        bytes_verified=not cold,
        uploaded=True,
        sha256=digest,
        revision=latest,
        path=str(folder / name),
        basename=name,
        last_confirmed_path=str(folder / name),
        other_device_receipt="UNVERIFIED",
        source="trusted host receipt",
    )
    if cold:
        result["cloud_state"] = "dataless"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--day", required=True)
    parser.add_argument("--revision", default="v01")
    parser.add_argument("--launch", required=True)
    parser.add_argument(
        "--proof", required=True, help="exact immutable original launch JSON, or null"
    )
    args = parser.parse_args()
    try:
        result = sync_report(
            Path.home(), args.day, args.revision, json.loads(args.proof), args.launch
        )
    except (OSError, ValueError, ConnectionError, subprocess.SubprocessError):
        print(json.dumps({"status": "sync pending", "market_queries": 0}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0 if result["uploaded"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
