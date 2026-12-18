---
name: trend-v3-daily-report
description: Prepare or retrieve the mobile Trend V3 daily report for Trend Animals, including scheduled checks, asset-class drilldowns, and offline rendering of selected new-position candidates and direct-instrument observations from private evidence. Verified entirely free official API fallback and known-free pricing need no question; paid or unknown-cost calls require original daily-tab consent once per report day, with explicit user limits binding.
---

# Trend V3 日报

2026-12-10 源码展示契约沿用纯自动显示 `kelly-table-v7`。带手工账本的刷新使用 `kelly-table-v10`，保留独立账本核验。各大类可展开的「模拟单明细」按纪律展示已结手工回合，包含历史纪律；主表统计仅计入与日报冻结纪律一致的手工回合。`kelly-table-v9` 及更早的认证显示沿用原展示版本和核实时点。Mini 定时发布须另行核实实际运行版本。

在当前交互式会话完成私有日报。当前范围包括股票、1 倍 ETF 和期权的新仓观察，以及入选大类本身作为交易品种时的当期特殊信号观察。持仓对账和已授权平多由同版模拟盘技能负责。日报只读已核实的模拟状态与执行记录。正式发布会把同版规划交给原定时 tab，该 tab 使用同版模拟开仓技能。日报仅展示模拟盘持仓与模拟盘凯利。缺少已核实证据时，相应区块保留原占位。正式阅读文件先在本地核对，再按「读取、修订与同步」交付。禁止本技能直接交易、未经授权发布或发消息、未经授权的微信自动采集或登录自动化、委派其他 agent，以及改动调度。

先辨明入口。开发预览和验收按「验收 HTML 归属」确定输出。指定固定证据离线成稿或复验时，直接走「离线证据入口」。定时会话按主机本轮整点指令执行「小时视觉观察」和当轮出版。普通交互请求按「读取、修订与同步」处理；普通首稿、复用、修订和历史离线的截至基准统一按「适用数据日期」核对。每次日报交付以适用于请求报告日及其截至时间的可用证据成稿，交付一份保留 V1 阅读版式的现行 HTML。定时首版立即用可用证据成稿，不因缺项等待。普通读取和离线成稿不启动轮询。任何查询均受原有授权与费用保护约束。

## 验收 HTML 归属

- Main 在所属开发 tab 内为每次独立验收及修复后复验新开可见 pane，并启动全新会话。交给验收方待验版本、原始输入及验收标准。上一轮对话、结论和绕过步骤不进入新会话。
- 每个负责生成或维护验收 HTML 的 tab 或 pane 各有一份固定文件。Main 在既有任务状态中登记可辨认的唯一归属名称、已核实的 tab 和 pane 身份及完整绝对路径。开发预览和验收件通常放在 iCloud Drive 的 `trend_v3_mock/<任务名>/<归属名称>/acceptance.html`。例如，同任务可用 `accept-layout-01` 和 `accept-layout-02`，两个 pane 即使使用同一报告日和原始输入也各写各的文件。
- 首次产出前独占预留归属目录，例如用不带 `-p` 的原子 `mkdir`。已有目录归别人、归属不明或路径解析到别的归属或输出根时，不沿用。按授权范围分配新路径。以任务记录核对路径，不用全局「最新」文件。新验收 pane 另分配文件，旧 pane 关闭后仍保留其文件。同一归属重跑或更正之前先核对登记和在途写入，仍更新原路径。
- 固定证据及已冻结的正式日报均作为只读输入。正式交付沿用「读取、修订与同步」的日期和修订文件名。若已指定固定离线输出目录，它是该次唯一写入根，归属目录及临时文件也在该根内；授权路径无法安全分配时，说明具体冲突并暂停写入。
- Main 或有写权限的既有产出流程用所选版本本技能的正常入口生成或更正整份 HTML。只读验收方仅读取分配给自己的文件。开始或恢复时向 Ray 说明实际负责的 tab 或 pane 名称和已分配的完整绝对路径。交付前核对归属并从该路径读回文件，交接时也标明 tab 或 pane 名称，另起一行以纯文本给出完整绝对路径（含文件名及 `.html`），省略可点文件链接。按服务交付规则在会话说明实跑 Skill 版本及定时发布状态。内部标识、原始输入、私有证据和凭据留在私有记录，归属和版本信息不写入报告。

## 视觉取证与行情费用

每次需要采集或重做日报时，按下文版本规则核对并读取同版[趋势动物视觉下钻技能](../trend-animals-visual/SKILL.md)，作为正式日报的视觉取证入口；缺失或不符时按视觉证据缺口处理。日报只读复用、零取数重排及固定证据离线演练不打开微信或访问数据 API。以原报告截至时间核对同日或适用市场数据日；保留画面观察时刻，收盘后看到的页面不能回填早于该时刻的早报。独立重跑按本次明确的截至时间或可复用数据日期核对，保留正式日报原件。

需要新增母榜数据时，先执行同版视觉技能的「日报母榜现场入口」。区分 Codex 启动权限与 Computer Use 应用访问。核对本次授权及适用限制，再由 Computer Use 选官方微信，实际读取一个可见趋势动物页面，随后读「大类资产 → 金融资产」组的全部大类名称及原样强度，保留零值，相邻屏重叠直至组尾。微信主窗口先出现时从「窗口 / Window」选择「趋势动物Pro」。普通或手工入口遇到小程序窗口关闭，且微信已登录、没有账号警告或登录／安全验证提示时，按同版视觉技能指引运行[重开助手](../wechat-remote-recovery/scripts/open_trend_pro.swift)。返回 `login_required` 或出现登录／安全验证提示时立即停手。E17 的九月批量历史停手规则不能代替应用访问核验，也不阻止在授权范围内进行一次可见日报母榜读取。遵守适用于本次定时操作的实际限制。普通交互入口遇到账号警告或登录／安全验证提示时停止相关操作，由 Ray 处理。定时恢复按「小时视觉观察」第 6 步执行。禁止批量读取历史、读取内部缓存、拦截通信或规避限制。

在现有私有运行证据内记录本轮实际尝试、具体阻断步骤和错误或适用限制及其依据、观察到的行和分数、页面更新时间、实际观察时刻、适用数据日，以及完整／部分／未取得的结论。原因未确认记 `UNKNOWN`。仅启动 tab、使用 `--yolo`、工具连接、旧日志或未尝试均不能记为本轮成功。未读到卡片时明确记录「本轮已核实卡片为 0，视觉覆盖待核」。保留已核实部分及缺项，按时用可用证据成稿。

实际尝试后仍不可读或缺失，或已记录明确适用于本次的读屏禁令时，才可按下述「日报视觉补缺确认」核实范围及费用后，用官方 API 补母榜字段；已核实整笔免费无需询问。保留有效视觉行，仅请求缺项，核对返回字段口径、适用数据日及版次。视觉母榜完整时，母榜数据 API 调用为零。价目和更新状态是元数据，不能代替母榜行。不得为母榜预取价目，确需补缺时先复用本地价目证据；已知免费的在线核价可直接执行，可能收费或费用未知的核价须先取得本报告日同意。

2026-11-26 的筛选冻结在 #629 批准范围内解除。

新版正式日报使用 `selection_mode: "threshold-v1"`：先独立冻结截至时间内完整金融资产母榜，≥80 做多、≤20 做空，含边界和零分，保留全部入选大类。选池规则 `unified-strength-v1` 逐层核实大类、子池（含期权系列）和标的自身强度，做多为 80 至 100，做空为 0 至 20。做空大类中的反向 ETF 子池与产品均用做多门槛。原始观察照实保留，供覆盖核对。开平仓与凯利统计纪律仍为 `v3.3`。按同版视觉技能的「方向信号榜交叉验证」搜索温转热／凉转寒，仅查有入选大类的方向。完整搜索结果决定适用市场组合，不默认每个市场都有两种榜；同版同范围信号榜只读一次。用独立直属证据与在榜且有自身方向标签的成员取交集。部分覆盖保留已证命中与待核，双方完整且无交集才报无命中。关联榜排名路线仅供明确点名或研究，不阻塞本路径。旧报告未声明选择版本或显式 `legacy-two-seat` 时继续按原双席契约读回，不静默迁移原件。

只给交集中的原已核实直属卡补信号榜名、标签和数据日；原有其他直属卡继续按自身证据展示。搜索命中不证明归属，标签不证明严格转换或交易资格，模拟盘选中更须保留原始证据。结果复用现有方向面板、三块结构与模板，不截短入选大类、不另加导航或 section。信号字段和双强度逐项核实，缺项按既有规则遮蔽。11/25 20:00 的节气榜观察不回填早报，也不能证明新方向榜成员；新增榜和直达路径未现场核实时明确待核。

### 成分页强度与分组阅读交接

定时或手工需要新增数据时，同一个日报会话在候选和信号发现期间执行同版视觉技能的「当前大类成分页强度」。读一行就保留其正式证据、页内分数和全页顺序。原行资料进入本版私有 `reader-projection.json` 的 `signal_search.component_pages`；该数组提供逐只强度核验和排序的原件，现有 `memberships`、信号榜及选股链路继续使用各自的原证据。

- 每份成分页取证记录含预期 `group`、本次母榜 `version`、实际带时区的 `observed_at`、组首证据 `source`、`state: "verified"`，以及 `component_page: {kind: "class_components", group, direction, report_date, version, column}`。内层记录的是实见页的所属大类、日报方向 `long`／`short`、本报告日、该成分页自己的版次和实际强度列名。
- `members` 中同一行保留 `code`、`instrument_id`、`market`、`instrument_type`、适用的 `data_date`、`state`、显式 `removed`、`class_page_strength`、`class_page_position`、`class_page_version` 和 `class_page_source`（实际行画面引用）。身份含币种且可核实的，和对应卡使用同一币种。强度原样写为 0 到 100 的数值或保留显示精度的数值文本；位置按全页次序从 1 起。私有引用指向该日证据根内可定位的现场记录。缺值只保留实际证据，既不补造原值也不借用别榜。

完成本版投影后，在正常成稿内执行同版命令。输出只留本版私有目录，有缺项也照常执行。

```sh
python3 "$skill_dir/collection.py" component-observations "$verified_json" \
  --state "$revision_evidence/component-observations.json"
```

程序逐条对照本报告日、截至时间、方向、大类、卡片身份及适用市场日，产生 `private-visual-observations/v1`，相同行重叠去重、冲突或无证明不输出已核实值。记录的 `source` 是标的行现场引用，`class_page_source` 是所核对页首引用。母榜、事件和开仓资格继续由原流程核对。

已经配置分组阅读时，在原报告通过既有认证后直接调用所选已核实配置的阅读辅助程序，沿用授权和既有参数，并附 `--visual "$revision_evidence/component-observations.json"`。保留已有其他适用的私有证据参数。该辅助程序继续用原规则按已核实成分页分数排序，多头从高到低、空头从低到高，同分按已核实源页位置。缺证继续按该阅读层现有待核规则处理。不要重建排序器、改动投影原字段或手工修补生成物。无配置时沿用普通日报。离线、纯复用和无需新增数据的修订不打开现场、不创建新采集证明，只读所选版本已保存的适用证据。

### 日报视觉补缺确认

当母榜、下钻成分或方向信号环节实际读屏失败、覆盖不全，或有明确适用于本次的读屏禁令，且需要改走官方 API 时，先保留已核实资料（含零值），仅补本次缺项。范围仍须符合用户原有数据限制。先用适用的本地价目证据；已核实整笔免费的官方数据及在线价目查询可直接执行，无需提问。整笔免费须确认基础费、全部请求字段及适用行费均为零，预期缓存命中不能证明免费。价格未知时，有已知免费的在线价目可直接核价；元数据身份本身不能证明免费，价目查询自身可能收费或费用未知也须先取得本报告日同意。

首次需要收费、可能收费或核价后仍费用未知的调用（含核价）时，发送前在原当日日报 tab 用普通可见消息说明当前阻断步骤、缺项、用途、所需端点、目标／范围、字段及已知估计费用；未定价写「费用未知」。只问一次：「是否同意本报告日的普通数据工作使用收费或费用未知的官方 API，包括后续母榜、成分、信号、快照、分页、补缺及同日重跑？」 Ray 对这个整日报日问题回复「可以」即可，涵盖原数据范围内该报告日的后续端点、请求清单和普通费用变化，不逐笔再问。Ray 明确附加的金额、次数或目标限制始终有效，达到限制即停；较早的限额同意不能转为无限授权，超出限制须另获明确同意。不设默认预算，不新增批准文件、服务或门禁，也不要求第二次确认。下一个报告日的新日报 tab 在首次需收费调用前重新问一次。其他 tab、其他日期、排程、助手或主机通知、模拟盘订单回复均不能代替原日报日同意，也不授权交易。原数据范围内额外免费项不用问。

拒绝或沉默只阻止受影响的收费／费用未知调用，其他符合授权范围且已核实免费的操作继续。首次有适用事实即从可用证据生成并交付完整 HTML，可在提问前或等待期间交付。问题放独立 commentary 普通消息，报告交付回复仍仅给已核验文件链接，不把问题或内部缺项说明加进 HTML。

提问和等待前释放所持锁。同日稍后在原 tab 收到同意后，按既有锁顺序重新取锁、读回已保存的适用证据和共享费用账本，只补仍缺且符合授权范围及费用条件的字段，沿现有同日修订入口成稿，不重跑整日、不新增定时轮询。继续核对响应字段口径、原截至基准、适用数据日及版次；缺证仍待核，不承诺 API 必有对应字段。母榜视觉完整则母榜 API 为零；只缺信号或成分时不能重取完整母榜。未知发送、响应或扣费仍按 `UNKNOWN` 禁止重发，既有运行锁、共享费用账本及意图记录不变。

上述需同意的条件针对收费、可能收费或费用未知的调用；已核实免费不会解除身份、数据范围、速率或停止条件。独立且明确授权的非补缺查询仍按原规则：符合入口和范围且已核实整笔免费（含全部字段、基础费和行费）时可直接执行，必要的已知免费核价亦同；可能收费或费用不明则先说明方案并取得本次明确批准。缓存命中预估不能证明免费。纯视觉、固定证据离线、只读复用和零取数重排继续不访问 API。此节优先于本技能中对“已授权采集／费用”的旧默认解释。

## 开始与费用控制

1. 用启动消息给出的 Asia/Taipei 运行日，交互请求按指定日期或当日。除离线演练外，定时、手工及修订都在同一主机使用同一个私有目录 `~/.local/share/trend-animals/reports/`。读写报告及同日证据须持该日运行锁。普通手工修订仅在用户明确要求时进行，先说明变更范围和预计新增费用。启动消息指定的定时会话按下文接管当天检查、同日修订和私有状态更新。任何入口发可能计费的请求前，都须按「运行锁与共享账本」核对跨日报日证据。
2. 从本技能入口的绝对路径定位所在 OpenTrader 检出目录，或使用启动消息明确给出的检出目录。用 `git -C` 核实根目录及指定的提交，未指定时用该检出目录的 `HEAD`。从同一个完整提交 SHA 核对本技能的 `SKILL.md`、`render_report.py`、`assets/report.html`、同目录 `collection.py`、仓库根目录的 `纪律.md` 及相对路径 `../trend-animals-visual/SKILL.md`。使用与该 SHA 字节一致的文件，记录完整 SHA 和六份文件各自的摘要及核对结果；视觉技能缺失时记录缺失，不伪造摘要。独立发布包须包含上述六份文件，保留日报技能与视觉技能的同级目录、模板子目录及纪律相对仓库根的位置，使相对链接仍可解析。不依赖启动工作目录，不混用分支或其他检出目录的文件。原有五份基础文件任一缺失、版本不符或无法确认时，仍回报缺口并停止正常成稿。仅视觉技能缺失、字节不符或版本无法确认时，不加载该文件、不从其他版本补入，不启动新的视觉取证；记录视觉证据缺口，在基础文件核验通过后继续从可用合格证据成稿，按实际缺项交付不完整报告，不以此延迟可用首版或声称视觉覆盖完整。
3. 按本机私有配置确认 API 权限、允许范围与速率。`TREND_ANIMALS_API_KEY` 从环境或明确配置的私有来源在内存读取，配置文件只解析。只向通过证书校验的 `https://www.trendtrader.cn/apiData/data/` 发送 `X-API-Key`，不随重定向转发。输出、调用参数和证据中不得留存密钥、认证请求头或账户标识。
4. 先复用本地价目证据；按「日报视觉补缺确认」，已知免费在线核价直接执行，收费或费用未知的核价先取得本报告日同意。用 `getSnapshotColumnBilling` 和当前官方价目，按调用、字段集、预计行数、折扣和缓存估算已有授权且确有必要的查询费用，按当前获准频率串行执行。费用上限仅在用户明确指定时适用。遇认证失败、限流、权限、费率、费用或额度不明时停止受影响的付费请求，保留已核实证据，缺项标 `UNKNOWN`，继续用可用证据成稿。

### 离线证据入口

- 用户指定固定证据目录离线成稿或复验时，只使用固定输入、版本核对、日期核对、筛选与成稿步骤。跳过定时和实时取数路径，不访问供应商、行情、价目、账户或调度，不为任何缺项购买数据。只在指定离线输出目录写文件，保持输入只读，跳过正式日报目录、跨日账本和报告日运行锁。验收件按「验收 HTML 归属」在指定目录内分配路径。正式日报的本地重排不属于固定证据离线入口：仍在原私有目录持报告日锁处理，零新增请求。按原报告日和截至时间核对事实，私下保存证据摘要、来源和费用；新增付费调用为零，缺失的旧费用仍标 `UNKNOWN`。重复成稿核对阅读文件的候选与事实，并在私有证据核对来源、名次和费用。
- 复验未提交候选时，可显式指定同一检出的候选日报技能、渲染器、模板、collection.py 及相对路径 `../trend-animals-visual/SKILL.md`，并记录基准完整 SHA、这五份候选文件各自的摘要及相对布局、纪律的实际提交及摘要、固定证据版本。逐份核对基准提交字节与候选字节，列明有意修订的文件及差异；未改文件须与基准一致。候选视觉技能缺失或身份不符时，同样只记视觉证据缺口，不借用其他版本，不阻止基础文件合格的离线不完整成稿；原有基础文件前提不变。候选和证据身份只记在私有验证记录。定时与手工运行仍用前述固定版本规则。

## 小时视觉观察

`hourly_visual.py` 的母榜行输入记录该大类自己的 `temperature`（冻、寒、凉、平、温、热、沸）。实见但无法读清时记录 `temperature: null`，导出和收尾时保留。母榜 `board`、`probe` 的每行及二级目录每行都记录实际可见的 `signals`，包括「龙头已死」，只有核实无标签才写 `[]`。母榜和子池做多要求强度 ≥80 且温／热／沸，做空要求强度 ≤20 且凉／寒／冻。平温行默认排除，带「龙头已死」时按原强度门槛入池。温度符合方向的综合类可在父类行情日尚未更新时提前采集成分。平温行仍可作为已核实母榜事实留存。日报和模拟盘计划用 `parent_class_entry_gap` 复核父类目标日、闪黄状态、强度、温度和标签。不符合开仓规则的当期标的保留已核实资料，`watch_eligible` 和「可开仓」不予纳入。已持仓退出沿用独立核验。

