"""Allowlisted simulation section shared by the reader and trusted publisher."""

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from html import escape

_QUANTITY_PATTERN = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")

FLAT_REASON = "原右侧开仓、当期温度为平"
WAVE_REASON = "wave_not_ready"
WAVE_WAITING = "当前波次大类或持仓信号采集未完成，待收齐后解锁审批"

PAPER_STATES = {
    "pending": "待执行",
    "skipped": "已跳过",
    "denied": "Ray 未批准",
    "active": "已提交",
    "filled": "全部成交",
    "unknown": "回执待核",
    "rejected": "拒单",
    "cancelled": "剩余撤销",
}
PAPER_REASONS = {
    WAVE_REASON: WAVE_WAITING,
    "exit_same_session": "当期已有平多委托",
    "exit_inventory_unverified": "原模拟多头或全量可卖数待核",
    "exit_order_pending": "同标的已有未结或待核委托",
    "exit_origin_or_order_unverified": "原开仓归属或未结委托待核",
    "exit_reading_missing": "持仓详情还没读到，每小时自动重试；收到登录二维码请扫码",
    "exit_trim_below_minimum_size": (
        "1/3 止盈数量或余仓低于最小下单量，已跳过（碎单保护）"
    ),
    "board_unverified": "榜单日期或版本证据待核",
    "platform_close_unverified": "平台收盘批更新待核或仍为盘中版本",
    "market_calendar_unverified": "市场适用交易日日历待核",
    "parent_class_temperature_ineligible": (
        "大类当前温度不符合该方向开仓纪律（大类为平或反向）"
    ),
    "parent_class_temperature_unverified": "大类母榜温度证据待核",
    "parent_class_strength_ineligible": "大类母榜强度未达该方向开仓门槛",
    "parent_market_data_unverified": "父类行情日期或观察证据待核",
    "observation_time_unverified": "标的实际观察时间待核或晚于截至",
    "verified_no_signal": "已核实无开仓信号",
    "board_seat_unverified": "榜单席位证据待核",
    "coverage_unverified": "成员范围证据待核",
    "waiting_for_ray": "等候 Ray 确认",
    "waiting_for_open": "等候目标市场开盘",
    "awaiting_late_confirmation": "等候原计划项目的当日新确认",
    "not_approved": "开盘前未收到确认",
    "ray_denied": "Ray 明确拒绝",
    "missed_open": "已错过本次开盘",
    "planned_after_close": "已错过本次开盘",
    "open_dispatch_deadline": "开盘报单时间已过",
    "late_dispatch_deadline": "本次开盘后确认已过期",
    "late_not_authorized": "本次开盘后确认已失效",
    "retry_deadline": "本次重试授权已过期",
    "approval_evidence_unavailable": "原计划回复记录无法核实",
    "report_revised_or_unverified": "原报告已更新或无法核实",
    "execution_conditions_unverified": "当前交易条件无法核实",
    "market_not_open": "当前市场未核实可接收市价单",
    "market_halted": "标的已停牌",
    "market_order_unsupported": "富途不支持市价单",
    "broker_timeout": "券商回执超时",
    "broker_disconnected": "券商连接中断",
    "broker_receipt_unverified": "未核实券商回执",
    "broker_receipt_conflict": "券商回执有矛盾，需重新对账",
    "awaiting_broker_receipt": "等待原订单对账",
    "plan_superseded": "原计划已由新报告替代",
    "instrument_busy": "已有持仓、挂单或待对账委托",
    "instrument_position": "已有持仓",
    "instrument_working_order": "已有挂单",
    "instrument_order_reconciliation_pending": "委托状态待核，需对账",
    "instrument_confirmed_fill": "已有确认成交，等待持仓更新",
    "instrument_reserved": "本计划已为该标的预留资金",
    "approved_size_unavailable": "已批准数量当前不可用",
    "approval_read_timeout": "富途读取超时",
    "approval_ledger_changed": "交易记录持续变化，请重新确认",
    "approval_below_round_lot": "可用额度不足一手",
    "approval_requires_feishu": "请在飞书卡片上点同意",
    "futu_cannot_short": "富途提示不能做空",
    "futu_insufficient_funds": "富途提示资金不足",
    "futu_halted": "富途提示停牌",
    "futu_outside_session": "富途提示不在交易时间",
    "futu_reason_unavailable": "富途未说明可识别的原因",
    "approved_size_exceeds_entry_budget": "当前净资产 2% 的预算不足以覆盖批准数量",
    "approved_size_exceeds_available_funds": "当前可用资金不足以覆盖批准数量",
    "approved_size_exceeds_exposure": "当前剩余敞口不足以覆盖批准数量",
    "short_capacity_unverified": "模拟账户可卖空数量待核",
    "crypto_route_unverified": "加密现货模拟路径待核",
    "option_paper_unsupported": "模拟盘暂不支持期权下单（日报已保留可开仓）",
    "portfolio_slots_full": "模拟组合已达到 10 个标的",
    "portfolio_currency_unverified": "账户敞口币种待核",
    "raw_signal_unverified": "原始信号记录未核实",
    "identity_market_unverified": "标的及市场身份待核",
    "membership_unverified": "直属归属证据待核",
    "market_no_session": "目标日无正常交易时段",
    "opening_unverified": "正常开盘时段待核",
    "reference_price_or_lot_unverified": "参考价或整手规格待核",
    "reference_price_unverified": "当前参考价待核",
    "simulate_account_unavailable": "可用模拟账户待核",
    "paper_market_facts_unavailable": "模拟账户或市场字段待核",
    "future_contract_unverified": "期货交割月映射待核",
    "future_specification_unverified": "期货合约规格或交易时段待核",
    "future_underlying_unverified": "期货标的与券商合约对应关系待核",
    "future_currency_unverified": "期货合约计价币种待核",
    "future_session_unverified": "期货适用日间交易时段待核",
    "future_expiry_unverified": "期货最后交易日待核",
    "future_quantity_unit_unverified": "期货报单单位或乘数待核",
    "market_status_unverified": "券商快照未确认标的正常可交易",
    "a_share_etf_route_unverified": "A 股 ETF 的模拟市价路径待核",
    "etf_exposure_unverified": "ETF 的 1 倍敞口待核",
    "daily_board_coverage_unverified": "日报母榜覆盖待核",
    "daily_class_coverage_unverified": "日报大类范围待核",
    "daily_member_coverage_unverified": "日报成员覆盖待核",
    "daily_target_coverage_unverified": "日报适用行情日待核",
    "observation_unverified": "开仓信号证据待核",
    "observation_conflict": "开仓信号证据不一致",
    "observation_withdrawn": "已移出本期名单",
    "identity_conflict": "标的身份资料不一致",
    "account_or_size_unverified": "模拟账户或可开仓数量待核",
    "order_below_minimum_size": "计划数量低于交易所最小下单量",
    "order_below_minimum_notional": "计划金额低于交易所最小名义额",
    "crypto_execution_not_enabled": "加密模拟盘下单尚未启用（仅计划卡片）",
    "paper_account_unavailable": "模拟账户当前不可用",
    "portfolio_exposure_unverified": "账户敞口待核",
    "portfolio_account_unverified": "账户身份待核",
    "market_capacity_unverified": "模拟账户可下单数量待核",
    "route_unverified": "下单路径待核",
    "route_source_unverified": "下单路径来源待核",
    "product_unverified": "产品类型待核",
    "currency_unverified": "标的币种待核",
    "short_route_unsupported": "该品种暂无可用做空路径",
    "raw_or_route_evidence_unavailable": "原始证据或下单路径待核",
    "pending_verification": "手工条件待核",
    "funds": "资金待核",
    "exposure": "敞口待核",
    "limit_price": "限价待核",
    "quantity_precision": "数量精度待核",
    "labels": "信号标签",
    "current": "当期温度",
    "previous": "前期温度",
    "membership": "成员归属",
    "eligibility": "开仓资格",
    "data_date": "数据日期",
    "target_day": "适用行情日",
    "identity": "标的身份",
    "market": "市场",
    "instrument_type": "产品类型",
}
PAPER_CODE = re.compile(r"[A-Z0-9][A-Z0-9_.-]{0,39}", re.IGNORECASE | re.ASCII)
SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9._:/-]{0,39}", re.ASCII)
MARKET = re.compile(r"[A-Z][A-Z0-9_-]{1,15}", re.ASCII)
CURRENCY = re.compile(r"[A-Z]{3,6}", re.ASCII)
PRODUCTS = {"stock", "etf", "future", "perpetual", "crypto", "option", "other"}
_MANUAL_CODE = re.compile(r"[A-Z0-9][A-Z0-9._:/-]{0,56}", re.ASCII)
_MONEY_PREFIX = {
    "USD": "US$", "HKD": "HK$", "CNY": "¥", "JPY": "¥",
    "SGD": "S$", "AUD": "A$", "CAD": "C$", "MYR": "RM",
}
_OUTCOMES = {"win": "赢", "loss": "负", "flat": "平"}
_PRODUCT_LABELS = {
    "stock": "股票", "etf": "ETF", "future": "期货", "perpetual": "永续合约",
    "crypto": "加密货币", "option": "期权", "other": "其他",
}
PAPER_PLACEHOLDER = '        <p class="positions-note">未接入</p>'
KELLY_PLACEHOLDER = '<p class="positions-note">未接入</p>'
LEGACY_KELLY_PLACEHOLDER = "<div><dt>模拟盘</dt><dd>未接入</dd></div>"
_KELLY_STYLE_OPEN = """<style>
#kelly .kelly-label{color:var(--muted);font-size:.8rem;margin-block:.3rem .8rem}
#kelly .kelly-scroll{max-inline-size:100%;overflow-x:auto;
  overscroll-behavior-x:contain;background:var(--paper);
  border-block:1px solid var(--rule)}
#kelly table{border-collapse:collapse;inline-size:100%;white-space:nowrap;
  font-size:.875rem;font-variant-numeric:tabular-nums}
#kelly th,#kelly td{padding:.65rem .8rem;text-align:end;
  border-block-end:1px solid var(--soft-rule)}
#kelly th{color:var(--muted);font-size:.8rem;font-weight:650}
#kelly th:first-child,#kelly td:first-child{text-align:start}
"""
_KELLY_LEGACY_STYLE_OPEN = _KELLY_STYLE_OPEN + """\
#kelly tbody tr:last-child :is(th,td){border-block-end:0}
#kelly .kelly-note{color:var(--muted);font-size:.8rem;margin-block:.65rem 1rem}
"""
_KELLY_STYLE_CLOSE = """\
#kelly .kelly-stats .kelly-meta{max-inline-size:13rem;white-space:normal}
#kelly .kelly-scroll:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
</style>"""
# Preserve the exact stylesheet used by previously verified display manifests.
_KELLY_STYLE_V1 = _KELLY_LEGACY_STYLE_OPEN + """\
#kelly details{border-block-start:1px solid var(--rule)}
#kelly summary{cursor:pointer;min-block-size:44px;padding:.65rem .3rem;font-size:.88rem;
  font-weight:650;overflow-wrap:anywhere}
#kelly .kelly-meta{font-size:.8rem;padding:.3rem .5rem .8rem;overflow-wrap:anywhere}
#kelly .kelly-meta p{margin-block:.25rem}
#kelly .kelly-stats tbody th{color:inherit;font-weight:400;vertical-align:top}
#kelly .kelly-stats tbody td{vertical-align:top}
""" + _KELLY_STYLE_CLOSE
_KELLY_STYLE_V2 = _KELLY_LEGACY_STYLE_OPEN + """\
#kelly .kelly-stats tbody th{color:inherit;font:inherit;padding:0}
#kelly .kelly-class summary{cursor:pointer;min-block-size:43px;padding:.65rem .8rem;
  align-content:center;list-style:none;overflow-wrap:anywhere;position:relative}
#kelly .kelly-class summary::-webkit-details-marker{display:none}
#kelly .kelly-class summary::before{content:"";position:absolute;
  inset-inline-start:.25rem;inset-block-start:50%;transform:translateY(-50%);
  border-block:.22em solid transparent;border-inline-start:.32em solid currentColor}
#kelly .kelly-class[open] summary::before{transform:translateY(-50%) rotate(90deg)}
#kelly .kelly-class summary:focus-visible{outline-offset:-2px}
#kelly .kelly-meta{font-size:.8rem;padding:.3rem .8rem .8rem;overflow-wrap:anywhere}
#kelly .kelly-meta p{margin-block:.25rem}
""" + _KELLY_STYLE_CLOSE
_KELLY_STYLE_V3 = _KELLY_STYLE_OPEN + """\
#kelly .kelly-note{color:var(--muted);font-size:.8rem;margin-block:.65rem 1rem}
#kelly .kelly-group-row > th{color:inherit;font:inherit;padding:0}
#kelly .kelly-group-row > :is(th,td){vertical-align:middle}
#kelly .kelly-class summary{cursor:pointer;min-block-size:43px;padding:.65rem .8rem
  .65rem 1.5rem;display:flex;align-items:center;list-style:none;position:relative}
#kelly .kelly-class summary::-webkit-details-marker{display:none}
#kelly .kelly-class summary::before{content:"";position:absolute;
  inset-inline-start:.7rem;inset-block-start:50%;transform:translateY(-50%);
  border-block:.22em solid transparent;border-inline-start:.32em solid currentColor}
#kelly .kelly-class[open] summary::before{transform:translateY(-50%) rotate(90deg)}
#kelly :is(.kelly-class summary,.kelly-scroll):focus-visible{
  outline:2px solid #285e4e;outline-offset:-2px}
#kelly .kelly-order-row{display:none}
#kelly tbody:has(> .kelly-group-row details[open]) > .kelly-order-row{display:table-row}
#kelly .kelly-group-row:has(details[open]) > :is(th,td){
  border-block-end-color:var(--rule)}
#kelly .kelly-order-row > td{padding:0;text-align:start;white-space:normal;
  background:#f3f2e9}
#kelly .kelly-stats > tbody:last-child > .kelly-order-row > td{border-block-end:0}
#kelly .kelly-order-detail{max-inline-size:calc(100vw - 2rem);
  margin:.6rem 0 .7rem 1.45rem;padding:.05rem .85rem .05rem .75rem;
  border-inline-start:2px solid #9daca0;overflow-wrap:anywhere}
#kelly .kelly-order-detail p{margin:0}
#kelly .kelly-detail-label{font-size:.75rem;font-weight:600;color:var(--muted)}
#kelly .kelly-order-asset,#kelly .kelly-order-facts{display:flex;
  align-items:baseline;flex-wrap:wrap}
#kelly .kelly-order-asset{gap:.7rem;padding-block:.12rem}
#kelly .kelly-order-asset strong{font-size:.9rem}
#kelly :is(.kelly-order-status,.kelly-order-facts,.kelly-order-empty){
  font-size:.8rem;color:var(--muted)}
#kelly .kelly-order-facts{gap:.12rem 0}
#kelly .kelly-order-facts span:not(:last-child)::after{content:"·";padding:0 .5rem}
#kelly .kelly-order-empty{display:flex;gap:.65rem}
@media(max-width:600px){#kelly .kelly-order-detail{
  max-inline-size:calc(100vw - 60px);margin-inline-start:1.25rem}}
</style>"""
KELLY_TABLE_STYLES = {
    1: _KELLY_STYLE_V1, 2: _KELLY_STYLE_V2,
    3: _KELLY_STYLE_V3, 4: _KELLY_STYLE_V3, 5: _KELLY_STYLE_V3,
    6: _KELLY_STYLE_V3, 7: _KELLY_STYLE_V3,
}
KELLY_COLUMNS = (
    "资产大类", "确认轮次", "有效收益", "胜率", "平均收益率", "盈亏比", "Kelly",
)
KELLY_NOTE = (
    '确认轮次含零收益；有效收益须有正且已知的收益基数。'
    '盈亏比为正收益率均值与负收益率绝对值均值之比；Kelly 仅用有效且非零收益。'
    '单边或无样本显示 —。部分平仓及费用未确认轮次不计入统计。'
)

