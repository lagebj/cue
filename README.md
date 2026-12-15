# Cue

An offline, headless audio cue appliance for live performance. Prepare numbered audio files on a USB stick, import them locally and trigger individual cues with a USB HID foot controller.

Target: Debian 13 on a Dell OptiPlex 9020 USFF. Audio: mpv and ALSA; replaceable USB audio interface. Configuration: YAML. No network required at runtime.

## Current status

M1 (playback) and M2 (USB import) are implemented in software: YAML configuration, deterministic filename-ordered setlists, ffprobe/ffmpeg validation, the cue state machine, mpv JSON-IPC playback, a plain terminal controller, automatic USB discovery with read-only mounting, and a transactional, bounded local setlist cache with automatic cleanup and power-loss recovery. **M3** adds a USB HID foot-controller adapter (evdev) that maps configured buttons to `GO STOP NEXT PREVIOUS` through the same command boundary as the terminal (see [docs/CONTROLLER.md](docs/CONTROLLER.md)); it is tested only with simulated devices and real mpv null output. systemd integration is not yet implemented. Audible ALSA output on the OptiPlex was confirmed by the owner (M1). **M2 USB, hotplug and udisks behaviour and all M3 controller behaviour (event codes, udev permissions, grab, hotplug) have only been tested with simulated devices.** See the [acceptance procedure](docs/ACCEPTANCE.md) for what remains unverified.

## Run in the devcontainer (silent null audio)

```sh
scripts/make-dev-setlist.sh .cue-work/setlist 4        # synthetic tones
python3 -m cue --config examples/config.dev-null.yaml 2>>.cue-work/cue.log
```

Commands: `GO STOP NEXT PREVIOUS RESET STATUS RELOAD ACTIVATE HELP QUIT` (case-insensitive; `ACTIVATE` is only a manual fallback, a newly inserted setlist activates automatically when idle). Runtime dependencies are Debian packages: `python3 python3-yaml mpv ffmpeg util-linux udisks2` plus `python3-evdev` when a controller is enabled (ffprobe is part of ffmpeg; `lsblk` is util-linux; udisks2 is only needed for `source_mode: usb`).

Setlist sources (`setlist.source_mode`): `directory` (M1, plays in place), `simulated_usb` (a directory run through the real import and cache pipeline: `examples/config.dev-usb-sim.yaml`, silent) and `usb` (real removable media: `examples/config.alsa-usb.yaml`). In the two cache modes, copy files into or out of the source directory to simulate insertion. See ADRs 0004-0008 for discovery, privileges, the transaction, the storage budget and activation rules. Physical output: copy `examples/config.alsa.yaml`, set the device explicitly.

Setlist rules: put WAV/FLAC/MP3 files directly in the root of the source; name them `01_Intro.wav`, `2_Next.wav` … (any digit count) for explicit order, otherwise they sort alphabetically after numbered files. See [requirements](docs/REQUIREMENTS.md) and [`features/cue.feature`](features/cue.feature).

Tests (stdlib `unittest`; real mpv/ffmpeg with null output, no network or hardware):

```sh
/usr/bin/python3 -m unittest discover -s tests -v
```

See [architecture](docs/ARCHITECTURE.md), [ADRs](docs/adr/), [requirements](docs/REQUIREMENTS.md), [roadmap](docs/ROADMAP.md) and [agent guidance](AGENTS.md).

## Development environment

Open the repository using VS Code Dev Containers. See [development setup](.devcontainer/README.md) for Python, agent tools, credentials and testing. Docker is not required on the appliance.
