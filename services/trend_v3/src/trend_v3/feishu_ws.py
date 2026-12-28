"""Receive Feishu card decisions over an outbound TLS WebSocket."""

import base64
import fcntl
import hashlib
import logging
import os
import re
import socket
import sqlite3
import ssl
import stat
import struct
import zlib
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import timedelta
from http.client import HTTPException
from queue import Empty, Queue
from threading import BoundedSemaphore, Condition, Event, Lock, Thread
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from .interactive_notify import RESPONSE_LIMIT, NotificationError, request_json_https
from .paper_approval import DECISION_FIELDS, ApprovalAuthError
from .paper_authority import require_private_dir, strict_json
from .paper_entry import encode
from .paper_evidence import instant
from .paper_futu import BrokerUnavailable

LOGGER = logging.getLogger(__name__)
WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
FRAME_NUMBERS = ("seq_id", "log_id", "service", "method")
FRAME_BYTES = {6: "payload_encoding", 7: "payload_type", 8: "payload", 9: "log_id_new"}


def _varint(number):
    if not 0 <= number < 1 << 64:
        raise ValueError("invalid protobuf integer")
    raw = bytearray()
    while number >= 128:
        raw.append((number & 127) | 128)
        number >>= 7
    raw.append(number)
    return bytes(raw)


def _read_varint(raw, offset):
    value = 0
    for shift in range(0, 70, 7):
        if offset >= len(raw):
            break
        byte = raw[offset]
        offset += 1
        if shift == 63 and byte > 1:
            break
        value |= (byte & 127) << shift
        if byte < 128:
            return value, offset
    raise ValueError("invalid or truncated protobuf varint")


def _fields(raw):
    offset = 0
    while offset < len(raw):
        tag, offset = _read_varint(raw, offset)
        field, wire = tag >> 3, tag & 7
        if not 0 < field < 1 << 29 or wire not in (0, 1, 2, 5):
            raise ValueError("unsupported protobuf field")
        if wire == 0:
            value, offset = _read_varint(raw, offset)
        else:
            size = 8 if wire == 1 else 4
            if wire == 2:
                size, offset = _read_varint(raw, offset)
            end = offset + size
            if end > len(raw):
                raise ValueError("truncated protobuf field")
            value, offset = raw[offset:end], end
        yield field, wire, value


def _length_field(field, value):
    return _varint(field << 3 | 2) + _varint(len(value)) + value


def _header(raw):
    values = {
        field: value.decode("utf-8")
        for field, wire, value in _fields(raw)
        if wire == 2 and field in (1, 2)
    }
    if values.keys() != {1, 2}:
        raise ValueError("incomplete Feishu frame header")
    return values[1], values[2]


@dataclass
class Frame:
    seq_id: int
    log_id: int
    service: int
    method: int
    headers: list[tuple[str, str]] = dataclass_field(default_factory=list)
    payload_encoding: str = ""
    payload_type: str = ""
    payload: bytes = b""
    log_id_new: str = ""

    def encode(self):
        parts = []
        for field, name in enumerate(FRAME_NUMBERS, 1):
            value = getattr(self, name)
            if field in (3, 4):
                if not -(1 << 31) <= value < 1 << 31:
                    raise ValueError("invalid protobuf int32")
                value &= (1 << 64) - 1
            parts.append(_varint(field << 3) + _varint(value))
        parts.extend(
            _length_field(
                5, _length_field(1, key.encode()) + _length_field(2, value.encode())
            )
            for key, value in self.headers
        )
        for field, name in FRAME_BYTES.items():
            value = getattr(self, name)
            if value:
                parts.append(
                    _length_field(field, value if field == 8 else value.encode())
                )
        raw = b"".join(parts)
        if len(raw) > RESPONSE_LIMIT:
            raise ValueError("Feishu frame exceeds the supported size")
        return raw

    @classmethod
    def decode(cls, raw):
        if len(raw) > RESPONSE_LIMIT:
            raise ValueError("Feishu frame exceeds the supported size")
        numbers, optional, headers = {}, {}, []
        for field, wire, value in _fields(raw):
            if wire == 0 and field in (1, 2, 3, 4):
                if field in (3, 4):
                    value &= 0xFFFFFFFF
                    if value >= 0x80000000:
                        value -= 0x100000000
                numbers[field] = value
            elif wire == 2 and field == 5:
                headers.append(_header(value))
            elif wire == 2 and field in FRAME_BYTES:
                optional[FRAME_BYTES[field]] = (
                    value if field == 8 else value.decode("utf-8")
                )
        if len(numbers) != 4:
            raise ValueError("incomplete Feishu frame")
        return cls(*(numbers[index] for index in range(1, 5)), headers, **optional)


