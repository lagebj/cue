# M1 physical acceptance (owner-operated)

Software tests use null audio and cannot show that sound leaves the Dell. Run this yourself over SSH; Cue never deploys or connects automatically. Record results below; nothing here is claimed as passed.

## 1. Install runtime dependencies (Debian 13)

```sh
sudo apt update && sudo apt install -y git python3 python3-yaml mpv ffmpeg alsa-utils
```

## 2. Obtain the application

```sh
git clone https://github.com/lagebj/cue.git ~/cue && cd ~/cue
git checkout <branch-or-tag-under-test>
python3 -m unittest discover -s tests   # optional; real-mpv tests use null output
```

## 3–4. Identify and configure the audio device

```sh
aplay -l; aplay -L | grep -E '^(hw|plughw):'
cp examples/config.alsa.yaml ~/cue-config.yaml   # local file, do not commit
```

Edit `audio.device` to the exact name (for example `hw:CARD=<card>,DEV=0`; `plughw:` if the interface needs conversion) and `setlist.source_directory`. Mind the interface's levels and what is connected to its outputs: keep monitoring low before the first playback.

Record the mixer state before and after (`amixer -c <card> contents`). Cue never changes it. Use the interface's own output control (or the ALSA mixer for onboard audio) to set a safe level before the first playback; Cue plays at a fixed level (ADR 0003).

## 5. Prepare a local setlist

```sh
scripts/make-dev-setlist.sh ~/setlist 5      # three synthetic tones, or copy your own WAV/FLAC/MP3 files
```

## 6–15. Procedure

| # | Action | Expected | Result |
|---|---|---|---|
| 6 | `python3 -m cue --config ~/cue-config.yaml 2>>~/cue.log` | Prompt; `[READY] cue 1/N`; setlist loaded | |
| 7 | Wait 10 s, do not type | No sound; state stays READY | |
| 8 | `go` | Cue 1 starts; `[PLAYING]` | |
| 9 | Listen on the selected interface | Audible on that device only | |
| 10 | `stop`, then `status`, then `go` | Stops; same cue armed; replays from start | |
| 11 | Let a cue finish | `[READY]` with next cue armed; next does not start | |
| 12 | Play the last cue to the end | `[COMPLETE]`; `go`/`next` ignored; `reset` arms cue 1 | |
| 13 | Quit; set `audio.device` to a wrong name; start; `go` | `[ERROR]` with reason; no sound on any other device; `stop` re-arms | |
| 14 | `go` during a long cue, then `quit` (and separately Ctrl-C, and `kill -TERM`) | Sound stops; `pgrep mpv` empty; no `/run/user/*/cue-*` or `/tmp/cue-*` leftovers | |
| 15 | Disable networking (`sudo ip link set <iface> down` from the console, not SSH, or unplug) and repeat 8–12 | Identical behaviour | |

Also note: delay between `go` and audible sound (ADR 0001 consequence), and any ALSA messages in `~/cue.log`.

## Status

M1 physical acceptance: **partially complete.** Steps 6-14 are verified on the Dell (audible output confirmed by the owner); step 15 (offline) is not run. M2 acceptance (below) is **partially run** (agent-run, null audio, one exFAT stick; see section D).

Session 2026-12-15, commit `5ebc54b`, Dell OptiPlex (Debian 13, mpv 0.40.0), device `hw:CARD=PCH,DEV=0` (onboard analog, headphones), run over SSH by an agent with the owner listening. Mixer, changed only on the owner's instruction (Cue never touches it): `Headphone` 87 (0 dB) -> 40 -> 50 -> 60 -> **70 (-12.75 dB, final, kept by owner)**; `Master` 60 (-20.25 dB) unchanged. ALSA jack detection never reported the front-panel headphone plug (only the internal speaker showed as present), so sound reaching the headphones was confirmed by the owner's hearing, not by the jack state.

| # | Result | Evidence |
|---|---|---|
| 6-7 | Pass | Started, 3 cues loaded, READY cue 1, no playback for 5 s (logs) |
| 8-9 | Pass | GO -> PLAYING via ALSA; owner heard the tones on the headphones |
| 10 | Pass (logs); owner heard playback | STOP -> STOPPING -> READY, same cue; replay started |
| 11 | Pass | Natural end armed the next cue without starting it (cues 1, 2) |
| 12 | Pass | Cue 3 end -> COMPLETE; GO/NEXT ignored; RESET -> cue 1 |
| 13 | Pass | Wrong device: ERROR with ALSA reason, no other device used, GO ignored, STOP re-armed |
| 14 | Pass | QUIT and SIGTERM during playback: exit 0, no mpv or runtime files left |
| 15 | **Not run** | Networking not disabled (SSH link in use); owner to test from the console |

GO to confirmed start was 100-145 ms in four sessions (log timestamps), not measured audible latency. Not tested: USB audio interface, USB storage, HID controller, cold boot, systemd.

---

# M2 physical acceptance: USB import and bounded cache (owner-operated)

**Status: PARTIALLY RUN (2026-12-15, agent-run over SSH with the owner present; details in section D).** Apart from the steps recorded in section D, everything in M2 was tested only with simulated devices, fake mount runners, temporary directories and simulated power loss (fault injection). Real udev/udisks2/polkit behaviour, FAT32/exFAT mounts, hotplug, real audio from the cache and real power loss are unverified until you record results here. Cue never deploys, SSHes or mounts anything by itself in these steps; you run each command. Do not fill the system disk and do not pull power while a copy is running except as described in section C.

## A. Preparation (steps 1-4)

1. Install runtime dependencies: `sudo apt update && sudo apt install -y python3 python3-yaml mpv ffmpeg alsa-utils util-linux udisks2 policykit-1`
2. Create the application-owned cache directory and (for an unprivileged run) the polkit rule. For this trial you can run Cue as your normal login user, which on a console session may mount removable media without a rule; a headless SSH session usually needs the rule:
   ```sh
   sudo install -d -o "$USER" -m 700 /var/lib/cue/setlists
   sudo cp deployment/polkit/50-cue-udisks.rules.example /etc/polkit-1/rules.d/50-cue-udisks.rules   # edit subject.user to your account first
   ```
3. Verify real capacity: `df -h /var/lib/cue/setlists` and `lsblk -o NAME,SIZE,TRAN,FSTYPE,MOUNTPOINTS`. Expect about 128 GB on the SSD. Confirm that the SSD is not `TRAN=usb`.
4. `cp examples/config.alsa-usb.yaml ~/cue-config.yaml`; set `audio.device` (as in M1) and `cache.directory: /var/lib/cue/setlists`. The proposed limits (20 GiB / 8 GiB / 15 GiB free / retain_previous 1) are the file's defaults.

## B. Procedure (steps 5-24)

Prepare USB sticks (FAT32 and, separately, exFAT) with a few WAV files in the **root**, e.g. `01_Intro.wav`, `002_Transition.wav`, `0003_Atmosphere.wav`, `10_Outro.wav`. Use the console or a second terminal to watch `journalctl`-style output: run Cue with `2>>~/cue.log` and `tail -f ~/cue.log`.

| # | Action | Expected | Result |
|---|---|---|---|
| 5 | Prepare the stick(s) as above | | |
| 6 | `python3 -m cue --config ~/cue-config.yaml 2>>~/cue.log`, no stick | `EMPTY: no cached setlist`, `[EMPTY]`, cache line shows real capacity and free space; no sound | |
| 7 | Insert the stick | Within ~2 s `import: detected`, progress, `import: activated: N cues`; `[READY] cue 1/N`; no sound. Log: `source_detected`, `source_mounted` with `ro,nosuid,nodev,noexec`, `import_fingerprint`, `setlist_activated`, `source_unmounted` | |
| 8 | Check read-only access: during an import run `findmnt -o TARGET,OPTIONS $(lsblk -no MOUNTPOINT /dev/<partition>)` (or watch right after `source_mounted`) | Options contain `ro`; after import the stick is unmounted by Cue | |
| 9 | `ls -la /var/lib/cue/setlists /var/lib/cue/setlists/generations/*/audio`; after removing the stick mount the stick read-only on a PC and check | Files copied with original names; stick content and timestamps unchanged, no files added to the stick | |
| 10 | `status`, then `next` x2 and `previous` | Order is 01, 002, 0003, 10 (numeric, padding-independent) | |
| 11 | `go` | Audible on the selected interface only | |
| 12 | During playback remove the stick (it is already unmounted by Cue; remove it physically), wait for the cue to end | Playback uninterrupted; no errors in log | |
| 13 | Unplug the network cable / disable Wi-Fi from the console and repeat 11 | Identical; startup and playback need no network | |
| 14 | Re-insert the same stick (and an identical copy on a different stick) | `import: unchanged: identical to the active setlist`; cue position unchanged; `du -sh /var/lib/cue/setlists` unchanged | |
| 15 | Import 4-6 different setlists (change a file, rename one, add one) one after another | Each activates (cue 1 armed); `ls generations` never shows more than 2 directories; `staging` empty; cache usage in `status` stays below the limit | |
| 16 | Prepare a stick containing a corrupt file (e.g. `head -c 2000 good.wav > 05_bad.wav`) and insert it | `import: failed:` naming `05_bad.wav`; active setlist, cue position and previous unchanged; `staging` empty; no sound | |
| 17 | Quit; set `cache.max_total_bytes: 100000000`, `max_setlist_bytes: 40000000`, `min_free_bytes: 0` (this simulates a tiny disk without filling the real one); start and insert a stick larger than 40 MB | `import: failed:` with a limit message; active setlist untouched. Restore the proposed limits afterwards | |
| 18 | With the same small limits import three distinct ~30 MB setlists in turn | Oldest data is evicted automatically (`cache_evict_previous` in the log); usage stays at or below 100 MB | |
| 19 | Start an import of a large (several hundred MB) setlist and pull the stick mid-copy | `import: cancelled: source removed`; staging removed; active setlist unchanged and playable | |
| 20 | Start playing a long cue, then insert a different valid stick | Playback continues; `import: waiting`; after the cue ends/stops the import completes and the new setlist activates automatically (M3 amendment; cue 1 armed, no sound); `activate` is not needed | |
| 21 | Insert two sticks at once | `import: ambiguous`; nothing imported; remove one and the other imports | |
| 22 | Try a stick formatted ext4 and one with a vfat label change only | ext4: logged `source_ineligible`, nothing imported; label change: `unchanged` | |
| 23 | Quit and restart with no stick | Last setlist armed from cache (`Cached setlist ... loaded`), no sound, `recovery:` lines only if something was repaired | |
| 24 | Reboot the appliance (`sudo reboot`, operator action), no network, no stick; log in and start Cue | Same as 23; `go` plays from cache | |

Record the actual commands, versions (`udisksctl --version`, `lsblk --version`, kernel) and any deviation. Note NTFS, if you try it (`usb.filesystems: [vfat, exfat, ntfs]`), separately; it is not part of acceptance.

## C. Safe power-loss testing

Real power loss is the only way to verify the fsync/rename guarantees, and it can in principle corrupt a filesystem. Do it only on a unit you can reinstall, with the Dell's ext4 journal enabled (default) and no unrelated important data:

1. Use small limits as in step 17 and small (~30 MB) setlists so a copy takes seconds.
2. Start an import and cut power with the power switch when the status shows `copying`, once; and once right after `import: activated`. Do not do this while fsck is pending or if the disk shows errors.
3. After boot run `sudo journalctl -b -k | grep -i -E 'ext4|error'` and start Cue. Expected: the old setlist (copy interrupted) or the new one (after activation) is armed, `recovery:` lines list removed staging/orphans, `ls generations` has at most 2 entries, nothing plays.
4. Never pull power during step 17/18 style tests with the production limits or large data.

## D. Result template

Date, commit, kernel, `udisksctl --version`, stick models/filesystems, per-step Pass/Fail/Not run with evidence (log lines, `ls`/`df` output). Until every step is recorded, M2 acceptance is **incomplete**.

### Session 2026-12-15 (agent-run over SSH, owner inserting and removing the stick)

Dell OptiPlex, Debian 13, kernel 7.3.4+deb13-amd64, 119 GB SSD (about 102 GB free), snapshot of commit `a6e1f8d` copied to a separate directory (the existing M1 deployment and the `cue` service were not touched). Stick: one USB stick, exFAT, about 58.6 GiB, 10 WAV files at the root (about 91 MiB). **Audio backend was `null_sink`: nothing was played, so no audible result is claimed.** `udisksctl` rejects `--version`; the udisks2 version was not recorded. Cue ran as the login user, not a `cue` service account. To allow the mount over SSH (no local seat) the owner installed a temporary polkit rule for that user, limited to the two `udisks2` filesystem-mount actions; it is not part of the repository and should be removed after testing.

| Step | Result | Evidence and limits |
|---|---|---|
| Unit tests on the device | Pass | `python3 -m unittest discover -s tests`: 199 tests OK in 16.9 s (real ffmpeg/mpv, null audio) |
| Real `lsblk` discovery, no stick | Pass | No eligible source; system disk and optical drive not offered |
| Mount without polkit rule | Pass (negative) | `NotAuthorizedCanObtain`; `import: failed: source not accessible`; nothing mounted or imported; app stayed responsive; no sound |
| 6 | Partial | `EMPTY: no cached setlist`; cache line showed real free space (101.8 GiB). Started with the stick already inserted, so the no-stick start is covered by step 23 |
| 7 | Partial | Stick present at startup was detected, mounted and imported: `source_mounted options="ro,nosuid,nodev,noexec"`, 10 cues activated in about 8 s, `[READY] cue 1/10`, no sound. **Hot insertion while running was not tested** |
| 8 | Partial | The mount options in the log are Cue's request; read-only was verified by Cue via `statvfs`. `findmnt` output was not captured; Cue unmounted its own mount (`source_unmounted ok=True`, no mountpoint afterwards) |
| 14 | Partial | Same stick present at startup after a restart: `import_duplicate_suppressed matches="active"`, `import: unchanged`, 1 generation, 0 staging, cue state not reset. Live reinsertion and an identical copy on another stick were not tested |
| 23 | Pass | Restart with the stick removed (no USB device in `lsblk`): `Cached setlist ... loaded (10 cues)`, `[READY] cue 1/10`, no sound, no errors; cache 91.5 MiB of 20 GiB |
| Simulated source on the real SSD | Pass | Import, restart from the cache with an empty source, unchanged detection; one generation, no leftovers |
| 5, 9-13, 15-22, 24 | **Not run** | Including real playback from the cache, removal during copy, mid-playback insertion, changed content and previous-generation retention, corrupt file, tiny budget, two sticks, ext4, FAT32, reboot and power loss. Section C was not performed |

Test data under `~/cue-m2-run` and `~/cue-m2` on the device is disposable. Stick file names and device identifiers are deliberately not recorded here.


---

# M3 physical acceptance: USB HID controller (owner-operated)

**Status: NOT RUN as written; partial keyboard-only evidence exists in the M4 table below (a SEMICO keyboard stood in for the pedal on the OptiPlex: F1-F5 mapped through `cue.service`, press-edge behaviour, hotplug without a stray command, ignored-while-playing, 2026-12-16 and 2026-12-18). No real pedal, no long cable, no bounce or held-button-at-connect test has been run.** M3 was tested only with simulated evdev devices, a pipe-backed fake of the evdev API and real mpv with null audio. Real device discovery, udev permissions, evdev grab, event codes, bounce, hotplug, long-cable behaviour and audible playback from the pedal are unverified until you record results below. Cue never SSHes, deploys or changes permissions by itself; run each command yourself. Read `docs/CONTROLLER.md` first.

## A. Preparation

