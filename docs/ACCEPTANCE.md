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

Physical acceptance: **partially complete.** Steps 6-14 are verified on the Dell; step 15 (offline) is not run.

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
