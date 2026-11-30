"""Fixed private sync helper; install in config, outside daily workspace/add-dir."""

import argparse
import hashlib
import json
import math
import os
import re
import stat
import subprocess
import time
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from daily_paper import display_digest, source_digest
from daily_release import PIN
from daily_support import SyncDenied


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


def verified_report(root, day, revision):
    if date.fromisoformat(day).isoformat() != day or not __import__("re").fullmatch(
        r"v[0-9]{2,}", revision
    ):
        raise ValueError("invalid date/revision")
    report = root / "reports" / f"{day}.html"
    body = read_file(report)
    digest = hashlib.sha256(body).hexdigest()
    evidence = root / "reports/_evidence" / day / revision
    verification = json.loads(read_file(evidence / "report-verification.json"))
    original_digest = source_digest(root, day, revision, verification, body)
    if (
        verification.get("report_date") != day
        or verification.get("revision") != revision
        or verification.get("status") != "reader_verified"
        or verification.get("source", {}).get("commit") != PIN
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
    display_digest(root, day, revision, verification, body)
    return report, digest


def latest_report(root, day):
    evidence = root / "reports/_evidence" / day
    revisions = [
        p.name
        for p in evidence.iterdir()
        if __import__("re").fullmatch(r"v[0-9]{2,}", p.name)
    ]
    if not revisions:
        raise ValueError("no verified revision")
    revision = max(revisions, key=lambda r: int(r[1:]))
    pointer = evidence / "latest-revision.json"
    if pointer.exists():
        current = json.loads(read_file(pointer))
        if current.get("report_date") != day or current.get("revision") != revision:
            raise ValueError("latest revision pointer not current")
    report, digest = verified_report(root, day, revision)
    return report, digest, revision


IDENTITY_KEYS = ("path", "device", "inode", "owner", "role")


def stable_identity(value):
    return {key: value[key] for key in IDENTITY_KEYS}


def delivery_name(day, number):
    return f"{day}.html" if number == 1 else f"{day}-v{number}.html"


def delivery_number(day, name):
    if name == f"{day}.html":
        return 1
    match = re.fullmatch(re.escape(day) + r"-v([2-9]|[1-9][0-9]+)\.html", name or "")
    if not match:
        raise ValueError("invalid host delivery basename")
    return int(match[1])


def delivery_history(home, day, launch, identity):
    from trend_v3.paper_authority import read_json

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
    if (
        history.get("schema") != 1
        or history.get("day") != day
        or history.get("launch") != launch
        or history.get("identity") != stable_identity(identity)
        or not isinstance(history.get("entries"), list)
    ):
        raise SyncDenied("host delivery history scope changed")
    names = set()
    for entry in history["entries"]:
        if not isinstance(entry, dict):
            raise ValueError("invalid host delivery entry")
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
        if not re.fullmatch(r"v[0-9]{2,}", entry.get("revision", "")) or entry.get(
            "status"
        ) not in ("reserved", "pending", "uploaded"):
            raise ValueError("invalid host delivery state")
    return history


def save_history(home, history):
    from daily_lifecycle import atomic_json

    path = (
        home / ".config/trend-animals/daily-state" / f"{history['day']}.deliveries.json"
    )
    atomic_json(path, history)
    with directory(path.parent) as fd:
        os.fsync(fd)


def target_matches(folder, entry):
    try:
        with directory(folder) as fd:
            handle = os.open(
                entry["basename"],
                os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                dir_fd=fd,
            )
            with os.fdopen(handle, "rb") as stream:
                st = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(st.st_mode)
                    or st.st_nlink != 1
                    or st.st_uid != os.geteuid()
                    or st.st_mode & 0o022
                    or entry.get("file_identity") != [st.st_dev, st.st_ino]
                ):
                    return False
                digest = hashlib.sha256(stream.read()).hexdigest()
                current = os.stat(entry["basename"], dir_fd=fd, follow_symlinks=False)
                return digest == entry["sha256"] and (st.st_dev, st.st_ino) == (
                    current.st_dev,
                    current.st_ino,
                )
    except (OSError, ValueError):
        return False


