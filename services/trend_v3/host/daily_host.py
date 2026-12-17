"""Trusted date-bound display sync and original-tab planning notifications."""

import argparse
import ast
import fcntl
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import daily_release
from daily_handoff import check_handoff
from daily_lifecycle import atomic_json
from daily_paper import acknowledge_manual_display, continuing, refresh_display
from daily_support import SyncDenied, retry_sync, sync_allowed
from daily_sync import (
    LEGACY_RECOVERY_LAUNCH_ID,
    PIN,
    CloudDatalessError,
    LegacyAdoptionError,
    VersionedCopy,
    current_delivery,
    delivery_history,
    delivery_origin_launch,
    delivery_release,
    directory,
    folder_identity,
    latest_report,
    latest_revision_name,
    metadata,
    native_launch_id,
    previous_delivery,
    read_file,
    reserve_delivery,
    retain_legacy_receipt,
    save_history,
    target_confirmed_cold,
    target_matches,
    valid_confirmation,
)

TAIPEI = ZoneInfo("Asia/Taipei")


def installed_release_pin(home):
    path = home / ".config/trend-animals/daily_release.py"
    try:
        source = read_file(path)
    except FileNotFoundError:
        if getattr(daily_release, "__file__", None) is None:
            return None  # The offline host fixtures inject an in-memory release.
        raise ValueError("installed daily release pin is unverified") from None
    try:
        pins = [
            node.value for node in ast.parse(source).body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "PIN"
                    for target in node.targets)
        ]
        [pin] = pins
        value = ast.literal_eval(pin)
        if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value):
            return value
    except (SyntaxError, ValueError):
        pass
    raise ValueError("installed daily release pin is unverified")


def release_superseded(home):
    installed = installed_release_pin(home)
    return installed is not None and installed != PIN


def report_day_edition(verification, day):
    """Identify editions frozen on the report day.

    Old verified reports without a cutoff field keep their existing route.
    A present but invalid cutoff is not a legacy record and fails closed.
    """
    if "cutoff" not in verification:
        return True
    try:
        cutoff = datetime.fromisoformat(verification["cutoff"])
        if cutoff.utcoffset() is None:
            return False
        return cutoff.astimezone(TAIPEI).date().isoformat() == day
    except (TypeError, ValueError):
        return False


def handoff_phase(home, root, owner, verification, at, *, frozen=None):
    """Classify verified facts separately from the current notification window."""
    from trend_v3.paper_approval import (
        wave_allows_class,
        wave_pool_paths,
        wave_readiness,
    )
    from trend_v3.paper_authority import latest_report as paper_report
    from trend_v3.paper_evidence import (
        BRIDGE_MARKETS,
        instant,
        parent_class_entry_gap,
        product_for,
    )
    from trend_v3.paper_exit import retained_exits
    from trend_v3.paper_facts import (
        previous_close_gap,
        retained_bridge,
        verify_member_page_strength,
    )

    day = owner["day"]
    midnight = datetime.fromisoformat(day).replace(tzinfo=TAIPEI)
    next_day = midnight + timedelta(days=1)
    start = midnight - timedelta(hours=8)
    cutoff = instant(verification.get("cutoff"))
    evidence = root / "reports/_evidence"
    readiness = None
    if paths := wave_pool_paths(evidence, day, owner.get("launch")):
        if frozen is None:
            frozen = paper_report(root, day, PIN)
        readiness = wave_readiness(day, frozen, at, paths)
        if not readiness["wave_ready"]:
            return None
    if report_day_edition(verification, day):
        if midnight <= at < next_day and (
            "cutoff" not in verification or cutoff <= at
        ):
            return "execution"
        return None
    if (
        cutoff is None or not start <= cutoff < midnight or cutoff > at
        or not start.timestamp() * 1000 <= owner["created_ms"] <= at.timestamp() * 1000
        or not start <= at < midnight.replace(hour=16)
    ):
        return None
    report, selected, info = paper_report(root, day, PIN) if frozen is None else frozen
    rows = retained_bridge(report, selected, info, evidence, for_paper=True)
    has_opening = (readiness or {}).get("openings_ready", True) and any(
        row["state"] == "qualified"
        and wave_allows_class(readiness, row["group"])
        and product_for(
            row["instrument_type"], BRIDGE_MARKETS.get(row["market"], row["market"]),
        ) != "option"
        and verify_member_page_strength(report, selected, row, evidence)
        and parent_class_entry_gap(report, row) is None
        and previous_close_gap(report, row, evidence, defer_broker_close=True) is None
        for row in rows or ()
    )
    if at < midnight:
        return "planning" if has_opening else None
    if has_opening:
        return "execution"
    if "held_exits" in selected:
        try:
            exits = retained_exits(
                report, selected, info, evidence / day / info["revision"],
            )
        except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError):
            return None
        if any(row.get("state") == "due" for row in exits):
            return "execution"
    return None


