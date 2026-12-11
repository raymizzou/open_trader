"""Private Trend V3 report and simulated order approval HTTP service."""

import argparse
import ipaddress
import logging
import plistlib
import re
import signal
import socket
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from html import escape
from html.parser import HTMLParser
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, SimpleQueue
from secrets import token_urlsafe
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

from .feishu_ws import FeishuWSWorker, bootstrap_endpoint
from .interactive_notify import (
    FeishuReportNotifier,
    NotificationError,
    decision_timing,
    report_url,
)
from .paper_approval import (
    DECISION_FIELDS,
    DEFAULT_SETTINGS,
    ActionSigner,
    ApprovalAuthError,
    ApprovalConfig,
    ApprovalService,
    ApprovalStaleError,
    ApprovalWindowError,
    dispatch_mutated,
    is_allowed_client_ip,
    load_or_create_hmac_secret,
    read_release_pin,
    validate_bind_host,
)
from .paper_authority import private_bytes, strict_json
from .paper_entry import encode
from .paper_evidence import TAIPEI, day, instant
from .paper_futu import BrokerUnavailable

REPORT = re.compile(r"/reports/(\d{4}-\d{2}-\d{2})")
STATE = re.compile(r"/api/reports/(\d{4}-\d{2}-\d{2})/state")
DECIDE = "/api/approvals/decide"
COOKIE = "trend_v3_grant"
MAX_BODY = 16 * 1024


def interactive_policy(nonce):
    return (
        "default-src 'none'; style-src 'unsafe-inline'; "
        f"script-src 'nonce-{nonce}'; connect-src 'self'; img-src 'self' data:; "
        "form-action 'self'; base-uri 'none'"
    )


def report_days(service, now):
    today = now.astimezone(TAIPEI).date()
    allowed = {today.isoformat()}
    if now.astimezone(TAIPEI).hour >= 16:
        allowed.add((today + timedelta(days=1)).isoformat())
    try:
        return sorted(
            [path.name for path in service.evidence.iterdir() if path.name in allowed],
            reverse=True,
        )
    except FileNotFoundError:
        return []


