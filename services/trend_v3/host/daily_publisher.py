"""Publish one report day from its latest committed capture."""

import ast
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from trend_v3.daily_class_store import DailyJsonMissingError, read_capture_watermark
from trend_v3.market_calendars import builtin_applicability
from trend_v3.paper_authority import (
    HEX_DIGEST,
    HEX_SHA,
    REVISION,
    private_bytes,
    read_json,
    require_private_dir,
    scheduled_launch,
)
from trend_v3.paper_evidence import TAIPEI, instant
from trend_v3.paper_evidence import day as valid_day
from trend_v3.paper_report import atomic_private

PRIVATE_PIN = "PRIVATE_ENTRY_PIN"
PUBLISH_TIMEOUT = 20
STALE_STAGING_AGE = timedelta(minutes=10)
FAILURE_ALERT_AGE = timedelta(minutes=10)


class PublicationBlocked(ValueError):
    """The formal entry cannot safely recover the current publication."""


def installed_constant(home, name):
    path = home / ".config/trend-animals/daily_release.py"
    try:
        [value] = [
            ast.literal_eval(node.value)
            for node in ast.parse(private_bytes(path)).body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == name
                for target in node.targets
            )
        ]
        if isinstance(value, str) and HEX_SHA.fullmatch(value):
            return value
    except (SyntaxError, ValueError, TypeError):
        pass
    raise ValueError(f"installed {name} is unverified")


def _state_path(home, day):
    return home / ".config/trend-animals/daily-state" / f"{day}.publisher.json"


def _state(home, day):
    try:
        body = read_json(_state_path(home, day))
        if (
            body["schema_version"] == 1
            and body["report_date"] == day
            and (
                body["processed_watermark"] is None
                or HEX_DIGEST.fullmatch(body["processed_watermark"])
            )
            and all(
                isinstance(body[key], dict)
                for key in (
                    "calendar",
                    "coverage",
                    "revision",
                    "display",
                    "icloud",
                    "attempt",
                )
            )
        ):
            return body
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        pass
    return {
        "schema_version": 1,
        "report_date": day,
        "processed_watermark": None,
        "calendar": {},
        "coverage": {},
        "revision": {},
        "display": {},
        "icloud": {},
        "attempt": {},
    }


def _save(home, day, state):
    path = _state_path(home, day)
    require_private_dir(path.parent)
    atomic_private(path, json.dumps(state, ensure_ascii=False, sort_keys=True).encode())


def clean_stale_staging(reports, now):
    cutoff = (now - STALE_STAGING_AGE).timestamp()
    try:
        if reports.resolve() != reports:
            return
        for path in reports.glob(".publisher-*"):
            try:
                info = path.lstat()
                if stat.S_ISDIR(info.st_mode) and info.st_mtime < cutoff:
                    shutil.rmtree(path)
            except OSError:
                continue
    except OSError:
        pass


def _calendar(day, cached, now, cutoff):
    source = builtin_applicability(day)
    targets = {key: date for key, date in source["targets"].items() if date}
    proofs = {key: source["target_evidence"][key] for key in targets}
    retained = cached.get("target_evidence", {})
    if (
        cached.get("targets") == targets
        and isinstance(retained, dict)
        and all(
            isinstance(proof, dict)
            and (acquired := instant(proof.get("acquired_at")))
            and acquired <= cutoff
            for proof in retained.values()
        )
        and {
            key: {
                field: value for field, value in proof.items() if field != "acquired_at"
            }
            for key, proof in retained.items()
        }
        == proofs
    ):
        return cached
    if now > cutoff:
        return {}
    return {
        "targets": targets,
        "target_evidence": {
            key: proof | {"acquired_at": now.isoformat()}
            for key, proof in proofs.items()
        },
    }


def _previous(index):
    try:
        pointer = read_json(index / "latest-revision.json")
    except FileNotFoundError:
        return None
    revision = pointer["revision"]
    if pointer["report_date"] != index.name or not REVISION.fullmatch(revision):
        raise ValueError("invalid current revision pointer")
    return revision


def _build(service, reports, evidence, stage, **kwargs):
    skill = service / ".agents/skills/trend-v3-daily-report"
    sys.path.insert(0, str(skill))
    try:
        from trend_v3 import report_inputs

        return report_inputs.build_report_inputs(reports, evidence, stage, **kwargs)
    finally:
        sys.path.remove(str(skill))


def _collection_facts(edition, watermark):
    projection = read_json(edition / "reader-projection.json")
    collection = projection["collection"]
    groups = collection["parent_board"]["groups"]
    pending = collection["pending_classes"]
    return {
        "board": [
            [group["name"], group.get("row_date")]
            for group in sorted(groups, key=lambda row: row["name"])
        ],
        "completed": watermark["completed_classes"],
        "verified": sorted(
            [direction, group["name"]]
            for direction in ("long", "short")
            for group in projection[direction]
            if group["name"] not in pending
        ),
        "targets": collection["targets"],
    }


