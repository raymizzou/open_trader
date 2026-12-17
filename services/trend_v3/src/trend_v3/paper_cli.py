"""Plan paper entries in the original scheduled Trend V3 report tab."""

import argparse
import fcntl
import math
import os
import re
import sqlite3
import stat
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic
from time import sleep as sleep_lock
from time import sleep as sleep_open

from .binance_demo_probe import CredentialError, ProbeSecurityError, validate_proxy_url
from .paper_authority import (
    PAPER_INPUT_SIZE_ERROR,
    TRANSCRIPT_LINE_SIZE_ERROR,
    TRANSCRIPT_SIZE_ERROR,
    delivery_card,
    handoff_identity,
    latest_report,
    message_text,
    plan_display,
    plan_was_delivered,
    read_json,
    release_pin,
    require_private_dir,
    scheduled_launch,
    scheduled_scope,
    session_records,
    transcript_replies,
)
from .paper_binance import BinanceDemoBroker, binance_route, validate_futures_demo_url
from .paper_broker import CompositePaperBroker, futu_route
from .paper_entry import (
    CRYPTO_DISPATCH_SLACK,
    LATE_DISPATCH_SLACK,
    OPEN_DISPATCH_SLACK,
    OPEN_WAKE_SLACK,
    PaperEntry,
    encode,
    late_deadline,
)
from .paper_evidence import TAIPEI, instant, quantity_decimal
from .paper_exit import (
    EXIT_ACTIONS,
    danger_authorization,
    matches_frozen_exit,
    retained_exits,
)
from .paper_facts import (
    late_execution_terms,
    produce,
    retained_bridge,
    retained_opening_strengths_verified,
)
from .paper_futu import BrokerUnavailable, FutuPaperBroker
from .paper_public import WAVE_REASON, WAVE_WAITING
from .paper_report import prepare_report_evidence, refresh_report
from .paper_store import (
    day_owner_lock,
    handoff_plan,
    handoff_plan_snapshot,
    readonly_store,
)


def utc_now():
    return datetime.now(UTC)


def settings(home):
    path = home / ".config/trend-v3/paper-entry/settings.json"
    config = {}
    if path.exists():
        config = read_json(path)
        if config.get("environment") != "SIMULATE":
            raise ValueError("paper broker configuration must be explicitly SIMULATE")
    if "host" not in config:
        config["host"] = os.getenv("OPEN_TRADER_FUTU_HOST", "127.0.0.1")
    if "port" not in config:
        config["port"] = int(os.getenv("OPEN_TRADER_FUTU_PORT", "11111"))
    return config


def build_broker(home, config, *, clock=utc_now):
    binance_cfg = config.get("binance")
    if binance_cfg is None:
        return FutuPaperBroker(config, clock=clock)
    if not isinstance(binance_cfg, dict):
        raise ValueError("invalid binance paper configuration")
    enabled = binance_cfg.get("enabled", True)
    if type(enabled) is not bool:
        raise ValueError("invalid binance paper configuration")
    if not enabled:
        return FutuPaperBroker(config, clock=clock)
    if "api_key" in binance_cfg or "api_secret" in binance_cfg:
        raise ValueError(
            "binance credentials must be stored in a separate private file"
        )
    if binance_cfg.get("environment") != "SIMULATE":
        raise ValueError("paper broker configuration must be explicitly SIMULATE")
    raw_accounts = config.get("accounts", {})
    if not isinstance(raw_accounts, dict):
        raise ValueError("invalid futu paper configuration")
    try:
        for key, validate in (
            ("base_url", validate_futures_demo_url), ("proxy_url", validate_proxy_url),
        ):
            if key in binance_cfg:
                url = binance_cfg[key]
                if not isinstance(url, str) or not url:
                    raise ValueError("invalid binance paper configuration")
                validate(url)
    except (ProbeSecurityError, TypeError) as error:
        raise ValueError("invalid binance paper configuration") from error

    options = dict(binance_cfg)
    if options.get("credentials_path") is None and options.get("use_env") is not True:
        options["credentials_path"] = (
            home / ".config/trend-v3/paper-entry/binance-demo.json"
        )
    path = options.get("credentials_path")
    if isinstance(path, str) and path.startswith("~"):
        options["credentials_path"] = Path(path).expanduser()
    try:
        binance = BinanceDemoBroker(options, clock=clock)
    except ValueError as error:
        # The broker redacts constructor errors. Its suppressed context still
        # distinguishes file access and permissions from unsafe configuration.
        failure = error.__context__
        if (
            options.get("credentials_path") is not None
            and isinstance(failure, CredentialError)
            and (
                isinstance(failure.__context__, OSError)
                or str(failure) == (
                    "Credentials require an owned, private 0600 regular file"
                )
            )
        ):
            return FutuPaperBroker(config, clock=clock)
        raise
    try:
        accounts = {
            name: account for name, account in raw_accounts.items()
            if not isinstance(account, dict) or account.get("category") != "crypto"
        }
        routes = [binance_route(binance)]
        if not raw_accounts or accounts:
            futu_config = config | {"accounts": accounts} if raw_accounts else config
            routes.insert(0, futu_route(FutuPaperBroker(futu_config, clock=clock)))
        return CompositePaperBroker(routes)
    except Exception:
        binance.close()
        raise


def emit(value):
    print(encode(value), flush=True)


