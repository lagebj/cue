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

Physical acceptance: **not yet performed.**
