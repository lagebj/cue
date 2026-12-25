# Release and recovery for the V1 appliance

Purpose: before V2 work began (the V2 implementation hold that this document served was lifted by the owner on 2026-12-25, see [ROADMAP](ROADMAP.md)), the working V1 appliance must be identified, its configuration backed up and verified, and its rollback understood. **PR 19 (2026-12-25) established the deployed baseline, took and verified the first configuration backup and rebuilt the Android app from the recovery material.** What has been exercised and what has not is stated in section 11; **no rollback has been run**. PR 19 created no tag; **PR 20 (2026-12-25) created the annotated tag `v1-baseline-2026-12-25` on `c5f6910` at the owner's direction** (section 10). No release exists. The sections below keep their PR 19 wording as the historical record; where a line says "the hold is not lifted" or "Not created", section 12 records what changed.

## 1. The deployed baseline (read on the appliance, 2026-12-25)

The appliance is made of **independently deployed components**. They are not at one revision, and that is deliberate: Core and the display adapter are separate trees, installers and units.

| Component | Deployed state | Evidence |
|---|---|---|
| Repository `main` | `523ca58` (PR 18) | `git log` |
| **Cue Core** (`/opt/cue`) | revision **`a37908f`** (`/opt/cue/VERSION`); all 24 installed Python files are byte-identical to git `a37908f` and to current `main` (later commits changed documentation and tests only) | backup `live-files.sha256` compared with git |
| **Display adapter** (`/opt/cue-display`) | **no `VERSION` file**; all installed files are byte-identical to `main` `523ca58` (source of the D3 fix, branch tip `a0cc1aa`), 3 of 11 files match `a37908f` | same comparison |
| **Display APK** (tablet) | `local.cue.display` versionCode 1, versionName 1.0, API 21, 55,953 bytes, SHA-256 `a118b7e769c1797956707e7d91ccee82e90fd9f753d569371322657250e4079f`; built from `main`, last touched by PR 16 (`11959ba`); `android/build.sh reproduce` produces the **same bytes** | pulled from the tablet; rebuilt twice from a clone of the bundle |
| APK signing certificate | `CN=Cue Display (local development key)`, RSA 2048, SHA-256 fingerprint `a0bb862b1f1d0029034b2759a2d4f0c3d2c2327cb520f77fe137c681649c70b5`, valid 2026-12-20 to 2051-12-14 | `apksigner verify --print-certs` |
| Debian | 13 (trixie), `/etc/debian_version` 13.8, kernel `7.3.4+deb13-amd64` | backup `inventory.txt` |
| Firmware | Dell OptiPlex 9020 USFF, BIOS A08 (2014-09-01), UEFI boot; `GRUB_TIMEOUT=5`, `GRUB_CMDLINE_LINUX_DEFAULT="quiet"` | the DMI firmware string read during the inspection, and `/etc/default/grub` (archived). **BIOS option values are not captured** (section 4) |
| Runtime packages | python3 3.13.5-1, python3-yaml 6.0.2-1+b2, python3-evdev 1.9.1-1, python3-usb 1.2.1-2, mpv 0.40.0-3+deb13u1, ffmpeg 7:7.1.6-0+deb13u1, alsa-utils 1.2.14-1, udisks2 2.10.1-12.1+deb13u2, polkitd 126-2, adb 1:34.0.5-12, libusb-1.0-0 2:1.0.28-1, systemd/udev 257.13-1~deb13u1. 813 packages are installed (all versions in `dpkg-all.tsv`, manually installed ones in `apt-manual.txt`) | backup |
| systemd | `cue.service` enabled and active; `cue-display.service` enabled and active (**the repository default is disabled**: the operator enabled it for the display work) | `systemd-state.txt`, enablement symlinks archived |
| Rules and drop-ins | `70-cue-controller.rules` (controller by vendor and product, group `cue-input`), `71-cue-display.rules` (generated; names the tablet's port by PCI function, `pci-0000:00:1a.0-usb-0:1.1`, ADR 0030), `50-cue-udisks.rules` (polkit: only user `cue` may mount removable filesystems), logind `50-cue.conf` (power key poweroff, suspend/hibernate/lid/idle ignored) and sleep `50-cue.conf` (all sleep disallowed). The installed polkit, logind and sleep files are byte-identical to the repository's; the display unit equals the repository's template with `@PREFIX@` and `@CONFIG@` filled in | backup compared with `deployment/` |
| Accounts | `cue` (system user, home `/var/lib/cue`, nologin; member of `audio`); `cue-display` (system user, nologin); the maintenance user is in `cue-display`, `plugdev` and `audio` | `accounts.txt` |
| Configuration | `/etc/cue/config.yaml` (root:cue 0640) and `/etc/cue/display.yaml` (root:root 0644). `config.yaml` sections: `setlist`, `audio` (automatic USB interface selection), `cache`, `usb`, `playback`, `logging`, `controller` (device by vendor/product, mappings for F1 to F5, exclusive grab). Values with device identifiers are **not** reproduced in Git | archived; read once for this PR |
| Cache | `/var/lib/cue` is 121,488 KB (119 MiB), two cached generations; limits 20 GiB total, 8 GiB per setlist, 15 GiB free reserved, one previous generation retained. The disk has 110 GB, 102 GB free | `cache-listing.txt`, `df.txt` |
| Android dedicated device | ASUS ZenPad P01Z, Android 5.0.2 (API 21, x86); Device Owner and dedicated mode were provisioned and exercised on 2026-12-20 (ACCEPTANCE M8b). `device_owner.xml` cannot be read over ADB on API 21, so ownership was **not re-read for this PR** | ACCEPTANCE |

**Observed inconsistency, not a defect:** Core `a37908f` and the adapter `523ca58` come from different revisions, and the adapter tree carries no version stamp. The version of the adapter is therefore only recoverable by comparing checksums with the repository (as done above). Adding a `VERSION` file to the display installer is recommended (section 10) and not done in this PR.

## 2. Recovery material and where it is held

Assembled on 2026-12-25 in the git-ignored folder `.cue-work/pr19/recovery/` of the owner's workspace (the owner's own machine, outside the appliance, **outside Git**, 82 MB, directory mode 0700, files 0600). This location was chosen by the owner on 2026-12-25. **It is one copy on one machine.** An independent second copy (encrypted removable media or the owner's own storage) is an owner action; the USB setlist stick must not be the only or the second destination.

| Item | Contents | Sensitive |
|---|---|---|
| `cue-backup-20261225/` | the appliance backup: `appliance-config.tgz` (83 entries), `SHA256SUMS`, `inventory.txt`, `live-files.sha256`, `live-meta.txt`, `dpkg-all.tsv`, `apt-manual.txt`, `systemd-state.txt`, `accounts.txt`, `cache-listing.txt`, `df.txt` | **yes**: local device identifiers |
| `cue-main-523ca58.bundle`, `cue-main-523ca58-source.tar.gz` | the whole repository history of `main` (clone with `git clone -b main <bundle>`; a bare clone has no `HEAD`) and a source-only archive | no |
| `cue-display-1.0-installed.apk` | the exact APK from the tablet, checksum above | no |
| `android-21_r02.zip`, `r8-8.13.25.jar` | the two pinned build inputs that Debian does not package (checksums in `android/toolchain.lock`) | no |
| `cue-display-dev.p12` | **the APK signing key** (PKCS12, alias `cue-display`). The owner chose on 2026-12-25 to include it in this set | **yes: whoever holds it can sign an app the tablet will accept as an update** |
| `README-RECOVERY-SET.txt`, `SHA256SUMS-SET` | description and checksums of the set | no |

**Signing key risks (owner decision recorded, risk stays open).** The key's password is a fixed value written in `android/build.sh` and therefore in Git; it protects nothing. Before PR 19 the file was world-readable (mode 0644); it was set to 0600 on 2026-12-25. With Device Owner provisioned, an APK signed by any other key cannot be installed over the current one, so **losing every copy of this key means the app can no longer be updated in place**: recovery would then be Device Owner removal (maintenance menu, which needs the PIN) or a factory reset, followed by a reinstall under a new key. Treat the key file like a password: keep the recovery set encrypted, and never place the key in Git, a diagnostic export or an issue. Replacing the development key with a protected one is a possible future decision and is not made here.

## 3. Host backup: procedure and evidence

`deployment/backup-appliance.sh` (operator-run with `sudo`; nothing runs it automatically):

```
D=/var/tmp/cue-backup-YYYYMMDD
sudo ~/backup-appliance.sh create $D     # checks every path and the free space BEFORE writing; refuses an existing directory
sudo ~/backup-appliance.sh verify $D     # checksums, restore into a temporary directory, compare, remove the temporary directory
sudo chown -R "$USER" $D                 # makes the copy readable so it can be taken off the appliance
```

It archives, with ownership and permissions preserved (`tar -p --numeric-owner`): `/etc/cue/config.yaml`, `/etc/cue/display.yaml`, `/opt/cue`, `/opt/cue-display`, both unit files and their enablement links, the controller and display udev rules, the polkit rule, the logind and sleep drop-ins, `/etc/default/grub`, `/etc/fstab` and `/etc/hostname`. It also records versions, package inventories, enablement state, service accounts and group membership, a listing and size of the cache, and the free space. It **does not archive the audio cache** and **never writes to the USB setlist stick** (it does not touch mounts). Free space is checked first (default minimum 256 MiB; the archive was 92 KB, the directory 164 KB), so temporary storage is bounded. A failed `create` removes its own incomplete directory.

The first real run on 2026-12-25 exposed a defect in the script itself (an empty root prefix made `tar -C ""` fail outside the test hook); it was fixed and regression-tested before the successful run recorded below. The 16 automated tests (`tests/test_recovery_backup.py`) run the real script against a scratch root and **are not hardware evidence**.

### Evidence (2026-12-25, operator ran `sudo` on the OptiPlex)

| Check | Result |
|---|---|
| `create` | created `/var/tmp/cue-backup-20261225` at 14:21:49 UTC, all expected paths present |
| `verify` on the appliance (as root) | integrity ok (10 files checksummed, archive readable); restored copy equals the recorded files in **contents, permissions and ownership**; restored copy equals the live system |
| Copy outside the appliance | copied to the workspace over SSH; `sha256sum -c SHA256SUMS` OK for all 10 files; archive lists 83 entries |
| Restore into a scratch directory off the appliance | all 72 recorded files match their checksums; `/opt/cue` equals git `a37908f`, `/opt/cue-display` equals `main` `523ca58`; unit, polkit, logind and sleep files equal the repository's; the live display rules and enablement links are present |
| **Not exercised** | restoring over the active install (deliberately not done); restoring ownership as a different user on another machine; reading the archive from a second storage location |

## 4. Offline reproducibility: what the material does and does not cover

The appliance runs offline, and recovery should not depend on a network being available at the moment of failure. The material above is **enough for some scenarios and explicitly not for others**:

| Scenario (section 7) | Recoverable with the recovery set alone? | Missing prerequisites |
|---|---|---|
| **Application rollback on the existing Debian** (A, B) | **Yes**: bundle or source archive, or the verified archive of `/opt/cue` and `/opt/cue-display`. `deployment/install.sh` and `install-display.sh` need no network | none beyond SSH or console access and `sudo` |
| **Config corruption** (C) | **Yes**: `config.yaml` and `display.yaml` are in the verified archive | none |
| **Android app or APK loss** (D) | **Yes, if the signing key survives**: the exact APK, its checksum, and a reproducible rebuild (shown in section 5) | the key; for an in-place update also USB debugging and the RSA authorisation of the host |
| **Replacement Debian install on the same hardware** (F) | **Partly.** Settings, accounts and the installed trees are recoverable, but **a package inventory is a list of names and versions, not the packages**. No Debian installation media, no package mirror or `.deb` cache is held, and a new install fetches the **current** trixie versions, not necessarily 13.8's | Debian 13 installation media and package access at install time (network or a local mirror), the BIOS settings written down by the owner |
| **Full SSD failure** (F) | **Partly, as above, plus: there is no disk image.** Everything is rebuilt, not restored. The cache is rebuilt from the setlist stick | as above; also the show audio itself, which lives on the stick and is not in any backup (section 6) |
| **Complete appliance replacement** (G) | **Partly, as F**, plus new hardware: the USB port name, controller and audio interface identities have to be re-established | as F; the hardware-dependent values in `display.yaml` and `config.yaml` |

A package inventory does **not** give bare-metal recovery and nothing here claims it does. A bare-metal path would need a disk image or installation media with a local package set; that is not held and not part of this PR. The BIOS and UEFI option values (boot mode, AC recovery) cannot be read from the running system without root tools that are not installed; they are known only as "UEFI boot" and "does not power on after AC loss" (operator observation), and the owner should record the full list from the setup screen (a photograph is sufficient).

## 5. Android recovery material

| Need | Where it is |
|---|---|
| The exact APK and checksum | `cue-display-1.0-installed.apk`, SHA-256 in section 1 |
| Its source revision | `main` as of `523ca58`; the app last changed in PR 16 (`11959ba`) |
| Rebuild | `git clone -b main cue-main-523ca58.bundle cue`; copy `android-21_r02.zip` and `r8-8.13.25.jar` into `cue/android/.toolchain/` and `cue-display-dev.p12` into `cue/android/.keystore/`; run `android/build.sh toolchain` (it finds the files and does **not** download) and `android/build.sh reproduce`. **Verified 2026-12-25 off the appliance: two builds, both `a118b7e7…079f`, identical to the installed APK** |
| Toolchain versions | OpenJDK 21.0.13.1 (`openjdk-21-jdk-headless 21.0.13.1+2-1~deb13u1`), `aapt 1:14~beta1-3`, `apksigner 35.0.2-1`, `zipalign 1:10.0.0+r36-1.1`; pinned inputs in `android/toolchain.lock`. The Debian build packages themselves are **not** in the recovery set; a different JDK may or may not reproduce the same bytes |
| Signing | key and fingerprint in sections 1 and 2; v1-only signature (API 21) |
| Provisioning, dedicated mode, accessory permission | [DISPLAY-PROVISIONING](DISPLAY-PROVISIONING.md) stages A to G and the recovery contract. After **any** APK replacement the USB accessory "Use by default" choice is lost and has to be granted again on the tablet |
| Package-hiding allowlist | recorded in ACCEPTANCE M8b (batch 1 of 10 packages); the app also journals what it hides |
| Maintenance recovery | seven taps on the header and the PIN; the selective PIN reset over ADB is documented but, by the operator's decision, was **not exercised**; Device Owner removal was also **not exercised** and stays so |
| API 21 and ASUS limits | stock Android 5.0.2, x86 build, no root, ADB cannot read `device_owner.xml` or back up the app's private data; the ASUS launcher and Settings stay reachable through maintenance; behaviour on other devices is unqualified |

**What can and cannot be recovered.** The APK, its signing and the provisioning procedure are fully reproducible. **The app's private state is not backed up and cannot be on this non-rooted tablet**: the maintenance PIN, the dedicated-mode flag and the hiding journal. After a replacement the PIN is set again and the dedicated mode re-enabled by following the runbook.

**APK reinstall versus tablet replacement.** `adb install -r` of the same-key APK keeps the PIN, the dedicated flag, the journal and Device Owner (scenario D). A replacement tablet starts empty and needs the whole of DISPLAY-PROVISIONING: stages A to E, then F for the hiding (scenario E). The tablet is not a dependency of playback in either case.

## 6. Storage

- **Measured before backing up:** 102 GB free on the appliance, the cache 119 MiB, the backup directory 164 KB; the recovery set 82 MB in the workspace. Temporary storage is bounded by the script's free-space check and the verify restore (a few hundred KB, removed on exit).
- **Regenerable, excluded:** the audio cache under `/var/lib/cue` (re-imported from the stick). It was not deleted or changed.
- **Not regenerable, identified separately:** `/etc/cue/config.yaml`, `/etc/cue/display.yaml`, the signing key, the BIOS settings (written down by hand only), the maintenance PIN (cannot be exported) and **the show audio**, whose only copy is the owner's setlist stick. Cue deliberately never writes to that stick. If the stick were lost, the cache would hold the only copy of the imported audio, which argues for an owner-held copy of the stick's contents (an owner decision; the 119 MiB cache could be added to the backup, and is not).
- **The stick stays read-only from Cue's side:** Cue mounts it `ro,nosuid,nodev,noexec`, **refuses a source that is mounted read-write** and only logs a warning (`source_mount_flags`) when a hardening flag is missing (`cue/usb.py`; `tests/test_usb.py`: the mount options, the foreign read-only mount and the flag report); the first physical import was observed read-only (ACCEPTANCE M2). The backup script does not mount or read the stick at all.

## 7. Rollback and restoration

Each scenario starts with **no cue playing** and, for those that restart a service, **an idle appliance** (a restart never starts playback but stops one that is playing). **None of A to G has been executed**; they are procedures, not evidence. Core and the display adapter stay independent: neither procedure touches the other's tree, and stopping the adapter never affects playback.

### A. Cue Core rollback (`/opt/cue`)

- **Material:** a clean checkout at the target revision (from the bundle), or the verified archive of `/opt/cue`; the config backup. On the appliance `~/cue-a37908f` is already a checkout at the baseline.
- **Actions:** in the checkout `sudo deployment/install.sh` (replaces `/opt/cue`, keeps `/etc/cue/config.yaml` and `/var/lib/cue`; **keeps no copy of the previous tree**); or, from the archive, extract it to a scratch directory, check `VERSION`, then replace `/opt/cue` by moving the old tree aside first. `sudo systemctl restart cue.service` when idle.
- **Dependencies and compatibility:** a newer revision may have added configuration keys that an older one rejects as unknown (the M5 `status:` section is the precedent); remove them first or the service will not start. The cache layout keeps its meaning (ADR 0007, 0020).
- **Verify:** `python3 -m cue --config /etc/cue/config.yaml --diagnose` prints the version; the journal shows a clean start and no playback; `python3 -m cue.status_view --once` exits 0; the cache is intact.
- **Risks:** an interrupted install leaves `/opt/cue.new`; the installer cleans it on the next run. Restart interrupts playing audio.

### B. Display adapter rollback (`/opt/cue-display`)

- **Material:** a checkout at the target revision or the archived tree; `display.yaml`.
- **Actions:** the quickest and fully reversible step is `sudo systemctl disable --now cue-display.service` (the repository default is disabled; playback is unaffected). To change the revision: `sudo deployment/display/install-display.sh` from the target checkout (own tree, own marker, no `.old` kept), or restore the archived tree and `display.yaml`; the udev rules are regenerated from `display.yaml` by the installer.
- **Compatibility:** **an adapter older than PR 18 (`523ca58`) rejects the stable `pci-…` port name**: restore the bus-form name (`1-1.1`) with it, which brings back defect D3. An adapter older than PR 12 does not exist.
- **Verify:** `journalctl -u cue-display` shows `display_connected`; the tablet shows the live status; Core is untouched (`cue.service` start time unchanged).
- **Risks:** the display shows CONNECTION LOST in between; playback does not need it.

### C. Configuration restoration

- **Material:** `config.yaml` and `display.yaml` from the verified archive.
- **Actions:** extract the archive into a scratch directory and compare with the live file; install with the original owner and mode (`config.yaml` root:cue 0640, `display.yaml` root:root 0644); restart `cue.service` when idle (and `cue-display.service` for the display file).
- **Compatibility:** the restored file must match the **installed** revision's keys (see A). An invalid configuration must fail visibly rather than start with a guess (M4 contract); `--diagnose` is the check.
- **Verify:** `--diagnose`, journal, status file.
- **Risks:** a restored file with an outdated `usb_port` name (section B).

### D. APK restoration (tablet keeps its identity)

- **Material:** the recorded APK and its checksum; the signing key only if the APK has to be **rebuilt**; USB debugging enabled and the host authorised.
- **Actions:** on the OptiPlex `sha256sum` the APK, then `adb install -r` (must print `Success`), start the app, grant the USB accessory "Use by default" again.
- **Compatibility:** only an APK signed by the same key updates in place; `INSTALL_FAILED_UPDATE_INCOMPATIBLE` means the key is wrong. `pm clear` is **not** a restoration: it loses the PIN, the flag and the journal and leaves packages hidden (recovery contract).
- **Verify:** DISPLAY-HARDWARE-VALIDATION stage C: AOA link, live status, kiosk.
- **Risks:** a wrong key, an unreachable ADB, a forgotten PIN (selective reset, documented, not exercised).

### E. Replacement tablet provisioning

- **Material:** the APK, `adb`, the runbook, the allowlist, a tablet with no accounts and no other owner, and the owner's decision to proceed. A different model is **unqualified** (API 21 and the x86 ABI are requirements; ASUS-specific behaviour was observed on one unit).
- **Actions:** DISPLAY-PROVISIONING stages A to E; hiding (stage F) only in batches the owner approves; enable USB debugging; set a new PIN.
- **Verify:** the maintenance escape test before any lock, then dedicated mode and the long-run checks that the runbook lists.
- **Risks:** Device Owner provisioning is hard to undo on this ROM; no state from the old tablet comes across; the old key and APK must be the ones used, or no further in-place updates are possible.

### F. Replacement SSD or Debian on the same hardware

- **Material:** Debian 13 installation media and package access (**not held**), the recovery set, the BIOS settings written down, the setlist stick, `deployment/bootstrap.sh` and the installers.
- **Actions:** install a minimal Debian 13; install the runtime packages from `dpkg-all.tsv`/`apt-manual.txt` (names, not necessarily the same versions); recreate the maintenance user and its groups; clone from the bundle; `sudo deployment/install.sh`; restore `config.yaml`; if used, `install-display.sh` and `display.yaml`; reapply the BIOS settings and the GRUB timeout; enable the units as in `systemd-state.txt`.
- **Verify:** `--diagnose`; a cold boot with no audio; import from the stick; playback only when the operator chooses to test it; every hardware row of ACCEPTANCE that the change touches has to be rerun, because **nothing from the old install carries over as evidence**.
- **Risks:** newer packages (mpv, ALSA, the kernel) may behave differently from the qualified ones; the USB port names must be re-checked (`ID_PATH`), because they depend on the hardware.

### G. Complete appliance replacement

- **Material:** as F, a new machine, its BIOS settings.
- **Actions:** as F, and identify the controller, the audio interface and the tablet's port again; `display.usb_port` takes the new machine's stable name.
- **Verify and risks:** as F; the whole V1 qualification is, in effect, to be redone on the new machine. The machine is a hardware dependency of everything, and none of these paths has been exercised.

## 8. Optional physical rollback test plan (NOT RUN)

Only with explicit owner approval, with **no audio playing** and the stage idle. None of this is done in PR 19, and V2 development does not depend on it (the owner accepted the risk, section 12).

1. Take and verify a fresh backup (section 3).
2. **A, mechanism test:** from `~/cue-a37908f` (the same revision as installed) run `sudo deployment/install.sh`, restart `cue.service` while idle, run `--diagnose` and `status_view --once`, confirm no audio. This exercises the replace-and-restart path without changing behaviour.
3. **B:** `systemctl disable --now cue-display.service`, confirm Core is unaffected, enable it again and confirm `display_connected`.
4. **C:** compare, then reinstall `display.yaml` from the archive (identical content), restart the adapter.
5. **D:** `adb install -r` the recorded APK over itself, grant "Use by default" again, confirm the display recovers.
6. Record each result, date and the operator's observations in ACCEPTANCE. Skipped steps stay "NOT RUN".

If the owner **declines** this plan, the accurate record is: rollback was never exercised, the procedures are documented and unproven, the backup is verified, and the owner accepts the risk that a first real rollback will meet a surprise. The operator-accepted risk of 2026-12-19 (Core rollback not run) remains in force until the owner replaces it.

## 9. V2 readiness assessment (PR 19 record; the hold has since been lifted, see section 12)

This section assesses the four conditions in [ROADMAP](ROADMAP.md) one by one. It adds **no new gate** and does not change the hold; **only the owner lifts it**, by changing the ROADMAP section through a reviewed change.

| Hold condition | State on 2026-12-25 | Left for the owner |
|---|---|---|
| 1. Management device qualified for its V1 display role | **Availability resolved** (the ZenPad is the management device, owner decision 2026-12-25). **Qualification PARTIAL:** the display, AOA link, dedicated mode, three-hour power run at brightness 35/255 on the short cable, tablet and host lifecycle and the D3 fix (two boots, accepted) have dated evidence. Open: cable length (long USB, blocked by hardware), higher brightness (excluded by decision), week and month storage, battery depletion and recovery, the sleeping-tablet host start | whether the recorded evidence satisfies the condition as written, or which open items are accepted risks |
| 2. Baseline identified, configuration backup documented and verified, rollback exercised or risk accepted | **Baseline identified** (section 1). **Backup documented, taken and verified** (section 3), recovery set held in one off-appliance location. **Rollback not exercised** | the second copy of the set; whether to run section 8 or accept the risk; approval of the tag (section 10); the BIOS settings written down |
| 3. Rollback exercised or owner-accepted | **NOT RUN.** No acceptance beyond the operator-accepted risk of 2026-12-19 | the decision |
| 4. Explicit owner authorisation | **Not given at PR 19.** Given on 2026-12-25 in PR 20 | the reviewed ROADMAP change (done in PR 20) |

**Remaining qualification gaps** (none of them was run in PR 19, and none is made a new condition): long-distance USB; long-term storage of the tablet; battery depletion and recovery; the operator's startup and shutdown actions as a written, rehearsed routine; the physical controller (the foot pedal; only a spare keyboard has been qualified); and a multichannel audio interface (V1 qualified only the iD4's stereo path). Hardware availability, formerly the blocker for the management device, is no longer one.