def payload_bytes(encoding, raw):
    if len(raw) > RESPONSE_LIMIT:
        raise ValueError("Feishu payload exceeds the supported size")
    if encoding in ("", "identity"):
        return raw
    if encoding != "gzip":
        raise ValueError("unsupported Feishu payload encoding")
    try:
        reader = zlib.decompressobj(16 + zlib.MAX_WBITS)
        payload = reader.decompress(raw, RESPONSE_LIMIT + 1)
    except zlib.error:
        raise ValueError("invalid Feishu gzip payload") from None
    if len(payload) > RESPONSE_LIMIT or not reader.eof or reader.unused_data:
        raise ValueError("invalid or oversized Feishu gzip payload")
    return payload


@dataclass
class _Fragments:
    started: float
    total: int
    encoding: str
    parts: dict[int, bytes] = dataclass_field(default_factory=dict)
    size: int = 0


class FragmentBuffer:
    def __init__(self):
        self.pending = {}

    def add(self, frame, *, now):
        for key, entry in list(self.pending.items()):
            if now - entry.started >= 30:
                del self.pending[key]
        headers = dict(frame.headers)
        total = int(headers.get("sum", "1"))
        if total == 1:
            return frame.payload
        index = int(headers.get("seq", "-1"))
        message = headers.get("message_id")
        if not 1 < total <= 256 or not 0 <= index < total or not message:
            raise ValueError("invalid Feishu fragment")
        key = (frame.service, message)
        entry = self.pending.get(key)
        if entry is None:
            if len(self.pending) >= 64:
                del self.pending[next(iter(self.pending))]
            entry = self.pending[key] = _Fragments(now, total, frame.payload_encoding)
        if (entry.total, entry.encoding) != (total, frame.payload_encoding) or (
            index in entry.parts and entry.parts[index] != frame.payload
        ):
            del self.pending[key]
            raise ValueError("conflicting Feishu fragments")
        if index not in entry.parts:
            entry.parts[index] = frame.payload
            entry.size += len(frame.payload)
        if entry.size > RESPONSE_LIMIT:
            del self.pending[key]
            raise ValueError("Feishu fragments exceed the supported size")
        if len(entry.parts) != total:
            return None
        del self.pending[key]
        return b"".join(entry.parts[index] for index in range(total))


def _tls_socket(host, port, timeout):
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    raw = socket.create_connection((host, port), timeout=timeout)
    try:
        return context.wrap_socket(raw, server_hostname=host)
    except (OSError, ValueError):
        raw.close()
        raise


def _websocket_url(url):
    endpoint = urlsplit(url)
    if (
        endpoint.scheme != "wss"
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.password is not None
        or endpoint.fragment
        or endpoint.port == 0
        or not all(33 <= ord(char) <= 126 for char in url)
    ):
        raise ValueError("Feishu WebSocket endpoint must use wss")
    return endpoint


