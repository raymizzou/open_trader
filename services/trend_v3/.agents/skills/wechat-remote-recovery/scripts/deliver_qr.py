"""Deliver verified WeChat login QR screenshots via private Feishu DM or iCloud."""

from __future__ import annotations

import argparse
import errno
import fcntl
import json
import os
import re
import secrets
import ssl
import stat
import subprocess
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener
from zoneinfo import ZoneInfo

DEFAULT_ALERT_CONFIG = Path(".config/trend-animals/wechat-alert.json")
DAILY_STATE = Path(".config/trend-animals/daily-state")
TAIPEI = ZoneInfo("Asia/Taipei")
DEFAULT_RECOVERY_CONFIG = Path(".config/trend-animals/wechat-recovery.json")
DEFAULT_CLOUD_METADATA_BIN = Path(".config/trend-animals/cloud-metadata")
DEFAULT_FEISHU_API_BASE = "https://open.feishu.cn/open-apis"
ALLOWED_QR_RECEIVE_TYPES = frozenset({"open_id", "user_id", "union_id", "email"})
FEISHU_REQUIRED_KEYS = ("app_id", "app_secret", "receive_id_type", "receive_id")
QR_ICLOUD_NAME_RE = re.compile(r"wechat-login-qr-[0-9A-Za-z._-]+\.png")
FILE_LIMIT = 65_536
QR_IMAGE_LIMIT = 10 * 1024 * 1024
RESPONSE_LIMIT = 1024 * 1024
DEFAULT_HTTP_TIMEOUT = 45.0
FEISHU_MISSING_UPLOAD_SCOPE_CODE = 99991672


@dataclass(frozen=True)
class FeishuConfig:
    app_id: str
    app_secret: str
    receive_id_type: str
    receive_id: str
    api_base: str = DEFAULT_FEISHU_API_BASE


@dataclass(frozen=True)
class RecoveryConfig:
    icloud_dir: Path | None = None
    expected_owner: str | None = None
    cloud_metadata_bin: Path | None = None


@dataclass(frozen=True)
class DeliveryResult:
    status: str
    channel: str
    image_key: str | None = None
    message_id: str | None = None
    remote_path: str | None = None
    reason: str | None = None
    local_cleanup_ok: bool = True
    cleanup_error: str | None = None


class DeliveryInputError(ValueError):
    """Input/config validation failure carrying local QR cleanup status."""

    def __init__(
        self,
        message: str,
        *,
        local_cleanup_ok: bool = True,
        cleanup_error: str | None = None,
    ) -> None:
        super().__init__(message)
        self.local_cleanup_ok = local_cleanup_ok
        self.cleanup_error = cleanup_error


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_canonical_dir(path: Path) -> int:
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("noncanonical path")
    dir_flags = os.O_RDONLY | os.O_DIRECTORY
    fd = os.open("/", dir_flags)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, dir_flags | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as error:
                if error.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise ValueError(
                        "symlink directory component is forbidden"
                    ) from error
                raise
            os.close(fd)
            fd = child
        return fd
    except Exception:
        os.close(fd)
        raise


def _read_private_bytes(path: Path, *, limit: int = FILE_LIMIT) -> bytes:
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("invalid private config path")
    dir_fd = _open_canonical_dir(path.parent)
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        try:
            fd = os.open(path.name, flags, dir_fd=dir_fd)
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise ValueError("symlink config path is forbidden") from error
            raise
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or (info.st_mode & 0o077) != 0
                or info.st_size > limit
            ):
                raise ValueError("private config must be owner-only regular 0600 file")
            data = stream.read(limit + 1)
    finally:
        os.close(dir_fd)
    if len(data) > limit:
        raise ValueError("private config exceeds size limit")
    return data


def _read_private_json(path: Path) -> dict:
    value = json.loads(_read_private_bytes(path))
    if not isinstance(value, dict):
        raise ValueError("config JSON must be an object")
    return value


def _validate_api_base(api_base: str) -> str:
    if not isinstance(api_base, str) or not api_base.strip():
        raise ValueError("invalid api_base")
    cleaned = api_base.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("api_base must be HTTPS without credentials")
    return cleaned


