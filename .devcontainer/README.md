# Cue

An offline, headless audio cue appliance for live performance. Prepare numbered audio files on a USB stick, import them locally and trigger individual cues with a USB HID foot controller.

Target: Debian 13 on a Dell OptiPlex 9020 USFF. Audio: mpv and ALSA; replaceable USB audio interface. Configuration: YAML. No network required at runtime.

## Current status

Foundation only: pure cue state model and tests. Playback, USB import, HID input and systemd integration are not yet implemented.

Run the dependency-free tests from the repository root:

```sh
python3 -m unittest discover -s tests -v
```

See [architecture](docs/ARCHITECTURE.md), [requirements](docs/REQUIREMENTS.md), [roadmap](docs/ROADMAP.md) and [agent guidance](AGENTS.md).

## Development environment

Open the repository using VS Code Dev Containers. See [development setup](.devcontainer/README.md) for Python, agent tools, credentials and testing. Docker is not required on the appliance.
