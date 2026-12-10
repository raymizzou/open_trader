"""Render the V1 reader from a verified, display-only JSON projection."""

import argparse
import json
import os
import re
import sys
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from html import escape
from pathlib import Path
from string import Template

from collection import (
    LOOKUP_LABELS,
    assess,
    dated_projection,
    load_report,
    observed_by,
    reader_directions,
    reconciled_instruments,
    recorded_instrument_heat,
    report_date,
    strength_fields,
)
from paper_public import (
    KELLY_PLACEHOLDER,
    PAPER_PLACEHOLDER,
    render_kelly,
    render_simulation,
)

TEMPLATE_PATH = Path(__file__).resolve().parent / "assets/report.html"
FRAGMENT = re.compile(r'\n  <template id="([a-z_]+)">\n(.*?)\n  </template>', re.DOTALL)
LEGACY_EVENT_NAMES = {
    "温转热",
    "凉转寒",
    "寒转凉",
    "热转沸",
    "沸中创历史新高",
    "寒转冻",
    "冻中创历史新低",
    "开香槟",
    "上天台",
    "反抽警报",
    "危险信号",
    "右侧结束",
    "左侧结束",
}
LEGACY_COVERAGE_SUFFIX = re.compile(r"\s*(?:（其余待核）|\(其余待核\))$")
LEGACY_POSITIVE_HEADING = re.compile(r"^\s*(?:已确认|已触发)\s*[:：]\s*")
EVENT_STATUS_WORDS = {
    "无",
    "否",
    "否定",
    "阴性",
    "不明",
    "不适用",
    "缺失",
    "冲突",
    "信号冲突",
    "疑似",
    "可能",
    "miss",
    "none",
    "null",
    "false",
    "n/a",
}
EVENT_STATUS_OR_SEPARATOR = re.compile(
    r"[、，,；;：:\r\n]|待核|待确认|待定|查不到|未知|"
    r"(?:疑似|可能)(?:触发|出现|发生)|"
    r"未(?:触发|确认|出现|发生|查到|核实|证实|检测到|见)|"
    r"没有|尚无|并无|无(?:已确认|确认|特殊)?(?:信号|事件|匹配)|"
    r"\b(?:unknown|pending|unconfirmed|uncertain|no\s+(?:event|signal)s?|"
    r"not\s+(?:triggered|confirmed|observed|verified|found|available))\b",
    re.IGNORECASE,
)


def display_text(value, default="UNKNOWN"):
    if value is None or value == "":
        value = default
    if not isinstance(value, str):
        raise ValueError("Display fields must be text")
    return escape(value)


def asset_metric(value):
    return display_text(None if value == "UNKNOWN" else value, "待核")


def legacy_event_names(value):
    if value is None:
        return
    if not isinstance(value, str):
        raise ValueError("Legacy signal must be text")
    for clause in re.split(r"[；;。.\r\n]", value):
        clause = LEGACY_POSITIVE_HEADING.sub("", clause)
        for part in re.split(r"[、，,]", clause):
            name = LEGACY_COVERAGE_SUFFIX.sub("", part.strip())
            if name not in LEGACY_EVENT_NAMES:
                break
            yield name


def verified_event_names(values):
    if not isinstance(values, list) or any(
        not isinstance(name, str) for name in values
    ):
        raise ValueError("Signal events must be an array of names")
    for name in map(str.strip, values):
        # Selection has already checked the evidence. Filter status text and lists
        # mistakenly placed in a single name slot without limiting the event names.
        negated_event = (
            name.startswith(("无", "未", "非", "不"))
            and name[1:].strip() in LEGACY_EVENT_NAMES
        )
        if (
            name
            and not negated_event
            and name.casefold() not in EVENT_STATUS_WORDS
            and not EVENT_STATUS_OR_SEPARATOR.search(name)
        ):
            yield name


def special_signal(asset):
    if "signal_events" in asset:
        names = verified_event_names(asset["signal_events"])
    else:
        names = legacy_event_names(asset.get("signal"))
    return display_text("，".join(dict.fromkeys(names)), "无")


