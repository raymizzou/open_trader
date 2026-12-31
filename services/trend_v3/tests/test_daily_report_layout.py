"""Regression checks for the approved V1 report and its offline render command."""

import hashlib
import json
import re
import subprocess
import sys
from copy import deepcopy
from html.parser import HTMLParser
from pathlib import Path

import pytest
import test_paper_entry

delivery_host = test_paper_entry.delivery_host

SKILL = Path(__file__).resolve().parents[1] / ".agents/skills/trend-v3-daily-report"
TEMPLATE = SKILL / "assets/report.html"
RENDERER = SKILL / "render_report.py"

# Capture the approved reference independently of the shipping template.
APPROVED_CSS = "aaee8d0856a3badc4d3ae4e619c986f929504bbb65491d205844ad6dda963f3b"
APPROVED_SHELL = "244c52b06936dfb53562008bf5b2a983d8156afb4b0965e2a488c14b78ed83eb"
APPROVED_CLASS_ROW = "b215fe8afb44d74c144d7d11fc04a4993b04567c786a98ed622d724ffa4af523"
FORMAL_RECORDS = {
    "simulation": (
        '<h2 id="simulation-title" class="section-title">模拟盘持仓情况</h2>',
        '<p class="positions-note">未接入</p>',
    ),
    "kelly": (
        '<h2 id="kelly-title" class="section-title">当前凯利胜率</h2>',
        '<p class="positions-note">未接入</p>',
    ),
}


class Markup(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.events = []
        self.feed(html)
        self.close()

    def handle_decl(self, declaration):
        self.events.append(("decl", declaration))

    def handle_starttag(self, tag, attrs):
        self.events.append(("start", tag, sorted(attrs)))

    def handle_endtag(self, tag):
        self.events.append(("end", tag))

    def handle_data(self, data):
        if text := " ".join(data.split()):
            self.events.append(("text", text))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def stylesheet(html):
    return re.search(r"<style>(.*?)</style>", html, re.S).group(1)


def shell_digest(html):
    # Mask only repeatable or report-day content. The report shell and its labels
    # keep their order, semantic elements, and attributes.
    html = re.sub(r"<(style|template|details)\b.*?</\1>", "", html, flags=re.S)
    html = html.replace("｜界面样稿", "")
    html = re.sub(r'<time\b.*?</time>', '', html, flags=re.S)
    html = re.sub(r'(<strong>).*?(</strong>)', r"\1\2", html, flags=re.S)
    html = re.sub(r'(<div class="collection-status"[^>]*>)(.*?)(</div>)',
                  lambda m: (m[1]
                             + re.sub(r'(<p>).*?(</p>)', r"\1\2", m[2], flags=re.S)
                             + m[3]),
                  html, flags=re.S)
    html = re.sub(r"(<div class=\"edition\">).*?(</div>)", r"\1\2", html, flags=re.S)
    html = re.sub(r"(<h1>.*?</h1>\s*)<p>.*?</p>", r"\1", html, flags=re.S)
    html = re.sub(r"(<div class=\"classes\">).*?(</div>)", r"\1\2", html, flags=re.S)
    return digest(json.dumps(Markup(html).events, ensure_ascii=False))


def assert_formal_records(html):
    for section, expected in FORMAL_RECORDS.items():
        body = re.search(rf'<section id="{section}"[^>]*>(.*?)</section>', html, re.S)
        assert body is not None, section
        assert tuple(line.strip() for line in body[1].strip().splitlines()) == expected
    assert_no_live_ui(html)
    assert html.count("未接入") == 2


def class_row_digest(row):
    row = row.replace('class="class-row" open', 'class="class-row"')
    row = re.sub(
        r'(<span class="class-name">).*?(?=</span>\s*<span class="stat">)',
        r"\1",
        row,
        flags=re.S,
    )
    row = re.sub(r'(<span class="number">).*?(</span>)', r"\1\2", row)
    row = re.sub(
        r'(<ul class="asset-list" role="list">).*?(</ul>)', r"\1\2", row, flags=re.S
    )
    row = re.sub(r'(<p class="data-date">).*?(</p>)', r"\1\2", row)
    return digest(json.dumps(Markup(row).events, ensure_ascii=False))


def render(tmp_path, report, name, *, report_revision=None):
    input_file = tmp_path / f"{name}.json"
    output_file = tmp_path / f"{name}.html"
    input_file.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    command = [sys.executable, str(RENDERER), str(input_file), str(output_file)]
    if report_revision is not None:
        command += ["--report-revision", report_revision]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return output_file.read_text(encoding="utf-8")



def render_verified_watch(tmp_path, report, name):
    # Synthetic membership consumers supply current per-field observations under
    # the explicit collection contract; missing strengths remain missing.
    day = {
        "2040-02-29": "2040-02-28",
        "2040-01-01": "2039-12-31",
        "2041-01-02": "2041-01-01",
    }[report["date"]]
    collection = {"targets": {}, "evidence": {}}
    report["collection"] = collection
    for direction in ("short", "long"):
        for gi, group in enumerate(report.get(direction, [])):
            for section in ("direct", "searchable", "related"):
                for ai, asset in enumerate(group.get(section, [])):
                    asset.setdefault("instrument_id", "fixture-" + asset["code"])
                    asset.setdefault("market", "US")
                    asset.setdefault("instrument_type", "stock")
                    asset["data_date"] = day
                    collection["targets"][asset["market"]] = day
                    if asset.get("watch_eligible") is True:
                        asset.setdefault("trend", "热")
                        asset.setdefault("signal_events", [])
                    fields = (
                        ("lookup",)
                        if asset.get("lookup") == "miss"
                        else ()
                        if asset.get("lookup")
                        else ("trend", "signal_events", "strength", "local_strength")
                    )
                    for field in fields:
                        if field not in asset:
                            continue
                        path = f"/{direction}/{gi}/{section}/{ai}/{field}"
                        collection["evidence"][path] = {
                            "state": "verified",
                            "data_date": day,
                            "market": asset["market"],
                            "instrument_type": asset["instrument_type"],
                            "source": "fixture-current-observation",
                            "version": "fixture-v1",
                            "identity": asset["instrument_id"],
                            "value": asset[field],
                            **({"full_lookup": True} if field == "lookup" else {}),
                        }
    return render(tmp_path, report, name)


def test_renders_approved_shell_across_dates(tmp_path):
    # Pin the shell separately so a replacement design fails even if there is
    # no executable renderer in that revision.
    template = TEMPLATE.read_text(encoding="utf-8")
    assert digest(stylesheet(template)) == APPROVED_CSS
    unchanged_css = stylesheet(template).split("/* Approved reader cards:")[0] + "\n  "
    assert digest(unchanged_css) == (
        "9d7508bf43e41dd431990c43fd9a86d60fd4ac9583ef96979061308d821fb4d5"
    )
    assert shell_digest(template) == APPROVED_SHELL

    direct = {
        "code": "TEST-A",
        "name": "合成标的甲",
        "direct_verified": True,
        "trend": "寒",
        "signal": "凉转寒",
        "strength": "12 / 100",
        "reason": "合成的开仓判断。",
    }
    related = {
        "code": "TEST-B",
        "name": "合成标的乙",
        "trend": "热",
        "signal": "开香槟",
        "strength": "同品种 43 / 100",
        "reason": "合成的同向观察。",
    }
    full = render(
        tmp_path,
        {
            "date": "2040-02-29",
            "board_date": "2040-02-28",
            "short": [
                {
                    "seat": 1,
                    "name": "合成甲类",
                    "code": "CAT-A",
                    "board_strength": "3",
                    "direct": [direct],
                    "related": [related],
                },
                {
                    "seat": 2,
                    "name": "合成乙类",
                    "board_strength": "7",
                    "related": [related],
                },
            ],
            "long": [
                {
                    "seat": 1,
                    "name": "合成丙类",
                    "board_strength": "92",
                    "direct": [related],
                },
            ],
        },
        "full",
    )
    partial = render(
        tmp_path,
        {
            "date": "2041-05-03",
            "short_note": "本方向榜图席位待核。",
            "long": [
                {
                    "seat": 2,
                    "name": "合成丁类",
                    "direct_note": "直属成分证据待核。",
                    "related": [{"code": "TEST-C", "name": "合成标的丙"}],
                },
            ],
            "long_note": "第一席待核。",
        },
        "partial",
    )
    for rendered in (full, partial):
        assert digest(stylesheet(rendered)) == APPROVED_CSS
        assert shell_digest(rendered) == APPROVED_SHELL
        assert_formal_records(rendered)
        assert re.findall(r"<nav.*?</nav>", rendered, re.S)
        assert re.findall(r'<a href="#([^"]+)"', rendered) == [
            "short",
            "long",
            "simulation",
            "kelly",
        ]
        assert not re.search(r"<template\b|\$\{[a-z_]+}", rendered)

    assert '<time datetime="2040-02-29">' in full
    assert '2040 年 2 月 29 日' in full
    assert "行情截至 待核" in full
    assert '<time datetime="2041-05-03">' in partial
    assert (
        '2041 年 5 月 3 日' in partial
    )
    assert "2040-02-29" not in partial
    assert "大类数据日期 待核" in partial
    assert "本方向榜图席位待核。" not in partial
    assert "第一席待核。" not in partial
    assert "直属成分证据待核。" not in partial

    rows = re.findall(r"<details\b.*?</details>", full, re.S)
    assert len(rows) == 3
    assert class_row_digest(rows[0]) == APPROVED_CLASS_ROW
    assert ['class="class-row" open>' in row for row in rows] == [True, False, True]
    assert '<span class="number">01</span>' in rows[0]
    assert '<span class="number">3</span>' in rows[0]
    assert '<span class="number">02</span>' in rows[1]
    assert '<span class="number">02</span>' in partial
    assert '<span class="number">UNKNOWN</span>' in partial
    assert full.count('<li class="asset reader-card">') == 4
    assert partial.count('<li class="asset reader-card">') == 1
    assert (
        re.findall(r"<dt>(.*?)</dt>", rows[0])
        == ["当前趋势", "特殊信号", "全局强度", "同品种强度"] * 2
    )
    assert re.search(r"<dt>全局强度</dt><dd>12 / 100</dd>", rows[0])
    assert re.search(r"<dt>同品种强度</dt><dd>43 / 100</dd>", rows[0])
    assert re.findall(r'<dd class="reader-event">(.*?)</dd>', rows[0]) == [
        "凉转寒",
        "开香槟",
    ]
    assert '<dd class="reader-event">无</dd>' in partial
    assert "合成的同向观察。" not in rows[0]


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        pytest.param({}, "无", id="absent"),
        pytest.param({"signal_events": []}, "无", id="empty"),
        pytest.param({"signal_events": ["寒转凉"]}, "寒转凉", id="one"),
        pytest.param(
            {"signal_events": ["温转热", "开香槟", "温转热", "上天台", "反抽警报"]},
            "温转热，开香槟，上天台，反抽警报",
            id="first-seen",
        ),
        pytest.param(
            {"signal_events": ["UNKNOWN", "未触发", "未出现温转热", "开香槟", "待核"]},
            "开香槟",
            id="partial-confirmation",
        ),
        pytest.param(
            {
                "signal_events": [
                    "  热转沸  ",
                    "寒转冻",
                    "合成回稳 A&B",
                    "热转沸",
                    "合成回稳 A&B ",
                    " unknown ",
                    "无事件",
                    "未确认合成信号",
                    "可能触发",
                    "合成信号（其余待核）",
                    "未触发：开香槟、上天台",
                ],
            },
            "热转沸，寒转冻，合成回稳 A&amp;B",
            id="additional-verified-names",
        ),
        pytest.param(
            {"signal_events": [], "signal": "开香槟"}, "无", id="withdrawn-legacy"
        ),
        pytest.param(
            {"signal_events": ["无量转强", "无开香槟", "无特殊信号", "未见反抽警报"]},
            "无量转强",
            id="structured-negation",
        ),
        pytest.param(
            {"signal": "温转热、未触发反抽警报，开香槟（其余待核）, 温转热"},
            "温转热",
            id="legacy-mixed",
        ),
        pytest.param(
            {"signal": "温转热、未触发开香槟，上天台（其余待核）"},
            "温转热",
            id="legacy-coverage-after-inline-negation",
        ),
        pytest.param(
            {"signal": "已确认：温转热、上天台（其余待核）,热转沸。寒转冻\n反抽警报"},
            "温转热，上天台，热转沸，寒转冻，反抽警报",
            id="legacy-affirmative-coverage",
        ),
        pytest.param(
            {"signal": "未触发：温转热、反抽警报；寒转凉、上天台 (其余待核)"},
            "寒转凉，上天台",
            id="legacy-negated-list",
        ),
        pytest.param(
            {"signal": "未触发开香槟、上天台"},
            "无",
            id="legacy-unpunctuated-negation",
        ),
        pytest.param(
            {"signal": "疑似开香槟，上天台；已确认：反抽警报"},
            "反抽警报",
            id="legacy-unpunctuated-tentative",
        ),
        pytest.param(
            {"signal": "温转热、未触发开香槟，上天台；寒转冻、热转沸"},
            "温转热，寒转冻，热转沸",
            id="legacy-ambiguous-tail",
        ),
        pytest.param(
            {"signal": "未触发开香槟、上天台（其余待核）"},
            "无",
            id="legacy-coverage-inside-negation",
        ),
        pytest.param(
            {"signal": "温转热，未触发开香槟，上天台（其余待核）"},
            "温转热",
            id="legacy-coverage-after-negated-group",
        ),
        pytest.param(
            {
                "signal": "已确认：热转沸、沸中创历史新高；"
                "未触发：开香槟、反抽警报；寒转冻"
            },
            "热转沸，沸中创历史新高，寒转冻",
            id="legacy-discipline-names",
        ),
        pytest.param(
            {"signal": "未触发、查不到、UNKNOWN、待核、无信号、普通标签"},
            "无",
            id="legacy-no-confirmed-event",
        ),
        pytest.param(
            {"lookup": "miss", "signal": "开香槟", "reason": "完整查询无精确匹配。"},
            "无",
            id="lookup-miss",
        ),
        pytest.param(
            {
                "lookup": "pending",
                "signal_events": ["上天台"],
                "reason": "当前查询只收到第一页。",
            },
            "无",
            id="lookup-pending",
        ),
    ],
)
def test_special_signal_display(tmp_path, fields, expected):
    asset = {"code": "TEST-A", "name": "合成标的", **fields}
    html = render(
        tmp_path,
        {
            "date": "2040-02-29",
            "long": [{"seat": 1, "name": "合成类", "direct": [asset]}],
        },
        "special-signal",
    )
    assert re.findall(r'<dd class="reader-event">(.*?)</dd>', html) == [expected]
    if "reason" in fields:
        assert fields["reason"] not in html


@pytest.mark.parametrize(
    ("local_strength", "expected"),
    [
        pytest.param(0, "0 / 100", id="zero"),
        pytest.param(6.25, "6.25 / 100", id="number"),
        pytest.param("6.250", "6.250 / 100", id="source-precision"),
        pytest.param(None, "待核", id="missing"),
    ],
)
def test_btc_observation_strength(tmp_path, local_strength, expected):
    html = render(
        tmp_path,
        {
            "date": "2040-02-29",
            "long": [
                {
                    "seat": 2,
                    "name": "比特币",
                    "board_strength": "93",
                    "direct": [
                        {
                            "code": "BTC",
                            "name": "比特币现货",
                            "trend": "热",
                            "signal_events": ["开香槟"],
                            "local_strength": local_strength,
                            "strength": "87 / 100",
                        }
                    ],
                }
            ],
        },
        "btc-observation",
    )
    assert '<span class="number">02</span>' in html
    assert '<span class="number">93</span>' in html
    assert re.findall(r"<dt>同品种强度</dt><dd>(.*?)</dd>", html) == [expected]
    assert re.findall(r"<dt>全局强度</dt><dd>(.*?)</dd>", html) == ["87 / 100"]


def test_excludes_example_and_private_data(tmp_path):
    zero = render(tmp_path, {"date": "2042-06-07"}, "zero")
    assert shell_digest(zero) == APPROVED_SHELL
    assert_formal_records(zero)
    assert '<time datetime="2042-06-07">' in zero
    assert zero.count("暂无已核实的大类席位。") == 2
    assert not re.search(
        r"<details\b|<li\b|<article\b|<script\b|界面样稿|示例数据", zero
    )
    assert not re.search(r"<template\b|\$\{[a-z_]+}", zero)

    raw_script = "<script>alert(1)</script>"
    private = "TEST-ONLY-PRIVATE-PAYLOAD"
    result = render(
        tmp_path,
        {
            "date": "2042-06-07",
            "board_date": "2042-06-05",
            "board_version": '<img src="https://example.invalid/">',
            "live": private,
            "simulation": private,
            "kelly": private,
            "account": private,
            "billing": private,
            "appendix": private,
            "long": [
                {
                    "seat": 1,
                    "name": "甲 & 乙",
                    "code": '<"group">',
                    "direct": [
                        {
                            "code": "TEST-A",
                            "name": raw_script,
                            "trend": "热",
                            "signal": "UNKNOWN",
                            "strength": "",
                            "reason": '保留 "理由" & 文本。',
                            "evidence": private,
                        }
                    ],
                    "related": [
                        {
                            "code": "TEST-B",
                            "name": "完整查询",
                            "lookup": "miss",
                            "trend": "不适用行情",
                            "strength": "不适用强度",
                            "reason": "已核对合成查询 & 全部结果，无精确匹配。",
                        },
                        {
                            "code": "TEST-C",
                            "name": "查询未完成",
                            "lookup": "pending",
                            "signal": "不适用信号",
                            "reason": '只收到合成查询第一页，后续页为 "<待核>"。',
                        },
                        {"code": "TEST-D", "name": "合成无匹配", "lookup": "miss"},
                        {"code": "TEST-E", "name": "合成查询失败", "lookup": "pending"},
                    ],
                }
            ],
        },
        "private",
    )
    assert not re.search(
        r"<script\b|<img\b|position-head\"|<template\b", result
    )
    assert private not in result
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in result
    assert "甲 &amp; 乙" in result
    assert "&lt;&quot;group&quot;&gt;" in result
    assert "保留 &quot;理由&quot; &amp; 文本。" not in result
    assert "https://example.invalid/" not in result
    assert_formal_records(result)
    cards = re.findall(r'<li class="asset reader-card">.*?</li>', result, re.S)
    assert len(cards) == 5
    metric_values = r"<dd(?: class=\"reader-event\")?>(.*?)</dd>"
    assert re.findall(metric_values, cards[0]) == ["热", "无", "待核", "待核"]
    lookups = [
        ("查不到", "已核对合成查询 &amp; 全部结果，无精确匹配。"),
        ("待核", "只收到合成查询第一页，后续页为 &quot;&lt;待核&gt;&quot;。"),
        ("查不到", "查不到"),
        ("待核", "待核"),
    ]
    for card, (status, reason) in zip(cards[1:], lookups, strict=True):
        assert re.findall(metric_values, card) == [status, "无", status, status]
        assert 'class="reader-reason"' not in card
        assert "不适用" not in card
    assert all("查不到" not in card for card in (cards[2], cards[4]))

    output = tmp_path / "zero.html"
    command = [
        sys.executable,
        str(RENDERER),
        str(tmp_path / "private.json"),
        str(output),
    ]
    duplicate = subprocess.run(command, capture_output=True, text=True, timeout=10)
    assert duplicate.returncode != 0
    assert output.read_text(encoding="utf-8") == zero
    assert output.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    ("direction", "seats"),
    [
        pytest.param("short", [17], id="global-rank-17"),
        pytest.param("short", [18], id="global-rank-18"),
        pytest.param("long", [1, 1], id="duplicate-seat"),
        pytest.param("short", [True], id="non-integer-seat"),
    ],
)
def test_rejects_invalid_direction_seats(tmp_path, direction, seats):
    other_direction = "long" if direction == "short" else "short"
    report = {
        "date": "2040-02-29",
        direction: [
            {"name": f"合成分类 {index}", "seat": seat}
            for index, seat in enumerate(seats)
        ],
        other_direction: [{"name": "合成分类", "seat": 1}],
    }
    input_file = tmp_path / "invalid-seats.json"
    output_file = tmp_path / "candidate.html"
    input_file.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(RENDERER), str(input_file), str(output_file)],
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode != 0
    assert "seat" in result.stderr
    assert not output_file.exists()


@pytest.mark.parametrize("direction", ["long", "short"])
def test_direct_watch_entries(tmp_path, direction):
    # Hand-worked orders: all five qualify, including the equal-strength B/C.
    codes = (
        ["B", "C", "E", "A", "D"]
        if direction == "long"
        else ["D", "A", "E", "B", "C"]
    )
    strengths = {"A": 60, "B": 90, "C": 90, "D": 30, "E": 75}
    cards = [
        {
            "code": code,
            "name": f"合成标的 {code}",
            "trend": "热" if direction == "long" else "寒",
            "signal_events": ["温转热" if direction == "long" else "凉转寒"],
            "strength": f"{strengths[code]} / 100",
            "direct_verified": True,
            "watch_eligible": True,
        }
        for code in codes
    ]
    html = render_verified_watch(
        tmp_path,
        {
            "date": "2040-02-29",
            direction: [{"seat": 1, "name": "合成类", "direct": cards}],
        },
        f"direct-watch-{direction}",
    )
    rendered = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
    assert len(rendered) == 5
    assert re.findall(r'<h4 class="reader-name">(\w+) <span>', html) == codes
    for card in rendered:
        assert '<span class="reader-marker">直属</span>' in card
        assert '<span class="reader-marker">应建观察仓</span>' in card
    assert_formal_records(html)


def test_direct_watch_markers_require_evidence(tmp_path):
    assets = [
        {"code": "OLD", "name": "旧投影", "signal": "温转热"},
        {
            "code": "Z", "name": "仅警报",
            "signal_events": ["反抽警报"], "direct_verified": True,
        },
        {
            "code": "Y", "name": "日期待核",
            "direct_verified": True, "watch_eligible": False,
        },
        {
            "code": "STR", "name": "文本不是核实值",
            "direct_verified": "true", "watch_eligible": "true",
        },
        {
            "code": "MISS", "name": "完整无匹配",
            "lookup": "miss", "direct_verified": True,
        },
        {
            "code": "PENDING", "name": "分页待核",
            "lookup": "pending", "direct_verified": True,
        },
        {
            "code": "F", "name": "仅缺强度", "trend": "热",
            "signal_events": ["温转热"], "direct_verified": True,
            "watch_eligible": True,
        },
    ]
    html = render_verified_watch(
        tmp_path,
        {
            "date": "2040-02-29",
            "long": [{
                "seat": 1, "name": "合成类", "direct": assets,
                "related": [{
                    "code": "X", "name": "关联 ETF",
                    "signal_events": ["温转热"], "strength": "99 / 100",
                }],
            }],
        },
        "evidence-markers",
    )
    cards = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
    assert len(cards) == 8
    cards_by_code = {re.search(r'<h4 class="reader-name">(\w+) <span>', card)[1]: card
                     for card in cards}
    assert 'reader-marker' not in cards_by_code["OLD"]
    assert 'reader-marker' not in cards_by_code["STR"]
    for code in ("Z", "Y", "MISS", "PENDING"):
        assert '<span class="reader-marker">直属</span>' in cards_by_code[code]
        assert '应建观察仓' not in cards_by_code[code]
    assert 'reader-marker' not in cards_by_code["X"]
    assert '<span class="reader-marker">直属</span>' in cards_by_code["F"]
    assert '<span class="reader-marker">应建观察仓</span>' in cards_by_code["F"]
    assert '<dt>全局强度</dt><dd>待核</dd>' in cards_by_code["F"]
    assert '<dt>当前趋势</dt><dd>查不到</dd>' in cards_by_code["MISS"]
    assert '<dt>当前趋势</dt><dd>待核</dd>' in cards_by_code["PENDING"]


def test_direct_partial_coverage_with_verified_cards(tmp_path):
    direct = {
        "code": "A",
        "name": "已核实标的",
        "direct_verified": True,
        "watch_eligible": True,
        "trend": "热",
        "signal_events": ["温转热"],
    }
    related = {"code": "X", "name": "关联标的"}
    public_note = "部分直属成员已核实，后续页 <待核> & 尚未确认。"
    escaped_note = "部分直属成员已核实，后续页 &lt;待核&gt; &amp; 尚未确认。"
    group = {
        "seat": 1,
        "name": "部分覆盖类",
        "direct": [direct],
        "direct_partial_note": public_note,
        "direct_note": "LEGACY-DIRECT-EMPTY-ONLY",
        "related": [related],
        "related_note": "LEGACY-RELATED-EMPTY-ONLY",
        "coverage_evidence": "PRIVATE-COVERAGE-DETAILS",
    }
    html = render_verified_watch(
        tmp_path,
        {
            "date": "2040-02-29",
            "long": [group, {"seat": 2, "name": "空列表类"}],
        },
        "partial-direct",
    )
    rows = re.findall(r"<details\b.*?</details>", html, re.S)
    assert len(rows) == 2
    direct_body, related_body = rows[0].split("<h3>相关的标的</h3>")
    assert '<h4 class="reader-name">A <span>' in direct_body
    assert '<span class="reader-marker">直属</span>' in direct_body
    assert '<span class="reader-marker">应建观察仓</span>' in direct_body
    note_html = f'<p class="empty-direct">{escaped_note}</p>'
    assert note_html not in related_body
    assert escaped_note not in direct_body
    assert "LEGACY-" not in html
    assert "PRIVATE-COVERAGE-DETAILS" not in html
    assert "<待核>" not in html
    assert "已核实无合格直属标的" not in rows[0]
    assert "暂无已核实的直属成员。" not in rows[0]
    assert "暂无其他有据关联的标的。" not in rows[0]
    assert "暂无已核实的直属成员。" in rows[1]
    assert "暂无其他有据关联的标的。" in rows[1]
    assert rows[0].index("部分覆盖类") < rows[0].index("reader-card")
    assert "空列表类" in rows[1]
    assert digest(stylesheet(html)) == APPROVED_CSS
    assert shell_digest(html) == APPROVED_SHELL
    assert_formal_records(html)

    # Existing empty-only fields do not become new public partial-coverage text.
    legacy = {
        key: value for key, value in group.items() if key != "direct_partial_note"
    }
    for label, fields in (
        ("legacy", legacy),
        ("blank", {**group, "direct_partial_note": ""}),
    ):
        unchanged = render_verified_watch(
            tmp_path, {"date": "2040-02-29", "long": [fields]}, label
        )
        assert "LEGACY-" not in unchanged
        row = re.search(r"<details\b.*?</details>", unchanged, re.S)[0]
        # Only the fixed empty platform block remains.
        assert row.count('class="empty-direct"') == 1
        assert "成员范围待查。" not in row
        assert "PRIVATE-COVERAGE-DETAILS" not in unchanged
        assert unchanged.count('<li class="asset reader-card">') == 2

    empty = render_verified_watch(
        tmp_path,
        {
            "date": "2040-02-29",
            "long": [{
                "seat": 1,
                "name": "已知空列表",
                "direct_note": "直属范围待核 & 未完成。",
                "related_note": "关联范围待核。",
            }],
        },
        "empty-custom-notes",
    )
    assert "直属范围待核 &amp; 未完成。" not in empty
    assert "关联范围待核。" not in empty
    assert '<li class="asset reader-card">' not in empty


def test_three_instrument_sections(tmp_path):
    # Literal independent expectations: membership wins over exact lookup;
    # a same-code instrument in another market remains a separate card.
    def asset(code, **fields):
        return {"code": code, "name": f"合成 {code}", "market": "US",
                "instrument_type": "stock", **fields}

    a = asset("A", direct_verified=True, platform_match_verified=True,
              strength="60 / 100", signal_events=["开香槟"])
    b = asset("B", platform_match_verified=True, strength="90 / 100")
    c = asset("C", platform_match_verified=True, watch_eligible=True,
              local_strength=99,
              signal_events=["温转热"])
    group = {
        "seat": 1, "name": "三栏类", "direct": [a, dict(a)],
        "searchable": [b, c, dict(a, direct_verified=False, watch_eligible=True)],
        "related": [dict(a, direct_verified=False, watch_eligible=True), b,
                    asset("A", market="HK", lookup="pending"),
                    asset("A", instrument_type="future", lookup="pending"),
                    asset("A", instrument_id="PRIVATE-ID-1", lookup="pending"),
                    asset("A", instrument_id="PRIVATE-ID-2", lookup="pending"),
                    asset("D", lookup="miss"), asset("E", lookup="pending"),
                    asset("F", platform_match_verified=True, strength="0 / 100"),
                    asset("G", platform_match_verified=True, strength="90 / 100"),
                    asset("OLD", direct_verified="true",
                          platform_match_verified="true")],
        "direct_partial_note": "范围 <待核> & 未完成。",
        "private_identity": "PRIVATE-IDENTITY",
    }
    for direction, expected in (
        ("long", ["B", "G", "F", "C"]),
        ("short", ["F", "B", "G", "C"]),
    ):
        html = render_verified_watch(tmp_path, {"date": "2040-02-29", direction: [group,
            {"seat": 2, "name": "跨类归属", "related": [a]}]}, direction)
        rows = re.findall(r"<details\b.*?</details>", html, re.S)
        first, second, third = re.split(
            r"<h3>(?:大类直属|趋势动物里面能够查到|相关的标的)</h3>", rows[0]
        )[1:]
        def codes(body):
            return re.findall(r'<h4 class="reader-name">(\w+) <span>', body)
        assert codes(first) == ["A"]
        assert codes(second) == expected
        assert codes(third) == ["A", "A", "A", "A", "D", "E", "OLD"]
        assert "PRIVATE-ID" not in html
        assert "直属</span>" in first and "应建观察仓" not in first
        assert "趋势动物可查</span>" in first
        assert second.count("趋势动物可查</span>") == 4
        assert second.count("应建观察仓</span>") == 1
        assert "直属</span>" not in second + third
        assert "趋势动物可查</span>" not in third
        assert "查不到" in third and "待核" in third
        assert "PRIVATE-IDENTITY" not in html
        assert '"market"' not in html and 'instrument_type' not in html
        assert "范围 &lt;待核&gt; &amp; 未完成。" not in third
        assert codes(rows[1]) == ["A"]  # independent class membership survives
        assert_formal_records(html)

    empty = render_verified_watch(tmp_path, {"date": "2041-01-02", "long": [
        {"seat": 1, "name": "空类"}]}, "three-empty")
    assert re.findall(r"<h3>(.*?)</h3>", empty) == [
        "大类直属", "趋势动物里面能够查到", "相关的标的"]
    empty_row = re.search(r"<details\b.*?</details>", empty, re.S)[0]
    assert empty_row.count('class="empty-direct"') == 3
    assert "成员范围待查。" not in empty_row

    legacy = render_verified_watch(tmp_path, {"date": "2041-01-02", "long": [{
        "seat": 1, "name": "旧输入", "direct": [
            {"code": "OLD", "name": "未核实直属位置"}],
        "related": [dict(b)], "direct_note": "PRIVATE-OLD-EMPTY-NOTE",
        "related_note": "PRIVATE-OLD-RELATED-NOTE"}]}, "legacy-three")
    assert "PRIVATE-OLD" not in legacy
    legacy_row = re.search(r"<details\b.*?</details>", legacy, re.S)[0]
    first, second, third = re.split(
        r"<h3>(?:大类直属|趋势动物里面能够查到|相关的标的)</h3>", legacy_row
    )[1:]
    assert 'reader-card' not in first
    assert codes(second) == ["B"] and codes(third) == ["OLD"]
    assert 'reader-marker' not in third