def previous_delivery(folder, history):
    entries = list(reversed(history["entries"]))
    confirmed = history.get("last_confirmed")
    entries.sort(key=lambda entry: entry["basename"] != confirmed)
    for entry in entries:
        if entry["status"] == "uploaded" and target_matches(folder, entry):
            return str(folder / entry["basename"])
    return None


def legacy_delivery(home, root, folder, history):
    """Only an authentic successful host receipt can seed legacy ownership."""
    from trend_v3.paper_authority import latest_report as frozen_report
    from trend_v3.paper_authority import read_json

    if history["entries"]:
        return
    path = home / ".config/trend-animals/daily-state" / f"{history['day']}.upload.json"
    try:
        old = read_json(path)
        if (
            old.get("day") != history["day"]
            or old.get("launch") != history["launch"]
            or old.get("uploaded") is not True
            or old.get("bytes_verified") is not True
            or "basename" in old
            or "path" in old
            or old.get("source") != "host Foundation"
            or stable_identity(old.get("identity", {})) != history["identity"]
        ):
            return
        revision = old["revision"]
        if not re.fullmatch(r"v[0-9]{2,}", revision):
            return
        info = read_json(
            root
            / "reports/_evidence"
            / history["day"]
            / revision
            / "report-verification.json"
        )
        release = info["source"]["commit"]
        frozen_report(
            root, history["day"], release, frozen_revision=revision, source_only=True
        )
        if (
            old.get("source_sha256", old.get("sha256")) != info["report_sha256"]
            or old.get("release", release) != release
        ):
            return
        stamp = old.get("timestamp")
        if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp < 0:
            return
        name = delivery_name(history["day"], 1)
        with directory(folder) as fd:
            body = read_at(fd, name)
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if hashlib.sha256(body).hexdigest() != old.get("sha256"):
            return
        history["entries"].append(
            dict(
                basename=name,
                revision=revision,
                release=release,
                source_sha256=info["report_sha256"],
                sha256=old["sha256"],
                file_identity=[st.st_dev, st.st_ino],
                origin="host Foundation",
                status="uploaded",
                timestamp=old["timestamp"],
                confirmed_at=old["timestamp"],
            )
        )
        history["entries"][-1].update(
            {
                key: info[key]
                for key in ("projection_sha256", "selection_sha256", "fees_sha256")
            }
        )
        history["last_confirmed"] = name
        save_history(home, history)
    except (OSError, ValueError, KeyError, TypeError):
        return


def reserve_delivery(home, folder, history, binding):
    for entry in reversed(history["entries"]):
        if all(entry.get(key) == value for key, value in binding.items()):
            return entry
    number = (
        max(
            (
                delivery_number(history["day"], e["basename"])
                for e in history["entries"]
            ),
            default=0,
        )
        + 1
    )
    with directory(folder) as fd:
        while True:
            name = delivery_name(history["day"], number)
            try:
                os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                break
            number += 1
    entry = dict(binding, basename=name, origin="host Foundation", status="reserved")
    history["entries"].append(entry)
    save_history(home, history)
    return entry