def original_confirmation(path, folder, entry, day, launch, stamp):
    try:
        prior = json.loads(read_file(path))
    except (OSError, ValueError):
        return 0
    if (
        not isinstance(prior, dict)
        or prior.get("day") != day
        or prior.get("launch") != launch
        or prior.get("uploaded") is not True
        or prior.get("source") != "host Foundation"
        or prior.get("path") != str(folder / entry["basename"])
        or any(prior.get(key) != entry[key] for key in (
            "basename", "release", "revision", "source_sha256", "sha256",
        ))
    ):
        return 0
    basename = re.escape(day) + r"(?:-v(?:[2-9]|[1-9][0-9]+))?\.html"
    if not re.fullmatch(basename, prior["basename"]):
        return 0
    published = prior.get("timestamp")
    if not (type(published) in (int, float) and 0 <= published <= stamp
            and math.isfinite(published)):
        return 0
    confirmed = entry.get("confirmed_at")
    if type(confirmed) in (int, float) and 0 <= confirmed <= stamp and math.isfinite(
        confirmed,
    ):
        return min(published, confirmed)
    return published


def _staged_manual_refresh(entry, staging):
    return (
        isinstance(staging, dict)
        and staging.get("manual_refresh") is True
        and staging.get("basename") == entry["basename"]
        and "refresh_sha256" in staging
    )


def _recoverable_invalidation_receipt(path, folder, entry, day, launch, staging=None):
    try:
        prior = json.loads(read_file(path))
    except (OSError, ValueError):
        return False
    if (
        not isinstance(prior, dict)
        or prior.get("day") != day
        or prior.get("launch") != launch
        or prior.get("uploaded") is not False
    ):
        return False
    binding = {key: entry[key] for key in (
        "basename", "release", "revision", "source_sha256",
    )}
    digests = (entry["sha256"],)
    if _staged_manual_refresh(entry, staging):
        digests += (staging["refresh_sha256"],)
    marker = prior.get("manual_refresh_exchange")
    if (
        not isinstance(marker, dict)
        or set(marker) != binding.keys() | {"sha256"}
        or any(marker[key] != value for key, value in binding.items())
        or marker["sha256"] not in digests
    ):
        return False
    binding.update(path=str(folder / entry["basename"]), source="host Foundation")
    return (
        all(key not in prior or prior[key] == value for key, value in binding.items())
        and ("sha256" not in prior or prior["sha256"] in digests)
    )


def _preserved_confirmation(entry, staging, stamp):
    if _staged_manual_refresh(entry, staging) and "preserved_confirmation" in staging:
        preserved = staging["preserved_confirmation"]
    elif (
        entry["status"] in ("pending", "uploaded")
        and entry.get("manual_refreshed") is True
    ):
        preserved = entry.get("preserved_confirmation")
    else:
        return 0
    if not valid_confirmation(preserved):
        return 0
    confirmed = entry.get("confirmed_at")
    if valid_confirmation(confirmed):
        preserved = min(preserved, confirmed)
    return min(preserved, stamp)