class FeishuWebSocket:
    def __init__(self, url, *, socket_factory=_tls_socket):
        self.url = _websocket_url(url)
        self.socket_factory = socket_factory
        self._socket = None
        self._buffer = bytearray()
        self._write_lock = Lock()
        self._fragments = None

    def __enter__(self):
        endpoint = self.url
        sock = self.socket_factory(endpoint.hostname, endpoint.port or 443, 5)
        self._socket = sock
        try:
            self._upgrade(sock)
            sock.settimeout(1)
        except (OSError, ValueError):
            self.close()
            raise
        return self

    def _upgrade(self, sock):
        key = base64.b64encode(os.urandom(16))
        endpoint = self.url
        path = endpoint.path or "/"
        if endpoint.query:
            path += "?" + endpoint.query
        sock.sendall(
            f"GET {path} HTTP/1.1\r\nHost: {endpoint.netloc}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Version: 13\r\n".encode()
            + b"Sec-WebSocket-Key: "
            + key
            + b"\r\n\r\n"
        )
        delimiter = b"\r\n\r\n"
        deadline = monotonic() + 5
        while (index := self._buffer.find(delimiter)) < 0:
            if len(self._buffer) >= 16_384 or monotonic() >= deadline:
                raise ValueError("invalid Feishu WebSocket handshake")
            self._read(sock, 4096)
        if index >= 16_384:
            raise ValueError("invalid Feishu WebSocket handshake")
        status, *lines = self._buffer[:index].decode("ascii").split("\r\n")
        del self._buffer[: index + len(delimiter)]
        headers = {}
        for line in lines:
            name, separator, value = line.partition(":")
            if not separator:
                raise ValueError("invalid Feishu WebSocket handshake header")
            name = name.lower()
            headers.setdefault(name, []).append(value.strip())
        accept = base64.b64encode(hashlib.sha1(key + WS_GUID).digest()).decode("ascii")
        if (
            status.split(maxsplit=2)[:2] != ["HTTP/1.1", "101"]
            or headers.get("sec-websocket-accept") != [accept]
            or [v.lower() for v in headers.get("upgrade", [])] != ["websocket"]
            or "upgrade"
            not in {
                token.strip().lower()
                for value in headers.get("connection", [])
                for token in value.split(",")
            }
            or headers.get("sec-websocket-extensions")
        ):
            raise ValueError("Feishu WebSocket upgrade rejected")

    def _read(self, sock, size):
        received = sock.recv(size)
        if not received:
            raise ConnectionError("Feishu WebSocket disconnected")
        self._buffer.extend(received)

    def _fill(self, length):
        sock = self._socket
        if sock is None:
            raise ConnectionError("Feishu WebSocket is closed")
        while len(self._buffer) < length:
            self._read(sock, min(65_536, length - len(self._buffer)))

    def _receive_frame(self):
        self._fill(2)
        flags, size = self._buffer[:2]
        fin = bool(flags & 0x80)
        opcode = flags & 0x0F
        if flags & 0x70 or size & 0x80 or opcode not in (0, 2, 8, 9, 10):
            raise ValueError("invalid Feishu WebSocket frame")
        if opcode >= 8 and (not fin or size > 125):
            raise ValueError("invalid Feishu WebSocket control frame")
        offset = 2
        if size >= 126:
            offset = 4 if size == 126 else 10
            self._fill(offset)
            expanded = int.from_bytes(self._buffer[2:offset], "big")
            if expanded < (126 if size == 126 else 65_536):
                raise ValueError("invalid Feishu WebSocket length")
            size = expanded
        if size > RESPONSE_LIMIT:
            raise ValueError("Feishu WebSocket message exceeds the supported size")
        self._fill(offset + size)
        payload = bytes(self._buffer[offset : offset + size])
        del self._buffer[: offset + size]
        return fin, opcode, payload

    def receive(self):
        while True:
            fin, opcode, payload = self._receive_frame()
            if opcode == 8:
                if len(payload) == 1:
                    raise ValueError("invalid Feishu WebSocket close frame")
                self._send_frame(8, payload)
                raise ConnectionError("Feishu closed the WebSocket")
            if opcode == 9:
                self._send_frame(10, payload)
                continue
            if opcode == 10:
                continue
            if opcode == 2 and self._fragments is None:
                if fin:
                    return payload
                self._fragments = bytearray(payload)
            elif opcode == 0 and self._fragments is not None:
                if len(self._fragments) + len(payload) > RESPONSE_LIMIT:
                    raise ValueError(
                        "Feishu WebSocket message exceeds the supported size"
                    )
                self._fragments.extend(payload)
                if fin:
                    complete = bytes(self._fragments)
                    self._fragments = None
                    return complete
            else:
                raise ValueError("invalid Feishu WebSocket continuation")

    def _send_frame(self, opcode, payload):
        size = len(payload)
        if size > RESPONSE_LIMIT:
            raise ValueError("Feishu WebSocket message exceeds the supported size")
        if size < 126:
            length = bytes([size | 0x80])
        elif size < 65_536:
            length = b"\xfe" + struct.pack("!H", size)
        else:
            length = b"\xff" + struct.pack("!Q", size)
        mask = os.urandom(4)
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        with self._write_lock:
            if self._socket is None:
                raise ConnectionError("Feishu WebSocket is closed")
            self._socket.sendall(bytes([0x80 | opcode]) + length + mask + masked)

    def send(self, payload):
        self._send_frame(2, payload)

    def close(self):
        with self._write_lock:
            if self._socket is None:
                return
            sock, self._socket = self._socket, None
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            sock.close()

    def __exit__(self, *_args):
        self.close()


