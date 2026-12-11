"""Deliver and update Feishu cards for the private Trend V3 report."""

import json
import logging
import os
import sqlite3
import ssl
import stat
from contextlib import contextmanager
from datetime import timedelta
from inspect import signature
from pathlib import Path
from threading import Lock
from urllib.parse import quote, urlencode, urlsplit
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
SELECT_STAGE = f"SELECT * FROM feishu_notifications WHERE {STAGE_KEY}"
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
    with opener.open(request, timeout=timeout) as response:
        raw = response.read(RESPONSE_LIMIT + 1)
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

    def has_stage(self, key):
        with readonly_store(self.path) as db:
            if not self._table_exists(db):
                return False
            db.row_factory = sqlite3.Row
            return self.reserved(db, key)

    @staticmethod
    def reserved(db, key):
        row = db.execute(SELECT_STAGE, key).fetchone()
        return row is not None and (row["status"] != "sent" or _interactive(row))

    @staticmethod
    def _table_exists(db):
        return (
            db is not None
            and db.execute(
                "SELECT 1 FROM sqlite_schema "
                "WHERE type='table' AND name='feishu_notifications'"
            ).fetchone()
            is not None
        )

    def rows(self, date):
        with readonly_store(self.path) as db:
            if not self._table_exists(db):
                return []
            db.row_factory = sqlite3.Row
            return db.execute(
                """SELECT * FROM feishu_notifications
                   WHERE report_date=? AND status IN ('sent', 'unknown')
                     AND feishu_message_id IS NOT NULL
                   ORDER BY rowid DESC""",
                (date,),
            ).fetchall()

    def has_new_classes(self, date, ready_classes, *, db=None):
        if db is None:
            with readonly_store(self.path) as opened:
                if not self._table_exists(opened):
                    return bool(ready_classes)
                return self.has_new_classes(date, ready_classes, db=opened)
        if "ready_classes_json" not in {
            row[1] for row in db.execute("PRAGMA table_info(feishu_notifications)")
        }:
            return bool(ready_classes)
        seen = {
            group
            for (data,) in db.execute(
                "SELECT ready_classes_json FROM feishu_notifications "
                "WHERE report_date=?",
                (date,),
            )
            for group in json.loads(data or "[]")
        }
        return bool(ready_classes - seen)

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
                columns = {
                    row[1]
                    for row in connection.execute(
                        "PRAGMA table_info(feishu_notifications)"
                    )
                }
                for name in (
                    "ready_classes_json",
                    "superseded_by",
                    "feishu_message_ids_json",
                    "part_items_json",
                ):
                    if name not in columns:
                        connection.execute(
                            f"ALTER TABLE feishu_notifications ADD COLUMN {name} TEXT"
                        )
                if "msg_type" not in columns:
                    connection.execute(
                        "ALTER TABLE feishu_notifications ADD COLUMN "
                        "msg_type TEXT NOT NULL DEFAULT 'text'"
                    )
                    connection.execute(
                        "UPDATE feishu_notifications SET msg_type='interactive' "
                        "WHERE ready_classes_json IS NOT NULL"
                    )
                connection.row_factory = sqlite3.Row
                yield connection
                connection.commit()
            finally:
                connection.close()
        finally:
            os.close(fd)


