# Version the daily report entry point with Trend V3

The daily report entry point was installed outside the repository and required a separate release selection. We put the scripts in `services/trend_v3/report_entry/` so the same public commit governs the report entry point and service. Credentials, account settings, operator trading rules, and private report evidence stay with the operator.

## Considered options

A separate private repository would give the scripts version control and review but keep two release selections. The public service repository supports one release and keeps operator-specific settings and rules local.

## Consequences

The first switch uses a complete approved SOP bound to the target commit. Rollback to a release before this change uses the previous release's tools and retained local entry files. After those files are removed, rollback is limited to releases that contain `report_entry/`. Moving shared rules into configuration is a separate change for when another operator needs it.