def load_feishu_config(config_path: Path | str) -> FeishuConfig:
    raw = _read_private_json(Path(config_path))
    if raw.get("type", "feishu_app") != "feishu_app":
        raise ValueError("QR delivery requires feishu_app config")

    source: dict = raw
    if "env_file" in raw:
        env_raw = raw.get("env_file")
        if not isinstance(env_raw, str) or not env_raw.strip():
            raise ValueError("invalid env_file path")
        key_map = {
            f"OPEN_TRADER_FEISHU_{key.upper()}": key for key in FEISHU_REQUIRED_KEYS
        }
        key_map["OPEN_TRADER_FEISHU_API_BASE"] = "api_base"
        parsed_env: dict[str, str] = {}
        for line in _read_private_bytes(Path(env_raw)).decode("utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            key, sep, value = stripped.partition("=")
            if sep != "=":
                continue
            target = key_map.get(key.strip())
            if target is not None:
                val = value.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                    val = val[1:-1]
                parsed_env[target] = val
        source = parsed_env

    for key in FEISHU_REQUIRED_KEYS:
        val = source.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"missing or invalid {key}")

    receive_id_type = source["receive_id_type"].strip()
    if receive_id_type == "chat_id":
        raise ValueError("group chat_id is forbidden for login QR delivery")
    if receive_id_type not in ALLOWED_QR_RECEIVE_TYPES:
        raise ValueError("unsupported receive_id_type for login QR delivery")

    api_base_raw = (
        source.get("api_base") or raw.get("api_base") or DEFAULT_FEISHU_API_BASE
    )
    api_base = _validate_api_base(api_base_raw)

    return FeishuConfig(
        app_id=source["app_id"].strip(),
        app_secret=source["app_secret"].strip(),
        receive_id_type=receive_id_type,
        receive_id=source["receive_id"].strip(),
        api_base=api_base,
    )


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_IHDR_PREFIX = b"\x00\x00\x00\rIHDR"
PNG_IEND_CHUNK = b"\x00\x00\x00\x00IEND\xaeB`\x82"


def _validate_png_bytes(data: bytes) -> None:
    if (
        len(data) < 33
        or data[:8] != PNG_SIGNATURE
        or data[8:16] != PNG_IHDR_PREFIX
    ):
        raise ValueError("qr_path is not a valid PNG image")
    pos = 8
    while pos + 12 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "big")
        chunk_type = data[pos + 4 : pos + 8]
        next_pos = pos + 12 + length
        if next_pos > len(data):
            raise ValueError("qr_path is not a valid PNG image")
        if chunk_type == b"IEND":
            if (
                length != 0
                or data[pos:next_pos] != PNG_IEND_CHUNK
                or next_pos != len(data)
            ):
                raise ValueError("qr_path is not a valid PNG image")
            return
        pos = next_pos
    raise ValueError("qr_path is not a valid PNG image")


def _read_qr_image_bytes(qr_path: Path) -> tuple[bytes, tuple[int, int]]:
    if ".." in qr_path.parts:
        raise ValueError("path traversal '..' is forbidden in qr_path")
    if qr_path.is_symlink() or qr_path.parent.is_symlink():
        raise ValueError("symlink qr_path is forbidden")
    fd = os.open(qr_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > QR_IMAGE_LIMIT:
            raise ValueError("qr_path must be a regular bounded PNG file")
        data = stream.read(QR_IMAGE_LIMIT + 1)
        identity = (info.st_dev, info.st_ino)
    if len(data) > QR_IMAGE_LIMIT or not data:
        raise ValueError("invalid QR image size")
    _validate_png_bytes(data)
    return data, identity


def _encode_multipart_image(png_bytes: bytes) -> tuple[bytes, str]:
    boundary = f"----OpenTraderQR{secrets.token_hex(12)}"
    parts = [
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="image_type"\r\n\r\n'
            "message\r\n"
        ).encode("utf-8"),
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="image"; '
            'filename="wechat-login-qr.png"\r\n'
            "Content-Type: image/png\r\n\r\n"
        ).encode("utf-8"),
        png_bytes,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def _default_http_transport(
    url: str, body: bytes, headers: dict[str, str], timeout: float
) -> bytes:
    request = Request(url, data=body, headers=headers, method="POST")
    https = HTTPSHandler(context=ssl.create_default_context())
    opener = build_opener(_NoRedirect(), https)
    with opener.open(request, timeout=timeout) as response:
        data = response.read(RESPONSE_LIMIT + 1)
    if len(data) > RESPONSE_LIMIT:
        raise OSError("response exceeds supported size")
    return data


def _extract_feishu_error_code(raw: bytes) -> int | None:
    try:
        payload = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        return None
    if isinstance(payload, dict):
        code = payload.get("code")
        if type(code) is int:
            return code
        if isinstance(code, str) and code.isdigit():
            return int(code)
    return None


def _safe_error_reason(error: Exception) -> str:
    if isinstance(error, HTTPError):
        return f"HTTP {error.code}"
    if isinstance(error, URLError):
        if isinstance(error.reason, ssl.SSLError):
            return "TLS error"
        return "network error"
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        return "timed out"
    return "delivery error"


