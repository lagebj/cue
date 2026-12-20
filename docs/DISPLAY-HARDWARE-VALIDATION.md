# Wired display: hardware validation and deployment runbook (operator-executed)

**Status: NOT RUN.** Nothing in this runbook has been executed by an agent, and nothing in the repository's automated tests is evidence about the physical USB path. Cue's agents never SSH to, deploy to, restart or modify the appliance; **you run every step on the OptiPlex yourself**, with the owner's approval, never during a performance. Design: [DISPLAY](DISPLAY.md), decision: [ADR 0030](adr/0030-wired-android-accessory-status-display.md), results table: [ACCEPTANCE](ACCEPTANCE.md) section M8. Backup and rollback of the core appliance: [RELEASE-AND-RECOVERY](RELEASE-AND-RECOVERY.md).

Two machines appear below. **DEV** is the development machine or devcontainer where the APK is built and where `adb` talks to the tablet. **OPTI** is the appliance. The candidate display is an ASUS ZenPad P01Z (Android 5.0.2); any API 21+ device with USB accessory support follows the same steps. Use a **low monitor level** while testing playback.

What you are proving, in order: (a) the app installs and starts; (b) the host can negotiate AOA with *this* device and the app receives controlled fixtures; (c) the real Cue status is shown correctly; (d) disconnects and reconnects recover and Cue never notices; (e) it all works with ADB off; (f) the integration can be removed again and the appliance is back to its baseline.

## 1. Record the installed baseline (OPTI)

```sh
cd <checkout>; git rev-parse HEAD; git status --short           # the revision that is installed now (and that it was clean)
cat /opt/cue/VERSION
systemctl is-enabled cue.service; systemctl is-active cue.service
PYTHONPATH=/opt/cue python3 -m cue --config /etc/cue/config.yaml --diagnose
dpkg-query -W python3 python3-yaml python3-evdev mpv ffmpeg alsa-utils udisks2 polkitd python3-usb libusb-1.0-0 2>&1
uname -r; lsusb; lsusb -t
ls -l /etc/udev/rules.d/ /etc/systemd/system/cue*.service /etc/cue/
```

Write the output down (outside Git). `python3-usb` is expected to be "not installed" now.

## 2. Preserve the working deployment (OPTI)

Follow RELEASE-AND-RECOVERY section 3. At minimum, outside the repository:

```sh
sudo tar -C / -czpf ~/cue-backup-$(cat /opt/cue/VERSION)-$(date +%F).tgz etc/cue opt/cue \
  etc/systemd/system/cue.service etc/polkit-1/rules.d/50-cue-udisks.rules \
  etc/systemd/logind.conf.d/50-cue.conf etc/systemd/sleep.conf.d/50-cue.conf etc/udev/rules.d/70-cue-controller.rules
tar -tzf ~/cue-backup-*.tgz | head -30            # the listing must show every path; compare one file with diff
ls -l /etc/udev/rules.d > ~/udev-rules-before.txt
```

Do not continue without a verified backup. Note which revision `/opt/cue` came from, because section 5 installs the new code into `/opt/cue` and section 12 can put the old one back.

## 3. Build the APK (DEV)

```sh
git checkout <reviewed commit> && git status --short        # clean
android/build.sh toolchain                                   # downloads two pinned files, checks SHA-256 (needs the Debian packages in android/README.md)
android/build.sh test                                        # expect: N passed, 0 failed
android/build.sh reproduce                                   # expect: reproducible: identical
android/build.sh apk                                         # android/build/cue-display.apk; note its SHA-256
aapt dump badging android/build/cue-display.apk | grep -E "sdkVersion|permission|usb"   # sdkVersion:'21', no uses-permission, usb.accessory
```

Expected: no `uses-permission` line at all. Record the APK SHA-256 and that the signing key is the local untracked development key.

## 4. Install the APK with ADB (DEV, tablet attached to DEV)

1. On the tablet enable Developer options, then USB debugging; connect it to DEV and accept the RSA prompt.
2. ```sh
   adb devices                                    # one device, state "device"
   adb install -r android/build/cue-display.apk   # Success   (a different signing key needs: adb uninstall local.cue.display first)
   adb shell pm list packages local.cue.display   # package:local.cue.display
   adb shell dumpsys package local.cue.display | grep -i "permission" ; echo $?   # no INTERNET or other granted permission
   adb shell am start -n local.cue.display/.MainActivity
   ```