def test_direct_once_with_mixed_identity_evidence(tmp_path):
    def asset(code="A", **fields):
        return {"code": code, "name": "同一标的", "market": "US",
                "instrument_type": "ETF", **fields}

    for label, identifier in (("text", "1"), ("integer", 1), ("zero", 0)):
        direct = asset(instrument_id=identifier, direct_verified=True)
        searchable = asset(platform_match_verified=True, watch_eligible=True)
        html = render(tmp_path, {"date": "2040-01-01", "long": [{
            "seat": 1, "name": "混合身份证据", "direct": [direct],
            "searchable": [searchable],
            "related": [asset(instrument_id=str(identifier)),
                        asset(instrument_id=identifier)]}]}, label)
        row = re.search(r"<details\b.*?</details>", html, re.S)[0]
        first, second, third = re.split(
            r"<h3>(?:大类直属|趋势动物里面能够查到|相关的标的)</h3>", row
        )[1:]
        assert row.count('class="asset reader-card"') == 1
        assert 'class="asset reader-card"' in first
        assert 'class="asset reader-card"' not in second + third
        assert '应建观察仓' not in first  # never copied from a lower alias
        assert 'instrument_id' not in html

    # Contradictory IDs make the code-only row ambiguous. No guesses based on
    # a shared name/symbol; differences of market, product and currency survive.
    html = render(tmp_path, {"date": "2040-01-01", "long": [{
        "seat": 1, "name": "身份边界", "direct": [
            asset(instrument_id="1", direct_verified=True)],
        "searchable": [asset(platform_match_verified=True)],
        "related": [asset(instrument_id="2"), asset(market="HK"),
                    asset(instrument_type="future"), asset(currency="EUR"),
                    asset(currency="USD"), {"code": "A", "name": "同一标的"}]
    }]}, "ambiguous-identities")
    cards = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
    assert len(cards) == 8
    assert html.count('class="reader-marker">直属</span>') == 1
    assert html.count('class="reader-marker">趋势动物可查</span>') == 1
    assert 'instrument_id' not in html and 'currency' not in html


def test_group_coverage_after_three_without_direct(tmp_path):
    public_note = "直属成员第二页 <待核> & 范围未完成。"
    escaped = "直属成员第二页 &lt;待核&gt; &amp; 范围未完成。"
    for label, cards in (("searchable", [{"code": "A", "name": "可查标的",
                                          "platform_match_verified": True}]),
                         ("all-empty", [])):
        html = render(tmp_path, {"date": "2040-01-01", "long": [{
            "seat": 1, "name": "未取得直属成员", "searchable": cards,
            "coverage_note": public_note,
            "direct_partial_note": "LEGACY-NOTE-NOT-AN-ADDITIONAL-NOTE",
            "coverage_evidence": "PRIVATE-COVERAGE-ID"}]}, label)
        row = re.search(r"<details\b.*?</details>", html, re.S)[0]
        assert re.findall(r"<h3>(.*?)</h3>", row) == [
            "大类直属", "趋势动物里面能够查到", "相关的标的"]
        assert escaped not in row
        assert 'LEGACY-NOTE' not in row and 'PRIVATE-COVERAGE' not in html
        assert '<待核>' not in html
        assert "暂无已核实的直属成员。" in row
        assert_formal_records(html)


@pytest.mark.parametrize("case", [
    "matched-alias", "pending-preferred", "pending-and-hit-on-one-row",
    "miss-versus-hit", "conflicting-flags", "different-date", "different-version",
    "scope-missing", "different-identity",
])
def test_direct_card_preserves_verified_lookup_fact(tmp_path, case):
    base = {"code": "A", "name": "合成同一标的", "market": "US",
            "instrument_type": "ETF", "instrument_id": "1",
            "lookup_scope": "2040-01-01/v1"}
    direct = {**base, "direct_verified": True}
    alias = {**base, "platform_match_verified": True,
             "trend": "LOSING-QUOTE", "strength": "99 / 100",
             "signal_events": ["开香槟"], "watch_eligible": True}
    aliases = [alias]
    if case in ("different-date", "different-version", "scope-missing"):
        # Scope conflicts require actual identity-query outcomes on both rows;
        # ordinary price/event records do not dispute a verified lookup.
        direct["lookup"] = "pending"
    if case in ("pending-preferred", "pending-and-hit-on-one-row"):
        direct.update(lookup="pending", trend="MASKED-QUOTE",
                      strength="88 / 100", local_strength=77,
                      signal_events=["反抽警报"], watch_eligible=True,
                      reason="OLD-PENDING-LOOKUP")
    if case == "pending-and-hit-on-one-row":
        direct["platform_match_verified"] = True
        aliases = []
    elif case == "miss-versus-hit":
        direct.update(lookup="miss", trend="MASKED-QUOTE", strength="88 / 100",
                      signal_events=["反抽警报"], watch_eligible=True)
    elif case == "conflicting-flags":
        direct.update(lookup="miss", platform_match_verified=True)
        aliases = []
    elif case == "different-date":
        alias["lookup_scope"] = "2039-12-31/v1"
    elif case == "different-version":
        alias["lookup_scope"] = "2040-01-01/v2"
    elif case == "scope-missing":
        del alias["lookup_scope"]
    elif case == "different-identity":
        alias["instrument_id"] = "2"
    html = render(tmp_path, {"date": "2040-01-01", "long": [{
        "seat": 1, "name": "核实归并", "direct": [direct],
        "searchable": aliases}]}, case)
    row = re.search(r"<details\b.*?</details>", html, re.S)[0]
    first, second, third = re.split(
        r"<h3>(?:大类直属|趋势动物里面能够查到|相关的标的)</h3>", row
    )[1:]
    assert first.count('class="asset reader-card"') == 1
    assert 'class="asset reader-card"' not in third
    assert 'class="reader-marker">直属</span>' in first
    compatible = case in ("matched-alias", "pending-preferred",
                          "pending-and-hit-on-one-row")
    assert ('class="reader-marker">趋势动物可查</span>' in first) is compatible
    assert row.count('class="asset reader-card"') == (
        2 if case == "different-identity" else 1)
    if case != "different-identity":
        assert 'class="asset reader-card"' not in second
    assert '应建观察仓' not in first
    assert 'LOSING-QUOTE' not in first and 'MASKED-QUOTE' not in first
    assert '99 / 100' not in first and '88 / 100' not in first
    assert '77 / 100' not in first
    assert '<dd class="reader-event">无</dd>' in first
    assert '<dt>当前趋势</dt><dd>待核</dd>' in first
    assert '<dt>全局强度</dt><dd>待核</dd>' in first
    assert '<dt>同品种强度</dt><dd>待核</dd>' in first
    assert 'OLD-PENDING-LOOKUP' not in first
    assert '查不到' not in first  # conflict is uncertain; positive is known found
    assert 'lookup_scope' not in html and '2040-01-01/v1' not in html


def test_non_direct_lookup_conflict_stays_related(tmp_path):
    base = {"code": "Q", "name": "合成关联", "market": "US",
            "instrument_type": "ETF", "instrument_id": "12",
            "lookup_scope": "2040-01-01/v1"}
    html = render(tmp_path, {"date": "2040-01-01", "long": [{
        "seat": 1, "name": "匹配冲突", "searchable": [{
            **base, "platform_match_verified": True,
            "trend": "MASKED-QUOTE", "strength": "99 / 100",
            "signal_events": ["开香槟"], "watch_eligible": True}],
        "related": [{**base, "lookup": "miss"}]}]}, "conflict-placement")
    row = re.search(r"<details\b.*?</details>", html, re.S)[0]
    first, second, third = re.split(
        r"<h3>(?:大类直属|趋势动物里面能够查到|相关的标的)</h3>", row
    )[1:]
    assert row.count('class="asset reader-card"') == 1
    assert 'class="asset reader-card"' not in first + second
    assert 'class="asset reader-card"' in third
    assert '<dt>当前趋势</dt><dd>待核</dd>' in third
    assert '<dt>全局强度</dt><dd>待核</dd>' in third
    assert '<dt>同品种强度</dt><dd>待核</dd>' in third
    assert '<dd class="reader-event">无</dd>' in third
    assert '趋势动物可查</span>' not in row and '应建观察仓' not in row
    assert '直属</span>' not in row and 'MASKED-QUOTE' not in row
    assert '99 / 100' not in row and '查不到' not in row
    assert 'lookup_scope' not in html


def test_same_scope_negative_lookup_survives_dedup(tmp_path):
    base = {"code": "MISS", "name": "合成阴性", "market": "US",
            "instrument_type": "ETF", "instrument_id": "negative-id",
            "lookup_scope": "2040-01-01/v1"}
    for placement in ("direct", "related"):
        for reverse in (False, True):
            pending = {**base, "lookup": "pending", "trend": "STALE-QUOTE",
                       "strength": 88, "local_strength": 77,
                       "signal_events": ["开香槟"], "watch_eligible": True,
                       "reason": "STALE-PENDING-REASON"}
            negative = {**base, "lookup": "miss", "reason": "LOSING-REASON"}
            group = {"seat": 1, "name": "阴性查询"}
            if placement == "direct":
                pending["direct_verified"] = True
                group["direct" if not reverse else "related"] = [pending]
                group["related" if not reverse else "direct"] = [negative]
            else:
                group["related"] = ([negative, pending] if reverse
                                    else [pending, negative])
            html = render(tmp_path, {"date": "2040-01-01", "long": [group]},
                          f"negative-{placement}-{reverse}")
            row = re.search(r"<details\b.*?</details>", html, re.S)[0]
            sections = re.split(
                r"<h3>(?:大类直属|趋势动物里面能够查到|相关的标的)</h3>", row
            )[1:]
            assert row.count('class="asset reader-card"') == 1
            assert 'class="asset reader-card"' in sections[
                0 if placement == "direct" else 2]
            for label in ("当前趋势", "全局强度", "同品种强度"):
                assert f"<dt>{label}</dt><dd>查不到</dd>" in row
            assert '<dd class="reader-event">无</dd>' in row
            for hidden in ("STALE-QUOTE", "88 / 100", "77 / 100", "开香槟",
                           "应建观察仓", "趋势动物可查</span>",
                           "STALE-PENDING-REASON", "lookup_scope"):
                assert hidden not in row
            if placement == "direct" or not reverse:
                assert "LOSING-REASON" not in row

    # Absent/partial scopes cannot promote another row's negative. An ordinary
    # quote/watch winner is not a pending query and keeps its independent facts.
    for case in ("no-scopes", "partial-scope", "quote-winner"):
        winner = {**base, "direct_verified": True, "lookup": "pending"}
        negative = {**base, "lookup": "miss"}
        if case == "no-scopes":
            winner.pop("lookup_scope")
            negative.pop("lookup_scope")
        elif case == "partial-scope":
            negative.pop("lookup_scope")
        else:
            winner.pop("lookup")
            winner.update(trend="热", strength=65, local_strength=45,
                          signal_events=["温转热"], watch_eligible=True)
        html = render_verified_watch(tmp_path, {
            "date": "2040-01-01", "long": [{
                "seat": 1, "name": "查询边界", "direct": [winner],
                "related": [negative]}]}, "negative-" + case)
        assert html.count('class="asset reader-card"') == 1
        assert "查不到" not in html
        if case == "quote-winner":
            assert '<dt>当前趋势</dt><dd>热</dd>' in html
            assert '<dt>全局强度</dt><dd>65 / 100</dd>' in html
            assert '<dt>同品种强度</dt><dd>45 / 100</dd>' in html
            assert '<dd class="reader-event">温转热</dd>' in html
            assert '应建观察仓</span>' in html
        else:
            for label in ("当前趋势", "全局强度", "同品种强度"):
                assert f"<dt>{label}</dt><dd>待核</dd>" in html
            assert '应建观察仓</span>' not in html


def test_negative_lookup_with_changed_scope_is_pending(tmp_path):
    base = {"code": "A", "name": "合成直属", "market": "US",
            "instrument_type": "ETF", "instrument_id": "1"}
    for label, alias_scope, expected in (
        ("changed", "2039-12-31/fixture-v2", "待核"),
        ("same", "2039-12-31/fixture-v1", "查不到"),
    ):
        html = render_verified_watch(tmp_path, {"date": "2040-01-01", "long": [{
            "seat": 1, "name": "查询版本核对", "direct": [{
                **base, "direct_verified": True, "lookup": "miss",
                "lookup_scope": "2039-12-31/fixture-v1", "trend": "MASKED-QUOTE",
                "strength": "88 / 100", "signal_events": ["开香槟"],
                "watch_eligible": True}], "related": [{
                    **base, "lookup": "pending", "lookup_scope": alias_scope,
                    "platform_match_verified": False}]}]}, label)
        row = re.search(r"<details\b.*?</details>", html, re.S)[0]
        first, second, third = re.split(
            r"<h3>(?:大类直属|趋势动物里面能够查到|相关的标的)</h3>", row
        )[1:]
        assert row.count('class="asset reader-card"') == 1
        assert 'class="asset reader-card"' in first
        assert 'class="asset reader-card"' not in second + third
        assert f'<dt>当前趋势</dt><dd>{expected}</dd>' in first
        assert f'<dt>全局强度</dt><dd>{expected}</dd>' in first
        assert f'<dt>同品种强度</dt><dd>{expected}</dd>' in first
        assert '<dd class="reader-event">待查</dd>' in first
        assert '直属</span>' in first and '趋势动物可查</span>' not in row
        assert '应建观察仓' not in row and 'MASKED-QUOTE' not in row
        assert '88 / 100' not in row and 'lookup_scope' not in html
        if label == "changed":
            assert '查不到' not in first

    # A price/event row is not an identity-query outcome. Its scope does not
    # dispute a separate verified match or mask the preferred current facts.
    for label, quote_scope in (("quote-other-scope", "2040-01-01/v2"),
                               ("quote-no-scope", None)):
        direct = {**base, "direct_verified": True, "trend": "热",
                  "strength": "65 / 100", "signal_events": ["温转热"],
                  "watch_eligible": True}
        if quote_scope is not None:
            direct["lookup_scope"] = quote_scope
        html = render_verified_watch(tmp_path, {"date": "2040-01-01", "long": [{
            "seat": 1, "name": "行情独立", "direct": [direct],
            "related": [{**base, "platform_match_verified": True,
                         "lookup_scope": "2040-01-01/v1"}]}]}, label)
        assert html.count('class="asset reader-card"') == 1
        assert '<dt>当前趋势</dt><dd>热</dd>' in html
        assert '<dt>全局强度</dt><dd>65 / 100</dd>' in html
        assert '<dd class="reader-event">温转热</dd>' in html
        assert '应建观察仓</span>' in html and '趋势动物可查</span>' in html


def test_dual_strength_values(tmp_path):
    # Literal source values intentionally differ; a peer value cannot fill G.
    cases = [
        ({"strength": "20.500 / 100", "local_strength": "90.250"},
         "20.500 / 100", "90.250 / 100", []),
        ({"strength": 0, "local_strength": 0}, "0 / 100", "0 / 100", []),
        ({"strength": "同品种 43.00 / 100"}, "待核", "43.00 / 100",
         ["全局强度字段缺失或无效。"]),
        ({"strength": "80 / 100", "local_strength": None,
          "local_strength_reason": "同品种字段本版未提供。"},
         "80 / 100", "待核", ["同品种字段本版未提供。"]),
        ({"local_strength": "10.0", "strength_reason": "全局字段尚未获准补取。"},
         "待核", "10.0 / 100", ["全局字段尚未获准补取。"]),
        ({}, "待核", "待核",
         ["全局强度字段缺失或无效。", "同品种强度字段缺失或无效。"]),
        ({"strength": "25 / 100"}, "25 / 100", "待核",
         ["同品种强度字段缺失或无效。"]),
    ]
    for index, (fields, global_value, local_value, reasons) in enumerate(cases):
        html = render(tmp_path, {"date": "2040-01-01", "long": [{
            "seat": 1, "name": "固定合成类", "searchable": [{
                "code": "FIXTURE", "name": "固定合成标的",
                "platform_match_verified": True, **fields,
            }],
        }]}, f"dual-values-{index}")
        assert re.findall(r"<dt>全局强度</dt><dd>(.*?)</dd>", html) == [global_value]
        assert re.findall(r"<dt>同品种强度</dt><dd>(.*?)</dd>", html) == [local_value]
        for reason in reasons:
            assert reason not in html
        assert "同品种 43.00" not in html


def test_dual_strength_order(tmp_path):
    # Hand-worked G order: 0 < 20 = 20 < 80; missing follows every number.
    for direction, expected in (
        ("long", ["B", "A", "D", "Z", "C"]),
        ("short", ["Z", "A", "D", "B", "C"]),
    ):
        for swapped in (False, True):
            groups = []
            assets = []
            for section, flags in (
                ("DIRECT", {"direct_verified": True}),
                ("MATCH", {"platform_match_verified": True}),
                ("RELATED", {}),
            ):
                for code, g, local in (
                    ("A", 20, 90), ("B", 80, 10), ("C", None, 100),
                    ("D", 20, 5), ("Z", 0, 99),
                ):
                    assets.append({"code": f"{section}-{code}", "name": "合成",
                                   "strength": g,
                                   "local_strength": 100-local if swapped else local,
                                   **flags})
            groups.append({"seat": 1, "name": "合成排序类", "related": assets})
            html = render(tmp_path, {"date": "2040-01-01", direction: groups},
                          f"order-{direction}-{swapped}")
            assert re.findall(r'<h4 class="reader-name">(\S+)', html) == [
                f"{section}-{code}" for section in ("DIRECT", "MATCH", "RELATED")
                for code in expected
            ]


def test_lookup_cannot_expose_dual_strength(tmp_path):
    base = {"code": "FIXTURE", "name": "合成身份", "instrument_id": "id-1",
            "market": "US", "instrument_type": "ETF"}
    stale = {"trend": "STALE-TREND", "strength": "88.123 / 100",
             "local_strength": "77.456", "signal_events": ["开香槟"],
             "watch_eligible": True, "strength_reason": "STALE-G-REASON",
             "local_strength_reason": "STALE-L-REASON"}
    for case in ("miss", "pending", "conflict", "version", "resolved-identity"):
        direct = {**base, **stale, "direct_verified": True,
                  "lookup": "pending" if case == "resolved-identity" else "miss",
                  "lookup_scope": "2040-01-01/v1"}
        aliases = []
        if case == "pending":
            direct["lookup"] = "pending"
        if case in ("conflict", "version", "resolved-identity"):
            aliases = [{**base, **stale, "platform_match_verified": True,
                        "lookup_scope": "2040-01-01/v2" if case == "version"
                        else "2040-01-01/v1"}]
        html = render(tmp_path, {"date": "2040-01-01", "long": [{
            "seat": 1, "name": "合成类", "direct": [direct], "searchable": aliases,
        }]}, f"masked-{case}")
        cards = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
        assert len(cards) == 1
        row = cards[0]
        status = "查不到" if case == "miss" else "待核"
        assert f"<dt>全局强度</dt><dd>{status}</dd>" in row
        assert f"<dt>同品种强度</dt><dd>{status}</dd>" in row
        assert '<dd class="reader-event">无</dd>' in row
        for hidden in ("STALE", "88.123", "77.456", "开香槟", "应建观察仓"):
            assert hidden not in row
        assert "直属" in row
        assert ("趋势动物可查" in row) == (case == "resolved-identity")


def test_verified_dual_strength_survives_dedup(tmp_path):
    # Split facts enter the real CLI, not a manually consolidated test card.
    scope = {"data_date": "2040-01-01", "version": "v1"}
    proof = {**scope, "state": "verified"}
    base = {"code": "A", "name": "合成直属", "market": "US",
            "instrument_type": "ETF", "instrument_id": "id-A"}
    cases = [
        ("split", {}, {}, "80 / 100", "20 / 100"),
        ("no-opt-in", {"strength_scope": None}, {}, "待核", "待核"),
        ("unverified", {}, {"strength_evidence": {}}, "待核", "待核"),
        ("no-match-proof", {}, {"platform_match_verified": False}, "待核", "待核"),
        ("idless-alias", {}, {"instrument_id": None}, "待核", "待核"),
        ("unresolved-field", {}, {"strength_evidence": {
            "strength": {**proof, "state": "pending"},
            "local_strength": proof}}, "待核", "20 / 100"),
        ("alias-disagreement", {}, {}, "待核", "20 / 100"),
        ("foreign-market", {}, {"market": "HK"}, "待核", "待核"),
        ("foreign-id", {}, {"instrument_id": "id-B"}, "待核", "待核"),
        ("foreign-type", {}, {"instrument_type": "stock"}, "待核", "待核"),
        ("foreign-date", {}, {"strength_evidence": {
            "strength": {**proof, "data_date": "2039-12-31"},
            "local_strength": proof}}, "待核", "20 / 100"),
        ("foreign-version", {}, {"strength_evidence": {
            "strength": {**proof, "version": "v2"},
            "local_strength": proof}}, "待核", "20 / 100"),
        ("withdrawn", {"strength": None}, {}, "待核", "20 / 100"),
        ("pending-preferred", {"lookup": "pending"}, {}, "待核", "待核"),
        ("pending-alias", {}, {"lookup": "pending"}, "待核", "待核"),
        ("miss", {"lookup": "miss"}, {}, "待核", "待核"),
        ("conflict", {"strength": "70 / 100"}, {}, "待核", "20 / 100"),
        ("preferred-kept", {"strength": "70 / 100"},
         {"strength": None, "strength_evidence": {"local_strength": proof}},
         "70 / 100", "20 / 100"),
        ("withdrawal-proof", {"strength": "80 / 100"},
         {"strength_evidence": {"strength": {**proof, "state": "withdrawn"},
                                "local_strength": proof}}, "待核", "20 / 100"),
        ("stale-preferred", {"strength": "80 / 100", "strength_evidence": {
            "strength": {**proof, "data_date": "2039-12-31"}}},
         {}, "待核", "20 / 100"),
    ]
    for case, preferred_fields, alias_fields, global_value, local_value in cases:
        direct = {**base, "direct_verified": True, "strength_scope": scope,
                  **preferred_fields}
        quote = {**base, "platform_match_verified": True, "strength": "80 / 100",
                 "local_strength": "20", "strength_evidence": {
                     "strength": proof, "local_strength": proof},
                 "trend": "ALIEN-TREND", "signal_events": ["开香槟"],
                 "watch_eligible": True, "reason": "ALIEN-REASON", **alias_fields}
        # Reversing duplicate sources must not choose an arbitrary value.
        aliases = [quote]
        if case == "split":
            quote = {**quote, "strength_evidence": {"strength": proof}}
            aliases = [quote, {**quote, "strength_evidence": {
                "local_strength": proof}}]
        if case == "alias-disagreement":
            aliases = [quote, {**quote, "strength": "81 / 100"}]
        for reverse in (False, True):
            html = render(tmp_path, {"date": "2040-01-02", "long": [{
                "seat": 1, "name": "合成验证组", "direct": [direct, {
                    "code": "B", "name": "固定对照", "direct_verified": True,
                    "strength": "60 / 100"}],
                "searchable": list(reversed(aliases)) if reverse else aliases,
            }]}, f"dedup-{case}-{reverse}")
            first = re.split(r"<h3>大类直属</h3>", html)[1].split(
                "<h3>趋势动物里面能够查到</h3>")[0]
            cards = re.findall(r'<li class="asset reader-card">.*?</li>', first, re.S)
            by_code = {re.search(r'<h4 class="reader-name">(\S+)', c)[1]: c
                       for c in cards}
            assert len(cards) == 2
            a = by_code["A"]
            assert f'<dt>全局强度</dt><dd>{global_value}</dd>' in a, case
            assert f'<dt>同品种强度</dt><dd>{local_value}</dd>' in a, case
            assert '<dt>当前趋势</dt><dd>待核</dd>' in a
            assert '<dd class="reader-event">无</dd>' in a
            assert all(text not in a for text in (
                "ALIEN", "开香槟", "应建观察仓", "data_date", "strength_evidence"))
            assert re.findall(r'<h4 class="reader-name">(\S+)', first) == (
                ["B", "A"] if global_value == "待核" else ["A", "B"])


def test_legacy_peer_text_allows_verified_global_strength(tmp_path):
    scope = {"data_date": "2040-01-01", "version": "v1"}
    proof = {**scope, "state": "verified"}
    withdrawal = {**scope, "state": "withdrawn"}
    base = {"code": "A", "name": "合成兼容标的", "market": "US",
            "instrument_type": "ETF", "instrument_id": "id-A"}
    for case, direct_fields, donor_fields, global_value, local_value in [
        ("legacy-preferred", {"strength": "同品种 20 / 100"}, {},
         "80 / 100", "20 / 100"),
        ("explicit-global-null", {"strength": None, "local_strength": 20}, {},
         "待核", "20 / 100"),
        ("explicit-global-invalid", {"strength": "INVALID", "local_strength": 20},
         {}, "待核", "20 / 100"),
        ("global-withdrawal", {"strength": "同品种 20 / 100",
                               "strength_evidence": {"strength": withdrawal}},
         {}, "待核", "20 / 100"),
        ("local-null", {"strength": "同品种 20 / 100", "local_strength": None},
         {}, "80 / 100", "待核"),
        ("legacy-donor", {}, {"strength": "同品种 20 / 100",
                              "strength_evidence": {
                                  "strength": proof, "local_strength": proof}},
         "80 / 100", "20 / 100"),
        ("legacy-only-donor", {}, {"strength": "同品种 20 / 100",
                                   "strength_evidence": {
                                       "strength": proof, "local_strength": proof}},
         "待核", "20 / 100"),
        ("donor-withdrawal", {"strength": "80 / 100", "local_strength": 20},
         {"strength": "同品种 20 / 100", "strength_evidence": {
             "strength": withdrawal, "local_strength": proof}},
         "待核", "20 / 100"),
        ("unsupported-legacy-donor", {"strength": "80 / 100",
                                      "local_strength": 20},
         {"strength": "同品种 90 / 100", "strength_evidence": {"strength": proof}},
         "80 / 100", "20 / 100"),
    ]:
        direct = {**base, "direct_verified": True, "strength_scope": scope,
                  **direct_fields}
        global_source = {**base, "platform_match_verified": True,
                         "strength": "80 / 100", "strength_evidence": {
                             "strength": proof}}
        donor = {**base, "platform_match_verified": True, **donor_fields}
        for reverse in (False, True):
            aliases = [donor] if case == "legacy-only-donor" else [global_source, donor]
            html = render(tmp_path, {"date": "2040-01-02", "long": [{
                "seat": 1, "name": "合成兼容组", "direct": [direct, {
                    "code": "B", "name": "对照", "direct_verified": True,
                    "strength": "60 / 100"}],
                "searchable": aliases[::-1] if reverse else aliases,
            }]}, f"legacy-proof-{case}-{reverse}")
            cards = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
            assert len(cards) == 2
            a = next(card for card in cards if 'reader-name">A ' in card)
            assert f'<dt>全局强度</dt><dd>{global_value}</dd>' in a, case
            assert f'<dt>同品种强度</dt><dd>{local_value}</dd>' in a, case
            assert re.findall(r'<h4 class="reader-name">(\S+)', html) == (
                ["B", "A"] if global_value == "待核" else ["A", "B"])
            assert '<dt>当前趋势</dt><dd>待核</dd>' in a
            assert '<dd class="reader-event">无</dd>' in a
            assert '应建观察仓' not in a
            assert '同品种 20 / 100' not in a


def mixed_report():
    return {
        "date": "2026-11-23",
        "board_date": "2026-11-22",
        "board_version": "2026-11-23/v1",
        "long": [
            {
                "seat": 1,
                "name": "合成加密",
                "board_strength": "80",
                "data_date": "2026-11-22",
                "searchable": [
                    {
                        "code": "BTC",
                        "name": "合成比特币",
                        "market": "CRYPTO",
                        "instrument_type": "spot",
                        "instrument_id": "btc",
                        "platform_match_verified": True,
                        "data_date": "2026-11-21",
                        "trend": "热",
                        "strength": "80",
                        "local_strength": "90",
                        "signal_events": [],
                        "watch_eligible": True,
                    }
                ],
            },
            {
                "seat": 2,
                "name": "合成股票",
                "board_strength": "70",
                "data_date": "2026-11-22",
                "searchable": [
                    {
                        "code": "ETF",
                        "name": "合成基金",
                        "market": "US",
                        "instrument_type": "ETF",
                        "instrument_id": "etf",
                        "platform_match_verified": True,
                        "data_date": "2026-11-20",
                        "trend": "热",
                        "strength": "60",
                        "local_strength": "50",
                        "signal_events": [],
                    }
                ],
            },
        ],
        "collection": {
            "targets": {
                "BOARD": "2026-11-22",
                "CRYPTO": "2026-11-22",
                "US": "2026-11-20",
            },
            "next_check": "2026-11-23T10:30:00+08:00",
            "worklist": [],
            "evidence": {},
        },
    }


def test_monday_mixed_data_dates_pending(tmp_path):
    html = render(tmp_path, mixed_report(), "monday")
    assert "数据收集中" in html and "数据已完备" not in html
    from test_hourly_collection import control
    _, pending = control().dated_projection(mixed_report())
    assert "BTC：目标 2026-11-22，实际 2026-11-21" in pending
    assert "2026-11-23T10:30:00+08:00" in html
    cards = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
    btc = next(c for c in cards if 'reader-name">BTC ' in c)
    etf = next(c for c in cards if 'reader-name">ETF ' in c)
    assert "行情截至 2026-11-21" in btc and "历史数据" in btc
    assert "行情截至 2026-11-20" in etf
    assert "应建观察仓" not in btc
    assert "2026-11-23/v1" not in html


def test_release_without_matching_instrument_stays_pending(tmp_path):
    report = mixed_report()
    asset = report["long"][0]["searchable"][0]
    asset["data_date"] = "2026-11-22"
    report["collection"]["releases"] = {"CRYPTO": "2026-11-22"}
    report["collection"]["evidence"] = {
        "/long/0/searchable/0/strength": {
            "state": "verified",
            "data_date": "2026-11-21",
            "version": "v1",
            "source": "fixture-old-response",
            "value": "80",
            "identity": "btc",
        }
    }
    html = render(tmp_path, report, "release-only")
    assert "数据收集中" in html and "数据已完备" not in html
    from test_hourly_collection import control
    assert (
        "BTC strength：目标 2026-11-22，实际 2026-11-21"
        in control().assess(report)["pending"]
    )
    assert "全局强度日期" not in html
    assert "应建观察仓" not in html


    for label, day in (("future-card", "2026-11-24"), ("invalid-card", "bad-date")):
        invalid = mixed_report()
        card = invalid["long"][0]["searchable"][0]
        card.update(data_date=day, trend="INVALID-DATE-QUOTE", strength="88.888",
                    local_strength="77.777", signal_events=["开香槟"])
        html = render(tmp_path, invalid, label)
        btc = next(c for c in re.findall(
            r'<li class="asset reader-card">.*?</li>', html, re.S)
                   if 'reader-name">BTC ' in c)
        assert all(hidden not in btc for hidden in (
            "INVALID-DATE-QUOTE", "88.888", "77.777", "开香槟", "应建观察仓"))