class ApprovalHandler(BaseHTTPRequestHandler):
    @property
    def service(self):
        return self.server.approval_service

    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, *_args):
        # The request target can contain a private grant.
        pass

    def _response(
        self, status, raw=b"", content_type="application/json; charset=utf-8", **headers
    ):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        if raw:
            self.wfile.write(raw)

    def _json(self, status, body):
        self._response(status, encode(body).encode())

    def _error(self, status, message):
        self._json(status, {"error": message})

    def _peer_allowed(self):
        if self.server.draining.is_set():
            self._error(503, "互动日报正在切换版本")
            return False
        if is_allowed_client_ip(self.client_address[0]):
            return True
        self._error(403, "没有访问权限")
        return False

    def _auth(self, report_date, now, *, query=None):
        signer = self.service.signer
        config = self.service.config
        if query is not None:
            return signer.verify_grant(query, now=now, report_date=report_date)
        login = self.headers.get_all("Tailscale-User-Login", [])
        if (
            config.trust_tailscale_serve_headers
            and ipaddress.ip_address(self.client_address[0]).is_loopback
            and len(login) == 1
            and login[0].lower() in config.allowed_tailscale_users
        ):
            return True
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return False
        return COOKIE in cookie and signer.verify_grant(
            cookie[COOKIE].value,
            now=now,
            report_date=report_date,
        )

    def _exchange(self, destination, token, grant, now):
        lifetime = int((instant(grant["expires_at"]) - now).total_seconds())
        secure = (
            "; Secure"
            if (self.service.config.external_base_url or "").startswith("https://")
            else ""
        )
        self._response(
            303,
            Location=destination,
            Set_Cookie=(
                f"{COOKIE}={token}; Max-Age={lifetime}; Path=/; HttpOnly; SameSite=Lax"
                f"{secure}"
            ),
        )

    def do_GET(self):
        if not self._peer_allowed():
            return
        # Only origin-form targets belong to this private origin.
        if not self.path.startswith("/") or self.path.startswith("//"):
            self._error(400, "日报路径无效")
            return
        target = urlsplit(self.path)
        now = self.service.clock()
        state = STATE.fullmatch(target.path)
        report = REPORT.fullmatch(target.path)
        if not (state or report or target.path == "/"):
            self._error(404, "日报页面不存在")
            return
        if match := state or report:
            date = match[1]
            if day(date) is None:
                self._error(404, "日报日期无效")
                return
        else:
            date = self._latest_day(now)
        tokens = parse_qs(target.query, keep_blank_values=True).get("grant", [])
        token = tokens[0] if len(tokens) == 1 else "" if tokens else None
        grant = self._auth(date, now, query=token)
        if not grant:
            self._error(403, "没有访问权限")
            return
        if date is None:
            self._error(404, "尚无可核实的日报")
            return
        if token is not None:
            self._exchange(
                target.path if state else f"/reports/{date}", token, grant, now
            )
        elif state:
            try:
                inspection = self.service.inspect_report(date, now=now)
            except (OSError, ValueError, sqlite3.Error):
                self._error(404, "日报证据暂不可用")
                return
            self._json(200, inspection)
        elif report:
            self._get_report(date, now)
        else:
            self._response(303, Location=f"/reports/{date}")

    def _latest_day(self, now):
        today = now.astimezone(TAIPEI).date()
        latest = today + timedelta(days=now.astimezone(TAIPEI).hour >= 16)
        try:
            candidates = sorted(
                (
                    path.name
                    for path in self.service.evidence.iterdir()
                    if day(path.name) and day(path.name) <= latest
                ),
                reverse=True,
            )
        except FileNotFoundError:
            return None
        for date in candidates:
            try:
                self.service.latest_report(date)
            except (OSError, ValueError, sqlite3.Error):
                continue
            return date
        return None

    def _get_report(self, date, now):
        try:
            source = private_bytes(
                self.service.config.data_root / "reports" / f"{date}.html"
            )
            inspection = self.service.inspect_report(
                date, now=now, expected_reader=source
            )
            nonce = token_urlsafe(18)
            document = augment_report_html(source, inspection, nonce=nonce)
        except (OSError, ValueError, sqlite3.Error):
            self._error(404, "日报证据暂不可用")
            return
        policy = interactive_policy(nonce) + "; frame-ancestors 'none'"
        self._response(
            200,
            document,
            "text/html; charset=utf-8",
            Content_Security_Policy=policy,
        )

    def _origin_allowed(self):
        sites = self.headers.get_all("Sec-Fetch-Site", [])
        if len(sites) > 1 or sites and sites[0] not in {"none", "same-origin"}:
            return False
        origins = self.headers.get_all("Origin", [])
        if len(origins) > 1:
            return False
        if not origins:
            return True
        config = self.service.config
        host, port = self.server.server_address[:2]
        if ":" in host:
            host = f"[{host}]"
        expected = config.external_base_url or f"http://{host}:{port}"
        return origins[0] == expected

    def do_POST(self):
        if not self._peer_allowed():
            return
        if self.path != DECIDE:
            self._error(404, "审批页面不存在")
            return
        if not self._origin_allowed():
            self._error(403, "跨站审批请求已拒绝")
            return
        types = self.headers.get_all("Content-Type", [])
        if len(types) != 1 or self.headers.get_content_type() != "application/json":
            self._error(415, "请提交 JSON 审批")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if (
            len(lengths) != 1
            or self.headers.get("Transfer-Encoding") is not None
            or not re.fullmatch(r"[0-9]{1,12}", lengths[0])
        ):
            self._error(400, "审批请求长度无效")
            return
        length = int(lengths[0])
        if length > MAX_BODY:
            self._error(413, "审批请求过长")
            return
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("incomplete body")
            payload = strict_json(raw)
        except (ValueError, OSError, RecursionError):
            self._error(400, "审批请求格式无效")
            return
        now = self.service.clock()
        date = payload.get("report_date") if isinstance(payload, dict) else None
        if not self._auth(date, now):
            self._error(403, "没有访问权限")
            return
        self._post_decide(payload, now)

    def _post_decide(self, payload, now):
        if (
            not isinstance(payload, dict)
            or payload.keys() != DECISION_FIELDS
            or not all(isinstance(value, str) for value in payload.values())
        ):
            self._error(400, "审批请求格式无效")
            return
        try:
            result = self.service.decide(**payload, now=now)
        except ApprovalAuthError as error:
            self._error(403, str(error))
        except (ApprovalWindowError, ApprovalStaleError) as error:
            self._error(409, str(error))
        except (BrokerUnavailable, OSError, ValueError, sqlite3.Error):
            self._error(503, "模拟盘状态暂不可用，请重新核对项目")
        else:
            self._sync_card(payload["report_date"], now)
            self._json(
                200,
                result
                | {"box_html": render_order_box(result["item"], result["report"])},
            )

    def _sync_card(self, date, now):
        if self.server.notifier is None:
            return
        try:
            inspection = self.service.inspect_report(date, now=now)
            self.server.notifier.sync_latest_card(inspection, now=now)
        except (
            BrokerUnavailable,
            NotificationError,
            OSError,
            ValueError,
            sqlite3.Error,
        ):
            if not self.server.card_sync_failed.is_set():
                self.server.card_sync_failed.set()
                LOGGER.warning("飞书审批回执更新暂不可用 (%s)", date)
        else:
            self.server.card_sync_failed.clear()


