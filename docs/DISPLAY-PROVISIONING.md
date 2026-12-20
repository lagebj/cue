# Dedicated display device: provisioning runbook (operator-executed, staged, reversible)

**Status: run on the ZenPad on 2026-12-20; stages A, B, C, D (except the ownership removal, D2), E and F are done, D2 and G were deliberately skipped by the owner (ACCEPTANCE M8b).** Software is implemented and tested on the JVM and with fakes ([ADR 0032](adr/0032-dedicated-android-display-device.md)). Record every result in [ACCEPTANCE](ACCEPTANCE.md) section M8b. Nothing here changes Cue Core or the appliance's host adapter; **the tablet only**. Agents do not SSH to or modify the appliance or the tablet on their own: each stage that touches hardware needs the operator's explicit go-ahead, and physical actions (cable, taps, dialogs, reboots) are the operator's. The V2 implementation hold is unchanged.

Companion procedures: wired display [DISPLAY-HARDWARE-VALIDATION](DISPLAY-HARDWARE-VALIDATION.md), build [android/README](../android/README.md). Machines: **DEV** (builds the APK) and **OPTI** (the Dell, with the tablet on its cable and `adb`). Stop at the first unexpected result and record it.

**What this does and does not promise.** Cue Display becomes the only interface of the tablet while Android runs, with a PIN-protected way back. It does **not** promise that the tablet powers on by itself when USB power returns, charging or battery behaviour, cable length or depletion recovery (PR 16).

**Hazards, read first.**
* The PIN is chosen on the tablet. There is no default and no reset. Without the PIN, recovery needs USB debugging (below); keep it available until the whole procedure has passed.
* `dpm set-device-owner` on API 21 may be **refused** on an already provisioned device. Whether this ROM accepts it is unknown until stage C. If it refuses, **stop**: do not factory-reset, root or edit settings to get around it without a separate decision (reasons, consequences and recovery are written down and approved first). The unmanaged display keeps working.
* After device ownership has been removed, setting it again may also be refused. Stage D2 therefore asks for your decision before it removes ownership.
* The ASUS launcher is **never** removed or hidden by this procedure; it is the recovery launcher.

## Stage A. Preserve the baseline (read-only)

1. DEV: build and verify: `android/build.sh toolchain && android/build.sh test && android/build.sh reproduce && android/build.sh apk`; record `sha256sum android/build/cue-display.apk`, `java -version`, and `aapt dump badging android/build/cue-display.apk | grep -E "sdkVersion|uses-permission"` (sdk 21, **no** uses-permission).
2. The signing key is the existing untracked `android/.keystore/cue-display-dev.p12`. A different key cannot update the installed app (`INSTALL_FAILED_UPDATE_INCOMPATIBLE`) and would force an uninstall; do not generate a new key silently. Back the key up outside Git.
3. OPTI (tablet attached, USB debugging on, RSA prompt accepted): copy `android/tools/preflight.sh` and run `sh preflight.sh ~/cue-display-preflight`. It sends only inspection commands (a test proves the list) and writes the installed APK checksum and signing fingerprint, `dumpsys device_policy`, accounts, users, provisioning flags, settings and the package inventory into that directory. Keep the directory **out of Git** (it names the device).
4. Record: Android version and SDK, whether a device owner exists, `device_provisioned`, `user_setup_complete`, accounts, the installed APK checksum, whether its signing fingerprint equals the new build's (`apksigner verify --print-certs`), the way into maintenance today (USB debugging plus the ASUS launcher and Settings), and that the AOA display still works (DISPLAY-HARDWARE-VALIDATION stage C).

## Stage B. Install the updated APK (reversible)

1. DEV to OPTI: copy the APK; on OPTI `sha256sum` must equal DEV's.
2. `adb install -r ~/cue-display.apk` (must say `Success`: the data and signature are compatible). `adb shell dumpsys package local.cue.display | grep -iE "permission|granted"`: nothing requested.
3. Launch it: `adb shell am start -n local.cue.display/.MainActivity`. It must behave exactly as before: unmanaged, no lock, accessory link works, **tap seven times quickly on the coloured header**: a PIN screen appears (first time: "Set a maintenance PIN"). Do not set the PIN yet if you are not ready; press Back.
4. Rollback: `adb install -r` the previous APK, or `adb uninstall local.cue.display`.

