# 项目目标

现状统计 2026-12-14 至 2026-12-29 的日报日，2026-12-29 从生产模拟盘记录只读量出。

## 项目目标（最多 5 个，不为凑数补目标）

### 达标的标的，当天都能收到可以点同意的卡片

- 指标：确认达标且还没持仓的标的中，当天发出执行卡片的比例。只看卡片是否发出，不区分上面是同意还是撤回按钮。
- 现状：28 只里出了 17 只，61%。没出的 11 只都遇到过行情或账户信息拿不到，其中 7 只收盘后才进计划。单看 12-29，4 只出了 4 只。另有 20 只到最后也没查清是否达标，2 只达标但早已持仓，都不算在 28 只里。
- 目标：100%。
- 不能变差：没有授权的委托和重复的委托都是 0。
- 测量方法：文末命令的 `card`、`unknown` 和 `held` 三行。只算交易日，周末由命令剔除，节假日要人工核对。

### 点了同意，委托就发出去

- 指标：同意的开仓中，委托成功发出的比例，以及第一次点同意就发出的比例。
- 现状：10 次同意发出 8 笔，8 笔全部成交，第一次点同意就发出的也是 10 次里的 8 笔。没发出的 2 笔都在 12-15，一笔超出预算，一笔过了时限。12-28 和 12-29 是 7 次同意发出 7 笔。
- 目标：100%。
- 不能变差：没有授权的委托和重复的委托都是 0。
- 测量方法：`approve` 按逐项同意回复计数，没发出且已清除批准的回复也进分母。`first_approve` 按日报日和开仓项目统计第一轮。旧记录没有轮次时使用该项第一条同意回复。两行都按对应回复的发出记录计数。

### 不下没同意过的单，也不重复下单

- 指标：没有授权的委托数、没经重新批准就多发的委托数。
- 现状：两项都是 0。从有记录起共 10 笔委托，9 笔逐项同意过，1 笔是 12-03 按当时的常设授权平仓。现在平仓也要逐项同意。
- 目标：保持 0。
- 不能变差：上面两个目标的比例。
- 测量方法：文末命令的 `orders`（依次为逐项同意、常设授权、没有授权）和 `duplicate` 两行。这两行是从有记录起的累计，不随日期变化。

## 测量命令

在生产主机上运行，只读打开记录。复测时改两处 `BETWEEN` 里的日期。

```bash
R=~/.local/share/trend-animals/reports/_evidence/.paper-entry
sqlite3 "file:$R/state.sqlite3?mode=ro" "ATTACH 'file:$R/interactive.sqlite3?mode=ro' AS feishu" "$(cat <<'SQL'
WITH item AS (
  SELECT p.id plan, p.report_day day, 1 planned, j.value->>'item' item, j.value->>'code' raw,
         j.value->>'market' market, 'qualified' state, '' reason
  FROM plans p, json_each(p.body,'$.lines') j WHERE j.value->>'action' IS NULL
  UNION ALL
  SELECT p.id, p.report_day, 0, NULL, j.value->>'code', j.value->>'market',
         j.value->>'observation_state', j.value->>'reason'
  FROM plans p, json_each(p.body,'$.skipped') j WHERE j.value->>'code' IS NOT NULL
), named AS (
  SELECT *, ltrim(replace(replace(replace(replace(replace(replace(replace(replace(replace(raw,
    'CC.',''),'USDT',''),'SH.',''),'.SH',''),'SZ.',''),'.SZ',''),'HK.',''),'.HK',''),'US.',''),'0') code
  FROM item
  WHERE day BETWEEN '2026-12-14' AND '2026-12-29' AND market IN ('CN','HK','US','CRYPTO')
    AND (market='CRYPTO' OR strftime('%w',day) NOT IN ('0','6'))
), sent AS (
  SELECT c.plan_id plan, json_extract(k.value,'$[0]') item
  FROM feishu.feishu_interactive_cards c, json_each(c.item_keys_json) k
  WHERE c.window_stage='execution' AND c.status='sent'
), daily AS (
  SELECT day, market, code, max(state IS 'qualified') ok, max(reason='instrument_position') held,
    max(state IS 'unknown') unknown, max(state IS 'rejected' OR state IS 'withdrawn') settled,
    max(planned AND (plan,item) IN (SELECT plan, item FROM sent)) carded
  FROM named GROUP BY day, market, code
), agreed AS (
  SELECT i.day, i.item,
    row_number() OVER (
      PARTITION BY i.day, i.item
      ORDER BY julianday(r.body->>'at'), r.rowid
    ) reply_number,
    r.body->>'round' round,
    EXISTS (SELECT 1 FROM attempts t JOIN attempt_dispatches d USING (token)
      WHERE t.item=i.item AND d.event_id=r.event_id AND d.submitted_at IS NOT NULL) sent
  FROM replies r JOIN json_each(r.body,'$.items') j
  JOIN item i ON i.plan=r.plan AND i.item=j.value->>'item'
  WHERE r.body->>'decision'='approve'
    AND (j.value->>'approved_fraction' IS NOT NULL OR CAST(j.value->>'quantity' AS REAL)>0)
    AND i.day BETWEEN '2026-12-14' AND '2026-12-29'
), orders AS (
  SELECT EXISTS (SELECT 1 FROM approvals a WHERE a.plan=t.plan AND a.item=t.item AND a.quantity<>'0') approved,
    EXISTS (SELECT 1 FROM danger_authorizations g WHERE g.token=t.token) standing,
    t.number>1 AND NOT EXISTS (SELECT 1 FROM attempts b JOIN retries r ON r.token=b.token
      JOIN attempt_dispatches d ON d.token=t.token AND d.mode='retry' AND d.event_id=r.event_id
      WHERE b.economic_key=t.economic_key AND b.number=t.number-1) extra
  FROM attempts t
)
SELECT 'card', sum(ok AND carded), sum(ok), NULL FROM daily
UNION ALL SELECT 'unknown', sum(unknown AND NOT ok AND NOT held AND NOT settled), NULL, NULL FROM daily
UNION ALL SELECT 'held', sum(held AND NOT ok), NULL, NULL FROM daily
UNION ALL SELECT 'approve', sum(sent), count(*), NULL FROM agreed
UNION ALL SELECT 'first_approve', sum(sent), count(*), NULL FROM agreed
  WHERE reply_number=1 AND (round IS NULL OR round=0)
UNION ALL SELECT 'orders', sum(approved), sum(standing AND NOT approved), sum(NOT approved AND NOT standing) FROM orders
UNION ALL SELECT 'duplicate', sum(extra), NULL, NULL FROM orders;
SQL
)"
```