def revision_belongs_to_launch(root, day, owner, verification, entry):
    from trend_v3.paper_authority import read_json
    from trend_v3.paper_evidence import instant

    launch = owner["launch"]
    if launch == LEGACY_RECOVERY_LAUNCH_ID or launch.startswith("host-recovery-"):
        return False
    if verification["source"]["commit"] != PIN:
        return False
    if entry is not None:
        return (
            entry.get("origin_verified", True) is True
            and entry["release"] == PIN
            and delivery_origin_launch(entry, launch) == launch
        )
    cutoff = instant(verification.get("cutoff"))
    if cutoff is None or cutoff.timestamp() * 1000 < owner["created_ms"]:
        return False
    evidence = root / "reports/_evidence" / day / verification["revision"]
    for name in ("held-exit-window.json", "visual-session.json"):
        try:
            document = read_json(evidence / name)
        except FileNotFoundError:
            continue
        if name == "held-exit-window.json":
            if document["launch"]["launch"] != launch:
                return False
        elif "launch" in document and document["launch"] != launch:
            return False
    return True


def check_local_handoff(
    home, root, state, day, launch, clock, upload, *,
    manual_only, live_entry, refresh_revision,
):
    from trend_v3 import paper_authority
    from trend_v3.paper_store import handoff_plan_conflict

    paper_authority.require_private_dir(state)
    owner = paper_authority.scheduled_launch(home, root, day)
    if owner["launch"] != launch or release_superseded(home):
        return
    scope = {"date": day, "owner": owner["tab"], "id": owner.get("session")}
    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
    corrupt = handoff_plan_conflict(database, scope) == "corrupt_paper_plan"
    frozen = paper_authority.latest_report(root, day, PIN, source_only=corrupt)
    verification = frozen[2]
    revision = verification["revision"]
    try:
        history = paper_authority.read_json(state / f"{day}.deliveries.json")
    except FileNotFoundError:
        entry = None
    else:
        if (history["day"], history["launch"]) != (day, launch):
            return
        entry = current_delivery(history, revision)
    if not revision_belongs_to_launch(root, day, owner, verification, entry):
        return

    def authorize():
        return (
            not release_superseded(home)
            and paper_authority.scheduled_launch(home, root, day) == owner
            and paper_authority.latest_report(root, day, PIN, source_only=corrupt)[2]
            == verification
        )

    if not authorize():
        return
    stamp = clock()
    binding = paper_authority.handoff_identity(day, launch, verification)
    if not corrupt:
        atomic_json(state / f"{day}.local-authority.json", binding | {
            "fees_sha256": verification["fees_sha256"], "verified_at": stamp,
        })
    if not manual_only:
        phase = handoff_phase(
            home, root, owner, verification, datetime.fromtimestamp(stamp, TAIPEI),
            frozen=frozen,
        )
        if phase is not None:
            refreshed = (
                refresh_revision == revision
                or (entry or {}).get("holdings_refreshed") is True
                or (
                    live_entry is not None and live_entry["revision"] == revision
                    and live_entry.get("holdings_refreshed") is True
                )
            )
            check_handoff(
                home, root, owner, upload, verification, authorize,
                local_context={
                    field: binding[field]
                    for field in ("day", "revision", "source_sha256")
                },
                wake=not corrupt and not refreshed,
                phase=phase,
                clock=clock,
            )


def preserve_historical_upload(path, day):
    from trend_v3.paper_authority import read_json

    try:
        receipt = read_json(path)
    except (FileNotFoundError, ValueError):
        return False
    except OSError:
        # An unavailable receipt may still hold the only confirmation evidence.
        return True
    return (
        receipt.get("day") == day
        and receipt.get("launch") in (f"host-recovery-{day}", LEGACY_RECOVERY_LAUNCH_ID)
        and receipt.get("uploaded") is True
        and receipt.get("bytes_verified") is True
        and receipt.get("source") == "host Foundation"
        and isinstance(receipt.get("path"), str)
        and Path(receipt["path"]).is_absolute()
        and valid_confirmation(receipt.get("timestamp"))
    )


