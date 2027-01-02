"""Read the original scheduled launch and the latest verified daily artifacts."""

import json
import os
import re
import stat
import subprocess
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path

from .paper_evidence import (
    BRIDGE_REPORT_SCHEMA,
    REPORT_SCHEMA,
    bridge_observations,
    day,
    instant,
    is_integer_step,
    quantity_decimal,
    quantity_value,
)
from .paper_public import pending_exit_reason, reason_label

HEX_SHA = re.compile(r"[0-9a-f]{40}")
HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
SESSION_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
REVISION = re.compile(r"v[0-9]{2,}")
PLAN_HEADER = re.compile(
    r"^[ \t]*(?:模拟开仓计划|模拟盘操作计划) "
    r"([0-9a-f]{64}) · 日报 (v[0-9]{2,})\r?$",
    re.M,
)
NUMBERED_APPROVAL = re.compile(r"只?确认第([1-9][0-9]{0,2}(?:、[1-9][0-9]{0,2})*)项")
CODE_FENCE = re.compile(r"( {0,3})(`{3,}|~{3,})(.*)")

SESSION_TRANSCRIPT_MAX_BYTES = 1_000_000_000
SESSION_TRANSCRIPT_MAX_LINE_BYTES = 32_000_000
PAPER_INPUT_SIZE_ERROR = "paper input exceeds the supported size"
TRANSCRIPT_SIZE_ERROR = "native session transcript exceeds the supported size"
TRANSCRIPT_LINE_SIZE_ERROR = "native session transcript line exceeds the supported size"


def strict_json(value, *, parse_float=None):
    def object_pairs(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError("duplicate key in paper input")
            result[key] = item
        return result

    def invalid_number(_):
        raise ValueError("nonfinite number in paper input")

    return json.loads(
        value, object_pairs_hook=object_pairs, parse_constant=invalid_number,
        parse_float=parse_float,
    )


def private_bytes(path, *, limit=16_000_000, reopen_unlinked=False):
    return _owned_bytes(path, limit=limit, reopen_unlinked=reopen_unlinked)


def _owned_bytes(path, *, limit, transcript_root=None, reopen_unlinked=False):
    with _open_owned(
        path, limit=limit, transcript_root=transcript_root,
        reopen_unlinked=reopen_unlinked, size_error=PAPER_INPUT_SIZE_ERROR,
    ) as stream:
        raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ValueError(PAPER_INPUT_SIZE_ERROR)
        return raw


@contextmanager
def _open_owned(
    path, *, limit=None, transcript_root=None, reopen_unlinked=False,
    size_error=PAPER_INPUT_SIZE_ERROR,
):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("paper input path is not canonical")
    if transcript_root is not None and not path.is_relative_to(
        transcript_root / "sessions"
    ):
        raise ValueError("native transcript is outside the Codex session directory")
    flags = os.O_RDONLY | os.O_NOFOLLOW
    parent_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    stream = None
    try:
        try:
            for depth, part in enumerate(path.parts[1:-1], start=1):
                new_fd = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent_fd)
                os.close(parent_fd)
                parent_fd = new_fd
                if (
                    transcript_root is not None
                    and depth >= len(transcript_root.parts) - 1
                ):
                    directory = os.fstat(parent_fd)
                    if directory.st_uid != os.geteuid() or directory.st_mode & 0o022:
                        raise PermissionError(
                            "native transcript directory is not owner-controlled"
                        )
            for can_reopen in (reopen_unlinked, False):
                fd = os.open(path.name, flags | os.O_NONBLOCK, dir_fd=parent_fd)
                try:
                    stream = os.fdopen(fd, "rb")
                except BaseException:
                    os.close(fd)
                    raise
                info = os.fstat(stream.fileno())
                # An atomic display refresh can unlink the open inode. Discard
                # it and apply every check to a fresh descriptor for the name.
                if can_reopen and info.st_nlink == 0:
                    stream.close()
                    stream = None
                    continue
                forbidden_mode = 0o077 if transcript_root is None else 0o022
                if (
                    not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.geteuid()
                    or info.st_nlink != 1
                    or info.st_mode & forbidden_mode
                ):
                    raise PermissionError(
                        "paper input ownership, type or permissions do not match"
                    )
                if limit is not None and info.st_size > limit:
                    raise ValueError(size_error)
                break
        finally:
            os.close(parent_fd)
        yield stream
    finally:
        if stream is not None:
            stream.close()


