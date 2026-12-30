"""Private read-only report server and background Trend V3 supervision."""

import argparse
import ipaddress
import logging
import plistlib
import re
import signal
import socket
import sqlite3
import sys
from datetime import datetime, time, timedelta
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
from urllib.parse import parse_qs, urlsplit

from .feishu_ws import FeishuWSWorker, bootstrap_endpoint
from .held_watch import write_held_watch
from .interactive_notify import (
    FeishuReportNotifier,
    NotificationError,
    report_url,
)
from .kelly_sync import KellySync
from .paper_approval import (
    DEFAULT_SETTINGS,
    ActionSigner,
    ApprovalConfig,
    ApprovalService,
    dispatch_mutated,
    is_allowed_client_ip,
    load_or_create_hmac_secret,
    read_release_pin,
    validate_bind_host,
)
from .paper_authority import private_bytes
from .paper_entry import encode
from .paper_evidence import TAIPEI, day, instant
from .paper_futu import BrokerUnavailable

REPORT = re.compile(r"/reports/(\d{4}-\d{2}-\d{2})")
COOKIE = "trend_v3_grant"


READONLY_POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; "
    "form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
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
        report = REPORT.fullmatch(target.path)
        if not (report or target.path == "/"):
            self._error(404, "日报页面不存在")
            return
        if report:
            date = report[1]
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
            self._exchange(f"/reports/{date}", token, grant, now)
        elif report:
            self._get_report(date)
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

    def _get_report(self, date):
        try:
            source = private_bytes(
                self.service.config.data_root / "reports" / f"{date}.html"
            )
            self.service.verify_readonly_report(date, expected_reader=source)
        except (OSError, ValueError, sqlite3.Error):
            self._error(404, "日报证据暂不可用")
            return
        self._response(
            200,
            source,
            "text/html; charset=utf-8",
            Content_Security_Policy=READONLY_POLICY,
        )

    def do_POST(self):
        self._response(405, Allow="GET")


class ApprovalHTTPServer(ThreadingHTTPServer):
    daemon_threads = False