GROSS_KELLY_NOTE = KELLY_NOTE.replace(
    "部分平仓及费用未确认轮次不计入统计。",
    "平多轮次按费前成交金额统计；部分平仓不计入。其他样本须确认费用。",
)

KELLY_COLUMNS_V5 = tuple(
    "有效收益率样本数" if column == "有效收益" else column for column in KELLY_COLUMNS
)
SAMPLE_KELLY_NOTE = GROSS_KELLY_NOTE.replace("有效收益", "有效收益率样本数")
UNIVERSAL_KELLY_NOTE = (
    "确认轮次含零收益。手工模拟按已报胜负计入胜率，并采用已报或可核算的收益率。"
    "盈亏比为正收益率均值与负收益率绝对值均值之比；Kelly 仅用有效且非零收益。"
    "单边或无样本显示 —。平多自动轮次按费前成交金额统计；部分平仓不计入。"
    "其他自动样本须确认费用。"
)


def _kelly_matches(kelly, report_day, revision):
    return (
        kelly is not None
        and kelly.get("date") == report_day
        and kelly.get("revision") == revision
    )


def _kelly_trades(kelly):
    trades = {}
    for row in kelly["trades"]:
        trades.setdefault(row["group"], []).append(row)
    return trades


def _kelly_trade(row, *, order_detail=False):
    title = f'{row["name"]}（{row["code"]}）'
    unit = {"stock": "股", "etf": "股", "future": "手"}.get(row["product"], "")
    quantity = row["quantity"]
    if row["product"] == "crypto" and not row.get("legacy_unit"):
        unit = _crypto_unit(row["code"], row["currency"])
        if (number := holding_number(quantity)) is not None:
            quantity = _quantity_text(number)
    price = row["price"]
    if row["currency"] == "CNY":
        price = "¥" + price
    else:
        price += " " + row["currency"]
    if order_detail:
        return (
            f'<p class="kelly-order-asset"><strong>{escape(title)}</strong>'
            '<span class="kelly-order-status">未结算</span></p>'
            f'<p class="kelly-order-facts"><span>{PAPER_STATES[row["state"]]}</span>'
            f'<span>{quantity} {unit}</span><span>均价 {escape(price)}</span>'
            f'<span>来源 {escape(row["date"])} {escape(row["revision"])}</span></p>'
        )
    return (
        f'<p><strong>{escape(title)}</strong> · 未结算<br>'
        f'{PAPER_STATES[row["state"]]} · {quantity} {unit} · '
        f'{escape(price)}<br>'
        f'{escape(row["date"])} {escape(row["revision"])}</p>'
    )