def _publish(entry, service, root, edition, pin, source_pin, timeout, corrects):
    cmd = [
        sys.executable,
        str(entry),
        "--service-dir",
        str(service),
        "publish-report",
        str(root),
        str(edition),
        "--release",
        pin,
        "--source-release",
        source_pin,
    ]
    if corrects:
        cmd.extend(("--corrects", corrects))
    if (edition / "component-observations.json").is_file():
        cmd.extend(("--visual", "component-observations.json"))
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        error = result.stderr.strip()
        if "report day is locked" in error:
            return None
        if any(
            message in error
            for message in (
                "pending report publication lost its predecessor",
                "pending report publication no longer matches the current reader",
                "pending publication has different capture evidence",
            )
        ):
            raise PublicationBlocked("formal publication recovery is unverified")
        raise ValueError("formal publication failed")
    receipt = json.loads(result.stdout)
    if (
        receipt["report_date"] != edition.parent.name
        or receipt["source"]["commit"] != pin
        or not REVISION.fullmatch(receipt["revision"])
    ):
        raise ValueError("formal publication result is unverified")
    return receipt["revision"]


def publish_day(home, day, now, *, pin, service, deadline=None, owner=None):
    """Attempt one day. Missing legacy inputs can still use the existing sync."""
    if not valid_day(day) or now.utcoffset() is None:
        raise ValueError("publication needs a report day and zoned start")
    if deadline is None:
        deadline = monotonic() + PUBLISH_TIMEOUT
    now = now.astimezone(TAIPEI)
    root = home / ".local/share/trend-animals"
    reports = root / "reports"
    evidence = reports / "_evidence"
    index = evidence / day
    state = _state(home, day)
    journal = index / "publication-pending.json"
    pending = os.path.lexists(journal)
    if state["revision"].get("status") == "blocked" and pending:
        return {"status": "blocked", "reason": state["revision"]["reason"]}
    try:
        if installed_constant(home, "PIN") != pin:
            raise ValueError("host release was superseded")
        watermark = read_capture_watermark(reports, evidence, day)
    except (DailyJsonMissingError, FileNotFoundError):
        if not pending:
            return {"status": "no_capture"}
        return _publication_failure(
            home, day, state, "failed", "pending capture is missing"
        )
    except (OSError, ValueError, KeyError, TypeError) as error:
        return _publication_failure(home, day, state, "failed", str(error))

    watermark_id = hashlib.sha256(
        json.dumps(watermark, sort_keys=True).encode()
    ).hexdigest()
    end = datetime.combine(valid_day(day), time(16), TAIPEI)
    cutoff = min(now, end - timedelta(microseconds=1))
    if (
        observed := instant(watermark.get("updated_at"))
    ) is not None and observed > cutoff:
        return {"status": "awaiting_cutoff"}
    if (
        not watermark["revision"]
        and not watermark.get("committed_pool_files")
        and not pending
    ):
        return {"status": "no_capture"}

    try:
        private_pin = installed_constant(home, PRIVATE_PIN)
        if (
            state["processed_watermark"] == watermark_id
            and not pending
            and state["revision"].get("release") == pin
            and state["revision"].get("private_entry") == private_pin
        ):
            return {"status": "unchanged"}
        entry = (
            home
            / ".config/trend-animals/private-entry-releases"
            / private_pin
            / "generate.py"
        )
        if entry.resolve(strict=True) != entry:
            raise ValueError("formal entry is outside its pinned release")
        if owner is None:
            owner = scheduled_launch(home, root, day)
        launched = datetime.fromtimestamp(owner["created_ms"] / 1000, TAIPEI)
        # A replacement Tab can have opened after today's frozen report window.
        if not end - timedelta(days=1) <= launched <= cutoff:
            raise ValueError("launch is outside the report cutoff")
        previous = _previous(index)
        saved = state["attempt"]
        attempt = {
            "watermark": watermark_id,
            "release": pin,
            "private_entry": private_pin,
        }
        revision = (
            saved["revision"]
            if all(saved.get(key) == value for key, value in attempt.items())
            and REVISION.fullmatch(saved.get("revision") or "")
            else f"v{int(previous[1:]) + 1 if previous else 1:02}"
        )
        calendar = _calendar(day, state["calendar"], now, cutoff)
        state["calendar"] = calendar
        state["attempt"] = attempt | {"revision": revision}
        state["coverage"] = {
            "watermark": watermark_id,
            "completed": watermark["completed_classes"],
            "pending": watermark["pending_classes"],
            "invalidated": watermark["invalidated_classes"],
        }
        # Keep this provenance before calling the only owner of publication recovery.
        _save(home, day, state)
        with TemporaryDirectory(dir=reports, prefix=".publisher-") as temporary:
            edition = _build(
                service,
                reports,
                evidence,
                Path(temporary) / "inputs",
                day=day,
                cutoff=cutoff.isoformat(),
                launch=owner["launch"],
                launched_at=launched.isoformat(),
                revision=revision,
                release=pin,
                source_release=pin,
                calendar=calendar,
            )
            if read_capture_watermark(reports, evidence, day) != watermark:
                return {"status": "capture_changed"}
            if installed_constant(home, "PIN") != pin or (
                installed_constant(home, PRIVATE_PIN) != private_pin
            ):
                return {"status": "release_changed"}
            current = _state(home, day)
            pending = os.path.lexists(journal)
            if (
                current["processed_watermark"] == watermark_id
                and not pending
                and current["revision"].get("release") == pin
                and current["revision"].get("private_entry") == private_pin
            ):
                return {"status": "unchanged"}
            if (
                current["attempt"] != state["attempt"]
                or current["calendar"] != calendar
            ):
                return {"status": "state_changed"}
            facts = _collection_facts(edition, watermark)
            current_revision = current["revision"]
            if (
                not pending
                and current_revision.get("status") == "published"
                and current_revision.get("release") == pin
                and current_revision.get("private_entry") == private_pin
                and current_revision.get("launch") == owner["launch"]
                and current_revision.get("collection_facts") == facts
                and (latest := _previous(index))
                and latest == current_revision.get("version")
            ):
                current["processed_watermark"] = watermark_id
                _save(home, day, current)
                return {"status": "unchanged_facts", "revision": latest}
            corrects = None
            if previous and not pending:
                info = read_json(index / previous / "report-verification.json")
                if instant(info.get("cutoff")) == cutoff:
                    corrects = previous
            timeout = min(PUBLISH_TIMEOUT, deadline - monotonic())
            if timeout <= 0:
                return {"status": "deferred"}
            published = _publish(
                entry,
                service,
                root,
                edition,
                pin,
                pin,
                timeout,
                corrects,
            )
        if not published:
            return {"status": "locked"}
    except subprocess.TimeoutExpired:
        return _publication_failure(
            home, day, state, "failed", "formal publication timed out",
        )
    except PublicationBlocked as error:
        return _publication_failure(home, day, state, "blocked", str(error))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as error:
        return _publication_failure(home, day, state, "failed", str(error))

    state["processed_watermark"] = watermark_id
    state["revision"] = {
        "status": "published",
        "version": published,
        "release": pin,
        "private_entry": private_pin,
        "launch": owner["launch"],
        "processed_at": datetime.now(TAIPEI).isoformat(),
        "collection_facts": facts,
    }
    _save(home, day, state)
    return {"status": "published", "revision": published}