class FeishuReportNotifier:
    def __init__(
        self, config, signer, *, post_json=None, request_json=None, inspect_report=None
    ):
        self.config = config
        self.signer = signer
        self.store = InteractiveNotificationStore(config.data_root)
        self.request_json = request_json or request_json_https
        self.card_updates = Lock()
        self.inspect_report = inspect_report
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
        except (AttributeError, OSError, TypeError, ValueError, NotificationError):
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
        return {
            "receive_id": receive_id,
            "msg_type": "interactive",
            "uuid": nonce,
            "content": encode(card),
        }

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
        except (AttributeError, OSError, TypeError, ValueError, NotificationError):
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
        except (AttributeError, OSError, TypeError, ValueError, NotificationError):
            raise NotificationError("Feishu did not confirm the card update") from None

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

    def notify_if_needed(self, inspection, *, now):
        if (
            self.config.external_base_url is None
            or inspection.get("wave_ready") is False
            or inspection.get("display_synced") is False
        ):
            return None
        date, revision, plan = self._key(inspection)
        local = now.astimezone(TAIPEI)
        report_day = day(date)
        if report_day == local.date() + timedelta(days=1) and local.hour >= 16:
            stage, target_state = "planning_only", "night_planning_only"
        elif report_day == local.date():
            stage, target_state = "execution", "actionable"
        else:
            return None
        items = inspection["items"]
        rows = [item for item in items if item["state"] == target_state]
        ready_classes = set(inspection.get("ready_classes") or ())
        if not rows and (
            not ready_classes
            or items
            and all(
                item["state"] in {"denied", "filled", "active", "queued_preopen"}
                for item in items
            )
        ):
            return None
        key = (date, revision, plan, stage)
        if self.store.has_stage(key) or (
            not rows and not self.store.has_new_classes(date, ready_classes)
        ):
            return None
        settings = self._delivery_settings()
        token = self._tenant_token(settings)
        url = report_url(self.config, self.signer, date, now=now)
        cards, partitions = _partition_cards(
            inspection,
            report_link=url,
            window_stage=stage,
            max_card_bytes=CARD_LIMIT,
        )
        bodies = [
            self._message_body(key, card, settings, part)
            for part, card in enumerate(cards, 1)
        ]
        if any(len(encode(body).encode()) > MESSAGE_LIMIT for body in bodies):
            raise NotificationError("Feishu message exceeds the supported size")
        part_ids = [[_item_key(item) for item in part] for part in partitions]
        summary = encode(
            [
                {
                    name: item.get(name)
                    for name in ("code", "direction_label", "route_label", "quantity")
                }
                for item in rows
            ]
        )
        with self.store.transaction() as db:
            if self.store.reserved(db, key) or (
                not rows and not self.store.has_new_classes(date, ready_classes, db=db)
            ):
                return None
            # Only a confirmed legacy text row can be replaced here.
            db.execute(f"DELETE FROM feishu_notifications WHERE {STAGE_KEY}", key)
            db.execute(
                """INSERT INTO feishu_notifications
                   (report_date, revision, plan_id, window_stage, status, pending_count,
                    items_summary, target_url, created_at, ready_classes_json, msg_type,
                    part_items_json)
                   VALUES (?, ?, ?, ?, 'unknown', ?, ?, ?, ?, ?, 'interactive', ?)""",
                (
                    *key,
                    len(rows),
                    summary,
                    url,
                    now.isoformat(),
                    encode(sorted(ready_classes)),
                    encode(part_ids),
                ),
            )
        message_ids = []
        for body in bodies:
            message_ids.append(self._post_message(body, settings=settings, token=token))
            if len(message_ids) < len(bodies):
                self._record_send(key, message_ids, now, complete=False)
        with self.card_updates:
            self._record_send(key, message_ids, now, complete=True)
            if self.inspect_report is not None:
                try:
                    latest = self.inspect_report(date, now=now)
                    if self._key(latest) == key[:3]:
                        updates = _cards_for_parts(latest, part_ids, url, stage)
                        for message_id, before, after in zip(
                            message_ids, cards, updates, strict=True
                        ):
                            if before != after:
                                self._patch_message(
                                    message_id, after, settings=settings, token=token
                                )
                except (NotificationError, OSError, ValueError, sqlite3.Error):
                    LOGGER.warning(
                        "Feishu initial card receipt sync is unavailable (%s)", date
                    )
            self._supersede(key, url, settings=settings, token=token)
        return message_ids[0]

    def _record_send(self, key, message_ids, now, *, complete):
        # Keep each confirmed part addressable, even when a later receipt is lost.
        with self.store.transaction() as db:
            db.execute(
                "UPDATE feishu_notifications SET status=?, feishu_message_id=?, "
                f"feishu_message_ids_json=?, sent_at=? WHERE {STAGE_KEY}",
                (
                    "sent" if complete else "unknown",
                    message_ids[0],
                    encode(message_ids),
                    now.isoformat() if complete else None,
                    *key,
                ),
            )

    def _supersede(self, key, url, *, settings, token):
        date, revision = key[:2]
        for row in self.store.rows(date):
            earlier_key = (date, row["revision"], row["plan_id"], row["window_stage"])
            if (
                earlier_key == key
                or not _interactive(row)
                or _column(row, "superseded_by")
            ):
                continue
            card = build_feishu_card(
                {"report_date": date, "revision": row["revision"]},
                report_link=url,
                window_stage=row["window_stage"],
                superseded_by=revision,
            )
            complete = True
            for message_id in _message_ids(row):
                try:
                    self._patch_message(
                        message_id, card, settings=settings, token=token
                    )
                except NotificationError:
                    complete = False
            if complete:
                with self.store.transaction() as db:
                    db.execute(
                        f"UPDATE feishu_notifications SET superseded_by=? "
                        f"WHERE {STAGE_KEY}",
                        (revision, *earlier_key),
                    )

    def sync_latest_card(self, inspection, *, message_id=None, now):
        date = inspection["report_date"]
        with self.card_updates:
            if self.inspect_report is not None:
                inspection = self.inspect_report(date, now=now)
            _, revision, plan = self._key(inspection)
            row = next(
                (
                    row
                    for row in self.store.rows(date)
                    if row["revision"] == revision
                    and row["plan_id"] == plan
                    and _interactive(row)
                    and not _column(row, "superseded_by")
                    and (message_id is None or message_id in _message_ids(row))
                ),
                None,
            )
            if row is None:
                return False
            message_ids = _message_ids(row)
            url = report_url(self.config, self.signer, date, now=now)
            parts = _column(row, "part_items_json")
            stage = row["window_stage"]
            cards = (
                _cards_for_parts(inspection, json.loads(parts), url, stage)
                if parts
                else [
                    build_feishu_card(inspection, report_link=url, window_stage=stage)
                ]
            )
            settings = self._delivery_settings()
            token = self._tenant_token(settings)
            for target, card in zip(
                message_ids, cards[: len(message_ids)], strict=True
            ):
                if message_id is None or message_id == target:
                    self._patch_message(target, card, settings=settings, token=token)
            return True


