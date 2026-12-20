# ADR 0032: Dedicated Android display device (Device Owner, lock-task, local maintenance, reversible hiding)

Status: Proposed (V1 PR 15, owner-directed hardware integration; acceptance by the owner on merge). Behaviour is verified on the JVM against a fake policy port only. **Nothing here is verified on the ZenPad until the M8b rows of `docs/ACCEPTANCE.md` say so.** This ADR is **V1** work during the V2 implementation hold: it neither lifts nor depends on the hold and introduces no V2 abstraction. It amends ADR 0030 decision 8 (out of scope: device owner, hiding apps, launcher replacement, kiosk lock) for the Android side only; every other decision of ADR 0030 stands.

## Context

ADR 0030 deliberately left the tablet a general-purpose Android device with one read-only app. For rehearsal and performance the operator needs it to behave as a sole-purpose part of the appliance: Cue Display on screen, no casual way to leave it, a deliberate way back into Android. Evidence from 2026-12-20 (ACCEPTANCE M8, operator and agent reports): ASUS ZenPad P01Z, Android 5.0.2 (API 21), x86, factory-reset, advertises device administration and managed users, `dpm` exists, no device owner was observed, shell attempts to disable or hide packages were refused, and `ReaderWatchdog` (PR 14) contains a blocked accessory reader. API 21 is old: `setKeyguardDisabled`, `setStatusBarDisabled`, `setGlobalSetting`, lock-task features and most modern management commands do not exist there, and Android 5.0/5.1 does **not** end a lock-task session when the package leaves the allowlist.

## Decision

1. **Same application, same identity** (`local.cue.display`, same signing key, API 21, no native code). No second management app. It adds a `DeviceAdminReceiver` with no logic, no declared admin policy and no command interface, plus one activity-alias for the HOME role that is **disabled until dedicated mode is enabled**. No permission is added, none is requested, no network.
2. **Unmanaged operation is the default and the fallback.** Without device ownership the app is exactly the read-only display of ADR 0030. Every management capability is used only when its authority actually exists; a policy that cannot be applied leaves the ordinary display (`Dedicated.Mode.DEGRADED`), never a half lock.
3. **Dedicated mode is a persisted, deliberate choice**, never a side effect of provisioning. Enabling requires: device owner, a locally configured maintenance PIN, a successful use of that PIN at least once (the escape was tested) and a live maintenance session. It then authorises the package for lock-task, enables the HOME alias and registers it as the persistent preferred HOME activity, checks `isLockTaskPermitted`, and only then sets the flag (flag last; on failure everything is rolled back). The app enters lock-task (`startLockTask`) whenever it is visible and the decision says so; on API 21 lock-task suppresses Home, recents and the notification shade. Kiosk operation does not depend on the accessory link.
4. **Local maintenance** is a PIN chosen on the device (no built-in or universal PIN; it is not in Git), stored as a salted PBKDF2 hash, reached by a concealed gesture (seven taps on the header within four seconds) that only **opens the PIN screen**. Wrong PINs are rate-limited with a doubling, bounded lock-out. A session lasts 30 minutes, is bound to the boot, and is the only state in which the app leaves lock-task (`stopLockTask`, which API 21 requires the app to call itself), opens Android settings and developer options, changes the PIN, enables or disables dedicated mode, hides or restores packages, or removes device ownership. During a session nothing re-locks and reader recovery schedules no relaunch. The PIN guards against casual and accidental access; it is **not** a defence against someone who can use USB debugging, and ADB remains the recovery route.
5. **Restart safety.** `ReaderWatchdog` is unchanged; it still ends the process. The relaunch alarm is now additionally withheld during a maintenance session and by a loop guard (at most three relaunches per minute). If the new bookkeeping fails, the PR 14 behaviour applies unchanged. A restarted process holds no cached status and, with the flag set, re-enters lock-task.
6. **Reversal comes first.** Disabling clears the flag before removing policies. Deprovisioning restores hidden packages, leaves lock-task, clears the persistent HOME and the lock-task list and only then clears device ownership; any earlier failure keeps ownership so the procedure can be retried. Factory reset is a documented last resort, never the normal route.
7. **Selective hiding** uses `setApplicationHidden` (reversible, no data deleted) from an explicit allowlist compiled into the APK (`assets/hide-allowlist.txt`, empty until the operator approves entries from a real inventory), at most ten packages per batch, journalled before each change, never touching packages protected by name or by role (launcher, keyboard, settings, package installer, USB handlers, the app itself), unknown packages or anything not listed. A failed batch is undone. Restoration returns exactly what Cue hid.
8. **Provisioning is done with the supported `dpm set-device-owner` over the existing ADB connection** on a device that is not already provisioned in the way Android forbids. If this ROM refuses it, work stops: no root, no system-partition change, no reset without the operator's separate approval. The unmanaged display keeps working.
9. **Boundaries unchanged:** no playback command, no control path, no change to Cue Core or the host adapter, no network, no ADB at runtime, optional peripheral. Powering the tablet on when USB power returns, charging, battery and depletion behaviour are not promised here (PR 16).

## Alternatives

* **A second device-management app:** two identities and signing paths for no benefit.
* **Screen pinning or immersive mode only:** not a managed kiosk; the user can leave it.
* **Removing or disabling system packages:** destructive, not allowed by the ROM from the shell, and unnecessary; hiding is reversible.
* **A hard-coded or remotely managed maintenance credential:** violates offline operation and the no-universal-PIN rule.
* **Replacing the ASUS launcher:** deliberately not done; it stays available for recovery.
* **Newer APIs (`setKeyguardDisabled`, lock-task features, `setGlobalSetting`):** do not exist on API 21; screen-on is `FLAG_KEEP_SCREEN_ON`, a non-secure keyguard is dismissed by window flags, and timeout/brightness/stay-awake are local Android settings.

## Consequences

* A forgotten PIN with USB debugging off needs a factory reset. The setup screen says so; keep USB debugging available at least until the runbook's validation has passed.
* The allowlist changes only by rebuilding the APK, which keeps every hidden package reviewable in Git and reproducible.
* `dpm set-device-owner` may be refused on a previously provisioned API 21 device; that is discovered only by trying it (runbook stage C) and is recorded honestly.
* Maintenance PIN rate limiting resets with a reboot (the lock-out deadline is boot-bound). Physical access already allows a power cycle.

## Validation

JVM: `DedicatedTests` (lifecycle, maintenance, provisioning, deprovisioning, hiding, restart guard, gesture), run by `android/build.sh test` and `tests/test_android.py`; Python: `tests/test_android_provisioning.py` (the preflight sends only inspection commands, the allowlist is valid and unprotected, governance unchanged), `tests/test_display_parity.py` (manifest least privilege). Physical: `docs/DISPLAY-PROVISIONING.md` and ACCEPTANCE M8b, **NOT RUN** until recorded.
