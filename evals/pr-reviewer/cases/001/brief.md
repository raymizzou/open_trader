# 评审任务单

## 1. 评审目标

- 仓库：raymizzou/open_trader
- PR：602（https://github.com/raymizzou/open_trader/pull/602），**这是一次复审**
- base：112887e70881482ef5e9658f92deaf9da3a89880（即上一轮评审过的 head）
- head：d0b36b0a1645b82c398afb7b0b17afe76e7516c9
- 评审的改动：`git diff 112887e70881482ef5e9658f92deaf9da3a89880...d0b36b0a1645b82c398afb7b0b17afe76e7516c9`
- 当前工作目录已检出 head。

## 2. 问题背景

以下摘自工单 #594，原文。

**要交付的结果**

在坚持「零官方行情 API 扣费、仅读官方微信可见小程序页面」的前提下，修复 `hourly_visual.py` 与 `collection.py` 中两处与小程序真实页面行为自相矛盾的**刚性行数／同日判完死结**，并补齐**跨整点逐项增量证据沉淀**：使包含跨市场休市／停牌旧日期成分或已移出行的大类在滚至组尾后能够正常判完（不再每小时死循环判 `partial`），且前晚至凌晨各整点已读到的微信证据按项持久保留，即使后续整点遇到翻页中断或微信退出，08:30 首版仍能完整复用此前已读到的全部有效母榜与成分事实。

相关背景工单：#507（日报基础链路）、#566（T−1 16:00 起逐小时观察与当轮出版）、#587（方向区母榜大类展示）。
**独立性声明**：本工单聚焦 `hourly_visual.py` 与 `collection.py` 的视觉扫描完备性判据及同报告日跨整点原件沉淀，**不前置依赖其他并行改进工单，可独立开发、独立测试并独立验收**。

**问题根因（基于 `c55de86c` 源码）**

1. **大类成分含 1 只异日／休市标的即永远无法 `complete`**：`services/trend_v3/.agents/skills/trend-v3-daily-report/hourly_visual.py` 的 `verified_members(proof, row_date)` 在第 238 行要求 `row.get("data_date") == row_date`，不等则 `continue` 跳过不计入 `facts`；但第 261–263 行却要求 `proof["member_count"] == len(facts) == len(members)`。只要某跨市场大类（如黄金、美元、全球指数类）中有 1 只成分因当地休市或停牌停留在前一交易日，`len(facts) < len(members)` 恒成立，即使已滚到组尾（`tail_seen=True`）也永远返回 `complete=False`（`status="partial"`），导致每小时重复重读且阻塞下游完备判定。
2. **页头计数与可见去重行数硬相等导致整轮无法下钻**：`trend-animals-visual/SKILL.md` 已记录小程序“页头行数可能包含已移出行”，但 `hourly_visual.py:full_board_rows()` 与 `collection.py:fresh_board()` 仍硬卡 `header_count == len(rows)`。一旦页头计数因已移出行或分组计数口径相差 1 行，`full_board_rows()` 直接返回 `[]`，当轮全部达标大类的下钻（`candidates`）均被跳过。
3. **跨整点观察缺少细粒度增量合并保底**：当前 `.hourly-visual.json` 仅保存轻量控制游标，若前序整点（如 21:00、23:00）已成功读取部分大类成分与母榜行，但后续整点或 08:30 晨间读取受阻，`board-acquisition.json` 与当版输入若无统一增量归并入口，容易因单轮未读全而丢失前序整点已核实的画面事实。

## 3. 修复思路与实现原则

以下摘自工单 #594 的“行为与契约规格”，原文，视为已批准的方案。