def render_legacy_kelly(kelly, report_day, revision):
    """Reproduce prior display manifests for digest verification only."""
    if not _kelly_matches(kelly, report_day, revision):
        return LEGACY_KELLY_PLACEHOLDER
    trades = _kelly_trades(kelly)
    count = kelly["complete_samples"]
    complete = str(count) if count is not None else "—"
    parts = [
        "<div><dt>模拟盘</dt><dd>",
        f'<p class="positions-note">完整样本：{complete} · 胜率：— · Kelly：—</p>',
    ]
    for group in kelly["groups"]:
        parts.append(f'<details class="kelly-class"><summary>{escape(group)}</summary>')
        parts.extend(_kelly_trade(row) for row in trades.get(group, []))
        if group not in trades:
            parts.append('<p class="positions-note">—</p>')
        parts.append("</details>")
    return "\n".join([*parts, "</dd></div>"])


def _kelly_held_exit_detail(cohorts, *, modern=False, aggregate_samples=()):
    parts = []
    for cohort in cohorts:
        if cohort.get("basis") == "gross":
            label = "费前平多"
        elif any(
            _crypto_kelly_trade(trade) or trade.get("direction") == "short"
            for trade in cohort["trades"]
        ):
            label = "已结算"
        else:
            label = "已结算平多"
        parts.append(
            '<p class="kelly-detail-label">纪律 '
            f'{escape(cohort["discipline"])} · {label}</p>'
        )
        columns = KELLY_COLUMNS_V5 if modern else KELLY_COLUMNS
        stats = " · ".join(
            f"{column} {value}"
            for column, value in zip(columns[1:], cohort["metrics"], strict=True)
        )
        same_scope = (
            modern and len(cohorts) == 1 and bool(aggregate_samples)
            and len(cohort.get("sample_ids", [])) == len(aggregate_samples)
            and set(cohort["sample_ids"]) == set(aggregate_samples)
        )
        if not same_scope:
            parts.append(f'<p class="kelly-order-facts">{escape(stats)}</p>')
        for trade in cohort["trades"]:
            pnl = trade.get("gross_pnl", trade.get("net_pnl"))
            result = holding_number(pnl)
            if result is None:
                continue
            outcome = "持平" if result == 0 else "盈利" if result > 0 else "亏损"
            detail = (
                f'{trade["code"]} · {outcome} {pnl} {trade["currency"]}'
                f' · 平仓 {trade["closed_at"]}'
                f' · 来源 {trade["date"]} {trade["revision"]}'
            )
            if modern:
                title = trade["code"]
                if trade.get("name"):
                    title = f'{trade["name"]}（{title}）'
                facts = [title]
                quantity = holding_number(trade.get("quantity"))
                if quantity is not None and quantity > 0:
                    if _crypto_kelly_trade(trade):
                        unit = _crypto_unit(trade["code"], trade["currency"])
                        facts.append(f"{_quantity_text(quantity)} {unit}")
                    else:
                        facts.append(f"{quantity:f} 股")
                for field, caption in (("buy_average", "买入均价"),
                                       ("sell_average", "卖出均价")):
                    number = holding_number(trade.get(field))
                    if number is not None and number > 0:
                        currency = trade["currency"]
                        price = (
                            _usdt_amount_text(number) if currency == "USDT"
                            else f"{number:.2f}"
                        )
                        facts.append(f"{caption} {price} {currency}")
                if trade.get("opened_at"):
                    facts.append(f"开仓日期 {trade['opened_at']}")
                else:
                    facts.append(f"来源 {trade['date']} {trade['revision']}")
                facts.append(f"平仓日期 {trade['closed_at']}")
                basis = "费前" if "gross_pnl" in trade else "已结算"
                amount = (
                    _usdt_amount_text(abs(result))
                    if trade["currency"] == "USDT" else f"{abs(result):.2f}"
                )
                facts.append(f"{basis}{outcome} {amount} {trade['currency']}")
                if trade.get("return"):
                    facts.append(f"收益率 {trade['return']}")
                detail = " · ".join(facts)
            parts.append(f'<p class="kelly-order-facts">{escape(detail)}</p>')
    return "".join(parts)