1. `sudo apt update && sudo apt install -y python3 python3-yaml python3-evdev mpv ffmpeg alsa-utils evtest usbutils udisks2`
2. Connect the controller. Run `lsusb` and `python3 -m cue.hid_diag list`; record vendor/product ids, name, serial availability and every event node (unplug/replug to see which). Record `udevadm info` output for the node.
3. Find the codes: `sudo python3 -m cue.hid_diag watch /dev/input/eventN --grab`; press each pedal several times, also hold one for a few seconds. Record names/codes, whether holding produces repeats, whether a press ever shows bounce (two presses for one push). If there are no `KEY_*`/`BTN_*` events, stop and report.
4. Install the narrow udev rule and `cue-input` group (docs/CONTROLLER.md section 3); verify only that node is `root:cue-input 0660`.
5. Copy `examples/config.alsa-usb.yaml` (or an M1 config), set audio and cache as in M1/M2, append the `controller` section with your ids and observed mappings.

## B. Procedure

| # | Action | Expected | Result |
|---|---|---|---|
| 1 | Start as a normal user without sudo: `python3 -m cue --config ~/cue-config.yaml 2>>~/cue.log` with the controller already connected | `controller: ready` in output/`STATUS`; log `controller_ready`; no sound; `id` shows no root | |
| 2 | Quit, unplug, start Cue, then plug in the controller | `searching`, then `ready` within ~1-2 s; no sound | |
| 3 | Hold a pedal while starting Cue, then release it | No command at start; log shows no `controller_command`; next press commands once | |
| 4 | Load a valid setlist (USB or directory) | Armed cue 1, no sound | |
| 5 | Press GO | Audible playback of cue 1 | |
| 6 | Press GO repeatedly and hold it during playback | Playback unaffected; `command_ignored` entries only; no restart | |
| 7 | Press STOP; GO again | Stops; same cue 1 re-armed; replays | |
| 8 | Stop, then NEXT, NEXT, PREVIOUS; try NEXT/PREVIOUS during playback | Moves one position per press while idle; ignored while playing | |
| 9 | Hold NEXT for 5 s | One move only | |
| 10 | Press the pedals rapidly (normal and as fast as you can) | Every deliberate press counts once; note any bounce-doubled presses (would justify a debounce) | |
| 11 | Start a long cue, unplug the controller | Audio continues uninterrupted; `controller: disconnected`; terminal still works | |
| 12 | Replug the controller (try a different USB port too) while the cue plays and again while idle | `ready` again, new event path possible; no command at reconnect; cue state unchanged | |
| 13 | Hold a pedal while replugging | No command until released and pressed again | |
| 14 | After reconnect, press each pedal | Normal operation | |
| 15 | Let a cue end naturally while the controller is disconnected, then reconnect | Next cue armed, not playing; no command at reconnect | |
| 16 | Plug in an ordinary keyboard as well; type and press the mapped key names on it | Cue ignores it (not opened); typing works on the console; no `controller_*` log for it | |
| 17 | Repeat 16 with `exclusive: true`: press pedals while at a console login prompt | No characters appear on the console from the pedal | |
| 18 | Start a second Cue instance with the same config | Second reports `grab_failed`; only the first obeys the pedal | |
| 19 | With two identical-id devices if available, or by copying the rule for a second pedal | `ambiguous`, no input accepted until `name`/`serial` is set | |
| 20 | Remove yourself from `cue-input` (or temporarily use a wrong id in the rule), replug | `permission_denied` visible in STATUS/log; keyboard terminal works; restoring fixes it after replug | |
| 21 | Insert and remove the USB setlist stick while using the pedal; insert a different stick during playback | Pedal keeps working; import never plays; the import waits for playback, then the new setlist activates by itself when the cue ends or is stopped (cue 1 armed, silent); no `ACTIVATE` needed | |
| 21a | Press GO and insert a different stick within about a second of each other (repeat several times) | Either the cue plays and the new setlist activates after it, or the setlist activates first and GO plays its cue 1; never a mix, never an interruption; record which happened | |
| 22 | Disable networking (console) and repeat 5-8 | Identical | |
| 23 | Quit with QUIT, then SIGTERM, then Ctrl-C, controller connected | Clean exit within ~1 s; `controller_released`, `controller_stopped`; afterwards the pedal types into the console again | |
| 25 | Rehearsal without a terminal: GO, STOP, GO (same cue again); NEXT, NEXT, PREVIOUS; PREVIOUS at cue 1; NEXT at the last cue; repeat a three-cue sequence by PREVIOUS twice then GO | Each step as specified; no wrap; navigation never plays and is ignored during playback | |
| 26 | Let the last cue finish (COMPLETE), press GO, NEXT, STOP, then PREVIOUS, then GO | First three ignored; PREVIOUS arms the final cue; GO replays it | |
| 27 | RESET: tap-and-hold the PREVIOUS button (or the dedicated RESET button) from the middle of the set and from COMPLETE; do it while a cue plays | Hold ~1.5 s arms cue 1 once, silent; releasing causes no PREVIOUS; during playback nothing happens | |
| 28 | Short taps of the gesture button (normal and slow ~1 s) and holds just under/over the threshold; hold for 10 s | Taps give one PREVIOUS each on release; under-threshold holds give PREVIOUS, over give RESET once; 10 s hold gives RESET only once. Record whether 1.5 s feels right (`long_press_seconds`) | |
| 29 | Hold the gesture button while unplugging, then replug while still holding it, then release | No PREVIOUS or RESET at any point | |
| 24 | `ls /proc/$(pgrep -f "cue --config")/fd | wc -l` before/after 20 unplug/replug cycles | No growth | |

## C. Spare-keyboard substitute and later tests

If the pedal is unavailable use a dedicated spare keyboard (docs/CONTROLLER.md section 7); record results as "spare keyboard", not as pedal acceptance. Later, repeat 5-15 with the intended extended USB cable and record dropouts or reconnects.

## D. Result template

Date, commit, kernel, `lsusb`/`hid_diag list` output (omit serials in committed notes), per-step Pass/Fail/Not run with log excerpts. M3 operational acceptance stays **pending** until every step is recorded with the real controller.

---

# M4 physical acceptance: headless appliance (rehearsal prototype)

**Status: see the results table below; anything NOT RUN is unverified.** Automated tests use simulated ALSA, evdev and mpv and are not hardware evidence. Never claim a step from simulation.

| # | Step | Result | Evidence |
|---|---|---|---|
| 1 | `install.sh` completes; service runs as `cue`; enabled | PASS 2026-12-16 | Deployed commit `2e3cd08`; unit enabled and active, user `cue`, groups `audio` `cue-input`, 0 restarts. Rechecked 2026-12-18: deployed files identical to `2e3cd08`. |
| 2 | Service stays running with no peripherals | PASS 2026-12-18 | Booted with no USB audio: `audio_status state="unavailable"`, `controller_searching`, service stayed active. |
| 3 | Audient iD4 detected and selected automatically (`audio_status` in journal, no iD4 in config) | PASS 2026-12-16, 2026-12-18 | `audio_status state="ready" device="alsa/plughw:CARD=iD4,DEV=0"`, no interface in config. |
| 4 | Audible stereo playback through the iD4 | PASS 2026-12-16, 2026-12-18 (operator heard it) | 2026-12-18 with service stopped, low monitor level: `aplay` to `plughw` (both tones heard, L lower), mpv with Cue's arguments (left-only then right-only heard; the first combined tone was heard as one tone, cause not established), mpv as user `cue` (left then right heard). Service path: F1 started cue 1 and F2 stopped it, journal clean. Raw `hw:` is 4 ch S32_LE 44.1-96 kHz only; Cue relies on `plughw`. |
| 5 | iD4 unplug while idle / playing, replug: recovery, no playback | PARTIAL 2026-12-16 | Unplug while playing: `audio_interface_lost`, error, cue retained; replug restored `ready`, nothing played. Idle unplug NOT RUN. |
| 6 | A different USB interface selected automatically and audible | NOT RUN | UMC1820 was planned for rehearsal and has not been tested. Not claimed compatible. |
| 7 | Keyboard F1-F5, held key, hotplug, no stray command | PARTIAL 2026-12-16 | F1-F5 and ignore-while-playing worked; keyboard unplug/replug gave no stray command. Held key at connect NOT RUN. Needed `controller.device.interface` for the composite keyboard. |
| 8 | USB stick import, silent; removal after import | PASS 2026-12-16 | Mounted read-only without a login session, 10 cues imported silently; duplicate suppressed on later restarts (2026-12-18). Removal after import NOT RUN. |
| 9 | Natural completion, COMPLETE, PREVIOUS/RESET | PARTIAL 2026-12-16 | Natural completion armed the next cue without playing it. COMPLETE, PREVIOUS and RESET from COMPLETE NOT RUN. |
| 10 | Service restart restores cache silently | PASS 2026-12-16, 2026-12-18 | `setlist_activated` from cache, no playback. |
| 11 | Cold boot offline, keyboard only, time to ready | PARTIAL 2026-12-19 | 2026-12-16 rehearsal: the boot never reached Cue (no boot in journal or wtmp); the BIOS had reverted to Legacy boot on a UEFI-only disk (GPT, no BIOS-boot partition), suspected dead CMOS battery. Battery replaced and BIOS set to UEFI. 2026-12-19: shut down, AC pulled for over a minute, power button, no monitor: booted in UEFI to Cue unattended, `audio_status ready` (iD4), `controller_ready`, cached setlist restored, nothing played; clock correct; `systemd-analyze` 25.7 s to userspace (firmware 13.4, loader 8.3, kernel 1.5, userspace 2.5), Cue logged startup about 2 s into the boot. F1 then F2 played and stopped cue 1 (operator heard it). Not fully offline: the Wi-Fi adapter was attached during the boot. A strict no-network run, BIOS prompts without a monitor, and repeat cold boots are NOT RUN. |
| 12 | Short power press shuts down gracefully | PASS 2026-12-16 (operator-reported) | Journal for the shutdown not reviewed. |