def public_plan(plan):
    public_fields = (
        "item",
        "code",
        "direction",
        "signal",
        "quantity",
        "reference_price",
        "notional",
        "currency",
        "order_type",
        "opens_at",
        "timezone",
        "session_date",
    )
    perpetual_fields = (
        "product", "contract_type", "leverage", "closes_at", "step_size",
    )
    result = {
        "id": plan["id"],
        "date": plan["date"],
        "report_version": plan["report_version"],
        "lines": [
            {field: row[field] for field in public_fields}
            | {
                field: row[field]
                for field in ("action", "sellable", "exit_kind", "position_quantity")
                if field in row
            }
            | (
                {field: row[field] for field in perpetual_fields}
                if row.get("contract_type") == "PERPETUAL" else {}
            )
            for row in plan["lines"]
        ],
        "skipped": [
            {
                field: row[field]
                for field in ("code", "reason", "direction", "seat")
                if field in row
            }
            for row in plan["skipped"]
        ],
    }
    if "manual" in plan:
        result["manual"] = [
            {
                k: row[k]
                for k in (
                    "task_id",
                    "code",
                    "direction",
                    "currency",
                    "state",
                    "missing",
                )
            }
            for row in plan["manual"]
        ]
    if "held_exits" in plan:
        result["held_exits"] = [
            {field: val for field, val in row.items() if field != "position"}
            for row in plan["held_exits"]
        ]
    result["display"] = plan_display(plan)
    if "observations" in plan:
        result["observations"] = plan["observations"]
    if not plan["lines"]:
        reasons = {row["reason"] for row in plan["skipped"]}
        if any(row["state"] == "pending" for row in plan.get("held_exits", ())):
            execution = "evidence_incomplete"
        elif reasons <= {"verified_no_signal"}:
            execution = "verified_no_candidates"
        elif any(
            reason.endswith(("_unverified", "_unavailable", "_conflict"))
            for reason in reasons
        ):
            execution = "evidence_incomplete"
        else:
            execution = "no_actionable_candidates"
        return result | {"execution": execution}
    return result | {
        "execution": "awaiting_scheduled_tab_approval",
        "delivery": delivery_card(plan),
        "approve_all": "确认全部",
        "withdraw_all": f"模拟撤回 {plan['id']} 全部",
    }


class OfflineBroker:
    """Read the same frozen artifacts without connecting to a broker."""

    environment = "SIMULATE"

    def planning_quote(self, *_args, **_kwargs):
        raise BrokerUnavailable("offline quote unavailable")


def _verify_planning_edition(latest, initial):
    keys = ("revision", "source", "projection_sha256", "selection_sha256")
    if any(latest[2][key] != initial[2][key] for key in keys):
        raise ValueError("daily report revision changed during planning")


def plan_report(
    service,
    artifacts,
    evidence_dir,
    now,
    *,
    clock=None,
    was_delivered=None,
    readiness=None,
    expand_wave=False,
    verify_current=False,
):
    def lookup(at):
        report, selection, info = artifacts
        report, facts = produce(
            report,
            selection,
            info,
            evidence_dir,
            service.broker,
            at,
            allow_late=service.session["kind"] == "scheduled",
        )
        if "held_exits" in selection and service.session["kind"] == "scheduled":
            from .paper_approval import _inspection_exits

            facts["held_exits"] = _inspection_exits(
                artifacts, evidence_dir / info["report_date"]
            )
            facts["report_context"] = {
                "release": info["source"]["commit"],
                "cutoff": info["cutoff"],
            }
        if readiness is not None:
            from .paper_approval import limit_wave_candidates

            report = limit_wave_candidates(report, facts, readiness)
        return report, facts

    if expand_wave or verify_current or readiness is not None:
        from .paper_approval import (
            _wave_openings_unlocked,
            wave_allows_line,
            wave_pool_paths,
            wave_readiness,
        )

        def live_wave(at):
            if clock:
                at = max(at, clock())
            latest = latest_report(
                evidence_dir.parents[1], service.session["date"],
                artifacts[2]["source"]["commit"], source_only=True,
            )
            _verify_planning_edition(latest, artifacts)
            paths = wave_pool_paths(
                evidence_dir, service.session["date"], service.session["launch"],
            )
            if not paths and readiness is None:
                return None
            live = wave_readiness(service.session["date"], latest, at, paths)
            if not paths or not live["wave_ready"]:
                raise ValueError(WAVE_WAITING)
            return live

        def check_wave_lines(plan, live):
            if live is not None and any(
                not wave_allows_line(live, artifacts[0], line) for line in plan["lines"]
            ):
                raise ValueError(WAVE_WAITING)

        @contextmanager
        def guard(at, proposed):
            live = live_wave(at)
            if live == readiness:
                check_wave_lines(proposed, live)
            yield live == readiness

        def expansion_needed(current):
            return _wave_openings_unlocked(current, artifacts[0], readiness)

        info = artifacts[2]
        digest = sha256(
            (info["projection_sha256"] + info["selection_sha256"]).encode()
        ).hexdigest()
        edition = (int(info["revision"][1:]), digest)

        def current_saved_plan():
            with readonly_store(service.database) as store:
                if store is not None:
                    store.row_factory = sqlite3.Row
                    saved, inherited = service._planning_base(store)
                    if saved is not None and not inherited:
                        if (saved["revision"], saved["report_hash"]) != edition:
                            raise ValueError(
                                "daily report revision changed during planning"
                            )
                        return saved
            raise ValueError("daily report plan changed during planning")

        for attempt in range(2):
            plan = service.expand_plan(
                lookup, now=clock() if clock else now, was_delivered=was_delivered,
                edition=edition, commit_guard=guard,
                expansion_needed=(
                    expansion_needed if expand_wave and readiness is not None else None
                ),
                expand_wave=expand_wave,
            )
            live = live_wave(now)
            matches_edition = plan is not None and (
                plan["revision"], plan["report_hash"]
            ) == edition
            if not matches_edition:
                if live != readiness and readiness is not None:
                    readiness = live
                    continue
                raise ValueError("matching host planning notice is unavailable")
            check_wave_lines(plan, live)
            saved = current_saved_plan()
            replaced = saved["id"] != plan["id"]
            if replaced:
                plan = saved
                live = live_wave(now)
                check_wave_lines(plan, live)
            if current_saved_plan()["id"] != plan["id"]:
                raise ValueError("daily report plan changed during planning")
            if (
                attempt == 0 and live is not None
                and (replaced or (readiness is not None and live != readiness))
                and _wave_openings_unlocked(plan, artifacts[0], live)
            ):
                readiness = live
                expand_wave = True
                continue
            return public_plan(plan)
        raise ValueError(WAVE_WAITING)
    report, facts = lookup(now)
    return public_plan(
        service.plan(
            report, facts, now=clock() if clock else now, was_delivered=was_delivered,
        )
    )


