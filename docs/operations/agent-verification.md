# Agent Verification and Delivery

This runbook defines the project workflow with `AGENTS.md`; compatible global
guidance also applies, subject to higher-priority instructions.
Read it before selecting or running development gates, Deployment Preflight,
merge, or deployment. Documentation and configuration-only work does not run
`make test`; other exemptions below remain scope-specific.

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

After first publication, Main automatically dispatches the independent read-only
Astra reviewer in the same tab. The author and reviewer are different agents.
Collect external dots/Opus feedback in parallel. Follow
[post-publication review](#parallel-post-publication-review-and-delivery) for the
reviewer launch and review target. Retain the approved policy for existing
sessions and any user-selected model or delegation surface.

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
The worker owns TDD and uses Git read-only. Send independent review to the local
Astra reviewer after publication and collect dots/Opus feedback in parallel.
Do not add agents merely to satisfy a skill recipe.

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
Python environment with the current worktree's source explicitly selected:

```sh
PYTHONPATH=src python -m pytest tests/path.py::test_name
```

Use that environment's Python executable (for example `.venv/bin/python`) when
needed; do not accidentally test an installed copy from another checkout.
Test-only changes run the changed tests. Shared test helpers also require their
directly affected consumer tests. Shared production modules require the union
of relevant consumer tests across services, not entire services. Standalone
trend-curve changes follow the same focused-nodeid rule. Record the selected
nodeids and why they cover the change, exact SHA, command, environment and results.
Pure documentation/configuration changes need no local backend run unless they
affect a testable contract; CI planner/workflow contracts need focused regression
checks. Missing dependencies or unavailable environments are blockers to report,
not passing evidence. Keep TDD, relevant stability checks and independent review.

Docker is not a prerequisite to task-branch publication. Optional focused Docker
diagnosis can use `make test TEST='tests/path.py::test_name'`. Trend V3 has
its own package, lint and unit test commands. See the
[service instructions](../../services/trend_v3/AGENTS.md).

GitHub CI runs Trend V3 lint and unit tests on PRs targeting `main`, every
GitHub `main` push and separately authorized main-only manual dispatch with
no inputs. The exact `github.sha` is checked out and verified. The fixed
`required` job depends only on a successful `trend_v3` job. Documentation-only
changes run these checks as well. Feature pushes without a PR and tag pushes
do not trigger this workflow. No concurrency group cancels earlier runs.
Verify successful PR `CI / required` before merge. Disabling PR coverage
requires Ray's explicit approval. See [CI identity and scope](ci.md).

The full-backend jobs are no longer automatic. The Docker runner and collection
rules below describe retained full-backend evidence and local diagnostics.
Release advisory runs by manual dispatch only. Existing-stack Deployment
Preflight still needs all seven full-backend artifact scopes for the selected
exact main SHA. The successful Trend V3 result only establishes service lint
and unit tests. No current CI job runs Deployment Preflight, Host Readiness
or Production Smoke.

### Existing Docker test mechanics

The retained full-backend runner reuses `make test SERVICE=<service>` and the
worktree-specific `Dockerfile.dev` image. Valid service names are `gateway`,
`legacy`, `account`, and `prediction`. Unscoped `make test` fails before building. Gateway contains `frontend_gateway`
tests; Legacy contains Dashboard and remaining shared backend test files,
including standalone trend-curve tests. Keep selection prefixes current when
adding service-specific test families. The former workflow skipped the
standalone trend-curve job because legacy includes its tests.

The Makefile and full-backend runner use `TEST_N_LEG=0`. The 29 reviewed files in
`scripts/ci_nleg_retired.json` are omitted from execution because N-leg is
permanently retired. The full-backend runner separately excludes the 273 exact
reviewed release-advisory identities. Direct local pytest uses its regular
selection. The three mixed/shared files and the LP, service/runtime and pause
guards remain active. Unknown/new files default to active coverage.
The shared validation fixture file stays importable. `TEST_N_LEG=1` and explicit
`TEST=...` remain manual diagnostic entries; no scheduled full N-leg regression
is required. Selection never changes production `N_LEG_PAUSED`.
See [the retirement classification and evidence](ci-nleg-retirement.md).
Service routing now lives in `scripts/ci_evidence.py`, shared by Make, the
collection proof and deployment evidence; update its prefixes for new service
families. Invalid manifests and empty partitions fail before the test build.
The Makefile's Prediction service default remains six pytest-xdist workers with
`--dist=loadgroup`, distributing individual tests across workers; solver benchmark
tests share one worker to reuse their full-handoff fixture cache. Full-backend
CI used three Prediction machines with two workers each. `TEST_WORKERS=4` can
reduce busy-host load and `TEST_WORKERS=1` supports serial diagnosis.
Non-Prediction services and explicit `TEST=...` selections default to serial
and also accept `TEST_WORKERS`.
The retained runner executes portable scenarios serially. Known Prediction
shared-port and cached fixture groups retain their xdist grouping. The
full-backend evidence accounts for the complete collection through executed
required nodeids, explicitly optional nodeids and retired nodeids, with no
gaps or overlap. The runner records optional classification as
`not-executed-advisory`. Each job retains selected nodeids, phase durations,
outcomes, JUnit and wall time, including failed runs.
The development image includes Node and `procps`, but excludes npm, Python/JS
Playwright and Chromium/browser assets. Test containers have no host mounts,
network, published ports, Docker socket, home directory or credentials.
Python bytecode is cached under `/tmp/open-trader-bytecache` inside the container.
The approved pytest-xdist dependency is pinned in development extras and consumed
from `uv.lock`; see [dependency reproducibility](dependency-reproducibility.md).
The 2026-09-29 approved cloud credential exception permits only the optional
`cloud-ssm` extra (pinned Tencent SSM SDK and common SDK); Docker development
installs it for offline SDK transport tests. Do not add other dependencies or
weaken existing skips/xfails. Playwright remains a host-only Production Smoke
prerequisite; ordinary backend CI and Deployment Preflight have zero browser cost. Deployment
Preflight reuses trusted main push/manual evidence for the selected final GitHub `main`
SHA when preparing an explicitly authorized deployment. Preflight selects the
newest exact-SHA run across push and main-only `workflow_dispatch`; a newer
unsuccessful run blocks older green evidence, and artifacts retain the real event. It does not rerun tests.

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
   supported concurrency (including two workers for Prediction CI). Exercise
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

Development verification, trusted CI, Deployment Preflight, Host Readiness, and
Production Smoke have distinct evidence. Each result applies only to its exact SHA.
See [the source-release preflight runbook](deployment-preflight.md) for the supported
forward-deployment wrapper, trust checks, environment limits and rollback path.

- `make deployment-preflight EXPECTED_SHA=<40hex> PYTHON_BIN=<release-python>`
  checks trusted exact-SHA CI and source/lock/runtime identity. Success exits zero;
  missing or mismatched evidence exits nonzero. It runs no backend pytest or Docker
  build. Existing-stack releases need all full-backend CI evidence. This
  preflight cannot pass with Trend V3-only CI.
- `make host-readiness` is read-only and must end with `READY` or `BLOCKED`.
  On a fresh host with no Open Trader launchd agent or selected-service
  listener, use `FIRST_DEPLOY=1`. This checks that no managed agent or selected
  listener exists, skips only the old Account status probe, and retains the
  installer, wallet, browser, storage, and Futu checks. The default mode still
  requires running selected Gateway/Legacy/Account listeners and Account status.
  Selected Prediction instead requires the supported manager's read-only
  `--preflight` to exit zero with the exact preflight schema and `READY` or
  `RECOVERABLE`. It passes the selected checkout, runtime, Python and private
  config. A verified failed managed startup can pass without an old 8769
  listener; missing listeners alone or unknown/malformed/blocked manager proof
  cannot pass. First-deploy absence checks and post-install Smoke remain unchanged.
  It performs read-only macOS checks of system Chrome for the five marked
  Python browser regressions and checks the installed repository Playwright
  runner with cached Chromium. A missing host runner or browser is `BLOCKED`.
  A slow or unavailable business-state response from the old running
  Prediction instance does not block replacing that instance. Ownership and
  handoff remain required before deployment; Production Smoke verifies the new
  instance after deployment.
- The exact Smoke command is:

  ```sh
  make production-smoke EXPECTED_SHA=<40hex> EXPECTED_ROOT=<absolute immutable checkout> EXPECTED_RUNTIME_ROOT=/absolute/path/to/shared-runtime
  ```

  Supported Prediction entrypoints permanently pause non-LP business.
  Smoke accepts historical `N_LEG_PAUSED=0` and `1` inputs; unset/default, zero
  and one all require `N_LEG_PAUSED` health plus a valid LP dashboard. It never
  requests `/api/prediction-arbitrage/state`. Invalid input, running/missing
  health and missing LP evidence still block the gate. Stored zero cannot
  reactivate N-leg and does not relax credential or startup admission checks.

  It must end with `HEALTHY` or `ROLLBACK`. `make production-smoke` first runs
  the five marked Python browser regressions, then uses the direct cached JS
  runner against `tests/e2e/production-smoke.spec.ts` from the validated
  release root; both runs use that validated release root. The prediction
  error log comes from the shared runtime root. The browser blocks
  non-read-only requests before navigation. Smoke checks the selected
  Prediction permanent-pause contract before the browser run. It never downloads
  a browser or starts the fixture server.
- `make candidate-acceptance` and `make acceptance` are compatibility aliases
  for Deployment Preflight. They read GitHub and the selected local environment;
  they never install services, build images, rerun tests or submit orders.

Both readiness and Smoke accept a nonempty whitespace-separated
`RELEASE_SERVICES` list containing only `gateway`, `legacy`, `account`, and
`prediction`; the default remains `gateway legacy account prediction` for full
stack compatibility. For example:

```sh
make host-readiness RELEASE_SERVICES=gateway
make production-smoke RELEASE_SERVICES='gateway prediction' \
  EXPECTED_SHA=<40hex> EXPECTED_ROOT=<absolute immutable checkout> \
  EXPECTED_RUNTIME_ROOT=/absolute/path/to/shared-runtime \
  REPOSITORY_ROOT=/absolute/path/to/shared-runtime \
  PYTHON_BIN=/absolute/path/to/shared-runtime/.venv/bin/python \
  PLAYWRIGHT_NODE_PATH=/absolute/path/to/shared-runtime/node_modules
```

Smoke applies `EXPECTED_SHA` and `EXPECTED_ROOT` to selected services only;
unselected services may remain on older clean immutable releases. Every
selected service still needs its health, code root, process, listener, and log
identity checks. Account is one release unit, so its API and worker health
identities must match. Selected Prediction always validates paused health and the
LP dashboard, including under historical `N_LEG_PAUSED=0`. The browser integration
check remains common to every scope. Gateway-only
readiness uses `--mode gateway`; gateway plus legacy uses the existing stack
dry-run, and legacy selection retains the Trend and Futu checks.

Pure documentation, configuration, test-only, and unrelated changes remain
exempt from Deployment Preflight and deployment gates; test-only changes still
receive any development validation relevant to their own scope. Apply
[issue acceptance](#postdelivery-issue-acceptance) to their deliverables and record
deployment N/A with a reason; this does not add backend or runtime checks.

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
published, dispatch the independent local Astra reviewer and collect dots/Opus
feedback in parallel. Publication starts the review handoff.

Verify the remote PR exists, its URL and exact head/base, and that its head
matches the pushed task commit. Record issue scope, local verification, known
limits, unverified work, pending review and CI. Report actual Git, authentication,
network or PR access/publication failures; do not label standing authorization
as pending permission. Claim dots has started only with observed evidence.

### Parallel post-publication review and delivery

For `raymizzou/open_trader`, Main automatically starts a fresh independent
reviewer in a visible pane in the same owning task tab after PR publication.
Use the verified native parent/labels/pane/session/cwd/argv and brief ACK
checks from [implementation setup](#implementation-and-tdd):

```text
hc run --bg --json --name <task-reviewer> --cwd <approved-worktree>
  --parent <verified-main-terminal>
  --label herdr.space=<verified-space> --label herdr.tab=<verified-tab>
  -- codex --no-daemon --sandbox read-only --ask-for-approval never
  -C <approved-worktree> -m gpt-6.2-astra -c 'model_reasoning_effort="xhigh"'
  -c 'service_tier="default"' <initial-task>
```

Verify the effective `gpt-6.2-astra`, `xhigh` and default tier, and the read-only
policy. Give the reviewer the exact target, approved design intent, real
operating flow/assumptions, explicit non-goals, approved contract, and focused
verification evidence. Instruct the reviewer to evaluate the diff against that
approved design intent rather than inventing out-of-scope threat models or
unplanned subsystems or files. The reviewer uses Git read-only and reports to Main.
Main collects external dots/Opus GitHub feedback in parallel. Preserve findings
from earlier reviews and assess them against the current candidate.

Pin issue requirements, PR URL, current state and immutable head/base SHAs, checks
and verification limits. Published review uses `git diff <base>...<head>`; an
explicit unpublished local-only review uses `git diff --cached`; personal
control-file review uses the exact diff against the backed-up sources. Record
local Astra review, external dots/Opus feedback, unresolved findings and
exact-SHA CI separately. Record each review's target, evidence, result and
limits. When head or base changes, assess findings against the new target and
refresh applicable review and CI evidence. This does not require pushing or
rebasing solely because main advanced.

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

Assess all historical and new findings from local Astra and dots/Opus against
current code and the approved contract. Record each thread's state and the
disposition and owner of each top-level or review-body finding. Those comments
have no resolve flag. List
outstanding items with URL, severity, blocking decision, repair evidence and owner.
Outdated markers, green CI and old summaries do not establish resolution. Valid
unresolved blockers prevent a review-ready claim; advisory items may remain with
a recorded nonblocking disposition and owner.

Assign routine scope-local findings as one whole repair batch to the existing
worker. Small real bugs that fit the approved scope and design flow are fixed
automatically without artificial round limits, preserving TDD,
financial/identity/UNKNOWN/no-replay protections, negative assertions and
directly affected consumer verification. After focused checks,
Main stages/commits/pushes only task changes to the same open PR under standing
publication authority and refreshes independent review and feedback. Main replies
in each relevant thread with the fix, published commit and validation evidence.
The 2026-10-23 authorization covers these replies and verified resolutions.
Resolve only after the actual fix is published and verified, then read back the
thread state. Never resolve merely because a finding was read, assigned, outdated
or disputed. Reply with and track the disposition of top-level/review-body findings.
A review result is not GitHub APPROVE or merge authority.

Treat design-intent drift and expectation changes as the required confirmation
breakpoint:

- When a review finding conflicts with the approved scope, operating flow, or
  explicit non-goals (demanding defense of excluded hypotheticals or unplanned
  persistence, migrations, or subsystems), Main declines clearly out-of-scope
  demands directly with a recorded nonblocking rationale and clarifies the
  approved design intent to the reviewer rather than patching blindly. Pause and
  confirm with Ray before implementing if the finding exposes a genuine gap that
  warrants expanding the approved design.
- Confirmed regressions introduced by the current diff to existing contracts or
  protections are never declined as out-of-scope merely because the affected
  subsystem is a non-goal; fix them or obtain Ray's explicit disposition.
- Whenever a proposed repair would change any design expectation, contract, or
  existing test expectation or fixture semantics, pause and confirm with Ray in
  concise normal chat first; never silently adjust design or test expectations
  to satisfy a review comment.

Continue independent in-scope work where possible. A comment is evidence to
assess, not authority to alter the approved contract. Report disputed or
externally blocked decisions with the reason, decision needed and next owner;
do not weaken tests, retry until green or run duplicate full suites.

After merge, repairs require a new isolated branch and PR and separate merge
authorization. Track final exact main SHA, run, attempt and actual CI result;
merge success is not CI success. A newer main alone does not require rebasing,
merging it into the feature branch, pushing or rerunning for CI freshness. Resolve
actual conflicts within scope; preserve other workers' commits and test intent.

### Review completion, authorized merge and stopping conditions

Main actively requests Ray's merge approval only after all of these conditions
hold for the current PR candidate:

- The local `gpt-6.2-astra` reviewer (`xhigh`, default tier) has completed the
  independent review of the current published head and base.
- Every confirmed P0/P1 finding within the approved scope and design intent —
  plus any confirmed regression introduced by the current diff to existing
  contracts or protections — has a published fix with focused verification and
  refreshed independent review, or an explicit disposition from Ray.
- The exact PR candidate for the current head has `CI / required` at `SUCCESS`.

Review does not require proving that every imagined or out-of-scope failure mode
is impossible; it ends once the approved simple, working design passes focused
verification, confirmed blockers are resolved, and `CI / required` is
`SUCCESS`. Record fresh complete feedback, declined out-of-scope items with
their rationale, and all dispositions concisely in the merge handoff. Unfinished
verification, review and repair work remains Main-owned. Continue pending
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
handoff acceptance and readback steps to the local Astra reviewer. Main retains
delivery, review evidence, external dots/Opus collection and repair ownership
until the stopping condition above.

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
Local Astra review: model/effort/tier, session/pane, reviewed head/base (or staged/backup diff), result/evidence:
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

Existing-stack Deployment Preflight requires complete trusted full-backend CI
for the selected exact SHA in main history. The evidence must come from a main
push or the main-only manual workflow.
It selects the newest exact-SHA run across those events and verifies its latest
attempt and artifacts bound to the real event. A newer unsuccessful run blocks
older green evidence; manual fallback needs separate authorization.
A later tip does not erase that evidence; changing the selected release SHA needs
its own valid evidence. A failed main SHA cannot be deployed and does not change
running production.
It is not a PR merge gate, and merging alone never deploys or starts a preflight.

Branch/tag settings in [repository-protection.md](repository-protection.md)
have dated active read-back evidence. The 2026-10-22 approved change removed only
the main required-status object, retaining PR, deletion/non-fast-forward and tag
protections. Future settings changes need applicable authorization and exact
read-back. Old feature branches can still carry workflows that trigger extra
duplicate runs; do not synchronize or push solely to remove them. Older dated plans, reports and changelog entries describing local-main-first delivery
are historical evidence; this runbook supersedes their delivery instructions.
Host Readiness is separate and read-only; it does not mutate launchd, data, or
production.

When old code may remain in a background process, inspect the relevant process
and service-manager ownership/state. Stop or restart stale processes only
within the authorized deployment scope, then verify a fresh PID and
timestamped logs before claiming that live behavior changed.

Before the first existing-stack deployment, manually move production once
to a clean, immutable detached release checkout. `make`, acceptance, readiness,
and Smoke never perform that migration. After explicit deployment authorization, deploy
only the exact CI-verified SHA through `scripts/deploy_release.py` and the existing
release runbook, then run Smoke against that detached checkout. Smoke reads selected-service health,
process/listener, logs, the selected Prediction N_LEG/LP contract, and browser evidence; it never deploys,
restarts, rolls back, or submits. `ROLLBACK` is evidence only.

Failed Deployment Preflight or Host `BLOCKED` blocks existing-stack
deployment. Missing, expired, cancelled or mismatched CI evidence is not
a reason to rerun local full pytest. Report the missing check and obtain fresh
trusted CI evidence through the approved process. A real test failure returns through focused diagnosis, approved
in-scope repair, task-branch/PR update, independent review, CI and separately
authorized merge.
Do not weaken tests, invent attestations, provision credentials or expand scope to
turn an unknown result into success.

Existing-stack deployment requires exact-SHA preflight success, fresh Host
`READY`, and explicit user authorization. Production Smoke must report
`HEALTHY` for that same SHA.
Task-branch push and PR creation/updates have the standing authorization above;
GitHub merge, release/tag creation and deployment retain separate authorization
boundaries. Preserve the exact selected SHA, immutable
root, `code_root`, service owner and rollback evidence throughout the handoff.
The [Trend V3 Mini deployment workflow](../../services/trend_v3/AGENTS.md#deployment-on-mini) requires explicit authorization and exact-main-SHA `CI / required` success.
Check that in-flight work has settled before switching `PIN`, `SERVICE_ROOT`, and all scheduled SOP release SHA references to a clean snapshot. Verify dependencies and imports read-only with the actual scheduled and SOP interpreters.
Sync host files only when `host/` scripts change and reload launchd only when the schedule plist changes. Trend V3 is exempt from existing-stack Deployment Preflight, Host Readiness, and Production Smoke.
Existing authorized rollback uses the recorded compatible release and retained
environment; it is not blocked by expired forward CI artifacts. Low-level helpers
retain their rollback semantics and are not a substitute for the supported
forward-deployment wrapper.

## Postdelivery issue acceptance

After PR merge and completion of any applicable authorized deployment, the
existing task Main evaluates the associated issue criterion by criterion. Read
the **current** GitHub issue body and relevant approved changes/comments; preserve
all original criteria and approved additions. Do not substitute an old spec or
silently reduce scope. Respect the original task/tab and acceptance owner: a
workflow-documentation task does not take over another task's live verification.
CI, Deployment Preflight, deployment and Production Smoke each prove their own
scope; their success alone is not business acceptance.

This is a postdelivery step, not a premerge waiting gate, another backend suite,
or the `acceptance`/`candidate-acceptance` Deployment Preflight aliases. Keep
focused verification, local Astra review, parallel dots/Opus feedback, PR CI,
final-main exact-SHA CI, and separate merge/deploy authority. For nondeployable
documentation, configuration or test-only changes, perform applicable deliverable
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

## Prediction-only Linux cloud topology

For CVM Prediction with a local Prediction-only Gateway, use the additional
`prediction-cloud-host-readiness` and `prediction-cloud-smoke` targets documented
in [prediction-cloud.md](prediction-cloud.md). They retain the exact-SHA,
read-only browser and independent ownership requirements across both machines.
The systemd helper's `PRECHECK_OK` and `BACKEND_SMOKE_OK` are component results,
not substitutes for READY and HEALTHY. Deployment and trading authorization remain separate. Trusted preflight replaces
the former duplicate Candidate tests; cloud host/runtime checks remain fresh. Operator handoff, metadata isolation
and shared-host resource evidence must be explicit; the gate does not invent it.

<a id="open-trader-pr-review-publication"></a>

## OpenTrader PR review publication

Main owns external GitHub publication, including task-branch pushes, PR updates,
PR and issue comments, and resolution of threads with published, verified fixes.
Follow the [feedback procedure](#feedback-ci-and-conflict-repair). Local Astra
reviewers report to Main with read-only access to files and Git.

Ray may explicitly authorize a local reviewer to publish or update its own result
comment on a specific PR. Include the PR URL, exact head/base and scoped comment
authority in the brief. Explicit local-only or do-not-post instructions keep
results local. Before posting, verify the current head/base, refresh applicable
evidence if changed, and check for an existing result. Main verifies the comment
URL, author, body and reviewed identities, and records actual publication failures.
The exception covers only the specified result comment.

Merge, release/tag creation, deployment, manual CI dispatch, repository/branch
protection and production/data/security changes retain their separate authority.
