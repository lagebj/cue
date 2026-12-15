# Cue

An offline, headless audio cue appliance for live performance. Prepare numbered audio files on a USB stick, import them locally and trigger individual cues with a USB HID foot controller.

Target: Debian 13 on a Dell OptiPlex 9020 USFF. Audio: mpv and ALSA; replaceable USB audio interface. Configuration: YAML. No network required at runtime.

## Current status

M1 software implemented: YAML configuration, deterministic filename-ordered setlists from a local directory (the future USB root), ffprobe/ffmpeg validation, the cue state machine, mpv JSON-IPC playback and a plain terminal controller. USB import, HID input and systemd integration are not yet implemented. **Physical (ALSA/OptiPlex) acceptance is pending** — see [acceptance procedure](docs/ACCEPTANCE.md).

## Run in the devcontainer (silent null audio)

```sh
scripts/make-dev-setlist.sh .cue-work/setlist 4        # synthetic tones
python3 -m cue --config examples/config.dev-null.yaml 2>>.cue-work/cue.log
```

Commands: `GO STOP NEXT PREVIOUS RESET STATUS RELOAD HELP QUIT` (case-insensitive). Runtime dependencies are Debian packages: `python3 python3-yaml mpv ffmpeg` (ffprobe is part of ffmpeg). Physical output: copy `examples/config.alsa.yaml`, set the device explicitly.

Setlist rules: put WAV/FLAC/MP3 files directly in the root of the source; name them `01_Intro.wav`, `2_Next.wav` … (any digit count) for explicit order, otherwise they sort alphabetically after numbered files. See [requirements](docs/REQUIREMENTS.md) and [`features/cue.feature`](features/cue.feature).

Tests (stdlib `unittest`; real mpv/ffmpeg with null output, no network or hardware):

```sh
/usr/bin/python3 -m unittest discover -s tests -v
```

See [architecture](docs/ARCHITECTURE.md), [ADRs](docs/adr/), [requirements](docs/REQUIREMENTS.md), [roadmap](docs/ROADMAP.md) and [agent guidance](AGENTS.md).

## Development environment

Open the repository using VS Code Dev Containers. See [development setup](.devcontainer/README.md) for Python, agent tools, credentials and testing. Docker is not required on the appliance.