class FeishuCardActionHandler:
    def __init__(self, service, notifier, *, capacity=32):
        self.service = service
        self.notifier = notifier
        self.fragments = FragmentBuffer()
        self.jobs = Queue(maxsize=capacity)
        self.slots = BoundedSemaphore(capacity)
        self.stopping = Event()
        self.idle = Condition()
        self.pending = 0
        self.worker = Thread(target=self._execute, name="trend-v3-feishu-decisions")

    def __enter__(self):
        self.worker.start()
        return self

    def __exit__(self, *_args):
        self.stopping.set()
        self.worker.join()

    def wait_idle(self, timeout=5.0):
        with self.idle:
            return self.idle.wait_for(lambda: self.pending == 0, timeout=timeout)

    @staticmethod
    def _ack(frame, start, send, toast=None):
        data = (
            base64.b64encode(encode({"toast": toast}).encode()).decode()
            if toast
            else ""
        )
        send(
            replace(
                frame,
                headers=[
                    (key, value) for key, value in frame.headers if key != "biz_rt"
                ]
                + [("biz_rt", str(int((monotonic() - start) * 1000)))],
                payload_encoding="",
                payload=encode({"code": 200, "headers": {}, "data": data}).encode(),
            )
        )

    def handle(self, frame, send):
        start = monotonic()
        if frame.method != 1:
            return
        kind = dict(frame.headers).get("type")
        if kind not in {"card", "event"}:
            self._ack(frame, start, send)
            return
        try:
            raw = self.fragments.add(frame, now=start)
            if raw is None:
                return
            callback = self._callback(
                strict_json(payload_bytes(frame.payload_encoding, raw)), kind
            )
            if callback is not None:
                operator, message_id, value = callback
                received_at = self.service.clock()
                self._validate(operator, message_id, value, received_at)
        except (
            AttributeError,
            KeyError,
            TypeError,
            ValueError,
            RecursionError,
        ) as error:
            message = (
                str(error) if isinstance(error, _CallbackError) else "互动审批请求无效"
            )
            self._ack(frame, start, send, {"type": "error", "content": message})
            if (
                isinstance(error, _CallbackError) and error.refresh
                and self.worker.is_alive() and not self.stopping.is_set()
                and self.slots.acquire(blocking=False)
            ):
                with self.idle:
                    self.pending += 1
                self.jobs.put_nowait((value, message_id, received_at, message))
            return
        if callback is None:
            self._ack(frame, start, send)
            return
        if not self.worker.is_alive():
            self._ack(
                frame,
                start,
                send,
                {"type": "error", "content": "审批后台未就绪，请稍后重试"},
            )
            return
        if self.stopping.is_set() or not self.slots.acquire(blocking=False):
            self._ack(
                frame, start, send, {"type": "error", "content": "审批繁忙，请稍后重试"}
            )
            return
        with self.idle:
            self.pending += 1
        try:
            self._ack(
                frame,
                start,
                send,
                {"type": "info", "content": "已受理，正在执行并更新卡片…"},
            )
        except BaseException:
            self._complete()
            raise
        self.jobs.put_nowait((value, message_id, received_at, None))

    @staticmethod
    def _callback(payload, kind):
        if not isinstance(payload, dict):
            raise _CallbackError("互动审批请求无效")
        if "header" in payload:
            if payload["header"].get("event_type") != "card.action.trigger":
                return None
            event = payload["event"]
            return (
                event["operator"]["open_id"],
                event["context"]["open_message_id"],
                event["action"]["value"],
            )
        if kind == "card" or "action" in payload:
            return (
                payload.get("open_id"),
                payload.get("open_message_id"),
                payload["action"]["value"],
            )
        return None

    def _validate(self, operator, message_id, value, received_at):
        if (
            not isinstance(operator, str)
            or operator not in self.service.config.allowed_feishu_open_ids
        ):
            LOGGER.warning("Ignoring unauthorised Feishu card operator")
            if isinstance(operator, str) and re.fullmatch(
                r"[A-Za-z0-9_-]{1,256}", operator
            ):
                self._record_operator(operator, received_at)
            raise _CallbackError("未授权飞书操作者，已拒绝执行")
        if (
            not isinstance(message_id, str)
            or not message_id
            or len(message_id) > 256
            or not isinstance(value, dict)
            or value.keys() != DECISION_FIELDS
            or not all(isinstance(field, str) and field for field in value.values())
            or value["action"] not in {"approve", "deny", "withdraw"}
        ):
            raise _CallbackError("互动审批请求无效")
        try:
            self.service.validate_decision(**value, now=received_at)
        except ApprovalAuthError as error:
            expires = instant(value["expires_at"])
            refresh = False
            if expires is not None and received_at >= expires:
                try:
                    self.service.validate_decision(
                        **value, now=expires - timedelta(microseconds=1),
                    )
                except (ValueError, OverflowError):
                    pass
                else:
                    refresh = self._confirmed_action(value, message_id)
            raise _CallbackError(str(error), refresh=refresh) from None
        except ValueError as error:
            raise _CallbackError(str(error)) from None
        if value["action"] == "approve" and not self._confirmed_action(
            value, message_id,
        ):
            raise _CallbackError(
                "当前卡片送达状态未确认，无法保障撤回与回执同步，请待状态核实"
            )

    def _confirmed_action(self, value, message_id):
        if self.notifier is None:
            return True
        try:
            return self.notifier.store.confirms_action(
                value["report_date"], value["revision"], value["plan_id"],
                message_id, value["item_id"],
            )
        except (OSError, ValueError, sqlite3.Error):
            LOGGER.warning("Feishu card delivery could not be verified")
            return False

    def _record_operator(self, open_id, received_at):
        directory = self.service.config.hmac_secret_path.parent
        log = directory / "feishu-auth.log"
        line = f"{received_at.isoformat()} unauthorized_open_id={open_id}\n".encode()
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            require_private_dir(directory)
            if directory.resolve() != directory:
                raise PermissionError("Feishu auth log directory must be canonical")
            fd = os.open(
                log,
                os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK,
                0o600,
            )
            with os.fdopen(fd, "ab") as stream:
                fcntl.flock(stream, fcntl.LOCK_EX)
                info = os.fstat(stream.fileno())
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or info.st_mode & 0o077
                ):
                    raise PermissionError("Feishu auth log must be private")
                if info.st_size + len(line) > 64 * 1024:
                    stream.truncate(0)
                stream.write(line)
        except (OSError, ValueError):
            LOGGER.warning("Private Feishu operator diagnostic is unavailable")

    def _complete(self):
        with self.idle:
            self.pending -= 1
            self.slots.release()
            self.idle.notify_all()

    def _execute(self):
        while not self.stopping.is_set() or not self.jobs.empty():
            try:
                value, message_id, received_at, rejected = self.jobs.get(timeout=0.25)
            except Empty:
                continue
            try:
                if rejected is None:
                    self._decide(value, message_id, received_at)
                else:
                    self._sync_decision(value, message_id, rejected)
            except Exception:
                LOGGER.warning(
                    "Unexpected Feishu decision job failure (%s)", value["report_date"]
                )
            finally:
                self.jobs.task_done()
                self._complete()

    def _decide(self, value, message_id, received_at):
        date = value["report_date"]
        approving = value["action"] == "approve"
        card_updated = approving and not self._confirmed_action(value, message_id)
        rejected = "审批卡片已更新，请在新卡上操作" if card_updated else None
        try:
            if not card_updated:
                self.service.decide(**value, now=received_at)
        except (BrokerUnavailable, OSError, ValueError, sqlite3.Error) as error:
            rejected = str(error) if isinstance(error, ValueError) else "审批状态待核"
            LOGGER.warning("Feishu card decision could not complete (%s)", date)
        if approving and rejected is not None and self.notifier is not None:
            try:
                self.notifier.notify_rejected_click(
                    value, received_at, rejected, known_unsent=card_updated,
                )
            except (NotificationError, OSError, ValueError, sqlite3.Error):
                LOGGER.warning("Could not report the rejected click (%s)", date)
        if not card_updated:
            self._sync_decision(value, message_id, rejected)

    def _sync_decision(self, value, message_id, rejected):
        date = value["report_date"]
        options = {}
        if rejected is not None and value["action"] == "withdraw":
            options["feedback"] = {value["item_id"]: f"撤回未生效：{rejected}"}
        try:
            now = self.service.clock()
            inspection = self.service.inspect_report(date, now=now)
            self.notifier.sync_latest_card(
                inspection, message_id=message_id, now=now, **options,
            )
        except (
            BrokerUnavailable,
            NotificationError,
            OSError,
            ValueError,
            sqlite3.Error,
        ):
            LOGGER.warning("Could not update Feishu decision receipt (%s)", date)


