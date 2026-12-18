---
name: wechat-remote-recovery
description: Recover an exited or logged-out official WeChat desktop session on the Trend V3 Mac mini using layered L1/L2/L3 recovery, local Vision QR verification, private 0600 Feishu or shared iCloud QR delivery, and bounded CGEvent reopening of 「趋势动物Pro」.
---

# WeChat Remote Recovery

Use this skill to recover an exited or logged-out official `/Applications/WeChat.app` session on the Trend V3 workstation and reopen the standalone 「趋势动物Pro」 mini-program window.

## Prerequisites

- **Official app only**: `/Applications/WeChat.app`.
- **macOS Screen Recording permission**: Required by `CGWindowListCopyWindowInfo`, `/usr/sbin/screencapture`, and window bounds verification.
- **macOS Accessibility permission**: Required by `CGPreflightPostEventAccess()` and `CGEvent.post(tap: .cghidEventTap)` in [open_trend_pro.swift](./scripts/open_trend_pro.swift).
- **External `0600` configs only**: Never store credentials, personal identifiers, or user-specific paths in repository files. All private configs must be canonical, non-symlink, regular files owned by the current user with `0600` permissions:
  - `~/.config/trend-animals/wechat-alert.json` (overridable via `--config`), with `"type": "feishu_app"` and either inline keys (`app_id`, `app_secret`, `receive_id_type`, `receive_id`, optional `api_base`) or `"env_file"` pointing to a `0600` regular non-symlink `.env` file (`OPEN_TRADER_FEISHU_APP_ID`, `OPEN_TRADER_FEISHU_APP_SECRET`, `OPEN_TRADER_FEISHU_RECEIVE_ID_TYPE`, `OPEN_TRADER_FEISHU_RECEIVE_ID`, optional `OPEN_TRADER_FEISHU_API_BASE`).
  - `~/.config/trend-animals/wechat-recovery.json` (overridable via `--recovery-config` or `--config`), optional external config for the opt-in iCloud fallback (`icloud_dir`, required `expected_owner`, optional `cloud_metadata_bin`) and click-coordinate overrides (`discover`, `mini_programs`, `pinned_trend_pro`, `recent_trend_pro`).

## Hard-Stop Red Lines

Stop immediately, leave WeChat untouched, and escalate to the operator if any of the following occur:

- **Security or account blocks**: CAPTCHA, slider puzzles, SMS verification, friend-assisted verification, or account freeze/ban warnings. Do not attempt to bypass these checks.
  - Distinguish those blocks from WeChat 4.x's routine security re-login prompt (`为了你的账号安全，请重新登录。`), which is eligible for L2 recovery below.
- **No private data inspection**: Never read `~/Library/Containers`, `MMKV`, SQLite databases, local caches, or intercept WeChat network traffic.
- **No group QR delivery**: Never send login QR images to group chats (`chat_id`). Only single-user `open_id`, `user_id`, `union_id`, or `email` recipients are permitted.
- **No local QR retention**: Always delete temporary local login QR images (`--delete-after` defaults to enabled) on both success and failure.

## Bundled Scripts

- [capture_wechat_qr.py](./scripts/capture_wechat_qr.py) — Captures only the WeChat login window, verifies a scannable WeChat QR payload locally with macOS Vision `VNDetectBarcodesRequest`, performs bounded graceful restarts when the spinner stalls, and polls `wait-login` until the main window appears.
- [deliver_qr.py](./scripts/deliver_qr.py) — Sends the verified QR image privately via `feishu_app` (or explicit `0600` iCloud shared-folder fallback) and deletes local/iCloud temporary QR artifacts cleanly.
- [open_trend_pro.swift](./scripts/open_trend_pro.swift) — Opens 「趋势动物Pro」 via bounded `CGEvent` clicks after verifying Accessibility access, exact main-window geometry, `com.tencent.xinWeChat` frontmost focus, and relative coordinate bounds.

## Layered Recovery Flow

### L1: Session Valid or Process Exited