def render_card(pattern, asset, favorite_heat, favorite_target_days, instrument_heat):
    lookup = asset.get("lookup")
    if lookup is None:
        trend = asset_metric(asset.get("trend"))
        signal = "待查" if asset.get("_signal_pending") else special_signal(asset)
        global_value, local_value = strength_fields(asset)
        strength = f"{global_value} / 100" if global_value is not None else "待核"
        local_strength = f"{local_value} / 100" if local_value is not None else "待核"
    else:
        if not isinstance(lookup, str) or lookup not in LOOKUP_LABELS:
            raise ValueError("Lookup status must be miss or pending")
        status = LOOKUP_LABELS[lookup]
        trend = strength = local_strength = status
        signal = "待查" if "_signal_pending" in asset else "无"
    strength_label, local_strength_label = "全局强度", "同品种强度"
    if lookup is None and (favorite_heat or instrument_heat):
        from trend_v3.favorite_heat import (
            HEAT_LABELS,
            display_values,
            instrument_key,
            platform_id,
        )

        key = instrument_key(asset)
        own = (instrument_heat or {}).get(
            (key, platform_id(asset), asset.get("data_date"))
        )
        readings = display_values(asset, favorite_heat)
        if readings is not None or own is not None:
            strength_label, local_strength_label = HEAT_LABELS
            strength, local_strength = readings or ("待核", "待核")
            if readings is not None and favorite_target_days is not None:
                expected = favorite_target_days.get(key)
                if expected is None or asset.get("data_date") != expected:
                    strength = local_strength = "待核"
            if own is not None:
                local_strength = own if local_strength in ("待核", own) else "待核"
    # These flags are supplied only after evidence selection. Neither list
    # placement nor a displayed event establishes membership or eligibility.
    markers = []
    if asset.get("direct_verified") is True:
        markers.append('<span class="reader-marker">直属</span>')
    if asset.get("platform_match_verified") is True:
        markers.append('<span class="reader-marker">趋势动物可查</span>')
    if lookup is None and asset.get("watch_eligible") is True:
        markers.append('<span class="reader-marker">应建观察仓</span>')
    return pattern.substitute(
        markers='<p class="reader-markers">' + " · ".join(markers) + "</p>"
        if markers
        else "",
        freshness=asset.get("_freshness", "waiting"),
        freshness_label=display_text(asset.get("_freshness_label"), "日期待核"),
        date_note=display_text(asset.get("_date_note"), "行情截至 待核"),
        code=display_text(asset["code"]),
        name=display_text(asset["name"]),
        trend=trend,
        signal=signal,
        strength_label=strength_label,
        local_strength_label=local_strength_label,
        strength=strength,
        local_strength=local_strength,
    )


def render_assets(
    fragments,
    assets,
    note,
    favorite_heat,
    eligible_paths,
    favorite_target_days,
    instrument_heat,
):
    if not assets:
        return fragments["empty_note"].substitute(note=note)
    cards = [
        render_card(
            fragments["asset_card"],
            asset,
            favorite_heat
            if eligible_paths is None
            or eligible_paths.intersection(asset["_source_paths"])
            else None,
            favorite_target_days,
            instrument_heat,
        )
        for asset in assets
    ]
    return fragments["asset_list"].substitute(cards="\n".join(cards))


def global_strength(asset):
    # Local strength never participates in direction ordering.
    if asset.get("lookup") is not None:
        return None
    value, _ = strength_fields(asset)
    return Decimal(value) if value is not None else None


def instrument_sections(group, direction):
    sections = reconciled_instruments(group)

    def order(asset):
        strength = global_strength(asset)
        tier = (
            0
            if strength is not None and asset.get("_freshness") == "fresh"
            else 1
            if strength is not None and asset.get("_card_current") is True
            else 2
            if strength is not None
            else 3
        )
        return (
            tier,
            -strength
            if direction == "long" and strength is not None
            else strength
            if strength is not None
            else Decimal(0),
            asset["code"],
        )

    for section in sections:
        section.sort(key=order)
    return sections


def _verify_recorded_cards(markup, group, chosen):
    """Check rendered event cells against each exact reconciled instrument."""
    cards = re.findall(r'<li class="asset reader-card">.*?</li>', markup, re.S)
    for section in ("direct", "searchable", "related"):
        for original in group.get(section, []):
            names = original.get("_recorded_own_events", [])
            if not names:
                continue

            def identity(asset):
                return tuple(
                    asset.get(k)
                    for k in ("instrument_id", "market", "instrument_type", "currency")
                )

            indices = [
                i
                for i, asset in enumerate(chosen)
                if identity(asset) == identity(original)
            ]
            if len(indices) != 1 or len(cards) != len(chosen):
                raise ValueError("own-event discrepancy: rendered identity")
            cell = re.search(
                r'<dd class="reader-event">(.*?)</dd>', cards[indices[0]], re.S
            )
            tokens = cell[1].split("，") if cell else []
            if any(display_text(name) not in tokens for name in names):
                raise ValueError(
                    "own-event discrepancy: rendered special signal " + original["code"]
                )


