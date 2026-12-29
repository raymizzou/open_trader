"""Import verified Binance Demo receipts without blocking paper maintenance."""

import logging
from collections import defaultdict
from datetime import timedelta
from stat import S_IMODE
from threading import Thread

from .kelly_binance_receipts import collect_binance
from .kelly_ledger import KellyLedger
from .kelly_paper import import_receipt_package
from .kelly_paper_receipts import require_formal_ledger
from .kelly_paper_source import frozen_report, has_position_history, read_execution
from .paper_authority import REVISION, read_json, require_private_dir, strict_json
from .paper_evidence import day, quantity_decimal
from .paper_exit import EXIT_ACTIONS, verified_crypto_flat_at
from .paper_store import execution_line

LOGGER = logging.getLogger(__name__)
RETRY_DELAY = timedelta(minutes=10)


def _opening_groups(database, now):
    groups = defaultdict(dict)
    if not database.exists():
        return groups
    with read_execution(database) as (db, schemas):
        openings = []
        closed = set()
        plans = {}
        for row in db.execute(
            """SELECT attempts.*, plans.body FROM attempts JOIN plans ON plans.id=plan
               WHERE state IN ('active', 'filled', 'cancelled')
                   AND order_id IS NOT NULL AND filled IS NOT NULL"""
        ):
            filled = quantity_decimal(row["filled"])
            if filled is None or filled <= 0:
                continue
            if row["plan"] not in plans:
                plan = strict_json(row["body"])
                by_item = {line["item"]: line for line in plan["lines"]}
                plans[row["plan"]] = plan, by_item
            plan, lines = plans[row["plan"]]
            line = lines[row["item"]]
            if line.get("product") != "crypto":
                continue
            execution = execution_line(db, plan, line, row)
            if execution is None:
                continue
            plan, line = execution
            if line.get("action") not in EXIT_ACTIONS:
                revision = plan["report_version"]
                if (
                    day(plan["date"]) and isinstance(revision, str)
                    and REVISION.fullmatch(revision)
                ):
                    release = plan.get("report_context", {}).get("release")
                    key = (line["account_identity"], line["code"], line["direction"])
                    edition = (plan["date"], revision, release)
                    openings.append((edition, key, row["token"]))
            elif (
                line.get("exit_kind") == "full-close"
                and row["state"] == "filled"
                and has_position_history(schemas)
                and verified_crypto_flat_at(db, line, row["token"], filled, now)
                is not None
            ):
                closed.update(line["origin"]["open_fills"])
        for group, key, token in openings:
            groups[group][key] = groups[group].get(key, False) or token in closed
    return groups


def _ledger_rounds(ledger, report):
    with ledger.read() as db:
        require_formal_ledger(db)
        return {
            (account, code, direction): (closed, pnl)
            for account, code, direction, closed, pnl in db.execute(
                "SELECT account_key,instrument_key,direction,closed_at,net_pnl "
                "FROM rounds "
                "WHERE environment='SIMULATE' AND report_ref=?", (report.ref,),
            )
        }


def _binance_settings(config):
    settings = read_json(config.paper_settings_path)
    options = settings.get("binance")
    if (
        settings.get("environment") != "SIMULATE" or not isinstance(options, dict)
        or options.get("environment") != "SIMULATE"
        or options.get("enabled", True) is not True
        or {"api_key", "api_secret"} & options.keys()
    ):
        raise ValueError("Kelly sync needs an enabled Binance Demo configuration")
    options = options.copy()
    path = options.get("credentials_path")
    if isinstance(path, str) and path.startswith("~/"):
        options["credentials_path"] = config.home / path[2:]
    elif path is None and options.get("use_env") is not True:
        options["credentials_path"] = (
            config.home / ".config/trend-v3/paper-entry/binance-demo.json"
        )
    return options


def _sync_group(config, database, ledger, now, edition, openings):
    root = config.data_root
    report_day, revision, release = edition
    if release is None:
        directory = root / "reports/_evidence" / report_day / revision
        verified = read_json(directory / "report-verification.json")
        release = verified["source"]["commit"]
    report = frozen_report(root, report_day, revision, release)
    before = _ledger_rounds(ledger, report)
    needed = {key: flat for key, flat in openings.items()
              if key not in before or (flat and before[key][1] is None)}
    if not needed:
        return False, False
    options = _binance_settings(config)
    directory = ledger.path.parent / "receipts-inbox" / f"{report_day}-{revision}"
    for path in (directory.parent, directory):
        path.mkdir(mode=0o700, exist_ok=True)
        require_private_dir(path)
    if S_IMODE(directory.stat().st_mode) != 0o700:
        raise PermissionError("Kelly receipts inbox must have mode 0700")
    result = collect_binance(
        database, root, report_day, revision, release, directory,
        broker_config=options, now=now,
    )
    _, undetailed = import_receipt_package(
        database, report, root, ledger, directory / "binance-manifest.json",
    )
    after = _ledger_rounds(ledger, report)
    pending = bool(undetailed or result["rounds_pending_costs"]) or any(
        key not in after or (flat and after[key][1] is None)
        for key, flat in needed.items()
    )
    return before != after, pending


def _log_failure(error_type):
    LOGGER.warning("凯利回执入账待核 (%s)", error_type)


def sync_once(config, database, now, *, on_error=_log_failure):
    """Return whether ledger state changed and whether a retry is needed."""
    root = config.data_root
    ledger = KellyLedger(root / "kelly-paper/paper-kelly.sqlite")
    if not ledger.path.exists():
        raise FileNotFoundError("Kelly ledger is unavailable")
    changed = pending = False
    for edition, openings in _opening_groups(database, now).items():
        try:
            group_changed, group_pending = _sync_group(
                config, database, ledger, now, edition, openings,
            )
        except Exception as error:
            on_error(type(error).__name__)
            pending = True
            continue
        changed |= group_changed
        pending |= group_pending
    return changed, pending


class KellySync:
    def __init__(self, config, database, clock, on_update):
        self.config = config
        self.database = database
        self.clock = clock
        self.on_update = on_update
        self.worker = None
        self.retry_at = None
        self.reported_failures = set()

    def start(self, now):
        if self.worker is not None and self.worker.is_alive():
            return
        if self.retry_at is not None and now < self.retry_at:
            return
        self.worker = Thread(target=self._run, name="trend-v3-kelly-sync", daemon=True)
        self.worker.start()

    def _log_once(self, error_type):
        if error_type not in self.reported_failures:
            _log_failure(error_type)
            self.reported_failures.add(error_type)

    def _run(self):
        try:
            changed, pending = sync_once(
                self.config, self.database, self.clock(), on_error=self._log_once,
            )
            if changed:
                self.on_update()
        except Exception as error:
            self._log_once(type(error).__name__)
            pending = True
        if pending and self.retry_at is None and not self.reported_failures:
            LOGGER.warning("凯利回执入账待核")
        if not pending:
            self.reported_failures.clear()
        self.retry_at = self.clock() + RETRY_DELAY if pending else None
