# Trend V3 CI and focused local verification

`.github/workflows/ci.yml` runs Trend V3 on PRs targeting `main`, on each
push to GitHub `main` and through the separately authorized main-only
`workflow_dispatch`. There are no path filters or dispatch inputs. PRs on
`refs/pull/N/merge` run normally. Feature work receives CI through its PR.
The workflow has no concurrency group that cancels an earlier run.

Formal CI must cover PRs. Disabling that coverage requires Ray's explicit
approval. Verify that changes to workflow triggers still run `required` on a
PR. Before an authorized merge, verify successful **CI / required** on the
current PR candidate. The exact check-run name is **`required`**, emitted by
**GitHub Actions** (app ID **15368**). See the
[repository settings read-back](repository-protection.md) for the separately
managed branch and tag protections.

## Identity and coverage

`trend_v3` checks out and verifies `github.sha`, the PR's synthetic merge
candidate or the selected main commit. It runs on `ubuntu-24.04` and uses the
GitHub Actions default job timeout. It installs the independent package and
its development dependencies in a virtual environment, runs Ruff on source and
tests, then runs pytest for the service. The checkout action is commit-pinned,
the token has `contents: read`, and checkout does not persist credentials.

`replay` checks out the same candidate on `ubuntu-24.04` and runs C1–C4 with
Python 3.12 or later and the repository fixtures. It runs in parallel with
`trend_v3` and has a 10-minute timeout.

The fixed `required` job requires both `trend_v3` and `replay` to succeed.
A failed, cancelled, skipped or missing dependency result fails the gate
whenever it runs. A run cancelled by GitHub provides no successful evidence.
Off-main manual dispatch skips all three jobs. Main records PR head and base, the checked-out
candidate, and the actual run and attempt for the final main SHA after merge.
CI evidence applies only to the candidate that ran.

## Restore the full-backend jobs

The 2026-11-20 decision disabled automatic legacy backend and portable jobs.
The legacy source retirement also removed the remaining release advisory,
performance diagnostic and development dependency workflows. The legacy
runner, tests, dependency lock, Docker image recipe and evidence verifier
are part of the [archived source](dependency-reproducibility.md#restore-the-archived-source).

Use the [pinned full-backend CI
contract](https://github.com/raymizzou/open_trader/blob/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d/docs/operations/ci.md)
to read the historical partition, N-leg retirement, optional advisory, portable
execution, compatibility and artifact rules. Any proposal to restore full-backend
checks needs explicit approval and an isolated PR that restores the matching
sources, tests, runtime and evidence tooling together with the workflow.
Keep Trend V3 coverage, branch protections and the normal PR, CI and merge
approval rules. Retained evidence applies only to its selected legacy SHA,
event, run, attempt and artifact scope. Refer to the [legacy preflight
index](deployment-preflight.md) before considering a forward deployment.

## Local verification and delivery

Local work runs only directly affected/new test nodeids in an existing Python
environment against the current worktree. From `services/trend_v3`:

```sh
PYTHONPATH=src python -m pytest tests/path.py::test_name
```

Test-only changes run changed tests; shared test helpers add their directly
affected consumers. Shared production modules run the union of relevant consumer
tests. Pure documentation/configuration work needs no local test run unless
it changes a testable contract. Report blocked focused checks honestly.

Follow the [PR-first verification runbook](agent-verification.md#first-reviewable-implementation):
applicable development/security checks, Main's task-only stage/commit/push and
normal PR under standing authorization, then independent review alongside delivery.
No additional push/PR permission question is needed; the runbook's explicit
local-only/no-push/do-not-publish/draft overrides apply. Publish in-scope repairs
to the same open PR before refreshed review. After merge, repairs use a new
isolated branch and PR with separate merge authorization. Focused verification,
independent review, complete feedback collection and reproducible blocker repairs
remain Main-owned duties; report them accurately and continue unfinished work.

After explicit authorization for that PR's merge, Main checks repository, base
`main`, open state, expected head and absence of conflicts, then merges through
GitHub with the expected head SHA. Unknown mergeability needs a bounded refresh;
actual conflicts need scoped resolution. Verify successful PR **CI / required**
before merge. Follow the [review completion
requirements](agent-verification.md#review-completion-authorized-merge-and-stopping-conditions)
before seeking approval. A newer main alone does not require a rebase, branch
synchronization, push or rerun for CI freshness.
Do not synchronize/push solely to remove duplicate runs from old feature-branch workflows.
Local main only synchronizes the remote. Merge remains separate from release/tag
creation, Deployment Preflight and deployment; no CI job grants production or
trading authorization.
