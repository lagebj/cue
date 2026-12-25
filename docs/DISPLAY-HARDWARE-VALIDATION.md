# Wired display: hardware validation runbook (operator-executed, staged)

**Status: partly run on 2026-12-20; results and the defects found are in [ACCEPTANCE](ACCEPTANCE.md) section M8.** No automated test is evidence about the physical USB path. Agents do not SSH to, deploy to, restart or modify the appliance on their own: it was done on 2026-12-20 only with the operator's explicit authorization, every `sudo` command was run by the operator, and nothing is done during a performance, at a low monitor level. Design: [DISPLAY](DISPLAY.md). Decision: [ADR 0030](adr/0030-wired-android-accessory-status-display.md). Results table: [ACCEPTANCE](ACCEPTANCE.md) section M8. Core backup and rollback: [RELEASE-AND-RECOVERY](RELEASE-AND-RECOVERY.md).

**The working appliance is a protected baseline.** This procedure installs the display integration **beside** it, in its own tree `/opt/cue-display`. It never runs `deployment/install.sh`, never replaces `/opt/cue`, and never touches `/etc/cue/config.yaml`, `/var/lib/cue`, `cue.service`, the controller udev rules or the login and power policy. Nothing restarts Cue. If the installed Cue is too old to publish the status contract, the display installer **stops** and says so; upgrading Cue is a separate, deliberate decision outside this PR.

Two machines: **DEV** (development machine or devcontainer: builds the APK, no tablet attached) and **OPTI** (the Dell, with the tablet on a Micro-USB cable, `adb` installed). The tablet is an ASUS ZenPad P01Z (Android 5.0.2, API 21) or any API 21+ device with USB accessory support.

**The sequence** (each numbered step is one section below; stop at the first unexpected result and record it): 1 verify and record the baseline (Stage 0) · 2 build the APK on DEV and transfer it (A1, A2) · 3 install and launch it on the ZenPad (A3) · 4 choose the dedicated USB port and write the display configuration (B1, B2) · 5 run the non-mutating preflight (B2) · 6 install the isolated adapter (B3) · 7 replay controlled fixtures (B4) · 8 observe real application-level USB communication (B4, the tablet showing what was sent) · 9 connect to the live Cue status (C) · 10 unplug and reconnect the display without disturbing Cue (C3, D). Cold boot, extended power, unattended start and device provisioning are separate qualifications, not part of this sequence.

**Already known** (before the 2026-12-20 run): the ZenPad enumerates, ADB works, AOA protocol 2 was negotiated and both accessory enumerations were seen. **Verified on 2026-12-20** (see ACCEPTANCE M8): an application opening the accessory and application-level rendering. **Dedicated tablet validation, including the PR 16 remediation rounds (round 1 executed 2026-12-21, round 2 planned and NOT RUN), lives in [DISPLAY-PROVISIONING](DISPLAY-PROVISIONING.md); it is not part of this wired-display procedure.** **Defect D1** (a reader blocked in the kernel after some cable pulls) is contained by the app's `ReaderWatchdog` (PR 14) and was retested on the tablet (ACCEPTANCE M8, 6 of 6 recoveries); the cause inside the tablet's kernel is not fixed. **PR 17 (2026-12-21 and 2026-12-25) qualified power and lifecycle on the short cable and found defect D3** (the display did not always reconnect after a host start; fixed in PR 18 and accepted by the owner on 2026-12-25 on two verified boots): see "Power and appliance lifecycle" below and ACCEPTANCE "PR 17". **Still open:** cable length (blocked by hardware), higher brightness (owner decision: not run), week and month storage, the sleeping-tablet host start, and D3 itself (dedicated provisioning: [DISPLAY-PROVISIONING](DISPLAY-PROVISIONING.md), ACCEPTANCE M8b). The display is connected directly to OPTI by its own cable and reserved port.