class _CallbackError(ValueError):
    def __init__(self, message, *, refresh=False):
        super().__init__(message)
        self.refresh = refresh


class FeishuWSWorker:
    def __init__(
        self,
        service,
        notifier,
        *,
        request_json=request_json_https,
        websocket_factory=FeishuWebSocket,
        reconnect_delay=1,
    ):
        self.notifier = notifier
        self.request_json = request_json
        self.websocket_factory = websocket_factory
        self.reconnect_delay = reconnect_delay
        self.stopping = Event()
        self.connection_lock = Lock()
        self.connection = None
        self.handler = FeishuCardActionHandler(service, notifier)
        self.worker = Thread(target=self.run, name="trend-v3-feishu-websocket")

    def start(self):
        self.worker.start()

    def is_alive(self):
        return self.worker.is_alive()

    def stop(self):
        self.stopping.set()
        with self.connection_lock:
            if self.connection is not None:
                self.connection.close()
        if self.worker.ident is not None:
            self.worker.join()

    def wait_idle(self, timeout=5.0):
        return self.handler.wait_idle(timeout)

    def run(self):
        delay = self.reconnect_delay
        reported = False
        with self.handler:
            while not self.stopping.is_set():
                try:
                    url, settings = bootstrap_endpoint(
                        self.notifier, request_json=self.request_json
                    )
                    delay = max(
                        self.reconnect_delay,
                        _interval(
                            settings, "ReconnectInterval", self.reconnect_delay, 60
                        ),
                    )
                    if self.stopping.is_set():
                        break
                    with self.websocket_factory(url) as connection:
                        with self.connection_lock:
                            if self.stopping.is_set():
                                break
                            self.connection = connection
                        try:
                            reported = False
                            self._consume(connection, url, settings)
                        finally:
                            with self.connection_lock:
                                self.connection = None
                except (
                    NotificationError,
                    OSError,
                    ValueError,
                    KeyError,
                    TypeError,
                    AttributeError,
                ):
                    if not self.stopping.is_set() and not reported:
                        LOGGER.warning(
                            "Feishu outbound connection unavailable; will retry"
                        )
                        reported = True
                self.stopping.wait(delay)
                delay = min(60, max(self.reconnect_delay, delay * 2))

    def _consume(self, connection, url, settings):
        service = int(parse_qs(urlsplit(url).query).get("service_id", ["0"])[0])
        period = _interval(settings, "PingInterval", 120, 600) or 120
        next_ping = monotonic()
        while not self.stopping.is_set():
            if monotonic() >= next_ping:
                connection.send(Frame(0, 0, service, 0, [("type", "ping")]).encode())
                next_ping = monotonic() + period
            try:
                raw = connection.receive()
            except TimeoutError:
                continue
            frame = Frame.decode(raw)
            if frame.method == 0 and dict(frame.headers).get("type") == "pong":
                if frame.payload:
                    configuration = strict_json(
                        payload_bytes(frame.payload_encoding, frame.payload)
                    )
                    period = (
                        _interval(configuration, "PingInterval", period, 600) or period
                    )
                    next_ping = monotonic() + period
            else:
                self.handler.handle(
                    frame, lambda reply: connection.send(reply.encode())
                )


def bootstrap_endpoint(notifier, *, request_json=request_json_https):
    base, app_id, secret, *_ = notifier._settings()
    origin = urlsplit(base).netloc
    try:
        response = request_json(
            f"https://{origin}/callback/ws/endpoint",
            {"AppID": app_id, "AppSecret": secret},
            {"locale": "zh_cn"},
            5,
        )
    except HTTPException:
        raise NotificationError("Feishu WebSocket endpoint is unavailable") from None
    if not isinstance(response, dict) or response.get("code") not in (0, "0"):
        raise NotificationError("Feishu WebSocket endpoint is unavailable")
    data = response.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("URL"), str):
        raise NotificationError("Feishu WebSocket endpoint is unavailable")
    url = data["URL"]
    _websocket_url(url)
    return url, data.get("ClientConfig") or {}


def _interval(config, key, default, maximum):
    value = config.get(key, default)
    return (
        min(maximum, value) if type(value) in (int, float) and value >= 0 else default
    )