**Three different questions, kept apart:**

1. **Prerequisites for *starting V2 software*:** the four conditions above. None needs the pedal, the long cable or the multichannel interface, because V2 milestones are developed against simulated controllers and fixtures (ROADMAP dependency model).
2. **Hardware-feature qualifications:** each V2 hardware feature (management app over a long cable, the multichannel interface, physical capture) is qualified with its own evidence when that feature is built, and may not be claimed earlier.
3. **Concert readiness:** the owner's separate declaration (V12), which needs the pedal, the long cable and the rehearsal runs.

## 10. Baseline identification and a simple maintenance strategy

**Tag (proposal at PR 19, **Not created** then; created in PR 20, see section 12).** An annotated tag on the commit that holds this recovery documentation, for example `v1-baseline-2026-12-25`, whose message names the independently deployed components:

```
Cue V1 recovery baseline, 2026-12-25
core:     a37908f (installed /opt/cue VERSION)
adapter:  523ca58 source (installed /opt/cue-display, no VERSION file)
apk:      local.cue.display 1.0 (1), sha256 a118b7e7...079f, built from main, android/ last changed in 11959ba
cert:     sha256 a0bb862b...70b5 (development key, not in Git)
debian:   13.8, kernel 7.3.4+deb13-amd64
```

A tag identifies a source revision, **not** the three deployed ones; the message is what carries the component list. Creating it, a release or a deployment remains an owner-directed action.