def rehearse(args):
    root = args.root.resolve(strict=True)
    artifacts = latest_report(
        root, args.date, args.release, frozen_revision=args.revision
    )
    _, selection, info = artifacts
    now = instant(info.get("cutoff", selection.get("cutoff")))
    if (
        now is None
        or now.astimezone(TAIPEI).date().isoformat() != args.date
        or ("cutoff" in selection and instant(selection["cutoff"]) != now)
    ):
        raise ValueError("frozen report cutoff is unavailable")
    scope = {"owner": "offline", "id": "offline", "date": args.date, "kind": "offline"}
    with TemporaryDirectory(prefix="paper-rehearsal-") as folder:
        service = PaperEntry(Path(folder) / "state.sqlite3", OfflineBroker(), scope)
        plan = plan_report(service, artifacts, root / "reports/_evidence", now)
    emit(plan | {"offline": True, "broker_io": 0, "order_writes": 0})


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", help="original scheduled Codex session UUID")
    parser.add_argument("--report-date", help="original scheduled Taipei report date")
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser(
        "plan", help="plan from the scheduled tab's latest daily report"
    )
    plan.add_argument("--handoff", help="pending trusted host planning notice")
    danger = commands.add_parser(
        "scheduled-danger",
        help="execute the authenticated scheduled danger-exit policy",
    )
    danger.add_argument("--handoff", required=True)
    manual = commands.add_parser(
        "manual-holdings", help="record the original user crypto position snapshot"
    )
    manual.add_argument("snapshot", type=Path)
    commands.add_parser("status", help="produce the current redacted report supplement")
    approve = commands.add_parser(
        "approve", help="record an explicit reply from the original scheduled tab"
    )
    approve.add_argument("plan")
    cycle = commands.add_parser(
        "cycle", help="record the original reply and run approved openings"
    )
    cycle.add_argument("plan")
    submit = commands.add_parser(
        "submit", help="wait and submit approved market entries"
    )
    submit.add_argument("plan")
    submit.add_argument("--retry-item")
    reconcile = commands.add_parser("reconcile", help="read existing broker receipts")
    reconcile.add_argument("plan")
    offline = commands.add_parser(
        "rehearse", help="read frozen ordinary artifacts offline"
    )
    offline.add_argument("root", type=Path)
    offline.add_argument("date")
    offline.add_argument("revision")
    offline.add_argument("--release", required=True)
    prepare = commands.add_parser(
        "prepare-report-evidence",
        help="retain selection evidence before report verification",
    )
    prepare.add_argument("root", type=Path)
    prepare.add_argument("date")
    prepare.add_argument("revision")
    prepare.add_argument("--release", required=True)
    return parser, parser.parse_args(argv)


def main(argv=None):
    parser, args = parse_args(argv)
    try:
        if args.command == "rehearse":
            rehearse(args)
        elif args.command == "prepare-report-evidence":
            emit(
                prepare_report_evidence(
                    args.root, args.date, args.revision, args.release
                )
            )
        else:
            return run_daily(args)
    except (
        KeyError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        # Only messages defined on these input validation paths are public.
        if isinstance(error, ValueError) and type(error) is ValueError:
            reason = (
                str(error)
                if str(error) in PUBLIC_ERRORS
                else "daily evidence unavailable"
            )
        else:
            reason = "daily evidence or paper broker unavailable"
        parser.exit(2, f"Paper planning stopped: {reason}.\n")
    return 0


PUBLIC_ERRORS = {
    PAPER_INPUT_SIZE_ERROR,
    TRANSCRIPT_SIZE_ERROR,
    TRANSCRIPT_LINE_SIZE_ERROR,
    "original scheduled Codex session is unavailable",
    "original scheduled report date is unavailable",
    "report date must match the current scheduled report",
    "this report date already has a different scheduled owner or session",
    "scheduled launch receipt does not match this day and session",
    "native scheduled tab or original launch prompt is unverified",
    "paper code is outside the pinned daily skill release",
    "matching host report upload receipt is unavailable",
    "matching host planning notice is unavailable",
    "latest daily report pointer does not match",
    "daily report revision does not match its verification",
    "daily report revision changed during planning",
    "daily report plan changed during planning",
    "daily report artifact digest does not match",
    "daily report artifact date does not match",
    "daily selection evidence already exists",
    "unsupported daily selection evidence schema",
    "frozen report cutoff is unavailable",
    "daily observation evidence unverified",
    "scheduled exit request is still in progress",
    WAVE_WAITING,
}


def valid_send_timestamp(value):
    if type(value) not in (int, float):
        return False
    try:
        if not math.isfinite(value):
            return False
        datetime.fromtimestamp(value, UTC)
    except (OSError, OverflowError, ValueError):
        return False
    return True


def valid_handoff_journal_entry(entry, binding, session, phase, notice, now_ts):
    if not isinstance(entry, dict):
        return False
    status = entry.get("status", "requested")
    outcome = entry.get("request_outcome")
    requested = entry.get("requested_at")
    completed = entry.get("completed_at", requested)
    digest = entry.get("message_sha256")
    if notice["status"] == "requested":
        notice_outcome = notice.get("request_outcome")
        if (
            status != "requested"
            or requested != notice.get("requested_at")
            or digest != notice.get("message_sha256")
            or (
                "completed_at" in notice
                and entry.get("completed_at") != notice["completed_at"]
            )
            or (notice_outcome not in (None, "unknown") and outcome != notice_outcome)
        ):
            return False
    if notice["status"] == status == "displayed" and any(
        entry.get(field) != notice.get(field)
        for field in ("plan", "displayed_at", "display_sha256")
    ):
        return False
    return (
        all(entry.get(field) == value for field, value in binding.items())
        and (entry.get("session"), entry.get("phase")) == (session, phase)
        and status in ("requested", "displayed")
        and outcome in ("sent", "unknown")
        and "blocked_reason" not in entry
        and isinstance(digest, str)
        and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
        and valid_send_timestamp(requested) and valid_send_timestamp(completed)
        and 0 <= requested <= completed <= now_ts
        and all(
            field not in entry or (type(entry[field]) is int and entry[field] >= 0)
            for field in ("sent_attempts", "unsent_attempts")
        )
        and (outcome != "sent" or entry.get("sent_attempts", 1) >= 1)
    )


def verify_host_handoff(home, scope, info, token, *, fresh, execution=False):
    binding = handoff_identity(scope["date"], scope["launch"], info)
    path = home / ".config/trend-animals/daily-state" / (
        f"{scope['date']}.paper-handoff.json"
    )
    notice = read_json(path)
    checked_at = utc_now()
    now_ts = checked_at.timestamp()
    if (
        token != binding["token"]
        or any(notice.get(key) != value for key, value in binding.items())
        or notice.get("session") != scope["id"]
        or notice.get("status") not in {"requested", "displayed"}
        or notice.get("request_outcome") == "not_sent"
        or (execution and notice.get("phase", "execution") != "execution")
    ):
        raise ValueError("matching host planning notice is unavailable")
    journal_path = path.with_name(f"{scope['date']}.paper-handoff-sends.json")
    phase = "execution" if execution else notice.get("phase", "execution")
    key = f"{token}:{phase}"
    try:
        journal = read_json(journal_path)
    except FileNotFoundError:
        journal = {}
    except (OSError, ValueError):
        raise ValueError("matching host planning notice is unavailable") from None
    if not isinstance(journal, dict):
        raise ValueError("matching host planning notice is unavailable")
    if key in journal and not valid_handoff_journal_entry(
        journal[key], binding, scope["id"], phase, notice, now_ts,
    ):
        raise ValueError("matching host planning notice is unavailable")
    if fresh:
        def recent(stamp):
            return type(stamp) in (int, float) and 0 <= now_ts - stamp <= 300

        try:
            authority = read_json(
                path.with_name(f"{scope['date']}.local-authority.json")
            )
        except FileNotFoundError:
            record = journal.get(key, {})
            stamps = (
                record.get("completed_at"), record.get("requested_at"),
                notice.get("requested_at"),
            )
            valid = any(recent(stamp) for stamp in stamps)
        except (OSError, ValueError):
            valid = False
        else:
            expected = binding | {"fees_sha256": info["fees_sha256"]}
            valid = all(
                authority.get(field) == value for field, value in expected.items()
            )
            valid = valid and recent(authority.get("verified_at"))
        if not valid:
            raise ValueError("matching host planning notice is unavailable")
    return binding


@contextmanager
def scheduled_exit_request(root, binding):
    """Serialize only this verified host handoff's scheduled exit lifecycle.

    The kernel owns the runtime lock; attempts and UNKNOWN receipts remain the
    durable economic duplicate protection, including after process death.
    """
    directory = root / "reports/_evidence/.paper-entry"
    require_private_dir(directory)
    if directory.resolve(strict=True) != directory:
        raise PermissionError("scheduled exit state path is not canonical")
    name = f"scheduled-danger-{binding['token']}.lock"
    parent = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        owner = os.fstat(parent)
        if owner.st_uid != os.geteuid() or owner.st_mode & 0o077:
            raise PermissionError("scheduled exit state must be owned and private")
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            # Exclusive creation also avoids concurrent O_CREAT/O_NOFOLLOW
            # returning ENOENT on macOS. Existing guards are never replaced.
            fd = os.open(name, flags | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=parent)
        except FileExistsError:
            fd = os.open(name, flags, dir_fd=parent)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077
            ):
                raise PermissionError("scheduled exit lock must be owned and private")
            deadline = monotonic() + 30
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if monotonic() >= deadline:
                        raise ValueError("scheduled exit request is still in progress")
                    sleep_lock(0.05)
            current = os.stat(name, dir_fd=parent, follow_symlinks=False)
            require_private_dir(directory)
            attached = directory.stat()
            if (
                directory.resolve(strict=True) != directory
                or (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino)
                or (attached.st_dev, attached.st_ino) != (owner.st_dev, owner.st_ino)
            ):
                raise PermissionError("scheduled exit lock identity changed")
            yield
        finally:
            os.close(fd)
    finally:
        os.close(parent)