class IPv6ApprovalHTTPServer(ApprovalHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        super().server_bind()


def build_server(service, *, port=None):
    host = validate_bind_host(service.config.bind_host)
    server_type = IPv6ApprovalHTTPServer if ":" in host else ApprovalHTTPServer
    server = server_type(
        (host, service.config.bind_port if port is None else port), ApprovalHandler
    )
    server.approval_service = service
    server.draining = Event()
    return server


LOGGER = logging.getLogger(__name__)


class Supervisor:
    def __init__(self, service, *, startup_pin, notifier=None, ws_worker=None):
        self.service = service
        self.startup_pin = startup_pin
        self.notifier = notifier
        self.ws_worker = ws_worker
        self.stopping = Event()
        self.maintenance_wake = service.maintenance_wake
        self.report_updates = SimpleQueue()
        self.pending_refreshes = set()
        self.position_workers = {}
        self.position_refresh = {}
        self.maintenance_errors = set()
        self.kelly_sync = KellySync(
            service.config, service.database, service.clock, self._kelly_report_update,
        )

    def _kelly_report_update(self):
        dates = report_days(self.service, self.service.clock())
        for report_day in dates:
            self.report_updates.put(report_day)
        if dates:
            self.maintenance_wake.set()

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
        dates = report_days(self.service, now)
        for date in sorted(dates):
            try:
                due = self.service.next_opening_wake(
                        date, now=self.service.clock(),
                    )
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

    def _sync_card(self, date, now, *, message_id=None):
        if self.notifier is None:
            return
        try:
            inspection = self.service.inspect_report(date, now=now)
            if message_id is None:
                self.notifier.sync_latest_card(inspection, now=now)
            else:
                self.notifier.sync_latest_card(
                    inspection, message_id=message_id, now=now,
                )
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
            now = self.service.clock()
            active_days = set(report_days(self.service, now))
            today = now.astimezone(TAIPEI).date()
            previous = (today - timedelta(days=1)).isoformat()

            self._flush_dispatch_updates()
            try:
                receipt_days = self.service.pending_receipt_days()
            except Exception:
                self._log_once("未结订单日期读取", today.isoformat())
                receipt_days = set()
            else:
                self.maintenance_errors.discard(("未结订单日期读取", today.isoformat()))
            for date in sorted(active_days | {previous} | receipt_days):
                if self.stopping.is_set():
                    return
                try:
                    changed = self.service.reconcile_active_orders(date, now=now)
                    if changed:
                        self._sync_card(date, self.service.clock())
                except Exception:
                    self._log_once("订单对账", date)
                else:
                    self.maintenance_errors.discard(("订单对账", date))

            self.kelly_sync.start(now)
            self._start_position_refresh(self.service.clock())

            if self.notifier is not None:
                for date in sorted(active_days):
                    try:
                        summary = self.service.verified_report_summary(date)
                        self.notifier.notify_daily_report_if_needed(summary, now=now)
                    except Exception:
                        self._log_once("飞书日报提醒", date)
                    else:
                        self.maintenance_errors.discard(("飞书日报提醒", date))

            previous_sent = False
            if self.notifier is not None:
                try:
                    previous_sent = bool(self.notifier.store.sent_parts(previous))
                except Exception:
                    self._log_once("昨日审批卡查询", previous)
                else:
                    self.maintenance_errors.discard(("昨日审批卡查询", previous))
                dates = active_days | ({previous} if previous_sent else set())
                for date in sorted(dates):
                    try:
                        summary = self.service.verified_report_summary(date)
                        self.notifier.retire_superseded_cards(
                            date, summary["revision"], now=now,
                        )
                    except Exception:
                        self._log_once("飞书旧审批卡退役", date)
                    else:
                        self.maintenance_errors.discard(("飞书旧审批卡退役", date))

            inspections = {}
            for date in sorted(active_days):
                try:
                    inspections[date] = self.service.inspect_report(date, now=now)
                except Exception:
                    self._log_once("模拟盘计划检查", date)
                else:
                    self.maintenance_errors.discard(("模拟盘计划检查", date))

            if self.notifier is not None:
                if previous_sent and previous not in active_days:
                    try:
                        inspections[previous] = self.service.inspect_report(
                            previous, now=now,
                        )
                    except Exception:
                        self._log_once("模拟盘计划检查", previous)
                    else:
                        self.maintenance_errors.discard(("模拟盘计划检查", previous))
                for date in sorted(active_days | {previous}):
                    inspection = inspections.get(date, dict(report_date=date, items=[]))
                    try:
                        self.notifier.notify_orders(inspection, now=now)
                    except Exception:
                        self._log_once("飞书委托消息", date)
                    else:
                        self.maintenance_errors.discard(("飞书委托消息", date))
                    try:
                        if date in inspections:
                            self.notifier.notify_if_needed(inspection, now=now)
                    except Exception:
                        self._log_once("飞书审批卡维护", date)
                    else:
                        self.maintenance_errors.discard(("飞书审批卡维护", date))
            try:
                write_held_watch(
                    self.service.config.data_root, self.service.database,
                    self.service.clock(),
                )
            except Exception:
                self._log_once("持仓观察名单", today.isoformat())
            else:
                self.maintenance_errors.discard(("持仓观察名单", today.isoformat()))
            at = self.service.clock().astimezone(TAIPEI)
            boundary = datetime.combine(at.date(), time(16), TAIPEI)
            if at >= boundary:
                boundary = datetime.combine(
                    at.date() + timedelta(days=1), time(0), TAIPEI
                )
            self.maintenance_wake.wait(min(10, (boundary - at).total_seconds()))

    def _start_position_refresh(self, now):
        date = (now.astimezone(TAIPEI) + timedelta(hours=8)).date().isoformat()
        for side in ("futu", "binance"):
            worker = self.position_workers.get(side)
            if worker is not None and worker.is_alive():
                continue
            previous, retry_at = self.position_refresh.get(side, (None, None))
            if previous == date and (retry_at is None or now < retry_at):
                continue
            self.position_workers[side] = Thread(
                target=self._refresh_positions, args=(side, date, now),
                name=f"trend-v3-positions-{side}", daemon=True,
            )
            self.position_workers[side].start()

    def _refresh_positions(self, side, date, now):
        refreshed = None
        try:
            with self.service._live({"date": date}, date) as entry:
                refreshed = entry.freeze_positions(now, side=side)
            failed = refreshed is False
        except Exception:
            failed = True
        key = ("持仓刷新", side)
        retry_at = self.service.clock() + timedelta(minutes=10) if failed else None
        self.position_refresh[side] = date, retry_at
        if failed:
            self._log_once(*key)
        else:
            self.maintenance_errors.discard(key)
        if refreshed is not None:
            self._kelly_report_update()

    def _flush_dispatch_updates(self):
        while True:
            try:
                self.pending_refreshes.add(self.report_updates.get_nowait())
            except Empty:
                break
        dates = self.pending_refreshes | self.service.pending_display_refreshes
        for date in sorted(dates):
            now = self.service.clock()
            if self.service._try_refresh_report(date, now):
                self.pending_refreshes.discard(date)
                self.maintenance_errors.discard(("报单后日报更新", date))
            else:
                self._log_once("报单后日报更新", date)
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
    with build_server(service) as server:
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