def _column(row, name):
    return row[name] if name in row.keys() else None


def _interactive(row):
    if "msg_type" in row.keys():
        return row["msg_type"] == "interactive"
    return _column(row, "ready_classes_json") is not None


def _message_ids(row):
    data = _column(row, "feishu_message_ids_json")
    return json.loads(data) if data else [row["feishu_message_id"]]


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


def _cards_for_parts(inspection, part_ids, url, stage):
    indexed = {_item_key(item): item for item in inspection["items"]}
    return [
        _part_card(
            inspection,
            [indexed[key] for key in keys if key in indexed],
            url,
            stage,
            index,
            len(part_ids),
        )
        for index, keys in enumerate(part_ids, 1)
    ]


def _partition_cards(inspection, *, report_link, window_stage, max_card_bytes):
    items = inspection["items"]
    single = _part_card(inspection, items, report_link, window_stage, 1, 1)
    if len(encode(single).encode()) <= max_card_bytes:
        return [single], [items]
    if not items:
        raise NotificationError("Feishu card header exceeds the supported size")
    parts, current = [], []
    # A title with the maximum possible part count bounds every final suffix.
    bound = max(len(items), 2)
    for item in items:
        candidate = [*current, item]
        card = _part_card(
            inspection, candidate, report_link, window_stage, bound, bound
        )
        if len(encode(card).encode()) > max_card_bytes:
            if not current:
                raise NotificationError(
                    "One Feishu report item exceeds the supported size"
                )
            parts.append(current)
            current = [item]
        else:
            current = candidate
    parts.append(current)
    cards = [
        _part_card(inspection, part, report_link, window_stage, index, len(parts))
        for index, part in enumerate(parts, 1)
    ]
    if any(len(encode(card).encode()) > max_card_bytes for card in cards):
        raise NotificationError("One Feishu report item exceeds the supported size")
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
                actionable = item["state"] == "actionable" and not planning_only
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