def complete_report():
    report = mixed_report()
    report["long"][0]["searchable"][0]["data_date"] = "2026-11-22"
    report["short"] = [
        {
            "seat": 1,
            "name": "合成弱类甲",
            "board_strength": "10",
            "data_date": "2026-11-22",
        },
        {
            "seat": 2,
            "name": "合成弱类乙",
            "board_strength": "20",
            "data_date": "2026-11-22",
        },
    ]
    collection = report["collection"]
    collection["verified_at"] = "2026-11-23T10:12:00+08:00"
    facts = [
        ("/board_date", "榜图", "BOARD", "board", report["board_date"]),
        ("/board_version", "榜图版次", "BOARD", "board", report["board_version"]),
    ]
    for direction in ("short", "long"):
        for i, group in enumerate(report[direction]):
            prefix = f"/{direction}/{i}"
            members = [a["instrument_id"] for a in group.get("searchable", [])]
            group["coverage"] = {"state": "complete", "instrument_ids": members}
            for field in ("board_strength", "coverage"):
                facts.append(
                    (
                        prefix + "/" + field,
                        group["name"] + " " + field,
                        "BOARD",
                        group["name"],
                        group[field],
                    )
                )
            for j, asset in enumerate(group.get("searchable", [])):
                for field in ("trend", "strength", "local_strength", "signal_events"):
                    facts.append(
                        (
                            prefix + f"/searchable/{j}/" + field,
                            asset["code"] + " " + field,
                            asset["market"],
                            asset["instrument_id"],
                            asset[field],
                        )
                    )
    for path, label, market, identity, value in facts:
        day = collection["targets"][market]
        collection["worklist"].append(
            {"path": path, "label": label, "market": market, "target_date": day}
        )
        collection["evidence"][path] = {
            "state": "verified",
            "data_date": day,
            "version": "fixture-v1",
            "market": market,
            "instrument_type": ("spot" if market == "CRYPTO" else "ETF"),
            "source": "fixture-response-" + path,
            "identity": identity,
            "value": value,
        }
    return report


def test_complete_report_shows_confirmation_time(tmp_path):
    report = complete_report()
    html = render(tmp_path, report, "complete")
    assert "数据已完备" in html and "数据收集中" not in html
    assert "2026-11-23T10:12:00+08:00" in html
    assert "行情截至 2026-11-20" in html and "行情截至 2026-11-22" in html
    assert "应建观察仓" in html
    # A proof is bound to the field, identity, date and source, independently.
    path = "/long/0/searchable/0/strength"
    for label, changes in (
        ("mixed", {"data_date": "2026-11-21"}),
        ("identity", {"identity": "other"}),
        ("value", {"value": "99"}),
        ("source", {"source": ""}),
        ("withdrawn", {"state": "withdrawn"}),
    ):
        revised = complete_report()
        revised["collection"]["evidence"][path].update(changes)
        html = render(tmp_path, revised, label)
        assert "数据收集中" in html and "数据已完备" not in html
        assert "应建观察仓" not in html


    for label in ("card-date", "foreign-market", "invalid-strength"):
        revised = complete_report()
        asset = revised["long"][0]["searchable"][0]
        if label == "card-date":
            asset["data_date"] = "2026-11-21"
        elif label == "foreign-market":
            revised["collection"]["evidence"][path]["market"] = "OTHER"
        else:
            asset["strength"] = "INVALID"
            revised["collection"]["evidence"][path]["value"] = "INVALID"
        html = render(tmp_path, revised, label)
        assert "数据收集中" in html and "数据已完备" not in html


    revised = complete_report()
    asset = revised["long"][0]["searchable"][0]
    asset.update(lookup="miss", platform_match_verified=False)
    manifest = revised["collection"]
    prefix = "/long/0/searchable/0/"
    manifest["worklist"] = [item for item in manifest["worklist"]
                            if not item["path"].startswith(prefix)]
    manifest["worklist"].append({"path": prefix + "lookup", "label": "BTC lookup",
                                 "market": "CRYPTO", "target_date": "2026-11-22"})
    manifest["evidence"][prefix + "lookup"] = {
        "state": "verified", "data_date": "2026-11-22", "version": "fixture-v1",
        "source": "fixture-full-result", "identity": "btc", "market": "CRYPTO",
        "instrument_type": "spot", "value": "miss", "full_lookup": True}
    html = render(tmp_path, revised, "verified-miss")
    assert "数据已完备" in html and "查不到" in html
    assert "应建观察仓" not in html
    manifest["evidence"][prefix + "lookup"]["full_lookup"] = False
    html = render(tmp_path, revised, "unverified-miss")
    assert "数据收集中" in html and "数据已完备" not in html
    assert "查不到" not in html and "待核" in html


def test_missing_manifest_cannot_finish(tmp_path):
    for name, manifest in (
        ("absent", None),
        ("empty", {}),
        ("bare", {"complete": True, "missing": []}),
    ):
        report = {"date": "2026-11-23"}
        if manifest is not None:
            report["collection"] = manifest
        html = render(tmp_path, report, name)
        assert "数据收集中" in html and "数据已完备" not in html
    for name in ("unresolved-extra", "duplicate", "invalid-target", "missing-item"):
        report = complete_report()
        manifest = report["collection"]
        if name == "unresolved-extra":
            manifest["worklist"].append(
                {
                    "path": "/unknown",
                    "label": "尚未核完的目录",
                    "market": "US",
                    "target_date": "2026-11-20",
                }
            )
        elif name == "duplicate":
            manifest["worklist"].append(manifest["worklist"][0])
        elif name == "invalid-target":
            manifest["worklist"][0]["target_date"] = "unknown"
        else:
            manifest["worklist"].pop()
        html = render(tmp_path, report, name)
        assert "数据收集中" in html and "数据已完备" not in html, name