3. Expected on the tablet: landscape, black screen with a header reading **WAITING FOR CUE** and "NO USB LINK TO CUE". Nothing else is shown, no READY.
4. Do not leave the tablet attached to DEV for the next sections; ADB is only for installation. (Keep it for troubleshooting.)

## 5. Install the adapter, disabled (OPTI)

This is the only step that changes the appliance. It **does not** restart or reconfigure Cue and does not enable anything.

```sh
cd <checkout>; git fetch && git checkout <reviewed commit>
sudo deployment/install.sh                       # the existing installer: copies cue/ (now including cue/display/) to /opt/cue; no restart
sudo cp examples/display.yaml /etc/cue/display.yaml
```

Plug the tablet's USB cable into the OptiPlex (a port you will keep using; note which). Find its ids and port:

```sh
lsusb; lsusb -t                                    # the tablet's vendor:product and its bus-port (e.g. 1-4.2)
```

Edit `/etc/cue/display.yaml`: set quoted `vendor_id` / `product_id`, and **`usb_port`** (recommended: it allows re-adoption after an adapter-only restart). Add `serial` only if two devices share the ids. Then:

```sh
sudo deployment/display/install-display.sh
ls -l /etc/udev/rules.d/71-cue-display.rules /etc/systemd/system/cue-display.service
cat /etc/udev/rules.d/71-cue-display.rules        # three group-only rules (display, 18d1:2d00, 18d1:2d01), no MODE 0666
systemctl is-enabled cue-display.service          # disabled
sudo -u cue-display env PYTHONPATH=/opt/cue python3 -m cue.display --config /etc/cue/display.yaml --list
```

Expected `--list`: the tablet under "normal mode ... SELECTED", no other device selected, no `AMBIGUOUS`. `ls -l /dev/bus/usb/<bus>/<dev>` for the tablet shows group `cue-display`, mode `0660`; for the keyboard, the foot controller and the audio interface it must be unchanged (compare with a listing taken before). If `--list` fails with a permission error, replug the tablet (the rule is applied on the next add event) and check section 14.

## 6. Negotiate AOA and replay controlled fixtures (OPTI)

This phase needs no running Cue output: the fixtures stand in for the publisher and are written to a scratch file, never to `/run/cue`. Use two terminals.

Terminal 1, replay (from the checkout; fixtures live in `tests/fixtures/status`):

```sh
umask 022; PYTHONPATH=. python3 -m cue.display.replay --out /var/tmp/cue-display-fixture.json --hold 6 --loop \
  state_ready state_playing state_stopping state_complete state_error audio_missing audio_ambiguous audio_indeterminate \
  controller_missing failed_import_retained import_in_progress @silent:5 @garbage:4 @remove:4 shutdown @newinstance startup
```

Terminal 2, the adapter as its own account against that file:

```sh
sudo -u cue-display env PYTHONPATH=/opt/cue python3 -m cue.display --config /etc/cue/display.yaml --status-file /var/tmp/cue-display-fixture.json
```

Expected, in order:

| Observation | Where |
|---|---|
| `display_aoa_started protocol=2 port=...`, then `display_connected` within about 10 s | Terminal 2 |
| The tablet shows an Android dialog about the USB accessory for "Cue Display". Tick **Use by default for this USB accessory** and press OK (once) | Tablet |
| `lsusb` now shows `18d1:2d00` (or `2d01`) at the same port | OPTI |
| The app comes to the foreground and shows the fixtures in turn, six seconds each: **READY** (armed cue, next cue, `GO: ACCEPTED`), **PLAYING** with a progress bar and elapsed/left time, **STOPPING**, **SET COMPLETE** with "END OF SET", **ERROR**, then audio **MISSING**, **AMBIGUOUS**, **UNKNOWN** with the words FAIL/CHECK on the tiles, a controller CHECK, an import "old setlist kept", importing with a percentage | Tablet |
| During `@silent` (5 s): within about 2 s the header turns grey **CONNECTION LOST**, the last state is dimmed and labelled "LAST KNOWN STATE - NOT CURRENT", the tiles say "-" and there is no GO line | Tablet |
| During `@garbage`: **INVALID STATUS**, no old state; during `@remove`: connection lost (file disappeared) | Tablet |
| `shutdown`: **CUE SHUTTING DOWN**, never READY; `@newinstance` then `startup`: **STARTING UP** (not ready) and then recovery to the next fixtures | Tablet |

Stop both terminals with Ctrl-C. If AOA does not come up, go to section 14 before proceeding. Record exactly what you saw; a screenshot (`adb exec-out screencap -p` when attached to DEV) or photograph is useful.