def _crypto_kelly_trade(trade):
    return trade.get("product") == "crypto" or trade.get("currency") == "USDT"


def _kelly_manual_rows(rows):
    parts = []
    for row in rows:
        code = row.get("code")
        if isinstance(code, str) and _MANUAL_CODE.fullmatch(code):
            words = [f"手工模拟 · 纪律 {row['discipline']}", code, *_settled_words(row)]
            if outcome := _OUTCOMES.get(row.get("outcome")):
                words.append(outcome)
            detail = escape(" · ".join(words))
            parts.append(f'<p class="kelly-order-facts">{detail}</p>')
    return "".join(parts)


def _kelly_manual_cohort_detail(cohorts, *, modern=True, aggregate_samples=()):
    parts = []
    columns = KELLY_COLUMNS_V5 if modern else KELLY_COLUMNS
    for cohort in cohorts:
        parts.append(
            f'<p class="kelly-detail-label">纪律 {escape(cohort["discipline"])}'
            ' · 手工模拟</p>'
        )
        same_scope = (
            modern and len(cohorts) == 1 and bool(aggregate_samples)
            and len(cohort.get("sample_ids", [])) == len(aggregate_samples)
            and set(cohort["sample_ids"]) == set(aggregate_samples)
        )
        if not same_scope:
            stats = " · ".join(
                f"{column} {value}"
                for column, value in zip(columns[1:], cohort["metrics"], strict=True)
            )
            parts.append(f'<p class="kelly-order-facts">{escape(stats)}</p>')
        parts.append(_kelly_manual_rows(cohort.get("trades", ())))
    return "".join(parts)


