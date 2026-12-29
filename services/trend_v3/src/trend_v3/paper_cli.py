"""Inspect simulated paper plans and reconcile existing broker receipts."""

import argparse
import json
import os
import sqlite3
import subprocess
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import sleep as sleep_open

from .binance_demo_probe import CredentialError, ProbeSecurityError, validate_proxy_url
from .paper_authority import (
    PAPER_INPUT_SIZE_ERROR,
    TRANSCRIPT_LINE_SIZE_ERROR,
    TRANSCRIPT_SIZE_ERROR,
    delivery_card,
    latest_report,
    plan_display,
    read_json,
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
from .paper_evidence import TAIPEI, instant
from .paper_facts import (
    produce,
)
from .paper_futu import BrokerUnavailable, FutuPaperBroker
from .paper_public import WAVE_WAITING
from .paper_report import prepare_report_evidence, refresh_report
from .paper_store import (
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
            {field: row[field] for field in public_fields if field in row}
            | {
                field: row[field]
                for field in (
                    "action", "sellable", "exit_kind", "position_quantity",
                    "approved_fraction",
                )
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
    if args.command in {
        "plan", "approve", "cycle", "submit", "scheduled-danger", "manual-holdings",
    }:
        parser.exit(2, "此命令已停用。请在飞书决策卡处理新增模拟盘审批。\n")
    try:
        if args.command == "rehearse":
            rehearse(args)
        elif args.command == "prepare-report-evidence":
            emit(
                prepare_report_evidence(
                    args.root, args.date, args.revision, args.release
                )
            )
        elif args.command == "status":
            emit(read_cli_status(args.report_date))
        elif args.command == "reconcile":
            emit(reconcile_cli_plan(args.plan))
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


def _ledger_scope(plan):
    return {
        "owner": plan["owner"], "id": plan["session"], "date": plan["date"],
        "kind": "scheduled", "author": "Ray",
    }


def read_cli_status(report_date=None):
    from .paper_approval import ApprovalConfig, ApprovalService

    now = utc_now()
    report_date = report_date or now.astimezone(TAIPEI).date().isoformat()
    home = Path.home().resolve(strict=True)
    approval = ApprovalService(ApprovalConfig(home=home), None)
    database = approval.database
    with readonly_store(database) as store:
        if store is None:
            return None
        store.row_factory = sqlite3.Row
        row = store.execute(
            "SELECT plans.id, plans.body FROM current_plan "
            "JOIN plans ON current_plan.id = plans.id WHERE current_plan.report_day=?",
            (report_date,),
        ).fetchone()
        if row is None:
            return None
        plan = json.loads(row["body"])
        if plan["date"] != report_date:
            raise ValueError("daily display evidence binding does not match")
        entry = PaperEntry(
            database, OfflineBroker(), _ledger_scope(plan),
            check_plan=lambda stored: approval.check_plan(stored, report_date),
        )
        return entry.read_status(store, now, plan=plan, plan_id=row["id"])


def reconcile_cli_plan(plan_id):
    from .paper_approval import ApprovalConfig, ApprovalService
    from .paper_entry import plan_identity_matches

    home = Path.home().resolve(strict=True)
    approval = ApprovalService(ApprovalConfig(home=home), None)
    with readonly_store(approval.database) as store:
        row = store.execute(
            "SELECT report_day, body FROM plans WHERE id = ?", (plan_id,),
        ).fetchone() if store is not None else None
    if row is None:
        raise ValueError("existing paper plan is unavailable")
    report_date, body = row
    plan = json.loads(body)
    if not plan_identity_matches(plan, plan_id, report_date):
        raise ValueError("daily display evidence binding does not match")
    pin = approval._release_for_report(report_date)
    now = utc_now()
    with approval._live(_ledger_scope(plan), report_date) as entry:
        outcomes = entry.reconcile(plan_id, now=now)
    refresh_report(approval.config.data_root, report_date, pin, now)
    return public_results(plan_id, outcomes)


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
    WAVE_WAITING,
}


def public_results(plan_id, outcomes):
    results = [
        PaperEntry.public_outcome(row) | {"item": row["item"]} for row in outcomes
    ]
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
                if decision.get("reason") == "approval_requires_feishu":
                    return 2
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
        ):
            emit({"plan": plan["id"], "reason": "retry_not_authorized"})
            return 2
        decision = record(latest)
        if not decision:
            emit({"plan": plan["id"], "reason": "retry_not_authorized"})
            return 2
        if decision.get("reason") == "approval_requires_feishu":
            emit({"plan": plan["id"], **decision})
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
