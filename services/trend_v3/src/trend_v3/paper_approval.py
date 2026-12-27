"""Interactive approvals over the local, verified Trend V3 paper ledger."""

import ast
import base64
import binascii
import fcntl
import hmac
import ipaddress
import json
import os
import re
import stat
from collections import defaultdict
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from sqlite3 import Error as SQLiteError
from sqlite3 import Row
from threading import Event, Lock, RLock
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import uuid4

from . import paper_cli
from .class_versions import same_class_version, same_scan_version
from .collection_recovery import daily_pool_has_records, load_daily_pool
from .market_calendars import builtin_applicability, cash_calendar_market
from .paper_authority import (
    HEX_SHA,
    REVISION,
    latest_report,
    observation_reason,
    private_bytes,
    read_json,
    require_private_dir,
    scheduled_launch,
)
from .paper_entry import (
    CRYPTO_DISPATCH_SLACK,
    LATE_DISPATCH_SLACK,
    OPEN_DISPATCH_SLACK,
    OPEN_WAKE_SLACK,
    LateAuthorization,
    PaperEntry,
    encode,
    late_deadline,
    late_trade_date,
    plan_identity_matches,
)
from .paper_evidence import (
    BRIDGE_MARKETS,
    TAIPEI,
    TEMPERATURES,
    bridge_projection,
    day,
    decimal,
    format_quantity,
    instant,
    parent_class_entry_gap,
    parent_temperature_direction_ok,
    parse_row_signals,
    product_for,
    quantity_decimal,
    text,
)
from .paper_evidence import target as collection_target
from .paper_exit import (
    EXIT_ACTIONS,
    exit_reasons,
    matches_frozen_exit,
    normalize_exit_rows,
    retained_exits,
)
from .paper_facts import (
    late_execution_terms,
    previous_close_gap,
    produce,
    retained_bridge,
    retained_opening_strengths_verified,
    verify_member_page_strength,
)
from .paper_futu import BrokerUnavailable
from .paper_hk_inverse import order_product as hk_inverse_order
from .paper_hk_inverse import window_end as hk_inverse_window_end
from .paper_public import PAPER_REASONS, WAVE_REASON, WAVE_WAITING
from .paper_report import refresh_report
from .paper_store import day_owner_lock, readonly_store, transaction
from .paper_visual_revision import (
    confirmed_children,
    required_children,
    resolve_directory_member_target,
    scan_has_identity_conflict,
    verified_visual_classes,
)

DEFAULT_SETTINGS = Path(".config/trend-v3/interactive-report/settings.json")
RELEASE_SETTINGS = Path(".config/trend-animals/daily_release.py")
TAILSCALE_NETWORKS = (
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("fd7a:115c:a1e0::/48"),
)
DECISION_FIELDS = {
    "report_date",
    "revision",
    "plan_id",
    "item_id",
    "action",
    "signature",
    "issued_at",
    "expires_at",
}
CLASS_WAITING = "当前大类下钻尚未完成，暂不生成委托"
UNAVAILABLE_REASONS = {
    "account_or_size_unverified",
    "broker_disconnected",
    "paper_account_unavailable",
    "paper_market_facts_unavailable",
    "simulate_account_unavailable",
}


class ApprovalAuthError(ValueError):
    """The action credential is invalid."""


class ApprovalWindowError(ValueError):
    """The item cannot be decided at this time."""


class ApprovalStaleError(ValueError):
    """The local report or current plan has changed."""


def validate_bind_host(host: str) -> str:
    if not isinstance(host, str):
        raise ValueError("interactive server requires a private numeric address")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError(
            "interactive server requires a private numeric address"
        ) from None
    if address.is_loopback or any(address in network for network in TAILSCALE_NETWORKS):
        return host
    raise ValueError("interactive server requires a loopback or Tailscale address")


def is_allowed_client_ip(host: str) -> bool:
    try:
        validate_bind_host(host)
    except ValueError:
        return False
    return True