@pytest.mark.parametrize(
    "cited_day", ["2026-11-19", "2026-11-24", None],
    ids=["stale", "future", "missing"],
)
def test_stale_cited_board_cannot_complete(tmp_path, cited_day):
    from test_hourly_collection import control

    report = complete_report()
    api = control()
    state = tmp_path / "control.json"
    api.initialize(state, report)
    assert api.claim_round(state, report, "2026-11-22T16:00:00+08:00")["slot"] == 0
    local, delivered = tmp_path / "local.html", tmp_path / "delivered.html"
    current_html = api.render_html(report)
    local.write_text(current_html, encoding="utf-8")
    delivered.write_text(current_html, encoding="utf-8")
    api.confirm_publication(state, report, local, delivered)
    assert api.claim_round(state, report, "2026-11-22T18:00:00+08:00") is None

    # The cited board date and its matching value agree with each other, while
    # evidence metadata still claims the target day. The citation must win.
    if cited_day is None:
        report.pop("board_date")
    else:
        report["board_date"] = cited_day
    report["collection"]["evidence"]["/board_date"]["value"] = cited_day
    html = render(tmp_path, report, "cited-board")
    assert "数据收集中" in html and "数据已完备" not in html
    assert (
        f"榜图：目标 2026-11-22，实际 {cited_day or '待核'}"
        in api.assess(report)["pending"]
    )
    assert "大类数据日期 2026-11-22" in html
    assert "2026-11-23/v1" not in html
    if cited_day:
        assert report["board_date"] == cited_day
        assert "官方榜图。" not in html
    else:
        assert "board_date" not in report
        assert "榜图：目标 2026-11-22，实际 待核" in api.assess(report)["pending"]

    round_ = api.claim_round(state, report, "2026-11-22T18:00:00+08:00")
    assert round_["markets"] == ["BOARD"]
    assert "/board_date" in round_["pending_paths"]
    assert round_["changed"] == ["/board_date"]
    # A later slot cannot replay an already claimed round, nor can publication
    # acknowledge this incomplete projection even when file bytes match it.
    assert api.claim_round(state, report, "2026-11-22T18:01:00+08:00") is None
    local.write_text(html, encoding="utf-8")
    delivered.write_text(html, encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete"):
        api.confirm_publication(state, report, local, delivered)


def test_wrong_field_date_cannot_rank_or_publish_current_value(tmp_path):
    from copy import deepcopy

    base = {
        "code": "A",
        "name": "合成甲",
        "market": "US",
        "instrument_type": "ETF",
        "instrument_id": "a",
        "data_date": "2026-11-20",
        "platform_match_verified": True,
        "direct_verified": True,
        "strength": "99",
        "local_strength": "77",
        "trend": "热",
        "signal_events": ["开香槟"],
        "watch_eligible": True,
    }
    other = {
        **base,
        "code": "B",
        "name": "合成乙",
        "instrument_id": "b",
        "strength": "40",
        "local_strength": "20",
        "watch_eligible": False,
    }
    source = {
        "date": "2026-11-23",
        "long": [{"seat": 1, "name": "合成比较", "direct": [base, other]}],
        "collection": {"targets": {"US": "2026-11-20"}, "evidence": {}},
    }
    for i, asset in enumerate((base, other)):
        for field in ("trend", "signal_events", "strength", "local_strength"):
            source["collection"]["evidence"][f"/long/0/direct/{i}/{field}"] = {
                "state": "verified",
                "data_date": "2026-11-20",
                "version": "v1",
                "identity": asset["instrument_id"],
                "market": "US",
                "instrument_type": "ETF",
                "source": "fixture-field-response",
                "value": asset[field],
            }
    path = "/long/0/direct/0/strength"
    for case in (
        "future",
        "bad-date",
        "old",
        "identity",
        "market",
        "type",
        "value",
        "UNKNOWN",
        "missing-proof",
        "null-proof",
        "withdrawn",
        "split-revival",
    ):
        report = deepcopy(source)
        proof = report["collection"]["evidence"][path]
        if case in ("future", "bad-date", "old"):
            proof["data_date"] = {
                "future": "2026-11-24",
                "bad-date": "bad",
                "old": "2026-11-19",
            }[case]
        elif case in ("identity", "market", "type", "value"):
            key = {"type": "instrument_type"}.get(case, case)
            proof[key] = "OTHER"
        elif case == "UNKNOWN":
            proof["state"] = "UNKNOWN"
        elif case == "null-proof":
            report["collection"]["evidence"][path] = None
        elif case == "missing-proof":
            report["collection"]["evidence"].pop(path)
        else:
            proof["state"] = "withdrawn"
        if case == "split-revival":
            a = report["long"][0]["direct"][0]
            a["strength_scope"] = {"data_date": "2026-11-20", "version": "v1"}
            alias = {
                **base,
                "direct_verified": False,
                "strength": "100",
                "strength_evidence": {
                    "strength": {
                        "data_date": "2026-11-20",
                        "version": "v1",
                        "state": "verified",
                    }
                },
            }
            report["long"][0]["searchable"] = [alias]
            report["collection"]["evidence"]["/long/0/searchable/0/strength"] = {
                **source["collection"]["evidence"][path],
                "value": "100",
            }
        html = render(tmp_path, report, "field-" + case)
        cards = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
        assert re.findall(r'<h4 class="reader-name">(\S+)', html) == ["B", "A"], case
        a = next(card for card in cards if 'reader-name">A ' in card)
        assert "<dt>全局强度</dt><dd>待核</dd>" in a, case
        assert "<dt>同品种强度</dt><dd>77 / 100</dd>" in a, case
        assert "99 / 100" not in a and "100 / 100" not in a
        assert "应建观察仓" not in a
        if case == "old":
            from test_hourly_collection import control
            assert (
                "A strength：目标 2026-11-20，实际 2026-11-19"
                in control().assess(report)["pending"]
            )
            assert "全局强度日期" not in a
    for field, hidden in (("trend", "热"), ("signal_events", "开香槟")):
        report = deepcopy(source)
        report["collection"]["evidence"]["/long/0/direct/0/" + field]["identity"] = (
            "other"
        )
        html = render(tmp_path, report, "other-field-" + field)
        a = next(
            card
            for card in re.findall(
                r'<li class="asset reader-card">.*?</li>', html, re.S
            )
            if 'reader-name">A ' in card
        )
        assert f"<dd>{hidden}</dd>" not in a if field == "trend" else hidden not in a
        assert "<dt>同品种强度</dt><dd>77 / 100</dd>" in a

    # A missing preferred field can still use an independently verified current
    # split source. An invalid donor must not revive it or mask a valid peer.
    for valid in (True, False):
        report = deepcopy(source)
        preferred = report["long"][0]["direct"][0]
        preferred.pop("strength")
        preferred["strength_scope"] = {"data_date": "2026-11-20", "version": "v1"}
        report["collection"]["evidence"].pop(path)
        donor = {
            **base,
            "direct_verified": False,
            "strength": "88",
            "strength_evidence": {
                "strength": {
                    "data_date": "2026-11-20",
                    "version": "v1",
                    "state": "verified",
                }
            },
        }
        report["long"][0]["searchable"] = [donor]
        report["collection"]["evidence"]["/long/0/searchable/0/strength"] = {
            **source["collection"]["evidence"][path],
            "value": "88",
            "data_date": "2026-11-20" if valid else "2026-11-24",
        }
        html = render(tmp_path, report, f"split-{valid}")
        a = next(
            card
            for card in re.findall(
                r'<li class="asset reader-card">.*?</li>', html, re.S
            )
            if 'reader-name">A ' in card
        )
        assert "<dt>同品种强度</dt><dd>77 / 100</dd>" in a
        assert ("<dt>全局强度</dt><dd>88 / 100</dd>" in a) is valid
        assert re.findall(r'<h4 class="reader-name">(\S+)', html) == (
            ["A", "B"] if valid else ["B", "A"]
        )


def test_explicit_collection_missing_lookup_evidence_stays_pending(tmp_path):
    from copy import deepcopy

    asset = {
        "code": "MISS",
        "name": "合成查询",
        "market": "US",
        "instrument_type": "ETF",
        "instrument_id": "miss-id",
        "data_date": "2026-11-20",
        "lookup": "miss",
    }
    source = {
        "date": "2026-11-23",
        "long": [{"seat": 1, "name": "合成查询类", "related": [asset]}],
        "collection": {"targets": {"US": "2026-11-20"}, "evidence": {}},
    }
    path = "/long/0/related/0/lookup"
    proof = {
        "state": "verified",
        "data_date": "2026-11-20",
        "version": "v1",
        "identity": "miss-id",
        "market": "US",
        "instrument_type": "ETF",
        "source": "fixture-full-catalog",
        "value": "miss",
        "full_lookup": True,
    }
    for case in (
        "no-proof",
        "null-to-null",
        "no-target",
        "no-id",
        "no-market",
        "no-type",
        "no-source",
        "not-full",
    ):
        report = deepcopy(source)
        card = report["long"][0]["related"][0]
        evidence = deepcopy(proof)
        if case != "no-proof":
            report["collection"]["evidence"][path] = evidence
        if case == "null-to-null":
            card["instrument_id"] = evidence["identity"] = None
            report["collection"]["targets"]["US"] = evidence["data_date"] = None
        elif case == "no-target":
            report["collection"]["targets"]["US"] = None
        elif case == "no-id":
            card["instrument_id"] = None
        elif case == "no-market":
            card.pop("market")
        elif case == "no-type":
            card.pop("instrument_type")
        elif case == "no-source":
            evidence.pop("source")
        elif case == "not-full":
            evidence["full_lookup"] = False
        html = render(tmp_path, report, "lookup-" + case)
        assert "查不到" not in html and "待核" in html, case
        assert "数据收集中" in html and "数据已完备" not in html
    report = deepcopy(source)
    report["collection"]["evidence"][path] = proof
    html = render(tmp_path, report, "full-miss")
    assert "查不到" in html
    # Explicit old-format compatibility is retained, without inventing proof.
    report.pop("collection")
    html = render(tmp_path, report, "legacy-miss")
    assert "查不到" in html


def test_same_scope_negative_lookup_requires_applicable_collection_proof(tmp_path):
    from copy import deepcopy

    from test_hourly_collection import control

    source = complete_report()
    group = source["long"][0]
    negative = group["searchable"].pop(0)
    negative.update(lookup="miss", platform_match_verified=False,
                    lookup_scope="2026-11-22/v1")
    group["related"] = [negative]
    group["direct"] = [{**negative, "lookup": "pending",
                        "direct_verified": True, "reason": "STALE-PENDING"}]
    group["coverage"]["instrument_ids"].append("btc")
    manifest = source["collection"]
    old_prefix = "/long/0/searchable/0/"
    manifest["worklist"] = [item for item in manifest["worklist"]
                            if not item["path"].startswith(old_prefix)]
    manifest["evidence"] = {path: proof
                            for path, proof in manifest["evidence"].items()
                            if not path.startswith(old_prefix)}
    manifest["evidence"]["/long/0/coverage"]["value"] = deepcopy(group["coverage"])
    path = "/long/0/related/0/lookup"
    for section in ("direct", "related"):
        manifest["worklist"].append({
            "path": f"/long/0/{section}/0/lookup", "label": "BTC lookup",
            "market": "CRYPTO", "target_date": "2026-11-22"})
    manifest["evidence"][path] = {
        "state": "verified", "data_date": "2026-11-22", "version": "v1",
        "identity": "btc", "market": "CRYPTO", "instrument_type": "spot",
        "source": "fixture-full-negative", "value": "miss", "full_lookup": True}
    api = control()
    for case in ("valid", "missing", "invalid", "not-full", "wrong-date",
                 "wrong-identity"):
        report = deepcopy(source)
        proofs = report["collection"]["evidence"]
        if case == "missing":
            proofs.pop(path)
        elif case == "invalid":
            proofs[path] = None
        elif case == "not-full":
            proofs[path]["full_lookup"] = False
        elif case == "wrong-date":
            proofs[path]["data_date"] = "2026-11-21"
        elif case == "wrong-identity":
            proofs[path]["identity"] = "other-id"
        html = render(tmp_path, report, "dedup-proof-" + case)
        cards = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
        btc = next(card for card in cards if 'reader-name">BTC ' in card)
        expected = "查不到" if case == "valid" else "待核"
        for label in ("当前趋势", "全局强度", "同品种强度"):
            assert f"<dt>{label}</dt><dd>{expected}</dd>" in btc
        assert '<dd class="reader-event">待查</dd>' in btc
        assert "应建观察仓" not in btc
        if case == "valid":
            assert "STALE-PENDING" not in btc
        # One applicable proof can serve the eligible deduplicated card, but
        # cannot complete the separate unresolved direct lookup obligation.
        assert "数据收集中" in html and "数据已完备" not in html
        assert not api.assess(report)["complete"]
        if case != "valid":
            assert "查不到" not in btc
        else:
            # With the unresolved alias removed, the full negative is complete.
            report["long"][0]["direct"] = []
            report["long"][0]["coverage"]["instrument_ids"].pop()
            report["collection"]["evidence"]["/long/0/coverage"]["value"] = (
                deepcopy(report["long"][0]["coverage"]))
            report["collection"]["worklist"] = [
                item for item in report["collection"]["worklist"]
                if item["path"] != "/long/0/direct/0/lookup"]
            assert api.assess(report)["complete"]
            assert "数据已完备" in render(tmp_path, report, "full-negative-complete")


@pytest.mark.parametrize("case,scope,proof_scope,version,expected", [
    ("stale-version", "2026-11-22/v2", None, "v1", "待核"),
    ("canonical", "2026-11-22/v2", None, "v2", "查不到"),
    ("explicit-canonical", "2026-11-22/v2", "2026-11-22/v2", "v2", "查不到"),
    ("explicit-contradiction", "2026-11-22/v2", "2026-11-22/v1", "v2", "待核"),
    ("receipt-field-contradiction", "2026-11-22/v2", "2026-11-22/v2", "v1", "待核"),
    ("opaque-bound", "private-cutoff/catalog", "private-cutoff/catalog",
     "v2", "查不到"),
    ("opaque-unbound", "private-cutoff/catalog", None, "v2", "待核"),
    ("opaque-partial", "private-cutoff/catalog", "catalog", "v2", "待核"),
])
def test_negative_lookup_proof_must_cover_declared_scope(
    tmp_path, case, scope, proof_scope, version, expected
):
    from copy import deepcopy

    from test_hourly_collection import control

    api = control()
    for mode in ("pending-first", "negative-first", "single-negative"):
        report = complete_report()
        group = report["long"][0]
        negative = group["searchable"].pop(0)
        negative.update(lookup="miss", platform_match_verified=False,
                        lookup_scope=scope, trend="PRIVATE-STALE-QUOTE",
                        strength=98, local_strength=97,
                        signal_events=["开香槟"], watch_eligible=True)
        pending = {**negative, "lookup": "pending", "direct_verified": True}
        if mode == "single-negative":
            negative["direct_verified"] = True
            rows = [negative]
        else:
            rows = ([pending, negative] if mode == "pending-first"
                    else [negative, pending])
        group["direct"] = rows
        group["coverage"]["instrument_ids"] = ["btc"] * len(rows)
        manifest = report["collection"]
        old = "/long/0/searchable/0/"
        manifest["worklist"] = [item for item in manifest["worklist"]
                                if not item["path"].startswith(old)]
        manifest["evidence"] = {path: proof
                                for path, proof in manifest["evidence"].items()
                                if not path.startswith(old)}
        manifest["evidence"]["/long/0/coverage"]["value"] = deepcopy(group["coverage"])
        for index, row in enumerate(rows):
            path = f"/long/0/direct/{index}/lookup"
            manifest["worklist"].append({
                "path": path, "label": "BTC lookup", "market": "CRYPTO",
                "target_date": "2026-11-22"})
            if row["lookup"] != "miss":
                continue
            manifest["evidence"][path] = {
                "state": "verified", "data_date": "2026-11-22",
                "identity": "btc", "market": "CRYPTO", "instrument_type": "spot",
                "source": "PRIVATE-RECEIPT", "version": version,
                "value": "miss", "full_lookup": True}
            if proof_scope is not None:
                manifest["evidence"][path]["lookup_scope"] = proof_scope
        html = render(tmp_path, report, f"scope-proof-{case}-{mode}")
        row = next(row for row in re.findall(r"<details\b.*?</details>", html, re.S)
                   if 'reader-name">BTC ' in row)
        sections = re.split(
            r"<h3>(?:大类直属|趋势动物里面能够查到|相关的标的)</h3>", row
        )[1:]
        assert row.count('class="asset reader-card"') == 1
        assert 'class="asset reader-card"' in sections[0]
        for label in ("当前趋势", "全局强度", "同品种强度"):
            assert f"<dt>{label}</dt><dd>{expected}</dd>" in row
        assert '<dd class="reader-event">待查</dd>' in row
        for hidden in ("PRIVATE-", scope, "lookup_scope", "开香槟",
                       "98 / 100", "97 / 100", "应建观察仓", "趋势动物可查</span>"):
            assert hidden not in row
        complete = mode == "single-negative" and expected == "查不到"
        assert api.assess(report)["complete"] is complete
        assert ("数据已完备" in html) is complete
        assert ("数据收集中" in html) is not complete
        if expected == "待核":
            assert "查不到" not in html


def test_reconciled_lookup_conflict_prevents_completion(tmp_path):
    from copy import deepcopy

    from test_hourly_collection import control

    def with_alias(kind, foreign=False):
        report = complete_report()
        group = report["long"][0]
        found = group["searchable"][0]
        found["lookup_scope"] = "2026-11-22/v1"
        alias = deepcopy(found)
        if kind == "miss":
            alias.update(lookup="miss", platform_match_verified=False)
        if foreign:
            alias.update(market="US", instrument_type="ETF", data_date="2026-11-20",
                         lookup_scope="2026-11-20/v1")
        group["searchable"].append(alias)
        group["coverage"]["instrument_ids"].append("btc")
        collection = report["collection"]
        collection["evidence"]["/long/0/coverage"]["value"] = deepcopy(
            group["coverage"]
        )
        for field in (
            ("lookup",)
            if kind == "miss"
            else ("trend", "strength", "local_strength", "signal_events")
        ):
            path = "/long/0/searchable/1/" + field
            collection["worklist"].append(
                {
                    "path": path,
                    "label": "BTC " + field,
                    "market": alias["market"],
                    "target_date": alias["data_date"],
                }
            )
            collection["evidence"][path] = {
                "state": "verified",
                "data_date": alias["data_date"],
                "version": "v1",
                "identity": "btc",
                "market": alias["market"],
                "instrument_type": alias["instrument_type"],
                "source": "fixture-alias-result",
                "value": alias[field],
                **({"full_lookup": True} if field == "lookup" else {}),
            }
        return report

    api = control()
    report = with_alias("miss")
    html = render(tmp_path, report, "lookup-conflict")
    assert "数据收集中" in html and "数据已完备" not in html
    cards = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
    btc = next(card for card in cards if 'reader-name">BTC ' in card)
    assert "<dt>当前趋势</dt><dd>待核</dd>" in btc
    assert "查不到" not in btc and "应建观察仓" not in btc
    assert not api.assess(report)["complete"]
    state = tmp_path / "control.json"
    api.initialize(state, report)
    round_ = api.claim_round(state, report, "2026-11-22T16:00:00+08:00")
    assert round_["markets"] == ["CRYPTO"]
    assert "/long/0/searchable/1/lookup" in round_["pending_paths"]
    local, delivered = tmp_path / "local.html", tmp_path / "delivered.html"
    local.write_text(html, encoding="utf-8")
    delivered.write_text(html, encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete"):
        api.confirm_publication(state, report, local, delivered)
    assert api.claim_round(state, report, "2026-11-22T17:00:00+08:00")["markets"] == [
        "CRYPTO"
    ]

    # Compatible duplicates and a full miss in another actual market retain
    # completion. Same code/id alone cannot create a cross-market conflict.
    for kind, foreign in (("match", False), ("miss", True)):
        valid = with_alias(kind, foreign)
        assert api.assess(valid)["complete"]
        valid_html = render(tmp_path, valid, f"compatible-{kind}-{foreign}")
        assert "数据已完备" in valid_html
        assert ("查不到" in valid_html) is foreign


def test_null_strength_preserves_independent_watch_eligibility(tmp_path):
    from copy import deepcopy

    from test_hourly_collection import control

    def missing_report(field, mode, proof_mode):
        report = complete_report()
        group = report["long"][0]
        asset = group["searchable"][0]
        path = "/long/0/searchable/0/" + field
        if mode == "null":
            asset[field] = None
        else:
            asset.pop(field)
        if proof_mode == "null-proof":
            report["collection"]["evidence"][path]["value"] = None
        else:
            report["collection"]["evidence"].pop(path)
        comparator = {
            **deepcopy(asset),
            "code": "CMP",
            "name": "合成比较",
            "instrument_id": "cmp",
            "strength": "50",
            "local_strength": "30",
            "watch_eligible": False,
        }
        group["searchable"].append(comparator)
        group["coverage"]["instrument_ids"].append("cmp")
        report["collection"]["evidence"]["/long/0/coverage"]["value"] = deepcopy(
            group["coverage"]
        )
        for metric in ("trend", "signal_events", "strength", "local_strength"):
            proof_path = "/long/0/searchable/1/" + metric
            report["collection"]["worklist"].append(
                {
                    "path": proof_path,
                    "label": "CMP " + metric,
                    "market": "CRYPTO",
                    "target_date": "2026-11-22",
                }
            )
            report["collection"]["evidence"][proof_path] = {
                "state": "verified",
                "data_date": "2026-11-22",
                "version": "v1",
                "identity": "cmp",
                "market": "CRYPTO",
                "instrument_type": "spot",
                "source": "fixture-comparator",
                "value": comparator[metric],
            }
        return report

    api = control()
    for field, label, other_label, other_value in (
        ("strength", "全局强度", "同品种强度", "90"),
        ("local_strength", "同品种强度", "全局强度", "80"),
    ):
        for mode in ("null", "absent"):
            for proof_mode in ("no-proof", "null-proof"):
                report = missing_report(field, mode, proof_mode)
                html = render(tmp_path, report, f"missing-{field}-{mode}-{proof_mode}")
                row = re.search(r"<details\b.*?合成加密.*?</details>", html, re.S)[0]
                cards = re.findall(r'<li class="asset reader-card">.*?</li>', row, re.S)
                btc = next(card for card in cards if 'reader-name">BTC ' in card)
                assert "应建观察仓" in btc, (field, mode, proof_mode)
                assert f"<dt>{label}</dt><dd>待核</dd>" in btc
                assert f"<dt>{other_label}</dt><dd>{other_value} / 100</dd>" in btc
                assert re.findall(r'<h4 class="reader-name">(\S+)', row) == (
                    ["CMP", "BTC"] if field == "strength" else ["BTC", "CMP"]
                )
                assert "数据收集中" in html and not api.assess(report)["complete"]
    for bad in ("withdrawn", "contradiction", "stale-trend", "future-card", "lookup"):
        report = missing_report("strength", "null", "no-proof")
        asset = report["long"][0]["searchable"][0]
        evidence = report["collection"]["evidence"]
        if bad in ("withdrawn", "contradiction"):
            evidence["/long/0/searchable/0/strength"] = {
                **evidence["/long/0/searchable/0/local_strength"],
                "state": "withdrawn" if bad == "withdrawn" else "verified",
                "value": None if bad == "withdrawn" else "99",
            }
        elif bad == "stale-trend":
            evidence["/long/0/searchable/0/trend"]["data_date"] = "2026-11-21"
        elif bad == "future-card":
            asset["data_date"] = "2026-11-24"
        else:
            asset["lookup"] = "pending"
        html = render(tmp_path, report, "protected-" + bad)
        btc = next(
            card
            for card in re.findall(
                r'<li class="asset reader-card">.*?</li>', html, re.S
            )
            if 'reader-name">BTC ' in card
        )
        if bad == "withdrawn":
            # hourly-b06: a same-scope null strength withdrawal affects that
            # metric only; the independently verified watch is retained.
            assert "应建观察仓" in btc
        else:
            assert "应建观察仓" not in btc, bad


@pytest.mark.parametrize(
    "field", ["strength", "local_strength"], ids=["global", "local"]
)
def test_final_strength_conflict_blocks_collection_completion(tmp_path, field):
    from copy import deepcopy

    from test_hourly_collection import control

    def duplicated(agree):
        report = complete_report()
        group = report["long"][0]
        first = group["searchable"][0]
        scope = {"data_date": "2026-11-22", "version": "fixture-v1"}
        first["strength_scope"] = scope
        alias = deepcopy(first)
        if not agree:
            alias[field] = "81" if field == "strength" else "91"
        alias["strength_evidence"] = {
            metric: {**scope, "state": "verified"}
            for metric in ("strength", "local_strength")
        }
        group["searchable"].append(alias)
        group["coverage"]["instrument_ids"].append("btc")
        collection = report["collection"]
        collection["evidence"]["/long/0/coverage"]["value"] = deepcopy(
            group["coverage"]
        )
        for metric in ("trend", "signal_events", "strength", "local_strength"):
            path = "/long/0/searchable/1/" + metric
            collection["worklist"].append(
                {
                    "path": path,
                    "label": "BTC " + metric,
                    "market": "CRYPTO",
                    "target_date": "2026-11-22",
                }
            )
            collection["evidence"][path] = {
                "state": "verified",
                **scope,
                "identity": "btc",
                "market": "CRYPTO",
                "instrument_type": "spot",
                "source": "fixture-duplicate-strength",
                "value": alias[metric],
            }
        return report

    api = control()
    report = duplicated(False)
    html = render(tmp_path, report, "final-conflict-" + field)
    cards = re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
    btc = next(card for card in cards if 'reader-name">BTC ' in card)
    label, other_label, other_value = (
        ("全局强度", "同品种强度", "90")
        if field == "strength"
        else ("同品种强度", "全局强度", "80")
    )
    assert f"<dt>{label}</dt><dd>待核</dd>" in btc
    assert f"<dt>{other_label}</dt><dd>{other_value} / 100</dd>" in btc
    assert "数据收集中" in html and "数据已完备" not in html
    assert not api.assess(report)["complete"]
    state = tmp_path / "control.json"
    api.initialize(state, report)
    round_ = api.claim_round(state, report, "2026-11-22T16:00:00+08:00")
    assert round_["markets"] == ["CRYPTO"]
    assert "/long/0/searchable/0/" + field in round_["pending_paths"]
    assert all(path.endswith("/" + field) for path in round_["pending_paths"])
    local, delivered = tmp_path / "local.html", tmp_path / "delivered.html"
    local.write_text(html, encoding="utf-8")
    delivered.write_text(html, encoding="utf-8")
    with pytest.raises(ValueError, match="incomplete"):
        api.confirm_publication(state, report, local, delivered)
    assert api.claim_round(state, report, "2026-11-22T17:00:00+08:00")["markets"] == [
        "CRYPTO"
    ]

    agreed = duplicated(True)
    assert api.assess(agreed)["complete"]
    final = render(tmp_path, agreed, "agreed-" + field)
    assert "数据已完备" in final
    local.write_text(final, encoding="utf-8")
    delivered.write_text(final, encoding="utf-8")
    api.confirm_publication(state, agreed, local, delivered)
    assert api.claim_round(state, agreed, "2026-11-22T18:00:00+08:00") is None

    # A current quote for a different explicit identity remains a separate card,
    # even with the same visible code and a different value of this metric.
    separate = duplicated(False)
    group = separate["long"][0]
    group["searchable"][1]["instrument_id"] = "other-btc"
    group["coverage"]["instrument_ids"][1] = "other-btc"
    collection = separate["collection"]
    collection["evidence"]["/long/0/coverage"]["value"] = deepcopy(group["coverage"])
    for metric in ("trend", "signal_events", "strength", "local_strength"):
        collection["evidence"]["/long/0/searchable/1/" + metric]["identity"] = (
            "other-btc"
        )
    assert api.assess(separate)["complete"]
    separate_html = render(tmp_path, separate, "separate-" + field)
    assert "数据已完备" in separate_html
    assert re.findall(r'<h4 class="reader-name">(\S+)', separate_html).count("BTC") == 2


@pytest.mark.parametrize(
    "card_day",
    [None, "bad-date", "2026-11-21", "2026-11-24"],
    ids=["unknown", "invalid", "stale", "future"],
)
def test_invalid_card_date_cannot_rank_current_fields(tmp_path, card_day):
    from copy import deepcopy

    from test_hourly_collection import control

    def with_rows(day, duplicate):
        report = complete_report()
        group = report["long"][0]
        asset = group["searchable"][0]
        asset["signal_events"] = ["开香槟"]
        report["collection"]["evidence"]["/long/0/searchable/0/signal_events"][
            "value"
        ] = ["开香槟"]
        asset["strength_scope"] = {"data_date": "2026-11-22", "version": "fixture-v1"}
        comparator = {
            **deepcopy(asset),
            "code": "CMP",
            "name": "合成比较",
            "instrument_id": "cmp",
            "strength": "50",
            "local_strength": "30",
            "signal_events": [],
            "watch_eligible": False,
        }
        extra = [comparator]
        if duplicate:
            donor = deepcopy(asset)
            donor["strength_evidence"] = {
                field: {
                    "state": "verified",
                    "data_date": "2026-11-22",
                    "version": "fixture-v1",
                }
                for field in ("strength", "local_strength")
            }
            extra.append(donor)
        asset["data_date"] = day
        for i, row in enumerate(extra, 1):
            group["searchable"].append(row)
            group["coverage"]["instrument_ids"].append(row["instrument_id"])
            for field in ("trend", "signal_events", "strength", "local_strength"):
                path = f"/long/0/searchable/{i}/" + field
                report["collection"]["worklist"].append(
                    {
                        "path": path,
                        "label": row["code"] + " " + field,
                        "market": "CRYPTO",
                        "target_date": "2026-11-22",
                    }
                )
                report["collection"]["evidence"][path] = {
                    "state": "verified",
                    "data_date": "2026-11-22",
                    "version": "fixture-v1",
                    "identity": row["instrument_id"],
                    "market": "CRYPTO",
                    "instrument_type": "spot",
                    "source": "fixture-current-card-fields",
                    "value": row[field],
                }
        report["collection"]["evidence"]["/long/0/coverage"]["value"] = deepcopy(
            group["coverage"]
        )
        return report

    api = control()
    for duplicate in (False, True):
        report = with_rows(card_day, duplicate)
        original = deepcopy(report)
        html = render(tmp_path, report, f"bad-card-{duplicate}")
        row = next(
            row
            for row in re.findall(r"<details\b.*?</details>", html, re.S)
            if "合成加密" in row
        )
        btc = next(
            card
            for card in re.findall(r'<li class="asset reader-card">.*?</li>', row, re.S)
            if 'reader-name">BTC ' in card
        )
        assert "<dt>全局强度</dt><dd>待核</dd>" in btc
        assert "<dt>同品种强度</dt><dd>待核</dd>" in btc
        assert "<dt>当前趋势</dt><dd>待核</dd>" in btc
        assert '<dd class="reader-event">待查</dd>' in btc
        assert all(
            value not in btc
            for value in ("80 / 100", "90 / 100", "开香槟", "应建观察仓")
        )
        assert re.findall(r'<h4 class="reader-name">(\S+)', row) == ["CMP", "BTC"]
        assert (
            "行情截至 " + (card_day if card_day and card_day != "bad-date" else "待核")
            in btc
        )
        if card_day == "2026-11-21":
            assert "历史数据" in btc
        assert "数据收集中" in html and not api.assess(report)["complete"]
        assert report == original  # original dates, values and proofs are retained
        state = tmp_path / f"state-{duplicate}.json"
        api.initialize(state, report)
        assert api.claim_round(state, report, "2026-11-22T16:00:00+08:00")[
            "markets"
        ] == ["CRYPTO"]
        local, delivered = tmp_path / "local.html", tmp_path / "delivered.html"
        local.write_text(html, encoding="utf-8")
        delivered.write_text(html, encoding="utf-8")
        with pytest.raises(ValueError, match="incomplete"):
            api.confirm_publication(state, report, local, delivered)
    current = with_rows("2026-11-22", True)
    html = render(tmp_path, current, "current-card")
    btc = next(
        card
        for card in re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
        if 'reader-name">BTC ' in card
    )
    assert "80 / 100" in btc and "90 / 100" in btc
    assert "开香槟" in btc and "应建观察仓" in btc
    assert api.assess(current)["complete"] and "数据已完备" in html


@pytest.mark.parametrize(
    "field", ["strength", "local_strength"], ids=["global", "local"]
)
def test_withdrawn_strength_retains_independent_watch(tmp_path, field):
    from copy import deepcopy

    from test_hourly_collection import control

    def withdrawn_report(position):
        report = complete_report()
        group = report["long"][0]
        first = group["searchable"][0]
        first["signal_events"] = ["开香槟"]
        report["collection"]["evidence"]["/long/0/searchable/0/signal_events"][
            "value"
        ] = ["开香槟"]
        if position != "single":
            group["searchable"].append(deepcopy(first))
        index = 1 if position == "alias" else 0
        group["searchable"][index][field] = None
        comparator = {
            **deepcopy(first),
            "code": "CMP",
            "name": "合成比较",
            "instrument_id": "cmp",
            "strength": "50",
            "local_strength": "30",
            "watch_eligible": False,
            "signal_events": [],
        }
        group["searchable"].append(comparator)
        collection = report["collection"]
        group["coverage"]["instrument_ids"] = [
            row["instrument_id"] for row in group["searchable"]
        ]
        collection["evidence"]["/long/0/coverage"]["value"] = deepcopy(
            group["coverage"]
        )
        for i, row in enumerate(group["searchable"]):
            for metric in ("trend", "signal_events", "strength", "local_strength"):
                path = f"/long/0/searchable/{i}/" + metric
                if i:
                    collection["worklist"].append(
                        {
                            "path": path,
                            "label": row["code"] + " " + metric,
                            "market": "CRYPTO",
                            "target_date": "2026-11-22",
                        }
                    )
                collection["evidence"][path] = {
                    "state": "withdrawn"
                    if i == index and metric == field
                    else "verified",
                    "data_date": "2026-11-22",
                    "version": "fixture-v1",
                    "identity": row["instrument_id"],
                    "market": "CRYPTO",
                    "instrument_type": "spot",
                    "source": "fixture-field-withdrawal",
                    "value": row[metric],
                }
        return report

    api = control()
    label, other_label, other_value = (
        ("全局强度", "同品种强度", "90")
        if field == "strength"
        else ("同品种强度", "全局强度", "80")
    )
    for position in ("single", "selected", "alias"):
        report = withdrawn_report(position)
        html = render(tmp_path, report, "withdrawal-" + position)
        row = next(
            row
            for row in re.findall(r"<details\b.*?</details>", html, re.S)
            if "合成加密" in row
        )
        btc = next(
            card
            for card in re.findall(r'<li class="asset reader-card">.*?</li>', row, re.S)
            if 'reader-name">BTC ' in card
        )
        assert "应建观察仓" in btc, (field, position)
        assert "开香槟" in btc and "<dt>当前趋势</dt><dd>热</dd>" in btc
        assert f"<dt>{label}</dt><dd>待核</dd>" in btc
        assert f"<dt>{other_label}</dt><dd>{other_value} / 100</dd>" in btc
        assert re.findall(r'<h4 class="reader-name">(\S+)', row) == (
            ["CMP", "BTC"] if field == "strength" else ["BTC", "CMP"]
        )
        assert "数据收集中" in html and not api.assess(report)["complete"]
        state = tmp_path / f"withdrawn-{position}.json"
        api.initialize(state, report)
        assert api.claim_round(state, report, "2026-11-22T16:00:00+08:00")[
            "markets"
        ] == ["CRYPTO"]
        local, delivered = tmp_path / "local.html", tmp_path / "delivered.html"
        local.write_text(html, encoding="utf-8")
        delivered.write_text(html, encoding="utf-8")
        with pytest.raises(ValueError, match="incomplete"):
            api.confirm_publication(state, report, local, delivered)

        invalid_signal = deepcopy(report)
        invalid_signal["collection"]["evidence"]["/long/0/searchable/0/signal_events"][
            "state"
        ] = "UNKNOWN"
        invalid_html = render(tmp_path, invalid_signal, "invalid-signal-" + position)
        invalid_btc = next(
            card
            for card in re.findall(
                r'<li class="asset reader-card">.*?</li>', invalid_html, re.S
            )
            if 'reader-name">BTC ' in card
        )
        assert "应建观察仓" not in invalid_btc
        assert "开香槟" not in invalid_btc


@pytest.mark.parametrize(
    "field", ["strength", "local_strength"], ids=["global", "local"]
)
def test_three_source_withdrawal_cannot_revive_omitted_strength(tmp_path, field):
    from copy import deepcopy
    from itertools import permutations

    def report_with_sources(order, withdrawal_scope):
        report = complete_report()
        group = report["long"][0]
        preferred = group.pop("searchable")[0]
        preferred.update(
            direct_verified=True,
            signal_events=["开香槟"],
            strength_scope={"data_date": "2026-11-22", "version": "fixture-v1"},
        )
        donor = deepcopy(preferred)
        donor.update(direct_verified=False, watch_eligible=False)
        donor[field] = "80" if field == "strength" else "88"
        donor["strength_evidence"] = {
            field: {
                "state": "verified",
                "data_date": "2026-11-22",
                "version": "fixture-v1",
            }
        }
        withdrawn = deepcopy(donor)
        withdrawn[field] = None
        withdrawn["strength_evidence"] = {}
        withdrawal_version = (
            "fixture-v2" if withdrawal_scope == "version" else "fixture-v1"
        )
        if withdrawal_scope == "day":
            withdrawn["data_date"] = "2026-11-21"
        elif withdrawal_scope == "market":
            withdrawn["market"] = "CRYPTO-ALT"
            report["collection"]["targets"]["CRYPTO-ALT"] = "2026-11-22"
        elif withdrawal_scope == "identity":
            withdrawn["instrument_id"] = "other-btc"
        preferred.pop(field)
        comparator = {
            **deepcopy(donor),
            "code": "CMP",
            "name": "合成比较",
            "instrument_id": "cmp",
            "direct_verified": True,
            "strength": "50",
            "local_strength": "30",
            "signal_events": [],
        }
        group["direct"] = [preferred, comparator]
        group["searchable"] = [
            deepcopy(withdrawn if role == "withdrawn" else donor) for role in order
        ]
        group["coverage"]["instrument_ids"] = [
            asset["instrument_id"]
            for section in ("direct", "searchable")
            for asset in group[section]
        ]
        collection = report["collection"]
        collection["worklist"] = [
            item
            for item in collection["worklist"]
            if not item["path"].startswith("/long/0/searchable/")
        ]
        collection["evidence"] = {
            path: proof
            for path, proof in collection["evidence"].items()
            if not path.startswith("/long/0/searchable/")
        }
        collection["evidence"]["/long/0/coverage"]["value"] = deepcopy(
            group["coverage"]
        )
        for section in ("direct", "searchable"):
            for i, asset in enumerate(group[section]):
                role = order[i] if section == "searchable" else "preferred"
                for metric in ("trend", "signal_events", "strength", "local_strength"):
                    path = f"/long/0/{section}/{i}/" + metric
                    collection["worklist"].append(
                        {
                            "path": path,
                            "label": asset["code"] + " " + metric,
                            "market": asset["market"],
                            "target_date": collection["targets"][asset["market"]],
                        }
                    )
                    if metric not in asset:
                        continue  # the preferred row genuinely has no field scope
                    collection["evidence"][path] = {
                        "state": "withdrawn"
                        if role == "withdrawn" and metric == field
                        else "verified",
                        "data_date": asset["data_date"],
                        "version": withdrawal_version
                        if role == "withdrawn"
                        else "fixture-v1",
                        "identity": asset["instrument_id"],
                        "market": asset["market"],
                        "instrument_type": "spot",
                        "source": "fixture-" + role,
                        "value": asset[metric],
                    }
        return report

    examples = [
        (order, scope)
        for roles in (("donor", "withdrawn"), ("donor", "withdrawn", "extra-donor"))
        for order in permutations(roles)
        for scope in ("same", "version")
    ]
    examples += [
        (("donor", "withdrawn"), scope) for scope in ("day", "market", "identity")
    ]
    for index, (order, scope) in enumerate(examples):
        report = report_with_sources(order, scope)
        html = render(tmp_path, report, f"three-source-{index}")
        row = next(
            row
            for row in re.findall(r"<details\b.*?</details>", html, re.S)
            if "合成加密" in row
        )
        direct = row.split("<h3>大类直属</h3>")[1].split(
            "<h3>趋势动物里面能够查到</h3>"
        )[0]
        btc = next(
            card
            for card in re.findall(
                r'<li class="asset reader-card">.*?</li>', direct, re.S
            )
            if 'reader-name">BTC ' in card
        )
        label, other_label, other_value = (
            ("全局强度", "同品种强度", "90")
            if field == "strength"
            else ("同品种强度", "全局强度", "80")
        )
        value = (
            "待核"
            if scope == "same"
            else ("80 / 100" if field == "strength" else "88 / 100")
        )
        assert f"<dt>{label}</dt><dd>{value}</dd>" in btc, (field, order, scope)
        assert f"<dt>{other_label}</dt><dd>{other_value} / 100</dd>" in btc
        assert "应建观察仓" in btc and "开香槟" in btc
        assert re.findall(r'<h4 class="reader-name">(\S+)', direct) == (
            ["CMP", "BTC"]
            if field == "strength" and scope == "same"
            else ["BTC", "CMP"]
        )
        assert "数据收集中" in html


def freshness_report():
    """Hypothetical Monday: authenticated fixture facts, never a live report."""
    report = complete_report()
    report['collection']['target_evidence'] = {
        'CRYPTO': dict(state='verified', report_date='2026-11-23',
                       basis_date='2026-11-22', source='offline-calendar',
                       kind='continuous'),
        'US': dict(state='verified', report_date='2026-11-23',
                   basis_date='2026-11-22', source='offline-calendar', kind='equity',
                   sessions=['2026-11-20'], covered_through='2026-11-22'),
    }
    # The quote is current; the signal has not been checked.
    del report['collection']['evidence']['/long/0/searchable/0/signal_events']
    return report


def reader_cards(html):
    return {re.search(r'reader-name">(\S+)', card)[1]: card
            for card in re.findall(
                r'<li class="asset reader-card">.*?</li>', html, re.S)}


def test_card_freshness_before_and_after_crypto_release(tmp_path):
    for phase, day, css, label in (
        ('before', '2026-11-21', 'waiting', '待更新 · 等 2026-11-22'),
        ('after', '2026-11-22', 'fresh', '本期最新'),
    ):
        report = freshness_report()
        btc = report['long'][0]['searchable'][0]
        btc['data_date'] = day
        html = render(tmp_path, report, phase)
        cards = reader_cards(html)
        assert f'class="reader-surface {css}"' in cards['BTC']
        assert label in cards['BTC']
        assert f'行情截至 {day}' in cards['BTC']
        assert 'class="reader-surface fresh"' in cards['ETF']
        assert '行情截至 2026-11-20' in cards['ETF']
        assert '特殊信号' in cards['BTC'] and '待查' in cards['BTC']
        assert '数据收集中' in html and '数据已完备' not in html
        if phase == 'before':
            assert '80 / 100' not in cards['BTC']
            assert '应建观察仓' not in cards['BTC']


def test_card_with_unknown_or_future_date_is_yellow(tmp_path):
    for case, day in [('unknown', None), ('invalid', 'bad-date'),
                      ('future', '2026-11-24'), ('contradictory', '2026-11-22'),
                      ('no-calendar', '2026-11-22')]:
        report = freshness_report()
        asset = report['long'][0]['searchable'][0]
        asset['data_date'] = day
        if case == 'contradictory':
            report['collection']['target_evidence']['CRYPTO']['kind'] = 'equity'
        if case == 'no-calendar':
            del report['collection']['target_evidence']['CRYPTO']
        html = render(tmp_path, report, case)
        card = reader_cards(html)['BTC']
        assert 'class="reader-surface waiting"' in card
        assert '日期待核' in card and '本期最新' not in card
        assert '待更新 · 等' not in card  # targets appear only for known stale dates
        if case in ('unknown', 'invalid', 'future', 'contradictory'):
            assert all(v not in card for v in ('80 / 100', '90 / 100', '应建观察仓'))


def test_report_lists_pending_only_on_affected_cards(tmp_path):
    report = freshness_report()
    report['long'][0]['coverage_note'] = '成员范围待查'
    html = render(tmp_path, report, 'local-pending')
    header = html.split('<main')[0]
    assert '<h1>趋势动物观察报告<time' in html
    assert html.count('2026 年 11 月 23 日') == 1
    assert '下次核实：2026-11-23T10:30:00+08:00' in header
    assert all(word not in header for word in (
        'signal_events', '/long/', '缺少', '目标', '榜图日期'))
    assert '成员范围待查' not in html
    cards = reader_cards(html)
    assert '<dd class="reader-event">待查</dd>' in cards['BTC']
    assert '<dd class="reader-event">无</dd>' in cards['ETF']
    assert cards['BTC'].count('行情截至') == 1
    assert '全局强度日期' not in html and '特殊信号日期' not in html
    complete = render(tmp_path, complete_report(), 'local-complete')
    assert '核实时间：2026-11-23T10:12:00+08:00' in complete
    assert '下次核实' not in complete


def test_conflicting_or_absent_signal_stays_pending(tmp_path):
    from copy import deepcopy

    cases = ('mismatch', 'missing', 'empty', 'identity', 'invalid-date',
             'future-date', 'lookup-conflict', 'duplicate')
    for case in cases:
        report = complete_report()
        asset = report['long'][0]['searchable'][0]
        proof = report['collection']['evidence'][
            '/long/0/searchable/0/signal_events']
        if case in ('mismatch', 'duplicate'):
            asset['signal_events'] = ['开香槟']
        elif case == 'missing':
            del asset['signal_events']
        elif case == 'identity':
            proof['identity'] = 'other'
        elif case in ('invalid-date', 'future-date'):
            asset['data_date'] = ('bad-date' if case == 'invalid-date'
                                  else '2026-11-24')
        elif case == 'lookup-conflict':
            asset['lookup'] = 'miss'
        if case == 'duplicate':
            donor = deepcopy(asset)
            donor['signal_events'] = []
            report['long'][0]['related'] = [donor]
            report['collection']['evidence'][
                '/long/0/related/0/signal_events'] = deepcopy(proof)
        original = deepcopy(report)
        html = render(tmp_path, report, 'signal-' + case)
        card = reader_cards(html)['BTC']
        expected = '无' if case == 'empty' else '待查'
        assert f'<dd class="reader-event">{expected}</dd>' in card, case
        assert '开香槟' not in card
        if case != 'empty':
            assert '应建观察仓' not in card
            assert '数据收集中' in html and '数据已完备' not in html
        if case in ('invalid-date', 'future-date'):
            assert '80 / 100' not in card and '90 / 100' not in card
        elif case in ('mismatch', 'missing', 'identity', 'duplicate'):
            assert '80 / 100' in card and '90 / 100' in card
        assert report == original


def test_stale_membership_evidence_shows_group_pending(tmp_path):
    from copy import deepcopy

    from test_hourly_collection import control

    for case in ('added', 'removed', 'missing-id', 'stale-group', 'unknown-target',
                 'future-target', 'calendar-conflict', 'matching', 'existing-hint'):
        report = complete_report()
        group = report['long'][0]
        note = ('成员范围待查。' if case == 'existing-hint'
                else '已核实部分成员，仍保留本类关联说明。')
        group['coverage_note'] = note
        if case in ('added', 'existing-hint'):
            member = deepcopy(group['searchable'][0])
            member.update(code='NEW', instrument_id='new-member')
            group['searchable'].append(member)
        elif case == 'removed':
            group['searchable'] = []
        elif case == 'missing-id':
            group['searchable'][0].pop('instrument_id')
        elif case == 'stale-group':
            group['data_date'] = '2026-11-21'
        elif case == 'unknown-target':
            report['collection']['targets']['BOARD'] = None
        elif case == 'future-target':
            report['collection']['targets']['BOARD'] = '2026-11-24'
            group['data_date'] = '2026-11-24'
            report['collection']['evidence']['/long/0/coverage'][
                'data_date'] = '2026-11-24'
        elif case == 'calendar-conflict':
            report['collection']['target_evidence'] = {
                'BOARD': dict(state='verified', report_date='2026-11-23',
                              basis_date='2026-11-22', kind='equity',
                              sessions=['2026-11-20'],
                              covered_through='2026-11-22', source='fixture-calendar')}
        original = deepcopy(report)
        html = render(tmp_path, report, 'members-' + case)
        row = next(row for row in re.findall(r'<details\b.*?</details>', html, re.S)
                   if '合成加密' in row)
        assert note not in row
        if case == 'matching':
            assert '成员范围待查' not in row
            assert control().assess(report)['complete']
        else:
            assert '成员范围待查' not in row, case
            assert not control().assess(report)['complete']
            assert '数据收集中' in html
        header = html.split('<main')[0]
        assert all(raw not in header for raw in (
            '/long/', 'coverage', '成分及查询覆盖', '目标', '实际'))
        assert report == original


def test_verified_paper_status_is_current_and_redacted(tmp_path):
    report = {
        "date": "2040-01-01",
        "paper_entry": {
            "schema": "trend-v3-paper-entry.v1", "date": "2040-01-01",
            "report_version": "v02",
            "results": [
                {"code": "US.ABC", "state": "active", "filled": 4, "remaining": 6,
                 "active": True, "account": "private-id",
                 "order": "private-order"},
                {"code": "US.DEF", "state": "unknown", "active": None,
                 "reason": "broker_receipt_unverified"},
                {"code": "<script>alert(1)</script>", "state": "filled"},
            ],
            "skipped": [
                {"code": "BTCUSD", "reason": "market_order_unsupported"},
                {"code": "600001.SH", "reason": "instrument_position"},
                {"code": "600002.SH", "reason": "instrument_working_order"},
                {
                    "code": "600003.SH",
                    "reason": "instrument_order_reconciliation_pending",
                },
            ],
        },
    }
    html = render(tmp_path, report, "paper-current", report_revision="v02")
    simulation = html.split('id="simulation"', 1)[1].split("</section>", 1)[0]
    assert "US.ABC · 部分成交 · 已成交 4 · 剩余 6 · 有活动委托" in simulation
    assert "US.DEF · 回执待核 · 未核实券商回执 · 活动委托待核" in simulation
    assert "BTCUSD · 已跳过 · 富途不支持市价单" in simulation
    assert "600001.SH · 已跳过 · 已有持仓" in simulation
    assert "600002.SH · 已跳过 · 已有挂单" in simulation
    assert "600003.SH · 已跳过 · 委托状态待核，需对账" in simulation
    hidden = ("private-id", "private-order", "<script>")
    assert all(value not in html for value in hidden)
    assert html.count("未接入") == 1
    assert_no_live_ui(html)

    report["paper_entry"]["date"] = "2039-12-31"
    assert_formal_records(
        render(tmp_path, report, "paper-stale", report_revision="v02")
    )


def render_kelly_capture(tmp_path, edition, name, *, verified_reader=False):
    output = tmp_path / f"{name}.html"
    args = ["--verified-reader"] if verified_reader else []
    result = subprocess.run(
        [sys.executable, str(RENDERER), str(edition / "reader-projection.json"),
         str(output), "--report-revision", "v01", *args],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    return output.read_text()


def assert_no_live_ui(html):
    assert all(value not in html for value in (
        "实盘", 'id="live"', "#live", "live-title", "kelly-values", ".reserved",
        'class="reserved"',
    ))


def test_kelly_matches_accepted_mock_table(tmp_path, monkeypatch, capsys):
    from test_paper_entry import kelly_report_capture

    _, edition, _, _, _, _, _, _ = kelly_report_capture(
        tmp_path, monkeypatch, capsys,
    )
    html = render_kelly_capture(tmp_path, edition, "mock-table")
    kelly = html.split('<section id="kelly"', 1)[1].split("</section>", 1)[0]
    assert re.findall(r'<th scope="col">([^<]+)</th>', kelly) == [
        "资产大类", "确认轮次", "有效收益率样本数", "胜率", "平均收益率",
        "盈亏比", "Kelly",
    ]
    assert kelly.count("<table") == 1
    assert 'tabindex="0" role="region" aria-label="资产大类统计，可横向滚动"' in kelly
    assert re.findall(r'<summary aria-controls="[^"]+">([^<]+)', kelly) == [
        "合成制造类", "Verified board group", "Empty class",
    ]
    assert re.findall(r"<details[^>]*>", kelly) == ['<details class="kelly-class">'] * 3
    assert all(rule in kelly for rule in (
        "inline-size:100%", "overflow-x:auto", "font-variant-numeric:tabular-nums",
        "padding:.65rem .8rem", "text-align:end", "min-block-size:43px",
    ))
    assert "未结算" in kelly and "确认轮次含零收益" in kelly
    assert_no_live_ui(html)


def test_kelly_order_detail_is_separate_from_group_metrics(
    tmp_path, monkeypatch, capsys,
):
    from test_paper_entry import kelly_report_capture

    _, edition, _, _, _, _, _, _ = kelly_report_capture(tmp_path, monkeypatch, capsys)
    html = render_kelly_capture(tmp_path, edition, "order-detail-rows")
    kelly = html.split('<section id="kelly"', 1)[1].split('</section>', 1)[0]
    assert re.findall(r'<th scope="col">([^<]+)</th>', kelly) == [
        "资产大类", "确认轮次", "有效收益率样本数", "胜率", "平均收益率",
        "盈亏比", "Kelly",
    ]
    groups = re.findall(r'<tbody>(.*?)</tbody>', kelly, re.S)
    assert len(groups) == 3
    ids = set()
    names = ("合成制造类", "Verified board group", "Empty class")
    for group, name in zip(groups, names):
        parent, detail = re.findall(r'(<tr\b.*?</tr>)', group, re.S)
        heading_id, detail_id, heading = re.search(
            r'<th scope="row" id="([^"]+)"><details class="kelly-class">'
            r'<summary aria-controls="([^"]+)">([^<]+)</summary></details></th>',
            parent,
        ).groups()
        assert len({heading_id, detail_id}) == 2
        assert not ids.intersection((heading_id, detail_id))
        ids.update((heading_id, detail_id))
        assert heading == name
        assert re.findall(r'<td>([^<]+)</td>', parent) == ["—"] * 6
        assert "模拟单明细" not in parent and "309987.SZ" not in parent
        assert f'id="{detail_id}"' in detail
        assert f'<td colspan="7" headers="{heading_id}">' in detail
        assert detail.count("<td ") == 1 and "模拟单明细" in detail
        if name == "合成制造类":
            assert all(value in detail for value in (
                "虚构样本科技（309987.SZ）", "未结算", "全部成交", "700 股",
                "均价 ¥27.35", "来源 2026-11-24 v02",
            ))
        else:
            assert "309987.SZ" not in detail and "未结算" not in detail
            assert "—" in detail
    assert kelly.count("309987.SZ") == 1
    assert_no_live_ui(html)


@pytest.mark.parametrize(
    "legacy_kelly",
    ["absent", "placeholder", "prior-display", "prior-table", "prior-v2"],
)
def test_verified_historical_reader_uses_current_kelly_table(
    tmp_path, monkeypatch, capsys, legacy_kelly,
):
    from datetime import timedelta

    from test_paper_entry import RELEASE, kelly_report_capture, private_input

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly
    from trend_v3.paper_report import display_bytes, refresh_report, verified_display

    root, edition, reader, cutoff, _, _, _, _ = kelly_report_capture(
        tmp_path, monkeypatch, capsys, minute=33,
    )
    report_day = cutoff.date().isoformat()
    preserved, section, body = reader.read_text().partition('<section id="kelly">')
    assert section
    navigation = (
        '<nav class="contents"><a href="#short">做空</a><a href="#long">做多</a>'
        '<a href="#live">实盘</a><a href="#simulation">模拟盘</a>'
        '<a href="#kelly">凯利胜率</a></nav>'
    )
    former_live = (
        '<section id="live" aria-labelledby="live-title">'
        '<h2 id="live-title">当前实盘持仓</h2><div class="reserved">未接入</div>'
        '</section>'
    )
    style = (
        "<style>\n.reserved {min-block-size:4.5rem}\n"
        ".kelly-values {display:grid}\n</style>"
    )
    historical = (
        style + navigation + '<main id="report">' + former_live + preserved
        + (section + body if legacy_kelly != "absent" else "") + "</main>"
    ).encode()
    reader.write_bytes(historical)
    info_path = edition / "report-verification.json"
    digest = hashlib.sha256(historical).hexdigest()
    info = json.loads(info_path.read_bytes()) | {"report_sha256": digest}
    private_input(edition, info_path.name, info)
    refresh_at = cutoff + timedelta(minutes=15)
    if legacy_kelly in ("prior-display", "prior-table", "prior-v2"):
        version = {
            "prior-table": "kelly-table-v1", "prior-v2": "kelly-table-v2",
        }.get(legacy_kelly)
        presentation = {"presentation": version} if version else {}
        original = edition / "reader-original.html"
        original.write_bytes(historical)
        original.chmod(0o600)
        source = frozen_report(root, report_day, "v01", RELEASE)
        previous = display_bytes(
            historical, None, report_day, "v01", with_kelly=True,
            kelly=report_kelly(root, edition, source, refresh_at), **presentation,
        )
        assert (b'<table class="kelly-stats">' in previous) == bool(presentation)
        if legacy_kelly == "prior-table":
            old_separator = b"#kelly details{border-block-start:1px solid var(--rule)}"
            assert old_separator in previous
        if legacy_kelly == "prior-v2":
            # Full synthetic display emitted by 6e8fa136, including the prior CSS.
            assert hashlib.sha256(previous).hexdigest() == (
                "42bfdf4236d0b73cfdbd7e437e4d5d5573ad191b78d2c3e3eec2c75579f7e15b"
            )
        reader.write_bytes(previous)
        manifest = {
            "report_date": report_day, "revision": "v01", "source": info["source"],
            "source_sha256": digest,
            "display_sha256": hashlib.sha256(previous).hexdigest(),
            "as_of": refresh_at.isoformat(), "kelly": True, **presentation,
        }
        private_input(edition, "paper-display.json", manifest)
        assert verified_display(root, info) == previous
        if legacy_kelly == "prior-v2":
            for updates, error in (
                ({"presentation": "kelly-table-v3"}, "state does not match"),
                ({"presentation": "kelly-table-v99"}, "presentation is unavailable"),
                ({"display_sha256": "0" * 64}, "state does not match"),
                ({"source_sha256": "0" * 64}, "source binding does not match"),
            ):
                with pytest.raises(ValueError, match=error):
                    verified_display(root, info, manifest=manifest | updates)
        migrated = render_kelly_capture(
            tmp_path, edition, "before-refresh", verified_reader=True,
        )
        assert_no_live_ui(migrated)
        assert '<table class="kelly-stats">' in migrated
        assert '<td>309987</td><td>700 股</td>' in migrated
        assert "min-block-size:43px" in migrated
        assert 'class="kelly-order-row"' in migrated

    result = refresh_report(root, report_day, RELEASE, refresh_at)
    assert result["kelly"] is True
    assert result["presentation"] == "kelly-table-v7"
    updated = reader.read_bytes()
    assert refresh_report(root, report_day, RELEASE, refresh_at) == result
    assert updated == reader.read_bytes() == verified_display(root, info)
    assert (edition / "reader-original.html").read_bytes() == historical
    html = render_kelly_capture(
        tmp_path, edition, "after-refresh", verified_reader=True,
    )
    assert html.encode() == updated
    assert '"#short"' in html and '"#long"' in html and "#simulation" in html
    assert_no_live_ui(html)
    assert "可开仓" in html and "观察中" in html
    assert "<td>309987</td><td>700 股</td>" in html
    assert '<table class="kelly-stats">' in html and "padding:.65rem .8rem" in html


def visual_kelly_board(report_day, observed, row_day):
    return {
        "report_date": report_day,
        "mode": "fresh",
        "attempted": True,
        "app": "趋势动物Pro",
        "page": "大类资产",
        "group": "金融资产",
        "coverage": "complete",
        "tail_seen": True,
        "board_api_calls": 0,
        "observed_at": observed.isoformat(),
        "page_timestamp": "later synthetic board",
        "head_evidence": "synthetic head",
        "tail_evidence": "synthetic tail",
        "header_count": 2,
        "rows": [
            {"name": "Verified board group", "strength": 55, "row_date": row_day},
            {"name": "Unrelated class", "strength": 32, "row_date": row_day},
        ],
    }


def test_previous_evening_board_preserves_settled_kelly_in_report(
    tmp_path, monkeypatch, capsys, delivery_host,
):
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from test_held_exit import later_edition, settle_stock_exit

    monkeypatch.setenv("HOME", str(tmp_path))
    with monkeypatch.context() as fixture:
        root, settled_at = settle_stock_exit(
            tmp_path, fixture, capsys, delivery_host, fee_delay=4,
        )
    evening = settled_at.astimezone(ZoneInfo("Asia/Taipei")).replace(
        hour=19, minute=0, second=0, microsecond=0,
    )
    cutoff = (evening + timedelta(days=1)).replace(hour=8, minute=30)
    assert settled_at < evening < cutoff
    projection, _, info = later_edition(
        tmp_path, root, cutoff, "4" * 40, "v3.3",
        board_proof=visual_kelly_board(
            cutoff.date().isoformat(), evening, evening.date().isoformat(),
        ),
    )
    assert info["report_date"] != test_paper_entry.DAY
    html = render_kelly_capture(tmp_path, projection.parent, "evening-kelly")
    kelly = html.split('id="kelly"', 1)[1].split("</section>", 1)[0]
    rows = re.findall(
        r'<summary aria-controls="[^"]+">Verified board group</summary>'
        r'</details></th>((?:<td>[^<]*</td>){6})',
        kelly,
    )
    assert rows == [
        "<td>1</td><td>1</td><td>0.00%</td><td>-7.00%</td><td>—</td><td>—</td>",
    ]
    assert kelly.count("费前亏损 140.00 USD") == 1
    assert "未接入" not in kelly
    simulation = html.split('id="simulation"', 1)[1].split("</section>", 1)[0]
    assert "US.ABC" not in simulation


@pytest.mark.parametrize(
    ("observed_at", "cutoff_time", "eligible"),
    [
        pytest.param("2040-02-01T08:00:00+00:00", "08:30", True, id="opening"),
        pytest.param("2040-02-01T15:59:59+08:00", "08:30", False, id="before-opening"),
        pytest.param("2040-01-31T19:00:00+08:00", "08:30", False, id="two-days-before"),
        pytest.param("2040-02-02T08:30:00+08:00", "08:30", True, id="at-cutoff"),
        pytest.param("2040-02-02T08:30:01+08:00", "08:30", False, id="after-cutoff"),
        pytest.param("2040-02-02T16:00:00+08:00", "16:00", False, id="next-window"),
        pytest.param("2040-02-03T08:00:00+08:00", "08:30", False, id="next-date"),
    ],
)
def test_kelly_board_observation_window_boundaries(
    tmp_path, monkeypatch, observed_at, cutoff_time, eligible,
):
    from datetime import datetime

    from test_held_exit import later_edition

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly

    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "store"
    report_day, release = "2040-02-02", "4" * 40
    cutoff = datetime.fromisoformat(f"{report_day}T{cutoff_time}:00+08:00")
    later = datetime.fromisoformat("2040-02-03T18:00:00+08:00")
    proof = visual_kelly_board(
        report_day, datetime.fromisoformat(observed_at), "2040-02-01",
    )
    projection, _, _ = later_edition(
        tmp_path, root, cutoff, release, "v3.3", board_proof=proof,
    )
    frozen = frozen_report(root, report_day, "v01", release)
    result = report_kelly(root, projection.parent, frozen, later)
    if eligible:
        assert result["groups"] == ["Verified board group", "Unrelated class"]
    else:
        assert result is None


def test_kelly_rejects_unverified_bound_board(tmp_path, monkeypatch):
    from datetime import datetime

    from test_held_exit import later_edition

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly

    report_day, release = "2040-02-02", "4" * 40
    cutoff = datetime.fromisoformat(f"{report_day}T08:30:00+08:00")
    observed = datetime.fromisoformat(f"{report_day}T08:00:00+08:00")
    proof = visual_kelly_board(report_day, observed, "2040-02-01")
    for name, overrides in (
        ("wrong-date", {"report_date": "2040-02-03"}),
        ("incomplete", {"coverage": "partial"}),
        ("count", {"header_count": 3}),
        ("wrong-edition", {"page_timestamp": "another board"}),
        ("duplicate-rows", {"rows": [proof["rows"][0]] * 2}),
        ("tampered", {}),
    ):
        home = tmp_path / name
        root = home / "store"
        monkeypatch.setenv("HOME", str(home))
        projection, _, _ = later_edition(
            home, root, cutoff, release, "v3.3", board_proof=proof | overrides,
        )
        frozen = frozen_report(root, report_day, "v01", release)
        if name == "tampered":
            board = projection.parent / "board-acquisition.json"
            board.write_bytes(board.read_bytes() + b"\n")
        if name == "incomplete":
            assert report_kelly(
                root, projection.parent, frozen, cutoff, allow_fallback=False,
            ) is None
            assert report_kelly(
                root, projection.parent, frozen, cutoff,
            )["groups"] == ["Verified board group", "Unrelated class"]
        else:
            assert report_kelly(root, projection.parent, frozen, cutoff) is None, name


def test_kelly_group_metrics_exclude_unsettled(tmp_path, monkeypatch, capsys):
    from datetime import timedelta

    from test_paper_entry import RELEASE, kelly_report_capture

    from trend_v3.kelly_ledger import Fill, KellyLedger, RoundIdentity
    from trend_v3.kelly_paper_source import frozen_report

    root, edition, _, cutoff, _, _, _, _ = kelly_report_capture(
        tmp_path, monkeypatch, capsys,
    )
    path = root / "kelly-paper/paper-kelly.sqlite"
    path.parent.mkdir(mode=0o700)
    ledger = KellyLedger.create(path)
    report = frozen_report(root, cutoff.date().isoformat(), "v01", RELEASE)
    for index, proceeds in enumerate(("1100", "950", "1000", "2000")):
        instrument = RoundIdentity(
            "synthetic-account", "SIMULATE", f"SZ.30996{index}", "long",
            "合成制造类", report.ref, "CNY",
        )
        ledger.record_fill(instrument, Fill(
            f"entry-{index}", (cutoff - timedelta(minutes=5)).isoformat(),
            "buy", "10", "1000", "synthetic-entry",
        ))
        round_id = ledger.record_fill(instrument, Fill(
            f"exit-{index}", (cutoff - timedelta(minutes=2)).isoformat(),
            "sell", "10", proceeds, "synthetic-exit",
        ))
        settled = cutoff + timedelta(seconds=1) if index == 3 else cutoff
        ledger.settle(
            round_id, event_key=f"settle-{index}", occurred_at=settled.isoformat(),
            receipt_ref="synthetic-settlement",
        )
        if index == 0:
            ledger.record_adjustment(
                round_id, event_key="later-cost", cash_adjustment="-400",
                occurred_at=(cutoff + timedelta(seconds=2)).isoformat(),
                receipt_ref="synthetic-cost",
            )
    html = render_kelly_capture(tmp_path, edition, "kelly-metrics")
    rows = dict(re.findall(
        r'<summary aria-controls="[^"]+">([^<]+)</summary></details></th>'
        r'((?:<td>[^<]*</td>){6})',
        html, re.S,
    ))
    assert re.findall(r"<td>([^<]+)</td>", rows["合成制造类"]) == [
        "3", "3", "33.33%", "1.67%", "2", "0.25",
    ]
    assert re.findall(r"<td>([^<]+)</td>", rows["Empty class"]) == [
        "0", "0", "—", "—", "—", "—",
    ]
    assert "虚构样本科技（309987.SZ）" in html and "未结算" in html


@pytest.mark.parametrize("complete_samples", [0, 1, None])
def test_simulated_kelly_class_expands_prior_day_open_trade(
    tmp_path, monkeypatch, capsys, complete_samples,
):
    from datetime import timedelta

    from test_paper_entry import RELEASE, kelly_report_capture

    from trend_v3.kelly_ledger import Fill, KellyLedger, RoundIdentity
    from trend_v3.kelly_paper_source import frozen_report

    root, edition, _, cutoff, _, _, _, _ = kelly_report_capture(
        tmp_path, monkeypatch, capsys,
    )
    if complete_samples is not None:
        path = root / "kelly-paper/paper-kelly.sqlite"
        path.parent.mkdir(mode=0o700)
        ledger = KellyLedger.create(path)
        date = cutoff.date().isoformat()
        origin = frozen_report(root, date, "v01", RELEASE)

        def settle(instrument, report_ref, at):
            identity = RoundIdentity(
                "fixture-verified-account", "SIMULATE", instrument, "long",
                "合成制造类", report_ref, "CNY",
            )
            ledger.record_fill(identity, Fill(
                f"{instrument}-open", (cutoff - timedelta(minutes=5)).isoformat(),
                "buy", "100", "1200", "fixture-entry-receipt",
            ))
            round_id = ledger.record_fill(identity, Fill(
                f"{instrument}-close", (cutoff - timedelta(minutes=3)).isoformat(),
                "sell", "100", "1200", "fixture-exit-receipt",
            ))
            ledger.settle(
                round_id, event_key=f"{instrument}-settle", occurred_at=at.isoformat(),
                receipt_ref="fixture-settlement-receipt",
            )

        # Filled and closed before cutoff, but settlement remains in the future.
        settle("SZ.309981", origin.ref, cutoff + timedelta(seconds=1))
        # A settled round from a different frozen report is outside the scope.
        settle("SZ.309982", f"{date}/v02/" + "e" * 64, cutoff)
        if complete_samples:
            settle("SZ.309983", origin.ref, cutoff)
    source = edition / "reader-projection.json"
    output = tmp_path / "daily-reader.html"
    result = subprocess.run(
        [sys.executable, str(RENDERER), str(source), str(output),
         "--report-revision", "v01"],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    kelly = output.read_text().split('<section id="kelly"', 1)[1].split(
        "</section>", 1,
    )[0]
    assert_no_live_ui(output.read_text())
    rows = re.findall(
        r'<details([^>]*)><summary aria-controls="[^"]+">([^<]+)</summary>'
        r'</details></th>(?:<td>[^<]*</td>){6}</tr><tr\b[^>]*>(.*?)</tr>',
        kelly, re.S,
    )
    assert [name for _, name, _ in rows] == [
        "合成制造类", "Verified board group", "Empty class",
    ]
    assert all(
        "open" not in attrs and "<details" not in body for attrs, _, body in rows
    )
    assert kelly.count("<details") == kelly.count("</details>") == 3
    first, *empty = [body for _, _, body in rows]
    expected = (
        "虚构样本科技（309987.SZ）", "700 股", "¥27.35", "未结算", "2026-11-24", "v02",
    )
    for value in expected:
        assert value in first
        assert all(value not in body for body in empty)
    selected_cells = re.search(r"</details></th>((?:<td>[^<]*</td>){6})", kelly)
    assert selected_cells is not None
    cells = re.findall(r"<td>([^<]+)</td>", selected_cells[1])
    expected_metrics = {
        None: ["—"] * 6,
        0: ["0", "0", "—", "—", "—", "—"],
        1: ["1", "1", "0.00%", "0.00%", "—", "—"],
    }
    assert cells == expected_metrics[complete_samples]
    assert "此范围无交易轮次" not in kelly
    assert not any(
        secret in kelly for secret in ("paper-a", "scheduled-tab", "_evidence")
    )
    mismatched = tmp_path / "mismatched-reader.html"
    result = subprocess.run(
        [sys.executable, str(RENDERER), str(source), str(mismatched),
         "--report-revision", "v02"],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    mismatched_html = mismatched.read_text()
    assert "<table class=\"kelly-stats\">" not in mismatched_html
    assert_formal_records(mismatched_html)


def test_simulation_requires_matching_current_report_revision(tmp_path):
    from test_hourly_collection import control

    report = complete_report()
    report["paper_entry"] = {
        "schema": "trend-v3-paper-entry.v1",
        "date": report["date"],
        "report_version": "v01",
        "results": [
            {"code": "US.ABC", "state": "pending", "order": "private-order"},
        ],
        "skipped": [],
    }
    for name, revision in (
        ("missing", None), ("mismatched", "v02"), ("unknown", "UNKNOWN"),
    ):
        html = render(tmp_path, report, name, report_revision=revision)
        assert_formal_records(html)
        assert "US.ABC" not in html

    report["paper_entry"]["report_version"] = "v02"
    html = render(tmp_path, report, "matching", report_revision="v02")
    simulation = html.split('id="simulation"', 1)[1].split("</section>", 1)[0]
    assert "US.ABC · 待执行" in simulation
    assert "未接入" not in simulation
    assert "private-order" not in html
    assert control().render_html(report, report_revision="v02") == html
    state = tmp_path / "state.json"
    control().initialize(state, report)
    delivered = tmp_path / "delivered.html"
    delivered.write_text(html, encoding="utf-8")
    confirm = [
        sys.executable, str(SKILL / "collection.py"), "confirm",
        str(tmp_path / "matching.json"), "--state", str(state),
        "--local", str(tmp_path / "matching.html"), "--delivered", str(delivered),
    ]
    mismatch = subprocess.run(confirm, capture_output=True, text=True, timeout=10)
    assert mismatch.returncode == 2
    assert "publication readback mismatch" in mismatch.stderr
    verified = subprocess.run(
        confirm + ["--report-revision", "v02"],
        capture_output=True, text=True, timeout=10,
    )
    assert verified.returncode == 0, verified.stderr
    assert json.loads(verified.stdout) == {"publication_verified": True}

    report["paper_entry"]["report_version"] = "UNKNOWN"
    assert_formal_records(
        render(tmp_path, report, "unknown-both", report_revision="UNKNOWN")
    )


def test_signal_board_hit_renders_direct_without_watch_upgrade(tmp_path):
    from test_signal_board_search import fixture

    payload = fixture()
    payload["board"]["groups"] = [dict(name="弱类", strength=20)]
    payload["group_markets"][0]["group"] = "弱类"
    payload["memberships"] = [dict(payload["memberships"][0], group="弱类")]
    signal = payload["boards"][0]
    signal.update(
        board_id="cold-us", title="美股凉转寒", direction="short", label="凉转寒"
    )
    signal["members"][0].update(labels=["凉转寒"], name="合成一号")
    signal["members"].append(
        dict(
            signal["members"][0],
            instrument_id="unknown",
            code="UNKNOWN-MEMBER",
            name="无归属",
        )
    )
    data = {
        "date": "2026-11-25",
        "board_date": "2026-11-24",
        "board_version": "2026-11-25",
        "cutoff": payload["cutoff"],
        "signal_search": payload,
        "short": [
            dict(
                seat=1,
                name="弱类",
                board_strength="20",
                direct=[
                    dict(
                        instrument_id="p1",
                        code="ONE",
                        market="US",
                        instrument_type="stock",
                        name="合成一号",
                        data_date="2026-11-24",
                        trend="冻",
                        direct_verified=True,
                        signal_events=["凉转寒"],
                    )
                ],
            )
        ],
    }
    html = render(tmp_path, data, "signal-hit")
    assert "美股凉转寒 · 凉转寒 · 数据日 2026-11-24" not in html
    assert html.count("合成一号") == 1
    assert '<span class="reader-marker">直属</span>' in html
    assert "应建观察仓" not in html and "UNKNOWN-MEMBER" not in html
    assert "冻" in html

    data["board_version"] = "other-edition"
    html = render(tmp_path, data, "signal-wrong-edition")
    assert "信号榜：" not in html

    data["board_version"] = "2026-11-25"
    from copy import deepcopy

    for change in ["stale-card", "lookup-conflict", "market-target"]:
        revised = deepcopy(data)
        asset = revised["short"][0]["direct"][0]
        if change == "stale-card":
            asset["data_date"] = "2026-11-20"
        elif change == "lookup-conflict":
            asset.update(platform_match_verified=True)
            revised["short"][0]["searchable"] = [
                dict(asset, lookup="miss", platform_match_verified=False)
            ]
        else:
            revised["signal_search"]["targets"] = {"US": "2026-11-20"}
        html = render(tmp_path, revised, "signal-" + change)
        assert "信号榜：" not in html, change


def test_daily_reader_displays_reconciled_orders(tmp_path):
    from datetime import timedelta

    from test_paper_entry import (
        OPEN,
        PREOPEN,
        approval,
        make_service,
        prepare,
        retry_reply,
    )

    service = make_service(tmp_path)
    plan = prepare(service, "ABC")
    service.approve(plan["id"], approval(plan), now=PREOPEN)
    service.broker.reply = {
        "state": "cancelled",
        "id": "private-original",
        "filled": 40,
        "filled_notional": "400",
    }
    service.submit(plan["id"], now=OPEN)
    service.broker.accounts["paper-us"]["positions"] = [
        {
            "code": "US.ABC",
            "currency": "USD",
            "quantity": "40",
            "notional": "480",
            "mark": "12",
        }
    ]
    service.broker.reconciled = service.broker.reply
    (terminal,) = service.reconcile(plan["id"], now=OPEN + timedelta(seconds=1))
    at = OPEN + timedelta(seconds=2)
    assert service.approve(plan["id"], retry_reply(plan, terminal, at, 60), now=at)
    service.broker.reply = TimeoutError()
    service.submit(plan["id"], now=at, retry=True)
    service.broker.reconciled = None
    service.reconcile(plan["id"], now=at)
    paper = service.status(now=at)
    assert len(paper["results"]) == 2
    assert paper["results"][0]["filled"] == 40
    assert paper["results"][1]["filled"] is None
    paper["report_version"] = paper["holdings"]["report_version"] = "v02"
    html = render(
        tmp_path,
        {"date": plan["date"], "paper_entry": paper},
        "holdings-current",
        report_revision="v02",
    )
    section = html.split('id="simulation"', 1)[1].split('<section id="kelly"', 1)[0]
    assert section.count("<td>ABC</td>") == 1
    assert "40 股" in section and "US$10.00" in section and "+US$80.00" in section
    assert all(
        text not in section
        for text in ("申请数量", "记录 1", "private-original", "TV3")
    )
    extra = tmp_path / "more-orders"
    extra.mkdir()
    service = make_service(extra)
    plan = prepare(service, "LIVE", "PART", "DONE", "DENY")
    selected = [line for line in plan["lines"] if line["code"] != "US.DENY"]
    assert service.approve(plan["id"], approval(plan, selection=selected), now=PREOPEN)
    assert [row["approved"] for row in service.status(now=PREOPEN)["results"]] == [
        100,
        100,
        100,
        None,
    ]
    for code, state, filled in (
        ("US.LIVE", "active", 0),
        ("US.PART", "active", 7),
        ("US.DONE", "filled", 100),
    ):
        service.broker.reply = {
            "state": state,
            "id": "private-" + code,
            "filled": filled,
        }
        service.submit(
            plan["id"],
            now=OPEN,
            item=next(line["item"] for line in plan["lines"] if line["code"] == code),
        )
    service.submit(plan["id"], now=OPEN)
    service.broker.accounts["paper-us"]["positions"] = [
        {
            "code": code,
            "currency": "USD",
            "quantity": qty,
            "notional": str(int(qty) * 20),
        }
        for code, qty in (("US.PART", "7"), ("US.DONE", "100"))
    ]
    service.reconcile(plan["id"], now=OPEN)
    paper = service.status(now=OPEN)
    states = {row["code"]: row for row in paper["results"]}
    assert states["US.PART"]["filled"] == 7 and states["US.PART"]["active"] is True
    assert states["US.DONE"]["filled"] == 100 and states["US.DONE"]["active"] is False
    assert states["US.DENY"]["state"] == "pending"
    assert states["US.DENY"]["reason"] == "awaiting_late_confirmation"
    paper["report_version"] = paper["holdings"]["report_version"] = "v02"
    html = render(
        tmp_path,
        {"date": plan["date"], "paper_entry": paper},
        "subset-holdings",
        report_revision="v02",
    )
    assert (
        "7 股" in html
        and "100 股" in html
        and "<td>LIVE</td>" not in html
        and "<td>DENY</td>" not in html
    )
    assert len(service.broker.orders) == 3


def test_verified_own_event_without_previous(tmp_path):
    """Normal CLI consumes hashed own events without inferring prior temperature."""
    from copy import deepcopy

    base = freshness_report()
    asset = base["long"][0]["searchable"][0]
    asset.update(data_date="2026-11-22", signal_events=[], watch_eligible=False)
    base["board_version"] = "2026-11-23"
    prefix = "/long/0/searchable/0/"
    source = "_evidence/2026-11-23/v01/visual-observations.json#stock_details[0]"
    base["collection"]["evidence"][prefix + "trend"].update(
        source=source, version="2026-11-23"
    )
    for case in (
        "current",
        "identity",
        "market",
        "day",
        "version",
        "product",
        "digest",
        "board-only",
        "unrelated-proof",
        "conflict",
        "escape",
    ):
        root = tmp_path / case / "v01"
        root.mkdir(parents=True)
        report = deepcopy(base)
        own = dict(
            identity="btc",
            code="BTC",
            name="合成比特币",
            market="CRYPTO",
            instrument_type="spot",
            data_date="2026-11-22",
            temperature="热",
            previous_temperature=None,
            labels=["温转热", "市值龙头"],
        )
        if case in ("identity", "market"):
            own[case] = "other"
        if case == "day":
            own["data_date"] = "2026-11-20"
        if case == "product":
            own["instrument_type"] = "other"
        if case == "board-only":
            own["labels"] = ["市值龙头"]
        raw = json.dumps(dict(stock_details=[own]), ensure_ascii=False)
        (root / "visual-observations.json").write_text(raw)
        draft = dict(
            date=base["date"],
            board=dict(version="2026-11-23"),
            sources=dict(visual=source.split("#")[0]),
            source_sha256=dict(visual=hashlib.sha256(raw.encode()).hexdigest()),
            field_records=dict(
                R1=dict(source=source, version="2026-11-23", record=own)
            ),
            instruments=[
                dict(
                    id="btc",
                    code="BTC",
                    market="CRYPTO",
                    instrument_type="spot",
                    data_date="2026-11-22",
                    field_refs=dict(labels="R1"),
                )
            ],
        )
        if case == "digest":
            draft["source_sha256"]["visual"] = "0" * 64
        if case == "version":
            draft["field_records"]["R1"]["version"] = "old"
        if case == "escape":
            draft["sources"]["visual"] = "../../visual-observations.json"
        if case == "unrelated-proof":
            report["collection"]["evidence"][prefix + "signal_events"] = dict(
                report["collection"]["evidence"][prefix + "trend"],
                identity="other",
                value=[],
            )
        if case == "conflict":
            report["collection"]["evidence"][prefix + "signal_events"] = dict(
                report["collection"]["evidence"][prefix + "trend"], value=[]
            )
        (root / "selection-draft.json").write_text(json.dumps(draft))
        (root / "reader-projection.json").write_text(json.dumps(report))
        run = subprocess.run(
            [
                sys.executable,
                str(RENDERER),
                str(root / "reader-projection.json"),
                str(root / "out.html"),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if case in ("conflict", "escape", "digest"):
            assert run.returncode == 2 and "own-event" in run.stderr
            continue
        assert run.returncode == 0, run.stderr
        card = reader_cards((root / "out.html").read_text())["BTC"]
        expected = "温转热" if case in ("current", "unrelated-proof") else "待查"
        assert f'<dd class="reader-event">{expected}</dd>' in card
        assert "应建观察仓" not in card

        if case == "current":
            assessed = subprocess.run(
                [
                    sys.executable,
                    str(SKILL / "collection.py"),
                    "assess",
                    str(root / "reader-projection.json"),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            assert assessed.returncode == 0, assessed.stderr
            pending = json.loads(assessed.stdout)["pending"]
            assert not any("BTC" in p and "特殊信号" in p for p in pending)

            import shutil

            revision = root.parent / "v02"
            revision.mkdir()
            for original in root.glob("*.json"):
                shutil.copyfile(original, revision / original.name)
            replay = subprocess.run(
                [
                    sys.executable,
                    str(RENDERER),
                    str(revision / "reader-projection.json"),
                    str(revision / "compat.html"),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            assert replay.returncode == 0, replay.stderr
            assert (
                '<dd class="reader-event">温转热</dd>'
                in reader_cards((revision / "compat.html").read_text())["BTC"]
            )

            namesake_report = deepcopy(report)
            namesake = dict(
                asset, instrument_id="namesake", market="US", data_date="2026-11-20"
            )
            namesake_report["long"][0]["related"] = [namesake]
            (root / "reader-projection.json").write_text(json.dumps(namesake_report))
            scoped = subprocess.run(
                [
                    sys.executable,
                    str(RENDERER),
                    str(root / "reader-projection.json"),
                    str(root / "namesake.html"),
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            assert scoped.returncode == 0, scoped.stderr
            cells = re.findall(
                r'<dd class="reader-event">(.*?)</dd>',
                (root / "namesake.html").read_text(),
            )
            assert "温转热" in cells and "待查" in cells


def test_pinned_paper_renderer_ignores_environment_shadow(tmp_path):
    import os

    from trend_v3.paper_report import simulation_section

    shadow = tmp_path / "shadow"
    shadow.mkdir()
    (shadow / "paper_public.py").write_text('raise RuntimeError("foreign renderer")')
    package = shadow / "trend_v3"
    package.mkdir()
    (package / "__init__.py").write_text('raise RuntimeError("foreign package")')
    paper = {
        "schema": "trend-v3-paper-entry.v1",
        "date": "2040-01-01",
        "report_version": "v02",
        "results": [
            {
                "code": "US.ABC",
                "state": "active",
                "filled": 7,
                "remaining": 93,
                "quantity": 100,
                "direction": "long",
                "active": True,
            }
        ],
        "skipped": [],
    }
    source, output = tmp_path / "report.json", tmp_path / "reader.html"
    source.write_text(json.dumps({"date": "2040-01-01", "paper_entry": paper}))
    run = subprocess.run(
        [
            sys.executable,
            str(RENDERER),
            str(source),
            str(output),
            "--report-revision",
            "v02",
        ],
        cwd=shadow,
        env=os.environ | {"PYTHONPATH": str(shadow)},
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    html = output.read_text()
    assert "US.ABC · 部分成交 · 已成交 7 · 剩余 93" in html
    assert "做多 · 申请数量 100" in html
    assert simulation_section(paper, "2040-01-01", "v02") in html


def test_reader_omits_unapproved_narratives(tmp_path):
    # Input prose must have no publication slot, including formerly fixed notes.
    canaries = [f'UNAPPROVED-{i}' for i in range(12)]
    group = dict(seat=1, name='合成甲类', board_strength='3',
                 coverage_note=canaries[0], direct_partial_note=canaries[1],
                 direct_note=canaries[2], searchable_note=canaries[3],
                 related_note=canaries[4], direct=[dict(
                     code='TEST-A', name='合成甲', direct_verified=True,
                     trend='寒', signal='凉转寒', strength='12',
                     reason=canaries[5], local_strength_reason=canaries[6],
                     signal_sources=[dict(title=canaries[7], label=canaries[8],
                                          data_date='2040-02-28')])])
    html = render(tmp_path, dict(date='2040-02-29', short=[group],
                                short_note=canaries[9], long_note=canaries[10]),
                  'no-prose')
    for text in canaries + ['成员范围待查', '信号搜索覆盖待核',
                            '字段缺失或无效', '品种证据待核']:
        assert text not in html
    assert '<dd>寒</dd>' in html
    assert '<dd class="reader-event">凉转寒</dd>' in html
    assert '<dd>12 / 100</dd>' in html
    assert '<dd>待核</dd>' in html
    assert 'reader-marker">直属</span>' in html
    assert_formal_records(html)


def test_reader_approved_expanded_class_and_card(tmp_path):
    # v1 reader contract: changing these words/slots requires Ray's explicit
    # approval of the actual wording and placement, independent of input keys.
    html = render(tmp_path, dict(date='2040-02-29', short=[dict(
        seat=1, name='合成甲类', board_strength='3', direct=[dict(
            code='TEST-A', name='合成甲', direct_verified=True,
            platform_match_verified=True, trend='寒', signal='凉转寒',
            strength='12', local_strength='0')])]), 'approved-slots')
    region = re.search(r'<details class="class-row".*?</details>', html, re.S)[0]
    expected = '''<details class="class-row" open><summary>
    <span class="chevron" aria-hidden="true"></span>
    <span class="class-name">合成甲类</span>
    <span class="stat"><span class="stat-label">组内排名</span>
    <span class="number">01</span></span>
    <span class="stat"><span class="stat-label">强度</span>
    <span class="number">3</span></span>
    </summary><div class="ledger"><p class="data-date">大类数据日期 待核</p>
    <div class="asset-group"><h3>大类直属</h3><ul class="asset-list" role="list">
    <li class="asset reader-card"><article class="reader-surface waiting">
    <h4 class="reader-name">TEST-A <span>· 合成甲</span></h4>
    <p class="data-date">行情截至 待核 <span class="freshness">日期待核</span></p>
    <p class="reader-markers"><span class="reader-marker">直属</span> ·
    <span class="reader-marker">趋势动物可查</span></p>
    <dl class="reader-metrics"><div><dt>当前趋势</dt><dd>寒</dd></div>
    <div><dt>特殊信号</dt><dd class="reader-event">凉转寒</dd></div>
    <div><dt>全局强度</dt><dd>12 / 100</dd></div>
    <div><dt>同品种强度</dt><dd>0 / 100</dd></div></dl></article></li></ul></div>
    <div class="asset-group"><h3>趋势动物里面能够查到</h3>
    <p class="empty-direct">暂无已核实的平台精确匹配标的。</p></div>
    <div class="asset-group"><h3>相关的标的</h3>
    <p class="empty-direct">暂无其他有据关联的标的。</p></div>
    </div></details>'''
    assert Markup(region).events == Markup(expected).events


def test_direction_summary_uses_frozen_threshold_rows_and_row_dates(tmp_path):
    def row(name, strength, **fields):
        return {
            "name": name, "strength": strength, "source": "frozen-board-frame"
        } | fields

    def summaries(html, direction):
        panel = html.split(f'id="{direction}"', 1)[1].split("</section>", 1)[0]
        return {
            name: summary
            for summary in re.findall(r"<summary>(.*?)</summary>", panel, re.S)
            for name in re.findall(r'<span class="class-name">([^<]+)</span>', summary)
        }

    report = {
        "date": "2026-12-04",
        "selection_mode": "threshold-v1",
        "board_date": None,
        "board_version": "board-v1",
        "cutoff": "2026-12-03T20:15:00+08:00",
        "short": [{"name": "港股", "seat": 1, "board_strength": "13"}],
        "long": [{
            "name": "边界多类", "seat": 1, "board_strength": "81",
            "data_date": "2026-12-04",
        }],
        "collection": {
            "targets": {"CRYPTO": "2026-12-03", "HK": "2026-12-03"},
            "target_evidence": {
                "CRYPTO": {
                    "state": "verified", "kind": "continuous",
                    "report_date": "2026-12-04", "basis_date": "2026-12-03",
                    "source": "fixture continuous calendar",
                }
            },
            "parent_board": {
                "state": "verified", "complete": False,
                "source": "frozen financial-assets board",
                "observed_at": "2026-12-03T19:08:00+08:00",
                "page_timestamp": "2026-12-03T19:00:00+08:00",
                "group": "金融资产", "version": "board-v1", "row_count": 20,
                "groups": [
                    row("边界多类", "80.00"),
                    row(
                        "港股", 13, row_date="2026-12-02", market="HK",
                        source="frozen authorized provider gap response",
                    ),
                    row("BTC", 0, row_date="2026-12-02", market="CRYPTO"),
                    row("边界空类", 20, row_date="2026-12-03", market="CRYPTO"),
                    row("未来日", 85, row_date="2026-12-04"),
                    row("无效日", 87, row_date="2026-11-31"),
                    row("日期冲突", 90, row_date="2026-12-02"),
                    row("未知强度", None, local_strength=95),
                    row("未知来源", 99, source=None),
                    row("同名冲突", 95),
                    row("同名冲突", 5),
                    row("中段", 50),
                    row("错版", 100, version="other-board"),
                    row("截至后", 100, observed_at="2026-12-04T07:13:00+08:00"),
                ],
            },
        },
    }
    btc_detail = {
        "name": "BTC", "state": "verified", "version": "board-v1",
        "source": "retained BTC detail frame",
        "observed_at": "2026-12-04T09:31:00+08:00",
        "page_timestamp": "2026-12-04T09:30:00+08:00",
        "update_date": "2026-12-03", "local_strength": 92,
    }
    conflict = btc_detail | {
        "name": "日期冲突",
        "observed_at": "2026-12-03T20:00:00+08:00",
    }
    report["collection"]["class_update_dates"] = [
        btc_detail,
        conflict,
        conflict | {"update_date": "2026-12-02", "source": "conflicting detail"},
    ]

    old_html = render(tmp_path, report, "partial-frozen-board")
    short = summaries(old_html, "short")
    long = summaries(old_html, "long")
    assert list(short) == ["BTC", "港股", "边界空类"]
    assert list(long) == ["日期冲突", "无效日", "未来日", "边界多类"]
    assert '<span class="number">0</span>' in short["BTC"]
    assert "更新日期 2026-12-02 · 待更新" in short["BTC"]
    assert "更新日期 2026-12-02" in short["港股"]
    assert "待更新" not in short["港股"]
    assert "更新日期 2026-12-03" in short["边界空类"]
    assert "待更新" not in short["边界空类"]
    assert '<span class="number">20</span>' in short["边界空类"]
    assert '<span class="number">80.00</span>' in long["边界多类"]
    for summary in long.values():
        assert "行情日待核" in summary
        assert "更新日期" not in summary
    assert "组内排名" not in old_html
    assert "数据收集中" in old_html and "数据已完备" not in old_html
    assert "frozen-board-frame" not in old_html

    report["cutoff"] = "2026-12-04T09:35:00+08:00"
    later = summaries(render(tmp_path, report, "later-detail"), "short")["BTC"]
    assert "更新日期 2026-12-03" in later
    assert "待更新" not in later
    assert "09:30" not in later and "2026-12-04" not in later
    assert '<span class="number">0</span>' in later
    assert '<span class="number">92</span>' not in later

    parent = report["collection"]["parent_board"]
    parent["groups"] = parent["groups"][:4]
    parent.update(complete=True, row_count=4)
    complete = render(tmp_path, report, "complete-frozen-board")
    btc = summaries(complete, "short")["BTC"]
    assert "组内排名" in btc and '<span class="number">01</span>' in btc
    assert "数据收集中" in complete

    parent["source"] = None
    rejected = summaries(render(tmp_path, report, "unverified-board"), "short")
    assert list(rejected) == ["港股"]
    assert "行情日待核" in rejected["港股"]


def test_display_only_class_preserves_original_card_bindings(monkeypatch):
    monkeypatch.syspath_prepend(str(SKILL))
    from render_report import render as render_candidate

    report, _ = test_paper_entry.report("MATCH", "WATCH", short=True)
    day, data_day = test_paper_entry.DAY, test_paper_entry.DATA_DAY
    report.update(
        selection_mode="threshold-v1", cutoff=f"{day}T08:30:00+08:00",
    )
    group = report["short"][0]
    group["board_strength"] = "13"
    report["collection"]["parent_board"] = {
        "state": "verified", "complete": True, "version": "v1",
        "source": "independently frozen financial-assets board",
        "data_date": data_day, "observed_at": f"{day}T08:00:00+08:00",
        "row_count": 2,
        "groups": [
            {"name": group["name"], "strength": 13, "row_date": data_day},
            {"name": "BTC", "strength": 0, "row_date": "2026-11-22"},
        ],
    }
    frozen = deepcopy(report)
    html = render_candidate(
        report,
        TEMPLATE.read_text(),
        favorite_card_paths={"/short/0/direct/0"},
        favorite_heat={
            ("US", "stock", "MATCH"): ("MATCH", 64, 61),
            ("US", "stock", "WATCH"): ("WATCH", 84, 81),
        },
        instrument_heat={(("US", "stock", "WATCH"), "WATCH", data_day): "47"},
    )
    assert report == frozen
    rows = re.findall(r'<details class="class-row".*?</details>', html, re.S)
    btc, original = rows
    assert '<span class="class-name">BTC</span>' in btc
    assert '<span class="number">01</span>' in btc
    assert 'class="reader-card"' not in btc and "reader-name" not in btc
    assert '<span class="number">02</span>' in original
    assert '<span class="class-name">Verified board group</span>' in original
    card_rows = re.findall(r'<li class="asset reader-card">.*?</li>', original, re.S)
    cards = {
        re.search(r'<h4 class="reader-name">(\S+)', card)[1]: card
        for card in card_rows
    }
    assert set(cards) == {"MATCH", "WATCH"}
    assert "<dt>相对热度</dt><dd>64</dd>" in cards["MATCH"]
    assert "<dt>标的热度</dt><dd>61</dd>" in cards["MATCH"]
    assert "<dt>相对热度</dt><dd>待核</dd>" in cards["WATCH"]
    assert "<dt>标的热度</dt><dd>47</dd>" in cards["WATCH"]
    assert "<dd>84</dd>" not in original and "<dd>81</dd>" not in original
    assert '<dd class="reader-event">凉转寒</dd>' in cards["MATCH"]


def test_holdings_group_by_market_show_only_four_columns(tmp_path):
    paper = {
        "schema": "trend-v3-paper-entry.v1",
        "date": "2040-01-01",
        "report_version": "v02",
        "results": [],
        "skipped": [],
        "holdings": {
            "schema": "trend-v3-paper-holdings.v1",
            "date": "2040-01-01",
            "report_version": "v02",
            "positions": [
                {
                    "code": code,
                    "market": market,
                    "product": product,
                    "currency": currency,
                    "quantity": quantity,
                    "average_entry": price,
                    "unrealized_pnl": pnl,
                }
                for code, market, product, currency, quantity, price, pnl in (
                    ("BTC", "CRYPTO", "crypto", "USD", "0.025", "64000", "80"),
                    ("US.AAPL", "US", "stock", "USD", "100", "180", "250"),
                    ("HK.00700", "HK", "stock", "HKD", "-100", "400", "-350"),
                    ("SH.600519", "CN", "stock", "CNY", "100", "1480", "0"),
                    ("HK.HSI", "HK", "future", "HKD", "1", None, None),
                )
            ],
        },
    }
    html = render(
        tmp_path,
        {"date": "2040-01-01", "paper_entry": paper},
        "holdings",
        report_revision="v02",
    )
    section = html.split('id="simulation"', 1)[1].split('<section id="kelly"', 1)[0]
    for name in ("加密货币", "美股", "港股", "A股", "香港期货"):
        assert name in section
    assert (
        re.findall(r"<th\b[^>]*>(.*?)</th>", section)
        == ["标的", "持仓数量", "开仓均价", "持仓盈亏"] * 5
    )
    assert "0.025 BTC" in section and "−100 股" in section and "1 张" in section
    assert "+US$80.00" in section and "−HK$350.00" in section and "¥0.00" in section
    assert "—" in section and "申请数量" not in section and "记录 1" not in section
    assert "#simulation .holdings" in html


def test_openable_and_holding_heat_in_published_report(monkeypatch):
    monkeypatch.syspath_prepend(str(SKILL))
    from render_report import render as render_candidate

    day, edition = "2026-11-30", "v01"
    openable = {
        "code": "300628.SZ",
        "name": "亿联网络",
        "instrument_id": "307745",
        "market": "CN",
        "instrument_type": "stock",
        "trend": "热",
        "strength": 89,
        "local_strength": 77,
        "direct_verified": True,
    }
    other = openable | {
        "code": "300555.SZ",
        "name": "观察样例",
        "instrument_id": "2",
        "strength": 93,
    }
    holdings = {
        "schema": "trend-v3-paper-holdings.v1",
        "date": day,
        "report_version": edition,
        "positions": [
            {
                "code": "SZ.300333",
                "market": "CN",
                "product": "stock",
                "currency": "CNY",
                "quantity": "-2",
                "average_entry": "20",
                "unrealized_pnl": "0",
            }
        ],
    }
    projection = {
        "date": day,
        "long": [{"name": "合成类", "seat": 1, "direct": [openable, other]}],
        "paper_entry": {
            "schema": "trend-v3-paper-entry.v1",
            "date": day,
            "report_version": edition,
            "results": [],
            "skipped": [],
            "holdings": holdings,
        },
    }
    heat = {
        ("CN", "stock", "300628.SZ"): ("307745", 84, 99),
        ("CN", "stock", "300333.SZ"): (None, None, 0),
    }
    html = render_candidate(
        projection,
        TEMPLATE.read_text(),
        report_revision=edition,
        favorite_heat=heat,
        favorite_card_paths={"/long/0/direct/0"},
    )
    assert re.findall(r'<h4 class="reader-name">(\S+)', html) == [
        "300555.SZ",
        "300628.SZ",
    ]
    other_card, target = re.findall(
        r'<li class="asset reader-card">.*?</li>', html, re.S
    )
    assert "<dt>全局强度</dt><dd>93 / 100</dd>" in other_card
    assert "<dt>同品种强度</dt><dd>77 / 100</dd>" in other_card
    assert "<dt>相对热度</dt><dd>84</dd>" in target
    assert "<dt>标的热度</dt><dd>99</dd>" in target
    assert "<dt>当前趋势</dt><dd>热</dd>" in target
    assert "全局强度" not in target
    simulation = html.split('id="simulation"', 1)[1].split('id="kelly"', 1)[0]
    assert re.findall(r"<th\b[^>]*>(.*?)</th>", simulation) == [
        "标的",
        "持仓数量",
        "开仓均价",
        "持仓盈亏",
    ]
    assert re.search(r"<td>300333<br>.*?相对热度 待核.*?标的热度 0.*?</td>", simulation)
    assert "−2 股" in simulation


def test_heat_matches_verified_market_aliases(monkeypatch):
    monkeypatch.syspath_prepend(str(SKILL))
    from render_report import render as render_candidate

    cn = {
        "code": "300628.SZ",
        "name": "沪深样例",
        "market": "A股",
        "instrument_type": "stock",
        "instrument_id": 307745,
        "trend": "热",
        "data_date": "2026-11-30",
        "strength": 89,
        "local_strength": 71,
        "direct_verified": True,
    }
    hk = cn | {
        "code": "0700.HK",
        "name": "港股样例",
        "market": "港股",
        "instrument_id": "12345",
    }
    us = cn | {
        "code": "BRK.B.US",
        "name": "美股样例",
        "market": "美国股票",
        "instrument_id": "67890",
    }
    foreign = cn | {"code": "600001.SZ", "name": "交易所冲突", "instrument_id": "42"}
    other = cn | {"code": "000001.SZ", "name": "身份冲突", "instrument_id": "999"}
    bad_market = hk | {"code": "0701.US", "name": "市场冲突", "instrument_id": "27"}
    stale = us | {"code": "AAPL.US", "instrument_id": "12", "data_date": "2026-11-27"}
    unknown = us | {"code": "MSFT.US", "instrument_id": "13", "data_date": None}
    report = {
        "date": "2026-12-01",
        "long": [
            {
                "name": "合成类",
                "seat": 1,
                "direct": [cn, hk, us, foreign, other, bad_market, stale, unknown],
            }
        ],
    }
    heat = {
        ("CN", "stock", "300628.SZ"): ("307745", 84, 99),
        ("HK", "stock", "00700"): ("12345", None, 57),
        ("US", "stock", "BRK.B"): ("67890", 0, None),
        ("CN", "stock", "600001.SZ"): ("42", 80, 70),
        ("CN", "stock", "000001.SZ"): ("101", 66, 67),
        ("HK", "stock", "00701"): ("27", 60, 68),
        ("US", "stock", "AAPL"): ("12", 74, 89),
        ("US", "stock", "MSFT"): ("13", 71, 85),
    }
    applicable = {key: "2026-11-30" for key in heat}
    html = render_candidate(
        report,
        TEMPLATE.read_text(),
        favorite_heat=heat,
        favorite_target_days=applicable,
    )
    cards = {
        re.search(r'<h4 class="reader-name">(\S+)', card)[1]: card
        for card in re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
    }
    assert "<dt>相对热度</dt><dd>84</dd>" in cards["300628.SZ"]
    assert "<dt>标的热度</dt><dd>99</dd>" in cards["300628.SZ"]
    assert "<dt>相对热度</dt><dd>待核</dd>" in cards["0700.HK"]
    assert "<dt>标的热度</dt><dd>57</dd>" in cards["0700.HK"]
    assert "<dt>相对热度</dt><dd>0</dd>" in cards["BRK.B.US"]
    for code in ("AAPL.US", "MSFT.US"):
        assert "<dt>相对热度</dt><dd>待核</dd>" in cards[code]
        assert "<dt>标的热度</dt><dd>待核</dd>" in cards[code]
    for code in ("600001.SZ", "000001.SZ", "0701.US"):
        assert "<dt>全局强度</dt>" in cards[code]
        assert "相对热度" not in cards[code]


@pytest.mark.parametrize(
    "report_day,data_day,basis_day",
    [
        ("2026-12-01", "2026-11-30", "2026-11-30"),
        ("2026-11-30", "2026-11-27", "2026-11-29"),
    ],
    ids=["previous-evening", "friday-to-monday"],
)
def test_previous_evening_report_displays_verified_instrument_heat(
    tmp_path,
    report_day,
    data_day,
    basis_day,
):
    edition = "v01"
    cutoff = f"{data_day}T19:11:55+08:00"
    capture = tmp_path / report_day / edition
    capture.mkdir(parents=True, mode=0o700)
    frames = capture.parent / "frames"
    frames.mkdir(mode=0o700)
    frame = frames / "official-row.png"
    frame.write_bytes(b"retained fixture row showing market-relative value")
    frame.chmod(0o600)

    def write(path, document):
        path.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        path.chmod(0o600)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def instrument(code, identity):
        return {
            "code": code,
            "name": code,
            "market": "港股",
            "instrument_type": "stock",
            "instrument_id": identity,
            "data_date": data_day,
            "watch_eligible": False,
        }

    cards = [
        instrument(code, identity)
        for code, identity in (
            ("2020.HK", 101),
            ("0700.HK", 102),
            ("2331.HK", 103),
            ("0999.HK", 104),
        )
    ]
    report = {
        "date": report_day,
        "cutoff": cutoff,
        "revision": edition,
        "long": [{"name": "合成类", "seat": 1, "direct": cards}],
        "collection": {
            "targets": {"港股": data_day},
            "target_evidence": {
                "港股": {
                    "state": "verified",
                    "kind": "equity",
                    "report_date": report_day,
                    "basis_date": basis_day,
                    "sessions": [data_day],
                    "covered_through": basis_day,
                    "source": "retained test exchange calendar",
                }
            },
        },
    }
    raw = []
    for asset, score in (
        (cards[0], 97),
        (cards[1], 67),
        (cards[1], 68),
        (cards[2] | {"instrument_id": 51}, 77),
        (cards[3], 44),
    ):
        date_source = (
            "date-fallback.json" if asset == cards[0] else "frames/official-row.png"
        )
        raw.append(
            asset
            | {
                "state": "verified",
                "display_market_relative": score,
                "detail": "frames/official-row.png",
                "date_source": date_source,
            }
        )
    digest = write(capture / "observed-candidates.json", raw)
    dates_digest = write(
        capture / "date-fallback.json",
        {
            "report_date": report_day,
            "requests": [
                {
                    "endpoint": "getTickerSnapshot",
                    "status": "received",
                    "sent_at": f"{data_day}T19:09:00+08:00",
                    "receipt": {
                        "http_status": 200,
                        "received_at": f"{data_day}T19:10:00+08:00",
                    },
                    "rows": [
                        {
                            "tickerSymbol": "2020.HK",
                            "tmId": 101,
                            "asset": "港股",
                            "asOfDate": data_day,
                        }
                    ],
                }
            ],
        },
    )
    frame_digest = hashlib.sha256(frame.read_bytes()).hexdigest()
    write(
        capture / "selection-draft.json",
        {
            "report_date": report_day,
            "revision": edition,
            "cutoff": cutoff,
            "sources": {
                "instrument_heat": "observed-candidates.json",
                "instrument_heat_dates": "date-fallback.json",
            },
            "source_sha256": {
                "instrument_heat": digest,
                "instrument_heat_dates": dates_digest,
            },
            "instrument_heat_observations": [
                {
                    "record": idx,
                    "observed_at": f"{data_day}T19:{minute}:00+08:00",
                    "detail_sha256": frame_digest,
                }
                for idx, minute in enumerate(("05", "06", "07", "08", "12"))
            ],
        },
    )
    path = capture / "reader-projection.json"
    write(path, report)
    output = tmp_path / "report.html"
    run = subprocess.run(
        [
            sys.executable,
            str(RENDERER),
            str(path),
            str(output),
            "--report-revision",
            edition,
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert run.returncode == 0, run.stderr
    html = output.read_text()
    results = {
        re.search(r'<h4 class="reader-name">(\S+)', card)[1]: card
        for card in re.findall(r'<li class="asset reader-card">.*?</li>', html, re.S)
    }
    assert "<dt>相对热度</dt><dd>待核</dd>" in results["2020.HK"]
    assert "<dt>标的热度</dt><dd>97</dd>" in results["2020.HK"]
    assert "<dt>标的热度</dt><dd>待核</dd>" in results["0700.HK"]
    for code in ("2331.HK", "0999.HK"):
        assert "<dt>同品种强度</dt><dd>待核</dd>" in results[code]
        assert "标的热度" not in results[code]
    assert "应建观察仓" not in html and "可开仓" not in html
    assert frame.name not in html and "observed-candidates" not in html
    wrong = tmp_path / "wrong-edition.html"
    result = subprocess.run(
        [
            sys.executable,
            str(RENDERER),
            str(path),
            str(wrong),
            "--report-revision",
            "v02",
        ],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert "标的热度" not in wrong.read_text()


@pytest.mark.parametrize("cross_day", [False, True])
def test_kelly_trade_detail_identifies_return_sample_and_gross_loss(
    tmp_path, monkeypatch, capsys, delivery_host, cross_day,
):
    """Read a real authenticated fee-before round through the public formatter."""
    from copy import deepcopy
    from datetime import datetime, timedelta
    from shutil import copytree

    import test_held_exit as stock
    from test_paper_entry import DAY, RELEASE, BridgeOpenD

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly
    from trend_v3.paper_public import render_kelly

    if cross_day:
        for module in (stock, test_paper_entry):
            monkeypatch.setattr(module, "DAY", "2026-11-30")
            monkeypatch.setattr(module, "DATA_DAY", "2026-11-27")
        for name, minute in (("PREOPEN", "20"), ("OPEN", "30")):
            monkeypatch.setattr(test_paper_entry, name, datetime.fromisoformat(
                f"2026-11-30T09:{minute}:00-05:00"
            ))
        original_receipt = test_paper_entry.receipt

        def receipt(*args, **kwargs):
            return original_receipt(
                *args, **({"day": test_paper_entry.DATA_DAY} | kwargs),
            )

        monkeypatch.setattr(test_paper_entry, "receipt", receipt)
        DAY = "2026-11-30"
    host = delivery_host
    sdk = BridgeOpenD()
    funds = sdk.accinfo_query

    def account(**params):
        status, rows = funds(**params)
        rows[0]["total_assets"] = "400000"
        return status, rows

    monkeypatch.setattr(sdk, "accinfo_query", account)
    root, live, _, clock, call = stock.open_stock(
        tmp_path, monkeypatch, capsys, cn_sdk=sdk, shares=400, entry_price="43.69",
    )
    opened_day = DAY
    if cross_day:
        import sqlite3
        from contextlib import closing
        from types import SimpleNamespace

        from trend_v3 import paper_cli
        from trend_v3.paper_entry import PaperEntry
        from trend_v3.paper_futu import FutuPaperBroker

        database = root / "reports/_evidence/.paper-entry/state.sqlite3"
        with closing(sqlite3.connect(
            root / "reports/_evidence/.paper-entry/state.sqlite3"
        )) as db:
            (opening_plan,) = db.execute("SELECT id FROM current_plan").fetchone()
            (body,) = db.execute(
                "SELECT body FROM plans WHERE id=?", (opening_plan,),
            ).fetchone()
            original_plan = json.loads(body)
        # Real repeated held observations advance mutable attempt.reconciled.
        broker = FutuPaperBroker({"port": 11111}, sdk=sdk)
        scope = {"owner": original_plan["owner"], "id": original_plan["session"],
                 "date": opened_day, "kind": "scheduled"}
        service = PaperEntry(database, broker, scope)
        for _ in range(2):
            clock.at += timedelta(days=1)
            service.reconcile(opening_plan, now=clock.at)
        broker.close()
        # Historical releases retained exact held quantities without the newer
        # attribution flag. Keep those original observations and timestamps.
        with closing(sqlite3.connect(database)) as db, db:
            for identity, at, body in db.execute(
                "SELECT identity, as_of, body FROM position_history"
            ).fetchall():
                position = json.loads(body)
                position.pop("attribution_verified", None)
                db.execute(
                    "UPDATE position_history SET body=? WHERE identity=? AND as_of=?",
                    (json.dumps(position), identity, at),
                )
        today = (clock.at + timedelta(days=1)).date().isoformat()
        yesterday = clock.at.date().isoformat()
        session = "10000000-0000-4000-8000-000000000001"
        launch = "6" * 32
        for module in (stock, test_paper_entry):
            monkeypatch.setattr(module, "DAY", today)
            monkeypatch.setattr(module, "DATA_DAY", yesterday)
            monkeypatch.setattr(module, "NATIVE_LAUNCH", launch)
        monkeypatch.setattr(test_paper_entry, "NATIVE_SESSION", session)
        scratch = tmp_path / "next-launch-fixture"
        source_root, live, *_ = stock.frozen_bridge(
            scratch, [("699998.SH", "CN", "unknown")],
        )
        copytree(source_root / "reports/_evidence" / today,
                 root / "reports/_evidence" / today)
        reader = root / "reports" / f"{today}.html"
        reader.write_bytes((source_root / "reports" / f"{today}.html").read_bytes())
        reader.chmod(0o600)
        state = ".config/trend-animals/daily-state"
        for name in (f"{today}.upload.json", f"{today}.launch.json"):
            body = json.loads((scratch / state / name).read_text().replace(
                str(scratch), str(tmp_path),
            ))
            stock.private_input(tmp_path / state, name, body)
        transcripts = tmp_path / ".codex/sessions"
        (transcripts / "prior").mkdir()
        (prior,) = transcripts.glob("*.jsonl")
        prior.rename(transcripts / "prior" / prior.name)
        (new,) = (scratch / ".codex/sessions").glob("*.jsonl")
        transcript = transcripts / new.name
        transcript.write_text(new.read_text().replace(str(source_root), str(root)))
        transcript.chmod(0o600)
        live["cwd"] = live["foreground"]["cwd"] = str(root)
        live["argv"] = [
            arg.replace(str(source_root), str(root)) for arg in live["argv"]
        ]
        at = datetime.fromisoformat(f"{today}T09:30:05+08:00")
        assert test_paper_entry.run_daily_plan(
            tmp_path, sdk, at, live, monkeypatch, command=("status",),
        ) == 0
        capsys.readouterr()
        clock = SimpleNamespace(at=at)
        monkeypatch.setattr(paper_cli, "utc_now", lambda: clock.at)

        def call(*command):
            return test_paper_entry.exercise_paper_fixture([
                "--session", session, "--report-date", today, *command,
            ])

        DAY = today
        sdk.snapshot_time = f"{DAY} 09:30:00"
    stock.use_calendar_response(sdk, monkeypatch)
    place = sdk.place_order

    def sell_order(**params):
        status, rows = place(**params)
        rows[0]["order_id"] = "paper-b"
        return status, rows

    monkeypatch.setattr(sdk, "place_order", sell_order)
    clock.at += timedelta(seconds=4)
    token, _ = stock.publish_exit_edition(
        tmp_path, root, live, clock.at, [], host, monkeypatch,
        calendar_sdk=sdk, code="SH.699998", market="CN",
        instrument_id="exact-CN-699998.SH", temperature="平", legacy_origin=cross_day,
    )
    assert call("plan", "--handoff", token) == 0
    plan = json.loads(capsys.readouterr().out)
    service = stock.held_approval_service(tmp_path, root, clock)
    [sale] = stock.approve_current_held_exits(service, DAY)
    assert sale["code"] == "SH.699998"
    capsys.readouterr()
    clock.at += timedelta(seconds=1)
    sdk.history.append(sdk.writes[-1] | {
        "order_id": "paper-b", "order_status": "FILLED_ALL",
        "dealt_qty": 400, "dealt_avg_price": "42.41",
    })
    sdk.positions = []
    assert call("reconcile", plan["id"]) == 0
    capsys.readouterr()
    directory = root / "reports/_evidence" / DAY / "v03"
    source = frozen_report(root, DAY, "v03", RELEASE)
    kelly = report_kelly(root, directory, source, clock.at)
    assert kelly["metrics"]["Verified board group"] == (
        1, 1, "0.00%", "-2.93%", "—", "—",
    )
    html = render_kelly(kelly, DAY, "v03")
    assert re.findall(r'<th scope="col">([^<]+)</th>', html) == [
        "资产大类", "确认轮次", "有效收益率样本数", "胜率", "平均收益率",
        "盈亏比", "Kelly",
    ]
    assert "有效收益率样本数须有正且已知的收益基数" in html
    detail = html.split('class="kelly-order-detail"', 1)[1].split('</tbody>', 1)[0]
    assert "SH.699998" in detail and "400 股" in detail
    assert "买入均价 43.69 CNY" in detail and "卖出均价 42.41 CNY" in detail
    assert f"开仓日期 {opened_day}" in detail and f"平仓日期 {DAY}" in detail
    assert "费前亏损 512.00 CNY" in detail and "收益率 -2.93%" in detail
    assert "亏损 -512" not in html
    assert "确认轮次 1" not in detail and "有效收益率样本数 1" not in detail
    assert all(secret not in html for secret in (
        "paper-a", "paper-b", "_evidence", "42/",
    ))
    legacy = render_kelly(kelly, DAY, "v03", table_version=4)
    assert "有效收益</th>" in legacy and "亏损 -512 CNY" in legacy
    assert "确认轮次 1" in legacy
    # Equal rendered statistics do not establish identical sample populations.
    distinct = deepcopy(kelly)
    cohort = distinct["held_exit_cohorts"]["Verified board group"][0]
    cohort["sample_ids"] = ["different-round"]
    assert "确认轮次 1" in render_kelly(distinct, DAY, "v03")
    multi = deepcopy(kelly)
    older = deepcopy(multi["held_exit_cohorts"]["Verified board group"][0])
    older["discipline"] = "v2.0"
    older["sample_ids"] = ["older-discipline-round"]
    multi["held_exit_cohorts"]["Verified board group"].append(older)
    multiple = render_kelly(multi, DAY, "v03")
    assert "纪律 v3.3" in multiple and "纪律 v2.0" in multiple
    assert "确认轮次 1" in multiple
    unproven = deepcopy(kelly)
    trade = unproven["held_exit_cohorts"]["Verified board group"][0]["trades"][0]
    trade.pop("opened_at", None)
    uncertain = render_kelly(unproven, DAY, "v03")
    assert "开仓日期" not in uncertain
    assert f"来源 {opened_day} v02" in uncertain


@pytest.mark.parametrize("board_mode", ["unavailable", "partial"])
def test_kelly_renders_when_board_unavailable_or_partial(
    tmp_path, monkeypatch, capsys, board_mode,
):
    from datetime import datetime, timedelta

    import test_manual_trade as manual_fixture
    from test_paper_entry import DAY, RELEASE, kelly_report_capture, private_input

    from trend_v3.kelly_ledger import (
        Fill,
        KellyLedger,
        RoundIdentity,
        bind_held_exit_round,
    )
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly
    from trend_v3.paper_report import prepare_report_evidence

    monkeypatch.setenv("HOME", str(tmp_path))
    root, prior_edition, _, prior_cutoff, _, _, _, _ = kelly_report_capture(
        tmp_path, monkeypatch, capsys, minute=33,
    )
    # Also seed a settled held-exit round in paper-kelly.sqlite and a closed
    # manual round in manual-paper/trades.sqlite3 under distinct ledger classes.
    day3_cutoff = prior_cutoff + timedelta(days=1)
    day3 = day3_cutoff.date().isoformat()
    day2 = prior_cutoff.date().isoformat()

    version = tmp_path / ".config/trend-animals/skill-releases" / RELEASE
    version.mkdir(parents=True, exist_ok=True)
    discipline = version / "纪律.md"
    discipline.write_text("# 趋势交易纪律 v3.3（合成）\n", encoding="utf-8")
    discipline.chmod(0o644)
    discipline_sha = hashlib.sha256(discipline.read_bytes()).hexdigest()

    ledger_path = root / "kelly-paper/paper-kelly.sqlite"
    ledger_path.parent.mkdir(mode=0o700, exist_ok=True)
    ledger = KellyLedger.create(ledger_path)
    origin = frozen_report(root, DAY, "v02", RELEASE)
    settled_id = RoundIdentity(
        "fixture-account", "SIMULATE", "US.SYN1", "long",
        "账本已结算大类", origin.ref, "USD",
    )
    ledger.record_fill(
        settled_id,
        Fill(
            "ledger-open", (prior_cutoff - timedelta(hours=2)).isoformat(),
            "buy", "10", "1000", "ledger-open-ref",
        ),
    )
    round_id = ledger.record_fill(
        settled_id,
        Fill(
            "ledger-close", (prior_cutoff - timedelta(hours=1)).isoformat(),
            "sell", "10", "1200", "ledger-close-ref",
        ),
    )
    ledger.settle(
        round_id,
        event_key="ledger-settle",
        occurred_at=prior_cutoff.isoformat(),
        receipt_ref="ledger-settle-ref",
    )
    with ledger._write() as db:
        bind_held_exit_round(
            db,
            round_id,
            {
                "origin": {
                    "attempt": "origin-attempt-1",
                    "discipline": {
                        "version": "v3.3",
                        "release": RELEASE,
                        "sha256": discipline_sha,
                    },
                },
            },
            "exit-attempt-1",
            origin.ref,
        )

    manual_home = tmp_path / "manual-home"
    manual_root = manual_home / ".local/share/trend-animals"
    opened = manual_fixture.record(
        manual_home,
        manual_fixture.trade(
            trade_day=DAY, group="手工期货大类", discipline="v3.3",
        ),
        now=(prior_cutoff - timedelta(hours=1)).isoformat(),
    )
    manual_fixture.record(
        manual_home,
        manual_fixture.trade(
            action="close",
            trade_day=day2,
            round_id=opened["round_id"],
        ),
        now=(prior_cutoff + timedelta(minutes=5)).isoformat(),
    )
    manual_fixture.record(
        manual_home,
        {
            "action": "result",
            "round_id": opened["round_id"],
            "outcome": "win",
            "net_pnl": "10",
            "return_base": "100",
        },
        now=(prior_cutoff + timedelta(minutes=6)).isoformat(),
        message="这轮手工交易赢了，净利润 10，收益基数 100",
    )
    manual_src = manual_root / "manual-paper"
    manual_dst = root / "manual-paper"
    manual_dst.mkdir(mode=0o700, exist_ok=True)
    for item in manual_src.iterdir():
        target = manual_dst / item.name
        target.write_bytes(item.read_bytes())
        target.chmod(0o600)

    edition = root / "reports/_evidence" / day3 / "v01"
    edition.mkdir(mode=0o700, parents=True)
    if board_mode == "unavailable":
        board_proof = {
            "mode": "fresh",
            "report_date": day3,
            "attempted": True,
            "observed_at": (day3_cutoff - timedelta(minutes=2)).isoformat(),
            "blocking_step": "official WeChat displayed a login prompt",
            "board_api_calls": 0,
            "visual_status": "unavailable",
            "coverage": "unavailable",
            "rows": [],
        }
        board_meta = {"scope": "金融资产", "coverage": "unavailable"}
        board_version = None
    else:
        board_proof = {
            "mode": "fresh",
            "report_date": day3,
            "attempted": True,
            "app": "趋势动物Pro",
            "page": "大类资产",
            "group": "金融资产",
            "head_evidence": "fixed-head",
            "tail_seen": False,
            "tail_evidence": None,
            "page_timestamp": "08:31",
            "observed_at": (day3_cutoff - timedelta(minutes=2)).isoformat(),
            "header_count": 5,
            "board_api_calls": 0,
            "coverage": "partial",
            "rows": [
                {"name": "当期新增部分大类", "strength": "82", "row_date": day2},
                {"name": "合成制造类", "strength": "87", "row_date": day2},
            ],
        }
        board_meta = {"scope": "金融资产", "coverage": "partial"}
        board_version = "08:31"

    projection = {
        "date": day3,
        "revision": "v01",
        "cutoff": day3_cutoff.isoformat(),
        "board_date": None,
        "board_version": board_version,
        "collection": {},
        "short": [],
        "long": [],
    }
    board_file = private_input(edition, "board-acquisition.json", board_proof)
    private_input(edition, "reader-projection.json", projection)
    private_input(
        edition,
        "selection-draft.json",
        {
            "report_date": day3,
            "revision": "v01",
            "cutoff": day3_cutoff.isoformat(),
            "source": {"commit": RELEASE},
            "board": board_meta,
            "sources": {"parent_board": board_file.name},
            "source_sha256": {
                "parent_board": hashlib.sha256(board_file.read_bytes()).hexdigest(),
            },
        },
    )
    fees = private_input(edition, "fees.json", {})
    binding = prepare_report_evidence(root, day3, "v01", RELEASE)
    reader = root / "reports" / f"{day3}.html"
    reader.write_text(
        '<section id="simulation"><h2>模拟盘持仓情况</h2>'
        '<p class="positions-note">未接入</p></section>'
        '<section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section>',
        encoding="utf-8",
    )
    reader.chmod(0o600)
    private_input(
        edition,
        "report-verification.json",
        binding
        | {
            "report_date": day3,
            "revision": "v01",
            "cutoff": day3_cutoff.isoformat(),
            "source": {"commit": RELEASE},
            "status": "reader_verified",
            "report_sha256": hashlib.sha256(reader.read_bytes()).hexdigest(),
            "fees_sha256": hashlib.sha256(fees.read_bytes()).hexdigest(),
            "checks": dict.fromkeys(
                ("template", "privacy", "allowlist", "evidence_consistency"),
                True,
            ),
        },
    )

    html = render_kelly_capture(tmp_path, edition, f"decoupled-{board_mode}")
    kelly = html.split('<section id="kelly"', 1)[1].split("</section>", 1)[0]
    assert '<table class="kelly-stats">' in kelly
    assert "未接入" not in kelly
    assert re.findall(r'<th scope="col">([^<]+)</th>', kelly) == [
        "资产大类", "确认轮次", "有效收益率样本数", "胜率", "平均收益率",
        "盈亏比", "Kelly",
    ]
    groups = re.findall(r'<summary aria-controls="[^"]+">([^<]+)</summary>', kelly)
    expected_prefix = ["合成制造类", "Verified board group", "Empty class"]
    if board_mode == "partial":
        expected_prefix.append("当期新增部分大类")
    assert groups == [*expected_prefix, "手工期货大类", "账本已结算大类"]
    assert "虚构样本科技（309987.SZ）" in kelly and "未结算" in kelly
    rows = dict(re.findall(
        r'<summary aria-controls="[^"]+">([^<]+)</summary></details></th>'
        r'((?:<td>[^<]*</td>){6})',
        kelly, re.S,
    ))
    assert re.findall(r"<td>([^<]+)</td>", rows["手工期货大类"]) == [
        "1", "1", "100.00%", "10.00%", "—", "—",
    ]

    # Tampered bound board-acquisition.json still fails closed even with prior reports.
    board_file.write_bytes(board_file.read_bytes() + b"\n")
    tampered_report = frozen_report(root, day3, "v01", RELEASE)
    tampered_kelly = report_kelly(root, edition, tampered_report, day3_cutoff)
    assert tampered_kelly is None or "groups" not in tampered_kelly

    # Completely empty store (no prior board, no current rows, no ledgers) keeps 未接入.
    empty_home = tmp_path / f"empty-{board_mode}"
    empty_root = empty_home / "store"
    empty_edition = empty_root / "reports/_evidence/2040-03-02/v01"
    empty_edition.mkdir(mode=0o700, parents=True)
    empty_cutoff = datetime.fromisoformat("2040-03-02T08:30:00+08:00")
    empty_board = private_input(
        empty_edition,
        "board-acquisition.json",
        {
            "mode": "fresh",
            "report_date": "2040-03-02",
            "attempted": True,
            "observed_at": "2040-03-02T08:25:00+08:00",
            "blocking_step": "official WeChat displayed a login prompt",
            "board_api_calls": 0,
            "coverage": "unavailable",
            "rows": [],
        },
    )
    private_input(
        empty_edition,
        "reader-projection.json",
        {
            "date": "2040-03-02",
            "revision": "v01",
            "cutoff": empty_cutoff.isoformat(),
            "board_date": None,
            "board_version": None,
            "collection": {},
            "short": [],
            "long": [],
        },
    )
    private_input(
        empty_edition,
        "selection-draft.json",
        {
            "report_date": "2040-03-02",
            "revision": "v01",
            "cutoff": empty_cutoff.isoformat(),
            "source": {"commit": RELEASE},
            "board": {"scope": "金融资产", "coverage": "unavailable"},
            "sources": {"parent_board": empty_board.name},
            "source_sha256": {
                "parent_board": hashlib.sha256(empty_board.read_bytes()).hexdigest(),
            },
        },
    )
    empty_fees = private_input(empty_edition, "fees.json", {})
    empty_binding = prepare_report_evidence(empty_root, "2040-03-02", "v01", RELEASE)
    empty_reader = empty_root / "reports/2040-03-02.html"
    empty_reader.parent.mkdir(mode=0o700, exist_ok=True)
    empty_reader.write_text(
        '<section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section>',
        encoding="utf-8",
    )
    empty_reader.chmod(0o600)
    private_input(
        empty_edition,
        "report-verification.json",
        empty_binding
        | {
            "report_date": "2040-03-02",
            "revision": "v01",
            "cutoff": empty_cutoff.isoformat(),
            "source": {"commit": RELEASE},
            "status": "reader_verified",
            "report_sha256": hashlib.sha256(empty_reader.read_bytes()).hexdigest(),
            "fees_sha256": hashlib.sha256(empty_fees.read_bytes()).hexdigest(),
            "checks": dict.fromkeys(
                ("template", "privacy", "allowlist", "evidence_consistency"),
                True,
            ),
        },
    )
    empty_html = render_kelly_capture(tmp_path, empty_edition, f"empty-{board_mode}")
    empty_kelly = empty_html.split('<section id="kelly"', 1)[1].split(
        "</section>", 1,
    )[0]
    assert '<table class="kelly-stats">' not in empty_kelly
    assert "未接入" in empty_kelly


@pytest.mark.parametrize(
    "shape",
    [
        "unavailable-independent-api",
        "partial-gap-bound-complete",
        "partial-gap-bound-incomplete",
    ],
)
def test_kelly_renders_with_authorized_board_api_fallback(
    tmp_path, monkeypatch, shape,
):
    import copy
    from datetime import datetime

    from test_held_exit import later_edition

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly

    home = tmp_path / shape
    root = home / "store"
    monkeypatch.setenv("HOME", str(home))
    report_day, release = "2040-02-02", "4" * 40
    cutoff = datetime.fromisoformat(f"{report_day}T08:30:00+08:00")
    observed = datetime.fromisoformat(f"{report_day}T08:00:00+08:00")
    proof = visual_kelly_board(report_day, observed, "2040-02-01")
    gap = {"name": "API补缺大类", "row_date": "2040-02-01", "field": "strength"}
    if shape == "unavailable-independent-api":
        proof = {
            "mode": "fresh",
            "report_date": report_day,
            "attempted": True,
            "observed_at": observed.isoformat(),
            "blocking_step": "app access rejected",
            "coverage": "unavailable",
            "board_api_calls": 1,
            "board_version": proof["page_timestamp"],
            "fallback": {
                "state": "verified",
                "group": "金融资产",
                "version": proof["page_timestamp"],
                "source": "private/official-board-response.json",
                "authorization": "private/confirmed-free",
                "observed_at": "2040-02-02T08:05:00+08:00",
                "complete": True,
                "row_count": 2,
                "tail_evidence": "private/official-last-page",
                "rows": [
                    {
                        "name": "Verified board group",
                        "strength": 55,
                        "row_date": "2040-02-01",
                    },
                    {
                        "name": "API独立大类",
                        "strength": 85,
                        "row_date": "2040-02-01",
                    },
                ],
            },
        }
        expected_groups = ["Verified board group", "API独立大类"]
        expect_prior_complete = True
    elif shape == "partial-gap-bound-complete":
        proof.update(
            coverage="partial",
            board_api_calls=1,
            header_count=2,
            rows=[
                {
                    "name": "Verified board group",
                    "strength": 55,
                    "row_date": "2040-02-01",
                },
                {
                    "name": "API补缺大类",
                    "strength": None,
                    "row_date": "2040-02-01",
                },
            ],
            gaps=[gap],
            fallback={
                "state": "verified",
                "group": "金融资产",
                "version": proof["page_timestamp"],
                "source": "private/official-board-response.json",
                "authorization": "private/confirmed-free",
                "observed_at": "2040-02-02T08:05:00+08:00",
                "rows": [gap | {"strength": "85"}],
            },
        )
        expected_groups = ["Verified board group", "API补缺大类"]
        expect_prior_complete = True
    else:
        proof.update(
            coverage="partial",
            tail_seen=False,
            tail_evidence=None,
            board_api_calls=1,
            header_count=3,
            rows=[
                {
                    "name": "Verified board group",
                    "strength": 55,
                    "row_date": "2040-02-01",
                },
                {
                    "name": "API补缺大类",
                    "strength": None,
                    "row_date": "2040-02-01",
                },
            ],
            gaps=[gap],
            fallback={
                "state": "verified",
                "group": "金融资产",
                "version": proof["page_timestamp"],
                "source": "private/official-board-response.json",
                "authorization": "private/confirmed-free",
                "observed_at": "2040-02-02T08:05:00+08:00",
                "rows": [gap | {"strength": "85"}],
            },
        )
        expected_groups = ["Verified board group", "API补缺大类"]
        expect_prior_complete = False

    projection, _, _ = later_edition(
        home, root, cutoff, release, "v3.3", board_proof=proof,
    )
    html = render_kelly_capture(tmp_path, projection.parent, f"api-fallback-{shape}")
    kelly = html.split('<section id="kelly"', 1)[1].split("</section>", 1)[0]
    assert '<table class="kelly-stats">' in kelly
    assert "未接入" not in kelly
    assert re.findall(r'<summary aria-controls="[^"]+">([^<]+)</summary>', kelly) == (
        expected_groups
    )

    # P2-10: Next-day unavailable board reuses yesterday's API-completed board,
    # but never reuses a partial board that remained incomplete.
    next_day = "2040-02-03"
    next_cutoff = datetime.fromisoformat(f"{next_day}T08:30:00+08:00")
    unavailable = {
        "mode": "fresh",
        "report_date": next_day,
        "attempted": True,
        "observed_at": f"{next_day}T08:00:00+08:00",
        "blocking_step": "WeChat unavailable",
        "coverage": "unavailable",
        "board_api_calls": 0,
        "rows": [],
    }
    next_proj, _, _ = later_edition(
        home, root, next_cutoff, "5" * 40, "v3.3", board_proof=unavailable,
    )
    next_frozen = frozen_report(root, next_day, "v01", "5" * 40)
    next_kelly = report_kelly(root, next_proj.parent, next_frozen, next_cutoff)
    if expect_prior_complete:
        assert next_kelly is not None and next_kelly["groups"] == expected_groups
    else:
        assert next_kelly is None

    # P1-6: Unregistered API row C must be rejected without losing visual row A,
    # and invalid full-API / visual-complete-with-calls proofs must be rejected.
    if shape == "partial-gap-bound-complete":
        unregistered = copy.deepcopy(proof)
        unregistered["fallback"]["rows"] = [
            {
                "name": "未登记大类C",
                "row_date": "2040-02-01",
                "field": "strength",
                "strength": "88",
            },
        ]
        bad_home = tmp_path / "unregistered-gap"
        bad_root = bad_home / "store"
        monkeypatch.setenv("HOME", str(bad_home))
        bad_proj, _, _ = later_edition(
            bad_home, bad_root, cutoff, release, "v3.3", board_proof=unregistered,
        )
        bad_kelly = report_kelly(
            bad_root,
            bad_proj.parent,
            frozen_report(bad_root, report_day, "v01", release),
            cutoff,
        )
        assert bad_kelly is not None
        assert bad_kelly["groups"] == ["Verified board group"]
    elif shape == "unavailable-independent-api":
        bad_api = copy.deepcopy(proof)
        bad_api["fallback"]["row_count"] = 3
        bad_home = tmp_path / "bad-full-api"
        bad_root = bad_home / "store"
        monkeypatch.setenv("HOME", str(bad_home))
        bad_proj, _, _ = later_edition(
            bad_home, bad_root, cutoff, release, "v3.3", board_proof=bad_api,
        )
        assert report_kelly(
            bad_root,
            bad_proj.parent,
            frozen_report(bad_root, report_day, "v01", release),
            cutoff,
        ) is None

        bad_calls = visual_kelly_board(report_day, observed, "2040-02-01")
        bad_calls["board_api_calls"] = 1
        calls_home = tmp_path / "bad-complete-calls"
        calls_root = calls_home / "store"
        monkeypatch.setenv("HOME", str(calls_home))
        calls_proj, _, _ = later_edition(
            calls_home, calls_root, cutoff, release, "v3.3", board_proof=bad_calls,
        )
        assert report_kelly(
            calls_root,
            calls_proj.parent,
            frozen_report(calls_root, report_day, "v01", release),
            cutoff,
        ) is None


def test_kelly_review_invariants_time_and_projection(tmp_path, monkeypatch):
    import os
    from datetime import datetime

    from test_held_exit import later_edition
    from test_paper_entry import private_input

    from trend_v3.kelly_ledger import Fill, KellyLedger, RoundIdentity
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly
    from trend_v3.paper_report import (
        prepare_report_evidence,
        refresh_report,
        verified_display,
    )

    release = "4" * 40

    # P1-5: Closing a SIMULATE round after T must not erase its group at T
    # or break verification of the earlier v7 display manifest.
    home_t = tmp_path / "future-close"
    root_t = home_t / "store"
    monkeypatch.setenv("HOME", str(home_t))
    day_t = "2040-04-02"
    cutoff_t = datetime.fromisoformat(f"{day_t}T08:30:00+08:00")
    t_refresh = datetime.fromisoformat(f"{day_t}T09:00:00+08:00")
    t_close = datetime.fromisoformat(f"{day_t}T10:00:00+08:00")
    unavailable = {
        "mode": "fresh",
        "report_date": day_t,
        "attempted": True,
        "observed_at": f"{day_t}T08:00:00+08:00",
        "blocking_step": "WeChat unavailable",
        "coverage": "unavailable",
        "board_api_calls": 0,
        "rows": [],
    }
    proj_t, _, _ = later_edition(
        home_t, root_t, cutoff_t, release, "v3.3", board_proof=unavailable,
    )
    info_t = json.loads(
        (proj_t.parent / "report-verification.json").read_text(encoding="utf-8")
    )
    ledger_path = root_t / "kelly-paper/paper-kelly.sqlite"
    ledger_path.parent.mkdir(mode=0o700, parents=True)
    ledger = KellyLedger.create(ledger_path)
    round_ident = RoundIdentity(
        account_key="sim-futu-1",
        environment="SIMULATE",
        instrument_key="US.NVDA",
        direction="long",
        source_group="开仓账本大类",
        report_ref=f"2040-04-01/v01/{'a' * 64}",
        currency="USD",
    )
    ledger.record_fill(
        round_ident,
        Fill(
            event_key="open-future-close",
            side="buy",
            quantity="10",
            notional="1000",
            occurred_at=f"{day_t}T08:15:00+08:00",
            receipt_ref="futu-order/open-future-close",
        ),
    )
    (root_t / "reports/_evidence/.paper-entry").mkdir(mode=0o700, parents=True)
    m_before = refresh_report(root_t, day_t, release, t_refresh)
    assert m_before is not None and m_before.get("kelly") is True
    assert verified_display(root_t, info_t, manifest=m_before) == (
        root_t / "reports" / f"{day_t}.html"
    ).read_bytes()
    # Close the round at 10:00 (after t_refresh=09:00) without settling yet.
    ledger.record_fill(
        round_ident,
        Fill(
            event_key="close-future-close",
            side="sell",
            quantity="10",
            notional="1100",
            occurred_at=t_close.isoformat(),
            receipt_ref="futu-order/close-future-close",
        ),
    )
    recheck_kelly = report_kelly(
        root_t, proj_t.parent, frozen_report(root_t, day_t, "v01", release), t_refresh,
    )
    assert recheck_kelly is not None and "开仓账本大类" in recheck_kelly["groups"]
    assert verified_display(root_t, info_t, manifest=m_before) == (
        root_t / "reports" / f"{day_t}.html"
    ).read_bytes()

    # P1-7: Same-cutoff later revision v02 must never become v01's prior board.
    home_rev = tmp_path / "same-cutoff"
    root_rev = home_rev / "store"
    monkeypatch.setenv("HOME", str(home_rev))
    day_r = "2040-04-03"
    cutoff_r = datetime.fromisoformat(f"{day_r}T08:30:00+08:00")
    proj_v1, _, _ = later_edition(
        home_rev,
        root_rev,
        cutoff_r,
        release,
        "v3.3",
        board_proof=unavailable | {
            "report_date": day_r,
            "observed_at": f"{day_r}T08:00:00+08:00",
        },
    )
    assert report_kelly(
        root_rev, proj_v1.parent, frozen_report(root_rev, day_r, "v01", release),
        cutoff_r,
    ) is None
    ed_v2 = root_rev / "reports/_evidence" / day_r / "v02"
    ed_v2.mkdir(mode=0o700, parents=True)
    complete_v2 = visual_kelly_board(
        day_r, datetime.fromisoformat(f"{day_r}T08:00:00+08:00"), "2040-04-02",
    )
    board_v2 = private_input(ed_v2, "board-acquisition.json", complete_v2)
    private_input(
        ed_v2,
        "reader-projection.json",
        {
            "date": day_r,
            "revision": "v02",
            "cutoff": cutoff_r.isoformat(),
            "board_date": "2040-04-02",
            "board_version": "later synthetic board",
            "collection": {},
            "short": [],
            "long": [],
        },
    )
    private_input(
        ed_v2,
        "selection-draft.json",
        {
            "report_date": day_r,
            "revision": "v02",
            "cutoff": cutoff_r.isoformat(),
            "source": {"commit": release},
            "board": {"scope": "金融资产", "coverage": "complete_visual"},
            "sources": {"parent_board": board_v2.name},
            "source_sha256": {
                "parent_board": hashlib.sha256(board_v2.read_bytes()).hexdigest(),
            },
        },
    )
    fees_v2 = private_input(ed_v2, "fees.json", {})
    bind_v2 = prepare_report_evidence(root_rev, day_r, "v02", release)
    reader_v2 = root_rev / "reports" / f"{day_r}.html"
    v1_orig = proj_v1.parent / "reader-original.html"
    v1_orig.write_bytes(reader_v2.read_bytes())
    v1_orig.chmod(0o600)
    reader_v2.write_text(
        '<section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section>',
        encoding="utf-8",
    )
    reader_v2.chmod(0o600)
    private_input(
        ed_v2,
        "report-verification.json",
        bind_v2 | {
            "report_date": day_r,
            "revision": "v02",
            "cutoff": cutoff_r.isoformat(),
            "source": {"commit": release},
            "status": "reader_verified",
            "report_sha256": hashlib.sha256(reader_v2.read_bytes()).hexdigest(),
            "fees_sha256": hashlib.sha256(fees_v2.read_bytes()).hexdigest(),
            "checks": dict.fromkeys(
                ("template", "privacy", "allowlist", "evidence_consistency"), True,
            ),
        },
    )
    assert report_kelly(
        root_rev, proj_v1.parent, frozen_report(root_rev, day_r, "v01", release),
        cutoff_r,
    ) is None

    # P1-8: Contradictory projection-only parent_board version must be rejected.
    home_p = tmp_path / "contradictory-parent"
    root_p = home_p / "store"
    monkeypatch.setenv("HOME", str(home_p))
    day_p = "2040-04-04"
    cutoff_p = datetime.fromisoformat(f"{day_p}T08:30:00+08:00")
    ed_p = root_p / "reports/_evidence" / day_p / "v01"
    ed_p.mkdir(mode=0o700, parents=True)
    private_input(
        ed_p,
        "reader-projection.json",
        {
            "date": day_p,
            "revision": "v01",
            "cutoff": cutoff_p.isoformat(),
            "board_date": "2040-04-03",
            "board_version": "2040-04-04 08:00",
            "collection": {
                "parent_board": {
                    "state": "verified",
                    "complete": False,
                    "source": "private/board.json",
                    "data_date": "2040-04-03",
                    "version": "2040-04-04 07:00",
                    "observed_at": "2040-04-04T08:00:00+08:00",
                    "groups": [{"name": "矛盾版本大类", "strength": 70}],
                },
            },
            "short": [],
            "long": [],
        },
    )
    private_input(
        ed_p,
        "selection-draft.json",
        {
            "report_date": day_p,
            "revision": "v01",
            "cutoff": cutoff_p.isoformat(),
            "source": {"commit": release},
            "sources": {},
            "source_sha256": {},
        },
    )
    fees_p = private_input(ed_p, "fees.json", {})
    bind_p = prepare_report_evidence(root_p, day_p, "v01", release)
    reader_p = root_p / "reports" / f"{day_p}.html"
    reader_p.parent.mkdir(mode=0o700, exist_ok=True)
    reader_p.write_text(
        '<section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section>',
        encoding="utf-8",
    )
    reader_p.chmod(0o600)
    private_input(
        ed_p,
        "report-verification.json",
        bind_p | {
            "report_date": day_p,
            "revision": "v01",
            "cutoff": cutoff_p.isoformat(),
            "source": {"commit": release},
            "status": "reader_verified",
            "report_sha256": hashlib.sha256(reader_p.read_bytes()).hexdigest(),
            "fees_sha256": hashlib.sha256(fees_p.read_bytes()).hexdigest(),
            "checks": dict.fromkeys(
                ("template", "privacy", "allowlist", "evidence_consistency"), True,
            ),
        },
    )
    assert report_kelly(
        root_p, ed_p, frozen_report(root_p, day_p, "v01", release), cutoff_p,
    ) is None

    # P2-15: Complete projection-only parent_board produces identical groups/order
    # before sealing (CLI pre-seal) and after sealing (post-seal).
    from trend_v3.manual_trade import home_root

    home_pre = tmp_path / "pre-post-parity"
    root_pre = home_root(home_pre)
    root_pre.mkdir(mode=0o700, parents=True)
    monkeypatch.setenv("HOME", str(home_pre))
    day1 = "2040-04-05"
    day2 = "2040-04-06"
    later_edition(
        home_pre,
        root_pre,
        datetime.fromisoformat(f"{day1}T08:30:00+08:00"),
        release,
        "v3.3",
        board_proof=visual_kelly_board(
            day1, datetime.fromisoformat(f"{day1}T08:00:00+08:00"), "2040-04-04",
        ),
    )
    ed2 = root_pre / "reports/_evidence" / day2 / "v01"
    ed2.mkdir(mode=0o700, parents=True)
    cutoff2 = datetime.fromisoformat(f"{day2}T08:30:00+08:00")
    proj2 = private_input(
        ed2,
        "reader-projection.json",
        {
            "date": day2,
            "revision": "v01",
            "cutoff": cutoff2.isoformat(),
            "board_date": "2040-04-05",
            "board_version": "2040-04-06 08:00",
            "collection": {
                "parent_board": {
                    "state": "verified",
                    "complete": True,
                    "source": "private/board-day2.json",
                    "data_date": "2040-04-05",
                    "version": "2040-04-06 08:00",
                    "row_count": 1,
                    "observed_at": "2040-04-06T08:00:00+08:00",
                    "groups": [{"name": "TodayOnly", "strength": 75}],
                },
            },
            "short": [],
            "long": [],
        },
    )
    private_input(
        ed2,
        "selection-draft.json",
        {
            "report_date": day2,
            "revision": "v01",
            "cutoff": cutoff2.isoformat(),
            "source": {"commit": release},
            "sources": {},
            "source_sha256": {},
        },
    )
    fees2 = private_input(ed2, "fees.json", {})
    bind2 = prepare_report_evidence(root_pre, day2, "v01", release)
    env_pre = {
        **os.environ,
        "HOME": str(home_pre),
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
    }
    pre_out = tmp_path / "pre-seal-day2.html"
    res_pre = subprocess.run(
        [
            sys.executable, str(RENDERER), str(proj2), str(pre_out),
            "--report-revision", "v01",
        ],
        capture_output=True, text=True, timeout=10, env=env_pre,
    )
    assert res_pre.returncode == 0, res_pre.stderr
    pre_kelly = pre_out.read_text(encoding="utf-8").split(
        '<section id="kelly"', 1,
    )[1].split("</section>", 1)[0]
    pre_groups = re.findall(
        r'<summary aria-controls="[^"]+">([^<]+)</summary>', pre_kelly,
    )
    reader2 = root_pre / "reports" / f"{day2}.html"
    reader2.write_bytes(pre_out.read_bytes())
    reader2.chmod(0o600)
    private_input(
        ed2,
        "report-verification.json",
        bind2 | {
            "report_date": day2,
            "revision": "v01",
            "cutoff": cutoff2.isoformat(),
            "source": {"commit": release},
            "status": "reader_verified",
            "report_sha256": hashlib.sha256(reader2.read_bytes()).hexdigest(),
            "fees_sha256": hashlib.sha256(fees2.read_bytes()).hexdigest(),
            "checks": dict.fromkeys(
                ("template", "privacy", "allowlist", "evidence_consistency"), True,
            ),
        },
    )
    post_out = tmp_path / "post-seal-day2.html"
    res_post = subprocess.run(
        [
            sys.executable, str(RENDERER), str(proj2), str(post_out),
            "--report-revision", "v01",
        ],
        capture_output=True, text=True, timeout=10, env=env_pre,
    )
    assert res_post.returncode == 0, res_post.stderr
    post_kelly = post_out.read_text(encoding="utf-8").split(
        '<section id="kelly"', 1,
    )[1].split("</section>", 1)[0]
    post_groups = re.findall(
        r'<summary aria-controls="[^"]+">([^<]+)</summary>', post_kelly,
    )
    assert pre_groups == ["TodayOnly"]
    assert post_groups == ["TodayOnly"]


def test_yellow_card_coherent_undercovered_calendar_retains_metrics(tmp_path):
    import copy

    from test_hourly_collection import control

    # P2-14: Coherent under-covered equity calendar proof (target_dates -> None)
    # retains verified fields on yellow card; contradictory calendar masks them.
    report = freshness_report()
    report["collection"]["targets"]["US"] = None
    report["collection"]["target_evidence"]["US"] = {
        "state": "verified",
        "kind": "equity",
        "source": "fixture-exchange-calendar",
        "report_date": report["date"],
        "basis_date": "2026-11-22",
        "covered_through": "2026-11-20",
        "sessions": ["2026-11-19", "2026-11-20"],
    }
    api = control()
    projected, _ = api.dated_projection(report)
    us_card = projected["long"][1]["searchable"][0]
    assert us_card["watch_eligible"] is False
    assert us_card["_freshness"] == "waiting"
    assert us_card["strength"] == "60"

    html = render(tmp_path, report, "undercovered-calendar")
    card = reader_cards(html)[us_card["code"]]
    assert 'class="reader-surface waiting"' in card
    assert "<dt>全局强度</dt><dd>60 / 100</dd>" in card
    assert "应建观察仓" not in card

    # Contradictory proof: covers basis_date while target is None.
    contradictory = copy.deepcopy(report)
    contradictory["collection"]["target_evidence"]["US"]["covered_through"] = (
        "2026-11-22"
    )
    bad_html = render(tmp_path, contradictory, "contradictory-calendar")
    bad_card = reader_cards(bad_html)[us_card["code"]]
    assert "<dt>全局强度</dt><dd>待核</dd>" in bad_card
    assert "60 / 100" not in bad_card

    # Round-2 #14: Invalid covered_through, unknown calendar kind, and None inside
    # sessions must mask only the affected card without crashing CLI rendering.
    for tag, patch in (
        ("bad-through", {"covered_through": "not-a-date"}),
        ("unknown-kind", {"kind": "mystery"}),
        ("null-session", {"sessions": ["2026-11-19", None]}),
    ):
        broken = copy.deepcopy(report)
        broken["collection"]["target_evidence"]["US"].update(patch)
        broken_html = render(tmp_path, broken, f"calendar-{tag}")
        broken_card = reader_cards(broken_html)[us_card["code"]]
        assert "<dt>全局强度</dt><dd>待核</dd>" in broken_card
        assert "60 / 100" not in broken_card
        # Unaffected card (BTC) in the same report still renders normally.
        assert "BTC" in reader_cards(broken_html)


def test_kelly_round2_board_and_api_union_invariants(tmp_path, monkeypatch):
    from datetime import datetime

    from test_held_exit import later_edition

    from trend_v3.kelly_ledger import Fill, KellyLedger, RoundIdentity
    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly

    release = "4" * 40

    # Round-2 N1: Authorized API-completed board must STILL union prior complete
    # board + current board + local ledger on the current day, while serving as
    # reusable complete prior catalog on the next day.
    home_n1 = tmp_path / "n1-api-union"
    root_n1 = home_n1 / "store"
    monkeypatch.setenv("HOME", str(home_n1))
    day1, day2, day3 = "2040-05-01", "2040-05-02", "2040-05-03"
    later_edition(
        home_n1,
        root_n1,
        datetime.fromisoformat(f"{day1}T08:30:00+08:00"),
        release,
        "v3.3",
        board_proof=visual_kelly_board(
            day1, datetime.fromisoformat(f"{day1}T08:00:00+08:00"), "2040-04-30",
        ),
    )
    ledger_path = root_n1 / "kelly-paper/paper-kelly.sqlite"
    ledger_path.parent.mkdir(mode=0o700, parents=True)
    ledger = KellyLedger.create(ledger_path)
    ledger.record_fill(
        RoundIdentity(
            account_key="sim-futu-1",
            environment="SIMULATE",
            instrument_key="US.NVDA",
            direction="long",
            source_group="OnlyLedger",
            report_ref=f"{day1}/v01/{'a' * 64}",
            currency="USD",
        ),
        Fill(
            event_key="n1-open",
            side="buy",
            quantity="5",
            notional="500",
            occurred_at=f"{day1}T09:00:00+08:00",
            receipt_ref="futu-order/n1-open",
        ),
    )
    gap = {"name": "API补齐B", "row_date": day1, "field": "strength"}
    day2_cutoff = datetime.fromisoformat(f"{day2}T08:30:00+08:00")
    day2_obs = datetime.fromisoformat(f"{day2}T08:00:00+08:00")
    api_complete_proof = visual_kelly_board(day2, day2_obs, day1) | {
        "coverage": "partial",
        "board_api_calls": 1,
        "header_count": 2,
        "rows": [
            {"name": "视觉确认A", "strength": 60, "row_date": day1},
            {"name": "API补齐B", "strength": None, "row_date": day1},
        ],
        "gaps": [gap],
        "fallback": {
            "state": "verified",
            "group": "金融资产",
            "version": "later synthetic board",
            "source": "private/official-board-response.json",
            "authorization": "private/confirmed-free",
            "observed_at": f"{day2}T08:05:00+08:00",
            "rows": [gap | {"strength": "82"}],
        },
    }
    proj2, _, _ = later_edition(
        home_n1, root_n1, day2_cutoff, "5" * 40, "v3.3",
        board_proof=api_complete_proof,
    )
    day2_kelly = report_kelly(
        root_n1, proj2.parent, frozen_report(root_n1, day2, "v01", "5" * 40),
        day2_cutoff,
    )
    assert day2_kelly is not None
    assert day2_kelly["groups"] == [
        "Verified board group",
        "Unrelated class",
        "视觉确认A",
        "API补齐B",
        "OnlyLedger",
    ]
    # Next day unavailable board reuses day2's API-completed board (plus ledger).
    day3_cutoff = datetime.fromisoformat(f"{day3}T08:30:00+08:00")
    unavail3 = {
        "mode": "fresh",
        "report_date": day3,
        "attempted": True,
        "observed_at": f"{day3}T08:00:00+08:00",
        "blocking_step": "WeChat unavailable",
        "coverage": "unavailable",
        "board_api_calls": 0,
        "rows": [],
    }
    proj3, _, _ = later_edition(
        home_n1, root_n1, day3_cutoff, "6" * 40, "v3.3", board_proof=unavail3,
    )
    day3_kelly = report_kelly(
        root_n1, proj3.parent, frozen_report(root_n1, day3, "v01", "6" * 40),
        day3_cutoff,
    )
    assert day3_kelly is not None
    assert day3_kelly["groups"] == ["视觉确认A", "API补齐B", "OnlyLedger"]

    # Round-2 #6: Visual row B with a future row_date > report_date contradicts
    # API gap row B on an earlier date; fallback must be rejected while visual A stays.
    home_6 = tmp_path / "r2-future-visual-date"
    root_6 = home_6 / "store"
    monkeypatch.setenv("HOME", str(home_6))
    future_visual = visual_kelly_board(day2, day2_obs, day1) | {
        "coverage": "partial",
        "board_api_calls": 1,
        "header_count": 2,
        "rows": [
            {"name": "视觉确认A", "strength": 60, "row_date": day1},
            {"name": "API补齐B", "strength": None, "row_date": "2040-05-09"},
        ],
        "gaps": [gap],
        "fallback": api_complete_proof["fallback"],
    }
    proj6, _, _ = later_edition(
        home_6, root_6, day2_cutoff, release, "v3.3", board_proof=future_visual,
    )
    kelly6 = report_kelly(
        root_6, proj6.parent, frozen_report(root_6, day2, "v01", release),
        day2_cutoff,
    )
    assert kelly6 is not None
    assert kelly6["groups"] == ["视觉确认A"]


@pytest.mark.parametrize(
    "proof_type", ["visual", "blocked", "restricted", "unavailable"],
)
@pytest.mark.parametrize("matches_parent", [True, False])
def test_bound_board_proof_checks_parent(
    tmp_path, monkeypatch, proof_type, matches_parent,
):
    from datetime import datetime

    from test_held_exit import later_edition
    from test_paper_entry import private_input

    from trend_v3.kelly_paper_source import frozen_report
    from trend_v3.kelly_report import report_kelly
    from trend_v3.paper_report import prepare_report_evidence

    release = "4" * 40
    day1, day2, day3 = "2040-05-01", "2040-05-02", "2040-05-03"
    day2_obs = datetime.fromisoformat(f"{day2}T08:00:00+08:00")
    day2_cutoff = datetime.fromisoformat(f"{day2}T08:30:00+08:00")
    day3_cutoff = datetime.fromisoformat(f"{day3}T08:30:00+08:00")
    home_n3 = tmp_path / "n3-board-contradict"
    root_n3 = home_n3 / "store"
    monkeypatch.setenv("HOME", str(home_n3))
    ed_n3 = root_n3 / "reports/_evidence" / day2 / "v01"
    ed_n3.mkdir(mode=0o700, parents=True)
    bound_proof = visual_kelly_board(day2, day2_obs, day1)
    board_rows = bound_proof["rows"]
    parent_observed = day2_obs.isoformat()
    if proof_type != "visual":
        parent_observed = f"{day2}T08:05:00+08:00"
        bound_proof = bound_proof | {
            "coverage": "unavailable",
            "board_version": "later synthetic board",
            "board_api_calls": 1,
            "rows": [],
            "fallback": {
                "state": "verified",
                "group": "金融资产",
                "version": "later synthetic board",
                "source": "private/official-board-response.json",
                "authorization": "private/confirmed-free",
                "observed_at": parent_observed,
                "complete": True,
                "row_count": 2,
                "tail_evidence": "private/official-last-page",
                "rows": board_rows,
            },
        }
        if proof_type == "blocked":
            del bound_proof["app"]
            bound_proof["blocking_step"] = "app access rejected"
        elif proof_type == "restricted":
            bound_proof["attempted"] = False
            bound_proof["restriction"] = {
                "applies_to": "scheduled_daily_financial_board",
                "source": "private/approved-restriction",
                "evidence": "private/visual-disabled",
            }
    board_n3 = private_input(ed_n3, "board-acquisition.json", bound_proof)
    private_input(
        ed_n3,
        "reader-projection.json",
        {
            "date": day2,
            "revision": "v01",
            "cutoff": day2_cutoff.isoformat(),
            "board_date": day1,
            "board_version": "later synthetic board",
            "collection": {
                "parent_board": {
                    "state": "verified",
                    "complete": True,
                    "source": "board-acquisition.json",
                    "data_date": day1,
                    "version": "later synthetic board",
                    "row_count": 2,
                    "observed_at": parent_observed,
                    "groups": board_rows if matches_parent else [
                        {"name": "矛盾名称X", "strength": 55, "row_date": day1},
                        {"name": "矛盾名称Y", "strength": 32, "row_date": day1},
                    ],
                },
            },
            "short": [],
            "long": [],
        },
    )
    private_input(
        ed_n3,
        "selection-draft.json",
        {
            "report_date": day2,
            "revision": "v01",
            "cutoff": day2_cutoff.isoformat(),
            "source": {"commit": release},
            "sources": {"board": board_n3.name},
            "source_sha256": {
                "board": hashlib.sha256(board_n3.read_bytes()).hexdigest(),
            },
        },
    )
    fees_n3 = private_input(ed_n3, "fees.json", {})
    bind_n3 = prepare_report_evidence(root_n3, day2, "v01", release)
    reader_n3 = root_n3 / "reports" / f"{day2}.html"
    reader_n3.parent.mkdir(mode=0o700, exist_ok=True)
    reader_n3.write_text(
        '<section id="kelly"><h2>当前凯利胜率</h2>'
        '<p class="positions-note">未接入</p></section>',
        encoding="utf-8",
    )
    reader_n3.chmod(0o600)
    private_input(
        ed_n3,
        "report-verification.json",
        bind_n3 | {
            "report_date": day2,
            "revision": "v01",
            "cutoff": day2_cutoff.isoformat(),
            "source": {"commit": release},
            "status": "reader_verified",
            "report_sha256": hashlib.sha256(reader_n3.read_bytes()).hexdigest(),
            "fees_sha256": hashlib.sha256(fees_n3.read_bytes()).hexdigest(),
            "checks": dict.fromkeys(
                ("template", "privacy", "allowlist", "evidence_consistency"), True,
            ),
        },
    )
    current = report_kelly(
        root_n3, ed_n3, frozen_report(root_n3, day2, "v01", release), day2_cutoff,
    )
    unavail3 = {
        "mode": "fresh",
        "report_date": day3,
        "attempted": True,
        "observed_at": f"{day3}T08:00:00+08:00",
        "blocking_step": "WeChat unavailable",
        "coverage": "unavailable",
        "board_api_calls": 0,
        "rows": [],
    }
    proj_n3_next, _, _ = later_edition(
        home_n3, root_n3, day3_cutoff, "7" * 40, "v3.3", board_proof=unavail3,
    )
    next_day = report_kelly(
        root_n3, proj_n3_next.parent, frozen_report(root_n3, day3, "v01", "7" * 40),
        day3_cutoff,
    )
    if matches_parent:
        assert current["groups"] == next_day["groups"] == [
            "Verified board group", "Unrelated class",
        ]
    else:
        assert current is next_day is None


def test_yellow_cards_retain_verified_metrics_without_watch_or_open_eligibility(
    tmp_path,
):
    from copy import deepcopy
    from datetime import date

    from test_hourly_collection import control

    from trend_v3 import paper_evidence

    def make_card(
        code, name, market, data_date, strength, local_strength,
        *, trend="热", events=None, watch_eligible=True,
    ):
        return {
            "code": code,
            "name": name,
            "market": market,
            "instrument_type": "spot" if market == "CRYPTO" else "ETF",
            "instrument_id": code.lower(),
            "data_date": data_date,
            "direct_verified": True,
            "platform_match_verified": True,
            "watch_eligible": watch_eligible,
            "trend": trend,
            "strength": strength,
            "local_strength": local_strength,
            "signal_events": ["温转热"] if events is None else events,
        }

    fresh_card = make_card(
        "FRESH", "当期最新乙", "US", "2026-11-20", "40", "35",
        trend="温", events=[], watch_eligible=False,
    )
    no_calendar_card = make_card(
        "NOCAL", "缺日历甲", "JP", "2026-11-20", "95", "88",
        trend="热", events=["温转热"], watch_eligible=True,
    )
    stale_card = make_card(
        "STALE", "滞后一日丙", "CRYPTO", "2026-11-21", "92", "85",
        trend="热", events=["温转热"], watch_eligible=True,
    )
    withdrawn_card = make_card(
        "WDRN", "撤回字段丁", "CRYPTO", "2026-11-21", "96", "89",
        trend="热", events=["温转热"], watch_eligible=True,
    )
    conflict_card = make_card(
        "CONF", "冲突字段戊", "CRYPTO", "2026-11-21", "97", "90",
        trend="热", events=["温转热"], watch_eligible=True,
    )
    future_card = make_card(
        "FUTR", "未来日期己", "CRYPTO", "2026-11-23", "99", "99",
        trend="热", events=["温转热"], watch_eligible=True,
    )

    cards_list = [
        no_calendar_card,
        stale_card,
        fresh_card,
        withdrawn_card,
        conflict_card,
        future_card,
    ]
    report = freshness_report()
    group = report["long"][0]
    group["direct"] = cards_list
    group["searchable"] = []
    group["related"] = []
    group["coverage"] = {
        "state": "complete",
        "instrument_ids": [c["instrument_id"] for c in cards_list],
    }
    report["collection"]["targets"]["JP"] = None
    report["collection"]["evidence"] = {
        k: v
        for k, v in report["collection"]["evidence"].items()
        if not k.startswith("/long/0/searchable/")
    }
    report["collection"]["evidence"]["/long/0/coverage"]["value"] = deepcopy(
        group["coverage"]
    )
    report["collection"]["worklist"] = [
        item
        for item in report["collection"]["worklist"]
        if not item["path"].startswith("/long/0/searchable/")
    ]
    for idx, asset in enumerate(cards_list):
        for field in ("trend", "strength", "local_strength", "signal_events"):
            path = f"/long/0/direct/{idx}/{field}"
            report["collection"]["worklist"].append({
                "path": path,
                "label": asset["code"] + " " + field,
                "market": asset["market"],
                "target_date": report["collection"]["targets"].get(asset["market"]),
            })
            proof = {
                "state": "verified",
                "data_date": asset["data_date"],
                "version": "fixture-v1",
                "identity": asset["instrument_id"],
                "market": asset["market"],
                "instrument_type": asset["instrument_type"],
                "source": "fixture-wechat-frame",
                "value": asset[field],
            }
            if asset["code"] == "WDRN" and field in ("strength", "signal_events"):
                proof["state"] = "withdrawn"
            if asset["code"] == "CONF" and field == "strength":
                proof["identity"] = "other-id"
            if asset["code"] == "CONF" and field == "trend":
                proof["value"] = "凉"
            report["collection"]["evidence"][path] = proof

    api = control()
    projected, _ = api.dated_projection(report)
    projected_by_code = {a["code"]: a for a in projected["long"][0]["direct"]}
    assert projected_by_code["NOCAL"]["watch_eligible"] is False
    assert projected_by_code["STALE"]["watch_eligible"] is False
    assert not api.assess(report)["complete"]

    html = render(tmp_path, report, "yellow-retain")
    assert "数据收集中" in html and "数据已完备" not in html
    rendered = reader_cards(html)

    # (a) Missing calendar target: yellow card retains verified metrics, no watch tag.
    nocal = rendered["NOCAL"]
    assert 'class="reader-surface waiting"' in nocal
    assert "日期待核" in nocal and "本期最新" not in nocal
    assert "行情截至 2026-11-20" in nocal
    assert "<dt>当前趋势</dt><dd>热</dd>" in nocal
    assert "<dt>全局强度</dt><dd>95 / 100</dd>" in nocal
    assert "<dt>同品种强度</dt><dd>88 / 100</dd>" in nocal
    assert '<dd class="reader-event">温转热</dd>' in nocal
    assert "应建观察仓" not in nocal

    # (b) One-day stale card: yellow card retains verified metrics, no watch marker.
    stale = rendered["STALE"]
    assert 'class="reader-surface waiting"' in stale
    assert "待更新 · 等 2026-11-22" in stale and "本期最新" not in stale
    assert "行情截至 2026-11-21（历史数据）" in stale
    assert "<dt>当前趋势</dt><dd>热</dd>" in stale
    assert "<dt>全局强度</dt><dd>92 / 100</dd>" in stale
    assert "<dt>同品种强度</dt><dd>85 / 100</dd>" in stale
    assert '<dd class="reader-event">温转热</dd>' in stale
    assert "应建观察仓" not in stale

    # Fresh valid-strength card must rank ahead of retained yellow cards.
    long_block = html.split('id="long"', 1)[1].split("</section>", 1)[0]
    order = re.findall(r'<h4 class="reader-name">(\S+)', long_block)
    assert order.index("FRESH") < order.index("NOCAL")
    assert order.index("FRESH") < order.index("STALE")
    assert order.index("NOCAL") < order.index("STALE")
    assert order.index("STALE") < order.index("FUTR")

    # Negative guards: withdrawn, conflict, and future cards remain strictly masked.
    wdrn = rendered["WDRN"]
    assert "<dt>全局强度</dt><dd>待核</dd>" in wdrn
    assert '<dd class="reader-event">待查</dd>' in wdrn
    assert "96 / 100" not in wdrn and "应建观察仓" not in wdrn

    conf = rendered["CONF"]
    assert "<dt>全局强度</dt><dd>待核</dd>" in conf
    assert "<dt>当前趋势</dt><dd>待核</dd>" in conf
    assert "97 / 100" not in conf and "应建观察仓" not in conf

    futr = rendered["FUTR"]
    assert 'class="reader-surface waiting"' in futr
    assert "<dt>当前趋势</dt><dd>待核</dd>" in futr
    assert "<dt>全局强度</dt><dd>待核</dd>" in futr
    assert "<dt>同品种强度</dt><dd>待核</dd>" in futr
    assert '<dd class="reader-event">待查</dd>' in futr
    assert "99 / 100" not in futr and "温转热" not in futr and "应建观察仓" not in futr

    # Paper trading candidate eligibility stays strictly fail-closed on raw input.
    for idx, code in ((0, "NOCAL"), (1, "STALE")):
        raw_asset = report["long"][0]["direct"][idx]
        assert raw_asset["code"] == code
        candidate, reason = paper_evidence.read_candidate(
            raw_asset,
            report["long"][0],
            f"/long/0/direct/{idx}",
            "long",
            date.fromisoformat(report["date"]),
            report["collection"],
            report["collection"]["evidence"],
            {"gaps": {}, "instruments": {}, "board_version": report["board_version"]},
        )
        assert candidate is None and reason == "data_date_unverified"


def test_dated_projection_blocks_watch_eligible_when_parent_not_updated_or_flat():
    from test_hourly_collection import control

    api = control()
    day, target = "2026-12-09", "2026-12-08"
    report, _ = test_paper_entry.report("600566.SH")
    report.update(
        date=day,
        cutoff=f"{day}T08:30:00+08:00",
        selection_mode="threshold-v1",
    )
    [group] = report["long"]
    group["name"] = "老登资产代表"
    [asset] = group["direct"]
    asset.update(name="济川药业", market="CN", currency="CNY", data_date=target)
    parent = {
        "name": group["name"],
        "strength": 83,
        "row_date": "2026-12-07",
        "temperature": "温",
    }
    collection = report["collection"]
    collection["targets"] = {"CN": target}
    collection["target_evidence"] = {
        "CN": {
            "state": "verified",
            "kind": "equity",
            "report_date": day,
            "basis_date": target,
            "sessions": [target],
            "covered_through": target,
            "source": "fixture CN calendar",
        }
    }
    collection["parent_board"] = {
        "state": "verified",
        "source": "fixture parent board",
        "version": report["board_version"],
        "temperature_schema": 1,
        "observed_at": f"{day}T08:00:00+08:00",
        "groups": [parent],
    }
    for path, proof in collection["evidence"].items():
        if path.startswith("/long/0/direct/0/"):
            proof.update(market="CN", data_date=target)

    def projected_asset():
        projected, _ = api.dated_projection(report)
        [card] = projected["long"][0]["direct"]
        assert card["_card_current"] is True
        assert card["trend"] == "热" and card["signal_events"] == ["温转热"]
        return card

    lagging = projected_asset()
    assert lagging["watch_eligible"] is False
    assert lagging["reason"] == "父类行情日期或观察证据待核"
    parent.update(row_date=target, temperature="平")
    flat = projected_asset()
    assert flat["watch_eligible"] is False
    assert flat["reason"] == "大类当前温度不符合该方向开仓纪律（大类为平或反向）"
    parent["temperature"] = "温"
    assert projected_asset()["watch_eligible"] is True
    assert asset["watch_eligible"] is True

    saved_parent = collection.pop("parent_board")
    missing_board = projected_asset()
    assert missing_board["watch_eligible"] is False
    assert missing_board["reason"] == "父类行情日期或观察证据待核"
    collection["parent_board"] = saved_parent
    saved_parent["data_date"] = parent.pop("row_date")
    assert projected_asset()["watch_eligible"] is False
    parent["row_date"] = target
    saved_parent["observed_at"] = f"{day}T08:31:00+08:00"
    assert projected_asset()["watch_eligible"] is False

    saved_parent["observed_at"] = f"{day}T08:00:00+08:00"
    asset["market"] = "US"
    collection["targets"] = {"US": target, "HK": target}
    proof = collection["target_evidence"].pop("CN")
    collection["target_evidence"].update(US=proof, HK=None)
    for path, field in collection["evidence"].items():
        if path.startswith("/long/0/direct/0/"):
            field["market"] = "US"
    assert projected_asset()["watch_eligible"] is True


@pytest.mark.parametrize(("short", "label", "keep_trend", "eligible"), [
    (False, None, True, False),
    (False, "凉转寒", True, False),
    (True, "温转热", True, False),
    (False, "温转热", True, True),
    (True, "凉转寒", True, True),
    (False, "温转热", False, True),
    (True, "凉转寒", False, True),
])
def test_threshold_watch_eligibility_requires_verified_direction_label(
    short, label, keep_trend, eligible,
):
    from test_hourly_collection import control

    report, _ = test_paper_entry.report("ABC", short=short)
    day, target = report["date"], report["board_date"]
    report.update(selection_mode="threshold-v1", cutoff=f"{day}T08:30:00+08:00")
    direction = "short" if short else "long"
    [group] = report[direction]
    [asset] = group["direct"]
    collection = report["collection"]
    collection["parent_board"] = {
        "state": "verified", "source": "fixture parent", "version": "v1",
        "observed_at": f"{day}T08:00:00+08:00", "temperature_schema": 1,
        "groups": [{
            "name": group["name"], "row_date": target, "market": "US",
            "strength": 17 if short else 83, "temperature": "凉" if short else "温",
        }],
    }
    prefix = f"/{direction}/0/direct/0"
    evidence = collection["evidence"]
    if short:
        asset["strength"] = evidence[f"{prefix}/strength"]["value"] = 15
    events = [label] if label is not None else []
    asset["signal_events"] = evidence[f"{prefix}/signal_events"]["value"] = events
    temperature = asset["trend"]
    if not keep_trend:
        del asset["trend"], evidence[f"{prefix}/trend"]

    projected, _ = control().dated_projection(report)
    [card] = projected[direction][0]["direct"]
    assert card["_card_current"] is True and card["signal_events"] == events
    assert card.get("trend") == (temperature if keep_trend else None)
    assert card["watch_eligible"] is eligible


def test_daily_reader_uses_cash_alias_for_calendar_only(tmp_path):
    from test_hourly_collection import control
    from test_market_calendars import alias_equity_calendar, run_calendar_override_cli

    report_day, basis, earlier = "2026-12-09", "2026-12-08", "2026-12-07"
    proof = alias_equity_calendar(report_day, basis, basis)
    calendars = run_calendar_override_cli(tmp_path, report_day, {"cn_equity": proof})
    report = complete_report()
    report.update(
        date=report_day, board_date=basis, cutoff=f"{report_day}T08:30:00+08:00",
    )
    collection = report["collection"]
    collection.update(calendars)
    collection["targets"]["BOARD"] = basis
    collection["verified_at"] = f"{report_day}T08:20:00+08:00"
    for direction in ("short", "long"):
        for group in report[direction]:
            group["data_date"] = basis
            for asset in group.get("searchable", []):
                asset["data_date"] = basis
    group = report["long"][1]
    [asset] = group["searchable"]
    asset.update(market="CN", watch_eligible=True, signal_events=["温转热"])
    for item in collection["worklist"]:
        item["target_date"] = basis
        field = collection["evidence"][item["path"]]
        field["data_date"] = basis
        if item["path"].startswith("/long/1/searchable/0/"):
            item["market"] = field["market"] = "CN"
            if item["path"].endswith("/signal_events"):
                field["value"] = asset["signal_events"]
        if item["path"] == "/board_date":
            field["value"] = basis
    # Finish the original reader's two-seat report with the alias-keyed calendar.
    api = control()
    assert api.assess(report)["pending"] == []

    report["selection_mode"] = "threshold-v1"
    local_proof = collection["evidence"]["/long/1/searchable/0/local_strength"]
    asset["local_strength"] = local_proof["value"] = 82
    parent = {"name": group["name"], "market": "CN", "row_date": basis,
              "strength": 83, "temperature": "温"}
    collection["parent_board"] = {
        "state": "verified", "source": "fixture parent board",
        "version": report["board_version"], "temperature_schema": 1,
        "observed_at": f"{report_day}T08:00:00+08:00", "groups": [parent],
    }

    def project():
        projected, _ = api.dated_projection(report)
        return projected["long"][1]["searchable"][0]

    card = project()
    assert card["_freshness"] == "fresh" and card["watch_eligible"] is True
    trend = collection["evidence"]["/long/1/searchable/0/trend"]
    trend["market"] = "cn_equity"
    card = project()
    assert card["_freshness"] == "fresh"
    assert card["trend"] is None and card["watch_eligible"] is False
    trend["market"] = "CN"

    removed_trend = asset.pop("trend")
    evidence = collection["evidence"]
    trend_path = "/long/1/searchable/0/trend"
    del evidence[trend_path]
    card = project()
    assert card.get("trend") is None and card["watch_eligible"] is True
    signal = evidence["/long/1/searchable/0/signal_events"]
    for events in ([], ["凉转寒"]):
        asset["signal_events"] = signal["value"] = events
        card = project()
        assert card["signal_events"] == events and card["watch_eligible"] is False
    asset["signal_events"] = signal["value"] = ["温转热"]
    asset["trend"] = removed_trend
    evidence[trend_path] = trend

    note = api.reader_class_date_note(report, parent, earlier)
    assert note == "更新日期 2026-12-07 · 待更新"
    proof_entry = collection["target_evidence"]["cn_equity"]
    proof_entry["acquired_at"] = f"{report_day}T08:31:00+08:00"
    assert api.reader_class_date_note(report, parent, earlier) == "更新日期 2026-12-07"
    proof_entry.pop("acquired_at")

    targets, proofs = collection["targets"], collection["target_evidence"]
    for target, alias_proof in (
        (earlier, alias_equity_calendar(report_day, basis, earlier)),
        (None, {"state": "unknown"}),
    ):
        targets["CN"], proofs["CN"] = basis, proof
        targets["cn_equity"], proofs["cn_equity"] = target, alias_proof
        card = project()
        assert card["_freshness"] == "waiting" and card["watch_eligible"] is False
        assert card["trend"] is None and card["strength"] is None
        assert card["signal_events"] == []


@pytest.mark.parametrize("offered_before_close", [False, True])
def test_daily_report_lists_only_openings_first_planned_after_market_close(
    tmp_path, offered_before_close,
):
    from datetime import datetime
    from shutil import copytree
    from types import SimpleNamespace

    from test_paper_approval import approval_case
    from test_paper_crypto_exit import publish_fixture
    from test_paper_entry import DAY, BridgeOpenD, frozen_bridge, save_bridge_fixture

    after = datetime.fromisoformat(f"{DAY}T15:05:00+08:00")
    before_close = after.replace(hour=14)
    clock = SimpleNamespace(now=before_close if offered_before_close else after)
    root, _, _, initial, _ = frozen_bridge(
        tmp_path, [("600001.SH", "CN", "qualified")], cutoff_at=clock.now,
    )
    service, reader, _ = approval_case(
        tmp_path, root=root, sdk=BridgeOpenD(), clock=lambda: clock.now,
    )
    if offered_before_close:
        archive = initial / "reader-original.html"
        archive.write_bytes(reader.read_bytes())
        archive.chmod(0o600)
        before = service.inspect_report(DAY)
        [offered] = before["items"]
        assert offered["state"] == "actionable"
        report, selection, info = service.latest_report(DAY, source_only=True)
        revised = copytree(initial, initial.with_name("v03"))
        selection = json.loads(json.dumps(selection).replace("/v02/", "/v03/"))
        clock.now = after
        cutoff = after.isoformat()
        report["cutoff"] = cutoff
        selection.update(revision="v03", cutoff=cutoff)
        selection["daily_bridge"].update(revision="v03", cutoff=cutoff)
        info = info | {"revision": "v03", "cutoff": cutoff}
        save_bridge_fixture(revised, report, selection)
        publish_fixture(tmp_path, (report, selection, info, revised))

    current = service.inspect_report(DAY)
    plan, _ = service._current(DAY)
    assert not any("approve_token" in row for row in current["items"])
    assert not plan["lines"]
    scope = {"owner": plan["owner"], "id": plan["session"], "date": DAY}
    paper = service._entry(scope, DAY).status(now=after)
    assert "holdings" in paper
    html = render(
        tmp_path, {"date": DAY, "paper_entry": paper},
        "after-close", report_revision=current["revision"],
    )
    section = html.split('id="simulation"', 1)[1].split('<section id="kelly"', 1)[0]
    assert ("SH.600001" in section) is not offered_before_close
    assert ("已错过本次开盘" in section) is not offered_before_close