def _publication_failure(home, day, state, status, reason):
    state["revision"] |= {"status": status, "reason": reason}
    _save(home, day, state)
    print(f"{day}: publisher {status}: {reason}", file=sys.stderr)
    return {"status": status, "reason": reason}


def record_delivery(home, day, result):
    if not _state_path(home, day).exists():
        return
    state = _state(home, day)
    state["display"] = {"status": result.get("publisher_display", "unverified")}
    state["icloud"] = {
        "status": "uploaded" if result.get("uploaded") else "pending",
        "reason": result.get("sync_reason") or result.get("status"),
    }
    _save(home, day, state)


def notify_publication_failure(home, day, publication, now, deadline):
    from daily_wechat_probe import DELIVERY_TIMEOUT, send_configured_alert

    status = publication["status"]
    reason = publication.get("reason")
    state = _state(home, day)
    ongoing = state.get("ongoing_failure")
    if status == "failed" and reason:
        if not ongoing or ongoing["reason"] != reason:
            ongoing = {"reason": reason, "since": now.isoformat()}
            state["ongoing_failure"] = ongoing
            _save(home, day, state)
        if now - instant(ongoing["since"]) <= FAILURE_ALERT_AGE:
            return
    elif ongoing:
        del state["ongoing_failure"]
        _save(home, day, state)

    if status not in {"blocked", "failed"} or not reason:
        return
    alerts = state.setdefault("alerts", {})
    previous = alerts.get(reason)
    if previous is not None and previous["status"] != "failed":
        return
    if deadline - monotonic() < DELIVERY_TIMEOUT:
        return
    # A process exit during transport leaves an unknown result and prevents replay.
    alert_state = {"status": "unknown", "attempted_at": now.isoformat()}
    alerts[reason] = alert_state
    _save(home, day, state)
    incident = hashlib.sha256(f"{day}\n{reason}".encode()).hexdigest()
    outcome, error = send_configured_alert(
        home,
        incident,
        {
            "event": "publisher_failure", "kind": status, "day": day,
            "slot": now.astimezone(TAIPEI).strftime("%H:%M"),
            "title": "Trend V3 日报发布停止",
            "message": f"{day} 的日报发布状态为 {status}。详细原因见本机发布状态。",
        },
    )
    alert_state.update(status=outcome, error=error)
    _save(home, day, state)