def run_daily(args):
    if args.command == "status":
        return run_daily_once(args)
    home = Path.home().resolve(strict=True)
    root = home / ".local/share/trend-animals"
    today = utc_now().astimezone(TAIPEI).date()
    report_day = args.report_date or today.isoformat()
    if report_day not in allowed_report_days(today, args.command):
        raise ValueError("original scheduled report date is unavailable")
    bound = argparse.Namespace(**(vars(args) | {"report_date": report_day}))
    with day_owner_lock(root, report_day):
        if args.command != "scheduled-danger":
            return run_daily_once(bound)
        return run_daily_danger(bound, home, root)


def run_daily_danger(args, home, root):
    report_day = args.report_date
    scope = scheduled_scope(home, root, report_day, args.session)
    artifacts = latest_report(root, report_day, release_pin(home), source_only=True)
    binding = verify_host_handoff(
        home, scope, artifacts[2], args.handoff, fresh=True, execution=True
    )
    retained_bridge(*artifacts, root / "reports/_evidence", for_paper=True)
    with scheduled_exit_request(root, binding):
        # Re-read all authority, time, frozen artifacts, current plan and broker
        # state after waiting. Never carry a pre-lock plan or approval forward.
        return run_daily_once(args)


def allowed_report_days(today, command):
    allowed = {today.isoformat()}
    if command != "manual-holdings":
        allowed.add((today - timedelta(days=1)).isoformat())
    if command == "plan":
        allowed.add((today + timedelta(days=1)).isoformat())
    return allowed


def verify_local_revision_owner(home, root, scope, pin, info):
    report_day, launch = scope["date"], scope["launch"]
    owner = scheduled_launch(home, root, report_day)
    error = "local report revision does not belong to the scheduled launch"
    if owner["launch"] != launch:
        raise ValueError(error)
    state = home / ".config/trend-animals/daily-state"
    try:
        history = read_json(state / f"{report_day}.deliveries.json")
    except FileNotFoundError:
        history = {"entries": []}
    same_launch_delivery = False
    for entry in history["entries"]:
        if entry["revision"] != info["revision"]:
            continue
        origin = entry.get("origin_launch", entry.get("launch", history.get("launch")))
        if entry.get("release") != pin or origin != launch:
            raise ValueError(error)
        same_launch_delivery |= entry.get("origin_verified", True) is True

    evidence = root / "reports/_evidence" / report_day / info["revision"]
    for name in ("held-exit-window.json", "visual-session.json"):
        try:
            document = read_json(evidence / name)
        except FileNotFoundError:
            continue
        if name == "held-exit-window.json":
            bound_launch = document["launch"]["launch"]
        else:
            bound_launch = document.get("launch", launch)
        if bound_launch != launch:
            raise ValueError(error)
    if owner.get("prior_launches") and not same_launch_delivery:
        cutoff = instant(info.get("cutoff"))
        if cutoff is None or cutoff.timestamp() * 1000 < owner["created_ms"]:
            raise ValueError(error)