class ApprovalHTTPServer(ThreadingHTTPServer):
    daemon_threads = False


class IPv6ApprovalHTTPServer(ApprovalHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        super().server_bind()


def build_server(service, *, port=None, notifier=None):
    host = validate_bind_host(service.config.bind_host)
    server_type = IPv6ApprovalHTTPServer if ":" in host else ApprovalHTTPServer
    server = server_type(
        (host, service.config.bind_port if port is None else port), ApprovalHandler
    )
    server.approval_service = service
    server.notifier = notifier
    server.card_sync_failed = Event()
    server.draining = Event()
    return server


PAGE_STYLE = """<style>
.interactive-order-box{margin:.65rem 0;padding:.75rem;
  border:1px solid var(--rule,#b9c8bf);
  border-radius:.5rem;background:var(--wash,#f3f8f5);font-size:.9rem;overflow-wrap:anywhere}
.interactive-order-box p{margin:.3rem 0}
.interactive-order-box button{min-height:44px;padding:.45rem .8rem;
  margin:.4rem .4rem 0 0;border:1px solid #285e4e;border-radius:.35rem;
  background:#fff;color:#183e31;font:inherit}
.interactive-order-box button[data-action=approve]{background:#285e4e;color:#fff}
.interactive-order-box button:disabled{opacity:.65}
</style>"""


PAGE_SCRIPT = """
document.addEventListener('click', async (event) => {
  const button = event.target.closest('.interactive-order-box button[data-action]');
  if (!button || button.disabled) return;
  const box = button.closest('.interactive-order-box');
  const buttons = [...box.querySelectorAll('button')];
  const status = box.querySelector('[role=status]');
  const payload = JSON.parse(box.dataset.decision);
  buttons.forEach((control) => {control.disabled = true;});
  status.textContent = '正在确认…';
  try {
    const response = await fetch('/api/approvals/decide', {
      method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        ...payload, action: button.dataset.action, signature: button.dataset.signature
      })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || '审批暂不可用');
    const copies = document.querySelectorAll('.interactive-order-box[data-item-id]');
    copies.forEach((copy) => {
      if (copy.dataset.itemId === box.dataset.itemId) copy.outerHTML = result.box_html;
    });
  } catch (error) {
    status.textContent = error.message;
    buttons.forEach((control) => {control.disabled = false;});
  }
});
"""


def render_order_box(item, inspection):
    def value(key):
        raw = item.get(key)
        return escape(str(raw), quote=True) if raw is not None else ""

    item_id = value("item_id")
    lines = [f"<p><strong>{value('state_text')}</strong></p>"]
    if item.get("route_label"):
        lines.append(
            f"<p>{value('code')} · {value('direction_label')} "
            f"· {value('route_label')}</p>",
        )
    elif item.get("is_exit"):
        lines.append(f"<p>{value('code')}</p>")
    if item.get("is_exit"):
        if item.get("group_name"):
            lines.append(f"<p>{value('group_name')}</p>")
        if item.get("exit_trigger"):
            lines.append(f"<p>触发：{value('exit_trigger')}</p>")
    if item.get("quantity") is not None:
        position = (
            f" · 在仓 {value('position_quantity')}"
            if item.get("position_quantity") is not None
            else ""
        )
        lines.append(f"<p>数量 {value('quantity')} {value('unit')}{position}</p>")
    if item.get("reference_price") is not None:
        lines.append(
            f"<p>参考价 {value('reference_price')} "
            f"· 名义额 {value('notional')} {value('currency')}</p>",
        )
    if item.get("opens_at") and item.get("closes_at"):
        lines.append(
            f"<p>{value('opens_at')} 至 {value('closes_at')} {value('timezone')}</p>"
        )
    if item.get("order_id") is not None:
        lines.append(f"<p>订单 {value('order_id')}</p>")
    if item.get("filled") is not None:
        average = (
            f" · 成交均价 {value('avg_fill_price')}"
            if item.get("avg_fill_price")
            else ""
        )
        lines.append(f"<p>已成交 {value('filled')}{average}</p>")
    if item.get("reason_text"):
        lines.append(f"<p>{value('reason_text')}</p>")
    attrs = f' data-item-id="{item_id}"' if item_id else ""
    if item["state"] == "actionable":
        lines.append(f'<p class="interactive-timing-note">{decision_timing(item)}</p>')
        payload = {
            "report_date": inspection["report_date"],
            "revision": inspection["revision"],
            **{
                key: item[key]
                for key in ("plan_id", "item_id", "issued_at", "expires_at")
            },
        }
        attrs += f' data-decision="{escape(encode(payload), quote=True)}"'
        for action, label in (("approve", "同意"), ("deny", "拒绝")):
            lines.append(
                f'<button type="button" data-action="{action}" '
                f'data-signature="{value(action + "_token")}">【{label}】</button>',
            )
        lines.append('<p role="status" aria-live="polite"></p>')
    return f'<div class="interactive-order-box"{attrs}>{"".join(lines)}</div>'


@dataclass
class Element:
    tag: str
    attrs: dict
    parent: "Element | None"
    open_end: int
    classes: frozenset
    close: int | None = None
    text: list = field(default_factory=list)

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent


class ReportElements(HTMLParser):
    VOID = set(
        "area base br col embed hr img input link meta param source track wbr".split()
    )
    TEXT = {"reader-name", "class-name", "reader-marker", "reader-classification"}

    def __init__(self, source):
        super().__init__()
        self.stack = []
        self.nodes = []
        self.csp_spans = []
        self.lines = [0, *(match.end() for match in re.finditer("\n", source))]
        self.feed(source)
        self.close()

    def _offset(self):
        line, column = self.getpos()
        return self.lines[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag in self.VOID:
            self._record_csp(tag, attrs)
            return
        values = dict(attrs)
        element = Element(
            tag,
            values,
            self.stack[-1] if self.stack else None,
            self._offset() + len(self.get_starttag_text()) - 1,
            frozenset((values.get("class") or "").split()),
        )
        self.nodes.append(element)
        self.stack.append(element)

    def handle_startendtag(self, tag, attrs):
        self._record_csp(tag, attrs)

    def _record_csp(self, tag, attrs):
        if (
            tag == "meta"
            and (dict(attrs).get("http-equiv") or "").casefold()
            == "content-security-policy"
            and not any(element.tag == "template" for element in self.stack)
        ):
            start = self._offset()
            self.csp_spans.append((start, start + len(self.get_starttag_text())))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            element = self.stack[index]
            if element.tag == tag:
                element.close = self._offset()
                del self.stack[index:]
                break

    def handle_data(self, data):
        for element in reversed(self.stack):
            if element.classes & self.TEXT:
                if (
                    element.classes & {"class-name"}
                    and "ticker" in self.stack[-1].classes
                ):
                    continue
                element.text.append(data)


def _card_item(card, meta, group, ancestors, inspection):
    direction = next(
        (
            node.attrs["id"]
            for node in ancestors
            if node.attrs.get("id") in {"short", "long"}
        ),
        None,
    )
    group_name = meta.get(id(group), {}).get("class-name")
    values = meta.get(id(card), {})
    title = (
        card.attrs.get("data-code")
        or values.get("reader-name", "").split("·", 1)[0].strip()
    )
    matches = [
        item
        for item in inspection["items"]
        if not item.get("is_exit")
        and (direction is None or item["direction"] == direction)
        and (group_name is None or item["group_name"] == group_name)
        and title.casefold()
        in {item["code"].casefold(), item.get("report_code", "").casefold()}
    ]
    if matches:
        first = matches[0]
        identity = (first.get("plan_id"), first.get("item_id"), first["state"])
        if first.get("item_id") is not None:
            if all(
                (item.get("plan_id"), item.get("item_id"), item["state"]) == identity
                for item in matches
            ):
                return first
        elif all(
            item.get("item_id") is None
            and (item["state"], item.get("reason_text"))
            == (first["state"], first.get("reason_text"))
            for item in matches
        ):
            return first
    return {
        "state": "blocked",
        "state_text": "暂不可下单",
        "reason_text": inspection.get("unavailable_reason", "开仓证据待核"),
    }


def augment_report_html(source, inspection, *, nonce):
    """Insert interactive card controls without rewriting the verified reader."""
    document = source.decode("utf-8")
    parsed = ReportElements(document)
    nodes = [
        node
        for node in parsed.nodes
        if node.close is not None
        and not any(parent.tag == "template" for parent in node.ancestors())
    ]
    metadata = {}
    surfaces = {}
    for node in nodes:
        if node.tag == "article" and "reader-surface" in node.classes:
            card = next(
                (
                    parent
                    for parent in node.ancestors()
                    if "reader-card" in parent.classes
                ),
                None,
            )
            if card is not None:
                surfaces.setdefault(id(card), node)
        for name in node.classes & ReportElements.TEXT:
            container = "class-row" if name == "class-name" else "reader-card"
            parent = next(
                (parent for parent in node.ancestors() if container in parent.classes),
                None,
            )
            if parent is not None:
                meta = metadata.setdefault(id(parent), {})
                value = "".join(node.text).strip()
                if name == "reader-marker":
                    meta.setdefault(name, set()).add(value)
                else:
                    meta[name] = value
    inserts = {}
    for node in nodes:
        if node.tag == "li" and "reader-card" in node.classes:
            ancestors = tuple(node.ancestors())
            if any("entry-watch" in parent.classes for parent in ancestors):
                continue
            meta = metadata.get(id(node), {})
            candidate = (
                "应建观察仓" in meta.get("reader-marker", ())
                or meta.get("reader-classification") == "可开仓"
                or any("entry-positive" in parent.classes for parent in ancestors)
            )
            if not candidate:
                continue
            group = next(
                (parent for parent in ancestors if "class-row" in parent.classes), None
            )
            item = _card_item(node, metadata, group, ancestors, inspection)
            surface = surfaces.get(id(node), node)
            inserts[surface.close] = render_order_box(item, inspection)
            if group is not None and "open" not in group.attrs:
                inserts[group.open_end] = " open"
        elif node.tag == "section" and node.attrs.get("id") == "simulation":
            inserts[node.close] = "".join(
                render_order_box(item, inspection)
                for item in inspection["items"]
                if item.get("is_exit")
            )
    head = next((node.close for node in nodes if node.tag == "head"), 0)
    body = next((node.close for node in nodes if node.tag == "body"), len(document))
    inserts[head] = inserts.get(head, "") + PAGE_STYLE
    inserts[body] = (
        inserts.get(body, "")
        + f'<script nonce="{escape(nonce)}">{PAGE_SCRIPT}</script>'
    )
    policy = escape(interactive_policy(nonce), quote=True)
    meta = f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
    edits = [(start, end, meta) for start, end in parsed.csp_spans]
    edits.extend((offset, offset, markup) for offset, markup in inserts.items())
    for start, end, markup in sorted(edits, reverse=True):
        document = document[:start] + markup + document[end:]
    return document.encode()


LOGGER = logging.getLogger(__name__)


class Supervisor:
    def __init__(self, service, *, startup_pin, notifier=None, ws_worker=None):
        self.service = service
        self.startup_pin = startup_pin
        self.notifier = notifier
        self.ws_worker = ws_worker
        self.stopping = Event()
        self.maintenance_wake = Event()
        self.report_updates = SimpleQueue()
        self.pending_refreshes = set()
        self.maintenance_errors = set()

    def stop(self):
        self.stopping.set()
        self.service.wake_event.set()
        self.maintenance_wake.set()

    def run(self, *, on_drain=None):
        worker = Thread(target=self._maintain, name="trend-v3-interactive-maintenance")
        worker.start()
        try:
            if self.ws_worker is not None:
                self.ws_worker.start()
            while not self.stopping.is_set():
                if read_release_pin(self.service.config.home) != self.startup_pin:
                    LOGGER.info("Interactive report release changed")
                    return 0
                self.service.wake_event.clear()
                now = self.service.clock()
                wake = self._dispatch(now)
                timeout = (
                    min(0.25, max(0.01, (wake - self.service.clock()).total_seconds()))
                    if wake
                    else 0.25
                )
                self.service.wake_event.wait(timeout)
            return 0
        finally:
            self.stop()
            if on_drain is not None:
                on_drain()
            if self.ws_worker is not None:
                self.ws_worker.stop()
            worker.join()
            self._flush_dispatch_updates()

    def _dispatch(self, now):
        wake = None
        for date in report_days(self.service, now):
            try:
                due = self.service.next_opening_wake(date, now=self.service.clock())
                if due is not None and due <= self.service.clock():
                    outcomes = self.service.dispatch_due_openings(
                        date, now=self.service.clock(), refresh=False,
                    )
                    if dispatch_mutated(outcomes):
                        self.report_updates.put(date)
                        self.maintenance_wake.set()
                    due = self.service.next_opening_wake(date, now=self.service.clock())
            except (
                BrokerUnavailable,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                sqlite3.Error,
            ):
                self._log_once("预开盘调度", date)
                continue
            self.maintenance_errors.discard(("预开盘调度", date))
            if due is not None and (wake is None or due < wake):
                wake = due
        return wake

    def _log_once(self, operation, date):
        key = (operation, date)
        if key not in self.maintenance_errors:
            LOGGER.warning("%s暂不可用 (%s)", operation, date)
            self.maintenance_errors.add(key)

    def _sync_card(self, date, now):
        if self.notifier is None:
            return
        try:
            inspection = self.service.inspect_report(date, now=now)
            self.notifier.sync_latest_card(inspection, now=now)
        except (
            BrokerUnavailable,
            NotificationError,
            OSError,
            ValueError,
            sqlite3.Error,
        ):
            self._log_once("飞书审批回执更新", date)
        else:
            self.maintenance_errors.discard(("飞书审批回执更新", date))

    def _maintain(self):
        while not self.stopping.is_set():
            self.maintenance_wake.clear()
            self._flush_dispatch_updates()
            changed_days = set()
            now = self.service.clock()
            active_days = report_days(self.service, now)
            today = now.astimezone(TAIPEI).date()
            previous = (today - timedelta(days=1)).isoformat()
            for date in [*active_days, previous]:
                if self.stopping.is_set():
                    return
                try:
                    changed = self.service.reconcile_active_orders(date, now=now)
                except (
                    BrokerUnavailable,
                    OSError,
                    ValueError,
                    KeyError,
                    TypeError,
                    sqlite3.Error,
                ):
                    self._log_once("订单对账", date)
                else:
                    self.maintenance_errors.discard(("订单对账", date))
                    if changed:
                        changed_days.add(date)
            for date in sorted(changed_days):
                if self.stopping.is_set():
                    return
                self._sync_card(date, self.service.clock())
            if self.notifier is not None:
                for date in dict.fromkeys([*active_days, previous]):
                    if self.stopping.is_set():
                        return
                    try:
                        if (
                            date == previous
                            and not self.notifier.store.sent_parts(date)
                        ):
                            continue
                        now = self.service.clock()
                        inspection = self.service.inspect_report(date, now=now)
                        self.notifier.notify_if_needed(inspection, now=now)
                    except (
                        NotificationError,
                        OSError,
                        ValueError,
                        KeyError,
                        TypeError,
                        sqlite3.Error,
                    ):
                        self._log_once("飞书日报提醒", date)
                    else:
                        self.maintenance_errors.discard(("飞书日报提醒", date))
            at = self.service.clock().astimezone(TAIPEI)
            boundary = datetime.combine(at.date(), time(16), TAIPEI)
            if at >= boundary:
                boundary = datetime.combine(
                    at.date() + timedelta(days=1), time(0), TAIPEI
                )
            self.maintenance_wake.wait(min(10, (boundary - at).total_seconds()))

    def _flush_dispatch_updates(self):
        while True:
            try:
                self.pending_refreshes.add(self.report_updates.get_nowait())
            except Empty:
                break
        for date in sorted(self.pending_refreshes):
            now = self.service.clock()
            try:
                self.service.refresh_report(date, now=now)
            except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                self._log_once("报单后日报更新", date)
            else:
                self.pending_refreshes.discard(date)
                self.maintenance_errors.discard(("报单后日报更新", date))
            self._sync_card(date, now)


def serve(service, *, startup_pin):
    config = service.config
    notifier = (
        FeishuReportNotifier(
            config, service.signer, inspect_report=service.inspect_report,
            clock=service.clock,
        )
        if config.external_base_url is not None
        and config.feishu_alert_config_path.exists()
        else None
    )
    ws_worker = FeishuWSWorker(service, notifier) if notifier is not None else None
    with build_server(service, notifier=notifier) as server:
        supervisor = Supervisor(
            service, startup_pin=startup_pin, notifier=notifier, ws_worker=ws_worker
        )

        def stop(_sig, _frame):
            supervisor.stop()

        original = {
            sig: signal.signal(sig, stop) for sig in (signal.SIGINT, signal.SIGTERM)
        }
        http = Thread(
            target=server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="trend-v3-interactive-http",
        )

        def drain():
            server.draining.set()
            server.shutdown()

        http.start()
        try:
            return supervisor.run(on_drain=drain)
        finally:
            http.join()
            for sig, handler in original.items():
                signal.signal(sig, handler)


def launchd_plist(home, config_path):
    script = home / ".codex/skills/trend-v3-paper-entry/scripts/interactive_daemon.py"
    return plistlib.dumps(
        {
            "Label": "com.ray.trend-v3-interactive",
            "ProgramArguments": [
                sys.executable,
                str(script),
                "--config",
                str(config_path),
                "serve",
            ],
            "RunAtLoad": True,
            "KeepAlive": True,
        }
    )


def main(argv=None, *, launch_pin=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, help="Private interactive settings JSON")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("serve")
    commands.add_parser("feishu-check")
    commands.add_parser("render-launchd-plist")
    for command in ("inspect", "url"):
        selected = commands.add_parser(command)
        selected.add_argument("report_date", help="Taipei report day (YYYY-MM-DD)")
    args = parser.parse_args(argv)
    home = Path.home().resolve(strict=True)
    config_path = args.config or home / DEFAULT_SETTINGS
    if args.command == "render-launchd-plist":
        sys.stdout.buffer.write(launchd_plist(home, config_path))
        return 0
    try:
        config = ApprovalConfig.load(config_path, home=home)
        if args.command == "serve":
            pin = read_release_pin(home)
            if launch_pin is not None and pin != launch_pin:
                return 0
        if args.command == "feishu-check":
            bootstrap_endpoint(FeishuReportNotifier(config, None))
            print("飞书长连接入口已返回有效地址。")
            print(f"已配置 {len(config.allowed_feishu_open_ids)} 个授权操作者。")
            return 0
        signer = ActionSigner(load_or_create_hmac_secret(config.hmac_secret_path))
        service = ApprovalService(config, signer)
        if args.command == "inspect":
            print(encode(service.inspect_report(args.report_date)))
        elif args.command == "url":
            service.latest_report(args.report_date)
            print(report_url(config, signer, args.report_date, now=service.clock()))
        else:
            logging.basicConfig(level=logging.INFO)
            return serve(service, startup_pin=pin)
    except (
        BrokerUnavailable,
        NotificationError,
        KeyError,
        OSError,
        SyntaxError,
        TypeError,
        ValueError,
        sqlite3.Error,
    ):
        print("互动日报配置、报告或模拟盘状态暂不可用", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