**Maintenance strategy for V1 (during V2 development and after):**

1. Change the appliance only from a clean checkout of a merged revision, by the operator, when idle.
2. Run `backup-appliance.sh create` and `verify` **before** any change, and copy the result to the off-appliance location.
3. After a change, record the new component revisions in ACCEPTANCE with the date (as this PR does), and refresh the recovery set if the config, the installed code or the APK changed.
4. Keep Core, adapter and APK as three independent units: update, roll back and record each on its own.
5. Recommended small follow-ups (owner to direct; none made here): stamp `VERSION` into `/opt/cue-display`; keep `/opt/cue.previous` for instant rollback; put the BIOS settings in the recovery set; replace the development key with one whose password is not in Git.

## 11. Evidence status

| Item | Status |
|---|---|
| Deployed baseline identified | **Done 2026-12-25** (section 1); read-only inspection plus the operator's `sudo` backup |
| Configuration backup taken and verified | **Done 2026-12-25**: on the appliance and off it (section 3); one off-appliance copy |
| APK recovered and rebuilt from the recovery set | **Done 2026-12-25**: byte-identical to the installed APK |
| Baseline tag, bundle or archive in a release | tag **created in PR 20** (section 12); no release; the bundle and source archive exist in the recovery set, outside Git |
| Rollback A to G exercised on the appliance | **NOT RUN** (operator-accepted risk, 2026-12-19, for Core; the plan is section 8) |
| Restore over the active install | **NOT RUN** (deliberately) |
| Second off-appliance copy; BIOS settings captured | **Not done** (owner actions) |
| Release published or deployed | **None** |