**Fixed paths, no overrides.** The scripts act only on `/opt/cue-display`, `/etc/cue/display.yaml`, `/etc/systemd/system/cue-display.service` and `/etc/udev/rules.d/71-cue-display.rules`. They never touch `/opt/cue`, `/etc/cue/config.yaml` or `/var/lib/cue`, and refuse (before changing anything) an existing `/opt/cue-display` that is a symlink or that the installer did not create. They never trigger udev events for USB devices: a **replug of the tablet** applies (install) or revokes (removal) its permissions.

Four things are proved separately and must not be confused:

1. **AOA negotiation**: the host switched the tablet to accessory mode (`lsusb` shows `18d1:2d00` or `2d01`).
2. **Endpoint availability**: the adapter claimed the accessory interface and a bulk write completed (`display_connected`). A completed write only means the USB controller accepted the data; it does not prove the app read it.
3. **Application-level communication**: the app shows what was sent (a fixture's headline appears on the tablet).
4. **Operator readiness**: the right state is legible and correct at the distance and light of use. Not closed by this runbook (section 12).

## Stage 0. Baseline and preservation (OPTI)

```sh
cd <checkout>; git rev-parse HEAD; git status --short
cat /opt/cue/VERSION; systemctl is-enabled cue.service; systemctl is-active cue.service; systemctl show -p MainPID cue.service
PYTHONPATH=/opt/cue python3 -m cue --config /etc/cue/config.yaml --diagnose
dpkg-query -W python3 python3-yaml python3-usb libusb-1.0-0 adb 2>&1
uname -r; lsusb; lsusb -t
ls -l /etc/udev/rules.d/ /etc/systemd/system/cue*.service /etc/cue/ /opt > ~/baseline-listing.txt; cat ~/baseline-listing.txt
sudo sha256sum /etc/cue/config.yaml /etc/systemd/system/cue.service /etc/udev/rules.d/70-cue-controller.rules > ~/baseline-sha256.txt
```

Write the output down (outside Git). Note whether `python3-usb` and `libusb-1.0-0` are **already installed**: removal later must not remove what was there before. Only a display configuration, a unit, a rule and `/opt/cue-display` will be added; a backup of the core is still wise:

```sh
BACKUP=~/cue-backup-$(cat /opt/cue/VERSION)-$(date +%F).tgz       # note this exact name
sudo tar -C / -czpf "$BACKUP" etc/cue opt/cue etc/systemd/system/cue.service etc/udev/rules.d/70-cue-controller.rules
tar -tzf "$BACKUP" | head -30; echo "$BACKUP"
```

## Stage A. Application installation

### A1. Build the APK (DEV)

```sh
git checkout <reviewed commit>; git status --short            # clean
android/build.sh toolchain && android/build.sh test           # expect: N passed, 0 failed
android/build.sh reproduce                                    # expect: reproducible: identical
android/build.sh apk
sha256sum android/build/cue-display.apk
aapt dump badging android/build/cue-display.apk | grep -E "sdkVersion|uses-permission|usb"    # sdkVersion:'21'; NO uses-permission line
```

### A2. Transfer to OPTI

```sh
scp android/build/cue-display.apk <user>@<opti>:~/cue-display.apk        # run by you; maintenance network only, never at rehearsal
```

On OPTI: `sha256sum ~/cue-display.apk` must equal the value recorded on DEV.

### A3. Install with ADB (OPTI)

1. Tablet: enable Developer options, then **USB debugging**. Connect it to OPTI. Accept the RSA prompt on the tablet.
2. ```sh
   adb devices                                      # one device, state "device" (unauthorized: re-accept the prompt)
   adb install -r ~/cue-display.apk                 # Success   (if it complains about the signature: adb uninstall local.cue.display)
   adb shell pm list packages local.cue.display     # package:local.cue.display
   adb shell dumpsys package local.cue.display | grep -iE "permission|granted"      # no INTERNET or any other requested permission
   adb shell am start -n local.cue.display/.MainActivity
   ```
3. Expected on the tablet: landscape, black screen, a header **WAITING FOR CUE** and a line saying there is no USB link to Cue. No READY of any kind. If the screen does not appear: `adb logcat -d | tail -50`.

This stage has proved only that the app installs and starts. Nothing about USB.

## Stage B. Isolated USB communication (no real Cue involved)

### B1. Find the device and its port (OPTI)

```sh
lsusb; lsusb -t          # the tablet's vendor:product, and its bus-port path such as 1-4.2 (use the port you will keep using)
udevadm info -q property -p /sys/bus/usb/devices/1-4.2 | grep ID_PATH=     # its STABLE name, e.g. pci-0000:00:1a.0-usb-0:4.2
```

**Configure the stable name, not the bus-port path.** The kernel numbers the two USB controllers in probe order and the order changed between boots on the OptiPlex (ACCEPTANCE D3), so `1-4.2` can become `2-4.2`. `usb_port: "pci-0000:00:1a.0-usb-0:4.2"` names the same physical port in every boot; the installed launcher `/opt/cue-display/cue-display --config /etc/cue/display.yaml --list` prints both names for each device (`python3 -m cue.display` works only inside a checkout, not from the installed tree).

### B2. Configure and run the installer preflight

```sh
cd <checkout>; git fetch && git checkout <reviewed commit>
sudo cp -n examples/display.yaml /etc/cue/display.yaml     # -n: never overwrites an existing display configuration
sudoedit /etc/cue/display.yaml                             # quoted vendor_id, product_id and usb_port (REQUIRED); serial optional
CUE_DISPLAY_PREFLIGHT=1 deployment/display/install-display.sh      # checks everything, changes NOTHING
```

Expected: the lines `status file: <path>` (the file the adapter will read: `display.status_file`, default `/run/cue/status.json`) and one status verdict, then `preflight OK: configuration valid, contract compatible, dependencies usable. Nothing was installed.` The preflight verifies, from a staged copy and with the exact `python3 -I` invocation the service uses:

| Check | Meaning | Outcome |
|---|---|---|
| Configuration | `invalid display configuration` = the YAML or ids; `the adapter could not start` = broken code, not configuration | stops |
| Installed contract | `/opt/cue` declares the same `cue.status` schema versions this adapter understands (read with `python3 -I -B`: nothing is written into `/opt/cue`) | mismatch or missing: stops, `Not upgrading Cue here` |
| Status file | judged with the adapter's own presentation contract: **fresh and compatible** (`status: compatible and fresh`), **absent** (Cue not running: fine), **stale** (compatible but the publisher is stopped: fine), **invalid** or **incompatible** (stops) | Readiness (audio, setlist, controller) is never judged |
| PyUSB and libusb | usable | otherwise stops; `CUE_SKIP_APT=1` makes the real installer fail instead of installing |

Missing packages: install them first (`sudo apt-get install --no-install-recommends python3-usb libusb-1.0-0`) or let the real installer do it when it has network access. For an offline appliance install them beforehand and run with `CUE_SKIP_APT=1`.

### B3. Install (OPTI), still disabled

```sh
sudo deployment/display/install-display.sh                 # add CUE_SKIP_APT=1 if offline
ls -l /opt/cue-display/cue-display /etc/udev/rules.d/71-cue-display.rules /etc/systemd/system/cue-display.service
cat /etc/udev/rules.d/71-cue-display.rules                 # three rules, each with KERNEL=="<your port>", GROUP="cue-display", MODE="0660"
systemctl is-enabled cue-display.service; systemctl is-active cue-display.service      # disabled / inactive
cd / && sudo -u cue-display /opt/cue-display/cue-display --config /etc/cue/display.yaml --list
diff <(ls -l /etc/udev/rules.d/ /etc/systemd/system/cue*.service /etc/cue/ /opt) ~/baseline-listing.txt     # only the display additions differ
sudo sha256sum -c ~/baseline-sha256.txt; systemctl show -p MainPID cue.service       # unchanged files, same MainPID
```

**Now unplug and replug the tablet** (the installer only reloads the udev rules; it triggers no events, so no other USB device is touched). Then `ls -l /dev/bus/usb/<bus>/<device>` for the tablet shows group `cue-display`, mode `0660`, and the keyboard, controller and audio interface are unchanged.

Expected `--list`: the tablet under "normal mode ... SELECTED". A device that matches the ids but sits at another port is reported as present **but not used**. The installed tree is root-owned; the installer did not run `deployment/install.sh`.

### B4. Negotiate and replay controlled fixtures

The fixtures stand in for Cue; they are written to a scratch file, never to `/run/cue`. Two terminals on OPTI.

Terminal 1:

```sh
umask 022; cd / && /opt/cue-display/cue-display replay --out /var/tmp/cue-display-fixture.json --hold 6 --loop \
  state_ready state_playing state_stopping state_complete state_error audio_missing audio_ambiguous audio_indeterminate \
  controller_missing failed_import_retained import_in_progress @silent:5 @garbage:4 @remove:4 shutdown @newinstance startup
```

Terminal 2:

```sh
cd / && sudo -u cue-display /opt/cue-display/cue-display --config /etc/cue/display.yaml --status-file /var/tmp/cue-display-fixture.json
```

Observe, and record each separately:

| What | Expected | Proves |
|---|---|---|
| `display_aoa_started protocol=2 port=...` | The tablet was in normal mode at your port | AOA negotiation request accepted |
| `lsusb` | `18d1:2d00` or `2d01` at the **same** port | Negotiation done (`2d01` means adb is also enabled) |
| Tablet | An Android dialog about the USB accessory for "Cue Display". Press OK (tick "Use by default" if offered) | The accessory filter matches (`Cue` / `Cue Display` / `1.0`) |
| `display_connected` | Within about 10 s of the start | Endpoint availability only |
| Tablet | The fixtures in turn, six seconds each: READY (armed cue, next, GO accepted), PLAYING with progress, STOPPING, SET COMPLETE, ERROR, audio MISSING / AMBIGUOUS / UNKNOWN (words FAIL/CHECK on the tiles), controller CHECK, import messages | **Application-level communication** |
| `@silent` (5 s) | Within about 2 s: grey **CONNECTION LOST**, the last state dimmed and labelled "LAST KNOWN STATE - NOT CURRENT", tiles "-", no GO line | Freshness |
| `@garbage`, `@remove` | **INVALID STATUS** with no old state; then connection lost | Failure behaviour |
| `shutdown`, `@newinstance`, `startup` | CUE SHUTTING DOWN (never READY); a new instance is adopted; STARTING UP, then recovery | Contract transitions |

The accessory dialog and whether the app starts by itself after attach are **unverified on API 21**: if the app does not come to the foreground after the dialog, start it with `adb shell am start -n local.cue.display/.MainActivity` and record that it did not auto-start. Do not assume it will start by itself after every reconnect or reboot: record what happens in section 12.

Stop both terminals with Ctrl-C (the adapter closes only its own interface). Delete the scratch file.

## Stage C. Integration with the existing appliance

Cue is running as usual (idle, setlist loaded, controller connected, monitor low).

### C1. Connect to the real status

```sh
sudo systemctl start cue-display.service           # deliberate; still not enabled
systemctl status cue-display.service --no-pager; journalctl -u cue-display -b --no-pager | tail
PYTHONPATH=/opt/cue python3 -m cue.status_view --once        # the terminal reference presentation
```

Expected: `active (running)`, `display_connected`, and the tablet shows the same headline, armed cue, next cue and warnings as `status_view`. `journalctl -u cue` shows nothing new because of the display, and `systemctl show -p MainPID cue.service` is unchanged.

### C2. Compare, navigate and play (keyboard or pedal; check `/etc/cue/config.yaml` for the keys)

| Action | Expected on the tablet (about half a second) |
|---|---|
| NEXT, NEXT, PREVIOUS | Armed cue and "n / total" change; still READY; the terminal reference agrees |
| GO | STARTING then **PLAYING**, progress and times (shown as an estimate); "GO: REFUSED" while playing |
| STOP while playing | STOPPING then READY on the **same** cue |
| GO and let it finish | The next cue is armed after natural completion; after the last cue SET COMPLETE |
| Unplug the controller, replug | Controller tile CHECK, READY: CHECK WARNINGS, then OK again; nothing plays |
| Unplug the audio interface while idle | NOT READY, audio FAIL; replug returns READY; nothing plays |

The tablet has no control; nothing it does reaches Cue.

### C3. Remove the display during operation

| Action | Expected |
|---|---|
| Unplug the tablet cable while idle | `display_disconnected` or `display_absent` in the adapter log (a write may succeed into a buffer first: detection time is **not** guaranteed to be immediate; record it); the tablet, if it still has power, shows the old state dimmed as not current; Cue unaffected |
| Replug | The adapter negotiates again (or re-adopts), `display_connected`; the tablet shows the live state with advancing `seq`. If the permission dialog or the app launch needs a touch, record it |
| Unplug and replug **during playback** | Playback is not interrupted; no GO or STOP results |

### C4. Cue without the display

`sudo systemctl stop cue-display.service`, unplug the tablet: GO, STOP, NEXT work exactly as before; `systemctl is-active cue.service` is `active`. Then start the adapter with no tablet attached: `display_absent` is logged once and then at most every 30 s; Cue unaffected. Optional: `sudo systemctl kill -s SIGKILL cue-display.service` while Cue plays: Cue unaffected; systemd restarts the adapter after 5 s.

## Stage D. Recovery and rollback

| Action | Expected |
|---|---|
| Force-stop the app on the tablet while connected | The adapter may keep reporting success for a while because the USB controller buffers writes; it logs `display_disconnected kind=timeout` **when** a write stalls (record how long that took). Relaunching the app or replugging restores the display |
| `sudo systemctl restart cue-display.service` | The tablet is still in accessory mode at your port: it is re-adopted without negotiation (`display_connected`); if the tablet does not respond, replug |
| Replug the tablet | Re-enumeration, negotiation, connection, as in B4 |
| Disable USB debugging on the tablet, remove it from OPTI's adb (`adb kill-server`), replug | The adapter and app work **without ADB**; `lsusb` shows `18d1:2d00`, not `2d01`. Record whether the app launches by itself, whether the dialog reappears, and the lock-screen behaviour |
| Reboot the **tablet** | Record what happens on its own: this is not assumed to restore the app |
| Reboot OPTI (cold), idle, by you | Remember the adapter is **disabled by default**: it does not start by itself unless you ran `sudo systemctl enable cue-display.service`. Test once without enabling (the display stays at "no USB link"), then, only if you choose to, with it enabled. Boot never starts audio |
| `sudo systemctl restart cue.service` (when idle, by you) | The tablet shows CONNECTION LOST or STARTING UP, then the new instance; the adapter needs no restart |

### Removal

```sh
sudo systemctl stop cue-display.service
sudo deployment/display/remove-display.sh --purge     # unit, rule, /opt/cue-display, /etc/cue/display.yaml, the cue-display account
ls -l /dev/bus/usb/<bus>/<device>                     # a tablet still plugged in KEEPS group cue-display until it is replugged
# unplug and replug the tablet: its node is now enumerated without the display rule (root:root as any other unmatched device)
sudo sha256sum -c ~/baseline-sha256.txt
diff <(ls -l /etc/udev/rules.d/ /etc/systemd/system/cue*.service /etc/cue/ /opt) ~/baseline-listing.txt          # no difference
systemctl list-unit-files 'cue*'; systemctl show -p MainPID cue.service                                           # cue.service only; same MainPID
```

Packages that were **already installed** before Stage 0 (see your notes) stay. If you installed `python3-usb` and `libusb-1.0-0` for this test and want them gone: `sudo apt-get remove python3-usb libusb-1.0-0` (the remover never does this). On OPTI with the tablet attached: `adb uninstall local.cue.display`. Because `/opt/cue` was never replaced, **no Cue rollback is needed**. If you ever did restore from the backup, use the exact file name you noted: `tar -tzf "$BACKUP"`, then RELEASE-AND-RECOVERY section 4.

## Troubleshooting

| Symptom | Likely cause and action |
|---|---|
| Installer: `invalid display configuration` | `usb_port` missing or placeholder ids still present; the message above names the field |
| Installer: `the adapter could not start (exit N)` | The installed tree or the Python is broken, not the configuration; the traceback is printed |
| Installer: `contract mismatch` / `no compatible Cue is installed` | The running Cue does not publish the status contract this adapter expects. Stop; do not upgrade Cue as part of this validation; record it |
| `--list`: "present, but not at the configured port" | The tablet is on another USB port; replug into the configured one, or change `usb_port` deliberately |
| `--list`: "no configured device in normal mode" | Wrong ids, the tablet already in accessory mode (then `lsusb` shows `18d1:2d0x` at the configured port: that is adopted), or a charge-only cable |
| `display_connect_failed kind=permission` | The udev rule did not apply to this node: `ls -l /dev/bus/usb/*/*`; the rule applies only when the device is enumerated, so unplug and replug the tablet (the scripts never trigger udev events). Check that `usb_port` is the port the tablet is on |
| `kind=protocol` ("does not support Android Open Accessory") | The ROM does not offer AOA: this transport fails qualification for the device |
| `kind=timeout` after `display_aoa_started` | The tablet did not re-enumerate at the same port within 8 s: direct port without a hub, better cable; unlock the tablet |
| `display_serial_mismatch` / `display_accessory_identity_mismatch` | A different device sits at the display port or its serial differs; nothing was sent or opened. Replace deliberately by editing the configuration |
| Connected, but the app never appears | The accessory dialog waits on the locked or dark screen; the APK is not installed; or the accessory strings do not match |
| App shows INVALID STATUS or INCOMPATIBLE | The host is sending a notice: read the detail in the adapter log and `cue.status_view --once` |
| `cue-display.service` fails with a sandbox error | A directive is unsupported by this systemd; `systemd-analyze verify /etc/systemd/system/cue-display.service`; record the message, do not weaken the unit unrecorded |

## Power and appliance lifecycle (PR 17; results in [ACCEPTANCE](ACCEPTANCE.md) "PR 17")

Observed on the short cable, the direct port `1-1.1` and the locked brightness (35/255). **Everything below is observed behaviour, not a promise.** Physical steps are the operator's; agents do not shut down, reboot or power-cycle either machine on their own, and `sudo` on the OptiPlex needs the operator's password.

### Observed state model

| State | What was observed |
|---|---|
| Host on, tablet running, link up | Live status; USB power keeps the battery full, cool and stable for three hours of rehearsal-like use at 35/255 |
| Host on, tablet cable out | Cue unaffected; tablet shows CONNECTION LOST; replug restores the link in about 4 s of enumeration, no touch or dialog |
| Host on, tablet restarting | Cue unaffected; adapter logs timeouts, then `display_absent`; about 33 s from the tablet's USB disconnect to a live link and about 67 s from the tap; **one AOA attempt may time out before the next succeeds** |
| Host on, tablet asleep (power button) | Screen stays off on a status change; one press wakes it with correct state. The adapter reconnects every 6 s while the tablet sleeps (journal noise only) |
| Host on, tablet off | USB power does **not** start it. It sits in a non-Android charge state (`0b05:7780`) until its **power button** is pressed; Android is up about 15 s later and the link about 40 s after the press |
| Host shut down, mains connected | Tablet shows CONNECTION LOST within 1-2 s and **keeps its screen on** (screen timeout is "never"), **not charging** (the host's USB ports are unpowered). Observed for 3 minutes only; no depletion time was measured |
| Host shut down, mains removed | No change for the tablet; the OptiPlex does **not** power on when mains returns (no BIOS change was made) |
| Host restarted (reboot) | The tablet keeps USB power; with the adapter enabled it reconnects about 4 s after the boot starts, with no touch or ADB (before the PR 18 fix this failed whenever the kernel swapped its USB bus numbers, defect D3) |
| Cold host start | Cue ready about 4 s after the kernel starts, about 25-30 s after the power button; no audio; armed cue resets to cue 1 |

### Procedures supported by the evidence (not yet optimised)

**Start of a rehearsal.** Connect mains, audio interface outputs and (if not connected) the display and foot controller. Press the OptiPlex's power button; Cue is ready in about 30 s and never starts audio. If the tablet is off, press its power button; the display is live about 40 s later with no touch. If the display stays at CONNECTION LOST although Cue is ready and the tablet is up, check `journalctl -u cue-display` for `display_absent` and that `usb_port` is the stable name (see D3); playback does not need the display.

**End of a rehearsal / storage.** Stop playback. `sudo systemctl poweroff`. Once the OptiPlex is off, power the tablet off from its power menu (**Power off, not Restart**): a tablet left running keeps its screen on from its own battery. Disconnect mains. This is the only stored state that was observed (about 3.9 days, tablet off, mains out, 2026-12-21 to 2026-12-25): the tablet needed its power button on return and **its battery level after storage was not observed**. Overnight, one-week and one-month storage, and the drain of "on", "asleep" and "off" compared, are **pending**; do not extrapolate from one four-day observation.

**Unavoidable operator actions:** the OptiPlex power button; the tablet power button after it was off or asleep; waking a sleeping tablet.

### D3 (fixed in PR 18, accepted 2026-12-25): the display did not always reconnect after a host start

In 3 of the 8 boots in the journal the kernel numbered the two EHCI controllers the other way round, so the same physical port was `2-1.1` and not `1-1.1` (see ACCEPTANCE D3). `display.usb_port` and the generated `KERNEL=="<port>"` udev rules name the bus number, so they miss the tablet: it enumerates but is never negotiated or given group access. A restart is not a reliable remedy (each boot is another draw); the same physical port in the same boot is stable. Check with `readlink -f /sys/bus/usb/devices/usb1` and `journalctl -u cue-display | grep display_absent`.

**Correction (separate PR, [ADR 0030](adr/0030-wired-android-accessory-status-display.md) amendment 2026-12-25; verified on two boots on the OptiPlex):** `usb_port` also accepts the stable name `pci-0000:00:1a.0-usb-0:1.1`, and the generated udev rule then pins the controller's PCI function and the port chain instead of the bus number. The bus-port form still works unchanged. To adopt it on the appliance, **in this order** (the installed adapter is the old code until the installer has run, and the old code rejects a stable name, so a config edited first stops the adapter starting): check out the reviewed commit, run `sudo deployment/display/install-display.sh` with the existing bus-port configuration (it starts and restarts nothing), run `/opt/cue-display/cue-display --config /etc/cue/display.yaml --list`, copy the stable name into `usb_port`, rerun the installer (the udev rule is regenerated), restart `cue-display.service` and replug the tablet. Run on the OptiPlex on 2026-12-25 and verified over two host restarts, one with the kernel's bus numbers swapped and one in the usual order, each with `display_connected` and no ADB command (ACCEPTANCE "D3 fix verification"). The owner accepted this evidence and closed D3 on 2026-12-25; **two boots are not a rate**, no reliability over many boots is claimed, and further boots are still worth collecting during normal use.

## Recording the result

Fill the M8 table in [ACCEPTANCE](ACCEPTANCE.md) with date, commit, APK SHA-256, tablet model and Android version, kernel, cable and port, and Pass/Fail/Not run per row with log excerpts (omit serial numbers). Do not mark the V1 display milestone complete until the rows you rely on have dated evidence. **Not closed by this runbook (PR 17 closed part of it, see ACCEPTANCE "PR 17"):** sustained charging at higher brightness, tablet lifecycle over a week or month, cable length (blocked by hardware), D3 and the sleeping-tablet host start, and **physical legibility**: check the 1024 x 600 layout with long file names and several simultaneous warnings, at stage distance and light, and record it.