def run_daily_once(args):
    home = Path.home().resolve(strict=True)
    root = home / ".local/share/trend-animals"
    now = utc_now()
    today = now.astimezone(TAIPEI).date()
    report_day = args.report_date or today.isoformat()
    if report_day not in allowed_report_days(today, args.command):
        raise ValueError("original scheduled report date is unavailable")
    scope = scheduled_scope(home, root, report_day, args.session)
    pin = release_pin(home)
    evidence_root = root / "reports/_evidence"

    def check_plan(plan):
        try:
            report, selection, info = latest_report(
                root, report_day, pin, source_only=True
            )
            retained_bridge(report, selection, info, evidence_root, for_paper=True)
            digest = sha256(
                (info["projection_sha256"] + info["selection_sha256"]).encode()
            )
            if (
                plan["report_version"] != info["revision"]
                or plan["report_hash"] != digest.hexdigest()
            ):
                return False
            exits = [
                line for line in plan["lines"] if line.get("action") in EXIT_ACTIONS
            ]
            if not exits:
                return True
            evidence = root / "reports/_evidence" / report_day / info["revision"]
            frozen = retained_exits(report, selection, info, evidence)
            return all(
                any(matches_frozen_exit(row, line) for row in frozen)
                for line in exits
            )
        except (KeyError, OSError, TypeError, ValueError):
            return False

    opening_strength_blocked = False

    def check_opening_lines(plan, lines):
        nonlocal opening_strength_blocked
        try:
            artifacts = latest_report(root, report_day, pin, source_only=True)
            if retained_opening_strengths_verified(
                plan, lines, artifacts, evidence_root,
            ):
                return True
        except (KeyError, OSError, TypeError, ValueError):
            pass
        opening_strength_blocked = True
        return False

    artifacts = None
    readiness = None
    expand_wave = False
    state = root / "reports/_evidence/.paper-entry"

    def verify_handoff(token, info, *, fresh):
        return verify_host_handoff(
            home,
            scope,
            info,
            token,
            fresh=fresh,
            execution=args.command == "scheduled-danger",
        )

    if args.command in {"plan", "scheduled-danger"}:
        artifacts = latest_report(root, report_day, pin)
        if args.command == "plan" and not args.handoff:
            verify_local_revision_owner(home, root, scope, pin, artifacts[2])
        cutoff = instant(artifacts[2].get("cutoff"))
        report_midnight = datetime.fromisoformat(report_day).replace(tzinfo=TAIPEI)
        if cutoff is not None and cutoff < report_midnight:
            owner = scheduled_launch(home, root, report_day)
            created = datetime.fromtimestamp(owner["created_ms"] / 1000, UTC)
            if not report_midnight - timedelta(hours=8) <= created <= cutoff <= now:
                raise ValueError("daily observation evidence unverified")
        if args.handoff:
            verify_handoff(args.handoff, artifacts[2], fresh=True)
            retained_bridge(*artifacts, root / "reports/_evidence", for_paper=True)
            database = state / "state.sqlite3"
            if args.command == "plan":
                from .paper_approval import (
                    _wave_openings_unlocked,
                    wave_allows_line,
                    wave_pool_paths,
                    wave_readiness,
                )

                def evaluate_wave(candidate):
                    paths = wave_pool_paths(state.parent, report_day, scope["launch"])
                    if not paths:
                        return None, False
                    ready = wave_readiness(report_day, artifacts, utc_now(), paths)
                    if not ready["wave_ready"] or (
                        candidate is not None
                        and any(
                            not wave_allows_line(ready, artifacts[0], line)
                            for line in candidate["lines"]
                        )
                    ):
                        raise ValueError(WAVE_WAITING)
                    return ready, candidate is not None and _wave_openings_unlocked(
                        candidate, artifacts[0], ready,
                    )

                for attempt in range(2):
                    plan, _, slot_id = handoff_plan_snapshot(
                        database, scope, artifacts[2],
                    )
                    readiness, expand_wave = evaluate_wave(plan)
                    verified = plan is None or check_plan(plan)
                    latest = latest_report(root, report_day, pin, source_only=True)
                    _verify_planning_edition(latest, artifacts)
                    after_readiness, after_expand = evaluate_wave(plan)
                    latest = latest_report(root, report_day, pin, source_only=True)
                    _verify_planning_edition(latest, artifacts)
                    after, _, after_id = handoff_plan_snapshot(
                        database, scope, artifacts[2],
                    )
                    if slot_id != after_id or plan != after:
                        if attempt == 0 and (after is not None or after_id is None):
                            continue
                        raise ValueError("daily report plan changed during planning")
                    if (after_readiness, after_expand) != (readiness, expand_wave):
                        readiness, expand_wave = after_readiness, after_expand
                        if expand_wave:
                            break
                        if attempt == 0:
                            continue
                    if not expand_wave and not verified:
                        raise ValueError("matching host planning notice is unavailable")
                    break
                if plan is not None and not expand_wave:
                    emit(public_plan(plan))
                    return 0
            else:
                plan, _ = handoff_plan(database, scope, artifacts[2])
                if (
                    report_day != today.isoformat()
                    or instant(artifacts[2].get("cutoff")) is None
                    or instant(artifacts[2]["cutoff"]) > now
                    or plan is None
                    or not check_plan(plan)
                ):
                    raise ValueError("matching host planning notice is unavailable")
    if args.command == "status":
        database = state / "state.sqlite3"
        result = (
            PaperEntry(database, OfflineBroker(), scope, check_plan=check_plan).status(
                now=now
            )
            if database.exists()
            else None
        )
        emit(result)
        return 0
    state.mkdir(mode=0o700, exist_ok=True)
    require_private_dir(state)
    if args.command == "manual-holdings":
        snapshot = read_json(args.snapshot)
        info = latest_report(root, report_day, pin, source_only=True)[2]
        if snapshot.get("report_version") != info["revision"]:
            emit({"recorded": False})
            return 2
        proof = None
        for record in session_records(home, scope["id"], root):
            at = instant(record.get("timestamp"))
            payload = record.get("payload", {})
            text = message_text(payload, "user")
            meta = payload.get("internal_chat_message_metadata_passthrough")
            if meta and (
                not isinstance(meta, dict)
                or meta.get("content_item_kinds") != ["user.text"]
                or meta.get("content_item_metadata")
                != [{"provenance": {"type": "user"}}]
            ):
                continue
            if (
                record.get("type") == "response_item"
                and at is not None
                and at <= now
                and at.astimezone(TAIPEI).date().isoformat() == report_day
                and text == "模拟持仓 " + encode(snapshot)
                and payload.get("recipient") in (None, "all")
            ):
                proof = record
        service = PaperEntry(
            state / "state.sqlite3",
            OfflineBroker(),
            scope,
            verify_reply=lambda reply: proof is not None and reply is proof,
        )
        recorded = service.record_manual_holdings(snapshot, proof, now=now)
        if recorded:
            refresh_report(root, report_day, pin, now)
        emit({"recorded": recorded})
        return 0 if recorded else 2
    broker = build_broker(home, settings(home), clock=utc_now)
    authorized = None
    wave_blocked = False
    rejected_replies = set()
    eligible_dispatched = False
    observed_wave_pool = False
    refresh_needed = args.command != "plan"

    def allow_wave(plan, lines):
        from .paper_approval import wave_allows_plan, wave_pool_paths, wave_readiness

        nonlocal observed_wave_pool, wave_blocked
        paths = wave_pool_paths(state.parent, report_day, scope["launch"])
        observed_wave_pool |= bool(paths)
        if not observed_wave_pool:
            return True
        allowed = False
        if paths:
            try:
                latest = latest_report(root, report_day, pin, source_only=True)
                live = wave_readiness(report_day, latest, utc_now(), paths)
                allowed = wave_allows_plan(plan, lines, latest, live)
            except (KeyError, OSError, TypeError, ValueError):
                pass
        wave_blocked |= not allowed
        return allowed

    def record_reply(service, plan, reply):
        nonlocal authorized, opening_strength_blocked, wave_blocked
        authorized = reply
        dispatch_blocked = wave_blocked
        opening_strength_blocked = False
        wave_blocked = False
        try:
            result = service.record_reply(plan["id"], reply, now=utc_now())
            event = reply["event_id"]
            if wave_blocked and event not in rejected_replies:
                rejected_replies.add(event)
                emit({"plan": plan["id"], "recorded": False, "reason": WAVE_REASON})
            return result
        finally:
            wave_blocked = dispatch_blocked

    try:
        service = PaperEntry(
            state / "state.sqlite3",
            broker,
            scope,
            clock=utc_now,
            verify_reply=lambda reply: reply is authorized,
            check_plan=check_plan,
            check_opening_lines=check_opening_lines,
            recheck_late=lambda line, now: late_execution_terms(broker, line, now),
            allow_wave=allow_wave,
        )
        if args.command == "plan":
            plan = plan_report(
                service,
                artifacts,
                root / "reports/_evidence",
                now,
                clock=utc_now,
                readiness=readiness,
                expand_wave=expand_wave,
                verify_current=bool(args.handoff),
                was_delivered=lambda plan, created: plan_was_delivered(
                    home, root, scope, plan, created, utc_now()
                ),
            )
            refresh_needed = True
            emit(plan)
        elif args.command == "status":
            emit(service.status(now=now))
        elif args.command == "scheduled-danger":
            def verify_policy(current, line):
                try:
                    if scheduled_scope(home, root, report_day, args.session) != scope:
                        return None
                    report, selection, info = latest_report(
                        root, report_day, pin, source_only=True
                    )
                    verify_handoff(
                        args.handoff, info, fresh=utc_now() >= instant(line["opens_at"])
                    )
                    cutoff = instant(info.get("cutoff"))
                    if cutoff is None or cutoff > utc_now() or not check_plan(current):
                        return None
                    edition = root / "reports/_evidence" / report_day / info["revision"]
                    frozen = retained_exits(report, selection, info, edition)
                    for row in frozen:
                        proof = danger_authorization(
                            current, line, row, info, scope["launch"]
                        )
                        if proof is not None:
                            return proof
                    return None
                except (
                    KeyError, OSError, TypeError, ValueError,
                    subprocess.SubprocessError,
                ):
                    return None

            return run_scheduled_danger(service, plan, verify_policy)
        elif args.command == "reconcile":
            emit(public_results(args.plan, service.reconcile(args.plan, now=now)))
        else:
            plan, created = service.current_plan(args.plan)
            if plan is None or not check_plan(plan):
                emit({"plan": args.plan, "reason": "report_revised_or_unverified"})
                return 2

            def replies():
                return transcript_replies(home, root, scope, plan, created, utc_now())

            def record(reply):
                return record_reply(service, plan, reply)

            def dispatch(*args, **kwargs):
                nonlocal eligible_dispatched
                outcomes = service.submit(*args, **kwargs)
                eligible_dispatched |= any(
                    row["state"] in {"active", "filled"} for row in outcomes
                )
                return outcomes

            result = run_action(
                args,
                service,
                plan,
                replies,
                record,
                refresh=lambda: refresh_report(root, report_day, pin, utc_now()),
                dispatch=dispatch,
                strength_blocked=lambda: opening_strength_blocked,
            )
            if wave_blocked or (rejected_replies and not eligible_dispatched):
                return 2
            return result
    finally:
        try:
            if refresh_needed:
                refresh_report(root, report_day, pin, utc_now())
        finally:
            broker.close()
    return 0