1. Launch the official app: `open -a /Applications/WeChat.app`.
2. Run `capture_wechat_qr.py capture --max-restarts 2`. On the L1 `进入微信` / `切换账号` screen, the helper verifies the official login window and tries 「进入微信」. If cooperative activation leaves WeChat in the background, the helper tries LaunchServices `open -a /Applications/WeChat.app` once and re-verifies the frontmost window. If the main `"微信"` window appears (`width >= 700, height >= 500`), capture returns `already_logged_in` (exit code `0`) with no QR image.
   - If direct login does not finish within the bounded wait, the helper tries 「切换账号」 or `Switch Account` once per verified login attempt. If a bounded restart returns to L1 after direct login was already tried, the helper goes straight to 「切换账号」. On the routine phone-confirm screen it first presses 「取消」 or `Cancel` when needed.
   - The helper treats a Qt button and its identically labelled child text as one control. If a verified, unambiguous 「进入微信」, 「取消」, or 「切换账号」 control has no `AXPress` action, the helper can click inside that control on the frontmost login window. It reads back the screen after the attempt, including when the result is unknown. Continue with L2 once capture returns `qr_ready` and `qr_verified: true`. Stop and escalate immediately on any security challenge.
3. Proceed directly to [Post-Login Reopening and Handoff](#post-login-reopening-and-handoff).

### L2: Routine Re-Login or QR Required (Second Screen Available)

**Live finding**: Forced desktop logout pops up WeChat 4.x's routine sheet (`为了你的账号安全，请重新登录。` + `我知道了`) over the login window, and clicking 「我知道了 → 进入微信」 frequently stalls the QR screen on an infinite blurred spinner for more than 40 seconds while WeChat 4.x ignores plain `SIGTERM`. Also, macOS Screen Sharing / Screen Recording may attach a tiny `< 100×80` `"Window"` indicator pill at `layer=0` over the login window. `capture_wechat_qr.py capture --max-restarts 2` ignores tiny non-security overlay pills (`< 100×80`), recognizes the routine forced-logout popup and blurred spinner click-free, and performs bounded graceful AppKit restarts (`NSRunningApplication.terminate()` for `com.tencent.xinWeChat`, escalating through `SIGTERM` and `forceTerminate()` only if needed, followed by `open -a /Applications/WeChat.app`) to produce a crisp, scannable QR code in seconds.

**Verified platform constraint**: WeChat mobile blocks album and long-press QR recognition for desktop logins (`无法识别 · 可直接使用微信的扫一扫摄像头进行扫码`). The operator must display the delivered QR image on a second screen (such as a laptop or tablet) and scan it with the phone camera. As an alternative when a second screen is available, the operator can also connect via macOS Screen Sharing / remote desktop.

1. **Capture and locally decode-verify the QR**:

   ```sh
   python3 ./scripts/capture_wechat_qr.py capture --max-restarts 2
   ```

   - **Expired QR refresh**: WeChat 4.x may keep an expired QR visually crisp (`扫码登录` / `仅传输文件`) without displaying an "expired" overlay. If the operator reports the QR is expired (`失效`) or after a `wait-login` timeout, do **not** resend the stale on-screen QR; force a single graceful AppKit restart before capturing a fresh server QR:

     ```sh
     python3 ./scripts/capture_wechat_qr.py capture --refresh --max-restarts 2
     ```

     `--refresh` requires `max_restarts >= 1`, waits up to the login-window deadline to decode and record an ephemeral in-memory fingerprint of the prior QR before performing at most 1 restart (polling until deadline without a second restart), rejects unchanged or mixed frames containing that stale QR (`qr_unchanged_after_refresh`), and stops with `qr_not_ready` (`refresh_baseline_qr_not_found`, zero restarts) rather than restarting blind if no baseline QR decodes (use regular `capture --max-restarts 2` without `--refresh` for a blurred spinner with no readable QR). It preserves all safety gates (zero restarts on `already_logged_in`, `security_challenge` dialogs/OCR, conflicting quick-relogin + QR screens, or unrecognized screens). A verified QR that first appears after switching from L1 is fresh and can be used without a restart.
   - Uses `/usr/sbin/screencapture -x -o -l <wid>` into a private `0700` staging directory with a non-dot filename (`frame.png`), hardens to `0600` before atomic promotion to the canonical non-symlink temporary PNG in the resolved process temp directory (`TMPDIR`, e.g. `/private/var/folders/...` on macOS), and returns it in JSON `output_path`; transient empty or missing frames right after relaunch are retried cleanly until the deadline (`capture_frame_unavailable`, zero restarts).
   - Precompiles a one-time macOS Vision `VNDetectBarcodesRequest` and `VNRecognizeTextRequest` helper (`30s` timeout per analysis) locally:
     - Hard-stops immediately (`security_challenge`, zero restarts) if challenge text (`滑块`, `安全验证`, `短信`, `辅助验证`, `封禁`, `冻结`, etc.) is detected.
     - Polls the confirmed `"微信"` login window up to the deadline for a verified `http://weixin.qq.com/x/...` or `https://...` (`login.weixin.qq.com`, `login.wechat.com`, `weixin.qq.com/x/...`) QR payload (reporting redacted `qr_verified: true` and `qr_host`, never exposing the live login token URL). Never delivers a blurred spinner.
     - Resolves routine L1 login through 「进入微信」 followed by 「切换账号」 when needed. Only locally verified QR images reach delivery.
     - Allows bounded restarts only when routine login/spinner text (`为了你的账号安全，请重新登录`, `仅传输文件`, etc.) is positively identified; stops with zero restarts on missing, non-WeChat-titled, or unrecognized screens (`unknown_login_state`).
   - If the main window (`width >= 700, height >= 500`, ignoring any residual `280x380` login window) is already present, returns `already_logged_in` with zero restarts.

2. **Deliver the verified QR privately**:

   - **Primary (Feishu app DM)**:

     ```sh
     python3 ./scripts/deliver_qr.py feishu --qr "$qr_path" --config ~/.config/trend-animals/wechat-alert.json
     ```

     (where `"$qr_path"` is the canonical `output_path` returned by `capture_wechat_qr.py capture --max-restarts 2`, passed verbatim to `deliver_qr.py --qr`; any custom `--output` or `--qr` path on macOS must be a canonical non-symlink path, avoiding the `/tmp` symlink in favor of `/private/tmp/...`).

     - Validates real PNG structure (`IHDR` through `IEND`) before calling HTTP transport or touching cleanup.
     - Uploads via `POST <api_base>/im/v1/images` (`multipart/form-data`, default timeout `45.0`s), sends optional `--caption` right above the image, and sends `msg_type="image"` via `POST <api_base>/im/v1/messages`.
     - Hard-blocks `chat_id` and rejects insecure (`!= 0600`) or symlinked configs/env files and non-HTTPS or credential-bearing `api_base` URLs.
     - If Feishu returns error `99991672`, reports redacted `missing_upload_scope` (the app lacks `im:resource:upload` permission) without leaking `app_id`, `app_secret`, `receive_id`, or `tenant_access_token`.
     - Deletes `"$qr_path"` inside `finally` on both success and failure (surfacing `local_cleanup_ok: false` without resending if local removal fails after a confirmed send).
     - Before sending the current verified QR, the scheduled tab records and reads back `qr_cleanup_pending: true` through the [daily report skill](../trend-v3-daily-report/SKILL.md#小时视觉观察). The shared pause stores a Boolean. Keep the image path and credential material out of the record.
     - If the tab still sees routine login and cannot obtain a fresh QR, run `deliver_qr.py feishu-notice --slot "$slot" --config ~/.config/trend-animals/wechat-alert.json` with the Taipei slot from the hourly command. The scheduled marker and current Taipei hour must both match after the lock and before transmission. The command reserves one redacted text DM per slot. A notice that misses its hour stays unsent.
     - Record `unknown` separately from `failed`. After an unconfirmed QR delivery, read back login and keep the reservation. Scheduled recovery uses the private Feishu recipient and checks again at eligible whole hours without a manual reply.

   - **Optional explicit fallback for interactive recovery (1:1 owner-shared iCloud Drive folder)**:

     > **Important**: If `deliver_qr.py feishu` fails (such as `missing_upload_scope`), its `finally` cleanup has already removed `"$qr_path"`. Before switching to the opt-in iCloud fallback, run `capture_wechat_qr.py capture` again to recapture a fresh QR and pass its new `output_path`.

     ```sh
     python3 ./scripts/capture_wechat_qr.py capture --max-restarts 2
     python3 ./scripts/deliver_qr.py icloud --qr "$fresh_qr_path" --recovery-config ~/.config/trend-animals/wechat-recovery.json
     ```

     - This fallback requires `expected_owner` and is strictly for a temporary 1:1 owner-shared folder while Feishu `im:resource:upload` is pending.
     - Accepts `icloud_dir` and required `expected_owner` (plus optional `cloud_metadata_bin`) only from the external `0600` recovery config or explicit CLI flags (`--icloud-dir`, `--expected-owner`, `--cloud-metadata`).
     - Binds an open directory descriptor (`dir_fd`) across metadata verification, stale `wechat-login-qr-*.png` cleanup, timestamped atomic `wechat-login-qr-YYYYMMDD-HHMMSS.png` creation, and `uploaded: true` polling (verifying `shared: true` and `expected_owner` match while NEVER touching `YYYY-MM-DD*.html` daily report files).
     - Always run cleanup immediately after scan or timeout:

       ```sh
       python3 ./scripts/deliver_qr.py cleanup --recovery-config ~/.config/trend-animals/wechat-recovery.json
       ```

3. **Wait for login completion**:

   ```sh
   python3 ./scripts/capture_wechat_qr.py wait-login --timeout 120
   ```

   - Polls CoreGraphics layer-0 on-screen windows until a `"微信"` window with `width >= 700, height >= 500` appears, ignoring any residual `280x380` login window.

### L3: QR Required (Single Phone Only)

If a QR scan is required and the operator only has a single phone with no second screen or macOS Screen Sharing access:

1. Inform the operator clearly that physical camera scanning is required because WeChat mobile blocks album QR recognition for desktop login.
2. Do not fabricate or retry automated login loops.
3. Fall back to existing daily-report cached evidence or authorized API gap-fill rules.

## Collection window recovery

Use the current scheduled notice and the [hourly collection check](../trend-v3-daily-report/SKILL.md#采集进展与限权恢复).
The host must confirm delivery to the active launch. Reservations, unknown sends,
expired notices, read-only wakes, host reverify and frozen-only capture cannot
authorize a window action. The host and tab share one opportunity for the report
date and original hour. A replacement tab does not replenish it.

When `collection-check` returns `diagnose`, inspect the current screen and
expected controls. If the reader is unavailable, reconnect or reselect the app
once in the same session using the existing tool. If the tool still cannot read
the screen, record pending and stop. Do the same when the user is active, the
window identity is unclear, a login or warning is visible, or the required
controls cannot be verified. Use the exact `recover-collection` command from the
notice and its owner-only round directory. Supply an owner-only proof JSON in that
directory with the observed `step`, `outcome`, zoned `observed_at` and measured
`duration_seconds`. Include the original `scope_key` for a checkpoint. Confirm
`tool_available` and `screen_verified`, and record `security_prompt` and
`user_active` from fresh observations. These fields describe the screen.
Include the official `wechat_pid` and `approved_window_key` (PID:number) from the same observation. For a closed mini-program, bind the main window instead. The read-only probe with the verified `expected_pid` returns the target `window_key` or `main_window_key` for this check. The host validates the observation against the active launch and original hour.

The helper raises a unique existing target or opens a confirmed closed target.
Opening binds the official running PID and main window and rechecks each
unique readable control before pressing it. A changed, hidden or ambiguous
control stops the sequence. An unknown final press cannot trigger the recent
item. This path never starts WeChat.

For a foreground window that fails two read-only response checks, submit
`unresponsive_checks: 2` while the original step remains within its limits.
The helper spends the slot before minimizing and restoring once. After
`window_adjusted`, verify actual progress. If the window still does not respond,
update the proof with a later observation and `minimize_restore_failed: true`.
The helper can then use the same attempt for one verified close and reopen.
Do not repeat a click or scroll with an unknown result to collect this proof.
`window_ready` means the window was read back. Confirm the Financial Assets
page or progress in the interrupted step before resuming missing work.
If verification fails, preserve prior evidence and use the normal publication
path only when there are eligible facts.

## Unresponsive mini-program in an authorized report round

Use this flow for a logged-in official WeChat session during the current authorized
report round. A host reverify token, unknown window identity, a changed foreground
window, or any login or security prompt stops this flow.

Scheduled notices now use the collection window recovery flow above. The
compatibility entry point below still requires a verified dispatch and shares
the same round state and quota. Keep the exact owner-only round directory.

```sh
"$pinned_python" "$service_root/host/daily_wechat_probe.py" recover-unresponsive \
  --state "$round_evidence/unresponsive-recovery.json" --proof "$claim_proof"
```

Supply the same fresh failure proof after `window_adjusted`, with two read-only checks, an ineffective adjustment, and time and attempts remaining. The command rechecks the official PID and unique foreground target,
closes only that window and calls the restricted same-release opener once. It
checks that the main window survives and a different mini-program window is
visible without a login prompt. On `recovered`, verify actual progress before
continuing unfinished searches. Reuse a complete current Financial Assets reading.
If the first action in the new window remains unresponsive, stop and record it
as pending. A stop, interruption or unknown action outcome consumes the round's
one recovery. Read-only or recovery-disabled rounds must not run this command.

The manual compatibility phases below share that exact round state and the
same one-attempt limit for an already-authorized round.

1. Use the compatibility phases only with the current authorization and
   existing proof that a permitted minimize/restore was ineffective. Verify
   the single approved foreground target and its File menu Close Window action. Use the same fresh failure and budget proof as the scheduled close flow.
2. Use the same release's `host/daily_wechat_probe.py` with the pinned Python.
   Use one fixed `unresponsive-recovery.json` path in this round's private
   evidence directory through any tab move. Keep the directory owner-only and
   write each fresh proof as an owner-only JSON file. Use absolute paths.

   ```sh
   "$pinned_python" "$service_root/host/daily_wechat_probe.py" unresponsive claim \
     --state "$round_evidence/unresponsive-recovery.json" --proof "$claim_proof"
   ```

   The proof uses observed values for `executable` (official WeChat executable),
   `wechat_pid` (official main process), `target` (「趋势动物Pro」 without brackets),
   `approved_window_key` and `foreground_window_key` (window owner PID and CG
   window number as `PID:number`), `authorized: true`, `logged_in: true`,
   `security_prompt: false`, and `host_reverify: false`. For `claim` record
   `minimize_restore_attempts: 1`, `symptom: "unresponsive"` or `"still_loading"`,
   and `close_menu_action: "performClose:"` after checking the menu. The
   read-only probe checks that the approved mini-program is the first visible
   normal WeChat window. Host login pause, pending QR cleanup and an active
   host reverify grant stop the ordinary flow.
3. Only after `close_once`, recheck the actual foreground target and use
   Computer Use to invoke that verified File menu action (`performClose:`) once.
   Recheck that the same official WeChat process remains logged in and the old
   window is gone. Run the same command with `closed` and fresh common proof,
   plus `close_performed: true`. Keep the same `approved_window_key` for
   `closed` and `verify`. The probe must still see the original official
   main window after close. After `reopen_once` run the same-release
   [open_trend_pro.swift](./scripts/open_trend_pro.swift) once with
   `--running-pid <PID> <main-window-key> <original-slot-end-unix-seconds>`. The helper checks that deadline before each press. Any other
   assistant or probe result, including `already_open` at this stage, stops recovery.
4. After the helper returns `opened`, use the read-only probe and check
   the Financial Assets board. Before any new refresh, obtain `refresh_once` from the notice’s shared `claim-refresh` command. Scroll and verify an overlapping row
   between adjacent views. Submit `verify` with the fresh common proof including
   the new `foreground_window_key`, and record `reopen_status: "opened"`,
   `board_group: "金融资产"`, previously confirmed or newly authorized `board_refreshed: true`, the actual zoned
   `board_observed_at`, and the positive count of `overlapping_rows`.
   Resume the current checkpoint only on `recovered`. Full board coverage
   still requires the normal head-to-tail verification.

An unknown result or interruption after either action grant consumes the attempt.
Keep the round record. Stop on a close failure, exhausted attempt, or lost identity.
No force quit, closing other windows, global shortcuts, unverified clicks, or
additional permissions are used in this flow.

## Post-Login Reopening and Handoff

In a scheduled notice that grants the existing login flow, use the supplied
`reopen-after-login` command after confirming login. It checks the same window
opportunity, uses the restricted opener and leaves the existing login and QR
cleanup checks in effect. The standalone commands below apply to separately
authorized manual work.

1. Run [open_trend_pro.swift](./scripts/open_trend_pro.swift) to reopen 「趋势动物Pro」:

   ```sh
   swift ./scripts/open_trend_pro.swift --self-test
   swift ./scripts/open_trend_pro.swift
   ```

   - Checks `CGPreflightPostEventAccess()` before normal operation. If the mini-program is already visible, the helper returns `already_open`. A visible WeChat login window with no visible main window returns `login_required` with zero clicks and no activation.
   - When the main window is hidden, closed to the Dock (⌘W), or WeChat has exited, the helper first opens the official bundle with a bounded wait. It checks again for the mini-program and for a login window before any clicks. `--dry-run` plans clicks only from an already-visible main window and never opens or activates WeChat.
   - After focusing the official client, a best-effort `AXRaise` brings its matched main window above sibling WeChat windows. Every click still requires Accessibility access, official foreground identity, a visible main window (at least 700 × 500), valid relative coordinates, and topmost ownership at the click point.
   - Default click sequence: `discover` `(29, 250)` -> `mini_programs` `(155, 260)` -> `pinned_trend_pro` `(350, 355)` -> fallback `recent_trend_pro` `(350, 218)` if `"趋势动物Pro"` is not yet open. Coordinates are overridable via external `0600` JSON config or CLI flags (`--discover`, `--mini-programs`, `--pinned`, `--recent`).

2. Once 「趋势动物Pro」 is `window_visible`, verify WeChat and 「趋势动物Pro」 window visibility with the read-only host probe (`daily_wechat_probe.py`, expecting `ProbeResult(status='window_visible', ...)`):

   ```sh
   PYTHONPATH=~/.config/trend-animals python3 -c "import daily_wechat_probe; print(daily_wechat_probe.probe_wechat_window())"
   ```

   - For a successful **L1** recovery where no QR image was captured, this completes verification and you can hand off directly to `trend-animals-visual` / `hourly_visual.py recover`.

3. **If any QR was captured/delivered (L2)**, verify cleanup explicitly before reporting QR cleanup complete or handing off to `trend-animals-visual` / `hourly_visual.py recover` (never infer QR cleanup from `daily_wechat_probe.py` alone, which checks process and window visibility only):

   - Confirm **no** `deliver_qr.py` attempt reported `"local_cleanup_ok": false` and the successful delivery returned `"local_cleanup_ok": true` (note: input/config validation errors omit `local_cleanup_ok` when cleanup succeeded and emit `"local_cleanup_ok": false` only when cleanup failed; if the iCloud fallback was used, also confirm `deliver_qr.py cleanup` succeeded).
   - Confirm each applicable recorded `output_path` variable is populated and absent on disk:
     - Primary Feishu delivery only:

       ```sh
       [ -n "$qr_path" ] && test ! -e "$qr_path"
       ```

     - If recaptured for the iCloud fallback (single fail-fast chain so an uncleaned primary file cannot be masked):

       ```sh
       [ -n "$qr_path" ] && test ! -e "$qr_path" && [ -n "$fresh_qr_path" ] && test ! -e "$fresh_qr_path"
       ```

   - If `"local_cleanup_ok"` is `false` (for example when `deliver_qr.py` preserved a path whose inode/identity changed) or any captured `output_path` still exists on disk, do **not** run unconditional deletion on that path; surface `cleanup_error` to the operator and leave QR cleanup reported as unresolved.
   - While the scheduled pause shows `qr_cleanup_pending: true`, keep the pause and avoid capturing or sending a new QR. Use the daily report recovery entry to attest cleanup of the original pending QR with `pending_qr_cleanup_verified: true` and `qr_cleanup_verified: true`. To resume reading, also prove the current visible board. If the board is unavailable, record the confirmed cleanup with the continuing login blocker.