def render_direction(
    fragments, groups, direction, *, ranked=True, cutoff_note=None, favorite_heat=None,
    favorite_card_paths=None,
    favorite_target_days=None,
    instrument_heat=None,
):
    if not isinstance(groups, list):
        raise ValueError("Direction rows must be arrays")
    rows = []
    seen_seats = set()
    threshold = cutoff_note is not None
    for index, (source_index, group) in enumerate(groups):
        seat = group["seat"]
        if type(seat) is not int or (seat < 1 if threshold else seat not in (1, 2)):
            raise ValueError("Invalid direction seat for this report version")
        if seat in seen_seats:
            raise ValueError(f"Duplicate seat {seat} in one direction")
        seen_seats.add(seat)
        code = group.get("code")
        direct, searchable, related = instrument_sections(group, direction)
        eligible_paths = None
        if favorite_card_paths is not None:
            eligible_paths = set()
            if source_index is not None:
                prefix = f"/{direction}/{source_index}/"
                eligible_paths = {
                    path.removeprefix(prefix) for path in favorite_card_paths
                    if path.startswith(prefix)
                }
        rows.append(
            fragments["class_row"].substitute(
                summary_date=(
                    fragments["class_summary_date"].substitute(
                        date_note=display_text(
                            group.get("_class_date_note"), "行情日待核"
                        )
                    )
                    if threshold else ""
                ),
                ledger_date=fragments["class_ledger_date"].substitute(
                    date_note=display_text(
                        cutoff_note if threshold else group.get("_date_note"),
                        "大类数据日期待核",
                    ),
                ),
                open_attr=" open" if index == 0 else "",
                name=display_text(group["name"]),
                ticker=fragments["ticker"].substitute(code=display_text(code))
                if code
                else "",
                rank=(
                    fragments["class_rank"].substitute(seat=f"{seat:02}")
                    if ranked else ""
                ),
                board_strength=display_text(group.get("board_strength")),
                direct=render_assets(
                    fragments,
                    direct,
                    "暂无已核实的直属成员。",
                    favorite_heat,
                    eligible_paths,
                    favorite_target_days,
                    instrument_heat,
                ),
                searchable=render_assets(
                    fragments,
                    searchable,
                    "暂无已核实的平台精确匹配标的。",
                    favorite_heat,
                    eligible_paths,
                    favorite_target_days,
                    instrument_heat,
                ),
                related=render_assets(
                    fragments,
                    related,
                    "暂无其他有据关联的标的。",
                    favorite_heat,
                    eligible_paths,
                    favorite_target_days,
                    instrument_heat,
                ),
            )
        )

        _verify_recorded_cards(rows[-1], group, direct + searchable + related)

    if not rows:
        rows.append(
            fragments["empty_note"].substitute(
                note="暂无已核实的大类席位。"
            )
        )
    return "\n".join(rows)




def merge_held_exits(paper, standalone):
    extra = standalone.get("held_exits")
    if not isinstance(extra, list) or not extra:
        return paper
    existing = paper.get("held_exits")
    if not isinstance(existing, list):
        existing = []
    rows = [row for row in existing if isinstance(row, dict)]
    identity_fields = ("code", "state", "closed_at", "filled")
    for row in extra:
        if not isinstance(row, dict):
            continue
        position = row.get("position")
        if any(
            all(prior.get(key) == row.get(key) for key in identity_fields)
            or (prior.get("code") == row.get("code") and prior.get("state") == "filled")
            or (position and prior.get("position") == position)
            for prior in rows
        ):
            continue
        rows.append(row)
    return paper | {"held_exits": rows}


