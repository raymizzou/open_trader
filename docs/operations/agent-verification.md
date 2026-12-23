# Agent Verification and Delivery

This runbook defines the project workflow with `AGENTS.md`; compatible global
guidance also applies, subject to higher-priority instructions.
Read it before selecting development verification, acceptance, merge or
deployment steps. Documentation and configuration-only work uses the
scope-specific exemptions below.

## Requirements and independent acceptance

Use [requirements-acceptance.md](requirements-acceptance.md) as the procedure
and [requirements-acceptance-cases.md](requirements-acceptance-cases.md) for
synthetic examples. Main starts this workflow on the next eligible new
development ticket.

1. **Clarify expectations.** Before writing the plan, Main uses the existing
   `grill-with-docs` skill for new features, changes to user-visible behavior,
   interactions or business rules, and defects with unclear expected behavior.
   Keep a short checklist with scenario IDs, sources, conditions, user
   actions, observable outcomes, and applicable environment and evidence
   requirements. For a fix that clearly restores existing behavior or a
   behavior-preserving refactor, record the prior behavior or contract that
   justifies skipping clarification. Resume clarification if a tradeoff
   remains unresolved.
   When external inputs, persistent state, caches, or recovery flows are
   involved, record the data trust boundary and failure-recovery strategy.
   Strictly validate untrusted external inputs, including user input, external
   API or web responses, and model-extracted output. For state files, caches,
   and internal parameters that only controlled local processes write and read,
   rely on code invariants by default. Guard only the explicitly listed cases
   of interrupted partial writes, missing files, or version migrations. Exclude
   deliberate edits to one syntactically valid field and manual mixing of files
   from different histories unless Ray explicitly includes them. If state is
   corrupt or prerequisites do not match, fail fast with an error or discard the
   invalid state and rerun. Get Ray's explicit confirmation before designing
   local state stitching, multi-stage withdrawal recalculation, or scaffolding
   with no callers.
2. **Review the plan and approve both records together.** Before requesting
   approval, have an independent Review Agent compare the plan with the
   original requirements and confirmed scenarios, including the trust boundary
   and exclusions. Check normal, failure and boundary paths, target
   environments, and verification for each scenario. Flag redundant state
   stitching and structures with no callers that fail-fast errors or a clean
   retry can replace. Keep excluded internal tampering and unconfirmed repair
   state machines outside the plan. Main resolves gaps, then submits the
   expectations checklist and revised plan together to the decision-maker.
   Record both approved versions, the source of approval, and its time.
   Worker starts only after explicit approval.
3. **Implement and review the code.** Worker implements the approved scenarios
   and design architecture and records the verification evidence. If the
   existing architecture prevents the approved design or Worker considers an
   architecture change, Worker pauses and reports it to Main for Ray's
   confirmation before changing course. Main gives the code reviewer the fixed
   candidate, approved expectations checklist with its trust boundary and
   exclusions, approved plan, and evidence. The reviewer verifies the
   scenarios, approved design architecture, and existing protections. Keep any
   divergence from the approved architecture as a `P0` blocker even when tests
   pass and outputs match. Main pauses automatic worker dispatch and asks Ray
   to choose whether to redo the work under the approved architecture or
   formally approve a design change. Keep the approved baseline until Ray
   decides. The first code review uses a fresh independent session under the
   existing route.
4. **Accept in a fresh session.** For each independent acceptance round,
   including a retest after fixes, Main opens a new visible pane in the owning
   development tab and starts a fresh session. Give it only the fixed candidate,
   permissions, original requirements, confirmed scenarios, and acceptance
   criteria. Exclude previous conversations, findings, conclusions, and
   workarounds. The acceptance agent derives checks from those inputs and
   records the candidate, observed results, environment, evidence, and limits
   for each scenario. Critical scenarios require target-environment evidence.
   For an ordinary scenario, an equivalent environment is acceptable if the
   evidence explains why any differences do not affect the result. Record
   missing evidence and its owner. Missing proof for a critical scenario
   blocks acceptance.

When Mini Neon Main (AGY) has no automatic skill discovery or
`/grill-with-docs` command, explicitly read these installed files within its
existing read-only permissions:

- `/Users/ray/.codex/skills/grill-with-docs/SKILL.md`
- `/Users/ray/.codex/skills/grilling/SKILL.md`
- `/Users/ray/.codex/skills/domain-modeling/SKILL.md` and its
  `CONTEXT-FORMAT.md` and `ADR-FORMAT.md` files

Keep skill installation and skill content as they are. Use only the existing
document and repository write permissions.

For the next eligible ticket, record which issues surfaced early and at which
stage, what rework actually occurred, and the additional time and cost. A live
pilot and any exception that carries a review session from one stage into
another each require explicit approval from the decision-maker for that ticket.

