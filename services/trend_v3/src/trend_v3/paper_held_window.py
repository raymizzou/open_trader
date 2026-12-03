"""Bind early held-only observations to their original scheduled report window."""

from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

from .paper_authority import (
    SESSION_ID,
    original_prompt,
    private_bytes,
    scheduled_launch,
    strict_json,
)
from .paper_evidence import TAIPEI, day

WINDOW_FILE = "held-exit-window.json"


def verified_window(
    document, report_day, revision, release, *, current=True, root=None
):
    launch = document["launch"]
    stamp = day(report_day)
    start = datetime.fromtimestamp(launch["created_ms"] / 1000, TAIPEI)
    if (
        document.get("schema") != "trend-v3-held-window/v1"
        or document.get("report_date") != report_day
        or document.get("source_revision") != revision
        or document.get("source_release") != release
        or launch.get("day") != report_day
        or launch.get("name") != f"trend507-{report_day}"
        or start.date() not in {stamp - timedelta(days=1), stamp}
        or (root is not None and launch.get("root") != str(root))
    ):
        raise ValueError("held report window is unverified")
    if current:
        session = document.get("session")
        if (
            root is None
            or not SESSION_ID.fullmatch(session or "")
            or scheduled_launch(Path.home(), root, report_day) != launch
            or not original_prompt(
                Path.home(), session, root, launch["launch"], report_day
            )
        ):
            raise ValueError("held report launch or original session changed")
    return start


def frozen_window(directory, projection):
    ref = projection.get("collection", {}).get("held_window")
    if not ref:
        return None
    raw = private_bytes(directory / WINDOW_FILE)
    if sha256(raw).hexdigest() != ref["sha256"]:
        raise ValueError("held window bytes changed")
    return verified_window(
        strict_json(raw),
        projection["date"],
        ref["source_revision"],
        ref["source_release"],
        current=False,
    )
