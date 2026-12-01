# Trusted daily-host update candidates

These sources adapt the existing installed daily launcher, sync verifier and
sync companion. They are candidates only. No installed file, launchd job,
credential, share permission, or runtime was changed by this task.

`prepare.py RELEASE OUTPUT --with-lifecycle` reads Git identity and clean status from an immutable
release named by its full commit. It copies these candidates into a new output
folder and generates `daily_release.py`. It reads the existing launcher’s
literal space ID or its installed `daily_release.py` binding without executing
either file. The release set includes `run-daily.py`, `daily_sync.py`,
`daily_host.py`, `daily_paper.py`, `daily_handoff.py`, and `daily_release.py`.
With `--with-lifecycle`, it also prepares the installed private `daily_lifecycle.py`
with only its delivery-path lookup changed. It accepts the audited baseline hash
or that exact compatibility patch, rejects other drift, and never executes the
installed source. Include this seventh file in installation, backup and rollback.
Installation remains a separately authorized operation. Keep the existing
`daily_support.py`, Foundation metadata bridge, approved
share identity and host ownership protections. Install outside the daily writable
workspace. Verify the scheduled SOP, generated release, publisher and sync pin
all identify the same release before enabling the candidates.
Record hashes for all seven prepared files and the rendered SOP. Back up those
same installed paths and record which paths are absent. A rollback restores
the previous files and SOP together, including removal of the newly introduced
`daily_handoff.py` if the backup recorded it as absent. Preserve revision,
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
For a holdings refresh it revalidates the previous file identity and bytes,
invalidates the old upload proof, and atomically exchanges the complete files.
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

`upload.json` describes the current attempt. The reader returns the actual
verified delivery `path`. A pending upload returns `uploaded=false` and can
offer a still-matching confirmed path for historical reading. The old receipt
cannot verify replaced bytes at the same path or authorize the current plan.
Upload, handoff and other-device receipt remain separate facts. Installing this
candidate set and its matching SOP is still required; these sources do not change
the active scheduled release.

The host records every uploaded current day's immutable revision as pending for
the original scheduled tab. It checks launch, process, space/tab/pane and
original transcript identity before sending a planning notice. A verified
transcript final reply must match the stored plan display before the host marks
it displayed. The next existing host run can recover a pending notice.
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