## Stage C. Provision Device Owner (needs your explicit approval and a recheck of stage A)

Preconditions: stage A recorded; no other owner; you accept the hazards above.

```sh
adb shell dpm set-device-owner local.cue.display/.DeviceAdmin
adb shell dumpsys device_policy | grep -iE "device owner|admin"
```

Expected on success: a line saying the device owner was set to `local.cue.display`, and the dump naming the package. On refusal, **record the exact message and stop**; the app remains an unmanaged display (nothing was changed). Then re-open the app, verify the display and AOA still work, the permission dialog behaviour, and that the maintenance screen status shows "Device owner: yes". No kiosk exists yet.

## Stage D. Establish and test maintenance recovery (before any lock)

1. On the tablet: seven taps on the header, set the PIN, then enter it: the screen shows the authorised menu. This is the escape test; dedicated mode cannot be enabled before it.
2. In the menu: open Android settings and return; open Developer options; confirm USB debugging can be reached. "End maintenance and return to Cue" returns to the display. A wrong PIN is refused and, after five, delayed; the right PIN does not work during the delay.
3. **D2. Deprovisioning path.** *Order decision (owner, 2026-12-20): the final ownership-removal test runs **last**, after stages E-G, because it may be irreversible on this ROM; "Disable dedicated mode" with ownership kept is tested in stage E instead, and the escape and recovery routes (PIN, ADB, the ASUS launcher) are proven first.* Tested once, while nothing else depends on it: Decide first: ownership may not be re-grantable on this ROM. If you accept, menu "Remove all policies and device owner..." must end with an unmanaged device (`dumpsys device_policy` shows no owner), the app still working and nothing hidden. Then repeat stage C. If re-provisioning is refused, record it: the milestone stops here with a working unmanaged display (a ROM limitation, reported as such).
4. Record the API 21 recovery facts you observe: whether leaving lock-task needs the app's own `stopLockTask` (expected) and what `dumpsys device_policy` shows after removal.

