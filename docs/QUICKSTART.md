# Cue rehearsal quick start

Cue is a prototype for rehearsal, not a qualified live-show appliance. It needs no network, screen, keyboard login or terminal.

## Bring
OptiPlex with power cable · USB audio interface (any class-compliant one with stereo outputs) · the dedicated Cue keyboard · USB stick with the setlist · cables from the interface's analog outputs to the mixer/recording rig. Keep monitoring low until you hear the first cue.

## Prepare the USB stick (before leaving)
Audio files (WAV, FLAC, MP3) directly in the root of a FAT32 or exFAT stick: no folders. Order: numeric prefixes first (`01_Intro.wav`, `02_Song.wav`, `10_Outro.wav`), then other names alphabetically. **Insert the stick into the powered appliance at home and let it import first**; a failed import leaves the previously cached setlist active; with no screen the dashboard (below) or the journal is the only way to see it. The cached setlist survives reboot, so the stick only needs to be present again if you change the setlist.

## Start
1. Connect the audio interface, keyboard and stick (they may also be connected after boot), and the analog outputs.
2. Connect power and press the power button once. Wait about 30 seconds (measured 26 s from power button to Cue ready on the OptiPlex). Cue is silent until you press F1.

## Keys
| Key | Function |
|---|---|
| F1 | Play current cue |
| F2 | Stop and re-arm current cue |
| F3 | Select previous cue |
| F4 | Select next cue |
| F5 | Return to first cue |

Repeat a cue: F2 then F1 (or F3 then F1 after it has ended). Return to the start: F5. Navigation is ignored while a cue plays. When a cue ends the next one is armed but never started; after the last cue only F3 and F5 do anything.

## Audio interface
Cue uses the one USB audio interface that is connected; nothing is configured. Swapping interfaces while Cue is idle needs no restart. With two interfaces connected, or none, F1 does nothing: connect exactly one. A replacement must be USB class-compliant and expose a stereo playback output on Debian. Cue never changes the interface's level; set levels on the interface/mixer.

## Shutdown (and a warning)
Short-press the power button once and wait for the machine to power off (it takes only a second or two). **Mute or power down the mixer or PA first**: the iD4 makes an audible pop when the appliance shuts down or loses power.

## Troubleshooting (no screen)
- No sound after F1: check the interface is connected (only one), its outputs and mixer levels; press F2, wait a second, F1 again. If the interface was unplugged during a cue, F2 acknowledges it.
- Nothing responds to keys: unplug and replug the keyboard; if still nothing, restart with the power button.
- Wrong or old music: a new stick that failed validation leaves the old setlist active. Re-import at home with the maintenance network and read `journalctl -u cue.service -b`.
- Over SSH, the live status (never at rehearsal over the network) is `PYTHONPATH=/opt/cue python3 -m cue.status_view` (full-screen; add `--once` for one plain-text snapshot, exit 0 when fresh and 3 otherwise). It shows READY or NOT READY separately from the cue state, a missing interface or keyboard, a pending setlist, **a failed import with the old setlist still active** (`last import: FAILED - previous setlist STILL ACTIVE`, kept until a later import succeeds or Cue restarts), and `CONNECTION LOST` if Cue stopped or crashed. After a restart it can say only that a cached setlist was restored, not that a new stick was imported. It states plainly whether the active setlist is confirmed by an import in this run, restored from the cache, being replaced (import in progress, nothing activated yet) or pending. If the status file cannot be placed on volatile storage Cue logs `status_publication_disabled` and carries on without it. It is read-only and safe while the appliance plays.
- Over SSH (maintenance network, never at rehearsal), `cd /opt/cue && sudo -u cue python3 -m cue --config /etc/cue/config.yaml --diagnose` prints version, audio selection, matching controller nodes and the cache state in one read-only summary; it never opens audio or the keyboard. The config is readable only by `root` and `cue`, hence `sudo -u cue`. `ready` for audio means discovery only, not that sound reaches the speakers.
- Keys do nothing in the journal: `controller_key_unmapped key=... code=...` at INFO means the keyboard works but sent a key that is not mapped; no such line and no `controller_command` means no key events arrived (check `controller_ready`, the connection and `controller.device.interface`).
- No on-appliance display or sounds exist by design; Cue never makes sounds of its own. An optional wired Android status display exists in software (`docs/DISPLAY.md`, installed only by `deployment/display/install-display.sh`) but is not yet qualified on hardware.

## Maintenance: install, upgrade, roll back (operator, over SSH, not during a performance)
Install or upgrade: in a checkout, `sudo deployment/install.sh`, then `sudo systemctl restart cue.service` when idle (restart stops a playing cue and never starts one). Your `/etc/cue/config.yaml` and `/var/lib/cue` are kept. Check: `ls -l /run/cue/status.json` and `PYTHONPATH=/opt/cue python3 -m cue.status_view --once`. Roll back: check out the previous commit, run the installer, restart; remove any `status:` section you added to the configuration first because older versions reject it. Acceptance steps: `docs/ACCEPTANCE.md` (M5).

## Operator checklist
There is **no qualified operator-position display yet** (an optional wired display is implemented but has not been validated on hardware; see `docs/DISPLAY-HARDWARE-VALIDATION.md`). A headless appliance cannot tell you that a new import failed, that the interface or keyboard is missing, or that Cue crashed. The only safe workaround is to check the setlist **before leaving**, with the maintenance network.

1. **Prepare the stick (at home).** Audio files in the root of a FAT32 or exFAT stick, no folders you need; names `01_Intro.wav`, `002_Next.wav`, `10_Outro.wav` (numbers first, then other names alphabetically). Keep the original files; Cue never modifies the stick.
2. **Confirm the import before departure.** With the appliance on the maintenance network and the stick inserted, run `PYTHONPATH=/opt/cue python3 -m cue.status_view --once` and read `Import: activated` (or `unchanged` for the same content), the cue count and the first cue name; run `cd /opt/cue && sudo -u cue python3 -m cue --config /etc/cue/config.yaml --diagnose` for the cache and the audio and keyboard. `FAILED - previous setlist STILL ACTIVE` means the stick was rejected and the old setlist is what will play. Do not rely on your memory of the stick.
3. **Connect.** Plug the iD4 (the only USB audio interface) and the Cue keyboard before power. The Wi-Fi adapter is for maintenance only and is not needed; if you use it, insert it **before** booting (hot-plugging it was unreliable). **Release every key and pedal before pressing power**: a held key stops the bootloader at its menu and Cue never starts.
4. **Start with no network or monitor.** Press power once and wait about 30 seconds (measured: 25 to 26 s to ready). Nothing plays until you press F1.
5. **Rehearse.** F1 play, F2 stop and re-arm the same cue, F3 previous, F4 next, F5 first cue. Navigation and a second F1 are ignored while a cue plays. A finished cue arms the next one without starting it.
6. **Shut down.** Mute the downstream equipment, short-press power once and wait for the machine to power off.
7. **Troubleshoot.** No sound: only one USB audio interface connected, levels, F2 then F1. No response to keys: replug the keyboard, then restart with the power button. Wrong music: re-check the stick at home. Machine does not start Cue after power-on: a key was held or the BIOS stopped at a prompt; release everything and power cycle. More in the section above.
8. **Return to a known working state.** Re-import the known-good stick (a different, valid setlist replaces the active one automatically at the next idle moment, the old generation stays as "previous" until the next distinct import). For software problems, follow the maintenance section below; a real rollback has not been exercised yet (M7A).
