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

Cloud files are immutable complete deliveries: `YYYY-MM-DD.html` first, then
`YYYY-MM-DD-v2.html`, `YYYY-MM-DD-v3.html`. This cloud sequence is separate from
source revision `vNN`. A new source binding or changed paper display uses a new
name. No previous cloud file is overwritten, moved or backed up during delivery.
The private host-owned `daily-state/YYYY-MM-DD.deliveries.json` retains each
reservation, stable folder identity, launch, release, revision, frozen source
hash, display hash, actual file identity and last successful upload time. Exact
binding-and-byte retries reuse the reserved name after restart. One deterministic `daily-state/DATE.stage` slot holds private bytes on the
same volume as the target folder. The host journals its reserved binding before
creation and its inode before writing any report bytes. A pre-identity crash
leaves at most one empty reserved private slot; nonempty unbound or replaced
staging files and symlinks are rejected. Known private inodes are reclaimed on
retry, including a superseding source binding. Atomic no-clobber links publish
only complete files; the private link is then removed before upload proof. A
cross-volume layout fails safely before writing bytes, with no copy fallback.
The shared folder receives no staging files, and no unknown old shared residue
is scanned or deleted. These operations protect the check/create race on macOS
and Linux. Files with no ownership proof are skipped when selecting a new name;
a collision at an already reserved name fails safely, including identical bytes.
Legacy receipts did not record the original target file identity. They cannot
prove continuity, even if current name, bytes, timestamps and folder match.
The host preserves a valid old receipt in `DATE.legacy-upload.json` as historical
evidence only, never as target ownership or a confirmed link. The first upgrade
creates a fresh verified file (normally `-v2`); pending/failure returns no newly
certified old link. Already distributed URLs and old file bytes remain readable.
Only current versioned host receipts support planning, handoff and retirement.

`upload.json` still describes only the current attempt. The reader returns the
actual verified delivery `path`; callers must use it rather than construct a cloud
filename. While current delivery is pending, the reader returns `uploaded=false`
and the still-matching last confirmed `path`, if available. This historical link
never authorizes the current paper plan. A locally visible new version may await
remote upload confirmation; prior links and bytes remain intact throughout.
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
Ray's order approval. The display refresh reuses the existing paper state.
After Taipei midnight, the existing per-report companion can continue within its
bounded 24-hour lifetime while saved orders are outstanding before their original
market close. It copies the last observed terminal update before stopping. It
never creates another tab, replays a missed opening or installs a new scheduler.

`status` and historical `rehearse` remain read-only. Local fake-state integration
covers the host verifier, immutable version copy, foreign-file rejection,
source/display binding and previous-day continuation. Actual installation,
iCloud upload and broker acceptance require their own authorized verification.