def _kelly_group_rows(
    index, group, metrics, trades, cohorts, *, modern=False, aggregate_samples=(),
    manual=(), manual_cohorts=(),
):
    detail = "".join(_kelly_trade(row, order_detail=True) for row in trades)
    detail += _kelly_held_exit_detail(
        cohorts, modern=modern, aggregate_samples=aggregate_samples,
    )
    if manual_cohorts:
        detail += _kelly_manual_cohort_detail(
            manual_cohorts, modern=modern, aggregate_samples=aggregate_samples,
        )
    elif manual:
        detail += _kelly_manual_rows(manual)
    label = '<p class="kelly-detail-label">模拟单明细</p>'
    if not detail:
        label = (
            '<p class="kelly-order-empty"><span class="kelly-detail-label">'
            '模拟单明细</span><span>—</span></p>'
        )
    return (
        f'<tbody><tr class="kelly-group-row"><th scope="row" id="kelly-group-{index}">'
        f'<details class="kelly-class"><summary aria-controls="kelly-orders-{index}">'
        f'{escape(group)}</summary></details></th>{metrics}</tr>'
        f'<tr class="kelly-order-row" id="kelly-orders-{index}">'
        f'<td colspan="7" headers="kelly-group-{index}">'
        f'<div class="kelly-order-detail">{label}{detail}</div></td></tr></tbody>'
    )


def render_kelly(kelly, report_day, revision, *, table_version=5):
    if not _kelly_matches(kelly, report_day, revision):
        return KELLY_PLACEHOLDER
    label = f"模拟盘 · 日报 {report_day} {revision}"
    board_date, board_version = kelly.get("board_date"), kelly.get("board_version")
    board = " ".join(dict.fromkeys(filter(None, (board_date, board_version))))
    if board:
        label += f" · 母榜 {board}"
    if table_version >= 3 and (rule := kelly.get("held_exit_discipline")):
        label += f" · 平多统计纪律 {rule}"
    trades = _kelly_trades(kelly)
    parts = [
        KELLY_TABLE_STYLES[table_version],
        f'<p class="kelly-label">{escape(label)}</p>',
        '<div class="kelly-scroll" tabindex="0" role="region" '
        'aria-label="资产大类统计，可横向滚动"><table class="kelly-stats"><thead><tr>',
        "".join(f'<th scope="col">{column}</th>' for column in (
            KELLY_COLUMNS_V5 if table_version >= 5 else KELLY_COLUMNS
        )),
        "</tr></thead>",
    ]
    if table_version < 3:
        parts.append("<tbody>")
    manual, manual_cohorts = {}, {}
    if table_version >= 7 and "manual_cohort_details" in kelly:
        manual_cohorts = kelly["manual_cohort_details"]
    elif table_version >= 6:
        manual = kelly.get("manual_details", {})
    for index, group in enumerate(kelly["groups"], start=1):
        values = kelly.get("metrics", {}).get(group, ("—",) * 6)
        metrics = "".join(f"<td>{escape(str(value))}</td>" for value in values)
        orders = trades.get(group, [])
        if table_version >= 3:
            cohorts = kelly.get("held_exit_cohorts", {}).get(group, [])
            parts.append(_kelly_group_rows(
                index, group, metrics, orders, cohorts, modern=table_version >= 5,
                aggregate_samples=kelly.get("aggregate_samples", {}).get(group, ()),
                manual=manual.get(group, ()),
                manual_cohorts=manual_cohorts.get(group, ()),
            ))
            continue
        details = "".join(_kelly_trade(row) for row in orders)
        parts.extend((
            f'<tr><th scope="row"><details class="kelly-class">'
            f'<summary>{escape(group)}</summary><div class="kelly-meta">',
            details or "<p>—</p>",
            "</div></details></th>",
            metrics,
            "</tr>",
        ))
    if table_version < 3:
        parts.append("</tbody>")
    note = KELLY_NOTE
    if table_version >= 4:
        note = GROSS_KELLY_NOTE
    if table_version >= 5:
        note = SAMPLE_KELLY_NOTE
    if manual or any(manual_cohorts.get(group) for group in kelly["groups"]):
        note = UNIVERSAL_KELLY_NOTE
    parts.append(f'</table></div><p class="kelly-note">{note}</p>')
    return "".join(parts)


def reason_label(reason):
    return PAPER_REASONS.get(reason) if isinstance(reason, str) else None


def pending_exit_reason(reason, *, approval=False):
    if approval or reason == "exit_reading_missing":
        return reason_label(reason)
    if reason == "exit_market_calendar_unverified":
        return "缺市场日历"
    return None