主机以 Asia/Taipei 的整点发送本轮指令。T−1 日 16:00 开 T 的原日报 tab；若漏开，在该报告日下一个合资格整点自动补建一次。16–23 时归次日报告日，00–15 时归当日报告日。已有启动保留、结果不明、同名 tab、回执或身份无法核实时，不建替代 tab。共享视觉状态无法核实时，后续小时指令停发，16:00 开场仅允许核实当前可见窗口。普通掉线或登录暂停按第 6 步处理，此后每个合资格整点至多一轮，跨夜继续。16:00 由次日报告日的原 tab 接手，先读暂停状态。每轮只观察该整点起的 60 分钟，首次取得适用于 T 的已核实事实即按正常入口出版。原 tab 被选中且空闲时，主机用带空闲检查的原生发送等候输入草稿清空。会话忙碌、运行状态或归属不确定、错过整点或发送结果未知时保留该时段记录，不补发。

收到 08:00 的冻结证据指令时，先读暂停状态。若无 `hard_stop`，运行主机给出的 `prepare-capture --frozen-only`，按下文暂存已核实的同日报告原件。持仓只核对本地已有原件及适用日历。缺项保留待核。已有核实且适用于 T 的事实时，按本节的归档与补跑规则走正常 `publish-report` 入口。本轮不打开微信、不操作登录、零 API 且不新增观察。

