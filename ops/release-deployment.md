# 旧版 OpenTrader 发布与恢复索引

当前受维护的 Trend V3 使用独立的 [Mini 发布与回滚流程](../services/trend_v3/AGENTS.md#deployment-on-mini)。

网关、旧看板、账户和 Prediction 的安装、诊断与运行工具均属于旧版。
先在[独立目录恢复已核对的归档源码](../docs/operations/dependency-reproducibility.md#restore-the-archived-source)，
再从[固定提交的旧版发布清单](https://github.com/raymizzou/open_trader/blob/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d/ops/release-deployment.md)
查阅原流程。恢复源码不授予启用服务、接入生产数据、操作账户或交易的权限。

- 如经明确批准恢复旧版，先核对原主机、服务 owner、运行时、数据备份和凭据归属。
  使用脱敏副本和模拟依赖完成隔离验证，保留账户、委托身份、UNKNOWN 与防重放规则。
- 发布选定的旧版 SHA 仍须通过[旧版 Deployment Preflight](../docs/operations/deployment-preflight.md)和新鲜的
  Host Readiness。部署由原包装脚本针对已授权的范围执行，并为同一 SHA 验证 Production
  Smoke。安装脚本从模板整体生成 plist，禁止手工逐项更改。保留不可变发布目录、
  `code_root`、单一 owner 和回滚证据。
- 切换、回滚、生产数据和订单操作各依授权范围。旧版 Prediction 继续遵守原有准入、
  永久暂停及账户与持仓恢复约束。保留 UNKNOWN 事故与真实订单原件，禁止用手工 SQL
  解除门禁。参见[旧版持仓恢复约束](https://github.com/raymizzou/open_trader/blob/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d/ops/release-deployment.md#迁移前存量持仓恢复)。
