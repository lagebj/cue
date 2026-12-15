# Architecture

## Context and decisions

Cue is a dedicated stage appliance, not a DAW or network service. The initial target is an existing Dell OptiPlex 9020 USFF with SSD, Debian 13 and USB Wi-Fi for SSH maintenance only. The reported RAM and SSD capacity are approximately 16 GB and 256 GB; verify locally. No hardware model is a software dependency.

USB mass storage -> transactional local setlist cache -> cue engine -> mpv -> ALSA -> replaceable USB audio interface -> external analogue processing/bypass -> FOH or recording rig.

USB HID pedal -> evdev adapter -> cue commands -> cue engine. State may later feed an independent USB display at the musician's position. Olympus RS31H or equivalent is a reference, not a requirement. Exact HID mappings and cable length remain unverified.

## Boundaries

M1 implementation map (`cue/`): `state.py` (authoritative engine) · `setlist.py` (discovery/ordering) · `validate.py` (ffprobe + ffmpeg decode) · `loader.py` (candidate pipeline) · `config.py` · `playback.py` (mpv adapter, ADR 0001) · `app.py` (serialising command/event boundary and state snapshots) · `terminal.py` + `__main__.py` (operator input). Controllers call `CueApp.execute()` and read `CueApp.snapshot()`; a future HID adapter uses the same calls. Not yet implemented: import adapter, HID adapter, systemd lifecycle.

Threading: operator thread and one thread per playback session; `CueApp` serialises everything on one lock. Adapters never hold that lock while joining threads.

- Pure cue state model: serializes commands and accepts playback completion/failure notifications; owns cue identity and ordering.
- Playback adapter: mpv (JSON IPC, one process per session; see ADR 0001) with explicit ALSA device; no automatic fallback or automatic playback. Confirm playback starts and ends, correlate events to playback generation, and stop safely on shutdown.
- Import adapter: reads only explicitly eligible removable USB storage; copies to staging, validates actual audio with ffmpeg, atomically activates a complete cache only when idle; never executes USB contents. Ignore hidden files, directories and symlinks. Failed import retains last valid set. Do not import boot/system disks. Define unambiguous handling of multiple sticks before automatic import.
- HID adapter: select configured device by stable identity, map press edges to commands, ignore repeat/release events, handle reconnect without triggering commands. Limit device permissions; do not capture arbitrary keyboards in production.
- Configuration: YAML (default location on the appliance /etc/cue/config.yaml; M1 takes `--config PATH`), PyYAML safe_load plus explicit schema validation that rejects unknown keys. Cache under /var/lib/cue. No database. Runtime state in memory. No credentials or audio assets in Git.
- Deployment: dedicated unprivileged service account, systemd, journal diagnostics, reproducible provisioning. Privileged mounting handled separately with least privilege. No desktop, HTTP server, network API or custom firmware required.

## Audio and physical design

Prefer class-compliant USB audio with balanced stereo outputs and optional additional channels. Select model only after validating Linux routing and startup. External effects remain outside software; use appropriate line/instrument level adaptation, physical bypass and isolation where necessary. Dry/wet recording is future expansion. Rack format preferred; dimensions, cooling, power and mounting not yet finalized.

## Safety invariants

Boot/restart never plays; natural completion arms next cue without playing; final cue completes the set without wrapping. STOP re-arms the current cue. NEXT/PREVIOUS ignored during playback. Playback errors never count as natural completion. Reconnection never triggers playback. Explicitly selected missing audio device inhibits playback. Controller disconnect does not interrupt an already playing cue. Hardware/driver failure handling must be tested on target.