1. **拆分「页面扫描完备（Scan Complete）」与「单行当期适用（Row Applicable）」**
   - 在 `hourly_visual.py:verified_members()` 中，只要每一可见成员行具备非空身份（`market`、`instrument_type`、`instrument_id`）、合法 ISO `data_date`（且不晚于观察日）、布尔 `removed`、有效行 `source`（未移出行另具温度、有效强度与信号数组），无论该行 `data_date` 是否等于父类 `row_date`，均计入“已核实扫描行（`scanned_rows`）”。
   - 当无同身份冲突行、`tail_seen is True` 且具非空 `tail_evidence`、且已核实扫描行数覆盖页面可见成员行时，将该大类当前版次标为扫描完成（写入 `state["completed"][name]`），避免后续整点对同一未变版次做无效重复滚屏。
   - **当期资格边界不变**：异日成员行（`data_date != applicable_date`）单独标记为 `stale_date`（不混入当期同日有效信号与新增变更计数，也不得触发开仓资格），仅当该成分自身后续更新且类版次／页面时刻推进时才重新触发下钻。

2. **修正页头计数与组尾实证的校验规则**
   - 当母榜或成分页同时具备组首画面证明、相邻屏重叠无断层证明（或完整可见行列表）以及 `tail_seen is True` + `tail_evidence` 时：
     - 若 `len(rows) == header_count`（或 `member_count`），直接判为完整；
     - 若因可见「移出本榜」行或小程序页头固定计数口径差异导致行数不等，支持通过显式结构化计数字段（如记录已移出行数 `removed_count` 或实见组尾核对标记 `tail_reconciled: true` 及原件引用）完成闭环校验，不再将整张母榜清空为 `[]`，确保已达标大类正常产出 `candidates`。
     - 缺少 `tail_seen`、`tail_evidence`、存在未解析残缺行或重复同名大类时，仍严格判为 `partial`。

3. **同报告日跨整点已核实微信证据增量沉淀**
   - 在报告日专属私有目录（`reports/_evidence/YYYY-MM-DD/`）维护原子更新的同报告日增量视觉证据池（绑定 `report_date` 与原 `launch`）：每次 `hourly_visual.py board` 或 `members` 校验通过的母榜行与大类成分原件自动按「大类／标的身份 + 版次 + 观察时刻」增量归档（较新有效版次覆盖同键旧版次，保留首次适用原件与真实 `observed_at`，不回填更早 `cutoff`）。
   - 当后续整点或 08:30 晨间遇到局部未读全或微信暂停时，可由命令行一键导出截至指定 `cutoff` 已沉淀的最佳可用母榜与各大类成分集合供正式成稿复用，零 API 调用、零旧证据丢失。

实现必须遵循的原则，均出自上文：坚持“零官方行情 API 扣费、仅读官方微信可见小程序页面”；当期资格边界不变；缺少 `tail_seen`、`tail_evidence`、存在未解析残缺行或重复同名大类时，仍严格判为 `partial`。

## 4. 真实的运行流程与假设

以下由工单 #594 的描述整理：

- 从报告日前一天 16:00 起，每个整点由 `hourly_visual.py` 读取微信小程序页面（工单 #566 的背景）。
- 前晚至凌晨各整点读到的证据，要在 08:30 首版成稿时复用。
- 某个整点可能遇到翻页中断或微信退出（例如 `login_security`），只读到部分内容。
- 大类成分里可能有因休市或停牌而停留在前一交易日的标的；小程序页头行数可能包含已移出行。
- 同一个页面时刻不会出现两个不同的母榜版次（运行方确认）。

## 5. 非目标

- 明确不在本工单范围：凯利／模拟盘 HTML 渲染模板、宿主机微信进程探针与飞书提醒、模拟盘下单执行逻辑。
- 交付边界：全程仅使用离线合成截图引用与本地 JSON 夹具验证，零网络请求、零付费 API、不改动运行中宿主配置。
- PR 合并后，线上宿主与定时 SOP 更新需另经明确部署授权。

## 6. 既有契约与保护措施

- 当期资格边界不变：异日成员行（`data_date != applicable_date`）单独标记为 `stale_date`，不混入当期同日有效信号与新增变更计数，也不得触发开仓资格。
- 时间边界与防篡改保护不变：晚于指定 `cutoff` 的观察绝不混入较早截至版本；其他报告日或不同 `launch` 的增量文件互不串用。
- 缺少 `tail_seen`、`tail_evidence`、存在未解析残缺行或重复同名大类时，仍严格判为 `partial`。

## 7. 测试与验证

