# Trend V3

This service is an independent Python package. Keep runtime code and test
dependencies in this directory. The service uses its own `pyproject.toml`.
The freshness gate compares the class data date with the expected data date
supplied by the caller. An exact match only passes the freshness condition.
The caller owns calendar decisions and all other opening conditions.

## Manual simulated trades

For manual fills, backfills, corrections or round results, read the
[manual trade skill](.agents/skills/trend-v3-manual-trade/SKILL.md) before
planning or recording. The [host SOP](host/README.md#手工模拟成交台账)
describes the private journal shared with the official daily report.

## Daily report delivery

- In every session or tab that delivers a Trend V3 report to Ray, use the
  [daily report skill](.agents/skills/trend-v3-daily-report/SKILL.md) from the
  selected repository revision. Only official daily reports, including
  officially delivered corrections and revisions, go in the existing
  `trend_v3` iCloud Drive folder. Deliver each official report, revision, or
  correction as one complete daily HTML file and link to the actual file in
  that folder in the delivering session. The first formal delivery uses
  `YYYY-MM-DD.html`. New formal revisions use `YYYY-MM-DD-v2.html`,
  `YYYY-MM-DD-v3.html`, and so on. A holdings refresh updates only the latest
  host-verified path for the same frozen revision. Earlier paths and bytes
  are preserved. Link the trusted sync reader’s actual `path`.
  Use the official report link as the sole report delivery, even for a
  single-item correction.
- Development mock files and files prepared for Ray's acceptance, including
  full HTML copies and previews, go in the `trend_v3_mock` iCloud Drive
  folder. Follow the [acceptance HTML ownership rules](.agents/skills/trend-v3-daily-report/SKILL.md#验收-html-归属)
  for unique paths and fresh acceptance panes. A specified fixed offline
  output directory is the sole write root for that run.
  In the handoff, give the report file's full absolute filesystem
  path, including all directories, the filename, and its extension, as plain
  text on its own line. Omit clickable file links from that handoff.
- Keep internal evidence, raw ledgers, and credentials private.
- Produce every Trend V3 output shown or delivered to Ray, including previews,
  acceptance reruns, corrections, revisions and final reports, through the
  applicable Skill's normal end-to-end entry point. When reporting a fix, run
  the Skill version that contains that fix. The explicitly identified Mock UI is
  the only permitted Skill bypass and remains mock output, not evidence of the
  official path. For a repair, run that entry on a clean run. Helpers called by
  the Skill's normal flow are allowed; manually patched data or HTML and
  out-of-band scripts or renderers are not substitutes.
  If the exercised Skill does not include and verify the fix, report its status
  and do not hand off a manually corrected final or acceptance artifact. State
  the exact Skill version actually run and whether the scheduled release is
  active or a pending switch in the delivery chat or handoff Ray sees, while
  retaining private evidence; do not put this metadata in the report content.
- From the previous day's Taipei 16:00 opening, publish the first complete
  daily HTML as soon as verified applicable facts are available, including
  partial components. No second page version is required for first publication.
  Each existing hourly wake checks substantive fact changes, withdrawals and
  validity. Preserve unchanged originals and observation times. Repeated reads
  and clock-only changes reuse the current edition. Publish a revision for
  substantive changes using the actual edition cutoff. Historical editions
  frozen at 08:30 remain readable at their original cutoffs. Publication
  grants no additional collection, fee, paper planning or trading authority.
  Scheduled sessions use the pinned skill's `collection.py` state to check
  once per elapsed hourly slot, starting at the previous day's Taipei 16:00,
  until all frozen target
  evidence is verified and the final HTML is published and read back. Never
  delay the initial report, replay missed slots, or poll from normal read/offline
  entry points. Show the report date once in the heading and only overall status plus the next check or confirmation time in the header. Keep pending information on its affected class or card.
- Use the selected revision's [V1 report renderer](.agents/skills/trend-v3-daily-report/render_report.py)
  for scheduled, manual, offline, and revision work. The dated masthead links
  to the short, long, simulation, and Kelly sections in that order.
  For threshold-v1 reports, keep every verified class with strength ≤20
  (short) or ≥80 (long), including zero and boundary values, from the
  independently frozen financial-assets board at the edition cutoff. Apply
  the same direction thresholds to each subpool, option series, and member.
  Under a short class, an inverse ETF subpool and its members use the long
  threshold. Use the member’s verified opening label and strength for
  eligibility. Preserve recorded observations for reconciliation. Candidate
  output marks `unified-strength-v1`. The discipline version remains `v3.3`.
  Render individually verified rows from a partial board without ranks.
  Show the class's own verified date beside its strength in the collapsed row
  as `更新日期 YYYY-MM-DD`. Add `待更新` only when the actual date is earlier
  than the class market's independently verified target. Show `行情日待核`
  when the class date is unresolved. Display uses the original class and
  instrument bindings. Publication timing, completion, and trading use their
  existing evidence requirements. Legacy reports
  retain their original bottom two and top two seats. Each class expands to three labelled blocks, in order: `大类直属`,
  `趋势动物里面能够查到`, and `相关的标的`, including empty blocks.
  Verified membership wins over an exact platform match, which wins over
  other evidence-backed related instruments. Show each instrument once per
  class, with explicit `直属` / `趋势动物可查` markers where verified.
  Keep watch eligibility independent. Keep coverage, section notes and card
  rationale private; retain only the existing fixed empty statuses in the reader.
  New visible wording or labels require Ray's explicit approval of wording and
  placement. Never infer membership or an exact match from legacy
  list placement, class identity, or a missing strength/date.
  Show the verified direction seat and board strength with the class. Show both
  global and same-asset-category strengths on ordinary cards, preserving source
  precision and zero. In the scheduled favorites step, use the final openable
  instruments and verified nonzero positions. Show their two independently
  verified heat fields. In holdings, place them beneath the symbol in the
  existing first column. Select both underlying strength fields for
  every exact platform match, independently of opening signals or comparison
  groups. Reuse each verified applicable-version cache field separately and merge
  missing fields into authorized requests under the shared ledger rules. A
  settled temperature-only ETF response does not cover missing strengths;
  separately confirmed existing authority may permit their retrieval after
  ledger checks. Keep the BTC-specific standalone-request restriction scoped.
  Consolidate independently verified split strength facts before projection, or
  use the optional per-field evidence contract in the daily report skill. Only
  matching explicit identities, applicable dates and versions may bridge rows;
  conflicts and withdrawals mask that metric independently. Never inherit
  trend, events or eligibility from duplicate quote rows.
  Use only global strength for direction sorting. Show `待核` for each missing
  field and keep its reason private. Apply this to scheduled, manual and offline entry points.
  Lookup-only cards mask both strengths; invalid dates or identity resolution
  must never restore stale quotes, strengths, events or watch eligibility. Keep
  both
  direction panels when evidence is missing. Remove the live navigation link,
  holdings block and Kelly placeholder from the reader. Match the accepted
  full-width seven-column Kelly table for simulation. Show every class from the
  edition's complete verified financial-assets board. When the current board is
  partial, unavailable, or uses authorized API fallback (`board_api_calls > 0`),
  preserve the Kelly table by taking the stable deduplicated union of the latest
  authenticated formal report's complete board, current verified board rows, and
  classes attributed in local simulation/Kelly/manual ledgers (keeping latest
  complete-board order first, then deterministic additions). The class in the first
  cell opens directly and starts closed. Keep verified open trades with their
  original date and revision. Compute metrics by class through the authenticated display instant. Verified
  flat stock-long rounds use gross cumulative fills before fees; other samples
  retain confirmed settlement costs. Use the seven-column header
  `有效收益率样本数`; show each verified closed trade with quantity, weighted
  buy/sell prices, dates, signed return and positive loss magnitude. Suppress a
  discipline summary only for the identical aggregate sample identity set; keep
  distinct populations and older disciplines separate. Completed original rounds
  remain closed across frozen/current-plan revisions after identity and as-of flat
  verification. Historical authenticated displays retain their original version. Use `—` for
  unavailable metrics and `未接入` only when neither current/prior verified boards
  nor local ledgers provide any class.
  When the current revision has no same-version paper plan yet, formal private
  rendering (`render_report.py --report-revision`) and host `refresh_report()`
  project retained attributed nonzero holdings and completed exits read-only from
  `state.sqlite3` merged with `manual-paper/trades.sqlite3` as of cutoff/refresh,
  with zero OpenD calls; old/standalone reports without verified status retain
  `未接入`. The official scheduled tab can
  display the current redacted output of the same-version
  [paper-entry skill](.agents/skills/trend-v3-paper-entry/SKILL.md).
  Use whole-card green only when the actual quote day matches the applicable
  market target validated by original-report-day calendar evidence. Stale,
  missing, invalid, future or contradictory dates use yellow. Cards that are
  yellow solely because the market target calendar is missing or `actual < target`
  retain verified trend, strengths, and special signals bound to that actual quote
  day, while forcing `watch_eligible=false`, excluding paper opening eligibility,
  and sorting after current valid-strength cards; withdrawn, conflicting, future,
  invalid, or calendar-contradictory fields remain masked as `待核`/`待查`. Show one actual
  quote date per card; show the target only for a known stale date. Green is a
  quote-date conclusion, independent of signals, watch eligibility and report
  completion. Never infer a target from wall-clock or fetch time. Keep field
  dates, source paths and collection diagnostics private.
- For a read-only request, reuse the verified current HTML when it comes from
  the effective template and renderer and matches the HTML rendered from the
  latest applicable local evidence. Otherwise render the complete V1 report
  within the existing permissions. Revisions preserve still-valid facts and
  entries and render the full report.
- For an instrument with verified identity, market, and selected group, show
  `查不到` in the trend and strength values when a completed applicable
  Trend Animals lookup confirms an exact match is absent from the entire
  applicable result. Show `待核` in those values when the lookup failed, was
  skipped, has incomplete pages, or remains unresolved. Reasons and provenance
  remain private; no narrative is appended. Keep verified values on ordinary
  cards and show `待核`
  for unavailable trend and strength. The special-signal cell lists distinct
  confirmed event names joined by `，`. It shows `无` when no confirmed event
  can be listed and absence is confirmed. Missing or unverified signal evidence
  displays `待查`. Legacy verified display projections remain readable. Keep lookup and coverage
  evidence for eligibility and ranking in the underlying records.
- Follow the existing data and fee authorizations. This delivery rule grants
  no authority for trading, additional fees, or additional data access.

## Implementation

Follow the OpenTrader three-role workflow. On Mini, start Neon Main (AGY) with
`agy --dangerously-skip-permissions` (without `--agent mini-main`, which drops
shell/write tools in AGY CLI). At task start, Main reads
`/Users/ray/.gemini/config/agents/mini-main/agent.md`,
`/Users/ray/.codex/AGENTS.md`, and the target checkout's `AGENTS.md`. After plan approval, Main
launches a fresh worker in a visible Herdr pane in the same owning task tab.
Use `gpt-6.2-sol`, `high` reasoning and `service_tier="fast"` (readback
`priority`). Main verifies the launch and the worker's explicit brief ACK
before editing starts. The worker owns TDD and implements the full assigned
batch in the isolated worktree with read-only Git access. Reuse the worker for
in-scope repairs to the same target.
Main reads the actual code, tests and diff, verifies the evidence, and assigns
in-scope corrections. Main owns verification, acceptance, all Git writes and
external PR delivery.

For test scope, clock isolation and efficient coverage, follow the
[test design and stability guide](../../docs/operations/agent-verification.md#test-design-and-stability).

Run the service checks from this directory with Python 3.12:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install '.[dev]'
.venv/bin/python -m ruff check src tests
.venv/bin/python -m pytest tests
```

### Herdr pane cleanup

Main checks task-owned Herdr panes after each worker handoff and when a phase
ends. Close a worker pane promptly once its assigned work and repairs are
complete or a named owner has accepted the handoff. Before closing, confirm
that output and evidence are saved, all commands have finished, and the live
pane belongs to this task. Verify the closure in Herdr.

Keep workers with active repairs. Keep daily interactive report tabs for Ray's
follow-up until Ray asks to close them. Leave user panes and panes from other
tasks alone. Follow the separate repository rules for deleting a worktree or
branch.

## PR review and merge

After the first reviewable implementation passes the applicable focused checks,
Main promptly publishes a normal PR and automatically starts a fresh, routed
local independent read-only reviewer in a visible pane in the same task tab
unless the operator's rules name another location.
Follow the [repository PR workflow](../../AGENTS.md#review-and-merge) for model
routing and live identity and read-only checks. If a required check cannot be
verified, stop before releasing review work.

Review the exact published `base...head` diff under
[review-disposition.md](../../docs/operations/review-disposition.md). The reviewer
reports to Main. Main owns GitHub publication and collects external dots/Opus
feedback in parallel.

Main requests Ray's merge approval only when all conditions hold.

- The current-head routed local independent review and Main's Section 3
  disposition ledger are complete.
- Each confirmed blocker has a published fix with focused verification and
  refreshed review, or Ray's explicit disposition. This includes confirmed
  P0/P1 findings, real in-scope bugs, and confirmed regressions to existing
  contracts or protections.
- All material proof gaps are closed.
- The exact current PR candidate's `CI / required` is `SUCCESS`.

Ray must explicitly authorize the merge for the current PR head.

## Deployment on Mini

Trend V3 uses a rolling snapshot on Mini. Scheduled Skills and host scripts
produce and deliver the daily report. The private interactive daemon serves the
host-verified local report and receives Feishu decisions over outbound TLS.
It follows the active release pin and exits on a pin change so launchd can
restart it on the selected snapshot. Follow the [paper-entry
skill](.agents/skills/trend-v3-paper-entry/SKILL.md#私网互动日报) for the private
ingress, operator permissions and separately approved daemon configuration.

Trend V3 is exempt from existing-stack
Deployment Preflight, Host Readiness, Production Smoke, `scripts/deploy_release.py`,
and the existing-stack release checklist.

Use [host/release.py](host/README.md#mini-release-cli) from a verified
checkout to inspect, plan, apply, and verify an authorized Mini release. Run
`status` and a dry-run `switch <SHA>`, then apply the switch as soon as Ray
approves it. Do not wait for an idle window, except where a first-switch or
first-installation rule below requires one. If a blocker is reported, tell Ray;
do not use `--force` without explicit authorization. Record the reported backup
directory and use it for an authorized rollback. Run the appropriate read-only checks below after either operation.

Select one public SHA for the release. Publisher runs `report_entry/generate.py`
from that snapshot. At the first switch to this layout, check the active release
with its own CLI. Wait until the daily tab is idle and publication, actionable
plans, trading activity and handoffs have settled. Prepare the complete SOP for
the target SHA and obtain approval for its body. Preview
`release.py switch <SHA> --sop-file <APPROVED_SOP> --reopen-tab`, then apply the
same command with `--apply`. The CLI validates the supplied body before it writes
any files, then backs up the installed SOP and release configuration. The CLI
stops the sync job before checking for active writers and unresolved publication.
For the first installation of Publisher, use the idle window after 15:00 work
settles and before the 16:00 Taipei opener. The scheduled tab collects frames and
observations. Publisher owns scheduled publication. Held-position exit evidence
remains pending between the #721 and #722 activations.

For an explicitly authorized force cutover, preview
`release.py switch <SHA> --force [--reopen-tab] [--sync-host]` and add
`--apply` after checking `overridden_blockers` and the tab plan. The exact-SHA
CI, clean snapshot, SOP, runtime, skill, and backup checks still apply. The
backup includes any blocker JSON present when applying the switch. The
first Publisher switch uses the next scheduled tab. For subsequent Publisher
switches and switches between pre-Publisher releases, `--reopen-tab` runs the
installed launcher after release verification and restoration of the sync job
state. The launcher computes the active Taipei report day and replaces its
tab on the new pin. The launcher delivers eligible incident recovery before
the force command returns, including mid-hour. At 16:00 Taipei it checks the outgoing
original tab before recovery. The launcher retains both historical SQLite
ledgers and stops for an
active scheduled danger exit. Force switch preview, apply, and tab replacement
require free companion locks and no running `daily_host.py --boot` writer.
A refusal for either condition during apply leaves the previous rollback backup
as the latest one. If reopening is incomplete, preserve the verified release
and backup details and inspect the replacement intent and hourly disposition.

`release.py switch` links interactive Codex and AGY skills from
`~/.codex/skills/` and `~/.gemini/config/skills/` to the active
`skill-releases/<PIN>/services/trend_v3/.agents/skills/<skill>`. The backup
records replaced static skill directories and the previous link state.
`release.py rollback` restores that state, and `release.py verify` checks
both roots for missing or stale release links. Scheduled daily tabs continue
using their immutable launch-bound `skill-releases/<LAUNCH_SHA>` snapshot.
`release.py prune` protects snapshots referenced by interactive skill links.

1. Confirm that the commit is merged to GitHub `main` and that `CI / required`
   is `SUCCESS` for that exact main SHA. This check includes Trend V3 Ruff and
   pytest. Obtain Ray's explicit approval to switch to that SHA.
2. Check out or reuse a clean detached snapshot at
   `~/.config/trend-animals/skill-releases/<SHA>`. Verify that `git rev-parse HEAD`
   returns `<SHA>` and `git status --porcelain` is empty. Identify the Python
   interpreters in the scheduled launchd job's `ProgramArguments` and the SOP. If runtime
   dependencies or the Python requirement in `services/trend_v3/pyproject.toml`
   changed, verify an explicitly authorized runtime update and a compatible
   rollback environment for each affected interpreter before switching. Defer
   the switch if either is unverified.
3. Before changing the active pin or its runtime, perform a read-only check for
   pending uploads, holdings refreshes, and active or pending original-tab handoffs.
   Include any companion still running from the previous report day. Let work
   bound to the active pin settle before an ordinary switch. Use the force
   path above only with explicit authorization. Back up the installed files
   you will change. Point
   `PIN` and `SERVICE_ROOT` in `daily_release.py` to the approved release. In the
   same switch, set `private_entry_groups_dir="$service_dir/report_entry"` in the
   approved SOP. On later switches the CLI updates every release SHA reference as
   one set, including all `skill-releases/<SHA>/`
   paths, `report_sha` passed to `publish-report --release`, the evidence-source
   commit, and the `git -C` verification commit. The CLI prepares the Publisher
   host files from the selected snapshot with [host/prepare.py](host/prepare.py).
   Unload and reload `com.ray.trend507-daily` only when its schedule plist changed.
   See the host-file, lifecycle, and schedule candidate details in [host/README.md](host/README.md).
4. Verify read-only that `daily_release.py` (`PIN` and `SERVICE_ROOT`) and every
   scheduled SOP release SHA reference from Step 3 identify `<SHA>`. Check all
   snapshot paths, the actual `publish-report --release` value, the evidence-source
   commit, and the `git -C` verification commit. Confirm that the SOP and the
   snapshot's `report_entry/generate.py` are bound to the one selected release.
   The previous SHA and references to the old entry directory must be absent.
   Use the actual scheduled and SOP Python interpreters with their configured
   import paths. Verify the required dependencies and confirm that the imported
   `trend_v3` module resolves to the approved snapshot. If you reloaded launchd,
   also read back the loaded plist.
   Do not send real notices, place orders, or backfill missed hourly slots.

With explicit rollback authorization, repeat the read-only check for in-flight
work bound to the active pin. Defer rollback until that work has settled. If
dependencies or Python requirements changed, reuse or restore the compatible
prior interpreter and runtime environment.

For a rollback between releases that contain `report_entry/`, use the backup
to restore `daily_release.py`, the scheduled SOP, and any changed host files or
schedule plist together. Reload the job only if the schedule plist changed.
Repeat Step 4 read-only against the restored SHA with its scheduled and SOP
interpreters.

For a rollback to a release that predates `report_entry/`, keep the old entry
files and use the retained prior release's CLI and launcher. Follow the
[rollback procedure](host/README.md#mini-release-cli) to reopen the verified
release. After the old entry directories are deleted, rollback is limited to
releases that contain `report_entry/`.

By default keep three snapshots in total, the active snapshot and the two most
recent prior snapshots. Also keep any snapshot referenced by the active `PIN`,
a running or pending same-day report tab, an open paper position, or a pending
paper close verification. Also keep the opening snapshot of any closed paper
trade whose opening SHA is still used to recalculate cumulative Kelly statistics
in later reports. Exit verification and cumulative Kelly calculations can need
`纪律.md` from the opening snapshot after the original report tab closes. Prune
an older snapshot only when you can verify that none of these references exist.
Keep it if any reference is unknown.

The [legacy release index](../../ops/release-deployment.md) points to the
archived deployment workflow for Gateway, Legacy Dashboard, Account and
Prediction.