## 12. Baseline closure and V2 authorisation (PR 20, 2026-12-25)

**Owner decisions (2026-12-25):** the ZenPad P01Z is the intended management device and its remaining physical qualification gaps are accepted to commence V2 development; the risk of an unexercised physical rollback is accepted given the verified recovery archive and these procedures; the baseline tag and the commencement of V2 development are authorised. The authoritative record, history, condition-by-condition resolution and guardrails are in [ROADMAP](ROADMAP.md). This does not make the appliance concert-ready and marks no unperformed test as passed.

**Baseline tag.** Annotated tag `v1-baseline-2026-12-25`, object `eb8a1b75` (the tag object id as pushed), pointing at `c5f6910` (the merged PR 19 commit that holds this documentation). It did not exist locally or on `origin` before creation and was pushed once, never forced. Its message carries the component list from section 1 (Core `a37908f`, adapter `523ca58` source, the APK identity and SHA-256, the signing certificate's public fingerprint, Debian 13.8, kernel 7.3.4+deb13-amd64) and points to these documents. It contains no key, password, device configuration or archive. The tag **must not be moved or deleted**; a correction is a new tag with a new name.

**What the tag is not:** it identifies a source revision, not the three independently deployed components; it is not a release and nothing was deployed; the recovery set (82 MB, one copy, outside Git) is separate and its second copy is still an owner action.

**Fallback.** The tag and the independent component recovery material (sections 2, 5 and 7) are the initial fallback. No permanent V1 maintenance branch is created: none is justified by a concrete maintenance need. If one arises, branch from the tag and record the reason.

| Item | Status after PR 20 |
|---|---|
| V1 baseline tag | **Created and verified** (local and `origin` resolve to `c5f6910`) |
| Rollback A to G on the appliance | **NOT RUN, risk accepted by the owner** |
| Restore over the active install | **NOT RUN** (deliberately) |
| Second off-appliance copy; BIOS settings captured | **Not done** (owner actions, unchanged) |
| Release published or deployed | **None** |