def pending_manual_display(root, verification, digest, entry):
    from hashlib import sha256

    from trend_v3.manual_trade import read_snapshot
    from trend_v3.paper_authority import read_json
    from trend_v3.paper_evidence import instant
    from trend_v3.paper_report import verified_display

    day, revision = verification["report_date"], verification["revision"]
    path = root / "reports/_evidence" / day / revision / "paper-display.json"
    try:
        manifest = read_json(path)
        as_of = instant(manifest.get("as_of"))
        events = manifest.get("manual_events") or []
        if (
            not as_of or not events
            or manifest.get("manual_snapshot", {}).get("state") != "verified"
        ):
            return False
        verified = verified_display(root, verification, manifest=manifest)
        if sha256(verified).hexdigest() != digest:
            return False
        delivery = read_snapshot(root, day, as_of, delivery=True)["delivery"]
        covered = set(entry.get("manual_events", ()))
        delivered = (day, revision, entry["sha256"])
        return any(
            event not in covered and (
                delivery[event]["state"] == "pending"
                or tuple(delivery[event].get(key) for key in (
                    "report_day", "revision", "digest",
                )) != delivered
            )
            for event in events
        )
    except (KeyError, OSError, TypeError, ValueError, sqlite3.Error):
        return False


def host_sync_once(home, day, launch, now=None, *, manual_only=False):
    from trend_v3.paper_authority import read_json
    from trend_v3.paper_store import handoff_plan_conflict

    # Validate date before constructing any path.
    if datetime.fromisoformat(day).date().isoformat() != day:
        raise ValueError("invalid date")
    if release_superseded(home):
        raise SyncDenied("host release was superseded")
    root = home / ".local/share/trend-animals"
    state = home / ".config/trend-animals/daily-state"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (state / f"{day}.sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if release_superseded(home):
            raise SyncDenied("host release was superseded")
        try:
            record = read_json(state / f"{day}.launch.json")
        except FileNotFoundError:
            record = None
        if record is not None and record.get("launch") != launch:
            raise SyncDenied("stale host launch caller")
        retain_legacy_receipt(home, day, launch)
        folder = existing = staging = entry = None
        refresh_revision = None
        result = None
        entry_launch = launch
        upload_path = state / f"{day}.upload.json"
        try:
            if not (root / "reports" / f"{day}.html").is_file():
                raise ValueError("daily report is unavailable")
            folder = home / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
            identity = folder_identity(folder)
            if not sync_allowed(identity, None, day, launch):
                raise SyncDenied("fresh host share identity/permission denied")
            keys = ("path", "device", "inode", "owner", "role")
            pinned = state / f"{day}.share.json"
            anchor = (record or {}).get("cloud_identity")
            if pinned.exists():
                anchor = json.loads(read_file(pinned))
            if anchor and any(identity.get(k) != anchor.get(k) for k in keys):
                raise SyncDenied("approved share identity changed")
            if not pinned.exists():
                atomic_json(pinned, {k: identity[k] for k in keys})

            history = delivery_history(home, day, launch, identity, adopt_legacy=True)
            staging = history.get("staging")
            at = (
                datetime.fromtimestamp(now, TAIPEI)
                if manual_only and now is not None else None
            )
            rev_name = latest_revision_name(root, day)
            existing = current_delivery(history, rev_name)
            entry_launch = delivery_origin_launch(existing, launch)
            expected_release = delivery_release(
                folder, existing, active_release=PIN, active_launch=launch,
                staging=staging, allow_staged_manual=manual_only,
            )
            is_current = expected_release == PIN and entry_launch == launch
            allow_manual_refresh = False
            manifest = None
            if is_current:
                try:
                    manifest = refresh_display(root, day, at)
                except (KeyError, TypeError, ValueError):
                    database = root / "reports/_evidence/.paper-entry/state.sqlite3"
                    scope = {
                        "date": day, "owner": (record or {}).get("tab"),
                        "id": (record or {}).get("session"),
                    }
                    if handoff_plan_conflict(database, scope) != "corrupt_paper_plan":
                        raise
                    # Only the independently verified reader can be published.
                    # The handoff records the corrupt plan without waking execution.
            elif manual_only and existing is not None and entry_launch == launch:
                staged_manual = _staged_manual_refresh(existing, staging)
                recovery_digest = (
                    staging["refresh_sha256"] if staged_manual else existing["sha256"]
                )
                delivery_copy = staging if staged_manual else existing

                def persist_legacy_coverage(verified_events):
                    if "manual_events" not in existing:
                        existing["manual_events"] = list(verified_events)
                        save_history(home, history)

                manifest = refresh_display(
                    root, day, at, release=expected_release,
                    require_pending_manual=True,
                    delivered_digest=recovery_digest,
                    delivered_events=delivery_copy.get("manual_events"),
                    on_legacy_coverage=(
                        persist_legacy_coverage
                        if not staged_manual and "manual_events" not in existing
                        else None
                    ),
                )
                recovering_manual = (
                    (existing["status"] == "pending"
                     and existing.get("manual_refreshed") is True)
                    or staged_manual
                )
                if manifest is not None:
                    display_digest = manifest.get("display_sha256")
                    if manifest.get("already_confirmed") is True:
                        allow_manual_refresh = (
                            recovering_manual and display_digest == recovery_digest
                        )
                    else:
                        allow_manual_refresh = (
                            recovering_manual or display_digest != existing["sha256"]
                        )
            source, digest, revision = latest_report(
                root, day, release=expected_release,
            )
            if revision != rev_name:
                raise SyncDenied("report revision changed during verification")
            if existing is not None and digest != existing["sha256"]:
                refresh_revision = revision
            manifest_matches = manifest is not None and (
                manifest.get("revision"), manifest.get("display_sha256")
            ) == (revision, digest)
            if allow_manual_refresh and not manifest_matches:
                raise SyncDenied("manual display changed before publication")
            can_publish = is_current or allow_manual_refresh

            def authorize():
                current = folder_identity(folder)
                return (
                    sync_allowed(current, None, day, launch)
                    and all(
                        current.get(k) == identity[k]
                        for k in ("path", "device", "inode", "owner", "role")
                    )
                    and latest_report(root, day, release=expected_release)[1:]
                    == (digest, revision)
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
            if not can_publish and refresh_revision is not None:
                if (
                    not manual_only and entry_launch == launch
                    and target_confirmed_cold(folder, existing)
                    and pending_manual_display(root, verification, digest, existing)
                ):
                    raise CloudDatalessError("existing cloud report is dataless")
                raise SyncDenied("retained report delivery bytes changed")
            origin_verified = True
            if existing is None and is_current and native_launch_id(launch):
                from trend_v3.paper_authority import scheduled_launch

                try:
                    owner = scheduled_launch(home, root, day)
                    origin_verified = revision_belongs_to_launch(
                        root, day, owner, verification, None,
                    )
                except (KeyError, OSError, TypeError, ValueError):
                    origin_verified = False
                if (record or {}).get("prior_launches") and not origin_verified:
                    raise SyncDenied("report revision ownership is unverified")
            binding = dict(
                revision=revision,
                release=expected_release,
                source_sha256=verification["report_sha256"],
                sha256=digest,
            )
            binding.update(
                {
                    key: verification[key]
                    for key in ("projection_sha256", "selection_sha256", "fees_sha256")
                }
            )
            if not origin_verified:
                # Legacy cloud delivery can proceed without minting local authority.
                binding["origin_verified"] = False
            entry = reserve_delivery(home, folder, history, binding)
            was_recoverable_manual = (
                not is_current
                and entry_launch == launch
                and entry["status"] in ("pending", "uploaded")
                and entry.get("manual_refreshed") is True
                and "preserved_confirmation" in entry
            )
            exchange_binding = None
            if allow_manual_refresh or was_recoverable_manual:
                exchange_binding = {
                    "basename": entry["basename"],
                    "revision": revision,
                    "release": expected_release,
                    "source_sha256": verification["report_sha256"],
                    "sha256": digest,
                }

            def invalidate_receipt():
                invalidation = dict(day=day, launch=launch, uploaded=False)
                if allow_manual_refresh:
                    invalidation["manual_refresh_exchange"] = exchange_binding
                atomic_json(upload_path, invalidation)
                with directory(state) as fd:
                    os.fsync(fd)

            prior_stamp = saved_preserved = 0
            if allow_manual_refresh or was_recoverable_manual:
                stamp_check = time.time() if now is None else now
                if allow_manual_refresh:
                    prior_stamp = original_confirmation(
                        upload_path, folder, entry, day, entry_launch, stamp_check,
                    )
                    if prior_stamp == 0 and _recoverable_invalidation_receipt(
                        upload_path, folder, entry, day, entry_launch, staging,
                    ):
                        prior_stamp = _preserved_confirmation(
                            entry, staging, stamp_check,
                        )
                elif _recoverable_invalidation_receipt(
                    upload_path, folder, entry, day, entry_launch,
                ):
                    saved_preserved = _preserved_confirmation(entry, None, stamp_check)
            copier = VersionedCopy(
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
                allow_publish=can_publish,
                manual_refresh=allow_manual_refresh,
                preserved_confirmation=(
                    prior_stamp if allow_manual_refresh else None
                ),
                manual_events=(
                    manifest.get("manual_events") if allow_manual_refresh else None
                ),
            )
            result = retry_sync(copier, sleep=time.sleep)
            stamp = time.time() if now is None else now
            if not authorize():
                raise SyncDenied("report/share/destination changed after upload check")
            if copier.cloud_state == "dataless":
                if (
                    entry["sha256"] != digest
                    or not target_confirmed_cold(folder, entry)
                ):
                    raise SyncDenied(
                        "report/share/destination changed after upload check"
                    )
                entry["verified_at"] = stamp
                save_history(home, history)
                atomic_json(state / f"{day}.host-status.json", dict(
                    status="uploaded", day=day, launch=launch, timestamp=stamp,
                    cloud_state="dataless",
                ))
                result.update(
                    bytes_verified=False, uploaded=True, cloud_state="dataless",
                    day=day, launch=entry_launch, revision=revision,
                    release=expected_release, basename=entry["basename"],
                    path=str(folder / entry["basename"]),
                    last_confirmed_path=str(folder / entry["basename"]),
                    source_sha256=verification["report_sha256"], identity=identity,
                    timestamp=entry.get("timestamp", 0), verified_at=stamp,
                    source="host Foundation", other_device_receipt="UNVERIFIED",
                )
                if manual_only:
                    result["manual_delivery"] = "pending"
                return result
            if not target_matches(folder, entry):
                if (
                    entry["sha256"] == digest
                    and target_confirmed_cold(folder, entry)
                ):
                    raise CloudDatalessError("existing cloud report is dataless")
                raise SyncDenied("report/share/destination changed after upload check")
            if result["uploaded"]:
                entry["status"] = "uploaded"
                if manifest_matches:
                    entry["manual_events"] = list(manifest.get("manual_events", ()))
                elif is_current and manifest is None:
                    entry["manual_events"] = []
                history["last_confirmed"] = entry["basename"]
                if is_current:
                    entry["confirmed_at"] = stamp
            elif entry["status"] != "uploaded":
                entry["status"] = "pending"
            if is_current:
                entry["timestamp"] = stamp
                receipt_stamp = stamp
            else:
                receipt_stamp = (
                    min(prior_stamp, stamp) if allow_manual_refresh
                    else original_confirmation(
                        upload_path, folder, entry, day, entry_launch, stamp,
                    )
                )
                if (
                    not allow_manual_refresh
                    and receipt_stamp == 0
                    and was_recoverable_manual
                ):
                    receipt_stamp = min(saved_preserved, stamp)
                entry["verified_at"] = result["verified_at"] = stamp
                if allow_manual_refresh or was_recoverable_manual:
                    # Persist the resolved authority until the new receipt is durable.
                    entry["preserved_confirmation"] = receipt_stamp
            save_history(home, history)
            result.update(
                release=expected_release,
                basename=entry["basename"],
                path=str(folder / entry["basename"]),
                last_confirmed_path=previous_delivery(folder, history),
                source_sha256=verification["report_sha256"],
                day=day,
                launch=entry_launch,
                revision=revision,
                identity=identity,
                timestamp=receipt_stamp,
                source="host Foundation",
                other_device_receipt="UNVERIFIED",
            )
            if exchange_binding is not None and not result["uploaded"]:
                result["manual_refresh_exchange"] = exchange_binding
            atomic_json(upload_path, result)
            if result["uploaded"] and "preserved_confirmation" in entry:
                with directory(state) as fd:
                    os.fsync(fd)
                entry.pop("preserved_confirmation")
                save_history(home, history)
            atomic_json(
                state / f"{day}.host-status.json",
                dict(
                    status="uploaded" if result["uploaded"] else "pending",
                    day=day,
                    launch=launch,
                    timestamp=stamp,
                ),
            )
            if result["uploaded"]:
                if not manifest_matches:
                    if manual_only:
                        result["manual_delivery"] = "pending"
                else:
                    try:
                        acknowledge_manual_display(
                            root, day, revision, digest, entry["basename"], manifest,
                        )
                    except (OSError, ValueError, sqlite3.Error):
                        result["manual_delivery"] = "pending"
            return result
        except Exception as error:
            stamp = time.time() if now is None else now
            preserve_invalidation = (
                folder is not None
                and existing is not None
                and entry_launch == launch
                and (
                    _staged_manual_refresh(existing, staging)
                    or (
                        existing.get("manual_refreshed") is True
                        and (
                            existing["status"] == "pending"
                            or (
                                existing["status"] == "uploaded"
                                and "preserved_confirmation" in existing
                            )
                        )
                    )
                )
                and _recoverable_invalidation_receipt(
                    upload_path, folder, existing, day, entry_launch, staging,
                )
            )
            preserve_legacy = isinstance(error, LegacyAdoptionError) and (
                preserve_historical_upload(upload_path, day)
            )
            if (
                not isinstance(error, CloudDatalessError)
                and not preserve_invalidation and not preserve_legacy
            ):
                atomic_json(
                    upload_path,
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
            result = dict(day=day, launch=launch, uploaded=False)
            raise
        finally:
            clock = time.time if now is None else (lambda: now)
            try:
                check_local_handoff(
                    home, root, state, day, launch, clock, result,
                    manual_only=manual_only, live_entry=entry,
                    refresh_revision=refresh_revision,
                )
            except (
                KeyError, OSError, TypeError, ValueError, sqlite3.Error,
                subprocess.SubprocessError,
            ):
                # Native notification and upload have independent outcomes.
                pass


def sync_manual_delivery(home, now):
    """Use existing current-day sync authority with planning notifications disabled."""
    day = now.astimezone(TAIPEI).date().isoformat()
    root = home / ".local/share/trend-animals"
    if not (root / "reports" / f"{day}.html").is_file():
        return {"day": day, "uploaded": False, "status": "awaiting first report"}
    launch_path = home / ".config/trend-animals/daily-state" / f"{day}.launch.json"
    try:
        launch = json.loads(read_file(launch_path))["launch"]
    except FileNotFoundError:
        launch = "host-recovery-" + day
    return host_sync_once(home, day, launch, now.timestamp(), manual_only=True)


def companion(home, day, launch, window=86400, interval=60):
    installed_release_pin(home)
    state = home / ".config/trend-animals/daily-state"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = home / ".local/share/trend-animals"
    receipt = state / f"{day}.companion.json"
    with (state / f"{day}.host.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "already running"
        deadline = time.monotonic() + window
        while time.monotonic() < deadline:
            if release_superseded(home):
                break
            launch_path = state / f"{day}.launch.json"
            try:
                candidate = json.loads(read_file(launch_path))["launch"]
            except FileNotFoundError:
                candidate = launch
            try:
                host_sync_once(home, day, candidate)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pass
            if release_superseded(home):
                break
            launch = candidate
            # Copy the last terminal update before stopping after midnight.
            # The original report identity and launch remain fixed.
            release = companion_release(home, root, day, launch)
            if not continuing(root, day, datetime.now(TAIPEI), release=release):
                break
            atomic_json(
                receipt,
                dict(
                    day=day,
                    launch=launch,
                    pid=os.getpid(),
                    release=PIN,
                    status="waiting",
                    next_check=time.time() + interval,
                    deadline=deadline,
                ),
            )
            time.sleep(min(interval, max(0, deadline - time.monotonic())))
        if release_superseded(home):
            try:
                previous = json.loads(read_file(receipt))
            except FileNotFoundError:
                previous = {"pid": os.getpid()}
            except (OSError, ValueError):
                return "stopped"
            if (
                not isinstance(previous, dict) or previous.get("pid") != os.getpid()
                or previous.get("release", PIN) != PIN
            ):
                return "stopped"
        atomic_json(receipt, dict(
            day=day, launch=launch, pid=os.getpid(), release=PIN, status="stopped",
            timestamp=time.time(),
        ))
    return "stopped"


def companion_release(home, root, day, launch):
    from trend_v3.paper_authority import HEX_SHA, read_json

    try:
        revision = latest_revision_name(root, day)
        history = read_json(
            home / ".config/trend-animals/daily-state" / f"{day}.deliveries.json"
        )
        if (history["day"], history["launch"]) == (day, launch):
            entry = current_delivery(history, revision)
            if entry is not None and HEX_SHA.fullmatch(entry["release"]):
                return entry["release"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return PIN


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


def boot_sync(home, now):
    """Recover today's delivery and a receipt-owned next-day evening edition.

    Each report keeps its existing day lock/history. Failure on either day does
    not prevent reconciliation of the other. Discovery never starts a report.
    """
    from trend_v3.paper_authority import scheduled_launch

    root = home / ".local/share/trend-animals"
    days = [now.date()]
    if now.hour >= 16:
        tomorrow = now.date() + timedelta(days=1)
        try:
            owner = scheduled_launch(home, root, tomorrow.isoformat())
            opened = datetime.fromtimestamp(owner["created_ms"] / 1000, TAIPEI)
            if (
                now.replace(hour=16, minute=0, second=0, microsecond=0) <= opened <= now
                and (root / "reports" / f"{tomorrow.isoformat()}.html").is_file()
            ):
                days.append(tomorrow)
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            pass
    results = []
    current_code = 1
    for candidate in days:
        day = candidate.isoformat()
        try:
            if release_superseded(home):
                raise ValueError("host release was superseded")
            try:
                launch = scheduled_launch(home, root, day)["launch"]
            except FileNotFoundError:
                # Preserve today's existing legacy host-recovery route. Future
                # discovery always requires its own trusted receipt above.
                if candidate != now.date():
                    raise
                launch = "host-recovery-" + day
            result = host_sync_once(home, day, launch)
            if candidate == now.date():
                current_code = 0 if result["uploaded"] else 2
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            result = dict(day=day, status="sync pending")
        results.append(result)
    return results, current_code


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
    parser.add_argument("--manual-delivery", action="store_true")
    args = parser.parse_args()
    now = datetime.now(TAIPEI)
    if args.manual_delivery:
        if args.day or args.launch or args.once or args.boot:
            parser.error("--manual-delivery only uses the current host report")
        try:
            result = sync_manual_delivery(home, now)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            result = dict(
                day=now.date().isoformat(), uploaded=False, status="sync pending",
            )
        print(json.dumps(result, sort_keys=True))
        confirmed = result["uploaded"] and result.get("manual_delivery") != "pending"
        return 0 if confirmed else 2
    if args.boot and not args.once and args.day is None and args.launch is None:
        results, code = boot_sync(home, now)
        current = results[0]
        if len(results) > 1:
            current = current | {"additional_deliveries": results[1:]}
        print(json.dumps(current, sort_keys=True))
        return code
    day = args.day or now.date().isoformat()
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
