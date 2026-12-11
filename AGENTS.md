# Project Instructions

This is the always-read entry point. This repository and its linked runbooks
define OpenTrader's workflow on every workstation, including Air and Mini.
Apply compatible global guidance alongside these project rules, subject to
higher-priority instructions. Skills and plugins, including Ponytail, support
implementation; they do not waive the project's approval, TDD, verification,
independent-review, or delivery requirements. Read
[agent-verification.md](docs/operations/agent-verification.md) before selecting
an implementation workflow or running development gates, acceptance, merge, or
deployment; documentation and configuration-only tasks may use the stated exemption.

## Session bootstrap

On the first repository action of each session, silently verify the repository
root, current worktree, branch, HEAD SHA, and working-tree status. Treat the
Development Verification, merge, push, and deployment boundaries in the linked
runbook as standing rules. Deployment Preflight, Host Readiness, and Production
Smoke apply to the Legacy OpenTrader four-service stack. Trend V3 follows its
own [Mini release rules](services/trend_v3/AGENTS.md#deployment-on-mini).
Do not ask the user to restate or confirm these rules.

Before claiming PASS, READY, deployed, or healthy, verify evidence for the
exact current SHA. Evidence from another SHA does not transfer. Prior-session
static or CI evidence may be reused after rechecking its SHA, scope, environment,
and recorded result. Refresh host, runtime, and external-state evidence before
current readiness or health claims. If evidence is unavailable, report UNKNOWN;
do not run an expensive or external gate solely to fill the gap unless the current
request requires it.

For planning or recording “手工记模拟成交”, “补记一笔”, or a follow-up
price, correction or closing result, first read the repository's
[Trend V3 manual trade skill](services/trend_v3/.agents/skills/trend-v3-manual-trade/SKILL.md).

Every session or tab that delivers a Trend V3 report to Ray, including a
single-item correction, follows the
[Trend V3 report delivery rules](services/trend_v3/AGENTS.md#daily-report-delivery).
Only official daily reports, including officially delivered corrections and
revisions, go in the existing `trend_v3` iCloud Drive folder. Deliver each
official report, revision, or correction as one complete daily HTML file and
link to the actual file in that folder in the delivering session. The first formal delivery uses
`YYYY-MM-DD.html`. Each new formal revision uses the next versioned path
(`-v2.html`, `-v3.html`, and so on). A holdings refresh atomically updates only
the latest host-verified delivery for the same frozen revision. Earlier paths
and bytes are preserved. Use the trusted sync reader’s actual `path`. Development
mock files and files prepared for Ray's acceptance, including full HTML copies
and previews, go in the `trend_v3_mock` iCloud Drive folder. In the handoff,
give the report file's full absolute filesystem path, including all directories,
the filename, and its extension, as plain text on its own line. Omit clickable
file links from that handoff. Keep internal evidence, raw ledgers, and
credentials private.

All data, HTML, previews, acceptance artifacts, reruns, corrections, revisions,
and other output shown or delivered to Ray must come from the applicable
Skill's normal end-to-end entry point. When reporting a fix, run the Skill
version that contains that fix. The explicitly identified Mock UI is the only
permitted Skill bypass. For a repair, use that normal entry on a clean run;
helpers invoked by the Skill's normal flow are allowed, but manually patched
data or HTML and out-of-band scripts or renderers are not substitutes.
If the Skill has not incorporated and verified a fix, report that status instead
of handing off a manually corrected final or acceptance artifact. State the
exact Skill version actually run and whether the scheduled release is active or
a pending switch in the delivery chat or handoff Ray sees, while retaining the
private evidence; do not add this metadata as extra report content.

When a new task tab is needed, open it in the workspace where the task
originated. Reserve the Herdr `trend_v3` workspace for formal Trend V3 daily
reports, including scheduled runs and explicitly requested formal reruns. Keep
Trend V3 development, ticket or PR work, mock or preview generation, and
acceptance in the originating workspace. Workspace routing is separate from
private task files and the existing iCloud report path.

## Worktree and approval

Start every implementation or repository-change task from freshly fetched
`origin/main` in an isolated branch and worktree at a durable path. Keep task
evidence durable too; `/tmp` must not be its only location. Local `main` only synchronizes
GitHub `main`; never integrate task branches or create delivery commits there.
Do not use an unrelated or dirty checkout. Code and behavior changes require a concrete plan and explicit user
approval; follow the implementation and TDD workflow in the linked runbook after
approval. Existing authorization remains valid within its approved scope.

If local `main` has divergent local commits, preserve that branch, its worktree,
and its local changes. Create the task from freshly fetched `origin/main`; do not
reset, force-update, or merge divergent `main` during task setup. Reconciliation
is a separate scoped action.

Read the task checkout's `AGENTS.md` together with its linked runbooks. Copying
`AGENTS.md` alone into an older checkout does not migrate source or workflow;
use the checkout's own files and do not duplicate the existing workstation guide.

For workstation setup, dependency drift, or Air/Mini comparisons, read
[dependency-reproducibility.md](docs/operations/dependency-reproducibility.md#workstation-setup-and-comparison).
Use the checked-out project's rules and an explicitly selected development
interpreter. Verify each machine before claiming that their environments match;
pulling this file alone does not synchronize global configuration or dependencies.

## Plans and handoffs

The 2026-12-05 three-role workflow applies to `raymizzou/open_trader`. On Mini,
launch Neon Main (AGY) with `agy --dangerously-skip-permissions` (without
`--agent mini-main`, which drops shell/write tools in AGY CLI). At task start,
Main reads `/Users/ray/.gemini/config/agents/mini-main/agent.md`,
`/Users/ray/.codex/AGENTS.md`, and this checkout's `AGENTS.md`. Main owns investigation,
planning, dispatch, verification, acceptance, and all Git and GitHub writes.
After plan approval, Main launches a fresh worker in a visible Herdr pane in the
same task tab. The worker uses `gpt-6.2-sol` with `high` reasoning and
`service_tier="fast"` (readback `priority`). Main verifies the launch and the
worker's explicit brief ACK before editing starts. See
[implementation setup](docs/operations/agent-verification.md#implementation-and-tdd).

Before requesting plan approval, explain the current problem, intended design
flow and operating assumptions, explicit non-goals, key tradeoff or risk, and
focused validation in plain language. Once approved, continue within that scope
without repeated approval requests; material scope, design-flow, expectation,
or risk changes and the existing action-specific approval boundaries still
apply.

Main owns investigation, planning, acceptance, Git and publication. Before
implementation, include one concise [impact map](docs/operations/agent-verification.md#implementation-impact-map)
in the approved plan: changed behavior, production seams/direct consumers, exact
test nodeids, old expectations to migrate and assertions to preserve. Update that
map as evidence changes; it does not add a verification gate or full suite.

When modules/services, behavior, risk or expected effort/time materially exceed
the approved plan, pause expanded repairs. Main may classify causes and check
representative cases read-only, then present impact, repair batches, dependencies,
verification, exclusions, uncertainty and continue/narrow/split options. Obtain
approval before expanded implementation; failure counts are not defect counts.
Follow [scope reassessment](docs/operations/agent-verification.md#scope-expansion-and-reassessment).
The worker autonomously batches routine in-scope repairs, preserving the contract
and protected assertions; do not require another release instruction per test or
small correction. Keep the worker for in-scope repairs to the same target.
See [worker batches](docs/operations/agent-verification.md#approved-worker-batches).

Keep one compact [task state and execution record](docs/operations/agent-verification.md#task-state-and-recovery),
updating state after a batch or commit and linking original evidence at handoff.
On interruption, verify actual worktree, edits, active commands and live session
ownership before resuming the original session/model. Actual reads, edits or tool
execution establish progress; a `working` badge alone does not. After 10 continuous
minutes without actual progress, Main reports the blocker and waiting/model-change
options. The user decides model changes; this does not set a test/CI timeout or
authorize stopping active commands. For settled transient worker-capacity errors,
Main uses [bounded recovery](docs/operations/agent-verification.md#worker-capacity-recovery):
verify identity and absence of active/queued commands or retries, then retry the
same batch/session/model once and at most twice more after 60 and 120 seconds.
Stop when work resumes; report the blocker when three retries fail or ten minutes pass without actual progress.
Do not ask the user to type `go` on the first capacity error or silently change
model, effort, tier, credentials, permissions or infrastructure.

For review and delivery, lead with what behavior changed and why. Tie claims to
the exact SHA and evidence links; distinguish verified, failed, unrun, and unknown
checks. Name any specific next action that needs approval and what it entails.
Use diagrams or interactive explanations only when they materially reduce the
cost of understanding; they supplement, never replace, tests and independent
review. Keep key principles and runbook links here, with detailed procedures in
the linked runbooks rather than repeated across instruction files.

## Writing language

For English output, apply [ASD-STE100 writing principles](https://www.asd-ste100.org/about_STE.html):
short, clear sentences, consistent terms, and explicit actions. Do not claim
strict ASD-STE100 compliance without checking the full standard and dictionary.
For Chinese output, use academic-paper rigor: lead with a concise summary,
define key terms, support conclusions with evidence, and distinguish facts,
inferences, and uncertainty. Adapt STE's clarity, concision, and consistent
terminology to Chinese; do not treat its English dictionary as a Chinese standard.
Use data, comparisons, or figures when they help substantiate the argument.
Never invent evidence or citations. Match length and structure to the task;
simple answers do not need a full paper format or unnecessary formality.

## Verification routing

Local development runs only directly affected or newly added test nodeids, using
an existing Python environment against this worktree's source, for example
`PYTHONPATH=src python -m pytest tests/path.py::test_name`. Test-only changes run
the changed tests; shared test helpers also require their directly affected
consumers. Shared production changes run the union of relevant consumer tests,
not whole service suites. Pure documentation/configuration changes need no local
backend run unless they affect a testable contract. Report missing dependencies
or blocked focused checks rather than claiming success. Docker is optional for
focused diagnosis and is not a prerequisite to task-branch publication.

GitHub CI runs the isolated [Trend V3 service](services/trend_v3/AGENTS.md)
lint and unit tests on every PR targeting `main`, every final GitHub `main`
push, and separately authorized main-only `workflow_dispatch`. Manual dispatch
accepts no inputs. The jobs use the exact `github.sha` candidate. `CI / required`
passes only when `trend_v3` succeeds. Documentation-only changes run the same
checks. Feature pushes without a PR and tag pushes do not trigger this workflow.
No workflow concurrency group cancels another run. Verify successful PR
`CI / required` before merge. Disabling PR coverage requires Ray's explicit
approval. See [CI identity and scope](docs/operations/ci.md).

Before first publication, complete applicable focused local checks. Independent
review follows publication and continues alongside delivery. After merge, Main
records the final SHA, actual CI run and attempt, and result. Failed, cancelled or
missing CI stays visible. Main diagnoses the result and proposes a scoped repair
or revert through a PR. No automatic main write, revert, retry or deployment is
authorized.

Ray's 2026-11-20 decision keeps the legacy backend tests off by default.
When Ray says to open those checks, Main prepares a PR with
`git revert <removal-commit>` targeting the isolated commit titled
`ci: disable legacy jobs by default`. Keep the Trend V3 service and its CI
job. Follow the [restoration procedure](docs/operations/ci.md#restore-the-full-backend-jobs)
and the normal PR and merge authorization rules. Release advisory runs by
manual dispatch only while the legacy jobs are off.

**Trend V3** uses a Skill-driven rolling snapshot on Mini. Switching to a SHA
requires explicit authorization and `CI / required` success for that exact SHA
on GitHub `main`. The Mini release is exempt from existing-stack Deployment
Preflight, Host Readiness, Production Smoke, and `scripts/deploy_release.py`.
Follow the [Trend V3 Mini release rules](services/trend_v3/AGENTS.md#deployment-on-mini).

**Legacy OpenTrader** (`gateway`, `legacy`, `account`, and `prediction`) requires
explicit deployment authorization and a clean main release. Deployment Preflight
requires trusted exact-SHA full-backend main CI from the latest eligible push
or main-only manual run, complete artifacts, and source, lock, and runtime
identity checks. Trend V3-only CI cannot satisfy preflight. An older main ancestor
needs its own valid evidence. Run fresh Host Readiness, deploy through
`scripts/deploy_release.py`, and run Production Smoke for the same release.
Follow [Deployment Preflight](docs/operations/deployment-preflight.md) and the
[existing-stack release checklist](ops/release-deployment.md).

## Test design and stability

All tests must preserve the intended contract and fail for incorrect behavior,
without relying on machine speed or accidental scheduling. Use controlled
clocks for business deadlines and explicit events/barriers for synchronization,
with independent real-time watchdogs and isolated clock overrides. Keep real
integration, timeout, cancellation, cleanup, and performance coverage when
those behaviors are the subject; fake time is not mandatory everywhere.
Diagnose failures from evidence before calling them flaky. Stability repairs
must retain negative assertions, prove the regression still catches wrong
behavior, and repeat relevant serial/concurrent runs with controlled scheduling
delays. Do not hide failures by skipping, weakening assertions, inflating
timeouts, or retrying until green; report every failed attempt. Contract changes
require explicit user approval. Follow the detailed
[test stability guidance](docs/operations/agent-verification.md#test-design-and-stability).

## Review and merge

When a conflict only combines independent added `CHANGELOG.md` entries, preserve
both entries, dates, and meaning and resolve it directly without a new permission
question. Continue required checks and independent review. For this mechanical
resolution on an already-published task branch, Main may synchronize `origin/main`
into that same task branch with a normal merge commit and ordinary push, without
rewriting history. This does not authorize merging the PR into GitHub `main`,
force-pushing, deployment, or choosing between contradictory release claims;
meaning-changing conflicts still require the existing plan approval.

Before first publication, update the dated operator-facing entry in `CHANGELOG.md`,
complete applicable focused/security checks, then Main stages and commits only
the exact task files. For an unpublished local-only review, stage those files
and use `git diff --cached`. After publication, pin the base and head SHAs and review
`git diff <base>...<head>`; read-only PR review requires no staging or file edits.
After any post-review change, rerun relevant verification; Main stages, commits
and pushes only the task changes to the same open PR, then refresh independent review.
After merge, repairs require a new isolated branch and PR, with the existing
publication authorization and separate user authorization for that PR's merge.
For unpublished local-only work, restage only task files and refresh staged review
without publishing.
A newer GitHub `main` alone does not require a rebase, merge back into the
task branch, push or rerun solely for CI freshness. Resolve actual conflicts
within scope. A rebase or conflict resolution that changes behavior, scope, risk
or architecture requires
a new approved plan. Mechanical resolutions
that preserve these may proceed within approved scope, with required checks and
independent review. Under the standing 2026-10-09 user authorization scoped to
`raymizzou/open_trader`, Main must promptly push the task branch and create a
normal (non-draft) PR targeting `main`, or update its existing PR, once the
[first reviewable implementation](docs/operations/agent-verification.md#first-reviewable-implementation)
passes new/changed and known directly affected tests (the relevant consumer union
for shared production changes), plus applicable focused/security checks. Known
confirmed affected failures must be repaired before publication; new core tests
alone do not meet that condition. Full CI supplements local checks by finding
previously unrecognized impacts. Documentation-only work uses its
verification exemption. Do not ask again for task-branch push or PR permission.
Explicit local-only, no-push, do-not-publish or draft instructions override this
default. This standing authorization supersedes older pre-publication review
and separate push/PR permission requirements. Publish before independent review
completion, dots feedback, repair
closure, final acceptance or merge; an unavailable reviewer does not delay it.
Report actual publication/access failures. Verify the remote PR URL and exact
head/base, and record checks and pending review status. Publication is a review
handoff, not approval or readiness; claim dots has started only with observed evidence.
After publication, Main automatically launches a fresh independent reviewer in a
visible pane in the same task tab. Use `gpt-6.2-astra`, `xhigh` reasoning,
`service_tier="default"`, `--sandbox read-only`, and `--ask-for-approval never`.
The reviewer examines the exact published `base...head` diff and reports to Main.
Main collects GitHub feedback from dots and Opus in parallel. Preserve confirmed
findings from earlier reviews. Pin issue scope, the approved design intent,
operating flow, explicit non-goals, PR URL, head/base SHAs and verification so
review stays anchored to the approved design rather than imagined out-of-scope
scenarios. Record local Astra review, external dots/Opus feedback, unresolved
findings and exact-SHA CI results separately.
No comments means no feedback observed, not completed review. A missing head CI
run is not PASS. Follow the
[authorized PR delivery loop](docs/operations/agent-verification.md#authorized-pr-delivery-loop)
for feedback authority, repairs and worker handoff.
Main remains the delivery owner. After publication/each push, before requesting
or executing an authorized merge, and while review or CI is pending, freshly
fetch PR state/head/base, exact-SHA checks, all review submissions, inline threads
with resolution state and nested comments, and conversation comments. Paginate
all collections. Use a durable task-owned wake/check mechanism and record its
owner and next check; one snapshot is not an ongoing listener. Record comment
dispositions and outstanding feedback with URL, blocking decision and owner.
Batch routine scoped repairs with the existing worker, preserve TDD and protected
assertions, then publish focused-check evidence and the fix commit in the relevant
thread. Main may reply and resolve verified addressed threads only after the fix
is published and verified; reading, assignment, outdated status or dispute is not
resolution. Reply and track dispositions for top-level/review-body findings.
Small real bugs that fit the approved scope and design flow are fixed
automatically without artificial round limits. When a review finding demands
unplanned subsystems or defense of excluded hypotheticals outside the approved
design intent, Main declines the clearly out-of-scope demand directly with a
recorded rationale and clarifies the approved design intent instead of patching
blindly. Confirmed regressions introduced by the current diff to existing
contracts or protections still block (even if the affected subsystem is an
untouched non-goal) and must be fixed or explicitly dispositioned by Ray. Pause
and confirm with Ray before expanding the approved design or changing any design
expectation, contract, or existing test expectation. Keep ownership until the
defined handoff or recorded stopping condition. Completed review and repaired
blockers remain Main's responsibility. Report unfinished review, feedback and
verification.
Main requests Ray's merge approval only after local Astra review of the current
head is complete, every confirmed P0/P1 finding within the approved scope and
design intent (plus any confirmed regression this diff introduces to existing
contracts or protections) has a published fix with focused verification and
refreshed review or an explicit Ray disposition, and `CI / required` for the
current PR candidate is `SUCCESS`. Review ends when the approved simple, working
design is verified and confirmed blockers are fixed; do not expand code solely
to defend every hypothetical scenario. Record declined out-of-scope or
nonblocking items concisely in the merge handoff. After explicit
authorization for that PR's merge, verify repository, base `main`, open state,
expected head SHA and absence of conflicts. Then merge through GitHub with the
expected head. Unknown mergeability needs a bounded metadata refresh. An actual
conflict needs scoped resolution. Verify successful current PR `CI / required`
before merge. Continue collecting pending dots/Opus feedback in parallel.
Do not integrate through local `main` or direct push.
See [CI identity](docs/operations/ci.md) and the
[repository protections](docs/operations/repository-protection.md); use dated
read-back evidence for settings. Old feature branches can still carry workflows
that trigger duplicate runs; do not synchronize or push solely to remove them.

## OpenTrader PR review publication

Main owns PR and issue publication, task-related feedback replies and resolution
of threads with published, verified fixes. The local Astra reviewer uses
read-only access to files and Git and sends findings to Main. A reviewer may
publish its result comment only with Ray's explicit permission for that PR.
Follow the [publication procedure](docs/operations/agent-verification.md#open-trader-pr-review-publication).

## Issue acceptance after delivery

After merge and any applicable authorized deployment, the existing task Main
checks every criterion in the current associated issue and approved changes,
then publishes criterion-specific evidence and discrepancy decisions on that issue.
CI, deployment and Smoke success do not establish business acceptance. Follow
[postdelivery issue acceptance](docs/operations/agent-verification.md#postdelivery-issue-acceptance)
before closure; preserve the original task/tab owner. Use `Refs`/`Related`, not
`Fixes`/`Closes`/`Resolves`, while acceptance is pending. Keep the board wip/blocked
until the issue is closed with all criteria evidenced or explicitly dispositioned.
Nondeployable work records deployment N/A with a reason and receives applicable
document/configuration/test acceptance without an artificial deployment gate.

## Delivery boundaries

Task-branch commits/pushes and PR creation/updates, including in-scope repair
commits to the same open PR, have the standing authorization above. After merge,
repairs use the new-PR route described above. Workers and
reviewers retain their Git boundaries; Main owns publication. This grants no
force-push, direct `main` push, automatic merge or deployment authority.
GitHub merge, release/tag creation, and deployment remain separate actions
requiring their applicable explicit authorization. A merged PR
does not release or deploy. Neither PR-head checks nor GitHub's synthetic PR
merge SHA substitute for trusted main CI (push or the existing main-only manual
workflow) evidence on the selected final GitHub `main` SHA.
A failed main SHA cannot be deployed and does not change running production.
An older main ancestor needs its own valid evidence when selected for deployment.

Screenshots are optional unless requested. When Ray indicates an issue can close,
Main follows the locked
[`post-close-cleanup`](.agents/skills/post-close-cleanup/SKILL.md) skill and
[post-closure local cleanup](docs/operations/agent-verification.md#post-closure-local-cleanup):
run a read-only preview of this ticket's local worktrees and temporary copies,
ask Ray in chat whether to clean the eligible items when at least one exists,
and remove them only after explicit chat confirmation, verified issue acceptance,
and a live check that the GitHub issue is `CLOSED`. All other worktree cleanup
still requires GitHub merge, user confirmation, and a clean worktree. Never
delete dirty work.
At handoff acceptance, the owning Main must immediately close eligible task-owned
worker/reviewer panes and verify both session exit and pane absence. Save work,
settle commands and complete assigned/exclusive duties or transfer them to a
named accepting owner first. Record closure or a concrete retention reason and
next review time/event; preserve worktrees, branches and recoverable session
evidence. Reconcile own children with durable handoffs on existing checks and
before idle; see [worker lifecycle](docs/operations/agent-verification.md#worker-lifecycle).

## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues for `raymizzou/open_trader`.
See `docs/agents/issue-tracker.md`.

### Triage labels

Use the five default triage labels.
See `docs/agents/triage-labels.md`.

### Domain docs

Use the existing multi-context layout through `CONTEXT-MAP.md`.
See `docs/agents/domain.md`.

### Post-close cleanup

Use the locked project skill at `.agents/skills/post-close-cleanup/SKILL.md`
(installed via `npx skills` and pinned in `skills-lock.json`).