def read_json(path):
    value = strict_json(private_bytes(path))
    if not isinstance(value, dict):
        raise ValueError("paper input must be an object")
    return value


def require_private_dir(path):
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
    ):
        raise PermissionError("paper state directory must be private to its owner")


def native_terminal(home, terminal):
    result = subprocess.run(
        [str(home / ".local/bin/hc"), "get", terminal, "--json"],
        capture_output=True,
        check=True,
        timeout=5,
    )
    return strict_json(result.stdout)


def is_ancestor(pid):
    if pid == os.getpid():
        return True
    # The kernel proves our immediate parent without a process-listing command.
    current = os.getppid()
    for _ in range(32):
        if current == pid:
            return True
        if current <= 1:
            break
        try:
            result = subprocess.run(
                ["/bin/ps", "-o", "ppid=", "-p", str(current)],
                capture_output=True,
                check=True,
                timeout=2,
            )
            current = int(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            # Missing ancestry proof must reject with the original-origin error.
            return False
    return False


def _transcript_records(stream):
    total_bytes = 0
    while raw_line := stream.readline(SESSION_TRANSCRIPT_MAX_LINE_BYTES + 1):
        if len(raw_line) > SESSION_TRANSCRIPT_MAX_LINE_BYTES:
            raise ValueError(TRANSCRIPT_LINE_SIZE_ERROR)
        total_bytes += len(raw_line)
        if total_bytes > SESSION_TRANSCRIPT_MAX_BYTES:
            raise ValueError(TRANSCRIPT_SIZE_ERROR)
        if line := raw_line.rstrip(b"\r\n"):
            yield strict_json(line)


def session_records(home, session, root):
    codex_dir = home / ".codex"
    session_dir = codex_dir / "sessions"
    paths = list(session_dir.glob(f"**/*{session}.jsonl"))
    if len(paths) != 1:
        raise ValueError("native scheduled tab or original launch prompt is unverified")
    yield from _session_records_at(paths[0], codex_dir, session, root)


def _session_records_at(path, codex_dir, session, root):
    with _open_owned(
        path, limit=SESSION_TRANSCRIPT_MAX_BYTES, transcript_root=codex_dir,
        size_error=TRANSCRIPT_SIZE_ERROR,
    ) as stream:
        records = _transcript_records(stream)
        first = next(records, None)
        if not (
            isinstance(first, dict)
            and first.get("type") == "session_meta"
            and isinstance(first.get("payload"), dict)
            and (first["payload"].get("id"), first["payload"].get("cwd"))
            == (session, str(root))
        ):
            raise ValueError(
                "native scheduled tab or original launch prompt is unverified"
            )
        yield from records


def original_prompt(home, session, root, launch, report_day):
    with closing(session_records(home, session, root)) as records:
        return _matches_original_prompt(records, launch, report_day)


def _matches_original_prompt(records, launch, report_day):
    marker = f"Original immutable host launch ID: {launch}."
    expected = f"Initialize the scheduled daily session for {report_day} (Asia/Taipei)."
    for record in records:
        item = record.get("payload", {})
        if record.get("type") != "response_item" or item.get("role") != "user":
            continue
        content = " ".join(part.get("text", "") for part in item.get("content", []))
        if content.startswith(("# AGENTS.md instructions", "<environment_context>")):
            continue
        return marker in content and expected in content
    return False


def find_original_session(home, root, launch, report_day):
    """Find a unique scheduled prompt without rewalking the session archive."""
    codex_dir = home / ".codex"
    paths = {}
    for path in (codex_dir / "sessions").glob("**/*.jsonl"):
        session = path.stem[-36:]
        if SESSION_ID.fullmatch(session):
            paths[session] = None if session in paths else path
    found = None
    for session, path in paths.items():
        if path is None:
            continue
        try:
            records = _session_records_at(path, codex_dir, session, root)
            with closing(records):
                if not _matches_original_prompt(records, launch, report_day):
                    continue
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if found is not None:
            return None
        found = session
    return found


def observation_reason(plan, row):
    reason = row["reason"]
    # Previously displayed cards must reproduce the text bound to their replies.
    if plan.get("display_reason_version") != 1:
        return reason
    if row.get("state") == "manual":
        return "、".join(
            reason_label(code) or "手工条件待核" for code in reason.split("、")
        )
    return reason_label(reason) or "开仓条件待核或不符"


def delivery_card(plan, *, historical=False, include_observations=False):
    from .paper_exit import EXIT_ACTIONS, TRIM_BELOW_MINIMUM

    has_exits = any(line.get("action") in EXIT_ACTIONS for line in plan["lines"])
    has_equity_exits = any(
        line.get("action") == "exit-long" and line.get("contract_type") != "PERPETUAL"
        for line in plan["lines"]
    )
    title = "模拟盘操作计划" if has_exits or plan.get("held_exits") else "模拟开仓计划"
    rows = [f"{title} {plan['id']} · 日报 {plan['report_version']}"]
    context = plan.get("report_context") if include_observations else None
    if context:
        rows.append(
            f"trend_v3 / trend507-{plan['date']} | "
            f"来源 {context['release']} | 截至 {context['cutoff']}"
        )
    approvals = {}
    for number, line in enumerate(plan["lines"], 1):
        if (
            line.get("contract_type") == "PERPETUAL"
            and line.get("action") in EXIT_ACTIONS
        ):
            side = "平多" if line["action"] == "exit-long" else "平空"
            operation = (
                f"止盈1/3（{side}）"
                if line["exit_kind"] == "trim-third"
                else f"{side}（全平）"
            )
            approvals[line["item"]] = (
                f"第{number}项 | {line['item']} | {line['code']} | U本位1x永续合约 | "
                f"{line['signal']} {operation} | 数量 {line['quantity']} | "
                f"在仓 {line['position_quantity']} | 市价 reduceOnly 7×24 窗口 "
                f"{line['opens_at']} 至 {line['closes_at']} {line['timezone']}"
            )
            continue
        if line.get("action") == "exit-long":
            sellable = "待核" if line["sellable"] is None else f'{line["sellable"]} 股'
            operation = (
                f'1/3 止盈（平多） | 数量 {line["quantity"]} 股 | '
                f'在仓 {line["position_quantity"]} 股'
                if line.get("exit_kind") == "trim-third"
                else f'平多 | 全量 {line["quantity"]} 股'
            )
            approvals[line["item"]] = (
                f"第{number}项 | {line['item']} | {line['code']} | "
                f"{line['signal']} {operation} | "
                f"可卖 {sellable} | 市价卖出 "
                f"{line['opens_at']} {line['timezone']}"
            )
            continue
        direction = "做多" if line["direction"] == "long" else "开空"
        if fraction := line.get("approved_fraction"):
            manual_close = ""
            if line.get("inverse_factor") is None and (
                line["direction"] == "short" or line["product"] == "etf"
            ):
                manual_close = " | 程序暂不提醒平仓"
            approvals[line["item"]] = (
                f"第{number}项 | {line['item']} | {line['code']} | "
                f"{line['signal']} {direction} | 账户净资产的 "
                f"{'1' if fraction == '0.01' else '2'}% | "
                f"市价 {line['opens_at']} {line['timezone']}{manual_close}"
            )
            continue
        if line.get("contract_type") == "PERPETUAL":
            approvals[line["item"]] = (
                f"第{number}项 | {line['item']} | {line['code']} | U本位1x永续合约 | "
                f"{line['signal']} {direction} | "
                f"数量 {line['quantity']} | 参考价 {line['reference_price']} | "
                f"估算 {line['notional']} {line['currency']} | "
                f"市价 7×24 窗口 {line['opens_at']} 至 {line['closes_at']} "
                f"{line['timezone']}"
            )
            continue
        approvals[line["item"]] = (
            f"第{number}项 | {line['item']} | {line['code']} | "
            f"{line['signal']} {direction} | "
            f"数量 {line['quantity']} | 参考价 {line['reference_price']} | "
            f"估算 {line['notional']} {line['currency']} | "
            f"市价 {line['opens_at']} {line['timezone']}"
        )
    if include_observations:
        for row in plan.get("observations", ()):
            if row.get("item") in approvals:
                rows.append(approvals.pop(row["item"]))
            elif row["state"] != "awaiting_approval":
                subject = " ".join(row.get("code", "日报证据").split())
                state = "加密手工" if row["state"] == "manual" else "暂不可确认"
                detail = f"{subject} | {state} | {observation_reason(plan, row)}"
                if missing := row.get("missing_fields"):
                    if plan.get("display_reason_version") == 1:
                        labels = (
                            reason_label(field) or "其他证据" for field in missing
                        )
                    else:
                        labels = (" ".join(field.split()) for field in missing)
                    detail += " | 缺项 " + "、".join(labels)
                rows.append(detail)
    rows.extend(approvals.values())
    if include_observations:
        for row in plan.get("held_exits", ()):
            if row["state"] == "pending":
                code = " ".join(row["code"].split())
                labels = "、".join(row["labels"])
                if reason := pending_exit_reason(row.get("reason")):
                    labels = "、".join(filter(None, (labels, reason)))
                rows.append(f"{code} | 退出待核" + (f" | {labels}" if labels else ""))
            elif row["state"] == "skipped" and row.get("reason") == TRIM_BELOW_MINIMUM:
                code = " ".join(row["code"].split())
                labels = "、".join(row["labels"])
                rows.append(
                    f"{code} | 已跳过（碎单保护）" + (f" | {labels}" if labels else "")
                )
    if not historical and plan["lines"]:
        proportional = any("approved_fraction" in line for line in plan["lines"])
        if proportional:
            rows.append("按比例的证券开仓请在飞书卡片上点同意。")
        if context and any("approved_fraction" not in line for line in plan["lines"]):
            if proportional:
                rows.append("「确认全部」只确认可用文字批准的项目，也可按项目编号确认。")
            else:
                rows.append("回复「确认全部」「只确认第1项」或「确认第1、3项」。")
            if len(plan["lines"]) == 1:
                rows.append("若紧接此卡且期间没有其他对话，也可回复「同意」。")
        if any(
            line.get("action") != "exit-long"
            and line.get("contract_type") != "PERPETUAL"
            and "approved_fraction" not in line
            for line in plan["lines"]
        ):
            opening_terms = (
                "开盘前确认，等开盘提交。开盘后在同一市场交易日内确认，通过即时复核后提交。"
                "收盘后提交可能挂单或被拒。"
            )
            rows.append("开仓：" + opening_terms if has_exits else opening_terms)
        if any(line.get("contract_type") == "PERPETUAL" for line in plan["lines"]):
            rows.append(
                "加密永续：7×24 计划窗口内确认后即时复核并提交 U 本位 1x 模拟市价单；"
                "窗口截止后原确认失效。"
            )
    if has_equity_exits and not historical:
        rows.append(
            "平多仅在已核实的正常交易时段提交。盘前确认等开盘，盘中确认即时复核。"
            "错过或条件不符时需要重新确认。"
        )
    return "\n".join(rows)


def plan_display(plan):
    if plan["lines"] or "observations" in plan or plan.get("held_exits"):
        return delivery_card(plan, include_observations=True)
    header = f"模拟开仓状态 {plan['id']} · 日报 {plan['report_version']}"
    reasons = [observation_reason(plan, row) for row in plan["skipped"]]
    return "\n".join([header, *reasons])


def handoff_identity(report_day, launch, verification):
    binding = {
        "day": report_day, "launch": launch, "revision": verification["revision"],
        "release": verification["source"]["commit"],
        "source_sha256": verification["report_sha256"],
        "projection_sha256": verification["projection_sha256"],
        "selection_sha256": verification["selection_sha256"],
    }
    return binding | {
        "token": sha256(json.dumps(binding, sort_keys=True).encode()).hexdigest(),
    }


def visible_message(item, role):
    return (
        item.get("type") == "message"
        and item.get("role") == role
        and item.get("recipient") in (None, "all")
    )


def message_text(item, role):
    if not visible_message(item, role):
        return None
    parts = item.get("content")
    if not isinstance(parts, list) or len(parts) != 1:
        return None
    (part,) = parts
    expected = "input_text" if role == "user" else "output_text"
    if not isinstance(part, dict) or part.get("type") != expected:
        return None
    content = part.get("text")
    return content if isinstance(content, str) else None


def operator_message_text(item):
    if not visible_message(item, "user"):
        return None
    parts = item.get("content")
    kinds_by_type = {"input_text": "user.text", "input_image": "user.image"}
    if not isinstance(parts, list) or any(
        not isinstance(part, dict)
        or part.get("type") not in ("input_text", "input_image")
        for part in parts
    ):
        return None
    kinds = [kinds_by_type[part["type"]] for part in parts]
    if kinds.count("user.text") != 1:
        return None
    if "user.image" in kinds or "internal_chat_message_metadata_passthrough" in item:
        meta = item.get("internal_chat_message_metadata_passthrough")
        if (
            not isinstance(meta, dict)
            or meta.get("content_item_kinds") != kinds
            or meta.get("content_item_metadata")
            != [{"provenance": {"type": "user"}}] * len(kinds)
        ):
            return None
    content = parts[kinds.index("user.text")].get("text")
    return content if isinstance(content, str) else None


def remove_code_indent(line, columns):
    """Remove up to the structural indent, retaining unconsumed tab columns."""
    width = offset = 0
    while width < columns and offset < len(line):
        char = line[offset]
        if char == " ":
            width += 1
        elif char == "\t":
            width += 4 - width % 4
        else:
            break
        offset += 1
    return width >= columns, " " * max(0, width - columns) + line[offset:]


def standalone_delivery_body(assistant):
    """Read either an unwrapped message or one literal Markdown code block."""
    lines = assistant.removesuffix("\n").split("\n")
    start, end = 0, len(lines)
    while start < end and not lines[start].strip(" \t"):
        start += 1
    while start < end and not lines[end - 1].strip(" \t"):
        end -= 1
    if start == end:
        return None
    opening = CODE_FENCE.fullmatch(lines[start])
    if opening is not None:
        indent, fence, raw_info = opening.groups()
        # Backtick fences forbid backticks in their info string. The info
        # otherwise has no role in matching the literal card.
        if fence[0] == "`" and "`" in raw_info:
            return None
        # A fenced block ends at its first valid close or the end of the
        # message. With no close, even trailing blank content is literal.
        body_end = len(lines)
        for index in range(start + 1, end):
            closing = CODE_FENCE.fullmatch(lines[index])
            if closing and closing[2].startswith(fence) and not closing[3].strip(" \t"):
                if index != end - 1:
                    return None
                body_end = index
                break
        return "\n".join(
            remove_code_indent(line, len(indent))[1]
            for line in lines[start + 1 : body_end]
        )

    lines = lines[start:end]
    if remove_code_indent(lines[0], 4)[0]:
        body = []
        for line in lines:
            indented, content = remove_code_indent(line, 4)
            if not indented and line.strip(" \t"):
                return None
            body.append(content)
        return "\n".join(body)
    return "\n".join(lines)


def visible_delivery(item, card, historical_card, display):
    if item.get("phase") != "final_answer":
        return None, None, False
    assistant = message_text(item, "assistant")
    if assistant:
        assistant = assistant.replace("\r\n", "\n").replace("\r", "\n")
        literal = standalone_delivery_body(assistant)
        if literal in (card, display, historical_card):
            return assistant, literal in (card, display), True
        # Preserve an exact line-delimited delivery with surrounding context
        # for named replies. Bare agreement requires the standalone body.
        message = f"\n{assistant}\n"
        if f"\n{card}\n" in message or f"\n{display}\n" in message:
            return assistant, True, False
        if f"\n{historical_card}\n" in message:
            return assistant, False, False
    return assistant, None, False


def plan_was_delivered(home, root, scope, plan, created, now):
    card = delivery_card(plan)
    historical_card = delivery_card(plan, historical=True)
    display = plan_display(plan)
    for record in session_records(home, scope["id"], root):
        at = instant(record.get("timestamp"))
        if record.get("type") == "response_item" and at and created <= at <= now:
            _, timing, _ = visible_delivery(
                record.get("payload", {}), card, historical_card, display
            )
            if timing is not None:
                return True
    return False


def plan_displayed_at(home, root, session, plan, created, now):
    expected = plan_display(plan)
    for record in session_records(home, session, root):
        at = instant(record.get("timestamp"))
        item = record.get("payload", {})
        if (
            record.get("type") == "response_item" and at and created <= at <= now
            and item.get("phase") == "final_answer"
        ):
            message = message_text(item, "assistant")
            if message and standalone_delivery_body(message) == expected:
                return at
    return None


def concise_approval(content, plan, *, bare_offer):
    if content == "确认全部" or (
        content == "同意" and bare_offer and len(plan["lines"]) == 1
    ):
        return f"模拟批准 {plan['id']} 全部"
    matched = NUMBERED_APPROVAL.fullmatch(content)
    if not matched:
        return content
    indices = [int(index) for index in matched[1].split("、")]
    if any(index > len(plan["lines"]) for index in indices):
        return content
    selected = ",".join(plan["lines"][index - 1]["item"] for index in indices)
    return f"模拟批准 {plan['id']} {selected}"


def reply_from_text(content, plan, scope, event_id, delivered, at):
    words = content.split(" ")
    if len(words) not in (3, 5) or words[1] != plan["id"]:
        return None
    decision = {"模拟批准": "approve", "模拟撤回": "deny", "模拟重试": "retry"}.get(
        words[0]
    )
    if not decision or (decision == "retry") != (len(words) == 5):
        return None
    by_id = {line["item"]: line for line in plan["lines"]}
    if words[2] == "全部" and decision != "retry":
        text_items = [
            item for item, line in by_id.items() if "approved_fraction" not in line
        ]
        # Preserve the Feishu-specific refusal when the card has no text items.
        selected = text_items or list(by_id)
    else:
        selected = words[2].split(",")
    if (
        not selected
        or len(set(selected)) != len(selected)
        or set(selected) - by_id.keys()
    ):
        return None
    items = [
        {
            "item": item,
            "quantity": by_id[item].get("quantity"),
            "open": by_id[item]["opens_at"],
        }
        for item in selected
    ]
    if decision == "retry":
        if len(selected) != 1 or not re.fullmatch(r"TV3[0-9a-f]{25}", words[4]):
            return None
        if is_integer_step(by_id[selected[0]]):
            if not re.fullmatch(r"[1-9][0-9]{0,15}", words[3]):
                return None
            quantity = int(words[3])
        else:
            amount = quantity_decimal(words[3])
            if amount is None or amount <= 0:
                return None
            quantity = quantity_value(amount)
        items[0].update(quantity=quantity, after_attempt=words[4])
    return {
        "plan": plan["id"],
        "report_version": plan["report_version"],
        "author": scope["author"],
        "source": "user_reply",
        "owner": scope["owner"],
        "session": scope["id"],
        "event_id": event_id,
        "decision": decision,
        "at": at.isoformat(),
        "delivered_at": delivered.isoformat(),
        "items": items,
    }


def transcript_replies(home, root, scope, plan, created, now):
    """Read only visible deliveries and actual user messages from this session."""
    card = delivery_card(plan)
    historical_card = delivery_card(plan, historical=True)
    display = plan_display(plan)
    identity = (plan["id"], plan["report_version"])
    displayed = set()
    delivered = None
    late_timing_disclosed = False
    bare_offer = False
    replies = []
    for record in session_records(home, scope["id"], root):
        if record.get("type") != "response_item":
            continue
        at = instant(record.get("timestamp"))
        if not at or at > now:
            continue
        item = record.get("payload", {})
        if visible_message(item, "assistant"):
            assistant, timing, standalone = visible_delivery(
                item, card, historical_card, display
            )
            bare_offer = False
            if assistant:
                for identity_seen in PLAN_HEADER.findall(assistant):
                    if (
                        at < created and "report_context" in plan
                        and int(identity_seen[1][1:]) < int(plan["report_version"][1:])
                    ):
                        continue
                    displayed.add(identity_seen)
                if created <= at and timing is not None:
                    delivered, late_timing_disclosed = at, timing
                    bare_offer = timing and standalone
            continue
        if not delivered or at <= delivered or not visible_message(item, "user"):
            continue
        content = message_text(item, "user")
        if content and content.startswith(
            ("# AGENTS.md instructions", "<environment_context>")
        ):
            continue
        offered = bare_offer
        bare_offer = False
        if not content:
            continue
        meta = item.get("internal_chat_message_metadata_passthrough") or {}
        if meta and (
            not isinstance(meta, dict)
            or meta.get("content_item_kinds") != ["user.text"]
            or meta.get("content_item_metadata") != [{"provenance": {"type": "user"}}]
        ):
            continue
        # Native rollout messages can omit the optional message ID. The exact
        # recorded session, timestamp and text still identify a reply durably.
        event_id = sha256(
            json.dumps([scope["id"], item.get("id"), at.isoformat(), content]).encode()
        ).hexdigest()
        content = content.strip()
        if displayed == {identity}:
            content = concise_approval(content, plan, bare_offer=offered)
        reply = reply_from_text(content, plan, scope, event_id, delivered, at)
        if reply is not None and late_timing_disclosed:
            reply["late_timing_disclosed"] = True
        replies.append(reply)
    return replies


def valid_prior_launch(item):
    return (
        isinstance(item, dict)
        and isinstance(item.get("launch"), str)
        and re.fullmatch(r"[0-9a-f]{32}", item["launch"]) is not None
        and isinstance(item.get("tab"), str)
        and bool(item["tab"])
        and isinstance(item.get("terminal"), str)
        and re.fullmatch(r"t[0-9a-z]+", item["terminal"]) is not None
        and "session" in item
        and (
            item.get("session") is None
            or isinstance(item["session"], str)
            and SESSION_ID.fullmatch(item["session"]) is not None
        )
        and instant(item.get("replaced_at")) is not None
    )


def scheduled_launch(home, root, report_day):
    stored = home / ".config/trend-animals/daily-state"
    launch = read_json(stored / f"{report_day}.launch.json")
    id_ = launch.get("launch") or ""
    terminal = launch.get("terminal") or ""
    if (
        launch.get("day") != report_day
        or launch.get("name") != f"trend507-{report_day}"
        or launch.get("home") != str(home)
        or launch.get("root") != str(root)
        or not re.fullmatch(r"[0-9a-f]{32}", id_)
        or not re.fullmatch(r"t[0-9a-z]+", terminal)
        or type(launch.get("created_ms")) is not int
        or not isinstance(launch.get("argv"), list)
        or not launch["argv"]
        or not launch.get("tab")
        or not launch.get("space")
        or (
            "prior_launches" in launch and (
                not isinstance(launch["prior_launches"], list)
                or not all(
                    valid_prior_launch(item) for item in launch["prior_launches"]
                )
            )
        )
    ):
        raise ValueError("scheduled launch receipt does not match this day and session")
    return launch


def native_tab_matches(info, launch):
    labels, foreground = info.get("labels") or {}, info.get("foreground") or {}
    return (
        info.get("state") == "live"
        and info.get("created_ms") == launch["created_ms"]
        and info.get("cwd") == launch["root"]
        and info.get("argv") == launch["argv"]
        and labels.get("herdr.tab") == launch["tab"]
        and labels.get("herdr.space") == launch["space"]
        and (info.get("status") or {}).get("app") == "codex"
        and foreground.get("name") == "codex"
        and foreground.get("cwd") == launch["root"]
        and type(foreground.get("pid")) is int
        and foreground["pid"] > 0
    )


def scheduled_scope(home, root, report_day, session):
    if not SESSION_ID.fullmatch(session or ""):
        raise ValueError("original scheduled Codex session is unavailable")
    launch = scheduled_launch(home, root, report_day)
    if launch.get("session") not in (None, session):
        raise ValueError("scheduled launch receipt does not match this day and session")
    info = native_terminal(home, launch["terminal"])
    if (
        not native_tab_matches(info, launch)
        or not is_ancestor(info["foreground"]["pid"])
        or not original_prompt(home, session, root, launch["launch"], report_day)
    ):
        raise ValueError("native scheduled tab or original launch prompt is unverified")
    scope = {
        "owner": launch["tab"],
        "id": session,
        "date": report_day,
        "kind": "scheduled",
        "launch": launch["launch"],
        "author": "scheduled_tab_user",
    }
    if launch.get("prior_launches"):
        scope["prior_owners"] = tuple(
            (item["tab"], item.get("session")) for item in launch["prior_launches"]
        )
    return scope


def release_pin(home):
    releases = home / ".config/trend-animals/skill-releases"
    relative = Path(__file__).resolve().relative_to(releases)
    if not HEX_SHA.fullmatch(relative.parts[0]):
        raise ValueError("paper code is outside the pinned daily skill release")
    return relative.parts[0]


def upload_receipt(home, scope, verification):
    root = home / ".config/trend-animals/daily-state"
    upload = read_json(root / f"{scope['date']}.upload.json")
    if (
        not re.fullmatch(
            re.escape(scope["date"]) + r"(?:-v(?:[2-9]|[1-9][0-9]+))?\.html",
            upload.get("basename", ""),
        )
        or upload.get("path")
        != str(
            home
            / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
            / upload["basename"]
        )
        or upload.get("day") != scope["date"]
        or upload.get("launch") != scope["launch"]
        or upload.get("revision") != verification["revision"]
        or upload.get("source_sha256", upload.get("sha256"))
        != verification["report_sha256"]
        or upload.get("uploaded") is not True
    ):
        raise ValueError("matching host report upload receipt is unavailable")
    return upload


def check_selection_identity(
    selection, projection, report_day, revision, release, digest
):
    if not isinstance(projection, dict) or not isinstance(selection, dict):
        raise ValueError("daily report artifact date does not match")
    dates = [selection[key] for key in ("report_date", "date") if key in selection]
    if (
        projection.get("date") != report_day
        or not dates
        or any(value != report_day for value in dates)
    ):
        raise ValueError("daily report artifact date does not match")
    canonical = "schema" in selection
    if canonical and selection["schema"] not in (REPORT_SCHEMA, BRIDGE_REPORT_SCHEMA):
        raise ValueError("unsupported daily selection evidence schema")
    if selection.get("projection_sha256", None if canonical else digest) != digest:
        raise ValueError("daily report artifact digest does not match")
    source = selection.get("source", {} if canonical else {"commit": release})
    if (
        not isinstance(source, dict)
        or source.get("commit") != release
        or selection.get("revision", None if canonical else revision) != revision
    ):
        raise ValueError("daily report revision does not match its verification")


class ReportDisplayError(ValueError):
    """The transformed reader does not match its display evidence."""


def latest_report(
    root,
    report_day,
    release,
    *,
    frozen_revision=None,
    source_only=False,
    expected_reader=None,
):
    """Verify the exact current bytes when a caller has already captured them."""
    if not day(report_day) or not HEX_SHA.fullmatch(release):
        raise ValueError("invalid daily report date or release")
    index = root / "reports/_evidence" / report_day
    revisions = [p.name for p in index.iterdir() if REVISION.fullmatch(p.name)]
    if not revisions:
        raise ValueError("verified daily report revision is unavailable")
    revision = max(revisions, key=lambda value: int(value[1:]))
    pointer = index / "latest-revision.json"
    if frozen_revision is not None:
        if not REVISION.fullmatch(frozen_revision) or frozen_revision not in revisions:
            raise ValueError("frozen daily report revision is unavailable")
        revision = frozen_revision
    elif pointer.exists():
        selected = read_json(pointer)
        if (selected.get("report_date"), selected.get("revision")) != (
            report_day,
            revision,
        ):
            raise ValueError("latest daily report pointer does not match")
    evidence = index / revision
    info = read_json(evidence / "report-verification.json")
    if (
        info.get("report_date") != report_day
        or info.get("revision") != revision
        or info.get("status") != "reader_verified"
        or info.get("source", {}).get("commit") != release
        or any(
            info.get("checks", {}).get(flag) is not True
            for flag in ("template", "privacy", "allowlist", "evidence_consistency")
        )
    ):
        raise ValueError("daily report revision does not match its verification")
    reader = root / "reports" / f"{report_day}.html"
    current = b""
    if reader.exists():
        current = private_bytes(
            reader,
            reopen_unlinked=(
                source_only and frozen_revision is None and expected_reader is None
            ),
        )
    if expected_reader is not None and current != expected_reader:
        raise ValueError("daily report artifact digest does not match")
    if (
        sha256(current).hexdigest() != info.get("report_sha256")
        and frozen_revision is not None
        and expected_reader is None
    ):
        for archived in (
            evidence / "history" / reader.name,
            evidence / "reader-original.html",
        ):
            if archived.exists():
                candidate = private_bytes(archived)
                if sha256(candidate).hexdigest() == info.get("report_sha256"):
                    current = candidate
                    break
    display = sha256(current).hexdigest() != info.get("report_sha256")
    if display:
        original = evidence / "reader-original.html"
        if not original.exists() or sha256(
            private_bytes(original)
        ).hexdigest() != info.get("report_sha256"):
            raise ValueError("daily report artifact digest does not match")
    checked = {}
    for field, path in (
        ("projection_sha256", evidence / "reader-projection.json"),
        ("selection_sha256", evidence / "selection-evidence.json"),
        ("fees_sha256", evidence / "fees.json"),
    ):
        raw = private_bytes(path)
        if sha256(raw).hexdigest() != info.get(field):
            raise ValueError("daily report artifact digest does not match")
        checked[field] = raw
    projection = strict_json(checked["projection_sha256"])
    selection = strict_json(checked["selection_sha256"])
    check_selection_identity(
        selection, projection, report_day, revision, release, info["projection_sha256"]
    )
    if not source_only:
        bridge_observations(projection, selection, info)
    if display and not source_only:
        from .paper_report import verified_display

        try:
            display_bytes = verified_display(root, info)
        except ValueError as error:
            raise ReportDisplayError(str(error)) from error
        if current != display_bytes:
            raise ReportDisplayError("daily report artifact digest does not match")
    projection.pop("paper_entry", None)
    return projection, selection, info
