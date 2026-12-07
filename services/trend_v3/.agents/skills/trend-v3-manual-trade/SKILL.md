---
name: trend-v3-manual-trade
description: 规划、登记、更正或补录用户已完成的 Trend V3 手工模拟成交，支持跨品种、已结回合、同条消息批量登记和补录。适用于手工记账和正式日报交付，不用于委托、实盘或交易建议。
---

# 手工模拟成交

使用选定发布版的服务源码。官方发行和隔离验收使用各自既有的运行环境；两个 worktree 中的正式录入都使用同一个主机私有目录 `~/.local/share/trend-animals/manual-paper/`。禁止通过更换 HOME 或创建工作树内台账绕开私有目录访问失败。只有隔离测试才使用合成 HOME。

## 先读报告上下文

在拟定录入内容、询问缺项或写入前，先读报告日的已核上下文。当前报告日按台北日期确定。核对历史报告时传入对应报告日。

```sh
PYTHONPATH="$service_dir/src" "$trend_python" -m trend_v3.manual_trade context "$report_day"
```

用户只问如何登记时，列出拟记录值、缺项和日报效果。用户明确报告已成交并要求登记时，在已有私有台账写入权限的会话按下述入口办理。把同条消息中所有待确认事实合并到一轮提问，已有明确答案的字段直接沿用。日期、方向和其他成交事实以原文的精度记录。

- 确认成交属于 `SIMULATE`，并把大类限定在 `board_groups`。母榜只有「BTC」时，不能另造「加密货币」。
- 纪律用上下文的 `active_discipline`。当返回 `v3.3` 时使用该值，示例版本 `v1` 不能代填。缺少已核母榜或纪律时，说明缺失并暂停普通录入。
- 需要计算盈亏比或 Kelly 时，确认实际投入本金 `return_base` 或已知收益率 `return_rate`。截图有买入总额、卖出总额、买入均价或卖出均价时，在同一轮确认这些字段的读取值及口径。

## 绑定来源并登记

从当前 Codex 会话自己的 owner-controlled native rollout 核实用户本人这条可见的原始消息。使用实际会话 UUID、rollout 首条 session_meta 的绝对 cwd、该 response_item 的带时区时间及其单个用户文本的 UTF-8 SHA-256（不裁剪原文）。同一用户消息可以附带一张或多张用户图片。图文同条时取唯一的原始用户文本计算摘要，图片保留在原有会话中。只读所需的当前会话记录；不要复制、制造或修改记录。代理消息、转述、工具输出和 Herdr 转发不作来源。如果当前会话读不到可信原件，先报告原因，不以虚构来源登记。按原文提取明确事实，输入的结构化数据是本次获授权的操作者转录。

```sh
PYTHONPATH="$service_dir/src" "$trend_python" -m trend_v3.manual_trade record --strict-context < "$private_payload"
PYTHONPATH="$service_dir/src" "$trend_python" -m trend_v3.manual_trade status "$report_day"
```

仅在用户明确要求按历史纪律版本补录时省略 `--strict-context`。

私有 JSON 输入的 `source` 由 `session`、`cwd`、`at`、`text_sha256` 组成。每条原始消息绑定一次登记。