def run_scheduled_danger(service, plan, verify_policy):
    eligible = [
        line for line in plan["lines"]
        if line.get("action") in EXIT_ACTIONS and verify_policy(plan, line) is not None
    ]
    results = []
    pending = eligible
    while pending:
        waiting = []
        for line in pending:
            now = utc_now()
            opens, closes = instant(line["opens_at"]), instant(line["closes_at"])
            if now >= closes:
                results.append(
                    service.outcome(line, "skipped", reason="market_not_open")
                )
                continue
            if now < opens:
                if verify_policy(plan, line) is not None:
                    waiting.append((opens, line))
                continue
            outcome = service.submit_danger(
                plan["id"], line["item"], verify_policy, now=now
            )
            if outcome is None:
                continue
            if outcome["reason"] == "market_not_open":
                # The broker confirmed that this session is at a break or closed.
                waiting.append((min(closes, now + timedelta(seconds=30)), line))
            else:
                results.append(outcome)
        pending = [line for _, line in waiting]
        if waiting:
            wake = min(when for when, _ in waiting)
            sleep_open(min(30, max(0, (wake - utc_now()).total_seconds())))
    observed = service.reconcile_danger(now=utc_now())
    by_item = {row["item"]: row for row in results}
    by_item.update({row["item"]: row for row in observed})
    emit(public_results(plan["id"], by_item.values()))
    return 0