def render_exits(rows, *, modern=True):
    states = {
        "due": "待平多", "pending": "退出待核", "active": "已受理",
        "partial": "部分成交", "filled": "已成交", "cancelled": "已取消",
        "unknown": "委托待核", "rejected": "委托被拒", "skipped": "已跳过",
    }
    if not isinstance(rows, list):
        return ""
    displayed = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        code, state = row.get("code"), row.get("state")
        if (
            not isinstance(code, str) or not PAPER_CODE.fullmatch(code)
            or not isinstance(state, str) or state not in states
            or (state == "skipped" and row.get("product") != "crypto")
        ):
            continue
        crypto = row.get("product") == "crypto"
        trim = row.get("exit_kind") == "trim-third"
        short = crypto and (
            row.get("action") == "exit-short" or row.get("direction") == "short"
        )
        labels = row.get("labels")
        allowed_reasons = ("右侧结束", "危险信号", FLAT_REASON, "当期个股温度为平")
        if crypto:
            allowed_reasons += (
                "左侧结束",
                "反抽警报",
                "开香槟",
                "上天台",
                "当期温度为平",
                "当期温度离开右侧",
                "当期温度离开左侧",
            )
        else:
            allowed_reasons += ("开香槟",)
        reasons = (
            [tag for tag in allowed_reasons if tag in labels]
            if isinstance(labels, list)
            else []
        )
        try:
            closed_at = date.fromisoformat(row.get("closed_at"))
        except (TypeError, ValueError):
            closed_at = None
        closed = (
            modern and state == "filled" and not trim and closed_at is not None
            and closed_at.isoformat() == row.get("closed_at")
            and (holding_number(row.get("filled")) or 0) > 0
            and holding_number(row.get("remaining")) == 0
        )
        label = "已平仓" if closed else states[state]
        if (crypto or trim) and state == "due":
            label = "待止盈 1/3" if trim else "待平空" if short else "待平多"
        elif trim and state == "filled":
            label = "已止盈 1/3"
        elif (
            crypto
            and state == "skipped"
            and row.get("reason") == "exit_trim_below_minimum_size"
        ):
            label = "已跳过（碎单保护）"
        details = [code, label, "、".join(reasons)]
        if reason := pending_exit_reason(row.get("reason")):
            details.append(reason)
        quantities = (("sellable", "可卖"), ("filled", "已成交"), ("remaining", "剩余"))
        if state == "due" and (crypto or trim):
            inventory = (
                "sellable" if row.get("sellable") is not None else "position_quantity"
            )
            quantities = (("quantity", "计划"), (inventory, "在仓"))
        elif state == "due" and row.get("sellable") is None:
            quantities = (("quantity", "归属"),)
            details.append("可卖待核")
        if closed:
            quantities = (
                ("filled", "买入" if short else "卖出"),
                ("remaining", "剩余"),
            )
        if state == "filled" and trim:
            quantities = (("filled", "已成交"),)
        unit = _crypto_unit(code, row.get("currency")) if crypto else "股"
        for field, caption in quantities:
            number = holding_number(row.get(field))
            if number is not None and number >= 0 and (crypto or number == int(number)):
                details.append(f"{caption} {_quantity_text(number)} {unit}")
        if trim and state == "filled":
            position = holding_number(row.get("position_quantity"))
            filled = holding_number(row.get("filled"))
            if position is not None and filled is not None and 0 <= filled < position:
                details.append(f"在仓 {_quantity_text(position - filled)} {unit}")
        if closed:
            details.append(f"平仓日期 {closed_at.isoformat()}")
        if state == "filled" and not trim:
            net = holding_number(row.get("net_pnl"))
            currency = row.get("currency")
            if net is None or currency not in {"USD", "HKD", "CNY", "USDT"}:
                details.append("费用及净结果待结算")
            else:
                result = "盈利" if net > 0 else "亏损" if net < 0 else "持平"
                amount = _usdt_amount_text(net) if currency == "USDT" else f"{net:f}"
                details.append(f"已结算 {result} {amount} {currency}")
        summary = " · ".join(value for value in details if value)
        displayed.append(f"<li>{summary}</li>")
    if not displayed:
        return ""
    return '<ul class="paper-exits">' + "".join(displayed) + "</ul>"


def render_simulation(
    paper, report_day, report_revision, *, favorite_heat=None, modern=True,
    universal=True,
):
    if (
        not isinstance(report_revision, str)
        or not re.fullmatch(r"v[0-9]{2,}", report_revision)
        or not isinstance(paper, dict)
        or paper.get("schema") != "trend-v3-paper-entry.v1"
        or paper.get("date") != report_day.isoformat()
        or paper.get("report_version") != report_revision
        or not isinstance(paper.get("results"), list)
        or not isinstance(paper.get("skipped"), list)
    ):
        return PAPER_PLACEHOLDER
    if "holdings" in paper:
        pending = (
            '<p class="positions-note">持仓证据待核</p>'
            if paper.get("manual_status") == "unavailable" else ""
        )
        missed = dict.fromkeys(
            code for row in paper["skipped"]
            if isinstance(row, dict) and row.get("reason") == "planned_after_close"
            and isinstance(code := row.get("code"), str) and PAPER_CODE.fullmatch(code)
        )
        missed_note = (
            '<p class="positions-note">已错过本次开盘：'
            + "、".join(escape(code) for code in missed) + "</p>"
            if missed else ""
        )
        return pending + render_holdings(
            paper["holdings"], report_day, report_revision, favorite_heat=favorite_heat,
            universal=universal,
        ) + render_exits(paper.get("held_exits"), modern=modern) + render_manual_fills(
            paper.get("manual_fills", ()), universal=universal,
        ) + missed_note
    rows = []
    for record in paper["results"] + paper["skipped"]:
        if not isinstance(record, dict):
            continue
        code = record.get("code")
        if code is not None and (
            not isinstance(code, str) or not PAPER_CODE.fullmatch(code)
        ):
            continue
        state_code, reason_code = record.get("state"), record.get("reason")
        state = (
            PAPER_STATES.get(state_code, "已跳过")
            if isinstance(state_code, str)
            else "已跳过"
        )
        reason = reason_label(reason_code)
        if not reason and state == "已跳过":
            reason = "开仓条件待核或不符"
        if state_code == "active" and (quantity_decimal(record.get("filled")) or 0) > 0:
            state = "部分成交"
        if code is None and not reason:
            continue
        parts = ([escape(code)] if code is not None else []) + [state]
        if reason:
            parts.append(reason)
        for field, label in (("filled", "已成交"), ("remaining", "剩余")):
            amount = quantity_decimal(record.get(field))
            if amount is not None and amount >= 0:
                parts.append(f"{label} {format_quantity(amount)}")
        if isinstance(state_code, str) and state_code in (
            "active",
            "unknown",
            "rejected",
            "cancelled",
            "filled",
        ):
            active = record.get("active")
            activity = (
                "有活动委托"
                if active is True
                else "无活动委托"
                if active is False
                else "活动委托待核"
            )
            parts.append(activity)
        direction = {"long": "做多", "short": "开空"}.get(str(record.get("direction")))
        if direction:
            parts.append(direction)
        quantity = quantity_decimal(record.get("quantity"))
        if quantity is not None and quantity > 0:
            parts.append(f"申请数量 {format_quantity(quantity)}")
        approved = quantity_decimal(record.get("approved"))
        if approved is not None and approved >= 0:
            parts.append(f"批准数量 {format_quantity(approved)}")
        ordinal = record.get("record")
        if type(ordinal) is int and ordinal > 0:
            parts.append(f"记录 {ordinal}")
        version = record.get("report_version")
        if isinstance(version, str) and re.fullmatch(r"v[0-9]{2,}", version):
            parts.append("日报 " + version)
        session_date = record.get("session_date")
        if isinstance(session_date, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}", session_date
        ):
            parts.append("交易日 " + session_date)
        rows.append("<li>" + " · ".join(parts) + "</li>")
    note = "模拟开仓记录" if rows else "本期无可确认的模拟开仓记录"
    section = f'        <p class="positions-note">{note}</p>'
    if rows:
        return section + '\n        <ul role="list">' + "".join(rows) + "</ul>"
    return section


