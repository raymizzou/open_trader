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
from html import escape
from http.client import HTTPException
from inspect import Parameter, signature
from pathlib import Path
from threading import Lock
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from uuid import NAMESPACE_URL, uuid5

from .paper_approval import ActionSigner
from .paper_authority import private_bytes, read_json, require_private_dir
from .paper_entry import encode, feishu_approval_start
from .paper_evidence import TAIPEI, day, instant
from .paper_futu import BrokerUnavailable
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
CREATE_DAILY_NOTICE = """
    CREATE TABLE IF NOT EXISTS feishu_daily_report_notices (
        report_date TEXT PRIMARY KEY,
        revision TEXT NOT NULL,
        status TEXT NOT NULL,
        feishu_message_id TEXT,
        created_at TEXT NOT NULL,
        sent_at TEXT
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

    def _delivery(self, db, key, items):
        parts = (
            db.execute(f"{SELECT_PARTS} ORDER BY part_index", key).fetchall()
            if self._table_exists(db, "feishu_interactive_cards")
            else []
        )
        if not parts:
            stage = (
                db.execute(SELECT_STAGE, key).fetchone()
                if self._table_exists(db, "feishu_notifications")
                else None
            )
            # A legacy delivery without a receipt has no safe replay boundary.
            return 0, [], items if stage is None or stage["status"] == "sent" else []

        current_keys = {_item_key(item) for item in items}
        known = set()
        pending = []
        for part in parts:
            keys = json.loads(part["item_keys_json"])
            if keys is None:
                # Older interactive records may cover the whole plan.
                return parts[-1]["part_index"] + 1, [], []
            known.update(keys)
            if (
                part["status"] == "pending" and part["superseded_by"] is None
                and not current_keys.isdisjoint(keys)
            ):
                pending.append(part)
        unseen = [item for item in items if _item_key(item) not in known]
        return parts[-1]["part_index"] + 1, pending, unseen

    def delivery(self, key, items):
        with self._read() as db:
            return self._delivery(db, key, items)

    def confirmed_parts(self, key):
        with self._read() as db:
            if not self._table_exists(db, "feishu_interactive_cards"):
                return []
            return db.execute(
                f"{SELECT_PARTS} AND status='sent' "
                "AND superseded_by IS NULL ORDER BY part_index",
                key,
            ).fetchall()

    def sent_parts(self, date):
        with self._read() as db:
            if not self._table_exists(db, "feishu_interactive_cards"):
                return []
            return db.execute(
                "SELECT * FROM feishu_interactive_cards "
                "WHERE report_date=? AND status='sent' AND superseded_by IS NULL "
                "ORDER BY rowid DESC",
                (date,),
            ).fetchall()

    def confirms_action(self, date, revision, plan_id, message_id, item_id):
        with readonly_store(self.path) as db:
            if not self._table_exists(db, "feishu_interactive_cards"):
                return False
            parts = db.execute(
                "SELECT item_keys_json FROM feishu_interactive_cards "
                f"WHERE {STAGE_KEY} AND status='sent' AND superseded_by IS NULL "
                "AND feishu_message_id=?",
                (date, revision, plan_id, "execution", message_id),
            )
            return any(
                json.loads(key)[0] == item_id
                for (keys,) in parts
                for key in json.loads(keys) or ()
            )

    def has_daily_notice(self, date):
        with readonly_store(self.path) as db:
            return self._table_exists(db, "feishu_daily_report_notices") and (
                db.execute(
                    "SELECT 1 FROM feishu_daily_report_notices "
                    "WHERE report_date=?",
                    (date,),
                ).fetchone() is not None
            )

    def reserve_daily_notice(self, date, revision, now):
        with self.transaction() as db:
            inserted = db.execute(
                "INSERT OR IGNORE INTO feishu_daily_report_notices "
                "(report_date, revision, status, created_at) "
                "VALUES (?, ?, 'pending', ?)",
                (date, revision, now.isoformat()),
            )
            return inserted.rowcount == 1

    def confirm_daily_notice(self, date, message_id, now):
        with self.transaction() as db:
            db.execute(
                "UPDATE feishu_daily_report_notices SET status='confirmed', "
                "feishu_message_id=?, sent_at=? "
                "WHERE report_date=? AND status='pending'",
                (message_id, now.isoformat(), date),
            )

    def begin(self, key, rows, url, ready_classes, part_items, now, *, first, count):
        with self.transaction() as db:
            next_index, _, unseen = self._delivery(db, key, rows)
            if next_index != first or not unseen or len(unseen) != len(rows):
                return False
            if first == 0:
                summary_fields = ("code", "direction_label", "route_label", "quantity")
                summary = encode([
                    {name: item.get(name) for name in summary_fields} for item in rows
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
                        *key, index, count, "pending" if index != first else "unknown",
                        encode(items), encode(sorted(ready_classes)), now.isoformat(),
                    )
                    for index, items in enumerate(part_items, first)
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

    def reserve(self, key, index, now, *, keys, ready_classes=()):
        match = (
            f"{STAGE_KEY} AND part_index=? "
            "AND status='pending' AND superseded_by IS NULL"
        )
        params = (*key, index)
        with self.transaction() as db:
            announced = self._merged_ready_classes(db, match, params, ready_classes)
            return db.execute(
                "UPDATE feishu_interactive_cards SET status='unknown', created_at=?, "
                "item_keys_json=?, ready_classes_json=COALESCE(?, ready_classes_json) "
                f"WHERE {match}",
                (now.isoformat(), encode(keys), announced, *params),
            ).rowcount == 1

    def refine_reservation(self, key, index, keys):
        with self.transaction() as db:
            db.execute(
                "UPDATE feishu_interactive_cards SET item_keys_json=? "
                f"WHERE {STAGE_KEY} AND part_index=? AND status='unknown' "
                "AND feishu_message_id IS NULL AND superseded_by IS NULL",
                (encode(keys), *key, index),
            )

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

    def move_part(self, row, key, index, count, keys, state, ready_classes):
        with self.transaction() as db:
            old = _stage_key(row)
            changed = db.execute(
                "UPDATE feishu_interactive_cards SET revision=?, plan_id=?, "
                "part_index=?, part_count=?, item_keys_json=?, rendered_state=?, "
                "ready_classes_json=? "
                f"WHERE {STAGE_KEY} AND part_index=? AND feishu_message_id=? "
                "AND status='sent' AND superseded_by IS NULL",
                (key[1], key[2], index, count, encode(keys), state,
                 encode(sorted(ready_classes)), *old, row["part_index"],
                 row["feishu_message_id"]),
            )
            if changed.rowcount != 1:
                raise NotificationError("Feishu card delivery changed during update")
            db.execute(
                f"INSERT OR IGNORE INTO feishu_notifications ({LEGACY_COLUMNS}) "
                "SELECT report_date, ?, ?, window_stage, 'sent', pending_count, "
                "items_summary, target_url, ?, created_at, sent_at "
                f"FROM feishu_notifications WHERE {STAGE_KEY}",
                (key[1], key[2], row["feishu_message_id"], *old),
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
                connection.execute(CREATE_DAILY_NOTICE)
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
        clock=None, order_receipts=None,
    ):
        self.config = config
        self.signer = signer
        self.store = InteractiveNotificationStore(config.data_root)
        self.request_json = request_json or request_json_https
        self.card_updates = Lock()
        self.order_updates = Lock()
        self.announced_orders = set()
        self.pending_order_notices = {}
        self.item_feedback = {}
        self.inspect_report = inspect_report
        owner = getattr(inspect_report, "__self__", None)
        self.clock = clock or getattr(owner, "clock", None)
        self.order_receipts = order_receipts or getattr(owner, "order_receipts", None)
        self.card_plan_items = getattr(owner, "card_plan_items", None)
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

    def notify_orders(self, inspection, *, now):
        with self.order_updates:
            for identity in tuple(self.pending_order_notices):
                self._post_order_notice(identity)
        date = inspection["report_date"]
        for item in self.order_receipts(date) if self.order_receipts else ():
            if item["submitted_at"]:
                key = (date, item["item_id"], item["attempt_token"])
                self._notify_order(key, "已发送委托", item)
                if item["state"] == "filled":
                    self._notify_order(key, "已成交", item)
        for item in inspection["items"]:
            if (
                item.get("approved_fraction") and item.get("approval_round")
                and item["state"] in {"actionable", "blocked"}
                and item.get("reason") and not item.get("attempt_token")
            ):
                key = (date, item["item_id"], item["plan_id"], item["approval_round"])
                self._notify_order(key, "没有下单成功", item, item.get("reason_text"))
                continue
            if (approved := item.get("approved_at")) and (
                item["state"] in {"blocked", "failed"} and not item.get("attempt_token")
            ):
                key = (date, item["item_id"], approved)
                self._notify_order(key, "没有下单成功", item, item.get("reason_text"))

    def notify_rejected_click(self, value, clicked_at, reason):
        date, item_id = value["report_date"], value["item_id"]
        title, item = "委托状态待核", {}
        try:
            if self.order_receipts:
                if self.order_receipts(date, plan_id=value["plan_id"], item_id=item_id):
                    return
                title = "没有下单成功"
            if self.inspect_report:
                item = next((row for row in self.inspect_report(date)["items"]
                             if (row.get("plan_id"), row.get("item_id"))
                             == (value.get("plan_id"), item_id)), {})
        except (BrokerUnavailable, KeyError, OSError, ValueError, sqlite3.Error):
            pass
        self._notify_order((date, item_id, clicked_at.isoformat()), title, item, reason)

    def _notify_order(self, key, title, item, reason=None):
        identity = ("order-notice", *key, title)
        with self.order_updates:
            if identity in self.announced_orders:
                return
            card = _order_notice_card(key[0], title, item, reason)
            self.pending_order_notices.setdefault(identity, card)
            self._post_order_notice(identity)

    def _post_order_notice(self, identity):
        settings = self._delivery_settings()
        token = self._tenant_token(settings)
        body = self._message_body(
            identity, self.pending_order_notices[identity], settings, 0,
        )
        self._post_message(body, settings=settings, token=token)
        self.announced_orders.add(identity)
        del self.pending_order_notices[identity]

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

    @staticmethod
    def _daily_notice_window(date, now):
        local = now.astimezone(TAIPEI)
        today = local.date()
        return day(date) in {today, today + timedelta(days=local.hour >= 16)}

    def notify_daily_report_if_needed(self, summary, *, now):
        date, revision = summary["report_date"], summary["revision"]
        now = self._current_now(now)
        if (
            self.config.external_base_url is None
            or not self._daily_notice_window(date, now)
            or self.store.has_daily_notice(date)
        ):
            return None
        settings = self._delivery_settings()
        url = report_url(self.config, self.signer, date, now=now)
        card = {
            "header": {"title": {"tag": "plain_text", "content": f"Trend V3 · {date}"}},
            "elements": [{"tag": "markdown", "content": f"[查看只读日报]({url})"}],
        }
        body = self._message_body(("daily-report", date), card, settings, 0)
        _check_message_size(body)
        token = self._tenant_token(settings)
        now = self._current_now(now)
        if (
            not self._daily_notice_window(date, now)
            or not self.store.reserve_daily_notice(date, revision, now)
        ):
            return None
        # A timeout or failed confirmation leaves the committed reservation pending.
        message_id = self._post_message(body, settings=settings, token=token)
        self.store.confirm_daily_notice(date, message_id, self._current_now(now))
        return message_id

    def retire_superseded_cards(self, date, revision, *, now):
        if self.config.external_base_url is None:
            return
        with self.card_updates:
            prior = [
                row for row in self.store.sent_parts(date)
                if int(row["revision"][1:]) < int(revision[1:])
            ]
            if not prior:
                return
            url = report_url(self.config, self.signer, date, now=self._current_now(now))
            settings = self._delivery_settings()
            token = self._tenant_token(settings)
            self._supersede((date, revision), url, settings=settings, token=token,
                            prior=prior)

    def notify_if_needed(self, inspection, *, now):
        if (
            self.config.external_base_url is None
            or inspection.get("plan_id") is None
            or inspection.get("unavailable_reason")
        ):
            return None
        key = (*self._key(inspection), "execution")
        date = key[0]
        report_day = day(date)
        now = self._current_now(now)
        local_day = now.astimezone(TAIPEI).date()
        if report_day != local_day - timedelta(days=1) and not _posting_window_open(
            report_day, now,
        ):
            return None

        latest, blocked = self._sync_confirmed_parts(date, inspection, now)
        now = self._current_now(now)
        if latest is None or not _posting_window_open(report_day, now):
            return None
        key = (*self._key(latest), "execution")
        _, pending, unseen = self.store.delivery(
            key, _decision_rows(latest, now, blocked),
        )
        if not pending and not unseen:
            return None

        settings = self._delivery_settings()
        token = self._tenant_token(settings)
        now = self._current_now(now)
        latest = self._inspection_for_update(date, latest, now)
        now = self._current_now(now)
        if (
            latest is None or self._key(latest) != key[:3]
            or not _posting_window_open(report_day, now)
        ):
            return None

        first, pending, unseen = self.store.delivery(
            key, _decision_rows(latest, now, blocked),
        )
        url = report_url(self.config, self.signer, date, now=now)
        if pending:
            outgoing = [
                (
                    part["part_index"], part["part_count"],
                    json.loads(part["item_keys_json"]),
                )
                for part in pending
            ]
            first_reserved = None
        elif unseen:
            outgoing = self._reserve_delivery(
                key, latest, unseen, url, first, now, settings,
            )
            first_reserved = first
        else:
            return None

        first_sent = None
        for index, count, keys in outgoing:
            already_reserved = index == first_reserved
            now = self._current_now(now)
            if not _posting_window_open(report_day, now):
                if already_reserved:
                    self.store.defer_unposted(key, index)
                break
            current = self._inspection_for_update(date, latest, now)
            if current is None or self._key(current) != key[:3]:
                if already_reserved:
                    self.store.defer_unposted(key, index)
                break
            now = self._current_now(now)
            current = current | {"items": _decision_rows(current, now, blocked)}
            items = _items_for_part(current, keys)
            if not items:
                if already_reserved:
                    self.store.defer_unposted(key, index)
                continue
            posted_keys = [_item_key(item) for item in items]
            url = report_url(self.config, self.signer, date, now=now)
            card = _part_card(current, items, url, "execution", index + 1, count)
            body = self._message_body(key, card, settings, index + 1)
            try:
                _check_message_size(body)
            except NotificationError:
                if already_reserved:
                    self.store.defer_unposted(key, index)
                raise
            rendered_state = _part_rendered_state(
                current, posted_keys, "execution", index, count,
            )
            ready_classes = _ready_classes(current)
            if already_reserved:
                if posted_keys != keys:
                    self.store.refine_reservation(key, index, posted_keys)
            elif not self.store.reserve(
                key, index, now, keys=posted_keys, ready_classes=ready_classes,
            ):
                continue
            now = self._current_now(now)
            if not _posting_window_open(report_day, now) or any(
                not _item_window_open(item, now) for item in items
            ):
                self.store.defer_unposted(key, index)
                break
            message_id = self._post_message(body, settings=settings, token=token)
            with self.card_updates:
                now = self._current_now(now)
                self.store.confirm(
                    key, index, message_id, now, rendered_state,
                    ready_classes=ready_classes,
                )
                first_sent = first_sent or message_id
                self._sync_initial_part(
                    key, index, count, posted_keys, rendered_state, message_id, now,
                    settings=settings, token=token,
                )
        return first_sent

    def _reserve_delivery(self, key, inspection, rows, url, first, now, settings):
        cards, parts = _partition_cards(
            inspection | {"items": rows}, report_link=url, window_stage="execution",
            max_card_bytes=CARD_LIMIT, first=first,
        )
        for index, card in enumerate(cards, first + 1):
            _check_message_size(self._message_body(key, card, settings, index))
        count = 1 if len(parts) == 1 else first + len(parts)
        membership = [[_item_key(item) for item in part] for part in parts]
        now = self._current_now(now)
        if not _posting_window_open(day(key[0]), now) or not self.store.begin(
            key, rows, url, _ready_classes(inspection), membership, now,
            first=first, count=count,
        ):
            return []
        return [
            (index, count, keys) for index, keys in enumerate(membership, first)
        ]

    def _sync_confirmed_parts(self, date, inspection, now):
        with self.card_updates:
            now = self._current_now(now)
            sent = self.store.sent_parts(date)
            if not sent:
                return inspection, set()
            inspection = self._inspection_for_update(date, inspection, now)
            if inspection is None:
                return None, set()
            key = (*self._key(inspection), "execution")
            if any(int(row["revision"][1:]) > int(key[1][1:]) for row in sent):
                return None, set()
            prior = [
                row for row in reversed(sent) if _stage_key(row) != key
            ]
            inspection, blocked = self._move_prior_parts(key, inspection, now, prior)
            if inspection is None:
                return None, blocked
            self._update_confirmed_parts(
                key, inspection, self._current_now(now),
                self.store.confirmed_parts(key),
            )
            return inspection, blocked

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

    def _move_prior_parts(self, key, inspection, now, prior):
        blocked = set()
        if not prior:
            return inspection, blocked
        settings = self._delivery_settings()
        token = self._tenant_token(settings)
        now = self._current_now(now)
        inspection = self._inspection_for_update(key[0], inspection, now)
        if inspection is None or self._key(inspection) != key[:3]:
            return None, blocked
        current = _feishu_inspection(inspection, now)
        indexed = {_card_match(item): item for item in current["items"]}
        url = report_url(self.config, self.signer, key[0], now=now)
        history = {}
        for row in prior:
            keys = json.loads(row["item_keys_json"])
            if keys is None or row["window_stage"] != "execution":
                self._supersede(key, url, settings=settings, token=token, prior=(row,))
                continue
            old_items = self._card_history(key[0], row["plan_id"], now, history)
            carried = []
            matches = set()
            if old_items is None:
                matches = {
                    match for match, item in indexed.items() if _item_key(item) in keys
                }
            else:
                for old_key in keys:
                    if json.loads(old_key)[0] is None:
                        carried.append(old_key)
                        continue
                    match = _card_match(old_items.get(old_key), old_key)
                    if item := indexed.get(match):
                        carried.append(_item_key(item))
                        matches.add(match)
                    elif old_key in old_items:
                        carried.append(encode([None, row["plan_id"], old_key]))
            view = (
                self._with_card_history(current, carried, now, history)
                if carried else None
            )
            if view is None:
                if not self._supersede(
                    key, url, settings=settings, token=token, prior=(row,),
                ):
                    blocked.update(matches)
                continue
            index, _, _ = self.store.delivery(key, ())
            count = max(row["part_count"], index + 1)
            card = _card_for_part(view, carried, url, key[3], index, count)
            state = _part_rendered_state(view, carried, key[3], index, count)
            try:
                self._patch_message(row["feishu_message_id"], card, settings=settings,
                                    token=token)
                self.store.move_part(row, key, index, count, carried, state,
                                     _ready_classes(current))
            except (NotificationError, OSError, sqlite3.Error):
                LOGGER.warning(
                    "Feishu replacement card sync is unavailable (%s)", key[0],
                )
                blocked.update(matches)
        return inspection, blocked

    def _card_history(self, date, plan_id, now, history):
        if plan_id not in history:
            try:
                items = (
                    self.card_plan_items(date, plan_id, now=now)
                    if self.card_plan_items else ()
                )
                history[plan_id] = {_item_key(item): item for item in items}
            except (OSError, ValueError, KeyError, sqlite3.Error):
                LOGGER.warning("Feishu archived card plan is unavailable (%s)", date)
                history[plan_id] = None
        return history[plan_id]

    def _with_card_history(self, inspection, keys, now, history):
        items = list(inspection["items"])
        for key in keys or ():
            decoded = json.loads(key)
            if decoded[0] is not None:
                continue
            _, plan_id, old_key = decoded
            saved = self._card_history(inspection["report_date"], plan_id, now, history)
            if saved is None:
                return None
            if item := saved.get(old_key):
                retained = {"denied", "withdrawn", "unknown"}
                if item["state"] not in retained and not item.get("attempt_token"):
                    item = item | {
                        "state": "blocked", "state_text": "新版已无此项",
                        "reason_text": None,
                    }
                items.append(item | {
                    "card_item_key": key, "approve_token": None,
                    "deny_token": None, "withdraw_token": None,
                })
        return inspection | {"items": items}

    def _changed_card_parts(self, inspection, stage, confirmed, *, now):
        history = {}
        updates = []
        for row in confirmed:
            keys = json.loads(row["item_keys_json"])
            view = self._with_card_history(inspection, keys, now, history)
            if view is None:
                continue
            state = _part_rendered_state(
                view, keys, stage, row["part_index"], row["part_count"],
            )
            if _part_needs_update(row["rendered_state"], state, now):
                updates.append((row, keys, state, view))
        return updates

    def _update_confirmed_parts(self, key, inspection, now, confirmed):
        inspection = self._with_feedback(_feishu_inspection(inspection, now))
        updates = self._changed_card_parts(inspection, key[3], confirmed, now=now)
        if not updates:
            return
        url = report_url(self.config, self.signer, key[0], now=now)
        settings = self._delivery_settings()
        token = self._tenant_token(settings)
        ready_classes = _ready_classes(inspection)
        for row, keys, rendered_state, view in updates:
            index, count = row["part_index"], row["part_count"]
            message_id = row["feishu_message_id"]
            card = _card_for_part(view, keys, url, key[3], index, count)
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
            latest = _feishu_inspection(self._live_inspection(date, now), now)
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

    def _supersede(self, key, url, *, settings, token, prior):
        date, revision = key[:2]
        complete = True
        for row in prior:
            card = build_feishu_card(
                {"report_date": date, "revision": row["revision"]},
                report_link=url,
                window_stage=row["window_stage"],
                superseded_by=revision,
            )
            settled = build_feishu_card(
                {"report_date": date, "revision": row["revision"]},
                report_link="", window_stage=row["window_stage"],
                superseded_by=revision,
            )
            try:
                self._patch_message(
                    row["feishu_message_id"], card, settings=settings, token=token,
                )
                self.store.supersede(
                    row, revision, sha256(encode(settled).encode()).hexdigest(),
                )
            except (NotificationError, OSError, sqlite3.Error):
                LOGGER.warning("Feishu card retirement is unavailable (%s)", date)
                complete = False
                continue
            self.item_feedback.pop(_stage_key(row)[:3], None)
        return complete

    def _with_feedback(self, inspection):
        feedback = self.item_feedback.get(self._key(inspection), {})
        return inspection | {"items": [
            item | {"feedback": feedback[item["item_id"]]}
            if item.get("item_id") in feedback else item
            for item in inspection["items"]
        ]}

    def sync_latest_card(self, inspection, *, message_id=None, now, feedback=None):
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
            if feedback:
                self.item_feedback.setdefault(key, {}).update(feedback)
            inspection = self._with_feedback(_feishu_inspection(inspection, now))
            stage = target["window_stage"]
            updates = self._changed_card_parts(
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
            for row, keys, rendered_state, view in updates:
                index, count = row["part_index"], row["part_count"]
                card = _card_for_part(view, keys, url, stage, index, count)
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


def _posting_window_open(report_day, now):
    return (
        feishu_approval_start(report_day) <= now
        and now.astimezone(TAIPEI).date() <= report_day
    )


def _item_window_open(item, now):
    opens = instant(item.get("opens_at"))
    closes = instant(item.get("closes_at"))
    issued = instant(item.get("issued_at"))
    expires = instant(item.get("expires_at"))
    if None in (opens, closes, issued, expires):
        return False
    start = issued if item.get("is_preopen") else max(opens, issued)
    cutoff = instant(item.get("execution_window_end")) or closes
    end = min(cutoff, expires)
    return start <= now < end


def _decision_rows(inspection, now, blocked):
    return [
        item for item in inspection["items"]
        if (
            _renders_decision_buttons(inspection, "execution", item)
            or _renders_withdraw_button("execution", item)
        )
        and _card_match(item) not in blocked
        and _item_window_open(item, now)
    ]


def _feishu_inspection(inspection, now):
    return inspection | {"items": [
        item if _item_window_open(item, now)
        else item | {"approve_token": None, "deny_token": None, "withdraw_token": None}
        for item in inspection["items"]
    ]}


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
    return item.get("card_item_key") or encode(
        [
            item.get("item_id"),
            item.get("group_name"),
            item.get("report_code", item.get("code")),
            item.get("observation_paths"),
            bool(item.get("is_exit")),
        ]
    )


def _card_match(item, fallback=None):
    if item is not None and item.get("card_match_key") is not None:
        return encode(item["card_match_key"])
    return fallback if fallback is not None else _item_key(item)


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
                "withdraw_token": bool(item.get("withdraw_token")),
                "issued_at": "",
                "expires_at": "",
            }
            for item in inspection["items"]
        ],
    }
    card = _card_for_part(stable, keys, "", stage, index, count)
    rounds = [item["approval_round"] for item in _items_for_part(inspection, keys)
              if "approval_round" in item]
    return sha256(encode([card, rounds] if rounds else card).encode()).hexdigest()


def _part_rendered_state(inspection, keys, stage, index, count):
    digest = _part_state_digest(inspection, keys, stage, index, count)
    expires = min(
        (
            expiry
            for item in _items_for_part(inspection, keys)
            if (_renders_decision_buttons(inspection, stage, item)
                or _renders_withdraw_button(stage, item))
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


def _partition_cards(inspection, *, report_link, window_stage, max_card_bytes, first=0):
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
    bound = first + max(len(items), 2)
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
        _part_card(
            inspection, part, report_link, window_stage, index, first + len(parts),
        )
        for index, part in enumerate(parts, first + 1)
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


def _order_notice_card(date, title, item, reason):
    name, code = item.get("name"), item.get("code")
    direction = "平仓" if item.get("is_exit") else item.get("direction_label")
    details = [name if name != code else None, code, direction]
    quantity = item.get("quantity")
    if title == "已成交" and item.get("filled") is not None:
        quantity = item["filled"]
    if quantity is not None and quantity != "":
        unit = item.get("unit")
        details.append(f"数量 {quantity} {unit}" if unit else f"数量 {quantity}")
    if title == "已成交" and item.get("avg_fill_price") not in (None, ""):
        details.append(f"成交均价 {item['avg_fill_price']}")
    if reason:
        details.append(f"原因 {reason}")
    content = " · ".join(escape(str(value), quote=False) for value in details if value)
    return {
        "header": {"title": {
            "tag": "plain_text", "content": f"Trend V3 · {date} · {title}",
        }},
        "elements": [{"tag": "markdown", "content": content}] if content else [],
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
    if fraction := item.get("approved_fraction"):
        yield f"账户净资产的 {'1' if fraction == '0.01' else '2'}%"
    if item.get("manual_close"):
        yield "程序暂不提醒平仓"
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
                value("feedback"),
            ),
        )
    )


def decision_timing(item):
    close = item["closes_at"]
    cutoff = item.get("execution_window_end", close)
    market_close = f"收市 {close}。" if instant(cutoff) != instant(close) else ""
    phase = f"开盘 {item['opens_at']}。" if item.get("is_preopen") else ""
    return (
        "点【同意】立即发送模拟市价委托，由券商决定是否接受及成交。"
        "同意有效 10 分钟。"
        f"{phase}报单窗口截止 {cutoff}。{market_close}"
    )


def _renders_decision_buttons(inspection, stage, item):
    return (
        stage != "planning_only" and inspection.get("wave_ready") is not False
        and item["state"] == "actionable"
        and bool(item.get("approve_token") and item.get("deny_token"))
    )


def _renders_withdraw_button(stage, item):
    return stage == "execution" and bool(item.get("withdraw_token"))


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
        elif any(
            _renders_decision_buttons(inspection, window_stage, item) for item in items
        ):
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
                withdrawable = _renders_withdraw_button(window_stage, item)
                if actionable:
                    lines.extend(
                        (decision_timing(item), f"签名到期 {item['expires_at']}")
                    )
                if withdrawable:
                    lines.append(f"可在开盘前撤回。签名到期 {item['expires_at']}")
                elements.append({"tag": "markdown", "content": "\n".join(lines)})
                if actionable or withdrawable:
                    value = {"report_date": date, "revision": revision} | {
                        key: item[key]
                        for key in ("plan_id", "item_id", "issued_at", "expires_at")
                    }
                    actions = (
                        (
                            ("approve", "【同意】", "primary", "approve_token"),
                            ("deny", "【拒绝】", "danger", "deny_token"),
                        ) if actionable else
                        (("withdraw", "【撤回】", "danger", "withdraw_token"),)
                    )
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
                                for action, label, style, token in actions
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