**Accepted risk (operator decision, 2026-12-19).** The operator chose to proceed without running: a strict no-network cold boot, an idle iD4 unplug, COMPLETE with PREVIOUS/RESET, a held key at connect, BIOS prompts without a monitor, a second USB interface (UMC1820) and the removal-after-import check. These are NOT verified and the rows above stay PARTIAL or NOT RUN; they are accepted risks, not passes. Software update (PR #6, merged after this decision): a second USB audio device plugged in during a cue no longer aborts a cue running on its own, still-present interface (`tests/test_audio.py`; GO is then rejected as ambiguous until one interface remains). That fix is verified only with simulated ALSA and real mpv null output; the physical second-interface row above remains NOT RUN, so the accepted risk is reduced in software, not closed by hardware evidence.

**Limitations.** The UMC1820 and a second USB interface are untested. Audibility is operator-confirmed; software cannot prove analog output. `audio_status ready` means discovery only (USB card with a playback PCM), not that the device opens or sounds.


---

# M5 physical acceptance: operational status (operator-executed)

**Status: PARTIAL (see M7A below; rows 1-17 are individually marked there).** The original text follows unchanged. M5 was verified only in the development container with simulated devices, a fake player, real mpv with null output and the real headless process writing to a temporary directory. None of that is evidence about the appliance's systemd runtime directory, real USB behaviour or a physical display. Cue never SSHes, deploys, restarts or plays by itself; run every command yourself, and do not do the upgrade during a performance. Restarting the service never starts playback, but it stops a cue that is playing.

## Deploy or upgrade (operator)

1. On the OptiPlex, in a checkout of the reviewed commit: `git fetch && git checkout <commit>` then `sudo deployment/install.sh`. It replaces `/opt/cue` and the unit, keeps `/etc/cue/config.yaml` and `/var/lib/cue`, and does not restart anything. No configuration change is needed: without a `status` section Cue publishes to `$XDG_RUNTIME_DIR/status.json`, which the unit sets to `/run/cue`.
2. When idle (no cue playing): `sudo systemctl restart cue.service` (the new unit's `RuntimeDirectoryMode=0755` applies only after a restart; `daemon-reload` was done by the installer).
3. Inspect: `ls -ld /run/cue; ls -l /run/cue/status.json; findmnt -T /run/cue` (expect `drwxr-xr-x cue cue`, a `-rw-r--r--` file, FSTYPE `tmpfs`); `journalctl -u cue.service -b | grep -i status_` (expect no `status_publication_failed`); `PYTHONPATH=/opt/cue python3 -m cue.status_view --once; echo $?` (expect 0); live: `PYTHONPATH=/opt/cue python3 -m cue.status_view`.

## Rollback (operator)

`git checkout <previous commit>`, `sudo deployment/install.sh`, then `sudo systemctl restart cue.service` when idle. Nothing in `/etc/cue/config.yaml` needs to change **unless you added a `status:` section**: older versions reject that unknown key and the service would not start, so remove the section first. `/run/cue` is volatile and recreated by systemd; a 0755 runtime directory is harmless to the old version. The old unit file restores mode 0700.

## Steps

| # | Step | Expected | Result |
|---|---|---|---|
| 1 | Install and restart as above; run the inspection commands | Directory and file as listed; `--once` exit 0; heartbeat `seq` increases about four times a second (`watch -n0.5 "grep -o 'seq.:[0-9]*' /run/cue/status.json"`) | |
| 2 | Boot or restart with no USB interface and no controller | `NOT READY` with the missing audio interface blocking, controller warning if configured; the service stays active | |
| 3 | Connect the interface and keyboard | READY; audio and controller lines change within about a second; nothing plays | |
| 4 | Press F1 (low monitor level), watch the dashboard over SSH | STARTING, PLAYING with progress and remaining time, then READY on the next cue; F2 during a cue gives STOPPING then READY on the same cue (never "paused") | |
| 5 | Play to the last cue | `SET COMPLETE`; the final cue is not shown as armed; F5 or F3 re-arm | |
| 6 | Insert a deliberately invalid stick (a corrupt audio file) while a valid setlist is cached, then remove it | `last import: FAILED - previous setlist STILL ACTIVE` with the reason stays after removal; the old setlist still plays | |
| 7 | Insert a valid stick (new, then an identical one) | `activated` or `unchanged` clears the warning | |
| 8 | Restart the service | New instance id; `confirmed by import this session: no`; no failed import is remembered; nothing plays | |
| 9 | Unplug the interface during idle; plug a *second* interface while a cue plays | Idle: NOT READY (audio missing). Second device mid-cue: playback continues, the dashboard shows ambiguous audio, GO is refused until one remains (PR #6 behaviour; also covers the second-interface row of M4) | |
| 10 | `sudo systemctl stop cue.service` then `ls /run/cue` | Directory gone; a dashboard left running shows waiting or connection lost, never READY | |
| 11 | `sudo kill -9 $(systemctl show -p MainPID --value cue.service)` (the service restarts itself) | Dashboard shows CONNECTION LOST within about 2 s, then a new instance | |
| 12 | Leave the dashboard open for a rehearsal hour; `df /run` and `ls -l /run/cue` before and after | No growth; one `status.json` (plus a momentary `.tmp`); no new file under `/var/lib/cue` caused by status | |
| 13 | Run two dashboards and kill one | The other and Cue are unaffected | |
| 14 | `journalctl -u cue.service -b \| grep -i 'status_publication_disabled\|volatility'` | No output (the destination is confirmed tmpfs). Optional: a scratch config with `status.file` on `/var/tmp` and no override logs `status_publication_disabled`, writes nothing there, and Cue plays and stops normally | |
| 15 | Unplug the keyboard, then reconnect it; watch the dashboard | `disconnected`, then `connected` (briefly, not available) then `ready`; a `ready` controller is the only one shown as available | |
| 16 | Provoke a controller permission error (remove the udev rule on a scratch boot) and a rejected stick | The dashboard shows a fixed summary, never `/dev/input/...` or a staging path; the same detail is in `journalctl` | |
| 17 | `sudo systemctl stop cue.service` while a cue plays and a status reader is open (optional: `sudo chmod` is not needed) | The service stops within its normal time; playback ends; the reader shows shutting down, then waiting/lost | |

Record date, commit, kernel and per-step Pass/Fail/Not run with log excerpts (omit serials). M5 operational acceptance stays **pending** until every step is recorded. The automated suite covers the publisher stalling at startup, in operation and at shutdown with deterministic fakes; it is not evidence about a real stalled or full runtime filesystem. A passing M5 says nothing about a USB display, which has no hardware and no transport yet.

---

# M7A appliance qualification (operator-assisted, revision a37908f)

**Status: PARTIAL.** Everything below was executed on the real OptiPlex 9020 USFF with the Audient iD4, a spare USB keyboard as the controller, and disposable test content. The operator ran or approved every step that touches the appliance (deployment, restart, cold boots, USB sticks, key presses, listening); the agent read the journal and the status file over SSH. On 2026-12-19 the operator **chose to stop qualification here and accept the risk of the tests marked OPERATOR-ACCEPTED RISK**; these are not passes. A simulated test is never a physical PASS, and no earlier PARTIAL or NOT RUN row above was upgraded: where a row is repeated, its new result applies to revision `a37908f` only.

## Test environment

| Item | Value |
|---|---|
| Revision under test | `a37908f` (main after PR #9); previous deployed revision `7222b1d` (before M5) |
| OS / kernel | Debian 13 (trixie), 7.3.4+deb13-amd64, UEFI boot |
| Runtime dependencies | python3 3.13.5, python3-yaml 6.0.2, python3-evdev 1.9.1, mpv 0.40.0, ffmpeg 7.1.6, alsa-utils 1.2.14, udisks2 2.10.1, polkitd 126 (all unchanged by the upgrade) |
| Hardware | Dell OptiPlex 9020 USFF, 128 GB SATA SSD, Audient iD4 (USB), spare USB keyboard (HID controller), SanDisk Cruzer Blade 29.8 GB FAT32 (disposable test stick, installer files untouched), exFAT rehearsal stick, USB Wi-Fi adapter (maintenance only), one DisplayPort monitor connected during the cold boots |
| Date | 2026-12-19 |
| Software gate | `/usr/bin/python3 -m unittest discover -s tests -v`: 565 tests OK, none skipped (dev container; simulated devices, real mpv with null output) |

Local serial numbers, USB ids, network names and addresses are deliberately omitted.

## Deployment, configuration and rollback

| Scenario | Expected | Observed | Status |
|---|---|---|---|
| Upgrade `7222b1d` to `a37908f` with `deployment/install.sh` (operator-run, idle, restart afterwards) | Application replaced; config, cache and service enablement preserved; no playback | Installer exited 0 (apt no-ops, controller permission installed, "installed a37908f"); `/etc/cue/config.yaml` byte-identical to the pre-upgrade backup; cache generation `5eff45c7d2fd` unchanged across the restart; service enabled and active, `User=cue`, 0 restarts; clean shutdown and start in the journal; nothing played | **PASS** |
| `--diagnose` after upgrade | Read-only summary | `cue a37908f`, audio and controller found, cache seq 1, 101.5 GiB free | **PASS** |
| Pre-upgrade backup (config, udev/polkit/unit/logind files, previous `/opt/cue`) | All items saved | Config and previous application saved; two items were missed through errors in the *runbook commands* (sleep drop-in name collision, unprivileged redirect). Neither is needed for rollback because both files come from the repository | PARTIAL |
| Managed udev rule installed on real udev | Rule for the configured controller | Installed for the configured ids (installer message); controller readable by `cue`, 1 matching device | **PASS** (install path); disable, change-identity and failed-reload paths are SIMULATED only (see PR #9 tests) |
| Repeat installation of the same revision | Idempotent | Not run on the appliance (simulated only) | **NOT RUN** (OPERATOR-ACCEPTED RISK) |
| Real rollback to `7222b1d` | Previous revision restored, config and cache intact | Not exercised. The procedure (check out the previous commit, `deployment/install.sh`, restart; no `status:` section exists in the appliance config, so the older revision accepts it) is documented but unproven. The installer keeps no copy of the previous version; a copy of the old `/opt/cue` exists under `/root` | **NOT RUN** (OPERATOR-ACCEPTED RISK) |
| Installer places no development credentials on the appliance | None copied | Installer copies only `cue/`, one document and `VERSION` (code inspection); not inspected on the appliance | **NOT RUN** (code inspection only) |

## M5 operational status (rows refer to the M5 table above)

| Row | Observed on `a37908f` | Status |
|---|---|---|
| 1 Install, restart, inspect | `/run` is tmpfs; `/run/cue` is `drwxr-xr-x cue cue`, `status.json` is `-rw-r--r-- cue cue`; `--once` exit 0; heartbeat about 4 per second (seq 3155 after 791 s); 1.2 MB used in `/run` | **PASS** |
| 2 Start with no interface and no controller | Audio absence while idle seen in the journal and status; dashboard wording and controller absence not captured | PARTIAL |
| 3 Connect interface and keyboard | `ready` for both within about a second, nothing played (journal, status) | PARTIAL (dashboard not watched live) |
| 4 PLAYING with progress, STOP re-arms | starting, playing, ready transitions and STOP to the same cue confirmed from the status file and journal; the progress bar was not captured | PARTIAL |
| 5 SET COMPLETE | engine state `complete` confirmed; rendered text not captured | PARTIAL |
| 6 Invalid stick, failure retained | state `failed` persisted after the stick was removed and the previous 6-cue setlist stayed active; the rendered "FAILED - previous setlist STILL ACTIVE" text was not captured | PARTIAL |
| 7 Valid new, then identical stick | `activated` cleared the failure; identical reinsertion reported `unchanged` | **PASS** |
| 8 Restart | new instance id, cached setlist restored silently, no failed import remembered, nothing played | **PASS** |
| 9 Interface unplug idle / second interface mid-cue | idle unplug: unavailable then ready with nothing played (journal, status). Second interface mid-cue needs a second USB audio device | PARTIAL; second interface **BLOCKED BY HARDWARE** |
| 10 Stop service, runtime directory | the status file disappeared at a restart and a new instance appeared. A deliberate `systemctl stop` with a reader open was not run | PARTIAL |
| 11 `kill -9` | not run | **NOT RUN** (OPERATOR-ACCEPTED RISK) |
| 12 One rehearsal hour of status publication | not run. Observation only: one `status.json`, no growth in `/run`, zero `status_publication` or volatility events in the journal since the deploy | **NOT RUN** (OPERATOR-ACCEPTED RISK) |
| 13 Two dashboards, kill one | two simultaneous plain-mode readers followed the live status; they were terminated while idle with Cue unaffected (same process, 0 restarts). Not done during playback | PARTIAL |
| 14 Volatility check | no `status_publication_disabled` or volatility messages | **PASS** |
| 15 Keyboard unplug and reconnect | `controller_lost`, `released`, then `ready` in the journal; dashboard states not captured | PARTIAL |
| 16 Controller permission error and rejected stick text | not run | **NOT RUN** (OPERATOR-ACCEPTED RISK) |
| 17 Stop service while a cue plays | not run | **NOT RUN** (OPERATOR-ACCEPTED RISK) |

No smartphone or display consumer was used or needed; the display is untested.

## USB import and cache (M2 table rows)

| Scenario | Observed | Status |
|---|---|---|
| Hot insertion, FAT32, 6 cues (mixed prefixes `01`, `002`, `0003`, `10`, two unnumbered), subdirectory and text file present | imported in about 3 s, silent; 27,648,468 bytes equals the sum of the six WAVs; order confirmed in the journal; subdirectory and `.txt` ignored | **PASS** |
| Boot or restart with an exFAT stick connected | mounted `ro,nosuid,nodev,noexec`; identical content reported `import_duplicate_suppressed` / `unchanged` (also on cold boots) | **PASS** |
| exFAT import of changed content | rehearsal setlist (10 cues, 95.9 MB) imported and activated | **PASS** |
| Stick with no root-level audio | `import_empty`, stick unmounted | **PASS** (not a formatted-empty stick) |
| Corrupt (truncated) WAV | `audio_invalid` names the file, `import_failed`; active setlist and cue position unchanged; failure persisted after the stick was pulled | **PASS** |
| Changed setlist after a failure | activated (7 cues), failure cleared, cue 1 armed | **PASS** |
| Identical reinsertion | duplicate suppressed, no new generation | **PASS** |
| Import while a cue plays | `import_waiting_for_idle`: no copy, playback uninterrupted; the import ran and activated automatically after STOP; nothing played | **PASS** |
| Two eligible sticks | `source_ambiguous count=2`, no import; after one was removed the other imported | **PASS** |
| Several distinct setlists in turn | three distinct test setlists (6, 7 and 7 cues) plus the restore of the rehearsal setlist, four commits; two further imports were rejected as corrupt | **PASS** |
| Cache bounds and reclamation | never more than two generations; "removed obsolete generation" on every commit; no `tx-*`, `.tmp` or staging leftovers; 118.6 MiB used, 101.5 GiB free, no manual cleanup | **PASS** |
| Active cached setlist playable and restored without the stick | restart and cold boot with the stick removed loaded the 10 cues silently | **PASS** |
| Identical content on a different stick | not run | NOT RUN |
| Unsupported filesystem (ext4) | not run | NOT RUN (OPERATOR-ACCEPTED RISK) |
| Source removal during import | not run | NOT RUN (OPERATOR-ACCEPTED RISK) |
| Constrained-capacity scratch cache (insufficient space) | not run on the appliance; covered by simulated fault injection only | **NOT RUN** (OPERATOR-ACCEPTED RISK) |
| Sudden power loss during a write | not run; needs a separate approval and recovery plan | **NOT RUN** (OPERATOR-ACCEPTED RISK) |

A third distinct import reclaims the oldest generation by design. During testing the cached copy of the rehearsal setlist was evicted once and restored from the rehearsal stick. One test generation remains as the "previous" generation and is reclaimed by the next distinct import.

## Spare-keyboard HID qualification (not pedal qualification)

All results are for the spare USB keyboard (F1 GO, F2 STOP, F3 PREVIOUS, F4 NEXT, F5 RESET). They say nothing about the foot pedal's event codes, bounce, ergonomics or cable behaviour.

| Scenario | Observed | Status |
|---|---|---|
| One press, one command; held F1 (about 3 s) | exactly one accepted GO, no repeats | **PASS** |
| Unmapped key | `controller_key_unmapped`, no command, nothing played | **PASS** |
| GO, PREVIOUS, NEXT, RESET while playing | each `command_ignored`; playback continued | **PASS** |
| STOP re-arms the same cue; replay is a new player process | confirmed in the journal (a new player process starts); the audible start position of the replay was not independently checked or reported | **PASS** |
| NEXT and PREVIOUS move exactly one cue, never start; no wrapping | confirmed; RESET from the last cue returns to cue 1 | **PASS** |
| Natural completion arms the next cue without starting it | confirmed on every cue | **PASS** |
| COMPLETE: GO, NEXT, STOP ignored; PREVIOUS re-arms the last cue; RESET to cue 1 | confirmed (previously NOT RUN for this row) | **PASS** |
| Keyboard unplug during playback | audio uninterrupted; `controller_lost` and `released` | **PASS** |
| Reconnect (idle and playing), including F1 held while reconnecting | no playback or stray command | **PASS** |
| Keyboard present at boot | `controller_ready` about 0.35 s after Cue starts; nothing played | **PASS** |
| An unrelated second keyboard used at the console | no `controller_command` or key event logged for it | **PASS** |
| Controller handle released at shutdown | `controller_released` in every shutdown | **PASS** |
| Key held while Cue starts | the held F1 stalled the bootloader instead (see Findings); Cue was not running while it was down | **NOT RUN** |
| Controller permission failure shown visibly | not run | **NOT RUN** (OPERATOR-ACCEPTED RISK) |
| Long-press gesture on a scratch configuration | not run | **NOT RUN** (OPERATOR-ACCEPTED RISK) |

## USB audio interface qualification

| Item | Observed | Status |
|---|---|---|
| Audient iD4 | recognised by ALSA as card "iD4"; the only USB playback interface; Cue resolves `plughw:CARD=iD4,DEV=0`; no configuration needed | **PASS** |
| Stereo playback | left-only, right-only and stereo test cues were heard on the matching sides and on both (operator, 2026-12-19). The physical analog outputs used were not recorded | **PASS** (audible; outputs unrecorded) |
| STOP, replay from the start, silent after natural completion | confirmed | **PASS** |
| Idle disconnect and reconnect | unavailable then ready, nothing played | **PASS** |
| Disconnect during playback | `audio_interface_lost`, ERROR, cue retained; replug restores availability only; STOP acknowledges | **PASS** (regression of PR #6 on `a37908f`) |
| Distortion, noise, channel imbalance | none reported by the operator; not measured | PARTIAL |
| Click or pop | a pop was heard on every power-off of the appliance; whether a USB unplug pops was not reported | observed hazard |
| GO-to-audible latency | only the software-confirmed start (about 0.13 s after the command) is known | **NOT RUN** (audible latency not measured) |
| Multiple interfaces (ambiguity, second interface mid-cue, removal) | needs a second USB audio interface | **BLOCKED BY HARDWARE** |
| Behringer UMC1820 and the earlier rehearsal incident | not available | **BLOCKED BY HARDWARE** (the incident coincided with BIOS boot-mode problems; the interface is not excluded or blamed) |

## Strict offline lifecycle

Conditions: Wi-Fi adapter removed, Ethernet without carrier, iD4 and keyboard connected, **a monitor was connected**, no interactive login, cached setlist available, three cold boots (journal boots -4, -3, -2).

| Scenario | Observed | Status |
|---|---|---|
| UEFI retained, boots to Debian without a BIOS prompt | all three boots | **PASS** |
| Cue autostarts; cached setlist restored; iD4 and keyboard found | running about 4 s after kernel start, `controller_ready` within 0.4 s, 10 cues restored every time | **PASS** |
| No audio starts by itself | no `GO` before the operator's first F1 in any boot | **PASS** |
| Commands work offline | F1 and F2 worked in boots 1 and 3 | **PASS** |
| Boot time | firmware 13.1 to 13.4 s + loader 6.9 to 8.3 s + kernel 1.5 to 1.7 s + userspace 2.5 s: **Cue ready about 25 to 26 s after power-on**; first accepted GO about 29 s after power-on (operator's stopwatch, first sound: 32 to 36 s, including reaction time and F1 cadence) | measured |
| 30 s mains removal, then power-on | clock plausible (RTC-set system time consistent with the operator's notes; first NTP offset +4.7 ms afterwards); UEFI entries retained | **PASS** (drift not measured) |
| Short power press | `Power key pressed short`, `shutdown_complete` about 0.3 s later, journal stopped cleanly within 0.6 to 1.0 s; 4 of 4 clean; machine powered off in 1 to 2 s | **PASS** |
| No sleep or idle interference | `HandleSuspendKey`, hibernation and `IdleAction` disabled; machine ran for hours without sleeping | **PASS** |
| Boot with the monitor disconnected | not run | **NOT RUN** |
| Boot with automatic power-on after mains restore (BIOS AC recovery) | not recorded | NOT RUN |
| Held key at application start | see HID table | **NOT RUN** |
| Long-term (week, month) storage | needs elapsed time | **NOT RUN** (unverifiable without elapsed time) |

## Extended rehearsal and resource growth

**NOT RUN (OPERATOR-ACCEPTED RISK).** No sustained session was run, so there is no evidence about leaks or growth. The only observations are snapshots: the service at about 10 minutes of uptime used 30 MB resident memory and 6 threads with no leftover `mpv`; a previous process (`7222b1d`) had used 3 min 11 s CPU and 111 MB peak over roughly 8.8 hours; the journal grew from 58 MB to 66 MB over the session (it includes boot logs); the SSD had 102 GB free. None of this is a stability claim.

## Findings and defects

| Finding | Evidence and root cause | Disposition |
|---|---|---|
| Transient `/proc/asound` or sysfs read failure treated as interface removal | confirmed by code reading and fault injection; PR #9 | **Corrected** (software, simulated tests only; physical fault not reproduced) |
| Installer left a stale controller udev rule | confirmed; PR #9 | **Corrected**; reload, trigger and invalid-id behaviour covered by simulated tests |
| Holding a key during power-on stops GRUB at its menu | loader phase 43 s instead of 8 s with F1 held (`GRUB_TIMEOUT=5`; a key cancels the countdown). It is OS configuration, not Cue. A pedal that enumerates as a keyboard and is held or stuck at power-on could stall boot with no display to show it | OPERATOR-ACCEPTED RISK; revisit when the real pedal exists. Candidate fix: hidden, zero-timeout GRUB (operator-applied, cold-boot verified) |
| USB Wi-Fi adapter after hot-plug (`rtw88_8812au` register write errors, no IPv4 for several minutes) | observed on the console after the offline phase; recovered with later authentication | Maintenance-only. Insert the adapter before boot; do not rely on hot-plug |
| iD4 pops at power-off | operator observation | Hazard for the final rig: mute or power down downstream equipment first |
| Transient `source_ineligible: sdX: no filesystem` about 2 s after insertion | kernel still enumerating partitions; self-recovering | Benign |

Previously accepted risks closed by evidence: iD4 selection and audible stereo output on the current revision, keyboard HID behaviour on the spare keyboard, cache-restore on boot without a stick, import and cache scenarios listed as PASS above, clean power-button shutdown, strict offline boot with the keyboard (with monitor).

## OPERATOR-ACCEPTED RISKS (2026-12-19)

The operator elected to move on without the following tests. They remain unverified: repeat installation and real rollback; `kill -9`, `systemctl stop` during playback and controller-permission display; the one-hour status and rehearsal run; ext4, removal-during-import, capacity-limit and power-loss scenarios; long-press gesture; headless boot and held key at application start; the GRUB held-key stall; and the audible-latency measurement.

## Remaining before V1 can be called stage-ready

- **Software, no extra hardware:** none outstanding from M7A. Known residues: `ImportStatus` documents a `removed` state that is never emitted; ResourceWarnings in `test_headless`; the last import outcome is forgotten on restart by design.
- **Smartphone or display:** provisioning, Android Open Accessory or USB serial adapter, display application, display lifecycle and charging, 30-day storage qualification. Until then a failed import cannot be seen on the headless appliance.
- **Physical foot pedal:** event codes, bounce, ergonomics, boot-time enumeration (the GRUB stall), long cable.
- **Specific USB audio interfaces:** second-interface behaviour, Behringer UMC1820.
- **Long-distance cabling:** extended USB runs for pedal, display and interface.
- **Final physical packaging:** suitcase, fixed power distribution, mounting, FOH and effects integration, shutdown-pop mitigation.
- **Long-duration reliability:** one-hour and multi-day runs, week and month storage, sudden power loss.

---

# M8 wired Android display (PR 12; physical validation PARTIAL, run 2026-12-20)

**Status: software implemented (PR 12) and, on 2026-12-20, installed and exercised on the real OptiPlex and ZenPad. The core path works: the app runs on the tablet, AOA negotiation succeeds, the tablet renders the fixtures and the real Cue status, and it follows the HID controller. One application defect was found and reproduced on the hardware (D1 below: after some cable pulls the tablet could not re-enter accessory mode until the app was force-stopped); it is contained by `ReaderWatchdog` (PR 14) and retested on the tablet (6 of 6 recoveries). Several rows remain NOT RUN. The V1 display milestone is NOT complete.** Procedure: [DISPLAY-HARDWARE-VALIDATION](DISPLAY-HARDWARE-VALIDATION.md); design: [DISPLAY](DISPLAY.md), [ADR 0030](adr/0030-wired-android-accessory-status-display.md). The V2 implementation hold was unchanged at the time (lifted on 2026-12-25 by PR 20) and this work did not itself lift it.

## Previously observed hardware evidence (operator-reported, before PR 12; not re-verified by an agent)

Candidate display: ASUS ZenPad P01Z, Android 5.0.2 (API 21), 32-bit x86, about 7 inch, 1024 x 600, micro-USB. Date and raw logs of these manual checks were not part of the PR request.

| Observation | What it does and does not show |
|---|---|
| Enumerates normally as USB `0b05:7781`; ADB works with USB debugging enabled | The device is reachable by a host |
| Advertises `android.hardware.usb.accessory`; AOA `GET_PROTOCOL` returned version 2 | AOA is offered by this device |
| Manual negotiation from Python/PyUSB produced both `18d1:2d01` and `18d1:2d00` enumerations (identity `Cue` / `Cue Display` / `Cue Appliance Status Display` / `1.0`) | The device **enumerates** in accessory mode. It is **not** proof that an application opened the accessory or that any application-level data was exchanged |
| USB power is available in normal USB mode | Not a charging qualification: sustained charge balance with the screen on is untested |
| No active device administrator or device owner observed; shell-based package disabling and hiding failed for lack of permission | Kiosk, hiding system apps and provisioning are unavailable by shell and deliberately deferred |

Unqualified: sustained charging, cable-distance reliability, unattended start, automatic recovery, kiosk operation, lock-screen behaviour, boot-time behaviour of the tablet.

## Automated evidence (development container, 2026-12-20; not hardware evidence)

Environment: devcontainer Debian 13 arm64, Python 3.13.5, OpenJDK 21, Debian `aapt` 14 beta, `zipalign`, `apksigner` 35, PyUSB 1.2.1 installed but never used by a test (all USB is simulated), no USB devices, no Android device or emulator.

| What | Command | Result |
|---|---|---|
| Existing regression suite plus the new Python tests | `/usr/bin/python3 -m unittest discover -s tests` | 725 tests OK (baseline before this PR: 605; one earlier full run showed a single error that did not reproduce in three further full runs or in six repeated runs of every display test module, cause not identified) |
| Host adapter: selection, ambiguity, negotiation, partial writes, stalls, disconnects, reconnect, permission failure, retry bounds, log bounds, shutdown | `tests/test_display_adapter.py` | pass (simulated USB) |
| Link framing vectors, replay tool, Cue Core isolation | `tests/test_display_protocol.py` | pass |
| Unit, udev rule, installer and remover (static; `systemd-analyze verify`, `udevadm verify`) | `tests/test_display_deploy.py` | pass |
| Python reference decisions vs the Android implementation (171 scenarios), manifest and filter identity, no network APIs | `tests/test_display_parity.py` and `android/build.sh test` | pass |
| Java unit tests (JSON, frames, parity, receiver, freshness, presentation) | `android/build.sh test` | 37 passed, 0 failed |
| Python adapter stream through the Java receiver (random read sizes) | `tests/test_android.py` | pass |
| API 21 APK builds, `apksigner verify`, no `uses-permission`, no native code, byte-reproducible | `android/build.sh reproduce`, `tests/test_android.py` | identical SHA-256 for two builds |

Not verified by any of this: libusb and PyUSB behaviour on the real device, the accessory permission dialog, `UsbManager.openAccessory` and reader behaviour on Android 5.0.2, the layout and legibility on the panel, the systemd sandbox of `cue-display.service` on the appliance, and every timing under real USB.

## Hardware evidence (2026-12-20)

Environment: source commit `5247df8` (PR 12 squash on main); APK SHA-256 `d53983d26f93613143aea90ea7cd5ff0bfc3ab1fccb655c189e4b56554ad2e53` (30,889 bytes, built on the development container with OpenJDK 21.0.13.1, byte-reproducible, 37 Java tests and 745 Python tests passing there); ASUS ZenPad P01Z, Android 5.0.2, API 21, x86; OptiPlex running Linux 7.3.4+deb13-amd64 with Cue `a37908f` (the M7A revision, `cue.status` schema 1), PID unchanged throughout; the tablet on a Micro-USB cable directly to the OptiPlex, on port `1-1.1` of its internal hub (cable length and type not recorded; port is not the `1-1.2` seen earlier, so it must always be read from `lsusb -t`). Every `sudo` command was run by the operator; the agent ran only non-root commands over SSH and `adb`. Serial numbers, host names and addresses are deliberately not recorded here.

| # | Step (runbook section) | Result | Observed |
|---|---|---|---|
| 1 | Stage 0 baseline | PASS (one gap) | Cue `a37908f` active, publisher fresh, 102 GB free; `python3-usb`, `libusb-1.0-0`, `adb` pre-installed; named backup and listing made; `cue.service` and controller-rule checksums re-verified after the install. The `config.yaml` checksum was taken by the operator and not re-compared by the agent (needs root): its size and mtime were unchanged. |
| 2 | Stage A install and launch | PASS | `adb install` Success; no permissions; launched without crash; landscape; header WAITING FOR CUE / NO USB LINK TO CUE, no READY; operator confirmed the screen stays on. A first-run Android "swipe down to exit full screen" tip overlays the app until OK is tapped. |
| 3 | Stage B preflight, install, replug, `--list` | PASS | `preflight OK`; only the display additions differ from the baseline listing; udev rules pinned to the configured port; tablet node became `root:cue-display 0660` after replug, other USB nodes unchanged; `--list` selected only the tablet; service disabled. |
| 4 | AOA negotiation, permission dialog | PASS | Protocol 2; re-enumerated as `18d1:2d01` (with ADB) at the same port; the dialog appeared and was accepted; Android then started the app itself (`USB_ACCESSORY_ATTACHED`). On later replugs no dialog reappeared and the app started itself (whether "use by default" was ticked was not recorded). While the dialog was unanswered the adapter logged bounded timeout retries (cap 5 s). |
| 5 | Fixture replay of every state | PASS | Screenshots of a full cycle showed STARTING UP, READY, PLAYING with progress, STOPPING, SET COMPLETE, ERROR, NOT READY (audio missing, ambiguous, undetermined), READY: CHECK WARNINGS (controller missing, failed import), import in progress, CONNECTION LOST with "NOT CURRENT", INVALID STATUS with no old state, CUE SHUTTING DOWN, and a new instance adopted. The precise stale-detection delay was not measured. |
| 6 | Real status against `cue.status_view` | PASS | Same cue, position, next, state and warnings; `seq` advancing on both. |
| 7 | NEXT, PREVIOUS, GO, STOP, completion | PASS (partial scope) | The recorded states followed NEXT (2/10), NEXT (3/10), PREVIOUS (2/10), GO (starting, playing), STOP (ready, same cue); a later cue played to its natural end and the next was armed; the operator saw the tablet follow every press. Not run on hardware: SET COMPLETE with a real set, controller unplug, audio-interface unplug. |
| 8 | Unplug and replug the tablet, idle and during playback | FAIL (D1) with the first APK, PASS with the fixed APK (retest below); PASS for Cue | Detection of a pulled cable was immediate (`kind="gone"`). Cue was unaffected every time: playback ran to its natural end during a pull, no GO or STOP resulted, PID and restart count unchanged. With the first APK (`d53983d2…`) recovery of the display after the replug succeeded in 2 of 4 deliberate pulls and failed in the others (D1). Two unplanned cable bumps produced kernel `error -71` enumeration failures and automatic recovery. |
| 9 | Cue without the display | PARTIAL | Adapter stopped: Cue unaffected and the tablet showed CONNECTION LOST. NOT RUN: GO and STOP with the adapter stopped, start with no tablet attached, SIGKILL of the adapter during playback. |
| 10 | Force-stop the app, adapter restart, tablet reboot | PASS for the first two, tablet reboot NOT RUN | Force-stop was detected within about 1 s (timeout); the adapter then retried with at most about 2 log lines per 6 s (D2); relaunch showed the live state with no historical replay. `systemctl stop`, `start` and `restart` of the adapter each re-adopted the tablet already in accessory mode within about 0.1 s without renegotiation. |
| 11 | Operation without ADB | NOT RUN | Needs the operator to disable USB debugging, with a documented way back. |
| 12 | Restart Cue, cold boot | NOT RUN | Cue was never restarted and the OptiPlex never rebooted. |
| 13 | Removal and return to baseline | NOT RUN | The adapter remains installed and disabled by decision. |
| 14 | Physical legibility | PARTIAL | The operator judged the real states "sensible" and good at the normal viewing distance. Long file names are truncated with an ellipsis (seen live). Stage distance, glare and several simultaneous real warnings are NOT RUN. |

### D1 retest with the fixed APK (2026-12-20)

Fixed APK SHA-256 `e73012abeac45ac128291023f7ebdea855fb7730018f06de9dfbda08827a1268` (built from the fix branch; 43 Java tests, byte-reproducible, API 21, no permissions, no native code), installed over the first APK with `adb install -r`. Same tablet, port, cable and adapter. The operator pulled the cable six times: five while Cue was idle with a replug after about 3 seconds and at least 40 seconds between pulls (the pattern that failed before), and one during playback.

| Observed | Result |
|---|---|
| Recoveries without a manual force-stop | 6 of 6: each time the adapter reconnected 7 to 8 seconds after the pull |
| Times the stuck-reader condition occurred (`accessory reader still blocked after close; ending the process...` on the tablet) | 3 of 6 (before the fix: 2 of 4); each time the process ended 2.1 s after Android reported `exited USB accessory mode`, Android started the app again within about 1 s (the relaunch alarm, ahead of the accessory attach), and the accessory was re-entered a few seconds later |
| `could not open /dev/usb_accessory` errors during the retest | none |
| Cue during the playback pull | played on; STOP re-armed the same cue; no GO or STOP from the pull; PID unchanged, 0 restarts |
| Screen after recovery | live state, advancing `seq` |

Not shown: the Home-button path (the app is left while a reader is stuck: it ends without a relaunch), behaviour over days, other tablets or ROMs, and what happens if the kernel stays stuck even after the process ends (it did not here). The cause inside the tablet's kernel is not fixed, only contained: the display is blank for about two seconds when it happens (not measured precisely).

## M8b dedicated device provisioning (PR 16; physical run 2026-12-20, D2 and G deliberately not run)

**Status: run on the ZenPad on 2026-12-20 with the operator present; Device Owner, maintenance, lock-task kiosk, reboot and package hiding were exercised and are recorded below; D2 (ownership removal) and G (operation without ADB) were skipped by the owner. Four defects were found on the hardware and fixed in the app (rows 6a and 8).** Implemented and tested on the JVM with a fake policy port and with a fake `adb` for the preflight ([ADR 0032](adr/0032-dedicated-android-display-device.md), [DISPLAY-PROVISIONING](DISPLAY-PROVISIONING.md)). Automated tests are not evidence about Device Owner, lock-task or package hiding on Android 5.0.2. No row below may be marked Pass without a dated entry from the operator or an authorised hardware session.

| # | Row (runbook stage) | Status | Evidence |
|---|---|---|---|
| 1 | A: baseline, installed APK identity and signing compatibility, admin and package inventory recorded | PARTIAL (2026-12-20, read-only preflight over SSH, nothing changed) | ZenPad P01Z, Android 5.0.2, SDK 21, x86. Installed APK SHA-256 `e73012ab…1268` (the D1-fixed build). No device owner; admin features present; `dpm` offers `set-device-owner`. **`device_provisioned=1`, `user_setup_complete=1`, 0 accounts, one user**: Android may refuse `set-device-owner` on this provisioned device; unknown until stage C. 158 packages (157 system, 1 third-party, 0 disabled). Settings: USB debugging on, stay-awake 3, no screen timeout, brightness 35 manual. Battery 100% on USB power. Signing-certificate comparison with the new build and the AOA re-check are NOT done (no openssl/unzip on the appliance) |
| 2 | B: updated APK installs over the existing one, unmanaged display and AOA unchanged | PASS (2026-12-20, operator-approved; operator confirmation below) | APK SHA-256 `ad0c8dce…b0b2` (checksum equal on DEV and OPTI), signing certificate SHA-256 `a0bb862b…70b5` identical to the installed one; `adb install -r` Success, no new permissions, still no device owner. App resumed in the foreground, no crash in logcat, tablet in accessory mode (`18d1:2d01`), adapter reconnected within about 2 s after the install-time restart (timeouts logged during the restart), `cue.service` and `cue-display.service` active and not restarted. **Operator-confirmed on the tablet:** the screen looks identical to before (live status); seven quick taps on the header open the "Set a maintenance PIN" screen (backed out without setting a PIN); no accessory permission dialog appeared. |
| 3 | C: `dpm set-device-owner` accepted on this ROM without a reset | PASS (2026-12-20, operator-approved) | `dpm set-device-owner local.cue.display/.DeviceAdmin` answered `Success: Device owner set to package local.cue.display` and `Active admin set to component {local.cue.display/local.cue.display.DeviceAdmin}` on the already provisioned tablet (`device_provisioned=1`, `user_setup_complete=1`, no reset, no settings changed). `/data/system/device_owner.xml` exists; `dumpsys device_policy` lists the admin. App still foreground without crash, tablet still in accessory mode, adapter reconnected (brief timeouts during the change), `cue.service` and `cue-display.service` active. Operator confirmed the live display still renders and the maintenance menu reports the owner state as expected. No lock-task or HOME policy exists yet |
| 4 | D1: PIN setup, maintenance entry and exit, wrong-PIN delay | PARTIAL (2026-12-20, operator) | Operator set a PIN on the tablet (value not shared), entered it and reached the authorised menu; "Open Android settings" and returning worked; "End maintenance and return to Cue" worked. **Not yet tried:** a wrong PIN and the delay after five, behaviour after reboot, Developer options |
| 5 | D2: deprovisioning path restores policies and relinquishes ownership; re-provisioning afterwards | NOT RUN (deliberately skipped by the owner, 2026-12-20) | The owner will not return this tablet to ordinary use; the final ownership removal may be irreversible on this ROM. Covered instead: "Disable dedicated mode" with ownership kept (row 6) and "Restore hidden packages" (row 9). Last resort remains a factory reset. The code path is covered only by JVM tests with a fake policy port |
| 6 | E: lock-task blocks Home, recents and notifications; own `stopLockTask` leaves it on API 21 | PASS (2026-12-20, operator) | Dedicated mode enabled from the maintenance menu: Home and Recent apps unavailable, no notification shade, screen stays awake. Seven taps and the PIN open maintenance from the locked screen; the log shows `stopLockTaskMode`, then Android settings were reachable; "End maintenance and return to Cue" locked it again. **Correction:** an earlier version of this row claimed that disabling and re-enabling dedicated mode had been tested; the operator did not report that, so it was not verified at that time. **Verified later the same day by the operator:** "Disable dedicated mode" then "Enable dedicated mode" with ownership kept worked. The tablet was left with dedicated mode enabled, device owner set and all packages restored |
| 6a | E finding and fix (2026-12-20, ZenPad): after a replug in dedicated mode the display stayed CONNECTION LOST; the tablet log showed `Attempted Lock Task Mode violation ... com.android.systemui/.usb.UsbPermissionActivity` (the USB dialog cannot start inside lock-task). Fix: the lock-task list also admits `com.android.systemui`. | PASS after fix | New APK `3946bce5…888f` installed. Dialog appeared; operator ticked "Use by default" (Android recorded the accessory preference for `local.cue.display`), the screen locked, and a later cable replug reconnected without any dialog. **Side effect to expect:** `adb install -r` kills the app and the tablet falls back to the ASUS launcher until Cue Display is started (by `adb shell am start` or by hand); the first start can find the USB dialog in front and then stays an ordinary display until it is dismissed (`startLockTask` is refused while another activity is in front), after which `onResume` locks it |
| 7 | E: PR 14 reader recovery in dedicated mode (locked again, fresh status, no loop, none over maintenance) | PARTIAL (2026-12-20) | Operator pulled the cable 5 times with the display locked and once with a maintenance session open. Tablet log for that run: one stuck-reader recovery (`accessory reader still blocked after close; ending the process`, process died, HOME trampoline restarted the display, `reconcile ok`, accessory reattached within seconds, display locked again, per-pull outcomes beyond "nothing wrong" were not itemised by the operator). Maintenance pull: the app's own watchdog did not relaunch anything, but **Android itself started the display again on the accessory attach event** (`USB_ACCESSORY_ATTACHED`), so the operator left the maintenance screen for the status screen; the session was still valid and nothing re-locked. Loop guard not exercised on the tablet. `cue.service` PID unchanged, 0 restarts |
| 8 | E: tablet reboot starts Cue Display as HOME, locked | PASS with APK `f4648ff1…1c0c` after three failed attempts (2026-12-20, operator-approved reboots) | Earlier attempts and their causes: no retry of `startLockTask`; a home-stack task cannot be locked; an invisible SystemUI USB permission activity created by the app's own early `requestPermission`. Final state: after `adb reboot` and no touch, Cue Display appeared with live status, locked (Home and Recent not visible at all), no dialog at any time; the log shows the HOME trampoline starting the display and the attach event 10 s later, no `Invalid task` errors. Cue Core untouched (0 restarts) |
| 9 | F: package hiding in small batches and restoration | PASS for batch 1 (2026-12-20, operator-approved allowlist of 10: Kindle, one Gameloft game, Zinio reader, TripAdvisor, Omlet, Google Videos, Music, YouTube, Maps, Street View) | APK `e489731c…74c9`. The maintenance dialog planned exactly the 10 packages (nothing refused, absent or deferred); after "Hide" Android listed none of them as installed-and-visible (11 matches before, 1 after, that one being the unlisted `com.bbbler.actorsforomlet`), `pm list packages -u` still listed all 10. Display live and locked, USB reconnect after a cable pull, maintenance entry and Android settings reachable (operator-confirmed). "Restore hidden packages" returned all 10 (11 matches again). Cue Core untouched. No storage or battery benefit is claimed. Not done: a second batch, hiding across a reboot |
| 10 | G: operation without ADB, Cue absent, reconnect; Cue Core unaffected | NOT RUN (deliberately skipped by the owner, 2026-12-20) | USB debugging is **left on** by decision: it is the recovery route if the PIN is lost, at the cost of an ADB path to anyone with physical access (the tablet then enumerates as `18d1:2d01`, accessory + ADB). Operation with debugging off, Cue absent and a reboot in that state are therefore unverified. Cue Core independence is supported by the zero-restart observations in the other rows |

**Review remediation (PR 16 follow-up): software complete; the targeted physical rows were executed on 2026-12-21 with the operator present, with the status of each row below.** Findings P1 (authorisation at execution time, explicit persistence failures, forgotten-PIN recovery) and P2 (truthful rollback, desired versus actual state, restart loop) are fixed and covered by JVM tests with deterministic clocks and failure-injecting stores (`RemediationTests`), plus manifest and receiver checks in Python. Hardware plan: [DISPLAY-PROVISIONING](DISPLAY-PROVISIONING.md), "Remediation validation". None of these rows may be marked Pass without a dated operator entry.

| # | Row | Status | Evidence |
|---|---|---|---|
| R0 | Baseline before the remediation APK (read-only preflight, 2026-12-21, operator-approved) | DONE | Installed APK `e489731c…74c9`, SDK 21, USB debugging on, 158 packages (157 system, 1 third-party), all 10 batch-1 packages visible, `cue.service` MainPID 746 with 0 restarts, `cue-display.service` active, Cue Display foreground. The preflight reported "no device owner" although the tablet is the owner (this ROM does not print it in `dumpsys device_policy`); the script now also checks `/data/system/device_owner.xml` and reports the owner correctly |
| R1a | Batch 1 hidden before the update so the journal has contents (2026-12-21, operator) | DONE | Operator hid the 10 packages with the old APK `e489731c…`; Android lists 1 of 11 pattern matches as visible (the unlisted `com.bbbler.actorsforomlet`), all 10 still installed; Cue live and locked; `cue.service` unchanged |
| R1 | Signed in-place update keeps ownership, PIN, dedicated mode and the hiding journal | PASS (2026-12-21, operator-approved) | Remediation APK `c1f9b493…3dee` (same signing certificate) installed over `e489731c…` with `adb install -r`; Cue Display restarted with `adb am start`. Afterwards: `/data/system/device_owner.xml` present, reconcile ok, 10 packages still hidden, the **existing PIN opened maintenance**, display live and locked, `cue.service` PID 746 / 0 restarts. Journal: see R1b |
| R1b | The journal written by the old APK is honoured by the new one | PASS (2026-12-21, operator) | "Restore hidden packages" with the new APK brought all 10 packages back (Android lists 11 of 11 pattern matches), so the journal survived the update |
| R2 | Reboot into the locked display with the remediation APK | PASS after one manual step (operator confirmed live status and locked after the second reboot, 2026-12-21) | 2026-12-21. First reboot after the in-place update: Cue Display foreground but **no USB link**, because the update had dropped the stored "Use by default" accessory preference (`dumpsys usb` showed none) and Android's permission dialog was refused inside the kiosk (two `Attempted Lock Task Mode violation` entries for the SystemUI USB activities). Operator entered maintenance, replugged the cable and ticked "Use by default". Second reboot: preference present, 0 lock-task violations, display_connected logged by the adapter, `cue.service` PID 746 / 0 restarts. Finding: **after every APK replacement the accessory default must be granted again** (documented in the runbook) |
| R3 | Wrong-PIN lock-out on the tablet | PASS (2026-12-21, operator) | "Wrong PIN" after each of five wrong entries; the input field locked after the fifth with a 30 s countdown. The operator then completed the maintenance session and returned to Cue (so the right PIN was accepted after the wait; the operator did not state that step separately, and whether a right PIN is refused *during* the lock-out was not separately reported). `cue.service` PID 746 / 0 restarts |
| R4 | Session expiry: menu and confirmation withdrawn, late "Hide" does nothing, Cue brought back and locked (with Settings open) | PARTIAL (2026-12-21, operator): return to Cue observed; the rest not reported | Operator entered the PIN at about 08:48 and reported that after the 30 minutes the tablet returned to the default Cue display. Tablet log: one `START MainActivity` with the alarm's flags and extras at the expiry time (about 30 min after the grant) followed by `setKeyguardEnabled(false)`, i.e. the kiosk locked again; Cue Display resumed in a fresh task. All 11 pattern packages still visible, so nothing was hidden. **Operator follow-up (answers to the three open questions): nothing was in front of Cue at expiry that the operator could name, the "Hide" confirmation was not open, and no late "Hide" was tried. So the dialog withdrawal and the late-press refusal were NOT exercised on the tablet.** So the alarm return is confirmed on API 21, the dialog withdrawal and the late-press refusal remain JVM-tested only. Observation: after entering the PIN the tablet showed Android's (non-secure, swipe) lock screen and the operator swiped up to reach the maintenance menu; consistent with Android 5.0 re-enabling the keyguard when lock-task ends, not investigated further. The tablet clock runs about 6 h ahead of the OptiPlex clock |
| R5 | Cable pulls: recovery, fresh status, the 3-per-minute hold and its visible note | PASS for recovery, hold NOT EXERCISED (2026-12-21, operator) | Seven reconnects including the quick series. Operator: lock OK, status normal, the screen "re-pinned" after the 2nd, 3rd, 5th and 7th reconnect. Tablet log: four stuck-reader recoveries (`accessory reader still blocked after close; ending the process`), each followed by the HOME trampoline, a fresh `MainActivity` and `dedicated reconcile: ok`, at 28 s, 44 s and 44 s apart, so never three inside one minute and the 3-per-minute hold did not trigger (its visible note remains unseen on hardware; JVM-tested only). The "re-pinned" screens match these process restarts (lock-task re-entered by the fresh process): this is an interpretation, the operator did not distinguish them. Adapter: 6 connects and 6 disconnects, `cue.service` PID 746 / 0 restarts. Unplanned extra: pulling the iD4 showed "Not ready" and "Audio missing" in red (`audio_status unavailable` in the core log) and Cue Core stayed up. The tablet clock differs from the OptiPlex clock, so log times were not correlated to the second |
| R6 | Selective PIN reset over ADB preserves dedicated mode, journal and ownership | NOT RUN (skipped by the owner, 2026-12-21; the receiver is kept, **physically unverified**) | New receiver, unverified on Android 5.0.2; includes whether `pm enable` works from the shell on this ROM and whether a broadcast reaches the app. Since the final remediation the receiver is disabled by default (see F8) |
| R7 | Cue Core independence during R1-R6 (PID unchanged, 0 restarts, playback unaffected) | PARTIAL (2026-12-21) | `cue.service` MainPID 746 with 0 restarts at every check from the baseline to the end of R5, including the reboots and cable pulls. NOT RUN: a GO during a cable pull, and audible playback unaffected (no cue was played) |
| D2, G | Ownership removal; operation without ADB | NOT RUN (deliberately deferred by the owner, unchanged) | |

**Final remediation (second review of PR 16): software complete; the update round (F0-F8) was executed on 2026-12-21 with the operator present, with the status of each row below. The recovery receiver itself remains physically unverified.** Findings: the recovery permission boundary (`android.permission.DUMP` is `signature|system|development` on Android 5.0, not ADB-only, so the receiver is now disabled by default, enabled over ADB only for a recovery and disables itself), a stale failed reconcile outcome surviving a successful repair (the flag and the outcome are now saved together, a failed repair keeps its actionable failure), and a restoration that partially failed together with its journal write (now reported as both). The round needed a new APK and was run after the operator's approval ([DISPLAY-PROVISIONING](DISPLAY-PROVISIONING.md), "Remediation validation", round 2). Nothing here may be upgraded to Pass without a dated operator entry.

| # | Row | Status | Evidence |
|---|---|---|---|
| P1 | Which installed packages hold `android.permission.DUMP` (read-only, `android/tools/permission-holders.sh`) | DONE (2026-12-21, operator-approved, read-only) | 158 packages inspected (139 print a readable permission list in this ROM's `grantedPermissions:` format); **7 hold the permission, all 7 in the system partition** (2 AOSP `com.android.*`, 5 Google). Cue Display does not request it. A spot check of one holder showed the grant under `grantedPermissions:`. So on this ROM the permission is held by the ADB shell **and** by 7 preinstalled system packages: the boundary is "DUMP holders", not the shell alone. No package names are recorded here. The first run of the script reported "could not tell" because its readability check did not recognise this ROM's heading; fixed and covered by a test, the holder count was unaffected |
| F0-F2 | Signed in-place update keeps owner, PIN, dedicated mode and the hiding journal | PASS (2026-12-21, operator-approved) | Before: installed APK `c1f9b493…3dee`, to install `a118b7e7…079f`, **identical signing certificate** `a0bb862b…70b5` (checked locally with `apksigner`; the OptiPlex has no `unzip`). Operator hid batch 1 (10 packages hidden, 11 installed). `adb install -r` printed Success; `/data/system/device_owner.xml` present; reconcile ok; Cue Display foreground; the operator's existing PIN opened maintenance; the menu showed **10 in the journal** (the operator's first answer to that question was a "No" that turned out to answer a different question; the later answer was 10); \"Restore hidden packages\" then returned all 10 (11 of 11 visible) |
| F3-F4 | Accessory default re-established in maintenance; live status from Cue | PASS after the manual step (2026-12-21, operator) | After the update Android still **listed** the preference, but after the next reboot it was gone (no link, 2 lock-task violations for the USB permission activities). Operator re-ticked \"Use by default\" after a replug in maintenance; live status followed. Corrected finding: the preference listed right after an update does not survive the next reboot, so it must be re-granted after every APK replacement |
| F5 | Maintenance entry and exit | PASS (2026-12-21, operator) | Entered with the existing PIN three times (hide, restore, re-grant) and ended each time; Cue locked again in normal mode, unlocked in maintenance as designed |
| F6 | Reboot into the dedicated display without interaction | PASS (2026-12-21, operator) | Second reboot after re-granting the default: Cue Display foreground, 0 lock-task violations, preference listed, adapter connected and stable, operator saw live status and a locked display and did nothing after the reboot. The first reboot, before re-granting, showed no USB link (above) |
| F7 | Cue Core unaffected (PID and restarts) | PASS (2026-12-21) | `cue.service` MainPID 746 with 0 restarts before the install, after it and after both reboots; no GO was exercised |
| F8 | Recovery receiver disabled after the update | PARTIAL, indirect evidence only (2026-12-21) | `pm query-receivers` does not exist on Android 5.0, so Android could not be asked directly. The manifest of the installed APK says `enabled=false` and the package's `enabledComponents` list shows only the HOME trampoline (no override enabling the receiver). The broadcast was deliberately **not** sent (if enabled it would clear the PIN). The reset itself stays deferred (R6) |

Automated (not physical): `android/build.sh test` runs 126 JVM tests (43 earlier, 83 for dedicated operation and its two review remediations); `tests/test_android_provisioning.py` and the manifest test in `tests/test_display_parity.py`; the APK builds for API 21 with no permissions and is byte-reproducible (commands and checksum in the PR description).

## Preliminary power observation (2026-12-20; not a power qualification)

One `adb shell dumpsys battery` sample per minute for 31 minutes (19:55 to 20:26), with the app in the foreground, the adapter connected and the link live, screen on at the tablet's manual brightness 35 of 255 (auto-brightness off, no sleep timeout), room temperature, the adapter and Cue idle apart from the HID tests made before. Android reported `USB powered: true` and `status: 2` (charging) throughout.

| Time | Level | Voltage | Temperature |
|---|---|---|---|
| 19:55 | 79% | 4123 mV | 24.1 C |
| 20:01 | 80% | 4131 mV | 24.1 C |
| 20:07 | 81% | 4136 mV | 24.1 C |
| 20:13 | 82% | 4146 mV | 24.1 C |
| 20:19 | 82% | 4157 mV | 24.1 C |
| 20:26 | 83% | 4170 mV | 24.1 C |

Observed: the level rose about 4 points in 31 minutes (about 0.13% per minute) and the voltage rose steadily; the temperature did not move. So on this cable and port, wired operation at this brightness **charged** the battery slowly rather than discharging it. Not shown: behaviour at full battery (trickle charge and battery heating while permanently connected), at maximum brightness, with a longer or thinner cable, after hours or days, or while Cue plays; the charge current was not measured (`dumpsys battery` does not report it). Earlier `adb` readings the same evening were 80% (19:42) and 79% (19:55), so the level dipped by one point while the fixtures and the HID tests ran before the logger started: the dip is recorded, not explained. Power qualification stays open (section below).

## PR 17 USB power and appliance lifecycle qualification (runs 2026-12-21 and 2026-12-25)

**Status: PARTIAL, run with the operator present.** The short-cable configuration was qualified for power at the locked brightness and for the tablet and host lifecycle; **a defect was found that stops the display reconnecting in some boots (D3; fixed in PR 18, accepted by the owner on 2026-12-25, see D3)**; cable length, higher brightness, storage beyond four days and the sleeping-tablet host start were **not** run. Playback was never affected in any test. Raw sample logs are kept outside Git (`.cue-work/`); only summaries are recorded. The V2 implementation hold was unchanged at the time (lifted on 2026-12-25 by PR 20).

**Configuration.** Dell OptiPlex 9020 USFF, Debian 13, kernel 7.3.4+deb13-amd64; Cue revision `a37908f`; ASUS ZenPad P01Z, Android 5.0.2, API 21, x86; Cue Display 1.0 (last updated 2026-12-21 15:38). The tablet sits on the OptiPlex's own port `1-1.1` (PCI `0000:00:1a.0`, port 1.1) with the **short Micro-USB cable**, no hub of the operator's and no intermediate hardware; the OptiPlex's chipset hub carries the same controller's other ports. A USB Wi-Fi adapter was plugged into the OptiPlex and is not used by Cue. Brightness is fixed at **35/255 with auto-brightness off, screen timeout never, stay-on-while-plugged = 3**; this is an owner decision (below). The tablet's Device Owner and dedicated state were **not re-verified read-only** in this PR (`device_owner.xml` is unreadable over ADB and `dumpsys device_policy` on API 21 prints no owner line); the display was the focused app and the device admin was enabled. Android reports **no charging current** on this ROM; no current is claimed anywhere below.

**Test-configuration changes made during this PR (deliberate, operator-run, to be reviewed):** `sudo systemctl enable cue-display.service` on the OptiPlex (it is **disabled by default**; revert `sudo systemctl disable cue-display.service`), and `sudo usermod -aG cue-display "$USER"` so the agent's SSH account can open the tablet's device node for ADB measurement (revert `sudo gpasswd -d "$USER" cue-display`). Neither is a recommended default.

### Physical connection

```
mains -> OptiPlex 9020 USFF -> EHCI controller 0000:00:1a.0, port 1.1 (kernel name 1-1.1 or 2-1.1, see D3)
                                  -> short Micro-USB cable (data + power) -> ZenPad P01Z
OptiPlex other USB: audio interface (Audient iD4), foot-controller keyboard, USB stick, Wi-Fi dongle (unused)
```

### Acceptance criteria (written before the runs)

Power (profiles D, B, E): battery level never falls and the tablet stays USB powered; temperature below 45 C; no new USB disconnects or errors; Cue and adapter PIDs and restart counts unchanged; link up through every playback burst; only operator commands in the journal. Playback independence: playback continues, exactly the operator's commands appear, Cue PID and restarts unchanged, the display marks itself non-current while down and shows current state after. Lifecycle: Cue ready after every host start with no audio and no unintended command; the display shows fresh state, never READY or PLAYING held over; anything the operator must press is recorded as an operator action, not a failure.

### Results

| # | Row | Status | Evidence |
|---|---|---|---|
| 1 | Baseline recorded (host, Cue, tablet, port, battery, screen settings) | PASS, one gap (2026-12-21) | See Configuration. Not obtainable read-only: Device Owner state; charging current |
| 2 | Profile D: sustained connection at full battery, idle, 30 samples at 1/min | PASS (2026-12-21 09:56-10:25) | Level 100 and status 5 (full) in all 30 samples, USB powered, 24.5-25.7 C, 4331-4344 mV, kernel disconnects and errors flat, Cue 746/0 and adapter 44972/0 |
| 3 | Profiles B and E at brightness 35: 3 hours, 180 samples at 1/min, three playback bursts (GO x3, PREVIOUS x2, each cue ended naturally, about 7.5 minutes each) | PASS (2026-12-25 11:17-14:17) | Level 100, status 5, USB powered and screen awake in all 180 samples, no sample gaps, 22.5-23.3 C, 4323-4365 mV, kernel disconnects flat at 3 (an earlier deliberate cable pull), errors 0, Cue 680/0, adapter 552/0, tablet app PID unchanged, accessory present in every sample, no adapter warnings. **Battery was already full: no net charging is shown, only that USB power sustains the tablet at this brightness over a three-hour rehearsal-like period.** The run was 3 hours, not 4 |
| 4 | Profile C: higher brightness | NOT RUN, owner decision (2026-12-25) | Brightness stays at 35/255; high-brightness USB power is **unqualified** and the configuration excludes it |
| 5 | Playback independence: tablet cable pulled during cue 1 (2026-12-21) | PASS | One GO (13:02:01); disconnect 13:02:13; `display_connected` 13:02:51 (about 38 s, cable out about 30 s); audio continued uninterrupted and cue 1 ended naturally 13:09:33; no other command; Cue 746/0; the tablet showed CONNECTION LOST while out and PLAYING with progress after (operator observation; the first report of "ready" was a slip and was corrected by the operator). The live journal capture failed; the evidence was read from the journal afterwards |
| 6 | Controller still operational after the reconnect | PASS | GO then STOP accepted (KEY_F1, KEY_F2) on cue 2; STOP re-armed the same cue |
| 7 | Playback independence with a tablet reboot during cue 1 | PASS | Operator-initiated reboot; session kept playing (451.7 s cue), no command beyond the operator's PREVIOUS and GO, Cue 746/0, adapter 44972/0, display back in PLAYING (operator) about 33 s after the tablet's USB disconnect. About 35 s of adapter timeouts preceded the disconnect |
| 8 | T1 tablet reboot while Cue idles (S6) | PASS | Reboot from Android settings: disconnect 13:15:29, Android 13:15:44, first AOA attempt timed out, accessory mode 13:16:02, stable 13:16:15; about 67 s from tap to live status; **no touch, no dialog** (operator); Cue 746/0 and no command |
| 9 | T2 tablet asleep, cable connected | PASS with notes | Screen off by power button, stayed USB powered at 100 % and 24.5-26.5 C. A status change (NEXT) did **not** wake the screen; one press of the power button woke it with the correct state ("Connection lost" 1-2 s, then ready, cue 2 armed). One earlier wake needed two presses (operator report, cause unknown, not reproduced). While asleep the adapter reconnects every 6 s (connect, write timeout, retry): 87 journal lines and 44 disconnect warnings in about 4 minutes; Cue unaffected |
| 10 | T3 tablet fully off, cable connected | PASS (recorded result) | An accidental Restart first (boot, no conclusion drawn). Real Power off: charging icon briefly then black (operator); the tablet re-enumerated as a non-Android charge state `0b05:7780` with no ADB and no accessory and **did not boot by itself in 2.5 minutes**. Power button: Android after about 15 s, `display_connected` about 34 s after the first USB event, about 40 s to live status (operator); no touch, no dialog. **USB power alone does not start this tablet** |
| 11 | Host normal shutdown with the tablet running and mains connected | PASS (recorded result) | Poweroff completed 13:33:54. Tablet showed CONNECTION LOST after 1-2 s (operator), screen stayed on, **not charging** (operator reading of the charging indicator: the host's USB port is unpowered after poweroff, an inference), for the full 3 minutes |
| 12 | Mains removed and restored with the host off | PASS (recorded result) | Tablet unchanged (it was already on its own battery). After mains returned the OptiPlex **stayed off**: no power-on after AC loss, the BIOS was not changed. Operator pressed the power button |
| 13 | S1/S5 host start (cold start, and reboot) with the tablet running, adapter **disabled** (default) | PASS as designed | Boot 13:36:58, `cue` active 13:37:02, audio interface and controller ready, cached 10-cue setlist loaded, duplicate stick import suppressed, **no command and no audio**, Cue ready about 4 s after kernel start and about 25-30 s after the power button. Armed cue resets to cue 1 after a restart. The tablet stayed on CONNECTION LOST and no link formed because the adapter is disabled by default; charging resumed |
| 14 | S5 reboot with the adapter **enabled**, tablet running | PASS (2026-12-21 13:40; repeated 2026-12-25 11:08) | Adapter started by itself, first AOA attempt succeeded, `display_connected` about 4 s after the kernel's boot start; no ADB command, no touch, no dialog; tablet kept charging through the reboot; Cue ready with no command and no audio. **This row ran before the D3 fix: it reconnected only when the USB bus numbering was the usual one; repeated after the fix on 2026-12-25 (see "D3 fix verification")** |
| 15 | End-of-rehearsal sequence: shutdown, tablet power off, mains out, mains in, host power button, tablet power button (S3) | PARTIAL, blocked by D3 on that boot (2026-12-21 13:44-13:49) | Cue ready about 4 s after kernel start, no audio, no command. The tablet needed its power button; Android up about 15 s after the press. **The display never connected in this boot** because the kernel had swapped its USB bus numbers (D3); `display_absent` repeated every 30 s; the tablet showed CONNECTION LOST (operator). The hardware sequence itself is otherwise as in rows 10-13 |
| 16 | S4, late attach: tablet cable pulled with Cue idle, replugged about 1 minute later (2026-12-25) | PASS, as an approximation of S4 | Cue unaffected (680/0, no command); `display_aoa_started` and `display_connected` within 4 s of the tablet enumerating; "ready" shown, no touch or dialog (operator). A true S4 (boot Cue with the cable out) was not run because a swapped boot would invalidate it |
| 17 | S2: host starts while the tablet sleeps | NOT RUN | Needs a further host cycle that could land on a swapped boot |
| 18 | Storage: tablet off, OptiPlex mains unplugged, about 3.9 days (2026-12-21 14:08 to 2026-12-25 10:53, host journal) | PARTIAL | The tablet **needed its power button** (operator). **Battery level after storage was not observed**, so no drain figure exists. This is one four-day data point, not a one-week or one-month result |
| 19 | Cable lengths of about 2-3 m, 5 m and 10 m | **PARTIAL (10 m only, one observation, 2026-12-28)** | A 10 m hub-based USB extension (it contains a USB 2.0 hub, so the tablet sat one tier deeper, at port chain `1.1.3`) gave charging and, after the adapter configuration and the udev rule were both moved to that port by the operator, `display_aoa_started` and `display_connected` on the first attempt. **Not claimed:** stability over time, reconnection after a pull at either end, cold boot, long-run charging, 2-3 m and 5 m cables (the operator reported on 2026-12-28 that the display shows the state and follows the controller; no time series recorded). Before the change the adapter logged `display_absent` (port mismatch) and then `permission` (rule still pinned to `1.1`). The 2-3 m and 5 m cables remain NOT RUN. Earlier text: the operator had no longer cables; only the short cable was qualified. Next to test: a 2-3 m, a 5 m and a 10 m cable, each for AOA negotiation, stable status, reconnection and charging; a powered hub only if charging drops. No result is claimed |

### Answers to the open questions in the brief

1. **Can the OptiPlex power the ZenPad through a representative rehearsal?** Yes, at brightness 35/255: three hours with the battery full, cool and stable (row 3), over the short cable. It is **not** shown for higher brightness or longer cables, nor from a depleted battery.
2. **Which cable arrangements carry data and power?** Only the existing short cable on the direct port.
3. **Appliance power removed:** the tablet shows CONNECTION LOST within 1-2 s, stays on, and stops charging once the host has shut down (row 11). Cue is down by definition.
4. **Appliance power returned:** the OptiPlex does not power on by itself; after the power button, Cue is ready in about 4 s of kernel time with no audio (row 13).
5. **Can the tablet start automatically from each power state?** From running and from sleep it needs nothing (rows 8, 9, 14); from **off it needs its power button** and USB power does not start it (rows 10, 15, 18).
6. **Unavoidable operator actions:** the OptiPlex power button; the tablet power button after the tablet was off; waking a sleeping tablet with its power button.
7. and 8. See the procedures in [DISPLAY-HARDWARE-VALIDATION](DISPLAY-HARDWARE-VALIDATION.md) (power and lifecycle). D3 was open when this section was written; it is fixed and accepted (see the D3 row).
9. **Does playback remain independent of the tablet?** Yes in every test (rows 5-7, 14-16): Cue's PID and restart count never changed and no command came from the display path.

### D3 fix verification (stable `usb_port`, PR 18; 2026-12-25)

Installed on the OptiPlex by the operator in this order: check out the PR 18 branch, `sudo deployment/display/install-display.sh` with the old bus-port configuration (it started nothing), `cue-display --list` (printed `18d1:2d01 port 1-1.1 (stable pci-0000:00:1a.0-usb-0:1.1)`, so the stable name resolves on the real sysfs), `usb_port` switched to `"pci-0000:00:1a.0-usb-0:1.1"`, installer rerun (the udev rule regenerated as `KERNEL=="[0-9]*-1.1"` with `DEVPATH=="*/0000:00:1a.0/usb*"`), `cue-display.service` restarted, tablet replugged. The service stayed enabled throughout. The adapter's systemd sandbox could read sysfs: it logged `display_connected port="pci-0000:00:1a.0-usb-0:1.1"` after the restart.

| Boot (host) | Controller numbering (`usb1` / `usb2`) | Tablet's kernel name | Result |
|---|---|---|---|
| 14:51:44 reboot | **swapped**: `1d.0` / `1a.0` | `2-1.1` | `display_aoa_started` 14:51:47, `display_connected` 14:51:48 on the first attempt; the old configuration missed exactly this layout (row 15, D3). Cue 676/0, no command, no audio, adapter 0 restarts |
| 14:53:41 reboot | usual: `1a.0` / `1d.0` | `1-1.1` | `display_connected` 14:53:45 on the first attempt; the tablet showed live "ready" (operator). Cue 680/0, no command, no audio, adapter 0 restarts |

No ADB command, touch, dialog or replug was needed in either boot. The operator's screen report covers the second boot; the first boot is evidenced by the logs only. **Not shown:** behaviour over many boots, behaviour when the tablet is off at the host start (S3) or asleep (S2) with the stable name, and any controller layout other than this OptiPlex's two EHCI controllers.

### Operator decisions and accepted limits (2026-12-25)

- Brightness is locked at 35/255, auto-brightness off, so that no battery-draining setting the operator cannot control is introduced; a very bright display is also unwanted on stage. High brightness is not qualified.
- Cable length is blocked by hardware and carried forward.

## Defects found on the hardware

| # | Defect | Status |
|---|---|---|
| D1 | After a cable pull, the app's reader thread (`cue-accessory-reader`) can stay blocked in the kernel's `acc_read`; closing the descriptor does not wake it, so `/dev/usb_accessory` stays busy and Android logs `could not open /dev/usb_accessory` on every adapter attempt. The tablet then stays in normal mode and the display stays at CONNECTION LOST until the app is force-stopped. Reproduced twice (pull during playback and a 3 s replug while idle); not reproduced with 10 s and 20 s idle pulls. Observed directly: the thread was listed in `acc_read` through `/proc` while the link was down. | FIXED in the app by `ReaderWatchdog` (branch `fix/display-stuck-accessory-reader`); see the retest below. Cue is never affected. |
| D2 | While the app is not reading, the adapter cycles negotiate, `display_connected`, timeout and backoff (cap 5 s); `display_connected` is logged each time although nothing reads, and the volume is about 2 lines per 6 s. Bounded, but misleading and noisy. | OPEN, minor |
| D3 | **The kernel numbers the OptiPlex's two EHCI controllers differently from boot to boot.** The tablet's physical port (controller `0000:00:1a.0`, port 1.1) was `1-1.1` in 5 of 8 boots in the journal and `2-1.1` in 3 (2026-12-19 22:14, 2026-12-21 13:46, 2026-12-25 10:55). `display.usb_port: "1-1.1"` and all three `KERNEL=="1-1.1"` udev rules in `71-cue-display.rules` are keyed on the bus number, so in a swapped boot the adapter logs `display_absent` every 30 s, never negotiates, the tablet's node is not given group `cue-display`, and the display stays at CONNECTION LOST. Cue Core is unaffected (audio and controller are found by identity). A stable identifier exists: `ID_PATH=pci-0000:00:1a.0-usb-0:1.1`. **Fixed in PR 18** (merged 2026-12-25; stable PCI-based `usb_port`, ADR 0030 amendment 2026-12-25), installed and exercised on the OptiPlex: two host restarts, one with the buses swapped and one in the usual order, both connected unattended (table "D3 fix verification" in the PR 17 section). **Only two boots**; no reliability over many boots is claimed. The cause of the swap is not established and is not changed by the fix. | **CLOSED, accepted by the owner on 2026-12-25** on the evidence of two boots (one swapped); two boots are not a rate |

## Separate qualifications that remain open (not closed by the rows above)

| Item | Status |
|---|---|
| Sustained charging with the screen on (I12) | PARTIAL: 31 minutes charged slowly at low brightness (above); PR 17 added a 3-hour full-battery run at the same brightness (PASS, row 3: no net charge can be shown at 100 %); **higher brightness unqualified by owner decision**; depleted-battery recharge NOT RUN |
| Cable length and hub or extension reliability (I12) | **BLOCKED BY HARDWARE** (PR 17 row 19): only the short cable is qualified |
| Unattended start, tablet reboot, battery depletion and storage (I13), lock-screen behaviour | PARTIAL (PR 17): tablet reboot, sleep, off and host start/restart exercised; display reconnect after a host start was defect D3, fixed in PR 18 and accepted (two boots verified); S2, week and month storage and battery depletion NOT RUN; four-day storage observed without a battery reading |
| Kiosk mode, device-owner provisioning, selective hiding | Implemented in PR 16, physical rows see M8b (M8b above). Launcher replacement and battery management stay out of scope |
| Legibility at stage distance, mounting, glare | NOT RUN |
| One-hour and multi-day soak of adapter and app | PARTIAL: a three-hour soak passed (PR 17 row 3); multi-day NOT RUN |

## PR 19 V1 baseline and recovery capability (2026-12-25)

**Status: PARTIAL, run with the operator present.** The deployed baseline was identified, the first configuration backup was taken and verified (on and off the appliance) and the Android app was rebuilt from the recovery material. **No rollback was run** and **no tag or release was created in PR 19** (PR 20 created the baseline tag; see "PR 20" below). Nothing here is a V2 activity; the hold was in force when this was recorded and was lifted afterwards by PR 20. Strategy, scenarios A to G and the exact component revisions: [RELEASE-AND-RECOVERY](RELEASE-AND-RECOVERY.md).

Environment: the OptiPlex (Debian 13.8, kernel 7.3.4+deb13-amd64) over read-only SSH by the agent; `sudo` steps run by the operator; the ZenPad queried over ADB through the OptiPlex (read only); verification of the copy in the development container. Script `deployment/backup-appliance.sh` at checksum `7dd1fd01…709e`.

| # | Check | Result |
|---|---|---|
| 1 | Installed Core against git | PASS: `/opt/cue/VERSION` `a37908f`; 24 Python files byte-identical to `a37908f` and to `main` `523ca58` |
| 2 | Installed display adapter against git | PASS with a gap: files byte-identical to `main` `523ca58`; **no `VERSION` file** in `/opt/cue-display`, so the revision is known only by comparison |
| 3 | Installed APK identified | PASS: `local.cue.display` 1.0 (1), minSdk and targetSdk 21, 55,953 bytes, SHA-256 `a118b7e7…079f`; signing certificate SHA-256 `a0bb862b…70b5` |
| 4 | APK reproducible from `main` | PASS: `android/build.sh reproduce` twice, then again from a clone of the git bundle with only the recovery-set toolchain files and key: identical to the installed APK each time; the toolchain step did not download |
| 5 | Installed units, polkit, logind and sleep files against the repository | PASS: identical (the display unit equals its template with the installer's substitutions); the generated display rules and enablement links present as documented |
| 6 | Backup `create` on the appliance | PASS on the second attempt. **The first attempt failed because of a defect in the script** (empty root prefix outside the test hook; the scratch-root tests could not see it); fixed, a regression test added, and the incomplete directory removed by the operator before the successful run (14:21:49 UTC) |
| 7 | Backup `verify` on the appliance (root) | PASS: integrity ok; restore into a temporary directory equals the recorded files in contents, permissions and ownership; equals the live system |
| 8 | Copy outside the appliance and verification there | PASS: 10 of 10 checksums, 83 archive entries; all 72 recorded files match after extraction; the copy is in the git-ignored recovery folder |
| 9 | Restore over the active install | **NOT RUN** (deliberately) |
| 10 | Free space and storage | 102 GB free before the backup; cache 119 MiB (two generations), not archived, not changed; the backup 164 KB; recovery set 82 MB |
| 11 | USB setlist stick untouched | PASS by design and by inspection: the script does not mount or read the stick; Cue's own read-only handling is covered by existing tests (see RELEASE-AND-RECOVERY section 6) |
| 12 | Rollback scenarios A to G | **NOT RUN**; the optional physical plan is in RELEASE-AND-RECOVERY section 8 and needs the owner's approval |
| 13 | Device Owner state and maintenance recovery | **Not re-read** (`device_owner.xml` is unreadable over ADB on API 21); the PIN reset and Device Owner removal remain unexercised by the operator's decision |
| 14 | BIOS and UEFI option values | **Not captured** (not readable without root tooling); only "UEFI boot" and "no power-on after AC loss" are known |

**Findings.** (1) Core and adapter are deployed from different revisions, as designed, and the adapter has no version stamp. (2) The APK signing key is a local development key protected by a password that is written in `android/build.sh`; its file was world-readable until 2026-12-25 (now mode 0600). With Device Owner provisioned, losing the key means the app cannot be updated in place. (3) The only off-appliance copy of the recovery set is one folder on the owner's machine. **Owner decisions of 2026-12-25:** the recovery set is held in the workspace's git-ignored folder, and the signing key is included in it (so the set is sensitive and has to be kept encrypted by the owner).

**Not covered by this PR:** a rollback, a replacement install, a disk image, installation media, the BIOS settings and a second off-appliance copy.

## PR 20 V1 baseline closure and V2 authorisation (2026-12-25)

**Status: documentation and governance only; no physical test was run in PR 20 and none is marked passed.** Nothing was deployed to the OptiPlex, the installed APK was not replaced, no rollback was run, and BIOS, GRUB and Android settings were not touched.

| # | Item | Result |
|---|---|---|
| 1 | Owner decisions of 2026-12-25 (management device and accepted gaps; rollback risk accepted; baseline tag and V2 development authorised) | **Recorded** in ROADMAP and RELEASE-AND-RECOVERY section 12 |
| 2 | Baseline tag `v1-baseline-2026-12-25` | **Created and verified**: absent before, annotated, pushed once, resolves to `c5f6910` locally and on `origin` |
| 3 | Automated suite on the baseline (`/usr/bin/python3 -m unittest discover -s tests`, devcontainer, simulated adapters only) | 797 tests on baseline `c5f6910` (OK in 4 of 4 full runs, 2 skipped in the separate worktree); 805 tests on this branch (the 8 new tests are governance document checks), OK in 2 of 5 full runs and the single failure in the other 3 was row 4's test |
| 4 | `test_hid.DiscoveryTests.test_permission_failure_is_visible_and_recovers` (reported intermittent in PR 19) | **Reproduces intermittently in full-suite runs; not skipped, weakened or changed in PR 20.** Full `discover` runs: baseline tag `c5f6910` 0 of 4 failed (one run in the devcontainer tree, three in a separate worktree); this branch (documents and governance tests only) 3 of 5 failed with the same error. Isolated and module-level runs never failed (0 of 40, 0 of 8, 0 of 80 under 16-way CPU contention), so the window is narrow and appears under full-suite load. **Cause (confirmed):** the test waits until `controller.status.state` is `permission_denied` (set under the controller's lock in `cue/hid.py` `_set`) and then reads `app.snapshot().controller.detail`; `_set` copies the status into the app (`set_controller_status`) only after releasing that lock, so the assertion can read the app's previous status, whose `detail` is `None`, and fail with `TypeError: argument of type 'NoneType' is not iterable`. Delaying `set_controller_status` by 0.3 s in a scratch script (not committed) makes it fail every time on unmodified code. It is a test-synchronisation race (the test waits on one object and asserts on another), not evidence of a playback fault. **Focused follow-up (not in PR 20):** wait on the application's snapshot (`app.snapshot().controller.state`), the object the assertions read, in this test and any sibling that does the same; review `tests/hidrig.py` `wait_state` for the same pattern. No runtime change is needed |
| 5 | Physical qualification items (2 to 10 m USB, legibility, long storage, depletion, sleeping-tablet start, pedal, multichannel interface, rehearsal and concert qualification, physical rollback, deferred Android recovery tests) | **Unchanged: NOT RUN or open.** Accepted by the owner as gaps for commencing development, not qualified |
| 6 | Manual tablet power-button requirement | Accepted operational constraint |


## PR 21 Test baseline stabilisation (2026-12-25)

**Status: test and governance refinement only; no production code changed, nothing was deployed, no physical test was run and none is marked passed.** The PR 19 and PR 20 rows above remain the historical record of the failed runs and are not rewritten.

| # | Item | Result |
|---|---|---|
| 1 | HID test race (row 4 of PR 20) | **Cause confirmed on main:** `Controller._set` stores its status under its lock and only afterwards calls `app.set_controller_status`, while `ControllerHarness.wait_state` polled `ctl.status`. Any test that asserted on `app.snapshot().controller` right after `wait_state` could read the previous, published status. The same pattern existed in five places in `tests/test_hid.py` (the permission-denied test and four `snapshot().controller` assertions after `wait_state`). It is a test-synchronisation defect; `cue/hid.py` and `cue/app.py` are unchanged |
| 2 | Fix | `tests/hidrig.py` `wait_state` now waits for the observable the tests assert on, `app.snapshot().controller.state`, which can only be fed from the controller's status. No sleeps, longer timeouts, retries or weakened assertions; every original assertion in the affected tests is unchanged |
| 3 | Regression test | `DiscoveryTests.test_wait_state_is_independent_of_the_publication_delay` delays the publication of the permission-denied status by 0.3 s (the failure window) and then asserts the status, the `udev` detail and recovery to `ready`. With the old `wait_state` it fails deterministically (stale `searching` snapshot); with the corrected helper it passes. Tested both ways |
| 4 | Governance tests | Removed the prose ban on phrases such as "can start now" (the contract is covered by the structural authorisation-record tests). The ADR test no longer requires every ADR other than 0016 to 0018 to stay Proposed: it keeps 0016, 0017 and 0018 on record as accepted by the owner on 2026-12-20, and the register-against-ADR-file and Accepted-depends-only-on-Accepted checks stay structural. A scratch copy with one Proposed ADR flipped to Accepted in both its file and the register passed. The open-physical-qualification test now requires each item to remain identifiable in the roadmap rather than to remain in the "open" section. The Android provisioning test no longer pins the bold markup of the status line. `docs/V2-DECISIONS.md` no longer says "All others are still Proposed". No ADR status was changed |
| 5 | Full suite | `/usr/bin/python3 -m unittest discover -s tests`, Python 3.13.5, devcontainer (10 CPUs), simulated adapters and null audio only: **805 tests, 0 skipped, OK in 7 of 7 consecutive complete runs** (about 93 s each) for the first revision of this PR; after the review remediation (row 7) **806 tests, 0 skipped, OK in 5 of 5 consecutive complete runs** (about 93 s each). HID modules alone (`tests.test_hid`, `tests.test_hid_unmapped`): 62 tests OK before the regression test was added to them; governance (`test_v2_features`, `test_v2_governance`, `test_android_provisioning`): 63 tests OK |
| 6 | Remaining limitations | Six passing runs show the observed race no longer reproduces; they do not prove the absence of every possible timing fault. The HID tests still rely on real threads and the 5 s `wait_for` deadline, and other tests that read `ctl.status` directly (not through `wait_state`) were not changed because no concrete need was found. The test count of 805 is unchanged from PR 20: one regression test was added and one wording test removed |
| 7 | Review remediation | (a) `test_only_unusable_node_reports_missing_keys` waited for `searching`, which is also the initial status published before discovery (detail `None`). It now waits for the published snapshot carrying `lacks the mapped keys`, then asserts state and detail as before. New `test_missing_keys_diagnostic_is_independent_of_discovery_delay` slows discovery by 0.3 s: the original synchronisation fails under that delay (`TypeError` on the `None` detail), the corrected one passes. (b) `docs/V2-DECISIONS.md` opening paragraph: the ADR files are authoritative, the register reflects current status and is checked for consistency, and the ADR file governs if they differ. (c) `wait_state` docstring no longer implies atomic synchronisation: it waits for the published state, notes the controller status can lead the snapshot, and says a state such as `searching` is not unique. Not changed (outside the findings): `test_wrong_vendor_or_product_is_never_opened` waits for `searching` and then asserts that nothing was opened, which can hold trivially before discovery has run. No production code, ADR status or instrument change |

## V3 loudness normalisation (2026-12-26)

Software evidence only (generated fixtures, real ffmpeg 7.1.6 and mpv 0.40 in the development container). Hardware and listening rows:

| Row | Check | Status |
|---|---|---|
| A13 | Listening comparison of the exploratory policy (-18 LUFS, -2 dBTP) with the band and FOH ([LOUDNESS](LOUDNESS.md) procedure) | **NOT RUN** |
| V3-1 | Attenuation through ALSA and the real USB interface matches the recorded gain, measured at the interface | **NOT RUN** |
| V3-2 | Measurement time and playback interference on the OptiPlex (one hour import and playback) | **NOT RUN** |
| V3-3 | ADR 0035 software architecture decision approved by the owner | **DONE 2026-12-26 (owner, V4 prompt); this is not V3-1, V3-2 or A13, which stay NOT RUN** |

## V4.1 storage policy (2026-12-26)

Software evidence only: simulated filesystem readings, simulated inventory and receipts, a simulated destructive executor, isolated temporary directories and killed child processes. **No removable media, no SSD, no ZenPad, no OptiPlex.**

| Row | Check | Status |
|---|---|---|
| A104 | Storage indicator thresholds, reserve-first criticality, UNKNOWN, read-only inspection in PERFORMANCE | software tests pass (`tests/test_storage_policy.py`, `tests/test_storage_controller.py`); display on the ZenPad **NOT RUN** |
| A105 | Operator-facing storage contracts, protection, revalidation, destructive-operation admission | software tests pass (`tests/test_storage_review.py`, `tests/test_storage_controller.py`); destructive capability **not implemented** (V4.3); ZenPad screen **NOT RUN** |
| A106 | Post-backup review contract | software tests pass (`tests/test_storage_review.py`, `tests/test_backup_controller.py`); export and receipts implemented as software (V4.3); real media **NOT RUN** |
| A39, A40, A41, A43, A44, A45, A47 to A55 | Export, round trip, restore, capacity, corruption, protection, archival, doubled confirmation, freshness, unsafe archives, admission, targets | software tests pass over real temporary store and archive files, simulated media and a simulated controller (`features/v2/backup-and-archival.feature` `@test` links; `tests/test_backup_service.py`, `tests/test_backup_controller.py`, `tests/test_archive_*.py`, `tests/test_store_evidence.py`); physical behaviour **NOT RUN** |
| Media preparation (ADR 0042) | Discovery, eligibility, two-stage destructive confirmation, privileged helper boundary | simulation only (`tests/test_media_*.py`); scenarios `proposed` until ADR 0042 is accepted; **NOT RUN** on a real stick |
| A21, A22 | Power loss and ENOSPC on the OptiPlex SSD | **NOT RUN** (I15 prototype evidence only) |
| A42, A46 | Real removable media, USB removal during export, clean-instance restore | **NOT RUN** (I17 prototype evidence and V4.3 simulation only) |
| V4-1 | ADR 0037 (archive) accepted by the owner | **DONE 2026-12-26 (owner, PR 27 review); implementation is V4.3, media NOT RUN** |
| V4-2 | ADR 0036 (persistence) accepted by the owner | **DONE 2026-12-26 (owner, PR 27 second review); schema and implementation are V4.2; SSD/power loss NOT RUN** |

## Dual-SSD storage domains (2026-12-28; ADR 0044; PR 34 remediated after the independent review)

Evidence classes are kept apart. **Simulated (software):** fake probes, fake filesystem readings and a fake provisioning adapter; no hardware. **Real hardware, read-only:** observations by the agent as an unprivileged user. **Owner-performed:** privileged steps run by the owner. **NOT RUN:** everything else.

| Row | Check | Status |
|---|---|---|
| A128 | Independent domains; one accounting authority per filesystem (composed with the existing `SharedStorage` authority); identity-bound measurement (the PR 34 review's unmount-before-measurement failure reproduced and fixed); reservations bound to their originating ledger across unmount, remount and substitution; registered category ceilings and ownership preserved; retained creative material on primary accounted there; no automatic fallback; explicit shared configuration; absence, substitution, stale and failed measurements; internal-SSD exclusion | software tests pass, **simulated only** (`tests/test_storage_domains.py`, 101 tests); the old behaviour of F02, F03 and F04 (first review) and of F06 (admission succeeding after the domain became unsafe) and F07 (an adopted authority contradicting the declared ceilings or measuring the creative filesystem) was reproduced against the previous commit and no longer occurs; admission validates its domain state after acquiring the reservation, an adopted authority fixes the performance policy and filesystem identity, deterministic barriers and hooks, no sleeps |
| A129 (tool) | Provisioning tool refuses every unsafe or unknown fact before any destructive step, never reformats an existing `CUE-CREATIVE`, repairs non-destructively, follows the intended order | software tests pass, **simulated adapter only** (`tests/test_storage_provisioning.py`); the remediated tool has **not** formatted anything; **second review F05:** the physical identity (serial, model, size, topology, device number) is re-established before every destructive stage and a changed or unknown identity stops everything with no success report, an existing CUE-CREATIVE filesystem on a whole disk, partition or nested layout is never erased, the failure report lists the completed stages and offers `--repair` only once a verified filesystem exists (`tests/test_storage_provisioning.py`, 89 tests, simulated adapter, including F08: `mkfs` only on the exact, just-revalidated partition; never run against a real disk). Limits: kernel/udev-reported identity between steps; no protection against privileged hardware manipulation inside one command |
| A129 (appliance) | Secondary SSD provisioning, UUID mount, capacity, ownership, service-user write, trim | **PARTIAL (2026-12-28, real hardware):** provisioned by the owner with the first (shell) version of the tool; re-verified read-only: GPT, one 238.5 GiB ext4 partition labelled `CUE-CREATIVE`, mounted at `/srv/cue/creative` by UUID with `nofail` and 10 s bounds, 232 GiB available, `cue:cue` 0750, primary partitions and mounts unchanged, `cue.service` (MainPID 690, 0 restarts) and `cue-display.service` active, runtime `a37908f`, `fstrim.timer` enabled; the service-user write and `fstrim` ran without error (owner-run; 0 B trimmed on a fresh filesystem). The remediated tool run against the real appliance reports "existing, correctly configured" and refuses `--apply` and `--repair` without root |
| A129 (appliance, settings and measurement) | `/etc/cue/storage.yaml` created; identity-bound measurement on the real host | **Owner-performed, real host (2026-12-28):** the file exists (`root:cue` 0640) and `check_creative_storage.py` run as `cue` from a staged copy in `/tmp` validated it: creative `available`, 250.9 GB capacity, 237.6 GB available, 10 GiB reserve, NORMAL; performance `available`, NORMAL, 2.5 % used; no combined percentage. Nothing was deployed or activated; the absent-disk case was not exercised on the real host |
| A129 (appliance, real input) | Both internal SSDs excluded from removable-media discovery | **Real `lsblk` output, simulated runtime:** fed to the repository's `parse_lsblk`, only the USB partition is a source; the deployed runtime itself was not exercised |
| A117 / A118 (V4T T2, software) | Timing persistence, catalog format 2, explicit one-way `enable_timing`, timing transactions, retention roots, confirmed bounds, storage admission on the performance ledger only, the backup viability evaluator, defensive backup guards, killed-child recovery in a temporary filesystem, frozen V4.3 reader refusal | **Software, real temporary filesystem, simulated disk failures (PR 35, in review):** `test_store_timing_format`, `test_store_timing_transition`, `test_store_timing_recovery`, `test_store_timing_retention`, `test_store_timing_older_release`, `test_store_timing_admission`, `test_timing_viability`, and the remediation suites `test_store_timing_integrity`, `test_store_timing_candidate_lifecycle`, `test_store_timing_transaction_evidence`, `test_backup_timing_guard` (scenarios tagged `@status:implemented` in `features/v2/assets-and-storage.feature`). Nothing is hardware evidence. | Developer, container Second remediation (F08 to F13, 2026-12-28): worker revalidation, selection-dependent format, exact oversized-scope measurement, approved-meaning verification, shared transaction-evidence protection and stable association refusals are covered by `tests.test_backup_worker_admission`, `test_timing_viability_format`, `test_store_timing_meaning`, `test_store_evidence_classification` and `test_store_timing_association_input` (software only; physical rows unchanged, NOT RUN). Third remediation (F14, F15): `tests.test_store_evidence_classification` (known pending intents validated against their current bytes) and `tests.test_store_timing_publication_guard` (projected build provenance admitted per timing-bearing song); software only. |
| A117 / A118 (V4T T3, software) | Explicit timing pins at publication, build format 2, one verification chain, retention of pinned documents, derived `adaptive_timing` that is never a playback capability, Performance backup-viability admission of the projected build at production limits, staged refusal of pinned exports, killed-child, EIO and ENOSPC recovery, intent-evidence cache housekeeping | **Software, real temporary filesystem, simulated disk failures (in review):** `test_store_timing_pins`, `test_timing_association_immutability`, `test_store_timing_pin_retention`, `test_store_timing_pin_performance`, `test_store_timing_pin_recovery`, `test_store_intent_cache`, `test_backup_timing_pin_guard`, and the PR 37 remediation suites `test_store_timing_capability_provenance`, `test_store_timing_pin_shared_integrity`, `test_store_timing_pin_catalog_ceiling`, and the second remediation suites `test_store_timing_pin_publication_integrity`, `test_store_capability_decoding`, `test_timing_viability_provenance` (scenarios tagged `@status:implemented` in `features/v2/assets-and-storage.feature` and `backup-and-archival.feature`). Nothing is hardware evidence. | Developer, container |
| A117 / A118 (V4T T4, software) | Dependency closure roles and the playback scope in the inventory, timing-aware structural fingerprints (absent without dependencies), the timing component of `export_identity` shared by intended source and manifest reconstruction, stated and derived capabilities, conservative single-receipt coverage, the PR 37 carry-forward (confirmed damage never downgraded by an inconclusive verification) | **Software, real temporary filesystem, synthetic controlled receipts (in review):** `test_backup_timing_coverage`, `test_export_identity_timing`, `test_store_confirmed_damage_preserved`, and the PR 38 remediation suites `test_export_dependency_completeness`, `test_store_recovery_confirmed_damage`, `test_backup_timing_obligations`, `test_snapshot_timing_immutability`, and the second remediation suite `test_export_reconstruction_validity` (F05), `test_backup_authoritative_scope` (F06) and `test_export_document_roles` (F07), with the V4.3 goldens unmodified (`test_v43_golden_compat`); one planned scenario promoted (`Timing-independent exports keep the V4.3 fingerprint and reconstruction identity`). **Not evidence that a timing-aware USB backup can be created or restored: no timing-aware archive, receipt or restore exists (T5).** The scenarios that need an archive stay `@status:planned` | Software only |
| A21 / A22 / A42 / A46 / A117 / A118 / I34 (V4T T2, physical) | Power loss and ENOSPC on the OptiPlex SSD for the transition and timing commits; FAT32 and exFAT allocation overhead; the physical migration of an appliance store to format 2 | **NOT RUN.** No timing document exists on any appliance; the deployed runtime stays `a37908f`; T2, T3 and T4 are software only and wired into no runtime module. | Owner, appliance |
| A129 (appliance, not performed) | Boot with the disk present; boot or degraded operation without it; the immutable mount point (needs an unmount); audio playback; HID; the unmounted-disk case of the real-host measurement | **NOT RUN.** The owner accepted the earlier evidence as sufficient for A129 on 2026-12-28 (accepted risk, **not passed**); this remediation did not change that. Disconnecting an internal SATA disk is never done while powered |
| A21, A22 (new filesystem) | Power loss and ENOSPC on the creative filesystem | **NOT RUN** |
| A07 / A10 / A11 / A12 / A35 (V6 preparation, software) | Physical-output executor over the V5 lifecycle: explicit device open, exact granted parameters, block pump, whole-cue failure on underrun, stall or loss, silence confirmed only by a device-reported drop, no default device, no mirroring or downmix of an unavailable bus, bounded counters; discovery and identity, channel test plan and evaluation, alignment and drift analysis | **Software, fake device and ALSA `null` PCM (class 1 and 2):** `tests/test_schedule_executor_seams.py`, `test_physical_discovery`, `test_physical_signals_mapping`, `test_physical_output`, `test_physical_measure`, `test_physical_playback`, `test_physical_cli`, `test_physical_isolation`. Digital soak 600 s exact; reference-renderer CPU measured in the devcontainer only. Not a statement about any interface | Executor and tooling code review |
| I02 (device discovery and identity) | Identity across reboot and port, reported versus opened capabilities, same-model devices, reconnection, on the real interface(s) | **NOT RUN.** Tooling and procedure ready ([PHYSICAL-PLAYBACK-RUNBOOK](PHYSICAL-PLAYBACK-RUNBOOK.md) section 3). No real device was enumerated | Operator, OptiPlex |
| I03 / A12 / A35 (physical mapping) | Per-output channel verification, no mirroring, silence elsewhere, interface mixer state, for the backend path used; A12 profile replacement | **NOT RUN.** Tooling ready (section 4); an operator-observed record is a candidate, never `Verification.PHYSICAL` | Operator with monitoring |
| I01 / A07 / A10 / A11 (synchronous playback) | Two buses from one stream, repeated GO and STOP, 60 minute run, device disappearance, underrun, backend startup error, on the four-output interface | **NOT RUN.** Procedure ready (section 6) | Operator, four-output interface |
| I04 (alignment and drift) | Relative start alignment and drift within one block and at most 1 ms, by loopback or external measurement, including loop boundaries and after underrun | **NOT RUN.** Digital scheduling alignment is exact in simulation (class 2) and is **not** physical evidence | Operator with loopback or recorder |
| I05 (looping, release, STOP) | STOP-to-silence and release latency, STOP at and near seams, abort acknowledgement, listening | **NOT RUN.** Structural latency floor only (queue depth) | Operator; owner listening |
| V6T0 prerequisites (ADR 0025, Proposed) | CPU per layer and block deadlines on the OptiPlex, single-core saturation, worker isolation, layer budget | **NOT RUN.** `bench` on the OptiPlex is the first number needed | Operator, OptiPlex |
| UMC1820 silent output (historical rehearsal finding) | Why no audible output, including headphones | **UNRESOLVED investigation**, not evidence that the interface is unsupported; retest with I02 and I03 including the interface's own mixer and headphone routing | Operator |