def public_results(plan_id, outcomes):
    results = []
    for row in outcomes:
        result = PaperEntry.public_outcome(row) | {"item": row["item"]}
        if (
            row.get("action") not in EXIT_ACTIONS
            and row["state"] in {"rejected", "cancelled"}
            and row.get("reconciled")
            and (remaining := quantity_decimal(row.get("remaining"))) is not None
            and remaining > 0
        ):
            result["retry_reply"] = (
                f"模拟重试 {plan_id} {row['item']} {row['remaining']} {row['attempt']}"
            )
        results.append(result)
    return {"plan": plan_id, "results": results}


def run_action(
    args, service, plan, replies, record, refresh=lambda: None, *, dispatch=None,
    strength_blocked=lambda: False,
):
    dispatch = dispatch if dispatch is not None else service.submit
    if args.command in {"approve", "cycle"} or args.retry_item:
        records = replies()
        latest = records[-1] if records else None
        if args.command in {"approve", "cycle"}:
            for reply in records[:-1]:
                if reply and reply["decision"] == "deny":
                    record(reply)
            decision = (
                record(latest) if latest and latest["decision"] != "retry" else None
            )
            if decision is not None:
                emit({"plan": plan["id"], **decision})
                if args.command == "cycle":
                    wait_for_open(
                        service,
                        plan,
                        replies,
                        record,
                        refresh,
                        initial_late=(latest, decision)
                        if decision.get("late_items")
                        else None,
                        dispatch=dispatch,
                    )
                    follow_receipts(service, plan, refresh)
                else:
                    dispatch_approved_late(
                        service, plan, latest, decision, replies, record,
                        dispatch=dispatch,
                    )
                return 0
            if args.command == "cycle" and service.has_approval(plan["id"]):
                wait_for_open(
                    service, plan, replies, record, refresh, dispatch=dispatch,
                )
                follow_receipts(service, plan, refresh)
                return 0
            emit(
                {
                    "plan": plan["id"],
                    "recorded": False,
                    "reason": (
                        "report_revised_or_unverified" if strength_blocked()
                        else "approval_clarification_required"
                    ),
                }
            )
            return 2
        if (
            not latest
            or latest["decision"] != "retry"
            or [item["item"] for item in latest["items"]] != [args.retry_item]
            or not record(latest)
        ):
            emit({"plan": plan["id"], "reason": "retry_not_authorized"})
            return 2
        emit(
            public_results(
                plan["id"],
                dispatch(
                    plan["id"],
                    now=utc_now(),
                    retry=True,
                    item=args.retry_item,
                ),
            )
        )
        return 0
    wait_for_open(service, plan, replies, record, refresh, dispatch=dispatch)
    return 0


def observe_withdrawals(plan_id, replies, record, seen):
    try:
        observed = replies()
    except (OSError, ValueError):
        return False
    for withdrawal in observed:
        if not withdrawal or withdrawal["decision"] != "deny":
            continue
        event_id = withdrawal["event_id"]
        if event_id not in seen:
            denied = record(withdrawal)
            seen.add(event_id)
            if denied is not None and denied["recorded"]:
                emit({"plan": plan_id, **denied})
    return True


def submit_late(
    service, plan, reply, decision, *, replies, record, seen, opening=None,
    dispatch=None,
):
    dispatch = dispatch if dispatch is not None else service.submit
    items = decision.get("late_items", ())
    plan_id = plan["id"]
    reply_at = instant(reply["at"])
    by_item = {line["item"]: line for line in plan["lines"]}
    outcomes = []
    deferred = []
    ledger_unverified = False
    for index, item in enumerate(items):
        now = utc_now()
        line = by_item[item]
        item_deadline = late_deadline(line, reply_at)
        expired = now >= item_deadline
        deadline_cap = None
        if opening is not None:
            remaining = opening - now
            if remaining <= LATE_DISPATCH_SLACK:
                deferred.append(item)
                continue
            if line.get("product") == "crypto":
                if remaining <= CRYPTO_DISPATCH_SLACK and opening < item_deadline:
                    deferred.append(item)
                    continue
                deadline_cap = opening - LATE_DISPATCH_SLACK
        authorization = (plan_id, item, reply["event_id"])
        was_authorized = authorization in service.late_authorizations
        try:
            if observe_withdrawals(plan_id, replies, record, seen):
                now = utc_now()
                expired = now >= item_deadline
                outcomes.extend(
                    dispatch(
                        plan_id, now=now, item=item, late_reply=reply,
                        deadline_cap=deadline_cap,
                    )
                )
            else:
                outcomes.append(
                    service.outcome(
                        line, "skipped", reason="approval_evidence_unavailable"
                    )
                )
        except sqlite3.OperationalError:
            if expired:
                outcome = service.outcome(
                    line, "skipped", reason="late_dispatch_deadline"
                )
            elif was_authorized and authorization not in service.late_authorizations:
                # Submission began and may have reached the broker.
                outcome = service.outcome(
                    line, "unknown", reason="broker_receipt_unverified"
                )
            else:
                deferred.extend(items[index:])
                break
            ledger_unverified = True
            outcomes.append(outcome)
        if expired:
            service.late_authorizations.discard(authorization)
    if len(deferred) < len(items):
        result = public_results(plan_id, outcomes)
        if ledger_unverified:
            result["ledger_unverified"] = True
        emit(result)
    return deferred


def next_approved_opening(service, plan_id, now):
    return next(iter(service.approved_openings(plan_id, now=now)), None)