def _restore_claimed_qr(claim_path: Path, path: Path) -> bool:
    """Atomically restore claim_path to path without overwriting an existing path.

    Returns True only when path was restored and claim_path was cleanly unlinked.
    Returns False if restoration could not complete or claim_path remains on disk.
    """
    try:
        if os.link in os.supports_follow_symlinks:
            os.link(claim_path, path, follow_symlinks=False)
        elif not stat.S_ISLNK(os.lstat(claim_path).st_mode):
            os.link(claim_path, path)
        else:
            return False
    except OSError:
        return False
    try:
        claim_path.unlink(missing_ok=True)
    except OSError:
        return False
    return True


def _cleanup_local_qr(
    path: Path,
    *,
    delete_after: bool,
    expected_identity: tuple[int, int] | None = None,
) -> tuple[bool, str | None]:
    if not delete_after:
        return True, None
    if expected_identity is None:
        try:
            if path.is_symlink():
                return False, "local QR cleanup skipped: symlink"
            path.unlink(missing_ok=True)
            return True, None
        except OSError:
            return False, "local QR cleanup failed"

    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True, None
    except OSError:
        return False, "local QR cleanup failed"

    if stat.S_ISLNK(st.st_mode) or (st.st_dev, st.st_ino) != expected_identity:
        return False, "local QR path replaced before cleanup"

    claim_path = path.parent / f".qr-cleanup-{secrets.token_hex(8)}.tmp"
    try:
        os.rename(path, claim_path)
    except FileNotFoundError:
        return True, None
    except OSError:
        return False, "local QR cleanup failed"

    try:
        claimed = os.lstat(claim_path)
    except OSError:
        if _restore_claimed_qr(claim_path, path):
            return False, "local QR cleanup failed"
        return False, f"local QR cleanup failed (preserved at {claim_path})"

    is_sym = stat.S_ISLNK(claimed.st_mode)
    if is_sym or (claimed.st_dev, claimed.st_ino) != expected_identity:
        if _restore_claimed_qr(claim_path, path):
            return False, "local QR path replaced before cleanup"
        return (
            False,
            f"local QR path replaced before cleanup (preserved at {claim_path})",
        )

    try:
        claim_path.unlink(missing_ok=True)
        return True, None
    except OSError:
        if _restore_claimed_qr(claim_path, path):
            return False, "local QR cleanup failed"
        return False, f"local QR cleanup failed (preserved at {claim_path})"


