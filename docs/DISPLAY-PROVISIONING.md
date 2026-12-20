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

## Recovery and removal (always in this order)

1. **From the tablet:** seven taps, PIN, "Disable dedicated mode", then, if wanted, "Remove all policies and device owner...".
2. **PIN lost, USB debugging on:** `adb install -r` the APK (or `adb shell pm clear local.cue.display` which clears the PIN and the flag but **not** ownership), relaunch, set a new PIN. Policies that remain are removed by the app's reconcile or by stage D2.
3. **App unusable:** `adb shell am force-stop local.cue.display`, then `adb install -r` a good APK. The ASUS launcher is still installed.
4. **Factory reset is the last resort** (erases everything on the tablet, then apps and settings are redone from stage B). Use it only if ownership cannot be removed and ADB is unavailable.