def instrument_code(row):
    symbol = row["contract"]
    return f"{row['market']}.{symbol}" if row.get("market") else symbol


def _settled_words(row):
    words = []
    if product := _PRODUCT_LABELS.get(row.get("product")):
        words.append(product)
    if direction := {"long": "做多", "short": "做空"}.get(row.get("direction")):
        words.append(direction)
    amount = holding_number(row.get("pnl", row.get("net_pnl")))
    currency = row.get("currency")
    if (
        amount is not None
        and isinstance(currency, str)
        and CURRENCY.fullmatch(currency)
    ):
        words.append(f"已结盈亏 {amount:+,.2f} {currency}")
    rate = holding_number(row.get("return", row.get("return_rate")))
    if rate is None and amount is not None:
        base = holding_number(row.get("return_base"))
        if base is not None and base > 0:
            rate = amount / base
    if rate is not None:
        words.append(f"收益率 {rate:.2%}")
    if row.get("trade_day") and "remaining" in row:
        words.append(f"交易日 {row['trade_day']}")
    return words


def render_manual_fills(fills, *, universal=True):
    rows = []
    for fill in fills:
        if "contract" not in fill:
            continue
        code = instrument_code(fill)
        pattern = _MANUAL_CODE if universal else PAPER_CODE
        if not pattern.fullmatch(code):
            continue
        try:
            trade_day = date.fromisoformat(fill.get("trade_day", "")).isoformat()
        except (TypeError, ValueError):
            continue
        words = [f"交易日 {trade_day}", code]
        if universal and fill.get("action") == "closed_round":
            words.extend(_settled_words(fill))
        else:
            opening = fill.get("action") in ("open", "add")
            direction = {
                "long": "做多" if opening else "平多",
                "short": "开空" if opening else "平空",
            }.get(fill.get("direction"))
            qty = fill.get("quantity")
            if not universal and type(qty) is not int:
                continue
            quantity = holding_number(qty)
            if direction is None or quantity is None or quantity <= 0:
                continue
            unit = fill.get("unit", "手") if universal else "手"
            words.extend((direction, f"已成交 {_quantity_text(quantity)} {unit}"))
        if fill.get("overlap_pending") is True:
            words.append("待核")
        if result := _OUTCOMES.get(fill.get("outcome")):
            words.append(result)
        if universal and fill.get("action") == "closed_round":
            words.extend(fill[key] for key in ("group", "discipline") if fill.get(key))
        if fill.get("backfill_at"):
            words.append("补录 " + fill["backfill_at"])
        rows.append("<li>" + escape(" · ".join(words)) + "</li>")
    if not rows:
        return ""
    return (
        '<details class="manual-fills"><summary>模拟单明细</summary><ul>'
        + "".join(rows) + "</ul></details>"
    )


HOLDINGS_STYLE = """<style>
#simulation .holdings{overflow:hidden;
border:1px solid #dcded4;
border-radius:9px;
margin:14px 0;
background:#fffefa}
#simulation .holdings h3{margin:0;
padding:7px 16px;
background:#ebeee5;
color:#354433;
font-size:17px}
#simulation .holdings table{width:100%;
border-collapse:collapse;
table-layout:fixed}
#simulation .holdings th,
#simulation .holdings td{text-align:right;
padding:6px 12px;
font-variant-numeric:tabular-nums;
white-space:nowrap}
#simulation .holdings th{font-size:13px;
color:#565e54;
font-weight:500;
border-bottom:1px solid #e7e8df}
#simulation .holdings td{font-size:16px}
#simulation .holdings tbody tr+tr{border-top:1px solid #eeeee7}
#simulation .holdings th:first-child,
#simulation .holdings td:first-child{text-align:left;
white-space:normal;
overflow-wrap:anywhere}
#simulation .holdings .profit{color:#a54030}
#simulation .holdings .loss{color:#25694e}
@media(max-width:550px){#simulation .holdings th,
#simulation .holdings td{padding:7px 4px;
font-size:clamp(10px,3vw,14px)}
#simulation .holdings th:first-child{width:17%}
#simulation .holdings th:nth-child(2){width:23%}
#simulation .holdings th:nth-child(3){width:32%}
#simulation .holdings th:last-child{width:28%}}
</style>"""


def quantity_decimal(value):
    """Parse quantities shared with the standalone renderer pinned to this release."""
    if type(value) is int:
        value = Decimal(value)
    elif isinstance(value, str) and _QUANTITY_PATTERN.fullmatch(value):
        value = Decimal(value)
    if isinstance(value, Decimal) and value.is_finite() and (
        not value or abs(value.adjusted()) <= 18
    ):
        return value
    return None


def format_quantity(value):
    if not value:
        return "0"
    fixed = format(value, "f")
    return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed


def holding_number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() and abs(result) < Decimal("1e18") else None
    except InvalidOperation:
        return None


def _quantity_text(amount):
    return format(amount, "f").rstrip("0") if amount % 1 else str(int(amount))


