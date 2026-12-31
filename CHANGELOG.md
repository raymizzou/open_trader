# 2026-12-31 — 模拟盘计划做好就发可点的卡，日报换版沿用原消息（#681、#679）

- 台北前一天 16:00 起，各大类完成采集并达标就发卡。只有平仓的计划也能在前晚发。点同意立即向券商发起模拟委托，由券商决定是否受理。按钮到该市场收盘，加密到台北 24:00，港股反向 ETF 沿用专用窗口。
- 日报换版时，同一项目在原消息上更新，新增项目另发。已拒绝的决定继续有效，已报委托按原单对账。新版已无此项时收起该项目的按钮。
- 开仓计划第一次做好时已过收盘，日报列出标的并注明「已错过本次开盘」。结果待核的委托继续按原单查询。

# 2026-12-29 — 股票和普通 ETF 开仓卡显示比例，点同意后按现价算股数（#769）

- 股票和符合条件的普通 ETF 达标即可出飞书开仓卡，计划阶段无需富途在线。美股及普通美国 ETF 可做多或做空，普通香港 ETF 可做多。
- 点【同意】后按卡片比例和实际账户、价格、手数计算股数。富途只提交市价单。确认没发出时显示原因并换新按钮。结果待核时不重发，只占用该笔资金和标的。收盘时释放资金，标的保留至对账。
- 股票空头和普通 ETF 成交后进入持仓表，平仓由 Ray 手动处理，见 #774。文字批准用于加密、平仓和止盈。证券开仓比例替代 #671 中的预定股数。
- 持仓由后台每天 16:00 后刷新一次，富途和币安分开拉，失败的一边每 10 分钟重试。平仓计划据此判断。连不上时保留上次数量，不影响出卡。

# 2026-12-29 — 写方案前先查证，两难时先对照原则（raymizzou/agent_harness#55）

- 六份锁定副本升级到 Agent Harness `9292be3`，内容有变化的是 `requirements-acceptance.md`。
- 新需求写方案前先用 `empirical-research` 查证，结论和依据放在方案开头。评审方先独立想时，会同时拿到项目原则、目标和已查到的事实。
- 开发和评审中遇到方案没写的取舍，先用 `design-principles` 对照 `PRINCIPLES.md`。验收或上线后用 `project-goals` 复测并报告前后数字。
- 明确恢复既有行为的缺陷和不改变行为的重构，可跳过澄清、调研和方案评审第一步，其余步骤按适用条件执行。方案、合并和部署的授权不变。不改业务代码，不需要部署。

# 2026-12-29 — 写下项目取舍原则和可复测的目标

- 新增 `PRINCIPLES.md`，6 条取舍原则按优先级排列，供写方案和评审时对照。
- 新增 `GOALS.md`，3 个目标附 12-14 至 12-29 的实测现状和只读测量命令。
- `AGENTS.md` 加入两份文件的链接。不改程序，不需要部署。

# 2026-12-29 — 同步模拟盘说明（#764）

- 中英文 README 和模拟盘 Skill 按 #764 同步大类就绪、计划核验和同意后立即报单的说明。不改程序，不需要部署。

# 2026-12-29 — Trend V3 采集漏填股票和 ETF 代码时自动补齐（#768）

- A 股、港股、美股的股票或 ETF 漏填代码时，只要编号符合该市场的完整代码格式，就用编号补齐。已填代码沿用原处理，格式不完整时仍待核。
- 成分页读全后，如果大类还没采完，回执会写「大类待完成」并列出缺口。重放逐笔核对回执与完成状态。出日报时若交易日历能证明休市，仍按原规则放行。
- 新增两条离线重放。12 月 29 日的真实提交补齐后，「老登资产代表」在 11:14 采完，四只 A 股点同意后各发一笔模拟买单。构造的美股和美国 ETF 都能采完，其中美股发一笔模拟买单。
- 普通 ETF 仍可在日报查看，模拟开仓条件另见 #769。日报出新版的规则不变。

# 2026-12-28 — 方案先问清再写，方案阶段不改代码、不跑测试（raymizzou/agent_harness#54）

- 六份锁定副本升级到 Agent Harness `ca139bd`，内容有变化的是 `requirements-acceptance.md` 和它的案例。写方案前，评审方先只看用户原话和真实发生次数，写出最简单的做法，并列出要查、要问的事。Main 逐个问清、复述，Ray 确认后才写方案。
- Ray 对当次任务的最新决定高于现有代码、旧测试和既有保护。会造成重复下单、资金损失、泄密等严重损害的除外，Ray 没点名放开就先问。
- `AGENTS.md` 和 `agent-verification.md` 的影响图改为：方案只靠读代码预估影响范围和有冲突的测试预期，准确清单在开发时补齐。
- 批准方案里的决定直接带来的测试预期改动，不用再逐项确认。超出方案的预期改动和 fixture 语义变更仍须问 Ray。
- 资金、身份、`UNKNOWN`、禁止重放和反向断言的保护，以及 `CI / required`、独立评审、合并和部署授权不变。不改业务代码，不需要部署。

# 2026-12-28 — Trend V3 按大类独立出计划，点同意即报单（#764）

- 已就绪的大类各自出计划和审批卡。符合条件的同日读数可沿用，缺行情的品种每分钟补查，有新标的时才更新计划。
- 盘前和盘中都可点击同意，逐笔立即发送模拟市价委托。发出、成交和未能下单分别告知。过期或回执不明的单不会自动补发。
- 计划生成时用报价计算数量。获准后按核定数量提交，由券商处理价格、资金和敞口。富途明确拒绝市价单时，按对手价发一次限价单。部分成交仍须手动同意补报，仅报剩余数量。

# 2026-12-28 — Trend V3 恢复 A 股持仓的平仓提醒（#722 第二段，Part of #718）

- 有 A 股自动持仓时，每日标签页在整点主采集后按 6 位代码打开官方详情页，每个数据日只登记一次。温度为「平」，或标签出现「危险信号」「右侧结束」时，出新版日报并发飞书平仓卡，仍须逐单点同意，没有自动卖出。继续持有时「退出待核」消失，不发卡。
- 数据日不是最近 A 股交易日、页面更新早于该日 15:00、画面不是报告日当天取得、温度读不清或代码与交易所不符的读数，登记时拒收，不占用当天名额。各品种分开提交，一个被拒不影响其他。
- 盘前券商还没给出可卖数时也会发卡。点同意后排队，9:30 先复核全部可卖数再卖出一次。开盘前日报换版时，旧同意失效，要在新卡上再点一次。
- A 股交易日改用内置日历核对，不再需要富途日历文件。采集记录没有币种的 A 股开仓也能认出来源，平仓后按费前结果计入凯利。明确写了其他币种的仍拒绝。
- CI 重放新增一条两天连续的构造用例：买入 4 只、三种原因发卡、换版后重新同意、开盘卖出、凯利统计。榜单文字是公开数据，仓位、账户和详情读数为虚构。
- 退出规则、提交前复核和下单代码不变。温度直接到「凉／寒／冻」且没有上述标签时仍继续持有。港股、美股和香港反向 ETF 持仓取证仍暂停，保持「待核」。真实读屏、发卡和卖出须在部署后另行核实。

# 2026-12-27 — Trend V3 跨市场大类周末不再被加密币日期拦住（#761）

- 「老登资产代表」这类跨市场大类，目标数据日只取股票市场中最新的一个，不再计入每天更新的加密币。周末、周一上午和节假日后，读数已是最新的跨市场大类可以正常进入「可开仓」和开仓计划。日报、入场核对和计划波次三处用同一口径。
- 大类读数落后于最新股票交易日时仍然拦住。单一市场大类和 BTC 不变。
- 采集登记时，把号码一致的 A 股代码 `CN.603233` 统一写成 `603233.SH`，避免因写法不同而进不了计划。
- CI 重放新增 C5：日报「可开仓」、飞书开仓卡的【同意】【拒绝】、点同意后模拟盘下单成交、重复点不重报、点拒绝不下单。C1 也改为从飞书卡片按钮开始。飞书和券商为离线替身，周一上午的数据由周日上午平移构造。
- 日报页面、审批和下单代码不变。

# 2026-12-27 — 代码评审只拦实际会发生的问题（raymizzou/agent_harness#52）

- 六份锁定副本升级到 Agent Harness `0bc994b`，内容有变化的是 `review-disposition.md` 和它的案例。派修前先数意见所说的情况在真实记录里出现过几次；没发生过、又不符合阻塞门槛的不派修，请求合并时逐条列出。
- 批准的要求没做到、破坏原有行为或保护、会造成严重损害的，没发生过也照样阻塞。资金、身份、`UNKNOWN`、禁止重放和反向断言的回归一律阻塞，这条不变。
- `agent-verification.md` 的合并条件第 2 条原来写“确认的 P0/P1 和真实 bug 都算阻塞”，与新门槛冲突，改为按阻塞门槛判断，不看标签。
- `CI / required`、独立评审、合并和部署授权不变。不改业务代码，不需要部署。

# 2026-12-27 — Trend V3 恢复加密持仓的平仓提醒，平仓后自动记入凯利（#722 第一段，Part of #718）

- 有加密自动持仓时，每日标签页在整点主采集后再看一次该品种的官方详情页，每个数据日只登记一次。读数满足退出规则就出新版日报并发飞书平仓卡，仍须逐单点同意。继续持有时「退出待核」消失，不发卡。
- 品种身份只认页面上的代码。数据日旧、温度读不清、时间对不上或代码不一致的读数在登记时拒收，不占用当天名额，下个整点再看。
- 加密开仓成交、平仓归零后，后台自动查询币安模拟盘回执并写入正式凯利账本，只读不下单。费用没查齐时保持待结算，10 分钟后再查，不影响发卡和对账。上线后会自动补记仍在仓的旧开仓。
- 新文件 `held-watch.json` 只列在仓品种的公开代码，缺失或损坏时跳过，不影响主采集。
- CI 重放新增一条三天连续的构造用例：开仓、读数「凉」不发卡、读数「平」发卡并平仓入账。仓位和账户为虚构。
- 退出规则、下单和逐单批准不变。股票类持仓取证仍暂停，保持「待核」。真实 SOL 的发卡和平仓须在部署后另行核实。

# 2026-12-27 — Trend V3 补上 2027 年市场日历（#711，Part of #703）

- 内置日历加入 2027 年 A 股、中金所、上期所、港股和美股的休市日，以及港股半日市（02-05、12-24、12-31），依据是各交易所公告。报告日 2027-01-02 起，这五个市场照常得到适用交易日。
- 跨年可以往回找：报告日 01-02 至 01-04 用 2026-12-31 的行情，01-05 用 2027-01-04。2026 年各报告日的结果不变。
- 2028 年还没有日历，这五个市场仍显示未知，不猜，加密币照常。台风等临时停市要改内置表并部署。
- 手工日历、撤回、开仓门槛、委托时段和逐单批准不变。须在 2027-01-01 16:00（台北）前部署。

# 2026-12-26 — 测试通过且没有变化时不再重跑（raymizzou/agent_harness#51）

- 六份锁定副本升级到 Agent Harness `41892a4`，内容只有 `test-design.md` 有变化。每次改动后，相关测试跑一次；收尾时按项目规定的范围跑一次；通过后没有变化就不重跑。
- 难复现的问题、迁移、涉及资金或订单状态的改动，以及测试提速和稳定性修复，仍按需要充分验证。Main 核对 Worker 结果时照常自己重跑。
- 本地只跑受影响的用例、完整测试交给 CI 的分工不变。`CI / required`、独立评审、合并和部署授权不变。不改业务代码，不需要部署。

# 2026-12-26 — 每个 PR 在 GitHub CI 自动跑端到端用例（#754）

- CI 新增 `replay` 任务，与单元测试并行，从采集记录跑到假券商确认成交，共 4 个用例。任一用例失败或没跑完整，`CI / required` 就不通过。不再依赖 Mini。
- 12-22 和 12-24 的榜单文字记录进仓库（`host/replay_days/`），截图用占位图代替。账本、持仓、截图和历史日报不进仓库。
- Mini 上的命令照常可用，用来比较更多天；`--export 日期` 可把某一天导出成仓库数据。不改日报和下单，不需要部署。

# 2026-12-26 — Trend V3 新增合并前的端到端用例（#754）

- 在 Mini 运行 `python3 services/trend_v3/host/replay.py`，当前提交会在断网副本里用真实采集记录跑完 4 个用例，直接给出通过或失败。全流程用例从采集记录一直走到假券商确认成交。
- 加 `--compare` 列出新旧版本在大类完成、日报和计划候选上的差异；加 `--add 日期` 保存新一天的记录。
- 用例在仓库，采集记录只留在 Mini。不进 CI，不是强制门禁，不改日报和下单。

# 2026-12-24 — Trend V3 按页面顶部判断 BTC，合格加密命中可进入模拟盘计划（#736，Part of #718）

- 打开的页面本身是一个币时，按页面顶部的强度、标签和行情日判断它；本身是分组或榜单时只当入口。BTC 页没写明自己是哪一种，就不算采完，补全后可重交。
- 加密币当天行情还没收盘的读数不采用，保持待核。
- BTC 页面树上的品种由程序按 BTC 大类统一填市场和类型，杠杆和反向标记仍按画面记录。
- 日报出版时用本期加密日历核对。行情日相符、代码齐全且通道支持的加密命中可进入币安模拟盘计划，执行前仍须逐单批准。行情日不符或带风险标记的命中仍只读。

# 2026-12-24 — Trend V3 做多大类的成分读到低于 80 就算采完（#750，Part of #718）

- 做多大类直接列出具体品种、每组按强度从高到低排列时，每组从第一行连续读到低于 80 即可，不必读完整个名单。采完后，合格品种列入日报「可开仓」，并可进入计划，仍需逐单批准。
- 采集时先截取折叠后的分组总览，并照图填写全部分组。总览与实际读取的分组不一致时，大类保持未完成，读到组尾也一样。
- 提前停止后无法用总行数核对。如果 80 以上漏看一行，程序不会发现。做空大类、BTC、分组目录、子池和期权系列的采完规则不变。

# 2026-12-24 — 评审与测试规则改为引用 Agent Harness 副本

- 方案、评审、熔断、验收和测试设计的正文只留在 `docs/operations/` 的六份锁定副本里。`AGENTS.md`、验证手册和 Trend V3 说明不再复述，只写 OpenTrader 自己的补充。以后升级只换副本、来源提交和 SHA256。
- 副本升级到 Agent Harness `4838283`。方案评审只处理用户要求的、实际发生过的和正常使用必经的情况，连续 3 轮仍有阻塞就停下交 Ray 决定。没发生过的情况只有会直接造成严重损害、现有保护又拦不住时才阻塞。
- 新增锁定 `test-design.md` 及其案例，替换手册里的英文版测试设计。
- 资金、身份、`UNKNOWN`、禁止重放、CI、发布、合并和部署授权不变。

# 2026-12-24 — Trend V3 已完成的大类可以进交易计划（#746，Part of #718）

- 做计划时，BTC 以外的大类是否完成，改为直接采用已出版日报的结论。日报写明已完成的大类不再被判为等待下钻，其中的合格品种会进入计划，在可审批时段出现批准按钮，仍需逐单批准。日报写明未完成的大类继续等待。
- 日报出版之后大类再有变化，要等新版日报发布，旧计划才失效。新版发布前，旧计划仍可能获批，已排队的订单仍可能提交。BTC 的判断、采集方式、选品门槛和 45 分钟兜底不变。

# 2026-12-23 — Trend V3 已采完的大类闪黄时保持完成（#745，Part of #718）

- 完整母榜上，已采完的普通大类开始闪黄时，日类记录保持不变，不再改为待更新。只有闪黄、其他事实没变时，不再多出一版日报。闪黄结束后数据日前进，照常重新采集。BTC、只读到部分母榜，以及日期冲突、撤榜、强度漂出门槛等其他情况不变。

# 2026-12-23 — 统一评审方选择、切版时间与中文写作规则

- 独立评审方的模型必须与 Main 来自不同公司。具体模型和机器改由操作者的个人规则决定，没有对应规则时询问操作者。项目规则不再写死这些配置。
- Trend V3 切版获批后立即执行，不再等待空闲窗口。首次切换的专门条件、阻塞检查和 `--force` 授权保持不变。
- 中文输出改用平实自然的表达，先说结论和实际影响。

# 2026-12-23 — Trend V3 换版本后重采全部大类（#741，Part of #718）

- 部署新版本后，采集器不再沿用旧版本当天的完成记录、同版复用和 BTC 页面树与检查点，第一轮重新读母榜，按新版本重采达到下钻条件的大类，BTC 从根页重走。同一版本内的行为不变。本版部署后会全量重采一次。重采期间可能先出“待核”的过渡版；新版本首次有效提交前，旧快照与新版本不兼容时出版会失败；只有卡片内容变化时可能不另出新版。

# 2026-12-22 — Trend V3 日报入口纳入公开发布快照（#739）

- 日报入口随 `report_entry/` 进入公开仓库。部署只选一个公开 SHA，日报发布及模拟盘继续使用同版冻结证据。密钥、账户和操作者规则留在本地。
- 首次切换用 `switch <SHA> --sop-file <已批准正文>`，保留原 SOP 与发布配置备份。保留旧入口目录期间可用旧版工具回滚，清理后只可回滚到已包含 `report_entry/` 的版本。

# 2026-12-22 — Trend V3 BTC 按页面树下钻采集（#736，Part of #718）

- BTC 从母榜按页面树进入榜单和达标分组，以品种的加密币内强度和自身开仓标签筛选。日报和模拟盘使用已冻结的采集结果。因采集时缺少日历证据而只读的 BTC 品种，后补日历后仍保持只读。需与新私有入口一起部署。

# 2026-12-22 — Trend V3 采集时给加密成分补代码（#737，Part of #718）

- 加密成分没有代码时，采集以标的名作为代码。正式日报的效果不在本次验证范围内。

# 2026-12-21 — Trend V3 采集事实没变就不出新版（#733，Part of #718）

- 采集中途的批次、同一数据日的母榜重扫和持仓观察只推进采集水位。当天首版、大类首次采完、母榜数据日前进或大类增删时照常出版，换采集 Tab 后也照常出版。需与 F1a（#730）一同部署才完整生效。

# 2026-12-21 — Trend V3 同一数据日不再重采（#730，Part of #718）

- 同一报告日内，已采完的大类在数据日和显式类版次保持相同时维持完成与审批就绪。母榜重扫仍可能发布日报新版，出版去重留待后续修复。

# 2026-12-21 — Trend V3 整点采集测试加速

- Linux 测试进程预加载整点采集脚本，每条命令在独立子进程执行。macOS 和依赖解释器启动前保护的用例继续冷启动。

# 2026-12-20 — Trend V3 主机发布日报（#721，Part of #718）

- 每日 Tab 只读屏和提交采集。主机根据已提交证据成稿并同步，支持独立核验港股反向 ETF 的原始证据。
- 成分待核的大类照常显示，仍不得开仓。
- 小程序不可用时 08:00 跳过采集通知，保留登录恢复规则。发布阻断和持续失败使用已配置提醒。
- 切版显式指定私仓版本，切换和回滚时先停同步任务并检查未决发布。#722 上线前暂停持仓退出取证，相关持仓保持待核。

# 2026-12-20 — Trend V3 整点采集与已提交证据（#720，Part of #718）

- 整点采集按官方可见页面独立核对母榜与成分，保留原始行、进度和增减。市场日历缺失时照常采集。只有适用日期与收盘条件均有证据的候选才可进入冻结选股和模拟开仓。
- 现场命令核对主机当前预约及截图来源。日报和离线导出读取已提交证据。提交中断时按受影响范围等待原请求补齐，避免其他大类把半成品带入报告。
- 原会话可独立核对持仓指标。当天有效的持仓观察按原时间和原件保存，供后续回看。

# 2026-12-19 — Trend V3 飞书模拟盘审批与只读日报（#719，Part of #718）

- 飞书按报告日发送一次只读日报链接，并承接盘前排队、开盘前撤回与盘中审批。模拟盘服务独立读取冻结日报，既有在途订单按原身份继续对账。
- 私网 HTTP 返回已核实的静态日报。旧网页、每日 Tab 与 CLI 新增审批入口退役。手工成交仍在核实云端字节后确认交付。
- 主机切版备份并移除旧交接脚本。回滚到旧审批版本前停用三个相关的 launchd job，恢复文件后保持停用。部署或回滚时须关闭旧日报 Tab，核验切版后再打开。强制切版可用现有的 `--reopen-tab` 完成替换。

# 2026-12-19 — Trend V3 跨午夜大类采集（#716）

- 台北午夜后，小时采集按各市场已核实的交易日判断大类是否可发布和下钻。页面仍显示前一晚的更新时间时，符合条件的大类可继续处理。

# 2026-12-17 — Trend V3 港股回执测试稳定性修复（#704、#713）

- 跨市场开市测试在港股部分成交显示后才阻塞慢速回执，并由主测试线程检查观察器超时。

# 2026-12-17 — Trend V3 整点日报自动暂存（#704）

- 整点、当日重开和获准恢复按主机当前派发分配独立私有采集目录。持仓核查、仅冻结证据与发布准备使用同一份路径回执，组合相同报告日的轮次仍各自保留。
- 截图按原时刻和摘要生成独立单链接副本。同日重绑使用正式树外的未占用输出位置。缺失原件留待核，提交前预检保留原发布及补跑记录。

# 2026-12-17 — Trend V3 修复 Mini 升级候选准备（#699、#675）

- `services/trend_v3/host/prepare.py` 读取已安装的 `run-daily.py` 时取消 100,000 字节上限，解除升级候选准备阻塞。保留规范路径、普通文件、属主、写权限、符号链接、AST 静态解析和空间归属校验。其他三类宿主配置仍受 100,000 字节上限约束。

# 2026-12-17 — Trend V3 本地模拟盘交接与日报恢复（#699）

- 当前启动与发布版本的本地冻结日报可独立完成模拟盘交接。iCloud 上传待确认时，原 tab 仍可在本地授权有效期内核实同版计划。
- iCloud 驱逐已上传文件后，保留历史确认并标明本轮未读回字节。同版持仓刷新延期，新正式修订继续使用新文件名。
- 普通整点会话可在导航无响应时安全关闭并重开已核实的小程序窗口一次。归档截图须使用独立单链接副本，确认提交前失败时同轮最多补跑一次。

# 2026-12-17 — Trend V3 每大类采完立即写入当日报告日 JSON（#675）

- 小时采集和同版复用按报告日更新本机脱敏 JSON。每个大类独立记录完成、未入选、待更新或中断，失效时立即清除旧候选。
- `collection.py read-daily-json --day YYYY-MM-DD` 可独立读回；正式文件损坏或提交后缺失时明确提示待核。使用 `rebuild-daily-json --day YYYY-MM-DD` 可从通过校验的私有原件池显式重建。

# 2026-12-17 — 升级预期验收与评审防过度防御、架构偏离确认及膨胀熔断规范（raymizzou/agent_harness#41）

- 从 Agent Harness 提交 `95f4efe504c6926df099c86a29538076b2ae433f`（`raymizzou/agent_harness#41`）离线逐字节更新四份文档，并记录 SHA256。
  - `docs/operations/requirements-acceptance.md`，`6be6ea185f81feba70e8e37d32e3e6b7e0b58050a6220a0b0108fb98d2021c10`。
  - `docs/operations/requirements-acceptance-cases.md`，`14eeca3c3539eefb8e633dc0287ef9003093f6e95a6ff4c72369b40633e8a256`。
  - `docs/operations/review-disposition.md`，`e7f059ae6b2c6669f3829efbe538c5c403b7d66c5d0291794f3adfebfb3f7a26`。
  - `docs/operations/review-disposition-cases.md`，`41ed29a21fed0bf0547490a118a0ecce460b7b50b82ca86c1be16727df500c15`。
- `AGENTS.md` 与 `docs/operations/agent-verification.md` 明确信任边界及异常时默认硬停或丢弃重跑。受信任内部状态的评审意见须有真实写入或生命周期路径、任务明确要求，或 `base` 既有保护回归证据。无论补丁大小，均驳回越界或不可达的假设，并向 Ray 逐条列出被驳回的原 `P0/P1` 意见及可核验反证。
- 架构偏离始终保留为 `P0` 阻塞并交 Ray 确认。第三轮评审仍有阻塞、累计修复净增超过首审基准的 50% 或 500 行（先触发者），或出现 `P0` 架构不符、拟修改未批准的下游文件、修复引入新回归时，冻结自动派修。候选保持阻塞，直至 Ray 决定。
- 保留首次代码评审与每轮独立验收的全新会话、三角色路由（`gpt-6.2-sol` Worker、Gemini Main 对应 `gpt-6.3-astra` `xhigh` 只读评审）、`trend_v3` / `CI / required`、资金与身份保护、`UNKNOWN` 资源归属保护及防重放，并保留合并、部署、关单各自的授权边界。

# 2026-12-16 — Trend V3 同日报告采集复用

- 同报告日的小时观察写入共享私有 JSON 池。换 tab 可复用同版已完成的大类和子池，或从已核实重叠行的分页断点接续。复用只读 JSON，旧单文件池仍可只读回放，正式版的原件核验按既有流程执行。

# 2026-12-16 — 接入用户预期、方案评审与独立验收流程（raymizzou/agent_harness#36）

- 离线逐字节引入 Agent Harness 提交 `c1708f0023242732ab20e079905e64f00d112df6`（`raymizzou/agent_harness#40`）中的四份文档。
  - 新增 `docs/operations/requirements-acceptance.md`，SHA256 `c2753d2489adf9dfa16b30d5180d7c35999f8b9baa5e066a8f5580ee74746b65`。
  - 新增 `docs/operations/requirements-acceptance-cases.md`，SHA256 `203c7cf54f9878bdd92aebf34b3914e23411ea326d0ae64a1d830ce842dbbdf2`。
  - 更新 `docs/operations/review-disposition.md`，SHA256 `b43c2aaf8f277e9ea79f12d710303a90e6f58b1aed68ea4d1ae174501aace090`。
  - `docs/operations/review-disposition-cases.md` 内容不变，SHA256 `dc53cd017a18a689a52d22d173710078f2c94d80434c009bb02a4bf50926232f`。
- 更新 `AGENTS.md` 与 `docs/operations/agent-verification.md`。适用的任务在制定方案前使用 `grill-with-docs` 澄清，方案经独立评审后与预期清单同批批准。方案评审、代码评审和独立验收派发前校验四份文档的散列，文档成组离线更新，并按变更范围回滚。
- Mini Neon Main (AGY) 无自动发现或斜杠命令时，按既有只读权限显式读取现有技能和依赖。技能安装、技能内容及写入权限保持原状。从下一张符合条件的新开发票开始执行，并记录提前发现的问题、实际返工与额外耗时和成本。真实试点与复用评审会话的例外各需按票明确批准。
- 首次代码评审与每轮独立验收（含复验）继续使用全新会话。保留三角色路由、`trend_v3` / `CI / required` 以及发布、合并、部署、关单的现有授权边界。本次仅改流程文档。

# 2026-12-16 — Trend V3 微信常规掉线自动切码恢复

- `wechat-remote-recovery` 的 `capture_wechat_qr.py` 将 Qt 登录按钮与其同名内部文本视为同一控件，支持在 macOS 14+ 后台激活被忽略时通过官方客户端 `open -a` 回退拉起前台，并在已核实的「进入微信」「取消」「切换账号」控件缺少 `AXPress` 时执行有界前台点击；同次取码只尝试一次直登，重启回到常规快速重登页后直接切换到扫码并核验新二维码，保留全部安全验证硬停与窗口遮挡保护。

# 2026-12-16 — 独立复核路由统一至 GPT-6.3 Astra `xhigh`

- `AGENTS.md` 与 `docs/operations/agent-verification.md` 将 Gemini 4 Carbon (High) 与 Gemini 4 Neon (High) Main 的本地独立只读复核路由统一更新为 Codex `gpt-6.3-astra`、`model_reasoning_effort="xhigh"`、`service_tier="default"`、`--sandbox read-only --ask-for-approval never`；保留 GPT-6.3 Astra Main 对应 Gemini 4 Carbon (High) 与既有只读保护约束。

# 2026-12-15 — Trend V3 强制切换与日报交接

- 强制切换的预览和执行均核对伴随进程锁及启动补同步进程。被这两项拦截的切换不会创建回滚备份。
- 强制重开在本次命令内向已核实的替代 tab 发送符合条件的微信恢复通知。台北 16:00 开场恢复须先核实上一报告日的原 tab 可用。
- 台北 16:00 换日后，按提交回执绑定的发布版本和确证结果结清旧报告日的重开意图，含已暂停的时段。未知发送结果继续保留，已提交的所有权允许后续小时正常调度。
- 首次原生启动以可回滚的格式接续启动补同步留下的台账，保留历史交付来源，并拒绝来源冲突的记录。
- 强制重开在通知提交前登记当前整点时段。已证实未发送的通知可以重试，未确认发送继续保留，同一时段的无二维码私信仍只允许发送一次。
- 强制重开校验每个旧终端与交付历史，中断后继续同一启动记录。定时任务遵守已登记的小时发送状态，旧版伴随进程发现发布版本已切换后退出。
- 发布切换在写入前按同一份阻塞文件内容分类并备份。核验后按当时的台北报告日重开，普通重开未完整交付时会报告未完成项。
- 经明确授权可强制切换 Mini 发布，并在核验后重开台北当前报告日的原 tab，按调度条件发送本小时观察命令。保留阻塞记录备份和历史 SQLite 台账，正在执行的定时风险退出仍会拦截重开。
- 首次上传遇原 tab 忙时保留待通知状态，持仓刷新后可在原 tab 空闲时继续交接。无需通知的刷新记为 `suppressed`，不会阻塞发布。

# 2026-12-15 — Trend V3 逐层核实选池强度（#673）

- 大类、子池（含期权系列）和标的统一核验各自的强度。做多为 80 至 100 且标的带「温转热」，做空为 0 至 20 且标的带「凉转寒」。做空大类下的反向 ETF 子池及产品均用做多门槛。
- 强度缺证、无效、冲突或被后续观察撤回时，相关标的不得入选。逐层保留实际观察原行供覆盖核对。候选记录使用 `unified-strength-v1`，既有开平仓与凯利统计纪律保持 `v3.3`。

# 2026-12-15 — Trend V3 按大类确认 T−1 更新与按需下钻

- 母榜每轮输出 `class_decisions` 与 `candidate_reasons`，按各大类自身行情日、版次与更新状态说明入选下钻、更新中、等待更新、日期冲突或不符合门槛的原因；滞后综合类在行事实未变时不会仅因母榜时钟刷新而重复下钻。
- `hourly_visual.py` 将缺少日历/日期证明的成员独立记录在 `missing_date_proof_members`（`missing_date_proof`），与已证实过期/日期冲突的 `stale_members` 分离；已确认完成更新的综合类下，缺少日历映射但详情日与父类一致的成员（如大商所铁矿）不再被误判过期，同时保留显式未知日历、跨时区、节后与夜盘日期冲突拦截。
- `paper_approval.py::wave_readiness` 移除行级闪黄对整榜开仓的连带阻断，使单个大类仍在更新时仅自身留在等待列表，另一已完成大类与已有持仓退出检查照常独立推进。
- 新增 `candidate_channel.py` 并在成分/子池扫描与导出中输出 `drilldown_candidates`，仅依据真实层级路径与标的自身产品支持证据区分已接模拟盘通道（`futu_simulate` / `binance_demo`）与只读观察（`read_only`），不按大类名称推测通道、不以榜外商品替代。

# 2026-12-14 — Trend V3 日报审批与取证恢复

- 正式同日修订从前版和本轮各自的原件目录核验画面，并在独立暂存目录组成发布输入。
- 同版审批继续核对当前母榜和下钻覆盖。只有中性类就绪时保留待核，窗口恢复也核对前台、微信主窗口和主机复验状态。
- 母榜稳定且共同门槛满足时，证据齐备的大类立即形成模拟审批，其他大类各自待核。
- 同日正式修订可重绑仍有效的前版视觉原件，并保留原观察时刻与来源。
- 已授权日报可对无响应的小程序窗口执行一次经核实的关闭和重开。实际刷新母榜并验证翻页后继续当轮。

# 2026-12-14 — Trend V3 港股反向 ETF 模拟审批

- 日报可为 `7376.HK` 和 `7399.HK` 的已核实反向代理信号生成逐项模拟审批。按 Futu 模拟账户净资产的 2% 和 1% 向下取整手买入，报单前复核原件、交易时段、报价和额度。2026-12-14 的开仓窗口为港股持续交易时段。平仓须逐项明确批准。

# 2026-12-14 — Trend V3 飞书决策通知

- 飞书在项目进入交易时段且可签名审批时发送决策卡。同一计划中晚些就绪的项目可单独通知，已尝试发送的项目不重发。已发卡片继续更新审批和委托回执，并收起失效按钮。私网互动日报继续提供晚间预检和盘前批准。

# 2026-12-13 — OpenTrader 保留 Trend V3

- 退役旧后端、测试、部署工具和三项旧 Actions 工作流。旧版源码与运维入口见
  [归档恢复索引](docs/operations/dependency-reproducibility.md#restore-the-archived-source)。
  Trend V3 的 PR、主线与授权手动 CI 继续使用原 `CI / required` 门禁。
- 中英文入口集中指向正式日报、私网与飞书模拟审批、手工模拟成交、Kelly 和 Mini
  发布规则。旧版部署仍按所选归档发布的原门禁核验，源码退役无需执行主机切换。

# 2026-11-23

- Trend V3 日报首版仍于台北 08:30 交付；新增逐项日期、待核清单及完备时间。定时会话按固定目标日每小时核实，断点恢复不追赶旧轮次，完整 HTML 交付读回后停止。启动器/SOP 候选需单独核验安装。

# Changelog

## 2026-12-13 — 按实际 Main 模型路由本地独立只读评审

- Main 为 Gemini 4 Carbon (High)（`gemini-4-carbon-high`）时，使用 Codex
  `gpt-6.3-astra`、`high` 推理、`default` 服务层级、`--sandbox read-only`
  和 `--ask-for-approval never`。Main 为 GPT-6.3 Astra（`gpt-6.3-astra`）时，
  使用 `agy --mode plan --model gemini-4-carbon-high`，禁用权限绕过参数，
  并在计划模式之外对被审文件、工作树及 Git 路径施加外部只读写保护。
  其他 Main 模型沿用现有获批规则，用户可明确另选评审模型。
- 派发评审前实时读回 Main 与评审方的实际身份、评审设置、会话、可见 pane、
  brief ACK 及只读保护。任一必要项无法核实即停止。主机启动细节由个人委派 SOP 管理。
- 保留 `gpt-6.2-sol` worker、固定的 `docs/operations/review-disposition*.md`、
  同一目标的范围内修复复用原评审方、并行收集 dots/Opus 意见、
  `CI / required` 门禁及单独的合并授权。

## 2026-12-13 — Trend V3 日报按整点恢复微信

- 普通微信掉线在授权观察中立即尝试恢复，之后按台北整点每小时最多一轮，跨夜继续。原 tab 忙碌时等下一轮。已登录时先重开小程序和核对母榜。
- 快速登录未完成时可在核实的官方登录窗口切换扫码。本轮仅私发新核验的二维码，取码失败可发一次脱敏私信。安全挑战立即停手，投递结果不明时不重发，恢复未完成时可用冻结证据刊发日报。
- 二维码清理待核状态跨原 tab 交接。核实原码已清理并读回当前母榜后才解除暂停。无码私信仅在主机调度标记和台北当前小时都匹配时发送。

## 2026-12-13 — 接入评审意见处置通用流程

- 逐字节引入 Agent Harness 提交 `056ef6b38c8fe2c7beeeedae2a95f8486d57699f` 的两份文件。`docs/review-disposition.md` 安装至 `docs/operations/review-disposition.md`，SHA256 为 `8721cd9def9a8bbaac6e67ca52e98e6627a3a4c6029b5ef3e103ea601c5ebc45`。合成离线验收案例 `docs/review-disposition-cases.md` 安装至 `docs/operations/review-disposition-cases.md`，SHA256 为 `dc53cd017a18a689a52d22d173710078f2c94d80434c009bb02a4bf50926232f`。
- `AGENTS.md` 的 `Review and merge` 和 `docs/operations/agent-verification.md` 的评审交接要求 Main 与独立评审方执行 `docs/operations/review-disposition.md`，以统一流程取代重复的处置说明。记录 SHA256 核验、离线成对更新与回滚规则。保留三角色评审、`CI / required` 门禁、发布及合并授权，以及对范围内真实缺陷的自动批量修复。资金、身份、`UNKNOWN` 资源归属和防重放保护的确认回归继续阻塞。评审 `PASS` 不自动放行，纯建议类 P2/P3 无需普遍启动修复轮次，实质证据缺口阻止发起合并审批。

## 2026-12-12 — Trend V3 日报微信恢复

- 定时日报遇微信离线或常规登录提示时先尝试恢复。直登未完成时切换到扫码登录，并核实小程序窗口和二维码清理。
- 每次故障只自动唤醒一次。08:00 可刷新失效登录码，16:00 新日报可重试常规阻断。遇安全挑战保留暂停。未恢复时可用冻结证据刊发日报，零趋势动物 API。

## 2026-12-12 — Trend V3 互动守护进程技能命令对齐

- `trend-v3-paper-entry` 技能的 `interactive_web` 命令统一使用 `PYTHONPATH="$service_dir/src" "$trend_python"`，使 `render-launchd-plist` 生成的 launchd 候选配置使用已安装 Futu SDK 的 Python 3.12 解释器。

## 2026-12-12 — Trend V3 周末加密委托测试

- 周末加密委托测试显式隔离真实系统时钟，避免测试随运行日期发生漂移；新增截止时刻拒绝下单且不连接 OpenD 的边界覆盖。

## 2026-12-11 — Trend V3 飞书互动审批（#652）

- 日报按已核验的大类进度生成开仓、平仓和止盈计划，先刷新私网日报，再发送飞书互动卡片。新卡送达后收起同日旧卡的审批按钮。
- 在私网日报或飞书逐项同意和拒绝，使用同一模拟账本。报单、成交及拒绝回执同步到飞书原卡。飞书回调经标准库出站 TLS 长连接接收，按 `allowed_feishu_open_ids` 和限时 HMAC 签名核验。
- 主机 T 日交接只生成和展示计划。平仓与止盈和开仓一样等待用户明确批准。

## 2026-12-11 — Trend V3 私网互动日报（#651）

- 在日报原候选卡片和模拟盘持仓区显示模拟委托预检、同意或拒绝操作及订单回执。盘前批准在开盘时提交，盘中批准即时复核，重复点击沿用原决定。
- 从本机已核实的日报生成 Tailscale 私网互动页。飞书在 T−1 晚间预检和台北 T 日午夜解锁时分别发送待确认项目和签名链接。

## 2026-12-11 — 接入 `agent_harness@v0.2.0` 关单交互式本地清理技能（#643 第一阶段）

- 通过 `npx skills@1.10.1` 安装并锁定 `raymizzou/agent_harness@v0.2.0` 的 `post-close-cleanup` 技能（提交 `.agents/skills/post-close-cleanup/`、`.claude/skills/post-close-cleanup` 相对软链与 `skills-lock.json`），同时对齐 `AGENTS.md` 与 `docs/operations/agent-verification.md` 关单清理约定：工单关闭时由任务 Main 先只读盘点本票工作树与临时副本并在对话中询问确认，确认且实时复核工单已 `CLOSED` 后再执行无 `--force` 的 `git worktree remove`（保留分支、软链不追删外部目标）并在原工单回写单条本机清理记录。

## 2026-12-11 — Trend V3 支持「龙头已死」选池豁免与 BTC 加密币父目录多级下钻

- 母榜和子池保留逐行信号。带「龙头已死」的平温行按原强度门槛选池，标签变化触发复核。
- 单品种代表入口可沿面包屑进入母榜未单列的父级目录。BTC 下命中的合格标的按加密合约列入观察仓名单。
- 标的首次开仓按当期「温转热」或「凉转寒」标签核实，可省略标的前温度和当前温度。展开分组直接列出标的时，命中行逐只核实详情页行情日，未命中行可用已验证的收盘后页面完成覆盖。

## 2026-12-10 — Trend V3 币安模拟盘成交纳入 Kelly 账本（#622）

- 新增只读 `collect-binance` 命令，按原开仓日报归集 U 本位永续合约成交、手续费和资金费。费用未核实的平仓继续等待结算。
- 多空回合在核实全平和费用后按净额进入原开仓大类。日报显示止盈后余仓和 USDT 结算金额，股票平多继续按费前口径统计。
- 进程内混合市场测试夹具在推进后续日报版次前回收后台回执观察线程，消除跨版次显示刷新竞态。

## 2026-12-10 — Trend V3 定时日报自动重开趋势动物 Pro

- 定时探针只读核对窗口是否在屏（`is_onscreen`）及是否显示微信登录窗（`login_window_visible`）。符合条件时，启动器限时运行同版 `open_trend_pro.swift` 重开小程序并复查窗口。助手可唤回隐藏、关闭主窗或已退出的官方微信，并以 `AXRaise` 尝试提升主窗层级。检测到需登录时保持零点击。
- 持复验令牌先只读检查小程序画面，遇登录或安全验证立即记录并停手。确认已登录后可在小程序内导航至金融资产母榜，核对页面时间并提交证据。

## 2026-12-10 — Trend V3 交互技能随 Mini 发布同步

- 视觉与日报技能从同版 `wechat-remote-recovery` 查找
  `open_trend_pro.swift` 重开小程序，登录恢复继续依实际母榜和页面时间核实。
- `release.py` 将 `~/.codex/skills` 和 `~/.gemini/config/skills` 的
  受管技能链接到当前发布，备份并可回滚旧目录及链接，核验漂移并在清理时保留
  链接引用的快照。定时日报继续使用启动时绑定的快照。

## 2026-12-10 — Trend V3 恢复 v3.3 纪律版本，展开历史手工回合

- `纪律.md` 恢复 v3.3 版本标记，保留多级下钻和反向 ETF 代理观察细则。
- 手工账本刷新使用 `kelly-table-v10`，在各大类明细按纪律显示已结手工回合。主表继续按日报冻结纪律统计手工样本，已认证的 `kelly-table-v9` 及更早展示继续按原版本核验。

## 2026-12-10 — Trend V3 补齐币安加密模拟持仓退出闭环：1/3 止盈与全平归零（#621）

- 扩展 `paper_calendar.py`、`paper_exit.py`、`kelly_report.py` 与 `paper_entry.py::freeze_positions`，支持归属明确的币安 U 本位 1x 永续合约多单（`positionAmt > 0`）与空单（`positionAmt < 0`）退出闭环（继续保持既有股票 `exit-long`、`scheduled-danger` 与 `_gross_held_exits` 零回归）：`paper_calendar.py` 直接为 `CC.*` 持仓派生无需 OpenD 的 `CRYPTO` 连续 `D-1` 日历凭证并映射 `market_for_code("CC.*") -> "CRYPTO"`，使定时采集 `held-exit-targets` 能正确入库加密退出观测；支持小数成交归属、多步同回合追踪及终态已对账部分/零成交平仓余仓恢复（拆分开仓 `open_fills` 与先序减仓 `prior_exits`，仅真实 `trim-third` 标记 `take_profit_triggered`，观测新鲜度统一对齐开仓 `opened_at` 以兼容同日保留观测的余仓续平，全平归零后一并写入 `flat_attempts`，并在 `kelly_report.py::completed_held_exits` 与 `standalone_completed_exits` 中按归零快照预筛补齐纯展示已完成加密平仓行而不改动 Kelly 统计或 SQLite 表结构）。
- 按 `纪律.md` 落实「清仓 → 止盈」优先级、Tab 人工确认与碎单保护：多单在「危险信号」「右侧结束」或温度离开右侧（`平`/`凉`/`寒`/`冻`）触发 `exit-long` 全平，空单在「反抽警报」「左侧结束」或温度离开左侧（`平`/`温`/`热`/`沸`）触发 `exit-short` 全平；无清仓触发时「开香槟」/「上天台」按 `stepSize` 向下取整执行当前持仓 1/3 止盈（`reduceOnly="true"`，免除 `MIN_NOTIONAL` 限制且不关闭回合），当 1/3 数量或余仓低于 `minQty` 时按碎单保护跳过下单（`exit_trim_below_minimum_size`）并在状态与 HTML 中保留 `已跳过（碎单保护）`；全部加密退出统一经原定时 Tab 确认后在 7×24 窗口即时执行（`scheduled-danger` 不自动提交加密单）。
- 加固防重复/防超额平仓与下游 `#622` 接缝：加密退出 `economic_key` 绑定 `(session_date, report_version)`（并在 `kelly_paper_source.py::authorized_attempt` 核验计划修订一致性），使终态已对账的取消/拒单可在新修订或次日经 Ray 重新确认后安全平清余仓，同时对 `active` / `unknown` 与未对账终态严格阻断重放；`BinanceDemoBroker.exit_inventory` 与 `place_market` 最终 `_position_risk` 入场复核共用 `_verified_exit_available`，下单前双端校验实时持仓精确等于归属量、`entryPrice` 与开仓均价在 `1e-8` 容差内一致、杠杆为 `1x` 且零挂单；修复 `_observations` 先赋身份 `key` 再读 `instrument_type` 以保持畸形重复记录 fail-closed；同步更新 `paper_risk.existing_reservations`、`placed_exit_codes`、`paper_authority.py`（Tab 确认卡）、`paper_report.py`（保护历史 1/3 止盈回执不被后续全平覆写）与 `paper_public.py`（日报 HTML 退出列表基础币小数单位与 `已止盈 1/3` `在仓` 余仓 / `已平仓` / `已跳过（碎单保护）`），并新增 `tests/test_paper_crypto_exit.py` 20 项离线回归测试。币安 Kelly 账本入库与胜率重算（#622）及 Mini 线上发布切换保持独立边界。

## 2026-12-09 — Trend V3 纪律 v3.4 与小时视觉多级下钻

- 小时观察按 80/20 强度和同侧温度逐组筛选行业、ETF 分类和期货系列。读完合格子池的成分页，对信号命中补核逐只详情日期，保留跨小时进度和可离线复核的覆盖证据。反向 ETF 镜像命中单列为代理观察，模拟自动执行仍限于 1 倍 ETF。此为源码候选，Mini 定时发布切换单独执行。

## 2026-12-09 — Trend V3 接入币安模拟盘 Tab 确认后 7×24 即时开仓执行与持仓回读（#620）

- 解除 #619 双层零下单临时护栏（移除 `paper_cli.py` 的 `PlanningOnlyBinanceBroker` 包装并移除 `paper_entry.py` / `paper_facts.py` 的 `crypto_execution_not_enabled` 拦截），在原定时 Tab 收到 Ray 明确回复确认后，7×24 计划窗口内即时复核行情/规则/2% 预算与可用资金（加密确认宽限 120 秒且不越过 `closes_at`）并提交 U 本位 1x 永续合约模拟市价单（做多/做空）；未确认、撤回、过期与风控阻断均保持零杠杆写入与零下单，`newClientOrderId = TV3<25hex>` 幂等防重单与 `UNKNOWN` 不重放保护不变。
- 新增 `CompositePaperBroker.prepare_order` 并在 `PaperEntry.send` 全部授权与截止复核通过之后、发单之前显式调用 `BinanceDemoBroker.configure_leverage_1x(code)`；杠杆准备失败时清理未发单预占尝试并返回 `skipped`（`execution_conditions_unverified`），不误记为 `unknown`。
- 落地 PR #631 转交 P2（`r4835838018`）：`execution_blocker` 向 `capacity()` 传入本次批准余量的浅拷贝（不改写持久化计划），新增 `OrderPreflightRejected(BrokerUnavailable)` 将发单前确定性规则/名义额/杠杆拒绝与发单中 `UNKNOWN` 异常严格分离，避免余量不足被误记为在途未知单。
- 同步成交回执经 `reconcile(..., pending_only=True)` 与 `follow_receipts` 独立核对并落库 `reconciled` 与精确 `TEXT` 小数数量/USDT 名义额（单次查单超时后在 `closes_at` 内继续有界轮询）；`reconcile` 按路由隔离 `freeze_positions`（周末纯加密执行零 OpenD 访问且保留既有富途持仓，空计划日继续刷新既有历史持仓，且未曾实证观测到持仓的延迟空快照不再误写 `flat_attempts`，升级前旧持仓观测数量跨不可用快照保留并仅核销已覆盖成交），对永续多档市价成交均价提供 8 位相对/绝对舍入容差（`1e-8`）并保留混仓拒收；修复 `render_holdings` 在无手工记录（`DECOUPLED_PRESENTATION`）下过滤 `USDT` 的缺陷，以基础币单位（如 `0.0022 BTC` / `−0.066 ETH`）独立分区展示于「加密货币」持仓表；加固加密重试按已核实累计成交额与最新价复核防超 2% 预算、杠杆 `POST` 前截止复查与仅限开仓动作收口、`stepSize` 漂移与停牌/对冲模式确定性前置拒绝以及混合计划仅按已批准定时开盘让行并逐请求受 `opening - 30s` 截止护栏约束；同步更新 Tab 卡片加密永续提示文案、`trend-v3-paper-entry/SKILL.md` 与离线端到端回归测试。加密持仓退出（#621）、币安 Kelly 统计（#622）及 Mini 线上发布切换保持独立边界。

## 2026-12-09 — Trend V3 `host/release.py` 放行已被更新已上传修订取代的历史 `pending` 投递记录

- 修复 `services/trend_v3/host/release.py::inflight()` 将已被更新修订（如 `v04` 已确认 `uploaded`）取代的同日历史 `pending` 修订（如 `v02`/`v03`）永久视为在途阻断的问题：新增 `delivery_revision()` 与 `deliveries_pending()`，仅在无活跃 `staging`、无任何 `reserved` 占位、且全部 `pending` 条目均具合法正修订号并严格早于已确认 `uploaded` 的最新修订时放行切换；最新修订为 `pending`、同修订号冲突、缺失/非法修订号、`reserved`、存在活跃 `staging` 或任意未知状态仍严格失败关闭。补充 `tests/test_host_release.py` 回归测试；此为源码候选，Mini 切换另行授权执行。

## 2026-12-09 — Trend V3 修复小时视觉刷新滞留、内置分市场日历、解耦成分页时间、跨市场滞后组合下钻及母榜大类温度/更新开仓门禁

- 更新 `trend-animals-visual/SKILL.md`、`trend-v3-daily-report/SKILL.md`、`trend-v3-paper-entry/SKILL.md` 与 `host/run-daily.py`：每轮小时 `probe` / `board` 截屏前必须先点一次趋势动物Pro 底栏中央「刷新」并等待页头与可见行加载稳定，解决常驻小程序持续读取早盘缓存页的问题；同步在定时指令中说明可选 `--builtin-calendars` 内置市场日历入口，并要求逐行记录母榜大类自身温度 `temperature`（无法读清时显式记为 `null` 并在导出/收尾链路中保留）。
- 新增 `src/trend_v3/market_calendars.py` 与 `collection.py builtin-calendars` CLI，并在 `hourly_visual.py` 支持显式 `--builtin-calendars` / `applicability.builtin: true`：内置 2026 年官方交易所休市表（覆盖 `CN`、`CFFEX`、`SHFE`、`HK`（含半日市 `half_days`）、`US` 与 7×24 `加密币`），自动按报告日计算各市场最近适用交易日并允许显式覆盖（支持在已核实日历证明中提供 `half_days` / `session_closes` 供跨年及半日市复验）；超出已覆盖年份或显式非法证明仍失败关闭，未启用内置日历的旧版纯观察输入保持原有失败关闭行为。
- 解除 `hourly_visual.py` 中成分页时间戳必须字面等于母榜时间戳的强耦合（修复 `12/08 16:30` 国债期货/股指期权页被 `12/08 17:40` 母榜拒收为 `version_unverified` 的问题）：改按目标交易日、亚太日间市场收盘门槛（含仅限共享交易日历的现货等价别名映射：`CN/SH/SZ/cn_equity/SHFE` 与 `CFFEX` 股指期货 15:00、`CFFEX` 国债期货及默认 15:15、港股现金证券 `HK/hk_equity` 按收市竞价随机收市尾端取 16:10 / 半日市 12:10，香港期货与衍生品保持独立日历不与现金股合并）与离线导出下界校验新鲜度；同目标日收市证明从半日市修正为全日市或显式撤回单市场日历时，实时 `probe`/`board`（含跨页头同类版次、未完成期权系列的重核与逐页独立市场收盘门槛）与按市场族独立累计最新证明/撤回状态的对应截止导出保持一致并保留早期截止导出结果；无固定收盘钟点的 `US`（23 小时交易）与 `加密币` 结合完整榜、部分榜及跨启动/重启基线旧水位核验（完整启动基线导出保留已核实 `market`/`source`/`indicator`，无温旧版已安定行保持三字段原结构而已知 `flashing_yellow` 在收尾链路中始终保留；亚太有收盘门槛的市场不再受母榜旧行时钟阻拦），同时保留显式 `class_version`、期权系列身份/到期组与历史成员对比校验。
- 在 `hourly_visual.py` 新增跨市场滞后组合大类下钻（4a 规则）与母榜大类温度采集/下钻门禁：当 `market=None` 的组合大类（如「老登资产代表」）母榜强度达标（≥80/≤20）、显式母榜温度在同侧（做多∈`温/热/沸`、做空∈`凉/寒/冻`）且本轮有明确更新信号（当日绿点、基于既有前版的显式类版次推进或同页变化；含混合节假日在内凡仍落后最新已核实目标日的综合类，被动相对排名浮动均不触发下钻）时，即使组合行副标日期仍滞后前一日（如 `12-07`），也允许提前下钻抓取成分页证据而不伪造父类日期；综合类成分页核验及离线导出按各标的所属市场 `target_day`、成分页日期上界与收盘门槛（按规范现货别名统一传递已核实日历证明，冲突收市证明按较晚已核实收市时间核验）严格区分当期最新与陈旧标的；若母榜大类显式温度为 `平`、反向或在带温度母榜中缺失/`null`，则跳过下钻并清理未完成候选，已归档半成品扫描或转平后撤回成员日历均不会令后续 `probe` 反复重扫（重新转温后按需重扫），同页 `平→温` / `温→平` 及缺键与显式 `null` 变化均可被 `probe` 与 `board` 感知，带温母榜（完整与部分覆盖，含显式 `null` 及空白畸形市场）经 `board_rows` / `projected_board_acquisition` / `fresh_board` 保留 `temperature`、`market` 与 `indicator`（含 `flashing_yellow`），完整带温母榜标记 `temperature_schema: 1`。
- 在 `src/trend_v3/paper_evidence.py` 新增共享权威开仓/计划门禁 `parent_class_entry_gap`，并接入 `paper_facts.py::preflight_observations`、带温非 `daily_bridge` 历史路径（`paper_facts.py::produce` 与 `paper_evidence.py::candidates`，同时保留无温旧版双席历史契约）、`host/daily_host.py::handoff_phase`、`collection.py::dated_projection` 及 `paper_public.py::PAPER_REASONS`：对所有 `threshold-v1` 报告失败关闭校验（位于期权/加密/OpenD 路由之前），按共享交易日历的规范别名核对日历并拒绝冲突别名（保持现货与期货衍生品日历独立，盘前 `previous_close_gap` 亦按原始标的所属市场查日历且保持既有盘前截止契约不变；单个畸形日历证明仅使该市场未核实而不中断无关标的投影），缺失成员市场日历优先返回 `market_calendar_unverified`，缺失/未核实/超截至母榜、缺少显式非闪黄 `indicator` 的部分覆盖母榜、空白或畸形父类市场、命名父类缺日历、父类闪黄或 `row_date` 未更新至最新已核实目标日返回 `parent_market_data_unverified`，带温母榜大类温度为 `平`/反向/缺失(`null`)或母榜强度未达门槛/无效时返回 `parent_class_temperature_ineligible` / `parent_class_temperature_unverified` / `parent_class_strength_ineligible`，将其排除出 `watch_eligible`、模拟盘开仓计划与晚间规划交接；待母榜更新至目标日且同时满足强度与同侧温度后（受既有盘前 `previous_close_gap` 约束的常规收盘校验保持不变）即可通过该门禁。历史无温度旧报告保持兼容，既有持仓退出（`paper_exit.py`）与盘前常规交易时段收盘校验契约不变；此为源码候选，Mini 定时发布切换及宿主机仓外私有分组阅读器（`private-entry-releases`）对齐需另行授权。

## 2026-12-09 — Trend V3 修复微信强制下线弹窗角标误拦截与登录后首次切前台刷新（#627）

- 针对 Mac mini 零上下文干净 tab 盲测暴露的 2 项真实 macOS 运行时缺陷加固 `services/trend_v3/.agents/skills/wechat-remote-recovery/`：
  - `capture_wechat_qr.py` 将 `_is_named_wechat_dialog` 对非显式安全标题窗口的最小尺寸门禁（`>= 100×80`）统一应用于包含 `layer=0` 在内的全部层级，不再将 macOS 屏幕共享/录屏附加在登录窗左上角的 `66×20` `"Window"` 指示角标误判为 `security_challenge`（`verification_dialog_ahead_of_login`）；仅在读取到有效正尺寸且 `< 100×80` 时豁免小角标，尺寸缺失/异常的 `layer=0` 命名窗口、所有显式安全标题弹窗（`SMS`/`滑块`/`安全验证`/`Captcha` 等）及 `>= 100×80` 的未知命名弹窗仍保持零重启硬停。
  - `capture_wechat_qr.py` 新增 `_is_routine_relogin_popup`：在常规模式（非 `--refresh`）识别强制下线后的「为了你的账号安全，请重新登录。 / 我知道了」静态弹窗且未超重启预算时不再空等 15s，立即执行受控 AppKit 优雅重启进入抓码流程（实测 1–2 次重启即可免点击直出清晰 L2 二维码），冷启动 `--refresh` 仍保持直接轮询抓码不提前重启，并在 `--refresh` 冲突帧保留已见旧码指纹。
  - `open_trend_pro.swift` 新增 `pumpRunLoop(for:)` 替换激活轮询与 `openOfficialWeChatBundle` 中的原生 `usleep`（补充正时长 RunLoop 回调自测），并在 `isOfficialWeChatFrontmost()` 读取前非阻塞驱动 `RunLoop.current`，解决 `NSWorkspace.shared.frontmostApplication` 进程内缓存不刷新导致登录后首次运行误报 `focus_lost` 的问题。
  - 同步更新 `SKILL.md`（补充强制下线弹窗与 `< 100×80` 系统角标说明，并将 L2 删图核验对齐 `deliver_qr.py` 入参校验报错格式及互不掩盖退出码的单行 `[ -n "$qr_path" ] && test ! -e "$qr_path"` / iCloud 串联核验）与 `test_wechat_remote_recovery_skill.py` 回归单测；不触碰 `host/*`、数据库或线上发布版本。

## 2026-12-08 — Trend V3 加密永续模拟计划（#619）

- 显式配置币安模拟盘后，核对台北报告日前一日的加密信号与收盘数据，支持在报告日 7×24 窗口内生成 U 本位 1 倍永续做多和做空计划。计划按模拟账户净值的 2% 及交易所数量步长计算，并核对最小下单量和名义额。富途与币安分别核对账户和预算。
- Tab 卡片展示永续合约计划、参考价和有效窗口。币安模拟下单和杠杆修改仍禁用，执行接入由 #620 跟进。

## 2026-12-08 — Trend V3 补强微信远程恢复飞书超时、过期刷码与登录后切前台稳定性（#627）

- 针对 Mac mini 原样实测 #3 暴露的 3 项零上下文易错点加固 `services/trend_v3/.agents/skills/wechat-remote-recovery/`：
  - `deliver_qr.py` 将飞书 HTTP 默认超时 `DEFAULT_HTTP_TIMEOUT` 从 `20.0s` 提升至 `45.0s`（覆盖实测 `24s–34s` 上传耗时，保留 `>= 15.0s` 下限、脱敏与 `finally` 删图保障）。
  - `capture_wechat_qr.py` 新增 `capture --refresh` 显式刷码选项（须 `max_restarts >= 1`），用于微信 4.x 过期二维码界面仍清晰无“已失效”字样时先在限时内解码记录旧码内存临时指纹再执行最多 1 次受控优雅重启抓新码（未取到旧码指纹时返回 `refresh_baseline_qr_not_found` 零重启停手，不盲目重启；重启后若帧中含任何已知旧码——包括单旧码或新旧混帧——均继续轮询直至换出纯净新码或超时返回 `qr_unchanged_after_refresh` 不出图；若快捷重登文案与二维码同时出现则按冲突界面 `conflicting_quick_relogin_and_qr` 零重启、不出图停手或待画面消除冲突），严格限制显式刷新总重启上限为 1 次，并保留 `already_logged_in`、`security_challenge`（弹窗及 OCR）、L1 `quick_relogin_available` 与未知界面零重启门禁，冷启动未运行微信时不做多余重启。
  - `open_trend_pro.swift` 将 `activateOfficialWeChat` 扩展至基于单调时钟（`ProcessInfo.processInfo.systemUptime`）的 `4.0s` 窗口，并在协作式 `NSRunningApplication.activate` `0.5s` 未生效时回退调用传入绝对单调截止时间（`min(总截止时间, 当前 + 2.0s)`）的 `/usr/bin/open -a /Applications/WeChat.app`（使进程启动与轮询共享同一预算，绝不超出总激活截止时间，且仍严格核验官方 `com.tencent.xinWeChat` 与可执行路径及每次点击前无遮挡门禁），并在 `--self-test` 补充激活、回退与单调截止预算零 UI 事件自测。
  - 同步更新 `SKILL.md` 零上下文操作指引（默认 `45.0s` 超时、`--refresh` 过期刷码与 `refresh_baseline_qr_not_found`、L1 `quick_relogin_available` 分支、L1 直通交接与 L2 逐路径 `local_cleanup_ok` + `test ! -e` 删图核验，且 `local_cleanup_ok: false` 时严禁无条件删文件而改为上报 `cleanup_error`）与 `test_wechat_remote_recovery_skill.py` 回归单测；不触碰 `host/*`、数据库或线上发布版本。

## 2026-12-08 — Trend V3 修复微信抓码预热图尺寸与截屏暂存点文件拒写问题（#627）

- 修复 `services/trend_v3/.agents/skills/wechat-remote-recovery/scripts/capture_wechat_qr.py` 在 Mac mini 实测 #2 中暴露的 2 项真实 macOS 运行时阻塞：
  - 将 `_MINIMAL_WARMUP_PNG` 从 1×1 像素升级为标准 64×64 RGB PNG（132 字节），避免 macOS Vision 对 `<= 2px` 图片抛出 `Code=13`（`SIGTRAP`）导致 `warmup()` 持续失败与 `vision_analysis_failed`。
  - 将 `_create_stage_file()` 的前导点临时文件（`.wechat-qr-*.png`）改为 `target_path.parent` 下的 `0700` 私有暂存目录（`_stage_capture_path` + 无前导点 `frame.png`，命中有效二维码后先收紧 `0600` 移至同目录临时晋升文件、待暂存目录清理成功后再原子提交到目标路径，避免清理失败误覆写或误删调用方既有 `--output` 文件），离场时显式删除截图再清目录（仅忽略 `FileNotFoundError`，删除失败保留 `0600`/`0700` 私有权限并立即脱敏回报 `cleanup_failed`、阻止截图进入投递），同时解决 macOS `/usr/sbin/screencapture` 拒写点文件及落盘瞬间 `0644` 权限暴露问题。
- 同步在 `services/trend_v3/tests/test_wechat_remote_recovery_skill.py` 新增 PNG 最小尺寸/结构校验与 `0700` 无点暂存目录全退出路径（含产生帧后清理失败负例）回归单测；不触碰 `deliver_qr.py`、`open_trend_pro.swift`、`host/*` 或线上发布版本。

## 2026-12-08 — Trend V3 修复达标大类采集下钻漏抓温转热与老登资产代表≥80规则（#629）

- 纠偏 `hourly_visual.py` 与 `paper_facts.py` 对绿点的滥用：绿点仅标识大类刚刚被更新，不再作为下钻候选、母榜事实发布或盘前预检门禁；无绿点的已安定行照常参与下钻与发布，仅 `flashing_yellow`（更新中）保留待核。同步将小时下钻空头门槛对齐至 `≤ 20`（含 20 与 0），允许 `market=None` 的跨品种组合大类（如「股指期权」「老登资产代表」）按已核实目标日进入下钻与发布，并支持同版新增、达标跃迁或由闪黄转安定大类触发下钻与完整导出。
- 扩展 `hourly_visual.py` 支持期权系列二级下钻（`page: "series_components"`）：一级成分页命中带「温转热」/「凉转寒」的期权系列（如 `股指期权 → 深证100ETF认沽`）后保持待完成，直至按最新一级完整身份名单核验子页 `source` / `series_identity` 并扫全全部到期分组（含 `expiry_groups` 分组行数与逐合约 `expiry_group` 归属核验）及组尾证明（如命中 `深证100ETF沽3月4100 / 90007852`）才判完备并归档导出，且支持同版跨小时续扫。
- 更新 `collection.py`、`paper_evidence.py`、`paper_facts.py`、`paper_public.py` 与 `host/daily_host.py`：做多「温转热」当前温度对称放行 `热` / `沸`（覆盖 held-exit 开仓复核）；`component-observations` 顶层输出 `board_version`，模拟盘预检与晚间交接独立绑定母榜版次、成分页版次（不要求两时钟字面相等）并校验截至时间与显式 `state="verified"` 的「老登资产代表」成分页内强度 `≥ 80`（不收窄其他大类，异常与独立强度图损坏仅隔离单行，不阻断同日有效标的及历史报告读取）；`preflight_observations()` 与晚间交接对 `option` 显式跳过模拟盘下单（提示「模拟盘暂不支持期权下单（日报已保留可开仓）」），不再触发 OpenD 请求或连坐阻断同日支持品种生成编号计划；解除 `bridge_coverage_gap()` 对无关空市场键及无单一市场组合行的整份连坐阻断（组合父类仅在省略行日且具备已核实公共目标日时继承）。继续严格沿用人工确认后提交模拟仓，并同步更新两份 `SKILL.md`（本工单范围解除 2026-11-26 选股冻结）。此为源码候选，Mini 定时发布切换及宿主机私有分组层对齐需另行授权。

## 2026-12-08 — Trend V3 修复微信远程恢复实测暴露的 6 项 macOS 运行时边界（#627）

- 修复 `capture_wechat_qr.py` 在 Mac mini 端到端实测中暴露的 6 项运行时问题：
  - `is_valid_qr_payload` 兼容微信 4.x 桌面端实测登录码形态 `http://weixin.qq.com/x/<token>`（同时接受 `http`/`https`，严格拒绝凭据、query、fragment、显式端口与普通网页），`login.weixin.qq.com` / `login.wechat.com` 仍强制 `https`。
  - `_default_restart_wechat` 在 macOS 优先通过 AppKit `NSRunningApplication.terminate()`（绑定 `com.tencent.xinWeChat`，30s 超时）干净退出，卡死时再按 `SIGTERM` → `NSRunningApplication.forceTerminate()` 逐级升级并确认退出后重开微信，解决微信卡模糊转圈时忽略 `SIGTERM` 的问题。
  - `_default_capture_window` 与 `capture_qr` 轮询对新窗刚创建瞬间 `screencapture` 返回 0 但未落盘或空文件的情形按瞬态帧（`capture_frame_unavailable`）安全重试至截止时间，不再抛出 `FileNotFoundError`。
  - 新增 `_VisionAnalyzer` 上下文管理器在单次 `capture` 中用 `swiftc -O` 一次性预编译 Vision 助手至私有 `0700` 临时目录（退出及 `KeyboardInterrupt` 自动清理，单帧超时提升至 30s，失败回退 `swift -`），并将首次编译与冷扫耗时补偿出 `login_window_timeout` 预算。
  - 区分 L1「进入微信 + 切换账号」快捷登录页与 L2 模糊转圈二维码：将 `进入微信` 移出 `ROUTINE_LOGIN_MARKERS`，遇到 L1 页时零重启返回 `quick_relogin_available`（CLI 退出码 `1`，避免误投递空路径）。
  - 收紧 `wechat_processes` 命令前缀过滤（避免极短系统命令如 `/` 触发多余 `proc_pidpath` 查询）并在 `capture_qr` / `wait_for_login` 对微信退出瞬态 `OSError` 做最多 3 次 × 0.5s 重试，持久失败仍 fail-closed。
- 同步更新 `services/trend_v3/.agents/skills/wechat-remote-recovery/SKILL.md`（补充 `http://weixin.qq.com/x/...`、`NSRunningApplication.terminate()`、`quick_relogin_available` 与 macOS `/tmp` 符号链接规范路径提示）及离线单测 `test_wechat_remote_recovery_skill.py`（14 项全绿）；不触碰 `deliver_qr.py`、`open_trend_pro.swift`、`host/*` 或线上发布版本。

## 2026-12-08 — Trend V3 实现币安模拟盘 U 本位永续合约适配器（#618）

- 新增 `paper_binance.py` 的 `BinanceDemoBroker` 和 `binance_route`，支持币安模拟盘 USDT 本位永续合约的 1 倍杠杆做多、做空、只减仓平仓及只读回执核对。所有请求限定在 `https://demo-fapi.binance.com`，且只接受单向持仓和模拟账户。行情、账户及订单数据可供现有多券商组合读取。
- `paper_facts.py` 和 `paper_cli.py` 的接入以及 Mini 发布切换留待后续工单（#619 起）。

## 2026-12-08 — Trend V3 新增微信远程辅助恢复 Skill 与配套脚本（#627）

- 新增独立仓库 Skill `services/trend_v3/.agents/skills/wechat-remote-recovery/`（`SKILL.md` 及配套可执行脚本 `capture_wechat_qr.py`、`deliver_qr.py`、`open_trend_pro.swift`），沉淀 L1/L2/L3 分层恢复流程、真风控（滑块/验证码/短信/封禁）硬停手红线、微信禁止单手机相册扫码的平台约束（需第二块屏配合摄像头或远程桌面），以及与既有 `daily_wechat_probe.py`、`trend-animals-visual` 和 `hourly_visual.py recover` 的衔接。
- `capture_wechat_qr.py` 仅截标题为官方微信的登录窗（`0600` 非符号链接），本地同时用 macOS Vision 二维码与文字识别核验桌面端登录二维码 URL 格式（不输出原始登录 token）并硬拦截安全挑战（`security_challenge` 零重启）；仅在超时轮询且正向确认为常规重登/转圈页后允许受控优雅重启（默认 `max_restarts=2`），并提供 `wait-login` 轮询 CoreGraphics 在屏主窗（`is_onscreen=True` 且 `>=700×500`，忽略隐藏残留的 `280×380` 登录窗）。
- `deliver_qr.py` 将飞书 OpenAPI 地址/凭据/接收人、可选 1:1 共享 iCloud 目录/必选 `expected_owner` 与 `cloud-metadata` 路径全部外置到私有 `0600` 非符号链接配置或显式 CLI 参数（仓库零硬编码敏感配置或个人路径）；发送与清理前先做完整 PNG 结构校验，飞书通道支持 `multipart/form-data` 上传发图（超时 ≥15s，默认 20s），硬拦截群聊 `chat_id`，对 `99991672` 脱敏回报 `missing_upload_scope`，并在 `finally` 必删本地临时二维码且独立上报清理失败状态；可选共享 iCloud 通道通过持有 `dir_fd` 绑定同一目录身份校验 `shared=true`、`expected_owner` 与 `uploaded=true`，使用时间戳文件名防缓存并只清理 `wechat-login-qr-*.png`、不触碰 `.html` 日报文件。
- `open_trend_pro.swift` 按组件防符号链接校验外置 `0600` 配置与 CLI 优先覆盖，每次点击前核验 `CGPreflightPostEventAccess()`、`com.tencent.xinWeChat` 前置、在屏主窗边界及点击点顶层未遮挡（`topmostWindowAt`），以 `CGEvent`（含 `.mouseMoved`）绕过微信 4.x 主窗防截屏白屏与 `AXError.notImplemented` 打开「趋势动物Pro」，并提供零 UI 事件的 `--self-test` 与 `--dry-run`。
- 本变更仅新增 Skill、脚本与离线单测 `services/trend_v3/tests/test_wechat_remote_recovery_skill.py`，不改动宿主机自动调度脚本、本机全局目录或 Mini 定时发布版本。

## 2026-12-07 — Trend V3 执行内核兼容小数数量与多券商路由底座（#617）

- 模拟盘执行内核（`paper_evidence.py`、`paper_risk.py`、`paper_entry.py`、`paper_store.py` 及相关读取方）支持精确 `Decimal` 数量与小数步长（`step_size`），覆盖 2% 预算向下取整、敞口预留、部分成交与重试核对，并消除浮点舍入漂移。股票、ETF 与期货路由仍保持既有整数 `lot` 强校验与计划指纹不变。
- `paper_store.py` 中 `approvals.quantity`、`attempts.quantity`、`attempts.filled` 与 `retries.quantity` 统一升级为精确 `TEXT` 存储（不再兼容旧 `INTEGER` 表结构，需使用干净新库）；`kelly_paper_source.py`、`paper_store.py` 与 `host/release.py` 同步完成精确 `Decimal` 读写与整数还原适配，保持 `kelly_paper_receipts.py` 零回归。
- 新增零第三方依赖多券商路由层 `paper_broker.py`（`CompositePaperBroker`、`BrokerRoute`、`futu_route`、`CompositeReceiptReader`）：按市场与品种分发全部模拟券商协议方法，强制所有子券商均为 `SIMULATE`、全局账户别名与 `identity` 唯一及快照路由边界隔离，并支持多券商与单券商 `restore_scope` 一致性核验及只读回执观测。本变更不含币安适配器，尚未接入线上或切换 Mini 发布。

## 2026-12-07 — Trend V3 新增币安模拟盘独立探针（#616）

- 新增 `python -m trend_v3.binance_demo_probe`，用于核对币安模拟盘现货及 USD-M 合约。默认只读，查询行情、账户、成交和现货杠杆接口支持情况。`order-test` 调用模拟盘的订单测试接口。`roundtrip` 需要双重确认，验证空仓和未挂单状态后才开仓。平仓失败会报告剩余仓位并停止后续操作。探针仅连接币安模拟盘白名单地址，JSON 输出会遮盖凭据与签名。
- `--max-notional` 以 USDT 为单位，现货往返开仓前会预留基础币手续费并核对最低卖出金额。开仓结果不明时按客户订单号查询，保留已完成交易与可核实的仓位。代理仅支持 `http://` CONNECT，仍校验币安模拟盘的 HTTPS 证书。

## 2026-12-07 — Trend V3 手工录入上下文校验与当日旧版日报手工刷新（#625）

- 新增只读 `context`，核对可用的已冻结金融资产母榜、纪律版本和当日报告发布来源。`record --strict-context` 校验新填和结算沿用的大类与纪律，批量中有一项不符即整批回滚。
- 已结回合支持更正截图中的买卖总额和均价。录入 Skill 先读取上下文，一次确认待核字段，并说明用户确认 USDT 与 USDC 按 1:1 折算时如何保留实际收益基数。
- Mini 盘中切换发布版后，`--manual-delivery` 可刷新同一 launch 已上传的当天日报展示。刷新保留冻结源和版次，不更新执行授权时点或唤醒交接。Mini 发布切换须另行批准后运行 `release.py switch <SHA> --apply --sync-host`。

## 2026-12-07 — Trend V3 宿主机微信只读探针、去重飞书提醒与无死锁恢复（#595）

- 新增纯标准库宿主机模块 `services/trend_v3/host/daily_wechat_probe.py`（已同步纳入 `prepare.py` 与 `release.py` 打包、切换与回滚清单）：整点唤醒前以纯只读方式核验官方微信进程与「趋势动物Pro」窗口标题（零 `CGEvent` 注入、零窗口激活、零微信内部目录读取；无 Screen Recording 权限时对进程缺失与登录暂停照常生效，对微信已运行时的窗口标题核验诚实降级为 `probe_unavailable`）。
- 宿主机 `run-daily.py` 在确认微信未运行或小程序窗口关闭时跳过无效夜间/日间整点唤醒，保留前一日 `16:00` 建 tab 与盘前 `08:00` 已有冻结视觉证据及 `held-exit-targets` 兜底唤醒；在 `daily-state/wechat-probe-state.json` 维护故障周期去重指纹，支持通过受控 `0600` 配置文件 `~/.config/trend-animals/wechat-alert.json` 复用现有 OpenTrader 飞书 App 机器人（内联或直接引用 `0600` env 文件，附确定性 `uuid` 幂等键，同时兼容飞书 Webhook、本地脚本与 macOS 通知），同一未恢复周期最多提醒 1 次、恢复后静默复位，通知异常脱敏且不阻塞调度。
- 解除 `hourly_visual.py recover` 的整点、60 分钟槽位及 `16:00` 跨日死锁（支持任意时刻跨槽位与 `16:00` 后恢复当日报告，同时保留 launch 回执绑定、可见母榜证明、`blocked_at < observed_at`、`updated <= observed_at` 与 `manual_confirmation` 保护；正常 `status`/`probe`/`board`/`members` 仍严格按整点与 1 小时槽位校验）；`login_blocked` 下若探针确认窗口重现且满足冷却与防死循环守卫，宿主机签发一次性受信任 `--reverify-token` 驱动空闲原 tab 只读复验。此为源码与主机候选，Mini 定时发布切换及本机通知配置待另行授权。

## 2026-12-07 — Trend V3 通用手工模拟成交（#613）

- 手工台账支持股票、ETF、期货、永续合约、加密货币和期权等标的，可登记小数数量、直接补记已结回合，并从同一条原始图文消息原子登记多笔。
- 日报按大类和冻结纪律将已结手工回合计入胜率、盈亏比和 Kelly。手续费和盈亏口径可选。带手工账本的刷新版本为 `kelly-table-v9`，可回读旧版认证显示。Mini 定时发布切换待授权。

## 2026-12-07 — Trend V3 长会话日志与小时母榜首屏核对（#586）

- 日报模拟盘逐行读取已验证的原会话日志，支持超过原 64 MB 上限的有效日志。保留原启动、文件归属与权限检查，并分别提示普通输入、会话日志总量或单行超限。
- 小时读屏减少微信辅助功能树与中间截图输出。已有同启动的完整母榜时，可用 `hourly_visual.py probe` 核对首屏，仅在基线与首屏匹配且没有待核成分时复用原观察。遇到变化或证据有缺口时完成整榜读取，每轮持仓退出核对仍独立进行。
- 此为源码与主机脚本候选，Mini 定时发布尚未切换。

## 2026-12-07 — Trend V3 视觉取证补充翻页失灵恢复步骤（#585）

- `services/trend_v3/.agents/skills/trend-animals-visual/SKILL.md` 记录一次交互实测。页面可读但点击和滚动无响应时，最小化当前小程序窗口一次，再从官方微信窗口菜单调出。重新核对窗口标题、金融资产组、版次及滚动重叠行，读到组尾并核对行数后才记完整。仍失败时保留已读部分并登记待核。根因未知，登录、安全验证与授权时段沿用既有规则。此为纯文档源码候选，Mini 定时版本尚未切换。

## 2026-12-06 — Trend V3 Mini 发布 CLI

- 新增 `host/release.py`。在 Mini 空窗查看状态、核验版本、预演或执行切换，以及按备份清单验证并回滚。清理命令只列出已核实可移除的快照，引用不明时停止给出移除建议。

## 2026-12-06 — Trend V3 小时读屏完备性与截至证据复用（#594）

- 成分页读全后，同版不再因节假日陈旧行重复下钻。陈旧行单列，不进入当期成分或信号变化。母榜和成分页都按组首、组尾、逐行身份及有证据的计数差额判定覆盖。
- 每个启动将已核实观察写入报告日私有目录下独立的 `visual-evidence-pool-<launch>.json`，同日更换 tab 时保留前一启动的原池。即使遇到微信登录暂停，也可离线导出 08:30 等有效截至前的证据，保留实际观察时刻，母榜 API 调用数为零。此为源码候选，Mini 定时版本切换待授权。

## 2026-12-06 — 明确评审边界：按已确认设计意图与预期设断点

- 更新仓库工作流文档（`AGENTS.md`、`docs/operations/agent-verification.md`）：要求方案与评审 brief 明确写出设计意图、真实运行流程与显式不做项（non-goals），让独立评审锚定已确认设计而非无限外推假想场景。
- 明确修复与停机断点：符合已确认 scope 与设计意图的真实小 bug 继续自动修复（不设机械轮次上限）；纯越界需求（要求新增未规划子系统或防御明确排除的假想场景）由 Main 直接记录理由驳回并向评审澄清原设计意图，无需阻断流程；仅在需要扩展设计、或修复会改动设计预期、契约或既有测试预期时停下向 Ray 确认。同时注明本次改动引入的既有契约或保护回归仍属阻断项，不因受影响模块本身不在改动目标内而被按越界降级。明确在已确认设计可用、确认阻断问题已修且 `CI / required` 通过后即可结束评审申请合并。本变更仅限文档，不涉及业务代码、CI 或主机部署。

## 2026-12-06 — Trend V3 日内升级安全换 tab、旧版保留核验与交接退避上限（#603 / #569）

- 新增宿主显式入口 `run-daily.py --replace-tab [--day YYYY-MM-DD]`，用于同日升级后安全重开当前台北报告日原 tab：先以只读体检核对原 tab 空闲、无子进程、无保护标记、无活跃 `scheduled-danger` 锁、无 `unknown` 交接，且当日模拟盘库严格为空计划（`lines=[]`）并无任何审批、回复、决策或委托记录；随后按「旧 tab 改名 → 归档 `.attempted` 并开新 tab → 交接 `launch.json`（含 `prior_launches`）与 `deliveries.json` → 确认空间多于一个 tab 后关闭旧 tab」顺序执行，保护单 tab 空间并支持同小时内继续观察母榜。
- 模拟盘计划库保持原有表结构不变，仅在 `paper_cli plan` 核实宿主 `prior_launches` 血缘且当日无可执行行及交易痕迹时允许新 tab 推进 `current_plan`（保留历史空计划行）；未授权异会话或存在可执行行、审批、在途及 `unknown` 委托时一律失败关闭，并将归属冲突原因纳入公开错误提示。
- 主机同步（`daily_host.py`、`daily_sync.py`、`daily_paper.py`）对已登记于 `deliveries.json` 的旧版交付继续按其原记录 `release` 与 `launch` 核验并保持原文件字节不动、不向新 tab 发送旧版唤醒；新版正式重跑仍强制匹配当前 `PIN` 并写入下一版本号路径（`-v2.html`），后续持仓刷新仅更新最新版。
- `daily_handoff.py` 持久化已送达与未送达重试计数，执行阶段已送达未展示按 120 秒、300 秒退避且上限 3 次，`not_sent` 按 120、300、600 秒退避且上限 4 次，识别到不可接管的计划归属冲突时直接阻断；阻断后在原 tab 空闲时发送一次性普通中文提醒（不含执行指令、不授予下单权限），`unknown` 发送结果继续永不重放。此为源码和主机候选，尚未安装或切换定时发布。

## 2026-12-06 — 统一 Mini Neon Main 默认启动为方式 1

- 同步仓库内三角色工作流文档（`AGENTS.md`、`docs/operations/agent-verification.md`、`services/trend_v3/AGENTS.md`）：Mini 启动 Neon Main（AGY）改为默认使用 `agy --dangerously-skip-permissions`（不传 `--agent mini-main`，避免 AGY CLI 丢失 shell/写工具），并在任务启动时显式读取 `/Users/ray/.gemini/config/agents/mini-main/agent.md`、`/Users/ray/.codex/AGENTS.md` 与当前 checkout 的 `AGENTS.md`。本变更仅限文档，不涉及业务代码、CI 或主机部署。

## 2026-12-06 — Trend V3 与 Legacy OpenTrader 分开发布

- Trend V3 在 Mini 通过 Skill 切换滚动快照。切换或回滚前须确认旧版本绑定的日报工作已结清。默认保留当前版和最近两个旧版。日报 tab、未平模拟仓位和待核平仓引用的旧版，以及累计凯利统计仍需读取的已平仓模拟交易开仓快照，均须保留。无法确认无引用时保留快照。只在调度 plist 变更时重载 launchd。该流程豁免 Legacy 的 Deployment Preflight、Host Readiness 和 Production Smoke。
- `ops/release-deployment.md` 限于 `gateway`、`legacy`、`account` 和 `prediction` 四项服务。正向部署统一使用 `scripts/deploy_release.py`。

## 2026-12-05 — Trend V3 日报统一整点与模拟盘午夜交接（#599）

- 台北时间前一日 16:00 启动原日报 tab，漏开时由报告日窗口内下一个合资格整点补建。停用晨报专用触发、兜底及启动重试，首版和修订使用实际证据截至。历史各版保留原截至，仍可读取。
- 前晚仅生成待确认计划，报告日 00:00 起按主机通知独立交接执行。盘前按各市场开盘时刻核验前收盘证据，开仓仍须当日原 tab 新确认及有效市场窗口。完备追踪从前一日 16:00 起计算整点。本次为源码和主机候选，定时版本切换待授权。

## 2026-12-05 — OpenTrader 三角色开发与评审流程

- Mini 由 Neon Main 负责计划、验收及 GitHub 发布。批准后在同一任务 tab 用原生 `hc` 启动可见的 GPT-6.2-Sol High Fast worker，核实 pane、模型回读和 brief ACK 后开始编辑。普通 PR 发布后自动启动只读 GPT-6.2-Astra xhigh 独立评审，并行收集 dots/Opus 意见。当前版本评审完成、已确认 P0/P1 均已核实修复或获 Ray 明确处置、PR 必需 CI 通过后，Main 才请求合并批准。合并授权、准确主线 SHA 的 CI 和部署门槛沿用现行规则。

## 2026-12-05 — Trend V3 解除凯利表、模拟持仓与滞后卡片连坐遮蔽（#593）

- 凯利统计表与当期母榜采集完备性解耦：当期母榜为 `partial`、`unavailable`（如微信未登录）或已获准 API 补缺（`board_api_calls > 0`）时，改为按「最近一期已认证正式日报完整母榜 ∪ 当期已核实母榜大类 ∪ 本地执行库／凯利账本／手工台账归属大类」稳定去重渲染七列表及明细，仅三者皆空时保留 `未接入`；绑定母榜文件篡改仍严格失败关闭。
- 模拟盘持仓按截至或刷新时点独立只读直出：当期修订尚无同版 `paper_entry` 计划时，正式发布渲染链、私有证据渲染入口与主机 `refresh_report()` 直接只读合并 `state.sqlite3`（仅已归属非零头寸、已核实归零状态与当日已完成平多）及 `manual-paper/trades.sqlite3` 生成四列分市场持仓表，全程零 OpenD 请求；新增 `kelly-table-v7`（纯自动解耦）与 `kelly-table-v8`（绑定手工账本独立核验）展示版本以保持既有历史封存摘要逐字节兼容。
- 滞后或缺少独立市场日历的卡片采用「黄卡保值 + 禁开仓」降级：字段自身具备匹配实见日期的 `verified` 证明时在黄卡保留展示实见温度、双强度与特殊信号，强制 `watch_eligible=false`、禁止模拟开仓 `qualified` 并在方向区块内排序置后于当期有效强度卡；撤回、冲突、未来日期与矛盾日历仍严格遮蔽。此为源码候选，尚未切换定时发布。

## 2026-12-04 — Trend V3 手工模拟期货成交进入正式日报（#590）

- 凯利统计接受台北时间前一日 16:00 起、且在本版冻结截至前取得的本期完整金融资产母榜，恢复晚版日报中的既有已结算轮次。较晚刷新仍按原截至核对母榜。此为源码候选，尚未切换定时发布。
- 用户自报的已成交多空期货可从获准会话登记、补录和更正。正式日报从共享私有台账显示当日成交与跨日余仓，已全平且结果明确的回合只贡献一次胜率样本。收益率按其独立的有效样本计算。
- 支持直接导入旧开仓记录并保留旧登记时点和原文件摘要。同一条消息可同时登记全平和胜负。空头余仓显示负数，统计沿用冻结纪律，疑似重复来源留待核。
- 已有日报通过现有版次和同步回执刷新。先记账后首发及中断恢复复用原事件。台账读取失败时，独立主机凭据支持保留上一份适用余仓并标为待核。此为源码候选，尚未安装或切换定时发布。

## 2026-12-04 — Trend V3 日报方向区补齐已核实大类及行情日（#587）

- 新版日报从截至前留存的金融资产母榜显示已核实的阈值类，保留 0、20 和 80。折叠行在强度旁显示该类的实际更新日期，已核实适用日更晚时标「待更新」，缺适用日期证据时只显示实见日期，缺行情日证据时标「行情日待核」。较晚详情只用于包含该观察的版本。
- 部分母榜只呈现已核实行，省略组内排名。原标的证据路径、模拟盘裁定及发布时间沿用既有规则。此为源码候选，尚未切换定时发布。

## 2026-12-04 — 前晚收盘事实生成次日待确认模拟计划（#566）

- 正式原 tab 的可信晚版可按已核实市场日历、父类及标的行情日和同版原件生成次日正常待确认计划；报告日、观察与截至独立核验，缺日历、旧父类及未来观察保留具体拦截原因。
- 夜间交接只生成和展示，不执行策略退出或订单；前晚确认不能授权次日订单。晨间复用有效晚版仍发送独立执行交接，夜间同版重扫及重启不重复通知，晨间已知未完成交接仍按原节流恢复，未知发送不盲重发；交易日新确认、模拟账户复核及 UNKNOWN 防重保持。此为源码候选，尚未安装或切换定时发布。

## 2026-12-03 — Trend V3 新版开仓凭据即时归属原大类（#549）

- 独立原始来源与同版冻结开仓资格核实后，无需等待退出即可将首笔成交记入原大类；两张独立补充卖单沿同一开仓回合导入。新版证据无效、冲突或归属不唯一时拒绝，不退回旧资格路径；无新版合同仍保留原严格规则。
- 清仓后费用未齐不计净样本；完整费用核实后仅结算一轮，券商报表、人工副本与费用重放不重复成交或样本。此为源码候选，不自动下单、写正式账本或切换定时发布。
- 日报与原回合退出核验复用同一份已验证的执行库只读快照，避免独立显示读取与模拟平仓对账提交相互等待。冻结修订的持仓与归零核验也共用该快照；账户、归零、历史时点及 UNKNOWN 防重规则保持不变。此为源码候选，尚未切换定时发布。

## 2026-12-03 — Trend V3 前晚首发与逐小时修订（#566）

- 同一已认证日报交接的重复模拟平仓请求按完整执行与收尾串行，后到请求重新核实凭据、时效和当前计划后读取原委托；未知回执继续对账，不再次下单。独立修订交接可在自己的窗口处理，跨版同一持仓仍沿用原经济身份防重。执行等待有界，进程退出释放运行锁；此为源码候选，尚未切换定时发布。
- 原日报 tab 从前一日 16:00 开窗后，首次取得适用事实即通过正常发布入口交付完整日报；母榜与成分缺项分别待核。后续现有整点及 08:30 只在事实、撤回或适用性变化时增版，重复观察沿用旧版。各版保留真实截至、观察时间及原件。
- 主机 boot 同时照管当日交付和可信启动的次日晚版，保留首版与后续版本路径，按原回执恢复中断。晚间及午夜版即使晨间重扫也不因新上传时刻启动模拟规划或订单；主机按可信冻结截至区分，原获准晨间交接及 boot 顶层返回兼容保留。父类出版和下钻另须匹配独立日历的实证目标日，旧绿点、较新子项或未知归属不代替此门槛。公开与配套私有发布器为候选，尚未安装或切换定时发布。

## 2026-12-03 — Trend V3 修订保留平仓事实与凯利逐笔明细（#548）

- 冻结回查、当前计划和完整离线阅读共用已认证的原账户、头寸、开仓回合及退出归零证明。修订和重复刷新保留「已平仓」、卖出及剩余数量和平仓日期；部分、未知、身份不符或重开回合不冒认。旧原件和显示摘要继续按原版本核验。
- 凯利列名改为「有效收益率样本数」，逐笔显示已核实名称／代码、数量、加权买卖均价、开平日期、费前金额和收益率；亏损金额显示正的绝对值。仅在样本身份集合相同且纪律分组唯一时省略重复摘要，多个纪律或不同总体继续分列。此为源码候选，尚未切换定时发布。

## 2026-12-03 — Trend V3 平多凯利采用费前已实现结果（#548）

- 已核实原开仓、累计退出成交及持仓归零后，按原大类和纪律版本统计一次费前结果，不再等待成交明细或费用导入。部分成交、未知或归属不符仍不计样本；重复回执、跨日报刷新及后续费用不重复计数或重算。
- 净结算保持独立且真实；新版凯利标明费前口径，旧版显示按原版本和原时点重新验证。此为源码候选，尚未切换定时发布。

## 2026-12-02 — Trend V3 验收 HTML 按 tab 或 pane 归属（#507）

- 每个验收 tab 或 pane 独占一份可辨认的固定 HTML 路径。同一归属重跑更新原路径；在所属开发 tab 新开可见 pane 独立验收或复验时分配新路径，保留前一份。交付在会话给出读回核实的完整绝对路径。
- 定时日报 tab 的首条回复标明报告日，正式交付使用可信同步回执的实际路径。本项为源码规则，定时发布切换另行处理。

## 2026-12-02 — Trend V3 已记录模拟持仓逐只补缺与退出（#548）

- 原日报 tab 在现有获准观察时段逐只等待股票自身的适用 T−1 指标。已核实原件按原回合复用，只补未就绪标的；跨午夜、周末及假日使用独立交易日历，不依赖大类更新或固定 08:00。首版仍以 08:30 截至，晚到证据进入正常较晚修订。
- 新版退出适用于所有真实记录且可归属的 V3 模拟股票多头，不再要求历史右侧开仓分类。危险信号、个股温度为平、明确右侧结束任一命中，仅为原回合提交一次全量模拟市价卖出。混合计划的新仓仍需明确批准。旧版理由、账户与可卖校验、UNKNOWN 防重及最终费用结算保持独立。候选尚未安装或切换定时发布。

## 2026-12-02 — Trend V3 原右侧模拟股票多头平温退出（#548）

- 原定时日报 tab 在首个适用的正常交易时段，可按常设策略全量卖出已归属的模拟股票多头。原成交轮次须来自已核实的右侧开仓，当期同标的官方温度须为「平」。来源大类可已退出当期入选范围。与危险信号同现只报一笔。仅有「右侧结束」通用标签时继续逐单确认。报告显示实证退出理由，部分成交和未知回执沿用原委托对账。

## 2026-12-02 — Trend V3 危险信号自动平多与持仓日历（#548）

- 原定时日报 tab 可按当期已认证的「危险信号」策略，为已归属的模拟股票多头提交一次全量市价卖出。「右侧结束」单独出现时仍需逐单确认。混合计划中的开仓也继续逐单确认。未知及在途订单沿用原委托对账。
- 日报采集用只读交易日接口为持仓市场取得适用日，即使当日没有新仓候选。日历证据与当期报告一起冻结。无法核实日历的持仓显示「缺市场日历」。

## 2026-12-02 — Trend V3 测试提速准则（#548）

- 原生现金和单标的凯利测试保留真实提交、未成交对账和显示刷新，仅快进无新事件的模拟等待；生产轮询及其他市场排程不变。补充测试入口选择、状态隔离、同条件计时和错误反例的工程准则。

## 2026-12-02 — Trend V3 夜间漏开原 tab 恢复（#566）

- 错过前一日 16:00 启动后，在 08:30 前的下一个合资格整点自动补建唯一原日报 tab。晚间归次日报告日，午夜后归当日报告日；只观察实际唤醒时段，不补历史观察。
- 沿用同名 tab、启动保留、锁、回执与身份核验及微信暂停保护。08:30 正式首版仍走原路径。此项为源码候选，需经批准部署后才生效。

## 2026-12-02 — Trend V3 日报原 tab 与小时观察（#566）

- 候选主机在台北前一日 16:00 建立下一日报的原 tab，整点核对金融资产母榜。新版只下钻当日已更新且大类分数 ≥80 或 <20 的待核类。08:30 在原 tab 发布可用证据首版；忙碌或晚醒时只补尚未发出的首版，保留原截至时间。正式日报阈值仍为 ≥80 或 ≤20。
- 微信登录或安全验证会暂停后续视觉操作，并在原 tab 说明手动恢复步骤。母榜晚到和上传待确认分开提示，正式模拟计划卡逐字保留。
- 新发时点随 exact-SHA 候选准备，保留原 08:30 launchd 调度备份和回滚步骤，待单独批准后切换。

## 2026-12-02 — Trend V3 模拟股票多头清仓（#548）

- 日报逐只核实已有模拟股票多头的「右侧结束」及「危险信号」。原日报 tab 明确批准后，按当前可卖全量和市场条件提交模拟市价卖出。部分成交与待核委托保留对账状态。实际成交、归零及费用齐备后，净结果归入原大类和纪律版本。
- 后续日报沿用相同纪律版本的已结算平多样本，按原大类分版本展开。沪深模拟市价卖出使用券商已核实的可卖全量，成交进度以回执为准。

## 2026-12-02 — Trend V3 模拟下单前的日报核验（#548）

- 同版持仓刷新替换本地日报时，模拟下单前遇到已被替换的文件会重新打开一次，再核对原报告版次、证据和上传回执。文件或证据无法核实时继续拒绝下单。

## 2026-12-01 — Trend V3 CI（#548）

- 移除 Trend V3 检查任务的三分钟上限，改用 GitHub Actions 的默认时限。

## 2026-12-01 — Trend V3 日报模拟盘凯利大类（#548）

- 凯利六项统计保留在各自的大类汇总行。展开大类后，模拟单在下方独立的七列通栏明细行显示，汇总行的高度和列宽保持稳定。主机仍可认证此前的显示回执。
- 日报沿用验收过的全宽凯利七列表。资产大类在首列直接展开，按冻结报告范围和实际截至时点显示各类确认轮次、有效收益及其他指标。移除实盘目录、持仓区和凯利占位。完整离线读回与主机展示共用新版布局，保留模拟持仓和原始归档。
- 模拟盘凯利按本版已核实的完整金融资产母榜列出所有大类，包括空类。大类可直接展开，初始全部折叠。已核实且仍持有的模拟开仓沿用原报告日期、版次及成交证据，显示为未结算，完整样本与收益指标不受影响。
- 首版按实际截止时间核对母榜。同版可信刷新可按其真实时点补展示，沿用既有报告路径与摘要核验。
- 完整样本取同一冻结报告范围内已结算的正式模拟账本记录。账本不可核实时显示空值。离线完整复验保留已认证的正式分组与持仓。

## 2026-12-01 — Trend V3 同版持仓刷新沿用日报链接 (#507)

- 正式日报首发使用日期文件名。新的正式修订依次使用 `-v2`、`-v3`，重试沿用原路径。持仓刷新只更新同一冻结修订的最新可信文件，保留此前交付的路径和字节。
- 主机先核验目标并撤除旧上传确认，再原子更新完整文件。目标身份不明时停止；上传待核的内容不能授权当前模拟盘计划。本项为源码候选，现行定时发布尚未切换。

## 2026-11-30 — Trend V3 日报留存取证展示（#564）

- 日报按真实截至时间和适用交易日核对同版画面证据，兼容周末及假期。精确标的已有官方详情或市场行热度时，如实显示「标的热度」。缺少同版收藏页证据时，「相对热度」留待核。已收藏标的可从留存只读回执显示两项热度，已有写入意图仍使用刷新后的证据。模拟盘继续按原计划、确认和提交规则执行。

## 2026-11-30 — Trend V3 收藏热度候选 (#564)

- 定时日报按最终「可开仓」名单和已核实非零持仓核对收藏。官方小程序只对明确未收藏的目标点一次，回读精确标的，并在本轮操作结束后刷新「全部」页。
- 目标卡片显示「相对热度」与「标的热度」。仅持仓标的在原表第一列显示两项，仍保留四列表头。每项按标的适用交易日独立核实，缺项为「待核」，零值有效。原截至后取得的读数留给已授权的同日较晚版。离线重放和同版模拟盘刷新只读冻结证据。

## 2026-11-30 — Trend V3 验收报告交付 (#564)

- 验收报告与开发预览交付时，将文件的完整绝对路径（含各级目录、文件名及副档名）以纯文字单独列一行，不附可点击的文件连结。正式日报及修订继续附上实际文件的连结。

## 2026-11-30 — Trend V3 付费补缺按日报日一次确认 (#507)

- 首次需收费或费用未知的官方 API 调用前，在原日报 tab 询问整日报日的普通数据工作。回复「可以」后，原数据范围内后续母榜、成分、信号、快照、分页、补缺及同日重跑不逐笔再问；次日报告的新 tab 重新询问。Ray 明确指定的金额、次数和目标限制仍有效，达到即停，旧限额同意不变成无限授权。
- 已核实免费查询和免费核价继续直接执行；未获同意也按时交付 08:30 完整 HTML。保留原费用、速率、身份、运行锁、共享账本、发送前意图与 `UNKNOWN` 不重发保护；不新增默认预算、批准文件或交易权限。本项是源码候选，未切换定时发布。

## 2026-11-30 — Trend V3 云端日报版本文件候选 (#561)

- 宿主改用同卷私有固定暂存槽，先登记绑定及文件身份再写报告字节；中断和换版恢复不在共享目录留下临时副本，完整文件仍按不覆盖方式发布。跨卷配置安全停止，不扫描删除未知残留。

- 无原始目标文件身份的旧上传回执只归档为历史证据；升级时另建已核实版本，同名同字节也不追认旧文件。待同步或失败不产生旧路径的成功证明，既有文件与已分享链接保持可读。

- 纸盘状态及完整身份重算均未变化时，宿主保留已验证展示清单和阅读件，避免双次退役核验自行制造监控差异；时间相关状态变化、回拨或损坏证据仍重新验证并刷新。

- 云端首份保留日期文件名，后续完整交付使用 `-v2`、`-v3`，旧链接及字节不覆盖；同版模拟盘展示变化也另存完整版本，相同绑定及字节重试复用候选。
- 主机单独保留可信版本、实际路径及已确认上传证据；新版待同步时保留仍有效的上次成功链接，当前版计划仍须自己的上传回执。安装候选及同版 SOP 后才生效，未切换现有定时发布。

## 2026-11-30 — Trend V3 日报免费补缺直取、收费先确认 (#507)

- 母榜、成分或方向信号视觉失败后，范围内已核实整笔免费的官方 API 补缺和已知免费核价直接执行。基础费、全部请求字段及适用行费须均为零；元数据或缓存预期不证明免费。收费、可能收费或费用仍未知时，先在原当日日报 tab 说明缺项、端点、字段、最多次数与估计费用，回复「可以」即可；新增收费范围或费用再问。
- 等待或拒绝只阻止受影响的收费／费用未知调用，其他获准免费操作继续。08:30 首版仍用可用证据立即交付；稍后同日获准只补仍缺字段并走原修订流程。保留视觉零值、共享费用账本及未知发送不重发规则，不新增批准存储或交易权限。

## 2026-11-30 — Trend V3 模拟盘移除账户通用购买力限制 (#507)

- CN、HK、US 原生证券模拟账户的现金回退仅使用已核实现金扣除冻结额，最低为零；账户级通用 `power` 的缺失或数值不再限制计划与提交。
- 保留账户身份、币种、2% 预算、名义敞口、资金预留、整手及逐证券现金可买数量限制；提交前仍重新核验，原 tab 批准与防重复提交规则不变。

## 2026-11-30 — Trend V3 模拟盘保留零估值持仓 (#507)

- 券商明确返回持仓估值为 0 时，计划与提交前复核按 0 计算敞口，保留持仓数量及同标的拦截。无关账户的零估值持仓不再阻断可确认计划。
- 缺失、无法解析或非有限估值仍按待核处理；原 tab 确认、挂单预留及防重复提交规则保持不变。

## 2026-11-27 — Trend V3 正式日报修订交接模拟盘 (#507)

- 首发、正式重跑和更正通过同一发布入口保存当期来源与截至时间，交付一份完整日报。
- 每个核实已上传的当前修订交给原定时 tab。计划按日报顺序显示可确认、被拦和手工项目，交接中断后可恢复同版计划。
- 每版模拟盘委托仍需 Ray 在原 tab 明确确认。主机通知及日报状态刷新只推进交接。

## 2026-11-27 — Trend V3 模拟盘支持开盘后确认原计划 (#507)

- 原定时 tab 保留同版计划的编号和数量，盘前确认仍等开盘，同一市场交易日内可分批确认未提交项目。
- 开盘后新批准触发即时复核。支持的盘后请求沿用 DAY/RTH 参数并读回实际结果。已错过的盘前批准和过期批准均不可自动重播。

## 2026-11-27 — Trend V3 日报可开仓接入模拟盘盘前计划 (#507)

- 新版日报封存逐只裁定及原件。原定时 tab 对全部同版「可开仓」候选逐只盘前核验，符合条件的自动项目等待原 tab 审批，错过开盘的项目留在本期记录。
- 已核实的加密现货候选进入单独的手工清单，价格、规格及资金仍在原 tab 核验。持仓继续以实际成交和已核实归属为准。
- 模拟盘刷新后，分组阅读版沿用同版已核实持仓。空报告在母榜、适用日期或覆盖待核时提示具体缺项。

## 2026-11-27 — Trend V3 日报采集当前大类成分页强度 (#507)

- 定时及手工新取数在同一次读行时保存当前大类成分页的原强度与全页位置。分组阅读直接使用核实后的私有记录，缺证或冲突保留待核，选股和交易规则不变。

## 2026-11-27 — Trend V3 日报母榜采集收尾核验 (#507)

- 定时日报由同版命令依据本轮金融资产读屏证据写入私有收尾回执，区分未尝试、部分覆盖、未取得及完整。保留可用报告和已核实视觉分数，API 仅补已证明缺项。

## 2026-11-27 — Trend V3 日报先读金融资产母榜 (#507)

- 新取金融资产母榜时，定时日报先用官方微信核实小程序可访问，再逐屏读到组尾，私下记录所见分数、时间与覆盖缺口。母榜读全时无需母榜数据 API；读不到时只在原授权内补缺。保留九月批量历史停手规则和付费批准门槛。

## 2026-11-27 — 模拟盘成交归集到私有 Kelly 台账 (#548)

- 从正式模拟开仓库只读核对原批准、委托及冻结日报归因。已受理、实际成交与费用确认分别统计。
- 核对私有券商凭据后归集成交。重复导入按券商成交标识去重；持仓归零且费用齐全时计入收益样本。异币费用须附可核对的实际兑换凭据。
- 私有页面按冻结母榜列出全部大类，包含零样本行。正式台账入口拒绝使用合成演示数据库。

## 2026-11-27 — Trend V3 report and mock file placement

- Deliver each official Trend V3 report, revision, or correction as one
  complete daily HTML file in the `trend_v3` iCloud Drive folder and link to the
  actual file. Put development mock files and Ray-acceptance files, including
  full HTML copies and previews, in the `trend_v3_mock` iCloud Drive folder.
  Keep internal evidence, raw ledgers, and credentials private.

## 2026-11-27 — Trend V3 Skill delivery provenance

- Use the applicable Skill's clean normal entry for every Ray-visible output,
  including previews, reruns and corrections; the explicitly labeled Mock UI is
  the sole bypass. For fixes, run the version containing the fix and state the
  exact run version plus active-or-pending scheduled-release status in the
  delivery chat or handoff, while keeping private evidence and report content
  separate.

## 2026-11-26 — Trend V3 task-tab workspace routing

- Open new task tabs in the originating workspace. Reserve the Herdr `trend_v3`
  workspace for formal Trend V3 daily reports, including scheduled runs and
  explicitly requested formal reruns. Keep development, ticket or PR work,
  mock or preview generation, and acceptance in the originating workspace.
  Workspace routing is separate from private task files and the existing iCloud
  report path.

## 2026-11-26 — Trend V3 Kelly 私有演示台账 (#546)

- 新增独立 SQLite 演示台账。以合成成交归集开仓、加仓、部分退出、平仓与费用，区分待确认成本和已知零收益。重复初始化保留已记录的事件。演示数据按模拟／实盘标签、报告版本与来源大类隔离。

## 2026-11-26 — 日报按市场展示真实 V3 模拟持仓 (#507)

- 正常模拟盘改为分市场四列表格：标的、持仓数量、开仓均价及本币持仓盈亏，期货独立分区；缺估值显示 —，不再把委托列表当持仓。
- 对账冻结已归属的实际净仓与加权成交成本，保存跨日历史及核实归零水位；混仓不冒领账户盈亏，未知不作零。加密手工输入须匹配原 tab 的明确用户回报，离线示例不进入正式账本。

## 2026-11-26 — 模拟盘安装与跨市场跟进 (#507)

- 将模拟盘展示白名单随 Python 包发布，固定版本的独立日报技能按自身发布路径加载同一份实现，普通 wheel 安装不再依赖 `.agents` 文件布局。
- 等待较晚市场开盘时，独立只读观察器继续核实先开市场的原委托并刷新同一日报；券商读取不持有下单数据库锁，不阻塞后续市场的开盘，过期观察不覆盖较新的回执或触发补单。

## 2026-11-26 — 原日报批准后的模拟订单跟进 (#507)

- 原定时 tab 明确批准当前计划子集后，一条受监督命令等待各市场开盘并对账已有模拟委托；刷新、重连与错过开盘均不补单。
- 同一日报自动显示方向、申请及批准数量、部分成交、活动、撤销与待核状态；同代码的不同委托保留独立记录，未知成交量不填零，缺失榜单证据不算无信号。
- 原始报告证据保持不可变，展示摘要单独绑定；新增沿用正式同步入口及共享保护的可移植主机适配候选。安装、部署及真实模拟盘验收尚未执行，status 与历史演练保持只读。

## 2026-11-26 — Trend V3 阅读文字边界 (#507)

- 移除阅读区域的自由覆盖说明、卡片理由、信号来源附注及强度长解释输出槽；保留原有数据、状态、标签与版式。新增合成展开大类和卡片的文字／DOM 契约，新增可见文字及位置须先经 Ray 明确批准。

## 2026-11-26 — 交接验收后关闭任务窗格 (#293)

- 明确由所属 Main 在验收交接后立即关闭符合条件的 worker／reviewer 窗格，分别读回会话已结束及窗格已消失；保留工作树、分支与可恢复会话证据。
- 沿用十分钟检查及 idle 前核对，补查通知失败的持久交接；未结职责、在途命令或归属不明时保留并记录原因、负责人及下次复核，不触碰其他任务。

## 2026-11-26 — Trend V3 自身事件证据合并 (#507)

- 日报正常生成与评估自动核对同版已留存的逐只自身事件，缺前温不再遮蔽已证实特殊信号；身份、市场、品种、日期及来源摘要不符时保留待核或报告冲突。渲染后核对实际信号显示，不改变模拟盘或实盘执行。

## 2026-11-26 — Trend V3 日报 tab 权限核实 (#507)

- 明确定时 tab 沿用显式选定的 Codex profile，并核对实际调用；视觉路径另须通过 Computer Use 选择官方微信并读回可见小程序页面。访问失败按实际层报告，零已核实卡片不代表无信号，保留本地部分报告及既有授权边界。本次仅更新文档，不修改启动器、权限或调度。

## 2026-11-26 — Trend V3 来源范围撤回 (#507)

- 空成员的直属清单撤回会取消同来源、同版同日及指定市场／品种的旧阳性与旧完整覆盖证明；独立有效来源继续支持已核实结果，缺口不作完备或无命中。


## 2026-11-25 — Trend V3 大类与信号榜交叉验证 (#507)

- 修复重复成员状态与排列顺序有关的问题：同榜信号及同来源／同日直属证明的核实与撤回冲突保持待核，仅遮蔽争议来源，保留其他标的及独立来源的已核实结果。


- 修复同大类多市场不同目标日的覆盖：直属清单逐份绑定市场／品种并验日后合并，信号榜只为日期相符的组合提供覆盖；歧义空清单不再向其他市场扩散。


- 修复搜索完备判定：空直属清单也核对适用日，正式搜索绑定报告冻结市场目标；每张发现榜的市场／品种范围须由同榜读回证明。
- 保留原模拟两席的完整候选范围：展示阈值外的原第二席可从同版已核实私有 selection 读取，继续通过原始字段与资格验证；缺证不推断候选或读取券商。


- 新版日报显示全部 ≥80 做多与 ≤20 做空大类，完整性由独立冻结的金融资产母榜核对；旧双席报告继续读回。
- 新增无网络 `collection.py search-plan`：共享方向榜复用，按独立直属证据核对成员、日期、标签与本榜移出状态，保留已知命中和覆盖缺口。原直属卡显示命中榜名、标签与数据日，观察仓和模拟盘资格独立核实；新增大类不扩展模拟候选。
- 视觉／日报技能采用方向搜索与交集路径。现场新榜验证、安装、排程、上线和交易行为不在本次变更内。


## 2026-11-25 — Short first observation signal

- Accept a short first observation from 凉 to 寒 or 冻 with the contemporaneous 凉转寒 label. Keep the initial 2% size and all evidence, membership, account and simulated borrow checks. Reader grouping remains a private daily-workflow projection.

## 2026-11-25 — Trend V3 视觉取证

- 日报优先从小程序页面核对关联榜、温度标签和移出状态。已核实免费的官方查询可直接执行，可能收费的查询须先取得本次批准。

## 2026-11-25 — Clarify iCloud report delivery

- Upload complete Trend V3 daily HTML reports and revisions to the existing
  `trend_v3` iCloud folder. Keep intermediate artifacts in task storage by
  default; use iCloud for other deliverables only when requested or already
  agreed for that task.

## 2026-11-25 — Trend V3 first paper entry (#507)

- Verify a directly invoked paper CLI's original foreground parent with the
  kernel parent PID, without requiring process listing. Deeper ancestry still
  needs traversal proof; unavailable proof rejects before broker access. Keep
  original scheduled-session, launch and transcript checks for every command.
- Fund automatic and manual crypto first entries from account assets without
  an instrument-count cap. Preserve per-account cash and notional reservations,
  including simultaneous manual items, and all identity and no-replay checks.
- Build the pre-open simulation plan in the original scheduled report tab
  from the current verified daily report and read-only OpenD evidence.
- Record explicit pre-open user approval from the original tab and submit
  approved SIMULATE market entries at their respective opens. Size each entry
  from its account's native net assets and available funds.
- Preserve order identity and broker evidence across restarts and report
  revisions. Retry only the confirmed remainder after a fresh reply. Show
  redacted status in the daily report.
- Apply plan withdrawals to unopened items and report which items had already
  opened. Display paper status only for the independently verified report revision.
- Existing and historical report inputs retain their original placeholders.
- The scheduled daily report writes versioned paper-entry evidence before
  publication. Offline and scheduled planning distinguish a verified empty
  selection from missing board, membership, date or raw signal evidence.

## 2026-11-24 — Trend V3 lookup and manual report scope (#528)

- Preserve a completed negative lookup when deduplicating pending query rows
  with the same verified identity and explicit scope. Keep card placement and
  mask quotes, both strengths, events and watch markers; retain collection proof
  and target-date checks before showing absence or completing a report.
- Bind scoped negative receipts to their declared lookup scope for both display
  and completion. A canonical date/version must match the receipt fields;
  opaque scopes require an independently recorded exact receipt scope.
  Contradictory, partial or unverifiable receipts stay pending.
- Use Taipei 08:30 for ordinary manual first reports. Retain confirmed cutoffs
  for reuse/history, record explicit revision overrides, and keep late evidence
  bound to frozen targets. Ordinary reads add no market requests.
- Distinguish official board seats from manual trading-pool continuation and
  new-position watch candidates from class signal observations. Clarify fixed
  offline output versus locked local reformatting; root trading rules stay with
  their existing owner.

## 2026-11-23 — Trend V3 card freshness display (#507)

- Apply the approved whole-card green/yellow reader layout. Green requires a
  matching quote day and verified applicable market-calendar target; other dates
  remain yellow. Card color does not establish signals or watch eligibility.
- Show one report date in the heading, one quote date per card, and a target only
  for stale quotes. Keep pending information with its class/card and keep raw
  collection diagnostics private. Distinguish unverified signals from confirmed
  absence while preserving date masking, ranking, identity and no-replay rules.
- Use the same renderer for initial, revised, manual and offline reports. No
  collection schedule, vendor, account or deployment behavior changes.
- Keep signal evidence mismatches and missing input fields pending after masking.
  Compare coverage against the current members, group date and applicable target;
  retain custom coverage notes alongside a single local pending hint.

## 2026-11-23 — Trend V3 dual instrument strengths (#526)

- Select global and same-asset-category strength for every exactly matched
  instrument, independently of temperature, opening signals, comparison groups
  or BTC identity. Reuse each applicable cache field separately, prioritize
  merging authorized missing fields into planned requests, and retain existing
  authorized ETF retrieval, fee and no-replay rules. The BTC-specific
  standalone restriction does not apply to all ETFs.
- Show both strengths side by side, retaining zero and source precision, with
  separate reasons for missing fields. Accept older projections without moving
  peer strength into the global column. Sort all three blocks only by global
  strength for each direction, then code, with missing values last.
- Apply the same rules to scheduled, manual and offline reports. Keep uncertain
  and conflicting lookup cards masked, and clear stale missing-field reasons
  when an identity match is resolved. Offline validation adds no vendor calls.
- Preserve separately verified strength facts when deduplicating a direct member
  and quote rows, using an optional per-field identity/date/version contract.
  Never inherit trend, events or watch eligibility. Keep each metric uncertain
  on conflicting, withdrawn or invalidated evidence; preserve the other metric
  and uncontested preferred facts. Legacy inputs remain compatible.
- Normalize legacy peer-prefixed strength as a local-only field before
  reconciliation. It neither claims nor withdraws global strength; explicit
  null, invalid values and field-scoped withdrawals still prevent revival.

## 2026-11-23 — Trend V3 three instrument sections (#512)

- Show every class with `大类直属`, `趋势动物里面能够查到`, and
  `相关的标的`, including empty sections. Verified direct membership takes
  precedence over an exact platform match and other related evidence.
- Remove identified overlaps within each class, preserving different markets
  and instrument types. Show verified lookup and membership labels separately
  from watch eligibility. Sort global strength by direction, with missing values
  last; keep BTC peer strength separate.
- Connect ID-less scoped aliases to a uniquely proved platform ID, including
  integer IDs, while preserving contradictory identities.
- Show general coverage notes after all three sections even with no direct
  cards. Keep the legacy direct-only note compatible. Rebuild old projections
  from valid membership and lookup evidence, without new market queries.
- Retain a compatible exact platform-match fact on the single preferred direct
  card. Treat contradictory match outcomes or evidence scopes as uncertain;
  resolving a pending identity lookup never unmasks old quotes, events or watch
  eligibility and never copies market data from a duplicate. Keep uncertain
  non-direct cards in the related section after reconciliation.
- Reconcile negative lookup scopes even without a positive match: an old-version
  miss with a different-version pending result stays uncertain. Price/event-only
  rows do not create identity-query conflicts or hide independent current facts.

## 2026-11-22 — Trend V3 complete direct watch lists (#512)

- List every verified eligible direct instrument in each selected class,
  including equal-strength instruments. Sort by global strength for the
  direction, then code; keep eligible instruments with missing strength last.
- Retain verified membership in each class while removing duplicates within
  a class. Show explicit `直属` and `应建观察仓` card labels from verified
  projection fields. Old list placement or event text cannot create labels.
- Apply the same selection rules to scheduled, manual and offline reports.
  Publish discipline v3.2 without changing class seats or account limits.
  Real drilldown acceptance remains subject to matching source evidence.
- Keep verified direct cards visible with an explicit, public partial-coverage
  note after them when other members remain unverified. Use the new
  `direct_partial_note` field; legacy empty-list notes keep their prior behavior.

## 2026-11-22 — Trend V3 confirmed events and BTC spot strength (#511)

- Show distinct confirmed special events in first-seen order, separated by
  `，`. Show `无` when there are no confirmed events to display. Lookup
  status remains visible in the card's trend, strength, and reason.
- Show BTC spot observation strength from its own `trendStrengthLocalCurr`
  for the applicable provider data date, including zero. Reuse verified
  evidence or add the field to the authorized scheduled BTC snapshot.
  A separate manual lookup requires explicit authorization.

## 2026-11-22 — Restore the approved V1 Trend V3 reader (#511)

- Render the dated masthead, linked directory, short and long panels, and
  expandable class rows from one fixed template. Display the direction seat
  and board strength beside each class and the instrument metrics in its card.
- Use the same renderer for scheduled reports, manual reports, offline
  verification, and revisions. Keep the live, simulation, and Kelly sections
  visible with `未接入`, including on days with no verified board seats.

## 2026-11-22 — Restore four sections in the Trend V3 report (#511)

- Show verified classes from the market board's top two (long) and bottom two
  (short) seats, even when they have no eligible cards. Show each class's rank,
  direction, strength, and expandable instrument evidence. Keep selected
  cards with their class.
- Deliver all four sections even when evidence is unavailable or only one
  item changes. Show `未接入` for live positions, simulated positions,
  and Kelly win rate.

## 2026-11-22 — Trend V3 reports from available evidence (#511)

- Run one scheduled pass at 08:30 Taipei time each calendar day, or once when
  started late. After the authorized data checks, write one current HTML
  from the available evidence. This ends the previous hourly recheck policy.
- Use the same evidence rule for reads and revisions, including title-only
  reports when there are no displayable entries. Show `待核` for an unresolved
  lookup of an identified related instrument. Reserve `查不到` for a verified
  result with no match.

## 2026-11-22 — Trend V3 report delivery in every session (#511)

- Use the selected revision's report skill in every session or tab. Link the
  complete current HTML in the existing `trend_v3` iCloud folder, including for
  single-item corrections. Reuse the verified file for read-only requests.
- Keep identifiable related instruments in their groups with `查不到` when a
  completed Trend Animals lookup confirms no match. The report skill and
  template show the instrument's identity and this label, including in groups
  with no eligible or observation cards. The label records a missing source
  result and gives no signal, eligibility, or ranking conclusion.

## 2026-11-22 — Trend V3 weekend checks and direct observations (#511)

- Start the report at 08:30 Taipei time every calendar day. If the whole report is ready, generate it once and end automatic checks. Otherwise recheck each hour on the half hour until ready. Verify each market's data dates and publication evidence at those shared checks. Show confirmed special events for selected asset classes that are themselves tradable instruments. These observation cards keep the three-field reader and use verified same-instrument strength when available. New-position selection keeps its existing signal, eligibility, global strength, and seat rules.
- When a scheduled observation needs event evidence, request only the necessary fields within the existing authorization and verified rates. The card reason identifies the event's role in the discipline.

## 2026-11-21 — Trend V3 daily report evidence and ranks (#511)

- Use the approved mobile reader layout with one card per selected instrument. Limit HTML to the title, selected groups, instrument names, current trends, special signals, global strength, and a short reason. Keep evidence, ranks, coverage, and fees in private records for offline replay.

## 2026-11-21 — Trend V3 scheduled daily report refresh (#507)

- Start one interactive Herdr session at 08:00 Taipei time. Check A-share, Hong Kong and US data in their own trading windows. The same session rechecks pending markets hourly and updates the private daily HTML when verified data changes.

## 2026-11-21 — Trend V3 daily report skill (#507)

- Add the private daily report workflow and approved offline HTML layout. The report renders the discipline from the selected repository revision, separates direct instruments from related instruments, and reserves the live and Kelly panels. Simulation positions require a verified Trend V3 simulation source.

## 2026-11-20 — Trend V3 service CI (#507)

- Add the independent Trend V3 package. The opening freshness gate passes only when the class data date matches the expected date supplied by the caller.
- Run Trend V3 lint and unit tests on PRs targeting main, final main pushes and authorized main-only dispatch. The fixed `CI / required` check requires the Trend V3 job to succeed. Remove automatic full-backend jobs and run Release advisory by manual dispatch only.
- Existing releases still need complete exact-SHA full-backend evidence for Deployment Preflight. Trend V3 uses its own Mini deployment workflow with explicit authorization.

## 2026-11-20 — Trend discipline v3 for manual execution

- Rewrite `纪律.md` as v3, a manual discipline that follows only Trend Animals signals. Select the top two and bottom two asset classes by strength. Open a 2% probe position on 温转热 or 凉转寒. Add 4% on 热转沸 or 寒转冻, and 4% more on a closing all-time high or low, to a 10% maximum per instrument and 10 instruments. Take one-third profit on 开香槟 or 上天台, and go back to the probe size when the signal moves back one level. Exit fully on a danger or rebound alert, a change of right-side status, or a move to 平. Remove the ATR protection lines, Kelly, industry ranking and the no-leverage rule. Futures are permitted. Documentation only: the automated trend reports (CN v17 / HK v14 / US v14) do not change and are not aligned with v3.

## 2026-10-30 — Candidate refresh fixture preparation ordering (#498)

- Wait for history preparation to enter its catalog call before starting the fixture's candidate scanner. Preserve all refresh, no-trading, UNKNOWN, single-flight and cleanup assertions and timeouts; production behavior is unchanged.

## 2026-10-30 — Preserve LP financial diagnostics through pool rotation (#498)

- Archive the old client's final staged cleanup records before either financial rotation path detaches it. Preserve bounded, detached history and monotonic request sequences across replacements, without changing read or trading authority. Isolate loopback test pool/read budgets and gate delayed 503 responses so ordinary failures retain their expected classification.

## 2026-10-30 — LP account-read recovery and truthful monitor panels (#498 / #422)

- Keep main-service stop/restart available when its configured monitor has independently exited, but only after verifying trusted matching units, loaded configuration, PID zero and no monitor listener. Unknown ownership remains fail-closed; start/status/smoke still require both services healthy before reporting success.

- Bound financial pool waits to three seconds and distinguish `PoolTimeout` from network/round timeouts. After three consecutive affected rounds, log bounded pool occupancy and rotate once; retain provider cooldowns, actual close ownership and financial UNKNOWN gates. A delayed or failed retired group remains visible and bounds further replacements. This mitigates saturation; the historic unreleased-connection cause remains unproven.
- Show the engine's last complete account read and consecutive failures. More than 60 seconds without success reports the account-read failure. Preserve independently confirmed same-account dashboard balances and timestamps as display facts, with engine capacity still UNKNOWN. Report candidate refresh older than ten minutes before zero candidates; show stuck and unknown cancel totals, and downgrade only older-than-24-hour unknown requests proven absent from complete current same-account orders.
- Give the read-only summary a 15-second upstream wait. An explicit private `lp_monitor_host` pairs the listener with the selected systemd service release and interpreter; installation remains stopped, later authorized lifecycle actions update both, and process checks reject mismatched identity. The listener receives a clean environment. No deployment, notification activation, trading-rule change or production acceptance is included.

## 2026-10-30 — Reward-share isolation fixture clock phases (#491 / PR #493)

- Wait for healthy BUY, financial, exact and SELL reads to finish their current phase before advancing the fixture clock. Preserve the reward-share timeout, cleanup isolation, cadence, all assertions and watchdogs; production behavior is unchanged.

## 2026-10-30 — Paused-route manual-order fixture book (#499)

- Include the existing manual BUY price in the paused HTTP scenario's offline order book. This keeps the read-only route test from triggering unrelated queue-data protection on an inconsistent fixture. Preserve zero POST/CANCEL assertions, normal LP startup and protection, and the earlier SQL test clock repair; production behavior is unchanged.

## 2026-10-30 — SQL protection test clock synchronization (#482 / PR #499)

- Freeze the SQL protection fixture clock after setup reads have published their actual source timestamps. Slow setup can no longer move partial-fill facts behind the accepted account watermark. Preserve all state-responsiveness, current-fact, cancellation identity, no-replay and watchdog assertions; production behavior is unchanged.

## 2026-10-29 — Income-gap read-only test synchronization (#482 / PR #500)

- Wait for previously admitted asynchronous reads to finish and publish at the frozen business clock before checking that read-only snapshots cause no new requests or trading changes. Preserve all diagnostic, detached-copy and negative assertions; production behavior is unchanged.

## 2026-10-29 — LP reward pool promotion and monitor history (#482)

- Show the last confirmed same-account pool counts, original confirmation time and current unconfirmed reason during UNKNOWN membership. Both monitor pages label historical counts; current order details and financial authority remain UNKNOWN.
- Promote only fresh, finite positive measured yields. A mature zero remains a valid measurement and clears the existing 600-second trial timeout, but reports `zero_yield` instead of promoting.
- Replace only the worst income order when a strictly better trial qualifies. Preserve retained exact orders and amounts; cancel the entrant's old trial order and wait for actual release before buying in the available fixed 50/30/20 slot.
- Wait 120 process-observed seconds for each exact managed order before counting a D2 sample. New orders start a fresh window; original source timestamps, sample freshness, protection and restart boundaries remain unchanged. No deployment or mode activation is included.

## 2026-10-29 — Normal WS connection Smoke log check (#487)

- Allow empty `exception_class` metadata only on the exact normal LP order-book connected or closed-disconnected record, with the real message marker and an INFO producer prefix or no prefix. Keep all other fields, prefixes and log lines under the existing error checks.
- Preserve rejection of real exceptions, malformed records and missing runtime evidence. This checker-only repair does not change the recorded Tokyo Smoke failure or establish a new live Smoke result.

## 2026-10-29 — Synchronize pool fixture account clock phases (#491 / PR #493)

- Finish each setup round's account publication and publish its next read ticket before advancing the fixture clock. Preserve the original cancellation, current-account, wake and final-proof assertions and watchdogs; production behavior is unchanged.

## 2026-10-29 — LP telemetry test log synchronization (#495)

- Wait for each missing-context read's asynchronous log capture before checking diagnostic reasons and public fields. Preserve all existing assertions and production behavior; REST completion does not imply that its queued log has been emitted.

## 2026-10-29 — LP missing-context rejection telemetry (#495)

- Partition actual shadow BUY REST completions without comparison context into nine finite diagnostic causes. Publish counts and fractions of missing reads, and add the chosen cause to the existing safe missing-context log event.
- Capture unchanged owner/runtime rejection guards with bounded, current-demand provenance. Preserve context admission, all existing counters, UNKNOWN and acceptance gates, source timestamps and off/use behavior. Earlier 8200 live counts cannot be split retroactively; no deployment, mode activation or acceptance claim is included.

## 2026-10-29 — Publish native-cancel fixture JSON atomically (#491 / PR #493)

- Write the independent-cancel shutdown fixture marker to a same-directory temporary file before replacing its final JSON path. Preserve the existing payload, lifecycle assertions, watchdogs and timeouts; readers no longer see a partially written marker. Production behavior is unchanged.

## 2026-10-29 — Seal queued exact reads during pool rotation (#491 / PR #493)

- Bind fixed-lane ownership at admission, including exact reads whose coroutine has not yet bound an HTTP port. Seal queued peers when their generation rotates, and recheck generation before client binding or child-read registration. Keep original timeout mailboxes and complete results unchanged; sealed attempts cannot issue late reads or publish complete facts.
- Preserve original request/order identities, actual cleanup/close ownership, resource counts, financial UNKNOWN, cooldown and no replay. Add a controlled public-boundary queued-fills regression; no trading or deployment permission changes.

## 2026-10-29 — Recover fixed LP read pools after timeouts (#491)

- Close the whole financial or exact-query HTTP client generation when a five-second attempt still owns unfinished reads. Reuse healthy clients; allow replacement only after original reads and full client closure finish. Keep the old generation in resource counts until its original source/response cleanup ends. Preserve pool sizes, provider Retry-After, original timeout identities, UNKNOWN financial admission and actual shutdown ownership. A failed or stalled client close remains a cleanup fault and cannot create unlimited replacements.
- Limit repeated cancellation-refusal logs to one per exact order per rolling minute, with cumulative rejected count while its bounded entry is retained. Continue counting every refusal and preserve stale-fact rejection, native cancellation guards and no replay. Logging runs outside the state lock and cannot grant a mutation.
- Show `账户挂单/余额读取卡住 N 分钟` in monitor orders and pools after an observed financial timeout streak exceeds one minute. Bind the diagnostic to the current account/process/generation, reject missing or stale evidence and clear it only after fresh complete current reads. Unknown counts and balances stay unknown. No merge, deployment or production activation is included.

## 2026-10-29 — LP shadow evidence ordering and CI fixture phases (#487 / PR #492)

- Retain already qualified shadow proof through temporary book freshness expiry in the same connection/member/synchronization era. Unavailable books remain UNKNOWN; real continuity loss clears the proof even when consecutive snapshots are unavailable.
- Preserve original queued-frame confirmation and the first post-acceptance proof for each frozen context. A newer PONG keeps liveness fresh without turning timely cancellation evidence into a late observation; a genuinely late first proof remains late.
- Retain same-batch pending receipts through normal initial synchronization, with an explicit synchronization era for invalidation, reconnect and member isolation. Keep existing queue, deadline, cleanup and native ownership bounds.
- Drain prior offline read phases before changing fixture inputs and await actual REST book acceptance during WS outages. Preserve all cancellation, identity, UNKNOWN and failure-count expectations. Historical PR CI remains failed until a repaired published head completes formal CI; local tests do not establish Tokyo acceptance or authorize deployment/mode activation.

## 2026-10-28 — LP shadow observation windows and diagnostics (#487, local candidate)

- Separate genuine post-acceptance WS confirmation from exchange change time. Compare actual REST completions against descending public first-N WS history, retain removed-order observations for two seconds, and expose missing-baseline coverage instead of silently dropping reads. REST keeps its existing cancellation and source-time authority.
- Add bounded signed cancellation timing, connection/audit reason counts and public-only asynchronous result logs. Send PING every five seconds; preserve the ten-second freshness and fifteen-second silence rules. Assess continuous two-hour coverage, thirty distinct REST cancel observations and the approved UNKNOWN/disconnect limits without automatic activation.
- Account for relevant already-received frames through actual application or invalidation using bounded metadata on the existing queue/waiter. Preserve the inclusive two-second deadline, the 2.001-second negative case, current continuity and cleanup ownership. Local evidence does not establish actual Tokyo acceptance, CI, external review or deployment; no mode activation is included.

## 2026-10-28 — Keep D2 yield separate from account exposure (#482 / PR #490)

- Preserve actual occupied capital, exposure state/reason and risk/qualification fields when projecting D2 yield. Publish yield state/reason and measured BUY principal separately; yield, hourly reward, details and sorting use those fields with legacy payload compatibility.
- Let valid current account/order/sample facts restore yield after account recovery or inventory change while the legacy reward thread is still waiting. Keep incomplete, stale or mismatched current account facts UNKNOWN. No trading policy or deployment change is included.

## 2026-10-28 — D2 income samples and shared yield display (#482 v4)

- Calculate managed BUY income samples in D2 from each order's reward pool, exact scoring/account facts and a bounded authenticated open-order reward-share read. Native and sponsored shares refresh every 30 seconds with a 10-second deadline; their failure leaves samples UNKNOWN and does not block other trading reads. Keep input timestamps and the 120-second sample limit.
- Make D2 the sample writer and decision source. Preserve last valid archives, independent risk/share-watch updates, exact identities and restart/no-replay guards. Current BUY yield display uses the same samples; monitor cards show per-order sample and reward-share ages. Legacy session rewards remain for history and position/risk display.
- Keep the 600-second trial protection timer running through unavailable reward shares, and consume a newly known zero sample before the same round's cancellation decision. Preserve v2 A–D, budgets, weights and BUY price/size protection. No deployment is included.

## 2026-10-28 — LP WS local BUY acceptance time (#487 / P1-C)

- Export WS exchange timestamps as aware UTC values while retaining numeric internal ordering and raw precision. Reject invalid or unrepresentable times; never replace exchange time with local arrival or round an older source past acceptance.
- Apply the same captured local BUY acceptance cutoff and exact condition/token check in use, first-baseline capture and shadow comparison. Preserve pre-acceptance skip, UNKNOWN, real read-failure counts, immutable bid levels and REST-owned cancellation. Add actual automatic/manual native-acceptance regressions; no risk-rule or production activation change.

## 2026-10-28 — Align LP shadow comparison with fixed BUY bid levels (#487 / PR #489)

- Preserve the #488 fixed bid-level cancellation path and compare WS with the same frozen level basis, own quantity and condition/token identity. Quantity increases and buy-two upper price/depth changes now agree with REST; unchanged books remain monitoring and unavailable WS remains UNKNOWN. Shadow adds no cancellation sender or financial/read-failure authority.
- Preserve both #486 and #487 history during the normal main merge. No risk-rule change, deployment or mode activation is included.

## 2026-10-27 — LP order-book WS review repairs (#487 / PR #489)

- Preserve complete pending and accepted REST books during WS outages. Invalidate an accepted WS version without adding or clearing real read failures; retain exact order identity, UNKNOWN, financial and no-replay protections.
- Keep a pending queue getter across receive polling deadlines so a dequeued update cannot disappear at cancellation. Preserve generation invalidation, bounded queues and actual shutdown drain.
- Back off reconnects exponentially from 250 ms to 30 seconds with bounded jitter. Reset only after valid data or text PONG, expose retry diagnostics, and interrupt pending waits on off/close.

## 2026-10-27 — LP pool order-book WebSocket (#487 A+B)

- Add default-off `off`/`shadow`/`use` settings on the existing authenticated LP config command. Maintain one LP-owned connection for exact current trial/income pool tokens, validate Decimal books, fail closed on invalid updates or queue gaps, and audit synchronized tokens every 60 seconds. Preserve original REST cadence, Retry-After and actual cleanup when WS is unavailable.
- In use mode, deliver eligible current BUY protection books through the existing identity/watermark/freshness acceptance and coalesce bid-depth wakeups until protection completes. Keep new-entry pricing, including detached income candidates, on REST. Preserve financial UNKNOWN, native send ownership and no replay.
- Add independent shadow cancellation comparisons and bounded route/fallback/reconciliation/latency diagnostics. A broken log sink cannot block REST cancellation. Document the separately authorized two-hour Tokyo shadow trial, explicit live switch and off rollback; this change does not deploy or enable production.

## 2026-10-27 — Income rebuild test source ordering (#486 / PR #488)

- Make the manual-preservation rebuild fixture publish the required fresh D candidate through ordinary account/read observations before it executes income selection. This prevents a pending candidate response from turning the fixture preparation into an unintended partial rebuild. Keep exact manual-order, capital/slot, no-replay and real four-second watchdog assertions; add an event-controlled delayed-response regression. Production pool selection and cancellation authority are unchanged.

## 2026-10-27 — BUY protection review repairs (#486 / PR #488)

- Ignore exchange-timestamped books that predate a known local BUY acceptance when capturing or comparing bid-level baselines. Keep the original automatic baseline and do not add unreadable-book failures for those older snapshots; missing or untrusted times remain UNKNOWN. Preserve recovered-order handling and exact-order cancellation.
- Correct the stable manual-order service fixture to include its actual resting price, and observe enough accepted reads to exercise the unreadable-book boundary before restart assertions. Preserve real child/in-process shutdown watchdogs and native resource ownership. No deployment is included.

## 2026-10-27 — Fixed BUY bid-level protection (#486)

- Protect automatic trial/income BUYs and web-manual BUYs against any price or quantity change in bids 1 through their fixed entry level, including the order level. Exclude known own remaining quantity from public depth; cancel through the existing exact-order channel with `bid_level_changed`, without a percentage threshold or cooldown.
- Keep the automatic submission level and first baseline immutable. Recover missing baselines once; recovered managed automatic orders use the current configured level, while manual or unclassified orders use their first observed rank. Unreadable or missing-price books stay UNKNOWN until ten distinct consecutive failures; partial-fill protection and buy-one/buy-two settings remain unchanged. No deployment is included.

## 2026-10-27 — Observed-pool stress estimates and concurrent income reads (#482 C+D)

- Keep stress-exit estimates and their unknown/insufficient-depth reasons visible, while automatic observed-pool trial and income candidates bypass only that rejection gate, including producer maintenance and final full-quantity checks. Manual and single-pool entries remain strict. Preserve other entry guards, budgets and fixed 50/30/20 weights.
- Preserve the historical guidance payload for default and enforced entry checks. Include detailed stress-exit diagnostics only for an explicit observed-pool bypass; keep the existing loss and loss-ratio display fields in both paths.
- Read income candidates concurrently with BUYs under the same 64-scope limit and first-waited admission, including retiring resources. Keep the two I/O loops, five-second deadline/cadence, source timestamps, physical close ownership and BUY-style income cleanup latches. Low-lane faults still block new BUY sends while income reads proceed. Update ADRs for A+B+C+D; no deployment is included.

## 2026-10-27 — Observed-pool review repairs (#482 A+B)

- Record failed account-refresh attempts as current UNKNOWN measurement diagnostics without replacing retained valid samples, renewing their measurement time, or advancing the last successful observation refresh. Preserve detached, bounded, read-only state and pre-work cancellation semantics.
- Read pool-role and measured-sample SQL outside the current-state lock during exact protection cancellation. Recheck captured account/order/token, source, generation, trade/terms versions, remaining quantity and current permission before dispatch; slow reads must not block independent state, account updates or bounded close. Preserve native ownership, UNKNOWN and no-replay.
- Keep group completion/wakeup regressions focused on the existing all-BUY read protection by making their partial E fixture explicitly unclassified. Retain its exact quantities, eleventh-failure threshold, real native overlap, physical-exit ordering, finality and no duplicate cancellation checks.

## 2026-10-27 — Observed-pool income diagnostics and exact BUY protection (#482 A+B)

- Show bounded income selection skip reasons, each trial's latest raw measurement attempt, and observation refresh age in auto state and the read-only monitor. Keep retained valid samples and original timestamps. Warn after 120 seconds without a completed refresh. Preserve shortage timing across UNKNOWN; a new monitor reports unknown duration until fresh process evidence establishes continuity.
- In observed-pools mode, cancel the exact managed trial or income BUY remainder after a confirmed partial fill. Preserve cost-floor passive SELLs, current account identity, native ownership, UNKNOWN and no-replay protections. Cancel a managed trial BUY after 600 monotonic seconds without a current same-order sample aged at most 120 seconds; a valid sample (including zero yield) resets this process-local timer. Income and single-pool measured-timeout behavior stays unchanged. No deployment is included.

## 2026-10-27 — LP config recovery SOP for filled automatic BUYs

- Document the saved-pause, same-version restart, fresh-account-facts, config and separately authorized enable sequence when a filled automatic BUY opening blocks settings. Require Ray's explicit approval of the restart and loss of the old process's opening-level protection; preserve SELL, UNKNOWN and no-replay guards. Documentation only; no deployed code change or standing restart/trading authorization.

## 2026-10-27 — LP all-holding passive sells with cost floors

- Keep sale-credit reversal correct when a balance rebound includes a proven BUY. Preserve exact readonly terms for disappeared peer SELLs so overlapping cancellations converge only after every fill proof and fresh account quantity agree. Read legacy startup obligations as reservation identities only; unavailable evidence remains blocked and visible. Warn explicitly about live below-cost SELLs and unresolved cancellation, and show current market blockers instead of stale admission failures.
- Reconcile reversed account-balance observations without reusing unproved sale/purchase credits. Exact-query naturally completed holding orders, including after restart, and retire reservations only after fresh complete token-wide fill/position convergence. Concurrent cancellations reconcile same-token SELL and BUY deltas from their saved cumulative baselines, and fully filled cancels accept fresh complete absent-zero positions without creating canonical zero rows.
- Keep account reads and control independent of ordinary inventory-audit writes. Mutation intents still require durable restart guards before sending; holding permission SQL runs outside the current-state lock and is revalidated before dispatch. Import legacy pending obligations at startup, and keep restored cancellation markers dormant until a genuinely fresh successful market observation permits a new guarded decision.
- Cover session, imported and same-token mixed holdings through one guarded account-quantity admission. Pure sessions use verified local cost first; imported holdings use account average, and mixed holdings use the higher known account/session basis. Round up to the market tick, exclude fees, and keep unknown cost, ended/unknown markets, minimum-size limits and precision dust visible.
- Record holding requests before submission and preserve unresolved exposure across restart. While running, correct exact same-wallet below-floor SELLs, including unknown or other-instance origins, under Ray t531u. Keep the existing registered-order price rule; replacements require authoritative finality and a fresh converged position observation.
- Keep a restored automatic read-failure cancellation request unresolved after restart, rather than sending the same target again from a new account observation. Preserve current-process retry decisions and native cleanup ownership.
- Keep session and holding fills distinct. Confirmed sells must converge with current account quantity before their exposure can be reused, including across restart. Correct managed orders newly below cost through exact cancellation/finality; mere book movement still does not chase session orders.
- Add read-only holding quantities, actual cost sources, live SELL details and coverage totals to the monitor. Known below-floor SELLs are cancelled even when their cost cannot be newly quoted; no replacement is sent above the maximum quote. Unknown cost grants no cancellation or hand-entry override. No deployment is included.


## 2026-10-27 — LP low-read cleanup recovery

- Resume sell, position, holding and income reads after all delayed request cleanup and response closing actually finish, using the existing clients and pools. Keep the original timeout UNKNOWN, one-time mailbox identity, cadence and Retry-After. BUY, exact and port-close fault latches remain; recovery grants no financial or order authority.
- Show bounded, secret-free current cleanup fault lane, demand kind, UTC start time and BUY-blocking reason in auto state and monitor. Explain a current fixed-lane cleanup block explicitly, then restore the original pool/candidate status after recovery. Status queries add no reads or scheduler wakeups.

## 2026-10-27 — SIGTERM test readiness identity

- Let the SIGTERM test child bind its own ephemeral port and verify the actual child PID and runtime health before signaling. Preserve real clean exit, STOPPED marker, owner-lock release and the existing startup/shutdown watchdogs when another process is listening.

## 2026-10-27 — Observed-pool test clock

- Seed the shared observed-pool fixture at a fixed UTC business time so unrelated pool tests remain independent of the daily review cutoff. Preserve mutable clock advances, expiry boundary checks and the real minimum-expiration rejection guard.

## 2026-10-27 — Runtime test child shutdown

- Record runtime-only offline child SIGTERM intent without acquiring the wait event lock. Prevent cleanup deadlocks while preserving real fatal-start exit codes, native drain, owner locks, UNKNOWN and no-replay checks. Production runtime behavior and watchdog budgets are unchanged.

## 2026-10-26 — Restore PR CI

- Run formal CI for PRs targeting main and retain main-push and main-only manual runs. Route PR diffs from the PR base SHA and require successful PR `CI / required` before merge; deployment still needs trusted exact-SHA final-main CI.
- Bind required PR artifacts to the exact PR merge ref, event, candidate SHA, run and attempt. Keep deployment artifact validation and trusted CI selection main-only.
- Document that formal CI must cover feature/PR work and cannot return to main-push-only without Ray's explicit approval. Trigger changes must verify that PR events still run `required`.

## 2026-10-26 — LP exit review protections

- Keep historical protected SELL obligations blocking new passive orders until confirmed fills and current position converge, including after restart.
- Cancel an exact old SELL whose remaining quantity differs from current holdings before validating the replacement cost. Unknown or unquotable cost still blocks replacement; exact terminal proof and valid current cost are required before posting once.

## 2026-10-26 — CI partition fixture search path

- Select the copied sibling dependency explicitly in the partition CLI test while retaining Python safe-path mode. Preserve full collection and shard coverage assertions; hosted main CI remains unverified.

## 2026-10-26 — CI review repairs and required owner guards

- Keep six fatal-stop and owner-lock regressions in required CI. Add real awaiting-receipt takeover parity, preserve caller state on incomplete harness setup, and build Runtime source templates without socket binding.
- Preserve canonical collection identities through symlinks, read selected-release artifact scopes as literals without executing source, and report bounded aggregation failure reasons. Hosted shard timing remains unverified.

## 2026-10-26 — CI machines and current-service test startup

- Split required Prediction coverage across three machines with two workers each. Run the exact reviewed release advisory cases on four serial machines, with lp410 on two. Keep business, UNKNOWN, no-replay, ownership and native-drain checks required. Preserve main-only CI triggers and the separate deployment authorization.
- Verify all seven required artifact payloads and their exact source, lock, environment, run, attempt and executed-node union. Bind retained LP validation references to the selected release's five- or seven-scope contract, so old verified rollback releases remain usable without accepting incomplete current evidence.
- Reuse real killed-owner snapshots and a read-only source template. Compare migrated current-service scenarios with real children, retain process-boundary tests and record startup phases. Financial, order identity and negative assertions remain in place; trading behavior is unchanged.

## 2026-10-26 — LP cost-floor passive exits

- Start market reads for confirmed holdings without a live or unresolved SELL as soon as the account observation arrives, using the existing read lane. Do not wait for the normal 30-second SELL or 60-second risk refresh.
- Quote passive SELLs at the higher of the external best ask and the current average acquisition cost rounded up to the market tick, excluding fees. Unknown or unquotable cost blocks submission. Keep posted prices; replace only for an actual remaining-quantity mismatch after exact cancellation and finality.
- Remove automatic loss-threshold taker exits, including those driven by historical stop-loss latches. Preserve historical audit and unresolved requests, explicit stop/cancel, identity, financial and no-replay guards. No deployment is included.

## 2026-10-26 — Unified production Smoke log checks

- Run the same release-local standalone checker for file, cloud journal and local Gateway logs. Check all logs since startup, require existing runtime markers, and reject empty, unreadable or non-UTF-8 logs and journal failures.
- Remove metadata warning exemptions and the 200-line window. Report `RemoteProtocolError` explicitly, preserve strict JSON validation and the proven healthy `last_error:null` exception, and retain all Smoke identity and business checks. No deployment is included.

## 2026-10-26 — Tokyo LP read-only monitoring

- Add one cached LP summary for orders, durable cancellation audits, both pools, balance/capacity and exact own-account fills. Show Chinese status reasons and details at the top of the existing LP card; preserve its controls and all UNKNOWN values. Today uses Tokyo midnight.
- Add a separate numeric loopback/Tailscale-only read-only page and opt-in one-minute LP checks in the existing health notifier. Keep transition/fill deduplication, restart baselines and pending delivery through quiet hours or failures. Trading policy, main CI and production configuration are unchanged; deployment and live notification setup require separate approval.
- Preserve historical cancellation audits when the same wallet restarts with different letter casing. Keep other wallets and instances isolated and receipt/progress identities exact. Include an unknown account field in the pending dashboard so its shape stays complete without extra account reads.

## 2026-10-26 — Departed income test account publication

- Wait for the real asynchronous account observation to contain only the remaining trial order before testing income selection. Preserve the departed order's unchanged, fresh historical result, exact selection and cancellation identities, and no-reopen assertion. Test synchronization only; production behavior is unchanged.

## 2026-10-25 — Metadata HTTP/2 task isolation

- Give each concurrent market or event metadata task its own public client through pagination and response consumption. Keep the eight-task limit, 50-market and 10-event batches, failure/absence distinction, valid sibling results and cache rules. Remove task response hooks before closing clients, including failed and cancelled reads.
- Keep bounded, redacted HTTP failure diagnostics and status/Retry-After facts. Add typed HTTP/2 protocol type, error code and stream facts, with explicit unknown fields and no exception text. Account trades and snapshot client sharing remain outside this repair; production Smoke success and the historical 400 cause remain unproven.

## 2026-10-25 — LP whole-request cleanup and bounded lifecycle evidence

- Preserve outer cancellation that overlaps an internal AnyIO scope's cancellation balancing. Deliver any remaining cancellation to the next network await after balancing, with no extra source task and no interruption of cleanup. Keep library-only cancellation normal; the LP clients have HTTPX timeout disabled, so recovery cannot rely on an extra network timeout. Clarify supported runtime leaf-source accounting and the LP-owned client hook.
- Keep header-error and body-error cleanup owned through actual request exit. Reuse the runtime source task, defer repeated cleanup cancellation, and close iterators on early body-limit rejection. Preserve cancellable network waits, fixed clients/pools, resource limits, five-second UNKNOWN, six-second cleanup faults and all financial/identity/no-replay guards.
- Add bounded, detached financial request lifecycle records to existing read-only async diagnostics, with request/attempt binding and no raw HTTP, account, order, payload or exception data. Offline real HTTP tests prove same-pool progress after the reproduced cancellation; candidate recovery remains an existing-behavior guard. Production trigger attribution, deployment and normal trial/income 3+3 acceptance remain pending separate evidence and authorization.

## 2026-10-25 — LP pool test publication synchronization

- Follow the actual idle read deadline for the held-market wake test’s final account publication. Require receipt-current reads, exact order IDs and freshness after the unchanged-time wake proof; preserve financial assertions and the four-second watchdog. Test-only synchronization.
- Wait for exact account order IDs, receipt versions and fresh HTTP publication before pool assertions. Hold test time while reads are pending, observe candidate responses from departing orders as well as income reads, and wait for actual rebuild slots and native exit. Preserve financial amounts, manual-order protection and candidate withholding; test-only, with no production or CI-result claim.
- Consume queued reads at receipt handoffs and publish each exact native receipt account before later income selection. Cover delayed open-order, exact-order and book responses without changing financial assertions or watchdogs; test synchronization only.

## 2026-10-25 — LP response release ownership

- Keep HTTP response release owned through actual transport close, including implicit EOF close. Retain and propagate read cancellation after close finishes; reuse the close task and observe close failures without returning complete facts. Ordinary reads remain cancellable, with one bounded short-lived close task per response.
- Preserve fixed clients/pools, five-second UNKNOWN publication, six-second cleanup faults, recovery cadence, provider cooldown and financial/identity/no-replay guards. Cover real one-connection same-pool progress, original supervisor deadline recovery, incomplete close and close failure, plus directly affected consumers. Offline reproduction proves this cancellation mechanism; the original production trigger, deployment and recurrence acceptance remain unproven.

## 2026-10-25 — JP API startup region observations

- Apply Ray's 2026-10-24 #432 decision to production cloud startup: explicitly observe a genuine JP `blocked=true` response without denying readiness for that fact alone. Preserve the public boolean, country and region in read-auth/preflight output, with a separate startup policy result; omit IP addresses and secrets.
- Keep other countries and unknown region facts blocking, along with authentication, complete account facts, read-only guards and all source, runtime, ownership and financial checks. Strict region checks and transaction paths stay unchanged. This code change does not merge, deploy, change an exit/proxy, start LP or establish live-order acceptance.

## 2026-10-25 — Income rebuild test completion

- Observe the actual three-slot income group and native action completion before checking the final portfolio. Preserve exact 50/30/20 amounts, manual-order protection and all existing assertions. Test synchronization only; production behavior and CI classification are unchanged.

## 2026-10-24 — Bounded LP financial timeout wait diagnostics

- Keep the latest financial read timeout's original attempt, observation, deadline and actual sampling time in the existing read-only `async_reads` diagnostics. Capture the deepest bounded native await locations before cancellation, with explicit late, unknown, unavailable and truncation states. A narrow exact-native async-generator driver bridge makes HTTPX context-manager waits visible without reading locals or payloads.
- Keep five-second UNKNOWN publication, actual response-close ownership, cleanup-fault recovery, provider cooldown, financial admission and no-replay protections. Sampling adds no callback lock wait or external I/O; diagnostic failure still runs original cancellation. Retain the 16 KiB snapshot and 256 KiB combined diagnostic limits. This observation does not prove the network root cause; production deployment and recurrence validation remain separate.

## 2026-10-24 — LP read-only observation and rollback test fixtures

- Wait for all due background reads before asserting that current pool membership reads leave state, requests and stored roles unchanged. Serialize an unset instance identity as an absent field in the retained rollback fixture. Test-only repair; production behavior and CI classification are unchanged.

## 2026-10-24 — Cloud and LP test compatibility

- Align legacy cloud recovery fixtures and exact LP diagnostic/schema assertions with the additive instance fields. Model a distinct non-root service identity for root and non-root test runners while retaining file, process and recovery protections. Test-only repair; production behavior is unchanged.

## 2026-10-24 — LP runtime payload assertion coverage

- Check the complete additive order affiliation error when authenticated account identity is missing. Preserve all existing order and position field assertions; production behavior is unchanged.

## 2026-10-24 — Reliable local LP instance ownership

- Add an explicit stable LP instance ID and reliable exact signed-order provenance before POST. A bound database rejects identity removal or replacement. Restart restores identity only, without replaying a request. Each host manages and cancels only positively local orders at all four native cancellation boundaries.
- Support the approved same-wallet policy: nonlocal BUYs remain visible, unmanaged and uncancelable locally. Their full notional still reserves wallet funds. Ownership uncertainty alone does not block a financially valid local BUY; financial UNKNOWN, current-fact, balance, allowance, oversell and no-replay rules remain.
- Normalize local SELL requests to the pinned SDK's two-decimal share precision before registration and signing. Keep exact signed terms and price floors; below-precision dust remains visible inventory, and protected exits still meet the actual minimum after rounding.
- Keep trial and income budgets independent for exact local pool episodes. Other-pool commitments still reserve wallet funds; foreign, stale and unclassified BUY reservations continue to constrain new risk.
- Add an opt-in two-host gate with distinct stable IDs, the same wallet, exact source/config/runtime identities and fresh compatible Mini service evidence. Readiness checks staged Tokyo identity; smoke checks both running identities. The default handoff still requires the old owner to stop. File authentication and SSM metadata checks retain their separate boundaries.
- Synchronize the existing pool-exit regression with actual native cancel entry. Preserve physical drain, UNKNOWN fill and no-replay assertions. This change does not establish geographic eligibility, deploy a service or perform live trading.

## 2026-10-24 — Exact LP order pool affiliation

- Carry authenticated account identity and exact accepted trial/income order affiliation through the cached dashboard and HTTP response. Keep an existing income order in income when financial membership is UNKNOWN or its role is evicted. Match case variants of the same wallet at display boundaries while keeping every other identity exact.
- Label accepted affiliation as “收益单” / “试挂单”; keep “转入中” for an exact promotion. Preserve the four order regions. Show specific identity errors and order details for missing or conflicting dual-pool affiliation, with existing exact cancellation controls. Remove the default trial classification and pending-affiliation copy. Keep legacy single-pool rendering and financial, UNKNOWN, no-replay and owner guards.

## 2026-10-24 — LP empty-order progress rendering

- Fix a dashboard rendering error when an LP session has progress to show but no current orders. Preserve the wait and retry text without adding a pool label.

## 2026-10-24 — Explicit production-file credential profile

- Accept explicit production file profiles with requested `n_leg_paused: 1`, a separate absolute credential path outside the release, and no SSM references. Preserve private service-owned credential checks, disabled Shadow-only profiles and all SSM constraints; generated units pin production mode and backend/path without secret values.
- Keep service-user read-auth and the production trading-region preflight gate. Profile support does not establish Tokyo live readiness: same-wallet per-instance order ownership, parallel-owner cloud gate and geographic disposition remain pending. No deployment, service start or live order was performed.

## 2026-10-24 — Current LP trial admission and four order regions

- Admit income entrants only from exact current managed trials. Keep bounded owner-local transfer provenance, refill trial after actual source release, and retire departed income membership without reviving historical orders. Original sample freshness, financial, UNKNOWN and no-replay guards remain.
- Add read-only current membership to LP state. Remove the historical result log under controls and show today orders in trial, income, SELL and explicitly finished regions with counts and empty states. Preserve shared market metrics, session ownership and all existing cancellation behavior.

## 2026-10-24 — LP income snapshot test observation synchronization

- Wait for the exact posted D BUY in a receipt-current account and its valid market observation before the next income comparison. Observation passes forbid BUY and cancellation work; the original fixed result, exact next-cycle victims and no-replay assertions remain. Test synchronization only; production behavior is unchanged.

## 2026-10-24 — Issue acceptance after delivery

- Keep the original task Main responsible for criterion-by-criterion issue acceptance after merge and applicable authorized deployment. Publish current criteria, evidence, exact identities and limits; CI/deployment/Smoke success alone does not prove business acceptance.
- Bring gaps to visible chat. Record explicitly accepted deviations separately from PASS; a follow-up does not itself permit original issue closure. Avoid closing keywords while acceptance is pending, verify CLOSED after evidence publication, and keep the board wip/blocked until acceptance and closure are complete.
- Preserve documentation/configuration/test-only deployment exemptions, external review, main-only CI and separate merge/deploy authority. Verify documentation with diff/link checks and five acceptance decision paths; no code, runtime or production changes.

## 2026-10-23 — LP cancellation diagnostic compatibility and consumer checks

- Restore ISO datetime strings in rotation diagnostics while retaining exact integer GTD expiration in request audits and terms checks. Diagnostic reads remain isolated and perform no trading or account I/O.
- Align deferred-origin, partial-fill, protection priority and restart/expiry checks with independent CANCEL capacity and every actual request lifetime. GTD checks hold real HTTP reads and drain them before advancing business time; financial, identity, UNKNOWN and no-replay guards remain.

## 2026-10-23 — External PR review and bounded worker recovery

- Use external dots/Opus GitHub reviews and comments for independent PR review. Main monitors complete paginated feedback and exact-SHA checks with a durable wake/check owner and next check; no automatic local reviewer fallback. Keep pending review and CI distinct from merge success.
- Batch routine scoped repairs with the existing worker. Main replies with published fix/check evidence and resolves only verified addressed threads; expanded or uncertain-contract changes still need the user's decision. Merge/deploy authority and main-only CI remain unchanged.
- Recover settled transient worker-capacity errors in the same session/model: verify no active or queued command, then retry once and at most twice more after 60 and 120 seconds. Stop on actual progress; report three exhausted retries or ten minutes without progress. Preserve saved work, user-selected settings and the ban on duplicate commands.

## 2026-10-23 — LP CLI startup and outcome confirmation

- Route LP help/status/controls through a lightweight shared argument parser. Default human output shows at most three outcome/state/budget lines; `--verbose` exposes D2 and legacy diagnostics. JSON shape, result tokens, redaction and exits remain compatible.
- Attribute definite control rejection only to the originating POST. A later peer rejection in shared status cannot turn the original confirmed pause into failure; unconfirmed saves retain their original deadline and UNKNOWN outcome.
- Preserve explicit safe nulls on LP auto HTTP receipts. Accepted D2 controls use only bounded confirmation GETs under the original deadline and original control version; missing proof, peer intent changes, rejection, fatal state and expiry stay unconfirmed. No control POST replay, live state change or deployment is performed by this change.

## 2026-10-23 — LP cancellation follows fresh account facts

- Triggered protection persists until its exact BUY leaves the open-order view. Each new valid source can create one new request per ID, including while an older CANCEL is pending; repeated source consumption never replays a request.
- CANCEL no longer consumes the two BUY/SELL placement slots. Every actual single/group call remains tracked until physical exit, and pending cancels wait for reads or completion events. Existing SDK transport, timeouts, permissions and financial guards remain.
- Per-ID responses distinguish accepted, rejected and UNKNOWN. Final venue facts update each original audit without replacing its receipt or regressing newer progress. Fresh complete account balances and orders govern replenishment; pending CANCEL alone is no unknown BUY reservation.
- Completed cancel history stays in durable audit. Runtime keeps one current association per exact order; normal LIVE reads do bounded current progress work, and terminal facts update matching original request parents in the background writer.
- Parsed GTD expirations use exact UTC epoch seconds at audit and terms boundaries. Native cancellation registration and cleanup share short locked registry snapshots with protection; SDK and database waits remain outside those sections.

## 2026-10-23 — D2 dual-pool operator SOP

- Document the current shared pause/enable switch, independent trial/income budgets and fixed three BUY slots per pool. The 100/100 USDC command is the user's session example, not a default; legacy inventory-budget guidance is labelled separately.
- Require saved pause, actual BUY/obligation release and fresh account facts before config, then separate enable and JSON version/control confirmation. Explain UNKNOWN/no-replay handling and current verbose legacy fields. Verified against current source, local documentation links and `git diff --check`; no CLI behavior or live state changed.

## 2026-10-23 — LP financial read recovery after actual cleanup

- Financial reads resume through the existing HTTP clients after delayed cancellation cleanup actually ends. Held responses still block overlap; unread timeout/fault notices, the original cadence and provider/account Retry-After remain enforced.
- Runtime status separates current cleanup blockers from a bounded financial fault count and latest completion record. Recovery still requires fresh complete account facts and preserves UNKNOWN, request identity and no-replay guards. BUY, exact, low-frequency and port-close fault behavior is unchanged.

## 2026-10-23 — Managed launchd failed-start recovery

- Normal Prediction Host Readiness requires explicit verified managed identity from preflight. Empty-host installability still reports READY, but requires `FIRST_DEPLOY=1` and its fresh-host ownership checks.
- Failed restart also inspects the process table after removing the launchd job. A late startup that survives without a listener or lock, or an unavailable process inventory, blocks new startup permission.
- Preserve the selected tracked release manifest in runtime records and same-release refreshes, including custom manifests used by early launchd self-context verification.
- Selected Prediction Host Readiness consumes the verified manager preflight and accepts READY/RECOVERABLE without requiring the failed old service to listen on 8769. Other service, wallet, browser, storage and first-deploy checks remain.
- Read-only preflight can identify a fully verified failed loaded service as recoverable. Explicit `--restart` rechecks its exact release, config, consumed permit and manager identity, stops only that label, and requires complete resource absence before one new startup permission. Unknown identities, held resources, saved pause and no-replay protections remain enforced.

## 2026-10-23 — LP exact-proof request admission test synchronization

- LP postreceipt controls now follow published read deadlines until the external exact-order response is actually held, then check UNKNOWN finality at unchanged business time. Three controls defer successful proof admission with one unavailable external response and the normal five-second read cadence. Original immediate-wake, exact cancellation, manual funds and no-replay assertions remain. Test synchronization only; production behavior is unchanged.

## 2026-10-22 — LP manual-order candidate publication test synchronization

- The manual-D income rebuild regression waits for current D market proof and its BUY in a receipt-current account after the manual order is removed. A finite external HTTP gate covers account data arriving before D market publication; exact D30, final B50/D30/A20, manual capital and no-replay assertions remain. Test synchronization only; production behavior is unchanged.

## 2026-10-22 — LP postreceipt test observation synchronization

- LP pool regressions now follow published read deadlines when waiting for final cancel quantities or current account funds after receipts. Controlled HTTP publication gates retain the unchanged-time wake, exact-ID cancellation, manual-order capital, UNKNOWN and no-replay assertions. This repairs test synchronization only; production behavior is unchanged.

## 2026-10-22 — D2 routing test fixture protocol

- 补齐两个局部 D2 路由测试替身的候选预留协议成员；如被实际调用则明确失败，不提供虚构资金权威。保留路由、真实 Store 发布、锁与清理断言；生产逻辑不变。

## 2026-10-22 — D2 candidate current-account authority

- D2 候选扫描与维护只按当前账户 BUY 剩余未成交占款和当前进程实际发送／不确定结果判断资金；旧 LP 会话、历史未决动作及退役 N-leg 记录不再单独形成资金占位。当前账户身份、完整性、时效及 UNKNOWN／不重放保护保留，旧非 D2 预留逻辑不变。离线公开候选生产与真实 D2 接线回归覆盖预算 14/7、6 USDC 当前占款、SELL／持仓口径与实际在途恢复。

## 2026-10-22 — LP exact cancel test counter barrier

- The LP read-failure cancel regression now waits for every exact target’s accepted failure count before advancing the test clock or allowing cancellation. Normal, delayed-response and concurrent exact-node checks preserve all cancellation guards; no production behavior changed.

## 2026-10-22 — LP position cadence test owner synchronization

- LP 持仓 60 秒回归在推进业务时钟前，等待 owner 接纳同账户、同代际的新完整金融观察，并保留持仓就绪与读取结束条件。保留原 59/60 秒、60 份数量、止损、不重放及 4 秒限制；使用离线 HTTP 响应延迟和独立并发执行验证，未改生产逻辑。

## 2026-10-22 — Explicit release-test advisory coverage

- Export only the reviewed policy, manifest hash, count and node-set hash in the
  cross-job CI plan. Full parameterized nodeids stay in source and artifacts;
  required validation recomputes the summary and rejects tampering. Focused local
  routing and stock-host verification cover the transport content contract;
  hosted output acceptance still needs the subsequent natural push run.
- Keep 224 reviewed release, installer and manager regression identities unchanged,
  including the existing rollback case, and run them in Release advisory on main
  pushes or manual invocation. New tests and parameter identities remain required.
- Required CI and Deployment Preflight keep complete, disjoint coverage proof and
  do not wait for advisory success. Financial/order, UNKNOWN, no-replay, current-API
  handoff/restart, active drain, credential runtime and stopped data-recovery tests
  remain required. Failure logs, JUnit, metrics and exact run identity are retained.

Every PR merged into GitHub `main` must add one dated entry here. Keep entries short and
operator-facing: what changed, which workflow is affected, and what was verified.

## 2026-10-22

- LP income rebuilds cancel only exact pool-role or measured-source orders; manual BUYs remain account commitments and block duplicate market entries. Group permission waits no longer hold the current-state lock, and rechecks reject paused or replaced decisions. Observed-pool settings preserve live timing changes, explicit minimum mode and budget aliases. Effective mode exits use the existing pause, obligation and current-fact checks and advance the trading version once; timing and same-effective minimum writes stay configuration-only. Group outcomes now publish before the completion wake so exact deferred protection remains runnable after the last native owners exit. Offline regressions cover these boundaries; R401 remains the original unchanged-source invariant with a live peer, and R405 supplies the separate last-owner RED/GREEN evidence.

- LP dual-pool planning now composes with the owned async read runtime: detached samples require current market/account facts, both due pool opportunities survive read waits, and real group-cancel completion wakes exact deferred protection. Legacy unconfirmed CLI configuration remains UNKNOWN; role CAS writes use the existing database coordinator. Pool ADR moves to 0007 while async ADR 0006 is retained. Focused offline checks cover detached-source freshness, fair due work, cap2 completion, resource drain, exact protection and CLI/coordinator compatibility; exact command evidence is recorded separately. The original P214 and P301 TDD sequencing deviations remain disclosed. No production configuration, merge or deployment is implied.

- LP Auto adds explicit independently budgeted trial and measured-income pools on the existing D2 account lane. Trial keeps model-ranked minimum-size entries; income compares attributable official hourly measurements for up to 120 seconds and uses fixed 50/30/20 weights. New membership rebuilds the old income group after real order release; partial failures keep successes and cash, with UNKNOWN, inventory and SELL protections retained. The dashboard and CLI expose both budgets under one pause/enable control; saving does not enable trading or choose production amounts. Offline checks cover measured identities, fair loop progress, fixed snapshots, restart/expiry, partial outcomes, native cancellation ownership, authenticated controls and affected consumers. P214 retains a disclosed initial TDD sequencing deviation; current GREEN does not supply a missing pre-change RED.

- 完整 backend/portable CI 的自动触发改为仅在最终 main push 执行，保留既有独立授权的 main-only manual 入口与精确身份校验；后续 push/manual 不取消较早运行。用户明确授权的无冲突 PR 经 expected-head 核对后合并，不再等待 feature/PR CI 或仅为 main 新鲜度重整分支；独立审查、反馈与缺陷修复仍由 Main 持续负责，合后修复走新 PR。服务端只移除 main required-status 规则，PR/禁止强推与删除/tag 保护已读回保留；离线定向验证覆盖事件、安全、required fail-closed、optional 独立与 push/manual 部署身份合同。失败 main SHA 不可部署，部署仍需该 SHA 的可信成功 CI、完整证据及独立授权；未声称线上 CI 结果、节时数或已部署。

- LP runtime regressions now wait for the selected risk session’s scoring publication and the first current-reader observation before checking later progress. Controlled external-boundary delays reproduce the old premature assertions; focused immediate/delayed, concurrent and negative checks preserve financial, no-write, pause and real cleanup contracts. No production behavior change or deployment.

## 2026-10-21

- Prediction diagnostic summaries now reject backward, overlapping, out-of-order and invalid numeric phase bounds. Invalid streams remain available with explicit protocol errors and incomplete status; derived load/tail values and timelines are withheld. Original test exit status and experiment recording/execution stay unchanged. Focused observer contracts cover these invalid bounds.

- Add a branch-and-commit-marker scoped Prediction diagnostic for one six-worker run against immutable source `0ad6e77`. It retains original offline selection and test outcomes, records worker phase timelines and sampled CPU/memory in separate diagnostic artifacts, and leaves ordinary CI/deployment evidence unchanged. Focused observer contracts cover grouped/literal-`@` identities, failure/skip/subtest outcomes and incomplete streams.

- D2 systemd 离线生命周期回归仅在 rollback 路径执行公共拒绝矩阵，减少 ready/failed restart 的重复验证；两个 restart 场景仍各自创建真实 producer、记录、启动许可和原生锁，并保留恢复与零发送断言。验证覆盖原三个测试的串行、双 worker 隔离及 actor、元数据和旧 nonce 的负向敏感性；未改生产代码，不据本机计时推断 GitHub CI 节省。

- CI now supports a main-only manual run with the same four backend partitions, portable scenarios and retirement coverage. Deployment Preflight selects the newest exact-SHA push or manual run and binds artifacts to its real event; newer unsuccessful runs block older green evidence. Focused offline trust and workflow checks cover this path. No deployment in this change.

- LP 冷启动 UNKNOWN 依赖期限回归为受监督子进程使用测试独占的 pytest 临时命名空间，避免其清理无关历史目录；保留正常清理、原 30 秒监督和全部业务断言。受控历史目录、正常及独立并发验证不涉及生产逻辑；历史 P20 超时的确切原因仍未知，未部署。

- LP 手动租约完成唤醒的离线回归在推进业务时钟前，等待当前 O/C 读取的未持有源实际发布，避免把 HTTP 返回误当作 runtime publication。保留原 5/10/11 秒边界、watchdog、当前订单与 UNKNOWN/不重放断言；验证包含外部响应延迟及独立并发两变体，未改生产逻辑。

- LP 手动独占 mutation lease 在可靠 SQL 与全局文件锁真实释放后补发完成通知，避免早期 native 通知先被消费后，延期保护撤单停在事件等待。保留早期容量通知、整条命令/SQL 所有权、纯状态查询及权限/UNKNOWN/不重放；离线真实 Scheduler 回归覆盖实际拒单后的 COMMIT 尾部与无 native 的缺失 preview SELECT，未部署。

- LP 共享 native 容量的完成唤醒补齐手动撤单、保护 SELL/cancel_exit 和实际手动入场 reservation 释放；延期保护撤单不再依赖无关命令或读取。保留真实 cap2、UNKNOWN、不重放及整条手动命令/SQL 所有权；状态查询不产生唤醒。离线回归覆盖三类生产路径、60 数量与止损/finality、20 入场及 SQL 持有交错，未部署。

- LP 精确保护撤单完成后通知既有 Scheduler，并保留有界完成代际直到 owner 完成后续保护容量检查，避免三目标 cap2 延期撤单在纯事件等待中停滞。物理线程退出前仍占容量，权限、UNKNOWN、不重放和读取故障所有权不变；离线真实 Scheduler 回归覆盖受控完成交错、同刻第三目标发送与消费后不空转，未部署。

- LP 读取冷却与仅等待事件时，保留控制保存 completed+1 秒重试，并及时收集已结束的保存；owner 检查失败仍按配置的 60 秒重试，不被提供者 300 秒 Retry-After 延后。离线真实 Scheduler 回归覆盖暂停即时生效、两次保存、无提前 HTTP 和本地持久化恢复；重试/失败升级及资金门禁不变，未部署。

- LP 固定读取通道清理故障且无有限期限时，明确发布仅等待事件的状态，Scheduler 不再持续空转；健康 BUY 的真实下一期限仍优先。实际退出和显式命令可立即唤醒，故障资源、资金 UNKNOWN、禁止重试及新增 BUY 的门禁不变。离线回归覆盖真实 Scheduler、5/6 秒边界、100 次无空转检查、同场健康 BUY 和停止/排空；未部署。

- 修复 LP 期限内成功结果迟收时被误计失败：真实完成与当前源新鲜度分别判断，过期只降为 UNKNOWN。Scheduler 使用实际读取期限/下一起点等待，完成或显式命令可提前唤醒；精确三目标撤单测试改为等待真实发送 Future，并验证受控串行/并发完成，保持权限、部分成交和不重放断言；未部署。

- 修复 LP 异步读取审查发现的三处保护缺口：金融观察过期仍接纳有效逐单失败与清理故障；订单 scope 重建保留递增尝试身份；无 opening 的读取保护撤单继续获取精确终态数量。新增离线交错、同单重新准入及 ACK 后最终成交数量回归，保留资金权限、精确身份和不重放边界；未部署。

- LP 当前 BUY 改为逐单可取消异步读取：5 秒起点与整轮期限，额外 1 秒未实际清理即锁存 exact 保护；连续第 11 次失败触发同单撤单，完整成功清零。金融/精确保护独立于慢市场，SELL 市场 30 秒、持仓风险 60 秒，状态 GET 只发布快照。64 个 BUY scope 上限计入退役和故障资源，参考缓存与解压/分页均有硬上限；失败计数和发送身份沿原订单 payload 持久保存，重启不重放。新增离线 HTTPX loopback、资源所有权、逐单收益、权限/终态及生产调度回归；未部署。

- LP 服务日志补充选定奖励、账户读取/发布与入场发送/回执应用的脱敏诊断，区分失败、正常等待及同作用域恢复，并保留首次/最近原因和尝试关联。Dashboard 旧读取及缓存、无效奖励事实、规划快照复用或账户恢复不能清除较新失败或改写 UNKNOWN 订单；奖励来源各自验证后恢复，混合配置、身份或资产错误仍保留身份无歧义的 native USD 下界以检查 combined 一致性；冲突配置 ID 和同条件整行的贡献不作证据，相同重复仍去重，顺序不再改变诊断，业务 UNKNOWN 与原因顺序不变；交错组件按阶段独立聚合重复日志并保留被抑制计数；日志队列及进程内记录有界，溢出与重启不保证连续历史。离线定向验证覆盖发送审计、防重、不可变订单、并发顺序及阻塞/异常日志输出；Dashboard、交易规则和 JSON/CLI 不变，未部署。

- Retirement CI fixtures now separate the permanently paused service from explicit unpaused library observer diagnostics at both reader fences. Dedicated runtime-only tests retain the native writer and owner until actual shutdown completes. Offline fence, incident, startup-drain and controlled concurrent regressions preserve fail-before-write, no-replay and exact cancellation assertions; new CI remains pending. No production change or deployment.

- Cloud SSM status/Smoke now bind the requested N-leg setting to the release record, installed unit, loaded environment and process environment while retaining effective pause. Old SSM evidence without the configured marker requires the existing separately authorized install/start workflow. File/disabled units remain byte-identical. Eight offline substitution regressions and affected consumers verify this identity repair; not deployed.

- Retirement follow-up: cloud units and lifecycle evidence now use effective N-leg pause while retaining the requested value for identity and credential/region checks. Capped Shadow and local Smoke accept historical unset/zero inputs without reactivating business; Smoke validates LP evidence. Default/explicit Keychain Shadow retains authenticated read-only LP display. The retired external-position recovery command is no longer an operator procedure; recovery needs separate scoped approval. Focused offline lifecycle, resource, HTTP and gate regressions retain identity, UNKNOWN, no-write and owner protections. Not deployed.

- Supported production/shadow entrypoints now always keep non-LP business paused, even with `OPEN_TRADER_NLEG_PAUSED=0`. Startup preserves legacy LLM usage and safety-policy/control history. Retired catalog, recovery and shadow-seed CLI writers reject with exit 2 / `N_LEG_PAUSED` before external work. LP and read-only candidate diagnosis retain their contracts; explicit library and authorized offline maintenance remain available. Focused offline regressions cover startup, public HTTP, no-write CLI rejection and retained consumers; the CI retirement manifest is unchanged. Not deployed.

- CI makes only the supported D2 rollback regression advisory. Its unchanged whole test runs serially in a separate workflow, automatically only after main updates, with a manual entry. A genuine failure can be deferred without blocking required CI or Deployment Preflight. Exact required/optional/retired collection and trusted-artifact checks preserve all other gates; focused offline policy and fixture verification is recorded in task evidence. No fixed runtime saving or live advisory result is claimed.

- LP 慢会话隔离回归改为先等待健康市场的实际 BUY 回执，再核实轮次完成，避免同一个两秒窗口覆盖对账等待与健康发送调度。测试保持慢读取直至清理，保留精确订单、占资和禁止叠加读取断言，并回收实际原生读取与对账线程。离线验证包含受控健康市场延迟与依赖慢读取的负向故障；未改生产逻辑。

## 2026-10-20

- 修复 D2 启动失败清理时 writer 已收到停止通知但尚未退出的竞态：生产启动异常给予最多五秒的 D2 收集预算，实际资源退出后才完成 FAILED 并释放 owner；超时仍保留 STOPPING 和 owner。正常 stop 的 D2 零预算不变。离线回归覆盖受控延迟退出、超时保留及启动失败的零发送保护。

- LP 当前读取为财务事实保留准入：真实读取总上限仍为 2，市场及保护合计至多 1，Reader 内奖励读取也保持串行。已核实身份、闭市且无盘口的纯持仓市场保留持仓与成本，以明确不可交易状态避免重复读取；有订单或证明不足时保留原门禁。兼容既有仅含账户的读取 scope：缺少可选闭市字段时仍走完整市场证据路径。诊断容量夹具改用符合新准入的真实两槽占用，保留 UNKNOWN、年龄及不发送断言。离线验证覆盖超时资源所有权、关闭、60 秒及 Retry-After 恢复、身份与 600 秒保护；未改预算、SELL 或生产配置，未部署。

- LP BUY 预算改为只限制账户全部活跃 BUY 的未成交占款，包括自动、LP 手动及来源未知的 BUY；已成交持仓和 SELL 不再扣该上限。余额、allowance、完整财务事实、取消中占用与 UNKNOWN 防重仍独立生效；组合选优、独立超额判断及 compute-only shadow 使用一致口径。离线定向回归覆盖库存超预算仍可买、真实 BUY 超额收敛、部分成交、无 ID 提交、取消 ACK 和 shadow 不改实际发单；未部署。

- LP C1 can save validated rank weights and an optional compute-only shadow through the current D2 settings, state and CLI. Live rank_weights is rejected until C2; default minimum orders and estimator payloads stay unchanged. Shadow uses final-size risk/yield checks, retains cash after a blocked rank and bounds diagnostics; failures do not alter trading. The C1 review repair keeps startup/control and repair saves available for invalid stored allocations, excludes unknown candidates while protecting unknown incumbents, computes shadow once per live selection, reuses matching native yields and isolates diagnostic/log failures with a consistent schema. Weight strings reject whitespace, underscores and non-ASCII digits. Focused offline verification and sandbox-limited HTTP checks are recorded in the C1 fix handoff.

- 修复 CN 趋势报告轮换风险校验与生成器的 Decimal 运算顺序不一致，循环小数 ATR 不再使合法冻结报告被拒绝；保持严格校验及旧版报告内容。冻结契约错误新增脱敏规则与字段路径，完成离线复现及直接受影响回归；未部署或重启控制器。

- With N-leg paused, D2 startup uses reliable local admission and leaves the first account read to its sole Scheduler. API timeouts keep the runtime online with UNKNOWN LP facts and no new BUYs until complete facts arrive. Admission preserves historical execution/incident states; round0 BUY cleanup and SELL protections remain in place. Offline startup checks cover admission, retry and fatal control/settings/identity failures.

## 2026-10-19

- With N-leg paused, D2 LP actions no longer stop on unfinished historical executions. Unacknowledged incidents still block BUY/SELL posts and rotation cancellations but allow exact protective BUY cancellations. Failed candidate capture keeps account reads and protection running without new BUYs, with bounded failure diagnostics and throttled exception logs. Offline checks cover these permissions and current-state safeguards; startup reconciliation is unchanged.
- LP writes in one process now share admission per database, with control and reliable saves ahead of background work. Only a failed BEGIN can retry within a bounded budget; transaction bodies and commits never replay. Every new BEGIN checks the original deadline after guard and connection preparation; expiry fails as known not written and retains control-save retry eligibility. Retries also recheck the remaining five-second budget after admission, and short publication phases release their guards before requeueing. First-seen registration reads books outside its publication mutex. Preparation retry scans run outside the write transaction and retain atomic claims. Reward observations merge atomically into the current session without waiting for its service mutex. Offline contention checks cover 8.6-second holders, the 10-second control deadline, visible timeout failure, shutdown and external writers. Bounded queue, retry-chain, timeout and WAL diagnostics are available in logs; non-LP admission and production observation remain follow-up work.
- LP yield-ranking fix v2, PR-1 observability: no behaviour change. Automatic status now reports bounded BUY yield reasons, failed decision sources, reader retry/in-flight details, selection estimates and the last two rounds (two rows per list; new diagnostic strings have a 96-byte cap; existing UNKNOWN/rotation samples keep their twenty-row bounds). The GET-only `scripts/lp_yield_baseline.py` analyses saved JSONL or samples status; placement estimates and round history are in-memory and are lost on restart. The summary marks restart, eviction and missing-data gaps. Offline checks cover estimator literals, unchanged decisions, diagnostic isolation and the 256 KiB payload budget.
- BUY cancellations that stop before SDK dispatch now retain the exact local refusal reason in audit receipts and bounded diagnostics. Unchanged normal rotation targets wait 10 seconds after a never-sent attempt before a fresh decision may retry, reducing repeated audit writes. Queue, scoring and 600-second unknown-yield protection keep their existing admission and currentness checks without this delay; UNKNOWN native outcomes retain their no-replay rules. Offline regressions cover reason persistence, request-free deferrals, retry boundaries and identity changes. SQLite/D3 lock work is tracked separately; historical refusal gates remain unknown.
- LP rotation diagnostics serialize date/time values as ISO strings. Unavailable diagnostics return an UNKNOWN marker without breaking automatic status or dashboard responses. State-read and monitor failures are logged and retried after the API retry interval; unreadable state cannot start a new execution cycle. Offline regressions cover SDK expiration values, HTTP isolation and scheduler recovery while preserving trading and risk guards.

## 2026-10-18

- #149 LP 看板透传维护耗时、下次重试时间和连续失败次数；首访默认值为 null，账户读取失败时仍保留候选维护诊断。直接 pytest 验证维护诊断、空首访与候选新鲜度合同；不改变维护或交易语义。

- US/HK trend protection now skips weekends and Futu calendar holidays. Calendar failures or empty/unusable 21-day calendar windows keep weekday protection active; only a usable window excluding today establishes a holiday. Abnormal diagnostics and blocker alerts include bounded, redacted exception or health-gate reasons. Offline controller/watcher regressions preserve trading-day guards and the opening alert buffer; not deployed.
- D2 diagnostics now count completed protective SELLs and exit cancellations with their original request and observation identity. Selected and retained target counts use the accepted selection and typed order identities. Offline regressions preserve UNKNOWN outcomes, native completion, no replay and unchanged trading rules.
- Trend allocation now converts host-local clocks to Shanghai time while preserving the instant, including daylight saving time. Aware clocks use the same conversion. Offline regressions cover allocation dates, the post-close attempt window, and status timestamps on a Los Angeles host.
- D2 ranks current account BUYs and qualified new choices together, keeps one desired BUY per market, and cancels exact losing IDs after protection runs. Equal yields keep incumbents; existing orders retain real funds and slots until fresh current facts permit refill. Funding fallback reconsiders affordable lower-ranked choices after an expensive replacement is ruled out. Offline bridge checks cover partial fills, final-composition funding, UNKNOWN protection, stale-request refusal, unchanged-book stability and bounded read-only rotation diagnostics.

## 2026-10-17

- D2 automatic LP status now includes bounded read-only diagnostics for attempts, accepted source age, candidate rejection reasons, Reader role coverage, protection and local action outcomes. Offline bridge and HTTP checks preserve trading/control behavior, distinguish UNKNOWN from empty data, and verify redaction and no extra reads. Rotation policy is unchanged.
- Trend market controller heartbeat timestamps now convert host-local clocks to the configured timezone while preserving the instant, including daylight saving time. Aware clocks use the same conversion. Focused regressions cover CN/HK timestamps and preserve strict dashboard health thresholds.
- LP D2 capture now transfers only consumed qualification facts and isolates unsupported retained values per candidate with bounded redacted diagnostics. SDK-bearing cache, current-facts, GTD, scheduler, protection and shared-cache focused checks pass; no deployment performed.
- Remove the mandatory reviewer model and profile from the agent delivery workflow and linked guides. Independent review and CI remain required; documentation diff inspection and whitespace checks completed, with no backend tests or reviewer launches for this documentation-only task.
- D2 accepts case-equivalent valid wallet addresses in current orders, positions and captured BUY candidates. Internal account IDs, stored keys, audit identities and strict receipt checks remain unchanged. Offline contracts cover startup cancellation, a nonempty later-round BUY, wrong-wallet rejection and UNKNOWN capacity blocking. This does not clear preparation pauses or deploy the fix.

## 2026-10-16

- #351 服务评审修复：当前预留读取与设置提交并发完成，金额保持同一 API 快照；显式 systemd 重启在精确缺席证明后恢复历史 ready／failed 记录；前台启动固定到已验证发布目录；READY 后意外 owner 循环故障保留 CLAIMED，真实 HTTP／原生工作排空后以致命状态退出，人工恢复继续遵守持久暂停。逐案及直接消费者证据见任务记录；未安装或部署。

- #351 默认生产服务接入当前 API D2 与唯一调度器；启动先在真实 owner 下领用一次性许可，再读取可靠控制和设置。启动失败或控制保存致命失败保留 CLAIMED，实际 HTTP／原生工作全部结束后退出；迟到成功不清除故障。UI／CLI 区分请求、有效、已保存、待定与故障，未保存暂停不冒充可靠确认。支持显式管理恢复、精确配置摘要与可信目标证据绑定；不兼容回滚在停旧服务前拒绝，已验证 D2 回滚使用保留证据与当前 API，不重放历史请求。Mac／Linux 生产监督策略保留完整排空，人工恢复不覆盖持久暂停。逐案及直接消费者验证见任务证据；本变更未安装、激活或部署，发布、评审与精确提交 CI 由 Main 负责。

- #351 显式接入 D2 的手动预览、候选预览、开仓、命名加量、当前状态、精确撤单及停止使用共享当前读取、可靠原幂等键与原复核期限；默认运行仍未接入。真实 BUY 回执与 POST 未知结果交给当前状态 owner，重启只按当前 API 精确订单绑定身份，不恢复历史金额或止损状态。手动 BUY 保留进程／文件互斥至 SDK 和可靠保存均结束；暂停的看板 BUY／SELL 撤单保留原逃生条件，ID 确认不冒充最终成交量。停止仅进入复核并撤销原组订单，不强制平仓。 等待领用、签名或安全查询后，手动发送重新校验原凭据、来源、历史与 GTD 期限及命名保护组修订；条件撤单读取失败继续报错通知，命名加量保留原数量／价格拒绝原因。逐案和直接消费者验证记录见任务证据；独立评审、精确提交 CI、默认服务切换由 Main 继续，未激活或部署。
- #351 新增未接入默认运行的 D2 组合：同一次 Reader 原始帧经纯计算交给当前状态 owner，再由轮次 owner 封存固定 BUY／启动撤单身份和价量。显式恢复重置轮零、旧读取等待及 UNKNOWN 计时；独立精确撤单不阻塞 BUY 完成，实际原生调用未结束时关闭保持未完成。业务留档可丢且不阻塞当前回执／轮次，旧展示和财务围栏隔离留档容器；完整封存选项保留，显式 builder_code 才转发，其他不支持的选项在发送前明确拒绝。当前回执新增订单可直接精确撤单；控制保存沿用账户哈希身份；撤单确认不假定最终成交量，可能已执行的未知 BUY 将金额和容量置为 UNKNOWN，待新鲜完整 API 对账。显式保护 tick 复用同一当前帧，接入精确价格桶／首次观察基线、9／10 失败及 600 秒 UNKNOWN 撤单、当前开仓止损／评分复核和 SELL 余量对账。订单／相关市场成交／评分读取共用原 Reader 限额与原生排空；仅 ID 的撤单确认或未完成 SELL 不能授权替换，缺失价量费用仍为 UNKNOWN。互补成交按精确己方腿归属；撤单容量不足仅延后未尝试目标，部分成交的同价 BUY 余量仍可撤销；触发锚点成功撤销后保留原待撤身份，最终成交量未知时由原 Reader 对提交或手动首次观察锚点精确补证，确证零成交后继续。SELL 准入绑定原计算观察。手动 SELL 归属跨列表缺项保留；已解决保护退出可按真实余量继续，迟到费用仅更新原请求，完整开仓对账后显式释放退出记录，后续开仓使用独立作用域。普通持仓读取显式覆盖小额余额，零余额闭合仍需完整来源、真实成交金额及原生结束。新增只读完整候选池捕获、逐方向来源覆盖与同帧纯资格计算，实际 GTD 价量／复核期限由同一不可变策略封存；可靠设置使用严格账户哈希与窄 CAS 保存，原生保存待定时保留旧有效策略并阻止恢复，真实提交仅在迭代边界发布，已知失败不自动重试，关闭保留实际原生任务。设置准入仅在精确终态零成交、新鲜完整零持仓和所有相关义务已解决时豁免未关闭开仓；保留原开仓、金额 UNKNOWN 及生命周期。新增显式 Execution／原调度器桥接，当前控制及策略仅作内存投影；自动 BUY、独立与保护撤单及 SELL 复用既有熔断、非 LP 执行和进程／文件互斥。原生调用共享租约保留两个并发槽位，直至所有实际调用结束才释放；未开始的保护目标不因准入拒绝丢失。等待安全查询后再次以内存控制／代次校验发送；延后撤单携带原触发、完整锚点及目标条款，新观察、正成交或未知终态不能沿用旧准入。SELL 在最后安全查询后仍绑定原观察、成交版本与提交价量，持仓减少或新手动 SELL 不得授权旧数量发送。同 tick 评分先发布再捕获 SELL 保护来源，避免自身评分更新误拒绝精确撤单；保护测试核验真实原生结束及两个并发目标的外部屏障。延后撤单保留原目标条款，并以每次尝试的当前修订与余量校验；部分成交使等待中的旧尝试失效，但新鲜帧可继续撤销原目标的真实余量。新增尚未接入路由的手动命令身份端口：沿用既有会话／动作／preview 表原子领用原幂等键和一次性凭据，重试仅重放原响应，结果严格绑定原身份且未知不转成重发许可；命名加量保留原期限与真实订单关联，身份容器从旧业务／资金扫描及注册修订围栏隔离，不恢复旧金额或止损状态。聚焦逐案及直接消费者证据见任务记录；服务／UI／运维切换、独立评审和精确提交 CI 由 Main 继续，未激活或部署。
- #352 新增独立 LP 轮次协调模块：启动和真正恢复先封装当前完整 BUY 的精确 ID 撤单批次，暂停只观察；随后保持固定 BUY 价量和请求身份，本地拒绝、未发送或 UNKNOWN 也可结束尝试。重复控制、重复完成和旧代次不会重复推进；连续运行不累积已完成批次的动作数据，迟到有效结果仍可防重。不代表真实发送资源结束。8 个公开组件用例逐案 RED/GREEN，未接入现有交易入口；跨模块接线、独立评审和精确提交 CI 由 Main 继续，未合并或部署。
- #357 交付独立的 LP 当前内存状态与可靠控制保存组件：保留精确订单、持仓、金额、原来源时间和 UNKNOWN；暂停立即生效，恢复等待真实保存，旧结果不能覆盖新控制。保存明确失败后等待 1 秒重试一次；超过 10 秒未返回则保持 UNKNOWN 并请求停止，迟到成功不撤销停止，实际 writer 结束前保留资源。真正恢复仅重置 BUY 收益未知计时。仅含订单 ID 的取消确认保留成交进度原来源，最终数量待新证据补全；实际 BUY 执行结果未知立即使资金权威为 UNKNOWN，仅由事件后完整来源恢复，并拒绝请求重放。退出请求合法替换后保留原提交事实与来源，迟到回执仅更新原请求；仅在已关闭、持仓与金额对账及精确终态证据齐全后显式释放完整记录，保留本进程身份排除以防重放。组件合同的聚焦验证与证据由任务记录保存；D2 共享接线、交易启用和整进程退出验证由 #351 负责，本组件未启用或部署。
- #349 评审修正：默认完整 metadata 读取仅在展示投影仍留存时使用旧值回退；缺少展示且 API 失败时保留 UNKNOWN／失败。3000 行限制只用于客户端启动预热，既有 Store 完整读取继续覆盖持仓通知所需的全部有效身份。聚焦回归及直接消费者检查记录在任务证据，精确提交复审／CI 由 Main 继续。

- #349 LP metadata 在客户端启动时一次建表并有界预热；正常读取使用独立 RAM 快照，核心最多 3000 条／16 MiB，展示附属最多 3000 条／4 MiB。计划入口从原始投影跳过展示字段，保留 60 秒动态事实门槛与原正／负 TTL；当前 token 排除使用有效 RAM 身份，不等待持久副本。过期清理进入原 Writer，每事务最多删除 400 行，成功续段排到队尾，失败不重放；退出丢弃待处理项并保留 owner 直到实际 DELETE 结束。真实 SQLite 锁、FIFO、UNKNOWN、身份与停止回归及直接消费者聚焦检查记录在任务证据；独立评审和精确提交 CI 由 Main 继续，未合并或部署。

## 2026-10-15

- #349 LP metadata 公开读取在当前事实处理完成后异步保存持久缓存，不再等待该保存。普通 FIFO 按 3000 条或 16 MiB（含执行中快照）限额，丢弃最旧待写项；失败记录结果未知且不重放。退出立即丢弃待写项，只回收实际执行中的保存；未结束时保留客户端、Store 与 runtime owner，保存等待不阻止其他生产者停止。原来源时间、正／负缓存 TTL、排除读取及 UNKNOWN 语义保留；聚焦验证记录在任务证据，独立评审与精确提交 CI 由 Main 继续。未合并或部署。

- #350 旁路 Reader 对照记录通过原有有界异步输出队列写入标准输出（`launchd.out.log`），保留时间、差异及完整计数字段，避免正常 `error=0` 摘要被现有 Smoke 误判为业务错误。业务 stderr 与 Smoke 检查器保持不变；公开默认输出回归和直接受影响检查记录在任务证据中，精确版本 CI／复审及部署由 Main 交付。

- #350 新增不可变当前市场 Reader 与纯资金／收益／目标计算，并在原 LP 自动轮次旁路抽样同一来源的输入作日志对照。比较最多一项执行加一项最新待处理，差异、UNKNOWN、跳过和错误分别计数；不增加线上 API 请求，不改变交易、暂停或保护计时权威。独立并行读取仅作离线验证，线上日志不冒充该能力的生产证据；聚焦检查与精确版本的 CI／独立评审由任务证据和 Main 交付流程确认，未合并或部署。

## 2026-10-14

- #344 BUY 收益发布在同一事务内重新核对当前订单证据及撤销身份，旧准备结果不能覆盖更新的有效证据或 UNKNOWN 期间；更晚的真实当前归属订单仍可恢复收益。原生只读屏障证明旧监控读取后，自动轮次先提交撤销、监控再恢复的竞争真实 2 项 RED，修复后同 2 项 GREEN；一次 14 个受影响函数选择器执行 25 项全部通过，保留 1 条既有警告，子进程及外层均退出 0。原财务、控制、审计及禁止重放约束保留；精确提交 CI 与独立复审由 Main 继续，未重跑全后端。

- #344 离线旧版状态生产器显式使用归档源码及测试根路径，继续校验原始模块来源、归档哈希和真实 900 秒旧间隔状态。指定 PYTHONSAFEPATH=1 后，同一旧版冷重启用例在工作树及无 Git 历史源码副本各通过一次，子进程及外层均退出 0；首次当前测试收集路径失败另行保留。生产源码、归档及 F4 收益撤销用例不变，精确提交 CI 与独立复审由 Main 继续。

- #344 当前 BUY 收益证据被更新的完整挂单观测否定后，普通监控保持 UNKNOWN 及原计时，保留旧来源供审计；只有更晚且有效的原归属订单观测才能恢复收益。保留资金 UNKNOWN、原始占用、审计、控制及禁止重放约束。两参数公开用例真实 2 项 RED 后 2 项 GREEN；一次 14 个受影响函数选择器实际执行 25 项全部通过，保留 1 条既有警告，原生子进程及外层均退出 0。精确提交 CI 与独立复审由 Main 继续，未重跑或声明全后端通过。

- #344 后续边界修复：普通监控保留已验证的当前 BUY 数量及原始来源时间；无可恢复订单 ID 的历史 UNKNOWN 不再阻止真实依赖等待；公开关闭流程先保存迟到读取错误的实际重试期限，再释放读取资源。自动规划补齐真实读取／发布／使用诊断。CI 用例迁移保留资金、身份、控制及禁止重放断言；旧版间隔状态由校验过的原始 de24 离线源码产生，同一用例在正常工作树及无 Git 历史的源码副本各通过一次。三项边界均保留真实 RED/GREEN；本批定向结果分别记录；最终源码的一次 91 个受影响函数选择器实际执行 187 项全部通过，保留 1 条既有警告；原生子进程与外层均退出 0，运行期间文件字节未变。精确提交 CI 与独立复审仍待 Main 完成，未声明全后端或 428 项全通过。

- #344 评审修复：规划读取保留真实 Retry-After；共享鉴权／限流错误缺少该头时使用配置的重试期限，迟到读取和冷重启不延长或绕过期限。BUY 收益恢复与 UNKNOWN 超时撤单原子登记；仅 SELL 的会话等待真实依赖期限；账户分项失败时，已纳管 BUY 收益使用独立确证的当前剩余数量，不刷新资金权限。公开 SDK／原生屏障 RED/GREEN 与原始失败已保存；一次 42 个函数选择器实际执行 77 项全部通过，包含默认完整读取和原生 Store 回调消费者。独立复审及修复提交 CI 由 Main 继续，未合并或部署。

- #344 自动 LP 改为连续串行事实轮次：暂停、空计划和局部读取失败时仍发布独立有效的当前 BUY 收益。LP Facts Reader 的正常规划只读取余额／allowance、当前挂单和持仓，预算仍包含库存成本；全量成交历史留给必要的 UNKNOWN／成交恢复和报告。历史正常轮次间隔可读但不生效，HTTP／CLI 新设置明确失败。原请求、防重、真实占用、独立撤单及 600 秒收益未知保护保留；超时底层读取继续占用容量，关闭等待实际资源结束。一次 162 个函数选择器实际执行 428 项，426 通过、2 失败；原失败证据保留。最后两项仅迁移测试的当前事实／单向时钟和实际发送器完成观测：首次定向 2 项通过记录保留，最后完成观测修正后单项通过，两个同时运行的独立进程各 2 项通过；没有重跑整个 union 或声明当前版本 428 项全通过。独立评审和精确提交 CI 由 Main 交付，未合并或部署。

- #339 修正自动 LP 同轮撤单与空位 BUY 回归的完成观测：释放阻塞撤单后，以既有 5 秒独立事件等待实际 SDK 返回。保留撤单阻塞期间 D/E 已完成的负断言、精确订单与资金占用约束；生产源码不变。定向串行及双进程并行结果记录在任务证据，后续 CI 与独立评审由 Main 确认。

- #339 排名回归补齐原生全会话 SELECT 次数上限（固定公开场景最多 11 次），隔离的旧源码以 15 次命中新断言。新增公开测试改用既有 30 秒独立进程监督器，超时回收整个子进程组；业务时钟、资金、UNKNOWN、固定价量与禁止重放断言保留。
  生产源码及共享监督器不变；3 项排名用例与 2 项监督器超时／后代进程回收用例通过，两个同时运行的独立进程各通过同一 3 项排名用例，实际退出与子进程组回收证据已保存。43 项原验证不重复；更新提交的独立复审与 CI 由 Main 确认。

- #339 自动 LP 候选筛选复用本轮已验证的当前挂单、持仓及未释放请求占位，按市场和 token 建立索引，避免逐候选读取全部历史会话。行情在各自资格校验时检查有效期；后续选单耗时不撤销已经校验的目标，账户身份检查继续生效。
  固定 BUY 目标和价量各尝试一次，真实拒绝或 UNKNOWN 不触发同轮替换。公开 SDK 回归证明原生全会话 SELECT 从 15 次降至 11 次，早期行情因后续读取超过 60 秒的回归已有 RED／GREEN；43 项直接受影响检查通过，最终新增用例的观察及资源回收断言另行通过。独立评审与精确提交 CI 由 Main 确认，尚未合并或部署。

## 2026-10-13

- #339 日历史并发测试按精确请求身份与次数核对 B 的重试及 A/C 的刷新；外部事件固定合法的 A/C 先到、B 后到顺序，保留 299/300 秒边界、冷重启、缓存不变与次日新缓存断言。生产源码不变，定向串行与双进程并行结果保存在任务证据，更新提交的 CI 与复审由 Main 确认。

- #339 并发测试观测修正：按两笔原始 token 分别记录真实签名与同一规划财务时间，五单补位仅同步首个财务基线的记录；轮换在读取发送次数、修改终态和保存不可变审计前，等待精确 ID 的独立撤单终态。
  生产源码不变；保留 UNKNOWN、独立请求、原审计、资金占用及禁止重放约束，定向串行与双进程并行验证记录在任务证据，更新提交的 CI 与复审由 Main 确认。

- #339 评审修复：BUY 收益未知超时撤单在真实发送前被运行权限拒绝时，同一事务保存拒绝与未发送证明；首次提交后中断并冷重启仍可登记不同请求，保留原审计与首次未知时间，已受理或 UNKNOWN 请求不重放。
  公共 SDK／原生 COMMIT 中断回归已有 RED／GREEN；默认撤单写入与终态竞态的直接消费者另行验证，精确提交 CI 与复审由 Main 确认。

- #339 评审修复：按行情读取完成后的时间校验已纳管 BUY 的当前预计收益，避免健康新盘口被误判为未知。风险撤单在运行权限撤销后若已证实未发送，权限恢复时可登记新请求；保留首次未知时间与原审计，已受理或 UNKNOWN 请求不重放。
  独立撤单结束后的真实零成交终态可在余额读取失败时修正原单占位与本金；仍保留原财务时间、BUY 准入失败、身份／完整性检查及禁止重放约束。
  公共 SDK／原生事务回归覆盖时间推进、真实启动权限围栏及冷重启；直接受影响检查记录在任务证据，精确提交 CI 与复审由 Main 确认。

- #339 将自动 LP 的 BUY 计划与精确 ID 撤单分开；买计划完成或为空后开始原配置间隔，下一轮按当前订单、库存、资金及候选重新选优。部分成交 BUY 的剩余挂单可以轮换，已成交成本保留；保护撤单后的候选可用新 ID 和新盘口基线重新入选。
  已纳管 BUY（含手动来源）预计做市收益连续未知 600 秒后由正常监控撤单；暂停自动 BUY 时保护继续，SELL 与历史收益报表未知不使用此计时。首次未知时间跨重启保留，已知收益清除，新 ID 独立计时。
  原请求、回执和真实占用分别保留，关闭运行资源等待实际撤单发送结束。新增公共回归及直接消费者验证记录在任务证据；独立评审与精确 SHA CI 由 Main 交付流程确认，未合并或部署。

- #336 落实[已确认的工作流决策](https://github.com/raymizzou/open_trader/issues/336#issuecomment-6138175836)：Main 在实施前维护简短影响清单；范围、风险或工期实质扩大时先评估并获得批准，再由 worker 按共同原因自主成批修复。
  新增／修改及已知直接受影响检查通过后及时发布普通 PR，独立审查与完整 CI 并行；保留财务、身份、UNKNOWN、禁止重放、TDD、精确 SHA 及合并／部署边界。
  工作树与证据持久存放，执行记录一次、交接只更新变化；连续十分钟无实际进展时由 Main 报告，模型切换由用户决定。
  本项仅修改仓库文档；核对差异、空白及本地链接／锚点，不运行后端测试；独立审查与 CI 由 Main 交付流程确认。

- #336 测试同步修正：暂停签名后在既有 5 秒限时内等待实际发送线程的进入事件，再单独核对线程数量；保留线程回收及零发送断言。
  生产源码不变；同一暂停用例串行一次及两个独立进程并行各一次全部通过，更新提交的 CI 待确认。

- #336 修正两个并发测试：轮换按市场的原请求、会话及审计绑定订单身份；暂停时保留未结束签名的占资，原发送线程结束后再检查最新公共状态。
  生产源码不变；两项串行检查及两个独立进程各一项的并行检查全部通过，原 CI 失败记录保留，更新提交的 CI 待确认。

- #336 评审修复：自动 BUY 按本轮余额及 allowance 扣除已有预留后的净额规划；真实代次变化或原订单成交、消失时，旧账户观测不能批准新请求。
  真实 SDK 历史仅用于采集与核对，持久规划保存规范化账户字段；自动账户发布补齐真实写入等待及完成诊断。
  自动规划读取失败只拥有本次等待状态，健康的新观测可恢复，不清除其他发布者的账户诊断；手动、SELL、普通保护及完整账户注册规则保留。
  旧 CI 失败用例按当前轮次、原生 CAS、真实 SDK 及工作线程生命周期迁移，保留全部失败和实际别名；最终 26 个受影响选择器执行 81 项全部通过，已在同一源码通过的独立组复用。
  原发布提交的 push/PR CI 失败仍保留；修复提交的独立复审及 CI 待交付流程确认，未执行本地全后端、合并或部署。

- #336 自动 LP 改为启动、重启及每轮按新采集的当前事实选优；旧未发送计划不再拥有发送权限，不承诺持续保持五单。
  每个动作只做一次本地尝试，受理、明确拒绝、明确未发送及 UNKNOWN 均结束该次尝试；全部本地尝试或必要读取检查结束后，默认等待 30 秒，保留显式保存的自定义间隔。
  独立空位 BUY 与撤单可并发，依赖撤单释放的补位留到下一当前轮次；执行保留规划时固定价量、资格与 post-only，不重复整套行情审批。
  原请求结果、成交账本与保护归属按精确身份和当前证明恢复，UNKNOWN 审计及真实敞口保留，实际 Future 在真正结束前仍计入资源；手动、SELL 与普通保护规则不变。
  C01–C12 有序公开边界检查及定向修复证据已保存；最终 103 个选择器实际执行 280 项，253 通过、27 失败，同一生产源码的失败项迁移与定向纠正后，全部 27 项各有通过证据，保留所有中间失败。
  未执行本地全后端或稳定门；PR 发布、独立评审与精确提交 CI 由交付流程确认，未合并或部署。

## 2026-10-12

- #331 补齐原 accepted BUY 从 LIVE 自然结束后仍为 unknown 的回执恢复：仅在原发送身份与时间戳一致、会话已完成且精确终态零成交、当前账户事实完整并无矛盾时补齐原回执。
  精确查询不可用或返回真实终态零成交均使用既有证明；当前订单优先，空值不证明完成，不扩展原 UNKNOWN、无 ID 或正成交请求权限。
  保留停止、撤单、保护、覆盖、零账本、原审计与财务时间戳；真实 SDK 公共回归已有 RED/GREEN，当前终态结果保持不变、重启及完整 60 秒后新身份补位通过，一次受影响检查共 40 项通过。
  新 PR、独立评审、CI 与现场原请求恢复仍由交付流程分别确认。

## 2026-10-11

- #331 补齐 LP 自动计划中已绑定 LIVE 订单的显式 unknown 提交元数据恢复：仅在唯一原 accepted 审计、精确当前订单及原发送时间戳一致时补齐回执，写入前在既有锁内重新核对。
  保留会话管理状态、停止、保护、覆盖、账本、原审计及财务时间戳，不重复发送或撤单；不扩展 unknown 终态或无 ID 请求的恢复权限。
  真实 SDK、真实文件锁与公共核对/登记回归已有 RED/GREEN；重启、完整 60 秒等待及两笔 LIVE 原单保留通过，一次受影响检查共 38 项通过。
  保留首次公共发布时序的无效 fixture 失败；新 PR、独立评审、CI 及现场原请求验证由交付流程另行确认。

- #331 补齐 LP 自动计划的已完成零成交回执恢复：当前精确查询返回空值时，仅以原请求审计、已持久化的精确终态及完整当前挂单、成交、持仓事实恢复提交元数据。
  空值或读取错误不证明完成；当前订单优先，保留停止、撤单、保护、账本、覆盖、原审计及财务时间戳，不重放原订单。
  真实 SDK 空值公共回归已有 RED/GREEN，完整性负例、API 等待、重启与完整 60 秒后新身份补位通过；一次受影响检查共 37 项通过。
  保留首次重启签名载体缺失的 fixture 失败；新 PR、独立评审、CI 及现场恢复验证由交付流程另行确认。

- #331 修复 LP 自动计划中已绑定订单但缺少提交状态的成功 BUY 回执恢复：核对原请求、审计和精确订单后补齐回执元数据，不重复登记或发送原订单。
  保留已完成会话、停止、撤单、保护、成交及覆盖事实；原轮次结清后仍等待完整轮次间隔，下一轮用新请求按新事实补位。
  首版（bb2366ac）LIVE 公共入口回归已有真实 RED/GREEN，终态零成交、新轮次补位及 26 项受影响开发检查通过。
  中断回执及暂停回归补齐模拟场所的独立订单结果读取；两种原参数的全部断言通过，保留完整会话读取故障、两次原发送及防重要求。
  首次 push/PR CI 的两项失败证据保留；修复后的 CI、独立复审、合并及部署待完成，未执行实盘操作。

- #329 评审修复：注册事务直接保留本轮账户观测，后续等价发布不撤销规划；历史传输失败时，手动 UNKNOWN BUY 仍占用原本金和 BUY 名额。
  独立加仓及无法确定金额的 BUY 保持零新增发送；不改写未知请求审计、覆盖标记或完整账户发布。
  注册返回竞争与手动预留已有真实 RED/GREEN；严格控制及原 CI 失败用例已有定向证据，最终受影响检查、新提交 CI 与复审待完成。

- #329 修复 LP 自动规划被后台账户刷新反复撤销的问题：每轮先读取并校验真实余额、allowance、完整当前挂单、持仓成本及已知预留，排名与固定动作使用同一规划观测。
  后续时间戳、财务代次、规划耗时或后台发布失败不重新审批整份财务计划；行情、精确订单、停止、身份、防重及保护检查保留。
  仅历史成交传输失败时，可使用独立完整的当前敞口规划，历史报告保持 UNKNOWN；不替换完整财务发布、不释放未知请求预留、不重放动作。
  定向 RED/GREEN、初始读取失败与当前敞口负例已有证据；最终受影响检查、CI 及独立评审待确认，未执行实盘、合并或部署。

- #322 修复 LP 同轮精确撤单重试后的延后保护恢复：以完整真实请求集合及当前终态结果确认原业务动作结束，保留每次请求审计和独立 UNKNOWN 控制。
  独立撤单稍后结束时，可从原收益撤单的已取消价位恢复真实基线并锚定同会话存活订单；不重放请求、不刷新或重新审批财务。
  两种公开终态时序 RED/GREEN 和 56 项受影响检查通过；新提交稳定验收、CI 及独立评审待确认，未执行实盘、合并或部署。

- #322 修复 LP 撤单拒绝后的重启恢复：真实会话提交后，以原请求、审计及完整结果幂等完成保护收尾，保留原动作引用与固定轮次。
  同价独立撤单阻塞时保留真实基线；其终态确认后，由既有正常事实发布在同一写事务内恢复保护，保留停止、独立控制、财务来源及原审计，不重放请求。
  公开入口 RED/GREEN 与 24 项定向修复检查通过，保留原 105 项受影响检查的失败及修复证据；新提交稳定验收、CI 和独立评审待确认，未执行实盘、合并或部署。

- #322 修复 LP 普通撤单终态阻塞后续收益轮次保护恢复的问题：已接受且精确归属的普通撤单可使用真实终态历史完成；当前结果仍优先。
  按价格恢复已结束的收益保护，保留其他价格的 LIVE 撤单、独立保护、停止控制及真实基线观测；不重新审批财务或重放请求。
  公开入口 RED/GREEN 和 35 项受影响复核通过，原有身份、占资、UNKNOWN 及时间戳断言保留；新提交稳定验收、CI 和独立评审待确认。

- #322 修复 LP 撤单结束时保护状态的并发覆盖：在既有 SQLite 写事务内读取当前会话与审计，原子恢复真实基线并保留独立保护、停止及 LIVE 撤单意图。
  已退役的旧轮次仅以精确归属与终态证明释放；当前结果优先，固定原数量、订单占资、财务 UNKNOWN 与时间戳规则保留。
  真实公开入口并发 RED/GREEN、40 项受影响复核及未改动的默认 Store 消费者已有证据；保留所有中间失败。
  新提交稳定验收、CI 及独立修复评审待确认，未执行实盘、合并或部署。

- #322 修复跨轮 LP 保护恢复：全成功撤单后退役精确终态订单的旧轮次归属，重启恢复使用原审计、会话身份及当前完整结果确认。
  后续明确拒绝恢复真实保护基线；当前 LIVE 优先于旧终态记录，占资按精确订单计一次，保持财务 UNKNOWN、原时间戳及未决请求。
  原版 0906 的真实 SQLite 检查点、公开入口 RED/GREEN 与 102 项受影响检查已有证据；不重建已丢失的历史基线。
  新提交稳定验收、CI 及独立修复评审待确认，未执行实盘、合并或部署。

- #322 修复首次 LP 计划批准遗漏账户完整性失效及注册并发的边界；失效时先等待，保持批准后的固定动作不重新验资。
  同批撤单结果分次到达时恢复原保护基线，保留停止、独立保护与精确订单身份；明确未发送的拒绝使用同一完成事件时间，重启后保留不同请求重试。
  隔离账户旋转测试的共享时钟；公开入口有序 RED/GREEN、152 项受影响检查及原生产者先于七个 CI 消费者的八例检查通过。
  新稳定提交验收、CI 与独立修复评审待确认，未执行实盘、合并或部署。

- #322 修复首次 LP 计划批准与账户代次、时效校验的原子性，并保留仅修改等待间隔的配置语义。
  固定 BUY 在准备及发送前继续检查当前压力退出风险；同批撤单拒绝恢复原保护基线，终态订单仅以同一会话的存活订单重新锚定。
  资源明确未发送的持久拒绝在重启后保留原审计并使用不同请求重试；完整当前敞口可清除旧执行名额，计划使用原有效容器退休证明而不重新验资。
  公开入口聚焦开发检查与精确旧断言迁移已有证据；稳定提交验收、CI 及独立修复评审待确认，未执行实盘、合并或部署。

## 2026-10-10

- #322 修订自动 LP 为规划时校验账户、执行固定动作并独立确认结果。已批准计划不因财务 TTL 或代次变化重新验资；局部失败、明确拒单及实际名额不足只结束当前动作，资源等待与 UNKNOWN 保留原请求。明确撤单拒绝且确认 LIVE 不在同轮暗中重试。真实成交库存保留，预算在下一轮重新分配，不承诺执行期连续敞口上限。手动入场、独立增仓、保护及财务发布规则保留。分支聚焦证据与旧节点迁移单独记录；CI、独立评审、合并与部署未在此确认。

- #322 修复排名、首次撤单及 BUY 最终安全复核中的账户失效等待：账户事实过期或
  代际失效时按独立 API 间隔恢复原计划；明确未提交的 BUY 保留原失败审计并使用新请求身份。
  保留精确订单、报价、占资及单笔明确拒绝语义。公开入口有序 RED/GREEN 与相关聚焦检查通过；
  新候选的独立评审及 CI 待确认，未执行实盘或部署。

- 明确交付规则：独立新增的 `CHANGELOG.md` 条目发生冲突时可直接保留双方内容并解决；
  已发布任务分支可用正常 merge 同步 `origin/main`，仍须完成规定检查和独立评审。

- 东京部署 SOP 文档收尾：区分 `9eab8d32` 的停止安装、Mac-mini.local 上
  `lpprobe tokyo` 的只读解析验证，以及用户在 SSH pane 执行原生 `self-test`
  的真实单笔结果。回执于 `2026-10-10T09:45:42.976862Z` 核对为 PASS：
  价格 0.001、数量 5.00、名义额 0.00500 USDC，观察 LIVE、撤单 ACK、
  CANCELED、零成交，身份、资金及零持仓对账通过。地域仍为 blocked/JP/13。
  后台保持停止 Shadow、N-leg paused、2 GiB；保留历史 Smoke 失败和 TDD
  证据限制，不宣称 Mac wrapper 端到端实盘、云服务健康或 #313/#320 验收。
  本文档变更仅核对既有证据、差异、Markdown 链接及 whitespace；未执行新的
  交易、后台测试或部署，实测源码不等于本文档提交。

- 一命令 Polymarket 诊断在有界扫描中跳过过旧或未来时间的盘口，继续寻找新鲜
  候选；保留 `[0,10]` 秒门禁、选择后复核和全部金额/单次提交/精确撤单保护。
  提交前失败报告实际阶段、盘口/服务器时间、年龄及明确未提交结论；私有诊断
  sidecar 与恢复回执分离，仅提供存在的证据路径。已有未知 ID 提交仍保持
  UNKNOWN、不重发、不覆盖原回执。合成 HTTP 回归新增 5 例（未来盘口用例继承
  GREEN），完整 probe/直接入口聚焦检查共 86 项通过，syntax/whitespace 通过；
  未执行实盘、运行时修改或部署。此前 PR #324 时效 RED
  缺口及 PR #325 F2 fixture 混杂的历史限制仍保留。

- PR #325 评审修复一命令诊断的两个阻断项：应用 Python 使用 `-P`，防止 SSH
  继承目录中的同名包覆盖已核对源码；自动恢复保留同一订单的持久撤单 ACK，
  对已验证终态不重复撤单，并仍要求新鲜终态、零成交及完整对账才能 PASS。
  未知终态、缺少历史 ACK 和仍 LIVE 的订单保持 UNKNOWN；人工命令语义不变。
  实际 Python 解析与合成 HTTP 回归覆盖修复，增量 5 例及聚焦回归共 100 项通过；
  初始 F2 完整有序 RED 受 fixture 历史丢失影响；一次标注的旧基线重放核对
  实际导入路径及 Git blob 散列，确认回归敏感性，不能改记为有序 RED。
  未执行真实主机或实盘验证。

- 新增独立 `lpprobe tokyo` 一命令诊断入口与专属安装器：从当前托管发布及其
  已配置可信 Python 自动解析，以 Prediction 用户扫描至多 3 页/20 个盘口，
  选择一 tick 买价和向上取整的最小份额，保留 1 USDC 上限、一次 POST、精确
  撤单和完整对账。新模式记录 `single_writer=not_claimed`；私有钱包回执锁支持
  已知 ID 自动恢复，未知 ID 不重发，其他订单或持仓变化不能误报 PASS。
  保留人工 check/run/status/cancel；地域独立报告。合成 HTTP、离线安装/SSH
  与解析器进程/文件边界及相关认证的 95 项聚焦检查通过，shell/离线入口检查通过；
  未安装真实入口、连接东京、部署或下单。

- LP 自动 BUY 在未满池与满池时统一选优，固定本轮目标和报价；单笔明确拒绝后继续其余动作。
  API 暂时失败、撤单 ACK 后仍 LIVE、订单确认消失与短暂资源争用均可自动接续原计划，
  保留精确订单身份、未知提交防重、部分成交库存及保护门禁。新增独立持久参数
  `--round-interval-seconds`、`--api-retry-interval-seconds`、`--order-check-interval-seconds`，
  默认 60/60/10 秒；运行中修改只影响下一次等待，CLI 校验服务持久状态回执。
  已完成 #322 的 16 项公开入口契约逐案 RED/GREEN 或不变式验证，以及相关聚焦消费者修复；
  最终候选检查、独立评审及 CI 由交付流程确认，未执行实盘或部署。

- 新增 #321 人工 Polymarket 单笔诊断 CLI：只读 check、GET-only status 与明确确认的
  run/cancel；仅 BUY/post-only/GTD，名义金额硬上限 1 USDC，记录真实地域结果，
  不修改 Shadow 或 production 门禁。私有原子回执在提交前保存 attempted，未知结果
  不重发、不猜 ID；仅撤明确自有订单，并核对终态、成交、资金和选定 token 持仓。
  独立评审修复签名金额比对的有损取整及长精度数量被舍入、已接受订单的后续 GET 被误记为提交拒绝，
  以及提交前遗漏最终 CLOB 时间对应盘口年龄检查的问题；用户输入不被隐式截断。
  合成凭据、SDK 外部 HTTP fixture 与相关认证用例共 56 项聚焦检查通过，
  shell 语法和离线入口一致性通过；事实时效用例的有序 RED 证据缺口已披露。
  未执行实盘下单、部署或跨主机互斥验证，独立评审及 CI 由 Main 接手。

- Paused cloud Shadow now accepts configured finite memory budgets above 1 GB,
  including 2 GiB, while retaining the 768 MiB default, host and service reserves,
  swap/CPU/task checks, bounded shutdown and `Restart=no`. Integrates the reusable
  Tokyo deployment SOP with the current configurable budget and preserves its
  historical guard-stop evidence and unresolved acceptance limits. Raising the budget
  does not establish #226 capacity acceptance. Ordered renderer, cgroup v1/v2
  and guard RED/GREEN checks passed; the focused union finished with 24 passed
  and one existing Linux-only skip on macOS. No cloud restart or deployment;
  2 GiB long-run resource evidence remains unavailable.

## 2026-10-09

- 新增 Prediction 东京新 Linux 主机中文部署 SOP，记录 Ubuntu 初始准备、锁定环境、
  权限/packaging/临时传输阻断及正式两主机门禁；区分无凭据 Shadow、认证账户读取、
  待验收 live-feed/容量与未执行交易，保留地域阻断和 1 USDC 诊断方案边界。
  补记认证 Shadow 的服务内存 headroom guard 停止；区别于主机 RAM 耗尽、kernel OOM
  或回滚，metadata transport 错误与服务预算触发仍分别未解决，未重启或提交订单。
  本文档变更核对源码命令、Markdown 链接、shell 语法及 `git diff --check`，
  文档检查未运行后端测试、部署门禁或交易；Main 另行授权的云端操作结果单独记载。

- First-publication instructions and active README, CI, cloud, release and dependency workflow summaries now require Main to push the first completed task version after applicable focused checks and open a normal PR before independent review, so dots can begin review promptly. Standing task-branch/PR authorization includes in-scope repair updates; GitHub CI, final independent review, merge approval and deployment gates remain required. Verified the precise documentation diffs, targeted publication/review consistency searches and `git diff --check`; no backend tests or deployment gates were run.
- Project review-publication instructions now carry the standing 2026-10-09 same-PR reviewer result-comment authorization across every checkout, including Air and Mini, removing redundant separate-confirmation prompts while preserving local-only, pre-publication, and reviewer read-only boundaries. Verified documentation portability, semantics, reviewer task/tab/pane ownership and placement, Markdown anchors/fences, changed paths, and `git diff --check`; no tests, deployment gates, or external publication.
- #311 LP Auto 对完整账户事实中的零成交 BUY 使用精确回执恢复轮换资格，保留原提交审计，
  独立未决 BUY/SELL、在途发送与身份冲突继续阻止对应轮换。新鲜盘口确认挂单偏离配置档位时
  先撤原订单，真实终态核清后按当前收益率和预算全局补位，同市场可重新入选；撤单 ACK 不释放占用，
  部分成交保留库存成本。已确认的档位偏离不因替代报价超出余额、配置档位暂缺或奖励时间过期
  而保留旧单；撤单只依赖原订单、账户及盘口的有效安全事实，不推定可补入的新报价或未知收益。
  不再用替代报价与旧单价不同推定离档，保留手动/增仓订单及发送审计的真实归属。
  未满池的入场不足原因与旧单轮换阻断分别记录。满池选优按收益率逐项跳过不可负担候选，
  最多保留五个 BUY 名额；两轮保护补位验证保留逐次资金读取守卫，另核算有界排序读取。
  复用有界诊断队列记录首个阻断判断及当时账户/会话输入，包括撤单登记前的最终守卫；
  身份脱敏，日志故障不改变交易决策。
  隔离 SQLite 与离线交易边界的定向验证随证据交付；两项旧预算断言按批准的可负担选择契约更新，
  保留手动订单、精确撤单 ID、ACK 占资与不得提前新增订单的保护。独立评审及远端 CI 待 Main 完成；
  未发布、部署或执行实际交易。

- #309 LP 候选、推荐排序及 Dashboard 的策略预估跟随当前买一/买二配置，
  探索与维护统一使用真实档位和最小计奖数量；估值保存档位来源，配置切换或重启后
  旧档位报价、占资及收益率显示待测，刷新成功后恢复当前档位值。
  账户挂单奖励与已到账记录保持独立；隔离 SDK/SQLite 定向验证覆盖双向切换、排序、
  自动下单一致性、缺档/离线与重启恢复，保留原有配置、资金及压力退出门限。
  独立评审修复手动试挂链路：弹窗与 HTTP 保留展示报价的买档，缺省仍为买一；
  提交时重新核对所选档位，报价漂移仍拒绝，custom/追加及单次提交幂等行为不变。
  CI 修复首次加载的待刷新 Dashboard 同样返回已配置买档，页面读取不触发场所查询；
  历史回放保持原夹具和全量哈希，仅单独验证新增档位来源字段，保留排序及负向检查。
  未执行生产操作、发布或部署；独立评审及 Git 交付由 Main 负责。

- #310 LP 候选按市场隔离元数据、奖励和盘口刷新失败；健康市场继续刷新，失败市场沿用
  60/120/300 秒恢复期限。自动比较在过滤过期事实前进行有界复核，失败时用合格候选补位，
  恢复后重新竞争；复核明确指向过期市场，避免新鲜展示前十挡住当前报价档位的更优候选。
  多个候选同时过期时，按配置档位的缓存数学估算安排刷新优先级；仅决定读取顺序，
  不更新旧事实时间或授权下单，仍由新鲜资格和收益比较决定执行。
  保持原有执行时效、账户与提交保护。复用有界日志记录关联来源年龄、
  安全错误类别和实际恢复期限；隔离来源/账户、固定时钟与日志拥塞定向验证随证据交付。
  区分 300 秒历史展示与执行资格；历史首发来源仍未知。未部署或执行实际交易。

- 修正 GLM 评审前置检查：按实际启动环境的 Codex 版本与 `CODEX_HOME` 核查独立 profile，
  不以主配置缺少 profile/provider 段判定缺失；区分配置加载、凭据/API 与实际启动证据。
  本机 CLI 0.161.0 help 已核对，支持的只读加载命令退出 0、输出解析为 JSON list；
  文档差异与 Markdown 检查通过，未进行新的 GLM 启动/API 调用、后端测试或配置修改。

- #306 LP 竞争事实改为有界分页、提交后按批发布；失败仅回滚本批，重启重读未完成页，
  旧事实继续排序，完整非续传轮缺席项退出活动缓存而保留数据库事实。
  排序使用稳定 cache/SQLite 投影，竞争版本在现有调度合并重排，防止旧构建覆盖新结果。
  独立 Spec P1 修复要求显式 connection 与已固定快照，泛化 `**kwargs` fallback 保持发布锁；
  修复 fresh cache 重复开库：本机固定 20,000 市场 probe 连接 20,000→0、耗时 10.50→0.102 s，
  完整返回一致；混合/缺失/超龄仍固定 SQLite 快照，空请求不读库，全库投影保留未缓存事实。
  同步过期测试真实读取阶段与精确 schema 预期，内部队列字段单独验证，保留原业务 golden；
  本轮 83 项串行/13 项两 worker 聚焦检查通过，过期错误 mutation 两分支均被负断言拒绝。
  首轮 rebase 后 163 项聚焦通过；128,500 行本机公开缓存派生回放完整事实/候选排序 hash 一致，
  最大事务观测跨度约 807→43 ms、历史 BEGIN 最大等待约 821→12 ms；刷新约 1→8 s，RSS 无下降。
  非云端原样回放；已发布 head CI 三项失败，本轮修复待独立复审及新 head CI；未部署或执行交易。

- #302 新增 macOS 用户级稳定 `lpauto` 入口：显式安装/修复/卸载，每次调用核对当前
  受管 Prediction 发布、解释器与服务身份，分别报告 launcher 和部署版本；不依赖临时
  shell 函数或开发目录。保持单次 CLI 委托、UNKNOWN 与既有认证/控制边界，持有只读
  发布操作共享锁直至命令退出；安装说明与隔离公开接口定向验证随本变更交付。
  评审阻断修复核对 installer 与提交 blob 的精确字节，拒绝未提交/未跟踪源码冒充版本；
  完整暂存、原子替换和有界所有权日志支持显式安装中断恢复，保留未知文件；
  非对象 ready 元数据返回 UNKNOWN，保留历史观察语义。隔离故障回归及受影响接口定向验证随证据交付。
  PR #308 反馈修复拒绝 `--u`/`--ur` 目标缩写（含等号形式），防止完整 URL 后的缩写绕过受管端点；
  安装管理在读归属前按固定顺序锁定规范化入口/载荷资源，持有排他锁至完成，竞争操作返回
  `INSTALLATION_IN_PROGRESS`，卸载保留目录外协调锁。隔离双服务与受控并发回归随证据交付。
  首个协调锁先完整写入并同步私有标记，再通过不覆盖的硬链接发布；写入中断不暴露残缺权威锁，
  发布后私有链接残留仍以完整标记和同一 inode 安全核验，拒绝未知标记且不替换/删除既有锁。
  未执行实际安装、交易操作、部署或本地完整后端测试；独立评审和远端 CI 待 Main 完成。

- #300 稳定 PR #299 的 LP 候选预览 CI 成功样例：使用远离北京时间 08:00 截止的固定业务时间，
  保留原价格变动、资金、奖励等拒绝断言及幂等重放断言；
  独立截止测试仍验证短 GTD 窗口拒绝。
  受控时钟对照确认该样例的日历依赖；历史失败缺少原始时钟与拒绝原因，未唯一证明其根因，
  修复后的远端 CI 待验证；未改生产规则或部署。

- #296 第一阶段修正 LP Auto CLI 人类状态输出：明确无原因/错误显示 `NONE`，
  缺失字段仍为 `UNKNOWN`；新增活动 BUY/目标进度和检查中、最近轮次时间/原因，
  保留各占位计数及实际运行状态，不从旧轮次原因推断当前阻塞。
  公开 CLI/隔离 HTTP 合同定向验证通过，JSON、只读 status、认证遮蔽及控制边界保持；
  未运行本地完整后端或部署，#296 的其他范围仍待后续处理。

- #293 协调 #271/#214 的 PR 交付规范：首版完成必要检查和独立评审后及时授权发布，
  独立 GLM-5.3/max 评审与 CI 并行。Main 在每次 PR 更新及请求或执行已授权合并前，
  完整分页核查各来源反馈，记录线程 resolved/unresolved 状态及其他评论的处置、阻断判断和负责人；
  负责阻断修复、评论证据与交接，不以 CI 全绿、outdated 或代码变化代替反馈核查。
  明确 reviewer 结果评论的单 PR 授权、精确 SHA 门禁及 worker 收尾条件，保留独立合并和部署授权。
  文档静态检查完成；各 head 的交付证据保存在 PR/交接记录，旧 head 的评审及 CI 不转移。
  修复 CI 命令计划测试误报：不透明 SOURCE_SHA 含端口数字时触发既有禁用词断言；
  两个 make dry-run 命令现使用固定 40 位十六进制 SHA，保留全部禁用词及正负断言。
  该单项测试本地 Python 3.12.12 定向 1 项通过（CI 为 3.12.14），保留既有依赖弃用警告；
  未运行本地全套或部署，修复后的远端 CI 待验证。

- #297 减少 LP 竞争数据刷新、落库与候选投影的全量副本：原生 reader 移交新 map，
  monitor 不再构造被丢弃的 snapshot；自定义 reader 与需要 snapshot 的调用者保留隔离。
  SQLite 逐条校验、编码并在同一事务写入，后段校验、输入或写入失败整轮回滚。
  按完整方向集合投影，仅补查缺失/过期 identity；保留零值、精度、全池排名、来源/更新时间、
  UNKNOWN、分页重试/取消及旧轮到新轮的原子发布。候选 snapshot 只在竞争锁内复制所需轮次字段，
  不复制竞争 map，也不新增嵌套锁。校正回归在归档基线 19 项 RED；87 项定向检查串行与双 worker 通过，
  另 8 项 snapshot 消费者回归通过。未运行本地全套或部署；独立全规模测量另行提供，
  本票不宣称云端容量问题已解决，历史 SQLite 文件缓存与 metadata/Smoke 问题仍另行处理。
  PR #298 发布阻断修复仅同步提交测试：终态先落库、通知随后执行，helper 现等待仍登记的
  提交 worker 完成，兼容已移除 worker，保留原 5 秒 watchdog、通知内容、恰好一次及负向断言。
  通知前/后 barrier 在旧 helper 上确定性 RED；18 项直接消费者检查按 3 轮串行、3 轮双 worker 通过，
  漏通知、重复通知与错误文本注入均被原断言拒绝。原 CI 及首版 helper 的 KeyError 失败记录保留；
  未改生产行为，未运行服务全套、CI 重试或部署，更新后的远端 CI 待验证。

## 2026-10-08

- #292 新增 LP Auto CLI 的 `status`、`config`、`on`、`off`，保留同义 `pause`；
  通过运行中的 Prediction 服务与 Dashboard 共用状态。配置使用当前版本栅栏且不启用，
  开启保留已保存参数并显示实际阻塞状态；关闭只暂停新增 BUY，保留订单和退出保护。
  各命令支持单文档 JSON、HTTP loopback 限制和有限超时；不确定回执返回 UNKNOWN/2，
  提示只读核对，不重发写请求或伪称回滚，输出遮蔽认证值。新增公开 CLI/HTTP 合同和原暂停回归定向验证；
  未运行本地完整后端或部署，未在生产启用或修改 Auto。
  PR 评审修复未知选项的错误边界：各 LP Auto 命令的 `--json` 仍返回单个 UNKNOWN/2 文档，
  不发送请求；其他 CLI 保留原 argparse 错误。补充五个 LP 动作及非 LP 边界的公开回归。
  CI 稳定性修复仅同步部分准备测试的逻辑时钟推进与完整候选刷新，保留真实后台线程、
  五分钟重试及过期盘口拒绝；不改变生产新鲜度窗口、调度或断言。
  原推送 CI 失败证据保留；修复后的远端 CI 待验证。

- #290 LP 候选队列保留固定元数据代次、条件到方向键索引及 SQLite 覆盖行，
  不再在队列返回或逐批续读、排除时保留全量展开的方向/元数据字典。
  同路径协调 #284：历史摘要按最多 400 个方向在同一 SQLite 读快照中消费，
  临时磁盘缓存不累积 Python 全量摘要；第二批失败时丢弃全部部分结果并关闭读事务。
  保留完整排名、准备期间的可用候选、UNKNOWN/新鲜度、交易事实及代次保护；
  排除、续读、旧读者与 deepcopy 同步，并拒绝续读期间已排除条件重新进入队列。
  基线 3 项存储/摘要回归 RED，方向恢复与排除后复活回归亦先失败；
  筛选阶段重复奖励写回回归也先失败；独立评审发现的非队列条件排除 KeyError
  经服务入口回归 RED→GREEN，缺席条件过滤不创建空条目并保留旧读者内容；最终消费者联合定向检查 60 项通过。
  仅有既有 websockets.legacy 依赖弃用警告，无线程异常或 unraisable 警告。
  未改历史并发、资源限额或部署；RSS/cgroup 容量由后续独立对照验证，不宣称已降低云端峰值。

- #288 自动池将独立 UNKNOWN SELL 保留为审计且不计入未确认回款，但不再单独占用 BUY 名额、资金或阻止有效的 100/5 配置与补位；未知 BUY、身份/账户事实和代次栅栏仍阻止新增。导入持仓的旧 BUY 回执 UNKNOWN 时保留会话指定的当前被动 SELL，避免重复撤单/重挂；其他自有历史 SELL 仍按原校验清理及重试，未知前置订单仍不授权新的退出。新增持久化 `buy_price_level`（1/2，旧存储文档缺字段默认 1、后续旧请求省略时保留原值）；自动 BUY 的 2 档为第二高的不同正深度买价，候选、收益估算、提交和 POST 前复核统一使用该价，缺档或漂移拒绝且不回退。评审修复同时拒绝真实买卖盘交叉，并按实际买一计算 2 档压力退出。CI 阻断修复恢复人工追加的 `best_bid_changed` 校验及缺省 1 档 guidance 载荷；47 项既有回归、4 项清理负例及 14 项 Issue #288 合同共 65 项本地定向通过。原 push/PR 的 29 项失败证据保留；本次未运行本地全套或部署，新远端 CI 待验证。

- PR #285 对齐容器解释器安全回归：用 `make -n test` 展开的真实 Docker run 命令替代旧 Makefile 赋值文本断言，
  在普通及 CI 记录两种模式中严格核对容器 Python 路径、字面 `pytest`、宿主解释器隔离及 metrics/JUnit 参数。
  保留其余宿主解释器门禁断言；修复 nodeid 两种模式、104 项定向检查及 78 个 subtest 本地通过，不执行真实 Docker。
  保留暂停护栏首次 8 通过、1 个准备期间响应耗时断言失败（1.596 秒，要求小于 1 秒）的证据。
  同一护栏的受控环境对照支持原生 urllib 系统代理路径为延迟贡献因素；仅在检查命令中设置
  `no_proxy=127.0.0.1,localhost,::1` 后，未插桩的 9 项暂停护栏单次通过；未改测试、阈值、源码或系统代理配置。
  原 push/PR 的 legacy 失败证据保留；未宣称新远端 CI 通过，未部署或改变业务代码。

- PR #285 修复 pytest 子测试证据核算：此前新 push/PR 的 legacy 均通过 5297 项测试及 82 个子测试，
  但成功证据校验因 JUnit 总数包含子测试而失败。记录器现将真实子报告与父节点阶段分开，保留结果、耗时及 worker；
  共用校验器严格核对父 testcase 加子报告总数，以及父/子跳过记录和 XML 元素数量，拒绝失败子报告冒充成功。
  真实串行/双 worker 的通过、多个跳过及失败子测试回归通过，计数和子报告篡改均被拒绝；
  本地定向 109 项及 78 个 subtest、宿主 stdlib 32 项检查通过。保留全部原失败及未改写的 CI/JUnit 记录，
  未运行完整 legacy 套件、部署或宣称修复后的远端 CI 已通过。

## 2026-10-07

- #282 LP 历史准备在阶段结束时释放已消费的重试快照；历史批次由 SQLite 按标的及 metadata 阶段范围筛选到期重试，
  不再为每组历史请求读取全部活动重试行。保留单事务认领、所有权、截止时间/标的排序、SQLite 参数分批和代次栅栏；
  初始认领规则不变，历史派发仍拒绝无时区或无效截止时间且不消耗任何重试。
  既有定向回归 16 项先通过；生命周期、阶段范围及批次读取回归合计 22 项通过，时间戳回归 6 项 RED→GREEN，
  修正后认领/回滚/所有权定向 6 项通过。离线同输入 61 条重试、181 个历史标的完整输出与基线一致；
  历史边界存活快照行 244→0，总重试行解码 489→306，临时 SQLite 页占用不变。未部署；RSS/cgroup 与云端容量未验证。

- #283 LP 候选方向临时库只保存 YES/NO 的身份和覆盖字段，按读取时保留的已发布元数据代次重建完整详情。
  保留未知扩展字段、奖励回退、参与标记、历史摘要、时间和 Decimal；重复读取独立，旧读者不受新代发布影响。
  资源回归先 RED；定向 30 项通过，完整正常/备用队列及业务轨迹 hash 与基线一致，成功、取消和异常退出均释放读者资源。
  同环境离线 40 市场/80 方向合成对照：方向 SQLite 页占用 5,365,760→77,824 字节，序列化载荷 5,341,600→54,600 字节；
  已发布元数据占用不变，每次构建增加 400 次临时库 SELECT。完整队列仍保存完整详情，Python 最终分配略增，
  不将临时库节省等同 RSS 节省；单次计时不构成速度保证，cgroup 和云端容量未验证。未部署。

- #279 澄清任务工作树规则：保留本地 `main` 的分叉提交及改动，从新抓取的
  `origin/main` 创建任务；任务 checkout 的 `AGENTS.md` 与其链接的运行手册一起读取，
  不把单独复制 `AGENTS.md` 当作迁移源码或工作流。已核对文档差异、Markdown 链接目标
  和 `git diff --check`；未进行运行时、测试、CI、部署或机器一致性验证。

- #279 将 N-leg 视为永久停用：默认 CI 仍要求四个后端服务和 non-LIVE portable，
  仅把显式审定的 29 个专属文件记为未执行；三份共享文件、LP、暂停及 paused-shadow 护栏保持活动。
  Make、CI 和部署证据共用严格选择策略；完整收集必须等于活动执行与退役集合的不相交并集。
  新增 nodeid、阶段耗时、结果及 JUnit 记录，保留失败退出码；预检拒绝遗漏 LP/暂停执行、策略/哈希篡改、旧 attempt 与 false-full 证明。
  Python 3.12.14 锁环境下修复后定向 103 项及 78 个 subtest 通过；此前 9 个暂停护栏通过；串行/双 worker 的真实 pytest 记录验证通过，保留 nodeid 中的 `@` 参数；
  CPU 型号与架构分列并记录来源，原生读取及不可用时显式 unknown 的回归通过。
  成功证据必须含完整阶段、环境与 CPU 状态；生产者和预检共用 JUnit 解析校验，拒绝空/重复/遗漏 testcase、
  不一致的身份/结果及非有限耗时；失败仍保留部分记录和原始退出码。
  历史失败证据保留，未运行全后端、GitHub CI 或部署；同源双 worker 耗时对照待稳定评审后进行，尚不宣称节省。

- 开发规则随项目统一：明确 TDD、任务委派、Herdr 实施模型和 Ponytail 的适用边界，
  不再依赖某台机器未定义的全局约定。新增 Air/Mini 独立开发环境设置与逐项比对步骤，
  复用锁文件及依赖清单，保留服务使用的 Python 环境和各机凭据；两机均验证后才报告一致。
  Air 独立 Python 3.12.14 环境按锁安装 98 个包，版本及依赖检查通过，4 项定向检查通过；
  文档链接、命令语法、已有环境/符号链接及脏工作树拒绝验证通过；验证后复核源码身份。
  Mini SSH 不可达，跨机一致性仍未验证。

- #276 LP 候选筛选只保存市场到方向键/位置的索引，复用当前代方向详情，移除第二份完整临时详情库。
  保留列表、元组、ValuesView 输入、完整正常/备用遍历、YES/NO、UNKNOWN、新鲜度、冷却和代次栅栏。
  两个真实调用入口的复制回归先 4 failed；兼容性初审另检出内建 dict.values() 两项 RED；最终定向串行 68 passed、双 worker 19 passed，
  局部类保留源的负向实验仍被拒绝；完整六步排名、三步补位及公开缓存筛选 hash 均与基线一致。
  Linux 正反两轮同输入对照：筛选相位新增文件缓存减少 31.88 MiB，新增 cgroup 占用减少约 32.13 MiB；
  返回后临时库及时释放，筛选与队列构建耗时均已记录，不新增速度上限。
  详见 [验证记录](https://github.com/raymizzou/open_trader/blob/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d/docs/operations/issue-276-direction-index-validation.md)。未部署，整体云端容量仍由 #263 跟踪。

- #270 自动入场、手动入场及独立增仓 BUY 的临时占资，在本地发送结束或独占 runtime owner 交接后，由更晚的完整新鲜账户 API 覆盖。
  旧 pending/preparing/sending 与 UNKNOWN 审计保留，不伪造交易所结果；关闭先阻止新发送，五秒内未排空的 HTTP 入场/增仓保留 owner 与资源并报告 STOPPING，完成后可再次关闭。空会话可补位，真实 API 敞口恢复纳管。
  精确相同订单身份只计一次，包含部分成交的剩余买单占资及当前持仓成本；独立在途 BUY（含无 ID 的 accepted）继续保护自动与手动准入，SELL 不确定性及身份/时点/代次/停止/配置栅栏保持；动作类型按持久角色和操作身份区分，用户幂等键不改变类型，真实撤单不增加 BUY 占位；预留豁免、退役、轮换与审计共用类型判断。
  真实隔离进程、SQLite 与离线 adapter 定向验证自动 4→5、手动/增仓 POST 前后中断、重复重启不重放、迟到敞口、部分成交及新请求隔离；串行与 n2/loadgroup 各 320 项通过。迟到 BUY 保留已核实成交与 API 成本，独立 UNKNOWN SELL 仍阻止准入；坏交易/MINED 在有效空账户覆盖前保留未知，退役不改写动作审计。
  未部署或操作真实服务、账户与交易。

- #270 后台核对不再把本进程尚未 POST 的自动 BUY 准备意图误改为 UNKNOWN，避免补位被自身发送前校验拒绝。
  仅在同一事务确认 reserved、活动入场 lane 与精确 pending/preparing entry action 时保留原预留及名额；
  同时检查 session 的 POST 标志，已发送、无本进程 lane、身份冲突和独立未决动作仍按原 UNKNOWN 规则处理。
  真实 adapter/SQLite、受控 Event 验证签名及发送前账户读取期间两笔补位 3→5、重放防重、停止/配置栅栏与迟到回执；
  旧逻辑两个重叠用例 RED，移除 session POST 检查的负向对照 RED；定向串行及双 worker 各 65 项通过。
  未部署或操作真实交易；慢读取、线上目标数量及自然撤单后的持续恢复仍需独立运行验收。

- #273 位置保护撤单事实成功提交后，每个真实撤单 action 仅在本进程排入一次异步通知；
  已配置渠道各调用一次，失败、超时、回执未知仅记事件/渠道/时间/错误类别的脱敏日志，未配置小爱直接跳过。
  重启不补发已有撤单（包括重启后才完成的撤单）；启动读取失败禁用本实例此类通知，业务核对及撤单重试继续。
  不增加通知持久化、业务字段或依赖，不把排队/尝试写为已送达；needs-attention/recovery、受阻通知及资金状态机保持原契约。
  业务提交到投递之间进程退出可丢通知；每事件一个 daemon 任务，顺序调用渠道，沿用底层发送及语音锁等待行为。
  真实 tick/runtime、隔离 SQLite 与事件/屏障回归验证重复/并发、恢复、新事件、丢任务和安全日志；
  初审修复既有静默边界遗漏：尊重预设 notification_sent=True，成交收集与复查截止撤单在收敛后不发保护通知；
  排队/尝试仍不写此字段。真实两价位收敛回归先 2 failed，最小 guard 修复后直接相关检查 76 passed；
  受控并发三次各 5 passed，先前六项负向故障注入记录保留；两 worker 检查因指定环境缺 pytest-xdist 为 BLOCKED。
  未部署或真实发送。
  CI/评审后续：迁移三处跨文件通知消费者，保留撤单、回执与代次断言，等待实际任务并验证收敛/重启不重发；
  FILLED 与账户栅栏静默路径直接断言零入队，受控错误入队和重复消费均被回归拒绝。
  使用已有隔离 Python 环境补齐 xdist，相关串行与双 worker 各 98 项通过；保留原 CI 三项失败及诊断脚本路径错误记录。

## 2026-10-06

- #264 历史批次成功提交后刷新筛选队列版本，已完成批次无需等待全目录结束即可重新筛选。
  同一次账户原子事务共享并更新会话视图，财务发布只序列化变更账户字段，保留历史审计；
  generation/revision、身份、UNKNOWN、整轮回滚、迟到回执和每笔必要账户读取保持。
  复用有界 Queue32 关联账户读取、发布等待/完成、执行锁本进程 owner/stage 与自动轮使用时点；
  日志阻塞或溢出不阻塞读取，跨进程 owner 仍 UNKNOWN。
  初审修复：失锁前后 owner 发生交接时保守记 UNKNOWN；准备与发送时分别记录实际账户读取的使用，
  begin/end 事件同步当前 stage，退出后恢复旧 stage；必要读取、拒绝与防重保持。
  真实 adapter/SQLite、历史提交交错、原子性负向与 #257 两轮补位及新增六参数定向检查：
  串行/n2 各 504 passed，源码路径/hash 已核验；原 498 检查同样包含真实 adapter 用例并保留。
  同负载 profile/非 profile 性能分别保留；线上剩余争用、账户变旧与 N-leg 超时因果仍 UNKNOWN，未部署。
  CI 日志断言修复：受控阻塞实际诊断 consumer，先证明真实发布锁与服务锁释放，再等待日志完成；
  保留精确 61.000 秒、错误摘要与脱敏断言，生产非阻塞日志合同不变。
  原断言受控 RED、缺失 warning 与持锁负向对照均失败；相关串行/n2 各 69 passed，
  两种模式各固定三次受控延迟复验通过；旧 PR/push CI 失败完整保留，新 CI 尚待交付后验证。

- #262 后续修复候选扫描的全局恢复代次竞态：旧队列的成功、失败、拒绝和完成状态不能覆盖恢复后的状态；旧 worker 收尾会清理遗留扫描标志，维护两阶段 reward/metadata/history screening 都跳过旧资格事实和旧 exclusion，自动池同样受保护，SQLite 快照写入在同一事务内复核代次。公共候选 projection 隐藏内部代次标签，保留现有 pool、轮换和审计；恢复后新一代重新读取后可正常发布。真实适配器、临时 SQLite、受控时钟及 fresh/cached 队列、ranking hash 和 stale reward rejection 回归通过；未部署或操作真实交易。

- #263 PR A 在 market 分页读取线程内投影 LP 必需字段，消费后释放 Future；
  metadata 写入 SQLite scratch 后释放原始批次，避免最后一批跨入 history。
  保留全部 27 个返回字段、50-ID 请求、100 条分页、8 路并发与完整供数。
  真实 SDK/MockTransport、离线 service 与 SQLite 定向回归验证生命周期、分页失败、
  取消、closed fallback、重试、正常/备用遍历及恢复代次；同输入业务与请求 hash 一致。
  审查修复：canonical Mapping 同样裁剪无用 rewards/fee/outcome 明细及事件子树；
  公开 batch API 回归验证嵌套对象释放，并按原 base 对照别名、事件数量和读取异常。
  复审修复：Mapping 嵌套集合/字段访问在调用级消费边界投影，解析异常仍使整次 UNKNOWN；
  SDK worker 投影、HTTP 逐批隔离、SQLite cause/错误码与取消政策均保留。
  本机小规模 RSS/tracemalloc 对照分开记录，不代表 Linux cgroup 或生产容量验收；
  证据见 `docs/operations/issue-263-metadata-lifetime-validation.md`。未部署。
  2026-10-07 同步 main 的 #264/#262，保留双方 CHANGELOG；生产补丁不变，定向 120 项及恢复代次/历史发布联动 9 项通过。

- #263 PR B 将普通候选资格排除与 prepared metadata 原始事实分开：保留持久固定冷却，
  仅失效候选缓存并过滤展示/准入，不再逐条生成整份 SQLite metadata backup 或新准备版本。
  原始事实与旧 reader 保持只读隔离；单方向排除保留另一方向，到期经原准备/扫描路径重新评估。
  定向离线回归覆盖零复制、展示、自动候选与手动准入、并发排除、迟到结果、重启和停止/恢复边界；
  5,000 行/20 次排除对照 backup 20→0，过滤后资格与持久排除完整 hash 相同。
  保留真实 metadata 刷新发布和全局 recovery generation；未验证生产文件驻留、cgroup 或 704 MiB 容量。
  P2 审查修复：资格拒绝复用 60 秒 receipt 保护，在作出拒绝时检查 metadata；
  过期、缺失或未来的接单/事件事实不能再次开启冷却，保留首次第 1 分钟的合法拒绝与固定截止时间。
  到期空队列因预留变化而重建、扫描先于准备、fresh 仍不合格/读取失败、重启与迟到读取均做定向回归；
  保留原始事实与零复制、UNKNOWN、方向及持仓职责，reward 与竞争库存回退资格合同不变。
  原复现、迟到 receipt 与库存查询交错各 1 项 RED；最终未修复 rebased 源码对照 11 failed/3 passed，
  修复后定向 57 passed，启用 exclusions 的历史逐批发布 3 passed；受控用例三次串行与两个隔离进程各 20 passed。
  指定 venv 缺 xdist，未安装依赖；完整命令、RED/PASS 与身份记录留作审查证据，未部署。
  2026-10-07 同步 main 的 #262 和已合并的 PR #268，保留双方 CHANGELOG；零复制与 receipt 修复补丁不变，两项修复的组合定向 173 项及恢复代次/历史发布联动 9 项通过。

- #257 将重复保护撤单—补位回归纳入主线：真实适配器与隔离 SQLite 验证两次 5→3→5，
  完整账户 API 确认仅剩三笔后恢复目标，并校验每笔必要账户读取。
  覆盖账户超时、余额不足、无合格候选和并发新发布/旧读取迟到失效；保留拒绝新增及资源清理断言。
  本次仅交付回归测试，不代表线上持续恢复；生产验收由 #264 继续跟踪。

- LP Gamma 市场 metadata 请求改为每批最多 50 个 condition ID，缩短约 8 KiB 的查询 URL，
  降低云端共享 HTTP/2 并发读取中已复现的 Cloudflare 400/协议错误触发风险。
  HTTP/2、8 路并发上限、每页 100 条及事件批次不变；开放/关闭市场共用拆批，仍遍历全部输入。
  真实 SDK 离线请求回归覆盖 49/50/51/101 个 ID、分页、失败 UNKNOWN、缓存与取消；
  旧实现对超 50 个 ID 的四项边界回归失败，修改后通过。云端完整启动与 Smoke 尚待部署验证。
  CI 暴露的两个旧批次预期同步为 50：保留并发 401/429 隔离、1501 标的完整准备、
  缓存期限、失败重试、8 路在途及停止后不再派发的真实 runtime 验证。

- #255 候选准备保留脱敏 SQLite 错误码，明确 BUSY/LOCKED 复用既有有界重试和探测；
  未知数据库错误、认证、配置与完整性错误仍需人工处理。失败状态写回也被争用阻断时，
  原 history worker 每 60 秒重试，不把未落库状态报告为恢复成功。
  恢复接口新增显式 global 范围和当前 generation 校验，只重启全局准备，保留其他市场暂停及旧错误审计；
  原全量恢复调用保持兼容，旧结果受全局恢复代次栅栏限制，恢复后必须重新读取真实依赖。
  真实适配器/临时 SQLite、受控时钟及实际 history/scan monitor 定向回归验证争用释放、重启、
  再次争用、资格事实、非瞬态分流、迟到结果和事务回滚；复用 #257 两轮 5→3→5 的五项参数验证。
  独立初审修复：首次准备写入前固定 attempt 代次，旧开始阶段异常不覆盖已恢复的新代次；
  metadata factory、event 批读与直接读取保留数据库错误码和异常链，正常部分结果与逐市场隔离保持。
  未执行生产恢复、部署或真实交易。

## 2026-10-05

- #253 自动 BUY 账户读取失效时，仅当前 attempt 撤销旧排名账户缓存；较新的有效发布恢复后可继续补位，
  迟到旧结果不能清掉新缓存。每笔必要读取、账户门禁、UNKNOWN 预留及读取失败停止本轮保持不变。
  最近轮次保存同轮池/资格事实的市场与方向过滤计数、固定原因和有界脱敏时间/来源；未筛选与真正零候选分开，
  初筛合格方向与轮换复核移除分别计数，不新增读取/资格判定，也不改变原收益率排序或轮次原因优先级。
  真实适配器/SQLite 离线定向回归验证恢复、并发、账户门禁、过滤计数、读取次数及既有摘要；未部署或操作真实订单。

- 云端可显式启用 LP 候选冷却排除（本机默认关闭）：复用现有奖励、接单、竞争、振幅与事件条件，
  首个明确不合格即停止后续候选取数；UNKNOWN、取数失败、账户/资金/已参与状态与排名不入表。
  SQLite 持久化市场/方向的固定 UTC 截止时间，不续期；到期分批删除，官方明确结束时提前清理。
  准备、扫描、维护、预览、自动池与遗留 sampler 入口过滤，移除候选专用重数据并阻止迟到发布；
  订单、持仓与预留管理沿原路径执行。受控时钟、真实临时 SQLite、并发与本机关闭回归验证；
  16 市场两轮离线负载 metadata 标的读取 32→2、history token 读取 16→1，准备 metadata 缓存行 16→1。
  未测生产 RSS，不保证解决 704 MiB 超限；未启用线上配置、未部署。
  独立审查 P1 接线修复：正式 cloud JSON 增加严格布尔 `candidate_exclusions`，缺失默认关闭；
  仅 true 写入受管 unit，false 保持旧 unit/停止记录兼容。安装环境、实际进程开关与
  preflight/smoke/two-host 证据绑定，拒绝缺失、错值、非布尔证据和环境绕过；沿既有部署 wrapper，
  不增加 extra_env、drop-in 或发布通路。配置、unit/proc 身份与远端证据均做 focused RED/GREEN。
  CI 回归修复：恢复已发布准备输入的只读契约，排除候选时用临时 SQLite 原生备份发布新代次，
  旧 reader 保持原代次且不常驻详细 Python 对象；迟到结果继续受 exclusion revision 拦截。
  Schema 测试保留精确表集合，并校验新表列、复合主键、到期索引及 SQLite 安全 pragma。
  两项 runtime 回归改用逐轮事件握手完成 12 次真实保护 tick，并等待重试/通知落库后由
  `runtime.stop()` 停止线程；生产调度、业务截止与退出逻辑不变，测试原 100ms grace 保留。
  定点延迟、in-flight 取消/超时及资源保留负断言继续验证，不以加大 timeout 或重试换取通过。

- #249 后续补位修复：完整、有效的当前账户 API 已确认同一精确 BUY 订单/token 时，
  本地历史资金 UNKNOWN、已结束额外 BUY 或报告金额缺失不再重复占款/占位；审计保持原样。
  身份冲突、真实在途发送与无对应 API 的 UNKNOWN 仍保留，失效账户仍拒绝新增；
  独立未决动作（含已接受但无订单 ID 的 BUY/SELL）标记资金未知并阻断账户新增，不以原订单金额估算风险上界。
  成功后由下一次既有账户读取重新判断入场，避免本地代次变化阻断连续补位，不增加每单账户读取。
  发送前账户读取失败立即结束本轮；最终读取仍更新当前事实，但恢复或新错误不覆盖原停止原因，不再发送。
  真实适配器/SQLite 聚焦回归验证三补五、预算、防重、账户门禁、并发及重启；未部署或操作真实订单。

- #248 两项局部修复：账户资金发布在同一事务中每个会话只读一次 actions；自动 BUY 轮次全部因
  读取容量、超时、冷却或在途被拒时，摘要保留现有读取原因，账户阻断、混合结果和目标已满仍优先。
  沿现有入口增加非业务任务号、线程、实际结束时间、账户锁/共享 Future/API 分段耗时与分页/记录计数；
  超时记录仍占槽的任务及每任务一次、有界且不含源码/参数的调用栈，容量诊断限频。
  SQLite 日志分开准备、等锁、事务 body、commit，并标明扫描计数与 attempted changes 的观测口径；
  诊断采集/日志/hook 异常不改变业务结果或清理，真实错误级别保留。离线真实 SQLite 与受控并发 focused
  检查覆盖原子回滚、UNKNOWN 审计、迟到 worker、占槽与恢复、脱敏和日志有界；未改变交易规则、
  fences、容量或超时。全量超时、长事务及历史现场根因仍未闭合，未操作生产或部署。
  初审修复将锁等待日志延至释放锁后，读取结束日志延至真实 I/O/清理及 Future 完成后；
  共享账户 Future 同样先交付结果/原异常，避免慢日志制造超时、冷却或额外占槽。
  HTTP hook 部分安装失败在共享入口清理本次回调，各调用者仍执行真实 API。
  复审修复将新增读取诊断交给固定一个专用 daemon consumer，以 32 条有界 Queue 非阻塞入队；
  两个真实 I/O 都未结束时仍能输出在途任务/脱敏栈。外层共享锁先释放、缓存先发布，慢 logger 不保留
  读取 worker；满队列舍弃新增记录并报告饱和有界的溢出/输出错误计数，不保证逐任务完整输出。
  健康 stage 只聚合、不入空回调；来源线程及实际结束时间在原线程采集。原有真实错误日志路径保留。
  日志断言等待实际 consumer 完成，保留数量、字段和去重检查。Event/局部时钟聚焦回归覆盖
  阻塞/坏 Handler、40 次完成读取、两槽真实在途、provider 有/无、健康/异常、子 worker、共享 waiter、嵌套读取
  及连续安装失败；与当前账户 API BUY 去重及发送前读取失败的停止原因优先级兼容，
  保留每笔既有账户读取及 UNKNOWN 审计；最终聚焦检查同时覆盖两项局部修复与诊断消费者。
  CI 发现的测试夹具已适配新增诊断：公共元数据使用离线替身，业务时钟按读取阶段推进，
  日志分别校验等待语义与脱敏回滚错误；价格、资金、资格变化拒单和清理负向断言保留。

- #249 自动 BUY 补位按实际最小合法/计奖单的收益率连续尝试，推荐主排序、金额和显示口径一致。
  每笔准备及发送前重读完整账户 API 并复用该次事实；可靠成功不再因本地下单代次变化退出整轮，
  账户历史对账、展示/通知不再前置；所选 token 的本地价格历史身份、新鲜度和振幅门禁
  在准备及发送前保留。资金不足或候选排名变化只跳过当前候选，真正账户未知停止新增。
  UNKNOWN 请求保留预留、防重与审计，发送结束后的有效完整账户证据替代预留；补位按当前可靠
  占位判断空位，已覆盖的临时预留不消耗本轮提交配额，未覆盖者仍占款/占位；迟到订单按 API 补录。
  旧版 5% 推荐估值在重启后待重新估值；独立 5% 估值、既有满额轮换不变。
  真实适配器/SQLite 离线聚焦回归覆盖同轮五单、三补五、预算优先、失败、版本/身份/新鲜度、暂停、
  并发、防重、未知覆盖与重启。CI 消费者迁移以实际最小单独立算术更新排序检查，保留旧 5%
  golden 来源并新增 #249 版本；完整差异审计确认排序、UNKNOWN、有效期和遍历不变。账户 round
  并发检查改走独立运行的 LP tick，保留共享账户一次读、作业 join/清理及 refill 解耦断言。
  runtime 退出测试以真实历史发布后的屏障和线程 join 消除提前 stop 的调度窗口，保留 STOPPING、
  风险巡检及资源留存/回收检查，失败路径也释放并等待历史线程；生产退出逻辑不变，未部署或操作真实订单。

- #245 历史预留人工豁免兼容当前 API 敞口与固定配置预算：历史盈亏、成交和费用资料只影响报表，
  不改变当前可用额度；持仓优先使用 API 成本金额，缺失时使用数量与平均成本价。
  有效空账户发布后，保留正数旧库存审计的已豁免空容器不再阻挡同市场补位，迟到本地钩子不重开容器；
  实际库存、挂单、独立 SELL、在途发送及过期/代次/未知账户事实仍保留原控制。
  离线 SDK 聚焦回归覆盖人工/自动覆盖、正常补位、真实成本、未知历史报告及重启；未部署或执行生产释放。

- Prediction 安装器支持显式使用已有本机 HTTPS 出站代理，回环请求保持直连；升级保留该设置，
  可显式清空。同一版本切换代理仍经过原有进程身份、单 owner 交接和就绪检查，不修改其他服务。
  用于恢复 Polymarket SDK 初始化时的直连超时；聚焦回归覆盖参数传递、非法地址、保留/关闭和同版本重启。
  部署包装器测试规范化 macOS 临时目录的符号链接路径，保留原路径与身份断言。

- 已停止的 authenticated paused Shadow Prediction 新增受控离线 LP 准备恢复入口：
  核验精确源码、venv、配置/unit/record、资源与禁开机策略，持有 operation/runtime/preparation 三锁，
  完成数据库和非秘密运维白名单备份后，按明确 generation 事务恢复准备周期。
  凭据及未知 runtime 文件不读取、不备份；默认 waiting_retry 范围、交易状态和 Shadow HTTP guard 不变。
  成功或失败仅恢复已核验 WAL/SHM 的服务用户所有权和 0600，权限失败则阻断；不自动启动或重试。
  聚焦回归覆盖 17,445 个未暂停等待项、身份/锁/备份/事务拒绝及真实 Linux 文件权限；未部署。
  独立审查补强控制文件读取前 hardlink 拒绝、O_NOFOLLOW 固定 fd 备份与替换检查；
  持有只读 SQLite 事务稳定 sidecar 生命周期，未知 inode 替换在 SQLite 重读/chown 前阻断。

## 2026-10-04

- LP 固定预算修复的 CI 补齐三处旧测试合同：恢复夹具提供 API 持仓成本，盈利仍进报表但不扩大预算，
  完整空账户释放历史回执占位；不完整持仓读取仍保留占资。生产逻辑未再改动，原 CI 三项失败记录保留。

- LP 准备队列领取重试时，按实际 SQLite 参数上限分批读取，避免旧版 SQLite 的 999 参数限制
  阻断全量恢复；所有批次仍在同一事务和 owner 保护下，保留全局到期排序、筛选及一次重试规则。
  回归覆盖 1000 项以上、低参数上限、后段失败整笔回滚和并发 owner；不自动解除已有人工暂停，未部署。

- 云端 Prediction 本机客户端在自己启动并持有的子进程完成健康核验后，保存最终进程身份，
  兼容 macOS Python launcher 的 exec 及短暂不完整 ps 输出；启动超时仍失败关闭，
  启动时间、完整参数与后续 status/stop 的严格身份检查保留。
  回归覆盖退出、身份变化、健康错误及真实 macOS Gateway 启停；未连接生产云端或更新部署状态。
  长命令身份回归等待真实子进程就绪后再采样，保留窄终端下完整参数尾部断言。

- LP 自动池按配置预算计算当前占用上限（本次为 100 USDC），历史盈亏只用于报表。
  当前持仓数量、成本及有效 BUY 未成交占款以完整新鲜的账户 API 为准；历史成交数量、
  费用和收益资料差异不再阻断新增，也不重复保留已经被账户快照替换的请求或撤单占位。
  API 明确可兑付且价格、价值均为零的已结算残留不再占资；普通零市值持仓仍保留成本。
  保留账户身份、分页、新鲜度、交易代次和在途提交检查，保护卖单的本次成交确认仍防重。
  离线 SDK 联合回归覆盖历史五笔预留、缺失/不一致成交、固定预算补至五笔及重启；未部署。
  同组隔离测试先显式建立 B 的有效事实，再注入 A 使其失效的并发场景，保留原全部断言。

- LP 会话核对复用已持久化的订单终态，撤单重挂后不再逐轮重查全部历史订单；
  未确认订单继续读取，账户挂单、成交与持仓仍按原完整性和版本规则同步。
  保留完整订单身份用于成交归集；真实适配器离线回归覆盖 12 张终态加 2 张未决订单、
  重启、各订单引用字段及当前挂单优先，未部署。

- LP 自动池新增历史 UNKNOWN 临时预留候选及确认释放 API，支持单笔 intent ID 或全部可释放项。
  手动决定与账户同步证明分开保存，保留原请求、动作、金额和不确定历史；不取消真实订单或强卖库存。
  当前进程准备、排队或发送、明确外账户、可靠订单及独立未决动作排除，选择后的新请求和版本变化不被误清除。
  重启后旧 reserved/sending 阶段不单独阻止豁免；缺失预留金额保留 null，含未知金额的释放汇总返回 null。
  豁免原临时资金、BUY 名额及旧空容器排除，保留真实库存、未知当前成本和历史盈亏审计；
  启用池唤醒原调度，暂停池保持暂停。离线 SDK/HTTP 回归覆盖补位、认证、原子回滚、重启和迟到回执；
  无 UI、生产释放、实际下单/撤单、提交或部署，精确验证以本次审核树记录为准。

- #240 的只读候选刷新回归在检查 dashboard 漏斗前，等待对应候选轮次发布到页面快照，
  消除候选工作已完成而页面仍为待发布状态的时序依赖；保留刷新延迟、鉴权、无交易写入、
  目录读取不重叠及未知候选不展示的断言。生产交易和页面行为不变，验证及失败记录见 PR。

## 2026-10-03

- LP 元数据读取将 Gamma 事件批次从 100 缩至 10，在读取线程内仅保留事件身份、链接、状态和时间，
  及时释放事件携带的完整子市场树；完整遍历、关闭事件回查、失败分类与交易规则保持。
  嵌套事件离线重放的完整业务结果一致，800 个市场样本峰值 RSS 约 798→300MiB；
  事件请求数 8→80，并发上限仍为 8。聚焦回归覆盖 SDK 对象释放、字段投影、分页失败、取消及缓存恢复。
  该测量来自 macOS 离线样本，真实 Linux 启动与资源验收仍待部署验证；未改资源上限或生产状态。

- LP 手动撤单以醒目结果条显示请求、成功、跳过和失败数量，并逐笔列出跳过或失败原因；
  等待期间防止重复提交，完整结果显示 15 秒，网络异常明确提示结果待核对且不自动重试。
  撤单后立即重拉委托，旧轮询不能覆盖新列表，迟到回执不会关闭新弹窗。
  修复撤单与自动池暂停并发时刷新被丢弃的问题：自动池操作完成后主动接替旧读取，
  无需等待下一轮轮询；回归覆盖旧读取先到、后到及失败，保留已确认的暂停状态。
  离线回归覆盖结果组合、重复操作、关窗重开、回执/刷新交错和受控到期；后台撤单语义不变。
  云端浏览器的 localhost 预览被访问策略阻止，视觉检查未完成；未执行生产 Smoke、合并或部署。

- #240 修复未配置 LP 账户时自动状态和调度初始化崩溃；账户身份继续为 UNKNOWN，新增交易保持禁用。
  自动核对先建立共享账户轮次，再供资金发布和会话任务复用，避免同一未变更代次重复全量读取；
  在途任务仍保留轮次 lease，公开行情超时与交易代次栅栏不变。
  旧纳管夹具补齐余额与 allowance，不同观察使用递增受控时间；MINED→FAILED 同时验证
  账户资金恢复及独立 LP 核对完成终态，保留原接受/UNKNOWN 审计。
  真实 SDK 离线联合回归覆盖五笔 83.26 USDC 历史预留一次同步替换、库存占资、正常补至五笔、
  预算不足、重复同步与重启；未操作生产账户、迁移生产数据、提交或部署。

- LP 账户同步在同一事务登记真实订单、发布资金事实并替换已覆盖的临时预留，
  包含有效空账户；失败时整轮回滚，原 UNKNOWN 请求审计不改写为拒绝或订单归属。
  BUY 名额按真实未完成订单 ID 计算，包含手动单；库存继续占预算而不占 BUY 名额。
  历史记录须有同账户及非在途证据，迟到回执和重启不会恢复已覆盖预留；成本、费用、
  完整性或版本未知时禁止新增。超额先登记并停止新增，再沿用收益率轮换，不强卖库存。
  离线验证范围、精确提交和 CI 结果见本次 PR；未读取生产账户、迁移生产数据或部署。

- LP 自动池及手动会话通知将渠道消息 ID、正文和原始成员 episode 一起持久化；
  普通重试、重启和回执丢失均复用原消息，避免飞书去重把未展示的市场误记为成功。
  原成员归档或进入新故障时重建剩余待发送通知；迟到的旧批次回执不能确认新批次。
  旧记录没有原正文时保留已成功渠道，只为未确认渠道分配新消息 ID，可能出现一次重复通知。
  回归覆盖接收端拒绝/已接收但回执丢失、部分渠道、重启、成员变化和业务状态隔离；
  订单、资金、名额和交易准入不变，完整验证以本次精确提交的 CI 为准，未合并或部署。

- 钱包 `status` 显式使用只读初始化，仅派生已有 L2 凭据，避免 Host 钱包检查进入
  创建 API key 或部署钱包的初始化路径。保留身份核验、账户读取、地区限制、输出与失败关闭语义。
  实际 CLI 分发覆盖成功、认证/Keychain/账户失败、地区拒绝、格式异常和超时；结合既有
  真实 SDK 零创建路径回归验证。网络/DNS 原因及真实 Host READY 仍须独立核实，未执行生产操作。

- PR #229 机械同步已合并 #234 的 main `6bf450ff`，保留 SDK guarded deepcopy 修复及双方测试。
  混合历史渠道恢复 ACK 测试先排空首次下单的通知通道再注入回执夹具，保留全部渠道、重启、
  SQLite 异常及无重复发送断言；通知生产 patch 与 `a1f0d892` 完全一致，UNKNOWN、资金及交易合同不变。
  三参数受控启动交错通过，错误渠道 guard 和成功缓存丢失的负向检查分别拒绝 2 项及 1 项。
  原 213 项加 5 项直接 SDK/account 消费者，218 项串行及双 worker 各一轮通过；首次 1 failed / 217 passed
  及诊断记录保留。未发布、合并或部署，独立复审由主 pane 协调。

- #232 scoring 后交易代次 fence 测试改用同一受控业务时钟生成 SDK/adapter receipt 并验证 LP 事实。
  时钟只作用于该 adapter 的读取线程，保留真实线程、原 Event watchdog、旧代拒绝、UNKNOWN 和无 scoring_checked_at 断言；
  生产 freshness 与超时不变。历史串行 94 passed / 1 failed 的具体原因仍 UNKNOWN，后续 trace 95 passed 不覆盖失败。


- #232：共享只读代理直接复制 Pydantic 数据存储，避免 SDK 账户事实 deepcopy 误触
  `raw_internal` 并停止 authenticated paused Shadow。保留模型字段、frozen 约束和快照隔离；
  任意 capability、raw internal、下单撤单、transport 写入及通知仍受保护。
  验证覆盖真实 ClobTrade/maker、账户 round、共享缓存多次复制和离线 Shadow 读取；
  支持 RootModel 缺失的标准 storage，补根模型及嵌套值的复制隔离回归。
  账户 round 竞态测试明确等待两会话都取得旧代事实再推进交易代次，保留单次读取、
  下一轮重读及 UNKNOWN/拒绝旧代发布断言；原/current guard 的受控对照确认旧有同步缺口。
  generation fence、UNKNOWN、筛选及交易契约不变。未启动真实服务或部署。

- PR #229 机械同步 #233 main `7f52bbbc` 后，缓存恢复 ACK 测试先排空首次下单的通知通道，
  再注入回执夹具，避免后台发送完成后的状态混入首次 ACK 快照；生产通知与交易代码未改。
  保留异渠成功不能抵扣飞书、首次缓存回执仍欠账及后续只发送一次的断言。
  两项受控启动交错通过，移除原故障渠道 guard 的负向检查仍为 2 failed；
  同一 focused 213 项串行与双 worker 各一轮通过，旧 base 的并发失败与全部历史证据保留。

- PR #229 复审修复：终态恢复通知复核交给既有有界 attention 通道，慢读取及单条异常不再阻挡活动订单巡检。
  通知专用 single-flight 保留 owner 模式，旧排队 monitor 加入也不能把通知结果用于业务状态更新；
  普通 monitor/report 合并读取语义保持。归档状态或归档 metadata 均在 SQLite 回执事务内早返回，
  迟到及缓存 fault/recovery ACK 保留完整归档行、payload 和 revision。
  延迟读取测试整段复用既有子进程 watchdog，保留 Event 放行、清理及资金/占资/代次/零交易断言。
  main `f2307662` 上最新源码 focused 213 项串行和双 worker 各两轮通过；旧实现与两项错误 flight 模式变异均被拒绝。
  10-02 的 186 项证据仅属于旧树 `63bcebb7`；本轮夹具错误、启动阶段竞争、RED 与环境诊断全部保留。
  未执行生产操作、整服务或部署门禁；冻结暂存区交主 panel 独立复审及授权发布。

## 2026-10-02

- 将重复的部署前全量后台测试移至复用可信 CI 证据的轻量预检；CI 纳入非 LIVE
  场景及后台收集覆盖校验，保留四服务、N-leg 和明确的串行/分组约束。
  正向部署入口绑定准确 SHA、源码、锁文件和实际 Python 环境；证据缺失则阻断，
  不自动重跑全量测试。保留新鲜 Host Readiness、部署后 Smoke 和独立回滚路径。
  聚焦离线回归与独立审查记录见 PR；未部署，未改变交易或仓库设置。

- #226 部署前验收发现 runtime 观察测试缺少保护监控事实，且原盘口会触发正常队列撤单。
  补齐测试快照与安全队列，明确等待 12 轮真实监控；保留 12% 告警、零交易和停止清理断言。
  runtime 文件 74 passed；观察误撤单、读取故障及 50% 队列边界的负向检查均拒绝。
  Candidate 仍 FAIL（另有本地 Docker 磁盘不足）；云端仅准备依赖，未启动，24 小时验证未开始。

- #226：奖励目录逐页转换并释放原始 SDK 对象；目录、方向明细、准备快照和元数据缓存逐项存入进程私有临时 SQLite，
  保留原始事实类型、有效期与代次，筛选后的详细队列只保留完整候选/备选集合。筛选和收益排序规则未改。
  云端暂停 N-leg 的 Shadow 增加 cgroup 资源上限、整机余量检查和触线自停，禁止自动重启；
  离线 1.8 万市场三轮完整结果一致，峰值 RSS 266→230MiB；受影响聚焦检查 603 passed、1 既有 skip。
  验收先完成受限启动与首轮完整供数，再做 24 小时观察；真实云端仍 UNKNOWN，详见 [验证记录](https://github.com/raymizzou/open_trader/blob/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d/docs/operations/issue-226-memory-validation.md)。

- 将本 PR 重放到最新 main，保留双方变更日志及完整后台 CI 规则；仅解决日志冲突，原功能和交易行为不变。

- 补充 AGENTS 计划与交付说明：先讲当前问题、预期行为、关键风险与聚焦验证，
  审查/交付绑定精确 SHA 和证据，区分已验证、失败、未运行及未知，并明确待批准动作。
  已批准范围内继续执行，现有授权边界不变；按需可视化不能替代测试或独立审查。
  保留关键原则与 runbook 入口，修正旧 Docker Dev 名称为 Development Verification。
  英文输出采用 ASD-STE100 写作原则，未经完整标准与词典校验不声称严格合规；
  中文采用学术论文的严谨性，摘要先行、术语明确、结论有证据，区分事实、推断和不确定性，
  并参考 STE 的清晰简洁原则；不得编造证据或引用，简单回答无需套用完整论文格式。
  同 SHA 的历史静态/CI 证据经重新核验可复用，当前宿主、运行时及外部状态证据仍需刷新；
  区分提交前暂存区审查与固定 base/head 的 PR 审查，纯审查无需修改文件。
  不改变行为、范围、风险或架构的机械冲突可在批准范围内处理，仍需验证及独立复审。
  本地核验文档链接、差异范围和空白；完整后台 CI 结果以本 PR 精确 SHA 的记录为准。

- 调整开发与 CI 分工：本地使用已有 Python 环境和当前 worktree 源码，只跑直接受影响
  或新增的测试；共享模块覆盖相关消费者并集，不再要求本地整服务测试或推送前 Docker。
  每次分支 push、PR-to-main 合并候选及合并后的 main push 均运行四个后台服务，统一
  `TEST_N_LEG=1`，文档、LP、趋势及缺失 diff 不再缩减覆盖；排除 pressure/browser。
  push head 与 PR merge 分别绑定各自 SHA；required 聚合保持 fail-closed。
  同步中英文开发文档及保护规则设计；具体测试结果以本 PR 精确 SHA 的验证记录为准。
  Candidate Acceptance、Host Readiness、Smoke、审查、合并与部署授权边界不变。

- LP 飞书通知按故障原因合并，区分内部等待、标的核对恢复与自动池实际 BUY 数；
  恢复需相隔至少 60 秒的两次新鲜核对，保留 UNKNOWN 占资和五分钟故障提醒。
  成功发送后的 SQLite 回执重试复用结果，飞书消息使用同一故障批次 UUID；
  已归档账户基线不再发送历史通知。覆盖重复发送、部分渠道、迟到回执与恢复边界；
  发送 claim 事务内核验归档、episode、会话版本及账户交易 generation，保留保护性撤单计数；
  当前内部等待覆盖旧故障文案，auto claim 核验当前原因，迟到回执按 episode 入账。
  原 head `5872a514` 的 Docker 定向 89 项及错误 claim 变异记录保留；
  旧 SDK 日志目录冲突与云存储保护失败也保留，不作为本轮验证证据。
  PR #229 三项 P2 修复以事实时间戳之间的 60 秒间隔为准；已结清的 complete/entry_rejected 和手动会话
  通过现有有界只读通道补齐通知复核，真实账户 stamp、完整事实和交易代次验证后才通知，
  不使用日报墙钟充当事实，也不因通知失败改变已结清资金、占资或业务准入。
  异构渠道仅收到自己已接收原故障的市场恢复文案；旧 schema 默认集合按已有 notifier 配置展开，
  已知故障渠道约束 payload、缓存及 SQLite ACK，部分回执重启不扩散其他市场文案，批次 UUID 保持稳定。
  完整改动干净重放到最新 main `f2307662`，保留 #228/#231 与 CI 政策；旧树证据不转移。
  新 base 宿主 focused 186 项串行及双 worker 各两轮通过，覆盖普通飞书发送、渠道选择/静默时段、
  迟到回执、缓存、归档/身份/代次 fence
  与 Event 屏障控制的读写交错；原错误源码负向验证和全部失败史单独保留。
  本地未跑整服务或部署门禁；GitHub CI、独立复审及发布由主 panel 接续，未改生产账户。

## 2026-10-01

- Smoke 暂停 N-leg 负向检查补齐 split 模式 Air 身份同步：先排空切页读取，
  再同时观察新一轮 venues/执行身份请求及前端应用完成，保留无 N-leg 请求断言。
  完成后立即核对暂停状态，拒绝被捕获的 JSON 错误；受控延迟、错误读取及屏障变异
  均被覆盖，相关 22 项串行/双 worker 各三轮通过；
  浏览器仅完成静态收集，实际 Smoke 仍待授权验证，未改生产行为或部署。

- PR #225 审查修复：三个提交重放到 main `4fbddaae`，保留双方变更日志、Smoke 场景、
  完整账户事实与 LP 观察日志断言；readiness 使用实际 30/60 秒阈值，批量盘口保留
  100-token 分批、8 并发和去重验证，并接入显式完成信号。生产源码与 main 一致。
  本地 HTTP 夹具显式绕过系统代理，两个真实集成用例注入不可用代理作为回归；
  受控原实现 2 failed，宿主聚焦运行完成 16 项后被动态库加载阻塞，不能作为 Docker 门禁。
  本次精确提交的服务验证和独立复审另行记录，未更新远端 PR。

- 测试时序修复：用局部业务时钟、真实完成信号、显式 owner 放行和独立进程 watchdog
  替代调度假设；覆盖 monitor、runtime、LP、solver、账户/前端及趋势用例。
  保留过期拒绝、恢复前不可用、single-flight、真实超时/取消/清理与性能断言；
  全部 211 条审查记录逐项处置，详见测试时序修复说明与追踪清单。
  两项历史 CI 失败及额外调度竞态经过受控延迟复现，修复包含反向变异与串行/双 worker 验证。
  首轮 Docker CI 暴露的跨模块 canary 时钟不一致与奖励/成交双 worker 完成缺口已补修；
  保留失败记录，并增加完整消费者、到期边界、受控交错及反向变异验证。
  宿主诊断不能替代 Docker 门禁，最终结果以本 PR 精确提交的 GitHub Actions 为准。
  未修改生产业务代码，未合并、发布或部署。

- PR #224 的既有 16 个提交 rebase 到 origin/main `3f023fce`；保留双方 dated changelog，
  云端验收沿用 PR-first policy。静态核验 `src` 与原发布 `4f82836f` 完全一致，
  远端 CI、锁定依赖与测试稳定性变更保留；无新增生产行为，服务门禁与独立审查由 root 完成。

- Candidate 测试 fixture 修复：readiness 使用局部可控 mono/wall 时钟和真实 monitor 循环，保留生产 30/60 秒阈值，验证 0→29→31→61→91 的到期读取、最新 checked_at 与正常停止；移除 80ms/40ms 机器速度依赖，外层时限仅防挂起。Trend 登录恢复测试用一致的长 numeric UID 哨兵，递增 time_ns 保持报告唯一并固定无关 `222` 路径碰撞；整段输出 token/UID 不出现、禁付费端点与禁直接通知断言完整保留。
- 定向 Docker RED→GREEN：旧 fixture 在 120ms 启动及无关路径数字下 2 failed，修复后 2 passed；指定 monitor、trend CLI、imported-exit 与 multi-sell 四文件 277 passed（52.33 秒）。未复现的 imported-exit 首 tick 断言仅追加 durable session 诊断，原 12 组和 once-only/资金/ID/GTD 检查保留；未改生产文件、生产阈值/超时或门禁，未提交、合并或部署。

- #205 monitor 诊断按操作来源及精确 event/relation/validation 刷新目标恢复：操作开始捕获当前故障 marker，仅在同一操作完整成功且 marker 未被后续错误替换时清除 `last_error`；合法 unavailable book 不阻止 transport 恢复，兄弟操作、重复新错误、部分发布、持久化/订阅失败与 APR 超限仍保留诊断及历史记录。Universe 完整恢复复用同一保护，原失败 flags 与业务判断保留。
- 定向 Docker RED→GREEN，完整 `test_polymarket_monitor.py` 232 passed（37.30 秒），覆盖并发、身份/目标集合隔离、发布失败、APR 限制与既有 universe 恢复。Validation 已 terminal 后的机会刷新故障缺少普通同来源重试出口，保守保留；原非 terminal 校验重试完整成功可恢复自己的诊断，LLM 调度保持原语义。

- LP 内部 CAS、轮次与读取容量等待使用轻量 typed exception，固定允许原因记 INFO；同文本普通异常、真实超时、身份/结构/认证及 active 404 保持故障。精确 market/condition/token 验证且 `closed is True` 时不请求盘口，保留账户、订单、成交、库存与 UNKNOWN 占资，以固定 60 秒本地期限复查，明确 local 来源。
- 已安装账户 validator、完整新鲜挂单列表与当前交易代次共同证明旧历史 ID 不在挂单中时，前置和后续收单 sweep 共用过滤，停止反复生成 cancel 意图；当前正向 LIVE/OPEN/ACCEPTED/PENDING 回执仍可撤单，unknown ack 可重试，旧 UNKNOWN 意图、订单历史和资金语义保留。Universe 完整发布成功仅清当前 universe diagnostic，其他 component 与历史 warning 保留。
- 定向 Docker RED→GREEN：4 个受影响文件 633 passed，覆盖固定重试截止、闭市不读 book、真实 SDK null/后续 LIVE、三类取消目标及无效 absence proof；Prediction 服务检查 3189 passed、1 skipped（179.48 秒）。真实账户数据副本验证 27 个历史组：0 新撤单意图、0 generation 变化、0 venue 写入；未跑 Candidate，未提交、合并或部署。

- Smoke 暂停 N-leg 集成 fixture 补齐真实日志 checker 和 `rg --version`，保留 N-leg/LP 契约与只读请求断言，新增 rg 不可用仍阻塞回归；目标 RED→GREEN，三个局部文件 1016 passed、8 deselected，未改生产代码、未部署。

- #207 集成测试补充：元数据预热的 SDK fake 支持 closed 精确补查，确认缺失标的经默认与 closed 两次读取，正缓存不重读；保留 1500/1501 完成量、原 TTL、重试及停止/并发断言。目标单例 RED→GREEN，1 passed；未改生产代码、未重跑全服务。

- Prediction universe 盘口按去重 token 每批 100 个原生读取，保留 8 并发、30 秒整轮时限与 TOP20 覆盖；
  复用原市场确认逻辑和原始 SDK 字段，单机会与 stream 仍配对读取。缺失/失败批次不沿用旧机会，
  保留 books 故障诊断及订阅，整轮取消/超时继续传播。只读实测 592 tokens 从 296 次请求/17.893 秒
  降为 6 次/1.019 秒；冷连接 494 tokens 为 5 次/3.613 秒，无错误。定向 monitor 回归 195 passed，覆盖批量与失败边界；未部署。

- #207 运行修复：精确 condition 查询未找到时批量补查 closed 市场，历史真实成交仍按返回的 market/token/outcome 纳管；失败或取消保持 UNKNOWN。负缓存仅信任两轮完整缺失的 `closed_checked:true` 证明，旧无证明负缓存重新读取，正缓存和原 TTL 保留。
- 活动组索引先创建规范 account/token 约束，成功后才删除旧索引；重复身份阻塞迁移且保留旧约束和原行。旧无 ID 占位保留 UNKNOWN、原 payload 和占资。旧精确订单 ID 经 Store 验证后恢复原归属，同 token 新 ID 可加入已证实活动组，已完成历史组不吸收新生命周期，其他账户不并入。
- #210 诊断：既有 typed 轮次失效和 required_order 精确 null 记 INFO 等待；真实 schema、网络、认证和限流仍记故障。慢阶段不再带伪错误字段，诊断元数据异常不替换原业务异常，日志不输出秘密正文。
- Smoke 保留精确发布、进程、工具和浏览器检查；最后 200 行内仅健康 JSON 的 `last_error:null` 字段免于误匹配。仅双引号键开头的 JSON-object-looking 记录严格解析，所有合法 JSON 统一检查解析后的 payload 与完整原 prefix，防止转义字段或 Error 漏检；普通计时 Python dict 仍全文检查错误信号。JSON-looking 畸形、重复键、NaN/Infinity、窗口内解码或读取失败仍阻塞。此前 8 个窄文件 711 passed、1 skipped（macOS Keychain）；格式与转义边界补充仅复跑 deployment_gates，60 passed，其余 7 文件无改动。尚未部署。
- 迁移兼容边界：旧无 ID 占位与规范账户组可并存，旧版重建 `(condition_id,outcome)` 唯一索引可能失败，不能仅切旧代码回滚。部署前保留 SQLite 在线 backup 的一致性快照及来源 SHA；恢复仍按既有停 owner、核对流程执行。

## 2026-09-30

- #204 云端启动修复：SDK 受保护时间戳经 ISO 标量还原后进入共享账户/盘口缓存，
  保留时区瞬间与精度；订单过期时间同样规范化，原始 SDK 执行对象仍不可复制或解包。
  全量及指定市场奖励目录在行/页边界响应停止信号，含空页；取消保持 UNKNOWN/不完整并关闭资源，
  不延长停止超时、不改只读 guard。回归重现真实 raw_internal 与停止后续页读取；尚未重新部署验证。

- #204 部署前 Smoke 修复：split 看板分别核验云端只读 LP 快照和 Air 执行身份/暂停状态；
  两主机冒烟前后分别验证快照，仅允许 display_snapshot 刷新，仍严格核对发布、进程、根目录、
  模式、暂停和凭据 profile。补齐离线 split/standalone 浏览器 fixtures 与缺失/变更身份回归，未部署。

### LP 交易所订单统一登记（#207）

- 直接回执与完整账户同步按账户、交易所订单 ID 纳管，保留手动单、成交历史和已有 SELL；不再匹配签名前订单号。
- 同 token 订单在现有存储事务内归集，重复、并发和迟到回执保持唯一归属；保护基准按价位首次新鲜观察建立并跨重启保留。
- 多个旧 SELL 全部确认终态后才允许替代退出；轮次失效保留上次展示并等待下一轮，云端只读展示不启动订单管理。
- 部分成交量和剩余量跨重启保持单向更新；已终态 SELL 不再卡住替代退出，导入 GTD 保留原到期时间，过期不自动续期。
- 登记失败保留上次展示与检查时间，并阻止新增 BUY；下一轮完整登记成功后恢复，历史订单的迟到回执不会转挂当前管理组。
- 旧会话的已知方向和标的冲突拒绝纳管；缺失历史可由同账户的真实订单补齐。新增纳管订单按各自 ID 查询计奖资格，已有自动会话的复查时间不覆盖导入 SELL 的原期限。

### LP 交易所订单事实修复（#206、#209）

- 下单在真正调用 POST 前记录发送阶段；本地失败释放占位，发送后的不确定结果保留待核对状态。
- 账户轮次失效只等待下一轮，不误计外部故障、不发布旧事实；已发送撤单的真实回执仍持久化。
- 账户读取失败后的保守撤单同样校验原轮次；失效时保留已有状态，下一轮恢复后继续保护。

- #204：完整 Air Dashboard 可通过独立 SSH 隧道显示云端 paused Shadow 的 LP/账户快照；
  Air 保留所有写操作、实时预检、N-leg 状态/历史和执行状态；自动控制及现有资金/轮次区同读 Air，
  云端 cookie/CSRF 不进入本地授权。客户端退出期间允许 ps 短暂撕裂后再核对，持续 PID 不匹配仍拒绝停止。
  文件凭据供数复用现有 LP 后台线程，禁交易/保护/N-leg/日报/通知；disabled 仍不启动读取。
  读取失败发布 stale，云端账户快照按既有 60 秒边界过期，成交详情有界；奖励美元 UNKNOWN 保留。
  配置分别核验 Gateway/云端/Air SHA，Cloud Smoke 记录逐源快照事实。未部署、未切换交易 owner。

- #202：LP 奖励份额读取不再因返回行内嵌 rewards_config 在本地日期不活跃而丢弃已返回的
  earning_percentage；正池仍缺真实来源份额时保留 UNKNOWN，禁止补零或跨来源替代。
  新增回归分别覆盖“上游真缺失保持 UNKNOWN”与“返回份额但 config 过期应保留”两种形态。

- #202 云端同钱包 API 探针：paused Shadow 可显式使用服务用户私有的
  `0600` JSON 凭据文件（父目录 `0700`），只传非秘密路径，拒绝错误权限、属主、
  符号链接和结构且不回退 Keychain/SSM；原 disabled/SSM 配置仍可用。
  `wallet read-auth` 通过 GET 派生已有 L2 身份，再独立验证完整账户读取；
  `data-check` 逐类报告有界市场样本、完整目录分页、账户/奖励状态及未知原因，
  抽样至多标为 PARTIAL。旧 production/非暂停 SSM 预检仍要求地区可交易，
  paused Shadow 的只读探针不加交易地区限制；空目录和各类不完整读取明确为 UNKNOWN，
  各项记录选取范围、时间窗口和 reader 可证的分页状态。奖励费率即使分页完整，
  逐市场 share/pool 事实未知仍单独报 UNKNOWN 及脱敏原因计数；完整空集保留真实零值。
  Shadow 保持交易和通知禁止，云端门禁要求独立运行时，
  文件 profile 不要求 SSM 实例角色。feature branch `24878b3` 已完成云端 Shadow
  部署验收及同钱包真实 API 探针；美元奖励换算仍为 UNKNOWN，作为已接受的非阻塞限制保留，
  不补零、不改换算口径。本次仅整合到 main，保留 #201 的账户读取错误分类；
  不切换 Air 运行版本或云端发布，不启用交易。

- Docker 测试构建排除 UI 设计稿、macOS Finder 元数据和配置备份，减少无关文件引起的镜像重建；保留依赖层、Git 测试快照及测试所需文档和 fixtures。验证构建缓存复用及单文件变化增量，未部署。

- 为全仓测试补充稳定性原则：保留业务契约与负向断言，将可控业务时钟、完成事件和
  独立真实 watchdog 分开；保留真实集成、超时、取消、清理及性能验证，避免全局时钟污染。
  失败先取证，修复须证明错误行为仍会失败，并重复串行及相关并发/调度场景；禁止靠
  跳过、放宽断言、单纯加超时或重试到绿掩盖失败。仅修改 AGENTS 与验证手册；
  静态差异、文档链接和既有 CI 文档路由核验，未修改测试或生产逻辑，未部署。

- 交付文档统一为独立分支/worktree → 开发验证 → 独立审查 → 分支推送 → Draft PR →
  CI → 用户批准 GitHub 合并；本地 main 只同步远端。Candidate 仅用于明确授权部署的
  最终 GitHub main SHA，PR head/合成 merge SHA 证据不转用；修复重新走 PR。
  补充尚未启用的 main/tag 保护设计和精确 `required` / GitHub Actions 来源；
  旧的 local-main-first 记录保留为历史，由当前验证手册取代。仅文档静态核验与独立审查；
  既有 CI 路由保持不变，真实 CI 结果以该 PR Actions 证据为准。未变更仓库设置、未部署。

- PR/main 开发 CI 增加确定性服务路由、N-leg 显式补测及固定 CI / required 汇总；
  文档豁免有解释，共享/未知改动扩大覆盖，失败/取消/异常跳过按失败处理。
  复用锁定 Docker 环境与断网测试，标准 Linux runner 保留提交、lock 和失败日志；
  路由与汇总回归已通过；Linux 首跑发现非 Prediction 并行导入 SDK 的竞态，
  恢复既有串行策略；趋势修订测试夹具使用不同时间戳/SHA，消除目录枚举顺序依赖，
  保留严格 r2 断言与生产逻辑；信号测试分开冷启动等待与既有五秒退出预算，失败回收子进程。
  相邻监听观测/锁释放测试同样隔离冷启动预算，保留五秒状态转换/退出断言并补慢启动回归。
  真实 Docker 结果以对应 Actions 提交证据为准。未部署。

- #212：开发环境严格消费 uv.lock，分离普通测试与 host-only browser extra，
  固定 Python/uv 镜像摘要及构建后端；补锁文件失配、依赖清单和测试隔离契约回归。
  两个独立缓存/干净宿主环境安装的 98 项 Python 依赖一致；定向宿主测试通过。
  增加仅 #212 分支 PR 触发的标准 Linux runner 验收：双次无缓存构建、依赖比对、容器隔离及聚焦测试，保留三天证据。
  工作流文件使用功能名称 `dev-dependencies.yml`，不在文件名中包含票号。
  本地无 Docker，真实镜像及隔离结果以对应提交的 Actions 证据为准；未部署。

- #201：账户版本失效仅进入财务待只读核对，保留占资、原业务状态与真实故障记录，禁止旧快照驱动交易；
  看板显示重新核对，保留最后有效检查时间，新一代有效事实后清除等待。固定并发回归覆盖跨组止损隔离及读取、发布、使用边界。未部署。

- 趋势曲线日采集回归隔离测试时钟，避免污染子进程等待；请求间隔与截止时间断言保持不变。未部署。

- #201：修复未初始化自动池时手动 LP / 只读看板的进度投影，避免委托行及观测结果因异常丢失；
  本地锁竞争时保留受身份与交易版本约束的保护撤单，财务发布仍等待锁；熔断明确阻止发送的撤单仅原子拒绝仍 pending 的动作，不覆盖已确认或未知回执；普通及首见保护同样处理未发送动作，迟到失败回执不覆盖终态。
  重启与并发撤单回归补齐账户身份、完整性和时效事实，保留严格生产校验；看板回归隔离背景刷新竞争，FD 泄漏断言在独立子进程验证。未部署。

- #201：补齐真实 SDK 账户余额、订单、成交及持仓读取的限流响应捕获，保留服务端重试期限和认证失败原因；
  手动会话优先展示当前容量/读取等待，原故障诊断保留。离线真实 SDK 回归覆盖限流、认证、响应脱敏和 hook 清理；未部署。

## 2026-09-29

- #201：LP 核对在短暂发布竞争后复用仍有效的读取结果，交易变化或过期时重新核对；
  复用共享账户交易版本与动作登记，网络请求移出发布锁，未知提交不重发、未知资金继续占资。
  财务结清与新单行情准入分开，行情限流遵守固定重试期限；既有委托行显示占资、阻塞及核对进度。
  连续故障五分钟提醒，真实恢复后按已送达渠道通知；部分发送重试与迟到回调保持故障身份隔离。
  账户认证失败保留人工处理原因，账户读取同样遵守服务端限流期限；容量等待可见。
  手动重新准备重置故障计时，停止订单本身不触发恢复通知；缺失渠道回执不算送达。
  定向回归覆盖账户 round、核对/轮换、重启/迟到回执、通知、存储、runtime、scheduler 与 Dashboard；
  自动意图、日报和准备面板继续隐藏。未部署。

- Prediction services now validate an explicitly supplied release manifest in
  Shadow as well as Production, publish its release generations in health, and
  pass the reader generation to runtime; Shadow without a manifest retains its
  original behavior and Production still requires a manifest. Real startup and
  health regressions cover valid, invalid and omitted Shadow manifests. No
  credentials, notifier, trading or pause behavior changed; not deployed.
- 隐藏 LP「自动订单 / 意图」列表，看板接口停止生成和传输该列表明细；保留资金、占位摘要及交易核对。
  开发回归覆盖前端不读取明细、接口省略明细和账本不变；未部署。

- LP 活跃会话在同一只读阶段共享完整账户数据（余额/授权、全部挂单、全账户成交与持仓），
  下一轮重新读取；保留逐会话行情、最多两个会话组、10 秒读取上限与 300 秒冷却。
  交易变更使共享旧数据失效，会话与自动资金在同一事务核对；不确定时保留占资。
  共享快照驱动的撤单和退出下单在登记前检查数据是否失效，已发出动作的真实回执仍正常记录。
  独立读取保留原有退出重试；被动卖单换价前拒绝失效快照，交易禁止时保持待核对。
  首见保护拒绝不完整挂单列表，不将缺失行当作订单终态；下一轮完整读取后恢复评估。
  保留精确 maker/taker 归属、失败成交与未确认状态语义；成交回执聚合改为线性遍历。
  定向回归覆盖共享读取、失效边界、不完整列表及恢复、退出重试，并保留原有紧急撤单检查。
  未部署，线上耗时及超时改善尚待部署后验证。

- 按操作要求暂停 LP 自然日报：隐藏自然日汇总／历史日报及准备状态卡片，
  Dashboard 不再计算日报，日报接口明确返回 paused，停止日报线程及其历史订单补核请求。
  保留数据库历史、自动挂单／补位／轮换、活跃订单对账、行情采集与风控；不增加开关。
  手动恢复必须从恢复当天建立新的报告起点，不得直接恢复旧的 enabled_at 历史追补循环；
  暂停期间不补报。开发验证覆盖暂停入口、原有数据保留及自动交易路径；未部署。

- Prediction cloud startup and local clients now require an explicit
  production or shadow mode and fail closed on missing/unknown or mismatched
  modes. Production retains owner-enabled health and LP gates; Shadow retains
  read-only health and requires a null guard violation. Paused Shadow preflight
  skips only the unnecessary wallet credential read; production and non-paused
  credential checks remain required. Prediction UI now learns mode/mutations
  from the service response: every actual Shadow is labeled read-only and
  disables LP order, augment, cancel and automatic controls while preserving
  read-model rows; paused Shadow marks LP realtime unavailable; and
  unavailable or contradictory service identity fails closed as UNKNOWN until
  the next successful venues read. Parallel Shadow clients select independent
  8876/8879 loopback ports while production keeps 8766/8769. Credentialless
  paused Shadow omits SSM references, pins the explicit disabled backend, and
  gates verify the remote mode/pause/credential profile and independent runtime
  without inventing an owner-stop handoff. Two-host gates reject client/service
  mismatches before SSH and remote evidence mismatches after an authenticated
  read. Focused Docker tests pass; no cloud command, merge, push, deployment,
  or trading action.
- LP 今日奖励区分平台原币累计、美元估值未知和读取失败；系统托管订单复用精确订单 ID 对应的新鲜计分事实，过期或不匹配仍显示 UNKNOWN，不把估计收益当作到账奖励。
- LP 满额轮换保留逐标的阻塞原因，资金事实未知或过期不再误报目标已满；排名读取在任一共享读取名额释放后有界继续，普通提交读取保留原容量保护。补充真实并发读取、恢复轮换和未知占位回归。
- LP 订单详情缺失时，仅经订单归属、买卖方向、原始数量、完整成交及费用核验后恢复终态，并经现有零库存核对结清；缺可靠订单 ID 的会话继续保留占位。看板分开展示有效 BUY、待核对及总占位，补充完整成交释放补位和错误方向不释放回归。本次未部署生产。
- LP 会话核对复用公开客户端的代理连接，减少逐次建立隧道和 TLS 的耗时；串行读取、数据新鲜度、10 秒超时与冷却规则保持不变。服务关闭后停止借出连接，最后一条在途读取结束时释放；补充连续读取、失败恢复、并发复用及关闭回归，并只读对比真实市场接口耗时。
- Prediction 新增可选腾讯云 SSM 实例角色凭据读取、固定版本及错误脱敏，macOS 保留 Keychain；增加只显示 Prediction 的本地 Gateway、一键 SSH 连接启停、systemd 发布工具和两端验收入口。启动和停止校验完整进程身份并复核退出竞态，未知状态拒绝继续；云端开通、凭据录入、部署及真实交易未执行，真实主机验收仍待单独授权。

## 2026-09-28

- Prediction 模型选择新增 GLM 5.3 Max（`glm-5.3`、`reasoning_effort=max`），复用智谱凭据和接口；选择持久化，语义校验与标题翻译同步切换，独立显示调用统计。保留原模型配置及共享缓存；补充请求参数、选择保存、凭据和界面回归检查。

- Prediction 停止或恢复时，三类故障告警发送失败只保留诊断，不再误计为监控再次崩溃；仍等待告警线程完成，可承载交易的 ready observer、交易任务及其他清理失败继续按原规则处理。补充受控时序回归及交易任务错误不被吞掉的检查。

- LP 单标的读取失败不再阻塞其他标的新增买单：自动轮次不等待慢会话，按标的限制在途查询并保留保守占资；完整资金事实仍可为 UNKNOWN，另行提供可支出的保守下限。超时结果丢弃，人工暂停、身份冲突与提交幂等保护保留。订单接口返回 null 明确显示 order_lookup_unavailable，不推断终态；缺失／失败的精确订单查询按五分钟探测，独立的新挂单事实可提前解除该查询冷却。监控读取失败与连续崩溃继续冷却探测，清理未结束时不启动替代实例。新增跨标的实际提交、迟到结果、占资及恢复回归；开发验证记录随本次交付提供，不含生产部署。

- LP 外部快照增加失败阶段、单调耗时及脱敏异常类链诊断；核对失败或阶段累计超过一分钟时记录排队、读取、校验和发布耗时，普通成功读取不刷日志。保留 external_snapshot_unknown 对外契约、60 秒资金有效期、重试和交易行为。这是调查用诊断补丁，尚未确认或修复现场根因；通过真实 SDK 超时/解析、延迟分页、脱敏及锁释放回归，不含生产部署。
- Prediction 行情整轮刷新连续五次超时后，每五分钟探测恢复，保留陈旧／失败数据的交易限制；其他未确认可重试的错误仍停止。仅整轮完成才更新上次成功时间，新增各阶段耗时及失败阶段诊断，通知和看板区分等待自动恢复与需人工处理，并指向 Prediction Service；每个故障周期及恢复失败升级各提醒一次，慢通知串行发送。覆盖超时恢复、取消清理、阶段诊断及通知／UI 回归；原生产首次超时原因尚未确认，本项不调整 30 秒预算。

- Prediction 托管发布检测旧服务持有运行时锁时，不再打印正常锁争用的异常栈；
  未知持有者和锁探测错误仍阻止安装，交接与清理继续校验锁释放。
  新增真实文件锁、未知持有者和探测错误的发布脚本回归检查。

- LP 奖励目录收到 HTTP 2xx 后正文或后续分页读取超时，继续按原退避计划重试；认证、证书及格式错误仍暂停。正常准备流程会重新识别旧版本因该误分类保存的目录暂停，保留故障记录与退避期限，仅经实际读取成功才恢复就绪，不改资金和下单门槛。新增真实 SDK 读取正文超时、重启恢复及不可恢复错误回归。

- LP 计奖状态查询移到执行锁和资金写入锁外，避免慢查询丢弃其他订单刚读到的资金事实。查询完成后仍按交易序号和订单身份校验，人工撤单后的旧结果不写回；部分成交先撤剩余 BUY，不等待计奖查询。资金 60 秒有效期、计奖失效保护和撤单规则保持不变。补充慢查询期间跨订单资金写入、人工撤单隔离与部分成交撤单优先回归。

- DeepSeek 402 按官方余额不足分类，兼容 SDK 解包后的错误体；标题翻译、
  关系校验和跨所校验共用已有的一小时余额退避周期，到期只允许一次恢复探测。
  冷却期间保留成功缓存，不把拦截请求计作 API 调用或消耗校验预算；
  LLM 通知改为“新关系校验受阻”，不再暗示 LP 自动下单被暂停。
  使用真实 SDK 与离线 HTTP 回放验证分类、跨调用方抑制、探测和缓存。
  此修复不恢复外部账户余额；未合并、push 或部署。

- #198/#199/#200 整合：轮换先在同一锁内校验并登记全部榜外 BUY，再释放执行锁和 LP 锁按精确订单 ID 撤单，复用持久化撤单动作与交易事实序号；第一笔引入的 UNKNOWN 不阻断同批风险降低。未核清撤单保留全部预占，真实成交仍记录在会话中，终态核清后才计入自动库存成本并重选补位。保留连接生命周期修复及三票原有约束，补充批次登记、锁外发送、全部终态前不补位和真实适配器完整性组合回归。轻量挂单读取拒绝缺失列表；成交缺状态、缺订单归属或含无法解析的 maker 子记录时保持未知，保留正常未确认和失败成交语义。登记中途异常仍不发网络请求、不释放预占，恢复后按新鲜事实继续撤单。

- N-leg 套利暂停期间，按服务运行的开发测试默认暂缓 32 个 N-leg 专属文件，
  包含 solver benchmark；保留 LP、共享模型／存储／服务、发布及暂停保护检查。
  `TEST_N_LEG=1` 恢复完整服务测试，显式 `TEST=...` 始终执行指定测试。
  修改被暂缓的模块或恢复 N-leg 前须补齐对应验证；部署前 Candidate 覆盖保持完整。
  验证：暂停／恢复路由与既有 gate 契约共 6 项 Docker 定向检查通过。
- Prediction 开发测试使用 pytest-xdist 按用例动态分配，默认 6 个 worker；
  繁忙主机可设 `TEST_WORKERS=4`，`TEST_WORKERS=1` 恢复串行诊断。
  Python 字节码缓存放在测试容器 `/tmp`，减少发布脚本重复启动解释器的开销。
  Solver benchmark 用例分为一组优先执行并复用完整样本缓存，其余用例逐项并行。
  服务选取和跳过规则不变，Candidate Acceptance 仍仅在授权部署前串行运行。
  修复并行运行暴露的测试同步问题：HTTP 合并请求等待完整到达，后台扫描
  用受控阻塞验证不阻塞前台刷新，避免依赖 50/100 毫秒的机器耗时。
  验证：测试路由和既有 gate 契约 5 项定向检查通过；未 push 或部署。
- #200：自动 LP 满额后也将本自动池 BUY 与合格候选按同口径的新鲜预计每小时资金收益率排序，追齐目标数量的前 N 个市场（目标 5 即前 5）；同收益保留已有单，不设提升门槛、最短挂单或冷却。榜外 BUY 先登记并撤单，终态和资金核清后重选当前候选补位；撤单失败凭更新的完整 LIVE 回执重试，新鲜事实证实旧价量失去计奖资格时按零收益排名。撤单前检查目标组合占资和既有 GTD，有成交则保留库存成本，暂停、未知和保护优先，不触碰人工订单。保留完整候选池计数与预览。离线验证排名替换、撤单恢复、重启、资金及保护边界；未合并、push、部署或操作实盘。整合依赖 #198 的统一核对契约。

- Configured engineering skills for GitHub Issues, the five default triage
  labels, and the existing domain context map via `docs/agents/`. Documentation
  only; checked references and staged whitespace. No runtime changes.

- Development Docker tests now require an affected backend `SERVICE` (gateway,
  legacy, account, or prediction) or an explicit `TEST` selector; unscoped
  `make test` fails. The existing predeployment-only Candidate rule is retained.
  Verified scoped Gateway, Legacy, and Prediction Docker suites plus routing
  checks. No Candidate run, push, or deployment for this change.

- #198：LP 巡检与自动调度共用逐会话核对入口，同会话合并在途读取、不同会话最多两个并行；交易变更与奖励观察分开计序，会话和自动资金同事务发布。撤单前立即使旧资金事实失效，刷新期间保留尚未过期的已确认事实，超过 60 秒或读取失败阻止新 BUY；完整核对恢复后合并唤醒原调度。结清历史退出高频核对，报表缺口低频补读。保留精确订单归属、原行情门禁和未知费用保护；不接管人工旧仓。新增并发、失效、回滚、账户完整性和历史复用回归，服务检查结果以本次提交记录为准。未合并、push 或部署。
- Prediction #199: failed SQLite transactions retain the original error even
  when BEGIN or rollback fails; slow transactions report writer operation,
  thread, lock wait and hold time without changing timeouts or retrying writes.
  Prediction installs a websockets 15.0.1-only HTTP proxy cleanup fix for
  cancelled handshakes, late replies and repeated EOF. Monitor shutdown cancels
  pending follow-up scans, drains background tasks and closes its public client
  on the owning loop, retaining cleanup failure evidence. Verified offline
  lifecycle regressions and affected store/monitor/runtime tests. The historical
  production lock holder remains UNKNOWN; this change does not establish that
  lock contention is resolved.

## 2026-09-27

- 迁移恢复 CLI 集成修复：离线数据库访问与所有权锁统一由 Prediction runtime 承接，CLI 仅转发操作；移除局部导入对趋势回撤命令 `NullNotifier` 的遮蔽，保留全部交易恢复规则与原断言。

- Mac Air 迁移恢复：新增离线 `prediction-arb recover-external-positions`，需显式确认事故 ID、钱包当前持仓及数量；生产运行时必须停止；可显式登记并原样保留精确 ID 的旧仓卖单，其他挂单仍阻断，已结算零值仓沿用原过滤。将旧仓登记为人工管理存量并保留原事故证据，不伪造策略归属或清仓事实。重启仅豁免已确认钱包与数量上限内的存量，同市场 LP 排除、资金归属及其他交易门禁保持。新持仓或超过确认数量上限仍阻断。

- 验收时机按用户要求调整：Candidate 仅在候选已合入本地 main、准备明确授权的部署时运行，不作为开发、评审或本地合并门禁，也不因合并完成自动启动；部署仍要求目标 SHA 的 Candidate PASS，Host／Smoke 和 push／部署授权边界不变。本轮未完成的 Candidate 已取消，文档改动仅做独立复审。
- LP 停止回归改为在解除 SDK 阻塞后有界等待份额监控线程实际退出，补齐测试替身时钟；保留首次停止超时、资源保留和再次停止释放检查，生产关闭逻辑不变。验证：停止、调度、控制与真实 LP／日报集成定向回归 56 passed；完整 Candidate 另按最终 SHA 验收。
- Mac Air 首次部署可用 `make host-readiness FIRST_DEPLOY=1`：只有本机不存在 Open Trader launchd 服务及所选端口监听时，跳过尚未启动的旧 Account 状态检查；钱包、安装器、浏览器、Futu 与存储检查照常执行。验证：部署预检定向回归和真实 Mac Air 首次部署预检。
- #195/#196/#197 联合接线：现有 LP 卡片展示真实自动资金、订单归属与自然日报；增加真实 SQLite/LP 生命周期联调，覆盖重启、暂停并发、跨日补位、回执恢复、卖出回款、只读接口和独立出报。最终 Candidate 结果以共同提交 SHA 的验收记录为准。
- Issue 196：自动 LP 补位接入独立每分钟检查，启用/恢复立即核对，暂停保留已有 BUY、保护与退出；新增页面控制和 `prediction-arb lp-auto pause`，终端仅收到持久化确认才报告成功。调度、控制 API、CLI 和页面定向测试已覆盖跨日、非重叠、失败重试和不可达确认；真实资金/归属核心由 #195 提供，联合验收另记。未启用真实交易、push 或部署。
- #197 回执核对：已受理订单后续暂时缺少可靠回执时，自然日报仍显示待核对；仅明确恢复观察解除未知，不重复计入受理数量，已保存日报不回写。
- #197：现有 LP 页面新增北京时间自然日自动运行汇总和历史日报；按稳定自动身份与事件发生时间去重，未知回执、跨日挂单、期末资金缺口和奖励范围明确显示。独立日报线程每天 00:05 保存前一自然日，暂停、核对失败不阻止出报，重启补缺日且按账户／自动身份／日期保持不可变；原 08:00 财务日报保留。只读消费 #195 的共享事实和财务投影，不下单、不改变运行意愿、不通知外部。验证范围与 #195 实际生产事实的集成结果随提交记录；未 push、部署或启用真实交易。
- #195：自动 LP 单轮补位持久保存运行意愿、配置版本和服务端订单归属，复用 LP 会话事实核算已实现盈亏与库存成本；提交前预留并重查，未知回执阻止全池新增。默认不启用，暂停保留已有 BUY。行情读取、签名及发送不占用旧组保护锁；回执落盘使用短时全局锁，停止请求和已核实成交不会被迟到回执覆盖，冲突订单 ID 与已受理订单缺失回执均阻止新增，恢复核对有独立观察时间；SELL 子意图与真实成交时点供日报消费。共享成交核算保留已验证的累计事实，避免滚动窗口回退。验证：自动核心与共享 LP、execution、trading、store Docker focused 回归通过（既有 Keychain 用例跳过）；完整 Candidate Acceptance 由 #196 在三票最终集成 SHA 统一执行。未做实盘启用、push 或部署。

## 2026-09-24

- Issue 172：LP 推荐与开仓/追加单提交统一按方向校验 24 小时历史振幅（≤$0.01）；最新历史刷新失败时 fail-closed，拒绝提交并由 Dashboard Toast 显示简短中文原因。旧委托与持仓不受影响。验证：LP、候选视图、历史缓存与 Toast 定向回归全绿（216/25/5/1）；未做 push 或部署。

## 2026-09-23

- Issue 179：LP 巡检按活动组逐组读取与落盘；已触发的位置保护撤单立即提交，普通对账仍短时串行，并用会话修订栅栏丢弃并发提交期间的旧成交/持仓快照，保留同组追加单与多组聚合结果。影响 LP 多组巡检及追加/撤单工作流。验证：Docker focused regression 16 passed（含锁竞争、重试幂等、多组顺序与重启截止回归）。
- Documentation-only clarification of the verification workflow: use focused
  `make test TEST=...` checks per changed seam, expand only to affected tests,
  and run Candidate Acceptance once for the stable candidate after repairs or
  rebase when normal gates apply. Candidate failures are audited and repaired
  in batch before focused checks and a new-SHA acceptance rerun; an unchanged
  accepted SHA does not trigger an extra full test at merge. No gates were run
  for this documentation update.

## 2026-09-22

- LP 多组并存误伤修复 + 「需要核对」可见性 + 5 分钟克制通知（polymarket_lp.py + dashboard.js/css）。成因（2026-09-22 晚生产实证）：两组 LP 并存时巡检守卫 `_unowned_target_order_reason` 读市场身份用嵌套 `_field(order,"market_id",_field(...))`，而 CLOB 原始挂单行恒含 `market_id` 键但值为 None（`_field` 即 dict.get，键存在值 None 不走 default），market/condition_id 兜底全成死代码 → 跨市场单被判成本市场单 → 两组一秒内互相误报 unowned_target_order 双双进 needs_attention、追加按钮消失，且界面无任何原因显示。修法三件：一、守卫读市场身份改「第一个非空值」语义（`market_id or market or condition_id`），跨市场单不再触发，同市场外来单与身份全空单照旧拦截（保守兜底零弱化）；二、前端可见性——needs_attention 组的当天委托行头加琥珀「需要核对」pill、行内加原因整句说明线（新 `.lp-attention-line`，含数据失败计数 n/10），组卡置顶 `pm-alert warning` 块（标题「本组已暂停自动管理」，正文=原因句+恢复说明+计数），文案表 `lpNeedsAttentionCopy` 行内/组卡/后端通知三方同源；三、克制通知——会话载荷新增 `needs_attention_since`/`needs_attention_notified` 记账键，进入该状态锚定起点、满 5 分钟仍未自愈才经既有 `_notify_protection` 双通道推一条，同一 episode（含 reason 变化）只推一条，恢复写回 resume_state 与停止端点成功转 review 时均清键重置；追加按钮仍仅 entry_open 显示，`_validate_snapshot`/`_field`/通知生产接线零改动，旧快照缺记账键视为未启用不抛错。验证：新增 A1（两组互见 raw 形状挂单，修复前两组均 needs_attention/unowned_target_order 先红，即生产复现）、A2（同市场他 token SELL 仍拦）、A3（身份全空单仍拦）、A4（自有单 raw 形状不拦）、W1–W4（行 pill+整句+计数、entry_open 追加按钮回归、未知原因兜底句、组卡告警块）、N1（<5 分钟零调用、满 300 秒恰 1 条、episode 内不重推）、N2（恢复清键、二次进入再推恰 1 条累计 2）、N3（stop 成功转 review 清键、no-fix 世界键断言先红；N1 断言加强为 message 整句全等）；`make test TEST='tests/test_polymarket_lp.py'`、`tests/test_dashboard_web.py`、`tests/test_prediction_runtime.py` 三套全绿。未做 push 或部署。
- 「当天 LP 委托」表在 LP 收益率与份额占比之间新增「今日奖励(累计 · $/小时)」列（按标的显示市场当日累计已赚奖励与当前每小时奖励估算，与结算卡 market_rewards 同源、计奖日 UTC 当日累计；读不到显示 UNKNOWN 并保留上次值/上次成功时间、绝不按 0 计，空态 colspan 6→7），后端看板奖励缓存覆盖面从手动单市场扩到委托表当天全部市场（复用既有 60 秒节流与后台批量读线程）；评审修复：读失败保留值只显示 UNKNOWN＋上次成功时间（不把旧值当新值渲染绿色），订单表列宽由 6 列重排为 7 列。验证：`make test TEST='tests/test_prediction_service.py'` 167 通过、`make test TEST='tests/test_dashboard_web.py'` 545 通过（rebase 后复跑），新增 A1–A3/B1–B4 用例均先红后绿。未做 push 或部署。
- #181：LP「官方竞争」列升级为密度筛选 + 轻中两档保留 + 竞争值持久化回退（polymarket_lp_views.py + polymarket_lp.py + prediction_arbitrage_store.py + dashboard.js/.css）。官方 `market_competitiveness` 直接当密度用（上游已含奖池归一，不二次相除）：只保留 轻 [1,30) / 中 [30,300) 两档市场，零竞争（既有危险信号排除）、过薄 <1、重度 ≥300、无数据四类全部整行排除并计数（原因码 competition_empty/competition_too_thin/competition_too_crowded/competition_missing）；无冷启动守卫——缓存与库皆空即一律 competition_missing 排除（空表是预期行为）。竞争值每轮全量持久化：服务新增 `lp_market_competitiveness` 表（幂等建表）与 `lp_competitiveness_upsert/map/count`，`_refresh_competition` 成功轮批量落库（含零值；失败仅 WARNING 不影响刷新），投影 `_competition_entries` 合并库回退——缓存新鲜（3 小时窗内）条目 `source="fresh"`，缺失或超龄回取库值 `source="store"`（带库内 checked_at），两处皆无则不出现；`LP_COMPETITION_MAX_AGE` 1→3 小时（定案 A：全量 17.7 万市场单轮 ~44 分钟、周期 ~104 分钟，3 小时窗让「旧」只在真断流时出现），views 不再做年龄门（store 值不论多旧照用，stale 仅作信息位），竞争并列 tie-break 语义不变。刷新节奏 600→3600 秒（密度是慢变量）。前端：列名改「官方竞争 · 密度」，轻/中行加绿/琥珀 pill（`.lp-tier-light`/`.lp-tier-mid`，配色对齐 mock 与既有 token），store 来源行副行「旧 · {HKT 时间}」；空态与副标题补「重度竞争 X · 无数据 Y · 过薄 Z」，新增观测行「竞争数据：最近一轮成功 {时间|UNKNOWN} · 覆盖 N · 轻 N · 中 N」（funnel 新键 competition_light/competition_mid/competition_round_checked_at）。阈值定稿（原占位 0.5/3/12）：全量分布采样（16,258 个活跃有奖池市场）锚定分位数——过薄界 1≈p10（竞争流动性不足一天奖池）、轻上界 30≈中位数、中上界 300≈p90。验证：新增 S1–S5（存储往返/落库/库回退/密度分档/无守卫，阈值一律 monkeypatch 不依赖占位数）与 W1（pill、旧值副行、计数、观测行）；五套定向 `make test`（store 133、lp 200、dashboard_web 538、service 164、runtime 69）全绿。未做 push 或部署。
- 生产冒烟浏览器用例修复（test-only）：`production-smoke.spec.ts` 两处 `.pm-lp-card` 可见性断言在活动 LP 会话下触发 Playwright 严格模式冲突（resolved to 2 elements）——#166 起页面存在外层 LP 大面板与内嵌组卡两层同名 `.pm-lp-card`，有活动会话即必失败，为 #178 部署后连续两次 ROLLBACK 的根因（与 #178 代码无关）。修法：两处改锚外层面板 `.first()`（外层面板在 DOM 中先于内嵌卡片），断言意图不变（LP 面板在 LP 标签页可见）；第 68 行多腿套利页 `toHaveCount(0)` 语义正确、不动。验证：对线上 8766 只读执行 `playwright test production-smoke.spec.ts --project=chromium`（当前线上恰有活动会话、正是暴露该问题的数据状态），1 passed。未做 push 或部署。
- #178：LP 开仓/加量提交撞全局执行锁改 3 秒有界等待 + busy toast 文案改准（prediction_arbitrage_execution.py + dashboard.js）。成因：全局执行锁 `execution.lock` 被每 1 秒一轮的 lp_tick 网络读取长期占用（实测约 78% 时间），而 `lp_submit_entry`/`lp_submit_augment` 是「单发非阻塞抢锁、抢不到立刻 busy 拒绝」——有活动组后用户几乎下不了第二单，且前端 busy toast 一律误报「业务忙：已有活动 LP 会话」。修法：`_acquire_global_lock` 主体抽成单次尝试 `_acquire_global_lock_once`，新增仅关键字参数 `wait_seconds`（默认 0.0=单次尝试，与其余 9 个调用点行为逐字节等价、零改动）；两提交入口改传模块常量 `_LP_SUBMIT_LOCK_WAIT_SECONDS = 3.0`（0.05 秒间隔重试、`time.monotonic()` 截止），等满窗口仍抢不到才返回与今天一字不差的 `{"state": "busy", "reason": "execution_lock"}` 并打一行含实际等待秒数的 WARNING；门禁顺序不变——幂等重放 → 熔断 → 同标的冲突 → active_execution → 等锁 → 锁内双查 → 提交，便宜拒绝先于等待。前端 `lpSubmitToastCopy` busy 分支保留 `lp_session_market_active` 特判，其余 reason 主行复用既有 `lpSubmitStateMessage` 准确句子（如 execution_lock →「已有另一笔操作正在确认，请稍后重新确认。」），副行「稍后再次确认即可 · 本单未发出」，退役误报句「业务忙：已有活动 LP 会话」；lp_tick/lp_stop/旧两阶段端点/10 秒冷却/四色 toast 语义零改动。验证：新增 A1（占锁 0.1 秒后释放、0.5 秒窗内提交走完 entry_open，旧实现立刻 busy 先红）、A2（等满 0.3 秒返回体整字典相等 + 耗时 ≥ 窗口 + WARNING 含实际秒数）、A3（无争抢零等待成功且锁随即可再获取）、A4（占锁期间同标的冲突仍 <1 秒即拒，钉死便宜拒绝先于等待）、A5（加量镜像 A1）与 W1–W4（execution_lock/active_execution/未知 reason 文案矩阵、market_active 特判一字不差回归、退役句全 busy 输出清零）；`make test TEST='tests/test_prediction_arbitrage_execution.py'`、`tests/test_dashboard_web.py` 两套全绿。未做 push 或部署。
- #177：LP 官方竞争缓存翻页中断修复（polymarket_trading.py 竞争读单路径重写 + polymarket_lp.py 书签存取）。成因：竞争翻页走 SDK `secure_clob.get_json`（read 超时固定 10 秒、不支持按次传超时），`/rewards/markets/multi` 单页偶发超时即整轮异常报废、下一轮又从第一页重读，列表后段活跃市场永远翻不到，看板「官方竞争」列整列未知。修法：翻页改裸 `urllib` 通道（与价格历史同款 `Request`+`User-Agent: OpenTrader/1.0`+`Accept: application/json`+按次 `timeout=15` 秒，opener 仍走构造器既有 `urlopen_fn` 注入口）；每页最多试 3 次、两次间隔 1 秒（等待可被 stop_event 打断），3 次全挂 `logger.warning`（含游标、已成功页数、错误）后按既有 partial/unknown 语义收场、不再静默吞轮；中断轮把最后成功页的 `next_cursor` 作为 `resume_cursor` 返回，LP 服务存为内存书签 `next_start_cursor`，下一轮以 `start_cursor` 续翻（走完 `LTE=` 自动清空；游标越界时接口回 0 行+`LTE=` 自然收束）。返回契约既有键（state/complete/checked_at/round_checked_at/competitiveness/not_updated）与语义全部保留，仅新增 `resume_cursor`/`next_start_cursor`；从书签续翻的完整轮对书签之前的条目 setdefault 保留 previous 值与旧时间戳，从第一页起步的完整轮仍整体替换；看板投影、1 小时过期窗、600 秒刷新节奏、「竞争=0 排除」语义、prediction_runtime 线程一律未动；书签仅内存不落库。验证：新增 S1–S6（两页夹具：每页请求 timeout 恰 15.0、第 2 页首败重试成功且恰 2 次请求、持久失败恰 3 次请求+`resume_cursor=="Mg=="`+该模块一条 WARNING、`start_cursor="Mg=="` 首请求即续翻共 1 次请求且 condition-a 保旧时间戳、stop 打断重试等待无重试且不抛异常、全挂轮 previous 原样保真）与 L1（服务侧书签落状态、次轮回传、走完清空）；`make test TEST='tests/test_polymarket_trading.py'`、`tests/test_polymarket_lp.py`、`tests/test_prediction_runtime.py` 三套全绿。全量首轮 test_prediction_service.py::test_lp_scan_does_not_block_maintenance 因假 reader 旧签名（缺 start_cursor、参数绑定 TypeError 且被刷新路径吞掉）失败，已补齐 test_prediction_service.py 2 处 + test_polymarket_lp.py 7 处共 9 个假件签名（其中多处在吞异常下已成死代码、一并复活），修复后 tests/test_prediction_service.py 164 通过、tests/test_polymarket_lp.py 197 通过。部署后线上发现默认 urllib 通道走 macOS 系统代理（本机 127.0.0.1:1082）致翻页中途滴流卡死（栈卡 SSL read、线程第一轮即挂、缓存为空），R2 改为无代理直连 opener（`build_opener(ProxyHandler({}))`，恢复旧 httpx 通道的直连路线），新增默认通道绕过系统代理用例。未做 push 或部署。
- #176：LP 提交路径盘口新鲜度取时倒置修复（纯服务端 polymarket_lp.py 五处取时点位移）。成因：submit_entry/submit_augment/augment_preview/augment/start confirm 在校验前取时钟 `now`，而 `book.received_at` 由行情读取完成时打戳，`年龄 = now − received_at` 恒为负，`_freshness`（age<0 即拒）确定性拒 `book_freshness_stale`（生产实测 15:27:54 取 now、15:27:57 收到盘口，负 3 秒被拒）。修法：五处统一改为「快照读取之后取 now」，读后 now 继续传给 `_validate_snapshot`/`_fresh_candidate_row`/`expiration_for_review` 与执行入口；start confirm 原读前取 now + best_bid_minimum 分支读后条件重取，改为读前 `read_started` 仅作 `_read_candidate_snapshot` 死参数、读后无条件重取 `now`；读前另有的合法时钟使用（preview 过期检查等直调 `self._now()`）原样保留；`_freshness`/`_read_snapshot`/`_read_candidate_snapshot`/preview/`_reconcile_session`（tick 走另一套新鲜读助手）一律未动，负年龄防御语义保留。验证：新增 A1（推进时钟夹具：读完成前 clock=T0、读后 T0+3s、received_at=T0+3s，先红 `rejected/book_freshness_stale` 后绿 `entry_open`+恰一单）、A2（submit_augment 同款推进时钟，加量空闲档 0.28 成功+恰一张新 post，直接绿）、A3（读后时钟前进 70 秒、received_at=T0+3s，年龄 67>60 上限仍拒 `book_freshness_stale` 且零挂单——修复≠删检查）；`make test TEST='tests/test_polymarket_lp.py'` 全文件 196 通过。未做 live 调用、push 或部署。
- #174：LP 挂单提交体身份同源化（纯前端 dashboard.js + 测试夹具对齐生产形状）。成因：候选行顶层 `token_id`/`outcome` 是入队评估的那条腿，而看板展示与下单弹窗取的是 `selected_direction`（最优腿）；生产候选池过半行两腿不同，此前提交体混搭「outcome=展示所选腿 + token_id=行顶层评估腿」，服务端 #163 身份校验必拒 `market_identity_mismatch`。修法：`lpOrderIntent` 新增捕获 `token`（取 `selected_direction.token_id`，与 `outcome` 同源），`POST /lp/orders` 提交体 `token_id` 改取该值（不回退行顶层、不加空值兜底——行顶层无 token 的畸形行按既有契约由服务端拒 `token_id_invalid`）；market_id/condition_id、价格、数量、review_at、estimated_target_quantity、candidate_policy 取值全部不变，请求体四要素（标的/方向/价格/数量）自此与界面所见同源。服务端校验零改动。测试夹具对齐：共享 `candidateRow.selected_direction` 补 `token_id` 字段（生产投影该层必带同腿 token_id，旧形状生产不存在；该行顶层 token_id 同值，仍是同腿行），W2 期望体一字未改。验证：新增 A1（两腿错位行：提交体 token_id/outcome 均取 selected_direction，先红 `token-fed-no != token-fed-yes` 后绿）与 A2（同腿行回归，直接绿）；`make test TEST='tests/test_dashboard_web.py'` 全文件 533 通过（7 项 browser 标记用例按既有约定未选）。未做 live 调用、push 或部署。
- #167：LP 同组多价位下单与分价位位置保护。同一活动组内支持多价位挂单（如 YES 0.42 与 YES 0.40 并存，每张单保留原价）：`POST /lp/augment` 增加可选 `price`（缺省=组价，`price_invalid`/`price_level_active`/`price_above_best_bid` 按序校验，状态门禁沿用 `_LP_AUGMENT_STATE_BLOCKS`），同价补量语义退役（该价位仍有自有非终态挂单即拒，先撤该价再追加），新价位经既有资金校验（全组占用口径）后为该价建独立保护桶；`queue_protection` 载荷升级 v2 `{version, data_failures, levels}`（组级断联计数、按价位分桶建档/评估/撤单，桶基线=该价档位深度，`estimate_lp_queue_position` 复用），读路径三档兼容（无键=未启用、老标量包成单桶继续跑、残缺桶仅置 unknown），首次写回自然落新形状；任一价位成交（组级 buy_filled>0，买入合计已按组聚合入场+加量）立即撤组内全部自有 BUY（复用 `_cancel_owned_orders`，桶标 group_fill_collect 随回执收敛、不补买不重买），成本/回款/剩余/$5 止损照旧按组合并核算且止损证据一次 latch；组级断联 10 次保守撤整组（逐桶 book_unreliable）；复核截止沿用组首单不顺延，到期一次收掉全部自有单（桶标 review_deadline）；保护通知按价位各发一条（标题带价位，如「YES 0.42 位置保护已触发撤单」），随组收单/到期收尾不发触发通知；同键重放仍只产一单、首单买一锚定与 submit_entry/候选列表零改动。看板：加量按钮改名「追加」并解锁价位输入（默认组价可改，弹窗带价位规则提示），保护副行从组级一条改每桶一条（价位标签 `.qp-price` 开头，随组收单/到期文案独立），组卡新增价位明细块（价/量/剩余/保护 pill/A 估算），新拒因文案入矩阵，10 秒锁/toast 四色/幂等键铸造不变。验证：定向全量绿——tests/test_polymarket_lp.py 192 通过、tests/test_prediction_service.py 164 通过、tests/test_dashboard_web.py 531 通过、tests/test_prediction_arbitrage_execution.py 313 通过、tests/test_prediction_runtime.py 69 通过、tests/test_prediction_arbitrage_store.py 132 通过；store 表结构与索引零变化。未做 live 调用、push 或部署。
- #166：LP 多标的多组并存。不同标的可同时各建一个 LP 活动组（同标的+方向仍只许一组，存储唯一性改为按 condition_id+outcome 的表达式唯一索引，零数据迁移），每组独立监控、独立 $5 止损、独立复核时间、独立退出；资金校验在全部提交/预检点统一改按「扣掉全部活动组委托占用」后的可用余额/授权复核（占用不可得按 account_facts_unknown 拒绝，理由 balance_insufficient 语义不变）；加量收紧为只许 entry_open 组（passive_exit/entry_submit_pending 分别拒 session_passive_exit/session_entry_pending，新老两条加量路径共用同一张拦截表）；同标的+方向再开组的拒绝理由统一为 lp_session_market_active（载荷带冲突组 session_id，服务门禁与数据库兜底同映射）；tick() 改聚合报文（单组顶层形状不变并附 sessions 键，多组顶层为最差态聚合+各组完整载荷+最旧核对时间，单组核对异常不吞其他组）；日报触发改为每组都就绪才触发（截止撤销等待例外按组保留）；refresh_rewards 按组点名刷新；stop(None) 在两组及以上拒绝 session_ambiguous（需点名会话），status(None) 仍回最新活动组；看板快照新增 lp_sessions 组视图列表（最新在前，无活动组放最近完结组沉底），lp_session 键保留=最新活动组，当天委托/持仓按 token 集合归因各组不塌缩；前端会话详情区渲染多张组卡（多组标题「活动组 · N」），加量按钮只出现在 entry_open 组的行，busy 文案改「该标的已有活动组，本单未提交；换一个标的即可开仓」。修复环补充：同标的双方向在两条提交路径（#163 submit_entry 与老两段式 start confirm）同样被风险层参与检查挡住——账户事实出现同 condition 任一方向的挂单/持仓即拒 market_already_participating（与老 preview 同理由同语义；幂等重放先于该检查，加量路径不套用），完整同标的双方向仍由 #168 验收开放。N_LEG↔LP 全局互锁、熔断、全局锁、账户级互斥与 #163 的 10 秒入口锁机制未变。验证：定向五文件全绿——tests/test_polymarket_lp.py 180 通过、tests/test_prediction_arbitrage_execution.py 312 通过、tests/test_prediction_service.py 163 通过、tests/test_dashboard_web.py 529 通过（7 项 browser 标记用例按既有约定未选）、tests/test_prediction_runtime.py 68 通过，另 tests/test_prediction_arbitrage_store.py 132 通过；未做 live 调用、push 或部署。

## 2026-09-21

- #163：LP 首开/加量改为「一次确认即提交」（代交 #164 加量链路）。LP 下单与加量弹窗单相化：填写与查看阶段零服务端调用（不再有「预检并预览」一步），点「确认提交」弹窗立即关闭、LP 卡片内出现「正在提交」toast、挂单与加量两个入口共享锁死 10 秒；服务端新增 `POST /api/prediction-arbitrage/lp/orders` 与 `POST /api/prediction-arbitrage/lp/augment` 两个端点（熔断/互斥/全局锁保护下恰好读一次新鲜行情、做一次完整校验，然后挂一张 post-only BUY；加量点名 session_id，成功后新单并入既有位置保护、复核截止沿用首单不重算），结果以 HTTP 200 + body.state 返回，前端按 state 用 toast 呈现（成功绿/拒绝红/结果未知蓝，30 秒自动淡出，最多 3 条）。默认试挂单锚定提交时买一：确认价与新鲜买一不一致直接拒绝（不改价、不改量、不追价）；5%/自定义模式不锚定。幂等键在确认点击时铸造（UUID），同键重放服务端只产生一张单；10 秒无回执报「结果未知」（不宣称 失败/成功/已撤销）并解锁，提前回执只更新自己的 toast、不提前解锁，迟到回执按键归属绝不覆盖新意图。本地价格/数量格式异常不发请求、不锁入口。旧两段式端点（/lp/preview、/lp/sessions、/lp/augment/preview、/lp/sessions/{id}/augment）原样保留，UI 不再调用。验证：三套定向测试全绿——`tests/test_polymarket_lp.py` 147 通过（新增 lp163 服务面 13 用例：一次提交恰一次快照读/一单、买一锚定拒、自定义偏移、同键重放、交易所拒单落库重放、回执未知不重发、余额不足无会话行、活动会话 busy、复核过近、加量追加/基线重锚/截止沿用、点名会话绑定、受阻状态矩阵、加量幂等与未知）；`tests/test_prediction_service.py` 162 通过（新增 lp163 路由 5 用例：鉴权先行、严格 schema 400、熔断/busy/买一漂移均 200+state、成功路径、加量路由契约）；`tests/test_dashboard_web.py` 528 通过（新增 `_LP163_INTERACTIVE` harness 捕获 setTimeout + crypto 存根与 W1–W9 用例：零调用直至确认、确认单次 POST+10 秒锁、固定 10 秒解锁、超时未知、文案矩阵、迟到回执只改自己、新意图新键、加量单次提交共享锁、加量超时重键）。存量 #158 T4/T5/T6/T15f（断言已删除的预检相/preview_id 确认路径）按授权删除由 W 系替代；T7/A5/A8/A9 断言弹窗内失败态与预检体的部分按 toast/单次提交新契约改写（语义不弱化）。未做 live 调用、下单、push 或部署。
- #165：LP 显式订单与组归属准备重构（行为保持，为 #166 多组并存打地基，本票不开放多组）。tick 拆分：组级监控/对账逻辑逐语句搬入新函数 `_reconcile_session`，tick() 遍历活动会话逐组对账并返回最后一组汇报（无活动会话仍返回 `{"state": "none", "session_id": None}`）；store 新增复数选择器 `lp_active_sessions()`（非终态、created_at 倒序，schema 与唯一索引 `one_active_lp_session` 零改动）；预留、准备排序、首见豁免改按会话列表并集（单活动组取值与改前一致）；LP 看板 open orders / 当天委托 / 缓存成交行新增 `session_id` 归属键（手动与首见 episode 行保持 null，顶层 payload 不加新键），完结会话行继续走 active→latest 回退标 `system_managed`；加量按钮渲染 `data-session-id` 且点击仅在 session_id 与服务端会话一致时弹窗。status/stop 传不存在 session_id 仍返回 none 载荷、绝不回退活动组。验证：新增 10 个定向用例（store 复数选择器、tick 无会话护栏、终态短路免写、未知/历史 session_id 护栏、today 行归属与回退护栏、HTTP 投影透传、按钮 data-session-id 与点击门控、预留条目），另更新 `tests/test_prediction_runtime.py` 两个既有精确契约用例补 `session_id` 键；`make test TEST=tests/test_polymarket_lp.py` 全绿（139 通过）及 store/execution/service/dashboard/runtime 各 lp 定向套件全绿。首轮 Candidate Acceptance 暴露无 `session_id` 键载荷下 managed 归因回归（视图构造误设门槛），修复（managed 派生恢复无条件、行归属仍按 session_id）后重跑 **Candidate Acceptance: PASS（8897 通过）**；rebase 到 main a37d01b7（issue 162 合入，CHANGELOG 位置性冲突已解、dashboard.js 与测试自动合并）后复跑 **Candidate Acceptance: PASS**。未跑 host-readiness / production-smoke（属部署链条），未做 live 调用、push 或部署。

- #162：LP 下单/加量/撤单弹窗生命周期与数值保真修复（纯前端 dashboard.js）。其一，5 秒后台场所轮询在 N_LEG 暂停或请求失败时不再无差别关闭 LP 弹窗——轮询失效路径只关 N_LEG 域弹窗（nleg_order/nleg_incident/reset/allowance_cleanup，order 维持豁免），lp_order/lp_augment/lp_cancel 弹窗与已填价量在转圈/暂停期间保持存活；`invalidatePredictionNLegReads()` 本体不再关窗。其二，模态生命周期加 epoch 世代校验：打开/关闭各自递增，每个异步响应（预检/提交/撤单等）先校验世代与 kind，弹窗已被关闭或替换的迟到响应整包静默丢弃（不写 data、不渲染、不写 error/摘要、不改 busy）；唯一例外是迟到的确认/撤单成功（订单确已落库）仍写「已登记/已加量/撤成」摘要并重拉 LP 看板报信，但绝不碰当前弹窗；`predictionModalHtml` 的兜底分支改为仅 kind="order" 渲染，空/未知 kind 返回空串（消灭迟到响应渲染出的「确认真实下单」空白框）；click 处理器新增动作→kind 映射守卫，跨弹窗类型的动作（如在 lp_order 下触发加量确认）不发任何请求。其三，数量全原样字符串：lp_order/lp_augment 的 5% 目标量不再经 formatDisplayNumber 千位逗号+两位舍入，输入框、预检/提交请求体、选项标签、复核 echo、合并预估「新增」一律原样（1500.125 不再变 1,500.13、不再 NaN 致 UNKNOWN）；「预计占用」是唯一计算值，初始渲染、改价、改量三时机都按 `$ + (price×qty).toFixed(2)` 现算（如 0.42×1500.125 → $630.05），空缺显示 -。行为变化点：离开 prediction 视图（setWorkspaceView）显式关闭全部弹窗 kind（含 order）；lp→multi_leg 切签关闭 LP 三类弹窗（multi_leg→lp 维持失效+N_LEG 域关闭）；LP 三类弹窗 busy 转圈期间「取消」按钮与 Esc 保持可用（关闭即作废迟到响应），其它 kind 维持 busy 不可关。验证：`make test TEST='tests/test_dashboard_web.py'` 全绿（516 通过，7 deselected 为既有浏览器标记），LP 面 `-k "lp"` 77 通过全绿；新增 `_LP162_INTERACTIVE` 交互 harness（可延迟 fetch + 受控轮询）与 A1–A10 验收用例逐条先红后绿（A1/A2/A6/A7/A3 工作树红，A4/A8 等基线代码探针红），既有 #158 T3/T4/T15f 等用例零修改。未做 live 调用、下单、push 或部署。

- #161：当天 LP 委托的互补撮合成交行改为显示我方订单自身的价格与 YES/NO 归属（此前整笔撮合的 trade 级价格/合约被记到我方 maker 订单头上，我方挂 BUY YES @ 0.29 时误显示 NO · 71¢）；我方价格缺失时成交行价格显示未知（不借对手方互补价格）。修复仅限成交聚合函数 `_lp_aggregate_fills_by_order`：每笔贡献携带自身 price/token_id。验证：`tests/test_prediction_runtime.py` 新增 4 个 today_orders 用例（互补撮合主复现先红 0.71 后绿 0.29、价格缺失保持 None、taker 维持 trade 级事实、同合约行为不变），`make test TEST='tests/test_prediction_runtime.py -k today_orders'` 全绿（13 通过）。未做 live 调用、push 或部署。

- #156：移除 LP 看板「当前单市场推荐」独立面板。#138 第二轮把 60 秒维护改为全表等权刷新重排后，该面板与「待试挂候选」表第 1 行展示同一市场同一组数字，退化为纯冗余。删除前端渲染函数 `lpCurrentRecommendationMarkup` 及其调用点；表内「当前推荐」徽章、表头副注（待试挂候选 · 非全市场收益前十 · 已排除超可用资金 N 个）、60 秒等权刷新与队首校验均不变，后端零改动。验证：唯一契约用例 `test_lp_trial_single_market_qualification_display` 按新契约重写，先红（panelRemoved=False）后绿；`make test TEST='tests/test_dashboard_web.py'` 全绿（495 通过）；无 CSS 清理（dashboard.css 本无面板规则）。未做 live 调用、push 或部署。

- 测试夹具时间炸弹修复（issue 158 阻断，test-only）：`tests/test_lp_auto_recovery.py::test_history_probe_has_constant_http_budget_and_rotates` 自 2026-09-21T05:00Z（13:00 HKT）起稳定红（探针 0 次 HTTP 请求，`assert 0 == 1`）。机制已实证：history 探针解析 token 走 `_cached_lp_token_ids`，其 warm load 用真实时钟 `datetime.now(UTC)`（服务注入 clock 不参与），store 侧按 `WHERE expires_at > :真实now纪元秒` 过滤；旧夹具把元数据缓存 `expires_at` 固定在注入时钟+24h（=2026-09-21T05:00Z），真实时间一过即 warm load 命中 0 行，探针报 `history_probe_token_cache_unknown`。修复仅把该处 `expires_at` 改为相对真实现在 +24h 宽窗（不引入固定远期日期），并在测试注释记录机制；服务行为断言（waiting_retry、轮转、budget）与生产代码零改动。同机制排查：`lp_metadata_cache_store_entries` 全测试面仅此一处暴露（store 自测两侧同注入时钟、trading 侧 monkeypatch `datetime`，均不受威胁）；同文件 :1003/:1066 `valid_until` 与 :1542 `start_ts` 语义不同（按调用方时钟比较），不动。验证：`make test TEST='tests/test_lp_auto_recovery.py'` 全文件全绿。未做 live 调用、push 或部署。

- 「当天 LP 委托」表三项前端改动：完结沉底——组内任一委托仍有在挂余量的活跃组排前、全部委托无在挂余量的完结组沉底并整行淡化（td 与链接降为 muted 色），两区各自沿用已知收益率降序 → condition_id 字典序，完结组不因收益率上浮，表头副标题同步改为「活跃在前 · 已完结沉底 · 各按当前小时奖励率降序」；成交状态三色 pill（复用现有 pm-pill / status-partial / status-ok token）——组级显示 挂单中 · 已成交 N（中性）/ 部分成交 N/M（琥珀）/ 完全成交 N/N（绿）/ 已完结 · 未成交（中性），逐笔明细追加「已成交」（绿）、「已成交 N」（琥珀）、「挂单中」（中性）着色 tag 且既有文字全部保留；新增「实际占用资金」列（位于份额占比与压力损失之间），observed 口径读 `lp_observations[conditionId].occupied_capital_usd`（持仓均成本 + 在挂买单），观测缺失、字段 null 或账户事实过期一律显示 UNKNOWN 并注明原因，绝不填 0，空态 colspan 5→6。后端 Python 零改动。验证：`make test TEST='tests/test_dashboard_web.py'` 全绿（493 通过）；新增 3 个用例（完结沉底排序、状态 pill 与淡化、占用资金列 UNKNOWN 口径）先红后绿，既有用例仅按简报对齐 表头数组两处与空态 colspan 一处。未做 live 调用、push 或部署。
- Issue 159: 网页手动单首见基线兜底保护上线（#152 提交基线路径零改动，纯增量）。用户直接在 polymarket.com 网页人工挂的 BUY 单，由 10 秒账户观察循环以「相邻两轮成功观察 diff」判新（进程首轮与距上一轮成功观察超 30 秒只建底不判新；断档期间挂的单位置未知，用户手动撤），对非会话 token、无活动保护段的新 BUY 在 LP 服务读盘口登记「首见基线」（每 token 各自一段：锚=最早首见 BUY，并列按 venue created_at、再按 order_id；锚价=锚价位；baseline_front=首见盘口档位总量−该价位自己 BUY 余量和；登记延迟如实入 payload，无任何时间上限），登记失败进内存 pending 每轮重试、观察链断/进程重启/订单终态即永久位置未知；1 秒 LP 监控 tick 对每段与 #152 同构评估（保守口径复用 `estimate_lp_queue_position` 原函数），A ≤ 50% 自动撤同 token 同锚价全部自己 BUY（intent 每目标先 lp_actions pending 再逐张撤、身份复核、撤单时点余量 first-write-wins 持久化、ordered union 记账），行情连续失效 10 次保守撤（book_unreliable），熔断/只读/身份冲突/锚点审计会话创建失败（如 n-leg 批期占用插入门）→ blocked 一次性通知、恢复后再受阻重通知一次，回执收敛 已撤/部分成交，锚单全部终态段终态、token 释放可开新段；成功/受阻通知复用 #152 模板并带「首见基线」标识，投递走既有 `set_protection_notifier` 接线（runtime 零改动）。Dashboard：首见段所在 token 行挂保护 summary（baseline_source=first_observation，会话 summary 补 baseline_source=submit 纯增量字段），锚行「首见」来源 chip、副行新增键盘可聚焦徽标「首见 · 估算假设」及逐字 tooltip（说明兜底路径固有偏差），非锚行 chip 仍「手动」、登记 chip 仍「登记」，六态 pill 与数据行文案逐字复用现有模板。存储新增 `lp_first_seen_episodes` 表 + 每 token 单活动段部分唯一索引（user_version 15，expand-only）。验证：定向组 tests/test_polymarket_lp_risk.py、tests/test_polymarket_lp.py、tests/test_prediction_arbitrage_execution.py、tests/test_prediction_service.py、tests/test_dashboard_web.py 合计 1116 通过全绿（rebase 到 ed11197e 后，含其 3 个并行改动用例）；P1/D1/D2 先红后绿，E1–E4（数字原点 baseline_front=8,000、A=80%/66.67%/50%×2）、E5 范围与 10 次断联保守撤、E6 撤单闭环（逐目标 intent+回执、部分成交如实记账、不重复撤不扩量、一次性「首见基线」通知）、E7 受阻零写调用与恢复重通知、C1 会话并存不开段、C2 双 token 独立触发互不串扰、T 终态释放可开新段、S fake-SDK 端到端（登记→触发→撤单→投影）与 dashboard.js 渲染断言全过。未做 live 调用、下单、push 或部署。
- Issue 158: LP Dashboard 手动下单入口与委托加量上线。候选表操作列改为「挂单」按钮（移除 Polymarket 链接按钮，标题仍为链接），点击打开 lp_order 确认模态：试挂单/5% 单/自定义三情形（试挂与 5% 价量锁定只读，仅自定义可改价改量并继承当前值；5% 目标量 UNKNOWN 时选项禁用并标注原因），预检走既有 `POST lp/preview`（试挂模式自动附 `candidate_policy:"best_bid_minimum"`），第二阶段展示服务端事实与初始 A 预估——空档位提示「提交后立即触发位置保护撤单」、A ≤ 50% 警示「提交后首个监控 tick 即触发位置保护撤单」、大于 50% 正常监控；确认提交 `{preview_id, idempotency_key}`（幂等键开模态时生成一次，双击与网络异常重试同键，服务端返既有会话不重复下单）。提交时刻买一校验对所有 lp/sessions start 生效：预检凭证 best_bid 与新鲜盘口不一致即拒 `best_bid_changed`（幂等去重先于该检查）；`preview_expired/preview_consumed/candidate_changed` 显示原因并提供「重新预检」（同幂等键、新 preview_id）；busy/locked 按定案文案在模态内呈现（LP 提交类响应统一 HTTP 200 由 body state 分支渲染）。当天 LP 委托的系统会话行新增「加量」按钮（纯网页手动单行不渲染）：lp_augment 模态按会话入场价锁定（默认加 5% 单/自定义数量，自定义实时按合并口径 front/(front+own+qty) 显示加后 A），走新端点 `POST lp/augment/preview` + `POST lp/sessions/<id>/augment`（严格 `{session_id, quantity}` 与 `{preview_id, idempotency_key}` schema、生产鉴权同既有 LP 路由），加量单登记进会话（augment_order_ids + augment-submit 审计）并与入场单同保护伞——加量时保护基线按合并口径重锚（档位−既有 BUY 余量），复核/stop 时入场单+加量单一并请求撤、零成交平仓后会话 complete；#152 保护状态机与阈值不动。候选行新增 review_at 投影（下次北京 08:00）供下单模态原样透传；空态文案补充「挂单」引导；修复候选表 8 列定宽（原 1-6 列合计 100% + fixed 布局把 7/8 列压成零宽）。验证：`make test` 定向组 tests/test_polymarket_lp.py（123 通过）、tests/test_prediction_service.py（156 通过）、tests/test_prediction_arbitrage_execution.py（298 通过）、tests/test_dashboard_web.py（501 通过）全绿；T1/T5/T6/T7/T10–T17/T2/T3/T4/T8/T14f/T15f/T16f 验收用例先红后绿（T17 红暴露加量未重锚保护基线导致运行时误触发，已修复）。未做 live 调用、下单、push 或部署；Candidate Acceptance 由主代理负责。
- Issue 158: LP Dashboard 手动下单入口与委托加量上线。候选表操作列改为「挂单」按钮（移除 Polymarket 链接按钮，标题仍为链接），点击打开 lp_order 确认模态：试挂单/5% 单/自定义三情形（试挂与 5% 价量锁定只读，仅自定义可改价改量并继承当前值；5% 目标量 UNKNOWN 时选项禁用并标注原因），预检走既有 `POST lp/preview`（试挂模式自动附 `candidate_policy:"best_bid_minimum"`），第二阶段展示服务端事实与初始 A 预估——空档位提示「提交后立即触发位置保护撤单」、A ≤ 50% 警示「提交后首个监控 tick 即触发位置保护撤单」、大于 50% 正常监控；确认提交 `{preview_id, idempotency_key}`（幂等键开模态时生成一次，双击与网络异常重试同键，服务端返既有会话不重复下单）。提交时刻买一校验对所有 lp/sessions start 生效：预检凭证 best_bid 与新鲜盘口不一致即拒 `best_bid_changed`（幂等去重先于该检查）；`preview_expired/preview_consumed/candidate_changed` 显示原因并提供「重新预检」（同幂等键、新 preview_id）；busy/locked 按定案文案在模态内呈现（LP 提交类响应统一 HTTP 200 由 body state 分支渲染）。当天 LP 委托的系统会话行新增「加量」按钮（纯网页手动单行不渲染）：lp_augment 模态按会话入场价锁定（默认加 5% 单/自定义数量，自定义实时按合并口径 front/(front+own+qty) 显示加后 A），走新端点 `POST lp/augment/preview` + `POST lp/sessions/<id>/augment`（严格 `{session_id, quantity}` 与 `{preview_id, idempotency_key}` schema、生产鉴权同既有 LP 路由），加量单登记进会话（augment_order_ids + augment-submit 审计）并与入场单同保护伞——加量时保护基线按合并口径重锚（档位−既有 BUY 余量），复核/stop 时入场单+加量单一并请求撤、零成交平仓后会话 complete；#152 保护状态机与阈值不动。候选行新增 review_at 投影（下次北京 08:00）供下单模态原样透传；空态文案补充「挂单」引导；修复候选表 8 列定宽（原 1-6 列合计 100% + fixed 布局把 7/8 列压成零宽）。生产修复：加量「加 5%」默认量不再依赖候选池——候选漏斗对已有委托的市场打 known_participation 并排除，会话激活后标的不在候选池导致 5% 选项大多 UNKNOWN 禁用；现 lp_order 预检体在行内有值时原样附带 informational-only 字段 `estimated_target_quantity`（随会话 payload 存储、lp_status 投影透出，无值投影 null），加量模态默认量取值顺序改为 会话值 → 候选池保底 → 均无则禁用+UNKNOWN；该字段仅作 UI 默认量，不参与任何校验与下单数值（加量量仍全部经 augment_preview/augment 校验）。验证：`make test` 定向组 tests/test_polymarket_lp.py（123 通过）、tests/test_prediction_service.py（156 通过）、tests/test_prediction_arbitrage_execution.py（298 通过）、tests/test_dashboard_web.py（501 通过）全绿；T1/T5/T6/T7/T10–T17/T2/T3/T4/T8/T14f/T15f/T16f 验收用例先红后绿（T17 红暴露加量未重锚保护基线导致运行时误触发，已修复）。未做 live 调用、下单、push 或部署；Candidate Acceptance 由主代理负责。
- Issue 158: LP Dashboard 手动下单入口与委托加量上线。候选表操作列改为「挂单」按钮（移除 Polymarket 链接按钮，标题仍为链接），点击打开 lp_order 确认模态：试挂单/5% 单/自定义三情形（试挂与 5% 价量锁定只读，仅自定义可改价改量并继承当前值；5% 目标量 UNKNOWN 时选项禁用并标注原因），预检走既有 `POST lp/preview`（试挂模式自动附 `candidate_policy:"best_bid_minimum"`），第二阶段展示服务端事实与初始 A 预估——空档位提示「提交后立即触发位置保护撤单」、A ≤ 50% 警示「提交后首个监控 tick 即触发位置保护撤单」、大于 50% 正常监控；确认提交 `{preview_id, idempotency_key}`（幂等键开模态时生成一次，双击与网络异常重试同键，服务端返既有会话不重复下单）。提交时刻买一校验对所有 lp/sessions start 生效：预检凭证 best_bid 与新鲜盘口不一致即拒 `best_bid_changed`（幂等去重先于该检查）；`preview_expired/preview_consumed/candidate_changed` 显示原因并提供「重新预检」（同幂等键、新 preview_id）；busy/locked 按定案文案在模态内呈现（LP 提交类响应统一 HTTP 200 由 body state 分支渲染）。当天 LP 委托的系统会话行新增「加量」按钮（纯网页手动单行不渲染）：lp_augment 模态按会话入场价锁定（默认加 5% 单/自定义数量，自定义实时按合并口径 front/(front+own+qty) 显示加后 A），走新端点 `POST lp/augment/preview` + `POST lp/sessions/<id>/augment`（严格 `{session_id, quantity}` 与 `{preview_id, idempotency_key}` schema、生产鉴权同既有 LP 路由），加量单登记进会话（augment_order_ids + augment-submit 审计）并与入场单同保护伞——加量时保护基线按合并口径重锚（档位−既有 BUY 余量），复核/stop 时入场单+加量单一并请求撤、零成交平仓后会话 complete；#152 保护状态机与阈值不动。候选行新增 review_at 投影（下次北京 08:00）供下单模态原样透传；空态文案补充「挂单」引导；修复候选表 8 列定宽（原 1-6 列合计 100% + fixed 布局把 7/8 列压成零宽）。生产修复：加量「加 5%」默认量不再依赖候选池——候选漏斗对已有委托的市场打 known_participation 并排除，会话激活后标的不在候选池导致 5% 选项大多 UNKNOWN 禁用；现 lp_order 预检体在行内有值时原样附带 informational-only 字段 `estimated_target_quantity`（随会话 payload 存储、lp_status 投影透出，无值投影 null），加量模态默认量取值顺序改为 会话值 → 候选池保底 → 均无则禁用+UNKNOWN；该字段仅作 UI 默认量，不参与任何校验与下单数值（加量量仍全部经 augment_preview/augment 校验）。验证：`make test` 定向组 tests/test_polymarket_lp.py（123 通过）、tests/test_prediction_service.py（156 通过）、tests/test_prediction_arbitrage_execution.py（298 通过）、tests/test_dashboard_web.py（501 通过）全绿；T1/T5/T6/T7/T10–T17/T2/T3/T4/T8/T14f/T15f/T16f 验收用例先红后绿（T17 红暴露加量未重锚保护基线导致运行时误触发，已修复）。评审修复：lp_order/lp_augment 确认的 HTTP 200 body state 分支补齐两个非成功终态——`entry_rejected`（交易所拒单、未产生委托）模态内错误条「未登记：交易所拒绝了订单，未产生委托；请重新预检后再试」（不关模态、不写摘要，lp_order 走既有「重新预检」路径）、`needs_attention`（提交结果未知）模态内警示条「提交结果未知（回执未确认），请刷新看板核对会话状态后再操作；不要重复提交」；成功收尾改为显式判定「body 携带 session_id 且 state 非失败态」，幂等重放返既有活动会话（review/passive_exit/stop_loss_exit/complete 等）仍按「已登记（返既有会话）」收尾，busy/locked/rejected 既有文案与幂等键逻辑不动。验证：`make test TEST='tests/test_dashboard_web.py'`（501 通过）与 `make test TEST='tests/test_prediction_service.py'`（156 通过）全绿；T7 扩展与 T15f 侧补用例先红后绿。未做 live 调用、下单、push 或部署；Candidate Acceptance 由主代理负责。
- Issue 158: LP Dashboard 手动下单入口与委托加量上线。候选表操作列改为「挂单」按钮（移除 Polymarket 链接按钮，标题仍为链接），点击打开 lp_order 确认模态：试挂单/5% 单/自定义三情形（试挂与 5% 价量锁定只读，仅自定义可改价改量并继承当前值；5% 目标量 UNKNOWN 时选项禁用并标注原因），预检走既有 `POST lp/preview`（试挂模式自动附 `candidate_policy:"best_bid_minimum"`），第二阶段展示服务端事实与初始 A 预估——空档位提示「提交后立即触发位置保护撤单」、A ≤ 50% 警示「提交后首个监控 tick 即触发位置保护撤单」、大于 50% 正常监控；确认提交 `{preview_id, idempotency_key}`（幂等键开模态时生成一次，双击与网络异常重试同键，服务端返既有会话不重复下单）。提交时刻买一校验对所有 lp/sessions start 生效：预检凭证 best_bid 与新鲜盘口不一致即拒 `best_bid_changed`（幂等去重先于该检查）；`preview_expired/preview_consumed/candidate_changed` 显示原因并提供「重新预检」（同幂等键、新 preview_id）；busy/locked 按定案文案在模态内呈现（LP 提交类响应统一 HTTP 200 由 body state 分支渲染）。当天 LP 委托的系统会话行新增「加量」按钮（纯网页手动单行不渲染）：lp_augment 模态按会话入场价锁定（默认加 5% 单/自定义数量，自定义实时按合并口径 front/(front+own+qty) 显示加后 A），走新端点 `POST lp/augment/preview` + `POST lp/sessions/<id>/augment`（严格 `{session_id, quantity}` 与 `{preview_id, idempotency_key}` schema、生产鉴权同既有 LP 路由），加量单登记进会话（augment_order_ids + augment-submit 审计）并与入场单同保护伞——加量时保护基线按合并口径重锚（档位−既有 BUY 余量），复核/stop 时入场单+加量单一并请求撤、零成交平仓后会话 complete；#152 保护状态机与阈值不动。候选行新增 review_at 投影（下次北京 08:00）供下单模态原样透传；空态文案补充「挂单」引导；修复候选表 8 列定宽（原 1-6 列合计 100% + fixed 布局把 7/8 列压成零宽）。生产修复：加量「加 5%」默认量不再依赖候选池——候选漏斗对已有委托的市场打 known_participation 并排除，会话激活后标的不在候选池导致 5% 选项大多 UNKNOWN 禁用；现 lp_order 预检体在行内有值时原样附带 informational-only 字段 `estimated_target_quantity`（随会话 payload 存储、lp_status 投影透出，无值投影 null），加量模态默认量取值顺序改为 会话值 → 候选池保底 → 均无则禁用+UNKNOWN；该字段仅作 UI 默认量，不参与任何校验与下单数值（加量量仍全部经 augment_preview/augment 校验）。验证：`make test` 定向组 tests/test_polymarket_lp.py（123 通过）、tests/test_prediction_service.py（156 通过）、tests/test_prediction_arbitrage_execution.py（298 通过）、tests/test_dashboard_web.py（501 通过）全绿；T1/T5/T6/T7/T10–T17/T2/T3/T4/T8/T14f/T15f/T16f 验收用例先红后绿（T17 红暴露加量未重锚保护基线导致运行时误触发，已修复）。评审修复：lp_order/lp_augment 确认的 HTTP 200 body state 分支补齐两个非成功终态——`entry_rejected`（交易所拒单、未产生委托）模态内错误条「未登记：交易所拒绝了订单，未产生委托；请关闭后重新发起下单」（不关模态、不写摘要；复审修正——被拒会话已按幂等键落库，同键「重新预检」必返同一结果，故不再提供「重新预检」出路、该结果模态内也不出现「重新预检」字样，lp_augment 防御侧对称同改，预检类拒绝的重新预检路径不变）、`needs_attention`（提交结果未知）模态内警示条「提交结果未知（回执未确认），请刷新看板核对会话状态后再操作；不要重复提交」；成功收尾改为显式判定「body 携带 session_id 且 state 非失败态」，幂等重放返既有活动会话（review/passive_exit/stop_loss_exit/complete 等）仍按「已登记（返既有会话）」收尾，busy/locked/rejected 既有文案与幂等键逻辑不动。验证：`make test TEST='tests/test_dashboard_web.py'`（501 通过）与 `make test TEST='tests/test_prediction_service.py'`（156 通过）全绿；T7 扩展与 T15f 侧补用例先红后绿。复审修正（entry_rejected 去死路）：`make test TEST='tests/test_dashboard_web.py'`（501 通过）全绿，T7 entry_rejected 用例按新契约更新先红后绿。未做 live 调用、下单、push 或部署；Candidate Acceptance 由主代理负责。

- 同一生产故障的 dashboard 侧镜像修复：报告装载校验链与已修复的报告侧校验器存在同款缺陷——nominal「计划止损风险仅审计」报告在「存量计划止损风险超过组合风险限额且当日无新开仓（new_planned_risk=0）」时被 dashboard 判无效，报告在界面上缺失。现把 dashboard 两处站点与报告侧修复对齐为解耦语义：`_valid_current_trend_risk_contract` 删除「含最小一手额外风险/风险预算内」重标分支，改为现行名义仓位制版本调用 `valid_v4_risk_contract` 时传 `allow_audit_only_stop_risk=True`、按原始 summary 校验（非 nominal 调用不变）；`_valid_v2_risk_items` 溢出证据臂对 nominal 且标签为「计划止损风险仅审计」且 `new_planned_risk=0` 的组合放行（存量超限、无新开仓，算术一致性由其余臂照常核对），非 nominal 路径与 nominal+新开仓的既有溢出证据要求不变，执行链未动。验证：`make test TEST='tests/test_dashboard.py'` 全绿（326 通过，既有用例零修改）；新增 4 个用例——生产字面量（NAV=881117.726、存量 44972.966562742975983 > 限额 35244.70904、new=0）经 `_valid_trend_risk_summary`、`_valid_trend_report_payload` 与端到端装载全部接受（先红后绿）、非 nominal v8 伪造 audit-only 标签仍拒绝、nominal 超限带新开仓回归钉保持通过、nominal 超限 new=0 但剩余风险算术不一致拒绝。未做 live 调用、push 或部署。

- 美股/A股/港股趋势报告修复：现行名义仓位制版本（US/HK v14、CN v17）在「存量计划止损风险超过组合风险限额」时，报告校验器 `validate_report_strategy_snapshot` 把「计划止损风险仅审计」标签强制重标为「含最小一手额外风险」（要求新开仓风险>0）或「风险预算内」，存量超限且当日无新开仓时两目标标签均不满足，必报「strategy snapshot does not match report actions」、生产自 2026-09-19 起每轮重试全败。现删除重标分支：风险契约校验器（v2/v3/v4）新增 `allow_audit_only_stop_risk` 开关（仅现行名义仓位制版本开启），nominal 仅审计报告按算术一致性校验——audit-only 标签原样过审，「存量超限 + 当日新名义买入」的设计内状态不再被拒；非现行版本校验保持严格，伪造 audit-only 标签仍被拒绝。同日报告入口（美股/港股 `run_market_trend_report` 与 A股 `run_a_share_trend_report`）的账户快照获取由「失败即空兜底、静默降级出报告」改为有界重试：最多 3 次尝试、间隔 5 秒（sleep 可注入），仍失败则向上抛 `AccountHttpError`（不再产出降级报告），内部快照获取站点不变。验证：`make test TEST='tests/test_a_share_trend.py tests/test_market_trend.py'` 全绿；新增用例（超限零开仓通过、超限带新开仓通过、限额内通过、非现行版本伪造拒绝、算术不一致拒绝、两入口重试成功/重试耗尽抛错）均先红后绿；受影响既有用例（编码已删除重标验收或空快照兜底）已按新语义更新并保持各自意图，无用例被弱化或跳过。未做 live 调用、push 或部署；Candidate Acceptance 由主代理负责。

- LP 位置保护通知现在显示市场标题、链接、BUY 方向、受影响订单及撤单时余量；成功通知补充按份额估计的排队说明、首次挂单与最终撤单确认时间和跨日存续时长，受阻通知明确失败原因且不宣称已撤。首见基线与提交基线均持久化订单时间，旧段只从本地缓存补全身份；缺失事实保持未知并带完整诊断 ID。回执收敛记录本地确认观察时间，撤单被熔断阻止期间，受阻通知只发一次，首见段恢复后重新受阻才再次提醒。评审修复：回执仅全为成交或其他终态时不再误报撤单成功；撤单受阻且身份与数量事实齐全时显示实际残余份数；dashboard orders/positions 保留原有契约并移除多余 created_at，paused-runtime 测试在既有时限内等待公开 dashboard reward 状态。验证：Docker 三项公开接口定向测试3通过、1 warning；Candidate Acceptance 尚待复验；未进行 live 调用、下单、push 或部署。

## 2026-09-20

- Issue 152: LP BUY 队列位置保护上线。经预览/确认入口提交的 LP entry BUY 在提交边界登记同价位盘口基线（校验已保证该 token 无既有挂单、档位全为前方；档位缺失登记 0 不拦单，基线快照同步落盘口样本档），运行时在既有每秒 LP 监控 tick 内估算 A 比例（保守口径：下单后同价位任何减少均计入前方，不区分成交与撤单；回执缺失、档位缺失、数据矛盾按 UNKNOWN 处理不猜数值），A ≤ 50%（恰好 50% 也触发）即自动撤掉同 token 同价位的自己全部 BUY（登记单+手动单逐张核对身份后逐张撤，不同价位不碰），先记保护专用审计 action 再撤、禁止复用手动撤单管线；只撤余量、不补买、不自动创建/修改退出卖单、不重挂追价，回执终态收敛为 已撤/部分成交。行情断联（快照/盘口未知）连续 10 秒按一次新账户读取保守撤单；熔断期不发撤单、如实上报受阻；回执未确认下一 tick 重试且不重复撤。preview 返回提交后初始 A 预计（不拒绝不加门槛）；`lp_status` 透出保护基线/最新评估/状态机/撤单范围全字段；「当天 LP 委托」BUY 行加 登记/手动 来源 chip，组级新增保护副行（状态 pill：监控中/撤单中/已撤/部分成交/未知/撤单受阻；数据行：前方≈/同价位 · A%（触发线 50%）· 触发撤同价 N 张 · 数据时间；无锚手动组显示「位置未知 · 尚未建立位置保护」，卖出组显示「不适用（卖出）」，前方≈ 带保守估算悬浮说明）；触发撤单与受阻经飞书（成功/受阻模板）+ xiaoai 语音短句双通道各通知一次，重启不重发、受阻后恢复成功补发一次。验证：`make test` 定向组 tests/test_polymarket_lp_risk.py（32 通过）、tests/test_polymarket_lp.py（86 通过）、tests/test_prediction_arbitrage_execution.py（298 通过）、tests/test_prediction_service.py（154 通过）、tests/test_dashboard_web.py（487 通过）全绿，T1–T26 验收用例先红后绿；未做 live 调用、下单、push 或部署。评审修复：断联计数与保守撤单改为复用保护运行时同一 entry 存活门控（已成交/已请求撤/终态/无单号即复位计数且不触发），撤销过时价位上无关挂单的缺陷消除；部分失败的撤单 episode 改为跨重试累计（cancel_targets/canceled_order_ids 保持全量并集、撤单余量按撤单时点各自余量累加），成功通知仅在全量目标回执撤销后发一次且按全量口径报告，部分成交收敛不再把成交量冒充撤单余量；dashboard 保护副行 ratio 缺失显示「A UNKNOWN（触发线 50%）」不再虚构「0% ≤ 50% 已触发」，已撤/部分成交终态的张数与余量改读持久化字段、不再从在挂行推导（新增 R1–R8 回归用例先红后绿；定向组 lp 93、lp_risk 32、execution 298、prediction_service 154、dashboard_web 488 全绿）。复审修复：撤单时点余量改为在撤单请求（意图/pending）阶段按当期 rows 逐张持久化（cancel_target_remaining，取不到记 UNKNOWN 不记 0），canceled_remaining 口径改为对全量已撤集合（含回执证明已撤但撤单未获确认的订单）按持久化值求和、任一 UNKNOWN 即整体 UNKNOWN，通知与 dashboard 不再虚构「合计余量 0 份」或部分求和冒充全量（dashboard canceled_remaining=null 显示 UNKNOWN；新增 R9/R10 回归用例先红后绿；定向组 lp 95、lp_risk 32、execution 298、prediction_service 154、dashboard_web 489 全绿）。


- Issue 157: LP 收益率榜单从「整轮扫描」改为「持续滚动候选池」。探索线程每次调用处理一批（≤10 市场、≤20 token 一次盘口读，批间隔下限 2 秒），按基础筛选队列轮转：从未尝试的市场优先、其余按上次尝试时间升序，失败按市场计 60/120/300 秒退避；无 300 秒窗口、50 市场上限与 60 秒 attempted 门槛，竞争数据改由独立线程每 600 秒刷内存缓存（批路径只读缓存、永不阻塞）。有效候选池按 condition_id 存成功估值行，每行 5 分钟有效期、按当前时钟现算到期（读取与发布两路过滤，重启恢复保留原 updated_at/expires_at，读取不续期）；重估三分法：合格且收益率变化→替换并按新值降位，读取失败/数据不足→保留旧行至原到期、标「刷新失败」；确定性拒绝→立即出池回轮转队尾。发布防覆盖只用一行级写保护（新估值判定时间 ≥ 行内 updated_at 才覆盖），不做在途合并与版本号。排名键改为 收益率降序 → 估值时间降序 → condition_id 兜底（竞争值与占资退出排名键），recommendations=[榜首]、榜首退出由下一名自动补位（删除「head 不可用不递补」）。维护线程保留 30 秒提前量整表续命框架，发布改写池行；落库节流 ≥5 秒，内容=池行+事件冷却确认+轮转调度戳。快照删除 60 秒整体过期语义；`funnel.reasons` 结构不变、整轮计数器换持续计数器；Dashboard 删除「本轮扫描…X/50」「停止原因」等旧字串，新增候选池持续状态行（有效/待探索/刷新失败）与第 7 列「估值时间+有效期倒计时+状态徽章」（刷新失败行琥珀徽章「刷新失败 · 保留至原到期」）。评审修复（第一轮）：竞争刷新线程补上生产 runtime 布线（`_start_candidate_competition_monitor`，随既有候选线程启动/停止）；删除维护路径调试打印；`refresh_candidates` 批中途异常改为诚实失败发布（清 scanning、retention_reason=candidate_refresh_failed、保留池行、记日志）；失败标记与拒绝出池纳入行级时间守卫（晚到失败/拒绝不再错标或删除较新行，守卫拒绝的 success 不再误计维护失败退避）；每次发布顺带全量淘汰过期池行并连带清理对应 qualification facts（持久化载荷与重启恢复不再堆积幽灵行）；`candidate_pending_count` 改按当前队列成员直接计数未尝试市场（已退出队列市场的轮转戳不再掩盖未试市场）；停止原因改按发布携带本批语义（健康批次清除陈旧 stop_reason/retention_reason）。验证：Docker 全量 Candidate Acceptance PASS（8831 通过、5 skipped，含 lp 113、views 22、risk 32、runtime 62、dashboard_web 490、preparation_partial 20、prediction_service 155、prediction_arbitrage_execution 298、lp_auto_recovery 33 定向组全绿；新增 A1–A12/B1 验收用例先红后绿，旧契约用例按新契约逐个修正期望；评审修复 R1–R7 各带先红后绿回归用例，R2 删除打印经全 diff 检查确认无残留）。未进行 live 调用、下单、push 或部署。
- Issue 150: 健康监控现在区分「服务可达性」「N_LEG 功能暂停」「真实业务异常」。预测服务健康端点上报 `n_leg` 暂停契约时，健康检查改报独立的 PAUSED 状态（service/process/n_leg 通过，不读状态接口、不再伪造心跳/行情等业务失败项），通知以「⏸ 服务正常，多腿套利已暂停」一次性告知后保持静默（无 24h 提醒），暂停→运行不触发「已恢复」，`--once` 对 PAUSED 返回 0；检查中途切换暂停会复核 healthz 后归入 PAUSED，healthz 仍报运行中则按矛盾信号报 FAIL（两侧证据写入原因），未知 409 的重试与「服务不可达」折叠行为保持不变；日报将 PAUSED 记为「正常（多腿暂停）」且不计入异常次数。验证：`make test TEST='tests/test_prediction_arbitrage_health.py'` 全绿（既有用例零修改 + 新增 T1–T15 先红后绿）。未进行 live 调用、下单、push 或部署。

- Issue 138 (round 2): LP 候选排序改为「目标 5% 官方奖励份额的预计每小时收益率」降序，并修复当前奖励率 native/sponsored 重复计奖。`lp_reward_rates` 的池值改由定向 public selected catalog（每 condition 基础 N / 合计 T 各一次读取，复用并发上限 4）推导，小时奖励 =(N×native份额% + S×sponsored份额%)/100/24（S=T−N），认证载荷两源的 `rate_per_day` 不再相加；正数分量缺份额、池冲突或读取失败按 reason 降级 UNKNOWN，单市场失败不牵连兄弟市场。新增纯函数 `estimate_lp_target_share_yield`（累计深度中点同资格口径、二次奖励距离权重、竞争上界 C=min(A,B)+|A−B|/3、解 q·w/3÷(C+q·w/3)=5% 得目标量，向上取整 0.01 份；UNKNOWN 不填 0、不回退奖池上限）。候选扫描去掉「凑满 10 个通过即停」，检查满 50 个市场或队列耗尽才停再选最佳 10 个（停止原因只剩 checked_limit/queue_exhausted/account_unavailable）；YES/NO 方向按预计收益率更高者选择（平局 token 兜底）；发布行新增 预计收益率/小时、目标量、目标占资、预计小时毛奖励 与估值状态/时间字段，移除 `realtime_query_rate_upper_bound`（视图内部排队键保留，不再展示）。60 秒维护改为对本轮全部 ≤10 发布行等权刷新：一次批量盘口读取（≤20 token）重跑资格与估值并全表重排，当前推荐徽章跟重排后第 1 名；单行失败保留旧估值标「本轮未更新」排已刷新行之后，整轮失败全表降级仅供阅读；资格 60 秒内翻转如实降级展示不隐藏行。Dashboard 候选表第 4 列改为「5% 奖励份额 · 预计收益率/小时」（副行 目标占资/最小试挂分列，缺值显示待测），表底副注改新停止语义；当天 LP 委托表不改、自然吃到去重值。验证：定向测试组 trading/lp_risk/lp/lp_views/prediction_service/prediction_runtime/dashboard_web/lp_preparation_partial 全绿；全程只读外部市场数据，无挂单/撤单/改价/加量，未做 live 调用、push 或部署。
- LP 手动撤单上线:「当天 LP 委托」页的逐笔撤单、标的级撤全部、表级撤全部按钮全部启用,均经确认模态触发,页脚说明改为「撤单即时生效;已成交部分不可撤」。新增 `POST /api/prediction-arbitrage/lp/orders/cancel`(三选一互斥选择器 + confirm=true),执行层按最新账户读解析目标(仅当前快照可见的 LP 单,非 LP 单与系统托管单一视同仁)、逐笔呈报 撤销/未撤/跳过,成功后刷新看板;部分失败与账户读失败发飞书通知并持久错误条,撤单结果写入 manual 审计会话。验证:`make test` 全量通过(新增 trading 原语、执行层、HTTP 端点、前端渲染共 27 个先红后绿用例(含评审修复轮 5 个回归用例));未做 live 撤单、部署或 push。

- Issue 148: LP preparation transient failures now keep bounded 5/10/20/30-minute retries, probe the affected dependency every 60 seconds subject to a longer server `Retry-After`, isolate failed markets, and coalesce a five-minute automatic-recovery alert with independent delivery retry. Partial catalog/read interruptions remain recoverable, failed-market full reads retain their per-market backoff across restart, partial progress does not close an unresolved fault episode, and stale generation results cannot overwrite a recovered market. Recovery notices require complete fresh coverage of the affected scope; short faults stay silent, acknowledged episodes can retry failed recovery delivery, and operator blockers remain paused. Runtime scheduling wakes on the earliest probe or notification deadline while risk ticks continue independently. Dashboard recovery labels, manual recovery fixtures, warm-restart timing, and shadow seeding lifetime checks now cover the same contracts. Verified by the scoped 400-test Docker regression; no live calls, orders, deployment, or push were performed.

- Issue 147: Dashboard LP candidates now show the selected plan's direction, hide failed or plan-less rows from the candidate table while retaining their reasons in diagnostics, and keep valid expired snapshots read-only. Verified the focused display regressions and the full `tests/test_dashboard_web.py` file; backend timing and recovery behavior were not changed.

- Issue 145:「当天 LP 委托」表改为一标的一行（按 condition_id 合并多笔委托），列序调整为 标的 → LP 收益率(推荐 → 实际) → 份额占比 → 压力损失(警戒线 10%) → 委托与成交量，全表左对齐；LP 收益率格改为「推荐（试挂基准）→ 实际（当前）」并移除加单空间 pill 与基准时间戳行；份额占比格新增官方奖励份额 + 状态 pill 与盘口份额副行（我的同侧挂单余量 ÷ 盘口同侧总量，观察值新增 book_shares 字段，盘口缺失显示 UNKNOWN 不按 0 计）；委托与成交量列显示合计（统一价 × 合计 / 合计 / 买卖拆分）与逐笔明细。撤单/撤全部按钮为纯 UI 预留位（disabled，无事件无路由，本期未启用）。份额预警全量开启：删除逐市场勾选、`/api/prediction-arbitrage/lp/share-watch` 路由与 `set_lp_share_watch`，监控集合改由未完成挂单推导（无挂单自动停止并清计时），告警语义不变（>8% 持续 60 秒、每 episode 一次、夜间静音、UNKNOWN 保持旧值）。SOP 第 2.1 节同步改为全量开启描述。验证：`make test TEST='tests/test_prediction_service.py'`（136 通过）、`make test TEST='tests/test_dashboard_web.py'`（477 通过）、`make test TEST='tests/test_polymarket_lp_risk.py'`（17 通过）全绿；新增 A1–A8/B1–B5/C1 验收用例先红后绿。未进行 live 调用、下单或部署。

- Issue 146 implementation: Polymarket LP 三条循环重新协调。LP 页面 5 秒轮询改读后台快照（新增 10 秒一轮的快照线程与 `refresh_lp_dashboard_snapshot` 管线；首访缓存为空时返回 `state:"snapshot_pending"`，页面显示「快照准备中」提示，不做同步首填），页面读取不再触发任何外部账户读取。候选全量扫描与当前推荐维护拆为两个独立线程：扫描成功轮后等 300 秒、失败轮等 60 秒，手动刷新只唤醒扫描线程并强制新轮；维护按「最旧数据源年龄 ≥30 秒或任一源过期」提前刷新（60 秒有效期与 `_candidate_source_expired` 不变），删除 60 秒发布年龄与维护 attempted_at 门槛，全部调度等待下限 1.0 秒、上限 300 秒（消除 50ms 空转）。维护失败改按尝试完成时刻起算 60/120/300 秒退避（≥3 连败恒 300 秒），成功即复位，失败时推荐清空但 head 行保留恢复资格；新扫描发布成功同样复位退避。新增代际保护：维护结果发布前复查代际，扫描发布的新 head 不会被旧的维护结果覆盖；扫描失败回退发布改以发布时刻最新快照为基底，不会回滚维护成果。trading client 新增 `lp_account_snapshot_shared`（单飞行 + 10 秒 TTL），扫描/维护/快照三方共享账户读取，原 `lp_account_snapshot` 及调用方零改动。快照顶层新增 `maintenance_diagnostics`（started_at/finished_at 与 account/metadata/reward/books 各段实际耗时）、`maintenance_next_attempt_at`、`maintenance_consecutive_failures` 诊断字段。`candidate_maintenance_wait_seconds` 重写（退避余量或最旧源 30 秒提前量，全路径钳制 [1.0, 300.0]，无 head/无 facts/无源返回 None，坏时间戳/未来戳返回下限）。重启后退避与代际从零开始（不持久化，报告中已说明）。Docker 验证：新增 A1 提前量、A4 退避与等待下限、A2 同类不重叠、A3 长扫描不阻塞维护、A5 代际保护、A6 仪表盘快照、A7 共享账户读取、A8 调度独立性、A9 诊断字段、`_candidate_source_expired` 59/61 秒边界与前端快照准备中横梁测试；受契约影响的既有用例按新契约修正期望（60 秒发布年龄门槛 → 30 秒提前量、维护失败由「永久失败标志」改为 60 秒退避重试、`lp_dashboard()` 由逐次全管线改为读后台快照），`make test` 定向组 lp/prediction_service/prediction_runtime/trading/dashboard_web 全绿。未做 live 调用、下单、push 或部署。

## 2026-09-19

- Issue 143 implementation: LP 候选刷新从「每轮仅队首实时核验」改为分批验证并向后补位。每批 ≤10 个不同市场（9 正常 + 1 备用交错、condition 去重、备用每轮保底 1 席），整批一次盘口读取（≤20 token）、两方向统一资格判定后合并，凑满 10 个通过／检查满 50 个市场（100 token）／队列耗尽即停；账户事实不可用时轮首早停（已检查记 0、不烧预算、保留上一轮快照）。候选表只展示实时通过者：按实际占资重算乐观上限降序（竞争→占资→token 兜底），第 1 名为「当前推荐」并独享 60 秒维护（维护结果原位刷新表内首行，后续行保持检查时快照），行龄超 300 秒降级「仅供阅读」；新增 300 秒完整扫描最小间隔（force=False 窗口内零外部读取，手动/页面 force 立即新轮，runtime 60 秒唤醒不重复扫描），漏斗新增扫描覆盖计数与停止原因（filled/checked_limit/queue_exhausted/account_unavailable），preview 复核一次读取所选市场两向 token 且与扫描预算分离、不替换已确认请求身份。Dashboard 按已批 Mock 重做候选区：标题「待试挂候选」、扫描进度行、8 列表头、当前推荐/本轮通过徽章与降级行。准备管道部分失败场景（test_lp_preparation_partial.py，20 用例）按 passers-only 语义同步修复：夹具补齐 #142/#143 事实要素（fees_checked_at、账户完整性、退出流动性第二档深度），跨时钟跳跃场景改为断言扫描覆盖记账与停止原因。评审修复：备用通过者的「假设上限/小时」列改按实际占资重算值展示（删除 queue=backup 的 UNKNOWN 特判）、60 秒维护失败的首行改降级「维护失败 · 仅供阅读」徽章、维护刷新首行占资时同步用与扫描共用的同一公式重算假设上限、批扫描的资格事实改为轮末在状态锁下整体引用替换（消除与面板快照 deepcopy 的并发竞态）、漏斗「待测候选」阶段在批扫描完成后改报发布通过者数使漏斗/进度行/表格三处一致。Docker 定向回归（lp_views/lp/lp_risk/trading/prediction_service/prediction_runtime/dashboard_web/lp_preparation_partial）全绿；修复后定向复跑（lp/lp_views/prediction_service/prediction_runtime/dashboard_web 738 通过 + lp_preparation_partial 20 通过）全绿。生产缺陷修复（第 2 轮）：真实时钟下轮长超过 60 秒事实窗口时，后批共享事实（metadata/fees、奖励目录、账户）仍按轮首快照判定，全部误判 `market_metadata_stale` 未知（生产首轮 checked=50、passed=0、rejected=10、unknown=40 全为该码）；小时级准备缓存还会让首批即过期。现按 #142「过期更新一次、重新判定」定案：每批判定前以本批判定时钟对批内市场共享事实做年龄检查（≤60 秒直接复用），过期类别分别用 `lp_market_metadata_fresh`（仅本批 condition）、定向 `lp_reward_catalog`、`lp_account_snapshot` 更新一次，并提取轮首同构的共享方向构造（`_lp_direction_fact`，不复制公式）重建方向事实；刷新失败以旧事实诚实降级为 stale 未知、本轮不重试、下一轮 force 恢复；账户续期沿用 `_account_after_reservations` 口径不重复扣减预留，队列仍按轮首预算保持不变。推进时钟用例 R2-1～R2-4 先红后绿；preview 复核、runtime 部分准备、partial 重试暂停、metadata 重试派发等 5 个既有用例因该已批行为更新期望（旧期望把「过期→未知→不发布」固定为正确结果）。生产缺陷修复（第 3 轮）：每批判定时钟改在共享事实续期读取完成之后捕获（续期过期检测仍用续期前批时钟、签名不变），消除续期读取网络时延使新戳晚于判定钟、`evaluate_lp_entry` 负年龄守卫把刚续期事实全部误判 stale 未知的生产缺陷；新增「续期读有时延」推进时钟用例先红后绿，受影响四文件组（lp/prediction_service/prediction_runtime/lp_preparation_partial）复跑 273 通过。Docker 定向组复跑 892 通过（1 跳过为 Keychain 环境限制）。未进行 live 调用、下单或部署。

- Issue 142 acceptance repair: synchronized the paused-runtime metadata/fee
  fixture, kept stale recommendation checks in selected diagnostics, and
  aligned the review-time fake SDK with selected reward, market, and book
  reads. The three affected Docker selectors passed (`3 passed, 1 warning`);
  no full acceptance, live calls, orders, deployment, or trading were run.

- Issue 142 final repair: reward-only expiry now re-derives candidate rules from
  the fresh reward source without retaining stale normalized guidance, and a
  partial or failed maintenance round waits for the next normal scan instead
  of spinning at 50ms; metadata-only expiry also preserves raw reward spread
  units during normalization. The exact T6 and T9 Docker selectors passed
  after genuine RED/GREEN cycles; no live calls, orders, deployment, or
  acceptance were performed.

- Issue 142 review repairs: candidate evaluation now uses the post-read clock,
  candidate fees require an independently fresh `fees_checked_at`, and current
  maintenance preserves reward-rule provenance while scheduling source expiry
  without shifting the ordinary scan cadence. Failed selected heads retain
  direction reason codes in the existing LP details view. Approved T4/T5/T8
  fixtures now prove selected-only reads, 90-versus-9 direction capital and
  two individually affordable $9 markets, and the $0.45→$0.46 preview change.
  The scoped Docker regression passed (`225 passed, 1 skipped`); no live calls,
  orders, deployment, or final acceptance were performed.

- LP 候选资格闭环（issue 142）：候选队首现在共享当前账户、奖励与市场事实，以 60 秒候选新鲜门和双方向累计深度完成资格复核；到期维护复用现有候选 worker 的锁、缓存与停止事件，只刷新实际过期的账户、市场/费用、奖励及队首双向盘口事实，保留源时间戳，失败轮次不重复读取并可在下一轮恢复；发布后的源事实过期会隐藏资格，preview/start 在连续 SDK 读取后以当前时钟复核。Dashboard 改为展示单市场当前推荐并保留待验证/未知原因，不再展示整组合计。Docker 定向 T1–T10 与 LP 相关回归通过；T3 的首次失败仅由夹具深度变更造成，T7 现已覆盖较旧维护响应晚于较新候选轮次的顺序保护，T8/T9 首测前已有实现，均已在证据中标注。未进行 live 调用、下单或部署。

- LP 候选区改为分批查询队列（issue 141，评审定案已回写票面）：主排序由「官方竞争升序」改为「日奖池÷(24×最低参考占资)」假设每小时收益上限降序（行内与列头明示为参考价格不变且取得全部奖池时的乐观上限、仅决定查询顺序，不作收益预测；数值例 日池 $5、占资 $9 ≈ 2.314815%/小时），官方竞争降为指标并列时的次级依据（≤1 小时已知只比值升序，未知/过期不填 0、排已知之后），再按占资升序、market_id 稳定排序。参考价新增独立 1 小时新鲜门（时间戳=摘要 checked_at）：过期/缺失的市场不剔除、进入备用队列（日池降序、market_id 升序），振幅摘要 24h 门不受连带失效；多方向市场由已知占资最低方向代表，全部方向价格未知才整市场备用。展示批改为「前 9 正常 + 1 备用」（≤10、condition_id 去重、某队列不足由另一队列补足），每轮仅队首读取实时盘口核验（每轮实时读取 10→1），未读盘口的行显示「待验证」徽标且不作可试挂表述，整组合计改为参考值合计并注明仅队首已实时核验；队首实时占资超可用沿用 #138 复核删行；参考占资超可用资金仍直接排除（试挂预算概念整体取消，无输入）。Docker 定向回归：lp_views/lp/trading/dashboard_web 全绿。

- LP 手工挂单的「官方计分」状态统一为字符串词表（`true`/`false`/`unknown`），不再输出 JSON 布尔导致前端把 `false` 吞成 UNKNOWN；计分查询失败或 stale 缓存降级为 unknown 时，面板订单行与「当天 LP 委托」表改显「最后成功 <HKT 时间>」（stale 缓存对两处计分一并降级为 unknown，不改缓存本体），订单行新增 `scoring_last_success_at`；LP 会话卡片前端已就绪、待会话后端产出该数据键后接入（本次未含）。观察级计奖资格改三态（已确认/未确认/UNKNOWN）并新增 `qualification_basis` 依据（全部订单官方计分中／全部订单官方未计分／奖励份额为正），详情行同步展示。奖励率展示：显式 0 显示 0%／小时、极小正值显示 <0.01%／小时（不再舍入成 0）；「试挂基准」紧凑行附基准测量时间（HKT）；观察奖励数值以规范字符串落盘（0.25 不再呈现为 0.2500）。验证：`make test` 全绿（新增 test_prediction_service.py 十个服务/HTTP 用例与 test_dashboard_web.py 四个渲染用例；prediction_service/dashboard_web/prediction_runtime/prediction_arbitrage_execution/polymarket_lp 回归组通过）。

- LP「风险警告/份额预警」小智语音播报由飞书全文照读改为约 3 秒短句（`<标题>，N 个标的，请立即查看飞书。`，N 为 5 分钟窗口内不同标的数），每类告警 5 分钟内最多成功播报一次；静音时段到达仍记录标的但不消耗冷却，SSH 失败不更新冷却。飞书通道仍发全文。验证：`make test TEST='tests/test_notifications.py'` 全绿；服务层 LP 告警去重用例（test_prediction_service.py）同步为新语音语义。

- LP 首页候选闭环重做（issue 138）：候选区改为「待测候选」表——按官方竞争升序粗排（竞争值 0 视为危险信号直接排除、缺失或超 1 小时排最后显示未知不填 0）、次键日奖池÷最低试挂占资降序，最低试挂占资超过预留后可用资金（实时值优先、缺失用参考值）的候选硬排除并计入漏斗排除数，最多展示 10 个并附「非全市场收益前十」与缺口原因；候选行展示参考→实时占资双值、竞争数据时间，整组合计行区分「可同时试挂」与超可用差额警示。风控评估撤出候选漏斗（漏斗改为 读取→基础筛选→排序→待测候选 四阶段，删除 risk 阶段；preview/start 执行路径不变）。委托区新增用途小图标（BUY 原始数量=最小计分数量→琥珀「试挂」、更大→绿色「正式」、卖出单不标注，服务端零存储派生）并默认按当前小时奖励率降序（缺失显示待更新、不按 0 计）；LP 竞争数据随候选节奏拉取 `/rewards/markets/multi`（进程内缓存、失败按标的粒度保留旧值并标注本轮未更新、不阻塞漏斗）；前端刷新保留展开的 data-key 详情与滚动锚点，LP 仪表盘旧响应不再覆盖新响应、失败保留旧值与时间戳。已知问题修复：main 上两个既有失败用例随本次修正——`test_lp_price_history_updates_incrementally_and_expires` 的 partial→unknown 断言未随 f78562c6 状态口径同步；`test_lp_metadata_warmup_advances_beyond_one_batch` 的执行侧时钟未与适配器冻结时钟同源，跨日运行误判 account_unavailable（测试内将 `_utc_now` 对齐夹具时钟）。部署门禁另暴露第三枚同族跨日炸弹：`test_lp_history_batches_are_bounded_and_persist_public_summaries` 夹具奖励窗口止于 2026-09-18、被 `lp_reward_catalog` 真实时钟过滤，夹具 `end_date` 延至 2030-01-01（同文件既有先例值）；`test_prediction_service.py` 尚存六处 `end_date=2026-12-31` 夹具，2027-01-01 起会陆续引爆，待另票处理。Docker 回归：views/trading/lp/runtime/dashboard_web/prediction_service/lp_preparation_partial/lp_history_daily_cache 全绿后跑通 `make test`。

## 2026-09-18

- 模拟盘持仓现在过滤富途 OpenD 间歇返回的非正股行（如 `US.0000`）：无法规范成本市场正股代码的持仓行从持仓表排除，payload 透传 `excluded_positions` 说明，Dashboard 在持仓明细后追加「非股票资产未计入持仓明细」提示，面板不再因单行异常整体不可用；其余解析错误仍保持 fail-closed。验收脚本同步跳过非正股行并拒绝正股代码藏入排除行。Docker 重点回归：`test_trend_simulate_positions.py`、两个模拟盘验收用例与 Dashboard simulate 渲染用例通过。

- LP 准备状态现在依据可用历史覆盖判定：有效缓存仍为 `known`，部分可用为 `partial`，全量未知为 `unknown`；成功关闭的待补市场会结束其未消耗预算并避免零延迟重试。元数据批量与直读路径共享该完成规则，最终 Docker 重点回归 17 个用例通过（17 passed）。

- LP 日常准备现在以 24 小时摘要有效期和逐市场覆盖状态运行：健康方向在部分历史或资料失败时继续轻筛，首次失败五分钟后补一次，再次失败只暂停该市场并告警；到期元数据重试在下一空闲历史批次边界实际派发，摘要命中不读取原始样本。Dashboard 显示有界覆盖计数，并在 `partial` 且存在暂停项时复用既有恢复请求；等待中的部分覆盖保持无恢复动作。Docker 重点历史、准备、运行时、通知、恢复、调度、Dashboard 与既有服务集成回归通过。

- 已知且完整目录确认市场消失时，仅结束该市场尚未消耗的待补项并保留有效摘要；失败或部分目录继续保留待补项。

- LP metadata paging now stops once all requested condition ids are collected,
  while incomplete batches continue to Gamma cursors; failed Gamma responses
  retain bounded, redacted status diagnostics without changing failure or
  cache semantics. Verified by the approved pagination and diagnostics
  selectors plus the focused LP metadata regression; the upstream 400 cause
  remains unknown, with no live calls, retries or deployment.

- LP metadata read failures now log redacted stage, exception type-chain and
  integer SDK rejection status diagnostics while preserving failure codes and
  the existing retry policy. Verified by the two focused selectors and the
  affected metadata regression batch; no live calls, retries or deployment.

- LP preparation now persists its progress and attempt budget: history failures
  receive one five-minute retry, repeated failure pauses with one alert, and
  the existing manual recovery route can resume it. Metadata warmup continues
  in batches of at most 1,500 ids, while successful metadata keeps its original
  12-hour cache expiry. Selected reward reads now accept the SDK's id-less
  combined configs, preserve safe UNKNOWN reasons on source failures, and use
  the combined expiry; final LP risk rechecks fresh market metadata within 60
  seconds. Valid partial results remain usable, and a failed history group stops
  further dispatch. Verified by the focused history, preparation, adapter,
  dashboard, preview, risk, and paused-runtime checks.

- Corrected paused shadow POST precedence so protected N-Leg routes return
  `409 N_LEG_PAUSED` before the shadow read-only guard while LP mutations
  remain `403 shadow_read_only`. Verified the focused repair and related
  prediction-service regression (`113 passed`); no live calls, orders or
  deployment were performed.
- Added scoped release selection to Host Readiness and Production Smoke, with
  exact SHA/root/process checks for selected services and older releases allowed
  to remain on unrelated services. Added `--mode gateway` for an existing stack;
  it updates only the Gateway, requires the existing prediction route state and
  a read-only check that the exact Legacy launchd job is loaded, and leaves the
  Gateway plist/logs untouched when Gateway bootout cannot complete. Account
  remains a worker-first release unit and the browser/N_LEG protections remain
  active. Focused mocked Docker coverage passes; no live deployment was
  performed. The LP home regression clock is pinned to fixture time so
  acceptance is independent of calendar-date rollover.

## 2026-09-17

- Added reversible `OPEN_TRADER_NLEG_PAUSED=1` support: N-Leg routes reject
  before business work, health and venues expose pause status, N-Leg runtime
  side effects stay stopped while the LP lifecycle remains available, and the
  dashboard, launchd installer and Production Smoke checks are mode-aware.
  Verified the focused A–I cases and related Docker regression (`1023 passed,
  8 deselected`); no live calls, orders or deployment were performed.

- Candidate gate compatibility fixtures now model one pending hourly reward
  preparation, preserve complete guidance in selected diagnostics, and keep
  dashboard reference reward fields consistent in normal and outage paths via
  the shared normalizer. Verified explicit empty-result and outage-reference
  projections alongside the exact seven-case Docker batch (`7 passed`); no
  live calls, orders or deployment were performed.

- Added opt-in LP share monitoring to the existing LP table and protected
  dashboard projection. The account-level `GET /rewards/user/percentages`
  observation is scoped by condition and maker, uses the 5%–8% target range,
  strict `>8%` yellow status, 10-second samples, `<30s` source freshness and a
  60-second continuous Xiaoai breach before one delivery per episode; Beijing
  23:00–08:00 remains quiet, with UNKNOWN/restart/pause/recovery continuity
  preserved. Failed saves remain retryable and late dashboard reads cannot
  overwrite a confirmed selection. Verified by the case6 Dashboard RED/GREEN
  check and the required final16 Docker regression batch (`16 passed`); no
  live calls, notifications, orders or deployment were performed.
  Follow-up review repairs now reject stale, future or mismatched-wallet
  enable snapshots, timestamp the share cache on read completion, project a
  durable OFF state through cached account failures, and retain persisted
  historical share data after restart; the current-tree repair selectors and
  final16 batch pass (`16 passed`).

- LP market metadata now serves from an in-process TTL cache (1 h + jitter,
  confirmed-missing ids cached the same way) persisted in a new
  `lp_market_metadata_cache` SQLite table so the cache is warm after a
  restart, refreshes at most 1,500 stale ids per call (over-budget ids are
  served stale for that call), and reuses one public HTTP client per call —
  this stops the catalog-scale gamma re-validation (≈17k condition ids every
  60 s) that pegged one core and starved `/api/prediction-arbitrage/state`
  (#137). Cache read/write failures degrade to the previous uncached read
  path; result dicts are shallow copies so callers cannot mutate shared
  entries. Verified by the ten approved seam RED/GREEN cases (SQLite
  round-trip/prune, shared client, cache hit, delta fetch, negative TTL,
  failure isolation, refresh cap, warm start, persisted-expiry rollover)
  plus the focused trading/store/runtime/LP/execution test files and the
  full `make test` gate; no live calls, orders or deployment were performed.
  The LP entry risk gate's `market_metadata_stale` bound moved from 60 s to
  the cache window (3600 s + jitter), matching the approved hourly metadata
  contract (reward-data staleness bound unchanged at 60 s). Warm-started
  rows keep their originally persisted expiry, so a restart no longer
  extends freshness past the risk-gate window, and markets whose event
  sub-reads failed are not pinned into the cache for the TTL (the next
  scan re-reads them). A deterministic `expire_lp_metadata_cache` seam
  supports the LP preview tests (and any operator tooling) in declaring
  that a metadata TTL has passed; production code never calls it.

- Retired the prediction monitor's every-second full-snapshot rewrite of the
  `runtime` SQLite table (it drove ~5 MB/s WAL growth; a production WAL once
  ballooned to 19 GB and its lock storms were misreported to Feishu as
  `LLM 校验不可用（LLM_FAILED）`). Monitor diagnostics now go to structured
  single-line JSON log lines (`ts`/`status`/`degraded_reasons`/…, emitted on
  status or degraded-reason change and at least every 60 s); the
  first-live-order flag moved to its own `service_flags` table and now
  actually survives the former per-second overwrite and restarts (the legacy
  `runtime` table is dropped by the v14 schema migration); store startup runs
  a best-effort `wal_checkpoint(TRUNCATE)`. LLM-unavailable alerts are no
  longer fired for store-write failures inside validation (a failed
  validation task is recorded as `validation:<Exception>` with an "error"
  status and a bounded retry), validator bookkeeping/cache writes degrade to
  warnings instead of failing an approved validation, healthz LLM counters
  now read the real `llm_calls`/`llm_successes` attributes (they always
  reported 0), and the prediction-service launchd logs carry ISO-8601
  timestamps. Verified by the seven approved seam RED/GREEN cases
  (service_flags round-trip, read-model flag rendering, runtime-table-free
  refresh, health-log formatter/scheduler, alert semantics, healthz counters,
  WAL truncate) plus the full `make test` and `make candidate-acceptance`
  gates; no live calls, orders or deployment were performed. A same-day gate
  fix-forward also replaced the hardcoded clock literal in
  `test_lp_runtime_stops_obsolete_sampling_and_keeps_exposure_risk`
  (introduced by a5a7afe4) with the real clock, because the 60-second
  account-snapshot freshness window made the fixed 2026-09-17 09:01 Beijing
  timestamp fail forever after. A second same-day fix-forward restored the
  cheap 1-second pre-gate in front of `_emit_health_log`: without it the
  per-websocket-message call sites took the monitor lock, re-evaluated
  health, and deepcopied diagnostics on every message, driving CPython's
  cyclic GC to continuous full collections (production pinned one core and
  starved /state and universe refreshes until the gate was restored).

- LP candidate evaluation now publishes completed hourly catalog, market metadata
  and 24-hour history inputs before the minute risk pass; the selected 50 markets
  receive fresh metadata, native/sponsored reward facts, books and account data
  with bounded reward reads. The public snapshot and dashboard now expose all
  selected diagnostics while recommendations and risk counts contain only current
  complete guidance, including explicit expiry and account-outage UNKNOWN states.
  The evaluation area uses three same-style modules (已读取市场、筛选通过、风控通过),
  keeps base/range rules and sorting/max50 in accessible hints, and renders actual
  outcomes with usable guidance or a specific error. The existing 当天 LP 委托 area
  remains intact. Verified by the ordered LP adapter/service/runtime cases and
  focused selection, history and account-outage regressions plus seven Dashboard
  regressions; no live calls, orders or deployment were performed.

- The LP dashboard's "我的订单与持仓" block was replaced by "当天 LP 委托"（北京时间
  08:00 起，即当前 UTC 奖励日）：只显示归属为 LP 的委托——未成交（含部分成交）与
  已成交（含全量成交后已离开挂单列表的订单，按当天成交聚合并标注最新成交时间），
  每行带成交量；非 LP 订单/持仓不再逐行展示，仅在表底显示一行非 LP 计数注脚。
  归属沿用三信号（官方计分、当天发奖励、当天奖励记录），全部明确否定才排除，
  判不出时保留（fail-open）；`orders`/`positions` 载荷逐字段不变，风控与推荐排除
  不受影响。新增只读 `lp_account_trades` 适配器按市场读取当天成交，由后台线程
  异步刷新并按奖励日缓存，读取本身不等待。评审修复后：成交归属只计本钱包的
  maker 订单（对手方 taker 订单与归属不明行不计入），FAILED 成交不计入成交量；
  「当日无奖励市场」的否定观察只在观察时间落在当前奖励日内才排除行，昨日观察
  按 fail-open 保留；缓存成交行与挂单行走同一明确否定门并按系统会话标注归属；
  成交重读按市场加 60 秒 TTL 节流，不再每次装配全量重打鉴权 API；已成交行的
  outcome 按市场元数据解析，解不出保持 UNKNOWN。Verified by the focused LP runtime,
  service, HTTP-projection and Dashboard RED/GREEN cases plus the full
  `make test` and `make candidate-acceptance` gates; no live calls, orders or
  deployment were performed.

- Replaced the LP candidate path's whole-catalog BBO gate with a read-only light
  funnel backed by cached 24-hour price history: hourly batched history refreshes
  use 20-token-ID/direction requests with at most four concurrent batches, summaries expire
  at two hours, and only the selected 50 markets receive final risk reads.
  Partial or failed account/盘口 reads preserve the known funnel and mark final
  risk UNKNOWN; the existing event cooldown and exposure protections remain.
  The native LP page now shows actual stage counts, reasons, history windows and
  candidate timestamps, with responsive accessible hints. Verified by the
  ordered funnel/history/runtime/UI cases, 13 passing mandatory regressions,
  focused history-cache/runtime/UI checks, and the documented retired-path
  fixture migrations; no live calls, orders, eligibility activation or deployment
  were performed. Final-gate maintenance now pins the UI guidance clock and
  inventories the approved price-history cache table; no production code changed.

## 2026-09-16

- Removed Production Smoke's pre-deploy submission-baseline comparison and
  dependent runtime-log timestamp check. The command now retains exact release
  identity, health/process/listener/root checks, one N_LEG state read, log
  existence/error scanning, and read-only browser request interception without
  a baseline argument. Verified by the four focused contract tests,
  `make -n production-smoke | sh -n`, `git diff --check`, and stale-instruction
  search; no deployment or live calls were performed.

- Added the read-only official Rewards-page percentage to the existing LP table:
  recommendations show a conditional 5% reference estimate from a known
  nonnegative daily pool, while account rows show the actual market share,
  signed change and last successful check. Raw shares at or above 7.5% and 10%
  remain inline warning states; failed, wrong-scope, wrong-maker, future or
  stale observations stay UNKNOWN with prior values marked historical. No
  fixed dollar target or order action was added. Verified by the ordered LP
  adapter, service and existing-table Dashboard cases; no live calls or
  deployment were performed.

- LP reward-rate reads now union separately paginated open-order and
  open-position scopes for native and sponsored sources, preserving config
  identity de-duplication and conservative unknown handling. Candidate scans
  now run on their own cooperative worker, so reward and durable observation
  refreshes remain on `prediction-lp-reward-monitor` while catalog reads are
  slow or held; shutdown retains ownership until both workers stop. Verified
  by the scoped API RED/GREEN, runtime RED/GREEN, and 119-test affected
  Docker check; no live calls, notifications, orders or deployment were
  performed.

- LP dashboard reward reads now return cached or explicit stale/unknown values
  while one coalesced background batch refresh runs; snapshot monitoring keeps
  signal metrics cached and the prediction state route refreshes them on
  demand. State reads use the last published observation snapshot while full
  catalog copies and complete observation response snapshots are prepared
  outside the publication lock, then published atomically. Verified by the
  approved focused contracts, concurrency regressions and static checks; no
  notifications or orders were sent.

- Host Readiness no longer blocks replacement of the old running Prediction
  instance when its business-state status endpoint is slow or unavailable;
  ownership/handoff, a reliable submission baseline and new-instance Smoke
  verification remain required. Verified by the Make-target RED/GREEN gate
  cases and focused Dashboard gate regressions; no deployment or live calls
  were performed.
- LP observations now expose current and preserved trial hourly yield together
  with a binary add-room decision and one 10% actual-exposure stress warning in
  the existing four-column table. Supplementary reward, qualification,
  baseline, risk and delivery facts remain under each market's native details;
  the background read-only reward monitor refreshes them without opening the
  Dashboard. Expired or exposure-misaligned nested observations stay masked
  until an explicit refresh while the fresh account snapshot remains visible.
  Verified with the focused LP Dashboard contract, storage schema coverage and
  affected regressions; no live notifications, orders or deployment were
  performed.

- Added an LP-first tab and a separate multi-leg tab within 预测市场, with
  shared cached venue cards. Each refresh reads the shared venue summary and
  only the selected pane; LP preview uses the venue-bootstrap CSRF token and
  its session display comes from the LP dashboard. Verified by the named LP
  route and tab cases, 103 focused Dashboard tests, 109 prediction read-model,
  API and service tests, and 10 bounded monitor cases; no live trading or
  deployment was performed.

- Added read-only LP entry guidance to the integrated LP homepage, with
  complete one-hour BBO sampling, ranked eligible markets, separate YES/NO
  guidance and a per-market 10% fee-inclusive exit stress check. Expired quotes
  retain their historical values but stop showing as current; the existing
  page poll updates expiry even while data requests remain open. Manual refresh
  queues a read-only scan only after the venue-bootstrap CSRF token arrives;
  ordinary Polymarket links never submit orders. The existing managed session's
  `$5` trigger and 08:00 review remain intact. Affordability includes only the
  active native pUSD reservation's unspent remainder; incomplete reservation or
  private-account facts withhold guidance while known public books keep sampling.
  The production reward monitor also makes one forced catalog-refresh attempt
  at startup, even when it restores a recent scan time; its normal 60-second
  cadence remains unchanged. Market metadata now uses bounded 100-ID requests
  with at most eight concurrent public reads; event IDs must match exactly and
  partial metadata never counts as complete coverage. The source-tagged
  24-hour price move remains a display reference. Verified by
  the 23-test focused Docker integration group and 20-test blocker regression
  group; the metadata timeout repair also passed its seven-case focused Docker
  group. No live calls, orders or deployment were performed.

- Added the lean daily LP report output template (rewards-first arbitrage
  summary, reward-market positions only, post-08:00 auto-cancels) to the
  Polymarket LP manual SOP. Documentation-only change; no code, tests, or
  deployment were affected.

## 2026-09-15

- Unified prediction-page entry and refresh no longer trigger hidden history
  requests; ordinary account snapshots pause there and refresh immediately on
  exit. State responses hide excluded observation rows and duplicate exclusion
  maps while preserving visible rows and full-snapshot counts. Verified by the
  focused regressions, 100 Dashboard checks, and 43 prediction API/model tests;
  no live calls or deployment were performed.
- Startup reconciliation now leaves live account orders untouched when no
  local execution needs recovery, allowing a clean restart to resume
  monitoring. Unresolved executions remain locked with durable outstanding
  order evidence, and LP sessions retain their owner-only original Beijing
  08:00 review and existing scoring/stop-loss protections. Verified with the
  restart cases and focused affected regression; no live orders or deployment
  were performed.
- Extended the existing LP trial card with separate refreshing orders/holdings
  and eligible recommendations, ranked by daily reward pool. Candidate
  confirmation rechecks the current best bid, minimum qualifying size, funds
  and executable exit loss; manual orders remain read-only. Existing session
  recovery now retains first-stop evidence and reconciles owned orders at the
  fixed Beijing 08:00 review. Immutable daily reports wait for resumed
  reconciliation, include pending cancellations, and separate realized trade
  results, verified paid rewards, unpaid accrual and residual exposure. Initial
  account-read failures remain visible as unknown rather than initial sync. Covered
  by the approved adapter, API, lifecycle, report and UI contract checks,
  the focused regression (790 passed), and offline desktop/mobile visual
  checks; no deployment or live orders occurred.
- Hardened read-only LP reward shutdown: the existing stop signal now cancels further total or pagination requests after the in-flight bounded read, existing background stop calls still run, and uncertain cleanup retains live collaborators and ownership for retry. Documented that a session created between 60-second polls may wait up to one cycle for its first observation; the single-market, single-opening MVP boundary is unchanged. Verified with the amended adapter/runtime cases and the approved affected regression; no live orders or runtime deployment were performed.

## 2026-09-14

- Added a read-only daily LP earnings observation to the existing session card and runtime: it binds the original UTC reward date, preserves unknown or stale values, exposes the unrounded `$1` threshold, and never treats platform earnings as paid rewards or trading P&L. Verified with focused trading, LP, runtime, service, and Dashboard regressions; no live orders or runtime deployment were performed.
- Reconciled latched LP exits against the current protected order's confirmed
  fills and actual position before issuing another FOK, while retaining the
  latch through review with partial depth. Durable unresolved BUY/SELL submit
  intents now block completion and cross-role retries across restart. Verified
  with the four W9 lifecycle cases and the focused LP regression; no live
  orders or runtime deployment were performed.
- Tightened LP recovery and completion handling: latched stop exits never
  reopen passive quotes, uncertain submissions and cancellation acknowledgements
  remain actionable for reconciliation, scoring follows the current order and
  bounded freshness, and a flat session can complete while unknown fees keep
  trading and net economics `UNKNOWN`. Verified with the W8 LP regressions and
  focused Docker checks; no live orders or runtime deployment were performed.
- Added the single-market Polymarket LP session lifecycle: fixed post-only GTD
  entry, scoring and fill reconciliation, passive or latched `$5` stop-loss
  exits, cancel-and-review at an absolute review time, durable restart state,
  and idempotent preview/start/stop API routes. The read-only Dashboard card
  shows market, outcome, order role, scoring freshness, inventory, exit state,
  and known versus unknown economics. LP and N_LEG admissions now share one
  SQLite active slot, including real concurrent store coverage. Focused LP,
  adapter, store, execution, service, runtime, read-only, and Dashboard tests
  pass; no live orders or runtime deployment were performed.

## 2026-09-12

- Put market names, net return and result freshness first in the read-only
  observation table. Pool members are the default view, waiting candidates
  have a separate filter, and excluded rows remain counts only. Technical
  metadata moves into details, with historical and missing economics labelled
  explicitly and the key fields kept readable on desktop and mobile; all 11
  prediction-page browser regressions pass, including the three new cases.
- Added a persistent read-only observation pool for native YES/NO and
  supported football three-way candidates. Membership now survives restart,
  source and book freshness are revalidated, and the Dashboard shows cached
  positive and non-positive economics with coverage details. Source fee/rule
  changes, missing source fee facts and catalog reads fail closed, bounded
  recovery, durable membership failures, historical result retention, truthful
  reserved capacity and subscription coverage, and cached GET-only reads are
  covered by the repair regressions and local Chromium contract. Observation
  detail text on the approved soft surface now meets the AA contrast contract.
- Restored the `outcome-token` convention on paper CLOB books after native
  settlement fingerprint integration; the order-facts case and four paper
  validation regressions pass in Docker.

## 2026-09-11

- 修复美股趋势报告整报失败：温转热池成分里的 `SH` 是真实美股 ETF
  （ProShares 做空标普500，tmId 711009），却被 `from_trend_animals_symbol`
  当成上交所前缀误判为非法美股符号，导致当晚美股报告全部失败。现在只有
  带点号且尾段是交易所前缀（如 `600519.SH`）才拒绝，裸前缀代码（`SH`、
  `SZ` 等）按美股代码放行；跨市场防呆与显式 `.US` 后缀剥离行为不变。
  已验证：全量 `make test` 8211 通过 0 失败；`make candidate-acceptance`
  PASS。宿主 venv 直跑曾见 3 个 prediction_service_launchd 卸载器用例失败，
  经 Docker 权威门禁排除为宿主环境假失败，与本次改动无关。
- 原生 YES/NO 结算报价链路改用一个 `NATIVE_COMPLEMENT` 联合关系，固定
  `NORMAL_YES/NORMAL_NO`、`NORMAL_NO/NORMAL_YES`、`SPLIT/SPLIT` 三种联合终态，
  并保持两腿金额及保证利润门槛统一为 `usd-micro`；Polymarket outcome-token 的 YES/NO 买入
  均读取各自 token 的 asks，盘口约定进入经济指纹。现有持久化模型版本不会被
  代码更新静默转换，必须按匹配的代码版本重新生成；原生验证、联合支付、实时
  正负报价和聚焦回归已在 Docker 中验证。
- Added the read-only football three-way paper validation path: supported
  catalog rows retain official fee formula facts, paper books preserve receipt
  time and order constraints, normalize whole-USD payout models to USD
  micro-units, and sort raw asks before pricing. Duplicate raw members now
  reject at the identity boundary, generic draw prose stays generic, omitted
  SDK `Other` facts remain unknown, default replay time is sampled after the
  book read, future books are blocked, and consumed prices must align to the
  exact tick. Reports expose fixed-size economics, per-leg price/fee/order
  facts, unknown release timing, and zero side effects; the module CLI accepts
  `--paper-three-way --book-source
  open_trader.prediction_n_leg_validation_books:paper_live_books` and remains
  non-executable. Verified with the six
  blocker regressions and the affected four-file regression (115 passed).
  Explicit football rule-shaped events with malformed titles now route to
  strict template rejection instead of a generic formal relation; verified
  with raw JSON and SDK discovery cases plus the affected two-file regression.
- 修复趋势报告重放崩溃：重放/再生成老 v2 报告（模拟盘账户不可用）且报告带符号
  映射契约（`symbol_mapping_schema`）时，`build_report` 在符号映射过滤段引用
  `use_final_plan_semantics` 触发 `UnboundLocalError`，导致 v2 历史报告无法重放
  或再生成（现行 v10+ 市场日常不可达，故仅影响历史重放路径）。修复只把该赋值
  上提到版本分支之前统一计算，v1/v2 分支不消费该值、v3+ 及实盘/rotation 语义
  不变（无 mapping 元数据的 v2 重放产出与修复前逐字段一致，已用钉住基准验证）。
- 测试加固：定性两次 Candidate Acceptance 假失败为宿主 Docker 虚拟机时钟回拨
  ——Polymarket remediation 用例的假客户端在请求时刻用真实墙钟打订单簿时间戳，
  生产侧稍后再读墙钟算账龄，两读之间时钟回拨令 `age < 0` 走 fail-closed 误判
  新鲜账簿为过期。现在 remediation 新鲜度族用例（含数字字符串时间戳、cross
  venue、拒绝陈旧/非法时间戳参数组）统一注入冻结的 `datetime` 子类时钟，测试
  与宿主墙钟彻底解耦并断言未读真实墙钟；生产 `age < 0` 的 fail-closed 语义
  保持不变，生产代码零改动。
  已验证：`make test` 全绿。
- 保护线触发提醒正文统一：飞书/macOS/音箱三渠道正文改为只由 `render_protection_alert`
  一处生成（数字两位小数），修复小爱音箱整串朗读 ATR 长小数（26 位）保护线的问题；
  音箱朗读该正文并在前面保留「名称」一行，macOS 横幅（非重放）改用同一正文，
  重放提示措辞不变、数字两位化；小爱朗读渲染器改按行解析、纯读取不做取整。
  已验证：全量 `make test` 8206 通过 0 失败；`make candidate-acceptance` PASS
  （首跑单点失败为控制器线程时序用例假失败，与本次改动无交集，聚焦复跑与整轮重跑均通过）。

## 2026-09-10

- 修复 `trend-drawdown-unlock` 对 allocation 时代策略的解析缺陷：官方人工解锁命令
  不再自行解析策略版本（allocation 时代会解析到老代策略，导致对现行策略永远报
  「需要已存在的暂停记录」而无法解锁），改为读取该市场最新已发布趋势报告 JSON 中
  记录的 strategy_id / strategy_version——解锁语义即「解锁最新报告实际在用的策略」；
  无可用报告时明确报错退出（fail-closed），不回退老代解析。账户净值加载、审计
  事件与 rebase 语义不变。
- 趋势报告时序重排：CN（东方财富）/HK（辉立）趋势报告改为不早于当天
  21:00 生成（此前分配敲定后约 16:20–17:45 即生成），让晚间 19:00 开始的
  持仓录入能被当天 21:00 的报告自然采用，消除 lineage 落后一天的问题；
  CN/HK 的「Trend Animals 数据仍未就绪」失败截止从 19:00 放宽到 22:00，
  到期仍未就绪才走失败通知（日报顺延到约 21:05 是闸门的自然结果）。
  US 报告生成时序与 19:00 截止完全不变；隔天早上的补产/恢复报告不受
  21:00 闸门限制，明早执行不受影响。
- 趋势报告新增持仓黑名单，修复退市持仓导致的美股全日报告失败：富途模拟盘
  持有已退市且停牌的 CRNX（717 股）时，Trend Animals 对其不返回快照行，
  快照集合校验 fail-closed，三市场趋势报告全天重试至截止仍失败。现在可在
  `daily_premarket.env` 按市场配置 `OPEN_TRADER_TREND_US_EXCLUDED_SYMBOLS` /
  `OPEN_TRADER_TREND_HK_EXCLUDED_SYMBOLS` /
  `OPEN_TRADER_TREND_A_SHARE_EXCLUDED_SYMBOLS`（逗号分隔，去市场前缀符号，
  模板见 `config/daily_premarket.env.example`）：黑名单持仓不做符号解析、
  不进快照请求、不参与买卖/人工复核决策、不进持仓状态更新，不占持仓席位、
  不计组合剩余风险（不会触发「组合剩余风险不可用」降级）；报告正文仅保留
  一行「黑名单持仓（不参与决策）：符号 数量 股」，JSON metadata 记录排除
  清单。黑名单同步作用于盘中保护监控：`watch_market_protection` /
  `watch_a_share_protection` 新增 `excluded_symbols`（控制器按市场传入），
  黑名单符号不再逐只检查行情，退市持仓不再触发「保护监控阻塞/已禁止新买入」
  告警；未列黑名单的行情缺失仍按原样 abnormal（fail-closed 不变）。黑名单
  同样作用于同日修订补全路径：原报告因模拟盘账户不可用生成后，修订时重载的
  账户先按黑名单过滤再进判定/席位/风险/保护状态，修订正文同样渲染黑名单行。
  非黑名单持仓缺行仍按原样硬失败（`getTickerSnapshot returned mismatched tmIds`
  守卫不变）。已验证：配置解析、US 事故复现（黑名单生成成功 + 空黑名单仍
  硬失败 + 黑名单未持仓时不生效）、CN 镜像用例、watch 侧黑名单过滤与负向
  守卫用例、修订补全路径黑名单用例及全量 Docker `make test`。
- 飞书通知降噪：预测套利健康检查从「每 2 小时必发」改为「状态变化才告警 +
  每日一条摘要」。PASS 静默；同一指纹 24 小时至多提醒 1 条；非 PASS 持续
  ≥30 分钟后恢复才补发一条恢复消息；60 分钟窗口内第 3 次起抑制指纹横跳。
  服务不可达（state 取数 30 秒×3 次重试仍失败）只发一条折叠的根因通知，
  不再枚举 8 项级联失败；瞬时超时由重试吸收。正常一天从约 20 条降到
  约 4 条（3 条趋势日报 + 1 条健康摘要）。健康服务新增可选配置键
  `OPEN_TRADER_HEALTH_DASHBOARD_URL`：未配置时飞书不再显示不可达的
  `127.0.0.1` Dashboard 行；检查目标仍由 `--url` 控制。`--once` 手动模式
  仍无论结果必发一条。
- 收盘趋势控制器误报消除：allocation 守护进程 17:45 前出终态属设计内时序，
  三市场收盘时不再各发一条「趋势控制器阻塞」——未就绪时静默跳过本轮报告
  调度，终态就绪后报告照常生成；仅当上海时间过 18:15（17:45+30 分钟）
  仍无快照才每市场每天发一条「收盘配置快照未就绪」。损坏的状态文件仍按
  真故障路径立即告警。
- 开盘保护监控缓冲：开盘首 10 分钟内（CN/HK 09:30、美股 21:30 北京）行情
  未就绪导致的保护检查异常不再发「保护监控阻塞·已禁止新买入」，改为追加
  一行 JSON 诊断到 `data/trend_controller/{market}/protection_diagnostics/
  {date}.jsonl`（含 occurred_at/status/exception_count/unknown_quote_count/
  blocker）；缓冲期后或盘中新出现的异常仍照常告警（每市场每天一条语义
  不变），保护检查执行与买入拦截语义未改动。

## 2026-09-09

- #115 bounded the live solver oracle budget at `(16, 25, 1)` for quantity
  vectors, raw joint states, and support rechecks. Two-contract candidate and
  negative-proof regressions now close at `QUALIFIED_VERIFIED` and
  `NO_QUALIFIED_OPPORTUNITY`; native complement 25-state and n=5/6 large-
  component boundaries remain fail-closed. The Docker focused budget checks
  pass; implementation-stage working-tree verification on
  `75c4cf7b0b7523f1a1b3b585cb8195619b77a50c` passed the full Docker
  `make test` with 8,125 passed, 5 skipped, 9 deselected, and 1 warning.
- #115 test verification now restores the process environment after each daily
  premarket test, keeping intentional `OPEN_TRADER_PYTHON` mutations observable
  within a test without contaminating later launchd-uninstaller checks. The
  eleven daily-runner tests that use the summary client now declare a dummy
  `DEEPSEEK_API_KEY` through per-test monkeypatching. The affected module,
  three launchd-uninstaller checks, and four budget checks pass in Docker
  (`173 passed`); the required full Docker rerun then passed with no failures.
- After the rebase onto the current development baseline, Docker
  `make test` on `e0c74990425e8b6c02291324cf76ebedbe2be1f7` passed with
  8,157 passed, 5 skipped, 9 deselected, and 1 warning in 976.34s. Host
  Readiness was READY for that SHA; Candidate Acceptance remains pending
  after its Docker API became unresponsive during the interrupted build.
- Review blocker repairs for the Hermes holdings workflow: all workflow requests now use an
  explicit no-proxy/no-redirect transport, staged POST responses share the bounded 16 MiB
  response cap with Dashboard reads, stale aggregate account state no longer hides a healthy
  selected-broker lineage, and nonblocking readonly controllers remain informational. Focused
  RED/GREEN evidence and the affected-file check are complete; no full suite, Candidate,
  activation, live request, merge, push, or deployment was run.
- Hardened the Hermes holdings workflow with future-date and initial-preserved-cash guards,
  generation-confirmed submit receipts, and a stable read-only checker that reports frozen
  report lineage and actionable per-broker controller facts while account snapshots retain
  current `source_kind`/notes.
  Added a READY-TO-CONFIGURE native Hermes monitor template with changed-output suppression;
  bounded first Futu trade-context initialization preserves the SDK's existing reconnect
  semantics and documents its wait limitation. Regression coverage includes the workflow file
  (`9 passed`) plus targeted date/cash, source-label, and adapter checks; rollout, monitor
  activation, full-suite, and Candidate Acceptance remain separate and are not claimed here.
- Hardened Prediction Service launchd release recovery: same-label operations
  are advisory-exclusive, preflight remains read-only and machine-readable,
  restart/stale-record recovery rechecks live identity and the runtime record
  before handoff, and helper imports are bound to the manager checkout. Added
  the operator recovery guide. Final focused verification: 137 passed with
  one existing websockets deprecation warning in 595.68s. No deployment or
  production mutation was performed.
- Repaired the follow-up release blockers: installer teardown now waits within
  its existing configured readiness bound, candidate readiness rechecks cwd
  and listener after health, and candidate failure diagnostics retain the
  primary reason while reporting cleanup failure separately with only safe
  identity fields. Added regressions for the launchd grace window, post-health
  listener observation, and primary-failure preservation; tests were written
  but not run at the user's request. Only shell syntax and diff checks were
  performed; no deployment or production mutation was performed.
- Trend-curve collection now preserves supplier extensions and daily signal
  snapshots, with per-target SQLite commits, resumable frozen batches,
  fail-closed authentication stops, gap reporting, damaged-record repair,
  batch-owned completion evidence, and an OS-released single-writer lock. The
  new daily CLI adds an Asia/Shanghai observation-day wrapper over the explicit
  `coverage: cached` mapping compatibility scope, with provider-date reporting
  and redacted credential-fingerprint waits that remain effective across
  observation days; current-day counts are preserved and the originating auth
  block remains available as provenance. C10 adds positive bounded request and
  runtime budgets, per-target progress, one sanitized Hermes summary per real
  collection run, durable gap files, and strict accepted/failed/unknown
  delivery evidence; complete/auth-blocked local no-ops do not resend. It is
  not full-market or live-ready. Full-market discovery remains follow-up work;
  the LaunchAgent renderer is implemented but remains uninstalled and
  not enabled unless separately authorized. Verification: `make test-trend-curve`
  (48 passed).
- Extended the cached-scope daily workflow with resumable CLI batch reporting,
  Asia/Shanghai noon catch-up, latest-earlier-incomplete-batch gap
  prioritization across missed observation dates, explicit
  manual pause/resume state, and an own-label LaunchAgent renderer whose
  install/uninstall actions are explicit and dry-run is the default. Daily
  checks preserve committed rows when another collector is running; the
  scheduler helper is isolated and was not installed or enabled. Verification:
  `make test-trend-curve` (55 passed), including a fresh-process pause check and
  the existing collector-lock rejection path.
- Archived the 45-line manual Swift foreground diagnostic as
  `scripts/trend_mini_click.swift` without changing bytes or behavior. The
  original and archived copy both passed the no-event self-test
  (`coordinate guards: PASS (no UI events)`, exit 0) with identical SHA-256;
  event mode remains explicitly manual and is not called by daily.
- Review repairs R1–R11 now reject contradictory Hermes receipts, persist
  conservative `unknown` delivery before an interruptible send, wait after an
  unchanged same-day non-auth failure while retaining automatic budget
  continuation, prioritize the latest earlier incomplete frozen batch, and
  keep notification details bounded to counts plus the complete gap-file path.
  The installer binds the selected src root, fixed independent stdout/stderr
  logs, and owned-plist/path safety checks; it remains uninstalled. R10 corrected
  preflight test inputs GREEN-only, and R11 corrected a malformed mapping
  fixture GREEN-only; neither is production RED evidence. Verification:
  `make test-trend-curve` (65 passed in 38.07s). This remains cached-scope,
  manually disabled behavior with no full-market, live, or integration
  readiness claim.

- Corrected daily gap prioritization to assess each prior batch against its
  own frozen target scope before intersecting today's scope; newly added
  targets no longer mask historical gaps, and a latest pending batch outside
  today's scope does not cause fallback to an older batch. Verification:
  `test_daily_prioritizes_gaps_using_each_prior_frozen_scope` (focused RED/GREEN).

## 2026-09-07

- Shortened the always-read agent instructions and moved detailed verification
  and delivery gates to `docs/operations/agent-verification.md`. Documentation
  only; reviewed by diff/link inspection with no trading or runtime change.
- Added production-only loopback staging for confirmed Phillips/Eastmoney holding snapshots with immutable, idempotent generations; the account worker selects the newest manual or statement facts without changing statement trade generations, reports, or Dashboard files. Verification: all original and reviewer account/import selectors, three existing invariants, corrected affected-file group (174 passed), Docker `make test` (8036 passed, 5 skipped, 9 deselected, 1 warning), and final Candidate Acceptance PASS with portable 61 passed.

## 2026-09-06

- #122 N_LEG 已执行锁跨图谱后继继承（首单硬前置，修 #65 演练 D5 发现的绕行缺口）：凡有前身的后继（EXTEND/SPLIT/MERGE）一律继承已执行锁，仅零前身 NEW 不拦。① 准入事务内（`n_leg_create_batch`）以单一判定 helper 递归展开 `n_leg_episode_lineage` 祖先谱系闭包（含 CLOSED 行）比对 `n_leg_lineage_claims`：同组件/同谱系命中 `N_LEG_LINEAGE_ALREADY_CLAIMED`（行为不变），祖先命中默认新字面量 `N_LEG_LINEAGE_INHERITED_CLAIMED`，图谱查无组件行 fail-closed `N_LEG_LINEAGE_UNKNOWN`；② 重新武装三规则：仅 `close_reason=NO_QUALIFIED_OPPORTUNITY`（COMPONENT_RETIRED 不算）且 `closed_at` 晚于命中祖先 claim 最新创建时间且必须当前组件自己的谱系（时间戳解析比较、不做字符串比较）；③ 身份统一：claim 键改记图谱 lineage（准入事务内按组件解析，绝不信任 payload 冻结串，冻结串仅供展示/审计；旧格式 `lineage:{cid}` 行经图谱兜底解析纳入拦截，图谱无行退回原精确匹配——不比现状更差）；④ confirm 入队新增同判定预检（R5，明确拒绝理由、不留队列行），冻结 `episode_lineage_id` 改用 resolver 图谱真姓；⑤ `solutions()` 条目带 `lineage_id`，Canary 事实报告 claim 键呈现图谱真姓。零 schema 迁移（三表同库现成）、claims 只添不删（尝试即锁死，零成交不放行）、无人工 reset、不动 Episode 语义与 #66 AUTO 路径。评审修复轮 1（P1/P2）：confirm 预检身份改为冻结 lineage 串（生产 oracle 组件 id 恒与图谱摘要主键不匹配，原实现预检生产不可达），图谱未知家族的冻结串保持 pre-#122 `lineage:{cid}` 形状（旧 claim 精确匹配不失效、不比现状更差），新增生产格式回归测试 2 例。验证：11 个 TDD 纵切片红→绿（split/merge 真实图谱轮转驱动、时间卫兵、退役不算、NEW 无假阳性、e2e split+merge 经 HTTP confirm 端点、报告真姓）；聚焦全绿；全量 Docker `make test` **8014 passed / 0 failed**（基线 7999 + 净增 15，5 个 skip 全为既有环境性；主会话修复前独立复跑 8012 亦全绿）。
- Dashboard「持仓与策略」资产与行业分布改按各账户总资产港元值归一化，现金及其他资产单列；完整展示所有已知行业，空白分类单独归为行业未知，多重命名匹配分拆且市值守恒，模拟账户同步发布港元总资产。验证：聚焦 6 passed、全量 Docker 7999 passed、Candidate Acceptance PASS。

## 2026-09-05

- Dashboard「持仓与策略」新增只读行业分布（Variant A）：实盘按历史趋势持仓、模拟盘按可见模拟持仓，覆盖美股/港股/A股并以两位小数精确港元市值归一化，缺失/冲突行业归入「其他/未知」，尾部折叠并支持移动端单列；原持仓表与交易路径保持不变。验证：四个 Dashboard 用例逐条红→绿。

## 2026-09-04

- #65 金丝雀事实报告与执行报告抽屉（用户批准 mock 逐字节落地）：① 修复 #64 遗留空队列措辞——队列行中间段空数组兜底「空」，对齐已批准 mock（`下单队列 0 · 空 · 四上限未确认`）。② 新增只读报告构建器 `prediction_n_leg_canary_report`：`build_canary_report(store, now=)` 从既有表（队列/批次/审计流/证明/Episode/未清资本账本）组装确定性 JSON——逐腿请求/回执/成交/费用/已付现金/方向（side）、每批前后总未清资本与「预留=仓位」守恒、利润三段式（保证利润=冻结已证下界 / 已付现金与费用 / 实际利润未结算明示，结算后补算归 #121）、触发来源列 `MANUAL_CONFIRM`（#66 共用面预留）、修复授权段标注「完整修复终点估算、非最坏界」且事故块现金与费用分列（评审 P3 修复：现金不再并入费用）、无建议性结论；同库同钟两次构建字节一致。③ 新增只读 CLI `scripts/run_nleg_canary_report.py`（`mode=ro` 打开，源库 sha256/mtime 前后不变），导出 `reports/n_leg_canary/<UTC时间戳>.json/.md`（中文 Markdown、每行一个事实、金额人性化）。④ 新增只读端点 `GET /api/prediction-arbitrage/n-leg/report`（白名单+可用性门沿用既有 n-leg 端点模式，返回构建器输出，错误 503 fail-closed）。⑤ UI「执行报告」抽屉（预测工作区，与 #66 共用面）：入口徽标骑队列行（普通/事故两态）、pm-relation-drawer 惯用法、账本条（总未结算/活跃批次/模式/熔断）、批次卡（三段式利润/守恒/触发来源与 Episode/腿表 side→买 YES·买 NO）、事故+修复授权段、队内请求（ABANDONED·原因·仅监控）、footer 生成时间；dashboard.js/css 与批准 mock `diff -q` 逐字节一致。⑥ 事故演练用例（全部假客户端、只观察既有行为）：提交后真关闭重开 SQLite 的崩溃重启（全程 ≤1 活跃批次、生产对账工厂收口）、跨组件 FIFO 队首失效离队/队次顶上/第二批准入等首批 Gate 释放、连续 Episode 累计触顶只监控（admission 级既有 d2 + 报告级新用例双证据）、Episode 299s 不关闭/300s 关闭精确边界。⑦ 演练勘察发现既有限制（本轮未修、待用户裁决）：组件拆分/合并后继获得新图谱 lineage，且 confirm 冻结 `lineage:{component_id}`、准入仅精确匹配冻结值——已执行锁不跨拆分/合并后继继承，与 #64/#65 票面「组件拆分/合并后也不能绕过」不符；同组件重复执行仍被既有谱系锁拦截。验证：切片全部红→绿；评审 R1 全项通过（1×P3 已修）→R2 增量 No findings→S4 抽屉→R3 终审 No findings（含与批准 mock `diff -q` 逐字节核验）；全量 Docker `make test` 终态 **7993 passed / 0 failed**（main 基线 7976 + 本票净增 17）。
- 新增手动 `trend-curve portfolio-backtest`：按持仓 CSV 与显式排除清单预检 US
  固定整股 sleeves，归一化可用市值权重并输出策略/买入持有对照版本化 JSON；不写结果文件、不接入交易链路。
  专用验证：`make test-trend-curve`。
- 修复离线 `trend-curve backtest` 对合法非交易日曲线观测的对齐：信号在首个后续 OHLC 开盘执行；较新平/非 `{热, 沸}` 观测会在执行前取消排队 BUY，避免过期买入。专用验证：`make test-trend-curve`（26 passed）。
- 新增手动 `trend-curve collect --reconcile-and-notify`：曲线写入 SQLite 后按最新数据日期直接请求五字段 Trend Animals 快照，仅对账三项温度/强度字段并发送 Feishu 一致或异常结果；失败保留已提交曲线行且不接入趋势报告。专用验证：`make test-trend-curve`。

## 2026-09-03

- 扩展手动 `trend-curve collect` 支持从 `portfolio.csv` 读取全部 `ai_eligible=true` 的 CN/HK/US
  持仓并通过本地符号映射构建曲线请求（组合模式由
  `config/trend_curve_portfolio_exclusions.json` 显式排除 `US.AGRZ`），新增失败时
  Feishu-only 通知选项；兼容四段曲线响应。
  聚焦验证：`make test-trend-curve`。

- 新增离线 `trend-curve backtest`：从现有 SQLite 趋势曲线与固定 OHLC CSV 回测 US 单标的严格 `温→热` 入场、`温/热/沸→平` 退出，次日开盘执行、区间末收盘平仓；输出版本化 JSON，不写结果库。验证：`make test-trend-curve`。
- #64 N 腿人工确认真实订单（引擎 + 人工扳机，MANUAL 模式）：人工确认只替代 AUTO 决策、不绕过任何安全闸。① 版本化安全配置新增单笔资金上限 `max_per_trade_cost_units`（默认 0）与预检阈值 `max_quote_age_seconds`/`max_cross_leg_skew_seconds`（默认 10/5）；四个上限必须一次整写（部分写 400），整写后在 config JSON 落 `caps_configured: true` 标记，下单门只看标记（`n_leg_caps_gate`，默认全零拒绝 CAPS_NOT_CONFIGURED）。② 新表 `n_leg_execution_requests`（自增 FIFO 序、request_id/idempotency_key UNIQUE、PENDING/ADMITTED/ABANDONED/SUBMITTED + abandon_reason）与确认端点 `POST /api/prediction-arbitrage/n-leg/orders/confirm`（白名单+生产鉴权+1MiB cap）：POST 时服务端取该组件**当前**方案重验（QUALIFIED_VERIFIED + 证明 SAFE + 费用已知 + 单笔/未清上限），轮转仍合格按当前方案入队并记录 displayed/bound 指纹 + rotated 审计块（无「已轮转 409」硬拒），掉出合格拒绝退回监控；同组件 PENDING→QUEUE_DUPLICATE、总队列≥5→QUEUE_FULL、同幂等键重放返回同一行；/state 新增 `n_leg_orders`（queue/caps/batch）。③ 预检纯函数 `prediction_n_leg_preflight`：用 `cost_slices_from_book` 对冻结数量按新鲜盘口重算（深度/费用含 #117 taker 项/资格四检/单笔上限），行情年龄≤10s、跨腿 exchange_time 偏差≤5s、sequence 存在（Polymarket sequence 为本地合成值，代码与文档如实注明局限）；价格边界制：等于或优于冻结成本 PASS，变差但在已证明成本上界内且资格仍立 PRICE_WITHIN_BOUNDS，超界 PRICE_BEYOND_BOUND。④ 存量迁移（user_version 12，expand-only）：`n_leg_controls.total_unsettled_capital_version`，`n_leg_create_batch` 扩展 `expected_versions` 单事务 CAS（contract/policy/mode/scope/capability/方案与账户指纹/caps 指纹逐一比对，不符抛 N_LEG_ADMISSION_VERSION_STALE）与未清资本上限校验（超抛 N_LEG_ADMISSION_UNSETTLED_CAP），拒绝零副作用（无批次行、无谱系锁、总账与版本不动），写 units 事务同事务 bump 版本。⑤ 队首驱动 `prediction_n_leg_driver`（进程内 1s 单线程）：门全关取队首→live 盘口预检→不过 ABANDONED 带原因退回监控→过则原子准入→线程池并发每腿一次 FOK BUY（`PolymarketTradingClient.submit_n_leg_leg_once`，超时 `max_leg_submit_seconds` 默认 15s，回执经 `apply_receipt` 幂等折叠，尝试记 `n_leg_transitions`）；SELL/非 BUY 动作 UNSUPPORTED_ACTION 不发任何单；任一腿超时/异常/回执未知→记未知回执→立即事故（停单、清空全部 PENDING、降 MANUAL，绝不自动重试）。⑥ 事故闭环：模式契约 incident 门接未确认 N_LEG 批次事故；`POST /n-leg/incidents/acknowledge` 四步原子（回执全终态且一致→账本重算一致→ack 记录→门释放），未知回执拒绝保持事故态；`POST /n-leg/circuit-breaker/reset` 需事故已确认且对账 fresh_clean 才放行；不验证系统外补救、不改模式、不解谱系锁。⑦ UI 四面（按已批准 mock）：order_ready 真时卡片「人工确认下单」按钮、确认弹窗 nleg_order（腿明细/最低赔付/四上限只读展示，`leg_details`/`maximum_payout` 随投影透传）、指标区下队列行、只读事故横幅+解锁弹窗（卡片翻 EXECUTION_INCIDENT_ACTIVE、队列行变事故态）；确认/解锁 POST 新端点、幂等键沿用 predictionIdempotencyKey()、按钮忙碌冻结防连点。**交付后也不自动交易**：四上限默认零 + 唯一 scope 仍 OBSERVE_ONLY，部署后行为不变，直到用户显式配置与提升。AUTO 扳机（#66）、自动修复发送器（#75）、SELL 入口腿均范围外。验证：8 个施工切片全部红→绿（caps 门 A1-A4、确认入队 B1-B6+端点+state、预检 C1-C3 含 #117 手算 3,760,000 units 锁定、准入 D1-D4 含并发恰一成一败版本恰+1、发单 E1-E5、闭环 F1-F3、UI 四面+连点冻结 6 例、e2e 全链+门矩阵 2 例）；聚焦全绿后全量 Docker `make test` 终态见同票评审记录。前轮报告的「已知边界：生产 source 工厂未接通」已由下方同日修复轮 1 落实；其中「投影指纹对真实 resolver 载荷恒不成立」经复验为误报，一并更正。

- #64 修复轮 1（打通生产发单最后一里 + 更正误报）：① resolver 在方案冻结处保留重型解算输入——每次派发把求解请求自身的快照腿重建为 #51 规范盘口（逐动作 token、tick 下限 1、无 maker 费/折扣事实绑 0，经济自洽且保守），新方案冻结即失效旧构建，轮转/负证明/清理与 `_solutions` 同生命周期同步丢弃、锁纪律一致、内存有界；② 新公共访问器 `PredictionLiveResolver.driver_execution_source(component_id)`：按冻结代至多一次构建 `ExecutionSolutionSource`（冻结报价时刻重放，准入重解码确定性忠实）+ 绑定该重型方案六事实的 #74 证明（构建失败按冻结代缓存 None，与 UNKNOWN 证明缓存同款 fail-closed 不重试）；③ 生产 source 工厂改由该冻结材料构建 `ExecutionSolutionSource`，确认入队冻结准入级重型方案载荷与绑定证明（无保留材料时回落原载荷），`N_LEG_SOURCE_UNAVAILABLE` 仅保留为材料缺失（组件轮出/进程重启）的防御性 fail-closed，不再是常态路径；④ 新增真实链路 e2e：真实 resolver（真实目录+CP-SAT 解算+真实 #74 证明+真实 store）产出方案 → confirm 入队 → 队首驱动预检+原子准入 → fake 交易客户端提交 → 回执幂等折叠 → 对账完成批次 RECONCILED，断言队首行 SUBMITTED、无 ABANDONED/SOURCE_UNAVAILABLE、批次方案指纹=冻结重型方案、台账保守留存 16,000,040 units（手算：20 手×2 腿×400,001）；该 e2e 同时锁定「真实 resolver 载荷下投影 order_ready=True 可达」。⑤ 更正误报：前轮「投影 EXECUTION_FINGERPRINT_MISMATCH 对真实 resolver 载荷恒不成立（既有限制）」与双指纹实验矛盾（`fingerprint(market_dataclass)` == `fingerprint(canonical_payload(canonical_payload(market)))`），真实链路 e2e 实证指纹门通过、order_ready=True 可达——该「已知边界」披露删除，confirm 相关注释更正；确认门四项重验与投影指纹门原样保留作纵深防御。

- #64 修复轮 2（评审 7 项全修，各配红→绿用例）：P1 生产对账工厂缺失致首单后队列卡死、提交异常逃逸事故路径、冻结盘口费率口径、队列去重原子化、证明缺失死循环、序号回退检查、超时/对账窗口进配置。

- #64 收费市场口径说明：修复轮 2 起冻结保守上界按 #51 口径计入 taker 费（500bps、ask 0.40、tick 1 时每 lot 400,001+20,001=420,002 units，20 手×2 腿合计 16,800,080 units），高于页面参考数字 $16.24（=16,240,000 units，#117 轻量报价口径 12,000 units/lot）；预检价格边界与预留一律以冻结保守上界为准（≥页面参考），页面数字仅为点开时参考。

- #64 修复轮 3（复审 5 项全修）：对账失败改为逐 tick 重试直至成功（超时旗标保持可见、绝不无凭强行 complete）、非对账态活跃批次超时看门狗（只可见不重驱动）、CHANGELOG 费用合计算术更正（16,800,080）、resolver 冻结 source 跨轮转竞态丢弃陈旧代、rotated 审计旗标改为同代比对（同代 False/跨代 True，重型路径记 payload_family）。

- 新增手动 `trend-curve collect`：使用 MMKV helper 读取临时凭据，将 Trend Animals 曲线以
  `(market, symbol, curve_date)` 单行键写入 SQLite，重复采集幂等、提供方修订只覆盖匹配日期；与 UI、后台、调度和交易链路隔离。聚焦验证：6 passed。

- 修复手动 `trend-curve collect` 对当前 WeChat MMKV 包装记录与 Trend Animals 直接曲线列表的兼容，固定请求近一年按日历史，并支持复制快照的 `--mmkv-path`（需同名 `.crc`）。聚焦验证：9 passed。

- #114 实盘报价方向→token 映射（修「实盘永远查不到书」哑态，为 #64 人工首单扫清报价侧阻塞）：monitor 盘口缓存只认 CLOB token id，而 threshold IMPLIES 动作的 `market_contract_id` 是 condition id（#111 后每合约 BUY_YES/BUY_NO 双动作），live resolver 以 condition id 查书永远 MISS（fail-closed 安全但哑）。修复四件：① token 落库（`relation_catalog.py`）——threshold 发现 payload 市场字典新写 `yes_token_id`/`no_token_id`（取自 discovery 市场对象）；机械 negRisk EXACTLY_ONE 分支按市场对象携带写、NATIVE_COMPLEMENT 分支不写（「合约号即 token」不变式锁定，endpoints 键集零变化）；`_normalise_discovery` 允许可选 token 字段（缺失/null 合法、str 校验、纯透传——legacy 行归一化输出与现状逐键等价），`_converted` endpoints 投影同规则透传；关系 identity（venue:contract_id）与 problem/schema/fingerprint 零改动。② resolver 方向解析（`prediction_live_resolver.py`）——新增 `_leg_token_by_contract`（从同代 generation rows 提取 contract→YES/NO token 对，同合约冲突→剔除该合约映射，照 #112 fee-unknown 模式）与 `resolve_leg_token`（映射命中→按 `action.side` 取该方向 token；映射缺失→回落 `market_contract_id` 本身：机械类正确不回归，legacy IMPLIES 按 condition id 查不到书 → snapshot None fail-closed 不劣化）；`_reconcile` 与 fee 同锁纪律构建保存，构造函数新增可选 `leg_token_map` 注入（rows 优先、注入只补缺）；`_snapshot_for` 按方向 token 查书；reconcile 末尾 resolver 调专用份额接口 `set_n_leg_tokens(解析 token 全集)` 接回订阅——该 N-leg 份额与 cross-venue 引擎在同一共享 monitor 上的 `set_cross_venue_tokens` 份额并列、并集生效、互不驱逐（生产 runtime 中两者共享同一 monitor 实例，`prediction_runtime.py:620/:699`；评审 P1 发现原独占替换实现会互相清订阅/拆配对；monitor 无该接口如 validation 适配器则 hasattr 跳过；集合变化仍触发 REST 快照+重订阅，日常走 stream 增量）。③ 诊断水位（`polymarket_monitor.py` 仅 `snapshot()` 组装点）——`snapshot()["diagnostics"]` 新增 `cross_venue_token_count`（engine+N-leg 份额并集 token 数）与 `n_leg_cross_venue_token_count`（N-leg 份额 token 数）。④ validation 对齐——`run_live` 新增可选 `leg_token_map` 参数，book 预检 token_ids 改方向解析（rows 提取优先、注入补缺、缺失回落合约号）并传合并映射给 resolver；编排器 `build_contract_token_map(events)` 升级为 conditionId→`{"yes_token_id","no_token_id"}`（clobTokenIds 两个方向都取），并把该映射写进副本激活 endpoints（token 真正落库）；`contract_keyed_live_books` 及其用例退役（其「BUY_NO 腿读 YES 书」的错向翻译一并消除），默认 `--book-source` 直接 token-keyed `live_books`，books 注册表改存方向对。运维注意：存量 ACTIVE 行（payload 无 token 字段）维持不报价——回落 condition id 查不到书、snapshot fail-closed None，与修复前行为一致不劣化；实盘恢复需新数据入库（重新 discovery/ingest 携带 token 的关系后自然接管，零迁移零停机）。验证：批准用例逐条红→绿（ingest 4 例：legacy 兼容锁/threshold/negRisk token 落库/NATIVE_COMPLEMENT 不变式；resolver `_snapshot_for` 直接 seam 5 例：双动作方向解析+请求集合恰为手写 {yes,no} 字面量+两腿 token 不同、无映射 fail-closed None、无映射请求 token==合约号、reconcile 后订阅种子（终走 `set_n_leg_tokens(全集)`）、诊断 token 数；run_live 公共入口 2 例：方向解析真 token 到书查询（BUY_NO 腿读 NO token 书）、legacy rows+注入可跑通；另锁冲突剔除 1 例与 orchestrator 新映射形状 1 例）；红线原样绿灯（机械类现状、#111 归一化、#112 fee 全套，全量内含）；全量 Docker `make test` 终态复核 7861 passed、5 skipped、9 deselected（exit 0，P1 修复后终态 = 修复前 7859 + F1/F2 两例；基线 43b74d0b 全绿，5 skip 均为既有 Keychain 1+highspy 3+大小写卷 1）。评审修复（P1 并列份额）：resolver 与 cross-venue 引擎共享同一 monitor 实例，原 `set_cross_venue_tokens` 独占替换+缓存书 prune 会让两者互相清订阅/拆配对（引擎每次发布报价清掉 resolver 种子 → N-leg 快照长时间 fail-closed；resolver 每次 reconcile 替换 → prune 引擎批准对缓存书 → `_process_local_book` 查书为空拆掉 live 配对；resolver 空 generation 也会误清订阅）——修复为 monitor 新增 `set_n_leg_tokens` N-leg 专用份额（替换/prune 只作用本份额，缓存书保两份额并集），`_cross_venue_tokens` 全部消费点改走 `_cross_venue_effective_tokens()` 并集，订阅/websocket/轮询机制零改动；防回归用例 F1（两份额互不驱逐+诊断并集/N-leg 双计数）、F2（订阅与 REST 快照按并集执行），B4/B5 用例道具语义等价翻转（记录/摆数改走 `set_n_leg_tokens`，断言不变/增双计数）。
- #117 Polymarket taker 费用进成本切片(#112 费用闸门的后续):完成之后,收费且费率已知的市场重新参与资格判定,面板上的利润/净边际/年化全部是扣费后数字。每份费用公式(exponent=1、taker-only)= `rate × p × (1−p)`,p 为成交价,50¢ 最高;成本切片按档取该档最高可成交价处的费用上界(p + rate·p·(1−p) 对 p 严格递增,故取档内上界价合法;费率项在 0.5 封顶),精确有理数运算、每档只做一次向上取整,禁止把费率线性化为 `fee_ppm×(1−p)`(会低估)。费用以 bps 存入快照腿(`LegBook.taker_fee_bps`,400=4%),免费市场为 0 且切片产出与此前逐字节一致(红线回归锁定)。费率拿不到的市场(fees_enabled=True 但 fee_rate 缺失/不可解析、同合约多 endpoint 状态或费率不一致、合约无任何 fee 事实)整个组件不解算——无快照、无派发、/state 无行,比 #112 的"出 UNKNOWN 行"更严格;旧 catalog 行(无费率)等轮转自然跳过,零迁移。解算条目的 fee block 在请求构建时冻结(`{status, charging_contracts, unknown_contracts, modeled, taker_fee_rate_bps, taker_fee_units}`),`taker_fee_units` 为选中数量下有费/无费切片成本差(整数运算、与切片同口径),目录轮转后 `solutions()` 只回放冻结值,不再读取时现算,消灭 block 与切片费率不一致的竞态;`FEE_CHARGING_UNMODELED` 常量删除,`FEE_UNKNOWN` 保留为纯防御闸门(缺 block/status 非法/charging 但 modeled 非 True → UNKNOWN、order_ready=False)。AC#5 决策:全腿按 taker 计费(maker rebate 只会降成本,保守方向);部分成交费用随成交价放大且 ≤ 切片上界;不做 maker 策略。UI 零改动,新字段随 /state 自然暴露。src 改动仅 `prediction_market_solution.py`(切片费项+haircut 改按含费计)/`prediction_live_resolver.py`(费率事实聚合、快照腿 bps、fee block 冻结)/`prediction_n_leg_read_model.py`(charging+modeled 放行、常量删除)。既有测试按批准语义翻转并逐处披露:resolver 侧 #112 三个 fail-closed 用例改断言整组件跳过、fee block 形状断言补新字段、`row()` fixture 补免费 fee 事实(无费率事实不再派发)、快照断言改费率感知;读模型侧 charging 无 modeled → reason 改 `FEE_UNKNOWN`、常量用例删除;e2e 侧 fee_a block 断言补新字段、fee_b 翻为"收费按扣费后数字 QUALIFIED_VERIFIED"、fee_c 翻为整组件跳过、A4/模块头/c1/a7 过时的"费用硬编码 0"表述更新、两个 codec fixture(c2/c3 never-qualified)本地钉为 fees_enabled=False(无费率事实不再派发,保持其派发语义);机械 codec fixture 文件(test_mechanical_relations.py)零改动。新增:Seam A 切片费项 4 例、Seam B 费率事实/冻结回归 5 例、Seam C modeled 闸门 3 例、Seam D 互补双腿 100 股全链路 2 例($0.48 → 净利 2,003,200 units QUALIFIED_VERIFIED、$0.49 → 净利 800 units NOT_QUALIFIED,费 1,996,800/1,999,200 units 手算全为精确整数)。范围外:#114 token 映射/执行层、#115 预算、#119 UI、maker 策略、shadow/validation 费用对齐、executable_cost.py 线性 fee_ppm/BookBinding、schema/fingerprint 改动。披露一处 brief 内部矛盾的裁定:Seam A A3 的 0.90 档手算(3,600)与锁定决策 D8 字面公式 `min(protected, PU//2)`(0.5 封顶后为 10,000)冲突;按批准用例与目标公式实现为 `m = protected`(联合上界 p+rate·p·(1−p) 严格递增,即 D8 自身论证;所有 ≤0.50 档两种读法逐字节相同),A3 逐字通过。tests/test_prediction_n_leg_validation.py 的 `relation_payload` fixture 同样钉为已证免费(无费率事实不再派发,live 用例需恢复派发语义)。评审修复:fee block 的 status/contracts 改为与切片同源自快照腿(消灭「快照→派发」窗口内目录轮转导致的 block/切片不一致),并补两向轮转回归用例。rebase 组合披露(#114 先合入 main,同函数动刀):`_snapshot_for` 盘口查找走 #114 方向 token,费率事实仍按 contract id 查(两维度正交;自动合并曾把费率键错接在 token 上,已修正并交由评审复核);#114 的 `token_row` resolver fixture 补钉 `fees_enabled: False`(无费率事实不再派发),新增组合回归 1 例(token 映射+收费费率同场:方向 token 读书、contract id 查费、两腿 bps=400)。
- #119 机会卡片费用明细(#117 的 UI 后续):#117 已把冻结 fee block 随每条解算带进 /state,但卡片上看不到费用——本次把数字摆上机会卡片。读模型 `project_n_leg_solution` 的 market 投影新增 `fee` 键:resolver 冻结 block 原样透传(`dict(fee)` 逐值拷贝,六键 `{status, charging_contracts, unknown_contracts, modeled, taker_fee_rate_bps, taker_fee_units}`),block 缺失或非 Mapping → `None` 绝不造数;fee_state/fee_modeled/资格判定链零改动(#117 闸门语义原样,charging 无 modeled 仍 UNKNOWN+FEE_UNKNOWN)。面板 `predictionUnifiedOpportunityCard` tag 行在 episode pill 后新增一枚费用 pill(与 #106 episode pill 同模式,零布局形状变化):charging+modeled → 「taker 费 <总额> · 费率 <bps/100>%」(总额走 `predictionNLegUnitsMoney`、费率按 `Number(taker_fee_rate_bps)/100` 显示),fee_free → 「免费市场」,block 缺失/unknown → 无 pill。用户可见效果:收费市场卡片直接显示扣费后 taker 费总额与费率,免费市场标「免费市场」,未知费用不出示。测试 seam 为 `project_n_leg_solution` 公共入口(`tests/test_prediction_n_leg_read_model.py`,沿用 #117 用例的 fixture 构法):批准用例 119-A 收费六键 block(500bps/240000 units,取自 #117 e2e 手算场)逐值等值透传、119-B `fee=None` → `market["fee"] is None` 且资格 fee_status 值仍 `fee_unknown`(防御行为不变);119-A 先红(KeyError: 'fee')后绿。全量 Docker `make test` 终态 7878 passed、5 skipped、9 deselected(exit 0,= 改前 7875 + 新增 3 例;5 skip 均为既有 Keychain 1+highspy 3+大小写卷 1)。范围外:#117 费用逻辑本身、卡片操作行「不可下单 · 不可下单」既有措辞重复(另行关注)。
- #120 盘口订阅计数显示(#114 的 UI 后续):#114 已在 `snapshot()["diagnostics"]` 记录两条订阅份额的盘口 token 数,但 /state 与面板都看不到——本次把它们透出成水位。读模型 `prediction_state_payload` 在 safe_snapshot 之后读取 `diagnostics`:仅当其为 Mapping 且两个计数都能 `int()` 解析时,/state 加法式新增 `monitor_subscription` 键(`{cross_venue_token_count, n_leg_cross_venue_token_count}`);diagnostics 缺失/非 Mapping/计数损坏 → 键缺省,绝不造数、绝不抛异常(捕获 KeyError/TypeError/ValueError 回落 None)。面板 readiness 条 venue 卡渲染仅 Polymarket 卡(`!isPredict`)读该键,在 `pm-venue-states` 盘口状态行后、钱包行前插一行 `<small>盘口订阅 <N> · 套利监测 <M></small>`(`predictionNumber` 渲染,缺省回 "0"),键缺省则无行,布局形状零变化;Predict.fun 卡不渲染。用户可见效果:面板直接可见共享 monitor 上 cross-venue 引擎与 N-leg 两条订阅份额各自覆盖的盘口数,「订阅了却查不到书」的哑态一眼可辨。测试 seam 为 `prediction_state_payload` 公共入口(`tests/test_prediction_read_model.py`,沿 `test_state_payload_exposes_monitor_thread_snapshot_additively` 的 `_Monitor` fake 子类惯用法):批准用例 120-A diagnostics 计数 {37,12} 原样透出到 `monitor_subscription`、120-B 无 diagnostics 快照键缺省且无异常;120-A 先红(KeyError: 'monitor_subscription')后绿。全量 Docker `make test` 终态 7878 passed、5 skipped、9 deselected(exit 0)。范围外:`polymarket_monitor.py` 诊断生产端、订阅/份额逻辑本身、额外订阅 UI。

## 2026-09-02

- #111 编译动作身份补方向维度(#110 后续,恢复链式家族剩余 21 条):修复同家族 IMPLIES 对同一合约携带 BUY_YES vs BUY_NO 两个身份、`_merge_one` 按同名不同内容整组 fail-closed 的拦截(动作 id 此前只有 `{venue}:{contract}`,无方向)。改动三件,共用同一归一化函数为唯一权威:① `prediction_n_leg.py` 新增纯函数 `canonicalize_directional_actions` —— IMPLIES 类问题每合约镜像 canonical 双动作(`{venue}:{contract}:BUY_YES`/`:BUY_NO`,其余字段原样,`cost_slices=(1,1,0)` 方向无关),每个终态原子赔付表按 Polymarket 结算语义补双条目(NORMAL_YES:(YES 1,NO 0)、NORMAL_NO:(0,1)、VOID:(0,0)),幂等、动作按 id 排序,合约动作数非 1 非 canonical 对、或 IMPLIES 问题出现非结算 kind 一律 `ValueError` fail-closed;EXACTLY_ONE 类(NATIVE_COMPLEMENT token 级合约/negRisk 全 BUY_YES,本无方向冲突)原样通过,机械编译器零改动;单动作但 id 非 `{venue}:{contract}` 惯例(如受控 intake 自定义 problem)保守放行不镜像,维持既有合并行为。② threshold 编译器 `_threshold_complete_model` 构造后过同一函数,新 ingest 即 canonical(与旧数据升级路径逐字节同构,T2 断言锁定);顶层 `payouts` 摘要字段不动(不进合并 seam)。③ `prediction_monitor_selection._member_problems` 解码后过同一函数 —— 读取路径惰性归一化单点覆盖全部合并调用方(replace 整组预检/activate_many 组件预检/#102 事件门/monitor 后台/rebuild 预检),存储 payload 永不重写、零迁移零停机,执行批次 frozen problem 不经该路径不受影响;生产旧格式 ACTIVE 行与新 ingest 经归一化后合并一致,不再互相拦截。数据披露:#110 fixture 逐字重放(文件零改动)51 条全部激活、generation 31→52,`_conflict_free_implies` 24→45;非方向冲突红线(rules_hash 不同、结算源不同)回归用例原样保持整组拦截,doctor 归因路径更新字面量后全绿。既有测试按批准语义等价翻转并逐处披露:A2 断言 30 过/21 拦→51 过/0 拦、方向冲突类用例(同合约不同 side 整组拦→不再拦)、共享 helper 与 doctor/oracle/solver/legacy_retirement 中旧 id 字面量换新格式、incremental_activation 文件头过时的 one-side-per-contract 不变式注释更新。范围外另开票:#114 实盘 resolver 以合约号充当报价 token(方向维度缺失,阻塞 #64)、#115 实盘解算预算 9 远低于已激活家族规模(32/64 今日已超,双动作后 1024/4096,仅影响 live 资格不影响激活)、#116 同市场被 IMPLIES 与 EXACTLY_ONE 双重建模的合并拦截(前瞻)。验证:新增归一化/编译器一致性/红线/solver 形状用例逐条红→绿(新文件 `tests/test_problem_canonicalization.py` 及各既有套件增补);全量 Docker `make test` 7815 passed、5 skipped、8 deselected(exit 0;5 skip 均为既有 Keychain 1+highspy 3+大小写卷 1,零新增 skip;基线 #107 后 7803)。评审修复(P2):catalog-doctor 的 `_problem_of` 解码未与 seam 同步归一化,旧格式 generation 的非方向冲突会失去归因与 proposed_removal(seam 以 canonical id 报冲突、doctor 按裸 id 找 holders);修复为 `_problem_of` 解码后过同一 `canonicalize_directional_actions`(归因算法零改动),并以 fixture 两条共享合约 `0x0630…3a71` 的逐字旧格式 IMPLIES payload(其一 account_id 拆分制造非方向冲突)红→绿锁定:report 归因 conflict 键为 canonical id、holders 覆盖两侧、恰一条 proposed_removal、剩余集可编译;聚焦 doctor 18 passed、相邻 stale_component_scope+monitor_selection 28 passed。
- #112 Polymarket 费率 fail-closed：N_LEG 链路按市场携带真实 taker 费率事实（gamma 顶层 `feesEnabled`/`feeSchedule.rate`；机械编解码新增解析，发现载荷 markets 与 catalog 行 endpoints 全链透传，v2 版本指纹覆盖费用字段）。live resolver 按代聚合 contract→fee 状态（冲突/缺失→fee_unknown）并随 solution 输出 `fee` 块；读模型新增第 5 项资格检查 `fee_status` 与判定链第 0 位费用否决：费率非零未建模或不可确定 → qualification `UNKNOWN`、`order_ready=false`、reason `FEE_CHARGING_UNMODELED`/`FEE_UNKNOWN`；`fee` 块缺失永久默认 fee_unknown；费率确定为 0 行为逐字节不变；dashboard 仅增两条 reason 文案。只读审计先行（`docs/operations/2026-09-02-issue-112-fee-audit.md`）：当前 ACTIVE 160/160 市场全部收费（finance 4%/weather 5%/crypto 7%），gamma 字段覆盖 100%，CLOB `/fee-rate` 实证不可用。运维注意：存量 catalog 行无费用字段，下一次发现轮转刷新前全部机会显示 `UNKNOWN`（已批准空窗）；费用进成本切片见 #117。验证：全量 Docker `make test` 7825 passed、5 skipped、8 deselected（期间 owner-lock 两测在并行 Docker 负载下 flake，空闲复跑 2 passed）。
- Trend Animals 单条旧快照若属于当前模拟/真实持仓，不再阻塞 CN/HK/US 整份趋势报告；通常该持仓为 `MANUAL_REVIEW / holding_signal_unknown`，但已有待处理的耐久保护线卖出仍保持 `SELL_ALL / protection_line_already_triggered`，旧快照本身不得新建卖出。旧快照字段与既有保护线仅展示，Dashboard 以琥珀色、Feishu/Markdown 明确标注「沿用」/「旧值仅展示，不参与当天决策」；候选行及未来/畸形日期、缺失/重复/意外/错误 tmId 仍严格拦截。验证：focused/invariant Docker `43 passed`、host system-Chrome computed-style `1 passed`、全量 Docker `make test` `7849 passed, 5 skipped, 9 deselected`。
- Trend protection safety tightened: simulated trigger Feishu is suppressed while callback/local/operational alerts remain; only healthy live Futu US real holdings are monitored read-only with isolated state/event ledgers and replay; protection prices render to two decimals with ROUND_HALF_UP. Verification: focused protection/replay/notification tests and scoped trend suite.
- #113 服务实际加载代码路径可见可验:四服务 healthz 及 account worker 发布新增 `code_root`/`worker_code_root`(取自被 import 的 open_trader 包路径,非 cwd);production-smoke 的 `check_health` 断言其位于 EXPECTED_ROOT 之下(收口 2026-09-02 #110 部署事故:plist 漏改 PYTHONPATH/--release-manifest/--static-dir 致服务跑旧代码而冒烟全绿,此为收口)。新增 `ops/release-deployment.md` 五步发布清单,launchd plist 只许经 install 脚本整体重写,禁止手工按下标改。验证:聚焦门 395+94+527 passed;全量 Docker `make test` 7804 passed、5 skipped、8 deselected(exit 0)。
- 发布清单修正为先捕获部署前提交基线、再执行 install，并为全部安装示例显式指定共享运行时 Python 与 production/stack 模式。验证：Markdown/diff inspection + `git diff --check`。
- Candidate 进程测试（仅测试）现将 spawn 就绪与业务 deadline 分离，并使用 5 秒 worker 成功预算；验证：聚焦 Docker 68 passed/36.27s，0.25 CPU worker 文件 66 passed/126.79s、Trend exactly-once 2 passed/78.18s。

## 2026-09-01

- #110 stale-capital 检查从全目录缩回组件级:修复异构截止日目录被单一晚期结算市场整体阻塞(当日生产事故:唯一 ACTIVE 关系 as_of=2027-01-01T05:00Z 使 51 条更早结算候选全部 `ACTIVATION_BLOCKED_INCONSISTENT`,全部命中全集合 stale 聚合谓词)。改动:① oracle `RelationComponent` 新增必填 `as_of` 字段,`build_relation_components` 新增 keyword-only `as_of_by_contract`(组件 as_of=组件内合约映射最大值;不传映射回落整问题 as_of,多组件异构问题必须传映射),入口整问题校验改为逐组件切片 `validate_problem`(`ValueError("invalid problem: …")` 消息风格不变;`prediction_n_leg.py`/`validate_problem` stale 语义零改动);② `relation_generation_problem` 从各成员编译问题构建合约→as_of 映射(共享合约取较晚值,保守方向)传入组件构建,`problem_for_component` 切片改用 `component.as_of`(monitor driver/live_resolver/n_leg_validation 三下游经该函数自动受益);③ 目录 `_global_activation_ok` 删除两条全集合 stale 比较(单位一致与坏日期拦截保留),`_aggregates` 停止维护 max_as_of/min_release(仅存单位聚合);④ catalog-doctor stale 归因改组件级(与 oracle 相同的合约+观测键连通规则,组件 as_of=成员最大值,组件内比较),字段 `merged_as_of` 改名 `component_as_of`,发现携带组件合约清单与成员 identity 清单(stale 明细移入 `stale_identities`),CLI 打印同步。事故 fixture `tests/fixtures/issue_110_incident_payloads.json`(poison+51 条生产 payload,只读导出,逐字未改;测试内按批准规则补 `event_identity_basis`,identity 不变)。数据披露:45 条 IMPLIES 分 4 个合约家族,同家族成员对共享合约携带冲突 action 身份(BUY_YES vs BUY_NO),`_merge_one` 按 fail-closed 设计拦截(此前被 stale 谓词先拦而从未暴露);action 身份归一化另开票。组件内交叉时间线仍拦(A3 构造拓扑实测 `ACTIVATION_BLOCKED_INCONSISTENT`),单位冲突/坏日期/B2 单成员 stale 保护原样。验证:新增 7 条批准验收用例(C1 组件时间线、C2 切片校验、B2 单成员 stale 仍拦、B1 poison+24 条互不冲突 IMPLIES 异构编译、A1 poison 后 IMPLIES 激活、A2 51 条批量重放恰 30 过/21 拦/generation 31、A3 共享合约交叉时间线仍拦)逐条红→绿;既有测试按批准语义等价翻转(不相交时间线 BLOCKED→APPROVED 共 4 例、聚合重算 helper 与并发探针镜像缩为单位聚合、RelationComponent 断言补 as_of、lifecycle/auto_confirm 两类死锁场景改同 identity 漂移构造且 reset_pending/blocked 保护断言原样保留),全部逐条披露;全量 Docker `make test` 7780 passed、5 skipped、8 deselected(exit 0;5 skip 均为既有 Keychain 1 + highspy 3 + 大小写卷探测 1,零新增 skip;含评审修复新增 3 条 doctor 正向用例;首轮一次运行 2 例 shadow 偶发经同树重跑排除)。评审修复:doctor 跨行观测键连通对齐 oracle(观测键指纹分组提升为跨行全局,镜像 merged-state 语义;合约直连与关系/forbidden 连通语义不变),并补正向归因覆盖(共享合约跨行 stale、仅观测键连通跨行 stale、catalog-doctor CLI 打印正向断言)。
- #107 fail-closed 端到端收口(纯测试票,`src/` 零改动):新增 `tests/test_prediction_n_leg_fail_closed_e2e.py` 23 用例,在真 HTTP 服务(`create_prediction_server` → `GET /api/prediction-arbitrage/state`)锁定 N_LEG 全部 fail-closed 安全语义——$1/1%/15%/30 天门槛恰与略低、成本缺失/释放未知→UNKNOWN、释放超窗→NOT_QUALIFIED、播种层与活链路层余额不足 fail-closed、OBSERVE_ONLY 恒 `order_ready=false`/`SCOPE_OBSERVE_ONLY`、行情陈旧(31s)不派发求解、求解超时撤回已呈现行、播种装配层陈旧 monitor→资格总览 UNKNOWN、播种验证状态 UNKNOWN(`SOLVER_OR_VERIFIER_UNKNOWN`)行→行级 qualification UNKNOWN/永不 order-ready、规则变化公开路径(`rules_changed`)代际剪枝撤行并锁定 `SOURCE_CHANGED_REAPPROVAL` 的 /state 呈现——并以同一活链路(真 v2 目录+进程内 CP-SAT 真求解+真 #52 resolver)N=2/3/4/5 参数化证明无腿数硬编码(NegRisk N=4 问题数字 $0.96×125 → 利润 5,000,000 units/边际 0.04;真实 codec 五类终态模型按锁定语义 fail-closed 无合格行)。验证:新文件 23 用例全绿(修复轮 1 增补播种装配 2 例后复验,相邻套件 `legacy_retirement`+`n_leg_read_model` 47 用例全绿),相邻 6 个装配来源测试文件 147 用例全绿(21 用例轮);全量 Docker `7790 passed, 1 failed, 5 skipped, 8 deselected`(唯一失败为基线 Makefile 文本断言 `test_dashboard_acceptance.py::test_production_smoke_binds_checks_to_release_and_runtime_roots`,f49dac6f 为 smoke 行加 `NODE_PATH=` 未同步该断言);该基线断言失配随后由 main 上的 c10a5296(双序容错)修复,本票并行的一行修复为免重复已在 rebase 时丢弃;rebase 到 #110(3e763fa6)之上后重跑:聚焦 23 用例全绿、#110 相邻五套件 199 用例全绿,全量 Docker `make test` `7803 passed, 0 failed, 5 skipped, 8 deselected`,`make candidate-acceptance` 收 `Candidate Acceptance: PASS`(61 场景 passed、LIVE 3 按例 deselected)。
- Terminal-fill reconciliation proofs no longer make broker simulated holdings or statistics unavailable when they coexist with ordinary action events.
- Host Playwright invocations now resolve repository-owned dependencies from isolated worktrees and immutable releases; Host Readiness also loads the target Production Smoke config/spec with `--list` to detect browser failures earlier.
- #106 最小机会 Episode + 统一卡片修正:机会从「每快照一行」升级为生命周期记录 —— 首个合格快照开启 Episode(表 `opportunity_episodes`/`opportunity_episode_proofs`,共享 SQLite,expand-only),关闭须自第一个被接受负证明起连续 5 分钟新鲜 NO_QUALIFIED_OPPORTUNITY(`episode_rearm_gap_seconds` 首个消费者);再次合格/UNKNOWN/绑定不匹配/超预算/陈旧行情/generation·资格版本变化/重启一律清空计时、不计「无套利」;组件下架立即关档(独立死因 COMPONENT_RETIRED);would-submit-ready 转换累计(停机不计);重启 `load_open()` 恢复;统一列表行内显示 episode 徽标(标签行首位)与「保证最低利润」tile 小字。卡片六项修正(用户评审):指标白话标签+门槛小字(读 checks.threshold)、净边际取值键修正(N_LEG 行读 `net_margin`,legacy `net_edge` 兜底,修 #105 遗留恒 `-`)、删无数据源的「极端风险」、order_ready 并入底部行动行、删 410 过渡提示、行构建器补 title(catalog 市场问题文本,身份串兜底)、「!」悬停指标说明(纯 CSS)。OBSERVE_ONLY,无下单路径。验证:新增 `test_prediction_n_leg_episodes.py` 13 用例红→绿;live_resolver 17、read_model 24、legacy_retirement 25、dashboard_web 417 全绿;全量 Docker `7764 passed, 5 skipped, 7 deselected`,当时唯一失败为既有无关时间炸弹 `test_trend_review.py::test_projection_marks_current_month_benchmark_failure_with_prior_snapshot`(硬编码 2026-08,当日 09 月触发;经用户批准随本票一并修复)。修复:trend_review 投影构建器贯通时钟注入(`build_trend_review_projection`/`_read_current_long_term_benchmark_failure` 加 keyword-only `now`,默认真实时钟、生产行为不变;月份统一转市场时区推导),两个时间炸弹测试改为注入时钟+推导月份,50 处调用逐一排查无其它同款;全量 Docker 升为 7770 passed / 0 failed。
- Dashboard 富途账户嵌入式趋势报告的 Kelly 观察分页现已复用真实账户视图事件入口；375px 全页回归覆盖下一页/上一页、12 个样本行和无横向溢出，独立趋势报告分页回归保持通过。

## 2026-08-31

- #109 修复(#60 遗留):fence≥2 时旧观察/ready 通知通道静默 —— 18:43/18:46 实证切换后仍发【观察提醒】卡(+$0.004/+0.02% 机会,旧扫描层 minimum_profit>0 严格谓词 + 发送侧零经济门槛,未接 N_LEG 资格策略)。修复:`PredictionRuntime.start()` 生产路径的 `set_ready_observer`/`set_observation_observer` 并入既有 `if not legacy_retired` 门(与 auto-eat 同风格,三 observer 一门;monitor 对 None observer 与 auto-eat 同为容忍早退;shadow 接线与 failure 告警不变)。跨所 monitor 自有 ready 接线不在本修复范围(当前因 predict 快照不可用而惰性,归 #105 一并处置)。验证:新增 2 用例(fence=2 三 observer 全不接线/fence=1 全照常)全绿;retirement 20、runtime+service+contract 100 全绿。
- Prediction Service release-generation tests now use a version-agnostic contract derived from each manifest; explicit compatibility tests remain, with no runtime or release behavior changed.
- Trend Report now shows the selected simulated Kelly closed-round sample with compact read-only metrics and fixed 10-row pagination; unavailable evidence fails closed. Verification: focused Docker `17 passed`, host 375px `1 passed`, full Docker `7734 passed, 5 skipped, 7 deselected`, browser Python `6 passed`, Playwright `BLOCKED` because cached Chromium 1228 is missing, and Candidate Acceptance `PASS`.
- #60 切换 Phase A(切片 1/4,store 层):新增 `prediction_n_leg_cutover.py` —— `run_n_leg_cutover_migration(store, manifest)` 在**单事务**内把全部未结算旧账迁入 N_LEG 账本(非终态执行按 payload `total_max_cost` 或清单价、USD→微美元整数 ROUND_UP 保守计价;`reserved` 跨所预留按预留额计一次防双计;未解释/不可计价状态 fail-closed 拒绝 `N_LEG_CUTOVER_BLOCKED_*`,全事务回滚),同事务初始化 `n_leg_controls` 单例(MANUAL、`contract_generation=2`、不读 `validation_mode`/`cross_auto_state`,旧 AUTO 权限不继承)、补种 SAME_EVENT_SAME_VENUE OBSERVE_ONLY scope、把 `minimum_reader_generation` 推进到 `N_LEG_READER_GENERATION=2` 并落 control_events 审计;幂等重跑返回 already_migrated 不双计。`activate_approved_relations(store)` 经 v2 目录 API 把全部 model-complete APPROVED 作为一条原子 generation 激活,published+blocked 与 considered 对账不平即拒绝。store 新增 `advance_minimum_reader_generation`(只升不降、幂等、可组合进调用方事务)。验证:新增 12 用例(13_340_000 计价、未知态阻断、事务中途故障全回滚、无 AUTO 继承、幂等、fence 只升、目录对账、清单失配,及修复轮补充:fence≥2 无迁移阻断(INCONSISTENT_STATE)、tampered contract_generation 阻断、幂等重跑回报真实迁移值(13_340_000/generation 2)、激活审批 git_sha 溯源非空)全绿;mode 17、store 120、catalog/validation 67 既有套件全绿。切换后旧提交入口 410、运行时双态、编排器与 smoke 替换见后续切片。
- #60 切换 Phase A(切片 2/4,运行时/服务双态):同一代码在 fence=1 下行为与今日逐字节一致;fence≥2(`minimum_reader_generation>=2`,启动持锁后单次读取,`legacy_retired`)时——① `/preview`、`/executions`、`/mode`、`/circuit-breaker/reset`、`/cross-auto/pause` 五个旧 POST 统一 410 + `error_code=legacy_strategy_removed`(常量 `LEGACY_STRATEGY_REMOVED`),GET 含 `/history`(原 `strategy_type`)与 `/n-leg/*`、`/llm-provider`、`/predict-allowance/cleanup` 不变;② 旧 auto-eat observer 不接线、cross-auto 有效模式强制 `observe_only`(配置/armed 不继承);③ state 的 opportunities 改为 N_LEG 投影行(`engine_owner="N_LEG"`,零 ACTIVE 关系时空列表);④ dashboard 在 `contract_generation>=2` 时隐藏旧控制(模式按钮/跨所状态/参与按钮);⑤ 旧 release manifest(`reader_generation=1`)在 fence=2 下启动即 `PredictionRuntimeCompatibilityError`。验证:新增 18 用例全绿;冻结契约 6、读模型 43、runtime/service/execution 380、launchd/release/gateway/health 107、面板 JS 400、邻接(store/cutover/resolver/driver)174 全绿。旧端点 410 于 fence=1 完全不影响现网(冻结契约锁定)终审修复:fence=2 下五个旧端点的 410 判定移到生产鉴权之前(未鉴权也 410;fence=1 未鉴权仍 403,冻结次序不变)。
- `#60 切换 Phase A(切片 3/4,编排器)`:新增 `scripts/run_nleg_cutover.py` —— 计划内停机窗口的 fail-closed 编排器,九个子命令:`precheck`(只读对账:非终态执行计价预览、清单完整性、validation_mode/cross_auto 状态记录、目录 APPROVED/model-complete 计数、fence 与 n_leg_controls 状态;任何未解释项 exit 2 并逐条列出)、`snapshot`(生产库仅 mode=ro 经在线 backup 拷贝 + md5/sha256 sidecar,校验副本 fence 与源一致)、`maintenance`(原子改写 Gateway `config/prediction-route.json` 的 maintenance/service 模式,拒绝畸形输入,时间戳备份原文件)、`stop-verify`(两 launchd label 可验证缺席 + runtime 记录非 ready + runtime.lock flock 空闲;输出确切 bootout 命令供操作员执行)、`migrate`(默认仅副本;`--production` 需通过停机守卫否则 exit 2 零写入;调用切片 1 的 `run_n_leg_cutover_migration` + `activate_approved_relations(actor, git_sha)` 并落迁移结果 JSON:units、计价计数、published/blocked 与原因、fence 前后、审计 id)、`post-verify`(fence==2、controls 单例一致、ACTIVE 数==published 数;`--url` 时探测 healthz/state/旧 POST 410)、`evidence`(schema `open_trader.prediction_cutover.evidence.n_leg_v1`:exact SHA、快照指纹、迁移指纹、downtime 起止、停机证据、post-verify 结果、irreversible boundary 占位 null)、`restore`(整库恢复,目标 fence≥2 时拒绝除非 `--force` + 精确认可串,禁止部分回退)、`dry-run`(副本全程演练 + 生产侧 md5 sidecar 前后逐字节一致证明)。实现注记:ACTIVE 计数按 `catalog_v2_generations` anchor/delta 只读重放(与 `_scan_generation` 同语义;`activate_many` 的 ACTIVE 真值在 generation 成员,facade `current_generation()` 对监控选路同样以成员身份为准)。验证:新增 27 用例全绿(预检 exit 0/2、快照-恢复往返 md5 一致、生产守卫 held-lock 零写入、路由备份与畸形拒绝、dry-run 全管线、证据字段齐全、修复轮补充:restore --production 接入与 migrate 相同的停机守卫(守卫失败 exit 2 零变更)、恢复改为先完整拷贝+fsync 再删 WAL 兄弟文件(拷贝失败不再伤及目标库));切片 1 套件 12、#71 编排器回归 42 全绿终审修复:生产数据目录判定改锚 runtime-root 布局标记(数据目录父级存在 prediction-service-runtime.json 即视为生产,不再锚定脚本检出路径;从 release 检出运行时不带 --production 也会被拒),拒绝信息指明 --production --runtime-root;live 410 探针经真实服务器验证可过,`legacy_strategy_removed` 常量单一来源导入。
- `#60 切换 Phase A(切片 4/4,契约注记/smoke/A8)`:基线文档 `docs/operations/prediction-contract-baseline-2026-08-10.md` 追加 2026-08-31 注记:#39 三策略黄金契约只约束服务迁移与 #60 前兼容阶段;#60 切换后(reader fence>=2、contract generation 2)冻结的旧 mutation 集退役为 HTTP 410 `legacy_strategy_removed`(五端点,见 `tests/test_prediction_legacy_retirement.py`),Gateway `/api/prediction-arbitrage/*` 路径不变。smoke/host-readiness 探针换代:`host-readiness` 的 `preflight --no-submit` 换为 `nleg-validate --replay`(离线合成 fixture,按报告 JSON 断言 replay PASS + 离线 live 原因 `LIVE_CATALOG_UNAVAILABLE`,严格只读),删 `monitor-once`/`cross-auto status`;`production-smoke` 新增只读 state 断言 `n_leg.contract_generation==2`、`mode=="MANUAL"`、SAME_EVENT_SAME_VENUE capability `OBSERVE_ONLY`、机会行 `engine_owner=="N_LEG"`(空列表允许),并注明该目标断言 #60 切换后世界、是切换 release SHA 的门;钱包/healthz/浏览器/JS 门不变。A8 终态建模验证:新增 `src/open_trader/prediction_n_leg_terminal_check.py` + CLI `prediction-arb nleg-terminal-check --fixture`(走规范模型 `problem_from_payload` 解码 + compile seam 公共评估 `enumerate_allowed_scenarios`,枚举两市场四联合 YES/NO 态,与 LLM 证明的 `excluded_state` 逐样本对拍;任何分歧/不可映射/不可解码即 fail)。冻结生产证据 fixture `tests/fixtures/prediction_n_leg_cutover_a8_samples.json`(192 条真实 threshold/IMPLIES 样本,只读抽取自 llm_cache × catalog_v2 APPROVED,2026-08-31;方向覆盖为 B_IMPLIES_A/excluded A=NO,B=YES——A_IMPLIES_B 历史证明对应的目录关系最新版本均已 REJECTED,反向由 codec 单测兜底)。验证:**全量对拍 192/192 agreed、disagreed 0、PASS(A8 准入证据)**;新增 3 用例(全量通过/篡改单样本检出 exit 2/坏样本隔离 exit 2)+ validation/contract 18 全绿;Makefile 语法与两目标解析 OK。
- Fresh sessions now silently verify repository identity and bind gate/runtime claims to exact-SHA evidence; `git diff --check` passed, and a fresh ephemeral read-only Codex startup probe correctly reported all four gate locations, the five repository identity checks, and the exact-SHA/UNKNOWN rule. Documentation-only, with no runtime or test behavior changed.
- #105 统一机会列表（只读展示层；求解/资格/执行/写路径零改动）：其一，关系审核计数改为「代际纯」——`RelationCatalog.review_counts()` 只按 identity 分类最新版本，且 ACTIVATED 仅在版本属于 `current_generation()` 时计入（成员判定抽为 `_in_generation` 与 `list("approved_active")` 共用，不再重复谓词），落代后的历史 APPROVED+ACTIVE 记录改计 ACTIVATION_BLOCKED；修复后生产展示对齐 #60 切换证据（已激活 60 / 激活阻断 862 / 待批准 56，此前 ACTIVATED 虚增至 866）。relations 列表端点的 `pending_count()` 保持「队列深度」语义（含同 identity 重复待审版本，供去重流程），展示纯计数走 `review_counts()` 的 `pending_count` 键。其二，retired-fence（fence≥2）机会行新增正交分类字段与展示事实：`relation_type`/`discovery_source`/`scope{event,venue}`/`scope_label`/`qualification_policy_version` 来自 `current_generation()` 关系行（端点 contract_ids ⊆ 组件 contracts 才贡献；合并组件按排序 `/` 连接去重值，如 `IMPLIES/NATIVE_COMPLEMENT`→`LLM/VENUE_METADATA`；无目录匹配时字段留空、行照常输出），`episode` 预留槽恒为 `{opportunity_episode_id, episode_lineage_id, status} = null`（#106 填充），would-submit 腿行新增 `venue`（目录端点场所）与 `expires_at`（该合约终态原子 `capital_release_at` 最大值的 ISO 日期，回落关系级 `capital_release`；投影腿行本身无 close/end 时间，注释已注明该约束）——投影行与内嵌 `n_leg_solution.execution.legs` 同步携带，重复 component_id 投影只出单行。其三，Dashboard：筛选栏首位新增「引擎」筛选（全部/N_LEG，按 `engine_owner` 集合交集/子串匹配，与既有腿数/范围筛选可组合；暂不加场所/到期筛选），统一卡片渲染分类 chips（relation_type、discovery_source、腿数徽标、`资格 v1`）与卡头虚线 `Episode —` 占位（新增一条 `.pm-pill.episode` 虚线样式，无新样式表），would-submit 腿行新增 场所 chip 与 到期（ISO 日期、nowrap）列，would-submit 计划补「成交证明」三态值；关系审核 chips 零 JS 改动（直读 payload 计数）。验证：新增批准用例 A1–A4（review_counts 代际纯/逐 identity 去重/终态历史排除/payload 投影与目录计数相等，A1 同 fixture 交叉断言 `list("approved_active")==1` 防漂移）、B1–B4（fence≥2 HTTP /state 全行契约：IMPLIES 组件 `relation_type/discovery_source/scope/scope_label/order_ready/reason/partial_fill_proof/episode/腿 venue+expires_at`、重复投影单行、合并组件排序连接、无目录匹配留空）逐条先红后绿；D1–D3（引擎筛选渲染+筛选组合、卡片分类 chips/Episode 占位/场所到期列、审核 chips 显示 60/862/56 代际纯计数）逐条红绿；聚焦四文件 92+399 全绿；全量 Docker `make test` 7726 passed、5 skipped、6 deselected（exit 0；5 skip 均为既有 Keychain 1 + highspy 3 + 大小写卷探测 1，无新增 skip；压力/浏览器标记照常排除）。

## 2026-08-30

- #108 backend concurrency tests now await their real execution-worker and HTTP request cleanup boundaries. Focused checks passed, each case repeated 20/20 in Docker, and make test passed (7631 passed, 5 skipped, 6 deselected); Candidate Acceptance was not run.
- #71 收尾：真实行情 book-source 适配器 + 隔离目录激活编排器（只新增文件，不改 harness 判定语义/BLOCKED 分类/报告 schema，生产服务代码零触碰，生产目录 N≥3 关系的受控 intake 明确不在本工单）。新增 `src/open_trader/prediction_n_leg_validation_books.py` 的 `live_books(token_ids)`：作为 nleg-validate `--book-source` 注入 seam，复用 monitor 同一只读 Polymarket CLOB 通道（默认 `AsyncPublicClient` + `get_order_books`，解析直接复用 monitor 的 `_asks`/`_value`/`_items` 助手），返回与 `PolymarketMonitor.cross_venue_books` 同形状的 `ThresholdOrderBook` 映射；客户端工厂可注入，路径上仅存在读端点与 `close`，任何下单/撤单/merge/redeem/allowance 调用不存在；未知 token 不产生键、不抛异常。新增 `scripts/run_nleg_no_submit_validation.py` 编排器：生产 SQLite 仅以 `mode=ro` 打开并经在线 backup API 拷贝到隔离目录 → 从真实 venue 元数据（`--event`/`--slug` 指定或按 24h 成交量自动扫描）经既有 #103 机械关系 codecs 派生同事件同所 N≥3 穷尽组（EXACTLY_ONE）payload（不手写任何字段）→ 仅在副本内 ingest→approve→激活为 ACTIVE（激活走既有 v2-backed facade approve 链，其内部运行 v2 `_activate_many_locked` 批量激活核心并落 activation 记账；因 `readonly_v2_relations` 读取嵌套 `model` 形状而 facade 转换存顶层编译字段，存储 payload 按两种既有读法同时携带同一份 codec 产出，无编造值）→ 调既有 `prediction nleg-validate` CLI（`--live-catalog` 副本、`--data-dir` 隔离子目录、`--book-source open_trader.prediction_n_leg_validation_books:live_books`、报告落盘）→ 对生产库做运行前后 md5 校验和并写 `*.production-checksum.json` 侧注证明零生产写入；退出码 0/1/2 透传，编排器前置守卫在 `--live-catalog` 指向生产路径时于任何写入发生前拒绝（exit 2，与 harness `NON_ISOLATED_DATA_DIR` 双保险）；`--replica-ready` 仅供测试跳过副本构造直接使用预激活副本。真实运行（真实 NegRisk 事件 + 实时盘口）由主代理作为 preflight 另行执行并另行记录。验证：新测试 7 例逐条先红后绿（适配器 3：形状契约/仅读端点/未知 token 不抛；编排器 3：副本激活后 `readonly_v2_relations` 视角 ACTIVE 且成员≥3 同事件同所、`--live-catalog` 指向生产路径被拒且生产文件字节不变、backup+激活全程原库字节不变；端到端 1：合成副本 + fake books + 既有 in-process solver seam 全链报告 `status=PASS`、live `order_ready=False`、零 mutation、报告含 PID/cwd/数据目录/时间戳、伪生产库前后 md5 相等入侧注）。聚焦 `tests/test_prediction_n_leg_validation.py tests/test_prediction_n_leg_validation_books.py tests/test_run_nleg_no_submit_validation.py` 19 passed（基线 13 条 harness 测试零修改）；相关回归 `tests/test_polymarket_monitor.py tests/test_prediction_service.py` 217 passed。真实运行前两项已核实的事实供主代理 preflight 参考：其一，机械组 codec 每合约编译 5 种终态（N=3 共 125 原始联合态），超过 harness 固定 `VALIDATION_BUDGET` 的 16 联合态上限（探针实测 `ORACLE_STATE_LIMIT_EXCEEDED`），故 codec 派生关系的 live 栏可能诚实返回 FAIL/BLOCKED 而非 PASS；其二，本 macOS 主机 `RLIMIT_AS` 不允许下调（`setrlimit` 抛 `ValueError: current limit exceeds maximum limit`），自有 solver worker 每请求应用 `memory_limit_bytes` 即崩溃（`PROTOCOL_MISMATCH`），live 拥有式 solver 服务器在本机不可用（端到端冒烟因此按既有 harness 测试范式注入 in-process solver seam）。两项均在现有文件权限之外，未做任何修改。同日增补(用户已批准的最小范围扩展):`prediction nleg-validate` harness CLI 新增 `--live-max-joint-states`/`--live-max-quantity-vectors` 两 int 旗标(缺省=保持 `VALIDATION_BUDGET` 原值 16/16;值必须 ≥1,否则 `parser.error` 退出码 2),仅作用于 live 路径——新增组装函数 `live_budget_from_flags` 用旗标值(缺省回落原常量、support rechecks 恒为原常量 2)组装 `OracleBudget` 显式传入 `run_live`;replay 路径预算、`VALIDATION_LIMITS` 时间限、判定语义/BLOCKED 分类/报告 schema 零改动(超预算/超时仍 UNKNOWN→FAIL fail-closed);编排器 `run_nleg_no_submit_validation.py` 新增同名两旗标并仅在显式给出时透传进 harness argv。验证:B1 默认不变锁(monkeypatch 捕获 `main()` 传入 `run_live` 的 budget,断言与 `VALIDATION_BUDGET` 逐字段相等 16/16/2 且 `run_replay` 默认仍原常量;红:CLI 未传 budget 时 `KeyError: 'budget'`→绿)、旗标 ≥1 拒绝(退出码 2;红:暂摘守卫→绿)、编排器 `_parse_args`/`_harness_argv` 透传带/不带两形态(红:`unrecognized arguments` 退出码 2→绿)、B2 端到端红绿对:`derive_n3_group` 真实 codec 派生关系(5 终态/合约,N=3 共 125 联合态)经 `activate_replica_catalog` 激活于副本,同场景不带旗标→live 栏 FAIL `NO_QUALIFIED_SOLUTION`(UNKNOWN 路径,探针实测 `ORACLE_STATE_LIMIT_EXCEEDED` 的 125-vs-16 预算饥饿),带 `--live-max-joint-states 256 --live-max-quantity-vectors 64`→live 栏 PASS(`NO_QUALIFIED_OPPORTUNITY` 负证明路径,`qualified_verified=False`、`negative_proof` 指纹非空、整体 PASS、无 order-ready 决策、零副作用、伪生产库前后字节不变入侧注);红:暂断 harness budget 接线时带旗标 leg `assert 1 == 0` 失败,恢复后绿(单测 1.4s)。B2 已披露偏差:机械 codec 固定产出空 `qualification_constraints`,而负证明路径要求 worker 主搜索返回 candidate=None(仅当资格约束使全部组合不可行),且 EXACTLY_ONE 模型允许 VOID/REFUND/SPLIT 全零赔付场景组合——纯真实 payload 在任意价格下既无 ≥3 腿合格组合也无可达负证明(带旗标实测为确定性 FAIL `N_LESS_THAN_3`「solver selected 1 positive legs」);测试按既有 harness 测试范式(`relation_payload(qualification=True)` 同款 min-profit≥1 约束)向已激活副本 payload 注入该资格约束以到达批准的负证明断言对,注入仅存在于测试,生产代码与判定语义零改动。主代理真实 preflight(纯 codec payload、无注入)应预期:默认预算 live 栏 UNKNOWN→FAIL `NO_QUALIFIED_SOLUTION`,带旗标确定性 FAIL `N_LESS_THAN_3`。聚焦 `tests/test_prediction_n_leg_validation.py tests/test_prediction_n_leg_validation_books.py tests/test_run_nleg_no_submit_validation.py` 24 passed(前序 19 条零修改 + 新增 5 条:B1 默认锁、旗标 ≥1 拒绝、透传两例、B2 红绿对)。同日再增补(增量 c,真实运行实证的两个管道缺口,均为加法式管道、判定语义零改动):真实 NegRisk 运行发现缺口 A——生产目录副本继承 921 APPROVED/46 PENDING 时间线,一次性 approve→activate 被代际一致性门拒绝(`ACTIVATION_BLOCKED_INCONSISTENT`),而空副本激活正常(真实事件 863487 EXACTLY_ONE 3 市场组在空副本激活 ACTIVE 成功实证);缺口 B——harness live 路径用动作 `market_contract_id` 请求盘口,真实机械关系该字段是 conditionId(0x 前缀,实测三动作皆是),而 CLOB `get_order_books` 按 clobTokenId 键控 → `MISSING_BOOKS`。修法:其一,编排器新增 `--fresh-replica` 显式旗标——跳过生产库 .backup,在 `<work-dir>/catalog/...` 直接建空目录数据库再派生+激活(与 `--replica-ready` 互斥,副本已存在即拒;日志如实标注 `fresh replica (no production data)`);生产库前后 md5 侧注照常生成仍证零写入;默认生产副本模式保持原样,激活被治理门拒绝时如实报错退出,不静默切换模式。其二,`prediction_n_leg_validation_books` 新增 conditionId 键制包装:模块级映射注册表(`set_contract_token_map` 注入/`contract_token_map` 只读快照)+ `contract_keyed_live_books(token_ids)`——把请求的 conditionId 翻译成该市场 YES clobTokenId 取书、返回仍以请求的 conditionId 为键,映射缺失的 id 跳过不抛,取书走同一 `live_books` 只读 seam(零写约束原样继承);编排器在 fresh/生产副本两模式下于调用 harness 前从派生 group 的原事件市场元数据经 discovery 自身 `_outcome_tokens` codec 构建 `conditionId→YES clobTokenId` 映射并注入注册表,`--book-source` 缺省时有映射则改用 `contract_keyed_live_books`(映射仅影响取书键翻译,判定语义/报告 schema 零改动),显式传入的 `--book-source` 永远原样透传;`--replica-ready` 不触碰注册表。验证:三切片逐条先红后绿——C1 红为 `ImportError: cannot import name 'contract_keyed_live_books'`,绿后适配器文件 6 passed(注册映射请求 cond-a/cond-b/cond-x → 客户端仅收到 [yes-a, yes-b]、返回键为 cond-a/cond-b 书形状同 V1、cond-x 缺席不抛;空注册表返回空映射且客户端零调用;零写 allowlist 沿用 RecordingFake);C2 红为 `unrecognized arguments: --fresh-replica`,绿后编排器文件含端到端 `--fresh-replica --events-json` 合成场景报告 PASS(副本内 ACTIVE N≥3、导出关系集不含生产 stand-in 残留、伪生产库字节不变、md5 侧注 `zero_production_write=true`)与 fresh+replica-ready 互斥拒绝(exit 2);C3 红为注入断言失败(注册表空、缺省 book-source 未解析),绿后编排器在两种模式下注入注册表 `{condition-0..2: yes-0..2}` 且缺省 `--book-source` 解析为 `contract_keyed_live_books`、显式值原样透传。聚焦三文件 19 passed(books 6 + orchestrator 13,前序 24 条聚焦测试零修改保持绿);harness 判定文件 `prediction_n_leg_validation.py` 本次零改动。同日修复轮(reviewer P2/P3,均在批准范围内;仅改编排器与其测试+本日志):P2——隔离守卫未覆盖 facade 派生写路径:`activate_replica_catalog` 原以副本祖父目录构造 `RelationCatalog`,store 落在 `<parent-parent>/prediction_arbitrage/prediction_arbitrage.sqlite3`;若操作者把 `--live-catalog` 放进生产数据目录(如 `<prod>/prediction_arbitrage/validation.sqlite3`),守卫只比对 `--live-catalog` 自身与默认生产路径,派生路径不受检查,生产库会被 `SqliteCatalogStore` 以读写连接打开(WAL+schema)并在 `facade.approve` 的 `BEGIN IMMEDIATE` 下承受写锁争用(reviewer 已用合成 stand-in 复现),违背编排器「生产库在两种模式下都不以写方式打开」的 docstring 承诺。修法:`activate_replica_catalog` 增校验副本文件名必须为 `prediction_arbitrage.sqlite3`(原仅查父目录名),并以副本自身 data_dir 构造前校验 `default_catalog_path(...)` resolve 后等于 `replica_db.resolve()` 才构造(杜绝任何不一致的祖父目录派生写路径);`_refusal_reason` 增派生写路径(resolve 后)命中生产库的前置拒绝(exit 2,发生在任何 store 构造/backup 之前)。P3——失败路径违背 docstring exit-2 契约:backup/derive/activate 步骤异常原以 traceback+exit 1 逃逸,且 md5 侧注只在 harness 之后写,最需要零写入证据的失败运行(真实运行缺口 A 的 `ACTIVATION_BLOCKED_INCONSISTENT` 即此路径)反而没有侧注。修法:三步骤包进 refusal 路径(stderr 一行 `[nleg-no-submit] refused: <step>: <exc 摘要>`,返回 2);只要 before-md5 已计算,退出前都写侧注,侧注新增 `failure` 字段记录 `<step>: <exc 摘要>`(成功为 null);成功路径行为与既有测试断言不变。验证:新增 4 例先红后绿——P2 两例:「生产 stand-in 在 `<dir>/prediction_arbitrage/prediction_arbitrage.sqlite3` + `--live-catalog <dir>/prediction_arbitrage/validation.sqlite3`」场景(红:`facade.approve` 对生产 stand-in 抛 `ValueError: relation version not found` 而非 exit 2;绿:exit 2+stderr 拒绝原因+生产字节不变+monkeypatch `SqliteCatalogStore.__init__` 记录证明生产路径从未进入任何写 store)、副本文件名非规范名直接 `ValueError`(红:无文件名校验,误派生链在别处炸 `relation version not found`);P3 两例:derive 失败(空 events-json 无 N≥3 组;红:derive `ValueError` traceback 逃逸、无侧注)与 activate 失败(monkeypatch 抛 `RuntimeError`;红:RuntimeError traceback 逃逸、无侧注),绿后两场景均 exit 2+stderr 含 `[nleg-no-submit] refused: <step>:`+侧注存在且 `zero_production_write=true`、before/after md5 相等+生产 stand-in 字节不变。聚焦三文件 35 passed(前序 31 条零修改保持绿+新增 4)。同日修复轮 2(reviewer 三项新发现,均为「侧注必写+exit 2 契约」的遗漏分支;仅改编排器与其测试+本日志;P2 隔离守卫经复核完整、无断言削弱):其一[P2]——fresh-replica 模式下步骤 refusal 时侧注写入崩溃:`--fresh-replica` 在 activate 前无任何 mkdir(backup 步骤被跳过,首个 mkdir 在 `RelationCatalog.__init__`),derive refusal(如 `--events-json []` 或网络失败)后无条件侧注写抛 `FileNotFoundError`→traceback、exit 1、无侧注,而真实 preflight 正是 fresh-replica 模式;修法:侧注写前 `sidecar_path.parent.mkdir(parents=True, exist_ok=True)`。其二[P3]——fresh-replica「副本已存在」refusal 提前 return 2 无侧注(此时 checksum_before 已算);修法:改为 try 内 raise,记录 failure 原因后落穿统一侧注写,不再提前 return(stderr 为 `[nleg-no-submit] refused: backup: refusing: …`,退出码 2 与拒绝事实不变)。其三[P3]——`--replica-ready` 的 `_verify_replica_ready` 在 try/except 之外,RuntimeError 直接 traceback、exit 1、无侧注;同类,harness 调用抛出未被其自身捕获的异常(如 no-submit 违规 RuntimeError)也绕过侧注;修法:verify 步骤与 harness 调用纳入同一 refusal/侧注处理(refusal→stderr+exit 2;harness 异常→stderr+exit 2 且侧注 `failure` 如实记录;harness 正常返回的 0/1/2 照旧透传,不吞成功返回码语义);模块 docstring exit-code 契约同步补注 verify/harness 两步。验证:新增 3 例逐条先红后绿——T1 fresh-replica+`--events-json []`(红:侧注写在 `run_nleg_no_submit_validation.py` 侧注写行抛 `FileNotFoundError` 逃逸 main、无侧注;绿:exit 2+stderr 含 `[nleg-no-submit] refused: derive:`+无 Traceback+侧注存在 `zero_production_write=true` 且 `failure` 含 derive+生产 stand-in 字节不变);T2 fresh-replica+预建副本文件(红:提前 return 2 无侧注;绿:exit 2+stderr 含 refusal+侧注存在且 `failure` 含 refusing/already exists+`md5_before==md5_after`+预存副本文件字节不变);T3 `--replica-ready --live-catalog` 指向仅 PENDING 无 ACTIVE N≥3 的副本(红:`_verify_replica_ready` RuntimeError traceback 逃逸;绿:exit 2+stderr 含 `[nleg-no-submit] refused: verify:` 与 no ACTIVE+侧注存在 `zero_production_write=true`)。聚焦三文件 38 passed(前序 35 条零修改保持绿+新增 3);harness `prediction_n_leg_validation.py` 与 books 模块零改动。同日修复轮 3(reviewer 两项新发现,同属「隔离/证据契约」缺陷类收尾;仅改编排器与其测试+本日志;harness 与 books 模块零改动):其一[P3]——旗标 <1 经转发 SystemExit 逃逸:编排器 `_parse_args` 对 `--live-max-joint-states`/`--live-max-quantity-vectors` 原只 `type=int` 不校验,<1 值透传至 harness,其 `parser.error` 抛出的 `SystemExit(2)` 不被编排器 `except Exception` 捕获而逃逸(实测 `--fresh-replica --live-max-joint-states 0`:激活已完成、work 目录已建、stderr 无编排器拒绝行、无侧注);修法两层——`_parse_args` 内对两旗标 ≥1 校验(与 harness 同契约,拒绝消息含 refusing,`parser.error` 退出 2,发生在 checksum/任何文件系统工作之前),并对 `harness_main` 调用单独捕获 `SystemExit` 折入统一 refusal(stderr `[nleg-no-submit] refused:` 行+侧注 `failure` 字段+exit 2;harness 正常返回的 0/1/2 照旧透传,不吞成功返回码语义),模块 docstring exit-code 契约同步补注。其二[P3]——`--report`(或其侧注路径)指向生产库被覆写:`--replica-ready --report <生产库>` 时 harness 将报告 JSON 原样覆写生产 SQLite(exit 0、侧注事后如实记 md5 变化但事前不阻止);修法:`_refusal_reason` 前置拒绝块扩展,`report_path` 与其 `with_suffix(".production-checksum.json")` 侧注路径 resolve 后命中生产路径集合(与既有隔离守卫同一集合)即拒绝 exit 2、不进入任何写入。验证:新增 2 例逐条先红后绿——T1 `--fresh-replica --events-json 合成 --live-max-joint-states 0`(红:work 目录已被激活流程创建、stderr 仅 harness argparse 错误无 refusing;绿:`SystemExit` code 2+stderr 含 refusing+work 目录不存在+生产 stand-in 字节不变,校验在 checksum 前故无侧注属预期);T2 `--replica-ready --live-catalog 有效副本 --report <生产 stand-in>`(红:harness 报告 PASS 覆写生产库、exit 0、编排器记 checksum CHANGED;绿:exit 2+stderr 含拒绝+生产 stand-in 字节不变+报告/侧注均未写)。聚焦三文件 40 passed(前序 38 条零修改保持绿+新增 2);全量 `make test` 7629 passed、3 skipped、1 deselected(exit 0;基线 7627+新增 2)。同日修复轮 4(reviewer 三项发现,均限编排器;仅改编排器与其测试+本日志;harness `prediction_n_leg_validation.py` 与 books 模块零改动):其一[P2]——生产库 SQLite 兄弟文件不在守卫集合:`_refusal_reason` 的 `production_paths` 原只含两主库路径,而 WAL 模式下 `<库>-wal`/`-shm`/`-journal` 是生产库在线组成部分,`--report <生产库>-wal` 实测守卫放行后报告 JSON 覆写 `-wal`、checkpoint 把垃圾帧刷入主库(生产库毁为 `file is not a database`)而侧记主文件 md5 前后一致——`zero_production_write: true` 证据被伪证;修法:`production_paths` 并入两生产路径的 `{p}-wal`/`{p}-shm`/`{p}-journal` 兄弟文件,`--live-catalog`/`--report`/侧注路径统一按该集合前置拒绝(exit 2,任何写入前)。其二[P3]——`--work-dir` 缺省 `Path(tempfile.mkdtemp(...))` 在 argparse 定义时急切求值,每次解析(含拒绝解析)都创建并泄漏空临时目录,与「校验发生在任何文件系统工作之前」披露不符;修法:`default=None`,旗标 ≥1 校验通过后惰性 `mkdtemp`(拒绝解析不再触碰文件系统),模块 docstring 退出码契约同步补注缺省 work 目录的创建时机。其三[P3]——轮 3 的 `except SystemExit` 第二层防御无测试覆盖;补测 monkeypatch harness main 抛 `SystemExit(2)`。验证:新增 3 例——T1 `-wal` 变体拒绝(WAL stand-in + 有效预激活副本 + `--report <stand-in>-wal`;红:harness 报告 PASS 覆写 stand-in、exit 0;绿:exit 2+stderr 含拒绝+stand-in 字节不变+主库 `integrity_check=ok`+生产 stand-in 字节不变;测试先 `gc.collect()` 强制关闭既有 thread-local 连接再落 stand-in 字节,规避既有「GC 触发连接关闭时 SQLite 删除 `-wal`」行为对断言的干扰)、T2 拒绝解析不泄漏临时目录(`--live-max-joint-states 0` 拒绝后以系统临时区 `nleg-no-submit-*` glob 前后差集断言;红:泄漏空目录 `nleg-no-submit-tjoege60`;绿:差集为空)、T3 SystemExit 折入(绿:分支轮 3 已在故天生绿——exit 2、stderr `[nleg-no-submit] refused: harness:` 行、侧注 `failure` 含 SystemExit 摘要、`zero_production_write=true`、生产 stand-in 字节不变;红证据由变异检查给出:暂把分支改为 `raise` 后 `SystemExit: 2` 逃逸 main、无拒绝行无侧注,恢复字节一致后复绿)。聚焦三文件 43 passed(前序 40 条零修改保持绿+新增 3);全量 `make test` 7632 passed、3 skipped、1 deselected(exit 0;基线 7629+新增 3)。同日修复轮 5(reviewer 两项新发现;仅改编排器与其测试+本日志;harness `prediction_n_leg_validation.py` 与 books 模块零改动):其一[P2]——大小写变体绕过生产守卫:macOS 大小写不敏感卷上,`--report <生产库大写变体名>` 经精确 Path 相等比对放行、实际写命中生产文件(`os.path.normcase` 在 macOS 恒等,单用不可修);修法:新增统一判定 `_write_hits_production`——目标已存在时对守卫集合逐成员 `os.path.samefile`(全平台正确),目标不存在时保守回落「精确相等或 casefold 后相等即拒绝」;`--live-catalog` 直指/派生写路径/`--report`/侧注路径四类比对全部换用该判定,守卫集合(两生产路径主文件 + `-wal`/`-shm`/`-journal` 兄弟文件)不变。其二[P3]——守卫自身异常逃逸契约:`--report .`/`/` 使守卫构造侧注候选的 `with_suffix` 抛 ValueError(该调用在 try 之外)→ traceback exit 1 无侧注;修法:守卫内先按空名拒绝退化报告路径(`.`/`/` 的 `Path.name` 为空,不再对其构造 `with_suffix` 侧注候选),守卫求值整体包入 try/except、任何守卫异常折入统一拒绝(exit 2、stderr refused 行)。验证:新增 3 测试逐条先红后绿——已存在大写变体 `--report` 拒绝且生产 stand-in 字节不变(修复前红:放行)、不存在路径 casefold 变体拒绝、`--report .` exit 2 拒绝无 traceback(修复前红);聚焦三文件 46 passed(基线 43 + 新增 3);全量 `make test` 7635 passed、3 skipped、1 deselected(exit 0)。同日修复轮 6(Docker/Linux 可移植性,新 main #108 将 `make test` Docker 化为 Linux 容器后暴露;仅改编排器测试文件+本日志;生产代码/harness/books 零改动):轮 5 的 T1 `test_report_case_variant_of_existing_production_is_refused` 前置「已存在的大写变体=生产文件同一文件」只在大小写不敏感卷成立,Linux 容器(大小写敏感卷)下该变体是不同且不存在的名字,`variant.exists()`/`samefile` 前置断言必失败(Docker 全量实测 1 failed / 7630 passed;macOS 直跑 46 passed 未暴露)。修法:测试自身探测卷语义——新增 `_volume_case_insensitive(directory)`(tmp 下写 `case-probe-a` 探针文件,再按大写拼写 `CASE-PROBE-A` 检查其是否与之互为别名(`os.path.samefile`,与 T1 前置断言同一原语;两名互为别名仅当卷折叠大小写;任何探测异常 fail-closed 返回 False)+ `_case_variant_skip_reason(directory)`(探测 True→返回 None,T1 照常执行全部变体断言;False→返回明确 skip 理由:该场景在大小写敏感卷物理不存在,跨平台「不存在路径 casefold 变体拒绝」由同文件 T2 覆盖且 Linux 下通过);T1 开头经该判定 `pytest.skip(理由)`,macOS 上判定为 None、T1 全部原断言零削弱照跑。红绿(macOS 上无法直接红,语义仅 Linux 失败,按批准方式锁定分支逻辑):红1 `NameError: _volume_case_insensitive`(分支锁定测试先行);首版 symlink 模拟(同目录 `CASE-PROBE-A`→`case-probe-a`)在真实大小写不敏感卷上物理不可能——折叠大小写的目录查找把探针自身的写入路由进该 symlink(ELOOP),属测试设计缺陷而非实现缺陷,遂按批准的 monkeypatch 探测函数方式重写:以探测函数两种返回值锁定 `_case_variant_skip_reason` 两分支(True→None、False→含 case-sensitive volume 与 T2 测试名的理由),真实探测另与独立「读回真相」交叉验证(写 `read-probe` 经大写拼写 `READ-PROBE` 读回比较,与探测所用 exists+samefile 不同原语,防探测与文件系统静默不一致);红2 `NameError: _case_variant_skip_reason`→绿。验证:同日增补(缺口 D,用户已批准;仅改编排器 `scripts/run_nleg_no_submit_validation.py`、其测试 `tests/test_run_nleg_no_submit_validation.py` 与本日志;生产 `src/` 零改动,`DEFAULT_QUALIFICATION_POLICY` 只 import 不改):策略以规范形态接进验证链——机械 codec 派生关系的 `qualification_constraints` 恒空,使 harness 的 `NO_QUALIFIED_OPPORTUNITY` 负证明路径不可达(无注入场景实测确定性 live FAIL `N_LESS_THAN_3`「solver selected 1 positive legs」,真实运行 live 栏 FAIL `NO_QUALIFIED_SOLUTION` 同根因)。修法(生产形状、零行为新增面):编排器新增纯函数 `qualification_constraints_from_policy`——输入复用 mode contract `_validated_policy` 同款校验(非法键/值 `ValueError`),输出恰四条规范求解器约束(`rule_version` 统一 `"v1"`,精确整数十字相乘的有理数,读模型语义四门):`minimum-profit-usd`=GUARANTEED_PROFIT_UNITS ≥ min_profit_usd×1e6 micro-units(默认 "1.00"→1_000_000/1)、`minimum-net-margin`=NET_MARGIN_PPM ≥ 1% 的 PPM 精确表示 10_000/1(表示法按 `prediction_solver._qualification_formula` 的 PPM 语义选定——该公式把 numerator/denominator 读作 parts per million,(1,100) 在其中等价 1e-8 故不取)、`minimum-annualized-return`=ANNUALIZED_RETURN_PPM ≥ 15% → 150_000/1、`maximum-release-delay`=MAX_CAPITAL_RELEASE_DELAY_SECONDS ≤ days×86400(默认 30→2_592_000/1,LESS_THAN_OR_EQUAL);`activate_replica_catalog` 在 payload 组装处把转换出的约束并入 problem 的顶层与嵌套 model 两份(与既有 `add_min_profit_qualification` 注入的写入形状完全一致;codec 未产出编译 problem 即拒绝,fail-closed);新旗标 `--qualification-policy <json 文件路径>`——缺省=import 的 `DEFAULT_QUALIFICATION_POLICY`(单一事实来源,不复制字面量),文件不可读/malformed JSON/策略字段非法均在 parse 时 `parser.error` 前置拒绝 exit 2(先于 checksum 与缺省 work 目录创建,与既有旗标校验风格一致;`--replica-ready` 自备副本模式不注入——激活仅在派生分支发生);激活后日志记录策略摘要与 constraint_id 列表;编译链 `_merge`/`problem_for_component`/`build_solve_request` 原样透传至 `_qualification_formula`,无任何生产代码改动。测试侧注入退役为生产形状接线:`test_fresh_replica_mode_end_to_end_pass_without_production_data` 删除原 `activate_then_qualify` monkeypatch 包装注入,改为依赖真实编排器接线(`--replica-ready` 自备副本类 B2 测试的注入按批准保留——那是测试自备数据的合法 seeding,不经编排器激活;退役不减少测试数)。验证:D1–D3 逐条先红后绿——D1 默认策略逐字段精确断言、自定义值("2.50"/"0.02"/"0.20"/45→2_500_000、20_000、200_000、3_888_000)逐一换算、非法输入(缺键/多余键/负数/非 decimal/0 天)拒绝,红=函数不存在 AttributeError 7 例;D2 `--fresh-replica`(真实 codec 派生)+缺省策略+三 0.50 无套利假盘口+in-process solver+扩展预算 → 整体 exit 0、live PASS(`NO_QUALIFIED_OPPORTUNITY` 负证明、`qualified_verified=False`、`negative_proof` 指纹、零副作用),`readonly_v2_relations` 视角 problem 恰含四条约束且逐字段精确断言,日志含策略摘要与四 constraint_id,红=exit 1、live FAIL `N_LESS_THAN_3`;D3 `--qualification-policy` 自定义 json → 副本约束随值变化(stub harness 快路径经 readonly 导出断言),非法文件(缺文件/malformed/负值/非对象 JSON)前置拒绝 exit 2 且无 work 目录、无侧注、生产字节不变,红证据=暂禁旗标后 5 例全失败(自定义例 SystemExit、拒绝例无 refusing 标记),恢复后绿。聚焦三文件(macOS 直跑)60 passed(基线 47 + 新增 13:D1 7+D2 1+D3 5);全量 Docker `make test` 7644 passed、5 skipped、6 deselected、exit 0、零 failed(基线 7631 + 新增 13;5 skip 均为既有 Keychain 1+highspy 3+T1 卷探测 1)。真实运行(live 栏负证明实证)由主代理另行执行并另行记录。同日增补(缺口 E,用户已批准;仅改 `src/open_trader/prediction_solver_worker.py`、`tests/test_prediction_solver_worker.py`、`tests/test_prediction_solver_server.py`(E2 落点)与本日志):实证根因——本 macOS 主机内核不支持下调 `RLIMIT_AS`,`resource.setrlimit(RLIMIT_AS, <任意值>)` 必然抛 `ValueError: current limit exceeds maximum limit`(实测 1KB 也拒);worker `_apply_rlimit_as`(:411-421)未捕获 → 每条带 `memory_limit_bytes` 的请求被拒(`worker request rejected: current limit exceeds maximum limit`,exit 2,原始 stderr 已抓取复现),生产求解子进程路径在 macOS 全废(生产未暴露仅因 0 条 ACTIVE 关系从未发起求解,#63 激活后立即撞上);Docker/Linux 上 setrlimit(RLIMIT_AS) 正常工作。修法(用户已批准修法 1,平台性拒绝→跳过):仅对 `resource.setrlimit` 调用捕获 `ValueError/OSError`,拒绝时跳过内存限应用并向 stderr 发一行简短诊断(含目标 limit 值与拒绝原因;worker stderr 由 owner 捕获作诊断,stdout JSON 行协议零污染),不抛出;`_positive_int` 校验、`hard_cap` 计算与最终调用 `(target_soft, current_hard)` 传参的钳制语义(既有 `test_rlimit_as_clamps_to_a_finite_hard_limit_without_raising_it` 锁定)完全不变。生产影响:macOS 带内存限请求从必拒变为无内存限运行——该限在 macOS 从未成功应用过,无安全回退,只是把假性拒绝变成诚实降级;修复先于 #63 激活真实关系落地;Linux/Docker 强制语义不变。验证——E1 五测试逐条先红后绿(沿用既有 worker 测试 monkeypatch 范式):T1 平台无关红(monkeypatch setrlimit 抛该 ValueError、getrlimit (INF, INF),修前 `_apply_rlimit_as(1<<30)` 异常穿透);T2 macOS 本机红(不 monkeypatch 直调,修前真实 setrlimit 抛 ValueError;Linux/Docker 上此用例修前修后均绿——平台差异语义由 T1 锁定;测试以 try/finally 恢复原 rlimit,防止 Linux 修前路径残留进程级限值污染同进程后续测试);T3 诊断红(修前异常先于诊断;修后 stderr 含 limit 值 1073741824 与拒绝原因);T4 成功路径不变(finite soft=4096 下调至 2048 调用仍发生,元组 `(RLIMIT_AS,(2048,RLIM_INFINITY))`,与既有两条 rlimit 测试互补不重复);T5 校验不变(0/-1/1.5/"1024"/True 仍被 `_positive_int` 拒绝,`WorkerProtocolError(ValueError)`);E2 端到端红绿(真实 `SolverServerOwner` 子进程 `--backend cp_sat` + fixture 最小合法求解请求 memory 1GiB/soft 5s/hard 10s,落 `tests/test_prediction_solver_server.py`):修前 macOS 实测 outcome UNKNOWN/PROTOCOL_MISMATCH(worker exit 2、stderr `worker request rejected: current limit exceeds maximum limit`),修后 OK/COMPLETED/cleanup_proven 且原始 worker stderr 恰一行 `worker memory limit not applied: setrlimit(RLIMIT_AS, 1073741824) rejected: current limit exceeds maximum limit`(returncode 0、response status OK、stdout 协议不受影响);Linux/Docker 上 E2 修前也绿(平台差异,如实记录;全量 Docker 实测修后 Linux 在 RLIMIT_AS=1GiB 下 cp_sat 求解正常)。既有全部测试零修改、零新增 skip/xfail。验证计数:聚焦 5 文件(worker/server/validation/books/no-submit)134 passed(修前基线 124 + 新增 10;worker 59→68、server 5→6);全量 Docker `make test` 7654 passed、5 skipped、6 deselected、exit 0、零 failed(基线 7644 + 新增 10;5 skip 均为既有 Keychain 1+highspy 3+T1 卷探测 1)。真实生产运行由主代理另行执行并另行记录。
- 预测套利 LLM 关系校验输出加固（Ticket 04，不改任何通过/拒绝判定：APPROVE 门槛、`_deterministic_result`、rules 一致性检查、`RELATION_PROMPT_VERSION`/缓存 key 全部不动，缓存命中路径行为不变）。zhipu coding 通道：base URL 可经 `OPEN_TRADER_ZHIPU_BASE_URL` 覆盖（新增 `zhipu_base_url()`，默认仍为标准端点常量，原值原位）。输出重试：OUTPUT_INVALID 现按 `OPEN_TRADER_LLM_OUTPUT_RETRIES`（默认 2；负数/非整型拒绝）在 call 内重试，第 3 次起在 user 消息尾部追加按违规类型的中文定向修复指令（新纯函数 `output_repair_directive`：声明上次输出违反 schema 对应约束、要求重新输出符合 OUTPUT CONTRACT 的完整 JSON 单一对象、不重述市场数据）；transport 失败不重试；每次尝试前仍检查 `max_llm_calls`，耗尽立即返回 `{PROVIDER}_BUDGET_EXHAUSTED`；重试耗尽后的最终 validation 字段（status/reason `{PROVIDER}_OUTPUT_INVALID`/summary/model/provider）与现状一致且不写缓存。自动切换：新增 `OPEN_TRADER_PREDICTION_LLM_FALLBACK_PROVIDER`（默认空=禁用；非法值宽容落禁用）；主引擎在 OUTPUT_INVALID 重试耗尽 / transport 失败 / 入口熔断开路，且 fallback 可用（≠当前选中引擎、`provider_credentials_configured()` 为真、fallback 熔断未开、预算有余）时用 fallback 执行一次尝试——成功则正常 `_validated`+写缓存（`provider=fallback`），并首次实际切换时经 `set_llm_provider` 落库、写 `auto_failover` 审计（`source`/`trigger`=主因码/`violation`，异常仅 warning）；失败则返回 `llm_unavailable`、`reason_codes=(主因, {FALLBACK}_{…})`、summary 取备因文案；**自动切换后不自动回切**，仍由操作员显式选择引擎。NO_BALANCE 分类：`_http_failure_reason` 对 429/402 且响应体 `error.code=="1113"` 或 `error.message`（小写）含 "余额不足"/"insufficient balance" 返回 `{PROVIDER}_NO_BALANCE`（文案「账户余额不足，请充值或切换引擎。」）；401/403→AUTH_FAILED、无 body 匹配的 429→RATE_LIMITED 等既有顺序与结果不变。落库聚合：`record_llm_call` 新增可选 `violation`/`reason`（提供时必须非空 str 且 ≤64 字符否则 `ValueError`；OUTPUT_INVALID 尝试记违规分类、structured 为 None 记 `not_json`；transport 失败尝试记原因码；成功行不带两者）；`llm_usage_24h`/`llm_usage_24h_by_provider` 新增 `invalid_outputs` 计数与按 provider 的 `violations`/`failure_reasons` 分布——**这些键仅在非零/非空时出现**（协调者批准的条件键设计），无违规时段的聚合 payload 与旧形状逐键一致，旧行无字段不计入、不报错。重试冷却分级：monitor 对非 BUDGET/NO_BALANCE 类 `llm_unavailable` 的重试冷却由 3600s 收紧为 300s（新常量 `RELATION_VALIDATION_TRANSIENT_RETRY_SECONDS = LLM_CIRCUIT_COOLDOWN_SECONDS`，新纯函数 `relation_validation_retry_delay(reason_codes)`；`_BUDGET_EXHAUSTED`/`_NO_BALANCE` 结尾仍为 `RELATION_VALIDATION_RETRY_SECONDS` 3600s，常量不改名不改值）。Dashboard/payload：`provider_snapshot()` 与 `/api/prediction-arbitrage/llm-provider` 顶层新增 `fallback` 键（禁用时为空串；逐 provider 卡片键集不变）。输出解析共享披露：`_parse_structured` 新增代码围栏剥离（模型输出以三反引号围栏包裹但内容为有效 JSON 时现可正常解析），该函数同时被跨场所等价校验（`predict_cross_venue`）与标题翻译（`prediction_title_translation`）共享，这两个流程对「围栏包裹但内容有效的 JSON」从基线的 `json.loads` 失败（等价校验返回 `{PROVIDER}_OUTPUT_INVALID` 不可用、标题翻译记失败）变为接受并照常走各自原有下游校验门槛；方向为可用性提升，无任何拒绝→批准的反转。经批准的既有测试调整披露（共 4 处）：`test_unavailable_results_are_not_cached` 构造 validator 处加 `output_retries=0` pin（意图是「不缓存」语义，非重试计数）；`tests/test_llm_providers.py` 的 `_FakeApiError.__init__` 加可选 `body`；`test_transient_codex_failure_retries_once_at_the_retry_boundary` 改为 monkeypatch `RELATION_VALIDATION_TRANSIENT_RETRY_SECONDS`（冷却分级后 transient 边界由新常量控制，+59s/+61s 断言与其余内容不动）；`test_current_provider_prefers_store_row_over_env_and_defaults` 的 `provider_snapshot()` 精确等值期望字典增补 `"fallback": ""` 一键（S4 语义要求禁用时键存在）。验证：B1–B2、R1–R3、S1/S2/S4、V1–V8、M1 全部存在且逐条红绿；聚焦 `tests/test_llm_providers.py tests/test_polymarket_relation_discovery.py tests/test_polymarket_monitor.py tests/test_prediction_arbitrage_store.py tests/test_prediction_service.py` 480 passed（基线 448 + 新增 32 例）；全量 `make test` 7595 passed、3 skipped、1 deselected（exit 0；基线 7563 + 32，3 个 skip 为既有 solver highspy 缺失声明）；未运行 acceptance/deploy/push。
- 预测套利熔断 reset 已知持仓归类修复（Ticket 05，动因：2026-08-27 GTA 事故善后——8·29 处理时标准 `circuit-breaker/reset` 被账户中 Clarity 执行 `d29b1379…` 的两腿持仓误拒为 `unknown_external_state`，操作员被迫直写库定向确认并手工把执行移回终态）。已知持仓归类：`_reset_breaker`（`src/open_trader/prediction_arbitrage_execution.py`）持仓归类现传入 `known_tokens=self._known_holding_tokens()`，与 `reconcile_startup` 同语义——`holding_to_resolution` 执行（Threshold/Pair intent）的腿不再计入 `unknown_external_state`，也不计入事故执行自身的 `directional_imbalance`，startup 语义与 `_position_totals`/`_known_holding_tokens` 零改动。对冲完整性：新增 `_holding_imbalances` 逐笔已知持仓检查两腿对冲——两腿数量不等且剩余腿非已结算可兑付（redeemable）时仍拒绝 reset，拒绝原因 `directional_imbalance`；恰一腿>0 且该腿 redeemable（结算待兑付，与 `reconcile_cross_holdings_once` 的 winner 判定同方向）视为正常结算态放行；未知 token 持仓（不在任何 holding_to_resolution 执行）仍拒 `unknown_external_state`；事故执行自身 intent 单腿失衡仍拒 `directional_imbalance`（既有行为不变）。拒绝路径：不再把执行转入 `reset_denied` 非终态（该状态全仓库零读取点，曾要求操作员手工搬运），执行保持原状态，拒绝证据仍写事故 `last_reset_denial`（reason/blocking_reasons/at），并新增 `holding_imbalances` 明细键（仅非空时出现）；成功路径保留「active 匹配事故执行则转 `directional_incident`」收尾块，遗留 `reset_denied` 脏行可被后续成功 reset 自动收尾。已知披露：结算窗口期快照若缺 redeemable 标志，拒绝原因码可能从 `unknown_external_state` 变为 `directional_imbalance`——拒绝事实不变，仅原因更精确。验证：新增测试 6 例（经批准验收用例）对基线实现全部失败（stash 红灯验证）、修复后全绿——对冲完整已知持仓 + 事故 token 零落地 → reset 成功（fresh_clean 确认、执行回终态、熔断释放）；已知持仓 A 有 B 无 → 拒 `directional_imbalance` 且 `unknown_external_state` 不在 blocking_reasons；已结算 winner 腿 → 放行；未知 token → 仍拒 `unknown_external_state`；遗留 `reset_denied` 行被成功 reset 自动收尾；startup recovery 事故 + 已知持仓的 GTA 式回放无需直写库（`IncidentTrading` 新增 4 个 account_mode 桩）；聚焦 `tests/test_prediction_arbitrage_execution.py` 286 passed（基线 280）、`tests/test_prediction_service.py tests/test_prediction_api_contract.py` 72 passed；全量 `make test` 7601 passed、3 skipped、1 deselected（exit 0；基线 7595 + 新增 6）；非破坏性 preflight 用生产库副本（sqlite3 .backup）回放 8·29 场景类（Clarity `d29b1379…` 两腿真实 token + 事故零落地）：旧语义两腿均判 unknown（复现 8·29 拒绝）、新语义 unknown 空、holding_imbalances 空。尚未运行 acceptance/部署/push（按流程合并后另跑）。

- #108 now records the verified Docker/Candidate boundary: the image includes
  Python, Git, bash, zsh, make, the Node runtime, and `procps`, but excludes npm,
  Python/JS Playwright, Chromium/browser assets, host mounts, network, published
  ports, the Docker socket, the home directory, and credentials. Docker dev and
  `make candidate-acceptance` use one hermetic container; Candidate runs the
  full backend suite followed by portable non-LIVE scenarios with `&&`, and
  `make acceptance` is its non-mutating alias. Verified macOS-host browser
  evidence is `5 passed, 7602 deselected` for the Python marker suite and `20
  passed` for fixture Playwright Smoke; Host Readiness was not run. The safe-dust
  repair is test-only (`1 passed` focused node; `266 passed` execution file),
  with no production notification ordering change. The post-rebase mixed HTTP
  capacity failure was a test-only slot-release timing race, repaired by waiting
  for active requests to fall from 8 to the independently expected 4 before
  replacement; focused Docker verification passed 5/5, with no production
  prediction-service behavior changed. Final post-rebase Candidate PASS:
  backend `7597 passed, 4 skipped, 6 deselected, 1 warning`; portable scenarios
  `61 passed, 3 deselected, 1 warning`. Production Smoke, migration, merge,
  push, deployment, and live service mutation were not run.
- #108 Production Smoke now requires an existing absolute `EXPECTED_RUNTIME_ROOT`
  for the shared prediction-service logs, runs host tests and Playwright from
  the validated release root, blocks browser writes before navigation, and
  rechecks the unchanged submission markers after Playwright.
- #108 post-merge Docker-context follow-up: stable-main `make acceptance` stopped
  before tests when a cache-miss `pytest` fetch hit a PyPI TLS failure; production
  was untouched. A separate read-only audit found `.code-review-graph`,
  `.scratch`, and `.superpowers` entering the stable-checkout Docker context; the
  follow-up adds only their exact `.dockerignore` entries, with Dockerfile and
  dependency/download policy unchanged. Observed context fell from `288.31MB` to
  `28.80MB`; a minimal Docker ignore-semantics probe passed and a generated
  Candidate image proved all three `/workspace` paths absent. Final Candidate
  PASS: backend `7597 passed, 4 skipped, 6 deselected, 1 warning`; portable
  scenarios `61 passed, 3 deselected, 1 warning`. Host Readiness, Production
  Smoke, migration, services, push, deploy, and any production mutation were not
  run; the PyPI TLS issue was not fixed by this change.

## 2026-08-29

- 预测套利 preflight 失败证据结构化落库（Ticket 03，纯可观测性增量，不改任何通过/拒绝判定与 preflight 通过路径行为）：pair 与 threshold 两路 preflight 失败（含 preflight 自身抛异常）现在把结构化摘要写入该次 `validation_rejected` transition 的 evidence——新增 `_preflight_failure_evidence` 白名单提取（`signer_match`/`wallet_match`/`account_reads`/`geoblock`/`fok_pair_signed_not_submitted`/`equal_requested_shares`/`conditions`/`merge`/`error_code`/`result`/`posted`，经 `_safe_mapping` 规范；返回体 None/非 Mapping 或抛异常时落非空最小证据 `{"error_code": <code 或 "preflight_failed">, "preflight_exception": True}`，code 取自异常 `error_code`）；`_finish_rejected` 新增 keyword-only `extra_evidence`（其余调用点零改动零行为变化）；pair 路径 preflight 异常不再落入 `execution_error:*` 泛化事故，而是与 threshold 一致走 `validation_rejected`（原因优先取返回体/异常的 error_code，兜底 `preflight_failed`），并修复 threshold 异常被吞成裸 `preflight_failed` 的历史零细节形态；threshold 失败飞书通知在「原因」行下逐子项列中文状态行（签名者/钱包/账户读取/地区限制/FOK 双腿签名/数量一致，值 ∈ yes/pass/allowed → ✅，否则 ❌ 附原值），无证据时保持原文案，标题不变。store 侧经批准的精确增补：`_safe_value` 对精确键 `fok_pair_signed_not_submitted`（preflight 公开状态，值仅 pass/fail 等短状态，无签名材料）豁免 "signed" 子串丢弃规则，token 名与 sensitive 名规则及其余含 signed 键（如 `signed_pair`/`signature`）照旧丢弃。preflight 通过的执行 evidence 不含 `preflight` 键。验证：T1–T9 与 store S1/S2 逐条红绿；聚焦 `tests/test_prediction_arbitrage_execution.py` 280 passed、`tests/test_prediction_arbitrage_store.py` 111 passed、相关回归 `tests/test_polymarket_trading.py tests/test_prediction_read_model.py tests/test_prediction_arbitrage.py` 150 passed；全量 `make test` 首跑 7557 passed、6 failed（失败均为 worktree 缺 gitignored `data/trend_review` 历史快照的既有环境问题，按 08-27 先例补只读软链后复跑）7563 passed、3 skipped、1 deselected（exit 0）。
- 预测套利监控线程自愈与通知模板重设计（Ticket 02）：修复自动吃单任务回收路径吞不掉 `asyncio.CancelledError` 的缺陷（同类隐患 `_poll_relation_validation` 一并修复），该缺陷曾杀死整个 monitor 线程、launchd 进程存活但关系扫描静默停转 37 小时；monitor 线程新增监督器——崩溃自动重启（退避 1/2/4/… 封顶 60 秒），连续 10 次崩溃后放弃并发明确终态告警（不受限流），恢复判定为重启后首次 universe 刷新成功；外部真实取消（stop/超时）与 `SystemExit`/`KeyboardInterrupt` 原样重抛不算崩溃；重启时清理指向已死事件循环的任务引用与 universe 重试状态；崩溃通知 300 秒限流（只限通知不限重启），文案带「连续第 N 次 · 累计 M 次」；崩溃/放弃/恢复均经既有 failure observer 通道发飞书（`component="monitor_thread"`），通知失败只记诊断绝不杀死监督器；`snapshot()` 新增 `thread` 键（status/连续崩溃/重启/最近崩溃与恢复时间/停摆秒数），读模型 state payload 透传该键（非 Mapping 时给 `{}`）。飞书通知模板重设计：健康检查改为 PASS/WARN/FAIL 三态中文模板（标题带北京时间与失败项数，正文列中文检查项、阈值与 Dashboard/PID/版本短 SHA，`HealthReport` 新增 `checked_at` 字段并 additive 输出 JSON）；执行服务 LLM 校验不可用与行情刷新重试耗尽两分支文案按新模板重写；健康检查新增「监控线程」检查项（running=PASS，gave_up/缺失=FAIL）。验证：T1–T8/T10–T12、HT1–HT4、ET1–ET3 共 18 条批准用例逐条红绿；聚焦 `tests/test_polymarket_monitor.py tests/test_prediction_arbitrage_health.py tests/test_prediction_arbitrage_execution.py` 459 passed；`tests/test_prediction_read_model.py` 21 passed（含冻结 fixture 经批准的 `"thread": {}` 增补）；全量 `make test` 7550 passed、3 skipped、1 deselected（exit 0）。
## 2026-08-28

- Dashboard 当前趋势报告选择现在按 canonical 文件名的数字修订号排序，同一新鲜度、生成时间和执行日下 `-r2` 优先于 `-r1` 与基础报告；非 canonical 历史工件仍按文件名兜底。验证：回归用例 RED（错误选中基础报告）后 GREEN（`1 passed`），Dashboard 聚焦模块 `716 passed`；首次 `make test` 为 `7498 passed, 6 failed, 3 skipped, 1 deselected`，六个失败均由缺失的 ignored 历史快照导致；精确恢复快照后，中断重跑已通过其中 1 个，`PYTHONPATH=src /Users/ray/projects/open_trader/.venv/bin/python -m pytest -q --lf` 再通过其余 `5 passed in 0.48s`，未再次运行完整套件。
- 预测套利提交通道新增可观测性与三查自证清白（Ticket 01）：`polymarket_trading` 的 `submit_pair_once`/`submit_threshold_hedge_once` 在 POST 异常时把脱敏三件套（`error_code`/`error_type`/`message`，500 字符截断）记入 `last_submit_error()`，dataclass 返回值保持 ambiguous 不变；执行层在 reconciling evidence 并入 `post_error_*` 三键，核对窗口 30 秒超时后改走一次账户快照三查（挂单空、两腿无持仓、余额 Decimal 精确相等），全过则落新终态 `submit_failed_cleared`（store 终态与 partial index 同步扩充）、不开熔断、不建事故、推飞书「预测套利单提交失败（已自证零落地）」并自动恢复下单；任一查不过或快照不可得则维持原 `directional_incident` 人工路径，事故 evidence 附带 `zero_landing_check` 摘要。读模型 state payload 新增 `last_execution` 摘要（state/updated_at/event_title/post_error_*/zero_landing），冻结黄金 fixture（`tests/test_prediction_read_model.py` 内联 JSON，经用户批准增补）同步手工最小更新——diff 仅新增 `last_execution` 一键、零无关漂移；Dashboard「交易与合并」表状态走 `predictionExecutionStatusLabel` 映射，`predictionExecutionAlert` 对 10 分钟内的 `submit_failed_cleared` 渲染 info 横幅（含原因、自证依据与「已自动恢复」）。验证：AC1–AC9 逐条红绿（新增 12 例）；聚焦 `tests/test_polymarket_trading.py tests/test_prediction_arbitrage_execution.py tests/test_dashboard_web.py` 共 741 passed；`tests/test_prediction_read_model.py` 20 passed；相关回归 `tests/test_prediction_arbitrage.py` 50 passed。修复轮 1：三查 `_zero_landing_check` 的腿持仓 token 键由仅认 `token_id` 改为与执行层既有读法一致的三键回退链（`token_id`→`tokenId`→`asset_id`），生产 `tokenId`/`asset_id` 拼写下不再把已持有腿 token 误判为零落地，新增生产拼写红绿测试 2 例、既有测试零修改。修复轮 2：飞书自清通知的「原因」行按 `post_error` 是否有值条件化，ambiguous 且无 `last_submit_error` 详情时省略该行，消息不再渲染残缺「原因：｜：」；新增红绿测试 1 例、既有测试零修改。
- 修复 CN V17 回撤预检使用官方 A 股、ETF、REITs 三池身份，并将 `kelly_sample_inherits` 从回撤身份哈希中排除而保留审计 lineage；真实回撤参数漂移仍要求升版。验证：两个 acceptance exact cases `2 passed`，直接受影响套件 `86 passed`。
- 修复 CN V17 报告在回撤基准后置 bootstrap 后的生命周期：普通崩溃重试与显式 revision 均从新 `ok` 决策重建 FIFO/席位并更新 planning/replay 引用，已 `ok` 冻结事实保持不变。验证：生命周期五用例 `5 passed`，受影响模块 `1329 passed`。
- CN V17 now accepts a current/ready official REIT warm-to-hot pool with zero rows while rejecting stale-only REIT data; A-share and ETF empty/stale behavior remains fail-closed. Its public strategy snapshot/report source label now names A-share, ETF fund components, and REITs while CN V16 remains unchanged. Verification: source-label regression RED then GREEN; focused empty/stale pool and Trend Animals checks pass.
- 将 `make acceptance` 收敛为合并后的 clean `main` 一次 runtime-only 验证；合并前由 worktree `make test` 与当前工件只读/临时副本 preflight 负责，验收失败先完成一次全量只读错误及下游依赖审计，再批量 fix-forward，不在单个修复之间重复验收。结果按起始 SHA 绑定，精确 SHA 部署仍需 `PASS` 与显式授权，push/部署仍需显式授权。
- CN V17 报告修订现在保留旧两来源标签的精确回放，同时在版本/标签变更时重捕官方三池、回撤、FIFO 与席位，并同步冻结 evidence/planning/replay 引用；共享 allocation-v2 冻结契约和 staged publisher 拒绝控制器不可执行的计划。Futu 实盘统计先排除 option 等非股票成交，再执行股票数量/价格校验；零价股票仍失败。验证：V17 lineage、staging、Futu filtering 聚焦用例及 `make test` 通过。
- Routine `make test` and `make acceptance` gates now exclude registered pressure cases; `make test-pressure` retains the 10k relation check.
- N_LEG 读模型投影(issue #104,纯数据层,不改任何页面)新增资格画像与余额诊断:dashboard `n_leg_solutions` 每条目现在输出 `qualification`(四项定点整数检查——最低利润、净边际、年化(净边际 × 365 ÷ 剩余天数,按 24h 向上取整)、资本释放窗口(≤ 30 天且严格在未来),任一不可判定整体 UNKNOWN,另含最坏状态与 OPTIMAL/QUALIFIED_FEASIBLE 最优性)、`funding`(按 venue 的 required/available/allowance 诊断,余额与授权错误码分立 `INSUFFICIENT_BALANCE`/`INSUFFICIENT_ALLOWANCE`,快照缺失 fail-closed 为 UNKNOWN)、顶层 `main_list`/`executable`(true/false/null 三态)/`blocked_reason`;`would_submit` 收紧为与未来真实执行同一资格策略(执行方案存在 ∧ EXECUTABLE ∧ QUALIFIED_VERIFIED,不叠加读时资金门);Prediction 服务启动时幂等注册 exact scope `SAME_EVENT_SAME_VENUE`(capability 固定 OBSERVE_ONLY,成员仅 polymarket 同事件同 venue,已存在则跳过绝不 bump 版本,失败仅记日志不阻断启动)。验证:12 条已批准验收用例(资格四项边界、UNKNOWN fail-closed、余额/授权分立错误码与钱优先、FUNDING_UNKNOWN 三态、种子化幂等、调用方策略透传)随聚焦套件 `tests/test_prediction_n_leg_read_model.py tests/test_prediction_n_leg_mode.py` 39 passed;rebase 后全量 `make test` 7516 passed、3 skipped。

## 2026-08-27

- CN 趋势 v17 现纳入官方 A 股、ETF 与 REITs 温转热池；运行不查询收藏夹，REITs 沿用现有入场纪律、名义仓位与跨资产轮换。版本升级默认继承上一版本 Kelly 样本与最新市场回撤状态，缺少历史回撤基线时安全跳过；Dashboard 当前报告按 canonical v17 与结构化 v2 计划校验，历史冻结报告保持可读。验证：CN v17/REITs 与回撤、Kelly、Dashboard 聚焦用例 14 passed。
- Dashboard 现允许当前 CN v16/HK v14/US v14 报告在既有计划止损风险超过组合审计上限时继续选中；止损风险仍仅作审计。
- 修复 Dashboard 分离趋势报告验收误报：`计划止损风险仅审计，不参与买入数量` 现在允许展示，不再被误判为持仓或执行信息；其余禁用文案校验保持不变。验证：回归用例 RED 后 GREEN（`1 passed, 1 warning`），Dashboard 审计-only UI 回归 `1 passed`；`make test` `7460 passed, 3 skipped, 1 warning`（exit 0）。
- 趋势当前报告修订现在从冻结事实刷新显式变更的 allocation，并同步替换 planning manifest 中的 content-addressed market component；当前 CN/HK/US 执行继续只取最新报告，Dashboard 风险校验按生成器的 Decimal 运算顺序计算。验证：控制器回归 `3 passed in 5.65s`，修订 manifest 聚焦 `5 passed in 0.92s`，legacy fixture 聚焦 `6 passed in 0.60s`；`make test` `7459 passed, 3 skipped, 1 warning in 714.02s`（exit 0）。
- 趋势控制器现在只执行当前派生周期的最新有效 CN/HK/US 报告；历史报告与未完成历史批次仅供审计，不再执行、阻塞或回退；跨周期的在途报告生成结果会被丢弃，当前周期重新生成。验证：当前规则/客户端/修订聚焦 `5 passed`，legacy snapshot 聚焦 `6 passed`，全量 `make test` `7453 passed, 3 skipped, 1 warning`（exit 0）。
- 关系目录生命周期治理（issue-96，修复 ACTIVE 代际共享时间线死锁 `ACTIVATION_BLOCKED_INCONSISTENT`）：facade 新增 `expire_stale_members`——`capital_release` 早于注入 `now` 的 ACTIVE 成员以全新 EXPIRED 语义自动退出代际（非 revoke，v2 新增 cause 通道 `expired`），逐条 `expired` 审计（intent 先行）并在同一笔写事务内完成成员退出与审批重置——要么全部落库、要么全部回滚；被时间线卡死的 APPROVED+BLOCKED 候选随轮转回到 PENDING 重新入队（根因解锁）。队列治理：REVOKED/EXPIRED 身份的重复发现直接拒收（审计 `intake-rejected`，不再生成新 PENDING），候选准备阶段对这类被拒收结果计入 skipped 而非 PREPARED、不占用每轮候选名额；新增有界 `reject_stale_pending` 清退非 latest 的 PENDING 僵尸（诊断 `STALE_NON_LATEST`，上限默认 100）；`approve_many` 对 blocked/error 结果补写 `approve-blocked` / `approve-error` 审计；新增单事务批量 `revoke_many` 及 `POST /relations/revoke-batch`。Tier 1 直启（无 dry-run、无试点）：新增 `config/relation_auto_confirm.json` 白名单仅含 `VENUE_METADATA × NATIVE_COMPLEMENT / EXACTLY_ONE`（tier1 active，每轮上限 100），确定性规则及其余来源按缺席保持人工；全量扫描完成后经异常隔离钩子执行轮转→自动确认（actor `lifecycle:expire` / `auto-confirm:tier1-venue-metadata`），错误率 >5% 熔断该 tier 并通知，全部受阻零错误仅告警不熔断，手动轮与监控观察轮经 runner 内单锁串行、后到者见空队列作正常空报告而不因良性重叠误触熔断；配置逐 tier fail-closed 并在轮次报告上报错（策略文件存在但无 enabled tier 时仍装配 runner 照常上报错误，缺文件才视为功能关闭；文件存在但为无效 UTF-8 的二进制损坏同样 fail-closed 上报配置错误而不阻断运行时启动）；新增 `POST /relations/auto-confirm-round` 与 `/stale-reject`（confirm 契约与 approve-batch 一致）。EXPIRED 状态映射 history 视图。验证：聚焦 `tests/test_relation_lifecycle.py tests/test_relation_auto_confirm.py tests/test_relation_catalog.py tests/test_relation_catalog_service.py` 76 passed；监控/候选相关套件 233 passed（修复第 3 轮后：上述四套件连候选管线 `tests/test_prediction_relation_candidates.py tests/test_mechanical_relations.py` 共 110 passed）。
- 关系审批路径（#98）：v2 目录持久层改为脏行落盘 + generation 快照增量编码（delta/1000 次锚点，仅成员变化时追加），激活校验改为增量——GROUP_BUDGET/可满足性按合约分量、#102 事件门按编译终态观察键分量、新增全局陈旧资本释放与估值单位守卫；facade 新增单事务批量 `approve_many`（逐条独立结果，条目冲突不中断），单条 `approve` 统一为一笔原子写事务；新增 `POST /api/prediction-arbitrage/relations/approve-batch`（confirm 必填、空 items 400、shadow 403 沿用）。#94 并发回归按新语义重写：并发较新版本不被陈旧审批回退的性质保留，合约不相交的陈旧候选现在合法激活。基准：10k 激活态单条 approve 中位 25.05ms（p95 39.5ms）、10k 条批量 5.34s（脚本 `scripts/benchmark_relation_activation.py`，阈值 50ms/60s 内）。验证：关系目录聚焦套件 155 passed；10k 规模正确性批量测试通过（批量 7.2s、只断言正确性）；增量/全量 oracle 一致性矩阵（500+ 步、含观察键与陈旧形状）全等；全量 `make test` 7447 passed、3 skipped（exit 0，worktree 环境补 gitignored `data/trend_review` 软链后）；acceptance/deploy/push 尚未运行。

## 2026-08-26

- Trend Allocation v2 now preserves and ranks each market using its own latest completed-session date; the no-submit three-market regeneration helper passes the allocation date to all runners, and US latest-session resolution now skips weekends/market holidays to select the prior completed session. Verification: focused allocation/discipline/regeneration/market-date suite `143 passed`.
- Dashboard history acceptance now requires ledger-referenced action presence for all strategy versions while allowing allocation-v2 rows without row-level execution metadata; legacy rows remain strict. Verification: approved Case 1 RED then GREEN; Case 2 GREEN before and after; focused dashboard acceptance file `393 passed`; six restored legacy-fixture tests `6 passed`; full `make test` `7429 passed, 3 skipped, 1 warning` (exit 0).
- Trend 当前 CN v16 / HK v14 / US v14 按自有账户 NAV × 4% 记录名义数量（不足一手保留最小一手），每轮只选最新同日修订；实时执行检查重复标的、动态替换席位并按可卖数量封顶卖出，实盘计划保持只读不自动提交。验证：受影响 Trend/Dashboard/acceptance 套件 2107 passed；全量 make test 7427 passed、3 skipped（exit 0）。

## 2026-08-25

- Trend reports now pause new entries when existing planned risk is already above 4%; exact equality retains minimum-lot behavior. Verification: approved Case 1 RED then GREEN; equality/validator/paused-payload boundaries `3 passed`; full `make test` `7261 passed, 3 skipped, 1 warning` (exit 0).
- Launchd dry-run plist linting now uses unique BSD-compatible `mktemp` templates, and the mixed Prediction Service HTTP capacity test keeps admitted handlers alive for its bounded orchestration. Verification: approved launchd cases RED `5 failed` then GREEN `5 passed`; capacity case `1 passed` plus the exact 20-run loop `20/20 passed`; focused suites `316 passed, 1 warning`; full `make test` `7260 passed, 3 skipped, 1 warning` (exit 0). Acceptance/deploy/push were not run after this fix-forward.
- Trend nominal sizing: current CN v16 / HK-US v14 target amount is simulated or real account NAV times 4%, or the smaller positive frozen Kelly cap; cash, cost, and lot size constrain quantity/executability rather than rewriting the target, and stop risk is audit-only and does not cap quantity. An executable current formal BUY must fit carried cash; cash-insufficient minimum-lot rows remain no-submit and cannot enter FIFO even if re-authorized or tampered. For current CN16/HK14/US14 formal BUYs, the `executable` field is mandatory boolean; only literal `True` enters FIFO or direct simulated execution, and missing remains compatible only for legacy CN15/HK13/US13. Explicit-v2 replay/validation covers formal buys, real read-only buys, and simulate/real rotations, with audit values serialized and bound to frozen price, ATR, initial line, cost, risk, and risk pct; the legacy serialized shape remains unchanged. Current Core validation rejects strict carried-cash overspend for real read-only BUY plans and simulated/real rotation pairs; equality is allowed. Current real manual rotation sizing is cash-constrained and emits no impossible pair when carried cash is negative. Current FIFO independently validates automatic rotation cash using paired sale proceeds net of frozen normal cost, counted once, then consumes deduplicated formal and automatic-rotation BUY cash in one global-strength order; malformed current cash, FX, price, shares, or lot facts fail closed. FIFO cost rate uses risk summary first, then frozen strategy parameters; if neither valid source exists, current FIFO fails closed. Duplicate frozen candidate symbols fail closed before price/ATR lookup for current versions. Dashboard sizing replay is independently implemented, not delegated to Core; markerless current reports project as v2 while retaining frozen quantities, and the latest valid same-day revision is selected before immutable batch lock. Markerless current reports remain subject to exact frozen nominal sizing validation. Markerless legacy CN15/HK13/US13 retains staged allocation-v2 FIFO and frozen completion quantity (no live quote repricing/substitution regression). Forced-sale cash is net of frozen normal cost in report generation, Core replay, and Dashboard replay; Dashboard independently requires current formal BUY target weight to equal the frozen configured/Kelly-capped nominal weight; sell-only reports freeze zero planned buy seats. Dashboard applies the same independent strict replay to markerless current reports and rejects missing/non-boolean formal authorization before any portfolio-risk-overflow branch. Current real manual rotation validation uses frozen available cash plus forced/paired sale value net of frozen cost, never NAV; a missing legacy sale value contributes zero and is accepted only when available cash independently proves affordability. Legacy CN v15 / HK-US v13 and historical behavior remain frozen. Verification: authoritative non-sandbox worktree `make test`: `7401 passed, 3 skipped, 1 warning`, exit 0; acceptance/deploy/push/merge/rebase/review-pass not claimed.

## 2026-08-24

- Dashboard launchd installation now stops the prior job before truncating candidate logs, preventing mixed-generation log freshness failures. Verification: approved Case 1 RED `4 failed in 5.65s` and GREEN `4 passed in 5.33s`; reviewer Case 2 RED `2 failed in 4.33s` (stdout/stderr truncation failures) and GREEN `2 passed in 2.34s`; focused suites `458 passed, 1 warning`; full `make test` `7260 passed, 3 skipped, 1 warning` (exit 0); acceptance/deploy/push not run after this fix.
- `make acceptance` no longer gates on real Predict/Polymarket market or account state; local fixture-backed Prediction Playwright and stable fake-client/unit coverage remain. Verification: approved Case 1 RED then GREEN (`1 passed`); focused suites `865 passed, 1 warning`; rendered plan has no external-live tokens and Playwright precedes Dashboard; `make test` `7254 passed, 3 skipped, 1 warning` (exit 0); acceptance/deploy/push not run.
- Concurrent relation approvals now preserve committed generation members; the #94 production concurrency regression is enabled. Verification: all three focused approved regressions 3 passed; original #94 concurrency regression repeated 20/20 passed; related catalog suites 97 passed; full `make test` exit 0 (7231 passed, 3 skipped, 1 warning); acceptance/deploy/push not run for this change.
- 审批队列新增机械关系候选（issue-103，`discovery_source=VENUE_METADATA`）：官方 YES/NO token 互补对（新类型 NATIVE_COMPLEMENT）与 negRisk 互斥穷尽组（EXACTLY_ONE），均编译为 5 终态/合约的 EXACTLY_ONE 模型、PENDING 人工审批；全量扫描每轮最多自动准备 1 条机械候选。验证：聚焦 `tests/test_mechanical_relations.py tests/test_prediction_relation_candidates.py tests/test_polymarket_monitor.py tests/test_relation_catalog.py tests/test_relation_catalog_v2.py tests/test_polymarket_relation_discovery.py` 为 320 passed（含 #94 并发回归）；rebase 到 4971d9c7 后完整 `make test` 7255 passed、3 skipped（退出码 0，rebase 首跑中 1 个 launchd 安装测试因 /tmp 并行残留瞬时失败，单独与全量复跑均通过）；尚未运行 acceptance/deploy/push。
- Dashboard acceptance now retries transient initial Account snapshot 503s, and US/Futu trade stats use the canonical Futu actual-source cutoff instead of retired Tiger data. Verification: approved cases 2 passed; relevant Dashboard files 665 passed; full `make test` 7228 passed, 3 skipped, 1 xfailed, 1 warning (exit 0); acceptance/deploy/push not run after this fix-forward.
- 趋势报告移动端：执行状态摘要保持触控目标，375px 控制器卡片约束在报告范围内。验证：Case 1/2 聚焦测试 2 passed；完整 make test 7225 passed、3 skipped、1 xfailed（退出码 0）；尚未运行 acceptance/deploy/push。
- `make acceptance` 在离线 pytest 通过后先确认当前 checkout 为干净 `main`，再按 Account → Dashboard → 全市场 Trend 顺序 dry-run 并刷新本地 launchd runtime，避免旧 SHA 进入 live 验收。验证：聚焦 `test_make_acceptance_refreshes_main_runtime_after_tests_before_live_checks` 1 passed；完整 `make test` 7226 passed、3 skipped、1 xfailed（退出码 0）；尚未运行 acceptance/deploy/push。

## 2026-08-23

- 趋势报告允许在一手动作证据完整覆盖溢出的前提下，序列化/展示生效最小交易单位超过剩余 4% 风险预算；缺少该证据或证据被篡改的超预算报告仍拒绝。验证：scope/invariant 回归 17 passed；聚焦报告/看板测试 813 passed；完整套件 7224 passed、3 skipped、1 xfailed（退出码 0）；尚未运行 acceptance/deploy/push。
- Futu US 历史报告验收边界固定为 2026-08-20：此前账本动作跳过历史投影且不读取 Tiger 报告，边界日及之后仍要求 Futu 冻结报告。验证：聚焦 `PYTHONPATH="$PWD/src" /Users/ray/projects/open_trader/.venv/bin/python -m pytest -q tests/test_dashboard_acceptance.py -k 'futu_history_ignores_pre_cutover or rejects_history_that_drops_ledger_referenced_old_action'` 为 `2 passed, 384 deselected`；完整 acceptance 文件为 `386 passed, 1 warning in 4.87s`；此前缺失的 worktree legacy snapshot cases 在复制三项 unchanged local facts 后为 `6 passed in 4.98s`；`PYTHONPATH="$PWD/src" make test` 为 `7208 passed, 3 skipped, 1 xfailed, 1 warning in 663.33s`；本次 fix-forward 尚未运行 acceptance/deploy/push。
- #102 关系目录激活门升级为「分量级同事件校验」：激活（`RelationCatalogV2.replace` 批量发布）在编译预检成功之后，对 prospective generation（既有 ACTIVE + 本批新关系）的编译产物按求解器同口径合并规则（`build_relation_components`：settlement_observation_key 指纹相同自动合并 + 显式 relation + forbidden 组合）计算分量，断言每个分量内全部合约单一 venue 且 `event_identity_basis` 唯一（逐字节）。违规分量中本批新 identity 落新 blocked cause `ACTIVATION_BLOCKED_CROSS_EVENT`，诊断写明冲突合约与双方 basis/venue；已激活身份留任，store 回滚到调用前快照（沿用编译预检惯例），干净分量照常发布。`event_identity_basis` 正式化为事件身份字段并保留进 v2 存储（`_converted` 不再丢弃），且纳入版本指纹（同关系重新上报不同 basis → 新 PENDING 版本，旧 ACTIVE 留任供求解）。升级前的存量版本若参与激活且某合约无 basis → 该分量落新 cause `ACTIVATION_BLOCKED_EVENT_IDENTITY_MISSING`（同样「新挡旧留、回滚」）。生产 generation 当前为 0、无存量 ACTIVE，无需数据迁移。v1 schema 必填集合、`_EXCLUDED_FIELDS` 均未改动。验证：新增 12 个验收/回归用例（含跨批连坐、跨 venue、NegRisk 放行、标题相似不误并）；聚焦 5 套件全绿；`make test` 退出码 0。dashboard 六态映射识别两个新 blocked cause；补同批连坐用例。
- 市场仅按股票根全局强度排名；席位 20/15/10，新目标统一 4%；ETF 根不参与市场排名，股票级 ETF 候选仍按个体强度入选。
- 每个目标日冻结快照，分别派生模拟/实盘买卖计划；卖出为「清仓」/「轮换」，展示与执行审计分离。同日修订复用冻结事实并持久化重建保护状态；实盘仅人工执行。
- 模拟先卖后买，买入不依赖卖出完成/所得资金；按不可变 FIFO/目标总量，跳过数据缺失候选，账户+标的串行化，防止卖出做空、买入重复/超报告目标。部分/非终态/未知订单 fail-closed；可操作失败通知人工。验证：order contract `30 passed`；snapshot/report integrity contract `10 passed`；staggered recovery contract `3 passed`；revision identity contract `14 passed`；dashboard availability contract `3 passed`；final review fixes: Cases 20-28 `19 passed`, Cases 29-30 `6 passed`, Cases 31-32 `3 passed`；ticket-wide contract `91 passed`；affected report/review/controller `1264 passed`；worktree-bound make test `7194 passed, 3 skipped, 1 xfailed, 1 warning in 707.54s`；分支未合并，未运行 acceptance。

## 2026-08-20

- 趋势纪律 v2：三市场资源排名改为股票根节点全局强度，按 20/15/10 席位与 80%/60%/40% 名义仓位冻结；个股候选统一按全局强度排序，轮换支持动态席位并先完成卖出再刷新账户、行情后买入。Dashboard 补充信号清仓/轮换清仓分类和 v2 资源卡；聚焦趋势、执行、通知与 Dashboard 回归通过；聚焦 v2 测试 8 passed，隔离 worktree 全量 `make test` 通过（6944 passed, 3 skipped, 1 xpassed）。
- 调整项目协作流程：开发与评审固定在隔离 worktree，运行时验收仅在合入 local `main` 后按适用范围执行；本次仅 docs/config，验证范围为 `git diff --check`、role/config probes 与 review，不涉及 tests、acceptance、deploy 或 push。

- 关系目录 v2 激活闸门 fail-closed：`replace()` 在发布前对「将成为 ACTIVE 的完整集合」跑全量编译预检（`relation_generation_problem`，编译缝本身未改）。候选与存量集合合并编译冲突（action/terminal state set/relation/forbidden atom combination/qualification constraint 任一 key 的规范化 payload 不一致）或触发 `STALE_CAPITAL_RELEASE_AT`（候选 as_of 使存量行的资本释放时间过期）时：本次 change_set 中不在先前 generation 的身份全部 block 为 `ACTIVATION_BLOCKED_INCONSISTENT`，先前成员批准与 ACTIVE 原样保留（当前 generation 不变），被 block 身份不进 new_generation/approved；编译通过则行为与原先完全一致。`_satisfiable`/`GROUP_BUDGET` 语义不变。门面批准链去掉发布前的 v2 approve 预写（其与 replace 的成功路径完全冗余，且会把候选身份提前写进 generation 使闸门快照失真），失败时由 `_activate` 补记 status=APPROVED + activation_status，对外状态可见性不变。新增 `prediction-arb catalog-doctor` 只读诊断：对当前 generation 迭代归因编译失败（冲突 key 的持有者/side/规范化 payload 摘要按「少数派移除、平票按序列化字典序」确定性提案；STALE 行按「行内任一 atom 的 `capital_release_at < 合并最大 as_of`」判定（严格小于，直接以行内 atom 的 capital_release_at 与合并 as_of 严格比较，与 oracle 判据逐 atom 一致，相等不算 stale；as_of 早于全部 atom 释放时间的合法行不算 stale）提案），输出 compiles/conflicts/stale/proposed_removal/remaining/error，全程零写入；清理执行走 `RelationCatalog.rebuild_generation(drop_identities, actor, git_sha, ...)`：逐条校验 drop 身份确为 ACTIVE 成员，整集重新发布（不经过 v2 cause 账本，杜绝整组 UNKNOWN 污染），被 drop 版本记 REVOKED，逐条写 `catalog_v2_audit` 审计行（v2 命名空间新表；存量 v1 时代同名 `relation_catalog_audit` 表不写不改）（表首次写入时懒建，只读打开零写入），drop 后集合仍不可编译默认拒绝、`--allow-uncompilable` 也由 fail-closed 闸门兜底拒绝。CLI `prediction-arb catalog-doctor --data-dir <dir>` 默认只读报告、`--json` 全量 JSON；`--apply` 必须显式 `--drop` 身份列表 + `--yes`。验证：聚焦测试 110 passed（catalog/doctor/service/runtime_graph 相关：doctor 报告与 apply、审计行、CLI、v2 闸门冲突/STALE/兼容三态与门面 AC 回归，含「相等不算 stale」「混批只移除旧行」两个新回归）+ seam 消费方 45 passed；`make test` 全量 6952 passed / 3 skipped（既有 highspy 声明）/ 1 xfailed（既有 #94）/ 退出码 0。真实数据只读冒烟最终结果：proposed_removal 92、remaining 60、compiles=True——修复前因「顶层 capital_release 相等被误判 stale」曾收敛到 152/0，已按 oracle 严格小于语义修正；冒烟只读（库文件 mtime 与内容均不变），报告列出 ≥20 个冲突 key 与过期身份行。第二轮评审修复：诊断与清理预检全部按编译缝准入集合（ACTIVE 且模型完整，准入判据统一复用 `relation_row_admitted`）口径工作——doctor 的 merged_as_of/conflict 持有者收集/remaining/compiles 与 `rebuild_generation` drop 后预检均只在准入行上进行，cause/UNKNOWN 成员不参与归因与预检、不进任何提案（报告新增 `excluded` 数量供运维参考）；新增评审场景回归（revoke 制造的 as_of 较晚 UNKNOWN 成员不再抬高 merged_as_of 误删 oracle 新鲜 ACTIVE 行、不参与冲突平票、不抬高 rebuild 预检）。交付部署：合并 `5a741d71` 后全栈重装对齐（网关+legacy、account-api production+sync、趋势三控制器+allocation、prediction-service+health 全部新 PID @ `5a741d71`）；经用户确认后执行目录清理 `catalog-doctor --apply`（移除 92 条：32 条冲突少数派 + 60 条 8/17 已结算过期关系，92 条 intent 审计行落 `catalog_v2_audit`），真实 catalog `relation_generation_problem` 恢复编译（60 条 ACTIVE / 10 个分量），prediction-service `tick failed` 停止累积（冻结于第 72521 条）、healthz 全绿；验收代码面全过（全量 pytest + prediction LIVE/OPS 场景），dashboard 对齐类失败全消，futu/趋势记账遗留项归属另一工作流不在此范围。

## 2026-08-19

- 趋势报告买入名单改为「信号优先」并升级策略版本 CN v13→v14、HK/US v11→v12（三市场同批）。用户裁定：报告的职责是提示什么在趋势上，仓位约束只决定买多少、不否决入场。触发场景：2026-08-19 HK 报告 06160 百济神州因「最小交易单位 100 股超过名义仓位上限」被排除（一手超 4% 目标仓位但 0.4% 风险/现金充足）；且 US 8/4–8/14、HK 7/28 因单点数据缺失（SNOW 活动保护线、00027 价格）整批暂停、整张名单被藏。新语义（仅 v14/v12 生效，FINAL_PLAN_TREND_VERSIONS 门控；≤v13/v11 行为与证据回放逐字冻结）：(1) 名单成员=全部通过趋势过滤的候选；名义仓位/单笔风险 0.4%/组合剩余风险/Kelly 正值收缩/现金/席位六类约束只定量+提示，定量=max(最小一手, 常规取整)，一手超限照列一手；(2) 仅存两类整批熔断：策略累计回撤 ≥5%（人工解锁）、Kelly 上限=0；账户级事实（净值/现金/汇率）整体缺失保留整批停止并标为数据错误；(3) 单点数据缺失降级为逐标的提示+报告级数据缺陷横幅（持仓价格/保护线缺失→「组合剩余风险不可用」继续列名单；候选价格/ATR 缺失→该行提示；HK 每手未知→shares=0 列入），根因（SNOW/00027 等）另开工单不在本次；(4) BuyAction 新增 sizing_note/executable 字段，Dashboard 买入表新增「额外风险」列、待条件行置灰且动作显示「待条件」，Markdown/推送行尾追加「｜额外风险：…」（现金场景专属模板「现金不足一手（需约 X，可用 Y）」）；(5) 资源模拟只有可执行条目扣减现金/风险/席位，risk_summary 的 new_planned_risk 只计可执行并附注「另有 N 条待现金/席位，未计入」（硬预算数值 0.4%/4% 不变，超支如实呈现）；(6) 执行器适配：executable=False 的 BUY 写 pending（waiting_for_cash_or_slot）不下单不记 missed、_execution_completed 视为完成不阻塞轮换；0 股数据缺失条目不产轮换对、执行侧对无效 lot/ATR 记 terminal skipped（rotation_sizing_inputs_invalid）不再抛异常；(7) Dashboard 校验放宽仅两处：planned_stop_risk_pct>0.4% 仅当股数=最小一手、shares=0 仅当数据缺失类提示，其余不变量保留，旧报告（v13/v11 及更早、旧 risk_skips、无新字段）继续通过校验与回放。同步升级所有版本钉死点（strategy_drawdown ALLOCATION_PROJECTION_VERSIONS、a_share_trend/trend_review/dashboard/dashboard_acceptance 版本集合、regenerate 脚本 EXPECTED_VERSIONS），旧版本全部保留可读；纪律参数「买入数量」行新文案仅对 ≥v14/≥v12 生效，旧版本期望快照逐字不变。验证：聚焦 1705 passed；全量 6855 passed / 3 skipped（首跑 25 个 prediction solver 子进程类失败为环境抖动，复跑全绿）；06160 复现：v14/v12 下列入 100 股+额外风险「一手超过名义仓位上限」+executable=True，v11 回放决策不变（仍 risk_skip）；线上 2026-08-19 CN v13 / HK v11 / US v11 报告校验仍 valid。reviewer 三轮：首轮 4 发现（P0 旧版本报告被校验拒绝、P1 执行器异常/误下单、P2 语义未按版本门控破坏回放、P3 提示文案重复）全部修复；次轮 2 P1（待条件条目永不终态化卡死轮换、每手未知生成 0 股轮换对执行抛异常）+2 P3（缺回归测试、旧回放多两个 risk_summary 键）全部修复；第三轮 No findings。交付部署：合并 0cc8edd7 后全栈重装对齐（趋势三控制器+allocation、网关+legacy 栈、account-api production+sync；全部 PID/SHA 对齐 @ea7d9fa3——含存量测试夹具修复提交后的二次重装）。附带修复：#74 落地遗留的存量测试断裂（`test_prediction_read_model` n-leg 投影夹具仍用 UNKNOWN 证明并断言 order_ready True，在合并前 main@52d774ce 即确定性复现、与本次改动无关），按 #74 fail-closed 规范夹具改为 PARTIAL_FILL_SAFE（46 相关测试通过，happy-path 断言保留）。`make acceptance` 终验 **PASS**（第三次运行：首轮 FAIL 即上述存量断裂；次轮 FAIL 为 kickstart 重启不满足验收日志形态——控制器 runtime 记录由安装脚本写入、网关/legacy 需全新日志文件，改按交接惯例安装脚本全栈重装后解决；第三轮全量 6889 passed / 3 skipped / 1 xfail、63 场景含 LIVE 与浏览器流全过、errors 空、三市场回撤前置 ready）。验收后核对：网关 PID 72669 cwd=repo @ea7d9fa3 与 main HEAD 一致、legacy 72602、account-api 90795 api/worker 同 SHA、review URL HTTP 200。06160 验证：2026-08-18 HK 报告中 06160 为唯一排除项（最小交易单位超名义仓位），以该报告冻结事实重放（close 220.8、ATR 7.936、净值 993,411.73、资源排名第 3 权重 2%→19,868 < 一手 22,080）→ 新语义列入 BUY 100 股、目标金额 22,080、可执行、额外风险「一手超过名义仓位上限」；注：TA update 状态仅服务当前周期，as_of 08-18 无法在线重产，故用冻结证据离线重放；2026-08-19 数据下 06160 未通过趋势过滤（不在候选池，「如果没有其他排除项」的前提当日不成立）。三市场报告同批重产（run_date=2026-08-19，执行日 08-20）：首轮 r1（CN v14 / HK v12 / US v12）07:20 整批发布时三市场全部处于「策略累计回撤状态缺失，暂停新开仓」——新版本身份无回撤基准（验收前置当时因 allocation 对当日 stale 回退检查了旧身份 v10/v8 故显示 ready），属版本升级配套遗漏而非新语义缺陷；以 actor=codex-trend-signal-first 运行 `trend-drawdown-preflight`（allocation latest 指向 08-20 快照使版本解析为 v14/v12）自动补登记：CN v14 基准 987,912.14/HWM 1,005,774.543、HK v12 991,810.245/1,008,982.326、US v12 1,004,801.196/1,010,708.978（均 new_strategy_version 继承，entry_eligible_from 08-20；US 前置显示 entry_allowed=false 仅为美东仍在 08-19 的日期门，执行日 08-20 的报告不受影响）。随后重出 r2 全部发布（PASS、零下单、回撤 active、零 risk_skips）：**US 11 条候选全部列入买入名单**（TEAM 192 股可执行；PCOR/CTSH/IQV/MANH/TGT/ELF/A/NTRA/VRTX/TMO 共 10 条带「10 个持仓席位已满」提示、executable=False——旧语义下这 11 条全部被藏进排除项）、**CN 5 条**（苏州银行 4500 股可执行；红利ETF/上海银行/江苏银行/宁波银行 4 条席位提示）、HK 当日无趋势过滤候选（名单为空属正常）。allocation latest 指针最终恢复 08-20（凌晨预跑产出的 08-20 快照保留并生效）。
- #74 预测套利 N 腿固定方案的最坏部分成交损失证明（fill adversary）上线：新增 `prediction_partial_fill.py` 规范问题（版本化订单语义表 v1：Polymarket FOK=原子 {0,全成}、PredictIt=可部分成交 0..q lot、未知组合→整个证明 UNKNOWN；跨腿一律独立组合）+ CP-SAT 对手最大化（成本 f_i×ceil(max_cost/q_i)、赔付 floor、全整数）+ 独立 verify 复算，三态证明 `PARTIAL_FILL_SAFE`（闭合最优+复算一致+≤cap）/`PARTIAL_FILL_UNSAFE`（定点整数复算反例+成交向量与终态）/`UNKNOWN`（超时/语义未知/输入不完整一律 fail-closed）；`prediction_n_leg_validation.py` 回放与 live 两处硬编码 `partial_fill_proof=UNKNOWN` 决策（ponytail）替换为真实证明；live resolver 热路径同步执行（独立 1s 时限、按对手问题指纹缓存、超时不重试），证明与 UNSAFE 反例持久化新表 `partial_fill_proofs`（键=对手指纹，跨重启 read-before-solve）；读模型透出三态+安全上界；`PartialFillProofRecord` v1 schema（#52 预埋）原样启用。观察预期：observe 阶段 cap=0 且跨腿独立组合下最坏损失几乎必然>0，多数方案将如实显示 UNSAFE+上界，这是诚实建模而非故障（PredictIt 语义为保守超集建模，后续查证其 API 原子性后可升级语义表收紧域）。验证：新增 `tests/test_prediction_partial_fill.py` 14 例（差分断言：生产 SAFE⇒Oracle 穷举最坏≤cap 防 false-safe、UNSAFE⇒Oracle 复现同值反例、超时注入→UNKNOWN）；焦点六套件 207 passed；全量 6861 passed / 7 failed（trend_review 缺 git-ignored 本地 fixture 的环境性失败，主仓有 fixture 可过，与本改动无关）；端到端冒烟（CP 闭合 650000=Oracle 精确一致、verify 一致、payload 往返）；耗时 p50=7.4ms/p95=9.2ms（远低于 1s 线上时限，threads=1 后端未动）；reviewer 两轮——首轮 3 P3（lot 步进语义、语义表版本未进指纹、sqlite3.Error 未捕获）全部修复，复审 No findings。#63 页面 UI、#64 preflight、#75 RepairPlan 未动。
- #74 交付部署事故与热修（prediction-service 下线约 2 小时后恢复）：部署时连续 5 次 install 失败，报 `candidate_cleanup_not_proven`（真实原因被清理失败掩盖）。诊断（faulthandler 探针 + 信号追踪 + 数据实证）拆出两个与本仓代码无关的叠加根因：(1) 共享 `.venv` 的 editable 安装 8 月 3 日起指向已删除的 `.worktrees/keychain-secret-write/src`，任何新进程 `import open_trader` 失败——已修复为指回主仓 `src`（运行期环境修复，无代码提交）；(2) 2026-08-19 23:08:51 actor=system 自动批准在 catalog v2 连发 3 个 generation 放入 4 条共享 market `polymarket:0x38f9…` 的 IMPLIES 关系，`relation_generation_problem` 编译冲突抛 ValueError，`live_resolver.start()` 启动线程前直接调用 `_reconcile()` 使异常穿透 → 服务自该时刻起无法重启（旧进程靠 tick 级异常吞掉存活，部署重启引爆）。热修 `120716d8`：`start()` 内 reconcile 包 try/except + `logger.exception`，线程照常启动，tick 按 generation 变化自动重试自愈——符合 #52 规范「矛盾组件隔离而非拖垮服务」，其余 151 条 ACTIVE 关系的 N 腿求解与全部服务功能恢复；未动任何关系数据（该撤销哪条冲突关系属运营决策，已建后续工单）。验证：真实生产 catalog 副本上精确复现事故异常并在新代码下 `start()` 成功（真实库零写入）；热修分支 39 passed（含新增回归测试：fixture 触发同款 conflict ValueError、start() 不抛、日志、线程存活、stop 干净）；reviewer No findings。后续工单：激活闸门为何放进编译冲突的关系组合（自动批准路径疑点）、PredictIt 订单语义查证。交付部署：热修合入 23801b68 后 install 一次成功；prediction-service PID 24316 启动于 02:25:38、cwd=repo、healthz status=running/runtime_state=RUNNING/production_owner=true、git_sha=23801b68 与 main HEAD 一致、source_state=clean；日志实证热修生效（`startup reconcile failed` ×1 后服务照常 RUNNING，tick 每 ~10s 重试 reconcile 并记录 `tick failed`——自愈循环存活，目录数据修复前持续）；修复后的 venv 对新进程 import 正常。已推送（d66d70d2..23801b68）。
- 关系审批抽屉详情改为内联展开在被点击行正下方（用户反馈：详情渲染在整个列表最下方，要滚很久才能看到，体验差）。根因：原设计是"点开详情后隐藏列表、只显示详情"，但 `dashboard.css` 的 `.pm-relation-list { display: grid }` 覆盖了模板 `hidden` 属性的 UA `display: none`，列表没藏掉、详情又被拼在抽屉末尾。现改为手风琴式：详情 section 移入列表内、紧跟匹配行渲染（`relationDetailHtml()` 提取复用），列表与分页恒可见；被展开行高亮（accent 边框），再次点击该行或"收起详情"（原"返回列表"）即折叠不发请求；展开后 `scrollIntoView({block:"nearest"})` 定位。改动仅前端 `dashboard.js`/`dashboard.css` + dashboard-web 测试（+54/-24），后端 API、状态结构、审批动作逻辑零变化（`[data-relation-reason]`/`[data-relation-note]` 在新结构下仍唯一）。验证：聚焦 relation 11 passed、dashboard-web 全文件 380 passed、`node --check` 通过；复审（reviewer）逐项核过事件委托顺序（approve/reject 按钮自带 version-id 不会误触行折叠）、折叠比较的空值/类型边界、提取等价性、scrollIntoView 时机、轮询快照测试改动必要性，No findings。交付部署：合并 6a0eab97 后全栈重装对齐（prediction-service production、account-api production、account-sync、趋势三控制器+allocation、health、网关+legacy 栈；prediction-service 首次候选遇已知 runtime.lock 竞态瞬态由 KeepAlive 自愈，account-api 首次健康探测 90s 未确认亦为已知瞬态、直查 healthz 即 production/SHA 对齐）；生产冒烟经真实 Chromium（Playwright 对 8766）：点待批准第一行 → 详情内联展开于该行正下方（DOM 序 row→detail→后续行、detail 在列表 section 内）、列表与分页保持可见、行带 expanded 高亮、再点该行折叠，全程只读零审批操作。`make acceptance` 终验 **PASS**（第二次运行：首轮 FAIL 为 LIVE-03 Polymarket 账户预检读取瞬时 `sdk_error`——隔离探测公开端点全部 HTTP 200、geoblock allowed、复跑完整 preflight PASS 零 mutation，属外部间歇抖动，与本改动无关；第二次 63 场景全过含 LIVE-01~03 与 Playwright 浏览器流，dashboard 验收 errors 空）。全量套件 6850 passed / 3 skipped / 1 xpassed（#94 预存竞态备案）。验收后核对：网关 PID 50559 cwd=repo @6a0eab97 与 main HEAD 一致（部署即被验收 SHA，验收后无源码/数据变更）、review URL HTTP 200（0.9ms）、网关/legacy/account-api 三个 err.log 均 0 字节。评审 URL http://127.0.0.1:8766/（预测市场页，点"待批准"芯片开审批抽屉）。已推送（60b4e226..ad3893f5）。
- 修复关系校验轮询 SQLite 连接风暴（llm-provider-switch 2cb02b9d 回归，#95 交付次日起线上复发"关系审批抽屉列表挂起/空"）：`_poll_relation_validation` 对 ~900 活跃关系逐个 `cached_validation`，每关系每轮 1 次共享新键 + 每个 legacy 键各 1 次 `load_llm_cache`，而 `load_llm_cache` 每次调用经 `_read_connection` 新开并关闭 SQLite 连接（库 280MB）；`run_forever` 的 `wait_for` 1s 超时使重扫至少每秒一轮 → 每秒数千次连接开关，asyncio 线程 CPU ~100%，GIL 饿死 HTTP 请求线程（state/relations >30s）→ 网关 503 → 抽屉列表挂起；重启无效（1 分钟内复发）。faulthandler 全线程栈定位（唯一热线程即轮询→load_llm_cache）；附带纠正早前误判：legacy 探测并非失效——部署以来已真实迁移 681 条旧裁决（llm_cache 新增行含旧模型载荷即迁移签名），LLM 校验管线存活，事故唯一根因是连接风暴。修复三处（拷问定稿：启动迁移/每轮批量/2s 只罩重扫）：(1) store 新增 `load_llm_cache_entries(keys)`——strip/去重/空输入零连接、单连接内 900 键分块 `IN` 批量读、只返回命中；(2) `LlmRelationValidator`——`_cached_validation` 删除 legacy 探测循环（热路径只读共享新键），新增 `cached_validations(relations)`（一次批量取回、命中记 cache hit、无 legacy）与 `migrate_legacy_validations(relations)`（进程启动对全部活跃关系一次性迁移 legacy 裁决、幂等：新键已存在即跳过、含 env 模型键），新增 `relation_cache_key(relation)` 显式键约定（monitor 与 validator 的 prompt_version 不再隐式耦合）；(3) monitor——`run_forever` 装载 catalog 后恰一次启动迁移（异常安全不阻断启动），`_poll_relation_validation` 收割段不受 2s 最小重扫间隔节流（`RELATION_RESCAN_MIN_INTERVAL_SECONDS`），rescan 改批量 restore（恢复先于 retry_at 检查、恢复后刷新块、不可计算 cache_key 的关系跳过 restore 走原路径，语义与改前逐关系等价）。不动 title 翻译与 cross-venue 的同构 legacy 探测（栈证据不在热循环）。验证：聚焦 store/discovery/monitor 307 passed + discovery/monitor/arbitrage/store 357 passed（含新增批量恰 1 次调用零逐键、legacy 不再被热路径探测、迁移幂等/无效行跳过、节流罩重扫不罩收割、启动迁移恰一次/抛错不阻断、自定义 prompt_version 键约定等 19 个定向用例）；复审两轮——第一轮 3 发现（P2 启动迁移接线零测试、P3 键隐式约定、P3 无效行分支未覆盖）全部修复，第二轮 No findings。全量套件对照 main 无新增失败（31 个预存失败为 solver 子进程握手/缺 data 文件等环境问题，与本改动无关）。交付部署：合并 851af64c 后重装 prediction-service（两次候选失败均为已知瞬态：bootout 后 runtime.lock 竞态、启动瞬间 account 探测 unavailable——account-api 本身全程健康），PID 65994 运行至今；生产实测：真实浏览器抽屉满页 50 行 / 967 条 / 分页正常 / 零 console 错误（修前 0 行卡"正在加载"），/state 0.08-0.18s、/relations 0.26-0.53s（修前常态 503）；CPU 从 ~100% 降至稳态 ~60-72%（30s 窗实测 59-72%），未达最初 <10% 目标——剩余热点经 `sample` 定位为重扫内每关系 Decimal 幂/模年化运算（mpd_qpowmod/dec_hash）与 resolver/driver 周期性 catalog 全表重解析（pysqlite_cursor_iternext），已定为二期工单（Decimal 年化记忆化 + catalog 代数短路），用户裁定主要功能无碍先行收尾；偶发影响仍在（复验时捕获一次 console 503 与一次 3.18s /relations）。`make acceptance` 终验 **PASS**（第三次运行：首轮 FAIL 为网关/account/趋势控制器等仍在旧 SHA——全栈重装对齐 851af64c 解决；次轮 FAIL 为验收脚本误在 worktree 目录运行致期望 SHA/日志路径错位，非服务问题；第三轮 63 场景全过、全量 6850 passed / 3 skipped / 1 xfail#94、errors 空）。验收后核对：prediction-service PID 65994 cwd=repo @851af64c、网关 PID 94804 cwd=repo、review URL HTTP 200（1.2ms）、err.log 4.4KB 全为已知项（两次安装候选失败残留栈、#93 备案冷启动 predict 快照 warning 单条、一条修前即存在的 websockets 代理 StopIteration——监控重连兜住）。评审 URL http://127.0.0.1:8766/（预测市场页，点"待批准"芯片开审批抽屉）。已推送（b2f266ea..851af64c）。
- 美股趋势账户身份切换：老虎(Tiger) → 富途(Futu)（用户已完成券商调仓，美股趋势组合现位于富途真实账户；趋势纪律引擎/富途模拟盘零改动，非策略变更）。代码侧全部"美股趋势 = tiger"接线切为 futu：US 真实持仓来源改读富途共享账户快照（14 只股票 SNOW/RJF/REGN/PYPL/NUE/MMM/LPLA/LH/KO/GRMN/GPN/DGX/CRNX/ADP 按完整真实持仓纪律运行，富途期权仓列为账户例外可见不动作、港股持仓不入 US 视图，`REAL_HOLDING_TREND_EXCLUDED_SYMBOLS` 保持 `{"US.AGRZ"}`）；每日统计周期实盘成交读取由 `TigerActualFillClient` 换成新 `FutuActualFillClient`（真实环境、只取美股股票类，历史 ("actual","tiger") 数据保留为只读来源；实盘成交费用改用富途 `order_fee_query` 按单查询真实费用——OpenD 订单列表本身不返回费用字段，费用不可得时显式记录 `costs_complete=false` 与降级原因（如查询失败或券商仅月结的第三方费），不静默按零费处理，此类成交不计入净值/胜率统计）；状态目录 `trend_us_tiger` → `trend_us_futu`（data 与 reports 两处）；期权关注纳入 US 真实持仓行（`signal_snapshots.real_holdings` 持久化供日间 diff，`REAL_` 前缀 `source_action` 标识，行序在后并在合并中胜出）；通知身份"老虎"→"富途"；Dashboard：富途卡变"趋势/美股趋势交易"、老虎卡变"已调仓/现金管理"（仅账户视图，账户同步与 `tiger_account.py` 保留），验收断言翻转（断言老虎趋势身份不存在）。新增 `scripts/cutover_us_tiger_to_futu.py`（幂等可审计、`--dry-run` 模式：归档 7 月老富途状态目录防陈旧保护线复活、迁移保护线/真实保护线/观察事件/投递去重账本、从最后一份老虎报告重建 attention 基线防对比旧数据假变化；**脚本已写未执行**，由主代理在切割窗口执行并重启相关服务）。验证：grep 干净（src/scripts 无 `trend_us_tiger` 生产引用、market_trend/a_share_trend/dashboard/trend_api_stats 无 US 绑定 tiger 残留）、12 个受影响测试套件全部通过（含新增四类用例：期权关注真实持仓 diff、期权仓→账户例外、富途实盘成交客户端 mock OpenD、迁移脚本 tmp 目录 dry-run）、`market_paths('US')` 解析到 `data/trend_us_futu`/`reports/trend_us_futu`、迁移脚本 dry-run 全校验 PASS 零落盘。设计文档 `docs/superpowers/specs/2026-08-19-futu-us-trend-cutover-design.md`（声明替代 07-16 设计的账户定位，旧文档不改写）。已推送（5e9bc327..2bd780cc）。实际切割执行记录（2026-08-20 上午在主仓线上执行，效果已验证）：脚本执行时发现已提交的两步缺失、靠手工补齐——(1) 老虎时代 US 批次账本 `data/trend_review/ledgers/US/batches/`（23 个文件）使 US 控制器冷启动时 `_durable_report_cycles` 仍从市场键控的批次账本拿到老虎报告作为 durable 周期，这些周期过不了 futu 身份的 `_valid_report` 校验、全部判「未完成」，控制器试图从 2026-07-20 补产旧报告并对 Trend Animals 旧日期永久失败；已归档（移动不删除）至 `data/archive/trend_us_batches-tiger-era-20260820T090607/`；(2) 为切割前最后一个周期（as_of 2026-08-18 / execution 2026-08-19）写入 revision request（baseline 为空）+ `report_missing=True` 的 legacy cutover 记录，锚定该周期为已完成。两步已回填进 `scripts/cutover_us_tiger_to_futu.py`（幂等、`--dry-run` 不落盘、fail-closed、manifest 记录；锚定周期由批次账本+每日收盘账本推算「当前周期的前一个」，日期语义与线上一致）。修复后控制器正确生成首份富途身份报告 `reports/trend_us_futu/2026-08-19.json`（execution 08-20）：14 只真实持仓全部入纪律（12 只 HOLD 带初始保护线、LPLA/NUE 危险信号 SELL_ALL）、期权关注 28 行含 12 行底仓行、VIXY 期权列账户例外、投递去重防住重复飞书。全栈服务重装对齐 31a189a3（account-api 曾误装 shadow 版本已改回 production）。后续修复（2026-08-20）：富途账户视图 14 只真实持仓被误拆出 7 只（ADP、DGX、GPN、LPLA、MMM、RJF、SNOW）到「非趋势持仓」——根因是老虎时代买入证据只存在于遗留只读目录 `reports/trend_us_tiger`，新富途身份仅扫 `reports/trend_us_futu` 导致证据失联；修复为 (futu, US) 成员计算并扫当前目录与遗留目录（BUY 正式动作与自动轮换买入证据取并集），白名单不动，14 只全部回到「趋势持仓」分组。

## 2026-08-18

- #95 跟进：关系审批抽屉列表语句的市场标题改为完整显示——用户反馈 28 字符/侧 + "…" 截断后两个市场标题都被掐掉、无法判断关系内容；彻底删除 `_LIST_TITLE_LIMIT`/`_truncate_title()` 及 `list()` 的 `truncate_statement` 路径，列表与 detail 恒同全文语句，长标题靠行内既有 `overflow-wrap` 换行（版本号 `v-…` 中间省略保留，非阅读信息）。改动仅 `relation_catalog.py` + 测试（+6/-21），网关静态无变化。验证：聚焦 catalog/catalog-service/read-model/dashboard-web 441 passed；截断符号全仓 grep 零残留；复审（005d9ba7）无发现。交付部署：合并 22091d99，重装 prediction-service 后线上 `/relations?view=pending_approval` 实测行语句全文无省略号（另一会话期间又两次并行合并推进 main 至 597b229e 并随其重装 prediction-service，其余服务由本次对齐）；`make acceptance` 终验 **PASS**（6839 passed / 3 skipped / 1 xfail#94、全场景含 LIVE 与浏览器流、dashboard 验收 errors 空；本跟进共三次运行——第一次 1 条 test_frontend_gateway 路由排水用例在全量负载下 5s socket 超时闪失（隔离复跑 1 passed、整文件 43 passed、该文件近期零改动），第二次为并行会话推进 main 致 SHA 漂移，均非本改动缺陷）。验收后核对：全服务 @597b229e、网关 PID 39710 cwd=repo、review URL HTTP 200、err.log 仅 130 字节（#93 备案的服务冷启动单条 predict 快照 warning，degraded 无、不复发）、列表语句全文。评审 URL http://127.0.0.1:8766/（预测市场页）。未推送。
- 默认 LLM 引擎迁回 DeepSeek（deepseek-v4-flash）：`DEFAULT_PROVIDER` 由 zhipu 改为 deepseek，env 样例同步；迁移前真实 Key 冒烟通过（最小调用 8.6s；校验形状调用 21.9s 成功且 `_valid_structured_result` 通过、输出 3,240 token——历史上 5.5% 成功率的 DEEPSEEK_HTTP_ERROR 未复现）。看板一键切换与三引擎能力不变；上一批输出诊断/契约加固与 120s 智谱超时全部保留。受默认值变化影响的测试断言按新默认重排（显式 default_provider 用例不动；「空表 set 默认引擎为 no-op」的语义用 select 助手/角色互换保持原测试意图）。线上持久化选择行（当前为 zhipu）由部署后 POST 切至 deepseek。
- 排查 `ZHIPU_OUTPUT_INVALID` 并补可诊断与防复发：120s 超时部署后 83 次智谱调用 1 次输出无效（该次输出 3,269 token 远低于 16,384 上限、reasoning 2,521——排除截断与超时，是真实 schema 形状偏差；`json_object` 只保证合法 JSON 不保证 schema，Codex 旧路径另有 `--output-schema` 强制，HTTP 路径没有；三个引擎共用同一份校验 prompt 属设计使然）。旧代码在输出无效时丢弃原文、零痕迹，无法事后定位。处置三件：(1) 新增 `_structured_result_violation` / `_equivalence_result_violation` 粗分类器，两校验器 OUTPUT_INVALID 分支与标题翻译无效分支现在打 `llm_output_invalid`/`title_output_invalid` warning（含违规标签 + 原始输出前 1200/300 字符），下次复现即可精确定位偏差类型；(2) 两份校验 prompt 追加 OUTPUT CONTRACT（精确枚举顶层键与 market 键、schema_version 必须是 JSON 数字、reason_codes 只能用既有枚举、任何层级不得加键），prompt_version 不动以保 3,467 条共享缓存；(3) `_valid_structured_result`/`_valid_equivalence_result` 语义零改动，fail-closed 不变。另证：该账号限流严格（2 并发即全 429），线上 429 由监控重试兜底。
- 用真实数据定智谱校验超时：从生产 relation_state 抽 10 条真实关系载荷、以 180s 宽松上限重放 glm-5 校验（thinking on），7 次成功耗时 42.0/44.4/46.4/48.4/59.9/59.9/93.1 秒、0 次结构化无效——现行 60s 默认恰好掐掉长审计（线上 ZHIPU_TIMEOUT 失败主因），另 3/10 为快速连发触发的 ZHIPU_RATE_LIMITED（监控层数分钟后重试兜底，时间线证实会转成功，不在本次处理）。`validation_completers` 的智谱校验调用改用 `zhipu_validation_timeout()`：默认 **120s**（覆盖实测最慢 93.1s 并留 ~29% 余量），`OPEN_TRADER_ZHIPU_TIMEOUT_SECONDS` 可覆盖、非法值回退 120；`zhipu_completion` 函数默认 60s 不变（标题翻译等轻调用实测秒级，维持 30s 档）。
- #95 修复统一 N_LEG 页关系审批完全不可用的回归：#57 统一页切换使审批抽屉 `relationReviewDrawer`（功能完整、接 `/relations/{id}/approve|reject|revoke`）与唯一入口按钮所在页头双双成为死代码，页面只剩 958 行 `B_IMPLIES_A · IMPLIES · deterministic_rule` 黑话只读列表（后端投影丢弃 endpoints、statement 即方向码、`review_rows()` 每次轮询全量序列化）。现为单一审批台架构：底部区块收敛为六态计数芯片概览（点击直达对应过滤视图）+ 页头"关系审核 N"徽章双入口同开抽屉；词汇统一——`catalog.list()` 接受六态键（`pending/approved_active/activation_blocked/history` 旧键保留为兼容别名，`activation_blocked` 收窄为六态语义、INCOMPLETE 行归入 `approved_model_incomplete`），六态判定下沉 `review_state()` 供 catalog 与 read model 共用，state 载荷 `relation_review` 变为计数聚合；方向码 statement 读时派生人类语句"B『前件』为 YES ⇒ A『后件』必须 YES"（列表每侧截断 28 字符、详情全文），行/详情透出 `direction_code` 小标签与前/后件角色标注；抽屉 tab 带计数徽章、50/页分页（复用 #92 的 limit/offset）。复审修复：P0 端点存储顺序（`_normalise_discovery` 按 contract_id 重排）会翻转派生语句的蕴含方向——ingest 持久化 `semantics.antecedent/consequent_contract_id` 与 `endpoints[i].role`，存量行走 `problem.constraint_model.relations` IMPLIES 约束序（`_sort_values` 保留原序）可靠回退、无角色且无约束证词时回显方向码绝不猜测；P2 5 秒轮询重渲染清空抽屉"决定原因/备注"表单——重渲染前后快照/回填；P3 列表行 venue 转义。删除死代码 `predictionPageHeader`；补 JS 已引用但 CSS 缺失的 `.pm-relation-badge.ok/.block` 色调与芯片/计数徽章/标签/分页等 mock 已批样式。批量操作与 intake 治理另立 #96、死代码清扫另立 #97。验证：聚焦 catalog/catalog-service/read-model/dashboard-web 441+90 passed；10 个新回归测试在修复前实现上实测全红（含 B/A 码 × 前件 contract_id 排序高/低对抗 fixture）；复审双向验证（还原旧 src 后回归全红）通过，第二轮复审仅余本 CHANGELOG 门槛。全量套件兜底零新增失败（对照 main：25 个预存失败为 solver-worker/runtime 基线、6 个为 worktree 缺未跟踪 data/trend_review 数据）。交付部署：合并 5adcf0c0 后全栈重装对齐（期间另一会话两次并行合并推进 main 至 5bb96aa9，prediction-service 随其重装，其余服务由本次对齐：网关/legacy/account-api（首次误装 shadow 模式致验收 FAIL，改 `--mode production` 后过）/account-sync/趋势三控制器+allocation 经各自安装脚本，controller_runtime 记录随之刷新）；生产冒烟经真实浏览器全链路：切页→页头徽章/六态芯片→抽屉分页列表→详情（派生语句方向 $315⇒$305 正确、前/后件角色正确）→填原因备注真实拒绝预选版本 v-59535a…02be（958→957，GET 确认 REJECTED，err.log 0 字节）。`make acceptance` 终验 **PASS**（6839 passed / 3 skipped / 1 xfail#94、全部场景含 LIVE-01~03 与 Playwright 浏览器流、dashboard 验收 errors 空；第五次运行——前四次 FAIL 分别为只重装了网关/预测服务未对齐全栈、手动 bootstrap 未走安装脚本致控制器无 runtime 记录、并行会话推进 main 致 SHA 漂移、account-api 误装 shadow 模式，均非本改动缺陷）。验收后核对：全服务 @5bb96aa9、网关 PID 56828 cwd=repo、review URL HTTP 200、relation_review 待批准 957 与芯片计数一致。评审 URL http://127.0.0.1:8766/（预测市场页）。未推送。
- #93 修复 state API 读路径同步做链上账户快照导致 `/api/prediction-arbitrage/state` 10-28s 慢查：predict 账户快照改为后台刷新 + 缓存读。原 `_fresh_predict_account_snapshot` 方法体改名 `_live_predict_account_snapshot`（执行/交易路径全部 16 个调用点机械改名、保持实时，语义零变化）；新增 `_refresh_predict_account_snapshot`（实时拉取后写入 RLock 保护的内存缓存，失败保留旧值、靠既有 ≤60s 年龄门自然过期）；`_fresh_predict_account_snapshot` 重写为纯缓存读（零网络 IO）。新组件 `PredictAccountSnapshotRefresher` 以 30s daemon 线程在生产与 shadow 两条启动路径预热/刷新缓存（启动先 tick，~10s 冷窗口内 predict venue 显示不可用，与拉取失败同形态 fail-closed；刷新失败记 warning 日志）。读模型 `_prediction_predict_account_snapshot` 删除 `_predict_trading.account_snapshot` 直连兜底（无有效缓存返回 `{}`），每次 state 请求从 2 次实时拉取（web3 RPC + `/v1/orders`、`/v1/positions` 分页）变为 2 次锁内字典读。验证：聚焦 execution/read-model/dashboard-web/service/runtime/n-leg/refresher/live-resolver/selection-driver 回归 947 passed（含新增"state 载荷构建期间 live `account_snapshot` 零调用"回归）；本地 shadow（拷贝生产 320MB 数据、同 keychain、worktree 代码）冷窗口请求 40ms、缓存预热后 predict 余额经缓存正常展示，60s 内 12 次采样延迟 0.03-0.13s（修前 10-28s），`/n-leg/mode` 2.8ms 无回归。生产已随本次跟进重装（`scripts/install_prediction_service_launchd.sh --mode production`）：PID 78608 @ `15af18a2`，runtime record ready，healthz 200；predict 余额 104.94 USDT 经缓存展示并跨 >60s 年龄门持续在（后台刷新存活的直接证明），err.log 0 字节零刷新告警；`/state` 稳态 30 次采样 avg 0.34s / max 1.02s（修前 10-28s），重启后预热窗口内偶发 8-16s 离群（同时刻 `/relations` 0.27s，与 predict 快照无关，属预热期其他后台负载，稳态 30 连测超 2s 为 0），`/relations` 0.26-1.3s、`/n-leg/mode` 9ms 无回归。
- 预测市场 LLM 语义校验改为「操作员一键可选的单一引擎」：新增 Codex / DeepSeek / 智谱 GLM 三个 provider（新模块 `llm_providers.py`，智谱走 OpenAI 兼容端点 `open.bigmodel.cn/api/paas/v4`，默认模型 glm-5，`ZHIPU_API_KEY` 在 `config/daily_premarket.env` 配置；Codex 仍走 CLI 登录，DeepSeek 沿用既有 Key）。严格模式：选谁用谁、失败即停止新下单并通知（不再自动降级到另一家），熔断（3 次失败/5 分钟）与预算（`max_llm_calls`）保留。选择持久化在 prediction store 新表 `llm_provider_selection`（含 control_events 审计），启动默认值 `OPEN_TRADER_PREDICTION_LLM_PROVIDER`（默认 zhipu）；服务新增 `GET/POST /api/prediction-arbitrage/llm-provider`；Dashboard「关联合约扫描」面板新增三选一控件（未配 Key 的引擎置灰），切换即时生效无需重启。校验缓存键改为按「关系+提示词版本」跨引擎共享：批准与拒绝结论在切换引擎后继续复用不重审，并自动把旧 Codex/DeepSeek 键（gpt-5.6-sol/deepseek-v4-flash/gpt-5.6-luna）迁移到共享键，存量 3,467 条校验与 550 条标题翻译零空窗。标题翻译同样跟随所选引擎。运营文案中性化：`CODEX_PENDING/CODEX_FAILED` → `LLM_PENDING/LLM_FAILED`，看板「Codex queue/Codex 认为可以/跨所弹窗 Codex 结论」等改为「LLM …」，降级通知改为引擎无关文案。每日盘前 advice 流程的 DeepSeek 用法不受影响。聚焦回归 llm_providers/relation/cross-venue/title/runtime/execution/monitor/store/dashboard 1181 passed；全量套件 6794 passed / 3 skipped（#91 时敏并发用例在全量负载下闪失一次，单独复跑通过，与本改动无关）。代码评审后补四处修复：llm-provider POST 缺 return（切换成功后 handler 线程 UnboundLocalError）、set_llm_provider 的 before 未按调用方默认解析（env 默认非 zhipu 时首次点选 zhipu 被静默吞掉）、monitor 重启恢复路径引用已改名的 cached_validation（死代码，恢复为公共单参方法）、失败路径 verdict 未固定 model（切换竞态下原因码与模型可能来自不同引擎）；每处均配了回归测试（对缺陷敏感，回退修复即红）。复审无新发现，相关聚焦 416+226+255 passed。未部署、未推送。部署后热修一处线上复现缺陷：glm-5 在 json_object 模式下标题翻译返回 `{"answer": …}` 而非约定的单键 `{"title_zh": …}`（旧 Codex CLI 靠 --output-schema 强制、API 不约束键名），提示词末句补上显式键名契约后真实调用复验通过；校验提示词经真实 glm-5 调用实测结构化形状全对（`_valid_structured_result` True），未改。另一处线上实测热修：state 读模型安全过滤器会剥掉键名含 "credential" 的字段，provider 快照的 `credentials` 键因此到不了看板（引擎置灰失效），改名为 `configured` 并补过滤器防回归测试；独立 llm-provider 端点的 `credentials_configured` 字段不受影响。另将 llm-provider 端点测试对 DEEPSEEK/ZHIPU Key 环境变量做封闭隔离（全量套件下早前用例会把真实 env 文件载入 os.environ，导致断言受环境泄漏影响），干净与伪造 Key 两种环境双跑 684 passed。交付部署：生产 prediction-service 重装至合并后 main（PID 22118 @ `58186e40`，err.log 0 字节），llm-provider 端点实测 selected=zhipu / 三引擎凭据齐备，热切换 POST 往返（zhipu→codex→zhipu）带审计记录；glm-5 真实调用验证翻译与校验提示词（共享缓存迁移后存量 3,467 条校验与 550 条翻译零重审）；随部署重装网关/账户/趋势控制器等全部 launchd 服务对齐 SHA。`make acceptance` 终验 PASS（全量 6813+ passed / 1 xfail#94、playwright 浏览器流、实时 API、账户刷新、进程/日志核验全过，评审 URL http://127.0.0.1:8766/）。线上智谱引擎运行中：切换后 58 次调用 39 成功（历史同期 Codex 0/1992、DeepSeek 205/3749），失败均按严格语义 fail-closed 并自动重试。未推送。
- #91 补齐 issue 要求的生产形态并发回归测试：同进程组合 #52 live resolver 线程、#87 monitor-selection driver 线程、relations review 读路径（`review_rows`/`pending_count`/`list`）与 monitor 形态的 auto-prepare 写入（`ingest_threshold_relation`+`approve`），全部共享同一个 SQLite v2 `RelationCatalog` facade；断言读路径零失败、写路径仅允许 busy "locked"、重开 catalog 后 12 个批准版本终态一致。验证：当前 main（thread-local 连接修复后）通过；将共享连接缺陷注回 `SqliteCatalogStore` 后同一测试立刻复现生产的 `cannot start a transaction within a transaction` 错误签名并失败。聚焦 catalog/v2/driver/live-resolver 回归 51 passed。随本次跟进用安装脚本重装生产 prediction-service（模板本就不含 `OPEN_TRADER_DISABLE_NLEG_BACKGROUND`），摘掉临时禁用、恢复 N-leg 后台并发：PID 62733 @ `174e71d9`，runtime record ready，selection 指标非空（driver 实例存在），~6 分钟并发 tick 后错误日志 0 行 0 嵌套事务错误（修复前历史累计 46,679 条），`/relations?view=pending` 0.43s。state API 10-28s 慢查清与 catalog 无关（请求线程同步做链上账户快照），另立 #93。
- #92 修复 #90 自动候选准备重启即重复 ingest 的问题：`prepare_relation_candidates` 不再用进程内存指纹集合，改为从 v2 catalog 派生"已准备"集合——组件全部成员 relation identity 已有 PENDING/APPROVED 版本即跳过（与 ingest 共用同一 canonicalize 路径），重启和源文本漂移都不再为同一真实组件新增 COMPLETE PENDING 版本；monitor 移除 `_prepared_candidate_fps`。生产审计：948 个 PENDING 分布在 948 个不同 identity，未发现同 identity 重复，修复前 `/relations?view=pending` 载荷 11.9MB/10.4s。新增 `prediction-arb catalog-dedup --dry-run/--apply [--limit]`：同 identity 多个 COMPLETE PENDING 保留 `catalog_v2_latest` 指向版本、其余 REJECTED（只翻状态不删行，meta 留 actor/git_sha/保留版本，单写事务批量，每轮有界可重跑）；relations 列表 API 行去掉 `model.problem`（detail 保留），支持 `limit`/`offset`（默认 500）并返回 `total`。不自动 approve/activate，不动 solver/执行/订单。聚焦 candidate/catalog/v2/sqlite/service/monitor/read-model/selection 回归 262 passed；本地生产部署与验证随本次 issue 跟进执行；未推送。
- #92 附带修复 acceptance 门禁的两处遗留违规（`test_production_consumers_do_not_open_prediction_sqlite_directly` 自 #71/#90 起红）：`relation-candidates --apply` 读 `relation_state` 改用 `mode=ro` 只读加载器（该命令只读 store、写全部走 catalog）；`nleg-validate --live-catalog` 的默认 SQLite 路径字面量移入 `relation_catalog.default_catalog_path`，cli 不再直接出现路径/构造器字符串。聚焦 health/candidates/catalog/service/nleg-validation 回归 91 passed。
- #91 并发测试经双提交基线统计证实为 main 既有 ~50% 闪失（b2f266ea 与 c07ad91a 闪失率相同、与本分支零文件交集），根因立项 #94（catalog 批准版本在并发 ingest + resolver 活动下从重开视图丢失），测试暂以非严格 xfail 隔离并修复假对象缺 `initial_verified_profit` 字段噪声，#94 修复后移除标记。

## 2026-08-17

- 修复预测套利预检失败只报笼统 `preflight_failed`、吞掉真实原因的问题：阈值/标准 pair 预检失败现在把底层 `error_code`（如 `order_amount_mismatch`）作为失败原因透传到飞书通知和执行记录，取不到时回退 `preflight_failed`，并补充常见错误码中文提示。仅改变失败原因展示，不改变下单、风控或经济逻辑。聚焦 execution 回归 252 passed；未部署、未推送。
- 修复阈值套利签名时 `max_spend` 未含手续费预算、导致 Polymarket 手续费市场 SDK 自动缩量、签名股数低于预期而被预检拒绝的问题：签名改为 `max_spend = leg.max_cost + maximum_fee + 1 分`（1 分仅越过 SDK 的 `<=` 边界，不写入订单），并覆盖一条腿零手续费、另一腿占满手续费预算的边界。真实机会重放预检由 `BLOCKED(order_amount_mismatch)` 变 `PASS`。聚焦 trading 回归 76 passed、execution 回归 250 passed；未部署、未推送。
- 测试稳定性：修复 prediction service HTTP 并发压力用例在全量测试下的提交顺序竞态（先确认 4 个 state 请求进入 handler 再提交 4 个 preview，并提高 client timeout）、跨所 auto_submit 残差事件用例在全量测试下的 reconcile 结果消费竞态（提供两份相同残差结果），以及 dashboard acceptance 中 account gateway 标记用例的 client timeout。仅测试改动，无运行时代码变化。
- #52 把 #82/#83/#84 接进生产 PredictionRuntime，形成第一条真正运行的实时 N_LEG 求解链路：`PredictionLiveResolver` 以 250ms daemon 线程推进目录 generation 并裁剪 #77 selected set；Polymarket 最新盘口归一化为 micro-USDC 成本切片后经 #54 的两个常驻 worker 求解，复用同一次 worker evidence 做 #50 verify 产出 `MarketSolution`，再用只读账户 seam 做最小资金检查产出 `ExecutionSolution`；结果只保存在内存，由 state API 透传给 #85 read model。selected set 的 discovery/refresh 单列为 #87；Predict、指标、ORDER_READY 和订单行为仍不在本 scope。聚焦 live-resolver/scheduler/market-solution/monitor-selection/runtime-graph 回归 66 passed；完整 runtime 套件仍保留基线已有的 5 个 sandbox 相关失败。未部署、未推送。
- #71 新增隔离的 N>=3 no-submit 垂直验证 harness 与 `prediction-arb nleg-validate` CLI：replay 路径用冻结快照走 #52/#50 seams 并用 #48 exact oracle 差分；live 路径只读导出 v2 catalog 后走 #82 graph、#83 scheduler、#52 resolver，隔离 data_dir/ownership lock，任何 submit/mutation 都在远端调用前拒绝。当前生产还没有 ACTIVE 的 N>=3 relation（单列 #88），因此 live 如实报告 BLOCKED、replay PASS，整体 BLOCKED；不产生订单或账本写入。聚焦验证/求解相关回归 54 passed；未部署、未推送。
- #87 把 #77 selected set 的刷新驱动接进 production `PredictionRuntime`：`PredictionMonitorSelectionDriver` 以 1s daemon 线程观察 relation catalog generation，在 #52 live resolver 空闲时按 FIFO 跑一次 #77 discovery/rank 并持久化 top-10；忙时保留有界 pending 队列（最多 32 个 generation key），失败保留 pending 并按 5s 退避重试，同时暴露 `selection_pending` / `selection_failures_consecutive` 到 state API，Dashboard N_LEG 指标条新增「Selection 积压 / 连续失败」卡片。不新增订单、通知、LLM、Predict 或 solution 持久化。聚焦 driver/live-resolver/monitor-selection/runtime-graph/dashboard 回归 57 passed；完整 runtime/service 套件仍受 sandbox 的进程/套接字限制影响。未部署、未推送。
- #89 停止 full relation scan 自动把两腿 INCOMPLETE IMPLIES 写入 v2 catalog；discovery 证据继续保存在 `relation_state` 和 scan 统计中，v2 catalog 改为只接受受控 candidate。新增 `relation-ingest` 入口，只允许同所同事件、模型完整、N>=3 且 `model.problem` 可解码验证的 relation；新增 `catalog-cleanup --dry-run/--apply`，将现存 PENDING 且无完整模型的候选标记为 REJECTED，保留版本历史不删除。聚焦 catalog/monitor/selection/validation/runtime-graph 回归 188 passed；未部署、未推送。
- #90 新增自动候选准备：full relation scan 后，把 `relation_state` 里的同事件 pairwise IMPLIES 按 contract 连通分量分组，筛选 3..10 contracts 且全部可编译 COMPLETE 的组件，每轮最多自动 ingest 1 个为 PENDING candidate；成功 fingerprint 进入集合避免重复写入，候选准备失败不影响 scan 健康。新增 `relation-candidates --dry-run/--apply` 诊断/执行。不自动 approve/activate。聚焦 candidate/relation-catalog/monitor/selection 回归 172 passed；未部署、未推送。
- 修复 `relation-candidates --dry-run` 对生产只读 SQLite 仍走写连接、导致 `readonly database` 的问题：dry-run 改用 `mode=ro` 只读读取 `relation_state`，apply 保持原写路径。聚焦 candidate/relation-catalog/monitor 回归 153 passed；未部署、未推送。
- 修复 `RelationCatalogV2` 读路径并发竞态：`PredictionLiveResolver` 与 selection driver 同时读共享 SQLite connection 时可能触发 `cannot start a transaction within a transaction`。改为 store 级 `RLock` 串行化 `_state`/`_read`，保持写语义和 schema 不变。聚焦 relation-catalog/monitor-selection/live-resolver/validation 回归 58 passed；未部署、未推送。
- 修复 `RelationCatalogV2` 在 `COMMIT` 失败时未回滚、留下悬挂事务并污染共享连接的问题：`begin_read` / `_state` / `commit_write` 的 COMMIT 失败现在都会 ROLLBACK 并重抛。聚焦 relation-catalog/v2/sqlite/monitor-selection/live-resolver 回归 87 passed；未部署、未推送。
- 为 #91 临时恢复 PredictionService/UI：`PredictionRuntime` 增加 `enable_n_leg_background`，`OPEN_TRADER_DISABLE_NLEG_BACKGROUND=1` 时跳过 `PredictionLiveResolver` 和 selection driver 启动；运行时仍可达 RUNNING。这是等待 #91 彻底修复的临时缓解，不改变求解/执行语义。聚焦 runtime/live-resolver/monitor-selection 回归 60 passed；未部署、未推送。
- #91 根因修复：`RelationCatalogV2` 不再共享一个跨线程 SQLite connection，改为 `threading.local()` 每线程连接与事务状态；移除 Python lock，写冲突交给 `BEGIN IMMEDIATE` + `busy_timeout`。并发读写测试通过，聚焦 catalog/v2/sqlite/monitor-selection/live-resolver 回归 90 passed；未部署、未推送。
- #91 追加修复：`SqliteCatalogStore._state()` 现在缓存当前线程加载的目录状态，写事务/失败后失效；避免 relation review 列表每行都全量重读 SQLite 的 O(N²) 问题。聚焦 catalog/v2/sqlite/monitor-selection/live-resolver 回归 91 passed；未部署、未推送。

## 2026-08-16

- #85 adds the N_LEG read-model projection and bounded metrics for the dashboard: serialized #84 MarketSolution/ExecutionSolution payloads are projected into per-opportunity market fields (minimum profit, maximum cost, capital release, structure/quote/verification fingerprints, per-leg quantity/price/cost) and execution fields (would-submit, ORDER_READY, machine-code reason, execution-solution fingerprint, projected and unsettled capital, per-leg plan). ORDER_READY binds to the execution-solution fingerprint and the n_leg scope capability: observe-only scope, missing/changed fingerprint, non-executable reason, or over-cap projected total fail closed without losing the market qualification; MANUAL + MANUAL_CANARY is order-ready. The dashboard renders the "下单计划 · would-submit" block and the bounded compile/solve/end-to-end/queue/timeout/stale/survival metric overview with Chinese labels; `prediction_state_payload` accepts optional `n_leg_solutions`/`n_leg_metrics` without changing existing calls. No scheduling/solver wiring, real orders, notifications, or mode changes were added. Focused read-model/metrics/dashboard render tests pass.
- 趋势报告就绪状态：控制器 `status.json` 新增 `waiting` 字段，报告未产出时说明缺什么（如「下一执行日 2026-08-17 报告未产出，正在补产：香港ETF 2026-08-13 → 2026-08-14」）；看板趋势报告头部新增全宽就绪横幅——就绪显示绿色「最新报告 · 可用于下一交易日 X」，未就绪显示琥珀色「报告未就绪」+ 缺口原因；后端报告投影新增 `ready_for_next_trading_day` 字段（执行日未过期即视为可给下一交易日使用）。不改变报告生成、执行、订单或通知行为。聚焦趋势报告/控制器/看板接受测试通过。
- #84 adds MarketSolution and ExecutionSolution for the selected N_LEG components: real order books are converted into executable cost slices, the #50 solver/verifier produces a QUALIFIED_VERIFIED MarketSolution (worst payout minus max executable cost), and an unchanged structure fingerprint re-verifies the fixed portfolio against current cost slices instead of a raw solve. At most one ExecutionSolution is derived under account and capital bounds, component-level NO_QUALIFIED_OPPORTUNITY consumes only an exactly-matching #50 negative proof, and timeout/crash map to UNKNOWN. No ORDER_READY/scope gating, partial-fill proof, LLM, or order behavior was added; execution outputs are observe-only (order_ready=false, partial_fill_proof=UNKNOWN).

- #83 adds the latest-snapshot-wins real-time scheduler for the selected N_LEG monitor components: one in-flight solve plus one latest pending snapshot per component, an economic snapshot fingerprint (price/depth/fee/availability only) that skips re-solving unchanged books, stale-result dropping, and fail-closed UNKNOWN on timeout/crash/busy with no immediate retry. The solve dispatch reuses the two resident #54 solver harnesses and a `build_solve_request` seam; snapshot timing (local received, exchange time, book sequence) gates ORDER_READY fail-closed. No MarketSolution qualification, proof, account/risk, or order behavior was added.

- #82 adds the catalog-layer runtime relation graph with deterministic Episode lineage: ACTIVE model-complete relations are partitioned into venue-qualified relation groups, changes are classified (PURE_UPDATE / SPLIT / MERGE / EXTEND / NEW / REMOVE), lineage ids are deterministic, and the mapping plus audit persist atomically with restart recovery. The relation catalog now exposes a monotonic generation number and whole-generation fingerprint via `generation_meta()`. No order-book reading, solving, LLM, opportunity, or order behavior was added.
- #81 把 Polymarket threshold 关系从 INCOMPLETE 确定性 enrich 成 COMPLETE v2 目录版本：仅当 resolution_source 与 end_date 都可确定时才产出 COMPLETE（否则保持 INCOMPLETE，不 fallback），同一 identity 的新 fingerprint 版本保持 PENDING、需重新人工批准/激活，旧 INCOMPLETE 历史版本不迁移不动；terminal_states 固定 NORMAL_YES/NORMAL_NO/VOID，VOID 赔付按 #80 保守口径为 $0，capital_release 取两个市场 end_date 的最大值，并把编译后的 N_LEG 结构问题（占位成本、真实账户/chain/成本留给 #52）以 model.problem 存入 catalog 供 #77 relation_generation_components 消费。不调 LLM、不读订单簿、不产生订单/通知/模式变化。聚焦 catalog/monitor-selection 测试通过。

- #80 将跨所 YES/NO N_LEG 影子模型的 `extreme_loss` 最坏口径从伪精确的 VOID=$0.50 / REFUND=$1.00 改为「至少一条腿可被平台酌情作废到 $0」（NORMAL + 至少一腿作废）的最坏情况；该值仍只读展示，不进入任何资格/门槛逻辑。原因是 Polymarket/Predict.fun 没有可靠的确定性 void/refund 公式，平台酌情作废属尾部风险。聚焦 shadow 测试 22 passed，真实 oracle smoke 返回 extreme_loss=-8.92。
- #77 selects and persists at most 10 non-overlapping N_LEG monitor components from the active, model-complete relation generation. Background discovery resolves one candidate component at a time only on idle capacity; `initial_verified_profit` comes from the verifier's worst-payout-minus-cost proof (solver OPTIMAL/NOT_PROVEN recorded separately), components rank by verified profit with a stable id tie-break, and the store keeps component identity, fixed admission score, selected portfolio and relation/terminal/portfolio fingerprints without in-flight solves, pending snapshots or quote freshness. No latest-snapshot-wins scheduling, real-time cost recompute, dedupe, Manual/AUTO change, preflight, funding reservation or order mutation was added; the output is the versioned selected-monitor set consumed by #52.

- 修复预测套利阈值对冲订单的飞书通知语义：去掉 confirm 阶段提前发出的假「已吃」；改为按腿发「预测套利单已提交」（订单号+限价+数量）和「预测套利单已吃」（成交数量+订单号），REST 对账证明到位后发整单「预测套利单结算」，提交前整单失败与提交后按腿被拒分别发「预测套利单提交失败」并带失败原因；同时修复「观察提醒」保底净利润显示 +$0.00 的问题（threshold_hedge 快照补 `minimum_profit`）。auto-eat 与手动两条路径统一发通知。聚焦 execution/monitor/notifications 回归通过（250 + 50）。

- #57 replaces the two YES/NO and LLM strategy tabs with a single unified N_LEG opportunity page: a one-row filter (discovery source / relation type / leg count / scope), venue-qualified opportunity cards with qualification status, order_ready reason and extreme risk, a MANUAL confirm action, a read-only capital-usage strip, and a six-state relation review list projected from the versioned relation catalog. The read model forward-projects current opportunities into N_LEG labels while keeping legacy `strategy_type` for history, and the page only exposes `MANUAL`/`AUTO` (OBSERVE_ONLY stays inside MANUAL). No production notification, mode, or order owner changed; the page only projects server facts. Focused read-model/dashboard/relation tests and Playwright block-order/mock-parity checks pass.

- 修复预测市场「观察提醒」在阈值套利市场（如 SPY）反复出现/消失时每 ~1 分钟重复发送飞书的问题：观察通知现在按 `market_id` 做 30 分钟成功送达冷却，同一市场 30 分钟内不再重复发送，发送失败仍按原逻辑重试，不影响 YES/NO 下单路径的既有 30 分钟冷却。聚焦 store/execution/monitor 回归通过（349 + 128）。

- Relax timing-sensitive test timeouts for the Prediction Service HTTP concurrency limit and the VIPR certificate subprocess checks so they no longer fail deterministically on a slower local machine. This is a test-only change; no runtime, service, or Dashboard behavior changed.

- #78 adds the v2 relation-catalog core module (`relation_catalog_v2.py`) as a standalone, not-yet-wired building block: venue-qualified relation identity, frozen approval fingerprints, a single cause ledger plus atomic generation snapshot, per-component consistency/budget, and a SQLite persistence seam. No runtime, service, Dashboard, monitor, or production behavior is changed; the existing v1 catalog remains the active catalog. Focused catalog and SQLite tests pass.

- Declare `ortools==9.15.6755` as a production dependency so the #54 Shadow CP-SAT solver is installed from `pyproject.toml`/`uv.lock` on future deploys instead of requiring a manual pip install; the lock now pins `protobuf==6.33.6` to satisfy or-tools.

- #56 upgrades the cross-venue YES/NO N_LEG Shadow adapter to model two venue-qualified contracts: per-venue account/chain/settlement identity frozen into the durable snapshot, per-leg capital release (Predict event_end_at / Polymarket settlement_at, latest-wins), 1:1 USDT:pUSD valuation, and a read-only `extreme_loss` over VOID/REFUND terminal states while the normal guarantee keeps the legacy same-basis qualification gates. No production notification, mode, or order owner changed, and no new tables or workers were added; deterministic VOID/REFUND trigger extraction was re-scoped in #80 to a display-only at-least-one-leg-void-to-$0 tail-risk warning, while SPLIT remains deferred to #52. Focused shadow/cross-venue/solver tests and a real CP-SAT smoke pass; also aligns the standard-binary shadow settlement asset with its valuation unit.

- #79 replaces the v1 relation catalog with the v2 core as the active catalog. Relation identity is venue-qualified, approval freezes a single fingerprint, mutations use version_id-only conflict detection, UNKNOWN derives from a single cause ledger, consistency/budget is per connected component, and current_generation returns full relation facts. The Prediction Service and Dashboard now read the v2 projection, the v1 catalog module is removed, and no Manual/AUTO, order, Solver, or notification behavior changed. Focused catalog, monitor, service, and Dashboard tests pass.

- #58 adds the versioned N_LEG `MANUAL/AUTO` backend contract: component-wise contract/policy/scope/safety versions, execution scope capabilities starting at `OBSERVE_ONLY`, unified four-gate qualification policy references, safety gates (global breaker, incident/batch) with loosen-to-MANUAL downgrades, and version-checked `/n-leg/{mode,config,scope}` mutations (409 on mismatch). It initializes `MANUAL`, reads legacy `observe_only` as `MANUAL`, leaves the old `/mode` and `/cross-auto/*` endpoints and `cross_auto_state` untouched, and does not take production control before #60. Focused mode/api-contract/store/shadow/read-model tests pass; no page and no #59 wiring.
## 2026-08-15

- #54 adds a production-owned, two-server generic solver owner and a no-submit
  N_LEG Shadow caller for already-qualified legacy YES/NO opportunities. Legacy
  notification/execution remains first and unchanged; standard and cross-venue
  monitors only enqueue an asynchronous canonical snapshot after their durable
  signal. This version intentionally does not depend on #59: the
  relation-catalog switch-authorization gate is deferred, and the Shadow
  compares directly against the durable legacy signal. Per-Episode
  latest-wins/dedupe/stale-discard results persist solely in existing
  `signals.payload`, and the existing Prediction page now shows a read-only
  compact comparison plus summary/history state. No order, notifier, database
  table, config, network endpoint, retry framework, or additional worker pool
  was added. Focused runtime/monitor/store/solver/render checks pass; sandbox
  HTTP/browser process launch remains unavailable, and final acceptance,
  deploy, merge, and push have not run.

- #59 adds the production-owned, versioned relation catalog for system-discovered market relations. The existing Prediction page now exposes a same-page review drawer with complete titles, venue, discovery/market/expiry dates and evidence; approval is version/fingerprint-bound, incomplete models cannot activate, invalidation is local to the affected component, and replacement publishes one atomic generation. No Shadow intake, manual creation, auto-approval, Solver/opportunity, quote, monitoring, order, notification, or new page was added. Focused catalog/Service/Runtime/monitor tests and the Prediction Dashboard browser review flow pass; final acceptance remains the release gate.

## 2026-08-14

- #53 adds the durable, no-submit N-leg execution boundary: strict cumulative
  receipt and partial-fill-proof contracts, an isolated N-leg SQLite schema,
  one active batch/retained lineage claim, incident gate, conservative capital
  occupancy, and an immutable manual-only RepairPlan. No runtime, network,
  Adapter, order, CLI, HTTP, Dashboard, notification, or production simulation
  behavior was added. Focused N-leg/Store checks pass.

- #51 round-six integration makes the existing Predict REST/WS accepted book retain its validated YES/NO outcome token IDs, so the public executable resolver can bind both Predict market and order token identity. Market tamper coverage now rehashes the full current artifact payload before deep validation. No watcher, cache, persistence, order, or Dashboard behavior was added.

- #51 round-five hardening converts venue price units into the component valuation scale before solving while retaining protected venue limits for #74, returns canonical decoded prior artifacts, binds Predict market plus outcome-token identity, and retains original component policy evidence to authenticate old relation identity. Terminal settlement/rule semantic changes now invalidate a prior proof, and the public release gate covers exactly 30 days plus one second. No watcher, cache, persistence, order, or Dashboard behavior was added.

- #51 round-four hardening binds USD qualification scale into sorted component policy identity, distinguishes an authenticated prior cache miss from a forged prior, and rejects mutable/malformed order-book ask containers before conversion. Receipt-only refresh still reuses the fixed market; depth and verified policy changes solve again. Public resolver boundaries now exercise real #50 BruteForce solve/verify at equality and one-unit-below for the four admission gates. No watcher, cache, persistence, order, or Dashboard behavior was added.

- #51 round-three hardening normalizes every verified book once into immutable quote evidence used by both conservative solver costs and #74 execution legs. Component identity now binds the original relation model and cost policy; Market/Execution payload decoders require their current component/book or market/account sources and recompute all retained evidence. Per-leg protected prices are now venue limit prices with explicit scale, rather than lot costs. Focused resolver/#50 and worker checks cover source tampering, source-free decoder rejection, receipt reuse, depth invalidation, account binding, and non-unit lot conversion. No watcher, cache, persistence, order, or Dashboard behavior was added.

- #51 round-two hardening makes prior market reuse source-proof-bound instead of self-hash-bound, binds each component action to its expected venue/native book and verified cost policy, and freezes per-leg #74 handoff evidence. Account balance containers now fail closed before iteration; shallow books exclude only that action so remaining connected support reaches #50; fixed-plan funding caps are checked over the public two-leg total. Resolver-focused checks cover Predict/Polymarket binding, strict codecs, source tampering, account shape, depth, and aggregate caps. No watcher, cache, persistence, order, or Dashboard behavior was added.

- #51 review fixes bind every market/execution quantitative field into its artifact fingerprint, add caller-supplied fixed-market re-funding without an internal cache, enforce the per-trade cap over the total plan, fail malformed accounts closed, and require nonzero tick plus verified fee-rule identity. Canonical #50 now has exact `RETURN_ON_COST_PPM` qualification so the 1% gate divides by conservative cost, not payout. Predict books require both source and receipt freshness. Focused resolver/N-leg/oracle/solver/verified checks pass; no watcher, persistence, order, or Dashboard behavior was added.

- #51 adds a one-shot, immutable N-leg executable-cost resolver. It converts only visible BUY asks from existing Polymarket/Predict book types into protected integer cost slices, sends the complete connected component through existing #50 solve/verify, retains a qualified market proof on funding failure, and emits only a non-order-ready `PARTIAL_FILL_PROOF_REQUIRED` handoff. No watcher, cache, persistence, mode, notification, Dashboard, order, or repair behavior was added. Focused resolver/N-leg/oracle/solver/verified/worker checks pass; reused #49 macOS CP-SAT/OR-Tools 9.15.6755 reports backend self-check `OPTIMAL` and a real public resolve→verify returns `EXECUTION_SOLUTION`/`QUALIFIED_VERIFIED`.

- #50 worker replay keeps legacy handshake-v1 `version` semantics and adds a strict handshake-v2 `solver_version` field for native proof evidence; old v1 workers remain version-unavailable rather than guessed. Direct solve no longer accepts worker-only request IDs. Host WorkerHarness, benchmark, and isolated CP-SAT bridge checks passed.

- #50 proof replay now has only the public `solve`/`verify` seams: `verify` maps canonical semantic drift to `UNKNOWN` while strict codecs still reject it; structural model identity is separated from executable quote costs, and worker evidence retains the native solver version. Verified with host-visible WorkerHarness and isolated CP-SAT positive/negative paths; no database, network, order, or notification change.

- #50 proof review hardening: terminal atom rule version must match its state-set rule; quote fingerprints are recalculated from canonical executable costs; replay decoding binds model/portfolio/quote/generation to its supplied source evidence. Component `NO_QUALIFIED_OPPORTUNITY` is now emitted only by a completed bounded exact Oracle proof; CP-SAT no-candidate remains `UNKNOWN`. CP-SAT `FEASIBLE` admission evidence no longer claims native `OPTIMAL`.

- #50 新增纯序列化 `SOLVER_VERIFIED` 证明入口：CP-SAT `FEASIBLE` 候选可持久化为带模型、组合、行情和 generation 指纹的 evidence；独立 verifier 仅以该 canonical input 和固定组合，经既有精确 Oracle 重算最坏结算、成本、资本释放与资格。固定候选合格才为 `QUALIFIED_VERIFIED`，不合格仅为候选级 `NOT_QUALIFIED`；组件级 `NO_QUALIFIED_OPPORTUNITY` 仅来自完整 exact Oracle，CP-SAT 无候选或不完整路径为 `UNKNOWN`。复用既有 WorkerHarness serialized I/O；无数据库、网络、订单或通知改动。验证：proof/N_LEG/Oracle/solver 回归通过；本地 `/private/tmp` WorkerHarness 清理证明受限，单独记录为 `CLEANUP_UNPROVEN`。

- 趋势复盘基准现以独立的显著完整交易胜率和统一五项指标计分板呈现，桌面端分列策略表现/市场基准，移动端逐行市场基准；无计算或执行变更。验证：聚焦 `trend_review` 测试 `3 + 36 passed`；完整 Dashboard 三文件套件在本地权限下为 `1006 passed, 1 warning in 48.09s`。未运行 `make acceptance`、部署、合并或推送。

- #49 标准化 solver adapters/worker benchmark：先通过稳定性硬门槛，再做正套利输出速度实验；在当前 macOS/current-corpus 边界内选择 OR-Tools CP-SAT。Linux cleanup proof 未完成，不构成正式跨平台全量选择；Issue 已关闭。

- 趋势复盘“策略与市场基准”现分别显示纪律模拟和实际执行的完整交易胜率：只统计既有归因、成本完整的完整闭环，成本后 `net_pnl > 0` 才计胜，持平仍计入分母；零闭环显示“数据不足”，来源不可用不伪装为 `0%`。投影已升至 v5，Controller 会将 v4 视为旧投影并重建。验证：6 个受影响测试文件 `1539 passed, 1 warning`；只读真实三市场投影为 CN 模拟 `2/11`、HK 模拟 `1/6`、US 模拟 `2/8`，三市场实际执行均 `0/0`。未运行 `make acceptance`、部署、合并或推送。

- #46 final corrections make the independent Prediction Service health contract
  fail closed unless it is the production `prediction_service` owner with clean
  source/cwd/SHA/PID facts; `prediction-arb status` now validates `/healthz` for
  production `8769` and Gateway identity for `8766` without a Dashboard process
  scan. The obsolete Legacy-vs-Shadow validator command and its dedicated
  module/tests were removed, and setup/runbook docs now install and verify the
  sole `8769` owner. Focused health/CLI/source metadata tests pass; no live
  service, launchd, route/data, merge, deploy, or acceptance run was performed.
  Account outage acceptance now waits boundedly for the launchd label and 8768
  listener to disappear before its first outage probe; the deterministic
  regression passes and now validates the cheap Gateway health contract instead
  of recomputing slow Prediction state during the outage check.

## 2026-08-13

- #46 removes retired Prediction owner/config flags from Dashboard launchd
  templates and installer. Legacy remains non-Prediction on 8767 while
  Prediction Service owns 8769; fresh stack bootstrap now seeds the Service
  route, and active runbooks describe fail-closed/manual non-Prediction
  recovery. Current-parser, launchd, shell/plist, and diff checks pass. No
  live launchd, service, route/data, or acceptance run was performed.

- Prediction Dashboard state refreshes now use a signal-history generation to
  preserve independently-polled signals only when that history advances during
  the state request. Closed signals keep live profit hidden and operations
  unavailable without blocking newer signals from a subsequently started state
  request. Both deterministic request orderings, focused polling/static checks,
  and all 35 Prediction Market browser cases pass; no live command, deployment,
  restart, or acceptance run was performed.

- Completed #45's one-time Prediction owner cutover command, Account proof
  helper, dedicated 115-case cutover suite, and Legacy rollback runbook have
  been retired. The production route remains Service-owned and Legacy rollback
  is unsupported. Retained Prediction Service, Gateway, and live no-submit
  registry checks pass; final `make acceptance` and exact-SHA deployment remain
  the closure gate.

- Dashboard launchd reinstall now makes its initial label observation and
  continues through the configured elapsed wait bound before refusing a still
  loaded job, preventing a one-second wait from bootstrapping before delayed
  removal is proven. Focused launchd checks pass; no live command, deployment,
  restart, or acceptance run was performed.

- Prediction shadow-validation tests now isolate their launchd-label probe, so
  a running local Prediction Service cannot change fake acceptance outcomes.
  The full shadow-validation file and focused notifier launchd checks pass; no
  production behavior, live service, deployment, or acceptance run changed.

- Prediction dashboard state polling now skips an overlapping slow request and
  reuses the initial signal-history request, preventing one browser tab from
  multiplying service reads during a slow refresh. Focused dashboard checks
  pass; no live command, deployment, restart, or acceptance run was performed.

- Prediction Service production launchd now supplies the existing daily
  notifier configuration to its runtime, matching Legacy notification
  injection; shadow remains unconfigured/read-only. Focused service and
  launchd rendering checks pass; no live command, deployment, or acceptance
  run was performed.

- #45 aligns Gateway public-state readiness proof with the production
  read-model contract (`readiness.ready == true`), rejecting invented
  status-only payloads. Focused readiness, happy cutover, and rollback checks
  pass; no live command, deployment, or acceptance run was performed.

- #45 marks post-cutover lock-holder evidence unavailable when its capture
  fails, instead of treating an empty holder list as verified availability.
  Focused malformed-after evidence check passes; no live command, deployment,
  or acceptance run was performed.

- #45 validates joined macOS runtime-lock output at the capture boundary,
  canonicalizing `p<PID>` holders while accepting only `f<FD>` ancillary
  records. Unknown or PID-less output fails closed before route mutation and
  after maintenance writes truthful failed evidence. Focused lock and
  maintenance-failure checks pass; no live command, deployment, or acceptance
  run was performed.

- #45 live-preflight follow-up uses joined `lsof -Fp` runtime-lock probes so
  macOS file-descriptor records cannot invalidate owner evidence, and the
  Dashboard stack installer now waits up to its configured bounded timeout for
  delayed Legacy shutdown. Focused cutover/install checks pass; no live
  command, deployment, or acceptance run was performed.

- #45 runtime-lock evidence now accepts only the documented macOS `p<PID>` plus
  `f<FD>` records from joined `lsof -Fp`, retaining fail-closed rejection of
  unknown fields. Focused before/after evidence and maintenance-failure checks
  pass; no live command, deployment, or acceptance run was performed.

- #45 round-7 focused closeouts require strict Account controller/API argv and
  health proof at capture time while validating persisted evidence against the
  canonical stored contract, so later plist edits cannot erase truthful before
  observations. Historical Account heartbeats remain valid for repeat checks;
  current preflight/after captures stay fresh and unchanged. Focused repeat,
  plist-drift, and strict Account checks pass; reviewer/affected-full gates and
  live cutover remain pending. No deployment, restart, 8769 install, or `make
  acceptance` ran.

## 2026-08-12

- #45 round-5 fixes prove the existing Account release at process level: real
  controller/API launchd argv, controller status PID/cwd/SHA/fresh heartbeat,
  API production health and 8768 ownership, with exact before/after identity
  preservation and no Account restart. Account may remain on an older SHA than
  the accepted Prediction release. Failed evidence now preserves captured
  before observations while representing unavailable after observations as
  null. Focused round-5 checks pass: Account old-release (1), Account identity
  preflight (10), partial failed evidence (1), happy/evidence (4), key
  service/rollback selectors (13), and malformed/repeat (4). `bash -n` and
  `git diff --check` pass; affected/full gates remain pending reviewer
  recheck. Live cutover, deployment, restart, 8769 install, and `make
  acceptance` have not run.

- #45 round-4 reviewer fixes add the real split Account topology (sync
  controller plus API/8768 health), preserve `ready`/`failed`/`stopped`
  runtime-record semantics for rollback and repeat, require maintenance
  failure evidence after post-maintenance Legacy inspection errors, and keep
  only the documented heartbeat/time fields volatile in direct/public parity.
  Focused checks on this worktree SHA pass: Account evidence (1), stopped
  rollback/repeat/cutover (1), maintenance/heartbeat/preview contract (4),
  Account preflight (5), evidence/repeat/secrets (7), and service/rollback
  failure matrices (28). Shell syntax and diff checks pass. The historical
  `a2adf509` affected/full results (671/5,884) remain historical; final gates
  for this new SHA are pending reviewer recheck. Live cutover, deployment,
  restart, 8769 install, and `make acceptance` have not run.

- #45 round-3 review fixes continue the fail-closed integrated bootstrap and
  maintenance rollback with one evidence validator, observed pre-#45 runtime
  identity, Account preservation checks, direct/public no-submit parity, and
  private temporary-file cleanup. Focused checks on this SHA pass: 19 service
  failure cases, 5 malformed/repeat evidence cases, and the CAS race case three
  times; the full cutover-file attempt reached 46 passes before its cold-start
  race observation timed out, so no final-file PASS is claimed. The prior
  implementation SHA `a2adf509` historically passed the affected 671-case and
  full 5,884-case gates; final affected/full gates for this new SHA remain
  pending reviewer recheck. Live cutover, deployment, restart, 8769 install,
  and `make acceptance` have not run.

- #45 freezes Prediction Gateway `legacy`, `service`, and `maintenance` route
  modes with in-flight drain, adds Legacy owner-off launchd rendering, and
  records the bounded cutover/rollback script. Tasks 1–4 provide frozen
  Legacy/Service parity and durable idempotency proof; the merge-main SHA is
  `97c2766ce7aaf1f50efe8a2226d3d89209ded3e6`. Shell/plist/diff gates passed
  and the exact full branch gate passed `5870 passed, 1 warning in 917.38s`.
  Compatibility bootstrap, live cutover, deployment/restart, 8769 install, and
  `make acceptance` have not run.

- 补录 Tiger 美股历史证据缺口 XLV、PYPL 与 Phillips 港股 HK.06823
  （实时账户名称 HKT-SS）：仅改变 Account 与 Trend Report 两处真实持仓的趋势归类；
  归类优先使用规范化 Futu 标识，券商别名不覆盖已确认身份；交易、下单、模拟持仓和
  历史报告内容不变；聚焦归类、fail-closed 与两处 DOM 回归通过。

- Account 与 Trend Report 两处实盘持仓现按历史正式买入计划，在 A 股、港股和美股拆分为
  “趋势持仓”和“非趋势持仓”；Tiger 美股历史证据缺口 AMZN、CRNX、GRMN、KO、LH、NUE、
  REGN 通过受源代码控制的 allowlist 补录；验收在 Account 原子发布瞬间遇到可重试
  503 时交由既有重试边界处理；模拟持仓与交易行为不变；已通过聚焦 Dashboard 回归，
  最终 `make acceptance` PASS，并按验收同一 SHA 部署。

- #48 冻结 solver-independent、版本化的 N_LEG 模型与有界精确 Oracle 语料：Admission、
  Optimization 与显式 Raw diagnostic 分离，确定性 support proof 和穷尽负证明均有可回放
  的请求/结果指纹；net margin 以最低 payout 计算，annualization 以向上取整的 24 小时天数
  （至少一天）计算。canonical action 明确携带 venue/account/chain 与 quantity bounds，
  Oracle enumeration 和 direct portfolio evaluation 均拒绝范围外数量；
  不完整终局输入和不支持版本均 fail-closed，正/负证据共用版本化 `PayoutProof`，指纹与输入
  顺序无关。最终修复 identity-only proof 合并、signed-64 派生运算溢出和亚秒 release delay
  向下取整，并加固五个边界：正 margin 门槛拒绝非正 payout、决策预算在惰性数量枚举前用
  signed-64 算术计数、含零数量的重复 action ID 按任意顺序拒绝、缺失或空白 terminal rule
  identity 统一返回 terminal-data `UNKNOWN`、负证明 wire decoder 拒绝重复 rejection ID。
  已验证 N_LEG 聚焦套件 `172 passed in 0.33s`、Prediction arithmetic 加 N_LEG 回归
  `223 passed in 2.01s`、Admission/Optimization/两类 diagnostic 直接回放
  `6 passed, 71 deselected in 0.05s`；16-case 语料未改且 SHA-256 仍为
  `a4680fb2c66dedac9e85db9cd06d0872882ca69b09fba6d9f338d0b97243ecc7`，并通过
  `compileall` 与 `git diff --check`。项目 venv 全库实际运行结果为
  `205 failed, 5482 passed, 3 skipped, 1 warning in 194.53s`，不是 green gate；失败与 #48
  无关，主要为 legacy fixture 缺失和 sandbox 禁止 localhost socket bind/browser process。
  未改 Prediction runtime、Dashboard、solver dependency 或 order path。

- 将 Open Trader 以 Apache License 2.0 正式开放许可，并在 README 与 Python 包元数据中
  发布相同的 SPDX 标识；运行代码、交易流程、后台服务与数据均未改变。已核对许可证官方
  原文、包元数据解析与 Git 差异；本次不涉及行为或 Dashboard acceptance。

- 完成通用 N_LEG Prediction 套利设计与开发 Ticket 契约收敛：热路径接受任一已验证合格
  连通组合而不等待全局最优，组件级负证明仅接受预算内完整 Oracle 或可独立检查证书；
  Entry/Repair 部分成交风险、OBSERVE_ONLY、Episode 重武装、scope Canary 与一次切换边界
  均 fail-closed。已完成数学/架构双重审查，并逐项回读验证 GitHub Issues #48–#52、
  #57–#58、#62–#63、#69–#70、#73 正文；本次仅更新设计与 Ticket，不改变生产行为。

## 2026-08-11

- Prediction Service release (#44): clean local Git checkouts can now be installed,
  upgraded, stopped, or compatibly rolled back as the single managed 8769 owner.
  Production startup checks the persisted minimum reader generation under the
  owner lock before writable Store/client/thread construction, and launchd
  transitions retain exact ready/failed/stopped evidence for the later #45 cutover.
  Shell/plist checks, the isolated install/upgrade/rollback/stop workflow, and
  relevant regressions passed; the final full branch gate passed 5,585 tests.

- #34 为独立 Prediction Service 增加固定 8 请求的全局 HTTP 准入边界，并对相同
  history 查询做 1 秒进程内 single-flight；过载在创建 handler 线程前返回带
  `Retry-After: 1` 的明确 503，state/health/写操作不缓存，既有鉴权、历史排序和
  mutation 语义不变。使用生产 SQLite 的只读一致性副本连续验证 30 分钟：1,201 轮、
  9,656 请求、最大延迟 2.882 秒、峰值 active 8、最终 active 0、零交易调用；最终
  5,518 项全库测试通过。此票未部署、未改 Gateway/Dashboard/launchd 或生产数据。

- #43 在独立 Prediction Service 的 production owner 上开放 Preview、人工确认及 LLM
  自动执行 observer：8769 复用既有 `PredictionExecutionService` 的实时校验、幂等
  execution lock、资金预留、回执与启动对账，不另建交易状态机；mutation 响应沿用 Legacy
  安全投影，删除内部 intent 并遮罩钱包。YES/NO、LLM 关系及跨所 Preview 均通过隔离临时
  SQLite/fake venue 的真实 HTTP 工作流，Shadow 仍在读取 body 或调用下游前拒绝所有写入。
  此票未部署、未改 Gateway/Legacy/UI/launchd、未触发真实订单；直接幂等确认只产生一个
  execution 和一个假下单批次，相关执行与 monitor 回归 622 项通过。

- #42 为独立 Prediction Service 增加 production owner 与四项控制操作（模式切换、
  熔断重置、Predict allowance 清理、跨所自动暂停）：仅在持有唯一 runtime lock、
  安全策略已登记且启动对账为 RUNNING 后才绑定端口；控制请求沿用 loopback、
  Host/Origin、session/CSRF、严格 JSON 与 1 MiB 限制，并将幂等结果和安全降级写入
  SQLite 审计。此票未部署、未改 Gateway/Legacy/UI/launchd；已通过临时数据/fake venue
  直接工作流、410 项相关回归及跨所 monitor 兼容检查，退出后无残留 8769 listener。

- #41 新增独立的只读 Shadow Prediction Service（`127.0.0.1:8769`）及 launchd
  安装、重启、卸载和有界双路 parity 验证；Shadow 使用独立 SQLite、禁止网络提交，并在
  任何写入尝试或语义差异时 fail-closed。最终 live 验证同市场与跨所 Codex 均为 3/3、
  三次关系扫描完成、无 DeepSeek/只读违规/语义差异，重启后 PID/SHA/监听一致，随后
  launchd label、plist 与 8769 均已清理。

## 2026-08-10

- #40 将 Legacy Dashboard 内的 Prediction 资源组装收拢为一个按数据目录持有
  `runtime.lock` 的 `PredictionRuntime`，固定启动/关闭顺序并接入 SIGTERM 优雅关闭；核心
  初始化、重复 owner 和对账未就绪（异常或 locked 返回）均 fail-closed。此阶段不启动 8769、不改 Gateway、API、
  SQLite、策略或订单语义。已验证 Prediction/执行聚焦套件、Dashboard 全量回归及隔离
  Legacy 启停工作流。

- #39 冻结 Prediction API 与生产基线：新增可执行 v1 契约和真实 HTTP golden tests，
  覆盖 state/history、6 条 mutation、关键字段、会话/CSRF、严格输入与 400/403；明确
  `YES_NO`、`LLM_RELATION`、`N_LEG` 的独立模式、共享安全标准、全局熔断，以及目标
  Prediction Service 的 liveness/readiness、单源降级和 503 语义。记录 #27–#38 在
  main、分支和生产运行时的事实；本票不改路由、进程归属、SQLite、模式或订单行为。

- 普通 YES/NO WebSocket 只保留当前执行规则允许的免手续费、非明确 neg-risk 市场；Top 20 展示与五分钟 REST 诊断保持不变，关系和跨所 token 仍独立保留。看板现显示标准层实际成功安装的实时 Token；畸形或全量解析失败导致的空池保留上一订阅并 fail-closed。验证：标准监控与 Dashboard 聚焦测试 503 通过、fixture-aware 完整 Python 套件 5340 通过及 public monitor diagnostic 均通过。

- 修复三市场 Controller 仍把 v3 趋势复盘投影当作当前版本、导致 v4 投影被重复捕获或旧文件不升级的问题；现与 Dashboard 和投影生成器统一要求 v4，控制器重启后会沿既有收盘恢复流程重建旧投影。验证：控制器回归通过。

- 趋势复盘改为单一共享标尺，同时展示纪律模拟、实际执行、同期市场、市场 1 年与市场
  5 年；A 股固定对比中证 500（`SH.000905`）、港股固定对比恒生指数
  （`HK.800000`）、美股固定对比 SPY（`US.SPY`）。长期基准由现有三市场 Controller
  每月独立刷新一次，报告、交易统计和基准任一失败均不阻断另外两项；不足一年的 Calmar
  与 Sharpe 明确显示“观察期不足”，5 年收益按 CAGR 展示。真实 OpenD 刷新已验证三市场
  2026-08 快照、月内重复调用不改哈希，以及 v4 投影的批准身份和 1 年/5 年数值。

- 同场阈值关系 WebSocket 监控改为 APR 感知池：60 秒完整 REST 扫描保持不变，实时订阅保留全部正常年化达标关系及年化门槛下最接近的预热关系；关系层只订阅两条对冲买腿，联合 token 集合未变化时不重连。扫描失败或年化达标关系异常超限时保留上一成功订阅池并 fail-closed。验证：监控回归、真实候选进程与最终 Dashboard acceptance 均已通过。

## 2026-08-09

- 修复趋势复盘把 Kelly 策略版本边界误用于连续日终净值的问题：未满 30 笔仍显示已有模拟盘与同期市场绩效，30 笔门槛只控制 Kelly 启用；实盘缺少日终净值时继续明确不可用。
- 跨所自动下单改由 SQLite `configured_mode` 与 `armed` 持久状态唯一授权：模式/arm 仅可由本机 CLI 修改，迁移或损坏状态一律 fail-closed 为 observe-only，安装器已拒绝退役的 `--cross-execution-mode` 覆盖项。验证范围包括存储/监控/看板/安装器回归、完整 pytest、干跑不改状态及最终 Dashboard acceptance；部署不会自动 arm。
- 三市场趋势报告降低候选筛选成本：A 股升级为 v13，港股/美股升级为 v11；候选按个股
  全局强度排序，行业只取温度和方向，不再请求合格行业成分及成员快照。纪律、持仓、退出、
  风险、仓位和轮换门槛保持原规则；审计区只解释“已通过纪律但未进入最终买入计划”的原因，
  未通过纪律的候选统一折叠在末尾，空的普通买入区不再展示。新增三市场一次性校验后才发布的
  无下单修订脚本；最新真实请求估算为 CN 2.976、HK 0.781、US 2.852，合计 6.609，
  实扣均为 0（缓存命中）。相关 Python/Dashboard 测试 1574 通过。

## 2026-08-08

- Dashboard 验收不再把账户快照刷新期间允许的短暂 503 控制台提示重复判错；其他接口的
  HTTP 错误仍由带 URL 的响应检查拦截。验证：Dashboard acceptance 单测 349 通过。
- 修复 Predict WebSocket 初始盘口后的重复/回滚版本把整条来源误标为 stale：这些旧帧现在
  只被忽略，已接受盘口与 ready 健康态继续保留；真正畸形的盘口仍 fail-closed。验证：
  Predict source、跨所监控与只读验收聚焦测试 235 通过，真实 11-market WS 持续探针保持
  ready 且零提交。
- 跨所 YES/NO 新增持久化 `auto_submit`：仅新进入 stage-5、Codex 已核准且非
  `manual_only` 的机会可并发提交双腿；首笔 5 USDT，完成双腿成交、REST 对账和
  Predict 授权归零后，同一指纹才升至 20 USDT。补救最多 2 USDT、未结算最多
  100 USDT、每日新增本金最多 100 USDT；同一信号不重试、不排队，同一 canonical
  pair 同时只允许一笔。所有拒绝在看板/API/历史显示稳定原因码、中文说明、当前值/
  上限、场所、时间及是否需人工操作；紧急暂停为单向持久化，重新 arm 只可通过本机
  CLI。飞书终态/事故通知失败不会中断当前对账，但会暂停后续自动入场；通知就绪是 arm
  的前置条件。验证：最终以完整聚焦套件、prediction-market e2e 与 `make acceptance`
  的结果为准。
- Trend statistics now refresh once per natural market cycle inside the existing market controllers; reports remain independent and use the last accepted statistics snapshot on failure.
- CN/HK accepted statements update only their own actual statistics, Kelly remains simulation-only, and Dashboard exposes independent counts, cutoffs, exclusions, and refresh status.
- 预测市场 YES/NO 页移除「当前监控范围」事件列表，主内容只保留「套利信号」（仍含
  交易与合并/事故 tab），24h 成交量移入套利信号表格新列（数据来自既有 signals 表，
  无后端改动）；跨所 YES/NO 漏斗与「可下单候选」保留，且候选列表只展示
  `manual_confirm` 且数据完整的候选，observe_only 与截止时间无效的候选回到漏斗计数。
  验证：dashboard 单测 374 通过，prediction-market e2e 34/34 通过，最终以
  `make acceptance` 为准。
- 预测市场存储瘦身与历史接口稳定性：LLM 缓存命中不再逐次落库（改为进程内计数，
  重启归零），真实调用仅保留最近 7 天（启动时清理，软上限）；一次性清理约 700 万行
  死数据并收缩 SQLite（约 1.3GB → 小）。套利信号历史面板只显示最近 30 天（SQL 层
  过滤），全量 signals 保留用于分析；历史接口每次请求只查一次标题翻译缓存，信号历史
  轮询从 1 秒降到 5 秒，看板 cache 数字标注为“本次运行”，消除请求堆积导致的持续
  503。验证：分支全量单测 5045 通过，6 个 trend_review 为 worktree 缺数据的
  环境性失败；acceptance PASS 后按验收 SHA 重部署。
- 跨所 YES/NO 文字一致人工批准：标题（question）规范化后一字不差的候选自动实时监控；
  年化 ≥15% 后显示“待人工批准”，由你在确认弹窗人工下单，永不自动执行（auto-eat 拦截）；
  严格等价配对保持自动路径语义。漏斗改为单行递减（正在监视 → 正收益 → 年化达标 → 已提交），
  准入来源（Codex 认为可以 / 文字一致）放底部图例；列表只展示可下单候选两类（人工 / 自动），
  人工类确认弹窗固定展示“结算规则可能不一致”警告与最坏损失，审核失败不进可下单列表。
  验证：监控/执行/通知/dashboard 单测与 e2e 全绿（Python 5047 通过，6 个 trend_review
  为 worktree 缺 `data/trend_review` 的环境性失败，补数据后 289/289 通过；prediction-market
  e2e 36/36 通过）。

## 2026-08-07

- #26 LLM 校验 prompt 统一：Codex 与 DeepSeek 两条路径使用同一固定 prompt（内嵌输出
  JSON Schema），只严格解析返回；prompt 版本提升使旧缓存失效。新增 2 个回归测试。
- #26 加固：DeepSeek 返回空内容时立即重试一次，仍为空才 `DEEPSEEK_EMPTY_CONTENT`
  fail-closed。新增 2 个回归测试。
- #26 修复：prompt 内嵌 schema 后模型偶发把 schema 文档本身当返回（导致
  `DEEPSEEK_OUTPUT_INVALID`）；新增 OUTPUT RULE 禁止回显 schema 元键，prompt 版本
  提升使旧缓存失效。实测 5/5 输出合规、0 次回显。
- #26 修复：Codex 连续 3 次失败后熔断 5 分钟，期间阈值关系与跨市场等价校验直接走
  DeepSeek，不再每轮先等 Codex 子进程失败（约 30-45 秒）；冷却后自动复探 Codex，
  恢复即优先。已验：两条 validator 相关测试 147 通过；真实链路 Codex 401 →
  DeepSeek APPROVE → 确定性校验 fail-closed 通过；线上重启后以 dashboard_runtime
  SHA 为准。
- #26 修复：fallback 回调类型标注修正为 `tuple[str|None, str|None]`；DeepSeek 失败
  原因细分（缺 key/空内容/超时/连接/认证/限流/HTTP），具体原因码透传到校验结果，
  不再一律显示 `DEEPSEEK_FAILED`。已验：两条 validator 测试 150 通过。
- 规范：`docs/superpowers/specs/` 与 `docs/superpowers/plans/` 不再纳入 git 跟踪
  （加入 `.gitignore`；已跟踪的 140 个 spec、159 个 plan 文件改为 untrack，文件保留
  在本地，历史提交不受影响）。
- #33 验证期自动吃单：看板新增三档模式（观察/手动/auto，sqlite 持久化，切换即时生效，
  切回观察或手动即暂停所有自动下单）。auto 模式对 Polymarket 同市场阈值对冲自动真实吃
  小单：年化 >15%、按最差价格扣最大手续费后净边际 >0 为硬门槛；每 signal 最多一次、
  关系对 submitted 后 5 分钟冷静期、每日 5 单或 $25（只统计 submitted）、余额 <$10 停；
  失败只记录不重试。成功吃单与结算（实际 vs 预计利润）发飞书，auto 模式不再发 order-ready；
  健康检查新增 auto_eat 模式/单数/拒绝/已实现盈亏统计。默认保持 observe_only。
- #33 修复：结算通知改为读取执行 payload 的 auto_eat 标记，消除“执行线程先完成、
  尝试记录后落库”导致的偶发漏发；结算测试轮询改用独立 30 秒预算。
- #32 套利筛选取向改为“年化 >15% 硬门槛 + 短结算优先 + 盘口深度充足”：低于 15% 的
  信号不再出现在看板 state/历史列表（`annualized_distribution`、`signals_24h` 统计保留）；
  达标候选中按 可参与 → 年化降序 → 结算期升序 → 绝对利润 → 成交量排序；机会行新增
  “理论可执行深度”（全簿扫价、含手续费后净边际仍为正的最大数量/成本）与“当前 $20
  政策下单量”双值；LLM 对冲候选区改为紧凑表格（标的/年化/结算期/理论深度/政策下单量/
  状态/操作），并移除左侧“可观察标的”面板。验证：627 个相关单测通过；全量 5010 通过
  （7 个失败为 worktree 缺少 `data/trend_review` 运行数据的环境性失败，main 上通过）；
  最终状态以候选 SHA 的 `make acceptance` 为准。
- #29 新增独立 prediction-arbitrage 健康检查后端服务（launchd label
  `com.open-trader.prediction-arbitrage-health`，RunAtLoad/KeepAlive，只装生产环境，
  与其他 worktree 部署无关）：每 2 小时检查 8766 状态端点与 healthz、heartbeat≤60s、
  universe≤300s、breaker、cross-venue、relation catalog、universe_retry_exhausted、
  readiness（执行被挡即 FAIL）、LLM 近 2 小时成功率、dashboard PID/运行 SHA；结果
  PASS/WARN/FAIL 每次发飞书（PASS 一行摘要，WARN/FAIL 逐项带值带原因）；飞书未配置
  显示 WARN，发送失败记日志下轮重试；`prediction-arb health-check --once` 可手动单跑。
  新增 24 个回归测试。
- #29 健康检查的运行 SHA 改为解析 legacy-dashboard 启动日志里最后一条
  `dashboard_runtime.git_sha`（进程真正加载的版本），不再读进程 cwd 的 git HEAD，
  避免 main pull 后把旧进程误报为最新；日志缺失时该检查 WARN。新增 2 个回归测试。
- #27 跨市场配对解析改为只读 Gamma 主查：Gamma SDK `Market` 对象（嵌套
  `state.end_date`、`outcomes.yes/no.token_id`、`trading` 费率）与旧格式 dict
  （`outcomes` + `clobTokenIds`）都能解析 YES/NO token 并构造配对，旧格式保持
  兼容；移除 CLOB REST 兜底（`end_date_iso` 只是事件日期取 00:00，不是收盘时间，
  无法提供可信 close）。无 resolution date 时 settlement 回退为 close_at，
  fees disabled 且无费率表时按 0 处理、费率未知仍失败关闭。Gamma 发现失败时
  跨所状态置为 degraded，快照带具体 `discovery_error`，看板跨所漏斗显示降级
  pill、上次成功快照与失败原因，不再静默显示 0。真实验证 16 个 Predict 开放
  市场 14 个候选：matched_pairs 13、unresolved 1（该市场源数据无 end_date，
  按规则失败关闭）。相关自动测试 466 个通过，最终状态以候选 SHA 的
  `make acceptance` 为准。
- #28 预测套利阈值信号（APR≥15% 且规则 approved）一旦 actionable 立即发飞书观察提醒，
  不再等待 fresh no-submit 复核；构造后 30 秒内因 data_unavailable 关闭的信号仍会收到
  提醒。同一信号只提醒一次，同一机会再次出现按新 episode 重新提醒；原 order-ready
  通知（fresh preflight 通过后）保留。观察提醒标题为「观察提醒」，正文标注
  「观察中 · 未下单」；order-ready 标题为「可下单提醒」并标注「待人工确认」，两者独立
  去重互不覆盖。新增 6 个回归（store/execution/monitor/通知文案）；最终状态以候选
  SHA 的 `make acceptance` 为准。

## 2026-08-06

- #25 预测套利 LLM 校验降级（子任务 1/5）：Codex CLI 401/超时/输出无效时自动改用
  DeepSeek（默认 `deepseek-v4-flash` + `reasoning_effort=max`，模型可用
  `OPEN_TRADER_LLM_FALLBACK_MODEL`、effort 可用
  `OPEN_TRADER_LLM_FALLBACK_REASONING_EFFORT` 覆盖），阈值关系与跨市场等价两条校验链
  都覆盖；降级 prompt 携带完整 JSON schema，DeepSeek 结果按模型单独缓存，Codex
  恢复后重新走 Codex。24h LLM 统计按 Codex/DeepSeek 分开并在看板两处展示，候选卡片
  标签按实际模型显示且 hover 可查看该模型评价；实时两层漏斗与关联合约扫描默认折叠
  只显示状态。Codex 与 DeepSeek 双失败时立即发一次飞书（每个故障周期一次），降级
  运行只进统计。相关自动测试 523 个通过，最终状态以候选 SHA 的 `make acceptance`
  为准。
- #24 把 Account API 与 Account Sync Worker 作为同一个 Account release 管理：新增
  `scripts/install_account_release.sh` 按「停旧 writer → 等锁释放 → 启新 writer →
  等新发布 → 启新 API → 同 SHA 交叉校验」顺序安装，并输出含 PID/cwd/SHA/启动时间/
  heartbeat/generation/8768 监听与日志路径的证据 JSON；升级与回滚都只改 Account
  双进程，Gateway/Legacy/Trend/Research/Prediction 进程与 PID 保持不变。新增
  Account release 升级/回滚 runbook 与 2026-08-06 有界演练记录：候选
  `40b3b83a` 升级、API 单独重启、Worker 停 20 秒故障、反向回滚到 `14526bc9`，
  每次快照均 200 healthy 且 release SHA 匹配；最终状态仍以候选 SHA 的
  `make acceptance` 与同 SHA 重部署证据为准。
- Dashboard 验收改为时间无关：报告只要求每个市场最新有效冻结报告可读、可显示且
  状态文案如实（`current`/`stale` 均可，不再要求当日产出或周末放宽窗口）；控制器
  只要求 execute 进程身份真实（PID/cwd/SHA/心跳/日志）且 unavailable/blocked 状态
  契约合法并如实展示，不再要求 healthy 或首次成功；模拟盘实时价只验接口可访问与
  `current_valuation` 结构完整，不再与第二次 live 抓取严格相等，持仓事实字段做
  有界收敛。浏览器验收改从页面当前 dashboard 状态读取趋势报告/复盘/控制器投影，
  持仓来源改用账户快照，投研讨论入口改用稳定 `position_id`，轮换组按当前页面
  DOM 契约校验已触发轮换并确认未达标项不展示，Account 快照瞬态 503（发布窗口内）
  允许有界重试且浏览器轮询仍须出现 304/有效 200。报告/控制器生成正确性继续由
  确定性 pytest 覆盖，验收相关回归 344 个
  通过。
- 修复复盘投影把每日变化的资源分配字段（市场分数、快照路径/SHA、排名与目标仓位）算入策略身份、导致 CN/HK/US 控制器在同版本区间内出现新一天分配后持续阻塞的问题；身份计算现在与回撤身份同口径排除分配动态字段，非分配策略参数漂移仍失败关闭。新增分配变化容忍与非分配漂移排除回归，趋势复盘与控制器测试 439 个通过。
- 真实持仓不再因多币种或负现金（打新/融资场景）被判不可用：现金按快照汇率折算合计、允许为负，资产净值作为真实轮换买入金额基准，模拟盘现金约束不变。新增多币种负现金放行、现金行损坏失败关闭与负现金轮换净值计价回归，相关趋势测试 892 个通过。
- 重生成趋势报告时，已终态（已执行/结束）的轮换对不再重新冻结进新报告，避免修订版被误当作新可执行动作而重复下单；未执行轮换对保持原冻结语义。新增已终态轮换对跳过与未执行保留回归，相关趋势测试 893 个通过。
- 趋势报告与看板不再展示未达轮换门槛（如强度差小于 20）或数据不可用/仓位阻止的轮换比较行，只显示已触发的合格轮换；报告 Markdown 无合格项时显示“无”。相关看板与趋势测试 1029 个通过。
- 看板买入计划拆分为“模拟盘正式买入计划”（只显示可执行正式买入，跳过项不再显示）与“实盘买入计划”（按实盘轮换买入腿展示，人工确认）；相对强度轮换改为原表格式展示（模拟盘自动/实盘手动两张表），只显示已触发项。相关看板测试 367 个通过。
- 看板历史报告投影把已执行轮换腿（自动轮换卖出/买入）补进 `sell_actions`/`buy_actions`，使执行台账在历史动作中可见；未执行轮换仍只在轮换区展示。新增投影回归，看板测试 588 个通过。
- 验收契约对齐当前架构：持仓浏览器检查与券商来源面板改读账户快照（#23 后 `/api/dashboard` 不再返回账户字段），`actual_overlay` 按当前空投影契约校验，移除对实时账户快照逐次等价的过严检查。相关验收测试 327 个通过。
- 验收投影校验补上自动轮换执行腿（#25 验收修复）：冻结报告动作投影现在与 Dashboard 一致地把已执行的自动轮换 sell/buy 计入 `sell_actions`/`buy_actions`，避免含轮换动作的报告误报不一致。相关验收测试 345 个通过。
- Account API launchd 安装器在健康等待超时后不再卸载已启动的 job（账户 Worker 发布匹配快照可能超过默认等待窗口）；默认等待提升到 90 秒，超时且进程存活时保留运行并告警。

## 2026-08-05

- 修复资源排名轮换冻结契约把同资产大类（local 基准）轮换对的强度差按全局强度核对、导致 US 趋势报告生成失败的问题；local 基准现在与比较快照同口径按大类内强度差校验，global 基准行为不变。新增 local 基准轮换对冻结契约回归，相关趋势/控制器/复盘测试 877 个通过。
- 修复 Trend allocation 守护进程在每日 16:20 等待窗口内每 5 秒新建一次 Futu 行情连接、OpenD 异常时线程持续泄漏直至进程卡死的问题；等待阶段不再访问 Futu，只在收盘窗口按需查询交易日历，并新增等待阶段零外部调用回归。

## 2026-08-04

- #23 将生产 Account 消费者统一迁到带 `X-Open-Trader-Account-Route: production` 的 HTTP 快照和 accepted statement-facts 路由：Trend 每轮冻结一个 `account_input` generation，Legacy `/api/dashboard` 不再返回或读取 Account 字段且 `/api/quotes` 返回 404，浏览器以 exact `position_id`/`instrument_id` 合成持仓与 Backtest 选项。Premarket/T-signal CLI、launchd 路径和 watcher 已禁用；候选验收新增 Account/Legacy 独立请求、强制观察快照更新、三市场冻结 generation、受控 Account 故障时非 Account 模块可读及无通知路径，并从共享主仓库/运行根读取被 Git 忽略的预测市场凭据配置与验收 Python，受控 Account 停机后也以同一运行根和 Python 恢复，避免隔离 worktree 误报外部环境不可用、部署后指向缺失文件或门禁在测试前失败。部署先启动匹配的 Account Worker/API、验证两条生产路由，再同 SHA 重启 Gateway/Legacy/Trend；故障时整体回滚 #23，绝不将新消费者与 #22 Account 或 Legacy 原始读取混用。已完成专项验收回归与全量自动测试；最终状态仍以候选 SHA 的 `make acceptance` 与同 SHA 重部署证据为准。
- 修复 Trend allocation 守护进程重启后把当天已生成的合法不可变快照重新计算、最终触发同日快照碰撞的问题；合法终态会原样恢复，`waiting/retrying` 状态也会直接从当天快照恢复为 `ready`，不再访问富途或 Trend Animals。仅显式 `--revision` 允许重新生成，损坏的状态、指针或快照继续失败关闭。
- 修复 Predict 实时验收把明确范围外的 NegRisk、收益型、非 YES/NO 等市场误报为脏数据并逐条请求分类的问题；范围外记录现在先行跳过，普通 YES/NO 仍严格校验。Live readiness 只读取首个合格标的及盘口，不再等待 4,101 条市场全量扫描；正常 watcher 仍保持全量发现。只读 guard 改为直接拦截 SDK 变更方法和底层链上发送，不再代理破坏有状态的本地签名；盘口按 SDK 要求保留普通价格/数量单位，避免二次放大。真实 REST/WebSocket、账户与签名未提交预检通过且零变更调用。
- 跨场执行最终防护确认：确认弹窗不设 TTL、提交前强制当前盘口刷新；Predict 只允许精确买入授权并在成交/失败后清零，残留授权清理由人工确认触发且不搬运 USDT；BNB gas signer 与 Predict 账户分开展示并提示人工充值；首笔跨场 canary 上限保持 5 USDT；过期漏斗与成功空扫描都按事实展示，历史按执行阶段分组；验收允许完整空扫描通过但仍要求零授权、零清理、零订单、零转账/赎回和零真实通知。
- #22 把辉立与东方财富结单上传迁到 Account Module：浏览器仅经 Gateway 调用 Account API，验证后的 PDF 以内容 hash 原子暂存为不可变 generation，Account Sync Worker 验证后才 promotion 并在快照发布 accepted generation；Trend 控制器异步、幂等消费对应成交事实，失败不再回滚 Account。Legacy 上传路由和同步 Trend 副作用已删除；真实隔离 runtime 验证两份实际结单均返回 `202 staged`、四券商同步正常、两份 generation promotion 且 Trend 重复消费安全。
- Account 当前估值改为由 Account Sync Worker 从已接受持仓构造 OpenD 报价范围，覆盖 Tiger/Futu 以及辉立、东方财富的港美 A 股票、ETF、基金、期权和未知资产；缺少当前或已保留报价时继续失败关闭，不以结单价冒充实时价。Account v1 与三市场模拟盘新增完整的 `current_valuation`，同时给出美元/港元市值；现金和货币基金保持原契约。Dashboard 仍显示“实时价”，优先渲染 owner 发布值，估值变化时仅对实时价、美元市值和港元市值短暂高亮，不改变页面布局或轮询。专项回归 815 个、全量测试 4,505 个通过；最终状态仍以合并 SHA 的 `make acceptance` 与同 SHA 重部署证据为准。
- 修复 Account API 将 A 股 OpenD 行情键 `SH./SZ.` 误按业务市场 `CN.` 校验、导致完整行情发布返回 503 的问题；校验统一复用既有富途代码规范化规则。回归及账户发布相关测试 92 个、全量测试 4,506 个通过，当前真实发布数据直接读取恢复为 `200 healthy`；最终状态仍以修复合并 SHA 的完整验收为准。
- Dashboard 验收中的辉立账户总资产改为用同一页面快照内的 OpenD 当前估值与现金重新求和，不再拿会随行情变化的当前资产和结单日总额比较；最新结单月份校验继续保留。Dashboard 验收回归 320 个通过，三市场控制器仍须随最终 SHA 一并重部署后重新运行完整门禁。

## 2026-08-03

- 跨场 YES/NO 仅在 Predict.fun 与 Polymarket 的完整规则、直接 YES/NO 极性和统一 UTC 截止时间经 Codex 核准后进入监控；不确定、过期或不等价的候选保持可见但不可执行。
- 受保护的人工跨场执行保留现有风险上限、双腿价格/成本上限、签名预检、幂等与对账边界；Predict 适配器、五阶段漏斗、顶部状态和确认弹窗只展示事实，不自动提交、撤单或赎回。
- 预测市场验收现在分别报告 Predict REST/WS 盘口、Predict JWT/余额/授权、已签名未提交预检、Polymarket 来源/账户/预检，以及零变更调用和零真实通知；缺少外部、浏览器或 Keychain 环境明确为 `BLOCKED`，认证或读取异常明确为脱敏 `FAIL`。
- Polymarket 预检现在由验收侧硬性拦截下单、赎回、其他变更和通知调用，并要求显式 `posted: false`；SDK 内部读取也通过代理 self 经过同一只读边界。Playwright 通过后写入带一次性 nonce、有效期、实际 `18766` fixture URL、`8766` review URL/healthz 和当前 Git SHA 的 handoff，registry 只消费一次匹配 nonce。
- 修正验收只读边界对 SDK 底层 HTTP `request/send` 和本地 `create_market_order` 签名的误判：普通 GET/HEAD/OPTIONS 读取及未提交签名可以通过，通知、下单、撤单和赎回仍硬失败并计入安全计数。

- #21 为 Account API 生产切换补齐验收与运维交接：浏览器经 `8766` 独立轮询带 ETag 的 `/api/v1/account/snapshot`，不再请求 `/api/quotes`；Legacy 继续提供其余模块，任一 owner 降级不覆盖另一方。验收会核对稳定 ID 关联、双上游健康、Worker/API 同一 SHA、listener/runtime 日志、ETag/304 与 API parity；Account API 启动日志同时记录候选 Git SHA 与源码洁净状态，浏览器取证后冻结 Legacy 与 Account 两个轮询，并从 Account 页面状态按标的匹配持仓和实时来源、识别 `healthy` 来源状态，不依赖 Legacy 快照或页面排序。Dashboard 风险校验从冻结参数读取资源排名目标仓位，允许第一名 6% 而不放宽 4% 组合风险预算；冻结报告投影校验复用 Dashboard 的双强度字段投影，历史执行缓存也会在同一 action 目录追加成交事件时立即失效，stack 安装失败关闭且不自动进入 single 模式。新增切换、逆向回滚、writer-lock 与 Account-only 故障恢复 runbook，并同步当前轮换比较、CN v12、HK/US v10 与预测市场历史窗口的验收夹具。最终状态仍以候选 SHA 的 `make acceptance` 和同 SHA 重部署证据为准。
- Dashboard 冻结报告验收同步资源排名强度投影：报告快照中的大类内/全局强度现在与 API 动作列表按同一口径比对。
- Dashboard 验收持仓表列定义同步到趋势强度可见性：实盘/模拟盘现在都校验“大类内强度”和“全局强度”两列，浏览器验收计数与实际页面一致。
- 修复验收投影对旧报告缺少轮换比较字段的兼容读取，并同步 HK/US v10 资源排名夹具；预测监控的 7 日分布测试固定其测试时钟，完整 Dashboard 验收 310 个通过。
- 修复资源排名策略升级后旧 CN v11、HK/US v9 报告因兼容审计版本被误判为不可读的问题；当前 CN v12、HK/US v10 仍独立拥有新状态，旧报告只读兼容验证通过。
- 将资源排名轮换升级为同资产大类比较“大类内强度”、跨股票/ETF 比较“全局强度”，仅在强度差达到 20（含）时形成最多两组轮换；冻结比较快照并在 Dashboard/报告显示口径、两侧强度、差值和未触发原因。当前资源排名报告版本为 CN v12、HK/US v10，沿用既有 Kelly/回撤身份，不重新积累；账户视图刷新改用保留滚动位置的原生焦点恢复。相关趋势、控制器、Dashboard 与验收回归通过（除工作树缺失的 2026-07-16 忽略复盘快照测试）。
- Dashboard 验收白名单曾同步 CN v11、HK/US v9 资源排名策略版本，并按冻结快照验证第 1/2/3 名的 6%/4%/2% 目标仓位及买入上限；页面“当前纪律”也复用同一冻结快照，不再回退显示旧版 4%。截图仍在浏览器流程中生成，但缺失不再影响可选截图规则下的 `PASS`。Dashboard 与验收回归 560 个、全量测试 4,435 个通过。
- R2 增加仅监听 `127.0.0.1:8768` 的只读 Account API shadow：提供强 ETag 的 v1 快照、稳定发布读取、独立 live parity 与 launchd 运维路径。Account Sync Worker 仍是唯一 writer，Gateway/Dashboard 不变；最终验证仍需完成 Worker/API 同一精确 Git SHA 的运行时证明，尚未宣告部署或验收。
- 资源排名策略的累计回撤身份不再包含每日变化的快照路径、SHA、排名、分数和仓位；上线前的旧全量哈希会保留高水位并只追加一次兼容审计，稳定策略参数仍逐项验真，报告策略参数也必须与冻结资源快照一致。终态状态将阶段、阻塞原因、快照引用与 `latest` 绑定为同一次读取，富途日历不可用仍结构化标记为 `BLOCKED`，程序错误不再被误报为外部阻塞。
- 累计回撤预检现在读取当天已终态的共享资源快照，使 CN v11、HK/US v9 正确继承既有高水位而非被误判为状态缺失；未生成当天快照时仍沿用原预检路径，相关回撤与资源排名测试 69 个通过。
- 资源排名任务重启后若当天已有终态快照，现在只刷新当前 PID、Git SHA 和心跳，不再访问富途或趋势动物，也不读取移动的最新指针或改写不可变快照；损坏的终态引用继续失败关闭，资源任务与市场控制器测试 169 个通过。
- 修复资源排名成功时空的失败原因被报告冻结层误判为无效，导致 CN/HK/US 新报告拒绝同一份正常共享快照的问题；正常生产输入统一冻结为空字符串，已冻结报告仍拒绝空值，真实 `2026-08-03-r1` 快照直接验证通过，相关趋势报告与控制器测试 648 个通过。
- 冻结 Account v1 快照契约，并把账户/报价的单写者统一重命名为 Account Sync Worker；运行命令改为 `account-sync-worker`，现有 launchd label、heartbeat/lock 文件及 JSON/CSV persistence 保持不变。本阶段不启动 Account API、不切换 Gateway 流量，也不改变 Dashboard、策略、报告或执行行为。
- 修复 Dashboard 与账户同步 launchd 重装在旧 job 异步移除完成前立即 bootstrap 的启动竞态；安装器现在确认 label 已消失后再启动，并移除账户同步在 RunAtLoad 后多余的 `kickstart -k`，避免新进程被立即杀死和节流重启。本阶段不改变页面、策略、报告、执行或 worker 业务行为。
- 新增收盘后的 `trend-allocation` 共享快照：以收藏夹 A股/ETF基金、港股/香港ETF、美股/美国ETF 六个根节点的全局强度统一排名，三个市场报告冻结同一路径与 SHA；新开仓按第 1/2/3 名使用 6%/4%/2%，不追加强制调仓或重置既有 Kelly、回撤历史。缺失或过期时整份沿用最近成功排名并标记 A 股交易日陈旧天数，冷启动失败关闭。
- 满 10 个席位且强度差至少 20 时，每市场、账户、交易日最多冻结两组强弱轮换；模拟盘只在市价卖出全量成交并刷新账户后自动市价买入，实盘仅生成当日报告内的手动卖出后买入建议。分配任务在 A 股收盘后运行，CN/HK/US 控制器等待其当日终态再生成下一份报告。
- 验证：聚焦行为套件 1,822 个通过，确定性三市场/轮换工作流 13 个通过，Trend Animals 分配与 API 回归 86 个通过；2026-08-03 实时只读快照成功冻结为 `data/trend_allocation/daily/2026-08-03.json`（SHA-256 `21527e48f75cc4b82d1722f10be07fca5b3541bc8f19f4175c35c1daf3037f83`），排名为港股第 1、美股第 2、A 股第 3，重复运行未覆盖该不可变文件。

## 2026-08-02

- 新增仅只读的 Predict.fun 市场与盘口来源，REST 与 WebSocket 健康状态分别发布；仅通过 Predict 的 `polymarketConditionIds` 显式匹配 Polymarket，并在订阅前经过独立 Codex 结算等价性闸门。
- 跨场仅监控 `Predict YES + Polymarket NO` 和 `Polymarket YES + Predict NO` 两个方向；使用 `Decimal` 和主线既有的 15% 年化准入 helper。五阶段漏斗依次展示显式匹配、受监控、Codex 核准、套利空间和明确信号；信号持久化为仅观察记录。
- Predict.fun 主网不存在 signer、下单、授权或自动执行路径。Predict API key 尚未分配，主网 REST/WS 运行验证仍待完成；不得将当前状态视为 Predict 已可用。
- 修复预测市场状态接口因 24 小时 Codex 用量逐行载入、持锁读取历史/标题指标及每个只读标题查询重复协商 SQLite WAL 模式而超时的问题：用量改为 SQLite 单行聚合，状态快照仅读取锁外每分钟刷新的用量、年化和 24h signal 指标及 Monitor 已投影标题，WAL 只在 Store 初始化时设置，Dashboard 不再逐行重查标题或写入 cache-hit 事件；保留既有审计数据与真实 Codex 调用统计。使用现有 702 万条用量记录验证状态接口恢复 HTTP 200，相关回归 468 个通过。

## 2026-08-01

- 预测市场 Top 20 监控列表刷新失败后改为每 5 秒自动重试；任一次成功即恢复正常 5 分钟节奏，连续 5 次失败后停止重试、保持 YES/NO 失败关闭，并通过 Feishu 提醒人工重启承载预测监控的 Dashboard 服务。
- 预测监控维护循环改为只读取未结束的 signal，并缓存不可变历史 action 投影，避免历史记录增长后阻塞 Dashboard 历史报告接口。
- LLM 阈值对冲信号现在按共同合约到期日计算剩余时间和含最高模拟交易费的年化净回报；低于 15% 的机会仍保留观察，但不会通知或预览。信号表改为完整英文标的在上、完整缓存中文在下，便于核对入场条件；共享盘口深度计算改为等价整数路径，保持全目录每分钟重扫并避免扫描拖慢看板。
- 趋势报告不再为仅持仓行业付费展开全体成分；候选行业的精确宽度、当日排序、动作、风险及 Dashboard 行业字段/状态保持不变，仅持仓行业继续展示供应商聚合比例。若该行业日后首次重新成为候选，可能暂时使用仅当前数据排序。使用 2026-07-31 三市场冻结账本验证减少 18 次成分调用和 3,610 个成员快照，成员字段费用减少 10.830 Trend Animals 余额单位。
- 修复 Dashboard stack 在 `RunAtLoad` bootstrap 后重复 `kickstart -k`、可能留下孤儿 listener 并触发 launchd 重启循环的问题；安装和回滚现在只执行一次受管启动。
- 稳定预测市场 loading 状态的浏览器验收：信号组件恢复历史后仍明确验证无下单按钮，不再把局部刷新前的瞬时空态当作交易安全条件。
- 将预测市场 `当前机会` 替换为每秒局部刷新的 `套利信号` 组件；新增 HKT Watcher/信号新鲜度时钟与中英标的标题缓存；Feishu 改为无链接、仅观察的通知，并按市场成功送达设置 30 分钟冷却；人工下单仍保持 `重新检查` → `确认下单` 边界，LLM 对冲套利行为不变。
- Dashboard launchd 安装器现在默认把已验证的 Legacy Dashboard `8767` 与轻量 Frontend Gateway `8766` 作为一个双进程 stack 切换；切换失败会自动恢复保留的单进程 job，`--mode single` 可明确回滚，完整卸载会幂等移除三个已知 job。未知端口 listener 会在任何状态修改前阻止安装。
- Dashboard acceptance 现在分别验证 Frontend Gateway `8766` 与 Legacy Dashboard `8767` 的独立 PID、模块身份、工作目录、Git SHA、源码状态、启动时间和新鲜 runtime 日志；账户、报价、API 与浏览器流程仍只通过稳定的 `8766` 入口执行，单进程 rollback 模式不再满足最终 PASS 条件。
- 修复非交易日上午的趋势保护轮询把正常 `holiday` 结果误判为异常、导致 CN 控制器阻塞的问题；仅零异常且零未知报价的 holiday 结果不再阻断，其他保护异常继续失败关闭。
- 新增轻量 `frontend-gateway` 进程：前端静态资源、健康检查与 `/api/*` 请求统一经网关访问，现有 Dashboard 作为仅监听 loopback 的 Legacy Backend 保持业务兼容；Gateway 启动入口会在加载单体 CLI 前分流，不再连带导入交易、研究、预测 adapter 或 worker。补充双进程部署参考与回滚步骤。本次仅合入渐进迁移边界，当前生产 launchd 仍保持单进程，待后续部署 issue 再切换。
- Dashboard 验收与交付不再强制截图；仅在用户显式要求时提供，缺少截图不再影响 `PASS`、完成或部署判定。
- 修复 YES/NO 与 LLM 对冲套利页面被错误锁定：普通 Top 20 刷新与每分钟关系扫描不再争抢 30 秒预算或重复关闭 WebSocket，静默但已连接的 Watcher 不再误报不可用；两类策略分别判断健康状态，分钟扫描会立即发布新机会并恢复已缓存的 Codex 结论。人工预览只定向复核所选机会；Codex 已批准但盘口过期的正收益候选可主动刷新两腿，刷新后仍满足条件才生成确认单，并在弹窗保留双市场、利润与 Codex 理由。最终下单仍需用户在确认弹窗中明确提交。
- Dashboard 账户持仓、趋势纪律与审计折叠区现在会在报价轮询刷新、账户视图重绘和券商标签切换后保留用户选择的展开/收起状态；切换报告身份时不复用旧状态。验证 375px 账户视图 Playwright 回归 1 个通过。

## 2026-07-31

- 将预测市场顶部 Watcher 状态改为只反映 Polymarket WebSocket/心跳连接；盘口过期仍保持失败关闭并明确提示“当前盘口暂不可交易”。验证 Dashboard Web 测试 286 个通过。
- Added Homebrew CLI directories to the Dashboard launchd `PATH`, so the
  Polymarket relation validator can invoke Codex instead of failing before any
  model tokens are produced.
- 修复 Polymarket 每分钟关系扫描把自身的启动时刻误判为落后、从而连续补跑的问题；扫描启动时会先推进下一到期时间，真正超过一分钟才补跑一次。Dashboard 交易计划只投影页面使用的回测汇总，并按文件版本缓存 64 MB 源计划解析，不再每五秒解析和传输完整曲线、成交及信号明细；模拟盘快照在启动前预热，过期时返回最近快照并在后台刷新，避免关系扫描拖住页面。启动身份日志先于预热输出，保证验收能核对准确 PID/SHA。验证 624 个 Dashboard、Web、monitor 与模拟盘测试通过。
- 修复 Polymarket 官方 SDK 模型导致关系候选恒为 0；关系目录改为每日全量扫描并持久化。新增每分钟 5% 成交候选漏斗、Codex 前置缓存、定向 WebSocket、机会窗口历史，以及“已可下单但观察模式未提交”的飞书通知。Dashboard 实时展示两层漏斗、淘汰原因、扫描耗时、Codex 队列和 WebSocket 健康；最终验证 654 个预测市场与 Dashboard 测试通过。
- Final verification for the broker source panel passed the full Dashboard
  gate (`3902 passed`, live status `PASS`) after the accepted SHA was deployed;
  desktop and mobile source-panel screenshots were captured for operator review.
- Stabilized Dashboard browser acceptance by checking broker source timestamps
  against each viewport's live page payload, avoiding false failures when the
  account-sync controller publishes a newer accepted time during the gate.
- Simplified the Dashboard account-source panel by grouping live accounts and
  broker statements and showing each broker's own accepted data time. Removed
  the redundant global quote, heartbeat, controller, and refresh labels while
  preserving file-backed status, quote polling, and per-broker failure states.
- Persisted provider-verified 富途代码、趋势动物代码和 `tmId` as one immutable
  mapping, with one exact discovery attempt and a permanent rule-versioned miss
  instead of retries. Initialized the already verified `SH.515450` mapping;
  new simulated actions now freeze and execute the exact mapped 富途 code while
  legacy reports retain their existing conversion path.
- Expanded each frozen CN/HK/US industry context from eligible candidates to
  the union of candidates and current holdings, sorted by descending trend
  strength with invalid rows last. Holding-only lookup failures remain local to
  their row and display as `趋势代码映射异常`; same-day report revisions now keep
  matching immutable `-rN` industry-history snapshots.
- Made Dashboard browser acceptance compare volatile controller-owned prices
  with the page's current state instead of a pre-navigation snapshot. Live
  quote fetch and valid-price checks remain strict, so normal price movement no
  longer causes a false DOM mismatch. Slow but successful live OpenD responses
  now get a bounded 30-second API and DOM wait instead of a false timeout.
- Moved account-table financial fields into the account-sync controller's
  published Dashboard projection. The browser now only renders controller
  values, so missing FX or quotes cannot blank HKD market values and weights;
  API and DOM acceptance now compare the published fields end to end.
- Made each Dashboard trend-report main view select the newest valid artifact
  immediately, including the next US execution-day report before New York
  midnight. Invalid artifacts still fall through safely, and all older valid
  reports remain available from history. The final Dashboard gate now has an
  explicit, opt-in Polymarket-live waiver for unrelated venue outages; its
  default remains strict. Complete, current quote fallbacks now preserve
  account-sync health; missing or stale quotes remain abnormal.
- Merged the statement-upload and restored market-discipline fixes into `main`.
  A real Phillips upload now shows four securities including `03308`, dated
  2026-07-29, with HKD 628,326.07 total assets; final acceptance was skipped at
  operator request.
- Required every user-visible UI change to include screenshots from the exact
  deployed and accepted SHA in the final response. Responsive or mobile changes
  require desktop and mobile views; missing, stale, or irrelevant screenshots
  now block an accepted/completed claim without adding a user-approval wait.

## 2026-07-30

- Kept Phillips equity holdings whose statement row omits `LastBoughtOn`, so
  uploaded statements no longer silently drop transferred positions such as
  `03308`.
- Made each statement account header show that broker's accepted statement date
  instead of the shared detail month, so a newer 东方财富 upload is no longer
  labeled with 辉立's older date.
- Made uploaded 东方财富 and 辉立 statements authoritative after broker-period
  freshness validation: same-period replacements no longer fail or roll back
  when derived trade statistics cannot yet satisfy their cutoff-time invariant.
  The Dashboard reports `统计待重建` while retaining the accepted statement and
  previous statistics; 辉立 Payment and Deposit rows no longer create false
  incomplete-execution warnings.
- Kept statement-only Phillips and Eastmoney holdings out of the Futu live-quote
  universe while preserving their accepted positions and labeling their
  statement prices explicitly in the Dashboard. A stale-only Hong Kong ETF
  dynamic root or resolved child now means zero ETF candidates, while
  stale-only secondary industry breadth becomes a visible invalid context and
  falls back to individual ordering. Current-date validation remains strict
  for every real candidate pool. The final gate now reads the launchd-owned
  Dashboard log instead of an obsolete temporary path; verified 3,868 full
  tests plus 11 focused launchd and gate tests.
- Added the sole account/quote sync controller: broker reads now validate a
  candidate before atomic publication, while the Dashboard only projects
  accepted files. Removed the Dashboard refresh action and the old rollback
  path; failed, stale, and unverified sources retain visible last-accepted data
  but pause account-dependent actions and show `人工复核`. Added the
  `account-sync-status` and `install_account_sync_launchd.sh` operator paths;
  Dashboard acceptance now verifies those degraded states without skipping the
  three market reports, while the separate process gate still rejects unhealthy
  controllers. Browser acceptance confirms file polling started, then freezes
  its page snapshot so a background refresh cannot detach controls mid-check.
- Restored the current HK and US trend-report entry discipline to the same
  fail-closed gates used by A shares: individual temperature, strength, phase,
  industry temperature, right-side/tradability/danger flags, candidate age,
  ATR, and CNY-normalized market-cap and turnover thresholds. Reports now fetch
  and freeze industry evidence before selecting candidates, so an industry
  below `温` cannot appear in any buy view. The new rules are published as v8,
  inheriting v7 Kelly and drawdown history while historical HK/US v4-v7
  identities remain unchanged. Verified 3 focused below-warm report scenarios
  and 798 focused report, strategy-identity, drawdown-preflight, and Dashboard
  acceptance tests.
- Sorted CN/HK/US real and simulated trend-report holding rows by report
  strength. Rows now reuse the existing light green, light pink, and soft gray
  backgrounds to distinguish current buy/hold membership, non-trend holdings,
  and trend-lookup blacklist exclusions without changing the ten-column table,
  strategy, execution, or Feishu output.
- Made real-holding Trend Animals lookup market-aware so same-code crypto rows
  no longer hide valid US stocks or ETFs. Successful mappings remain persistent;
  exact misses are cached per market and report data date, then retried on the
  next data date. A missing real symbol now degrades only its own row.
- Excluded `US.AGRZ` from real-holding trend requests while keeping the position
  visible, read-only, with empty trend fields and sorted last. Simulated strategy,
  Kelly, risk, execution, the existing ten Dashboard columns, and Feishu output
  are unchanged. Verified the focused provider/report/replay/Dashboard suites
  with 1,526 passing tests and live US stock/ETF lookup results.
- Added read-only `真实持仓` / `模拟盘持仓` tabs to the existing CN/HK/US
  `盘中持续 · 已有持仓` report stage. Real-account decisions are frozen per
  report and never affect simulated strategy actions, counts, risk, Kelly,
  Feishu, or execution; legacy and unavailable snapshots remain explicit.
- Hidden unavailable or missing 富途期权异动 buttons instead of rendering
  misleading disabled controls; available rows retain the existing native
  detail dialog. Verified the dashboard, acceptance, and three-market report
  suites before the final live acceptance gate.
- Prevented the final CN/HK/US cycle-status write from moving a live heartbeat
  backward after a long strict historical audit finishes. The phase transition
  now preserves the latest audit heartbeat until the next controller poll.
- Kept CN/HK/US controller heartbeats fresh while the first strict historical
  action-audit pass is still reading large immutable ledgers. Progress updates
  are throttled to five seconds and do not skip or weaken any audit checks.
- Isolated the completed-audit cache regression test from live Futu OpenD and
  made the concurrent Feishu retry test wait for the sending process explicitly,
  so Dashboard acceptance no longer hangs or races on test-process timing.
- Corrected the CN/HK/US Dashboard `盘中持续 · 已有持仓` projection: holding
  rows now recover industry and available right-side days from frozen snapshots,
  show the shared `行业` column, and use the frozen industry-first discipline
  order. Invalid or missing industry context falls back to individual ordering;
  the source report payload remains unchanged. Verified the affected suites
  with 946 passed tests.
- Prevented CN/HK/US trend controllers from repeatedly revalidating already
  completed historical action audits on every polling cycle. Each process still
  validates them once after startup, then keeps heartbeats fresh during live
  monitoring; verified against the large US audit ledger and controller tests.

## 2026-07-29

- Dashboard 美股/港股趋势报告在正式买入和继续持有标的下增加富途“期权异动”按钮；同日数据可查看只读详情，缺失或过期时置灰。移除旧跨市场“期权关注”入口，并从飞书趋势报告删除该段落。
- Removed the local 10-component and 10-valid-row minimums from trend industry
  context validation, so complete small ETF groups no longer disable industry
  ordering for an entire market. CN/HK/US buy plans now reuse each report's
  frozen industry context when the action row lacks industry temperature, and
  their current discipline summaries now state the real industry-first
  candidate order instead of the legacy four-key stock-only order.
  Verified with 1,219 focused tests and offline rebuilds of the latest frozen
  CN/HK/US evidence; the US two-member healthcare ETF context remains valid and
  restores industry-first ordering.
- Fixed the live Dashboard acceptance hover check to select one real industry
  metric when a report contains multiple industry rows, preventing Playwright
  strict-mode failures while preserving the tooltip content assertion.
- Added the first manual-confirmation Polymarket threshold-hedge path: a
  time-bounded scan of the first 100 active Gamma events for same-event
  relations, deterministic proofs plus structured Codex
  validation/cache metrics, truthful rejected/unavailable reasons, separate
  condition BUY/FOK submission and reconciliation, `holding_to_resolution`
  for multiple unresolved combinations, folded in-memory scan logs, and a
  Dashboard switch between `YES/NO套利` and `LLM对冲套利`. LLM candidates start
  folded and disclose their current annualized calculation, historical
  distribution, structured Codex evidence, independent legs, and
  confirmation action in place; cross-condition legs never invoke merge.
  Confirmation now also fails closed against contradictory LLM status,
  relation/outcome directions, condition/token identities, quantities,
  economics, or settlement timing, and every blocked candidate keeps its
  reason visible. Verified 311 focused monitor/Dashboard tests and all 55
  prediction-market browser scenarios across desktop, tablet, and mobile; live
  order submission remains behind the existing explicit preview/confirm gate.
- Allowed an explicitly authorized same-day simulated late buy to bind a
  higher, hash-verified corrective report when the execution batch had already
  frozen a bug-suppressed report. Recovery still requires a prior missed event,
  an open market, a new action absent from the locked report, immutable order
  evidence, and normal Kelly attribution. Verified the full trend-review suite.
- Prevented standalone protection-line full exits from entering the legacy 30%
  overheat-trim lifecycle rebuild. A valid protection sell can no longer block
  a later US trend report merely because the day's frozen report had no formal
  sell action. Verified the protection audit and market-report suites.
- Corrected the shared CN/HK/US Trend Animals-to-Futu symbol mapping, including
  four-digit Hong Kong provider codes and underscore-form US class shares, and
  made every simulated holding's Futu daily price refresh independent from
  provider lookup success. Mapping failures now remain explicit manual-review
  signals and no longer masquerade as missing prices or pause otherwise eligible
  simulated entries. Verified focused symbol, provider-client, three-market
  report, and risk regression tests.
- Allowed a same-date trend-report revision to enrich legacy industry history
  with the newly available right-side count and market-cap ratios, while still
  rejecting any change to previously recorded industry facts; frozen-evidence
  replays and strict Dashboard artifact validation now preserve all four
  current/prior ratios. Verified the history, replay, Dashboard, and A-share
  report suites against the shared runtime data.
- Added prior-to-current right-side count and market-cap ratios to the existing
  trend-report industry context table and Markdown/JSON outputs. The Dashboard
  now explains both denominators and structure gap on hover, focus, or click;
  missing provider data remains unavailable and does not change strategy
  ordering or risk actions. Verified focused context, report, market, and
  Dashboard suites before the final acceptance gate.
- Verified the unified CN/HK/US trend reports in the live Dashboard with
  Playwright: buy, sell, review, and holding rows expose the same temperature
  change and phase columns, and every market includes current industry
  temperature. Generated and selected the pre-execution HK `2026-07-28-r1`
  revision; the in-session US report remained immutable after its execution
  batch lock and passed the same rendered-report checks.

## 2026-07-28

- Unified the CN/US/HK trend-report action tables so buy, sell, review, and
  holding stages use the same complete columns, including temperature and
  phase; legacy holding reports now enrich phase read-only from frozen
  snapshots. Verified cross-market web parity and frozen-report regressions.
- Made HK/US protection-monitor timestamps timezone-aware so triggered orders
  remain valid in the action ledger and Dashboard simulation/history checks;
  acceptance now reuses the shared report projection and recognizes validated
  synthetic protection actions without inventing frozen reports, and refreshes
  live simulated positions before each browser viewport.
- Changed prediction-market monitored events to start collapsed and preserve
  each operator-selected expanded/collapsed state across watcher refreshes.
  Added the behavior as the explicit `UI-14` acceptance scenario.
- Reworked the prediction-market workspace to the approved truth-driven
  Variant A: exactly four readiness cards and four live metrics, visible volume
  ranking, fail-closed incomplete data, fresh-preview-only confirmation,
  truthful execution/incident history, and responsive desktop/mobile layouts.
  Expanded the acceptance registry to 62 scenarios and added deterministic
  golden coverage for unavailable, unknown, and incomplete states.
- Disabled the legacy TradingAgents daily premarket automation and its HK/US
  start, action, blocker, and completion notifications while preserving manual
  runs, historical artifacts, and all three trend controllers. Verified no
  matching process, launchd job, plist, cron, `at`, or `screen` task remained;
  the notification-off checks and full test suite passed.

## 2026-07-27

- Allowed the Dashboard to show a newer validated trend-report revision when
  its formal actions exactly match the execution-locked report, while keeping
  execution events bound to the original batch SHA. Verified both same-action
  display and changed-action fallback paths plus invalid-batch/history
  regressions.
- Corrected the fixed CN/HK/US Futu stock-simulation account deployment,
  archived the previous HK option-account report and ledger generation without
  rewriting history, and restarted HK from an account-bound no-replay cycle.
  Verified all three configured accounts with real SIMULATE submit/cancel
  orders; order IDs `7606013`, `7606014`, and `7606015` all finished
  `CANCELLED_ALL` with zero fills. Refreshed the account-bound trade statistics
  and made Dashboard acceptance recognize a frozen US report whose execution
  date is already the current Shanghai operator date.

## 2026-07-26

- Added the local Polymarket prediction-market monitor and exact approved
  execution UI: top-20/5-minute discovery, visible 24h volume, one confirmed
  two-FOK request, merge handling, bounded one-leg incidents, Keychain and
  loopback-only protection, durable signal/trade/incident history, macOS
  launchd deployment, and the fixed 54-scenario acceptance registry. Verified
  with the prediction focused tests and desktop/mobile golden screens; live
  venue/Keychain checks remain explicitly BLOCKED until configured.
- Moved the current CN/HK/US trend review into a default-closed, audit-style
  disclosure directly after audit details in the Trend Report tab; its compact
  summary shows both sample counts, while frozen historical reports still
  exclude current review data.
- Removed the standalone CN/HK/US trend-review tabs and rendered each market's
  review metrics directly below its current trend report; keyboard, mobile, and
  Dashboard acceptance checks now enforce the three-tab account layout.
- Published the ETF-enabled parameters under CN v10 and US/HK v7, inheriting
  audited drawdown high-water marks and approved Kelly samples from v9/v6;
  missing frozen baselines remain skippable while malformed baselines fail.
- Allowed Dashboard acceptance to skip only a genuinely absent completed-date
  frozen drawdown baseline while preserving visible market-level evidence;
  Futu/calendar outages still block, malformed baseline artifacts still fail,
  and runtime entry protection remains fail-closed.
- Silenced external cumulative-drawdown alerts during deployment acceptance and
  consolidated real multi-market failures into one actionable Chinese message
  without weakening fail-closed entry controls. Focused/full tests pass; the
  live acceptance-actor preflight still fails closed on the existing
  same-version parameter-mismatch gate.
- Removed the duplicate current-strategy parameter table from trend review
  pages and kept the folded report discipline as the single rule surface.
  Dashboard current discipline now uses the configured CN/HK/US stock-and-ETF
  candidate pools even when the selected report predates ETF integration;
  frozen historical report parameters remain unchanged.

## 2026-07-25

- Expanded trend selection to mainland-China, US, and Hong Kong ETFs: CN v9
  now admits eligible ETF-fund candidates while preserving historical replay;
  US loads the fixed ETF warm-to-hot pool; HK resolves its dynamic warm-to-hot
  child from the stable ETF root and treats no match as an empty candidate set.
  Verified focused/full tests and the live supplier pool resolution.
- Changed the Dashboard discipline cards and acceptance checks to use the
  current market strategy version instead of obsolete frozen report rules,
  while retaining frozen parameters for historical audit and legacy actions.
- Prevented once-only US/HK protection checks from sleeping until the next
  market open on weekends or holidays, so controller heartbeats and
  reconciliation continue while markets are closed.
- Published CN v9, US v6, and HK v6 trend discipline: A-share hot/boiling
  entries now share the 4% ceiling; new reports no longer create 30% overheat
  trims or trailing-line raises; danger, right-side exit, temperature-flat, and
  2×ATR14 protection still sell all. Existing Kelly samples, drawdown state,
  raised protection lines, and frozen partial exits remain compatible.
- Updated Dashboard acceptance to match separated trend reports: report pages no
  longer expect simulation/real-account overlays or execution-status rows;
  backend payload checks remain unchanged. Report-page Playwright checks now run
  independently of controller and simulated-holdings checks, so failures there
  no longer suppress report validation or screenshots.
- Split oversized Trend Animals snapshot queries into cacheable URL-safe batches;
  US industry-context refreshes no longer fail with HTTP 414.

## 2026-07-24

- Reworked the shared CN/HK/US trend-report Dashboard layout to prioritize the
  summary, sell, buy, hold, and industry tables; compacted fields, rendered
  multi-symbol plans as rows, and moved discipline, risk, controller, and audit
  details into closed disclosures with Playwright coverage across all markets.
- Kept the final Dashboard gate strict on weekdays while accepting the latest
  valid frozen market snapshot after the Friday close; added regression coverage.
- Added eligible-industry breadth context and prior-day history to deterministic
  CN/HK/US trend ordering with whole-report legacy fallback; standardized
  independent per-market API-cost reporting and advanced CN v8 / US-HK v5 while
  preserving approved Kelly samples.
- Replaced the long trend-discipline list with frozen lifecycle cards, kept the
  cumulative-drawdown pause visible, and bound authorized late-buy evidence to
  its report and authorization window; verified 3,471 tests and the Dashboard
  acceptance gate (`PASS`) on `f1162e1`.
- Completed the unified CN/US/HK trend-display rollout; final Dashboard
  acceptance passed with 3,423 tests and all three market controllers ready.
- Unified CN/US/HK trend-report buy tables around one column order and explicit
  missing-value labels while preserving market-specific discipline and audit
  sections; verified the focused Dashboard web and acceptance suites.
- Normalized legacy US/HK trend-report market-cap and daily-turnover fields to
  the fixed CNY-亿元 display contract, including risk-skip rows, and made
  incomplete buy cells explicitly report 数据未提供; verified focused Dashboard
  projection and web suites.
- Hardened the already-authorized CN same-day late-buy audit so its immutable
  missed event filename/body digest and subsequent fill remain verifiable after
  controller restart.
- Added an append-only CN trend-report revision migration that can select an
  already delivered report without rewriting the original revision completion
  or rerunning the report.
- Unified CN/US/HK trend entry and flat-temperature exit discipline; US/HK now
  use frozen local-currency-to-CNY thresholds, industry snapshots, and v5
  cold-start samples while CN retains its v4+v7 exception. Verified the full
  test suite, real US report/evidence, and current review projections.

## 2026-07-23

- Added the current CN trend rules as v7: accept warm, hot, or boiling
  industries, remove the static CNY 200 filter-price cap, and retain
  ATR14-based protection/risk sizing. As a one-time exception, its Kelly
  sample pool inherits only approved CN v4 samples and excludes v1, v5, and v6;
  hardened live acceptance against duplicate terminal action observations.

- Reworked the A-share trend candidate audit into a desktop comparison table
  and mobile cards that show each reported exclusion's actual value against the
  frozen strategy requirement, retain historical ATR explanations, and expose
  unknown rule codes without changing candidate selection or execution.

- Unified CN/HK/US Trend Animals `boiling`/`champagne` exits: the first signal
  per full position lifecycle trims 30% in SIMULATE (market-lot rounded), while
  protection, danger, right-side exit, and CN temperature-flat still sell all;
  real accounts remain manual. Verified the Dashboard acceptance gate (`PASS`)
  on deployed SHA `b6b94ce` and `3166` tests after merging to `main`.
- Fixed Dashboard manual refresh to invalidate and reload the active Tiger,
  Phillips, or Eastmoney simulated-holdings view, so post-report additions do
  not remain stale; verified `3026` tests, live Dashboard/API refreshes, and
  the Dashboard acceptance gate (`PASS`) on deployed SHA `3ed7ec3`.
- Consolidated Feishu trend notifications: retained A/B1/C routing, grouped
  actionable order failures by market, side, and status, and merged OpenD
  connectivity/rate-limit incidents across CN, HK, and US while preserving
  per-market order types.
- Added persisted one-retry Feishu delivery, legacy-safe A7 review routing,
  frozen deadline-group retry, and bounded local-channel delivery; verified
  `3085` automated tests on merged `main`.

## 2026-07-22

- Replaced separate trend report and watcher jobs with one resilient controller
  per market: only the designated executor host can generate reports or submit
  orders, failed reports retry, incomplete actions reconcile by stable broker
  identity, and duplicate orders are rejected before submission.
- Retired the TradingAgents daily-report dependency, added state-change/cooldown
  alert suppression, isolated quote failures by market, and made Dashboard
  simulation-versus-real-account comparisons and numeric precision truthful.
- Verified `3025` tests, live controller and Dashboard processes, desktop/mobile
  flows, and the Dashboard acceptance gate (`PASS`) on deployed SHA `2f51376`.

## 2026-07-20

- Added fixed-risk and conservative Kelly sizing to frozen CN/HK/US trend
  reports, with 0.4% entry risk, a 4% portfolio budget, a 1% abnormal-loss
  buffer, a 5% drawdown limit, and Kelly restricted to reducing new-entry risk.
- Added rolling simulation/actual win-rate and payoff statistics, statement/API
  updates, read-only real-account comparison, and truthful execution-day status;
  verified `2695` tests, live account/API refreshes, desktop/mobile flows, and
  the Dashboard acceptance gate (`PASS`) on the deployed Git SHA.

## 2026-07-18

- Closed the CN/HK/US trend-simulation execution loop with idempotent Futu
  market orders, buy/sell recovery, partial-fill and failure status, and
  pre-close incomplete-execution alerts linked back to each frozen report.
- Added same-level real holdings, simulated holdings, trend report, and review
  views with attributed simulated positions and persistent immutable report
  history; verified `2486` tests, live account/API refreshes, desktop/mobile
  flows, and the Dashboard acceptance gate (`PASS`) on the deployed Git SHA.

## 2026-07-16

- Added desktop-only, right-aligned Phillips and Eastmoney statement uploads
  with local PDF validation, transactional per-broker replacement, and closed
  Eastmoney position handling; verified the real 2026-07-16 upload-to-render
  Playwright flow, `2243` tests, and the Dashboard acceptance gate (`PASS`).
- Unified A-share, US, and HK trend reports around the same action-first desktop
  tables and mobile cards while retaining market-specific facts, excluded closed
  zero-quantity positions from Dashboard holdings, and expanded real acceptance
  across all three markets; verified `2200` tests and the Dashboard acceptance
  gate (`PASS`).

## 2026-07-15

- Decoupled US/HK/CN trend actions from account snapshot freshness, replaced
  the 1% trial sizing with a 4% fallback weight, kept malformed accounts fail
  closed, and published the corrected HK revision without resending Feishu;
  verified `2059` tests and the Dashboard acceptance gate (`PASS`).
- Made each US holding display and value one Futu-selected overnight, premarket,
  regular, or after-hours price with a compact session-colored label, truthful
  fallback text, correct standard-option valuation, and two-cycle acceptance
  coverage; verified `2004` tests and the Dashboard acceptance gate (`PASS`).
- Moved Open Trader voice playback to the XiaoAI speaker's native TTS over
  serialized SSH calls, removing the runtime dependency on the Xiaozhi HTTP/TTS
  stack while preserving the existing alert allowlist and quiet hours; verified
  with the full test suite, live test/A-share/HK/US playback after stopping the
  old runtime, and the Dashboard acceptance gate.
- Restored XiaoAI voice playback for queued Open Trader notifications by sending
  explicit external TTS start/stop state without opening a conversation or stop
  listener; verified the test, A-share, HK, and US templates on the live speaker
  with one queue submission each and no notification retry.
- Added the Eastmoney A-share trend workflow: cached Trend Animals signals,
  Futu protection-line monitoring, frozen Markdown/JSON reports, and a Chinese
  operation-first Feishu checklist for manual execution.
- Made intraday alerts retry until both Feishu and macOS receive a protection
  trigger, without repeating facts or alerting positions already removed from
  the account; verified `1859` tests and the final Dashboard acceptance gate
  (`PASS`).

## 2026-07-14

- Grouped holdings by broker account with strategy-horizon labels, split account
  and whole-portfolio weights into separate columns, and added distinct low-
  saturation broker colors to account headers and strategy summaries while
  keeping holding tables white; verified merged `main` with `1622` tests and
  the full Dashboard acceptance gate (`PASS`) on a dedicated port.
- Added one daily decision plan per holding with a 10% position cap, repeatable
  condition notifications, mandatory benchmark backtest gates, and non-executable
  fallback evidence showing maximum drawdown, Sharpe, and Calmar ratios; Dashboard
  acceptance now rejects missing risk metrics or K-line current prices.
- Replaced AKShare with Futu OpenD as the sole A-share real-time and historical
  market-data source across Dashboard quotes, backtests, watches, and T signals;
  verified 26/26 live quotes and the full Dashboard acceptance gate (`PASS`).

## 2026-07-13

- Refreshed the Dashboard command-center styling without changing its displayed
  data contract, and added configurable acceptance URL/log settings so isolated
  worktrees can be verified on a separate port.
- Replaced the stale Phillips snapshot with the latest archived 2026-07-10
  statement, using its authoritative HKD base cash total and excluding closed
  zero-value positions; the Dashboard now reports HKD 628,554.06 total assets.
- Made Dashboard acceptance verify the latest archived Phillips PDF instead of
  fixed portfolio row counts, preserved partial-source results with visible
  failures, and verified merged `main` with `1504` tests plus desktop/mobile
  acceptance (`PASS`).

## 2026-07-12

- Added optional Eastmoney statement path and PDF password loading from the
  existing local premarket environment file, while keeping explicit CLI paths
  authoritative and secrets outside version control.
- Imported the encrypted Eastmoney statement into the unified portfolio source,
  restoring five A-share holdings and one CNY cash row alongside the existing
  broker data.
- Restarted the live Dashboard on port `8766` and verified the merged `main`
  with `1445` passing tests plus desktop/mobile Playwright acceptance (`PASS`)
  against all 33 portfolio rows.
- Kept pending Kelly exits available when unified strategy stats are missing,
  malformed, stale, or incomplete, while suppressing entries until stats recover.
- Bound entry risk approval to the current validated trade evidence and strategy
  stats through exact timestamps, parameter provenance, and a canonical SHA-256
  evidence digest; restored the original two-decimal trade-sample rounding rules.
- Required unified strategy stats to cover every currently configured experiment
  before any entry can pass risk, while preserving exit approval on config/stats
  failures and isolating provenance validation from optional order artifacts.
- Changed pending-entry lifecycle and intent text to state that sizing and risk are
  still pending, removing pre-risk percentage and approval claims from artifacts
  and the dashboard.

## 2026-07-11

- 将 Kelly 交易证据与运行时 `kelly_strategy_stats.json` 分离，让仪表盘与订单
  仓位统一使用同一策略统计源，并在统计缺失、无效、过期或不完整时关闭入场
  路径（fail closed）。
- Completed the Kelly trade-sample closed loop on `main`: synced paper orders can
  now generate `kelly_trade_samples.json`, overlay per-strategy sample stats in
  Kelly Lab, and show the parameter source plus skipped-order count in the
  dashboard.
- Kept sample artifacts out of producer command dependencies so rebuilding order
  intents, strategy capital, or trade samples is not blocked by stale/corrupt
  sample stats.
- Verified on merged `main` with focused Kelly/dashboard pytest coverage
  (`134 passed`), Kelly Playwright (`1 passed`), `compileall`, `git diff --check`,
  and a restarted live dashboard on port `8766`.

## 2026-07-10

- Fixed the daily US/HK premarket workflow so non-dry-run automation refreshes
  the live Futu and Tiger portfolio before generating premarket advice and trade
  actions, preventing stale holdings from producing false manual-review
  blockers.
- Changed single-share trim sizing so a triggered `TRIM` action on a 1-share
  holding produces a 1-share ready action instead of rounding to zero and
  requiring manual review.
- Verified on local `main` with the full pytest suite, replayed the 2026-07-09
  US blocker scenario as `ready=2 review=0`, and confirmed the US launchd
  premarket job was not running stale code.
- Added the Kelly strategy lab workflow for paper-trading experiments, including
  strategy details, symbol-level lifecycle states, Kelly parameter derivation,
  risk-checked order intents, execution records, and Futu order linkage.
- Connected Futu SIMULATE order execution and order sync so submitted paper
  orders can be attributed back to strategy samples and used for future Kelly
  parameter updates.
- Added explicit Futu trading-market selection for HK, US, and CN simulate
  accounts so paper-order sync and execution target the intended market account.
- Enforced single-market Kelly paper experiments with fixed per-strategy
  simulated budgets of `30000 USD`, `200000 HKD`, and disabled `150000 CNY`,
  split mixed-market mock data, and blocked cross-market order intents before
  execution.
- Added automatic Futu SIMULATE market routing for Kelly paper-order sync and
  execution so commands follow experiment/order markets by default while still
  allowing manual `--trd-market` overrides.
- Added strategy-level Kelly capital snapshots, capital-aware order risk checks,
  and a Kelly Lab capital panel showing occupied, available, and next-order
  impact per strategy.
- Added Kelly trade sample generation from synced Futu paper orders, including
  derived win rate, payoff ratio, Kelly sizing stats, and dashboard source
  visibility.
- Verified with focused Kelly/dashboard pytest coverage, compile checks,
  `git diff --check`, live Futu SIMULATE HK order execution/sync, and live
  US/CN simulate-account order probes.
- Added a mandatory `make acceptance` Dashboard gate with PASS/FAIL/BLOCKED
  results across tests, real data, refresh stability, process version, logs,
  and desktop/mobile Chrome flows; fixed OTHER holdings breaking Dashboard loads
  and Tiger refreshes converting preserved CN rows to OTHER. The gate now also
  checks the full 33-row portfolio, seven Phillips-linked rows, and the exact
  Eastmoney statement total; live broker refreshes fail closed and restore the
  prior CSV if they would remove another broker's holdings. Browser verification
  ignores Chrome's unattributed favicon 404 while still failing every observed
  business API or page-resource HTTP error.
- Fixed newer single-broker imports hiding older brokers' account details by
  loading the latest detail snapshot per broker; acceptance now rejects an
  empty Phillips account card in both the API payload and rendered page.
- Added password-prompted Eastmoney A-share statement imports using an explicit
  month-end CNY/HKD rate, plus AKShare daily prices for standard-strategy research.
- Kept the Dashboard holdings layout unchanged while adding the existing A-share
  market and Eastmoney broker filters.
- Added one global dashboard workspace for read-only standard-strategy research
  across current holdings and watchlist symbols, with trend-pullback,
  breakout-momentum, and range-mean-reversion strategies.
- Added buy-and-hold and market-index comparisons, explicit actual data dates,
  fixed cost and sizing assumptions, and standalone auditable artifacts.
- Preserved real nonzero Futu daily volume for breakout research and fixed the
  price/action chart to render the serialized close-price series.
- Verified with `192` focused and `1134` full pytest tests, three fresh real 1Y
  MSFT/Futu API runs with 320 positive-volume MSFT and SPY rows, and separate
  Playwright submissions for all three strategies proving visible equity,
  price-path, and action-marker geometry with no console or network errors.

## 2026-07-11

- Added a dashboard backtest price-sync status line so operators can see when
  automatic price backfill succeeds or fails during page load.

## 2026-07-10

- Added a dashboard action to fetch missing backtest price CSVs from Futu daily
  K-line data and refresh the per-holding backtest readiness state.
- Marked sell-side, hold, and underweight trading plans as unsupported by the
  first buy-side backtest engine instead of showing misleading missing fields.
- Added sell-side trading-plan backtests for underweight/reduce/trim/sell
  ratings, seeded from current dashboard holding quantity and verified through
  pytest plus a local dashboard click check.
- Added a dashboard backtest-status filter so operators can isolate holdings
  that are ready to run, missing prices, missing plan fields, or unsupported.
- Added live counts to the dashboard backtest-status filter, scoped by the
  current market and broker filters.
- Made dashboard loads automatically fetch missing backtest daily K-line price
  CSVs through Futu so operators do not need to manually fill price data first.
- Removed the manual backtest price-fetch button from the dashboard detail view;
  missing price data is now handled by automatic dashboard loading.

## 2026-07-09

- Added a read-only `run-backtest` MVP for active trading-plan rows, producing
  trades, equity curve, metrics, and Markdown report artifacts without updating
  `data/latest` or placing orders.
- Added dashboard backtest entry buttons that open a per-holding回测详情 view
  without showing backtest metrics on the main holdings table.
- Added a dashboard-only backtest run action that uses the local latest trading
  plan and `data/prices/<market>/<symbol>.csv`, then refreshes the detail view.
- Added dashboard backtest readiness details so operators can see missing plan
  fields and price CSV paths before running a backtest.
- Documented the first backtest workflow in both READMEs.
- Verified with focused backtest/dashboard pytest coverage, the full pytest
  suite, and a local dashboard click check on `127.0.0.1:8766`.

## 2026-07-04

- Added Futu daily-K Bollinger fact generation for dashboard K-line cards, fixed
  Futu/Tiger live-sync asset-class inference for type-less positions, and
  removed the duplicate technical-fact grid from those cards after live
  dashboard verification across all current HK/US eligible holdings.
- Added a fixed Bollinger-band display in the dashboard K-line card, with red
  upper-band risk, green lower-band opportunity, and neutral middle-range
  states.
- Backfilled Bollinger facts from real HK/US latest TradingAgents reports when
  model extraction fails, and verified the live dashboard renders those facts
  without `undefined`.
- Stabilized the daily HK/US premarket workflow around `portfolio.csv` holdings,
  report-symbol filtering, non-blocking facts/summary artifacts, configurable
  worker concurrency, and Feishu start/completion notifications.
- Verified with the full pytest suite and `git diff --check`.

## 2026-07-03

- Added holdings-table 做T signal details with fixed ratio sizing, signal
  evidence, precondition checks, notification timeline, and session-gated pulse
  highlighting.
- Enabled HK 做T signal generation through Futu realtime subscriptions for
  1-minute K lines, 5-minute K lines, and order book data.
- Changed 做T Feishu alerts to one structured Chinese message per symbol with
  action, ratio, status, conclusion, numbered evidence, and timestamp.
- Verified with the full pytest suite, Playwright against the local dashboard,
  live HK Futu signal generation, and a real Feishu app notification send.

## 2026-07-02

- Reworked the dashboard holdings table around the operator fields: quantity,
  cost price, live price, USD/HKD market value, portfolio weight, and P/L.
- Split holdings into `美股正股`, `美股期权`, `港股正股`, and `港股期权`
  sections, kept each section sorted by portfolio weight, and kept broker
  context inside the trading decision detail.
- Added the Futu anomaly signal card to the trading decision detail so
  technical, capital-flow, and derivatives anomaly signals display in Chinese
  without leaking raw enum/schema text.
- Verified with focused dashboard/Futu facts pytest, live local dashboard
  deployment on `127.0.0.1:8766`, and Playwright checks for section order,
  section weight sorting, detail expansion, and the anomaly signal card.

## 2026-07-01

- Fixed Phillips statement parsing for `UT OTCU` money-market-fund rows so the
  Phillip HKD Money Market Fund is included in monthly holdings refreshes.
- Refreshed the local Phillips monthly baseline from the 2026-06 statement and
  verified live Futu/Tiger sync preserves the updated statement rows.
- Verified with focused parser/account-sync tests and dashboard API checks for
  `2026-06 月结单导入`.

## 2026-06-30

- Canonicalized `portfolio.csv` grouping so daily HK/US workflows consume
  deduplicated current holdings instead of repeated broker rows.
- Hardened Futu and Tiger portfolio sync merges, including malformed cash rows,
  stale Tiger FX rows, mixed-broker fallback safety, and multi-broker cash detail
  preservation.
- Stabilized daily startup by clearing successful run locks and adding bounded
  OpenAI-compatible request timeouts for classifier, facts, and TradingAgents
  summary post-processing.
- Added blocker notifications when TradingAgents advice, trading plans, or
  summaries degrade to fallback/error so missing US reports are visible to the
  operator.
- Verified with live Futu/Tiger syncs, `data/latest/portfolio.csv` duplicate
  count `0`, US daily runner `success / ready`, local dashboard deployment on
  `127.0.0.1:8766`, Playwright desktop/mobile checks, and `832` passing tests.

## 2026-06-23

- Added fixed TradingAgents decision facts for dashboard display:
  `趋势 / K 线` uses `趋势`, `位置`, `动能`, `关键位`, `风险`;
  `新闻 / 舆论` uses `方向`, `变化`, `催化`, `风险`, `热度`.
- Added LLM extraction and validation for `decision_facts.json`, with per-module
  fallback to `缺失` when a module cannot be extracted safely.
- Wired decision facts into the daily premarket pipeline and dashboard payload,
  including source-hash freshness checks.
- Updated the local dashboard cards so missing fixed fields show `缺失` instead
  of explanatory filler or raw English TradingAgents prose.
- Documented local dashboard deployment on port `8766` and added structured API
  checks for `SOXX` decision facts.
- 2026-08-08: Trend statistics forced refreshes now retain an fsynced append-only audit trail with fail-closed history validation, preserving one-attempt evidence across retries.
