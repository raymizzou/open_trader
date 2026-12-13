# OpenTrader · Trend V3

[简体中文](README.zh-CN.md)

OpenTrader maintains Trend V3 on the Mac mini. The service produces daily reports from verified Trend Animals observations, projects simulated positions and Kelly statistics, and accepts explicit approval for eligible simulated orders. See the [domain terms](CONTEXT-MAP.md) and [trading discipline](纪律.md).

| Task | Entry point |
| --- | --- |
| Produce, revise or read the official daily report | [Daily report skill](services/trend_v3/.agents/skills/trend-v3-daily-report/SKILL.md) and [delivery rules](services/trend_v3/AGENTS.md#daily-report-delivery) |
| Review or approve one simulated entry, exit or take-profit item | [Private web report and Feishu cards](services/trend_v3/.agents/skills/trend-v3-paper-entry/SKILL.md#私网互动日报) |
| Record or correct a manual simulated fill or close | [Manual simulated trade skill](services/trend_v3/.agents/skills/trend-v3-manual-trade/SKILL.md) |
| Verify receipts, costs and Kelly attribution | [Private Kelly receipt guide](services/trend_v3/kelly_paper_receipts.md) |
| Inspect, switch or roll back an authorized Mini release | [Mini release rules](services/trend_v3/AGENTS.md#deployment-on-mini) and [host operations](services/trend_v3/host/README.md) |
| Develop and deliver a change | [Project instructions](AGENTS.md), [verification runbook](docs/operations/agent-verification.md) and [CI](docs/operations/ci.md) |

## Read the report and review the plan

The official iCloud delivery is a complete HTML file. Its verified delivery path identifies the exact edition. The private interactive report uses the host-verified local edition and can show eligible actions before the iCloud upload completes. The original scheduled tab's command route still uses the host handoff bound to the verified upload. Publication and either handoff do not grant order authority.

On the evening before the report date, the web report and Feishu cards show the plan. From midnight Taipei time on the report date, eligible items can be approved or rejected in either interface. Both use the same simulated order ledger and receipts. A valid pre-open approval queues submission for the market open. An in-window decision can submit after immediate revalidation. Repeated clicks reuse the recorded decision. Uncertain or open orders are reconciled by their original identity.

The Mini's interactive daemon serves private HTTPS through Tailscale Serve, with Funnel disabled. It receives Feishu card callbacks over outbound TLS and verifies the allowed operator and expiring action signature against the report date, revision, plan and item. Keep access links, credentials, receipts and ledgers private. The supported broker routes are Futu SIMULATE and configured Binance Demo. [Paper-entry skill](services/trend_v3/.agents/skills/trend-v3-paper-entry/SKILL.md)

## Historical archive

The Gateway, Legacy Dashboard, Account and Prediction sources, tools and old runbooks are in the [archived source at `0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d`](https://github.com/raymizzou/open_trader/tree/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d), marked `legacy-2026-12`. [Restore the archived source in a separate directory](docs/operations/dependency-reproducibility.md#restore-the-archived-source). Any future legacy operation follows that release's [deployment and safety rules](ops/release-deployment.md) and requires its own authorization and evidence.
