"""Deliver and update Feishu cards for the private Trend V3 report."""

import json
import logging
import os
import sqlite3
import ssl
import stat
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256
from http.client import HTTPException
from inspect import Parameter, signature
from pathlib import Path
from threading import Lock
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from uuid import NAMESPACE_URL, uuid5

from .paper_approval import ActionSigner
from .paper_authority import private_bytes, read_json, require_private_dir
from .paper_entry import encode
from .paper_evidence import TAIPEI, day, instant
from .paper_store import readonly_store

FEISHU_BASE = "https://open.feishu.cn/open-apis"
RECEIVE_ID_TYPES = {"open_id", "user_id", "union_id", "email", "chat_id"}
RESPONSE_LIMIT = 1_000_000
STAGE_KEY = "report_date=? AND revision=? AND plan_id=? AND window_stage=?"
LEGACY_COLUMNS = (
    "report_date, revision, plan_id, window_stage, status, pending_count, "
    "items_summary, target_url, feishu_message_id, created_at, sent_at"
)
STAGE_COLUMNS = ("report_date", "revision", "plan_id", "window_stage")
SELECT_STAGE = f"SELECT status FROM feishu_notifications WHERE {STAGE_KEY}"
SELECT_PARTS = f"SELECT * FROM feishu_interactive_cards WHERE {STAGE_KEY}"
CREATE_LEGACY = """
    CREATE TABLE IF NOT EXISTS feishu_notifications (
        report_date TEXT NOT NULL,
        revision TEXT NOT NULL,
        plan_id TEXT NOT NULL,
        window_stage TEXT NOT NULL
            CHECK(window_stage IN ('planning_only', 'execution')),
        status TEXT NOT NULL,
        pending_count INTEGER NOT NULL,
        items_summary TEXT NOT NULL,
        target_url TEXT NOT NULL,
        feishu_message_id TEXT,
        created_at TEXT NOT NULL,
        sent_at TEXT,
        PRIMARY KEY (report_date, revision, plan_id, window_stage)
    )
"""
CARD_LIMIT = 24_000
MESSAGE_LIMIT = 30_000
LOGGER = logging.getLogger(__name__)


