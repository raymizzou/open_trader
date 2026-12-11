---
name: post-close-cleanup
description: Prompt the user at ticket close time with a read-only preview of reclaimable git worktrees and temporary copies for that ticket, then clean up and record the reclaimed space only after explicit user confirmation in chat. Use when the user says an issue or ticket can be closed ("可以关闭这个 ticket 了", "关单吧", "close this issue") or asks to preview or clean up local worktrees and temporary directories for a ticket.
---

# post-close-cleanup：关单时顺手清理本票遗留目录

负责任务的 Agent 在工单关闭时，顺手帮用户检查**本票**在本地留下的工作树与临时副本，给出清单问一句要不要清，**只在用户明确点头后才动手**。

## 边界

- **不自动触发，不替用户做决定。** 未经用户在当前对话中明确确认，绝不删除任何文件或移除任何 worktree。
- **只管当前这一张票。** 不顺带扫描或清理其他工单的目录；汇报时也不要把无关工单的目录列进来凑数。
- **宁留勿删。** 归属不清、用途不明、可能还在用或尚未合入的目录，一律保留。

## 第一步：只读盘点并顺口提示

当用户表示当前工单可以关闭（或刚完成关单）时，只用只读命令（如 `git worktree list`、`git status --porcelain`、`git branch -r --contains HEAD`、`du -sh`）盘点本票创建或关联的本地目录，逐个对照下面五条**保留红线**。命中任一条，即归入“保留”，不建议清理：

1. **主工作树或涉他工单**：主仓库与主工作树；目录名、分支名或任务状态记录关联了其他工单，或已留给后续待办工单继续使用。
2. **改动未落袋**：`git status` 存在未提交修改或未跟踪文件；当前 `HEAD` 尚未合入远端目标分支（如 `origin/main`）；目录内含有非缓存的本地数据库或业务状态文件。
3. **仍在使用中**：`git worktree list` 标记为 `locked`；当前终端、子 Agent 或后台进程仍驻留其中；被本机常驻服务（如 `LaunchAgents`、`systemd`、活跃部署软链指向的目标目录）引用。
4. **唯一交付证据**：尚未沉淀进代码库或工单的最终验收报告（如 `.html`）、归档包、交接记录，或工单正文与评论中点名保留的本地路径。
5. **无法确认可重建**：拿不准是不是纯临时副本时，按保留处理。

盘点完后，在对话里用几行话简短提示（没有可清理项时直接说“本票本地没有待清理的临时工作树或副本”，不追问）：

- **可清理**：逐项列出路径、体积与一句话依据（如“干净且已合入 `origin/main` 的验收 worktree”），给出预计合计释放空间。
- **本票保留**（有则列）：仅列本票名下因触及红线而保留的路径及原因。
- 最后只问一句：**“要不要顺手把可清理的这几项清掉？”**

## 第二步：用户确认后清理并留痕

用户说“不用”或未明确确认时，保持原状结束。用户明确确认后，按顺序执行：

1. **实时核实工单仍为已关闭**：动手删除前，重新查询确认目标工单当前处于 `CLOSED` 状态（如 `gh issue view <N> --json state`）。若用户刚指示关单但尚未执行，先完成关单；若发现工单实际仍为 `OPEN`（例如关单失败或等待确认期间被重新打开），立即停止清理并提醒用户，不要执行删除。
2. **仅清理刚才确认过的路径**：
   - **注册的 Git worktree**：执行前再次确认无新增未提交改动。若目录内仅有已知可重建的 gitignored 缓存（如 `.venv`、`__pycache__`、`.pytest_cache`、`node_modules` 等）阻碍移除，可先移除该缓存（**遇到软链只解绑软链本身，绝不触碰软链指向的外部目标**），再用**不带 `--force`** 的 `git worktree remove <path>` 移除工作树；**不删除 Git 分支**。若外层只剩本票空的临时包装目录，用 `rmdir` 收掉空目录。
   - **非 worktree 的纯临时副本/缓存目录**：确认内部不含 `.git` 子仓库及保留证据后移除；同样只解绑软链本身，不跟随删除外部目标。
   - 若某一项清理报错或状态发生变化，跳过该项保留现场并如实报告，**不用 `--force` 强删**。
3. **记录回收结果**：
   - 记录清理前后的磁盘可用空间变化（如 `df -h`），在对话中用两三行汇报实际移除项与释放空间。
   - 除非用户要求不写回工单，否则在原工单下留存**一条**简短的本机清理记录评论（同一台机器重复清理同一工单时，优先更新原评论而不刷屏），包含：主机标识、时间、释放的逻辑体积与磁盘可用空间变化、已移除路径，以及本票保留未删的路径与原因（公开仓库只写相对目录名或工作树名，不暴露本机用户名与完整家目录路径）。