Do not proceed to stage E unless D1 passed (D2's final removal is deferred, see above).

## Stage E. Enable dedicated mode

1. Enter maintenance, choose "Enable dedicated mode". Refusal reasons are shown (no owner, no PIN, escape untested, no session, policy failure with rollback).
2. Return to Cue. Verify: full screen, no status bar pull-down, Home and Recent do nothing useful, the display stays awake, the disconnected/stale presentation still appears with the cable out.
3. Maintenance still works from the locked screen (taps + PIN); leaving it does not re-lock during the session and "End maintenance" locks again.
4. PR 14 recovery in dedicated mode (operator pulls the cable as in DISPLAY-HARDWARE-VALIDATION C3, repeat enough times that the stuck-reader case occurs): the app ends and returns **locked**, shows fresh status, never READY from cache, no restart loop (`adb logcat -d | grep CueDisplay`). Repeat once with a maintenance session open: nothing relaunches over it.
5. Reboot the tablet (your approval): Cue Display comes up as HOME, locked. Record what it needs (a touch, the accessory dialog).
6. Screen and lock: set local Android settings yourself (they are not app-managed on API 21): no screen lock or "swipe", stay awake while charging, brightness. Record them. Do not disable battery protection or thermal behaviour.

> **Observed on the ZenPad (2026-12-20):** after `adb install -r` the app is killed and the tablet shows the ASUS launcher until Cue Display is started again (`adb shell am start -n local.cue.display/.MainActivity`). Update the APK only at a maintenance moment, then restart the app; ticking "Use by default" on the first USB dialog is needed once and is stored by Android.

## Stage F. Selective hiding (small batches, each approved)

1. From the stage A inventory classify each package: essential Android; hardware, USB or power; maintenance and recovery; Cue; removable; **unknown (never touched)**. Never decide from a name containing ASUS, Google or Intel.
2. Put only clearly unnecessary entries (preinstalled games, commercial reading apps) into `android/app/src/main/assets/hide-allowlist.txt`, review the diff, rebuild, install, ten at most at a time.
3. Menu "Hide listed packages (next batch)" shows the plan (hide, already hidden, not installed, refused, deferred); approve it. After **each** batch verify: the display and AOA reconnect, dedicated mode, maintenance entry, ADB, installation. Then "Restore hidden packages" once and confirm the packages return. Storage or battery gains are not claimed without evidence.

## Stage G. Independent-device validation (with your approval for each physical action)

Normal operation without ADB; Cue absent (waiting state); tablet reboot; reconnect restores the correct state; Cue playback is independent throughout and Cue Core is **not** restarted or modified.

## Recovery contract

Four different things are often confused. They are not the same:

| Action | Keeps | Loses |
|---|---|---|
| `adb install -r` (reinstall in place) | **everything**: the PIN, dedicated flag, hiding journal, device ownership, policies | nothing; the running app is killed and the tablet shows the ASUS launcher until Cue Display is started. **It does not recover a forgotten PIN.** |
| `adb shell pm clear local.cue.display` (clear the app's data) | device ownership and, until the app next starts, the lock-task and HOME policies | the PIN, the dedicated flag, the **hiding journal**, the reconcile note. The next app start sees "not dedicated" and removes the leftover policies (JVM-tested, hardware-unverified); packages that were hidden **stay hidden** because the journal is gone (use "Restore all LISTED packages") |
| "Disable dedicated mode" / "Remove all policies and device owner..." (in maintenance, needs the PIN) | disable: ownership and the journal; remove: nothing is kept | disable: the kiosk; remove: the kiosk, the policies and ownership, after restoring hidden packages |
| Factory reset | nothing | **everything**, including the app, the PIN, ownership and all settings |

| Situation | What to do | Honest limits |
|---|---|---|
| **Forgotten PIN, USB debugging on** | Selective reset: `adb shell am broadcast -n local.cue.display/.RecoveryReceiver -a local.cue.display.RESET_MAINTENANCE_PIN` (prints `result=1`). It clears **only** the PIN, its session and its lock-out; dedicated mode, the journal, ownership and every policy stay. Then seven taps: the screen offers "Set a maintenance PIN" (and says it was cleared over ADB). **Set it at once**: until you do, whoever reaches the tablet can choose the PIN. | The receiver requires `android.permission.DUMP`, held only by the ADB shell and the system, so no installed app can send it, and it takes no parameter. Whoever can send it could also run `pm clear`, so it adds no power; it exists to avoid that command's collateral damage. **Not yet run on the tablet** (validation plan below). If the app was force-stopped, start it first. |
| **Forgotten PIN, no USB debugging** | None short of a **factory reset**. There is deliberately no universal PIN and no bypass. | This is why debugging is left on for this tablet (owner decision). |
| **App failure or crash loop** | `adb shell am force-stop local.cue.display`, then `adb install -r` a good APK (state is kept), then `adb shell am start -n local.cue.display/.MainActivity`. With the same signing key only. | A kiosk that cannot be left needs ADB or the PIN. |
| **Interrupted dedicated-mode provisioning** | Nothing: enabling sets the flag last. At the next app start `reconcile` removes policies applied without a flag (and re-applies lost ones when the flag is set). | The persistent-HOME registration itself cannot be read back on Android 5.0; only the HOME component is observed. |
| **Interrupted package hiding or restoring** | Each package is written to the journal (and the journal saved) **before** it is hidden, and removed only after it is verified visible. Repeat "Restore hidden packages"; it is idempotent. A failed batch reports `STILL HIDDEN` with the names. | If the journal itself is lost, use "Restore all LISTED packages", which unhides every package on the allowlist that is hidden (including one someone else had hidden before). |
| **Corrupted or missing state** | A garbled PIN record never authorises (it looks like a wrong PIN): use the selective reset. A missing PIN record means "not configured": the setup screen appears. A garbled session is no session. Garbled journal entries are ignored. | A storage write that fails is now reported, not hidden: a PIN, session or dedicated flag that could not be saved grants and changes nothing. |

## Recovery and removal (always in this order)

1. **From the tablet:** seven taps, PIN, "Disable dedicated mode", then, if wanted, "Remove all policies and device owner...".
2. **PIN lost:** see the recovery contract above (selective reset over ADB; otherwise a factory reset). Reinstalling the APK does **not** reset the PIN.
3. **App unusable:** see the recovery contract above.
4. **Factory reset is the last resort** (erases everything on the tablet, then apps and settings are redone from stage B). Use it only if the PIN is lost and ADB is unavailable, or ownership cannot be removed.

## What an expired maintenance session does on API 21

Three different things must not be confused:

1. **Cue's maintenance authorisation expires.** After 30 minutes (or an explicit end, or a reboot) every privileged Cue action refuses: each button, and each confirmation dialog, re-checks the session when it *runs*, not when it was drawn. The menu and any open confirmation are withdrawn at expiry. This is JVM-tested and is the strong guarantee.
2. **Android Settings or Developer options may still be on screen.** The app cannot close another application's screen, and an accessibility-service or activity-launch loop is deliberately not used. Nothing in Cue can change Android's own screens.
3. **Cue is brought back once and the kiosk locks again.** At the moment the session is granted the app sets a one-shot alarm for its expiry (it survives the death of the process). When it fires, Cue Display is started with `CLEAR_TOP`, which also removes the activities Cue itself started above it (Settings was started from Cue's task), and `onResume` enters lock-task again. This is **expected behaviour on API 21 and not yet verified on the tablet**: if Settings was in a different task, or the alarm is delayed, Settings stays visible until Cue becomes the foreground task, and the lock is restored when it does.

## Remediation validation (PR 16 follow-up; targeted, NOT RUN)

Everything below needs the operator's explicit approval **per step**; none of it removes device ownership or switches ADB off, and none of it repeats qualification that already passed (rows 1-3, 6, 9 of ACCEPTANCE M8b). Cue Core must stay running; start no show, keep the monitor low, and stop at any surprise.

| # | Step | Command or action | Consequence |
|---|---|---|---|
| R0 | Record the baseline | on OPTI: `sh preflight.sh ~/pre-remediation` (read-only), `systemctl show -p MainPID,NRestarts cue.service` | none |
| R1 | Hide batch 1 (so the journal is non-empty), operator on the tablet | maintenance menu, "Hide listed packages" | 10 packages hidden, reversible |
| R2 | Signed in-place update | `adb install -r ~/cue-display.apk`, then `adb shell am start -n local.cue.display/.MainActivity` | the app is killed; the tablet shows the ASUS launcher until restarted. Expect: still device owner (`dumpsys device_policy`), the **same PIN** works, dedicated mode still enabled, journal intact, locked again |
| R2a | Observed 2026-12-21: after `adb install -r` the "Use by default" accessory preference is gone | after the update, in maintenance replug the cable and tick "Use by default" once | Without it the kiosk blocks Android's permission dialog and the display shows no USB link. Do this after every APK replacement, before relying on a reboot |
| R3 | Journal preserved | menu "Restore hidden packages" | all 10 return, nothing else changes |
| R4 | Reboot into dedicated mode | `adb reboot` | the tablet restarts; expect locked Cue Display with no touch |
| R5 | Wrong-PIN lock-out | operator: seven taps, five wrong PINs, then the right one | the right one is refused for about 30 s, then accepted |
| R6 | Session expiry | operator: enter maintenance, open Android Settings, open "Hide listed packages" and **leave the confirmation open**, wait 30 min | expect: the confirmation and menu withdrawn, Cue Display brought forward once and locked; pressing "Hide" late never hides anything. If Settings stays up, record exactly how |
| R7 | USB disconnect and reconnect, repeated | operator pulls the cable 5 times; `adb logcat -d \| grep CueDisplay` | display recovers each time, locked, fresh status, never a cached READY |
| R8 | Stuck-reader recovery and the hold | operator pulls the cable in quick succession | at most 3 recoveries a minute; a further one shows "USB recovery paused" instead of another restart, then resumes. Not guaranteed to occur on demand |
| R9 | Selective PIN reset (optional, changes the PIN) | `adb shell am broadcast -n local.cue.display/.RecoveryReceiver -a local.cue.display.RESET_MAINTENANCE_PIN`, then operator sets a new PIN at once | PIN cleared only; dedicated mode, journal and ownership unchanged (check with `dumpsys device_policy` and the maintenance menu). A broadcast to a stopped app may not be delivered: start the app first |
| R10 | Cue Core independence | `systemctl show -p MainPID,NRestarts cue.service` before and after R1-R9, and one operator GO during a cable pull | unchanged PID, 0 restarts, playback unaffected |

Deferred and unchanged: removal of device ownership (D2) and operation with ADB off (G).
