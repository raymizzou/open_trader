# 发布部署清单(新 SHA 上生产)

> **适用范围**　仅适用于 Legacy OpenTrader 四项后端服务（`gateway`、`legacy`、
> `account`、`prediction`）。Trend V3 独立发布，豁免本清单、Deployment Preflight、
> Host Readiness、Production Smoke 和 `scripts/deploy_release.py`。
> 参见 [Trend V3 Mini 发布规范](../services/trend_v3/AGENTS.md#deployment-on-mini)。

本清单将新 SHA 发布到本机 launchd 生产环境的流程分为四步。任何一步失败即停止。

背景:#110(2026-09-02)部署事故中,有人用 PlistBuddy 按下标手工改
`ProgramArguments`,漏改了 `PYTHONPATH`、`--release-manifest`、`--static-dir`
三处,服务经 venv 可编辑安装继续加载旧发布 `src`,而 `healthz` 的
`cwd`/`git_sha` 取自新目录,Production Smoke 全绿——服务实际跑旧代码 1.5 小时。
为此:healthz 现在暴露 `code_root`(及 account 的 `worker_code_root`),冒烟会断言
它位于 `EXPECTED_ROOT` 之下(#113)。

## 红线:改 plist 只许经 install 脚本

> **警示(先读)**:launchd plist 只允许通过仓库现成的 install 脚本从模板**整体
> 重写**生成;**严禁**手工用 PlistBuddy(或任何等价工具)按下标修改
> `ProgramArguments` 的某一项。模板的 `ProgramArguments`、`EnvironmentVariables`
> 中的 `PYTHONPATH`、以及 CLI 的 `--release-manifest`/`--static-dir` 等键是**一组
> 必须同时指向同一发布目录的键**,逐项手改极易漏改其中之一,造成"服务跑旧代码、
> 冒烟全绿"的假部署(#110/#113)。核对 plist 只读,不手改。

## PR 合并与发布边界

- 开发验证、PR 发布、独立评审和修复均遵循项目交付流程。合并前执行项目的 PR 门禁，
  由 Ray 明确批准当前 PR head，再通过 GitHub 合并。
  参见 [验证手册](../docs/operations/agent-verification.md#first-reviewable-implementation)和 [CI 规则](../docs/operations/ci.md)。
- 部署选定 GitHub `main` 历史中的完整 SHA，以 `make deployment-preflight` 核对该 SHA
  最新的 `push` 或仅在 `refs/heads/main` 上运行的 `workflow_dispatch` CI。必须有成功的
  全后端 CI、同一 run 和 attempt 的完整有效 artifacts，以及通过的源码、锁文件和运行时
  核对。PR CI 和仅覆盖 Trend V3 的 CI 均不能满足此门禁。手动 dispatch 须单独授权。
  参见 [Deployment Preflight](../docs/operations/deployment-preflight.md)。
- 门禁失败时先核对原因和影响，经独立 PR 修复后按选定的最终 `main` SHA 重新验证。
  创建 release 或 tag、部署、owner 切换和回滚分别遵守相应授权。保留不可变发布目录、
  精确 SHA、`code_root`、单一 owner、备份和回滚证据。`ROLLBACK` 是检查结果，执行回滚
  仍须授权。仓库保护设置见 [带日期的回读记录](../docs/operations/repository-protection.md#verified-settings-2026-10-22)。

## 四步发布流程

以下记号:`<SHA>` 为待发布 40 位 commit SHA;`<新发布>` 为不可变发布目录;
`<运行时根>` 为共享运行时根(数据/配置所在,跨发布不变)。

### 第 1 步:建不可变发布目录

```bash
git clone <本仓路径> <新发布>
cd <新发布>
git checkout --detach <SHA>
git status --porcelain --untracked-files=all   # 必须为空(clean)
git rev-parse HEAD                              # 必须等于 <SHA>
```

发布目录中的源码和 Git 状态一经确认即保持不变；安装器仍会按既有脚本写入该发布目录下
的 ignored runtime logs。后续步骤不编辑源码、不改变 Git 状态。

### 第 2 步:按范围部署选定服务

`RELEASE_SERVICES` 是 Host Readiness 和 Production Smoke 的范围选择器，默认值为
`gateway legacy account prediction`，用于保持全栈兼容。可选值是 `gateway`、`legacy`、
`account`、`prediction`，也可以用空格指定组合，例如 `gateway`、`prediction`、
`account`、`legacy`、`gateway prediction` 或 `gateway legacy`。同一次发布中选定的服务
必须使用同一个 `<SHA>` 和 `<新发布>`；未选定服务可以继续运行较旧的 clean immutable
release。运维应确认未选定服务的 PID 和版本仍未变化，但不要把它们标记为本次已更新或
exact-SHA 已验收。

正式安装须取得 Deployment Preflight `PASS`、本次 Host Readiness `READY` 和 Ray 的明确
部署授权。从 `<新发布>` 运行检查。`<release-python>` 是与该发布 `uv.lock` 一致的隔离
Python 3.12 虚拟环境解释器的绝对路径。

```bash
export OPEN_TRADER_PYTHON="<release-python>"
make deployment-preflight EXPECTED_SHA="<SHA>" PYTHON_BIN="$OPEN_TRADER_PYTHON"
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/src" make host-readiness \
  RELEASE_SERVICES='<选定服务>' REPOSITORY_ROOT="<运行时根>" PYTHON_BIN="$OPEN_TRADER_PYTHON"
```

使用 `--config` 部署 Prediction 时，Host Readiness 通过 `PREDICTION_CONFIG` 指定同一配置。
全新主机在上述命令中加 `FIRST_DEPLOY=1`，沿用 `PYTHONDONTWRITEBYTECODE=1`、
`PYTHONPATH="$PWD/src"`、服务范围、运行时根和解释器。必须没有任何
`com.open-trader.*` launchd 服务或 plist，且所选服务的监听端口
均未被占用。该模式跳过旧 Account 状态检查，其余适用预检仍须通过。现有主机使用默认模式。

正向部署只通过 `scripts/deploy_release.py` 执行。将下方与本次 `RELEASE_SERVICES`
匹配的子命令放在末尾，每条命令执行一个安装动作。

```bash
"$OPEN_TRADER_PYTHON" -B scripts/deploy_release.py --expected-sha "<SHA>" \
  --release-root "<新发布>" --runtime-root "<运行时根>" \
  --python "$OPEN_TRADER_PYTHON" <子命令>
```

发布使用 `cloud-ssm` 或 `browser` extra 时，预检用 `RELEASE_EXTRAS`，正向部署在子命令前
用 `--extra` 声明相同的 extra。

1. `prediction-launchd --mode production` 安装 Prediction Service（8769）。可选参数有
   `--config <绝对路径>`、`--n-leg-paused 0|1`、`--https-proxy <URL>` 和 `--restart`。
   底层 installer 默认从 `<新发布>/ops/prediction-service-release.json` 解析
   `--release-manifest`。生产管理器在内部建立 D2 目标绑定。
   参见 [Prediction D2 目标绑定](../docs/operations/deployment-preflight.md#prediction-d2-target-binding)。
2. `dashboard --mode stack` 更新 Frontend Gateway（8766）与 Legacy Dashboard（8767）。
   `dashboard --mode gateway` 只更新 Gateway，要求 `<运行时根>/config/prediction-route.json`
   已存在，保留 Legacy、Account、Prediction 的 plist、PID、日志和 route state。
   监听端口 8766 归属不明或缺少既有 route state 时，在写入前拒绝 Gateway 切换。
   Gateway readiness 在目标启动后核对。失败时 installer 返回非零并报告原因，留待人工处理。
   `dashboard --mode legacy` 只更新 Legacy。
3. `account` 更新 Account API（8768）和 account-sync worker。可选参数为
   `--evidence-out <绝对路径>`。installer 先更新 worker 并等待其加载新发布，再更新 API，
   最后交叉核对 worker 和 API 的 SHA。使用同一次 `account` 安装动作完成这两个更新。

`scripts/deploy_release.py` 没有 `--dry-run` 参数。`make host-readiness` 按所选服务执行
Dashboard、Account 和 Legacy 日常趋势任务的 dry-run。直接调用 `scripts/install_*.sh`
仅用于只读 `--dry-run` 预览（例如查看 Prediction plist）和明确授权的回滚（包括 Dashboard
`--mode single`）。installer 从 `<新发布>/ops/launchd/*.plist.template` 整体重写
`~/Library/LaunchAgents` 下的 plist。

### 第 3 步:由 installer 完成范围内一次重启

正式 installer 会在自身流程中完成选定服务的停止、启动和 health 等待。Gateway-only
只重启 Gateway；`gateway legacy` 才使用 stack 的既有顺序；Account 通过
`install_account_release.sh` 按 worker-first 顺序更新 worker 和 API。不要例行手工重复
`bootout`/`bootstrap`，也不要为同一 SHA 追加一次部署、验收、再部署循环。

Prediction Service 首次拉起会预热大库，health 从启动到 `running` 约需 35-60 秒；不要在
此期间判定失败。

### 第 4 步:Production Smoke 绑定新发布验证

```bash
make production-smoke \
  RELEASE_SERVICES='<选定服务，例如 gateway 或 gateway prediction>' \
  REPOSITORY_ROOT=<运行时根> \
  PYTHON_BIN=<release-python> \
  PLAYWRIGHT_NODE_PATH=<运行时根>/node_modules \
  EXPECTED_SHA=<SHA> \
  EXPECTED_ROOT=<新发布> \
  EXPECTED_RUNTIME_ROOT=<运行时根>
```

`<release-python>` 使用第 2 步中与该发布 `uv.lock` 一致的解释器。

受支持的 Prediction 生产和 Shadow 入口永久暂停非 LP 业务。Smoke 的
`N_LEG_PAUSED` 接受历史值 0 或 1；省略、0 和 1 都要求 health 返回
`N_LEG_PAUSED`，核对可读的 LP dashboard，并跳过
`/api/prediction-arbitrage/state`。非法输入仍拒绝。
installer 可以保留历史原始配置，但 `--n-leg-paused 0` 不再恢复非 LP 业务。
这不改变部署、凭据、启动准入或交易授权边界。

必须以 `HEALTHY` 收尾。冒烟只核对 `RELEASE_SERVICES` 选定服务的 `/healthz`、进程、监听器
和日志。选中 Prediction 时，所有兼容暂停配置都必须满足暂停 health 和可读的 LP
dashboard，且跳过 N-Leg state 请求。running、缺失或矛盾的暂停证据仍阻断。除既有的
`cwd`/`git_sha` 外,还要求 `code_root`(account 另有 `worker_code_root`)存在且
位于 `EXPECTED_ROOT` 之下——这是防止"服务加载旧发布代码"的关键断言
(#110/#113)。未选定服务可以保持较旧版本；应独立确认其 PID/版本未变化，但不把它们
标记为本次已更新或 exact-SHA 已验收。Prediction 选中时保留 N_LEG 状态契约和浏览器
只读写入护栏；浏览器集成检查在所有 scope 中都保留。任何 `BLOCKED`/`ROLLBACK` 都按
失败处理，先做只读审计，再决定 fix-forward 或回滚；不要在未通过时宣称部署完成。

`RELEASE_SERVICES` 只改变检查和部署范围，不改变交易语义或任何业务规则。


## 迁移前存量持仓恢复

`prediction-arb recover-external-positions` 已退役，返回退出码 2 和
`N_LEG_PAUSED`，不会取得运行时/执行锁、读取凭据或登记事故确认。
此处不再提供可执行的恢复命令，也没有已授权的替代运维流程。

遇到 `unknown_external_state` 时，保留事故、账户身份、持仓、精确订单 ID 和
UNKNOWN 原始证据，停止依赖该恢复步骤的操作。不要删除事故、清空数据库、伪造
执行记录或通过手工 SQL 解除门禁。先只读审计并提出明确的离线恢复范围；取得
单独批准后，才可制定并验证停机 owner、备份、账户/订单身份和数量边界的恢复方案。
显式 Python 库接口仍用于隔离诊断，但其存在不授权操作生产数据。既有切换迁移、
整库恢复及其他已授权维护继续遵守各自的合同；本节不引入新维护协议。
