# Trusted daily-host update candidates

These sources adapt the existing installed daily launcher, sync verifier and
sync companion. They are candidates only. No installed file, launchd job,
credential, share permission, or runtime was changed by this task.

`prepare.py RELEASE OUTPUT --with-lifecycle` reads Git identity and clean status from an immutable
release named by its full commit. It copies these candidates into a new output
folder and generates `daily_release.py`. It reads the existing launcher’s
literal space ID or its installed `daily_release.py` binding without executing
either file. The release set includes `run-daily.py`, `daily_sync.py`,
`daily_host.py`, `daily_paper.py`, `daily_handoff.py`, `daily_wechat_probe.py`,
and `daily_release.py`.
With `--with-lifecycle`, it also prepares the installed private `daily_lifecycle.py`
with only its delivery-path lookup changed. It accepts the audited baseline hash
or that exact compatibility patch, rejects other drift, and never executes the
installed source. Include the lifecycle candidate in installation, backup and rollback.
Installation remains a separately authorized operation. Keep the existing
`daily_support.py`, Foundation metadata bridge, approved
share identity and host ownership protections. Install outside the daily writable
workspace. Verify the scheduled SOP, generated release, publisher and sync pin
all identify the same release before enabling the candidates.
Record hashes for the prepared files and the rendered SOP. Back up those
same installed paths and record which paths are absent. A rollback restores
the previous files and SOP together and removes files the backup recorded as
absent, including `daily_wechat_probe.py` on its first installation. Preserve revision,
handoff, upload, broker, and order state for reconciliation.

The existing host sync performs the copy. It recomputes the display from the
frozen report and saved paper state, checks the original source digest separately
from the display digest, retains foreign-file protections and rechecks upload.
The source receipt remains bound to the immutable report; a display receipt also
records `source_sha256`. A forged display hash alone cannot authorize a copy.

The first formal delivery uses `YYYY-MM-DD.html`. Every new verified source
revision receives the next versioned name (`YYYY-MM-DD-v2.html`,
`YYYY-MM-DD-v3.html`, and so on), even if its HTML bytes equal the preceding
revision. A retry reuses the reservation for that revision. A holdings refresh
updates only the latest host-confirmed delivery for its frozen source revision.
If an older ledger contains multiple deliveries for that revision, the host
keeps the superseded paths and bytes and ignores their directory modification
times. Missing or conflicting proof of the current target stops the refresh.

The private host-owned `daily-state/YYYY-MM-DD.deliveries.json` retains each
reservation, stable folder identity, launch, release, revision, frozen source
hash, display hash, actual file identity and last successful upload time.
One deterministic `daily-state/DATE.stage` slot holds private bytes on the same
volume as the target folder. The host journals its reserved binding before
creating the slot and its inode before writing report bytes. A pre-identity
crash leaves at most one empty reserved private slot. The host rejects a
nonempty unbound slot, a replaced stage inode, and staging symlinks.

The host publishes new formal versions with an atomic no-clobber link.
For a holdings refresh it revalidates the previous file identity and bytes before
invalidating the old upload proof and exchanging the complete files. A previously
confirmed macOS dataless file defers a refresh before invalidation. The host keeps
the existing receipt and records the attempt as pending.
It keeps the displaced file in private staging until verification and journal
commit. On a racing identity change it attempts to restore the displaced file
using both observed names. Ambiguous recovery preserves the remaining files
and reports a conflict. Unsupported atomic exchange and cross-volume layouts
stop safely. The shared folder receives only complete report files.

A legacy receipt without the original target inode is historical evidence
(`DATE.legacy-upload.json`). When the receipt corroborates a verified earlier
frozen revision, the first subsequent formal revision can reserve `-v2` while
preserving the earlier file. An ordinary sync or holdings refresh with no
trusted destination stops, even when the bytes match the frozen source. An
unexpected collision at the first or next versioned name also stops.

After a scheduled release upgrade, the host can verify the latest delivered
revision against the release and launch recorded for that revision. It retains
the uploaded file at its existing path and suppresses paper wakes for a
superseded launch or older release. A verified formal revision under the active
release reserves the next path. Later holdings refreshes update that revision
at the same path.

