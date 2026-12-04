---
name: trend-v3-manual-trade
description: 规划、登记、更正或补录用户已完成的趋势 V3 模拟期货成交，包括加减仓、清仓、补价格和最终结果。适用于手工记账和正式日报交付，不用于委托、实盘或交易建议。
---

# 手工模拟成交

用户只问如何登记时，列出拟记录值、缺项和日报效果。用户明确报告已成交并要求登记时，在已有私有台账写入权限的会话直接走下述入口。只问仍有歧义的成交日、合约（含到期月）、市场、方向、动作、数量和单位。用户只给日期时保留日期精度。未报价格、费用、信号、大类、纪律或结算事实留空。

使用选定发布版的服务源码。官方发行和隔离验收使用各自既有的运行环境；两个 worktree 中的正式录入都使用同一个主机私有目录 `~/.local/share/trend-animals/manual-paper/`。禁止通过更换 HOME 或创建工作树内台账绕开私有目录访问失败。只有隔离测试才使用合成 HOME。

## 绑定来源并登记

从当前 Codex 会话自己的 owner-controlled native rollout 核实用户本人这条可见的原始消息。使用实际会话 UUID、rollout 首条 session_meta 的绝对 cwd、该 response_item 的带时区时间及其单个用户文本的 UTF-8 SHA-256（不裁剪原文）。只读所需的当前会话记录；不要复制、制造或修改记录。代理消息、转述、工具输出和 Herdr 转发不作来源。如果当前会话读不到可信原件，先报告原因，不以虚构来源登记。按原文提取明确事实，输入的结构化数据是本次获授权的操作者转录。

```sh
PYTHONPATH="$service_dir/src" "$trend_python" -m trend_v3.manual_trade record < "$private_payload"
PYTHONPATH="$service_dir/src" "$trend_python" -m trend_v3.manual_trade status "$report_day"
```

私有 JSON 输入的 `source` 由 `session`、`cwd`、`at`、`text_sha256` 组成。每条原始消息绑定一次记账。按以下动作选其余字段。

- `open`、`add`、`close`、`close_all` 提供 `environment: SIMULATE`、`market`（如 CN）、大写带年月的 `contract`（如 EX2703）、`direction: long|short`、`unit: 手`、`trade_day: YYYY-MM-DD` 和本次正整数 `quantity`。精确时刻可用带时区的 `trade_at`。全平且只有一个明确回合时可省略数量。已知时可加 `round_id`、成交价 `price`、费用 `fees`、原信号 `signal`、大类 `group` 和纪律版本 `discipline`（如 v1）。
- 已有仓位继续开同方向时用 `add`。重复描述核对现有事件；保持相同请求字段重试。只有用户明确报告又一笔相同交易时才用 `distinct_fill: true`。不能确认是否与自动模拟成交重合时用 `overlap_pending: true`，等待明确来源后更正。
- `correct` 提供原成交的 `target_event` 和 `changes`，只补明确的数量、价格、费用、重合状态或原开仓归属。私有 `status` 可定位回合及原事件。旧事件及其录入时点仍可读回。
- 用户同一条消息报告全平并给出结果时，用一次 `close_all` 同时带上 `outcome: win|loss|flat` 或已报告的 `net_pnl`、`return_rate`。只有余量一次归零时才能一并登记结果。已平仓后再来补报时，用 `result` 加原 `round_id`。
- `net_pnl` 与 `return_rate` 的正负和零可证明自报胜负。收益率 10% 写字符串 `"0.10"`。已知时可补 `return_base` 或 `multiplier`。每项保留自己的未知状态。空头余仓用负数，单笔成交量仍为正数。

## 刷新和核对

先核对同一事件的私有 `status`。当天已经有正式日报且本会话能调用现有授权主机入口时，用已安装并核对发布 pin 的 `daily_host.py --manual-delivery`。这条路只处理当前台北报告日的展示和同步。使用受信回执的实际路径核对完整 HTML 的日期、合约、方向及本次成交量。首版尚未生成则保留待展示，正式首版读取同一台账。已有事件不重新提交；同步失败从同一回执和待交付状态重试。成功结果遵照日报交付约定呈现在完整 HTML，无需另发聊天回执。

晚报成交按实际录入时点进入当前和后续日报。只在获准修订历史后使用 [正式日报发布入口](../trend-v3-daily-report/SKILL.md#读取修订与同步)，为历史报告生成带补录时点的新修订。首版和已封存证据保持可回读。私有历史记录的一次性导入和核对见 [主机 SOP](../../../host/README.md#手工模拟成交台账)。