class VersionedCopy:
    """Publish a complete file with an atomic no-clobber link, never replace."""

    def __init__(self, source, folder, authorize, uploaded, entry, remember):
        self.source, self.dest = source, folder / entry["basename"]
        self.authorize, self.uploaded = authorize, uploaded
        self.expected = entry["sha256"]
        self.entry, self.remember = entry, remember

    def copy_verified(self):
        if not self.authorize():
            raise SyncDenied("folder identity/permission denied")
        body = read_file(self.source)
        if hashlib.sha256(body).hexdigest() != self.expected:
            raise ValueError("report changed after verification")
        with directory(self.dest.parent) as fd:
            temporary = self.entry.get("temporary")
            if temporary is not None:
                if not re.fullmatch(r"\.trend-sync-[0-9a-f]{32}", temporary):
                    raise ValueError("invalid host temporary basename")
                try:
                    st = os.stat(temporary, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    pass
                else:
                    if [st.st_dev, st.st_ino] != self.entry.get("file_identity"):
                        raise SyncDenied("temporary file identity changed")
                    os.unlink(temporary, dir_fd=fd)
            try:
                os.stat(self.dest.name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                if self.entry["status"] != "reserved":
                    raise SyncDenied("published host file is missing") from None
                temporary = ".trend-sync-" + uuid.uuid4().hex
                handle = os.open(
                    temporary,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=fd,
                )
                try:
                    with os.fdopen(handle, "wb") as stream:
                        stream.write(body)
                        stream.flush()
                        os.fsync(stream.fileno())
                        st = os.fstat(stream.fileno())
                        self.entry.update(
                            file_identity=[st.st_dev, st.st_ino], temporary=temporary
                        )
                        self.remember()
                    if not self.authorize() or read_file(self.source) != body:
                        raise SyncDenied("source/folder changed before publication")
                    with directory(self.dest.parent) as current:
                        a, b = os.fstat(fd), os.fstat(current)
                        if (a.st_dev, a.st_ino) != (b.st_dev, b.st_ino):
                            raise SyncDenied("folder changed before publication")
                    os.link(
                        temporary,
                        self.dest.name,
                        src_dir_fd=fd,
                        dst_dir_fd=fd,
                        follow_symlinks=False,
                    )
                    os.fsync(fd)
                finally:
                    os.unlink(temporary, dir_fd=fd)
        if (
            not target_matches(self.dest.parent, self.entry)
            or read_file(self.source) != body
            or not self.authorize()
        ):
            raise SyncDenied("host destination identity/bytes changed")
        return self.expected

    def upload(self, digest):
        return (
            target_matches(self.dest.parent, self.entry)
            and self.uploaded(self.dest)
            and hashlib.sha256(read_file(self.dest)).hexdigest() == digest
            and self.authorize()
            and target_matches(self.dest.parent, self.entry)
        )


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
    _, digest, latest = latest_report(root, day)
    if (
        receipt.get("day") != day
        or receipt.get("launch") != launch
        or receipt.get("uploaded") is not True
        or receipt.get("bytes_verified") is not True
        or receipt.get("source") != "host Foundation"
        or receipt.get("revision") != latest
        or receipt.get("sha256") != digest
        or stable_identity(receipt.get("identity", {})) != stable_identity(identity)
    ):
        raise SyncDenied("current host delivery receipt mismatch")
    if "basename" not in receipt:
        # Backward-compatible successful legacy host receipt only.
        path = folder / f"{day}.html"
        if "path" in receipt or hashlib.sha256(read_file(path)).hexdigest() != digest:
            raise SyncDenied("legacy destination changed")
        return path
    history = delivery_history(home, day, launch, identity)
    name = receipt["basename"]
    delivery_number(day, name)
    matches = [entry for entry in history["entries"] if entry["basename"] == name]
    if (
        len(matches) != 1
        or matches[0]["status"] != "uploaded"
        or matches[0]["revision"] != latest
        or matches[0]["sha256"] != digest
        or matches[0]["source_sha256"] != receipt.get("source_sha256")
        or matches[0]["release"] != receipt.get("release")
        or receipt.get("path") != str(folder / name)
        or not target_matches(folder, matches[0])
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
    previous = previous_delivery(folder, history)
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
        _, digest, latest = latest_report(root, day)
    except (OSError, ValueError, KeyError, TypeError):
        return pending
    if revision != latest:
        raise ValueError("requested revision is stale")
    if (
        receipt.get("day") != day
        or receipt.get("launch") != launch
        or receipt.get("revision") != latest
        or receipt.get("sha256") != digest
        or receipt.get("uploaded") is not True
        or not 0 <= time.time() - receipt.get("timestamp", 0) <= 300
    ):
        return pending
    name = receipt.get("basename")
    delivery_number(day, name)
    matches = [e for e in history["entries"] if e["basename"] == name]
    if len(matches) != 1:
        raise SyncDenied("unrecognized host delivery")
    entry = matches[0]
    info = json.loads(
        read_file(
            root / "reports/_evidence" / day / latest / "report-verification.json"
        )
    )
    if (
        entry["status"] != "uploaded"
        or entry["sha256"] != digest
        or entry["revision"] != latest
        or entry["release"] != PIN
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
        or not target_matches(folder, entry)
    ):
        raise SyncDenied("current delivery changed")
    return dict(
        bytes_verified=True,
        uploaded=True,
        sha256=digest,
        revision=latest,
        path=str(folder / name),
        basename=name,
        last_confirmed_path=str(folder / name),
        other_device_receipt="UNVERIFIED",
        source="trusted host receipt",
    )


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
