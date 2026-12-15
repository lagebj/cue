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
| 20 | Start playing a long cue, then insert a different valid stick | Playback continues; `import: waiting`; after the cue ends/stops the import completes as `pending`; `activate` then switches (cue 1 armed, no sound) | |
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