def dispatch_approved_late(
    service, plan, reply, decision, replies, record, *, seen=None, dispatch=None,
):
    deferred = decision.get("late_items", ())
    if not deferred:
        return
    plan_id = plan["id"]
    by_item = {line["item"]: line for line in plan["lines"]}
    if seen is None:
        seen = {reply["event_id"]}
    reply_at = instant(reply["at"])
    deadlines = {
        item: late_deadline(by_item[item], reply_at)
        for item in deferred
        if item in by_item
    }
    deferred = list(deadlines)
    while deferred:
        now = utc_now()
        next_deadline = min(deadlines[item] for item in deferred)
        opening = None
        if now < next_deadline:
            try:
                opening = next_approved_opening(service, plan_id, now)
            except sqlite3.OperationalError:
                # The supervised cycle may be committing its scheduled dispatch.
                remaining = (next_deadline - utc_now()).total_seconds()
                if remaining > 0:
                    sleep_open(min(1, remaining))
                continue
        now = utc_now()
        expired = [item for item in deferred if now >= deadlines[item]]
        if expired:
            submit_late(
                service, plan, reply, decision | {"late_items": expired},
                replies=replies, record=record, seen=seen, dispatch=dispatch,
            )
            deferred = [item for item in deferred if item not in expired]
            continue
        deferred = submit_late(
            service, plan, reply, decision | {"late_items": deferred},
            replies=replies, record=record, seen=seen, opening=opening,
            dispatch=dispatch,
        )
        if not deferred:
            return
        wait_until = min(deadlines[item] for item in deferred)
        if opening is not None:
            wait_until = min(opening + OPEN_DISPATCH_SLACK, wait_until)
        remaining = (wait_until - utc_now()).total_seconds()
        if remaining > 0:
            sleep_open(min(1, remaining))


class ReceiptObserver:
    """One read-only I/O round in flight; never join it on an opening deadline."""

    def __init__(self, service, plan, refresh):
        self.service, self.plan, self.refresh = service, plan, refresh
        self.thread = None

    def poll(self):
        if self.thread is not None and self.thread.is_alive():
            return
        if not hasattr(self.service.broker, "receipt_reader"):
            return
        # Snapshot the reader configuration on the placement thread. SDK contexts
        # themselves belong only to the observer and are closed by that observer.
        reader = self.service.broker.receipt_reader()
        observer = PaperEntry(
            self.service.database, reader, self.service.session, clock=utc_now
        )

        def observe():
            try:
                observer.reconcile(self.plan["id"], now=utc_now(), pending_only=True)
                self.refresh()
            except (OSError, ValueError, sqlite3.Error):
                pass
            finally:
                reader.close()

        self.thread = Thread(target=observe, daemon=True)
        self.thread.start()


def wait_for_open(
    service, plan, replies, record, refresh=lambda: None, *, initial_late=None,
    dispatch=None,
):
    dispatch = dispatch if dispatch is not None else service.submit
    plan_id = plan["id"]
    started = utc_now()
    observer = ReceiptObserver(service, plan, refresh)
    seen = set()
    queued_late = [initial_late] if initial_late else []

    def dispatch_late():
        if not queued_late:
            return
        next_opening = next_approved_opening(service, plan_id, utc_now())
        deferred = []
        for reply, decision in queued_late:
            items = submit_late(
                service, plan, reply, decision, replies=replies, record=record,
                seen=seen, opening=next_opening, dispatch=dispatch,
            )
            if items:
                deferred.append((reply, decision | {"late_items": items}))
        queued_late[:] = deferred

    def observe_replies():
        observed = replies()
        latest = observed[-1] if observed else None
        for reply in observed:
            if not reply or reply["event_id"] in seen:
                continue
            if reply["decision"] != "deny" and (
                reply is not latest or reply["decision"] != "approve"
            ):
                continue
            decision = record(reply)
            seen.add(reply["event_id"])
            if decision is not None and decision["recorded"]:
                emit({"plan": plan_id, **decision})
                if decision.get("late_items"):
                    queued_late.append((reply, decision))

    openings = [
        opening for opening in service.openings(plan_id)
        if opening + OPEN_WAKE_SLACK >= started
    ]
    if not openings:
        observe_replies()
        dispatch_late()
    for opening in openings:
        observed_at_open = False
        try:
            while (observed := utc_now()) < opening:
                if not service.openings(plan_id):
                    break
                observe_replies()
                if (observed := utc_now()) >= opening:
                    observed_at_open = True
                    break
                # Prioritize the scheduled group when its dispatch window is
                # imminent. Recheck the fresh reply's deadline after the group.
                dispatch_late()
                observer.poll()
                remaining = (opening - utc_now()).total_seconds()
                if remaining > 0:
                    sleep_open(min(15, remaining))
            if not observed_at_open:
                observe_replies()
        except (OSError, ValueError):
            emit(
                public_results(
                    plan_id,
                    [
                        service.outcome(
                            line, "skipped", reason="approval_evidence_unavailable"
                        )
                        for line in plan["lines"]
                        if instant(line["opens_at"]) == opening
                    ],
                )
            )
            continue
        emit(
            public_results(
                plan_id, dispatch(plan_id, now=observed, opening=opening)
            )
        )
        dispatch_late()
        if opening != openings[-1]:
            observer.poll()
        else:
            service.reconcile(plan_id, now=utc_now(), pending_only=True)
        refresh()
    for reply, decision in queued_late:
        dispatch_approved_late(
            service, plan, reply, decision, replies, record, seen=seen,
            dispatch=dispatch,
        )
    emit({"plan": plan_id, "status": service.status(now=utc_now())})


def follow_receipts(service, plan, refresh):
    """A supervised command follows existing orders only, never resubmits them."""
    by_item = {line["item"]: instant(line["closes_at"]) for line in plan["lines"]}
    while True:
        now = utc_now()
        outcomes = service.reconcile(plan["id"], now=now, pending_only=True)
        refresh()
        emit(public_results(plan["id"], outcomes))
        now = utc_now()
        remaining_closes = [
            closes for row in outcomes
            if (closes := by_item.get(row["item"])) is not None
            and now < closes
            and (
                row["state"] in {"active", "unknown"}
                or row["state"] == "filled" and not row.get("reconciled")
            )
        ]
        if not remaining_closes:
            return
        sleep_open(min(30, (max(remaining_closes) - now).total_seconds()))


if __name__ == "__main__":
    raise SystemExit(main())