def release_constants(path, *names):
    """Read literal release settings without executing the generated module."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=path.name)
    values = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in names:
                    values[target.id] = ast.literal_eval(node.value)
    return tuple(values[name] for name in names)


def read_release_pin(home):
    (pin,) = release_constants(home / RELEASE_SETTINGS, "PIN")
    if not isinstance(pin, str) or not HEX_SHA.fullmatch(pin):
        raise ValueError("invalid interactive release pin")
    return pin


@dataclass(frozen=True)
class ApprovalConfig:
    home: Path
    environment: str = "SIMULATE"
    bind_host: str = "127.0.0.1"
    bind_port: int = 8765
    external_base_url: str | None = None
    hmac_secret_path: Path | None = None
    data_root: Path | None = None
    paper_settings_path: Path | None = None
    feishu_alert_config_path: Path | None = None
    release_pin: str | None = None
    trust_tailscale_serve_headers: bool = False
    allowed_tailscale_users: tuple[str, ...] = ()
    grant_ttl_seconds: int = 259200
    action_ttl_seconds: int = 172800
    allowed_feishu_open_ids: tuple[str, ...] = ()

    def __post_init__(self):
        if self.environment != "SIMULATE":
            raise ValueError("interactive approval requires SIMULATE")
        validate_bind_host(self.bind_host)
        if type(self.bind_port) is not int or not 1 <= self.bind_port <= 65535:
            raise ValueError("invalid interactive bind port")
        if self.external_base_url is not None:
            url = urlsplit(self.external_base_url)
            if (
                not url.hostname
                or url.username is not None
                or url.password is not None
                or url.query
                or url.fragment
                or url.path not in ("", "/")
                or url.port == 0
                or any(ch.isspace() for ch in self.external_base_url)
                or not (
                    url.scheme == "https"
                    or (url.scheme == "http" and is_allowed_client_ip(url.hostname))
                )
            ):
                raise ValueError("invalid interactive external base URL")
            object.__setattr__(
                self, "external_base_url", self.external_base_url.rstrip("/")
            )
        if self.release_pin is not None and (
            not isinstance(self.release_pin, str)
            or not HEX_SHA.fullmatch(self.release_pin)
        ):
            raise ValueError("invalid interactive release pin")
        if type(self.trust_tailscale_serve_headers) is not bool:
            raise ValueError("invalid Tailscale header trust setting")
        users = self.allowed_tailscale_users
        if not isinstance(users, (tuple, list)) or any(
            not isinstance(login, str) or not login or login.strip() != login
            for login in users
        ):
            raise ValueError("invalid Tailscale allowlist")
        object.__setattr__(
            self, "allowed_tailscale_users", tuple(login.lower() for login in users)
        )
        operators = self.allowed_feishu_open_ids
        if not isinstance(operators, (tuple, list)) or any(
            not isinstance(operator, str)
            or not operator
            or any(char.isspace() for char in operator)
            for operator in operators
        ):
            raise ValueError("invalid Feishu operator allowlist")
        object.__setattr__(self, "allowed_feishu_open_ids", tuple(operators))
        for seconds in (self.grant_ttl_seconds, self.action_ttl_seconds):
            if type(seconds) is not int or seconds <= 0:
                raise ValueError("invalid interactive credential lifetime")
        for field, default in (
            ("hmac_secret_path", DEFAULT_SETTINGS.with_name("hmac.key")),
            ("data_root", Path(".local/share/trend-animals")),
            ("paper_settings_path", Path(".config/trend-v3/paper-entry/settings.json")),
            (
                "feishu_alert_config_path",
                Path(".config/trend-animals/wechat-alert.json"),
            ),
        ):
            raw = getattr(self, field)
            if isinstance(raw, str) and raw.startswith("~/"):
                raw = self.home / raw[2:]
            path = self.home / default if raw is None else Path(raw)
            if not path.is_absolute() or ".." in path.parts:
                raise ValueError("interactive paths must be absolute or start with ~/")
            object.__setattr__(self, field, path)

    @classmethod
    def load(cls, path=None, *, home=None):
        home = (home or Path.home()).resolve(strict=True)
        settings = read_json(path if path is not None else home / DEFAULT_SETTINGS)
        if settings.get("environment") != "SIMULATE":
            raise ValueError("interactive approval requires SIMULATE")
        return cls(home=home, **settings)


def load_or_create_hmac_secret(path):
    try:
        key = private_bytes(path, limit=4096)
    except FileNotFoundError:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        require_private_dir(path.parent)
        if path.parent.resolve() != path.parent:
            raise PermissionError("interactive secret directory must be canonical")
        key = os.urandom(32)
        try:
            fd = os.open(
                path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
            )
        except FileExistsError:
            key = private_bytes(path, limit=4096)
        else:
            with os.fdopen(fd, "wb") as stream:
                stream.write(key)
                stream.flush()
                os.fsync(stream.fileno())
    if len(key) < 32:
        raise ValueError("interactive HMAC secret must contain at least 32 bytes")
    return key


class ActionSigner:
    def __init__(self, key):
        if len(key) < 32:
            raise ValueError("interactive HMAC secret must contain at least 32 bytes")
        self.key = key

    def _sign(self, payload, issued_at, expires_at):
        raw = encode(
            payload
            | {
                "issued_at": issued_at.isoformat(),
                "expires_at": expires_at.isoformat(),
            }
        ).encode()
        encoded = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        return f"{encoded}.{hmac.digest(self.key, raw, 'sha256').hex()}"

    def _verified(self, token, now):
        if not isinstance(token, str) or len(token) > 4096:
            return None
        encoded, _, mac = token.partition(".")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", encoded) or not re.fullmatch(
            r"[0-9a-f]{64}", mac
        ):
            return None
        try:
            raw = base64.b64decode(
                encoded + "=" * (-len(encoded) % 4), b"-_", validate=True
            )
        except binascii.Error:
            return None
        if base64.urlsafe_b64encode(raw).decode().rstrip("=") != encoded:
            return None
        if not hmac.compare_digest(hmac.digest(self.key, raw, "sha256").hex(), mac):
            return None
        payload = json.loads(raw)
        issued, expiry = instant(payload["issued_at"]), instant(payload["expires_at"])
        return payload if issued and expiry and issued <= now < expiry else None

    def sign_grant(self, *, scope="viewer", report_date="*", issued_at, expires_at):
        if scope != "viewer" or (report_date != "*" and day(report_date) is None):
            raise ValueError("invalid interactive report grant")
        return self._sign(
            {"kind": "grant", "scope": scope, "date": report_date},
            issued_at,
            expires_at,
        )

    def verify_grant(self, token, *, now, report_date=None):
        payload = self._verified(token, now)
        if (
            payload
            and payload.get("kind") == "grant"
            and payload.get("scope") == "viewer"
        ):
            if payload["date"] == "*" or payload["date"] == report_date:
                return payload
        return None

    @staticmethod
    def _decision(report_date, revision, plan_id, item_id, action):
        return {
            "kind": "decision",
            "date": report_date,
            "revision": revision,
            "plan_id": plan_id,
            "item_id": item_id,
            "action": action,
        }

    def sign_decision(
        self,
        *,
        report_date,
        revision,
        plan_id,
        item_id,
        action,
        issued_at,
        expires_at,
    ):
        if action not in {"approve", "deny", "withdraw"}:
            raise ValueError("invalid interactive action")
        return self._sign(
            self._decision(report_date, revision, plan_id, item_id, action),
            issued_at,
            expires_at,
        )

    def verify_decision(
        self, token, *, report_date, revision, plan_id, item_id, action, now
    ):
        payload = self._verified(token, now)
        expected = self._decision(report_date, revision, plan_id, item_id, action)
        if (
            action in {"approve", "deny", "withdraw"}
            and payload
            and all(payload.get(key) == value for key, value in expected.items())
        ):
            return payload
        return None


@dataclass(frozen=True)
class DeferredLateDecision:
    plan_id: str
    item_id: str
    reply: dict
    scope: dict
    deadline: datetime
    guard_band: timedelta
    authorization: LateAuthorization


class ApprovalService:
    def __init__(self, config, signer, *, broker_factory=None, clock=None):
        self.config = config
        self.signer = signer
        self.evidence = config.data_root / "reports/_evidence"
        self.database = self.evidence / ".paper-entry/state.sqlite3"
        self.clock = clock or paper_cli.utc_now
        self.live_clock = (
            self.clock if broker_factory is None or clock is not None else None
        )
        self.broker_factory = broker_factory or self._broker
        self.wake_event = Event()
        self.maintenance_wake = Event()
        self.pending_card_syncs = set()
        self._deferred_late = {}
        self._decision_queue_lock = Lock()
        self.locks = defaultdict(RLock)
        self.refresh_locks = defaultdict(RLock)
        self.synced_plans = {}
        self.pending_display_refreshes = set()
        self.display_cache_lock = Lock()
        self.display_generations = defaultdict(int)

    def _broker(self):
        config = read_json(self.config.paper_settings_path)
        if config.get("environment") != "SIMULATE":
            raise ValueError("paper broker configuration must be explicitly SIMULATE")
        if "host" not in config:
            config["host"] = os.getenv("OPEN_TRADER_FUTU_HOST", "127.0.0.1")
        if "port" not in config:
            config["port"] = int(os.getenv("OPEN_TRADER_FUTU_PORT", "11111"))
        return paper_cli.build_broker(self.config.home, config, clock=self.clock)

    @contextmanager
    def _live(self, scope, report_date, *, reply=None, database=None):
        broker = self.broker_factory()
        try:
            yield self._entry(
                scope, report_date, broker, reply=reply, database=database
            )
        finally:
            if close := getattr(broker, "close", None):
                close()

    def _entry(self, scope, report_date, broker=None, *, reply=None, database=None):
        broker = broker if broker is not None else paper_cli.OfflineBroker()
        saw_pool = False

        def allow_wave(plan, lines):
            nonlocal saw_pool
            paths = wave_pool_paths(self.evidence, report_date, scope.get("launch"))
            saw_pool |= bool(paths)
            if not paths:
                return not saw_pool
            try:
                artifacts = self.latest_report(report_date, source_only=True)
                now = (self.live_clock or self.clock)()
                live = wave_readiness(report_date, artifacts, now, paths)
                return wave_allows_plan(plan, lines, artifacts, live)
            except (KeyError, OSError, TypeError, ValueError):
                return False

        return PaperEntry(
            database if database is not None else self.database,
            broker,
            scope,
            verify_reply=None
            if reply is None
            else lambda candidate: candidate == reply,
            clock=self.live_clock,
            check_plan=lambda plan: self.check_plan(plan, report_date),
            check_opening_lines=lambda plan, lines: self.check_opening_lines(
                plan, lines, report_date,
            ),
            recheck_late=lambda line, now: late_execution_terms(broker, line, now),
            allow_wave=allow_wave if database is None else None,
        )

    def _release_for_report(self, report_date):
        if day(report_date) is None:
            raise ValueError("invalid interactive report date")
        directory = self.evidence / report_date
        revision = max(
            (p.name for p in directory.iterdir() if REVISION.fullmatch(p.name)),
            key=lambda value: int(value[1:]),
            default=None,
        )
        if revision is None:
            raise ValueError("verified daily report revision is unavailable")
        info = read_json(directory / revision / "report-verification.json")
        source = info.get("source")
        commit = source.get("commit") if isinstance(source, dict) else None
        if not isinstance(commit, str) or not HEX_SHA.fullmatch(commit):
            raise ValueError("invalid daily report source commit")
        active = self.config.release_pin or read_release_pin(self.config.home)
        if commit != active:
            snapshot = (
                self.config.home / ".config/trend-animals/skill-releases" / commit
            )
            observed = snapshot.lstat()
            if (
                not stat.S_ISDIR(observed.st_mode)
                or observed.st_uid != os.geteuid()
                or observed.st_mode & 0o022
                or snapshot.resolve() != snapshot
            ):
                raise ValueError("daily report source release is not owner-controlled")
        return commit

    def latest_report(self, report_date, *, source_only=False, expected_reader=None):
        return latest_report(
            self.config.data_root,
            report_date,
            self._release_for_report(report_date),
            source_only=source_only,
            expected_reader=expected_reader,
        )

    def check_plan(self, plan, report_date):
        try:
            report, selection, info = self.latest_report(report_date, source_only=True)
            retained_bridge(report, selection, info, self.evidence, for_paper=True)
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
            frozen = retained_exits(
                report,
                selection,
                info,
                self.evidence / report_date / info["revision"],
            )
            return all(
                any(matches_frozen_exit(row, line) for row in frozen) for line in exits
            )
        except (KeyError, OSError, TypeError, ValueError):
            return False

    def check_opening_lines(self, plan, lines, report_date):
        try:
            artifacts = self.latest_report(report_date, source_only=True)
            return retained_opening_strengths_verified(
                plan, lines, artifacts, self.evidence,
            )
        except (KeyError, OSError, TypeError, ValueError):
            return False

    @contextmanager
    def _locked(self, report_date):
        with (
            self.locks[report_date],
            day_owner_lock(self.config.data_root, report_date),
        ):
            path = self.database.with_name(f"interactive-decide-{report_date}.lock")
            flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
            try:
                # Exclusive creation avoids the concurrent APFS create/open race.
                fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                fd = os.open(path, flags)
            try:
                info = os.fstat(fd)
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or info.st_mode & 0o077
                ):
                    raise PermissionError(
                        "interactive decision lock must be owned and private"
                    )
                deadline = monotonic() + 30
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if monotonic() >= deadline:
                            raise TimeoutError("interactive decision lock is busy")
                        sleep(0.025)
                current = path.lstat()
                if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                    raise PermissionError("interactive decision lock identity changed")
                yield
            finally:
                os.close(fd)

    def _current(self, report_date):
        with readonly_store(self.database) as store:
            if store is None:
                return None
            row = store.execute(
                "SELECT plans.id, plans.body, plans.created FROM current_plan "
                "JOIN plans ON current_plan.id = plans.id "
                "WHERE current_plan.report_day = ?",
                (report_date,),
            ).fetchone()
        if row is None:
            return None
        plan = json.loads(row[1])
        created = instant(row[2])
        if not plan_identity_matches(plan, row[0], report_date) or created is None:
            raise ValueError("interactive current plan identity is unverified")
        return plan, created

    def _launch_hint(self, report_date):
        try:
            return scheduled_launch(
                self.config.home, self.config.data_root, report_date
            ).get("launch")
        except (FileNotFoundError, ValueError):
            return None

    def _service_scope(self, report_date):
        return {
            "owner": f"interactive-{report_date}",
            "id": f"interactive-session-{report_date}",
            "date": report_date,
            "kind": "scheduled",
            "author": "Ray",
            "launch": self._launch_hint(report_date),
        }

    def _plan_scope(self, report_date, plan, *, target_revision):
        scope = self._service_scope(report_date)
        if (
            plan is not None
            and plan["report_version"] == target_revision
            and self.check_plan(plan, report_date)
        ):
            return scope | {"owner": plan["owner"], "id": plan["session"]}
        return scope | {"service_identity_cutover": True}

    def _planning_inputs(self, service, artifacts, now, readiness):
        projection, selection, info = artifacts
        report, facts = produce(
            projection,
            selection,
            info,
            self.evidence,
            service.broker,
            now,
            allow_late=True,
        )
        offline = isinstance(service.broker, paper_cli.OfflineBroker)
        if offline:
            for route in facts.get("daily_bridge_routes", {}).values():
                if route.get("reason") in {
                    "manual_crypto_preflight_required",
                    "crypto_route_unverified",
                    *UNAVAILABLE_REASONS,
                }:
                    route.pop("manual", None)
                    route["reason"] = "broker_disconnected"
        if "held_exits" in selection:
            facts["held_exits"] = _inspection_exits(
                artifacts, self.evidence / info["report_date"]
            )
            if offline:
                facts["held_exits"] = [
                    row | {"state": "pending", "reason": "broker_disconnected"}
                    if row.get("state") == "due"
                    else row
                    for row in facts["held_exits"]
                ]
            facts["report_context"] = {
                "release": info["source"]["commit"],
                "cutoff": info["cutoff"],
            }
        return limit_wave_candidates(report, facts, readiness), facts

    def evaluate_wave_readiness(self, report_date, artifacts, plan, now):
        paths = wave_pool_paths(
            self.evidence, report_date, self._launch_hint(report_date),
        )
        return wave_readiness(report_date, artifacts, now, paths)

    def verify_readonly_report(self, report_date, *, expected_reader):
        return self.latest_report(
            report_date, source_only=False, expected_reader=expected_reader,
        )

    def verified_report_summary(self, report_date):
        _, _, info = self.latest_report(report_date, source_only=True)
        return {"report_date": report_date, "revision": info["revision"]}

    def inspect_report(self, report_date, *, now=None):
        now = now if now is not None else self.clock()
        return self._inspect_report(report_date, now)

    def _inspect_report(
        self, report_date, now, *, planning_budget=2,
        last_planning_state=None, missed_state=None,
    ):
        planning = False
        with self._locked(report_date):
            artifacts = self.latest_report(report_date, source_only=True)
            current = self._current(report_date)
            plan = current[0] if current else None
            scope = self._plan_scope(
                report_date, plan, target_revision=artifacts[2]["revision"],
            )
            matched = plan is not None and self.check_plan(plan, report_date)
            paths = wave_pool_paths(self.evidence, report_date, scope["launch"])
            readiness = wave_readiness(report_date, artifacts, now, paths)
            if not readiness["wave_ready"] and not matched:
                return {
                    "report_date": report_date,
                    "revision": artifacts[2]["revision"],
                    "plan_id": None,
                    "items": [],
                    "unavailable_reason": "等待行情核验",
                    **readiness,
                }
            expand_wave = matched and _wave_openings_unlocked(
                plan, artifacts[0], readiness
            )
            today = now.astimezone(TAIPEI).date()
            next_day = day(report_date) + timedelta(days=1)
            info = artifacts[2]
            planning_state = (
                info["revision"], info["projection_sha256"], info["selection_sha256"],
                readiness,
            )
            missed_open = today > next_day or planning_state == missed_state
            if (
                not missed_open and planning_budget
                and planning_state != last_planning_state and readiness["wave_ready"]
                and (
                    not matched or expand_wave
                    or self._retry_planning(plan)
                )
            ):
                try:
                    if expand_wave:
                        if self.live_clock:
                            now = max(now, self.live_clock())
                        projected = self._entry(scope, report_date)
                        if not projected.wave_dispatch_pending(plan, now):
                            planning = True
                    else:
                        planning = True
                except ValueError as error:
                    if (
                        today != next_day
                        or str(error)
                        != "report date must match the current scheduled report"
                    ):
                        raise
                    missed_open = True
            if not planning and not matched:
                return {
                    "report_date": report_date,
                    "revision": artifacts[2]["revision"],
                    "plan_id": None,
                    "items": [],
                    "unavailable_reason": (
                        "已错过本次开盘" if missed_open else "日报交易计划生成中"
                    ),
                    **readiness,
                }
            if not planning:
                if plan["report_version"] != artifacts[2]["revision"]:
                    raise ApprovalStaleError("日报或模拟盘计划已更新")
                inspection = self._inspection(artifacts, plan, now) | readiness
                self._restrict_wave_items(inspection, readiness)
        if planning:
            try:
                self._plan_for_inspection(
                    scope, artifacts, matched, now, readiness,
                    expand_wave=expand_wave,
                )
            except ValueError as error:
                live_now = max(now, self.live_clock()) if self.live_clock else now
                if (
                    live_now.astimezone(TAIPEI).date() != next_day
                    or str(error)
                    != "report date must match the current scheduled report"
                ):
                    raise
                missed_state = planning_state
            if self.live_clock:
                now = max(now, self.live_clock())
            return self._inspect_report(
                report_date, now,
                planning_budget=planning_budget - 1,
                last_planning_state=planning_state, missed_state=missed_state,
            )
        if paths and readiness["wave_ready"]:
            inspection["display_synced"] = self._sync_plan_display(inspection, now)
        return inspection

    @staticmethod
    def _restrict_wave_items(inspection, readiness):
        for item in inspection["items"]:
            if item.get("state") not in {"actionable", "night_planning_only"}:
                continue
            if not readiness["wave_ready"] or (
                not item.get("is_exit")
                and not wave_allows_class(readiness, item["group_name"])
            ):
                item.update(
                    state="blocked",
                    state_text="等待行情核验",
                    reason=WAVE_REASON,
                    reason_text=WAVE_WAITING
                    if not readiness["wave_ready"] or not readiness["openings_ready"]
                    else CLASS_WAITING,
                )
                for key in ("approve_token", "deny_token", "issued_at", "expires_at"):
                    item.pop(key, None)

    def _sync_plan_display(self, inspection, now):
        date = inspection["report_date"]
        identity = (inspection["revision"], inspection["plan_id"])
        with self.refresh_locks[date]:
            if self.synced_plans.get(date) != identity:
                try:
                    self.refresh_report(date, now=now)
                except (
                    AttributeError,
                    IndexError,
                    KeyError,
                    OSError,
                    SQLiteError,
                    TypeError,
                    ValueError,
                ):
                    return False
            return self.synced_plans.get(date) == identity

    def _invalidate_plan_display(self, report_date):
        with self.display_cache_lock:
            self.synced_plans.pop(report_date, None)
            self.display_generations[report_date] += 1

    def _plan_for_inspection(
        self, scope, artifacts, matched, now, readiness,
        *, expand_wave,
    ):
        report_date = scope["date"]
        binding = ("revision", "source", "projection_sha256", "selection_sha256")
        info = artifacts[2]
        digest = sha256(
            (info["projection_sha256"] + info["selection_sha256"]).encode()
        ).hexdigest()

        @contextmanager
        def guard(at, proposed):
            with self._locked(report_date):
                if self.live_clock:
                    at = max(at, self.live_clock())
                latest = self.latest_report(report_date, source_only=True)
                current = self._current(report_date)
                plan = current[0] if current else None
                live_scope = self._plan_scope(
                    report_date, plan, target_revision=latest[2]["revision"],
                )
                paths = wave_pool_paths(
                    self.evidence, report_date, live_scope["launch"],
                )
                live = wave_readiness(report_date, latest, at, paths)
                yield (
                    scope == live_scope
                    and all(latest[2][key] == artifacts[2][key] for key in binding)
                    and live == readiness
                    and live["wave_ready"]
                    and (
                        (plan is not None and _wave_openings_unlocked(
                            plan, latest[0], live,
                        ))
                        if expand_wave
                        else wave_allows_plan(proposed, proposed["lines"], latest, live)
                    )
                )

        def plan_with(service):
            def expansion_needed(plan):
                return _wave_openings_unlocked(plan, artifacts[0], readiness)

            service.expand_plan(
                lambda at: self._planning_inputs(service, artifacts, at, readiness),
                now=now,
                edition=(int(info["revision"][1:]), digest),
                commit_guard=guard,
                expansion_needed=expansion_needed if expand_wave else None,
                expand_wave=expand_wave,
            )

        try:
            with self._live(scope, report_date) as service:
                plan_with(service)
        except (BrokerUnavailable, OSError):
            if not matched:
                persisted = self._current(report_date)
                if not persisted or not self.check_plan(persisted[0], report_date):
                    plan_with(self._entry(scope, report_date))

    def decide(
        self,
        *,
        report_date,
        revision,
        plan_id,
        item_id,
        action,
        signature,
        issued_at,
        expires_at,
        now=None,
        execution_now=None,
    ):
        now = now if now is not None else self.clock()
        signed = self.validate_decision(
            report_date=report_date,
            revision=revision,
            plan_id=plan_id,
            item_id=item_id,
            action=action,
            signature=signature,
            issued_at=issued_at,
            expires_at=expires_at,
            now=now,
        )
        return self._decide_current(
            report_date,
            revision,
            plan_id,
            item_id,
            action,
            delivered=instant(signed["issued_at"]),
            expiry=instant(signed["expires_at"]),
            now=now,
            execution_now=execution_now,
        )

    def validate_decision(
        self,
        *,
        report_date,
        revision,
        plan_id,
        item_id,
        action,
        signature,
        issued_at,
        expires_at,
        now,
    ):
        """Check the signed decision and execution date without reading the ledger."""
        signed = self.signer.verify_decision(
            signature,
            report_date=report_date,
            revision=revision,
            plan_id=plan_id,
            item_id=item_id,
            action=action,
            now=now,
        )
        if (
            self.config.environment != "SIMULATE"
            or signed is None
            or instant(str(issued_at)) != instant(signed["issued_at"])
            or instant(str(expires_at)) != instant(signed["expires_at"])
            or day(report_date) is None
        ):
            raise ApprovalAuthError("互动审批授权无效或已过期")
        if now.astimezone(TAIPEI).date() < day(report_date):
            raise ApprovalWindowError("T−1 晚间仅预检，审批于台北时间 00:00 解锁")
        return signed

    def _retry_planning(self, plan):
        if plan["lines"] or not any(
            isinstance(row, dict) and row.get("reason") in UNAVAILABLE_REASONS
            for row in (*plan.get("skipped", ()), *plan.get("held_exits", ()))
        ):
            return False
        with readonly_store(self.database) as store:
            return (
                store.execute(
                    "SELECT 1 FROM replies WHERE plan = ? LIMIT 1",
                    (plan["id"],),
                ).fetchone()
                is None
            )

    def _inspection(self, artifacts, plan, now, *, database=None):
        projection, _, info = artifacts
        return {
            "report_date": info["report_date"],
            "revision": info["revision"],
            "plan_id": plan["id"],
            "items": self._items(projection, plan, now, database=database),
        }

    def _items(self, projection, plan, now, *, database=None):
        report_date = plan["date"]
        scope = {"owner": plan["owner"], "id": plan["session"], "date": report_date}
        entry = self._entry(scope, report_date, database=database)
        by_path = {
            path: line
            for line in plan["lines"]
            for path in line.get("observation_paths", ())
        }
        gaps = {
            path: row
            for row in plan["skipped"]
            for path in row.get("observation_paths", ())
        }
        gaps.update(
            {
                path: row
                | {
                    "state": "manual",
                    "reason": "、".join(row["missing"]) or row["state"],
                }
                for row in plan.get("manual", ())
                for path in row["observation_paths"]
            }
        )
        legacy_lines = defaultdict(list)
        for line in plan["lines"]:
            if (
                not line.get("observation_paths")
                and line.get("action") not in EXIT_ACTIONS
            ):
                legacy_lines[(line.get("instrument_id"), line["direction"])].append(
                    line
                )
        observations = defaultdict(list)
        for row in (*plan["skipped"], *plan.get("observations", ())):
            if row.get("code") and row.get("reason"):
                observations[row["code"]].append(row)
        common_gap = next(
            (row for row in plan["skipped"] if not row.get("code")),
            None,
        )
        opening_items = {}
        with readonly_store(entry.database) as store:
            store.row_factory = Row
            approvals = entry.approvals(store, plan["id"])
            for path, direction, group, _, asset in bridge_projection(projection):
                code = asset["code"]
                line = by_path.get(path)
                identity = asset.get("instrument_id")
                legacy = legacy_lines.get((identity, direction), ())
                if (
                    line is None
                    and identity
                    and asset.get("watch_eligible")
                    and len(legacy) == 1
                ):
                    line = legacy[0]
                gap = gaps.get(path)
                if not (
                    line
                    or gap
                    or asset.get("watch_eligible")
                    or asset.get("classification") in {"可开仓", "应建观察仓"}
                    or asset.get("eligible")
                ):
                    continue
                item = {
                    "direction": direction,
                    "group_name": group["name"],
                    "code": code,
                    "report_code": code,
                    "name": asset.get("name", code),
                    "observation_paths": [path],
                    "plan_id": plan["id"],
                }
                if line:
                    item.update(
                        self._line_item(entry, store, plan, line, approvals, now)
                    )
                else:
                    matching = observations[code]
                    if gap is None and len({row["reason"] for row in matching}) == 1:
                        gap = matching[0]
                    gap = gap or common_gap or {"reason": "observation_unverified"}
                    item.update(
                        state="blocked",
                        state_text="暂不可下单",
                        reason=gap["reason"],
                        reason_text=observation_reason(plan, gap),
                    )
                identity = (
                    direction,
                    group["name"],
                    code,
                    item.get("item_id"),
                    item["state"],
                    item.get("reason"),
                    item.get("reason_text"),
                )
                prior = opening_items.get(identity)
                if prior is None:
                    opening_items[identity] = item
                else:
                    prior["observation_paths"].append(path)
            return [
                *opening_items.values(),
                *self._exit_items(entry, store, plan, approvals, now),
            ]

    def _exit_items(self, entry, store, plan, approvals, now):
        exits = {
            (line["position_key"], line["code"]): line
            for line in plan["lines"]
            if line.get("action") in EXIT_ACTIONS and line.get("position_key")
        }
        for row in plan.get("held_exits", ()):
            if (
                not isinstance(row, dict)
                or not row.get("code")
                or row.get("state") == "clear"
            ):
                continue
            code = row["code"]
            line = (
                exits.pop((row.get("position"), code), None)
                if row.get("state") == "due"
                else None
            )
            details = line or {}
            reasons = row.get("reasons") or details.get("reasons") or row.get("labels")
            if not reasons and isinstance(row.get("proof", {}).get("labels"), list):
                reasons = exit_reasons(row)
            reasons = (
                reasons
                or row.get("signals")
                or details.get("signal")
                or {
                    "trim-third": "1/3 止盈",
                    "full-close": "退出信号",
                }.get(details.get("exit_kind"))
            )
            item = {
                "code": code,
                "name": code,
                "is_exit": True,
                "plan_id": plan["id"],
                "observation_paths": [],
                "position_quantity": row.get("position_quantity", row.get("quantity")),
                "group_name": (
                    details.get("group")
                    or row.get("group")
                    or (row.get("origin") or {}).get("group")
                    or "在仓持仓"
                ),
                "exit_trigger": (
                    "、".join(reasons)
                    if isinstance(reasons, (list, tuple))
                    else reasons
                ),
            }
            if line is not None:
                status = self._line_item(entry, store, plan, line, approvals, now)
                status["position_quantity"] = (
                    line.get("position_quantity") or item["position_quantity"]
                )
                yield item | status
            else:
                reason = row.get("reason") or "exit_origin_or_order_unverified"
                yield item | {
                    "state": "blocked",
                    "state_text": "暂不可下单",
                    "reason": reason,
                    "reason_text": PAPER_REASONS.get(reason, "原持仓或退出条件待核"),
                }

    def _line_item(self, entry, store, plan, line, approvals, now):
        item_id = line["item"]
        opens = instant(line["opens_at"])
        crypto = line.get("contract_type") == "PERPETUAL"
        long = line["direction"] == "long"
        inverse = hk_inverse_order(line)
        if line.get("action") in EXIT_ACTIONS:
            side = "平多" if long else "平空"
            if line.get("exit_kind") == "trim-third":
                direction = f"1/3 止盈（{side}）"
            elif inverse is not None:
                direction = "反向 ETF 市价卖出"
            else:
                direction = f"{side}（全平）" if crypto else "股票平多"
        elif inverse is not None:
            direction = f"买入反向 ETF（每日 −{abs(inverse.factor)} 倍）"
        else:
            direction = ("做多" if long else "开空") + (" 1x" if crypto else "")
        result = {
            **{
                key: line.get(key)
                for key in (
                    "code",
                    "direction",
                    "quantity",
                    "unit",
                    "position_quantity",
                    "reference_price",
                    "notional",
                    "currency",
                    "opens_at",
                    "closes_at",
                    "timezone",
                )
            },
            "item_id": item_id,
            "plan_id": plan["id"],
            "is_preopen": now < opens,
            "route_label": "Binance Demo USDS-M 1x" if crypto else "Futu SIMULATE",
            "direction_label": direction,
        }
        if inverse is not None and (cutoff := hk_inverse_window_end(line, now)):
            result["execution_window_end"] = cutoff.isoformat()
        if not result["unit"]:
            result["unit"] = (
                line["code"].removeprefix("CC.").removesuffix("USDT")
                if crypto
                else "张"
                if line["product"] == "future"
                else "股"
            )
        approved = approvals.get(item_id)
        decision = entry.decision(store, plan["id"], line)
        if approved is not None and quantity_decimal(approved["quantity"]) == 0:
            if decision is not None and decision["reason"] == "ray_withdrawn":
                return result | {
                    "state": "withdrawn", "state_text": "已撤回 · 本期不再报单",
                    "reason": "ray_withdrawn",
                }
            return result | {
                "state": "denied",
                "state_text": "已拒绝 · 本期不再报单",
                "reason": "ray_denied",
            }
        attempt = entry.attempt(store, line)
        approved_at = instant(approved["at"]) if approved is not None else None
        if attempt is not None and not (
            approved_at is not None and approved_at >= opens
            and entry.first_not_submitted(attempt)
        ):
            return result | self._receipt(attempt, line)
        if approved is not None and now < opens:
            queued = result | {
                "state": "queued_preopen",
                "state_text": "已同意 · 已入盘前队列（待开盘自动报单）",
            }
            if entry.preopen_withdrawable(approved, opens, now, attempt, decision):
                queued.update(
                    self._action_tokens(plan, line, now, opens, ("withdraw",)),
                )
            return queued
        if approved is not None:
            reason = (decision or {}).get("reason")
            if reason is None and approved_at is not None:
                if approved_at < opens:
                    if now <= opens + OPEN_WAKE_SLACK:
                        return result | {
                            "state": "queued_preopen",
                            "state_text": "已同意 · 开盘报单处理中",
                        }
                    reason = "missed_open"
                elif now >= late_deadline(line, approved_at):
                    reason = "late_dispatch_deadline"
                elif late_trade_date(line, approved_at) and late_trade_date(line, now):
                    return result | {
                        "state": "queued_preopen",
                        "state_text": "已同意 · 盘中报单处理中",
                    }
            if reason is None and attempt is not None:
                return result | self._receipt(attempt, line)
            reason = reason or "approval_evidence_unavailable"
            return result | {
                "state": "blocked",
                "state_text": "暂不可下单",
                "reason": reason,
                "reason_text": PAPER_REASONS.get(reason, "报单状态待核"),
            }
        if now.astimezone(TAIPEI).date() < day(plan["date"]):
            return result | {
                "state": "night_planning_only",
                "state_text": f"T−1 晚间预检 · 待 {plan['date']} 00:00 解锁审批",
            }
        if now < opens or (
            late_trade_date(line, now) and now < instant(line["closes_at"])
        ):
            return result | self._actionable(plan, line, now)
        return result | {
            "state": "blocked",
            "state_text": "暂不可下单",
            "reason": "missed_open",
            "reason_text": PAPER_REASONS["missed_open"],
        }

    def _actionable(self, plan, line, now):
        opens = instant(line["opens_at"])
        phase_end = opens if now < opens else instant(line["closes_at"])
        expiry = min(now + timedelta(seconds=self.config.action_ttl_seconds), phase_end)
        return {
            "state": "actionable",
            "state_text": "待确认模拟盘计划",
            **self._action_tokens(plan, line, now, expiry, ("approve", "deny")),
        }

    def _action_tokens(self, plan, line, now, expiry, actions):
        return {
            "issued_at": now.isoformat(),
            "expires_at": expiry.isoformat(),
            **{
                f"{action}_token": self.signer.sign_decision(
                    report_date=plan["date"],
                    revision=plan["report_version"],
                    plan_id=plan["id"],
                    item_id=line["item"],
                    action=action,
                    issued_at=now,
                    expires_at=expiry,
                )
                for action in actions
            },
        }

    @staticmethod
    def _receipt(attempt, line):
        state = attempt["state"]
        label = {
            "filled": "全部成交",
            "active": "已提交",
            "unknown": "回执待核",
            "rejected": "拒单",
            "cancelled": "剩余撤销",
            "skipped": "暂不可下单",
        }.get(state, "回执待核")
        filled = decimal(attempt["filled"])
        notional = decimal(attempt["filled_notional"])
        multiplier = decimal(line.get("multiplier"))
        if state == "active" and filled:
            label = "部分成交"
        return {
            "state": state if state in {"active", "filled", "unknown"} else "failed",
            "state_text": label,
            "attempt_token": attempt["token"],
            "order_id": attempt["order_id"],
            "filled": attempt["filled"],
            "avg_fill_price": format_quantity(notional / filled / multiplier)
            if notional is not None and filled and multiplier
            else None,
            "reason": attempt["reason"],
            "reason_text": PAPER_REASONS.get(attempt["reason"], "委托状态待核")
            if attempt["reason"]
            else None,
        }

    def _decide_current(
        self,
        report_date,
        revision,
        plan_id,
        item_id,
        action,
        *,
        delivered,
        expiry,
        now,
        execution_now=None,
    ):
        decision_at = now
        with self._locked(report_date):
            clock = self.live_clock or self.clock
            wake_now = max(decision_at, execution_now or clock())
            now = wake_now
            if decision_at >= expiry:
                raise ApprovalAuthError("互动审批授权无效或已过期")
            artifacts = self.latest_report(report_date, source_only=True)
            current = self._current(report_date)
            if (
                current is None
                or current[0]["id"] != plan_id
                or artifacts[2]["revision"] != revision
                or not self.check_plan(current[0], report_date)
            ):
                raise ApprovalStaleError("日报或模拟盘计划已更新")
            plan, created = current
            scope = self._plan_scope(
                report_date, plan, target_revision=artifacts[2]["revision"],
            )
            line = next(
                (line for line in plan["lines"] if line["item"] == item_id), None
            )
            if line is None:
                raise ApprovalStaleError("项目已从模拟盘计划移除")
            projected = self._entry(scope, report_date)
            with readonly_store(self.database) as store:
                store.row_factory = Row
                approval = projected.approvals(store, plan_id).get(item_id)
                attempt = projected.attempt(store, line)
                decision = projected.decision(store, plan_id, line)
            opens = instant(line["opens_at"])
            if action == "withdraw" and not projected.preopen_withdrawable(
                approval, opens, now, attempt, decision,
            ):
                raise ApprovalWindowError("项目已提交、已失效或不在盘前队列")
            previous = (
                "deny"
                if approval is not None and quantity_decimal(approval["quantity"]) == 0
                else "approve"
                if approval is not None or attempt is not None
                else None
            )
            if previous is not None and action != "withdraw":
                result = self._decision_result(
                    artifacts,
                    plan,
                    item_id,
                    now,
                    status="ok" if previous == action else "already_decided",
                    idempotent=True,
                )
                with self._decision_queue_lock:
                    deferred = self._deferred_late.get((report_date, item_id))
                if deferred is not None and deferred.plan_id == plan_id:
                    result["deferred_late"] = True
                return result
            if (
                action == "approve" and line.get("action") not in EXIT_ACTIONS
                and not self.check_opening_lines(plan, (line,), report_date)
            ):
                raise ApprovalStaleError("标的强度证据已失效，请刷新日报后再审批")
            if action != "withdraw":
                paths = wave_pool_paths(self.evidence, report_date, scope["launch"])
                readiness = wave_readiness(report_date, artifacts, now, paths)
                if not readiness["wave_ready"] or not wave_allows_line(
                    readiness, artifacts[0], line
                ):
                    raise ApprovalWindowError(WAVE_WAITING)
            preopen = decision_at < opens
            if now >= instant(line["closes_at"]) or (
                not preopen
                and (
                    not late_trade_date(line, decision_at)
                    or not late_trade_date(line, now)
                )
            ):
                raise ApprovalWindowError("本项目报单时段已结束")
            if (
                (preopen and now > opens + OPEN_WAKE_SLACK)
                or (
                    not preopen and now >= min(expiry, late_deadline(line, decision_at))
                )
            ):
                raise ApprovalWindowError("本项目报单时段已结束")
            reply = {
                "event_id": "interactive-" + uuid4().hex,
                "plan": plan_id,
                "source": "user_reply",
                "author": scope["author"],
                "owner": scope["owner"],
                "session": scope["id"],
                "report_version": revision,
                "at": decision_at.isoformat(),
                "delivered_at": delivered.isoformat(),
                "decision": action,
                "late_timing_disclosed": not preopen,
                "items": [
                    {
                        "item": item_id,
                        "quantity": line["quantity"],
                        "open": line["opens_at"],
                    }
                ],
            }
            if created > delivered:
                raise ApprovalStaleError("计划时间待核")
            entry_context = (
                self._live(scope, report_date, reply=reply)
                if action == "approve" and now >= opens
                else nullcontext(self._entry(scope, report_date, reply=reply))
            )
            outcomes = []
            with entry_context as entry:
                recorded = entry.record_reply(plan_id, reply, now=now)
                if not recorded or not recorded["recorded"]:
                    raise ApprovalStaleError("模拟盘决定未写入，请重新载入日报")
                if action == "approve" and now >= opens:
                    call_now = max(now, clock())
                    deadline = (
                        opens + OPEN_DISPATCH_SLACK if preopen
                        else min(expiry, late_deadline(line, decision_at))
                    )
                    if call_now >= deadline:
                        raise ApprovalAuthError("互动审批授权无效或已过期")
                    if not preopen and self._defer_late(
                        entry, plan_id, line, reply, scope, call_now, deadline,
                    ):
                        self._invalidate_plan_display(report_date)
                        return self._decision_result(
                            artifacts, plan, item_id, now,
                        ) | {"deferred_late": True}
                    timing = (
                        {"opening": opens, "wake_now": wake_now} if preopen
                        else {"late_reply": reply, "deadline_cap": deadline}
                    )
                    outcomes = entry.submit(
                        plan_id, now=call_now, item=item_id, **timing
                    )
                    if any(
                        row["state"] in {"active", "unknown", "filled"}
                        for row in outcomes
                    ):
                        entry.reconcile(
                            plan_id, now=call_now, items={item_id}, pending_only=True
                        )
            if action == "withdraw" or (
                action == "approve" and preopen and (now < opens or any(
                    row["state"] == "skipped" and row.get("reason") == WAVE_REASON
                    for row in outcomes
                ))
            ):
                self.wake_event.set()
            result = self._decision_result(artifacts, plan, item_id, now)
            self._invalidate_plan_display(report_date)
        self._try_refresh_report(report_date, now)
        return result

    def _decision_result(
        self, artifacts, plan, item_id, now, *, status="ok", idempotent=False
    ):
        report = self._inspection(artifacts, plan, now)
        item = next(row for row in report["items"] if row.get("item_id") == item_id)
        return {
            "status": status,
            "idempotent": idempotent,
            "item": item,
            "report": {key: value for key, value in report.items() if key != "items"},
        }

    def _defer_late(self, entry, plan_id, line, reply, scope, now, deadline):
        guard = (
            CRYPTO_DISPATCH_SLACK if line.get("product") == "crypto"
            else LATE_DISPATCH_SLACK
        )
        opening = min(entry.approved_openings(plan_id, now=now), default=None)
        if opening is None or opening >= deadline or opening - now > guard:
            return False
        item_id = line["item"]
        token = entry.take_late_authorization(plan_id, item_id, reply["event_id"])
        if token is None:
            raise ApprovalStaleError("模拟盘决定未取得当次报单授权")
        with self._decision_queue_lock:
            self._deferred_late[(scope["date"], item_id)] = DeferredLateDecision(
                plan_id, item_id, reply, scope, deadline, guard, token,
            )
        self.wake_event.set()
        return True

    def queue_card_sync(self, date, message_id):
        with self._decision_queue_lock:
            self.pending_card_syncs.add((date, message_id))
        self.maintenance_wake.set()

    def take_card_syncs(self):
        with self._decision_queue_lock:
            ready = self.pending_card_syncs.copy()
            self.pending_card_syncs.clear()
        return ready

    def deferred_late_days(self):
        with self._decision_queue_lock:
            return {date for date, _ in self._deferred_late}

    def _late_for_day(self, report_date):
        with self._decision_queue_lock:
            return [item for (date, _), item in self._deferred_late.items()
                    if date == report_date]

    @staticmethod
    def _late_wake(item, opening, now):
        if (
            now >= item.deadline or opening is None or opening >= item.deadline
            or opening - now > item.guard_band
        ):
            return now
        if opening > now:
            return opening
        return min(item.deadline, opening + OPEN_DISPATCH_SLACK)

    def next_deferred_late_wake(self, report_date, *, now):
        items = self._late_for_day(report_date)
        if not items:
            return None
        opening = self.next_opening_wake(report_date, now=now)
        return min(self._late_wake(item, opening, now) for item in items)

    def dispatch_deferred_late(self, report_date, *, now):
        if not self._late_for_day(report_date):
            return []
        outcomes = []
        with self._locked(report_date):
            clock = self.live_clock or self.clock
            now = max(now, clock())
            current = self._current(report_date)
            current_plan = current[0] if current else None
            if current_plan is not None and not self.check_plan(
                current_plan, report_date,
            ):
                current_plan = None
            opening = (self.next_opening_wake(report_date, now=now)
                       if current_plan is not None else None)
            for pending in self._late_for_day(report_date):
                now = max(now, clock())
                same_plan = (
                    current_plan is not None and current_plan["id"] == pending.plan_id
                )
                expired = now >= pending.deadline
                if same_plan and self._late_wake(pending, opening, now) > now:
                    continue
                if not same_plan or expired:
                    pending.authorization.consumed = True
                    if same_plan:
                        outcome = self._expire_deferred_late(
                            report_date, current_plan, pending,
                        )
                        if outcome is not None:
                            outcomes.append(outcome)
                with self._decision_queue_lock:
                    del self._deferred_late[(report_date, pending.item_id)]
                if not same_plan or expired:
                    continue
                with self._live(
                    pending.scope, report_date, reply=pending.reply,
                ) as entry:
                    if not entry.adopt_late_authorization(pending.authorization):
                        continue
                    call_now = max(now, clock())
                    if call_now >= pending.deadline:
                        if self.check_plan(current_plan, report_date):
                            outcome = self._expire_deferred_late(
                                report_date, current_plan, pending,
                            )
                            if outcome is not None:
                                outcomes.append(outcome)
                        continue
                    submitted = entry.submit(
                        pending.plan_id, now=call_now, item=pending.item_id,
                        late_reply=pending.reply, deadline_cap=pending.deadline,
                    )
                    outcomes.extend(submitted)
                    if any(row["state"] in {"active", "unknown", "filled"}
                           for row in submitted):
                        entry.reconcile(
                            pending.plan_id, now=max(now, clock()),
                            items={pending.item_id}, pending_only=True,
                        )
            if dispatch_mutated(outcomes):
                self._invalidate_plan_display(report_date)
        return outcomes

    def _expire_deferred_late(self, report_date, plan, pending):
        entry = self._entry(pending.scope, report_date)
        line = next(line for line in plan["lines"] if line["item"] == pending.item_id)
        with transaction(self.database) as store:
            if (
                entry.attempt(store, line) is None
                and entry.decision(store, pending.plan_id, line) is None
            ):
                return entry.finalize(
                    store, pending.plan_id, line, "late_dispatch_deadline",
                )

    def _try_refresh_report(self, report_date, now):
        try:
            self.refresh_report(report_date, now=now)
        except Exception:
            self.pending_display_refreshes.add(report_date)
            return False
        self.pending_display_refreshes.discard(report_date)
        return True

    def refresh_report(self, report_date, *, now=None):
        now = now if now is not None else self.clock()
        with self.refresh_locks[report_date]:
            with self.display_cache_lock:
                self.synced_plans.pop(report_date, None)
                generation = self.display_generations[report_date]
            previous = self._current(report_date)
            if self.live_clock:
                now = max(now, self.live_clock())
            refreshed = refresh_report(
                self.config.data_root,
                report_date,
                self._release_for_report(report_date),
                now,
            )
            persisted = self._current(report_date)
            if (
                persisted is not None and previous is not None
                and persisted[0]["id"] == previous[0]["id"]
                and (
                    refreshed is None
                    or refreshed.get("revision") == persisted[0]["report_version"]
                )
            ):
                # Dispatch may invalidate the display while the renderer is writing.
                with self.display_cache_lock:
                    if self.display_generations[report_date] == generation:
                        plan = persisted[0]
                        self.synced_plans[report_date] = (
                            plan["report_version"], plan["id"],
                        )
            return refreshed

    def next_opening_wake(self, report_day, *, now=None):
        now = now if now is not None else self.clock()
        current = self._current(report_day)
        if current is None:
            return None
        plan, _ = current
        scope = self._service_scope(report_day) | {
            "owner": plan["owner"], "id": plan["session"],
        }
        entry = self._entry(scope, report_day)
        return min(entry.approved_openings(plan["id"], now=now), default=None)

    def dispatch_due_openings(self, report_day, *, now=None, refresh=True):
        now = now if now is not None else self.clock()
        with self._locked(report_day):
            if self.live_clock:
                now = max(now, self.live_clock())
            current = self._current(report_day)
            if current is None or not self.check_plan(current[0], report_day):
                return []
            plan, _ = current
            scope = self._plan_scope(
                report_day, plan, target_revision=plan["report_version"],
            )
            projected = self._entry(scope, report_day)
            with readonly_store(self.database) as store:
                store.row_factory = Row
                approvals = projected.approvals(store, plan["id"])
                due = [
                    line
                    for line in plan["lines"]
                    if (approval := approvals.get(line["item"])) is not None
                    and quantity_decimal(approval["quantity"]) > 0
                    and instant(approval["at"]) < (opens := instant(line["opens_at"]))
                    and opens <= now <= opens + OPEN_WAKE_SLACK
                    and projected.attempt(store, line) is None
                    and projected.decision(store, plan["id"], line) is None
                ]
            outcomes = []
            if due:
                with self._live(scope, report_day) as entry:
                    for line in due:
                        outcomes.extend(
                            entry.submit(
                                plan["id"],
                                now=now,
                                item=line["item"],
                                opening=instant(line["opens_at"]),
                            )
                        )
                    pending = {
                        row["item"]
                        for row in outcomes
                        if row["state"] in {"active", "unknown", "filled"}
                    }
                    if pending:
                        entry.reconcile(
                            plan["id"], now=now, items=pending, pending_only=True
                        )
            changed = dispatch_mutated(outcomes)
            if changed:
                self._invalidate_plan_display(report_day)
        if refresh and changed:
            self.refresh_report(report_day, now=now)
        return outcomes

    def _pending_receipts(self, report_day):
        with readonly_store(self.database) as store:
            if store is None:
                return {}
            store.row_factory = Row
            pending = defaultdict(dict)
            for row in store.execute(
                """SELECT a.* FROM attempts a JOIN plans p ON a.plan = p.id
                   WHERE p.report_day = ? AND (a.state IN ('active', 'unknown')
                       OR (a.state = 'filled' AND a.reconciled IS NULL))""",
                (report_day,),
            ):
                pending[row["plan"]][row["item"]] = (
                    row["state"],
                    row["filled"],
                    row["filled_notional"],
                    row["reason"],
                    row["reconciled"],
                )
            return pending

    def pending_receipt_days(self):
        with readonly_store(self.database) as store:
            if store is None:
                return set()
            return {row[0] for row in store.execute(
                """SELECT DISTINCT p.report_day FROM attempts a
                   JOIN plans p ON a.plan=p.id
                   WHERE a.state IN ('active', 'unknown')
                      OR (a.state='filled' AND a.reconciled IS NULL)""",
            )}

    def reconcile_active_orders(self, report_day, *, now=None):
        """Refresh and report whether a tracked receipt changed."""
        now = now if now is not None else self.clock()
        before = self._pending_receipts(report_day)
        if not before:
            return False
        with readonly_store(self.database) as store:
            plans = [
                json.loads(row[0])
                for row in store.execute(
                    "SELECT body FROM plans WHERE report_day = ?",
                    (report_day,),
                )
            ]
        for plan in plans:
            if plan["id"] not in before:
                continue
            # Read the original order even after a revision or owner transfer.
            scope = {
                "owner": plan["owner"],
                "id": plan["session"],
                "date": report_day,
                "kind": "scheduled",
                "author": "Ray",
            }
            with self._live(scope, report_day) as entry:
                entry.reconcile(
                    plan["id"],
                    now=now,
                    items=set(before[plan["id"]]),
                    pending_only=True,
                    include_post_close=True,
                )
        changed = self._pending_receipts(report_day) != before
        if changed:
            self._invalidate_plan_display(report_day)
            self._try_refresh_report(report_day, now)
        return changed


def dispatch_mutated(outcomes):
    return any(
        row["state"] != "pending"
        and (row["state"], row.get("reason")) != ("skipped", WAVE_REASON)
        for row in outcomes
    )


def _threshold_direction(row):
    strength = decimal(row.get("strength"))
    if strength is None:
        return None
    for direction, reaches_threshold in (
        ("long", strength >= 80),
        ("short", strength <= 20),
    ):
        if reaches_threshold and parent_temperature_direction_ok(
            row.get("temperature"), direction, row
        ):
            return direction
    return None


def _cutoff_readings(records, parent, cutoff):
    return sorted(
        (
            record
            for record in records
            if record.get("group") == parent["name"]
            and record.get("row_date", parent["row_date"]) == parent["row_date"]
            and (
                "version_key" not in parent
                or same_class_version(
                    record.get("version"), record.get("row_date"),
                    parent["version_key"],
                    parent.get("version_row_date", parent["row_date"]),
                )
            )
            and (at := instant(record.get("observed_at"))) is not None
            and cutoff is not None
            and at <= cutoff
            and ("changed_at" not in parent or at >= parent["changed_at"])
        ),
        key=lambda record: instant(record["observed_at"]),
    )


def _children_complete(pool, scan, parent, cutoff, direction, *, later_manifests=()):
    kind = "subpool" if scan.get("subpool_directory") else "series"
    leaves = _cutoff_readings(pool.get(f"{kind}_observations", ()), parent, cutoff)
    return confirmed_children(
        scan, direction, leaves, later_manifests=later_manifests,
    ) is not None


def _newer_member_readings(pools, name, observed, cutoff):
    return (
        record
        for pool in pools
        for record in pool.get("member_observations", ())
        if record.get("group") == name
        and (at := instant(record.get("observed_at"))) is not None
        and observed <= at <= cutoff
    )


def _directory_has_unproven_rows(scan):
    if not scan.get("subpool_directory"):
        return False
    if scan.get("missing_date_proof_members"):
        return True
    declared = scan.get("member_targets")
    if not isinstance(declared, dict):
        return False
    row_date = scan.get("row_date") or ""
    lagging = scan.get("lagging_composite") is True or (
        scan.get("market") is None
        and any(
            isinstance(target, str) and target > row_date
            for target in declared.values()
        )
    )
    declares_member_targets = any(name != "BOARD" for name in declared)
    for member in scan.get("members", ()):
        if not isinstance(member, dict):
            continue
        matched, expected = resolve_directory_member_target(
            declared, member.get("market"),
        )
        if matched:
            if expected is None:
                return True
        elif declares_member_targets and (not member.get("data_date") or lagging):
            return True
    return False


def _continuing_manifests(scan, pools, cutoff):
    """Keep the manifest binding only across compatible partial readings."""
    latest = instant(scan["observed_at"])
    seen = {latest: scan}
    later_manifests = []
    for later in _newer_member_readings(pools, scan["group"], latest, cutoff):
        at = instant(later["observed_at"])
        if later == seen.get(at):
            continue
        if (
            at in seen or later.get("complete") is not False or later.get("withdrawn")
            or _directory_has_unproven_rows(later)
            or scan_has_identity_conflict(later)
            or not same_scan_version(later, scan)
            or any(later.get(field) != scan.get(field) for field in (
                "row_date", "member_targets", "directory_group",
                "breadcrumb", "subpool_directory",
            ))
        ):
            return None
        seen[at] = later
        later_manifests.append(later)
    return later_manifests


def _drill_complete(parent, direction, group, pools, cutoff, *, frozen_visual=None):
    if group.get("direct_partial_note"):
        return False
    if group.get("name") == "BTC" and group.get("class_source") == "daily_class_json":
        return (group.get("coverage") or {}).get("state") == "complete"
    # The frozen report already judged every reading up to its cutoff.
    if group.get("name") != "BTC" and (coverage := group.get("coverage")):
        return coverage.get("state") == "complete"
    scans = [
        (scan, pool)
        for pool in pools
        for scan in _cutoff_readings(
            pool.get("member_observations", ()), parent, cutoff
        )
    ]
    if scans:
        scan, pool = max(scans, key=lambda pair: instant(pair[0]["observed_at"]))
        later_manifests = []
        resume_manifest = frozen_visual is None and scan.get("complete") is not True
        if resume_manifest:
            complete = [
                (reading, source) for reading, source in scans
                if reading.get("complete") is True
            ]
            if not complete:
                return False
            scan, pool = max(
                complete, key=lambda pair: instant(pair[0]["observed_at"]),
            )
        latest = instant(scan["observed_at"])
        if frozen_visual is None:
            if scan.get("subpool_directory") or required_children(
                scan, direction, "series",
            ):
                later_manifests = _continuing_manifests(scan, pools, cutoff)
                if later_manifests is None:
                    return False
            elif resume_manifest:
                return False
        if frozen_visual is not None and any(
            other != scan for other in _newer_member_readings(
                pools, parent["name"], latest, cutoff,
            )
        ):
            return False
        return (
            scan.get("complete") is True
            and not _directory_has_unproven_rows(scan)
            and not scan_has_identity_conflict(scan)
            and not scan.get("withdrawn")
            and not any(
                instant(other["observed_at"]) == latest and other != scan
                for other, _ in scans
            )
            and _children_complete(
                pool, scan, parent, cutoff, direction, later_manifests=later_manifests,
            )
        )
    if frozen_visual is not None:
        return frozen_visual
    if "changed_at" in parent:
        return False
    note = group.get("coverage_note") or ""
    return bool(
        (group.get("coverage") or {}).get("state") == "complete"
        or group.get("direct")
        or (
            not any(marker in note for marker in ("待核", "待完成"))
            and any(
                marker in note for marker in ("无方向标签命中", "信号零命中", "未见")
            )
        )
        or group.get("searchable")
    )


def wave_pool_paths(evidence, report_date, launch):
    directory = evidence / report_date
    daily = directory / "pool"
    if daily_pool_has_records(daily):
        return [daily]
    glob = (
        f"visual-evidence-pool-{launch}.json"
        if launch
        else "visual-evidence-pool-*.json"
    )
    return sorted(directory.glob(glob))


def _board_time(raw, start, end):
    normalized = instant(raw)
    if normalized is not None:
        return normalized
    if not isinstance(raw, str):
        return None
    if not (
        match := re.fullmatch(
            r"(\d{1,2})[/-](\d{1,2})\s+(\d{1,2}):(\d{2})", raw.strip()
        )
    ):
        return None
    month, day_number, hour, minute = map(int, match.groups())
    for year in sorted({start.year, end.year}):
        try:
            reading = datetime(year, month, day_number, hour, minute, tzinfo=TAIPEI)
        except ValueError:
            continue
        if start <= reading < end or reading.date() in (start.date(), end.date()):
            return reading
    return None


def _board_page(board, start, end):
    return _board_time(board.get("page_timestamp"), start, end) or _board_time(
        board.get("page_time_iso"), start, end
    )


def _archived_class_key(row, page_key):
    if text(row.get("version")) and ("source" not in row or text(row.get("source"))):
        return ["class", row["version"]]
    return ["page", page_key] if page_key is not None else None


def _archived_strength(row):
    raw = str(row.get("strength")).removesuffix(" / 100")
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", raw):
        if (strength := decimal(raw)) is not None and strength <= 100:
            return strength
    return None


def _same_page_archived_subset(board, baseline):
    if (
        board.get("header_count") not in (None, baseline.get("header_count"))
        or board.get("removed_count") not in (None, baseline.get("removed_count") or 0)
    ):
        return False
    previous_rows = {
        row["name"]: row
        for row in baseline.get("rows", ())
        if isinstance(row, dict) and text(row.get("name"))
    }
    page = baseline.get("page_timestamp")
    for row in board.get("rows", ()):
        old = (
            previous_rows.get(row["name"])
            if isinstance(row, dict) and text(row.get("name")) else None
        )
        if old is None:
            return False
        strength = _archived_strength(row)
        valid, signals = parse_row_signals(row)
        old_valid, old_signals = parse_row_signals(old)
        if (
            _archived_class_key(row, page) != _archived_class_key(old, page)
            or row.get("row_date") not in (None, old.get("row_date"))
            or (text(row.get("market")) and row["market"] != old.get("market"))
            or ("indicator" in row and row["indicator"] != old.get("indicator"))
            or ("temperature" in row) != ("temperature" in old)
            or row.get("temperature") != old.get("temperature")
            or not (valid and old_valid and signals == old_signals)
            or (strength is not None and strength != _archived_strength(old))
        ):
            return False
    return True


def _archived_parents(boards, start, end):
    facts = {}
    baseline = None
    for observed_at, board in boards:
        page = _board_page(board, start, end)
        if board.get("complete") is True:
            baseline = board
        elif (
            baseline is not None and page is not None
            and page == _board_page(baseline, start, end)
            and _same_page_archived_subset(board, baseline)
        ):
            continue
        else:
            baseline = None
        page_timestamp = board.get("page_timestamp")
        page_key = (
            page_timestamp if instant(page_timestamp) is not None
            else page.astimezone(TAIPEI).isoformat() if page is not None
            else None
        )
        for row in board.get("rows", ()):
            if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                continue
            name = row["name"]
            previous, changed_at = facts.get(name, ({}, observed_at))
            row_date = day(row.get("row_date"))
            strength = _archived_strength(row)
            temperature = row.get("temperature")
            valid, signals = parse_row_signals(row)
            disqualified = (
                not valid
                and any(row.get(field) is not None for field in ("signals", "labels"))
            ) or (
                temperature in TEMPERATURES and not any(
                    parent_temperature_direction_ok(temperature, side, row)
                    for side in ("long", "short")
                )
            )
            usable = board.get("complete") is True or (
                row_date is not None and (
                    strength is not None or (
                        text(row.get("source"))
                        and row.get("indicator") != "flashing_yellow" and disqualified
                    )
                )
            )
            if not usable and previous:
                continue
            updates = {}
            if version_key := _archived_class_key(row, page_key):
                updates["version_key"] = version_key
                updates["version_row_date"] = row.get("row_date")
            if row_date is not None:
                updates["row_date"] = row["row_date"]
            if strength is not None:
                updates["strength"] = strength
            if temperature in TEMPERATURES:
                updates["temperature"] = temperature
            if valid and signals is not None:
                updates["signals"] = signals
            for key in ("market", "indicator"):
                if text(row.get(key)):
                    updates[key] = row[key]
            if (
                version_key and "version_key" in previous and not same_class_version(
                    previous["version_key"], previous["version_row_date"],
                    version_key, row.get("row_date"),
                )
                or row_date and previous.get("row_date") not in (None, row["row_date"])
            ):
                changed_at = observed_at
            facts[name] = (previous | updates, changed_at)
    return {
        name: {
            "version_key": merged["version_key"],
            "version_row_date": merged["version_row_date"],
            "changed_at": changed_at,
        }
        for name, (merged, changed_at) in facts.items()
        if "version_key" in merged
    }


def _retained_parent_unchanged(original, captured_at, boards, start, end):
    for observed, board in boards:
        if observed < captured_at:
            continue
        rows = [
            row
            for row in board.get("rows", ())
            if isinstance(row, dict) and row.get("name") == original["name"]
        ]
        if not rows and board.get("complete") is not True:
            continue
        if len(rows) != 1:
            return False
        [row] = rows
        page = _board_page(board, start, end)
        key = _archived_class_key(
            row, page.astimezone(TAIPEI).isoformat() if page else None
        )
        if (
            not same_class_version(
                key, row.get("row_date"), original["version_key"], original["row_date"],
            )
            or ("row_date" in row and row["row_date"] != original["row_date"])
            or (
                "market" in row
                and cash_calendar_market(row["market"])
                != cash_calendar_market(original["market"])
            )
            or row.get("indicator") == "flashing_yellow"
            or row.get("withdrawn")
            or row.get("removed")
            or row.get("pending_rescan")
        ):
            return False
    return True


def _retained_children_unchanged(proof, pools, cutoff):
    manifest, direction, original = proof.manifest, proof.direction, proof.children
    if any(
        other != manifest for other in _newer_member_readings(
            pools, proof.parent["name"], proof.observed_at, cutoff,
        )
    ):
        return False
    later = [
        leaf
        for pool in pools
        for leaf in pool.get(proof.child_bucket, ())
        if leaf.get("group") == proof.parent["name"]
        and (stamp := instant(leaf.get("observed_at"))) is not None
        and stamp <= cutoff
    ]
    initial = confirmed_children(manifest, direction, original)
    current = confirmed_children(manifest, direction, [*original, *later])
    if current is None or initial is None:
        return False
    # A new complete scan cannot change the leaf facts in a frozen revision.
    return all(
        current[name].get("members") == leaf.get("members")
        for name, leaf in initial.items()
    )


def _inspection_exits(artifacts, directory):
    projection, selection, info = artifacts
    try:
        rows = retained_exits(projection, selection, info, directory / info["revision"])
    except (AttributeError, IndexError, KeyError, OSError, TypeError, ValueError):
        document = selection.get("held_exits")
        rows = document.get("rows") if isinstance(document, dict) else None
        return normalize_exit_rows(rows, verified=False)
    return normalize_exit_rows(rows)


def _wave_exits(artifacts, directory):
    exits = _inspection_exits(artifacts, directory)
    return any(row.get("state") == "due" for row in exits), sorted(
        {row["code"] for row in exits if row.get("state") == "pending"}
    )


def _has_ready_wave_candidate(artifacts, evidence, classes):
    if not classes:
        return False
    report, selection, info = artifacts
    try:
        rows = retained_bridge(report, selection, info, evidence, for_paper=True)
        return any(
            row["group"] in classes
            and row["state"] == "qualified"
            and product_for(
                row["instrument_type"],
                BRIDGE_MARKETS.get(row["market"], row["market"]),
            )
            not in (None, "option")
            and parent_class_entry_gap(report, row) is None
            and verify_member_page_strength(report, selection, row, evidence)
            and previous_close_gap(report, row, evidence, defer_broker_close=True)
            is None
            for row in rows or ()
        )
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return False


def wave_readiness(report_date, artifacts, now, paths):
    """Evaluate frozen scheduled evidence without contacting a broker."""
    result = {
        "wave_ready": True,
        "openings_ready": True,
        "ready_classes": [],
        "waiting_classes": [],
        "pending_drill_classes": [],
    }
    if not paths:
        return result
    projection, selection, verification = artifacts
    pools = [
        load_daily_pool(path, report_date) if path.name == "pool" else read_json(path)
        for path in paths
    ]
    cutoff = instant(verification.get("cutoff"))
    report_day = day(report_date)
    midnight = datetime.combine(report_day, time(0), TAIPEI)
    start, end = midnight - timedelta(hours=8), midnight + timedelta(hours=16)
    boards = sorted(
        (
            (observed, board)
            for pool in pools
            for board in pool.get("board_observations", ())
            if isinstance(board, dict)
            and cutoff is not None
            and (observed := instant(board.get("observed_at"))) is not None
            and observed <= cutoff
        ),
        key=lambda item: (_board_page(item[1], start, end) or item[0], item[0]),
    )
    latest = boards[-1][1] if boards else {}
    parents = _archived_parents(boards, start, end)
    collection = projection.get("collection") or {}
    rows = (collection.get("parent_board") or {}).get("groups", ())
    evidence_day = paths[0].parent
    visual = verified_visual_classes(evidence_day, selection, cutoff, rows)
    visual_ready = {
        name
        for name, proof in visual.items()
        if _retained_parent_unchanged(
            proof.parent, proof.observed_at, boards, start, end
        )
        and _retained_children_unchanged(proof, pools, cutoff)
    }
    visual_classes = visual.keys() | set(selection.get("visual_rebound_classes") or ())
    targets = {
        cash_calendar_market(market): date
        for market, date in builtin_applicability(report_date)["targets"].items()
    }
    declared_targets = collection.get("targets")
    if isinstance(declared_targets, dict):
        verified_days = {
            when.isoformat()
            for name in declared_targets
            if name != "BOARD" and cash_calendar_market(name) != "CRYPTO"
            and (when := collection_target(collection, name, report_day)) is not None
        }
        board_day = collection_target(collection, "BOARD", report_day)
        composite_target = max(verified_days, default=None) or (
            board_day.isoformat() if board_day is not None else None
        )
    elif "targets" not in collection:
        composite_target = max(
            (target for target in targets.values() if target), default=None,
        )
    else:
        composite_target = None
    groups = {
        (direction, group["name"]): group
        for direction in ("long", "short")
        for group in projection.get(direction, ())
    }
    ready_threshold_classes = set()
    for row in rows:
        market, name = cash_calendar_market(row.get("market")), row["name"]
        if row.get("indicator") == "flashing_yellow":
            result["waiting_classes"].append(name)
            continue
        if row.get("market") is None:
            if "market" not in row:
                continue
            if not composite_target or row.get("row_date") != composite_target:
                result["waiting_classes"].append(name)
                continue
        elif market not in targets:
            continue
        elif (
            not targets[market]
            or row.get("row_date") != targets[market]
        ):
            result["waiting_classes"].append(name)
            continue
        direction = _threshold_direction(row)
        if direction and not _drill_complete(
            row | parents.get(name, {}),
            direction,
            groups.get((direction, name), {}),
            pools,
            cutoff,
            frozen_visual=name in visual_ready if name in visual_classes else None,
        ):
            result["pending_drill_classes"].append(name)
        else:
            result["ready_classes"].append(name)
            if direction:
                ready_threshold_classes.add(name)
    due_exit, pending = _wave_exits(artifacts, evidence_day)
    if pending:
        result["pending_exit_codes"] = pending
    due_exit = due_exit and now >= midnight
    board_timestamp = _board_time(
        latest.get("page_time_iso")
        or latest.get("page_timestamp")
        or projection.get("board_version"),
        start,
        end,
    )
    board_waiting = (
        latest.get("page_indicator") == "flashing_yellow"
        or board_timestamp is None
        or not start <= board_timestamp < end
        or (cutoff is not None and board_timestamp > cutoff)
    )
    before_fallback = cutoff is None or now - cutoff < timedelta(minutes=45)
    exit_waiting = pending and before_fallback
    drill_waiting = (
        not board_waiting
        and not exit_waiting
        and before_fallback
        and result["pending_drill_classes"]
        and not _has_ready_wave_candidate(
            artifacts, paths[0].parent.parent, ready_threshold_classes
        )
    )
    result["openings_ready"] = bool(
        not board_waiting
        and not exit_waiting
        and not drill_waiting
        and result["ready_classes"]
    )
    result["wave_ready"] = result["openings_ready"] or due_exit
    return result


def wave_allows_class(readiness, name):
    if not readiness:
        return True
    return readiness.get("openings_ready", True) and (
        not (readiness["pending_drill_classes"] or readiness["waiting_classes"])
        or name in readiness["ready_classes"]
    )


def wave_allows_line(readiness, projection, line):
    if line.get("action") in EXIT_ACTIONS or wave_allows_class(
        readiness, line.get("group")
    ):
        return True
    paths = line.get("observation_paths", ())
    return any(
        wave_allows_class(readiness, group["name"])
        and (
            path in paths
            if paths
            else (
                line.get("instrument_id") == asset.get("instrument_id")
                and line.get("direction") == direction
            )
        )
        for path, direction, group, _, asset in bridge_projection(projection)
    )


def wave_allows_plan(plan, lines, artifacts, readiness):
    projection, _, info = artifacts
    digest = sha256(
        (info["projection_sha256"] + info["selection_sha256"]).encode()
    ).hexdigest()
    return (
        plan["report_version"] == info["revision"]
        and plan["report_hash"] == digest
        and readiness["wave_ready"]
        and all(wave_allows_line(readiness, projection, line) for line in lines)
    )


def _wave_openings_unlocked(plan, projection, readiness):
    if not readiness["openings_ready"]:
        return False
    withheld = [
        row for row in (*plan.get("skipped", ()), *plan.get("observations", ()))
        if row.get("reason") == WAVE_REASON
    ]
    if any(
        row.get("group") and wave_allows_class(readiness, row["group"])
        for row in withheld
    ):
        return True
    if withheld or "observations" in plan:
        paths = {path for row in withheld for path in row.get("observation_paths", ())}
        return any(
            path in paths and wave_allows_class(readiness, group["name"])
            for path, _, group, _, _ in bridge_projection(projection)
        )

    # Older non-bridge plans dropped withheld rows before recording observations.
    skipped = plan.get("skipped", ())
    if (
        not readiness["ready_classes"] or not plan.get("held_exits")
        or any(not row.get("code") for row in skipped)
    ):
        return False
    covered_codes = {
        row["code"] for row in (*skipped, *plan.get("manual", ())) if row.get("code")
    }
    covered_instruments = {
        (line["direction"], line.get("instrument_id"))
        for line in plan["lines"] if line.get("action") not in EXIT_ACTIONS
    }
    return any(
        wave_allows_class(readiness, group["name"])
        and bool(asset.get("watch_eligible") or asset.get("eligible"))
        and asset["code"] not in covered_codes
        and (direction, asset.get("instrument_id")) not in covered_instruments
        for _, direction, group, _, asset in bridge_projection(projection)
    )


def limit_wave_candidates(report, facts, readiness):
    if wave_allows_class(readiness, None):
        return report
    if "daily_bridge_routes" in facts:
        for route in facts["daily_bridge_routes"].values():
            if not wave_allows_class(readiness, route["observation"]["group"]):
                route["reason"] = WAVE_REASON
                route.pop("manual", None)
        return report
    facts["wave_withheld"] = [
        {"code": asset["code"], "observation_paths": [path], "reason": WAVE_REASON}
        for path, _, group, _, asset in bridge_projection(report)
        if not wave_allows_class(readiness, group["name"])
    ]
    return report | {
        direction: [
            group
            if wave_allows_class(readiness, group["name"])
            else group | {"direct": [], "searchable": [], "related": []}
            for group in report.get(direction, ())
        ]
        for direction in ("long", "short")
    }