`upload.json` describes the current attempt. The reader returns the actual
verified delivery `path`. A pending upload returns `uploaded=false` and can
offer a still-matching confirmed path for historical reading. The old receipt
cannot verify replaced bytes at the same path. A previously uploaded file with
a stable owner-controlled inode, the macOS dataless flag and an eviction read
error keeps its historical confirmation when Foundation confirms upload. A
reader reports this as `cloud_state=dataless` and `bytes_verified=false`.
Upload, handoff and other-device receipt remain separate facts. Installing this
candidate set and its matching SOP is still required; these sources do not change
the active scheduled release.

Under the report day's sync lock, the host independently verifies the current
release and launch against the local frozen revision and records the pending
handoff for the original scheduled tab. Cloud failure leaves this route
available. The trusted `DATE.local-authority.json` binds the revision, launch,
release and evidence hashes for 300 seconds. Older releases and launches
cannot renew that stamp. It checks launch, process, space/tab/pane and
original transcript identity before sending a planning notice. A verified
transcript final reply must match the stored plan display before the host marks
it displayed. The next existing host run can recover a pending notice.
An execution notice can be sent up to three times, with waits of 120 and
300 seconds. If the exact card still has not appeared 120 seconds after the
last send, the host records a block and sends one Chinese reminder when the
tab is idle. A known unsent request can retry after 120, 300 and 600 seconds
before it stops. An unknown send outcome stops replay. An unrecoverable plan
owner conflict blocks immediately and sends one reminder when the tab is idle.
The reminders carry no order authority. The send journal preserves retry and
reminder state if the current handoff receipt is lost.
The tab shows the exact card and runs `paper_cli --report-date DATE cycle PLAN` after
an explicit reply. DATE stays tied to the original report across Taipei
midnight. The handle waits for preopen approvals, checks fresh same-market-day
approvals after opening, and follows existing receipts.
Host sync sends planning notices. Only the original tab can plan or process
Ray's order approval. A holdings refresh reuses the existing paper state and
can verify an already displayed plan without sending another planning notice.
After Taipei midnight, the existing per-report companion can continue within its
bounded 24-hour lifetime while saved orders are outstanding before their original
market close. It copies the last observed terminal update before stopping. It
never creates another tab, replays a missed opening or installs a new scheduler.

`status` and historical `rehearse` remain read-only. Local fake-state integration
covers the host verifier, version publication, same-path refresh, foreign-file rejection,
source/display binding and previous-day continuation. Actual installation,
iCloud upload and broker acceptance require their own authorized verification.

## Mini release CLI

