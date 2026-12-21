# Cue Display (Android)

The wired status display for Cue (V1): a read-only Android app that receives Cue's status from the host adapter over a USB accessory link and shows it. Design and protocol: [docs/DISPLAY.md](../docs/DISPLAY.md), decision: [ADR 0030](../docs/adr/0030-wired-android-accessory-status-display.md), hardware procedure: [docs/DISPLAY-HARDWARE-VALIDATION.md](../docs/DISPLAY-HARDWARE-VALIDATION.md).

Development only. Nothing in this directory is installed on the appliance, and none of its build dependencies are runtime dependencies of Cue.

* Package `local.cue.display`, `minSdkVersion` and `targetSdkVersion` 21 (Android 5.0), no permissions (a Device Owner receiver and a HOME trampoline that is disabled by default are declared, neither adds a permission), no network, no Google services, no WebView, no native code (so 32-bit x86 devices such as the ZenPad P01Z work, as does ARM).
* Plain Java 8 source compiled with `--release 8`, dexed with D8 for API 21.

## Build dependencies

Debian 13 packages (development machine or devcontainer; the devcontainer image does not include them, install on demand):

```sh
sudo apt-get install --no-install-recommends default-jdk-headless aapt apksigner zipalign unzip curl
```

Two inputs Debian does not package are pinned in [`toolchain.lock`](toolchain.lock) with SHA-256 and downloaded by `android/build.sh toolchain` into the ignored `android/.toolchain/`: the API 21 `android.jar` (Google's `android-21_r02` platform package) and `r8-8.13.25.jar` (contains D8). A hash mismatch aborts.

## Commands

```sh
android/build.sh toolchain    # fetch and verify the pinned inputs
android/build.sh test         # JVM unit tests: JSON, frame vectors, parity with the Python reference, receiver, freshness, presentation
android/build.sh apk          # android/build/cue-display.apk, v1-signed with a local development key
android/build.sh reproduce    # build twice into separate directories; the APKs must be byte-identical
```

`build.sh test` needs only a JDK (the logic classes do not touch Android APIs; `MainActivity.java` is the one class that needs the framework and is compiled against `android.jar` by `apk`). The Python suite runs the same through `tests/test_android.py` when a JDK is present, and also feeds the byte stream the real adapter produces through the Java receiver.

### Reproducibility and signing

Class files, dex, resources and the zip layout are deterministic (the zip is rewritten with sorted entries and a fixed timestamp by `tools/normalize_zip.py`; v1 signing adds no timestamp), so the same sources, toolchain and signing key give byte-identical APKs on the same JDK. Different JDK or tool versions can change the bytes; record `java -version` and the APK's SHA-256 with a hardware test. The signing key is generated on first use into `android/.keystore/` (untracked; the passphrase `cue-display` protects nothing of value and is only there because `keytool` requires one). An APK signed with another key cannot be installed over this one without `adb uninstall local.cue.display`. A release key and Play-style signing are out of scope.

## Install

Build here (DEV), copy the APK to the appliance and install it there with the `adb` that is on the appliance, with the tablet on its USB cable and USB debugging on (installation only; normal operation needs no ADB). The exact steps, with checksum verification, are runbook stage A:

```sh
adb install -r ~/cue-display.apk
adb shell am start -n local.cue.display/.MainActivity
```

Then follow the runbook. Uninstall: `adb uninstall local.cue.display`.

## Layout

| Path | Contents |
|---|---|
| `app/src/main/java/local/cue/display/` | `Json`, `Contract` (decode and validation), `StatusLink` (freshness), `Readiness` (assessment), `FrameParser`, `Receiver` (the ordered receive pipeline and connection generations), `Notice`, `Presenter` (text), `MainActivity` (USB, thread, screen) |
| `app/src/main/res/xml/accessory_filter.xml` | The accessory identity; must equal `cue/display/aoa.py` `IDENTITY` (a Python test checks it) |
| `app/src/test/java/` | `TestMain` (the tests, no framework), `StreamCheck` (stream replay) |
| `../tests/fixtures/status/`, `../tests/fixtures/display/` | The shared contract fixtures, the Python reference's parity decisions and the frame vectors |

When the Python contract or presentation changes, regenerate the golden files deliberately (`CUE_UPDATE_FIXTURES=1 python3 -m unittest tests.test_display_parity tests.test_display_protocol`) and make `android/build.sh test` pass again; the diff shows exactly what the display must now do differently.

## Limits of the current build

The app ran on the ZenPad on 2026-12-20 (see [ACCEPTANCE](../docs/ACCEPTANCE.md) M8): the permission dialog, `openAccessory`, the layout on the 1024 x 600 panel and rendering of the real status work. **Defect D1 (fixed, see below):** after some cable pulls the reader thread stays blocked in the kernel's `acc_read` (closing the descriptor does not wake it), the accessory device stays busy and the tablet cannot re-enter accessory mode. `ReaderWatchdog` now ends and relaunches the app process when a closed reader is still alive after 2 s; the JVM tests cover the decision, and the 2026-12-20 hardware retest covers the effect. Legibility at stage distance is not yet verified. The screen is kept awake while the app is in the foreground. Dedicated-device operation (Device Owner, lock-task kiosk, PIN-protected maintenance, reversible package hiding; [ADR 0032](../docs/adr/0032-dedicated-android-display-device.md), [runbook](../docs/DISPLAY-PROVISIONING.md)) is implemented (with two review remediations) but **inert until deliberately enabled** on a device where the app is the owner. It was physically validated on the ZenPad on 2026-12-20 and, for the first remediation, on 2026-12-21, except ownership removal, operation without ADB, the PIN-reset receiver and the USB recovery cooldown, which are unverified or deferred; the final remediation is software-complete and awaits an approved validation round (ACCEPTANCE M8b). The PIN-reset receiver is **disabled by default** and requires `android.permission.DUMP`, which on Android 5.0 is not limited to the ADB shell. There is still no launcher replacement and no power management.
