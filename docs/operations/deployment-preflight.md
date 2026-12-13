# Existing-stack Deployment Preflight (historical)

The current repository ships Trend V3. Use the [Mini release
rules](../../services/trend_v3/AGENTS.md#deployment-on-mini) for its separate
exact-main-SHA CI, switch approval and read-only verification.

Gateway, Legacy Dashboard, Account and Prediction tooling belongs to the
[archived source](dependency-reproducibility.md#restore-the-archived-source).
For an explicitly approved forward deployment of a restored legacy release,
follow the [pinned Deployment Preflight
runbook](https://github.com/raymizzou/open_trader/blob/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d/docs/operations/deployment-preflight.md)
and the [legacy release index](../../ops/release-deployment.md). The source
archive and its Trend V3 CI result do not establish deployment readiness.

The selected exact SHA must be in GitHub main history and in a clean,
immutable detached checkout. Preflight chooses the newest eligible exact-SHA
main push or separately authorized main-only manual run. Its latest attempt
must have successful trusted full-backend CI and all seven required unexpired
artifact scopes bound to the same source, event, run and attempt. Verify the
selected source, lock and actual runtime environment. A newer unsuccessful run,
missing or mismatched evidence, or a Trend V3-only result blocks the forward
release. An older main ancestor can qualify with its own valid evidence.

A forward deployment also requires explicit authorization, fresh read-only
Host Readiness, the archived `scripts/deploy_release.py` wrapper and Production
Smoke against the same release. Retain Prediction ownership and permanent
N-leg pause checks. An authorized rollback follows the compatible immutable
release and retained runtime rules in the [archived rollback
procedure](https://github.com/raymizzou/open_trader/blob/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d/docs/operations/deployment-preflight.md#rollback);
expiring forward CI artifacts do not govern that rollback. No verification
step grants authority to switch production, access accounts or submit orders.
