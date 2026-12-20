# Cue

An offline, headless audio cue appliance for live performance. Prepare numbered audio files on a USB stick, import them locally and trigger individual cues with a USB HID foot controller.

Target: Debian 13 on a Dell OptiPlex 9020 USFF. Audio: mpv and ALSA; replaceable USB audio interface. Configuration: YAML. No network required at runtime.

## Current status

M1 (playback) and M2 (USB import) are implemented in software: YAML configuration, deterministic filename-ordered setlists, ffprobe/ffmpeg validation, the cue state machine, mpv JSON-IPC playback, a plain terminal controller, automatic USB discovery with read-only mounting, and a transactional, bounded local setlist cache with automatic cleanup and power-loss recovery. **M3** adds a USB HID foot-controller adapter (evdev) that maps configured buttons to `GO STOP NEXT PREVIOUS` through the same command boundary as the terminal (see [docs/CONTROLLER.md](docs/CONTROLLER.md)); it is tested only with simulated devices and real mpv null output. **M4** adds the headless appliance: an unprivileged systemd service, an installer, automatic USB audio interface selection, power-button shutdown and a read-only `--diagnose`; it has been deployed to and partly exercised on the OptiPlex (see the M4 table in the [acceptance procedure](docs/ACCEPTANCE.md); several rows are PARTIAL or NOT RUN). **M5** publishes a read-only, versioned operational status file (`/run/cue/status.json`, ADR 0015) with a terminal reference dashboard (`python3 -m cue.status_view`) and fixtures; see [docs/DISPLAY.md](docs/DISPLAY.md). **M8 (PR 12, ADR 0030)** adds an optional, independent wired display path: a host adapter (`python3 -m cue.display`, disabled by default) forwards the validated status over USB (Android Open Accessory) to a read-only Android app (`android/`, API 21, no network); it is tested with simulated USB and the JVM only and has **not** been run on hardware (see [docs/DISPLAY-HARDWARE-VALIDATION.md](docs/DISPLAY-HARDWARE-VALIDATION.md)). M5 is software-only and tested with simulated devices and the real headless process; no display hardware exists or is needed, and the systemd runtime directory on the appliance was checked in M7A, and several M5 rows remain PARTIAL or NOT RUN. Audible ALSA output on the OptiPlex was confirmed by the owner (M1, M4). **M2 USB insertion/removal and udisks behaviour and M3 pedal behaviour (real pedal event codes, bounce, long cable) are not hardware-verified.** **M7A** deployed `a37908f` to the OptiPlex and qualified, with the iD4 and a spare keyboard, playback, spare-keyboard HID, USB import and cache behaviour, the M5 status file and three offline cold boots; several scenarios remain NOT RUN as operator-accepted risk or are blocked by hardware (see the M7A section of the [acceptance procedure](docs/ACCEPTANCE.md)). The spare keyboard is not evidence about the foot pedal, and no display has been run on hardware. Cue is not declared stage-ready.

## Run in the devcontainer (silent null audio)

```sh
scripts/make-dev-setlist.sh .cue-work/setlist 4        # synthetic tones
python3 -m cue --config examples/config.dev-null.yaml 2>>.cue-work/cue.log
```

Operational status (while Cue runs): `python3 -m cue.status_view --file PATH` (default `/run/cue/status.json`; a development run publishes to `$XDG_RUNTIME_DIR/status.json` or `status.file`, so pass `--file`) shows state, readiness, setlist/import outcome, audio and controller, and detects a dead or stale Cue. `--once` prints one plain-text snapshot.

Commands: `GO STOP NEXT PREVIOUS RESET STATUS RELOAD ACTIVATE HELP QUIT` (case-insensitive; `ACTIVATE` is only a manual fallback, a newly inserted setlist activates automatically when idle). Runtime dependencies are Debian packages: `python3 python3-yaml mpv ffmpeg util-linux udisks2` plus `python3-evdev` when a controller is enabled (ffprobe is part of ffmpeg; `lsblk` is util-linux; udisks2 is only needed for `source_mode: usb`).

Setlist sources (`setlist.source_mode`): `directory` (M1, plays in place), `simulated_usb` (a directory run through the real import and cache pipeline: `examples/config.dev-usb-sim.yaml`, silent) and `usb` (real removable media: `examples/config.alsa-usb.yaml`). In the two cache modes, copy files into or out of the source directory to simulate insertion. See ADRs 0004-0008 for discovery, privileges, the transaction, the storage budget and activation rules. Physical output: copy `examples/config.alsa.yaml`, set the device explicitly.

Setlist rules: put WAV/FLAC/MP3 files directly in the root of the source; name them `01_Intro.wav`, `2_Next.wav` … (any digit count) for explicit order, otherwise they sort alphabetically after numbered files. See [requirements](docs/REQUIREMENTS.md) and [`features/cue.feature`](features/cue.feature).

Tests (stdlib `unittest`; real mpv/ffmpeg with null output, no network or hardware):

```sh
/usr/bin/python3 -m unittest discover -s tests -v
```

V2 direction (proposed, not implemented): [specification](docs/specs/creative-performance-appliance.md), [decision register](docs/V2-DECISIONS.md), [roadmap](docs/ROADMAP.md). See [architecture](docs/ARCHITECTURE.md), [ADRs](docs/adr/), [requirements](docs/REQUIREMENTS.md), [roadmap](docs/ROADMAP.md) and [agent guidance](AGENTS.md).

## Development environment

Open the repository using VS Code Dev Containers. See [development setup](.devcontainer/README.md) for Python, agent tools, credentials and testing. Docker is not required on the appliance.