## 7. Connect to the real Cue status (OPTI)

Cue is running as usual (idle, setlist loaded, controller connected).

```sh
sudo systemctl start cue-display.service           # deliberate; still not enabled
systemctl status cue-display.service --no-pager; journalctl -u cue-display -b --no-pager | tail
PYTHONPATH=/opt/cue python3 -m cue.status_view --once           # what the host itself concludes
```

Expected: the service is `active (running)`, the log shows `display_connected` (and `display_aoa_started` only if the tablet was in normal mode; an already-attached tablet is re-adopted through `usb_port`), the tablet shows the same headline as `status_view` (`READY` or `READY: CHECK WARNINGS` with the same listed warnings). Cue's own journal (`journalctl -u cue`) shows no new entries because of the display.

## 8. Cue navigation and playback state (OPTI, keyboard or pedal controller)

Using the keys your controller mapping defines (the M7A runs used a spare keyboard; check `/etc/cue/config.yaml`), at a low monitor level:

| Action | Expected on the tablet (within about half a second) |
|---|---|
| NEXT, NEXT, PREVIOUS | The armed cue and the "n / total" position change; NEXT shows the following cue; still READY |
| GO | STARTING then **PLAYING**; the progress bar fills, elapsed and left times count; "GO: REFUSED" while playing |
| STOP during playing | STOPPING then READY on the **same** cue (no "paused") |
| GO and let it finish | The next cue is armed (READY) after natural completion; after the last cue **SET COMPLETE** and "LAST PLAYED" |
| RESET (or PREVIOUS from complete) | READY with the first (or previous) cue |
| Unplug the controller; replug | Controller tile CHECK, headline READY: CHECK WARNINGS, then OK again; nothing plays |
| Unplug the audio interface while idle | NOT READY, audio FAIL ("MISSING"); replug returns READY; nothing plays |

The tablet is a viewer: there is no control on its screen and nothing it does reaches Cue.

## 9. Disconnect and reconnect during normal operation (OPTI)

| Action | Expected |
|---|---|
| Unplug the tablet's USB cable while idle | Within about a second `display_disconnected` in the adapter log, then `display_absent`; the tablet immediately shows "NO USB LINK TO CUE ... NOT current" with the old state dimmed (it never keeps READY as current); Cue unaffected |
| Replug | The phone re-enumerates in normal mode; the adapter logs `display_aoa_started`, `display_connected`; within about 10 s (plus the possible permission dialog if "use by default" was not set) the tablet shows the live state again with a **new** advancing seq (footer) |
| Unplug and replug **during playback** | Playback is not interrupted, and no GO or STOP is sent by the replug; the tablet shows PLAYING with the current progress after reconnecting, never a stale position |
| Force-stop the app on the tablet (Settings, Apps) while connected | The adapter logs `display_disconnected kind=timeout` within about 1 s and retries with growing delays (never faster than 0.5 s, never slower than 5 s); relaunching the app (or replugging) restores the display |
| `sudo systemctl restart cue-display.service` | With `usb_port` set: `display_connected` without re-negotiation; without it: `display_accessory_uncorrelated` and a replug is needed |
| `sudo systemctl restart cue.service` (when idle) | The tablet shows CONNECTION LOST / STARTING UP, then the new instance; the adapter needs no restart |
| Reboot OPTI (cold) | The tablet returns to normal mode, then the adapter negotiates again once Cue's status file exists; the boot never starts audio |

## 10. Cue without a display (OPTI)

```sh
sudo systemctl stop cue-display.service; unplug the tablet
```

Play a cue with GO, STOP, NEXT: it works exactly as before; `systemctl is-active cue.service` is `active`; `journalctl -u cue` shows no display message. Then start the adapter with **no tablet attached** and watch `display_absent` appear once and then at most every 30 s; Cue unaffected. Optional: `sudo systemctl kill -s SIGKILL cue-display.service` while Cue plays; Cue unaffected, systemd restarts the adapter after 5 s.

## 11. Operation without ADB

1. On the tablet turn **USB debugging off** (Developer options), disconnect it from DEV, and reboot the tablet.
2. Plug it into OPTI with the adapter running. From DEV (with the tablet away) nothing is needed: `adb devices` is not part of the path.
3. Expected: the adapter negotiates; the app starts by itself through the accessory attach (first time: choose "Cue Display", tick **Always**) and shows the live state; `lsusb` on OPTI shows `18d1:2d00` (not `2d01`, which would mean adb is on). The display keeps working after replug and after a tablet reboot without touching it (the app may need the tablet unlocked: lock-screen behaviour is not part of this PR and must be recorded).

