# Trusted daily-host update candidates

These release candidates adapt the daily launcher, sync verifier and sync
companion. Installation and activation require separate release authorization.

`prepare.py RELEASE OUTPUT --with-lifecycle` reads Git identity and clean status
from an immutable release named by its full commit. For a Publisher release, it
requires an owner-controlled `report_entry/generate.py` in that snapshot. It
copies these candidates into a new output
folder and generates `daily_release.py`. It reads the existing launcher’s
literal space ID or its installed `daily_release.py` binding without executing
either file. The release set includes `run-daily.py`, `daily_sync.py`,
`daily_host.py`, `daily_publisher.py`, `daily_paper.py`, `daily_owner.py`, `daily_wechat_probe.py`,
and `daily_release.py`. The launcher uses `daily_owner.original_owner` to verify
the original collection session. Each switch that installs host scripts
(`--sync-host`, `--with-lifecycle` or `--with-schedule`) backs up the installed
`daily_handoff.py` with its digest and mode, records absence where applicable,
and removes that retired script.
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
the uploaded file at its existing path. A verified formal revision under the active
release reserves the next path. Later holdings refreshes update that revision
at the same path.

`upload.json` describes the current attempt. The reader returns the actual
verified delivery `path`. A pending upload returns `uploaded=false` and can
offer a still-matching confirmed path for historical reading. The old receipt
cannot verify replaced bytes at the same path. A previously uploaded file with
a stable owner-controlled inode, the macOS dataless flag and an eviction read
error keeps its historical confirmation when Foundation confirms upload. A
reader reports this as `cloud_state=dataless` and `bytes_verified=false`.
Upload and other-device receipt remain separate facts. Installing this
candidate set and its matching SOP is still required; these sources do not change
the active scheduled release.

The host verifies and syncs display bytes and acknowledges a manual ledger
refresh only after confirming the cloud copy. The approval service consumes
verified frozen facts independently. Keep historical handoff journals as
evidence. Pending sends and unresolved outcomes block an ordinary release
switch. Confirmed historical sends need no replay.

After Taipei midnight, the existing per-report companion can continue within
its bounded 24-hour lifetime while saved orders are outstanding before their
original market close. The approval service can continue reconciling existing
orders after the companion stops.

Ray approves stock and ETF openings through the item buttons on Feishu cards.
Text approvals apply to crypto, exits, and profit-taking. Opening cards show
the allocation percentage. The service reads account and quote details when
Ray approves. Ray closes stock shorts and ordinary ETFs manually. See #774.
The local securities calendars cover through 2027. Planning securities
openings for later dates requires extending that coverage.

`status` and historical `rehearse` remain read-only. Local fake-state integration
covers the host verifier, version publication, same-path refresh, foreign-file rejection,
source/display binding and previous-day continuation. Actual installation,
iCloud upload and broker acceptance require their own authorized verification.

## Mini release CLI

