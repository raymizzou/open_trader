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
runbook as standing rules. Trend V3 follows the
[Mini release rules](services/trend_v3/AGENTS.md#deployment-on-mini).
The [archived legacy stack](ops/release-deployment.md) retains its own Deployment
Preflight, Host Readiness and Production Smoke requirements.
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

Follow [the requirements and independent acceptance procedure](docs/operations/agent-verification.md#requirements-and-independent-acceptance)
and [requirements-acceptance.md](docs/operations/requirements-acceptance.md)
starting with the next eligible new development ticket. Before planning a new
feature, a change to user-visible behavior, interactions or business rules, or a
defect with unclear expected behavior, use the existing `grill-with-docs`
skill and record a short user expectations checklist. For a defect that
clearly restores existing behavior or a refactor that preserves behavior, Main
can skip clarification after recording the existing behavior or contract.
Resume clarification if a tradeoff remains unresolved.

When external inputs, persistent state, caches, or recovery flows are involved,
record the data trust boundary and the fail-fast or clean-retry strategy in the
expectations checklist. If the existing architecture prevents the approved
design or the implementation diverges from it, keep a `P0` blocker and pause
automatic worker dispatch for Ray's decision, even when tests pass.

When Mini Neon Main (AGY) has no automatic skill discovery or
`/grill-with-docs` command, explicitly read the existing
`/Users/ray/.codex/skills/grill-with-docs/SKILL.md`,
`/Users/ray/.codex/skills/grilling/SKILL.md`, and
`/Users/ray/.codex/skills/domain-modeling/SKILL.md` and its format files.
Use existing read-only permissions. Keep skill installation, skill content,
and document write permissions as they are.

Before approval, an independent Review Agent checks the plan against the
original requirements and confirmed scenarios. Main submits the expectations
checklist and revised plan together for the decision-maker to approve. Record
both approved versions, the source of approval, and its time. Worker starts
after approval. Record issues found early, actual rework, and extra time and
cost. A live pilot and any exception for review session continuity each need
explicit approval for the specific ticket. The first code review uses a fresh
independent session.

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
For Chinese output, use plain, natural language. Lead with the conclusion and
its practical effect, explain necessary terms, and separate verified facts
from inferences and unknowns.
Use data, comparisons, or figures when they help substantiate the argument.
Never invent evidence or citations. Match length and structure to the task;
simple answers do not need a full paper format or unnecessary formality.

## Verification routing

Local development runs only directly affected or newly added test nodeids, using
an existing Python environment against this worktree's source. From `services/trend_v3`,
use `PYTHONPATH=src python -m pytest tests/path.py::test_name` with the selected
interpreter. Test-only changes run
the changed tests; shared test helpers also require their directly affected
consumers. Shared production changes run the union of relevant consumer tests,
not whole service suites. Pure documentation/configuration changes need no local
backend run unless they affect a testable contract. Report missing dependencies
or blocked focused checks rather than claiming success.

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

The legacy backend and three remaining legacy Actions workflows were retired
with the old sources and tools. Any proposed restoration needs explicit
approval and the matching archived dependencies, tests and tooling. See
[legacy CI and restoration](docs/operations/ci.md#restore-the-full-backend-jobs).

**Trend V3** uses a Skill-driven rolling snapshot on Mini. Switching to a SHA
requires explicit authorization and `CI / required` success for that exact SHA
on GitHub `main`. Follow the [Mini release rules](services/trend_v3/AGENTS.md#deployment-on-mini).

**Legacy OpenTrader** (`gateway`, `legacy`, `account` and `prediction`) is
available as archived source. An approved legacy forward deployment still needs
trusted exact-SHA full-backend main CI, complete artifacts, source, lock and
runtime verification, fresh Host Readiness, the archived deployment wrapper
and Production Smoke. See the [preflight index](docs/operations/deployment-preflight.md)
and the [legacy release index](ops/release-deployment.md).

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

After publication, Main automatically launches a fresh independent reviewer in
a visible native Herdr pane. Use the same task tab unless the route below names
another location. Route by Main's verified live model and host.
The reviewer's model must come from a different company than Main's model.

- For any Codex or Gemini Main on Mini or Air, use Claude Code on `dmit-la`
  with `--model opus`, `--effort high` and `--permission-mode plan`, not in fast
  mode. Keep the reviewer read-only for the reviewed files, worktree, and Git
  paths. Open it in an interactive tab in this project's `dmit-la` space, with a
  title that matches the development tab. Record the actual model ID from live
  readback. Do not fall back to Claude Code on Mini or Air.
- For a Claude Main on `dmit-la`, use Codex `gpt-6.3-astra` on Mini or Air with
  `model_reasoning_effort="xhigh"`, `service_tier="default"`,
  `--sandbox read-only`, and `--ask-for-approval never`. Open it in an
  interactive tab in this project's space on that machine.
- For any other Main, use an approved reviewer model from a different company
  than Main's model. If none is clear, ask Ray.
- Ray's explicit choice for a task takes precedence.

Use the personal delegation-channel SOP for host launch mechanics. Before
releasing review work, verify Main's actual model and the reviewer's effective
model, effort or mode, tier where applicable, owning pane and session, explicit
brief ACK, and read-only enforcement by live readback. Stop if any required
check cannot be verified. Reuse the same verified reviewer for scope-local
repairs on the same target. Follow the
[post-publication review procedure](docs/operations/agent-verification.md#parallel-post-publication-review-and-delivery).
The reviewer reports to Main. Collect dots/Opus feedback in parallel. Record
observed Main and reviewer identities, local independent review, external
dots/Opus feedback, Main's disposition ledger, and exact-SHA CI separately.

Both Main and the independent reviewer must apply
[review-disposition.md](docs/operations/review-disposition.md). Before dispatch,
Main verifies the SHA256 digests of all four pinned documents from the
candidate object or staged index and prepares the Section 1 fixed inputs and
Section 4 reviewer brief with the trust boundary and failure-recovery strategy.
For an applicable change, include the approved user expectations checklist and
plan so the reviewer can verify the scenarios and the approved architecture.
The first code review uses a fresh independent session. Keep the reviewer
routing listed above, the standing PR publication authorization
from 2026-10-09, the reply and thread resolution authority from 2026-10-23,
`CI / required`, and separate merge and deployment approvals.
Main records an evidence-based disposition for each finding in the Section 3
ledger. The reviewer follows Section 2 to trace the approved flow and report
once per round, grouped by root cause and affected consumers. Follow the
[pin, offline update, and rollback rules](docs/operations/agent-verification.md#parallel-post-publication-review-and-delivery).

Main owns delivery through the recorded stopping condition or accepted handoff.
After publication and each push, before requesting or executing a merge, and
at each pending review or CI check, Main freshly retrieves PR state, head, base,
mergeability, exact-SHA checks, all review submissions, inline threads with
resolution state and nested comments, and conversation comments. Paginate all
collections. Use a durable task-owned wake/check mechanism and record the owner
and next check. Empty comments establish only that no feedback was observed.
A missing head CI run is unverified. Follow the
[authorized PR delivery loop](docs/operations/agent-verification.md#authorized-pr-delivery-loop).

For findings about trusted internal state or parameters, require a real
producer or lifecycle path, an explicit requirement in the brief, or evidence
of an unapproved regression to an existing `base` protection or negative
assertion. Reject out-of-boundary tampering assumptions, unreachable
combinations without either exception, and demands to expand approved
fail-fast or clean-retry behavior into local state stitching. Record verifiable
evidence for the rejection and clarify the approved design intent to the reviewer.
Patch size never justifies dispatching a repair or reclassifying the claim
as advisory. Retain the evidence for re-review and list each rejected original
`P0` or `P1` on its own line with its summary and evidence in readiness, merge,
and escalation handoffs.

Apply the blocker rules to validation gaps for untrusted input, reachable
lifecycle defects, and regressions the current diff introduces to existing
contracts or protections. Financial, identity, `UNKNOWN` resource ownership,
no-replay, and negative-assertion regressions block regardless of severity
label, changed lines, or subsystem scope. Fix and re-verify regressions or
obtain Ray's explicit disposition.

Subject to the circuit breaker, automatically batch confirmed in-scope `P1`
blockers and real bugs within the approved design and trust boundary with the
existing worker. Include valid `P2` findings that active Skill or project rules
require fixing. Preserve TDD,
negative assertions, and directly affected consumer checks. Record valid
advisory-only `P2` or `P3` items when behavior is verified and required proof is
complete. Confirm with Ray in normal chat before expanding the approved design
or changing a design expectation, contract, or existing test expectation.

Pause automatic worker dispatch and keep the candidate blocked if blockers
remain after three consecutive reviews (initial review plus two re-reviews),
or if cumulative repair net additions including tests exceed +50% of initial
candidate insertions (deletions for a pure-delete candidate) or +500 lines,
whichever threshold is crossed first. Apply the same pause for a `P0` mismatch
with the approved architecture, a repair that would touch an unapproved
downstream file, or a repair that introduces a confirmed regression. Give Ray
the ledger and cumulative diff statistics for a decision. For architecture,
Ray decides whether to redo the work under the approved design or formally
approve a change. Keep confirmed blockers open while dispatch is paused. See the
[feedback and repair procedure](docs/operations/agent-verification.md#feedback-ci-and-conflict-repair).

Main completes the disposition ledger even if the reviewer reports `PASS` or
"no blockers". A material proof gap on the candidate blocks the approval request.

Under the 2026-10-23 reply and resolution authority, Main posts the fix commit
and focused-check evidence in each relevant thread. Resolve inline threads only
after publication and verification. Reply to top-level comments and review-body
findings and track their dispositions.

Main requests Ray's merge approval only after the current-head routed local
independent review and the Section 3 disposition ledger are complete. Every
confirmed blocker, real in-scope bug, and protected regression needs a published
fix with focused verification and refreshed review, or Ray's explicit disposition.
Close material proof gaps and verify `CI / required` is `SUCCESS` on the
current PR candidate. Record declined out-of-scope and nonblocking items in the
merge handoff, including the line-by-line evidence for rejected original
`P0` and `P1` findings.

After explicit authorization, verify the repository, base `main`, open PR
state, expected head SHA, absence of conflicts, and `CI / required` success on
the current candidate. Use a bounded metadata refresh for unknown mergeability
and resolve actual conflicts within scope. Merge through GitHub with the
expected head. Continue collecting pending dots/Opus feedback in parallel.
Do not integrate through local `main` or direct push. See
[CI identity](docs/operations/ci.md) and the
[repository protections](docs/operations/repository-protection.md). Use dated
read-back evidence for settings. Old feature branches can carry workflows that
trigger duplicate runs. Do not synchronize or push solely to remove them.

## OpenTrader PR review publication

Main owns PR and issue publication, task-related feedback replies and resolution
of threads with published, verified fixes. The routed local independent reviewer
uses verified read-only access to files and Git and sends findings to Main.
A reviewer may publish its result comment only with Ray's explicit permission
for that PR.
Follow the [publication procedure](docs/operations/agent-verification.md#open-trader-pr-review-publication).

## Issue acceptance after delivery

Run every round of independent acceptance, including retests after fixes, in
a fresh session in a new visible pane in the owning development tab. Give the
session only the fixed candidate, its permissions, original requirements,
confirmed scenarios, and acceptance criteria. Exclude earlier conversations,
findings, conclusions and workarounds. Follow
[requirements-acceptance.md](docs/operations/requirements-acceptance.md) for
target-environment evidence in critical scenarios and justified equivalent
environments for ordinary scenarios. Use these results as evidence for
criterion-by-criterion issue acceptance and apply the existing closure gates.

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