1. 用启动消息中固定 Python、同版 `hourly_visual.py` 及其 `--state`、`--day`、`--launch`、`--slot` 参数，先执行 `status`。无法读回则停止窗口操作。暂停时仅执行第 6 步允许的复验或登录恢复。确认本次适用权限后，按[同版视觉技能的小时入口](../trend-animals-visual/SKILL.md#日报小时观察)核对实际画面。首次取证前核对母榜及页头。只有主机通知的 `claim-refresh` 返回 `refresh_once`，且实际点击时仍未过 `slot_end`，才可点一次底栏刷新。等「更新日期」和可见行稳定。仅工具明确证明未送达时，持当前尝试令牌以 `--not-sent <token>` 退回额度。已发和未知均保持额度已用。闪黄按原等待与记录规则处理。打开、刷新、读母榜或后续采集未取得必要证据时，立即走[采集进展与限权恢复](#采集进展与限权恢复)。小时观察只读官方可见 UI，零 API、零核价、零收藏修改、零交易。已核实事实经下述正常发布入口交付。

   已有同启动完整母榜基线时，可先提交 `probe <首屏 JSON>`。首屏需记录步骤 2 的页面身份、页头时刻、灯色、行数、可见行及已有适用性证据。只有返回 `status: "unchanged"` 且 `scan_required: false` 才跳过其余母榜翻页。需要扫榜时在同一时段滚到组尾，并按步骤 2 提交 `board`。登录暂停、过时轮次和页面时刻倒退沿用既有停手规则。`held-exit-targets` 每轮仍独立按原流程核对。

2. 当轮私有 JSON 传给 `board <输入文件>`。记录 `app: "趋势动物Pro"`、`page: "大类资产"`、`group: "金融资产"`、实际 `observed_at`、原样 `page_timestamp` 及 `page_indicator`。仅在日期和时区已核实时另填带时区 `page_time_iso`，原样时刻和标准时刻须一致。分别记录 `source`、`header_count`、`tail_seen`、`tail_evidence` 及所有 `rows: [{name, market, strength, temperature, signals, row_date, indicator, source}]`。行内明确可核实的类版次写 `version`。所见绿点用 `green`，当轮确认闪黄用 `flashing_yellow`，未证实写 null。行数据日照实填；观察日、页面时刻和行数据日不互相推导。

   可先用同版 `collection.py builtin-calendars --day YYYY-MM-DD` 生成报告日的市场日历、目标日及证明。用 `--input overrides.json` 提交已有独立证明以覆盖指定市场，必要时用 `--output` 保存私有结果。也可在 `hourly_visual.py` 的 `probe` 或 `board` 使用 `--builtin-calendars`，或在输入写 `"applicability": {"builtin": true}`。显式 `targets` 和 `target_evidence` 中的条目优先，并须通过原日期校验。股市和期货的内置休市表覆盖 2026 年。无法确定交易日的市场保留待核。加密币按报告日前一日核对。

   使用独立证明时，从该市场既有已获授权、可回读的独立日历原件，或明确适用于金融资产母榜的独立数据日证明，按报告日 T 核对覆盖与归属。沿用同版 `collection.py targets` 的正常入口（输入 `date: T` 和真实 `calendars`），并按正式投影既有 `collection.targets/target_evidence` 契约，把其结果及已核实的本报告日证明绑定到母榜 JSON 的 `applicability: {targets, target_evidence}`。每份证明保留实际 `source`、`state: verified`、`report_date`、`basis_date` 及原 `kind`；股市保留真实 `sessions` 和 `covered_through`。不能凭空填写 verified 或把旧报告日证明直接改日；旧原件须对 T 的覆盖重新核实并另绑定，不改原件。若有证明观察时刻，保留带时区 `observed_at`，不可晚于本轮观察。

   每行 `market` 来自该父类本身的已核实市场归属，名称与证明的市场键一致；不得用子项市场或新行情代替父类证明。只有有独立母榜日证明时才使用 `BOARD`，不把它当作缺失市场的默认值。程序复用正式日期校验：已知单一市场时，行日期必须精确等于该市场实证目标；股指期权、老登资产代表等综合类没有单一市场时填 `market: null`，要进入 `publishable_classes`，行日期须命中至少一个原报告日已核实的目标，且不晚于页面日期。股市从已覆盖的交易日历取最近适用收盘日，不能把所有市场固定写成 T−1。缺证明、错报告日、覆盖不足或未知归属只屏蔽相关类的出版与下钻。实际行日期过早时，只有符合下面条件的综合类仍可下钻。旧版纯观察 JSON 仍可读回原始状态和类列表，但无此证明不返回任何可执行 `candidates/publishable_classes`。夜间不为补证明新增 API 或费用。
3. 只下钻程序返回的 `candidates`。同一母榜行分数 ≥80 做多、≤20 做空，含 80、20 和零分。先核实页面时刻前移、同版仍待核或完整同页母榜新增类。绿点只表示刚更新，无点的已安定行照常核实；只有行闪黄时等待其更新完成。页头闪黄时继续核实完整同页母榜中新增的已安定类。首次没有可比时刻时先建立基准。同版已核实的完整类不重读。读屏残缺、日期未知或数据日晚于观察日时保持待核。`class_decisions` 逐类记录行数据日、版次、更新状态、方向、是否入选及理由。用 `candidate_reasons` 核对入选理由，实际下钻名单以 `candidates` 为准。

   综合类 `market: null` 的真实行情日早于至少一个已核实市场目标时，达到强度阈值、温度符合方向且有本轮更新信号即可下钻。更新信号包括当日绿点、推进后的明确类版次变化，或同页已证实的行状态、日期、版次变化，以及温度恢复至合格方向或平温行出现「龙头已死」。相对排名自行漂移、行闪黄和跨午夜旧页均不构成更新信号。已是绿点的滞后行若日期、版次、强度、温度与信号均相同，单独刷新母榜时刻不触发重读。真实父类行情日照实保留，仍按步骤 5 核定刊用。
4. 逐一对每个候选提交 `members <输入文件>`。核实是同版的该类成分页，记 `page: "class_components"`、`group`、当前画面的 `source`、实际 `observed_at`、成分页自身的 `page_timestamp` 与可核实时的 `page_time_iso`，有独立类版次时填实际 `class_version`。成分页时间可以早于母榜时间。它须落在适用行情日或之后，且不晚于实际观察。亚洲日间市场按适用日的收盘时刻核验，国债期货以 15:15 为准，股指期货以 15:00 为准。综合类在报告日前一日且当日是最早适用日期时，从 15:00 起核验。美股、加密币等没有固定收盘门槛的单市场类，成分页时间还须严格晚于已观察到的陈旧母榜时刻。综合类成分有已核实市场目标时，按该市场核验成员行情日。行情日晚于成分页日期或页面早于该成员的适用收盘时刻时，该行保持待核。记实际 `member_count`、`tail_seen`、`tail_evidence`，逐行填 `instrument_id`、`market`、`instrument_type`、实际 `data_date`、`temperature`、`strength`、完整 `signals` 和可核实的 `removed` 布尔值、该行 `source`。只有确认无信号才写空数组。成分实际日期与已核实的适用日不符时，列为 `stale_members`（`stale_date`、`applicable: false`）。时区或夜盘所致的日期差异按实际证明核验。只在前后范围都完整或有独立逐行明确标记时判新增／移出。没有可比旧值时只确认当前值。

   市场日历明确为未知时，成员列为 `missing_date_proof_members`（`missing_date_proof`、`applicable: false`）。综合类已完成更新、且成员所属市场无日历映射时，允许用成员详情日与父类行日期的精确匹配确认该成员，并标记 `date_verified_by: "parent_row_date_unmapped_calendar"` 与 `calendar_proof: "missing_calendar_mapping"`。日期较旧的成员列为 `stale_date`，领先父类且未超过观察日或页面日期的成员列为 `date_conflict`。滞后综合类的未映射成员、以及成分页已达适用门槛但未提供详情日的未映射非命中行，列为 `missing_date_proof_members`。缺证明和日期不符的行均计入已核对的可见行数，从当期 `members` 和 `changes` 排除，且不推断为移出。

   港股现金证券成分页按适用交易日的收市竞价时段核验。台北时间半日市最早 12:10，完整交易日最早 16:10。已核实日历的 `session_closes` 可指定实际收盘时间，`half_days` 可指定半日市事实。实时核验和离线复用使用同一已验证日历。香港期货沿用其独立时间核验。

   母榜和成分页都要核实组首来源及组尾（`tail_seen: true` 和 `tail_evidence`），逐行查重。可见行数与页头相符时照实填。若页头仍计入已移出而未显示的行，用 `removed_count` 及 `removed_evidence`（或 `reconciliation_evidence`）证明差额。若另有读到组尾并对清全部可见行的证据，用 `tail_reconciled: true` 及 `reconciliation_evidence`，至少读到一行。缺证保持部分覆盖。

   **1A 面包屑上跳**。若任一入选母榜行打开的是单品种代表页，且完整金融资产母榜未单列其面包屑父级，点击父级进入目录。若母榜已单列该父级，例如商品期货，则黄金、原油等代表行只查自身合约。BTC 路径为「金融资产 > 加密币 > BTC」，点击带下划线的「加密币」后提交 `page: "class_components"`、`group: "BTC"`、`directory_group: "加密币"`、`breadcrumb: "金融资产 > 加密币"`。右上角显示「全部展开 ⌄」时先展开。

   展开后若各组直接列具体标的，提交 `subpool_directory: false`。使用 `member_count` 或已核实的 `non_instrument_count` 和 `non_instrument_evidence` 对清「关联品种」等导航行。填写 `section_groups` 时须逐行记录 `section_group`，并对清各组行数。有已核实父类方向时，逐一打开命中「温转热」或「凉转寒」的未移出标的详情，记录真实 `data_date` 和 `detail_source`。已到适用收盘门槛的页面允许非命中标的填 `data_date: null`。程序记录 `date_verified_by: "page_close_floor"`。连续加密市场须有已核实的行情日，门槛为台北次日 00:00。期权系列和需要继续下钻的行须保留逐行行情日。

   大类首层是行业、ETF 分类、期货系列或加密币分组目录时，`page` 仍为 `"class_components"`，把目录逐行写入 `members` 数组。`rows` 仅用于母榜。子池目录提交 `subpool_directory: true`，目录的 `instrument_type` 取 `industry`、`etf_group`、`futures_series`、`crypto_group`（`SUBPOOL_TYPES`），每行有唯一 `name`、`market`、明确的 `removed` 布尔值和 `source`。每行查清标签，确认无标签才填 `signals: []`。未移出行还填 `temperature` 和 `strength`。`instrument_id` 无独立值时可省略，由程序用 `name`；无逐行 `data_date` 可省略，由成分页按该市场收盘门槛核实。多组目录填完整 `section_groups: [{name, count}]`，每行填写对应的 `section_group`；未见页头总数时可由各组行数合计。页头包含的「榜」等导航行填 `non_instrument_count` 和 `non_instrument_evidence`，与可见成员、已证明的未显示移出行共同对清总数。明确核实的反向或杠杆分类可填写布尔值 `inverse_proxy` 或 `leveraged`。

   做多父类只下钻 ≥80 且温／热／沸的子池，做空父类只下钻 ≤20 且凉／寒／冻的子池。做空父类下的 `inverse_proxy: true` ETF 分类用 ≥80 且温／热／沸的镜像门槛，子池目标信号为「温转热」。三个门槛均允许平温带「龙头已死」的子池按对应强度入池。按返回的 `pending_subpools` 逐页提交 `members`，填写 `page: "subpool_components"`、父类 `group`、`subpool`、按子页实际核对的 `subpool_identity: [market, instrument_type, instrument_id]`、页面来源、时刻和类版次。每页在 `members` 中列明所有叶子行并对清组尾与总数。命中 `pending_subpool_specs` 中 `target_signal` 的未移出行必须从详情页取得真实 `data_date` 和 `detail_source`。其余行仅在成分页有适用市场收盘门槛（如 HK、CN、CFFEX、SHFE）且已达到该门槛时可省略 `data_date` 或填 `null`。美股和加密币等无固定收盘门槛的市场须逐行填写实际 `data_date`。BTC／加密币池中合格的 ONDO、SOXL、NVDA 等标的作为直属加密合约纳入正式观察仓名单，执行适用的合约模拟盘规则。证券账户的杠杆 ETF 观察限制适用于证券。旧日期的命中只计覆盖。当期全部合格子池查全后才结束该类，合格目录为空则可直接结束。重复确认同一目录时继续剩余子池，目录或适用范围变化时重新核对。

   `collection.py export-visual-evidence` 在私有证据中保留 `subpool_observations`，并在相应 `classes` 条目提供 `subpool_coverage`。用 `required_subpools`、`completed_subpools`、`pending_subpools` 核对进度。`direct_hits` 和 `inverse_proxy_hits` 分别记录已核实的方向命中与反向代理命中。`zero_hit_complete` 为真时覆盖已完整且无命中，未齐或需按收盘门槛重核时保留待核。`drilldown_candidates` 仅列入真实成分页或子池中已核实且有当期开仓信号的标的。以标的本身的市场、品种、身份及风险标记判断通道。已接通的加密模拟盘为 `binance_demo`，适用的股票、单倍 ETF 与已批准的港股反向 ETF 代理为 `futu_simulate`。未接入模拟盘的期货（如国内商品期货）、期权、A 股与港股直接做空、A 股 ETF、杠杆或未证实为单倍的 ETF、未经批准的反向 ETF 及其他未支持品种列为 `read_only`。整点路线使用官方可见页面零 API 取证。

   股指期权等父类的当期未移出系列带有「温转热」或「凉转寒」时，在一级 `members` 行保留系列名称和 `instrument_type: "option_series"`，或已核实的 `requires_series_drilldown: true`。对返回的每项 `pending_series` 进入其具体合约页，按实际页面顺序逐个到期分组从头扫到尾，不能因默认排序漏月。仍用 `members` 提交，注明 `page: "series_components"`、父类 `group`、返回的 `series`、子页实际时刻及类版次。提交合约子页画面的 `source`，从该子页核实并填写 `series_identity: [market, instrument_type, instrument_id]`，逐项与一级系列身份相符。逐只保留具体合约的精确身份、名称和自身信号。用 `expiry_groups: [{name, count}]` 记录所有到期分组及各组行数，每张合约填对应的 `expiry_group`。逐组对清行数及组尾后，父类才计完整。仍适用的同版系列可以跨小时继续，重复确认同一份一级系列名单时接续已完成项。一级完整名单有变化时，以最新名单重新核对。正常 `export-visual-evidence` 在同版私有证据的 `series_observations` 保留截至内的具体合约，例如深证100ETF认沽下逐只区分 90007852 的温转热与无该信号的 90007846。

5. `publishable_classes` 仅表示本轮有独立来源、已核实归属、匹配实证市场目标日和数值的母榜行，独立于用于避免重复下钻的 `candidates` 和页面版次前移。它不替代正式发布中的身份、适用市场日历、字段日期和证据校验；页头或个股更新不能证明父类更新。首次已有适用事实就发布，只有时刻标签而无可刊事实时留待下一轮。进入成稿时，方向区也显示同版冻结母榜已核实的陈旧或日期待核类，见「固定渲染入口」。

   依「读取、修订与同步」通过同版私有 SOP 的 `generate.py publish-report` 正常入口发布完整 HTML。每一版独立暂存完整输入，重新绑定仍有效的旧原件和本轮新增、更正或撤回原件。普通整点与冻结证据入口均把截图归档为独立的 `0600` 单链接副本。禁止硬链接。若正式 `frames/` 已有历史同名硬链接，保留历史文件，核实原始来源及摘要后用新文件名暂存独立副本，在本版写入新引用并保留原观察时间与摘要。报告日不变，版截至为本轮实际时刻，逐项保留真实观察时刻，页面更新时间另记。前版须在报告日锁内核实；重复观察、仅观察时刻／截至变化或重启沿用当前版，不预占新文件。撤回、适用性或事实实质变化才出下一版。旧版和旧文件保留，晚到旧轮不得覆盖新版。首次调用前在本轮私有目录登记正式基线和目标槽位。仅在提交前明确失败且只读核实 `latest-revision.json` 与记录一致、无 `publication-pending.json`、无目标 `vNN/`、无并发发布者时，才可修正暂存并补跑一次。在补跑前登记额度已用，跨中断或重启不重置。第二次失败即停手。中断、超时、结果未知、基线变化或发现发布意图时先查正式目录和回执，禁止盲重放。已提交则停止，不重复发布或触发下游。

   小时控制状态原子覆盖，记录最新可比页面时刻、类版次和完成状态。各 tab 共用报告日私有 `pool/`，每条观察原子写入独立 JSON。旧 `visual-evidence-pool-<launch>.json` 仅供原启动只读回放。错日、损坏记录或符号链接会拒绝读写。正式版仍按原流程绑定母榜及成员原件。当前或前一报告日可用的成员比较资料仍取自同范围母榜、收尾回执及其匹配摘要；正式取证可于 `closeout` 前将有独立来源和时刻的可比成员加入 `board-acquisition.json` 的 `hourly_comparison_members`。

   分页用小时命令的 `checkpoint --op record --scope-key <范围>` 提交实际 `observed_at`、`page_index`（从零起）、`rows`、可见重叠行 `overlap_rows` 及已核实总数 `expected_total`。确认尾屏后提交 `finalize: true`。用 `checkpoint --op status --scope-key <范围>` 接续。首次失败即用 `record` 提交原 `step_key`、`reason` 和实耗 `duration_seconds`，按该次命令返回的 `collection-progress` 处理。未触顶时先判断能否恢复，再决定是否跳过。达到原限额即保留缺项，只继续其他类。安全阻断按原登录流程立即处理。

   用 `reuse --op plan` 提交本轮实际 `observed_at` 和已核实母榜的 `page_timestamp`，读取各类和子池的 `reuse` 或 `collect` 决策。确认当前母榜后，`reuse --op apply` 可将已完成的同版范围并入当前状态。缺漏、换版或撤回应重新读对应范围。复用只判断 JSON 记录，正式日报继续独立核对原件。
6. 定时恢复使用同版 [wechat-remote-recovery](../wechat-remote-recovery/SKILL.md)。
   常规登录与取码仅按主机通知中已经明确授予的权限处理，每个合资格整点沿用原冷却和限制。窗口状态不明时只读核实，保持零登录操作。仅限已登录窗口的通知及只读、冻结、复验轮次均无登录权限。已有 `hard_stop: true` 时保持微信不动。

   - 优先核实是否已登录，包括晚到扫码。已登录时用本次主机通知给出的
     `reopen-after-login`，由助手登记共用额度并运行同版限权
     `open_trend_pro.swift`。助手用只读 `probe_wechat_window()` 核实窗口，随后实际读回金融资产页。
     遇常规登录提示时运行 `capture_wechat_qr.py capture --max-restarts 2`。
     每次调用最多尝试一次「进入微信」，每个已核实的常规登录轮次最多尝试一次
     「切换账号」。受控重启后若回到该界面，核实后直接尝试「切换账号」。
     刷新指令先带 `--refresh`，仅在 `refresh_baseline_qr_not_found`
     时改用常规命令。
   - 返回 `already_logged_in` 后用上述已获准的主机助手。本轮返回 `qr_ready` 且
     `qr_verified: true` 时，在投递前用实际 `observed_at`、脱敏 `source`、
     `blocker: "login_security"`、`qr_cleanup_pending: true` 登记。
     首次用 `probe`，已暂停时用 `recover` 并附 `refresh_blocker: true`。
     确认 `status` 读回待核后，以本次 `output_path` 为 `qr_path` 运行
     `deliver_qr.py feishu --qr "$qr_path" --config ~/.config/trend-animals/wechat-alert.json`
     确认 `sent` 后运行 `capture_wechat_qr.py wait-login --timeout 120`。
     若投递 `unknown`，只读回登录结果，不重发。登录后用上述助手并核实小程序。
     捕获过二维码时，无论结果如何，核对清理回执，并用
     `[ -n "$qr_path" ] && test ! -e "$qr_path"` 核实原文件已清除。
     清理失败或未确认时保留待核。共享暂停只记录布尔标志，二维码、路径和凭据
     不进入记录。待核期间禁止另取或另发新码。
   - 只在核实原待清理的二维码后，在 `remote_recovery` 中提交 `mode: "qr"`、
     `qr_cleanup_verified: true` 和 `pending_qr_cleanup_verified: true`。
     如果仍未登录或无法核对母榜，用 `recover` 和 `refresh_blocker: true`
     提交该清理证明及同类登录阻断，读榜维持暂停。其它二维码的清理结果不能替代原码。
   - 确认仍是常规登录且本轮取码失败时，运行
     `deliver_qr.py feishu-notice --slot "$slot" --config ~/.config/trend-animals/wechat-alert.json`。
     `"$slot"` 须同时匹配台北当前整点和主机调度标记。等锁后与发信前均核对时段。
     记录私信是否送达、失败或未知。
     每轮最多一条，不附旧码、截图或凭据，不等待人工回复。
   - 遇 CAPTCHA、滑块、短信、好友验证、冻结或封禁时立即停止微信操作，
     用 `probe`、`board` 或 `members` 提交实际 `observed_at`、私有
     `source`、`blocker: "login_security"` 及 `hard_stop: true`。
     登录超时或投递失败时核实清理后记录同一阻断，但省略 `hard_stop`。
     已暂停的恢复重试通过 `recover` 提交阻断并加 `refresh_blocker: true`。
     需要介入的安全挑战立即提示 Ray。
     未恢复时只读核对冻结视觉证据，并保留待核。收到主机明确的 08:00 冻结证据指令后，才按本节冻结入口处理。
   - 已暂停且恢复成功后，用 `recover <输入文件>` 提交当前金融资产母榜、
     页面更新时间和实际观察时刻。直登提交
     `remote_recovery: {"mode": "direct", "window_visible": true}`，
     扫码改用 `mode: "qr"` 并附 `qr_cleanup_verified: true`。
     若仍有 QR 清理待核，直登、手工确认或只读复验令牌均须等原码清理得到核实。
     无清理待核时，Ray 手动恢复并在原 tab 确认后仍可提交
     `manual_confirmation: true` 和相同的现场母榜证据。
     恢复使用当前原报告日与可信启动 ID。
     读回 `recovered` 后继续本轮观察。窗口可见性和旧截图均不能单独解除暂停。

   若收到主机发给原 tab 的复验指令，先只读检查「趋势动物Pro」当前画面。复验期间禁止操作微信主窗口、登录及安全验证。如有登录或安全验证提示，保持零点击，记录实际 `observed_at`、`blocker: "login_security"` 和私有 `source`，明确安全挑战另记 `hard_stop: true`。用主机给出的 `recover --reverify-token <令牌> <输入文件>` 提交后立即停止。确认画面为已登录的小程序且无验证提示后，若停在首页或其他小程序页面，可在「趋势动物Pro」内导航至「大类资产 → 金融资产」，核对母榜和页面更新时间，再通过同一复验命令提交现场证明。读回 `recovered` 后继续当轮有效整点观察和持仓核验。令牌仅供这一轮私有命令使用，已使用或过期需等可信主机的新指令。
7. 每个小时先完成本轮返回的 `candidates` 下钻及 `held-exit-targets` 核查，有新增可刊事实时走同版 `publish-report`，补跑仅按本节的提交前失败规则。无可刊事实或事实无变化时静默沿用前版；新正式版完成主机可信同步后交付其实际路径。原 tab 首次回复按「原 tab 与报告交付」标注报告日。本轮不问新费用、不扩采集范围。报告出版与模拟盘分别验证。T−1 16:00 至午夜，原 tab、本地启动与冻结日报归属、市场日历、父类与标的适用日及同版原件齐备时，主机可发 `planning-only` 通知，只生成和展示 T 日待确认计划。前晚通知与回复不授权 `scheduled-danger`、批准或执行。从 T 日 00:00 起，主机按实际冻结截至和现有权限门槛发送独立执行交接。有效晚版可以沿用，已展示的晚间计划仍需这次执行交接。夜间同版重扫和重启不重复通知，已知交接未完成沿既有同步节流恢复，未知发送不盲重发。开仓、平仓和止盈均须 T 日在原 tab、私网互动日报或飞书卡片得到用户明确批准，并通过有效市场窗口核验。本地归属不明时保留待核。已入账的历史文件仍可按其原报告身份读取。

### 采集进展与限权恢复

1. 先定义下一项应得证据，例如当前正确页面、相邻画面的新行、或缺项的可读结果。已经取得 JSON 时先走下述原取证命令。明确失败或按原等待上限未见进展且无 JSON 时，在跳过前立即用本轮小时命令的 `collection-check --op <步骤> --outcome <结果>`。步骤取 `open`、`refresh`、`board`、`page`、`members` 或 `holdings`。结果取 `failed`、`unavailable` 或 `stalled`。没有 JSON 也提交。分页带原 `--scope-key`。诊断文字保留在本轮私有记录。
2. 有画面时只提交一次原 `probe`、`board`、`members` 或 `checkpoint`。读取 stderr 中 `collection-progress ` 后的 JSON 决定，再使用 stdout 中原有观察字段。未读回决定时待核，避免重复提交。需要全扫时继续查找可核对的新行和组尾。已核实无变化且无需全扫、零候选、页尾或可核实的行情业务空结果按原流程处理。需全扫却停在同一首屏时提交失败判断。无效输入不能当作业务空结果。
3. `continue` 时续采缺项。返回 `diagnose` 时仅核实阻断位置和实际权限。读屏工具本身不可用时，仅在同一会话用现有工具重连或重选一次并读回。仍不可用就保留待核。界面有可核实的当前画面后，只有主机本轮发来 `recover-collection` 且核实未暂停，才按[同版限权恢复命令](../wechat-remote-recovery/SKILL.md#collection-window-recovery)提交本轮私有证明。该命令自行核对送达与整点共用额度。工具失败、结果未知、用户正在操作、身份变化、登录、安全提示、过期或额度不足时保留待核。
4. `window_adjusted` 时先只读核实是否恢复。仍确实无响应且尚有时段与步骤预算时，用新鲜证明继续同一恢复。助手沿用 `close_once`、`reopen_once` 保护，与兼容的 `performClose:` 入口共用一次额度。`window_ready` 仅说明窗口可读回。只有当前有效页面或被阻断步骤取得真实进展才继续。需要刷新时继续使用同一 `claim-refresh` 门槛。
5. `pending`、`stop` 或辅助命令未确认时，保留原件、实际观察时刻、版次和已完成断点，只将受影响项留待核。全局暂停继续优先。在当前授权允许时，将仍适用的事实交原 `publish-report`；无可刊用事实时不出新版本。此流程不授权登录、取码、额外 API 或行情查询，持复验令牌及仅冻结轮次不能操作窗口。

## 定时会话

### 自动分配本轮暂存

在原 tab 通过本轮状态检查后，直接运行主机通知中的完整 `prepare-capture` 命令，在保留首张画面、执行 `held-exit-targets` 或准备发布输入前取得私有目录。复验先读回 `recovered`。08:00 仅冻结路线使用主机给出的 `--frozen-only` 命令。准备失败时保留原因，等待符合原授权的下一步。轮次收尾及发布额度记录继续用主机给出的原路径。

将命令的完整标准输出保存为 shell 变量 `capture_json`。所有步骤使用同一份结果。下例的 `pinned_python` 为主机命令中的 Python；用以下方式分别读取 JSON 字段，避免把输出解释成 shell 命令。

```sh
capture_value() {
  printf '%s' "$capture_json" | "$pinned_python" -c \
    'import json, sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"
}
capture_root="$(capture_value capture_root)"
capture_revision="$(capture_value capture_revision)"
new_revision="$(capture_value revision)"
inbox="$(capture_value inbox)"
frames="$(capture_value frames)"
stage_manifest="$(capture_value stage_manifest)"
```

将本轮选用的画面原件保存到 `inbox`，每张使用独立文件名和 `0600` 权限。向 `stage_manifest` 写入 `{"records": [...]}`。每个本轮新原件填 `path`（收件区内的单个文件名）、原件的完整 `sha256` 和实际带时区的 `observed_at`。为先前观察准备新输入时，先按「离线复用小时视觉证据」导出同日实际截至的适用观察。在 manifest 顶层填同一个 `cutoff`，在 `records` 逐项填选用的原 `frames/...` 相对引用。程序从原 `visual-originals.json` 读取时刻和摘要，若同时提供这两项，须与原记录一致。原件只从该引用对应的本机暂存记录或经核实的正式前版读取。

沿用主机 `小时命令` 的脚本及全部参数。在末尾加 `stage-frames "$stage_manifest"` 执行。成功结果的 `mapping` 把本轮收件名或先前相对引用映射到新 `frames/...` 引用。用它填写本次的 `probe`、`board`、`members` 或新投影中的图片引用，保留原引用的片段标识。在 `capture_revision` 的 `visual-originals.json` 中保存 `records`，连同本次报告日、版次、原采集 release 及实际截至。每批画面均保留记录，包括本轮无须发布的情况，供同日恢复核实原件。

检查 `pending` 及没有返回映射的引用。依赖这些原件的事实保留待核，不填零，不改此前的草稿、原观察或冻结版。原同名正式帧即使已被硬链接，仍保留原样。校验失败后按现有规则检查本轮原件与正式回执；准备及暂存均不计入提交次数。

### 母榜采集回执

在原日报 tab 读可信主机启动回执 `~/.config/trend-animals/daily-state/<day>.launch.json`，核对 `day`、`launch` 与原启动消息一致。以下命令中的 `report_day` 和 `launch_id` 取自这两个字段。`launched_at` 取自同一回执的 `created_ms`，由 Unix 毫秒转换成带 Asia/Taipei 时区偏移的 ISO 时间。使用原 tab 的真实启动时刻，含前一日 16:00 开窗后的启动或补建时刻。`completed_at` 是本轮实际截至／完成时刻。命令拒绝错报告日、错启动、启动前及截至后的观察。新取数在当日私有目录保留 `board-acquisition.json`：

- 记录 `mode: "fresh"`、`report_date`、`launch`、实际 `attempted`、带时区的 `observed_at` 及母榜数据 API 实际调用数 `board_api_calls`。观测须属于本次启动。读到母榜时另存 `app: "趋势动物Pro"`、`page: "大类资产"`、`group: "金融资产"`、组首现场证据引用 `head_evidence`、原样 `page_timestamp`、`header_count`、`tail_seen`、`tail_evidence`、`coverage` 及 `rows: [{name, strength, row_date}]`。保留原样精度、零值和每行实际数据日。无独立 `board_version` 时用页面所示更新时间识别本次读屏版次，无需虚填母榜统一数据日。
- 阻断写具体 `blocking_step`。实际登录／安全阻断另记 `blocking_kind: "login_security"`，按主机指令保留暂停状态。明确适用于本次定时操作的限制须在 `restriction` 记录 `applies_to: "scheduled_daily_financial_board"` 及实际 `source`、`evidence`。历史批次暂停本身不能作为本次限制依据。
- 补缺前留存 `gaps: [{name, row_date, field: "strength"}]`。获准后取得的官方响应写入 `fallback`，记录 `state: "verified"`、实际原响应 `source` 与既有授权依据 `authorization`、同金融资产组 `group`、同版 `version`、响应的带时区 `observed_at` 及 `rows: [{name, row_date, field: "strength", strength}]`。每个字段须绑定原先记录的缺项，不覆盖已核实视觉值。价目和更新状态不能用作补缺响应。仅在标题计数、组尾及逐行证据一致时确认完整母榜。视觉读全时母榜数据 API 调用为零。
- 若实际阻断或适用限制导致整个母榜无法读屏，有独立适用版本、原授权和完整官方响应时可按供应商母榜确认数据覆盖。留存独立核实的 `board_version`，并在 `fallback` 另记录 `complete: true`、官方行数 `row_count`、读到末页的 `tail_evidence` 和全部逐行分数及实际数据日。视觉结论仍为未取得。账号警告不扩大原 API 权限。

普通整点启动本轮有新采集、实际阻断或已授权补缺证据时，准备私有 `closeout-context.json`，填 `mode: "fresh"`、`completed_at`、原会话 UUID（`session`）和已核实的文件、复查及上传信息。令 `pinned_python` 和 `skill_dir` 指向本版启动通知中的 Python 和日报技能目录，`evidence_dir` 指向当日私有目录 `~/.local/share/trend-animals/reports/_evidence/<day>`，执行：

```sh
"$pinned_python" "$skill_dir/collection.py" closeout "$evidence_dir/closeout-context.json" \
  --day "$report_day" --launch "$launch_id" --launched-at "$launched_at" \
  --state "$evidence_dir/daily-completion.json" --proof "$evidence_dir/board-acquisition.json"
```

只有启动或运行记录留有事先核实的原稿摘要与版次时，才用 `mode: "verified_reuse"`，传入对应的 `--reuse-sha256` 和 `--reuse-revision`。上下文的 `reused_sha256` 和 `revision` 须与两项参数各自一致。原稿摘要与当前展示文件摘要分开保存。普通小时观察确认冻结版无需修订时保留原版，跳过 `verified_reuse` 收尾。本轮新采集的证据仍按 `fresh` 收尾。离线演练不写正式回执。收尾命令原子写 `daily-completion.json`，会话不可直接覆盖 `collection`。返回 `workflow_failed` 或报错时在本 tab 向 Ray 说明实际原因；部分或未取得按实际覆盖报告。按时交付可用 HTML。采集结果独立于 HTML、同步和模拟盘结果，不能推断交易机会，也不触发再取数。后续状态变化可用同一采集证据刷新回执。

### 离线复用小时视觉证据

登录暂停时可继续离线导出同报告日的证据。令 `cutoff` 为实际带时区的截至，须在台北时间前一日 16:00 至报告日 16:00（不含）内，且不早于当前启动。共享池可读同一窗口内早于当前启动的观察。旧单文件输入保留启动 ID 验证。母榜 API 调用数为零。

```sh
"$pinned_python" "$skill_dir/collection.py" export-visual-evidence \
  --day "$report_day" --launch "$launch_id" --launched-at "$launched_at" \
  --cutoff "$cutoff" --input "$evidence_dir/pool" \
  --output "$evidence_dir/visual-evidence-export.json"
```

导出保留截至内的原始观察时刻。用 `board_acquisition` 作为 `closeout` 的私有母榜证明，跟随其完整、部分或未取得状态。父类版次前移时，旧成分扫描标记为 `pending_rescan`；母榜不再包含的类保留在 `historical_classes`。正式成稿仍走本版正常发布及原件核验流程。

### 同日修订的视觉原件

同日修订在创建投影及 `selection-draft.json` 前执行以下步骤。用本轮正常视觉输入生成 `visual-session.json` 和 `visual-originals.json`。将文件写入 `capture_revision`，本轮画面留在同日的 `frames/`。待稿绑定报告日、新修订、源码 release 和实际截至。定时从当前启动的 `export-visual-evidence` 取本轮事实，从同一 `capture_json` 读取 `previous_revision`、`rebind_output` 和 `rebind_revision`，分别赋给下列命令使用的变量。手工修订沿用原私有暂存和同版视觉取证流程。

```sh
"$pinned_python" "$skill_dir/collection.py" rebind-visual-evidence \
  "$capture_revision" \
  --local "$data_root" --reuse-revision "$previous_verified_revision" \
  --output "$staged_capture_root"
```

`data_root` 对应原认证日报的 `reports/` 父目录。定时 `staged_capture_root` 直接取 `rebind_output`，保持该路径尚不存在，让重绑命令创建。检查返回的 `visual_rebound_classes`，逐项核对输出目录中的观察、原件及摘要。命令成功但缺少的类仍待核。核实后用 `rebind_revision` 指向的 `visual-session.json` 构建投影，按返回的 `sources`、`source_sha256` 和 `visual_rebound_classes` 构建草稿，保留其他正常来源。将这个目录用作下文的 `publish_capture`。命令失败时保留原因，只按正常入口使用已核实的本轮事实，缺证类待核。

首版或无需重绑时，令 `publish_capture="$capture_revision"`。在原流程需要收藏预裁定时使用第一个命令，正常发布使用第二个命令。两者都读取本轮实际采用的同一份证据。`report_sha` 和 `capture_sha` 分别取私有 SOP 已核实的发布版和原采集版。成分页文件按私有 SOP 在命令末尾追加 `--visual` 和实际文件路径。

```sh
"$trend_python" "$private_entry_groups_dir/generate.py" --service-dir "$service_dir" \
  favorite-targets "$root" "$publish_capture" --release "$report_sha" --source-release "$capture_sha"
"$trend_python" "$private_entry_groups_dir/generate.py" --service-dir "$service_dir" \
  publish-report "$root" "$publish_capture" --release "$report_sha" --source-release "$capture_sha"
```

原始观察时刻、原件引用、原采集 release 和前版绑定保留在新修订证据中。新母榜、同类本轮扫描、待重扫、撤回、冲突和市场日期均以当前证据为准。只重绑前版已认证且仍适用的完整大类，不续写前版、导入旧池或复制前版审批裁定。

### 原 tab 与报告交付

定时 tab 的首条回复先写启动消息指定的报告日（`YYYY-MM-DD`，Asia/Taipei）。前一日开启或跨午夜恢复时仍使用该固定报告日。沿用原 tab 和原调度，正式交付时按「读取、修订与同步」链接主机可信回执中实际读回的 `path`。

宿主启动器须沿用本次明确选定的 Codex profile 启动定时 tab，并核对实际生效的 Codex 调用参数与所选 profile 一致；仅有启动器配置或 tab 创建成功不足以证明生效。不把某台主机的个人权限模式硬编码为通用默认。参数不符时报告启动层问题，按已有授权处理，不自行改权限或调度；即使参数一致，仍须独立完成上述 Computer Use 应用访问与页面读回核实。

启动交接保留原正式交互 tab 和本日会话身份。当正式发布包含纸盘计划入口时，在适用正式报告版本交付读回后，从同一提交调用 [Trend V3 模拟盘首次开仓](../trend-v3-paper-entry/SKILL.md)。计划、批准与结果都留在原 tab。同版计划保留原编号和数量。盘前收到明确批准后等待相应市场开盘；开盘后同一已核实市场交易日内收到新的明确批准时即时复核，按实际条件提交。收到撤回立即记录。日报版次变更后重新展示计划。开仓需取得新回复；已认证的模拟股票多头「危险信号」或「当期个股温度为平」按「原 tab 模拟盘自动跟进」处理。该入口只读取原日报和模拟盘执行条件，不增加趋势数据请求、费用、调度或新 tab。未启用、证据不足或交易日已过时在原 tab 标明。历史读取及离线入口继续复用已经核实的同版报告，不启动纸盘入口。

主机按实际回执分辨微信登录、母榜未读全、完整证据晚到与上传待确认。结合原标签当轮上下文，在同版模拟盘计划前紧邻的一条普通中文消息说明适用原因和恢复步骤，再在独立最终回复逐字展示同版计划卡。保留正式报告的链接独立交付。待上传时以固定主机诊断命令读回，按当前同版文件状态报告。费用同意在原日报 tab 以普通中文对本报告日问一次，说明缺项、请求及预计费用；仍以独立的真实用户回复确认并遵守限额。

每个日历日（含周末及股市假日）从 T−1 16:00 开窗后，首次取得适用事实即交付 T 日首版，缺项按实际证据留待核。随后各合资格整点在原 tab 核对事实、撤回和适用性变化。只有实质变化才发布新版本，各版使用真实截至。忙碌或结果未知的时段不补发。以本轮实际读榜范围、收尾及截至判断日报结果。小时视觉与正式日报完备追踪分别核验。下列 `collection.py` 完备状态用于正式证据、原授权内的同日修订或既有待核续办，从 T−1 16:00 起每小时一轮。缺项时页头显示「数据收集中」，列具体工作项、目标日、实际日及下一次核实时间。全部证据核实并交付当前完整 HTML 后显示「数据已完备」及核实时间。

- 使用同版 `collection.py` 的正式命令，不以文字约定代替执行控制。报告日开始时，按「适用数据日期」将已核实日历保存为 `calendars.json`：连续市场 `kind: continuous`；股市 `kind: equity`、`sessions`（已确认交易日）、`covered_through`（完整日历覆盖末日）；均含 `source`。`targets` 命令按 D−1 计算连续市场，按各市场日历取不晚于 D−1 的最近收盘日；覆盖不足或来源不明返回 null。榜图目标独立核实，版次不等于图面数据日。把结果保存到投影 `collection.targets`，未知为 null，不得猜测；已确认日期冻结。
- 在 `_evidence/YYYY-MM-DD/` 持日锁运行 `init`，保存本日控制文件。恢复先读此文件及共享账本，复用已核实缓存、响应与原日目标，不滚动到新日。已有旧版报告也须先交付可用首版，再建工作清单；旧报告不能凭缺项列表为空成为完整。
- 各轮先运行 `claim --now <带时区实际时间>`。返回 null 不取数。持久化成功才处理返回的当前 slot；已过小时不追赶、同 slot 不重发。需新取母榜时先按「视觉取证与行情费用」完成现场核验，再判断补缺。`markets` 是仍待核实市场集合，每轮至多一次已有授权的 `getUpdateStatus` 覆盖这些适用市场（BOARD 先映射已核实供应商榜图范围，不作为臆造的 API 参数）。更新状态不提供母榜行。集合为空只处理尚未完成的交付。返回 `changed` / `affected_groups` 指明变动字段与相关结论，重核变化及其直接依赖，不为已核实且来源未变的项重复请求。控制文件的本地重算不产生请求。
- 共享锁→日锁→重读共享账本和本轮状态后才发送获准请求。`claim` 自身不是费用授权或账本锁；“已认领”后的崩溃仍须核对原发送，不能用下一 slot 绕过 UNKNOWN。每次更新观测和响应保存原始私有记录与账本定位。先复用缓存，更新发布时间不证明标的字段已齐。迟到发布仅补原目标日；请求范围、费率、强度/BTC 限制和未知不重放规则不变。
- 将响应中的变化逐项核实后更新投影及其证据，再 `assess`、渲染并交付整份 HTML。报告数据、字段日期和完整性不能仅凭新发布标记、布尔值或空 missing 数组断定。每轮保存投影及账本关联，部分成功仍保存已证事实。任何保存/渲染/同步/读回失败都不能标监测完成；只重试文件处理，不重取已发送行情。
- 本轮无在途请求、证据和未知状态已落盘时释放各锁。使用当前会话的既有可恢复等待机制等下一锚定点，不另建调度/agent，不在等待时持锁。普通读取、离线入口、已最终交付的报告均不启动轮询。
- 完整报告交付后调用 `confirm`，逐字节读回本地及获准目标文件；任一不存在、落后或不同均失败。完成记录绑定当前投影摘要，证据修正/撤回使旧完成失效，重新按当前 slot 核实。只读入口仍不轮询。

```sh
python /绝对同版路径/collection.py targets calendars.json
python /绝对同版路径/collection.py init reader-projection.json --state control.json
python /绝对同版路径/collection.py claim reader-projection.json --state control.json --now 2026-11-22T17:00:00+08:00
python /绝对同版路径/collection.py assess reader-projection.json
python /绝对同版路径/collection.py confirm reader-projection.json --state control.json --local /本地/2026-11-23.html --delivered /主机回执实际path/2026-11-23-v2.html
```

### 离线交叉验证入口与版本契约

`python /同版路径/collection.py search-plan search-input.json` 只读本地 JSON、向 stdout 输出规划和逐类交集，零网络、不轮询、不操作交易。输入字段：

- 可选 `targets: {市场: 适用日}` 由已核实日历独立提供；节假日市场数据日可异于母榜日，成员和归属均按其市场目标核对，缺市场目标沿用输入已确认的母榜适用日，显式 null 保持待核。正式报告边界始终使用 collection.targets 冻结目标重算搜索；signal_search 显式目标与冻结目标不一致时保留已核实事实并记待核，不终止小时复查。每份直属清单用 `markets: [{market, instrument_type}]` 声明自身覆盖范围，空清单也一样；其单一 data_date 仅证明其中目标日相同的组合，先分清单验日，再合并完整覆盖。美股休市目标日和港股目标日不同时，分别保存对应范围／日期的两份清单，不要求一份日期同时等于两个市场目标。仅当该大类只有一个已核实市场×品种组合时，兼容旧省略 markets 的清单；多市场／多品种省略声明即待核，不能把歧义空清单广播给全部市场。`cutoff` 为带时区截至时间；`board` 为独立完整金融资产母榜，含 `state: verified`、`complete: true`、`source`、`observed_at`、`data_date`、`version`、`groups: [{name, strength}]`。数字可以为零，不能从信号成员生成母榜。
- `group_markets` 为独立映射数组：`group`、`state: verified`、`source`、`complete`、`markets: [{market, instrument_type}]`。多对多允许，缺映射保留缺口。
- `boards` 每张含 `board_id`、`title`、`direction`、`label`、`version`、`data_date`、`observed_at`、`source`、`state`、`complete`、适用 `markets` 和 `members`。成员行显式给出的 `data_date/version/state` 必须与适用范围一致，不得由外层榜覆盖陈旧行；`labels` 必须为完整字符串数组，禁止子串匹配。信号榜同样只把其声明范围内、data_date 与该市场冻结目标相符的组合计入覆盖；同榜其他组合未适用或目录承诺与读回矛盾时记待核，其他榜不能代替该榜的范围证明。成员逐行含 `instrument_id`、`code`、`market`、`instrument_type`、`labels`、显式 `removed: false/true`，可选 currency。同身份同类多源合并；其他榜退出状态不取消本榜阳性。
- `memberships` 含 `group`、独立 `source`、同版同适用日的 `version/data_date/observed_at/state`、明确覆盖的 `markets`、`complete` 及独立身份 `members`；不得与信号榜使用同一名单来源。`search_coverage` 按方向记录完整搜索结果，含相同范围元数据和 `boards: [{board_id, version, markets: [{market, instrument_type}]}]`；每张目录项分别保留其与该类相交的市场×品种组合；同 ID／版次读回必须覆盖这一张榜承诺的组合，其他榜的覆盖不能代替。只有已核实适用组合与该类相交的目录项才安排读取；未知映射只记缺口，不猜市场。缺失、改版、晚于截至时间及分页未完分别保留待核。
- 输出 `searches` 为要执行的唯一关键字设计，`boards_to_read` 为尚需读取的唯一榜／版次，`groups` 含 `hits`、`gaps` 和 `status`。`metrics` 是离线设计／留存证据计数；`elapsed_seconds: null` 表示没有现场耗时，不能称实际节省。实际搜索／读取／额外归属查询和耗时由现场执行者另记。

独立直属清单的 `state: "withdrawn", members: []` 是来源范围撤回，不需要重复列出旧成员。按相同 group、source、version、data_date 及所声明 markets 取消该来源的成员阳性和完整覆盖（含旧完整空清单），与先后顺序无关；不得借旧空清单结案。只撤回该市场×品种，其他市场、日期、版次、大类与其他来源独立。多市场撤回缺少或矛盾的范围时，不猜成全量有效覆盖，而保守停用该来源同适用日可能受影响的范围；不能由此确认成员或无命中。仍有独立、完整且适用的其他来源时，按其确证成员与覆盖保留命中和完备；只有部分证明时保留已知命中及具体缺口。带非空成员的撤回继续逐成员处理，不扩大为其他成员的撤回。撤回不授权追加查询。

将上述原始输入保存在报告私有 `signal_search`，公共渲染器会重新算交集，只给身份完全匹配且 `direct_verified: true` 的原卡添加来源；不复制行情、事件或观察资格。旧卡的实际日期、市场目标或最终 lookup 调解冲突时不添加当前信号阳性。新增卡仍须正常独立核实、填入原投影与逐字段证明；不能把 planner 输出当作全部字段证明。

新版投影还须有 `cutoff`、`board_date`、`board_version`，以及 `collection.parent_board`（母榜字段另含 `row_count`）。冻结母榜时保留各行已核实的 `temperature`、`row_date`、`market` 和闪黄状态。导出含 `temperature_schema: 1` 时一并保留。母榜独立完整且日期／版次适用，`assess` 才按完整母榜检查应出现类、强度、顺序和方向序号。`init` 冻结选择版本、截至时间和已核实母榜事实。首版母榜未知或部分覆盖时保留缺口；之后可首次补入截至时间内已有的完整独立母榜，不改既有行、来源、日期与版次；同 slot 保存补证但不重放请求。完整母榜确认后 `claim/confirm` 不得改写。新版所有相关方向／大类必须有 signal_search 覆盖，已证明交集必须在实际独立核实直属卡中出现。补齐方向区的展示行不能结案；缺类、漏命中、缺搜索或母榜缺证仍不能完备。历史控制文件与旧双席输入继续按原规则读回。

模拟盘从已认证 `trend-v3-paper-evidence/v2` 接收已核实候选。旧版证据沿用母榜原头尾各两席；原双席无法证明时保留缺口。模拟盘跳过期权，计划显示「模拟盘暂不支持期权下单（日报已保留可开仓）」。计划中可提交的项目仍须在原定时 tab 由 Ray 明确确认。

### 完备工作清单与字段证据

初次 `init` 允许未知目标，不因日历缺项延迟首版。后来首次确定 null／新增市场时，在 `collection.target_evidence[市场]` 提供 `{state: "verified", report_date: 原报告日, basis_date: 原报告日D−1, source: 可回溯日历来源, kind: "equity"或"continuous"}`；股市另含 `sessions` 和 `covered_through`。交易日列表不得超出原 D−1；覆盖须到该日，按同一 D−1／最近收盘规则重算后严格等于拟定目标。既有初始非空目标仍兼容，但不能晚于 D−1；显式提供的初始日历证明也须匹配。`init`／`claim`／`confirm` 在 state_lock 下校验并原子保存首次确定及证明，不替换或删除已确认日期。无证明、不适用原报告日或未来目标一律拒绝，保留原控制状态；同 slot 的日历补证可以保存，但不授权重放请求；首次确定目标会把相关缓存字段及分组列为待重核，保留至下一有效 slot，不要求响应字节先发生变化。

`collection` 是私有投影元数据，只公开适用日期、总体状态、就地缺项和适用时间，不公开路径/请求/账本。包含 `targets`、`worklist`、`evidence`、`next_check`、`verified_at`。所有必需项逐项入 `worklist`，每项为 `{path, label, market, target_date}`；path 是当前投影的位置，如 `/long/0/searchable/0/strength`。已确认目标不变；null 或新增市场可在原报告日下首次核实，规则如下。清单不能缺失、重复、少项或留下未决额外项；名单/排序调整后同步迁移 path 和证据，不按旧位置继承。

必需项由程序从实际报告枚举：`/board_date`、`/board_version`，两方向所有入选大类的 `board_strength` 和 `coverage`（旧版仍为各 1/2 席），以及每卡的 `trend`、`strength`、`local_strength`、`signal_events`；查询卡改为其 `lookup`。每类 `coverage` 为 `{state: "complete", instrument_ids: [...]}`，按 direct/searchable/related 原序列出核实名单身份，空名单也须有完整查询证据，不能用无卡片证明完整。尚未完成的目录/候选查询列为额外工作项；查完后更新 coverage 和正式清单，保留原记录历史。

`evidence[path]` 每项含 `{state: "verified", data_date, version, source, identity, value}`（标的字段另含匹配的 `market`、`instrument_type`），来自可回溯且已核实的响应；value 与当前投影字段严格相等，source 不为空，版次/日期适用，身份匹配。榜图 identity 为 `board`；大类用其核实名称；标的用显式 instrument_id，market/type 同时核实。在含 `collection` 的投影中，查询 `miss` 必须有该 path 的证明、非空有效目标与身份、完整 market/type、匹配日期和值，另须 `full_lookup: true` 且来源确实覆盖完整适用查询范围；无证明、null 对 null 或范围缺失显示「待核」，不显示「查不到」。不含 `collection` 的旧格式仍按已核实显示投影兼容，不能借删除 collection 绕过新证据规则。pending/未知、分页不全、仅发布时间都不终结。不得为让校验通过伪填来源或值。`verified_at` 是最后逐项核实完成的带时区时间，不是启动或发布观测时间。

显式查询范围的阴性回执还须独立绑定 `lookup_scope`，此为私有证明契约，不进入阅读文件。报告行声明范围时，回执若带 `lookup_scope`，必须与行的完整范围严格相等，不能只匹配版次或子串。仅完整的 `YYYY-MM-DD/版次` 形式可由回执实际 `data_date` 与 `version` 联合证明；即使显式范围相等，回执字段与该标准形式矛盾也拒绝。其他 opaque 范围（如含截至时间或目录标识）不解析或猜测，必须由原回执独立记录完全相等的 `lookup_scope`，不能从报告行反填。范围矛盾、部分缺失或无法绑定时显示「待核」，也不能豁免最终卡片字段或完成采集。无显式范围的旧单卡完整证明及无 `collection` 的旧展示投影仍兼容，其他身份、日期、完整范围和冻结目标检查不变。

每类及卡片独立填明确 `data_date`（不得从任意榜图/市场/报告日继承）；显式 collection 中，卡片 data_date 自身未知、无效、早于或晚于目标日时，所有行情／事件均不能作为当前值或比较；即使逐字段证明声称当前日期也不能补救。保留已知实际历史日与原始私有证明，卡上遮蔽数值／事件／观察资格，去重或 split donor 不能恢复。不同字段日期在 `evidence` 逐项列出。旧投影缺日期显示「待核」。含 collection 的投影在去重和排序前逐字段检查目标日、身份、market/type、来源、版次、状态和值；缺失、UNKNOWN、撤回、错日/错值/错范围字段显示待核，事件不列出，不参与当前排序或资格。已核实历史字段可标历史及其日期，但不作为当前值或当前比较。有效的开仓标签及其他资格证明齐备时，明确省略且无冲突证据的 `trend` 可保留观察仓资格。每个字段独立遮蔽，保留另一项有效强度；重复行与 split-field 不能恢复无效字段。明确省略且无撤回的字段仍可按原 split-field 契约从独立核实的适用来源补齐；旧格式兼容仍保留，不能产生新增取数或费用权。持仓与 Kelly 的「未接入」不进入清单。该控制器不访问供应商、不购数据、不改外部调度。

完备核验与正常渲染共用同一最终卡片流程：先逐项证据遮蔽，再按 identity／market／品种／currency 去重，并进行原 lookup 与双强度调解。逐行证明齐全仍不能终结同一适用身份的 miss／match 或 scope 冲突；调解后待核的卡片使整份报告待核，claim 列出其实际市场及查询 path，confirm 拒绝停止。其他身份／市场不被连带判冲突。此核验仅用内存中的投影与证明，不通过重新渲染或读取文件判断。逐行必需字段齐全仍须检查最终卡片；同一适用身份／版次的强度值冲突而变为待核时，报告保持收集中，claim 列出该标的市场和对应 metric 来源 path，confirm 不得停止。另一项有效强度独立保留；相同已核实值可正常合并。只有具备适用完整证明的真实 miss 可豁免该卡行情字段。原排序、权重及资格规则不变。

新版 `threshold-v1` 观察仓资格要求当前已核实的强度达到方向门槛。优先核验同品种强度，未提供时使用已证实的全局强度。用于资格核验的强度缺证、撤回或冲突时，撤销观察仓标记。两项显示值仍分别核验，有效的另一项继续展示。历史双席报告继续沿用原观察标记。同范围、有效身份与当前日期的空值撤回作用于该字段的显示和排序，并使报告继续待核。逐个核对候选值已有的字段 scope。同身份、同字段、同日同版的重复行不能恢复已撤回的值，即使首选行省略该字段。不同日／版次／市场／身份的撤回不否决当前候选。撤回证明的值冲突、范围或日期失效仍按原保护处理。缺值不授权补取或增加费用。


### 双强度字段选择（各入口共用）

所有入报告且平台身份精确匹配的可查标的，均分别选择 `trendStrengthGlobalCurr`（全局强度）及 `trendStrengthLocalCurr`（同品种强度）。股票、1 倍 ETF、已核实品种和 BTC 使用同一规则；不受当前或前期温度、开仓初筛、已知比对组、特殊信号、直属与否或是否为 BTC 限制。温度已排除开仓的标的也不能漏选任一强度。身份或日期未核实不授权发送，也不能借旧行情补齐。

- 每一项独立核对实际目标、市场、品种、适用数据日及版次、原字段口径、来源记录与字段覆盖。逐项复用可核实的同版缓存；一项缓存有效不代表另一项已取得。缺项记录 `UNKNOWN` 及原因，不以一项代填另一项，不使用日期失效或已撤回的数据。
- 在发送前完成上述字段选择；将确有必要且已有授权的缺失字段优先合并到同目标、市场、版本的已计划 `getTickerSnapshot.fields`，保留核对身份、市场及 `asOfDate` 的字段，并重新核实合并字段的计费。已经完成的身份／温度请求不代表已请求两项强度；不能据此把未请求记为供应商无值。
- 仍须先持共享锁和日报日锁、重读共享账本、核对等效及覆盖请求、落盘意图再发送。任一可能已发、未决或待对账请求可覆盖此目标时，停止受影响的发送，不通过更换字段集或版次重发。已完成且响应不可取的请求也不补发。已结算的身份／温度字段请求不覆盖未请求的强度；对已核实日期、无未决重叠且已另行确认原有取数及费用授权的 ETF，先复用缓存或合并计划请求，仍有强度缺项时可按该既有授权走必要补取，不重发已完成的温度请求。不得将 BTC 定时无计划快照不单独请求的限制扩大到这些 ETF；不明授权不视为已有授权。新增字段选择不扩大费用或数据权限；缺授权、费率、身份或版本证据时保留缺项及具体原因，照常成稿。尤其 BTC 手工补取仍需原有费用授权；BTC 定时轮次无可合并且获准快照时不为强度另开请求。
- 定时按本轮已授权计划执行；手工读取不取数，明确授权的手工修订才按同一选择规则及费用边界处理；离线只读固定输入、分别引用有效字段或记录缺项，新增调用和费用均为零。三种入口共享选择与投影规则，不把离线请求计划当已发送或线上强度。

### 定时取数

在定时取数轮次中，先核对适用数据日及榜图版次；需新取母榜时，先按「视觉取证与行情费用」执行现场核验与逐行读取。其后按已有证据、缓存、账本、字段费用和授权串行查询必要字段。超出授权或无法核实费用、请求身份、版本或响应时，保留已知事实和缺项，按账本规则停止受影响的发送。

1. 对作为交易品种的入选大类，直接核对自身身份与当期行情，不等待或为此查询成分。先从现有证据确认标的身份、实际市场及覆盖，复用适用数据日或版次的已核实快照。必要的身份、日期、当前温度或两项强度缺失时，沿用既有授权的 `getTickerSnapshot` 路径及已核实的字段、费用和频率补齐。没有适用授权、已知覆盖或可靠身份时记缺项，不能从分类 ID 推定行情标的。

   核实身份和当期数据日或版次后，若仍缺判断自身特殊信号的证据，用同一快照路径请求识别阳性事件所需的最小字段集，例如经核实确实承载相关事件的 `tickerLabels`。只请求已获授权、字段含义及费率已核实的必要字段。此检查不受当前温度或开仓初筛限制。优先复用同一标的、市场和版本的缓存。门槛已满足时，将所需字段合并到同一标的、市场和版本的已计划快照，按共享账本核对覆盖范围和去重。取得响应后核对标的、市场和数据日或版次，并私下记录实际字段和来源。授权、费用、版本或字段不可核实时标 `UNKNOWN`。不为证实没有事件追加查询。

   BTC 现货及其他可查标的均按「双强度字段选择」逐项检查缓存和字段覆盖。确认该标的身份、市场和适用版本后，在已有授权的同目标计划快照中合并缺失的两项强度；不得仅选 BTC 同品种强度或用其代替全局强度。没有可合并且获准的 BTC 快照时保留缺项，不另开查询。

2. 先复用交叉验证的独立直属清单；只对发现交集仍缺的归属按同类合并核对，不为交集发现重复全量查询。其余在报标的既有完整性要求不变。定时、手工修订和离线入口均用「核对与筛选」的同一名单规则；手工读取不触发取数，离线只读固定输入。为新仓筛选入选大类时，使用已授权的 `getComponentTicker(tmId=类别ID, getAllBasicComponentsFlag=0)` 取直属成分。先在私有证据固定榜图版次、入选大类及方向，保存原始成员和分页边界。仅沿有同版小程序路径或人工下钻记录证据的下级分类展开，核对中间分类与叶节点；叶节点返回的所属父类不展开，不循环回父类。无路径、分页不全或版次无法对应时，保留已证实成员，未核范围标待核，不宣称完整下钻。交互式现场取证按「视觉取证与行情费用」执行。只核对所得直属或下级成分中适用市场的股票、1 倍 ETF，以及已有证据识别的适用市场股票和 1 倍 ETF。未核实的期权身份、行情或资格只列缺项；只有具备已提供且核实的期权自身身份、市场和字段时，才将该证据用于筛选。不同来源的相同标的在同一大类内按平台身份、代码、市场、品种和适用数据日去重；同码异市场或异品种不合并。跨大类复用同一标的行情及共享账本，但逐类核实归属并独立保留名单。成分关系、收藏夹成员和代理关系分别核实，关联或收藏不能冒充直属。
3. 对尚缺行情的股票及 1 倍 ETF 用 `getTickerSnapshot` 分两轮取最少字段。首轮选择身份、`asOfDate`、`trendTemperatureCurr` 以及 `trendStrengthGlobalCurr`、`trendStrengthLocalCurr`；逐项已有合格缓存则复用，缺失字段在身份和费用已核实的计划快照中合并。仅对通过身份和日期核验的标的补第二轮。对做多当前「热」或做空当前「寒」或「冻」的标的，补 `trendTemperaturePrev` 和 `tickerLabels`。两项强度的选择独立于本轮温度和信号筛选，不能只给已知比较组或初筛通过者选择。直属标的新仓资格也须通过统一强度门槛：做多 80–100，做空 0–20。优先使用已核实的 `local_strength`，仅在该字段及其证据均未出现时使用已核实的 `strength`。应采用的强度缺失、撤回、无效或冲突时，不确认新仓资格。第二轮仍须核对同一标的身份与适用交易日。其余标的优先用已有证据核实信号字段；只有在判定信号一致性确有必要且费用与授权均已核实时才补取。字段未齐时可写实际温度及已排除的转换，状态仍按具体缺项判定。缺少比较或资格证据时按「核对与筛选」标缺口。
4. 期货、持仓与凯利不进入本期取数。本期沿用已有直属成分路径和已知标的，收藏夹建议只来自现有证据；新增资产发现、期权研究和收藏夹管理由本期范围之外处理。

### 运行锁与共享账本

- 以 `umask 077` 建立私有报告目录及 `.claims/`，权限 `0700`。用不带 `-p` 的原子 `mkdir` 取得报告日锁 `.claims/YYYY-MM-DD` 和跨日报日共享锁 `.claims/scheduled-check`。定时检查，以及任何手工或修订操作中可能计费的请求，均先取共享锁，再取报告日锁。只读正式报告、从已核实本地证据重排正式日报或只写日状态证据时，只需报告日锁。固定证据离线验收使用指定输出目录，不访问正式目录、共享账本或日锁。若在持日锁时发现需要付费，先释放日锁，再依次取共享锁及日锁，重新核对两处证据。仅创建成功者持有本次随机令牌，并以 `0600` 写入锁目录的 `owner` 文件。创建失败或所有者记录不完整时停止相应操作，回报正在运行或需要核对。不得检查后重建、借用别人的令牌，或用 `.dispatch` 锁代替。
- 任何可能计费的发送前，持共享锁查询 `_evidence/_billing/` 的跨日报日账本，并检查全部日报日下现有及旧版证据中的请求记录。可用已核对覆盖完整、源记录可访问且尚未变更的索引查旧记录。将旧版的已完成、可能已发和待对账状态及原证据纳入共享查找。若旧记录身份含糊、来源不可读、覆盖不全或存在仍按旧规则执行的会话，先停受影响的付费发送，核对后再继续。无法排除与请求重叠时标 `UNKNOWN`，不把索引缺项当成未发。
- 用供应商作用域、端点、实际目标及有效参数、字段集和可验证的数据日或版本识别逻辑请求。只归并已证实等效的参数表达，保留影响实际请求或计费范围的字段与过滤条件。启动日、报告日、仅用于编排的市场标签、入口、文件夹和本地调用时间不进入身份。复用匹配的已完成响应并保留费用出处。响应不可取时标 `UNKNOWN`，不补发已完成请求。查找时也核对可能覆盖同一计费目标的记录。真正不同的数据日或版本必须有可核验证据，且能证明旧发送不可能取到同一版本。没有版本证据时仍按同一逻辑目标核对。不得通过换日期、市场标签、字段或参数规避尚未对账的发送。
- 对 `getUpdateStatus` 等可变观测，先核实授权、费用和间隔。复用同一观测已完成的结果。仅在前一观测已落盘并核对、确实需要新的观测、且共享账本记录的间隔已到时，为同一逻辑目标登记下一次观测。若前次是否发出或扣费不明，先对账，时间戳或下一个小时不能开启新的计费尝试。只有已核实免费且不会重复待核对的可能计费请求时，才可在日报检查时作免费观测。
- 每次可能计费的请求，先在共享账本持久化逻辑请求身份、原日证据定位和「可能已发送」记录，再发送。用同目录临时文件原子更新记录，并同步文件和父目录。共享锁持续覆盖查找、持久化意图、请求及结果落盘。分别记录响应、缓存命中和实扣，日账本引用共享记录。响应或账单暂缺时，落为 `UNKNOWN` 并记录待对账依据后可释放锁。恢复时先核对原响应和账单，不以另一笔已完成记录结清待核对请求。无法证实未发且未扣费时，不得重发该请求。崩溃在意图写入与结算之间，仍视为可能已发送。
- 锁目录跨工具和 shell 调用持续存在。没有在途请求且意图及最后已知结果已落盘时，仅原持有者核对令牌，再删除 `owner` 并用 `rmdir` 释放锁。中断留下的共享锁或日锁，优先交原会话核验和恢复，所有权不明或原会话无法恢复时保留锁及账本并回报人工核对。禁止自动超时接管、替其他会话删除锁或在等待时持锁。

### 适用数据日期

- 普通手工首稿按明确指定的截至或本版实际证据截至成稿。在本地证据分别记录报告日、完整截至及其时区、实际观察时间。只使用在本版截至前已取得且适用报告日的证据；预计发布和未来观察不得作为事实，未取得项留为 `UNKNOWN`／待核。
- 普通读取沿用已确认并记录的现行截至，包括历史按 08:30 封存的日报。晚到请求、跨日恢复或仅改格式均保留原截至。明确指定其他截至的修订才记录新基准、时区、授权与旧基准，并保留原版本。自定义修订后核对是否已确认为现行基准。记录不清时说明待确认，勿以文件名或最新文件推定。
- 历史离线和未指定新截至时间的修订保留原已确认基准；固定证据不足不补取。数小时后取得的证据只可核实原冻结 D−1 目标及原报告适用事实，不把 as-of 或目标日向前滚动，不混入后来报告日专属事实。同日明确的阴性更正（包括推翻旧无匹配、信号或资格）按「同日证据更正」撤回失效事实，不能因沿用基准而继续返回已被推翻的内容。普通读取和本地重排仍零新增行情／付费请求，不启动轮询。
- 定时、手工、历史离线及修订都按品种的实际市场独立判断，不以股票休市否决整份日报。手工读取不启动取数；明确要求的手工修订仍受适用数据日期、授权及费用门槛约束。历史离线只用固定证据，不用今天的日历状态或后来发布的数据替换历史事实。
- 定时日报以该报告日及其计划时点为证据基准。按当时适用的市场日历、日界和已核实的供应商发布时间规则，分别确定并保存该报告日应使用的榜图日期或可接受版次、各来源及品种应有的数据日和核验依据。恢复时沿用已核实的适用范围。尚不确定时记 `UNKNOWN`。实际观察或取数时间只记录何时取得证据。迟到的原日报日证据可以使用，后续报告日专属的榜图或行情不能替代。
- 历史或修订报告用该报告确认的截至时间（含时区）。按交易所当地交易时段和已核实的发布时间规则，取不晚于报告日 D−1 的最近收盘交易日。连续市场目标为 D−1；核实供应商日界用于解释来源，不以发布延迟把目标回退。台北报告日不等于供应商数据日，连续市场的滚动 24 小时也不是交易所日线。只有依据明确确认上一数据日仍适用，才可用其数据。若两个报告日各自核实同一闭市市场的数据日或版本适用，按共享账本复用符合条件的响应。
- `getUpdateStatus` 只用于观测实际更新。证据缺失、无法映射榜图版次或无法核实发布时间规则时记 `UNKNOWN`，不按日历日、最近响应或更新时间猜测。榜图用图面日期或可核实日期的版次匹配预期榜图；大类和每个品种的必需行情输入须匹配各自适用的预期数据日。只有已核实某日期适用时才可继承榜图日期。已知但不符的实际日在私有证据中如实记录，并给出预期日期和原因。受影响的旧日事实可明确标历史及实际日期，但不能用于当期新仓资格；不明身份、无效/未来日期仍遮蔽，不用旧图、替代榜或顺延大类填补目标缺口。

### 手工补取 BTC 现货强度

- 在明确要求的手工修订中，先复用该现货标的、实际市场和适用数据日的有效 `trendStrengthLocalCurr`。只有缓存及已完成响应均未覆盖，并且 Ray 已明确授权本次单笔补取及适用费用时，才用既有 `getTickerSnapshot` 路径请求授权字段及必要的身份、市场和 `asOfDate` 返回字段。两项仍按「双强度字段选择」分别检查；若本次单笔授权仅覆盖同品种字段，不能据此扩大为全局字段或增加费用，未获准的全局缺项保留 `UNKNOWN`。仍要按共享账本取锁、查重及落盘。已完成但暂不可取、可能已发送、扣费未明或覆盖无法核实时按账本记 `UNKNOWN` 并停止补发。普通读取、离线成稿和只改格式继续用本地证据。

## 核对与筛选

新版日报展示完整独立母榜中 ≥80 的全部做多类与 ≤20 的全部做空类，含边界及零分；旧版按原头尾各两席读回。保留入选大类及缺项，不以交易资格顺延替换。根 `纪律.md` 的「没有可交易标的则顺延」适用于 Ray 手工选择交易池，不是日报榜图席位规则；手工交易池选择不改写官方报告。本文「观察仓名单」指逐只满足新仓条件的观察候选；「大类自身特殊信号观察」仅记录该交易品种自身事件，不表示已取得观察仓资格，也不自动产生「应建观察仓」标记。两者都不代表实际持仓或执行交易。止盈后加仓规则由根 `纪律.md` 维护，日报不另定策略。

1. **选大类。** 核实官方金融资产组的完整母榜、组尾、每行数据日和版次，区分其他分组。需新取母榜时按「视觉取证与行情费用」先读取可见页面，只对允许补取的缺项考虑 API；纯视觉、离线和零取数复用不发 API。新版按 ≥80／≤20 筛选，组内排名按各方向强到弱／弱到强顺排，原页次序处理并列。独立母榜未知时不能从已报类或信号名单重建完整预期，更不能补造来源。先保留可用报告并标待核。以方向信号榜交叉验证发现交集，归属缺口按同类合并核实；没有交易标的、无信号或缺证均不换类。旧双席仅兼容历史报告。
2. **核对标的证据。** 使用离线输入或既有授权路径取得的分组、身份、经济敞口、覆盖和行情证据。来自 #512 的可用证据可补充，采用其已经核实的事实；日报可独立成稿，不依赖 #512 的文件格式或额外发现。在每个大类内按市场、品种及经证实的标的身份和适用数据日去重；跨类只复用行情，不删除各类有据归属的条目。核对适用市场预期日期及标的自身的当期 `tickerLabels`。有前温度或当前温度时，按字段原件核实后保留。在私有证据记录直接、反向或代理的敞口及其出处，保留已核实的关联和局限。股票、1 倍 ETF、期权都必须有自身信号。标的自身信号缺失时，货币、指数、ETF 或期权底层资产已有的信号只能作为明示归属的背景。期权只列可用标的代码和市场及自身信号，Ray 手选行权价、到期月和张数。
3. **记状态和资格。** 每条私有证据行用下表的具体状态，保留已核实的身份、日期、敞口或信号。缺失字段标 `UNKNOWN` 并注明缺项。「证据不足」仅统称表中后六种状态。只有「已触发」且已核实符合交易资格的标的可列入观察仓名单并显示「应建观察仓」标记。信号已核实、资格待核时写「部分待核」，保留已知信号并点明缺项。信号已核实且已明确不符合资格时，保留「已触发」、数据日和标的自身标签，另写「开仓资格：不符合」及具体原因。

| 标的状态 | 判定 |
| --- | --- |
| 已触发 | 身份、敞口和数据日已核实。做多带当期自身「温转热」，做空带当期自身「凉转寒」。 |
| 核实后未触发 | 身份和日期相符，信号字段一致，未出现该方向的开仓信号。 |
| 信号冲突 | 同一标的同一适用日的已声明信号事实与原件不一致，或已核实的信号证据相互矛盾。 |
| 日期不符 | 必需数据日过期、超前或缺失。写明实际日和预期日。 |
| 已核实无匹配 | 适用范围内的趋势动物查询成功完成，证据确认没有与已核实身份完全匹配的结果。只说明该查询的结果。 |
| 敞口未核实 | 标的身份或经济敞口缺少可核实的出处。 |
| 部分待核 | 保留已证实的事实并点出仍缺的字段或资格证据。 |
| 未查询 | 写明因覆盖或费用而跳过的范围。 |

4. **计算方向名次。** 每个大类对应一个收藏夹分组，例如「V3-美元」。用该组可比成员的标的自身 `trendStrengthGlobalCurr`（记为 G）。多头名次为 1 加组内 G 严格较高的标的数，空头名次为 1 加组内 G 严格较低的标的数。私有名次表中同名次按代码字母序排列。按各成员适用的数据日和同一比较口径核实 G 与组员身份。可比成员即使未触发或明确不符合开仓资格，仍计入组内名次。分开标记已收藏成员与拟加入标的。拟加入标的若有经核实的自身 G 且有可比组员，可标明相对已核实组员的参考位置，不能把它计为已有组员或把参考位置写成正式组内名次。标出分组、数据日、计入范围和漏项；已经能计算的名次须注明其仅适用于可比范围。缺少必要数据时保留已知事实，名次标 `UNKNOWN`。小程序 0–100 页面整数的分位和舍入规则未公开。
5. **核对观察仓名单及收藏建议。** 在私有证据中记录观察仓名单。A 股股票即使自身做空信号已核实，本期也不符合做空开仓资格。生成观察仓名单之前就从做空候选中剔除，私有证据行写「开仓资格：不符合（本期 A 股股票不列做空新仓）」。资格根据实际交易标的的市场与品种核对。另行核实的期权和其他市场代理按各自的身份、资格及自身信号判断。

   每类经证实且通过父类开仓核验的合格直属标的全部列入观察仓名单，不限数量，不因强度并列剔除。逐只核实同版直属路径、平台身份、代码、市场、品种、实际交易资格、适用数据日及标的自身已核实强度与当期方向标签。做多强度 ≥80 且带「温转热」，做空强度 ≤20 且带「凉转寒」。标的前温度和当前温度均可省略。资格或信号缺证者单列待核，不能用大类、底层或代理信号代替。每类名单按自身 G 多头从高到低、空头从低到高，同值按代码字母序。以成分页原件核实标的强度时，在冻结证据中保留 `class_page_evidence` 的核实状态与原分数。强度缺证或未达到对应方向门槛的行留在原始观察记录中。私有方向名次或参考位置继续保留，名次和比较范围缺项不构成数量限制。

   原始成员、独立筛选预期和实际日报名单分别保存。每类独立对照集合、归属、信号、顺序与标记，逐项记录遗漏、多列、错标或错序。同一标的在多个入选大类均有经证实的归属时各类独立展示，同类同身份只列一次；重复展示不代表重复建仓，也不改变仓位和账户规则。已证实的关联新仓沿用自身资格及信号核对，不能冒充直属或挤掉直属名单。成员结果完整且无合格者时写「已核实无合格直属标的」；覆盖、分页、身份或资格未全时写具体待核范围，不能写成完整空结果，也不阻止已知合格者展示或当日成稿。无可入列候选但未完成核实时记「当前证据无可列候选」，保留已核实信号。实样未取得、分页未全或版次无法对应时，真实下钻验收保留待核；合成用例不能代替实样。收藏建议及分组理由留私有证据，必要时在会话请 Ray 手工添加，不改变成员身份和资格。分列来源事实、计算名次和按纪律得出的判断。

6. **核对大类自身的观察。** 在本报告版本全部已核实入选大类内，核实大类本身是否就是可交易品种，记录大类与标的的直接同一关系、实际市场、适用数据日、自身当前温度和当期特殊信号。固定版本纪律中的自身特殊信号已确认（如「开香槟」「上天台」或「反抽警报」）且其余必需事实齐全时，在该大类下列观察卡，无需满足新仓触发、开仓资格或组内名次条件；这类观察本身不产生「应建观察仓」标记。沿用特殊信号逐项核验。由底层现货、父类、成分、指数或代理传来的信号均不能证明标的自身有事件。不凭简称或名称相同确认身份，不把期货放入本期。自身事件有明确阴性且事件覆盖完整时记「核实后无观察」；身份、日期、当前温度或事件仍待核时记录缺项。有至少一项独立确证事件时，其他事件待核不妨碍展示已证实事件。同品种强度缺失不撤销已证实的观察。单独记录大类自身特殊信号观察及观察仓资格结论，止盈及警报事件只作为观察事实，不产生开仓、持仓或订单动作。

### 关联品种的查询状态

- 仅对已核实身份、市场及所属入选大类关系的已知关联交易品种列查询状态。趋势动物查询成功完成，目标、范围和版本适用于该报告日及截至时间，且完整结果（含所有相关分页）确认无精确匹配时，记「已核实无匹配」，显示「查不到」。旧证据只记「平台未覆盖」时，回查原查询是否满足相同条件。
- 查询失败、未查询、分页未完成、结果未定、版本不适用或查询证据矛盾未解决时，在私有证据按实际情况记 `UNKNOWN` 或未查询，并对具备上述已核实身份及归属的品种显示「待核」。身份或归属未核实的品种仅留私有证据。若已有无匹配证据仍适用且未被冲突证据或更正推翻，保留「查不到」。查到精确匹配、身份或组别有更正、或旧证据不再适用时，按「同日证据更正」重新判断。
- 「查不到」和「待核」仅表明查询结果状态，不推定趋势、信号、交易资格、强度或名次，不产生「应建观察仓」标记，也不限制观察仓名单数量。独立满足观察仓资格或大类自身特殊信号观察条件时，按核实结论展示同一张卡。

### 标的字段来源

- 为用于前温、当前温度、标签、G、同品种强度与特殊信号的每条实际记录分配简短、易读的私有证据编号，例如 `R17`。将编号与脱敏本地文件的固定版本及文件内的精确记录位置一并保存，例如数组下标或记录键。核对记录对应的标的身份、市场、实际数据日和字段。即使同一标的同一天，来自不同记录的字段也分别引用各自的编号。仅当同一条记录确实支持多个字段时才共用编号。
- 复用已有编号，同版复验、只改状态及合并其他市场时保持编号和记录对应关系。改用新版本的记录时分配不同编号，即使字段值相同。保留旧稿及其证据索引，已用编号不改绑、不回收。编号不依赖当前报告的行序、市场检查顺序或显示名次。
- 字段或可核实的源记录缺失时，对相应字段或来源标 `UNKNOWN` 并说明缺项，保留其他能核实的字段。无法核实来源的字段不用于确认信号或计算名次。无标签也须有相应记录，不能把缺失标签写成「无」。只依据现有脱敏证据，不按代码与日期猜测来源，不为补编号调用供应商。本技能可用已有文件形式记录对应关系。
- 特殊信号逐项核实。现有记录中的标的自身当期事件标签、事件专用布尔值或其他经核实的事件字段均可作证。确认字段含义、标的身份、市场和数据日，再记录每项事件的结论、实际字段和对应证据编号。开仓事件仍须符合「核对与筛选」的转换与标签证据。单凭温度变化或任意供应商标签不能确认特殊事件。遇到缺字段、覆盖未证实或同一事件证据冲突时，将该项标为 `UNKNOWN`，保留其他独立确证的事件。空或缺失的 `tickerLabels` 只说明标签证据的状态。只有完整覆盖及逐项阴性证据支持私下判为已查无事件。缺项不触发付费补查或猜测字段。
- 所有可查标的的同品种强度采用该标的自身、同市场同数据日及 0–100 同资产类别比较口径的原值。BTC 现货只采用已核实匹配的 `trendStrengthLocalCurr`。核实并记录实际字段、比较口径和证据编号。数值 0 是有效原值。缺值、非有效数值、口径不明或相互冲突时在私有证据标 `UNKNOWN`，保留其他独立确证的事实。榜图组分数、名次、代理分数及 `trendStrengthGlobalCurr` 都不能代填。同品种强度不参与分组或方向名次。新仓筛选优先使用已核实的 `local_strength`，仅在该字段及其证据均未出现时使用已核实的 `strength`。做多门槛为 80–100，做空门槛为 0–20。应采用的强度缺失、撤回、无效或冲突时，不确认新仓资格。

## 生成阅读 HTML

### 版式与展示白名单

阅读区域使用结构化展示槽；新增标题、段落、标签、徽章或说明，必须先获得 Ray 对实际措辞及位置的明确批准。维护者不得先改模板或测试基准再补批准。`test_reader_approved_expanded_class_and_card` 的 v1 合成展开类／卡片 DOM 契约固定文字、标签与顺序；更新此契约同样需要上述批准。输入自由文本及私有裁定没有自动发布路径。

- 使用已批准的整卡黄绿样式及三列行情／双强度、独立信号行。每卡只显示一个「行情截至」实际日；仅实际早于已核实目标时显示「待更新 · 等目标日」，否则日期不明或异常显示「日期待核」。绿卡「本期最新」只证明行情日期匹配，不代表信号、观察资格或报告完备。日期依据显式 data_date 与原报告日适用日历证明 collection.target_evidence；沿用已核实目标并独立校验，不从抓取时刻或今天推断。缺日历证明的旧输入可读但用黄卡待核；逐字段日期与技术诊断留私有。保留历史遮蔽规则，不用黄色卡旧值排序或恢复资格。正式入口无样稿切换控件。

- 使用 [V1 阅读模板](assets/report.html)和下述渲染入口。页首标题显示「趋势动物观察报告」及唯一一处实际报告日；其下仅显示总体状态及下次核实或确认时间，不公开集中待查清单。目录锚点依次为做空、做多、模拟盘、凯利胜率。保留页首、做空及做多面板、逐类展开行、大类直属／趋势动物里面能够查到／相关的标的三个区块以及模拟盘持仓。各方向首个大类默认展开。读者版移除实盘目录入口、实盘持仓区及凯利实盘占位。模拟盘持仓缺少证据时显示「未接入」。完整母榜已核实时，凯利显示全宽可横向滚动的七列表，顺序为资产大类、确认轮次、有效收益率样本数、胜率、平均收益率、盈亏比、Kelly。首列各大类直接展开且初始折叠。六项统计始终在大类汇总行，展开后在该行下方显示七列通栏的「模拟单明细」。已核实且仍持有的开仓显示标的、已成交数量与均价、订单状态、未结算状态、原报告日和版次。无可展示的模拟单明细时显示 `—`。没有已核实的完整母榜时，凯利显示「未接入」。本地现行报告以 `YYYY-MM-DD.html` 命名；云端首份为同名，新的正式修订依次使用 `YYYY-MM-DD-v2.html`、`YYYY-MM-DD-v3.html`。同版持仓刷新沿用该版最新经主机核实的路径。只有单张标的卡片的视觉可独立调整，其余版式改动需 Ray 明确批准。
- 新版各方向保留全部阈值入选大类；旧版保留头两席或尾两席。展开行的「组内排名」是该大类在做多或做空面板中的方向席位，新版使用 `01`、`02`、`03` 等方向序号，旧版保留原席位。榜图全局名次及标的组内名次各自留在私有证据。展开行的「强度」只取大类榜图原值，标的自身强度填入对应卡片。榜图来源及版次保留在私有证据；大类实际日期放本类展开区，覆盖缺项留私有。缺失的大类日期标「待核」，缺失的大类强度标 `UNKNOWN`。保留没有合格标的的大类。无法确认席位时保留其他席位；空面板只显示原有固定空状态。
- 每个大类固定显示三个独立区块，顺序和标题为「大类直属」「趋势动物里面能够查到」「相关的标的」，空区块也显示标题和简短缺项。仅列身份和本类关联有据的标的。按本类同版小程序下钻路径核实的直属成员放第一块；其余已精确匹配同一市场、同一品种的平台标的放第二块；其余有据关联标的放第三块，并分清已完成查询无匹配与尚待核实。直属优先于平台可查，平台可查优先于其他关联；同类同身份只出现一次，直属不在后两块重复。大类本体、名称相同或旧列表位置都不能证明成员关系。缺强度或日期不适用不等于平台查无匹配。
- 筛选阶段逐类核实成员、平台精确匹配和自身观察仓资格，分别留证。跨类已有成员关系各类保留；观察仓资格独立于区块分类，不因平台可查而自动获得。候选、观察及其他有据标的统一用 `li.asset.reader-card`。各区块用标的自身全局 G 数值按多头从高到低、空头从低到高排序；缺值置后，同值或同为缺值按代码排列。任何标的的同品种强度均不参与全局 G 排序。同时满足观察仓资格和大类自身特殊信号观察条件时只显示一张卡，两项依据分别留在私有证据。
- 查询范围、分页、整类覆盖及资格理由只留在私有证据；不发布 `coverage_note`、旧 `direct_partial_note`、区块自由说明、卡片 `reason`、信号来源附注或强度 `*_reason`。缺页仍保留已核实卡片；覆盖与资格核验规则不变。
- 每张卡有显式证据时显示「直属」「趋势动物可查」「应建观察仓」文字标记，再显示「代码 · 名称」、标的自身「当前趋势」「特殊信号」「全局强度」「同品种强度」。「当前趋势」取标的自身当前温度。「特殊信号」只列标的自身当期已确认的事件名称，按首次出现顺序去重，用中文逗号「，」分隔。完整适用证据确认无事件时写「无」；缺失、尚未核实或被遮蔽的事件显示「待查」，已有独立确证事件仍保留。旧版已核实展示投影兼容读取。查询或事件覆盖的缺项及原因按已有规则记入私有证据，查询状态仅在原有字段显示。「无」表示本次证据确认无事件，不替代交易判断。止盈事件不能当作开仓触发。每张卡并排显示两项强度：全局强度用 `trendStrengthGlobalCurr` 原值，同品种强度用 `trendStrengthLocalCurr` 原值，各加 ` / 100`，保留零及原精度。两项独立，任一缺值显示「待核」，原因留私有，另一项仍照常显示。趋势缺值也显示「待核」。已核实值不换算或舍入。市场、日期、原始字段、范围和取舍按原规则保留在私有证据。
- 新仓、观察、品种资格及关联理由留在私有证据，不追加到阅读卡片。信号榜来源、标签来源、数据日依据及 2% 资格解释也留私有。日期不适用时停用该行情值，在私有证据写明实际日和预期日。
- 身份及关联已核实，但只适用查询状态的品种使用 `lookup`。完整适用查询已确认无精确匹配时，用 `miss`，趋势和强度显示「查不到」。查询失败、未查询、未确认后续页或仍待核时，用 `pending`，趋势和强度显示「待核」。查询结论不证明信号不存在，含 collection 的查询卡信号显示「待查」；旧版已核实展示投影保留兼容。查询来源及原因只留私有，不在卡片追加段落。每个查询状态卡按本类已核实归属进入第一块或第三块；没有精确匹配证据不能进入第二块。部分响应或其他证据足以独立确证事件时，通过有据的普通卡、观察卡或新仓卡呈现该事件，保留其他缺项。
- 版式和字段以模板为准。静态目录可链接页内锚点。正式 HTML 仅包含白名单内容，禁止脚本、外链、外部资源、任意 HTML 片段、隐藏数据、纪律或费率附录、费用、证据编号、路径及账户信息。落盘、交付和已有授权的同步前核对全文件、四处目录锚点、展开结构、各区适用的「未接入」及白名单字段与证据的一致性。校验不通过时不得交付。

### 固定渲染入口

定时、手工、离线、修订及同日复用核对都调用同一版本的 [渲染器](render_report.py)。先将适用于请求报告日和截至时间的已核实事实筛为下列 JSON。生成可用报告不要求任何组或行情字段达到覆盖门槛。JSON 只放获准显示的值和下述私有分类字段，保存在现有授权的私有目录，不同步。

渲染器只创建新文件。产出验收件时，`new_html` 使用登记目标同目录下尚不存在的临时路径。用正常入口成稿并核对完整文件后，重新核对目标归属，将成稿原子移至登记路径。替换仅限已核实属于同一归属、且已有写入授权的验收 HTML。成稿或核验失败时保留旧文件；目标意外出现或身份不明时停止写入。正式读本、冻结输入和其他归属文件均不作为替换目标。

```sh
python3 "$skill_dir/render_report.py" "$verified_json" "$new_html"
```

验收已有正式日报的完整阅读版时，使用同一入口回读已认证的成稿。

```sh
python3 "$skill_dir/render_report.py" "$verified_json" "$new_html" \
  --report-revision "$verified_revision" --verified-reader
```

该模式按版次、摘要和现有主机回执核对完整阅读文件。核实同版最新展示时使用其
实际刷新时点，否则使用可验证的冻结原件及其截至时间。保留正式「可开仓」、
「观察中」和模拟盘持仓展示。主机刷新和已核实历史读取共用新版布局，移除实盘界面，
以同一规则重算模拟盘凯利。冻结原件、既有摘要和历史交付字节保持原样。没有可核实的
完整阅读文件时退出，不从投影拼作正式阅读版。此入口只生成新的离线文件。

普通逐日生成、评估及确认使用本版 `reader-projection.json` 路径。程序自动读取
同目录的 `selection-draft.json` 与 `visual-observations.json`；无需额外开关。
草稿的 `sources.visual` 必须为 `_evidence/<报告日>/<版次>/visual-observations.json`，
`source_sha256.visual` 须匹配原文件。修订可沿用同报告日的旧版来源标识和原摘要；
只读取当前目录的固定文件，不将来源标识当任意文件路径打开。`field_refs.labels` 指向 `field_records` 中
精确的 `stock_details[i]` 原记录；以投影已有的同身份、市场、品种、版次和适用
日期的温度证明交叉核实。只提取逐只已核实的事件名称，不把「市值龙头」等
普通标签、榜名、温度或观察资格转为事件，也不推定前温或交易许可。
独立已核实自身事件即使缺少前温仍显示；缺项保留待查，冲突报明确错误。
渲染后程序核对实际特殊信号单元格，阳性不能静默丢失。历史或独立投影仍兼容；
从普通逐日目录复制输入作离线核对时应保留以上同版兄弟文件，不能只复制投影。
现有封存版不覆写，修订须新建目录，保留来源编号与摘要。


`skill_dir` 为核对过版本的技能目录，`verified_json` 为明确选定的 UTF-8 输入路径，`new_html` 为已存在的私有目录下尚未使用的候选文件路径。渲染器只读输入、适用的留存证据和同版模板，生成一份 UTF-8 HTML。它转义所有新增动态文本，展开并移除模板节点和插槽。已有路径返回非零。需要替换现行日报时，先核对候选，再按下文的锁、归档和原子替换流程处理。

- 可选 `paper_entry` 只接受模拟开仓技能 `status` 输出的已核实脱敏结果。定时、手工、复渲染和离线入口须从所选日报的独立核实记录（`report-verification.json`）取得已核实的版次，并在渲染时用 `--report-revision "$verified_revision"` 传入。若用 `collection.py confirm` 核对本轮正式报告，传入相同参数。缺少已核实版次、版次不符或报告日不符时显示「未接入」。只显示标的、已知处理状态、简短原因和已确认数量。账本、账户身份和订单号保留在私有目录。旧输入照常显示「未接入」。
- 模拟盘凯利只读取私有冻结目录内与版次、日期及摘要相符的投影、选股证据及完整金融资产母榜。保留混合行数据日的完整母榜，逐笔独立核实开仓归属。离线渲染按冻结截止时间核对；回读同一版经主机核实的最新展示时，才可使用其真实刷新时点。母榜观测必须在该时点或之前。持仓、委托及原审批按既有状态和归属核实，仅公开展示白名单。
- 新版发布时，日报冻结当期经核实的纪律版本。各大类汇总从正式执行记录纳入截至阅读时点、归属同一纪律版本且已实证归零的历日平多轮次，以开仓及退出累计成交金额计算费前结果，不等待费用导入。展开原大类可查看按原纪律版本分开的费前轮次及收益统计；已核实净结算仍为独立事实。当天无持仓或无平多取证时仍读取。跨软件发布保留同一纪律版本的样本。不同纪律版本各自计数，原纪律无法核实的轮次留待核。旧版认证报告沿用原范围。其他模拟样本继续按原冻结报告范围计算。确认轮次含零收益；有效收益率样本数须有正且已知的收益基数。部分、未知、归属不符或未实证归零的平多轮次不计入；累计回执、刷新、跨日报和费用导入不重复计数或重算费前结果。其他模拟样本及旧版认证显示保留原结算口径；所有证据以所用时点为限。已核实零笔才显示 `0`，无法核实的指标和未取得的明细显示 `—`。
- 同一已核实原开仓回合的全量卖出和持仓归零，在后续修订仍显示「已平仓 · 卖出 N 股 · 剩余 0 股 · 平仓日期 YYYY-MM-DD」。无当期计划时从冻结行回查；当期计划没有新退出委托时仍回查相同原回合。普通读取、正常主机刷新与 `--verified-reader` 离线完整阅读共用认证执行证明，不因计划或重复刷新复活「待平多／退出待核」。须核对原模拟账户、头寸及标的身份、原开仓与累计卖出、归零水位和阅读时点。只有代码或数量零不足以认定平仓；部分、未知、错配账户、重新开仓和不同回合不得冒用。旧报告原件及旧显示摘要保留可验证；不得用较晚成交回填较早时点。
- 凯利明细逐笔显示已核实名称（缺证只用已核实代码）、数量、加权买入／卖出均价、开平日期、费前盈利／亏损／持平金额及该笔收益率。开仓日期只由原累计成交的认证提交与首次终态观察等证据确认，不以较晚持仓快照或计划日代替；无法证实准确日期时只列「来源」日期或省略开仓日期。亏损金额用正的绝对值，收益率保留符号；例如 400 股、43.69 买入、42.41 卖出，费前亏损 512.00 CNY、收益率 -2.93%。费用和净结算仍独立。仅当明确的原始样本身份集合完全相同且只有一个纪律分组时，省略与大类汇总重复的纪律统计行；不能比较四舍五入后的数值来推定同一总体。多个纪律或不同样本总体各保留统计摘要，旧纪律继续独立分组。
- 根对象必须有 `date`（实际报告日，`YYYY-MM-DD`）。可选 `board_date`（经核实的榜图日，同格式）、`board_version`、`short`、`long`、`short_note`、`long_note`。方向数组缺省为空；自由说明留私有，不复制到空面板。
- `threshold-v1` 的阅读方向区从 `collection.parent_board` 取已核实的金融资产母榜行。母榜来源、版次和实际带时区观察时间须绑定报告截至。无整榜统一数据日时可以保留 `board_date: null`。同名行须唯一，数值只取该行已核实的母榜强度。冻结已核实的官方补缺行可按同一规则进入母榜投影，沿用实际来源和观察时间。部分母榜只显示有逐行来源的阈值行，省略组内排名。完整母榜可按强度重建排名，空缺市场、行行情日或标的成分不影响已核实分数的展示。空头 ≤20、多头 ≥80，零值和边界值有效。按原方向和原类身份复用成分与证据；原路径和模拟盘裁定继续使用冻结投影中的位置。
- 大类卡片折叠时在强度旁显示「更新日期 YYYY-MM-DD」。先保留同一大类母榜行的实际 `row_date` 及已核实市场键 `market`。详情页确认该类自身的「更新日期」时，在同版 `collection.class_update_dates` 记录 `{name, state: "verified", version, source, observed_at, update_date}`。名称须与母榜行相同，版次为当版 `board_version`；从「更新日期」下方的绝对日期转为 ISO 日期，并保留原件及实际带时区观察时刻。新详情证据只影响时间范围包含该观察的版本，详情分数或页面底部时刻不代替母榜分数或类日期。日期缺失、冲突、无效或超出证据日期范围时显示「行情日待核」。已核实日期早于该类市场经本报告日历核实的适用日时才加「待更新」。
- 每个大类有已核实的方向席位 `seat`（整数 `1` 或 `2`，同一方向内唯一）和 `name`，可选 `code`、`board_strength`、`direct`、`searchable`、`related`、`direct_note`、`searchable_note`、`related_note`、`coverage_note`、`direct_partial_note`。三个输入列表缺省为空，旧 `direct` / `related` 仍可读取，但数组位置不是成员或平台匹配证据。渲染器汇总输入后按显式核实字段执行三块分类、优先级去重和方向排序，不代替业务核验。各说明字段留私有，不作为阅读文字。
- `coverage_note`、`direct_partial_note`、各区块 `*_note` 与方向 `short_note`／`long_note` 可留在输入作审计，但没有阅读 HTML 输出槽。空区块及空方向只使用模板原有固定空状态。
- `direct_partial_note` 只用于非空直属区块的已确认部分覆盖情形。只填一句经核实且可公开的范围缺口，渲染器转义后放在全部三个区块之后。省略、空文本或纯空白时不生成说明；直属为空时仍用 `direct_note`。迁移旧稿时回查有效证据，将公开短句提炼到该字段，不复制私有日志。例：`direct_partial_note: "部分直属成员已核实，后续页待核。"`。此说明不撤销已核实资格，不承载交易指令、费用或账户信息。
- 列表标的有 `code` 和 `name`，可选 `trend`、`strength`、`local_strength`、`strength_reason`、`local_strength_reason`、`reason` 和 `lookup`。`strength` 只投影已核实的全局原值，`local_strength` 只投影已核实的同品种原值；二者均接受 0–100 数值或保留精度的数值文本，也兼容 `"90 / 100"`。缺项用省略、`null` 或 `UNKNOWN`，各显示「待核」；对应 `*_reason` 只留私有，阅读值仅显示「待核」，不附长解释。不得放日期、证据编号、费用或私有日志。旧 `strength: "同品种 6 / 100"` 仅归同品种列，不是全局值或全局撤回；归并前也按此语义判定字段是否提供，不能因原键名为 `strength` 而阻止另有有效证据的全局值。来源行的旧前缀同样只支持同品种字段，仍须该字段独立核实；显式全局 `null`／无效值或全局字段证据撤回仍阻止恢复全局值。显式 `local_strength: null` 优先，不能从旧文本恢复被撤回的值。`lookup: "miss"` 与 `"pending"` 仍分别遮蔽趋势及两项强度为「查不到」或「待核」，事件待查（旧版无 collection 的已核实展示投影兼容），不公开旧字段说明。已确认匹配但日期不适用时，不填 `lookup`；停用相应旧行情及强度，保留匹配标记，各项填缺值和原因。
- 新标记只接受显式布尔值：`direct_verified: true` 表示已按同版小程序路径核实属于当前大类的直属成员；`platform_match_verified: true` 表示已精确核对同一市场、同一品种的平台结果，与强度和观察资格无关；`watch_eligible: true` 表示逐只核实身份、市场、品种、归属、适用日期、交易资格和当期自身开仓标签后满足观察仓条件。标的前温度和当前温度均可省略。缺项、不符或未触发时省略或 `false`，文本 `"true"` 不成立。查询状态卡不能带观察仓资格。在 `threshold-v1` 中优先核验已证实的同品种强度，未提供时使用已证实的全局强度。强度缺证、撤回或未达门槛时撤销观察仓资格，已核实的显示字段仍可展示。旧列表位置、事件、大类自身观察或 HTML 标记不能推断这些字段。直属及可查标记也显示在已核实但不满足观察仓条件的卡片上。
- 为同类重叠去重，投影私下提供非空 `market`、`instrument_type` 和代码，以及已建立的 `instrument_id`。ID 可为非空文本或非负整数（含零）；整数 `1` 与文本 `"1"` 归一，布尔、浮点和复合对象不能作 ID。同市场、品种和代码只有一个已证实 ID 时，缺 ID 的同代码记录可归到该 ID；有多个矛盾 ID 时，不猜测缺 ID 的记录属于哪一个。不同市场、品种、明确币种或矛盾 ID 不合并；缺市场或品种时不按名称或裸代码合并。提供币种用私有 `currency`，缺币种不推定为某币种。ID 和代码仍是不同命名空间，只有上述唯一 ID 证据能连接。跨类独立处理。优先保留高优先区块的证据行，不从低优先重复行复制观察仓资格。身份、私有核验材料和证据编号不写入 HTML。
- 成稿者在设置 `platform_match_verified: true` 前，必须私下逐项核对精确标的身份、实际市场、品种、报告截至时点、适用数据日和版本，并保留来源。同组待归并的记录必须属于同一适用报告范围；日期或版次不适用的阳性不能作为匹配证明。私有 `lookup_scope` 可填经核实的适用范围文本（例如报告截至时点＋数据日＋版次的稳定表示），仅用于比较，不进入 HTML；若使用，所有参与身份查询核对的重叠记录均须填写一致的值；只有 `lookup: "miss"`、`lookup: "pending"` 或 `platform_match_verified: true` 代表此类查询证据，单独的行情／事件记录不因带有或缺少范围字段而成为身份查询结论。全部省略时，仍由成稿者保证同组投影已按同一适用范围筛选，不能把省略字段当作免核验。旧字段和新范围文本都不能代替原始来源。
- 同类精确同身份的去重只固定区块优先级，不丢弃兼容的已核实平台匹配事实：保留的一张直属卡可同时显示「直属」和「趋势动物可查」。只有身份和适用范围一致时才归并该阳性事实，不盲目复制低优先记录的行情；趋势、事件、理由及观察仓资格始终不迁移，只有下述逐字段核实的两项强度可在显式选择下归并。首选记录的 `lookup: "pending"` 不是查无匹配证明；存在兼容的已核实匹配时解除查询待核状态，但清除原先被此状态遮蔽的行情、事件和观察仓标记，只显示行情字段待核。不得因解除遮蔽而激活旧 `watch_eligible`。
- 强度证据可能分散在直属成员记录及已核实快照。优先在私有证据筛选阶段按各字段实际来源、同一精确平台身份、市场、品种、币种及适用数据日／版次整合到首选投影，再交渲染器；不能因去重只保留成员记录而丢失已核实强度。没有独立核实的行情不能靠平台阳性身份自动补齐。
- 若必须传分散投影，可显式启用仅两项强度的可选归并：首选行 `strength_scope: {"data_date": "2026-11-20", "version": "v1"}` 声明已核实适用于该报告截至时间的实际数据日及非空版次（不是报告日或猜测的最新版本）。每个来源行私下用 `strength_evidence: {"strength": {"state": "verified", "data_date": "2026-11-20", "version": "v1"}, "local_strength": {"state": "verified", "data_date": "2026-11-20", "version": "v1"}}` 逐项声明对应行原字段的已核实证据；只核实一项就只填该项。声明须指向已保存的真实来源，不能从卡片或匹配标记推定。来源还须有 `platform_match_verified: true`、与首选行相同的显式平台 ID、市场、品种及币种，且没有查询待核／无匹配；仅代码别名不授权迁移强度。缺少该可选契约的旧输入沿用原显示，绝不自动复制重复行行情。这些私有字段不进入 HTML。
- 每项独立归并：缺字段可以补；显式 `null`、无效原值、撤回或来源失效不得当作单纯缺字段。首选行仍有效的独立原值不因另一行缺项而丢失。来源字段只有证据日／版次严格等于首选 `strength_scope` 且 `state: "verified"` 才能参与；异日、异版、缺核实或未决来源不采用。当前同范围撤回用该字段证据 `state: "withdrawn"`，将该项置待核；首选字段自身证据不适用或已撤回同样不恢复旧值。两条可用证据数值不一致时该项待核，另一项独立保留；绝不平均或按输入次序选值。同数值保留首选精度，否则按最长原数字文本、再文本顺序稳定选同值表示。只迁移两项数值，不迁移行情趋势、事件、理由、观察资格或其他隐藏数据；首选原有 `pending` 即使身份解除，或身份查询冲突，均不得用此契约恢复行情。
- 同身份的实际身份查询证据同时存在显式 `miss` 与已核实匹配，或这些查询证据的 `lookup_scope` 不一致（包括部分填写、部分缺失）时，不静默选择一个结论。仍只保留一张卡：已核实直属留在第一块，其余取消可查标记后放在第三块，查询及行情显示「待核」，事件待查（旧版无 collection 的已核实展示投影兼容），不显示观察仓资格，冲突及范围理由只留私有。同一记录同时填 `miss` 和阳性标记也按此处理；同一记录的 `pending` 和适用阳性标记可解除查询待核，但同样不能公开原被遮蔽字段。即使没有阳性匹配，旧版 `miss` 与另一范围的 `pending` 也不能维持「查不到」，须显示「待核」；同身份且所有查询证据具有同一非空显式 `lookup_scope`、无阳性冲突时，完整 `miss` 可保留到首选 `pending` 卡：直属仍在第一块，其余仍按原区块归类，两项强度和趋势均显示「查不到」。仅归并查询结论，清除旧待核理由，不迁移别行理由、行情、事件或观察资格；事件仍按原证据规则遮蔽。没有显式范围时不把另一行阴性提升到待核卡；普通行情／观察卡也不因此新增 lookup。含 `collection` 时阴性来源仍须通过完整证明、目标日和身份检查；一张卡可用的证明不能替其他未完成工作项结案。没有身份查询结论的独立行情／事件行不参与范围冲突判定，不能因其范围不同或缺失而隐藏仍有效的首选行情、事件及自身观察仓资格。范围冲突不能用删除范围字段来绕过；须回原证据重新核实。
- 新投影用 `signal_events` 文本数组，每项只填一个通过「标的字段来源」逐项核实的标的自身事件名称。常见例子有「温转热」「热转沸」「寒转冻」「寒转凉」「开香槟」「上天台」「反抽警报」。其他同等确证的事件也使用该数组。定时成稿、手工成稿与同日更正都先逐项核实，再写数组。禁止把供应商的原始标签列表、否定结论、覆盖状态或解释文字直接写入数组。空数组优先于同一投影中的旧 `signal` 文本；含 collection 时只有匹配适用日期、身份和值的完整已核实证明才表示「无」，缺证显示「待查」。
- 有效旧投影若只有 `signal`，渲染器按分号、句号或换行划分独立分句。每句开头允许「已确认：」或「已触发：」。按 `、` 或中英文逗号逐项读取，去掉旧版「（其余待核）」后缀后比对既有事件名称。遇到首个否定、待核、含义不明或其他不能完整匹配的项，停止读取该分句。随后独立分句重新核对。仅用当前仍适用的历史私有证据迁移旧投影。其他已确证的事件用 `signal_events` 重建。最少输入只有报告日，例如 `{"date":"2040-01-01"}`，仍生成完整页面。

### 私有证据

- 用固定版本的 `纪律.md` 做核对，纪律全文、完整榜图和证据原件、收藏建议、方向名次计算、费用、讨论，以及超出展示白名单的字段和技术缺项只留私有证据或必要的会话状态。仅使用留存的只读模拟盘证据制作持仓及凯利展示。禁止在日报读取券商账户，不用持仓做候选筛选，仅按下节识别持仓退出信号；不得报单或把未结算轮次计入收益。
- 在原有 `_evidence/YYYY-MM-DD/vNN/` 保留脱敏输入及实际来源、版本与摘要、各标的实际日期、身份与敞口、温度与标签、资格、可比组及范围、方向公式及名次、并列、未查询及缺项。私下逐项记录事件、全局强度、同品种强度、大类与自身标的同一关系的来源字段及私有编号，并记录观察与新仓结论及去重取舍。无匹配或未核实的关联品种另记已核实的身份、所属大类、查询范围和版本、完成状态、实际结果出处及缺项，引用原脱敏证据，HTML 只列白名单允许的查询结果与简短理由。引用定位到脱敏本地证据的实际版本与记录，保留完整阴性范围及未知原因。按「标的字段来源」稳定复用编号。记录估算、可核实实扣、差额、缓存、未发和待对账请求及其共享账本引用。缺失与待对账金额记 `UNKNOWN`，不得当作零或实扣。既有授权的只读费用对账仅取必要扣费证据，不读取仓位或留存账户标识。禁止把私有证据、旧稿、账本、说明或伴随文件置入阅读文件或同步目录。

### 正式日报的模拟盘证据交接

正式定时成稿器在报告日锁内先保存当期 `reader-projection.json`、`selection-draft.json`、`fees.json` 和已留存的原件。投影与草稿须记录同一报告日和带时区的截至时间。每个新版 `vNN` 使用私有 SOP 所指定的阅读器候选和同一发布的服务源码。通过下列正常入口，在成稿认证前一次写入不可覆盖的 `selection-evidence.json`。

```sh
"$trend_python" "$private_entry_groups_dir/generate.py" --service-dir "$service_dir" \
  prepare-report-evidence "$daily_root" "$date" "$revision" --release "$report_sha"
```

`daily_root` 包含 `reports/_evidence`。读取本版结构化投影和当期证据，逐只裁定「可开仓」与「观察中」。已留存的逐只视觉交叉核实通过本版 `signal-evidence-index.json` 绑定本日报日原始帧。引用本版其他原件时，沿用草稿中原件相对路径、摘要和记录位置。按私有 SOP 把当前版成分页核实记录作为 `--visual` 传给冻结入口。模拟预检与夜间规划交接核验每个标的的原始强度、同版归属和自身开仓标签。可用原件为同版成分页证据、可靠视觉成员记录或原始信号记录。后续观察推翻原强度时，旧证据不得再支持开仓。

「香港ETF → 香港反向做空ETF」下的 `7376.HK` 和 `7399.HK` 可用同版的 `visual-session.json` 和 `visual-originals.json` 核实反向代理。草稿须通过来源路径及摘要绑定两份记录。留存母榜、完整目录、子池页及各自适用日详情帧。冻结入口核对版次、时刻、成员身份和各帧摘要，核对标的强度 ≥80 及当期自身「温转热」，并保留原做空大类归属。模拟委托方向与产品额度按 [模拟盘技能](../trend-v3-paper-entry/SKILL.md#港股反向-etf-模拟审批) 核定，供 Ray 逐项明确批准。

保留每只的精确身份、市场、品种、适用日、所属方向与大类、裁定、缺项和原件位置。已认证的 `trend-v3-paper-evidence/v2` 同时约束分组阅读与模拟盘候选。记录实际 `projection_sha256`、`selection_sha256`、`fees_sha256`、`report_sha256`、截至时间和发布身份，按原流程核验完整 HTML 与上传读回。已经封存的报告只读，修订在新目录重算。正式模拟计划只从当前本地已认证的冻结版本获取候选。交接缺失或不匹配时保留待核，已核实为空与待核分别报告。旧版证据沿用原两席和逐字段核验。后续取得的证据留在其实际版次。适用市场已开盘的项目仍可在该市场交易日内等待新的明确批准。

### 模拟股票多头的清仓取证

先从私有 SOP 的 `generate.py held-exit-targets` 读取截至时点的 V3 模拟股票多头。定时采集按该名单识别持仓市场，即使没有新仓候选也用现有 OpenD 免费只读交易日接口取得 A 股适用交易日。将接口覆盖范围、实际取得时刻、交易日和证据摘要留在本版私有采集目录。再逐只读取趋势动物官方详情或精确市场行。先核对已归属持仓，再找新仓。即使来源大类已退出本日入选范围、该标的不在新仓名单，也检查本标的自身的「右侧结束」「危险信号」和原始温度。明确标签可列为一项清仓。原已核实日报、原成交轮次和适用规则须证明该多头真实归属；普通回调开仓同样适用。当期个股温度明确为「平」独立触发，无需右侧开仓或前一日为「温」。同轮次命中多个条件也只列一次。强度、价格、母榜观察及推定温度均不能代替标的证据。

在本次私有采集目录保留 `held-exit-observations.json` 和对应原始凭证。每项注明标准代码、趋势动物身份、市场、股票品种、该市场适用行情日、实见数据日、实际带时区观察时间、逐项实见标签、实见原始温度及原件相对路径和摘要。每只使用本版取得的独立市场日历证明。缺少适用日历时在受影响持仓保留具体待核原因；页面日期、报告日、券商当前时钟和工作日推算均不能补证。按私有 SOP 用正常 `publish-report` 校验、冻结、归档；只采纳截至时点以前、身份与日期均相符且绑定原持仓轮次的单一来源。缺项、冲突或过期标「退出待核」，保留适用新仓及已有持仓事实。正式报告显示已核实理由、数量和退出状态，委托及结算进度由同版模拟盘执行状态刷新。私有来源、账户和订单号不进入阅读件。历史复用和只读刷新均不执行新采集或交易。

两只特批港股代理产品已有可归属成交时，沿用同版退出取证。分别使用趋势动物原身份 `7376.HK`、`7399.HK` 和富途代码 `HK.07376`、`HK.07399`，品种填 `etf`。已核实的退出条件生成待批准的平多项目。

### 定时日报收藏与热度

原获准正式会话在本版原始输入和各大类候选齐备到可成稿时，先用私有 SOP 的 `generate.py favorite-targets`（参数同 `publish-report`）预冻结正式阅读器裁定。它读取既有模拟盘在截至时间内的已核实仓位，把非零持仓与各类最终「可开仓」合并为本次私有 `favorite-targets.json`。持仓无需位于当日大类。在场观察仓、委托或预选标记不能代替最终裁定或持仓。名单以市场、品种、规范代码和可用平台 ID 去重，身份冲突留待核。

已核实本次定时会话可操作官方小程序时，依据同版视觉 Skill 的「日报收藏页回读」顺序完成收藏和读数，再调用正常 `publish-report`。原首版交付时间、截至基准及现有复查时点继续适用。界面不可用、无适用权限或读取晚于已定截至时刻时，按时发布待核版。在尚有权限的本次定时会话内可继续官方回读，新增成功以精确收藏行为证。若已有同日更晚截至的修订授权，按私有 SOP 独立暂存新版，以 `publish-report --corrects <当前正式修订> --favorite-from <原采集目录>` 读取晚到证据。新版截至须真实已到且覆盖读数。程序核实当前正式前版的冻结清单，并重新裁定新版。目标身份或适用日期集变化时，旧收藏快照不能为新版赋分。原发布版的截至和已归档证据保持原样。普通读取、独立重跑和离线复验只用适用于所选版本的冻结收藏证据，跳过收藏控制与微信操作。

正式发布重新核对本版最终裁定、当前持仓、收藏清单和同版证据，再生成整份 V1 阅读件。每个标的按独立核实的适用交易日验证热度。周末和各市场休市日可能对应不同的前一交易日。页面读数的实际数据日必须匹配该标的已核实的适用日。行情日未知、不符或缺独立证据时留待核。日期核对合格的目标卡片及持仓标的使用各自已验证的「相对热度」「标的热度」，独立缺项显示「待核」，保留趋势温度。持仓热度在第一列标的下方，表头仍为四列。原排序、前述双强度取证、其他卡片、模拟盘计划与批准沿用原流程。当前展示刷新重用与该版绑定的热度。没有同次收藏步骤的历史输入沿用原格式。

正式阅读版以真实、带时区的截至时间核对同版观察。只接纳截至时刻及以前的证据。按报告日求各市场适用日，假期或周末后可以沿用已核实的适用交易日。保持版次、来源和实际时间绑定。模拟盘计划和提交继续按当日授权边界执行。

已有报告标的的官方详情「趋势相对强度」或市场行「市场内」整数可以独立作为「标的热度」，包括观察中卡片。已有收藏版分数按原快照核对。普通离线重放可在正常发布入口使用已留存的官方「收藏夹 / 全部」精确行证明，前提是本次及本报告已归档的收藏操作没有写入意图。按私有 SOP 绑定原行、画面与当版名单。若有写入意图，继续使用写入及回读结束后的刷新证据。缺相对热度不妨碍独立已核实的标的热度。按私有 SOP 保留 `observed-candidates.json` 原行、画面及日期凭证，并在本版草稿绑定它们。普通离线 `render_report.py` 和私有 `publish-report` 都读取同版凭证。证据不符或不足时仍留待核，原开仓资格、持仓和收藏事实由各自证据核对。

### 读取、修订与同步

- 首发、明确要求正式交付的独立重跑和正式更正统一使用私有 SOP 的 `generate.py publish-report`。先在独立私有目录保存本次 `reports/_evidence/日报日/vNN/` 下的原始 `reader-projection.json`、`selection-draft.json`、`fees.json`、可用的同次 `signal-evidence-index.json` 与成分页记录，以及该日报日 `frames/` 中的引用原件。记录采集时使用的准确 release 和同一次截至时间。使用最新正式发布的 Skill 生成并冻结完整文件。禁止从历史 HTML、其它截至版本的派生结果、历史上传回执或另一会话的计划补证。小时修订仅可重新绑定归属、有效性和适用日期仍经核实的原始凭证，保留原观察时刻，不复制旧版裁定。旧材料缺失正式字段时说明具体缺项并保留原件，按可核实事实成稿。
- 发布命令持现有报告日锁，核对当前文件、来源、截止和已用版本。它分配新正式修订号，冻结输入并用固定模板和分组阅读器生成完整 HTML，验证可开仓清单与同版冻结裁定后更新同日正式路径。相同采集证据已发布时复用其当前版本。更早的截止不能覆盖当前文件。同一截止的已授权更正传 `--corrects <预期当前修订>`。中断后以同一原始输入核对并恢复，禁止接管其他所有者的日报锁。
- 持报告日锁核对同日更正记录及最新有效的本地证据。只有能证实文件使用当前有效版本的模板与渲染器生成、属于请求报告日、符合白名单，且与同日当前证据重新渲染的结果字节一致时，才直接复用原字节。单凭文件名、格式或历史状态不得复用。旧版日报保留在私有历史。没有可复用的文件时，在授权范围内按请求报告日和截至时间用可用证据渲染完整的 V1 HTML，方向面板按现有证据列席位、标的或原有固定空状态。普通读取和仅改格式均零新增行情查询。文件身份、写入授权或目标有疑问时按锁和文件规则说明具体问题，不覆盖身份不明的文件。读取不触发重写其他历史日报。
- 复验旧稿时按当前投影规则重新核对完整观察仓名单及跨类归属，从仍有效的私有证据写 `direct_verified`、`platform_match_verified`、`watch_eligible`、身份键、`signal_events` 与所有可查标的的 `strength`、`local_strength` 及各自私有缺项说明。旧 direct/related 必须从原始成员与平台精确匹配证据重建三块，而非按旧数组搬移；仅旧投影或旧 HTML 无法证明新增标记；不能恢复被旧两只上限或跨组首席规则删去的成员，须回到原始成员证据，缺证范围保留待核。旧信号覆盖说明只留在私有证据；两项强度分别只从匹配的 `trendStrengthGlobalCurr` 与 `trendStrengthLocalCurr` 重建。现行 HTML 的旧格式或历史展示文本不能代替字段证据。
- 写入时持有报告日锁，核对原报告日、可用证据和修订授权，按原有私有目录权限（`0700`，`umask 077`，文件 `0600`）留存不可混淆的旧稿与版本，再用同目录临时文件原子更新同日阅读路径。以经过核验的私有证据合并变化。即使只更正一项，也用当前有效模板和渲染器生成整份报告，带入其余仍有效的榜图字段、展开行、卡片、查询状态、缺项及顺序。不从旧 HTML 提取事实。现行文件版本身份可核实且与候选字节相同，保留原字节，不创建新阅读版本。落盘失败直接在会话回报。
- 每个向 Ray 正式交付日报的会话或标签都使用所选仓库版本的本技能。按既有同步授权，通过固定 `daily_sync.py` 读取主机回执的实际 `path`，在现有 iCloud `trend_v3` 文件夹读回并逐字节核对该份完整 HTML。云端首份为 `YYYY-MM-DD.html`，新的正式修订依次采用 `YYYY-MM-DD-v2.html`、`YYYY-MM-DD-v3.html`。同一修订的同步重试复用原路径。仅模拟盘持仓变化时，主机在同一冻结修订的最新可信文件上原子更新完整 HTML，保留此前交付的路径与字节。普通同步或同版持仓刷新无法核实目标，以及首发或新修订遇路径冲突时，保留现有文件并说明待核，不顺延编号。若当前 `uploaded=false`，说明当前内容待同步。回执仍能核实上次成功的 `path` 时，可提供为历史阅读；之前的回执不能证明同一路径已换写的字节或授权当前版计划。只在当前会话给出实际核实文件的链接。单项更正也用整份 HTML。无法核实目标或有效副本时，在会话说明实际的同步或文件问题。保持现有同步配置和权限，私有证据只留本地。固定证据离线验收样例仍沿用指定的离线输出目录。

### 同日证据更正

- 暂未取得更新、仍待核或费用状态变化时，保留此前仍适用于报告日及截至时间、未被推翻的榜图事实、展开行、卡片和查询状态。已有授权且核实的同日更正若明确推翻已刊席位、展开事实、原卡的信号、资格、强度或其他已刊事实（含无匹配结果及关联组别），先在私有证据持久记录受影响的席位或标的、旧刊版本、证据版本和原因。该旧条目立即不得再作为当前内容返回、重生成或同步，即使本地文件尚未处理或其他标的仍待核。按最新有效证据重新核对席位、展开行、观察、新仓和查询状态。仍可保留的卡片按现有有效证据重写 `signal_events`，需要时用空数组。撤回同品种强度时重新核对观察仓资格，并在私有证据记 `UNKNOWN`，该卡以 `local_strength: null` 投影，缺项原因留私有；只撤回全局强度时独立用 `strength: null`，不能影响另一项仍有效的值。复验与重试不得用旧证据恢复已撤回的事实。
- 持报告日锁先核对原阅读路径、报告日、已保存的文件身份及版本，只有可确认由本技能生成且与私有记录匹配时才处理旧文件。已有授权范围内先在私有证据存档原件，再按最新有效证据生成整份现行 HTML 并原子替换。保留 V1 版式及其余仍有效的内容，无可列席位或标的时在相应方向面板或列表显示原有固定空状态。若确有文件或授权问题无法安全替换，只按已有撤回授权处理核实过的旧稿，并说明实际问题。用户编辑过、身份不符或未获授权的文件不自动移动、覆盖或删除，即使原件留在当前路径，也不作为当前报告返回或同步。
- 若已核实原同步副本仍含失效条目，仅在核对原共享目标和版本且已有授权覆盖该更正或撤回操作时，限于该副本更正或撤回。没有适用授权时停止重新交付，在会话说明云端仍有旧副本并请 Ray 明确批准；目标或版本无法核实时停手并说明缺口。区分本地和云端处理结果，未核实云端生效时保留待核。重试前读回私有处理记录和当前版本，已完成的同版更正不重复，结果不明时不盲重发。不处理其他文件、伴随文件或历史日报。本地和同步更正均不补发付费查询。

### 状态更新

- 市场状态、缺项和费用状态记入私有日状态。当前有效模板、渲染器及可刊证据均未变，且已有合规的现行 HTML 时，状态更新保留原字节，不另存阅读版本、不访问供应商或增加费用。发现已核实更正时执行「同日证据更正」。中断恢复时从已保存私有证据继续，遵守共享账本的禁止重发规则。
- 历史状态（如 `NOT_READY`）和历史复查时点只留作记录。恢复以实际取数、对账和文件证据为准，当日有权成稿时使用现有适用证据。历史状态不得阻止成稿、触发新一轮取数或代替对现行文件身份和事实的核对。

### 原 tab 模拟盘自动跟进

主机在当日报告锁内核验当前启动的本地冻结正式修订，向已核实的原定时 tab 送达规划通知。iCloud 上传另行执行。原 tab 核对通知的报告日、修订和本地交接，用同一发布运行
`paper_cli --session UUID --report-date DATE plan --handoff TOKEN`。
`planning-only` 通知只生成并逐字展示计划，不运行执行命令。每市场以已核实日历确定报告日对应的行情日，分别保存报告日、行情日、平台更新时间、真实观察和本版截至。观察／收到时间不代替平台收盘批证据；显式仍在更新、盘中旧版或未来更新时间的原件使对应项待核，不能借较晚的查看时间放行。保留已支持的原始行情、平台标记或等效证据，不为缺少某个时钟字段的市场虚造时刻。旧父类、未来或截至后观察、缺日历和身份不符均按实际原因待核。上传、旧确认和夜间时钟均不授予订单权限。从 T 日 00:00 起，独立执行交接可复用有效晚版和原计划。已知发送但尚未完成展示的交接沿既有主机同步节流恢复；未知发送不盲重发，订单及旧确认不回放。
收到 T 日执行交接后，在原 tab 用同版 `paper_cli --session UUID --report-date DATE plan --handoff TOKEN` 生成计划，再在单独的最终回复逐字展示 `display`，含开仓、平仓、止盈及逐项拦截或手工原因。等待 Ray 在原 tab、私网互动日报或飞书卡片明确决定。禁止通过 `scheduled-danger` 或无人值守命令执行退出。暂无法找到原 tab 或尚未观察到实际展示时，主机保留待交接并按既有同步任务恢复。报告交付会话只给出已核验的完整 HTML 链接。
收到 Ray 在 T 日展示卡的原 tab 新的明确选择后，以受监督句柄执行 `paper_cli cycle PLAN`，
保留句柄用于等候开盘及对账。后续批准仍在原 tab 按项目处理，跨台北午夜用
`--report-date` 指定原日报日。开盘后重查条件，支持的盘后委托按 DAY/RTH 发起，
并读回实际回执。无信号与证据缺口也自动显示在原日报，禁止将缺证当作零候选。
普通读取和展示刷新只读已有状态。重连及重开可恢复同一交接。「危险信号」、当期个股温度为「平」或明确「右侧结束」，可按同版模拟盘 Skill 的常设策略执行。同一原成交轮次只处理一次。所有开仓（含混合计划）仍须原 tab 的逐单明确确认。错过的盘前批准及已经过期的盘后批准
均不可自动重播。正式主机适配候选见服务 `host/`；发布 pin、
共享身份与上传回执仍须同时核实，安装不由日报会话执行。

### 在仓头寸展示

正常日报模拟盘使用版本化持仓对象，按市场分区，每表仅「标的、持仓数量、开仓均价、持仓盈亏」四列。已认证清仓进度按下方持仓契约展示，不公开私有审批或委托标识。只显示已归属 V3 的实际在仓头寸，跨日持续跟踪，实证归零才移除。未知估值显示 —，不填假零。当期修订尚无同版 `paper_entry` 计划时，正式发布与 `render_report.py --report-revision` 私有证据入口及主机 `refresh_report()` 直接按本版冻结截至或刷新时点只读合并 `state.sqlite3`（已归属非零头寸与已完成平多）及 `manual-paper/trades.sqlite3` 直出四列表，绝不连接 OpenD 或创建计划。凯利统计表在当期母榜为 `partial`、`unavailable` 或已获准补缺（`board_api_calls > 0`）时，按「最近一期已认证正式日报完整母榜 ∪ 当期已核实母榜大类 ∪ 本地执行库／凯利账本／手工台账归属大类」稳定去重展示七列表，仅在三者皆空时保留 `未接入`；历史 `paper-display.json` 继续按原版本逐字节核验。仅因缺少独立市场日历或实见行情日早于目标日而呈黄卡的标的，凡各字段自身具备匹配实见日期的 `verified` 证明者保留展示实见温度、双强度与特殊信号，同时强制 `watch_eligible=false`、禁止进入模拟开仓 `qualified` 并在区块排序置后于当期有效卡；撤回、冲突、未来日期或矛盾日历仍严格遮蔽为 `待核`／`待查`。手工加密只接受原 tab 明确回报，渲染与 status 保持只读。字段、权重/估值保护、手工来源及完整离线演示见 [持仓输入契约](../trend-v3-paper-entry/holdings.md)。

### 手工模拟成交

正式首发与修订通过现有 `publish-report` 调用同版服务的只读日报投影，按冻结截至时点读取主机私有台账 `~/.local/share/trend-animals/manual-paper/trades.sqlite3`。同日展示刷新走同版主机同步，按刷新时点读取同一个台账。次日首发重新使用该日截至时点。无需消息转发，自动计划或当日候选缺失不阻挡手工余仓。冻结历史与当时的展示证据保留原有截至时间。已归属大类的自报回合全平且结果明确时，按本版冻结纪律计入胜率；收益率按可核实的独立样本计算。疑似与自动成交重合的回合保留待核。私有来源、回合号和事件号不进入 HTML。

正常启动和正式同步始终使用已经核实的发布 pin。台账读取失败时继续已核实的报告组成。使用独立保留的主机核实凭据显示上一份适用手工持仓并标待核；缺凭据时只显示待核。录入见 [手工模拟成交 Skill](../trend-v3-manual-trade/SKILL.md)，主机回读和发布检查见 [主机 SOP](../../../host/README.md#手工模拟成交台账)。

### 原 tab 逐只等待持仓指标更新

T 为报告日。沿用 T−1 16:00 启动的唯一原 tab 和已允许的现有观察机会，不新增 07:30、08:00 时段或 tab。小时母榜流程仍为零 API、原阈值；本轮持仓检查独立使用已准免费官方交易日历与许可视觉查询。无持仓跳过，登录或归属未知停手。

先运行 SOP 的 `generate.py held-exit-targets`（实际 `inventory_at` 可在 T−1），同一 capture/release 持续保留原件。用返回的独立市场适用日逐只核对该股票自己的日期；T−2 保留 pending，不读旧信号、不登记已查清。后续允许观察只补未解决标的，复用同版已经核实的原件。大类未更新、未入选或不在排名均不能阻断。已更新到适用 T−1 的官方标的行才记录真实观察/更新时间、标签和温度。允许本报告授权窗口内 T−1 午夜前及 T 早晨的真实证据；日历先取得，更新不晚于观察。周末/假日由实得日历决定，不用系统日期猜测。

本轮按真实截至发布有效部分；缺项保留，迟到数据只进入正常后续修订，禁止把晚到时间前移。正式回执后才由原 tab 按有效市场时段执行。保留同回合、账户、身份、可卖、UNKNOWN、防重和费用结算保护。历史原件和历史订单不回补。

#### 可运行的持仓补缺入口

现有整点通知到达原 tab 后，读暂停状态，取本轮 `prepare-capture` 返回的 `capture_revision`。按下列正常入口传入同一个目录。从真实原会话取得 `session_id`，从可信主机原启动通知取得 `launch_id`，`slot` 必须是本轮已有主机通知的时段（整点），`inventory_at` 是本轮真实盘点时刻且不晚于本版截至。冻结分支仅在能使用已有本地日历和原件时执行，缺少本地证据留待核。已有晚版无事实变化时沿用原版，较晚证据只在正常新修订使用真实截至。

```sh
"$trend_python" "$private_entry_groups_dir/generate.py" --service-dir "$service_dir" \
  held-exit-targets "$root" "$report_day" --cutoff "$inventory_at" \
  --capture "$capture_revision" --source-release "$capture_sha" \
  --session "$session_id" --launch "$launch_id" --slot "$slot"
```

只读取返回的 `pending_targets`，先核对各自日期达到 `market_days`，再记录当前标签和温度。每次保留独立命名的官方行 JSON 和帧；新增行须含真实 `updated_at`，不晚于 `observed_at`，不能从大类更新时间代填。用上面同一命令追加 `--observation "$own_row_json"`（可重复参数提交多只）登记。不要手改状态、窗口凭据或 manifest。入口验证原 root、主机启动、会话及本轮时段，持久化本版原回合与逐只原件；过期信号保留 pending。后续现有 wake 重跑上面命令，只补仍缺标的。已验证日历复用，先前失败日历只在后续现有授权 wake 补缺，不冻结失败尝试，也不自行设定时器。登录或未知归属停手，无持仓无数据请求。

实际原件经同一 `publish-report` 冻结并归档后才用于正式计划。历史 v1/v2 仍按原理由和授权解释；新 v3 的「平」显示“当期个股温度为平”，不会声称它是右侧开仓。当前开仓、普通历史开仓的政策层使用相同的已归属输入；不增加新的 BUY 规则或历史导入。