def render(
    report,
    template,
    *,
    report_revision=None,
    favorite_heat=None,
    favorite_card_paths=None,
    favorite_target_days=None,
    instrument_heat=None,
    kelly=None,
    paper_status=None,
    allow_embedded_paper=True,
):
    assessment = assess(report)
    paper = report.get("paper_entry") if allow_embedded_paper else None
    if isinstance(paper, dict):
        paper = {key: value for key, value in paper.items()
                 if key not in ("manual_fills", "manual_status")}
        holdings = paper.get("holdings")
        if isinstance(holdings, dict) and isinstance(holdings.get("positions"), list):
            paper["holdings"] = holdings | {
                "positions": [
                    row for row in holdings["positions"]
                    if not isinstance(row, dict) or row.get("source") != "manual"
                ],
            }
    report, _ = dated_projection(report)
    directions, ranked = reader_directions(report)
    cutoff_note = None
    if report.get("selection_mode") == "threshold-v1":
        cutoff = report.get("cutoff")
        cutoff_note = "截至 " + (cutoff if observed_by(cutoff, cutoff) else "待核")
    day = report_date(report["date"])
    matching_paper = (
        isinstance(paper, dict)
        and isinstance(report_revision, str)
        and paper.get("schema") == "trend-v3-paper-entry.v1"
        and paper.get("date") == day.isoformat()
        and paper.get("report_version") == report_revision
        and isinstance(paper.get("results"), list)
        and isinstance(paper.get("skipped"), list)
    )
    standalone = (
        paper_status
        if paper_status is not None
        else (kelly or {}).get("standalone_paper")
    )
    if not matching_paper:
        paper = standalone
    elif isinstance(standalone, dict):
        paper = merge_held_exits(paper, standalone)
    if (snapshot := (kelly or {}).get("manual_snapshot")) is not None:
        from trend_v3.paper_report import manual_paper

        paper = manual_paper(paper, snapshot, day.isoformat(), report_revision)
    template = template.replace(
        PAPER_PLACEHOLDER + "<!-- paper-entry -->",
        render_simulation(
            paper, day, report_revision, favorite_heat=favorite_heat,
            universal=snapshot is not None,
        ).replace("$", "$$"),
        1,
    )
    template = template.replace(
        KELLY_PLACEHOLDER + "<!-- paper-kelly -->",
        render_kelly(
            kelly, day.isoformat(), report_revision,
            table_version=7 if snapshot is not None else 5,
        ).replace("$", "$$"),
        1,
    )
    fragments = {name: Template(markup) for name, markup in FRAGMENT.findall(template)}
    return Template(FRAGMENT.sub("", template)).substitute(
        collection_status="数据已完备" if assessment["complete"] else "数据收集中",
        collection_time=display_text(
            "核实时间：" + assessment["verified_at"]
            if assessment["complete"]
            else "下次核实："
            + str(
                report.get("collection", {}).get("next_check")
                or "待核（普通读取不启动轮询）"
            )
        ),
        date=day.isoformat(),
        year=day.year,
        month=day.month,
        day=day.day,
        short_rows=render_direction(
            fragments,
            directions["short"],
            "short",
            ranked=ranked,
            cutoff_note=cutoff_note,
            favorite_heat=favorite_heat,
            favorite_card_paths=favorite_card_paths,
            favorite_target_days=favorite_target_days,
            instrument_heat=instrument_heat,
        ),
        long_rows=render_direction(
            fragments,
            directions["long"],
            "long",
            ranked=ranked,
            cutoff_note=cutoff_note,
            favorite_heat=favorite_heat,
            favorite_card_paths=favorite_card_paths,
            favorite_target_days=favorite_target_days,
            instrument_heat=instrument_heat,
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="Verified JSON projection")
    parser.add_argument(
        "output", type=Path, help="New HTML path in an existing directory"
    )
    parser.add_argument(
        "--report-revision", help="Independently verified report revision"
    )
    parser.add_argument(
        "--verified-reader", action="store_true",
        help="Use the authenticated full grouped reader for this frozen revision",
    )
    args = parser.parse_args()
    try:
        raw = args.input.read_bytes()
        html = render_input(args, raw)
        fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as output:
            output.write(html)
    except (
        AttributeError,
        InvalidOperation,
        KeyError,
        OSError,
        TypeError,
        ValueError,
    ) as error:
        parser.exit(2, f"Render failed: {error}\n")


def render_input(args, raw):
    kelly = None
    paper_status = None
    allow_embedded_paper = True
    input_digest = sha256(raw).hexdigest()
    has_delivery_trace = False
    if args.verified_reader or (
        args.report_revision and args.input.name == "reader-projection.json"
    ):
        sys.path.insert(0, str(TEMPLATE_PATH.parents[4] / "src"))
        from trend_v3.kelly_report import (
            offline_render_context,
            offline_verified_reader,
        )

        evidence = (
            args.input.absolute(), json.loads(raw)["date"], args.report_revision,
            input_digest,
        )
        if args.verified_reader:
            return offline_verified_reader(*evidence)
        parent = args.input.absolute().parent
        has_delivery_trace = any(
            os.path.lexists(parent / name)
            for name in (
                "report-verification.json",
                "reader-original.html",
                "paper-display.json",
                "history",
            )
        )
        if has_delivery_trace:
            authenticated, kelly, paper_status = offline_render_context(*evidence)
            if not authenticated:
                allow_embedded_paper = False
    report = load_report(args.input, parse_float=Decimal, raw=raw)
    if (
        not has_delivery_trace and args.report_revision
        and args.input.name == "reader-projection.json"
    ):
        import sqlite3

        from trend_v3.kelly_paper_source import FrozenReport
        from trend_v3.kelly_report import report_kelly
        from trend_v3.manual_trade import home_root
        from trend_v3.paper_authority import (
            HEX_SHA,
            REVISION,
            check_selection_identity,
            private_bytes,
            strict_json,
        )
        from trend_v3.paper_evidence import (
            BRIDGE_REPORT_SCHEMA,
            REPORT_SCHEMA,
            day,
            instant,
        )
        from trend_v3.paper_report import manual_snapshot, stored_status

        root = home_root(Path.home())
        expected = (
            root / "reports/_evidence" / report["date"] /
            args.report_revision / "reader-projection.json"
        )
        cutoff = instant(report.get("cutoff"))
        if (
            cutoff is not None and day(report["date"]) is not None
            and REVISION.fullmatch(args.report_revision)
            and args.input.absolute() == expected
        ):
            selection = None
            sel_digest = None
            raw_projection = json.loads(raw)
            sel_path = expected.parent / "selection-evidence.json"
            if sel_path.exists():
                try:
                    sel_bytes = private_bytes(sel_path)
                    cand_sel = strict_json(sel_bytes)
                    if not isinstance(cand_sel, dict):
                        raise ValueError("daily selection evidence must be an object")
                    source = cand_sel.get("source")
                    release = source.get("commit") if isinstance(source, dict) else None
                    schema = cand_sel.get("schema")
                    if (
                        isinstance(release, str)
                        and HEX_SHA.fullmatch(release)
                        and schema in (REPORT_SCHEMA, BRIDGE_REPORT_SCHEMA)
                        and cand_sel.get("projection_sha256") == input_digest
                        and cand_sel.get("cutoff") == report.get("cutoff")
                    ):
                        check_selection_identity(
                            cand_sel,
                            raw_projection,
                            report["date"],
                            args.report_revision,
                            release,
                            input_digest,
                        )
                        selection = cand_sel
                        sel_digest = sha256(sel_bytes).hexdigest()
                except (OSError, ValueError, KeyError, TypeError):
                    selection = None
            if selection is not None:
                snapshot = manual_snapshot(root, report["date"], cutoff, universal=True)
                pre_info = {
                    "report_date": report["date"],
                    "revision": args.report_revision,
                    "cutoff": report.get("cutoff"),
                    "source": selection["source"],
                    "projection_sha256": input_digest,
                    "selection_sha256": sel_digest,
                    "report_sha256": None,
                }
                try:
                    kelly = report_kelly(
                        root,
                        expected.parent,
                        FrozenReport(raw_projection, selection, pre_info),
                        cutoff,
                        manual=snapshot,
                        standalone=None,
                    )
                except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                    kelly = None
                if kelly is None and snapshot is not None:
                    kelly = {"manual_snapshot": snapshot}
                try:
                    paper_status = stored_status(
                        root,
                        report["date"],
                        cutoff,
                        selection=selection,
                        standalone_holdings=True,
                        revision=args.report_revision,
                    )
                except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                    paper_status = None
            else:
                allow_embedded_paper = False
    return render(
        report, TEMPLATE_PATH.read_text(encoding="utf-8"),
        report_revision=args.report_revision,
        kelly=kelly,
        paper_status=paper_status,
        allow_embedded_paper=allow_embedded_paper,
        instrument_heat=(
            recorded_instrument_heat(args.input, report)
            if args.report_revision in (None, report.get("revision"))
            else None
        ),
    ).encode("utf-8")


if __name__ == "__main__":
    main()