Before dispatching plan review, independent acceptance, or code review,
Main checks all four document pins using the
[candidate verification procedure](#parallel-post-publication-review-and-delivery).

## Implementation and TDD

After plan approval, implement within the approved scope in the isolated task
worktree. For new or changed behavior, including bug fixes, first add a focused
test that fails for the intended missing or incorrect behavior. Record the RED
result, make the smallest implementation change, then run that test and the
directly affected consumers. A failure caused only by missing dependencies does
not establish RED. For behavior-preserving refactors, run the existing focused
contract tests before and after the change. Documentation and configuration
exemptions below remain valid; a skill does not add another approval requirement
when the project already grants an exemption.

Delegate implementation only when the user or applicable instructions authorize
it. Give the worker the approved scope, worktree, and verification contract.
The 2026-12-05 OpenTrader default assigns investigation, planning, dispatch,
verification, acceptance, and all Git and GitHub writes to Neon Main. On Mini,
start AGY with `agy --dangerously-skip-permissions` (without `--agent mini-main`,
which drops shell/write tools in AGY CLI) and verify the startup reads. Main reads
`/Users/ray/.gemini/config/agents/mini-main/agent.md`,
`/Users/ray/.codex/AGENTS.md`, and the target checkout's `AGENTS.md` at task start.

After plan approval, use native `hc` to start a fresh worker in a visible pane
in Main's verified task tab. Use the installed delegation-channel SOP to resolve
IDs and assemble the argv from this template:

```text
hc run --bg --json --name <task-worker> --cwd <approved-worktree>
  --parent <verified-main-terminal>
  --label herdr.space=<verified-space> --label herdr.tab=<verified-tab>
  -- codex --no-daemon -C <approved-worktree>
  -m gpt-6.2-sol -c 'model_reasoning_effort="high"'
  -c 'service_tier="fast"' <initial-task>
```

Main checks the live parent, `herdr.space` and `herdr.tab` labels, actual app
pane in that tab, session, cwd, and foreground argv. Use `hc read` and the
session's effective settings to verify model, effort and tier. The worker uses
`gpt-6.2-sol` with `high` reasoning. Codex can display `fast` in the footer
for the effective `priority` tier. If Codex shows an `Update available` popup,
inspect it with `hc read`, dismiss it cleanly, and verify readiness before
sending the brief. Collect the worker's explicit ACK of the batch ID, worktree,
scope and exclusions before edits. A 180-second `hc wait` return of `still running`
is a bounded wait check-in. Re-wait in a separate call under the existing check
cadence. Use actual reads, edits or tool execution to record progress. Assess a
stall after ten continuous minutes without that evidence under the recovery
procedure below.

After first publication, Main automatically dispatches the routed independent
read-only local reviewer in the location named by its route. The author and
reviewer are different agents. Collect external dots/Opus feedback in parallel. Follow
[post-publication review](#parallel-post-publication-review-and-delivery) for the
Main-to-reviewer routing, fail-closed read-only checks, and review target. Retain
the approved policy for existing sessions and any user-selected model or
delegation surface.

### Implementation impact map

Main owns investigation, requirements, planning and acceptance. Before
implementation, keep one concise impact map with the approved plan and worker
brief. Map each changed behavior to its production seam and direct consumers,
exact affected test nodeids, old expectations to migrate and assertions to
preserve. Use source/caller evidence to identify consumers, including across
services for shared production changes. Mark unknown impacts explicitly and
update this same map when evidence changes. This is planning evidence, not an
additional gate or a reason to run a full suite.

For serial-to-concurrent migrations, include these checks in the map:

- Match orders/results by request, order, session and audit identity, rather than
  arrival position or a fixed order number.
- Wait for the actual completion event or thread/Future completion before
  observing terminal state. For example, `Event.is_set()` is an observation,
  not a wait for an asynchronously produced event.
- State whether an assertion concerns a historical return snapshot or fresh
  public state. After the original sender completes, fetch current state when
  testing current resource ownership; do not treat an old snapshot as fresh.
- Keep an independent real-time watchdog for synchronization, separate from
  controlled business time. Retain cleanup and negative regression evidence.

Preserve financial, identity, UNKNOWN resource ownership and no-replay
protections, along with success, boundary and negative assertions. Give the
worker the approved public seams, exact cases, independent expectations and
verified runner commands. Keep that same contract and per-case evidence available
for local independent and external review. Do not re-approve unchanged
cases or duplicate the TDD cycle across roles.

### Scope expansion and reassessment

Pause expanded repairs when modules/services, behavior, architecture, risk or
expected effort/time materially exceed the approved plan. Main may do bounded
read-only classification and representative checks before discussion; it need
not establish every cause first. Group failures by confirmed common cause:
old expectations, fixture/observation problems, production regressions and
unknowns. A failure count is not a count of independent defects; no numeric
failure threshold replaces this assessment.

Main presents the following before requesting approval for expanded work:

- Cause groups and unknowns, target paths/modules, changed behavior and impact
  relative to the approved contract.
- Repair batches by common cause, dependencies/order, verification nodeids,
  preserved assertions, completion and renewed-pause conditions.
- Risks, exclusions, effort/time uncertainty and viable continue, narrow or
  split options with their costs.

Obtain user approval before expanded implementation. Routine in-scope fixture,
field, serialization, assertion or observation-timing corrections that preserve
the approved contract do not need repeated approval. Do not silently absorb a
material expansion into such corrections.

### Approved worker batches

Main owns overall assessment, planning, progress, acceptance, Git and publication.
An approved batch authorizes its worker to complete same-cause scoped repairs
autonomously, including routine fixture, field, serialization and observation
corrections. Preserve original failures and protected assertions; batch findings
and results instead of stopping for a release instruction after every test or
small correction. Escalate material scope, contract, architecture, risk or effort
changes through the reassessment procedure above.

Use the same worker for in-scope repairs to the same target and architecture.
Give the worker an updated brief when needed. Use a fresh worker for a new target.
The worker owns TDD and uses Git read-only. Dispatch the routed local independent
reviewer after publication and collect dots/Opus feedback in parallel. Do not
add agents merely to satisfy a skill recipe.

### Task state and recovery

Keep isolated task worktrees and essential evidence in durable directories,
never only in `/tmp`. Unique briefs can use `mktemp -d` under a persistent parent.
Maintain one compact task-state record: task and owner, completed work, pending
issues, branch/SHA, unsaved or uncommitted edits, active commands/handles, live
session/pane identity, next action and owner. Keep issue acceptance owner/status
and evidence distinct from publication, review, CI and deployment. Update it after
a batch or commit; do not add a manual handoff after each tool call.

Keep append-only execution evidence. Record each execution once with command,
test scope, code identity (including uncommitted changes where applicable),
environment, exit status and original log reference. Preserve failures and
exact-SHA limits; a later pass does not erase them. Handoffs link existing records
and update changed facts. Do not copy full histories, rebuild all impact maps or
hash every repository file for each small repair. Final task diff and version
checks remain required. Test-only repairs cover affected shared-helper consumers
but do not re-audit unrelated production code.

On capacity or connection interruption, first check active execution handles so
an in-flight command is not duplicated. Verify the state record against the
actual worktree, dirty/unsaved edits and live session/pane ownership. Preserve
saved work and distinguish missing evidence from completed work; do not guess
why temporary data disappeared or repeat completed commands to reconstruct a
handoff. Do not move or delete other tasks' worktrees.

Check workers on notification or ten minutes after the previous check. Read the
current batch handoff, verify live session/handles, and inspect only new execution
evidence. Record batch ID, handoff path, last actual progress and next check time.
Actual reads, edits or tool execution establish progress; a `working` badge alone
does not. Log silence alone is not a stall. Report unverifiable live-command
progress once as unverified, then only on state change; preserve active commands.
Evaluate the ten-minute no-progress threshold at these checks, without adding
deadline polling. The capacity exception below does not change ordinary cadence.

### Worker capacity recovery

Main owns recovery from a transient model-capacity error. Do not stop at the first
error to ask the user to type `go`. This is a bounded recovery policy, not a daemon
or permission to relaunch a worker blindly.

1. Verify the live task, assigned batch, session/model, worktree, latest actual
   progress and active commands/queued retries. Preserve saved and dirty work.
   Retry only after the failed turn has settled and no command or retry remains
   running or queued. Never interrupt or duplicate a tool, test, edit or submission.
   A stale capacity banner on a recovered worker does not justify another retry.
2. Retry the same batch in the same session and current model once after that
   verification. If that turn again fails with capacity and settles, allow at most
   two further retries, after 60 and 120 seconds respectively. Recheck identity
   and active commands before each attempt. Record attempt, delay, result and last
   real progress in durable task state. Stop retries as soon as actual work resumes.
3. When three retries are exhausted or ten continuous minutes pass without actual
   progress, report the verified blocker and waiting/model-change options. The
   user decides model changes. Do not silently change model, reasoning effort,
   service tier, credentials, permissions or infrastructure, or start a new session.

This narrow exception supersedes blanket no-auto-retry/first-capacity-error-stop
rules. Approval denials and scope, contract or architecture questions are not
capacity errors. Recovery does not expand scope, authorize rerunning active or
completed commands, or change test/CI timeouts. Ordinary connection failures
still require verified state before resuming the original session/model; report
confirmed ten-minute inactivity rather than continuing blind retriggers.

## Development verification

Run only directly affected or newly added test nodeids locally, in an existing
Python environment with the current worktree's source explicitly selected.
From `services/trend_v3`:

```sh
PYTHONPATH=src python -m pytest tests/path.py::test_name
```

Use that environment's Python executable (for example `.venv/bin/python`) when
needed; do not accidentally test an installed copy from another checkout.
Test-only changes run the changed tests. Shared test helpers also require their
directly affected consumer tests. Shared production modules require the union
of relevant consumer tests, not entire suites. Record the selected
nodeids and why they cover the change, exact SHA, command, environment and results.
Pure documentation/configuration changes need no local backend run unless they
affect a testable contract; CI planner/workflow contracts need focused regression
checks. Missing dependencies or unavailable environments are blockers to report,
not passing evidence. Keep TDD, relevant stability checks and independent review.

See the [service instructions](../../services/trend_v3/AGENTS.md) for the
Trend V3 package, lint and test commands.

GitHub CI runs Trend V3 lint and unit tests on PRs targeting `main`, every
GitHub `main` push and separately authorized main-only manual dispatch with
no inputs. The exact `github.sha` is checked out and verified. The fixed
`required` job depends only on a successful `trend_v3` job. Documentation-only
changes run these checks as well. Feature pushes without a PR and tag pushes
do not trigger this workflow. No concurrency group cancels earlier runs.
Verify successful PR `CI / required` before merge. Disabling PR coverage
requires Ray's explicit approval. See [CI identity and scope](ci.md).

The legacy full-backend tools and workflows are archived. Any approved
restoration follows [the archived contracts](ci.md#restore-the-full-backend-jobs).
Trend V3 CI establishes service lint and unit-test results for its candidate.
Deployment checks and approval are separate.

## Test design and stability

These principles apply to all tests, including new tests and stability repairs;
they do not change the scope-specific verification routes above.

### Preserve the contract

- State the behavior being protected before changing a test. Keep success,
  boundary, and negative assertions: expired facts must still fail, and a
  service must remain unavailable until all required recovery work completes.
- Preserve production deadlines, fail-closed checks, ordering, cancellation,
  and resource-cleanup guarantees. A stability repair must not silently change
  business behavior; obtain explicit user approval for a contract change.
- Do not skip/xfail failures, weaken assertions, inflate business deadlines or
  test timeouts, remove coverage, or add retry-until-green logic merely to make
  a run pass. Existing approved scope exemptions remain unchanged.

### Separate business time from scheduling

- Use an injected or narrowly scoped controllable clock for expiry, cooldown,
  and other business-time boundaries; advance it deliberately across the
  boundary and verify both sides. Do not make a valid fixture expire just
  because startup, CI load, or worker scheduling consumed a tiny real budget.
- Coordinate concurrent work with observable completion events, barriers, or
  conditions tied to the actual state transition. Arbitrary sleeps are not
  proof that work started or finished; bounded polling is acceptable when no
  completion signal is available and checks the real condition.
- Keep a bounded real-time watchdog independent of the controlled clock so
  hangs still fail. Separate startup/synchronization budgets from the business
  deadline being asserted; justify any watchdog adjustment with evidence while
  preserving the original contract, rather than simply increasing a timeout.
- Isolate clock overrides and restore them during teardown. Do not globally
  patch shared clock functions in ways that affect unrelated threads, event
  loops, subprocess supervision, or watchdogs. Release waiters and reclaim
  threads/processes/resources on failure as well as success.
- Retain real integration and separate timeout, cancellation, and cleanup
  tests. When elapsed time, scheduling, latency, or throughput is itself the
  contract, test it with real time and justified bounds/environment assumptions;
  controlled time must not replace that evidence. Fake clocks are not required
  for tests that do not benefit from them.

### Keep tests efficient without losing evidence

- Cover a data matrix at the smallest observable behavior entry point that
  protects its contract. Keep real CLI, storage, renderer and external-boundary
  cases for integration, failures and side effects. Do not repeat expensive
  setup merely to check another pure input combination.
- Fast-forward business time only across intervals with no scheduled input or
  required observation. Retain observable transitions and meaningful boundary
  instants. Leave trading-window, timeout, cancellation and thread-synchronization
  tests at their intended boundaries.
- Share immutable inputs when useful. Isolate writable state and clock overrides
  where test order or concurrency could otherwise affect the result.
- Compare the same cases, interpreter, instrumentation and isolation before and
  after a speed change. Report statuses, per-case and total timings, and work
  counts separately from profiled time. Verify that existing independent
  assertions still reject representative wrong behavior; retain failed logs.
  There is no universal seconds threshold.

For example, the native-cash entry and single-item Kelly fixtures in
`services/trend_v3/tests/test_paper_entry.py` retain real submission, pending
reconciliation and display refresh before advancing empty waits to the stored
plan close. The cash tests retain the CLI and SQLite path through fill and
no-replay checks. Historical Kelly coverage also retains the renderer CLI and
reader binding checks. A mixed-market opening test must retain the complete schedule:
jumping to the first order's close could skip another market's submission or
approval deadline. Do not apply that shortcut to the shared default clock.

### Diagnose and verify repairs

1. Keep the original failure, exact SHA, command, environment, worker count,
   and logs. Reproduce and distinguish a product defect, invalid fixture,
   scheduling dependency, or environmental blocker before choosing a repair.
   A tight timeout or one green rerun alone does not prove a test is flaky;
   report an unconfirmed diagnosis as such.
2. After an authorized repair, show regression/negative evidence that the test
   still rejects the original wrong behavior. Where needed, use a temporary
   targeted mutation or fault injection and verify that it fails; do not publish
   the mutation. For example, accepting expired data or declaring readiness
   before every recovery worker finishes must still fail the test.
3. Repeat the affected tests with reproducible settings in serial and relevant
   supported concurrency. Exercise
   controlled scheduling delays/alternate interleavings, then run the required
   affected-scope checks. Record repetition counts, settings, and every outcome;
   a later pass does not erase a failed attempt, and repetition alone does not
   prove correctness. Diagnostic retries must not turn failures into success.
4. Report all failures and any remaining uncertainty or blocked verification.
   Main stages/commits only the exact changes and publishes the task update, then
   obtains refreshed independent review of the published head/base. For unpublished
   local-only work, restage task files and review `git diff --cached` without
   publishing. Existing exact-SHA, conflict-resolution, CI,
   and approval requirements still apply.

## Verification and deployment boundaries

Development verification, trusted CI, deployment verification and issue
acceptance provide different evidence. Each result applies to the exact SHA
and scope it verified.

- Trend V3 follows the [Mini release
  rules](../../services/trend_v3/AGENTS.md#deployment-on-mini), with explicit switch
  approval, CI evidence for the exact final main SHA and read-only host checks.
- The [archived legacy stack](../../ops/release-deployment.md) still requires
  trusted full-backend evidence for an authorized forward release, with
  [Deployment Preflight](deployment-preflight.md), fresh read-only Host Readiness
  and Production Smoke. The pinned runbooks retain the command, artifact,
  environment, readiness, Smoke and rollback contracts.
- Pure documentation, configuration, test-only and unrelated changes are exempt
  from deployment gates. Run development verification relevant to the change.
  Complete applicable [issue acceptance](#postdelivery-issue-acceptance) and
  record deployment N/A with a reason for a nondeployable deliverable.

## Authorized PR delivery loop

Main is the existing delivery owner, not a new permanent agent. The bounded loop
covers the approved implementation, verification and blocker repairs. Task-branch
publication has the standing authorization below. The 2026-10-23 user decision
authorizes Main's task-related feedback replies and verified addressed-thread
resolution as detailed below. Read-only review,
diagnosis and webhook observation do not grant write authority. Once authorized,
continue that loop without repeated reminders. Escalate changes to scope,
behavior, architecture, risk or test contracts. Preserve other workers' work.
This procedure coordinates [#293](https://github.com/raymizzou/open_trader/issues/293),
[#271](https://github.com/raymizzou/open_trader/issues/271) and
[#214](https://github.com/raymizzou/open_trader/issues/214).

### First reviewable implementation

The first reviewable implementation covers the approved scope with enough
evidence for independent review. Complete the new/changed and known directly
affected tests; for shared production changes, run the relevant consumer union.
Known confirmed affected failures must be handled before publication; passing
only new core tests does not establish this condition. Complete applicable
focused/security checks and add the dated operator-facing `CHANGELOG.md` entry.
Documentation-only work uses diff inspection and `git diff --check`, without
local backend tests. First publication does not require later improvements or
completed remote CI.

Standing user authorization dated 2026-10-09, scoped to `raymizzou/open_trader`
across machines and checkouts, requires Main to promptly stage/commit only the
task files, push the task branch and open a normal (non-draft) PR targeting
`main`, or update its existing PR. Do not ask again for push or PR permission.
Explicit local-only, no-push, do-not-publish or draft instructions override this
default. Workers never publish. This authorization also covers Main's task-local
repair commits/pushes to the same open PR without repeated permission. After
merge, use a new isolated repair branch and PR with the same publication authority
and separate merge authorization; a closed PR cannot receive the repair. This
publication authority grants no
force-push, direct `main` push, automatic merge, release/tag or deployment authority.
This standing authorization supersedes older requirements for completed review
before publication or separate push/PR permission.

Publish before local independent review, dots/Opus feedback, repair closure,
final acceptance or merge. Do not wait for complete branch CI, add unneeded
local full suites, or iterate on nonblocking polish before the first PR. Once
published, dispatch the routed independent local reviewer and collect dots/Opus
feedback in parallel. Publication starts the review handoff.

Verify the remote PR exists, its URL and exact head/base, and that its head
matches the pushed task commit. Record issue scope, local verification, known
limits, unverified work, pending review and CI. Report actual Git, authentication,
network or PR access/publication failures; do not label standing authorization
as pending permission. Claim dots has started only with observed evidence.

### Parallel post-publication review and delivery

After PR publication, Main automatically starts a fresh independent reviewer in
a visible pane. Use the same owning task tab unless the route below names
another location. Use the personal delegation-channel SOP for host launch
mechanics and the verified parent, labels, pane, session, cwd, foreground argv,
and explicit brief ACK checks from
[implementation setup](#implementation-and-tdd). Route by Main's verified live
model and host. The reviewer's model must come from a different company than
Main's model.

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

Before releasing review work, verify Main's actual model and the reviewer's
effective model, effort or mode, tier where applicable, owning pane and session,
explicit brief ACK, and read-only enforcement by live readback. If a required
check cannot be verified, stop the dispatch. Reuse the same verified reviewer
for scope-local repairs on the same target. The reviewer uses Git read-only
and reports to Main.
Main collects external dots/Opus GitHub feedback in parallel.

Main and the independent reviewer must apply
[review-disposition.md](review-disposition.md) on each initial review and
re-review. Before dispatch, Main verifies all four pins as described below, prepares
the Section 1 fixed inputs and Section 4 brief, and attaches Sections 1–3 or
directs the reviewer to the hash-verified candidate object or staged index.
Include the data trust boundary, exclusions, and failure-recovery strategy in
the fixed inputs and brief.
For changes that follow the requirements workflow, include both the approved
user expectations checklist and the approved plan.
The reviewer performs the Section 1 identity and context checks and submits
one report per round grouped by root cause under Section 2.

For findings about trusted internal state or parameters, cite the actual
producer or lifecycle code path that can create the state. Check normal
interruption, scheduled cleanup, and migration where applicable. This evidence
requirement has two exceptions. The brief can explicitly require the case, or
the reviewer can show that the candidate introduced an unapproved regression
to an existing `base` protection or negative assertion. Omit unsupported
internal-tampering scenarios from the report, including advisory items.

- Published PR reviews pin the PR URL, state, and full base and head SHAs. Use
  `git diff <base>...<head>`.
- Explicitly unpublished local-only reviews use the Section 1 staged-index
  target.
- Personal control-file reviews use the exact diff against the backed-up source
  files in the Section 4 candidate and context fields.

The following files are verbatim copies from Agent Harness commit
`95f4efe504c6926df099c86a29538076b2ae433f`:

| Agent Harness path | OpenTrader path | SHA256 |
| --- | --- | --- |
| `docs/requirements-acceptance.md` | [`docs/operations/requirements-acceptance.md`](requirements-acceptance.md) | `6be6ea185f81feba70e8e37d32e3e6b7e0b58050a6220a0b0108fb98d2021c10` |
| `docs/requirements-acceptance-cases.md` | [`docs/operations/requirements-acceptance-cases.md`](requirements-acceptance-cases.md) | `14eeca3c3539eefb8e633dc0287ef9003093f6e95a6ff4c72369b40633e8a256` |
| `docs/review-disposition.md` | [`docs/operations/review-disposition.md`](review-disposition.md) | `e7f059ae6b2c6669f3829efbe538c5c403b7d66c5d0291794f3adfebfb3f7a26` |
| `docs/review-disposition-cases.md` | [`docs/operations/review-disposition-cases.md`](review-disposition-cases.md) | `41ed29a21fed0bf0547490a118a0ecce460b7b50b82ca86c1be16727df500c15` |

Before dispatching plan review, independent acceptance, or code review, run
the four checks for the applicable target. For plan review before there is an
implementation candidate, use the fixed project rules commit for the task. For
a committed target, set `review_head` to the full pinned SHA. Enable `pipefail`
so a failed Git read fails the pipeline. Stop immediately if any read or hash
command fails, or any SHA256 digest differs from its pin above.

```bash
set -o pipefail

# Published or committed candidate
git show "${review_head}:docs/operations/requirements-acceptance.md" | shasum -a 256
git show "${review_head}:docs/operations/requirements-acceptance-cases.md" | shasum -a 256
git show "${review_head}:docs/operations/review-disposition.md" | shasum -a 256
git show "${review_head}:docs/operations/review-disposition-cases.md" | shasum -a 256

# Explicitly unpublished local-only staged candidate
git show :docs/operations/requirements-acceptance.md | shasum -a 256
git show :docs/operations/requirements-acceptance-cases.md | shasum -a 256
git show :docs/operations/review-disposition.md | shasum -a 256
git show :docs/operations/review-disposition-cases.md | shasum -a 256
```

**Offline update.** In an isolated OpenTrader branch and PR, update the four
files as a set from one selected Agent Harness commit. Copy changed files
verbatim and verify byte parity for all four, including any unchanged file.
Check relative links offline. Hash the working-tree copies with
`shasum -a 256` only during offline update maintenance before staging. Record
the source commit and all four pins together in the same PR. When upstream
rules change, update the corresponding workflow sections in `AGENTS.md` and
`docs/operations/agent-verification.md` in that PR. Keep personal rules and
installed skills outside this update.

**Rollback.** Use an isolated PR for each type of rollback.

- To roll back a later update, restore the four files, source commit, all pins,
  and corresponding workflow sections in `AGENTS.md` and
  `docs/operations/agent-verification.md` together from the previous OpenTrader
  commit. Verify all four SHA256 digests from the rollback candidate's Git
  objects and run `git diff --check`.
- To roll back only the `#36` adoption, remove `requirements-acceptance.md` and
  `requirements-acceptance-cases.md` under `docs/operations/`. Restore
  `review-disposition.md`, `review-disposition-cases.md`, and both pins to the
  pre-`#36` OpenTrader versions, sourced from Agent Harness commit
  `056ef6b38c8fe2c7beeeedae2a95f8486d57699f`. Restore the corresponding sections
  and pins in `AGENTS.md` and `docs/operations/agent-verification.md`.
  Verify the restored pair's digests, confirm both removed paths are absent
  from the candidate tree, and run `git diff --check`.
- To roll back both the `#20` and `#36` adoptions, remove all four files and
  restore the pre-adoption sections of `AGENTS.md` and
  `docs/operations/agent-verification.md`. Restore the affected sections in
  direct consumers such as `services/trend_v3/AGENTS.md` to their pre-adoption
  versions. Remove any remaining links or section references to the removed
  documents. Confirm all four paths are absent from the candidate tree, check
  relative links and anchors across all restored or updated files, and run
  `git diff --check`.

Record the observed Main model and reviewer model, effort or mode, applicable
tier, read-only enforcement, session, pane, and brief ACK in task state, review
tracking, and handoff records. Record local independent review, external
dots/Opus feedback, Main's disposition ledger, and exact-SHA CI separately.
Record each review's target, evidence, result, and limits. When head or base
changes, assess findings against the new target and refresh applicable review
and CI evidence.

Main owns a durable task-specific wake/check mechanism while external review or
CI is pending. Record the mechanism/handle, monitoring owner, last retrieval and
next check in task state; verify that the wake/check is actually scheduled or
running. A single read is a snapshot, not an ongoing listener. Empty comments mean
no feedback observed, not completed review. Claim dots/Opus has started or completed
only from observed review evidence. Preserve pending/unknown status otherwise.
Continue the feedback loop below until its recorded stopping condition or accepted
handoff. Apply the merge-request gate below. Pending dots/Opus feedback can
continue after an explicitly authorized merge.

### Feedback, CI and conflict repair

After publication and every push/update, before requesting or executing an
authorized merge, and at each pending-review/CI check, Main freshly retrieves:

- Current PR state, head/base SHAs and mergeability.
- All review submissions, inline threads with resolved/unresolved state and all
  nested comments, and conversation comments, from every source.
- Checks actually attached to the exact PR/head SHA, with their actual results.

Paginate every collection, including nested thread comments. Record retrieval time,
identities and completeness; incomplete reads are not a complete feedback check.
A missing candidate CI run is not PASS. Preserve formal PR-to-main and main-push
CI plus the separately authorized main-only manual workflow. Follow the
[mandatory PR coverage rule](ci.md) for trigger changes; this feedback procedure
does not authorize manual dispatch, changing checks or bypassing failed CI.

Main applies the Section 3 ledger in [review-disposition.md](review-disposition.md)
to all routed local reviewer and external dots/Opus findings. Record each
disposition with its source URL, evidence, blocking decision, and owner. Record
inline thread state separately. Track top-level and review-body findings in the
ledger.

First check the trust boundary and the trigger path. Reject internal tampering
outside the approved boundary and demands to extend approved fail-fast or
clean-retry behavior into local state stitching. Reject internal-state
combinations with no real producer or lifecycle path unless the brief explicitly
requires the case or the candidate regresses an existing `base` protection or
negative assertion. Record verifiable evidence for each rejection, such as the
locations of all checked writers and which values they can produce. Do not
dispatch a repair or relabel a rejected scenario as `P2` or optional, even for a
few-line patch. Keep the evidence for re-review. In every readiness or escalation
handoff to Ray, list each rejected original `P0` or `P1` on its own line with
a summary and evidence that disproves it.

Apply the existing blocker rules to missing validation of untrusted external
input and to defects reachable through real producers, interruptions, cleanup,
or migrations. The trust boundary and low probability do not justify rejecting
these findings or a confirmed regression to an existing `base` protection.
Regressions introduced by the current diff to existing contracts or protections
always block, including financial, identity, `UNKNOWN` resource ownership,
no-replay, and negative assertions. Severity labels, unchanged lines, and
non-goal subsystems do not waive this rule. Fix and re-verify these regressions
or obtain Ray's explicit disposition.

Subject to the circuit breaker below, automatically assign one batch to the
existing worker for confirmed `P1` blockers and real bugs that fit the approved
scope, design architecture, and trust boundary. Include valid `P2` findings
that an active Skill or project rule requires fixing. Preserve TDD and directly
affected consumer checks. Record valid advisory-only `P2` or `P3` findings
without a blanket fix round when behavior is verified and proof is complete.

An implementation that diverges from the approved design architecture or an
existing architecture that prevents the approved design is a `P0` blocker.
Main immediately pauses automatic worker dispatch and asks Ray whether to
redo the work under the approved architecture or explicitly approve an
architecture change. Passing tests and matching outputs leave the blocker open.
Keep the approved baseline until Ray decides.

**Review circuit breaker.** Main immediately pauses dispatch of a new repair
round and keeps the candidate blocked when any of these conditions applies.

1. Three consecutive code-review rounds (the initial review and two repair
   re-reviews) leave one or more blockers in round three.
2. The cumulative review-repair diff from the initial review head to the
   current head, including tests, has net additions (insertions minus deletions)
   greater than 50% of the initial review candidate's insertions or greater
   than 500 lines, whichever threshold is crossed first. For a candidate that
   only deletes lines, use its initial deletions for the percentage.
3. The candidate has a `P0` design-architecture mismatch, a proposed repair
   would touch a downstream file outside the approved plan, or a repair patch
   introduces a new confirmed regression.

Send Ray the ledger with pending findings, one line of summary and verifiable
evidence for each rejected original `P0` or `P1`, and cumulative diff statistics.
Keep confirmed blockers open, including design-architecture mismatches.
Wait for Ray's decision before dispatching another repair round. While the
circuit breaker is active, the candidate cannot pass review or merge.

Reviewer `PASS` or "no blockers", empty comments, outdated markers, and green CI
do not establish resolution or replace missing current-candidate verification.
Supply any missing material proof before requesting merge approval. When Main
declines an out-of-scope enhancement or unplanned subsystem, Main
records the nonblocking rationale in the Section 3 ledger and clarifies the
approved design intent to the reviewer through the existing local or PR channel.
Reopen those findings only on new candidate evidence. Confirm with Ray in
concise normal chat before expanding the approved design or changing any design
expectation, contract, or existing test expectation or fixture semantics.
Continue independent in-scope work where possible. Record any disputed or blocked
decision with its reason, the decision needed, and the next owner.

After focused checks, Main stages, commits, and pushes only task changes to the
same open PR under standing publication authority. Refresh independent review
and feedback. Main replies in relevant threads with the published fix commit
and focused-check evidence. The 2026-10-23 authorization covers these replies
and verified resolutions. Resolve an inline thread only after the fix is
published and verified. Read back the resolution state. Reply to top-level
comments and review-body findings and track the dispositions in the ledger.
Reviewer results provide evidence to Main. GitHub approval and merge require
their applicable authority.

After merge, repairs require a new isolated branch and PR and separate merge
authorization. Track final exact main SHA, run, attempt and actual CI result;
merge success is not CI success. A newer main alone does not require rebasing,
merging it into the feature branch, pushing or rerunning for CI freshness. Resolve
actual conflicts within scope; preserve other workers' commits and test intent.

### Review completion, authorized merge and stopping conditions

Main actively requests Ray's merge approval only when all four conditions hold
for the current PR candidate.

1. The routed local independent reviewer for Main's verified model has completed
   the current published `base...head` review under
   [review-disposition.md](review-disposition.md). Main has completed the
   Section 3 disposition ledger and recorded live readback of the reviewer's
   effective model, effort or mode, and read-only enforcement. A reviewer verdict
   alone cannot satisfy this condition.
2. Every confirmed blocker has a published fix with focused verification and
   refreshed current-candidate review, or Ray's explicit disposition. This
   includes confirmed P0/P1 findings, real in-scope bugs, and regressions the
   diff introduces to existing contracts or protections, including financial,
   identity, `UNKNOWN`, no-replay, and negative assertions.
3. All material verification and proof gaps on the current candidate are closed.
   Record a reason and owner for each nonblocking advisory or declined
   out-of-scope item. Advisory P2/P3 items can remain with that disposition.
4. `CI / required` from GitHub Actions (app ID 15368) is `SUCCESS` on the
   exact current PR candidate.

Record fresh complete feedback and concise dispositions in the merge handoff.
Include declined out-of-scope and nonblocking advisory items. List every
rejected original `P0` or `P1` on its own line with a summary and verifiable
evidence that disproves it.
Main owns unfinished verification, review, and repairs. Continue pending
dots/Opus collection alongside delivery.

After explicit user authorization for that PR's GitHub merge, Main verifies the
repository, base `main`, open state, expected head SHA and absence of conflicts,
then merges through GitHub with the expected head. Unknown mergeability needs
a bounded metadata refresh; an actual conflict needs scoped resolution. Verify
successful current PR `CI / required` before merge. Do not rebase/synchronize
solely because main advanced. Keep fresh feedback and mergeability evidence without
waiting for pending feedback to finish. See [CI identity](ci.md).

Main monitors until the authorized completion or accepted handoff,
cancellation/closure, or a specific external/authorization blocker. Record that
stop reason, remaining responsibilities and their owner. Never abandon unresolved
work without an owner. Merge/deployment completion does not imply issue acceptance;
record its separate owner, evidence, pending criteria and next check under
[postdelivery issue acceptance](#postdelivery-issue-acceptance). A broader instruction
to monitor through merge retains that stopping condition and hands off later
acceptance explicitly. Separate user approval is still required for GitHub
merge; reviews and CI do not authorize merge/auto-merge, approval on the user's
behalf, release/tag creation, deployment, trading or repository/security changes.
PR-head and synthetic-merge evidence never replace final-main push/manual deployment
evidence. Existing deployment and cleanup rules remain unchanged.

### Worker lifecycle

At handoff acceptance, the owning Main must immediately close each eligible
task-owned worker/reviewer pane. Eligibility requires saved work (committed or
durably handed off), settled commands, a recorded accepted handoff, and all
assigned/exclusive duties complete or explicitly accepted by a named new owner.
This includes fixes, CI problems, conflicts and monitoring. Verify current task,
session, terminal and app pane ownership before acting; a DONE/idle badge alone
does not establish eligibility. Keep active or foreign sessions/panes untouched;
unverified ownership or command state prevents closure.

Use the installed surface's supported operations for the exact eligible child.
Fresh terminal and app readback must prove both that the session ended and that
the pane is absent. Session exit alone is insufficient when its pane remains;
close that verified task-owned pane and read back again. Record task/batch and
session/terminal/pane IDs, time, acceptance and ownership evidence, closure result
and readback references in the existing task state. If closure is blocked or
readback is unavailable, record the blocker or UNKNOWN and next owner/action;
do not claim closure.

For any retained child, record its concrete unfinished duty or retention reason,
owner and next review time/event. Hypothetical future repairs are not a retention
reason. On existing ten-minute checks and before Main goes idle, reconcile own
children with their durable handoffs, including handoffs whose notification
failed, and apply the same acceptance and closure checks. Do not add a timer,
sweep other tasks or close a child merely because a handoff says DONE.

Preserve saved work, commits and recoverable session evidence. Apply the same
handoff acceptance and readback steps to the routed local independent reviewer.
Main retains delivery, review evidence, external dots/Opus collection and repair
ownership until the stopping condition above.

Ending a session is separate from deleting a worktree or branch. Follow
[post-closure local cleanup](#post-closure-local-cleanup) and the locked
[`post-close-cleanup`](../../.agents/skills/post-close-cleanup/SKILL.md) skill at
issue close time; outside close-time cleanup, worktree deletion still requires
GitHub merge, explicit user confirmation in chat, and a clean worktree under
[AGENTS.md](../../AGENTS.md#delivery-boundaries).
Never delete dirty work. These rules do not authorize closing existing sessions
as part of documentation work.

### Post-closure local cleanup

When Ray says an issue can close (or right after closing it), the owning Main
uses [`post-close-cleanup`](../../.agents/skills/post-close-cleanup/SKILL.md)
in two interactive steps. Cleanup never runs automatically in the background:

1. **Read-only preview and chat prompt**: Inspect only paths owned by the current
   ticket. If no eligible paths exist, state that briefly and stop without asking.
   When at least one eligible path exists, list eligible paths with their sizes
   and total reclaimable space, list any ticket-owned paths retained under the
   safety rules below, and ask Ray in chat whether to remove the eligible paths.
   Do not delete anything before confirmation.
2. **Confirmed cleanup and issue record**: After Ray explicitly confirms in chat,
   re-query GitHub to verify the issue is still **CLOSED** and check the existing
   issue acceptance record so premature closure (for example via a PR keyword
   while criteria remain unresolved) never triggers deletion. Stop without
   deleting if the issue is `OPEN`, was reopened, or still has unresolved
   acceptance items. Remove only the confirmed eligible paths, record the disk
   free-space change, and post or update one concise per-host cleanup comment on
   the closed issue unless Ray asks to skip writeback.

An eligible path is either:

- A clean, unused, non-shared, unambiguous disposable Git worktree for this ticket
  with no dirty/untracked files, no protected or uniquely needed ignored files,
  and `HEAD` already merged into the remote target branch (such as `origin/main`).
  Inspect gitignored files separately (for example `git status --ignored`),
  because plain `git status --porcelain` omits ignored reports (such as
  `reports/*.html`) and local databases. If only standard rebuildable gitignored
  caches (for example `.venv` or `__pycache__`) block removal, unlink symlinks
  without touching external symlink targets before running
  `git worktree remove <path>` without `--force`. Never delete a branch or ref.
- A task-owned temporary copy or build/test output directory for this ticket that
  contains no nested `.git`, is not in use or shared, and holds no sole required
  evidence (such as final `.html` reports, archives, databases, or handoffs).

If a parent directory contains shared, foreign-ticket, protected, or retained
children, keep that parent and clean only independently eligible children; use
`rmdir` only on empty ticket-owned wrapper directories. Retain any uncertain,
locked, service/LaunchAgent-referenced, rollback/deployment-needed, dirty/untracked,
unmerged, or issue-cited path. Do not run a blanket retroactive sweep, force-delete,
or unattended scheduler for ticket cleanup.

### Handoff and evidence record

Use the existing compact durable [task state and execution evidence](#task-state-and-recovery);
link original records and update only changed facts at handoff. Use `pending`,
`blocked`, `unrun` or `unknown` where appropriate, with reasons. The following
fields apply as relevant; they do not require a new full report per small repair.
This is a format, not an executed delivery:

```text
Task/approved scope; delivery owner; publication/reply authority:
Worktree/branch/SHA; dirty or unsaved edits; active commands/handles; session/pane:
PR URL; immutable head/base; final main SHA; Actions run/attempt/check IDs/URLs:
Local focused/security checks: command, environment, identity, result, limits:
Local independent review: observed Main model, routed reviewer model/effort or mode/tier, read-only enforcement, session/pane, ACK, reviewed head/base (or staged/backup diff), result/evidence:
External dots/Opus feedback: reviewed SHA/base, source, evidence, status and limits:
Review submissions/comments: URLs, verified authors/body/identities, dispositions:
Feedback: retrieval time, latest PR/head/base, complete paginated collections:
Threads/comments: URL, resolved/unresolved state or disposition, blocking decision/owner:
Repairs: fix commits, checks, independent review, update/reply evidence:
Merge: current-head review and confirmed P0/P1 dispositions, authorization, expected head, state/base/conflict check/time, final SHA:
CI: exact PR candidate and CI / required result; final main SHA, push/manual event, newest run/attempt, required/app 15368 actual result/artifacts:
Deployment: selected/deployed SHA, environment/time, authorization/gate evidence or N/A reason:
Issue acceptance: issue/current criteria, owner/status, criterion evidence/decisions, gaps/next check:
Issue closure/board: evidence and decision publication, latest issue readback/state, board status:
Pending decisions/blockers; next action and owner; monitoring stop reason:
Monitoring: durable wake/check mechanism/handle, owner, last retrieval, next check:
Worker recovery: batch/session, attempts/delays/results, last actual progress:
Worker/reviewer: saved work, exclusive duties/new owner, accepted handoff, pane/session readback:
```

## Merge, live processes, and deployment

The delivery path is isolated branch/worktree from freshly fetched
`origin/main` → focused local development/security checks and dated `CHANGELOG.md`
entry → Main stages/commits task-only files → prompt task-branch push/normal PR
→ independent review and feedback/repair work alongside delivery
→ successful PR `CI / required` + explicit authorization for that PR + current no-conflict/expected-head checks
→ GitHub merge → final-main-push CI. Follow the
[delivery procedure](#authorized-pr-delivery-loop). Local `main` is
only a synchronized copy of GitHub `main`, never an integration or repair path.
Do not rebase, merge main into the task branch, push or rerun solely because the
base advanced. Resolve actual conflicts within the approved scope; material
changes need renewed approval. Rebase and conflict-resolution approval follows
[AGENTS.md](../../AGENTS.md#review-and-merge). Never force-push `main`.
A branch rewrite requires its own applicable authorization; the standing
publication authorization does not grant force-push. Do not discard
another worker's commits.

The PR head/base and final GitHub `main` commit after merge are distinct
identities. Historical feature-push and synthetic PR-merge checks do not transfer
evidence to the final main SHA. Main records that SHA, its Actions run/attempt and
actual result. No workflow concurrency group cancels/replaces an older main run
when a newer main SHA is pushed or a manual run is dispatched. Inspect the exact check-run name `required` from
GitHub Actions (app ID 15368), not only a green UI label; see [ci.md](ci.md).
Merge success is not CI success. Failed, cancelled or missing CI remains visible;
Main owns diagnosis and a scoped repair/revert proposal through PRs. No automatic
main write, revert, retry-until-green or deployment is authorized. After merge,
repairs require a new isolated branch and PR with separate merge authorization.
Independent review, feedback collection and reproducible blocker repair continue
until completed or durably handed off; merging does not complete them.

Branch/tag settings in [repository-protection.md](repository-protection.md)
have dated active read-back evidence. The 2026-10-22 approved change removed only
the main required-status object, retaining PR, deletion/non-fast-forward and tag
protections. Future settings changes need applicable authorization and exact
read-back. Old feature branches can still carry workflows that trigger extra
duplicate runs; do not synchronize or push solely to remove them. Older dated plans, reports and changelog entries describing local-main-first delivery
are historical evidence; this runbook supersedes their delivery instructions.

When old code may remain in a background process, inspect the relevant process
and service-manager ownership/state. Stop or restart stale processes only
within the authorized deployment scope, then verify a fresh PID and
timestamped logs before claiming that live behavior changed.

The [Trend V3 Mini release rules](../../services/trend_v3/AGENTS.md#deployment-on-mini)
require explicit authorization and exact-main-SHA `CI / required` success.
Let in-flight work settle before changing `PIN`, `SERVICE_ROOT` and all scheduled
SOP release SHA references together. Verify dependencies and imports read-only
with the actual scheduled and SOP interpreters. Sync host files only when the
`host/` scripts change and reload the scheduled launchd job only when the
schedule plist changes. For the interactive daemon, follow the [paper-entry
skill](../../services/trend_v3/.agents/skills/trend-v3-paper-entry/SKILL.md#私网互动日报)
and its separate launchd candidate and release-pin handling.

An authorized legacy forward deployment requires the archived release tooling
and an eligible exact SHA, its full-backend [Deployment Preflight](deployment-preflight.md),
fresh Host Readiness and Production Smoke. Preserve the selected immutable
root, `code_root`, service owner and rollback evidence. Existing authorized
rollback uses the recorded compatible release and retained environment. See
the [legacy release index](../../ops/release-deployment.md).

## Postdelivery issue acceptance

After PR merge and completion of any applicable authorized deployment, the
existing task Main evaluates the associated issue criterion by criterion. Read
the **current** GitHub issue body and relevant approved changes/comments; preserve
all original criteria and approved additions. Do not substitute an old spec or
silently reduce scope. Respect the original task/tab and acceptance owner: a
workflow-documentation task does not take over another task's live verification.
CI, Deployment Preflight, deployment and Production Smoke each prove their own
scope; their success alone is not business acceptance.

Use evidence from each fresh-session independent acceptance round, including
retests after fixes, when it supports an issue criterion. Follow
[requirements and independent acceptance](#requirements-and-independent-acceptance)
for the inputs and environment evidence. Main still checks every current issue
criterion and applies the existing closure gates.

This is a postdelivery step, not a premerge waiting gate, another backend suite,
or the `acceptance`/`candidate-acceptance` Deployment Preflight aliases. Keep
focused verification, routed local independent review, parallel dots/Opus feedback,
PR CI, final-main exact-SHA CI, and separate merge/deploy authority. For
nondeployable documentation, configuration or test-only changes, perform applicable deliverable
acceptance and record deployment **N/A with a reason**; do not require deployment
or invent backend/runtime checks.

### Record evidence on the issue

Update a clear current acceptance section in the issue body, or publish an
acceptance comment and link it from that section. Keep a checklist with stable
criterion IDs and the original wording. For each criterion, record expected and
observed outcomes, result, supporting evidence link or durable reference **and a
short evidence summary**, exact tested/deployed SHA as relevant, environment/time,
limits and owner. Evidence must support that criterion. Distinguish local/CI proof
from operational or long-running proof; a short Smoke check cannot prove a
long-running requirement. Missing or conflicting evidence remains **UNKNOWN /
pending**, never PASS. Preserve failures and prior evidence when adding results.

Use a compact record such as:

```text
Acceptance owner; issue revision/read time; PR; tested/deployed SHA(s); deployment or N/A reason:
- [ ] AC-1 — <original criterion>
  Expected: ...; observed: ...; result: PASS | FAIL | UNKNOWN | USER_ACCEPTED | N/A
  Evidence: <link/durable reference> — <summary>; SHA: ...; environment/time: ...
  Limits/owner: ...; N/A basis or accepted deviation/decision reference: ...
Remaining gaps; next action/owner/check time; closure disposition/readback:
```

Use N/A only with an applicability reason justified by the approved scope; it is
not a way to drop a criterion. Preserve the original wording and record the
approved change when scope alters applicability. Checklist completion does not
turn an accepted deviation into a passing result.

### Discrepancies and user decisions

Bring every mismatch, unknown result or unclear acceptance requirement to the
user in ordinary visible chat. Separate a confirmed problem from missing or
conflicting proof. If the user expressly accepts ignoring a particular deviation,
record **USER_ACCEPTED / accepted deviation**, what was accepted, why, its scope
and time limits, and the decision reference. Never relabel it PASS. Acceptance of
a deviation does not waive independent deployment, trading or security gates,
financial/identity/UNKNOWN/no-replay protections, or authorize production mutations.

Otherwise ask whether to continue in the original issue or open/link a follow-up.
Check for an existing matching issue before proposing a new one; do not create a
follow-up automatically. User approval to open/link a follow-up is separate from
permission to close the original. Keep the original **OPEN** unless its acceptance
is fulfilled or an explicit scoped acceptance/closure disposition covers every
remaining gap. A follow-up link alone does not satisfy the original criterion.

### Closure and board state

While acceptance is pending, use `Refs #...` or `Related to #...` in PR descriptions
and commit messages instead of `Fixes`, `Closes` or `Resolves`. Do not add automation
or change repository settings. If closing keywords or another actor already closed
the issue, CLOSED is not acceptance evidence: report premature closure and restore
OPEN under applicable authority, or seek authorized correction.

Close only when every criterion is accounted for by evidenced PASS, justified
N/A under the approved scope, or an explicitly user-accepted deviation. Every
remaining gap must have that explicit scoped user disposition. When all criteria
genuinely pass, this policy permits closure without another blanket approval request; external writes still follow the assigned role
and applicable authority. Immediately before publication/closure, re-read the
latest issue and relevant comments to preserve concurrent changes and reassess any
new requirements. Publish the evidence and user decisions **before** closing, then
verify the issue's CLOSED state by readback. Record closure separately from PR
merge, CI, deployment and review completion; none stands in for another.

Keep the board **wip**, or **blocked** with a concrete question, until the issue is
closed and all criteria have passed or been explicitly dispositioned as above.
Every board item maps to an issue. If no issue exists, do not declare finished/done;
keep wip/blocked and await the user's disposition. Hand off any pending acceptance
with the issue/evidence links, gaps, named owner and next check; do not infer task
completion from merge or deployment alone.

<a id="open-trader-pr-review-publication"></a>

## OpenTrader PR review publication

Main owns external GitHub publication, including task-branch pushes, PR updates,
PR and issue comments, and resolution of threads with published, verified fixes.
Follow the [feedback procedure](#feedback-ci-and-conflict-repair). Routed local
independent reviewers report to Main with verified read-only access to files
and Git.

Ray may explicitly authorize a local reviewer to publish or update its own result
comment on a specific PR. Include the PR URL, exact head/base and scoped comment
authority in the brief. Explicit local-only or do-not-post instructions keep
results local. Before posting, verify the current head/base, refresh applicable
evidence if changed, and check for an existing result. Main verifies the comment
URL, author, body and reviewed identities, and records actual publication failures.
The exception covers only the specified result comment.

Merge, release/tag creation, deployment, manual CI dispatch, repository/branch
protection and production/data/security changes retain their separate authority.
