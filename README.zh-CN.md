# OpenTrader · Trend V3

[English](README.md)

OpenTrader 在 Mac mini 上维护 Trend V3。服务用已核实的趋势动物观察生成日报，展示模拟持仓与 Kelly 统计，并在逐项明确批准后处理符合条件的模拟委托。参见[领域术语](CONTEXT-MAP.md)和[交易纪律](纪律.md)。

| 要做什么 | 入口 |
| --- | --- |
| 生成、修订或读取正式日报 | [日报技能](services/trend_v3/.agents/skills/trend-v3-daily-report/SKILL.md)和[交付规则](services/trend_v3/AGENTS.md#daily-report-delivery) |
| 核对或审批单项模拟开仓、平仓或止盈 | [私网互动日报和飞书互动卡片](services/trend_v3/.agents/skills/trend-v3-paper-entry/SKILL.md#私网互动日报) |
| 登记或更正手工模拟成交和结单 | [手工模拟成交技能](services/trend_v3/.agents/skills/trend-v3-manual-trade/SKILL.md) |
| 核对回执、费用和 Kelly 归属 | [私有 Kelly 回执指南](services/trend_v3/kelly_paper_receipts.md) |
| 核查、切换或回滚已授权的 Mini 发布 | [Mini 发布规则](services/trend_v3/AGENTS.md#deployment-on-mini)和[主机运维](services/trend_v3/host/README.md) |
| 开发和交付改动 | [项目规则](AGENTS.md)、[验证手册](docs/operations/agent-verification.md)和 [CI](docs/operations/ci.md) |

## 阅读日报和审批计划

正式 iCloud 件是一份完整 HTML，已核实的交付路径对应确切版次。私网互动日报读取主机已核实的本地版次，可在 iCloud 上传完成前显示符合条件的项目。原定时 tab 的命令入口继续走绑定上传回执的主机交接。发布及交接均不授予下单权限。

日报日前一日晚间，网页和飞书卡片展示计划。台北日报日 00:00 起，可在任一入口同意或拒绝仍符合条件的项目。两个入口共用同一模拟账本与回执。有效的盘前同意排队到开盘提交，盘中有效窗口内同意后立即复核。重复点击沿用原决定，在途或待核委托按原委托身份对账。

Mini 的互动守护进程通过 Tailscale Serve 提供私网 HTTPS，保持 Funnel 关闭。飞书卡片回调经出站 TLS 长连接接收。守护进程核验授权操作者和限时签名，并绑定日报日、修订、计划与项目。访问链接、凭据、回执与明细账本保持私有。支持的券商路由限富途 SIMULATE 和已配置的 Binance Demo。参见[模拟盘技能](services/trend_v3/.agents/skills/trend-v3-paper-entry/SKILL.md)。

## 历史归档

网关、旧看板、账户和 Prediction 的源码、工具及旧运维手册均见[归档提交 `0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d`](https://github.com/raymizzou/open_trader/tree/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d)，标签为 `legacy-2026-12`。在[独立目录恢复归档源码](docs/operations/dependency-reproducibility.md#restore-the-archived-source)。未来如需恢复运行，仍须遵循旧版的[部署与安全规则](ops/release-deployment.md)，取得相应授权并核实证据。
