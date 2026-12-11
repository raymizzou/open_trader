"""Send a private report link once for each Feishu approval stage."""

import json
import os
import sqlite3
import ssl
import stat
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from uuid import NAMESPACE_URL, uuid5

from .paper_authority import private_bytes, read_json, require_private_dir
from .paper_entry import encode
from .paper_evidence import TAIPEI, day
from .paper_store import readonly_store

FEISHU_BASE = "https://open.feishu.cn/open-apis"
RECEIVE_ID_TYPES = {"open_id", "user_id", "union_id", "email", "chat_id"}
RESPONSE_LIMIT = 1_000_000
STAGE_KEY = "report_date=? AND revision=? AND plan_id=? AND window_stage=?"
SELECT_STAGE = f"SELECT 1 FROM feishu_notifications WHERE {STAGE_KEY}"


class NotificationError(Exception):
    """Feishu did not confirm delivery."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post_json_https(url, body, headers, timeout):
    request = Request(
        url,
        data=encode(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json"} | headers,
    )
    opener = build_opener(
        NoRedirect(), HTTPSHandler(context=ssl.create_default_context())
    )
    with opener.open(request, timeout=timeout) as response:
        raw = response.read(RESPONSE_LIMIT + 1)
    if len(raw) > RESPONSE_LIMIT:
        raise NotificationError("Feishu response exceeds the supported size")
    return json.loads(raw)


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

    def has_stage(self, key):
        with readonly_store(self.path) as db:
            if (
                db is None
                or not db.execute(
                    "SELECT 1 FROM sqlite_schema "
                    "WHERE type='table' AND name='feishu_notifications'"
                ).fetchone()
            ):
                return False
            return db.execute(SELECT_STAGE, key).fetchone() is not None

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
                connection.execute("""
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
                """)
                yield connection
                connection.commit()
            finally:
                connection.close()
        finally:
            os.close(fd)


class FeishuReportNotifier:
    def __init__(self, config, signer, *, post_json=post_json_https):
        self.config = config
        self.signer = signer
        self.store = InteractiveNotificationStore(config.data_root)
        self.post_json = post_json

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
            auth = self.post_json(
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
        except (AttributeError, OSError, TypeError, ValueError, NotificationError):
            raise NotificationError("Feishu tenant token is unavailable") from None

    def _post_message(self, key, message, *, settings, token):
        base, app_id, _, id_type, receive_id = settings
        try:
            nonce = str(
                uuid5(NAMESPACE_URL, encode([*key, app_id, id_type, receive_id]))
            )
            response = self.post_json(
                f"{base}/im/v1/messages?{urlencode({'receive_id_type': id_type})}",
                {
                    "receive_id": receive_id,
                    "msg_type": "text",
                    "uuid": nonce,
                    "content": encode({"text": message}),
                },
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
        except (AttributeError, OSError, TypeError, ValueError, NotificationError):
            raise NotificationError(
                "Feishu did not confirm report notification"
            ) from None

    def notify_if_needed(self, inspection, *, now):
        if self.config.external_base_url is None:
            return None
        date, revision, plan = (
            inspection[name] for name in ("report_date", "revision", "plan_id")
        )
        today = now.astimezone(TAIPEI).date()
        report_day = day(date)
        if (
            report_day == today + timedelta(days=1)
            and now.astimezone(TAIPEI).hour >= 16
        ):
            stage, target_state = "planning_only", "night_planning_only"
            label = "T−1 晚间预检提醒（待 00:00 解锁）"
        elif report_day == today:
            stage, target_state = "execution", "actionable"
            label = "待确认模拟盘计划"
        else:
            return None
        rows = [item for item in inspection["items"] if item["state"] == target_state]
        if not rows:
            return None
        summary = "\n".join(
            " · ".join(
                str(item[name])
                for name in ("code", "direction_label", "route_label", "quantity")
            )
            for item in rows
        )
        key = (date, revision, plan, stage)
        if self.store.has_stage(key):
            return None
        try:
            settings = self._settings()
        except (AttributeError, OSError, TypeError, ValueError):
            raise NotificationError(
                "Feishu notification configuration is unavailable"
            ) from None
        token = self._tenant_token(settings)
        url = report_url(self.config, self.signer, date, now=now)
        with self.store.transaction() as db:
            if db.execute(SELECT_STAGE, key).fetchone():
                return None
            # Retain the reservation if the process loses the remote receipt.
            db.execute(
                "INSERT INTO feishu_notifications "
                "VALUES (?, ?, ?, ?, 'unknown', ?, ?, ?, NULL, ?, NULL)",
                (*key, len(rows), summary, url, now.isoformat()),
            )
        message_id = self._post_message(
            key,
            f"{date} {revision} · {label}\n{summary}\n{url}",
            settings=settings,
            token=token,
        )
        with self.store.transaction() as db:
            db.execute(
                "UPDATE feishu_notifications "
                f"SET status='sent', feishu_message_id=?, sent_at=? WHERE {STAGE_KEY}",
                (message_id, now.isoformat(), *key),
            )
        return message_id