def _crypto_unit(code, currency):
    symbol = code.split(".")[-1]
    if currency == "USDT" and len(symbol) > 4:
        return symbol.removesuffix("USDT")
    return symbol


def _usdt_amount_text(amount):
    with localcontext(prec=64):
        whole, fractional = f"{amount:.8f}".split(".")
    return whole + "." + fractional.rstrip("0").ljust(2, "0")


def _money_text(amount, currency):
    if prefix := _MONEY_PREFIX.get(currency):
        return prefix + f"{amount:,.2f}"
    return f"{amount:,.2f} {currency}"


def render_holdings(
    holdings, report_day, revision, *, favorite_heat=None, universal=True,
):
    if (
        not isinstance(holdings, dict)
        or holdings.get("schema") != "trend-v3-paper-holdings.v1"
        or holdings.get("date") != report_day.isoformat()
        or holdings.get("report_version") != revision
        or not isinstance(holdings.get("positions"), list)
    ):
        return '<p class="positions-note">持仓证据待核</p>'
    names = {
        "CRYPTO": "加密货币",
        "US": "美股",
        "HK": "港股",
        "CN": "A股",
        "JP": "日股",
        "SG": "新加坡股票",
        "AU": "澳股",
        "CA": "加拿大股票",
        "MY": "马股",
    }
    groups = {}
    for row in holdings["positions"]:
        if not isinstance(row, dict):
            continue
        code, market, product = row.get("code"), row.get("market"), row.get("product")
        currency = row.get("currency")
        is_manual = row.get("source") == "manual"
        pattern = _MANUAL_CODE if universal and is_manual else PAPER_CODE
        products = PRODUCTS if universal else {"stock", "etf", "future", "crypto"}
        if (
            not isinstance(code, str)
            or not pattern.fullmatch(code)
            or not isinstance(market, str)
            or (market not in names and not (universal and MARKET.fullmatch(market)))
            or product not in products
            or not isinstance(currency, str)
            or (
                currency not in _MONEY_PREFIX
                and not (product == "crypto" and currency == "USDT")
                and not (universal and CURRENCY.fullmatch(currency))
            )
        ):
            continue
        qty = holding_number(row.get("quantity"))
        if qty == 0:
            continue
        average, pnl = (
            holding_number(row.get("average_entry")),
            holding_number(row.get("unrealized_pnl")),
        )
        if product == "crypto":
            unit = _crypto_unit(code, currency)
        elif product == "future":
            unit = "手" if is_manual else "张"
        else:
            unit = "股"
        if universal and is_manual and isinstance(row.get("unit"), str) and row["unit"]:
            unit = row["unit"]
        quantity = "—" if qty is None else _quantity_text(qty)
        quantity = quantity.replace("-", "−") + (" " + unit if qty is not None else "")
        price = (
            "—" if average is None or average < 0 else _money_text(average, currency)
        )
        profit = (
            "—"
            if pnl is None
            else ("+" if pnl > 0 else "−" if pnl < 0 else "")
            + _money_text(abs(pnl), currency)
        )
        tone = (
            "profit"
            if pnl is not None and pnl > 0
            else "loss"
            if pnl is not None and pnl < 0
            else ""
        )
        label = names.get(market, market)
        if product == "future":
            label = {"HK": "香港期货", "US": "美国期货", "JP": "日本期货"}.get(
                market, label + "期货"
            )
        if product == "perpetual":
            label = "永续合约"
        elif product == "option":
            label = (label if market in names else "") + "期权"
        elif product == "other":
            label = "其他模拟持仓"
        symbol = escape(
            code.removeprefix(market + ".")
            if universal and is_manual
            else code.split(".", 1)[-1]
        )
        if row.get("source") == "manual":
            direction = {"long": "做多", "short": "开空"}.get(row.get("direction"))
            try:
                opened = date.fromisoformat(row.get("trade_day", "")).isoformat()
            except (TypeError, ValueError):
                opened = None
            if direction and opened:
                detail = f"{direction} · 交易日 {opened}"
                if row.get("stale") is True:
                    detail += " · 待核"
                try:
                    backfill = datetime.fromisoformat(row.get("backfill_at") or "")
                except (TypeError, ValueError):
                    backfill = None
                if backfill is not None and backfill.utcoffset() is not None:
                    detail += f" · 补录 {backfill.isoformat()}"
                symbol += "<br><small>" + escape(detail) + "</small>"
        if favorite_heat is not None and qty is not None:
            from trend_v3.favorite_heat import HEAT_LABELS, display_values

            readings = display_values(row, favorite_heat, holding=True)
            if readings is None:
                readings = ("待核", "待核")
            text = " · ".join(
                f"{label} {value}"
                for label, value in zip(HEAT_LABELS, readings, strict=True)
            )
            symbol += "<br><small>" + escape(text) + "</small>"
        groups.setdefault(label, []).append(
            "<tr><td>"
            + symbol
            + "</td><td>"
            + escape(quantity)
            + "</td><td>"
            + escape(price)
            + '</td><td class="'
            + tone
            + '">'
            + escape(profit)
            + "</td></tr>"
        )
    sections = []
    order = [
        "加密货币",
        "美股",
        "港股",
        "A股",
        "日股",
        "新加坡股票",
        "澳股",
        "加拿大股票",
        "马股",
        "美国期货",
        "香港期货",
        "日本期货",
    ]
    for label in sorted(
        groups, key=lambda name: order.index(name) if name in order else len(order)
    ):
        rows = groups[label]
        sections.append(
            '<div class="holdings"><h3>'
            + escape(label)
            + "</h3><table><thead><tr>"
            + "".join(
                '<th scope="col">' + title + "</th>"
                for title in ("标的", "持仓数量", "开仓均价", "持仓盈亏")
            )
            + "</tr></thead><tbody>"
            + "".join(rows)
            + "</tbody></table></div>"
        )
    return (
        HOLDINGS_STYLE + "".join(sections)
        if sections
        else '<p class="positions-note">'
        + (
            "已核实的 V3 头寸已归零；其他市场待核"
            if holdings.get("verified_flat") is True
            else "持仓证据待核"
        )
        + "</p>"
    )