From a verified checkout, use Python 3.12 and run these commands during the
Mini idle window. First confirm exact main CI and deployment authorization in
the [Mini release rules](../AGENTS.md#deployment-on-mini).

```sh
python3.12 services/trend_v3/host/release.py status
python3.12 services/trend_v3/host/release.py switch <SHA>
python3.12 services/trend_v3/host/release.py switch <SHA> --apply
python3.12 services/trend_v3/host/release.py verify --sha <SHA> --prior-sha <PRIOR_SHA>
```

Use `--sync-host` when updating the installed launch and sync helpers. Add
`--with-lifecycle` for the audited lifecycle patch. For a changed schedule, add
`--with-schedule --reload-launchd` to both switch commands and
`--check-launchd` to verification. Use `--skip-checkout` to require an existing
snapshot. Global `--home` and `--repo` overrides go before the subcommand.

With explicit operator authorization, use
`release.py switch <SHA> --force [--reopen-tab] [--sync-host] --apply` for a
force cutover. Preview the same command without `--apply`. The output lists
`overridden_blockers`, and the backup includes the blocker JSON files under
`backup_dir/daily-state`. A held companion lock or live `daily_host.py --boot`
writer blocks preview and apply. Apply checks both before creating its backup.
Use `--reopen-tab` to run the installed launcher
with the verified Python interpreter and the active Taipei report day after
release verification. Reopening reads the launcher's `--result-json` status
for tab closure and hourly delivery in both modes. Include `--sync-host` if
the installed launcher lacks this option.
If reopening fails, the command exits 1 and reports the verified switch,
launcher output or error, and backup path. Rollback restores release files
and skill links after in-flight work settles. The blocker copies remain
available in the backup for inspection.

The switch plan lists interactive skill changes in both `~/.codex/skills/`
and `~/.gemini/config/skills/`. On apply, each managed skill points to
`skill-releases/<PIN>/services/trend_v3/.agents/skills/<skill>`. The switch
backs up pre-existing static directories for managed names, including file
digests and modes, and removes stale release links. Scheduled daily tabs
keep the immutable snapshot at `skill-releases/<LAUNCH_SHA>` selected when
they start. Use `verify` and the `skills_ok` field in `status` to check
the interactive links against the active release.

Keep the reported `backup_dir`. Preview a rollback with `rollback <BACKUP_DIR>`
and add `--apply` once authorized. Omit the directory to select the latest
backup manifest. The rollback validates saved file digests, restores the prior
files and modes, and checks any reloaded schedule against the restored plist.
It restores prior skill links and any static skill directories from the
manifest. A rollback to a pre-sync state checks the restored entries against
their backups. A rollback to a synced release also verifies the active links.

`prune --keep 3` reports protected snapshots and suggests Git commands for
eligible snapshots. Release links in either interactive skill root protect
their target snapshots. Unreadable state, an unsafe skill root, or an
unresolved opening report leaves the command list empty.

## Hourly original-tab schedule

On the host, run the installed `~/.config/trend-animals/run-daily.py --replace-tab`
to reopen the active Taipei report day after upgrading the scheduled release.
An optional `--day YYYY-MM-DD` must equal that day. Use tomorrow's date from
16:00 Taipei and today's date before 16:00. Replacement checks the same
verified Herdr space, pinned SOP, idle original session, and dispatch and sync
locks. It stops for protective markers, active processes, an unknown handoff,
a running scheduled exit, an actionable plan or saved trading activity.

For an explicitly authorized force replacement, use the installed
`run-daily.py --replace-tab --force [--day YYYY-MM-DD]`. It verifies the active
day, Codex, the pinned SOP and the local Herdr space. It stops verified
same-day terminals, prepares the replacement, and closes the old tabs before
committing the new launch and sending the current hourly observation. It
archives the old launch, attempted marker, handoff, send journal and
replacement intent with collision-safe names. It retains the delivery ledger,
published report history, paper state and manual-trade SQLite databases. A
running scheduled danger exit or unverifiable terminal stops the replacement.
After the old terminals stop, the launcher waits up to five seconds for the
hourly and same-day sync locks.

The force launcher records the replacement intent before stopping old
terminals. Repeat the force command on the active day to reconcile an
interrupted replacement. After 16:00 Taipei, repeat it with `--day` set to the
prior report day to settle a committed replacement with a proven terminal
slot outcome, including a confirmed pause. Settlement uses the release
recorded in the committed receipt and only updates local state. An unverified
send remains reserved for inspection. Visual
pauses and inconclusive WeChat probes use the corresponding scheduler
restrictions. A detached companion checks the installed pin before a sync
tick and releases its lock when superseded. A held companion lock or running
boot writer blocks forced replacement. The force command delivers an eligible
WeChat incident-recovery prompt directly to the verified replacement in the
current slot. At 16:00 Taipei, recovery requires the outgoing report day's
original tab to pass the scheduler's availability check. Ordinary mid-hour
invocations preserve the normal hourly schedule. A retained unknown send
reserves its own slot while later hours proceed after ownership commits. The
next scheduled observation or host sync can adopt the first boot-recovery
ledger under the sync lock. It stores the historical origin in
`legacy_recovery_launch` and keeps the ledger readable by the rollback release.
The force command records the active hourly slot before submission so the
private no-QR notice uses the same hour and one-notice limit.

When the first local handoff finds the original tab busy, the handoff retains
`needs_notice` so a later holdings refresh can send it when the tab is idle.
A refresh with no notice due, send history, or plan work records `suppressed`.
That state clears the release blocker and grants no paper handoff authority.
If owner, send-journal, or plan evidence is indeterminate, the handoff stays
pending. The host preserves an invalid send journal for inspection. A
confirmed send consumes the pending wake.

The host records its replacement intent before opening the new tab. The new
session waits for the hourly observation command until ownership and delivery
history have committed. If an older release lacks the ownership lock, the host
verifies that its terminal and paper commands have stopped and audits the paper
state again before transferring ownership. Only a verified empty prior-owner
plan can be superseded.

Immediately before closing, the host rechecks the old tab's single pane and
owner and verifies that the replacement is still live. It calls Herdr's
unconfirmed `tab.close` so Herdr can guard the last tab of a space. Herdr
provides separate read and close operations, with no atomic compare-and-close
RPC. If a close is uncertain, inspect the two tabs and the private launch
receipts before acting.

Prepare the schedule with
`prepare.py RELEASE NEW_OUTPUT --with-lifecycle --with-schedule` after choosing
the authorized clean release SHA. The optional schedule input is the installed
owner-controlled `~/Library/LaunchAgents/com.ray.trend507-daily.plist`. Preparation
checks the job label, trusted launcher argv, accepted legacy calendars and
the absence of competing launch triggers. The candidate keeps the job identity
and settings and uses one calendar entry, minute 00 of each hour. The legacy
retry interval is removed from this job. The sync job keeps its existing
interval. Compare the prior plist and candidate before activation and check
both with `plutil -lint`.

The scheduled entry checks the local Taipei minute even after a delayed
launchd wake. A 16:00 wake opens the next report day's original tab. If that
launch was missed, the next eligible whole-hour wake can create it once. Hours
16–23 use tomorrow's report date and hours 00–15 use today's date. Each original
observes the current slot only. The host reserves each slot in trusted
`daily-state`, including hours skipped for busy or unverified originals.
A selected idle original receives a native draft-aware send with the idle
guard. A possibly submitted notice keeps its reservation after timeout.
Unverifiable launches, previous attempts, same-name tabs and dispatch locks
block replacements. An unreadable shared visual state pauses hourly notices.
The 16:00 startup can still create the next original. That tab reads the visual
state before accessing the mini-program.

The scheduler checks the official WeChat process and exact `趋势动物Pro` window
title. It uses the current Screen Recording permission and treats an
inconclusive probe separately from a confirmed outage. It checks a confirmed
outage at each eligible Taipei hour, including overnight. The slot reservation
allows one recovery wake. An absent original can start once, a busy original
waits for the next hour, and a send with unknown outcome keeps its reservation.
An inconclusive probe allows observation of an already visible window only.
At 08:00, when login recovery cannot proceed, available frozen evidence still
supports publication and `held-exit-targets`.

The hourly `collection-check` action decides whether to continue, diagnose,
leave a gap pending, or stop. It accepts a failed step even when the reader
produces no input file. The normal evidence validators still check a supplied
observation. No error-message list decides whether to recover.
Normal observation commands emit a `collection-progress` decision on stderr
and keep their original JSON on stdout. The notice requires reading the decision
before continuing. `claim-refresh` records the refresh attempt in the same
hourly state. A replacement tab cannot replay an issued or unknown refresh.

The private `daily-state` directory holds one collection-window record for
each report date and original hour. The host spends the same opportunity as
the active report tab. A verified first dispatch or successful hourly send
records the launch that can request an action. A reservation, unknown send
or failed grant does not authorize a tab action. Replacing a tab preserves
a spent opportunity. In a recovery-disabled or frozen-only wake, use only the
allowed evidence path. A visible or restored window still requires actual
progress before the tab resumes collection. See the same-release recovery skill.

When the visual state records a login blocker, the visible-window reverify
path takes priority. It requires at least 30 elapsed minutes and a later
whole-hour slot. Only the verified original receives a single-use grant
that expires after 55 minutes. During reverification, the tab first reads
the current screen without clicking and leaves the login flow untouched.
Recovery requires current financial-assets board evidence and preserves
completed observations. Manual recovery can still use a current observation
outside the original hour.

The tab uses the same-release WeChat recovery skill. A routine outage found
during an authorized observation can recover immediately. Subsequent hourly
wakes use the original tab for that report day. At 16:00 the next original
reads the shared pause and takes over. If WeChat is already logged in,
including a late scan, reopen and verify the visible board first. A QR round
uses only the locally verified fresh image and the configured private Feishu
recipient. The tab records a pending-cleanup Boolean in the shared pause
before delivery. The next original tab can see it in `status` and the reverify
prompt. It must verify cleanup of the original pending QR before resuming
and cannot obtain another QR while cleanup is pending.
If routine login still needs a code and capture fails, the tab can send one
redacted `feishu-notice`. Its slot must match the host marker and current Taipei
hour after the lock and before transmission. The private reservation stores
only the slot, and an unconfirmed send is not replayed. Recovery reads the
current board before resuming. Frozen-evidence publication
uses zero Trend Animals API calls. A recorded `hard_stop: true` suspends
automatic login until verified recovery.

The optional owner-only `~/.config/trend-animals/wechat-alert.json` selects one
alert sink. Keep this file and any referenced environment file private
(`0600`, regular files, no symlinks).

| `type` | Required fields |
| --- | --- |
| `feishu_app` | `app_id`, `app_secret`, `receive_id_type`, `receive_id`, or an absolute `env_file` with the corresponding `OPEN_TRADER_FEISHU_*` keys |
| `feishu_webhook` | HTTPS `url`, with optional Feishu signing `secret` |
| `command` | Absolute executable `path`, owned by the current user and writable only by that owner. It receives redacted JSON on stdin. |
| `macos_notification` | No additional fields. Uses the system notification command. |

The host stores one incident across consecutive outage kinds in private
`daily-state/wechat-probe-state.json`. A failed alert can retry once with the
same incident ID. Recovery clears the incident silently. Missing alert
configuration or failed delivery leaves report dispatch independent. The
probe state file stays in place across release switches and rollbacks.

The original tab publishes through the same-release normal `publish-report`
entry as soon as applicable verified facts are available after the previous
16:00 opening. First publication can use a partial set of facts with affected
items pending. Existing hourly wakes check fact changes and withdrawals.
Repeated observations and clock-only changes reuse the current edition. Keep
each edition's true cutoff, original observations and readable prior files,
including historical editions frozen at 08:30.

The hourly notice includes the complete same-release `prepare-capture`
command. The host binds the dispatched wake in `daily-state/scheduled-slot.json`
to the Taipei hour, report day, current launch and capture mode. A replacement
must have its own dispatched wake. Status reads, prompt builders and rehearsal
leave capture directories untouched.

The command returns the private inbox, candidate revision, frame directory and
stage manifest under `report-captures/`. It checks the formal baseline before
allocating. When rebind is available, it also returns an absent output path
inside a private directory beside the data root. Pass these paths directly to
the existing report commands. Keep the round ledger in its existing
`.hourly-rounds/` location. Failed preflight consumes no publication attempt.
An unresolved publication intent stops preparation until the formal receipt is
checked. Follow the [daily report skill](../.agents/skills/trend-v3-daily-report/SKILL.md#自动分配本轮暂存)
for frame receipts and the publishing inputs.

The existing `daily_host.py --boot` also discovers a generated next-day report
after 16:00 from its trusted launch receipt. It reconciles today's and tomorrow's
files under separate day locks and retains pending uploads. It creates no report
or additional polling job. Qualified T−1 evening editions can receive a
planning-only handoff from 16:00 until midnight. From midnight, the independent
execution handoff can reuse that edition and plan until T 16:00 while its evidence
still qualifies. An edition frozen on T can receive its execution handoff at or
after its cutoff on T. Openings require a fresh T-day original-tab reply and a
verified market window. The applicable exchange opening time governs the
pre-open previous-close evidence checks. An unrecorded revision needs a valid cutoff at or after the current launch. An
existing ledger entry must belong to the same release and launch. Default
boot keeps today's top-level result and return codes (0 uploaded, 2 pending,
1 host error). A discovered next-day result is listed separately in
`additional_deliveries`.

Hourly board inputs carry proven row markets and optional `applicability` using
the daily collection's verified calendar target contract. Only a row matching
its independently verified market target can authorize publication or drilling.
Missing scope leaves observation diagnostics readable but returns no actions.
Holiday values follow their actual covered exchange calendar.
A host notice cannot supply fee or paper approval. In the original tab use an
explicit named reply when ordinary intervening conversation has interrupted the
standalone card's immediate bare-reply offer.

For authorized Mini activation, confirm the Mac's launchd local calendar zone
is Asia/Taipei, the job is loaded in the expected user GUI domain and the
trusted launch path and existing sync interval match. Back up the installed
job plist and the candidate's host files and SOP together, including absence
records and digests. Before loading the new calendar, unload the old daily
label from the same GUI domain. Install the same approved pin throughout the
host launcher, sync, handoff and SOP. Load the one verified candidate plist
into the original domain and read back the label, launcher argv, the minute-00
calendar, and the absence of `StartInterval`. Do not use kickstart to backfill
missed slots. Check the first 16:00 startup, the midnight paper handoff,
actual original-tab board and publication outcomes in an eligible whole hour,
and the subsequent 16:00 handover. A working tab or
offline fixture does not establish longer login validity.

If rolling back under the authorized plan, unload the candidate daily job
from the same GUI domain, restore the saved prior job plist, host files and
SOP as one release set, and reload that exact prior daily plist. Compare the
loaded job and file hashes to the saved prior configuration. Reconcile any
possibly delivered notices and pending paper states before intervening in a
report tab. Preserve the trusted launch, slot, upload, approval, fee and
order receipts.

## 手工模拟成交台账

录入与日报共用 `~/.local/share/trend-animals/manual-paper/trades.sqlite3`。
录入端使用 [仓库 Skill](../.agents/skills/trend-v3-manual-trade/SKILL.md)
及该发布版的 `trend_v3.manual_trade`。正式 Skill 的私有发布入口先用
`report_kelly` 按冻结截至时点读取台账，再把同一份私有投影交给同版本
`render_report.py`。现有主机同步按刷新时点读取同一台账并重算展示。
安装时核对 `daily_release.PIN`、`SERVICE_ROOT`、调度实际加载的 Skill、
私有发布器导入的服务路径及已安装的主机同步版本一致。保留原共享授权。
主机已验证的手工投影另存于 owner-only 的 `daily-state/manual-display`，
绑定报告日、版次、冻结源、展示摘要和实际核实时点。台账暂时不可读时，
只按该证据保留最近适用持仓并标待核。无可核上一笔数额时继续成稿，
手工持仓显示待核。通用录入支持各类标的、非整数数量和直接已结回合。
同条图文消息可用一次原文验证批量登记，某项失败时整批回滚。
拟定或登记前先运行 `trend_v3.manual_trade context [report_day]`。此入口只读，
报告日默认使用台北当天，`--as-of` 可指定有效的历史截至时点。核对
`board_groups`、`active_discipline` 和当日报告与已安装 pin 的关系。
录入使用 `trend_v3.manual_trade record --strict-context`，在大类、纪律或
已有回合的结算归属无法通过校验时拒绝写入。仅用户明确要求按历史纪律
补录时可省略该开关。
手工回合按原大类和已冻结纪律计入胜率。用户已报或能由实报金额和正收益
基数计算的收益率计入盈亏比和 Kelly。费用与盈亏口径可选。
带手工账本的刷新用 `kelly-table-v10`，旧展示证据按原版本核验。

已有当日正式报告时，从获准主机运行已安装的 `daily_host.py --manual-delivery`。
入口使用台北当天与现有 launch 归属，沿用原版次、路径和完整文件校验。
盘中切换 Mini `PIN` 后，若同一 launch 已上传当天日报且存在已核手工事件，
该入口仍可刷新展示。刷新保留冻结源与原授权时点，规划和执行交接都不唤醒。
旧版日报对应其他 launch 或缺少已核手工事件时，手工交付仍待处理。
常规同步仅核对旧版日报已有字节。
没有首版时留待正常首发。仅在当前版的完整目标文件读回、摘要和上传状态
均核实后登记交付。以 `status DATE` 及原事件核对待交付或恢复。
读取会话遵循正常官方回读路径；单独的状态输出留在私有证据。

### 一次性导入旧记录

在已有私有写入权限和用户明确导入指示时，直接读取旧文件，不重新转录。
[脱敏的旧格式示例](../tests/fixtures/manual-trade-legacy-original.json)对应原文件的
开仓日、方向、数量、信号、登记时刻及待平仓字段。输入使用原 owner-only 文件
的绝对路径。旧文件没有市场时，由操作者在当前原始消息同时确认完整合约
和市场代码（如 `CN`）。私有 stdin JSON 传 `source`（同录入 Skill）和
所确认的 `market`。输入文件保持原样，重复导入也不生成另一笔。

```sh
PYTHONPATH="$service_dir/src" "$trend_python" -m trend_v3.manual_trade \
  import-legacy "$private_legacy_file" < "$private_operator_source"
```

导入后用 `status DATE` 核对原来源、原文件摘要、开仓日、旧登记时点、本次导入时点、余量及未知价格。
重复导入同一旧记录应取回同一事件。同期报告和次日报告用正常路径复验。
如需修订历史，走有授权的新修订。正式安装和真实数据核对属于独立验收。