From a verified checkout, use Python 3.12 and run these commands. Apply an
approved switch without waiting for an idle window, except where a first-switch
rule below requires one. First confirm exact main CI and deployment authorization in
the [Mini release rules](../AGENTS.md#deployment-on-mini).

```sh
python3.12 services/trend_v3/host/release.py status
python3.12 services/trend_v3/host/release.py switch <SHA>
python3.12 services/trend_v3/host/release.py switch <SHA> --apply
python3.12 services/trend_v3/host/release.py verify --sha <SHA> --prior-sha <PRIOR_SHA>
```

Select one public SHA. The switch installs the host helpers for that release
and checks `report_entry/generate.py` in its snapshot. Later switches update
the installed SOP's public SHA bindings together.

For the first switch to this entry layout, check the active installation with
its own release CLI. Obtain approval for the full SOP body, already bound to
the target SHA. The body sets `private_entry_groups_dir="$service_dir/report_entry"`.
Wait for an idle daily tab and for pending publications, actionable plans,
trading activity and uncertain handoffs to settle. Preview the first command,
then apply with the same approved SOP file.

```sh
python3.12 services/trend_v3/host/release.py switch <SHA> --sop-file <APPROVED_SOP> --reopen-tab
python3.12 services/trend_v3/host/release.py switch <SHA> --sop-file <APPROVED_SOP> --reopen-tab --apply
```

The CLI verifies the supplied SOP before it creates files and backs up the
installed SOP and `daily_release.py` byte for byte. If reopening fails or its
outcome is unknown, stop and inspect the active release, SOP, previous tab and
replacement intent. Preserve the pending state and any hourly delivery result.
For the first installation of Publisher, wait until 15:00 work settles and
switch before the 16:00 Taipei opener, with the daily tab idle.
When switching to or rolling back from Publisher, the CLI stops
`com.ray.trend507-sync` before checking for boot, companion, and manual-delivery
writers or a pending publication. It restores the previous job state after
verification. A failure before tab reopening restores the prior host files
and job state.

The switch prepares host files automatically for Publisher releases. For other
releases, use `--sync-host` to update the installed launch and sync helpers. Add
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
Use `--reopen-tab` for an authorized switch between Publisher releases
or between releases preceding Publisher. The installed launcher runs with
the verified Python interpreter and the active Taipei report day after
release verification and restoration of the sync job state. Reopening reads
the launcher's `--result-json` status for tab closure and hourly delivery.
Include `--sync-host` if the installed launcher lacks this option.
If reopening fails or its result is unknown, the command exits 1 and reports
the verified switch, launcher output or error, and backup path. The verified
release stays active. Rollback restores release files and skill links after
in-flight work settles. The blocker copies remain
available in the backup for inspection.

The switch plan lists interactive skill changes in both `~/.codex/skills/`
and `~/.gemini/config/skills/`. On apply, each managed skill points to
`skill-releases/<PIN>/services/trend_v3/.agents/skills/<skill>`. The switch
backs up pre-existing static directories for managed names, including file
digests and modes, and removes stale release links. Scheduled daily tabs
keep the immutable snapshot at `skill-releases/<LAUNCH_SHA>` selected when
they start. Use `verify` and the `skills_ok` field in `status` to check
the interactive links against the active release.

For a switch without `--reopen-tab` or a rollback, close any daily tab still
running the old snapshot before changing releases. Reopen it on the selected
snapshot after verification. For the first Publisher switch, use the next
scheduled tab.
The host-script switch retires `daily_handoff.py`, and newly launched tabs use
the selected snapshot. A rollback to a legacy or unverified release isolates
`com.ray.trend-v3-interactive`, `com.ray.trend507-sync`, and
`com.ray.trend507-daily`. A running tab keeps its launch snapshot until closed.

Keep the reported `backup_dir`. Preview a rollback with `rollback <BACKUP_DIR>`
and add `--apply` once authorized. Omit the directory to select the latest
backup manifest. The rollback validates saved file digests, restores the prior
files and modes, and checks any reloaded schedule against the restored plist.
It restores prior skill links and any static skill directories from the
manifest. A rollback to a pre-sync state checks the restored entries against
their backups. A rollback to a synced release also verifies the active links.

To return to a release that predates `report_entry/`, keep the old entry files
and the retained release snapshot. After the first switch, use that snapshot's
`host/release.py rollback <BACKUP_DIR>` to check the recovery plan without
`--apply`. An actual rollback requires separate approval. First check for
pending publications, actionable plans, trading activity and uncertain
handoffs. Close the tab on the active release after work settles. Keep its
launch receipt and history. If you cannot verify closure, stop. Apply the
rollback with the prior release's CLI, verify with the same CLI, then run the
restored `run-daily.py --replace-tab --result-json`. Confirm `complete=true`,
`old_tab_closed=true`, `hourly_delivery` of `sent` or `skipped_expired`, and a
launch receipt bound to the restored SHA. Stop on an unknown or incomplete
result. Keep all business state and delivery records for reconciliation.
Keep the old entry directories through a full day of verified collection,
publication and report consumption. Cleanup requires separate approval. After
cleanup, rollback is limited to releases that contain `report_entry/`.

`prune --keep 3` reports protected snapshots and suggests Git commands for
eligible snapshots. Release links in either interactive skill root protect
their target snapshots. Unreadable state, an unsafe skill root, or an
unresolved opening report leaves the command list empty.

## Offline replay

Run from a clean checkout. The checked-in `host/replay_cases.json` supplies
case expectations for every tested revision. Frozen records and diagnostics
for Mini replays live in `~/.local/share/trend-replay/days/` and `runs/`.

The GitHub CI `replay` job runs C1–C7 from `host/replay_days/` with Python
3.12 or later. `--fixtures` uses the checked-in submissions, placeholder PNGs
and a temporary HOME. C5 and C7 run only with `--fixtures`. C5 includes
synthetic Monday morning submissions. C7 uses a synthetic US market day.
Fixture replay also accepts `--head` and `--case`.
Use Mini replay for older releases that require a private entry snapshot.

```sh
python3 services/trend_v3/host/replay.py --fixtures
python3 services/trend_v3/host/replay.py
python3 services/trend_v3/host/replay.py --head <SHA> --case C2
python3 services/trend_v3/host/replay.py --compare
python3 services/trend_v3/host/replay.py --compare <BASE_SHA> --day YYYY-MM-DD
python3 services/trend_v3/host/replay.py --add YYYY-MM-DD
python3 services/trend_v3/host/replay.py --export YYYY-MM-DD
```

`--compare` alone uses the merge base of `origin/main` and `HEAD`. Compare mode
uses all frozen days by default. Use `--private-entry <SHA>` for releases older
than #742. Use `TREND_REPLAY_PYTHON` to select a different Python 3.12 interpreter.

Exit code 0 means the cases passed or comparison completed. Code 1 means a
case failed. Code 2 means the result is incomplete and takes precedence.
Mini preserves `report.txt`, checkpoint JSONL and stderr. Fixture runs print
the stderr tail on failure. On Mini, `--export` writes a new fixture from a
frozen day and refuses to overwrite an existing file.

Replay starts at archived collection submissions. C1, C5 and C6 use offline
Feishu cards and callbacks to exercise A-share openings through Futu simulation.
C5 also checks that a rejected opening produces no order or holding. C6 starts
with real submissions that omit stock codes. Constructed case C7 checks that
both a US stock and an ordinary US ETF with recovered codes get cards and
orders. E1–E4 are constructed cases available only with `--fixtures`. They
cover disconnected planning with prior fills, long and short openings sized
at click time, replacement buttons after repeated failures, and ETF
eligibility. The crypto held fixture uses offline Feishu and Binance Demo.
Live screen reading, board
probes, intraday release changes, the Web UI and live broker requests are outside
replay coverage. Candidates are taken from eligible plan lines. A skipped
instrument stays skipped when a broker connection or a required market fact
is unavailable.

For C1–C7, replay checks the class completion watermark immediately after each
submission. A `complete` receipt without a completed class fails replay and
reports the submission time, class and recorded gaps. A `class_pending` receipt
records a finished page whose class is still incomplete.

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
At 08:00, an unavailable mini-program receives no collection wake. The
existing authorized login-refresh path still applies. A visible mini-program
uses the ordinary collection path.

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

The daily tab reads the mini-program and submits committed captures. Before
launching or notifying a tab, the scheduler binds the Taipei hour, report day
and launch ID in `daily-state/scheduled-slot.json` and creates the private
report-day `inbox/`. The tab submits original frames with `capture-frames`
and uses the returned references in its observations. Status reads, prompt
builders and rehearsal leave the inbox untouched.

The existing `daily_host.py --boot` runs Publisher. It builds inputs from
committed captures for today's report, then for a verified next-day launch
after 16:00. It invokes the pinned formal entry before attempting iCloud
delivery. The formal entry handles interrupted publication and edition
deduplication. Uncertain recovery blocks the affected day. The configured
alert channel reports blocked publication and failures lasting over ten
minutes. The result is retained in the day's publisher state.

After its main hourly collection, the tab uses `held-watch` to find automatic
crypto, A-share stock and Hong Kong stock holdings that need an official detail
observation. Stock collection starts at 16:00 Taipei time before the report day.
Crypto collection starts at 00:00 on the report day. If the detail date is
earlier than the target date, wait for the next hourly check before submitting.
Hong Kong stock details usually update around 18:00.
For A-shares, search the six-digit code and open the unique A-share result.
Capture the search code, name, data date, temperature, tags, and footer update
time. Use the six-digit code as `platform_id`, `<code>.<SH|SZ>` as
`instrument_id`, and `<SH|SZ>.<code>` as `code`.

For Hong Kong stocks, search the five-digit code and open only the unique
result labeled 「港股」. Skip any A-share result with the same name. Verify the
Hong Kong breadcrumb, then scroll to the instrument row below the chart and
match its `NNNN.HK` code to the target before submitting. Register a frame with
the name, data date, temperature, tags, and footer update time. When the code
is offscreen, register its frame too with `capture-frames`. Set `source` to the
frame with the temperature and footer. Set `platform_id` to the five digits,
`instrument_id` to the observed `NNNN.HK`, and `code` to `HK.<five digits>`.
Use the Hong Kong session date returned by `held-watch`. The footer time must
be at least 16:10 for a full session or 12:10 for a half day.

Submit each instrument in a separate `held` call. Continue after an observation
rejection, subject to the existing login and security stop rules. Publisher
compares verified readings with the last published facts. For an attributed
A-share or Hong Kong stock long, 「开香槟」 creates an exit item for approval
when no full-close signal is present. Holdings of at least three lots take
profit on one third, rounded down to whole lots. Smaller holdings close in
full. The take-profit signal can lead to one order per data date. Kelly counts
the cumulative sales when the program closes the round. US stocks and inverse
ETF holdings remain pending.

For authorized Mini activation, confirm the Mac's launchd local calendar zone
is Asia/Taipei, the job is loaded in the expected user GUI domain and the
trusted launch path and existing sync interval match. Back up the installed
job plist and the candidate's host files and SOP together, including absence
records and digests. Before loading the new calendar, unload the old daily
label from the same GUI domain. Install the same approved pin throughout the
host launcher, sync and SOP. Load the one verified candidate plist
into the original domain and read back the label, launcher argv, the minute-00
calendar, and the absence of `StartInterval`. Do not use kickstart to backfill
missed slots. Check the first 16:00 startup, the midnight approval-window transition,
actual original-tab board and publication outcomes in an eligible whole hour,
and the subsequent 16:00 handover. A working tab or
offline fixture does not establish longer login validity.

For an authorized rollback, verify the retained snapshot and backup first.
If the prior snapshot has legacy approval paths or its compatibility is
unverified, stop `com.ray.trend-v3-interactive`, `com.ray.trend507-sync` and
`com.ray.trend507-daily` before restoring files, Skill links or the pin.
Confirm that the companion and boot-sync writers have stopped. The rollback
keeps all three jobs stopped and returns `launchd_bootstrapped=false`.
Restarting any of them requires separate verification and authorization.
Compatible releases use the ordinary saved launchd reload procedure.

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