class NotificationError(Exception):
    """Feishu did not confirm delivery."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json_https(url, body, headers, timeout, *, method="POST"):
    request = Request(
        url,
        data=encode(body).encode(),
        method=method,
        headers={"Content-Type": "application/json"} | headers,
    )
    opener = build_opener(
        NoRedirect(), HTTPSHandler(context=ssl.create_default_context())
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(RESPONSE_LIMIT + 1)
    except HTTPException:
        raise NotificationError("Feishu HTTP response is unavailable") from None
    if len(raw) > RESPONSE_LIMIT:
        raise NotificationError("Feishu response exceeds the supported size")
    return json.loads(raw)


post_json_https = request_json_https


def report_url(config, signer, report_date, *, now):
    base = config.external_base_url
    if base is None:
        host = config.bind_host
        if ":" in host:
            host = f"[{host}]"
        base = f"http://{host}:{config.bind_port}"
    token = signer.sign_grant(
        report_date=report_date,
        issued_at=now,
        expires_at=now + timedelta(seconds=config.grant_ttl_seconds),
    )
    return f"{base}/reports/{report_date}?{urlencode({'grant': token})}"


class InteractiveNotificationStore:
    def __init__(self, root):
        self.path = root / "reports/_evidence/.paper-entry/interactive.sqlite3"

    @staticmethod
    def _table_exists(db, name):
        return db is not None and db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name=?", (name,)
        ).fetchone() is not None

    @staticmethod
    def _has_preview_columns(db):
        return db is not None and any(
            row[1] == "ready_classes_json"
            for row in db.execute("PRAGMA table_info(feishu_notifications)")
        )

    @classmethod
    def _needs_rendered_state(cls, db):
        return cls._table_exists(db, "feishu_interactive_cards") and not any(
            row[1] == "rendered_state"
            for row in db.execute("PRAGMA table_info(feishu_interactive_cards)")
        )

    @contextmanager
    def _read(self):
        with readonly_store(self.path) as db:
            if not (self._has_preview_columns(db) or self._needs_rendered_state(db)):
                if db is not None:
                    db.row_factory = sqlite3.Row
                yield db
                return
        # Repair the preview schema before looking up any live card or stage.
        with self.transaction():
            pass
        with readonly_store(self.path) as db:
            db.row_factory = sqlite3.Row
            yield db

    def _stage(self, db, key):
        parts = (
            db.execute(f"{SELECT_PARTS} ORDER BY part_index", key).fetchall()
            if self._table_exists(db, "feishu_interactive_cards")
            else []
        )
        if parts:
            return False, [
                row for row in parts
                if row["status"] == "pending" and row["superseded_by"] is None
            ]
        stage = (
            db.execute(SELECT_STAGE, key).fetchone()
            if self._table_exists(db, "feishu_notifications")
            else None
        )
        return stage is None or stage["status"] == "sent", []

    def stage(self, key):
        with self._read() as db:
            return self._stage(db, key)

    def confirmed_parts(self, key):
        with self._read() as db:
            if not self._table_exists(db, "feishu_interactive_cards"):
                return []
            return db.execute(
                f"{SELECT_PARTS} AND status='sent' "
                "AND superseded_by IS NULL ORDER BY part_index",
                key,
            ).fetchall()

    def has_new_classes(self, date, ready_classes):
        with self._read() as db:
            return (
                self._new_classes(db, date, ready_classes)
                if self._table_exists(db, "feishu_interactive_cards")
                else bool(ready_classes)
            )

    def sent_parts(self, date, *, before=None):
        with self._read() as db:
            if not self._table_exists(db, "feishu_interactive_cards"):
                return []
            query = (
                "SELECT * FROM feishu_interactive_cards "
                "WHERE report_date=? AND status='sent' AND superseded_by IS NULL"
            )
            values = (date,)
            if before is not None:
                query += (
                    " AND rowid < (SELECT MIN(rowid) FROM feishu_interactive_cards "
                    f"WHERE {STAGE_KEY})"
                )
                values += before
            return db.execute(f"{query} ORDER BY rowid DESC", values).fetchall()

    @staticmethod
    def _new_classes(db, date, ready_classes):
        seen = {
            group
            for (data,) in db.execute(
                "SELECT DISTINCT ready_classes_json FROM feishu_interactive_cards "
                "WHERE report_date=? AND status!='pending'",
                (date,),
            )
            for group in json.loads(data)
        }
        return bool(ready_classes - seen)

    def begin(self, key, rows, url, ready_classes, part_items, now):
        with self.transaction() as db:
            if not self._stage(db, key)[0] or (
                not rows and not self._new_classes(db, key[0], ready_classes)
            ):
                return False
            summary = encode([
                {
                    name: item.get(name)
                    for name in ("code", "direction_label", "route_label", "quantity")
                }
                for item in rows
            ])
            db.execute(f"DELETE FROM feishu_notifications WHERE {STAGE_KEY}", key)
            db.execute(
                f"INSERT INTO feishu_notifications ({LEGACY_COLUMNS}) "
                "VALUES (?, ?, ?, ?, 'unknown', ?, ?, ?, NULL, ?, NULL)",
                (*key, len(rows), summary, url, now.isoformat()),
            )
            db.executemany(
                "INSERT INTO feishu_interactive_cards VALUES "
                "(?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, ?, NULL, NULL)",
                (
                    (
                        *key, index, len(part_items),
                        "pending" if index else "unknown", encode(items),
                        encode(sorted(ready_classes)), now.isoformat(),
                    )
                    for index, items in enumerate(part_items)
                ),
            )
            return True

    @staticmethod
    def _merged_ready_classes(db, match, params, ready_classes):
        if not ready_classes:
            return None
        row = db.execute(
            f"SELECT ready_classes_json FROM feishu_interactive_cards WHERE {match}",
            params,
        ).fetchone()
        if row is None:
            return None
        previous = set(json.loads(row["ready_classes_json"] or "[]"))
        return encode(sorted(previous | set(ready_classes)))

    def reserve(self, key, index, now, *, ready_classes=()):
        match = (
            f"{STAGE_KEY} AND part_index=? "
            "AND status='pending' AND superseded_by IS NULL"
        )
        params = (*key, index)
        with self.transaction() as db:
            announced = self._merged_ready_classes(db, match, params, ready_classes)
            return db.execute(
                "UPDATE feishu_interactive_cards SET status='unknown', created_at=?, "
                f"ready_classes_json=COALESCE(?, ready_classes_json) WHERE {match}",
                (now.isoformat(), announced, *params),
            ).rowcount == 1

    def defer_unposted(self, key, index):
        """Release a reservation when this sender has not attempted the POST."""
        with self.transaction() as db:
            db.execute(
                "UPDATE feishu_interactive_cards SET status='pending' "
                f"WHERE {STAGE_KEY} AND part_index=? AND status='unknown' "
                "AND feishu_message_id IS NULL AND superseded_by IS NULL",
                (*key, index),
            )

    def confirm(self, key, index, message_id, now, rendered_state, *, ready_classes):
        match = f"{STAGE_KEY} AND part_index=? AND status='unknown'"
        params = (*key, index)
        with self.transaction() as db:
            announced = self._merged_ready_classes(db, match, params, ready_classes)
            db.execute(
                "UPDATE feishu_interactive_cards "
                "SET status='sent', feishu_message_id=?, sent_at=?, rendered_state=?, "
                f"ready_classes_json=COALESCE(?, ready_classes_json) WHERE {match}",
                (message_id, now.isoformat(), rendered_state, announced, *params),
            )
            if db.execute(
                f"{SELECT_PARTS} AND status!='sent' LIMIT 1", key
            ).fetchone() is None:
                first = db.execute(f"{SELECT_PARTS} AND part_index=0", key).fetchone()
                db.execute(
                    "UPDATE feishu_notifications "
                    "SET status='sent', feishu_message_id=?, sent_at=? "
                    f"WHERE {STAGE_KEY}",
                    (first["feishu_message_id"], now.isoformat(), *key),
                )

    def record_state(
        self, key, index, message_id, rendered_state, *, ready_classes=None,
    ):
        match = (
            f"{STAGE_KEY} AND part_index=? AND feishu_message_id=? "
            "AND status='sent' AND superseded_by IS NULL"
        )
        params = (*key, index, message_id)
        with self.transaction() as db:
            announced = None
            if rendered_state is not None:
                announced = self._merged_ready_classes(db, match, params, ready_classes)
            db.execute(
                "UPDATE feishu_interactive_cards SET rendered_state=?, "
                f"ready_classes_json=COALESCE(?, ready_classes_json) WHERE {match}",
                (rendered_state, announced, *params),
            )

    def supersede(self, row, revision, rendered_state):
        with self.transaction() as db:
            db.execute(
                "UPDATE feishu_interactive_cards SET superseded_by=?, "
                "rendered_state=CASE WHEN part_index=? THEN ? ELSE rendered_state END "
                f"WHERE {STAGE_KEY} AND (part_index=? OR status='pending')",
                (
                    revision, row["part_index"], rendered_state,
                    *_stage_key(row), row["part_index"],
                ),
            )

    @staticmethod
    def _migrate_preview(db):
        # The preview sent in order and saved each confirmed ID before the next POST.
        # Only the first unconfirmed part can have been attempted.
        db.execute(
            "ALTER TABLE feishu_notifications RENAME TO feishu_notifications_preview"
        )
        db.execute(CREATE_LEGACY)
        db.execute(
            f"INSERT INTO feishu_notifications ({LEGACY_COLUMNS}) "
            f"SELECT {LEGACY_COLUMNS} FROM feishu_notifications_preview ORDER BY rowid"
        )
        preview = db.execute(
            "SELECT * FROM feishu_notifications_preview ORDER BY rowid"
        )
        for row in map(dict, preview):
            msg_type = row.get("msg_type")
            if msg_type != "interactive" and (
                msg_type is not None or row["ready_classes_json"] is None
            ):
                continue
            parts = json.loads(row.get("part_items_json") or "[null]")
            ids = json.loads(row.get("feishu_message_ids_json") or "[]")
            if not ids and row["feishu_message_id"]:
                ids = [row["feishu_message_id"]]
            db.executemany(
                "INSERT INTO feishu_interactive_cards VALUES (?, ?, ?, ?, ?, ?, ?, "
                "?, ?, ?, ?, ?, ?, NULL)",
                (
                    (
                        *_stage_key(row), index, len(parts),
                        "sent" if index < len(ids) else
                        "unknown" if index == len(ids) else "pending",
                        ids[index] if index < len(ids) else None,
                        encode(items), row["ready_classes_json"] or "[]",
                        row["superseded_by"], row["created_at"], row["sent_at"],
                    )
                    for index, items in enumerate(parts)
                ),
            )
        db.execute("DROP TABLE feishu_notifications_preview")

    @contextmanager
    def transaction(self):
        directory = self.path.parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        require_private_dir(directory)
        if directory.resolve() != directory:
            raise PermissionError(
                "interactive notification directory must be canonical"
            )
        fd = os.open(
            self.path,
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600,
        )
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_nlink != 1
                or info.st_mode & 0o077
            ):
                raise PermissionError(
                    "interactive notifications must be owned and private"
                )
            connection = sqlite3.connect(self.path, timeout=25, isolation_level=None)
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.row_factory = sqlite3.Row
                connection.execute(CREATE_LEGACY)
                connection.execute("""
                    CREATE TABLE IF NOT EXISTS feishu_interactive_cards (
                        report_date TEXT NOT NULL,
                        revision TEXT NOT NULL,
                        plan_id TEXT NOT NULL,
                        window_stage TEXT NOT NULL,
                        part_index INTEGER NOT NULL,
                        part_count INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        feishu_message_id TEXT,
                        item_keys_json TEXT NOT NULL,
                        ready_classes_json TEXT NOT NULL,
                        superseded_by TEXT,
                        created_at TEXT NOT NULL,
                        sent_at TEXT,
                        rendered_state TEXT,
                        PRIMARY KEY (
                            report_date, revision, plan_id, window_stage, part_index
                        )
                    )
                """)
                if self._needs_rendered_state(connection):
                    connection.execute(
                        "ALTER TABLE feishu_interactive_cards "
                        "ADD COLUMN rendered_state TEXT"
                    )
                if self._has_preview_columns(connection):
                    self._migrate_preview(connection)
                yield connection
                connection.commit()
            finally:
                connection.close()
        finally:
            os.close(fd)


class FeishuReportNotifier:
    def __init__(
        self, config, signer, *, post_json=None, request_json=None, inspect_report=None,
        clock=None,
    ):
        self.config = config
        self.signer = signer
        self.store = InteractiveNotificationStore(config.data_root)
        self.request_json = request_json or request_json_https
        self.card_updates = Lock()
        self.inspect_report = inspect_report
        owner = getattr(inspect_report, "__self__", None)
        self.clock = clock or getattr(owner, "clock", None)
        if request_json is None and post_json is not None:
            try:
                signature(post_json).bind(None, None, None, None, method="PATCH")
            except (TypeError, ValueError):

                def request(url, body, headers, timeout, *, method="POST"):
                    if method != "POST":
                        raise NotificationError("Feishu PATCH transport is unavailable")
                    return post_json(url, body, headers, timeout)

                self.request_json = request
            else:
                self.request_json = post_json

    def _current_now(self, now):
        return max(now, self.clock()) if self.clock is not None else now

    def _live_inspection(self, date, now):
        if self.clock is None:
            try:
                now_parameter = signature(self.inspect_report).parameters.get("now")
            except (TypeError, ValueError):
                now_parameter = None
            if (
                now_parameter is not None
                and now_parameter.default is not Parameter.empty
            ):
                return self.inspect_report(date)
        return self.inspect_report(date, now=now)

    def _settings(self):
        config = read_json(self.config.feishu_alert_config_path)
        if config.get("type") != "feishu_app":
            raise ValueError("Feishu app configuration is required")
        env_path = config.get("env_file", "")
        if env_path.startswith("~/"):
            env_path = self.config.home / env_path[2:]
        env = {}
        for line in private_bytes(Path(env_path), limit=65536).decode().splitlines():
            key, sep, value = line.partition("=")
            if sep:
                env[key.strip()] = value.strip().strip("'\"")
        app_id = env.get("FEISHU_APP_ID") or env.get("OPEN_TRADER_FEISHU_APP_ID")
        app_secret = env.get("FEISHU_APP_SECRET") or env.get(
            "OPEN_TRADER_FEISHU_APP_SECRET"
        )
        id_type = config.get("receive_id_type") or env.get(
            "OPEN_TRADER_FEISHU_RECEIVE_ID_TYPE"
        )
        receive_id = config.get("receive_id") or env.get(
            "OPEN_TRADER_FEISHU_RECEIVE_ID"
        )
        if (
            not app_id
            or not app_secret
            or id_type not in RECEIVE_ID_TYPES
            or not receive_id
        ):
            raise ValueError("Feishu app configuration is incomplete")
        base = config.get("base_url", FEISHU_BASE).rstrip("/")
        endpoint = urlsplit(base)
        if (
            endpoint.scheme != "https"
            or not endpoint.hostname
            or endpoint.username is not None
            or endpoint.password is not None
            or endpoint.fragment
            or endpoint.query
        ):
            raise ValueError("Feishu endpoint must be HTTPS")
        return base, app_id, app_secret, id_type, receive_id

    def _tenant_token(self, settings):
        base, app_id, secret, _, _ = settings
        try:
            auth = self.request_json(
                f"{base}/auth/v3/tenant_access_token/internal",
                {"app_id": app_id, "app_secret": secret},
                {},
                10,
            )
            token = auth.get("tenant_access_token")
            if (
                auth.get("code") not in (0, "0")
                or not isinstance(token, str)
                or not token
            ):
                raise NotificationError
            return token
        except (
            AttributeError, HTTPException, OSError, TypeError, ValueError,
            NotificationError,
        ):
            raise NotificationError("Feishu tenant token is unavailable") from None

    @staticmethod
    def _message_body(key, card, settings, part):
        _, app_id, _, id_type, receive_id = settings
        nonce = str(
            uuid5(
                NAMESPACE_URL,
                encode(["interactive", *key, app_id, id_type, receive_id, part]),
            )
        )
        return _interactive_message(encode(card), receive_id, nonce)

    def _post_message(self, body, *, settings, token):
        base, _, _, id_type, _ = settings
        try:
            response = self.request_json(
                f"{base}/im/v1/messages?{urlencode({'receive_id_type': id_type})}",
                body,
                {"Authorization": f"Bearer {token}"},
                10,
            )
            message_id = response.get("data", {}).get("message_id")
            if (
                response.get("code") not in (0, "0")
                or not isinstance(message_id, str)
                or not message_id
            ):
                raise NotificationError
            return message_id
        except (
            AttributeError, HTTPException, OSError, TypeError, ValueError,
            NotificationError,
        ):
            raise NotificationError(
                "Feishu did not confirm report notification"
            ) from None

    def _patch_message(self, message_id, card, *, settings, token):
        base = settings[0]
        content = encode(card)
        if len(content.encode()) > CARD_LIMIT:
            raise NotificationError("Feishu card update exceeds the supported size")
        try:
            response = self.request_json(
                f"{base}/im/v1/messages/{quote(message_id, safe='')}",
                {"content": content},
                {"Authorization": f"Bearer {token}"},
                10,
                method="PATCH",
            )
            if response.get("code") not in (0, "0"):
                raise NotificationError
        except (
            AttributeError, HTTPException, OSError, TypeError, ValueError,
            NotificationError,
        ):
            raise NotificationError("Feishu did not confirm the card update") from None

    def _patch_confirmed_part(
        self, key, index, message_id, card, rendered_state, *, ready_classes,
        settings, token,
    ):
        self.store.record_state(key, index, message_id, None)
        self._patch_message(message_id, card, settings=settings, token=token)
        self.store.record_state(
            key, index, message_id, rendered_state, ready_classes=ready_classes,
        )

    @staticmethod
    def _key(inspection):
        date, revision = (inspection[name] for name in ("report_date", "revision"))
        return date, revision, inspection["plan_id"] or f"noplan-{revision}"

    def _delivery_settings(self):
        try:
            return self._settings()
        except (AttributeError, OSError, TypeError, ValueError):
            raise NotificationError(
                "Feishu notification configuration is unavailable"
            ) from None

    def _notice_contents(self, inspection, target_state, fresh):
        items = inspection["items"]
        rows = [item for item in items if item["state"] == target_state]
        ready_classes = _ready_classes(inspection)
        if fresh and not rows and (
            not ready_classes
            or items and all(
                item["state"] in {"denied", "filled", "active", "queued_preopen"}
                for item in items
            )
            or not self.store.has_new_classes(inspection["report_date"], ready_classes)
        ):
            return None
        return rows, ready_classes

    def notify_if_needed(self, inspection, *, now):
        if (
            self.config.external_base_url is None
            or inspection.get("plan_id") is None
            or inspection.get("unavailable_reason")
        ):
            return None
        date, revision, plan = self._key(inspection)
        now = self._current_now(now)
        local = now.astimezone(TAIPEI)
        report_day = day(date)
        if _posting_window_open(report_day, "planning_only", now):
            stage, target_state = "planning_only", "night_planning_only"
        elif _posting_window_open(report_day, "execution", now):
            stage, target_state = "execution", "actionable"
        elif report_day == local.date() - timedelta(days=1):
            stage, target_state = "execution", None
        else:
            return None
        key = (date, revision, plan, stage)

        def posting_window_open():
            if _posting_window_open(report_day, stage, now):
                return True
            if report_day <= now.astimezone(TAIPEI).date():
                self._retire_prior_cards(key, inspection, now)
            return False

        def retire_replaced():
            self._retire_prior_cards(key, inspection, now, sync_current=False)

        fresh, pending_parts = self.store.stage(key)
        now = self._current_now(now)
        if not posting_window_open():
            return None
        if not fresh:
            latest = self._sync_confirmed_parts(key, inspection, now)
            if latest is None or not pending_parts:
                if latest is None or not self.store.confirmed_parts(key):
                    retire_replaced()
                return None
            inspection = latest
        now = self._current_now(now)
        if not posting_window_open():
            return None
        if (
            inspection.get("wave_ready") is False
            or inspection.get("display_synced") is False
        ):
            retire_replaced()
            return None
        notice = self._notice_contents(inspection, target_state, fresh)
        if notice is None:
            retire_replaced()
            return None
        settings = self._delivery_settings()
        token = self._tenant_token(settings)
        now = self._current_now(now)
        if not posting_window_open():
            return None
        if self.inspect_report is not None:
            fresh, pending_parts = self.store.stage(key)
            if not fresh:
                latest = self._sync_confirmed_parts(key, inspection, now)
                if latest is None or not pending_parts:
                    if latest is None or not self.store.confirmed_parts(key):
                        retire_replaced()
                    return None
                inspection = latest
            latest = self._inspection_for_update(date, inspection, now)
            if latest is None:
                return None
            inspection = latest
            if (
                self._key(inspection) != key[:3]
                or inspection.get("wave_ready") is False
                or inspection.get("display_synced") is False
            ):
                retire_replaced()
                return None
            notice = self._notice_contents(inspection, target_state, fresh)
            if notice is None:
                retire_replaced()
                return None
        rows, ready_classes = notice
        url = report_url(self.config, self.signer, date, now=now)
        membership = None
        if fresh:
            cards, partitions = _partition_cards(
                inspection, report_link=url, window_stage=stage,
                max_card_bytes=CARD_LIMIT,
            )
            membership = [[_item_key(item) for item in part] for part in partitions]
            outgoing = [
                (index, len(cards), member_keys, card)
                for index, (member_keys, card) in enumerate(
                    zip(membership, cards, strict=True)
                )
            ]
        else:
            outgoing = [
                (
                    part["part_index"],
                    part["part_count"],
                    keys := json.loads(part["item_keys_json"]),
                    _card_for_part(
                        inspection, keys, url, stage,
                        part["part_index"], part["part_count"],
                    ),
                )
                for part in pending_parts
            ]
        bodies = [
            self._message_body(key, card, settings, index + 1)
            for index, _, _, card in outgoing
        ]
        for body in bodies:
            _check_message_size(body)
        now = self._current_now(now)
        if not posting_window_open():
            return None
        if fresh and not self.store.begin(
            key, rows, url, ready_classes, membership, now
        ):
            return None

        first_sent = None
        for (index, count, keys, _), body in zip(outgoing, bodies, strict=True):
            already_reserved = fresh and index == 0
            part_inspection = inspection
            part_url = url
            if not already_reserved:
                now = self._current_now(now)
                if not _posting_window_open(report_day, stage, now):
                    break
                if self.inspect_report is not None:
                    part_inspection = self._inspection_for_update(date, inspection, now)
                    if (
                        part_inspection is None or self._key(part_inspection) != key[:3]
                        or part_inspection.get("wave_ready") is False
                        or part_inspection.get("display_synced") is False
                    ):
                        break
                    now = self._current_now(now)
                    part_url = report_url(self.config, self.signer, date, now=now)
                    card = _card_for_part(
                        part_inspection, keys, part_url, stage, index, count,
                    )
                    body = self._message_body(key, card, settings, index + 1)
                    _check_message_size(body)
            rendered_state = _part_rendered_state(
                part_inspection, keys, stage, index, count,
            )
            part_ready_classes = _ready_classes(part_inspection)
            now = self._current_now(now)
            if not _posting_window_open(report_day, stage, now):
                if already_reserved:
                    self.store.defer_unposted(key, index)
                break
            if not already_reserved:
                if not self.store.reserve(
                    key, index, now, ready_classes=part_ready_classes,
                ):
                    continue
                now = self._current_now(now)
                if not _posting_window_open(report_day, stage, now):
                    self.store.defer_unposted(key, index)
                    break
            message_id = self._post_message(body, settings=settings, token=token)
            with self.card_updates:
                now = self._current_now(now)
                self.store.confirm(
                    key, index, message_id, now, rendered_state,
                    ready_classes=part_ready_classes,
                )
                if first_sent is None:
                    self._supersede(key, part_url, settings=settings, token=token)
                    first_sent = message_id
                self._sync_initial_part(
                    key, index, count, keys, rendered_state, message_id, now,
                    settings=settings, token=token,
                )
        if first_sent is None:
            posting_window_open()
        return first_sent

    def _sync_confirmed_parts(self, key, inspection, now):
        with self.card_updates:
            now = self._current_now(now)
            confirmed = self.store.confirmed_parts(key)
            if not confirmed:
                return inspection
            inspection = self._inspection_for_update(key[0], inspection, now)
            if inspection is None or self._key(inspection) != key[:3]:
                return None
            prior = self.store.sent_parts(key[0], before=key)
            self._update_confirmed_parts(key, inspection, now, confirmed, prior)
        return inspection

    def _retire_prior_cards(self, key, inspection, now, *, sync_current=True):
        date = key[0]
        with self.card_updates:
            now = self._current_now(now)
            if not self.store.sent_parts(date):
                return
            inspection = self._inspection_for_update(date, inspection, now)
            if inspection is None:
                return
            key = (*self._key(inspection), key[3])
            prior = [
                row for row in self.store.sent_parts(date)
                if _stage_key(row)[:3] != key[:3]
            ]
            confirmed = self.store.confirmed_parts(key) if sync_current else ()
            self._update_confirmed_parts(key, inspection, now, confirmed, prior)

    def _inspection_for_update(self, date, inspection, now):
        try:
            if self.inspect_report is not None:
                inspection = self._live_inspection(date, now)
                if (
                    inspection.get("plan_id") is None
                    or inspection.get("unavailable_reason")
                    or self._key(inspection)[0] != date
                ):
                    return None
        except Exception:
            LOGGER.warning("Feishu maintenance inspection is unavailable (%s)", date)
            return None
        return inspection

    def _update_confirmed_parts(self, key, inspection, now, confirmed, prior):
        updates = _changed_card_parts(inspection, key[3], confirmed, now=now)
        if not updates and not prior:
            return
        url = report_url(self.config, self.signer, key[0], now=now)
        settings = self._delivery_settings()
        token = self._tenant_token(settings)
        self._supersede(key, url, settings=settings, token=token, prior=prior)
        ready_classes = _ready_classes(inspection)
        for row, keys, rendered_state in updates:
            index, count = row["part_index"], row["part_count"]
            message_id = row["feishu_message_id"]
            card = _card_for_part(inspection, keys, url, key[3], index, count)
            try:
                self._patch_confirmed_part(
                    key, index, message_id, card, rendered_state,
                    ready_classes=ready_classes, settings=settings, token=token,
                )
            except (NotificationError, OSError, sqlite3.Error):
                LOGGER.warning(
                    "Feishu maintenance card sync is unavailable (%s)", key[0],
                )
                continue

    def _sync_initial_part(
        self, key, index, count, keys, rendered_state, message_id, now, *,
        settings, token,
    ):
        if self.inspect_report is None:
            return
        date, _, _, stage = key
        now = self._current_now(now)
        try:
            latest = self._live_inspection(date, now)
            if self._key(latest) == key[:3]:
                latest_state = _part_rendered_state(latest, keys, stage, index, count)
                if _part_needs_update(rendered_state, latest_state, now):
                    url = report_url(self.config, self.signer, date, now=now)
                    updated = _card_for_part(latest, keys, url, stage, index, count)
                    self._patch_confirmed_part(
                        key, index, message_id, updated, latest_state,
                        ready_classes=_ready_classes(latest),
                        settings=settings, token=token,
                    )
        except (NotificationError, OSError, ValueError, sqlite3.Error):
            LOGGER.warning("Feishu initial card receipt sync is unavailable (%s)", date)

    def _supersede(self, key, url, *, settings, token, prior=None):
        date, revision = key[:2]
        if prior is None:
            prior = self.store.sent_parts(date, before=key)
        for row in prior:
            card = build_feishu_card(
                {"report_date": date, "revision": row["revision"]},
                report_link=url,
                window_stage=row["window_stage"],
                superseded_by=revision,
            )
            try:
                self._patch_message(
                    row["feishu_message_id"], card, settings=settings, token=token
                )
            except NotificationError:
                continue
            settled = build_feishu_card(
                {"report_date": date, "revision": row["revision"]},
                report_link="", window_stage=row["window_stage"],
                superseded_by=revision,
            )
            self.store.supersede(
                row, revision, sha256(encode(settled).encode()).hexdigest(),
            )

    def sync_latest_card(self, inspection, *, message_id=None, now):
        date = inspection["report_date"]
        with self.card_updates:
            now = self._current_now(now)
            if self.inspect_report is not None:
                inspection = self._live_inspection(date, now)
            key = self._key(inspection)
            confirmed = [
                row for row in self.store.sent_parts(date)
                if _stage_key(row)[:3] == key
            ]
            target = next(
                (
                    row for row in confirmed
                    if message_id is None or row["feishu_message_id"] == message_id
                ),
                None,
            )
            if target is None:
                return False
            stage = target["window_stage"]
            updates = _changed_card_parts(
                inspection, stage,
                (row for row in reversed(confirmed) if row["window_stage"] == stage),
                now=now,
            )
            if not updates:
                return True
            url = report_url(self.config, self.signer, date, now=now)
            settings = self._delivery_settings()
            token = self._tenant_token(settings)
            failed = False
            ready_classes = _ready_classes(inspection)
            for row, keys, rendered_state in updates:
                index, count = row["part_index"], row["part_count"]
                card = _card_for_part(inspection, keys, url, stage, index, count)
                try:
                    self._patch_confirmed_part(
                        _stage_key(row), index, row["feishu_message_id"], card,
                        rendered_state, ready_classes=ready_classes,
                        settings=settings, token=token,
                    )
                except (NotificationError, OSError, sqlite3.Error):
                    failed = True
                    continue
            if failed:
                raise NotificationError("Feishu did not confirm all card updates")
            return True


def _stage_key(row):
    return tuple(row[column] for column in STAGE_COLUMNS)


def _posting_window_open(report_day, stage, now):
    local = now.astimezone(TAIPEI)
    if stage == "planning_only":
        return report_day == local.date() + timedelta(days=1) and local.hour >= 16
    return stage == "execution" and report_day == local.date()


def _ready_classes(inspection):
    if inspection.get("openings_ready", True):
        return set(inspection.get("ready_classes") or ())
    return set()


def _check_message_size(body):
    if (
        len(body["content"].encode()) > CARD_LIMIT
        or len(encode(body).encode()) > MESSAGE_LIMIT
    ):
        raise NotificationError("Feishu message exceeds the supported size")


def _interactive_message(content, receive_id, nonce):
    return {
        "receive_id": receive_id,
        "msg_type": "interactive",
        "uuid": nonce,
        "content": content,
    }


def _item_key(item):
    return encode(
        [
            item.get("item_id"),
            item.get("group_name"),
            item.get("report_code", item.get("code")),
            item.get("observation_paths"),
            bool(item.get("is_exit")),
        ]
    )


def _part_card(inspection, items, url, stage, index, total):
    card = _build_feishu_card(
        inspection | {"items": items}, report_link=url, window_stage=stage
    )
    if total > 1:
        card["header"]["title"]["content"] += f"（{index}/{total}）"
    return card


def _items_for_part(inspection, keys):
    items = inspection["items"]
    if keys is None:
        return items
    indexed = {_item_key(item): item for item in items}
    return [indexed[key] for key in keys if key in indexed]


def _card_for_part(inspection, keys, url, stage, index, count):
    items = _items_for_part(inspection, keys)
    return _part_card(inspection, items, url, stage, index + 1, count)


def _part_state_digest(inspection, keys, stage, index, count):
    stable = inspection | {
        "items": [
            item | {
                "approve_token": bool(item.get("approve_token")),
                "deny_token": bool(item.get("deny_token")),
                "issued_at": "",
                "expires_at": "",
            }
            for item in inspection["items"]
        ],
    }
    card = _card_for_part(stable, keys, "", stage, index, count)
    return sha256(encode(card).encode()).hexdigest()


def _part_rendered_state(inspection, keys, stage, index, count):
    digest = _part_state_digest(inspection, keys, stage, index, count)
    expires = min(
        (
            expiry
            for item in _items_for_part(inspection, keys)
            if _renders_decision_buttons(inspection, stage, item)
            and (expiry := instant(item.get("expires_at"))) is not None
        ),
        default=None,
    )
    return digest if expires is None else f"{digest}@{expires.isoformat()}"


def _part_needs_update(saved, current, now):
    saved_digest, _, saved_expiration = (saved or "").partition("@")
    current_digest, _, current_expiration = current.partition("@")
    if saved_digest != current_digest:
        return True
    current_expiry = instant(current_expiration)
    if current_expiry is None:
        return False
    saved_expiry = instant(saved_expiration)
    return saved_expiry is None or (
        now >= saved_expiry and current_expiry > saved_expiry
    )


def _changed_card_parts(inspection, stage, confirmed, *, now):
    updates = []
    for row in confirmed:
        keys = json.loads(row["item_keys_json"])
        rendered_state = _part_rendered_state(
            inspection, keys, stage, row["part_index"], row["part_count"],
        )
        if _part_needs_update(row["rendered_state"], rendered_state, now):
            updates.append((row, keys, rendered_state))
    return updates


def _card_fits(card, max_card_bytes):
    content = encode(card)
    if len(content.encode()) > max_card_bytes:
        return False
    if max_card_bytes < CARD_LIMIT:
        return True
    envelope = _interactive_message(content, "x" * 64, "x" * 36)
    return len(encode(envelope).encode()) <= MESSAGE_LIMIT


def _card_headroom(inspection, *, window_stage, max_card_bytes=CARD_LIMIT):
    canonical = ("A股", "港股", "美股", "加密货币", "大宗商品", "中国国债期货")
    class_pool = list(dict.fromkeys([
        *(inspection.get("ready_classes") or ()),
        *(inspection.get("waiting_classes") or ()),
        *(inspection.get("pending_drill_classes") or ()),
        *(item["group_name"] for item in inspection["items"] if item.get("group_name")),
        *(canonical if max_card_bytes >= CARD_LIMIT else ()),
    ]))
    sizing = inspection | {"ready_classes": class_pool, "waiting_classes": class_pool}
    if window_stage == "planning_only":
        return sizing

    # The card carries the entire signed token, including the encoded payload.
    # Use a dummy key to measure its width without creating usable buttons.
    signer = ActionSigner(bytes(32))
    at = datetime.fromisoformat("2026-12-31T23:59:59.999999+08:00")
    full_timestamp = at.isoformat()
    projected = []
    for item in inspection["items"]:
        if not item.get("item_id"):
            projected.append(item)
            continue
        plan_id = item.get("plan_id") or inspection.get("plan_id") or "p" * 64
        candidate = item | {
            "state": "actionable",
            "state_text": item.get("state_text") or "待确认模拟盘计划",
            "plan_id": plan_id,
            "issued_at": max(item.get("issued_at") or "", full_timestamp, key=len),
            "expires_at": max(item.get("expires_at") or "", full_timestamp, key=len),
        }
        for action in ("approve", "deny"):
            token = signer.sign_decision(
                report_date=inspection["report_date"], revision=inspection["revision"],
                item_id=item["item_id"], plan_id=plan_id, action=action,
                issued_at=at, expires_at=at,
            )
            field = f"{action}_token"
            candidate[field] = max(item.get(field) or "", "f" * len(token), key=len)
        projected.append(candidate)
    return sizing | {"wave_ready": True, "items": projected}


def _partition_cards(inspection, *, report_link, window_stage, max_card_bytes):
    items = inspection["items"]
    sizing = _card_headroom(
        inspection, window_stage=window_stage, max_card_bytes=max_card_bytes,
    )
    sizing_link = report_link + "x" * 16

    def fits(start, end, bound):
        actual = _part_card(
            inspection, items[start:end], report_link, window_stage, bound, bound,
        )
        if not _card_fits(actual, max_card_bytes):
            return False
        projected = _part_card(
            sizing, sizing["items"][start:end], sizing_link, window_stage, bound, bound,
        )
        return _card_fits(projected, max_card_bytes)

    if fits(0, len(items), 1):
        return [_part_card(inspection, items, report_link, window_stage, 1, 1)], [items]
    if not items:
        raise NotificationError("Feishu card header exceeds the supported size")
    parts = []
    start = 0
    # A title with the maximum possible part count bounds every final suffix.
    bound = max(len(items), 2)
    for end in range(1, len(items) + 1):
        if not fits(start, end, bound):
            if end - 1 == start or not fits(end - 1, end, bound):
                raise NotificationError(
                    "One Feishu report item exceeds the supported size"
                )
            parts.append(items[start:end - 1])
            start = end - 1
    parts.append(items[start:])
    cards = [
        _part_card(inspection, part, report_link, window_stage, index, len(parts))
        for index, part in enumerate(parts, 1)
    ]
    return cards, parts


def build_feishu_cards(
    inspection,
    *,
    report_link,
    window_stage,
    superseded_by=None,
    max_card_bytes=CARD_LIMIT,
):
    if superseded_by:
        card = _build_feishu_card(
            inspection,
            report_link=report_link,
            window_stage=window_stage,
            superseded_by=superseded_by,
        )
        if len(encode(card).encode()) > max_card_bytes:
            raise NotificationError("Feishu card header exceeds the supported size")
        return [card]
    cards, _ = _partition_cards(
        inspection,
        report_link=report_link,
        window_stage=window_stage,
        max_card_bytes=max_card_bytes,
    )
    return cards


def build_feishu_card(inspection, *, report_link, window_stage, superseded_by=None):
    return build_feishu_cards(
        inspection,
        report_link=report_link,
        window_stage=window_stage,
        superseded_by=superseded_by,
    )[0]


def _button(label, style, **target):
    return {
        "tag": "button",
        "text": {"tag": "plain_text", "content": label},
        "type": style,
        **target,
    }


def _item_lines(item):
    def value(key):
        raw = item.get(key)
        if raw is None:
            return ""
        return str(raw).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    tag = "【平仓/止盈】" if item.get("is_exit") else "【开仓】"
    identity = value("code")
    if item.get("name") and item["name"] != item.get("code"):
        identity += f"（{value('name')}）"
    yield " · ".join(
        filter(
            None,
            (
                tag + value("group_name"),
                identity,
                value("direction_label"),
                value("route_label"),
            ),
        )
    )
    terms = [
        f"{label}{value(field)}{suffix}"
        for field, label, suffix in (
            ("quantity", "数量 ", f" {value('unit')}"),
            ("position_quantity", "在仓 ", ""),
            ("exit_trigger", "触发：", ""),
            ("reference_price", "参考价 ", ""),
            ("notional", "名义额 ", f" {value('currency')}"),
        )
        if item.get(field) is not None
    ]
    if terms:
        yield " · ".join(terms)
    if item.get("opens_at") and item.get("closes_at"):
        yield f"{value('opens_at')} ~ {value('closes_at')} {value('timezone')}"
    yield " · ".join(
        filter(
            None,
            (
                f"**{value('state_text') or value('state')}**",
                *(
                    f"{label} {value(field)}"
                    for field, label in (
                        ("order_id", "订单"),
                        ("filled", "已成交"),
                        ("avg_fill_price", "成交均价"),
                    )
                    if item.get(field) is not None
                ),
                value("reason_text"),
            ),
        )
    )


def decision_timing(item):
    if item.get("route_label") == "Binance Demo USDS-M 1x":
        return (
            "7×24 窗口内点【同意】将即时核验 1x 杠杆并提交 "
            "U 本位模拟市价单；窗口截止后确认失效。"
        )
    return (
        "开盘前点【同意】入盘前队列待开盘自动报单；"
        "开盘后在同一交易日窗口内点【同意】将即时复核并提交模拟市价单。"
    )


def _renders_decision_buttons(inspection, stage, item):
    return (
        stage != "planning_only" and inspection.get("wave_ready") is not False
        and item["state"] == "actionable"
        and bool(item.get("approve_token") and item.get("deny_token"))
    )


def _build_feishu_card(inspection, *, report_link, window_stage, superseded_by=None):
    date, revision = (inspection[name] for name in ("report_date", "revision"))
    if superseded_by:
        title = (
            f"Trend V3 交易计划已更新（本卡已被 {superseded_by} 替代）"
            f" · {date} {revision}"
        )
        template = "grey"
        elements = [
            {
                "tag": "markdown",
                "content": (
                    f"本卡片（{date} {revision}）已由新版 {superseded_by} 更新替代，"
                    "旧审批按钮已收起，请以最新卡片或互动日报为准。"
                ),
            }
        ]
    else:
        items = inspection["items"]
        planning_only = window_stage == "planning_only"
        if planning_only:
            title = f"{date} {revision} · T−1 晚间交易计划预检（待 00:00 解锁）"
            template = "wathet"
        elif any(item["state"] == "actionable" for item in items):
            title = f"{date} {revision} · 待确认模拟盘交易计划"
            template = "blue"
        else:
            title = f"{date} {revision} · 模拟盘交易计划状态"
            template = "green"
        elements = []
        if ready := inspection.get("ready_classes"):
            elements.append(
                {"tag": "markdown", "content": "**本次就绪大类**：" + "、".join(ready)}
            )
        waiting = dict.fromkeys(
            [
                *(inspection.get("waiting_classes") or ()),
                *(inspection.get("pending_drill_classes") or ()),
            ]
        )
        if waiting:
            elements.append(
                {"tag": "markdown", "content": "**待更新大类**：" + "、".join(waiting)}
            )
        for is_exit, label in ((False, "开仓计划"), (True, "平仓 / 止盈计划")):
            group = [item for item in items if bool(item.get("is_exit")) == is_exit]
            if not group:
                continue
            elements.append({"tag": "markdown", "content": f"**{label}**"})
            for item in group:
                lines = list(_item_lines(item))
                actionable = _renders_decision_buttons(inspection, window_stage, item)
                if actionable:
                    lines.extend(
                        (decision_timing(item), f"签名到期 {item['expires_at']}")
                    )
                elements.append({"tag": "markdown", "content": "\n".join(lines)})
                if actionable:
                    value = {"report_date": date, "revision": revision} | {
                        key: item[key]
                        for key in ("plan_id", "item_id", "issued_at", "expires_at")
                    }
                    elements.append(
                        {
                            "tag": "action",
                            "actions": [
                                _button(
                                    label,
                                    style,
                                    value=value
                                    | {"action": action, "signature": item[token]},
                                )
                                for action, label, style, token in (
                                    ("approve", "【同意】", "primary", "approve_token"),
                                    ("deny", "【拒绝】", "danger", "deny_token"),
                                )
                            ],
                        }
                    )
        if not items:
            elements.append(
                {
                    "tag": "markdown",
                    "content": "本批已采集大类均无触发开仓或平仓/止盈信号。",
                }
            )
    elements.extend(
        [
            {"tag": "hr"},
            {
                "tag": "action",
                "actions": [
                    _button("查看完整互动日报 HTML", "default", url=report_link),
                ],
            },
        ]
    )
    return {
        "config": {"wide_screen_mode": True, "update_multi": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": template,
        },
        "elements": elements,
    }