## 12. Stop and remove the experiment (OPTI, then DEV)

```sh
sudo systemctl stop cue-display.service
sudo deployment/display/remove-display.sh --purge      # removes unit, rule, /etc/cue/display.yaml, the cue-display account
sudo apt-get remove python3-usb                        # optional; only the adapter used it
systemctl status cue.service --no-pager                # still active, same PID as before
```

On DEV: reattach the tablet if you want the app removed: `adb uninstall local.cue.display`.

## 13. Return to the original appliance configuration (OPTI)

```sh
ls -l /etc/udev/rules.d > ~/udev-rules-after.txt; diff ~/udev-rules-before.txt ~/udev-rules-after.txt   # no difference
systemctl list-unit-files 'cue*'                       # only cue.service
sudo tar -C / --diff -zf ~/cue-backup-*.tgz etc/cue/config.yaml etc/systemd/system/cue.service       # config and unit unchanged
```

`/opt/cue` now holds the reviewed code, which includes the inert `cue/display/` package. To put the **previous** application revision back (RELEASE-AND-RECOVERY section 4, only when idle): `git checkout <recorded baseline>`, `sudo deployment/install.sh`, then `sudo systemctl restart cue.service`. Confirm the version with `cat /opt/cue/VERSION` and run `--diagnose` again. The core was never reconfigured by this work, so nothing in `/etc/cue/config.yaml` needs reverting.

## 14. Troubleshooting

| Symptom | Likely cause and action |
|---|---|
| `--list`: "no configured device in normal mode" | Wrong ids (compare with `lsusb`), the tablet already in accessory mode (then `lsusb` shows `18d1:2d0x`; replug), or a charge-only cable (no data lines: `lsusb` shows nothing new) |
| `AMBIGUOUS` | Two devices share the ids; set `display.serial` (read it with `lsusb -v -d vid:pid | grep iSerial`) or `usb_port`. The adapter sends nothing until resolved |
| `display_connect_failed kind=permission` | The udev rule did not apply: check `ls -l /dev/bus/usb/*/*` for the tablet (group `cue-display`, 0660), `udevadm trigger --subsystem-match=usb --action=change`, replug; confirm `/etc/udev/rules.d/71-cue-display.rules` lists the right ids |
| `display_connect_failed kind=protocol` ("does not support Android Open Accessory") | The device or its ROM does not offer AOA; the transport fails qualification for this device |
| `display_connect_failed kind=timeout` after `display_aoa_started` | The tablet did not re-enumerate at the same port within 8 s: try a direct port without a hub, a better cable, or unlock the tablet; check `lsusb -t` for `18d1:2d00` on another port (hub re-numbering) |
| `kind=busy` | Another process or a kernel driver holds the accessory interface; stop it (the adapter never detaches drivers) |
| Connected, but the app never appears | The accessory dialog is waiting on the (locked or dark) tablet screen; unlock and accept; or the APK is not installed (section 4); or the identity does not match (`Cue` / `Cue Display` / `1.0`: the app filters strictly) |
| The dialog appears on every replug | "Use by default" was not ticked; it cannot be made permanent without device-owner provisioning, which is deferred |
| `display_disconnected kind=timeout` repeating | The app is not reading (not running, or crashed): relaunch it |
| App shows INVALID STATUS or INCOMPATIBLE | The host is sending a NOTICE: read the detail in the adapter log and the dashboard: `python3 -m cue.status_view --once` |
| `cue-display.service` fails at start with a sandbox error | A directive of the unit is not supported by the installed systemd; run `systemd-analyze verify /etc/systemd/system/cue-display.service` and record the message in ACCEPTANCE (do not weaken the unit without recording why) |
| The tablet screen turns off | The app keeps the screen on only while it is in the foreground; check the foreground app and the tablet's power settings (kiosk/power management is deferred) |

## 15. Recording the result

Fill the M8 table in [ACCEPTANCE](ACCEPTANCE.md) with date, commit, APK SHA-256, tablet model and Android version, kernel, cable and port, and a Pass/Fail/Not run per row with log excerpts (omit serial numbers). Do not mark the V1 display milestone complete until every row you intend to rely on has dated evidence; sustained charging (I12), lifecycle and recovery of the tablet over days (I13), cable length, unattended start and legibility at distance are separate qualifications that this runbook does not close.
