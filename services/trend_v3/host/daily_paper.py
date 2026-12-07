"""Trusted sync adapter. No broker, approvals, planning, or order submission."""

import hashlib
import sys
from datetime import UTC, datetime

from daily_release import PIN, SERVICE_ROOT

# SERVICE_ROOT is installed from a verified immutable release, never request data.
sys.path.insert(0, str(SERVICE_ROOT / "src"))
from trend_v3.manual_trade import confirm_delivery  # noqa: E402
from trend_v3.paper_authority import latest_report  # noqa: E402
from trend_v3.paper_report import (  # noqa: E402
    manual_snapshot,
    pending_until,
    refresh_report,
    verified_display,
)


def source_digest(root, day, revision, verification, body, *, release=None):
    release = PIN if release is None else release
    if (
        verification.get("source", {}).get("commit") != release
        or verification.get("report_date") != day
        or verification.get("revision") != revision
    ):
        raise ValueError("paper source release/date/revision mismatch")
    digest = hashlib.sha256(body).hexdigest()
    if digest != verification.get("report_sha256"):
        if verified_display(root, verification) != body:
            raise ValueError("paper display does not match durable state")
    return verification["report_sha256"]


def display_digest(root, day, revision, verification, body, *, release=None):
    release = PIN if release is None else release
    # Also verify all original frozen artifacts and latest pointer through the
    # same authority used by the scheduled paper entry, independent of digest claims.
    info = latest_report(root, day, release)[2]
    if info != verification or info["revision"] != revision:
        raise ValueError("paper display verification changed")
    source_digest(root, day, revision, verification, body, release=release)


def refresh_display(root, day, at=None, *, release=None):
    return refresh_report(
        root, day, PIN if release is None else release,
        at if at is not None else datetime.now(UTC),
        trusted_manual=True,
    )


def has_manual_snapshot(root, day, at=None):
    snapshot = manual_snapshot(
        root, day, at if at is not None else datetime.now(UTC), universal=True,
    )
    return (
        isinstance(snapshot, dict)
        and snapshot.get("state") == "verified"
        and bool(snapshot.get("event_ids"))
    )


def acknowledge_manual_display(root, day, revision, digest, basename, manifest):
    if (
        manifest and manifest.get("revision") == revision
        and manifest.get("display_sha256") == digest
    ):
        confirm_delivery(
            root, manifest.get("manual_events", ()), day, revision, digest, basename,
        )



def continuing(root, day, now, *, release=None):
    from datetime import date, timedelta
    from zoneinfo import ZoneInfo

    today = now.astimezone(ZoneInfo("Asia/Taipei")).date()

    report_day = date.fromisoformat(day)
    if report_day == today:
        return True
    if report_day != today - timedelta(days=1):
        return False
    closes = pending_until(root, day, PIN if release is None else release)
    return closes is not None and now < closes