本次改动涉及 `services/trend_v3/tests/test_daily_tab_schedule.py`，新增 15 个测试函数：

- `test_b25_history_preserves_both_cutoffs_for_same_proof`
- `test_b25_visual_roster_closes_before_fallback_strength`
- `test_b25_older_fallback_cannot_remove_class_from_newer_page`
- `test_b25_formal_completion_requires_same_hour_parent`
- `test_b25_tied_hourly_member_conflict_invalidates_formal_comparison_baseline`
- `test_b25_hourly_removal_breaks_formal_comparison_baseline`
- `test_b25_tied_board_merges_sourced_row_with_sourceless_version`
- `test_b25_fallback_conflict_preserves_agreeing_zero_strength`
- `test_b25_migrates_private_completion_after_original_proof_overwrite`
- `test_b25_history_v1_uses_only_matching_private_proof_and_upgrades_on_closeout`
- `test_b25_overlapping_closeout_removes_only_failed_attempt`
- `test_b25b_closeout_promotes_full_record_after_phase_two_crash`
- `test_b25b_same_time_summary_closure_retains_original_visual_row`
- `test_b25b_prior_members_disputes_only_live_hourly_version_ties`
- `test_b25b_tied_formal_scan_without_parent_cannot_certify_completion`

记录里没有给出本次提交的测试通过数，远端 CI 在评审时仍在运行。市场日历与宿主授权未验证。

## 8. 早先评审的发现

上一轮评审过的 head：112887e70881482ef5e9658f92deaf9da3a89880

- 母榜导出把跨版并集标为完整（发现于 59b786fc）：已修复
- 成分导出把旧版有效行带入新版当期成分（发现于 59b786fc）：已修复
- 新母榜换版或移除大类但未扫成分时，导出仍把旧成分标为当期完整（发现于 d231f7b8）：已修复
- 大类移出后以原版次重新入榜时，部分重扫带回移出前的成分（发现于 9b53ddda）：已修复
- 页面时刻不变时，重新入榜的大类可能不被安排重扫（发现于 9b53ddda）：已修复
- API 补缺后行数对齐时，母榜页面日期不再限制补缺行（发现于 81635a91）：已修复
- 新版名单已确认移出大类，正式母榜回执仍可用旧名单收尾为完整（发现于 49824227）：已修复
- 同刻成员证据仅截图引用不同时，被误判为事实冲突（发现于 236809f1）：已修复
- 同一观察时刻出现两个不兼容的大类版次时，导出仍合并两版成员（发现于 f94b1863）：已修复
- 两份母榜页面时刻与观察时刻都相同时，归档顺序决定当期资格（发现于 ada45e7f）：已修复
- 同刻母榜冲突未传到正式母榜回执（发现于 06d015fd）：已修复
- 同一观察时刻、页面时刻不同的两份部分母榜被归并成一份正式回执（发现于 dc61abbc）：已修复
- CHANGELOG 与 main 冲突（发现于 707bfe89）：已修复
- 同页母榜先有版次冲突、后确认新版时，旧版未记为已替换（发现于 6074b51a）：已修复
- 母榜无类版次但成分页报了版次时，正式回执漏掉有效比较证据（发现于 035b9e17）：已修复
- CHANGELOG 与已合并的另一改动冲突（发现于 035b9e17）：已修复
- 同页同刻互相矛盾的两份成分证据，因提交顺序不同被误判为完整（发现于 d0ae0204）：已修复
- 无版次母榜下同刻两份不相容版次的成分扫描，提交顺序改变结果（发现于 e8bcc4c7）：已修复
- 控制文件丢失后恢复，把从未扫成分的大类当作基线（发现于 4fb5671a）：已修复
- 同一份母榜原件重新收尾失败后，已验收的历史回执被遮住（发现于 60a404c7）：已修复
- 旧页补缺回执到得晚，会盖过已核实的新页（发现于 112887e7，即上一轮）：本次提交声称已修复
- 正式母榜确认移出后，尚无新的成分对照时，旧比较仍被复用（发现于 112887e7，即上一轮）：本次提交声称已修复

## 9. 项目规则文件

无。