def _send_feishu_message(
    transport: Callable[[str, bytes, dict[str, str], float], bytes],
    cfg: FeishuConfig,
    token: str,
    msg_type: str,
    content_obj: dict,
    timeout: float,
) -> dict:
    msg_url = f"{cfg.api_base}/im/v1/messages?receive_id_type={cfg.receive_id_type}"
    body = json.dumps(
        {
            "receive_id": cfg.receive_id,
            "msg_type": msg_type,
            "content": json.dumps(content_obj, ensure_ascii=False),
            "uuid": str(uuid.uuid4()),
        },
        ensure_ascii=False,
    ).encode("utf-8")
    raw = transport(
        msg_url,
        body,
        {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        timeout,
    )
    reply = json.loads(raw.decode("utf-8"))
    code = reply.get("code") if isinstance(reply, dict) else None
    if not (type(code) is int or isinstance(code, str) and code.isdigit()):
        raise ValueError("message delivery response unconfirmed")
    return reply


def _fetch_feishu_token_response(transport, cfg, timeout):
    raw = transport(
        f"{cfg.api_base}/auth/v3/tenant_access_token/internal",
        json.dumps(
            {"app_id": cfg.app_id, "app_secret": cfg.app_secret},
            ensure_ascii=False,
        ).encode("utf-8"),
        {"Content-Type": "application/json"},
        timeout,
    )
    return json.loads(raw.decode("utf-8"))


def _message_post_status(error):
    if isinstance(error, HTTPError) and 400 <= error.code < 500 and error.code != 408:
        return "failed"
    return "unknown"


def _require_current_notice_slot(state, slot):
    scheduled_slot = _read_private_json(state / "scheduled-slot.json").get("slot")
    current_hour = datetime.now(TAIPEI).replace(minute=0, second=0, microsecond=0)
    if scheduled_slot != slot or current_hour.isoformat(timespec="minutes") != slot:
        raise ValueError("notice slot is not the current Taipei scheduled hour")


def _reserve_no_qr_notice(state, slot):
    dir_fd = _open_canonical_dir(state)
    try:
        directory = os.fstat(dir_fd)
        if directory.st_uid != os.geteuid() or directory.st_mode & 0o077:
            raise ValueError("invalid private daily state directory")
        fd = os.open(
            "wechat-no-qr.lock", os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR | os.O_NONBLOCK,
            0o600, dir_fd=dir_fd,
        )
        with os.fdopen(fd, "r+") as lock:
            info = os.fstat(lock.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or info.st_mode & 0o077
            ):
                raise ValueError("invalid private notice lock")
            fcntl.flock(lock, fcntl.LOCK_EX)
            marker = state / "wechat-no-qr.json"
            try:
                previous = _read_private_json(marker)["slot"]
            except FileNotFoundError:
                previous = None
            if previous is not None:
                if not isinstance(previous, str) or not re.fullmatch(
                    r"\d{4}-\d{2}-\d{2}T\d{2}:00\+08:00", previous,
                ):
                    raise ValueError("invalid notice reservation")
                if previous >= slot:
                    return False
            _require_current_notice_slot(state, slot)
            fd, temp = tempfile.mkstemp(prefix=marker.name + ".", dir=state)
            try:
                with os.fdopen(fd, "w") as stream:
                    json.dump({"slot": slot}, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, marker.name, dst_dir_fd=dir_fd)
                os.fsync(dir_fd)
            finally:
                Path(temp).unlink(missing_ok=True)
    finally:
        os.close(dir_fd)
    return True


def deliver_feishu_notice(slot, config_path=None):
    local = datetime.fromisoformat(slot)
    if (
        local.utcoffset() is None or local.minute
        or local.astimezone(TAIPEI).isoformat(timespec="minutes") != slot
    ):
        raise ValueError("notice requires a Taipei whole-hour slot")
    home = Path.home()
    cfg = load_feishu_config(config_path or home / DEFAULT_ALERT_CONFIG)
    state = home / DAILY_STATE
    if not _reserve_no_qr_notice(state, slot):
        return DeliveryResult("slot_reserved", "feishu")
    _require_current_notice_slot(state, slot)
    try:
        reply = _fetch_feishu_token_response(
            _default_http_transport, cfg, DEFAULT_HTTP_TIMEOUT,
        )
        token = reply.get("tenant_access_token")
        if reply.get("code") not in (0, "0") or not isinstance(token, str) or not token:
            return DeliveryResult("failed", "feishu", reason="token request rejected")
    except Exception as error:
        return DeliveryResult("failed", "feishu", reason=_safe_error_reason(error))
    text = (
        f"趋势动物日报 {local:%m-%d %H:%M}（台北）未取得可用的微信登录码。"
        "请在 Mac 上打开官方微信，完成登录后打开「趋势动物Pro」。"
        "主机会在后续整点核实。"
    )
    _require_current_notice_slot(state, slot)
    try:
        reply = _send_feishu_message(
            _default_http_transport, cfg, token, "text", {"text": text}, DEFAULT_HTTP_TIMEOUT,
        )
    except Exception as error:
        return DeliveryResult(
            _message_post_status(error), "feishu", reason=_safe_error_reason(error),
        )
    if reply["code"] not in (0, "0"):
        return DeliveryResult("failed", "feishu", reason="message send rejected")
    return DeliveryResult("sent", "feishu")


def deliver_feishu(
    qr_path: Path | str,
    *,
    config_path: Path | str | None = None,
    caption: str | None = None,
    timeout: float = DEFAULT_HTTP_TIMEOUT,
    delete_after: bool = True,
    http_transport: Callable[[str, bytes, dict[str, str], float], bytes] | None = None,
) -> DeliveryResult:
    """Upload QR screenshot to Feishu and send it privately to one recipient."""
    path = Path(qr_path)
    png_bytes, qr_identity = _read_qr_image_bytes(path)
    cfg_path = (
        Path(config_path)
        if config_path is not None
        else Path.home() / DEFAULT_ALERT_CONFIG
    )
    transport = http_transport or _default_http_transport
    result: DeliveryResult | None = None
    cleaned = False
    message_attempted = False
    cleanup_ok, cleanup_err = True, None
    try:
        try:
            cfg = load_feishu_config(cfg_path)
            if timeout < 15.0:
                raise ValueError(
                    "timeout must be at least 15.0 seconds for image upload"
                )
        except (ValueError, OSError) as error:
            cleanup_ok, cleanup_err = _cleanup_local_qr(
                path, delete_after=delete_after, expected_identity=qr_identity
            )
            cleaned = True
            if not cleanup_ok:
                raise DeliveryInputError(
                    str(error),
                    local_cleanup_ok=False,
                    cleanup_error=cleanup_err,
                ) from error
            raise

        try:
            token_json = _fetch_feishu_token_response(transport, cfg, timeout)
            if token_json.get("code") not in (0, "0"):
                result = DeliveryResult(
                    status="failed",
                    channel="feishu",
                    reason="token request rejected",
                )
            else:
                token = token_json.get("tenant_access_token")
                if not isinstance(token, str) or not token:
                    result = DeliveryResult(
                        status="failed",
                        channel="feishu",
                        reason="missing tenant token",
                    )
                else:
                    mp_body, mp_content_type = _encode_multipart_image(png_bytes)
                    upload_raw = transport(
                        f"{cfg.api_base}/im/v1/images",
                        mp_body,
                        {
                            "Authorization": f"Bearer {token}",
                            "Content-Type": mp_content_type,
                        },
                        timeout,
                    )
                    upload_json = json.loads(upload_raw.decode("utf-8"))
                    if upload_json.get("code") == FEISHU_MISSING_UPLOAD_SCOPE_CODE:
                        result = DeliveryResult(
                            status="missing_upload_scope",
                            channel="feishu",
                            reason="missing im:resource:upload scope",
                        )
                    elif upload_json.get("code") not in (0, "0"):
                        result = DeliveryResult(
                            status="failed",
                            channel="feishu",
                            reason="image upload rejected",
                        )
                    else:
                        image_key = (upload_json.get("data") or {}).get("image_key")
                        if not isinstance(image_key, str) or not image_key:
                            result = DeliveryResult(
                                status="failed",
                                channel="feishu",
                                reason="missing image_key",
                            )
                        else:
                            if caption and caption.strip():
                                message_attempted = True
                                cap_json = _send_feishu_message(
                                    transport,
                                    cfg,
                                    token,
                                    "text",
                                    {"text": caption.strip()},
                                    timeout,
                                )
                                if cap_json.get("code") not in (0, "0"):
                                    result = DeliveryResult(
                                        status="failed",
                                        channel="feishu",
                                        image_key=image_key,
                                        reason="caption send rejected",
                                    )
                            if result is None:
                                message_attempted = True
                                msg_json = _send_feishu_message(
                                    transport,
                                    cfg,
                                    token,
                                    "image",
                                    {"image_key": image_key},
                                    timeout,
                                )
                                if msg_json.get("code") not in (0, "0"):
                                    result = DeliveryResult(
                                        status="failed",
                                        channel="feishu",
                                        image_key=image_key,
                                        reason="message send rejected",
                                    )
                                else:
                                    message_id = (msg_json.get("data") or {}).get(
                                        "message_id"
                                    )
                                    result = DeliveryResult(
                                        status="sent",
                                        channel="feishu",
                                        image_key=image_key,
                                        message_id=message_id,
                                    )
        except HTTPError as error:
            err_bytes = b"" if message_attempted else error.read(RESPONSE_LIMIT)
            if _extract_feishu_error_code(err_bytes) == FEISHU_MISSING_UPLOAD_SCOPE_CODE:
                result = DeliveryResult(
                    status="missing_upload_scope",
                    channel="feishu",
                    reason="missing im:resource:upload scope",
                )
            else:
                result = DeliveryResult(
                    status=_message_post_status(error) if message_attempted else "failed",
                    channel="feishu",
                    reason=f"HTTP {error.code}",
                )
        except Exception as error:
            result = DeliveryResult(
                status=_message_post_status(error) if message_attempted else "failed",
                channel="feishu",
                reason=_safe_error_reason(error),
            )
    finally:
        if not cleaned:
            cleanup_ok, cleanup_err = _cleanup_local_qr(
                path, delete_after=delete_after, expected_identity=qr_identity
            )
            cleaned = True
    assert result is not None
    if not cleanup_ok:
        return replace(
            result, local_cleanup_ok=False, cleanup_error=cleanup_err
        )
    return result


def load_recovery_config(config_path: Path | str) -> RecoveryConfig:
    raw = _read_private_json(Path(config_path))
    icloud_raw = raw.get("icloud_dir")
    icloud_dir: Path | None = None
    if icloud_raw is not None:
        if not isinstance(icloud_raw, str) or not icloud_raw.strip():
            raise ValueError("invalid icloud_dir in recovery config")
        icloud_dir = Path(icloud_raw.strip())
        if not icloud_dir.is_absolute() or ".." in icloud_dir.parts:
            raise ValueError("icloud_dir must be an absolute canonical path")

    owner_raw = raw.get("expected_owner")
    expected_owner: str | None = None
    if owner_raw is not None:
        if not isinstance(owner_raw, str) or not owner_raw.strip():
            raise ValueError("invalid expected_owner in recovery config")
        expected_owner = owner_raw.strip()

    meta_raw = raw.get("cloud_metadata_bin")
    cloud_metadata_bin: Path | None = None
    if meta_raw is not None:
        if not isinstance(meta_raw, str) or not meta_raw.strip():
            raise ValueError("invalid cloud_metadata_bin in recovery config")
        cloud_metadata_bin = Path(meta_raw.strip())
        if not cloud_metadata_bin.is_absolute() or ".." in cloud_metadata_bin.parts:
            raise ValueError("cloud_metadata_bin must be an absolute canonical path")

    return RecoveryConfig(
        icloud_dir=icloud_dir,
        expected_owner=expected_owner,
        cloud_metadata_bin=cloud_metadata_bin,
    )


def _resolve_icloud_settings(
    *,
    icloud_dir: Path | str | None,
    recovery_config_path: Path | str | None,
    expected_owner: str | None,
    cloud_metadata_bin: Path | str | None,
) -> tuple[Path, str | None, Path]:
    cfg = RecoveryConfig()
    if recovery_config_path is not None or icloud_dir is None:
        cfg_path = (
            Path(recovery_config_path)
            if recovery_config_path is not None
            else Path.home() / DEFAULT_RECOVERY_CONFIG
        )
        cfg = load_recovery_config(cfg_path)

    resolved_dir = Path(icloud_dir) if icloud_dir is not None else cfg.icloud_dir
    if resolved_dir is None:
        raise ValueError("icloud_dir is required")
    if not resolved_dir.is_absolute() or ".." in resolved_dir.parts:
        raise ValueError("icloud_dir must be an absolute canonical path")

    resolved_owner = (
        expected_owner if expected_owner is not None else cfg.expected_owner
    )
    resolved_meta = (
        Path(cloud_metadata_bin)
        if cloud_metadata_bin is not None
        else (cfg.cloud_metadata_bin or Path.home() / DEFAULT_CLOUD_METADATA_BIN)
    )
    return resolved_dir, resolved_owner, resolved_meta


def _open_icloud_dir(target_dir: Path) -> int:
    try:
        return _open_canonical_dir(target_dir)
    except (FileNotFoundError, NotADirectoryError, ValueError) as error:
        raise ValueError("icloud directory is missing or invalid") from error


def _cleanup_icloud_fd(dir_fd: int) -> list[str]:
    removed: list[str] = []
    for entry in sorted(os.scandir(dir_fd), key=lambda item: item.name):
        if not QR_ICLOUD_NAME_RE.fullmatch(entry.name):
            continue
        info = os.stat(entry.name, dir_fd=dir_fd, follow_symlinks=False)
        if stat.S_ISREG(info.st_mode) and not stat.S_ISLNK(info.st_mode):
            os.unlink(entry.name, dir_fd=dir_fd)
            removed.append(entry.name)
    return removed


def cleanup_icloud(
    *,
    icloud_dir: Path | str | None = None,
    recovery_config_path: Path | str | None = None,
) -> dict:
    """Remove only wechat-login-qr-*.png files in icloud_dir; never touch .html."""
    target_dir, _, _ = _resolve_icloud_settings(
        icloud_dir=icloud_dir,
        recovery_config_path=recovery_config_path,
        expected_owner=None,
        cloud_metadata_bin=None,
    )
    dir_fd = _open_icloud_dir(target_dir)
    try:
        removed = _cleanup_icloud_fd(dir_fd)
    finally:
        os.close(dir_fd)
    return {"status": "cleaned", "removed": removed, "count": len(removed)}


def _default_cloud_metadata(bridge_bin: Path, target: Path) -> dict:
    try:
        proc = subprocess.run(
            [str(bridge_bin), str(target)],
            capture_output=True,
            timeout=10.0,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise TimeoutError("cloud-metadata timed out") from error
    if proc.returncode:
        raise ConnectionError("cloud-metadata unavailable")
    value = json.loads(proc.stdout.decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("cloud-metadata output must be JSON object")
    return value


def _verify_dir_identity(target_dir: Path, dir_fd: int) -> None:
    fd_stat = os.fstat(dir_fd)
    try:
        path_stat = os.stat(target_dir, follow_symlinks=False)
    except OSError as error:
        raise ValueError("icloud directory identity unavailable") from error
    if (
        not stat.S_ISDIR(path_stat.st_mode)
        or (path_stat.st_dev, path_stat.st_ino) != (fd_stat.st_dev, fd_stat.st_ino)
    ):
        raise ValueError("icloud directory identity changed")


def _write_atomic_png_fd(
    target_dir: Path, dir_fd: int, filename: str, png_bytes: bytes
) -> tuple[Path, tuple[int, int]]:
    tmp_name = f".wechat-qr-{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(tmp_name, flags, 0o600, dir_fd=dir_fd)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(png_bytes)
            stream.flush()
            os.fsync(stream.fileno())
            file_stat = os.fstat(stream.fileno())
            file_identity = (file_stat.st_dev, file_stat.st_ino)
        _verify_dir_identity(target_dir, dir_fd)
        os.replace(tmp_name, filename, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        replaced = True
    finally:
        if not replaced:
            try:
                os.unlink(tmp_name, dir_fd=dir_fd)
            except OSError:
                pass
    return target_dir / filename, file_identity


def deliver_icloud(
    qr_path: Path | str,
    *,
    icloud_dir: Path | str | None = None,
    recovery_config_path: Path | str | None = None,
    expected_owner: str | None = None,
    cloud_metadata_bin: Path | str | None = None,
    metadata_runner: Callable[[Path], dict] | None = None,
    upload_timeout: float = 60.0,
    poll_interval: float = 1.0,
    delete_after: bool = True,
    now_fn: Callable[[], datetime] | None = None,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> DeliveryResult:
    """Write timestamped login QR to verified shared iCloud dir and await upload."""
    path = Path(qr_path)
    png_bytes, qr_identity = _read_qr_image_bytes(path)
    clock = monotonic or time.monotonic
    sleeper = sleep or time.sleep
    now_provider = now_fn or (lambda: datetime.now().astimezone())

    result: DeliveryResult | None = None
    dir_fd: int | None = None
    cleaned = False
    cleanup_ok, cleanup_err = True, None
    try:
        try:
            target_dir, resolved_owner, resolved_meta_bin = _resolve_icloud_settings(
                icloud_dir=icloud_dir,
                recovery_config_path=recovery_config_path,
                expected_owner=expected_owner,
                cloud_metadata_bin=cloud_metadata_bin,
            )
            if not isinstance(resolved_owner, str) or not resolved_owner.strip():
                raise ValueError("expected_owner is required for iCloud delivery")
            dir_fd = _open_icloud_dir(target_dir)
            _verify_dir_identity(target_dir, dir_fd)

            get_meta = metadata_runner or (
                lambda target: _default_cloud_metadata(resolved_meta_bin, target)
            )
            folder_meta = get_meta(target_dir)
            _verify_dir_identity(target_dir, dir_fd)
            if folder_meta.get("shared") is not True:
                raise ValueError("icloud folder is not shared")
            if "icloud" in folder_meta and folder_meta["icloud"] is not True:
                raise ValueError("icloud folder check failed")
            if "safe" in folder_meta and folder_meta["safe"] is not True:
                raise ValueError("icloud folder failed safety check")
            if folder_meta.get("owner") != resolved_owner:
                raise ValueError("icloud expected_owner mismatch")

            _cleanup_icloud_fd(dir_fd)
            stamp = now_provider().strftime("%Y%m%d-%H%M%S")
            dest_name = f"wechat-login-qr-{stamp}.png"
            dest_path, dest_identity = _write_atomic_png_fd(
                target_dir, dir_fd, dest_name, png_bytes
            )

            deadline = clock() + max(0.0, upload_timeout)
            while True:
                _verify_dir_identity(target_dir, dir_fd)
                file_meta = get_meta(dest_path)
                if (
                    file_meta.get("uploaded") is True
                    and file_meta.get("upload_error") is not True
                ):
                    _verify_dir_identity(target_dir, dir_fd)
                    try:
                        dest_stat = os.stat(
                            dest_name, dir_fd=dir_fd, follow_symlinks=False
                        )
                    except OSError as error:
                        raise ValueError("icloud file identity unavailable") from error
                    if (
                        not stat.S_ISREG(dest_stat.st_mode)
                        or (dest_stat.st_dev, dest_stat.st_ino) != dest_identity
                    ):
                        raise ValueError("icloud file identity changed")
                    result = DeliveryResult(
                        status="sent",
                        channel="icloud",
                        remote_path=str(dest_path),
                    )
                    break
                now = clock()
                if now >= deadline:
                    result = DeliveryResult(
                        status="upload_timeout",
                        channel="icloud",
                        remote_path=str(dest_path),
                        reason="icloud upload timed out",
                    )
                    break
                step = min(max(0.05, poll_interval), deadline - now)
                sleeper(step)
        except Exception as error:
            cleanup_ok, cleanup_err = _cleanup_local_qr(
                path, delete_after=delete_after, expected_identity=qr_identity
            )
            cleaned = True
            if not cleanup_ok:
                raise DeliveryInputError(
                    str(error),
                    local_cleanup_ok=False,
                    cleanup_error=cleanup_err,
                ) from error
            raise
    finally:
        if dir_fd is not None:
            os.close(dir_fd)
        if not cleaned:
            cleanup_ok, cleanup_err = _cleanup_local_qr(
                path, delete_after=delete_after, expected_identity=qr_identity
            )
            cleaned = True

    assert result is not None
    if not cleanup_ok:
        return replace(
            result, local_cleanup_ok=False, cleanup_error=cleanup_err
        )
    return result


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    feishu = subparsers.add_parser("feishu", help="Deliver QR via private Feishu DM.")
    feishu.add_argument("--qr", type=Path, required=True)
    feishu.add_argument("--config", type=Path, default=None)
    feishu.add_argument("--caption", type=str, default=None)
    feishu.add_argument("--timeout", type=float, default=DEFAULT_HTTP_TIMEOUT)
    feishu.add_argument(
        "--delete-after",
        action=argparse.BooleanOptionalAction,
        default=True,
    )

    notice = subparsers.add_parser("feishu-notice", help="Send a private no-QR notice.")
    notice.add_argument("--slot", required=True)
    notice.add_argument("--config", type=Path)

    icloud = subparsers.add_parser(
        "icloud", help="Deliver QR via shared iCloud Drive fallback."
    )
    icloud.add_argument("--qr", type=Path, required=True)
    icloud.add_argument("--recovery-config", type=Path, default=None)
    icloud.add_argument("--icloud-dir", type=Path, default=None)
    icloud.add_argument("--expected-owner", type=str, default=None)
    icloud.add_argument("--cloud-metadata", type=Path, default=None)
    icloud.add_argument("--upload-timeout", type=float, default=60.0)
    icloud.add_argument("--poll-interval", type=float, default=1.0)
    icloud.add_argument(
        "--delete-after",
        action=argparse.BooleanOptionalAction,
        default=True,
    )

    clean = subparsers.add_parser(
        "cleanup", help="Remove stale wechat-login-qr-*.png files in iCloud dir."
    )
    clean.add_argument("--recovery-config", type=Path, default=None)
    clean.add_argument("--icloud-dir", type=Path, default=None)
    return parser


def _format_input_error(error: Exception) -> str:
    payload: dict[str, object] = {"status": "invalid_input", "reason": str(error)}
    if isinstance(error, DeliveryInputError):
        payload["local_cleanup_ok"] = error.local_cleanup_ok
        payload["cleanup_error"] = error.cleanup_error
    return json.dumps(payload, ensure_ascii=False)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "feishu-notice":
        try:
            result = deliver_feishu_notice(args.slot, config_path=args.config)
        except (OSError, ValueError, KeyError, RecursionError):
            print(json.dumps({
                "status": "invalid_input", "reason": "invalid notice input or state",
            }))
            return 1
        print(json.dumps(asdict(result), ensure_ascii=False))
        return 0 if result.status == "sent" else 1
    if args.command == "feishu":
        try:
            result = deliver_feishu(
                args.qr,
                config_path=args.config,
                caption=args.caption,
                timeout=args.timeout,
                delete_after=args.delete_after,
            )
        except (ValueError, OSError) as error:
            print(_format_input_error(error))
            return 1
        print(json.dumps(asdict(result), ensure_ascii=False))
        return 0 if result.status == "sent" else 1
    if args.command == "icloud":
        try:
            result = deliver_icloud(
                args.qr,
                icloud_dir=args.icloud_dir,
                recovery_config_path=args.recovery_config,
                expected_owner=args.expected_owner,
                cloud_metadata_bin=args.cloud_metadata,
                upload_timeout=args.upload_timeout,
                poll_interval=args.poll_interval,
                delete_after=args.delete_after,
            )
        except (ValueError, OSError, TimeoutError, ConnectionError) as error:
            print(_format_input_error(error))
            return 1
        print(json.dumps(asdict(result), ensure_ascii=False))
        return 0 if result.status == "sent" else 1
    if args.command == "cleanup":
        try:
            summary = cleanup_icloud(
                icloud_dir=args.icloud_dir,
                recovery_config_path=args.recovery_config,
            )
        except (ValueError, OSError) as error:
            print(_format_input_error(error))
            return 1
        print(json.dumps(summary, ensure_ascii=False))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