- 逐笔成交用 `open`、`add`、`close` 或 `close_all`，提供 `environment: SIMULATE`、`trade_day: YYYY-MM-DD`、大写标的 `symbol`（旧字段 `contract` 仍可用）、`market`、`product`、`direction: long|short`、`unit` 和正数 `quantity`。小数数量用字符串，例如 `"0.051"`。只有一个明确的全平回合时可省略数量和单位。精确成交时刻用带时区的 `trade_at`。已知时可加 `round_id`、`price`、`fees`、`signal`、`group` 和 `discipline`。
- `product` 支持 `stock`、`etf`、`future`、`perpetual`、`crypto`、`option` 和 `other`。旧有带年月的期货填报可省略品种，`手`、`张`、`contract` 统一作 `手`。例如 `EX2703` 可用 `CN`、`手`，`EXSTK` 可用 `US`、`股`，`EXPERPUSDT` 可用 `CRYPTO`、`枚`。已知法币市场可推定默认币种。其他市场的成交须填实际 `currency`，使用 3 至 6 位大写字母，例如 `USDT`、`USDC`。
- 已有仓位继续开同方向时用 `add`。重复提交沿用原事实和来源。用户明确报告另一笔相同交易时用 `distinct_fill: true`。疑似与自动模拟成交重合时用 `overlap_pending: true`，核实后更正。
- 已结回合可直接用 `closed_round`。填写 `environment: SIMULATE`、`trade_day`、标的 `symbol`、已核大类 `group` 和纪律版本 `discipline`，再给至少一项结算事实。可填 `pnl`（也接受 `net_pnl` 或 `realized_pnl`）、`return_rate` 或 `outcome: win|loss|flat`。收益率 10% 写 `"0.10"`。有金额时填实际币种或使用已知市场的默认币种。只报胜负或收益率时可省略币种。市场、品种、方向、数量及单位可选，按已知事实补充。截图中的买入总额、卖出总额、买入均价和卖出均价分别填入 `buy_total`、`sell_total`、`buy_average` 和 `sell_average`，用正数十进制字符串，也可用 `correct` 更正已结回合的这些字段。
- 同时报结算金额、有依据的 `return_base` 和收益率时，三项须相符。已报胜负或金额正负可计入胜率。已有收益率，或同时有金额与正收益基数时，才有收益率样本可用于计算盈亏比和 Kelly。用户确认按 1:1 折算 USDT 与 USDC 的本金后，把各回合的实际本金按各自结算币种统一填写 `return_base`，保留原金额和币种。收益率可由结算金额和本金计算时，保留这两个实报金额并省略推算出的循环小数。费用 `fees` 与口径 `pnl_basis: gross|net` 为选填备注。
- 用户同时报告全平和结算事实时，用一次 `close_all` 并附结果。已平仓后补报时用 `result` 加原 `round_id`，可为直接登记的已结回合补充同一轮结果。结算须有大类和纪律，可沿用原开仓，缺哪项就随结算补哪项。更正原成交使用 `correct`、原 `target_event` 和明确的 `changes`，例如补数量、价格、费用或重合状态。私有 `status` 可定位原事件。旧事件及录入时点仍可回读。
- 同条消息明确报告多笔时，外层用 `action: batch` 和唯一的 `source`，按原文顺序填写 `items`。每项使用上述动作的同一结构，省略各自的 `source`。支持 1 至 100 项。某项校验失败时整批回滚，重试沿用原消息及完整清单。回执的 `items` 与输入次序一致。

## 刷新和核对

先核对同一事件的私有 `status`。当天已经有正式日报且本会话能调用现有授权主机入口时，用已安装并核对发布 pin 的 `daily_host.py --manual-delivery`。即使盘中切换了 Mini 的 `PIN`，只要是当前台北报告日由同一 launch 已上传的日报，且台账有已核手工事件，此入口仍可刷新展示。它沿用原冻结源、版次和路径，保留原执行授权时点，且不唤醒规划或执行交接。使用受信回执的实际路径核对完整 HTML 的日期、标的和适用的成交量或结算事实。首版尚未生成则保留待展示，正式首版读取同一台账。已有事件不重新提交。同步失败从同一回执和待交付状态重试。成功结果遵照日报交付约定呈现在完整 HTML，无需另发聊天回执。

晚报成交按实际录入时点进入当前和后续日报。只在获准修订历史后使用 [正式日报发布入口](../trend-v3-daily-report/SKILL.md#读取修订与同步)，为历史报告生成带补录时点的新修订。首版和已封存证据保持可回读。私有历史记录的一次性导入和核对见 [主机 SOP](../../../host/README.md#手工模拟成交台账)。
